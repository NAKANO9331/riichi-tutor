"""牌的基本計算：向聽、有效進張、現物與筋。

純函式、不依賴 pymahjong／torch，讓 agent 的工具與驗證器在任何環境都能執行。
向聽演算法與 app.shanten 相同（一般形＋七對子＋國士），測試會交叉比對。
"""
from __future__ import annotations

from collections import Counter
import re
from functools import lru_cache

TILE_NAMES = (
    [f"{i}m" for i in range(1, 10)]
    + [f"{i}p" for i in range(1, 10)]
    + [f"{i}s" for i in range(1, 10)]
    + ["東", "南", "西", "北", "白", "發", "中"]
)
INDEX = {name: index for index, name in enumerate(TILE_NAMES)}
TERMINALS = (0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33)


def base(name: str) -> str:
    """赤五視為一般五。"""
    return name.replace("赤", "")


def tile_index(name: str) -> int:
    try:
        return INDEX[base(name)]
    except KeyError as error:
        raise ValueError(f"未知的牌：{name}") from error


def counts_of(tiles) -> list[int]:
    counts = [0] * 34
    for tile in tiles:
        counts[tile_index(tile)] += 1
    if max(counts) > 4:
        raise ValueError("同一種牌超過四張")
    return counts


def is_honor(name: str) -> bool:
    return tile_index(name) >= 27


def rank(name: str) -> int | None:
    index = tile_index(name)
    return None if index >= 27 else index % 9 + 1


@lru_cache(maxsize=200_000)
def _blocks(counts: tuple, suited: bool) -> tuple:
    """單一花色能組出的（面子數, 有無雀頭, 搭子數）；同樣的面子與雀頭只留搭子最多的。

    四種花色彼此獨立，分開算再合併；同花色的牌型重複率很高，快取效果遠比整手牌好。
    """
    size, best = len(counts), {}
    counts = list(counts)

    def walk(index, melds, pairs, shapes):
        while index < size and counts[index] == 0:
            index += 1
        if index == size:
            if shapes > best.get((melds, pairs), -1):
                best[(melds, pairs)] = shapes
            return
        counts[index] -= 1
        walk(index, melds, pairs, shapes)
        counts[index] += 1
        if counts[index] >= 3:
            counts[index] -= 3
            walk(index, melds + 1, pairs, shapes)
            counts[index] += 3
        if suited and index <= 6 and counts[index + 1] and counts[index + 2]:
            for offset in range(3):
                counts[index + offset] -= 1
            walk(index, melds + 1, pairs, shapes)
            for offset in range(3):
                counts[index + offset] += 1
        if counts[index] >= 2:
            counts[index] -= 2
            if pairs == 0:
                walk(index, melds, 1, shapes)
            walk(index, melds, pairs, shapes + 1)
            counts[index] += 2
        for gap, limit in ((1, 7), (2, 6)):
            if suited and index <= limit and counts[index + gap]:
                counts[index] -= 1
                counts[index + gap] -= 1
                walk(index, melds, pairs, shapes + 1)
                counts[index] += 1
                counts[index + gap] += 1

    walk(0, 0, 0, 0)
    return tuple((m, p, s) for (m, p), s in best.items())


@lru_cache(maxsize=65536)
def _shanten(counts: tuple, open_melds: int) -> int:
    combined = {(0, 0): 0}
    for start, end, suited in ((0, 9, True), (9, 18, True), (18, 27, True), (27, 34, False)):
        merged = {}
        for (m0, p0), s0 in combined.items():
            for m1, p1, s1 in _blocks(counts[start:end], suited):
                if p0 + p1 <= 1:
                    key = (m0 + m1, p0 + p1)
                    merged[key] = max(merged.get(key, -1), s0 + s1)
        combined = merged
    best = min(8 - (m + open_melds) * 2 - min(s, 4 - m - open_melds) - p for (m, p), s in combined.items())
    best = min(best, 8)
    if open_melds == 0:
        pairs = sum(count >= 2 for count in counts)
        distinct = sum(count > 0 for count in counts)
        seven_pairs = 6 - pairs + max(0, 7 - distinct)
        terminal_types = sum(counts[index] > 0 for index in TERMINALS)
        terminal_pair = any(counts[index] >= 2 for index in TERMINALS)
        return min(best, seven_pairs, 13 - terminal_types - int(terminal_pair))
    return best


