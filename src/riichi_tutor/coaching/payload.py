"""把一次打牌整理成分析資料：評分、進張、攻守證據與失誤分類。"""

from ..coaching import risk_evidence
from ..game.constants import ACTION_NAMES, WIND_NAMES
from ..game.rules import (
    current_shanten,
    mistake_kind,
    tile_acceptance,
    tile_id,
    tile_text,
    tiles_passed_after_riichi,
    visible_tile_ids,
)


def analysis_payload(state, action, confidence=None, with_evidence=False, reason=""):
    """confidence 為 None 代表玩家沒有填把握程度。
    with_evidence 時另以攻守評估器計算放銃率與打牌後期望（每次約 0.3–3 秒），
    用來分類牌效／防守並提供解說依據；只在作答後等待分析的練習模式開啟。"""
    table = state["env"].env.t
    players = table.players
    best = state["best"]
    chosen_q = float(state["q"][action])
    best_q = float(state["q"][best])
    difference = abs(best_q - chosen_q)
    evidence = (
        risk_evidence.risk_evidence(state["env"], action, best, ACTION_NAMES)
        if with_evidence and action < 37 else None
    )
    if action == best:
        level = "模型首選"
        category = "選擇良好"
    else:
        level = "合理選擇" if difference < 0.5 else "小失誤" if difference <= 2 else "大失誤"
        if difference < 0.5:
            category = "選擇差異很小"
        elif action >= 37:
            category = "副露判斷"
        else:
            category = risk_evidence.classify(evidence) if evidence else mistake_kind(state, action)

    passed = tiles_passed_after_riichi(state["env"])
    player_data = []
    for player in players:
        river = []
        for item in player.get_river().river:
            river.append({"tile": tile_text(item.tile), "riichi_discard": bool(item.riichi), "called": not item.remain})
        player_data.append(
            {
                "seat": WIND_NAMES[int(player.wind)],
                "score": int(player.score),
                "riichi": bool(player.riichi or player.double_riichi),
                "open_melds": [
                    [tile_text(tile) for tile in group.tiles] for group in player.get_fuuros()
                ],
                "river": river,
                "passed": passed[len(player_data)],
            }
        )

    q_choices = []
    for valid_action in state["valid"]:
        if valid_action >= 47:
            continue
        q_choices.append(
            {
                "tile": ACTION_NAMES[valid_action],
                "q": round(float(state["q"][valid_action]), 3),
            }
        )
    q_choices.sort(key=lambda item: item["q"], reverse=True)

    # 牌效依據：系統實際計算的有效進張，供解說引用（不讓文字教練自行估算枚數）
    acceptance = None
    if action < 37 and best is not None and best < 37:
        computed = tile_acceptance(table, [candidate for candidate in state["valid"] if candidate < 37])
        if action in computed and best in computed:
            widest = max(computed.values(), key=lambda item: (-item["shanten_after"], item["count"]))
            acceptance = {"chosen": computed[action], "recommended": computed[best], "widest": widest}

    profile = state["profile"]
    riichi_opponents = sum(bool(player.riichi or player.double_riichi) for player in players[1:])
    base_tile = action if action < 34 else {34: 4, 35: 13, 36: 22}.get(action, action)
    rank = base_tile % 9 + 1
    risk_proxy = bool(riichi_opponents and (
        base_tile < 27 and 3 <= rank <= 7
        or base_tile >= 27 and base_tile not in visible_tile_ids(table)
    ))
    return {
        "round": f"{WIND_NAMES[int(table.game_wind)]}{table.oya + 1}局",
        "stage": state["stage"],
        "turn_number": state["turn_number"],
        "honba": int(table.honba),
        "riichi_sticks": int(table.riichibo),
        "tiles_remaining": int(table.get_remain_tile()),
        "dora_indicators": [
            tile_text(tile) for tile in table.dora_indicator[: table.n_active_dora]
        ],
        "hand": [tile_text(tile) for tile in sorted(players[0].hand, key=tile_id)],
        "shanten": current_shanten(players[0]),
        "own_open_melds": [
            [tile_text(tile) for tile in group.tiles] for group in players[0].get_fuuros()
        ],
        "players": player_data,
        "legal_discards_by_q": q_choices,
        "chosen_tile": ACTION_NAMES[action],
        "chosen_q": round(chosen_q, 3),
        "recommended_tile": ACTION_NAMES[best],
        "recommended_q": round(best_q, 3),
        "q_gap": round(difference, 3),
        "severity": level,
        "category": category,
        "risk_evaluation": evidence,
        "tile_acceptance": acceptance,
        "learner_reflection": {
            "confidence_from_1_to_5": int(confidence) if confidence is not None else None,
            "reason": reason,
        },
        "session_learning_profile": {
            "attempts": profile["attempts"],
            "model_matches": profile["matches"],
            "average_q_gap": round(
                profile["q_gap_sum"] / profile["attempts"], 3
            ) if profile["attempts"] else 0,
            "mistake_counts": profile["mistakes"],
            "high_confidence_mistakes": profile["high_confidence_mistakes"],
        },
        "training_focus": state["focus"],
        "decision_context": {
            "riichi_opponents": riichi_opponents,
            "risk_proxy": risk_proxy,
            "own_open_melds": len(players[0].get_fuuros()),
        },
    }
