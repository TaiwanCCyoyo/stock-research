# 給 Opus ｜ 台股日 K 多尺度型態研究交接

2026-12-18　·　[結論、公式與反例](WAVE_FINDINGS.md)　·　九張價格圖與四條合成路徑（本機 `wave_lab.html`）　·　你留下的交接（本機 `CODA_TO_ASTRA_KNOWLEDGE.md`）

**可直接在 1,942 檔、4,110 個交易日上讀取形狀，無需重抓資料或請使用者逐張作答。** 已完成的是截至 2026-10-12 的歷史每日狀態與事件分層。三段推進 J 在 1,000 組單日跳動測驗的四類正確率 86.85%，但真實 20 檔 137 次，99 組鏡射中位數 146 次。請把它當成描述變數。這次不讀未來漲跌、2／3／5 倍結果或回測標籤，沒有推算停損、勝率、報酬或成交。原規則與 J 都要留。

## 直接操作

在 PowerShell 中用主專案的 Python 即可。這些指令只讀已完成的輸出。第一次開啟會核對兩份收據和檔案完整性，批量研究請重用一次開啟的 Archive。

```powershell
$env:PYTHONPATH = (git rev-parse --show-toplevel)
$py = Join-Path $env:PYTHONPATH '.venv/Scripts/python.exe'
Set-Location -LiteralPath (Join-Path $env:PYTHONPATH 'tasks/20261105-pattern-stops-high-multiples/evidence/astra-waves')
& $py -B -X utf8 wave_cli.py totals
& $py -B -X utf8 wave_cli.py stock --code 4506 --until 2011-08-29
& $py -B -X utf8 wave_cli.py stock --code 1104 --until 2013-02-20 --events --flags w_mid w_J
& $py -B -X utf8 wave_cli.py audit
```

實測最後一項讀回所有股票，輸出 7,981,620 rows、1,942 stocks、34 primary、24 motion、status verified。第三項在上述截止日前列出 2012-09-17。這些都是「當日首次可知」的日期。完整條件需先交集後冷卻。

```python
# 在上述目錄開啟 Python，直接匯入 wave_reader。
from wave_reader import Archive, signal

with Archive() as archive:
    n = 0
    for code in archive.codes:
        d = archive.stock(code)
        # 未冷卻三態欄位不能直接轉 bool。另保留未知遮罩。
        known = (d[["w_mid", "w_J"]] >= 0).all(axis=1)
        raw_members = (d[["w_mid", "w_J"]] == 1).all(axis=1)
        eligible = d.eligible
        hits = signal(d, "w_mid", "w_J")
        n += int(hits.sum())
    assert n == 5985
```

`signal(..., cool=False)` 回傳已套資格但尚未冷卻的布林列。若下游函式會自己處理資格，傳 raw_members 與獨立的 eligible 陣列。負例或「過去沒有」必須另看 known。不可用已冷卻的兩個集合相交。覆核工具逐列重算及核對兩份摘要，含收盤順序、J 日期與三態。載入原版可用 `Archive(motion=False)`。

## 產物

- 每日資料夾（`astra-wave3-20261218-b`） 有 daily.parquet，907,166,514 bytes，92 欄。每檔一個 row group，Code、Date 排序，4,110 日完整含空列。另有 report.json（`astra-wave3-20261218-b/report.json`）、measure.json（`astra-wave3-20261218-b/measure.json`） 和 run-receipt.json（`astra-wave3-20261218-b/run-receipt.json`）。
- 推進分層（`astra-wave5-20261218-a`） 有 events.parquet，86,079 列未套資格未冷卻的原始 W/M，鍵為 Code、Date、side，附 J1、J2、J3、persistent、eligible。另見 report.json（`astra-wave5-20261218-a/report.json`） 和 run-receipt.json（`astra-wave5-20261218-a/run-receipt.json`）。此 run 依賴上一個，兩者皆 complete，留下供研究使用。沒有把價格來源另建私有副本，也沒有發布共用新表。
- 專案 scratch 建置過程另有 astra-wave3-20261218-a，檢查程式原以位置索引誤比對空頭欄位，已標 abandoned，改用欄名重跑 b。只讀上面兩個 complete。
- 固定 PR17 普通股參考清單，不具歷史逐日上市身分保證。由 adjusted-daily-v1 的 2026-12-17-20261217T123103Z，以 reference_factor_adjusted、as_of=2026-10-12 與 PR17 日曆重建。使用固定截止還原基準，並非取得每一天當時實際發布的歷史快照。價格規則只用截至該日的序列，截斷驗證使用同一還原基準。每日資格採 daily_qualification，要連續 60 個有效日、當日量為正、前 20 日原價成交金額均值達 100 萬元。成交量僅作原母體資格。資料缺口重置，每次 ATR14 需重新暖機。資格判定與指標暖機分開。
- 每列的 raw、qualified、unknown_eligible（每日表）、cooled、stocks 是原始成立日、合格成立日、合格而訊號未知日、合格冷卻後事件、事件檔數。20 個交易日內不重複，索引差 21 可再計。100 次、30 檔只代表有研究量，不是統計顯著或選股通過。
- 診斷檔留在本機 .tmp。收據的 Git 來源是獨立工作樹 codex/price-area-study，依賴基底 29f6773a，程式本身是未入 Git 的實驗稿，檔案時間與大小是資訊紀錄。收據未聲稱程式已封存。正式採用前應另行版本化與審查。本次另存證據程式，未修改舊收據。

## 欄位與比較方式

