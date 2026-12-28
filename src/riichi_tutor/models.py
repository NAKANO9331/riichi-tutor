"""模型供應商：用「供應商:模型」切換，例如 COACH_MODEL=openai:gpt-6-luna。

支援 openai、google，以及任何 OpenAI 相容服務（compatible，另設 COACH_BASE_URL 與 COACH_API_KEY）。
沒有設定 COACH_MODEL 時沿用原本的 Gemini（GEMINI_API_KEY、GEMINI_MODEL）。
金鑰只從各供應商自己的環境變數讀取，不會送到另一家。這裡不匯入任何供應商套件，沒裝也能載入。
"""
from __future__ import annotations

import itertools
import json
import os
import random
import re
import time

KEYS = {"openai": "OPENAI_API_KEY", "google": "GEMINI_API_KEY", "compatible": "COACH_API_KEY"}
URLS = {"openai": "https://api.openai.com/v1"}


def spec() -> tuple[str, str]:
    value = os.getenv("COACH_MODEL", "").strip()
    if not value:
        return "google", os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    provider, _, model = value.partition(":")
    if provider not in KEYS or not model:
        raise ValueError(f"COACH_MODEL 要寫成「供應商:模型」，供應商為 {'、'.join(KEYS)}")
    return provider, model


def key() -> str:
    """沒有金鑰或設定寫錯時回傳空字串，畫面改用內建解說。"""
    try:
        return os.getenv(KEYS[spec()[0]], "").strip()
    except ValueError as error:
        print(f"[models] {error}", flush=True)
        return ""


def is_reasoning(model: str) -> bool:
    return bool(re.match(r"gpt-[5-9]|o\d", model))


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message[:300]}")
        self.code = status


def transient(error: Exception) -> bool:
    """只有限流、伺服器錯誤與連線中斷值得重試。"""
    code, name = getattr(error, "code", None), type(error).__name__
    return code == 429 or isinstance(code, int) and code >= 500 or "Timeout" in name or "Connect" in name


def with_retry(call, max_retries: int, base_delay: float, sleep=time.sleep):
    for attempt in itertools.count():
        try:
            return call()
        except Exception as error:  # noqa: BLE001
            if not transient(error) or attempt >= max_retries:
                raise
            sleep(base_delay * 2 ** attempt * (1 + random.random() * 0.25))


def post(provider: str, path: str, body: dict, api_key: str, http=None) -> dict:
    import httpx
    base = os.getenv("COACH_BASE_URL", "") if provider == "compatible" else os.getenv(f"{provider.upper()}_BASE_URL") or URLS[provider]
    if not base:
        raise ValueError("compatible 需要設定 COACH_BASE_URL")
    headers = {"Authorization": f"Bearer {api_key}"}
    response = (http or httpx).post(base.rstrip("/") + path, json=body, headers=headers, timeout=90)
    if response.status_code >= 400:
        raise ApiError(response.status_code, response.text)
    return response.json()


def output_text(data: dict) -> str:
    """Responses API 的回覆文字。"""
    return "".join(part.get("text", "") for item in data.get("output", []) if item["type"] == "message" for part in item["content"])


def generate_json(system: str, prompt: str, schema: dict, temperature: float, max_tokens: int, http=None) -> dict:
    """依 schema 產生一個 JSON 物件。回覆不完整或不是 JSON 時丟出例外，由呼叫端改用內建解說。"""
    provider, model = spec()
    if provider == "google":
        from google import genai
        from google.genai import types
        response = genai.Client(api_key=key()).models.generate_content(
            model=model, contents=prompt, config=types.GenerateContentConfig(
                temperature=temperature, max_output_tokens=max_tokens, response_mime_type="application/json", response_json_schema=schema,
                thinking_config=types.ThinkingConfig(thinking_level="low", include_thoughts=False), system_instruction=system))
        if not response.text:
            raise ValueError(f"沒有回傳完整文字：{response.candidates[0].finish_reason if response.candidates else '未知'}")
        text = response.text
    elif provider == "openai":
        body = {"model": model, "instructions": system, "input": prompt, "max_output_tokens": max_tokens,
                "text": {"format": {"type": "json_schema", "name": "analysis", "strict": True, "schema": schema}}}
        body |= {"reasoning": {"effort": os.getenv("COACH_REASONING", "low")}} if is_reasoning(model) else {"temperature": temperature}
        data = with_retry(lambda: post(provider, "/responses", body, key(), http), 1, 1.0)
        if data.get("status") != "completed":
            raise ValueError(f"沒有回傳完整文字：{(data.get('incomplete_details') or {}).get('reason', data.get('status'))}")
        text = output_text(data)
    else:
        body = {"model": model, "temperature": temperature, "max_tokens": max_tokens, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": f"{system}\n只輸出 JSON，欄位為：{'、'.join(schema['required'])}，值都是字串。"}, {"role": "user", "content": prompt}]}
        text = with_retry(lambda: post(provider, "/chat/completions", body, key(), http), 1, 1.0)["choices"][0]["message"]["content"] or ""
    return check(json.loads(text), schema)


def check(data: dict, schema: dict) -> dict:
    missing = [name for name in schema["required"] if not isinstance(data.get(name), str)]
    if missing:
        raise ValueError(f"回覆缺少欄位：{'、'.join(missing)}")
    return data


def fields(*names: str) -> dict:
    return {"type": "object", "properties": {name: {"type": "string"} for name in names}, "required": list(names), "additionalProperties": False}
