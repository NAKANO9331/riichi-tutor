"""agent 核心：牌的計算、診斷、說法驗證與 hook。不需要 pymahjong、模型權重或網路。"""
import ast
import random
from pathlib import Path

from riichi_tutor.agent import claims, position as pos, tiles
from riichi_tutor.agent.backend import FixtureBackend
from riichi_tutor.agent.hooks import AnswerLeakGuard, ClaimVerifier, HookContext, NumberGrounding, SectionFormat
from riichi_tutor.agent.tools import FactLedger, build_tools
from riichi_tutor.coaching.builtin import dora_from_indicator, offline_analysis

ROOT = Path(__file__).resolve().parents[2]
BACKEND = FixtureBackend()
FLAG = BACKEND.get("deck-east-riichi")


def load_function(path, name, namespace=None):
    """從原始碼取出單一函式（不匯入整個模組，避免載入 torch／pymahjong）。"""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    namespace = dict(namespace or {})
    exec(compile(ast.Module([node], []), path, "exec"), namespace)
    return namespace[name]


def test_shanten_matches_system_implementation():
    reference = load_function("src/riichi_tutor/game/rules.py", "shanten")
    rng = random.Random(1)
    wall = [i for i in range(34) for _ in range(4)]
    for _ in range(400):
        hand = rng.sample(wall, 13)
        counts = [hand.count(i) for i in range(34)]
        assert tiles.shanten(counts) == reference(list(counts)), hand


def test_shanten_special_hands():
    assert tiles.shanten(tiles.counts_of("1m 2m 3m 4p 5p 6p 7s 8s 9s 東 東 東 中 中".split())) == -1
    assert tiles.shanten(tiles.counts_of("1m 1m 2p 2p 3s 3s 4m 4m 5p 5p 東 東 中".split())) == 0      # 七對子聽牌
    assert tiles.shanten(tiles.counts_of("1m 9m 1p 9p 1s 9s 東 南 西 北 白 發 中".split())) == 0      # 國士十三面


def test_acceptance_counts_visible_tiles():
    east = tiles.acceptance(FLAG["hand"], "東", pos.visible_tiles(FLAG))
    five = tiles.acceptance(FLAG["hand"], "5s", pos.visible_tiles(FLAG))
    assert east["shanten_after"] == five["shanten_after"] == 1
    assert east["kinds"] == 5 and east["count"] == 15
    # 枚數上限：每種牌最多 4 張，扣掉手牌與已見
    for tile in east["tiles"]:
        assert 4 - FLAG["hand"].count(tile) - pos.visible_tiles(FLAG).count(tile) > 0


def test_safety_genbutsu_and_suji():
    info = tiles.safety("4s", ["1s", "9m"], None)
    assert info["suji"] and not info["genbutsu"]
    info = tiles.safety("東", ["9m", "東"], 0)
    assert info["genbutsu"] and info["genbutsu_after_riichi"] and not info["suji"]
    assert tiles.suji_of("5p") == {"2p", "8p"} and tiles.suji_of("中") == set()


def test_dora_wraps_like_system():
    for name in tiles.TILE_NAMES:
        assert tiles.dora_from_indicator(name) == dora_from_indicator(name)


def test_diagnose_follows_system_rules():
    classify = load_function("src/riichi_tutor/coaching/risk_evidence.py", "classify")
    payload = pos.diagnose(FLAG, "5s", 4)
    assert payload["recommended_tile"] == "東" and payload["severity"] == "小失誤" and payload["category"] == "防守失誤"
    assert payload["risk_evaluation"]["defense_loss"] > payload["risk_evaluation"]["attack_loss"]
    assert classify(payload["risk_evaluation"]) == payload["category"]
    assert not pos.acceptable(payload)
    best = pos.diagnose(FLAG, "東")
    assert best["category"] == "選擇良好" and pos.acceptable(best)
    for position_id in BACKEND.ids():
        position = BACKEND.get(position_id)
        for item in pos.ranking(position):
            result = pos.diagnose(position, item["tile"])
            assert (result["q_gap"] < 0.5) == (result["severity"] in ("模型首選", "合理選擇"))
            if result["risk_evaluation"] and result["severity"] in ("小失誤", "大失誤"):
                assert classify(result["risk_evaluation"]) == result["category"]


