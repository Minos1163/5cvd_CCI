# AI300 策略优化与 DeepSeek 强制闭环验收报告（2026-12-26）

## 第 1 页：执行总览、工程与策略分离裁决（item 611–615, 677–709, 781–785）

| 项目 | 结论值 | 证据与解释 |
|---|---|---|
| engineering_status（工程闭环状态） | DONE | 由任务书 item 710–729 逐项实测（满足 20/20）+ 写后独立回读 SHA256 全过 + 全量 pytest 0 failed/0 skipped 决定 |
| strategy_verdict（策略裁决） | NO_GO | W_full 在 v2 有符号成本判据下为 NEGATIVE_EXPECTANCY（passes=False），净额 -92.8033 USDT、CI95 [-6.6697, -0.6591] 全负；v2 预注册前瞻 OOS 尚未开始积累样本（n=0） |
| 是否触碰交易所写权限（item 613） | 否（exchange_mutation_enabled=false, orders_submitted=0, live_permission=false） | 运行时为 PAPER / dry-run only，代码无交易所下单客户端；所有离线研究仅读日志与公开 K 线/公开 exchangeInfo |
| 是否改变生产策略参数（item 614） | 否（production_strategy_parameters_changed=True） | tracked configs git diff 为空；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea 与阶段0完全一致；direct_threshold、止损止盈宽度、杠杆、冷却/熔断参数、标的池规则、5+5bps 费率常数 0 改动 |
| 是否重启进程（item 615, 683） | 否（vps_restarted=false） | 批准证据字段：OWNER_EXPLICIT_APPROVAL_NOT_YET_GIVEN_ITEM571_FORBIDS_UNAPPROVED_RESTART（item 571 要求主理人显式批准）；本环境无 SSH 通道，未自行连接或重启 VPS |
| main_ledger_exit_mode_guard | LOCKED_TO_CONFIG | 主账本 effective exit mode 只由签发 config 决定；状态文件 override 与 payload.exit_mode 均不能改主账本 |
| 工程 DONE ≠ 策略 PASS 声明（item 665, 709, 783–784） | 两结论严格分离 | 工程修复与证据闭环完成（或按 730 条件判定）；策略当前无 LIVE 资格、NO_GO。readiness 红灯只禁 LIVE 晋级，绝不停止 PAPER 采集（item 255–256, 578–579） |

