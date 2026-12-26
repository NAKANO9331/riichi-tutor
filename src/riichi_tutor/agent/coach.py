"""教練主流程（orchestrator）。

能確定的步驟用程式碼寫死，只有「怎麼說」交給模型：
  規劃 → 出題 →（作答前提問）→ 學習者作答 → 診斷（程式計算）→ 理由評分
  →（解說：模型＋工具＋驗證 hook，失敗退回離線範本）→ 更新學習者模型 → 規劃獎勵

無 AI 檢核題不給任何回饋，只用來量測「離開 AI 之後還剩多少」。
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Callable

from . import position as pos
from . import tiles
from .backend import FixtureBackend
from .harness import Limits
from .feedback import FailureLog, adjudicate
from .learner import Attempt, LearnerStore
from .planner import BanditPlanner, Plan
from .subagents import (OfflineModels, Problem, ProblemSetter, context_for, explainer, explainer_prompt, grade_reason,
                        score_reverse, socratic, socratic_prompt)
from .tools import FactLedger, build_tools
from .hooks import HookContext


@dataclass
class Answer:
    tile: str | None = None
    confidence: int = 3
    reason: str = ""
    picks: list | None = None          # 反向題的答案（多張）


@dataclass
class TurnRecord:
    plan: dict
    problem: dict
    question: str
    answer: dict
    payload: dict | None
    acceptable: bool
    grade: dict | None
    feedback: str
    explanation: str
    explanation_passed: bool
    explanation_fallback: bool
    revisions: int
    tool_calls: int
    mastery_gain: float
    usage: dict
    seconds: float
    trace: list = field(default_factory=list)
    reverse_result: dict | None = None


class Coach:
    def __init__(self, backend=None, store: LearnerStore | None = None, planner=None, models=None,
                 seed: int = 0, socratic_enabled: bool = True, verify: bool = True, limits: Limits | None = None,
                 failures: FailureLog | None = None, evolution=None, evolve_every: int = 50):
        self.backend = backend or FixtureBackend()
        self.store = store or LearnerStore()
        self.planner = planner or self._default_planner(evolution, seed)
        self.models = models or OfflineModels()
        self.tools = build_tools(self.backend, self.store)
        self.setter = ProblemSetter(self.backend, seed)
        self.socratic_enabled, self.verify, self.limits = socratic_enabled, verify, limits or Limits()
        self.custom_limits = limits
        self.evolution, self.evolve_every, self.explained = evolution, evolve_every, 0
        self.failures = failures if failures is not None else FailureLog()

    @staticmethod
    def _default_planner(evolution, seed):
        params = evolution.genome["planner"] if evolution else {"scale": 8.0, "prior": 1.0}
        return BanditPlanner(seed=seed, prior=(params["prior"],) * 2, scale=params["scale"])

    # ---- 一題的前半：規劃與出題
    def prepare(self, learner_id: str) -> tuple[Plan, Problem, str, list]:
        learner = self.store.get(learner_id)
        plan = self.planner.next(learner)
        seen = {a["position_id"] for a in learner.attempts[-30:]}
        problem = self.setter.make(plan, seen)
        position = self.backend.get(problem.position_id)
        question, trace = problem.prompt, []
        if self.socratic_enabled and plan.feedback in ("full", "hint") and problem.kind != "reverse":
            loop = socratic(self.models.socratic(position), self.tools, pos.ranking(position)[0]["tile"])
            result = loop.run(socratic_prompt(position), HookContext(ledger=FactLedger(), position=position))
            question += "\n" + result.text
            trace = result.trace
            for text, problems in result.rejected:
                self.failures.add("hook_violation", position["id"], None, text, problems, agent="socratic", scaffold=plan.feedback)
        return plan, problem, question, trace

    # ---- 一題的後半：作答之後
    def respond(self, learner_id: str, plan: Plan, problem: Problem, answer: Answer, question: str = "",
                pre_trace=()) -> TurnRecord:
        started = time.perf_counter()
        learner = self.store.get(learner_id)
        position = self.backend.get(problem.position_id)
        trace = list(pre_trace)
        usage: dict = {}

        if problem.kind == "reverse":
            result = score_reverse(answer.picks or [], problem.answers or [])
            acceptable = result["exact"]
            explanation = self._reverse_feedback(result, position) if plan.feedback != "check" else ""
            gain = learner.record(Attempt(problem.position_id, "攻守", "reverse", "反向題", 0.0 if acceptable else 1.0,
                                          acceptable, answer.confidence, None, plan.feedback))
            self.planner.reward("攻守", gain)
            self.store.save(learner)
            return TurnRecord(asdict(plan), asdict(problem), question, asdict(answer), None, acceptable, None, plan.feedback,
                              explanation, True, False, 0, 0, round(gain, 4), usage,
                              round(time.perf_counter() - started, 4), trace, result)

        payload = pos.diagnose(position, tiles.base(answer.tile), answer.confidence)
        acceptable = pos.acceptable(payload)
        grade = grade_reason(answer.reason, position, answer.tile) if answer.reason else None
        note = ""
        if grade:
            note = f"你的理由得 {grade.score}/2 分：{grade.note}。"
            if grade.wrong_claims:
                note += "理由中有與局面不符的地方：" + "；".join(grade.wrong_claims) + "。"

        explanation, passed, fallback, revisions, calls = "", True, False, 0, 0
        if plan.feedback != "check":
            loop = explainer(self.models.explainer(payload, plan.feedback, learner.rank, note), self.tools, payload,
                             plan.feedback, self.custom_limits, self.verify, learner.rank, note,
                             genome=self.evolution.genome if self.evolution else None)
            result = loop.run(explainer_prompt(payload, plan.feedback, learner.rank, note), context_for(payload, position))
            explanation, passed, fallback = result.text, result.passed, result.fallback
            revisions, calls, usage = result.revisions, result.tool_calls, result.usage
            trace += result.trace
            for text, problems in result.rejected:
                self.failures.add("hook_violation", position["id"], payload["chosen_tile"], text, problems,
                                  scaffold=plan.feedback)
            if self.evolution:                    # 自進化：記錄這次表現，累積一定題數後跑一個世代
                self.evolution.record(result, position["id"], payload["chosen_tile"])
                self.explained += 1
                if self.explained % self.evolve_every == 0:
                    trace.append({"agent": "evolution", "type": "generation", "adopted": self.evolution.step()})
            # 驗證器不認得的事實句（說法覆蓋率 < 100%）：放行但送審，作為擴充句型的依據
            unchecked = next((t["value"]["unchecked"] for t in result.trace
                              if t["type"] == "monitor" and t["name"] == "claim_coverage"), [])
            if unchecked:
                self.failures.add("needs_review", position["id"], payload["chosen_tile"], explanation, unchecked,
                                  scaffold=plan.feedback, note="驗證器未涵蓋的事實句")

        skill = pos.skill_of(payload)
        gain = learner.record(Attempt(problem.position_id, skill, problem.kind, payload["category"], payload["q_gap"],
                                      acceptable, answer.confidence, grade.score if grade else None, plan.feedback))
        self.planner.reward(skill, gain)
        self.store.save(learner)
        return TurnRecord(asdict(plan), asdict(problem), question, asdict(answer), payload, acceptable,
                          asdict(grade) if grade else None, plan.feedback, explanation, passed, fallback, revisions, calls,
                          round(gain, 4), usage, round(time.perf_counter() - started, 4), trace)

    def dispute(self, record: TurnRecord, message: str) -> dict:
        """學習者回報解說有錯：重新驗證、回覆、記錄（confirmed_error 會進回歸集）。"""
        position = self.backend.get(record.problem["position_id"])
        chosen = record.payload["chosen_tile"] if record.payload else None
        verdict = adjudicate(message, record.explanation, position, chosen)
        self.failures.add(verdict["status"], position["id"], chosen, record.explanation, verdict["evidence"],
                          scaffold=record.feedback, note=message)
        return verdict

    def step(self, learner_id: str, answer_fn: Callable[[dict, Problem, str], Answer]) -> TurnRecord:
        """完整一題。answer_fn(公開局面, 題目, 提問) → Answer，可以是真人介面或模擬學習者。"""
        plan, problem, question, trace = self.prepare(learner_id)
        view = pos.public_view(self.backend.get(problem.position_id))
        answer = answer_fn(view, problem, question)
        return self.respond(learner_id, plan, problem, answer, question, trace)

    @staticmethod
    def _reverse_feedback(result: dict, position: dict) -> str:
        lines = ["### 反向題結果", "完全正確！" if result["exact"] else "還差一點："]
        if result["missed"]:
            lines.append(f"- 漏選：{'、'.join(result['missed'])}（都是立直者打過的牌，是現物）")
        if result["wrong"]:
            for tile in result["wrong"]:
                facts = pos.safety_against(position, tile)
                why = "是筋，但筋不是現物" if facts and all(f["suji"] for f in facts) else "不是立直者打過的牌"
                lines.append(f"- 錯選：{tile}（{why}）")
        lines.append("反思：轉守時先列出對方牌河裡的牌，再看自己手上有哪幾張。")
        return "\n".join(lines)
