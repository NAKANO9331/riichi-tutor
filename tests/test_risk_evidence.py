"""攻守證據：牌名對應與分類規則。"""
from src.riichi_tutor.diagnosis.risk_evidence import classify, mjai_to_action
from src.riichi_tutor.engine.model_wrapper import TILE_NAMES


def test_mjai_names_map_to_action_indices():
    for index, name in enumerate(TILE_NAMES):
        assert mjai_to_action(name) == index
    assert [mjai_to_action(name) for name in ("5mr", "5pr", "5sr")] == [34, 35, 36]


def evidence(attack_loss, defense_loss, supports_choice=False):
    return {"attack_loss": attack_loss, "defense_loss": defense_loss, "supports_choice": supports_choice}


def test_classify_by_larger_loss():
    assert classify(evidence(0.0, 0.1)) == "防守失誤"     # 打牌後價值相同，差在放銃風險
    assert classify(evidence(0.8, 0.1)) == "牌效問題"
    assert classify(evidence(0.8, 0.1, supports_choice=True)) == "評分有分歧"


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("passed", name)
