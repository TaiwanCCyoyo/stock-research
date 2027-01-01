# 細節和執行步驟：登記曝光、算一次、寫報告

狀態：**還沒跑。** 規則全部在[方向稿](direction-draft.md)（[#285](https://github.com/TaiwanCCyoyo/stock-research/pull/285)，已定案，檔案不改）。這份補它沒寫到的細節，和在專案電腦上怎麼跑。走[短流程](../../docs/en/direction-drafts.md#two-routes)，登記就是方向稿。
撰寫者：Coda 研究賠少賺多的分身，2027-01-02。寫的時候沒有讀市場資料，程式只用編的股價試過。

**合併前不跑，合併後不再編輯。** 曝光、結果和報告另開一支 PR，由 Jean 審、Jean 合併。

## 規則在哪支程式

| 方向稿 ④               | 程式                                                                                                                                                                                                        |
| ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 步驟 1 到 4，密集區    | [`rules.read`](../../research_core/studies/dense_zone_entry/rules.py)；週 K 和三根 K 用 [`kit.bars`](../../research_core/kit/bars.py)，分價量和連成一塊用 [`kit.volume`](../../research_core/kit/volume.py) |
| 步驟 5，成本、冒 1 元  | [`kit.stops`](../../research_core/kit/stops.py)，和上一題同一支                                                                                                                                             |
| 周轉率、對照、附表     | [`purchases`](../../research_core/studies/dense_zone_entry/purchases.py)；三等分用 [`kit.turnover`](../../research_core/kit/turnover.py)                                                                    |
| 判讀、頭條、報告的數字 | [`summary`](../../research_core/studies/dense_zone_entry/summary.py)；範圍用 [`kit.compare`](../../research_core/kit/compare.py)                                                                            |

共用的幾段是從上一題和 [#277](../20261228-volume-gap-target/direction-draft.md) 原封不動搬過來的，兩題的結果不變。

## 由程式定下來的細節

看過結果之後就不能再改。沒寫到的照[上一題的登記](../20261231-small-loss-big-win/mission.md)：還沒賣的、停止交易的、買不到的、0050 沒報價的怎麼算，都一樣。

| 順序 | 補了什麼                                                                                                                                                                              | 為什麼                       |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------- |
| 1    | 「上一根走完的週 K」：今天是那一週最後一個交易日，就用這一週的。那一週最後一天沒有價格，就不判斷                                                                                      | 收盤後才看，今天已經走完     |
| 2    | 回檔低點是三根 K 裡被站回的那一根，日期在確認時就知道，直接用，不往回找同樣的價格                                                                                                     | Jean 複審的提醒              |
| 3    | 密集區的 120 天裡，有報價但價或量不能用、股價接不起來、或那時還沒上市，就是「不知道」：不買，也不當對照。沒報價的日子算沒有成交                                                       | 方向稿說不判斷               |
| 4    | 對照的三件事：收盤離 20 週均線、比 120 天前漲多少，都取對數；平常一天波動 ÷ 收盤。標準差用那一週所有過步驟 1、2 的反彈。一檔股票只取最接近的那一天；5 檔裡至少 3 檔算得出結果才算配到 | 和方向稿估計用的小程式相同   |
| 5    | 訊號最晚到截止日前 52 週                                                                                                                                                              | 和上一題一樣，讓每筆有時間跑 |
| 6    | 成本：毛的賺賠減掉淨的賺賠，含手續費、稅、滑價                                                                                                                                        | 頭條要寫                     |
| 7    | 附表「先漲」：從訊號日收盤往上、往下同樣一個停損距離，看哪個先到；先被週均線賣掉的列「都沒有」。「跌破以後」：第一次收在停損以下那天的收盤，到 5 個交易日後                           | 兩邊一樣遠，才不會偏一邊     |
| 8    | 附表的對照，配到的每一檔算一列                                                                                                                                                        | 只描述                       |
| 9    | 判斷用沒有四捨五入的數字。分不出來的理由：範圍太寬（下限不到 0）、估計不到 0.15 元、配不到一半                                                                                        | 說法要固定                   |
| 10   | 上市的股數 2010 到 2024 年都要有，少一年就停，沒有備案                                                                                                                                | 上一題已經抓齊               |

**人工反例**都在 [`test_dense_zone_entry.py`](../../scripts/tests/test_dense_zone_entry.py)：方向稿 95 到 100 元那個例子會買，還在區裡、離太遠、沒站回、低點在區外都不買；低點當天爆量不會造出密集區；改掉後面的股價，前面不變；分割不影響；和估計用的小程式訊號逐日相同；一筆手算；對照挑誰；三種答案和頭條逐字。

## 步驟

在專案電腦上執行，不用看過之前的對話。**避開每晚的下載和更新**；程式每 40 檔會自己看一次，遇到正在寫就停。估計和上一題差不多，二十幾分鐘，記憶體約 4 GB。不另寫程式算報酬，不改規則或程式；跑不起來就停，附完整錯誤訊息，另開修正 PR。

`<結果>` 是 `<研究資料根目錄>/tasks/20270101-dense-zone-entry/result`，研究資料根目錄是環境變數 `STOCK_RESEARCH_SHARED_ROOT`。

**1. 核對（不印股價）**

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_dense_zone_entry.py
PYTHONPATH=. uv run python tasks/20270101-dense-zone-entry/run.py check
```

測試有一個沒過就不往下跑。記下 `generation`，後面都用同一個。

**2. 曝光（先 commit，才能算）**

```bash
PYTHONPATH=. uv run python tasks/20270101-dense-zone-entry/run.py exposure --generation <g> --run-id dense-zone-<YYYYMMDD>
```

把印出的 JSON 原樣加到 `docs/en/research-registry.json` 的 `events` 最後，commit。

**3. 算一次**

```bash
PYTHONPATH=. uv run python tasks/20270101-dense-zone-entry/run.py run --generation <g> --run-id dense-zone-<YYYYMMDD> --workers <N> --out <結果>
```

- workers 用上一題量出來最快的那個。
- 把 `summary.json` 和 `run_receipt.json` 複製到 `tasks/20270101-dense-zone-entry/results/`（`git add -f`），不重新排版。逐筆的 `main`、`others`、`bounces` 留在研究資料根目錄。
- 只跑一次。之後如果要更正，報告裡寫明是更正。

## 寫報告（`report.md`）

數字全部從 `results/summary.json` 抄，不另算。「元」是每計畫冒 1 元；名字有 `share`、`room` 和附表的比例是百分比；`cover` 是 0 到 1。順序照方向稿：先和 0050 比，再說位置。

| 段落            | 用哪些欄位                                                                                                                                                                                                                                                        |
| --------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 頭條            | `headline.text`，一字不改；`headline.beside_0050` 一定要在內文再說一次                                                                                                                                                                                            |
| 分母            | `bounces`：過步驟 1、2 的反彈幾次，低點在密集區、不在、不知道各幾次，幾個訊號；`P2.fates`：訊號最後怎麼了                                                                                                                                                         |
| P2 贏不贏 0050  | `P2.ahead`、`median`、`by_year`、`without_the_best`、`histogram`；每投入 100 元 `per_100_put_in`；停止交易當它歸零 `if_stopped_trading_is_worth_nothing`；自己賺賠全部在 `P2.own`（`mean`、`cost`、`win_share`、`won_mean`、`lost_mean`、停損多遠 `room_median`） |
| P1 位置有沒有用 | `P1.difference`、`median`，兩邊各多少（`zone`、`look_alikes`），`cover`，`by_year`、`without_the_best`、`histogram`                                                                                                                                               |
| P3 附表         | `P3.zone` 和 `P3.no_zone` 並列：變慢 `slow_median`、先漲 `up_first`、先跌破 `stop_first`、都沒有 `neither`、跌破以後 `after_break_*`；下面兩邊的中位數放一起，看配得像不像：`above_average_median`、`past_gain_median`（對數）、`usual_day_median`                |

一定要寫的限制：

1. 範圍是探索性的估計，不是檢定。股價以前看過很多次；「成立」只能寫「值得等新資料確認，還不能照著買」。
2. 位置有用不等於贏 0050，贏 0050 不等於賺錢，三件事分開寫。
3. 如果彈簧只彈幾天，這個賣法會把它還回去（方向稿 ⑦）。P3 差很多也不能改 P1 的判定。
4. 每筆冒一樣多，不是帳戶報酬；下市股不完整；分價量是用日 K 估的。

## 收尾，放同一支 PR

照[收尾條件](../../docs/en/research-program.md#收尾條件)，格式照上一題的同名檔案：`report.md`（`擁有者原話目的：` 加方向稿的原話、`## 承諾 vs 交付` 照方向稿 ⑩ 三列、Q1 和 Q2 現在怎麼樣）、`study.json`、`build_web_report.py` 和 `web-report/index.html`、`research-lineage.md`、[`tasks/research-overview.json`](../research-overview.json)、[`docs/en/research-program.md`](../../docs/en/research-program.md) 索引那一列、[`docs/en/research-roadmap.md`](../../docs/en/research-roadmap.md) 這一題。PR 文字用白話，不寫擁有者的名字。

## 壞了怎麼辦

| 狀況                                            | 做法                                                              |
| ----------------------------------------------- | ----------------------------------------------------------------- |
| `no share counts for …`                         | 停，把缺的年份回報                                                |
| `ProducerBusyError`                             | 下載或更新還在跑。等它結束，重跑同一步；`<結果>` 還沒建立，不用換 |
| generation 找不到                               | 被每晚更新清掉了。改用新的，重做第 2、3 步，換 run-id、另登記曝光 |
| `origin/main has no…`、`HEAD does not contain…` | 這支 PR 還沒合併，或分支太舊。從最新 `origin/main` 重開分支       |
| `uncommitted changes`                           | 先把曝光 commit，工作目錄要乾淨                                   |
| `no exposure event`                             | 重做第 2 步；世代、run-id 要和登記時一樣                          |
| `exists; use a new folder`                      | 已經算過了，用那一份；中斷留下的半套才換新資料夾名稱              |
