import asyncio
import json
import os
import random
import re
import secrets
import sqlite3
import time
from types import SimpleNamespace
from pathlib import Path

import gradio as gr
import numpy as np
import pymahjong
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types

from src.riichi_tutor.engine.model_wrapper import MahjongModel
from src.riichi_tutor.engine import mjai_log
from src.riichi_tutor.engine.mjai_log import reset_env
from src.riichi_tutor.diagnosis import risk_evidence
from src.riichi_tutor.learner.dashboard import summarize as summarize_dashboard
from src.riichi_tutor.accounts import (
    COOKIE_NAME,
    SESSION_SECONDS,
    authenticate_user,
    create_session,
    create_user,
    normalize_username,
    revoke_session,
    user_from_session,
    valid_password,
)
from src.riichi_tutor.learning_history import claim_anonymous_events, load_events, save_event


TILE_NAMES = (
    [f"{i}m" for i in range(1, 10)]
    + [f"{i}p" for i in range(1, 10)]
    + [f"{i}s" for i in range(1, 10)]
    + ["東", "南", "西", "北", "白", "發", "中"]
)
ACTION_NAMES = TILE_NAMES + ["赤5m", "赤5p", "赤5s"]
ACTION_NAMES += ["吃（左）", "吃（中）", "吃（右）", "吃（左）", "吃（中）", "吃（右）", "碰", "碰", "暗槓", "明槓", "加槓", "立直", "榮和", "自摸", "九種九牌", "不立直", "略過鳴牌"]
WIND_NAMES = ["東", "南", "西", "北"]
MAX_BUTTONS = 14
DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
PRACTICE_MODE = "練習模式（作答後揭曉 Q 值）"
BATTLE_MODE = "機器人對戰（終局統一複盤）"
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


def fuuro_text(player):
    groups = []
    for group in player.get_fuuros():
        groups.append("[" + " ".join(tile_text(tile) for tile in group.tiles) + "]")
    return " ".join(groups) if groups else "無"


def opponent_text(player, seat):
    backs = " ".join("▣" for _ in player.hand)
    riichi = "｜立直" if player.riichi or player.double_riichi else ""
    return (
        f"### {seat}家　{player.score:,} 點{riichi}\n"
        f"牌背：{backs or '—'}\n\n"
        f"副露：{fuuro_text(player)}"
    )


def river_text(player, seat):
    tiles = []
    for river_tile in player.get_river().river:
        marker = "↪" if river_tile.riichi else ""
        tiles.append(marker + tile_text(river_tile.tile))
    return f"**{seat}家：** " + ("　".join(tiles) if tiles else "—")


def visible_tile_ids(table):
    visible = []
    for player in table.players:
        visible.extend(tile_id(item.tile) for item in player.get_river().river)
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


def analysis_payload(state, action, confidence=3, with_evidence=False):
    """with_evidence 時另以攻守評估器計算放銃率與打牌後期望（每次約 0.3–3 秒），
    用來分類牌效／防守並提供解說依據；只在作答後等待分析的練習模式開啟。"""
    table = state["env"].env.t
    players = table.players
    best = state["best"]
    chosen_q = float(state["q"][action])
    best_q = float(state["q"][best])
    difference = abs(best_q - chosen_q)
    evidence = (
        risk_evidence.risk_evidence(state["env"], action, best, ACTION_NAMES)
        if with_evidence and action < 37 else None
    )
    if action == best:
        level = "模型首選"
        category = "選擇良好"
    else:
        level = "合理選擇" if difference < 0.5 else "小失誤" if difference <= 2 else "大失誤"
        if difference < 0.5:
            category = "選擇差異很小"
        elif action >= 37:
            category = "副露判斷"
        else:
            category = risk_evidence.classify(evidence) if evidence else mistake_kind(state, action)

    player_data = []
    for player in players:
        river = []
        for item in player.get_river().river:
            river.append({"tile": tile_text(item.tile), "riichi_discard": bool(item.riichi)})
        player_data.append(
            {
                "seat": WIND_NAMES[int(player.wind)],
                "score": int(player.score),
                "riichi": bool(player.riichi or player.double_riichi),
                "open_melds": [
                    [tile_text(tile) for tile in group.tiles] for group in player.get_fuuros()
                ],
                "river": river,
            }
        )

    q_choices = []
    for valid_action in state["valid"]:
        if valid_action >= 47:
            continue
        q_choices.append(
            {
                "tile": ACTION_NAMES[valid_action],
                "q": round(float(state["q"][valid_action]), 3),
            }
        )
    q_choices.sort(key=lambda item: item["q"], reverse=True)

    # 牌效依據：系統實際計算的有效進張，供解說引用（不讓文字教練自行估算枚數）
    acceptance = None
    if action < 37 and best is not None and best < 37:
        computed = tile_acceptance(table, [candidate for candidate in state["valid"] if candidate < 37])
        if action in computed and best in computed:
            widest = max(computed.values(), key=lambda item: (-item["shanten_after"], item["count"]))
            acceptance = {"chosen": computed[action], "recommended": computed[best], "widest": widest}

    profile = state["profile"]
    riichi_opponents = sum(bool(player.riichi or player.double_riichi) for player in players[1:])
    base_tile = action if action < 34 else {34: 4, 35: 13, 36: 22}.get(action, action)
    rank = base_tile % 9 + 1
    risk_proxy = bool(riichi_opponents and (
        base_tile < 27 and 3 <= rank <= 7
        or base_tile >= 27 and base_tile not in visible_tile_ids(table)
    ))
    return {
        "round": f"{WIND_NAMES[int(table.game_wind)]}{table.oya + 1}局",
        "stage": state["stage"],
        "turn_number": state["turn_number"],
        "honba": int(table.honba),
        "riichi_sticks": int(table.riichibo),
        "tiles_remaining": int(table.get_remain_tile()),
        "dora_indicators": [
            tile_text(tile) for tile in table.dora_indicator[: table.n_active_dora]
        ],
        "hand": [tile_text(tile) for tile in sorted(players[0].hand, key=tile_id)],
        "shanten": current_shanten(players[0]),
        "own_open_melds": [
            [tile_text(tile) for tile in group.tiles] for group in players[0].get_fuuros()
        ],
        "players": player_data,
        "legal_discards_by_q": q_choices,
        "chosen_tile": ACTION_NAMES[action],
        "chosen_q": round(chosen_q, 3),
        "recommended_tile": ACTION_NAMES[best],
        "recommended_q": round(best_q, 3),
        "q_gap": round(difference, 3),
        "severity": level,
        "category": category,
        "risk_evaluation": evidence,
        "tile_acceptance": acceptance,
        "learner_reflection": {
            "confidence_from_1_to_5": int(confidence),
        },
        "session_learning_profile": {
            "attempts": profile["attempts"],
            "model_matches": profile["matches"],
            "average_q_gap": round(
                profile["q_gap_sum"] / profile["attempts"], 3
            ) if profile["attempts"] else 0,
            "mistake_counts": profile["mistakes"],
            "high_confidence_mistakes": profile["high_confidence_mistakes"],
        },
        "training_focus": state["focus"],
        "decision_context": {
            "riichi_opponents": riichi_opponents,
            "risk_proxy": risk_proxy,
            "own_open_melds": len(players[0].get_fuuros()),
        },
    }


OFFLINE_GUIDANCE = {
    # 類型：（牌效段落補充、下一巡思考、反思題）
    "牌效問題": (
        "差距主要來自打牌後手牌的價值：比較兩張牌打出後還留下哪些搭子，以及各自能接受的有效進張。",
        "下一巡摸牌後，先數一數每個候選打出後的有效進張種類與枚數，再決定要留哪個搭子。",
        "如果再遇到同樣的手牌，打出推薦的牌之後，哪些牌進來可以向聽前進？你原本的打法又少了哪幾種？",
    ),
    "防守失誤": (
        "兩者打牌後的手牌價值相近，差距主要在安全度。",
        "下一巡若他家仍在進攻，先列出對方牌河裡的現物，再從筋與已見枚數多的字牌中挑選。",
        "對方立直後打過哪些牌？其中哪幾張對你的候選來說是現物或筋？",
    ),
    "評分有分歧": (
        "兩套評估對這手看法不同，牌型上兩種打法各有道理，不計為失誤。",
        "下一巡留意場況變化：他家開始進攻就偏向安全的一方；場況平穩就偏向手牌價值高的一方。",
        "你選這張牌時，比較重視速度、打點還是安全？場況改變時你會怎麼調整？",
    ),
    "副露判斷": (
        "差距來自鳴牌的選擇，鳴牌會改變手牌速度與可做的役。",
        "下一次有鳴牌機會時，先確認鳴牌後是否有役、能否明顯加快聽牌。",
        "這次鳴牌之後，手牌還剩哪些役的可能？",
    ),
}
DEFAULT_GUIDANCE = (
    "兩者差距不大，重點是確認打出後的形狀沒有損失有效進張。",
    "延續目前的方針，摸牌後確認是否出現更好的形狀，或是否需要轉為防守。",
    "這手牌目前最需要的是哪幾張牌？下一巡摸到時你會打什麼？",
)


CATEGORY_MEANING = {
    "選擇良好": "與推薦打法相同。",
    "選擇差異很小": "差距在 0.5 以內，屬於可接受的風格差異，不計失誤。",
    "牌效問題": "差距主要來自打牌後的手牌推進與形狀。",
    "防守失誤": "差距主要來自這一打的放銃風險。",
    "評分有分歧": "另一套攻守評估認為你的選擇同樣成立，不計失誤。",
    "副露判斷": "差距來自鳴牌與否的選擇。",
}


def dora_from_indicator(name):
    """寶牌指示牌的下一張：數牌 9→1、風牌 東南西北循環、三元牌 白發中循環。"""
    index = TILE_NAMES.index(name.replace("赤", ""))
    if index < 27:
        return TILE_NAMES[index - index % 9 + (index % 9 + 1) % 9]
    if index < 31:
        return TILE_NAMES[27 + (index - 27 + 1) % 4]
    return TILE_NAMES[31 + (index - 31 + 1) % 3]


def acceptance_text(item):
    tiles = "、".join(item["tiles"]) or "無"
    if item["shanten_after"] == 0:
        return f"打 {item['tile']} 後聽牌，待 {tiles}（{item['kinds']} 種 {item['count']} 枚）"
    return f"打 {item['tile']} 後 {item['shanten_after']} 向聽，有效進張 {item['kinds']} 種 {item['count']} 枚（{tiles}）"


