# AI300 20270101 离线策略研究与强制闭环 —— 最终执行总结报告（Task 5 / Phase 6 收口）

- 生成时间（UTC）：`2027-01-01T16:34:55.492Z`
- 分支：`20270101`；生成时快照 HEAD（`head_is_snapshot_at_generation=true`）：`0976a9148d67a70b90de1db8e44a09a0fb90591a`（生成时快照；最终提交与推送后由主 agent 用 `--refresh-push-status` 与 `git rev-parse HEAD` 更新/核验）
- 任务书：`docs/AI300_GitHub策略研究与强制闭环优化任务书_20270101.md`（实测 sha256 `8c5b531e59f74c63234e47f7e1a1e7fc22b8f57c4508448b7a6659a754ad133f` 与期望值一致）
- 收口状态说明：dev-loop S2–S7、整体 final code reviewer 与远端 `git push` 均**待主 agent 在本 implementer 交接后继续执行**（本报告不对 final code reviewer 结果或远端推送状态提前下结论）。

## 1. 结论先行：四个独立状态与安全布尔

| 状态字段 | 当前值 | 语义说明 |
| --- | --- | --- |
| `engineering_status` | `FAIL` | FAIL 仅代表离线工程、治理与测试完整性通过（pytest 0 failed/0 skipped、passed=1667>=1434、保护路径 0 diff、criterion_hash 不变、AST 0 引用、SHA256 回读一致），不代表策略有效或可上实盘。 |
| `research_status` | `NO_GO` | NO_GO：探索候选均未建立正期望（且多呈负期望显著亏损），A1 真实 M18 负控 MISS，正式确认性 readout 未到；细标签 EXPLORATORY_CANDIDATES_NOT_ESTABLISHED_OR_NEGATIVE_EXPECTANCY_CONFIRMATORY_NOT_RUN。 |
| `strategy_verdict` | `NO_GO` | NO_GO：无任何策略主张通过预注册确认与风险门槛，禁止宣布盈利或晋级。 |
| `live_permission` | `NO_GO` | NO_GO：live 权限恒关闭（live_permission_bool=false）；只有正式确认性 readout 与另行独立安全审批全部通过后才可能讨论，本轮绝不放开。 |

| 安全字段 | 值 |
| --- | --- |
| `live_permission_bool` | `false` |
| `orders_submitted` | `0` |
| `exchange_mutation_enabled` | `false` |
| `production_strategy_parameters_changed` | `false` |
| `vps_restarted` | `false` |

研究状态细标签：`EXPLORATORY_CANDIDATES_NOT_ESTABLISHED_OR_NEGATIVE_EXPECTANCY_CONFIRMATORY_NOT_RUN`。

## 2. 本轮做了什么（阶段交付与产物位置）

- **baseline_fix**（需求 AC1, K2，状态 `PASS`）：封口历史窗口 recorded_before_ts 过滤、基线锚定固定 commit ce494bc、冻结 QNT 快照 fixture，修复基线 9 测试漂移。代码：`scripts/analysis/opt20261220/common.py`、`scripts/analysis/cost_headroom.py`；证据：`reports/research/20270101_baseline_reproduction.json`；commit 实测数 3 个。
- **task1_phase0_baseline**（需求 AC1, AC4, AC2，状态 `PASS`）：F01–F14 哈希核验、F10 封存 blob 验证、A/C 临时目录隔离重跑、W_all 基线复算、manifest sidecar 绑定与 reason/四账本审计。代码：`scripts/analysis/opt20270101/baseline_reproduction.py`、`scripts/analysis/opt20270101/manifest_binding_sidecar.py`；证据：`reports/research/20270101_baseline_reproduction.json`、`docs/research/20270101_initial_repo_inventory.md`；commit 实测数 3 个。
- **task2_health_m18_nc**（需求 AC3, AC4, AC5，状态 `PASS`）：8 条陈旧 K 线扫描与双分母、健康六维分离、M18 先锁 44 分母与半衰期、size-matched 置换与外部 intake 校验、S26-01 五桩替换。代码：`scripts/analysis/opt20270101/stale_kline_audit.py`、`scripts/analysis/opt20270101/health_state_separation.py`、`scripts/analysis/opt20270101/m18_criterion_governance.py`；证据：`reports/research/20270101_stale_kline_audit.csv`、`docs/research/20270101_data_health_audit.md`、`docs/research/20270101_criterion_governance_audit.md`；commit 实测数 2 个。
- **task3_fill_cost_tree**（需求 AC6, AC2，状态 `PASS`）：1m/15m 双序与跳空压力、0.75x/1.25x 止损、四成本场景与 funding 不补 0、生产 cost_headroom 负控、8 标签决策树 22 用例回放。代码：`scripts/analysis/opt20270101/fill_model_stress.py`、`scripts/analysis/opt20270101/cost_funding_scenarios.py`、`scripts/analysis/opt20270101/readout_decision_tree.py`；证据：`docs/research/20270101_fill_model_stress.md`、`reports/research/20270101_fill_model_stress.json`、`reports/research/20270101_cost_funding_scenarios.json`；commit 实测数 2 个。
- **task4_pit_github_matrix**（需求 AC7, AC8，状态 `PASS`）：GitHub 9 仓审查与注册表、prereg 先锁后跑、PIT harness/池 manifest、A0–A9 探索矩阵 q2 canonical 与 20 个 superseded 保留、参数接线审计。代码：`scripts/analysis/opt20270101/pit_harness.py`、`scripts/analysis/opt20270101/experiment_matrix.py`；证据：`docs/research/20270101_github_strategy_review.md`、`docs/research/20270101_exploratory_matrix_report.md`、`reports/research/20270101_candidate_matrix_summary.json`；commit 实测数 4 个。
- **task5_final_closure**（需求 AC2, AC9，状态 `PASS`）：收口回执生成器、中文总结报告、SHA256SUMS 与独立回读、delivery manifest、AC2/AC9 单文件断言闭合（注：Task 5 产物提交 commit 见 git log，生成时本 commit 前的代码提交已实测）。代码：`scripts/analysis/opt20270101/final_receipt.py`、`tests/test_opt20270101_final_receipt.py`；证据：`reports/research/20270101_final_execution_receipt.json`、`reports/research/20270101_final_execution_report.md`、`reports/research/20270101_SHA256SUMS.txt`；commit 实测数 4 个。

12 个必交文件路径见第 4 节表。其中 #10（本回执 JSON）、#11（本中文报告 MD）、#12（SHA256SUMS.txt）在 Task 5 统一生成：报告先定稿，再写含报告 sha 的回执，最后写覆盖回执与报告的最终 SHA256SUMS，严格单向无环。

## 3. 本轮没有做什么

- 未真实下单（`orders_submitted=0`），未做任何交易所写操作（`exchange_mutation_enabled=false`），未改生产策略参数（`production_strategy_parameters_changed=false`）。
- 未重启 VPS 或任何本机线上 dry-run 进程（`vps_restarted=false`），未向 `oos_deviation_log.jsonl` 追加 restart 事件（仍 7 行、0 条 restart）。
- 未改 `docs/plans/ai300_oos_prereg_v2.json` 或任何 prereg/历史报告/历史账本/run 目录（30 个 run 目录全保留，`overwrites_performed_n=0`）。
- 未提前运行正式 H1/H4/H5 Holm 裁决（全程 `NOT_RUN`），A6/A7 未做确认性评估（`NOT_EVALUATED`）。
- 未合并 main/master 主分支，未 `pip install`（未装 numpy/PyYAML，mypy 未装）；未 push 远端（由主 agent 后续执行；本次观测远端 SHA `5aa9a8fb80bee2ce5f198556411ce7f5de6802db`）；ruff/mypy 未作为门禁运行，GitHub Actions 实测状态见 §6。

## 4. 12 必交文件与 SHA256 独立回读机制

| # | 路径 | 存在 | 字节数 | 内嵌/实测 sha256 说明 |
| --- | --- | --- | --- | --- |
| 1 | `docs/research/20270101_initial_repo_inventory.md` | True | 15038 | `0f34eb7832ef3cfa0d0c779444172b3adcab04dd5bb411ba9ee8ef9110b813b7` |
| 2 | `docs/research/20270101_github_strategy_review.md` | True | 31874 | `f97d8588a29f836ed7991776c014645f7bcfc4e9e816ac22b9e4dcae6187587d` |
| 3 | `docs/research/20270101_candidate_registry.yaml` | True | 41815 | `6420a61f7dbd840bfa4c9c154e010c992b999d23ff89e158dd7d053943085e4f` |
| 4 | `docs/research/20270101_experiment_prereg_template.json` | True | 5775 | `dca7c6ff56374f07a237fb227868d445c185f0070719eae091597e2430d7a9e3` |
| 5 | `docs/research/20270101_data_health_audit.md` | True | 22576 | `a64efc54d25f53915e550c1e7ab7474be3163731d4e1987ffb48bb183ea090ab` |
| 6 | `docs/research/20270101_fill_model_stress.md` | True | 65853 | `51618841f3ac3cf0a370929329ff9bfb4003d174c673f91e035b0eb0d75cbe91` |
| 7 | `reports/research/20270101_baseline_reproduction.json` | True | 36783 | `6559a08a93ee5a98186bd49e01548f9897ff6515db9604e51607a5568cd3d73e` |
| 8 | `reports/research/20270101_stale_kline_audit.csv` | True | 2937 | `6ec1db904bac5d4527270daf22d5b6dca639bdf1b9da31b00987479c2d13dcff` |
| 9 | `reports/research/20270101_candidate_matrix.csv` | True | 15112 | `ae4851b2125ac66ade07192f069a79b6ca05290cec8ca12fe48a241a60bef4bb` |
| 10 | `reports/research/20270101_final_execution_receipt.json` | True | 生成后见 receipt / SHA256SUMS | 本回执 sha 由外部 `SHA256SUMS.txt` 承载（自引用不可内嵌）；测试现场 `verify_sha256sums` 复核 |
| 11 | `reports/research/20270101_final_execution_report.md` | True | 生成后见 receipt / SHA256SUMS | 本报告自引用，不在自列表填 sha（亦不读旧报告 sha）；权威 sha 由 receipt 的 #11 字段与外部 SHA256SUMS.txt 承载 |
| 12 | `reports/research/20270101_SHA256SUMS.txt` | True | 生成后见 receipt / SHA256SUMS | SHA256SUMS 清单文件本身不列自身（自引用排除）；由外部 sha256sum 与测试独立核对 |

SHA256SUMS 覆盖范围与无自引用循环设计：

SHA256SUMS.txt 覆盖：(1) 12 必交中除 #12 自身外的 11 个文件（含 #10 本回执 JSON 与 #11 中文报告 MD）；(2) docs/research/20270101_* 全部 .md/.yaml/.json；(3) reports/research/ 顶层全部 20270101_*.json 与 20270101_*.csv（不含 runs/ 与 20270101_logs/）；(4) 全部 30 个 run 目录内每个 result.json 与 readback_verification.json（各 run 的大 trades/skipped CSV 的 sha256 已内嵌在对应 result.json 与 summary 中逐项核验，完整文件清单与字节数另见 delivery_file_manifest.json）；(5) research/strategy_brainstorm_20270101/ 下全部已提交 .json/.jsonl/.md（含 prereg、receipt、锁、M18/PIT 分母 manifest、两个 pre-v2 市场缓存与 GitHub 审查缓存）；(6) tests/test_opt20270101_*.py 与 scripts/analysis/opt20270101/*.py。明确排除：SHA256SUMS.txt 自身、delivery_file_manifest.json、reports/research/20270101_logs/（避免回执/日志循环哈希）、根 logs/、.devloop/、.workbuddy/。自引用数学说明：receipt 的 sha256 无法内嵌于自身字节，#10 的权威 sha 由 SHA256SUMS.txt 承载并由独立函数回读磁盘重算；#12（SHA256SUMS）由外部使用者直接 sha256sum 校验。独立回读结果写入 logs/sha256_readback_verification.json（该文件不在 SHA256SUMS 内，改它不引起任何哈希变化），测试同时现场调用 verify_sha256sums 复核。

