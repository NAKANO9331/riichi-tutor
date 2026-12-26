"""模擬學習者：在沒有真人受試者時，離線比較教學策略。

這是簡化的玩具模型，用來檢查系統行為與比較策略的「方向」，不能取代真人實驗：
- 每位模擬學習者有三項能力的真實程度 theta（0–1）與一種迷思：
  efficiency_only（只看牌效、不防守）、over_fold（沒人立直也亂棄和）、noisy（隨機）；
- 作答：以 theta 的機率打出推薦打法，否則依迷思選牌；理由的品質也隨 theta 變化；
- 學習：只有收到回饋才進步，進步幅度取決於回饋層級、解說是否通過驗證（錯誤的解說會誤導）、
  以及是否針對自己的迷思；無 AI 檢核題不學習，只用來量測。
"""
from __future__ import annotations

import random
import statistics
from dataclasses import dataclass, field

from .. import claims as claim_check
from .. import position as pos
from .. import tiles
from ..coach import Answer, Coach
from ..learner import LearnerStore
from ..planner import PLANNERS
from ..position import SKILLS

MISCONCEPTIONS = ("efficiency_only", "over_fold", "noisy")


@dataclass
class SimLearner:
    learner_id: str
    theta: dict
    misconception: str
    overconfidence: float = 0.0
    read_prob: float = 0.8
    lr: float = 0.09
    rng: random.Random = field(default_factory=random.Random)

    def skill_for(self, position: dict) -> str:
        if pos.riichi_players(position):
            return "攻守"
        return "場況" if position["stage"] == "後盤" else "牌效"

    def answer(self, position: dict, problem) -> Answer:
        skill = self.skill_for(position)
        level = self.theta[skill]
        if problem.kind == "reverse":
            truth = list(problem.answers or [])
            if self.rng.random() < level:
                return Answer(picks=truth, confidence=4)
            hand = {tiles.base(t) for t in position["hand"]}
            suji = [t for t in sorted(hand) if any(f["suji"] for f in pos.safety_against(position, t))]
            return Answer(picks=truth[:1] + suji[:2], confidence=4)
        order = pos.ranking(position)
        if self.rng.random() < level:
            tile = order[0]["tile"]
        elif self.misconception == "efficiency_only":
            tile = max(order, key=lambda i: (-pos.efficiency(position, i["tile"])["shanten_after"],
                                             pos.efficiency(position, i["tile"])["count"]))["tile"]
        elif self.misconception == "over_fold":
            risk = position.get("risk_by_tile") or {}
            tile = min(order, key=lambda i: (risk.get(i["tile"], {}).get("deal_in_rate", 1), not tiles.is_honor(i["tile"])))["tile"]
        else:
            tile = self.rng.choice(order)["tile"]
        confidence = max(1, min(5, round(1 + 4 * (level + self.overconfidence) + self.rng.uniform(-0.6, 0.6))))
        return Answer(tile=tile, confidence=confidence, reason=self.reason(position, tile, level))

    def reason(self, position: dict, tile: str, level: float) -> str:
        roll = self.rng.random()
        attackers = [position["players"][i]["seat"] for i in pos.riichi_players(position)]
        eff = pos.efficiency(position, tile)
        if roll < level * 0.7:
            safe = ""
            if attackers:
                facts = pos.safety_against(position, tile)
                safe = f"{attackers[0]}家立直，{tile} {'是' if all(f['genbutsu'] for f in facts) else '不是'}現物；"
            return f"{safe}打 {tile} 後 {eff['shanten_after']} 向聽，保留兩面搭子。"
        if roll < 0.75:
            return "留下搭子比較好進張" if self.misconception != "over_fold" else "怕放銃，先打安全一點的"
        return "感覺這張比較好"

    def learn(self, record, explanation_correct: bool = True) -> None:
        if record.feedback == "check":
            return
        skill = record.plan["skill"] if record.payload is None else pos.skill_of(record.payload)
        level = self.theta[skill]
        factor = {"full": 1.0, "hint": 0.8, "none": 0.35}[record.feedback]
        if record.feedback == "hint" and level < 0.4:
            factor = 0.45                               # 程度太低時，只給提示幫助有限
        quality = 1.0 if explanation_correct else -0.5   # 含錯誤說法的解說會誤導
        targeted = 1.0
        if record.payload is not None and not record.acceptable:
            category = record.payload["category"]
            if (self.misconception == "efficiency_only" and category == "防守失誤") or \
               (self.misconception == "over_fold" and category == "牌效問題"):
                targeted = 1.6                          # 回饋正好打中自己的迷思
        read = 1.0 if self.rng.random() < self.read_prob else 0.2
        self.theta[skill] = round(min(0.98, max(0.02, level + self.lr * factor * quality * targeted * read * (1 - level))), 4)