def offline_analysis(payload):
    """未設定文字教練或服務失敗時，用評分與牌局資料組成的完整解析（與文字教練相同的段落）。"""
    chosen, recommended = payload["chosen_tile"], payload["recommended_tile"]
    ranking = payload.get("legal_discards_by_q") or []
    rank = next((index + 1 for index, item in enumerate(ranking) if item["tile"] == chosen), None)
    category = payload["category"]
    efficiency_note, next_turn, reflection = OFFLINE_GUIDANCE.get(category, DEFAULT_GUIDANCE)
    riichi = (payload.get("decision_context") or {}).get("riichi_opponents", 0)
    if category == "防守失誤" and not riichi:
        # 沒有人立直時的防守題：風險來自副露或中後盤的進攻跡象
        next_turn = "沒有人立直時也要看他家的副露與捨牌速度；中後盤有人明顯進攻，就先打對他安全的牌。"
        reflection = "目前哪一家看起來最接近聽牌？你的候選中哪幾張對他比較安全？"
    evidence = payload.get("risk_evaluation")
    acceptance = payload.get("tile_acceptance")
    indicators = payload.get("dora_indicators") or []
    dora = "、".join(indicators) or "未揭示"
    dora_tiles = [dora_from_indicator(name) for name in indicators]
    confidence = (payload.get("learner_reflection") or {}).get("confidence_from_1_to_5")

    # 判斷摘要
    if chosen == recommended:
        summary = f"你打出 {chosen}，與推薦打法一致（Q {payload['chosen_q']:.2f}）。"
        if len(ranking) > 1:
            margin = ranking[0]["q"] - ranking[1]["q"]
            summary += (
                f"次佳是 {ranking[1]['tile']}，只差 {margin:.2f}，前幾名很接近，記住判斷理由比記答案重要。"
                if margin < 0.5 else f"次佳是 {ranking[1]['tile']}，差距 {margin:.2f}，這題的首選明顯領先。"
            )
        if confidence is not None and confidence <= 2:
            summary += f"你作答時信心只有 {confidence}/5，但選對了，可以把這次的判斷依據記下來。"
    else:
        summary = (
            f"你打出 {chosen}（Q {payload['chosen_q']:.2f}），推薦打法是 {recommended}（Q {payload['recommended_q']:.2f}），"
            f"差距 {payload['q_gap']:.2f}，判定為{payload['severity']}，類型為{category}：{CATEGORY_MEANING.get(category, '')}"
        )
        if confidence is not None and confidence >= 4 and payload["q_gap"] >= 0.5 and category != "評分有分歧":
            summary += f"你作答時信心 {confidence}/5，卻與推薦有明顯差距，這類高信心失誤最值得回頭檢查觀念。"

    # 候選比較：前五名，加上不在前五名內的玩家選擇
    lines = []
    for index, item in enumerate(ranking):
        if index >= 5 and item["tile"] != chosen:
            continue
        marks = [mark for mark, tile in (("推薦", recommended), ("你的選擇", chosen)) if item["tile"] == tile]
        gap = ranking[0]["q"] - item["q"]
        lines.append(f"- 第 {index + 1} 名 {item['tile']}：Q {item['q']:.2f}" + (f"（比首選低 {gap:.2f}）" if index else "")
                     + (f"　← {'、'.join(marks)}" if marks else ""))
    candidates = "\n".join(lines) or "沒有可比較的候選。"
    if rank:
        candidates += f"\n你的選擇在 {len(ranking)} 個候選中排第 {rank}。差距小於 0.5 視為可接受；Q 值是評分的偏好，不是唯一正解。"

    # 牌效分析
    efficiency = f"目前 {payload['shanten']} 向聽" if payload["shanten"] > 0 else "目前已聽牌"
    if payload.get("hand"):
        efficiency += f"，手牌：{' '.join(payload['hand'])}"
    if payload.get("own_open_melds"):
        efficiency += "，副露：" + " ".join("[" + " ".join(meld) + "]" for meld in payload["own_open_melds"])
    efficiency += "。"
    if dora_tiles:
        efficiency += f"寶牌是 {'、'.join(dora_tiles)}。"
        if chosen.replace("赤", "") in dora_tiles or chosen.startswith("赤"):
            efficiency += f"你打出的 {chosen} 本身是寶牌，會直接降低打點。"
    if acceptance:
        mine, best = acceptance["chosen"], acceptance["recommended"]
        efficiency += f"\n- 你的選擇：{acceptance_text(mine)}"
        if chosen != recommended:
            efficiency += f"\n- 推薦打法：{acceptance_text(best)}"
        widest = acceptance["widest"]
        if widest["tile"] not in (chosen, recommended):
            efficiency += f"\n- 只看進張最廣：{acceptance_text(widest)}"
        if chosen != recommended:
            if best["shanten_after"] < mine["shanten_after"]:
                efficiency += f"\n推薦打法維持較少的向聽數，你的打法退了 {mine['shanten_after'] - best['shanten_after']} 向聽。"
            elif best["count"] > mine["count"]:
                efficiency += f"\n推薦打法多 {best['count'] - mine['count']} 枚有效進張。"
            elif best["count"] < mine["count"]:
                efficiency += "\n推薦打法的進張反而較少，代表評分更重視打點、安全度或之後的形狀，而不只是進張數。"
            else:
                efficiency += "\n兩者進張相同，差距來自進張以外的因素（打點、形狀好壞或安全度）。"
        efficiency += "\n（枚數已扣除場上看得到的牌，但不知道他家手牌，是可能摸到的上限。）"
        if category == "防守失誤" and chosen != recommended and best["count"] > mine["count"]:
            # 固定說法「手牌價值相近」與進張數字矛盾時，改說明兩者如何同時成立
            efficiency_note = "推薦打法的進張也比較多；不過以打牌後的整體期望來看兩者相近，真正拉開差距的是安全度。"
    efficiency += f"\n{efficiency_note}"

    # 攻守與場況
    defense = (
        f"本題是 {payload['round']}第 {payload['turn_number']} 巡（{payload['stage']}），牌山剩 {payload.get('tiles_remaining', '—')} 張，"
        f"寶牌指示牌為 {dora}。"
    )
    players = payload.get("players") or []
    if players:
        own = players[0]
        order = sorted(range(len(players)), key=lambda index: -players[index]["score"])
        place = order.index(0) + 1
        defense += f"你是{own['seat']}家{'（莊家）' if own['seat'] == '東' else ''}，{own['score']:,} 點，目前第 {place} 名"
        if place > 1:
            defense += f"，落後上一名 {players[order[place - 2]]['score'] - own['score']:,} 點"
        if place < len(players):
            defense += f"，領先下一名 {own['score'] - players[order[place]]['score']:,} 點"
        defense += "。"
        threats = [
            f"{player['seat']}家" + ("已立直" if player["riichi"] else "")
            + (f"副露 {len(player['open_melds'])} 組" if player["open_melds"] else "")
            for player in players[1:] if player["riichi"] or player["open_melds"]
        ]
        if threats:
            defense += "他家動向：" + "、".join(threats) + "。"
    defense += f"他家有 {riichi} 人立直。" if riichi else "目前沒有他家立直。"
    if evidence:
        defense += (
            f"\n攻守估計：你這一打的立即放銃率約 {evidence['chosen']['deal_in_rate']:.1%}，"
            f"推薦打法約 {evidence['recommended']['deal_in_rate']:.1%}"
        )
        if chosen != recommended:
            if evidence["supports_choice"]:
                defense += "；另一套攻守評估認為你的打法不比推薦差"
            else:
                defense += f"；差距中牌效面約 {max(0, evidence['attack_loss']):.2f}、防守面約 {max(0, evidence['defense_loss']):.2f}"
                defense += f"，主要損失在{'防守面' if evidence['defense_loss'] > evidence['attack_loss'] else '牌效面'}"
        defense += "。這些是估計值，不代表對手的實際手牌。"
        safer = evidence["recommended"]["deal_in_rate"] - evidence["chosen"]["deal_in_rate"]
        if chosen != recommended and abs(safer) >= 0.01:
            defense += (f"\n你的打法放銃率低 {safer:.1%}，等於用部分進張或打點換取安全；中後盤有人進攻時這種取捨更有價值。"
                        if safer > 0 else
                        f"\n你的打法放銃率高 {-safer:.1%}，在對手可能聽牌時要先確認這張牌值得冒險。")
    else:
        defense += "先從他家牌河找現物與筋，再決定這一巡要攻還是守。"

    # 下一巡思考：附上推薦打法的具體進張
    if acceptance and acceptance["recommended"]["tiles"]:
        best = acceptance["recommended"]
        wanted = "、".join(best["tiles"])
        next_turn += (f"\n推薦打法已聽牌，和牌張是 {wanted}。" if best["shanten_after"] == 0
                      else f"\n照推薦打法，下一巡摸到 {wanted} 就能向聽前進。")
    return (
        f"### 判斷摘要\n{summary}\n\n"
        f"### 候選比較\n{candidates}\n\n"
        f"### 牌效分析\n{efficiency}\n\n"
        f"### 攻守與場況\n{defense}\n\n"
        f"### 下一巡思考\n{next_turn}\n\n"
        f"### 反思題\n{reflection}"
    )