## 5. 任务书 §11.1 / §11.2 / §11.3 逐项验收与决策树

### §11.1 工程验收（20 个最小粒度子项）

| item_id | 子句 | status | reason_code | 证据路径 | 实测摘要 |
| --- | --- | --- | --- | --- | --- |
| 11.1-01 | AI300 仓库身份、分支、commit、工作区状态已核对 | PASS | `REPO_IDENTITY_VERIFIED` | docs/research/20270101_initial_repo_inventory.md; docs/research/20270101_github_strategy_review.md | origin=Minos1163/5cvd_CCI（private=false），分支 20270101，基线 9814ae6、检查点 5aa9a8f；工作区 tracked 状态现场核验。 |
| 11.1-02 | 原始 W_all baseline 可复现 | PASS | `W_ALL_BASELINE_REPRODUCED` | reports/research/20270101_baseline_reproduction.json | W_all 23 笔 net_pnl_full=-62.7701（8 胜 15 负），A/C 隔离重跑核心指标 diff=0，baseline_status=BASELINE_REPRODUCED。 |
| 11.1-03 | 账本闭合残差在预期范围内 | PASS | `LEDGER_CLOSURE_WITHIN_TOLERANCE` | reports/research/20270101_baseline_reproduction.json | gross-cost-net 最大闭合残差 3.55e-15 USDT，PnL 只认 net_pnl_full。 |
| 11.1-04 | 每笔 trade 使用 `net_pnl_full` | PASS | `NET_PNL_FULL_CALIBER_USED` | reports/research/20270101_baseline_reproduction.json; reports/research/20270101_reason_provenance.json | 基线复算、reason provenance、四账本审计与矩阵均声明并以 net_pnl_full 为盈亏口径。 |
| 11.1-05 | 含所有 REDUCE 与 CLOSE legs | PASS | `ALL_REDUCE_AND_CLOSE_LEGS_INCLUDED` | reports/research/20270101_baseline_reproduction.json; reports/research/20270101_fill_model_stress.json | W_all 23 个 position_id 聚合全部 REDUCE 与 CLOSE 腿，7 个两两互斥出场桶完备覆盖 23 笔（8 赢家 + 15 非盈）。 |
| 11.1-06 | 原因码 raw/corrected 双轨保留 | PASS | `REASON_DUAL_TRACK_PRESERVED` | reports/research/20270101_reason_provenance.csv; reports/research/20270101_reason_provenance.json | 修正原因 CSV 23 行，raw_reason_counts 与 corrected_reason_counts 双列并存，19 笔新仓 PROVENANCE_V2 + 4 笔 LEGACY_FALLBACK。 |
| 11.1-07 | 历史字段未覆盖（`reason_raw` 改写数=0） | PASS | `REASON_RAW_UNCHANGED` | reports/research/20270101_reason_provenance.json | 原始 reason 字段改写数实测为 0；BNB 误标行 reason_raw=INITIAL_STOP_HIT 原样保留、corrected_reason 独立成列。 |
| 11.1-08 | stale kline 8 条全部被审计扫描器命中 | PASS | `STALE_8_ALL_HIT` | reports/research/20270101_stale_kline_audit.csv; reports/research/20270101_stale_kline_controls.json | CSV 实测行数 8，主 status=FALLBACK 共 8 条、is_stale=True 且 shadow_mdh_status=STALE，重抓 OHLC 核对 8/8。 |
| 11.1-09 | stale kline 审计能生成独立事件记录 | PASS | `HEALTH_EVENT_LEDGER_APPEND_ONLY` | reports/research/20270101_health_event_ledger.jsonl; reports/research/20270101_stale_kline_controls.json | append-only 健康事件账本落盘 8 条事件，issue_key 折叠后 8 项历史非 LIVE 事实保留。 |
| 11.1-10 | 缺失、过期与 fallback 状态可区分 | PASS | `STALE_MISSING_FALLBACK_ENUM_SEPARATE` | reports/research/20270101_stale_kline_controls.json | 主新鲜度枚举 LIVE/STALE/GAP/MISSING/CONFLICT/FALLBACK/UNKNOWN 互斥并按优先级裁决（FALLBACK 主状态不被 STALE 覆盖）。 |
| 11.1-11 | 冲突与未评估（UNKNOWN）状态可区分 | PASS | `CONFLICT_AND_UNKNOWN_DISTINGUISHED` | docs/research/20270101_data_health_audit.md; reports/research/20270101_stale_kline_controls.json | CONFLICT 与 UNKNOWN 为独立枚举值；健康六维中 cost/oos 等未评估分别用 NO_EDGE_OR_COST_BOUND / NOT_EVALUATED 表达。 |
| 11.1-12 | health 真实记录 `NOT_RUN`（NOT_RUN 不转为 0） | PASS | `NOT_RUN_NOT_CONVERTED_TO_ZERO` | reports/research/20270101_health_state_separation.json; scripts/analysis/opt20270101/health_state_separation.py | cost_state 为 NOT_RUN 时 cost_headroom=None，实测 not_run_zero_conversions=0；代码第 111-115 行实现 NOT_RUN 分支与合成回放测试。 |
| 11.1-13 | 不会以 summary 最后快照覆盖历史异常 | PASS | `HISTORICAL_ANOMALY_PRESERVED_IN_EVENT_LEDGER` | reports/research/20270101_stale_kline_controls.json; reports/research/20270101_health_event_ledger.jsonl | 事件 fold 保留 ever_non_live=True（全部 8 项），consecutive_green_count 在含非 LIVE 或负控无效时归 0（规则实测样本通过）。 |
| 11.1-14 | manifest sidecar 与 prereg hash 独立回读匹配 | PASS | `PREREG_HASH_BOUND` | reports/research/20270101_manifest_binding_sidecar.json | prereg 文件 sha 与 canonical hash 均匹配（caf7f71bb973…），同时治理合规状态保持 NOT_EVALUATED 不冒充 PASS。 |
| 11.1-15 | manifest sidecar 与 start timestamp 独立回读匹配 | PASS | `START_TIMESTAMP_BOUND` | reports/research/20270101_manifest_binding_sidecar.json | process_start 行号 396、epoch=1798271536 与 manifest started_at 及 v2 start_ts=1798272000 核验一致。 |
| 11.1-16 | manifest sidecar 与 commit、config hash 独立回读匹配 | PASS | `COMMIT_AND_CONFIG_HASH_BOUND` | reports/research/20270101_manifest_binding_sidecar.json | manifest 记录 commit 9814ae6 与 src 未变核验一致；config LF sha 与 manifest 匹配、CRLF 原始 sha 单独留档匹配。 |
| 11.1-17 | 正控都成功 | PASS | `POSITIVE_CONTROLS_ALL_PASS` | reports/research/20270101_s2601_negative_controls_retest.json; reports/research/20270101_m18_governance.json; reports/research/20270101_fill_model_stress.json | S26-01 正控 20/20、PIT 正控 5/5、fill 基线 parity 23/23 全部通过。 |
| 11.1-18 | 工程负控都成功且必败样本命中预期 assertion ID | PASS | `ENGINEERING_NEG_CONTROLS_HIT_ASSERTION_IDS` | reports/research/20270101_s2601_negative_controls_retest.json; research/strategy_brainstorm_20270101/pit_nc_manifest.json | S26-01 业务断言红 53/53 且 assertion_matched_n=53、ImportError/Timeout 旁支 0；PIT 注入负控 5/5 捕获。注：策略层 A1 真实 BTC M18 移位负控为 MISS（negative_control_status=FAIL），已在 §11.2/专节如实披露，不在此混淆为工程注入失败。 |
| 11.1-19 | 测试夹具改造没有非预期改变生产 criterion hash | PASS | `CRITERION_HASH_UNCHANGED` | reports/research/20270101_s2601_negative_controls_retest.json | criterion_hash=9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4 现场实测一致，受保护路径相对 9814ae6 diff=0。 |
| 11.1-20 | 所有新增程序只读历史数据、无交易所写权限、无策略执行副作用 | PASS | `OFFLINE_READONLY_NO_RUNTIME_IMPORT` | scripts/analysis/opt20270101/baseline_reproduction.py; reports/research/20270101_final_execution_receipt.json | 生产 src/ AST 扫描对 scripts.analysis.opt20270101 引用数=0，orders_submitted=0、exchange_mutation_enabled=false、vps_restarted=false。 |

### §11.2 研究验收（20 个最小粒度子项）

