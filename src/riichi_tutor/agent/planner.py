"""出題規劃：決定下一題練哪項能力、出哪種題型、給多少提示。

三種策略可互換，模擬評測用來比較：
- RandomPlanner：隨機（基準線）；
- WeakestPlanner：沿用系統現有規則（近 20 題失誤加權最多的能力）；
- BanditPlanner：Thompson sampling。獎勵是「這題之後掌握度的提升」，不是「這題答對」，
  避免一直出已經會的題目刷正確率。

所有策略共用的教學規則（來自文獻與報告的未來工作）：
- 最低樣本門檻：每項能力至少練 MIN_SAMPLES 題後才開始偏重弱點；
- 反例題：同一能力連續答對 STREAK 題後插入一題反例，防止過度概化（An 等 2026）；
- 無 AI 檢核題：每 CHECK_EVERY 題一題不給回饋，量測離開 AI 後的表現；
- 反向題：攻守掌握度到一定程度後，以反向題確認懂不懂「轉守」的條件。
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

from .learner import LearnerState
from .position import SKILLS

MIN_SAMPLES = 3
STREAK = 3
CHECK_EVERY = 5
REVERSE_AT = 0.5


@dataclass
class Plan:
    skill: str
    kind: str              # normal / counterexample / reverse
    feedback: str          # full / hint / none / check
    reason: str


class BasePlanner:
    name = "base"

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def choose_skill(self, learner: LearnerState) -> tuple[str, str]:  # pragma: no cover - 介面
        raise NotImplementedError

    def reward(self, skill: str, gain: float) -> None:
        pass

    def next(self, learner: LearnerState) -> Plan:
        counts = {skill: sum(1 for a in learner.attempts if a["skill"] == skill) for skill in SKILLS}
        under = [skill for skill in SKILLS if counts[skill] < MIN_SAMPLES]
        if under:
            skill, why = under[0], f"{under[0]} 樣本不足 {MIN_SAMPLES} 題"
        else:
            skill, why = self.choose_skill(learner)
        number = len(learner.attempts) + 1
        if number % CHECK_EVERY == 0:
            return Plan(skill, "normal", "check", why + "；無 AI 檢核題")
        recent = [a for a in learner.attempts if a["skill"] == skill][-STREAK:]
        if learner.streak(skill) >= STREAK and not any(a["kind"] == "counterexample" for a in recent):
            return Plan(skill, "counterexample", learner.scaffold(skill), why + f"；連續答對 {STREAK} 題，插入反例")
        if skill == "攻守" and learner.mastery["攻守"] >= REVERSE_AT and self.rng.random() < 0.35:
            return Plan(skill, "reverse", learner.scaffold(skill), why + "；反向題確認轉守條件")
        return Plan(skill, "normal", learner.scaffold(skill), why)


class RandomPlanner(BasePlanner):
    name = "random"

    def choose_skill(self, learner):
        skill = self.rng.choice(SKILLS)
        return skill, "隨機"


class WeakestPlanner(BasePlanner):
    """系統現有規則：近 20 題中，失誤（權重 1 + min(Q 差, 3)）最多的能力。"""
    name = "weakest"

    def choose_skill(self, learner):
        weight = {skill: 0.0 for skill in SKILLS}
        for item in learner.recent(20):
            if not item["acceptable"]:
                weight[item["skill"]] += 1 + min(item["q_gap"], 3)
        skill = max(SKILLS, key=lambda s: (weight[s], -learner.mastery[s]))
        return skill, f"近 20 題失誤加權最高（{weight[skill]:.1f}）"


@dataclass
class BanditPlanner(BasePlanner):
    seed: int = 0
    prior: tuple = (1.0, 1.0)
    scale: float = 8.0
    arms: dict = field(default_factory=dict)
    name: str = "bandit"

    def __post_init__(self):
        super().__init__(self.seed)
        self.arms = {skill: list(self.prior) for skill in SKILLS}

    def choose_skill(self, learner):
        draws = {}
        for skill in SKILLS:
            a, b = self.arms[skill]
            # 預期收穫 × 尚未掌握的空間：已經精熟的能力自然少出
            draws[skill] = self.rng.betavariate(a, b) * (1 - learner.mastery[skill] * 0.8)
        skill = max(draws, key=draws.get)
        return skill, f"Thompson sampling（{skill} 抽樣值 {draws[skill]:.2f}）"

    def reward(self, skill, gain):
        value = max(0.0, min(1.0, gain * self.scale))
        self.arms[skill][0] += value
        self.arms[skill][1] += 1 - value


PLANNERS = {"random": RandomPlanner, "weakest": WeakestPlanner, "bandit": BanditPlanner}
