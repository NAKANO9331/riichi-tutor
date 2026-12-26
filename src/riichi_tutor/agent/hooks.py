"""harness 的 hook：在工具呼叫前後與輸出前，用程式碼做硬性檢查。

比在 prompt 裡寫「請勿編造」可靠：違規的輸出會被擋下、附上原因退回模型重寫，
重寫次數用完就由 harness 改用離線模板，學習者永遠不會看到沒通過檢查的內容。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import claims as claim_check
from . import tiles
from .tools import FactLedger

SECTIONS = ("### 判斷摘要", "### 候選比較", "### 牌效分析", "### 攻守與場況", "### 下一巡思考", "### 反思題")


@dataclass
class HookContext:
    ledger: FactLedger
    position: dict | None = None
    chosen: str | None = None
    extra_numbers: set = field(default_factory=set)


class Hook:
    name = "hook"
    scope = "text"          # "text"：可逐段檢查；"document"：只對整篇有意義（格式、長度）

    def pre_tool(self, tool: str, arguments: dict, ctx: HookContext) -> str | None:
        """回傳字串代表擋下這次工具呼叫，字串是原因。"""
        return None

    def check_output(self, text: str, ctx: HookContext) -> list[str]:
        return []


class AnswerLeakGuard(Hook):
    """作答前：不得提到推薦打法、Q 值或名次；揭曉用的工具一律擋下（工具層之外的第二道防線）。"""
    name = "answer_leak"
    BLOCKED_TOOLS = ("analyze_discards", "tile_efficiency")
    SCORE_WORDS = re.compile(r"Q\s*值?\s*[-−]?\d|推薦|首選|名次|第\s*\d+\s*名|放銃率\s*\d")

    def __init__(self, recommended: str):
        self.recommended = tiles.base(recommended)

    def pre_tool(self, tool, arguments, ctx):
        if tool in self.BLOCKED_TOOLS:
            return f"作答前不能使用 {tool}"
        return None

    def check_output(self, text, ctx):
        problems = []
        if re.search(rf"(?<![0-9]){re.escape(self.recommended)}(?![家風場]|\d*局)", text):   # 「東家」「東2局」不算
            problems.append(f"作答前提到了推薦打法 {self.recommended}")
        if self.SCORE_WORDS.search(text):
            problems.append("作答前不能引用評分、名次或放銃率")
        return problems


class NumberGrounding(Hook):
    """解說中的小數、百分比、枚數與種數都必須出現在本輪的工具結果裡。"""
    name = "number_grounding"
    NUMBER = re.compile(r"(?<![0-9.])([-−]?\d+(?:\.\d+)?)\s*(%|枚|種)?")
    POLICY = {0.5}            # 系統規則中的常數（可接受門檻）

    def _scan(self, text, ctx):
        """逐一找出沒有出處的數字：(位置, 訊息)。引用學習者的話不算。"""
        known = set(ctx.ledger.numbers) | set(ctx.extra_numbers) | self.POLICY
        for match in self.NUMBER.finditer(claim_check.mask_quotes(text)):
            raw, unit = match.group(1), match.group(2)
            if "." not in raw and unit is None:
                continue          # 巡目、局數、名次等整數由其他檢查負責
            value = float(raw.replace("−", "-"))
            decimals = len(raw.split(".")[1]) if "." in raw else 0
            tolerance = 0.5 * 10 ** -decimals + 1e-9      # 顯示時四捨五入造成的誤差
            if unit == "%":
                ok = any(abs(value - k * 100) <= tolerance or abs(value - k) <= tolerance for k in known)
            else:
                ok = any(abs(value - k) <= tolerance for k in known)
            if not ok:
                yield match.start(), f"數字 {raw}{unit or ''} 不在任何工具結果裡"

    def check_output(self, text, ctx):
        return sorted({message for _, message in self._scan(text, ctx)})

    def offending(self, text, ctx) -> list[int]:
        return [start for start, _ in self._scan(text, ctx)]


class ClaimVerifier(Hook):
    """把解說拆成現物、筋、向聽、進張、放銃率、推薦、名次等說法，逐條用計算核對。"""
    name = "claims"

    def __init__(self, rules=()):
        self.rules = tuple(rules)           # 自進化學到的句型：只增加檢查

    def check_output(self, text, ctx):
        if ctx.position is None:
            return []
        _, wrong = claim_check.check(text, ctx.position, ctx.chosen, self.rules)
        return [verdict.message() for verdict in wrong]


class SectionFormat(Hook):
    name = "format"
    scope = "document"

    def __init__(self, sections=SECTIONS):
        self.sections = sections

    def check_output(self, text, ctx):
        missing = [s for s in self.sections if s not in text]
        return [f"缺少段落：{'、'.join(s.strip('# ') for s in missing)}"] if missing else []


class LengthLimit(Hook):
    name = "length"
    scope = "document"

    def __init__(self, max_chars: int):
        self.max_chars = max_chars

    def check_output(self, text, ctx):
        return [f"太長（{len(text)} 字，上限 {self.max_chars}）"] if len(text) > self.max_chars else []
