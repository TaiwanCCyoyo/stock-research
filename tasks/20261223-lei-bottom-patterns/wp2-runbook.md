# WP2 執行步驟：第一次讀事後漲跌

- 對象：在使用者電腦上執行的 mission 分身（共用資料、WP1 與 D1 的輸出都在那台電腦上）。
- 依據：[mission](mission.md) V0、V3–V7、V10；[卡片](cards/lei-bottom.md)；[定義鎖定](cards/two-b-definition-lock.md)；程式 [`wp2_run.py`](wp2_run.py) 與 `research_core/lei_bottom_wp2_v1.py`。
- 撰寫者：Coda 研究老雷底部型態的分身。寫的時候沒有讀任何漲跌。

## 0. 什麼時候才能開始

**下面五項全部由 Jean 合併之後才能開始，少一項都不行**（程式每次都自己逐項檢查：在 `origin/main`、在目前的 commit、這個分支沒改過；缺了就停）：

1. WP1 的紀錄：[#221](https://github.com/TaiwanCCyoyo/stock-research/pull/221)。
2. 2B 形狀診斷：[#222](https://github.com/TaiwanCCyoyo/stock-research/pull/222)。
3. 定義鎖定與登記 v1.1：[#223](https://github.com/TaiwanCCyoyo/stock-research/pull/223)。
4. D1 計數：照 [d1-runbook.md](d1-runbook.md) 跑完的那個 PR。
5. 這份步驟和它的程式。

另外：

- 從最新 `origin/main` 開新的 task branch，工作目錄乾淨。exposure、第一步的輸出、結果和報告放同一個 PR。
- **避開每晚 20:30 開始的下載**，和程式會擋的平日 18:00–18:45；任何 `StockProject-*` 在執行就等。`first-step` 每 100 檔再查一次，被擋下就停，之後用 `--resume-run` 接著跑。
- 世代 `2026-12-24-20261224T123046Z` 要還由 `lei-bottom-patterns` hold。hold 不見了就停下回報，不重建、不換世代。
- 只終止自己啟動的 PID。

## 1. 這個包不能做的事

- 不改定義、門檻、輪數、種子，也不改程式。跑不起來就停下回報，附完整錯誤訊息；改法另開 PR。
- 不重跑 WP1 或 D1，不重配。
- P1、P2 一定一起讀，不能只跑一種，也不能先看一種再決定要不要跑另一種。`compare` 沒有「只跑某一項」的選項。
- 不打開 `labels.parquet`、`event_side.parquet` 或 scratch 裡的逐檔結果來看。試跑的 20 檔也一樣。
- 不讀 2026-10-12 以後的資料；不提前 release hold。

## 2. 核對

```bash
git fetch origin && git switch -c <wp2 task branch> origin/main
uv sync
PYTHONPATH=. uv run pytest -q scripts/tests/test_lei_bottom_wp2_v1.py scripts/tests/test_lei_bottom_v1.py
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py check --wp1 <研究資料根目錄>/tasks/20261223-lei-bottom-patterns/wp1-full --d1 <研究資料根目錄>/tasks/20261223-lei-bottom-patterns/d1-full
```

後面每個指令都要帶同樣的 `--wp1`、`--d1`。`check` 不讀價格，只確認上面的前提，並列出六個輸入檔的 SHA-256 和要貼標籤的股票日數。P1 或 P2 的計數有任何停止旗標、或筆數不足，這一步就會停。

## 3. 先登記 exposure（第一個 commit，先於任何結果）

```bash
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py exposure --wp1 <同上> --d1 <同上>
```

把印出的 JSON 原樣加到 `docs/en/research-registry.json` 的 `events` 最後，然後 commit。內容有世代、六個輸入檔的 SHA-256、判定規則，和 #218 例圖已經看過頸線失效這件事。沒有 commit，後面的指令都不會執行。SHA-256 來自已合併的收據，不要手改。

## 4. 試跑：20 檔，只看時間

```bash
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py probe --wp1 <同上> --d1 <同上> --out <新的空資料夾>
```

它做兩件事：

- 先用**亂數假結果**，在真的事件與配對上把全部比較跑一次。這一步不讀價格，用來確認打分程式跑得完，並估 2,000 輪要多久。
- 再替 20 檔貼標籤，1 個和 4 個 worker 的檔案要逐值相同。

全部通過才會寫出 `probe_passed.json`，裡面只有輸入身份和時間，沒有任何漲跌統計。第 5 步會核對它；輸入或程式換過就要重跑試跑。估出來會跨進 18:00 或 20:30 就換時間。

**停下來回報，不要進全市場**：`not WP1's inputs`（重算的 ATR14 和 WP1 存的不同，代表讀到的不是同一份資料）、並行結果不同、假結果那一步報錯、任何一檔報錯。

## 5. 第一步：全市場貼標籤，只看未知率

試跑通過才做（程式會核對 `probe_passed.json`，缺少或不是同一版就停，不會讀價格）：

```bash
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py first-step --wp1 <同上> --d1 <同上> --probe <第 4 步的資料夾> --out <研究資料根目錄>/tasks/20261223-lei-bottom-patterns/wp2-first --workers 4
```

- 比較用到的股票日，一次算好標籤，存檔並記 SHA-256；之後不再重算。計數時就關掉的（`closed_by_counts`：預期是 A3、S8 × P2、頭上有壓力 × P1；D1 筆數不足時也在內）**不貼標籤**，結果完全不碰。
- 印出來的只有：哪個主比較超過 10%（`stop`）、哪些門檻沒過、哪些條件沒過。`first_step.json` 只有分母、未知率和原因，沒有先漲、先跌、未決的筆數。
- 中斷後加 `--resume-run <scratch run 名稱>`，`--out` 給新的空資料夾。

把 `first_step.json` 和 `run_receipt.json` 複製到 `tasks/20261223-lei-bottom-patterns/wp2/`（`git add -f`；收據改名 `first_step_receipt.json`；第 4 步的 `probe_passed.json` 也一起放，試跑的標籤不用），commit。沒有 commit，`compare` 不會執行。

| `stop`           | 接下來                                   |
| ---------------- | ---------------------------------------- |
| `[]`             | 做第 6 步                                |
| 有 P1 或 P2 其一 | **停**。不算任何差距，做下面的「查原因」 |
| P1、P2 都有      | **停**。這一輪不會有主結果，回報原因     |

只有 `gates_not_passed` 或 `conditions_not_passed`、而 `stop` 是空的時候不用停：那幾項會自動關掉，寫成占位。`market_up:P1`、`A3` 這類本來就知道會關的，照樣列出。

### 查原因（只有一個主比較超過 10% 時）

先開 PR 寫 `tasks/20261223-lei-bottom-patterns/wp2-unknown-review.md`，由 Jean 審、Jean 合併，才能只解鎖沒超過的那一個。檔頭要寫齊，程式會逐欄核對，光有連結不夠：

```yaml
---
generation: 2026-12-24-20261224T123046Z
first_step_sha256: <first_step.json 的 SHA-256>
over_limit: [P2]
unaffected: [P1]
cause: <查到的原因，一句話>
checked:
    source: <同一個來源造成的嗎？看了什麼>
    generation: <同一個資料世代造成的嗎？看了什麼>
    eligibility: <資格規則造成的嗎？看了什麼>
    matching: <配對造成的嗎？看了什麼>
review: <Jean 同意「和另一種無關」的那則留言連結>
---
```

這個 PR 要附上 `first_step.json`，讓 Jean 看得到分母和原因。合併後把 `origin/main` 併進 WP2 的分支，再做第 6 步。

原因是兩種型態共同的，就不解鎖，照實回報。超過的那一個一律「判定不了」，Holm 仍是 2 項。

## 6. 比較：P1、P2 和全部附錄一起算

```bash
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp2_run.py compare --wp1 <同上> --d1 <同上> --first <第 5 步的資料夾> --out <研究資料根目錄>/tasks/20261223-lei-bottom-patterns/wp2-full --workers 4
```

- 讀的是第一步存好的標籤；檔案被動過就停止。
- 一次輸出主比較、S1–S11、A／O／I 三族、D1、描述、失效與單筆。少一項都不會產生結果檔。
- 中斷就換新資料夾重跑，數字不會變，也不依 worker 數而變。

| 產出                                   | commit？                                                         |
| -------------------------------------- | ---------------------------------------------------------------- |
| `summary.json`、`run_receipt.json`     | 是，放 `tasks/20261223-lei-bottom-patterns/wp2/`（`git add -f`） |
| 第一步的 `first_step.json`、收據       | 是，同一個資料夾                                                 |
| `labels.parquet`、`event_side.parquet` | 否，留在研究資料根目錄                                           |

## 7. 寫進 PR 的內容（`tasks/20261223-lei-bottom-patterns/wp2.md`）

全部從 `summary.json` 抄，不另算，也不挑好看的寫：

1. **執行身份**：世代、commit、exposure 的 id、各檔 SHA-256、時間。
2. **頭條**（`results.headline`）：`shape`（成立／不成立／分不出來）和程式給的句子，一字不改，句尾的警告不能拿掉。
3. **P1、P2 並列**：兩側筆數、檔數、原始四類比例、Δ、97.5% 區間、p、Holm、前後段、判定、`rules_out_benefit`；**緊接著放 S2**。「看不出差別」要寫明是排除了 3 個百分點，還是資料不夠分辨。P2 可比是 `limited`，S9 要並列。
4. **頭條旁的警告**（`results.headline.warnings`）全部照抄，沒有正面句子時也要放在總結。「翻面」要附兩邊的判定、筆數、Δ、區間、p，並寫明不等於反向效果；「判定不了」要寫原因，不能寫成翻面或不成立。S8 × P2 計數時就不可比，預期會出現在這裡。接著列 S1–S11 每一項的 Δ、區間、判定；S2、S5、S6、S7 讓判定改變時，也在這裡並列。
5. **A、O、I 三族**：全部列出，關掉的寫 `closed` 的原因。大盤多頭 × P2 要照 mission V5 寫明只能解釋哪些日期。
6. **D1**：只寫描述，沒有 p、沒有判定。
7. **描述**：前段長短、到達天數、20／60／120 日報酬、季線上下的 OMA；失效；單筆（事件流、出場、淨報酬、超額、未結算的兩個敏感度）。寫明這是單筆描述，不是策略獲利；失效與單筆只看**配到對照的事件**，要列出排除的筆數（`events_by_matching_status`），並寫明是有條件的樣本，不是全部訊號的損益；失效參考價是研究代理，不是老雷的停損。
8. **限制**：mission 列的那些（歷史期間都被看過、產業用現在的分類、停牌認不出來、規模沒有控制、下市與母體不完整）。

有任何具體的資料異常，先在 PR 寫出來問 Jean，不自己排除事件重算。看過結果之後的修改一律是 v2（V9）。

## 8. 之後

PR 由 Jean 審、Jean 合併。合併後才做收尾（mission V10）：`report.md`、study card、`research-lineage.md`，最後 release：

```bash
PYTHONPATH=. uv run python tasks/20261223-lei-bottom-patterns/wp1_counts.py release --generation 2026-12-24-20261224T123046Z --study-done
```

scratch run 也到這時才標成可清理。
