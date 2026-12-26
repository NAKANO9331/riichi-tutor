"""牌局狀態：開局、推進到自家打牌、整場比賽與終局。"""
import random
from types import SimpleNamespace

import numpy as np
import pymahjong

from ..engine import mjai_log
from ..engine.mjai_log import reset_env
from ..learner.profile import new_profile
from .bots import MODEL, bot_select
from .constants import BATTLE_MODE, PRACTICE_MODE, WIND_NAMES
from .rules import discard_actions, tile_id, tile_text


def advance_to_discard(env):
    for _ in range(12):
        actions = [int(action) for action in env.get_valid_actions()]
        if any(action < 37 for action in actions):
            return env.get_obs(), False
        pass_action = 52 if 52 in actions else 53 if 53 in actions else actions[0]
        try:
            observation, reward, terminated, truncated, info = env.step(pass_action)
        except Exception:
            return None, True
        if terminated:
            return None, True
    return None, True


def physical_call_actions(env, actions):
    table = env.env.t
    if not 4 <= table.get_phase() < 16 or not any(37 <= action <= 44 for action in actions):
        return actions
    target = tile_id(table.get_selected_action_tile())
    normal_counts = {}
    red_counts = {}
    for tile in table.players[0].hand:
        counts = red_counts if tile.red_dora else normal_counts
        index = tile_id(tile)
        counts[index] = counts.get(index, 0) + 1
    filtered = []
    for action in actions:
        if 37 <= action <= 42:
            if action in (37, 40):
                needed = [target + 1, target + 2]
            elif action in (38, 41):
                needed = [target - 1, target + 1]
            else:
                needed = [target - 2, target - 1]
            use_red = action >= 40
            red_needed = next((index for index in needed if red_counts.get(index, 0)), None)
            if use_red and red_needed is None:
                continue
            if any(normal_counts.get(index, 0) < (0 if use_red and index == red_needed else 1) for index in needed):
                continue
        elif action in (43, 44):
            use_red = action == 44
            if use_red and (not red_counts.get(target, 0) or not normal_counts.get(target, 0)):
                continue
            if not use_red and normal_counts.get(target, 0) < 2:
                continue
        filtered.append(action)
    return filtered


def random_situation():
    """練習題的場況：場風、莊家、本場、供託與點差隨機，但維持實戰常見的範圍。
    點數由 25,000 起模擬幾次和牌移動，再扣掉供託，總和恆為 100,000（含桌上供託）。"""
    while True:
        game_wind = random.choice([0, 0, 1])
        honba = random.choice([0, 0, 0, 1, 1, 2])
        kyoutaku = random.choice([0, 0, 0, 1, 2])
        scores = [25000] * 4
        for _ in range(random.randint(1, 4) if game_wind else random.randint(0, 3)):
            winner, loser = random.sample(range(4), 2)
            amount = random.choice([1000, 2000, 2600, 3900, 5200, 7700, 8000, 12000])
            scores[winner] += amount
            scores[loser] -= amount
        for _ in range(kyoutaku):
            scores[random.randrange(4)] -= 1000
        if min(scores) > 0:
            return {"oya": random.randrange(4), "scores": scores, "kyoutaku": kyoutaku, "honba": honba, "game_wind": game_wind}


def new_match():
    """東風戰：起家隨機，每人 25,000 點。"""
    chicha = random.randrange(4)
    return {"rule": "東風戰", "chicha": chicha, "oya": chicha, "rotations": 0, "hands": 1,
            "honba": 0, "kyoutaku": 0, "scores": [25000] * 4, "finished": False}


def round_label(match):
    return f"東 {match['rotations'] + 1} 局"


def hand_scores(table):
    """一局結束後點數只記在結算結果裡（牌桌上的點數不會更新），進行中則讀牌桌。"""
    if table.get_phase() >= 16:
        return [int(score) for score in table.get_result().score]
    return [int(player.score) for player in table.players]


def advance_match(match, table):
    """一局結束後更新東風戰。連莊、本場與留在桌上的供託直接採用引擎結算：
    莊家和牌或流局聽牌連莊、本場 +1；閒家和牌換莊、本場歸零；流局莊家未聽換莊、本場 +1。
    莊家輪完一圈（東 4 局換莊）或有人點數低於 0 即終局，剩下的供託歸第一名。"""
    result = table.get_result()
    match["scores"] = [int(score) for score in result.score]
    match["honba"] = int(result.n_honba)
    match["kyoutaku"] = int(result.n_riichibo)
    if not result.renchan:
        match["oya"] = (match["oya"] + 1) % 4
        match["rotations"] += 1
    match["finished"] = match["rotations"] >= 4 or min(match["scores"]) < 0
    if match["finished"]:
        order = match_standings(match)
        match["scores"][order[0]] += 1000 * match["kyoutaku"]
        match["kyoutaku"] = 0
    else:
        match["hands"] += 1


