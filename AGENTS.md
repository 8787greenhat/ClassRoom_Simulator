# ClassRoom Simulator 開發規範

## 專案目標

本專題以國中自然科「密度」為第一個受控單元，模擬五位具有不同程度、個性、參與方式與常見迷思的學生 Agent，供師培生練習班級教學。現階段驗證 Prompt、角色狀態與同儕互動。教材 RAG 及教學評價依 `docs/ROADMAP.md` 分階段加入。

原始 proposal 的持久化摘要與目前取捨記錄在 `docs/PROJECT_CONTEXT.md` 的「Proposal 對齊基準」。若新功能與該基準衝突，先提出差異與影響，不可只依對話記憶自行改變研究方向。

## 目前開發基線（2026-12-29）

- 每次開始以實際 `git status --short --branch`、`git log -1` 與最新 `docs/DEVELOPMENT_LOG.md` 為準。學生 Prompt 為 `density-v4.17`，互動 Prompt 為 `density-interaction-v3.8`，對話中樞為 `dialogue-v1.3.2`，評測器為 `2.1`。
- 網頁試教預設 Ollama `qwen2.5:3b`，可逐輪選擇本機已安裝模型、Gemini 3.5 Flash-Lite 或 mock。選用 Gemini 時，試教頁提示傳給 Google 的課堂內容，僅使用合成資料。指定 Ollama 或 Gemini 時，生成失敗保留草稿供重試。省略 `provider` 的 API 呼叫可由 `ResilientProvider` 回退至 mock。事件記錄實際來源、模型及生成嘗試。
- 固定角色情境、連續試教開發評測及評測觀察台預設 Gemini `gemini-3.5-flash-lite`。只送合成題目與學生提示。共用請求間隔至少 20 秒，HTTP 429 後至少等 65 秒，遵守伺服器要求的更長等待時間。重試和同儕接話也計入。
- 自動互動依公開發言及五人狀態判斷是否發言。按分句判斷點名、等待和轉問。明確轉問優先於待答問題。模型收到前四輪公開對話與當輪發言。評論同學時可補入被提及者最近一次公開發言。允許沉默、向教師提問、同儕追問或反駁。每輪最多一次同儕接話。學生向老師提問後，老師可接續回應或改點名。未選中者不寫入個人記憶。
- 學生依題目取用自己的合成生活經驗。公式使用依先備程度與已公開發言判斷。只問是否聽過密度、秤重觀察或接續互問時，限制提前解釋公式。檢查未明示條件、幕後文字、經驗歸屬、追問重複與回答對象，最多重試一次。讀數以最近四輪教師發言和當輪板書為準。
- 五人各有獨立狀態。密度概念與迷思信念為 0–3，五項參與／情緒狀態為 0–1。教師證據先暫存，學生用自己的話完成理解檢核或提出可核對的密度算式後，對應項目才可變動一級。計算證據單獨使用時不降低迷思。點名的注意與意願加成限當輪。逐項保留證據片段，否定、疑問及困惑需檢查上下文。保留 `misconception_strength` 相容欄位。Guard、fallback、同儕發言及學生提問不得確認學習。
- 教具與黑板將 `【黑板】` 文字與教師提問一併送出，圖片供師培生參考。下一步提示可邀請學生互問，教師事件記錄 `metadata.hint_id`。Web Speech API 優先使用繁中本機聽寫，線上辨識由使用者主動選擇。只送出教師確認的文字，專案不保存錄音。
- 最近驗證為 Python 214/214、Node 14/14（沿用前次前端結果）。B122 mock 角色評測 5/5，B123 mock 課堂 10/10。B121 離線回放三堂課，六組計算均可核對。人工覆核待完成。

## 已知限制與下一步順序

1. 優先覆核連續課堂的重複用詞、理由繞圈、提前揭露、接話偏題、參與公平性與記憶隔離。使用開發案例調整，保留各次生成與實際發言。
2. 以新題建立 holdout v2，分開報告硬性規則與人工判讀。舊版 holdout v1 僅作歷史基準，詳見 `docs/evaluations/2026-11-10-density-holdout-v1.md`。不可用已見題調參後宣稱泛化改善。
3. 教材 RAG 須先由使用者確認密度教材來源、授權與固定版本。教材、教案、作業／解答及迷思案例分層，避免學生直接讀到教師解答。第一版與 Prompt-only 對照，記錄檢索片段、來源、越界率、正確性、角色真實度及延遲。
4. 專家評分統計及真人資料仍須依下方決策門檻取得使用者確認。

## 每次開始工作前

1. 閱讀本檔及 `docs/PROJECT_CONTEXT.md`。
2. 閱讀 `docs/DECISIONS.md`、`docs/ROADMAP.md` 與最近一筆 `docs/DEVELOPMENT_LOG.md`。
3. 執行 `git status --short --branch`，保留使用者既有修改。
4. 先確認本次驗收條件，再改程式。

## 輕量 Superpowers 開發流程

除非使用者明確要求其他流程，後續開發採以下方式，避免重複規劃、重複驗證及不必要的 agent 成本：

