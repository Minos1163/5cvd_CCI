# 2027-01-01 判据治理离线审计报告（S26-01 + §9 M18/半衰期 + S26-03 + S26-06）

- 全部结论均为**离线审计/离线合成实验**：`strategy_verdict = NO_GO`，v2 OOS 确认与治理合规 `NOT_EVALUATED`；未运行 v2 H1/H4/H5 正式确认性 Holm 裁决，未下真实订单、未写交易所、未重启 VPS、未改 `src/` 与线上配置。

## 1. S26-01：5 条字面量桩替换与 53/53 业务断言重测

### 1.1 五条替换明细表（锁定 expected 后跑业务函数，绝不看结果后改 expected）

| Case ID | 调用的真实业务函数 | 锁定 assertion_id | 注入病灶 | expected_failure_reason / 实测 actual_reason | 正控不红（真跑计算） | related_criterion_id |
| --- | --- | --- | --- | --- | --- | --- |
| `NC-COST-06` | `scripts.analysis.stat_tools.assert_cost_closed` | `stat_tools.assert_cost_closed.domain_code` | maker 标签被当 0 成本借口省略 entry_cost（若按 0 残差恰为 0 假闭合） | `MISSING_ENTRY_COST` / `MISSING_ENTRY_COST` | `positive_control_not_red=True` | `C-COST-01`（`scope_related`） |
| `NC-DATA-10` | `src.observability.market_data_health.evaluate_market_data_health` | `evaluate_market_data_health.reason_codes.duplicate` | 同 open 时间戳两版本不同 close 进入 bars | `DUPLICATE_TIMESTAMPS` / `DUPLICATE_TIMESTAMPS` | `positive_control_not_red=True` | `C-DATA-01`（`scope_related`） |
| `NC-DEN-08` | `criteria.dedupe_with_audit + criteria.freeze_denominator + criteria.reconcile_denominator` | `criteria.reconcile_denominator.reason_code` | 同 signal_id 转发 3 次把 raw_n=3 当独立分母 | `DENOMINATOR_DRIFT_FROM_FROZEN` / `DENOMINATOR_DRIFT_FROM_FROZEN` | `positive_control_not_red=True` | `C-DEN-01`（`scope_related`） |
| `NC-STAT-09` | `stat_tools.permutation_test + stat_tools.cluster_permutation_spearman + validate_stat_method_contract` | `stat_method_contract.required_method` | 调用逐笔 permutation_test 返回 float 支撑簇相关 | `METHOD_VERSION_MISMATCH` / `METHOD_VERSION_MISMATCH` | `positive_control_not_red=True` | `C-STAT-01`（`scope_related`） |
| `NC-RISK-04` | `verify_frozen_stop_param_registry (canonical sha256 stop param registry)` | `risk_stop_param_registry.canonical_sha256` | initial_stop_pct 0.015→0.018 未更新注册哈希 | `STOP_VERSION_MISMATCH` / `STOP_VERSION_MISMATCH` | `positive_control_not_red=True` | `C-RISK-01`（`scope_related`） |

- 正控不红计算方式（全部真跑业务函数非硬编码）：
  - `NC-COST-06`：健康腿 `entry_cost=0.6` 调 `assert_cost_closed` 不抛异常，`residual=0.0 <= tol` 成立。
  - `NC-DATA-10`：无重复 open 的连续 6 根 bars 调 `evaluate_market_data_health`：`reason_codes` 不含 `DUPLICATE_TIMESTAMPS` 且 `duplicate_timestamps=0`。
  - `NC-DEN-08`：传入去重后独立来源数 `started_n=unique_n=1` 调 `reconcile_denominator`：返回 `status='PASS'`、`reason_code='DENOMINATOR_OK'`。
  - `NC-STAT-09`：对 `cluster_permutation_spearman` 返回 dict（含 `method='cluster_block_shuffle_v1'`）调同一 `validate_stat_method_contract`：返回 `ok=True`。
  - `NC-RISK-04`：未改动参数深拷贝调 `verify_frozen_stop_param_registry`：canonical sha256 相同返回 `ok=True`。
  - 双证据保留：`NC-DATA-10` 的 `actual.retained_evidence_sha256` 保留两条不同版本证据 sha256（长度 2 且不相等），不覆盖不丢证。`NC-COST-06` 标 `related_criterion_id='C-COST-01'` 但显式注明 `criterion_mapping_note='scope_related'`（它是领域相关映射，不谎称自己是 `C-COST-01` 的 `must_fail_sample`；`NC-COST-01` 才是 `C-COST-01` 的 must_fail_sample，`_case` 通过只读 `CRITERIA` 自动附 `criterion_id`）。

