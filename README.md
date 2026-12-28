# riichi-tutor

立直麻將教學 agent：引擎算出每張牌的評分，語言模型負責解說。

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-VLOG--CQL-EE4C2C?logo=pytorch&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-server-444)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)

![練習畫面](docs/images/practice.jpg)

## 功能

- **何切練習**：先作答，再看所有候選的評分、進張與攻守解說；理由當場評分，解說有錯可以回報重算
- **檢核題**：每五題一題不給提示與答案，量學習者自己打的程度
- **機器人對戰**：東風戰，終局統一複盤
- **練習統計**：能力、錯誤類型、檢核題與一般題的對照
- **介面翻譯**：可切換 English、日本語；選了才會載入 translate.js，並把介面文字送到 Microsoft 翻譯

## 架構

```mermaid
flowchart LR
  UI[3D 牌桌<br/>HTML / CSS / JS] <--> API[FastAPI]
  API --> Engine[引擎<br/>VLOG-CQL · akochan]
  Engine --> Payload[評分與攻守證據]
  Payload --> LLM[Gemini 寫解說]
  LLM --> Verify{逐句核對}
  Payload --> Verify
  Verify -- 通過 --> UI
  Verify -- 有錯 --> Fix[自動修正 / 重寫 / 內建解說]
  Fix --> UI
  Verify -- 錯誤紀錄 --> Evals[回歸集與自動評測]
```

## 相關技術

| 層 | 技術 |
|---|---|
| Agent | 自製 harness（工具呼叫、hook、重寫與退路）、Gemini API、MCP server |
| 決策引擎 | PyTorch（VLOG-CQL）、pymahjong、akochan（C++） |
| 後端 | Python、FastAPI、Uvicorn、SQLite |
| 前端 | 原生 HTML / CSS 3D / JavaScript，無框架 |
| 品質 | pytest、變異測試、蛻變測試、配對 bootstrap、GitHub Actions 回歸門檻 |

## 專案結構

```
src/riichi_tutor/
├── agent/      教練 agent：harness、工具、驗證、自修復、自進化、MCP；evals/ 為自動評測
├── coaching/   分析資料、內建解說、Gemini 文字教練
├── engine/     模型評分、akochan、mjai 事件紀錄
├── game/       牌理、對手、牌局狀態
├── learner/    出題、學習紀錄、帳號、統計
└── web/        HTTP 端點與 3D 牌桌
docs/           agent 設計說明、評測報告
scripts/        下載權重、編譯 akochan、產生題庫
tests/          agent/（不需引擎）、app/（完整系統）
```

## 開始使用

環境：Linux 或 WSL2、Python 3.10 以上。

```bash
git clone --recursive https://github.com/NAKANO9331/riichi-tutor.git && cd riichi-tutor
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -e ".[dev]"
python3 scripts/download_weights.py     # 模型權重，約 48 MB
bash scripts/build_akochan.sh           # 選用：攻守估計，需編譯
riichi-tutor                            # http://127.0.0.1:7860
```

文字教練為選用：設定 `COACH_MODEL`（供應商:模型）與對應的金鑰，例如 `openai:gpt-6-luna` 搭配 `OPENAI_API_KEY`；也支援 `google`，以及 OpenAI 相容服務 `compatible`（另設 `COACH_BASE_URL`、`COACH_API_KEY`）。沒有設定 `COACH_MODEL` 時使用 Gemini（`GEMINI_API_KEY`、`GEMINI_MODEL`）；沒有金鑰時使用內建解說。其他環境變數：`RIICHI_TUTOR_DB`（學習紀錄位置）、`PORT`（預設 7860）。

```bash
pytest                                                                                  # 全部測試
python3 -m riichi_tutor.agent --auto 5 --trace                                          # agent 示範，不需引擎與金鑰
python3 -m riichi_tutor.agent.evals --quick --check docs/evals/agent_eval_quick.json    # 回歸門檻
```

## 評測

| 評測項 | 開驗證 | 關驗證 |
|---|---:|---:|
| 解說持續出錯時，學習者看到錯誤解說 | **0%** | 95.5% |

- 變異測試：2,325 種注入錯誤全部攔下，正確解說誤報 0
- 自修復：99.6% 的錯誤解說就地修好，其餘換成內建解說
- 理由評分：與人工標註一致率 91.7%（24 筆，由開發者標註）

以上用注入錯誤的模擬模型測得，完整數字見 [模擬評測](docs/evals/agent_eval.md)。

另以真實模型 gpt-6-luna 寫 500 篇解說（100 個局面各 5 次）：通過 499 篇（99.8%），核對範圍內沒有錯誤說法。方法與限制見 [真實模型評測](docs/evals/real_model.md)。設計見 [docs/agent.md](docs/agent.md)。

## 致謝

[akochan](https://github.com/critter-mj/akochan)（授權僅限非營利研究）· [pymahjong](https://github.com/Agony5757/mahjong) · [translate.js](https://github.com/xnx3/translate)（MIT）
