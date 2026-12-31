# stock-research 衍生資料與快取

## 責任邊界（擁有者 2026-10-08 決定）

| 層                      | 正本與寫入責任                                                                                      | 消費方式                                                     |
| ----------------------- | --------------------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| `stock-data-downloader` | 下載、永豐分 K 轉日 K、官方行情整合、正規化、公司事件原始事實、股票資料、日曆、法人、月營收及其備份 | stock-research 唯讀；live 檔案不是不可變快照                 |
| stock-research          | 價格政策、均線／ATR／支撐壓力／型態、新衍生快取與研究資料備份                                       | [型態字典](pattern-definitions.md)與下列明確版本 API         |
| worktree／網站          | 消費共用資料、任務特有證據；不另定義同名公式                                                        | 經共用根目錄設定唯讀；不複製、不連結；receipt 記錄讀到的世代 |

舊 producer SMA／EMA 欄位與 `technical_features` 暫時保存相容，新研究不得當作 stock-research 的新研究正本。終點是移入 stock-research；刪欄須待替代來源、舊消費者輸入凍結及全面消費者通知，再以隔離 producer PR 發布新版 parquet。不要原地刪旧資料。

`stock-data-downloader/data/adjusted_prices/daily` 已不存在（2026-10-15 查證：repo 與 `D:/StockData/stock-data-downloader` 都沒有），舊 sample runtime／dashboard help 對它的引用已失效。全市場還原日價改由下方[維護中的共用衍生資料](#維護中的共用衍生資料)提供。

## 價格與計算正本

`research_core.price_basis.prepare_prices` 接收原始單股 OHLC、事件、明確日曆與 cutoff；`basis` 必填：

- `raw`：不還原，保留來源報價與品質。
- `permanent_adjusted`：分割、除權、減資等永久事件參考因子；現金股息不還原。
- `reference_factor_adjusted`：包含現金股息的參考因子；不是現金再投入、帳戶含息總報酬或 PIT 認證。

同一事件類型的重复因子須完全一致，只套一次；同日不同事件的組合未經證據釐清時，受影響的還原歷史標不明，不選第一筆、不猜因子相乘。缺價、不合理 OHLC、衝突因子、未知事件及無法解釋的大跳動保留原因。`Raw*` 保留來源值，無效研究價為 NaN，不插補也不把缺值當零。

價格定義從 `price-basis.v2` 起不再僅因事件日存在而豁免 ≥40% 跳幅：須有同一交易日、單一已知類型、全部一致的有限正因子；跳幅方向與因子一致，因子正規化後殘差仍須小於 40%。現金／除權息及分割因子不得大於 1，反分割不得小於 1；其餘永久事件依記錄因子方向。永久還原只容許尚未還原的純現金事件解釋跳幅，已還原的除權息不得再次豁免；全參考因子還原沒有額外豁免。這是明示的研究品質政策，不是成交限制模型或所有特殊事件的法律定義。raw 一般日不強求因子，但未知因子不能用來解釋大跳幅。

原 `price-basis.v1` 快取、驗算與收據保留原身分，仍能按封存版本讀取；不能把它們說成 v2 已重算或相容性再次通過。容器 schema `stock-derived-cache.v1` 不變，公式版本由 manifest 的 `identity.definitions.prices` 區分。

`research_core.derived_features.compute_features` 是新 ATR14、SMA、EMA、BB20 與 1.5／4 ATR 轉折的共用正本，完整公式由 `definition_metadata()` 回傳。無效日曆列重置暖身與轉折；無自然週末缺口推定。pivot 的 `extreme_date` 是事後極值位置，`confirmed_at` 才是確認可知日；尾端未確認極值不輸出。

舊 atlas／HHHL task 不改讀這個新模組。新基礎有更嚴格的缺值／事件處理，可能與舊程式去掉缺價後的結果不同；必須看差異紀錄，不能宣稱是逐筆等價替換。

## 特徵區塊重用與有限執行 v1

`research_core.derived_features_selective_v1.compute_selected` 延用 `derived-features.v1` 的數值定義與缺價重新暖機，只計算要求欄位及必要依賴；不是原 HHHL v4 的 G／X4 替代品。`feature_identity_v1` 固定輸入、程式、日曆、股票、定義、政策與 runtime 的完整身分；`feature_block_store_v1` 驗證後重用，缺少或毀損只新增 generation，保存舊資料與失敗診斷，不用 mutable latest。

尚未建立任何市場區塊（只用合成資料測試）。依 2026-10-15 決定，第一次建正式市場特徵時應放在共用根目錄的 `derived/` 下，並把 `research_core/research_data_builder.py` 目前寫入 primary `research_cache/feature-blocks-v1/` 的路徑一併改掉（後續工作）；不要再在 `research_cache/` 新增版本。查詢入口 `uv run python -m scripts.feature_blocks plan/query`、取得與 manifest 外部 pin 規則見 [資料契約](../../tasks/20261012-research-feature-reuse/data-contract.md)。單股 scheduler 使用 `stock_feature_pool_v2`；全重用時不要求 worker admission。它用有限 Windows Job Objects，完整 barrier 後才讓上層做全域運算；橫斷面 rank 與選擇不可拆成單股工作。記憶體限制是 admission estimate 加事後程序峰值核對，不是 OS 記憶體沙箱；小工作可能以直接計算較快，見 [固定合成實測](../../tasks/20261012-research-feature-reuse/report.md)。

## 維護中的共用衍生資料

擁有者 2026-10-15 決定（[決策紀錄](decision-records/2026-10-15-maintained-shared-data.md)）：可重用的衍生資料每個定義只維護**一份現行資料**，誰需要較新的資料就去更新；不再為每次輸入變動建立以雜湊命名的不可變版本。

**位置。** 共用根目錄在所有 checkout 之外，由 `STOCK_RESEARCH_SHARED_ROOT` 設定（行程環境變數，否則讀 primary checkout 被忽略的 `.env.local`），解析邏輯在 `research_core/shared_data.py`，沒有 fallback；放在 checkout 或 worktree 裡會被拒絕。根目錄本身或其上層若是 symlink、junction 或 hardlink，或與任何已登記的 worktree 重疊，也會拒絕。選定位置：`D:/StockData/stock-research`。

**`adjusted-daily-v1`：全市場還原日價。** 路徑 `<root>/derived/adjusted-daily-v1/`：

| 檔案                                                                          | 內容                                                                                                                                              |
| ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `current.json`                                                                | 現行世代 id 與其 `status.json` 的 SHA-256                                                                                                         |
| `generations/<asof>-<UTC時間>/status.json`                                    | as-of 日、定義版本（`price-basis.v2`）、日曆、輸入指紋（`run_receipt`）、程式 commit、各 basis 列數／有效列數／品質原因統計、`as_of_inputs`、耗時 |
| `generations/<id>/{raw,permanent_adjusted,reference_factor_adjusted}.parquet` | 依 `Code, Date` 排序，每檔股票一個 row group                                                                                                      |
| `generations/<id>/actions.parquet`                                            | 建置當下讀到的全部除權息事件（`code, ex_date, event_type, price_factor`，含 asof 之後的），供截止日讀取重算                                       |
| `generations/<id>/calendar.parquet`                                           | 該世代的交易日曆（官方報價日期聯集）                                                                                                              |
| `generations/<id>/technical_daily.parquet`                                    | `technical-daily.v1` 每日指標，與 `reference_factor_adjusted.parquet` 一列對一列（同 `Code, Date`），見下方「技術指標」                           |
| `generations/<id>/technical_pivots.parquet`                                   | 已確認的 1.5／4 ATR 高低點，一個轉折一列                                                                                                          |
| `generations/<id>/daily_conditions.parquet`                                   | `daily-conditions.v1` 每日條件值（2026-10-22 起的新世代），與 `reference_factor_adjusted.parquet` 一列對一列，見下方「每日條件值」                |

- **欄位**：`Code, Date, Open, High, Low, Close`（研究價，無效為 NaN）、`RawOpen..RawClose`、`VolumeLots`、`Turnover`、`Quality`、`quality_reason`、`volume_status`、`corporate_action_types`、`restatement_factor`；語意同上方 `prepare_prices`。
- **來源政策**：只用 `Source == "official"` 的報價，**在計算前**就篩掉 `shioaji`（永豐分 K 轉日 K）列；若先混合計算再篩，非官方列仍會影響相鄰官方列的跳幅與品質判斷。2026-10-15 時被排除 152,631 列、351 檔，其中 12 檔完全沒有官方報價，因此不在本家族。排除數量與這些代號記在 `status.json` 的 `source_policy`。日曆也只取官方列的日期。
- **輸入**：live producer 的 `price_daily.parquet`（只取 OHLCV，忽略舊 SMA／EMA）與 `corporate_actions.sqlite`（唯讀）。as-of 是價格最大日期；之後的除權息事件不納入，數量記在 `actions.after_asof_excluded`。
- **日曆與列範圍**：日曆是 `price_daily.parquet` 所有日期的聯集，不是交易所公告日曆；每檔從第一筆到最後一筆報價，中間缺的交易日保留為無效列。
- **更新**：`uv run python -m scripts.maintain_adjusted_daily update`。避開平日 18:00–18:45，producer 有工作在跑時會拒絕。每次建完整新世代：新的除權息會改寫該股整段較早歷史，所以只附加新一天並不正確。建完先核對輸入沒變，再以 `os.replace` 原子切換 `current.json`；保留前一世代以便回退、也讓正在讀的人讀完，以及研究標記「使用中」的世代（見下方），其餘更舊的由 updater 刪除。失敗不動 `current.json`，未完成的 staging 會刪除。同時只允許一個 writer（`.writer.lock` 上的作業系統檔案鎖；更新中途被重開機或強制結束時由系統釋放，下一次排程不會被殘留的鎖擋住）。2026-10-19 以前的 updater 以「建立含 `pid=` 內容的鎖檔」上鎖：新版以「搶先建立並寫入固定標記」取得鎖檔，看到 `pid=` 內容會拒絕執行（若確定沒有舊版在跑，刪除該檔再試），舊版看到鎖檔存在也一律拒絕，所以兩種版本不會同時寫入。空鎖檔在 Windows 上可直接使用（系統鎖讓舊版寫不進 `pid=`）；其他平台的鎖只是建議性，空鎖檔會被拒絕，需確認沒有更新在跑後手動刪除。
- **實測（2026-10-15，真實資料完整建置一次）**：2,077 檔、4,113 個交易日，每個 basis 6,764,521 列。讀輸入 6.5 秒，計算加寫入 556.6 秒，總共約 9.4 分鐘（單程序）。一個世代 768 MB（raw 223 MB、permanent 250 MB、reference 293 MB）；更新期間新舊兩世代並存，峰值約 1.5 GB。讀一檔 0.12 秒，整個 basis 讀三個欄位 0.31 秒。permanent 與 reference 各有 22,590 列標為 `ambiguous_or_missing_action_factor`：依上方價格政策，事件因子缺漏或不一致時，該事件日以前的還原歷史標為不明，而不是猜一個因子。這些列的來源分布尚未逐一核對。要不寫入就重測，用 `measure --codes N`。這個耗時目前不需要平行化；若之後成為瓶頸，再依 AGENTS.md 先量測有界的單股平行。（2026-12-17 起已有有界的單股平行，見下方「平行重建」。）
- **讀取**：`frame, record = read_adjusted_daily("reference_factor_adjusted", codes=["2330"])`（`research_core.maintained_adjusted_daily`）。`record` 有 family、generation、asof、檔案路徑與 SHA-256，請以 `write_run_receipt(..., shared_data=[record])` 記進研究的 receipt；receipt 只保留說明欄位（family、generation、asof、路徑等），SHA-256 不寫入，它只說明讀了哪一版，不是之後保存結果的檢查條件。同一研究的後續讀取請傳入第一次拿到的 `generation=`，整個研究就會固定在同一版；那一版被刪除後會直接報錯，不會悄悄改讀新版。擁有者 2026-10-15 原決定舊版直接刪除；2026-10-19 因改為每天自動更新而修訂：跑超過一天、需要固定一版的研究，開始時用 `uv run python -m scripts.maintain_adjusted_daily hold --generation <id> --holder <研究代號> --reason <原因>` 標記使用中，更新就不會刪那一版；研究讀完立刻 `uv run python -m scripts.maintain_adjusted_daily release --holder <研究代號>`，下次更新才刪。每保留一版約多佔 1–2 GB，`status` 會列出目前所有使用中標記。沒有標記的舊版照舊會被刪。已完成的研究結果不會因為共用區更新或舊版被刪而失效；只有還需要讀的步驟遇到那一版已不在時，才處理那一步（改讀目前版本或重算那一步），不必整批重算。讀取時共用區會把 parquet 的大小與 SHA-256 跟它自己的 `status.json` 核對（每個行程、每個檔案只核對一次），檔案被換掉或損毀時直接拒絕：這是共用區檢查自己算出的成果，研究不必另外雜湊或驗證來源。`uv run python -m scripts.maintain_adjusted_daily status` 可看現行世代。
- **自己跑價格模型的研究讀官方報價**：`quotes, calendar, record = read_official_quotes(codes=[...], as_of=截止日)` 回傳同一世代建置時看到的官方報價（`Code, Date, Open, High, Low, Close, Volume`）與截至截止日的官方交易日曆，兩者都先對 `status.json` 驗證。適用於要用自訂除權息條款、持有期經濟模型等、需要原始報價而不是現成 basis 的研究；這樣就不必再掃描 `price_daily.parquet` 建日曆或另做輸入指紋。報價是 `prepare_prices` 存下的樣子，與 producer 原始列有三點差異：數值經 `to_numeric` 轉換、負值或非有限的 `Volume`（producer 欄位，本家族存為 `VolumeLots`）為 NaN、同日重複報價重複第一筆；`prepare_prices` 對兩者結果相同，直接讀報價值的研究要接受這三點。截止日前沒有報價的代號列在 `record["absent_codes"]`，不報錯，由研究決定缺史的意義。除權息事件不在內：本家族的 `actions.parquet` 只有價格因子，需要現金、股數或來源欄位的研究仍唯讀 producer 的 `corporate_actions.sqlite`。`record` 交給 `write_run_receipt(..., shared_data=[record])`：receipt 只記下讀了哪個世代與截止日等說明欄位（不寫入 SHA-256），不重新雜湊大檔，之後那一版被刪也不影響已完成的結果。第一個消費者是年度贏家持有補完（`research_core.annual_completion`，預設 `--quotes shared`）；2026-10-19 對世代 `2026-10-16-20261018T161203Z` 重跑，結果與原 completion-v2 逐值相等，見其[資料契約](../../tasks/20261013-annual-winner-rotation/publications/completion-v2/data-contract.md#later-quote-source)。
- **截止日讀取（`as_of`，擁有者 2026-10-15 核准）**：`read_adjusted_daily(basis, codes=..., as_of="2026-10-12", calendar=fixed_calendar, generation=...)` 回傳每檔股票在該截止日、以 `price_basis.prepare_prices(官方報價 <= 截止日, 事件 <= 截止日, 日曆, basis, 截止日)` 算出的結果，欄位與 dtype 都和直接呼叫一致。`calendar` 省略時用該世代截止日以前的交易日。輸出涵蓋日曆上每個位置，包括股票首筆報價以前、末筆報價以後的位置（缺報價列，`missing_official_quote`），所以家族本身照舊只存首末報價之間的列。
    - **為什麼要重算，而不是截斷最新世代。** 截止日之後的事件會改寫更早的整段歷史：因子正常時是乘上去，因子缺漏、同日多種事件或未知事件時則把整段標成 NaN、品質原因也一併串進去，事後拆不回來。換日曆後，非交易日事件掛到哪一列、跳幅以哪兩列計算也會跟著變。`factor(t) / factor(cutoff)` 只能當起點，不是定義。因此 reader 用 raw basis 的 `Raw*`／`VolumeLots` 還原官方報價（`missing_official_quote` 列視為沒有報價，`duplicate_date` 列補回一筆重複），配上同一世代的 `actions.parquet`，在截止日直接重算。
    - **拒絕條件**：截止日晚於世代 asof（之後的報價與事件對該世代未知）；世代沒有 `actions.parquet`（本功能之前建的世代，請 update）；指定的股票在截止日以前沒有官方報價；日曆含截止日之後的日期。不指定 `codes` 時，只回傳截止日以前有官方報價的股票。所有讀到的檔案都先核對 SHA-256。
    - **record** 另外記 `as_of`、`actions_sha256`、日曆來源／筆數／起訖與日期清單的 SHA-256，供讀取端自己核對；交給 `write_run_receipt(..., shared_data=[record])` 時雜湊欄位會被拿掉，receipt 只留說明。`as_of` 是計算截止日，不是當時可得資料的時點證明；ordinary-reference 名單、產業等其他 metadata 不在這個家族裡，要另外記錄。
    - **成本**：每檔每個 basis 重算一次，等於 `prepare_prices` 的單股耗時；2026-10-16 實測，全市場 2,064 檔、4,110 個交易日的一個 basis，以每批 200 檔讀取共約 2.5–5 分鐘（單程序）。
    - **真實資料等價驗證**：`uv run python -m scripts.check_adjusted_daily_asof --root <共用根> [--build] --cutoff ... --calendar-pins <pins> --out <report.json>` 對每個截止日、每個 basis、每檔股票逐欄比對 reader 與直接呼叫 `prepare_prices`（同一份 live 輸入，指紋必須與世代一致），並統計截斷最新世代會錯幾列。2026-10-16 對世代 `2026-10-15-20261015T161626Z` 跑過一次，四個截止日 × 三個 basis 全部逐欄相等（含 dtype、NaN 位置）：

        | 截止日     | 日曆                                      | 股票數 | 每 basis 列數 | 首末報價以外的列 | 截斷最新世代會不同的列（permanent / reference） |
        | ---------- | ----------------------------------------- | ------ | ------------- | ---------------- | ----------------------------------------------- |
        | 2026-10-12 | PR17 核准日曆（4,110 日，與世代日曆相同） | 2,064  | 8,483,040     | 1,891,177        | 4,110 / 14,800                                  |
        | 2023-06-30 | 世代日曆                                  | 1,848  | 6,122,424     | 1,029,601        | 1,605,592 / 4,365,656                           |
        | 2020-12-31 | 世代日曆                                  | 1,753  | 4,750,630     | 718,528          | 1,750,174 / 3,702,200                           |
        | 2015-12-31 | 世代日曆                                  | 1,529  | 2,272,094     | 256,853          | 1,250,698 / 1,961,415                           |

        較早的截止日各有 6,707–8,534 列在最新世代裡因子已是 NaN、但在截止日其實可知：依 `prepare_prices` 的規則離線核對 `actions.parquet`，這來自截止日後 1 筆未知種類事件，以及 4（2023-06-30）、5（2020-12-31）、10（2015-12-31）檔股票的不可用因子事件（方向不符或值不一致）。PR17 的截止日離 asof 只有三天，之後只有 6 筆可用事件，所以它單獨相等證明不了多少，較早截止日才是主要證據。真實資料裡沒有截止日後同日多種事件、截止日當天沒有可用因子，或日曆與世代不同的例子；這些由 `scripts/tests/test_maintained_adjusted_daily.py` 的合成資料覆蓋。
- **每日自動更新（擁有者 2026-10-19 同意）**：Windows 排程 `StockResearch-SharedDerivedUpdate`，週一至週五 20:30 在 primary checkout（`main`）執行 `update`，排在 producer 18:00 的每日下載之後；producer 還在跑（例如每月 1 日的長補檔）時 `update` 會先等，等到期限仍忙就以非 0 結束；排程設定了每 30 分鐘重試、最多 3 次，但**不能指望它**，見下方「失敗後誰會重試」。名稱刻意不用 `StockProject-*`，因為 `update` 會拒絕任何執行中的 `StockProject-*` 工作，包括它自己。紀錄寫到 `D:/StockData/stock-research/logs/adjusted-daily-update.log`。每天寫一份新世代並刪掉最舊且未被標記使用中的一份。耗時與寫入量「一次約 13 分鐘、約 1.8 GB」是 2026-11 單檔版面、單一 process 時的紀錄；2026-12-03 起同一份程式的排程變慢到 51 分鐘至近 3 小時，原因未定。分區版面的數字見下方「2026-12-19 已啟用」。

    **時間預算與分段紀錄（2026-12-17，擁有者同意）。** 2026-12-17 的每日檢查報告這個工作跑了 7392 秒、超過 2 小時上限。原本 `update` 先等 producer 閒置到 22:00（最多 90 分鐘），等待和重建都沒有時間預算，兩段相加就可能超過工作排程器的 `ExecutionTimeLimit`。現在：

    - `--time-limit MINUTES`（預設 120，等於排程上限；0 關閉）是整次執行的預算。開始時讀現行世代 `status.json` 的 `timings_seconds.total`，取 1.5 倍、至少 20 分鐘（沒有紀錄時 45 分鐘）當**重建保留時間**。等 producer 的期限是「22:00（或 `--wait-until`）」與「開始時間＋上限－保留時間」較早的那個。
    - 等完、確認輸入有變之後，若**等待**把剩下的預算吃到不夠保留時間，就**不開始重建**、`current.json` 不動，記一行 `deferred` 並以結束碼 **3** 結束（producer 等到期限仍忙仍是 1）。重跑要靠工作排程器（見下方「失敗後誰會重試」），每次重跑都是新的 2 小時預算；沒有重跑時，隔天 20:30 照常建世代。
    - 保留時間大過整個預算時（例如上一次因磁碟壅塞重建了 85 分鐘，保留變成 127.5 分鐘），等待預算是 0：producer 一開始就閒置就照樣開工並記一行警告，忙則結束碼 1 等重試。若改成延後，每次重試讀到的都是同一筆舊紀錄，永遠不會再有新世代來更新估值。
    - 這只限制「等多久、要不要開工」。已經開始的重建不會被這段程式中止；若真的超過排程上限，仍會被工作排程器結束，`current.json` 不動，留下的建置中目錄由下一次更新清掉。
    - `status.json` 的 `timings_seconds` 增加 `wait`（等 producer）、`verify_inputs`、`hash`、`as_of_inputs`；`load`、`compute_write`、`total` 定義不變（`total` 仍是 `update` 內的時間，不含等待）。log 結尾多一行 `timings_seconds ...`（含發布 `publish` 與刪舊世代 `prune`），以及 `finished update in Ns (waited Ns)`；建置進度每 250 檔附已用秒數。
    - `status.json` 新增 `io`：`input_file_bytes`／`input_bytes_total`（讀的 producer 檔案大小）、`written_file_bytes`／`written_bytes_total`（新世代真的寫出的檔案大小；重用的見下方分區版面）、`process_io`（Windows 行程 I/O 計數的差值，含快取讀取與 SHA-256 重讀；非 Windows 為 null）與 `process_io_scope`。log 有對應的 `io_bytes ...` 一行。`maintain_adjusted_daily status` 一併印出 `io`。之前的世代沒有這兩組新欄位。
    - 排程上限不需要改。若之後把 `ExecutionTimeLimit` 調整，`.cmd` 裡同步加 `--time-limit <分鐘>`。

    **檔案短暫被佔用時自己重試（2026-12-31）。** 2026-12-30 的排程算完全部股票後，在把建置中目錄改名成正式世代時收到 `PermissionError [WinError 5]`，整晚的結果作廢，資料停在 12-29。佔用者沒有查到（防毒、索引或別的讀取程式都可能）。現在：

    - 兩個改名步驟（建置中目錄 → 正式世代、切換 `current.json`）遇到檔案使用中時 Windows 會給的錯誤（WinError 5、32、33）時，依序等 2、5、15、30、60、120 秒再試，最多 7 次、合計不到 4 分鐘。每次失敗記一行（第幾次、等多久、原始錯誤），成功或放棄也各記一行。
    - 等待期間仍握著單一寫入者的鎖，讀取端仍讀舊世代。其他錯誤不重試。
    - 兩步的規則不同，重試都不改變它：正式世代目錄用「不覆蓋」改名，目標已存在就立刻失敗，不會等，也不會蓋掉；`current.json` 本來就存在，用 `os.replace` 原子替換成新的指標。
    - WinError 5 也可能是真的權限問題，重試不代表已證明是檔案被佔用。7 次都失敗時和以前一樣：照原本的錯誤以非 0 結束，`current.json` 不動。

    **失敗後誰會重試。** 程式和 `.cmd` 都不會重跑整個 `update`，`StockResearch-CatchUp` 只補「沒啟動過」的工作，不補「跑了但失敗」的。唯一的設定是工作排程器的 `RestartCount 3`／`RestartInterval 30 分鐘`（下方註冊指令）。2026-12-30 以結束碼 1 結束後，log 沒有任何重跑。微軟文件只說工作「失敗」會重啟，沒說程式回傳非 0 算不算；也有人回報非 0 結束碼不會觸發。所以在確認以前，當作它不會重試。確認方式（唯讀）：

    ```powershell
    (Get-ScheduledTask -TaskName 'StockResearch-SharedDerivedUpdate').Settings | Select-Object RestartCount, RestartInterval
    ```

    設定還在、卻沒有重跑，就代表要改的是排程的**觸發條件**，不是程式：讓它在 20:30 之後每 30 分鐘再觸發，持續 90 分鐘。已經建好、輸入與程式都沒變時，`update` 核對後就結束，不會重建；還在跑時由 `IgnoreNew` 略過。**以下尚未套用，也沒在 Windows 上測過，套用前要擁有者同意：**

    ```powershell
    $t = Get-ScheduledTask -TaskName 'StockResearch-SharedDerivedUpdate'
    $t.Triggers[0].Repetition = (New-ScheduledTaskTrigger -Once -At 20:30 -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Minutes 90)).Repetition
    Set-ScheduledTask -InputObject $t
    ```

    **平行重建（2026-12-17，擁有者同意）。** 各檔股票的計算互不相依，`update` 現在用多個行程同時算，主行程仍依原本的代號順序一檔一檔寫進同一組 Parquet，所以**輸出檔案和單行程逐位元相同**，`current.json`、SHA-256、hold／prune 與讀取端都不受影響。

    - `--workers N`：預設 4，邏輯處理器少於 4 時用處理器數。子行程一律用 spawn 啟動（Windows 本來就只有這種）。主行程最多先送出 `N × 4` 檔，記憶體有上限。`status.json` 新增 `build.workers`。
    - 量測（2026-12-17，4 核心 Linux 沙盒、合成資料 100 檔，**不是擁有者的電腦**）：寫進記憶體的完整建置 1 個行程 49.7 秒、4 個 14.1 秒，兩者 18 個輸出的 SHA-256 全部相同；只算不寫時 1／2／3／4 個行程為 52.5／22.6／16.9／11.7 秒，每個子行程約 235 MB。
    - 在真實資料上確認：`uv run python -m scripts.maintain_adjusted_daily measure --codes 200 --workers 1,4` 會各建一次（只在記憶體，不寫檔），印出秒數與每個輸出的 SHA-256，`identical` 為 true 才回 0。只給一個數字（例如 `--workers 4`）則只量時間。
    - 排程不用改；若想換行程數，`.cmd` 的 `update` 後面加 `--workers <N>`。

    **分區版面：每天只寫有變的部分（2026-12-17，擁有者同意；選用，預設不變）。** 單檔版面每天把 2–3 GB 全部重寫一次，可是一般交易日新增一天後，往年的每一列都逐位元不變；只有碰到除權息的那檔股票，參考因子還原價、技術指標、轉折點與日條件會整段歷史重算（原始價與永久還原價不變）。`update --layout partitioned-v1` 把每個表拆成「代號前兩碼 × 年份」的小 Parquet（`<表>/b<前兩碼>-y<年>.parquet`；轉折點不分年），表的位置改成 `<表>/manifest.json`，列出每個分片的列數、大小與 SHA-256，並存寫入時的 Arrow schema（整張表沒有任何列、因此沒有分片時，讀取端仍回傳與單檔相同欄位型別的空表）。

    - 寫新世代時，每個分片先在記憶體算好 SHA-256；前一個分區世代有同名、同大小、同 SHA-256 的分片，而且那個檔案重新算過仍是同一個 SHA-256，就用硬連結（`os.link`）放進新世代，否則照常寫出。`actions.parquet`／`calendar.parquet` 同樣處理。連結失敗（例如檔案系統不支援）就照常寫，只多寫，不會錯。
    - 讀取端（`read_adjusted_daily`、`read_technical`、`read_official_quotes` 與 as-of 讀取）兩種版面回傳**完全相同**的列、欄、型別與順序：先驗 manifest 的 SHA-256，再只讀 `codes`／as-of 會用到的分片、逐一驗 SHA-256，最後依 `Code`、`Date` 排序（轉折點保留寫入順序）。`current.json` 的原子切換、hold／prune 不變；prune 舊世代時，被新世代連結的分片仍留在新世代裡。分片可能被兩個世代共用，**不要就地修改世代裡的任何檔案**（本來就不該）。
    - 直接讀檔的兩處：安全覆蓋率掃描（`security_coverage_sources`）改用 `table_files()` 取得每個實體檔逐一驗證後掃描，兩種版面結果相同；凍結的 PR17 綁定（`pattern_scan_shared_prices_v4`）只認 `raw.parquet`，遇到分區世代會明確拒絕，研究照舊釘住單檔世代。
    - `status.json`：`layout`（`name`、`bucket`、`period`、`manifest_schema`，只有分區世代才有）、`build.reused_from`（連結來源世代）、`io.reused_file_bytes`／`io.reused_bytes_total`（連結、沒寫的位元組）、`io.generation_bytes_total`（＝寫入＋連結）；`io.written_bytes_total` 從此只算真的寫的。log 的 `io_bytes` 行多了 `reused=`。換版面（或第一次用分區）的那一天沒有可連結的前一代，會整份寫出；之後才開始省。`--no-reuse` 強制全寫。
    - 量測（2026-12-17，Linux 沙盒、合成資料 100 檔、2010–2025，**不是擁有者的電腦**；`.tmp` 外的量測腳本，不在 repo）：一般交易日單檔寫 178.5 MB，分區寫 14.1 MB、連結 200.7 MB；最後一天有 5 檔除權息時分區寫 22.3 MB。分區世代總大小 214.9 MB，比單檔多約 20%（每個分片各自壓縮、各有檔頭；合成資料平均每個前兩碼只有 1 檔，真實市場約 20 檔，比例會小一些）；重建時間 18.1 → 23.7 秒（多了分片雜湊）。除權息旺季（7–8 月）同一天很多檔除權息時，那些前兩碼的整段歷史會重寫，當天省得較少。
    - 用真實資料確認：`uv run python -m scripts.maintain_adjusted_daily compare-layouts --scratch <共用根目錄以外的空資料夾>` 會在那個資料夾做三次完整重建（單檔、分區冷建、分區再建一次並連結），再逐個前兩碼用讀取端讀出比對每一格（`check_exact`），並確認第二次分區建置的 manifest 與冷建相同；`identical` 為 true 才回 0。不會碰共用資料，但會讀 producer（照樣遵守 producer 忙碌的規則），需要約三次重建的時間與空間。
    - 啟用方式（擁有者自己決定時機）：先跑上面的比對，再把 `.cmd` 的 `update` 後面加 `--layout partitioned-v1`。要回到單檔，拿掉這個參數即可，下一次更新會整份寫出單檔世代。
    - **2026-12-19 已啟用**（擁有者同意）。啟用前在擁有者的電腦用真實資料跑比對（程式 `ffd792b6`、資料至 2026-12-18、2,082 檔、4 個 process）：六張表各 70 個前兩碼逐格相同、manifest 相同、輸入未變。單檔重建 619 秒、寫 2.72 GB；分區冷建 672 秒、寫 3.35 GB（多約 23%）；分區再建 802 秒、寫 0.87 MB、連結 3.35 GB。再建那次輸入完全沒變，是最好情況；真正的下一個交易日與除權息會寫得較多，尚未量到。啟用後預計第一次排程是 2026-12-21（尚未執行），沒有分區前一代可連結，會整份寫出。凍結的 PR17 綁定（`pattern_scan_shared_prices_v4`）只接受單檔世代，已保留的舊世代不受影響。

    2026-12-02 起排程以 `wscript.exe` 執行隱藏啟動器 `D:\StockData\stock-research\scheduled\run_hidden.vbs`（與 `StockResearch-MomentumForwardLog` 共用）：它用 `WScript.Shell.Run` 視窗模式 0 執行指定的 `.cmd`、等它結束並回傳結束碼，所以登入中不會跳出主控台視窗，工作排程器仍看得到成敗，重試設定照常運作。啟動器與 `.cmd` 刻意放在 checkout 外，因為前瞻紀錄在 primary checkout 不乾淨（有未追蹤檔案）時會拒絕執行。`shared_derived_update.cmd` 執行的指令與原本直接用 `cmd.exe /c` 時相同，2026-12-19 起多了 `--layout partitioned-v1`：

    ```bat
    @echo off
    cd /d D:\Project\stock-research || exit /b 1
    C:\Users\xjp01\.local\bin\uv.exe run python -m scripts.maintain_adjusted_daily update --layout partitioned-v1 >> D:\StockData\stock-research\logs\adjusted-daily-update.log 2>&1
    exit /b %ERRORLEVEL%
    ```

    `run_hidden.vbs` 的核心：

    ```vb
    If WScript.Arguments.Count < 1 Then WScript.Quit 2
    Set objShell = CreateObject("WScript.Shell")
    exitCode = objShell.Run("cmd.exe /c """ & WScript.Arguments(0) & """", 0, True)
    WScript.Quit exitCode
    ```

    註冊指令（先建立 logs 目錄）：

    ```powershell
    New-Item -ItemType Directory -Force D:\StockData\stock-research\logs | Out-Null
    $action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '"D:\StockData\stock-research\scheduled\run_hidden.vbs" "D:\StockData\stock-research\scheduled\shared_derived_update.cmd"' -WorkingDirectory 'D:\Project\stock-research'
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 20:30
    $settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 30) -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName 'StockResearch-SharedDerivedUpdate' -Action $action -Trigger $trigger -Settings $settings
    ```

    **開機後依序補跑（擁有者 2026-12-05 同意）。** 原本四個夜間工作都開著 `StartWhenAvailable`，電腦關機錯過時間後，Windows 會在開機後同一瞬間把四個一起啟動。實測 2026-11-25 21:40、2026-12-02 21:02、2026-12-03 21:26 四個工作都在同一秒開始；11-25 與 12-02 共用資料更新因 producer 還在跑，等到 22:00 期限放棄，所以當天沒有共用世代，前瞻紀錄也沒有那天的資料。開機後立刻同時負載也很重。

    改成只由一個新工作 `StockResearch-CatchUp` 處理：登入後 10 分鐘、以及從睡眠恢復後 10 分鐘各觸發一次，依下列順序**一次一個**補跑錯過的工作；四個原工作的 `StartWhenAvailable` 全部關閉。名稱刻意不用 `StockProject-*`，因為 `live_producer` 把執行中的 `StockProject-*` 視為 producer 寫入者。

    | 順序 | 工作                                | 等它結束的上限                 |
    | ---- | ----------------------------------- | ------------------------------ |
    | 1    | `StockProject-DailyUpdate`          | 3 小時，之後再等 producer 閒置 |
    | 2    | `StockProject-OfficialBackfill`     | 3 小時，之後再等 producer 閒置 |
    | 3    | `StockResearch-SharedDerivedUpdate` | 3 小時                         |
    | 4    | `StockResearch-MomentumForwardLog`  | 不等，啟動後即結束             |

    程式是 `research_core/scheduled_catch_up.py`（`scripts/scheduled_catch_up.py` 是入口，`--dry-run` 只印計畫）。排程時間不寫死：每個工作從自己的觸發條件（每日或每週、星期幾、開始時間）算出「現在以前最近一次應執行時間」，上次執行時間早於它就算錯過，只補最近一次；工作不存在或已停用就記錄後略過；正在執行的工作會先等它結束。第 1、2 個工作結束後還會用 `live_producer` 的檢查等到沒有 producer 寫入程序（工作排程器逾時終止工作後 python 可能仍在跑，2026-12-04 就是 22:30 工作被終止、python 跑到 22:56）。某個工作等到上限仍在跑，或結束後 producer 仍在寫入，後面的工作一律**延後**（記為 `deferred`，不啟動）：它們的上次執行時間不變，仍算錯過，所以下一次登入或睡眠恢復觸發的補跑、或它們自己的下一次正常排程時間會再處理。照樣啟動只會重現原本要避免的碰撞（例如共用更新被 2 小時上限終止而沒有新世代）。此外，**每次啟動任何工作之前**都會先等 producer 閒置（上限同該工作的等待上限），不論這一輪前面發生什麼：工作排程器可能已把下載工作標為 Ready、更新了上次執行時間，但它的 python 寫入程序還活著；這時下一輪補跑會把兩個下載工作判為沒錯過，若不先檢查就會把先前延後的共用更新直接啟動。producer 仍在寫就記為 `producer-busy`，它和後面的工作都延後到下一輪。等到閒置後會**重新讀取該工作再決定**：等待期間（例如平日 18:00–18:45 保護時段）它自己的觸發可能已經把它跑完，這時就不再啟動第二次；若它正在跑，就改為等它結束。沒有錯過任何工作就立刻以 0 結束；只有意外錯誤才非 0。紀錄附時間戳寫到 `D:\StockData\stock-research\logs\scheduled-catch-up.log`。

    啟動器 `D:\StockData\stock-research\scheduled\scheduled_catch_up.cmd`（與其他 `.cmd` 同形狀，放在 checkout 外）：

    ```bat
    @echo off
    cd /d D:\Project\stock-research || exit /b 1
    C:\Users\xjp01\.local\bin\uv.exe run python -m scripts.scheduled_catch_up >> D:\StockData\stock-research\logs\scheduled-catch-up.log 2>&1
    exit /b %ERRORLEVEL%
    ```

    註冊指令：

    ```powershell
    New-Item -ItemType Directory -Force D:\StockData\stock-research\logs | Out-Null
    $action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '"D:\StockData\stock-research\scheduled\run_hidden.vbs" "D:\StockData\stock-research\scheduled\scheduled_catch_up.cmd"' -WorkingDirectory 'D:\Project\stock-research'
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $logon.Delay = 'PT10M'
    $eventClass = Get-CimClass -Namespace Root/Microsoft/Windows/TaskScheduler -ClassName MSFT_TaskEventTrigger
    $resume = New-CimInstance -CimClass $eventClass -ClientOnly
    $resume.Enabled = $true
    $resume.Delay = 'PT10M'
    $resume.Subscription = '<QueryList><Query Id="0" Path="System"><Select Path="System">*[System[Provider[@Name=''Microsoft-Windows-Power-Troubleshooter''] and EventID=1]]</Select></Query></QueryList>'
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 10) -DontStopOnIdleEnd -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName 'StockResearch-CatchUp' -Action $action -Trigger @($logon, $resume) -Settings $settings
    ```

    切換順序（不可顛倒）：先放好 `scheduled_catch_up.cmd`、註冊 `StockResearch-CatchUp`，確認它有兩個觸發條件、各延遲 10 分鐘，並用 `--dry-run` 看到正確的計畫；**確認接手工作可用之後**，才關閉四個原工作的 `StartWhenAvailable`（保留其他設定與觸發時間）。producer 的 `setup_scheduled_tasks.ps1` 預設仍保留 `StartWhenAvailable`，切換後若要重新註冊 producer 工作，須加 `-CatchUpManagedExternally`，否則舊的自動補跑會被開回來：

    ```powershell
    foreach ($name in 'StockProject-DailyUpdate','StockProject-OfficialBackfill','StockResearch-SharedDerivedUpdate','StockResearch-MomentumForwardLog') {
        $t = Get-ScheduledTask -TaskName $name
        $t.Settings.StartWhenAvailable = $false
        Set-ScheduledTask -InputObject $t | Out-Null
    }
    ```

    `MultipleInstances IgnoreNew` 讓登入與恢復兩個觸發重疊時只跑一份；補跑途中若某個工作恰好到了正常時間被排程器啟動，程式輪到它時會看到它已執行過（或正在執行）而不再重複啟動。

- **定義變更**：開新家族 `adjusted-daily-v2`，不在原家族裡改寫。

**技術指標（`technical-daily.v1`，2026-10-17 起每個新世代都有）。** 由同一次 `update` 從該世代的 `reference_factor_adjusted` 列計算（`research_core/technical_daily_v1.py`），所以指標與價格永遠出自同一世代、同一 as-of，且每次都從 2010-01-04（每檔第一筆報價）完整重算，不是只附加新的一天。公式全部沿用既有正本，不另定義：

| 欄位                                                                             | 定義來源                                                                                                        | 何時可知                                                                |
| -------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| `ATR14`, `atr14_pct`, `SMA5..SMA120`, `EMA5..EMA60`, `BB20_Middle/Upper/Lower`   | `derived_features.compute_features`（`derived-features.v1`）                                                    | 當日收盤                                                                |
| `SMA240`, `MACDHist`（原始價格單位）                                             | 整段序列的 240 列 rolling 平均（窗內有無效列即 NaN）；MACD 用 atlas EMA kernel；與 PR17 pattern-scan 指標同算法 | 當日收盤                                                                |
| `BBWidth`, `RSI14`, `ADX14`                                                      | `feature_atlas_features.compute_features` 的 `bb_width20`／`rsi14`／`adx14`                                     | 當日收盤                                                                |
| `ConfirmedHigh_k15`, `ConfirmedLow_k15`, `ConfirmedHigh_k40`, `ConfirmedLow_k40` | 當天是否**確認**了一個 1.5／4 ATR 高／低點（布林，沒有就是 False）                                              | 當日收盤                                                                |
| `LastHigh_k15`, `LastLow_k15`, `LastHigh_k40`, `LastLow_k40`                     | 截至當天最近一個已確認高／低點的價格；第一次確認前為 NaN                                                        | 當日收盤                                                                |
| `technical_pivots`：`Code, k, kind, extreme_date, confirmed_at, price`           | `derived_features` 的轉折                                                                                       | **只能從 `confirmed_at` 起使用**；`extreme_date` 是事後才知道的極值位置 |

- **缺值**：任何無效列（`Quality` 為 False、OHLC 不合理）讓所有指標重新暖機；無效列本身是 NaN，不補值、不刪列。`Last*` 例外：已確認的轉折是既成事實，跨過缺口仍保留。NaN 是「未知／暖機中」，不是 0 或 False。
- **讀取**：`daily, record = read_technical(codes=["2330"], columns=["SMA20", "BB20_Upper", "LastLow_k15"], prices=["Close", "Quality"])` 回傳指標並在 `Code, Date` 併入同世代的價格欄，就是一張「每天一列：價格＋指標」的寬表；`read_technical("pivots", codes=[...])` 讀轉折長表。`record` 記 generation、`technical-daily.v1`、檔案 SHA-256（`prices=` 時另含價格的 record），以 `shared_data=[record]` 記進 receipt 時只留說明欄位、不含雜湊；`generation=` 用法同上。本功能之前建的世代沒有這兩個檔，讀取會直接報錯，請 `update`。
- **截止日**：表內數值以世代 asof 計算。需要較早截止日時，用 `read_adjusted_daily(..., as_of=)` 取價格再呼叫 `technical_daily_v1.compute_technical`，不要截斷本表（截止日後的除權息會改寫整段還原價，指標跟著變）。
- **實作與正本的關係**：`derived_features.py` 與 `feature_atlas_features.py` 被既有證據以 SHA-256 鎖定，本功能不改它們。`technical_daily_v1` 對 SMA／EMA／BB 與 RSI／ADX／BBWidth 用逐位元相同的精簡版（同樣的 pandas 運算與順序，不逐列 `iloc`、不算用不到的 atlas 特徵），測試對原函式做精確比對；2026-10-17 在 207 檔真實資料上也逐位元相同。ATR 與轉折直接呼叫 `derived_features` 的 kernel。
- **實測（2026-10-19 第一次含技術指標的 `update`，primary `main` 8ae5182，真實資料）**：世代 `2026-10-16-20261018T161203Z`，2,065 檔，讀輸入 11.4 秒、計算加寫入 742.4 秒，總共 755.4 秒（約 12.6 分鐘，單程序）。先前 `measure --codes 100` 估計的約 22 分鐘偏高，當次機器較慢。檔案大小：三個 basis 各 6,599,736 列，raw 229 MB、permanent 256 MB、reference 301 MB；`technical_daily` 6,599,736 列 1,076 MB；`technical_pivots` 1,341,368 列 31 MB；整個世代 1.89 GB（不含技術指標的舊世代 0.79 GB）。**磁碟**：更新時「現行＋前一世代＋建置中的新世代」同時存在。這次是 0.79＋1.89 GB，建完後兩世代共 2.68 GB（實測）；之後每一世代都含技術指標，依同樣大小推算，建置中峰值約 5.7 GB、建完約 3.8 GB，每多保留一個世代再加約 1.9 GB（推算，未實測）。讀一檔的價格加指標約 1.2 秒。平行化見下方「平行重建」（2026-12-17）；手動更新請避開平日 18:00–18:45 的 producer 寫入。

**每日條件值（`daily-conditions.v1`，2026-10-22 起的新世代才有）。** 同一次 `update` 在算完技術指標後，用同一檔股票的 `reference_factor_adjusted` 列、技術指標與轉折計算（`research_core/daily_conditions_v1.py`），一檔一天一列。內容是 PR17 型態掃描各條件的**原料數值**，不是任何研究的分組：例如 PR17 的 `C3=ge60` 是 `close_to_sma240 >= 0.60`、漲停代理 `G2_limit` 是 `raw_return1 >= 0.095`，切點留在研究自己的程式裡（擴充規則 6）。

| 欄位                                               | 公式                                                                                                                                       | 單位        | PR17 對應                                           |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ | ----------- | --------------------------------------------------- |
| `ma_alignment`                                     | Close>SMA20、SMA20>SMA60、SMA60>SMA120、SMA120>SMA240 成立幾個；五值任一未知即 NaN                                                         | 0–4         | C                                                   |
| `sma240_change20`                                  | SMA240 ÷ 20 列前的 SMA240 − 1；最近 260 個收盤需全有效                                                                                     | 比率        | C2                                                  |
| `close_to_sma240` / `close_to_sma20`               | Close ÷ SMA240 − 1；Close ÷ SMA20 − 1                                                                                                      | 比率        | C3 / MA_a                                           |
| `weekly_ma10_up`                                   | 上一個完整 ISO 週：週收盤 > 10 週均線且均線上升；週內任一列無效則該週不算                                                                  | bool        | C4                                                  |
| `close_to_prior250_high` / `close_to_prior250_low` | Close ÷ 前 250 列（不含今天）最高／最低收盤                                                                                                | 倍數        | D / D2                                              |
| `atr_ratio120`                                     | 前一列 atr14_pct ÷ 今天以前 120 列 atr14_pct 中位數；中位數不為正則 NaN                                                                    | 倍數        | F                                                   |
| `volume_ratio20`                                   | VolumeLots ÷ 前 20 列平均量（量只要有限且 ≥0，不看價格是否有效）                                                                           | 倍數        | G（H1 以外）                                        |
| `raw_return1`                                      | RawClose ÷ 前一列 RawClose − 1，兩者皆為正                                                                                                 | 比率        | G2_limit（≥0.095）                                  |
| `close_location`                                   | (Close − Low) ÷ (High − Low)，有效列且 High>Low                                                                                            | 0–1         | G2_position（≥0.75）                                |
| `return120`                                        | Close ÷ 120 列前 Close − 1；121 個收盤需全有效                                                                                             | 比率        | ret120                                              |
| `volume20_prior` / `turnover20_prior`              | 前 20 列平均量（張）／平均 RawClose×量（千元）；只計原始與研究價都有效的列                                                                 | 張 / 千元   | prior_volume20 / turnover20（PR17 資格門檻 ≥1,000） |
| `bb_percent_b`                                     | (Close − BB20_Lower) ÷ 帶寬；零帶寬 NaN                                                                                                    | 比率        | BB_a                                                |
| `bb_width_rank125`                                 | 前 125 個 BBWidth 中 ≤ 今天的比例 ×100；需連續 126 個                                                                                      | 0–100       | BB_b                                                |
| `bb_squeeze_within5`                               | 前 5 列任一天 BBWidth ≤ 該天之前 125 列最低；5 列都已知且都不是才 False                                                                    | bool        | BB_c                                                |
| `resistance_gap_k15` / `no_resistance_k15`         | 今天以前已確認、高於 Close 的 1.5 ATR 高點中最低者 ÷ Close − 1；沒有則 NaN 且 `no_resistance_k15=True`；Close 缺值兩者皆未知               | 比率 / bool | SR_a                                                |
| `support_gap_k15`                                  | Close ÷ 今天以前已確認、低於 Close 的 1.5 ATR 低點中最高者 − 1；沒有則 NaN                                                                 | 比率        | SR_b                                                |
| `volume_profile120`                                | 前 120 列收盤切 20 等寬價帶、累計原始量；今天 Close 在量最大帶的 `above`／`inside`／`below`（平手取低價帶）；窗內任一缺值或區間為零則 null | 類別        | SR_c                                                |
| `candle_body_ratio` / `candle_upper_shadow_ratio`  | \|Close − Open\| ÷ (High − Low)；(High − max(Open, Close)) ÷ (High − Low)；High=Low 時 NaN                                                 | 0–1         | KL_a / KL_b                                         |
| `volume10_to_60_prior`                             | 前 10 列平均量 ÷ 前 60 列平均量                                                                                                            | 倍數        | VOL_a                                               |

- **何時可知、缺值**：全部是當日收盤可知；「前 N 列」不含今天；轉折從 `confirmed_at` 起才算。無效列本身與含它的窗口都是 NaN／null，不補值、不延用；NaN 是未知或暖機中，不是 0 或 False。
- **不放的**：跨股票排名（相對強度 H、成交額分位 K3、同業 J）與大盤背景需要全市場資格名單或 0050，之後另開家族；K 線型態旗標（F22–F25、KL_c）、其他型態是否出現（PAT_other_*）與未來報酬標籤依擴充規則 6 留在研究；RSI14、ADX14、MACDHist、atr14_pct、RawClose 已在技術指標或價格表，不重複存。
- **讀取**：`conditions, record = read_technical("conditions", codes=["2330"], columns=["close_to_sma240", "raw_return1"], prices=["Close"])`，`record["definition"]` 是 `daily-conditions.v1`。本功能之前建的世代沒有這張表，讀取會報錯「has no 'conditions' table」，下一次 `update` 起就有。較早截止日同技術指標：`read_adjusted_daily(..., as_of=)` → `technical_daily_v1.compute_technical` → `daily_conditions_v1.compute_conditions`。
- **與 PR17 的關係**：公式逐條沿用 `hhhl_variants_daily.calculate_daily_features` 與 `pattern_scan_daily_values_v1.calculate_common_values`，能直接重用的 helper（週線訊號、窗口布林、量價分布、支撐壓力）直接呼叫，原檔不改。`scripts/tests/test_daily_conditions_v1.py` 以合成資料（含缺值列、漲停日、零振幅 K 線）逐格對原函式比對，另驗證截斷未來列不改變任何較早的值。**真實資料**：`uv run python -m scripts.check_daily_conditions` 以 PR17 鎖住的世代 `2026-10-15-20261015T161626Z`、截止日 2026-10-12、PR17 核准的 4,110 日日曆重算，與 PR17 存的 `parts/<id>/common_values.parquet` 逐格比較（數值、NaN 位置，以及用 PR17 切點換算的旗標）。2026-10-22 全部 1,942 檔、7,981,620 列逐格比較，**0 差異**（1,134.5 秒，單程序）。
- **實測（2026-10-22，本機有其他研究程序同時執行，數字偏保守）**：隨機 100 檔、326,178 列，技術指標計算 11.9 秒、條件值 13.7 秒（每檔約 0.14 秒）；推算全市場 `update` 增加約 5 分鐘。zstd 後每列約 121 bytes，推算全市場約 0.8 GB，每個世代由約 1.9 GB 增至約 2.7 GB（推算，第一次含本表的 `update` 後以實測更新）。BB 百分位的 rolling apply 與量價分布逐列迴圈是主要耗時，之後若成為瓶頸再改寫並對本表做逐格等值檢查。

**每日型態狀態（`pattern-state.v1`，家族 `pattern-state-v1`，程式已建、尚未發布）。** 每股每個交易日、PR17 型態掃描 v1 的 12 個 detector（H1、B1–B4、R1–R3、P1、L1–L3）各自「當日收盤時」的狀態，只用當日以前的資料（`research_core/pattern_state_v1.py`，`python -m scripts.pattern_state`）。

**為什麼是新家族，而不是 `adjusted-daily-v1` 的新表。**

- 上面「不放的」與擴充規則 6 把 K 線型態旗標留在研究。本資料不是新的研究假設，而是 PR17 已凍結、已有完成結果的 detector；owner 的 roadmap S3 明確要求「新共用家族」，所以是照規則 6 的例外，不是繞過。
- 定義週期不同：型態 detector 有自己的版本（`pattern-state.v1`），改 detector 要開新家族；價格家族改價格定義。綁在一起會讓任一邊的變動都重建對方。
- 成本：20 檔探測外推全市場約 43 分鐘（4 workers）至 2.1 小時（串行），比 `adjusted-daily-v1` 整個 `update`（約 13 分鐘）還長，不能併入平日 20:30 那一次。
- 依賴方向單向：型態狀態讀 `adjusted-daily-v1` 的某個世代，`status.json` 記下所讀世代 id、`asof` 與 `status_sha256`。

**檔案**（`<root>/derived/pattern-state-v1/generations/<id>/`，Parquet zstd，依 `Code, Date` 排序，每檔一個 row group；列範圍為各股第一筆到最後一筆官方報價，日曆前後的填充列不存）：

| 檔案                            | 一列是                               | 欄位                                                                                                                                                                                                      |
| ------------------------------- | ------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `pattern_state_daily.parquet`   | 一檔股票一個交易日                   | `Code`, `Date`，加 `B1`（型態聯集）與 `B1:B1a`、`B1:B1b`…（子型態，與 PR17 `pattern_states` 欄名相同）共 12 個型態、30 個 int8 欄，值 `1` 成立、`0` 不成立、`-1` 未知                                     |
| `pattern_events.parquet`        | 一個 detector 在一天成立（原始候選） | `Code`, `confirmed_at`（= 該日，當日收盤可知）, `pattern_id`, `subtype_id`, `window_start_date`, `pivot`, `support`, `lower`, `subtype_retained`, `union_day_retained`（PR17 的 20 日冷卻旗標，只看過去） |
| `pattern_unknown_spans.parquet` | 連續且原因相同的未知區間             | `Code`, `pattern_id`, `subtype_id`, `start_date`, `end_date`, `reason`（detector 自己的原因字串，例如 `incomplete_cup_search`）                                                                           |

- **為什麼用寬表而不是「股票 × 日 × 型態」長表**：擴充規則 5（每天一列放寬表、事件放長表）；長表約 1 億列且幾乎全是 0。`read_states(path, long=True)` 需要時展開成 `Code, Date, pattern, state`。
- **何時可知**：第 t 日的狀態只由第 t 日以前（含）的列算出，`confirmed_at` 就是該日；測試把序列在多個位置截斷，檢查之前的每個狀態、事件與已結束的未知區間完全不變，並檢查只改未來價格不改過去狀態。
- **缺值**：`-1` 是未知（暖機、回看視窗內有缺列或無效列），不是 0。日期缺報價的列（停牌、缺資料）仍在表內，某些 detector 對這種列給的是它自己的已知 `0`（與 PR17 相同）；需要時用 `adjusted-daily-v1` 的 `Quality` 另外判斷。
- **不含**：資格門檻（`base_eligible`）、跨股排名、控制組、任何未來報酬或結果標籤。這些仍是各研究自己的覆蓋層。事件表保留 PR17 原始（未冷卻）候選與兩個冷卻旗標；`details_json`（含 H1 的來源事件）不存，要的話用 `compute_stock(..., detail=True)` 重算。
- **時點：三件事要分開看**。（1）**公式有沒有偷看未來**：測試把 detector 輸入截斷，只能證明公式不往後看；它不證明價格序列本身是當時可知的。（2）**單一整段 as-of 截止**：`read_adjusted_daily(..., as_of=截止日)` 鎖定的是「截止日當天已知的還原歷史」，但整段歷史是用截止日那一版的除權息一次還原；裡面每個較早的 t0，其還原價與公司行為版本不一定等於 t0 當時的版本，所以不能說每個 t0 都是逐日時點資料（PIT）。（3）**最新世代的表**：用最新世代還原價算的狀態，之後的除權息會改寫整段歷史，過去某日的狀態可能和當時不同，不是逐日 PIT 輸入。要固定截止日，先用 `as_of=` 取價再呼叫 `pattern_state_v1.compute_stock`，不要截斷最新表；要逐日 PIT 必須另行逐日重建。
- **與 PR17 的關係**：detector、指標準備、冷卻全部直接呼叫 PR17 原模組，沒有複製。對照：`uv run python -m scripts.pattern_state compare --reference <parts 目錄> [--codes … | --all --workers 4] [--expect-fingerprint <sha>]` 以釘住的世代 `2026-10-15-20261015T161626Z`、截止日 2026-10-12 重算，與 PR17 存的 `pattern_states`、`detector_unknowns`、`raw_events` 逐列比較（狀態、未知原因、事件的日期／子型態／窗口起點／`pivot`／`support`／`lower` 浮點完全相等／`details_json`／冷卻旗標）。不比較 `event_id`、`definition_id`、`input_id`、`base_eligible`、`eligibility_reason`（PR17 的執行身分與資格覆蓋層，不是 detector 輸出）。**參考來源與身分**：正式全市場核對 `compare --all` 只接受「已核實的執行身分」（parts 旁的 `phase-stock-result.json` 逐檔相符）或事先釘住並明確傳入的 `--expect-fingerprint <sha>`（指紋相符），兩者皆無就拒絕（非 0）；傳了 `--expect-fingerprint` 但指紋不同，任何模式都拒絕。探測（`--codes` 或預設 20 檔）可接受沒有身分的目錄，但輸出的 `reference.verification` 為 `unverified` 並附聲明，不能當正式等價證據。`compare` / `measure` 必須用 `--reference <parts 目錄>` 明確指定 PR17 參考（沒有預設位置），並在比對前（`research_core/pattern_state_reference_v1.py`）逐檔雜湊成清單（相對檔名、大小、SHA-256）再雜湊成「參考指紋」；若 parts 旁有該次執行的 `phase-stock-result.json`，要求 parts 的股票與各檔 SHA-256 完全等於它列的（`prices.parquet` 已依 `own-price-retirement-receipt.json` 退場，改核對退場計畫列的摘要），不符就拒絕比對。輸出會記錄參考指紋、執行身分（`input_id`、`source_id`）、程式 HEAD、所讀價格世代、截止日與世代 `status_sha256`。**現有 1,942 檔證據的來源**：本機主 checkout 的 `D:/Project/stock-research/.tmp/pattern-scan-execution/full-2010-20261016-retention-v3/parts`（27,188 檔、4,535,163,557 bytes，指紋 `d8b23bcf0b33f3e20fcd2649f4cf6a835e04274be3f4f6233305d747d2825a60`，雜湊約 113 秒，執行身分核對通過：1,942 檔、`input_id` 5c48eb99…、`source_id` a3cfc677…；價格世代 `2026-10-15-20261015T161626Z`，截止日 2026-10-12）。**這份 parts 目前只在該 `.tmp`（被 Git 忽略的本機拋棄區）內，尚未移交到受管位置**；乾淨 checkout 或雲端無法重查，指紋只能讓人確認「同一份」。結果：20 檔探測名單 12 個型態全部相同（2,261,805 個狀態格、250,151 個未知列、34,347 個事件，0 差異）；全部 1,942 檔（`compare --reference <parts 目錄> --all --workers 4`，2,082 秒）12 個型態全部相同：223,215,825 個狀態格、20,149,346 個未知列、3,364,780 個事件，0 差異。
- **實測（2026-12-14，20 檔探測，20 邏輯核心、64 GB 的機器，其間無生產者寫入）**：

| 項目                     | 串行 1 worker         | 2 workers        | 4 workers        |
| ------------------------ | --------------------- | ---------------- | ---------------- |
| wall                     | 77.3 秒（3.87 秒/檔） | 42.4 秒（1.82×） | 26.6 秒（2.91×） |
| 外推 1,942 檔            | 約 2.1 小時           | 約 69 分鐘       | 約 43 分鐘       |
| 每個程序峰值 working set | 209 MB                | 164–172 MB       | 148–168 MB       |
| 結果與串行相同           | -                     | 三個檔案值相同   | 三個檔案值相同   |

串行時各階段加總：B1 27.0 秒、H1 16.7 秒、B3 12.6 秒、指標準備 9.0 秒、P1 4.1 秒、R1 2.1 秒、其餘每項不到 1 秒，讀價格 1.9 秒、寫檔 0.2 秒。輸出 3 個檔共 1.57 MB／20 檔，外推全市場約 150 MB。程序讀取量（Windows 程序計數器，含快取，不是實體磁碟）：串行 253 MB；worker 數越多越大（483 MB、942 MB），因為每批次都重讀同一世代的 actions；寫入量約 1.6 MB。

- **每日增量**：沒有捷徑。每個世代的還原價可能整段改寫（`adjusted-daily-v1` 也是每次整段重算），所以型態狀態也整個世代重建，約等於上面的全量成本。另以 20 檔、尾端 1,000 與 1,500 個 session 重算，最後 20 個交易日的狀態與完整重算全部相同（40 次檢查 0 個狀態欄不同），但事件表在 10 次檢查中不同，所以不採用尾端重算。結論：放在 `adjusted-daily-v1` 更新之後另跑，不併入 20:30 那次；之後可用 `technical_daily_v1` 的精簡版指標與 B1、H1 的熱點最佳化降低成本，每次最佳化都要重做上述與 PR17 的逐列比對。
- **發布**：本 PR 只含程式、測試、契約與量測，沒有寫入 `derived/`。`update`（單一 writer、鎖、原子切換 `current.json`、hold／prune）依 `adjusted-daily-v1` 的做法，在 owner 合併後另做，才會有可讀的世代。

### 共用資料的擴充規則

這些規則適用於所有維護中的共用家族；新 session 要放資料到共用區、或幫既有家族加欄位時照做。

1. **一份正本、一個更新指令。** 共用資料只由家族自己的 `update` 寫入（單一 writer、完整新世代、驗證後原子切換 `current.json`），研究只讀。不要在 worktree、`.tmp/` 或 `research_cache/` 另存一份當正本。
2. **每次從頭算，標記算到哪天。** 還原價格會因新的除權息改寫整段歷史，依賴它的指標也一樣；所以每個世代都從起始日完整重算，`status.json` 的 `asof` 就是算到哪天。
3. **加欄位可以，改欄位不行。** 新增欄位就是在計算模組加一欄、遞增 `DEFINITION_VERSION`、更新上表；下次 `update` 起就有。既有欄位的公式、單位、暖機或缺值意義一旦發布就不改：要不同算法就用新欄名，或為價格本身開新家族（`adjusted-daily-v2`）。刪除欄位需要擁有者同意。
4. **每欄寫清楚四件事**：公式（或指向的正本函式）、單位、缺值／暖機規則、何時可知。會偷看未來的值（例如極值日）不放成每日欄位。
5. **每天一列放寬表，事件放長表。** 一檔股票每天一個值的放在 `technical_daily` 這類寬表；數量不固定的事件（轉折）放長表，以 `Code` 與可知日期對齊。格式一律 Parquet（zstd、依 `Code, Date` 排序、每檔一個 row group），JSON 只放小型 metadata。
6. **研究專用的定義不進共用家族。** 帶有特定研究假設的條件、型態旗標、未來報酬標籤留在該研究自己的資料裡。
7. **同一個 PR 更新文件與索引**：本節表格、`docs/en/research-program.md` 資產索引列、測試。

## 舊的不可變快取 v1（legacy）

以下是 2026-10-15 之前的設計，只保留給既有版本讀取；新的共用衍生資料請用上一節。擁有者已同意刪除現有的 `research_cache` 雜湊版本（見決策紀錄）。

2026-10-24 取代 2026-10-12 的位置規則：正式共用研究版本由外部
`D:/StockData/stock-research/catalog/` catalog 定位，
`research_cache/` 保留底層區塊。設定、固定版本讀取、原位 legacy 登記與備份範圍見
[共用入口契約](../../tasks/20261012-research-data-entry/data-contract.md)。既有資料與 pinned 原始碼
保留原位置及 bytes；入口完成不代表 2010 全市場版本或高效率每日延伸已完成。

主目錄：`D:/Project/stock-research/research_cache/price-bases/<version_sha256>/`（Git 忽略）。每版本保留 `inputs/`、`implementation/`、各價格基礎／股票的 `daily.parquet`、`pivots.parquet` 與完成 `manifest.json`。身分包含所有來源 bytes、公式 bytes、參數、cutoff、日曆／缺值政策及 Python／套件版本。來源變了就產生新版本；相同身分先驗證後重用，不覆寫。

```powershell
uv run python -m scripts.build_research_cache build --prices FROZEN/prices.parquet --actions FROZEN/actions.parquet --calendar FROZEN/calendar.json --root D:/Project/stock-research/research_cache --cutoff 2026-08-14
uv run python -m scripts.build_research_cache verify D:/Project/stock-research/research_cache/price-bases/EXPLICIT_DIGEST
```

新 worktree 可以直接 `read_cached(Path(absolute_version), "reference_factor_adjusted", "2330")`，或指定 `part="pivots"`。預設驗證全部產物 hash；大量連續查詢應先量測，而不是繞過完整性或另做一套公式。mission 記下絕對路徑、版本及 manifest hash。沒有版本或驗證失败時明確停止，不回落到 live data 或另一版本。

讀取驗證按該版本封存的非空實作清單、`identity.parameters.bases` 與 schema 核對，不依目前程式檔名或 `BASES`；未來新增／移除／改名公式檔或 basis 不會讓完整舊版本失效。讀取只允許該版本確實封存的 basis。這與「目前實作能否精確重算」是不同問題：直接重算工具在計算前及成功收據前另核對目前完整實作清單的名稱與 hash（含 cache／事件類型，不只價格／指標），不能把檔案可讀或局部數值相同說成新版實作等價。

正式 `build_cache`、`recompute` 與相容性 `validate` 入口均啟動新 Python 子程序，直接編譯所觀察的 stock-research 來源 bytes、不使用舊 `.pyc`，並在開始／發布前核對載入 bytes 與封存身分。notebook／長駐程序不能用舊記憶體函式搭配新磁碟 hash 發布完成快取。建置身分也包含執行邊界及 artifact-store；private in-process helpers 僅供 worker／隔離 fault-injection 測試，不是正式入口。相容性收據的「原始 25 例」必須匹配原封存 cases hash；其他案例可診斷，不得借同樣數量冒充原例。

子程序協定固定 UTF-8，bootstrap／worker 都設定串流編碼，包含 Windows cp950 下的中文路徑與錯誤診斷；不靠使用者改全域環境設定。

HHHL 相容性驗算每次只擷取並驗證一份封存程式；archive hash 與 ZIP 成員從同一份 bytes 核對，detector 與所有股票的 legacy adapter 都使用該次已驗證 texts，不在迴圈中重讀來源。收據的 `source_sha256` 描述實際執行的捕獲內容；驗算中來源檔更新，不會讓報告混用多個版本。這仍是明確的 trusted-source AST 執行，不是安全沙箱或新策略批准。

建置採獨占 lock 與新 staging，完成才發布；crash 的 staging／lock 保留診斷，不自動當作完成或清除其他人的鎖。這是應用層不可變契約，不是防系統管理員修改的安全沙箱。不新增排程、保留清理或每日累積。

## 保存／備份

執行時的 raw parquet 每天可能變，仍採實體快照；不可變快取本身在 worktree 外。stock-research 備份由 `scripts.backup_research_data` 管理，詳見 [備份程序](price-cache-backup.md#stock-research-data-backup)。D 槽的只增不刪內容物與快照可以防誤刪，不能防 D 磁碟損壞。

`scripts.prepare_derived_cache_inputs` 先在獨立 sibling staging 完成來源複驗、四個輸入 artifacts 及 `input-receipt.json`，核對完成後才在 per-output lock 下發布整個新目錄。失敗保留 staging、不留下看似可用的正式三檔目錄；可重試相同 final 路徑，不覆寫既有目錄。staging 是失敗／診斷資料，不是已發布輸入，不得拿它冒充通過來源驗證的快照。

cache、輸入、worktree 穩定檔及備份／還原皆用 `artifact_store.publish_noreplace` 發布 sibling staging，不依賴 `exists()`／lock 當作跨平台不可覆寫保證。Windows 使用原生 no-replace rename，Linux 使用 `renameat2(RENAME_NOREPLACE)`；其他平台／不支援的 kernel／檔案系統明確失敗並保留 staging，不退回可能覆寫的 rename。WSL 的 Windows 掛載磁碟可能不支援該旗標；這不代表 Ubuntu 原生檔案系統也不支援。平台語意見 [Python rename](https://docs.python.org/3/library/os.html#os.rename) 與 [Linux renameat2](https://man7.org/linux/man-pages/man2/rename.2.html)。

完成收據索引、覆蓋／缺值／時間／容量、實際還原演練及仍待交付項目放在 `tasks/20261008-research-data-architecture/`。API 可用不是全市場已建，也不是策略已驗證。
