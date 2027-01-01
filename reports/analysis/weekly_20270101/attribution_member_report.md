# AI300 窗口盈亏归因离线复算与成员事实报告（2026-12-26 至 2027-01-01 CUTOFF）

> **摘要字数**：600 字（≤600 字限制）。时间一律北京时间 BJT（UTC+8）并附 UTC/epoch；分析机本地时区 UTC+9 不作报告时间。
> **纪律声明**：纯离线只读复算，绝不调用 QuantDinger、不连交易所、不下单、不重启进程、不修改生产代码/配置/日志/历史报告/历史脚本、不执行任何 git 写操作。

## 0. 核心结论摘要与关键数字速查

①W_all（按开仓entry_time）主账本23笔8盈15亏，净-62.7701（成本39.9858），胜率34.78%，signed=-1.5698判据NO_EDGE_OR_COST_BOUND（旧abs假PASS已废）。W_new 21笔净-62.5363，重叠2笔-0.2338对账一致。②v2起点12-26 16:00、end 01-09 16:00、readout 01-11 16:00（BJT）；CUTOFF仅过5.97/14天，V2_OOS_INTERIM（19笔净-20.9216）为INTERIM_MONITOR_NON_CONFIRMATORY：禁Holm确认结论/GO/PASS/FALSIFIED/改参。③12-26 15:52 BJT于9814ae6重启后未再重启；R-00暗门、R-04（W_new误标0）、R-05追赶（QNT净+24.2399非alpha）生效；主账本early BE关闭。④亏损发动机转为真初始止损（9笔），超时缩至2笔；赢家Top3占80.99%，平衡胜率47.07%高于实测34.78%；H4主口径mean_diff为负且正差100%单笔集中。score rho=0.0568（簇p=0.7958）不能拒零信息。四账本未平仓均0；8条陈旧K线决策data_health快照仍OK（每轮重置无持久报警），cost_state=NOT_RUN。

> **红字级口径警示**：`V2_OOS_INTERIM` = **`INTERIM_MONITOR_NON_CONFIRMATORY`**（只作 liveness/readiness 描述监控）；`W_all` / `W_new` 跨 v2 起点（12-26 16:00 BJT）或预注册锁定时刻，仅作账本对账与描述性归因；`PRE_V2_OVERLAP` 为预注册前描述性基线。全文未计算确认性 H1/H4/H5 Holm p_adj，未宣布任何 GO/PASS/FALSIFIED。

| 指标 | 数值 | 键路径（A-JSON / C-JSON） |
| --- | --- | --- |
| W_all 平仓笔数 / 盈亏平 | 23（8/15/0） | A-JSON `section2_ledger_closure_and_overall.windows_stats.W_all.n` |
| W_all 胜率 / PF / payoff | 34.78% / 0.5998 / 1.124665 | A-JSON `section2_ledger_closure_and_overall.windows_stats.W_all.win_rate` |
| W_all 毛盈亏 / 双边成本 / 净额 | -22.7842 / 39.9858 / **-62.7701** | A-JSON `section2_ledger_closure_and_overall.windows_stats.W_all.net` |
| W_all 单笔均值 95% 块自举 CI | [-8.5204, 2.8184]（n_blocks=19） | A-JSON `section2_ledger_closure_and_overall.windows_stats.W_all.bootstrap.mean_net_ci_low` |
| W_all 有符号 headroom / 判据状态 / 规则版本 | -1.5698 / NO_EDGE_OR_COST_BOUND / cost-sign-rule-v2-20261226 | A-JSON `section2_ledger_closure_and_overall.cost_headroom_v2_pure_function.W_all.book_no_funding_gate.signed_headroom` |
| W_new 笔数 / 净额 | 21 / -62.5363 | A-JSON `section2_ledger_closure_and_overall.windows_stats.W_new.net` |
| 重叠段笔数 / 净额（与上期对账） | 2 / -0.2338 | A-JSON `window.reconciliation.overlap_1226_00_to_120022.net` |
| PRE_V2_OVERLAP 笔数 / 净额（预注册前基线） | 4 / -41.8485 | A-JSON `section2_ledger_closure_and_overall.windows_stats.PRE_V2_OVERLAP.net` |
| V2_OOS_INTERIM 笔数 / 净额（非确认性） | 19 / -20.9216（INTERIM_MONITOR_NON_CONFIRMATORY） | A-JSON `prereg_v2_interim_status.V2_OOS_INTERIM_cohort_descriptive_summary.net` |
| v2 start / end / readout（epoch / BJT） | 1798272000 (2026-12-26 16:00:00) / 1799481600 (2027-01-09 16:00:00) / 1799654400 (2027-01-11 16:00:00) | A-JSON `prereg_v2_interim_status.start_ts` |
| CUTOFF（epoch / BJT / UTC） | 1798787700 / 2027-01-01 15:15:00 / 2027-01-01 07:15:00 | A-JSON `prereg_v2_interim_status.cutoff_ts` |
| CUTOFF 已过/剩余积累天数 | 5.96875 / 8.03125 天（至读数剩 10.03125 天） | A-JSON `prereg_v2_interim_status.remaining_accrual_days_at_cutoff` |
| 重启 process_start 与代码版本 | 1798271536（2026-12-26 15:52:16），commit 9814ae6（比重启早 399s） | A-JSON `section1_run_and_rules_stability.process_start_and_manifest.v2_restart_process_start.ts` |
| 保本误标修正 | 原始 INITIAL_STOP_HIT 10 → 真初始止损 9 + 重启前误标 1（W_new 误标 0） | A-JSON `section4_losses.exit_label_correction.mislabelled_be_as_initial_n`（C-JSON `w_all_exit_label_correction_summary.mislabelled_be_as_initial_n`） |
| 真初始止损发动机 vs 成本超时发动机净额 | 9 笔 / -149.0861 vs 2 笔 / -6.7501 | A-JSON `section4_losses.loss_engines_summary.engine_A_true_initial_stop.net` |
| 赢家 Top1 / Top3 占比与平衡胜率缺口 | Top1 33.89% / Top3 80.99%；平衡胜率 47.07% > 实测 34.78%（差 12.28pp） | A-JSON `section3_winners.concentration.breakeven_win_rate` |
| score vs 净额 rho / 簇置换 p / 簇 CI | 0.0568 / 0.7958 / [-0.267, 0.4045] | A-JSON `section5_score_information.by_window.W_all.score_vs_net_full.rho` |
| H4 early_be_1r 主口径 mean_diff / CI（描述性） | -0.4741 / [-1.3392, 0.3245] | C-JSON `counterfactual_scenarios_W_all.H4_early_be_1r__paper_stop_exact_legacy_order.mean_diff` |
| 主账本窗口 Δrealized（按 recorded_at） | -43.4185（回放-快照差 0.0） | A-JSON `section2_ledger_closure_and_overall.multi_ledger.main.realized_bridge_by_recorded_at.delta_realized_in_window_recorded_at` |
| ab_legacy realized -489.49→-490.15 差值 | -0.66376365（由 5 条独立 AB 事件解释，残差 -3.45e-14） | A-JSON `section2_ledger_closure_and_overall.ab_legacy_minus_489_to_minus_490_mystery.diff_realized_exact` |
| QNT 追赶两腿 net_full / net_pnl 合计 | 24.239934 / 25.226257（LIFECYCLE_CATCHUP_TRANSITION） | A-JSON `section7_open_positions_and_lifecycle.QNT_lifecycle.window_catchup_sum_net_pnl_full` |
| 四账本 CUTOFF 未平仓数 | main 0 / ab_legacy 0 / ab_trend_capture 0 / scout_micro 0 | A-JSON `section7_open_positions_and_lifecycle.end_of_window_open_positions_all_ledgers.main.cutoff_snapshot_open_positions_pinned` |
| 15m 全局 K 线网格 / 陈旧 kline 决策行 | 636/636；陈旧决策 8 行（0 开仓） | A-JSON `section8_data_quality_and_health.kline_grid_and_staleness.decision_rows_with_stale_kline_lag_over_20min_n` |

**本报告哈希与文件定位**（确定性复算产物，不含运行时墙钟）：
| 文件 | SHA-256 |
| --- | --- |
| A-JSON `attribution_20261226_20270101.json` | `ddb13026aba959018323b4486f00a2db34d377e8e8c2850faa1b6e46d44d73d4` |
| C-JSON `counterfactual_20261226_20270101.json` | `2d27d9f57e8a4068482e05d6ce78c304b85ec9eac7998b81a10639820091e2d7` |
| 脚本 `weekly_attribution_20270101.py` | `7a36e060caf285e25ea0567af5d80f10d9815cd04ea0be66d8329cce1bf34878` |
| 脚本 `weekly_counterfactual_20270101.py` | `5f215067f88993f0f167e569ff80e7f9ecfc1f6d762fbe6b2c3dcb45f1888114` |
| 预注册 `docs/plans/ai300_oos_prereg_v2.json` | `caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560` |

## 1. 窗口定义、CUTOFF 核实、上期对账与预注册 v2 中期边界

### 1.1 窗口与 CUTOFF

| 窗口 | BJT 区间（左闭右开） | lo epoch | hi epoch | 解释标签 |
| --- | --- | --- | --- | --- |
| W_all | [2026-12-26 00:00:00, 2027-01-01 15:15:00) BJT | 1798214400 | 1798787700 | CROSS_V2_START_DESCRIPTIVE_RECONCILIATION_ONLY |
| W_new | [2026-12-26 12:00:22, 2027-01-01 15:15:00) BJT | 1798257622 | 1798787700 | CROSS_V2_START_DESCRIPTIVE_RECONCILIATION_ONLY |
| OVERLAP_1226_PREV_CUTOFF | [2026-12-26 00:00:00, 2026-12-26 12:00:22) BJT | 1798214400 | 1798257622 | HISTORICAL_OVERLAP_DESCRIPTIVE |
| PRE_V2_OVERLAP | [2026-12-26 00:00:00, 2026-12-26 16:00:00) BJT | 1798214400 | 1798272000 | PRE_V2_DESCRIPTIVE_BASELINE_NON_OOS |
| V2_OOS_INTERIM | [2026-12-26 16:00:00, 2027-01-01 15:15:00) BJT | 1798272000 | 1798787700 | INTERIM_MONITOR_NON_CONFIRMATORY |

- CUTOFF 核实说明【日志实跑】：核查 CUTOFF 附近最新落盘：main paper_equity.json updated_at=1798787715（15:15:15 BJT）、latest_kline_timestamp=1798786800（15:00:00 BJT 开盘的那根 15m bar，收盘于 15:15:00 BJT），summary.json updated_at=1798787716（15:15:16 BJT）。故最近完整 15m K 线收盘边界为 2027-01-01 15:15:00 BJT = 07:15:00 UTC = 1798787700，写死为 CUTOFF_TS；entry_time 采用 [lo, CUTOFF) 左闭右开，K 线序列采用 kline.timestamp < CUTOFF_TS（最后一根 bar 开盘 15:00 BJT），15:00–15:15 这根刚收完的 bar 可用于持仓出场/路径评估（kline.timestamp=15:00 < CUTOFF）（CUTOFF mod900=0，恰好为 15m 网格边界）。
- 日切口径【代码事实/日志实跑】：`logs` 日目录按 **UTC 日期** 切分（12-26 00:00–08:00 BJT 的数据在 `logs/2026-12/2026-12-25/`）；`W_all` 首 8 小时已完整纳入。K 线时间锚点用 `kline.timestamp`（bar 开盘），正常 `decisions.timestamp - kline.timestamp = 910s`（收盘后 10s 处理）。

### 1.2 上期报告对账与可加性【日志实跑】

- 上期 `W_full` 重算（含端点）：n=26、净=-92.8033，与上期发布值（n=26、净=-92.8033）**完全一致**。
- 重叠段 `[12-26 00:00:00, 12:00:22) BJT`：n=2，净 **-0.2338** USDT，毛 0.0055、成本 0.2393。逐笔与上期发布净额（4 位小数舍入值）一致（下表差值 -6.2e-07 / +4.77e-05 纯为上期发布值 4 位小数舍入差）。
| position_id | 方向 | 通道 | exit_mode | 出场原因 | 本期净额 | 上期报告净额 | 差 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| UNIUSDT:1798225200:SHORT | SHORT | q1_trend_launch | trend_capture | Q4_DEFENSIVE_EXIT | -0.1739 | -0.1739 | -6.2e-07 |
| BNBUSDT:1798239600:LONG | LONG | q1_trend_launch | trend_capture | INITIAL_STOP_HIT | -0.0599 | -0.0599 | 4.771e-05 |

- 可加性精确成立：`W_all = W_new + 重叠段`，笔数 23 = 21 + 2，净额 -62.77005875 vs -62.77005875（精确浮点差 0.00e+00）。上期 `12-26 00:00` 前开仓的 24 笔（净 -92.5696）不进入本期 `W_all`。

### 1.3 预注册 v2 中期状态（`prereg_v2_interim_status`）与 `INTERIM_MONITOR_NON_CONFIRMATORY`

- 预注册版本/hash：`ai300-oos-prereg-v2-20261226`，hash=`82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730`，重算校验 match=True。
- `locked_at`：`2026-12-26T06:49:10Z`（unix `1798267750`，BJT `2026-12-26 14:49:10`，UTC `2026-12-26 06:49:10`）。
- `v2_restart_process_start_unix`：`1798271536`（BJT `2026-12-26 15:52:16`），依据文件与行号：**`logs/2026-12/2026-12-26/runtime.out.06.log:396`**（行内容：`=== AI300_DRY_RUN process_start @ 2026-12-26 07:52:16 UTC === [mode=public-binance, kline_align=ON, tf=900s]`）。全窗口扫描仅 **1 次** process_start。
- `start_ts`：规则 `start_ts = 首个满足 open_time >= max(locked_at_unix, v2_restart_process_start_unix) 的 15m bar open_time（左闭）` → 首个 open_time >= max(locked_at_unix=1798267750, v2_restart_process_start_unix=1798271536) = 1798271536 的 15m bar open_time = ceil_to_900(1798271536) = 1798272000（mod900=0）；即 **1798272000 = 2026-12-26 08:00:00 UTC = 2026-12-26 16:00:00 BJT**。
- `end_ts`：**1799481600 = 2027-01-09 08:00:00 UTC = 2027-01-09 16:00:00 BJT**；`readout_ts`：**1799654400 = 2027-01-11 08:00:00 UTC = 2027-01-11 16:00:00 BJT**。
- CUTOFF（`2027-01-01 15:15:00 BJT`）远早于 `end_ts` 与 `readout_ts`（`cutoff_far_before_end_and_readout=True`）：已过积累期 **5.96875 天（42.63%）**，剩余积累期 **8.03125 天（8 天 0 小时 45 分钟）**，距读数还剩 **10.03125 天（10 天 0 小时 45 分钟）**。
- 强制纪律（团队补充约束）：
  - 本中期只作 liveness/readiness 描述性监控，禁止运行或宣称确认性 H1/H4/H5 的 Holm p_adj 结论（本脚本完全未计算 Holm p_adj）；
  - 禁止宣布 GO / PASS / FALSIFIED（含负期望直接外推为已证伪：prereg underpowered_policy 规定 MDE/块数不达标时 verdict=UNDERPOWERED，且窗口未到期禁止提前停读）；
  - 禁止作为直接修改线上参数、切 trend_capture 或收紧止损/冷却的依据；
  - PRE_V2_OVERLAP、W_all、W_new 均跨预注册起点或含预注册前数据，仅作账本对账与描述性归因。
- 红队边界说明：红队问题：本报告已读取 v2 起点后前 5.97 天中段数据做归因与反事实描述（虽然代码与团队纪律禁止改参、未跑确认性 Holm p_adj），这构成了事实上的'中期窥视（interim peeking）'风险面。控制边界：① 预注册纪律只禁止因中期显著而提前停读/改参/宣布 GO，允许 liveness/readiness 监控；② 所有中段探索发现（如 UNI 高分止损、early_be 对 POST_TP_BE 赢家的伤害）只能登记为'待检验假说'，不得回头修改锁定参数，确认性判定必须严格等到 2027-01-09 16:00 BJT end_ts 与 2027-01-11 16:00 BJT readout_ts 一次性读数，并对多次查看行为在最终报告中如实披露；③ 描述性归因与探索性候选（止损档、冷却、trend_capture）必须与 H1/H4/H5 确认性族物理分表呈现。

## 2. 运行与规则稳定性（分析 1）

- 运行环境【代码事实/日志实跑】：日志产自 **Linux VPS**（manifest `cli_args.log_root=/root/AIBOT/logs`），同步到本地 Windows 分析机（hostname `R9000PWIN10`）后离线只读复算；本地分析机未运行任何交易进程。
- Git 与重启先后【代码事实+日志实跑】：`9814ae6` 提交于 `2026-12-26 07:45:37 UTC`（`2026-12-26 15:45:37 BJT`，epoch `1798271137`）；唯一重启 `process_start` 在 `2026-12-26 07:52:16 UTC`（`2026-12-26 15:52:16 BJT`），**晚于提交 399 秒（6m39s）**。基线 `ce494bc` 提交于 `2026-12-20 15:13:40 UTC`。窗口内此后 **0 次重启**（cycle 首 `2026-12-26 00:00:10` 至末 `2027-01-01 15:00:10` 连续运行）。
- 实跑加载代码判断：重启发生在 9814ae6 提交后 399 秒（6m39s），manifest git_commit=9814ae6，重启后 summary.dry_run_assumptions.lifecycle_caliber_version='exit-reason-v2'，新平仓行带 exit_reason_schema_version='exit-reason-v2'/stop_class_v2，且主账本所有仓位强制 legacy → 实跑加载的是修复后 9814ae6 代码【日志实跑+代码事实】。注意 `working_tree_dirty=True`，VPS 未提交 diff 原文【未能确认】。

### 2.1 config vs manifest、config_sha256 与 model_version

- `config_sha256`：manifest 值 `b637ffb280fb8e97887ef12b4cb660fc4d49c549f0b6b6a3b48d324818758104`；本地 `configs/entry_chain.dry_run_regime_shadow.json` 原始字节 sha256=`b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea`（CRLF 行尾），归一化为 LF 后 sha256=`b637ffb280fb8e97887ef12b4cb660fc4d49c549f0b6b6a3b48d324818758104`，**与 manifest 精确相等** → 配置内容未变，差异仅换行符【代码事实】。
- `resolved_config` diff（m24 vs m26）：`{}`（策略参数 diff 为 `{}`，`production_strategy_parameters_changed=false`）。
- `model_version` / `exit_mode`：主 `summary.json` 与 `health.json` 顶层均无 `config_sha256`/`model_version`/`exit_mode`（health 对应字段为 null）；`decisions.jsonl` 的 `model_version` 统一为 `['entry-chain-vps-dry-run:conservative']`（代码生成点 `scripts/run_live_dry_run.py:625`，`target_tier` 后缀）；manifest `exit_mode='legacy'`、`lifecycle_caliber_version='exit-reason-v2'`、`data_gate_version='market-data-shadow-v1'`。

### 2.2 配置未变但运行规则因代码改变、R-00 暗门与 R-04 生效证据

- 配置不变、行为改变：R-00 修复使主账本 paper_exit_config enforce_ledger_exit_mode=True（run_live_dry_run.py 源码定位见 code_locations），重启后新开 19 笔新仓全部 legacy（含 q1_trend_launch 通道 5 笔新仓）；W_new 另含 2 笔 12:15/12:30 开仓、重启前已平仓的 legacy 仓；重启前重叠段 2 笔 q1_trend_launch 为 trend_capture。主账本 `paper_exit_mode` 配置声明为 `legacy`【配置声明】，有效行为重启后严格 `legacy`【日志实跑】（W_all exit_mode 分布 `{'trend_capture': 2, 'legacy': 21}`）。重启后 `q1_trend_launch` 的 5 笔全部跑 `legacy`（如 `SOLUSDT:1798371900:LONG` exit_mode=`legacy`），不再走通道配置的 `trend_capture`。
- 源码机制【代码事实】：`paper_exit_config`（`scripts/run_live_dry_run.py:1157`）主账本传 `enforce_ledger_exit_mode=True`（默认 False 见 `src/observability/paper_trading.py:142`）且不传 `early_breakeven_enabled`（默认 False，`src/observability/paper_trading.py:126`）；`PaperTradingLedger._position_exit_config`（`src/observability/paper_trading.py:627`）在 `enforce_ledger_exit_mode=True` 时强制账本 mode；运行时热偏离复位块在 `scripts/run_live_dry_run.py:491`。
- R-00 暗门状态【代码事实+日志实跑】：config 中 `paper_ab_auto_switch_enabled` 仍为 **`True`**【配置声明】，但 `effective_paper_exit_mode`（`scripts/run_live_dry_run.py:1330`）恒返回 config，auto_switch 只写 `shadow_only` 建议（赋值块 `scripts/run_live_dry_run.py:1487`–`:1489`，即 `:1487-1489`；函数入口 `scripts/run_live_dry_run.py:1466`；字段含 `scope='shadow_only'`、`main_ledger_applied=False`），summary `paper_ab_switch_state={}`、`effective_paper_exit_mode='legacy'`，本地无 `ab_switch_state.json`，`exit_mode reset to config` WARN 次数 **0**，重启后新开 main 19/19 笔（及 W_new 21/21 笔）`legacy` → **暗门实质闭环**。
- R-04 标签修复【代码事实+日志实跑】：`provenance_v2_enabled` 默认 True（`src/observability/paper_trading.py:145`），平仓原因按 provenance 分流（`src/observability/paper_trading.py:481`），summary `lifecycle_caliber_version='exit-reason-v2'`；**重启后新开 19 笔 19/19 带 `stop_class_v2`**。`W_new` 21 笔中共 `19/21` 带 `stop_class_v2`——未带的 2 笔（NEAR 12:15、TAO 12:30 开仓，13:30/13:45 平仓）均在 15:52:16 重启前已开仓且已平仓，为旧代码 legacy 真初始止损行。W_new 21 笔中有 2 笔（NEARUSDT:1798258500:SHORT 12:15 开 13:30 平、TAOUSDT:1798259400:SHORT 12:30 开 13:45 平）在开仓和平仓上均早于 15:52:16 BJT 重启，属 legacy 真初始止损且无 v2 stop_class_v2 字段；重启后新开 19/19 笔全部 legacy 且 19/19 带 stop_class_v2、0 误标。
- 池稳定性【日志实跑】：重启前池 `20` 只 → 重启后恒为 **`17`** 只（掉出 `['PAXGUSDT', 'VVVUSDT', 'XLMUSDT']`，新增 `[]`）；重启后每日 health `symbols` 数稳定为 17。
- 未提交改动与下单安全【日志实跑】：本地 `git status --short` 已跟踪文件修改 **0** 个（未跟踪项 28 个，为历史文档/脚本与本次新增分析文件）；summary/health `orders_submitted=0`、`exchange_mutation_enabled=false`，窗口内 runtime `orders_submitted` 行 1402 行非零 **0** 行。

