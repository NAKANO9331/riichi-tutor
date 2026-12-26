"""解說核對、理由評分、檢核題與回報，接在原系統 API 上的行為。

文字教練以假的回覆代替，不呼叫外部服務；牌局與 Q 值來自真的引擎與模型。
"""
import re
import threading
import time


from starlette.testclient import TestClient

from riichi_tutor.app import server
from riichi_tutor.coaching import writer
from riichi_tutor.coaching.builtin import offline_analysis
from riichi_tutor.coaching.payload import analysis_payload
from riichi_tutor.game.constants import PRACTICE_MODE
from riichi_tutor.game.rules import visible_tile_ids
from riichi_tutor.learner.history import DATABASE_PATH
from riichi_tutor.learner.practice import targeted_question
from riichi_tutor.learner.profile import new_profile
from riichi_tutor.web.api import GAME_SESSIONS
from riichi_tutor.agent import live
from riichi_tutor.agent.feedback import FailureLog
from riichi_tutor.learner.dashboard import summarize
from riichi_tutor.learner.history import load_events

LEARNERS = iter(f"coach{index:03d}x" for index in range(1000))


def start(client, learner=None):
    game = client.post("/api/game/new", json={"mode": "practice", "learner_id": learner or next(LEARNERS)}).json()["game"]
    return game


def answer(client, game, pick=-1, **extra):
    """pick：依 Q 值由高到低的第幾張（-1 是最差的一張）。"""
    state = GAME_SESSIONS[game["session_id"]]
    ranked = sorted((a for a in state["valid"] if a < 37), key=lambda a: -state["q"][a])
    response = client.post("/api/game/action", json={"session_id": game["session_id"], "action": ranked[pick], **extra})
    return response.json()


def analysis(client, game):
    return client.post("/api/game/analysis", json={
        "session_id": game["session_id"], "question_id": game["learning"]["question_id"]}).json()


def coach_writes(monkeypatch, write):
    calls = []

    def fake(payload, feedback=None):
        calls.append(feedback)
        return write(payload, feedback)
    monkeypatch.setattr(writer, "write_analysis", fake)
    return calls


def test_result_comes_first_and_the_server_stays_responsive(monkeypatch):
    gate = threading.Event()
    coach_writes(monkeypatch, lambda payload, feedback: gate.wait(20) and offline_analysis(payload))
    with TestClient(server) as client:
        game = start(client)
        began = time.time()
        result = answer(client, game, confidence=5, reason="想快點聽牌")
        assert result["analysis_pending"] and result["analysis"] == "" and result["decision"]["recommended_tile"]
        assert result["reason_grade"]["score"] == 1
        disputed = "分歧" in result["feedback"]     # 兩套評估意見不同時不算打錯
        assert result["confident_mistake"] is (result["decision"]["q_gap"] >= 0.5 and not disputed)
        assert client.get("/api/health").status_code == 200 and time.time() - began < 15      # 解說還沒寫完也能服務別人
        gate.set()
        done = analysis(client, game)
        assert all(f"### {name}" in done["analysis"] for name in live.SECTIONS)
        assert done["verified"]["checked"] > 5 and done["verified"]["fixed"] == done["verified"]["removed"] == 0


def test_wrong_numbers_are_corrected_in_place(monkeypatch):
    def write(payload, feedback):
        text = offline_analysis(payload)
        return re.sub(r"(推薦打法是 \S+?（Q )[-\d.]+", r"\g<1>9.99", text, count=1)
    calls = coach_writes(monkeypatch, write)
    with TestClient(server) as client:
        game = start(client)
        answer(client, game)
        done = analysis(client, game)
    assert calls == [None]                                   # 就地修好，不必再請文字教練重寫
    assert "9.99" not in done["analysis"] and done["verified"]["fixed"] == 1
    rows = FailureLog(str(DATABASE_PATH)).rows("hook_violation")
    assert any("9.99" in problem for problem in rows[-1]["problems"])


def test_unfinished_draft_is_rewritten_then_replaced(monkeypatch):
    calls = coach_writes(monkeypatch, lambda payload, feedback: "### 判斷摘要\n寫到一半")
    with TestClient(server) as client:
        game = start(client)
        answer(client, game)
        done = analysis(client, game)
    assert len(calls) == 2 and "缺少段落" in calls[1]["message"]
    assert all(f"### {name}" in done["analysis"] for name in live.SECTIONS)


def test_coach_failure_falls_back_to_builtin(monkeypatch):
    def explode(payload, feedback):
        raise RuntimeError("boom")
    coach_writes(monkeypatch, explode)
    with TestClient(server) as client:
        game = start(client)
        answer(client, game)
        done = analysis(client, game)
    assert done["ok"] and done["verified"] is None and "### 反思題" in done["analysis"]


