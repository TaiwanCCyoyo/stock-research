# 執行步驟：先數事件，再看多少算不出來，最後才看錢

- 對象：在專案電腦上執行的 session。依據：[登記](mission.md)；程式 [`run.py`](run.py)。
- 這份和登記、程式同一支 PR 送審，**合併後才照做**。曝光、結果和報告放同一支新 PR，由 Jean 審、Jean 合併。
- **順序不能換**：計數 → 曝光 commit → 買賣（只看知道多少）→ 彙總（才有錢）。

## 0. 開始前

- 從最新 `origin/main` 開 task branch，工作目錄乾淨。
- 避開平日 18:00–18:45（Asia/Taipei）和執行中的 `StockProject-*`；程式每 40 檔查一次，被擋下就等。只終止自己啟動的 PID。
- 不 hold 世代，不建 scratch run。編的資料每檔計數約 0.4 秒、買賣約 0.2 秒；全部約 20 分鐘，最好同一天做完。
- 不改登記、規則或程式。跑不起來就停，附完整錯誤訊息，另開修正 PR。

下面的 `<任務資料夾>` 是 `<研究資料根目錄>/tasks/20261228-core-stop-net-return`，`<run>` 用 `core-<YYYYMMDD>`。

## 1. 核對與試跑

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_core_stop_v1.py
PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py check
PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py probe --generation <世代>
```

- 測試就是人工反例。**有一個沒過就不往下跑**，頭條是方向稿的「不成立」那句。
- `check` 印出世代，後面都用它。`probe` 用 20 檔比 1、2、4 個 worker，結果要相同，並估全部要多久。

## 2. 計數（只用 t0 以前的事）

```bash
PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py count --generation <世代> --run-id <run> --out <任務資料夾>/counts-<run> --workers <試跑最快的數>
```

- 印出事件幾筆、幾檔、各年幾筆。`core_unknown_days` 是合格、但 CORE 判不出來的股票日。
- 前作冷卻後是 5,282 筆，期間和世代不同，數字不同是正常的；**差很多（例如不到一半或超過兩倍）就停下來查**。

## 3. 曝光（先 commit，才能算錢）

```bash
PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py exposure --counts <任務資料夾>/counts-<run>
```

把印出的 JSON 原樣加到 `docs/en/research-registry.json` 的 `events` 最後，commit。沒有 commit，下一步不會開始。

## 4. 買賣，只看知道多少

```bash
PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py trade --counts <任務資料夾>/counts-<run> --out <任務資料夾>/trades-<run> --workers <同上>
```

- 印出的和 `known.json` 只有筆數：買不到、晚買到、價格接不起來、沒結算、判不出來、算得完整、交叉表。沒有任何報酬。
- 把 `counts-<run>/summary.json` 存成 `tasks/20261228-core-stop-net-return/results/counts.json`，`known.json` 存成同資料夾的 `known.json`（都要 `git add -f`），**先 commit，再做第 5 步**。
- 不打開 `trades.parquet` 來看。`within_limit` 是 `false` 也照樣往下做，只是頭條換一句。

## 5. 彙總

```bash
PYTHONPATH=. uv run python tasks/20261228-core-stop-net-return/run.py summary --counts <任務資料夾>/counts-<run> --trades <任務資料夾>/trades-<run> --out <任務資料夾>/result-<run>
```

- 把 `summary.json`、`run_receipt.json` 複製到 `results/`（`git add -f`），不要重新排版。
- **先看 `largest_holds`**：抱滿最賺的 10 筆，對照還原線圖或原始報價，看漲幅是不是真的。有一筆是資料錯，就停下來寫在 PR 裡問，不自己拿掉重算。

## 6. 寫報告（`report.md`）

全部從 `summary.json` 抄，不另算。單位是投入金額的百分比，已扣成本。

1. 頭條 `headline.text` 一字不改，下一行接 `headline.sample`。
2. 照登記 M4 的 P1 到 P5、補充、附錄。三種停損永遠照同樣順序並列；平均旁邊一定有中位數。
3. `checks` 裡 `in_text` 有東西的，或錯殺、可比筆數明顯不同的，寫進正文；其他一句話帶過。
4. `few_events` 的「停損減抱滿」寫明：拿掉的是抱滿最賺的，本來就偏向停損。
5. 限制：這段歷史看過；不確定有多大，算不出來（登記 M5）；事件重疊；下市股不完整；不是帳戶報酬。
6. 不寫「有幫助」「更好」「更差」「贏」「輸」，不建議用哪一種。

`study.json`、web report、承接脈絡和 `docs/en/research-program.md` 的現況照[收尾條件](../../docs/en/research-program.md#收尾條件)放同一支 PR。

## 7. 壞了怎麼辦

| 狀況                                | 做法                                                              |
| ----------------------------------- | ----------------------------------------------------------------- |
| 跑到一半中斷                        | 用新的 `--out` 資料夾，同一個 `--run-id`，從那一步重跑            |
| `is not empty; use a new folder`    | 同上，做完的資料夾不覆寫                                          |
| 世代被清掉，或 `count again`        | 用現行世代、新的 `--run-id` 從第 2 步重來，曝光另加一筆；舊的留著 |
| `HEAD does not contain the merged…` | 從最新 `origin/main` 重開分支                                     |
| `0050 changes its price level`      | 停。0050 的分割沒有還原，同期比較會全錯，回報                     |
| 數字不合理                          | 先查程式和資料，寫在 PR 裡問；不改規則                            |
