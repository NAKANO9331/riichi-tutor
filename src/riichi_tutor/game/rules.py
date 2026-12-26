"""牌理計算：向聽、有效進張、場上可見的牌、牌河與副露。"""

from ..engine import mjai_log
from .constants import ACTION_NAMES, HONOR_CODES, TILE_NAMES


def tile_id(tile):
    return int(tile.tile)


def tile_text(tile):
    index = tile_id(tile)
    if tile.red_dora and index in (4, 13, 22):
        return f"赤{TILE_NAMES[index]}"
    return TILE_NAMES[index]


def discard_actions(env):
    return [int(action) for action in env.get_valid_actions() if 0 <= int(action) < 37]


def shanten(counts, open_melds=0):
    best = 8

    def walk(index, melds, pairs, shapes):
        nonlocal best
        while index < 34 and counts[index] == 0:
            index += 1
        if index == 34:
            total_melds = melds + open_melds
            usable_shapes = min(shapes, 4 - total_melds)
            best = min(best, 8 - total_melds * 2 - usable_shapes - pairs)
            return

        counts[index] -= 1
        walk(index, melds, pairs, shapes)
        counts[index] += 1

        if counts[index] >= 3:
            counts[index] -= 3
            walk(index, melds + 1, pairs, shapes)
            counts[index] += 3

        if index < 27 and index % 9 <= 6 and counts[index + 1] and counts[index + 2]:
            counts[index] -= 1
            counts[index + 1] -= 1
            counts[index + 2] -= 1
            walk(index, melds + 1, pairs, shapes)
            counts[index] += 1
            counts[index + 1] += 1
            counts[index + 2] += 1

        if pairs == 0 and counts[index] >= 2:
            counts[index] -= 2
            walk(index, melds, 1, shapes)
            counts[index] += 2

        if counts[index] >= 2:
            counts[index] -= 2
            walk(index, melds, pairs, shapes + 1)
            counts[index] += 2

        if index < 27 and index % 9 <= 7 and counts[index + 1]:
            counts[index] -= 1
            counts[index + 1] -= 1
            walk(index, melds, pairs, shapes + 1)
            counts[index] += 1
            counts[index + 1] += 1

        if index < 27 and index % 9 <= 6 and counts[index + 2]:
            counts[index] -= 1
            counts[index + 2] -= 1
            walk(index, melds, pairs, shapes + 1)
            counts[index] += 1
            counts[index + 2] += 1

    walk(0, 0, 0, 0)

    if open_melds == 0:
        pairs = sum(count >= 2 for count in counts)
        distinct = sum(count > 0 for count in counts)
        seven_pairs = 6 - pairs + max(0, 7 - distinct)
        terminals = [0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33]
        terminal_types = sum(counts[index] > 0 for index in terminals)
        terminal_pair = any(counts[index] >= 2 for index in terminals)
        thirteen_orphans = 13 - terminal_types - int(terminal_pair)
        return min(best, seven_pairs, thirteen_orphans)
    return best


def visible_tile_ids(table):
    visible = []
    for player in table.players:
        # 被吃碰槓走的牌仍留在引擎的牌河紀錄裡（remain=False），已算在副露，不能重複扣
        visible.extend(tile_id(item.tile) for item in player.get_river().river if item.remain)
        for group in player.get_fuuros():
            visible.extend(tile_id(tile) for tile in group.tiles)
    return visible


def mistake_kind(state, action):
    table = state["env"].env.t
    someone_riichi = any(
        player.riichi or player.double_riichi for player in table.players[1:]
    )
    base_tile = action if action < 34 else {34: 4, 35: 13, 36: 22}[action]
    rank = base_tile % 9 + 1
    middle_tile = base_tile < 27 and 3 <= rank <= 7
    fresh_honor = base_tile >= 27 and base_tile not in visible_tile_ids(table)
    if someone_riichi and (fresh_honor or middle_tile):
        return "防守失誤"
    return "牌效問題"


def current_shanten(player):
    counts = [0] * 34
    for tile in player.hand:
        counts[tile_id(tile)] += 1
    return shanten(counts, len(player.get_fuuros()))


def tile_acceptance(table, candidates):
    """打出各候選牌後的向聽數與有效進張。

    未見枚數 = 4 − 自己手牌 − 四家牌河 − 所有副露 − 寶牌指示牌（打出的那張也算已見）；
    不知道他家暗牌，所以是可能摸到的上限。candidates 為打牌動作編號，回傳 {動作: 結果}。"""
    player = table.players[0]
    open_melds = len(player.get_fuuros())
    counts = [0] * 34
    for tile in player.hand:
        counts[tile_id(tile)] += 1
    seen = [0] * 34
    for index in visible_tile_ids(table):
        seen[index] += 1
    for tile in table.dora_indicator[: table.n_active_dora]:
        seen[tile_id(tile)] += 1
    results = {}
    for action in candidates:
        discard = action if action < 34 else {34: 4, 35: 13, 36: 22}[action]
        if counts[discard] == 0:
            continue
        counts[discard] -= 1
        after = shanten(counts, open_melds)
        tiles, total = [], 0
        for index in range(34):
            left = 4 - counts[index] - seen[index] - (index == discard)
            if left <= 0:
                continue
            counts[index] += 1
            if shanten(counts, open_melds) < after:
                tiles.append(TILE_NAMES[index])
                total += left
            counts[index] -= 1
        counts[discard] += 1
        results[action] = {"tile": ACTION_NAMES[action], "shanten_after": after, "kinds": len(tiles),
                           "count": total, "tiles": tiles}
    return results


def tiles_passed_after_riichi(env):
    """各家立直之後，別人打出而他沒有和的牌：對他是安全牌（振聽），牌河裡卻看不出來。
    牌局無法重建時回傳空列表，只以牌河判斷。"""
    passed = [[], [], [], []]
    try:
        events = mjai_log.env_events(env)
    except mjai_log.ReplayMismatch:
        return passed
    declared = set()
    for event in events:
        if event["type"] == "reach_accepted":
            declared.add(event["actor"])
        elif event["type"] == "dahai":
            for seat in declared - {event["actor"]}:
                name = tile_name_from_mjai(event["pai"])
                if name not in passed[seat]:
                    passed[seat].append(name)
    return passed


def tile_name_from_mjai(pai):
    if pai in HONOR_CODES:
        return TILE_NAMES[27 + HONOR_CODES.index(pai)]
    return f"赤{pai[:2]}" if pai.endswith("r") else pai


def tile_code(tile):
    index = tile_id(tile)
    if index < 9:
        return f"{index + 1}m"
    if index < 18:
        return f"{index - 8}p"
    if index < 27:
        return f"{index - 17}s"
    return HONOR_CODES[index - 27]


def tile_action(tile):
    index = tile_id(tile)
    if tile.red_dora and index in (4, 13, 22):
        return {4: 34, 13: 35, 22: 36}[index]
    return index
