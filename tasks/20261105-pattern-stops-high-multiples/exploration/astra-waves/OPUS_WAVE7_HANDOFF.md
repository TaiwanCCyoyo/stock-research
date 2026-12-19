# 給 Opus｜第七代日線階段與函數切換

2026-12-18 · [結論與數學](WAVE7_RESULTS.md) · 六張圖逐日重播（本機 `wave7_lab.html`） · [第六代](OPUS_WAVE6_HANDOFF.md)

**建議先當作既有事件的背景。** 固定第五代 W/M/2B/J 與第六代確認日，在同一批事件比較有無短況、再加中期方向，舊區間證據獨立保留。7B 比 EMA3 更貼近新合成題的中心，但只有短況也幾乎一樣好，7B 的主轉折誤報又多於原基準。不要用新線改寫原事件或拿未定向當打底。未執行投資回測，未開正式研究或修改卡片、PR。若接收益評估，先按原 mission 完成相應登記與授權。

## 直接使用本機資料

從本專案任一目錄啟動 PowerShell。以下指令不啟動市場回測。日表在專案 scratch（`astra-wave7-stage-20261218-a`），含 daily.parquet、report.json、run.json 和 run-receipt.json。讀取器會核對完整收據，批量請開一次後循環，不要每檔重新建構。

```powershell
$env:PYTHONPATH = (git rev-parse --show-toplevel)
$py = Join-Path $env:PYTHONPATH '.venv/Scripts/python.exe'
Set-Location -LiteralPath (Join-Path $env:PYTHONPATH 'tasks/20261105-pattern-stops-high-multiples/evidence/astra-waves')
& $py -B -X utf8 wave7_read.py --code 4506 --until 2011-08-29
& $py -B -X utf8 wave7_read.py --audit
```


```python
from wave7_read import Seventh
from wave_reader import Archive

with Seventh() as s, Archive(motion=False) as a:
    for code in s.codes:
        d = s.context(a, code, until="2026-10-12")
        known = d.eligible & d.trend.notna()
        down_in_box = known & d.flat.eq(1) & d.trend.eq(-1)
        rebound = known & d.stage.eq(-4)
        # Keep the original event calendar and left-join by Code and Date.
        # Missing history stays unknown. Apply known before counting.
```

只要新欄位用 s.stock(code, until=...)。需原區間、墊高與位置時用上例的 context。未知方向為空值。舊欄 flat、held_flat、higher、break_flat、failed_range 的 −1 表示未知，判真用 eq(1)。新欄位的 −1 可代表下行，不能沿用舊欄的語意。兩代以上述方法合併會核對世代、日期、ATR 與資格。原 fifth J 若有需要，另沿用 Archive() 開啟 motion 後讀取 stock，別改 J 的起算與缺值規則。

## 欄位

每檔一個 row group，以 Date 作索引，包含未上市與無資格日。當日收盤才可得。連續 64 根有效正收盤與正 ATR 後可判斷，缺價或 ATR 失效重新起算。資格只用來篩統計，狀態沿所有連續有效價格演進。quality、eligible、atr 沿用舊表。

| 欄名 | 意義 |
|---|---|
| background、trend、short | 39、15、9 根觀察，−1 下、0 未定、+1 上。僅 trend 有進入維持機制。 |
| far、move、near | 各層末塊與首塊的中位數差，以當日 ATR 為單位。有位移仍可能未定向。 |
| stage | 0 未定且短況未定。±1 中期未定，正負表示短況。±2 中短同向。±3 中期有方向、短況未定。±4 反向動作。後三種正負號均表示中期，故 −4 是下行中反彈，+4 是上行中回落。 |
| age、position、shock、instant | 中期同狀態天數含今日、64 根收盤位置、當天相對昨 ATR 超過兩格的跳動、未經維持條件的中期方向。 |
| route、level、linear、quick、line | 7A 的選擇碼 0 修剪均價、1 局部直線、2 三根中位數。line 是選中者。 |
| ratio、gain、drift、estimate | 7B 的四步對一步移動比、今日吸收偏差的比例、保留的速度（元）、收盤後估計。首日以三根中位數起算，首日 gain 與 drift 未參與遞推。 |
| neutral、ema3、sma9 | 只看移動比和跳動保護、固定 EMA3、後向九根均價。sma9 未回填到中心。 |
| context 附加 | pos60、pos250 用高低價含影線。flat 為原橫盤，held_flat 是低區停留兼橫盤，higher 為原兩高兩低墊高，break_flat 是收盤越過前橫盤上緣，failed_range 是盤中越過前區間上緣而收盤未站上，small 為既有小尺度均線差。 |

## 核對與重現

- 日表摘要（`astra-wave7-stage-20261218-a/report.json`） 記錄原始計數與效能。原始來源（`astra-wave3-20261218-b`） 與第六代相同。固定 PR17 名單 1,942 檔 × 4,110 個交易日，2010-01-04 至 2026-10-12。reference_factor_adjusted，世代 2026-12-17-20261217T123103Z。[從封存值還原的方法](wave6_input.md) 保證早期還原值在已知後才進入訊號。此為固定參考名單和截止日調整價，無逐日原始公告快照保證。
- --audit 全讀 7,981,620 列，核對暖機、缺值、階段、選線與總數。原合格日 5,145,358，當中 5,074,267 日能判斷，覆蓋 98.62%，涉及 1,924 檔。下行 1,055,384，未定 2,974,716，上行 1,044,167。連續兩日合格且可判斷共 5,056,986 對，中期方向改變 396,973 對，1,909 檔至少一次；7A 切線 1,305,959 對，1,919 檔至少一次。這些是分布統計，不代表正確率。
- 144 次合成前綴與 186 次真股前綴完全相同。另測缺值、突刺、平價、單向、價格倍乘與鏡像。wave7_context.py 全表核對舊區間和新狀態。wave7_checks.py 在合成資料自檢。wave7_eval.py、wave7b_eval.py 為兩輪評分，wave7_ablation.py 只作事後診斷。未看真股結果或交易勝率。
- wave7b_probe.py 先在代表 20 檔比較單工、2 工與 4 工，輸出逐值相同，排除啟動約 0.48、0.48、0.45 秒。多工啟動約 3.3 至 3.6 秒。選單工一次一檔、規劃 4 GiB。原排程另在進行，先量得主機 CPU 17%、20 邏輯處理器、可用記憶體約 32 GiB。此處只讀封存結果，單工日表計算與寫入 116.7 秒，未改動其他程序或讀取前瞻紀錄。詳細記憶體、序列化、I/O 與時序在 wave7b_probe.json 和 report。記憶體為量測與預算，非 OS 限制。
- 原收據的 ffd792b6 只識別專案依賴底版，並未固定當時的實驗程式。重建日表須在排程可用時執行 wave7_daily.py --run 新識別碼，另用 Seventh(folder=新資料夾) 指向新結果，不覆寫舊表。完整日表和已封存原表需由本機專案路徑讀取。