def match_standings(match):
    """依點數排名；同分時離起家較近者在前。"""
    return sorted(range(4), key=lambda seat: (-match["scores"][seat], (seat - match["chicha"]) % 4))


def make_state(
    env=None,
    profile=None,
    mode=PRACTICE_MODE,
    focus="綜合判斷",
    match_history=None,
    match_start_scores=None,
    special_history=None,
    timeline=None,
    full_actions=False,
    after_call=False,
    match=None,
):
    if env is None:
        env = pymahjong.SingleAgentMahjongEnv(opponent_agent="random")
        if mode == BATTLE_MODE and full_actions:
            env.opponent_agent = SimpleNamespace(select=bot_select)
        if match:
            # 東風戰的下一局：點數、莊家、本場與供託延續上一局的結算
            observation, info = reset_env(
                env, oya=match["oya"], scores=match["scores"], kyoutaku=match["kyoutaku"], honba=match["honba"]
            )
        else:
            observation, info = reset_env(env, **random_situation())
    else:
        observation = env.get_obs()

    valid = [int(action) for action in env.get_valid_actions()] if mode == BATTLE_MODE and full_actions else discard_actions(env)
    if mode == BATTLE_MODE and full_actions:
        valid = physical_call_actions(env, valid)
    if not valid and not full_actions:
        observation, ended = advance_to_discard(env)
        if ended:
            observation, info = reset_env(env, **random_situation())
        valid = discard_actions(env)

    rated = [action for action in valid if action < 47]
    if rated:
        best, q_values = MODEL.recommend(observation, rated)
    else:
        best, q_values = None, MODEL.q_values(observation)
    if profile is None:
        profile = new_profile()
    if match_history is None:
        match_history = []
    if special_history is None:
        special_history = []
    if timeline is None:
        timeline = []
    if match_start_scores is None:
        match_start_scores = [int(player.score) for player in env.env.t.players]
    turn_number = len(env.env.t.players[0].get_river().river) + 1
    stage = "序盤" if turn_number <= 5 else "中盤" if turn_number <= 11 else "後盤"

    return {
        "env": env,
        "observation": observation,
        "valid": valid,
        "best": int(best) if best is not None else None,
        "q": q_values,
        "selected": None,
        "after_call": after_call,
        "profile": profile,
        "mode": mode,
        "hint_used": False,
        "focus": focus,
        "stage": stage,
        "turn_number": turn_number,
        "match_history": match_history,
        "special_history": special_history,
        "timeline": timeline,
        "match_start_scores": match_start_scores,
        "match_over": False,
        "match": match,
        "round_label": round_label(match) if match else None,
    }


def battle_result(state, reward):
    table = state["env"].env.t
    engine_result = table.get_result()
    result_type = str(engine_result.result_type).split(".")[-1]
    outcome = "榮和" if "RonAgari" in result_type else "自摸" if "TsumoAgari" in result_type else "流局滿貫" if "NagashiMangan" in result_type else "流局"
    final_scores = hand_scores(table)
    changes = [
        final_scores[index] - state["match_start_scores"][index]
        for index in range(4)
    ]
    return {
        "round": f"{WIND_NAMES[int(table.game_wind)]}{table.oya + 1}局",
        "outcome": outcome,
        "result_type": result_type,
        "winners": [WIND_NAMES[int(table.players[index].wind)] + "家" for index in engine_result.winner],
        "losers": [WIND_NAMES[int(table.players[index].wind)] + "家" for index in engine_result.loser],
        "special_actions": state["special_history"],
        "turns": state["timeline"],
        "dora_indicators": [tile_text(tile) for tile in table.dora_indicator[: table.n_active_dora]],
        "player_reward": float(reward),
        "final_scores": {
            f"{WIND_NAMES[int(player.wind)]}家": final_scores[index]
            for index, player in enumerate(table.players)
        },
        "score_changes": {
            f"{WIND_NAMES[int(player.wind)]}家": changes[index]
            for index, player in enumerate(table.players)
        },
        "decisions": len(state["timeline"]) or len(state["match_history"]),
    }


def riichi_discards(state):
    """自家打牌時，宣告立直後可以打出的牌（動作編號）。

    門前、打出後聽牌、1000 點以上、牌山至少 4 張等條件由引擎判定。pymahjong 只接受一般牌作為立直宣告牌，
    手中只有赤五可打時無法以該張立直。"""
    env = state["env"].env
    if (
        state["mode"] != BATTLE_MODE or state.get("selected") is not None or state.get("match_over")
        or env.riichi_stage2 or env.t.get_phase() >= 4 or env.get_curr_player_id() != 0
    ):
        return []
    container = np.zeros(54, dtype=np.int8)
    mjai_log.pm.encv1_encode_action(env.t, 0, container)
    if not container[48]:
        return []
    tiles = {int(tile) for tile in mjai_log.pm.encv1_get_riichi_tiles(env.t)}
    return sorted(action for action in state["valid"] if action < 34 and action in tiles)
