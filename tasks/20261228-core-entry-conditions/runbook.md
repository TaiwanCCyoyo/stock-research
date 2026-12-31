# 執行步驟：先補條件、數筆數，最後才看錢

- 對象：在專案電腦上執行的 session。依據：[登記](mission.md)；程式 [`run.py`](run.py)。
- 這份和登記、程式同一支 PR 送審，**合併後才照做**。計數、曝光、結果和報告放同一支新 PR，由 Jean 審、Jean 合併。
- **順序不能換**：計數 → 重估「碰巧」→ 曝光 commit → 彙總（才有錢）。第 1 到 3 步都不會印出任何報酬。

## 0. 開始前

- 從最新 `origin/main` 開 task branch，工作目錄乾淨。
- 避開平日 18:00–18:45（Asia/Taipei）和執行中的 `StockProject-*`；程式每 40 檔查一次，被擋下就等。只終止自己啟動的 PID。
- 不 hold 世代，不建 scratch run。計數要讀 1,942 檔，上一題同樣的讀法用 4 個 worker 跑了 35 分鐘；其他步驟加起來幾分鐘。
- 不改登記、規則或程式。跑不起來就停，附完整錯誤訊息，另開修正 PR。
- 不打開上一題的 `trades.parquet` 來看，也不另外寫程式算分組。

下面的 `<已存>` 是 `<研究資料根目錄>/tasks/20261228-core-stop-net-return`（裡面有 `counts-core-20261228`、`trades-core-20261228`，只讀），`<任務資料夾>` 是 `<研究資料根目錄>/tasks/20261228-core-entry-conditions`，`<run>` 用 `entry-<YYYYMMDD>`。

## 1. 核對與試跑

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_core_entry_v1.py
PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py check --saved <已存>
PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py probe --saved <已存> --generation <世代>
```

- 測試就是人工反例。**有一個沒過就不往下跑。**
- `check` 印出世代，後面都用它；`saved_events` 要是 5503。
- `probe` 用 20 檔比 1、2、4 個 worker，數值要相同，並估全部要多久。

## 2. 補條件、數筆數（不看錢）

```bash
PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py count --saved <已存> --generation <世代> --run-id <run> --out <任務資料夾>/counts-<run> --workers <試跑最快的數>
PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/what_would_show.py --counts <任務資料夾>/counts-<run>/summary.json --out <任務資料夾>/luck-<run>.json
```

- 看 `known`：每組幾筆、判不出來的原因、三條底線過不過（`enough`、`unknown_within_limit`、`same_month.enough`）。
- **`event_differs` 是資料版本變了、對不上的事件，預期很少。超過 55 筆（1%）就停下來**，列出是哪些股票，寫在 PR 裡問。
- 底線沒過也照樣往下做，只是頭條會是「分不出來」。不改定義。
- 第二支約一分鐘，全用編的股價，只拿真的筆數和占比。
- 把 `counts-<run>/summary.json` 存成 `tasks/20261228-core-entry-conditions/results/counts.json`，`luck-<run>.json` 存成同資料夾的 `luck.json`（都要 `git add -f`），commit。

## 3. 曝光（先 commit，才能看錢）

```bash
PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py exposure --counts <任務資料夾>/counts-<run>
```

把印出的 JSON 原樣加到 `docs/en/research-registry.json` 的 `events` 最後，commit。沒有 commit，下一步不會開始。

## 4. 彙總

```bash
PYTHONPATH=. uv run python tasks/20261228-core-entry-conditions/run.py summary --counts <任務資料夾>/counts-<run> --saved <已存> --luck <任務資料夾>/luck-<run>.json --out <任務資料夾>/result-<run>
```

- 程式先核對全部 5,406 筆的平均和上一題公布的一樣，不一樣就停，不寫任何結果。
- 把 `summary.json`、`run_receipt.json` 複製到 `results/`（`git add -f`），不要重新排版。

## 5. 寫報告（`report.md`）

全部從 `results/` 抄，不另算。

1. 頭條 `headline.text` 一字不改。下一行寫幾筆可比、占幾成、判不出來幾筆。
2. 照登記 M4 的 P1 到 P4。平均旁邊一定有中位數；差距旁邊一定有 `luck_alone`，寫明那是編的股價、不是誤報率保證。
3. `clue_kept_not_a_candidate` 是 `true`，就寫一句：同一個月裡差很多，留著當線索，不晉級。
4. 大盤那格寫明只描述；2025 年判不出來的那列和它的報酬不能省。占比很高的那組輸 0050，不等於大盤多頭沒用。
5. 「成立」只寫「值得等新資料確認，還不能照著買」，並寫下一步先查當時的產業分類拿不拿得到。
6. 限制：這段歷史看過；產業是現在的分類；事件重疊、擠在少數年份和產業；下市股不完整；上一題 9 檔 28 筆價格接不起來；不是帳戶報酬。
7. 寫明十倍股因子的「CORE 加 HOT」從此算看過。

`study.json`、web report、承接脈絡、方向稿的承諾對照和 `docs/en/research-program.md` 的現況照[收尾條件](../../docs/en/research-program.md#收尾條件)放同一支 PR。

## 6. 壞了怎麼辦

| 狀況                                   | 做法                                                                |
| -------------------------------------- | ------------------------------------------------------------------- |
| 跑到一半中斷                           | 用新的 `--out` 資料夾，從那一步重跑                                 |
| `is not empty; use a new folder`       | 同上，做完的資料夾不覆寫                                            |
| 世代在計數途中被清掉                   | 用現行世代、新的 `--run-id` 重做第 2 步。計數做完以後就不再需要世代 |
| `HEAD does not contain the merged…`    | 從最新 `origin/main` 重開分支                                       |
| `the report published…`、`all events…` | 停。存好的逐筆檔和公布的不一樣，回報，不要重算上一題                |
| `0050 changes its price level`         | 停。0050 的分割沒有還原，回報                                       |
| `luck` 對不上 run                      | 用這次的 `summary.json` 重跑 `what_would_show.py`                   |