### 1.2 重测汇总与历史回执/生产隔离证明

- 重测产物：`reports/research/20270101_s2601_negative_controls_retest.json`（`retested_at_utc=2027-01-01T11:15:25Z`）。`run_validator_governance()` 为返回 dict 的纯函数，本任务只把结果写到上述新路径，绝不写 12-26 历史目录。
- 总条数 `cases_n=53`；`business_assertion_red_n=53`（`run_validator_governance` `strict_audit` 同为 53）；`assertion_matched_n=53`；`literal_stub_n=0`（`LITERAL_COMPARISON_STUB_n=0`）；`non_business_failure_kind_n=0`；正常执行 `governance_error=True` 数 `0`；`untriggered_negative_ids=[]`；`overall_governance_checks_pass=True`。
- 正控：`positive_total=20, positive_passed=20`（来自 `strict_audit` 的 20 个 meta 正控）外加被替换 5 条正控不红 `True`。
- `criterion_hash = 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4`，`criterion_hash_unchanged = True`；`protected_src_zero_diff = True`（`git diff 5aa9a8f -- src/` 为空）。
- 生产 runtime 隔离 AST 证明：`ast_not_imported_by_production_runtime = True`（扫描 `run_live_dry_run.py`、`vps_dry_run_healthcheck.py` 与 `src/` 全部 `.py` 的 AST `Import`/`ImportFrom`，无任何 `negative_controls` 引用）。
- 12-26 历史回执原封未动证明：`reports/strategy_optimization/20261226T074244Z-closure/receipt_20261226.json` 实测 sha256 `324221a509b1c2f23bafd0c8c93f2bee770c290c88ce38d346a915c04fc94c51` 与其 `.sha256` sidecar 完全一致；`reports/analysis/`、`reports/strategy_optimization/`、`logs/`、`docs/analysis/` 已跟踪文件修改数 0。`historical_20261226_receipt_preserved=True`。旧 5 桩 ID 仅保留在 `historical_20261226_literal_stub_ids` 历史追溯字段，绝不覆盖旧回执；`LITERAL_STUB_NC_IDS` 保留空 frozenset 别名兼容外部 import，原 5 ID 另存 `RETIRED_LITERAL_STUB_IDS` 常量，12-26 报告渲染器读取新字段不会因缺键崩溃。

### 1.3 `guard_business_case` 护栏故障注入验证（传输/解析错误绝不冒充业务红）

| 闭包抛出异常 | 返回 failure_kind | observed_red | assertion_matched | governance_error |
| --- | --- | --- | --- | --- |
| `ImportError` | `IMPORT_ERROR` | False | False | False |
| `TimeoutError` / `subprocess.TimeoutExpired` | `TIMEOUT` | False | False | False |
| `json.JSONDecodeError` | `JSON_DECODE_ERROR` | False | False | False |
| 未预期异常如 `ValueError('unexpected')` | `UNEXPECTED_EXCEPTION` | False | False | **True**（显式上报不静默吞掉，并记录异常类名与截断消息） |
| `fn` 正常返回但业务原因码不等于预期 | `BUSINESS_ASSERTION` | False | False | False（业务负控未触发红 `untriggered`，不是传输错误） |

## 2. §9 M18 与先行冻结分母治理

