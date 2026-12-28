"""agent 可以呼叫的工具。

設計原則（對應 harness 優化）：
- 一個工具只做一件事，回傳精簡的結構化 JSON，不回傳整段文字；
- 常一起用的查詢合併成一個工具（analyze_discards 一次給 Q 值、牌效與安全依據），減少往返；
- 工具分階段開放：作答前的教練拿不到任何評分，從工具層就杜絕答案外洩；
- 每次呼叫的結果記進 FactLedger，之後由 hook 檢查解說裡的數字是否都有出處。
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import position as pos
from . import tiles

SKILL_DIR = Path(__file__).resolve().parent / "skills"


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    fn: Callable[..., Any]
    timeout: float = 5.0

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


@dataclass
class FactLedger:
    """本輪所有工具輸出中出現過的數字與牌名，用來檢查解說是否忠於工具結果。"""
    numbers: set = field(default_factory=set)
    tiles: set = field(default_factory=set)
    records: list = field(default_factory=list)

    def add(self, name: str, result: Any) -> None:
        self.records.append({"tool": name, "result": result})
        self._walk(result)

    def _walk(self, value: Any) -> None:
        if isinstance(value, bool):
            return
        if isinstance(value, (int, float)):
            self.numbers.add(round(float(value), 4))
        elif isinstance(value, str):
            if value.replace("赤", "") in tiles.INDEX:
                self.tiles.add(tiles.base(value))
        elif isinstance(value, dict):
            for item in value.values():
                self._walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self._walk(item)


class ToolError(Exception):
    pass


TRANSIENT = (TimeoutError, ConnectionError, OSError, sqlite3.OperationalError)
MAX_ATTEMPTS = 3


def normalize_arguments(schema: dict, arguments: dict) -> tuple[dict, list[str]]:
    """依 schema 修正參數：牌名換標準寫法、該是清單卻給字串時拆開。回傳（新參數, 修正說明）。"""
    fixed, notes = dict(arguments or {}), []
    properties = schema.get("properties", {})
    for key, value in list(fixed.items()):
        spec = properties.get(key, {})
        new = value
        if spec.get("type") == "array" and isinstance(value, str):
            new = [part for part in re.split(r"[\s,，、]+", value) if part]
        if key == "tile":
            new = tiles.normalize_tile(new)
        elif key == "tiles_to_check" and isinstance(new, list):
            new = [tiles.normalize_tile(item) for item in new]
        if new != value:
            fixed[key] = new
            notes.append(f"{key}: {value!r} → {new!r}")
    return fixed, notes


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        self._tools = {tool.name: tool for tool in tools}
        self.events: list[dict] = []            # 自修復紀錄：修正過的參數、重試過的呼叫

    def names(self) -> list[str]:
        return list(self._tools)

    def subset(self, names) -> "ToolRegistry":
        view = ToolRegistry([self._tools[name] for name in names])
        view.events = self.events               # 子集共用同一份紀錄
        return view

    def specs(self) -> list[dict]:
        return [tool.spec() for tool in self._tools.values()]

    def call(self, name: str, arguments: dict, ledger: FactLedger | None = None) -> dict:
        """執行工具；錯誤轉成 {"error": ...} 回給模型，不讓整輪中斷。"""
        tool = self._tools.get(name)
        if tool is None:
            return {"error": f"沒有這個工具：{name}"}
        arguments, notes = normalize_arguments(tool.input_schema, arguments)
        if notes:
            self.events.append({"tool": name, "type": "arguments", "notes": notes})
        for attempt in range(1, MAX_ATTEMPTS + 1):
            started = time.perf_counter()
            try:
                result = tool.fn(**arguments)
                break
            except TRANSIENT as error:          # 工具都是唯讀查詢，重試沒有副作用
                self.events.append({"tool": name, "type": "retry", "attempt": attempt, "error": type(error).__name__})
                if attempt == MAX_ATTEMPTS:
                    return {"error": f"{name} 暫時無法使用（{type(error).__name__}）"}
                time.sleep(0.02 * 2 ** (attempt - 1))
            except Exception as error:  # noqa: BLE001  工具內部錯誤不能讓教學中斷
                return {"error": f"{type(error).__name__}: {error}"}
        elapsed = time.perf_counter() - started
        if elapsed > tool.timeout:          # 軟性逾時：結果太慢就當作失敗，讓模型改用其他做法
            return {"error": f"{name} 逾時（{elapsed:.1f}s）"}
        if ledger is not None:
            ledger.add(name, result)
        return result


def _percent(rate: float | None) -> float | None:
    return None if rate is None else round(rate * 100, 1)


def build_tools(backend, learners=None) -> ToolRegistry:
    """learners：LearnerStore（可省略，省略時 learner_profile 不可用）。"""

    def get_position(position_id: str) -> dict:
        return pos.public_view(backend.get(position_id))

    def analyze_discards(position_id: str, tiles_to_check: list[str]) -> dict:
        position = backend.get(position_id)
        order = pos.ranking(position)
        top = order[0]["q"]
        risk = position.get("risk_by_tile") or {}
        result = []
        for tile in tiles_to_check[:6]:
            name = tiles.base(tile)
            rank = next((i + 1 for i, item in enumerate(order) if item["tile"] == name), None)
            if rank is None:
                result.append({"tile": name, "error": "不是合法候選"})
                continue
            eff = pos.efficiency(position, name)
            item = {
                "tile": name, "rank": rank, "of": len(order), "q": order[rank - 1]["q"],
                "gap_to_best": round(top - order[rank - 1]["q"], 3),
                "shanten_after": eff["shanten_after"], "acceptance_kinds": eff["kinds"],
                "acceptance_count": eff["count"], "acceptance_tiles": eff["tiles"],
            }
            if name in risk:
                item["deal_in_percent"] = _percent(risk[name]["deal_in_rate"])
            safety = pos.safety_against(position, name)
            if safety:
                item["safety"] = [{k: v for k, v in info.items() if k in ("seat", "genbutsu", "suji", "honor", "visible_copies")}
                                  for info in safety]
            result.append(item)
        return {"position_id": position_id, "best": order[0]["tile"], "candidates": result}

    def safety_facts(position_id: str, tile: str) -> dict:
        position = backend.get(position_id)
        return {"tile": tiles.base(tile), "against": pos.safety_against(position, tile),
                "riichi_players": [position["players"][i]["seat"] for i in pos.riichi_players(position)]}

    def tile_efficiency(position_id: str, tile: str) -> dict:
        return pos.efficiency(backend.get(position_id), tile)

    def learner_profile(learner_id: str) -> dict:
        if learners is None:
            raise ToolError("沒有學習者資料")
        return learners.get(learner_id).summary()

    def load_skill(name: str) -> dict:
        path = SKILL_DIR / f"{name}.md"
        if not path.is_file() or path.parent != SKILL_DIR:
            raise ToolError(f"沒有這個技能檔：{name}（可用：{', '.join(p.stem for p in SKILL_DIR.glob('*.md'))}）")
        return {"name": name, "content": path.read_text(encoding="utf-8")}

    pid = {"type": "string", "description": "局面編號"}
    tile = {"type": "string", "description": "牌名，例如 5s、東"}
    return ToolRegistry([
        Tool("get_position", "取得作答前的公開局面（手牌、各家牌河、寶牌、合法候選），不含任何評分。",
             {"type": "object", "properties": {"position_id": pid}, "required": ["position_id"]}, get_position),
        Tool("analyze_discards",
             "揭曉後使用：一次取得多張候選的 Q 值名次、與首選的差距、打出後向聽與有效進張、放銃率估計與現物／筋。"
             "解說中的所有數字都必須來自這個工具，不要自己推算。",
             {"type": "object", "properties": {"position_id": pid,
                                               "tiles_to_check": {"type": "array", "items": tile, "maxItems": 6}},
              "required": ["position_id", "tiles_to_check"]}, analyze_discards),
        Tool("safety_facts", "某張牌對每位立直者是否為現物、筋，以及場上已見枚數（事實，不是機率）。",
             {"type": "object", "properties": {"position_id": pid, "tile": tile}, "required": ["position_id", "tile"]},
             safety_facts),
        Tool("tile_efficiency", "打出某張牌後的向聽數與有效進張（種類、枚數、哪些牌）。",
             {"type": "object", "properties": {"position_id": pid, "tile": tile}, "required": ["position_id", "tile"]},
             tile_efficiency),
        Tool("learner_profile", "學習者的三項能力掌握度、錯誤類型分布、近期表現與目前的提示層級。",
             {"type": "object", "properties": {"learner_id": {"type": "string"}}, "required": ["learner_id"]},
             learner_profile),
        Tool("load_skill", "載入教學技能檔：reason_rubric（理由評分標準）、explanation_style（依段位與提示層級的寫法）、"
             "reverse_questions（反向題出法）、socratic（作答前的提問方式）。",
             {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}, load_skill),
    ])


PRE_REVEAL = ("get_position", "safety_facts", "learner_profile", "load_skill")
POST_REVEAL = ("analyze_discards", "safety_facts", "tile_efficiency")          # 寫法直接寫在提示裡；學習者資料與技能檔對單題解說沒有幫助，只會多花 token


def compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
