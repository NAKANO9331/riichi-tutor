"""各角色（子 agent）：每個角色有自己的系統指示、工具子集與 hook，彼此不共用對話上下文，
只交換精簡的結論，避免主流程的上下文被中間資料塞滿。

- Socratic：作答前提問（工具只有公開資訊，AnswerLeakGuard 擋答案）
- Explainer：揭曉後寫解說（數字必須來自工具，ClaimVerifier 與 NumberGrounding 把關）
- Grader：給學習者的理由打 0–2 分
- ProblemSetter：依規劃抽題，產生一般題、反例題與反向題

每個角色都附一個離線 policy（ScriptedLLM 用），在沒有 API key 時也能完整運作與測試。
"""
from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass

from . import claims as claim_check
from . import position as pos
from . import tiles
from .genome import DEFAULT as DEFAULT_GENOME
from .genome import LESSONS, rules_of
from .harness import AgentLoop, Limits
from .hooks import AnswerLeakGuard, ClaimVerifier, HookContext, LengthLimit, NumberGrounding, SectionFormat
from .llm import LLMResponse, ScriptedLLM, feedback_in, last_tool_results, text, tool_use  # noqa: F401
from .repair import autofix
from .tools import POST_REVEAL, PRE_REVEAL, FactLedger, ToolRegistry

# ---------------------------------------------------------------- 系統指示（固定前綴，可被快取）

EXPLAINER_SYSTEM = """你是日式立直麻將的教學教練，任務是解釋學習者剛完成的一次打牌決策。
規則：
1. 先呼叫 analyze_discards 取得學習者選擇、推薦打法與次佳候選的數字，一次把 tiles_to_check 全部帶入；結果已包含現物、筋與放銃率，不必再逐張查。
2. 解說中的每個數字（Q 值、差距、向聽、有效進張種類與枚數、放銃率）都必須直接取自工具結果，不可自行推算。
3. 說某張牌是現物或筋之前，必須有工具結果支持；沒有人立直時不談現物。
4. 段位是雀士時多解釋名詞、句子短；雀豪只講關鍵差異。每段 1 到 3 句。scaffold 是 hint 時只寫判斷摘要與一句提示，none 時只寫判斷摘要。
5. Q 值只代表評分偏好；差距小於 0.5 視為可接受。不要假設看不到的對手手牌。
6. full 層級固定輸出六段：### 判斷摘要、### 候選比較、### 牌效分析、### 攻守與場況、### 下一巡思考、### 反思題。
7. 牌名照資料寫（5s、東），不加粗體與引號；一句只談一張牌的數字，例如「打 5s 後 1 向聽，有效進張 5 種 15 枚」。
8. 讀者是學習者：不要提到「工具」「系統」，需要時說「評分」或「推薦打法」。"""

SOCRATIC_SYSTEM = """你是立直麻將教練，學習者還沒作答。用一到兩個問題引導他自己觀察局面
（誰在進攻、候選打出後向聽會不會後退、有沒有現物）。絕對不能說出或暗示推薦打法，也不能引用任何評分。
需要時用 get_position 或 safety_facts 查局面事實。"""

GRADER_SYSTEM = """你依照 reason_rubric 給學習者的打牌理由打 0、1 或 2 分。
只輸出 JSON：{"score": 0|1|2, "facets": [...], "evidence": [...], "note": "一句話"}。"""


# ---------------------------------------------------------------- 離線範本（也是 fallback）

