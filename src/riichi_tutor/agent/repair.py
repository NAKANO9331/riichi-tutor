"""自修復：錯誤發生時，先用確定性的方法就地修好，修不好才退回範本。

1. autofix：驗證器已經算出正確值，數字類的錯直接代入；語意類的錯（現物、筋、多寡比較）
   或帶有因果推論的句子，改數字會讓理由不通順，就刪掉整句。修完必須重新通過所有 hook。
2. CircuitBreaker：模型服務連續失敗時暫停呼叫（立刻用範本，不讓學習者等逾時），冷卻後自動試一次恢復。

另外兩種自修復放在各自的模組：工具參數修正與暫時性錯誤重試在 tools.ToolRegistry.call；
學習者資料的損毀隔離與重算在 learner.LearnerStore。
"""
from __future__ import annotations

import re
import threading
import time
from typing import Callable

from . import claims as claim_check
from .hooks import NumberGrounding
from .prose import clean

# ---------------------------------------------------------------- 解說自動修正

SENTENCE = re.compile(r"[^。\n]*(?:。|\n|$)")
CAUSAL = re.compile(r"所以|因此|因而|因為|由於|代表|表示|可見|意味|才會|於是")
DANGLING = re.compile(r"^\s*(?:所以|因此|因而|可見|這樣|也就是說|換句話說|於是)")
MAX_EDITS = 4
MAX_REMOVED = 0.3               # 刪掉超過三成就不算修好，交給範本


def _number(raw_text: str, value: float, last: bool = True) -> str:
    """把句中的數字換成正確值，小數位數照原本的寫法。"""
    found = list(re.finditer(r"[-−]?\d+(?:\.\d+)?", raw_text))
    match = found[-1 if last else 0]
    raw = match.group(0)
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    return raw_text[:match.start()] + f"{value:.{decimals}f}" + raw_text[match.end():]


def corrected(verdict, following: str = "") -> str | None:
    """用正確值改寫這個說法；沒有安全的改寫方式時回傳 None（改為刪句）。"""
    claim, actual = verdict.claim, verdict.actual
    if claim.kind == "label":                    # 標籤貼錯牌：拿掉標籤，名次與 Q 值保留
        return re.sub(r"\s*[（(][^（(]*[）)]$", "", claim.text)
    if actual is None or claim.rule or claim.shared:
        return None
    if claim.kind in ("q_value", "gap", "deal_in", "rank", "turn"):
        value = claim.text.rstrip("% ")
        return _number(value, float(actual)) + claim.text[len(value):]
    if claim.kind == "rank_line":
        # 名次、牌、Q 值三者應互相吻合：Q 值與名次對得上時錯的是牌，否則錯的是名次
        rank, at_rank = actual
        shown = re.match(r"\s*[：:]\s*Q\s*([-−]?\d+\.\d+)", following)
        if shown and at_rank and claim_check._close(shown.group(1).replace("−", "-"), at_rank["q"]):
            return re.sub(claim_check.TILE + r"$", at_rank["tile"], claim.text)
        return _number(claim.text, float(rank), last=False)
    if claim.kind in ("shanten", "now_shanten"):
        return re.sub(r"[\d一二兩三四五六]\s*向聽|聽牌", "聽牌" if actual == 0 else f"{actual} 向聽", claim.text)
    if claim.kind == "acceptance":
        return re.sub(r"\d+\s*種[\s、，,共合計有效進張牌]*\d+\s*枚", f"{actual[0]} 種 {actual[1]} 枚", claim.text)
    if claim.kind == "accept_tiles":
        return claim.text[:re.search(claim_check.TILE, claim.text).start()] + "、".join(actual)
    if claim.kind in ("severity", "category"):
        return claim.text.replace(claim.value, str(actual))
    if claim.kind in ("recommended", "played"):
        return re.sub(claim_check.TILE + r"$", str(actual), claim.text)
    return None


def _sentence_at(text: str, index: int) -> tuple[int, int]:
    for match in SENTENCE.finditer(text):
        if match.start() <= index < match.end():
            return match.span()
    return index, len(text)


