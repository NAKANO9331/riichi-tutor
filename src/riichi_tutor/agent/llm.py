"""語言模型介面。

agent 內部統一使用這種內容區塊，換模型服務時只改轉接的類別：
  {"type": "text", "text": ...} 與 {"type": "tool_use", "id": ..., "name": ..., "input": {...}}

GeminiLLM、OpenAILLM、CompatibleLLM：真正呼叫模型，由 make_llm() 依 COACH_MODEL 選擇。系統指示與工具定義每次都相同並放在最前面，重複的前綴由服務端自動快取；
暫時性錯誤以指數退避重試。
ScriptedLLM：離線替身，用規則產生同樣格式的回應，讓整個 harness 在沒有 API key 時也能測試。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Callable

from .. import models

DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")


@dataclass
class LLMResponse:
    content: list[dict]
    stop_reason: str = "end_turn"
    usage: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "".join(block["text"] for block in self.content if block["type"] == "text")

    @property
    def tool_uses(self) -> list[dict]:
        return [block for block in self.content if block["type"] == "tool_use"]


class LLM:
    name = "llm"

    def complete(self, system: str, messages: list[dict], tools: list[dict] | None = None,
                 max_tokens: int = 1500) -> LLMResponse:  # pragma: no cover - 介面
        raise NotImplementedError


class GeminiLLM(LLM):
    """client 可注入（測試用假 client）；未注入時以環境變數 GEMINI_API_KEY 建立。"""

    def __init__(self, model: str = DEFAULT_MODEL, client=None, max_retries: int = 3, base_delay: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep):
        if client is None:
            from google import genai
            client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        self.client, self.model = client, model
        self.max_retries, self.base_delay, self.sleep = max_retries, base_delay, sleep
        self.name = f"gemini:{model}"

    def request(self, system: str, messages: list[dict], tools: list[dict] | None, max_tokens: int) -> dict:
        config = {"system_instruction": system, "max_output_tokens": max_tokens}
        if tools:
            config["tools"] = [{"function_declarations": [
                {"name": tool["name"], "description": tool["description"], "parameters_json_schema": tool["input_schema"]}
                for tool in tools]}]
        return {"model": self.model, "contents": to_contents(messages), "config": config}

    def complete(self, system, messages, tools=None, max_tokens=1500) -> LLMResponse:
        body = self.request(system, messages, tools, max_tokens)
        response = models.with_retry(lambda: self.client.models.generate_content(**body), self.max_retries, self.base_delay, self.sleep)
        candidate = response.candidates[0] if response.candidates else None
        parts = (candidate.content.parts if candidate and candidate.content else None) or []
        content = []
        for index, part in enumerate(parts):
            if part.function_call:
                call = part.function_call
                content.append({"type": "tool_use", "id": call.id or f"call_{len(messages)}_{index}", "name": call.name,
                                "input": dict(call.args or {}), "signature": part.thought_signature, "server_id": call.id})
            elif part.text and not part.thought:
                content.append({"type": "text", "text": part.text})
        meta = response.usage_metadata
        usage = {"input_tokens": meta.prompt_token_count or 0, "output_tokens": meta.candidates_token_count or 0,
                 "cached_tokens": meta.cached_content_token_count or 0} if meta else {}
        used_tools = any(block["type"] == "tool_use" for block in content)
        return LLMResponse(content, "tool_use" if used_tools else "end_turn", usage)


def to_contents(messages: list[dict]) -> list[dict]:
    """內部訊息轉成 Gemini 的 contents。模型回傳的 thought_signature 要原樣送回，否則帶工具的下一輪會被拒絕。"""
    names, contents = {}, []
    for message in messages:
        blocks = message["content"]
        if isinstance(blocks, str):
            blocks = [{"type": "text", "text": blocks}]
        parts = []
        for block in blocks:
            if block["type"] == "text":
                parts.append({"text": block["text"]})
            elif block["type"] == "tool_use":
                names[block["id"]] = block
                part = {"function_call": {"name": block["name"], "args": block["input"], "id": block.get("server_id")}}
                if block.get("signature"):
                    part["thought_signature"] = block["signature"]
                parts.append(part)
            elif block["type"] == "tool_result":
                call = names[block["tool_use_id"]]
                parts.append({"function_response": {"name": call["name"], "id": call.get("server_id"),
                                                    "response": {"error" if block.get("is_error") else "result": block["content"]}}})
        contents.append({"role": "model" if message["role"] == "assistant" else "user", "parts": parts or [{"text": ""}]})
    return contents


class HttpLLM(LLM):
    """以 HTTP 呼叫的供應商共用這個外殼；http 可注入（測試用）。"""
    provider, path = "", ""

    def __init__(self, model: str, api_key: str = "", http=None, max_retries: int = 3, base_delay: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep):
        self.model, self.api_key, self.http = model, api_key or os.getenv(models.KEYS[self.provider], ""), http
        self.max_retries, self.base_delay, self.sleep = max_retries, base_delay, sleep
        self.name = f"{self.provider}:{model}"

    def complete(self, system, messages, tools=None, max_tokens=1500) -> LLMResponse:
        body = self.request(system, messages, tools, max_tokens)
        data = models.with_retry(lambda: models.post(self.provider, self.path, body, self.api_key, self.http),
                                 self.max_retries, self.base_delay, self.sleep)
        content, usage = self.parse(data)
        used_tools = any(block["type"] == "tool_use" for block in content)
        return LLMResponse(content, "tool_use" if used_tools else "end_turn", usage)


def _blocks(message: dict) -> list[dict]:
    content = message["content"]
    return [{"type": "text", "text": content}] if isinstance(content, str) else content


def _arguments(value: str) -> dict:
    """模型偶爾會給不合法的 JSON；交給工具層回報參數錯誤，不中斷整題。"""
    try:
        parsed = json.loads(value or "{}")
    except ValueError:
        parsed = None
    return parsed if isinstance(parsed, dict) else {"_invalid_arguments": value}


class OpenAILLM(HttpLLM):
    """OpenAI Responses API。推理機型的工具呼叫只能走這個端點，而且同一輪的推理項目要連同工具呼叫原樣送回。"""
    provider, path = "openai", "/responses"

    def request(self, system, messages, tools, max_tokens) -> dict:
        items: list[dict] = []
        for message in messages:
            raw = next((b["raw"] for b in _blocks(message) if b.get("raw")), None)
            if raw:
                items += raw
                continue
            for block in _blocks(message):
                if block["type"] == "text":
                    items.append({"role": message["role"], "content": block["text"]})
                elif block["type"] == "tool_use":
                    items.append({"type": "function_call", "call_id": block["id"], "name": block["name"],
                                  "arguments": json.dumps(block["input"], ensure_ascii=False)})
                elif block["type"] == "tool_result":
                    items.append({"type": "function_call_output", "call_id": block["tool_use_id"], "output": str(block["content"])})
        body = {"model": self.model, "instructions": system, "input": items, "max_output_tokens": max_tokens}
        if models.is_reasoning(self.model):
            body |= {"reasoning": {"effort": os.getenv("COACH_REASONING", "low")}, "max_output_tokens": max_tokens * 2}
        if tools:
            body["tools"] = [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["input_schema"],
                              "strict": False} for t in tools]
        return body

    def parse(self, data):
        if data.get("status") == "incomplete":            # 半句解說或半份工具參數都不能用
            raise ValueError("回覆超過輸出上限，內容不完整")
        content = []
        if text := models.output_text(data):
            content.append({"type": "text", "text": text})
        for item in data["output"]:
            if item["type"] == "function_call":
                content.append({"type": "tool_use", "id": item["call_id"], "name": item["name"], "input": _arguments(item["arguments"])})
        if content and content[-1]["type"] == "tool_use":
            content[-1]["raw"] = data["output"]
        used = data.get("usage") or {}
        return content, {"input_tokens": used.get("input_tokens", 0), "output_tokens": used.get("output_tokens", 0),
                         "cached_tokens": (used.get("input_tokens_details") or {}).get("cached_tokens", 0)}


class CompatibleLLM(HttpLLM):
    """任何 OpenAI 相容的 chat completions 服務（DeepSeek、vLLM、Ollama…）。"""
    provider, path = "compatible", "/chat/completions"

    def request(self, system, messages, tools, max_tokens) -> dict:
        out = [{"role": "system", "content": system}]
        for message in messages:
            blocks = _blocks(message)
            out += [{"role": "tool", "tool_call_id": b["tool_use_id"], "content": str(b["content"])} for b in blocks if b["type"] == "tool_result"]
            text = "".join(b["text"] for b in blocks if b["type"] == "text")
            calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)}}
                     for b in blocks if b["type"] == "tool_use"]
            if text or calls:
                out.append({"role": message["role"], "content": text, **({"tool_calls": calls} if calls else {})})
        body = {"model": self.model, "messages": out, "max_tokens": max_tokens}
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in tools]
        return body

    def parse(self, data):
        message, used = data["choices"][0]["message"], data.get("usage") or {}
        content = [{"type": "text", "text": message["content"]}] if message.get("content") else []
        content += [{"type": "tool_use", "id": c["id"], "name": c["function"]["name"], "input": _arguments(c["function"]["arguments"])}
                    for c in message.get("tool_calls") or []]
        return content, {"input_tokens": used.get("prompt_tokens", 0), "output_tokens": used.get("completion_tokens", 0),
                         "cached_tokens": (used.get("prompt_tokens_details") or {}).get("cached_tokens", 0)}


def make_llm(**options) -> LLM:
    provider, model = models.spec()
    return {"google": GeminiLLM, "openai": OpenAILLM, "compatible": CompatibleLLM}[provider](model=model, **options)


class ScriptedLLM(LLM):
    """policy(system, messages, tools) -> LLMResponse。用來做離線教練與故障注入。"""

    def __init__(self, policy: Callable[[str, list, list], LLMResponse], name: str = "scripted"):
        self.policy, self.name = policy, name
        self.calls = 0

    def complete(self, system, messages, tools=None, max_tokens=1500) -> LLMResponse:
        self.calls += 1
        response = self.policy(system, messages, tools or [])
        prompt_chars = len(system) + sum(len(str(m["content"])) for m in messages)
        response.usage = response.usage or {"input_tokens": prompt_chars // 2, "output_tokens": len(response.text) // 2,
                                            "cached_tokens": 0}
        return response


def tool_use(name: str, arguments: dict, index: int = 0) -> dict:
    return {"type": "tool_use", "id": f"call_{name}_{index}", "name": name, "input": arguments}


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def last_tool_results(messages: list[dict]) -> dict:
    """最後一則含工具結果的 user 訊息，依工具名稱整理（離線 policy 用）。"""
    import json
    names = {}
    for message in messages:
        if message["role"] == "assistant" and isinstance(message["content"], list):
            for block in message["content"]:
                if block.get("type") == "tool_use":
                    names[block["id"]] = block["name"]
    for message in reversed(messages):
        if message["role"] != "user" or not isinstance(message["content"], list):
            continue
        results = {}
        for block in message["content"]:
            if block.get("type") == "tool_result":
                name = names.get(block.get("tool_use_id"), block.get("tool_use_id"))
                try:
                    results[name] = json.loads(block["content"])
                except (TypeError, ValueError):
                    results[name] = block["content"]
        if results:
            return results
    return {}


def feedback_in(messages: list[dict]) -> list[str]:
    """hook 退回的修正意見（離線 policy 依此重寫）。"""
    notes = []
    for message in messages:
        if message["role"] == "user" and isinstance(message["content"], str) and message["content"].startswith("[檢查未通過]"):
            notes.append(message["content"])
    return notes