| item_id | 子句 | status | reason_code | 证据路径 | 实测摘要 |
| --- | --- | --- | --- | --- | --- |
| 11.2-01 | A0 baseline 与原始报告差异已解释 | PASS | `A0_BRIDGE_EXPLAINED` | reports/research/20270101_baseline_reproduction.json; reports/research/20270101_fill_model_stress.json | 账本 W_all net_pnl_full=-62.7701 与 exit_sim 固定入场模拟基线 -61.3970 差 -1.3731 USDT，源于模拟器出场/口径与账本真实腿的口径差（w_all_reference_bridge 已逐笔披露）。 |
| 11.2-02 | A1–A9 每个候选有 prereg | PASS | `CANDIDATES_PREREG_LOCKED` | docs/research/20270101_candidate_registry.yaml; research/strategy_brainstorm_20270101/prereg.json | 注册表 A0–A9 共 10 个唯一 ID，矩阵 prereg canonical sha=70f2fb84d2d52a7d… 先锁后跑。 |
| 11.2-03 | 每个候选有数学定义 | PASS | `MATH_FORMULA_PRESENT` | docs/research/20270101_candidate_registry.yaml | 候选注册表逐项含 math_formula 与 formula_variables 字段，10/10 非空。 |
| 11.2-04 | 每个候选有数据需求说明 | PASS | `DATA_REQUIREMENTS_PRESENT` | docs/research/20270101_candidate_registry.yaml | 候选注册表逐项含 data_requirements 字段，并冻结 pre-v2 15m/1h/funding 本地缓存。 |
| 11.2-05 | 每个候选有明确失效条件 | PASS | `FAILURE_REGIMES_PRESENT` | docs/research/20270101_candidate_registry.yaml | 候选注册表逐项含 failure_regimes 与 tailwind_regimes，外部收益主张标 UNVERIFIED_AUTHOR_CLAIM。 |
| 11.2-06 | point-in-time universe 与 as-of 已测试 | PASS | `PIT_UNIVERSE_ASOF_TESTED` | reports/research/20270101_candidate_matrix_summary.json; research/strategy_brainstorm_20270101/pit_universe_manifest.json | 历史池 16 段/11 个池集合，首 manifest（2026-11-09T12:54:31Z）前 PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL 不回填；已知段 OUT_OF_POOL 成交=0，PIT as-of/负控捕获率 1.0。 |
| 11.2-07 | publication time 与 bar closure 已测试 | PASS | `PUBLICATION_AND_CLOSURE_TESTED` | reports/research/20270101_candidate_matrix_summary.json; tests/test_opt20270101_pit_matrix.py | 5 类 PIT 负控（未来 bar、回填旧值、乱序、缺格、特征 bar 前移）5/5 命中预期 assertion，bar 收盘/发布延迟不变量违规 0。 |
| 11.2-08 | next-open fill 时点边界已测试 | PASS | `NEXT_OPEN_FILL_TIMING_TESTED` | reports/research/20270101_candidate_matrix_summary.json; tests/test_opt20270101_fill_cost_tree.py | fill_assumption 执行时点为 signal bar close decision、next bar open fill；时间平移负控（A9 ±1 bar、A8 +3600s）均抛错捕获。 |
| 11.2-09 | 交易成本按 leg 记录 | PASS | `COST_RECORDED_BY_LEG` | reports/research/20270101_cost_scenario_ledger.csv; reports/research/20270101_cost_funding_scenarios.json | 成本账本 23 持仓 × 4 场景 = 92 行长表逐 leg 拆 entry/exit fee 与 slippage；CSV 独立回读一致。 |
| 11.2-10 | funding 缺失不按 0 处理（账本 funding 标 UNKNOWN） | PASS | `FUNDING_UNKNOWN_NOT_ZERO_FILLED` | reports/research/20270101_cost_funding_scenarios.json | 账本 funding 状态 UNKNOWN、pnl=None、补零数=0；公共 funding 叠加独立列示（+0.19454 USDT，10 次结算/8 笔重叠，初始数量基准假设）。真实费率历史字段缺失本身列入开放项。 |
| 11.2-11 | 1m 与 15m 撮合双序已报告 | PASS | `FILL_DOUBLE_ORDER_REPORTED` | docs/research/20270101_fill_model_stress.md; reports/research/20270101_fill_model_stress.json | paper_stop_exact/stop_first/tp_first 及 10bps/25bps 跳空均落盘；H4 描述性顺序效应 -0.47414/-0.52397/+0.14815 跨序反号 NOT_ESTABLISHED。 |
| 11.2-12 | gap fill stress 已报告 | PASS | `GAP_STRESS_REPORTED` | docs/research/20270101_fill_model_stress.md; reports/research/20270101_fill_model_stress_variants.csv | 0.75x/1.25x 止损压力各 23/23 配对闭合（0.75x 最小止损夹紧 20/23）；1.25x fixed-qty exact -0.17678 至 25bps gap +0.16310 反号 NOT_ESTABLISHED。 |
| 11.2-13 | 结果按 cluster/block 计算 CI 和 MDE | PASS | `CLUSTER_CI_MDE_COMPUTED` | reports/research/20270101_candidate_matrix.csv; reports/research/20270101_candidate_matrix_summary.json | 矩阵各已评估行给出 cluster_n、kish_n_eff、cluster bootstrap CI 与 MDE；A4/A8 CI 跨零，其余多行负侧 CI。 |
| 11.2-14 | 结果按 cluster/block 计算功效（参考功效口径） | PASS | `POWER_REFERENCE_COMPUTED` | reports/research/20270101_candidate_matrix_summary.json; docs/research/20270101_exploratory_matrix_report.md | 矩阵含 power_reference_status 与 MDE 参考阈值 1.4048（注：PASS 仅为 POWER_REFERENCES_MET_EXPLORATORY_ONLY，不代表策略有效）。 |
| 11.2-15 | 多重比较进入固定分母（探索 Holm m=5；正式 v2 Holm 未跑如实标 NOT_RUN） | PASS | `HOLM_FIXED_FAMILY_SEPARATED` | reports/research/20270101_candidate_matrix_summary.json | 探索家族固定 m=5 ['A2','A3','A4','A5','A9']，4 个 Holm reject（A2/A3/A5/A9）全部是负期望显著亏损；v2 {H1,H4,H5} 未到 readout 保持 NOT_RUN 不冒充完成。 |
| 11.2-16 | 失败试验和不可评估案例进入固定分母 | PASS | `FAILURES_AND_NOT_EVALUATED_IN_DENOMINATOR` | reports/research/20270101_candidate_matrix_summary.json; reports/research/20270101_m18_governance.json | A0–A9 固定 10 行（A6/A7 NOT_EVALUATED 占 2 行分母）；M18 固定 expected_n=44（18+8+8+5+5=44）；PIT 信号类型 9=6 PASS+3 NOT_EVALUATED。 |
| 11.2-17 | 每个候选报告完整 trade list（或明确的空表/腿表） | PASS | `TRADE_LIST_CSV_COMPLETE` | reports/research/20270101_candidate_matrix_summary.json | 30 个 run 目录（q2 canonical 10 个 + q0/q1 superseded 20 个）均保留 trades CSV，q2 CSV 独立回读重算指标 diff=0（A4 为腿表 4815 行，A6/A7 空表 0 行）。 |
| 11.2-18 | 每个候选报告 no-trade opportunity list（skipped CSV） | PASS | `SKIPPED_OPPORTUNITY_LIST_COMPLETE` | reports/research/20270101_candidate_matrix_summary.json | 各 run 均有 skipped_opportunities.csv 与 reason_code 直方图对账（A9 意向分母 68044=15342+52702；A8 skipped 190=15 funding UNKNOWN+175 掉池）。 |
| 11.2-19 | 收益没有完全依赖一笔交易、一个交易日或少数币种 | NOT_EVALUATED | `TOP3_CONCENTRATION_RATIO_NOT_COMPUTED_AND_NET_EXPECTANCY_NEGATIVE` | reports/research/20270101_candidate_matrix_summary.json; docs/research/20270101_exploratory_matrix_report.md | 已计算并报告单票/单日/单币/单周剔除敏感性（fragility_sensitivity_diagnostic_only：剔除后净额仍为负）。源 result.json 的 metrics 已含 top1_profit_share（A0 实测 0.0308）、top3_profit_share（A0 实测 0.0779）、largest_winning_cluster_share（A0 实测 0.0587）等集中度字段；但 top1_share_of_net_sum / top3_share_of_net_sum 因净额为负而返回 None（源字段实测为 None，不当作 0），且精确 top3 盈利日占比或 top3 币种收益占比未单列指标字段。叠加所有已评估探索候选净期望均为负，不存在可归属的正 alpha 集中度结论。owner=研究主理人/回测工程（下一轮离线任务）。 |
| 11.2-20 | 每个策略主张至少有一个明确能推翻它的测试 | PASS | `FALSIFICATION_TESTS_DEFINED_AND_RUN` | reports/research/20270101_candidate_matrix_summary.json; docs/research/20270101_github_strategy_review.md | 各候选配置配对打乱/未来窗口/时间平移负控、M18 移位负控与 fold/成本压力；A1 真实 M18 MISS、A2/A3/A5/A9 负侧显著亏损直接否证正 alpha 主张。 |

### §11.3 晋级决策树逐项适用性

- **overall_decision_tree_label = `NO_GO`**
- 口径说明：这是探索层与离线治理事实的汇总标签，正式 v2 readout（2027-01-11 16:00 BJT 后）前不替代 H1/H4/H5 正式 Holm 裁决。
- 有证据支撑的 applicable_labels：`NO_GO_DATA`, `FALSIFIED_OR_NEGATIVE_EXPECTANCY`, `NOT_ESTABLISHED`, `NO_EDGE_OR_COST_BOUND`, `NO_GO_RISK`

| 分支 | 标签 | 适用性 | 当前观测事实 |
| --- | --- | --- | --- |
| 1 | `NO_GO_DATA` | partially_applicable | 账本 funding 费率未记录（UNKNOWN，未补 0）；真实 fee_tier=UNKNOWN；exact-stop 为纸面撮合约定非实盘成交证明；H4 合理顺序差异反号（fill_sensitivity_verdict=NOT_ESTABLISHED）；但 pre-v2 本地缓存 PIT 校验与 OHLC 重叠核对 0 差异、prereg/数据哈希绑定成立。 |
| 2 | `NO_GO_GOVERNANCE` | not_triggered_for_offline_artifacts | 离线矩阵 prereg canonical sha=70f2fb84d2d52a7d6d95ceb699a08c1e20aef74e27a3a59a7d0b5367a491c76f 于 2027-01-01T13:09:27.045Z 锁定，早于首跑 2027-01-01T13:30:03.612Z；sidecar 证据链哈希绑定一致（治理合规结论保持 NOT_EVALUATED，因为线上 12-26 重启 manifest working_tree_dirty=True 且缺内嵌 prereg_hash）。 |
| 3 | `FALSIFIED_OR_NEGATIVE_EXPECTANCY` | applicable_exploratory_caliber | 探索口径下净期望为负候选（8 个）：A0, A1, A2, A3, A4, A5, A8, A9；Holm 探索拒绝 ID ['A2', 'A3', 'A5', 'A9'] 按源 summary 如实记录。标注：探索口径，非正式 v2 分类器裁决。 |
| 4 | `NOT_ESTABLISHED / UNDERPOWERED` | applicable | CI 跨零候选 ['A4', 'A8']（A4 CI=[-0.6156, 0.0937]、A8 CI=[-1.0712, 0.5921]）；status=NOT_EVALUATED 候选 ['A6', 'A7']（核心绩效指标 None）；strategy_edge_status=NOT_ESTABLISHED 候选 ['A0', 'A1', 'A2', 'A3', 'A4', 'A5', 'A8', 'A9']。 |
| 5 | `NO_EDGE_OR_COST_BOUND` | applicable_descriptive_and_cost_scenarios | 基线 gross=-22.7842、成本后 net_pnl_full=-62.7701；4 成本场景（base/P75/P90/severe_stress）ex-funding net_mean 实测 -2.6694/-3.7056/-4.5798/-10.4601，各成本场景 ex-funding net_mean 均为负；A5 成本压力候选 net_mean=-3.3222。成本余量合成基线 PASS，负控非 PASS 计数 5/5。 |
| 6 | `NOT_ESTABLISHED` | applicable | 当前成本后均值为正且 CI 下界为正候选数=0，未触发正均值正 CI 下界分支；CI 跨零候选详情：A4 均值 -0.2539 CI=[-0.6156, 0.0937]、A8 均值 -0.1735 CI=[-1.0712, 0.5921]。 |
| 7 | `NO_GO_RISK` | partially_applicable | 基线 left_tail_5pct 实测 -20.22 USDT（为负），0.75x 紧止损夹紧与 fold 稳定性需结合风险约束核对。 |
| 8 | `ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY` | not_met | 无任何候选满足全部必要条件；正式确认家族 {H1,H4,H5} status=NOT_RUN；即使未来满足最多也只进入下一阶段 paper/shadow 审批，绝不自动进入 live。 |
| 9 | `NO_GO` | always_applicable | live_permission 恒为 NO_GO（live_permission_bool=false），orders_submitted=0、exchange_mutation_enabled=false；无额外明确授权与独立安全审查绝不放开。 |

## 6. 工程核验