- 预登记锁文件：`research/strategy_brainstorm_20270101/m18_prereg.json`，`locked_at_utc=2027-01-01T11:15:24Z`，`prereg_canonical_sha256=4ea2c1a6bf3e303a4e7907b7c5252851f049c0fca8fb68cd467826110ba2a1e7`，文件 sha256 `af8f1324b1079498ab8a1da13baf16d2434e51012302330dba4dea6f140d2860`。
- 冻结分母清单：`research/strategy_brainstorm_20270101/m18_denominator_manifest.json`，`locked_at_utc=2027-01-01T11:15:24Z`，`expected_n=44`，`cases_canonical_sha256=9b08dbb90f5eca078957a8fbbb99c20d831b0934eb2c6fe70742ba7c0066bf78`，hash 口径 `hash_formula` 写入文件（`json.dumps(cases, sort_keys=True, separators=(',', ':'), ensure_ascii=False)` 的 sha256），每 case 另有 `input_payload` 的 `input_hash`。
- **先锁后跑顺序**：锁函数先写文件落盘（若已存在则幂等读取绝不覆盖旧文件，测试已验证重跑字节不变），确认 `m18_prereg.json` 与 `m18_denominator_manifest.json` 均已存在后，才用锁定 seed 运行零分布复核与评估矩阵。锁后 n_sim=20000、seed=20270101 蒙特卡洛零分布复核：样本 sd=3.0079（锁定 `SE_null=3.0`），经验 `q95(|delta|)=5.8983`（锁定 `5.88`），锁定值不回改（`locked_values_unchanged_after_mc=True`）。
- M18 公式：`delta_min = max(kappa * SE_null, q95_abs_delta_null, delta_floor)` = `max(2.0*3.0, 5.88, 2.0) = 6.0 USDT/笔`。
  - `kappa=2.0` 依据：双侧 α=0.05 正态临界 z_0.975≈1.96 向上取整保守取值；`delta_floor=2.0` USDT/笔为最小经济意义净收益差门槛；`SE_null=3.0` 来自跑前解析估计 `sd_null=15.6/sqrt(n_eff≈27)`，`q95_abs_delta_null=5.88` 来自 `1.96*SE_null` 解析估计（均先锁后跑）。

### 2.1 四分类 `m18_status` 与五格 `criterion_result` 映射（策略臂与门检查严格分开）

| M18 条件 | m18_status（四分类精确串） | strategy_arm_status（策略臂状态） | criterion_result（五格，NEGATIVE_CONTROL_GATE） | negative_control_red_passed | 语义说明 |
| --- | --- | --- | --- | --- | --- |
| — | `FAIL_EXPECTED_NEGATIVE_CONTROL` | `FAIL_EXPECTED_NEGATIVE_CONTROL` | `PASS` | True | 策略臂在负控下按预期失效；负控判据门成功抓错（策略本身绝不是 PASS） |
| — | `WEAK_NEGATIVE` | `WEAK_NEGATIVE` | `WEAK_NEGATIVE` | False | 方向一致但 abs(delta)<delta_min，负控红不够强 |
| — | `MISS` | `MISS` | `FAIL` | False | 方向错或 delta==0，负控门未抓到病灶 |
| — | `NOT_EVALUATED` | `NOT_EVALUATED` | `NOT_EVALUATED` | False | 未评估/病灶未触发样本，仍占 expected_n 分母 |
| — | `NOT_EVALUATED(invalid input)` | `—` | `UNKNOWN` | False | 输入无效或评估异常，sub_status 记原因码 |

- `MISS` 时 `sub_status='MISS'`、`criterion_result='FAIL'`；输入无效/域非法时 `m18_status='NOT_EVALUATED'`、`criterion_result='UNKNOWN'`、`sub_status='INVALID_INPUT_TYPE_OR_DOMAIN'`。所有结果带 `criterion_scope='NEGATIVE_CONTROL_GATE'` 注释：`criterion_result='PASS'` 只是负控门抓到病灶，`strategy_arm_status` 为 `FAIL_EXPECTED_NEGATIVE_CONTROL` 时策略臂本身失效，**策略绝不是 PASS**。

### 2.2 合成矩阵五格汇总与 `expected_n` 分母闭合
- 合成矩阵：`44 个固定 seed 合成负控/边界用例（先锁 prereg+manifest 后评估），仅作离线判据门自验，绝非策略 PASS。` 预登记期望与实际五格不一致用例数 `0`（`expected_result_mismatches=[]`）。

