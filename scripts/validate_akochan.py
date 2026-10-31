"""驗證 mjai 事件流與 akochan 的整合：讓 VLOG 機器人打四家，在自家每個決策點檢查

1. 影子牌桌重播與實際牌桌一致；
2. 事件流停在 akochan 可評估的決策點（鳴牌後的打牌除外）；
3. akochan 能評估，並統計延遲與規則判斷（離聽牌太遠）的比例。

不寫入學習紀錄。用法：python3 scripts/validate_akochan.py [局數，預設 20]
"""
import json
import random
import sys
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pymahjong
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.riichi_tutor.app import bot_select  # noqa: E402
from src.riichi_tutor.engine import akochan_wrapper, mjai_log  # noqa: E402


def main(games):
    if not akochan_wrapper.available():
        sys.exit("找不到 external/akochan/system.exe，請先執行 bash scripts/build_akochan.sh")
    random.seed(0)
    np.random.seed(0)
    torch.manual_seed(0)
    stats, kinds, latency, failures = Counter(), Counter(), [], []
    for game in range(games):
        env = pymahjong.SingleAgentMahjongEnv(opponent_agent="random")
        env.opponent_agent = SimpleNamespace(select=bot_select)
        mjai_log.reset_env(env, oya=game % 4)
        done = False
        while not done:
            try:
                events = mjai_log.env_events(env)
                stats["重播一致"] += 1
            except mjai_log.ReplayMismatch as error:
                stats["重播不一致"] += 1
                failures.append((game, str(error)))
                break
            if akochan_wrapper.at_decision_point(events, 0):
                try:
                    started = time.time()
                    candidates = akochan_wrapper.review(events, 0)
                    latency.append(time.time() - started)
                    stats["規則判斷" if akochan_wrapper.is_rule_based(candidates) else "完整評估"] += 1
                except Exception as error:
                    stats["評估失敗"] += 1
                    failures.append((game, str(error)[:120], json.dumps(events[-3:], ensure_ascii=False)))
            else:
                stats[f"鳴牌後打牌（{events[-1]['type']}）"] += 1
            mask = np.zeros(54, dtype=bool)
            mask[list(env.get_valid_actions())] = True
            done = env.step(bot_select(env.get_obs(), mask))[2]
        replay = env.env.t.get_debug_replay()
        kinds.update(event["type"] for event in mjai_log.table_events(env.deal["seed"], env.deal["oya"], replay)[0])
        print(f"\r{game + 1}/{games} 局", end="", flush=True)
    print()
    print("結果：", dict(stats))
    print("事件種類：", dict(kinds))
    if latency:
        print(f"akochan 延遲：中位數 {np.median(latency):.2f}s  p95 {np.percentile(latency, 95):.2f}s  最慢 {max(latency):.2f}s")
    for failure in failures[:5]:
        print("失敗：", failure)
    return 1 if stats["重播不一致"] else 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 20))
