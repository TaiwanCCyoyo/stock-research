# 卡片：均線多頭排列 × 支撐壓力的事件、分組、結果與打分（`ma-bull-terrain.v1`）

- 卡片版本：v1（2026-12-21）。本研究 [mission](../mission.md) 的 WP0：把 V1–V6 與 V3、V4、V5 的打分寫成程式。
- 程式：`research_core/ma_bull_terrain_v1.py`；合成資料測試：`scripts/tests/test_ma_bull_terrain_v1.py`。測試不讀任何市場資料。
- 事件用 `entry-states.v1` 的 `ma1`；帶用 [`volume-by-price.v1`](../../20261218-volume-terrain/cards/volume-by-price.md)；冷卻用 `pattern_scan_events_v1.per_group_cooldown`。這張卡不改它們。
- **規則以 mission 為準。** 這張卡只寫 mission 以外、程式寫到才碰到的細節（第 3 節），都是代理預設：WP2（第一次讀結果）開始前可以經審查修改，改法走 amendment PR；WP2 開始後一律不改。
- **撰寫者**：Coda 研究均線多頭 × 支撐壓力的分身。

## 1. 對應表

| mission                        | 程式                                                                                                                                                           | 讀不讀 t0 以後 |
| ------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------- |
| V1 事件、資格、冷卻            | `select_events(ma1, eligible)`                                                                                                                                 | 否             |
| V1 一檔的列（輸入契約見 3.11） | `Bars.from_arrays(open, high, low, close, status)`；`status` 是 `DAY_VALID`、`DAY_SUSPENDED`（停牌）或 `DAY_MISSING`（缺價）                                   | —              |
| V2 結果用的季線 `Q`            | `outcome_average(close, valid)`                                                                                                                                | —              |
| V2 主結果                      | `label_outcome(bars, t0, atr0, last)` → `Outcome`（`kind`、`y`、`decision`、`label_day`、停牌與缺價天數）                                                      | **是**         |
| V3 帶                          | `volume_bands(stock_bars)`（分價量）、`price_lines(bars)`（價格前高前低，X 族）；都回傳 `BandSource`，`BandView.known` 為 False 是無法判定，一側 None 是沒有帶 | 否             |
| V3 三個旗標                    | `flag_a`（A1／A2／A3／none／unknown）、`flag_s`（S／S_in_band／none／unknown）、`flag_r`（R／none／unknown）、`flags`                                          | 否             |
| V3 主分組                      | `main_group(flags)`（G0、G1a、G1b、G1c、G2、G3 或 unknown）；`g0_kind`（no_band／away）                                                                        | 否             |
| V3 控制變數                    | `controls(bars, t0, sma60, atr0, turnover20)`                                                                                                                  | 否             |
| V4 W 族                        | `w1`（糾結後發散）、`w2`（相對放量）、`w3`（長均線向上）、`w4`（接近一年高點）                                                                                 | 否             |
| V5 子群                        | `market_up(close0050, valid0050, t0)`、`electronics(industry)`                                                                                                 | 否             |
| V6 單筆進出                    | `trade(bars, outcome, t0, last, bench_open, bench_valid)` → `Trade`；`stopped_returns`（中途停止的兩個敏感度）                                                 | **是**         |
| V3 模型與控制後差距            | `fit_logistic`（加權 IRLS、L2 λ＝1、只標準化連續變數）、`design`、`fit_groups`、`contrasts`（P1–P4）                                                           | **是**（用 Y） |
| V3 重抽與 p 值                 | `bootstrap(events, statistic)`（股票×年度兩向、每輪重估；不可估的輪次記缺值）、`interval_and_p` → `Draws`（區間、保守 p、有效輪數）                            | **是**         |
| V4 判定                        | `comparison_gate`、`holm`、`verdict`（不可估一律判定不了）、`overall`、`half_split`                                                                            | **是**         |
| V4 X、W 族                     | `indicator_ame(events, indicators, target)`、`indicator_gate`、`indicator_half_split`                                                                          | **是**         |
| V5 S 族                        | `interaction(events, name, level)`：`AME(level=1) − AME(level=0)`                                                                                              | **是**         |
| V3 逐年 Brier、重疊            | `rolling_brier(events, calendar)`（`label_day` 早於該年第一個交易日才進訓練）、`overlap` → `Overlap`（`quintile_cells`）                                       | **是**         |

