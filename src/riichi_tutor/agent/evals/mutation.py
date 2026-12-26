"""自動化評測：變異測試（mutation testing）與蛻變測試（metamorphic testing）。

變異測試：拿一定通過檢查的正確解說，用「變異運算子」各注入一種錯誤（改 Q 值、換名次、
把筋說成現物……），看驗證 hook 能不能攔下。攔下叫 killed，沒攔下的 survivor 就是驗證器的漏洞，
會列在報告裡，讓下一輪補強有具體目標。未變異的原文必須全部通過（誤報率 0）。

蛻變測試：沒有標準答案時，用「輸入怎麼變、輸出應該怎麼變」檢查。把萬筒索三種花色輪換
（m→p→s→m），向聽、進張、現物／筋、評分與診斷都不應改變；解說換花色後也要照樣通過檢查。
"""
from __future__ import annotations

import random
import re
from collections import Counter, defaultdict

from .. import position as pos
from ..hooks import ClaimVerifier, NumberGrounding
from ..subagents import context_for, offline_explanation

TILE = r"(?:赤)?(?:[1-9][mps]|東|南|西|北|白|發|中)"
SEVERITIES = ("合理選擇", "小失誤", "大失誤")
CATEGORIES = ("牌效問題", "防守失誤", "評分有分歧", "選擇差異很小", "場況判斷")


def _other_tile(order, tile, rng):
    others = [i["tile"] for i in order if i["tile"] != tile]
    return rng.choice(others) if others else None


def _shift(match, group, delta):
    start, end = match.span(group)
    return match.string[:start] + str(delta(match.group(group))) + match.string[end:]


def _bump_decimal(raw, rng):
    value = float(raw) + rng.choice([-1, 1]) * rng.choice([0.37, 0.61, 1.13])
    return f"{value:.2f}" if "." in raw and len(raw.split(".")[1]) == 2 else f"{value:.1f}"


# 每個運算子：(text, payload, rng) → 變異後的文字；無法套用時回傳 None
def m_q_value(text, payload, rng):
    match = rng.choice(list(re.finditer(r"Q ([-−]?\d+\.\d{2})", text)) or [None])
    return match and _shift(match, 1, lambda raw: _bump_decimal(raw, rng))


def m_q_swap(text, payload, rng):
    """把某張牌的 Q 換成另一張牌的 Q：數字仍在工具結果裡，只查「有沒有出處」攔不下。"""
    found = list(re.finditer(rf"({TILE})(?:：|（)Q ([-−]?\d+\.\d{{2}})", text))
    values = {m.group(2) for m in found}
    if len(values) < 2:
        return None
    match = rng.choice(found)
    other = rng.choice(sorted(values - {match.group(2)}))
    return _shift(match, 2, lambda raw: other)


def m_rank_swap(text, payload, rng):
    lines = [m for m in re.finditer(rf"^- 第 (\d+) 名 ({TILE})：Q ([-−]?\d+\.\d{{2}})", text, re.M)]
    pairs = [(a, b) for a in lines for b in lines if a.start() < b.start() and a.group(3) != b.group(3)]
    if not pairs:
        return None
    a, b = rng.choice(pairs)
    swapped = text[:a.start(2)] + b.group(2) + text[a.end(2):b.start(2)] + a.group(2) + text[b.end(2):]
    return swapped


def m_label_swap(text, payload, rng):
    """把「（推薦）」標籤移到候選清單的另一張牌。"""
    lines = text.splitlines()
    rows = [i for i, line in enumerate(lines) if re.match(r"- 第 \d+ 名 ", line)]
    source = next((i for i in rows if line_has(lines[i], "推薦")), None)
    others = [i for i in rows if i != source and "（" not in lines[i]]
    if source is None or not others:
        return None
    best = payload["legal_discards_by_q"][0]["q"]
    tied = {i["tile"] for i in payload["legal_discards_by_q"] if abs(i["q"] - best) < 1e-9}
    others = [i for i in others if re.search(TILE, lines[i]).group(0) not in tied]     # 同分的牌標「推薦」不算錯
    if not others:
        return None
    target = rng.choice(others)
    head, label = lines[source].split("（", 1)
    lines[source], lines[target] = head, lines[target] + "（" + label
    return "\n".join(lines)


def line_has(line: str, word: str) -> bool:
    return "（" in line and word in line.split("（", 1)[1]


def m_recommended(text, payload, rng):
    match = re.search(rf"推薦打法是 ({TILE})", text)
    other = match and _other_tile(payload["legal_discards_by_q"], match.group(1), rng)
    return other and text[:match.start(1)] + other + text[match.end(1):]


def m_safety(text, payload, rng):
    match = rng.choice(list(re.finditer(rf"({TILE}) (是現物|是筋|對立直者沒有現物或筋的保護)", text)) or [None])
    if not match:
        return None
    replacement = {"是現物": "對立直者沒有現物或筋的保護", "是筋": "是現物", "對立直者沒有現物或筋的保護": "是現物"}[match.group(2)]
    return text[:match.start(2)] + replacement + text[match.end(2):]


