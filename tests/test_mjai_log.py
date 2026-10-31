"""mjai 事件流轉換：影子牌桌重播必須與實際牌局一致，且 akochan 能讀。"""
import random

import numpy as np
import pymahjong

from src.riichi_tutor.engine import akochan_wrapper, mjai_log


def play(games, on_decision):
    rng = np.random.default_rng(0)
    random.seed(0)
    for game in range(games):
        env = pymahjong.SingleAgentMahjongEnv(opponent_agent="random")
        mjai_log.reset_env(env, oya=game % 4)
        done = False
        while not done:
            on_decision(env)
            done = env.step(int(rng.choice(env.get_valid_actions())))[2]


def test_seeded_reset_is_reproducible():
    deals = []
    for _ in range(2):
        env = pymahjong.SingleAgentMahjongEnv(opponent_agent="random")
        env.reset(oya=1, seed=1234)
        # reset 後對手已隨機出牌，手牌會不同；寶牌與裏寶牌指示牌只由牌山決定
        table = env.env.t
        deals.append([tile.id for tile in list(table.dora_indicator) + list(table.uradora_indicator)])
    assert deals[0] == deals[1]


def test_replay_matches_live_table_and_hides_other_hands():
    def check(env):
        events = mjai_log.env_events(env)        # 不一致時會拋出 ReplayMismatch
        assert [event["type"] for event in events[:2]] == ["start_game", "start_kyoku"]
        tehais = events[1]["tehais"]
        assert "?" not in tehais[0]
        assert all(tile == "?" for seat in (1, 2, 3) for tile in tehais[seat])
        assert all(event["pai"] == "?" for event in events if event["type"] == "tsumo" and event["actor"] != 0)

    play(8, check)


def test_akochan_accepts_events_at_decision_points():
    if not akochan_wrapper.available():
        return  # 尚未編譯 akochan（bash scripts/build_akochan.sh）
    reviewed = []

    def check(env):
        events = mjai_log.env_events(env)
        if akochan_wrapper.at_decision_point(events, 0) and len(reviewed) < 15:
            reviewed.append(akochan_wrapper.review(events, 0))

    play(2, check)
    assert reviewed and all(candidates for candidates in reviewed)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("passed", name)
