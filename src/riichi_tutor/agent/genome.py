"""可進化的設定（genome）與版本庫。

genome 是純資料，只有四個欄位可以變：
  harness   重寫次數、何時動用自動修正
  rules     自學的說法句型（只會增加檢查）
  lessons   提示裡的提醒（只能從 LESSONS 選，不接受自由文字）
  planner   出題策略參數（影響學習者，必須由人核准）

驗證開關、防洩漏、可接受門檻、無 AI 檢核題的頻率都不在 genome 裡，任何進化都改不到。
validate() 會拒絕未知欄位與超出範圍的值，所以就算版本檔被改壞也不會放寬安全檢查。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import claims as claim_check
from . import tiles
from .claims import Claim

HARNESS_SPACE = {"max_revisions": (0, 1, 2, 3), "repair_after": (0, 1, 2, 3)}
PLANNER_SPACE = {"scale": (2.0, 4.0, 8.0, 12.0, 16.0), "prior": (0.5, 1.0, 2.0, 4.0)}
MAX_LESSONS, MAX_RULES = 4, 60

LESSONS = {
    "genbutsu": "寫「現物」前先查 safety_facts：只有立直者打過的那張牌本身才是現物。",
    "suji": "寫「筋」前先查 safety_facts 的 suji 欄位，不要自己推算。",
    "unprotected": "說某張牌沒有保護前，先確認它既不是現物也不是筋。",
    "shanten": "向聽數直接抄 analyze_discards 的 shanten_after，注意是哪一張牌打出後的結果。",
    "acceptance": "有效進張的種數與枚數直接抄 analyze_discards，不要自己數。",
    "deal_in": "放銃率要抄同一張牌的 deal_in_percent，不要拿別張牌的數字。",
    "recommended": "推薦打法只有一張，就是 analyze_discards 的 best 欄位。",
    "q_value": "每個 Q 值都要對到同一張牌，寫完再逐一比對牌名與數字。",
    "rank_line": "候選清單依 rank 欄位排列，名次、牌名、Q 值要一起抄。",
    "gap": "差距等於推薦打法的 Q 減你的選擇的 Q，直接用任務資料的 q_gap。",
}

DEFAULT = {"version": 0, "parent": None, "change": "default",
           "harness": {"max_revisions": 2, "repair_after": 1},
           "rules": [], "lessons": [], "planner": {"scale": 8.0, "prior": 1.0},
           "blocked": [], "evidence": {}}

# ---------------------------------------------------------------- 自學句型

SLOT = re.compile(r"⟨([TN])⟩")
NUMBER = r"([-−]?\d+(?:\.\d+)?)"
RULE_KINDS = {
    "T": ("genbutsu", "suji", "unprotected", "recommended"),
    "TN": ("shanten", "q_value", "deal_in", "rank_line"),
    "TNN": ("acceptance",),
    "N": ("gap", "rank", "turn"),
}
CLAUSE = re.compile(r"[^，。；\n]+")


def slots_of(template: str) -> str:
    return "".join(SLOT.findall(template))


@lru_cache(maxsize=1024)
def _compile(template: str) -> re.Pattern:
    parts, index = [], 0
    for match in SLOT.finditer(template):
        parts.append(re.escape(template[index:match.start()]))
        parts.append(f"({claim_check.TILE})" if match.group(1) == "T" else NUMBER)
        index = match.end()
    parts.append(re.escape(template[index:]))
    body = r"\s*".join(part.replace(r"\ ", r"\s*") for part in parts)
    # 只比對完整子句，避免把句子的一部分誤認成說法
    return re.compile(rf"(?<![^，。；\n])\s*(?:-\s*)?({body})(?=\s*(?:[，。；\n]|$))")


def templatize(clause: str) -> tuple[str, list, list] | None:
    """把子句抽象成句型：「切掉 3s 之後還差 1 步」→「切掉 ⟨T⟩ 之後還差 ⟨N⟩ 步」。"""
    clause = re.sub(r"^\s*(?:-\s*)?", "", clause).strip()
    found, numbers = [], []

    def tile_slot(match):
        found.append(tiles.base(re.sub(r"^打\s*", "", match.group(0))))
        return "打 ⟨T⟩" if match.group(0).startswith("打") else "⟨T⟩"
    out = claim_check.TILE_TOKEN.sub(tile_slot, clause)

    def number_slot(match):
        numbers.append(match.group(0).replace("−", "-"))
        return "⟨N⟩"
    out = re.sub(r"\s+", " ", re.sub(NUMBER, number_slot, out))
    return (out, found, numbers) if slots_of(out) in ("T", "TN", "TNN", "N") else None


@dataclass(frozen=True)
class LearnedRule:
    template: str
    kind: str
    negated: bool = False
    swapped: bool = False            # 進張的枚數寫在種數前面
    stats: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def id(self) -> str:
        key = f"{self.template}|{self.kind}|{self.negated}|{self.swapped}"
        return "r-" + hashlib.sha256(key.encode()).hexdigest()[:10]

    def claim(self, tile: str | None, numbers: list, text: str = "", span: tuple = (0, 0)) -> Claim | None:
        value = True
        try:
            if self.kind == "acceptance":
                a, b = (int(n) for n in numbers)
                value = (b, a) if self.swapped else (a, b)
            elif self.kind in ("shanten", "rank_line", "rank", "turn"):
                value = int(numbers[0])
            elif self.kind == "deal_in":
                value = float(numbers[0])
            elif self.kind in ("q_value", "gap"):
                if "." not in numbers[0]:
                    return None
                value = numbers[0]
        except ValueError:                                # 整數欄位出現小數：不是這種說法
            return None
        return Claim(self.kind, tile, value, text, self.negated, span, self.id)

    def extract(self, text: str) -> list[Claim]:
        out = []
        for match in _compile(self.template).finditer(text):
            values = match.groups()[1:]
            order = slots_of(self.template)
            tile = next((tiles.base(v) for v, s in zip(values, order) if s == "T"), None)
            numbers = [v.replace("−", "-") for v, s in zip(values, order) if s == "N"]
            claim = self.claim(tile, numbers, match.group(1).strip(), match.span(1))
            if claim:
                out.append(claim)
        return out

    def to_dict(self) -> dict:
        return {"template": self.template, "kind": self.kind, "negated": self.negated, "swapped": self.swapped,
                "stats": self.stats}


def rules_of(genome: dict) -> tuple:
    return tuple(LearnedRule(**item) for item in genome["rules"])


# ---------------------------------------------------------------- 驗證與版本庫

def validate(genome: dict) -> dict:
    def need(ok, why):
        if not ok:
            raise ValueError(f"genome 不合法：{why}")
    need(isinstance(genome, dict) and set(genome) == set(DEFAULT), "欄位不符")
    need(isinstance(genome["version"], int) and genome["version"] >= 0, "version")
    for section, space in (("harness", HARNESS_SPACE), ("planner", PLANNER_SPACE)):
        need(set(genome[section]) == set(space), f"{section} 欄位不符")
        for key, allowed in space.items():
            value = genome[section][key]
            need(not isinstance(value, bool) and value in allowed, f"{section}.{key} 超出範圍")
    need(len(genome["lessons"]) <= MAX_LESSONS and set(genome["lessons"]) <= set(LESSONS), "lessons 只能從 LESSONS 選")
    need(len(set(genome["lessons"])) == len(genome["lessons"]), "lessons 重複")
    need(len(genome["rules"]) <= MAX_RULES, "rules 太多")
    for item in genome["rules"]:
        need(set(item) == {"template", "kind", "negated", "swapped", "stats"}, "rule 欄位不符")
        need(isinstance(item["template"], str) and 2 <= len(SLOT.sub("", item["template"]).strip())
             and len(item["template"]) <= 60, "rule 句型太短或太長")
        need(item["kind"] in RULE_KINDS.get(slots_of(item["template"]), ()), "rule 類型與欄位數不符")
    need(isinstance(genome["blocked"], list), "blocked")
    return genome


def _digest(genome: dict) -> str:
    return hashlib.sha256(json.dumps(genome, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class GenomeStore:
    """每個版本一個檔案、附雜湊；目前版本損毀時自動退回最近一個完好的版本。path=None 時只存在記憶體。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.events: list[str] = []
        self.journal: list[dict] = []
        self._memory: dict[int, dict] = {0: copy.deepcopy(DEFAULT)}
        self.current = self._memory[0]
        if self.path:
            self.path.mkdir(parents=True, exist_ok=True)
            self._load()

    def _file(self, version: int) -> Path:
        return self.path / f"v{version:05d}.json"

    def _load(self) -> None:
        journal = self.path / "journal.jsonl"
        if journal.exists():
            for line in journal.read_text(encoding="utf-8").splitlines():
                try:
                    self.journal.append(json.loads(line))
                except ValueError:                        # 寫到一半中斷的那一行
                    self.events.append("略過一行損毀的進化紀錄")
        latest = None
        for file in sorted(self.path.glob("v*.json")):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                genome = validate(data["genome"])
                if data["sha256"] != _digest(genome) or file != self._file(genome["version"]):
                    raise ValueError("雜湊不符")
            except (ValueError, KeyError, TypeError, OSError) as error:
                self.events.append(f"{file.name} 損毀（{error}），已略過")
                continue
            self._memory[genome["version"]] = genome
            latest = genome
        if latest:
            self.current = latest

    def next_version(self) -> int:
        numbers = list(self._memory)
        if self.path:                                      # 損毀的檔案也占用版本號，不覆寫
            numbers += [int(f.stem[1:]) for f in self.path.glob("v*.json") if f.stem[1:].isdigit()]
        return max(numbers) + 1

    def commit(self, genome: dict, change: str, evidence: dict) -> dict:
        new = copy.deepcopy(genome)
        new.update(version=self.next_version(), parent=self.current["version"], change=change, evidence=evidence)
        validate(new)
        if self.path:
            target = self._file(new["version"])
            temp = target.with_suffix(".tmp")
            temp.write_text(json.dumps({"sha256": _digest(new), "genome": new}, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(temp, target)                       # 原子寫入：中途斷電不會留下半個檔案
        self._memory[new["version"]] = new
        self.current = new
        self.log("promoted", version=new["version"], change=change, evidence=evidence)
        return new

    def get(self, version: int) -> dict:
        return self._memory[version]

    def log(self, event: str, **data) -> None:
        entry = {"t": round(time.time(), 1), "event": event, **data}
        self.journal.append(entry)
        if self.path:
            with open(self.path / "journal.jsonl", "a", encoding="utf-8") as file:
                file.write(json.dumps(entry, ensure_ascii=False) + "\n")