def generate_analysis(payload):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return offline_analysis(payload)

    prompt = (
        "以下是立直麻將玩家剛完成的一次打牌決策。請用繁體中文，以資深但友善的麻將教練口吻分析。\n"
        "這是何切練習題，不是整場對戰複盤；必須明確標示題目所處的序盤／中盤／後盤與巡目。中後盤要特別結合已出現的牌河、副露、立直及剩餘牌數，不可只講起手牌效。\n"
        "請產生六個段落，內容要具體、有依據，不要空泛的套話：\n"
        "1. summary 判斷摘要（100 至 160 字）：玩家打了什麼、推薦打法是什麼、Q 差距、嚴重度與錯誤類型代表的意思，一句話點出這題的關鍵。\n"
        "2. candidates 候選比較（120 至 200 字）：依 legal_discards_by_q 比較前三名與玩家的選擇，說明各自保留了什麼、放棄了什麼，以及彼此差距是否明顯。\n"
        "3. efficiency 牌效分析（150 至 250 字）：結合手牌結構（搭子、對子、孤張）、向聽數與寶牌；有 tile_acceptance 時必須引用其中的向聽數、有效進張種類與枚數來比較玩家選擇與推薦打法。\n"
        "4. defense 攻守與場況（150 至 250 字）：點數與名次、莊閒、各家立直與副露、剩餘牌數；有 risk_evaluation 時引用放銃率與牌效面／防守面損失，判斷這巡該攻還是該守。\n"
        "5. next_turn 下一巡思考（100 至 160 字）：給出具體的下一巡行動，例如摸到哪些牌該如何處理、何時轉為防守。\n"
        "6. reflection 反思題：一道不直接給答案、可用於下一巡自我檢查的問題。\n"
        "段落內可用「- 」開頭的條列，每條一行。\n"
        "必須結合手牌、向聽數、牌河、副露、立直狀態、寶牌指示牌、模型 Q 值差距與錯誤分類。\n"
        "不要假設看不到的對手手牌。進張種類與枚數只能引用 tile_acceptance 的數字（其枚數已扣除場上可見的牌，是上限）；沒有提供時不要自行估算枚數，也不要捏造和率或打點。Q 值只代表模型偏好，不是絕對答案。\n"
        "players[0] 才是玩家本人；場風不等於玩家自風。白、發、中是三元役牌，但孤張三元牌本身不是役滿。\n"
        "severity 與 category 是系統已算好的分類，請照實解釋；若資料不足以知道 Q 值差異的確切原因，必須明說是合理推測。\n"
        "risk_evaluation（若有）是另一套獨立的攻守估計：deal_in_rate 是這一打立即放銃的估計機率，value_after 是打牌後手牌的期望價值，"
        "expected 綜合兩者；attack_loss 與 defense_loss 是玩家打牌相對推薦打牌，在牌效面與防守面各損失多少。"
        "可用這些數字說明差距主要來自牌效還是放銃風險，但要說明是估計值。"
        "若 category 為「評分有分歧」，代表兩套評估看法不同：請說明兩種打法各自的道理，不要判定玩家打錯。\n"
        "請以 training_focus 指定的能力為本題教學主軸，並參考 session_learning_profile 中累積的弱點。\n"
        "請參考 learner_reflection 裡的作答信心；高信心卻犯錯時，要明確指出可能的觀念誤區。\n"
        "若玩家選擇合理，也要說明它的優點與模型首選略勝之處。\n"
        "不要在內容中提到任何 AI、模型或工具的名稱（例如產生這段文字的服務）；需要指稱評分時，說「評分」或「推薦打法」即可。\n"
        "只輸出完成的教學內容，不要輸出思考過程或規劃筆記。\n\n"
        "牌局資料：\n" + json.dumps(payload, ensure_ascii=False, indent=2)
    )

    try:
        client = genai.Client(api_key=key)
        response = client.models.generate_content(
            model=DEFAULT_GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.35,
                max_output_tokens=8192,
                thinking_config=types.ThinkingConfig(
                    thinking_level="low",
                    include_thoughts=False,
                ),
                response_mime_type="application/json",
                response_json_schema={
                    "type": "object",
                    "properties": {
                        "summary": {"type": "string"},
                        "candidates": {"type": "string"},
                        "efficiency": {"type": "string"},
                        "defense": {"type": "string"},
                        "next_turn": {"type": "string"},
                        "reflection": {"type": "string"},
                    },
                    "required": [
                        "summary",
                        "candidates",
                        "efficiency",
                        "defense",
                        "next_turn",
                        "reflection",
                    ],
                    "additionalProperties": False,
                },
                system_instruction=(
                    "你是專精日式立直麻將、牌效與攻守判斷的教學教練。"
                    "你的任務是根據可見資料解釋決策，不是重複數據，也不能聲稱知道暗牌或模型未提供的因果。"
                ),
            ),
        )
        if response.text:
            data = json.loads(response.text)
            return (
                f"### 判斷摘要\n{data['summary'].strip()}\n\n"
                f"### 候選比較\n{data['candidates'].strip()}\n\n"
                f"### 牌效分析\n{data['efficiency'].strip()}\n\n"
                f"### 攻守與場況\n{data['defense'].strip()}\n\n"
                f"### 下一巡思考\n{data['next_turn'].strip()}\n\n"
                f"### 反思題\n{data['reflection'].strip()}"
            )
        finish_reason = "未知"
        if response.candidates:
            finish_reason = str(response.candidates[0].finish_reason)
        print(f"[analysis] 沒有回傳完整文字：{finish_reason}；改用內建摘要", flush=True)
    except Exception as error:
        # 錯誤訊息可能含服務與模型名稱，只寫進伺服器日誌；學習者照樣拿到內建摘要
        print(f"[analysis] {type(error).__name__}: {str(error).replace(key, '***')[:500]}；改用內建摘要", flush=True)
    return offline_analysis(payload)


def offline_match_analysis(history, result):
    """未設定文字教練或服務失敗時的整場摘要。"""
    ranked = sorted(enumerate(history, 1), key=lambda entry: entry[1]["q_gap"], reverse=True)
    highlights = "\n".join(
        f"第 {turn} 次 Q 決策：打 {item['chosen_tile']}，"
        f"模型首選 {item['recommended_tile']}，差距 {item['q_gap']:.2f}（{item['category']}）。"
        for turn, item in ranked[:3]
    ) or "本局沒有可評分的打牌決策。"
    winners = "、".join(result["winners"]) or "無人"
    return (
        f"### 本局結果\n{winners}{result['outcome']}。"
        f"本局共 {result['decisions']} 次操作，其中 {len(history)} 次打牌可比較 Q 值。\n\n"
        f"### 值得回看\n{highlights}\n\n"
        "### 練習重點\n先回看最大 Q 差距的選擇，再對照當時牌河與手牌。"
        "吃碰槓、立直與和牌等無法評分的操作只按合法性及終局結果記錄，"
        "不杜撰 Q 值。這是評分資料摘要；啟用文字教練後可取得整場複盤。"
    )


def generate_match_analysis(history, result):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return offline_match_analysis(history, result)

    decisions = []
    for turn, item in enumerate(history, 1):
        decisions.append(
            {
                "turn": turn,
                "round": item["round"],
                "tiles_remaining": item["tiles_remaining"],
                "hand": item["hand"],
                "shanten": item["shanten"],
                "dora_indicators": item["dora_indicators"],
                "players": item["players"],
                "chosen_tile": item["chosen_tile"],
                "chosen_q": item["chosen_q"],
                "recommended_tile": item["recommended_tile"],
                "recommended_q": item["recommended_q"],
                "q_gap": item["q_gap"],
                "severity": item["severity"],
                "category": item["category"],
                "learner_reflection": item["learner_reflection"],
            }
        )

    prompt = (
        "以下是一位玩家剛完成的立直麻將對局決策紀錄。請用繁體中文，以資深且友善的麻將教練口吻做整場複盤。\n"
        "先看整體決策脈絡，再挑出最值得回看的 2 至 4 巡；不要逐巡流水帳，也不要只重複 Q 值。\n"
        "請綜合向聽數、手牌結構、牌河、副露、立直、寶牌、巡目與 Q 值差距，指出做得好的地方、主要失誤與攻守轉折。\n"
        "Q 值只代表模型偏好，不是絕對答案。不要假設看不到的對手手牌，不要捏造進張枚數、和率、打點、放銃或和牌者。\n"
        "若 result 只顯示流局或點數未變，請照實說明，不要自行補上牌局結果。\n"
        "最後給一個明確、可在下次對局執行的練習重點，以及一個讓玩家自行回答的反思題。\n"
        "不要在內容中提到任何 AI、模型或工具的名稱（例如產生這段文字的服務）；需要指稱評分時，說「評分」或「推薦打法」即可。\n"
        "只輸出完成的教學內容，不要輸出思考過程或規劃筆記。\n\n"
        "終局資料：\n"
        + json.dumps(result, ensure_ascii=False, indent=2)
        + "\n\n決策紀錄：\n"
        + json.dumps(decisions, ensure_ascii=False, indent=2)
    )

    try:
        client = genai.Client(api_key=key)
        response = client.models.generate_content(
            model=DEFAULT_GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.3,
                max_output_tokens=4096,
                thinking_config=types.ThinkingConfig(
                    thinking_level="low",
                    include_thoughts=False,
                ),
                response_mime_type="application/json",
                response_json_schema={
                    "type": "object",
                    "properties": {
                        "overview": {"type": "string"},
                        "strengths": {"type": "string"},
                        "key_turns": {"type": "string"},
                        "defense": {"type": "string"},
                        "training_plan": {"type": "string"},
                        "reflection": {"type": "string"},
                    },
                    "required": [
                        "overview",
                        "strengths",
                        "key_turns",
                        "defense",
                        "training_plan",
                        "reflection",
                    ],
                    "additionalProperties": False,
                },
                system_instruction=(
                    "你是專精日式立直麻將、牌效與攻守判斷的教學教練。"
                    "你只能根據提供的可見資訊複盤整場對局，不能聲稱知道暗牌或資料未提供的結果。"
                ),
            ),
        )
        if response.text:
            data = json.loads(response.text)
            return (
                f"### 整場總評\n{data['overview'].strip()}\n\n"
                f"### 做得好的地方\n{data['strengths'].strip()}\n\n"
                f"### 關鍵巡目\n{data['key_turns'].strip()}\n\n"
                f"### 攻守判斷\n{data['defense'].strip()}\n\n"
                f"### 下次練習重點\n{data['training_plan'].strip()}\n\n"
                f"### 反思題\n{data['reflection'].strip()}"
            )
        finish_reason = "未知"
        if response.candidates:
            finish_reason = str(response.candidates[0].finish_reason)
        print(f"[match-analysis] 沒有回傳完整複盤：{finish_reason}；改用內建摘要", flush=True)
    except Exception as error:
        print(f"[match-analysis] {type(error).__name__}: {str(error).replace(key, '***')[:500]}；改用內建摘要", flush=True)
    return offline_match_analysis(history, result)


def analyze_position_api(payload):
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload 必須是 JSON object"}
    analysis = generate_analysis(payload)
    return {
        "ok": True,
        "model": DEFAULT_GEMINI_MODEL,
        "analysis": analysis,
    }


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


def new_profile():
    return {
        "attempts": 0,
        "matches": 0,
        "q_gap_sum": 0.0,
        "streak": 0,
        "best_streak": 0,
        "hints": 0,
        "high_confidence_mistakes": 0,
        "mistakes": {"牌效問題": 0, "防守失誤": 0, "副露判斷": 0, "選擇差異很小": 0},
        "stage_stats": {stage: {"attempts": 0, "mistakes": 0, "q_gap_sum": 0.0} for stage in ("序盤", "中盤", "後盤")},
        "recent_decisions": [],
        "threat_decisions": 0,
        "risk_proxy_discards": 0,
        "call_count": 0,
        "riichi_count": 0,
        "call_opportunities": 0,
        "calls_taken": 0,
    }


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


