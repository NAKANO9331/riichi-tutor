"""解說中的事實說法：抽取並以工具重新驗證。

語言模型的解說常出現「聽起來合理、實際上錯」的理由。這裡把解說拆成可檢查的說法，
每一條都用確定性的計算（position 模組）核對，錯的說法退回重寫：

- 現物／筋：「東是現物」「5s 是筋」「5s 不是現物」
- 向聽：「打 5s 後 1 向聽」「打東後聽牌」
- 有效進張：「打東後有效進張 5 種 15 枚」
- 放銃率：「5s 的放銃率約 13%」
- 推薦打法：「推薦打法是東」「推薦打東」
- 名次：「你的選擇排第 4」「第 2 名 3s」
- 作答：「你打出 3s」要和學習者實際打的牌一致
- 標籤：候選清單的「（推薦）」「（你的選擇）」要貼在對的牌上
- 評分配對：「3s（Q -0.12）」「差距 0.94」（數字有出處還不夠，要配在對的牌上）
- 診斷：「判定為小失誤」「類型為防守失誤」「推薦打法的進張比較多」「本題是東2局第 9 巡」
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import position as pos
from . import prose, tiles

TILE = r"(?:赤)?(?:[1-9][mps]|東|南|西|北|白|發|中)"
NEG = r"(不是|並非|不算|不屬於|並不是)"
ADV = r"(?:明明|其實|應該|根本|本來|就|也|才)?"          # 學習者回報時常見的語氣詞


@dataclass
class Claim:
    kind: str
    tile: str | None
    value: object
    text: str
    negated: bool = False
    span: tuple = (0, 0)        # 在原文中的位置（自修復用）
    rule: str | None = None     # 由哪條自學句型抽出；內建句型為 None
    shared: bool = False        # 同一段文字同時說好幾張牌：改數字會讓另一張變成錯的，只能刪句


@dataclass
class Verdict:
    claim: Claim
    ok: bool
    expected: object
    actual: object = None       # 可直接代入原句的正確值（自修復用）

    def message(self) -> str:
        return f"「{self.claim.text}」與計算結果不符（實際：{self.expected}）"


PATTERNS = [
    ("genbutsu", re.compile(rf"({TILE})\s*{ADV}\s*{NEG}?\s*(?:是|為|屬於)?\s*(?:[東南西北]家的|對[東南西北]家的?|立直者的)?\s*現物")),
    ("suji", re.compile(rf"({TILE})\s*{ADV}\s*{NEG}?\s*(?:是|為|屬於)?\s*(?:[東南西北]家的|對[東南西北]家的?)?\s*筋(?:牌)?(?![的上])")),
    ("unprotected", re.compile(rf"({TILE})\s*對(?:立直者|[東南西北]家|他)?(?:來說)?\s*沒有(?:現物或筋的?)?(?:保護|現物或筋)")),
    ("shanten", re.compile(rf"打\s*(?:出\s*)?({TILE})\s*(?:之)?後\s*(?:仍|還是|維持|會|就)?\s*(?:是\s*)?(?:(\d)\s*向聽|(聽牌))")),
    ("now_shanten", re.compile(r"(?:目前|現在)(?:手牌)?(?:是|為|已經?)?\s*(?:(\d)\s*向聽|(聽牌))")),
    ("acceptance", re.compile(rf"打\s*(?:出\s*)?({TILE})\s*(?:之)?後[^。\n]{{0,12}}?(\d+)\s*種\s*(\d+)\s*枚")),
    ("deal_in", re.compile(rf"({TILE})[^。\n，,]{{0,10}}?放銃率[^0-9。\n]{{0,6}}(\d+(?:\.\d+)?)\s*%")),
    ("recommended", re.compile(rf"推薦(?:打法|的牌)?\s*(?:是|為)?\s*(?:打\s*)?({TILE})")),
    # 「如果你打出 X」是假設，不算
    ("played", re.compile(rf"(?<!如果)(?<!若)(?<!假如)(?<!要是)(?<!當)你打(?:出|的是)了?\s*({TILE})(?=\s*[（(，,。])")),
    ("same_as_best", re.compile(rf"(?:你打出|你打的|你的選擇是?)\s*({TILE})\s*[，,]?\s*(?:與|和|跟)推薦(?:打法|的牌)?相同"
                                r"(?:\s*[（(]\s*Q\s*值?\s*([-−]?\d+\.\d+))?")),
    ("rank", re.compile(r"(?:你的選擇|你打的牌)[^。\n]{0,12}?排(?:在)?第\s*(\d+)")),
    ("rank_line", re.compile(rf"第\s*(\d+)\s*名\s*({TILE})")),
    ("q_value", re.compile(rf"({TILE})\s*(?:：|:|（|\()\s*Q\s*值?\s*([-−]?\d+\.\d+)")),
    ("label", re.compile(rf"({TILE})\s*[：:]\s*Q\s*[-−]?\d+\.\d+\s*[（(]([^）)\n]*(?:推薦|你的選擇)[^）)\n]*)[）)]")),
    ("gap", re.compile(rf"(?:次佳(?:是|為)\s*({TILE})\s*[，,]\s*)?差距\s*(?:為|是)?\s*([-−]?\d+\.\d+)")),
    ("severity", re.compile(r"判定為\s*(合理選擇|小失誤|大失誤|模型首選)")),
    ("category", re.compile(r"類型為\s*([^，。\s）)：:；]+)")),
    ("comparison", re.compile(r"推薦(?:打法|的牌)?的?(向聽|進張)(?:數)?(?:反而)?(?:比)?較(多|少)")),
    ("turn", re.compile(r"(?:本題|現在|目前|此時|這題)(?:是|在)?[^。\n]{0,10}?第\s*(\d+)\s*巡")),
]


def extract(text: str, rules=()) -> list[Claim]:
    """rules：自進化學到的句型（evolve.LearnedRule），只會增加檢查，不影響內建句型。"""
    claims = []
    for kind, pattern in PATTERNS:
        for match in pattern.finditer(text):
            groups = match.groups()
            if kind == "unprotected":
                claims.append(Claim(kind, tiles.base(groups[0]), True, match.group(0)))
            elif kind in ("genbutsu", "suji"):
                claims.append(Claim(kind, tiles.base(groups[0]), True, match.group(0), negated=bool(groups[1])))
            elif kind == "shanten":
                value = 0 if groups[2] else int(groups[1])
                claims.append(Claim(kind, tiles.base(groups[0]), value, match.group(0)))
            elif kind == "acceptance":
                claims.append(Claim(kind, tiles.base(groups[0]), (int(groups[1]), int(groups[2])), match.group(0)))
            elif kind == "deal_in":
                claims.append(Claim(kind, tiles.base(groups[0]), float(groups[1]), match.group(0)))
            elif kind == "recommended":
                claims.append(Claim(kind, tiles.base(groups[0]), None, match.group(0)))
            elif kind == "now_shanten":
                claims.append(Claim(kind, None, 0 if groups[1] else int(groups[0]), match.group(0)))
            elif kind == "rank":
                claims.append(Claim(kind, None, int(groups[0]), match.group(0)))
            elif kind == "played":
                claims.append(Claim(kind, tiles.base(groups[0]), None, match.group(0)))
            elif kind == "same_as_best":
                claims.append(Claim(kind, tiles.base(groups[0]), groups[1] and groups[1].replace("−", "-"), match.group(0)))
            elif kind == "rank_line":
                claims.append(Claim(kind, tiles.base(groups[1]), int(groups[0]), match.group(0)))
            elif kind == "q_value":
                claims.append(Claim(kind, tiles.base(groups[0]), groups[1].replace("−", "-"), match.group(0)))
            elif kind == "label":
                claims.append(Claim(kind, tiles.base(groups[0]), groups[1], match.group(0)))
            elif kind == "gap":     # 有「次佳是 X」時是首選與 X 的差距，否則是首選與你的選擇
                claims.append(Claim(kind, tiles.base(groups[0]) if groups[0] else None, groups[1].replace("−", "-"),
                                    match.group(0)))
            elif kind in ("severity", "category"):
                claims.append(Claim(kind, None, groups[0], match.group(0)))
            elif kind == "comparison":
                claims.append(Claim(kind, None, (groups[0], groups[1]), match.group(0)))
            elif kind == "turn":
                claims.append(Claim(kind, None, int(groups[0]), match.group(0)))
            claims[-1].span = match.span()
    covered = [c.span for c in claims]
    for rule in rules:
        for claim in rule.extract(text):
            if not any(a < claim.span[1] and claim.span[0] < b for a, b in covered):
                claims.append(claim)
    return _merge(claims, text)


def _merge(claims: list[Claim], text: str) -> list[Claim]:
    """加上自然句子的說法。同一段文字兩邊都認得時以固定句型為準；唯獨「差距」要看主詞才知道是哪張牌。"""
    overlap = lambda a, b: a[0] < b[1] and b[0] < a[1]                             # noqa: E731
    out = list(claims)
    for kind, tile, value, raw, span, negated, shared in prose.scan(text):
        same = [c for c in claims if overlap(c.span, span) and c.kind == kind]
        if kind == "gap" and same and same[0].tile is None:
            same[0].tile = tiles.base(tile)
        if same or kind == "rank_line" and any(overlap(c.span, span) and c.kind == "rank" for c in claims):
            continue
        claim = Claim(kind, tiles.base(tile), value, raw, negated=negated, shared=shared)
        claim.span = span
        out.append(claim)
    return out


def _close(raw: str, actual: float) -> bool:
    """顯示值與實際值是否一致（容許四捨五入）。"""
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    return abs(float(raw) - actual) <= 0.5 * 10 ** -decimals + 1e-9


def verify(claims: list[Claim], position: dict, chosen: str | None = None, tolerance_pp: float = 1.0) -> list[Verdict]:
    verdicts = []
    order = pos.ranking(position)
    risk = position.get("risk_by_tile") or {}
    hand = {tiles.base(t) for t in position["hand"]}
    q = {item["tile"]: item["q"] for item in order}
    # 原系統把 5p 與赤5p 分開排名；兩種算法的名次與 Q 都算對
    raw = position.get("raw_order") or order

    def every(name):
        return [item["q"] for item in raw if tiles.base(item["tile"]) == name] + ([q[name]] if name in q else [])

    def ranks(name):
        exact = [i + 1 for i, item in enumerate(raw) if item["tile"] == name]
        return set(exact) | {i + 1 for i, item in enumerate(order) if item["tile"] == tiles.base(name)}
    diagnosis = None

    def diag():
        nonlocal diagnosis
        if diagnosis is None:
            # 線上牌局以原系統的判定為準；離線題庫由 diagnose 計算
            diagnosis = position.get("diagnosis") or pos.diagnose(position, tiles.base(chosen), 3)
        return diagnosis

    for claim in claims:
        if claim.kind in ("severity", "category", "comparison", "rank", "played") and chosen is None:
            continue
        if claim.kind == "gap" and claim.tile is None and chosen is None:
            continue
        if claim.tile is not None and claim.kind in ("rank_line", "q_value", "label") and claim.tile not in q:
            verdicts.append(Verdict(claim, False, f"{claim.tile} 不是可打出的牌"))
            continue
        if claim.tile is not None and claim.kind in ("shanten", "acceptance", "accept_tiles") and claim.tile not in hand:
            verdicts.append(Verdict(claim, False, f"手牌沒有 {claim.tile}"))
            continue
        if claim.kind in ("genbutsu", "suji"):
            facts = pos.safety_against(position, claim.tile)
            if not facts:
                truth = False
                expected = "目前沒有人立直，不談現物／筋"
            else:
                truth = all(info[claim.kind] for info in facts)
                expected = "是" if truth else "不是"
            ok = truth != claim.negated if facts else claim.negated
            verdicts.append(Verdict(claim, ok, expected))
        elif claim.kind == "unprotected":
            facts = pos.safety_against(position, claim.tile)
            protected = bool(facts) and all(info["genbutsu"] or info["suji"] for info in facts)
            verdicts.append(Verdict(claim, (bool(facts) and not protected) != claim.negated if facts else False,
                                    "是現物或筋" if protected else "目前沒有人立直" if not facts else "沒有保護"))
        elif claim.kind == "shanten":
            actual = pos.efficiency(position, claim.tile)["shanten_after"]
            verdicts.append(Verdict(claim, actual == claim.value, "聽牌" if actual == 0 else f"{actual} 向聽", actual))
        elif claim.kind == "now_shanten":
            actual = tiles.shanten(tiles.counts_of(position["hand"]), len(position.get("own_open_melds") or []))
            verdicts.append(Verdict(claim, actual == claim.value, "聽牌" if actual == 0 else f"{actual} 向聽", actual))
        elif claim.kind == "acceptance":
            eff = pos.efficiency(position, claim.tile)
            actual = (eff["kinds"], eff["count"])
            verdicts.append(Verdict(claim, actual == claim.value, f"{actual[0]} 種 {actual[1]} 枚", actual))
        elif claim.kind == "accept_tiles":
            actual = [t["tile"] if isinstance(t, dict) else t for t in pos.efficiency(position, claim.tile)["tiles"]]
            verdicts.append(Verdict(claim, {tiles.base(t) for t in claim.value} == {tiles.base(t) for t in actual}, "、".join(actual), actual))
        elif claim.kind == "deal_in":
            if claim.tile not in risk:
                verdicts.append(Verdict(claim, False, "沒有這張牌的放銃率估計"))
                continue
            actual = risk[claim.tile]["deal_in_rate"] * 100
            verdicts.append(Verdict(claim, abs(actual - claim.value) <= tolerance_pp, f"{actual:.1f}%", actual))
        elif claim.kind == "recommended":
            verdicts.append(Verdict(claim, claim.tile == order[0]["tile"], order[0]["tile"], order[0]["tile"]))
        elif claim.kind == "rank":
            actual = next(i + 1 for i, item in enumerate(order) if item["tile"] == tiles.base(chosen))
            ok = claim.value in ranks(position.get("chosen_name") or chosen)
            verdicts.append(Verdict(claim, ok, f"第 {actual} 名", actual))
        elif claim.kind == "played":
            actual = tiles.base(chosen)
            verdicts.append(Verdict(claim, claim.tile == actual, f"你打的是 {actual}", actual))
        elif claim.kind == "same_as_best":
            ok = claim.tile in q and abs(q[claim.tile] - order[0]["q"]) < 1e-9
            ok = ok and (claim.value is None or _close(claim.value, q[claim.tile]))       # 括號裡的 Q 也要對
            verdicts.append(Verdict(claim, ok, f"推薦打法是 {order[0]['tile']}（Q {order[0]['q']:.2f}）"))
        elif claim.kind == "rank_line":
            index = claim.value - 1
            ok = any(0 <= index < len(rows) and any(abs(rows[index]["q"] - value) < 1e-9 for value in every(claim.tile))
                     for rows in (order, raw))                                             # 同分時順序不拘
            actual = next(i + 1 for i, item in enumerate(order) if item["tile"] == claim.tile)
            at_rank = order[index] if 0 <= index < len(order) else None
            verdicts.append(Verdict(claim, ok, f"{claim.tile} 排第 {actual} 名", (actual, at_rank)))
        elif claim.kind == "label":                      # 候選清單裡「（推薦）」「（你的選擇）」有沒有貼對牌
            ok = "推薦" not in claim.value or abs(q[claim.tile] - order[0]["q"]) < 1e-9
            if "你的選擇" in claim.value and chosen is not None:
                ok = ok and claim.tile == tiles.base(chosen)
            mine = f"，你的選擇是 {tiles.base(chosen)}" if chosen else ""
            verdicts.append(Verdict(claim, ok, f"推薦打法是 {order[0]['tile']}{mine}"))
        elif claim.kind == "q_value":
            verdicts.append(Verdict(claim, any(_close(claim.value, value) for value in every(claim.tile)),
                                    f"{claim.tile} 的 Q 是 {q[claim.tile]:.2f}",
                                    q[claim.tile]))
        elif claim.kind == "gap":
            actual = order[0]["q"] - q[claim.tile] if claim.tile in q else diag()["q_gap"]
            if claim.tile == order[0]["tile"] and chosen is not None:     # 主詞是首選時，說的是首選與你的選擇相差多少
                actual = order[0]["q"] - q.get(tiles.base(chosen), order[0]["q"])
            options = [actual] + ([raw[0]["q"] - value for value in every(claim.tile)] if claim.tile in q else [])
            verdicts.append(Verdict(claim, any(_close(claim.value, value) for value in options), f"差距 {actual:.2f}", actual))
        elif claim.kind in ("severity", "category"):
            actual = diag()[claim.kind]
            verdicts.append(Verdict(claim, claim.value == actual, actual, actual))
        elif claim.kind == "comparison":
            what, direction = claim.value
            best, mine = pos.efficiency(position, order[0]["tile"]), pos.efficiency(position, tiles.base(chosen))
            if what == "向聽":
                a, b = best["shanten_after"], mine["shanten_after"]
            else:
                a, b = best["count"], mine["count"]
            truth = a > b if direction == "多" else a < b
            verdicts.append(Verdict(claim, truth, f"推薦 {a}、你的選擇 {b}"))
        elif claim.kind == "turn":
            actual = position.get("turn_number")
            verdicts.append(Verdict(claim, actual is None or actual == claim.value, f"第 {actual} 巡", actual))
    return verdicts


QUOTED = re.compile(r"「[^」]*」")


def mask_quotes(text: str) -> str:
    """遮掉「」內的引用，長度不變，讓說法的位置仍對得上原文。"""
    return QUOTED.sub(lambda m: "「" + "…" * (len(m.group(0)) - 2) + "」", text)


def check(text: str, position: dict, chosen: str | None = None, rules=()) -> tuple[list[Verdict], list[Verdict]]:
    """回傳（全部判定, 錯誤判定）。「」內是引用學習者的話，不算解說本身的主張。"""
    verdicts = verify(extract(mask_quotes(prose.clean(text)), rules), position, chosen)
    return verdicts, [v for v in verdicts if not v.ok]


# 偵測「句子裡有一張牌」：字牌須單獨出現（「字牌中」「東家」不算）
TILE_TOKEN = re.compile(r"(?:赤)?[1-9][mps]|(?<![\u4e00-\u9fff])[東南西北白發中](?![\u4e00-\u9fff])|打\s*[東南西北白發中]")
FACT_WORDS = re.compile(r"現物|筋|向聽|聽牌|進張|放銃|Q\s*值?\s*[-−]?\d|第\s*\d+\s*名|差距|判定為|類型為")


def coverage(text: str, rules=()) -> dict:
    """有多少句「看起來在陳述事實」的句子被抽成可驗證的說法。

    驗證器只能檢查它認得的句型；模型換個說法，錯誤就可能溜過去。這個比例低，
    代表有事實陳述沒被檢查到，要拿那些句子去擴充句型（未被涵蓋的句子會列出來）。
    """
    body = QUOTED.sub("「…」", prose.clean(text))
    sentences = [s.strip() for s in re.split(r"[。\n]", body) if s.strip()]
    factual = [s for s in sentences if TILE_TOKEN.search(s) and FACT_WORDS.search(s) and not s.endswith(("？", "?"))]      # 問句沒有陳述事實
    unchecked = [s for s in factual if not extract(s, rules)]
    return {"factual_sentences": len(factual), "unchecked": unchecked,
            "rate": round(1 - len(unchecked) / len(factual), 4) if factual else 1.0}
