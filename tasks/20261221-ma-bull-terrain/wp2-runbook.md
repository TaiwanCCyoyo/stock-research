# WP2 執行步驟：結果、單筆進出與打分

- 對象：在使用者電腦上執行 WP2 的 mission 分身（共用資料、producer 與 WP1 的輸出都在那台電腦上）。
- 依據：[mission](mission.md) V0、V2–V9；WP1 計數 [wp1.md](wp1.md)；程式 `research_core/ma_bull_terrain_wp2_v1.py`、`research_core/ma_bull_terrain_run_v1.py`、`tasks/20261221-ma-bull-terrain/wp2_run.py`（[卡片](cards/ma-bull-terrain.md)第 5 節）。
- **撰寫者**：Coda 研究均線多頭 × 支撐壓力的分身。這份步驟和程式由同一個 PR 送 Jean 審，合併後才照做。
- 2026-12-22 審查已定：不放寬 K、距離或 V4 門檻；Y = 0／1 各 ≥ 50 在 WP2 檢查；P3 的重疊不足 65.1% 是外推限制，不是停止條件；P3 非多頭的 G2（150 筆、5 年）照報，不列確認候選；X4 的價格支撐旗標只有 7 筆，寫明辨識能力有限。

## 0. 前提

1. 本 PR 已合併；從最新 `origin/main` 開 WP2 的 task branch。WP2 的結果、exposure 事件與報告放同一個 PR。
2. `held_generations()` 列著 `ma-bull-terrain` 與世代 `2026-12-21-20261221T123054Z`。不是這個世代就停下回報，不換世代。
3. WP1 `full` 的輸出資料夾還在：裡面的 `events.parquet`、`industries.json`、`summary.json` 的 SHA-256 要等於 wp1.md 記的值（程式會檢查）。
4. 不在平日 18:00–18:45 跑；`StockProject-*` 有任何一個在執行就等；只終止自己啟動的 PID。第二段預估要跑幾十分鐘（第 3 步會量），會跨過 18:00 就改時間。

## 1. 這個包不做的事

- 不改 `ma-bull-terrain.v1` 的任何定義、門檻、種子或輪數；看過結果之後的修改一律是 v2，另開 amendment（V8）。
- 不讀 2026-10-12 以後的資料；不重跑 #204；不在第 2 步之前讀任何結果。
- 不提前 release hold；WP2 報告合併後才照第 7 步 release。

## 2. 先登記 exposure（第一個 commit，先於任何結果）

在 `docs/en/research-registry.json` 的 `events` 最後加一筆，`recorded_on` 填當天日期，commit 到 WP2 branch。程式在讀任何檔或價格之前檢查這筆是否存在、欄位是否相符；工作目錄有未 commit 的變更也不會執行，所以要先 commit。

```json
{
    "id": "ma-bull-terrain-wp2-exposure",
    "kind": "exposure",
    "scope": "taiwan-price-strategy",
    "state": "viewed",
    "window": { "start": "2010-01-04", "end": "2026-10-12" },
    "recorded_on": "<YYYY-MM-DD>",
    "source": "tasks/20261221-ma-bull-terrain/mission.md",
    "note": "Recorded before the first outcome of the preregistered ma-bull-terrain.v1 study (WP2: V2 outcome, V3-V5 P/X/W/S families, V6 trades). Fixed before any outcome was read: adjusted-daily-v1 generation 2026-12-21-20261221T123054Z (held as ma-bull-terrain), as_of 2026-10-12, PR17 universe of 1,942 codes and calendar, the WP1 events (events.parquet SHA-256 3e7962fa20eba2285a8c152326383ea61ef0e0b0e25e18b7bf88c92a07afdfbb, rebuilt and checked equal, main sample 78,878) and the WP1 industry mapping (industries.json SHA-256 69c82e3633a12c79371ac6120005d7097f91c9bbcaae68bf661364a354072d26). V4 gate per side: >= 300 events, >= 100 stocks, >= 8 years with >= 10 events, >= 50 of each outcome; Holm per family at 0.05; helpful needs >= 3 pp and both halves (2010-2017, 2018-2026-10-12) >= 1.5 pp; stock-by-year bootstrap 2,000 rounds, seed 20261221, 99% interval; costs 0.1425% each side plus 0.3% tax, versus 0050. All prices in the window were viewed by earlier studies, so results are descriptive with no validation period; confirmation needs a separate registration on later data (V7). Dates after 2026-10-12 are not read."
}
```

## 3. 20 檔探測（只量時間）

