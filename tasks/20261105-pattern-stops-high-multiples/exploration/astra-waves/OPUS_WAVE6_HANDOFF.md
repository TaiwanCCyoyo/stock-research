# 給 Opus ｜ 第六代可選的波幅與時間欄位

2026-12-18　·　[數學、限制與檢驗結果](WAVE6_RESULTS.md)　·　互動個股查詢（本機 `wave6_lab.html`）　·　[原第五代交接](OPUS_WAVE_HANDOFF.md)

**保持第五代起算日、W/M/2B 及 J 原狀。** 新版已可選讀，沒有替換既有規則的證據。固定三格只是反向幅度的參考，固定九根平滑、兩格反轉是合成主波的對照。第六代不改原研究列、定義卡或 PR。沒有回測命令。另有 分價量地形草稿（本機 `EXTRA_VOLUME_TERRAIN.md`），不進此模型，沒有為該構想運算行情。

## 直接讀

在此機 PowerShell 中以原資料夾執行。讀取器會先核對兩組結果收據，再用股票代號取得當時可用資料。所有正式運算仍照原 mission。

```powershell
$env:PYTHONPATH = (git rev-parse --show-toplevel)
$py = Join-Path $env:PYTHONPATH '.venv/Scripts/python.exe'
Set-Location -LiteralPath (Join-Path $env:PYTHONPATH 'tasks/20261105-pattern-stops-high-multiples/evidence/astra-waves')
& $py -B -X utf8 wave6_read.py --code 4506 --until 2011-08-29
& $py -B -X utf8 wave6_read.py --code 6719 --until 2023-03-01
& $py -B -X utf8 wave6_read.py --audit
```

```python
from wave6_read import Sixth

with Sixth() as run:
    for code in run.codes:
        daily, turns, sparse = run.stock(code, until="2026-10-12")
        # Clock is the confirmed date, never the fitted center.
        adaptive = turns[turns.method.eq("adaptive")]
        known_high = daily.index.isin(adaptive.loc[adaptive.side.eq(1), "confirmed_at"])
        known_low = daily.index.isin(adaptive.loc[adaptive.side.eq(-1), "confirmed_at"])
        # Apply an explicit known-history mask before treating non-events as negatives.
        available = daily.eligible & daily.q64.notna() & daily.q4.gt(0) & daily.half_width.gt(0)
```

若一天剛好能確認多個先前中心，原始長表保留每筆。上例的布林列只回答該日是否曾確認該方向。原始日曆仍保留未上市、缺值與不具交易資格的日子。未滿歷史不等於「沒有型態」。收盤後才知道的資料不能用來模擬同一日收盤前的決策。不要把未實現的成交時間、股價報酬或估計延遲補回極值日。

## 檔案與契約

| 位置 | 內容 |
|---|---|
| 日狀態與轉折（`astra-wave6-daily-20261218-a`） | daily.parquet 每檔一個 row group，7,981,620 列。turns.parquet 含三個方法的 416,898 筆未篩資格確認。 |
| 6A 量尺檢查（`astra-wave6-20261218-a`） | scales.parquet 是每 16 日鎖定的起點尺度。calibration_only.parquet 有晚 16 步才知道的實際無方向幅度，**只能用於校準評分，禁止按 origin 匯入交易特徵**。 |
| 6C 同類參考（`astra-wave6-peers-20261218-a`） | peers.parquet 每 16 日一列，使用更早已完成的同類區段。含起點的狀態、樣本數及調整倍率。 |
| 6D 歷史記憶（`astra-wave6-memory-20261218-a`） | profiles.parquet 265,476 列，1,864 檔。讀取器會移除錯置記憶對照，沒有終點標籤。 |

四個資料夾各有 report.json 與 run-receipt.json，保留為 complete 的專案 scratch，沒有發布到共用 derived 家族。來源為第五代 astra-wave3-20261218-b，世代 2026-12-17-20261217T123103Z，reference_factor_adjusted、截至 2026-10-12。不得因新版更新而用不同世代的價格直接替代。

### daily 的主要欄位