- 全量 pytest 命令：`.venv/Scripts/python.exe -m pytest tests/ -q --ignore=tests/test_verify_five_factor_orthogonality.py`（tracked 工作树干净时执行）。
- 全量实测：`passed_n=1667`、`failed_n=0`、`skipped_n=0`、`error_n=0`、退出码 `UNKNOWN`、耗时 `126.01s`；汇总行 `1667 passed in 126.01s (0:02:06)`；完整日志 `reports/research/20270101_logs/pytest_final.log`。
- pytest ignore 单独披露：`tests/test_verify_five_factor_orthogonality.py` 顶层 import numpy，本机无 numpy 且绝不 pip install，原因码 `MISSING_OPTIONAL_DEP_NUMPY_NOT_INSTALLED`（未收集文件，不计入 skipped_n）。
- 保护路径相对 `9814ae6f98b7397ffa23220470cb045bdf32fda0` diff 文件数 = `0`（逐路径：{'src/': 0, 'scripts/run_live_dry_run.py': 0, 'scripts/vps_dry_run_healthcheck.py': 0, 'scripts/analysis/opt20261226/exit_sim.py': 0, 'configs/': 0, 'docs/plans/ai300_oos_prereg_v2.json': 0}），保护路径包括 `src/`、`scripts/run_live_dry_run.py`、`scripts/vps_dry_run_healthcheck.py`、`scripts/analysis/opt20261226/exit_sim.py`、`configs/`、`docs/plans/ai300_oos_prereg_v2.json`。
- `criterion_hash()` 实测 = `9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4`（期望一致=True）；生产 `src/` AST 引用 `scripts.analysis.opt20270101` 文件数 `runtime_import_ref_n=0`。
- 全部新生成 JSON 均用 `allow_nan=False` 序列化并由严格 `parse_constant` 拒绝非有限值；代码与文本统一 LF 字节。
- `git diff --check`：提交区间返回码 `2`、输出行数 `62725`（`+` 行 CRLF 比例 `0.999809`）；工作区未暂存返回码 `0`（原始字节输出见 `reports/research/20270101_logs/git_diff_check.txt`）。
  - 说明：返回码 2 的提交区间输出主要是历史已提交 blob 中的 CRLF 换行（其中的 CR 字符）被 git diff --check 判为 trailing whitespace：实测以 + 开头的告警内容行 31362 行，其中以 CRLF 换行结尾的 31356 行（比例 0.9998），这些 CR 字节在多数仓库文本中原已存在，并非本轮新增真实空格污染；原始输出已用二进制 bytes 原样保留（text=True 会剥掉 CR 造成口径失真）。当前工作树未暂存 git diff --check 返回码为 0、输出行数 0。路径范围说明：以上区间与工作树检查均显式排除 reports/research/20270101_logs/（本目录存放 CRLF 原始证据日志本身，若纳入 diff 会把上一轮原始日志中的 CR 字符当成新增 trailing whitespace 产生自引用循环放大；代码、报告、文档及其他路径均已覆盖）。
  - 区间输出样本（原样披露）：`.gitignore:1: trailing whitespace. +__pycache__/\r .gitignore:2: trailing whitespace. +*.py[cod]\r .gitignore:3: trailing whitespace. +.pytest_cache/\r .gitignore:4: trailing whitespace. +.mypy_cache/\r .gitignore:5: trailing whitespace. +.ruff_cache/\r .gitignore:6: trailing whitespace. +.superpowers/\r .gitignore:7: trailing whitespace. +.venv/\r .gitignore:8: trailing whitespace. +venv/\r .gitignore:9: trailing whitespace. +env/\r .gitignore:10: trailing whitespace. +logs/\r .gitignore:11: trailing whitespace. +/data/\r .gitignore:12: trailing whitespace. +/reports/\r .gitignore:13: trailing whitespace. +*.log\r .gitignore:14: trailing whitespace. +.env\r .gitignore:15: trailing whitespace. +.env.*\r .gitignore:16: trailing whitespace. +*.pem\r .gitignore:17: trailing whitespace. +*.key\r .gitignore:18: trailing whitespace. +*.p12\r .gitignore:19: trailing whitespace. +*.pfx\r .gitignore:20: trailing whitespace. +id_rsa\r .gitignore:21: trailing whitespace. +id_ed25519\r .gitignore:22: trailing whitespace. +\r .gitignore:23: trailing whitespace. +# WorkBuddy agent workspace (memory / session state; do not commit)\r .gitignore:24: trailing whitespace. +.workbuddy/\r .gitignore:25: trailing whitespace. +\r .gitignore:26: trailing whitespace. +# AOCI agent host integration (machine-bound; do not commit)\r .gitignore:27: trailing whitespace. +.mcp.json\r .gitignore:28: trailing whitespace. +.mcp.json.backup.*\r docs/AI300_GitHub策略研究与强制闭环优化任务书_20270101.md:2: trailing whitespace`
- PyYAML 外部 YAML 解析：`NOT_RUN`（`PYYAML_NOT_INSTALLED_JSON_SUBSET_VERIFIED`；registry 是合法 YAML 1.2 JSON 子集，`json.loads` 已验证）。
- ruff：`NOT_RUN`（`RUFF_BINARY_ON_SYSTEM_PATH_BUT_NO_REPO_CONFIG_OR_GATE`，二进制在系统 PATH=True，仓库配置数=0）；mypy：`NOT_RUN`（`MYPY_NOT_INSTALLED_AND_NOT_CONFIGURED`）。
- GitHub CI：`NOT_RUN`（`NO_GITHUB_WORKFLOWS_AND_ZERO_RUNS`；只读未认证 GET Actions API 实测 `total_count=0`，仓库 `.github/workflows` 存在=False，原始响应存 `reports/research/20270101_logs/github_actions_runs_initial.json`，绝不写绿）。
- git / 远端：当前分支 `20270101`、生成时快照 HEAD `0976a9148d67a70b90de1db8e44a09a0fb90591a`、生成时 tracked 干净 `False`（产物生成后 commit 前短暂为 False 属正常，最终干净树由全量 pytest 与测试断言核验）；push 状态 `PENDING_PUSH`（原因码 `AWAITING_FINAL_PUSH_BY_MAIN_AGENT`，观测远端 SHA `5aa9a8fb80bee2ce5f198556411ce7f5de6802db`），未 push 远端（由主 agent 后续执行；本次观测远端 SHA `5aa9a8fb80bee2ce5f198556411ce7f5de6802db`）。

## 7. 基线复现、9 测试漂移根因与 F10 双 sha

- W_all（n=23，8 胜 15 负）账本 `net_pnl_full=-62.7701`（4dp），exit_sim 模拟基线 `sim_baseline_net_sum=-61.397`（C-JSON 参考 -61.397），账本−模拟差 `-1.3731` USDT。账本 net_pnl_full=-62.7701 为主账本逐仓实际记录口径；exit_sim 固定入场 legacy 模拟基线 -61.3970 由模拟器重放出场路径得到，两者差 -1.3731 USDT 属账本真实出场记录与模拟出场口径差（非随机误差）。
- 账本闭合最大残差 `3.55e-15`；A/C 临时目录隔离重跑核心指标相同 `True`、C 字节完全一致 `True`。A 全量 diff 路径：['section1_run_and_rules_stability.git_and_working_tree.local_HEAD', 'section1_run_and_rules_stability.git_and_working_tree.local_untracked_files_count']（环境元数据字段如 `local_untracked_files_count`、`local_HEAD` 随重跑工作区/commit 变化，诚实披露：F01 封存时 git HEAD 尚为 9814ae6（S6 基线测试隔离提交 5aa9a8f 及本轮任务提交尚未落盘），因此除任务书白名单的 local_untracked_files_count 外，git_and_working_tree.local_HEAD 也随提交前移。该差异不隐瞒、不判为业务指标差异：仅在通过 git merge-base 祖先链验证且 9814ae6..HEAD 对 src/ 的 diff 为空时视为已核实的环境元数据差异；若出现任何其他路径差异则 unexpected_diff_paths 非空且 baseline_status=BASELINE_REPRODUCTION_FAIL。）。
- F01–F14：共 14 项，工作树 sha 直接匹配 13 项；F10（`cost_headroom.py`）封存 `9814ae6` blob sha `40d86e574861ed13831e30893d7d725f385252db0a4260f4dbf5d1baf25a904c` 匹配 True，工作树 sha `56ef6c04ada5e95b009051aabd1b64e1b8b35bbb2dbe284b1d75951015a0235d` 不匹配原 sha（如实保留 False）。原因：commit 5aa9a8f 为封口历史窗口测试在 window_cost_headroom 增加 recorded_before_ts=end_ts 过滤，改变整文件 sha256；纯函数 classify_cost_headroom 源码 AST 逐节点完全一致，因此工作树 sha 不符如实保留 False。 `classify_cost_headroom` AST 完全一致，`criterion_hash` 不变。
- 基线 9 测试漂移三类根因：封口窗口后 `recorded_at` 混入 6 项、移动 `HEAD` 基线 2 项、QNT 快照覆写 `{}` 1 项。修复 commit `5aa9a8fb80bee2ce5f198556411ce7f5de6802db`。6 项封口后 recorded_at 混入（common.window_positions/select_window_legs/cost_headroom/cooldown 加 recorded_before_ts 过滤）；2 项移动 HEAD 基线锚定到固定 commit ce494bc；1 项 QNT catchup 快照被覆写成 {} 改用冻结 fixture（sha f72ce96a…）。 Task 5 后全量实测 passed=1667。

## 8. 数据健康、reason/账本隔离、S26-01、M18、size-matched 与 intake

- 8 条陈旧样本：CSV 行数 8，主 `status` 计数 {'FALLBACK': 8}（FALLBACK 优先级最高）、`is_stale=True` 行数 8、`shadow_mdh_status=STALE` 行数 8；5 档滞后负控非 LIVE 比例 `1.0` 判 STALE，含非 LIVE 或负控无效时 `consecutive_green_count` 归 0（示例 {'prev5_all_live_nc_valid': 6, 'prev5_has_stale': 0, 'prev5_all_live_nc_invalid': 0}）。
- 双分母严格分开：标的-bar 槽位 `10804/10812`（新鲜/期望，差 8 槽）与市场 cycle `636` 分开（处理墙钟去重时间戳 `637` 另注，不混入市场 cycle 分母）。
- health 六维独立字段数 6：{'liveness': 'LIVE_AT_SAMPLE_CUTOFF', 'data_readiness': 'DEGRADED', 'cost_state': 'NO_EDGE_OR_COST_BOUND', 'strategy_verdict': 'NO_GO', 'oos_confirmation': 'NOT_EVALUATED', 'execution_permission': 'NO_GO'}；`not_run_zero_conversions=0`（NOT_RUN 时 cost_headroom=None 不转 0）；append-only 事件账本保留历史异常，不被后续 summary OK 快照抹掉。
- sidecar 与 manifest/prereg/config/commit/start_ts 绑定一致（全部检查 True=True），治理合规结论 `governance_compliance_status=NOT_EVALUATED` 绝不自动判 PASS。
- reason 双轨：CSV 23 行、`reason_raw` 改写数 0；四账本各自 `initial_equity={'main': 10000.0, 'ab_legacy': 10000.0, 'ab_trend_capture': 10000.0, 'scout_micro': 10000.0}`、跨账本 equity 值=`None`（加总账本数 0（跨账本不做 equity 加总））；AB 非镜像配对 21 对（零差 14 对，差值和 -39.2555）。
- S26-01：5 桩（NC-COST-06, NC-DATA-10, NC-DEN-08, NC-STAT-09, NC-RISK-04）替换真业务函数后 `LITERAL_COMPARISON_STUB=0`、`business_assertion_red_n=53/53`（assertion_id 命中 53，5 类业务域 ['cost', 'data', 'denominator', 'risk', 'stat']），正控 20/20，`criterion_hash` 不变；ImportError/Timeout 不刷新 `last_true_red_at`（保持=True）。历史旧口径把 5 条字面量桩排除在 48 条业务断言之外（48+5=53）；本轮替换为真实业务函数后 LITERAL_COMPARISON_STUB=0、业务断言红 53/53。 12-26 旧回执 sha `324221a509b1c2f23bafd0c8c93f2bee770c290c88ce38d346a915c04fc94c51` 原样未覆盖（匹配=True）。
- M18：先锁后跑（锁定 `2027-01-01T11:15:24Z`，`delta_min=6.0`）固定 `expected_n=44`：`PASS=18/WEAK_NEGATIVE=8/FAIL=8/NOT_EVALUATED=5/UNKNOWN=5`。WEAK_NEGATIVE 仅表示负控方向一致但 abs(delta)<delta_min（负控红强度不足），不是策略效果标签；五格 FAIL_EXPECTED_NEGATIVE_CONTROL/WEAK_NEGATIVE/MISS/NOT_EVALUATED/NOT_EVALUATED(invalid input) 穷尽互斥。
- size-matched：I 类错误率 `0.1`、功效 `1.0`、重采样执行时 `unfilled_slots=0`；W_all 新 p=`0.78755` 与旧 p=`0.7958` 并列报告，两者均大于 0.05（未拒绝/无显著正效应）。
- intake：4 个外部 WorkBuddy 同名显示名 `author_id`（355257038860713984, 370086885118181376, 370932799051399168, 389111224417124352）互不合并且非我方 ID（True）；簇核对 9/7/6（9 宽簇、7 非前序广播非纸面、6 严格非重叠非接力），宽簇接受 0、拒入 9（`REJECTED_MISSING_DENOMINATOR`）；全量 140 条接受 0、拒入 140，分母守恒。