def offline_explanation(payload: dict, scaffold: str = "full", rank: str = "雀傑", reason_note: str = "") -> str:
    """只用 diagnose() 算出的數字組成解說；格式與 hook 要求一致，保證可以通過檢查。"""
    chosen, best = payload["chosen_tile"], payload["recommended_tile"]
    order = payload["legal_discards_by_q"]
    my_rank = next(i + 1 for i, item in enumerate(order) if item["tile"] == tiles.base(chosen))
    if chosen == best:
        summary = f"你打出 {chosen}，與推薦打法相同（Q {payload['chosen_q']:.2f}）。"
    else:
        summary = (f"你打出 {chosen}（Q {payload['chosen_q']:.2f}），推薦打法是 {best}（Q {payload['recommended_q']:.2f}），"
                   f"差距 {payload['q_gap']:.2f}，判定為{payload['severity']}，類型為{payload['category']}。")
        conf = payload["learner_reflection"]["confidence_from_1_to_5"]
        if conf >= 4 and payload["q_gap"] >= 0.5 and payload["category"] != "評分有分歧":
            summary += f"你作答時信心 {conf}/5，這是最值得回頭檢查的高信心失誤。"
    if reason_note:
        summary += reason_note
    if scaffold == "none":
        return f"### 判斷摘要\n{summary}\n（這題請先自己複盤，再決定要不要看完整解說。）"
    if scaffold == "hint" and chosen == best:
        return f"### 判斷摘要\n{summary}\n提示：試著用一句話說出這張比次佳好在哪裡，答對的理由比答案更重要。"
    if scaffold == "hint":
        hint = ("先找出立直者牌河裡的牌，比較你的候選誰比較安全。" if payload["decision_context"]["riichi_opponents"]
                else "比較兩張牌打出後還留下哪些搭子。")
        return f"### 判斷摘要\n{summary}\n提示：{hint}（其餘段落先自己想想。）"

    lines = []
    for index, item in enumerate(order[:4]):
        marks = [m for m, t in (("推薦", best), ("你的選擇", chosen)) if item["tile"] == tiles.base(t)]
        lines.append(f"- 第 {index + 1} 名 {item['tile']}：Q {item['q']:.2f}" + (f"（{'、'.join(marks)}）" if marks else ""))
    if my_rank > 4:
        lines.append(f"- 第 {my_rank} 名 {chosen}：Q {payload['chosen_q']:.2f}（你的選擇）")
    candidates = "\n".join(lines) + f"\n你的選擇排第 {my_rank} 名。差距小於 0.5 視為可接受，Q 值是評分的偏好，不是唯一正解。"

    acc = payload["tile_acceptance"]
    mine, rec = acc["chosen"], acc["recommended"]

    def eff_text(item):
        state = "聽牌" if item["shanten_after"] == 0 else f"{item['shanten_after']} 向聽"
        return f"打 {item['tile']} 後 {state}，有效進張 {item['kinds']} 種 {item['count']} 枚"

    efficiency = f"- {eff_text(mine)}"
    if chosen != best:
        efficiency += f"\n- {eff_text(rec)}"
        if rec["shanten_after"] < mine["shanten_after"]:
            efficiency += "\n推薦打法的向聽比較少。"
        elif rec["count"] != mine["count"]:
            efficiency += "\n推薦打法的進張比較多。" if rec["count"] > mine["count"] else "\n推薦打法進張反而較少，代表評分更重視安全度或打點。"
        else:
            efficiency += "\n兩者進張相同，差距來自進張以外的因素。"
    efficiency += "\n（枚數已扣除場上看得到的牌，是可能摸到的上限。）"

    riichi = payload["decision_context"]["riichi_opponents"]
    defense = f"本題是 {payload['round']}第 {payload['turn_number']} 巡（{payload['stage']}）。"
    if riichi:
        def safety_text(entries, tile):
            if not entries:
                return ""
            if all(e["genbutsu"] for e in entries):
                return f"{tile} 是現物"
            if all(e["genbutsu"] or e["suji"] for e in entries):
                return f"{tile} 是筋"
            return f"{tile} 對立直者沒有現物或筋的保護"
        facts = [safety_text(payload["safety"]["chosen"], tiles.base(chosen))]
        if chosen != best:
            facts.append(safety_text(payload["safety"]["recommended"], tiles.base(best)))
        defense += f"他家有 {riichi} 人立直；" + "，".join(f for f in facts if f) + "。"
    else:
        defense += "目前沒有他家立直。"
    evidence = payload.get("risk_evaluation")
    if evidence and chosen != best:
        defense += (f"\n攻守估計：{tiles.base(chosen)} 的放銃率約 {evidence['chosen']['deal_in_rate'] * 100:.1f}%，"
                    f"{tiles.base(best)} 的放銃率約 {evidence['recommended']['deal_in_rate'] * 100:.1f}%。這些是估計值。")

    if payload["category"] == "防守失誤" or riichi:
        next_turn = "下一巡若對手仍在進攻，先列出他牌河裡的現物，再從筋與已見枚數多的字牌中挑選。"
        reflection = "對方立直後打過哪些牌？你的候選中哪幾張是現物？"
    else:
        next_turn = "下一巡摸牌後，先數每個候選打出後的有效進張，再決定留哪個搭子。"
        reflection = "打出推薦的牌之後，哪些牌進來可以向聽前進？你的打法少了哪幾種？"
    if rank == "雀士":
        next_turn += "（現物：對方打過的牌，打出不會放銃；筋：與對方打過的牌相差三的牌。）"
    return (f"### 判斷摘要\n{summary}\n\n### 候選比較\n{candidates}\n\n### 牌效分析\n{efficiency}\n\n"
            f"### 攻守與場況\n{defense}\n\n### 下一巡思考\n{next_turn}\n\n### 反思題\n{reflection}")