| 指标 | 数值 |
| --- | --- |
| `expected_n` | 44 |
| `evaluated_n` | 39 |
| `pass_n` | 18 |
| `fail_n` | 8 |
| `weak_negative_n` | 8 |
| `not_evaluated_n` | 5 |
| `unknown_n` | 5 |
| `pass_rate` | 0.4090909090909091 |

- 闭合恒等式：`expected_n (44) == pass_n (18) + fail_n (8) + weak_negative_n (8) + not_evaluated_n (5) + unknown_n (5)`；`evaluated_n = pass_n+fail_n+weak_negative_n+unknown_n = 39`，故 `evaluated_n + not_evaluated_n == expected_n`。`pass_rate = pass_n / expected_n`（分母恒为 `expected_n`，`expected_n=0` 时 `pass_rate=None` 不除零）。
- 分母治理自验：① 故意从运行结果中漏掉前 2 个 manifest case → `expected_n` 不变（True），漏跑两例结果 `criterion_result` 分别为 `['NOT_EVALUATED', 'NOT_EVALUATED']`（保持 `NOT_EVALUATED` 且仍占分母，含注入病灶未触发信号的 5 个 `NOT_EVALUATED` 用例）；② 塞入清单外 case_id → `unexpected_case_ids=['OUTSIDE_MANIFEST_EXTRA_1']` 不计入分母，`expected_n` 不变（True）。
- 真实离线基线方向场景描述性说明（`descriptive_mapping_only=True`，`not_a_strategy_pass=True`）：真实 W_all 23 笔均值 -2.7291 USDT/笔、score Spearman rho=0.0568（p_cluster_perm=0.7958）。若把「score 正相关预测收益」作为待检方向，观测效应远低于 delta_min=6.0 USDT 且 p 大，描述性 M18 视角属于弱/未达阈效应（不能作为策略有效证据）；本映射只做描述对照，不运行 v2 H1/H4/H5 Holm 确认性裁决。

## 3. 判据半衰期与三层失败归因（TRANSPORT / PARSE / BUSINESS_RULE）

三层分类规则（`classify_failure_layer`）：
- `TRANSPORT`：`ImportError`（含 `ModuleNotFoundError`）、`TimeoutError`、`subprocess.TimeoutExpired`、`ConnectionError`。
- `PARSE`：`json.JSONDecodeError`、`UnicodeDecodeError`（精确判 JSON 解析类；**普通 `ValueError` 归 `UNKNOWN`，绝不全归 PARSE**，测试已验证 `ValueError('plain value error') == 'UNKNOWN'`）。
- `BUSINESS_RULE`：显式 `'BUSINESS_ASSERTION_RED'` 或业务断言异常（`AssertionError` 子类如 `CostClosureError`）。
- 其他一律 `'UNKNOWN'`。

`update_criterion_health` 包装生产 `update_exercise_record`：`BUSINESS_ASSERTION_RED` 刷新 `last_true_red_at` 与 `last_true_red_reason`；`IMPORT_ERROR`/`TIMEOUT` 直接走生产对应出口，`PARSE_ERROR`/`JSON_DECODE_ERROR` 映射生产 `DEPENDENCY_ERROR` 出口并额外保护恢复入参 `last_true_red_at`（三层均不刷新 `last_valid_negative_control_at`）。

| 时间 now_ts | outcome_kind | last_true_red_at | last_valid_negative_control_at | consecutive_green_rounds |
| --- | --- | --- | --- | --- |
| 3000 | IMPORT_ERROR | 1000 | None | 0 |
| 4000 | TIMEOUT | 1000 | None | 0 |
| 4500 | JSON_DECODE_ERROR | 1000 | None | 0 |
| 4700 | GREEN | 1000 | None | 1 |
| 5000 | BUSINESS_ASSERTION_RED | 5000 | 5000 | 0 |
| 5100 | GREEN | 5000 | 5000 | 1 |
| 5200 | GREEN | 5000 | 5000 | 2 |
| 5300 | GREEN | 5000 | 5000 | 3 |