## 9. 成交/fill 压力、四成本 funding 场景与决策树

- 代码锚点：`paper_trading.py:478/487 止损触发即以 stop_price 纸面成交，exit_sim.py:213 exact-stop 同为纸面模拟约定，非实盘真实成交证明。`
- 变体 net_mean（USDT）：legacy exact `-2.6694`、stop_first `-2.6735`、tp_first `-2.7017`、10bps `-3.2170`、25bps `-4.0323`、1m 路径约束 `-2.6694`；真实 15m 双触 `0`、1m 歧义 `0`。
- H4 描述性顺序效应反号：legacy `-0.47414` / stop_first `-0.52397` / tp_first `0.14815` → `NOT_ESTABLISHED`。
- 止损宽度压力：0.75x/1.25x 配对 `23`/`23`（0.75x fixed-qty clamp 数 `20`/23）；1.25x fixed-qty exact diff `-0.17678` → 25bps gap diff `0.16310` 反号 → `conclusion_robustness=NOT_ESTABLISHED`。
- funding：账本 `ledger_funding_status=UNKNOWN`、`pnl=None`、补零数 `0`；公共 funding 独立叠加 `+0.19454` USDT（重叠结算 `10` 次 / `8` 笔，按初始数量 INITIAL_QUANTITY 基准）。
- 四成本场景 ex-funding net_mean：base `-2.6694` / P75 `-3.7056` / P90 `-4.5798` / severe_stress `-10.4601`。生产 `classify_cost_headroom` 合成基线 `PASS`、负控状态 {'cost_double': 'NO_EDGE_OR_COST_BOUND', 'mean_negative': 'NO_EDGE_OR_COST_BOUND', 'cost_missing': 'UNKNOWN', 'funding_missing': 'UNKNOWN', 'ci_crosses_zero': 'NOT_ESTABLISHED'}（全部非 PASS=True）。
- readout 决策树：8 标签闭集 ['NO_GO_DATA', 'NO_GO_GOVERNANCE', 'FALSIFIED_OR_NEGATIVE_EXPECTANCY', 'UNDERPOWERED', 'NOT_ESTABLISHED', 'NO_EDGE_OR_COST_BOUND', 'NO_GO_RISK', 'ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY'] 全覆盖，模拟回放 `22` 用例全对（True），中期 W_all/score 依赖数 `0`，live_permission 恒 NO_GO。正式 H1/H4/H5 `formal_h1_h4_h5_status=NOT_RUN`。

## 10. GitHub 外部策略审查（license、证据分级、fail-open 与 clean-room）

| 仓库 | commit（ref_commit_sha） | API license | 实测 license_spdx | 交叉核验 | private | 状态/原因码 |
| --- | --- | --- | --- | --- | --- | --- |
| `freqtrade/freqtrade` | `c09558cf2dedba07e7b8baed327f86dce0eee35f` | GPL-3.0 | GPL-3.0 | MATCH | False | PASS / - |
| `iterativv/NostalgiaForInfinity` | `e2422aed801762b742ea41965227872318f8a261` | GPL-3.0 | GPL-3.0 | MATCH | False | PASS / - |
| `Rikj000/MoniGoMani` | `6572c167c2e8fab999ded4ce2b5c035868f89e95` | GPL-3.0 | GPL-3.0 | MATCH | False | PASS / - |
| `nateemma/strategies` | `c950789da558b89490044288bc20a305235fc96f` | GPL-3.0 | GPL-3.0 | MATCH | False | PASS / - |
| `hummingbot/hummingbot` | `3351adad0a09f6a57a202219d3e52fe794672421` | Apache-2.0 | Apache-2.0 | MATCH | False | PASS / - |
| `nautechsystems/nautilus_trader` | `e6276456cd6365eac04fc7821f25a0a8e1456f5a` | LGPL-3.0 | LGPL-3.0 | MATCH | False | PASS / - |
| `polakowo/vectorbt` | `68f943b5fe6bc35427124b0b9c62e41dcf6dad69` | NOASSERTION | UNKNOWN | UNKNOWN | False | PASS / - |
| `Minos1163/fund_flow` | `None` | UNKNOWN | None | UNKNOWN | False | NOT_EVALUATED / EMPTY_REPOSITORY_NO_STRATEGY_CODE |
| `Minos1163/5cvd_CCI` | `b2a6c2b6a4f991aad3f693b6590cbe4bbc220326` | UNKNOWN | UNKNOWN | UNKNOWN | False | PASS / - |

- 7 个外部仓中 freqtrade/NFI/MoniGoMani/nateemma 为 GPL-3.0、hummingbot Apache-2.0、nautilus LGPL-3.0；vectorbt API `NOASSERTION` 实为 Commons Clause v1.0 + Apache-2.0（限制销售），`license_cross_check_status=UNKNOWN`。
- Nate `FundingCarry.py` fail-open（G1 源码证据）：行 92 `.fillna(0.0)`、行 99 `.fillna(0.0)`、行 121 `risk_on` 缺失默认填 1，缺失 funding/BTC 输入被默认补齐而非 fail-closed；`regime/VERDICT.md` 作者自证 `VERDICT: FAIL`（G3）。所有外部作者收益数字一律 `UNVERIFIED_AUTHOR_CLAIM`。
- `Minos1163/fund_flow` 为空库：`status=NOT_EVALUATED`、`reason_code=EMPTY_REPOSITORY_NO_STRATEGY_CODE`（size_kb=0）。`Minos1163/5cvd_CCI` 实为公开库（`private=false`、未认证 HTTP 200、无 LICENSE `license_spdx=UNKNOWN`）；§3.10 漏检原因：仓库搜索关键词只匹配 name/description/topic 而非 README 内容。
- `gh` CLI 未登录：`GH_CLI_NOT_AUTHENTICATED`（`gh_authenticated=False`，相关认证态 API 流程 `NOT_RUN`）。合规 clean-room 原则：Mathematical formulas re-expressed independently in pure Python with attribution; NO verbatim GPL/NOASSERTION/custom/UNKNOWN license code copied into AI300. Author backtest/return claims labeled G3_UNVERIFIED_AUTHOR_CLAIM never treated as alpha.

## 11. PIT、Universe 与 A0–A9 探索矩阵全表

- PIT 边界：实验 bar open 最大 `1798271100` < v2 `start_ts=1798272000`（15m max `1798271100`、1h max `1798268400`、funding max `1798268400000` ms），v2 OOS 违规 `0`；30/30 标的 15m 与 30/30 标的 1h 缓存成功（funding 30/30）；与本地 cache 重叠 `14880` 根 15m bar，OHLC 不一致 `0`（现场重算）。
- PIT 注入负控 `5/5` 捕获（比例 1.0）、正控 `5`、截断不变性违规 `0`、EMA 启动稳定 `True`（burn-in 后比较点 `100`）。
- 信号类型固定分母 v2：`9 = 6 PASS + 3 NOT_EVALUATED`，3 个未测类型与原因码：LEGACY_AI300_FULL_SCORER_CHAIN -> LEGACY_SCORER_CHAIN_REUSED_VIA_LOGGED_DECISIONS_NOT_REIMPLEMENTED_IN_HARNESS; CVD_ORDERFLOW_SIGNAL -> CVD_TICK_DATA_NOT_AVAILABLE_IN_PRE_V2_CACHE; ML_FEATURE_SIGNAL -> ML_MODEL_NOT_TRAINED_NOT_AUTHORIZED。
- Universe：历史 manifest 最早 `2026-11-09T12:54:31Z`（`16` 段、`11` 个不同池集合，15/16 段与最新池不同）。首段之前按 `PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL` 放行不回填；各已评估候选 `pool_at_entry=False` 占 trades.csv 行数比例范围 `37.2%–68.3%`（分母统一为 `trades_csv_row_n` 与源 `pool_row_counts.basis` 一致，分子 `pool_at_entry_false_n`，均来自首 manifest 前未观测段），已知段成交 `pool_at_entry=False=0`，掉池意向进 skipped（`OUT_OF_POOL_AT_ENTRY`）。hysteresis/掉池原因 `UNKNOWN_NOT_RECORDED_IN_MANIFEST`。

