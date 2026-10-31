"""練習統計儀表板：彙整規則與 API。學習紀錄寫到暫存資料庫，不會動到 data/learning.sqlite3。"""
import os
import tempfile
from datetime import datetime, timedelta, timezone

os.environ["RIICHI_TUTOR_DB"] = os.path.join(tempfile.mkdtemp(), "test.sqlite3")

from src.riichi_tutor.learner.dashboard import summarize  # noqa: E402

NOW = datetime(2026, 10, 21, 12, 0, tzinfo=timezone.utc)


def decision(days_ago, chosen, recommended, gap, category, mode="practice", stage="中盤", riichi=0, evidence=None):
    payload = {
        "chosen_tile": chosen, "recommended_tile": recommended, "q_gap": gap, "category": category,
        "stage": stage, "round": "東1局", "turn_number": 8,
        "decision_context": {"riichi_opponents": riichi},
        "learner_reflection": {"confidence_from_1_to_5": 3},
        "risk_evaluation": evidence,
    }
    created = (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds")
    return {"created_at": created, "mode": mode, "kind": "decision", "payload": payload}


EVENTS = [
    decision(1, "1p", "1p", 0.0, "選擇良好"),
    decision(1, "2p", "5p", 0.2, "選擇差異很小"),
    decision(2, "C", "1p", 1.2, "牌效問題", stage="後盤"),
    decision(2, "5m", "9s", 0.9, "評分有分歧", riichi=1),          # 分歧：Q 差大但不算失誤
    decision(3, "E", "E", 0.0, "選擇良好", mode="battle"),
    decision(10, "3s", "7m", 2.0, "防守失誤", riichi=1),           # 落在前一個 7 天
]


def test_kpi_counts_and_mistake_rules():
    data = summarize(EVENTS, mode="practice", days=7, now=NOW)
    kpi = data["kpi"]
    assert kpi["attempts"] == 4
    assert kpi["match_rate"] == 0.25
    assert kpi["mistake_rate"] == 0.25          # 只有牌效問題那題；分歧與小差距不算
    assert data["previous"]["attempts"] == 1 and data["previous"]["mistake_rate"] == 1.0


def test_daily_series_is_continuous_and_mode_filter_applies():
    data = summarize(EVENTS, mode="practice", days=7, now=NOW)
    assert len(data["daily"]) == 7
    assert sum(day["attempts"] for day in data["daily"]) == 4
    assert summarize(EVENTS, mode="battle", days=7, now=NOW)["kpi"]["attempts"] == 1
    assert summarize(EVENTS, mode="all", days=None, now=NOW)["kpi"]["attempts"] == 6


def test_breakdowns():
    data = summarize(EVENTS, mode="practice", days=None, now=NOW)
    categories = {row["name"]: row["count"] for row in data["categories"]}
    assert categories["評分有分歧"] == 1 and categories["防守失誤"] == 1
    stages = {row["stage"]: row["attempts"] for row in data["stages"]}
    assert stages == {"序盤": 0, "中盤": 4, "後盤": 1}
    assert data["threat"]["riichi"]["attempts"] == 2
    assert [item["q_gap"] for item in data["worst"]][:2] == [2.0, 1.2]
    assert [point["index"] for point in data["rolling"]] == [1, 2, 3, 4, 5]


def test_risk_evidence_averages():
    evidence = {
        "chosen": {"deal_in_rate": 0.12, "value_after": 1.0, "expected": 0.5},
        "recommended": {"deal_in_rate": 0.02, "value_after": 1.0, "expected": 0.9},
        "attack_loss": 0.0, "defense_loss": 0.4, "supports_choice": False, "best_tile": "1p",
    }
    events = [decision(1, "C", "1p", 0.8, "防守失誤", evidence=evidence)]
    risk = summarize(events, mode="practice", days=7, now=NOW)["risk"]
    assert risk == {"samples": 1, "chosen_deal_in": 0.12, "recommended_deal_in": 0.02, "attack_loss": 0.0, "defense_loss": 0.4}


def test_dashboard_api():
    from starlette.testclient import TestClient
    from src.riichi_tutor import app as tutor
    from src.riichi_tutor.learning_history import save_event

    learner = "dash" * 12
    for event in EVENTS:
        save_event(learner, event["mode"], event["kind"], event["payload"])
    client = TestClient(tutor.server)
    response = client.post("/api/learning/dashboard", json={"learner_id": learner, "mode": "all", "days": None}).json()
    assert response["ok"] and response["kpi"]["attempts"] == 6
    assert not client.post("/api/learning/dashboard", json={"learner_id": learner, "mode": "x"}).json()["ok"]


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("passed", name)