## 3. 账本闭合与总体绩效（分析 2）

### 3.1 四账本独立性与多账本总览（绝不相加）

**铁律声明**：`main`、`ab_legacy`、`ab_trend_capture`、`scout_micro` 是四个独立 `PaperTradingLedger` 实例（初始资金均 **10000 USDT**、各自独立 `state_dir` 与 `paper_equity.json`），**分开列示、绝不相加**，AB 整体盈亏不能当作主账本盈亏。

| 账本 | 事件行(去重后<=CUTOFF) | W_all 平仓 n | 胜率 | W_all 净(net_full) | W_all 成本 | CUTOFF 持久 realized | CUTOFF equity | 期末未平仓 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| main | 693 | 23 | 0.347826 | -62.7701 | 39.985815 | -470.5753 | 9529.4247 | 0 |
| ab_legacy | 3540 | 119 | 0.243697 | -68.3362 | 47.50929 | -490.1535 | 9509.8465 | 0 |
| ab_trend_capture | 3325 | 121 | 0.140496 | -112.2348 | 49.903851 | -890.1939 | 9109.8061 | 0 |
| scout_micro | 433 | 20 | 0.35 | -1.685 | 1.949648 | -20.7216 | 9979.2784 | 0 |

> **多账本构成脚注（M-3）**：`ab_legacy` W_all 119 笔中含 **98 笔** 50 USDT 镜像采样仓（`channel=mirror_ab_sample`，未舍入合计净额 **-10.1147 USDT**），非镜像仓仅 **21 笔**（未舍入合计净额 **-58.2214 USDT**）。这 21 笔非镜像仓是主账本 23 笔的**真子集**（`issubset=True`，主账本多出的 2 笔为 `BNBUSDT:1798239600:LONG, ENAUSDT:1798508700:LONG`，AB legacy 未开这两笔）；AB legacy 两臂之差见 §7.4 配对与差集分析。四个账本各自独立，**AB 各臂之间绝不相加，AB legacy 整体（含镜像仓）也绝不代表主账本**。

- `ledger_id` 与目录归属【日志实跑】：各文件集中均同时存在 `ledger_id` 已打标与早期 `ledger_id=None` 历史行（如 main 文件集内 `None` 77 条、`main` 616 条；ab_legacy 文件集内 `None` 470 条、`ab_legacy` 3070 条）。主账本通过主目录隔离 + `ledger_id in (None,'main')` 过滤；W_all cohort 各持仓的所有腿 `ledger_id` 均一致（混合腿持仓数=0），不存在跨账本串腿。
- **`-489.49 → -490.15` 谜底与 `realized_pnl` 持久性**【日志实跑+代码事实】：含 realized_pnl 的文件是 paper_summary.json 与 paper_equity.json（主 summary.json 顶层无 realized_pnl）；paper_summary/paper_equity 的 realized_pnl 从 state_dir/paper_equity.json 跨重启恢复（paper_trading.py 源码定位见 code_locations），是持久累计值而非进程会话清零值；会话累计清零的是 summary.json 的 decision_counts / gate_rejections_by_layer / near_miss_count。
  - 12-31 快照 `paper_summary/paper_equity` realized=`-489.4897383563`，CUTOFF 快照 pinned realized=`-490.1535020035`，差=`-0.6637636472`。
  - 主账本 `2027-01-01/paper_trades.jsonl` 大小 **0 字节**：主账本最后一笔落账在 `2027-01-01 07:45:16 BJT`（UTC `2026-12-31 23:45:16`），早于 UTC 2027-01-01 00:00:00（BJT `2027-01-01 08:00:00`），因此 UTC 01-01 主账本事件数为 **0**。
  - 而 AB legacy 在 UTC 01-01（BJT 08:00 后）有 **5 条自身事件**，对 `realized_pnl` 的增量贡献合计 `-0.6637636472`，与快照差残差 `-3.45e-14`（精确为 0）：
| event | symbol | reason | channel | net_pnl | net_pnl_full | fee+slip | 对 realized 增量 | recorded_at BJT |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PAPER_OPEN | NEARUSDT | - | mirror_ab_sample | - | - | 0.05 | -0.05 | 2027-01-01 10:30:16 |
| PAPER_CLOSE | NEARUSDT | INITIAL_STOP_HIT | mirror_ab_sample | -0.572264 | -0.622264 | 0.050522 | -0.57226365 | 2027-01-01 11:00:15 |
| PAPER_OPEN | TAOUSDT | - | mirror_ab_sample | - | - | 0.05 | -0.05 | 2027-01-01 12:30:15 |
| PAPER_REDUCE | TAOUSDT | Q3_DEFENSIVE_REDUCE | mirror_ab_sample | 0.012375 | -0.012625 | 0.024963 | 0.012375 | 2027-01-01 13:00:26 |
| PAPER_CLOSE | TAOUSDT | Q4_DEFENSIVE_EXIT | mirror_ab_sample | -0.003875 | -0.028875 | 0.024979 | -0.003875 | 2027-01-01 13:30:15 |

- 跨日去重与持久性桥接：主账本 `recorded_at<=CUTOFF` 共 **693** 条唯一事件、跨日重复 **0**、坏 JSON 行 **0**（去重键 `(ledger_id, position_id, event, recorded_at, fraction, reason)`）；每个日 `paper_equity.json` 的 `realized_pnl` 与事件流回放差均为 **0.0**，且 `equity = initial_equity + realized_pnl + unrealized_pnl` 误差 0。而 `summary.json` 的 `decision_counts`/`gate_rejections_by_layer`/`near_miss_count` 是进程会话累计、重启清零（已由重启后 `PROBE+DIRECT=22` 与文件计数精确验证）。
- AB/scout 全历史回放与快照存在固定期初常数差（`replay - snapshot` 恒为 `[0.2502]`，ab_tc 同为 0.2502，scout 为 0.126348），自首个快照后所有相邻快照区间 Δrealized 增量残差为 0（期初差做差抵消，来源为早期状态基线【未能确认】）。另外 `NEARUSDT:1794664800:SHORT` 的 OPEN 为 `ledger_id=None`、CLOSE 为 `ledger_id='ab_legacy'`，机械按 `(ledger_id, position_id)` 分组会产生'伪未平仓'，按 position_id 合并早已平仓，不是实际持仓。
### 3.2 主账本 W_all / W_new / 分段总体绩效与成本闭合

| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W_all | 23 | 8/15/0 | 34.8% | -22.784244 | 39.985815 | -62.7701 | -2.7291 | -0.4179 | 0.5998 | 1.124665 |
| W_new | 21 | 8/13/0 | 38.1% | -22.789778 | 39.746528 | -62.5363 | -2.9779 | -0.5279 | 0.6007 | 0.976164 |
| PRE_V2_OVERLAP | 4 | 0/4/0 | 0.0% | -35.866799 | 5.981707 | -41.8485 | -10.4621 | -10.2049 | 0.0 | - |
| V2_OOS_INTERIM | 19 | 8/11/0 | 42.1% | 13.082554 | 34.004107 | -20.9216 | -1.1011 | -0.4179 | 0.8181 | 1.124865 |

（注：`PRE_V2_OVERLAP` 是预注册前描述性基线，`V2_OOS_INTERIM` 是 **`INTERIM_MONITOR_NON_CONFIRMATORY`** 未到期中段；两者可加性：`PRE_V2_OVERLAP + V2_OOS_INTERIM = W_all`，净额 `-41.8485 + (-20.9216) = -62.7701` 精确成立。）

| 窗口 | 单笔均值 95% 块 CI | 块数/有效样本 | PF 95% 块 CI | 单笔极值 | 平均赢/亏 | 成本/名义 | 成本/1R | 平仓序最大回撤 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W_all | [-8.5204, 2.8184] | n_blocks=19, n_eff=17.06 | [0.1226, 1.6663] | min=-21.3789, max=31.8826 | 平均赢 11.7606 / 平均亏 -10.457 | 0.2%（cost/名义） | cost/R中位 0.1762 | 93.155 USDT |
| W_new | [-8.9836, 3.0730] | n_blocks=17, n_eff=15.21 | [0.1351, 1.6933] | min=-21.3789, max=31.8826 | 平均赢 11.7606 / 平均亏 -12.0478 | 0.2%（cost/名义） | cost/R中位 0.1759 | 92.9212 USDT |
| PRE_V2_OVERLAP | [-20.8074, -0.1169] | n_blocks=4, n_eff=4.0 | [0.0, 0.0] | min=-21.3789, max=-0.0599 | 平均赢 - / 平均亏 -10.4621 | 0.2012%（cost/名义） | cost/R中位 0.2325 | 41.8485 USDT |
| V2_OOS_INTERIM | [-6.9813, 4.5105] | n_blocks=15, n_eff=13.37 | [0.1836, 2.4059] | min=-20.0602, max=31.8826 | 平均赢 11.7606 / 平均亏 -10.4551 | 0.1998%（cost/名义） | cost/R中位 0.1759 | 68.4716 USDT |

- Bootstrap 参数：`block_bootstrap` 按 `symbol|utc_day`（entry_time UTC 日）整块重抽，`n_boot=4000, seed=42, alpha=0.05`（与上周一致）；Kish n_eff 按块大小计算（W_all 23 笔仅 19 簇、n_eff=17.06），低功效明显，CI 宽跨正负。W_all 均值为负（-2.7291 USDT/笔），但 CI 上界 >0，不能当作'已显著证伪'。
- 净值与回撤【日志实跑】：主账本初始 10000 USDT，CUTOFF 快照 `equity=9529.424693188472`（账户累计收益 -4.7058%），`equity_peak=10171.83932146167`，`paper_equity.max_drawdown=0.0664`（6.638%）。W_all cohort 平仓顺序累计曲线最大回撤 **93.155 USDT**（终值 cum -62.7701）。
- 成本铁律与 `margin_pnl`【代码事实】：PnL 只认 `net_pnl_full`；双边成本 `cost = Σ_{CLOSE+REDUCE腿}(entry_cost+fee+slippage)`（`entry_cost` 已按平仓比例摊分，每腿只含自身份额）；`margin_pnl` 在 `paper_summary.json` 标记为 `deprecated_leverage_double_count`，全程禁用。`assert_cost_closed(tol=1e-6)` 对 W_all 36 条出场腿断言通过：`gross=-22.784244 - cost=39.985815 - net=-62.770059` 汇总残差 **-4.26e-14**，逐行最大绝对残差 **3.55e-15**，持仓级 `|gross-cost-net|` 最大值 **0.0**（无 >1e-12 非零残差持仓）。资金费 `FUNDING_RATE_VERSION='NOT_RECORDED_V1'`（`src/observability/cost_caliber.py:30`），**净额不含资金费**，各仓位资金费收付方向影响【未能确认】。

### 3.3 有符号 `classify_cost_headroom` 判据结果（`criterion_rule_version` 打印）

- 判据版本：`cost-sign-rule-v2-20261226`，`criterion_hash=9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4`，`criterion_version=ai300-criterion-v2-20261226`【代码事实：函数位于 `scripts/analysis/cost_headroom.py:114`，有符号公式 `signed = mean / cost` 在 `:182`，版本字段在 `:144`】。
| 窗口（book_no_funding_gate 口径） | status / reason_code | passes | signed_headroom | mean | 95% CI | n_blocks | MDE | 3bps/8h 压力路径结果 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W_all | NO_EDGE_OR_COST_BOUND / NEGATIVE_EXPECTANCY | False | -1.569808 | -2.729133 | [-8.5204, 2.8184] | 19（min 10） | 8.6812 | NO_EDGE_OR_COST_BOUND（signed=-1.547811） |
| W_new | NO_EDGE_OR_COST_BOUND / NEGATIVE_EXPECTANCY | False | -1.573378 | -2.977919 | [-8.9836, 3.073] | 17（min 10） | 9.6957 | NO_EDGE_OR_COST_BOUND（signed=-1.551115） |
| OVERLAP_1226_PREV_CUTOFF | UNDERPOWERED / BLOCKS_BELOW_MINIMUM | False | -0.976876 | -0.116876 | [-0.1739, -0.0599] | 2（min 10） | 0.1598 | UNDERPOWERED（signed=-0.976876） |
| PRE_V2_OVERLAP | UNDERPOWERED / BLOCKS_BELOW_MINIMUM | False | -6.996081 | -10.462126 | [-20.8074, -0.1169] | 4（min 10） | 16.7463 | UNDERPOWERED（signed=-6.996081） |
| V2_OOS_INTERIM（INTERIM） | NO_EDGE_OR_COST_BOUND / NEGATIVE_EXPECTANCY | False | -0.615265 | -1.101134 | [-6.9813, 4.5105] | 15（min 10） | 9.8508 | NO_EDGE_OR_COST_BOUND（signed=-0.632613） |
| W_full_prev | NEGATIVE_EXPECTANCY / NEGATIVE_EXPECTANCY | False | -2.046348 | -3.569358 | [-6.6697, -0.6591] | 22（min 10） | 4.8515 | NEGATIVE_EXPECTANCY（signed=-2.000496） |

- 判据口径解释【代码事实】：状态优先级严格执行有符号规则：①`mean<=0` 且 `ci_high>0` 时返回 **`status=NO_EDGE_OR_COST_BOUND` 而 `reason_code=NEGATIVE_EXPECTANCY`**（点估计证伪先于 MDE 和 funding 检查，故 `funding_required_UNKNOWN` 结果与基础口径同为 `NO_EDGE_OR_COST_BOUND`，而不是 UNKNOWN/FUNDING_MISSING）；②`n_blocks<10`（重叠段 2 块、PRE_V2_OVERLAP 4 块）优先返回 `UNDERPOWERED/BLOCKS_BELOW_MINIMUM`；③`W_full_prev` 重算 `mean=-3.5694, CI=[-6.6697,-0.6591]` → `NEGATIVE_EXPECTANCY`（`signed=-2.046348`），与 prereg `known_facts` 逐位吻合，而上期旧报告 JSON 里写的却是旧 `abs()` 公式 `PASS 2.0463`（该 bug 已修，不能当当前事实）。
- Funding 压力路径明细：W_all 中 **5** 笔持仓跨越 UTC 00/08/16 资金费时点（共跨 **5** 次 8h 边界），按 3bps/次最不利方向加成本 **1.6056** USDT 后，压力均值 -2.798943，signed_headroom = **-1.547811**，状态仍为 `NO_EDGE_OR_COST_BOUND`；且 funding 实测 `NOT_RECORDED_V1` 不满足白名单。`V2_OOS_INTERIM` 的上述 cost_headroom 只是 **`INTERIM_MONITOR_NON_CONFIRMATORY`** 纯函数中期描述读数。

### 3.4 已实现 `realized_pnl` 桥接（cohort 口径 vs 落账时点口径）与换手

- `realized_pnl` 属性【代码事实】：从 `paper_equity.json` 恢复（`src/observability/paper_trading.py:995`），跨重启持久累计，**不是会话内清零**。变动规则：OPEN 时 `self.realized_pnl += position.realized_pnl`（初值 = `-fee - slippage`，`src/observability/paper_trading.py:408`），CLOSE/REDUCE 时 `self.realized_pnl += net`（`net = gross - 出场fee - 出场slip`，`src/observability/paper_trading.py:674`）。
- 主账本窗口桥【日志实跑】：`replay_realized(W0=12-26 00:00 BJT, 严格<)` = `-427.156808`，`replay_realized(CUTOFF)` = `-470.575307` → **`Δrealized = -43.418499`**（与 `paper_equity.json` 快照差 0.0）。而 cohort（按 entry_time）`net_full` 合计 = **`-62.7701`**。两者差 **19.3516 USDT** 的来源：
  1. **carry-in 出场腿**：窗口内落账的出场腿里有 5 条属于窗口前开仓的持仓（VVV、UNI、HYPE 3 条早段亏损腿 + QNT 追赶 2 条盈利腿），它们的 `net_pnl_full` 合计 `15.1768`、出场侧 `net_pnl` 合计 `19.3516`；
  2. **建仓成本扣减时点差**：cohort 净额是整笔交易扣全部建仓成本的最终净额，而 `realized` 在 OPEN 落账即扣全额建仓成本、CLOSE 只加出场侧 `net_pnl`（`net_pnl = net_pnl_full + entry_cost_share`）。恒等式 `Δrealized = Σ_窗口内出场腿(net_pnl_full) + Σ(entry_cost) - Σ_窗口内OPEN(fee+slip)` 计算 RHS=`-43.418499`，与 LHS 残差 **0.0**。所有 5 条 carry-in 腿如下：
| position_id | reason | net_pnl_full | net_pnl(close-only) | entry_cost | recorded_at BJT | kline BJT |
| --- | --- | --- | --- | --- | --- | --- |
| VVVUSDT:1798207200:SHORT | COST_BREAKEVEN_TIMEOUT | -6.2916 | -4.9061 | 1.3855 | 2026-12-26 00:15:16 | 2026-12-26 00:00:00 |
| UNIUSDT:1798210800:SHORT | COST_BREAKEVEN_TIMEOUT | -2.7416 | -0.9686 | 1.773 | 2026-12-26 01:15:16 | 2026-12-26 01:00:00 |
| HYPEUSDT:1798208100:SHORT | INITIAL_STOP_HIT | -0.0299 | 0.0 | 0.0299 | 2026-12-26 02:30:16 | 2026-12-26 02:15:00 |
| QNTUSDT:1796932800:SHORT | TP2_HIT | 11.5036 | 12.079 | 0.5754 | 2026-12-26 16:00:17 | 2026-12-11 06:30:00 |
| QNTUSDT:1796932800:SHORT | TP3_HIT | 12.7363 | 13.1473 | 0.411 | 2026-12-26 16:00:17 | 2026-12-11 07:00:00 |
- **白话桥接总结（M-4）**：只看 `realized_pnl` 增量（`-43.4185`）比本窗新开仓 cohort 真实净额（`-62.7701`）**少亏 19.3516 USDT**（未舍入出场侧净额合计 `19.3515594733`）。这 **19.35 USDT** 恰好等于上述 **5 条窗口前旧仓出场腿的出场侧 `net_pnl` 之和**：QNT 两腿 close-only **+25.2263** 抵消 VVV/UNI/HYPE 3 条旧仓出场腿 **-5.8747**。它代表**旧仓在本窗的平仓落账贡献**，并非本窗新开仓盈利（旧仓建仓成本早在窗口前 OPEN 时已从 `realized_pnl` 扣除）。

- 换手与日均【日志实跑】：窗口跨度 6.635417 天，主账本新开仓初始名义合计 19990.972 USDT，日均名义开仓额 **3012.7682 USDT/天**（约 10000 基准权益的 **0.3013 倍/天** 单边换手），日均新开仓笔数 **3.4662** 笔/天，单笔往返成本中位约 1.7 USDT（名义中位见明细，1x 小名义仓与 3–5x 大名义仓差异大）。
| BJT 日期（按开仓 entry_time） | 开仓笔数 | 当日开仓 cohort 最终净额 | 开仓名义合计 | 单边名义/万U换手 | 对应双边成本 |
| --- | --- | --- | --- | --- | --- |
| 2026-12-26 | 4 | -41.8485 | 2972.8604 | 0.2973 | 5.9816 |
| 2026-12-27 | 3 | -10.7204 | 2893.049 | 0.2893 | 5.7907 |
| 2026-12-28 | 3 | 10.7222 | 3064.0222 | 0.3064 | 6.0825 |
| 2026-12-29 | 3 | -5.4346 | 1244.2899 | 0.1244 | 2.4862 |
| 2026-12-30 | 2 | -14.9933 | 2346.6434 | 0.2347 | 4.7188 |
| 2026-12-31 | 6 | 18.4936 | 5458.41 | 0.5458 | 10.8874 |
| 2027-01-01 | 2 | -18.9891 | 2011.6971 | 0.2012 | 4.0383 |

## 4. 盈利单归因（分析 3，全明细 + 维度拆解 + 集中度 + 是否被提前砍断）

### 4.1 盈利单全明细（W_all 共 8 笔赢家，按净额降序；PnL 单位 USDT）

| position_id | 方向/杠杆 | 通道/象限 | exit_mode | score/桶 | R倍数 | 毛/成本/净 | 原始原因 | 修正后原因 | 分批腿原因序列 | 异常标 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| NEARUSDT:1798729200:SHORT | SHORT/4x | main_direct/Q3 | legacy | 82.80/80-88 | 1.7901 | 34.3742/2.4916/31.8826 | TP3_HIT | TP3_HIT | TP1_HIT→TP2_HIT→TP3_HIT | - |
| TAOUSDT:1798407000:SHORT | SHORT/4x | main_direct/Q3 | legacy | 85.30/80-88 | 1.5342 | 30.5935/3.1512/27.4423 | MAX_HOLD_EXIT | MAX_HOLD_EXIT | TP1_HIT→TP2_HIT→MAX_HOLD_EXIT | - |
| ENAUSDT:1798731000:SHORT | SHORT/4x | main_direct/Q1 | legacy | 84.69/80-88 | 0.9473 | 18.9019/2.0319/16.87 | MAX_HOLD_EXIT | MAX_HOLD_EXIT | TP1_HIT→MAX_HOLD_EXIT | - |
| UNIUSDT:1798377300:SHORT | SHORT/4x | main_direct/Q3 | legacy | 84.00/80-88 | 0.357 | 9.5426/3.1501/6.3925 | BREAKEVEN_STOP_HIT | POST_TP_BE_STOP | TP1_HIT→BREAKEVEN_STOP_HIT | - |
| ENAUSDT:1798648200:SHORT | SHORT/3x | main_probe/Q4 | legacy | 78.87/<80 | 0.3754 | 7.5059/2.1397/5.3661 | BREAKEVEN_STOP_HIT | POST_TP_BE_STOP | TP1_HIT→BREAKEVEN_STOP_HIT | - |
| ENAUSDT:1798626600:LONG | LONG/3x | main_probe/Q1 | legacy | 90.65/>=90 | 0.3546 | 7.6222/2.5553/5.0669 | BREAKEVEN_STOP_HIT | POST_TP_BE_STOP | TP1_HIT→BREAKEVEN_STOP_HIT | - |
| BCHUSDT:1798728300:SHORT | SHORT/1x | q1_trend_launch/Q1 | legacy | 88.70/88-90 | 1.622 | 0.7394/0.118/0.6214 | TP3_HIT | TP3_HIT | TP1_HIT→TP2_HIT→TP3_HIT | - |
| BCHUSDT:1798420500:SHORT | SHORT/1x | q1_trend_launch/Q1 | legacy | 82.09/80-88 | 0.8833 | 0.5619/0.1188/0.4432 | TP2_HIT | TP2_HIT | TP1_HIT→Q3_DEFENSIVE_REDUCE→TP2_HIT | - |

