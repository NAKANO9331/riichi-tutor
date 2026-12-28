"""測試一律寫到暫存資料庫，不碰學習者的紀錄。"""
import os
import tempfile

os.environ["RIICHI_TUTOR_DB"] = os.path.join(tempfile.mkdtemp(), "learning.sqlite3")
for _name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "COACH_API_KEY", "COACH_MODEL"):
    os.environ.pop(_name, None)
