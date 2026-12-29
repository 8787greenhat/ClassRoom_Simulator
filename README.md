# ClassRoom Simulator

國中自然科「密度」試教模擬器。師培生可以練習提問、點名、追問理由、回應學生疑問，以及引導同學討論。五位學生各有個性、概念掌握度、迷思、參與狀態和個人記憶。

| 學生 | 課堂表現 |
| --- | --- |
| 小安 | 主動追問，已有部分密度先備知識 |
| 小明 | 跟著提示逐步理解，會說出卡住的地方 |
| 小哲 | 容易把重量和密度混為一談，會堅持自己的理由 |
| 小晴 | 害羞謹慎，可能以為切小後密度也會變小 |
| 小宇 | 容易分心，點名和重述問題能幫他回到課堂 |

## 安裝

需要 Python 3.10 以上。從專案根目錄執行以下 PowerShell 指令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

使用本機模型時，先安裝並啟動 Ollama，再下載預設模型。

```powershell
ollama pull qwen2.5:3b
```

若要比較其他模型，可另執行 `ollama pull qwen2.5:7b`。用 `ollama list` 確認已安裝的模型。只想試用介面時，可在「回應模型」選擇 mock，使用固定模擬回應。

試教預設使用 Ollama。設定伺服器的 `GEMINI_API_KEY` 後，在「回應模型」選擇 Gemini 3.5 Flash-Lite（線上），可在同一堂課逐輪切換。選用 Gemini 時，Google 會收到本輪發言、近期公開對話、學生設定與該生個人記憶。請使用合成資料。

## 啟動與試教

```powershell
.\run.ps1
```