**WP1 只能用「讀不讀 t0 以後」為「否」的函式**（加上母體覆蓋的計數）。`label_outcome`、`trade` 與打分函式都屬於 WP2。

打分函式吃的事件表一列一個事件，欄位：`code`、`year`（t0 的日曆年）、`t0`（日曆位置）、`label_day`、`group`、`y`，以及 `dist60`、`ret20`、`atrp`、`liq`；X、W 族另加 0/1 的條件欄，S 族另加 0/1 的子群欄。排除（未知、無法分組、控制變數未知）由呼叫端先做，函式不補值。

## 2. 合成測試對應 mission 與審查列的邊界

| 邊界                                                                                               | 測試                                                                                                                                    |
| -------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| 第 1 天達標、第 5 天跌破、同一天兩者都成立（算跌破）                                               | `test_first_day_up`、`test_day_five_down`、`test_same_day_up_and_down_counts_as_down`                                                   |
| 季線窗口內有停牌，仍同一天判斷兩個條件；停牌 80 天後才達標；停牌與缺價分開計數                     | `test_suspension_inside_the_average_window_…`、`test_up_after_an_80_day_suspension`                                                     |
| 120 天未決（Y = 0，標籤在 t0+120 可知）；結果決定前全段停止；決定後才停止不改結果                  | `test_undecided_after_120_sessions_…`、`test_stopped_before_a_decision`、`test_stopping_after_…`                                        |
| 排除只看 t0 已知的事                                                                               | `test_window_past_the_cutoff_and_bad_atr_…`                                                                                             |
| 突破後 A1／A2／A3／失效、突破日影線不算回測、取較晚的突破、s = t0、較晚候選無法判定                | `test_breakout_held_…`、`test_a_wick_…`、`test_back_in_band_…`、`test_a_failed_later_…` 等                                              |
| 支撐：收在上緣（S）、帶內（S_in_band）、超過 1 ATR 一點、跌破一天、沒測試、振幅剛好 4 ATR 與多一點 | `test_support_flag_edges`、`test_support_broken_once_…`、`test_slow_range_…`                                                            |
| 旗標 A 與 R 同時成立（主分組 G1，重疊照數）；主分組遇到無法判定的取值                              | `test_resistance_flag_and_overlap_…`、`test_main_group_order_and_unknowns`                                                              |
| D+1 開盤買、D+1 收盤達標、D+2 開盤賣；5 天都一價到底；決定日早於進場日；0050 沒有有效開盤；不結算  | `test_buy_on_t0_plus_1_…`、`test_one_price_days_…`、`test_a_decision_strictly_…`、`test_no_benchmark_…`、`test_exit_after_the_cutoff_…` |
| 逐年 Brier：走滿 120 日的未決要到 t0+120 後才進訓練                                                | `test_rolling_brier_trains_on_labels_known_before_the_year`                                                                             |

## 3. 程式才碰到的細節（代理預設）

