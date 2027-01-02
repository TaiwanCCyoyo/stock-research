# 細節和執行步驟：核對月報、登記曝光、算一次、寫報告

狀態：**還沒跑。** 規則全部在[方向稿](direction-draft.md)（[#259](https://github.com/TaiwanCCyoyo/stock-research/pull/259)，已定案，檔案不改）。這份補它沒寫到的細節，和在專案電腦上怎麼跑。走[短流程](../../docs/en/direction-drafts.md#two-routes)，登記就是方向稿。
撰寫者：Coda 研究法人買超的分身，2027-01-02。寫的時候沒有讀市場資料，程式只用編的法人報告和編的買賣試過。

**合併前不跑，合併後不再編輯。** 曝光、結果和報告另開一支 PR，由 Jean 審、Jean 合併。

## 資料在不在

| 要用的                                         | 在哪裡                                                       | 狀態                                                                                 |
| ---------------------------------------------- | ------------------------------------------------------------ | ------------------------------------------------------------------------------------ |
| 存好的 78,878 筆買賣                           | 研究資料根目錄的 `outcomes.parquet`，雜湊 `883c625e…`        | 有，程式會核對                                                                       |
| 每天的法人報告、抓取紀錄                       | producer 的 `institutional.sqlite`                           | 有（依匯入紀錄）；`check` 會列出缺哪幾天                                             |
| 官方行情的市場、日期、代號、成交股數           | producer 的 `official_daily.sqlite`                          | 有                                                                                   |
| 分割、減資的日期                               | producer 的 `corporate_actions.sqlite`                       | 有，清單可能不完整（方向稿 ⑦）                                                       |
| **五份月報**（核對「沒有列是不是等於沒買賣」） | **producer 沒有。** 第 2 步從交易所和櫃買中心各存 3 份、2 份 | 只用這一次，五個檔，存在這題的資料夾，不另外做下載程式。月報的欄位我沒有實際打開看過 |

## 規則在哪支程式

| 方向稿                                      | 程式                                                                                                                                             |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| ④ 法人持續買、⑥ 缺列的條件 1 到 3、四種狀態 | [`flows.judge`](../../research_core/studies/institutional_buying/flows.py)                                                                       |
| ⑥ 條件 4，月報對日報                        | [`months.compare`](../../research_core/studies/institutional_buying/months.py)                                                                   |
| ① 三種讀法、④ 範圍和同月比、③ P1 到 P4      | [`summary`](../../research_core/studies/institutional_buying/summary.py)；判斷用共用的 [`kit.compare`](../../research_core/kit/compare.py)，不改 |
| ④ 每筆的差                                  | 共用的 [`kit.alignments`](../../research_core/kit/alignments.py)：從均線糾結那題原封不動搬過來的，那題的結果不變                                 |

## 由程式定下來的細節

看過結果之後就不能再改。

| 順序 | 補了什麼                                                                                                                                                                                                | 為什麼                                                                             |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| 1    | 月報比六個數：外資、投信、自營商，各自的買進和賣出。外資有分開列「外資自營商」的版本，兩邊都不含它；自營商分「自行買賣」和「避險」的，兩個加起來比                                                      | 官方的三大法人合計就是這樣算的；拆開比，三家互相抵掉也看得出來                     |
| 2    | 核對的月份：那一版的報告整個日曆月每天都完整的，取第二個。股票只看母體 1,942 檔裡、整個月都在那個市場有行情、至少缺一天的。日報和月報都沒有的股票不算進 99%，另外報幾檔                                 | 方向稿寫「第二個完整的月份」。兩邊都沒有，證明不了什麼，算進去只會讓 99% 比較好過  |
| 3    | 六個數有一個不一樣，就是沒對上，不因為事後找到理由改判。月報上空白、負的或看不懂的數字不當成 0，那一檔就是沒對上；只有寫明 0 才是 0。不一樣的逐檔列出。天天都有列的股票也一起比，只列出來，不影響過不過 | 方向稿寫「不回頭改這條線」。天天都有的也對不上，就知道是兩種報告算法不同，不是漏列 |
| 4    | 某一天的報告不完整，不管那檔有沒有列，那天都算不知道                                                                                                                                                    | 筆數對不上時，分不出是哪一列有問題                                                 |
| 5    | 60 天裡有一天屬於沒過的版本，就退出主要期間，另外報筆數，不算判不出來。沒有報告的那天，算在它前一個版本裡                                                                                               | 方向稿說沒過的版本整段退出；不能因為退出，讓「判不出來不超過一成」那關不過         |
| 6    | 60 天的市場以訊號那天的官方行情為準，一天不同就是判不出來。同一天兩個市場都有行情的，也是判不出來                                                                                                       | 對應條件 2                                                                         |
| 7    | 分割、減資用 producer 分類好的事件；生效日在 60 天的第一天，前後沒有混到，不算。現金增資和配股不算                                                                                                      | 方向稿說配股不處理；現增的新股幾週後才上市                                         |
| 8    | 「至少六成」是至少 36 天；「至少 5%」含剛好 5%                                                                                                                                                          | 和 S2 的 `INST` 一樣。每天都有列時，和 S2 的程式逐日相同                           |
| 9    | 「判不出來不超過一成」：分母是主要期間的全部多頭排列，不管後來買不買得到                                                                                                                                | 這樣在看報酬以前就定了                                                             |
| 10   | 同月比：同一個月、同一格成交額（前 20 日平均 3 千萬元以上或以下）才互相比，用持續買那組的筆數加權。能比的太少，就是分不出來，**也不能說「不成立」**                                                     | 方向稿 ④ 的最低支持；均線糾結那題的規則是只擋「成立」，兩題不同                    |
| 11   | P4 只在主要答案判得出來的那一批裡算。外資用含外資自營商的那一欄                                                                                                                                         | 和 P1 同一批；欄位和 S2 一樣                                                       |
| 12   | 頭條的「中位數」和「賠錢的占」是補扣滑價後的淨報酬。「成立」但平均或多數是賠的、「不成立」但範圍整段在 0 以上，各多一句提醒。最後加一句這次算到哪個市場、哪幾年                                         | 前三句照均線糾結那題；方向稿要求寫清楚剩哪個市場、哪幾年                           |
| 13   | 五版都沒過，程式就停，不讀報酬                                                                                                                                                                          | 方向稿 ⑥                                                                           |

**人工反例**都在 [`test_institutional_buying.py`](../../scripts/tests/test_institutional_buying.py)：剛好 36 天、剛好 5%；訊號當天和以後的資料改掉，答案不變；九種壞掉的一天各自變成判不出來，不會變成沒有買；另一支分開寫的慢程式，逐筆狀態相同；五版欄位都讀得懂；買賣各多算、淨額剛好抵掉的，過不了；三種答案和頭條逐字。

## 步驟

在專案電腦上執行，不用看過之前的對話。**避開平日 18:00 到 18:45 和每晚的下載**，遇到正在寫，程式會自己停。不讀股價，不用 hold，不用 workers。第 1、3、5 步會各讀一次 producer 的大資料庫，估計每次幾分鐘，記憶體約 2 GB；這是用小份假資料推的，沒有在真資料上量過。

`<存檔>` 是 `<研究資料根目錄>/tasks/20261221-ma-bull-terrain/wp2/full/outcomes.parquet`（只讀）。`<月報>` 是 `<研究資料根目錄>/tasks/20261228-institutional-flow-condition/months`，`<結果>` 是同一層的 `result`。研究資料根目錄是環境變數 `STOCK_RESEARCH_SHARED_ROOT`。

**不要自己打開 `<存檔>` 看數字，也不要另寫程式算分組。** 不改規則或程式；跑不起來就停，附完整錯誤訊息，另開修正 PR。

**1. 核對有沒有缺（不印報酬）**

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_institutional_buying.py
PYTHONPATH=. uv run python tasks/20261228-institutional-flow-condition/run.py check --outcomes <存檔>
```

測試有一個沒過就不往下跑。留下印出的整段，報告會用到：每一版報告從哪天到哪天、缺哪幾天、三大法人合計是哪幾欄相加。

**2. 存五份月報**

`check` 最後的 `save_these_monthly_reports` 列出網址和檔名。一份一份存到 `<月報>`，中間隔 5 秒以上，原樣存，不改內容：

```bash
curl --fail --silent --show-error --output "<月報>/<save_as>" "<url>"
```

- 櫃買中心的月報，[producer 的文件](https://github.com/TaiwanCCyoyo/stock-data-downloader/blob/main/docs/institutional-sources.md)記著試過，欄位和日報一樣。
- 證交所的網址是照日報的規則推的，**沒有試過**。拿不到時，打開官方的[月報頁面](https://www.twse.com.tw/zh/trading/foreign/twt47u.html)，選同一個月、「全部(不含權證、牛熊證、可展延牛熊證)」，把頁面自己抓的那份 JSON 存下來。
- 被擋或逾時，過幾分鐘再試，不要連續重抓。官方真的沒有那一份，才在第 3、5 步加 `--unavailable <版本>`，那一版就不補 0。

**3. 月報對日報（不印報酬）**

```bash
PYTHONPATH=. uv run python tasks/20261228-institutional-flow-condition/run.py verify --months <月報>
```

- 每一版印出過不過、幾檔裡幾檔一樣、不一樣的是哪幾檔、三個並排的例子。
- **停下來回報的情況：** 五版都沒過；`cannot tell which columns hold`（欄位看不懂）；天天都有列的股票也大多對不上（`listed_every_day` 的 `same` 遠低於 `stocks`），這多半是存錯月份或兩種報告算法不同。回報印出的內容，不自己改程式。
- 有幾版過、幾版沒過，照樣往下，不為了讓它過而換月份。

**4. 曝光（先 commit，才能算）**

```bash
PYTHONPATH=. uv run python tasks/20261228-institutional-flow-condition/run.py exposure --run-id institutional-buying-<YYYYMMDD>
```

把印出的 JSON 原樣加到 `docs/en/research-registry.json` 的 `events` 最後，commit。

**5. 算一次**

```bash
PYTHONPATH=. uv run python tasks/20261228-institutional-flow-condition/run.py run --outcomes <存檔> --months <月報> --run-id institutional-buying-<YYYYMMDD> --out <結果>
```

- 第 3 步用了 `--unavailable`，這裡要一樣。
- 程式先把每一筆的狀態存檔，才讀報酬。
- 把 `summary.json` 和 `run_receipt.json` 複製到 `tasks/20261228-institutional-flow-condition/results/`（`git add -f`），不重新排版。逐筆的 `states.parquet` 和月報留在研究資料根目錄。
- 只跑一次。之後如果要更正，報告裡寫明是更正。

## 寫報告（`report.md`）

數字全部從 `results/summary.json` 抄，不另算。單位是百分比或百分點；名字有 `share` 而且在 `counts`、`reports` 裡的，和 `cover`，是 0 到 1。

| 段落              | 用哪些欄位                                                                                                                                                                                                  |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 頭條              | `headline.text`，一字不改                                                                                                                                                                                   |
| 算到哪裡          | `reports`：每一版過不過、為什麼；`counts.years` 哪個市場哪幾年；`counts.states`、`by_year` 五種狀態各幾筆；`why_unknown`；`days_taken_as_zero` 補 0 的日子占多少；`fates` 買不到、沒結算、0050 沒報價各幾筆 |
| P1 有沒有贏 0050  | `P1.beside_fund`；`P1.buying` 的淨報酬平均、中位數、賠錢占比、差的中位數、平均抱幾日；圖用 `P1.distribution`；0050 也扣成本的 `beside_fund_with_its_costs` 並列一行，寫明不改主要數字                       |
| P2 有沒有比較會挑 | `P2.gap`、`cover`、`enough`、兩邊各幾筆；`by_size` 兩格成交額各自多少；旁邊列 `P1.not_buying`                                                                                                               |
| P3 靠不靠少數     | `P3.by_year`、`without_the_best`                                                                                                                                                                            |
| P4 外資和投信分開 | `P4.foreign`、`P4.trust` 各一列，只描述                                                                                                                                                                     |

`distribution` 的每一格是「兩個 `edges` 之間」的筆數，第一格是低於最小邊界的，最後一格是高於最大邊界的。

一定要寫的限制：

1. 範圍是探索性的估計，不是檢定。這段歷史看過；「成立」只能寫「值得等新資料確認，還不能照著買」。
2. 「不成立」只說這個定義加這個短抱的賣法，不能說法人買賣超都沒用：沒測單看投信當主要條件、只抱幾天、抱一到三個月。
3. 沒有列當成 0，是每版抽一個月對出來的，不是每一天的保證。
4. 三大法人合計包含避險、被動資金和 ETF 換股；早年和近年可能不是同一回事，所以一定看逐年。
5. 法人資料是 2026 年一次補抓的，當時公布的版本有沒有改過看不出來；分割減資的清單可能不完整。
6. 每筆一樣重，不是帳戶報酬；下市股不完整、停牌認不出來。

引用方向稿裡的文獻數字以前，先核對用到的那一兩篇原文（方向稿 ⑨）。

## 收尾，放同一支 PR

照[收尾條件](../../docs/en/research-program.md#收尾條件)，格式照[上一題](../20270101-dense-zone-entry/)的同名檔案：`report.md`（`擁有者原話目的：` 加方向稿的原話、`## 承諾 vs 交付` 照方向稿 ⑩ 五列、Q1 和 Q2 現在怎麼樣）、`study.json`、`build_web_report.py` 和 `web-report/index.html`、`research-lineage.md`、[`tasks/research-overview.json`](../research-overview.json)、[`docs/en/research-program.md`](../../docs/en/research-program.md) 最上面的現況和索引那一列、[`docs/en/research-roadmap.md`](../../docs/en/research-roadmap.md) 這一題。PR 文字用白話，不寫擁有者的名字。

## 壞了怎麼辦

| 狀況                                                   | 做法                                                                                     |
| ------------------------------------------------------ | ---------------------------------------------------------------------------------------- |
| `is not the published`                                 | 停，把兩個雜湊回報。不要重跑 #216 去補一份                                               |
| `has no ['institutional.sqlite'…]`                     | producer 路徑不對，或檔案不在。停，回報                                                  |
| `versions of the report this study was not registered` | 報告又改版了。停，回報                                                                   |
| `is missing: save that monthly report first`           | 第 2 步少一份                                                                            |
| `has no rows (stat: …)`                                | 存到的是錯誤訊息。過幾分鐘重存那一份                                                     |
| `ProducerBusyError`、`ProducerChangedError`            | 下載或更新還在跑。等它結束，重跑同一步；`<結果>` 還沒建立，不用換                        |
| `origin/main has no…`、`HEAD does not contain…`        | 這支 PR 還沒合併，或分支太舊。從最新 `origin/main` 重開分支                              |
| `uncommitted changes`                                  | 先把曝光 commit，工作目錄要乾淨                                                          |
| `no exposure event`                                    | 重做第 4 步；run-id 要和登記時一樣                                                       |
| `no version of the daily report passed`                | 五版都沒過，照規則停，不讀報酬。把印出的內容寫成報告，答案是「法人資料查不清楚，沒有算」 |
| `exists; use a new folder`                             | 已經算過了，用那一份；中斷留下的半套才換新資料夾名稱                                     |