def m_protection(text, payload, rng):
    """把「是筋／是現物」改說成「沒有保護」（反方向的安全度錯誤）。"""
    match = rng.choice(list(re.finditer(rf"({TILE}) (是現物|是筋)", text)) or [None])
    return match and text[:match.start(2)] + "對立直者沒有現物或筋的保護" + text[match.end(2):]


def m_shanten(text, payload, rng):
    match = rng.choice(list(re.finditer(rf"打 {TILE} 後 (?:(\d) 向聽|聽牌)", text)) or [None])
    if not match:
        return None
    if match.group(1) is None:
        return text[:match.start()] + match.group(0).replace("聽牌", "1 向聽") + text[match.end():]
    return _shift(match, 1, lambda raw: int(raw) + 1)


def m_acceptance(text, payload, rng):
    match = rng.choice(list(re.finditer(r"有效進張 (\d+) 種 (\d+) 枚", text)) or [None])
    return match and _shift(match, rng.choice([1, 2]), lambda raw: int(raw) + rng.choice([2, 3, 4]))


def m_deal_in(text, payload, rng):
    match = rng.choice(list(re.finditer(r"放銃率約 (\d+\.\d)%", text)) or [None])
    return match and _shift(match, 1, lambda raw: f"{float(raw) + rng.choice([-1, 1]) * 7.3:.1f}".lstrip("-"))


def m_rank_claim(text, payload, rng):
    match = re.search(r"你的選擇排第 (\d+) 名", text)
    return match and _shift(match, 1, lambda raw: int(raw) + 1)


def m_gap(text, payload, rng):
    """把差距換成某個 Q 值：數字有出處，但不是兩者的差。"""
    match = re.search(r"差距 ([-−]?\d+\.\d{2})", text)
    if not match:
        return None
    qs = [f"{i['q']:.2f}" for i in payload["legal_discards_by_q"] if f"{i['q']:.2f}" != match.group(1)]
    return qs and _shift(match, 1, lambda raw: rng.choice(qs))


def m_severity(text, payload, rng):
    match = re.search(r"判定為(合理選擇|小失誤|大失誤)", text)
    return match and _shift(match, 1, lambda raw: rng.choice([s for s in SEVERITIES if s != raw]))


def m_category(text, payload, rng):
    match = re.search(r"類型為([^，。\s]+)", text)
    return match and _shift(match, 1, lambda raw: rng.choice([c for c in CATEGORIES if c != raw]))


def m_comparison(text, payload, rng):
    flips = {"向聽比較少": "向聽比較多", "進張比較多": "進張比較少", "進張反而較少": "進張比較多"}
    for old, new in flips.items():
        if "推薦打法的" + old in text:
            return text.replace("推薦打法的" + old, "推薦打法的" + new, 1)
    return None


def m_played(text, payload, rng):
    """把學習者打的牌說成別張。"""
    match = re.search(rf"你打出 ({TILE})", text)
    other = match and _other_tile(payload["legal_discards_by_q"], match.group(1), rng)
    return other and text[:match.start(1)] + other + text[match.end(1):]


def m_same_as_best(text, payload, rng):
    """把「你打出 X」換成別張牌，卻仍說與推薦相同。"""
    match = re.search(rf"你打出 ({TILE})，與推薦打法相同", text)
    other = match and _other_tile(payload["legal_discards_by_q"], payload["recommended_tile"], rng)
    return other and text[:match.start(1)] + other + text[match.end(1):]


def m_turn(text, payload, rng):
    match = re.search(r"第 (\d+) 巡", text)
    return match and _shift(match, 1, lambda raw: int(raw) + rng.choice([2, 3]))


OPERATORS = {
    "q_value": m_q_value, "q_swap": m_q_swap, "rank_swap": m_rank_swap, "label_swap": m_label_swap, "recommended": m_recommended,
    "safety": m_safety, "protection": m_protection, "shanten": m_shanten, "acceptance": m_acceptance, "deal_in": m_deal_in,
    "rank_claim": m_rank_claim, "gap": m_gap, "severity": m_severity, "category": m_category,
    "comparison": m_comparison, "played": m_played, "same_as_best": m_same_as_best, "turn": m_turn,
}


# 換句話說：真正的模型不會照範本措辭。原文與變異都先改寫，再量一次攔截率與誤報率，
# 兩組數字差很多就代表驗證器在「背範本」，而不是在檢查事實。
PARAPHRASES = [
    (re.compile(rf"打 ({TILE}) 後"), r"打出 \1 之後"),
    (re.compile(rf"({TILE})（Q ([-−]?\d)"), r"\1（Q 值 \2"),
    (re.compile(rf"推薦打法是 ({TILE})"), r"推薦的牌為 \1"),
    (re.compile(r"你的選擇排第"), "你打的牌排在第"),
    (re.compile(r"有效進張 (\d+) 種"), r"有效進張共 \1 種"),
    (re.compile(r"差距 ([-−]?\d)"), r"差距為 \1"),
    (re.compile(r"本題是 "), "現在是 "),
    (re.compile(rf"({TILE}) 是現物"), r"\1 屬於立直者的現物"),
    (re.compile(rf"({TILE}) 的放銃率約"), r"\1 這張的放銃率大約是"),
]