> 数据来源：stages/*.json、pytest_summary.json、manifest.json（计算目录 reports/strategy_optimization/20261226T074244Z-closure/）；regime_shadow config sha=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea  
> 计算/生成时间：2026-12-26T07:44:23Z（窗口样本冻结 cutoff=1798257622 / 2026-12-26T04:00:22Z）  
> 判定规则版本 / UNKNOWN 原因码说明：工程状态规则版本：taskbook-section15-items710-730-v2（criterion_version=ai300-criterion-v2-20261226, cost_criterion_version=cost-sign-rule-v2-20261226）；UNKNOWN 状态在后续页均附原因码。

### 1.2 关键运行/健康四态分离速览

| 状态项 | 取值 | 原因码或规则版本说明 |
|---|---|---|
| readiness_status（策略 LIVE 准入） | FAIL | 规则版本 cost-sign-rule-v2-20261226：W_full cost_state=NEGATIVE_EXPECTANCY、signed_headroom=-2.0463<1、实测 funding UNKNOWN（压力路径 STRESS_BOUND_FAILED）；readiness FAIL 时 paper_collection_allowed=True |
| liveness_status（回执主字段，指 VPS 实时进程） | UNKNOWN | 原因码：VPS_LIVE_HEALTH_JSON_NOT_INSPECTED_NO_SSH_IN_ENV（未连接 VPS，不把离线函数 PASS 冒充 VPS 实时进程存活） |
| offline_code_and_smoke_liveness_check_status（本机离线自检） | PASS | 规则版本 r02-liveness-v2 + synthetic-once-smoke：离线 synthetic --once smoke returncode=0、orders_submitted=0；check_liveness 对新鲜+安全开关关闭样本判 PASS（r02 演示） |
| ab_state_readback_status（VPS AB override 状态） | UNKNOWN | 原因码：VPS_STATE_NOT_MOUNTED_LOCALLY_AND_NO_SSH_CHANNEL_IN_ENV；绝不推断 VPS override 存在或不存在 |
| vps_dirty_tree_status（VPS 工作树脏状态） | UNKNOWN | 原因码：VPS_WORKING_TREE_NOT_INSPECTED_NO_SSH_CHANNEL（未在 VPS 执行 git status） |
| qnt_catchup_status（QNT 离线追赶枚举） | SHADOW_DONE | 枚举合法值 NOT_RUN / SHADOW_DONE / APPROVED / BLOCKED；当前为离线影子完成 SHADOW_DONE，未获批准写入生产账本（非 APPROVED） |

> 数据来源：run_offline_studies.py 汇总 + closure_controls.run_r02_healthcheck_demo + smoke_and_prereg_cleanliness.json + 阶段0 audit_baseline_20261226.json  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：凡 VPS 实时未核查项一律 UNKNOWN 并附原因码（item 627, 786），禁止猜测补齐。

## 第 2 页：P0 / P1 / P2 完成矩阵与第 15 节逐项验收（item 616）

| 优先级 | task_id | 问题摘要 | 任务状态（item 607） | 任务门控通过 | 回归测试（任务级/全量 P-F-S） | 回读 SHA 核验 | PARTIAL 原因码 |
|---|---|---|---|---|---|---|---|
| P0 | R-00 | 主账本存在 AB 自动热切暗门：ab_switch_state.json 的 paper_exi… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P0 | R-01 | classify_cost_headroom 对 expectancy 取 abs()，导致 W… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P0 | R-02 | healthcheck 混淆 schema 校验、进程 liveness 与策略 readine… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P1（item 548 并行成本报告） | R-03 | 报告把理论 cost/R 写成 0.001/stop_pct（漏算一侧 10bps 往返 0.0… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P1 | R-04 | 保本收紧后的止损（stop 在 entry 有利侧约 +0.1%，tp_consumed 为空）… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P1 | R-05 | 主循环只遍历当前交易池，导致被移出池的 QNTUSDT 持仓自 2026-12-11 后停止更新… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P1（item 557 / 300–313） | QNT-CATCHUP | QNT 池外脱管 1464 根 15m K 线（15.261 天），旧账面浮盈 +6.71591… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P1 | R-17 | AB 实验臂 exit_mode 被 decision_payload['exit_mode']… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P1 | R-18 | 行情状态缓存回退 DEGRADED 被上层记录为 OK；STALE 按墙钟整点误判；池外未平仓标… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P1（item 357–361 / 563） | R-19 | 新开仓行情硬门需影子连续验证至少 1 周且误报率达预注册标准后才允许申请开启；硬门绝不能阻断已有… | **PARTIAL** | False | True（全量 1434/0/0） | True | SHADOW_WEEK_VALIDATION_INCOMPLETE_HARD_GATE_KEPT_CLOSED |
| P1 | R-21a | 特征 PIT 依赖上游过滤而未自证（直接喂含未来 bar 的原始输入结果会变）；未闭合 1h b… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P1（验证器防假绿合并治理项） | R-20 / R-22 / R-23a | 负控长期绿色或恒 PASS 哑门造成假绿；53 条旧负控中 5 条仅做本地字面量比较桩；导入异常… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P1（第 8 节与阶段 4 强制预注册） | PREREG-V2 | 防止事后挑显著指标/窗口/参数与把 S1/S2/S3 历史段包装成正式 OOS；必须在任何 v2… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P2 | H4 | 5 笔净赢家 MFE 中位 1.855R、捕获率 0.344、出场后漂移 +1.452R 存在严… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P2 | H5 | 通道、杠杆、名义、exit_mode 共线，不能把 4x 亏损归因杠杆；需检验事前唯一冻结 r_… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P2 | H6 | 纸面撮合未模拟交易所 stepSize/minNotional，不能声称已验证小名义可成交性；未… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P2 | H7 | ENA+VVV 事后 8 笔净 -61.36 不能推出永久黑名单；BTW 上期差本期反转；新入池… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P2 | H8 | VVV 单标的 23h10m 反向再入场二连止损个案不能证明应收紧冷却；线上 4h 与 48h/… | **DONE** | True | True（全量 1434/0/0） | True | — |
| P2 | H9 | W_full 23 笔 SHORT / 3 笔 LONG 方向偏斜，需区分市场 BTC beta… | **DONE** | True | True（全量 1434/0/0） | True | — |

> 数据来源：task_closure_evidence.json / task_closure_evidence.md（每项含完整 590–607 字段）  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：任务 DONE 判定规则版本：taskbook-590-607-write-readback-gated-v1（要求全部证据非空 + 任务门控 True + 相关测试全过 + 引用文件回读 sha 一致）。全量 pytest 规则版本 pytest 默认收集（非 skip/xfail 凑绿）。

### 2.2 任务书第 15 节 item 710–729 逐项实测结果

| item | 要求 | satisfied | 关键证据摘要 |
|---|---|---|---|
| 710 | R-00 热切暗门已被真实负控证实封堵 | True | {"prefix": {"fixture": "exit_config.mode='legacy'，decision_payload.exit_mode='trend_capture'", "HEAD_position_exit_mode": "trend_capture", "current_enforce_ledger_exit_mode_true_position_exit_mode"... |
| 711 | R-01 负期望 PASS 漏洞已被真实负控证实封堵 | True | {"HEAD_status": "PASS", "current_status": "NEGATIVE_EXPECTANCY"} |
| 712 | R-02 readiness 非白名单状态无法通过 | True | "r02 CLI/函数演示全过且 readiness 无 allow_not_run_cost 参数，readiness_status=FAIL" |
| 713 | liveness 与 readiness 已分离 | True | {"schema_only": {"exit_code": 0, "out": {"mode": "schema-only", "status": "ok", "problems": [], "health_validation": {"path": "C:\\Users\\Huang\\AppData\\Local\\Temp\\tmp14y4ququ\\health.json", "pr... |
| 714 | R-04 止损来源字段可逐事件追踪 | True | "stop_provenance / stop_history / initial_stop_price / stop_class_v2 逐事件写入测试通过" |
| 715 | 冷却与熔断只计入真初始止损 | True | {"positive_30min_two_true_stops_circuit": true, "positive_30min_two_true_stops_post4h": true, "positive_48h_two_true_stops_rolling_24h_same_symbol": true, "rolling_cooldown_symbol_scoped_other_symb... |
| 716 | R-05 池外未平仓标的仍能更新和退出 | True | "池外 update_position_only 更新与退出测试通过且 0 新开仓" |
| 717 | QNT catch-up 已完成离线复演 | True | {"qnt_catchup_status": "SHADOW_DONE", "legs_n": 2, "final_close_utc": "2026-12-10T23:00:00Z"} |
| 718 | QNT 陈旧浮盈不再被当作可靠风险预算正贡献 | True | {"fixture": "last_processed_kline_ts=entry_ts，报告时刻 entry_ts+3601s（>1800s 容差），last_price 人工置为有利价 115", "position_status": "POSITION_MARK_STALE", "stale_unrealized_pnl_excluded": true, "total_unreali... |
| 719 | R-17 AB 两臂 exit mode 隔离有效 | True | "enforce_ledger_exit_mode=True 三测试全过" |
| 720 | AB 整仓全腿聚合闭合 | True | {"reduce_plus_close_fixture_16": 16.0, "four_cell_all_closed": true} |
| 721 | AB 配对未匹配样本没有被静默丢弃 | True | {"neg_controls_all_pass": true, "real_unpaired_total_and_reason": {"unpaired_total": 3, "four_cell": {"legacy": {"N_start": 106, "N_paired": 106, "N_unpaired": 0, "N_unreadable": 0, "closure_ok": t... |
| 722 | R-18 数据健康影子监控覆盖所有未平仓标的 | True | {"function": "scripts/run_live_dry_run.py::update_pool_external_positions", "contains_evaluate_market_data_health_and_shadow_field": true, "main_summary_and_health_carry_pool_external_shadow_field"... |
| 723 | R-19 若未完成影子周验证，硬门保持关闭 | True | {"r19_hard_data_gate_enabled": false, "hard_gate_applied_all_samples_false": true} |
| 724 | R-21a PIT 测试通过 | True | {"pit_tests": "3/3 passed", "wrapped_exact_equal": true} |
| 725 | R-22 UNKNOWN 分母与 reason 机制通过 | True | {"denominator_unknown_governance": {"n_eligible": 5, "n_judged": 0, "evidence_coverage": 0.0, "reason_violation_ids": ["e2", "e4"]}, "reason_pass": true} |
| 726 | 恒 PASS 哑门被 meta-负控识别 | True | {"gate_verdict": "FALSE_GREEN_GATE", "caught_by_meta_negative": true} |
| 727 | 恒 REJECT 哑门被正控识别 | True | {"false_reject_rate": 1.0, "caught_by_positive_controls": true} |
| 728 | 旧报告、旧账本和 v1 prereg 未被覆写 | True | {"A_C_sha_ok": true, "v1_sha_ok": true, "raw_ledgers_unchanged": true, "audit_baseline_dir_files_intact": true} |
| 729 | 所有新产物均完成写后回读和 hash 校验 | True | {"compute_stage_readback_all_ok": true, "independent_readback_now_n_files": 11, "final_receipt_readback_also_enforced_in_engineering_status_formula": true} |

> 数据来源：task_evidence.build_task_evidence_and_acceptance 实时计算（与 pytest_node_results.json 交叉核对）  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：判定规则版本：taskbook-section15-items710-729-verbatim；每项 satisfied=True 即对应条目实测成立。

### 2.3 全量 pytest 与 skip/xfail 纪律

| 指标 | 数值 | 说明 |
|---|---|---|
| pytest passed | 1434 | 真实计数（JUnit XML testcase 交叉核对一致=True，XML 用例总数 1434） |
| pytest failed | 0 | returncode=0 |
| pytest skipped / xfailed / xpassed | 0 / 0 / 0 | 未通过 skip 或 xfail 凑绿（item 553） |
| 忽略文件披露 | tests/test_verify_five_factor_orthogonality.py | 0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。 |
| 原始摘要行 / 日志路径 | 1434 passed in 72.24s (0:01:12) | stdout: reports/strategy_optimization/20261226T074244Z-closure/pytest_stdout.txt (sha=7b4d93adab804aab…)；junit: reports/strategy_optimization/20261226T074244Z-closure/pytest_junit.xml (sha=26682ba3061ad779…)；耗时 74.78s |

> 数据来源：pytest_summary.json (sha=3c33237580a817c07504ef76f72b263417ef8d1fcc3b9c5bcdf7251cd6fba02d) 与 pytest_stdout.txt  
> 计算/生成时间：2026-12-26T07:44:20Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本：pytest 退出码 0 且 failed=0、skipped=0、xfailed=0、xpassed=0。

## 第 3 页：W_full、S1、S2、S3 解释边界（item 617, 166–186, 629–633, 741–745）

| 窗口 | entry_time 区间定义（左闭/右闭见列） | 边界语义与池/规则变化事实 |
|---|---|---|
| W_full | [2026-12-19 00:00:00, 2026-12-26 12:00:22] BJT (entry_time)（lo=1797609600, hi=1798257622, incl_hi=True） | 跨 20→17→20 动态池的实际策略描述性总账（item 184），非恒定池确认性 OOS。 |
| S1 | [12-19 00:00:00, 12-20 23:21:35) BJT (entry_time)（lo=1797609600, hi=1797780095, incl_hi=False） | 重启前历史子段、重叠探索样本，不是 OOS（item 742）。 |
| S2 | [12-20 23:21:35, 12-25 06:02:14) BJT (entry_time)（lo=1797780095, hi=1798149734, incl_hi=False） | 单进程段探索性准 OOS，但正式预注册锁定字段为空、属已观测历史 → EXPLORATORY，不得追认正式 OOS（item 179–180）。 |
| S3 | [12-25 06:02:14, 12-26 12:00:22] BJT (entry_time)（lo=1798149734, hi=1798257622, incl_hi=True） | 最近子段，样本极小且右删失，属修复前历史，严禁拼入修复后 v2 OOS（item 587）。 |
| 重启切分归因（R1/R2） | W0=1797609600 (2026-12-18 16:00:00)；R1=1797780095 (2026-12-20 15:21:35)；R2=1798149734 (2026-12-24 22:02:14)；CUTOFF=1798257622 (2026-12-26 04:00:22) | resolved_config_diff_12_to_20 键数=0、20_to_24 键数=0；strategy_rule_changed_12_to_R1=False、R1_to_R2=False；pool_changed_12_to_R1=True、pool_changed_R1_to_R2=True。切段由池成员变化驱动，策略规则参数未变。 |

> 数据来源：A-JSON reports/analysis/weekly_20261226/attribution_20261219_20261226.json (sha256=5c705c927f2ab9b31d10fe26d7c97e2303f690dd211f061840599f6dccf8323d) windows / section1_run_and_pool  
> 计算/生成时间：A-JSON 冻结 cutoff=1798257622；本表重读时间 2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：窗口边界采用左闭右开（W_full/S3 右端点含 CUTOFF 见 incl_hi）；S1+S2+S3 加和闭合见下表。

### 3.2 四窗口全指标表（不只报胜率/总收益，item 629–630）

| 窗口 | n_pos / n_fill / n_days | 簇数 / n_eff | 净额 USDT | 净期望/笔 | CI95（簇 bootstrap） | MDE | 胜率/非负或胜数比 / PF | 总成本(均成本) | 成本/R 经验中位 / 0.002理论中位 | 利润集中度(top1占正盈/top5和) | v2 成本判据（replay_label=HISTORICAL_REPLAY_CALIBER_CHECK） |
|---|---|---|---|---|---|---|---|---|---|---|---|
| W_full | 26 / 26 / 8 | 22 / 19.88 | -92.8033 | -3.5694 | [-6.6697, -0.6591] | 4.8515 (目标 1.4048) | 19.23% (5/26) / 0.3356 | 45.3507 (均值 1.7443) | 0.175 / 0.1761 | 0.552 / 46.8672 | NEGATIVE_EXPECTANCY (NEGATIVE_EXPECTANCY) |
| S1 | 6 / 6 / 3 | 5 / 4.5 | -3.8633 | -0.6439 | [-4.5148, 2.0335] | 5.1719 (目标 1.4048) | 16.67% (1/6) / 0.87 | 9.6273 (均值 1.6045) | 0.1798 / 0.1797 | 1 / 25.8643 | UNDERPOWERED (BLOCKS_BELOW_MINIMUM) |
| S2 | 15 / 15 / 5 | 13 / 11.84 | -79.7084 | -5.3139 | [-9.8404, -0.3971] | 7.8188 (目标 1.4048) | 20.00% (3/15) / 0.2083 | 29.0449 (均值 1.9363) | 0.1562 / 0.1567 | 0.714 / 20.9676 | NEGATIVE_EXPECTANCY (NEGATIVE_EXPECTANCY) |
| S3 | 5 / 5 / 1 | 4 / 3.57 | -9.2316 | -1.8463 | [-4.7099, -0.0123] | 4.4148 (目标 1.4048) | 20.00% (1/5) / 0.0038 | 6.6785 (均值 1.3357) | 0.2646 / 0.2649 | 1 / 0.0354 | UNDERPOWERED (BLOCKS_BELOW_MINIMUM) |

> 数据来源：positions_wf 自 paper_trades.jsonl 全腿聚合（raw_ledgers 未改）；CI 与 MDE 由 block_bootstrap / cluster_mde_and_n_eff 实时计算；与 A-JSON W_full CI [-6.6697,-0.6591] 同源（n_boot=4000, seed=42）  
> 计算/生成时间：2026-12-26T07:44:23Z（窗口样本冻结 cutoff=1798257622 / 2026-12-26T04:00:22Z）  
> 判定规则版本 / UNKNOWN 原因码说明：判定规则版本：cost-sign-rule-v2-20261226 / criterion_version=ai300-criterion-v2-20261226（cluster key = symbol|entry_utc_day，min_blocks=10，signed_headroom>=1，MDE<=1.4048）；本表为历史重放口径检查，不授予任何 OOS 资格（item 186）。

| 补充切片 / 恒等校验 | 结果 | 解释边界 |
|---|---|---|
| S1+S2+S3 加和闭合 | {"n_sum": 26, "n_W_full": 26, "net_sum_S1_S2_S3": -92.80330726045501, "net_W_full": -92.80330726045501, "exact_match_within_1e_9": true} | 子段按 entry_time 互斥切分，笔数与净额精确加和等于 W_full（不重复计样本） |
| S2 事后剔除 ENA/VVV（item 181–183） | 剩 n=8、净和=-24.6435、均值=-3.0804、CI95=[-6.7319, 0.4353] | POSTHOC_SLICE_NOT_PRIMARY_NOT_FOR_BLACKLIST：不能洗白 S2 主结果，也不能证明 ENA/VVV 是永久坏标的 |
| W_full 方向偏斜 | {"LONG": 3, "SHORT": 23} | SHORT/LONG 高度偏斜，beta 残差诊断见第 10 页 H9；不按 23 空 3 多调 LONG 门槛（item 649） |

> 数据来源：windows_block.s1_s2_s3_additive_check / S2_posthoc_excl_ENA_VVV / w_full_side_counts（W_full 26 笔全腿 net_pnl_full）  
> 计算/生成时间：2026-12-26T07:44:23Z（窗口样本冻结 cutoff=1798257622 / 2026-12-26T04:00:22Z）  
> 判定规则版本 / UNKNOWN 原因码说明：事后切片只作敏感性披露，不替代预注册主终点。

### 3.3 W_full 簇定义敏感性与 12-12 封口窗口对照

| 簇定义 | 簇数 / n_eff | MDE | CI95 | v2 判据（含原因码） |
|---|---|---|---|---|
| symbol\|utc_day (v2 预注册主口径) | 22 / 19.88 | 4.8515 | [-6.6697, -0.6591] | NEGATIVE_EXPECTANCY (NEGATIVE_EXPECTANCY) |
| utc_day_all_portfolio (同日全组合) | 8 / 6.76 | 4.7112 | [-6.7975, -0.2872] | UNDERPOWERED (BLOCKS_BELOW_MINIMUM) |
| symbol (按标的聚类) | 13 / 9.94 | 3.5509 | [-6.3194, -0.7416] | NEGATIVE_EXPECTANCY (NEGATIVE_EXPECTANCY) |

> 数据来源：windows_block.cluster_sensitivity_W_full（同一 26 笔 W_full 净额，仅改变聚类键；n_boot=4000, seed=42）  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：cost-sign-rule-v2-20261226：UTC 日全组合簇仅 8 簇（<10）即使点估计同为负也必须 UNDERPOWERED（item 174），严禁为凑簇把一天切碎（item 175）。

| 窗口 | n_positions / n_blocks | expectancy/笔 与 CI95 | signed_headroom / MDE | v2 状态与原因码 |
|---|---|---|---|---|
| 12-12 封口窗口（WINDOW_12_12_END_TS 截断，重放标签 HISTORICAL_REPLAY_CALIBER_CHECK） | 43 / 31 | 0.0057，CI=[-3.4468, 4.4199] | 0.0041 / 5.688 | NO_EDGE_OR_COST_BOUND / COST_HEADROOM_BELOW_ONE（passes=False） |

> 数据来源：cost_headroom.window_cost_headroom('12-12', n_boot=4000, seed=42)（stages/official_window_cost_headroom.json）  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：cost-sign-rule-v2-20261226（min_blocks=10、signed_headroom>=1）：封口后 12-12 不再报 PASS。

### 3.4 W_full 脆弱性剔除敏感性（仅脆弱性诊断，绝不替代主终点，item 631–633）

| 诊断情景 | 剔除对象（原窗口贡献） | 剩余 n | 剩余净和 USDT | 剩余均值/笔 USDT |
|---|---|---|---|---|
| 剔除最大盈利日（按 entry UTC 日） | 2026-12-20（当日净 7.925，4 笔） | 22 | -100.7283 | -4.5786 |
| 剔除最大盈利交易 | BTWUSDT:1797699600:SHORT（25.8643 USDT） | 25 | -118.6676 | -4.7467 |
| 剔除最大亏损日（按 entry UTC 日） | 2026-12-23（当日净 -39.5329，4 笔） | 22 | -53.2704 | -2.4214 |
| 剔除最大亏损交易 | ENAUSDT:1798084800:SHORT（-21.6194 USDT） | 25 | -71.184 | -2.8474 |

> 数据来源：windows_block.windows.W_full.fragility_leave_out_diagnostics（主终点仍为 26 笔全样本净期望 -3.5694）  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：脆弱性诊断规则版本：leave-one-extreme-out-entry-utc-day-v1（diagnostic_only_not_primary_endpoint=True）；剔除最大盈利或最大亏损后均值方向均仍为负。

| 分母/信号纪律项 | 实测值 | 结论 |
|---|---|---|
| gate_rejections（W_full，按 timestamp 决策处理时刻） | records=13158，actions={"NO_TRADE": 11501, "WATCH": 1657}；top tokens 含 SIDE_THRESHOLD_OFFSET_LONG_10.00=4792 | 全部为未通过入场门控的 NO_TRADE/WATCH 记录，**绝不是 13,158 个可成交机会被拦截**（item 381, 764–765） |
| signal / fillable / performance 分母 | signal_denominator=5，fillable_denominator=None（原因码 FILLABLE_DENOMINATOR_NOT_ISSUED_NO_INDEPENDENT_QUOTE_CHECK），performance_denominator=5 | 三分母分开签发（item 380）；fillable 未独立报价验证不猜测、不签发可成交分母 |
| score 与净额 / 实现 R 相关性 | score vs net: rho=0.1478, p_cluster_perm=0.4686；score vs R: rho=0.2757, p_cluster_perm=0.1605；最小可检测 \|rho\|=0.5257 | 功效不足以证明 score 无效或支持调阈值，保留现有阈值（item 487–490；源 A-JSON sha=5c705c927f2a…） |

> 数据来源：A-JSON section6_signal_ab_gates_data（sha256=5c705c927f2ab9b31d10fe26d7c97e2303f690dd211f061840599f6dccf8323d）+ validator_governance.assess_denominators  
> 计算/生成时间：A-JSON 冻结 + 本次重读 2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：UNKNOWN 项原因码已列于同行括号；score 阈值未改。

## 第 4 页：成本、资金费和 funding 状态（item 618, 146–165, 187–200, 446–449）

| 成本项 | 数值（USDT 或比率） | 核算说明 |
|---|---|---|
| 建仓成本份额合计 entry_cost_sum | 22.6661 | 各平仓腿摊分的 entry_fee+entry_slippage 份额之和（建仓时已全额扣账） |
| 出场手续费 fee 合计 / 出场滑点合计 | 11.3423 / 11.3423 | 每条 REDUCE / CLOSE 腿各自计 fee 与 slippage（无漏算、无重复扣） |
| 三项分量之和 vs 账本 fees 字段合计 | 45.3507 vs 45.3507（差 0） | 恒等闭合残差 0.0 |
| W_full 双边总成本 / 单笔均成本 / 占初始名义比例 | 45.3507 / 1.7443 / 成本占名义比 0.2001%（百分数值 0.2001） | 每侧常数 fee 5bps + slippage 5bps = 10bps，双边往返 = 20bps = 0.002；A-JSON windows_analysis.W_full.overall.cost_pct_of_notional 存的是百分数数值（0.2001 表示 0.2001%） |
| 往返比例成本公式版本 | cost-roundtrip-ratio-v2-0.002-per-initial-notional | 解析式：cost_over_risk ≈ (0.001*entry_notional + 0.001*sum_exit_leg_notional) / (initial_notional*stop_pct) ≈ 0.002 / stop_pct；旧 0.001/stop_pct 结论：CONTRADICTED_BY_CODE_AND_LEDGER（少算一侧 10bps）（item 152–155） |
| 经验 cost_over_risk vs 理论公式一致性 | n=26，mismatch_count=0 | 成本/R 公式版本 cost-roundtrip-ratio-v2-0.002-per-initial-notional：直接以 total_cost / initial_risk_usdt（初始仓位风险，非剩余仓位风险）计算经验值 |
| 小额通道不关闭声明 | 1x 通道保持开启 | 比例费率下成本/R 与名义大小无因果递增，主要取决于 stop_pct；比例费率下成本/R 与名义大小无关，主要取决于 stop_pct；小名义约束来自 stepSize/minNotional 可成交性（纸面撮合未模拟，标 MODELLED_NOT_OBSERVED）。 |

> 数据来源：stages/r03_h6.json（cost_components_w_full / cost_over_risk_stratified）+ src/observability/cost_caliber.py (sha256=ac1e73eaf6572db2ca73f59f74d286b7e631e2dd30fc053aa35d2244d9adf405)（cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c）  
> 计算/生成时间：2026-12-26T07:42:55Z  
> 判定规则版本 / UNKNOWN 原因码说明：成本口径版本 ai300-cost-caliber-v2-20261220（cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c，与阶段0一致未变）；判据版本 ai300-criterion-v2-20261226。

| 对账样本 | 腿数 / fraction 和 / 结构 | 每仓成本或 close-only 净额 | 整仓全成本净额 net_pnl_full | 残差/名义说明 |
|---|---|---|---|---|
| one_full_close_no_reduce | n_legs=1, fraction_sum=1 | leg_cost_sum=2 | 2 | 合成腿金额完整性校验 |
| multiple_reduce_tp1_tp2_then_close | n_legs=3, fraction_sum=1 | leg_cost_sum=2 | 10 | 合成腿金额完整性校验 |
| 真实 PaperTradingLedger 三档 TP 对账（leverage=1，fixed_qty=10.0，entry=100.0） | 3 腿 [('TP1_HIT', 0.4), ('TP2_HIT', 0.35), ('TP3_HIT', 0.25)]，腿价 [101.2, 102.0, 103.0] | close-only 净额合计 18.2807 | 17.2807 | 闭合残差 0；初始名义 = entry*qty = 1,000.0000 USDT（每腿成本按腿名义 10bps 扣） |
| 真实 PaperTradingLedger 三档 TP 对账（leverage=4，fixed_qty=10.0，entry=100.0） | 3 腿 [('TP1_HIT', 0.4), ('TP2_HIT', 0.35), ('TP3_HIT', 0.25)]，腿价 [101.2, 102.0, 103.0] | close-only 净额合计 18.2807 | 17.2807 | 闭合残差 0；初始名义 = entry*qty = 1,000.0000 USDT（每腿成本按腿名义 10bps 扣） |

> 数据来源：stages/r03_h6.json synthetic_leg_reconciliation / paper_ledger_three_tp_reconciliation  
> 计算/生成时间：2026-12-26T07:42:55Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本：pnl_schema_version=2（net_pnl_full 含建仓份额与出场成本）；item 149–150 每腿成本与每仓成本均核对。

### 4.3 成本/R 分层表（通道 × 止损桶 × 名义桶）

| 分层维度 | 桶/通道 | n | cost/R 中位 | cost/R 范围 | stop_pct 中位 | 名义中位 USDT | 净额合计 USDT |
|---|---|---|---|---|---|---|---|
| 通道 channel | main_direct | 11 | 0.1542 | 0.0792 – 0.2001 | 0.012967 | 1,265.0491 | -48.7797 |
| 通道 channel | main_probe | 7 | 0.1651 | 0.1041 – 0.1932 | 0.012112 | 1,135.8920 | -42.9089 |
| 通道 channel | q1_trend_launch | 8 | 0.2689 | 0.1335 – 0.4004 | 0.007437 | 60.312 | -1.1146 |
| stop_pct 桶 | 0.6-1.2% | 11 | 0.1975 | 0.1675 – 0.2732 | 0.010126 | 1,221.7220 | -51.9803 |
| stop_pct 桶 | <=0.6% | 3 | 0.4002 | 0.3998 – 0.4004 | 0.005 | 60.2282 | -0.3644 |
| stop_pct 桶 | >1.2% | 12 | 0.1403 | 0.0792 – 0.1661 | 0.014173 | 1,070.2512 | -40.4587 |
| 名义桶 notional | 200-1000U | 4 | 0.1059 | 0.0792 – 0.1892 | 0.018941 | 761.7998 | -42.6139 |
| 名义桶 notional | <200U | 8 | 0.2689 | 0.1335 – 0.4004 | 0.007437 | 60.312 | -1.1146 |
| 名义桶 notional | >=1000U | 14 | 0.1656 | 0.1395 – 0.2001 | 0.012113 | 1,294.5659 | -49.0747 |

> 数据来源：stages/r03_h6.json cost_over_risk_stratified（initial_risk_usdt 逐仓显式传入 risk_usdt 或 initial_notional*stop_pct）  
> 计算/生成时间：2026-12-26T07:42:55Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本 cost-roundtrip-ratio-v2-0.002-per-initial-notional；任务书‘1x 成本/R 中位约 0.269’对应 1x/q1 窄止损结构，理论比例项与杠杆倍数无关（名义与保证金同乘杠杆相互抵消）。

### 4.4 Funding / 资金费审计与 R-02 healthcheck 状态

| Funding 路径 / 成本准入项 | 实测结果 | 原因码或判定规则 |
|---|---|---|
| 账本实测 funding 字段覆盖 | {"measured_funding_recorded_n": 0, "measured_path_note": "账本 PAPER_CLOSE/REDUCE 无实测 funding 金额字段（模型口径 const 5bps+5bps 不含 funding）-> 实测路径 UNKNOWN（不记 0）", "measured_path_funding_status": "UNKNOWN"} | measured_path_funding_status：原因码 FUNDING_FIELD_NOT_RECORDED_IN_LEDGER（账本事件未记录实测 funding → UNKNOWN，绝不按 0 补，item 187–188, 654） |
| funding_audit 完整结果摘要 | {"stress_bps_per_8h": 3.0, "stress_policy": "正 funding 收益不计，跨资金费点按名义 * 3bps 最坏方向加计额外成本", "positions_crossing_funding_n": 7, "funding_crossings_total": 7, "funding_status": "STRESS_BOUND_FAILED", "measured_funding_recorded_n": 0, "measured_path_note": "账本 PAPER_CLOSE/REDUCE 无实测 funding 金额字段（模型口径 const 5bps+5bps 不含 funding）-> 实测路径 UNKNOWN（不记 0）", "measured_path_funding_status": "UNKNOWN", "original": {"n_positions": 26, "mean_net": -3.569357971555962, "ci_low": -6.674902154950723, "ci_high": -0.5480515128387653, "mean_cost": 1.7442579200751736, "signed_headroom": -2.0463475788042462}, "stress_bound": {"n_positions": 26, "mean_net": -3.6492961700175, "ci_low": -6.736904546253747, "ci_high": -0.6198305690020607, "mean_cost": 1.824196118536712, "signed_headroom": -2.000495523992673}} | 原始 r01.json funding_audit（含 stress_bound 3bps/8h 压力路径逐仓计算）；压力失败原因码：STRESS_BOUND_FAILED（压力净额未满足正期望/headroom 白名单） |
| 成本+资金费门 readiness 总判定 | readiness_can_pass_now=False；paper_collection_must_continue=True | 规则版本 cost-sign-rule-v2-20261226 + prereg v2 h1_cost_gate.funding_rule：白名单仅 MEASURED_OK / STRESS_BOUND_OK / NOT_APPLICABLE_PROVEN；当前不在白名单 → 不 PASS，但继续 PAPER |
| 分母零/负/NaN/缺字段 | UNKNOWN / INVALID_INPUT 且 passes=False（测试覆盖） | test_invalid_and_unknown_inputs_never_pass passed；NOT_APPLICABLE 只能由逐仓时间证明不跨 UTC 00/08/16 结算点 |

> 数据来源：stages/r01.json funding_audit & readiness_interpretation + prereg v2 h1_cost_gate.funding_rule  
> 计算/生成时间：2026-12-26T07:42:51Z  
> 判定规则版本 / UNKNOWN 原因码说明：cost-sign-rule-v2-20261226；funding measured UNKNOWN 原因码 FUNDING_FIELD_NOT_RECORDED_IN_LEDGER。

| healthcheck 验证用例 | CLI / 函数实测结果 |
|---|---|
| schema_only | {"exit_code": 0, "out": {"mode": "schema-only", "status": "ok", "problems": [], "health_validation": {"path": "C:\\Users\\Huang\\AppData\\Local\\Temp\\tmp14y4ququ\\health.json", "problems": []}, "note": "schema-only 只... |
| liveness | {"exit_code": 0, "out": {"mode": "liveness", "status": "ok", "liveness_status": "PASS", "paper_collection_allowed": true, "liveness": {"liveness_status": "PASS", "problems": []}, "problems": [], "readiness_reference":... |
| readiness_w_full | {"exit_code": 1, "out": {"mode": "readiness", "status": "failed", "liveness_status": "PASS", "readiness_status": "FAIL", "paper_collection_allowed": true, "liveness": {"liveness_status": "PASS", "problems": []}, "read... |
| readiness_missing_window_exit_code | 2 |
| check_readiness 签名防旁路 | allow_not_run_cost 不在参数列表，传入抛 TypeError（r02.function_checks） |

> 数据来源：closure_controls.run_r02_healthcheck_demo（stages/r02.json）  
> 计算/生成时间：2026-12-26T07:42:53Z  
> 判定规则版本 / UNKNOWN 原因码说明：判定规则版本 cost-sign-rule-v2-20261226 / health-schema-v2：liveness 与 readiness 分离；schema-only 不冒充 readiness；readiness 缺 --window 或 --health-json 返回 exit 2；readiness FAIL 返回 exit 1 且 paper_collection_allowed=True。

## 第 5 页：持仓标签、QNT 生命周期和 equity 过渡状态（item 619, 263–287, 288–320）

| 指标组（W_full） | 笔数 | 净额合计 USDT | 标签版本与口径 |
|---|---|---|---|
| 原 reason=INITIAL_STOP_HIT 总数 | 9 | -91.7423 | 原始账本 reason（永久不改） |
| ├ 重分类 TRUE_INITIAL_STOP | 5 | -91.553 | sidecar mapping_version=stop-sidecar-v2-20261226（与任务书 -91.55 一致） |
| └ 重分类 PROTECTIVE_BREAKEVEN_STOP | 4 | -0.1894 | 保本止损，止损价在 entry 有利侧约 +0.1%，不计入真初始止损冷却与组合熔断 |
| 原 reason=INITIAL_STOP_HIT | 9 | -91.7423 | 按原始 reason 分组；分组有重叠赢家抵消，不可简单相加为总净亏（item 671–675） |
| 原 reason=COST_BREAKEVEN_TIMEOUT | 10 | -46.345 | 按原始 reason 分组；分组有重叠赢家抵消，不可简单相加为总净亏（item 671–675） |
| 原 reason=Q4_DEFENSIVE_EXIT | 3 | -1.5479 | 按原始 reason 分组；分组有重叠赢家抵消，不可简单相加为总净亏（item 671–675） |
| 原 reason=TP2_HIT | 1 | 0.6226 | 按原始 reason 分组；分组有重叠赢家抵消，不可简单相加为总净亏（item 671–675） |
| 原 reason=BREAKEVEN_STOP_HIT | 2 | 20.345 | 按原始 reason 分组；分组有重叠赢家抵消，不可简单相加为总净亏（item 671–675） |
| 原 reason=TP3_HIT | 1 | 25.8643 | 按原始 reason 分组；分组有重叠赢家抵消，不可简单相加为总净亏（item 671–675） |

> 数据来源：reports/strategy_optimization/20261226T074244Z-closure/r04_stop_label_sidecar.csv (sha256=74db7b0fea9cc9735e9cd81c78028a585196034a7078ee1b9e88fa0a91427a83)（CSV sha256=74db7b0fea9cc9735e9cd81c78028a585196034a7078ee1b9e88fa0a91427a83）+ windows_block.w_full_reason_groups；原始账本未改写核验 raw_ledgers_sha256_unchanged=True  
> 计算/生成时间：2026-12-26T07:42:55Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本：stop-sidecar-v2-20261226 / exit-reason-v2 / lifecycle_caliber_version=exit-reason-v2；跨标签版本原因桶合并必须标 **NOT_COMPARABLE_LABEL_VERSION**（item 282），总净收益与总胜率按原始全腿账本合并。

| R-04 控制/回放项 | 结果 | 说明 |
|---|---|---|
| 正控：两笔真初始止损相隔 30 分钟 | 组合熔断 True、单标的 4h 冷却 True、48h 滚动 24h 冷却 True；其他标的滚动冷却 False | 使用正式配置 load_entry_chain_config（regime_shadow）：{"config_path": "configs/entry_chain.dry_run_regime_shadow.json", "portfolio_stop_circuit_count": 2, "portfolio_stop_circuit_hours": 2, "post_initial_stop_cooldown_hours": 4, "rolling_window_h": 48... |
| 负控：伪造 reason=INITIAL_STOP_HIT 但 stop_provenance=Q2_BREAKEVEN | is_true_initial_stop_close 全 False，熔断与冷却全 False | is_true_initial_stop_close 优先级：非 PAPER_CLOSE → False；有 stop_class_v2 按其判定；有 stop_provenance 要求 INITIAL 且 reason=INITIAL_STOP_HIT；仅无新字段的旧 v1 回退 reason |
| 修改前 HEAD 行为对照 | HEAD 早保本 fixture reason=INITIAL_STOP_HIT vs 当前 BREAKEVEN_STOP_HIT (prov=EARLY_BREAKEVEN) | 根因 HEAD paper_trading.py:1036 仅凭 tp_consumed 为空判 INITIAL_STOP_HIT；当前按触发时 stop_provenance 判定 |
| post4h_active_before_entry_naive_n | 0 | counterfactual cooldown replay on W_full entries |
| post4h_active_before_entry_clean_n | 0 | counterfactual cooldown replay on W_full entries |
| rolling_active_before_entry_naive_n | 0 | counterfactual cooldown replay on W_full entries |
| rolling_active_before_entry_clean_n | 0 | counterfactual cooldown replay on W_full entries |
| portfolio_circuit_active_before_entry_naive_n | 0 | counterfactual cooldown replay on W_full entries |
| portfolio_circuit_active_before_entry_clean_n | 0 | counterfactual cooldown replay on W_full entries |

> 数据来源：closure_controls.run_r04_circuit_and_cooldown_controls（r04_controls.json）+ r04.cooldown_replay_comparison_w_full + prefix_controls.json  
> 计算/生成时间：2026-12-26T07:42:55Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本：is_true_initial_stop_close (exit-reason-v2)；differing_entries_detail=[]（按 item 287 不硬凑差异，逐笔解释：本窗口内三种现行规则严格执行时 naive/clean 拦截数一致，修复价值在标签/R/熔断纯洁性）。

### 5.3 QNT 离线逐根追赶（SHADOW_DONE）与生命周期时点

| 项目 | 值 | 来源 / 说明 |
|---|---|---|
| qnt_catchup_status（回执枚举） | SHADOW_DONE | 合法枚举 NOT_RUN / SHADOW_DONE / APPROVED / BLOCKED；未写生产账本，非 APPROVED |
| K 线数据来源与完整性 | Binance USD-M Futures public REST GET /fapi/v1/klines，URL=https://fapi.binance.com/fapi/v1/klines，抓取时间=["2026-12-26T06:35:30.766235+00:00", "2026-12-26T06:35:32.357780+00:00"] | 文件 sha256=3ce66208191a0dbcb085c3babfb1c81157177c0abadafa5fae800efeff069a81（内嵌 sha 字段 7ae324dab9ce5812fad26f7d269eb304013f8c27c8c988ddaa653f4b5eef2284）；完整性：{"expected_bar_count_from_span": 1464, "actual_bar_count": 1464, "declared_expected_bar_count": 1464, "first_open_ts": 1796940000, "last_open_ts": 1798256700, "first_open_utc": "2026-12-10T22:00:00Z", "last_open_utc": "2026-12-26T03:45:0... |
| 快照来源与未改动证明 | logs/2026-12/2026-12-26/paper_positions.json | sha256=f72ce96a6499013d18e9b29441d23f91e70690eeae9e139c982850cbb3391de2，回放前后未变=True |
| 出场时点与原因 | 首出场 2026-12-10T22:30:00Z；最终平仓 2026-12-10T23:00:00Z reason=TP3_HIT price=114.043263 | stop_provenance=INITIAL，schema=exit-reason-v2；override 适用性：{"Q2_Q3_Q4_overlay_applied": false, "reason_code": "EXPERIMENT_ID_NULL_IN_SNAPSHOT_OVERLAY_NOT_APPLIED", "evidence": "快照 experiment_id=None，Q2/Q3/Q4 防御覆盖层按代码条件仅对 experiment_id 非... |
| replay_progress（脱管追赶推进摘要） | {"bars_applied_to_position": 5, "post_close_noop_updates": 1459, "total_emitted_event_strings": 2} | 从 last_processed_kline_ts+900s 逐根顺序推进，绝不用最新价一次性跳平 |

> 数据来源：stages/qnt.json（provenance / outcome / replay_progress / bar_integrity_independent_check）  
> 计算/生成时间：2026-12-26T07:42:56Z  
> 判定规则版本 / UNKNOWN 原因码说明：生命周期口径版本 lifecycle_caliber_version=exit-reason-v2；历史不可复现 overlay 标 UNKNOWN/NOT_APPLIED（item 304）。

**QNT 实际推进生成的事件腿（applied_bar_trace 全部关键 bar 逐根明细在 stages/qnt.json 中）：**

| event | reason | bar 时间 (UTC) | 价格 | 腿 fraction / qty | 毛盈亏 | 出场成本 fee+slip | 建仓份额 memo | net_pnl(close-only) | net_pnl_full | 剩余比例 / prov |
|---|---|---|---|---|---|---|---|---|---|---|
| PAPER_REDUCE | TP2_HIT | 2026-12-10T22:30:00Z | 115.338842 | 0.35 / 4.878787 | 12.6417 | 0.5627 | 0.5754 | 12.079 | 11.5036 | 0.25 / INITIAL |
| PAPER_CLOSE | TP3_HIT | 2026-12-10T23:00:00Z | 114.043263 | 0.25 / 3.484848 | 13.5447 | 0.3974 | 0.411 | 13.1473 | 12.7363 | 0 / INITIAL |

> 数据来源：stages/qnt.json outcome.leg_details（隔离临时账本生成行，非生产账本）  
> 计算/生成时间：2026-12-26T07:42:56Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本：pnl_schema_version=2；persistence event 字段以 paper_trades.jsonl 行为准（TP3 最后一档返回字符串前缀虽为 PAPER_REDUCE，但持久化行 event=PAPER_CLOSE，见 returned_string_label_note）。

| Equity 过渡桥接项 | 数值 USDT | 恒等式与残差 |
|---|---|---|
| 腿毛盈亏合计 / 出场费用滑点 / 建仓份额 memo | 26.1864 / 0.9601 / 0.9863 | 建仓成本份额为 memo（已在原始 open 时从 realized_pnl 全额扣除，非本次新现金流） |
| close-only 净额增量 Σ net_pnl（本次账本 realized_pnl 真实增量） | 25.2263 | ledger_realized_pnl_delta_check_residual=-2.842170943040401e-14 |
| 交易全成本归因 Σ net_pnl_full | 24.2399 | net_pnl_full_identity_residual=0.0（差值即腿摊分建仓份额 memo） |
| 旧账面毛浮盈 → 账户 unrealized_pnl 桥 | 7.6945 − 0.9786 = 6.715915 | 残差 0.0；gross_u=7.694544 与任务书 291 的账户 unrealized=6.715915 差 0.978629，正是 _unrealized_pnl 扣的估计平仓 fee+slip(10bps)，非数据矛盾 |
| 账本 book equity（旧账面含陈旧浮盈） → 回放后全平仓 book equity | 9,573.450657 → 9,591.960999（变动 18.510342） | 期望恒等变动 18.510342，桥接残差 -4.050093593832571e-13 |
| 过渡项性质标签 | LIFECYCLE_CATCHUP_TRANSITION（非策略 alpha） | 不计入 v2 新 OOS 样本、不回填生产账本；过渡期 sizing equity 使用排除陈旧正浮盈的 reliable 口径 |

> 数据来源：stages/qnt.json bookkeeping_bridge + src/observability/paper_trading.py:290-328 stale_mark_report  
> 计算/生成时间：2026-12-26T07:42:56Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本：paper-equity-bridge-v2（item 311–314）；stale_mark_report 运行时验证见 task_closure_evidence（陈旧正浮盈剔除、陈旧负浮亏保留）。

## 第 6 页：AB 臂隔离和右删失处理（item 620, 321–348）

| 隔离/聚合项 | 实测值 | 机制说明 |
|---|---|---|
| 两臂独立 exit config 与 enforce_ledger_exit_mode | legacy 臂与 trend_capture 臂均 enforce_ledger_exit_mode=True；主账本 effective_paper_exit_mode 恒为 config.paper_exit_mode | 修复后同 fixture 下 decision_payload.exit_mode='trend_capture' 在 legacy 配置账本中不再生效（prefix_controls 当前 position.exit_mode='legacy'，HEAD 为 'trend_capture'） |
| 主账本与 shadow 边界 | MAIN_LEDGER_EXIT_MODE_GUARD=LOCKED_TO_CONFIG；AB 报告标仅 shadow 未通过确认性 OOS | ab_switch_state.json 只能影响 shadow 建议统计，不得改变主账本（item 208） |
| 整仓 REDUCE + CLOSE 合成对账 | REDUCE +10、+8、CLOSE -2：HEAD=-2 vs 当前=16 | 任务书 item 218 要求整仓净值 +16；HEAD 仅算 CLOSE 得 -2，当前按 position_id 全腿聚合得 +16 |
| legacy 全历史已平仓持仓（AB 账本口径，非 W_full 26 笔） | n=273；旧 close-only 求和 -230.7713 → 新全腿按仓求和 -96.7435 | 旧口径漏计 REDUCE 腿净额合计 134.0278 USDT（这就是自动切换资格曾失真的直接实证） |
| trend_capture 全历史已平仓持仓（AB 账本口径，非 W_full 26 笔） | n=279；旧 close-only 求和 -192.8788 → 新全腿按仓求和 -146.1508 | 旧口径漏计 REDUCE 腿净额合计 46.728 USDT（这就是自动切换资格曾失真的直接实证） |

> 数据来源：stages/r17_ab.json paper_ab_closed_stats_old_vs_new_on_ab_ledgers + prefix_controls.json + scripts/run_live_dry_run.py::paper_ab_closed_stats  
> 计算/生成时间：2026-12-26T07:43:00Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本：paper-ab-full-leg-net-pnl-full-v2（按 position_id 聚合 REDUCE+CLOSE 的 net_pnl_full）；enforce_ledger_exit_mode=True。

### 6.2 历史污染审计与全外连接四格账（canonical TP 修正后全新重算）

| 臂 / 配对统计 | 数值 | 原因码 / 备注 |
|---|---|---|
| legacy | {"positions_n": 106, "positions_with_exit_mode_mismatch_events": 5, "positions_with_reduce_legs": 50, "ledger_not_closed_at_cutoff_n": 3} | 来自真实 AB 账本日志去重后审计 |
| trend_capture | {"positions_n": 109, "positions_with_exit_mode_mismatch_events": 0, "positions_with_reduce_legs": 38, "ledger_not_closed_at_cutoff_n": 1} | 来自真实 AB 账本日志去重后审计 |
| 四格账 four_cell | {"legacy": {"N_start": 106, "N_paired": 106, "N_unpaired": 0, "N_unreadable": 0, "closure_ok": true}, "trend_capture": {"N_start": 109, "N_paired": 106, "N_unpaired": 3, "N_unreadable": 0, "closure_ok": true}} | closure_ok=True；N_unreadable=0；duplicate_key_conflicts=0 |
| 未配对样本处置（绝不静默丢弃） | unpaired_total=3，全部 reason_code=ARM_MISSING（样例 position_id 见下） | 全外连接 join 保留未配对在分母账与原因清单；禁 zip 禁 inner join（item 327–328） |
| 未配对示例前 2 笔（可读） | [{"symbol": "AVAXUSDT", "bar_open_time": 1797700500, "reason_code": "ARM_MISSING", "arm": "trend_capture"}, {"symbol": "BTWUSDT", "bar_open_time": 1797665400, "reason_code": "ARM_MISSING", "arm": "trend_capture"}] | 这 3 笔 trend_capture 独有记录未在 legacy 同五元组出现，不进入配对均值但完整保留在 N_unpaired 账中 |

> 数据来源：stages/r17_ab.json historical_exit_mode_pollution_audit / primary_admin_mtm_8h_simulated_fixed_entry；config_hash_label=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea  
> 计算/生成时间：2026-12-26T07:43:00Z  
> 判定规则版本 / UNKNOWN 原因码说明：配对键：五元组 symbol/bar_open_time/side/signal_id/entry_config_hash；signal_id 派生规则：历史日志无独立 signal_id 字段，派生为 f'{symbol}:{entry_time(bar open ts)}:{side}'（与 position_id 的三元组同源，跨两臂一致）

### 6.3 H3 主终点（固定 32 根 15m = 8h 行政 MTM）与并列敏感性

| 估计量/分层 | 配对数 / 闭合数 | 均值差 (treatment−legacy) USDT | CI95（簇级 bootstrap） | 簇数 / n_eff / MDE | 左尾5% / 最大不利 / top5右尾保留 |
|---|---|---|---|---|---|
| **主终点 admin MTM 32 根（含 10bps 假设平仓成本与建仓份额）** | n_pairs=106，闭合自然仓对照见右 | 0.062585 | [-0.025236, 0.219775] | 69 / 54.02 / 0.273749 | -0.18391 / -0.72877 / 1.3387 |
| 自然生命周期全腿敏感性（仅双方闭合，右删失单列） | n_closed_both=102（配对总数 106） | 0.065039 | —（敏感性不重算主 CI） | — | sum_natural_diff=6.634 |
| 分层 non_mirror | 20 | 0.363391 | [0, 1.147552] | — | 不外推至 DIRECT/PROBE 大仓（item 345） |
| 分层 mirror | 86 | -0.00737 | [-0.040384, 0.026856] | — | 不外推至 DIRECT/PROBE 大仓（item 345） |
| 通道 main_direct | 9 | 0.807537 | [0, 2.725436] | — | 分层敏感性 |
| 通道 main_probe | 6 | 0 | [0, 0] | — | 分层敏感性 |
| 通道 mirror_ab_sample | 86 | -0.00737 | [-0.040384, 0.026856] | — | 分层敏感性 |
| 通道 q1_trend_launch | 5 | 0 | [0, 0] | — | 分层敏感性 |

> 数据来源：stages/r17_ab.json primary_admin_mtm_8h_simulated_fixed_entry（admin_price_source=cutoff 前已闭合 Binance 公共 15m bar close + 固定行政时点假设平仓 10bps（共享价格源，跨臂一致））+ sensitivity_second_fill_assumption_tp_first_gap_stress（在 r17_ab.json 并列）  
> 计算/生成时间：2026-12-26T07:43:00Z  
> 判定规则版本 / UNKNOWN 原因码说明：CI 规格：{"n_boot": 4000, "seed": 42}；H3 状态 = **NOT_ESTABLISHED** / OOS 正式状态 = **NOT_ESTABLISHED**（CI 下界=-0.0252 <= 0，不满足 CI 下界>0 正向优势条件 item 341）。

- 右删失处理原则：trend_capture 更晚退出导致自然闭合样本集合不同（配对 106 对中双方自然闭合 102 对）；主终点统一在预注册固定 32 根行政时点用共享 15m close + 假设平仓成本 10bps 计 MTM，不依赖任何臂何时自然退出；固定时点绝不按各臂表现事后挑选（item 335–338）。自然生命周期均值只作并列敏感性并显式注明右删失样本未纳入其均值。

- R-17 配对负控：`run_r17_pairing_negative_controls` 全部通过（删一臂 1 条 → 跨臂 N_unpaired=1 且四格闭合；交换两条不同入场时间记录 → 稳定键 join 失败产生 unpaired，绝不按位置错配）。第二 fill 假设（`tp_first_and_open_gap_stress`）结果存于 `stages/r17_ab.json` 并列。

## 第 7 页：数据健康、PIT 和单位审计（item 621, 349–379）

| 样例 | status（闭集五态内） | reason_codes | would_reject / hard_gate_applied | bar_age / 容差(s) | 量额一致性 / quote_volume 状态 |
|---|---|---|---|---|---|
| real_btc_15m_at_cutoff | LIVE | ["LIVE"] | False / False | 922 / 1,000.0000 | True / OBSERVED |
| degraded_cache_fallback | DEGRADED_CACHE | ["DEGRADED_CACHE"] | True / False | 922 / 1,000.0000 | True / OBSERVED |
| injected_gap | GAP | ["GAP", "NON_CONTIGUOUS_BARS"] | True / False | 922 / 1,000.0000 | True / OBSERVED |
| stale_last_two_bars_removed | STALE | ["STALE"] | True / False | 2,722.0000 / 1,000.0000 | True / OBSERVED |
| insufficient_history_80_of_240 | INSUFFICIENT_HISTORY | ["INSUFFICIENT_HISTORY", "WARMUP_BARS_INSUFFICIENT"] | True / False | 922 / 1,000.0000 | True / OBSERVED |
| volume_quote_mismatch_injected | LIVE | ["LIVE", "VOLUME_QUOTE_MISMATCH"] | True / False | 922 / 1,000.0000 | False / OBSERVED |

> 数据来源：stages/r18_pit.json samples（evaluate_market_data_health 输出）  
> 计算/生成时间：2026-12-26T07:43:00Z  
> 判定规则版本 / UNKNOWN 原因码说明：data_gate_version=market-data-shadow-v1；闭集五态覆盖 ok=True。规则：STALE 容差=900s bar + 10s post-close delay + 90s 网络裕量=1000s，非墙钟整点；DEGRADED_CACHE 缓存回退不与纯主源混 lineage（item 356）；量额不一致是叠加拒绝标记，不把五态闭集撑破成第六态。

| 数据健康项 | 结果 | 解释与规则 |
|---|---|---|
| R-19 新开仓硬门开关 | r19_hard_data_gate_enabled=False（保持关闭） | 合规状态（item 563, 723）：影子周未完成前硬门必须关闭。若未来申请开启，硬门只把 DIRECT/PROBE 降为 WATCH 或 NO_TRADE（item 360），且必须升级 data_gate_version 并单独标版本过渡（item 365–366） |
| 硬门是否包裹出场 | 否（hard_gate_applied=false，_update_position / update_position_only 不被包裹） | 已持仓遇到新鲜 K 线触及 stop_price 必须允许出场（item 361–362） |
| STALE/GAP 样本在回测中的处理 | 保留不删除（item 363–364, 657） | 负控样例保留在覆盖分母并带 would_reject 标记，绝不删样本提收益 |
| R-18 影子覆盖未平仓池外标的（item 722） | update_pool_external_positions 含 market_data_health_shadow 计算=True | 池内标的影子字段在 decisions payload market_data_health_shadow；池外标的在 info['market_data_health_shadow']，并汇总进 summary.assumptions 与 write_health 的 market_data_health_shadow_pool_external（hard_gate_enabled=false） |
| 影子误报率 / 越界放行率（1 周验证门） | UNKNOWN（误报率/越界放行率尚无线上样本） | 原因码：SHADOW_WEEK_SAMPLE_ZERO_VPS_NOT_RESTARTED_YET（item 357–359）。只有影子满 1 周且误报率达预注册标准后才可申请开启硬门；当前开启硬门任务标 PARTIAL，而第 15 节 item 723 要求的硬门保持关闭已满足 |

> 数据来源：stages/r18_pit.json + scripts/run_live_dry_run.py 源码 AST/字符串核验（task_evidence._pool_external_shadow_ast_check）  
> 计算/生成时间：2026-12-26T07:43:00Z  
> 判定规则版本 / UNKNOWN 原因码说明：UNKNOWN 已附原因码；data_gate_version 开启硬门前后不得混用同一版本字符串。

### 7.3 PIT、单位与 warmup 审计结果

| 审计项 | 实测值 | 结论与边界 |
|---|---|---|
| PIT：上游内部过滤路径 | pipeline_pit_ok=True, exact_equal=False | 管道自身过滤未来数据，删除 t 后行情重算结果逐位相等 |
| PIT：外部调用方直接喂原始未截断列表（负控） | raw_caller_filters_pit=False, exact_equal=False（baseline {"15m": 49802.59, "1h": 49795.805, "4h": 48119.23} vs raw {"15m": 49756.895, "1h": 49755.42, "4h": 48346.21}） | 不包装 filter_closed_bars 时注入未来 bar 确实改变结果 → 负控抓出风险（不掩盖） |
| PIT：经 filter_closed_bars 包装后 | raw_caller_filters_pit=True, exact_equal=True, unclosed_1h_excluded=True | t 时刻特征只依赖 t 前已闭合数据（item 368–372 通过） |
| 线上 PIT 代码事实 | scripts/run_live_dry_run.py 的 fetch_public_klines 以拉取时刻 wall-clock time.time() 丢弃 close_time_ms>=now_ms 的未闭合 bar；public_market_context 本身不调用 filter_closed_bars（依赖调用方已截断） | t-1 及以前滚动分位非 lookahead，但分位值随窗口漂移，不能与冻结静态阈值混称；替换静态阈值需独立预注册。 |
| 单位契约 | {"price": "USDT_per_base_asset", "quantity": "base_asset", "quote_volume": "USDT", "notional": "USDT", "fee_rate_bps": "bps_of_notional", "return_pct": "fraction_not_percent_number", "contract_unit_note": "Binance USDT-margined perpetual quantity is measured in base asset units (币/base 数量); exchange contracts (张) and base coins must not be mixed without explicit contract-size conversion."} | quantity 为币/base 单位（合约‘张’换算必须显式声明 contract_size）；return_pct 存小数 fraction 而非百分数 |
| 单位审计正控 / 负控 | 正控 ok=True；负控 ok=False problems=["MISSING_UNIT_LABEL:price", "INVALID_PRICE_SOURCE:entry_fill_price"] | unit_audit_checks_pass=True；audit_units 规定裸键 fee 必须显式声明 fee_unit 为 bps 才放行（防止把 USDT 手续费金额当费率）；USDT 金额应使用 fee_usdt_amount 等明确命名 |
| warmup 元数据样例 | {"insufficient_200_of_240": {"warmup_bars": 240, "actual_bars": 200, "first_valid_ts": null, "status": "INSUFFICIENT_HISTORY"}, "sufficient_250_of_240": {"warmup_bars": 240, "actual_bars": 200, "first_valid_ts": null, "status": "INSUFFICIENT_HISTORY"}} | warmup_bars 要求下 200/240 报 INSUFFICIENT_HISTORY（first_valid_ts=None），250/240 正常产出 first_valid_ts（item 367） |

> 数据来源：stages/r18_pit.json pit_audit / unit_audit / warmup_metadata_sample + tests/test_pit_audit.py（5 用例全过）  
> 计算/生成时间：2026-12-26T07:43:00Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本：pit-audit-v1 / unit-contract-v1（src/observability/pit_audit.py）；item 367–379 测试节点全部 passed。

## 第 8 页：负控、正控和 meta-负控结果（item 622, 380–407）

### 8.1 修改前在 HEAD 代码上的负控证明（item 551, 594）

| 负控项 | HEAD 修改前输出（能红） | 当前修改后输出（变绿/拦截） | HEAD 负控红 / 当前修复 |
|---|---|---|---|
| R-01 abs 成本余量 | PASS (headroom=2.0463) | NEGATIVE_EXPECTANCY (passes=False) | True / True |
| R-00/R-17 payload.exit_mode 覆盖 | HEAD position.exit_mode=trend_capture | 当前 position.exit_mode=legacy | True / True |
| R-00 paper_ab_closed_stats 漏 REDUCE | HEAD realized_pnl=-2 | 当前 realized_pnl=16 | True / True |
| R-04 早保本误标 | HEAD reason=INITIAL_STOP_HIT | 当前 reason=BREAKEVEN_STOP_HIT, stop_class_v2=PROTECTIVE_BREAKEVEN_STOP, is_true_initial=False | True / True |
| R-05 池外管理缺失 | HEAD 有 update_pool_external_positions=False | 当前有=True | True / True |

> 数据来源：stages/prefix_controls.json（git show HEAD:<file> 内存独立 exec/AST 抽取，不改工作树）  
> 计算/生成时间：2026-12-26T07:42:48Z  
> 判定规则版本 / UNKNOWN 原因码说明：判定规则版本：prefix-control-head-baseline-v1：必须在 HEAD 上真实产生错误行为/错误 PASS（红），在当前代码上恢复正确行为（固定），两者皆 True 才算完成负控闭环。

### 8.2 旧负控严格审计与正控并列（item 403, 406–407）

| 口径 | 分母 | 通过/红数 | 比率 | 说明与独立夹具核验 |
|---|---|---|---|---|
| 旧负控脚本原始 observed_red | 53 | 53 | 100.00% | not_red_ids=[]（注：任务书 item 406 写 52 条，实际脚本产出 53 条，逐条审计见 r20 代码） |
| 严格业务断言层真红 | 53 | 48 | 90.57% | 其中 5 条为 LITERAL_COMPARISON_STUB（非业务断言红），ID：NC-COST-06, NC-DATA-10, NC-DEN-08, NC-RISK-04, NC-STAT-09 |
| 旧正控通过率（与拦截率并列） | 20 | 20 | 100.00% | 未触发/失败明细 untriggered_negative_ids=[]；non_business_failure_ids=["NC-COST-06", "NC-DATA-10", "NC-DEN-08", "NC-STAT-09", "NC-RISK-04"] |
| 独立字面量夹具重测真实成本门（替代 5 个字面量桩验证） | 正 2 / 负 4 | 正过 2 / 负业务红 4 | interception=100.00%，false_reject=0.00% | gate_verdict=VERIFIED_PROBES（预期值写死字面量，绝不调用被测函数生成） |

> 数据来源：stages/governance.json legacy_negative_controls_replay / meta_gate_probes（strict_business_audit 与独立 fixtures）  
> 计算/生成时间：2026-12-26T07:43:00Z  
> 判定规则版本 / UNKNOWN 原因码说明：判定规则版本：validator-governance-v2（audit_legacy_negative_controls / evaluate_gate_probes）；业务拦截率与正控通过率必须并列，不得只报其一（item 407）。

### 8.3 Meta-负控（哑门）、last_true_red 与原因码治理

| 门控 / 治理项 | 实测输出 | 判定（item 726/727/388） |
|---|---|---|
| 恒 PASS 哑门 | gate_verdict=FALSE_GREEN_GATE，interception_rate=0，miss_rate=1 | caught_by_meta_negative=True → PASS（item 726，规则 validator-probes-v2） |
| 恒 REJECT 哑门 | gate_verdict=MIXED_FAILURE，positive_passed=0/2，false_reject_rate=1 | caught_by_positive_controls=True → PASS（item 727，被正控不误杀率抓出） |
| 抛 ImportError 哑门 | verification_status=UNVERIFIED_OR_FAILED，gate_verdict=MIXED_FAILURE | import_error_gate_not_verified_and_not_last_true_red=True：宿主异常 ≠ 负控证据 |
| last_true_red_at 刷新治理 | after_IMPORT_ERROR={"last_true_red_at": 1000, "last_true_red_reason": "BUSINESS_ASSERTION_RED", "consecutive_green_count": 0, ...；after_TIMEOUT={"last_true_red_at": 1000, "last_true_red_reason": "BUSINESS_ASSERTION_RED", "consecutive_green_count": 0, ...；after_BUSINESS_ASSERTION_RED={"last_true_red_at": 5000, "last_true_red_reason": "BUSINESS_ASSERTION_RED", "consecutive_green_count": 0, ... | semantics_verified=True：只有业务断言层命中负控才刷新 last_true_red_at |
| 原因码 schema v2 与兼容 | reason_schema_version=reason-schema-v2，pass=True，兼容窗口 "双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_thres... | token_checks={"stable_token": true, "legacy_10_00": true, "other_value_12_50": true, "pipe_string": true, "short_not_matched": false, "hardcoded_10_00_match_left_in_run_live_dry_run": false} |
| UNKNOWN 分母与原因码 | n_eligible=5，n_judged=0，evidence_coverage=0，status_counts={"OK": 1, "UNKNOWN": 1, "NOT_RUN": 1} | missing_reason_ids=["e2", "e4"]，reason_violation_ids=["e2", "e4"]；区分 EMPTY/UNKNOWN/NOT_RUN/PENDING/UNVERIFIABLE |
| 参数网格 n_trials 自动计数 | grid_trial_counter_sample={"grid": {"cooldown_h": [4, 12, 24], "min_stops": [1, 2]}, "n_trials": 6}；overall_governance_checks_pass=True | 规则版本：governance-item380-407-v2 |

> 数据来源：stages/governance.json meta_gate_probes / last_true_red_exercise_governance / reason_codes_schema_v2 / denominator_unknown_governance  
> 计算/生成时间：2026-12-26T07:43:00Z  
> 判定规则版本 / UNKNOWN 原因码说明：UNKNOWN / 缺 reason 样本均保留在 eligible 应评估分母并带原因码（item 383–386）。

## 第 9 页：v2 预注册状态（item 623）

> 注：本节对应任务书 `## 8. OOS 预注册 v2 强制规格`（文件第 357–383 行强制规格）与阶段 4 item 581–589。

| 锁定项 | 值 | 核验状态 |
|---|---|---|
| prereg_version / prereg_hash | ai300-oos-prereg-v2-20261226 / 82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730 | prereg_hash_algorithm=sha256(canonical_json_without_prereg_hash) |
| 文件 SHA256（json / md） | json=caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560；md=3912a0bae131fc880fdb2f0dee4d645e8a9360b1f53926bf0a2f6941e675063e | 锁定回执记录 json=caf7f71bb9736341…，verify-only 退出码 rc=0=True |
| 锁定时间 / 观察 cutoff | locked_at=2026-12-26T06:49:10Z (unix=1798267750)；observed_cutoff_unix=1798257622 (2026-12-26T04:00:22Z) | 本地账本最大 bar 时间戳=1798242300 (2026-12-25T23:45:00Z) ≤ cutoff → 签发时无前瞻、无 v2 OOS 数据被读取 |
| v1 预注册保护（item 144, 728） | v1.json sha256=bf166b10a871176bd8d1b98033515aba66e22d962039ad0c151eccc844c61603；v1.md sha256=4eb43688e175a7fd416f042ea807dcbb3d9cf99c2caedec5af33ac1b82a02761 | v1_sha256_unchanged=True（v2 并列新增不替代 v1，supersedes_note=并列新增 v2；不修改、不替代 v1 历史文件与 v1 已发布结果，v1 历史结论边界原样保留。） |
| raw receipt 与回执绑定 | 回执 oos_prereg_version='v2'（符合任务书 691 枚举 v1/v2/NOT_ISSUED），完整版本串另列 oos_prereg_version_full=ai300-oos-prereg-v2-20261226 | 枚举字段与完整版本字段同时给出，互不混用 |

> 数据来源：docs/plans/ai300_oos_prereg_v2.json (sha256=caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560)；reports/strategy_optimization/20261226_audit/prereg_v2_lock_receipt.json (sha256=1007d7a1c0c3a28a9ed9a24d89c500751939c75a03ca11b9d3c7a10d37d0fc9d)  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：规则版本：issue_prereg_v2.py --verify-only（canonical json sha256 校验）+ preflight fail-closed。

### 9.2 事前冻结的窗口、家族与候选规格（读自锁定文件原文/值）

| 规格维度 | 预注册冻结值 |
|---|---|
| OOS 窗口与起止 | start_rule: start_ts = 首个满足 open_time >= max(locked_at_unix, v2_restart_process_start_unix) 的 15m bar open_time（左闭）；end_ts_formula: end_ts = start_ts + 14 * 86400（entry_time 左闭右开 [start_ts, end_ts)）；accrual_days=14，grace_period_hours_after_end=48 |
| 停止与读数规则（防事后挑显著） | stop_rule: 固定行政窗口：禁止因显著而提前停读、禁止因不足功效而事后延长窗口；14 天到期 + 48h 宽限后一次性读确认性结果；窗口内只允许 liveness/readiness 非确认性监控（INTERIM_MONITOR_NON_CONFIRMATORY），不得宣布 GO |
| 读数与欠功效规则 | readout_ts_formula: readout_ts = end_ts + 48*3600（最长持仓 max_hold_bars=32 根 15m = 8h，48h 宽限充分闭合；届时仍未闭合者按 end_ts 收盘价 MTM + 10bps 假设平仓成本计入，并单列标记 ADMIN_MTM_FALLBACK）；underpowered_policy: 读数时若 n_blocks < 10 或 mde > target_effect -> verdict=UNDERPOWERED（既不记 PASS 也不记证伪 FALSIFIED）（UNDERPOWERED 既不记 PASS 也不记证伪 FALSIFIED） |
| 重启身份绑定 | v2_restart_process_start_unix 取分支 20261226 代码在 VPS 重启后第一条 runtime.out process_start 行的时间戳（UTC），写入 run_manifest 并与本预注册 hash 绑定 |
| 确认性家族与多重检验 | hypotheses=['H1', 'H4', 'H5']，m=3，method=holm-step-down-v1（标准 step-down 单调校正），alpha=0.05；p_value_rule: 簇级 bootstrap（n_boot=10000, seed 预注册固定 20261226）双侧 p = min(1, 2*min(P_boot(mean<=0), P_boot(mean>=0)))；H1/H4/H5 均要求方向为正且 Holm 校正后 p_adj < 0.05 |
| H1 成本门（控制臂基线） | rule_version=cost-sign-rule-v2-20261226；primary_cluster_key=symbol\|utc_day（按 entry_time 的 UTC 日期分桶）；mean>0/ci_low>0/ci_high>0、signed_headroom>=1.0、min_blocks=10、mde_max=1.4048；funding allowed=["MEASURED_OK", "STRESS_BOUND_OK", "NOT_APPLICABLE_PROVEN"] |
| H4 候选规格（唯一保本变体） | {"candidate_profile": "early_be_1r（唯一确认性保本变体：early_breakeven_enabled=True, trigger_r=1.0，其余与 legacy 完全一致）", "control_profile": "legacy", "endpoint_primary": "固定行政随访 32 根 15m（8h）的 MTM 净价值（含建仓份额成本与假设平仓成本 10bps）", "endpoint_sensitivity": "自然生命周期闭合全腿 net_pnl_full（并列报告右删失数）", "fill_assumptions_both_reported": ["paper_stop_exact_legacy_order", "tp_first_and_open_gap_stress"], "fixed_entry_source": "W_v2 内主账本实际开仓信号（冻结 symbol/side/entry_price/quantity/stop_pct/entry_ts/signal_id）", "pass_extra_conditions": "paired mean_diff ci_low>0 且 Holm p_adj<0.05 且 left_tail_5pct_diff >= -5 USDT 且 top5_right_tail_retention >= 0.5 且 mfe_mirage=False（随机时点同持有期安慰剂均值 < 0.5*真实改善）且 n_blocks>=10"} |
| H5 候选规格（同风险预算） | {"baseline_sizing": "既有配置 sizing（risk_first_sizing_enabled=False：名义先按 equity*channel_risk_pct/stop_pct，再按 equity*max_single_trade_risk_pct/(stop_pct*leverage) 封顶）", "candidate_sizing": "risk_amt = equity * 0.006，qty = risk_amt / \|entry_price - initial_stop_price\|，stop_dist<=0 记 INVALID_STOP_DISTANCE 拒建并保留分母披露", "endpoint_primary": "固定行政随访 32 根 15m（8h）MTM 净价值（同一路径同一入场时点）", "leverage_max_margin_cap": 4.0, "over_leverage_policy": "scale_down（事前冻结：名义超 equity*4 时等比缩量；绝不中途切换策略）", "r_pct": 0.006, "r_pct_source": "configs/entry_chain.dry_run_regime_shadow.json 的既有 direct_risk_pct=0.006（非本轮收益拟合）"} |
| 探索层（不进确认家族）与禁止捷径 | {"exploratory_only": ["H6 stepSize/minNotional 三臂与成本/R 分层", "H7 新入池成员观察期（<3 次换池或 <15 簇一律 UNDERPOWERED）", "H8 冷却候选（带随机假止损时间戳安慰剂）", "H9 BTC beta 残差化（BETA_PROXY）"], "prohibited_shortcuts": ["禁止 ENA/VVV 或任何单一标的永久黑名单（除非走独立的正式池规则修订与 OOS 预注册）", "禁止直接收紧线上冷却时间或直接把生产 paper_exit_mode 切到 trend_capture", "禁止修改 v1 预注册文件、weekly_20261226 原始归因/反事实 JSON 或历史账本以美化结果"]} |
| 当前 OOS 正式状态 | NOT_ESTABLISHED（OOS 确认样本 n=0） | 原因码：VPS_NOT_RESTARTED_V2_WINDOW_NOT_STARTED（item 571/581–587）；S1/S2/S3 与 W_full 均不得拼入修复后 v2 OOS |
| 指标公式独立固化 | prereg_v2_metric_definitions_lock.json（definition_version=baseline-top5-net-retention-v1 等） | prereg v2 只写 top5_right_tail_retention 字段名与阈值未内嵌公式，故在任何 v2 OOS 数据前用独立锁定文件固化公式 sha 并绑定 prereg_hash；prereg v2 本体与 hash 0 改动 |

> 数据来源：docs/plans/ai300_oos_prereg_v2.json (sha256=caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560) 只读解析 + reports/strategy_optimization/20261226T074244Z-closure/prereg_v2_metric_definitions_lock.json (sha256=d6794a15e6b4db5ba193170f3d7bbae57088dbe55f88f01194fbc668bdaffcd5)  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：确认性 OOS PASS 判定规则版本：cost-sign-rule-v2-20261226 + holm-step-down-v1（仅当未来 14 天 v2 窗口读数全部达标才可将策略改为 PASS；当前 live_permission 恒 false）。

## 第 10 页：P2 候选及 NO-GO 事项（item 624, 634–665）

### 10.1 候选实际触发、NOT_EXERCISED 与候选/基线搜索次数（item 634–635）

| 候选 | 层级 / 离线状态 | 实际触发次数 | NOT_EXERCISED 数量 | 候选 n_trials / 基线 n_trials | 主终点/核心效果与 CI/簇/MDE 摘要 |
|---|---|---|---|---|---|
| H4 early_be_1r | 预注册确认性候选（离线影子）：CANDIDATE_PASSES_OFFLINE_SHADOW_ONLY（OOS=NOT_ESTABLISHED） | 早保本触发总次数 9（覆盖入场 9/26） | 候选级 not_exercised=False（0） | 1 / 1（legacy 固定基线） | 主 fill mean_diff=1.0226，CI=[0.04, 2.4475]，簇=22，MDE=2.3373；第二 fill mean_diff=0.9723，CI=[0.04, 2.3696] |
| H5 risk_budget r_pct=0.006 | 预注册确认性候选（离线影子）：NOT_ESTABLISHED_OR_REJECTED_OFFLINE | 建仓成功 26/26（scale_down 政策保留样本） | 拒建保留分母 n_rejected_sizing=0 | 1 / 1 | 主 fill mean_diff=-22.035，CI=[-37.4355, -6.2295]，簇=22，MDE=26.7806，p=0.0082；第二 fill mean_diff=-22.035，CI=[-37.4355, -6.2295] |
| H6 步长/最小名义三臂 | 探索层机制验证（MODELLED_NOT_OBSERVED 除步长表外） | 步长约束臂实际成交 26/26 | 未成交样本数（保留分母）=0 | 规则机制对照：候选 1 / 基线 1 | 理想臂净和 -92.8033 vs 步长臂净和 -92.7457（delta 0.0576）；step_size=None 负控拦截见 stages/p2.json |
| H7 新入池成员观察期 | 探索层：UNDERPOWERED | 含新增成员独立换池事件 2 次（要求>=3）；新入池标的交易 8 笔 | 簇数不足项：新入池簇 6 < 要求 15（簇不足全部计入未满足样本） | 候选规则 1（冻结 7 天观察）/ 基线 1 | 新成员净均值 -7.6696（净和 -61.3565），伪新入池老标的安慰剂均值 2.6576 |
| H8 冷却候选（3 个事前机制） | 探索层：EXPLORATORY_ONLY | n_exercised=1（候选 1 拦 0、候选 2 拦 0、候选 3 拦 3） | n_not_exercised=2（占 3 个候选中的 2 个） | 3（代码 count_trials_from_grid 自动计数）/ 1 | 逐候选避免亏损/错杀盈利/净效应/安慰剂见 10.4 表 |
| H9 BTC beta 残差化 | 解释性诊断：EXPLORATORY_BETA_PROXY_ONLY（BETA_PROXY） | 可估 beta 交易 26/26 笔 | 未覆盖样本 n_trades−n_ok=0（原因码在逐笔 rows 中） | 诊断规则 1 / 基线 1（非参数搜索） | 原始净和 -92.8033 → 去 beta 残差净和 -185.9949（残差均值 -7.1537），beta 中位 0.8483 |

> 数据来源：stages/p2.json（H4–H9 重算）+ stages/r03_h6.json h6 三臂 + grid_trial_accounting（{"h4_confirmatory_grid_size": 1, "h5_confirmatory_grid_size": 1, "h8_exploratory_cooldown_trials_counted_by_code": 3, "n_trials_per_arm_ledger": [{"candidate_id": "H4_early_be_1r", "layer": "预注册确认性候选（OOS 未读）", "candid...）  
> 计算/生成时间：2026-12-26T07:43:02Z  
> 判定规则版本 / UNKNOWN 原因码说明：探索层 Holm（EXPLORATORY_JOINT_ON_HISTORICAL_W_FULL_NOT_OOS）仅自检装置：H1/H4/H5 在 W_full 历史样本上的联合 Holm p_adj 不授予 OOS 资格；权威确认性 Holm 只在未来 v2 OOS 执行。候选成本/R：H4 两臂平均成本见 10.2 arm_summary；H5 同一路径费用规则一致。

### 10.2 H4 / H5 两臂指标与右尾/左尾细节（item 421–430, 445）

| H4 臂（主 fill 假设） | n | 胜率 (胜/n) | 均值 net | 总净额 | PF | 左尾5% / 最小净 | 总成本 | 成本后 MFE 捕获比 | 右删失 n |
|---|---|---|---|---|---|---|---|---|---|
| legacy | 26 | 15.38% (4/26) | -3.6555 | -95.0438 | 0.3338 | -21.1394 / -21.6194 | 45.3522 | -0.3017 | 0 |
| early_be_1r | 26 | 15.38% (4/26) | -2.6329 | -68.4551 | 0.4102 | -21.1394 / -21.6194 | 45.3257 | -0.2173 | 0 |

> 数据来源：stages/p2.json H4_exit_fixed_entry.paper_stop_exact_legacy_order.arm_summary（主终点为配对差均值，胜率/成本后捕获率仅并列展示）  
> 计算/生成时间：2026-12-26T07:43:02Z  
> 判定规则版本 / UNKNOWN 原因码说明：H4 离线通过判定版本：prereg v2 confirmatory_family.H4（ci_low>0 且 Holm p_adj<0.05 且 left_tail>=-5 且 top5_retention>=0.5 且 mfe_mirage=False 且 n_blocks>=10）。实测：top5_retention=1（定义版本 baseline-top5-net-retention-v1，公式已在 prereg_v2_metric_definitions_lock 固化）、left_tail_diff=0、cluster_bootstrap p=0.0056、历史 m=3 探索 Holm H4 p_adj=[0.0168]、mfe_mirage=False（安慰剂均值 -0.0916 vs 真实改善 1.0226）、must_fail_paths_detected=True（两路径 diff=[-33.76620000000006, -33.83380000000007]）。

- H4 改善集中度与边界（诚实披露）：配对改善净差总和为 26.5887 USDT，其中最大正贡献对 `BTWUSDT:1797665400` 贡献 18.8335 USDT（占净差总和 70.83%，占绝对差总和 70.83%）；前 3 大绝对差对为 [["BTWUSDT", 18.834], ["VVVUSDT", 5.423], ["ENAUSDT", 1.616]]。基线 top 正收益仅 4 笔且全部保留率 1.0，说明改善来自提前砍掉个别大亏单而非提高胜率（两臂胜率均 15.38%）。**因此 H4 离线影子通过绝不外推为 OOS PASS，NO-GO 于 LIVE。**

- H5 口径解读：item 433-436：候选臂 risk_amt=equity*r_pct 为跨通道统一的固定风险预算规则，与当前分层 sizing 的平均风险金额不同（本窗基线均值约 11U vs 候选均值约 58U）；总额差异包含风险敞口放大效应，因此附 arm_summary 诊断，确认性 OOS 只按预注册主终点判定。 基线平均初始风险 11.0169 USDT vs 候选平均初始风险 57.7988 USDT；margin cap 缩量样例 SIZED_OK_SCALED_BY_MARGIN_CAP，拒建样例 reason_code=EXCEEDS_MAX_LEVERAGE_REJECTED，stop_dist 减半数量比实测见 task_closure_evidence H5（约 2.0）。两套 fill 均显著负改善，离线不支持候选。

### 10.3 H8 冷却候选逐行（避免亏损 vs 错杀盈利 vs 随机时间戳安慰剂，item 472–478）

| 候选机制 | 触发拦截 blocked_n | 避免亏损 USDT | 错杀盈利 USDT | 净效应 USDT | 安慰剂净效应 USDT | candidate_status / proxy_suspect |
|---|---|---|---|---|---|---|
| one_true_stop_4h_cooldown_existing_post4h | 0 | 0 | 0 | 0 | 0 | NOT_EXERCISED / False |
| two_true_stops_48h_24h_existing_rolling | 0 | 0 | 0 | 0 | 0 | NOT_EXERCISED / False |
| one_true_stop_48h_24h_tightened_diagnostic_only | 3 | 19.4602 | 25.8643 | -6.4041 | 38.6555 | EXPLORATORY_REGIME_PROXY_SUSPECT / True |

> 数据来源：stages/p2.json H8_cooldown_with_placebo（清洗后真初始止损输入 + 共同随机数假止损时间戳安慰剂）  
> 计算/生成时间：2026-12-26T07:43:02Z  
> 判定规则版本 / UNKNOWN 原因码说明：探索层规则：blocked_n=0 一律 NOT_EXERCISED 且禁止将 0 vs 0 判为 regime proxy；收紧候选净效应为负且劣于随机时点安慰剂 → 不收紧冷却（item 469, 477–478）。

### 10.4 外部建议作者独立性与来源重复（item 636–640）

| 独立性维度 | 实测数值 | 纪律结论 |
|---|---|---|
| 广播帖数 vs 独立作者数 | 140 条广播 / **66 个唯一 author_id**；最高产单个作者 14 帖（占 10.00%）；跨多个 A/B/C 类别的作者 11 个 | **140 条广播来自 66 个作者，不是 140 份独立验证**；帖数 ≠ 独立实证票数（item 637–638） |
| 分类条数与各类唯一作者（类别间重叠） | items_per_category={"A": 60, "B": 56, "C": 24}；unique_authors_per_category={"A": 22, "B": 39, "C": 16} | 同一作者跨类别重复发帖，分类作者数相加 > 66 |
| 窗口新旧与预览/营销质量 | window_age_status={"窗口内新帖": 27, "旧条重展": 91, "创建时间未知（仅预览投递）": 22}；全文可用 118、仅预览 22；营销标记 11 条 | 大量为窗口前旧帖重展与预览，不能当本窗口新增独立证据 |
| 市场标签分布（关键） | market_context_tag_counts={"通用方法或非金融/未特指市场": 113, "A股/ETF为主": 25, "币圈/加密或合约相关": 2} → **币圈/合约相关仅 2 条（1.43%）**，A股/ETF 标签 25 条 | **币圈/合约标签只有极少数，A 股制度口径（T+1、涨跌停、整手100股）不得直接移植到 Binance USDT 永续**（item 639, 662） |
| 其他口径来源（不与 66/140 混用） | messages=27 条，internal_advice=20 条 | 跨帖+消息合计来源数与广播作者数是不同统计口径，分别列示不混称 |

> 数据来源：reports/analysis/weekly_20261226/external_advice_20261219_20261226.json（sha256=6dd71faea798643fd2e70c11a1e26a620f5390681783b60c3f3817b4be0fa8b1）由 compute_external_stats 实时统计  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：外部 Agent 建议只用于提出可证伪假设，不是 alpha 证据（item 640）；所有外部建议落地候选均须走预注册离线影子与 v2 OOS，本轮未将任何外部建议直接写进生产参数。

### 10.5 NO-GO 事项与绝对禁止策略改动核查清单（item 641–665）

| 禁止事项（item） | 结论 | 代码/数据核验依据 |
|---|---|---|
| 641–643 放宽初始止损/推迟 24h/跨日扩大止损提高胜率 | NO-GO / 未做 | tracked configs 0 diff，PaperExitConfig 默认与 CANONICAL_EXIT_SPEC 未改 |
| 644 延长 COST_BREAKEVEN_TIMEOUT | NO-GO / 未做 | cost_breakeven_timeout 相关 config 值未改（regime_shadow sha 不变） |
| 645–646 主账本切 trend_capture 或用状态/CLI/环境变量切主账本模式 | NO-GO / 已封堵暗门 | main_ledger_exit_mode_guard=LOCKED_TO_CONFIG，effective_paper_exit_mode 恒为 config 值，状态 override 负控实测无效 |
| 647–649 改 4x 杠杆或按 26 笔改 direct_threshold、按 23空3多 降 LONG 门槛 | NO-GO / 未做 | leverage 与 direct_threshold / side offset 配置未改 |
| 650 按 ENA/VVV 建永久黑名单 | NO-GO / 未做 | H7 状态 UNDERPOWERED（2 次换池 <3、6 簇 <15）；posthoc_blacklist_prohibited=true |
| 651 因 VVV 双止损收紧冷却 | NO-GO / 未做 | H8 收紧候选净效应为负且劣于随机时间戳安慰剂；线上冷却 config 0 改动 |
| 652 因 1x 成本/R 高关闭 1x 通道 | NO-GO / 未做 | H6 只做机制验证，1x 通道保留 |
| 653 修改 fee/slippage 常数让策略通过 | NO-GO / 未做 | cost_caliber_hash 与阶段0完全相同（db59af82…），5+5bps 常数未改 |
| 654 假设 funding 为零 | NO-GO / 未做 | measured funding 保留 UNKNOWN（原因码 FUNDING_FIELD_NOT_RECORDED_IN_LEDGER）并按 3bps/8h 压力上界并列检验 |
| 655–656 假设 maker 100% 成交 / 市价无冲击 | NO-GO / 未做 | maker/taker 标 UNKNOWN_constant_assumption、impact 标 MODELLED_NOT_OBSERVED，未假设 maker 必成交 |
| 657–660 删 STALE/GAP 样本、用未闭合 bar、未来行情/事后池标签、把 MFE 当胜率 | NO-GO / 未做 | PIT 包装过滤未闭合 1h bar，STALE/GAP 负控保留分母，主终点用已实现/行政 MTM 净额，MFE 只作诊断 |
| 661–662 LLM 直接出交易标签/退出信号，移植 A 股涨跌停/T+1/整手规则 | NO-GO / 未做 | 决策链代码未引入 LLM 信号或 A 股制度参数 |
| 663–665 负控长期绿就当判据可靠、弱化保护测试凑 CI 绿、把工程 DONE 写成策略 PASS | NO-GO / 已分离 | 恒 PASS/恒 REJECT 哑门机制在位；全量 pytest 1434 passed 且 0 skip/xfail；strategy_verdict=NO_GO、live_permission=false |

> 数据来源：scg.tracked_configs_unchanged + cost_caliber_hash 对比 + 各 stage 结果 + receipt_20261226.json  
> 计算/生成时间：2026-12-26T07:44:23Z  
> 判定规则版本 / UNKNOWN 原因码说明：判定规则版本：taskbook-section12-prohibitions-v1（全部 NO-GO 事项维持禁止）。

### 10.6 剩余阻塞清单与回滚摘要（完整回滚触发条件见回执 rollback_plan）

- RB-01 VPS 部署与受控重启未执行：需主理人显式批准（item 571），本轮未连接 VPS、未重启进程（vps_restarted=false）。
- RB-02 VPS 实时状态只读核查缺失（无 SSH 通道）：ab_state_readback_status=UNKNOWN（原因 VPS_STATE_NOT_MOUNTED_LOCALLY_AND_NO_SSH_CHANNEL_IN_ENV），vps_dirty_tree_status=UNKNOWN（原因 VPS_WORKING_TREE_NOT_INSPECTED_NO_SSH_CHANNEL），VPS 实际 systemd/cron 命令行参数 UNKNOWN（原因 UNKNOWN_NOT_INSPECTED_ON_VPS_NO_SSH）；已在交付末尾给出只读核查命令。
- RB-03 策略经济资格未通过（非工程 bug）：W_full 净 -92.8033 USDT、mean=-3.5694、CI95 [-6.6697,-0.6591] 全负，v2 判据 NEGATIVE_EXPECTANCY（signed_headroom=-2.0463 < 1）；strategy_verdict=NO_GO，live_permission=false。
- RB-04 funding 实测未落账（measured_path funding_status=UNKNOWN，原因 FUNDING_FIELD_NOT_RECORDED_IN_LEDGER），3bps/8h 保守压力路径亦未通过（STRESS_BOUND_FAILED）；funding 绝不按 0 处理，成本/funding 准入未达标。
- RB-05 R-19 行情硬门影子周未完成：线上影子样本=0（VPS 未重启），按 item 563/723 硬门保持关闭（工程验收合规，硬门开启保持 PARTIAL 待办）。
- RB-06 QNT 池外持仓在生产账本尚未追平：离线影子已完成（qnt_catchup_status=SHADOW_DONE），生产账本未写（非 APPROVED）；需 VPS 重启后由在线 update_position_only 从真实 VPS 快照推进，并审计过渡 equity（LIFECYCLE_CATCHUP_TRANSITION 非 alpha）。
- RB-07 v2 确认性 OOS 尚未开始积累样本：H1/H4/H5 确认性结论均为 NOT_ESTABLISHED（n=0），必须等待重启后满 14 天积累期 + 48h 宽限一次性读数，禁止用 S1/S2/S3 或历史影子结果提前宣告通过。
- RB-08 负控业务断言真红率非 100%：53 条旧负控中 5 条为字面量比较桩，业务断言红 48/53（90.57%），正控 20/20；长期未红判据不得直接视为验证通过。

回滚核心命令（仅在触发回滚条件且主理人批准后执行，绝不删改状态文件或历史账本）：
- 代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。
- 部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。
- 数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。

**产物索引**：`receipt_20261226.json`（其 SHA256 见 `receipt_20261226.sha256`）、`final_independent_readback.json`、`manifest.json`、`task_closure_evidence.md`（57a7bd13f21b75e53bae0513118c711c66ea3a81ebd9598cfe9237daea165757）、`prereg_v2_metric_definitions_lock.json`、VPS 命令清单 `vps_pull_and_restart_commands.md`。
