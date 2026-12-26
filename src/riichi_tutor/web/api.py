"""HTTP 端點。"""
import asyncio
import copy
import os
import secrets
import sqlite3
import time
from pathlib import Path

from fastapi.responses import JSONResponse, Response

from ..agent import live as coach
from ..agent.feedback import FailureLog
from ..coaching.builtin import offline_analysis
from ..coaching.payload import analysis_payload
from ..coaching.writer import DEFAULT_GEMINI_MODEL, analyze_position_api, explain_decision, generate_match_analysis
from ..game.constants import ACTION_NAMES, BATTLE_MODE, PRACTICE_MODE, WIND_NAMES
from ..game.rules import tile_code
from ..game.session import (
    advance_match,
    battle_result,
    make_state,
    match_standings,
    new_match,
    riichi_discards,
    round_label,
)
from ..learner.accounts import (
    COOKIE_NAME,
    authenticate_user,
    create_session,
    create_user,
    normalize_username,
    revoke_session,
    valid_password,
)
from ..learner.dashboard import summarize as summarize_dashboard
from ..learner.history import DATABASE_PATH, claim_anonymous_events, load_events, save_event
from ..learner.practice import practice_question
from ..learner.profile import load_learning_profile, update_profile
from .views import (
    account_response,
    anonymous_learner_id,
    api_failure,
    api_response,
    event_count,
    frontend_profile,
    operation_details,
    playback_events,
    practice_result,
    same_origin,
    session_account,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"   # 前端：index.html、style.css、app.js
FRONTEND_PATH = STATIC_DIR / "index.html"
GAME_SESSIONS = {}
AUTH_FAILURES = {}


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
        else await asyncio.to_thread(practice_question, profile)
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
    practice = state["mode"] != BATTLE_MODE
    confidence = body.get("confidence")
    if confidence is not None and (isinstance(confidence, bool) or confidence not in (1, 2, 3, 4, 5)):
        return api_failure("把握程度必須是 1 到 5。")
    reason = body.get("reason") or ""
    if not isinstance(reason, str) or len(reason) > 200:
        return api_failure("理由請寫在 200 字以內。")
    if state.get("answering"):
        return api_failure("正在處理上一個動作。")
    # 攻守評估會啟動外部程序，放到執行緒以免卡住其他連線；等待時擋住重複送出
    state["answering"] = True
    try:
        payload = await asyncio.to_thread(
            analysis_payload, state, action, confidence, practice, reason.strip()
        ) if action < 37 else None
    finally:
        state["answering"] = False
    grade = None
    if payload and practice:
        grade = coach.grade(payload, reason)
        payload["check_question"] = bool(state.get("check_question"))
        payload["learner_reflection"]["reason_score"] = grade["score"] if grade else None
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
    if payload["check_question"]:
        # 檢核題不公布答案：統計數字也先維持作答前的樣子，避免從一致率反推
        state["profile_before_check"] = copy.deepcopy(frontend_profile(state["profile"]))
        update_profile(state["profile"], payload)
        response = api_response(state, session_id, f"你打了 {payload['chosen_tile']}", "", "已記錄")
        response["check_question"] = True
        return JSONResponse(response)
    update_profile(state["profile"], payload)
    feedback = practice_result(payload)
    # 結果先回給學習者；解說在背景寫，前端再用 /api/game/analysis 取
    state["payload"] = payload
    state["analysis_task"] = asyncio.create_task(asyncio.to_thread(explain_decision, payload))
    response = api_response(state, session_id, feedback, "", "本巡解析")
    response["analysis_pending"] = True
    response["reason_grade"] = grade
    response["confident_mistake"] = bool(
        (confidence or 0) >= 4 and payload["q_gap"] >= 0.5 and payload["category"] != "評分有分歧"
    )
    response["decision"] = {
        "chosen_tile": payload["chosen_tile"],
        "chosen_q": payload["chosen_q"],
        "recommended_tile": payload["recommended_tile"],
        "recommended_q": payload["recommended_q"],
        "q_gap": payload["q_gap"],
    }
    return JSONResponse(response)


async def practice_session(request):
    """讀取作答後的練習題。回傳（請求內容, 牌局, 錯誤回應）。"""
    if not same_origin(request):
        return None, None, api_failure("請從本站操作牌局。", 403)
    try:
        body = await request.json()
    except Exception:
        return None, None, api_failure("請提供 JSON 請求。")
    if not isinstance(body, dict):
        return None, None, api_failure("請提供 JSON 請求。")
    state = GAME_SESSIONS.get(str(body.get("session_id", "")))
    if not state:
        return None, None, api_failure("牌局已失效，請重新開始。", 404)
    if state.get("account_id"):
        try:
            account = session_account(request)
        except (OSError, sqlite3.Error):
            return None, None, api_failure("無法驗證帳號。", 500)
        if not account or account["id"] != state["account_id"]:
            return None, None, api_failure("請登入此牌局所屬帳號。", 403)
    if not state.get("analysis_task") or body.get("question_id") != state.get("question_id"):
        return None, None, api_failure("這一題的解說已經不在了。", 409)
    return body, state, None


async def api_practice_analysis(request):
    """取回這一題的解說；還沒寫好就等到寫好為止。"""
    body, state, failure = await practice_session(request)
    if failure:
        return failure
    try:
        result = await asyncio.shield(state["analysis_task"])
    except Exception as error:  # noqa: BLE001  解說出錯時仍給內建解說
        print(f"[analysis] {type(error).__name__}: {error}", flush=True)
        result = coach.Explanation(offline_analysis(state["payload"]))
    state["explanation"] = result.text
    return JSONResponse({"ok": True, "analysis": result.text, "verified": result.summary()})


async def api_dispute(request):
    """學習者說解說有錯：重新計算後回答，並留下紀錄。"""
    body, state, failure = await practice_session(request)
    if failure:
        return failure
    message = body.get("message")
    if not isinstance(message, str) or not message.strip() or len(message) > 200:
        return api_failure("請用 200 字以內說明哪裡有錯。")
    if not state.get("explanation"):
        return api_failure("解說還沒寫好。")
    verdict = coach.dispute(state["payload"], state["explanation"], message.strip())
    try:
        log = FailureLog(str(DATABASE_PATH))
        payload = state["payload"]
        log.add(verdict["status"], f"{payload['round']} 第 {payload['turn_number']} 巡", payload["chosen_tile"],
                state["explanation"], verdict["evidence"], note=message.strip())
        log.db.close()
    except (OSError, sqlite3.Error):
        return api_failure("回報儲存失敗，請稍後再試。", 500)
    return JSONResponse({"ok": True, "status": verdict["status"], "reply": verdict["reply"]})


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
        new_state = await asyncio.to_thread(practice_question, state["profile"])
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
        if item.get("check_question"):
            item = {key: item.get(key) for key in ("round", "stage", "chosen_tile")} | {"category": "檢核題"}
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
