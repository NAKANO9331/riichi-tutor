"""自進化：從自己的執行紀錄學習，但每個改變都要先證明有效才採用。

    執行紀錄 ─▶ 提出候選 ─▶ 安全檢查 ─▶ 保留資料上的配對比較 ─▶ 採用新版本 ─▶ 上線後監看 ─▶ 變差就退版

四種進化：
1. 學新句型（learn_rules）：模型用了驗證器不認得的說法時，蒐集同句型的例子，假設它在說哪一種事實，
   用程式算出的正確答案統計吻合率。吻合率夠高、而且明顯高於隨機猜測，才學成新的檢查規則。
   不需要人工標註，也不需要另一個模型當裁判。
2. 提煉提醒（lesson）：最常犯的錯換成系統指示裡的一條提醒，A/B 比較確認真的有幫助才留下。
3. 調整 harness 參數：重寫幾次、何時動用自動修正。
4. 出題策略參數：只提出建議。會影響學習者與實驗條件的改變一律要人核准（approve）。
"""
from __future__ import annotations

import copy
import random
import zlib
from collections import Counter, defaultdict, deque
from dataclasses import dataclass

from . import claims as claim_check
from . import position as pos
from . import subagents as S
from .genome import (CLAUSE, HARNESS_SPACE, LESSONS, MAX_LESSONS, MAX_RULES, PLANNER_SPACE, RULE_KINDS, GenomeStore,
                     LearnedRule, rules_of, slots_of, templatize, validate)
from .hooks import ClaimVerifier
from .stats import paired_bootstrap, wilson_lower, wilson_upper

# ---------------------------------------------------------------- 1. 學新句型

MIN_SUPPORT = 30            # 同句型至少幾個不同的例子
MIN_POSITIONS = 8           # 至少來自幾個不同局面
MIN_AGREEMENT = 0.85        # 訓練與保留資料的吻合率都要達到
MIN_WILSON = 0.70           # 訓練資料吻合率的信賴下界
MAX_CHANCE = 0.5            # 是非題式的說法（現物、筋…）若換一張牌也常成立，沒有檢查價值又容易學錯
MIN_LIFT = 0.25             # 至少比「換一張牌／換一個數字」的吻合率高多少


@dataclass(frozen=True)
class Observation:
    template: str
    clause: str
    position_id: str
    chosen: str | None
    tile: str | None
    numbers: tuple


def observe(text: str, position_id: str, chosen: str | None, rules=()) -> list[Observation]:
    """找出模型輸出裡「提到牌或數字、但沒有任何檢查涵蓋」的子句。"""
    masked = claim_check.mask_quotes(text)
    spans = [c.span for c in claim_check.extract(masked, rules)]
    out = []
    for match in CLAUSE.finditer(masked):
        if any(a < match.end() and match.start() < b for a, b in spans) or match.group(0).lstrip().startswith("###"):
            continue
        parsed = templatize(match.group(0))
        if parsed:
            template, found, numbers = parsed
            out.append(Observation(template, match.group(0).strip(), position_id, chosen,
                                   found[0] if found else None, tuple(numbers)))
    return out


def hypotheses(template: str) -> list[LearnedRule]:
    out = []
    for kind in RULE_KINDS.get(slots_of(template), ()):
        out.append(LearnedRule(template, kind))
        if kind in ("genbutsu", "suji", "unprotected"):
            out.append(LearnedRule(template, kind, negated=True))
        if kind == "acceptance":
            out.append(LearnedRule(template, kind, swapped=True))
    if "%" not in template:
        out = [rule for rule in out if rule.kind != "deal_in"]
    return out


def _holds(rule, tile, numbers, position, chosen) -> bool:
    claim = rule.claim(tile, list(numbers))
    if claim is None:
        return False
    verdicts = claim_check.verify([claim], position, chosen)
    return bool(verdicts) and verdicts[0].ok


