"""內建解說：不需要語言模型，直接由分析資料組成。"""

from ..game.constants import TILE_NAMES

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
