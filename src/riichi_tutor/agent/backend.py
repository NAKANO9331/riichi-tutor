"""局面來源。

FixtureBackend：讀離線題庫（替身評分），用於測試、評測與沒有引擎的環境。
LiveBackend：把系統的牌局狀態（app.make_state 產生的 state）轉成 agent 的局面，
Q 值來自 VLOG-CQL、攻守估計來自 akochan；需要 pymahjong 與模型權重，延遲匯入。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from . import position as pos
from . import tiles
from ..game.constants import ACTION_NAMES

DATA = Path(__file__).resolve().parent / "bank" / "positions.json"


class FixtureBackend:
    def __init__(self, path: Path | str = DATA):
        items = json.loads(Path(path).read_text(encoding="utf-8"))
        self._positions = {item["id"]: pos.validate(item) for item in items}

    def ids(self) -> list[str]:
        return list(self._positions)

    def get(self, position_id: str) -> dict:
        try:
            return self._positions[position_id]
        except KeyError as error:
            raise KeyError(f"沒有這個局面：{position_id}") from error

    def sample(self, rng: random.Random, *, skill: str | None = None, stage: str | None = None,
               tag: str | None = None, exclude=()) -> dict:
        """依條件抽題；條件太嚴時逐步放寬（先放寬巡目，再放寬能力），保證有題可出。"""
        pool = [p for p in self._positions.values() if p["id"] not in exclude]
        for relax in range(3):
            chosen = [
                p for p in pool
                if (tag is None or tag in p.get("tags", []))
                and (skill is None or relax >= 2 or _skill(p) == skill)
                and (stage is None or relax >= 1 or p["stage"] == stage)
            ]
            if chosen:
                return rng.choice(chosen)
        return rng.choice(pool or list(self._positions.values()))


def _dedupe(ranking: list[dict]) -> list[dict]:
    """赤五與一般五合併為同一個候選，保留較高的 Q 值。"""
    best: dict[str, float] = {}
    for item in ranking:
        name = tiles.base(item["tile"])
        best[name] = max(best.get(name, float("-inf")), float(item["q"]))
    return [{"tile": name, "q": q} for name, q in sorted(best.items(), key=lambda kv: -kv[1])]


def _skill(position: dict) -> str:
    if pos.riichi_players(position):
        return "攻守"
    if position["stage"] == "後盤":
        return "場況"
    return "牌效"


class LiveBackend:
    """包裝 app 的牌局狀態。只有在完整安裝（pymahjong、權重、akochan）時才可用。"""

    def __init__(self):
        from ..coaching import payload, risk_evidence  # 延遲匯入：載入時會初始化引擎
        self.build_payload, self.risk = payload.analysis_payload, risk_evidence
        self._positions: dict[str, dict] = {}

    def register(self, position_id: str, state: dict) -> dict:
        best = state["best"]
        payload = self.build_payload(state, best, with_evidence=False)
        risk_by_tile = {}
        evaluations = self.risk.evaluate_discards(state["env"]) or {}
        for action, candidate in evaluations.items():
            name = tiles.base(ACTION_NAMES[action])
            view = self.risk._summary(candidate)
            risk_by_tile.setdefault(name, view)
        position = {
            "id": position_id,
            "round": payload["round"], "stage": payload["stage"], "turn_number": payload["turn_number"],
            "tiles_remaining": payload["tiles_remaining"], "dora_indicators": payload["dora_indicators"],
            "hand": payload["hand"], "own_open_melds": payload["own_open_melds"], "players": payload["players"],
            "legal_discards_by_q": _dedupe(payload["legal_discards_by_q"]),
            "risk_by_tile": risk_by_tile, "tags": [],
        }
        self._positions[position_id] = pos.validate(position)
        return position

    def get(self, position_id: str) -> dict:
        return self._positions[position_id]

    def ids(self) -> list[str]:
        return list(self._positions)
