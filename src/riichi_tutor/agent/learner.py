"""學習者模型：三項能力的貝氏知識追蹤（BKT）與作答紀錄。

- 掌握度：牌效、攻守、場況各一個 BKT，觀察值是「這題可接受與否」（實驗的主要指標）；
- 分布：保留每題的類型、Q 差與信心，摘要時報告分布與中位數，不只平均
  （借鏡故事臉實驗：少數嚴重的弱點不該被平均值蓋過）；
- 提示層級：依掌握度逐步退場 full → hint → none，讓學習者慢慢不需要 AI。
"""
from __future__ import annotations

import json
import sqlite3
import statistics
from collections import Counter
from dataclasses import asdict, dataclass, field, fields

from .position import SKILLS

RANKS = ("雀士", "雀傑", "雀豪")


@dataclass
class BKT:
    p_init: float = 0.3
    p_learn: float = 0.12
    p_slip: float = 0.1
    p_guess: float = 0.25

    def update(self, mastery: float, correct: bool, learn: float | None = None) -> float:
        if correct:
            evidence = mastery * (1 - self.p_slip)
            posterior = evidence / (evidence + (1 - mastery) * self.p_guess)
        else:
            evidence = mastery * self.p_slip
            posterior = evidence / (evidence + (1 - mastery) * (1 - self.p_guess))
        rate = self.p_learn if learn is None else learn
        return round(posterior + (1 - posterior) * rate, 4)


@dataclass
class Attempt:
    position_id: str
    skill: str
    kind: str
    category: str
    q_gap: float
    acceptable: bool
    confidence: int
    reason_score: int | None
    feedback: str           # full / hint / none / check（無 AI 檢核題）


@dataclass
class LearnerState:
    learner_id: str
    rank: str = "雀傑"
    mastery: dict = field(default_factory=lambda: {skill: BKT().p_init for skill in SKILLS})
    attempts: list = field(default_factory=list)

    def record(self, attempt: Attempt, model: BKT = BKT()) -> float:
        before = self.mastery[attempt.skill]
        # 檢核題沒有回饋，只更新估計、不給學習轉移
        learn = 0.0 if attempt.feedback == "check" else None
        self.mastery[attempt.skill] = model.update(before, attempt.acceptable, learn)
        self.attempts.append(asdict(attempt))
        return self.mastery[attempt.skill] - before

    def scaffold(self, skill: str) -> str:
        level = self.mastery[skill]
        return "full" if level < 0.55 else "hint" if level < 0.85 else "none"

    def recent(self, n: int = 20) -> list[dict]:
        return self.attempts[-n:]

    def streak(self, skill: str) -> int:
        count = 0
        for item in reversed(self.attempts):
            if item["skill"] != skill:
                continue
            if not item["acceptable"]:
                break
            count += 1
        return count

    def summary(self) -> dict:
        recent = self.recent()
        gaps = [item["q_gap"] for item in recent if not item["acceptable"]]
        categories = Counter(item["category"] for item in recent)
        mistakes = Counter(item["category"] for item in recent if not item["acceptable"])
        high_conf = sum(1 for item in recent if item["confidence"] >= 4 and not item["acceptable"])
        scores = [item["reason_score"] for item in recent if item["reason_score"] is not None]
        return {
            "learner_id": self.learner_id,
            "rank": self.rank,
            "mastery": dict(self.mastery),
            "scaffold": {skill: self.scaffold(skill) for skill in SKILLS},
            "attempts": len(self.attempts),
            "recent_acceptable_rate": round(sum(i["acceptable"] for i in recent) / len(recent), 3) if recent else None,
            "category_distribution": dict(categories),
            "mistake_distribution": dict(mistakes),
            "mistake_gap_median": round(statistics.median(gaps), 3) if gaps else None,
            "mistake_gap_max": round(max(gaps), 3) if gaps else None,
            "high_confidence_mistakes": high_conf,
            "reason_score_distribution": dict(Counter(scores)),
        }