def test_check_question_every_fifth_reveals_nothing():
    learner = next(LEARNERS)
    with TestClient(server) as client:
        game = start(client, learner)
        for number in range(1, 6):
            assert game["learning"]["check_question"] is (number == 5)
            before = game["profile"]
            result = answer(client, game, confidence=4)
            if number < 5:
                assert result["decision"]
                game = client.post("/api/game/next", json={"session_id": game["session_id"]}).json()["game"]
        assert result["check_question"] and "decision" not in result and not result["analysis"]
        assert result["game"]["profile"] == before                              # 統計數字也不洩漏對錯
        assert analysis(client, game)["ok"] is False
        # 換題與重新進入都不會再出一次，也不會在紀錄裡透露答案
        game = start(client, learner)
        assert game["learning"]["check_question"] is False
        assert len(game["profile"]["recent_decisions"]) == 4
        history = client.post("/api/learning/history", json={"learner_id": learner}).json()["history"]
        assert history[0]["category"] == "檢核題" and history[0]["recommended_tile"] is None
    stats = summarize(load_events(learner))
    assert stats["checks"]["check"]["attempts"] == 1 and stats["checks"]["guided"]["attempts"] == 4
    assert stats["checks"]["confidence_answers"] == 5 and sum(s["attempts"] for s in stats["skills"]) == 5
    assert len(stats["worst"]) <= 4


def test_dispute_recalculates(monkeypatch):
    coach_writes(monkeypatch, lambda payload, feedback: None)
    with TestClient(server) as client:
        game = start(client)
        result = answer(client, game)
        ids = {"session_id": game["session_id"], "question_id": game["learning"]["question_id"]}
        assert not client.post("/api/game/dispute", json={**ids, "message": "有錯"}).json()["ok"]        # 解說還沒取
        analysis(client, game)
        chosen = result["decision"]["chosen_tile"]
        wrong = client.post("/api/game/dispute", json={**ids, "message": f"推薦打法是 {chosen} 才對"}).json()
        assert wrong["status"] == "rejected" and result["decision"]["recommended_tile"].replace("赤", "") in wrong["reply"]
        vague = client.post("/api/game/dispute", json={**ids, "message": "看不懂"}).json()
        assert vague["status"] == "needs_review"
        assert not client.post("/api/game/dispute", json={**ids, "question_id": "old", "message": "x"}).json()["ok"]


def test_inputs_are_validated_and_optional():
    with TestClient(server) as client:
        game = start(client)
        for bad in ({"confidence": 9}, {"confidence": True}, {"confidence": "3"}, {"reason": "長" * 201}, {"reason": 5}):
            assert not answer(client, game, **bad)["ok"]
        result = answer(client, game)
        assert result["ok"] and result["reason_grade"] is None and result["confident_mistake"] is False
        payload = GAME_SESSIONS[game["session_id"]]["payload"]
        assert payload["learner_reflection"]["confidence_from_1_to_5"] is None


def test_verifier_agrees_with_engine_and_builtin_text():
    """內建解說的數字全由系統算出：核對程式不能誤判，進張也要和原系統一致（含鳴牌與立直的局面）。"""
    profile = new_profile()
    profile["attempts"] = 1
    for index in range(12):
        profile["recent_decisions"] = [dict(stage="中盤", category="防守失誤", q_gap=2.0, check_question=False)] * (index % 2)
        state = targeted_question(profile, PRACTICE_MODE)
        for action in [a for a in state["valid"] if a < 37][:4]:
            payload = analysis_payload(state, action)
            position = live.position_from_payload(payload)
            assert live.problems_of(offline_analysis(payload), live.context(payload, position)) == []
            mine = payload["tile_acceptance"]["chosen"]
            assert live.claim_check.pos.efficiency(position, mine["tile"])["count"] == mine["count"]


def test_defense_questions_have_someone_in_riichi():
    profile = new_profile()
    profile["attempts"] = 1
    profile["recent_decisions"] = [dict(stage="中盤", category="防守失誤", q_gap=2.0, check_question=False)]
    found = 0
    for _ in range(6):
        table = targeted_question(profile, PRACTICE_MODE)["env"].env.t
        found += any(player.riichi or player.double_riichi for player in table.players[1:])
    assert found >= 5


def test_called_tiles_are_counted_once():
    """被鳴走的牌同時留在牌河紀錄與副露裡，只能扣一次。"""
    for _ in range(30):
        table = targeted_question(new_profile(), PRACTICE_MODE)["env"].env.t
        called = sum(not item.remain for player in table.players for item in player.get_river().river)
        rivers = sum(len(player.get_river().river) for player in table.players)
        melds = sum(len(group.tiles) for player in table.players for group in player.get_fuuros())
        assert len(visible_tile_ids(table)) == rivers - called + melds
        if called:
            return
    raise AssertionError("沒有抽到有鳴牌的局面")