def update_profile(profile, payload):
    difference = float(payload["q_gap"])
    profile["attempts"] += 1
    profile["q_gap_sum"] += difference
    stage = payload.get("stage", "序盤")
    stage_stats = profile["stage_stats"].setdefault(stage, {"attempts": 0, "mistakes": 0, "q_gap_sum": 0.0})
    stage_stats["attempts"] += 1
    stage_stats["q_gap_sum"] += difference
    disputed = payload["category"] == "評分有分歧"  # 兩套評估看法不同，不算失誤
    if difference >= 0.5 and not disputed:
        stage_stats["mistakes"] += 1
    context = payload.get("decision_context", {})
    if context.get("riichi_opponents"):
        profile["threat_decisions"] += 1
        profile["risk_proxy_discards"] += int(bool(context.get("risk_proxy")))
    profile["recent_decisions"].insert(0, {
        "stage": stage,
        "category": payload["category"],
        "q_gap": difference,
        "chosen_tile": payload["chosen_tile"],
        "recommended_tile": payload["recommended_tile"],
    })
    del profile["recent_decisions"][30:]
    if payload["chosen_tile"] == payload["recommended_tile"]:
        profile["matches"] += 1
        profile["streak"] += 1
        profile["best_streak"] = max(profile["best_streak"], profile["streak"])
        return

    profile["streak"] = 0
    category = payload["category"]
    profile["mistakes"][category] = profile["mistakes"].get(category, 0) + 1
    reflection = payload["learner_reflection"]
    if reflection["confidence_from_1_to_5"] >= 4 and difference >= 0.5 and not disputed:
        profile["high_confidence_mistakes"] += 1


def weakest_focus(profile):
    recent = profile["recent_decisions"][:20]
    efficiency = sum(1 + min(item["q_gap"], 3) for item in recent if item["category"] == "牌效問題")
    defense = sum(1 + min(item["q_gap"], 3) for item in recent if item["category"] == "防守失誤")
    if efficiency == 0 and defense == 0:
        return "綜合判斷"
    if defense > efficiency:
        return "防守強化"
    return "牌效強化"


def weakest_stage(profile):
    eligible = [
        (stage, values["q_gap_sum"] / values["attempts"])
        for stage, values in profile["stage_stats"].items()
        if values["attempts"] >= 2
    ]
    return max(eligible, key=lambda item: item[1])[0] if eligible else None


def load_learning_profile(learner_id):
    profile = new_profile()
    for event in reversed(load_events(learner_id)):
        if event["kind"] == "decision":
            update_profile(profile, event["payload"])
        elif event["kind"] == "operation":
            action = event["payload"].get("code")
            profile["call_count"] += int(action is not None and 37 <= action <= 47)
            profile["riichi_count"] += int(action == 48)
            profile["call_opportunities"] += int(bool(event["payload"].get("call_opportunity")))
            profile["calls_taken"] += int(bool(event["payload"].get("called")))
    return profile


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
    chosen["training_reason"] = (
        f"依近期決策優先練習{focus}，並關注{stage}判斷。"
        if profile["attempts"] else f"先從{stage}局況建立基準，再依作答調整弱點題。"
    )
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


def learning_dashboard(profile):
    attempts = profile["attempts"]
    if attempts == 0:
        return (
            "### 本次學習進度\n"
            "尚未作答。系統會在這裡追蹤命中率、Q 值損失與需要加強的觀念。"
        )
    accuracy = profile["matches"] / attempts * 100
    average_gap = profile["q_gap_sum"] / attempts
    weakness_counts = {
        "牌效問題": profile["mistakes"]["牌效問題"],
        "防守失誤": profile["mistakes"]["防守失誤"],
    }
    weakness = max(weakness_counts, key=weakness_counts.get)
    weakness_count = weakness_counts[weakness]
    weakness_text = weakness if weakness_count else "暫無明顯弱點"
    return (
        "### 本次學習進度\n"
        f"**作答：** {attempts}　｜　**模型一致率：** {accuracy:.0f}%　｜　"
        f"**平均 Q 差距：** {average_gap:.2f}\n\n"
        f"**目前連勝：** {profile['streak']}　｜　**最佳連勝：** {profile['best_streak']}　｜　"
        f"**使用提示：** {profile['hints']}\n\n"
        f"**優先加強：** {weakness_text}　｜　"
        f"**高信心錯誤：** {profile['high_confidence_mistakes']}"
    )


def mode_description(mode):
    if mode == BATTLE_MODE:
        return "🤖 機器人對戰：過程不顯示 Q 值、提示或分析；牌局結束後一次複盤全部決策。"
    return "🧠 練習模式：作答前隱藏 Q 值與模型首選，出手後才完整揭曉。"


def hint_for_state(state):
    if state and state.get("mode") == BATTLE_MODE:
        return (
            state,
            "對戰中不提供提示，以免影響你的實戰判斷；所有決策會在終局一起複盤。",
            gr.update(),
        )
    if not state or state.get("selected") is not None:
        return state, "選牌完成後請直接閱讀分析；下一輪可以再使用提示。", gr.update()
    table = state["env"].env.t
    player = table.players[0]
    riichi_players = [
        WIND_NAMES[int(other.wind)]
        for other in table.players[1:]
        if other.riichi or other.double_riichi
    ]
    counts = [0] * 34
    for tile in player.hand:
        counts[tile_id(tile)] += 1
    lone_honors = [TILE_NAMES[index] for index in range(27, 34) if counts[index] == 1]

    if riichi_players:
        hint = (
            f"💡 **提示：** {', '.join(riichi_players)}家已立直。先從其牌河找現物，"
            "再比較筋、壁與字牌可見牌數；不要只看自己手牌的進張。"
        )
    elif lone_honors:
        hint = (
            "💡 **提示：** 先盤點孤張字牌與數牌搭子。想一想哪些字牌有役牌價值、"
            "哪些只是客風，以及留下每張牌能形成多少種後續形狀。"
        )
    else:
        hint = (
            "💡 **提示：** 先確認打牌後向聽數不會倒退，再比較兩面、嵌張、邊張與對子的品質；"
            "最後才用寶牌與場況打破接近的選項。"
        )

    if not state["hint_used"]:
        state["hint_used"] = True
        state["profile"]["hints"] += 1
    return state, hint, learning_dashboard(state["profile"])


def state_updates(
    state,
    feedback=None,
    explanation=None,
):
    if state["mode"] == BATTLE_MODE:
        if feedback is None:
            feedback = "### 請選一張要打出的牌"
        if explanation is None:
            explanation = "對戰期間不進行分析；牌局結束後統一複盤。"
    else:
        if feedback is None:
            feedback = "### 請選一張要打出的牌"
        if explanation is None:
            explanation = "選牌後會結合牌局、你的理由與 Q 值產生分析。"

    table = state["env"].env.t
    players = table.players
    hand = sorted(players[0].hand, key=lambda item: (tile_id(item), item.red_dora))
    hand_name = "　".join(tile_text(tile) for tile in hand)

    round_name = f"{WIND_NAMES[int(table.game_wind)]}{table.oya + 1}局"
    points = "｜".join(
        f"{WIND_NAMES[int(player.wind)]}家 {player.score:,}" for player in players
    )
    indicators = " ".join(tile_text(tile) for tile in table.dora_indicator[: table.n_active_dora])
    situation = (
        f"### {round_name}　{table.honba} 本場　供託 {table.riichibo}\n"
        f"**點棒：** {points}\n\n"
        f"**寶牌指示牌：** {indicators}　｜　**剩餘牌：** {table.get_remain_tile()}"
    )
    own_hand = (
        "### 你的手牌\n"
        f"# {hand_name}\n"
        f"副露：{fuuro_text(players[0])}"
    )
    opponents = [
        opponent_text(players[index], WIND_NAMES[int(players[index].wind)])
        for index in range(1, 4)
    ]
    rivers = "### 牌河\n\n" + "\n\n".join(
        river_text(player, WIND_NAMES[int(player.wind)]) for player in players
    )

    button_updates = []
    for index in range(MAX_BUTTONS):
        if index < len(state["valid"]):
            action = state["valid"][index]
            reveal = state["mode"] == PRACTICE_MODE and state["selected"] is not None
            is_best = action == state["best"] and reveal
            label = ACTION_NAMES[action]
            if reveal:
                label += f"\nQ = {state['q'][action]:.2f}"
            button_updates.append(
                gr.update(
                    value=label,
                    visible=True,
                    interactive=state["selected"] is None,
                    variant="primary" if is_best else "secondary",
                )
            )
        else:
            button_updates.append(gr.update(visible=False, interactive=False))

    if state.get("match_over"):
        next_update = gr.update(value="開始新對局", interactive=True, variant="primary")
    elif state["mode"] == BATTLE_MODE:
        next_update = gr.update(
            value="下一巡",
            interactive=state["selected"] is not None,
            variant="primary" if state["selected"] is not None else "secondary",
        )
    else:
        next_update = gr.update(
            value="下一題（依弱點自動抽題）",
            interactive=state["selected"] is not None,
            variant="primary" if state["selected"] is not None else "secondary",
        )

    if state["mode"] == BATTLE_MODE:
        if state.get("match_over"):
            focus_text = "### 對戰完成：整場複盤"
        else:
            focus_text = "### 機器人對戰進行中"
    else:
        focus_text = f"### 本題訓練焦點：{state['focus']}"

    show_tutor = state["mode"] == PRACTICE_MODE or state.get("match_over", False)
    practice_tools = state["mode"] == PRACTICE_MODE

    return [
        state,
        situation,
        own_hand,
        opponents[0],
        opponents[1],
        opponents[2],
        rivers,
        feedback,
        gr.update(value=explanation, visible=show_tutor),
        gr.update(value=focus_text, visible=show_tutor),
        gr.update(value=learning_dashboard(state["profile"]), visible=show_tutor),
        gr.update(value=3, visible=practice_tools, interactive=practice_tools),
        gr.update(visible=practice_tools),
        gr.update(value="", visible=practice_tools),
        mode_description(state["mode"]),
        next_update,
        *button_updates,
    ]


