# 執行步驟：核對檔案、登記曝光、算一次

- 對象：在專案電腦上執行的 session，不用看過之前的對話。規則：[方向稿](direction-draft.md)和[登記](mission.md)；程式 [`run.py`](run.py)。
- 登記、程式和這份手冊的 PR **合併後才照做**。曝光、結果和報告另開一支新 PR，由 Jean 審、Jean 合併。
- 全部只讀一個存好的檔，每步不到一分鐘。不讀股價，所以不用避開每晚的下載，也不用 hold。

`<存檔>` 是 `<研究資料根目錄>/tasks/20261221-ma-bull-terrain/wp2/full/outcomes.parquet`（只讀），`<結果>` 是 `<研究資料根目錄>/tasks/20261228-ma-squeeze-breakout/result`。研究資料根目錄是環境變數 `STOCK_RESEARCH_SHARED_ROOT`，專案電腦上是 `D:/StockData/stock-research`。

**不要自己打開 `<存檔>` 看數字，也不要另寫程式算分組。** 不改登記、方向稿或程式；跑不起來就停，附完整錯誤訊息，另開修正 PR。

## 1. 核對（不印報酬）

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_ma_squeeze_breakout.py
PYTHONPATH=. uv run python tasks/20261228-ma-squeeze-breakout/run.py check --outcomes <存檔>
```

- 測試就是人工反例，**有一個沒過就不往下跑**。
- `check` 要印出 `"outcomes_sha256": "as published"`，筆數是 `squeezed` 17490、`others` 61388、`unknown` 0。
- **雜湊對不上（`is not the published`）就停**，把印出的兩個雜湊寫給 Jean，等回覆。不要重跑 #216 去補一份。

## 2. 曝光（先 commit，才能讀結果）

```bash
PYTHONPATH=. uv run python tasks/20261228-ma-squeeze-breakout/run.py exposure
```

把印出的 JSON 原樣加到 `docs/en/research-registry.json` 的 `events` 最後，commit。沒有 commit，下一步不會開始。

## 3. 算一次

```bash
PYTHONPATH=. uv run python tasks/20261228-ma-squeeze-breakout/run.py run --outcomes <存檔> --out <結果>
```

- 印出頭條；`<結果>` 裡有 `summary.json` 和 `run_receipt.json`。
- 把兩個檔複製到 `tasks/20261228-ma-squeeze-breakout/results/`（`git add -f`），不要重新排版。
- 只跑一次。之後如果要更正，報告裡寫明是更正。

## 4. 寫報告（`report.md`）

數字全部從 `results/summary.json` 抄，不另算。單位是百分比或百分點。

| 段落          | 用哪些欄位                                                                                                                                               |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 頭條          | `headline.text`，一字不改                                                                                                                                |
| 分母          | `fates`：糾結、其他、判不出來各幾筆，買不到、進場前已決定、沒結算、0050 沒報價、真的能比（`compared`）                                                   |
| P1 有沒有贏   | `beside_fund`（平均和範圍）；`groups.squeezed` 的淨報酬平均、中位數、賠錢占比、差的中位數、贏 0050 的占比、平均抱幾日；圖用 `distribution`，標平均和中位 |
| 0050 也扣成本 | `beside_fund_with_its_costs`，並列一行，寫明不改主要數字                                                                                                 |
| P2 會不會挑   | `same_month`：差多少、蓋到糾結組幾成（`cover`）、兩邊各幾筆幾檔幾年、夠不夠（`enough`）；旁邊列 `groups.others`                                          |
| P3 靠不靠少數 | `by_year` 逐年筆數和平均；`without_the_best`：最好的是哪一年、拿掉它、拿掉最賺的 10 筆；`liquid`：成交額 3 千萬元以上的平均和範圍                        |

`distribution` 的每一格是「兩個 `edges` 之間」的筆數，第一格是低於最小邊界的，最後一格是高於最大邊界的。

一定要寫的限制：

1. 範圍是探索性的估計，不是檢定。在比較不利的假資料裡，99% 的範圍約 97% 包到真值，不是 99%（方向稿 ④）。
2. 這段歷史看過，W1 也是從同一段看到的。「成立」只能寫「值得等新資料確認，還不能照著買」。
3. 「不成立」只說這個條件加這個短抱的賣法；漲 4 個 ATR 就賣會切掉大漲，不能說糾結後不會大漲，也不能說均線糾結沒用。
4. W1 只要求「有一天」夠近，比網路說的「擠了好一陣子」寬鬆；沒測長紅帶量。
5. 每筆一樣重，不是帳戶報酬；下市股不完整、停牌認不出來。

## 5. 收尾，放同一支 PR

照[收尾條件](../../docs/en/research-program.md#收尾條件)，格式照上一題（[`tasks/20261228-core-entry-conditions/`](../20261228-core-entry-conditions/)）的同名檔案：

- `report.md` 要有 `擁有者原話目的：` 加方向稿的原話、`## 承諾 vs 交付` 表（方向稿 ⑩ 的三列）、Q1 到 Q3 現在怎麼樣。
- `study.json`、`build_web_report.py` 和 `web-report/index.html`、`research-lineage.md`。
- [`tasks/research-overview.json`](../research-overview.json) 補這一題，並改「均線」那個方法的摘要（[格式](../../docs/en/research-overview.md)）。
- [`docs/en/research-program.md`](../../docs/en/research-program.md) 最上面的現況和索引那一列、[`docs/en/research-roadmap.md`](../../docs/en/research-roadmap.md) 的「均線糾結後突破」那一列。
- 這題沒有 scratch run、沒有 hold，不用清。

PR 文字用白話，不寫擁有者的名字。

## 6. 壞了怎麼辦

| 狀況                                                            | 做法                                                    |
| --------------------------------------------------------------- | ------------------------------------------------------- |
| `is not the published`                                          | 停，回報，見第 1 步                                     |
| `the saved table has…`、`differ from the published`、`a saved…` | 停。雜湊相同卻讀出不同數字，是程式錯，另開修正 PR       |
| `origin/main has no…`、`HEAD does not contain…`                 | 登記還沒合併，或分支太舊。從最新 `origin/main` 重開分支 |
| `uncommitted changes`                                           | 先把曝光 commit，工作目錄要乾淨                         |
| `no exposure event`                                             | 重做第 2 步，內容不要改                                 |
| `exists; use a new folder`                                      | 已經算過了，用那一份；中斷留下的半套才換新資料夾名稱    |