赢家合计毛净：净额 **+94.0850 USDT**（对比 15 笔非盈利合计 -156.8551 USDT）。

### 4.2 赢家维度拆解

**按修正后出场原因**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| TP2_HIT | 1 | 1/0/0 | 100.0% | 0.561915 | 0.118763 | 0.4432 | 0.4432 | 0.4432 | - | - |
| POST_TP_BE_STOP | 3 | 3/0/0 | 100.0% | 24.670665 | 7.845103 | 16.8256 | 5.6085 | 5.3661 | - | - |
| TP3_HIT | 2 | 2/0/0 | 100.0% | 35.113602 | 2.609574 | 32.504 | 16.252 | 16.252 | - | - |
| MAX_HOLD_EXIT | 2 | 2/0/0 | 100.0% | 49.495445 | 5.183143 | 44.3123 | 22.1562 | 22.1562 | - | - |

**按通道**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| q1_trend_launch | 2 | 2/0/0 | 100.0% | 1.301313 | 0.236762 | 1.0646 | 0.5323 | 0.5323 | - | - |
| main_probe | 2 | 2/0/0 | 100.0% | 15.128034 | 4.695002 | 10.433 | 5.2165 | 5.2165 | - | - |
| main_direct | 4 | 4/0/0 | 100.0% | 93.412278 | 10.82482 | 82.5875 | 20.6469 | 22.1562 | - | - |

**按分数桶**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 88-90 | 1 | 1/0/0 | 100.0% | 0.739399 | 0.117999 | 0.6214 | 0.6214 | 0.6214 | - | - |
| >=90 | 1 | 1/0/0 | 100.0% | 7.622183 | 2.555279 | 5.0669 | 5.0669 | 5.0669 | - | - |
| <80 | 1 | 1/0/0 | 100.0% | 7.505852 | 2.139723 | 5.3661 | 5.3661 | 5.3661 | - | - |
| 80-88 | 5 | 5/0/0 | 100.0% | 93.974193 | 10.943583 | 83.0306 | 16.6061 | 16.87 | - | - |

**按 exit_mode**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| legacy | 8 | 8/0/0 | 100.0% | 109.841626 | 15.756583 | 94.085 | 11.7606 | 5.8793 | - | - |

**按杠杆**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1x | 2 | 2/0/0 | 100.0% | 1.301313 | 0.236762 | 1.0646 | 0.5323 | 0.5323 | - | - |
| 3x | 2 | 2/0/0 | 100.0% | 15.128034 | 4.695002 | 10.433 | 5.2165 | 5.2165 | - | - |
| 4x | 4 | 4/0/0 | 100.0% | 93.412278 | 10.82482 | 82.5875 | 20.6469 | 22.1562 | - | - |

**按方向**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| LONG | 1 | 1/0/0 | 100.0% | 7.622183 | 2.555279 | 5.0669 | 5.0669 | 5.0669 | - | - |
| SHORT | 7 | 7/0/0 | 100.0% | 102.219443 | 13.201304 | 89.0181 | 12.7169 | 6.3925 | - | - |

### 4.3 赢家内部盈亏分布集中度与盈亏比-胜率平衡

- 8 个赢家合计净盈利 **+94.085 USDT**；**Top1**（`NEARUSDT:1798729200:SHORT`，`TP3_HIT`，净 `31.8826`）占全部赢家净盈利 **33.89%**；**Top3**（`NEARUSDT 31.8826, TAOUSDT 27.4423, ENAUSDT 16.87`）合计 **76.1949 USDT**，占赢家净盈利 **80.99%**。
- **赢家内部分布与平衡胜率缺口（I-1 实算）**：8 笔赢家净额均值 **11.7606** USDT、中位数仅 **5.8793** USDT，赢家净额 Gini 系数 **0.518967**（约 0.519）——中位赢家盈利不到均值一半，分布明显右偏。W_all 平均赢 **11.7606** / 平均亏 **10.4570** → payoff=**1.1247**，当前盈亏比对应的平衡胜率 `1/(1+payoff)` = **47.07%**，高于实测胜率 **34.78%** 达 **12.28 个百分点**；`V2_OOS_INTERIM` 胜率 42.11%（`INTERIM_MONITOR_NON_CONFIRMATORY`）也低于该平衡胜率 4.96 个百分点。要在当前 34.78% 胜率下盈亏平衡，需 payoff ≥ **1.8750**，即平均赢约 **19.61 USDT**（较当前 11.76 USDT 高 **66.72%**）。
- **静态剔除只是算术恒等式，不作脆弱性证据**：静态去 Top1 / 去 Top3 后组合净为 `-94.6527` / `-138.965`（组合原净 `-62.7701`），这是拿掉正贡献金额的直接算术结果（未考虑资金释放再投），本身不能证明组合脆弱或反事实砍右尾有害。**右尾截断风险须看配对反事实**：H4 `early_be_1r` 主口径 `top5_right_tail_retention = 0.9094`（<1），且两笔原本盈利的 POST_TP_BE 赢家（UNI +6.3925→-1.5782、ENA +5.0669→-1.2751）被提前保本改成亏损（配对差合计 -14.3128 USDT，见 §4.4 与 §7.1）。
- 集中度口径注（A-JSON `section3_winners.concentration.interpretation`）：赢家内部盈亏分布高度集中，且当前盈亏比不足以支撑实测胜率：Top1 占全部赢家净盈利 33.89%、Top3 占 80.99%；8 个赢家净额中位 5.8793 USDT 远低于均值 11.7606 USDT，赢家净额 Gini 系数 = 0.518967（约 0.519）。全 W_all 平均赢 11.7606 / 平均亏 10.4570，payoff=1.124665（约 1.1247），对应平衡胜率 1/(1+payoff)=47.07%，高于实测胜率 34.78% 达 12.28 个百分点（`V2_OOS_INTERIM` 胜率 42.11% 亦低于该平衡胜率 4.96 个百分点，INTERIM_MONITOR_NON_CONFIRMATORY）。要在当前 34.78% 胜率下打平，需 payoff ≥ 1.8750（即平均赢约 19.61 USDT，较当前 11.76 USDT 高 66.72%）。静态去 Top1 / 去 Top3 后组合净变为 -94.6527 / -138.9650 只是算术恒等式（拿掉正贡献自然减少同等金额），本身不是脆弱性证据；真正的右尾截断风险应看固定入场配对反事实：H4 early_be_1r 主口径 top5_right_tail_retention=0.9094（<1 表示砍掉原前 5 大赢家的部分盈利），且 UNI/ENA 两笔 POST_TP_BE 赢家被改亏（见 §4.4/§7.1）。

### 4.4 赢家是否被提前砍断：early BE 真相 + 出场后 4h/8h/24h 路径

- **主账本没有 early BE 砍断发生**：`paper_exit_config` 主账本 `early_breakeven_enabled=False`，赢家 `stop_history` 中 `early_breakeven_trigger` 次数 = **0**（C-JSON `cross_checks.early_be_triggered_among_winners_n=0`）。3 笔原始标签为 `BREAKEVEN_STOP_HIT` 的赢家（见明细 `leg_reasons` 含前置 TP 腿）全部是 **`POST_TP_BE_STOP`（止盈后剩余份额保本锁利）**，不是 1R 前提前保本。【代码事实+日志实跑】
- 出场后路径定义与覆盖【离线价格复算】：bars 取 `exit_kline_ts < ts <= exit_kline_ts + h*3600`，以 `exit_fill_price` 为锚点换算 R（1R = `entry_price*stop_pct`），正 MFE/drift 表示出场后价格继续沿原持仓盈利方向走（若真被砍早，出场后 drift 应持续显著为正）。仅纳入完整覆盖样本：
| 范围/分组 | h | 总样本 n | 完整覆盖 n | 截断排除 n | MFE R 均值/中位 | MAE R 均值/中位 | drift R 均值/中位 | drift>0 占比 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 全部赢家 | 4h | 8 | 8 | 0 | 1.088/1.0392 | -1.5103/-0.8377 | -0.4837/-0.2539 | 0.375 |
| 全部赢家 | 8h | 8 | 7 | 1 | 1.258/1.4197 | -2.1916/-1.6907 | -0.7328/-0.1702 | 0.4286 |
| 全部赢家 | 24h | 8 | 5 | 3 | 3.5248/3.0787 | -3.0917/-3.4483 | 0.2787/0.0099 | 0.6 |
| POST_TP_BE 赢家 | 4h | 3 | 3 | 0 | 0.6088/0.6587 | -2.6345/-0.9694 | -1.9418/-0.7012 | 0.0 |
| POST_TP_BE 赢家 | 8h | 3 | 3 | 0 | 0.7812/1.1758 | -3.51/-3.2348 | -2.038/-2.9715 | 0.3333 |
| POST_TP_BE 赢家 | 24h | 3 | 3 | 0 | 4.1131/4.6235 | -3.5812/-3.4483 | 1.3679/1.8041 | 0.6667 |
| TP 出场赢家 | 4h | 3 | 3 | 0 | 1.3284/1.798 | -1.1266/-0.9562 | 0.1389/-0.3476 | 0.3333 |
| TP 出场赢家 | 8h | 3 | 3 | 0 | 1.3284/1.798 | -1.4694/-1.6907 | 0.0646/-0.1702 | 0.3333 |
| TP 出场赢家 | 24h | 3 | 1 | 2 | 2.206/2.206 | -3.5761/-3.5761 | -2.7202/-2.7202 | 0.0 |
| MAX_HOLD/超时赢家 | 4h | 2 | 2 | 0 | 1.4459/1.4459 | -0.3995/-0.3995 | 0.7695/0.7695 | 1.0 |
| MAX_HOLD/超时赢家 | 8h | 2 | 1 | 1 | 2.4769/2.4769 | -0.4029/-0.4029 | 0.7908/0.7908 | 1.0 |
| MAX_HOLD/超时赢家 | 24h | 2 | 1 | 1 | 3.0787/3.0787 | -1.139/-1.139 | 0.0099/0.0099 | 1.0 |

逐赢家出场后路径明细（drift_r / MFE_r，截断组另参考 C-JSON `winner_post_exit_w_all`）：
| position_id | 出场原因 | 净额 | 出场后4h | 出场后8h | 出场后24h |
| --- | --- | --- | --- | --- | --- |
| NEARUSDT:1798729200:SHORT | TP3_HIT | 31.8826 | drift=-1.0757, mfe=-0.0188 | drift=-0.5615, mfe=-0.0188 | 截断(bars=56) |
| TAOUSDT:1798407000:SHORT | MAX_HOLD_EXIT | 27.4423 | drift=1.3976, mfe=2.4769 | drift=0.7908, mfe=2.4769 | drift=0.0099, mfe=3.0787 |
| ENAUSDT:1798731000:SHORT | MAX_HOLD_EXIT | 16.87 | drift=0.1415, mfe=0.415 | 截断(bars=30) | 截断(bars=30) |
| UNIUSDT:1798377300:SHORT | BREAKEVEN_STOP_HIT | 6.3925 | drift=-0.7012, mfe=0.6587 | drift=0.2181, mfe=1.1758 | drift=2.3442, mfe=4.6235 |
| ENAUSDT:1798648200:SHORT | BREAKEVEN_STOP_HIT | 5.3661 | drift=-4.9639, mfe=-0.252 | drift=-3.3608, mfe=-0.252 | drift=-0.0447, mfe=1.8694 |
| ENAUSDT:1798626600:LONG | BREAKEVEN_STOP_HIT | 5.0669 | drift=-0.1602, mfe=1.4197 | drift=-2.9715, mfe=1.4197 | drift=1.8041, mfe=5.8465 |
| BCHUSDT:1798728300:SHORT | TP3_HIT | 0.6214 | drift=-0.3476, mfe=1.798 | drift=-0.1702, mfe=1.798 | 截断(bars=60) |
| BCHUSDT:1798420500:SHORT | TP2_HIT | 0.4432 | drift=1.8401, mfe=2.206 | drift=0.9255, mfe=2.206 | drift=-2.7202, mfe=2.206 |

- 事后路径结论（含 M-1 t 区间与确定性来源区分）：出场后 4h/8h/24h 完整覆盖样本数分别为 8/7/5（出场越晚覆盖越受限，24h 截断 3 笔已单列 n_excluded_not_full_coverage；含截断参考均值另见 C-JSON）。drift_r 均值 4h=-0.4837R、Student-t 95% CI=[-2.2122, 1.2448]（基于已落盘 4 位小数 drift_r 实算，未舍入原值上界约 1.25R）均跨 0，4h 内 MFE>0 为 6/8 笔；8h 均值 -0.7328R、95% CI=[-2.3453, 0.8797] 亦跨 0；24h 完整覆盖均值 0.2787R（中位 +0.0099R，n=5）。须严格区分确定性来源：'未受 early BE 砍断'的确定性来自主账本 `early_breakeven_enabled=False` 开关关闭且赢家触发次数为 0（代码事实+日志实跑）；出场后 drift 均值偏负只是 n=5–8 小样本、CI 大幅跨 0 的低精度描述印象，并不证明'不存在右尾截断'。是否存在右尾截断须看固定入场配对 `top5_right_tail_retention` 与逐对盈亏分布（见下）。
- H4 `early_be_1r` 固定入场配对验证（C-JSON `counterfactual_scenarios_W_all.H4_early_be_1r__paper_stop_exact_legacy_order`）：若对 W_all 全部 23 笔统一开启 1R 提前保本，主口径 mean_diff=**-0.4741 USDT/笔**，95% CI=**[-1.3392, 0.3245]**（跨 0），left_tail_5pct_diff=-5.7078，top5_right_tail_retention=0.9094。**结论：主账本在线 winner 没有被 early BE 砍断（因开关关闭且 0 触发）；而模拟开启 early BE 会改变出场分布、把部分原盈利右尾单改亏（见 §7.1 逐对明细）**。
- H4 口径闭合与预注册人群说明（M-2）：主口径 23 对全部在 32 根（8h）行政窗口内自然闭合：`n_exact_admin32_horizon_pairs=23`、`n_excluded_not_exact_admin32=0`，自然生命周期敏感性 `n_closed_both=23` 且 `mean_natural_diff=-0.4741417328`，与主口径 mean_diff=-0.4741 在 4 位小数下完全相同（无行政 MTM 偏差）。但预注册确认性 H4 的目标人群是 v2 OOS `[start_ts, end_ts)`；本 `W_all` 23 对含 4 笔预注册前交易（`PRE_V2_OVERLAP`），仅作描述性全窗敏感性。对应 v2 人群前 19 对（`V2_OOS_INTERIM`）主口径描述性 mean_diff=-0.574、95% CI=[-1.5856, 0.4009]（n_pairs=19，`INTERIM_MONITOR_NON_CONFIRMATORY`），同样 CI 跨 0 且不得作确认性结论。

## 5. 亏损单归因（分析 4）

### 5.1 真初始止损 vs 保本误标：代码级原因复算

- 原始 reason 分布：`{'BREAKEVEN_STOP_HIT': 3, 'COST_BREAKEVEN_TIMEOUT': 2, 'INITIAL_STOP_HIT': 10, 'MAX_HOLD_EXIT': 2, 'Q4_DEFENSIVE_EXIT': 3, 'TP2_HIT': 1, 'TP3_HIT': 2}` → 修正后 `corrected_reason` 分布：`{'COST_BREAKEVEN_TIMEOUT': 2, 'MAX_HOLD_EXIT': 2, 'POST_TP_BE_STOP': 3, 'PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL': 1, 'Q4_DEFENSIVE_EXIT': 3, 'TP2_HIT': 1, 'TP3_HIT': 2, 'TRUE_INITIAL_STOP': 9}`。
- 代码规则【代码事实】：`is_true_initial_stop_close` 在 `src/observability/paper_trading.py:51`（优先级：`stop_class_v2` > `stop_provenance` > 历史 v1 `reason=='INITIAL_STOP_HIT'` 回退 `src/observability/paper_trading.py:69`）；持仓侧生成 reason 在 `src/observability/paper_trading.py:481`（`provenance=='INITIAL'` 才记 `INITIAL_STOP_HIT`，否则 `BREAKEVEN_STOP_HIT`）。
- **W_all 误标仅 1 笔，且发生在重启前**：`BNBUSDT:1798239600:LONG`（`BNBUSDT`，entry `2026-12-26 07:00:00 BJT`，`exit_mode` 为重启前通道 `trend_capture`），净额 -0.0599，`final_stop_move_pct=0.001`（最终止损已移到入场价盈利侧 +0.1%），毛 `+0.0598`（精确 `+0.0597925`）、双边成本 `0.1196`（精确 `0.1196448`）→ 净 `-0.0599`（精确 `-0.0598523`）（`GROSS_POSITIVE_NET_NONPOSITIVE`；注 4 位小数显示毛-成本与净有 ±0.0001 舍入差，精确值相减严格闭合）。因该行无 `stop_provenance` 字段，归因用几何回退 `final_stop_move_pct>0` 判为保本误标，并打 `PRE_RESTART_OR_V1_ROW_NO_STOP_PROVENANCE` 标。**W_new（重启后）21 笔误标数为 0**，证明 R-04 在实跑已生效；上期为 4 笔误标。

### 5.2 两台亏损发动机检验（与上期、12-12 对比）

| 亏损分组 | 笔数 | 净额合计 | 毛额合计 | 成本合计 | 单笔均值 | 与上期对比 |
| --- | --- | --- | --- | --- | --- | --- |
| 发动机 A：真初始止损（TRUE_INITIAL_STOP） | 9 | -149.0861 | -129.200696 | 19.885394 | -16.5651 | 含重启前 12:15/12:30 NEAR/TAO 两笔大亏与重启后 7 笔 3–5x 止损 |
| 发动机 B：成本保本超时（COST_BREAKEVEN_TIMEOUT） | 2 | -6.7501 | -2.973348 | 3.776715 | -3.375 | 上期 10 笔 -46.3450；12-12 基线 10 笔 -51.62 → 本期大幅弱化 |
| 1x Q4 防御小亏（Q4_DEFENSIVE_EXIT） | 3 | -0.9591 | -0.511618 | 0.447477 | -0.3197 | 全部为 1x q1_trend_launch 小额名义仓 |
| 重启前保本误标 INITIAL_STOP（实为 pre-TP BE） | 1 | -0.0599 | 0.059792 | 0.119645 | -0.0599 | BNB 1 笔 -0.0599 |

- 结论：两台发动机格局明显变化：成本保本超时发动机（COST_BREAKEVEN_TIMEOUT）从上期 10 笔净 -46.3450 缩至本窗 2 笔净 -6.7501，不再是主要失血源；当前主发动机为真初始止损（TRUE_INITIAL_STOP 9 笔，占亏损总额绝大部分），主要来自 main_direct/main_probe 3–5x 杠杆方向单；另有 3 笔 1x q1_trend_launch 的 Q4 防御小亏合计不足 1 USDT。上述四类互斥完备覆盖 15 笔非盈利单（净合计 -156.8551），加 8 笔盈利单（+94.0850）= 全部 23 笔净 -62.7701（精确值相加，显示值有 ±0.0002 舍入差）。 本期真初始止损 9 笔净额合计 -149.0861（对比上期 `INITIAL_STOP_HIT` 原始标签 n=9 净 -91.7423——注意上期 9 笔里含 1 笔毛正净正/保本混杂与口径差异，上期还有 4 笔误标散在各项；更干净的可比口径是 **12-12 基线真止损样本 16 笔 -113.64** 与上期超时 -46.35 → 本期超时 -6.75）。

### 5.3 亏损单全明细（W_all 15 笔 net<=0，按净额升序）

