# Student Interaction Implementation Plan

**Goal** 讓密度課堂出現學生問老師、學生問同學的有限互動。

**Architecture** 課堂服務根據事件辨認等待狀態，模型只負責當輪措辭。使用現有 SQLite 事件和角色記憶，前端顯示發言對象。

**Tech Stack** Python、FastAPI、SQLite、原生 JavaScript、unittest。

**Spec** docs/superpowers/specs/2026-12-25-student-interaction-design.md

## Global Constraints

主 agent 直接實作。舊 API 預設一問一答，保留舊事件與 schema。每輪最多一位同儕接話，教師回覆後最多一位學生補答。

## Review Focus

檢查過期寫入、同儕被誤當教師、私有記憶外洩、錯誤或自我點名、教師接管與結束課堂。

## Tasks

- [ ] 在 tests/test_service.py 與 tests/test_api.py 先測等待教師、指定同學、回覆上限、錯誤回滾和舊 API，執行定向測試確認失敗。
- [ ] 在 service.py 以 send_teacher_message 的 interaction 選項控制路由。db.py 以單一交易提交整輪，避免過期結果覆蓋。llm.py 依本輪對象生成提問或回應，保留角色與來源。
- [ ] 在 main.py 傳遞選項，static/index.html、app.js 和 styles.css 顯示互動模式、提問對象、等待狀態及正確輪數。
- [ ] 執行定向測試及完整 unittest、mock 開發評測與課堂回歸。使用 run.ps1 與隔離資料庫核對 health、試教頁和兩條互動路徑，更新決策與開發紀錄。
