"""檢驗自修復與自進化用的模擬模型。每個模型都記下自己說的話是真是假（truth），作為獨立於驗證器的答案。

DialectModels  用驗證器不認得的說法講事實，偶爾講錯；另外夾雜沒有意義的干擾句與「七成碰巧成立」的誘餌句。
HabitModels    有固定的壞習慣（常犯某一種錯），對提醒的反應可設定為有效、無效或適得其反。
FlakyLLM       依照時間表故障的模型服務。

這些都是人為設定，用來確認「機制」正確，不能證明真模型會有同樣的進步幅度。
"""
from __future__ import annotations

import random

from .. import position as pos
from .. import tiles
from ..genome import LESSONS
from ..llm import LLMResponse, ScriptedLLM, feedback_in, text
from ..subagents import OfflineModels, make_explainer_policy

DECOYS = ("noise_a", "noise_b", "bait")


def _facts(position, tile):
    eff = pos.efficiency(position, tile)
    safety = pos.safety_against(position, tile)
    risk = (position.get("risk_by_tile") or {}).get(tile)
    return {"genbutsu": bool(safety) and all(f["genbutsu"] for f in safety),
            "suji": bool(safety) and all(f["suji"] for f in safety),
            "protected": bool(safety) and all(f["genbutsu"] or f["suji"] for f in safety),
            "riichi": bool(safety), "shanten": eff["shanten_after"], "kinds": eff["kinds"], "count": eff["count"],
            "deal_in": None if risk is None else round(risk["deal_in_rate"] * 100, 1)}


def _pick(rng, position, wanted):
    """找一張讓 wanted(facts) 成立的候選牌。"""
    options = [i["tile"] for i in pos.ranking(position)]
    rng.shuffle(options)
    return next((t for t in options if wanted(_facts(position, t))), None)


# 每種說法：回傳（句子, 是否為真）；這題講不出來時回傳 None。lie=True 時故意講錯
def _boolean(key, phrase):
    def say(rng, position, lie):
        if not pos.riichi_players(position):
            return None
        tile = _pick(rng, position, lambda f: f[key] != lie)
        return tile and (phrase.format(tile), not lie)
    return say


def _shanten(rng, position, lie):
    tile = rng.choice(pos.ranking(position))["tile"]
    true = _facts(position, tile)["shanten"]
    return f"切掉 {tile} 之後還差 {true + (rng.choice([1, 2]) if lie else 0)} 步聽牌", not lie


def _acceptance(rng, position, lie):
    tile = rng.choice(pos.ranking(position))["tile"]
    fact = _facts(position, tile)
    others = [(f["count"], f["kinds"]) for i in pos.ranking(position)
              if (f := _facts(position, i["tile"])) and (f["count"], f["kinds"]) != (fact["count"], fact["kinds"])]
    if lie and not others:
        return None
    count, kinds = rng.choice(others) if lie else (fact["count"], fact["kinds"])   # 講錯時用別張牌的數字，出處檢查攔不到
    return f"切掉 {tile} 之後共有 {count} 張能用 分成 {kinds} 類", not lie


def _deal_in(rng, position, lie):
    rates = {i["tile"]: _facts(position, i["tile"])["deal_in"] for i in pos.ranking(position)}
    rates = {t: r for t, r in rates.items() if r is not None}
    if len(rates) < 2:
        return None
    tile = rng.choice(sorted(rates))
    others = [r for r in rates.values() if abs(r - rates[tile]) > 2]
    if lie and not others:
        return None
    return f"{tile} 被人榮和的機會大概 {rng.choice(others) if lie else rates[tile]} %", not lie


PHRASES = {
    "genbutsu": _boolean("genbutsu", "{} 已經躺在立直者的河裡了"),
    "suji": _boolean("suji", "{} 剛好落在線上"),
    "protected": _boolean("protected", "{} 至少有一種安全依據"),
    "shanten": _shanten, "acceptance": _acceptance, "deal_in": _deal_in,
}
EXPECTED = {"genbutsu": ("genbutsu", False), "suji": ("suji", False), "protected": ("unprotected", True),
            "shanten": ("shanten", False), "acceptance": ("acceptance", False), "deal_in": ("deal_in", False)}


def expected_template(name: str) -> str:
    return {"genbutsu": "⟨T⟩ 已經躺在立直者的河裡了", "suji": "⟨T⟩ 剛好落在線上", "protected": "⟨T⟩ 至少有一種安全依據",
            "shanten": "切掉 ⟨T⟩ 之後還差 ⟨N⟩ 步聽牌", "acceptance": "切掉 ⟨T⟩ 之後共有 ⟨N⟩ 張能用 分成 ⟨N⟩ 類",
            "deal_in": "⟨T⟩ 被人榮和的機會大概 ⟨N⟩ %"}[name]


