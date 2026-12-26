"""練習統計儀表板：把學習紀錄（learning_events）彙整成前端可直接畫圖的數字。

純函式，不碰資料庫與網路，方便測試。「一致」指玩家打出推薦打法；「失誤」指 Q 差 ≥ 0.5、
且不是推薦打法、也不是兩套評估意見相左的「評分有分歧」。
"""
from __future__ import annotations
from collections import Counter
from datetime import datetime, timedelta, timezone

MISTAKE_GAP = 0.5
CATEGORIES = ["選擇良好", "選擇差異很小", "牌效問題", "防守失誤", "副露判斷", "評分有分歧"]
STAGES = ["序盤", "中盤", "後盤"]
SKILLS = ["牌效", "攻守", "場況"]
ROLLING_WINDOW = 10
DAILY_LIMIT = 60          # 「全部」時最多畫最近 60 天，避免柱子細到看不見
WORST_LIMIT = 8


def _local_time(text):
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone()


def _is_match(payload):
    return payload.get("chosen_tile") == payload.get("recommended_tile")


def _is_mistake(payload):
    return (
        not _is_match(payload)
        and float(payload.get("q_gap") or 0) >= MISTAKE_GAP
        and payload.get("category") != "評分有分歧"
    )


def _is_acceptable(payload):
    """可接受的打法：與推薦相同、Q 差小於 0.5，或評分有分歧。"""
    return not _is_mistake(payload)


def _skill(payload):
    """這一題主要考的能力：有人立直或防守失誤 → 攻守；後盤 → 場況；其餘 → 牌效。"""
    if payload.get("category") == "防守失誤" or (payload.get("decision_context") or {}).get("riichi_opponents"):
        return "攻守"
    return "場況" if payload.get("stage") == "後盤" else "牌效"


def _acceptance_rate(payloads):
    return {"attempts": len(payloads), "acceptable_rate": _rate(sum(map(_is_acceptable, payloads)), len(payloads))}


def _rate(part, whole):
    return round(part / whole, 4) if whole else None


def _mean(values):
    values = [float(value) for value in values]
    return round(sum(values) / len(values), 3) if values else None


def _stats(items):
    payloads = [item["payload"] for item in items]
    attempts = len(payloads)
    matches = sum(_is_match(payload) for payload in payloads)
    mistakes = [payload for payload in payloads if _is_mistake(payload)]
    return {
        "attempts": attempts,
        "match_rate": _rate(matches, attempts),
        "average_gap": _mean(payload.get("q_gap") or 0 for payload in payloads),
        "mistake_rate": _rate(len(mistakes), attempts),
        "confident_mistakes": sum(
            ((payload.get("learner_reflection") or {}).get("confidence_from_1_to_5") or 0) >= 4 for payload in mistakes
        ),
    }


