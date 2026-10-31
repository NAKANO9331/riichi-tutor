"""把 pymahjong 的牌局轉成 mjai 事件流，供 akochan 評估。

pymahjong 沒有牌譜匯出，對手的行動也在 env.step 內部執行。這裡用同一個亂數種子重建牌山，
在影子牌桌上重播 Table.get_debug_replay() 記下的每一次 make_selection，
比對每一步前後的手牌、牌河、副露、供託與寶牌，產生對應的 mjai 事件。
鳴牌要等所有人回應後才生效（可能被榮和或優先權覆蓋），因此一律以狀態差異為準，而不是以選擇為準。
"""
from __future__ import annotations
import random, re
from pymahjong import env_pymahjong

pm = env_pymahjong.pm

# pymahjong 1.1.2 的 MahjongEnv.reset(seed=...) 會寫入不存在的 Table.seed；補一個轉呼叫 set_seed 的屬性
if not hasattr(pm.Table, "seed"):
    pm.Table.seed = property(fset=pm.Table.set_seed)

HONORS = ["E", "S", "W", "N", "P", "F", "C"]
WINDS = ["E", "S", "W", "N"]
WIND_KEYS = ["east", "south", "west", "north"]


class ReplayMismatch(RuntimeError):
    """影子牌桌重播結果與實際牌桌不同（例如 reset 內部改用未設定種子的新局）。"""


def mjai_tile(tile) -> str:
    text = tile.to_string()            # 例：3m、0p（赤五）、6z（發）
    number, suit = text[0], text[1]
    if suit == "z":
        return HONORS[int(number) - 1]
    return f"5{suit}r" if number == "0" else text


def reset_env(env, oya: int, scores=None, kyoutaku: int = 0, honba: int = 0, game_wind: int = 0):
    """以自訂種子與場況（點數、供託、本場、場風）開新局，並記下重建牌山所需的資訊。

    SingleAgentMahjongEnv.reset 不接受點數等參數，所以直接重設內層牌桌，再推進到自家第一次決策；
    若自家還沒行動這局就結束（極少見），換一副牌重來。"""
    scores = [int(score) for score in (scores or [25000] * 4)]
    while True:
        seed = random.getrandbits(31)
        env.env.reset(oya=oya, game_wind=WIND_KEYS[game_wind], scores=scores, kyoutaku=kyoutaku, honba=honba, seed=seed)
        env._proceed_until_agent_turn()
        if not env.env.is_over():
            break
    env.deal = {"seed": seed, "oya": oya, "scores": scores, "kyoutaku": kyoutaku, "honba": honba, "game_wind": game_wind}
    return env.get_obs(), {}


def _snapshot(table):
    return {
        "hands": [[tile.id for tile in player.hand] for player in table.players],
        "rivers": [player.get_river().size() for player in table.players],
        "groups": [[[tile.id for tile in group.tiles] for group in player.get_fuuros()] for player in table.players],
        "riichibo": table.riichibo,
        "dora": table.n_active_dora,
    }


def _call_event(actor, group, target, target_tile):
    tiles = [mjai_tile(tile) for tile in group.tiles]
    if "*" in group.to_string():
        return {"type": "ankan", "actor": actor, "consumed": tiles}
    pai = tiles[group.take]
    consumed = tiles[:group.take] + tiles[group.take + 1:]
    if len(tiles) == 4:
        kind = "daiminkan"
    elif len({tile.tile for tile in group.tiles}) == 3:
        kind = "chi"
    else:
        kind = "pon"
    return {"type": kind, "actor": actor, "target": target, "pai": mjai_tile(target_tile) if target_tile else pai, "consumed": consumed}


