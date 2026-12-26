# ClassRoom Simulator 第一版

這是 proposal 的文字版最小可行產品。教師在瀏覽器輸入教學內容，Session Manager 每輪選擇一位學生回應，並把逐字稿、角色狀態與時間寫入 SQLite。

## 已完成

- 五位預設學生角色：主動、一般、迷思、害羞、分心
- 每位學生獨立的 personality、ability level、misconception、participation level 與 memory
- 點名優先、參與次數平衡的發言選擇
- 迷思強度 0 至 3；簡單稱讚不會讓迷思立即消失
- 受控的投入、分心、離題、天馬行空與被拉回課程行為，逐筆記錄是否由 guard 修正
- Ollama 本機模型串接；網頁可在每輪送出前切換已安裝模型
- Ollama 未啟動時自動切換為可預測的模擬回應
- SQLite 保存課堂、學生狀態及逐字稿
- 單頁網頁介面與核心流程測試
- 可重複的五角色一致性評測工具

目前仍是「教師對單一學生」的輪替回應；學生彼此附和、反駁或插話尚未實作。

## 安裝

需要 Python 3.10 以上。

```powershell
cd F:\coding\ClassRoom_Simulator
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

若要使用本地模型，先安裝並啟動 Ollama，再下載模型：

```powershell
ollama pull qwen2.5:3b
ollama pull qwen2.5:7b
```

未安裝 Ollama 也可以執行，畫面會顯示「模擬回應模式」。目前程式預設仍是 `qwen2.5:3b`；在本專案固定 baseline 的 50 次比較中，`qwen2.5:7b` 的硬性規則通過率較高，但平均延遲約為兩倍。模型選單只列出本機已安裝模型，逐字稿會保存每輪實際選擇。

## 執行

```powershell
.\run.ps1
```

開啟 <http://127.0.0.1:8000>。API 文件在 <http://127.0.0.1:8000/docs>。

## 測試

核心測試不需要啟動 Ollama：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

執行固定角色情境評測：

```powershell
.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider mock
.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider gemini --output data/evaluations/gemini-baseline.json
.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider ollama --repeats 10
.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider ollama --model qwen2.5:7b --repeats 10
.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider ollama --repeats 10 --output docs/evaluations/results/ollama-density-current.json
.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider ollama --suite holdout --repeats 10 --output docs/evaluations/results/ollama-density-holdout-current.json
```

執行 10 輪完整密度課堂並保存逐字稿：

```powershell
.\.venv\Scripts\python.exe -m classroom_simulator.classroom_scenario --provider ollama --model qwen2.5:7b --output docs/evaluations/results/full-classroom-density-v1.json
```

評測觀察台與開發評測預設使用 Gemini 3.5 Flash-Lite。執行前在環境變數或專案 `.env` 設定 `GEMINI_API_KEY`，確認 Google AI Studio 的專案免費額度。網頁評測與同一專案目錄的命令列共用請求間隔。每次請求至少間隔 20 秒，遇到 HTTP 429 至少等 65 秒。重試與同儕接話也會使用額度。試教課堂的即時互動使用本機模型。

指定 `--output` 時會保存完整 UTF-8 JSON、模型設定、Prompt/評測版本、逐情境通過率及原始回應。mock 用來確認評測流程可重複，模型角色表現依實際來源分開檢查。

完整測試層級、人工覆核欄位與結果判讀方式見 `docs/TESTING.md`。使用過的 holdout 不可再拿來調整 Prompt 後宣稱泛化改善。

專案架構、路線圖與重大決策分別記錄在 `docs/ARCHITECTURE.md`、`docs/ROADMAP.md` 與 `docs/DECISIONS.md`。每次開發前先閱讀 `AGENTS.md`。

## 第一輪測試腳本

1. 建立新課堂。
2. 輸入：「密度是什麼？有人可以說說看嗎？」
3. 輸入：「小哲，物體越重，密度就一定越大嗎？」
4. 輸入：「密度是質量除以體積，所以不能只看質量。你用一個例子再說一次，對不對？」
5. 確認小哲的迷思強度只下降一級，而不是立刻清零。

## 後續範圍

- 重複執行 Ollama 角色評測並比較 Prompt 版本
- 確認教材來源與授權後，將密度單元教材切片並加入 RAG
- 讓學生在受控條件下回應同儕
- 教學評價量尺、證據引用與報告頁面
- Web Speech API 語音輸入

