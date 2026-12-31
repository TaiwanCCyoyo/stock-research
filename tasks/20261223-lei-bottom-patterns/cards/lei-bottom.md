# 卡片：老雷底部 2B 與 W 底的事件、配對、結果與判定（`lei-bottom.v1`）

- 卡片版本：v1（2026-12-23）。這是 [mission](../mission.md) 的 WP0：把 V1–V7 寫成程式。**規則以 mission 為準**；這張卡只寫對應表，和 mission 沒寫、程式碰到才要決定的細節（第 3 節）。
- 測試只用合成資料，沒有讀任何市場價格、事件數或漲跌。
- 2026-12-26 補上 mission v1.1 的 D1 與條件未知門檻（3.15、3.16），見[定義鎖定](two-b-definition-lock.md)。當時看過 WP1 的筆數與未知率，沒有讀任何漲跌。
- 第 3 節都是代理預設：WP2 讀結果前可以經審查修改，之後一律不改。
- 撰寫者：Coda 研究老雷底部型態的分身。

## 1. 對應表

| mission                      | 程式                                                                                                                                         | 讀不讀 t0 以後 |
| ---------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- | -------------- |
| V1 狀態、事件、120 日冷卻    | `lei_bottom_v1.merge_states`、`select_events`；一檔的列 `lei_bottom_counts_v1.stock_rows`                                                    | 否             |
| V2 配對變數、同日排名、對照  | `covariates`、`percentile_ranks`、`proven_none`、`choose_controls`；全部股票一起配 `lei_bottom_counts_v1.add_ranks`、`match`                 | 否             |
| V2 可比                      | `standardized_differences`、`comparability`                                                                                                  | 否             |
| V6 I 族條件                  | `condition_support`；頭上有壓力、電子、大盤沿用 `ma_bull_terrain_v1`                                                                         | 否             |
| V6 D1 的狀態、事件、配對與筆數 | `two_b_source.scan_leg_only`、`lei_bottom_leg_only_v1` | 否 |
| V5 條件未知率                | `lei_bottom_outcomes_v1.condition_gates` | 否 |
| V6 D1 的描述                 | `lei_bottom_scoring_v1.describe_only` | **是** |
| D1 計數、WP2 開跑前：定義鎖定已合併 | `lei_bottom_run_v1.locked_evidence` | 否 |
| WP2 的順序與完整清單 | `lei_bottom_wp2_v1`：`combine`、`prior_gates`、`wanted_days`、`pretend` | 否 |
| WP2 貼標籤、打分、合併 | `lei_bottom_wp2_v1`：`stock_outcomes`、`score_all`、`assemble` | **是** |
| 第一步已 commit、查證紀錄的內容 | `lei_bottom_run_v1.require_committed`、`independence_link` | 否 |
| WP1 要報的計數               | `lei_bottom_counts_v1.summarize`                                                                                                             | 否             |
| 生效條件（WP1 開跑前三件事） | `lei_bottom_run_v1.registration_evidence`                                                                                                    | 否             |
| V0 第二道門                  | `lei_bottom_run_v1.open_outcomes` 核對合併紀錄、曝光事件、六個檔與 hold 後給 `OutcomePermit`（3.17）；`lei_bottom_outcomes_v1.label_stock` 沒有它就拒絕執行                    | **是**         |
| V0 第一步只出未知率          | `lei_bottom_outcomes_v1.first_step`、`may_compare`、`lei_bottom_scoring_v1.unknown_gate` | **是**         |
| V3 主結果                    | `lei_bottom_v1.race`                                                                                                                         | **是**         |
| V3、V4、V5 估計與判定        | `lei_bottom_scoring_v1`：`Sample`、`weights`、`raw_shares`、`evaluate`、`judge`、`headline`、`main_pair_sensitivities`、`adjusted_difference` | **是**         |
| V6 分組差                    | `interaction`、`judge_interactions`                                                                                                          | **是**         |
| V7 失效與單筆                | `first_failure`、`trade`、`summarize_trades`                                                                                                 | **是**         |

WP1 只能用「否」的函式。WP2 的執行程式是 [`wp2_run.py`](../wp2_run.py)，步驟見 [wp2-runbook.md](../wp2-runbook.md)。

從 `ma-bull-terrain.v1`（#212、#215）沿用：有效日 `prepared_valid`、停牌與缺價 `day_status`、`flag_r`、`market_up`、`electronics`、`label_outcome`、`interval_and_p`、`holm`、世代鎖定與續跑。它的邏輯迴歸和均線事件用不到。`ma_bull_terrain_run_v1` 只多了 `holder` 等參數，預設值不變。

## 2. mission V10 的必測項目在哪裡