| position_id | 方向/杠杆 | 通道/exit_mode | score/桶 | R倍数 | 毛/成本/净 | 原始原因 | 修正后原因 | provenance/stop_class_v2 | 异常标 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| NEARUSDT:1798258500:SHORT | SHORT/4x | main_direct/legacy | 84.30/80-88 | -1.1918 | -17.9383/3.4406/-21.3789 | INITIAL_STOP_HIT | TRUE_INITIAL_STOP | INITIAL/- | PRE_RESTART_OR_V1_ROW_NO_STOP_PROVENANCE |
| TAOUSDT:1798259400:SHORT | SHORT/4x | main_direct/legacy | 82.80/80-88 | -1.1283 | -17.934/2.3018/-20.2358 | INITIAL_STOP_HIT | TRUE_INITIAL_STOP | INITIAL/- | PRE_RESTART_OR_V1_ROW_NO_STOP_PROVENANCE |
| NEARUSDT:1798602300:SHORT | SHORT/4x | main_direct/legacy | 83.79/80-88 | -1.1209 | -17.8967/2.1635/-20.0602 | INITIAL_STOP_HIT | TRUE_INITIAL_STOP | INITIAL/TRUE_INITIAL_STOP | - |
| TAOUSDT:1798650000:SHORT | SHORT/4x | main_direct/legacy | 87.15/80-88 | -1.0826 | -17.8668/1.4758/-19.3426 | INITIAL_STOP_HIT | TRUE_INITIAL_STOP | INITIAL/TRUE_INITIAL_STOP | - |
| UNIUSDT:1798470900:LONG | LONG/3x | main_probe/legacy | 86.30/80-88 | -1.196 | -14.3507/2.8125/-17.1633 | INITIAL_STOP_HIT | TRUE_INITIAL_STOP | INITIAL/TRUE_INITIAL_STOP | - |
| ENAUSDT:1798708500:SHORT | SHORT/3x | main_probe/legacy | 79.69/<80 | -1.1843 | -14.2735/2.6304/-16.9039 | INITIAL_STOP_HIT | TRUE_INITIAL_STOP | INITIAL/TRUE_INITIAL_STOP | - |
| UNIUSDT:1798382700:SHORT | SHORT/5x | main_direct/legacy | 90.30/>=90 | -1.1759 | -14.3342/2.5214/-16.8556 | INITIAL_STOP_HIT | TRUE_INITIAL_STOP | INITIAL/TRUE_INITIAL_STOP | - |
| UNIUSDT:1798739100:SHORT | SHORT/3x | main_probe/legacy | 80.25/80-88 | -1.1691 | -14.3082/2.4196/-16.7278 | INITIAL_STOP_HIT | TRUE_INITIAL_STOP | INITIAL/TRUE_INITIAL_STOP | - |
| ENAUSDT:1798508700:LONG | LONG/3x | main_probe/legacy | 77.70/<80 | -0.3133 | -2.3308/2.158/-4.4888 | COST_BREAKEVEN_TIMEOUT | COST_BREAKEVEN_TIMEOUT | INITIAL/NOT_STOP_EXIT | - |
| NEARUSDT:1798743600:SHORT | SHORT/3x | main_probe/legacy | 80.25/80-88 | -0.1581 | -0.6426/1.6187/-2.2613 | COST_BREAKEVEN_TIMEOUT | COST_BREAKEVEN_TIMEOUT | INITIAL/NOT_STOP_EXIT | - |
| SUIUSDT:1798506900:LONG | LONG/1x | q1_trend_launch/legacy | 86.69/80-88 | -0.5733 | -0.3193/0.2086/-0.5279 | Q4_DEFENSIVE_EXIT | Q4_DEFENSIVE_EXIT | INITIAL/NOT_STOP_EXIT | - |
| BNBUSDT:1798551000:SHORT | SHORT/1x | q1_trend_launch/legacy | 83.10/80-88 | -1.401 | -0.2983/0.1196/-0.4179 | INITIAL_STOP_HIT | TRUE_INITIAL_STOP | INITIAL/TRUE_INITIAL_STOP | - |
| SOLUSDT:1798371900:LONG | LONG/1x | q1_trend_launch/legacy | 84.70/80-88 | -0.862 | -0.138/0.1192/-0.2573 | Q4_DEFENSIVE_EXIT | Q4_DEFENSIVE_EXIT | INITIAL/NOT_STOP_EXIT | - |
| UNIUSDT:1798225200:SHORT | SHORT/1x | q1_trend_launch/trend_capture | 82.19/80-88 | -0.397 | -0.0543/0.1196/-0.1739 | Q4_DEFENSIVE_EXIT | Q4_DEFENSIVE_EXIT | None/- | - |
| BNBUSDT:1798239600:LONG | LONG/1x | q1_trend_launch/trend_capture | 84.60/80-88 | -0.2002 | 0.0598/0.1196/-0.0599 | INITIAL_STOP_HIT | PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL | INFERRED_PRE_TP_BE/- | PRE_RESTART_OR_V1_ROW_NO_STOP_PROVENANCE,MISLABELLED_BE_AS_INITIAL_STOP,GROSS_POSITIVE_NET_NONPOSITIVE,TRIGGERED_PROVENANCE_INFERRED_PRE_TP_BE |

### 5.4 全窗口与亏损端多维拆解（标的、池进出、方向、通道×杠杆、时段、星期、分数桶）

> **降权注（M-5，必读）**：多维切片降权提示【描述性非独立证据】：各维度切片格多为 1–6 笔且彼此高度重叠，例如「周六」4 笔（净 -41.8485 USDT）就是 `PRE_V2_OVERLAP` 预注册前同一批 4 笔（净 -41.8485 USDT）；BJT 6 小时时段桶「12-18」（即每日 12:00–18:00 BJT 时段，非 12 月 18 日）3 笔净 -58.5187 USDT，其中含大额亏损单（如 NEAR/ENA/TAO 等，明细见切片）；这些时段/星期/标的/通道切面只是同一批 23 笔交易的重复投影，而非相互独立的规律；本次未做多重比较校正，不得据此作为标的、星期或时段筛选/开关仓依据。

**按标的（W_all 全部 23 笔）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| UNIUSDT | 5 | 1/4/0 | 20.0% | -33.50472 | 11.023343 | -44.5281 | -8.9056 | -16.7278 | 0.1255 | 0.502157 |
| TAOUSDT | 3 | 1/2/0 | 33.3% | -5.207278 | 6.928872 | -12.1361 | -4.0454 | -19.3426 | 0.6934 | 1.386729 |
| NEARUSDT | 4 | 1/3/0 | 25.0% | -2.103379 | 9.714421 | -11.8178 | -2.9544 | -11.1608 | 0.7296 | 2.188717 |
| SUIUSDT | 1 | 0/1/0 | 0.0% | -0.319325 | 0.208594 | -0.5279 | -0.5279 | -0.5279 | 0.0 | - |
| BNBUSDT | 2 | 0/2/0 | 0.0% | -0.238499 | 0.23926 | -0.4778 | -0.2389 | -0.2389 | 0.0 | - |
| SOLUSDT | 1 | 0/1/0 | 0.0% | -0.138034 | 0.119241 | -0.2573 | -0.2573 | -0.2573 | 0.0 | - |
| BCHUSDT | 2 | 2/0/0 | 100.0% | 1.301313 | 0.236762 | 1.0646 | 0.5323 | 0.5323 | - | - |
| ENAUSDT | 5 | 3/2/0 | 60.0% | 17.425677 | 11.515322 | 5.9104 | 1.1821 | 5.0669 | 1.2763 | 0.850853 |

**按方向（W_all）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SHORT | 17 | 7/10/0 | 41.2% | -13.32738 | 32.012493 | -45.3399 | -2.6671 | -0.4179 | 0.6625 | 0.946492 |
| LONG | 6 | 1/5/0 | 16.7% | -9.456864 | 7.973322 | -17.4302 | -2.905 | -0.3926 | 0.2252 | 1.126124 |

**按通道×杠杆×exit_mode（W_all）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| main_probe\|3x\|legacy | 7 | 2/5/0 | 28.6% | -30.777736 | 16.334299 | -47.112 | -6.7303 | -4.4888 | 0.1813 | 0.453255 |
| main_direct\|5x\|legacy | 1 | 0/1/0 | 0.0% | -14.334199 | 2.521409 | -16.8556 | -16.8556 | -16.8556 | 0.0 | - |
| q1_trend_launch\|1x\|trend_capture | 2 | 0/2/0 | 0.0% | 0.005533 | 0.239286 | -0.2338 | -0.1169 | -0.1169 | 0.0 | - |
| q1_trend_launch\|1x\|legacy | 5 | 2/3/0 | 40.0% | 0.545663 | 0.684212 | -0.1385 | -0.0277 | -0.2573 | 0.8848 | 1.32726 |
| main_direct\|4x\|legacy | 8 | 4/4/0 | 50.0% | 21.776495 | 20.206609 | 1.5699 | 0.1962 | -6.475 | 1.0194 | 1.019377 |

**按池版本（重启前 20 池 vs 重启后 17 池，按 entry_time）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| POOL_PRE_1226_RESTART_20 | 4 | 0/4/0 | 0.0% | -35.866799 | 5.981707 | -41.8485 | -10.4621 | -10.2049 | 0.0 | - |
| POOL_POST_1226_RESTART_17 | 19 | 8/11/0 | 42.1% | 13.082554 | 34.004107 | -20.9216 | -1.1011 | -0.4179 | 0.8181 | 1.124865 |

**是否在当时池内（W_all）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| True | 23 | 8/15/0 | 34.8% | -22.784244 | 39.985815 | -62.7701 | -2.7291 | -0.4179 | 0.5998 | 1.124665 |

**按非重叠交易时段（W_all：美盘 BJT00–08 / 亚盘 BJT08–16 / 欧盘 BJT16–24，UTC 8h 近似块）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 亚盘_BJT08-16(UTC00-08) | 6 | 1/5/0 | 16.7% | -55.857192 | 10.391323 | -66.2485 | -11.0414 | -12.2745 | 0.0066 | 0.033224 |
| 美盘_BJT00-08(UTC16-24) | 7 | 2/5/0 | 28.6% | 5.287389 | 11.044427 | -5.757 | -0.8224 | -0.1739 | 0.8507 | 2.126801 |
| 欧盘_BJT16-24(UTC08-16) | 10 | 5/5/0 | 50.0% | 27.785559 | 18.550064 | 9.2355 | 0.9235 | 0.1821 | 1.179 | 1.178989 |

**按 BJT 6 小时段（W_all）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 12-18 | 3 | 0/3/0 | 0.0% | -50.145862 | 8.372811 | -58.5187 | -19.5062 | -20.2358 | 0.0 | - |
| 06-12 | 5 | 1/4/0 | 20.0% | -19.925068 | 4.768547 | -24.6936 | -4.9387 | -0.5279 | 0.0176 | 0.070518 |
| 00-06 | 6 | 2/4/0 | 33.3% | 5.227596 | 10.924783 | -5.6972 | -0.9495 | -1.2176 | 0.852 | 1.704085 |
| 18-24 | 9 | 5/4/0 | 55.6% | 42.059089 | 15.919674 | 26.1394 | 2.9044 | 0.6214 | 1.7534 | 1.402741 |

**按星期（W_all BJT）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 周六 | 4 | 0/4/0 | 0.0% | -35.866799 | 5.981707 | -41.8485 | -10.4621 | -10.2049 | 0.0 | - |
| 周五 | 2 | 0/2/0 | 0.0% | -14.95076 | 4.038345 | -18.9891 | -9.4946 | -9.4946 | 0.0 | - |
| 周三 | 2 | 1/1/0 | 50.0% | -10.274514 | 4.718806 | -14.9933 | -7.4967 | -7.4967 | 0.2526 | 0.252585 |
| 周日 | 3 | 1/2/0 | 33.3% | -4.929602 | 5.790752 | -10.7204 | -3.5735 | -0.2573 | 0.3736 | 0.747101 |
| 周二 | 3 | 0/3/0 | 0.0% | -2.94837 | 2.486228 | -5.4346 | -1.8115 | -0.5279 | 0.0 | - |
| 周一 | 3 | 2/1/0 | 66.7% | 16.804706 | 6.082538 | 10.7222 | 3.5741 | 0.4432 | 1.6247 | 0.812358 |
| 周四 | 6 | 4/2/0 | 66.7% | 29.381095 | 10.887439 | 18.4937 | 3.0823 | 2.9938 | 1.5102 | 0.755109 |

**按分数桶（W_all）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 80-88 | 17 | 5/12/0 | 29.4% | -7.713195 | 27.862997 | -35.5762 | -2.0927 | -0.4179 | 0.7 | 1.680118 |
| <80 | 3 | 1/2/0 | 33.3% | -9.098432 | 6.928131 | -16.0266 | -5.3422 | -4.4888 | 0.2508 | 0.501679 |
| >=90 | 2 | 1/1/0 | 50.0% | -6.712016 | 5.076688 | -11.7887 | -5.8944 | -5.8944 | 0.3006 | 0.300606 |
| 88-90 | 1 | 1/0/0 | 100.0% | 0.739399 | 0.117999 | 0.6214 | 0.6214 | 0.6214 | - | - |

**按持仓时长桶（W_all）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| <2h | 16 | 3/13/0 | 18.8% | -111.74831 | 26.275895 | -138.0242 | -8.6265 | -8.6279 | 0.0805 | 0.348758 |
| 2-6h | 5 | 3/2/0 | 60.0% | 39.468621 | 8.526776 | 30.9418 | 6.1884 | 0.4432 | 5.5839 | 3.722622 |
| 6-24h | 2 | 2/0/0 | 100.0% | 49.495445 | 5.183143 | 44.3123 | 22.1562 | 22.1562 | - | - |

**按修正后原因（W_all）**：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| TRUE_INITIAL_STOP | 9 | 0/9/0 | 0.0% | -129.200696 | 19.885394 | -149.0861 | -16.5651 | -17.1633 | 0.0 | - |
| COST_BREAKEVEN_TIMEOUT | 2 | 0/2/0 | 0.0% | -2.973348 | 3.776715 | -6.7501 | -3.375 | -3.375 | 0.0 | - |
| Q4_DEFENSIVE_EXIT | 3 | 0/3/0 | 0.0% | -0.511618 | 0.447477 | -0.9591 | -0.3197 | -0.2573 | 0.0 | - |
| PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL | 1 | 0/1/0 | 0.0% | 0.059792 | 0.119645 | -0.0599 | -0.0599 | -0.0599 | 0.0 | - |
| TP2_HIT | 1 | 1/0/0 | 100.0% | 0.561915 | 0.118763 | 0.4432 | 0.4432 | 0.4432 | - | - |
| POST_TP_BE_STOP | 3 | 3/0/0 | 100.0% | 24.670665 | 7.845103 | 16.8256 | 5.6085 | 5.3661 | - | - |
| TP3_HIT | 2 | 2/0/0 | 100.0% | 35.113602 | 2.609574 | 32.504 | 16.252 | 16.252 | - | - |
| MAX_HOLD_EXIT | 2 | 2/0/0 | 100.0% | 49.495445 | 5.183143 | 44.3123 | 22.1562 | 22.1562 | - | - |

**仅亏损单（net<=0）的通道/池/分数/时段交叉补充**：
亏损端 `by_channel`：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| main_direct | 5 | 0/5/0 | 0.0% | -85.969982 | 11.903198 | -97.8732 | -19.5746 | -20.0602 | 0.0 | - |
| main_probe | 5 | 0/5/0 | 0.0% | -45.905771 | 11.639297 | -57.5451 | -11.509 | -16.7278 | 0.0 | - |
| q1_trend_launch | 5 | 0/5/0 | 0.0% | -0.750117 | 0.686737 | -1.4369 | -0.2874 | -0.2573 | 0.0 | - |

亏损端 `by_channel_leverage`：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| main_direct\|4x | 4 | 0/4/0 | 0.0% | -71.635783 | 9.381789 | -81.0176 | -20.2544 | -20.148 | 0.0 | - |
| main_probe\|3x | 5 | 0/5/0 | 0.0% | -45.905771 | 11.639297 | -57.5451 | -11.509 | -16.7278 | 0.0 | - |
| main_direct\|5x | 1 | 0/1/0 | 0.0% | -14.334199 | 2.521409 | -16.8556 | -16.8556 | -16.8556 | 0.0 | - |
| q1_trend_launch\|1x | 5 | 0/5/0 | 0.0% | -0.750117 | 0.686737 | -1.4369 | -0.2874 | -0.2573 | 0.0 | - |

亏损端 `by_pool_version_at_entry`：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| POOL_POST_1226_RESTART_17 | 11 | 0/11/0 | 0.0% | -96.759071 | 18.247524 | -115.0066 | -10.4551 | -16.7278 | 0.0 | - |
| POOL_PRE_1226_RESTART_20 | 4 | 0/4/0 | 0.0% | -35.866799 | 5.981707 | -41.8485 | -10.4621 | -10.2049 | 0.0 | - |

亏损端 `by_score_bucket`：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 80-88 | 12 | 0/12/0 | 0.0% | -101.687388 | 16.919414 | -118.6068 | -9.8839 | -9.4946 | 0.0 | - |
| <80 | 2 | 0/2/0 | 0.0% | -16.604283 | 4.788408 | -21.3927 | -10.6963 | -10.6963 | 0.0 | - |
| >=90 | 1 | 0/1/0 | 0.0% | -14.334199 | 2.521409 | -16.8556 | -16.8556 | -16.8556 | 0.0 | - |

亏损端 `by_session_asia_eu_us`：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 亚盘_BJT08-16(UTC00-08) | 5 | 0/5/0 | 0.0% | -56.419107 | 10.27256 | -66.6917 | -13.3383 | -20.0602 | 0.0 | - |
| 欧盘_BJT16-24(UTC08-16) | 5 | 0/5/0 | 0.0% | -43.394782 | 8.203198 | -51.598 | -10.3196 | -16.8556 | 0.0 | - |
| 美盘_BJT00-08(UTC16-24) | 5 | 0/5/0 | 0.0% | -32.811981 | 5.753473 | -38.5655 | -7.7131 | -2.2613 | 0.0 | - |

亏损端 `by_weekday_bjt`：
| 窗口 | n | 盈/亏/平 | 胜率 | 毛 | 成本 | 净 | 均值 | 中位 | PF | payoff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 周六 | 4 | 0/4/0 | 0.0% | -35.866799 | 5.981707 | -41.8485 | -10.4621 | -10.2049 | 0.0 | - |
| 周四 | 2 | 0/2/0 | 0.0% | -32.140285 | 4.106231 | -36.2465 | -18.1233 | -18.1233 | 0.0 | - |
| 周三 | 1 | 0/1/0 | 0.0% | -17.896696 | 2.163526 | -20.0602 | -20.0602 | -20.0602 | 0.0 | - |
| 周五 | 2 | 0/2/0 | 0.0% | -14.95076 | 4.038345 | -18.9891 | -9.4946 | -9.4946 | 0.0 | - |
| 周一 | 1 | 0/1/0 | 0.0% | -14.350727 | 2.812543 | -17.1633 | -17.1633 | -17.1633 | 0.0 | - |
| 周日 | 2 | 0/2/0 | 0.0% | -14.472233 | 2.64065 | -17.1129 | -8.5564 | -8.5564 | 0.0 | - |
| 周二 | 3 | 0/3/0 | 0.0% | -2.94837 | 2.486228 | -5.4346 | -1.8115 | -0.5279 | 0.0 | - |

### 5.5 连亏、共振簇与 N 笔 ≠ N 独立信息

- 最大连续非盈利（亏损）序列：**5 笔**，出现在窗口最开头：`[('UNIUSDT', -0.1739), ('BNBUSDT', -0.0599), ('NEARUSDT', -21.3789), ('TAOUSDT', -20.2358), ('SOLUSDT', -0.2573)]`，合计净额 **-42.1058 USDT**。此后最长连亏明显缩短。
- 同时段密集共振：按出场落账墙钟 2h 滑窗内 >=3 笔亏损的簇数 = **0**（亏损落账时点彼此错开）；但按开仓 `symbol|utc_day` 聚类，23 笔只形成 **19 个簇**（块大小分布 `{1: 15, 2: 4}`：15 个单笔试簇、4 个双笔簇），Kish **n_eff=17.06**。同日同标的或相近时段同向（尤其 SHORT）持仓共享 BTC/大盘 beta 与同一趋势结构，`symbol|utc_day` 块自举/簇置换正是为此设计。日级别亏损分布见下表：
| UTC 开仓日 | 亏损笔数 | 亏损净额合计 | 平均亏损 |
| --- | --- | --- | --- |
| 2026-12-26 | 2 | -41.6148 | -20.8074 |
| 2026-12-30 | 2 | -39.4028 | -19.7014 |
| 2026-12-31 | 3 | -35.893 | -11.9643 |
| 2026-12-28 | 1 | -17.1633 | -17.1633 |
| 2026-12-27 | 2 | -17.1129 | -8.5564 |
| 2026-12-29 | 3 | -5.4346 | -1.8115 |
| 2026-12-25 | 2 | -0.2338 | -0.1169 |

## 6. Score 信息量（分析 5）

- 方法：Spearman + t 近似 p + 逐笔置换 p（seed=42, n_perm=4000）+ stat_tools.cluster_permutation_spearman 簇置换 p（symbol|utc_day 块，n_perm=4000, seed=42）+ 自实现簇 bootstrap rho 95% CI（n_boot=4000, seed=42）+ Kish n_eff + stat_tools mde_two_sided 与 Fisher-z rho 最小可检测效应（同 corr_bundle 公式）。
- **方法注（簇置换实现敏感性，A-JSON `section5_score_information.method_note`）**：`cluster_permutation_spearman`（既有 `stat_tools`）对大小不等簇用 zip 配对会留下默认值 0.0 槽位；本窗按 entry_time 排序可复现 p=0.7958，改做保持块大小的 size-matched 置换 p≈0.791、不按 entry_time 排序 p≈0.781，均在 0.78–0.80 区间且远大于 0.05，‘不能拒绝零信息’结论不变（独立复核敏感性读数并列披露，主键 `p_cluster_perm` 保持既有 `stat_tools` 口径以便跨期索引）。
| 窗口 | 指标对 | n | rho（点估计方向） | p 值（t/逐笔/簇置换） | 簇自举 95% CI | 块/n_eff/rho MDE | 均值 MDE(80% 功效) | 能否拒绝零信息 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W_all | score_vs_net_full | 23 | 0.0568（正） | t_p=0.7967 / 逐笔p=0.7913 / 簇p=0.7958 | [-0.267, 0.4045] | 块19/n_eff=17.06 / rho_MDE≈0.5556 | 10.0092 | 否（未拒绝零信息） |
| W_all | score_vs_realized_r | 23 | 0.0153（正） | t_p=0.9447 / 逐笔p=0.9468 / 簇p=0.9423 | [-0.3737, 0.4443] | 块19/n_eff=17.06 / rho_MDE≈0.5556 | 0.695 | 否（未拒绝零信息） |
| W_all | hold_mfe_vs_realized_r | 23 | 0.7688（正） | t_p=0.0000 / 逐笔p=0.0002 / 簇p=0.0002 | [0.3358, 0.9395] | 块19/n_eff=17.06 / rho_MDE≈0.5556 | 0.695 | 是（描述性） |
| W_new | score_vs_net_full | 21 | 0.0448（正） | t_p=0.8470 / 逐笔p=0.8488 / 簇p=0.846 | [-0.2679, 0.3877] | 块17/n_eff=15.21 / rho_MDE≈0.5786 | 11.1031 | 否（未拒绝零信息） |
| W_new | score_vs_realized_r | 21 | 0.0214（正） | t_p=0.9265 / 逐笔p=0.9338 / 簇p=0.9255 | [-0.3574, 0.4559] | 块17/n_eff=15.21 / rho_MDE≈0.5786 | 0.7717 | 否（未拒绝零信息） |
| W_new | hold_mfe_vs_realized_r | 21 | 0.8506（正） | t_p=0.0000 / 逐笔p=0.0002 / 簇p=0.0002 | [0.5146, 0.9745] | 块17/n_eff=15.21 / rho_MDE≈0.5786 | 0.7717 | 是（描述性） |
| PRE_V2_OVERLAP | score_vs_net_full | 4 | 0.2000（正） | t_p=0.8000 / 逐笔p=NA(极小样本) / 簇p=NA(极小样本) | [-1.0, 1.0] | 块4/n_eff=4.0 / rho_MDE≈0.9927 | 16.7463 | 否（未拒绝零信息） |
| PRE_V2_OVERLAP | score_vs_realized_r | 4 | 0.2000（正） | t_p=0.8000 / 逐笔p=NA(极小样本) / 簇p=NA(极小样本) | [-1.0, 1.0] | 块4/n_eff=4.0 / rho_MDE≈0.9927 | 0.7067 | 否（未拒绝零信息） |
| PRE_V2_OVERLAP | hold_mfe_vs_realized_r | 4 | 0.4000（正） | t_p=0.6000 / 逐笔p=NA(极小样本) / 簇p=NA(极小样本) | [-1.0, 1.0] | 块4/n_eff=4.0 / rho_MDE≈0.9927 | 0.7067 | 否（未拒绝零信息） |
| V2_OOS_INTERIM（INTERIM） | score_vs_net_full | 19 | 0.0088（正） | t_p=0.9716 / 逐笔p=0.9735 / 簇p=0.972 | [-0.3534, 0.4125] | 块15/n_eff=13.37 / rho_MDE≈0.6046 | 11.5262 | 否（未拒绝零信息） |
| V2_OOS_INTERIM（INTERIM） | score_vs_realized_r | 19 | 0.0140（正） | t_p=0.9545 / 逐笔p=0.9575 / 簇p=0.9543 | [-0.4021, 0.4857] | 块15/n_eff=13.37 / rho_MDE≈0.6046 | 0.8302 | 否（未拒绝零信息） |
| V2_OOS_INTERIM（INTERIM） | hold_mfe_vs_realized_r | 19 | 0.8702（正） | t_p=0.0000 / 逐笔p=0.0002 / 簇p=0.0002 | [0.5536, 0.9734] | 块15/n_eff=13.37 / rho_MDE≈0.6046 | 0.8302 | 是（描述性） |
| W_full_prev | score_vs_net_full | 26 | 0.1478（正） | t_p=0.4712 / 逐笔p=0.4739 / 簇p=0.4686 | [-0.3047, 0.5364] | 块22/n_eff=19.88 / rho_MDE≈0.5257 | 6.4167 | 否（未拒绝零信息） |
| W_full_prev | score_vs_realized_r | 26 | 0.2757（正） | t_p=0.1727 / 逐笔p=0.1697 / 簇p=0.1605 | [-0.1637, 0.6234] | 块22/n_eff=19.88 / rho_MDE≈0.5257 | 0.4377 | 否（未拒绝零信息） |
| W_full_prev | hold_mfe_vs_realized_r | 26 | 0.5884（正） | t_p=0.0016 / 逐笔p=0.0012 / 簇p=0.0017 | [0.2621, 0.8457] | 块22/n_eff=19.88 / rho_MDE≈0.5257 | 0.4377 | 是（描述性） |

