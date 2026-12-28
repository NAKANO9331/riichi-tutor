"""從自然句子抽出說法：先找句中的主詞（哪張牌），再把後面的數字與事實歸給它。

claims.PATTERNS 認的是固定句型；真正的模型寫法多變（粗體、「中」、一向聽、5 種、15 枚、三張牌一起講），
那些句子原本會整句沒被檢查就放行。這裡只處理歸屬明確的說法，問句、假設句與看不出主詞的一律略過，寧可漏掉也不誤判。
"""
from __future__ import annotations

import re

HONOR = "東南西北白發中"
NUM = {"零": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6}
_T = rf"(?:赤?[1-9][mps]|[{HONOR}](?![家風方側圈場間央]))"
_LIST = rf"{_T}(?:\s*(?:、|和|與|或|及|以及)\s*(?:打(?:出)?\s*)?{_T})*"
SUBJECT = re.compile(rf"(?P<verb>(?:打出?|切出?|選擇?|首選(?:是|為)?|推薦(?:打法)?(?:是|為)?|候選)\s*)(?:打\s*)?(?P<a>{_LIST})"
                     rf"|(?<![\u4e00-\u9fff0-9a-z])(?P<b>(?:赤?[1-9][mps]|[{HONOR}](?=\s|既|並|皆|都|不|沒|評|Q|排|名次|的|有|也|則|對|是|為|仍|後|屬|[^\u4e00-\u9fff]|$))(?:\s*(?:、|和|與|或|及)\s*(?:打\s*)?{_T})*)"
                     rf"|(?P<c>赤?[1-9][mps](?:\s*(?:、|和|與|或|及)\s*(?:打\s*)?{_T})*)")
OBJECT = re.compile(r"(?:比起?|跟|與|和|優於|多於|少於|高於|低於|而非|而不是|不如|勝過|相較(?:於)?|相對於|包含|包括|裡有|出的?|：|:|改|換成|摸到?|摸進)\s*(?:推薦|首選|你選?的?|打|選)*\s*$")
ATTR = re.compile(
    r"(?P<sh>(?:\d|[一二兩三四五六])\s*向聽)"
    r"|(?P<ac>\d+\s*種\s*(?:有效)?(?:進張|牌)?\s*[、，,]?\s*(?:共|合計)?\s*\d+\s*枚)"
    rf"|(?P<list>進張(?:牌)?\s*(?:分別|都|同樣|就|則)*\s*(?P<part>包括|包含)?\s*(?:是|為|有)?\s*[：:]?\s*(?P<tiles>{_T}(?:\s*(?:、|和|與|及)\s*{_T})+))"
    r"|(?P<q>Q\s*值?\s*(?:都|同樣|同|也|則|各|皆)*\s*(?:為|是|：|:)?\s*[-−]?\d+(?:\.\d+)?)"
    r"|(?P<gap>(?:差距|相差|的?差)\s*(?:都|皆|也|各|同樣|只有|僅|約|為|是|：|:|\s)*\d+\.\d+)"
    r"|(?P<rank>(?:排名?|名次|排在|位居)\s*(?:為|是|在|都|列)?\s*第\s*\d+|第\s*\d+\s*(?:名|/))"
    r"|(?P<deal>放銃率[^0-9。；;！？\n%打]{0,14}(?:\d+(?:\.\d+)?\s*%|\d+\.\d+(?!\d)))"
    r"|(?P<safe>(?:(?:並|也|都|皆|均|就|同樣)*\s*(?P<neg>不是|並非|不屬於|沒有|非)?\s*(?:是|為|屬於)?\s*(?:對?(?P<seat>[東南西北])家的?|立直者的)?\s*(?P<what>現物或筋|現物|筋(?![的上]))))")
SKIP = re.compile(r"[？?]|如果|假如|要是|倘若|若|假設|是否|哪(?:張|些|一|個)|如何|下次|通常|一般")
SENTENCE = re.compile(r"[^。\n；;！]+[。；;！]?")