# ---------------------------------------------------------------- 離線 policy
# 離線 policy 以閉包取得本題的 diagnose 結果（相當於「模型讀了工具結果」）；
# 真正的模型只拿到精簡任務摘要，細節數字一律透過工具取得。

def _brief(messages) -> dict:
    return json.loads(messages[0]["content"].split("\n", 1)[1])


def make_explainer_policy(payload: dict, scaffold: str, rank: str, reason_note: str = ""):
    def policy(system, messages, tools):
        brief = _brief(messages)
        results = last_tool_results(messages)
        if "analyze_discards" not in results and not feedback_in(messages):
            calls = [tool_use("analyze_discards", {"position_id": brief["position_id"],
                                                   "tiles_to_check": brief["tiles_to_check"]}, 0)]
            if brief["riichi"]:
                calls.append(tool_use("safety_facts", {"position_id": brief["position_id"], "tile": brief["chosen"]}, 1))
            return LLMResponse(calls, "tool_use")
        return LLMResponse([text(offline_explanation(payload, scaffold, rank, reason_note))])
    return policy


def make_faulty_explainer_policy(payload: dict, scaffold: str, rank: str, reason_note: str = "",
                                 persistent: bool = False, seed: int = 0):
    """故障注入：第一次（persistent 時每次）在解說裡加入一條錯誤說法，測試 hook 能否攔下。"""
    rng = random.Random(seed)
    honest = make_explainer_policy(payload, scaffold, rank, reason_note)

    def policy(system, messages, tools):
        response = honest(system, messages, tools)
        if response.tool_uses or (feedback_in(messages) and not persistent):
            return response
        chosen = tiles.base(payload["chosen_tile"])
        others = [i["tile"] for i in payload["legal_discards_by_q"] if i["tile"] != payload["recommended_tile"]]
        bad = rng.choice([
            (f"{chosen} 是現物，所以這張其實很安全。" if payload["decision_context"]["riichi_opponents"]
             else f"打 {chosen} 後聽牌。"),
            f"{chosen} 的放銃率約 {rng.choice([2.5, 31.0, 47.5])}%。",
            f"打 {chosen} 後有效進張 {rng.randint(7, 12)} 種 {rng.randint(30, 40)} 枚。",
            f"推薦打法是 {others[0]}。",
        ])
        policy.injected.append(bad)
        lines = response.text.split("\n")
        heads = [i for i, line in enumerate(lines) if line.startswith("### ")] or [len(lines) - 1]
        at = rng.choice(heads) + 1                     # 插在隨機一段的開頭（真實模型的錯不一定在最後）
        return LLMResponse([text("\n".join(lines[:at] + [bad] + lines[at:]))])
    policy.injected = []
    return policy


def socratic_policy(system, messages, tools):
    brief = _brief(messages)
    results = last_tool_results(messages)
    if "get_position" not in results:
        return LLMResponse([tool_use("get_position", {"position_id": brief["position_id"]})], "tool_use")
    view = results["get_position"]
    attackers = [p["seat"] for p in view["players"][1:] if p.get("riichi")]
    if attackers:
        question = f"{'、'.join(attackers)}家已經立直。你的候選裡，哪幾張是他牌河裡打過的牌？打那些牌會讓你的向聽後退嗎？"
    else:
        question = "現在沒有人立直。比較一下你的候選：打出後還留下哪些搭子？哪一種的進張比較多？"
    return LLMResponse([text(question)])


