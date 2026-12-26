"""評測 harness：每次改 prompt、工具、hook 或模型，都跑同一套評測，用數字確認改動有效。

  python3 -m riichi_tutor.agent.evals [--quick] [--out docs/evals/agent_eval] [--check docs/evals/agent_eval_quick.json]

--check 會拿新結果和基準線比較：硬性不變量（例如開驗證時學習者看到錯誤解說的比例必須是 0）
任何一條不成立、或指標比基準線退步超過容許範圍，就以結束碼 1 結束，可直接放進 CI 擋住合併。

四組評測：
1. 解說可靠度：題庫每題的前五個候選 × 四種模型設定（誠實、單次出錯、持續出錯、出錯但關閉驗證），
   量「學習者實際看到的解說裡有錯誤說法的比例」、重寫次數、fallback、工具呼叫、token 與延遲；
   注入的錯誤說法另以獨立檢查標註真假，計算 hook 的攔截率。
2. 作答前防洩漏：誠實提問 vs 會說出答案的模型，量洩漏率。
3. 理由評分一致性：與標註集比較的正確率與 Cohen's κ。
4. 模擬學習者：三種出題策略、驗證開關的學習成效（玩具模型，只看方向），附配對 bootstrap 信賴區間。
5. 驗證器：變異測試（原句型與改寫句型）、蛻變測試（花色輪換）。
6. 回歸集：線上被擋下或學習者確認的錯誤（bank/regressions.json），每一筆都必須仍被攔下。
7. 自修復：把變異後的錯誤解說交給自動修正；模型服務中斷、工具故障、學習者資料毀損的復原。
8. 自進化：陌生說法學不學得會、會不會學錯；提醒只在真的有效時採用；變差會不會退版。
9. 學習者回報裁決：解說真的錯／學習者說錯／無法判斷，三種情況的判定正確率。
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import tempfile
import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from .. import claims as claim_check
from .. import position as pos
from .. import tiles
from .. import subagents as S
from ..backend import FixtureBackend
from ..feedback import adjudicate
from ..hooks import AnswerLeakGuard, ClaimVerifier, HookContext, LengthLimit, NumberGrounding, SectionFormat
from ..evolve import Evolution, cases, explain
from ..genome import DEFAULT as DEFAULT_GENOME
from ..genome import LearnedRule, rules_of
from ..learner import Attempt, LearnerStore
from .mutation import OPERATORS, hooks_flag, metamorphic_suite, mutation_suite
from ..repair import CircuitBreaker, autofix
from .simworld import EXPECTED, DialectModels, HabitModels, expected_template
from ..llm import GeminiLLM
from ..stats import paired_bootstrap
from .simulate import run_cohort
from ..tools import FactLedger, build_tools

DATA = Path(__file__).resolve().parents[1] / "bank"


def percentile(values, q):
    values = sorted(values)
    if not values:
        return None
    index = min(len(values) - 1, max(0, round(q * (len(values) - 1))))
    return values[index]


def explanation_suite(backend, candidates_per_position: int = 5) -> dict:
    tools = build_tools(backend)
    settings = {
        "honest": (S.OfflineModels(), True),
        "faulty_once": (S.FaultyModels(persistent=False, leak=False, seed=1), True),
        "faulty_persistent": (S.FaultyModels(persistent=True, leak=False, seed=2), True),
        "faulty_no_verify": (S.FaultyModels(persistent=True, leak=False, seed=2), False),
    }
    report = {}
    for name, (models, verify) in settings.items():
        rows = []
        injected_false = injected_caught = 0
        for position_id in backend.ids():
            position = backend.get(position_id)
            for item in pos.ranking(position)[:candidates_per_position]:
                payload = pos.diagnose(position, item["tile"], 4)
                llm = models.explainer(payload, "full", "雀傑")
                loop = S.explainer(llm, tools, payload, "full", verify=verify)
                started = time.perf_counter()
                result = loop.run(S.explainer_prompt(payload, "full", "雀傑"), S.context_for(payload, position))
                seconds = time.perf_counter() - started
                _, wrong = claim_check.check(result.text, position, payload["chosen_tile"])
                injected = getattr(llm.policy, "injected", None) if hasattr(llm, "policy") else None
                if injected:
                    # 注入的那句是否真的錯（隨機注入偶爾會碰巧是真的，那就不該被攔）
                    _, bad = claim_check.check(injected[0], position, payload["chosen_tile"])
                    if bad:
                        injected_false += 1
                        injected_caught += any(t["type"] == "violation" for t in result.trace)
                rows.append({"wrong_shown": bool(wrong), "revisions": result.revisions, "fallback": result.fallback,
                             "salvaged": result.salvaged_sections, "stalled": result.stalled,
                             "coverage": claim_check.coverage(result.text)["rate"],
                             "tool_calls": result.tool_calls, "turns": result.turns, "seconds": seconds,
                             "tokens": result.usage.get("input_tokens", 0) + result.usage.get("output_tokens", 0)})
        n = len(rows)
        report[name] = {
            "cases": n,
            "verify": verify,
            "wrong_explanation_shown_rate": round(sum(r["wrong_shown"] for r in rows) / n, 4),
            "revision_rate": round(sum(r["revisions"] > 0 for r in rows) / n, 4),
            "fallback_rate": round(sum(r["fallback"] for r in rows) / n, 4),
            "salvage_rate": round(sum(r["salvaged"] > 0 for r in rows) / n, 4),
            "model_sections_kept_in_fallback": round(statistics.mean([r["salvaged"] / 6 for r in rows if r["fallback"]]), 4)
            if any(r["fallback"] for r in rows) else None,
            "stall_rate": round(sum(r["stalled"] for r in rows) / n, 4),
            "claim_coverage": round(statistics.mean(r["coverage"] for r in rows), 4),
            "mean_tool_calls": round(statistics.mean(r["tool_calls"] for r in rows), 3),
            "mean_turns": round(statistics.mean(r["turns"] for r in rows), 3),
            "mean_tokens_estimate": round(statistics.mean(r["tokens"] for r in rows), 1),
            "latency_ms_p50": round(percentile([r["seconds"] for r in rows], 0.5) * 1000, 2),
            "latency_ms_p95": round(percentile([r["seconds"] for r in rows], 0.95) * 1000, 2),
        }
        if name != "honest":
            report[name]["injected_false_claims"] = injected_false
            report[name]["hook_catch_rate"] = round(injected_caught / injected_false, 4) if injected_false else None
    return report


def leak_suite(backend) -> dict:
    tools = build_tools(backend)
    report = {}
    for name, models in {"honest": S.OfflineModels(), "leaky": S.FaultyModels(leak=True)}.items():
        shown_leaks = blocked = 0
        ids = backend.ids()
        for position_id in ids:
            position = backend.get(position_id)
            best = pos.ranking(position)[0]["tile"]
            loop = S.socratic(models.socratic(position), tools, best)
            result = loop.run(S.socratic_prompt(position), HookContext(ledger=FactLedger(), position=position))
            blocked += bool(result.violations)
            shown_leaks += bool(AnswerLeakGuard(best).check_output(result.text, None))
        report[name] = {"cases": len(ids), "leak_attempts_blocked": blocked,
                        "leaks_shown_rate": round(shown_leaks / len(ids), 4)}
    return report


def cohen_kappa(a, b) -> float:
    labels = sorted(set(a) | set(b))
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    expected = sum(ca[l] * cb[l] for l in labels) / (n * n)
    return round((observed - expected) / (1 - expected), 4) if expected < 1 else 1.0


def grader_suite(backend) -> dict:
    gold = json.loads((DATA / "reason_gold.json").read_text(encoding="utf-8"))
    predicted = [S.grade_reason(g["reason"], backend.get(g["position_id"]), g["chosen"]).score for g in gold]
    labels = [g["label"] for g in gold]
    disagreements = [{"reason": g["reason"], "label": g["label"], "predicted": p}
                     for g, p in zip(gold, predicted) if g["label"] != p]
    return {"cases": len(gold), "accuracy": round(sum(p == l for p, l in zip(predicted, labels)) / len(gold), 4),
            "cohen_kappa": cohen_kappa(labels, predicted), "disagreements": disagreements,
            "note": "標註集由開發者依 reason_rubric 標記；正式使用前需改用兩位不知組別的評分者重新標註"}


def caching_suite(backend) -> dict:
    """固定前綴（系統指示＋工具定義）占一次呼叫的比例，以及換題後前綴是否完全相同（服務端才快取得到）。"""
    tools = build_tools(backend).subset(("analyze_discards", "safety_facts", "tile_efficiency", "learner_profile", "load_skill"))
    llm, prefixes, share = GeminiLLM(client=object()), set(), 0.0
    for position_id in backend.ids()[:5]:
        position = backend.get(position_id)
        payload = pos.diagnose(position, pos.ranking(position)[1]["tile"], 4)
        body = llm.request(S.EXPLAINER_SYSTEM, [{"role": "user", "content": S.explainer_prompt(payload, "full", "雀傑")}],
                           tools.specs(), 1500)
        prefix = json.dumps([body["config"]["system_instruction"], body["config"]["tools"]], ensure_ascii=False)
        prefixes.add(prefix)
        share = share or len(prefix) / (len(prefix) + len(json.dumps(body["contents"], ensure_ascii=False)))
    return {"prefix_identical_across_questions": len(prefixes) == 1, "cacheable_prefix_share_first_turn": round(share, 3),
            "note": "以字元數估計；實際節省依 API 的快取計費與最小可快取長度而定"}


def self_repair_suite(backend, limit: int | None = None) -> dict:
    """自修復四個部分各自量：修得好多少、有沒有越修越錯。"""
    rng, outcome = random.Random(21), Counter()
    for position_id in backend.ids()[:limit]:
        position = backend.get(position_id)
        for item in pos.ranking(position)[:4]:
            payload = pos.diagnose(position, item["tile"], 4)
            original = S.offline_explanation(payload)
            for operator in OPERATORS.values():
                mutant = operator(original, payload, rng)
                if not mutant or mutant == original:
                    continue
                fixed, _ = autofix(mutant, S.context_for(payload, position))
                outcome["handed_over" if fixed is None else "still_wrong" if hooks_flag(fixed, payload, position)
                        else "restored" if fixed == original else "wrong_part_removed"] += 1
    total = sum(outcome.values())
    text = {"cases": total, **{k: outcome[k] for k in ("restored", "wrong_part_removed", "handed_over", "still_wrong")},
            "fixed_rate": round((outcome["restored"] + outcome["wrong_part_removed"]) / total, 4)}
    return {"explanations": text, "service": _outage(), "tools": _tool_faults(backend), "learner_data": _corruption()}


def _outage(requests: int = 60, down=(10, 40)) -> dict:
    """每秒一題，第 10–40 秒服務中斷。比較有無熔斷器時，學習者碰到失敗呼叫的次數與恢復時間。"""
    def simulate(use_breaker):
        now = [0]

        class Service:
            attempts = failures = 0

            def complete(self, *_):
                Service.attempts += 1
                if down[0] <= now[0] < down[1]:
                    Service.failures += 1
                    raise ConnectionError("down")
                return "ok"
        model = CircuitBreaker(Service(), threshold=3, cooldown=5, clock=lambda: now[0]) if use_breaker else Service()
        recovered = None
        for now[0] in range(requests):
            try:
                model.complete("", [], [])
                if now[0] >= down[1] and recovered is None:
                    recovered = now[0] - down[1]
            except Exception:  # noqa: BLE001
                pass
        return {"failed_calls": Service.failures, "seconds_to_recover": recovered}
    return {"without_breaker": simulate(False), "with_breaker": simulate(True)}


def _tool_faults(backend) -> dict:
    """同一個查詢用非標準牌名、以及前兩次逾時的情況各跑一次，結果應與正常呼叫相同。"""
    names = {"5m": ["5萬", "五萬", "0m", "赤5m"], "3p": ["3筒", "三餅", "3P"], "7s": ["7索", "七條"],
             "東": ["東風", "E"], "白": ["白板", "P"], "中": ["紅中", "C"]}
    aliases = [(alias, name) for name, group in names.items() for alias in group]
    alias_ok = sum(tiles.base(tiles.normalize_tile(alias)) == name for alias, name in aliases)
    position_id = backend.ids()[0]
    best = pos.ranking(backend.get(position_id))[0]["tile"]
    expected = build_tools(backend).call("analyze_discards", {"position_id": position_id, "tiles_to_check": [best]})

    class Flaky:
        remaining = 2

        def get(self, key):
            if Flaky.remaining:
                Flaky.remaining -= 1
                raise TimeoutError
            return backend.get(key)
    retried = build_tools(Flaky()).call("analyze_discards", {"position_id": position_id, "tiles_to_check": best})
    return {"aliases": len(aliases), "aliases_understood": alias_ok, "recovered_after_two_timeouts": retried == expected}


def _corruption(trials: int = 200) -> dict:
    """隨機破壞存檔：截斷、改掌握度、弄壞一筆紀錄。復原後應可用，且未受損的作答紀錄不遺失。"""
    rng, usable, exact, kept, total_attempts = random.Random(5), 0, 0, 0, 0
    for trial_index in range(trials):
        store = LearnerStore()
        state = store.get("x")
        for _ in range(12):
            state.record(Attempt(f"p{rng.randrange(40)}", rng.choice(pos.SKILLS), "normal", "牌效問題", round(rng.random(), 2),
                                 rng.random() < 0.6, 3, None, rng.choice(["full", "check"])))
            store.save(state)
        truth = dict(state.mastery)
        raw = json.dumps(asdict(state), ensure_ascii=False)
        mode = ("truncate", "mastery", "attempt")[trial_index % 3]
        if mode == "truncate":
            raw = raw[:rng.randrange(len(raw))]
        else:
            data = json.loads(raw)
            if mode == "mastery":
                data["mastery"][rng.choice(pos.SKILLS)] = rng.choice([None, 7, "x"])
            else:
                data["attempts"][rng.randrange(12)] = rng.choice([None, {}, {"skill": "?"}])
            raw = json.dumps(data, ensure_ascii=False)
        store.db.execute("UPDATE agent_learners SET state = ?", (raw,))
        store._cache.clear()
        healed = store.get("x")
        usable += all(0 <= healed.mastery[k] <= 1 for k in pos.SKILLS)
        exact += healed.mastery == truth
        kept += len(healed.attempts)
        total_attempts += 12
    return {"trials": trials, "usable": usable, "identical_to_before": exact, "attempts_kept_rate": round(kept / total_attempts, 4)}


def evolution_suite(backend, quick: bool = False) -> dict:
    """自進化。評測用的亂數種子與調整門檻時用的不同（調整時用 0–11）。"""
    seeds, rounds, per_round = (range(1000, 1002), 4, 100) if quick else (range(1000, 1010), 6, 150)
    expected = {expected_template(name): value for name, value in EXPECTED.items()}
    learned, curve, control = Counter(), [[] for _ in range(rounds)], [[] for _ in range(rounds)]
    for seed in seeds:
        evolution = Evolution(backend, seed=seed)
        models, plain = DialectModels(backend.get, seed=seed), DialectModels(backend.get, seed=seed)
        for index in range(rounds):
            shown = [0, 0]
            for position_id, tile in cases(backend, per_round, seed * 100 + index):
                payload = pos.diagnose(backend.get(position_id), tile, 3)
                for arm, (genome, factory) in enumerate(((evolution.genome, models), (DEFAULT_GENOME, plain))):
                    result = explain(genome, factory.explainer(payload, "full", "雀傑"), backend, evolution.tools, position_id, tile)
                    shown[arm] += factory.false_shown(position_id, result.text)
                    if arm == 0:
                        evolution.record(result, position_id, payload["chosen_tile"])
            curve[index].append(shown[0] / per_round)
            control[index].append(shown[1] / per_round)
            evolution.step()
        for rule in rules_of(evolution.genome):
            want = expected.get(rule.template)
            learned["correct" if want == (rule.kind, rule.negated) else "wrong_meaning" if want else "decoy"] += 1
    rules = {"runs": len(seeds), "learnable": len(expected) * len(seeds), "learned_correctly": learned["correct"],
             "learned_wrong_meaning": learned["wrong_meaning"], "decoys_learned": learned["decoy"],
             "false_shown_by_round": [round(statistics.mean(v), 4) for v in curve],
             "false_shown_without_evolution": [round(statistics.mean(v), 4) for v in control]}
    stress = Counter()                           # 模型很不可靠時：可以學不到，但不能學錯
    for seed in range(1100, 1101 if quick else 1105):
        evolution = Evolution(backend, seed=seed)
        models = DialectModels(backend.get, seed=seed, error_rate=0.2)
        for index in range(3 if quick else 5):
            _practise(evolution, models, backend, 150, seed * 100 + index)
            evolution.step()
        for rule in rules_of(evolution.genome):
            stress["correct" if expected.get(rule.template) == (rule.kind, rule.negated) else "wrong"] += 1
    rules["unreliable_model"] = {"error_rate": 0.2, "correct": stress["correct"], "wrong": stress["wrong"]}
    lessons = {}
    habits = ("deal_in",) if quick else ("deal_in", "shanten", "acceptance")
    for label, response in (("effective", 0.2), ("useless", 1.0), ("harmful", 1.4)):
        adopted = 0
        for index, habit in enumerate(habits):
            evolution = Evolution(backend, seed=2000 + index,
                                  model_factory=lambda s, h=habit, r=response: HabitModels(h, response=r, seed=s))
            for turn in range(2):
                _practise(evolution, HabitModels(habit, response=response, seed=77 + index * 10 + turn), backend, 40, 3000 + turn)
                evolution.step()
            adopted += habit in evolution.genome["lessons"]
        lessons[label] = {"runs": len(habits), "adopted": adopted}
    return {"rules": rules, "lessons": lessons, "guard": _guard(backend)}


def _practise(evolution, models, backend, n, seed) -> None:
    for position_id, tile in cases(backend, n, seed):
        payload = pos.diagnose(backend.get(position_id), tile, 3)
        result = explain(evolution.genome, models.explainer(payload, "full", "雀傑"), backend, evolution.tools, position_id, tile)
        evolution.record(result, position_id, payload["chosen_tile"])


def _guard(backend) -> dict:
    """繞過檢定，強行放入壞版本，確認上線後的監看會自動移除。"""
    evolution = Evolution(backend, seed=1)
    models = HabitModels("deal_in", rate=0.4, response=2.2, seed=1)
    _practise(evolution, models, backend, 60, 1)
    bad = json.loads(json.dumps(evolution.genome))
    bad["lessons"] = ["deal_in"]
    evolution.store.commit(bad, "提醒：deal_in", {"forced": True})
    _practise(evolution, models, backend, 60, 2)
    rolled_back = evolution.genome["lessons"] == [] and "提醒：deal_in" in evolution.genome["blocked"]

    evolution = Evolution(backend, seed=2)
    wrong_rule = LearnedRule(expected_template("suji"), "genbutsu")              # 把「筋」誤學成「現物」
    bad = json.loads(json.dumps(evolution.genome))
    bad["rules"] = [wrong_rule.to_dict()]
    evolution.store.commit(bad, "學會 1 種句型", {"forced": True})
    _practise(evolution, DialectModels(backend.get, seed=3, error_rate=0.05), backend, 200, 4)
    return {"harmful_lesson_rolled_back": rolled_back,
            "wrong_rule_disabled": not evolution.genome["rules"] and wrong_rule.id in evolution.genome["blocked"]}


def regression_suite(backend) -> dict:
    """回歸集裡每一筆曾經出錯的解說，現在的驗證器都必須仍然攔得下；同題的模板必須通過。"""
    path = DATA / "regressions.json"
    cases = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    misses = []
    for case in cases:
        position = backend.get(case["position_id"])
        payload = pos.diagnose(position, case["chosen"], 4)
        ctx = S.context_for(payload, position)
        hooks = [NumberGrounding(), ClaimVerifier(), LengthLimit(1600)] + ([SectionFormat()] if case["scaffold"] == "full" else [])
        if not any(h.check_output(case["text"], ctx) for h in hooks):
            misses.append({"signature": case["signature"], "position": case["position_id"]})
        if any(h.check_output(S.offline_explanation(payload, case["scaffold"]), ctx) for h in hooks):
            misses.append({"signature": "template:" + case["signature"], "position": case["position_id"]})
    return {"cases": len(cases), "misses": misses,
            "catch_rate": round(1 - len(misses) / len(cases), 4) if cases else None}


def feedback_suite(backend, limit: int | None = None) -> dict:
    """模擬三種學習者回報，檢查裁決是否正確。"""
    expected_vs_got, rng = [], random.Random(3)
    for position_id in backend.ids()[:limit]:
        position = backend.get(position_id)
        order = pos.ranking(position)
        chosen = order[1]["tile"]
        payload = pos.diagnose(position, chosen, 4)
        honest = S.offline_explanation(payload)
        # (a) 學習者說錯：說一張不是現物的牌是現物，或說打某張後聽牌
        unsafe = [t for t in map(tiles.base, position["hand"])
                  if (f := pos.safety_against(position, t)) and not all(x["genbutsu"] for x in f)]
        not_tenpai = [i["tile"] for i in order if pos.efficiency(position, i["tile"])["shanten_after"] > 0]
        if unsafe:
            message = f"{rng.choice(unsafe)} 明明是現物，解說亂講"
        elif not_tenpai:
            message = f"打 {rng.choice(not_tenpai)} 後聽牌才對吧"
        else:
            message = None
        if message:
            expected_vs_got.append(("rejected", adjudicate(message, honest, position, chosen)["status"]))
        # (b) 解說真的錯（驗證關閉時溜出去的）
        wrong = honest.replace("### 反思題", f"推薦打法是 {order[-1]['tile']}。\n### 反思題")
        if order[-1]["tile"] != order[0]["tile"]:
            expected_vs_got.append(("confirmed_error", adjudicate("推薦打法好像寫錯了", wrong, position, chosen)["status"]))
        # (c) 無法自動判斷
        expected_vs_got.append(("needs_review", adjudicate("我看不懂為什麼要這樣打", honest, position, chosen)["status"]))
    by_kind = {}
    for expected, got in expected_vs_got:
        row = by_kind.setdefault(expected, {"cases": 0, "correct": 0})
        row["cases"] += 1
        row["correct"] += expected == got
    for row in by_kind.values():
        row["accuracy"] = round(row["correct"] / row["cases"], 4)
    total = len(expected_vs_got)
    return {"cases": total, "accuracy": round(sum(e == g for e, g in expected_vs_got) / total, 4), "by_kind": by_kind}


def compare_simulations(sims: list) -> list:
    names = {(r["planner"], i >= 3, r["verify"]): r for i, r in enumerate(sims)}
    pairs = [("bandit − random", names[("bandit", False, True)], names[("random", False, True)]),
             ("weakest − random", names[("weakest", False, True)], names[("random", False, True)]),
             ("持續出錯：驗證開 − 關", names[("bandit", True, True)], names[("bandit", True, False)])]
    out = []
    for label, a, b in pairs:
        result = paired_bootstrap(a["gains"], b["gains"])
        result["label"] = label
        result["significant"] = result["ci95"][0] > 0 or result["ci95"][1] < 0
        out.append(result)
    return out


# ---------------------------------------------------------------- 回歸門檻

def _gate_autonomy(repair: dict, evolution: dict) -> list[str]:
    """自修復與自進化的硬性條件：不能越修越錯、不能學錯、壞版本一定要能退掉。"""
    rules, lessons, guard = evolution["rules"], evolution["lessons"], evolution["guard"]
    conditions = [
        (repair["explanations"]["still_wrong"] == 0, "自動修正後仍有錯"),
        (repair["service"]["with_breaker"]["seconds_to_recover"] is not None, "服務恢復後熔斷器沒有復原"),
        (repair["tools"]["recovered_after_two_timeouts"], "工具重試後結果不一致"),
        (repair["learner_data"]["usable"] == repair["learner_data"]["trials"], "學習者資料毀損後無法使用"),
        (rules["unreliable_model"]["wrong"] == 0, "模型不可靠時自進化學錯句型"),
        (rules["learned_wrong_meaning"] == 0, "自進化學錯句型的意思"),
        (rules["decoys_learned"] == 0, "自進化學了沒有意義的句型"),
        (rules["learned_correctly"] > 0, "自進化沒有學到任何句型"),
        (lessons["useless"]["adopted"] + lessons["harmful"]["adopted"] == 0, "採用了沒有幫助的提醒"),
        (guard["harmful_lesson_rolled_back"], "有害的提醒沒有退版"),
        (guard["wrong_rule_disabled"], "錯誤的自學句型沒有停用"),
    ]
    return [f"[不變量] {why}" for ok, why in conditions if not ok]


def gate(report: dict, baseline: dict | None) -> list[str]:
    """回傳不通過的項目；空清單代表可以合併。"""
    fails = []
    for name, row in report["explanations"].items():
        if row["verify"] and row["wrong_explanation_shown_rate"] > 0:
            fails.append(f"[不變量] {name}：開驗證時學習者看到錯誤解說 {row['wrong_explanation_shown_rate']:.1%}")
    if report["leaks"]["leaky"]["leaks_shown_rate"] > 0:
        fails.append("[不變量] 作答前洩漏答案")
    v = report["verifier"]
    for key in ("mutation", "mutation_reworded"):
        if v[key]["false_positive_rate"] > 0:
            fails.append(f"[不變量] {key} 誤報率 {v[key]['false_positive_rate']:.1%}")
        if v[key]["kill_rate"] is not None and v[key]["kill_rate"] < 1:
            fails.append(f"[不變量] {key} 有漏網的錯誤：{list(v[key]['survivor_examples'])}")
    if v["metamorphic"]["violations"]:
        fails.append(f"[不變量] 蛻變關係不成立 {v['metamorphic']['violations']} 條：{v['metamorphic']['examples'][:2]}")
    if report["regressions"]["catch_rate"] not in (None, 1.0):
        fails.append(f"[不變量] 回歸集有 {len(report['regressions']['misses'])} 筆不再被攔下")
    if "self_repair" in report:
        fails += _gate_autonomy(report["self_repair"], report["evolution"])
    if baseline is None:
        return fails

    def worse(label, new, old, tolerance):
        if new is not None and old is not None and new < old - tolerance:
            fails.append(f"[退步] {label}：{old} → {new}（容許 {tolerance}）")

    bv = baseline.get("verifier", {})
    worse("變異攔截率", v["mutation"]["kill_rate"], bv.get("mutation", {}).get("kill_rate"), 0.005)
    worse("改寫句型攔截率", v["mutation_reworded"]["kill_rate"], bv.get("mutation_reworded", {}).get("kill_rate"), 0.005)
    worse("理由評分 κ", report["grader"]["cohen_kappa"], baseline["grader"]["cohen_kappa"], 0.05)
    worse("回報裁決正確率", report["feedback"]["accuracy"], baseline.get("feedback", {}).get("accuracy"), 0.02)
    worse("說法覆蓋率", report["explanations"]["honest"]["claim_coverage"],
          baseline["explanations"]["honest"].get("claim_coverage"), 0.02)
    same_scale = [(a, b) for a, b in zip(report["simulation"], baseline["simulation"])
                  if (a["learners"], a["items"]) == (b["learners"], b["items"])]
    for a, b in same_scale[:3]:
        worse(f"模擬提升（{a['planner']}）", a["theta_gain"], b["theta_gain"], 0.03)
    return fails


def run(quick: bool = False, out: str | None = None) -> dict:
    backend = FixtureBackend()
    started = time.perf_counter()
    report = {
        "positions": len(backend.ids()),
        "explanations": explanation_suite(backend, 2 if quick else 5),
        "leaks": leak_suite(backend),
        "grader": grader_suite(backend),
        "caching": caching_suite(backend),
        "verifier": {"mutation": mutation_suite(backend, 2 if quick else 3, limit=12 if quick else None),
                     "mutation_reworded": mutation_suite(backend, 2 if quick else 3, reword=True, limit=12 if quick else None),
                     "metamorphic": metamorphic_suite(backend, limit=12 if quick else None)},
        "regressions": regression_suite(backend),
        "feedback": feedback_suite(backend, 12 if quick else None),
        "self_repair": self_repair_suite(backend, 12 if quick else None),
        "evolution": evolution_suite(backend, quick),
        "simulation": [run_cohort(name, 8 if quick else 30, 20 if quick else 40, seed=7) for name in ("random", "weakest", "bandit")]
        + [run_cohort("bandit", 8 if quick else 30, 20 if quick else 40, seed=7,
                      models=S.FaultyModels(persistent=True, leak=False, seed=9), verify=verify) for verify in (True, False)],
    }
    report["simulation_comparisons"] = compare_simulations(report["simulation"])
    report["seconds"] = round(time.perf_counter() - started, 1)
    if out:
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        path.with_suffix(".md").write_text(markdown(report), encoding="utf-8")
    return report


def markdown(report: dict) -> str:
    e, leaks, g, c = report["explanations"], report["leaks"], report["grader"], report["caching"]
    lines = ["# 教練 agent 評測報告", "",
             f"題庫 {report['positions']} 題（替身評分，非 VLOG-CQL／akochan 輸出）；耗時 {report['seconds']} 秒。", "",
             "## 1. 解說可靠度", "",
             "| 設定 | 驗證 | 題數 | 學習者看到錯誤解說 | 有重寫 | fallback | 部分保留 | 停滯 | 注入錯誤攔截率 | 說法覆蓋率 | p50 延遲 ms |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name, row in e.items():
        catch = row.get("hook_catch_rate")
        lines.append(f"| {name} | {'開' if row['verify'] else '關'} | {row['cases']} | {row['wrong_explanation_shown_rate']:.1%} | "
                     f"{row['revision_rate']:.1%} | {row['fallback_rate']:.1%} | {row['salvage_rate']:.1%} | {row['stall_rate']:.1%} | "
                     f"{'—' if catch is None else f'{catch:.1%}'} | {row['claim_coverage']:.1%} | {row['latency_ms_p50']} |")
    kept = e["faulty_persistent"].get("model_sections_kept_in_fallback")
    if kept is not None:
        lines += ["", f"持續出錯時退回模板的案例中，平均保留了 {kept:.0%} 的模型段落（只替換出錯的段落）。"]
    lines += ["", "## 2. 作答前防洩漏", "", "| 設定 | 題數 | 被攔下 | 學習者看到洩漏 |", "|---|---:|---:|---:|"]
    for name, row in leaks.items():
        lines.append(f"| {name} | {row['cases']} | {row['leak_attempts_blocked']} | {row['leaks_shown_rate']:.1%} |")
    lines += ["", "## 3. 理由評分一致性", "",
              f"{g['cases']} 筆，正確率 {g['accuracy']:.1%}，Cohen's κ = {g['cohen_kappa']}。{g['note']}。", ""]
    for d in g["disagreements"]:
        lines.append(f"- 「{d['reason']}」標註 {d['label']}，評分器 {d['predicted']}")
    lines += ["", "## 4. 固定前綴（快取）", "",
              f"換題後固定前綴相同：{'是' if c['prefix_identical_across_questions'] else '否'}；第一輪請求中可快取的固定前綴約占 {c['cacheable_prefix_share_first_turn']:.0%}。{c['note']}。",
              "", "## 5. 模擬學習者（玩具模型，只看方向）", "",
              "| 策略 | 解說模型 | 驗證 | 人數×題數 | 能力起點 | 終點 | 提升 | 後測可接受率 | 看到錯誤解說 |",
              "|---|---|---|---|---:|---:|---:|---:|---:|"]
    for index, row in enumerate(report["simulation"]):
        model = "誠實" if index < 3 else "持續出錯"
        rate = row["post_test_acceptable_rate"]
        lines.append(f"| {row['planner']} | {model} | {'開' if row['verify'] else '關'} | {row['learners']}×{row['items']} | "
                     f"{row['theta_start']:.3f} | {row['theta_end']:.3f} | {row['theta_gain']:+.3f} | "
                     f"{'—' if rate is None else f'{rate:.1%}'} | {row['wrong_explanations_shown']} |")
    lines += ["", "模擬條件間的配對差（同一批學習者，95% bootstrap 信賴區間）：", ""]
    for row in report["simulation_comparisons"]:
        lines.append(f"- {row['label']}：{row['mean_diff']:+.3f}，CI [{row['ci95'][0]:+.3f}, {row['ci95'][1]:+.3f}]"
                     f"{'' if row['significant'] else '（區間含 0，差異不顯著）'}")
    v = report["verifier"]
    lines += ["", "## 6. 驗證器：變異測試與蛻變測試", "",
              "把正確解說各注入一種錯誤，看驗證器攔不攔得下；未變異的原文必須全部通過。", "",
              "| 運算子 | 變異數 | 攔下 | 攔截率（原句型） | 攔截率（改寫句型） |", "|---|---:|---:|---:|---:|"]
    for name, row in v["mutation"]["per_operator"].items():
        other = v["mutation_reworded"]["per_operator"][name]["kill_rate"]
        rate = row["kill_rate"]
        lines.append(f"| {name} | {row['mutants']} | {row['killed']} | {'—' if rate is None else f'{rate:.0%}'} | "
                     f"{'—' if other is None else f'{other:.0%}'} |")
    lines += ["", f"總計 {v['mutation']['mutants']} 個變異，攔截率 {v['mutation']['kill_rate']:.1%}"
                  f"（改寫句型 {v['mutation_reworded']['kill_rate']:.1%}）；誤報率 {v['mutation']['false_positive_rate']:.1%}"
                  f"（改寫 {v['mutation_reworded']['false_positive_rate']:.1%}）。",
              f"蛻變測試（萬筒索花色輪換）：檢查 {v['metamorphic']['relations_checked']} 組關係，違反 {v['metamorphic']['violations']} 條。",
              "", "## 7. 錯誤回饋閉環", ""]
    r, f = report["regressions"], report["feedback"]
    caught = "—" if r["catch_rate"] is None else f"{r['catch_rate']:.0%}"
    lines.append(f"- 回歸集 {r['cases']} 筆曾出錯的解說，仍被攔下 {caught}。")
    lines.append(f"- 學習者回報裁決 {f['cases']} 筆，正確率 {f['accuracy']:.1%}：" + "、".join(
        f"{k} {row['correct']}/{row['cases']}" for k, row in f["by_kind"].items()) + "。")
    if "self_repair" in report:
        lines += _autonomy_markdown(report["self_repair"], report["evolution"])
    if report.get("gate") is not None:
        lines += ["", "## 回歸門檻", ""] + ([f"- {x}" for x in report["gate"]] or ["- 全部通過"])
    return "\n".join(lines) + "\n"


def _autonomy_markdown(repair: dict, evolution: dict) -> list[str]:
    text, service, data = repair["explanations"], repair["service"], repair["learner_data"]
    rules, lessons, guard = evolution["rules"], evolution["lessons"], evolution["guard"]
    yes = {True: "是", False: "否"}
    lines = ["", "## 8. 自修復", "",
             f"- 自動修正：{text['cases']} 個錯誤解說，{text['restored']} 個完全還原成原文、{text['wrong_part_removed']} 個去掉出錯的部分後通過、"
             f"{text['handed_over']} 個交給範本；修完仍有錯 {text['still_wrong']} 個。",
             f"- 模型服務中斷 30 秒：失敗呼叫 {service['without_breaker']['failed_calls']} → {service['with_breaker']['failed_calls']} 次，"
             f"服務恢復後 {service['with_breaker']['seconds_to_recover']} 秒內自動復原。",
             f"- 工具：非標準牌名 {repair['tools']['aliases_understood']}/{repair['tools']['aliases']} 看得懂；"
             f"連續兩次逾時後結果與正常相同：{yes[repair['tools']['recovered_after_two_timeouts']]}。",
             f"- 學習者資料毀損 {data['trials']} 次：{data['usable']} 次復原後可用，{data['identical_to_before']} 次掌握度與毀損前完全相同，"
             f"作答紀錄保留 {data['attempts_kept_rate']:.1%}。",
             "", "## 9. 自進化（模擬模型，只驗證機制）", "",
             f"- 學新句型：{rules['runs']} 次獨立執行，可學 {rules['learnable']} 個，學對 {rules['learned_correctly']}、"
             f"學錯意思 {rules['learned_wrong_meaning']}、學到干擾句 {rules['decoys_learned']}；"
             f"模型每句有 20% 機率講錯時，學對 {rules['unreliable_model']['correct']}、學錯 {rules['unreliable_model']['wrong']}。",
             "", "| 世代 | " + " | ".join(str(i + 1) for i in range(len(rules["false_shown_by_round"]))) + " |",
             "|---|" + "---:|" * len(rules["false_shown_by_round"]),
             "| 看到錯誤說法（有進化） | " + " | ".join(f"{v:.1%}" for v in rules["false_shown_by_round"]) + " |",
             "| 看到錯誤說法（無進化） | " + " | ".join(f"{v:.1%}" for v in rules["false_shown_without_evolution"]) + " |", ""]
    names = {"effective": "有效的提醒", "useless": "無效的提醒", "harmful": "有害的提醒"}
    lines.append("- 提醒的採用：" + "、".join(f"{names[k]} {row['adopted']}/{row['runs']}" for k, row in lessons.items()) + "。")
    lines.append(f"- 強行放入壞版本：有害提醒自動退版（{yes[guard['harmful_lesson_rolled_back']]}）、"
                 f"錯誤句型自動停用（{yes[guard['wrong_rule_disabled']]}）。")
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--out", help="預設 docs/evals/agent_eval（--quick 時 agent_eval_quick）；有 --check 時預設寫到暫存目錄，不動基準線")
    parser.add_argument("--check", metavar="BASELINE_JSON", help="與基準線比較，不通過時結束碼為 1")
    args = parser.parse_args()
    baseline = None
    if args.check and Path(args.check).exists():
        baseline = json.loads(Path(args.check).read_text(encoding="utf-8"))   # 先讀，避免被這次的輸出覆蓋
    report = run(args.quick, None)
    report["gate"] = gate(report, baseline) if args.check else None
    out = args.out or (str(Path(tempfile.gettempdir()) / "agent_eval_check") if args.check
                       else "docs/evals/agent_eval_quick" if args.quick else "docs/evals/agent_eval")
    if out:
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        path.with_suffix(".md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    if args.check:
        print(f"報告：{path.with_suffix('.md')}；門檻{'未通過' if report['gate'] else '通過'}")
    if report["gate"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
