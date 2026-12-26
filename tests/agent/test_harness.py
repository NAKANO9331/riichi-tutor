"""agent harness：模型介面、工具迴圈、重寫與 fallback、Gemini 請求格式。"""
import json
import threading
import time

import pytest

from riichi_tutor.agent.harness import AgentLoop, Limits
from riichi_tutor.agent.hooks import Hook, HookContext
from riichi_tutor.agent.llm import GeminiLLM, LLMResponse, ScriptedLLM, last_tool_results, text, tool_use
from riichi_tutor.agent.tools import FactLedger, Tool, ToolRegistry


def registry(delay=0.0, record=None):
    def slow(x):
        if record is not None:
            record.append(threading.get_ident())
        time.sleep(delay)
        return {"value": x * 2}
    return ToolRegistry([Tool("double", "把數字乘二", {"type": "object", "properties": {"x": {"type": "number"}}}, slow)])


class Forbid(Hook):
    name = "forbid"

    def __init__(self, word):
        self.word = word

    def check_output(self, text, ctx):
        return [f"不能出現「{self.word}」"] if self.word in text else []


def test_tool_loop_feeds_results_back():
    def policy(system, messages, tools):
        results = last_tool_results(messages)
        if not results:
            return LLMResponse([tool_use("double", {"x": 21})], "tool_use")
        return LLMResponse([text(f"答案是 {results['double']['value']}")])
    result = AgentLoop(ScriptedLLM(policy), registry(), "sys").run("算")
    assert result.passed and result.text == "答案是 42" and result.tool_calls == 1 and result.turns == 2
    assert 42.0 in result.ledger.numbers
    assert [event["type"] for event in result.trace] == ["model", "tool", "model", "finish"]


def test_independent_tool_calls_run_in_parallel():
    threads = []

    def policy(system, messages, tools):
        if not last_tool_results(messages):
            return LLMResponse([tool_use("double", {"x": i}, i) for i in range(4)], "tool_use")
        return LLMResponse([text("ok")])
    started = time.perf_counter()
    result = AgentLoop(ScriptedLLM(policy), registry(0.15, threads), "sys").run("go")
    assert result.tool_calls == 4 and time.perf_counter() - started < 0.45
    assert len(set(threads)) > 1


def test_violation_triggers_revision_then_passes():
    def policy(system, messages, tools):
        revised = any(isinstance(m["content"], str) and m["content"].startswith("[檢查未通過]") for m in messages)
        return LLMResponse([text("乾淨的版本" if revised else "有髒字的版本")])
    result = AgentLoop(ScriptedLLM(policy), registry(), "sys", [Forbid("髒")]).run("寫")
    assert result.passed and not result.fallback and result.revisions == 1 and result.text == "乾淨的版本"


def test_fallback_after_revisions_used_up():
    words = iter(["髒", "亂", "差"])                      # 每次犯不同的錯：用完重寫次數才退回模板

    class Forbids(Hook):
        name = "forbid"
        def check_output(self, out, ctx):
            return [f"不能出現「{w}」" for w in "髒亂差" if w in out]
    llm = ScriptedLLM(lambda s, m, t: LLMResponse([text("有" + next(words))]))
    result = AgentLoop(llm, registry(), "sys", [Forbids()], Limits(max_revisions=2), fallback=lambda: "範本").run("寫")
    assert result.fallback and result.passed and result.text == "範本" and result.revisions == 2 and llm.calls == 3
    assert not result.stalled and len(result.rejected) == 3


def test_stall_stops_revising_early():
    """同樣的錯連續出現兩次，代表模型改不了：不再浪費第三次呼叫。"""
    llm = ScriptedLLM(lambda s, m, t: LLMResponse([text("一直有髒字")]))
    result = AgentLoop(llm, registry(), "sys", [Forbid("髒")], Limits(max_revisions=2), fallback=lambda: "範本").run("寫")
    assert result.fallback and result.stalled and result.text == "範本" and llm.calls == 2
    assert any(t["type"] == "fallback" and "重複" in t["reason"] for t in result.trace)


def test_repair_message_is_structured():
    from riichi_tutor.agent.harness import repair_message
    first = repair_message(["[claims] 「5s 是現物」與計算結果不符（實際：不是）"], 1)
    second = repair_message(["[number_grounding] 數字 31.0% 不在任何工具結果裡"], 2)
    assert "照正確值改寫" in first and "實際：不是" in first
    assert "重新呼叫工具" in second and "其他段落一字不改" in second