def summarize(events, mode="practice", days=None, now=None):
    """events 為 learner.history.load_events 的結果（任意順序）。
    mode：practice、battle 或 all；days：7、30 等最近天數，None 表示全部。"""
    now = (now or datetime.now(timezone.utc)).astimezone()
    timeline = sorted(
        ({**event, "at": _local_time(event["created_at"])} for event in events),
        key=lambda event: event["at"],
    )
    scoped = [event for event in timeline if mode == "all" or event["mode"] == mode]
    start = now - timedelta(days=days) if days else None
    current = [event for event in scoped if start is None or event["at"] >= start]
    decisions = [event for event in current if event["kind"] == "decision"]
    previous = (
        [event for event in scoped if event["kind"] == "decision" and start - timedelta(days=days) <= event["at"] < start]
        if days else []
    )

    # 每日練習量與一致率；沒有作答的日子補 0，讓時間軸連續
    by_day = {}
    for event in decisions:
        by_day.setdefault(event["at"].date(), []).append(event)
    if days:
        first_day = (now - timedelta(days=days - 1)).date()
    else:
        first_day = min(by_day, default=now.date())
        first_day = max(first_day, now.date() - timedelta(days=DAILY_LIMIT - 1))
    daily = []
    day = first_day
    while day <= now.date():
        stats = _stats(by_day.get(day, []))
        daily.append({"date": day.isoformat(), "attempts": stats["attempts"], "match_rate": stats["match_rate"]})
        day += timedelta(days=1)

    # 依作答順序的滾動一致率（最近 10 題）
    rolling = []
    for index in range(len(decisions)):
        window = decisions[max(0, index - ROLLING_WINDOW + 1): index + 1]
        rolling.append({
            "index": index + 1,
            "match_rate": _rate(sum(_is_match(item["payload"]) for item in window), len(window)),
            "date": decisions[index]["at"].date().isoformat(),
        })

    counts = Counter(event["payload"].get("category") for event in decisions)
    categories = [{"name": name, "count": counts.get(name, 0)} for name in CATEGORIES]
    categories += [{"name": name, "count": count} for name, count in counts.items() if name not in CATEGORIES and name]

    stages = [
        {"stage": stage, **_stats([event for event in decisions if event["payload"].get("stage") == stage])}
        for stage in STAGES
    ]

    def under_threat(event):
        return bool((event["payload"].get("decision_context") or {}).get("riichi_opponents"))

    threat = {
        "riichi": _stats([event for event in decisions if under_threat(event)]),
        "calm": _stats([event for event in decisions if not under_threat(event)]),
    }

    payloads = [event["payload"] for event in decisions]
    skills = [{"skill": skill, **_acceptance_rate([p for p in payloads if _skill(p) == skill])} for skill in SKILLS]
    # 檢核題沒有解說；只和同一批新版練習題比較，舊紀錄沒有標記就不納入
    marked = [p for p in payloads if "check_question" in p]
    checks = {
        "check": _acceptance_rate([p for p in marked if p["check_question"]]),
        "guided": _acceptance_rate([p for p in marked if not p["check_question"]]),
        "confidence_answers": sum(
            (p.get("learner_reflection") or {}).get("confidence_from_1_to_5") is not None for p in marked
        ),
    }

    # 攻守證據：只有新版練習題有（risk_evaluation），舊紀錄沒有就略過
    evidence = [event["payload"]["risk_evaluation"] for event in decisions if event["payload"].get("risk_evaluation")]
    evidence_mistakes = [
        event["payload"]["risk_evaluation"] for event in decisions
        if event["payload"].get("risk_evaluation") and _is_mistake(event["payload"])
    ]
    risk = {
        "samples": len(evidence),
        "chosen_deal_in": _mean(item["chosen"]["deal_in_rate"] for item in evidence),
        "recommended_deal_in": _mean(item["recommended"]["deal_in_rate"] for item in evidence),
        "attack_loss": _mean(max(0.0, item["attack_loss"]) for item in evidence_mistakes),
        "defense_loss": _mean(max(0.0, item["defense_loss"]) for item in evidence_mistakes),
    }

    worst = sorted(
        # 檢核題的答案不公布，不列進回看清單
        (event for event in decisions if not _is_match(event["payload"]) and not event["payload"].get("check_question")),
        key=lambda event: float(event["payload"].get("q_gap") or 0),
        reverse=True,
    )[:WORST_LIMIT]
    worst = [{
        "created_at": event["at"].isoformat(timespec="minutes"),
        "mode": event["mode"],
        "round": event["payload"].get("round"),
        "turn": event["payload"].get("turn_number"),
        "stage": event["payload"].get("stage"),
        "chosen": event["payload"].get("chosen_tile"),
        "recommended": event["payload"].get("recommended_tile"),
        "q_gap": round(float(event["payload"].get("q_gap") or 0), 3),
        "category": event["payload"].get("category"),
    } for event in worst]

    operations = [event["payload"] for event in current if event["kind"] == "operation"]
    calls = {
        "opportunities": sum(bool(item.get("call_opportunity")) for item in operations),
        "taken": sum(bool(item.get("called")) for item in operations),
        "riichi": sum(item.get("code") == 48 for item in operations),
    }

    return {
        "mode": mode,
        "days": days,
        "kpi": _stats(decisions),
        "previous": _stats(previous) if days else None,
        "daily": daily,
        "rolling": rolling,
        "categories": categories,
        "stages": stages,
        "skills": skills,
        "checks": checks,
        "threat": threat,
        "risk": risk,
        "calls": calls,
        "worst": worst,
        "first_record": timeline[0]["at"].isoformat(timespec="minutes") if timeline else None,
    }