開啟 [試教課堂](http://127.0.0.1:8000/)。另有[教學指引](http://127.0.0.1:8000/guide)、[評測觀察台](http://127.0.0.1:8000/evaluations)、[服務狀態](http://127.0.0.1:8000/api/health)和 [API 文件](http://127.0.0.1:8000/docs)。

1. 確認模型後點「建立新課堂」。網頁預設使用自動互動。可以每輪切換本機模型，也能點名或指定學生向老師、同學提問。
2. 先問「大家有沒有拿過兩樣大小差不多，重量卻差很多的東西？」學生會依題目取用各自的虛構生活經驗。
3. 點「教具與黑板」，選擇木塊和鐵塊、秤重結果、切半的橡皮擦或自由板書。點「加入草稿」後可以修改板書和提問。送出後學生讀取文字，教具圖供師培生參考。
4. 點「下一步」查看依最近發言產生的提示。選一句放進草稿，確認後再送出。學生回答後可選「請學生互問」。若學生向老師提問，先回應或改點名。
5. 點「結束課堂」查看發言次數與參與情況。「再練一次」會建立獨立課堂。

### 語音輸入

點「語音輸入」後，瀏覽器會先檢查繁體中文本機聽寫。若無法使用，可自行選擇「使用線上辨識」，音訊可能交由瀏覽器服務商處理。辨識文字會加入草稿，需由教師送出。專案不保存錄音。

### 學生如何接話

- 自動模式依公開發言及五人的參與狀態判斷誰要發言。輪到學生回答時，模型讀取最近四輪公開發言、當輪問題和自己的最近三次互動。點名評論同學時可補入對方最近一次公開發言。全班可以保持沉默，學生也能提問或反駁。每輪最多一次同儕接話，接著交還老師。
- 學生能否使用公式取決於先備程度與公開發言。只問是否聽過密度或觀察秤重時，系統會限制提前解釋公式。教師提供證據後，還要由學生用自己的話表達理解，才會更新對應的概念或迷思。
- 網頁明確選用 Ollama 或 Gemini 時，若生成失敗會保留草稿供重試。API 呼叫若省略 `provider`，會在模型失敗時自動改用 mock。
- SQLite 預設寫入 `data/classroom.db`，保存課堂、逐字稿與角色狀態。教師事件會記錄所選提示，學生事件會記錄實際模型、生成嘗試與系統修正。

## 測試與評測

Python 與前端測試不需要模型或網路。執行前端測試需安裝支援 `node --test` 的 Node.js。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node --test tests/*.js
```

以下指令分別執行五角色固定題、10 輪完整課堂和 12 輪連續試教。每次使用新的輸出檔名，避免覆蓋原始紀錄。

```powershell
.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider mock
.\.venv\Scripts\python.exe -m classroom_simulator.classroom_scenario --provider mock
.\.venv\Scripts\python.exe -m tools.evaluate_continuous_lesson --provider mock --output data/evaluations/lesson-mock.json
```

固定角色情境、連續試教與評測觀察台預設使用 Gemini 3.5 Flash-Lite。先在環境變數或本機 `.env` 設定 `GEMINI_API_KEY`。Gemini 評測會把合成題目與學生提示傳給 Google，消耗專案額度。網頁與命令列共用請求間隔，每次至少 20 秒，遇到 HTTP 429 至少等待 65 秒。重試及同儕接話也算請求。

```powershell
.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider gemini --suite baseline --output data/evaluations/gemini-baseline.json
.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider ollama --model qwen2.5:3b --repeats 10 --output data/evaluations/ollama-baseline.json
```

評測觀察台與上述指定 `--output` 的範例會將結果存到本機 `data/evaluations/`。依 `batch_id`、Prompt 版本和模型設定核對批次，分開查看首次採用、重試採用、系統修正、fallback 與錯誤。硬性規則通過率不能代替 `human_review`。已使用的 holdout 僅供歷史對照。

連續試教可用 `--suite reading-check-v1` 重播讀數更正與追問，或用 `--suite peer-check-v1` 重播同儕互問。每次指定新的 `--output` 路徑。

## 目前進度

截至 2026-12-29，學生 Prompt 為 `density-v4.17`，互動 Prompt 為 `density-interaction-v3.8`，對話中樞為 `dialogue-v1.3.2`，評測器為 `2.1`。

- B117–B119 以 Gemini 重播三堂 45 輪密度課。B121 離線回放原始回答，驗證完整單位、數值檢核及角色誤判修正。詳見[長課堂分析](docs/evaluations/2026-12-29-density-45-rounds.md)。
- B111 用 Gemini 重播五輪讀數更正，四則學生發言均首次採用。末輪把黑板資料說成現場看到的指針。
- B092–B096 重跑五堂密度試教，檢查點名、同儕互問、讀數與學習判斷。另以 B099、B100 驗證原有固定案例。詳見[開發紀錄](docs/DEVELOPMENT_LOG.md)。
- B067 重跑五輪，小明接續小安談西瓜硬度，仍混淆硬度與密度。B068 十輪課堂中小明能接續追問，小哲仍會重述老師的問題。
- B052 重跑五輪對話，第 5 輪由小明接話。B054–B056 固定前四輪發言，小明三次都提出疑問，沒有明確反駁。
- B044 重測秤重與互問，三則學生發言均首次採用。B045 重跑四輪開場對話，小安沒有提前說出公式。
- B046 的 12 輪試教共 14 則學生發言，7 則首次採用、4 則重試採用、3 則系統修正。重複用詞與理由繞圈仍待改善，人工覆核尚未完成。
- 生活經驗來自固定角色素材。教材 RAG 尚待確認來源、授權與版本。下一步是覆核連續課堂、驗證角色一致性及新題表現。

[開發紀錄](docs/DEVELOPMENT_LOG.md) · [開發規範](AGENTS.md) · [研究背景](docs/PROJECT_CONTEXT.md) · [架構](docs/ARCHITECTURE.md) · [測試手冊](docs/TESTING.md) · [路線圖](docs/ROADMAP.md) · [設計決策](docs/DECISIONS.md)