- Date 索引為完整 PR17 交易日。quality 是價格有效，eligible 沿用原日資格。atr 為原 ATR14。q4、q16、q64 是三個經驗倍率。small、main、large 是換成價格的有序尺度，小與大已相對主層限幅。
- half_width 是當日收盤計得的平滑半徑，完整寬度為 2w+1，−1 表示未知。halved 表示是否達到反向波幅減半，沒有達標時仍選最寬候選並把旗標記 0。typical_days 是最近五段已確認原價波的極值間隔中位數。
- raw_turn 是 6A 未平滑自選幅度事件。1 高、−1 低、0 無事件、**−2 未知**。lock 只在這類確認日有值，為極值當時鎖住的反轉門檻。不要沿用第五代「−1 未知」的語意。缺價與無尺度時重置。

### turns 與 sparse

- method 名稱 adaptive、smooth9、raw2，分別代表自選平滑與幅度、固定九根平滑加兩格、未平滑收盤兩格。這三種為了比較用相同暖機。extreme 是已知後回頭定位的中心或收盤極值。唯一可作事件日期的是 confirmed_at。side 為 1 高、−1 低。half_width 為該中心的半徑。distance 是當次使用的最終門檻。平滑轉折使用極值與比較中心各自前一日門檻中的較大者，並按中心日順序等待右側資料。
- 稀疏表 origin 只在估計當天生效，最晚為 2026-08-27，完整比較需要留有下一段 16 步。不是每日行情，不能回填到之前，也不建議跨缺值前向填滿。own 為純個股 Q。market 為全市場共用倍數。peer 是 6C 同期市場調整。peers 是 6D 固定三格乘同類修正。bias 是本股累積偏差，combined 為 peers × bias。這些都是倍數，必須乘當時 atr 才是價格幅度。n 為先前有效區段數。沒有足夠歷史就沒有列。

## 核對紀錄

- 20 檔共 59,306 個可還原價格與同世代直接讀價核對，最大相對誤差 3.67×10⁻¹⁵，Y 最大絕對差 5.01×10⁻¹³ 以內。前 20 根只在第 20 根已知後重建，最早第 30 根才消費第一個 Y16。381 次截短一致。見 [還原方法](wave6_input.md)。
- 兩套獨立出題各 192 題。504 次方法前綴比對、1,188 個縮放和鏡射事件比對，另測缺口、保持不動、平價、截面不以後來缺值篩母體。6C/6D 另遮住截斷點當期答案，與完整估計逐值相同。
- 20 檔量測的 1、2、4 程序輸出一致。6A 量尺單工約 0.034 秒，故全母體採單工。日表版 20 檔除啟動約 0.64、0.44、0.34 秒，為保留其他排程資源，採兩工、兩件在途、規劃 4 GiB，實際日表與轉折計算寫入約 97 秒。記憶體是工作集觀測，不是 OS 硬限制。詳細數字在 wave6_probe.json、wave6_clock.json 及各 report。
- --audit 實際讀回全部 1,942 檔和四個關鍵時間欄位，日表 7,981,620 列、長表 416,898 列、稀疏表 265,476 列。原價兩格、固定九根兩格、自選方法的合格確認數依序為 246,301、87,165、62,310。測試檔為 wave6_checks.py。主專案與獨立工作樹都測過讀取。
- 原收據只識別依賴基底 ffd792b6。本次保存的程式經過路徑與格式調整，不能回溯宣稱原始執行有版本保證。

## 復算備註

評分程式 wave6_blind_eval.py、wave6_time_eval.py，合成檢查 wave6_checks.py。指令從本資料夾執行，設定上述 PYTHONPATH。wave6_probe.py 直接核對指定世代，wave6_clock.py 重做 20 檔量測。歷史建置程式依序是 wave6_calibrate.py、wave6_peers.py、wave6_memory.py、wave6_daily.py，每項都要提供新的 --run，既有 run 不可覆蓋。後兩層預設依賴本次固定父 run，若完整另製一條新研究線，需在副本中同步更新父 run ID，不能默認已連到新結果。這些程式是本機試驗工具，無排程或自動發布。互動頁和展示建置器只留在原實驗目錄。
