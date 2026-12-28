"""多供應商：只把網路換成假的，驗證送出去的 JSON 與回應的解析。"""
import json

import pytest

from riichi_tutor import models
from riichi_tutor.agent.harness import AgentLoop
from riichi_tutor.agent.hooks import HookContext
from riichi_tutor.agent.llm import CompatibleLLM, GeminiLLM, OpenAILLM, make_llm
from riichi_tutor.agent.tools import FactLedger

from test_harness import registry

httpx = pytest.importorskip("httpx")


def fake(*responses):
    sent, queue = [], list(responses)

    def handler(request):
        sent.append((request, json.loads(request.content)))
        status, body = queue.pop(0)
        return httpx.Response(status, json=body)
    return httpx.Client(transport=httpx.MockTransport(handler)), sent


def run(llm):
    return AgentLoop(llm, registry(), "sys").run("go", HookContext(ledger=FactLedger()))


REASON = {"type": "reasoning", "id": "rs_1", "summary": []}
CALL = {"type": "function_call", "id": "fc_1", "call_id": "c1", "name": "double", "arguments": '{"x": 5}'}
SAY = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "10"}]}


def test_openai_tool_loop_returns_reasoning_items():
    http, sent = fake((200, {"output": [REASON, CALL]}), (200, {"output": [SAY], "usage": {"input_tokens": 9, "output_tokens": 2}}))
    result = run(OpenAILLM("gpt-6-luna", "k", http, sleep=lambda _: None))
    first, second = sent[0][1], sent[1][1]
    assert result.text == "10" and result.passed and str(sent[0][0].url).endswith("/v1/responses")
    assert "temperature" not in first and first["reasoning"] == {"effort": "low"} and first["tools"][0]["name"] == "double"
    assert second["input"][1:3] == [REASON, CALL]
    assert second["input"][3]["type"] == "function_call_output" and "10" in second["input"][3]["output"]


def test_compatible_tool_loop(monkeypatch):
    monkeypatch.setenv("COACH_BASE_URL", "http://local.test/v1")
    call = {"id": "c1", "type": "function", "function": {"name": "double", "arguments": '{"x": 5}'}}
    http, sent = fake((200, {"choices": [{"message": {"content": None, "tool_calls": [call]}}]}), (200, {"choices": [{"message": {"content": "10"}}]}))
    assert run(CompatibleLLM("m", "k", http)).text == "10"
    assert [m["role"] for m in sent[1][1]["messages"]] == ["system", "user", "assistant", "tool"]


def test_bad_tool_arguments_do_not_crash():
    http, _ = fake((200, {"output": [{**CALL, "arguments": "{oops"}]}), (200, {"output": [SAY]}))
    assert run(OpenAILLM("gpt-6-luna", "k", http)).text == "10"


def test_retry_and_give_up():
    http, sent = fake((429, {}), (200, {"output": [SAY]}))
    assert OpenAILLM("gpt-6-luna", "k", http, sleep=lambda _: None).complete("s", [{"role": "user", "content": "hi"}]).text == "10"
    http, sent = fake((400, {"error": "bad"}))
    with pytest.raises(models.ApiError):
        OpenAILLM("gpt-6-luna", "k", http, sleep=lambda _: None).complete("s", [{"role": "user", "content": "hi"}])
    assert len(sent) == 1


def test_generate_json_uses_strict_schema_and_rejects_truncation(monkeypatch):
    monkeypatch.setenv("COACH_MODEL", "openai:gpt-6-luna")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    schema, answer = models.fields("a", "b"), {"a": "1", "b": "2"}
    ok = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(answer)}]}]}
    http, sent = fake((200, ok), (200, {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []}))
    assert models.generate_json("s", "p", schema, .3, 100, http) == answer
    assert sent[0][1]["text"]["format"]["strict"] is True and "temperature" not in sent[0][1]
    with pytest.raises(ValueError, match="max_output_tokens"):
        models.generate_json("s", "p", schema, .3, 100, http)


def test_selection_and_key_isolation(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert models.spec()[0] == "google" and models.key() == "g"
    monkeypatch.setenv("COACH_MODEL", "openai:gpt-6-luna")
    assert models.key() == "" and isinstance(make_llm(), OpenAILLM) and not isinstance(make_llm(), GeminiLLM)
    monkeypatch.setenv("COACH_MODEL", "gpt-6-luna")
    assert models.key() == ""
