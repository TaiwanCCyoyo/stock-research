# WP1 執行步驟：只數事件，不讀任何結果

- 對象：在使用者電腦上執行 WP1 的 mission 分身（共用資料與 producer 在那台電腦上）。
- 依據：[mission](mission.md) V0、V1、V3、V5、V8、V9；程式 `research_core/ma_bull_terrain_counts_v1.py` 與 `tasks/20261221-ma-bull-terrain/wp1_counts.py`（[卡片](cards/ma-bull-terrain.md)第 4 節）。
- **撰寫者**：Coda 研究均線多頭 × 支撐壓力的分身。這份步驟和程式由同一個 PR 送 Jean 審，合併後才照做。

## 0. 前提（開始前逐項確認）

1. 本 PR 已合併；#204、#211 已合併；分價量地形研究的 hold 已 release（holder `volume-terrain` 不在 `held_generations()` 裡，或已確認不影響本研究要讀的世代）。
2. 從最新 `origin/main` 開 WP1 的 task branch，一個 PR 只放 WP1。
3. 不在平日 18:00–18:45（Asia/Taipei）跑；`StockProject-*` 任何一個 `State=Running` 就等。程式每 100 檔會再呼叫一次 `assert_producer_idle()`，被擋下就停，不要繞過。預估時間（第 3 步）會跨過 18:00 就改天或等 18:45 之後。
4. 只終止自己啟動的 PID，不用 `taskkill /IM python.exe` 之類的指令。

## 1. 這個包不能做的事

- 不呼叫 `label_outcome`、`trade` 或任何打分函式；不寫任何讀 t0 之後價格的程式；不看任何事件的事後漲跌，包括「順手看一眼」。
- 不加 exposure 事件（那是 WP2 第一次讀結果前的事）。
- 不讀 2026-10-12 以後的資料；不讀也不用 #204 的結果。
- 不改 `ma-bull-terrain.v1`、MA1、`volume-by-price.v1` 的定義。程式跑不起來需要改時，改法寫進 WP1 PR，並寫明只看過事件數與錯誤訊息。

## 2. 準備

```bash
git fetch origin && git switch -c <wp1 task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_ma_bull_terrain_v1.py scripts/tests/test_ma_bull_terrain_counts_v1.py
PYTHONPATH=. uv run python -c "from research_core.maintained_adjusted_daily import current_generation; print(current_generation())"
```

記下 `current_generation()` 回傳的世代（`generation`）與它的 `asof`。**整個研究（probe、full、WP2）只用這一個世代**：第一次執行時程式 hold 它（holder `ma-bull-terrain`），之後執行結束或出錯都**不** release；`ma-bull-terrain` 已經 hold 別的世代時程式直接停止。工作目錄有未 commit 的追蹤檔變更時程式也停止，從乾淨的 commit 跑。

## 3. 20 檔探測（量運算、檢查並行結果相同）

```bash
PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp1_counts.py probe --generation <generation> --out <新的空資料夾>
```

- 用 pattern-stops 的 20 檔探測清單（`representative_codes`），依序跑 1、2、4 個 worker；2、4 個 worker 的每檔結果必須和串行逐值相同（不同就報錯停止）。記憶體不夠的 worker 數會記 `not_run`。
- 看 `summary.json`：`recommended_workers`、`recommended_extrapolated_full_wall_seconds`、各 worker 的峰值記憶體；`counts.universe.quality_true_bad_ohlc`；`benchmark.valid_rows`（0050 有讀到）。
- 停止條件：0050 沒有有效列（程式會停）；並行結果不同；任何一檔報錯。照實回報，不換資料來源。

## 4. 全母體計數

```bash
PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp1_counts.py full --generation <generation> --out <新的空資料夾> --workers <probe 建議的數>
```