def _agreement(rule, counts, get_position) -> tuple[float, float]:
    """（吻合率, 對照吻合率）。對照：同局面換成別張牌；沒有牌的句型則換成別題的數字。

    吻合率依出現次數加權：正確的說法常常重複、講錯的每次不同，去重後計算會高估錯誤率。
    """
    rows = list(counts)
    hits, null_hits, null_total = 0, 0, 0
    for index, row in enumerate(rows):
        position = get_position(row.position_id)
        hits += counts[row] * _holds(rule, row.tile, row.numbers, position, row.chosen)
        if row.tile is not None:
            swaps = [(item["tile"], row.numbers) for item in pos.ranking(position) if item["tile"] != row.tile]
        else:
            swaps = [(None, rows[(index + k) % len(rows)].numbers) for k in range(1, 6)]
        for tile, numbers in swaps:
            null_total += 1
            null_hits += _holds(rule, tile, numbers, position, row.chosen)
    return hits / sum(counts.values()), (null_hits / null_total if null_total else 1.0)


def _still_plausible(rule, rows, get_position, lift: float) -> bool:
    """這個解釋是否比較精確而且還沒被排除：領先隨機的幅度已經更大，或以樣本量來說仍可能更大。"""
    rate, null = _agreement(rule, rows, get_position)
    ceiling = wilson_upper(rate * len(rows), len(rows))
    return rate - null > lift or (ceiling >= MIN_AGREEMENT and ceiling - null > lift)


def learn_rules(observations, get_position, known=(), blocked=()) -> tuple[list[LearnedRule], list[dict]]:
    """回傳（通過的新規則, 每個句型的判定）。局面固定切成兩半：一半提出假設、另一半驗證。

    observations：Counter[Observation]。樣本量（MIN_SUPPORT、信賴下界）只算不重複的例子。
    """
    groups = defaultdict(dict)
    for row, count in observations.items():
        groups[row.template][row] = count
    known_templates = {rule.template for rule in known}
    learned, report = [], []
    for template in sorted(groups):
        rows = groups[template]
        if template in known_templates or len(rows) < MIN_SUPPORT or len({r.position_id for r in rows}) < MIN_POSITIONS:
            continue
        train = {r: n for r, n in rows.items() if zlib.crc32(r.position_id.encode()) % 2 == 0}
        held = {r: n for r, n in rows.items() if r not in train}
        entry = {"template": template, "support": len(rows), "decision": "看不出在說哪種事實"}
        report.append(entry)
        if min(len(train), len(held)) < MIN_SUPPORT // 3:
            entry["decision"] = "局面分布太集中"
            continue
        scored = []
        for rule in hypotheses(template):
            rate, null = _agreement(rule, train, get_position)
            if rate >= MIN_AGREEMENT and wilson_lower(rate * len(train), len(train)) >= MIN_WILSON \
                    and rate - null >= MIN_LIFT and (null <= MAX_CHANCE or slots_of(template) != "T"):
                scored.append((rate - null, rate, null, rule))
        if not scored:
            continue
        scored.sort(key=lambda item: -item[0])
        lift, rate, null, rule = scored[0]
        # 現物一定「有安全依據」，所以比較寬鬆的解釋常常也吻合。只要有更精確（高出隨機更多）的
        # 解釋還沒被資料排除，就繼續蒐集，不採用次佳的解釋。
        sharper = next((other for other in hypotheses(template) if other != rule
                        and _still_plausible(other, rows, get_position, lift)), None)
        if sharper:
            entry["decision"] = f"還不能排除更精確的解釋（{sharper.kind}），繼續蒐集"
            continue
        if len(scored) > 1 and lift - scored[1][0] < 0.05:
            entry["decision"] = f"有兩種解釋（{rule.kind}／{scored[1][3].kind}），交給人判斷"
            continue
        held_rate, held_null = _agreement(rule, held, get_position)
        entry.update(kind=("非 " if rule.negated else "") + rule.kind, agreement=round(rate, 3),
                     held_out=round(held_rate, 3), chance=round(null, 3))
        if held_rate < MIN_AGREEMENT or held_rate - held_null < MIN_LIFT:
            entry["decision"] = "保留資料上不成立"
            continue
        rule = LearnedRule(rule.template, rule.kind, rule.negated, rule.swapped,
                           {"support": len(rows), "agreement": round(rate, 3), "held_out": round(held_rate, 3),
                            "chance": round(null, 3)})
        if rule.id in blocked:
            entry["decision"] = "曾因誤報被停用，不再採用"
            continue
        entry["decision"] = "學成新規則"
        learned.append(rule)
    return learned, report


