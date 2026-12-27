# 執行步驟（比較）：先曝光，再貼標籤，只看未知率，過關才比較

- 對象：在專案電腦上執行的 session（共用資料和計數的輸出都在那台電腦上）。
- 依據：[mission](mission.md) M0、M3–M10；[計數](counts.md)；程式 [`compare.py`](compare.py)、`research_core/lp_support_labels_v1.py`（貼標籤）、`lp_support_model_v1.py`（判定，計數前就審過、沒有改）、`lp_support_report_v1.py`（次要項目、敏感度、頭條文字）。
- 寫這份和程式的時候，只看過計數，沒有讀任何真實價格或結果。測試全部用假資料。

**順序不能換：** 曝光 commit → 試跑 → 貼標籤 → 只看未知率 → 比較。程式每一步都會檢查前一步，跳過就停。

## 0. 開始前

- **這份和程式的 PR 要先由 Jean 審過、合併，要比的那次計數也是。** 這次的計數（#236）已合併。程式會自己核對：`origin/main` 上要有同一個 run 的計數摘要，而且和 `<計數>` 資料夾裡的事件表、排定表算出來的一樣；沒有或不同，每一步都不開始。
- 從最新 `origin/main` 開 task branch，工作目錄乾淨。曝光、未知率、結果和 `compare.md` 放同一個 PR。
- 避開平日 18:00–18:45（Asia/Taipei）和任何執行中的 `StockProject-*`。`label` 每 40 檔會再查一次，被擋下就等，之後用同一行指令接著跑。只終止自己啟動的 PID。
- 不 hold 資料世代。貼完標籤之後就不再讀價格，世代清掉也沒關係；貼完之前清掉，照[第 7 節](#7-哪裡壞了怎麼辦)重數。

**不能做的事**

- 不改登記、門檻、輪數、種子或程式。跑不起來就停，附完整錯誤訊息，另開修正 PR。
- 不打開 `labels.parquet` 或 scratch 裡的逐檔結果來看，試跑的 20 檔也一樣。
- 不只跑其中一把尺，也不先看一把再決定另一把。`compare` 一次算完登記列的全部項目。
- 清單以外的比較一律不做；事後想到的寫進待解問題。

下面的 `<計數>` 是計數那一步的資料夾，這次是 `<研究資料根目錄>/tasks/20261226-lp-support-resistance/counts-lp-20261227-2`。run 名稱、世代、截止日都從它讀，不用自己打。

## 1. 核對（不讀價格）

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_lp_support_v1.py scripts/tests/test_lp_support_model_v1.py scripts/tests/test_lp_support_compare_v1.py
PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py check --counts <計數>
```

`check` 確認登記和每支程式都已合併、這個分支沒改過，計數做完而且完整、就是合併過的那一次，計數用的世代還在。印出的筆數應該和 [counts.md](counts.md) 相同：`events` 26,626、`planned` 49,352（兩把尺各 24,676）、`closed` 是空的。此時 `in_registry` 是 `false`。

## 2. 曝光（第一個 commit，先於任何結果）

```bash
PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py exposure --counts <計數>
```

把印出的 JSON 原樣加到 `docs/en/research-registry.json` 的 `events` 最後，commit。再跑一次 `check`，`in_registry` 要變成 `true`。沒有 commit，後面每一步都會停。曝光之後不論有沒有跑完，都不能再說沒看過。

## 3. 試跑：只看時間

```bash
PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py probe --counts <計數>
```

- 先用**亂編的結果**，在真的事件上把整套比較跑一次。程式碰到真的表會壞，就壞在這裡。同樣大小的假資料約 3 分鐘。
- 再替 20 檔貼標籤，用 1、2、4 個 worker，結果必須逐值相同。
- 只印時間和「相同」，不印任何結果。
- **停下來回報**：`count again`（價格和計數時不同，或世代不在）、worker 之間結果不同、任何一檔報錯、估計時間會撞到 18:00–18:45。

## 4. 貼標籤，只看未知率

```bash
PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py label --counts <計數> --out <研究資料根目錄>/tasks/20261226-lp-support-resistance/labels-lp-20261227-2 --workers <試跑最快的數>
```

- 每一筆排定的事件都貼一次，貼不出來的寫原因，不拿掉。中斷了就用**同一行指令**再跑，做完的股票不重算；中間不要 commit 別的東西，commit 變了就要換新資料夾。
- 印出來的只有六組的筆數、未知數、比例和原因，沒有先漲、先跌、未決的筆數。同樣的內容寫進 `unknown.json`。

把 `unknown.json` **原樣**複製成 `tasks/20261226-lp-support-resistance/compare/unknown.json`（`git add -f`），commit，再往下走。沒有 commit，第 5 步不會開始。

| `stop`     | 接下來                                                                          |
| ---------- | ------------------------------------------------------------------------------- |
| `[]`       | 做第 5 步                                                                       |
| 有任何一組 | **停，不做第 5 步。** 查原因，照[第 6 節](#6-寫進-pr-的內容comparemd)的停止版寫 |

超過的那組不拿掉、不改上限、不只算其他組。

## 5. 比較

```bash
PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/compare.py compare --counts <計數> --labels <第 4 步的資料夾> --out <研究資料根目錄>/tasks/20261226-lp-support-resistance/compare-lp-20261227-2
```

- 先核對標籤是同一個 run、同一個世代、曝光之後才貼的，而且蓋滿每一筆排定的事件；再拿這批標籤重算未知率，和已 commit 的 `unknown.json` 逐項比對。都對了才學名單、判定，最後算次要項目和敏感度。單一行程，約 5 分鐘。
- 學完名單後，甲、乙挑出的兩組還要再看一次未知率。超過就停：`summary.json` 只有比例和原因，沒有名單、模型或任何差距。
- 中斷就換一個新資料夾重跑，數字不會變。

| 產出               | 放進 PR？                                                  |
| ------------------ | ---------------------------------------------------------- |
| `summary.json`     | 是，複製到 `tasks/20261226-lp-support-resistance/compare/` |
| `run_receipt.json` | 是，同上（都要 `git add -f`）。整個研究只有這裡記一次雜湊  |
| `labels.parquet`   | 否，留在研究資料根目錄                                     |

`summary.json` 複製後不要重新排版，內容要和收據的雜湊相同。

## 6. 寫進 PR 的內容（`compare.md`）

全部從 `summary.json` 抄，不另算，也不挑好看的寫。百分點寫到小數第一位；離門檻不到 0.1 個百分點的多寫一位，並寫明差多少。

1. **執行身份**：run、世代、三個 commit（計數、標籤、比較）、曝光的 id、時間。
2. **頭條**：`headline.text` 一字不改，整段照抄；接著抄 `limits` 三條。
3. **兩把尺並列**（`main`）：Δ、97.5% 範圍、p、前後段、判定與原因、原始差值、實際挑了多少。
4. **先漲／沒先漲**（`up_or_not_up`）：沒做就寫「沒有一把尺有幫助，所以沒算」。
5. **四種結果**（`four_outcomes`）：挑出來的和同月全部並列。未決不算失效。
6. **每題的方向**（`cells`）：每把尺三題，逐年係數往哪邊。係數大於 0 是比較常先漲。`training_events` 很少的格寫明。
7. **次要**：原始差值的範圍、每年每月挑了多少（含空月）、基準十等分與 Brier、基準自己挑、合起來。`both_rulers.done` 是 `false` 就抄原因，不能寫成「兩把沒有互補」。
8. **P5**：四組和算不出來的那一行。`gap` 是空的只寫筆數；有估計但範圍是空的，寫「可用的重抽不到 95%，不給範圍」。不寫「只在某一組有效」。
9. **敏感度**：R1–R7 每一項都列。`differs_from_main` 有的，逐項寫明和主結果差在哪；主判定不變。
10. **限制**：mission 開頭、草稿 ⑦ 的已知坑。

**停止版**（第 4 步或第 5 步停下）：只寫未知的筆數、比例、原因、集中在哪幾年，和停在哪一組。不寫已知的那些怎麼收場。

數字看起來不合理，先查程式和資料，寫在 PR 裡問 Jean，不自己排除事件重算。看過差距之後才想改，是新的登記。

## 7. 哪裡壞了怎麼辦

| 狀況                                                 | 做法                                                                                                                                                                                                                                                                                                                    |
| ---------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `the counts' generation … is not there`              | 照[計數手冊](runbook.md)在當時的世代重數，取新的 `--run-id` 和資料夾，計數另開 PR 給 Jean。摘要放 `counts/<新的 run 名稱>/summary.json`，舊的 `counts/summary.json` 不動。合併後從這份第 1 步重來，新的 run 要自己的一筆曝光。舊的計數和已登記的曝光留著，**兩份計數、標籤不混用**；第 1、4、5 步的筆數和資料夾名跟著換 |
| `have them reviewed and merged first`                | 這個 run 的計數還沒合併，等 Jean 合併，`git fetch` 後再跑。摘要只在自己的分支上不算                                                                                                                                                                                                                                     |
| `these counts are not the merged ones`               | 資料夾和合併過的摘要不同。先確認 `<計數>` 有沒有指錯；沒指錯就停下回報，列出它說哪幾項不同                                                                                                                                                                                                                              |
| `HEAD does not hold this labelling's unknown report` | 照第 4 步把這次的 `unknown.json` commit                                                                                                                                                                                                                                                                                 |
| `are not what these labels give`                     | commit 的未知率和標籤對不上。不要手改；換新資料夾重做第 4 步                                                                                                                                                                                                                                                            |
| `these prices give …; count again`                   | 讀到的不是計數時的價格。停下回報，不要繞過                                                                                                                                                                                                                                                                              |
| `cannot resume … commit differ`                      | 貼標籤到一半 commit 過；換新的 `--out` 重跑第 4 步                                                                                                                                                                                                                                                                      |
| `is not a finished step labels`                      | 第 4 步沒做完，用同一行指令接著跑                                                                                                                                                                                                                                                                                       |
| `before the exposure was committed`                  | 標籤是曝光之前貼的，不能用；換新資料夾重貼                                                                                                                                                                                                                                                                              |
| `HEAD does not contain the merged…`                  | 把最新 `origin/main` 併進分支。計數或貼標籤的程式改過，就重做那一步                                                                                                                                                                                                                                                     |

## 8. 收尾

- PR 由 Jean 審、Jean 合併。合併後把 scratch run 標成 delivered。
- `report.md`、study card、web report 和承接脈絡是下一個 PR。

## 附：登記沒寫到、由程式定的寫法

都不影響主判定。請 Jean 在這個 PR 一起確認；看到結果之後就不再改。

| 項目           | 怎麼做                                                                                                           | 為什麼                                                                       |
| -------------- | ---------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| R3、R4、R7     | 用主比較的同一份名單和基準，只換結果或拿掉月份                                                                   | M10 只有 R1、R2 寫「一起重估」；R5 改了正則化，非重估不可                    |
| R3             | 缺價日跳過後 120 日內仍沒碰到線，算未決                                                                          | 和主結果的未決同義                                                           |
| R6             | 只把區塊換成半年（25 塊），放寬仍是 1.19 倍                                                                      | 只動一件事；1.19 對 25 塊偏寬                                                |
| R2             | 範圍不放寬                                                                                                       | 它不抽年份，1.19 補的是年份太少                                              |
| R7             | 「不到 10 筆」看那個月全部分出勝負的事件，不是只看挑出來的                                                       | 照字面                                                                       |
| P5             | 抽的是整個共同樣本的股票和年份，再只在組內比                                                                     | 和主比較同一批抽樣；某組只有兩三年時，很多輪抽不到，範圍就留空，不會假裝很窄 |
| 不檢定的項目   | 只給估計、範圍、前後段。和主結果不同的地方，用五個事實列出：大於 0、到 3、範圍高過 0、範圍蓋得到 3、兩段都到 1.5 | 不給 p、不給判定，讀的人仍看得到差在哪                                       |
| 每題的方向     | 係數用同一套函式重解一次，要和名單的分數逐筆相同，不同就報錯                                                     | 改原本的程式就要重數                                                         |
| 合起來         | 同一批抽樣下，和單獨一把的差                                                                                     | 兩邊一起動，差的範圍才不會太寬                                               |
| 頭條的兩個數字 | 「只有方向」那句同時寫原始差值和扣掉基準後的差值                                                                 | 草稿只留一格，但那句說的是「先漲比較多」                                     |
