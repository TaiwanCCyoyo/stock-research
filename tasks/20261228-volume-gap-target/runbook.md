# 執行步驟：只數跌破大量區幾次，不看之後漲跌

- 對象：在專案電腦上執行的 session，不用看過之前的對話。依據：[登記](mission.md)；程式 [`run.py`](run.py)、`research_core/studies/volume_gap/`。
- **登記和程式的 PR 合併後才照做，而且排在均線糾結（`tasks/20261228-ma-squeeze-breakout`）在這台電腦跑完之後。**
- 要交的東西：一支新 PR，放 `counts/summary.json` 和 `counts.md`，由 Jean 審、Jean 合併。

## 0. 開始前

- 從最新 `origin/main` 開 task branch，工作目錄乾淨。
- 避開平日 18:00–18:45（Asia/Taipei）和執行中的 `StockProject-*`；程式每 40 檔查一次，被擋下就等。只終止自己啟動的 PID。
- 不 hold 世代，不建 scratch run。預估 20 到 40 分鐘，斷了就換新資料夾重跑。
- **不能做：** 不看、不算任何一次跌破之後怎麼走，也不順手看一眼。不改登記、規則或程式。跑不起來就停，附完整錯誤訊息，另開修正 PR。

`<任務資料夾>` 是 `<研究資料根目錄>/tasks/20261228-volume-gap-target`，`<run>` 用 `gap-<YYYYMMDD>`。

## 1. 核對

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_volume_gap_v1.py
PYTHONPATH=. uv run python tasks/20261228-volume-gap-target/run.py check
```

測試就是人工例子，有一個沒過就停。`check` 印出世代和第一天、最後一天，後面都用這個世代。

## 2. 20 檔試跑

```bash
PYTHONPATH=. uv run python tasks/20261228-volume-gap-target/run.py probe --generation <世代>
```

依序用 1、2、4 個 worker，結果必須相同，並估全部要多久。結果不同、有錯，或估計超過兩小時，就停下來回報。

## 3. 全部數一次

```bash
PYTHONPATH=. uv run python tasks/20261228-volume-gap-target/run.py count --generation <世代> --run-id <run> --out <任務資料夾>/counts-<run> --workers <試跑最快的數>
```

- 中斷了就用新的 `--run-id`（同一天加 `-2`）和新資料夾重跑。
- 資料夾裡有 `summary.json`（全部次數和四關）、`events.parquet`（每次跌破）、`planned.parquet`（四關全過才有列）、`step.json`。只有 `summary.json` 進 Git：

```bash
mkdir -p tasks/20261228-volume-gap-target/counts
cp <任務資料夾>/counts-<run>/summary.json tasks/20261228-volume-gap-target/counts/
git add -f tasks/20261228-volume-gap-target/counts/summary.json
```

## 4. 例圖

```bash
PYTHONPATH=. uv run python tasks/20261228-volume-gap-target/run.py charts --out <任務資料夾>/counts-<run>
```

每種固定抽 4 張，不重抽、不另外挑，每張都停在跌破那天。只核對三件事：橘色那塊是不是剛跌破、藍色是不是緊接著的下一塊、中間的量是不是像數字說的那麼空。不對就停，把代號、日期和哪裡不對寫進 PR。`charts.html` 留在資料夾，路徑寫進 PR。

## 5. `counts.md` 要寫的

全部從 `summary.json` 抄，不另算。

1. 第一句：四關過了沒；沒過就寫「分不出來」和是哪一關（`closed`）。
2. 世代、commit、run、worker、時間。
3. `price_level_changes`：價格接不上的有幾檔、是哪些。
4. 跌破幾次、五種下場各幾次；可用的幾次、幾檔、逐年幾次。
5. 最空、最不空兩組：次數，多空、距離、漲幅的中位數，接不接得上；最擠的十個月占幾成；幾乎全空（0.5 以下）的幾次。
6. 四個未知率的分子、分母；拿掉了哪些格子、兩組各剩幾成。
7. 看得到的最小差別、實際放寬幾倍、不放寬的標準誤。
8. 一句話：這支 PR 沒有看過任何一次跌破之後的漲跌。

## 6. 看完之後

| 看到                                       | 怎麼做                                           |
| ------------------------------------------ | ------------------------------------------------ |
| `closed` 是空的                            | 送 Jean 審。比較的程式另開 PR，現在不看結果      |
| `closed` 有內容                            | 照實寫「分不出來」，送審。不改規則、不換參數重數 |
| 某一年是 0、或一半以上未知這種不合理的數字 | 先查程式和資料，寫在 PR 裡問                     |
| `is not empty; use a new folder`           | 換新的 `--run-id` 和資料夾                       |
| `HEAD does not contain the merged…`        | 從最新 `origin/main` 重開分支                    |
| 世代被清掉                                 | 用現行世代、新的 `--run-id` 從第 2 步重來        |

合併後刪掉自己的 task branch，任務資料夾留著。回報：幾次、過了沒、哪一關沒過。
