# WP1 執行步驟：只數事件、配好對照，不讀任何結果

- 對象：在使用者電腦上執行 WP1 的 mission 分身（共用資料與 producer 在那台電腦上）。
- 依據：[mission](mission.md) V0、V1、V2、V5、V6、V9、V10；程式 `research_core/lei_bottom_counts_v1.py` 與 [`wp1_counts.py`](wp1_counts.py)（細節見[卡片](cards/lei-bottom.md)）。
- 撰寫者：Coda 研究老雷底部型態的分身。步驟和程式由同一個 PR 送 Jean 審，**合併後才照做**。

## 0. 開始前逐項確認

1. **三項證據**（mission 的生效條件），程式會查，缺一項就停：

    | 證據                                                         | 怎麼查                                                                                                                                       |
    | ------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------- |
    | 方向草稿是 `stage: agreed`                                   | `check` 讀 `direction-draft.md`                                                                                                              |
    | 兩個確認欄都有連結                                           | `check` 讀 `owner_purpose_confirmed`、`fake_headline_approved`                                                                               |
    | 登記已合併（#218 `49c4dff3`、#219 `71e39d3c`），WP0 也已合併 | `check` 確認這些 commit 都在目前的 HEAD 裡、`origin/main` 已有這支程式，而且這個分支沒有改過 `research_core/`、`wp1_counts.py`、登記兩份文件 |

2. 從最新 `origin/main` 開 WP1 的 task branch，一個 PR 只放 WP1。工作目錄要乾淨（沒有未 commit 的追蹤檔變更）。
3. 不在平日 18:00–18:45（Asia/Taipei）跑；任何一個 `StockProject-*` 是 `State=Running` 就等。程式每 100 檔會再呼叫一次 `assert_producer_idle()`，被擋下就停，不要繞過。預估會跨過 18:00 就改到 18:45 之後。
4. 只終止自己啟動的 PID，不用 `taskkill /IM python.exe` 之類的指令。

## 1. 這個包不能做的事

- 不呼叫 `race`、`label_stock`、`trade`、`first_failure` 或任何打分函式；不寫讀 t0 之後價格的程式；不看任何事件的事後漲跌，包括「順手看一眼」。
- 不加 exposure 事件（那是 WP2 第一步）。
- 不讀 2026-10-12 以後的資料。不碰 #185、#187、#188。
- 不改型態、配對、門檻。程式跑不起來需要改時：先停，改法另開修正 PR 給 Jean 審，寫明只看過計數與錯誤訊息；合併後再從新的 `origin/main` 重跑。這個分支改了 `research_core/`，程式會拒絕執行。

## 2. 準備

```bash
git fetch origin && git switch -c <wp1 task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_lei_bottom_v1.py scripts/tests/test_lei_bottom_counts_v1.py
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp1_counts.py check
PYTHONPATH=. uv run python -c "from research_core.maintained_adjusted_daily import current_generation; print(current_generation())"
```

- `check` 印出三項證據和用到的 commit，貼進 WP1 PR。
- 記下 `current_generation()` 的世代（`generation`）與 `asof`。**整個研究（probe、full、WP2）只用這一個世代**：第一次執行時程式 hold 它（holder `lei-bottom-patterns`），之後結束或出錯都**不** release；已經 hold 別的世代時程式直接停止。

## 3. 小量試跑：20 檔

```bash
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp1_counts.py probe --generation <generation> --out <新的空資料夾>
```

- 用 pattern-stops 的 20 檔探測清單，依序跑 1、2、4 個 worker；2、4 個 worker 的每檔結果必須和串行逐值相同。記憶體不夠的 worker 數記 `not_run`。
- 看 `summary.json`：`recommended_workers`、`recommended_extrapolated_full_wall_seconds`、各 worker 的峰值記憶體、`quality_true_bad_ohlc`、`suspended_rows`、`events`。
- **`events` 有 0 也照實記**，不當成市場結論，也不改門檻；先確認沒有任何一檔報錯，就可以往下跑全母體。
- 20 檔配不到幾組對照是正常的（一天只有 20 檔可選），`matching_status` 只證明程式會跑，不拿來判斷卡尺。

**停下來回報，不往下跑**：

- 0050 沒有有效列；
- 並行結果和串行不同；
- 任何一檔報錯，或「detectors' valid days differ」；
- 外推時間會撞到 18:00–18:45。

## 4. 全母體

```bash
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp1_counts.py full --generation <generation> --out <研究資料根目錄>/tasks/20261223-lei-bottom-patterns/wp1-full --workers <probe 建議的數>
```

