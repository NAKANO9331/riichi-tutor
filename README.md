# riichi-tutor

立直麻將自適應教學系統。不只告訴你「該打哪張」，還會告訴你**差多少、錯在牌效還是防守**，並依你的弱點出下一題。

- **何切練習**：作答前隱藏答案，出牌後揭曉所有候選的評分、有效進張與攻守估計，附詳細解說
- **機器人對戰**：與三家機器人打東風戰，終局統一複盤
- **練習統計**：一致率走勢、錯誤類型、各階段表現
- **帳號**：學習紀錄存在本機，可登入跨瀏覽器使用

## 開啟系統

環境：Linux 或 WSL2（Ubuntu 22.04）、Python 3.10 以上。

```bash
# 1. 下載專案
git clone --recursive https://github.com/NAKANO9331/riichi-tutor.git
cd riichi-tutor

# 2. 安裝套件（先裝 CPU 版 PyTorch，避免下載數 GB 的 GPU 版）
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -e .

# 3. 下載模型權重（約 48 MB）
python3 scripts/download_weights.py

# 4. 啟動
python3 -m src.riichi_tutor.app
```

瀏覽器打開 **http://127.0.0.1:7860** 即可使用，按 `Ctrl+C` 關閉。

### 選用功能

```bash
# 攻守評估器：讓錯誤分類更準確（約 3–5 分鐘，不需要 root）
bash scripts/build_akochan.sh

# 文字教練：設定 Gemini API Key 後，解說改由 AI 生成（不設定時使用內建解說）
export GEMINI_API_KEY="你的 API Key"
```

### 執行測試

```bash
bash scripts/run_tests.sh
```

## 參考的開源專案

- [akochan](https://github.com/critter-mj/akochan)
- [Mortal](https://github.com/Equim-chan/Mortal)