| 項目     | 測試（`scripts/tests/`）                                                                                                                       |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| 結果     | `test_lei_bottom_v1.py::test_the_first_line_or_the_first_missing_day_decides`、`test_a_lower_line_at_or_below_zero_…`                          |
| 事件     | `test_cooldown_needs_more_than_120_…`、`test_w_is_true_when_either_…`；`test_lei_bottom_counts_v1.py::test_both_w_columns_…`                   |
| 對照     | `test_controls_are_the_same_day_…`、`test_equal_distances_…`、`test_the_caliper_edge_…`、`test_a_changed_future_…`、`test_same_stock_controls_…` |
| 估計     | `test_every_number_of_the_hand_example`、`test_no_effect_is_rarely_called_…`、`test_a_bootstrap_round_…`                                        |
| 未知率   | `test_the_unknown_gate_keeps_the_original_weights_…`、`test_dropping_or_reweighting_…`、`test_repeated_true_days_…` |
| 頭條     | `test_more_of_the_decided_can_mean_fewer_of_all`（30／10／60 對 40／40／20）、`test_overall_shapes`、`test_wording_follows_…`、`test_a_flip_needs_an_answer_on_both_sides` 起四個（v1.2）                   |
| 可比     | `test_a_flat_input_…`、`test_comparability_edges`                                                                                              |
| WP2 執行 | `test_lei_bottom_wp2_v1.py` 全部（清單完整、門檻先於結果、查證紀錄、從 exposure 到結果檔） |
| D1、條件未知 | `test_lei_bottom_leg_only_v1.py` 全部（v1.1 補上，不在原本的必測清單） |
| 分組     | `test_the_interaction_tests_…`、`test_eight_differences_share_one_holm_family`                                                                 |
| 判定     | `test_each_verdict`、`test_an_undeterminable_item_keeps_its_place_in_holm`                                                                     |
| 執行順序 | `test_wp1_starts_only_with_…`、`test_lei_bottom_leg_only_v1.py::test_a_committed_exposure_opens_nothing_before_the_last_merge`、`test_labels_stay_closed_without_a_permit`、`test_a_closed_comparison_computes_nothing_…`、`test_one_main_comparison_over_the_limit_…` |

## 3. 程式才碰到的細節（代理預設）

- **3.1 有效日只有一張表。** 還原價的收盤可能因為四捨五入比最高價多一點點（相對 1e-9 以內），研究的有效日容許，偵測器自己的檢查不容許。程式把那天的最高或最低價放寬到開盤或收盤，兩邊的有效日就相同；放寬幾列會計數（`widened_high_low`）。兩邊仍不同就停止。
- **3.2 S8 的「沒有訊號」也要能證明。** t0−20..t0 這 21 天，B 和 W 每天都要是已證明的 0；有一天未知就不能當 S8 的對照。
- **3.3 對照側的未知率。** 形狀：當天 B、W（A 族再加該欄）任一個未知的合格股票日 ÷ 全部合格股票日。配對變數、產業、ATR：已證明沒有訊號的合格股票日裡，缺任何一項的比例。兩者都算整個樣本期，不只算有事件的日子。事件側的配對變數用冷卻後的事件（mission V5）。
- **3.4 配不到的比例。** 分母是有進到配對那一步的事件（ATR、配對變數、產業都已知），不含先前就排除的。
- **3.5 標準差。** 可比檢查用事件的母體標準差（除以 n）。
- **3.6 S3 遇到再也沒有價格。** 跳過缺價之後一直沒碰到線，記未決，包括中途下市的。
- **3.7 S4 的 10% 門檻**看原本的未知率。S4 自己丟掉的是「窗口不完整」，那是它的設計，不算未知。
- **3.8 重抽的區塊。** 主做法固定 2011..2026 共 16 塊；S11 是 31 個半年（到 2026 上半年）。股票是該項比較的事件和對照出現過的全部股票，包括後來因未知被拿掉的。每一項比較都從同一個種子開始。
- **3.9 S7 的年份。** 最低樣本用對照自己那天的年份；前後段和重抽跟著事件。
- **3.10 到達天數**的分位數用原始權重；**超額的區間**重抽事件的股票與年份。
- **3.11 0050 沒有有效開盤的單筆**記 `not_comparable`，仍列入淨報酬，不列入超額。