1. **前期設計**：新功能、架構或資料意義變更，只在開始時各使用一次 `brainstorming` 與 `writing-plans`，定義範圍、架構、資料意義、風險及驗收條件。設計確認後不重跑；只有需求或範圍實質改變才重新討論。需求明確的小修、文件或單純維護可直接處理。
2. **開發實作**：由主 agent 依已確認計畫直接實作，搭配 `token-efficiency`，只讀取目前工作需要的檔案與輸出。預設不使用 `executing-plans`、`subagent-driven-development`、逐 Task reviewer 或其他多 agent 流程；只有使用者明確要求時才啟用。
3. **分段驗證**：開發中先跑受影響的定向測試；一個開發批次收尾或 commit 前，只跑一次完整測試。仍須依下方「必做驗證」補跑與變更類型直接相關的評測或 smoke test。
4. **高風險審查**：只有評分／報告對應錯誤、資料互相覆蓋或遺失、並行寫入、資料庫 schema、API 不相容、安全／個資、研究證據不可逆變更等風險，才使用針對性 code review。一般 UI、文件及低風險小修不啟動 reviewer。
5. **完成與紀錄**：驗證結果、限制及下一步照常寫入 `docs/DEVELOPMENT_LOG.md`。不因流程工具產生額外重複報告；以專案文件、測試結果及 Git 狀態為準。

## 架構與邊界

- `classroom_simulator/main.py`：HTTP API 與靜態頁面入口；不要放核心規則。
- `classroom_simulator/service.py`：課堂流程、點名、互動路由及整輪提交。
- `classroom_simulator/dialogue.py`：五人發言意圖、選角與沉默決策。
- `classroom_simulator/learning.py`、`engagement.py`：概念與迷思證據、參與及情緒狀態。
- `classroom_simulator/llm.py`：模型供應者、Prompt 與角色一致性防護。
- `classroom_simulator/db.py`：SQLite 持久化；資料表變更視為重大決策。
- `classroom_simulator/roles.py`：固定學生角色的唯一來源。
- `classroom_simulator/behavior.py`：受控行為規劃與輸出一致性 guard。
- `classroom_simulator/evaluation.py`：可重複的角色行為評測。
- `classroom_simulator/classroom_scenario.py`：完整課堂情境、逐輪硬性檢查與紀錄匯出。
- `classroom_simulator/static/`：試教介面、提示、語音、教學指引與評測觀察台。
- `tools/evaluate_continuous_lesson.py`：12 輪連續試教與開放討論開發案例。
- `tests/`：不依賴 Ollama 或網路的自動測試。

詳細呼叫關係見 `docs/ARCHITECTURE.md`。

## 必做驗證

- 程式修改期間先跑受影響的定向測試；開發批次收尾或 commit 前執行一次完整測試：`.\.venv\Scripts\python.exe -m unittest discover -s tests -v`
- 前端修改後執行 `node --test tests/*.js`。
- API 或 UI 修改後，額外啟動 `.\run.ps1`，檢查 `/api/health` 與受影響流程。
- Prompt 或角色規則修改後，額外執行：`.\.venv\Scripts\python.exe -m classroom_simulator.evaluation --provider mock`
- 跨輪狀態、選角、迷思或 fallback 修改後，額外執行：`.\.venv\Scripts\python.exe -m classroom_simulator.classroom_scenario --provider mock`
- 模型評測需記錄批次編號、程式與 Prompt 版本、模型、參數、次數與結果。分列首次採用、重試採用、Guard、fallback、mock 與錯誤，保留 `human_review`。硬性規則通過率不能代替真實度或原生成功率。

## 紀錄與 Git

- 每個完成的開發批次都在 `docs/DEVELOPMENT_LOG.md` 新增日期、目的、變更、驗證結果及未解問題。
- 會影響研究設計或後續相容性的選擇寫入 `docs/DECISIONS.md`。
- 原始評測檔放在本機 `data/evaluations/`，每批使用獨立檔名。開發紀錄用 B 編號對應批次，保留程式產生的 `batch_id`。
- 大修正通過測試後才 commit；commit 訊息說明成果，不寫模糊的「update」。
- Push 前確認沒有 `.env`、資料庫、逐字稿、金鑰或個資被追蹤。
- 不重寫或刪除使用者既有 Git 歷史。

## 必須先由使用者決定的事項

下列事項只先整理選項與建議，不自行決定：

- 擴大或更換課程單元。
- RAG 教材來源、授權與版本，以及是否允許上傳教材。
- 更換主要模型、引入付費 API，或把資料送到外部服務。
- 新增蒐集個資、錄音、研究受試者資料或雲端儲存。
- 改變專家評分量尺、統計驗證方法或研究問題。
- 不相容的 API、資料庫 schema 或角色定義變更。
- GitHub 可見性、部署上線或對外發布。

## 安全與資料

- 預設只使用合成資料；不要提交真實學生姓名、錄音、逐字稿或評分資料。
- 密鑰僅由環境變數或本機 `.env` 提供，禁止寫入原始碼與文件範例值。
- `data/*.db` 必須維持在 `.gitignore`。
