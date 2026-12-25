# D1 計數步驟：2B 另一種讀法的事件與對照，不讀任何結果

- 對象：在使用者電腦上執行的 mission 分身（共用資料、WP1 的輸出和 scratch 都在那台電腦上）。
- 依據：[mission](mission.md) V6「D1」、V10；[定義鎖定](cards/two-b-definition-lock.md)；程式 [`d1_counts.py`](d1_counts.py)。
- 撰寫者：Coda 研究老雷底部型態的分身。**這份步驟、程式和定義鎖定在同一個 PR，Jean 合併後才照做。**

## 0. 開始前

1. 定義鎖定的 PR 已合併。WP1 的紀錄（[#221](https://github.com/TaiwanCCyoyo/stock-research/pull/221)）和 2B 形狀診斷（[#222](https://github.com/TaiwanCCyoyo/stock-research/pull/222)）也在 `origin/main`；程式會核對，本機有檔不算。
2. 從最新 `origin/main` 開新的 task branch，工作目錄乾淨。這個 PR 只放 D1 計數。
3. 避開每晚 20:30 開始的下載，和程式會擋的平日 18:00–18:45；任何 `StockProject-*` 在執行就等。程式每 100 檔會再查一次，被擋下就停，不要繞過。
4. 只終止自己啟動的 PID。

## 1. 這個包不能做的事

- 不讀任何事件的事後漲跌，不加 exposure 事件，不呼叫結果或打分函式。
- **不重跑 WP1**，不改 WP1 的任何檔案，不 release `lei-bottom-patterns` 的 hold。
- 不改定義或門檻。程式跑不起來就停下回報，附完整錯誤訊息；改法另開 PR。

## 2. 核對

```bash
git fetch origin && git switch -c <d1 task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_lei_bottom_leg_only_v1.py
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/d1_counts.py check --wp1 <研究資料根目錄>/tasks/20261223-lei-bottom-patterns/wp1-full
```

`check` 會確認：登記、定義鎖定和這支程式都已合併，這個分支沒有改過它們；世代 `2026-12-24-20261224T123046Z` 還由本研究 hold；WP1 五個檔的 SHA-256 等於合併的 `wp1/run_receipt.json`；scratch `wp1-full-20261224t223007` 的 1,942 份逐日表都在，而且是同一次執行（定義、世代、commit、截止日、母體、產業對照都要相同）。任何一項不對就停。**scratch 不見了也停下回報，不要自己重數 WP1。**

## 3. 20 檔試跑

```bash
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/d1_counts.py probe --wp1 <同上> --out <新的空資料夾>
```

看 `measurement`：1 個和 4 個 worker 的檔案要逐值相同（不同會直接報錯），以及外推到全母體的時間。預估會跨進 20:30 或 18:00 就換時間。

**停下來回報**：`the main 2B differs from WP1's panel`、`a main 2B is missing`、並行結果不同、任何一檔報錯。

## 4. 全母體

```bash
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/d1_counts.py full --wp1 <同上> --out <研究資料根目錄>/tasks/20261223-lei-bottom-patterns/d1-full --workers 4
```

- 最後一步會把 1,942 檔的逐日表一起讀進記憶體，和 WP1 相同，開始前確認有 8 GB 以上可用。
- 中斷後加 `--resume-run <scratch run 名稱>`，`--out` 給新的空資料夾。
- `WP1's P1 pairs` 不相同時會停止：代表讀到的不是 WP1 的資料，照實回報。

| 產出                                                         | 內容                                  | commit？                                                        |
| ------------------------------------------------------------ | ------------------------------------- | --------------------------------------------------------------- |
| `summary.json`、`run_receipt.json`                           | D1 的筆數；各檔 SHA-256 與程式 commit | 是，放 `tasks/20261223-lei-bottom-patterns/d1/`（`git add -f`） |
| `d1_events.parquet`、`d1_status.parquet`、`d1_pairs.parquet` | D1 的事件與配對，給 WP2 直接用        | 否，留在研究資料根目錄                                          |

## 5. 寫進 PR 的內容（`tasks/20261223-lei-bottom-patterns/d1.md`）

全部從 `summary.json` 抄：

1. 執行身份：世代、commit、`definition_lock_commit`、各檔 SHA-256、時間。
2. `counts.against_p1`：P1 與 D1 的筆數、同一檔同一天的、只在其中一邊的；多出來的成立日各是什麼 B 狀態。**預期只有 `landmark_only`**，出現別的就停下回報。
3. `counts.unknown`、`counts.matching`：未知率、排除流程、兩側樣本、五個標準化差與 `comparability`。
4. `counts.closed`：不是空的就寫明 D1 在 WP2 只列原因、不給差距。**這不影響 P1、P2，不用為它改定義。**
5. 一句話：沒有讀任何結果。D1 多出幾筆，不代表它比較好。

PR 由 Jean 審、Jean 合併。

## 6. 之後

D1 計數合併，加上 WP2 的程式與手冊也合併，才能照 WP2 手冊開始讀漲跌。hold 和兩個 scratch run（WP1、D1）都留到 WP2 做完。