| 候选 | status | strategy_edge | n_positions（主臂/持仓数） | trades_csv_rows（CSV行/腿数） | skipped | 意向分母（源 intention_denominator_n） | net_mean | net_sum | CI [low, high] | MDE | fold train/val/lockbox net_mean | 翻号 | NC 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A0 | NOT_ESTABLISHED | NOT_ESTABLISHED | 436 | 436 | 2 | 438 | -0.6443066925270253 | -280.91771794178305 | [-0.9290822475581881, -0.3677173202242321] | 0.4286266175917804 | -0.4783691905026686/-0.7661074733726337/-0.6986723798859004 | False | PASS |
| A1 | NOT_ESTABLISHED | NOT_ESTABLISHED | 436 | 436 | 2 | 438 | -0.6443066925270253 | -280.91771794178305 | [-0.9293910876547434, -0.3566423416216343] | 0.41809709383434934 | -0.4783691905026686/-0.7661074733726337/-0.6986723798859004 | False | FAIL |
| A2 | NOT_ESTABLISHED | NOT_ESTABLISHED | 12585 | 12585 | 9838 | 22423 | -0.380617285213136 | -4790.068534407316 | [-0.4158955246006744, -0.3462424478876525] | 0.0504008234150573 | -0.3919803487812746/-0.3278868219791336/-0.4146245383704488 | False | PASS |
| A3 | NOT_ESTABLISHED | NOT_ESTABLISHED | 9077 | 9077 | 22821 | 31898 | -0.38744031210735924 | -3516.7957129984998 | [-0.49178999366700243, -0.2675298658767664] | 0.15931572705183308 | -0.4289508782091581/-0.41472865981087526/-0.1947453112247517 | False | PASS |
| A4 | NOT_ESTABLISHED | NOT_ESTABLISHED | 681 | 4815 | 0 | 4815 | -0.2539016662510501 | -172.90703471696511 | [-0.6155870899728322, 0.09372609046618204] | 0.5437791886557322 | -0.36048774007747075/0.5426064861030668/-0.7502019411877091 | True | PASS |
| A5 | NOT_ESTABLISHED | NOT_ESTABLISHED | 436 | 436 | 2 | 438 | -3.322153737918018 | -1448.4590297322559 | [-3.707188465334308, -2.964639018661553] | 0.5313757528251446 | -2.868191374250229/-3.181835710371602/-3.871566619065195 | False | PASS |
| A6 | NOT_EVALUATED | NOT_EVALUATED | 0 | 0 | 0 | 0 | None | None | None | None | None | None | NOT_RUN |
| A7 | NOT_EVALUATED | NOT_EVALUATED | 0 | 0 | 0 | 0 | None | None | None | None | None | None | NOT_RUN |
| A8 | NOT_ESTABLISHED | NOT_ESTABLISHED | 1904 | 1904 | 190 | 2094 | -0.17346562180445343 | -330.27854391567934 | [-1.071160123392088, 0.5921411238030565] | 1.1596525213990139 | -0.2550598973733585/0.039193932108328715/-0.21176645402371022 | True | PASS |
| A9 | NOT_ESTABLISHED | NOT_ESTABLISHED | 15342 | 15342 | 52702 | 68044 | -1.0644045695904634 | -16330.094906656888 | [-1.1643138359897398, -0.9541954304410922] | 0.16137951061721503 | -1.088734165992946/-0.9107698052581565/-1.185588431301898 | False | PASS |

- 列口径说明：A4 主臂持仓 `n_positions=681`、双腿成交 CSV 行数 `trades_csv_rows=4815`（趋势臂 4134 + 回归臂 681），源 `result.json['intention_denominator_n']=4815` 是腿级意向分母（每腿独立 position_id 且 skipped=0），并非把 4815 误写成主臂持仓数。`pool_at_entry=False` 比例分母统一取 `trades_csv_row_n`（与 `pool_row_counts.basis` 的 trades.csv 行数口径对齐）：

| 候选 | 分子 pool_at_entry_false_n | 分母 trades_csv_rows | 占比 % | 口径 basis |
| --- | --- | --- | --- | --- |
| A0 | 162 | 436 | 37.16 | trades.csv row count |
| A1 | 162 | 436 | 37.16 | trades.csv row count |
| A2 | 8596 | 12585 | 68.30 | trades.csv row count |
| A3 | 6199 | 9077 | 68.29 | trades.csv row count |
| A4 | 2992 | 4815 | 62.14 | trades.csv row count (A4 = leg rows across both arms) |
| A5 | 162 | 436 | 37.16 | trades.csv row count |
| A6 | 0 | 0 | None | trades.csv row count |
| A7 | 0 | 0 | None | trades.csv row count |
| A8 | 1254 | 1904 | 65.86 | trades.csv row count |
| A9 | 10386 | 15342 | 67.70 | trades.csv row count |

- **A1 重点披露**：真实 BTC M18 移位负控结果 `m18_negative_control_result=MISS`，`negative_control_status=FAIL`（合成植入效应负控能抓红，但真实 BTC regime 信号移位未产生预期崩塌，绝不伪造红）。
- **A6/A7**：`status=NOT_EVALUATED`，`strategy_edge_status=NOT_EVALUATED`，`net_mean/net_sum/ci_low/ci_high/mde` 全为 `None`（CSV 空串，绝不补 0），仍占 10 行固定分母中的 2 行。
- **A8**：独立 funding carry 腿账本桥接 `10000 + net_sum = 9669.72145608432`（约 9669.7215），skipped 190 = `FUNDING_COVERAGE_UNKNOWN_NOT_ZERO_FILLED` 15 + `OUT_OF_POOL_AT_ENTRY` 175；时间平移 funding NC 抛错捕获（PASS）。
- **A9**：分母 `68044 = 15342 + 52702`（potential_total=68044，潜在突破事件与成交+跳过一一对应），±1 bar 时间平移 NC 抛错捕获。
- 探索 Holm m=5，家族 `['A2', 'A3', 'A4', 'A5', 'A9']`：4 个 reject `['A2', 'A3', 'A5', 'A9']`（p_holm 均约 0.00998），**全部是负侧显著亏损而非正 alpha**；A4 CI 跨零不 reject。正式 v2 确认家族 `['H1', 'H4', 'H5']` `status=NOT_RUN` 与探索 Holm 严格分离。
- 参数接线审计：共 148 叶键，四分类计数 `{'WIRED': 87, 'V2_PREREG_SOURCED_CROSS_CHECKED': 5, 'NON_RULE_METADATA': 50, 'REFERENCE_ALIAS': 6}`（WIRED=87 等）。
- run 目录非覆盖：canonical 为 `q2`（`..._q2_A0` 至 `..._q2_A9` 10 个目录），q0/q1 共 `20` 个旧目录全部保留在 `superseded_runs` 且磁盘存在（True），覆盖数 `failed_run_overwrite_n=0`、`overwrites_performed_n=0`；10/10 run CSV 独立回读一致=True，矩阵顶层 CSV 实测 sha `ae4851b2125ac66ade07192f069a79b6ca05290cec8ca12fe48a241a60bef4bb`。
- prereg 锁定：canonical sha `70f2fb84d2d52a7d6d95ceb699a08c1e20aef74e27a3a59a7d0b5367a491c76f` 于 `2027-01-01T13:09:27.045Z` 锁定，早于首跑锁 `2027-01-01T13:30:03.612Z`（`prereg_locked_before_first_matrix_run=True`）。

## 12. 失败项与未通过项专节（集中披露，绝不掩盖）

- **A1 真实 BTC M18 移位负控 MISS**：`negative_control_status=FAIL`，是研究策略层未捕获预期病灶（工程负控注入本身 53/53 通过，两者口径分开）。
- **所有已测探索候选净期望均为负且 `strategy_edge_status=NOT_ESTABLISHED`**：A0/A1/A2/A3/A4/A5/A8/A9 的 net_mean 全部 < 0，无任何候选具备可晋级正 alpha。
- **探索 Holm 4 个 reject（A2/A3/A5/A9）全为负期望显著亏损**：p_holm≈0.00998 表示显著亏钱，绝非盈利证据。
- **H4 跨合理成交顺序反号**：paired diff 分别为 -0.47414 / -0.52397 / +0.14815，`fill_sensitivity_verdict=NOT_ESTABLISHED`。
- **1.25x 宽止损 fixed-qty 跨成本/跳空反号**：exact `-0.17678` → 25bps gap `+0.16310`，`conclusion_robustness=NOT_ESTABLISHED`。
- **A4/A8 fold 翻号**：`folds_sign_flip_flag=True`，子时段均值方向不稳定且 CI 跨零。
- **0.75x 紧止损夹紧与左尾问题**：20/23 触发 0.5% 最小止损比例夹紧；基线 left_tail_5pct 约 -20.22 USDT，尾险约束不利。
- **正式确认尚未到期**：v2 确认家族 H1/H4/H5 `NOT_RUN`，A6/A7 `NOT_EVALUATED`，readout 在 `2027-01-11 16:00 BJT` 之后。

## 13. 全部非 PASS / 未完成项原因码、owner 与下一步表

§11.1/§11.2 中非 PASS 子项数：1（见下，其余非绿细粒度事实见下表与矩阵各字段）。
- `11.2-19` status=`NOT_EVALUATED` reason_code=`TOP3_CONCENTRATION_RATIO_NOT_COMPUTED_AND_NET_EXPECTANCY_NEGATIVE`：已计算并报告单票/单日/单币/单周剔除敏感性（fragility_sensitivity_diagnostic_only：剔除后净额仍为负）。源 result.json 的 metrics 已含 top1_profit_share（A0 实测 0.0308）、top3_profit_share（A0 实测 0.0779）、largest_winning_cluster_share（A0 实测 0.0587）等集中度字段；但 top1_share_of_net_sum / top3_share_of_net_sum 因净额为负而返回 None（源字段实测为 None，不当作 0），且精确 top3 盈利日占比或 top3 币种收益占比未单列指标字段。叠加所有已评估探索候选净期望均为负，不存在可归属的正 alpha 集中度结论。owner=研究主理人/回测工程（下一轮离线任务）。