def make_learners(n: int, seed: int = 0) -> list[SimLearner]:
    rng = random.Random(seed)
    learners = []
    for index in range(n):
        misconception = MISCONCEPTIONS[index % len(MISCONCEPTIONS)]
        theta = {skill: round(rng.uniform(0.15, 0.45), 3) for skill in SKILLS}
        if misconception == "efficiency_only":
            theta["牌效"], theta["攻守"] = min(0.6, theta["牌效"] + 0.2), max(0.1, theta["攻守"] - 0.1)
        learners.append(SimLearner(f"sim-{index:03d}", theta, misconception,
                                   overconfidence=rng.choice([0.0, 0.0, 0.25]), read_prob=rng.uniform(0.6, 0.95),
                                   rng=random.Random(seed * 1000 + index)))
    return learners


def planner(name: str, seed: int, params: dict | None = None):
    """params：genome 的 planner 欄位（只有 bandit 用得到）。"""
    if name == "bandit" and params:
        return PLANNERS[name](seed=seed, prior=(params["prior"], params["prior"]), scale=params["scale"])
    return PLANNERS[name](seed=seed)


def run_cohort(planner_name: str, n_learners: int = 30, items: int = 40, seed: int = 0, models=None,
               verify: bool = True, backend=None, planner_params: dict | None = None) -> dict:
    """同一批模擬學習者在某個出題策略下練 items 題；回報真實能力提升與無 AI 檢核題的表現。"""
    from ..backend import FixtureBackend
    backend = backend or FixtureBackend()
    learners = make_learners(n_learners, seed)
    start = [statistics.mean(l.theta.values()) for l in learners]
    checks, wrong_shown, fallbacks, kinds = [], 0, 0, {"normal": 0, "counterexample": 0, "reverse": 0}
    for index, sim in enumerate(learners):
        coach = Coach(backend=backend, store=LearnerStore(), planner=planner(planner_name, seed + index, planner_params),
                      models=models, seed=seed + index, socratic_enabled=False, verify=verify)
        for item_index in range(items):
            record = coach.step(sim.learner_id, lambda view, problem, q: sim.answer(coach.backend.get(problem.position_id), problem))
            kinds[record.problem["kind"]] += 1
            fallbacks += record.explanation_fallback
            correct = True
            if record.explanation and record.payload is not None:
                # 用獨立的事實檢查判斷學習者實際看到的解說有沒有錯（不依賴 hook 是否開啟）
                _, wrong = claim_check.check(record.explanation, coach.backend.get(record.problem["position_id"]),
                                             record.payload["chosen_tile"])
                correct = not wrong
                wrong_shown += bool(wrong)
            if record.feedback == "check":
                checks.append((item_index, record.acceptable))
            sim.learn(record, correct)
    end = [statistics.mean(l.theta.values()) for l in learners]
    # 後測：所有策略共用同一組 20 題、不給回饋（對應實驗的延遲測驗），比檢核題更可比較
    post_ids = backend.ids()[: min(20, len(backend.ids()))]
    from ..subagents import Problem
    post = []
    for sim in learners:
        for position_id in post_ids:
            position = backend.get(position_id)
            answer = sim.answer(position, Problem(position_id, "normal", ""))
            post.append(pos.acceptable(pos.diagnose(position, answer.tile, answer.confidence)))
    late = [ok for i, ok in checks if i >= items // 2]
    return {
        "planner": planner_name, "verify": verify, "learners": n_learners, "items": items,
        "theta_start": round(statistics.mean(start), 4), "theta_end": round(statistics.mean(end), 4),
        "theta_gain": round(statistics.mean(e - s for s, e in zip(start, end)), 4),
        "late_check_acceptable_rate": round(sum(late) / len(late), 4) if late else None,
        "post_test_acceptable_rate": round(sum(post) / len(post), 4),
        "problem_kinds": kinds, "fallbacks": fallbacks, "wrong_explanations_shown": wrong_shown,
        "gains": [round(e - s, 4) for s, e in zip(start, end)],      # 每位學習者，用於配對 bootstrap
    }