```bash
PYTHONPATH=. uv run pytest -q scripts/tests/test_ma_bull_terrain_wp2_v1.py scripts/tests/test_ma_bull_terrain_run_v1.py
PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp2_run.py probe --wp1 <WP1 full 輸出資料夾> --out <新的空資料夾>
```

- 第一段跑 1、2、4 個 worker，逐檔結果必須和串行相同；第二段用 5 輪量每族時間，`rough_full_seconds` 是外推到全母體、2,000 輪的粗估。
- probe 的 `summary.json` 只有時間，不含任何結果統計；探測也不要另外打開 20 檔的結果檔來看。
- 停止條件：`EventMismatch`（重算的事件列和 WP1 不同）、並行結果不同、任何一檔報錯。照實回報錯誤訊息，不改程式繞過。

## 4. 全母體

```bash
PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp2_run.py full --wp1 <WP1 full 輸出資料夾> --out <新的空資料夾> --workers <數>
```

- `full` 只跑全母體（1,942 檔、主樣本 78,878），不接受 `--codes`；hold 不在或不是 WP1 的世代就停止，不會重建。
- `--workers` 同時用在第一段（每檔）與第二段（8 個工作：P、X、W、S、V6、Brier、兩個敏感度）；結果不依 worker 數而變。
- 第一段中斷可用 `--resume-run <scratch run>` 接著跑（身份含 WP1 事件檔的 SHA-256）；第二段會從頭算。
- 產出：`summary.json`（全部判定與描述）、`outcomes.parquet`（每個主樣本事件的結果與交易，不 commit）、`run_receipt.json`。

## 5. 要寫進 WP2 PR 的內容（`tasks/20261221-ma-bull-terrain/wp2.md`）

全部從 `summary.json` 抄，不另算：

1. 執行身份：世代、commit、`summary.json` 與 `outcomes.parquet` 的 SHA-256、worker 數與時間、exposure 的 id。
2. **頭條**（`P.headline`：成立／不成立／分不出來）與 P1–P4：兩側事件、檔數、年份、Y = 1／0 數、是否達門檻、控制後差距（百分點）、99% 區間、p、有效輪數、Holm、前後段、判定。報告寫「先漲 4 個 ATR」，不寫「一直漲」或「會賺錢」。
3. X1–X4、W1–W4（W 依估計方向套同一個「有幫助」規則，報「較高／較低」，卡片 5.2）、S1–S4（Δ、區間、p、Holm、四格是否達門檻、是否確認候選與原因）；X4 寫明價格支撐旗標只有 7 筆。X3、X4 看不出差別而 P1 或 P3 有幫助時，寫成「沒有看到分價量在價格前高前低之外多給資訊的證據」，不寫成已證明沒有增益（V4）。
4. 逐年 Brier（基準與分組，只描述）；重疊格子（每格兩側事件數 `describe.overlap.<P>.table` 放附錄）與兩側 `dist60`、`ret20` 的分布（P3 的 65.1% 寫成「差距有一部分依賴模型在重疊不足處的外推」的限制）。
5. V6：各組事件流、平均淨報酬與超額、超額 > 0 比例、持有天數、最大跌幅、相對 G0 的超額差與 99% 區間；NT$30m 以上子集；中途停止的兩個敏感度。只描述，不是策略獲利。
6. 敏感度：拿掉中途停止事件、拿掉決定前有缺價日的事件，P 族判定是否改變。
7. 描述：各組結果種類、只看已分勝負的先漲比例、停牌與缺價的覆蓋、`Q` 與 SMA60 不同的比例、多頭排列維持天數、60／120 日報酬；存活偏差（最後有效日早於 2026-10-12 的 34 檔、各組中途停止與未結算）。
8. 限制：還原價從簡（不重建公告時點）、產業用現在的分類、成本不含滑價、一價到底當成交不到、歷史期間全被看過（沒有驗證段）。

## 6. 什麼時候停下來回報

- 程式停止（缺 exposure、指紋不符、`EventMismatch`、主樣本不是 78,878、任何報錯）：照實回報，不改程式或資料繞過。
- 判準有歧義、或有具體資料異常（例如某組的中途停止或缺價異常多）：先回報 Jean，再決定是否進報告。
- 不提前 release hold。

## 7. 收尾

- WP2 PR 由 Jean 審、Jean 合併。合併後依 mission「收尾」寫 `report.md`、study card、`research-lineage.md`。
- 研究讀完這個世代、報告合併後才執行：`PYTHONPATH=. uv run python tasks/20261221-ma-bull-terrain/wp1_counts.py release --generation 2026-12-21-20261221T123054Z --study-done`。