- **3.12 關掉的比較什麼都不算。** 未知超過 10% 或不可比的項目，在讀任何結果之前就回一筆占位：`p = 1`、`closed` 寫原因，沒有估計、區間，也沒有先漲與先跌的筆數。主比較關掉時，S1–S6、S9、S11 一起關；I 族任一格關掉，那一項就關掉。
- **3.13 0 筆也出報表。** 某一種比較一筆事件都沒有時，照樣列出 0、`not_comparable`、筆數不足；沒有分母的比例記空值，不算通過，也不算「超過 10%」。
- **3.14 續跑**：一檔要兩個檔（`<code>.parquet`、`<code>.events.parquet`）都在，而且完成紀錄帶著同一個身份，才算做完。檔案先寫暫存檔再改名，所以存在就是完整的；不另記中間檔的 SHA-256（專案規則是只雜湊最終結果）。
- **3.15 D1 用 WP1 存好的逐日表。** 只重掃 2B；掃出來的主版本要和逐日表的 `B` 每一天都相同，P1 重配的結果也要和 WP1 的 `pairs.parquet` 逐值相同，否則停止。D1 的事件編號接在 WP1 之後，兩份表可以一起讀。
- **3.16 條件未知率讀 WP1 的 `events.parquet`。** 分母是該型態的全部列，包括後來因配對變數未知或配不到而排除的；`interaction` 要傳入這一項的答案，漏傳會直接報錯。關閉原因寫 `condition_unknown_over_limit`。
- **3.17 許可只有一個入口，而且自己查。** `open_outcomes` 不靠手冊，也不靠呼叫的人先檢查過什麼。它自己確認：定義鎖定、`wp2_run.py`、WP1 收據、2B 形狀診斷、D1 收據都在 `origin/main`，也在目前的 commit 裡，而且這個分支沒有改過它們和 `research_core`；exposure 已 commit；WP1 和 D1 各三個檔的 SHA-256 等於**合併的收據**所記的；世代還 hold 著。`wp2_run.py` 或 D1 收據還沒合併時，exposure 寫好了也拿不到許可。
- **3.18 D1 關掉時給什麼。** D1 計數就已低於最低樣本，WP2 不讀它的結果，只寫 `below_minimum`。計數時夠、拿掉未知之後才不夠的，另列最低樣本的檢查，但不列先漲、先跌的筆數，只說有沒有各到 50；四類比例和差距都不給。
- **3.19 D1 計數核對 WP1 的逐日表**：scratch 存的定義、世代、commit、截止日、母體和產業對照雜湊，全部要等於 WP1 的紀錄。
- **3.20 WP2 先核對是不是同一份資料。** 每一檔從同一世代重算 ATR14，和 WP1、D1 存的每一個股票日逐值相同才貼標籤，否則停止。
- **3.21 計數關掉的不貼標籤。** 未知過高、不可比、筆數不足（兩側都看；I 族看四格）、I 族條件未知超過 10%，這四種在貼標籤前就用 WP1、D1 的計數和 `events.parquet` 判定。關掉的配對先從表裡拿掉：不貼標籤、不進第一步，只留 `p = 1` 的占位和全部原因。和主比較共用配對的 I 項（電子、大盤多頭）關掉時，主配對照留。事件列全部保留，因為條件未知率的分母是冷卻後的全部事件。
    - P1 或 P2 本身有任何一個 `stop_before_wp2` 旗標不是 `false`，或重看計數後有任何一條不過，整個程式在讀價格前就停（V2、V4、V5）。
    - 照 WP1 的真實計數，會關掉的剛好四項：A3、S8 × P2、頭上有壓力 × P1（不可比，也不足筆數）、大盤多頭 × P1。
- **3.22 失效與單筆用 P1、P2 配到對照的事件**，和主結果的事件側是同一批。配不到的不進主比較，也不進 V7。
- **3.23 關掉的主比較也不描述。** P1 或 P2 因未知或不可比關掉時，它的到達天數、後續報酬、失效與單筆都不報，只報第一步的分母與未知率。
- **3.24 頭條旁的兩種警告**（mission V5，v1.2）。`headline` 的 `warnings` 不管頭條是哪一種都會列：`flip` 附主結果和那一項的判定、筆數、Δ、區間、p；`undeterminable` 附原因（未知超過 10%、不可比、筆數不足、區間無法可靠估計、估計算不出來）。有正面句子時，句尾只加**自己那一種型態**的警告。主比較判定不了時只列那一筆，敏感度不能代替它。
- **3.25 查證紀錄看內容。** 解鎖另一種型態時，除了連結，還核對紀錄寫的世代、第一步的 SHA-256、超過與沒超過的是哪一個、原因、四個共同來源各查了什麼，而且紀錄要已合併。
- **3.26 試跑的打分用亂數假結果。** `pretend` 用真的事件與配對、亂數的結果，不讀價格，只用來確認跑得完與估時間。
- **3.27 試跑沒過，全市場跑不了。** `probe` 每一步都過了才寫 `probe_passed.json`。`first-step` 在讀任何價格之前核對它：世代、六個檔的 SHA-256、審過的執行程式 commit、`research_core` 的內容、20 檔、1 與 4 個 worker 逐值相同、每一項比較都試算過。缺少或不是同一版就停。

## 4. 一種型態未知超過 10% 時（已定案）

審查時定案採「先停、查明、只解鎖無關的另一種」（[Jean 審查](https://github.com/TaiwanCCyoyo/stock-research/pull/220#issuecomment-7962964172)，規則寫在 mission V5）。反例：底部 2B 事件側未知 12%，W 底兩側都 3%。

| 時點                   | 底部 2B（P1）                     | W 底（P2）               |
| ---------------------- | --------------------------------- | ------------------------ |
| 第一步剛算完           | 不算差距                          | 也不算，等查明           |
| 查證紀錄經審查同意無關 | 判定不了，p = 1；敏感度也不算     | 照算，Holm 仍是 2 項     |
| 原因是兩者共同的       | 判定不了                          | 不解鎖，回報             |

程式是 `lei_bottom_outcomes_v1.may_compare(step, name, independence_record)`：`independence_record` 要是本專案 PR 或 issue 的留言連結，沒有就一律不開。A 族與 O20 只看自己的門檻；OMA 用主比較的配對，跟著主比較。WP2 的執行程式先問它，再呼叫 `evaluate`；連結來自 3.25 核對過的紀錄。