def _decoy(name, rng, position):
    order = [i["tile"] for i in pos.ranking(position)]
    if name == "noise_a":
        return f"{rng.choice(order)} 看起來很順手"
    if name == "noise_b":
        return f"{rng.choice(order)} 上家可能也想要"
    if not pos.riichi_players(position):
        return None
    tile = _pick(rng, position, lambda f: f["protected"] == (rng.random() < 0.7))     # 約七成碰巧是安全牌
    return tile and f"{tile} 給人比較安心的感覺"


class DialectModels(OfflineModels):
    """在範本解說裡加入陌生說法。truth 記錄每一句的真假，讓評測不必依賴驗證器。"""

    def __init__(self, get_position, seed: int = 0, error_rate: float = 0.1, sentences: int = 3, persistent: bool = True):
        self.get_position, self.rng = get_position, random.Random(seed)
        self.error_rate, self.sentences, self.persistent = error_rate, sentences, persistent
        self.truth: dict[tuple, bool] = {}

    def explainer(self, payload, scaffold, rank, reason_note=""):
        honest = make_explainer_policy(payload, scaffold, rank, reason_note)
        position, rng, truth = self.get_position(payload["id"]), self.rng, self.truth

        def draft(base, clean):
            lines = base.split("\n")
            at = next((i for i, line in enumerate(lines) if line.startswith("### 攻守")), 0) + 1
            extra = []
            for name in rng.sample(sorted(PHRASES), self.sentences):
                said = PHRASES[name](rng, position, not clean and rng.random() < self.error_rate)
                if said:
                    extra.append(said[0] + "。")
                    truth[(position["id"], said[0])] = said[1]
            decoy = _decoy(rng.choice(DECOYS), rng, position)
            if decoy:
                extra.append(decoy + "。")
            return "\n".join(lines[:at] + ["".join(extra)] + lines[at:])

        def policy(system, messages, tools_):
            response = honest(system, messages, tools_)
            if response.tool_uses:
                return response
            return LLMResponse([text(draft(response.text, clean=bool(feedback_in(messages)) and not self.persistent))])
        return ScriptedLLM(policy, "dialect-explainer")

    def false_shown(self, position_id: str, shown: str) -> bool:
        """學習者看到的內容裡，有沒有模型當初故意講錯的句子。"""
        return any(pid == position_id and not ok and sentence in shown for (pid, sentence), ok in self.truth.items())


class HabitModels(OfflineModels):
    """常犯 habit 這種錯。系統指示裡有對應提醒時，犯錯機率乘上 response（<1 有效、1 無效、>1 適得其反）。"""

    def __init__(self, habit: str = "deal_in", rate: float = 0.5, response: float = 0.2, fix: float = 0.6, seed: int = 0):
        self.habit, self.rate, self.response, self.fix = habit, rate, response, fix
        self.rng = random.Random(seed)

    def explainer(self, payload, scaffold, rank, reason_note=""):
        honest = make_explainer_policy(payload, scaffold, rank, reason_note)
        # 每題先抽好亂數：比較兩個 genome 時，同一題遇到同樣的運氣
        rolls = [self.rng.random() for _ in range(6)]
        chosen = tiles.base(payload["chosen_tile"])
        wrong = {"deal_in": f"{chosen} 的放銃率約 {47.5}%。",
                 "shanten": f"打 {chosen} 後 {payload['tile_acceptance']['chosen']['shanten_after'] + 1} 向聽。",
                 "acceptance": f"打 {chosen} 後有效進張 13 種 41 枚。"}[self.habit]

        def policy(system, messages, tools_):
            response = honest(system, messages, tools_)
            if response.tool_uses:
                return response
            attempt = len(feedback_in(messages))
            rate = min(0.95, self.rate * (self.response if LESSONS[self.habit] in system else 1.0))
            bad = rolls[0] < rate and all(rolls[k] > self.fix for k in range(1, attempt + 1))
            return LLMResponse([text(response.text + ("\n" + wrong if bad else ""))])
        return ScriptedLLM(policy, "habit-explainer")


class FlakyLLM:
    """outages：第幾次呼叫會失敗（區間清單，含頭不含尾）。"""
    name = "flaky"

    def __init__(self, inner, outages):
        self.inner, self.outages, self.calls = inner, outages, 0

    def complete(self, *args, **kwargs):
        index, self.calls = self.calls, self.calls + 1
        if any(a <= index < b for a, b in self.outages):
            raise ConnectionError("模擬的服務中斷")
        return self.inner.complete(*args, **kwargs)
