"""出題：依弱點挑選下一題，每五題一題檢核題。"""
import random
import secrets
from types import SimpleNamespace

import pymahjong

from ..engine.mjai_log import reset_env
from ..game.bots import riichi_minded_select
from ..game.constants import PRACTICE_MODE
from ..game.rules import current_shanten, discard_actions
from ..game.session import advance_to_discard, make_state, random_situation
from .profile import weakest_focus, weakest_stage

CHECK_EVERY = 5      # 每 5 題有一題檢核題：不給提示與解說，用來看學習者自己打時的程度


def plain_reason(profile, focus, stage):
    """用一句白話說明為什麼出這一題。"""
    if not profile["attempts"]:
        return f"第一題先從{stage}開始，之後會依你的作答調整。"
    if focus == "防守強化":
        return f"你最近防守失誤較多，這題練{stage}的防守。"
    if focus == "牌效強化":
        return f"你最近牌效失誤較多，這題練{stage}的手牌推進。"
    return f"最近沒有明顯弱點，這題練{stage}的綜合判斷。"


def practice_question(profile):
    """下一題練習；輪到檢核題時標記起來。"""
    state = targeted_question(profile, PRACTICE_MODE)
    state["question_id"] = secrets.token_urlsafe(9)
    state["check_question"] = (profile["practice_answers"] + 1) % CHECK_EVERY == 0
    if state["check_question"]:
        state["training_reason"] = "每 5 題一次，這題不給提示和解說，用來看你自己打時的程度。"
    return state


def targeted_question(profile, mode):
    focus = weakest_focus(profile)
    candidates = []
    rotating_stage = ("中盤", "後盤", "中盤", "序盤", "後盤")[profile["attempts"] % 5]
    weak_stage = weakest_stage(profile)
    stage = weak_stage if weak_stage and profile["attempts"] % 4 != 0 else rotating_stage
    if focus == "防守強化" and stage == "序盤":
        stage = "中盤"
    bounds = {"序盤": (2, 4), "中盤": (7, 10), "後盤": (12, 15)}
    sample_count = 6 if stage != "後盤" else 8

    for _ in range(sample_count * 3):
        env = pymahjong.SingleAgentMahjongEnv(opponent_agent="random")
        if focus == "防守強化":
            env.opponent_agent = SimpleNamespace(select=riichi_minded_select)
        observation, info = reset_env(env, **random_situation())
        target_turns = random.randint(*bounds[stage])
        for turn in range(target_turns):
            valid = discard_actions(env)
            if not valid:
                observation, ended = advance_to_discard(env)
                if ended:
                    break
                valid = discard_actions(env)
            try:
                observation, reward, terminated, truncated, info = env.step(
                    random.choice(valid)
                )
            except Exception:
                terminated = True
            if terminated:
                break
            observation, ended = advance_to_discard(env)
            if ended:
                break
        if env.env.is_over() or not discard_actions(env):
            continue
        if len(env.env.t.players[0].get_river().river) < bounds[stage][0]:
            continue

        state = make_state(env, profile=profile, mode=mode, focus=focus)
        table = env.env.t
        opponents = table.players[1:]
        riichi_count = sum(
            player.riichi or player.double_riichi for player in opponents
        )
        open_melds = sum(len(player.get_fuuros()) for player in opponents)
        legal_count = len(state["valid"])
        sorted_q = sorted(
            (float(state["q"][action]) for action in state["valid"]),
            reverse=True,
        )
        q_gap = sorted_q[0] - sorted_q[1] if len(sorted_q) > 1 else 0

        if focus == "防守強化":
            score = (
                riichi_count * 1000
                + open_melds * 80
                + max(0, 70 - table.get_remain_tile())
                + legal_count
            )
        elif focus == "牌效強化":
            player_shanten = current_shanten(table.players[0])
            score = legal_count * 4 + min(q_gap, 8)
            if 1 <= player_shanten <= 3:
                score += 30
            if not riichi_count:
                score += 15
        else:
            score = legal_count * 3 + min(q_gap, 8) + open_melds * 5
        candidates.append((score, state))
        if len(candidates) >= sample_count:
            break

    if not candidates:
        fallback = make_state(profile=profile, mode=mode, focus=f"{focus}（抽題回退）")
        fallback["training_reason"] = "暫時未抽到符合目標的局況，本題先練綜合判斷。"
        return fallback

    candidates.sort(key=lambda item: item[0], reverse=True)
    chosen = candidates[0][1]
    chosen["training_reason"] = plain_reason(profile, focus, stage)
    if focus == "防守強化":
        table = chosen["env"].env.t
        has_direct_threat = any(
            player.riichi or player.double_riichi or player.get_fuuros()
            for player in table.players[1:]
        )
        if not has_direct_threat:
            chosen["focus"] = "防守強化（中後盤風險辨識）"
            chosen["training_reason"] = "本題沒有明確立直威脅，先練習中後盤風險辨識。"
    return chosen
