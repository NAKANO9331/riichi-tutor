"""內建解析（未設定文字教練或服務失敗時）：本巡解析必須是完整的六個段落，牌效數字由系統計算。"""
import os
import tempfile

os.environ["RIICHI_TUTOR_DB"] = os.path.join(tempfile.mkdtemp(), "test.sqlite3")
os.environ["GEMINI_API_KEY"] = ""

from src.riichi_tutor import app  # noqa: E402

SECTIONS = ["### 判斷摘要", "### 候選比較", "### 牌效分析", "### 攻守與場況", "### 下一巡思考", "### 反思題"]


def payload(category, riichi=0, evidence=None, chosen="1m"):
    return {
        "chosen_tile": chosen, "chosen_q": -9.1, "recommended_tile": "9p", "recommended_q": -8.0, "q_gap": 1.1,
        "severity": "小失誤", "category": category, "round": "東1局", "turn_number": 9, "stage": "中盤",
        "shanten": 1, "tiles_remaining": 40, "dora_indicators": ["5m"],
        "legal_discards_by_q": [{"tile": "9p", "q": -8.0}, {"tile": "3s", "q": -8.4}, {"tile": "1m", "q": -9.1}],
        "decision_context": {"riichi_opponents": riichi}, "risk_evaluation": evidence,
    }


def test_every_category_has_all_sections():
    for category in ["選擇良好", "選擇差異很小", "牌效問題", "防守失誤", "副露判斷", "評分有分歧"]:
        text = app.generate_analysis(payload(category, riichi=1))
        assert [section for section in SECTIONS if section in text] == SECTIONS, category
        assert "第 3" in text            # 你的選擇在候選中的名次


def test_evidence_and_threat_wording():
    evidence = {
        "chosen": {"deal_in_rate": 0.064, "value_after": -2.3, "expected": -2.5},
        "recommended": {"deal_in_rate": 0.009, "value_after": -2.3, "expected": -1.7},
        "attack_loss": 0.0, "defense_loss": 0.8, "supports_choice": False, "best_tile": "9p",
    }
    text = app.generate_analysis(payload("防守失誤", riichi=0, evidence=evidence))
    assert "6.4%" in text and "0.9%" in text
    assert "沒有他家立直" in text and "立直後打過" not in text   # 沒人立直時不問立直後的現物
    assert "立直後打過" in app.generate_analysis(payload("防守失誤", riichi=1))

    assert "主要損失在防守面" in text and "放銃率高 5.5%" in text


def test_disputed_evidence_is_not_called_a_loss():
    evidence = {
        "chosen": {"deal_in_rate": 0.001, "value_after": -1.0, "expected": -1.0},
        "recommended": {"deal_in_rate": 0.028, "value_after": -1.0, "expected": -1.2},
        "attack_loss": 0.0, "defense_loss": -0.2, "supports_choice": True, "best_tile": "1m",
    }
    text = app.generate_analysis(payload("選擇差異很小", evidence=evidence))
    assert "不比推薦差" in text and "主要損失" not in text and "放銃率低 2.7%" in text


def test_dora_from_indicator_wraps():
    assert [app.dora_from_indicator(name) for name in ["9m", "赤5p", "北", "中", "白"]] == ["1m", "6p", "東", "白", "發"]


def test_payload_includes_computed_acceptance():
    import pymahjong
    from src.riichi_tutor.engine import mjai_log
    env = pymahjong.SingleAgentMahjongEnv(opponent_agent="random")
    mjai_log.reset_env(env, oya=0)
    state = app.make_state(env)
    discards = sorted((a for a in state["valid"] if a < 37), key=lambda a: -state["q"][a])
    data = app.analysis_payload(state, discards[-1])
    acceptance = data["tile_acceptance"]
    assert acceptance["chosen"]["tile"] == data["chosen_tile"]
    assert acceptance["recommended"]["tile"] == data["recommended_tile"]
    for item in acceptance.values():
        assert item["kinds"] == len(item["tiles"]) and 0 <= item["count"] <= 4 * item["kinds"]
    assert acceptance["widest"]["count"] >= acceptance["chosen"]["count"] or \
        acceptance["widest"]["shanten_after"] < acceptance["chosen"]["shanten_after"]
    text = app.offline_analysis(data)
    assert f"有效進張 {acceptance['recommended']['kinds']} 種" in text or "聽牌" in text


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("passed", name)
