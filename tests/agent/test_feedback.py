"""錯誤回饋閉環與自動化評測的測試：新句型、覆蓋率、變異／蛻變測試、回報裁決、FailureLog、回歸門檻。"""
import copy
import json
import tempfile
from pathlib import Path

from riichi_tutor.agent.evals import suite as evals
from riichi_tutor.agent import claims, position as pos
from riichi_tutor.agent.backend import FixtureBackend
from riichi_tutor.agent.coach import Coach
from riichi_tutor.agent.feedback import FailureLog, adjudicate
from riichi_tutor.agent.evals.mutation import metamorphic_suite, mutation_suite, paraphrase, relabel, relabel_tile
from riichi_tutor.agent.evals.simulate import make_learners
from riichi_tutor.agent.subagents import FaultyModels, offline_explanation

BACKEND = FixtureBackend()
FLAG = BACKEND.get("deck-east-riichi")          # 東家立直，推薦打東；3s 是筋、2s 沒有保護


def wrong(text, chosen="3s", position=FLAG):
    return [v.claim.kind for v in claims.check(text, position, chosen)[1]]


def test_pairing_claims_catch_numbers_on_the_wrong_tile():
    order = pos.ranking(FLAG)
    q = {i["tile"]: i["q"] for i in order}
    assert not wrong(f"推薦打法是 東（Q {q['東']:.2f}）")
    assert wrong(f"推薦打法是 東（Q {q['3s']:.2f}）") == ["q_value"]          # 數字有出處，但配錯牌
    assert not wrong(f"- 第 1 名 東：Q {q['東']:.2f}")
    assert "rank_line" in wrong(f"- 第 1 名 3s：Q {q['東']:.2f}")
    gap = q["東"] - q["3s"]
    assert not wrong(f"差距 {gap:.2f}") and wrong(f"差距 {q['東']:.2f}") == ["gap"]
    second = order[1]
    assert not wrong(f"次佳是 {second['tile']}，差距 {q['東'] - second['q']:.2f}")


def test_diagnosis_and_context_claims():
    payload = pos.diagnose(FLAG, "3s", 4)
    assert not wrong(f"判定為{payload['severity']}，類型為{payload['category']}。")
    assert wrong("判定為大失誤") == ["severity"] and wrong("類型為牌效問題。") == ["category"]
    assert wrong(f"本題是 東2局第 {FLAG['turn_number'] + 2} 巡") == ["turn"]
    assert not wrong(f"本題是 東2局第 {FLAG['turn_number']} 巡")
    assert not wrong("你打出 東，與推薦打法相同", chosen="東") and wrong("你打出 3s，與推薦打法相同") == ["same_as_best"]


def test_protection_claims_both_directions():
    assert not wrong("2s 對立直者沒有現物或筋的保護")
    assert wrong("3s 對立直者沒有現物或筋的保護") == ["unprotected"]      # 3s 是筋
    assert wrong("東 對立直者沒有現物或筋的保護") == ["unprotected"]       # 東 是現物
    assert wrong("2s 明明是現物") == ["genbutsu"]                         # 學習者的語氣詞也抽得到


def test_coverage_reports_unchecked_factual_sentences():
    report = claims.coverage("### 攻守\n3s 是筋。\n5s 大概比較安全的牌，放銃也還好。\n從字牌中挑選。")
    assert report["factual_sentences"] == 2 and report["unchecked"] == ["5s 大概比較安全的牌，放銃也還好"]
    for position_id in BACKEND.ids()[:8]:
        position = BACKEND.get(position_id)
        for item in pos.ranking(position)[:3]:
            assert claims.coverage(offline_explanation(pos.diagnose(position, item["tile"], 4)))["rate"] == 1.0


def test_mutation_suite_kills_every_operator_without_false_positives():
    for reword in (False, True):
        report = mutation_suite(BACKEND, 2, limit=6, reword=reword)
        assert report["false_positive_rate"] == 0.0 and report["kill_rate"] == 1.0, report["survivor_examples"]
    assert paraphrase("打 3s 後 1 向聽") == "打出 3s 之後 1 向聽"


def test_metamorphic_suit_rotation():
    assert relabel_tile("赤5m") == "赤5p" and relabel_tile("9s") == "9m" and relabel_tile("東") == "東"
    mapped = relabel(FLAG)
    assert mapped["hand"][0] == "2p" and mapped["id"] == FLAG["id"]
    assert metamorphic_suite(BACKEND, limit=5)["violations"] == 0


