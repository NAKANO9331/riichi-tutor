"""局面（position）與診斷。

agent 只看「公開局面」：與 app.analysis_payload 相同的欄位（手牌、各家牌河、寶牌、候選 Q 值），
再加上 risk_by_tile（攻守評估器對每張候選的估計）。這讓離線題庫與線上牌局走同一套流程。

diagnose() 依系統既有規則（Q 差門檻、攻守證據分類）產生揭曉用的 payload，
數字全部由這裡算出，語言模型只負責解釋，不負責計算。
"""
from __future__ import annotations

from copy import deepcopy

from . import tiles

SEVERITY_ACCEPTABLE = 0.5
SEVERITY_MINOR = 2.0
STAGES = ("序盤", "中盤", "後盤")
SKILLS = ("牌效", "攻守", "場況")

REQUIRED = ("id", "round", "stage", "turn_number", "hand", "players", "legal_discards_by_q")


def validate(position: dict) -> dict:
    missing = [key for key in REQUIRED if key not in position]
    if missing:
        raise ValueError(f"局面缺少欄位：{missing}")
    if len(position["hand"]) + 3 * len(position.get("own_open_melds") or []) != 14:
        raise ValueError(f"{position['id']}：手牌加副露必須是 14 張")
    tiles.counts_of(position["hand"])
    hand = {tiles.base(tile) for tile in position["hand"]}
    for item in position["legal_discards_by_q"]:
        if tiles.base(item["tile"]) not in hand:
            raise ValueError(f"{position['id']}：候選 {item['tile']} 不在手牌")
    return position


def visible_tiles(position: dict) -> list[str]:
    seen = list(position.get("dora_indicators") or [])
    for player in position["players"]:
        # 被吃碰走的牌已算在副露裡，不重複計
        seen += [item["tile"] for item in player.get("river") or [] if not item.get("called")]
        for meld in player.get("open_melds") or []:
            seen += list(meld)
    return seen


def riichi_players(position: dict) -> list[int]:
    return [index for index, player in enumerate(position["players"]) if index and player.get("riichi")]


def riichi_index(player: dict) -> int | None:
    for index, item in enumerate(player.get("river") or []):
        if item.get("riichi_discard"):
            return index
    return None


def ranking(position: dict) -> list[dict]:
    return sorted(position["legal_discards_by_q"], key=lambda item: -item["q"])


def q_of(position: dict, tile: str) -> float:
    for item in position["legal_discards_by_q"]:
        if tiles.base(item["tile"]) == tiles.base(tile):
            return float(item["q"])
    raise ValueError(f"{tile} 不是合法候選")


def efficiency(position: dict, tile: str) -> dict:
    return tiles.acceptance(position["hand"], tile, visible_tiles(position), len(position.get("own_open_melds") or []))


def safety_against(position: dict, tile: str) -> list[dict]:
    """tile 對每一家立直者的安全依據。"""
    result = []
    visible = visible_tiles(position)
    for seat in riichi_players(position):
        player = position["players"][seat]
        river = [item["tile"] for item in player.get("river") or []]
        info = tiles.safety(tile, river, riichi_index(player), visible)
        # 立直後別人打出、立直者沒有和的牌，對他同樣是現物（振聽）
        if tiles.base(tile) in {tiles.base(t) for t in player.get("passed") or []}:
            info.update(genbutsu=True, genbutsu_after_riichi=True, suji=False)
        info["seat"] = player["seat"]
        result.append(info)
    return result


def risk_evidence(position: dict, chosen: str, recommended: str) -> dict | None:
    """與 coaching.risk_evidence 相同的拆解：總期望差 = 牌效面 + 防守面。"""
    table = position.get("risk_by_tile") or {}
    mine, best = table.get(tiles.base(chosen)), table.get(tiles.base(recommended))
    if not mine or not best:
        return None
    top = max(table, key=lambda tile: table[tile]["expected"])
    total_loss = best["expected"] - mine["expected"]
    attack_loss = best["value_after"] - mine["value_after"]
    return {
        "chosen": dict(mine),
        "recommended": dict(best),
        "best_tile": top,
        "attack_loss": round(attack_loss, 2),
        "defense_loss": round(total_loss - attack_loss, 2),
        "supports_choice": mine["expected"] >= best["expected"],
    }