def test_public_view_hides_scores():
    view = pos.public_view(FLAG)
    text = str(view)
    assert "legal_discards_by_q" not in view and "risk_by_tile" not in view and "'q'" not in text
    assert set(view["candidates"]) == {item["tile"] for item in FLAG["legal_discards_by_q"]}


def test_claims_detect_true_false_and_negation():
    text = ("推薦打法是東，東是東家的現物，5s 不是現物。打 5s 後 1 向聽，打東後有效進張 5 種 15 枚。"
            "7p 是現物。打 7p 後聽牌。推薦打法是 5s。")
    verdicts, wrong = claims.check(text, FLAG, "5s")
    assert len(verdicts) >= 7
    assert {v.claim.text for v in wrong} == {"7p 是現物", "打 7p 後聽牌", "推薦打法是 5s"}


def test_claims_deal_in_tolerance():
    rate = FLAG["risk_by_tile"]["5s"]["deal_in_rate"] * 100
    _, wrong = claims.check(f"5s 的放銃率約 {rate:.0f}%。", FLAG)
    assert not wrong
    _, wrong = claims.check("5s 的放銃率約 40%。", FLAG)
    assert wrong


def test_number_grounding():
    ledger = FactLedger()
    ledger.add("analyze", {"q": -0.375, "deal_in_rate": 0.13, "count": 15})
    ctx = HookContext(ledger=ledger)
    hook = NumberGrounding()
    assert hook.check_output("Q -0.38，放銃率約 13%，有效進張 15 枚，第 9 巡。", ctx) == []
    problems = hook.check_output("放銃率約 47.5%，有效進張 33 枚", ctx)
    assert len(problems) == 2


def test_answer_leak_guard_ignores_seat_names():
    guard = AnswerLeakGuard("東")
    assert guard.check_output("東家已經立直，東2局要小心。", None) == []
    assert guard.check_output("這題打東最好。", None)
    assert guard.check_output("推薦打法看 Q 值 0.8", None)
    assert guard.pre_tool("analyze_discards", {}, None)
    assert guard.pre_tool("get_position", {}, None) is None


def test_claim_verifier_and_format_hooks():
    ctx = HookContext(ledger=FactLedger(), position=FLAG, chosen="5s")
    assert ClaimVerifier().check_output("5s 是現物", ctx)
    assert not ClaimVerifier().check_output("東是現物", ctx)
    assert SectionFormat().check_output("### 判斷摘要\n只有一段", ctx)


def test_tools_are_compact_and_phase_gated():
    registry = build_tools(BACKEND)
    ledger = FactLedger()
    result = registry.call("analyze_discards", {"position_id": FLAG["id"], "tiles_to_check": ["5s", "東"]}, ledger)
    five = next(c for c in result["candidates"] if c["tile"] == "5s")
    assert five["deal_in_percent"] == 13.0 and five["safety"][0]["genbutsu"] is False
    assert 0.13 not in ledger.numbers and 13.0 in ledger.numbers
    assert registry.call("load_skill", {"name": "../../app"})["error"]
    assert "error" in registry.call("nope", {})
    assert set(registry.subset(("get_position",)).names()) == {"get_position"}


def test_diagnose_payload_is_compatible_with_system_offline_analysis():
    """agent 產生的 payload 可以直接交給系統原本的 offline_analysis（欄位契約相同）。"""
    for position_id in BACKEND.ids()[:10]:
        position = BACKEND.get(position_id)
        for item in pos.ranking(position)[:3]:
            text = offline_analysis(pos.diagnose(position, item["tile"], 4))
            assert text.count("### ") == 6
            _, wrong = claims.check(text, position, item["tile"])
            assert not wrong, [v.message() for v in wrong]



def test_live_backend_merges_red_fives():
    from riichi_tutor.agent.backend import _dedupe
    merged = _dedupe([{"tile": "赤5p", "q": 0.4}, {"tile": "5p", "q": 0.6}, {"tile": "東", "q": 0.9}])
    assert merged == [{"tile": "東", "q": 0.9}, {"tile": "5p", "q": 0.6}]