- 结论：本窗 W_all rho=+0.0568（簇置换 p=0.7958，95% 簇 bootstrap CI [-0.2670, 0.4045] 跨 0），W_new rho=+0.0448，V2_OOS_INTERIM（中期描述性）rho=+0.0088。点估计虽微正，但无法拒绝零信息原假设；与上期 W_full（rho=+0.1478, 簇 p=0.4686）及 12-12 基线（rho=-0.031, p_perm=0.842）一致，score 对已实现盈亏的横截面区分力持续未证实。按当前 n 的 Fisher-z 近似，80% 功效下最小可检测 |rho| 约 0.51–0.56，功效不足以识别弱相关。 另外 `hold_mfe_vs_realized_r` 呈强正相关（持有期最大浮盈 R 与最终 R 同向，属于会计/路径恒等式关系而非独立预测因子，不能当作信号分有效）。
- `V2_OOS_INTERIM` 上的 score 统计同样是 **`INTERIM_MONITOR_NON_CONFIRMATORY`** 描述性监控，不构成确认性 H 族结论。上期 `W_full` score vs net rho=`0.1478`（簇 p=0.4686），12-12 基线 rho=`-0.031`（p=0.842）。

## 7. 反事实与机制审计（分析 6：固定入场偏差声明 + 止损档 + early BE + 冷却 + AB + 分母）

> 全局声明：本节所有离线出场配对都是**描述性/探索性反事实**，非确认性 H 族检验，不计算 Holm p_adj，不据此宣布 GO/PASS/FALSIFIED 或直接改参。`V2_OOS_INTERIM` 子集结果额外标 `INTERIM_MONITOR_NON_CONFIRMATORY`。

### 7.1 固定入场配对结果汇总（引擎 `exit_sim.simulate_exit` + `ab_pairing.pair_positions`）

| 场景 key（C-JSON counterfactual_scenarios_W_all.*） | 控制→候选 | 对数 n | 剔非精确32根 | 控制 sum | 候选 sum | sum_diff | mean_diff | 95% CI | 簇数 | MDE | 左尾5%差 | Top5右尾保留 | Top1占正差和比例 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| H4_early_be_1r__paper_stop_exact_legacy_order | legacy → early_be_1r | 23 | 0 | -61.397 | -72.3022 | -10.9053 | -0.4741 | [-1.3392, 0.3245] | 19 | 1.4845 | -5.7078 | 0.9094 | 100.00% |
| H4_early_be_1r__tp_first_and_open_gap_stress | legacy → early_be_1r | 23 | 0 | -62.14 | -58.7325 | 3.4075 | 0.1482 | [0.0, 0.4868] | 19 | 0.4713 | 0.0 | 1.0 | 100.00% |
| stop_tight_0_75x__fixed_quantity | legacy → legacy | 23 | 0 | -61.397 | -57.4739 | 3.923 | 0.1706 | [-2.1992, 2.3473] | 19 | 3.5729 | -8.2127 | 0.6301 | 19.56% |
| stop_tight_0_75x__fixed_1R_risk_scaled_qty | legacy → legacy | 23 | 0 | -61.397 | -76.2334 | -14.8365 | -0.6451 | [-3.0099, 1.2813] | 19 | 3.6269 | -2.0052 | 0.8402 | 48.15% |
| stop_wide_1_25x__fixed_quantity | legacy → legacy | 23 | 0 | -61.397 | -65.4629 | -4.066 | -0.1768 | [-1.4778, 1.4554] | 19 | 2.588 | -4.488 | 1.129 | 40.58% |
| stop_wide_1_25x__fixed_1R_risk_scaled_qty | legacy → legacy | 23 | 0 | -61.397 | -52.3703 | 9.0266 | 0.3925 | [-0.8714, 2.1985] | 19 | 2.481 | -5.8635 | 0.9032 | 51.40% |
| trend_capture_profile__exploratory_primary_fill | legacy → trend_capture | 23 | 0 | -61.397 | -77.6434 | -16.2464 | -0.7064 | [-2.8507, 1.1005] | 19 | 3.3407 | -10.7698 | 0.8175 | 58.46% |

- **H4 闭合口径与预注册人群（M-2）**：主口径 23 对全部在 32 根（8h）行政窗口内自然闭合：`n_exact_admin32_horizon_pairs=23`、`n_excluded_not_exact_admin32=0`，自然生命周期敏感性 `n_closed_both=23` 且 `mean_natural_diff=-0.4741417328`，与主口径 mean_diff=-0.4741 在 4 位小数下完全相同（无行政 MTM 偏差）。但预注册确认性 H4 的目标人群是 v2 OOS `[start_ts, end_ts)`；本 `W_all` 23 对含 4 笔预注册前交易（`PRE_V2_OVERLAP`），仅作描述性全窗敏感性。对应 v2 人群前 19 对（`V2_OOS_INTERIM`）主口径描述性 mean_diff=-0.574、95% CI=[-1.5856, 0.4009]（n_pairs=19，`INTERIM_MONITOR_NON_CONFIRMATORY`），同样 CI 跨 0 且不得作确认性结论。（`V2_OOS_INTERIM` 结果见 §7.2，标签 `INTERIM_MONITOR_NON_CONFIRMATORY`）。
- **集中度与上期 70.8% 教训对照**：主 fill 口径 early_be_1r 净差为负（mean=-0.4741，CI [-1.3392, 0.3245] 跨 0），23 对中仅 1 对改善、2 对恶化、20 对不变；唯一正改善（ENA 超时变保本 +3.4075）占正差之和 100%，却把两笔原本赚钱的 POST_TP_BE 赢家（UNI +6.39→-1.58、ENA +5.07→-1.28）砍成亏损，右尾保留率 0.9094、5% 左尾差 -5.7078 USDT（突破 prereg H4 锁定 -5 USDT 下限方向）。第二 fill 虽 mean=+0.1482，CI=[0.0000, 0.4868] 下界贴 0 且 100% 正差仍来自同一笔 +3.4075。集中度问题比上期 70.8% 更极端（正差 100% 单点）。
- 主口径 H4 全部非零 delta 逐对明细：
| position_id | symbol | base_net(legacy 模拟) | cand_net(early_be_1r 模拟) | diff | base 出场 | cand 出场/保本来源 | cand early_be 次数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| UNIUSDT:1798377300:SHORT | UNIUSDT | 6.3925 | -1.5782 | -7.9708 | BREAKEVEN_STOP_HIT | BREAKEVEN_STOP_HIT/EARLY_BREAKEVEN | 1 |
| ENAUSDT:1798508700:LONG | ENAUSDT | -4.4888 | -1.0813 | 3.4075 | COST_BREAKEVEN_TIMEOUT | BREAKEVEN_STOP_HIT/EARLY_BREAKEVEN | 1 |
| ENAUSDT:1798626600:LONG | ENAUSDT | 5.0669 | -1.2751 | -6.342 | BREAKEVEN_STOP_HIT | BREAKEVEN_STOP_HIT/EARLY_BREAKEVEN | 1 |

- 止损紧/宽档：止损 0.75x/1.25x 已修复'同 profile 名导致 pair_positions 字典 key 碰撞'的实现问题（该内部 arm key 碰撞修复在 C-JSON 生成前已完成；本轮重跑 C-JSON 与上版逐字节一致、sha256 不变）。固定数量口径紧止损 mean=0.1706（CI [-2.1992, 2.3473] 跨 0，左尾 -8.2127 恶化）而固定 1R 缩量口径紧止损 mean=-0.6451（缩量后盈利被摊薄且未避开宽后成本）；宽止损 1.25x 固定 1R 缩量 mean=0.3925（CI [-0.8714, 2.1985] 跨 0，Top1 正差占正差和 0.5140）。所有止损变体均点估计/CI 不稳定且 MDE 远大于目标效应，且 R-08 放宽止损属红线 NO-GO，严禁据此改线上止损。执行假设边界【代码事实】：0.75x/1.25x 四个变体仅在精确止损价主 fill `paper_stop_exact_legacy_order`（`FILL_ASSUMPTIONS[0]`，C 脚本 `scripts/analysis/weekly_counterfactual_20270101.py:1004`，止损距 `stop_pct` 经 `min_stop`/`max_stop` 截断见 `scripts/analysis/weekly_counterfactual_20270101.py:796`）下评估——该 fill 下止损成交价恒为 `stop_price`（`exit_sim.py` 注释 `scripts/analysis/opt20261226/exit_sim.py:73`、成交价赋值 `scripts/analysis/opt20261226/exit_sim.py:213`），未施加跳空穿价第二 fill（开盘价越过止损按更差开盘价成交）压力；紧止损对跳空穿价与滑点最敏感的尾部情景恰是压力最大的方向，因此紧止损尾部恶化风险在本主 fill 口径下可能被低估（H4 early_be 有第二 fill 并列压力披露，止损宽度变体没有）。 工程注记：初版脚本在止损倍率场景把两臂同传 `profile='legacy'` 导致内部 dict key 碰撞（diff 恒 0），本报告已在写盘前修正为唯一内部 arm key 并重跑两次哈希一致（最终 C-JSON sha256 见文首表）。
- 模拟器校准与偏差声明：模拟器 legacy 自然生命周期闭合与账本真实净额的 `median_abs_diff=0.0`（剔除 Q4 防御后 mean abs diff=0.0383 USDT，最大差来自未建模的 Q4 防御或保本误标路径）。固定入场配对仅重放出场规则，假设 symbol/side/entry_price/quantity/stop_pct 与入场信号不因出场规则改变（忽略资金占用、组合敞口、冷却/互斥开仓变化等一般均衡反馈）→【推论】离线偏差声明；离线 exit_sim 未实现象限防御 Q3/Q4_DEFENSIVE 减仓/平仓及部分 quadrant 动态收紧规则；因此 H4 配对比较以模拟器内 control=legacy 为基准（同入场同路径同成本），账本真实 net_pnl_full 仅作参照；另外反事实模拟手续费/滑点口径为 exit_sim 锁定值（fee 5bps+slip 5bps 与配置常数一致，未含资金费）。
- 随机时点同持有期安慰剂（C-JSON `early_be_placebo`）：主 fill 随机安慰剂 mean_diff=-0.2514（有效抽样 21/23），`mfe_mirage_descriptive_flag=False`；第二 fill 安慰剂 mean=-0.1184。注意该安慰剂只抽一轮 `n=23` 小样本，分辨率有限，仅作描述参考。

### 7.2 V2_OOS_INTERIM 子集 early_be 描述性读数（`INTERIM_MONITOR_NON_CONFIRMATORY`）

| 场景 | interpretation_tag | 对数 | mean_diff | CI | sum_diff | 正/负/零差对数 |
| --- | --- | --- | --- | --- | --- | --- |
| H4_early_be_1r__paper_stop_exact_legacy_order | INTERIM_MONITOR_NON_CONFIRMATORY | 19 | -0.574 | [-1.5856, 0.4009] | -10.9053 | 1/2/16 |
| H4_early_be_1r__tp_first_and_open_gap_stress | INTERIM_MONITOR_NON_CONFIRMATORY | 19 | 0.1793 | [0.0, 0.6013] | 3.4075 | 1/0/18 |

### 7.3 冷却与熔断零漏放 / 口子 / 污染审计

- 源码规则与配置【配置声明+代码事实】：`post_initial_stop_cooldown`（4h 单次真初始止损，`scripts/run_live_dry_run.py:3145`）、`rolling_symbol_cooldown`（48h 窗口 >=2 次真初始止损冷却 24h，`scripts/run_live_dry_run.py:3169`）、`portfolio_stop_circuit`（最近 2 笔 `PAPER_CLOSE` 全为真初始止损熔断 2h，`scripts/run_live_dry_run.py:3194`）、`portfolio_daily_loss_circuit`（UTC 日 `position_realized_pnl` 合计 <= -30 USDT，`scripts/run_live_dry_run.py:3213`）。四者统一用 `is_true_initial_stop_close`，且 `apply_dry_run_decision_controls`（`scripts/run_live_dry_run.py:2956`）仅对 pre-control `action∈{PROBE,DIRECT}` 生效、把动作降级为 `WATCH`。
- 因果回放审计方法【代码事实+日志实跑】：对 W_all 内每条决策（唯一 `(symbol, processing timestamp)` 共 11021 条），只用 `recorded_at <= decision.timestamp` 已落盘的 `PAPER_CLOSE` 行与代码完全相同的窗口条件（`row.timestamp` 介于区间）重算 4 个谓词，再与实际 `reasons` 标签和最终 `action` 对照：
| 机制 | 实跑出现标签次数 | 标签真阳性 TP | 标签假阳性 FP | 漏放进最终 PROBE/DIRECT 次数 |
| --- | --- | --- | --- | --- |
| 4h 单次真初始止损冷却 | 1 | 1 | 0 | 0 |
| 48h>=2 滚动 24h 冷却 | 1 | 1 | 0 | 0 |
| 2h 连续 2 真止损组合熔断 | 0 | 0 | 0 | 0 |
| UTC 日亏损熔断（-30 USDT） | 4 | 4 | 0 | 0 |

- 标签触发详情（post/roll 标签在决策上实际打标共 2 条，动作均被降级或维持为非开仓）：
| 候选标的 | 决策 K 线 BJT | 处理墙钟 BJT | 触发标签 | 控制后动作 | 因果复算命中 |
| --- | --- | --- | --- | --- | --- |
| HYPEUSDT | 2026-12-27 00:30:00 | 2026-12-27 00:45:10 | SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN | WATCH | True |
| TAOUSDT | 2026-12-31 01:45:00 | 2026-12-31 02:00:10 | SYMBOL_POST_INITIAL_STOP_COOLDOWN | WATCH | True |
- **漏放=0（严格限于最终仍为 PROBE/DIRECT 的 26 条）、假阳性=0、无污染开仓**（BNB v1 回退项检查：`is_true_initial_stop_close(BNB行)=True`，BNB 行无 stop_provenance / stop_class_v2，is_true_initial_stop_close 第 4 优先级回退 reason=='INITIAL_STOP_HIT' 返回 True（源码见 code_locations.is_true_v1_fallback）；但 BNB 在冷却 4h 内无任何新主账本同标的开仓，故对实际开仓零污染【代码事实+日志实跑】。）。26 条最终 `PROBE/DIRECT` 信号中 3 条因 `SYMBOL_POSITION_ALREADY_OPEN` 未实际开仓，对应主账本 **23 笔** `PAPER_OPEN`（按 entry_time 落窗精确一致）。注意：因为冷却只拦截 pre-control 为 `PROBE/DIRECT` 的候选，许多处于冷却期但 score/gate 本就已 `NO_TRADE/WATCH` 的周期不会打冷却标签（不能拿冷却标签计数当'冷却触发市场信号次数'）。
- **冷却/熔断重放谓词审计边界（M-7）【代码事实】**：
  - ① 时间锚点边界【代码事实】：冷却/熔断窗口与阈值比较的时间锚点是平仓行 `row.timestamp`（平仓 K 线 bar 开盘时间，见 `recent_closed_trades`/`recent_closed_trades_all` 的 ts 过滤与 `latest_stop_ts` 取值，`src/observability/paper_trading.py:833`、`scripts/run_live_dry_run.py:3165`），而非落账墙钟 `recorded_at`（决策侧 until_ts 用决策 timestamp 墙钟）。因此 4h 冷却严格含义是「距平仓 bar 开盘 4 小时」而非「距实际平仓落账墙钟 4 小时」：若出现迟到补账且携带较早旧 `timestamp` 的平仓行，只要该行满足 `ts <= ts_wall` 被纳入，`ts_wall` 可能已越过 `timestamp + 4h` 从而使冷却立刻失效（【推论】边界情形；本窗 QNT 追赶腿为 TP2/TP3 止盈非初始止损，不触发真止损冷却，对冷却结果无影响）。
  - ② 日亏熔断累计口径边界【代码事实】：`position_realized_pnl` 是持仓累计已实现字段，且 `_portfolio_daily_loss_circuit_active` 经 `recent_closed_trades_all` 汇总时该方法仅保留 `PAPER_CLOSE`（`src/observability/paper_trading.py:856`，累加见 `scripts/run_live_dry_run.py:3223`）——`PAPER_REDUCE` 减仓行不直接入谓词列表，其盈亏通过后续最终 `PAPER_CLOSE` 行携带的持仓累计 `position_realized_pnl` 间接带入（若同日仅有 REDUCE 尚无 CLOSE，则该部分已实现盈亏当日暂不计入日亏熔断谓词）。本报告离线重放与生产代码公式完全一致。
  - ③「漏放 0」口径边界：上述 4 项「漏放 = 0」严格仅指信号级 pre-control 命中谓词后**最终动作仍为 PROBE/DIRECT** 的 26 条决策中无一漏拦，不代表被降级为 WATCH 的候选或其他 gate 环节未拦截，也不代表全部 NO_TRADE/WATCH 决策均带冷却标签。
- R-10 收紧冷却：R-10（立即收紧冷却上线）维持 NO-GO【纪律裁决】：现行冷却对最终 PROBE/DIRECT 漏放为 0，收紧冷却属改交易规则，须走预注册 OOS（且 prereg v2 将 H8 冷却候选列为 exploratory_only，带随机假止损时间戳安慰剂）。

### 7.4 AB `legacy` vs `trend_capture` 配对、整体对比与污染

| 子集与窗口 | A(legacy) n / sum | B(tc) n / sum | 配对数 / B 未配对 | 配对 mean_diff(B-A) | 95% CI | 簇数 / MDE | 配对四格(双赢/双亏/A亏B赢/A赢B亏) | Top1占正差和比例 | 解释标签 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| W_all_ALL_incl_mirror__W_all | 119 / -68.3362 | 121 / -112.2348 | 119 / 2 | -0.3589 | [-0.7921, -0.0485] | 65 / 0.9109 | 双赢17/双亏90/A亏B赢0/A赢B亏12 | 95.83% | DESCRIPTIVE_NON_CONFIRMATORY |
| W_all_ALL_incl_mirror__V2_OOS_INTERIM | 100 / -25.1564 | 102 / -67.4501 | 100 / 2 | -0.4111 | [-0.9348, -0.0374] | 53 / 1.0771 | 双赢16/双亏76/A亏B赢0/A赢B亏8 | 95.83% | INTERIM_MONITOR_NON_CONFIRMATORY |
| W_all_NON_MIRROR__W_all | 21 / -58.2214 | 23 / -98.6625 | 21 / 2 | -1.8693 | [-3.8051, -0.132] | 17 / 3.591 | 双赢6/双亏13/A亏B赢0/A赢B亏2 | 100%（1/1 笔） | DESCRIPTIVE_NON_CONFIRMATORY |
| W_all_MIRROR_ONLY__W_all | 98 / -10.1147 | 98 / -13.5723 | 98 / 0 | -0.0353 | [-0.0617, -0.0152] | 56 / 0.05 | 双赢11/双亏77/A亏B赢0/A赢B亏10 | 51.31% | DESCRIPTIVE_NON_CONFIRMATORY |

- **各子集正差集中度说明（M-6，按各子集实算分子/分母动态生成，与上表一致）**：
  - `W_all_ALL_incl_mirror__W_all`：本子集正差改善集中度（按本集实算）：Top1 正差 5.9317 / 全部 5 笔正差之和 6.1900 = 95.83%（右尾正改善集中于少数单）；非零负差 23 笔（合计 -48.9030），零差 91 笔，净差 sum_diff=-42.7131。
  - `W_all_NON_MIRROR__W_all`：本子集正差改善集中度（按本集实算）：Top1 正差 5.9317 / 全部 1 笔正差之和 5.9317 = 100.00%（仅 1 笔正差，正差 100% 单点集中）；非零负差 6 笔（合计 -45.1872），零差 14 笔，净差 sum_diff=-39.2555。
  - `W_all_MIRROR_ONLY__W_all`：本子集正差改善集中度（按本集实算）：Top1 正差 0.1325 / 全部 4 笔正差之和 0.2582 = 51.31%（右尾正改善集中于少数单）；非零负差 17 笔（合计 -3.7158），零差 77 笔，净差 sum_diff=-3.4576。
