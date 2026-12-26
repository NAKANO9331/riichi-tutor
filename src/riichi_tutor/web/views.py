"""把牌局狀態與學習紀錄轉成前端需要的 JSON。"""
import re

from fastapi.responses import JSONResponse

from ..engine import mjai_log
from ..game.constants import ACTION_NAMES, BATTLE_MODE, TILE_NAMES, UI_SEATS, WIND_NAMES
from ..game.rules import current_shanten, tile_action, tile_code, tile_id, tile_text
from ..game.session import hand_scores, riichi_discards
from ..learner.accounts import COOKIE_NAME, SESSION_SECONDS, user_from_session
from ..learner.profile import weakest_focus, weakest_stage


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
        # 檢核題的答案不公布，也不從最近紀錄透露
        "recent_decisions": [item for item in profile["recent_decisions"] if not item["check_question"]][:5],
    }


def meld_tiles(group):
    """副露在桌上的擺法：叫來的牌橫放，位置代表從哪一家叫來；暗槓兩端蓋著；加槓疊在橫牌上。

    引擎的 take：0 上家、1 對家、2 下家；吃牌時是叫來那張在順子裡的位置。
    """
    tiles = [{"code": tile_code(tile), "red": bool(tile.red_dora)} for tile in group.tiles]
    text, take = group.to_string(), int(group.take)
    if "*" in text:
        tiles[0]["down"] = tiles[-1]["down"] = True
        return tiles
    if len({tile["code"] for tile in tiles}) > 1:  # 吃：叫來的牌放最左邊
        tiles.insert(0, tiles.pop(take))
        take = 0
    elif len(tiles) == 4 and "(" in text and take == 2:  # 大明槓從下家叫來：最右邊
        take = 3
    elif len(tiles) == 4 and "(" not in text:  # 加槓
        tiles[3]["added"] = True
    tiles[take]["sideways"] = True
    return tiles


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
            "open_melds": [meld_tiles(group) for group in player.get_fuuros()],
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
            "check_question": bool(state.get("check_question")),
            "question_id": state.get("question_id"),
            "visible_discards": sum(len(player.get_river().river) for player in table.players),
            "riichi_opponents": sum(bool(player.riichi or player.double_riichi) for player in table.players[1:]),
        },
        "profile": state.get("profile_before_check") or frontend_profile(state["profile"]),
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