- 中斷後用同一個 scratch run 接著跑：加 `--resume-run <scratch run 名稱>`（名稱在 log 與 `summary.json` 的 `scratch_run`）。scratch run 裡存著這次的身份（世代、截止日、乾淨的 commit、母體與產業對照的 SHA-256；只供續跑核對，不進結果收據）；接著跑時身份有任何一項不同就停止，請開新的 run，不要改身份檔。只有 parquet 存在、而且 tally 行帶著同一身份的檔才跳過，其餘重算。
- 產出：`summary.json`（計數，含身份）、`events.parquet`（每個事件 t0 已知的欄位，沒有結果欄）、`industries.json`（這次用的產業對照）、`run_receipt.json`。`events.parquet` 留在輸出資料夾，不 commit；WP2 從同一個世代重算。**WP2 的產業子群用這次 `full` 存下的 `industries.json`，不重讀當下的分類**，所以 `industries.json` 和 `summary.json` 一起 commit 到 WP1 PR（它只是代碼對產業名稱，不含價格）。

## 5. 要寫進 WP1 PR 的表（`tasks/20261221-ma-bull-terrain/wp1.md`）

全部從 `summary.json` 抄，不另算：

1. 世代、`asof`、code commit、`run_receipt.json` 裡 `summary.json` 的 SHA-256、worker 數、wall／CPU、峰值記憶體，以及 probe 的串行與 2、4 worker 比較。
2. 母體（`counts.universe`）：讀到的檔數、有事件的檔數、主樣本檔數、沒有有效列的檔數、**最後有效日早於 2026-10-12 的檔數**、`quality_true_bad_ohlc` 的列數與檔數、MA1 天數。
3. 排除流程（`counts.waterfall`）：冷卻後事件數 → ATR0 不是正數 → t0+120 超過 2026-10-12 → 無法分組 → 控制變數未知 → 主樣本；控制變數未知依變數拆（`control_unknown_by_variable`）。
4. 主分組（`counts.groups`）：G0、G1a、G1b、G1c、G2、G3 的事件數、檔數、有 ≥ 10 筆事件的年份數、各年事件數；G0 的「上下都沒有帶」與「有帶但不靠近」（`g0_kind`）。
5. 四個主比較（`counts.comparisons` P1–P4）：兩側的事件數、檔數、年份數與 `event_part_of_minimum`；`dist60` × `ret20` 五等分格子的格數、稀疏格子比例與是否超過 20%（每格兩側事件數的表放附錄）。
6. 三個旗標（`counts.flag_states`、`counts.flag_overlap`）：分價量與價格前高前低各自的狀態計數（含無法判定）；三個旗標都判定得了的事件數，A、S、R 各自、兩兩、三者同時成立與都不成立的事件數。
7. X 族（`counts.x_family`）、W 族（`counts.w_family`）、子群（`counts.subgroups`）：每項兩側的事件、檔數、年份與 `event_part_of_minimum`，以及未知數。
8. 一句話寫明：本 PR 沒有計算或讀取任何結果；V4 門檻裡「Y = 1 與 Y = 0 各 ≥ 50」要到 WP2 才知道。

## 6. 看完計數之後

- **`quality_true_bad_ohlc` 大於 0**：列出是哪些檔、哪些日子，寫進 PR，請 Jean 決定處理方式；決定前不開 WP2。程式把這些列對所有用到的地方（分價量帶、均線、資格、`Bars`）一律當成缺價（卡片 4.2）。
- **某個比較的一側 `event_part_of_minimum` 是 false**：照實寫，不自己改門檻。V8 允許在 WP2 之前用 amendment 放寬 K 或距離門檻，要不要放寬由 Jean 決定，修正 PR 寫明只看過事件數。
- 計數看起來不合理（例如某組為 0、某年突然少很多）：先查程式與資料讀取，寫出查到的原因；不因為「數量不好看」改定義。
- WP1 PR 由 Jean 審、Jean 合併。合併後才進 WP2；WP2 的步驟另寫。

## 7. 收尾

- **WP1 結束時不 release**：確認 `held_generations()` 列著 `ma-bull-terrain` 和第 2 步記下的世代，WP2 讀同一個世代。只有在 WP2 讀完、或研究明確放棄時，才執行 `wp1_counts.py release --generation <generation> --study-done`。
- scratch run 依 `research_core/scratch_runs.py` 的規則保留到 WP2 用完同一世代，或照平常規則清理。
- 回報：PR 連結、主樣本事件數、四個比較是否都達到事件、檔數、年份的門檻、`quality_true_bad_ohlc`、有沒有遇到要 Jean 決定的事。
