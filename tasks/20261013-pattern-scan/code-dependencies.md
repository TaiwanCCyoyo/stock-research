# pattern_scan 程式誰還在用（2026-12-26，main `cb1b14b`）

型態掃描（PR17）留下 90 個程式檔，名字都像舊研究，其實多數還有讀者。新 session 要重用、修改或想清理之前，先看這一頁。**目前沒有要移除任何一個。**

查法：靜態 import（含函式內）、模組名字串、文件、前端與 CI 表的搜尋；沒有找到動態載入。沒有查本機 scratch 與排程。模組在 `research_core/pattern_scan_<名稱>.py`，指令在 `scripts/<名稱>.py`。

## A. 掃描以外的現行程式仍在用（12 個、2,052 行）

要改這些，先跑「誰在用」那一欄的測試。

| 模組                | 誰在用                                                                                                              |
| ------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `cohorts_v1`        | `pattern_state_v1`                                                                                                  |
| `conditions_v1`     | `momentum_only_v1`、`strength_flags_run_v1`                                                                         |
| `controls_v1`       | `momentum_forward_v1`、`momentum_only_v1`                                                                           |
| `daily_values_v1`   | `daily_conditions_v1`、`momentum_forward_v1`、`momentum_only_v1`、`strength_flags_run_v1`                           |
| `event_outcomes_v1` | 經由上下列模組間接使用                                                                                              |
| `events_v1`         | `ma_bull_terrain_v1`、`momentum_only_v1`、`pattern_stops_events_v1`                                                 |
| `flags_v1`          | `strength_flag_counts_v1`、`strength_flags_run_v1`、`strength_flags_v1`                                             |
| `groups_v1`         | `momentum_only_v1`                                                                                                  |
| `indicators_v1`     | `momentum_forward_v1`、`momentum_only_v1`、`pattern_state_v1`、`strength_flags_run_v1`                              |
| `inputs_v1`         | `lei_bottom_counts_v1`、`lei_bottom_wp2_v1`、`ma_bull_terrain_counts_v1`、`momentum_forward_v1`、`momentum_only_v1` |
| `parquet_v1`        | `check_daily_conditions`                                                                                            |
| `stock_v1`          | 經由上下列模組間接使用                                                                                              |

`scripts/pattern_state.py` 還用 PR17 那一版固定世代核對型態計算，所以 `pr17-pattern-scan` 的 hold 仍要留。

## B. 舊報告、比較頁與封存執行程式的入口（70 個、17,762 行）

| 用途                 | 入口                                                                                                                                                                       |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 重新匯出完整報告     | `scripts/export_pattern_scan_report.py` → `report_v1`，見 [web-report README](web-report/README.md)                                                                        |
| 讀彙總副本           | `transport_v1`，見[資料契約](data-contract.md)                                                                                                                             |
| 條件比較頁的資料契約 | `comparison_v1`、`rates_v1`、`projection_v1`；前端 `l1Adapter.ts` 與合成 fixture 引用，見[比較契約](l1-volume-comparison-contract-v1.md)                                   |
| 封存的執行程式       | `run_pattern_scan_remaining`、`run_pattern_scan_local_q1`、`pattern_scan`、`pattern_scan_live`、`continue_pattern_scan`、`run_l1_recovery_pilot`；共用約 50 個模組，拆不開 |

其餘 B 類模組都是上面這些入口的依賴：`analysis_v1`、`audit_v1`、`barrier_v1`、`candidate_audit_v2`、`candidate_coverage_v1`、`candidate_daily_v1`、`candidate_daily_v2`、`capacity_v2`、`capacity_v3`、`capacity_v4`、`classification_cache_v1`、`completion_v1`、`context_v1`、`continuation_v4`、`count_matrix_v1`、`cross_section_v1`、`dense_counts_v1`、`episode_coverage_v1`、`episode_run_v1`、`episode_tables_v1`、`event_conditions_v1`、`event_tables_v1`、`execution_v1`、`failure_summary_v1`、`followup_batches_v3`、`followup_summary_v1`、`followup_v1`、`git_source_v2`、`holding_v1`、`live_inputs_v2`、`local_conditions_v5`、`local_followup_v5`、`local_inputs_v5`、`local_parallel_v5`、`local_q1_v1`、`local_q4_v5`、`local_remaining_v5`、`membership_v1`、`pipeline_v1`、`preflight_v1`、`price_references_v4`、`price_retirement_v3`、`profile_observation_v3`、`profile_v1`、`q1_counts_v1`、`receipt_io_v2`、`recovery_pilot_v1`、`recovery_v1`、`reporting_v1`、`result_lifecycle_v3`、`retained_v3`、`run_v1`、`run_v2`、`selection_v1`、`shared_prices_v4`、`shared_v1`、`source_snapshot_v1`、`storage_profile_v2`、`summary_store_v1`。

## C. 一次性的歷史入口（8 個、1,781 行）

沒有其他程式 import，但仍是歷史量測的來源，保留；新工作不要從這裡接。

| 指令 → 模組                                                                                                                    | 留著的理由                                                                                           |
| ------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------- |
| `probe_pattern_scan_parallel` → `local_parallel_probe_v5`                                                                      | `results/parallel-probe-v5.zip` 的收據把這兩個檔列為來源，見[平行執行紀錄](parallel-execution-v5.md) |
| `preview_pattern_scan_features` → `feature_preview_v1`                                                                         | 2026-10-16 本機候選資料的產生方式，見[說明](feature-preview-v1.md)                                   |
| `audit_pattern_scan_candidates` → `candidate_audit_run_v4`；`audit_pattern_scan_local_candidates` → `local_candidate_audit_v5` | 候選稽核，用法見[共用執行紀錄](execution-shared-v4.md)                                               |

## 什麼時候才移除

某個入口真的拖慢 CI、擋住相依更新或造成維護問題時，一次提一個小範圍的 PR，並附上：B 的讀取測試照過、已提交的報告與結果不變。不改 pin、舊結果或 scratch。
