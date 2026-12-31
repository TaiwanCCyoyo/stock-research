# 執行步驟（計數）：只數事件，不產生任何結果標籤

- 對象：在專案電腦上執行的 session（共用資料在那台電腦上）。
- 依據：[mission](mission.md) M1、M2、M8；程式 `research_core/lp_support_counts_v1.py`、[`counts.py`](counts.py)。
- 這份和登記、程式同一個 PR 送審，**合併後才照做**。比較的步驟之後另寫一份。

## 0. 開始前

- 從最新 `origin/main` 開 task branch，工作目錄乾淨。一個 PR 只放計數的結果。
- 避開平日 18:00–18:45（Asia/Taipei）和任何執行中的 `StockProject-*`。程式每 40 檔會再查一次，被擋下就等，不要繞過。只終止自己啟動的 PID。
- 不 hold 資料世代；這一步當天做得完。

**這一步不能做的事**

- 程式會讀每檔的整段歷史，但不算、不看任何一筆事件 t0 之後怎麼走，包括「順手看一眼」；不呼叫 `lei_bottom_v1.race`、`lp_support_model_v1.compare`、`walk_forward`、`gap`。
- 不加曝光登記，那是比較的第一步。
- 不改 `mission.md`、格子、門檻或程式。跑不起來就停，另開修正 PR，寫明只看過計數與錯誤訊息；合併後重數。

## 1. 準備

```bash
git fetch origin && git switch -c <task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_lp_support_v1.py scripts/tests/test_lp_support_model_v1.py
PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/counts.py check
```

`check` 確認登記和每支程式都已合併、這個分支沒改過，印出它們的 commit 和目前的世代。後面兩步都用這個世代。

## 2. 20 檔試跑

```bash
PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/counts.py probe --generation <世代>
```

- 依序用 1、2、4 個 worker，結果必須逐值相同；印出時間、記憶體和全母體的估計時數。
- 用假資料量，計算本身約 0.2 秒一檔，讀檔另計。
- **停下來回報**：0050 沒有有效列、worker 之間結果不同、任何一檔報錯、估計時間會撞到 18:00–18:45。
- 20 檔的筆數沒有意義，不拿來判斷什麼。

## 3. 全母體

```bash
PYTHONPATH=. uv run python tasks/20261226-lp-support-resistance/counts.py full --generation <世代> --run-id lp-<YYYYMMDD> --out <研究資料根目錄>/tasks/20261226-lp-support-resistance/counts-lp-<YYYYMMDD> --workers <試跑最快的數>
```

- 中斷了就用**同一行指令**再跑，做完的股票不重算。換了世代或 commit 要用新的 `--run-id` 和新資料夾；唯一的例外是第 5.1 節。
- `--run-id` 用小寫，最多 16 個字元。同一天要第二個就加 `-2`，資料夾跟著叫 `counts-lp-<YYYYMMDD>-2`。名字不合用時，程式會在建任何資料夾之前停下。
- 2026-12-27 第一次跑全母體，在讀任何股票之前就停了（暫存資料夾的名字不收世代名裡的大寫），沒有計數。修好後的那次用 `--run-id lp-20261227-2` 和資料夾 `counts-lp-20261227-2`，不管哪一天跑。留下的 `counts-lp-20261227` 只有一份「進行中」的 `step.json`，不刪、不續跑、不使用。
- `--out` 裡會有：

    | 檔案              | 內容                                           | 放進 PR？                    |
    | ----------------- | ---------------------------------------------- | ---------------------------- |
    | `summary.json`    | 全部計數                                       | 是，複製到本任務的 `counts/` |
    | `events.parquet`  | 冷卻後每筆事件和 t0 已知的欄位，沒有結果欄     | 否，留在研究資料根目錄       |
    | `planned.parquet` | 每個比較排定的每一列，之後的分母               | 否，同上                     |
    | `step.json`       | 這一步是哪個研究、哪個 run、哪個世代，做完了沒 | 否，同上                     |

- 不記檔案雜湊。`git add -f tasks/20261226-lp-support-resistance/counts/summary.json`（`.gitignore` 預設擋任務資料夾的 JSON）。