- **非镜像 21 对描述性配对剖析（I-3：探索性旁证，不作确认性「显著差于」结论）**：AB tc（B）相对 legacy（A）非镜像 21 对自然闭合配对：mean_diff=-1.8693、95% CI=[-3.8051, -0.132]、17 簇、MDE=3.5910 > |mean_diff|=1.8693（效应量低于本样本最小可检测效应，统计功效不足）。配对差值分布为 14 零差 / 7 非零差（其中 1 正、6 负）。负差最大两笔（NEARUSDT -17.8185、TAOUSDT -11.8580）绝对值合计 29.6765，占净差绝对值 |-39.2555| 的 75.60%（若占全部负差绝对值之和 |-45.1872| 则为 65.67%）。保本机制将 2 笔原本盈利持仓砍成亏损（ENAUSDT 5.0669→-1.2751（差 -6.3420）、UNIUSDT 6.3925→-1.5782（差 -7.9708）），合计差值 -14.3128（约 -14.31）。同时 AB trend_capture 臂绑定 `early_be_pilot` 等多因素共线（非 trend_capture 单变量效应），故该配对不作「trend_capture 显著差于 legacy」的推断性结论，仅作不支持切换的探索性旁证；R-16 NO-GO 红线维持不变。

未配对的 B（tc）臂持仓明细（在 A 臂 legacy 中找不到同键对齐信号）：
| 所属子集 | position_id | 通道 | exit_mode | B 净 net_full | B 开仓时间 BJT |
| --- | --- | --- | --- | --- | --- |
| W_all_ALL_incl_mirror__W_all | TAOUSDT:1798417800:SHORT | q1_trend_launch | trend_capture | -0.1043 | 2026-12-28 08:30:00 |
| W_all_ALL_incl_mirror__W_all | ENAUSDT:1798508700:LONG | main_probe | trend_capture | -1.0813 | 2026-12-29 09:45:00 |
| W_all_NON_MIRROR__W_all | TAOUSDT:1798417800:SHORT | q1_trend_launch | trend_capture | -0.1043 | 2026-12-28 08:30:00 |
| W_all_NON_MIRROR__W_all | ENAUSDT:1798508700:LONG | main_probe | trend_capture | -1.0813 | 2026-12-29 09:45:00 |
（注：`W_all_ALL_incl_mirror__V2_OOS_INTERIM` 的未配对 B 臂同样为上述 TAOUSDT:1798417800:SHORT 与 ENAUSDT:1798508700:LONG 两笔，属 INTERIM 子集。）
- 为什么 AB legacy 笔数远多于主账本：AB legacy 的 W_all 平仓 119 笔中有 98 笔是 channel=mirror_ab_sample（mirror_ab_notional=50 USDT 的镜像采样仓，未舍入净额合计 -10.1147 U），非镜像仓仅 21 笔（未舍入净额合计 -58.2214 U，为主账本同窗口 23 笔的子集）；因此 AB legacy 总平仓数（119）远大于主账本（23），不可拿 AB legacy 整体净值直接代表主账本。 主账本 vs AB legacy 非镜像 position 差集：`main 有而 AB legacy 无 = ['BNBUSDT:1798239600:LONG', 'ENAUSDT:1798508700:LONG']`，`AB legacy 有而 main 无 = []`。原因补充：BNBUSDT:1798239600:LONG 在 AB legacy 账本文件中 0 行（该臂当时未开此仓）；ENAUSDT:1798508700:LONG 亦 0 行。AB tc 臂非镜像 entry 集与主账本 23 笔完全一致（23/23），AB legacy 缺这 2 笔（大概率受其 98 笔镜像仓占用持仓槽位/互斥预算影响【推论】）。
- 装置污染残留：① 重启前污染——UNIUSDT:1798225200:SHORT（channel=q1_trend_launch，exit_mode=trend_capture，net=-0.1739，entry 12-26 03:00 BJT 重启前），机制 重启前旧代码未对实验臂强制 enforce_ledger_exit_mode，q1_trend_launch 通道配置 dry_run_q1_trend_launch_exit_mode=trend_capture 可让 legacy 臂单笔走 trend_capture；9814ae6 后 build_paper_exit_ab_ledgers 两臂 enforce_ledger_exit_mode=True，重启后 AB legacy 0 笔 trend_capture【代码事实+日志实跑】。 重启后 legacy 臂 tc-mode 笔数 = **0**。② ab_trend_capture 臂并非只改 legacy→trend_capture 单一变量：build_paper_exit_ab_ledgers 给该臂同时设置了 early_breakeven_enabled=mirror_ab_payoff_pilot_enabled=True（trigger_r=1.0），且臂内还混入 98 笔 trend_capture 的 mirror_ab_sample 仓。非镜像配对中 trend_capture 同时受到'趋势出场 + 1R 提前保本'两因素叠加（本窗已见 early_be 在 UNI/ENA 上将 +6.39/+5.07 变为负净值的模拟与实跑痕迹）。 ③ 自然生命周期全腿闭合配对为非确认性机制审计，且各子集样本小（非镜像仅 21 对）、MDE 大于效应点估计、B 臂多因素共线（非单变量效应），未按 H3 预注册确认性 Holm 规则读数；本报告不使用「显著差于」等确认性推断措辞，仅作探索性旁证，不能据此宣布 GO/PASS 或直接切换主账本 exit_mode（R-16 红线 NO-GO 不变）。

### 7.5 `gate_rejections` / `near_misses` 分母、多空偏斜与原因 Top N（不把计数当独立事件）

- 分母口径【日志实跑】：`gate_rejections.jsonl` 行单位是'标的×15m 评估周期且 action 为 NO_TRADE/WATCH'（同日已核对 `dec NO_TRADE+WATCH 数 = gr 行数`）。W_all 内（按墙钟 timestamp）`gate_rejections.jsonl` 共 **10995** 行，动作分布 `{'NO_TRADE': 9651, 'WATCH': 1344}`，与决策同键 `(symbol, timestamp)` 未匹配上数 0。同期 `decisions` 按处理时刻去重后动作分布 `{'NO_TRADE': 9651, 'WATCH': 1344, 'PROBE': 17, 'DIRECT': 9}`。
- 与 `summary.json` 会话计数区分：重启后本会话 `summary.decision_counts={'NO_TRADE': 8550, 'WATCH': 1186, 'PROBE': 15, 'DIRECT': 7}`（会话累计、重启清零），`gate_rejections_by_layer` 求和 **10360** > NO_TRADE+WATCH 数（9736），说明 layer dict 是多标签层原因累加而非互斥拒单笔数（精确层内累加点【未能确认】）；`summary.near_miss_count=326` 也是会话累计，本报告以 `.jsonl` 事件文件按 CUTOFF 过滤值为准。
- 多空偏斜【日志实跑】：gate 行有效方向分布 `{'SHORT': 5679, 'LONG': 5316}`（SHORT 略多于 LONG）；而 `near_misses.jsonl` W_all 共 **364** 行（按墙钟 timestamp 过滤 `< CUTOFF`），`intended_side` 分布 `{'SHORT': 111, 'LONG': 253}`，**LONG 占 69.51%**——多头因 `long_threshold_offset=10.0` 受额外阈值惩罚，大量高分多头被卡在 `SIDE_THRESHOLD_OFFSET_LONG(_10.00)` 与 probe gap 原因上。near-miss score 范围 min/中位/max = [70.0028, 80.19, 91.8]。
- Gate `primary_reason_v2` Top 15（原始标签，未去参数化）：
| primary_reason_v2 | 计数（非独立事件） |
| --- | --- |
| None | 3296 |
| SIDE_THRESHOLD_OFFSET_LONG | 3242 |
| SYMBOL_WATCH_ONLY | 1162 |
| SYMBOL_BLACKLISTED | 1124 |
| FIB_EXTENSION_EXHAUSTION_BLOCK | 1055 |
| SIDE_THRESHOLD_OFFSET_LONG_10.00 | 396 |
| SYMBOL_POSITION_ALREADY_OPEN | 183 |
| PROBE_BELOW_FIBONACCI_LOCATION_MINIMUM_GAP_3.0 | 119 |
| PROBE_BELOW_FIBONACCI_LOCATION_MINIMUM_GAP_6.0 | 62 |
| SYMBOL_DAILY_TRADE_BUDGET_USED | 61 |
| DAILY_TRADE_BUDGET_USED | 35 |
| PROBE_BELOW_ELITE_STRUCTURE_GATE | 33 |
| PROBE_LOW_SCORE_ELITE_VETO | 22 |
| PROBE_LOW_SCORE_QUALITY_VETO | 17 |
| DIRECT_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_2.0 | 17 |

- `reason_tags` 去参数化（`_数字` 替换为 `_<NUM>`）Top 15：
| 去参数化 tag | 命中行次 |
| --- | --- |
| SIDE_THRESHOLD_OFFSET_LONG_<NUM> | 3638 |
| SIDE_THRESHOLD_OFFSET_LONG | 3242 |
| SYMBOL_WATCH_ONLY | 1162 |
| SYMBOL_BLACKLISTED | 1124 |
| FIB_EXTENSION_EXHAUSTION_BLOCK | 1055 |
| PROBE_BELOW_FIBONACCI_LOCATION_MINIMUM_GAP_<NUM> | 242 |
| SYMBOL_POSITION_ALREADY_OPEN | 183 |
| PROBE_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_<NUM> | 163 |
| PROBE_BELOW_SCORE_MINIMUM_GAP_<NUM> | 91 |
| SYMBOL_DAILY_TRADE_BUDGET_USED | 61 |
| PROBE_BELOW_ELITE_STRUCTURE_GATE | 48 |
| DAILY_TRADE_BUDGET_USED | 35 |
| DIRECT_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_<NUM> | 29 |
| PROBE_LOW_SCORE_ELITE_VETO | 22 |
| Q1_SYMBOL_BLACKLISTED | 21 |

- `near_misses` `primary_reason` Top 10：
| primary_reason | 计数 |
| --- | --- |
| SIDE_THRESHOLD_OFFSET_LONG | 177 |
| SYMBOL_BLACKLISTED | 53 |
| SYMBOL_WATCH_ONLY | 35 |
| DIRECT_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_2.0 | 20 |
| SIDE_THRESHOLD_OFFSET_LONG_10.00 | 18 |
| SYMBOL_POSITION_ALREADY_OPEN | 16 |
| PROBE_LOW_SCORE_QUALITY_VETO | 7 |
| DIRECT_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_0.5 | 6 |
| DIRECT_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_3.5 | 5 |
| DIRECT_BELOW_FIBONACCI_LOCATION_MINIMUM_GAP_3.0 | 3 |

## 8. 未平仓持仓与生命周期异常（分析 7：QNT 追踪与 RB-06 闭环）

| 账本 | 截止 open_positions | 未实现盈亏 | 按 position_id 回放未平仓数 | 池外 external_symbols |
| --- | --- | --- | --- | --- |
| main | 0 | 0.0 | 0 | [] |
| ab_legacy | 0 | 0.0 | 0 | [] |
| ab_trend_capture | 0 | 0.0 | 0 | [] |
| scout_micro | 0 | 0.0 | 0 | [] |

- 结论：截止 CUTOFF（2027-01-01 15:15 BJT）四个账本 open_positions 全部 = 0、未实现盈亏 = 0、paper_positions.json 均为 {}、池外 external_symbols=[]；主账本 cohort 内窗口开仓未平仓数 = 0。无任何第二个 QNT 式掉出池脱管持仓，所有持仓止损字段有效（无未平仓持仓暴露）。 止损有效性：所有持仓均已闭合（无裸露未平仓仓位），出场行带 stop_price 与 v2 provenance（重启后）。
### 8.1 QNT 全生命周期追踪（脱管 → 离线影子 → 生产 R-05 追赶闭环）

- 基础档案【日志实跑】：`QNTUSDT:1796932800:SHORT`，SHORT **4x**，开仓时间 **`2026-12-11 04:00:00 BJT`**（`2026-12-10 20:00:00 UTC`，epoch `1796932800`），入场价 `117.93`，初始名义 `1643.8724` USDT，通道 `main_direct`。因换池（QNT 不在当前 17 池内）一度掉出池脱管。QNT entry_time 为 2026-12-11 04:00:00 BJT，远早于 W_ALL_LO（12-26 00:00 BJT），按 entry_time 切分不进 W_all/W_new 开仓 cohort；其追赶平仓腿只进 realized_pnl 桥接的 carry-in 部分。
| event | reason | price | net_pnl_full | net_pnl | entry_cost 摊分 | K 线时间 BJT | 落账墙钟 BJT | stop_provenance |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| PAPER_OPEN | - | 117.93 | - | - | - | 2026-12-11 04:00:00 | 2026-12-11 04:15:16 | - |
| PAPER_REDUCE | TP1_HIT | 116.375305224 | 7.3622 | 8.0197 | 0.6575 | 2026-12-11 04:45:00 | 2026-12-11 05:00:17 | - |
| PAPER_REDUCE | TP2_HIT | 115.33884204 | 11.5036 | 12.079 | 0.5754 | 2026-12-11 06:30:00 | 2026-12-26 16:00:17 | INITIAL |
| PAPER_CLOSE | TP3_HIT | 114.04326306 | 12.7363 | 13.1473 | 0.411 | 2026-12-11 07:00:00 | 2026-12-26 16:00:17 | INITIAL |

- QNT 全周期 `net_pnl_full` 合计 **31.602104 USDT**（含 12-11 TP1 腿与 12-26 追赶两腿）。窗口内追赶两腿：Σ`net_pnl_full` = **`24.2399336845`**，Σ出场侧 `net_pnl`（进入账本 `realized_pnl` 的增量）= **`25.2262571245`**。
- 与离线影子 `stages/qnt.json` 核对：`shadow leg_net_pnl_full_sum=24.239933684450314` vs 生产 `24.239933684450314`，**diff=0.00e+00**；`ledger_realized_pnl_delta` diff=**2.84e-14**。生产墙钟落账证据：`logs/2026-12/2026-12-26/runtime.out.06.log:410 === AI300_DRY_RUN cycle 1 @ 2026-12-26 08:00:10 UTC ===（=16:00:10 BJT）`、`logs/2026-12/2026-12-26/runtime.out.06.log:450 池外持仓管理(position-only): symbols=['QNTUSDT'] events=5 stale=0`。运行时 `events=5` 分解：main 2 腿（TP2 REDUCE +11.5036、TP3 CLOSE +12.7363 net_full）+ ab_legacy 2 腿（同 main）+ ab_trend_capture 1 腿（BE_STOP CLOSE net_full +11.3758）= 5 个账本事件；主账本 paper_trades.jsonl 只写 main 自身 2 腿。
- 会计桥接解释：建仓成本早在 12-11 OPEN 时已扣入账本 `realized_pnl`，所以本次追赶使 `realized_pnl` 增加的是出场侧 `net_pnl` 之和 **+25.2263**；而交易归因口径 `net_pnl_full` 再扣两腿摊分建仓成本后为 **+24.2399**。离线影子对比的'剔除旧冻结浮盈后的账面 equity 变化'为 `+18.5103`（`qnt.json` `book_equity_change_from_catchup_vs_stale_book`：旧快照浮盈字段 6.715915 已是扣估计平仓成本后的净值，毛利差/浮盈替换效应），该数值属于 `qnt.json` 冻结快照基线的离线口径，勿与 CUTOFF 最终 equity 直接混算。
- 性质标签：**`LIFECYCLE_CATCHUP_TRANSITION（生命周期追赶过渡，非策略 alpha）`**。QNT 两腿发生在 12-11 已止盈价位、迟至 12-26 16:00:17 BJT 因换池脱管被 R-05 position-only 补回放落账，属于历史生命周期债务清偿，不得包装成 12-26 后的新策略信号 alpha；它解释了 realized 桥接中一笔较大的正 carry-in（Σnet_pnl=+25.2263）而 cohort 净额不含它。RB-06 已在生产闭环。

## 9. 数据质量与健康（分析 8：stale/GAP/缺失、REST/WS、停机空窗、基线对比）

- 全局 K 线时间网格【日志实跑】：W_all 内已完成处理的 15m bar 开盘网格应有 **636** 个时间点，全局并集实到 **636** 个（缺失 **0**），全局相邻 kline_ts 间隔 >30min 的 GAP 数 **0**；`decisions` 处理周期时间戳相邻间隔 >30min 的次数 **0**。网格边界说明：636 为 `kline.timestamp ∈ [2026-12-26 00:00, 2027-01-01 14:45]`（BJT）的全局 K 线开盘网格；若按处理墙钟 cycle 时刻计则为 637 个（多 `00:00:10` 处理的窗前 `2026-12-25 23:45` 那根 bar），00:00 bar 在 00:15:10 处理（末根 14:45 bar 收盘 15:00、于 15:00:10 处理早于 CUTOFF 15:15:00；15:00 开盘 bar 于 15:15:10 处理晚于 CUTOFF，不计入应到网格）；`lag_minutes` 相对处理墙钟计算（若相对 15:45 bar 收盘则各减 15 分钟）。
- **但单标的层面发现 8 条陈旧缓存 K 线决策（重要新发现）**【日志实跑】：8 条决策行复用了 2026-12-26 15:30:00 BJT 的旧 K 线（开盘 epoch 1798270200；BNB 2、SOL 3、LTC 1、DOGE 1、XRP 1），处理时刻相对 kline.timestamp 滞后 2430–7710 分钟（40.5 小时至 5.35 天；lag_minutes 相对处理墙钟计算，若相对 15:45 bar 收盘则各减 15 分钟），单条处理 latency_ms 高达 10047–14568 ms（正常新鲜决策中位 281 ms）；这导致 5 个持续在池标的合计丢失 8 个互不相同的标的-bar 槽位（分布在 5 个标的、6 个全局处理时刻，各自 kline 集合缺 1–3 根；而全局 K 线开盘时间网格 636 是全局时间并集，因其他 12 个标的在每个槽位正常产出新鲜 bar，全局并集仍为 636/636）。动作分布为 NO_TRADE 7 条、WATCH 1 条（LTC score=72.59），0 条 PROBE/DIRECT → 0 笔主账本交易直接开在这 8 条陈旧 K 线信号上。日志中只有 1 行（12-28 文件第 1 行 BNB 12-28 08:00:10）保留了 warmup 对象（含 cache_fallback=True、error='TimeoutError'），其余 7 条 warmup 为 null —— 这【不是】其余 7 条未触发回退的证据，而是 lean 模式 writer 只保留每个实例首行 warmup 的落盘裁剪（详见 stale_cache_source_mechanism）。各日 summary.data_health 快照与 CUTOFF health.data_status 均为 'OK'（cycle 局部变量每轮重置且无跨轮持久累积）。
| symbol | 处理时刻 BJT | kline 时间 BJT（陈旧值） | 滞后分钟数 | action | score | latency_ms | 日志 warmup 值 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| BNBUSDT | 2026-12-28 08:00:10 | 2026-12-26 15:30:00 | 2430.17 | NO_TRADE | 48.0 | 10252 | cache_fallback=True, error=TimeoutError |
| LTCUSDT | 2026-12-28 08:00:10 | 2026-12-26 15:30:00 | 2430.17 | WATCH | 72.59 | 14568 | None（lean 裁剪） |
| SOLUSDT | 2026-12-28 09:00:10 | 2026-12-26 15:30:00 | 2490.17 | NO_TRADE | 56.59 | 10107 | None（lean 裁剪） |
| SOLUSDT | 2026-12-28 17:00:10 | 2026-12-26 15:30:00 | 2970.17 | NO_TRADE | 56.59 | 11087 | None（lean 裁剪） |
| BNBUSDT | 2026-12-31 01:00:10 | 2026-12-26 15:30:00 | 6330.17 | NO_TRADE | 48.0 | 10063 | None（lean 裁剪） |
| DOGEUSDT | 2026-12-31 09:00:10 | 2026-12-26 15:30:00 | 6810.17 | NO_TRADE | 35.0 | 10104 | None（lean 裁剪） |
| SOLUSDT | 2027-01-01 00:00:10 | 2026-12-26 15:30:00 | 7710.17 | NO_TRADE | 56.59 | 10047 | None（lean 裁剪） |
| XRPUSDT | 2027-01-01 00:00:10 | 2026-12-26 15:30:00 | 7710.17 | NO_TRADE | 41.0 | 12387 | None（lean 裁剪） |