生产 `update_exercise_record` 交叉核验：`prod_cross_check_all_transport_dep_errors_keep_1000=True`（`IMPORT_ERROR`@3000 → `TIMEOUT`@4000 → `DEPENDENCY_ERROR`@4500 后 `last_true_red_at` 全保持 1000）。独立测试亦验证 `JSON_DECODE_ERROR` 后仍 1000、`BUSINESS_ASSERTION_RED`@5000 后变 5000 且 `consecutive_green_rounds=0`、`last_valid_negative_control_at=5000`。

| 半衰期评估场景 | status | forced_negative_control_required |
| --- | --- | --- |
| no_true_red_ever | `NO_TRUE_RED_EVER` | True |
| within_half_life_after_red_and_3_greens | `WITHIN_HALF_LIFE` | False |
| force_after_max_consecutive_green_rounds | `FORCE_NEGATIVE_CONTROL_RERUN` | True |
| force_after_time_half_life_exceeded | `FORCE_NEGATIVE_CONTROL_RERUN` | True |

## 4. S26-03：size-matched 簇置换/重抽样 Spearman（不改 `stat_tools.py`）

- 方法 `method='size_matched_stratified_resample_v1'`：每个大小为 `s` 的目的簇从**大小恰为 `s` 的源簇池**中**有放回随机抽 1 个源簇**，将其 `s` 个 y 值用同一 seeded `rng` 打乱簇内赋序后填满目的簇全部 `s` 个位置。初始化 `perm_y=[None]*n` 并在每轮后统计 `v is None` 残留数累计为 `unfilled_slots`（实测得 0，非硬编码字面量）。
- 统计性质诚实披露（`resampling_note`）：属于簇大小分层**有放回**重抽样零假设而非严格不放回一一置换，有放回可能抽中相同源簇；p 值为 `(1+hits)/(n_perm+1)` 双侧（`|rho_perm|>=|rho_obs|`），`method` 明示版本不与旧 `cluster_block_shuffle_v1` 混淆。`scripts/analysis/stat_tools.py` 全程未修改（sha256 `3323099f80ff4c158523c05e3d767ed4f14842c61ca6a813780e41beb2212c7b`）。
- **`zip` 0.0 哨兵缺陷实测证明**：构造不等大簇 `sizes={'b0': 8, 'b1': 1, 'b2': 1, 'b3': 1, 'b4': 1, 'b5': 1}`（1 簇 8 个 + 5 簇各 1 个）：旧算法源码 `zip(src, dst)` 配对导致每次置换平均遗留 **5.8065** 个未赋值初始化 `0.0` 槽位（总槽位数 13 中占 5.81 个）；审计复算器复现 p `0.9965017491254373` 与直接调用 `stat_tools.cluster_permutation_spearman` 的 p `0.9965017491254373` 完全一致（`reproducer_p_matches_legacy=True`），证明复现忠实、缺陷真实。新函数在相同数据上 `unfilled_slots=0`、`all_slots_filled=True`。

### 4.1 功效与 I 类错误（固定种子、预锁定验收界）

| 指标 | 实测值 | 预锁定验收界 | 是否达标 |
| --- | --- | --- | --- |
| I 类错误拒绝率 `type1_rejection_rate`（α=0.05） | 0.1（4/40） | `<= 0.15` | True |
| 参考：旧 zip 法同批 I 类序列拒绝率 | 0.125 | 仅描述参考 | — |
| 功效 `power_rate`（平均观测 Spearman rho=0.7017） | 1.0（40/40） | `>= 0.7` | True |

- 模拟参数：`M=40`、每组 `n_perm=300`，不等大簇 `cluster_sizes=[1, 1, 2, 2, 3, 4, 5, 6, 8, 9]`（10 簇大小 1–9）；I 类错误序列 x/y 独立生成但各自簇内因子相关结构匹配；I 类种子 `20270101`、功效种子 `20270102` 全部固定，重复运行结果逐位一致。

### 4.2 W_all 23 笔新旧 p 并列报告（不挑最小 p）

| 指标 | 数值 |
| --- | --- |
| W_all 净额核对 `w_all_net_sum`（4dp） | -62.7700587515（`-62.7701`，n=23） |
| 新方法 `w_all_new_p`（size_matched_stratified_resample_v1, n_perm=4000, seed=42） | 0.7875531117220694 |
| 旧 `cluster_permutation_spearman` 本地重算 p | 0.7958010497375656 |
| A-JSON `section5_score_information` 记录旧 `p_cluster_perm` | 0.7958 |
| A-JSON 逐笔置换参考 `p_perm_row_level` | 0.7913 |
| Spearman rho 点估计 | 0.056846 |