- **3.1 一價到底當成交不到的近似。** 開盤無效或最高價等於最低價的日子不能進出場。這是「買不到或賣不掉」的近似，不一定是漲跌停；報告寫進限制。各組的淨報酬分母（結算筆數）與超額分母（0050 可對照的筆數）分開報。
- **3.2 t0 的 `Q` 一定有值。** t0 是合格日（60 個連續有效研究價），所以 `Q(t0)` 有定義；沒有時 `label_outcome` 報錯而不是記未知，因為那代表呼叫端沒先套資格。
- **3.3 中途停止的判定。** 未決時，若這檔在 t0 之後到 `last` 的最後一個有效日早於 t0+120，記中途停止；最後有效日剛好是 t0+120 仍算未決。兩者 Y 都是 0、標籤可取得日都是 t0+120。
- **3.4 價格前高前低的邊界。** `H(d)` 在不低於 d 的收盤時算上方帶，`M(d)` 在不高於收盤時算下方帶，邊界容差和 `Profile.band_above`／`band_below` 相同；收盤剛好等於前高或前低時，線照樣保留，所以隔天突破前高記得到旗標 A′。
- **3.5 旗標 A 的候選有無效收盤。** 某個候選 s 的 [s, t0] 有無效收盤時，和帶無法判定一樣處理：在找到較晚的符合候選之前遇到，旗標 A 記無法判定。
- **3.6 子群內的平均。** S 族的子群 AME 只在該子群、比較兩組的事件上平均；P1 的 G1a、G1b 依該子群裡的事件數加權。
- **3.7 W1 的最小值。** 糾結窗口裡的 spread 都是正數時，`spread(t0) ≥ 2 × 最小 spread`；最小值剛好是 0（四條均線相同）時，條件只剩 `SMA5` 上升。
- **3.8 逐年 Brier 跳過的年份。** 除了訓練少於 200 筆，訓練事件全是同一種結果時也跳過（模型估不出來）。
- **3.9 持有期最大跌幅。** 從進場開盤價算，到出場前一天為止的有效收盤最低點；沒有跌就是 0。
- **3.10 重抽輪次。** 某一輪的權重全是 0（沒抽到任何事件）就記缺值、不補輪，報告寫出缺值輪數。
- **3.11 輸入契約（`Bars`）。** 呼叫端標為有效（`DAY_VALID`）的列，開高低收都必須是有限正數，而且最低價 ≤ 開盤、收盤 ≤ 最高價（容許 1e-9 的相對捨入誤差）；不符合就在建構時報錯，不把缺影線當成「沒回測」或「沒有帶」。不給 `status` 時，這種列記為缺價。0050 的開盤必須是有限正數才算可對照。
- **3.12 只容許浮點誤差的比較。** 結果的兩個條件用 `below`（收盤低於季線超過相對 1e-9）與 `at_least`（收盤不低於目標減相對 1e-9）；季線 `Q` 每個窗口各自加總，不用累計和相減。1e-9 只吸收浮點誤差，不是經濟門檻：一個真實的 1e-6 跌破仍算跌破。
- **3.13 不可估就是缺值，不外推。** 比較的任一側（P1 的 G1a、G1b 合起來；子群裡各自）沒有（加權）事件、樣本只有一種結果、或模型不收斂時，控制後差距記缺值；P1 裡沒有事件的 G1 子組不參與加權。缺值的估計、前後段任一段缺值，判定一律是「判定不了」，不是「看不出差別」。
- **3.14 重抽的有效輪數與 p。** `bootstrap` 在呼叫統計前先看這一輪：沒抽到事件、或（預設 `binary=True`，所有 0/1 結果的估計）抽到的事件只有一種結果，這一輪記缺值，不呼叫統計；統計丟出擬合錯誤或回傳非有限值也記缺值，不中止整個計算。V6 報酬這類不用 Y 的統計用 `binary=False`，不因只有一種結果而丟輪。輪數為 0 直接報錯。2,000 輪裡可估的輪次少於 95%（1,900 輪）時判定不了；沒有任何可估輪也判定不了。區間只用可估的輪次；雙尾 p 的分母是全部 2,000 輪，每個缺值輪同時算進兩邊：`p = (1 + 2 × (min(#≤0, #≥0) + #缺值)) ÷ 2001`，上限 1。
- **3.15 X、W 族的門檻與前後段。** 條件為 1 與為 0 的兩側都要達到 V4 的最少事件數（`indicator_gate`），前後段各自重估用 `indicator_half_split`；判定同樣用 `verdict`。WP2 呼叫端照這三個介面做，不另寫。
- **3.16 重疊格子。** 五等分的切點是全部事件的分位數去掉重複值，所以有大量相同值或整欄是常數時格數會少於 25（常數就是一格）；每個事件恰好落在一格，兩側計數總和等於兩組事件數。沒有事件時記為無法判斷（`flag` 為 None），不顯示成沒有警示。

## 4. WP1 計數（`ma-bull-terrain.v1/wp1-counts`）

- 程式：`research_core/ma_bull_terrain_counts_v1.py`（`event_rows`、`summarize`）與 `research_core/ma_bull_terrain_run_v1.py`（世代與續跑）；執行（一次性 CLI，只組裝上述函式）：`tasks/20261221-ma-bull-terrain/wp1_counts.py`（`probe`、`full`）；步驟：[wp1-runbook.md](../wp1-runbook.md)；合成資料測試：`scripts/tests/test_ma_bull_terrain_counts_v1.py`、`scripts/tests/test_ma_bull_terrain_run_v1.py`（含執行檔 CLI 的 release 防護）。
- 只用第 1 節「讀不讀 t0 以後」為「否」的函式。唯一和 t0 之後有關的是「t0+120 是否晚於 2026-10-12」，只看 t0 的日期（V2 未知）。事件表有結果欄就報錯（`assert_no_outcome`）。
- 排除依序計數：ATR0 不是正數 → t0+120 超過 2026-10-12 → 無法分組 → 控制變數未知；一個事件只算第一個符合的原因。旗標的狀態計數用前兩項沒有排除的事件（分組與控制變數不必已知）；X 族的樣本另要控制變數已知、三個旗標都判定得了，X3、X4 再要價格前高前低的 A′、S′ 判定得了。
- V4 門檻只報事件數、檔數、年份三部分（`event_part_of_minimum`）；「Y = 1 與 Y = 0 各 ≥ 50」要結果，留給 WP2。

