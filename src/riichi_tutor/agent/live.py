"""教練 agent 與原系統（app.py）的接點。

原系統的 analysis_payload 已經包含驗證需要的一切（手牌、牌河、Q 值、進張、放銃率），
這裡只負責換成 agent 的局面格式，再提供三件事：
  explain()   文字教練寫的解說先逐句核對：能就地改的直接改、改不了就要求重寫一次、再不行換成內建解說
  dispute()   學習者說解說有錯時，重新計算後回答
  grade()     作答理由評分（0–2）
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import claims as claim_check
from . import tiles
from .feedback import adjudicate
from .harness import repair_message, salvage, split_sections
from .hooks import ClaimVerifier, HookContext, NumberGrounding
from .repair import autofix
from .subagents import grade_reason
from .tools import FactLedger

SECTIONS = ("判斷摘要", "候選比較", "牌效分析", "攻守與場況", "下一巡思考", "反思題")
MIN_CHARS = 200                      # 低於這個長度代表解說沒寫完
HOOKS = (NumberGrounding(), ClaimVerifier())

SPELLED = re.compile(r"(赤|紅)?([1-9一二三四五六七八九])\s*([萬筒餅索條])(?!子)")


def normalize_names(text: str) -> str:
    """「五索」「5筒」統一成系統的寫法 5s、5p，與畫面上的 Q 值標示一致，也才核對得到。"""
    def swap(match):
        name = tiles.normalize_tile(match.group(2) + match.group(3))
        return ("赤" if match.group(1) else "") + name
    return SPELLED.sub(swap, text)


def position_from_payload(payload: dict) -> dict | None:
    """資料不足以核對時（例如外部呼叫只給部分欄位）回傳 None。"""
    needed = ("hand", "players", "legal_discards_by_q", "chosen_tile", "recommended_tile")
    if any(not payload.get(key) for key in needed):
        return None
    if len(payload["hand"]) + 3 * len(payload.get("own_open_melds") or []) != 14:
        return None
    best = {}
    for item in payload["legal_discards_by_q"]:              # 5p 與赤5p 視為同一種牌，取評分較高的一張
        name = tiles.base(item["tile"])
        if name not in best or item["q"] > best[name]["q"]:
            best[name] = {"tile": name, "q": item["q"]}
    # 同分時把系統實際推薦的那張排在前面
    top = tiles.base(payload["recommended_tile"])
    order = sorted(best.values(), key=lambda item: (-item["q"], item["tile"] != top))
    evidence = payload.get("risk_evaluation") or {}
    risk = {tiles.base(payload[key]): evidence[side] for key, side in
            (("recommended_tile", "recommended"), ("chosen_tile", "chosen")) if evidence.get(side)}
    return {
        "id": "live",
        **{key: payload.get(key) for key in
           ("round", "stage", "turn_number", "tiles_remaining", "dora_indicators", "hand", "players", "own_open_melds")},
        "legal_discards_by_q": order,
        "raw_order": sorted(payload["legal_discards_by_q"], key=lambda item: -item["q"]),
        "chosen_name": payload["chosen_tile"],
        "risk_by_tile": risk,
        # 等級與類型以原系統的判定為準，不重新計算
        "diagnosis": {key: payload[key] for key in ("severity", "category", "q_gap") if key in payload},
        "tags": [],
    }


def _derived_numbers(payload: dict) -> set:
    """解說可以引用的差值：Q 差、放銃率差、進張差。"""
    out = set()
    qs = [item["q"] for item in payload.get("legal_discards_by_q") or []]
    out |= {round(a - b, 4) for a in qs for b in qs}
    evidence = payload.get("risk_evaluation") or {}
    if evidence:
        a, b = evidence["chosen"], evidence["recommended"]
        out |= {round(abs(a[key] - b[key]), 4) for key in a}
        out |= {0.0}
    acceptance = [item for item in (payload.get("tile_acceptance") or {}).values() if item]
    out |= {abs(a[key] - b[key]) for a in acceptance for b in acceptance for key in ("count", "kinds")}
    return out


def context(payload: dict, position: dict) -> HookContext:
    ledger = FactLedger()
    ledger.add("payload", payload)
    ctx = HookContext(ledger=ledger, position=position, chosen=payload["chosen_tile"])
    ctx.extra_numbers = _derived_numbers(payload)
    return ctx


def problems_of(text: str, ctx: HookContext) -> list[str]:
    found = [f"[{hook.name}] {p}" for hook in HOOKS for p in hook.check_output(text, ctx)]
    missing = [name for name in SECTIONS if f"### {name}" not in text]
    if missing:
        found.append("[format] 缺少段落：" + "、".join(missing))
    elif any(not body.strip() for body in split_sections(text).values()) or len(text) < MIN_CHARS:
        found.append("[format] 有段落沒有寫完")
    return found


@dataclass
class Explanation:
    text: str
    source: str = "builtin"          # coach：文字教練；builtin：內建解說
    checked: int = 0                 # 核對了幾個說法
    fixed: int = 0                   # 改正幾個數字
    removed: int = 0                 # 刪掉幾句
    replaced: list = field(default_factory=list)       # 換成內建內容的段落
    rejected: list = field(default_factory=list)       # 被擋下的版本 [(原文, 問題)]
    unchecked: list = field(default_factory=list)      # 看起來在陳述事實、但沒有核對到的句子

    def summary(self) -> dict | None:
        """給畫面顯示的核對結果；內建解說的數字本來就由系統算出，不另外標示。"""
        if self.source != "coach":
            return None
        return {"checked": self.checked, "fixed": self.fixed, "removed": self.removed, "replaced": self.replaced}


def explain(payload: dict, write, builtin) -> Explanation:
    """write(feedback) → 文字教練的草稿或 None；feedback 為 None 代表第一次寫。builtin() → 內建解說。"""
    fallback = builtin()
    position = position_from_payload(payload)
    draft = write(None)
    if not draft:
        return Explanation(fallback)
    draft = normalize_names(draft)
    if position is None:
        return Explanation(draft, "coach")
    ctx = context(payload, position)
    rejected = []

    def done(text, edits=(), replaced=()):
        verdicts, _ = claim_check.check(text, position, payload["chosen_tile"])
        return Explanation(text, "coach", len(verdicts), sum(e["action"] == "replace" for e in edits),
                           sum(e["action"] == "remove" for e in edits), list(replaced), rejected,
                           claim_check.coverage(text)["unchecked"])

    for attempt in (1, 2):
        problems = problems_of(draft, ctx)
        if not problems:
            return done(draft)
        rejected.append((draft, problems))
        # 就地修正比重寫快得多；只有修不好才再請文字教練寫一次
        fixed, edits = autofix(draft, ctx)
        if fixed and not problems_of(fixed, ctx):
            return done(fixed, edits)
        if attempt == 1:
            again = write({"draft": draft, "message": repair_message(problems, 1)})
            if not again:
                break
            draft = normalize_names(again)
    merged, kept, replaced = salvage(draft, fallback, HOOKS, ctx)
    if merged and kept and not problems_of(merged, ctx):
        return done(merged, replaced=replaced)
    return Explanation(fallback, rejected=rejected)


def dispute(payload: dict, explanation: str, message: str) -> dict:
    position = position_from_payload(payload)
    message = normalize_names(message)
    if position is None:
        return {"status": "needs_review", "evidence": [], "reply": "這題的資料不足以重新計算，已記錄下來。"}
    return adjudicate(message, explanation, position, payload["chosen_tile"])


def grade(payload: dict, reason: str) -> dict | None:
    """沒有填理由就不評分。"""
    reason = normalize_names((reason or "").strip())
    position = position_from_payload(payload)
    if not reason or position is None:
        return None
    result = grade_reason(reason, position, payload["chosen_tile"])
    return {"score": result.score, "note": result.note, "wrong": result.wrong_claims}


def ground_numbers(text: str, data) -> str:
    """整場複盤沒有單一局面可以逐句核對，只檢查數字：小數、百分比、枚數不在資料裡的句子刪掉。"""
    ledger = FactLedger()
    ledger.add("match", data)
    fixed, _ = autofix_numbers(text, HookContext(ledger=ledger))
    return fixed


def autofix_numbers(text: str, ctx: HookContext) -> tuple[str, int]:
    from .repair import _remove, _sentence_at
    hook, removed = NumberGrounding(), 0
    while (bad := hook.offending(text, ctx)):
        start, end = _sentence_at(text, bad[0])
        text, removed = _remove(text, start, end), removed + 1
    return re.sub(r"\n{3,}", "\n\n", text).strip(), removed
