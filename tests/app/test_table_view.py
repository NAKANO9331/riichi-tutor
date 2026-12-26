"""牌桌畫面需要的資料：副露擺法，以及前端腳本與頁面是否對得上。"""
import re
from pathlib import Path
from types import SimpleNamespace

from riichi_tutor.web.views import meld_tiles

STATIC = Path(__file__).resolve().parents[2] / "src/riichi_tutor/web/static"


def group(text, tiles, take):
    return SimpleNamespace(
        to_string=lambda: text, take=take,
        tiles=[SimpleNamespace(tile=tile, red_dora=False) for tile in tiles],
    )


def sideways(tiles):
    return [index for index, tile in enumerate(tiles) if tile.get("sideways")]


def test_called_tile_position_shows_who_it_came_from():
    for take in (0, 1, 2):  # 上家、對家、下家
        assert sideways(meld_tiles(group("1m1m(1m)", [0, 0, 0], take))) == [take]


def test_chi_puts_called_tile_first():
    tiles = meld_tiles(group("6m(7m)8m", [5, 6, 7], 1))
    assert [tile["code"] for tile in tiles] == ["7m", "6m", "8m"]
    assert sideways(tiles) == [0]


def test_three_kinds_of_kan():
    closed = meld_tiles(group("6p**6p", [14] * 4, 0))
    assert [bool(tile.get("down")) for tile in closed] == [True, False, False, True]
    assert sideways(closed) == []
    assert sideways(meld_tiles(group("2z2z(2z)", [28] * 4, 2))) == [3]
    added = meld_tiles(group("4p4p4p4p", [12] * 4, 2))
    assert sideways(added) == [2] and added[3]["added"]


def test_every_element_the_script_looks_up_exists():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    ids = set(re.findall(r'id="([^"]+)"', page))
    assert set(re.findall(r'getElementById\("([^"]+)"\)', script)) <= ids
    for seat in ("south", "east", "north", "west"):
        assert {f"{seat}-river", f"{seat}-wall", f"{seat}-riichi", f"{seat}-fuuro", f"{seat}-score"} <= ids
