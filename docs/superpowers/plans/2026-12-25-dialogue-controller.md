# Classroom Dialogue Controller Implementation Plan

**Goal** 自動互動讓五人各自判斷是否發言，並保留教師控制課堂的能力。

**Architecture** dialogue.py 提供純規則，service.py 控制選擇及事件提交，llm.py 負責發言，網頁標示互動與安靜時刻。

**Tech Stack** Python、SQLite、FastAPI、原生 JavaScript、unittest。

**Spec** docs/superpowers/specs/2026-12-25-dialogue-controller.md

## Global Constraints

僅使用合成案例，主 agent 實作，保留既有模型與 schema，單次最多一名同儕接話，公開發言不直接更新其他學生知識。

## Review Focus

檢查無人接話的空輪、點名與追問、教師問題等待權、同儕記憶隔離、回覆上限與原子提交。

## Tasks

- [ ] 先跑 B013 既有 12 輪基準。使用 tests/test_service.py、tests/test_llm.py 驗證個別判斷、無人發言、反駁、意圖與來源。
- [ ] 接入五人決策及單次同儕接話，記錄 dialogue metadata。確認純規則及生成定向測試。
- [ ] 以 tools/evaluate_continuous_lesson.py 重跑同一批教師訊息，比對每輪決策、來源、延遲、參與分布。保留人工覆核欄位。
- [ ] 完整 unittest、mock 開發題與課堂回歸、run.ps1 隔離檢查及網頁 API 驗證，更新決策與紀錄。