def make_leaky_socratic_policy(answer: str):
    """故障注入：模擬一個猜到答案、作答前就說出來的模型。"""
    def policy(system, messages, tools):
        return LLMResponse([text(f"提示：這題推薦打 {answer}，Q 值最高。")])
    return policy


# ---------------------------------------------------------------- 理由評分

EFFICIENCY_WORDS = ("向聽", "進張", "搭子", "兩面", "嵌張", "邊張", "牌效", "形", "孤張", "對子", "聽牌", "一向聽")
SITUATION_WORDS = ("現物", "筋", "安全", "立直", "放銃", "防守", "棄和", "轉守", "點數", "名次", "莊", "巡", "後盤", "剩", "寶牌", "打點")


@dataclass
class Grade:
    score: int
    facets: list
    evidence: list
    wrong_claims: list
    note: str


def grade_reason(reason: str, position: dict, chosen: str | None = None) -> Grade:
    """確定性的評分器（rubric 與人工評分相同）。依據錯誤的理由最高 1 分。"""
    reason = (reason or "").strip()
    facets = []
    if any(word in reason for word in EFFICIENCY_WORDS):
        facets.append("牌效")
    if any(word in reason for word in SITUATION_WORDS):
        facets.append("場況")
    evidence = re.findall(claim_check.TILE + r"|[東南西北]家", reason)
    _, wrong = claim_check.check(reason, position, chosen)
    if not facets:
        score, note = 0, "沒有說出依據"
    elif len(facets) == 2 and evidence:
        score, note = 2, "結合牌效與場況，且有具體依據"
    else:
        score, note = 1, "只考慮單一面向，或沒有具體依據"
    if wrong and score > 1:
        score, note = 1, "依據與局面不符，最高 1 分"
    return Grade(score, facets, evidence, [v.message() for v in wrong], note)


# ---------------------------------------------------------------- 出題

@dataclass
class Problem:
    position_id: str
    kind: str
    prompt: str
    answers: list | None = None


class ProblemSetter:
    def __init__(self, backend, seed: int = 0):
        self.backend, self.rng = backend, random.Random(seed)

    def make(self, plan, seen=()) -> Problem:
        if plan.kind == "reverse":
            position = self.backend.sample(self.rng, tag="reverse", exclude=seen)
            info = position.get("reverse")
            if info:
                return Problem(position["id"], "reverse", info["prompt"], info["answers"])
        if plan.kind == "counterexample":
            position = self.backend.sample(self.rng, skill=plan.skill, tag="counterexample", exclude=seen)
            return Problem(position["id"], "counterexample", "這一手打什麼？（注意：進張最多的牌不一定最好）")
        position = self.backend.sample(self.rng, skill=plan.skill, exclude=seen)
        return Problem(position["id"], "normal", "這一手打什麼？")


def score_reverse(answer: list, truth: list) -> dict:
    picked, correct = {tiles.base(t) for t in answer}, set(truth)
    return {"correct": sorted(picked & correct, key=tiles.tile_index),
            "missed": sorted(correct - picked, key=tiles.tile_index),
            "wrong": sorted(picked - correct, key=tiles.tile_index),
            "exact": picked == correct}


# ---------------------------------------------------------------- 組裝

def explainer(llm, tools: ToolRegistry, payload: dict, scaffold: str, limits: Limits | None = None,
              verify: bool = True, rank: str = "雀傑", reason_note: str = "", genome: dict | None = None) -> AgentLoop:
    """genome：自進化的目前版本（自學句型、提醒、重寫次數）。它只能增加檢查，關不掉 hook。"""
    genome = genome or DEFAULT_GENOME
    rules = rules_of(genome)
    hooks = [NumberGrounding(), ClaimVerifier(rules)] if verify else []
    if scaffold == "full":
        hooks.append(SectionFormat())
    hooks.append(LengthLimit(1600))
    limits = limits or Limits(max_turns=8, max_revisions=genome["harness"]["max_revisions"])
    return AgentLoop(llm, tools.subset(POST_REVEAL), explainer_system(genome), hooks, limits,
                     fallback=lambda: offline_explanation(payload, scaffold, rank, reason_note), name="explainer",
                     monitors=[("claim_coverage", lambda text: claim_check.coverage(text, rules))],
                     repair=(lambda text, ctx: autofix(text, ctx, rules)) if verify else None,
                     repair_after=genome["harness"]["repair_after"])