def classify(evidence: dict) -> str:
    if evidence["supports_choice"]:
        return "評分有分歧"
    return "防守失誤" if evidence["defense_loss"] > evidence["attack_loss"] else "牌效問題"


def fallback_category(position: dict, chosen: str) -> str:
    """沒有攻守證據時，沿用 app.mistake_kind 的規則。"""
    if riichi_players(position):
        index = tiles.tile_index(chosen)
        middle = index < 27 and 3 <= index % 9 + 1 <= 7
        fresh_honor = index >= 27 and tiles.base(chosen) not in {tiles.base(t) for t in visible_tiles(position)}
        if middle or fresh_honor:
            return "防守失誤"
    return "牌效問題"


def diagnose(position: dict, chosen: str, confidence: int = 3) -> dict:
    """揭曉用的 payload，欄位與 app.analysis_payload 相容。"""
    order = ranking(position)
    best = order[0]["tile"]
    chosen_q, best_q = q_of(position, chosen), order[0]["q"]
    gap = round(abs(best_q - chosen_q), 3)
    evidence = risk_evidence(position, chosen, best)
    if tiles.base(chosen) == tiles.base(best):
        severity, category = "模型首選", "選擇良好"
    else:
        severity = "合理選擇" if gap < SEVERITY_ACCEPTABLE else "小失誤" if gap <= SEVERITY_MINOR else "大失誤"
        if gap < SEVERITY_ACCEPTABLE:
            category = "選擇差異很小"
        else:
            category = classify(evidence) if evidence else fallback_category(position, chosen)
    mine, recommended = efficiency(position, chosen), efficiency(position, best)
    widest = max((efficiency(position, item["tile"]) for item in order),
                 key=lambda item: (-item["shanten_after"], item["count"]))
    payload = {key: deepcopy(position[key]) for key in
               ("id", "round", "stage", "turn_number", "tiles_remaining", "dora_indicators", "hand", "players")
               if key in position}
    payload.update({
        "own_open_melds": deepcopy(position.get("own_open_melds") or []),
        "shanten": tiles.shanten(tiles.counts_of(position["hand"]), len(position.get("own_open_melds") or [])),
        "legal_discards_by_q": order,
        "chosen_tile": chosen,
        "chosen_q": round(chosen_q, 3),
        "recommended_tile": best,
        "recommended_q": round(best_q, 3),
        "q_gap": gap,
        "severity": severity,
        "category": category,
        "risk_evaluation": evidence,
        "tile_acceptance": {"chosen": mine, "recommended": recommended, "widest": widest},
        "learner_reflection": {"confidence_from_1_to_5": int(confidence)},
        "decision_context": {"riichi_opponents": len(riichi_players(position))},
        "safety": {"chosen": safety_against(position, chosen), "recommended": safety_against(position, best)},
    })
    return payload


def acceptable(payload: dict) -> bool:
    """實驗主要指標的定義：打出推薦、Q 差 < 0.5，或評分有分歧。"""
    return (
        payload["chosen_tile"] == payload["recommended_tile"]
        or payload["q_gap"] < SEVERITY_ACCEPTABLE
        or payload["category"] == "評分有分歧"
    )


def skill_of(payload: dict) -> str:
    """一次作答主要考的能力：有人立直或屬防守失誤 → 攻守；後盤 → 場況；其餘 → 牌效。"""
    if payload.get("category") == "防守失誤" or (payload.get("decision_context") or {}).get("riichi_opponents"):
        return "攻守"
    if payload.get("stage") == "後盤":
        return "場況"
    return "牌效"


def public_view(position: dict) -> dict:
    """作答前給學習者（與教練）看的局面：拿掉所有評分，防止答案外洩。"""
    view = {key: deepcopy(position[key]) for key in
            ("id", "round", "stage", "turn_number", "tiles_remaining", "dora_indicators", "hand", "players", "own_open_melds")
            if key in position}
    view["candidates"] = [item["tile"] for item in position["legal_discards_by_q"]]
    return view