**陈旧缓存回退与健康不报警的源码机制（I-2，按真实源码与实测重写）**：
  1. **为什么 8 条里只有 1 条 `warmup` 非空（`warmup=None` 不是未回退证据）** 【代码事实+日志实跑】：lean 模式下 `DecisionAuditWriter` 只在实例第 1 行保留完整 `warmup`，其余行写 `payload["warmup"] = None`（`src/observability/decision_audit.py:161`–`src/observability/decision_audit.py:165`，实例初值 False 在 `src/observability/decision_audit.py:104`）；`_warmup_written` 按 writer 实例重置：新进程启动（首次落盘）与跨 UTC 日目录新建 writer（`scripts/run_live_dry_run.py:317`）都会各保留 1 行。实测全窗按 `(symbol, timestamp)` 去重的 11021 条决策中 `warmup=None` 高达 11013 条，非空仅 8 条（窗口内 UTC 日文件首行 7 条 + 12-26 15:52:16 重启后首行 `2026-12-26 16:00:10`；12-25 UTC 日首行在窗口起点前）。12-28 文件第 1 行恰好是陈旧回退标的 BNB（`TimeoutError`、`cache_fallback=True`），第 2 行是新鲜标的 XRP（`warmup=None` 但 kline 新鲜、latency_ms=2514），同 cycle `08:00:10` 的 LTC 陈旧行因非首行而 `warmup=None`。结论：其余 7 条陈旧行 `warmup=None` 完全是 lean 首行裁剪所致，绝不能反推为「未触发 cache_fallback」。
  2. **静态缓存回退机制与旁证（异常类名分级标注）** 【代码事实+日志实跑】主机制 + 【推论/未能确认】逐行异常类名：主循环启动时静态预热 `warmup_state = warmup_symbols(...)`（`scripts/run_live_dry_run.py:260`）后只读使用，经 `:609`（`scripts/run_live_dry_run.py:609`）传入 `build_context`；当抓取公共行情抛异常进入回退分支（`scripts/run_live_dry_run.py:4082`）时，使用启动时静态 `warmup_history` 调 `public_market_context`（`scripts/run_live_dry_run.py:4084`），设 `debug['warmup']['cache_fallback']=True`（`scripts/run_live_dry_run.py:4085`）、`error=exc.__class__.__name__`（`scripts/run_live_dry_run.py:4086`），影子状态机算得 DEGRADED_CACHE 并随 `return context, 'DEGRADED', debug` 返回（`scripts/run_live_dry_run.py:4098`），主循环把 `context_health` 写入当轮 `data_health`（`scripts/run_live_dry_run.py:613`）。8 条陈旧行 `kline.timestamp` 全部等于启动时（15:52:16 前最后一根已收盘 15m bar）开盘时间 `1798270200`（2026-12-26 15:30 BJT），证明复用了启动静态缓存末根 bar。旁证：同标的多次回退的 score 与 `entry_context.atr_pct` 逐位完全相同（如 SOL 3 次 score=56.59、ATR=0.003654359254334603），且 latency_ms 全部在 10047–14568 ms 高位（正常新鲜决策 p5–p95=235–435 ms、中位 281 ms，重算静态长窗口指标耗时特征一致）。逐行异常类名边界：只有 BNB 首行落盘记录了 `TimeoutError`；其余 7 条因 lean 把 `warmup` 置 null，其具体异常类名（是否同为 TimeoutError 或其他网络异常）【未能确认】，「高置信同走 `build_context` 静态缓存回退分支」属【推论】（由相同末根 bar、相同 score/ATR、高 latency 与 DEGRADED 分支代码共同支撑）。
  3. **`data_health` 为何快照不报警（每轮重置 + 无跨轮持久化）** 【代码事实+日志实跑】：`data_health` 是 `run_live_dry_run.py` 主循环的局部变量（非 `self.data_health` 成员属性）：启动赋 `'OK'` 后每轮 cycle 开头在 `scripts/run_live_dry_run.py:307` 重置为 `'OK'`，轮内遇标的 `result.data_health != 'OK'` 在 `scripts/run_live_dry_run.py:389` 粘滞更新（以及 `context_health` 非 OK 时在 `scripts/run_live_dry_run.py:613` 更新），但只粘滞到当轮结束。当轮结束同一个局部变量同时传给 `write_health`（调用 `scripts/run_live_dry_run.py:467`、实参 `scripts/run_live_dry_run.py:471`）和 `write_summary`（`scripts/run_live_dry_run.py:551`）；`health.json` 内 `data_health` 字段（`scripts/run_live_dry_run.py:4701`）与 `data_status` 字段（`scripts/run_live_dry_run.py:4723`，`'OK' if str(data_health).upper()=='OK' else str(data_health)`）以及日 `summary.json` 的 `data_health` 都由此单轮变量写入。由于日 `summary.json` 每轮覆盖写，历史日快照保留的是当天最后一轮的 `'OK'`；CUTOFF `health.json` 也是最后一轮 `'OK'`。单轮 DEGRADED 没有任何跨轮持久累积/计数，15 分钟后下一轮一旦正常就被 `'OK'` 覆盖抹除。
  4. **影子字段为何没落盘 / `status_counts` 为何为空** 【代码事实+日志实跑】：回退分支虽在 `debug['market_data_health_shadow']` 生成了 `DEGRADED_CACHE` 影子状态（`scripts/run_live_dry_run.py:4094`），但主路径 `evaluate_symbol_in_cycle` 组装 `decision_payload`（`:622-647`）只拷贝了 `warmup`（`scripts/run_live_dry_run.py:628`）和 `kline`（`scripts/run_live_dry_run.py:629`），**未拷贝** `market_data_health_shadow`。只有 `q1_green_channel`（`scripts/run_live_dry_run.py:702`）与 `q1_policy`（`scripts/run_live_dry_run.py:739`）分支调用 `enrich_decision_payload`（定义 `scripts/run_live_dry_run.py:1108`）时才在 `scripts/run_live_dry_run.py:1148` 把该字段写入 payload。实测 12-28 决策文件 1632 行中仅 11 行带顶层 `market_data_health_shadow`；全窗去重决策 11021 行中也仅 41 行带该字段（origin/action 分布 `{'primary|NO_TRADE': 30, 'q1_green_channel|PROBE': 8, 'q1_green_channel|WATCH': 3}`），包括 BNB 在 12-28 08:00:10 的回退行本身也不在主落盘字段里。另一方面，summary 与 health 里的 `market_data_health_shadow_pool_external`（`scripts/run_live_dry_run.py:505`）只汇总 `pool_external_audit.per_symbol`（池外持仓标的），池外持仓标的为 0 时 `status_counts` 恒为 `{}`；而 `scripts/run_live_dry_run.py:517` 的注释性字段声称池内标的影子位置在 `decisions payload market_data_health_shadow`，这一说法对未走 q1 enrich 的主路径行并不成立。

- 持续在池 17 标的单标的 K 线齐全率：期望 10812 根 symbol-bar（17×636），实到新鲜 K 线 **10804** 根（**99.926%**），缺失恰好 **8 个互不相同的标的-bar 槽位**（发生在 **6 个全局处理时刻**，由上表 8 条陈旧缓存决策顶替导致，其余 12 只标的缺失为 0；而 636 是全局 K 线时间并集，每个缺失时间槽位都有其他正常标的产出该时间 bar，所以全局时间并集仍是 636/636，两者不矛盾）。`lag_minutes` 相对处理墙钟计算（若相对 15:45 bar 收盘则各减 15 分钟）。各标的缺失清单：
| 标的 | 缺失新鲜 bar 数 | 缺失 bar 开盘时间 BJT |
| --- | --- | --- |
| BNBUSDT | 2 | 2026-12-28 07:45:00、2026-12-31 00:45:00 |
| DOGEUSDT | 1 | 2026-12-31 08:45:00 |
| LTCUSDT | 1 | 2026-12-28 07:45:00 |
| SOLUSDT | 3 | 2026-12-28 08:45:00、2026-12-28 16:45:00、2026-12-31 23:45:00 |
| XRPUSDT | 1 | 2026-12-31 23:45:00 |
掉出池的 3 标的说明：XLM/VVV/PAXG 在重启前活跃池段各有 63 根 kline（00:00–15:30 BJT），符合 15:52:16 BJT 重启换池时点，非数据丢失。
- 健康盲区评估：R-18/R-19 对「池内标的陈旧缓存回退」存在落盘留痕与持久报警双重盲区【代码事实+日志实跑】：① 回退时确实返回 `DEGRADED` 并计算 `DEGRADED_CACHE` 影子状态，但 `data_health` 每轮重置为 `'OK'` 且无跨轮持久化，单轮 DEGRADED 在 15 分钟后被下一轮 `'OK'` 覆盖，`summary.json`/`health.json` 日末或截止快照均显示 `'OK'`；② lean writer 把每个实例非首行的 `warmup` 置 `None`，掩盖了其余 7 条回退行的 `cache_fallback`/`error` 明细；③ 主路径 payload 组装不拷 `market_data_health_shadow`（仅 q1 分支写入），而 `market_data_health_shadow_pool_external` 只统计池外持仓标的（池外 0 时 `status_counts={}`）。因此 R-18 影子状态机对池内陈旧回退既未在 decisions 全量留痕，也未在 summary/health 形成可事后发现的持久报警。R-19 硬数据门保持 `hard_gate_enabled=False`（符合预注册「影子周未完成不开硬门」约束，R-19 维持关闭正确，不能据此提前开启硬门）。
- `consecutive_green_count` 字段含义提醒：`health.json` 中的 `consecutive_green_count`（具体数值随 VPS 后续覆写 `health.json` 持续递增而变化，只读核对时为动态值）只是同一 health 文件既有计数无条件递增的写入次数计数，并不代表连续 N 轮全绿，不能作为健康反证【代码事实】：`write_health` 每次从旧 `health.json` 读出 `prev_consecutive_green`（`scripts/run_live_dry_run.py:4635`），随后无任何绿/红条件判断直接写入 `prev_consecutive_green + 1`（`scripts/run_live_dry_run.py:4736`）——单轮 `DEGRADED` 或其他非绿状态不会在 `write_health` 内将其清零，仅在 `health.json` 缺失或解析异常（初值 0 见 `scripts/run_live_dry_run.py:4627`，读取异常回退块紧邻该初始化段）时才重新从 1 计。
- 停机空窗与重启边界【日志实跑】：12-26 15:45:10 BJT（重启前最后处理）→ 16:00:10 BJT（重启后 cycle 1），间隔正常 15m，重启停机空窗 < 1 分钟（process_start 15:52:16 BJT），无 >30min decisions 停机空窗【日志实跑】。与上期对比：本窗 6.64 天连续运行无停机断流（对比上期 W_full 因 3 次 process_start 反复中断 OOS 时钟，本窗重启次数为 1 且再未重启）（上期 W_full 内有 3 次 process_start、跨 3 个池/运行版本；本期仅 1 次且开启 v2 正式窗口）。
- REST / WS / 异常精确扫描【日志实跑】：扫描 30 个窗口内 runtime 文件块（至 CUTOFF 截断），结果计数 **`{'ERROR_word': 0, 'HTTP_4xx_5xx': 0, 'POSITION_STALE_OR_stale_pos': 0, 'Timeout_or_timeout_err': 0, 'Traceback': 0, 'WARN_word': 0, 'exit_mode_reset_warn': 0, 'websocket_error_reconnect': 0}`**。Traceback、HTTP 429/500/502/503/504、WARN、ERROR、持仓标记 stale、`exit_mode reset` 警告、WebSocket 错误/重连关键字均为 **0**。runtime.out 中未打出 TimeoutError 关键字（计数 0）；decisions.jsonl 共 8 条陈旧 kline 回退行，其中仅 1 条（12-28 文件第 1 行 BNB）因 lean writer 保留首行 `warmup` 而留下 `warmup.error='TimeoutError'`，其余 7 条 `warmup` 被 lean 置 null 故异常类名【未能确认】——说明超时/网络异常被数据层捕获静默回退，且未写 WARN/ERROR 到 stdout/stderr 日志（属静默降级点）。
- `data_health` 快照与单轮健康字段口径：【代码事实】`data_health` 为 `run_live_dry_run.py` 主循环 cycle 局部变量（每轮开头重置 `'OK'` 见 code_locations.data_health_reset_cycle，轮内粘滞见 code_locations.data_health_sticky_in_cycle），当轮结束同时写入 `health.json`（data_health/data_status）与日 `summary.json`（data_health）；两者均只反映最近一轮 cycle 状态而非跨轮持久健康指标，单轮 DEGRADED 15 分钟后被覆盖。
- Healthcheck 成本字段状态【日志实跑】：`health.json` 的 `criterion_hash=9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4`（已是 v2 hash），但 `cost_state=NOT_RUN`、`strategy_verdict=NOT_RUN`、`cost_headroom=None`、`n_trades/n_clusters=None`、`data_status=OK`。R-02/INT-P01 仅部分落地：health.criterion_hash 已更新为 v2 有符号判据 hash（9b3a17ef...），但运行期 cost_state 与 strategy_verdict 仍为硬编码 NOT_RUN、cost_headroom/n_trades/n_clusters/n_eff/CI 全为 null、cost_result_input_status=NOT_PROVIDED；health.json 顶层 config_sha256/model_version/exit_mode/criterion_rule_version 为 null。离线成本判据已修好，但运行期 health 实算成本写入与 liveness/readiness 独立字段暴露未完成。

### 9.1 与上期 W_full 及 12-12 基线横向对比

| 窗口/基线 | n | 净额 | 胜率 | PF | 双边成本 | 有符号 headroom / 状态 | 95% mean CI | score rho | 窗口内重启数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 12-12 基线（12-12 重启后） | 43 | 0.25 | 0.3023 | 1.001 | 60.41 | 旧无符号参考 0.0041 / NO_EDGE（现代口径粗估 0.0041） | [-3.45, 4.42] | -0.031 | 1（起点重启） |
| 上期 W_full（含旧 abs 假 PASS 标注） | 26 | -92.8033 | 0.1923 | 0.3356 | 45.3507 | signed=-2.046348 / NEGATIVE_EXPECTANCY（旧发布 abs 2.0463 PASS 已作废） | [-6.6697, -0.6591] | 0.1478 | 3 |
| 本期 W_all（跨 v2 描述） | 23 | -62.7701 | 0.347826 | 0.5998 | 39.985815 | signed=-1.569808 / NO_EDGE_OR_COST_BOUND | [-8.5204, 2.8184] | 0.0568 | 1 |
| 本期 W_new（跨 v2 描述） | 21 | -62.5363 | 0.380952 | 0.6007 | 39.746528 | signed=-1.573378 / NO_EDGE_OR_COST_BOUND | [-8.9836, 3.073] | 0.0448 | 1（起点在重启后） |
| PRE_V2_OVERLAP（预注册前） | 4 | -41.8485 | 0.0 | 0.0 | 5.981707 | signed=-6.996081 / UNDERPOWERED | [-20.8074, -0.1169] | 0.2 | 1 |
| V2_OOS_INTERIM（非确认性） | 19 | -20.9216 | 0.421053 | 0.8181 | 34.004107 | signed=-0.615265（非确认性描述）/ NO_EDGE_OR_COST_BOUND（非确认性） | [-6.9813, 4.5105] | 0.0088 | 0（段内未重启） |

## 10. OOS 样本资格与 H1 裁决（分析 9）

> **裁决横幅**：V2_OOS_INTERIM = INTERIM_MONITOR_NON_CONFIRMATORY；W_all / W_new = 跨 v2 起点切分，仅作账本对账与描述性归因；PRE_V2_OVERLAP = 预注册前描述性基线。
| 样本段 | 定义 | 已知/本算事实 | 能否作当前确认性 OOS | 原因 |
| --- | --- | --- | --- | --- |
| S1 | [12-19 00:00:00, 12-20 23:21:35) BJT（lo=1797609600, hi=1797780095） | n=6, net=-3.8633 USDT（12-20 重启前第一段） | 否 | 历史子段 n=6，样本极小且事前未锁定 |
| S2 | [12-20 23:21:35, 12-25 06:02:14) BJT（lo=1797780095, hi=1798149734） | n=15, net=-79.7084 USDT（最长单一进程段） | 否 | 已观测历史单进程段，EXPLORATORY，非事前锁定 |
| S3 | [12-25 06:02:14, 12-26 12:00:22] BJT（lo=1798149734, hi=1798257622） | n=5（仅 4 个 symbol\|utc_day 簇）, net=-9.2316 USDT | 否 | n=5 且 n_blocks=4<10，UNDERPOWERED（既不能记 PASS 也不能记 FALSIFIED） |
| W_full_prev | 12-19 00:00 至 12-26 12:00:22 BJT（上期报告口径含端点） | n=26, net=-92.8033, signed=-2.0463, n_blocks=22（旧报告 abs PASS 系 bug，已修复） | 否 | 跨 3 个运行/池版本、含装置污染与预注册前观测，纯描述性基线 |
| W_all / W_new | W_all=[12-26 00:00, 01-01 15:15) BJT；W_new=[12-26 12:00:22, 01-01 15:15) BJT | W_all n=23 net=-62.7701；W_new n=21 net=-62.5363 | 否 | 起点早于 v2_start_ts（16:00 BJT）与 locked_at（14:49:10 BJT），跨预注册锁定/重启点，仅作账本对账与描述归因 |
| PRE_V2_OVERLAP | [12-26 00:00:00, 2026-12-26 16:00:00) BJT | n=4, net=-41.8485, n_blocks=4 | 否 | 全部位于 v2_start_ts 之前的预注册前基线段（PRE_V2_DESCRIPTIVE_BASELINE_NON_OOS） |
| V2_OOS_INTERIM | [v2_start_ts=1798272000, CUTOFF=1798787700) BJT | n=19（8 盈 11 亏）net=-20.9216, n_blocks=15（描述性） | 否 | 唯一位于正式 W_v2 积累期内的子段，但属未到期中段（5.96875/14 天），只能作 INTERIM_MONITOR_NON_CONFIRMATORY 监控，不可确认性判定 |

- **H1 能否现在判定**：`False`，正式状态 = **`NOT_JUDGABLE_UNMATURED_INTERIM_WINDOW（禁止宣布 GO/PASS/FALSIFIED；到 readout_ts 一次性读数）`**。
- **欠多少样本/时间**：v2 预注册为固定 14 天行政窗口，'欠多少'首先是欠时间而非可主观追加的交易笔数：距 end_ts（2027-01-09 16:00 BJT）还欠 8.03125 天（8 天 0 小时 45 分）的开仓积累期，距 readout_ts（2027-01-11 16:00 BJT）还欠 10.03125 天（10 天 0 小时 45 分）。指标门槛层面：hard_min_blocks=10 在中段簇数上已达 15（仅描述），但 MDE=9.85 USDT 远高于 target_effect=1.4048（约需当前簇均值标准差不变时 n_eff≈657.4 才够，仅【推论】数量级参考，非官方笔数门槛），且当前点估计 mean=-1.1011<0、signed_headroom=-0.6153<1、95% CI [-6.9813, 4.5105] 跨 0；按有符号规则点估计非正先触发 NO_EDGE_OR_COST_BOUND（reason=NEGATIVE_EXPECTANCY），funding 实测仍 NOT_RECORDED_V1 不在白名单（压力 3bps/8h 口径 mean 更负）。上述中期状态绝不可写成'已证伪'或'已 PASS'，最终只能在 readout_ts 按锁定规则与 Holm p_adj（seed 预注册 20261226、n_boot=10000）判定。
- **能否支持转正（GO / LIVE）**：`False`。阻塞项：① v2 确认性窗口未到期；② 账面净期望与 signed_headroom 中期仍为负且 funding 未实测达标（RB-04）；③ R-19 数据硬门影子周未完成（RB-05）；④ 交易规则参数 0 改动（保持 regime_shadow 既有参数锁定）。 H4/H5 补充：H4 只做了离线固定入场描述性配对（见 C-JSON），未跑确认性 Holm p_adj；H5（r_pct=0.006 固定风险 sizing）本报告未做线上改动，固定入场/固定名义口径下不替代官方 H5 MTM 配对读数，留待到期一次性读数。

## 11. 上期 P0/P1（R 项、INT-P 项）与收口 RB 阻塞项闭环状态

来源：reports/strategy_optimization/20261226T074244Z-closure/receipt_20261226.json（generated 2026-12-26T07:44:24Z，engineering_status=DONE, strategy_verdict=NO_GO, readiness_status=FAIL）。
### 11.1 收口报告 RB-01 ~ RB-08 状态

| ID | 事项 | 当前状态 | 证据与说明 |
| --- | --- | --- | --- |
| RB-01 | VPS 部署与受控重启未执行 | CLOSED_IN_RUNTIME | 12-26 15:52:16 BJT 发生唯一 process_start（runtime.out.06.log:396），manifest git_commit=9814ae6、main_ledger_exit_mode_guard=LOCKED_TO_CONFIG、lifecycle_caliber_version=exit-reason-v2；窗口后未再重启（RB-07 的 14 天时钟不再被重启截断） |
| RB-02 | VPS 实时状态只读核查缺失 | PARTIALLY_CLOSED_VIA_SYNCED_ARTIFACTS | 通过同步下来的 manifest、summary.dry_run_assumptions、runtime.out 与账本文件核实：ab_switch_state 在 summary 为 {}、本地无 ab_switch_state.json、paper_ab_switch_state 空、无 exit_mode reset WARN、main 全 legacy；但 VPS 本地完整文件路径与未提交 dirty diff 原文无 SSH 仍【未能确认】 |
| RB-03 | 策略经济资格未通过（负期望 NO_GO） | STILL_NOT_ESTABLISHED_NEGATIVE_DESCRIPTIVE | W_all 净 -62.7701、signed_headroom=-1.5698、状态 NO_EDGE_OR_COST_BOUND（旧 abs PASS 已修复不再假绿）；v2 正式 OOS 未到期，live_permission=false 不变 |
| RB-04 | funding 未实测、压力路径未过 | STILL_OPEN | cost_caliber 仍 FUNDING_RATE_VERSION=NOT_RECORDED_V1；W_all 压力 3bps/8h 后有 5 笔跨资金费边界、额外成本 1.6056 USDT，压力净均值 -2.7989 仍为负，funding_status=STRESS_BOUND_OK 下 status 仍 NO_EDGE_OR_COST_BOUND |
| RB-05 | R-19 数据硬门影子周未完成 | STILL_OPEN_HARD_GATE_OFF_CORRECTLY | health 快照 market_data_health_shadow_pool_external.hard_gate_enabled=False、status_counts={}；保持关闭符合纪律，但本窗发现池内 8 条陈旧缓存 kline 决策未使 data_health 变红，影子状态覆盖仍待 R-18 补齐 |
| RB-06 | QNT 池外持仓未在生产追平 | CLOSED_IN_PRODUCTION | 重启后 cycle 1（16:00:10 BJT）由 update_pool_external_positions 完成追赶，16:00:17 BJT 落账 TP2 REDUCE + TP3 CLOSE 两腿，Σnet_full=+24.2399、Σnet_pnl=+25.2263 与 stages/qnt.json 逐位一致；标 LIFECYCLE_CATCHUP_TRANSITION 非 alpha |
| RB-07 | v2 确认性 OOS 尚未开始积累样本 | IN_PROGRESS_INTERIM_NON_CONFIRMATORY | 正式积累期已开始（v2_start_ts=12-26 16:00 BJT），至 CUTOFF 已过 5.96875/14 天（42.63%）；当前为 INTERIM_MONITOR_NON_CONFIRMATORY，H1/H4/H5 确认性结论仍禁止提前宣布，到期日 2027-01-09 16:00 BJT，读数日 2027-01-11 16:00 BJT |
| RB-08 | 旧负控业务断言真红率 48/53 非 100% | UNCHANGED_OFFLINE_TEST_DEBT | 属离线测试基线状态（9814ae6 receipt 锁定值），本窗口运行不改动测试断言；本次未重跑 pytest（离线归因只读纪律） |

### 11.2 上期 R-00 ~ R-23 优先级项状态