def clean(text: str) -> str:
    """去掉粗體等標記與包住牌名的引號，數字之間的標點不變。驗證與顯示都用清過的版本。"""
    text = re.sub(r"\*\*|__|`", "", text)
    text = re.sub(rf"「\s*({_T}(?:\s*[、，]\s*{_T})*)\s*」", r" \1 ", text)
    return text


def _tiles(raw: str) -> list[str]:
    return [t.replace("赤", "") for t in re.findall(_T, raw)]


def _int(raw: str) -> int:
    m = re.search(r"\d", raw)
    return int(m[0]) if m else NUM[raw.strip()[0]]


def scan(text: str):
    """逐一產生 (kind, tile, value, raw, span, negated, shared)；shared 表示同一段文字同時在說好幾張牌。"""
    for s in SENTENCE.finditer(text):
        body, base = s.group(0), s.start()
        if SKIP.search(body) or body.lstrip().startswith("#"):
            continue
        # 一句只有一個主詞時，「兩者」「三個候選」之類的說法不處理
        marks = [(m.start(), "attr", m) for m in ATTR.finditer(body)]
        lists = [m.span("tiles") for _, _, m in marks if m.group("list")]          # 列出來的進張不是下一個主詞
        marks += [(m.start(), "subj", m) for m in SUBJECT.finditer(body) if not any(a <= m.start() < b for a, b in lists)]
        subject: list[str] = []
        pending: list[str] = []
        for _, kind, m in sorted(marks, key=lambda x: (x[0], x[1] == "attr")):
            if kind == "subj":
                found = _tiles(m.group("a") or m.group("b") or m.group("c"))
                before = body[:m.start()]
                if OBJECT.search(before) and subject:
                    pending = found
                    continue
                subject, pending = found, []
                continue
            if not subject:
                continue
            raw, span = m.group(0), (base + m.start(), base + m.end())
            near = body[max(0, m.start() - 12):m.start()]
            if m.group("sh"):
                if re.search(r"原本|目前|現在|由|從|不會|避免|保持在?$", near):
                    continue
                for t in subject:
                    yield "shanten", t, _int(raw), raw, span, False, len(subject) > 1
            elif m.group("ac"):
                a, b = map(int, re.findall(r"\d+", raw))
                for t in subject:
                    yield "acceptance", t, (a, b), raw, span, False, len(subject) > 1
            elif m.group("list"):
                if m.group("part"):
                    continue                               # 「包括」可能只舉幾張，不當成完整清單
                for t in subject:
                    yield "accept_tiles", t, tuple(_tiles(m.group("tiles"))), raw, span, False, len(subject) > 1
            elif m.group("q"):
                for t in subject:
                    yield "q_value", t, re.search(r"[-−]?\d+(?:\.\d+)?$", raw)[0].replace("−", "-"), raw, span, False, len(subject) > 1
            elif m.group("gap"):
                if pending or len(subject) != 1 or re.search(r"兩者|兩張|三者|彼此|之間", near):
                    continue
                yield "gap", subject[0], re.search(r"\d+\.\d+$", raw)[0], raw, span, False, len(subject) > 1
            elif m.group("rank"):
                if len(subject) == 1:
                    yield "rank_line", subject[0], int(re.search(r"\d+", raw)[0]), raw, span, False, len(subject) > 1
            elif m.group("deal"):
                for t in subject:
                    yield "deal_in", t, float(re.search(r"(\d+(?:\.\d+)?)\s*%?$", raw)[1]), raw, span, False, len(subject) > 1
            elif m.group("safe"):
                if not re.search(r"是|為|屬於|非", raw):
                    continue                               # 「以現物應對」「優先採取現物」不是在說這張牌
                for what in ("genbutsu", "suji") if m.group("what") == "現物或筋" and m.group("neg") else () if m.group("what") == "現物或筋" \
                        else ("genbutsu",) if m.group("what") == "現物" else ("suji",):
                    for t in subject:
                        yield what, t, m.group("seat") or True, raw, span, bool(m.group("neg")), len(subject) > 1
