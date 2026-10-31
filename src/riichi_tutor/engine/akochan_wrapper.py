"""第二評估模型：封裝 akochan，輸入 mjai 事件流，輸出每個候選動作的期望收支與放銃率。

akochan 為搜尋式 AI，評價由和了、放銃等機率推算而來，可拆成「打牌後的手牌價值」與
「這一打的放銃代價」，適合作為牌效／防守診斷的證據。授權僅限非營利研究，見 external/akochan/LICENSE。
"""
from __future__ import annotations
import json, os, subprocess, tempfile
from dataclasses import dataclass
from pathlib import Path

AKOCHAN_DIR = Path(os.getenv("AKOCHAN_DIR", Path(__file__).resolve().parents[3] / "external" / "akochan"))


@dataclass
class Candidate:
    moves: list[dict]            # mjai 動作；立直、鳴牌為兩步（例如 reach + dahai）
    total: float | None          # pt_exp_total：含放銃風險的總期望（順位點）；規則判斷時為 None
    after: float | None          # pt_exp_after：不計這一打放銃時，打牌後的期望
    deal_in_prob: float | None   # total_houjuu_hai_prob_now：這一打立即放銃的機率
    deal_in_value: float | None  # total_houjuu_hai_value_now：放銃時的期望（順位點）

    @property
    def label(self) -> str:
        return " ".join(f"{move['type']} {move.get('pai', '')}".strip() for move in self.moves)


def available() -> bool:
    return (AKOCHAN_DIR / "system.exe").is_file()


def at_decision_point(events: list[dict], player_id: int) -> bool:
    """akochan 只能評估自家摸牌後，或他家打牌／加槓後的局面。
    自家鳴牌後的打牌不算：akochan 只在鳴牌當下連同後續打牌一起評估。"""
    last = events[-1] if events else {}
    if last.get("actor") == player_id:
        return last.get("type") == "tsumo"
    return last.get("type") in ("dahai", "kakan")


def review(events: list[dict], player_id: int, timeout: float = 30) -> list[Candidate]:
    """events 須以 start_game、start_kyoku 開頭，並停在決策點（見 at_decision_point）。
    回傳依總期望由高到低排序的候選動作。手牌離聽牌太遠（4 向聽以上）時 akochan 改用規則判斷，
    只回傳一個推薦動作且不含評價（total 為 None），見 is_rule_based。"""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
        handle.write("\n".join(json.dumps(event, ensure_ascii=False) for event in events))
        log_path = handle.name
    try:
        result = subprocess.run(
            [str(AKOCHAN_DIR / "system.exe"), "mjai_log", log_path, str(player_id), str(len(events) - 1)],
            cwd=AKOCHAN_DIR,  # setup_mjai.json 與 params/ 以工作目錄相對路徑讀取
            env={**os.environ, "LD_LIBRARY_PATH": f"{AKOCHAN_DIR}:{os.getenv('LD_LIBRARY_PATH', '')}"},
            capture_output=True, text=True, timeout=timeout,
        )
    finally:
        os.unlink(log_path)
    lines = result.stdout.strip().split("\n")
    if result.returncode != 0 or "calculating review" not in lines:
        raise RuntimeError(f"akochan 評估失敗：{lines[-1] if lines else result.stderr.strip()}")
    candidates = [
        Candidate(
            moves=item["moves"],
            total=item["review"].get("pt_exp_total"),
            after=item["review"].get("pt_exp_after"),
            deal_in_prob=item["review"].get("total_houjuu_hai_prob_now"),
            deal_in_value=item["review"].get("total_houjuu_hai_value_now"),
        )
        for item in json.loads(lines[-1])
    ]
    return sorted(candidates, key=lambda candidate: float("-inf") if candidate.total is None else candidate.total, reverse=True)


def is_rule_based(candidates: list[Candidate]) -> bool:
    return all(candidate.total is None for candidate in candidates)


if __name__ == "__main__":
    # 範例牌譜第 182 行：西家已立直，北家（3）摸 9s 後的打牌選擇
    sample = [json.loads(line) for line in open(AKOCHAN_DIR / "haifu_log_sample.json")][:183]
    for candidate in review(sample, player_id=3):
        after = f"{candidate.after:7.2f}" if candidate.after is not None else "     — "
        print(f"{candidate.label:10s} 總期望 {candidate.total:7.2f}  打牌後 {after}  放銃率 {candidate.deal_in_prob or 0:6.1%}")