代理預設（WP2 讀結果前可以經審查修改）：

- **4.1 均線與資格。** `ma1` 用 `technical_daily_v1.compute_technical` 的 SMA5／10／20／60 與 `entry_states_v1.price_states`；給 `price_states` 的有效列和 `Bars` 一致（`Quality` 為真而且開高低收可用）。資格用 `daily_qualification(..., ordinary_reference=True)` 的 `base_eligible`，冷卻用 `select_events`。
- **4.2 `Quality` 為真但開高低收不可用的列。** 開高低收有缺、不是正數或順序不對（3.11）時，`prepared_valid` 把這列的 `Quality` 改成假、開高低收改成 NaN，再交給分價量帶、`technical-daily.v1`、資格規則與 `Bars`，所以每個訊號看到的是同一個缺價日；原始欄（`RawClose`、`VolumeLots`）照讀到的留著，和其他非有效列一樣。不中止整個計算，每檔計數 `quality_true_bad_ohlc`；有任何一列時，WP2 開始前要經審查決定處理方式。
- **4.3 停牌與缺價。** WP1 把所有非有效日記成缺價；停牌與缺價的區分只影響結果的計數，留給 WP2。
- **4.4 `liq`。** 用資格條件的前 20 日平均原始成交額（`daily_qualification` 以千元為單位）乘 1000，再取 `log(1 + x)`。
- **4.5 獨立旗標。** 旗標 A 在 A1、A2、A3 時算 1；旗標 S 只有 `S` 算 1（`S_in_band` 算 0）；旗標 R 是 `R` 算 1。
- **4.7 一個世代與執行身份**（`research_core/ma_bull_terrain_run_v1.py`）。研究從 probe 到 WP2 只讀一個世代：第一次執行 hold（`ma-bull-terrain`），之後的執行都不 release，已 hold 別的世代就停止；只有 `release --study-done` 釋放。`full` 接著跑時，scratch run 的身份（世代、截止日、乾淨的 commit、母體、產業對照 SHA-256）必須完全相同，每檔的 tally 行也帶著身份；只有 parquet 與同身份 tally 都在的檔才跳過。工作目錄有未 commit 的追蹤檔變更時不執行。這個身份只供續跑核對，不進結果收據；收據照平常記世代與 commit。WP2 的產業子群用 WP1 `full` 存下的 `industries.json`。
- **4.6 子群的讀取。** 產業用 producer `symbol_meta.sqlite` 的 `industry_category`（現在的分類，唯讀，讀取中檔案變動就報錯）；大盤用同一世代 0050 的 `reference_factor_adjusted` 收盤，`Quality` 為真且收盤為正才算有效；0050 沒有任何有效列就停止。

## 5. WP2 結果與打分（`ma-bull-terrain.v1/wp2`）