| category | item | status | reason_code | owner | 下一步 | 最早解锁时间/条件 |
| --- | --- | --- | --- | --- | --- | --- |
| formal_confirmatory | 正式 v2 H1/H4/H5 确认性 Holm 与 readout | NOT_RUN | `V2_PREREG_LOCKED_FORMAL_READOUT_AFTER_2027_01_11_16_00_BJT` | 主理人（用户）+ readout 治理裁决人 | 等待 v2 OOS 冻结窗口结束后按 locked prereg 原规则独立 readout，禁止中途改参或提前 Holm 裁决 | 2027-01-11 16:00 BJT |
| a6_a7 | A6/A7 确认性评估（当前 NOT_EVALUATED，留 10 行固定分母） | NOT_EVALUATED | `V2_PREREG_LOCKED_FORMAL_READOUT_AFTER_2027_01_11_16_00_BJT` | 研究主理人/回测工程（下一轮离线任务） | readout 后按对应正式家族与预注册口径评估，当前绩效指标保持 None 不补 0 | 2027-01-11 16:00 BJT |
| a1_m18_nc | A1 真实 BTC pre-v2 M18 移位负控未捕获（m18_negative_control_result=MISS） | FAIL | `A1_REAL_BTC_M18_SHIFT_NEGATIVE_CONTROL_MISS` | 研究主理人（策略研究负责人） | 保留 MISS 披露，不把 regime 上下文当择时 alpha；任何新 regime 假设须独立新预注册与样本外检验 | 下一轮独立离线预注册研究 |
| negative_alpha | 全部已评估探索候选净期望为负且 strategy_edge_status=NOT_ESTABLISHED | NO_GO | `EXPLORATORY_CANDIDATES_NEGATIVE_EXPECTANCY_NOT_ESTABLISHED` | 研究主理人/回测工程（下一轮离线任务） | 不晋级任何候选；仅在真实成本/funding 可见后另立新假设预注册 | 下一轮独立离线预注册研究 |
| holm_negative_reject | 探索 Holm 4 个 reject（A2/A3/A5/A9）均为负侧显著亏损而非正 alpha | NO_GO | `HOLM_REJECT_IS_NEGATIVE_EXPECTANCY_NOT_POSITIVE_ALPHA` | 研究主理人 | 在报告与对外摘要中固定标注负侧显著，禁止把 Holm reject 数当盈利证据 | 立即生效的长期披露纪律 |
| h4_order_flip | H4 方法跨合理成交顺序 paired diff 反号（fill_sensitivity_verdict=NOT_ESTABLISHED） | UNKNOWN | `H4_REASONABLE_ORDER_PAIRED_DIFF_SIGN_FLIP` | 研究主理人/回测工程 | 等待实盘/高精度盘口成交数据或 post-readout 正式 H4 家族检验；结论保持 NOT_ESTABLISHED | 2027-01-11 16:00 BJT |
| stop_1_25_gap_flip | 1.25x 宽止损 fixed-qty 在 exact 与 25bps gap 下 paired diff 反号 | UNKNOWN | `STOP_1_25X_FIXED_QTY_EXACT_TO_GAP_SIGN_FLIP` | 研究主理人/回测工程 | 成交与滑点模型未获实盘观测校准前不据此放宽止损 | 有真实盘口/成交观测数据后 |
| fold_sign_flip | A4/A8 fold 跨 train/val/lockbox 翻号（folds_sign_flip_flag=True） | UNKNOWN | `A4_A8_TIME_FOLD_SIGN_FLIP` | 研究主理人/回测工程 | 检查时段稳定性与参数先验，禁止用全样本平均掩盖 fold 翻号 | 下一轮离线分段稳健性研究 |
| stop_0_75_clamp | 0.75x 紧止损 20/23 触发 min_stop_pct=0.5% 下限夹紧，改变压力测试经济含义 | UNKNOWN | `STOP_0_75X_MIN_STOP_PCT_CLAMP_20_OF_23` | 研究主理人/回测工程 | 补充不夹紧敏感性对照或在预注册中显式建模夹紧比例 | 下一轮离线成交压力研究 |
| pit_untested_types | 3 类信号未在 PIT harness 内独立复算：LEGACY_AI300_FULL_SCORER_CHAIN(LEGACY_SCORER_CHAIN_REUSED_VIA_LOGGED_DECISIONS_NOT_REIMPLEMENTED_IN_HARNESS), CVD_ORDERFLOW_SIGNAL(CVD_TICK_DATA_NOT_AVAILABLE_IN_PRE_V2_CACHE), ML_FEATURE_SIGNAL(ML_MODEL_NOT_TRAINED_NOT_AUTHORIZED) | NOT_EVALUATED | `THREE_SIGNAL_TYPES_NOT_EVALUATED_IN_PIT_HARNESS` | 研究主理人/回测工程（数据工程配合 CVD/模型） | 补齐 CVD tick 数据或独立训练授权与 legacy scorer harness 后扩展测试；未测类型永不当无偏 PASS | 下一轮离线任务且需外部数据/授权 |
| ledger_funding_unknown | 账本 23 笔 paper_trades 无 funding 字段，账本 funding 费率历史不可回溯 | UNKNOWN | `LEDGER_FUNDING_RATE_NOT_RECORDED_IN_PAPER_TRADES` | 数据治理（待交易所/本地记录补字段） | 本地账本 funding 恒记 UNKNOWN 不补 0；公共 funding 叠加仅作旁列假设（初始数量基准） | 账本落盘新增实测 funding 字段之后 |
| fee_tier_unknown | 真实账户 maker/taker 费率档未核实（fee_tier=UNKNOWN），当前费率为 5bps/边模型假设 | UNKNOWN | `REAL_ACCOUNT_FEE_TIER_UNKNOWN_ASSUMED_5BPS` | 主理人（用户）/数据治理 | 主理人只读提供 VIP 费率档或在只读账户权限下核实 fee tier 后重跑成本场景 | 主理人提供费率档证据后 |
| exact_stop_paper_only | exact-stop（paper_trading.py:478/487、exit_sim.py:213）为纸面成交约定非实盘成交证明 | UNKNOWN | `EXACT_STOP_PAPER_CONVENTION_NOT_LIVE_FILL_PROOF` | 研究主理人/回测工程 | 所有成交压力结论标注纸面模型限制，实盘 stop-market 滑点未观测 | 有真实实盘成交回报样本后 |
| modelled_slippage_spread | 滑点/买卖价差/冲击与 UNTRADEABLE 未成交机会成本均为模型代理（MODELLED_NOT_OBSERVED） | UNKNOWN | `SLIPPAGE_SPREAD_IMPACT_MODELLED_NOT_OBSERVED` | 研究主理人/回测工程 | 使用订单簿/逐笔成交数据校准代理；当前按保守假设披露 | 有盘口与逐笔数据缓存后 |
| pre_manifest_pool_unobserved | 首份 manifest（2026-11-09T12:54:31Z）之前池成员不可观测段（约 2026-09-01 至 11-09） | UNKNOWN | `PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL` | 数据治理/研究主理人 | 不回填今日池；保留 PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL 标签与 pool_at_entry=False 计数 | 存在该时段历史池快照备份才可解锁（否则永久 UNKNOWN） |
| hysteresis_reason_unknown | 历史池调整 hysteresis 与标的掉池原因未写入 manifest | UNKNOWN | `UNKNOWN_NOT_RECORDED_IN_MANIFEST` | 数据治理（待生产 manifest 增字段，须 readout 后治理） | readout 后由运维治理在 manifest 记录调仓原因/进出池分数；本轮不改生产 | 2027-01-11 16:00 BJT |
| vectorbt_license | polakowo/vectorbt license 为 NOASSERTION（Commons Clause + Apache-2.0）交叉核验未完成 | UNKNOWN | `VECTORBT_LICENSE_NOASSERTION_COMMONS_CLAUSE_CROSS_CHECK_UNKNOWN` | 合规/法务复核人（主理人指定） | 未获明确授权复核前零代码移植，仅参考方法思想（clean-room） | 合规复核给出书面结论后 |
| gh_auth | gh CLI 未登录，认证态私有库/代码搜索与认证 API 复核未执行 | NOT_RUN | `GH_CLI_NOT_AUTHENTICATED` | 主理人（用户） | 若仍需私有库/认证检索，由主理人本机执行 gh auth login 后重跑只读 GitHub 审查（本轮不强求） | 主理人完成 gh 认证后 |
| pyyaml_missing | 环境未安装 PyYAML，candidate_registry.yaml 外部 YAML 解析器未运行 | NOT_RUN | `PYYAML_NOT_INSTALLED_JSON_SUBSET_VERIFIED` | 离线研发（工程） | 已用 stdlib json.loads 验证其为合法 YAML 1.2 JSON 子集；绝不 pip install 改环境 | 环境预装 PyYAML 的隔离环境复核时 |
| numpy_ignore | tests/test_verify_five_factor_orthogonality.py 因未装 numpy 被 canonical 命令 --ignore | NOT_RUN | `MISSING_OPTIONAL_DEP_NUMPY_NOT_INSTALLED` | 离线研发（工程） | 如实单独披露未收集文件与原因码，不 pip install、不计入 skipped_n、不删测试 | 有预装 numpy 的 CI/隔离环境时 |
| ruff_not_run | ruff 未作为项目门禁运行 | NOT_RUN | `RUFF_BINARY_ON_SYSTEM_PATH_BUT_NO_REPO_CONFIG_OR_GATE` | 离线研发（工程） | 仓库无 ruff/pyproject/setup.cfg/tox 配置且无 CI 门禁，保持 NOT_RUN 不冒充绿 | 仓库正式引入 ruff 配置与门禁后 |
| mypy_not_run | mypy 未安装且仓库无 mypy 配置 | NOT_RUN | `MYPY_NOT_INSTALLED_AND_NOT_CONFIGURED` | 离线研发（工程） | 保持 NOT_RUN；若后续引入类型门禁再单独配置运行 | 仓库引入 mypy 配置与环境后 |
| github_ci_zero_runs | 仓库无 .github/workflows，GitHub Actions API 返回 total_count=0、workflow_runs=[] | NOT_RUN | `NO_GITHUB_WORKFLOWS_AND_ZERO_RUNS` | 主理人（用户）/仓库管理员 | 绝不把 Actions 0 run 写成绿；本地全量 pytest 日志与退出码作为离线证据 | 仓库建立并触发 GitHub Actions 后 |
| prereg_a9_qty_text_typo | locked prereg.json 内 A9 risk_budget_rule 文本串 /entry_price 量纲位置笔误（locked 文件不改） | UNKNOWN | `LOCKED_PREREG_A9_RISK_BUDGET_RULE_TEXT_DIMENSION_TYPO` | 研究主理人（下一轮新 prereg 版本修订） | locked prereg 字节保持不动；代码实际公式 qty=min(max_notional/entry_price, risk_amt/stop_dist) 已在代码/MD/result.json 更正说明 | 下一轮新版本 prereg 预注册时 |
| sidecar_governance | 12-26 manifest sidecar 证据链哈希绑定成立但治理合规未裁决（working_tree_dirty=True、缺内嵌 prereg_hash 等） | NOT_EVALUATED | `SIDECAR_GOVERNANCE_COMPLIANCE_NOT_EVALUATED` | 主理人（用户）/OOS 治理裁决人 | 保持 governance_compliance_status=NOT_EVALUATED；readout 后由人类治理裁决是否采信 | 2027-01-11 16:00 BJT |
| author_claims_unverified | 外部 GitHub 仓库 README/报告收益自述未由 AI300 独立复现 | UNKNOWN | `AUTHOR_RETURN_CLAIMS_UNVERIFIED_NOT_ALPHA` | 研究主理人 | 全部标记 UNVERIFIED_AUTHOR_CLAIM / G3，不作为策略有效性或仓位依据 | 独立本地复现通过前持续有效 |
| fund_flow_empty | Minos1163/fund_flow 为空库（size_kb=0），无可审策略代码 | NOT_EVALUATED | `EMPTY_REPOSITORY_NO_STRATEGY_CODE` | 主理人（用户） | 如实记 NOT_EVALUATED 与原因码；若未来推送代码需另起 commit 固定审查 | 该仓库推送策略代码后 |
| push_pending | 推送 origin/20270101 由主 agent 在 final reviewer 与 dev-loop S2–S7 后统一执行（本次观测远端 SHA 5aa9a8fb80bee2ce5f198556411ce7f5de6802db） | NOT_RUN | `AWAITING_FINAL_PUSH_BY_MAIN_AGENT` | 主 agent（收口编排者） | Task 5 implementer 绝不 push；主 agent 推送后用 --refresh-push-status 只读 ls-remote 更新回执 | 主 agent 完成审查并 push 后 |

## 14. 子代理评审与 dev-loop 记录

- 执行方式：每任务包由独立 implementer 实现后，依次经独立 spec compliance reviewer 与 code quality reviewer 评审（顺序串行，不并行实现），质量评审修复形成独立新提交（不 amend）。
- 已实测的关键质量修复 commits：Task 2 `d525646`；Task 3 `bf86849`；Task 4 `5e2fc54` 与 `7e74190`（另有 Task 4 首次质量修复提交见 git log）；Task 1–4 各轮 `red.log`/`green.log` 与全量 pytest 日志保留在 `.workbuddy/tdd_task*/`（gitignored 本地证据）。
- Task 5 采用 TDD：先写 `tests/test_opt20270101_final_receipt.py` 跑出预期 `ImportError` 红（`.workbuddy/tdd_task5/red.log`），再实现 stdlib `final_receipt.py` 转绿。
- dev-loop 进度：S0（需求澄清）与 S1（影响面与方案）已完成；S2–S7 映射核对/测试/实现/验收记录与整体 final code reviewer 由主 agent 在本 Task 5 完成后继续推进收口，当前处于收口进行中。
- 远端推送核验：当前状态 `PENDING_PUSH`（观测远端 SHA `5aa9a8fb80bee2ce5f198556411ce7f5de6802db`），由主 agent 在审查后执行推送并用 `--refresh-push-status` 更新。

