"""真實模型（gpt-6-luna）寫過的句子：對的不能誤判，錯的要抓到。"""
import pytest

from riichi_tutor.agent import claims, position as pos, subagents as S
from riichi_tutor.agent.backend import FixtureBackend
from riichi_tutor.agent.repair import autofix

B = FixtureBackend()


def wrong(item, text):
    return [v.message() for v in claims.check(text, B.get(item))[1]]


@pytest.mark.parametrize("item,text", [
    ("gen-019", "打西或9s各有 **6 種、18 枚**有效進張；打5p則有 **4 種、11 枚**。"),
])
def test_real_mistake_is_caught(item, text):
    assert any("18 枚" in m for m in wrong(item, text))


@pytest.mark.parametrize("item,text", [
    ("gen-019", "打西有 **6 種、18 枚**有效進張；打9s有 **6 種、16 枚**；打5p則有 **4 種、11 枚**。"),
    ("gen-044", "「4m」是現物，「1m」是筋，而「西」既非現物也非筋；所以若更重視安全，打「4m」有明確的防守理由。"),
    ("gen-002", "西排名第 3，Q 值 **-0.54**，差距是 **0.752**。"),
])
def test_correct_sentences_pass(item, text):
    assert wrong(item, text) == []


def test_questions_and_hypotheticals_are_not_claims():
    assert wrong("gen-019", "如果打9s有 6 種、18 枚進張，你會怎麼選？") == []


def test_bold_no_longer_hides_a_wrong_number():
    assert wrong("gen-019", "打 **5p** 後有 **9 種、30 枚**有效進張。")


def test_autofix_works_on_bold_text():
    position = B.get("gen-019")
    payload = pos.diagnose(position, pos.ranking(position)[1]["tile"], 4)
    fixed, edits = autofix("### 牌效分析\n這是合理的一打。打 **9s** 後有 **9 種、16 枚**有效進張。西也可以考慮。", S.context_for(payload, position))
    assert "6 種 16 枚" in fixed and "*" not in fixed and wrong("gen-019", fixed) == []


def test_sentence_about_two_tiles_is_removed_not_rewritten():
    position = B.get("gen-019")
    payload = pos.diagnose(position, pos.ranking(position)[1]["tile"], 4)
    fixed, _ = autofix("### 牌效分析\n9s 是合理的一打，保留了不錯的彈性，值得記住這個形狀。打西或9s各有 6 種、18 枚。打 5p 後有 4 種、11 枚有效進張，比其他候選少。",
                       S.context_for(payload, position))
    assert fixed is None or "18 枚" not in fixed


def test_acceptance_tile_lists_are_checked():
    position = B.get("gen-019")
    best = pos.ranking(position)[0]["tile"]
    eff = pos.efficiency(position, best)
    names = [t["tile"] if isinstance(t, dict) else t for t in eff["tiles"]]
    assert wrong("gen-019", f"打 {best} 後有 {eff['kinds']} 種有效進張，共 {eff['count']} 枚。打 {best} 的有效進張是 {'、'.join(names)}。") == []
    assert wrong("gen-019", f"打 {best} 的有效進張是 {'、'.join(names[:-1])}。")
    assert wrong("gen-019", f"打 {best} 後有 {eff['kinds'] + 1} 種有效進張，共 {eff['count']} 枚。")