- 程式：`research_core/ma_bull_terrain_wp2_v1.py`（第一段 `stock_outcomes`，第二段 `score_family`、`describe`）；先決條件：`research_core/ma_bull_terrain_run_v1.py` 的 `require_exposure`、`require_sha256`、`require_held`；執行（一次性 CLI）：`tasks/20261221-ma-bull-terrain/wp2_run.py`；步驟：[wp2-runbook.md](../wp2-runbook.md)；合成資料測試：`scripts/tests/test_ma_bull_terrain_wp2_v1.py`、`scripts/tests/test_ma_bull_terrain_run_v1.py`。
- **先決條件**（`wp2_run.py` 在讀任何檔或價格前依序檢查）：exposure 事件 `ma-bull-terrain-wp2-exposure` 已在 `docs/en/research-registry.json`（V0）；WP1 的 `events.parquet`、`industries.json`、`summary.json` 的 SHA-256 等於 [wp1.md](../wp1.md) 記的值；producer 閒置；研究 hold 的世代是 WP1 的 `2026-12-21-20261221T123054Z`；工作目錄乾淨。
- **第一段**：每檔用同一世代重算 WP1 的事件列（產業用 WP1 存的 `industries.json`），和 WP1 的列逐值比對，不同就停止（`EventMismatch`），不混用；然後只對主樣本（`unknown_reason` 為空）算 V2 結果、V6 單筆進出與描述欄。主樣本事件數必須等於 WP1 的 78,878。
- **第二段**：P、X、W、S 四族與 V6、逐年 Brier、兩個敏感度，各族用同一組股票 × 年度重抽（2,000 輪、種子 20261221；`bootstrap_many` 和 `ma_bull_terrain_v1.bootstrap` 抽法逐輪相同，只是一次擬合算同族的幾個估計）；每族 Holm（α = 0.05）；V4 門檻含 Y = 1、Y = 0 各 ≥ 50（`comparison_gate`、`indicator_gate`）；前後段各自重估；判定用 `verdict`；頭條用 `overall`。
- 不改 K、距離或 V4 門檻；P3 的重疊不足（WP1：65.1%）照 V3 寫成限制，不是停止條件；X4 的價格支撐旗標很少（WP1：7 筆），報告寫明辨識能力有限。

代理預設（第一次讀結果前可以經審查修改）：

- **5.1 停牌與缺價。** 非有效日裡，官方有這一列（`quality_reason` 沒有 `missing_official_quote`）而且成交量為 0（`volume_status == "zero"`）記停牌；其他記缺價。有效與否照 `prepared_valid`，和 WP1 相同。
- **5.2 W 族的方向（對稱）。** mission「兩個方向都算」解讀為：依估計值的正負號決定方向，在那個方向套同一個「有幫助」規則（Holm 拒絕、至少 3 個百分點、前後段同方向各至少 1.5 個百分點），成立就報「較高」或「較低」，否則照 `verdict` 報看不出差別或判定不了（`w_verdict`）。所以較低和較高一樣要兩段都穩定。P、X 族不受影響。
- **5.3 S 族的確認候選。** Holm 校正後拒絕，而且四格（比較的兩側 × 子群兩個值）各自達到 V4 門檻（`gate_side`），重抽有效輪數足夠，才列為 V7 確認候選；否則照報、寫明原因。這是 2026-12-22 審查決定「P3 非多頭的 G2 只有 150 筆、5 年，照報、不列確認候選」的寫法。`direction_for_v7` 是交互差的正負號。
- **5.4 `Q` 與 SMA60 不同。** t0 到結果決定日（未決為 t0+120）的有效日中，有一天 `Q` 和 `technical-daily.v1` 的 SMA60 相差超過相對 1e-9，或 SMA60 缺值，就記不同。
- **5.5 多頭排列維持天數。** 從 t0（含）起，SMA5 > SMA10 > SMA20 > SMA60 連續成立、而且四條都已知的交易日數，最多到 2026-10-12。
- **5.6 中途停止的兩個敏感度。** 只對有進場、而且沒有結算的中途停止事件算（`stopped_returns`）：最後有效收盤出場，與 −100%。
- **5.7 V6 的超額差。** 只用已結算、0050 可對照的交易；每側平均超額減 G0 平均超額，重抽不丟只有一種結果的輪（`binary=False`）；G1 是 G1a、G1b 合併。另列前 20 日平均原始成交額 ≥ NT$30m（`liq ≥ log(1 + 3×10⁷)`）的子集。
- **5.9 全母體與空檔。** `full` 不接受部分股票：母體必須是 1,942 檔、WP1 主樣本必須是 78,878，第一段標好結果的事件也必須是 78,878 才進第二段（`require_full_sample`）。沒有事件、或只有被排除事件的股票，在核對過和 WP1 一樣是空的之後，回傳欄位齊全的空表；WP1 有事件而重算沒有（或相反）一律停止。WP2 只核對 hold 仍在、而且是 WP1 的世代（`require_held`），不重建 hold。
- **5.8 第二段的計算紀律。** 四族、V6、Brier 與兩個敏感度是 8 個獨立工作，可以分給不同程序；每個工作自己用同一個種子抽，所以結果不依程序數而變。
