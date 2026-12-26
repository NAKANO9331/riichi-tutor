"""產生 agent 離線題庫（src/riichi_tutor/agent/bank/positions.json）。

題庫用來在沒有 pymahjong／模型權重／akochan 的環境下測試與評測 agent。
候選的 Q 值與攻守估計由下方「替身評分」產生：它是可重現的簡化模型（向聽、進張、現物／筋），
不是 VLOG-CQL 或 akochan 的輸出；線上使用時由 LiveBackend 換成真正的引擎。

用法：python3 scripts/build_agent_positions.py [題數，預設 40]
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from riichi_tutor.agent import tiles  # noqa: E402
from riichi_tutor.agent import position as pos  # noqa: E402

OUT = ROOT / "src" / "riichi_tutor" / "agent" / "bank" / "positions.json"
SEATS = ["西", "南", "北", "東"]   # players[0] 是學習者


def stand_in_engine(position: dict) -> None:
    """替身評分：填入 legal_discards_by_q 與 risk_by_tile。"""
    visible = pos.visible_tiles(position)
    riichi = pos.riichi_players(position)
    dora = {tiles.dora_from_indicator(name) for name in position.get("dora_indicators") or []}
    risk_table, ranking = {}, []
    for tile in sorted({tiles.base(t) for t in position["hand"]}, key=tiles.tile_index):
        eff = tiles.acceptance(position["hand"], tile, visible)
        value = -1.2 * eff["shanten_after"] + 0.04 * eff["count"] - (0.3 if tile in dora else 0.0)
        safe = 1.0
        for seat in riichi:
            player = position["players"][seat]
            info = tiles.safety(tile, [item["tile"] for item in player["river"]], pos.riichi_index(player), visible)
            if info["genbutsu"]:
                p = 0.0
            elif info["honor"]:
                p = 0.008 if info["visible_copies"] >= 2 else 0.03 if info["visible_copies"] == 1 else 0.06
            elif info["suji"]:
                p = 0.03 if tiles.rank(tile) in (1, 9) else 0.04
            else:
                r = tiles.rank(tile)
                p = 0.05 if r in (1, 9) else 0.07 if r in (2, 8) else 0.12 + 0.01 * (r == 5)
            safe *= 1 - p
        deal_in = round(1 - safe, 4) if riichi else 0.004
        expected = value - deal_in * 15
        risk_table[tile] = {"deal_in_rate": deal_in, "value_after": round(value, 2), "expected": round(expected, 2)}
        # 主評分另有形狀偏好（先打字牌與么九），因此偶爾與攻守估計意見相左，對應「評分有分歧」
        shape = 0.3 if tiles.is_honor(tile) or tiles.rank(tile) in (1, 9) else 0.0
        ranking.append({"tile": tile, "q": round(1.0 + 0.8 * expected + shape, 3)})
    position["legal_discards_by_q"] = sorted(ranking, key=lambda item: -item["q"])
    position["risk_by_tile"] = risk_table


def flagship() -> dict:
    """簡報與報告使用的例題：對家東家立直，五索是生張、東是現物。"""
    east_river = ["9m", "北", "1p", "東", "白", "6s", "1s", "9p"]
    position = {
        "id": "deck-east-riichi",
        "round": "東2局", "stage": "中盤", "turn_number": 9, "tiles_remaining": 41,
        "dora_indicators": ["8m"],
        "hand": ["2m", "3m", "4m", "6m", "7m", "8m", "3p", "4p", "5p", "7p", "2s", "3s", "東", "5s"],
        "players": [
            {"seat": "西", "score": 25000, "riichi": False, "open_melds": [],
             "river": [{"tile": t, "riichi_discard": False} for t in ["南", "1m", "9p", "西", "中", "8p", "4s"]]},
            {"seat": "南", "score": 24000, "riichi": False, "open_melds": [],
             "river": [{"tile": t, "riichi_discard": False} for t in ["北", "1p", "9s", "3m", "中", "6p"]]},
            {"seat": "北", "score": 23000, "riichi": False, "open_melds": [],
             "river": [{"tile": t, "riichi_discard": False} for t in ["9m", "2p", "西", "7s", "1m", "白"]]},
            {"seat": "東", "score": 27000, "riichi": True, "open_melds": [],
             "river": [{"tile": t, "riichi_discard": i == 5} for i, t in enumerate(east_river)]},
        ],
        "tags": ["flagship"],
    }
    stand_in_engine(position)
    return position


def random_position(rng: random.Random, number: int) -> dict:
    wall = [name for name in tiles.TILE_NAMES for _ in range(4)]
    rng.shuffle(wall)

    def take(name):
        wall.remove(name)
        return name

    # 先組一副接近完成的手牌（四組＋雀頭），再換掉兩到三張，向聽約 1–3
    hand = []
    while len(hand) < 12:
        start = rng.randrange(27)
        if rng.random() < 0.75 and start < 27 and start % 9 <= 6:
            group = [tiles.TILE_NAMES[start + k] for k in range(3)]
        else:
            group = [tiles.TILE_NAMES[start]] * 3
        if all(wall.count(t) >= group.count(t) for t in group):
            hand += [take(t) for t in group]
    pair = rng.choice([t for t in sorted(set(wall), key=tiles.tile_index) if wall.count(t) >= 2])   # 排序：不受 hash 種子影響
    hand += [take(pair), take(pair)]
    for _ in range(rng.choice([2, 3])):
        removed = rng.choice(hand)
        hand.remove(removed)
        wall.append(removed)
    while len(hand) < 14:
        hand.append(take(rng.choice(wall)))

    turn = rng.randint(4, 15)
    stage = "序盤" if turn <= 6 else "中盤" if turn <= 11 else "後盤"
    riichi_seat = rng.choice([None, None, 1, 2, 3]) if turn >= 6 else None
    players = []
    for seat_index, seat in enumerate(SEATS):
        length = max(3, turn - rng.randint(0, 1))
        river = [{"tile": take(rng.choice(wall)), "riichi_discard": False} for _ in range(length)]
        riichi = seat_index == riichi_seat
        if riichi:
            river[rng.randint(max(2, length - 5), length - 1)]["riichi_discard"] = True
        players.append({"seat": seat, "score": rng.choice(range(18000, 36001, 1000)),
                        "riichi": riichi, "open_melds": [], "river": river})
    position = {
        "id": f"gen-{number:03d}", "round": rng.choice(["東1局", "東2局", "東3局", "東4局"]),
        "stage": stage, "turn_number": turn, "tiles_remaining": max(4, 70 - 4 * turn),
        "dora_indicators": [take(rng.choice(wall))], "hand": sorted(hand, key=tiles.tile_index),
        "players": players, "tags": [],
    }
    stand_in_engine(position)
    return position


def tag(position: dict) -> None:
    order = pos.ranking(position)
    best = order[0]["tile"]
    widest = max((pos.efficiency(position, item["tile"]) for item in order),
                 key=lambda item: (-item["shanten_after"], item["count"]))
    if pos.riichi_players(position):
        position["tags"].append("defense")
        safe = [t for t in {tiles.base(x) for x in position["hand"]}
                if all(info["genbutsu"] for info in pos.safety_against(position, t))]
        if safe:
            position["tags"].append("reverse")
            position["reverse"] = {"goal": "fold", "prompt": "這局該轉守：找出手牌中對所有立直者都是現物的牌",
                                   "answers": sorted(safe, key=tiles.tile_index)}
    else:
        position["tags"].append("efficiency")
    if widest["tile"] != best:
        position["tags"].append("counterexample")   # 進張最廣的牌不是推薦打法
    if position["stage"] == "後盤":
        position["tags"].append("situation")


def main(count: int = 40) -> None:
    rng = random.Random(20261224)
    positions = [flagship()]
    number = 0
    while len(positions) < count:
        number += 1
        candidate = random_position(rng, number)
        shanten = tiles.shanten(tiles.counts_of(candidate["hand"]))
        if 1 <= shanten <= 3 and len(candidate["legal_discards_by_q"]) >= 6:
            positions.append(candidate)
    for item in positions:
        tag(item)
        pos.validate(item)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(positions, ensure_ascii=False, indent=1), encoding="utf-8")
    kinds = {k: sum(k in p["tags"] for p in positions) for k in ("defense", "efficiency", "reverse", "counterexample", "situation")}
    print(f"wrote {len(positions)} positions to {OUT.relative_to(ROOT)}: {kinds}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 40)
