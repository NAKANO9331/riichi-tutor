"""介面翻譯：語言選單、術語表與排除清單要和頁面對得上。"""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "src/riichi_tutor/web/static"
SCRIPT = (STATIC / "i18n.js").read_text(encoding="utf-8")
PAGE = (STATIC / "index.html").read_text(encoding="utf-8")


def glossary(language):
    block = re.search(rf"{language}: `(.*?)`", SCRIPT, re.S)[1]
    return dict(line.strip().split("=") for line in block.strip().splitlines())


def test_library_is_only_loaded_on_demand():
    assert "vendor/translate.js" not in PAGE
    assert (STATIC / "vendor/translate.js").is_file()


def test_every_language_has_the_same_terms():
    assert glossary("english").keys() == glossary("japanese").keys()


def test_ignored_ids_exist_on_the_page():
    ids = re.findall(r'"([^"]+)"', re.search(r"IGNORED_IDS = \[(.*?)\]", SCRIPT)[1])
    assert "reason" in ids and "account-status" in ids
    for name in ids:
        assert f'id="{name}"' in PAGE, name
