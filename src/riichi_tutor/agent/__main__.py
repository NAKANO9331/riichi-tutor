"""終端機示範：python3 -m riichi_tutor.agent [--auto 5] [--live] [--trace]

--auto N  由模擬學習者自動作答 N 題（不加則互動作答）
--live    使用真正的模型（由 COACH_MODEL 指定，例如 openai:gpt-6-luna；未設定時用 Gemini）
--trace   印出每題 agent 的決策紀錄（模型回合、工具呼叫、違規與 fallback）
--state DIR  把學習者資料、錯誤紀錄與進化版本存到 DIR，並啟用自進化（預設只存在記憶體、不進化）

自進化的管理（都要搭配 --state）：
--status              目前版本、學會的句型、等待核准的提案
--propose             用模擬學習者找更好的出題參數，只產生提案
--approve ID --by 名字  核准提案。出題參數會影響學習者，不會自動採用
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import position as pos
from .backend import FixtureBackend
from .coach import Answer, Coach
from .subagents import LiveModels, OfflineModels


def show(view: dict, question: str) -> None:
    print(f"\n=== {view['round']} 第 {view['turn_number']} 巡（{view['stage']}）  寶牌指示牌：{'、'.join(view.get('dora_indicators') or [])}")
    for player in view["players"][1:]:
        river = " ".join(item["tile"] + ("*" if item.get("riichi_discard") else "") for item in player["river"])
        print(f"  {player['seat']}家{'（立直）' if player['riichi'] else ''}：{river}")
    print(f"  你的手牌：{' '.join(view['hand'])}")
    print(question)


def ask(view, problem, question) -> Answer:
    show(view, question)
    if problem.kind == "reverse":
        picks = input("選出所有符合的牌（以空白分隔）：").split()
        return Answer(picks=picks, confidence=3)
    tile = input(f"打哪張？（{' '.join(view['candidates'])}）：").strip()
    confidence = int(input("信心 1–5：").strip() or 3)
    reason = input("一句話說明理由：").strip()
    return Answer(tile=tile, confidence=confidence, reason=reason)


def status(evolution) -> None:
    genome = evolution.genome
    print(f"版本 {genome['version']}（{genome['change']}）  harness {genome['harness']}  出題 {genome['planner']}")
    for item in genome["rules"]:
        print(f"  句型：{item['template']} → {'非 ' if item['negated'] else ''}{item['kind']}  {item['stats']}")
    for kind in genome["lessons"]:
        print(f"  提醒：{kind}")
    for event in evolution.store.events:
        print(f"  自修復：{event}")
    for proposal in evolution.proposals:
        print(f"  提案 {proposal['id']}：{proposal['planner']}  {proposal['evidence']}  {proposal['status']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--auto", type=int, default=0)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--state", metavar="DIR")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--propose", action="store_true")
    parser.add_argument("--approve", type=int, metavar="ID")
    parser.add_argument("--by", default="")
    args = parser.parse_args()
    evolution, extra = None, {}
    if args.state:
        from .evolve import Evolution
        from .feedback import FailureLog
        from .genome import GenomeStore
        from .learner import LearnerStore
        folder = Path(args.state)
        folder.mkdir(parents=True, exist_ok=True)
        # 只啟用學新句型；提醒與參數的 A/B 需要大量模型呼叫，--live 時不自動進行
        evolution = Evolution(FixtureBackend(), GenomeStore(folder / "genomes"))
        extra = {"store": LearnerStore(str(folder / "learners.db")), "failures": FailureLog(str(folder / "failures.db")),
                 "evolution": evolution}
    if args.status or args.propose or args.approve is not None:
        if not evolution:
            parser.error("--status／--propose／--approve 需要 --state")
        if args.propose:
            from .evals.simulate import run_cohort
            found = evolution.propose_planner(lambda params, seed: run_cohort("bandit", 20, 30, seed=seed, planner_params=params)["gains"])
            print("已產生提案" if found else "沒有找到顯著更好的參數")
        if args.approve is not None:
            try:
                evolution.approve(args.approve, args.by)
            except ValueError as error:
                raise SystemExit(str(error)) from error
        status(evolution)
        return
    if args.live:
        from .. import models as providers
        if not providers.key():
            raise SystemExit(f"--live 需要設定 {providers.KEYS[providers.spec()[0]]}")
        from .llm import make_llm
        from .repair import CircuitBreaker
        models = LiveModels(CircuitBreaker(make_llm(max_retries=1)))
    else:
        models = OfflineModels()
    coach = Coach(models=models, seed=args.seed, **extra)
    if args.auto:
        from .evals.simulate import make_learners
        sim = make_learners(1, args.seed)[0]
        answer_fn = lambda view, problem, q: sim.answer(coach.backend.get(problem.position_id), problem)  # noqa: E731
    else:
        answer_fn = ask
    for _ in range(args.auto or 10 ** 9):
        record = coach.step("cli", answer_fn)
        if args.auto:
            show(pos.public_view(coach.backend.get(record.problem["position_id"])), record.question)
            print(f"→ 作答：{record.answer['tile'] or record.answer['picks']}（信心 {record.answer['confidence']}）"
                  f"  理由：{record.answer['reason']}")
        print(f"\n[規劃] {record.plan['reason']}；回饋層級 {record.feedback}")
        print(record.explanation or "（無 AI 檢核題：這題不給回饋）")
        if args.trace:
            for event in record.trace:
                print("   ·", json.dumps(event, ensure_ascii=False)[:200])
        if not args.auto and input("\n繼續？（Enter 繼續，q 離開）").strip().lower() == "q":
            break
    print("\n學習者摘要：", json.dumps(coach.store.get("cli").summary(), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
