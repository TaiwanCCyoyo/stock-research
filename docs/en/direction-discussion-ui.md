# 已存的互動討論檔怎麼讀

互動討論頁在 [2026-12-28](decision-records/2026-12-28-dashboard-is-a-research-overview.md) 拿掉了，
方向改在對話裡討論。不要再建立新的 `direction-discussion.json`。

下面兩份是當時和方向稿一起存的紀錄，原檔保留，不改也不刪：

- `tasks/20261105-pattern-stops-high-multiples/preview/direction-discussion.json`
- `tasks/20261218-volume-terrain/preview/direction-discussion.json`

它們是顯示用的副本，正式內容以同資料夾的 `direction-draft.md` 為準。欄位（`direction-discussion.v1`）：

| 欄位                                     | 內容                                               |
| ---------------------------------------- | -------------------------------------------------- |
| `source.taskId`, `draftPath`, `revision` | 哪一題、哪份方向稿、對到哪個 commit                |
| `ownerPurpose`, `purposeStatus`          | 方向稿寫的目的，和當時是否已確認                   |
| `outcomes`                               | 三種可能的結果各代表什麼。數字是佔位，不是研究結果 |
| `choices`                                | 要選的事和每個選項的影響，編號對應方向稿的 C       |
| `questions`                              | 沿用前面研究的問題，`task-id#Qn`                   |

頁面和讀取程式可以從 git 歷史找回來，最後一版在 commit `5ec7112`。
