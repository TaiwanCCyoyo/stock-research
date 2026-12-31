# 執行步驟：拿股數、量時間、登記曝光、算一次

- 對象：在專案電腦上執行的 session，不用看過之前的對話。規則：[方向稿](direction-draft.md)和[登記](mission.md)；程式 [`run.py`](run.py)。
- 登記、程式和這份手冊的 PR **合併後才照做**。曝光、結果和報告另開一支新 PR，由 Jean 審、Jean 合併。
- 第 3、5 步讀全市場股價，**避開每晚的下載和更新**。程式每 40 檔會自己看一次，遇到正在寫就停。
- 估計幾分鐘，記憶體約 4 GB。

`<結果>` 是 `<研究資料根目錄>/tasks/20261231-small-loss-big-win/result`。研究資料根目錄是環境變數 `STOCK_RESEARCH_SHARED_ROOT`，專案電腦上是 `D:/StockData/stock-research`。

**不要另寫程式算分組或報酬。** 不改登記、方向稿或程式；跑不起來就停，附完整錯誤訊息，另開修正 PR。

## 1. 拿股數（只做一次）

先確認 [stock-data-downloader#28](https://github.com/TaiwanCCyoyo/stock-data-downloader/pull/28) 已合併，照[部署步驟](../../docs/en/stock-agent-operations.md#deploying-a-data-pipeline-update)把資料專案更新到最新 `main`，在它的資料夾執行：

```bash
uv run scripts/fetch_issued_shares.py --end-year 2025
```

每年問證交所幾次，總共約 30 次，中間各停 3 秒。最後一行如果是 `no issued shares stored for: …`，再跑一次（存過的會跳過）；還是一樣，就照它印出的原因回報 Jean，**由 Jean 同意後才用備案** `--without-shares`。

## 2. 核對（不印股價）

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_small_loss_big_win.py
PYTHONPATH=. uv run python tasks/20261231-small-loss-big-win/run.py check
```

- 測試就是人工反例，**有一個沒過就不往下跑**。
- `share_counts_missing` 要是空的。`stocks_of_the_universe_with_a_count` 是固定的 1,942 檔裡每年查得到股數的檔數，應該逐年慢慢增加；某一年突然少一大截就停，回報。
- 記下 `generation`，後面每一步都用同一個。

## 3. 量時間（不買賣）

```bash
PYTHONPATH=. uv run python tasks/20261231-small-loss-big-win/run.py probe --generation <g>
```

三種 workers 的值要相同（不同會直接報錯）。選 `full_read_minutes` 最短的 workers。

## 4. 曝光（先 commit，才能算）

```bash
PYTHONPATH=. uv run python tasks/20261231-small-loss-big-win/run.py exposure --generation <g> --run-id small-loss-<YYYYMMDD>
```

把印出的 JSON 原樣加到 `docs/en/research-registry.json` 的 `events` 最後，commit。沒有 commit，下一步不會開始。

## 5. 算一次

```bash
PYTHONPATH=. uv run python tasks/20261231-small-loss-big-win/run.py run --generation <g> --run-id small-loss-<YYYYMMDD> --workers <N> --out <結果>
```

- 印出頭條。`<結果>` 裡有 `summary.json`、`run_receipt.json`，和逐筆的 `main`、`thirds`、`daily` 三個 parquet。
- 把 `summary.json` 和 `run_receipt.json` 複製到 `tasks/20261231-small-loss-big-win/results/`（`git add -f`），不要重新排版。逐筆的留在研究資料根目錄，不進 git。
- 只跑一次。之後如果要更正，報告裡寫明是更正。

## 6. 寫報告（`report.md`）

數字全部從 `results/summary.json` 抄，不另算。「元」是每計畫冒 1 元；名字有 `share`、`room` 的是百分比；`cover` 是 0 到 1。

| 段落              | 用哪些欄位                                                                                                                                                                                                                                                   |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 頭條              | `headline.text`，一字不改                                                                                                                                                                                                                                    |
| 分母              | `P1.fates`：訊號幾筆，抱著跳過、等的時候取消、買不到、價格接不起來、賣掉、還抱著、停止交易、0050 沒報價，真的能比（`compared`）；`without_share_count`：查不到股數的                                                                                         |
| P1 有沒有贏       | `P1.ahead`（平均和範圍）、`median`；`per_100_put_in`；停止交易當它歸零的一行 `if_stopped_trading_is_worth_nothing`；圖用 `histogram`，標平均和中位                                                                                                           |
| P2 賺賠長什麼樣   | `P2`：`mean`、`win_share`、`won_mean`、`lost_mean`、`beyond_one_share`（虧超過 1 元）、`worst_tenth_mean`；買到的價格離停損 `room_median`，對照計畫的 `planned_room_median`；`by_year`；`without_the_best`（和 0050 比）、`own_without_the_best`（自己賺賠） |
| P3 買點有沒有功勞 | `P3`：`difference`、兩邊各多少、配得到幾成（`cover`）、夠不夠（`enough`）                                                                                                                                                                                    |
| P4 賣法           | `P4`：同一批，照規則和抱滿 52 週；**只描述，碰巧就會差 0.3 到 0.4 元**                                                                                                                                                                                       |
| P5 冷門股         | `P5`：三組各多少、`hot_minus_cold`；`cold_is_worse` 是 true 才能說冷門股比較差。用備案時這段寫「沒有做」和原因                                                                                                                                               |
| P6 日線           | `P6`，一列，只描述                                                                                                                                                                                                                                           |

`histogram.counts` 第一格是低於最小邊界的，最後一格是最大邊界以上的，中間每格是兩個 `edges` 之間。

一定要寫的限制：

1. 範圍是探索性的估計，不是檢定。股價以前看過很多次；「成立」只能寫「值得等新資料確認，還不能照著買」。
2. 真的只多 0.1 元，這個考法多半分不出來（方向稿 ⑥）。「分不出來」不是有用，也不是沒用。
3. 贏 0050 不等於賺錢，兩個數字都要寫。賺的比賠的大，不代表平均是賺的。
4. 每筆冒一樣多，不是帳戶報酬；同一週訊號多的時候，錢不夠全買。下市股不完整。
5. 冷門股那格只到「一天成交 3 千萬元以上、但周轉率低」的股票。

## 7. 收尾，放同一支 PR

照[收尾條件](../../docs/en/research-program.md#收尾條件)，格式照上一題（[`tasks/20261228-core-entry-conditions/`](../20261228-core-entry-conditions/)）的同名檔案：

- `report.md` 要有 `擁有者原話目的：` 加方向稿的原話、`## 承諾 vs 交付` 表（方向稿 ⑩ 的六列）、Q1 和 Q2 現在怎麼樣。
- `study.json`、`build_web_report.py` 和 `web-report/index.html`、`research-lineage.md`。
- [`tasks/research-overview.json`](../research-overview.json) 補這一題（[格式](../../docs/en/research-overview.md)）。
- [`docs/en/research-program.md`](../../docs/en/research-program.md) 索引那一列、[`docs/en/research-roadmap.md`](../../docs/en/research-roadmap.md) 這一題那一列。

PR 文字用白話，不寫擁有者的名字。

## 8. 壞了怎麼辦

| 狀況                                            | 做法                                                                  |
| ----------------------------------------------- | --------------------------------------------------------------------- |
| `no share counts for …`                         | 股數不齊。回到第 1 步，不要自己加 `--without-shares`                  |
| `two share counts for one year end`             | 停，把那檔代號回報                                                    |
| `ProducerBusyError`                             | 下載或更新還在跑。等它結束，重跑同一步；`<結果>` 還沒建立，不用換     |
| generation 找不到                               | 被每晚更新清掉了。改用新的，重做第 3 到 5 步，換 run-id、另登記曝光   |
| `origin/main has no…`、`HEAD does not contain…` | 登記還沒合併，或分支太舊。從最新 `origin/main` 重開分支               |
| `uncommitted changes`                           | 先把曝光 commit，工作目錄要乾淨                                       |
| `no exposure event`                             | 重做第 4 步；世代、run-id、有沒有 `--without-shares` 都要和登記時一樣 |
| `exists; use a new folder`                      | 已經算過了，用那一份；中斷留下的半套才換新資料夾名稱                  |
