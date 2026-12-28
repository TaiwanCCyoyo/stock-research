# stock-research

用台股歷史資料，檢查網路上的看盤方法到底有沒有用，找出一個真的能拿來投資的做法。

在這裡，研究由 AI 分身做，人在對話裡討論和決定。這個 repo 放程式、每一題的紀錄和結果。這裡不下單，研究結果也不是投資建議。

## 從哪裡開始

| 想做的事                             | 看這裡                                                                                                                       |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------- |
| 以前測過什麼、每題的一句答案         | [`tasks/research-overview.json`](tasks/research-overview.json)（[欄位說明](docs/en/research-overview.md)），網站讀的是同一份 |
| 現在在做哪一題                       | [研究總覽](docs/en/research-program.md)第一節                                                                                |
| 知道接下來的順序                     | [路線圖](docs/en/research-roadmap.md)                                                                                        |
| 在電腦上看過去的研究、K 線和逐筆買賣 | 雙擊 `scripts\research\open_research_dashboard.cmd`，會開 `http://127.0.0.1:8503/`                                           |
| 開一題新研究                         | [方向稿怎麼寫、兩種走法怎麼選](docs/en/direction-drafts.md#two-routes)                                                       |
| 改程式、送 PR                        | [`AGENTS.md`](AGENTS.md)（所有分身的共同規則）和 [Git 流程](docs/en/git-workflow.md)                                         |
| 用到行情或衍生資料                   | [分身操作說明](docs/en/stock-agent-operations.md)、[衍生資料](docs/en/research-derived-data.md)                              |

## 一題研究怎麼走

```text
對話裡的問題
  -> 方向稿：問什麼、可能的答案、每種答案接著做什麼
  -> 登記和程式（只用假資料測試）-> 審查後合併
  -> 在放行情的電腦上照手冊執行
  -> 報告、研究卡片、網頁報告 -> 審查後合併 -> 回到對話討論
```

- 看過的歷史只能描述。要確認一個方法有用，得用還沒看過的資料。
- 沒過關、分不出來的結果照樣留著，不改寫、不刪除。

## 東西放在哪

| 位置                             | 放什麼                                                                  |
| -------------------------------- | ----------------------------------------------------------------------- |
| `research_core/`                 | 可重用的程式：讀資料、共用計算。新研究的共用底層是 `research_core/kit/` |
| `research_core/patterns/`        | 型態的精確定義，對照[型態字典](docs/en/pattern-definitions.md)          |
| `tasks/<題>/`                    | 一題的方向稿、登記、報告、卡片和結果                                    |
| `scripts/`                       | 命令列入口，保持很薄                                                    |
| `scripts/tests/`、`tests/`       | 全部測試                                                                |
| `research_web/`、`research_api/` | 看研究用的網站和它的唯讀 API                                            |
| `docs/en/`                       | 規則、資料說明、[決策紀錄](docs/en/decision-records/)                   |
| `stock-data-downloader/`         | 子模組：下載和整理原始行情。這裡只讀它的資料，不用它的程式              |

行情、衍生資料和大型結果不在 repo 裡，位置見[三個資料的家](docs/en/decision-records/2026-10-24-data-homes-and-scratch.md)。

早期的東西還留著，因為舊結果和部分工具還在用：`StockProject/`（單檔策略回測引擎）、`universes/`（股票清單）、`research_lab/`（靜態報告工具）、
`docker/`（選用，掛載不完整，修好前不要用）、`openspec/`（只供查閱）。`docs/zh-TW/Plan.md` 是最早的計畫，不是現在的流程。新研究不從這些開始。

## 安裝

```powershell
uv sync --locked --group dev
git config core.hooksPath .githooks
```

- 只跑研究和查詢：`uv sync --locked --no-dev`。
- 網站另外需要 Node，第一次開啟時會自動建置。改過前端後，在 `research_web/` 跑 `npm ci` 和 `npm run build`。
- 沒有私有行情也能跑測試，見[新環境能做什麼](docs/en/bootstrap-stock-research.md)。

## 檢查

```powershell
uv run --group dev --group viewer --group static-report python -m pytest scripts/tests/test_<你改的>.py -q
```

格式、型別和密碼掃描由 commit hook 與 CI 負責。CI 在 Windows 上跑，只跑和這次改動有關的測試，見 [PR 審查](docs/en/pr-review.md)。

## 不能做的事

- 不真實下單。券商帳號、密碼、API 金鑰不進任務、報告或任何文件。
- 不改寫、不刪除做過的結果和市場資料。下載行情有額度限制，刪了很難補回來。
- 不直接推 `main`，全部走 PR。
