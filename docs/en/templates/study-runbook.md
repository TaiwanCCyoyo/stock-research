# 執行步驟範本：先數、再曝光、最後才比較

複製到 `tasks/<task-id>/runbook.md`，把「待填」換掉，一個研究一份。方向草稿、mission、程式和這份手冊都由 PR 審過、合併後才照做。

步驟之間**不記、不核對檔案雜湊**（[規則](../artifact-integrity.md#steps-of-one-study-count-first-read-outcomes-later)）。`research_core/study_steps_v1.py` 會核對研究、run、資料世代、截止日、筆數和主鍵。

## 0. 開始前

- 從最新 `origin/main` 開 task branch，工作目錄乾淨。執行的產出（曝光、結果、報告）放同一個 PR；程式要改就另開修正 PR。
- 避開平日 18:00–18:45 和任何執行中的 `StockProject-*`；只終止自己啟動的 PID。
- 會跨日才 hold：`uv run python -m scripts.maintain_adjusted_daily hold --generation <世代> --holder <研究代號> --reason <原因>`。當天做得完就不用。
- 取一個 run 名稱（例：`待填-20991231`），後面每一步都用同一個。

## 1. 計數（不讀任何結果）

- 先 20 檔試跑：1 個和多個 worker 的輸出逐值相同，記下時間與記憶體，再跑全母體。
- 逐檔暫存放 scratch run；先寫暫存檔名再改名，所以檔案存在就是做完，中斷可以接著跑。
- `finish_step` 存事件表。筆數不足或不可比的主比較寫進 `closed`，之後不會打開。
- 待填：每一側最少幾筆、幾檔、幾年；可比的條件。

## 2. 曝光（第一個 commit，先於任何結果）

- `exposure_event` 印出一筆，加到 `docs/en/research-registry.json` 最後並 commit。`note` 寫：世代、截止日、判定規則、之前已經看過什麼。不寫雜湊。

## 3. 貼標籤，只看未知率

- `open_outcomes` 給許可，`label` 程式要拿到許可才讀事後價格。
- 只印 `unknown_rates`：每個比較、每一側的筆數、未知數和原因。任何一側超過登記的上限就**停**，回報原因，不算任何差距。
- 要改上限或只放行其中一項，是登記的修正，另開 PR。

## 4. 比較

- `scorable_labels` 是唯一的入口。所有主比較和登記過的附錄一次算完，不挑著跑。
- 結果檔先排版，再用 `write_run_receipt` 記一次 SHA-256。這是整個研究唯一的雜湊。

## 5. 哪一步壞了怎麼辦

| 狀況                         | 做法                                                                       |
| ---------------------------- | -------------------------------------------------------------------------- |
| 暫存或步驟資料夾不見、不完整 | 重跑那一步                                                                 |
| 步驟是別的 run 或別的世代    | 重跑後面那一步，不混用                                                     |
| 標籤還沒貼完，世代就被清掉   | 用現行世代從第 1 步重來，取新的 run 名稱；已登記的曝光照舊，不能當成沒看過 |
| 已經算過差距才想重跑         | 不是重做，是登記的修正：先開 PR 寫明原因                                   |
| 計數或結果看起來不合理       | 先查程式和資料，寫在 PR 裡問審查者；不改門檻、不自己排除事件               |

## 6. 收尾

- `report.md`、`study.json`、web report、承接脈絡放同一個 PR。
- 合併後 release：`uv run python -m scripts.maintain_adjusted_daily release --holder <研究代號>`。不為「以後可能重算」留著 hold。