def test_adjudicate_three_outcomes():
    payload = pos.diagnose(FLAG, "3s", 4)
    honest = offline_explanation(payload)
    assert adjudicate("2s 明明是現物", honest, FLAG, "3s")["status"] == "rejected"
    assert "立直者打過的牌" in adjudicate("2s 明明是現物", honest, FLAG, "3s")["reply"]
    broken = honest.replace("### 反思題", "推薦打法是 2s。\n### 反思題")
    verdict = adjudicate("推薦好像寫錯", broken, FLAG, "3s")
    assert verdict["status"] == "confirmed_error" and "東" in verdict["reply"]
    assert adjudicate("3s 是筋吧？", honest, FLAG, "3s")["status"] == "needs_review"   # 學習者說對，解說也沒錯
    assert adjudicate("看不懂", honest, FLAG, "3s")["status"] == "needs_review"


def test_coach_logs_violations_and_disputes():
    log = FailureLog()
    sim = make_learners(1, seed=4)[0]
    coach = Coach(models=FaultyModels(persistent=True, leak=False, seed=3), socratic_enabled=False, failures=log)
    records = [coach.step(sim.learner_id, lambda v, p, q: sim.answer(coach.backend.get(p.position_id), p)) for _ in range(8)]
    assert log.summary()["counts"].get("hook_violation", 0) > 0
    shown = next(r for r in records if r.explanation and r.payload)
    assert not claims.check(shown.explanation, coach.backend.get(shown.problem["position_id"]), shown.payload["chosen_tile"])[1]
    verdict = coach.dispute(shown, "我看不懂")
    assert verdict["status"] == "needs_review" and log.summary()["review_queue"] == 1
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "reg.json"
        first = log.export_regressions(path)
        assert first > 0 and log.export_regressions(path) == 0                  # 重複匯出不會重複加入
        cases = json.loads(path.read_text(encoding="utf-8"))
        assert all(c["signature"].startswith("hook_violation:") for c in cases)


def test_unchecked_sentences_go_to_review_queue():
    from riichi_tutor.agent.llm import LLMResponse, ScriptedLLM, text
    from riichi_tutor.agent.subagents import OfflineModels

    class Vague(OfflineModels):           # 模型加了一句驗證器不認得的事實句
        def explainer(self, payload, scaffold, rank, reason_note=""):
            base = offline_explanation(payload, scaffold, rank, reason_note)
            return ScriptedLLM(lambda s, m, t: LLMResponse([text(base + "\n5s 大概也算安全，放銃不太可能。")]))
    log = FailureLog()
    sim = make_learners(1, seed=2)[0]
    coach = Coach(models=Vague(), socratic_enabled=False, failures=log, seed=1)
    for _ in range(6):
        record = coach.step(sim.learner_id, lambda v, p, q: sim.answer(coach.backend.get(p.position_id), p))
    queued = [r for r in log.rows("needs_review") if r["note"] == "驗證器未涵蓋的事實句"]
    assert queued and any("5s 大概也算安全" in p for p in queued[0]["problems"])


def test_regression_bank_is_still_caught():
    report = evals.regression_suite(BACKEND)
    assert report["cases"] >= 30 and report["catch_rate"] == 1.0, report["misses"]
    kinds = {c["signature"] for c in json.loads((evals.DATA / "regressions.json").read_text(encoding="utf-8"))}
    assert any(k.startswith("confirmed_error:mutation:") for k in kinds)


def test_paired_bootstrap():
    same = evals.paired_bootstrap([0.1] * 20, [0.1] * 20)
    assert same["mean_diff"] == 0 and same["ci95"] == [0, 0]
    better = evals.paired_bootstrap([0.3 + i * 0.001 for i in range(30)], [0.1] * 30)
    assert better["ci95"][0] > 0.15


def test_gate_flags_invariants_and_regressions():
    report = {
        "explanations": {"honest": {"verify": True, "wrong_explanation_shown_rate": 0.0, "claim_coverage": 1.0}},
        "leaks": {"leaky": {"leaks_shown_rate": 0.0}},
        "verifier": {k: {"false_positive_rate": 0.0, "kill_rate": 1.0, "survivor_examples": {}} for k in ("mutation", "mutation_reworded")}
        | {"metamorphic": {"violations": 0, "examples": []}},
        "regressions": {"catch_rate": 1.0, "misses": []},
        "grader": {"cohen_kappa": 0.87}, "feedback": {"accuracy": 1.0},
        "simulation": [{"planner": "random", "learners": 8, "items": 20, "theta_gain": 0.2}],
    }
    assert evals.gate(report, copy.deepcopy(report)) == []
    worse = copy.deepcopy(report)
    worse["explanations"]["honest"]["wrong_explanation_shown_rate"] = 0.01
    worse["verifier"]["mutation"]["kill_rate"] = 0.9
    worse["simulation"][0]["theta_gain"] = 0.1
    fails = evals.gate(worse, report)
    assert any("不變量" in f for f in fails) and any("變異攔截率" in f for f in fails) and any("漏網" in f for f in fails) and any("模擬提升" in f for f in fails)