def shanten(counts, open_melds: int = 0) -> int:
    return _shanten(tuple(counts), open_melds)


def acceptance(hand, discard: str, visible=(), open_melds: int = 0) -> dict:
    """打出 discard 後的向聽數與有效進張。

    visible 是場上看得到的牌（牌河、副露、寶牌指示牌）；枚數 = 4 − 手牌 − 已見 − 打出的那張，
    不知道他家暗牌，所以是可能摸到的上限，與 app.tile_acceptance 的定義相同。"""
    counts = counts_of(hand)
    discard_index = tile_index(discard)
    if counts[discard_index] == 0:
        raise ValueError(f"手牌沒有 {discard}")
    seen = counts_of(visible) if visible else [0] * 34
    counts[discard_index] -= 1
    after = shanten(counts, open_melds)
    tiles, total = [], 0
    for index in range(34):
        left = 4 - counts[index] - seen[index] - (index == discard_index)
        if left <= 0:
            continue
        counts[index] += 1
        if shanten(counts, open_melds) < after:
            tiles.append(TILE_NAMES[index])
            total += left
        counts[index] -= 1
    return {"tile": discard, "shanten_after": after, "kinds": len(tiles), "count": total, "tiles": tiles}


def dora_from_indicator(name: str) -> str:
    index = tile_index(name)
    if index < 27:
        return TILE_NAMES[index - index % 9 + (index % 9 + 1) % 9]
    if index < 31:
        return TILE_NAMES[27 + (index - 27 + 1) % 4]
    return TILE_NAMES[31 + (index - 31 + 1) % 3]


def suji_of(name: str) -> set[str]:
    """與 name 同筋的牌（例如 4m → 1m、7m）。字牌沒有筋。"""
    index = tile_index(name)
    if index >= 27:
        return set()
    r = index % 9 + 1
    suit = name[-1] if not name.startswith("赤") else name[-1]
    return {f"{x}{suit}" for x in (r - 3, r + 3) if 1 <= x <= 9}


def safety(tile: str, river, riichi_after: int | None = None, visible=()) -> dict:
    """對一家進攻者而言，tile 的安全依據。

    river：該家的牌河（依序）；riichi_after：立直宣言牌在牌河中的位置（None 代表未立直）。
    現物 = 該家打過的牌；筋 = 對方打過的牌中，有與 tile 構成兩面筋關係的（只看數牌）。
    回傳的是可驗證的事實，不是放銃率估計。"""
    name = base(tile)
    discarded = [base(item) for item in river]
    genbutsu = name in discarded
    after_riichi = (
        riichi_after is not None and name in discarded[riichi_after:]
    )
    suji = bool(not is_honor(name) and any(other in discarded for other in suji_of(name)))
    seen = Counter(base(item) for item in visible)[name]
    return {
        "tile": name,
        "genbutsu": genbutsu,
        "genbutsu_after_riichi": after_riichi,
        "suji": suji and not genbutsu,
        "honor": is_honor(name),
        "visible_copies": seen,
    }


# 模型常見的非標準牌名
SUIT_WORDS = {"萬": "m", "万": "m", "筒": "p", "餅": "p", "饼": "p", "索": "s", "條": "s", "条": "s"}
CHINESE_DIGITS = {c: str(i + 1) for i, c in enumerate("一二三四五六七八九")}
HONOR_WORDS = {"E": "東", "S": "南", "W": "西", "N": "北", "P": "白", "F": "發", "C": "中",
               "東風": "東", "南風": "南", "西風": "西", "北風": "北", "东": "東", "发": "發", "紅中": "中", "白板": "白"}


def normalize_tile(value):
    """5萬、五萬、0m、東風、E → 標準牌名；看不懂就原樣返回，由工具回報錯誤。"""
    if not isinstance(value, str):
        return value
    name = value.strip()
    if name.replace("赤", "") in INDEX:
        return name
    if name in HONOR_WORDS:
        return HONOR_WORDS[name]
    match = re.fullmatch(r"(?:赤|紅)?([0-9一二三四五六七八九])\s*([mpsMPS萬万筒餅饼索條条])", name)
    if match:
        digit = CHINESE_DIGITS.get(match.group(1), match.group(1))
        return ("5" if digit == "0" else digit) + SUIT_WORDS.get(match.group(2), match.group(2).lower())
    return value