| 欄位 | 用法 |
|---|---|
| quality、eligible、eligibility_reason | 價格有效、當天交易資格、原因。價格有缺時不跨段。 |
| base_line、large、medium、small、residual、atr | EMA128、三組差除以 ATR14、收盤減 EMA2 的價格差、ATR14。前三個差依序為 E32−E128、E8−E32、E2−E8。residual 保持價格單位。 |
| pos60、pos250、pos500、z60 | 收盤在當期高低內的位置、距 SMA60 的 ATR 格數。歷史不足留空。 |
| sma20、ema20、dual_up、next_up、next_down | 當日雙線、兩線皆上揚、下一有效收盤使兩線同升／同降的嚴格界線。 |
| w_all、m_all | 首次收盤穿過頸線，雙腳至少 1 格、相對差 ≤20%。前綴 w／m 對應雙底／雙頂。日期欄 prior、left、neck、right 均早於當日，另有左右腳價格、line、depth、gap。 |
| w_mid、w_up、w_down、w_flat | 至少 2 格，及它在大差順向／逆向／中性背景下的交集。m 鏡射時 up 表示順向下跌，down 表示逆向上漲。未知背景不分組。 |
| w_short_both、w_three | 至少 2 格且中小差均順向，後者加上大差逆向。m 同理。 |
| w_inner、w_outer_inner | 右側有較小同向形狀且早於外層過線，後者另要求大差逆向。內層不要求 J。 |
| w_J、w_J1～3 | 載入時由原始事件合併。w_J 為三段推進旗標，J1～3 在非事件日無值。分組摘要 w_mid_J 等是查詢交集名稱，使用 signal(d, "w_mid", "w_J")。 |
| w_coda、m_coda、higher | Opus 實體兩格波基準，使用相同 Size 更新，從 ATR14 有效後起步。higher 看最後兩個確認高點及低點是否都墊高。當天只知構造時才反映。 |
| pullback、pullback_higher | 大差 >1、中差 <0、小差從非正轉正。後者要求兩高兩低已墊高。 |
| flat、held_flat、base | 價格跨度決定長度的 v2 橫向、同時低區停留、再要求大差 <−1 且 pos60 ≤0.25。base 僅為跌勢低位整理。參見 舊價帶規格（本機 `shape_plan.md`）。 |
| low_floor、low_ceiling、low_reference、low_invalidation | 當下活躍低帶及回訪時已知上緣，失效線為候選低點實體中心減該日 ATR14。多帶共存先取最近已停留、再取回訪、最後取新離開。 |
| break_range、break_flat、failed_range | 收過昨天區間上緣、另要求昨天已橫盤、盤中越過而收盤沒越過。 |
| w_reclaim、w_confirmed、m_reclaim、m_confirmed | 這四個旗標是獨立的 2B 代理，前綴只代表方向。另有 A/B/C、首次收回及 C 確認日期。5/3 視窗，沒有替 #177 的 2B 網格選參數。 |

## 復算與風險

新的 run ID 不可覆蓋舊檔。以下在本機原始任務工作樹上用同一環境執行。沒有跨日鎖住共用 generation，若已輪替移除，現有收據和輸出仍可用。重算需明載新的 generation，另存結果。不要直接將新的同名定義混入舊 run。

```powershell
$env:PYTHONPATH = (git rev-parse --show-toplevel)
$py = Join-Path $env:PYTHONPATH '.venv/Scripts/python.exe'
Set-Location -LiteralPath (Join-Path $env:PYTHONPATH 'tasks/20261105-pattern-stops-high-multiples/evidence/astra-waves')
& $py -B -X utf8 wave3_verify.py
& $py -B -X utf8 wave3_history.py build --run astra-wave3-repeat01 --generation 2026-12-17-20261217T123103Z
& $py -B -X utf8 wave5_history.py --run astra-wave5-repeat01 --parent (Join-Path $env:STOCK_RESEARCH_SHARED_ROOT 'scratch/20261105-pattern-stops-high-multiples/astra-wave3-repeat01')
```

兩個行情腳本都會先檢查 producer 閒置。全市場同一時間只跑一項。第一個 build 會先做 20 檔 1/2/4 程序、逐值一致、少一天重算及 Parquet 檢查，再按實測選工數。這次扣除啟動的 20 檔耗時 2.46 / 1.45 / 0.96 秒，4 工啟動 1.51 秒，限制 4 個在途，記憶體規劃上限 8 GiB，並非 OS 硬限制。第一段全量串流 194.3 秒，第二段 116.7 秒。第二段 20 檔串行 0.073 秒，多工含啟動需 1.6 秒以上，故只用串行。資源紀錄是行程累計峰值和作業系統 I/O，詳見量測檔。每日增量維護沒有實作，現在是整段重建，不可宣稱已能接每日排程。

合成題程式為 wave3_questions.py、wave3_eval.py、wave4_speed.py、wave5_exam.py。外部複核 wave5_check.py 參數是舊快取根目錄（含 mahdi 及 klines），只讀舊快取，不下載。該暫存快取可能失效，不能保證可長期重算。wave5_null.py 是額外 99 組鏡射檢查。評分方案見 wave3_plan.md、wave3_context_plan.md、wave4_plan.md、wave5_plan.md、wave5_market_plan.md、wave5_null_plan.md。

**留給正式研究的界線**　沿用 [原 mission](../../mission.md)。這是 WP0 可用的價格條件和覆蓋研究。既有 [#177](https://github.com/TaiwanCCyoyo/stock-research/pull/177) 與 [#185](https://github.com/TaiwanCCyoyo/stock-research/pull/185) 保持原樣，不把新變數默認併入已登記比較。若後續採用自動評分來取代原流程的人工確認，需要在正式研究規則明文處理。未經登記不直接看事後標籤，不用這些圖改寫原起算日。開始正式 WP1／WP2 前先按原研究完成前置、凍結比較及 wp2-registration.json，然後做原本的對齊檢查。
