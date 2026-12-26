"""對手機器人：由 VLOG-CQL 模型選擇動作。"""

from ..engine.model_wrapper import MahjongModel

MODEL = MahjongModel()


def bot_select(observation, action_mask, greedy=True):
    valid = [index for index, legal in enumerate(action_mask) if legal]
    for action in (50, 49, 48):
        if action in valid:
            return action
    rated = [action for action in valid if action < 47]
    if rated:
        q_values = MODEL.q_values(observation, sample=True)
        return max(rated, key=lambda action: q_values[action])
    return 52 if 52 in valid else 53 if 53 in valid else valid[0]


def riichi_minded_select(observation, action_mask, greedy=True):
    """防守題的對手：用評分模型打牌但不鳴牌，才會有人聽牌立直；隨機對手幾乎不可能聽牌。"""
    valid = [index for index, legal in enumerate(action_mask) if legal]
    for action in (50, 49, 48):
        if action in valid:
            return action
    discards = [action for action in valid if action < 37]
    if discards:
        q_values = MODEL.q_values(observation)
        return max(discards, key=lambda action: q_values[action])
    return 52 if 52 in valid else 53 if 53 in valid else valid[0]
