"""教練流程：學習者模型、出題規劃、各角色、完整一題、模擬學習者、MCP server 與評測。"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from riichi_tutor.agent.evals import suite as evals
from riichi_tutor.agent import claims, position as pos, subagents as S
from riichi_tutor.agent.backend import FixtureBackend
from riichi_tutor.agent.coach import Answer, Coach
from riichi_tutor.agent.hooks import AnswerLeakGuard, HookContext
from riichi_tutor.agent.learner import BKT, Attempt, LearnerState, LearnerStore
from riichi_tutor.agent.planner import CHECK_EVERY, MIN_SAMPLES, BanditPlanner, WeakestPlanner
from riichi_tutor.agent.evals.simulate import run_cohort
from riichi_tutor.agent.tools import FactLedger, build_tools

ROOT = Path(__file__).resolve().parents[2]
BACKEND = FixtureBackend()
FLAG = BACKEND.get("deck-east-riichi")


def attempt(skill, ok, gap=1.0, category="牌效問題", kind="normal", confidence=3):
    return Attempt("x", skill, kind, category, gap, ok, confidence, 1, "full")


def test_bkt_moves_toward_evidence():
    model = BKT()
    assert model.update(0.3, True) > 0.3 > model.update(0.3, False, learn=0.0)
    assert model.update(0.3, True, learn=0.0) < model.update(0.3, True)


def test_summary_reports_distribution_not_only_mean():
    state = LearnerState("u")
    for gap in (0.6, 0.7, 2.9):
        state.record(attempt("攻守", False, gap, "防守失誤", confidence=5))
    state.record(attempt("牌效", True, 0.0, "選擇良好"))
    summary = state.summary()
    assert summary["mistake_distribution"] == {"防守失誤": 3}
    assert summary["mistake_gap_median"] == 0.7 and summary["mistake_gap_max"] == 2.9
    assert summary["high_confidence_mistakes"] == 3


def test_store_round_trip():
    path = os.path.join(tempfile.mkdtemp(), "agent.sqlite3")
    store = LearnerStore(path)
    state = store.get("u", "雀士")
    state.record(attempt("牌效", True))
    store.save(state)
    again = LearnerStore(path).get("u")
    assert again.rank == "雀士" and len(again.attempts) == 1 and again.mastery == state.mastery


def test_planner_rules():
    state = LearnerState("u")
    planner = WeakestPlanner()
    assert planner.next(state).skill == "牌效" and "樣本不足" in planner.next(state).reason
    for skill in ("牌效", "攻守", "場況"):
        for _ in range(MIN_SAMPLES):
            state.record(attempt(skill, skill != "攻守", category="防守失誤" if skill == "攻守" else "選擇良好"))
    while (len(state.attempts) + 1) % CHECK_EVERY:
        plan = planner.next(state)
        assert plan.feedback != "check"
        state.record(attempt(plan.skill, False))
    assert planner.next(state).feedback == "check"
    # 連續答對後插入反例題
    streak = LearnerState("s")
    for skill in ("牌效", "攻守", "場況"):
        for _ in range(MIN_SAMPLES + 1):
            streak.record(attempt(skill, True))
    assert (len(streak.attempts) + 1) % CHECK_EVERY       # 下一題不是檢核題
    plan = WeakestPlanner().next(streak)
    assert plan.kind == "counterexample"


def test_bandit_rewards_shift_choices():
    planner = BanditPlanner(seed=1)
    for _ in range(30):
        planner.reward("攻守", 0.2)
        planner.reward("牌效", 0.0)
    state = LearnerState("u")
    picks = [planner.choose_skill(state)[0] for _ in range(50)]
    assert picks.count("攻守") > picks.count("牌效")


def test_grader_agreement_on_labeled_reasons():
    report = evals.grader_suite(BACKEND)
    assert report["accuracy"] >= 0.85 and report["cohen_kappa"] >= 0.75
    grade = S.grade_reason("5s 是現物所以安全，而且保留了兩面搭子", FLAG, "5s")
    assert grade.score == 1 and grade.wrong_claims


def test_reverse_problem_scoring():
    assert S.score_reverse(["東"], ["東"])["exact"]
    result = S.score_reverse(["東", "5s"], ["東", "9p"])
    assert result["missed"] == ["9p"] and result["wrong"] == ["5s"] and not result["exact"]


def test_offline_explanations_always_pass_hooks():
    tools = build_tools(BACKEND)
    for position_id in BACKEND.ids()[:12]:
        position = BACKEND.get(position_id)
        for item in pos.ranking(position)[:3]:
            for scaffold in ("full", "hint", "none"):
                payload = pos.diagnose(position, item["tile"], 4)
                loop = S.explainer(S.OfflineModels().explainer(payload, scaffold, "雀士"), tools, payload, scaffold)
                result = loop.run(S.explainer_prompt(payload, scaffold, "雀士"), S.context_for(payload, position))
                assert result.passed and not result.fallback, (position_id, item["tile"], scaffold, result.violations)


def test_faulty_explainer_is_caught_and_never_shown():
    tools = build_tools(BACKEND)
    payload = pos.diagnose(FLAG, "5s", 4)
    for persistent in (False, True):
        for seed in range(6):
            llm = S.FaultyModels(persistent=persistent, leak=False, seed=seed).explainer(payload, "full", "雀傑")
            result = S.explainer(llm, tools, payload, "full").run(S.explainer_prompt(payload, "full", "雀傑"),
                                                                  S.context_for(payload, FLAG))
            assert result.passed
            assert not claims.check(result.text, FLAG, "5s")[1]
            injected = llm.policy.injected[0]
            if claims.check(injected, FLAG, "5s")[1]:
                assert result.revisions >= 1
            if persistent and claims.check(injected, FLAG, "5s")[1]:
                assert result.fallback or result.edits          # 自動修正或退回範本


def test_socratic_never_leaks_answer():
    tools = build_tools(BACKEND)
    for models in (S.OfflineModels(), S.FaultyModels(leak=True)):
        loop = S.socratic(models.socratic(FLAG), tools, "東")
        result = loop.run(S.socratic_prompt(FLAG), HookContext(ledger=FactLedger(), position=FLAG))
        assert not AnswerLeakGuard("東").check_output(result.text, None)
    assert "東" not in S.socratic_prompt(FLAG).replace("deck-east-riichi", "")


def test_coach_full_step_and_check_item():
    coach = Coach(seed=3)
    records = [coach.step("u", lambda view, problem, q: Answer(
        tile=view["candidates"][0], picks=(problem.answers or [])[:1], confidence=4, reason="打 東 後 1 向聽"))
        for _ in range(CHECK_EVERY)]
    assert records[-1].feedback == "check" and records[-1].explanation == ""
    for record in records[:-1]:
        assert record.explanation and record.explanation_passed
    summary = coach.store.get("u").summary()
    assert summary["attempts"] == CHECK_EVERY and set(summary["mastery"]) == {"牌效", "攻守", "場況"}


def test_coach_reverse_problem_flow():
    coach = Coach(seed=0)
    from riichi_tutor.agent.planner import Plan
    plan = Plan("攻守", "reverse", "full", "test")
    problem = coach.setter.make(plan)
    assert problem.kind == "reverse" and problem.answers
    record = coach.respond("r", plan, problem, Answer(picks=problem.answers + ["5s"]))
    assert not record.acceptable and "錯選" in record.explanation
    record = coach.respond("r", plan, problem, Answer(picks=list(problem.answers)))
    assert record.acceptable and "完全正確" in record.explanation


def test_simulation_shows_value_of_verification():
    faulty = lambda: S.FaultyModels(persistent=True, leak=False, seed=4)  # noqa: E731
    on = run_cohort("weakest", 4, 15, seed=2, models=faulty(), verify=True)
    off = run_cohort("weakest", 4, 15, seed=2, models=faulty(), verify=False)
    assert on["wrong_explanations_shown"] == 0 < off["wrong_explanations_shown"]
    assert on["theta_gain"] > off["theta_gain"]
    assert 0 <= on["post_test_acceptable_rate"] <= 1


def test_mcp_server_over_stdio():
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "safety_facts", "arguments": {"position_id": "deck-east-riichi", "tile": "東"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "tile_efficiency", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 5, "method": "nope"},
    ]
    output = subprocess.run([sys.executable, "-m", "riichi_tutor.agent.mcp_server"], cwd=ROOT, text=True,
                            input="\n".join(json.dumps(r) for r in requests) + "\n", capture_output=True, timeout=60,
                            env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
    replies = [json.loads(line) for line in output.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4, 5]          # notification 不回覆
    assert replies[0]["result"]["capabilities"]["tools"] is not None
    assert {t["name"] for t in replies[1]["result"]["tools"]} >= {"analyze_discards", "safety_facts", "load_skill"}
    facts = json.loads(replies[2]["result"]["content"][0]["text"])
    assert facts["against"][0]["genbutsu"] is True and not replies[2]["result"]["isError"]
    assert replies[3]["result"]["isError"] and replies[4]["error"]["code"] == -32601


def test_eval_report_quick():
    report = evals.run(quick=True)
    e = report["explanations"]
    assert e["honest"]["wrong_explanation_shown_rate"] == 0 and e["honest"]["fallback_rate"] == 0
    assert e["faulty_once"]["wrong_explanation_shown_rate"] == 0 and e["faulty_once"]["hook_catch_rate"] == 1.0
    assert e["faulty_no_verify"]["wrong_explanation_shown_rate"] > 0.5
    assert report["leaks"]["leaky"]["leaks_shown_rate"] == 0
    assert report["caching"]["prefix_identical_across_questions"]
    assert "| bandit |" in evals.markdown(report)