def _remove(text: str, start: int, end: int) -> str:
    """刪掉一句；後面緊接著「所以／因此…」的句子失去依據，一併刪掉。換行保留，段落標題不動。"""
    tail = "\n" if text[start:end].endswith("\n") else ""
    while not tail:
        follow = SENTENCE.match(text, end)
        if not follow or not DANGLING.match(follow.group(0)):
            break
        end = follow.end()
        tail = "\n" if follow.group(0).endswith("\n") else ""
    return text[:start] + (tail if start and text[start - 1] != "\n" else "") + text[end:]


def autofix(text: str, ctx, rules=()) -> tuple[str | None, list[dict]]:
    """回傳（修好的文字或 None, 修改紀錄）。只處理事實錯誤；呼叫端必須再跑一次所有 hook。"""
    if ctx.position is None:
        return None, []
    text = clean(text)                  # 驗證時的位置以清過粗體的文字為準
    original, edits = text, []
    grounding = NumberGrounding()
    for _ in range(MAX_EDITS + 1):
        _, wrong = claim_check.check(text, ctx.position, ctx.chosen, rules)
        if wrong:
            verdict = min(wrong, key=lambda v: v.claim.span)
            start, end = verdict.claim.span
            s0, s1 = _sentence_at(text, start)
            replacement = None if CAUSAL.search(text[s0:s1]) else corrected(verdict, text[end:end + 20])
            if replacement is not None and replacement != text[start:end]:
                edits.append({"action": "replace", "from": text[start:end], "to": replacement})
                text = text[:start] + replacement + text[end:]
            else:
                edits.append({"action": "remove", "from": text[s0:s1].strip()})
                text = _remove(text, s0, s1)
        else:
            bad = grounding.offending(text, ctx)
            if not bad:
                break
            s0, s1 = _sentence_at(text, bad[0])
            edits.append({"action": "remove", "from": text[s0:s1].strip()})
            text = _remove(text, s0, s1)
        if len(edits) > MAX_EDITS or len(text) < len(original) * (1 - MAX_REMOVED):
            return None, edits
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if re.search(r"^### .+\n+(?=### |\Z)", text + "\n", re.M):      # 有段落被刪空：交給逐段保留處理
        return None, edits
    return (text if edits else None), edits


# ---------------------------------------------------------------- 模型服務熔斷

class CircuitOpen(RuntimeError):
    pass


class CircuitBreaker:
    """包住任何 LLM。連續失敗 threshold 次就斷路 cooldown 秒；之後放一個請求試探，成功才恢復。

    backups：主模型斷路或失敗時依序改用的備援模型。
    """

    def __init__(self, primary, backups=(), threshold: int = 3, cooldown: float = 30.0,
                 clock: Callable[[], float] = time.monotonic):
        self.models = [primary, *backups]
        self.threshold, self.cooldown, self.clock = threshold, cooldown, clock
        self.failures = [0] * len(self.models)
        self.opened_at: list[float | None] = [None] * len(self.models)
        self.probing = [False] * len(self.models)
        self.lock = threading.Lock()
        self.events: list[str] = []
        self.name = f"breaker:{getattr(primary, 'name', 'llm')}"

    def state(self, index: int = 0) -> str:
        if self.opened_at[index] is None:
            return "closed"
        return "half_open" if self.clock() - self.opened_at[index] >= self.cooldown else "open"

    def _admit(self, index: int) -> bool:
        with self.lock:
            state = self.state(index)
            if state == "closed":
                return True
            if state == "half_open" and not self.probing[index]:
                self.probing[index] = True
                self.events.append(f"probe:{index}")
                return True
            return False

    def _settle(self, index: int, ok: bool) -> None:
        with self.lock:
            self.probing[index] = False
            if ok:
                if self.opened_at[index] is not None:
                    self.events.append(f"recovered:{index}")
                self.failures[index], self.opened_at[index] = 0, None
                return
            self.failures[index] += 1
            if self.failures[index] >= self.threshold or self.opened_at[index] is not None:
                self.opened_at[index] = self.clock()
                self.events.append(f"opened:{index}")

    def complete(self, *args, **kwargs):
        last = None
        for index, model in enumerate(self.models):
            if not self._admit(index):
                continue
            try:
                response = model.complete(*args, **kwargs)
            except Exception as error:  # noqa: BLE001  任何失敗都計入，改試下一個模型
                self._settle(index, False)
                last = error
                continue
            self._settle(index, True)
            return response
        raise last or CircuitOpen("模型服務暫停中，先使用範本")
