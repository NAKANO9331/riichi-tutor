"""牌名、動作與模式名稱。"""

TILE_NAMES = (
    [f"{i}m" for i in range(1, 10)]
    + [f"{i}p" for i in range(1, 10)]
    + [f"{i}s" for i in range(1, 10)]
    + ["東", "南", "西", "北", "白", "發", "中"]
)
ACTION_NAMES = TILE_NAMES + ["赤5m", "赤5p", "赤5s"]
ACTION_NAMES += ["吃（左）", "吃（中）", "吃（右）", "吃（左）", "吃（中）", "吃（右）", "碰", "碰", "暗槓", "明槓", "加槓", "立直", "榮和", "自摸", "九種九牌", "不立直", "略過鳴牌"]
WIND_NAMES = ["東", "南", "西", "北"]
PRACTICE_MODE = "練習模式（作答後揭曉 Q 值）"
BATTLE_MODE = "機器人對戰（終局統一複盤）"
# pymahjong 座位依打牌順序 0→1→2→3；下家（1）在自家右手邊，上家（3）在左手邊
UI_SEATS = ["south", "east", "north", "west"]
HONOR_CODES = ["E", "S", "W", "N", "P", "F", "C"]