def replay(attempts: list, model: BKT = BKT()) -> dict:
    """由作答紀錄重算掌握度。掌握度完全由作答紀錄決定，所以算出來和損毀前一致。"""
    mastery = {skill: model.p_init for skill in SKILLS}
    for item in attempts:
        mastery[item["skill"]] = model.update(mastery[item["skill"]], item["acceptable"],
                                              0.0 if item["feedback"] == "check" else None)
    return mastery


ATTEMPT_FIELDS = {f.name for f in fields(Attempt)}


def _attempt_ok(item) -> bool:
    return (isinstance(item, dict) and set(item) == ATTEMPT_FIELDS and item["skill"] in SKILLS
            and isinstance(item["acceptable"], bool) and isinstance(item["q_gap"], (int, float)))


class LearnerStore:
    """SQLite 儲存；path=":memory:" 用於測試與模擬。

    自修復：讀到損毀的資料時，原始內容先移到 agent_quarantine 保存（不刪除），再依序嘗試
    (1) 去掉壞掉的作答紀錄後重算掌握度；(2) 還原最近的快照；(3) 都不行才從頭開始。
    """
    SNAPSHOTS = 3

    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS agent_learners (id TEXT PRIMARY KEY, state TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS agent_snapshots "
                        "(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL, state TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS agent_quarantine "
                        "(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL, state TEXT, outcome TEXT)")
        self._cache: dict[str, LearnerState] = {}
        self.events: list[dict] = []

    @staticmethod
    def _load(raw: str) -> tuple[LearnerState, str | None]:
        """回傳（狀態, 修了什麼）；完全讀不懂就丟出例外。"""
        data = json.loads(raw)
        attempts = data["attempts"]
        good = [item for item in attempts if _attempt_ok(item)]
        if attempts and not good:
            raise ValueError("作答紀錄全部損毀")
        state = LearnerState(str(data["learner_id"]), data.get("rank") if data.get("rank") in RANKS else "雀傑",
                             attempts=good)
        state.mastery = replay(good)
        if len(good) != len(attempts):
            return state, f"移除 {len(attempts) - len(good)} 筆損毀紀錄並重算掌握度"
        return state, None if data.get("mastery") == state.mastery else "掌握度與作答紀錄不符，已重算"

    def get(self, learner_id: str, rank: str = "雀傑") -> LearnerState:
        if learner_id in self._cache:
            return self._cache[learner_id]
        row = self.db.execute("SELECT state FROM agent_learners WHERE id = ?", (learner_id,)).fetchone()
        state = self._recover(learner_id, row[0], rank) if row else LearnerState(learner_id, rank)
        self._cache[learner_id] = state
        return state

    def _recover(self, learner_id: str, raw: str, rank: str) -> LearnerState:
        try:
            state, outcome = self._load(raw)
        except (ValueError, KeyError, TypeError, AttributeError):
            state, outcome = LearnerState(learner_id, rank), "無法修復，從頭開始"
            for (snapshot,) in self.db.execute("SELECT state FROM agent_snapshots WHERE id = ? ORDER BY seq DESC", (learner_id,)):
                try:
                    state, _ = self._load(snapshot)
                    outcome = f"還原快照（{len(state.attempts)} 題）"
                    break
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
        if outcome:
            self.db.execute("INSERT INTO agent_quarantine (id, state, outcome) VALUES (?, ?, ?)", (learner_id, raw, outcome))
            self.events.append({"learner_id": learner_id, "outcome": outcome})
            self.save(state)
        return state

    def save(self, state: LearnerState) -> None:
        raw = json.dumps(asdict(state), ensure_ascii=False)
        with self.db:                               # 同一筆交易：主資料與快照一起成功或一起失敗
            self.db.execute("INSERT OR REPLACE INTO agent_learners (id, state) VALUES (?, ?)", (state.learner_id, raw))
            self.db.execute("INSERT INTO agent_snapshots (id, state) VALUES (?, ?)", (state.learner_id, raw))
            self.db.execute("DELETE FROM agent_snapshots WHERE id = ? AND seq NOT IN "
                            "(SELECT seq FROM agent_snapshots WHERE id = ? ORDER BY seq DESC LIMIT ?)",
                            (state.learner_id, state.learner_id, self.SNAPSHOTS))
