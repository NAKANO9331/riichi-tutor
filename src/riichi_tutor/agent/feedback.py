"""錯誤回饋閉環：把線上發生的錯誤變成下一版的回歸測試。

    模型輸出 ──hook 擋下──▶ FailureLog（hook_violation）
    學習者按「這解說有錯」──▶ 重新驗證 ──▶ 解說真的錯：confirmed_error（驗證器有漏洞，最高優先）
                                       ├─ 學習者的說法錯：rejected，回覆計算出的正確值
                                       └─ 無法自動判斷：needs_review，進人工審核佇列
    FailureLog ──export_regressions()──▶ bank/regressions.json ──evals.regression_suite──▶ 每次改動都要重跑

驗證器漏掉的錯（confirmed_error）補好句型後，這筆案例會永久留在回歸集裡，確保同樣的錯不會再溜過去。
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path

from . import claims as claim_check
from . import tiles

KINDS = ("hook_violation", "confirmed_error", "rejected", "needs_review")


class FailureLog:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS agent_failures (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL, kind TEXT, agent TEXT, position_id TEXT,
            chosen TEXT, scaffold TEXT, text TEXT, problems TEXT, note TEXT, reviewed INTEGER DEFAULT 0)""")

    def add(self, kind: str, position_id: str, chosen: str | None, text: str, problems=(), agent: str = "explainer",
            scaffold: str = "full", note: str = "") -> int:
        assert kind in KINDS, kind
        cursor = self.db.execute(
            "INSERT INTO agent_failures (created, kind, agent, position_id, chosen, scaffold, text, problems, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (time.time(), kind, agent, position_id, chosen, scaffold, text, json.dumps(list(problems), ensure_ascii=False), note))
        self.db.commit()
        return cursor.lastrowid

    def rows(self, kind: str | None = None) -> list[dict]:
        query = "SELECT id, kind, agent, position_id, chosen, scaffold, text, problems, note, reviewed FROM agent_failures"
        rows = self.db.execute(query + (" WHERE kind = ?" if kind else "") + " ORDER BY id", (kind,) if kind else ()).fetchall()
        keys = ("id", "kind", "agent", "position_id", "chosen", "scaffold", "text", "problems", "note", "reviewed")
        return [dict(zip(keys, row), problems=json.loads(row[7])) for row in rows]

    def summary(self) -> dict:
        counts = dict(self.db.execute("SELECT kind, COUNT(*) FROM agent_failures GROUP BY kind").fetchall())
        problem_types: dict[str, int] = {}
        for row in self.rows("hook_violation"):
            for problem in row["problems"]:
                key = problem.split("]")[0].strip("[") if problem.startswith("[") else "other"
                problem_types[key] = problem_types.get(key, 0) + 1
        return {"counts": counts, "violations_by_hook": problem_types,
                "review_queue": counts.get("needs_review", 0) + counts.get("confirmed_error", 0)}

    def export_regressions(self, path: str | Path, limit_per_signature: int = 2) -> int:
        """匯出回歸案例：同一種錯誤（hook＋說法類型）最多留幾筆，避免回歸集被同類案例灌爆。"""
        path = Path(path)
        existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        seen: dict[str, int] = {}
        for case in existing:
            seen[case["signature"]] = seen.get(case["signature"], 0) + 1
        added = 0
        for row in self.rows():
            if row["kind"] not in ("hook_violation", "confirmed_error") or row["agent"] != "explainer":
                continue
            signature = row["kind"] + ":" + "|".join(sorted({_shape(p) for p in row["problems"]}))
            if seen.get(signature, 0) >= limit_per_signature:
                continue
            if any(c["text"] == row["text"] for c in existing):
                continue
            seen[signature] = seen.get(signature, 0) + 1
            existing.append({"signature": signature, "kind": row["kind"], "position_id": row["position_id"],
                             "chosen": row["chosen"], "scaffold": row["scaffold"], "text": row["text"],
                             "problems": row["problems"]})
            added += 1
        path.write_text(json.dumps(existing, ensure_ascii=False, indent=1), encoding="utf-8")
        return added


def _shape(problem: str) -> str:
    """錯誤的「句型」：把牌和數字抽掉，同一種錯只看一次（例如「T 是現物」「數字 N% 不在工具結果」）。"""
    shape = re.sub(claim_check.TILE, "T", problem.split("與計算結果")[0])
    return re.sub(r"[-−]?\d+(?:\.\d+)?", "N", shape)[:40]


def adjudicate(message: str, explanation: str, position: dict, chosen: str | None) -> dict:
    """學習者回報「解說有錯」時，用同一套計算重新驗證解說與學習者的說法。"""
    _, wrong_in_explanation = claim_check.check(explanation, position, chosen)
    if wrong_in_explanation:
        facts = [v.message() for v in wrong_in_explanation]
        return {"status": "confirmed_error", "evidence": facts,
                "reply": "你說得對，解說有錯，已經記錄下來：" + "；".join(facts) + "。"}
    learner = claim_check.verify(claim_check.extract(message), position, chosen)
    wrong = [v for v in learner if not v.ok]
    if wrong:
        facts = [f"「{v.claim.text}」→ 實際：{v.expected}" for v in wrong]
        return {"status": "rejected", "evidence": facts,
                "reply": "重新計算後，解說沒有錯：" + "；".join(facts) + "。" + _hint(wrong[0], position)}
    if learner:
        return {"status": "needs_review", "evidence": [v.claim.text for v in learner],
                "reply": "你的說法經計算是正確的，解說也沒有與它矛盾；可能是解說漏講了重點，已經記錄下來。"}
    return {"status": "needs_review", "evidence": [],
            "reply": "這個問題沒辦法自動判斷，已經記錄下來供之後檢查。"}


def _hint(verdict, position) -> str:
    if verdict.claim.kind in ("genbutsu", "suji", "unprotected") and verdict.claim.tile:
        river = [tiles.base(d["tile"]) for p in position["players"] if p.get("riichi") for d in p["river"]]
        return f"（立直者打過的牌：{' '.join(river)}。現物是這些牌本身，筋是與它們相差三的同色牌。）"
    return ""