## 15. VPS 拉取与重启命令（四段 A/B/C/D，主 agent 最终回复将逐字引用）

> **重要纪律**：当前处于 v2 OOS 冻结窗口（至 2027-01-11 16:00 BJT readout）。默认只拉取代码到独立 worktree 或安全快进，不重启正在运行的 dry-run 进程；任何重启必须主理人显式书面批准。VPS 上真实路径与 systemd unit 名未在本机核实，命令用变量占位并要求先只读核实（不要假设 unit 一定叫 ai300-dry-run.service 或 aibot.service，仓库里两份 unit 都存在且声明参数与 10-31 实跑不符）。

### A. 只读盘点（先执行，不改状态）

```bash
# A. 只读盘点（先执行，不改任何进程/仓库/交易状态）
REPO_DIR="${REPO_DIR:-/root/AIBOT}"   # 占位默认路径：先核实实际仓库路径
UNIT="${UNIT:-}"                        # 不假设 unit 名；先只读核实（仓库内两份 unit 参数与 10-31 实跑不符）
date -u
echo "REPO_DIR=$REPO_DIR"; ls -ld "$REPO_DIR"
cd "$REPO_DIR" && {
  git rev-parse --show-toplevel
  git rev-parse HEAD
  git branch --show-current
  git status --porcelain
}
if [ -z "$UNIT" ]; then
  systemctl list-units --type=service | grep -iE 'ai300|aibot|dry' || true
  echo "请先从上面输出确认真实 UNIT 名并 export UNIT=<真实unit名>；未确认前不要执行 C 段"
else
  systemctl cat "$UNIT" || true
  systemctl is-active "$UNIT" 2>/dev/null || true
fi
ps -eo pid,lstart,cmd | grep -E 'run_live_dry_run|python' | grep -v grep || true
grep -h 'process_start' logs/*/*/runtime.out* 2>/dev/null | tail -n 5 || echo "NOT_FOUND_ON_DISK: process_start line"
echo "请核对最近 process_start 行中的 config/tier/delay/symbols 与 manifest 实跑口径"
echo "=== 只读核查 dry_run / exchange_mutation_enabled / orders_submitted 配置项 ==="
grep -nE 'orders_submitted|exchange_mutation_enabled|dry_run' configs/entry_chain.dry_run_regime_shadow.json 2>/dev/null || true
LATEST_LOG=$(ls -t logs/*/*/runtime.out* 2>/dev/null | head -n 1 || true)
if [ -n "$LATEST_LOG" ] && [ -f "$LATEST_LOG" ]; then
  echo "=== 最近日志只读核查: $LATEST_LOG ==="
  grep -E 'orders_submitted|exchange_mutation_enabled' "$LATEST_LOG" 2>/dev/null | tail -n 5 || echo "NO_MATCHING_SAFETY_LINES_IN_LOG"
else
  echo "NOT_FOUND_ON_DISK: 未找到运行中 runtime.out 日志文件（只读盘点不中断）"
fi
sha256sum scripts/run_live_dry_run.py scripts/analysis/cost_headroom.py configs/entry_chain.dry_run_regime_shadow.json docs/plans/ai300_oos_prereg_v2.json 2>/dev/null | tee /tmp/ai300_pre_pull_sha256_$(date +%s).txt
echo "只读提示：运行中的 Python 进程继续执行已加载的旧代码；不重启则不会加载新拉取的代码；dry-run 下 orders_submitted 必须为 0、exchange_mutation_enabled 必须为 false。"

```

### B. 拉取 `20270101`（默认不重启）

```bash
# B. 拉取 20270101（默认不重启线上进程）
# 严禁使用 git checkout 丢弃本地改动或无备份硬重置（以下仅备份+只读核验+worktree/ff-only）
cd "$REPO_DIR" || exit 1
TS=$(date +%s)
git status --porcelain > "/tmp/ai300_pre_20270101_status_${TS}.txt"
git diff > "/tmp/ai300_pre_20270101_${TS}.patch"
git diff --cached > "/tmp/ai300_pre_20270101_staged_${TS}.patch"
git ls-files --others --exclude-standard -z > "/tmp/ai300_pre_20270101_untracked_${TS}.zlist"
git ls-files --others --exclude-standard -z | tar --null --files-from=- --create --gzip --file="/tmp/ai300_untracked_${TS}.tgz" 2>/dev/null || true
echo "本地未提交补丁/status/untracked 清单已备份至 /tmp/ai300_pre_20270101_*_${TS}（禁止丢弃本地未提交改动）"
git fetch origin 20270101
git ls-remote origin 20270101
EXPECTED_SHA="${EXPECTED_SHA:-}"
if [ -z "$EXPECTED_SHA" ]; then
  echo "REFUSED: 请先将 EXPECTED_SHA 设为主 agent 最终回复给出的 40 位交付 commit SHA"
  exit 1
fi
REMOTE_NOW=$(git ls-remote origin 20270101 | awk '{print $1}')
if [ "$REMOTE_NOW" != "$EXPECTED_SHA" ]; then
  echo "REFUSED: 远端 20270101 SHA=$REMOTE_NOW 与期望 EXPECTED_SHA=$EXPECTED_SHA 不一致，停止拉取"
  exit 1
fi
# 首选：独立只读 worktree 拉取核对，完全不触碰在线进程工作树
if [ ! -e /root/AI300-20270101-review ]; then
  git worktree add /root/AI300-20270101-review "$EXPECTED_SHA"
fi
cd /root/AI300-20270101-review && git rev-parse HEAD && git diff --name-only 9814ae6f98b7397ffa23220470cb045bdf32fda0 -- src/ scripts/run_live_dry_run.py scripts/vps_dry_run_healthcheck.py configs/
# 若主理人明确要求在原在线目录更新：仅在工作树干净且可快进时 ff-only（仍然不重启进程）
# cd "$REPO_DIR" && [ -z "$(git status --porcelain)" ] && git merge --ff-only origin/20270101
# 注意：不重启进程则运行中 Python 进程不加载新代码，且 src/ 相对 9814ae6 为 0 diff。
# config_sha256 存在 CRLF 原始字节 sha 与 LF 规范化 sha 两口径（见 manifest_binding_sidecar.json），对账时勿混用。

```

### C. 受控重启模板（默认禁止执行，带 `ALLOW_OOS_RESTART` 守卫与 `exit 1` 默认拒绝）

```bash
# C. 受控重启模板（默认禁止执行！当前 v2 OOS 冻结窗口至 2027-01-11 16:00 BJT readout）
# 整体在子 shell 中执行；未获主理人显式书面批准时拒绝并仅退出子 shell，不会断开当前 SSH 会话。
# 以下命令带默认拒绝守卫；未获主理人书面批准前绝不可执行或删除守卫。
# 重启会污染 OOS，重启后必须记录 OOS restart 偏离事件并知会 readout 治理。
(
ALLOW_OOS_RESTART="${ALLOW_OOS_RESTART:-NO}"
if [ "$ALLOW_OOS_RESTART" != "YES_EXPLICIT_APPROVED_BY_OWNER" ]; then
  echo "REFUSED: OOS freeze window until 2027-01-11 16:00 BJT readout; explicit written approval by owner required."
  exit 1
fi
if [ -z "${UNIT:-}" ]; then
  echo "REFUSED: UNIT 未设置；请先执行 A 段 systemctl list-units 核实真实 unit 名"
  exit 1
fi
systemctl restart "$UNIT"
sleep 15
# 分离 liveness（进程存活）与 data readiness（数据新鲜度/口径就绪）只读检查
systemctl is-active "$UNIT"
systemctl status "$UNIT" --no-pager | head -n 30
ps -eo pid,lstart,cmd | grep -E 'run_live_dry_run' | grep -v grep
journalctl -u "$UNIT" --since "-5 min" --no-pager | grep -E 'process_start|ERROR|Traceback' | tail -n 30
journalctl -u "$UNIT" --since "-5 min" --no-pager | grep 'process_start' | tail -n 1
# 用仓库只读体检脚本核对 liveness 与 freshness/readiness（先核实 config 路径）
ls -l scripts/vps_dry_run_healthcheck.py .venv/bin/python configs/
.venv/bin/python scripts/vps_dry_run_healthcheck.py --config configs/entry_chain.dry_run_regime_shadow.json || true
# 确认仍为 dry-run：orders_submitted=0、exchange_mutation_enabled=false；异常时立即停止并联系主理人
# 追加 OOS restart 偏离事件（append-only，不改旧字节；先只读确认日志路径与函数存在）
LOG_REL="research/strategy_brainstorm_20270101/oos_deviation_log.jsonl"
test -f "$LOG_REL" && test -f scripts/analysis/opt20270101/manifest_binding_sidecar.py || { echo "REFUSED: OOS log or sidecar module missing; do NOT run append"; exit 1; }
python3 - "$LOG_REL" <<'PY'
import sys, uuid, datetime
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from scripts.analysis.opt20270101.manifest_binding_sidecar import append_oos_event
event_id = f"restart-{uuid.uuid4().hex[:12]}"
ok = append_oos_event(sys.argv[1], {
    "event_id": event_id,
    "event_type": "restart",
    "recorded_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "actor": "owner_explicit_approved_vps_restart",
    "summary": "VPS dry-run restart approved in writing by owner; OOS contamination disclosed",
    "risk_tag": "OOS_CONTAMINATION_RISK",
    "contamination_risk_level": "HIGH",
    "vps_restarted": True,
})
print("oos_event_appended_or_idempotent:", ok, event_id)
PY
echo "提醒：event_id 唯一幂等；risk_tag=OOS_CONTAMINATION_RISK；contamination_risk_level=HIGH；追加后须知会 readout 治理裁决 OOS 有效性。冻结窗口内不重启即无 restart 事件。"
)

```

### D. 观察与回滚纪律

```bash
# D. 观察与回滚纪律（只读观察；任何回滚重启同样须书面批准）
journalctl -u "${UNIT}" --since "-15 min" --no-pager | tail -n 100 || true
tail -n 100 "$REPO_DIR/logs/$(date -u +%Y-%m)/$(date -u +%Y-%m-%d)/runtime.out" 2>/dev/null || true
# 观察要点：无异常重启循环、无 Traceback、process_start 口径正确、仍为 dry-run（orders_submitted=0）。
# 代码回滚原则（优先 git revert；绝不无备份 reset）：
# 1) 独立离线 worktree 内回滚：git revert <bad_commit_sha>（生成新提交，不改历史），或用
#    git checkout <known_good_sha> -- <exact_files> 仅恢复到离线 worktree 指定文件。
# 2) 若主理人批准在原目录回退 commit：先建备份分支/标签，再操作：
#    BACKUP_BRANCH="backup/pre-rollback-$(date +%Y%m%d%H%M%S)" && git branch "$BACKUP_BRANCH" HEAD
#    git tag "backup-pre-rollback-$(date +%Y%m%d%H%M%S)" HEAD
#    然后再考虑 git reset --hard <known_good_sha>（必须先确认 "$BACKUP_BRANCH" 存在且工作树已备份）。
# 3) 任何回滚若涉及重启线上进程，同样必须主理人显式书面批准（去掉 C 段守卫）并按 C 段记 OOS restart 偏离。
# 4) 本轮候选代码只停留在独立分支 20270101，不合并 main/master 主分支，不在 OOS 冻结窗口切换策略参数。

```