## 4. 寫進 PR 的表（`counts.md`）

全部從 `summary.json` 抄，不另算：

1. 世代、commit、run 名稱、worker 數、時間；`check` 印出的合併 commit。
2. 母體：讀了幾檔、沒有有效列的、最後有效日早於 2026-10-12 的；`quality_true_bad_ohlc`、`widened_high_low`。
3. LP：成立天數、判定不了的天數、冷卻後事件數與檔數、各年筆數。
4. 未知：基準、兩把尺各自的比例和過不過 10%；原因；各年；兩把同時未知幾筆；`baseline_inputs_unknown` 哪一項最常缺。
5. 共同樣本：全部、2014 年起、檔數、各年；`training_events`（每個打分年有多少訓練事件）；`own_sample_scored`。
6. 每把尺五格的筆數、「踩在支撐上」的比例、兩把答案相同的比例。
7. `size_problems`、`closed`。
8. 一句話：這個 PR 沒有產生或看過任何事件的結果，2014 年起的筆數是**上限**，不是分出勝負的筆數。

## 5. 看完計數之後

| 看到                             | 怎麼做                                                                                                                            |
| -------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `closed` 是空的                  | PR 送 Jean 審；等比較的程式與手冊                                                                                                 |
| 基準未知超過 10%                 | 兩把都不做。寫出原因和集中的年份，送審後照實收尾                                                                                  |
| 只有一把尺超過 10%               | 兩把都先關。查是不是兩把共同的原因（同一批缺價、同一世代、資格），把查證寫進計數的 PR。確定和另一把無關，才照下面第 5.1 節另開 PR |
| `size_problems` 不是空的         | 判定不了，照實收尾。不改型態、格子或門檻                                                                                          |
| `on_separates` 是 `false`        | 照做，報告寫明那一題分不出東西                                                                                                    |
| `quality_true_bad_ohlc` 大於 0   | 列出是哪些檔、哪些日子，請 Jean 決定要不要查；程式已把那些日子當成缺價                                                            |
| 數字不合理（某年是 0、某格全空） | 先查程式和資料，寫在 PR 裡問；不因為筆數不好看改定義                                                                              |

### 5.1 只有一把尺超過時的查因檔

另開一個 PR，只加 `tasks/20261226-lp-support-resistance/unknown-cause.json`（要 `git add -f`）。前五欄抄停下那次的 `step.json`，筆數抄 `summary.json` 的 `unknown`：

```json
{
    "task": "20261226-lp-support-resistance",
    "definition": "lp-support.v1",
    "run_id": "<停下那次的 run>",
    "generation": "<同一個世代>",
    "cutoff": "2026-10-12",
    "ruler": "<超過的那把：price 或 volume>",
    "events": 0,
    "unknown": 0,
    "cause": "<查到的原因>",
    "why_the_other_is_untouched": "<為什麼不影響另一把>",
    "review": "<Jean 審查留言的連結>"
}
```

合併後從最新 `origin/main` 用**同一個 `--run-id`、同一個世代**、新的 `--out` 資料夾重跑第 3 步。之後只用新的這份計數，停下的那份留著當紀錄，兩份不混用。任何一欄對不上，兩把都還是停。世代已經清掉就不能沿用，要重數、重查。

## 6. 哪裡壞了怎麼辦

| 狀況                                | 做法                                                      |
| ----------------------------------- | --------------------------------------------------------- |
| `RedoStep … use a new folder`       | 那個資料夾是別的 run 或已做完；換新的 `--run-id` 和資料夾 |
| `HEAD does not contain the merged…` | 從最新 `origin/main` 重開分支                             |
| 世代已經被清掉                      | 用現行世代從第 2 步重來                                   |

## 7. 收尾

- PR 由 Jean 審、Jean 合併。合併後把 scratch run 標成 delivered。
- 回報：LP 有多少筆、兩把尺各有多少判定不了、2014 年起共同樣本幾筆、`closed` 是什麼。
- 比較那天如果這個世代已經清掉，會在當時的世代用同一支程式重數一次。這次的計數照樣留著當紀錄。