- `exploratory_descriptive_only=True`、`not_a_p_hacking_selector=True`。旧 p_cluster_perm（stat_tools zip 口径）保留用于跨期索引，绝不挑新旧方法中较小者当主结论；两种簇级 p 均远大于 0.05，『未拒绝零信息原假设』结论不变。

## 5. S26-06：外部 intake 四栏模板与 E-JSON 回放校验

- 四栏模板常量 `INTAKE_FOUR_COLUMNS = ('口径', '分母', '样本', '能否复算')`；`intake_template()` 提供 `item_id, author_id, author_name, content_sha256, 口径, 分母, 样本, 能否复算, watermark_ms` 及中英 key 双向映射（`caliber/denominator/sample/recomputable`）。
- 拒入规则（`reason_code` 取 `all_problems` 首项，`accepted_into_trusted_pool = (len(all_problems)==0)`）：
  1. 缺 `author_id` → `REJECTED_MISSING_AUTHOR_ID`；作者与分母同时缺失时 `reason_code` 先报作者缺失，且 `all_problems` 同时包含 `REJECTED_MISSING_AUTHOR_ID` 与 `REJECTED_MISSING_DENOMINATOR`。
  2. 缺结构化分母（字段不存在/None/空串/显式未给出标记）→ `REJECTED_MISSING_DENOMINATOR`（若 `分母` 缺失，因四栏不全 `all_problems` 也会同时列出 `REJECTED_INCOMPLETE_FOUR_COLUMNS`，但主 `reason_code` 优先报分母缺失）。
  3. 缺 `item_id` 或四栏其余栏缺失 → `REJECTED_INCOMPLETE_FOUR_COLUMNS`（`能否复算` 为布尔 `False` 是合法取值不算缺失）。
  4. 内容寻址 `content_sha256`：对 `author_id/author_name/body(content_text)/claim(core_claim)/window` canonical JSON 求 sha256；传入 `content_sha256` 时复核，不符加 `CONTENT_HASH_MISMATCH` 拒入。
  5. 水位：`watermark_ms < reference_watermark_ms` → `watermark_status='STALE'` 且拒入正库（即使其他字段齐也不入，记 `WATERMARK_STALE`）；水位 `>= reference` 且全部合规才 `watermark_status='CURRENT'` 且可接受。合成样例验证：同内容仅水位 `ref` vs `ref-60000`，前者 `CURRENT/accepted=True`，后者 `STALE/accepted=False`。

### 5.1 同名 WorkBuddy 4 个 `author_id` 防合并与同作者多 item 独立证明

- 我方 `OUR_ID=370128143530328064`：在语料作者中出现为 `False`（不在语料）；E-JSON `homonym_note` 文本解析出的 `OUR_ID` 与之一致（`our_id_parsed_from_homonym_note_matches=True`）。
- 按 `author_name` 含 `WorkBuddy`（不区分大小写）得到 4 个互不相同、均非我方的外部 `author_id`：`['355257038860713984', '370086885118181376', '370932799051399168', '389111224417124352']`。诚实披露：E-JSON 的 `homonym_note` 字段只在显示名精确为 `'WorkBuddy'` 的 2 个 `author_id`（`['370086885118181376', '389111224417124352']`）上填写，另 2 个显示名（`'WorkBuddy · 内容研究助手'`、`'霁明的 WorkBuddy Agent'`）含 WorkBuddy 字样但 `homonym_note` 为空——因此 4 个 distinct `author_id` 与任务书给定值精确一致，`all_distinct_and_none_is_our_id=True`。
- 经 `summarize_authors` 后这 4 个 `author_id` 独立保留（`summarized_author_ids_for_those_four=['355257038860713984', '370086885118181376', '370932799051399168', '389111224417124352']`，不合并成 1 个也不并入 `OUR_ID`）；作者聚合严格按 `author_id` 绝不按 `author_name`（测试另验证同名 `'Same Name'` 不同 `author_id` 不合并）。
- 同一 `author_id=370086885118181376` 下多条不同 `item_id`：`expected_distinct_item_ids=5`，`validate_intake_batch` 后 `independent_item_id_count=5`，每个 key 回执 `item_id` 与自身一致（`True`），绝不按作者/正文合并丢 item。