def start_game(mode):
    chosen_mode = mode or PRACTICE_MODE
    focus = "完整對局" if chosen_mode == BATTLE_MODE else "綜合判斷"
    return state_updates(make_state(mode=chosen_mode, focus=focus))


def change_mode(mode, state):
    profile = state["profile"] if state else None
    focus = "完整對局" if mode == BATTLE_MODE else "綜合判斷"
    return state_updates(make_state(profile=profile, mode=mode, focus=focus))


def choose_tile(button_index, state, confidence):
    if not state or state.get("selected") is not None:
        return [state, gr.update(), gr.update(), gr.update(), gr.update(), gr.update()] + [gr.update()] * MAX_BUTTONS

    action = state["valid"][button_index]
    state["selected"] = action
    best = state["best"]
    chosen_q = float(state["q"][action])
    best_q = float(state["q"][best])
    difference = abs(best_q - chosen_q)
    profile = state["profile"]

    payload = analysis_payload(state, action, confidence)
    if state["mode"] == BATTLE_MODE:
        state["match_history"].append(payload)
        feedback = f"### 已打出 {ACTION_NAMES[action]}\n\n請繼續。"
        explanation = ""
    else:
        update_profile(profile, payload)

        if action == best:
            feedback = f"### 🟢 這手打得好！Q值 = {chosen_q:.2f}"
        else:
            level = "合理選擇" if difference < 0.5 else "小失誤" if difference <= 2 else "大失誤"
            color = "🔴" if difference > 2 else "🟡"
            kind = mistake_kind(state, action) if difference >= 0.5 else "選擇差異很小"
            feedback = (
                f"### {color} 你打了 {ACTION_NAMES[action]}（Q={chosen_q:.2f}），"
                f"但模型更推薦打 {ACTION_NAMES[best]}（Q={best_q:.2f}），"
                f"差距 = {difference:.2f}\n\n**{level}｜{kind}**"
            )
        explanation = generate_analysis(payload)

    reveal = state["mode"] == PRACTICE_MODE
    button_updates = []
    for index in range(MAX_BUTTONS):
        if index < len(state["valid"]):
            button_action = state["valid"][index]
            label = ACTION_NAMES[button_action]
            if reveal:
                label += f"\nQ = {state['q'][button_action]:.2f}"
            button_updates.append(
                gr.update(
                    value=label,
                    interactive=False,
                    variant="primary"
                    if reveal and button_action == best
                    else "secondary",
                )
            )
        else:
            button_updates.append(gr.update(visible=False, interactive=False))
    next_label = "下一巡" if state["mode"] == BATTLE_MODE else "下一題（依弱點自動抽題）"
    return [
        state,
        feedback,
        explanation,
        learning_dashboard(profile),
        "",
        gr.update(value=next_label, interactive=True, variant="primary"),
        *button_updates,
    ]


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


def finish_battle(state, reward):
    result = battle_result(state, reward)
    for payload in state["match_history"]:
        update_profile(state["profile"], payload)
    state["match_over"] = True
    state["valid"] = []

    own_wind = WIND_NAMES[int(state["env"].env.t.players[0].wind)]
    score_change = result["score_changes"][f"{own_wind}家"]
    change_text = f"{score_change:+,}" if score_change else "±0"
    feedback = (
        f"### 🏁 對局結束\n\n"
        f"你的點數變化：**{change_text}**　｜　本局共 **{result['decisions']}** 巡決策。"
    )
    explanation = generate_match_analysis(state["match_history"], result)
    return state_updates(state, feedback, explanation)


def next_turn(state):
    if not state:
        return start_game(PRACTICE_MODE)
    if state.get("match_over"):
        return state_updates(
            make_state(
                profile=state["profile"],
                mode=BATTLE_MODE,
                focus="完整對局",
            )
        )
    if not state or state.get("selected") is None:
        return state_updates(state)
    if state["mode"] == PRACTICE_MODE:
        return state_updates(targeted_question(state["profile"], PRACTICE_MODE))

    try:
        observation, reward, terminated, truncated, info = state["env"].step(
            state["selected"]
        )
    except Exception as error:
        if state["env"].env.is_over():
            return finish_battle(state, 0)
        message = str(error)[:300]
        return state_updates(
            state,
            "### 無法推進對局",
            f"引擎回報：`{type(error).__name__}`：{message}",
        )

    if terminated or state["env"].env.is_over():
        return finish_battle(state, reward)

    new_state = make_state(
        env=state["env"],
        profile=state["profile"],
        mode=BATTLE_MODE,
        focus="完整對局",
        match_history=state["match_history"],
        match_start_scores=state["match_start_scores"],
    )
    return state_updates(new_state)


STATIC_DIR = Path(__file__).resolve().parent / "static"   # 前端：index.html、style.css、app.js
FRONTEND_PATH = STATIC_DIR / "index.html"
GAME_SESSIONS = {}
AUTH_FAILURES = {}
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


# pymahjong 座位依打牌順序 0→1→2→3；下家（1）在自家右手邊，上家（3）在左手邊
UI_SEATS = ["south", "east", "north", "west"]


def event_count(env):
    try:
        return len(mjai_log.env_events(env))
    except mjai_log.ReplayMismatch:
        return None


def playback_events(env, start):
    """從上一個決策點到現在發生的牌局事件（他家摸牌、打牌、鳴牌、立直、寶牌），讓前端一個一個播放。
    無法重建牌局時回傳空列表，前端直接顯示最終狀態。"""
    if start is None:
        return []
    try:
        events = mjai_log.env_events(env)[start:]
    except mjai_log.ReplayMismatch:
        return []

    def tile(pai):
        if pai in (None, "?"):
            return None
        return {"code": pai[:2] if pai.endswith("r") else pai, "red": pai.endswith("r")}

    result = []
    for event in events:
        item = {"type": event["type"]}
        if event.get("actor") is not None:
            item["seat"] = UI_SEATS[event["actor"]]
        if event.get("target") is not None:
            item["target"] = UI_SEATS[event["target"]]
        if "pai" in event or "dora_marker" in event:
            item["tile"] = tile(event.get("pai", event.get("dora_marker")))
        if "consumed" in event:
            item["consumed"] = [tile(pai) for pai in event["consumed"]]
        if "tsumogiri" in event:
            item["tsumogiri"] = event["tsumogiri"]
        result.append(item)
    return result
HONOR_CODES = ["E", "S", "W", "N", "P", "F", "C"]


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


def operation_details(state, action):
    table = state["env"].env.t
    label = ACTION_NAMES[action]
    description = "依牌局規則執行"
    source = None
    target = None
    needed = []

    if 4 <= table.get_phase() < 16 and (37 <= action <= 44 or action in (46, 49, 53)):
        tile = table.get_selected_action_tile()
        target = tile_text(tile)
        source_index = int(table.turn)
        source_wind = WIND_NAMES[int(table.players[source_index].wind)]
        relation = {1: "下家", 2: "對家", 3: "上家"}.get(source_index, "他家")
        source = f"{relation}（{source_wind}家）"
        if 37 <= action <= 42:
            base = tile_id(tile)
            if action in (37, 40):
                needed_ids = [base + 1, base + 2]
            elif action in (38, 41):
                needed_ids = [base - 1, base + 1]
            else:
                needed_ids = [base - 2, base - 1]
            needed = [TILE_NAMES[index] for index in needed_ids]
            if action >= 40:
                red_id = next(
                    (index for index in needed_ids if any(tile_id(held) == index and held.red_dora for held in table.players[0].hand)),
                    None,
                )
                if red_id is not None:
                    needed = [f"赤{TILE_NAMES[index]}" if index == red_id else TILE_NAMES[index] for index in needed_ids]
            label = f"吃 {target}"
            description = f"{source}打出 {target}，用手中 {'、'.join(needed)} 組順子"
        elif action in (43, 44):
            label = f"碰 {target}"
            needed = [f"赤{TILE_NAMES[tile_id(tile)]}", TILE_NAMES[tile_id(tile)]] if action == 44 else [TILE_NAMES[tile_id(tile)]] * 2
            description = f"{source}打出 {target}，用手中 {'、'.join(needed)} 碰出"
        elif action == 46:
            label = f"明槓 {target}"
            description = f"{source}打出 {target}，用手中三張同牌開槓"
        elif action == 49:
            label = f"榮和 {target}"
            description = f"回應 {source}打出的 {target}"
        else:
            label = f"略過 {target}"
            description = f"不鳴 {source}打出的 {target}"
    elif action in (45, 47):
        player = table.players[0]
        counts = {}
        for tile in player.hand:
            counts[tile_id(tile)] = counts.get(tile_id(tile), 0) + 1
        if action == 45:
            candidates = [index for index, count in counts.items() if count >= 4]
        else:
            open_triplets = {
                tile_id(group.tiles[0]) for group in player.get_fuuros()
                if len(group.tiles) == 3 and len({tile_id(tile) for tile in group.tiles}) == 1
            }
            candidates = [index for index in open_triplets if counts.get(index, 0)]
        if len(candidates) == 1:
            target = TILE_NAMES[candidates[0]]
            label = f"{ACTION_NAMES[action]} {target}"
            description = f"以 {target} 開槓；槓寶牌依引擎時機翻開"
        else:
            description = "有多種可槓牌時，牌種由目前引擎選擇；槓寶牌依引擎時機翻開"
    elif action in (48, 52):
        discard = state["env"].env.may_riichi_tile_id
        if discard is not None and 0 <= discard < 37:
            target = ACTION_NAMES[discard]
            label = f"{ACTION_NAMES[action]}（打 {target}）"
        description = "立直確認階段；此操作沒有 Q 評分"
    elif action == 50 and table.players[0].hand:
        target = tile_text(table.players[0].hand[-1])
        label = f"自摸 {target}"
        description = f"以摸入的 {target} 和牌"

    return {"label": label, "description": description, "source": source, "target": target, "needed": needed}


