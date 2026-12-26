"""Layer 1: 封裝 VLOG CQL 模型，輸入牌局狀態，輸出每個動作的 Q 值。"""
from __future__ import annotations
import torch, numpy as np
from pathlib import Path
from pymahjong.models import VLOGMahjong

# 34 種牌的名稱
TILE_NAMES = (
    [f"{i}m" for i in range(1, 10)] +
    [f"{i}p" for i in range(1, 10)] +
    [f"{i}s" for i in range(1, 10)] +
    ["E", "S", "W", "N", "P", "F", "C"]  # 東南西北白發中
)

# 47 維舊版動作類型
def action_name(action_idx: int) -> str:
    if action_idx < 34:
        return f"打牌{TILE_NAMES[action_idx]}"
    elif action_idx < 37:
        return f"打赤5[{action_idx-34}]"
    elif action_idx < 43:
        return f"吃[{action_idx-37}]"
    elif action_idx < 45:
        return f"碰[{action_idx-43}]"
    elif action_idx == 45:
        return "暗杠"
    elif action_idx == 46:
        return "明杠"
    return f"未知[{action_idx}]"


MODEL_PATH = Path(__file__).resolve().parents[3] / "data" / "models" / "mahjong_VLOG_CQL.pth"


class MahjongModel:
    """封裝 VLOG CQL 模型，提供 Q 值查詢。"""

    def __init__(self, model_path: str | Path = MODEL_PATH):
        model_path = Path(model_path)
        sd = torch.load(model_path, map_location="cpu", weights_only=False)
        self.model = VLOGMahjong(algorithm="ddqn")
        for k in list(sd.keys()):
            if k not in self.model.state_dict():
                sd.pop(k)
        self.model.load_state_dict(sd)
        self.model.eval()
        self.action_size = 47

    def q_values(self, obs: np.ndarray, sample: bool = False) -> np.ndarray:
        """輸入 (93,34) observation，輸出 (47,) Q 值。

        預設用潛變數的平均值 muz，同一局面每次結果相同，適合評分與教學比較；
        sample=True 時從潛變數分佈抽樣（與 pymahjong 對局時相同），供機器人保留出牌變化。
        """
        with torch.no_grad():
            x = torch.from_numpy(obs.astype(np.float32).reshape(1, 93, 34))
            enc = self.model.encoder(x)
            e = self.model.forward_fnn(enc)
            z = self.model.f_h2muzp(e)
            if sample:
                z = torch.normal(z, torch.exp(self.model.f_h2logsigzp(e)))
            q = self.model.f_s2q(z).numpy().flatten()
        return q

    def recommend(self, obs: np.ndarray, valid_actions: list[int]) -> tuple[int, np.ndarray]:
        """回傳 (最佳動作, Q值陣列)。"""
        q = self.q_values(obs)
        valid = [a for a in valid_actions if a < self.action_size]
        best = max(valid, key=lambda a: q[a])
        return best, q


if __name__ == "__main__":
    import pymahjong
    m = MahjongModel()
    env = pymahjong.SingleAgentMahjongEnv(opponent_agent="random")
    obs, _ = env.reset()
    valid = list(env.get_valid_actions())
    best, q = m.recommend(obs, valid)
    print("=== 你的手牌 ===")
    env.render()
    print(f"\n=== 模型建議打: {action_name(best)} (Q={q[best]:.1f}) ===")
    print("\n各合法動作 Q 值:")
    for a in valid:
        if a < 47:
            print(f"  {action_name(a):12s}  Q={q[a]:8.1f}")
