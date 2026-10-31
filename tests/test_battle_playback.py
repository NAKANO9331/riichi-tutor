"""機器人對戰的逐步播放：開局與每次推進都要回傳依打牌順序排列、可直接播放的事件。

透過 HTTP API 實際打幾局；學習紀錄寫到暫存資料庫，不會動到 data/learning.sqlite3。
"""
import os
import tempfile

os.environ["RIICHI_TUTOR_DB"] = os.path.join(tempfile.mkdtemp(), "test.sqlite3")
os.environ["GEMINI_API_KEY"] = ""  # 終局複盤用內建摘要，不呼叫外部服務

from starlette.testclient import TestClient  # noqa: E402

from src.riichi_tutor import app as tutor  # noqa: E402

SEATS = ["south", "east", "north", "west"]   # 自家、下家、對家、上家
TYPES = {"tsumo", "dahai", "chi", "pon", "daiminkan", "ankan", "kakan", "reach", "reach_accepted", "dora"}
client = TestClient(tutor.server)


def new_battle(index):
    response = client.post("/api/game/new", json={"mode": "battle", "learner_id": f"{index:02d}" * 24}).json()
    assert response["ok"], response
    return response


def take_turn(response):
    """打第一張可打的牌；有鳴牌選項時略過。"""
    game = response["game"]
    operations = [operation["action"] for operation in game.get("operations", [])]
    legal = [tile["action"] for tile in game["hand"] if tile.get("legal")]
    action = 53 if 53 in operations else legal[0] if legal else operations[0]
    session = game["session_id"]
    assert client.post("/api/game/action", json={"session_id": session, "action": action}).json()["ok"]
    response = client.post("/api/game/next", json={"session_id": session}).json()
    assert response["ok"], response
    return response


def check_events(events):
    for event in events:
        assert event["type"] in TYPES
        if "seat" in event:
            assert event["seat"] in SEATS
        if event["type"] == "tsumo" and event["seat"] != "south":
            assert event["tile"] is None              # 他家摸到的牌不能洩漏給前端
        if event["type"] == "dahai":
            assert event["tile"]["code"]
    # 沒有鳴牌打斷時，打牌依自家 → 下家 → 對家 → 上家輪轉
    discards = [event["seat"] for event in events if event["type"] == "dahai"]
    if not any(event["type"] in ("chi", "pon", "daiminkan") for event in events):
        for previous, current in zip(discards, discards[1:]):
            assert SEATS.index(current) == (SEATS.index(previous) + 1) % 4


def test_new_battle_plays_opening_from_dealer():
    for index in range(4):
        response = new_battle(index)
        events = response["events"]
        dealer = next(seat for seat, player in response["game"]["players"].items() if player["dealer"])
        assert events[0] == {"type": "tsumo", "seat": dealer, "tile": events[0]["tile"]}
        check_events(events)


def test_each_turn_returns_ordered_events_until_review():
    for index in range(3):
        response = new_battle(10 + index)
        for _ in range(200):
            response = take_turn(response)
            events = response.get("events", [])
            check_events(events)
            if response["game"]["match_over"]:
                assert response["review_pending"]
                review = client.post("/api/game/next", json={"session_id": response["game"]["session_id"]}).json()
                assert review["ok"] and review["analysis"]
                break
            assert events, "推進一手卻沒有任何事件可以播放"
        else:
            raise AssertionError("200 手內沒有結束")


def test_match_carries_scores_into_next_hand():
    response = new_battle(20)
    session = response["game"]["session_id"]
    assert response["game"]["round"] == "東 1 局"
    for _ in range(200):
        response = take_turn(response)
        if response["game"]["match_over"]:
            break
    result = response["game"]["battle_result"]
    ended = [response["game"]["players"][seat]["score"] for seat in SEATS]
    assert [ended[0] - 25000] == [list(result["score_changes"].values())[0]]     # 自家的增減與結算一致
    assert not result["match"]["finished"]
    following = client.post("/api/game/next-hand", json={"session_id": session}).json()
    assert following["ok"], following
    carried = [following["game"]["players"][seat]["score"] for seat in SEATS]
    assert carried == ended
    assert following["game"]["round"] == result["match"]["next_round"]
    assert sum(carried) + 1000 * following["game"]["riichi_sticks"] == 100000


def riichi_positions():
    """自家照評分貪心打、對家隨機打，產生「輪到自家且可以立直」的牌局狀態。"""
    import random
    import numpy as np
    import pymahjong
    from src.riichi_tutor.engine import mjai_log

    random.seed(3)
    np.random.seed(3)
    for game in range(200):
        env = pymahjong.SingleAgentMahjongEnv(opponent_agent="random")
        mjai_log.reset_env(env, oya=game % 4)
        done = False
        while not done:
            state = tutor.make_state(env=env, mode=tutor.BATTLE_MODE, focus="完整對局", full_actions=True)
            if tutor.riichi_discards(state):
                yield state
                break
            valid = list(state["valid"])
            discards = [action for action in valid if action < 37]
            action = max(discards, key=lambda a: state["q"][a]) if discards else (53 if 53 in valid else valid[0])
            done = env.step(action)[2]
            if not done and env.env.riichi_stage2:
                done = env.step(52)[2]


def open_session(state, name):
    state["learner_id"] = name * 8
    state["account_id"] = None
    tutor.GAME_SESSIONS[name] = state
    return name


def test_declared_riichi_is_applied_and_rendered_sideways():
    positions = riichi_positions()
    state = next(positions)
    session = open_session(state, "riichi1")
    eligible = tutor.riichi_discards(state)
    ineligible = [action for action in state["valid"] if action < 37 and action not in eligible]
    if ineligible:
        rejected = client.post("/api/game/action", json={"session_id": session, "action": ineligible[0], "riichi": True}).json()
        assert not rejected["ok"]
    assert client.post("/api/game/action", json={"session_id": session, "action": eligible[0], "riichi": True}).json()["ok"]
    response = client.post("/api/game/next", json={"session_id": session}).json()
    assert response["ok"], response
    assert {"type": "reach", "seat": "south"} in response["events"]
    south = response["game"]["players"]["south"]
    assert south["riichi"] or response["game"]["match_over"]     # 宣告牌被榮和時立直不成立
    # 引擎把立直後的每一張都標為立直；畫面上只有宣告牌橫放
    assert sum(tile["riichi"] for tile in south["river"]) == 1 or response["game"]["match_over"]

    # 一般打出可立直的牌：不宣告就不立直
    state = next(positions)
    session = open_session(state, "riichi2")
    action = tutor.riichi_discards(state)[0]
    assert client.post("/api/game/action", json={"session_id": session, "action": action}).json()["ok"]
    response = client.post("/api/game/next", json={"session_id": session}).json()
    assert response["ok"] and not response["game"]["players"]["south"]["riichi"]
    assert {"type": "reach", "seat": "south"} not in response["events"]


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("passed", name)