def frontend_profile(profile):
    attempts = profile["attempts"]
    threats = profile["threat_decisions"]
    risk_rate = profile["risk_proxy_discards"] / threats if threats else 0
    if threats >= 4 and risk_rate >= 0.5:
        style = "迎立直偏積極"
        style_note = "迎立直時打出中張或生張字牌較多；這是粗略代理指標，不等於放銃率。"
    elif threats >= 4 and risk_rate <= 0.2:
        style = "迎立直偏審慎"
        style_note = "迎立直時較少打出中張或生張字牌；仍需結合現物與牌局判斷。"
    elif threats >= 4:
        style = "攻守較均衡"
        style_note = "迎立直選牌分布介於積極與審慎之間；僅供學習回顧。"
    elif profile["call_opportunities"] >= 4:
        call_rate = profile["calls_taken"] / profile["call_opportunities"]
        style = "副露偏積極" if call_rate >= 0.6 else "副露偏審慎" if call_rate <= 0.2 else "副露選擇較均衡"
        style_note = "依有鳴牌選項時的選擇比例推估；不代表鳴牌本身一定正確。"
    else:
        style = "牌風觀察中"
        style_note = "累積迎立直決策或鳴牌機會後，才推估攻守與副露傾向。"
    return {
        "attempts": attempts,
        "accuracy": round(profile["matches"] / attempts * 100, 1) if attempts else None,
        "average_q_gap": round(profile["q_gap_sum"] / attempts, 3) if attempts else None,
        "mistakes": profile["mistakes"],
        "weakest_focus": weakest_focus(profile),
        "weakest_stage": weakest_stage(profile),
        "style": style,
        "style_note": style_note,
        "threat_decisions": threats,
        "risk_proxy_discards": profile["risk_proxy_discards"],
        "call_count": profile["call_count"],
        "riichi_count": profile["riichi_count"],
        "call_opportunities": profile["call_opportunities"],
        "calls_taken": profile["calls_taken"],
        "stage_stats": {
            stage: {
                "attempts": values["attempts"],
                "average_q_gap": round(values["q_gap_sum"] / values["attempts"], 3) if values["attempts"] else None,
                "mistakes": values["mistakes"],
            }
            for stage, values in profile["stage_stats"].items()
        },
        "recent_decisions": profile["recent_decisions"][:5],
    }


def frontend_state(state, session_id):
    table = state["env"].env.t
    scores = hand_scores(table)
    players = {}
    for index, player in enumerate(table.players):
        river = []
        declared = False
        for item in player.get_river().river:
            if not item.remain:
                continue  # 被鳴走的牌移到副露，不再留在牌河
            # 引擎把立直後打出的每一張都標為 riichi；只有第一張（宣告牌，或宣告牌被鳴走後的下一張）橫放
            sideways = bool(item.riichi) and not declared
            declared = declared or bool(item.riichi)
            river.append(
                {
                    "code": tile_code(item.tile),
                    "red": bool(item.tile.red_dora),
                    "riichi": sideways,
                }
            )
        players[UI_SEATS[index]] = {
            "wind": WIND_NAMES[int(player.wind)],
            "dealer": index == int(table.oya),
            "score": scores[index],
            "riichi": bool(player.riichi or player.double_riichi),
            "hand_count": len(player.hand),
            "river": river,
            "open_melds": [
                [
                    {"code": tile_code(tile), "red": bool(tile.red_dora)}
                    for tile in group.tiles
                ]
                for group in player.get_fuuros()
            ],
        }

    hand = []
    valid = set(state["valid"])
    own_tiles = table.players[0].hand
    tiles_to_sort = own_tiles if state.get("after_call") else own_tiles[:-1]
    ordered_tiles = sorted(tiles_to_sort, key=lambda item: (tile_id(item), item.red_dora))
    if own_tiles and not state.get("after_call"):
        ordered_tiles.append(own_tiles[-1])
    for index, tile in enumerate(ordered_tiles):
        action = tile_action(tile)
        hand.append(
            {
                "code": tile_code(tile),
                "red": bool(tile.red_dora),
                "action": action,
                "legal": action in valid,
                "drawn": not state.get("after_call") and index == len(ordered_tiles) - 1,
            }
        )

    operations = []
    for action in state["valid"]:
        if action >= 37:
            details = operation_details(state, action)
            operations.append({
                "action": action,
                **details,
                "rated": action < 47,
                "q": round(float(state["q"][action]), 3) if action < 47 else None,
            })

    return {
        "session_id": session_id,
        "learner_id": state.get("learner_id") if not state.get("account_id") else None,
        "mode": "battle" if state["mode"] == BATTLE_MODE else "practice",
        "round": state.get("round_label") or f"{WIND_NAMES[int(table.game_wind)]} {table.oya + 1} 局",
        "match": state.get("match"),
        "honba": int(table.honba),
        "riichi_sticks": int(table.riichibo),
        "remaining": int(table.get_remain_tile()),
        "dora": [
            {"code": tile_code(tile), "red": bool(tile.red_dora)}
            for tile in table.dora_indicator[: table.n_active_dora]
        ],
        "players": players,
        "hand": hand,
        "operations": operations,
        "riichi_discards": riichi_discards(state),
        "shanten": current_shanten(table.players[0]),
        "selected": state["selected"],
        "match_over": bool(state.get("match_over")),
        "decision_count": len(state["match_history"]),
        "learning": {
            "stage": state["stage"],
            "turn_number": state["turn_number"],
            "focus": state["focus"],
            "training_reason": state.get("training_reason", ""),
            "visible_discards": sum(len(player.get_river().river) for player in table.players),
            "riichi_opponents": sum(bool(player.riichi or player.double_riichi) for player in table.players[1:]),
        },
        "profile": frontend_profile(state["profile"]),
        "battle_result": state.get("battle_result"),
        "review_turns": state["timeline"] if state.get("match_over") else [],
    }


def api_response(state, session_id, feedback="", analysis="", review_title=""):
    return {
        "ok": True,
        "game": frontend_state(state, session_id),
        "feedback": feedback,
        "analysis": analysis,
        "review_title": review_title,
    }


def api_failure(message, status=400):
    return JSONResponse({"ok": False, "error": message}, status_code=status)


def same_origin(request):
    origin = request.headers.get("origin")
    if not origin:
        return True
    return origin == f"{request.url.scheme}://{request.headers.get('host', '')}"


def session_account(request):
    return user_from_session(request.cookies.get(COOKIE_NAME))


def anonymous_learner_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,128}", value) else None


def account_response(account, token, request):
    response = JSONResponse({"ok": True, "account": {"username": account["username"]}})
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_SECONDS,
        path="/",
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )
    return response


def practice_result(payload):
    if payload["chosen_tile"] == payload["recommended_tile"]:
        feedback = f"這手打得好！Q 值 = {payload['chosen_q']:.2f}"
    elif payload["category"] == "評分有分歧":
        feedback = (
            f"你打了 {payload['chosen_tile']}（Q={payload['chosen_q']:.2f}），"
            f"推薦打法是 {payload['recommended_tile']}（Q={payload['recommended_q']:.2f}）。"
            "另一套攻守評估認為你的選擇同樣成立，本題列為評分有分歧，不計入失誤。"
        )
    else:
        feedback = (
            f"你打了 {payload['chosen_tile']}（Q={payload['chosen_q']:.2f}），"
            f"模型更推薦 {payload['recommended_tile']}（Q={payload['recommended_q']:.2f}），"
            f"差距 {payload['q_gap']:.2f}。{payload['severity']}｜{payload['category']}"
        )
    return feedback


async def serve_frontend(request):
    return Response(FRONTEND_PATH.read_text(encoding="utf-8"), media_type="text/html")


async def serve_favicon(request):
    return Response(status_code=204)


