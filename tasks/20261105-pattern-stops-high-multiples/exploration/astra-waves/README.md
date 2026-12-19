# 日線波段探索存檔｜第五至七代

這是 WP0 探索紀錄，未形成正式研究結果。沒有讀取任何事件事後漲跌、獲利或倍數標籤。第六代曾在下一段結束後核對**無方向反向波幅**，只用來評分估計尺度，不能把核對結果回填成起點資訊。合成題的真值只供測試。原 [mission](../../mission.md)、定義卡與評估規則不變。

| 問題 | 紀錄 | 使用方式 |
|---|---|---|
| 去掉最大單日動作後，三段推進還在嗎？ | [第五代](WAVE_FINDINGS.md) | [J 與原事件](OPUS_WAVE_HANDOFF.md) |
| 每檔股票自選波幅與平滑長度有沒有更準？ | [第六代](WAVE6_RESULTS.md) | [尺度與確認日](OPUS_WAVE6_HANDOFF.md) |
| 根據當下階段切換函數，能改善跟價嗎？ | [第七代](WAVE7_RESULTS.md) | [每日狀態](OPUS_WAVE7_HANDOFF.md) |

[證據程式](../../evidence/astra-waves/) 包含第五代依賴的早期步驟。原收據指向探索當時的環境，這次只整理位置、格式、型別與讀取入口，不回溯認證程式版本。研究計畫的索引由後續 PR 處理。沒有複製正式偵測器。

從專案根目錄使用 PowerShell。下列合成檢查不需要行情。評分程式會把診斷 JSON 放在程式旁，僅留本機。

```powershell
$env:PYTHONPATH = (git rev-parse --show-toplevel)
$py = Join-Path $env:PYTHONPATH '.venv/Scripts/python.exe'
$lab = Join-Path $env:PYTHONPATH 'tasks/20261105-pattern-stops-high-multiples/evidence/astra-waves'
& $py -B -X utf8 (Join-Path $lab 'wave5_exam.py')
& $py -B -X utf8 (Join-Path $lab 'wave6_checks.py')
& $py -B -X utf8 (Join-Path $lab 'wave7_checks.py')
```

歷史讀取器依專案設定在共用根目錄的 `scratch/20261105-pattern-stops-high-multiples/` 尋找交接文件列出的 run。需要原檔與完整收據，單獨簽出程式無法重現行情。本機舊資料、互動頁、圖片與壓縮檔未納入。原方法規格放在本目錄。舊例核對另需 `shape_evidence.json`，外部資料複核需原快取及 `wave3_eval.py --external` 產生的 `wave3_external.json`。建置用的量測檔由同名 probe 或 clock 程式產生。此存檔不啟動建置或更新任何資料。