# ---------------------------------------------------------------- 2–3. 以實際表現比較兩個 genome

def cases(backend, n: int, seed: int) -> list[tuple[str, str]]:
    rng = random.Random(seed)
    ids = backend.ids()
    out = []
    for _ in range(n):
        position_id = rng.choice(ids)
        out.append((position_id, rng.choice(pos.ranking(backend.get(position_id))[:5])["tile"]))
    return out


def explain(genome: dict, llm, backend, tools, position_id: str, tile: str, scaffold: str = "full"):
    position = backend.get(position_id)
    payload = pos.diagnose(position, tile, 3)
    loop = S.explainer(llm, tools, payload, scaffold, genome=genome)
    return loop.run(S.explainer_prompt(payload, scaffold, "雀傑"), S.context_for(payload, position))


def utility(result) -> float:
    """一次解說的分數：保留了多少模型自己寫的內容，扣掉多花的模型呼叫。

    學習者看到錯誤不列入取捨，那是硬性條件（所有 hook 必須通過）。
    """
    if not result.passed:
        return -1.0
    kept = result.salvaged_sections / 6 if result.fallback else max(0.0, 1 - 0.05 * len(result.edits))
    return kept - 0.1 * result.revisions


def trial(genome: dict, model_factory, backend, tools, sample, seed: int) -> list[float]:
    models = model_factory(seed)
    out = []
    for position_id, tile in sample:
        payload = pos.diagnose(backend.get(position_id), tile, 3)
        out.append(utility(explain(genome, models.explainer(payload, "full", "雀傑"), backend, tools, position_id, tile)))
    return out


# ---------------------------------------------------------------- 主流程