async def api_health(request):
    return JSONResponse(
        {
            "ok": True,
            "model": DEFAULT_GEMINI_MODEL,
            "gemini_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        }
    )


async def api_auth_me(request):
    try:
        account = session_account(request)
    except (OSError, sqlite3.Error):
        return api_failure("無法讀取帳號資料庫。", 500)
    return JSONResponse({"ok": True, "account": {"username": account["username"]} if account else None})


async def api_auth_register(request):
    if not same_origin(request):
        return api_failure("請從本站提交帳號資料。", 403)
    try:
        body = await request.json()
    except Exception:
        return api_failure("請提供 JSON 請求。")
    username = normalize_username(body.get("username"))
    password = body.get("password")
    if not username:
        return api_failure("帳號須為 3–32 個英文字母、數字或底線。")
    if not valid_password(password):
        return api_failure("密碼須為 12–128 個字元。")
    try:
        if session_account(request):
            return api_failure("請先登出目前帳號。")
        account = create_user(username, password)
        anonymous_id = anonymous_learner_id(body.get("claim_learner_id"))
        if anonymous_id:
            claim_anonymous_events(account["id"], anonymous_id)
        token = create_session(account["id"])
    except sqlite3.IntegrityError:
        return api_failure("此帳號名稱已被使用。", 409)
    except (OSError, sqlite3.Error):
        return api_failure("無法建立帳號，請檢查資料庫權限。", 500)
    return account_response(account, token, request)


async def api_auth_login(request):
    if not same_origin(request):
        return api_failure("請從本站提交帳號資料。", 403)
    try:
        body = await request.json()
    except Exception:
        return api_failure("請提供 JSON 請求。")
    username = normalize_username(body.get("username"))
    password = body.get("password")
    if not username or not isinstance(password, str) or len(password) > 128:
        return api_failure("帳號或密碼不正確。", 401)
    key = (request.client.host if request.client else "local", username)
    now = time.monotonic()
    attempts = [attempt for attempt in AUTH_FAILURES.get(key, []) if now - attempt < 600]
    if len(attempts) >= 5:
        return api_failure("登入嘗試過多，請稍後再試。", 429)
    try:
        if session_account(request):
            return api_failure("請先登出目前帳號。")
        account = authenticate_user(username, password)
        if not account:
            attempts.append(now)
            AUTH_FAILURES[key] = attempts
            return api_failure("帳號或密碼不正確。", 401)
        AUTH_FAILURES.pop(key, None)
        anonymous_id = anonymous_learner_id(body.get("claim_learner_id"))
        if anonymous_id:
            claim_anonymous_events(account["id"], anonymous_id)
        token = create_session(account["id"])
    except (OSError, sqlite3.Error):
        return api_failure("無法登入，請檢查資料庫權限。", 500)
    return account_response(account, token, request)


async def api_auth_logout(request):
    if not same_origin(request):
        return api_failure("請從本站登出。", 403)
    try:
        revoke_session(request.cookies.get(COOKIE_NAME))
    except (OSError, sqlite3.Error):
        return api_failure("登出失敗，請稍後再試。", 500)
    response = JSONResponse({"ok": True, "account": None})
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


async def api_new_game(request):
    if not same_origin(request):
        return api_failure("請從本站開始牌局。", 403)
    try:
        body = await request.json()
    except Exception:
        body = {}
    mode = BATTLE_MODE if body.get("mode") == "battle" else PRACTICE_MODE
    session_id = secrets.token_urlsafe(18)
    try:
        account = session_account(request)
    except (OSError, sqlite3.Error):
        return api_failure("無法驗證帳號。", 500)
    learner_id = f"user:{account['id']}" if account else anonymous_learner_id(body.get("learner_id"))
    if not learner_id:
        learner_id = secrets.token_urlsafe(24)
    try:
        profile = load_learning_profile(learner_id)
    except (OSError, sqlite3.Error, ValueError):
        return api_failure("無法開啟學習紀錄資料庫，請檢查 data 目錄權限。", 500)
    focus = "完整對局" if mode == BATTLE_MODE else "綜合判斷"
    state = (
        make_state(profile=profile, mode=mode, focus=focus, full_actions=True, match=new_match())
        if mode == BATTLE_MODE
        else targeted_question(profile, mode)
    )
    state["learner_id"] = learner_id
    state["account_id"] = account["id"] if account else None
    GAME_SESSIONS[session_id] = state
    if len(GAME_SESSIONS) > 100:
        oldest = next(iter(GAME_SESSIONS))
        if oldest != session_id:
            GAME_SESSIONS.pop(oldest, None)
    response = api_response(state, session_id)
    if mode == BATTLE_MODE:
        # 開局到自家第一次決策前的事件（跳過 start_game、start_kyoku，從莊家第一次摸牌開始）
        response["events"] = playback_events(state["env"], 2)
    return JSONResponse(response)


async def api_discard(request):
    if not same_origin(request):
        return api_failure("請從本站操作牌局。", 403)
    try:
        body = await request.json()
    except Exception:
        return api_failure("請提供 JSON 請求。")
    session_id = str(body.get("session_id", ""))
    state = GAME_SESSIONS.get(session_id)
    if not state:
        return api_failure("牌局已失效，請重新開始。", 404)
    if state.get("account_id"):
        try:
            account = session_account(request)
        except (OSError, sqlite3.Error):
            return api_failure("無法驗證帳號。", 500)
        if not account or account["id"] != state["account_id"]:
            return api_failure("請登入此牌局所屬帳號。", 403)
    if state.get("match_over"):
        return api_failure("牌局已結束，請開始新對局。")
    if state.get("selected") is not None:
        return api_failure("本巡已經完成出牌。")
    try:
        action = int(body.get("action"))
    except (TypeError, ValueError):
        return api_failure("無效的打牌動作。")
    if action not in state["valid"]:
        return api_failure("目前不能執行這個動作。")
    if 37 <= action <= 42 and int(state["env"].env.t.turn) != 3:
        return api_failure("吃牌只能回應上家打出的牌。")
    riichi = bool(body.get("riichi"))
    if riichi and action not in riichi_discards(state):
        return api_failure("這張牌不能宣告立直。")
    state["riichi_declared"] = riichi

    action_detail = operation_details(state, action) if action >= 37 else None
    action_label = action_detail["label"] if action_detail else ACTION_NAMES[action]
    if riichi:
        action_label = f"立直（打 {ACTION_NAMES[action]}）"
    # 攻守評估會啟動外部程序，放到執行緒以免卡住其他連線
    payload = await asyncio.to_thread(
        analysis_payload, state, action, 3, state["mode"] != BATTLE_MODE
    ) if action < 37 else None
    call_offered = (
        4 <= state["env"].env.t.get_phase() < 16
        and any(37 <= candidate <= 44 or candidate == 46 for candidate in state["valid"])
    )
    call_choice = call_offered and (37 <= action <= 44 or action in (46, 53))
    try:
        if payload:
            save_event(state["learner_id"], "battle" if state["mode"] == BATTLE_MODE else "practice", "decision", payload)
        if riichi:
            save_event(state["learner_id"], "battle", "operation", {
                "code": 48,
                "label": action_label,
                "description": "宣告立直並打出此牌",
                "round": f"{WIND_NAMES[int(state['env'].env.t.game_wind)]}{state['env'].env.t.oya + 1}局",
                "call_opportunity": False,
                "called": False,
            })
        elif not payload and state["mode"] == BATTLE_MODE and (37 <= action <= 50 or call_choice):
            save_event(state["learner_id"], "battle", "operation", {
                "code": action,
                "label": action_label,
                "description": action_detail["description"],
                "round": f"{WIND_NAMES[int(state['env'].env.t.game_wind)]}{state['env'].env.t.oya + 1}局",
                "call_opportunity": bool(call_choice),
                "called": bool(call_choice and action != 53),
            })
    except (OSError, sqlite3.Error):
        return api_failure("學習紀錄儲存失敗，請檢查 data 目錄權限後重試。", 500)
    state["selected"] = action
    if state["mode"] == BATTLE_MODE:
        if payload:
            state["match_history"].append(payload)
        rule_note = {
            47: "合法加槓；無 Q 評分",
            48: "合法立直；無 Q 評分",
            49: "選擇榮和；終局確認結果",
            50: "選擇自摸；終局確認結果",
            51: "九種九牌流局；無 Q 評分",
            52: "選擇不立直；無 Q 評分",
            53: "選擇略過鳴牌；無 Q 評分",
        }
        state["timeline"].append({
            "turn": len(state["timeline"]) + 1,
            "action": action_label,
            "description": action_detail["description"] if action_detail else "自家打牌",
            "chosen_q": payload["chosen_q"] if payload else round(float(state["q"][action]), 3) if action < 47 else None,
            "recommended": payload["recommended_tile"] if payload else None,
            "recommended_q": payload["recommended_q"] if payload else None,
            "q_gap": payload["q_gap"] if payload else None,
            "category": payload["category"] if payload else "鳴牌 Q 僅供參考；略過動作無 Q，不能比較優劣" if action < 47 else rule_note.get(action, "無 Q 評分"),
        })
        if riichi:
            state["special_history"].append({
                "code": 48,
                "call_opportunity": False,
                "called": False,
                "round": f"{WIND_NAMES[int(state['env'].env.t.game_wind)]}{state['env'].env.t.oya + 1}局",
                "action": action_label,
                "description": "宣告立直並打出此牌",
                "q": None,
                "note": "無 Q 評分",
            })
        if action >= 37:
            state["special_history"].append({
                "code": action,
                "call_opportunity": bool(call_choice),
                "called": bool(call_choice and action != 53),
                "round": f"{WIND_NAMES[int(state['env'].env.t.game_wind)]}{state['env'].env.t.oya + 1}局",
                "action": action_label,
                "description": action_detail["description"],
                "q": round(float(state["q"][action]), 3) if action < 47 else None,
                "note": "無 Q 評分" if action >= 47 else "可比較 Q 值",
            })
        wording = f"已打出 {action_label}" if action < 37 else f"已選擇 {action_label}"
        return JSONResponse(api_response(state, session_id, wording))

    if payload is None:
        return api_failure("練習題只接受打牌。")
    update_profile(state["profile"], payload)
    feedback = practice_result(payload)
    analysis = generate_analysis(payload)
    response = api_response(state, session_id, feedback, analysis, "本巡解析")
    response["decision"] = {
        "chosen_tile": payload["chosen_tile"],
        "chosen_q": payload["chosen_q"],
        "recommended_tile": payload["recommended_tile"],
        "recommended_q": payload["recommended_q"],
        "q_gap": payload["q_gap"],
    }
    return JSONResponse(response)


async def api_next_turn(request):
    if not same_origin(request):
        return api_failure("請從本站操作牌局。", 403)
    try:
        body = await request.json()
    except Exception:
        return api_failure("請提供 JSON 請求。")
    session_id = str(body.get("session_id", ""))
    state = GAME_SESSIONS.get(session_id)
    if not state:
        return api_failure("牌局已失效，請重新開始。", 404)
    if state.get("account_id"):
        try:
            account = session_account(request)
        except (OSError, sqlite3.Error):
            return api_failure("無法驗證帳號。", 500)
        if not account or account["id"] != state["account_id"]:
            return api_failure("請登入此牌局所屬帳號。", 403)
    if state.get("match_over"):
        if state.get("final_review_task"):
            state["final_review"] = await state.pop("final_review_task")
        return JSONResponse(
            api_response(
                state,
                session_id,
                "對局結束",
                state.get("final_review", ""),
                "終局統一複盤",
            )
        )
    if state.get("selected") is None:
        return api_failure("請先選擇要打出的牌。")

    if state["mode"] == PRACTICE_MODE:
        new_state = targeted_question(state["profile"], PRACTICE_MODE)
        new_state["learner_id"] = state["learner_id"]
        new_state["account_id"] = state.get("account_id")
        GAME_SESSIONS[session_id] = new_state
        return JSONResponse(api_response(new_state, session_id))

    previous_dora_count = int(state["env"].env.t.n_active_dora)
    previous_events = event_count(state["env"])
    try:
        observation, reward, terminated, truncated, info = state["env"].step(
            state["selected"]
        )
        if state["env"].env.riichi_stage2:
            # 打出的是可立直的牌：依玩家是否宣告完成第二步，一般打牌視為不立直
            observation, reward, terminated, truncated, info = state["env"].step(
                48 if state.get("riichi_declared") else 52
            )
    except Exception as error:
        if not state["env"].env.is_over():
            return api_failure(f"引擎無法推進對局：{type(error).__name__}", 500)
        reward = 0
        terminated = True

    table = state["env"].env.t
    revealed_dora = [
        {"code": tile_code(tile), "red": bool(tile.red_dora)}
        for tile in table.dora_indicator[previous_dora_count: table.n_active_dora]
    ]

    if terminated or state["env"].env.is_over():
        result = battle_result(state, reward)
        if state.get("match"):
            advance_match(state["match"], table)
            match = state["match"]
            result["match"] = {
                "finished": match["finished"],
                "next_round": None if match["finished"] else round_label(match),
                "standings": [
                    # 座位風每局都會變，順位改用相對位置稱呼（下家在右、對家在上、上家在左）
                    {"rank": rank + 1, "seat": ["你", "下家", "對家", "上家"][seat], "you": seat == 0, "score": match["scores"][seat]}
                    for rank, seat in enumerate(match_standings(match))
                ],
            }
        for payload in state["match_history"]:
            update_profile(state["profile"], payload)
        for operation in state["special_history"]:
            code = operation.get("code")
            state["profile"]["call_count"] += int(code is not None and 37 <= code <= 47)
            state["profile"]["riichi_count"] += int(code == 48)
            state["profile"]["call_opportunities"] += int(bool(operation.get("call_opportunity")))
            state["profile"]["calls_taken"] += int(bool(operation.get("called")))
        state["match_over"] = True
        state["valid"] = []
        state["battle_result"] = result
        # 複盤文字要等外部服務，先把最後幾手播完；前端播完後再以同一個端點取回複盤
        state["final_review_task"] = asyncio.create_task(
            asyncio.to_thread(generate_match_analysis, state["match_history"], result)
        )
        own_change = list(result["score_changes"].values())[0]
        change_text = f"{own_change:+,}" if own_change else "±0"
        winners = "、".join(result["winners"])
        outcome = f"{winners}{result['outcome']}" if winners else result["outcome"]
        feedback = f"本局{outcome}｜你的點數變化 {change_text}"
        response = api_response(state, session_id, feedback, "", "終局統一複盤")
        response["revealed_dora"] = revealed_dora
        response["events"] = playback_events(state["env"], previous_events)
        response["review_pending"] = True
        return JSONResponse(response)

    new_state = make_state(
        env=state["env"],
        profile=state["profile"],
        mode=BATTLE_MODE,
        focus="完整對局",
        match_history=state["match_history"],
        match_start_scores=state["match_start_scores"],
        special_history=state["special_history"],
        timeline=state["timeline"],
        full_actions=True,
        after_call=(
            37 <= state["selected"] <= 44
            and any(int(action) < 37 for action in state["env"].get_valid_actions())
        ),
        match=state.get("match"),
    )
    new_state["learner_id"] = state["learner_id"]
    new_state["account_id"] = state.get("account_id")
    GAME_SESSIONS[session_id] = new_state
    response = api_response(new_state, session_id)
    response["revealed_dora"] = revealed_dora
    response["events"] = playback_events(state["env"], previous_events)
    return JSONResponse(response)


async def api_next_hand(request):
    """東風戰的下一局：沿用同一個牌局識別碼，點數、莊家、本場與供託依上一局結算延續。"""
    if not same_origin(request):
        return api_failure("請從本站操作牌局。", 403)
    try:
        body = await request.json()
    except Exception:
        return api_failure("請提供 JSON 請求。")
    session_id = str(body.get("session_id", ""))
    state = GAME_SESSIONS.get(session_id)
    if not state:
        return api_failure("牌局已失效，請重新開始。", 404)
    if state.get("account_id"):
        try:
            account = session_account(request)
        except (OSError, sqlite3.Error):
            return api_failure("無法驗證帳號。", 500)
        if not account or account["id"] != state["account_id"]:
            return api_failure("請登入此牌局所屬帳號。", 403)
    match = state.get("match")
    if not state.get("match_over") or not match or match["finished"]:
        return api_failure("目前沒有可以接續的下一局。")
    new_state = await asyncio.to_thread(
        make_state, profile=state["profile"], mode=BATTLE_MODE, focus="完整對局", full_actions=True, match=match
    )
    new_state["learner_id"] = state["learner_id"]
    new_state["account_id"] = state.get("account_id")
    GAME_SESSIONS[session_id] = new_state
    response = api_response(new_state, session_id)
    response["events"] = playback_events(new_state["env"], 2)
    return JSONResponse(response)


async def api_analyze(request):
    try:
        body = await request.json()
    except Exception:
        return api_failure("請提供 JSON 請求。")
    return JSONResponse(analyze_position_api(body))


async def api_learning_history(request):
    if not same_origin(request):
        return api_failure("請從本站讀取學習紀錄。", 403)
    try:
        body = await request.json()
    except Exception:
        return api_failure("請提供 JSON 請求。")
    try:
        account = session_account(request)
    except (OSError, sqlite3.Error):
        return api_failure("無法驗證帳號。", 500)
    learner_id = f"user:{account['id']}" if account else anonymous_learner_id(body.get("learner_id"))
    if not learner_id:
        return api_failure("無效的學習者識別碼。")
    try:
        profile = load_learning_profile(learner_id)
        events = load_events(learner_id, 20)
    except (OSError, sqlite3.Error, ValueError):
        return api_failure("無法讀取學習紀錄。", 500)
    history = []
    for event in events:
        item = event["payload"]
        history.append({
            "created_at": event["created_at"],
            "mode": event["mode"],
            "kind": event["kind"],
            "round": item.get("round"),
            "stage": item.get("stage"),
            "chosen_tile": item.get("chosen_tile"),
            "recommended_tile": item.get("recommended_tile"),
            "q_gap": item.get("q_gap"),
            "category": item.get("category"),
            "label": item.get("label"),
        })
    return JSONResponse({"ok": True, "profile": frontend_profile(profile), "history": history})


async def api_learning_dashboard(request):
    if not same_origin(request):
        return api_failure("請從本站讀取學習紀錄。", 403)
    try:
        body = await request.json()
    except Exception:
        return api_failure("請提供 JSON 請求。")
    mode = body.get("mode", "practice")
    days = body.get("days")
    if mode not in ("practice", "battle", "all") or days not in (None, 7, 30):
        return api_failure("無效的統計範圍。")
    try:
        account = session_account(request)
    except (OSError, sqlite3.Error):
        return api_failure("無法驗證帳號。", 500)
    learner_id = f"user:{account['id']}" if account else anonymous_learner_id(body.get("learner_id"))
    if not learner_id:
        return api_failure("無效的學習者識別碼。")
    try:
        events = await asyncio.to_thread(load_events, learner_id)
    except (OSError, sqlite3.Error, ValueError):
        return api_failure("無法讀取學習紀錄。", 500)
    return JSONResponse({"ok": True, **summarize_dashboard(events, mode=mode, days=days)})


with gr.Blocks(title="riichi-tutor") as demo:
    gr.Markdown("# riichi-tutor")
    game_state = gr.State()

    with gr.Row():
        with gr.Column(scale=3):
            situation = gr.Markdown()
            own_hand = gr.Markdown()
            with gr.Row():
                opponent_1 = gr.Markdown()
                opponent_2 = gr.Markdown()
                opponent_3 = gr.Markdown()
            rivers = gr.Markdown()

        with gr.Column(scale=2):
            training_mode = gr.Radio(
                choices=[PRACTICE_MODE, BATTLE_MODE],
                value=PRACTICE_MODE,
                label="學習模式",
            )
            mode_note = gr.Markdown(mode_description(PRACTICE_MODE))
            focus_banner = gr.Markdown("### 本題訓練焦點：綜合判斷")
            dashboard = gr.Markdown(learning_dashboard({
                "attempts": 0,
                "matches": 0,
                "q_gap_sum": 0.0,
                "streak": 0,
                "best_streak": 0,
                "hints": 0,
                "high_confidence_mistakes": 0,
                "mistakes": {"牌效問題": 0, "防守失誤": 0, "選擇差異很小": 0},
            }))
            gr.Markdown("## 請選擇要打出的牌")
            confidence = gr.Slider(
                minimum=1,
                maximum=5,
                value=3,
                step=1,
                label="信心程度（1＝猜測，5＝非常確定）",
            )
            hint_button = gr.Button("給我一個不揭答案的提示")
            hint = gr.Markdown()
            tile_buttons = []
            for row_start in range(0, MAX_BUTTONS, 4):
                with gr.Row():
                    for index in range(row_start, min(row_start + 4, MAX_BUTTONS)):
                        tile_buttons.append(gr.Button(visible=False, min_width=100))
            feedback = gr.Markdown("### 請選一張要打出的牌")
            explanation = gr.Markdown("選牌後會結合牌局與 Q 值產生分析。")
            next_button = gr.Button("下一題（依弱點自動抽題）", interactive=False)

    all_outputs = [
        game_state,
        situation,
        own_hand,
        opponent_1,
        opponent_2,
        opponent_3,
        rivers,
        feedback,
        explanation,
        focus_banner,
        dashboard,
        confidence,
        hint_button,
        hint,
        mode_note,
        next_button,
        *tile_buttons,
    ]
    demo.load(
        start_game,
        inputs=training_mode,
        outputs=all_outputs,
        api_visibility="private",
    )

    hint_button.click(
        hint_for_state,
        inputs=game_state,
        outputs=[game_state, hint, dashboard],
        api_visibility="private",
    )

    training_mode.change(
        change_mode,
        inputs=[training_mode, game_state],
        outputs=all_outputs,
        api_visibility="private",
    )

    choice_outputs = [
        game_state,
        feedback,
        explanation,
        dashboard,
        hint,
        next_button,
        *tile_buttons,
    ]
    for index, button in enumerate(tile_buttons):
        button.click(
            lambda state, certainty, button_index=index: choose_tile(
                button_index, state, certainty
            ),
            inputs=[
                game_state,
                confidence,
            ],
            outputs=choice_outputs,
            api_visibility="private",
        )

    next_button.click(
        next_turn,
        inputs=game_state,
        outputs=all_outputs,
        api_visibility="private",
    )

    api_payload = gr.JSON(label="position", visible=False)
    api_result = gr.JSON(label="result", visible=False)
    api_button = gr.Button(visible=False)
    api_button.click(
        analyze_position_api,
        inputs=api_payload,
        outputs=api_result,
        api_name="analyze_position",
        api_description="使用 Gemini 分析一個 JSON 格式的立直麻將決策。",
    )


server = FastAPI(title="riichi-tutor")
server.add_route("/", serve_frontend, methods=["GET"])
server.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
server.add_route("/favicon.ico", serve_favicon, methods=["GET"])
server.add_route("/api/health", api_health, methods=["GET"])
server.add_route("/api/auth/me", api_auth_me, methods=["GET"])
server.add_route("/api/auth/register", api_auth_register, methods=["POST"])
server.add_route("/api/auth/login", api_auth_login, methods=["POST"])
server.add_route("/api/auth/logout", api_auth_logout, methods=["POST"])
server.add_route("/api/game/new", api_new_game, methods=["POST"])
server.add_route("/api/game/discard", api_discard, methods=["POST"])
server.add_route("/api/game/next-hand", api_next_hand, methods=["POST"])
server.add_route("/api/game/action", api_discard, methods=["POST"])
server.add_route("/api/game/next", api_next_turn, methods=["POST"])
server.add_route("/api/analyze_position", api_analyze, methods=["POST"])
server.add_route("/api/learning/history", api_learning_history, methods=["POST"])
server.add_route("/api/learning/dashboard", api_learning_dashboard, methods=["POST"])
server = gr.mount_gradio_app(server, demo, path="/legacy")


if __name__ == "__main__":
    uvicorn.run(
        server,
        host="127.0.0.1",
        port=int(os.getenv("GRADIO_SERVER_PORT", "7860")),
        log_level="info",
    )
