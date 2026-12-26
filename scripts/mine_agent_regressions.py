"""把 FailureLog 裡的錯誤匯出成回歸集（src/riichi_tutor/agent/bank/regressions.json）。

  python3 scripts/mine_agent_regressions.py [--db 線上的 failures.db]

給 --db 時匯出線上紀錄；不給時用故障注入模型跑一輪練習，產生種子回歸集。
同一種錯誤最多留兩筆，已在回歸集裡的不重複加入。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from riichi_tutor.agent.coach import Coach  # noqa: E402
from riichi_tutor.agent.feedback import FailureLog  # noqa: E402
from riichi_tutor.agent.evals.simulate import make_learners  # noqa: E402
from riichi_tutor.agent.subagents import FaultyModels  # noqa: E402

OUT = ROOT / "src" / "riichi_tutor" / "agent" / "bank" / "regressions.json"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args()
    log = FailureLog(args.db) if args.db else FailureLog()
    if not args.db:
        for index, sim in enumerate(make_learners(6, seed=11)):
            coach = Coach(models=FaultyModels(persistent=True, leak=False, seed=100 + index), seed=index,
                          socratic_enabled=False, failures=log)
            for _ in range(25):
                record = coach.step(sim.learner_id, lambda view, problem, q: sim.answer(coach.backend.get(problem.position_id), problem))
                sim.learn(record, True)
    added = log.export_regressions(args.out)
    added += add_mutation_cases(Path(args.out))
    print(f"{log.summary()}\n新增 {added} 筆回歸案例 → {args.out}")
    return added


# 變異測試第一次跑時找到、後來補上的驗證器漏洞：每類留兩筆，確保不會退回去
FIXED_GAPS = ("q_swap", "rank_swap", "gap", "severity", "category", "comparison", "turn", "protection", "same_as_best", "label_swap", "played")


def add_mutation_cases(path: Path) -> int:
    import json
    import random
    from riichi_tutor.agent import position as pos
    from riichi_tutor.agent.backend import FixtureBackend
    from riichi_tutor.agent.evals.mutation import OPERATORS
    from riichi_tutor.agent.subagents import offline_explanation
    cases = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    have = {c["signature"] for c in cases}
    backend, rng, added = FixtureBackend(), random.Random(5), 0
    for name in FIXED_GAPS:
        signature = f"confirmed_error:mutation:{name}"
        made = sum(c["signature"] == signature for c in cases)
        for position_id in backend.ids():
            if made >= 2:
                break
            position = backend.get(position_id)
            chosen = pos.ranking(position)[0 if name == "same_as_best" else 1]["tile"]
            payload = pos.diagnose(position, chosen, 4)
            mutant = OPERATORS[name](offline_explanation(payload), payload, rng)
            if mutant:
                cases.append({"signature": signature, "kind": "confirmed_error", "position_id": position_id,
                              "chosen": chosen, "scaffold": "full", "text": mutant, "problems": [f"驗證器漏洞：{name}"]})
                made += 1
                added += 1
    path.write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    return added


if __name__ == "__main__":
    main()
