"""agent 迴圈：模型 ↔ 工具 ↔ hook。

- 互不相依的工具呼叫平行執行；
- 上限：最多幾輪、幾次工具呼叫、幾次重寫，避免無限循環與失控成本；
- 輸出前跑所有 hook，違規就把原因當成使用者訊息退回，讓模型修正；
- 退回訊息是結構化的：哪個檢查、哪句話、正確值是什麼、該怎麼修（刪掉或查工具），比只說「有錯」好修；
- 自動修正（repair）：模型重寫一次仍有錯時，用驗證器算出的正確值就地修好，再跑一次所有 hook；
- 停滯偵測：模型連續兩次犯同樣的錯，代表它改不了，不再浪費重寫次數；
- 重寫用完、模型出錯或超過上限時，呼叫 fallback（離線模板）。若模型最後一版只有部分段落出錯，
  只把出錯的段落換成模板對應段落（salvage），通過檢查的段落保留模型的寫法；
- 每一步寫進 trace，可重播 agent 的決策過程；monitors 在結束時記錄品質指標（例如說法覆蓋率）。
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable

from .hooks import Hook, HookContext
from .llm import LLM
from .tools import FactLedger, ToolRegistry, compact


@dataclass
class Limits:
    max_turns: int = 6
    max_tool_calls: int = 12
    max_revisions: int = 2
    max_tokens: int = 1500


@dataclass
class AgentResult:
    text: str
    passed: bool
    fallback: bool
    revisions: int
    tool_calls: int
    turns: int
    violations: list
    trace: list
    usage: dict
    ledger: FactLedger
    seconds: float
    salvaged_sections: int = 0          # fallback 時保留了幾段模型寫的內容（0 = 整篇換成模板）
    stalled: bool = False
    edits: list = field(default_factory=list)      # 自動修正做了哪些修改；空清單代表沒有動用
    rejected: list = field(default_factory=list)   # 被 hook 退回的版本 [(text, problems)]，交給 FailureLog


@dataclass
class AgentLoop:
    llm: LLM
    tools: ToolRegistry
    system: str
    hooks: list[Hook] = field(default_factory=list)
    limits: Limits = field(default_factory=Limits)
    fallback: Callable[[], str] | None = None
    parallel: bool = True
    name: str = "agent"
    salvage: bool = True
    repair: Callable | None = None                    # (text, ctx) → (修好的文字或 None, 修改紀錄)
    repair_after: int = 1                             # 模型重寫幾次後才動用自動修正
    monitors: list = field(default_factory=list)      # [(名稱, text → dict)]，只記錄、不阻擋

    def run(self, prompt: str, ctx: HookContext | None = None, ledger: FactLedger | None = None) -> AgentResult:
        started = time.perf_counter()
        ledger = ledger or (ctx.ledger if ctx else None) or FactLedger()
        ctx = ctx or HookContext(ledger=ledger)
        ctx.ledger = ledger
        messages: list[dict] = [{"role": "user", "content": prompt}]
        trace: list[dict] = []
        usage = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0}
        tool_calls = revisions = turns = 0
        violations: list[list[str]] = []
        state = {"candidate": None, "salvaged": 0, "stalled": False, "rejected": [], "edits": []}

        def log(kind, **data):
            trace.append({"agent": self.name, "t": round(time.perf_counter() - started, 4), "type": kind, **data})

        def finish(text, passed, fallback=False):
            for name, monitor in self.monitors:
                log("monitor", name=name, value=monitor(text))
            log("finish", passed=passed, fallback=fallback, chars=len(text), salvaged=state["salvaged"])
            return AgentResult(text, passed, fallback, revisions, tool_calls, turns, violations, trace, usage, ledger,
                               round(time.perf_counter() - started, 4), state["salvaged"], state["stalled"], state["edits"],
                               state["rejected"])

        def use_fallback(reason):
            log("fallback", reason=reason)
            if self.fallback is None:
                return finish("", False, fallback=True)
            template = self.fallback()
            if self.salvage and state["candidate"]:
                merged, kept, replaced = salvage(state["candidate"], template, self.hooks, ctx)
                if merged is not None and kept and not self._violations(merged, ctx):
                    state["salvaged"] = kept
                    log("salvage", kept=kept, replaced=replaced)
                    return finish(merged, True, fallback=True)
            return finish(template, not self._violations(template, ctx), fallback=True)

        while True:
            turns += 1
            if turns > self.limits.max_turns:
                return use_fallback("超過最多輪數")
            try:
                response = self.llm.complete(self.system, messages, self.tools.specs(), self.limits.max_tokens)
            except Exception as error:  # noqa: BLE001  模型服務出錯時不中斷教學
                return use_fallback(f"模型錯誤：{type(error).__name__}")
            for key, value in (response.usage or {}).items():
                usage[key] = usage.get(key, 0) + value
            log("model", stop=response.stop_reason, tool_uses=[b["name"] for b in response.tool_uses],
                usage=response.usage)
            messages.append({"role": "assistant", "content": response.content})

            if response.tool_uses:
                if tool_calls + len(response.tool_uses) > self.limits.max_tool_calls:
                    return use_fallback("超過工具呼叫上限")
                results = self._run_tools(response.tool_uses, ctx, ledger, log)
                tool_calls += len(response.tool_uses)
                if turns >= self.limits.max_turns - 2:               # 快用完輪數還在查：提醒直接作答，避免整篇改用範本
                    results[-1]["content"] += "\n[提示] 資料已經足夠，下一則請直接輸出完整內容，不要再呼叫工具。"
                messages.append({"role": "user", "content": results})
                continue

            text = response.text.strip()
            problems = self._violations(text, ctx)
            if not problems:
                return finish(text, True)
            state["candidate"] = text
            state["rejected"].append((text, problems))
            stalled = bool(violations) and set(problems) == set(violations[-1])
            violations.append(problems)
            log("violation", problems=problems, stalled=stalled)
            state["stalled"] = stalled
            if self.repair and (stalled or revisions >= min(self.repair_after, self.limits.max_revisions)):
                fixed, edits = self.repair(text, ctx)
                accepted = fixed is not None and not self._violations(fixed, ctx)
                log("repair", accepted=accepted, edits=edits)
                if accepted:
                    state["edits"] = edits
                    return finish(fixed, True)
            if stalled:
                return use_fallback("同樣的錯誤重複出現")
            if revisions >= self.limits.max_revisions:
                return use_fallback("重寫次數用完")
            revisions += 1
            messages.append({"role": "user", "content": repair_message(problems, revisions)})

    def _violations(self, text: str, ctx: HookContext) -> list[str]:
        problems = []
        for hook in self.hooks:
            problems += [f"[{hook.name}] {p}" for p in hook.check_output(text, ctx)]
        return problems

    def _run_tools(self, uses, ctx, ledger, log):
        def one(block):
            for hook in self.hooks:
                reason = hook.pre_tool(block["name"], block["input"], ctx)
                if reason:
                    return block, {"error": f"已被 {hook.name} 擋下：{reason}"}, True
            return block, self.tools.call(block["name"], block["input"], ledger), False

        if self.parallel and len(uses) > 1:
            with ThreadPoolExecutor(max_workers=min(4, len(uses))) as pool:
                outcomes = list(pool.map(one, uses))
        else:
            outcomes = [one(block) for block in uses]
        results = []
        for block, result, blocked in outcomes:
            log("tool", name=block["name"], input=block["input"], blocked=blocked, error=result.get("error") if isinstance(result, dict) else None)
            results.append({"type": "tool_result", "tool_use_id": block["id"], "content": compact(result),
                            **({"is_error": True} if isinstance(result, dict) and "error" in result else {})})
        return results


REPAIR_RULES = {
    "number_grounding": "數字必須來自工具結果：重新呼叫工具查證，查不到就刪掉那個數字",
    "claims": "括號內是計算出的正確值：照正確值改寫，或刪掉那句",
    "answer_leak": "作答前不能透露答案或評分：改成引導性的問題",
    "format": "補上缺少的段落標題",
    "length": "刪減內容，保留結論與理由",
}


def repair_message(problems: list[str], attempt: int) -> str:
    """把 hook 的違規整理成可執行的修正指示。第二次起要求只改出錯的句子，避免模型整篇重寫又引入新錯誤。"""
    names = sorted({m.group(1) for m in (re.match(r"\[(\w+)\]", p) for p in problems) if m})
    lines = ["[檢查未通過] 以下問題由程式驗證，不是建議："] + [f"- {p}" for p in problems]
    lines += ["修正方式："] + [f"- {REPAIR_RULES[n]}" for n in names if n in REPAIR_RULES]
    lines.append("只修改出錯的句子，其他段落一字不改，輸出完整內容。" if attempt > 1
                 else "修正後輸出完整內容。")
    return "\n".join(lines)


SECTION = re.compile(r"^### .+$", re.M)


def split_sections(text: str) -> dict:
    heads = list(SECTION.finditer(text))
    return {m.group(0): text[m.end():(heads[i + 1].start() if i + 1 < len(heads) else len(text))].strip("\n")
            for i, m in enumerate(heads)}


def salvage(candidate: str, template: str, hooks, ctx):
    """逐段檢查模型的最後一版：通過的段落保留，出錯或缺少的段落換成模板的同名段落。

    只有「逐段」有意義的 hook（scope == "text"）才拿來檢查單段；格式、長度等整篇檢查在合併後再跑。
    回傳（合併後全文或 None, 保留段數, 被換掉的段落標題）。
    """
    mine, base = split_sections(candidate), split_sections(template)
    if not base or len(base) < 2:
        return None, 0, []
    out, kept, replaced = [], 0, []
    for head, body in base.items():
        section = mine.get(head)
        ok = section is not None and not any(
            hook.check_output(f"{head}\n{section}", ctx) for hook in hooks if getattr(hook, "scope", "text") == "text")
        if ok:
            kept += 1
        else:
            replaced.append(head.strip("# "))
        out.append(f"{head}\n{section if ok else body}")
    return "\n\n".join(out), kept, replaced
