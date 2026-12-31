# 執行步驟：只數 2B 等到幾次、配得到幾次，不讀任何結果

- 對象：在專案電腦上執行的 session（共用資料在那台電腦上）。
- 依據：[登記](mission.md)；程式 `research_core/lei_2b_followup_*_v1.py`、[`counts.py`](counts.py)。
- 這份和登記、程式同一個 PR 送審，**合併後才照做**。

## 0. 開始前

- 從最新 `origin/main` 開 task branch，工作目錄乾淨。一個 PR 只放計數的結果。
- 避開平日 18:00–18:45（Asia/Taipei）和任何執行中的 `StockProject-*`。程式每 40 檔會再查一次，被擋下就等，不要繞過。只終止自己啟動的 PID。
- 不 hold 資料世代，當天做得完。

**這一步不能做的事**

- 不看、不算任何一筆決定日之後怎麼走，包括隔天開盤、有沒有成交、有沒有跳空，也不「順手看一眼」。
- 不加曝光登記，那是比較的第一步。
- 不改 `mission.md`、規則、門檻或程式。跑不起來就停，回報錯誤訊息，由另一支 PR 修；合併後用新的 run 重數。
- 不把筆數調回舊研究的 3,063。世代不同，數字不同是正常的。

## 1. 準備

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_lei_2b_followup_v1.py
PYTHONPATH=. uv run python tasks/20261228-lei-source-reread/counts.py check
```

`check` 確認登記和每支程式都已合併、這個分支沒改過，印出 commit 和目前的世代。後面每一步都用這個世代。

## 2. 20 檔試跑

```bash
PYTHONPATH=. uv run python tasks/20261228-lei-source-reread/counts.py probe --generation <世代>
```

- 依序用 1、2、4 個 worker，結果必須逐值相同；印出時間、記憶體和全母體的估計時數。假資料每檔約 0.1 到 0.5 秒，讀檔另計。
- **停下來回報**：worker 之間結果不同、任何一檔報錯、估計時間會撞到 18:00–18:45。
- 20 檔的筆數沒有意義，不拿來判斷什麼。

## 3. 全母體

```bash
PYTHONPATH=. uv run python tasks/20261228-lei-source-reread/counts.py full --generation <世代> --run-id f2b-<YYYYMMDD> --out <研究資料根目錄>/tasks/20261228-lei-source-reread/counts-f2b-<YYYYMMDD> --workers <試跑最快的數>
```

- 中斷了就用**同一行指令**再跑，做完的股票不重算。換了世代或 commit，用新的 `--run-id` 和新資料夾。
- 續跑時如果說 `electronics side … changed`：做完的股票有人換了電子／非電子分類。不要改暫存檔，用新的 `--run-id` 和新資料夾重數。
- `--run-id` 小寫，最多 16 個字元；同一天要第二個就加 `-2`，資料夾跟著改。
- `--out` 裡會有：

    | 檔案               | 內容                                           | 放進 PR？                    |
    | ------------------ | ---------------------------------------------- | ---------------------------- |
    | `summary.json`     | 全部計數、關卡和沒過的原因                     | 是，複製到本任務的 `counts/` |
    | `episodes.parquet` | 冷卻後每筆 2B 和它的下場                       | 否，留在研究資料根目錄       |
    | `events.parquet`   | 每筆等到的 2B、分流結果、決定日已知的欄位      | 否，同上                     |
    | `controls.parquet` | 配到的對照、權重、換算好的停損線               | 否，同上                     |
    | `planned.parquet`  | 五關全過才有列：之後比較的分母                 | 否，同上                     |
    | `step.json`        | 哪個研究、run、世代，做完了沒，`closed` 是什麼 | 否，同上                     |

- 不記檔案雜湊。`git add -f tasks/20261228-lei-source-reread/counts/summary.json`（`.gitignore` 預設擋任務資料夾的 JSON）。

## 4. 例圖

```bash
PYTHONPATH=. uv run python tasks/20261228-lei-source-reread/counts.py charts --out <第 3 步的同一個資料夾>
```

- 每種下場用固定種子抽 5 張，配到的事件旁邊附最近的一檔對照。每張圖都停在等待結束那天。不重抽、不另外挑。
- `charts.html` 留在那個資料夾，不進 Git。把路徑寫進 PR，讓 Jean 可以打開看。
- 只核對四件事：A、B、C、可知日的位置；決定日是不是剛站上月線；取消是不是收盤跌破 C；對照的停損線（圖說有決定日收盤和換算的價格，線超出圖的範圍時不會畫，用圖說核對）。看到不對就停，把代號、日期和哪裡不對寫進 PR。**不寫之後怎麼走。**

## 5. 寫進 PR 的表（`counts.md`）

全部從 `summary.json` 抄，不另算：

1. 世代、commit、run 名稱、worker 數、時間；`check` 印出的合併 commit。
2. 母體：讀了幾檔、沒有有效列的、最後有效日早於 2026-10-12 的；`quality_true_bad_ohlc`、`widened_high_low`。
3. 冷卻後 2B 幾次、幾檔；四種下場各幾次、各年、等了幾天；未知的原因；`endings_by_j_when_known`。
4. 分流：資格不符、沒有風險、ATR 未知、變數未知、配不到、配到。
5. 五個未知率：分子、分母、比例、過不過。
6. 配對：候選檔數、卡尺內檔數、每筆幾檔對照、重複使用、一天和一個月最多幾筆；配不到的比例與各年。
7. 八項標準化差和 `comparability`；兩側的筆數、檔數、年份。
8. 看得到的最小差別：兩種形狀、`inflation`、`used_inflation`、`without_floor`、`parts`。
9. `problems` 逐條、`closed`。
10. 一句話：這個 PR 沒有產生或看過任何一筆之後的漲跌。

## 6. 看完之後

| 看到                             | 怎麼做                                                   |
| -------------------------------- | -------------------------------------------------------- |
| `closed` 是空的                  | PR 送 Jean 審。比較要另外登記，現在不讀結果              |
| `closed` 有內容                  | 照實寫「分不出來」和原因，送審。不改規則、不重跑別的參數 |
| `quality_true_bad_ohlc` 大於 0   | 列出是哪些檔、哪些日子；程式已把那些日子當成缺價         |
| 數字不合理（某年是 0、全是未知） | 先查程式和資料，寫在 PR 裡問；不因為筆數不好看改定義     |

## 7. 哪裡壞了怎麼辦

| 狀況                                | 做法                                                      |
| ----------------------------------- | --------------------------------------------------------- |
| `RedoStep … use a new folder`       | 那個資料夾是別的 run 或已做完；換新的 `--run-id` 和資料夾 |
| `electronics side … changed`        | 同上，全部重數，不混用兩版分類                            |
| `HEAD does not contain the merged…` | 從最新 `origin/main` 重開分支                             |
| 世代已經被清掉                      | 用現行世代從第 2 步重來；兩份不混用                       |

## 8. 收尾

- PR 由 Jean 審、Jean 合併。合併後把 scratch run 標成 delivered，刪掉自己的 task branch。
- 回報：2B 幾次、四種下場各幾次、配到幾次、哪一關沒過、`closed` 是什麼。