class Evolution:
    """model_factory(seed) → 模型工廠；沒有提供時只做不需要呼叫模型的進化（學新句型）。"""
    TRAIN, HELD_OUT = 80, 160
    MAX_OBSERVATIONS = 20_000
    WATCH_MIN, WATCH_MARGIN = 25, 0.2          # 上線後至少看幾題、惡化多少就退版
    RULE_MIN, RULE_FLAG_LIMIT = 12, 0.5        # 自學句型判錯比例過高時停用

    def __init__(self, backend, store: GenomeStore | None = None, model_factory=None, failures=None, seed: int = 0):
        from .tools import build_tools
        self.backend, self.store = backend, store or GenomeStore()
        self.model_factory, self.failures, self.seed = model_factory, failures, seed
        self.tools = build_tools(backend)
        self.observations: Counter = Counter()
        self.mistakes: Counter = Counter()
        self.trouble: dict[int, deque] = defaultdict(lambda: deque(maxlen=200))
        self.rule_hits: dict[str, list] = defaultdict(lambda: [0, 0])      # [出現次數, 被判錯次數]
        self.generation = 0
        self.proposals = self._pending()
        self.last_report: dict = {}

    def _pending(self) -> list[dict]:
        """由進化紀錄還原提案與核准狀態，重新啟動後仍可核准。"""
        out = {}
        for entry in self.store.journal:
            if entry.get("event") == "proposed":
                out[entry["id"]] = {k: entry[k] for k in ("id", "planner", "evidence", "status")}
            elif entry.get("event") == "approved" and entry["id"] in out:
                out[entry["id"]]["status"] = "approved"
        return list(out.values())

    @property
    def genome(self) -> dict:
        return self.store.current

    # ---- 執行時：記錄與監看
    def record(self, result, position_id: str, chosen: str) -> None:
        """每次解說之後呼叫。只看模型的第一版草稿，範本與修正後的文字不算模型的說法。"""
        draft = result.rejected[0][0] if result.rejected else (None if result.fallback else result.text)
        self.trouble[self.genome["version"]].append(bool(result.rejected or result.fallback))
        if draft is not None:
            rules = rules_of(self.genome)
            for row in observe(draft, position_id, chosen, rules):
                if row in self.observations or len(self.observations) < self.MAX_OBSERVATIONS:
                    self.observations[row] += 1
            verdicts, wrong = claim_check.check(draft, self.backend.get(position_id), chosen, rules)
            for verdict in verdicts:
                if verdict.claim.rule:
                    self.rule_hits[verdict.claim.rule][0] += 1
                    self.rule_hits[verdict.claim.rule][1] += not verdict.ok
            self.mistakes.update(sorted({v.claim.kind for v in wrong if v.claim.kind in LESSONS}))
        self.watch()

    def watch(self) -> None:
        """上線後監看：誤報太多的自學句型停用；提醒或參數改變後表現惡化就退版。"""
        genome = self.genome
        for rule in rules_of(genome):
            seen, flagged = self.rule_hits[rule.id]
            if seen >= self.RULE_MIN and flagged / seen >= self.RULE_FLAG_LIMIT:
                new = copy.deepcopy(genome)
                new["rules"] = [r.to_dict() for r in rules_of(genome) if r.id != rule.id]
                new["blocked"].append(rule.id)
                self.store.commit(new, f"停用句型：{rule.template}", {"seen": seen, "flagged": flagged})
                return
        if not genome["change"].startswith(("提醒", "參數")):
            return
        now, before = self.trouble[genome["version"]], self.trouble[genome["parent"]]
        if len(now) >= self.WATCH_MIN and len(before) >= self.WATCH_MIN:
            worse = sum(now) / len(now) - sum(before) / len(before)
            if worse > self.WATCH_MARGIN:
                parent = copy.deepcopy(self.store.get(genome["parent"]))
                parent["blocked"] = genome["blocked"] + [genome["change"]]
                self.store.commit(parent, f"退版：{genome['change']}", {"trouble_increase": round(worse, 3)})

    # ---- 一個世代
    def step(self) -> list[str]:
        """跑一個世代，回傳採用了哪些改變。"""
        self.generation += 1
        adopted = self._evolve_rules()
        if self.model_factory:
            adopted += self._evolve_behaviour()
        return adopted

    def _evolve_rules(self) -> list[str]:
        genome = self.genome
        learned, report = learn_rules(self.observations, self.backend.get, rules_of(genome), genome["blocked"])
        self.last_report["rules"] = report
        learned = [rule for rule in learned if self._harmless(rule)][:MAX_RULES - len(genome["rules"])]
        if not learned:
            return []
        new = copy.deepcopy(genome)
        new["rules"] += [rule.to_dict() for rule in learned]
        self.store.commit(new, f"學會 {len(learned)} 種句型", {"rules": [r.to_dict() for r in learned]})
        templates = {rule.template for rule in learned}
        self.observations = Counter({row: n for row, n in self.observations.items() if row.template not in templates})
        return [f"句型：{rule.template} → {'非 ' if rule.negated else ''}{rule.kind}" for rule in learned]

    def _harmless(self, rule: LearnedRule) -> bool:
        """新規則不能把正確的範本解說判錯。"""
        for position_id in self.backend.ids():
            position = self.backend.get(position_id)
            for item in pos.ranking(position)[:3]:
                payload = pos.diagnose(position, item["tile"], 4)
                context = S.context_for(payload, position)
                if ClaimVerifier((rule,)).check_output(S.offline_explanation(payload), context):
                    return False
        return True

    def _candidates(self) -> list[tuple[str, dict]]:
        genome, out = self.genome, []
        for kind, count in self.mistakes.most_common(2):
            if count >= 5 and kind not in genome["lessons"] and len(genome["lessons"]) < MAX_LESSONS:
                new = copy.deepcopy(genome)
                new["lessons"].append(kind)
                out.append((f"提醒：{kind}", new))
        for key, space in HARNESS_SPACE.items():
            index = space.index(genome["harness"][key])
            for neighbour in (index - 1, index + 1):
                if 0 <= neighbour < len(space):
                    new = copy.deepcopy(genome)
                    new["harness"][key] = space[neighbour]
                    out.append((f"參數：{key}={space[neighbour]}", new))
        return [(name, new) for name, new in out if name not in genome["blocked"]]

    def _evolve_behaviour(self) -> list[str]:
        """每個世代：訓練案例上挑出最好的一個候選，再用全新的保留案例做一次檢定，信賴下界 > 0 才採用。"""
        base = self.genome
        train_seed, held_seed = (self.seed * 100_000 + self.generation * 10 + k for k in (1, 2))
        sample = cases(self.backend, self.TRAIN, train_seed)
        current = trial(base, self.model_factory, self.backend, self.tools, sample, train_seed)
        scored = []
        for name, genome in self._candidates():
            validate(genome)
            scores = trial(genome, self.model_factory, self.backend, self.tools, sample, train_seed)
            scored.append((sum(scores) - sum(current), name, genome))
        if not scored:
            return []
        gain, name, genome = max(scored, key=lambda item: item[0])
        if gain <= 0:
            self.last_report["behaviour"] = {"best": name, "decision": "訓練案例上沒有改善"}
            return []
        sample = cases(self.backend, self.HELD_OUT, held_seed)
        test = paired_bootstrap(trial(genome, self.model_factory, self.backend, self.tools, sample, held_seed),
                                trial(base, self.model_factory, self.backend, self.tools, sample, held_seed), seed=held_seed)
        accepted = test["ci95"][0] > 0
        self.last_report["behaviour"] = {"best": name, **test, "decision": "採用" if accepted else "保留案例上不顯著"}
        if not accepted:
            self.store.log("rejected", change=name, evidence=test)
            return []
        self.store.commit(genome, name, test)
        return [name]

    # ---- 4. 需要人核准的改變
    def propose_planner(self, cohort) -> dict | None:
        """cohort(planner 參數, seed) → 每位模擬學習者的能力提升。通過檢定也只產生建議，不會自動採用。"""
        base = self.genome["planner"]
        options = [dict(base, **{key: value}) for key, space in PLANNER_SPACE.items() for value in space if value != base[key]]
        current = cohort(base, 1)
        best = max(options, key=lambda params: sum(cohort(params, 1)))
        test = paired_bootstrap(cohort(best, 2), cohort(base, 2))
        if sum(cohort(best, 1)) <= sum(current) or test["ci95"][0] <= 0:
            self.store.log("rejected", change=f"出題參數 {best}", evidence=test)
            return None
        proposal = {"id": len(self.proposals) + 1, "planner": best, "evidence": test, "status": "awaiting_human"}
        self.proposals.append(proposal)
        self.store.log("proposed", **proposal)
        return proposal

    def approve(self, proposal_id: int, approved_by: str) -> dict:
        """由人核准。approved_by 是核准者的名字，會寫進版本紀錄。"""
        proposal = next((p for p in self.proposals if p["id"] == proposal_id and p["status"] == "awaiting_human"), None)
        if proposal is None:
            raise ValueError(f"沒有等待核准的提案 {proposal_id}")
        if not (approved_by or "").strip():
            raise ValueError("需要核准者的名字")
        new = copy.deepcopy(self.genome)
        new["planner"] = dict(proposal["planner"])
        committed = self.store.commit(new, "出題參數（人工核准）", {**proposal["evidence"], "approved_by": approved_by.strip()})
        proposal["status"] = "approved"
        self.store.log("approved", id=proposal_id, approved_by=approved_by.strip())
        return committed