- 逐檔算完之後，主程序把所有股票放在一起做同日排名與配對。用 1,500 檔 × 3,700 天的假資料試過，這一步約 80 秒、峰值約 4.4 GB；真實母體多一些，開始前確認有 8 GB 以上可用記憶體。
- 中斷後接著跑：加 `--resume-run <scratch run 名稱>`，`--out` 給新的空資料夾。世代、截止日、commit、母體、產業對照任何一項不同就停止，請開新的 run，不要改身份檔。
- 產出：

    | 檔案               | 內容                                                         | commit？                        |
    | ------------------ | ------------------------------------------------------------ | ------------------------------- |
    | `summary.json`     | 三項證據、世代、全部計數                                     | 是                              |
    | `industries.json`  | 這次用的產業對照；WP2 沿用，不重讀                           | 是                              |
    | `run_receipt.json` | 各檔 SHA-256、程式 commit、讀了哪些資料                      | 是                              |
    | `events.parquet`   | 每種比較冷卻後的全部事件與 t0 已知的欄位，沒有結果欄         | 否，留在研究資料根目錄給 WP2 讀 |
    | `status.parquet`   | 每個事件在每一種配對裡的狀態（配到、配不到、哪一項未知）     | 否，同上                        |
    | `pairs.parquet`    | 每筆事件的對照、權重、距離、名次。**WP2 直接用這份，不重配** | 否，同上                        |

- 要 commit 的三個檔複製到 `tasks/20261223-lei-bottom-patterns/wp1/`，用 `git add -f`（`.gitignore` 預設擋掉任務資料夾裡的 JSON）。

## 5. 寫進 WP1 PR 的表（`tasks/20261223-lei-bottom-patterns/wp1.md`）

全部從 `summary.json` 抄，不另算：

1. `prerequisites`（三項證據）、世代、`asof`、code commit、worker 比較、wall／CPU、峰值記憶體；`events`、`status`、`pairs`、`industries`、`summary` 的 SHA-256。
2. 母體（`counts.universe`）：讀到、有合格日、沒有有效列、**最後有效日早於 2026-10-12** 的檔數；`quality_true_bad_ohlc`、`widened_high_low`、`suspended_rows`。`suspended_rows` 是 0 就寫明「這個世代認不出停牌，全部叫非有效日」。
3. 樣本期第一天與最後一天（`counts.sample`）；2010 年的事件數（`events_2010`）。
4. 未知率（`counts.unknown`）：P1、P2 的形狀與配對變數，兩側分開，過不過 10%（`over_limit` 列出超過的）；`unknown_share_of_all_days` 與 `event_inputs_of_true_days` 只並列，不拿來過門檻；原因（`unknown_reasons`）與各年。
5. 主比較（`counts.matchings.P1`、`P2`）：排除流程、配不到的比例、每筆幾檔對照；兩側的筆數、檔數、年份、前後段與 `enough`；五個標準化差與 `comparability`；四個只報不配的變數。
6. S7、S8、S10、A1–A8、I 族重新配對的同一組數字（放附錄）；I 族四格（`counts.conditions`）。
7. 2B 與 W 同一天、120 日窗口重疊的筆數（`overlap`）；`LW` 與 `LW_lower_second` 同一天的筆數；2B 前段長短四組的筆數。
8. M 頂與頂部 2B 只報筆數（`tops_shape_only`）。
9. 用實際筆數重算的辨識力（`smallest_visible_difference`）。
10. 一句話寫明：本 PR 沒有計算或讀取任何結果；「先漲、先跌各 ≥ 50」要到 WP2 才知道。

## 6. 看完計數之後

看 `counts.stop_before_wp2`。P1、P2 任一項是 `true`，WP1 PR 照送，**WP2 不開始**：

| 旗標                 | 意思與處理                                                                                                                        |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `unknown_over_10pct` | 未知率超過 10%。寫出原因與集中的年份，是不是兩種型態共同造成，請 Jean 決定（mission V5）；要改規則只能走修正 PR（V9），不放寬 10% |
| `not_comparable`     | 標準化差超過 0.25，或配不到超過 20%。同上                                                                                         |
| `below_minimum`      | 有一側筆數不到下限，包括 0 筆。照實寫，這一項之後判定不了；下限不放寬                                                             |

- **`quality_true_bad_ohlc` 大於 0**：列出哪些檔、哪些日子，請 Jean 決定；決定前不開 WP2。
- `comparability` 是 `limited`：不用停，寫成限制，S9 之後要和主結果並列。
- 計數看起來不合理（某年突然是 0、某欄全未知）：先查程式與資料讀取，寫出原因；不因為數量不好看改定義。
- WP1 PR 由 Jean 審、Jean 合併。

## 7. 收尾

- **WP1 結束時不 release**：確認 `held_generations()` 列著 `lei-bottom-patterns` 和第 2 步的世代。只有在 WP2 讀完，或研究明確放棄時，才執行 `wp1_counts.py release --generation <generation> --study-done`。
- scratch run 保留到 WP2 用完同一世代。
- 回報：PR 連結；P1、P2 各有多少筆、配到幾成、可不可比；`stop_before_wp2`；有沒有要 Jean 決定的事。
