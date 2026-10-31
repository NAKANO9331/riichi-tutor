"""攻守證據：用第二個評估器（akochan）替一次打牌補上「打牌後手牌期望」與「立即放銃率」。

主評分（VLOG Q 值）只說哪張比較好；這裡把差距拆成牌效面與防守面，作為錯誤分類與教學解說的依據。
評估器不可用、牌局無法重建或手牌離聽牌太遠（評估器改用規則判斷）時回傳 None，呼叫端退回原本的判斷。
"""
from __future__ import annotations
import subprocess

from src.riichi_tutor.engine import akochan_wrapper, mjai_log

HONOR_ACTIONS = {name: 27 + index for index, name in enumerate(["E", "S", "W", "N", "P", "F", "C"])}
SUIT_OFFSET = {"m": 0, "p": 9, "s": 18}
RED_ACTIONS = {"m": 34, "p": 35, "s": 36}


def mjai_to_action(pai: str) -> int:
    """mjai 牌名轉成主評分的打牌動作編號（0–33 一般牌，34–36 赤五）。"""
    if pai in HONOR_ACTIONS:
        return HONOR_ACTIONS[pai]
    if pai.endswith("r"):
        return RED_ACTIONS[pai[1]]
    return SUIT_OFFSET[pai[1]] + int(pai[0]) - 1


def evaluate_discards(env, viewer: int = 0, timeout: float = 15):
    """回傳 {打牌動作: Candidate}；無法評估時回傳 None。"""
    if not akochan_wrapper.available():
        return None
    try:
        events = mjai_log.env_events(env, viewer)
        if not akochan_wrapper.at_decision_point(events, viewer):
            return None
        candidates = akochan_wrapper.review(events, viewer, timeout=timeout)
    except (mjai_log.ReplayMismatch, RuntimeError, subprocess.TimeoutExpired, OSError) as error:
        print(f"[risk-evidence] {type(error).__name__}: {error}", flush=True)
        return None
    if akochan_wrapper.is_rule_based(candidates):
        return None
    evaluations = {}
    for candidate in candidates:  # 已依總期望排序；同一種牌（摸切／手切）只留較好的一個
        if len(candidate.moves) == 1 and candidate.moves[0]["type"] == "dahai":
            evaluations.setdefault(mjai_to_action(candidate.moves[0]["pai"]), candidate)
    return evaluations or None


def _summary(candidate):
    return {
        "deal_in_rate": round(candidate.deal_in_prob or 0.0, 4),
        "value_after": round(candidate.after if candidate.after is not None else candidate.total, 2),
        "expected": round(candidate.total, 2),
    }


def risk_evidence(env, chosen: int, recommended: int, action_names, viewer: int = 0):
    """比較玩家打牌與主評分推薦打牌的攻守證據；無法比較時回傳 None。"""
    evaluations = evaluate_discards(env, viewer)
    if not evaluations or chosen not in evaluations or recommended not in evaluations:
        return None
    chosen_candidate, recommended_candidate = evaluations[chosen], evaluations[recommended]
    best = max(evaluations, key=lambda action: evaluations[action].total)
    chosen_view, recommended_view = _summary(chosen_candidate), _summary(recommended_candidate)
    total_loss = recommended_view["expected"] - chosen_view["expected"]
    attack_loss = recommended_view["value_after"] - chosen_view["value_after"]
    return {
        "chosen": chosen_view,
        "recommended": recommended_view,
        "best_tile": action_names[best],
        # 總期望差 = 打牌後手牌價值差（牌效面）+ 放銃代價差（防守面）
        "attack_loss": round(attack_loss, 2),
        "defense_loss": round(total_loss - attack_loss, 2),
        "supports_choice": chosen_candidate.total >= recommended_candidate.total,
    }


def classify(evidence) -> str:
    """依攻守證據分類玩家與推薦打牌的差距。"""
    if evidence["supports_choice"]:
        return "評分有分歧"
    return "防守失誤" if evidence["defense_loss"] > evidence["attack_loss"] else "牌效問題"