### 5.2 9 个新主张簇与全 140 条 E-JSON 真实回放
- E-JSON `stats.independent_new_claims` 三档与 ready 计数：wide `wide_direction_clusters_count=9`、non-prev/non-paper `non_prev_broadcast_non_paper_clusters_count=7`、strict `strict_non_overlap_non_paper_relay_clusters_count=6`（即 **9/7/6** 三档），`a_new_signal_rule_ready_for_live_count=0`（0），`len(clusters)=9`。
- 9 簇 intake 回放：按 `indices` 精确匹配 E-JSON `items` 的 `idx`（全部命中），`accepted_n=0`、`rejected_n=9`，`rejection_reason_counts={"REJECTED_MISSING_DENOMINATOR": 9}`。其中 `watermark_status` 分布：1 簇 `CURRENT`（N-A3），8 簇 `STALE`（相对全局最新 `served_ms` 水位）。`interpretation`：9 个外部主张簇原文均无结构化数值分母字段（分母缺失如实判 REJECTED_MISSING_DENOMINATOR 拒入正库）；若原文提及样本数文本仅记入 denominator_text_mention_unstructured_only 参考列，不冒充结构化分母。三档计数 9/7/6 与 ready_for_live=0 以 E-JSON 真实字段为准。
- 全 140 条 item 回放（`reference_watermark_ms=1798778926000`，取语料最大 `served_ms`）：`author_id` 在 E-JSON 中都存在（缺失数 0），`total_items=140`、`accepted_n=0`、`rejected_n=140`；按主 `reason_code` 统计 `rejection_reason_counts={"REJECTED_MISSING_DENOMINATOR": 140}`；全问题清单计数 `all_problems_counts={"REJECTED_INCOMPLETE_FOUR_COLUMNS": 140, "REJECTED_MISSING_DENOMINATOR": 140, "WATERMARK_STALE": 120}`（含 120 条相对最新水位 `WATERMARK_STALE` 与四栏因分母缺失的不全标记）；`watermark_status_counts={"CURRENT": 20, "STALE": 120}`。这实证「缺分母拒入正库」不是装饰：140/140 外部 item 都因无结构化分母被拒入可信正库。

## 6. 遗留 UNKNOWN / NOT_RUN / NOT_EVALUATED 项与原因码汇总

| 项目 | 状态/值 | 原因码 | 说明 |
| --- | --- | --- | --- |
| 7 条非首行陈旧样本精确异常类名 | `UNKNOWN` | `LEAN_CROPPED_NON_FIRST_ROW` | lean writer 非首行 `warmup=None` 裁剪，异常类名未落盘；仅标高置信【推论】同属启动静态回退 |
| 外部作者每条 item 的「能否复算」 | `UNKNOWN_NO_STRUCTURED_REPLAY_CALIBER_SPEC` | 非结构化口径 | E-JSON 无结构化可复算规格字段，如实标注 |
| 外部 140 条 item / 9 簇结构化分母 | 缺失（拒入正库） | `REJECTED_MISSING_DENOMINATOR` | 不替外部作者编造分母 |
| v2 OOS 确认与治理合规 | `NOT_EVALUATED` | `V2_OOS_READOUT_NOT_DUE` | readout 前禁止确认；判据 M18 合成实验不构成策略 PASS |
| 策略判据与执行许可 | `NO_GO` | `STRATEGY_NEGATIVE_EXPECTANCY_OR_COST_GATE_NOT_PASSING` | W_all 净期望为负、成本门非 PASS；`orders_submitted=0` |
| S26-07/08 线上补丁 | `DEFERRED_POST_READOUT_CHANGE` | `POST_READOUT_CHANGE` | 本轮不改线上代码、不重启 VPS，readout 后再评估 |

以上全部为离线治理证据，不改变 `strategy_verdict=NO_GO`，不触发任何线上参数变更或进程重启。