| ID | 优先级 | 事项 | 当前状态 | 证据与说明 |
| --- | --- | --- | --- | --- |
| R-00 | P0 | 封堵主账本 paper_ab 自动热切暗门 | VERIFIED_CLOSED_IN_PRODUCTION | enforce_ledger_exit_mode=True、运行时偏离复位、auto_switch 仅 shadow_only；重启后新开 main 19/19 笔 legacy（W_new 21 笔亦全部 legacy）、0 复位 WARN |
| R-01 | P0 | cost_headroom 有符号化与统一优先级 | VERIFIED_FIXED_OFFLINE | classify_cost_headroom criterion_rule_version=cost-sign-rule-v2-20261226；旧 W_full 重算由旧报告假 PASS(2.0463) 精确变为 NEGATIVE_EXPECTANCY(-2.0463)，与 prereg known_facts 一致 |
| R-02 | P0 | healthcheck 白名单与运行期异步成本写 health | PARTIAL_RUNTIME_COST_STILL_NOT_RUN | health criterion_hash 已是 v2（9b3a17ef），但 cost_state/strategy_verdict 仍 NOT_RUN、cost_headroom/n_trades/CI 仍 null；VPS cron healthcheck 实际命令参数【未能确认】 |
| R-03 | P0 | 离线通道×名义/成本分层标准报告 | DONE_IN_THIS_REPORT | 本报告含通道×杠杆/成本、cost_over_risk、有符号 headroom、funding 三口径压力与敏感性 |
| R-04 | P1 | INITIAL_STOP_HIT 保本误标修复与 provenance | VERIFIED_IN_PRODUCTION_POST_RESTART | 重启后新开 19 笔全部带 stop_class_v2（19/19）、0 误标；W_new 21 笔中 19 笔带 v2 字段、另 2 笔为重启前已开已平 legacy 真止损（无 v2 字段）；全 W_all 仅重启前 1 笔误标（上期 4 笔） |
| R-05 | P1 | 池外持仓出场管理 position-only | VERIFIED_IN_PRODUCTION | enabled=True/allow_open=False，QNT 追赶成功且零 stale，期末 external_symbols=[]、open_positions=0 |
| R-07a | P1 | 池成员变更分层报告 | DONE_IN_THIS_REPORT | pool_version_at_entry / in_pool_at_entry 分层已入 cuts_W_all 与明细字段 |
| R-08 | P0/红线 | 放宽初始止损 | NO_GO_UNCHANGED_REDLINE | 红线未动；本窗止损宽 1.25x 离线配对 CI 跨 0 且多口径不稳，继续 NO-GO |
| R-09 | P1 | 止损触发来源 vs 执行假设分表 | PARTIAL_DATA_BASIS_AVAILABLE | 本报告区分 provenance 与修正原因；H4 early_be 跳空/穿价压力通过第二 fill assumption（tp_first_and_open_gap_stress）并列披露；但止损 0.75x/1.25x 宽度变体仅在 paper_stop_exact_legacy_order 主 fill（恒为 stop_price，含 min/max stop 截断）下评估，未施加跳空穿价第二 fill 压力，紧止损尾部风险可能被低估（见 §7.1） |
| R-10 | P1/NO-GO | 立即收紧冷却上线 | NO_GO_MAINTAINED | 现行冷却对最终 PROBE/DIRECT 漏放 0；收紧属交易规则变更，禁止直改 |
| R-14 / H5 | P2 | 同风险预算 sizing | EXPLORATORY_ONLY_NOT_CHANGED | risk_first_sizing_enabled=False 未改；留待 v2 到期确认性 H5 |
| R-15b / H4 | P2 | early_be_1r 固定入场配对 | EXPLORATORY_ONLY_NEGATIVE_PRIMARY | 离线主口径 mean_diff=-0.4741、CI 跨 0、正差 100% 集中 1 笔，右尾保留 0.909、左尾 -5.71；不支持上线，留待 v2 到期确认性读数 |
| R-16 | P0/红线 | 切 trend_capture 为主账本出场 | NO_GO_MAINTAINED_AND_VERIFIED | 主账本 100% 未切（重启后全 legacy）；离线 trend_capture profile 反事实 mean_diff=-0.7064 方向不支持切换；AB tc 非镜像自然闭合 21 对描述性 mean_diff=-1.8693（CI [-3.8051,-0.1320]、17 簇 MDE 3.591>效应绝对值功效不足、14 零/7 非零、右尾砍亏且多因素共线，仅作探索性旁证不作确认性「显著差于」结论），R-16 NO-GO 红线维持 |
| R-17 | P1 | AB 实验装置去污染 | MOSTLY_VERIFIED_RESIDUAL_CONFounding_NOTED | 两臂 enforce_ledger_exit_mode=True 生效（重启后 legacy 臂 0 tc-mode）；残余注意：legacy 臂 W_all 有 1 笔重启前 tc-mode、镜像 50U 仓占槽导致两臂入场集不齐，tc 臂绑定 early_be_pilot=True 多因素共线 |
| R-18 | P1 | 15m LIVE/STALE/GAP 采集与状态修正 | OPEN_WITH_NEW_EVIDENCE | 发现池内 8 条决策复用 12-26 15:30 启动静态缓存 kline（lag 至 7710 分钟、latency 10047–14568ms）；仅因 lean 首行保留机制在 1 条 BNB 行看到 warmup TimeoutError（其余 7 条 warmup=None 非未回退证据）；主路径未落 market_data_health_shadow，data_health 每轮重置 OK 无跨轮持久报警 |
| R-19 | P1 | 数据健康硬门接拒开新仓 | NOT_ENABLED_SHADOW_INCOMPLETE_AS_REQUIRED | r19_hard_data_gate_enabled=False / health hard_gate_enabled=False；预注册 r19_hard_data_gate_enabled=false 一致，未提前开硬门 |
| R-20 | P1 | 信号级随机入场安慰剂/负控 | NOT_RERUN_IN_THIS_ATTRIBUTION | 沿用 closure receipt 正控 20/20、负控业务红 48/53 记录；本窗做 early_be 出场时点安慰剂（mfe_mirage=False，样本分辨率有限） |
| R-21a / R-22 / R-23 | P1 | PIT/warmup、UNKNOWN 分母与原因码去参数化 | PARTIAL_REASON_CODE_STILL_PARAMETERIZED | gate reason_tags 仍含 SIDE_THRESHOLD_OFFSET_LONG_10.00、PROBE_BELOW_..._GAP_3.0 等带参数数字字面量（见 top15 表），去参数化未闭环 |

### 11.3 上期 INT-P01 ~ INT-P06 状态

| ID | 状态 | 说明 |
| --- | --- | --- |
| INT-P01 | OPEN | health cost_state 仍 NOT_RUN、cost_headroom=null；VPS cron healthcheck 参数【未能确认】 |
| INT-P02 | IN_PROGRESS_V2_CLOCK_RUNNING | v2 14 天固定行政窗口已开始计时且中途未重启，但尚未到 readout_ts |
| INT-P03 | OPEN | funding NOT_RECORDED_V1，冲击/部分成交仍模型或未记录，成本结论基于 5+5bps |
| INT-P04 | OPEN_EVIDENCED | SIDE_THRESHOLD_OFFSET_LONG_10.00 等硬编码字面量仍在 reasons 中生成并硬匹配 |
| INT-P05 / INT-P06 | UNCHANGED_OR_LOCKED | 策略参数 0 修改经 m24 vs m26 resolved_config diff={} 再次证实；手工自测/回滚文档不在本离线归因修改范围 |

## 12. 证据分级、未确认事项、JSON 键索引与确定性复现

### 12.1 证据分级标签定义与使用规范

| 标签 | 定义 |
| --- | --- |
| 【代码事实】 | 直接核对本地仓库源码/git 元数据得出，附动态核实的 file:line（见 meta.code_locations 与各节 code_ref 字段） |
| 【配置声明】 | config 文件或 manifest resolved_config 声明的参数；不等于运行期未被代码覆盖后的有效行为（如 q1 通道 exit_mode、early_breakeven） |
| 【日志实跑】 | decisions/paper_trades/paper_equity/paper_summary/summary/health/runtime.out 实跑落盘数据复算得出 |
| 【推论】 | 基于事实的统计/机制推断（如 AB 镜像占槽解释、MDE 所需 n_eff 投影），非直接观测 |
| 【未能确认】 | 受无 SSH、资金费未记录、CUTOFF 截断或外部状态不可见限制无法核实的事项 |

关键代码定位速查（行号已由脚本 `find_line` 动态核对）：
| 机制 | 文件:行号 | 核对源码片段 |
| --- | --- | --- |
| MAIN_LEDGER_EXIT_MODE_GUARD | scripts/run_live_dry_run.py:230 | `MAIN_LEDGER_EXIT_MODE_GUARD = "LOCKED_TO_CONFIG"` |
| pool_external_call | scripts/run_live_dry_run.py:443 | `pool_external_audit = update_pool_external_positions(` |
| decision_controls_apply | scripts/run_live_dry_run.py:614 | `decision = apply_dry_run_decision_controls(` |
| decision_controls_fn | scripts/run_live_dry_run.py:2956 | `def apply_dry_run_decision_controls(` |
| decision_model_version_set | scripts/run_live_dry_run.py:625 | `decision_payload["model_version"] = f"entry-chain-vps-dry-run:{args.target_tier}"` |
| R00_hot_reset_if | scripts/run_live_dry_run.py:491 | `if paper.exit_config.mode != config.paper_exit_mode:` |
| paper_exit_config_def | scripts/run_live_dry_run.py:1157 | `def paper_exit_config(config: EntryChainConfig, *, scout: bool, mode_override: str \| None ` |
| ab_ledgers_def | scripts/run_live_dry_run.py:1178 | `def build_paper_exit_ab_ledgers(output_dir: Path, state_dir: Path, config: EntryChainConfi` |
| pool_external_def | scripts/run_live_dry_run.py:1214 | `def update_pool_external_positions(` |
| effective_mode_fn | scripts/run_live_dry_run.py:1330 | `def effective_paper_exit_mode(config: EntryChainConfig, state_dir: Path) -> str:` |
| auto_switch_fn | scripts/run_live_dry_run.py:1466 | `def maybe_update_paper_ab_auto_switch(` |
| cooldown_post_def | scripts/run_live_dry_run.py:3145 | `def _post_initial_stop_cooldown_active(` |
| cooldown_roll_def | scripts/run_live_dry_run.py:3169 | `def _rolling_initial_stop_cooldown_active(` |
| circuit_port_def | scripts/run_live_dry_run.py:3194 | `def _portfolio_consecutive_stop_circuit_active(` |
| circuit_daily_def | scripts/run_live_dry_run.py:3213 | `def _portfolio_daily_loss_circuit_active(` |
| is_true_initial_stop_def | src/observability/paper_trading.py:51 | `def is_true_initial_stop_close(row: Mapping[str, Any]) -> bool:` |
| is_true_v1_fallback | src/observability/paper_trading.py:69 | `return row.get("reason") == "INITIAL_STOP_HIT"` |
| open_cost_init | src/observability/paper_trading.py:377 | `realized_pnl=-(fee(notional, FEE_BPS) + fee(notional, SLIPPAGE_BPS)),` |
| open_realized_add | src/observability/paper_trading.py:408 | `self.realized_pnl += position.realized_pnl` |
| close_net_def | src/observability/paper_trading.py:665 | `net = gross - exit_fee - exit_slippage` |
| close_realized_add | src/observability/paper_trading.py:674 | `self.realized_pnl += net` |
| provenance_reason_rule | src/observability/paper_trading.py:481 | `reason = "INITIAL_STOP_HIT" if prov == "INITIAL" else "BREAKEVEN_STOP_HIT"` |
| early_be_default | src/observability/paper_trading.py:126 | `early_breakeven_enabled: bool = False` |
| enforce_ledger_default | src/observability/paper_trading.py:142 | `enforce_ledger_exit_mode: bool = False` |
| auto_switch_shadow_only | scripts/run_live_dry_run.py:1487 | `"scope": "shadow_only",` |
| auto_switch_main_ledger_applied_false | scripts/run_live_dry_run.py:1489 | `"main_ledger_applied": False,` |
| prov_v2_default | src/observability/paper_trading.py:145 | `provenance_v2_enabled: bool = True` |
| pos_exit_config_def | src/observability/paper_trading.py:627 | `def _position_exit_config(self, position: PaperPosition) -> PaperExitConfig:` |
| recent_closed_trades_def | src/observability/paper_trading.py:822 | `def recent_closed_trades(` |
| realized_restore | src/observability/paper_trading.py:995 | `self.realized_pnl = float(data.get("realized_pnl") or 0.0)` |
| read_trade_events_def | src/observability/paper_trading.py:1009 | `def _read_trade_events(self) -> list[dict[str, Any]]:` |
| funding_not_recorded | src/observability/cost_caliber.py:30 | `FUNDING_RATE_VERSION = "NOT_RECORDED_V1"` |
| cost_headroom_classify_def | scripts/analysis/cost_headroom.py:114 | `def classify_cost_headroom(` |
| cost_headroom_signed_formula | scripts/analysis/cost_headroom.py:182 | `signed = mean / cost` |
| cost_headroom_criterion_ver | scripts/analysis/cost_headroom.py:144 | `"criterion_rule_version": COST_CRITERION_RULE_VERSION,` |
| exit_sim_simulate_def | scripts/analysis/opt20261226/exit_sim.py:90 | `def simulate_exit(` |
| lean_warmup_none | src/observability/decision_audit.py:163 | `payload["warmup"] = None` |
| lean_warmup_keep_first_comment | src/observability/decision_audit.py:161 | `# 首行保留完整 warmup，其余写 null（值逐行相同，只需一份）。` |
| lean_warmup_written_set | src/observability/decision_audit.py:165 | `self._warmup_written = True` |
| lean_warmup_written_init_false | src/observability/decision_audit.py:104 | `self._warmup_written = False` |
| decision_writer_recreate_day | scripts/run_live_dry_run.py:317 | `audit = DecisionAuditWriter(output_dir, lean=config.log_profile == "lean")` |
| warmup_state_static_init | scripts/run_live_dry_run.py:260 | `warmup_state = warmup_symbols(symbols, args, config) if args.market_data_source == "public` |
| data_health_reset_cycle | scripts/run_live_dry_run.py:307 | `data_health = "OK"` |
| data_health_sticky_in_cycle | scripts/run_live_dry_run.py:389 | `data_health = result.data_health` |
| write_health_call_cycle | scripts/run_live_dry_run.py:467 | `write_health(` |
| write_summary_data_health_call | scripts/run_live_dry_run.py:551 | `write_summary(output_dir / "summary.json", summary, orders_submitted=orders_submitted, dat` |
| build_context_warmup_arg | scripts/run_live_dry_run.py:609 | `context, context_health, debug = build_context(symbol, now, args, config, warmup_state.get` |
| context_health_to_data_health | scripts/run_live_dry_run.py:613 | `data_health = context_health` |
| main_payload_warmup_assign | scripts/run_live_dry_run.py:628 | `decision_payload["warmup"] = debug.get("warmup", {})` |
| main_payload_kline_assign | scripts/run_live_dry_run.py:629 | `decision_payload["kline"] = debug.get("kline", {})` |
| q1_green_enrich_call | scripts/run_live_dry_run.py:702 | `enrich_decision_payload(` |
| q1_policy_enrich_call | scripts/run_live_dry_run.py:739 | `enrich_decision_payload(` |
| enrich_fn_def | scripts/run_live_dry_run.py:1108 | `def enrich_decision_payload(` |
| enrich_shadow_copy | scripts/run_live_dry_run.py:1148 | `enriched["market_data_health_shadow"] = debug["market_data_health_shadow"]` |
| context_fallback_public_market | scripts/run_live_dry_run.py:4084 | `context, debug = public_market_context(symbol, timestamp, warmup_history, config)` |
| context_fallback_flag_set | scripts/run_live_dry_run.py:4085 | `debug["warmup"]["cache_fallback"] = True` |
| context_fallback_error_set | scripts/run_live_dry_run.py:4086 | `debug["warmup"]["error"] = exc.__class__.__name__` |
| context_fallback_shadow_set | scripts/run_live_dry_run.py:4094 | `cache_fallback=True,` |
| context_fallback_degraded_ret | scripts/run_live_dry_run.py:4098 | `return context, "DEGRADED", debug` |
| health_data_health_field | scripts/run_live_dry_run.py:4701 | `"data_health": data_health,` |
| health_data_status_field | scripts/run_live_dry_run.py:4723 | `"data_status": "OK" if str(data_health).upper() == "OK" else str(data_health),` |
| health_consecutive_green_init_zero | scripts/run_live_dry_run.py:4627 | `prev_consecutive_green = 0` |
| health_consecutive_green_prev_read | scripts/run_live_dry_run.py:4635 | `prev_consecutive_green = int(prev.get("consecutive_green_count") or 0)` |
| health_consecutive_green_count_write | scripts/run_live_dry_run.py:4736 | `"consecutive_green_count": prev_consecutive_green + 1,` |
| pool_shadow_summary_def | scripts/run_live_dry_run.py:505 | `"market_data_health_shadow_pool_external": {` |
| pool_symbols_shadow_location | scripts/run_live_dry_run.py:517 | `"pool_symbols_shadow_location": "decisions payload market_data_health_shadow",` |
| cooldown_latest_stop_ts_bar_ts | scripts/run_live_dry_run.py:3165 | `latest_stop_ts = max(int(row.get("timestamp") or 0) for row in stops)` |
| recent_closed_only_close_events | src/observability/paper_trading.py:833 | `if row.get("event") != "PAPER_CLOSE":` |
| recent_closed_all_only_close_events | src/observability/paper_trading.py:856 | `if row.get("event") != "PAPER_CLOSE":` |
| daily_circuit_position_realized_sum | scripts/run_live_dry_run.py:3223 | `realized += float(row.get("position_realized_pnl") or row.get("net_pnl") or 0.0)` |
| stop_variant_loop_c | scripts/analysis/weekly_counterfactual_20270101.py:1001 | `for mult, label in ((0.75, "stop_tight_0_75x"), (1.25, "stop_wide_1_25x")):` |
| stop_variant_fill_fa0_c | scripts/analysis/weekly_counterfactual_20270101.py:1004 | `entries_for_sim, fut_bars_by_pid, "legacy", FILL_ASSUMPTIONS[0], admin_bars=32, control_pr` |
| stop_min_max_clamp_c | scripts/analysis/weekly_counterfactual_20270101.py:796 | `sp_c = max(min_stop, min(max_stop, sp0 * candidate_stop_mult)) if candidate_stop_mult is n` |
| exit_sim_fill_stop_price | scripts/analysis/opt20261226/exit_sim.py:213 | `fill_p = stop_price` |
| exit_sim_paper_stop_comment | scripts/analysis/opt20261226/exit_sim.py:73 | `"paper_stop_exact_legacy_order",       # 纸面口径：先判旧止损再判 TP，成交价恒为 stop_price` |
| context_fallback_except | scripts/run_live_dry_run.py:4082 | `except Exception as exc:` |
| write_health_data_health_arg | scripts/run_live_dry_run.py:471 | `data_health,` |

### 12.2 未确认事项清单（不得省略）

- 【未能确认】VPS 远端 working_tree_dirty=True 的具体未提交 diff 原文（无 SSH 通道）；但运行时行为与 manifest/summary/账本字段证实 9814ae6 的 R-00/R-04/R-05 修复已生效。
- 【未能确认】VPS systemd/cron 中 healthcheck 与清理任务的确切命令行参数（是否传 --health-json、window 参数）；本地只能确认 health.json 的 cost_state 仍为 NOT_RUN。
- 【未能确认】真实 Binance 资金费率与账户实收资金费：账本 funding=NOT_RECORDED_V1，本报告净 PnL 不含资金费；资金费对各笔方向（空头收/付、多头收/付）的影响方向与幅度均【未能确认】，仅以 3bps/8h 最不利方向做压力测试。
- 【未能确认】CUTOFF 之后 VPS 是否发生新的重启、换池或持仓异常：本报告全部结论严格冻结在 CUTOFF=2027-01-01 15:15:00 BJT。
- 【未能确认】AB legacy 早期（首个日快照之前）paper_equity.json 的固定期初差 +0.2502（ab_tc 同 +0.2502、scout +0.126348）由何次状态迁移产生；已验证其自首个快照起在所有相邻快照区间完全恒定（Δrealized 残差为 0），对窗口内桥接影响为零。
- 【未能确认】summary.json 的 gate_rejections_by_layer 各层内部计数的确切代码累加条件（已实证其和为多标签口径而非互斥决策数）。
- 【代码事实】行号均已由 find_line 动态读取当前工作区文件核验；

### 12.3 A-JSON / C-JSON 主要键索引

| 主题 | A-JSON 顶层/子键路径 | C-JSON 对应路径 |
| --- | --- | --- |
| 窗口与对账 | `window.win_specs`, `window.reconciliation` | `window` |
| v2 中期状态 | `prereg_v2_interim_status`（start/end/readout/已过天数/证据行号） | `window.v2_*` |
| 运行/规则/R-00/R-04/R-05 | `section1_run_and_rules_stability` | `method` |
| 多账本/成本闭合/绩效/headroom/换手 | `section2_ledger_closure_and_overall`（`multi_ledger`, `windows_stats`, `cost_headroom_v2_pure_function`, `turnover_and_daily`） | `data_quality` |
| 盈利单全明细与事后路径 | `section3_winners` | `rows_W_all`, `winner_post_exit_w_all` |
| 亏损单修正与发动机拆解 | `section4_losses`（`cuts_W_all`, `losers_full_detail`） | `w_all_exit_label_correction_summary` |
| score 信息量 | `section5_score_information` | （无，A 计算） |
| 反事实/冷却/AB/Gate | `section6_counterfactual_and_mechanism_audit` | `counterfactual_scenarios_W_all`, `counterfactual_scenarios_V2_OOS_INTERIM`, `early_be_placebo`, `simulator_vs_book_calibration` |
| 期末持仓/QNT | `section7_open_positions_and_lifecycle` | （无，A 计算） |
| 数据健康与基线对比 | `section8_data_quality_and_health` | `data_quality` |
| OOS 资格裁决 | `section9_oos_eligibility` | `method.no_holm_confirmatory_rule` |
| 上期 P0/P1 与 RB | `prev_p0_p1_and_rb_status` | （无） |

### 12.4 确定性复现命令与两次一致性验证

在本仓库根目录执行（离线只读；不连 QuantDinger / 交易所）：

```bash
.venv/Scripts/python.exe scripts/analysis/weekly_counterfactual_20270101.py
.venv/Scripts/python.exe scripts/analysis/weekly_attribution_20270101.py
sha256sum reports/analysis/weekly_20270101/counterfactual_20261226_20270101.json reports/analysis/weekly_20270101/attribution_20261226_20270101.json reports/analysis/weekly_20270101/attribution_member_report.md
```

确定性保证：两脚本不含运行时墙钟写入产物；CUTOFF 与预注册时间点全部为写死常量；事件流按 `recorded_at <= CUTOFF_TS`、决策按 `timestamp < CUTOFF_TS`、K 线按 `kline.timestamp < CUTOFF_TS` 过滤；runtime 扫描在 >=CUTOFF cycle 块处截断；会被同步覆写的 `2027-01-01` 快照 JSON 字段使用已核实 CUTOFF 常数；所有随机检验固定 `seed=42`（`N_BOOT=4000, N_PERM=4000`）。