def test_salvage_keeps_passing_sections():
    """模型只有一段出錯時，只換掉那一段；其他段落保留模型寫的內容。"""
    class NoBad(Hook):
        name = "nobad"
        def check_output(self, out, ctx):
            return ["含錯誤"] if "錯誤" in out else []
    model = "### 甲\n模型寫的甲\n\n### 乙\n錯誤的乙\n\n### 丙\n模型寫的丙"
    template = "### 甲\n範本甲\n\n### 乙\n範本乙\n\n### 丙\n範本丙"
    llm = ScriptedLLM(lambda s, m, t: LLMResponse([text(model)]))
    result = AgentLoop(llm, registry(), "sys", [NoBad()], Limits(max_revisions=1), fallback=lambda: template).run("寫")
    assert result.passed and result.fallback and result.salvaged_sections == 2
    assert "模型寫的甲" in result.text and "範本乙" in result.text and "模型寫的丙" in result.text
    assert any(t["type"] == "salvage" and t["replaced"] == ["乙"] for t in result.trace)


def test_fallback_on_model_error_and_tool_budget():
    def broken(system, messages, tools):
        raise RuntimeError("服務掛了")
    result = AgentLoop(ScriptedLLM(broken), registry(), "sys", fallback=lambda: "範本").run("寫")
    assert result.fallback and result.text == "範本"

    def greedy(system, messages, tools):
        return LLMResponse([tool_use("double", {"x": 1}, len(messages))], "tool_use")
    result = AgentLoop(ScriptedLLM(greedy), registry(), "sys", limits=Limits(max_tool_calls=3, max_turns=10),
                       fallback=lambda: "範本").run("寫")
    assert result.fallback and result.tool_calls == 3


def test_pre_tool_hook_blocks_call():
    class Block(Hook):
        name = "block"

        def pre_tool(self, tool, arguments, ctx):
            return "不准"

    def policy(system, messages, tools):
        results = last_tool_results(messages)
        if not results:
            return LLMResponse([tool_use("double", {"x": 2})], "tool_use")
        return LLMResponse([text("被擋了" if "error" in results["double"] else "沒被擋")])
    result = AgentLoop(ScriptedLLM(policy), registry(), "sys", [Block()]).run("go")
    assert result.text == "被擋了" and not result.ledger.numbers


def reply(*parts, cached=0):
    """Gemini REST 回應的格式。"""
    return {"candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 5, "cachedContentTokenCount": cached}}


def gemini(responses, **options):
    """真的 google-genai 用戶端，只把網路換成假的：驗證送出去的 JSON 與回應的解析。"""
    genai = pytest.importorskip("google.genai")
    httpx = pytest.importorskip("httpx")
    sent, queue = [], list(responses)

    def handler(request):
        sent.append(json.loads(request.content))
        status, body = queue.pop(0)
        return httpx.Response(status, json=body)
    client = genai.Client(api_key="test", vertexai=False, http_options=genai.types.HttpOptions(
        httpx_client=httpx.Client(transport=httpx.MockTransport(handler))))
    return GeminiLLM(model="test-model", client=client, **options), sent


CALL = {"functionCall": {"name": "double", "args": {"x": 5}}, "thoughtSignature": "c2ln"}


def test_gemini_request_and_response_format():
    llm, sent = gemini([(200, reply({"text": "好"}, CALL, cached=80))])
    response = llm.complete("固定的系統指示", [{"role": "user", "content": "hi"}], registry().specs())
    assert sent[0]["systemInstruction"]["parts"][0]["text"] == "固定的系統指示"
    assert sent[0]["tools"][0]["functionDeclarations"][0]["name"] == "double"
    assert response.text == "好" and response.tool_uses[0]["name"] == "double" and response.stop_reason == "tool_use"
    assert response.usage == {"input_tokens": 100, "output_tokens": 5, "cached_tokens": 80}


def test_gemini_retries_only_transient_errors():
    waits, error = [], {"error": {"code": 0, "message": "x", "status": "x"}}
    llm, sent = gemini([(429, error), (503, error), (200, reply({"text": "好"}))], sleep=waits.append)
    assert llm.complete("s", [{"role": "user", "content": "hi"}]).text == "好"
    assert len(sent) == 3 and len(waits) == 2 and waits[1] > waits[0]
    llm, sent = gemini([(400, error)], sleep=waits.append)
    with pytest.raises(Exception):
        llm.complete("s", [{"role": "user", "content": "hi"}])
    assert len(sent) == 1 and len(waits) == 2


def test_harness_with_gemini_end_to_end():
    """完整迴圈：第一輪要求工具，第二輪帶著工具結果與原樣的 thoughtSignature 回去，得到文字。"""
    llm, sent = gemini([(200, reply(CALL)), (200, reply({"text": "10"}))])
    result = AgentLoop(llm, registry(), "sys").run("go", HookContext(ledger=FactLedger()))
    assert result.text == "10" and result.passed and len(sent) == 2
    model, tool = sent[1]["contents"][-2:]
    assert model["role"] == "model" and model["parts"][0]["thoughtSignature"] == "c2ln"
    assert tool["parts"][0]["functionResponse"]["name"] == "double"
    assert "10" in tool["parts"][0]["functionResponse"]["response"]["result"]