def table_events(seed: int, oya: int, replay: str, viewer: int = 0, scores=None,
                 kyoutaku: int = 0, honba: int = 0, game_wind: int = 0):
    """重播一局並回傳 (mjai 事件, 影子牌桌)。viewer 以外的暗牌與摸牌以 "?" 表示。"""
    table = pm.Table()
    table.set_seed(seed)
    table.game_init_with_config([], scores or [25000] * 4, kyoutaku, honba, game_wind, oya)
    tiles_by_id = {}

    def visible(actor, tile):
        return mjai_tile(tile) if actor == viewer else "?"

    def remember(table_):
        for player in table_.players:
            for tile in player.hand:
                tiles_by_id[tile.id] = tile

    remember(table)
    dealer_hand = table.players[oya].hand
    events = [
        {"type": "start_game", "kyoku_first": 0, "aka_flag": True},
        {
            "type": "start_kyoku",
            "bakaze": WINDS[game_wind],
            "kyoku": oya + 1,
            "honba": honba,
            "kyotaku": kyoutaku,
            "oya": oya,
            "scores": [player.score for player in table.players],
            "dora_marker": mjai_tile(table.dora_indicator[0]),
            # 莊家配牌時已摸第 14 張（排在手牌最後），拆成配牌 13 張 + 一次 tsumo
            "tehais": [
                [visible(seat, tile) for tile in (player.hand[:13] if seat == oya else player.hand)]
                for seat, player in enumerate(table.players)
            ],
        },
        {"type": "tsumo", "actor": oya, "pai": visible(oya, dealer_hand[13])},
    ]
    last_draw = {oya: dealer_hand[13].id}
    last_discard = None          # (actor, tile)：鳴牌的對象
    pending_reach = None
    pending_dora = []            # 暗槓：選擇當下就翻寶牌，但槓子要等搶暗槓回應後才成立

    for index in (int(value) for value in re.findall(r"make_selection\((\d+)\)", replay)):
        if table.get_phase() >= 16:
            break
        phase = table.get_phase()
        actor = table.who_make_selection()
        action = (table.get_self_actions() if phase < 4 else table.get_response_actions())[index]
        before = _snapshot(table)
        table.make_selection(index)
        remember(table)
        after = _snapshot(table)

        if action.action == pm.BaseAction.Riichi:
            events.append({"type": "reach", "actor": actor})
            pending_reach = actor

        if after["riichibo"] > before["riichibo"] and pending_reach is not None:
            events.append({"type": "reach_accepted", "actor": pending_reach})
            pending_reach = None

        for seat, player in enumerate(table.players):
            groups = player.get_fuuros()
            for position, group_ids in enumerate(after["groups"][seat]):
                if position >= len(before["groups"][seat]):
                    target, target_tile = last_discard if last_discard else (None, None)
                    events.append(_call_event(seat, groups[position], target, target_tile))
                    if events[-1]["type"] == "ankan":
                        # mjai（與 akochan）要求順序為 ankan → dora → 嶺上 tsumo
                        events.extend(pending_dora)
                        pending_dora.clear()
                elif len(group_ids) > len(before["groups"][seat][position]):
                    # 加槓：原本的碰從 3 張變 4 張（搶槓回應後才生效，不一定與手牌減少同一步）
                    added = next(tile_id for tile_id in group_ids if tile_id not in before["groups"][seat][position])
                    events.append({
                        "type": "kakan",
                        "actor": seat,
                        "pai": mjai_tile(tiles_by_id[added]),
                        "consumed": [mjai_tile(tiles_by_id[tile_id]) for tile_id in before["groups"][seat][position]],
                    })

        if after["dora"] > before["dora"]:
            revealed = [
                {"type": "dora", "dora_marker": mjai_tile(table.dora_indicator[number])}
                for number in range(before["dora"], after["dora"])
            ]
            ankan_pending = action.action == pm.BaseAction.AnKan and events[-1]["type"] != "ankan"
            (pending_dora if ankan_pending else events).extend(revealed)

        # 明槓／加槓的槓寶牌在下一次打牌時翻開；放在打牌之前，讓他家對這張牌的決策點以 dahai 結尾
        for seat in range(4):
            if after["rivers"][seat] > before["rivers"][seat]:
                lost = [tile_id for tile_id in before["hands"][seat] if tile_id not in after["hands"][seat]]
                tile = tiles_by_id[lost[0]]
                events.append({"type": "dahai", "actor": seat, "pai": mjai_tile(tile), "tsumogiri": tile.id == last_draw.get(seat)})
                last_discard = (seat, tile)

        for seat in range(4):
            drawn = [tile_id for tile_id in after["hands"][seat] if tile_id not in before["hands"][seat]]
            if drawn:
                last_draw[seat] = drawn[0]
                events.append({"type": "tsumo", "actor": seat, "pai": visible(seat, tiles_by_id[drawn[0]])})

    return events, table


def env_events(env, viewer: int = 0) -> list[dict]:
    """把 SingleAgentMahjongEnv 目前這一局轉成 mjai 事件流，並確認重播與實際牌桌一致。"""
    deal = getattr(env, "deal", None)
    if deal is None:
        raise ReplayMismatch("這一局不是用 reset_env 開的，沒有種子可重建牌山")
    live = env.env.t
    events, shadow = table_events(
        deal["seed"], deal["oya"], live.get_debug_replay(), viewer,
        deal.get("scores"), deal.get("kyoutaku", 0), deal.get("honba", 0), deal.get("game_wind", 0),
    )
    if _snapshot(shadow) != _snapshot(live):
        raise ReplayMismatch("影子牌桌重播結果與實際牌局不同")
    return events
