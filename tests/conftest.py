"""測試一律寫到暫存資料庫，不碰學習者的紀錄。"""
import os
import tempfile

os.environ["RIICHI_TUTOR_DB"] = os.path.join(tempfile.mkdtemp(), "learning.sqlite3")
os.environ.pop("GEMINI_API_KEY", None)
