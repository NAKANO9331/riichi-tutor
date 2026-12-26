"""學習者檔案：累計作答與弱點。"""

from .history import load_events


def new_profile():
    return {
        "attempts": 0,
        "practice_answers": 0,   # 新版練習題的作答數，用來決定哪一題是檢核題
        "matches": 0,
        "q_gap_sum": 0.0,
        "streak": 0,
        "best_streak": 0,
        "hints": 0,
        "high_confidence_mistakes": 0,
        "mistakes": {"牌效問題": 0, "防守失誤": 0, "副露判斷": 0, "選擇差異很小": 0},
        "stage_stats": {stage: {"attempts": 0, "mistakes": 0, "q_gap_sum": 0.0} for stage in ("序盤", "中盤", "後盤")},
        "recent_decisions": [],
        "threat_decisions": 0,
        "risk_proxy_discards": 0,
        "call_count": 0,
        "riichi_count": 0,
        "call_opportunities": 0,
        "calls_taken": 0,
    }


def update_profile(profile, payload):
    difference = float(payload["q_gap"])
    profile["attempts"] += 1
    profile["practice_answers"] += int("check_question" in payload)
    profile["q_gap_sum"] += difference
    stage = payload.get("stage", "序盤")
    stage_stats = profile["stage_stats"].setdefault(stage, {"attempts": 0, "mistakes": 0, "q_gap_sum": 0.0})
    stage_stats["attempts"] += 1
    stage_stats["q_gap_sum"] += difference
    disputed = payload["category"] == "評分有分歧"  # 兩套評估看法不同，不算失誤
    if difference >= 0.5 and not disputed:
        stage_stats["mistakes"] += 1
    context = payload.get("decision_context", {})
    if context.get("riichi_opponents"):
        profile["threat_decisions"] += 1
        profile["risk_proxy_discards"] += int(bool(context.get("risk_proxy")))
    profile["recent_decisions"].insert(0, {
        "stage": stage,
        "category": payload["category"],
        "q_gap": difference,
        "chosen_tile": payload["chosen_tile"],
        "recommended_tile": payload["recommended_tile"],
        "check_question": bool(payload.get("check_question")),
    })
    del profile["recent_decisions"][30:]
    if payload["chosen_tile"] == payload["recommended_tile"]:
        profile["matches"] += 1
        profile["streak"] += 1
        profile["best_streak"] = max(profile["best_streak"], profile["streak"])
        return

    profile["streak"] = 0
    category = payload["category"]
    profile["mistakes"][category] = profile["mistakes"].get(category, 0) + 1
    reflection = payload["learner_reflection"]
    if (reflection["confidence_from_1_to_5"] or 0) >= 4 and difference >= 0.5 and not disputed:
        profile["high_confidence_mistakes"] += 1


def weakest_focus(profile):
    recent = profile["recent_decisions"][:20]
    efficiency = sum(1 + min(item["q_gap"], 3) for item in recent if item["category"] == "牌效問題")
    defense = sum(1 + min(item["q_gap"], 3) for item in recent if item["category"] == "防守失誤")
    if efficiency == 0 and defense == 0:
        return "綜合判斷"
    if defense > efficiency:
        return "防守強化"
    return "牌效強化"


def weakest_stage(profile):
    eligible = [
        (stage, values["q_gap_sum"] / values["attempts"])
        for stage, values in profile["stage_stats"].items()
        if values["attempts"] >= 2
    ]
    return max(eligible, key=lambda item: item[1])[0] if eligible else None


def load_learning_profile(learner_id):
    profile = new_profile()
    for event in reversed(load_events(learner_id)):
        if event["kind"] == "decision":
            update_profile(profile, event["payload"])
        elif event["kind"] == "operation":
            action = event["payload"].get("code")
            profile["call_count"] += int(action is not None and 37 <= action <= 47)
            profile["riichi_count"] += int(action == 48)
            profile["call_opportunities"] += int(bool(event["payload"].get("call_opportunity")))
            profile["calls_taken"] += int(bool(event["payload"].get("called")))
    return profile