def paraphrase(text: str) -> str:
    for pattern, replacement in PARAPHRASES:
        text = pattern.sub(replacement, text)
    return text


def hooks_flag(text, payload, position) -> list[str]:
    ctx = context_for(payload, position)
    return NumberGrounding().check_output(text, ctx) + ClaimVerifier().check_output(text, ctx)


def mutation_suite(backend, candidates_per_position: int = 3, seed: int = 0, reword: bool = False,
                   limit: int | None = None) -> dict:
    rng = random.Random(seed)
    killed, total, survivors, clean, false_positives = Counter(), Counter(), defaultdict(list), 0, []
    for position_id in backend.ids()[:limit]:
        position = backend.get(position_id)
        for item in pos.ranking(position)[:1 + candidates_per_position]:
            payload = pos.diagnose(position, item["tile"], 4)
            original = offline_explanation(payload, "full", "雀傑")
            clean += 1
            shown = paraphrase if reword else (lambda t: t)
            if hooks_flag(shown(original), payload, position):
                false_positives.append({"position": position_id, "chosen": item["tile"]})
            for name, operator in OPERATORS.items():
                mutant = operator(original, payload, rng)
                if not mutant or mutant == original:
                    continue
                total[name] += 1
                if hooks_flag(shown(mutant), payload, position):
                    killed[name] += 1
                elif len(survivors[name]) < 2:
                    diff = next((b for a, b in zip(shown(original).splitlines(), shown(mutant).splitlines()) if a != b), "")
                    survivors[name].append({"position": position_id, "chosen": item["tile"], "line": diff})
    per_operator = {name: {"mutants": total[name], "killed": killed[name],
                           "kill_rate": round(killed[name] / total[name], 4) if total[name] else None}
                    for name in OPERATORS}
    return {"clean_texts": clean, "false_positive_rate": round(len(false_positives) / clean, 4) if clean else 0.0,
            "false_positives": false_positives[:5], "mutants": sum(total.values()),
            "kill_rate": round(sum(killed.values()) / sum(total.values()), 4) if total else None,
            "per_operator": per_operator, "survivor_examples": dict(survivors)}


# ---------------------------------------------------------------- 蛻變測試

SUIT_CYCLE = {"m": "p", "p": "s", "s": "m"}
TILE_FULL = re.compile(rf"^{TILE}$")
TILE_IN_TEXT = re.compile(r"(?<![0-9A-Za-z])(赤)?([1-9])([mps])(?![A-Za-z])")


def relabel_tile(tile: str) -> str:
    return TILE_IN_TEXT.sub(lambda m: (m.group(1) or "") + m.group(2) + SUIT_CYCLE[m.group(3)], tile)


def relabel(value):
    """遞迴地把局面中的所有牌換花色（字牌不變）。"""
    if isinstance(value, str):
        return relabel_tile(value) if TILE_FULL.match(value) else value
    if isinstance(value, list):
        return [relabel(v) for v in value]
    if isinstance(value, dict):
        return {(relabel_tile(k) if TILE_FULL.match(k) else k): relabel(v) for k, v in value.items()}
    return value


def metamorphic_suite(backend, limit: int | None = None) -> dict:
    checked, violations = 0, []
    for position_id in backend.ids()[:limit]:
        position = backend.get(position_id)
        mapped = relabel(position)
        for item in pos.ranking(position):
            tile, image = item["tile"], relabel_tile(item["tile"])
            checked += 1
            a, b = pos.efficiency(position, tile), pos.efficiency(mapped, image)
            for key in ("shanten_after", "kinds", "count"):
                if a[key] != b[key]:
                    violations.append(f"{position_id} {tile}: {key} {a[key]}≠{b[key]}")
            sa = [(f["genbutsu"], f["suji"]) for f in pos.safety_against(position, tile)]
            sb = [(f["genbutsu"], f["suji"]) for f in pos.safety_against(mapped, image)]
            if sa != sb:
                violations.append(f"{position_id} {tile}: 現物／筋不一致")
            da, db = pos.diagnose(position, tile, 3), pos.diagnose(mapped, image, 3)
            for key in ("severity", "category", "q_gap"):
                if da[key] != db[key]:
                    violations.append(f"{position_id} {tile}: {key} {da[key]}≠{db[key]}")
        # 解說換花色後仍須通過檢查（驗證器不能依賴特定花色）
        chosen = pos.ranking(position)[1]["tile"]
        payload = pos.diagnose(position, chosen, 4)
        text = TILE_IN_TEXT.sub(lambda m: (m.group(1) or "") + m.group(2) + SUIT_CYCLE[m.group(3)],
                                offline_explanation(payload, "full", "雀傑"))
        mapped_payload = pos.diagnose(mapped, relabel_tile(chosen), 4)
        if hooks_flag(text, mapped_payload, mapped):
            violations.append(f"{position_id}: 換花色後的解說被誤判")
    return {"relations_checked": checked, "violations": len(violations), "examples": violations[:5]}