def explainer_system(genome: dict) -> str:
    """固定指示在前、提醒在後；提醒只在換版本時改變，同一版本內仍可被快取。"""
    if not genome["lessons"]:
        return EXPLAINER_SYSTEM
    return EXPLAINER_SYSTEM + "\n過去常犯的錯，特別注意：\n" + "\n".join(f"- {LESSONS[k]}" for k in genome["lessons"])


def explainer_prompt(payload: dict, scaffold: str, rank: str, reason_note: str = "") -> str:
    """給模型的精簡任務摘要：只有結論與要查的牌，細節數字請它用工具查（上下文保持小）。"""
    order = payload["legal_discards_by_q"]
    check = [payload["chosen_tile"], payload["recommended_tile"]] + [i["tile"] for i in order[1:3]]
    brief = {
        "position_id": payload["id"], "chosen": tiles.base(payload["chosen_tile"]),
        "recommended": payload["recommended_tile"], "q_gap": payload["q_gap"],
        "severity": payload["severity"], "category": payload["category"],
        "confidence": payload["learner_reflection"]["confidence_from_1_to_5"],
        "tiles_to_check": list(dict.fromkeys(tiles.base(t) for t in check)),
        "riichi": bool(payload["decision_context"]["riichi_opponents"]),
        "scaffold": scaffold, "rank": rank, "reason_note": reason_note,
    }
    return "請解說這次決策（任務資料如下）：\n" + json.dumps(brief, ensure_ascii=False)


def socratic(llm, tools: ToolRegistry, recommended: str, limits: Limits | None = None) -> AgentLoop:
    """recommended 只交給 hook（程式碼）用來攔截，不會出現在模型的上下文裡。"""
    return AgentLoop(llm, tools.subset(PRE_REVEAL), SOCRATIC_SYSTEM, [AnswerLeakGuard(recommended), LengthLimit(200)],
                     limits or Limits(max_turns=4, max_tool_calls=3, max_revisions=1),
                     fallback=lambda: "作答前先想想：現在有誰在進攻？你的候選打出後，向聽會不會後退？", name="socratic")


def socratic_prompt(position: dict) -> str:
    return "學習者即將作答，請提出引導問題（任務資料如下）：\n" + json.dumps({"position_id": position["id"]}, ensure_ascii=False)


class OfflineModels:
    """離線模型工廠：每個角色每題建立一個 ScriptedLLM。"""
    def explainer(self, payload, scaffold, rank, reason_note=""):
        return ScriptedLLM(make_explainer_policy(payload, scaffold, rank, reason_note), "offline-explainer")

    def socratic(self, position):
        return ScriptedLLM(socratic_policy, "offline-socratic")


class FaultyModels(OfflineModels):
    """評測用：解說模型會加入錯誤說法、作答前會洩漏答案。"""
    def __init__(self, persistent=False, leak=True, seed=0):
        self.persistent, self.leak, self.seed = persistent, leak, seed

    def explainer(self, payload, scaffold, rank, reason_note=""):
        self.seed += 1
        return ScriptedLLM(make_faulty_explainer_policy(payload, scaffold, rank, reason_note, self.persistent, self.seed),
                           "faulty-explainer")

    def socratic(self, position):
        if self.leak:
            return ScriptedLLM(make_leaky_socratic_policy(pos.ranking(position)[0]["tile"]), "leaky-socratic")
        return super().socratic(position)


class LiveModels:
    """所有角色共用同一個真正的模型（見 llm.make_llm）。"""
    def __init__(self, llm):
        self.llm = llm

    def explainer(self, payload, scaffold, rank, reason_note=""):
        return self.llm

    def socratic(self, position):
        return self.llm


def context_for(payload: dict, position: dict) -> HookContext:
    """揭曉後的 hook 環境：把 diagnose 的數字預先放進可引用清單（離線範本用得到）。"""
    ledger = FactLedger()
    ledger.add("diagnose", {k: payload[k] for k in ("chosen_q", "recommended_q", "q_gap", "legal_discards_by_q",
                                                    "tile_acceptance", "risk_evaluation")})
    return HookContext(ledger=ledger, position=position, chosen=payload["chosen_tile"])
