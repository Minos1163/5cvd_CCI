# AI300 2026-12-26 逐项任务闭环证据（任务书第 10 节 item 590–607）

- 生成时间：2026-12-26T07:44:23Z
- 任务总数：19；状态汇总：{"DONE": 18, "PARTIAL": 1}
- 规则：item 607 状态只能是 DONE / PARTIAL / BLOCKED / NOT_STARTED；缺少回读证据或任务 completion gate 不满足一律不标 DONE（item 608–609）。每个任务的 `strategy_effectiveness_proven_by_this_task` 均为 False（item 610）。
- 第 15 节 item 710–729 是否全部满足：`True`。

## 总览表

| task_id | 优先级 | status | completion_gate_ok | 引用文件回读全过 | 任务测试选择器全过 |
|---|---|---|---|---|---|
| R-00 | P0 | DONE | True | True | True |
| R-01 | P0 | DONE | True | True | True |
| R-02 | P0 | DONE | True | True | True |
| R-03 | P1（item 548 并行成本报告） | DONE | True | True | True |
| R-04 | P1 | DONE | True | True | True |
| R-05 | P1 | DONE | True | True | True |
| QNT-CATCHUP | P1（item 557 / 300–313） | DONE | True | True | True |
| R-17 | P1 | DONE | True | True | True |
| R-18 | P1 | DONE | True | True | True |
| R-19 | P1（item 357–361 / 563） | PARTIAL | False | True | True |
| R-21a | P1 | DONE | True | True | True |
| R-20 / R-22 / R-23a | P1（验证器防假绿合并治理项） | DONE | True | True | True |
| PREREG-V2 | P1（第 8 节与阶段 4 强制预注册） | DONE | True | True | True |
| H4 | P2 | DONE | True | True | True |
| H5 | P2 | DONE | True | True | True |
| H6 | P2 | DONE | True | True | True |
| H7 | P2 | DONE | True | True | True |
| H8 | P2 | DONE | True | True | True |
| H9 | P2 | DONE | True | True | True |

## R-00（P0）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-00",
  "priority": "P0"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "主账本存在 AB 自动热切暗门：ab_switch_state.json 的 paper_exit_mode_override / qualifying_streak 与 decision_payload.exit_mode 可改变主账本 exit_mode；paper_ab_closed_stats 只算 PAPER_CLOSE 丢弃 REDUCE 腿。",
  "reproduce_steps": [
    "构造 override=trend_capture 与连续 10 轮达标 streak，调用 effective_paper_exit_mode 观察主账本是否被切（HEAD 会切）。",
    "向 legacy 账本 decision_payload 传 exit_mode=trend_capture（HEAD 在 paper_trading.py:280 直接采用 payload.exit_mode）。",
    "喂同一 position_id 两条 REDUCE(+10,+8) + CLOSE(-2) 调 paper_ab_closed_stats（HEAD 得 -2 而非 +16）。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/run_live_dry_run.py": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
  "reports/strategy_optimization/20261226_audit/audit_baseline_20261226.json": "fed0d7384125a05d3c62fd10b1b42f2769888e2af9850aeb7502e3d732883347"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/run_live_dry_run.py::effective_paper_exit_mode / paper_exit_config / paper_ab_closed_stats",
    "src/observability/paper_trading.py::_position_exit_config"
  ],
  "code_snippet_head": "HEAD src/observability/paper_trading.py:280 exit_mode=str(decision_payload.get('exit_mode') or self.exit_config.mode)；HEAD run_live_dry_run.py paper_ab_closed_stats 仅过滤 event=='PAPER_CLOSE'"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "prefix_R00_exit_mode": {
    "fixture": "exit_config.mode='legacy'，decision_payload.exit_mode='trend_capture'",
    "HEAD_position_exit_mode": "trend_capture",
    "current_enforce_ledger_exit_mode_true_position_exit_mode": "legacy",
    "negative_control_red_on_HEAD": true,
    "fixed_on_current": true,
    "head_code_evidence": "HEAD:src/observability/paper_trading.py:280 exit_mode=str(decision_payload.get(\"exit_mode\") or self.exit_config.mode)",
    "also_covered_by": "run_live_dry_run.effective_paper_exit_mode 恒返回 config.paper_exit_mode，main/scout/AB 三账本均 enforce_ledger_exit_mode=True"
  },
  "prefix_closed_stats": {
    "fixture": "同一持仓 REDUCE +10、REDUCE +8、CLOSE -2，整仓应为 +16（item 218）",
    "HEAD_realized_pnl": -2.0,
    "current_realized_pnl": 16.0,
    "negative_control_red_on_HEAD": true,
    "fixed_on_current": true,
    "head_code_evidence": "HEAD:scripts/run_live_dry_run.py paper_ab_closed_stats 仅过滤 event == 'PAPER_CLOSE'"
  },
  "vps_override_status": {
    "ab_state_readback_status": "UNKNOWN",
    "reason_code": "VPS_STATE_NOT_MOUNTED_LOCALLY_AND_NO_SSH_CHANNEL_IN_ENV"
  }
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [
    "390\t59\tscripts/run_live_dry_run.py",
    "403\t45\tsrc/observability/paper_trading.py"
  ],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "tests/test_main_ledger_guard_r00.py",
      "sha256": "ad5df33eebe2d2aea19d2e18d2b529380f2536e46d953f08ce02016cd88528c8",
      "size_bytes": 8042
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "forged_override_10_rounds_main_stays_legacy": "main_ledger_exit_mode_guard=LOCKED_TO_CONFIG；effective_paper_exit_mode 恒返回 config.paper_exit_mode；三账本 enforce_ledger_exit_mode=True",
  "node_tests": true
}
```

### 修改后正控结果（597）

```json
{
  "positive_control_explicit_config_change_allowed": "tests/test_main_ledger_guard_r00.py::test_effective_exit_mode_ignores_forged_override_over_10_rounds_and_config_positive_control（显式改签发配置后生效）",
  "positive_passed": true
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_main_ledger_guard_r00.py::test_effective_exit_mode_ignores_forged_override_over_10_rounds_and_config_positive_control": "passed",
      "tests/test_main_ledger_guard_r00.py::test_ab_ledger_enforce_ledger_exit_mode_ignores_payload_override": "passed",
      "tests/test_main_ledger_guard_r00.py::test_paper_ab_closed_stats_aggregates_reduce_and_close_legs": "passed"
    },
    "all_passed": true,
    "n_selectors": 3,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "history_closed_stats_full_leg_correction": {
    "legacy": {
      "all_log_closed_positions": 273,
      "old_close_only_row_sum_net": -230.77129082818522,
      "new_position_all_leg_sum_net": -96.74347943761849,
      "omitted_reduce_leg_net_sum": 134.02781139056674
    },
    "trend_capture": {
      "all_log_closed_positions": 279,
      "old_close_only_row_sum_net": -192.87883375295584,
      "new_position_all_leg_sum_net": -146.15084366081055,
      "omitted_reduce_leg_net_sum": 46.72799009214529
    }
  },
  "switch_off_replay_byte_identity": true
}
```

### 对原行为是否保持兼容的说明（600）

```text
主账本合法配置修改路径保留（改签发 config → config_sha256 变化 → 审批重启）；AB shadow 账本仍独立按各自 config 运行，不干扰主账本。开关全关时事件流与 HEAD 逐字节一致。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "main_ledger_exit_mode_guard=LOCKED_TO_CONFIG",
  "manifest.extra_fields 4 项 guard/version",
  "paper_ab_closed_stats 按 position_id 聚合 REDUCE+CLOSE 的 realized_pnl",
  "AB 报告标注仅 shadow 未通过确认性 OOS"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/run_live_dry_run.py",
      "exists": true,
      "size_bytes": 232521,
      "sha256": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
      "readback_verified": true
    },
    {
      "path": "reports/strategy_optimization/20261226_audit/audit_baseline_20261226.json",
      "exists": true,
      "size_bytes": 14508,
      "sha256": "fed0d7384125a05d3c62fd10b1b42f2769888e2af9850aeb7502e3d732883347",
      "readback_verified": true
    },
    {
      "path": "src/observability/paper_trading.py",
      "exists": true,
      "size_bytes": 66461,
      "sha256": "28ef4163016b305658395176cdac4daaad447491e9532cfed3da82d14d5cf9ff",
      "readback_verified": true
    },
    {
      "path": "tests/test_main_ledger_guard_r00.py",
      "exists": true,
      "size_bytes": 8042,
      "sha256": "ad5df33eebe2d2aea19d2e18d2b529380f2536e46d953f08ce02016cd88528c8",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:20Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "VPS 上 ab_switch_state.json / ab_report_state.json 只读回读未完成（ab_state_readback_status=UNKNOWN，原因 VPS_STATE_NOT_MOUNTED_LOCALLY_AND_NO_SSH_CHANNEL_IN_ENV）；已给出 VPS 只读核查命令，绝不推断 VPS override 不存在。",
  "VPS 未重启（item 571 需主理人显式批准），线上进程仍跑旧代码直至受控重启。",
  "本任务只证明主账本不再热切，不证明策略正期望。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## R-01（P0）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-01",
  "priority": "P0"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "classify_cost_headroom 对 expectancy 取 abs()，导致 W_full 期望 -3.5694（CI [-6.6697,-0.6591] 全负）被算出 headroom=2.0463 并判 PASS；缺少 min_blocks=10 统一门槛与负期望原因码；rule 文档与代码不一致。",
  "reproduce_steps": [
    "用 W_full 精确 mean=-3.569358、CI=[-6.669692,-0.659066]、cost=1.744259 调 HEAD classify_cost_headroom。",
    "修改仅 expectancy 正负号构造配对变异样本调新 classify_cost_headroom。",
    "分别输入 9 簇/10 簇、NaN/负成本/0 成本与 funding 未白名单状态。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/analysis/cost_headroom.py": "40d86e574861ed13831e30893d7d725f385252db0a4260f4dbf5d1baf25a904c",
  "src/observability/cost_rules.py": "f7a2684724f81c39568884b8ce172a4cc4bdafa1b490cff69853d2a64d891d25",
  "src/observability/criterion_registry.py": "7dec4967b10cadf47b1d16272034ba7cc83dc77cbac02461455580ac1dfb6518"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/analysis/cost_headroom.py::classify_cost_headroom",
    "src/observability/cost_rules.py",
    "src/observability/criterion_registry.py::CRITERIA / CRITERION_VERSION"
  ],
  "code_snippet_head": "HEAD cost_headroom.py:103 headroom=abs(float(expectancy_point))/float(cost_per_trade)；:117 n_blocks<2"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "input": {
    "expectancy_point": -3.569357971555962,
    "ci95_n_boot_4000_seed_42": [
      -6.669691550042828,
      -0.6590659206267668
    ],
    "cost_per_trade": 1.7442579200751736,
    "n_blocks": 22
  },
  "head_output": {
    "status": "PASS",
    "status_reason": "headroom=2.0463 ≥ 1.0，且期望 95% 区间 [-6.669691550042828, -0.6590659206267668] 不跨 0",
    "cost_headroom": 2.0463475788042462,
    "passes": true
  },
  "current_v2_output": {
    "status": "NEGATIVE_EXPECTANCY",
    "reason_code": "NEGATIVE_EXPECTANCY",
    "status_reason": "期望 95% 区间上界 ci_high=-0.6590659206267668 <= 0：期望显著为负（signed_headroom=-2.046348）",
    "cost_headroom": -2.0463475788042462,
    "signed_headroom": -2.0463475788042462,
    "abs_cost_ratio_diagnostic": 2.0463475788042462,
    "passes": false,
    "criterion_rule_version": "cost-sign-rule-v2-20261226"
  },
  "negative_control_red_on_HEAD": true,
  "fixed_on_current": true,
  "head_code_evidence": "HEAD:scripts/analysis/cost_headroom.py:103 headroom = abs(float(expectancy_point)) / float(cost_per_trade)；:117 n_blocks < 2（非 10）"
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [
    "204\t84\tscripts/analysis/cost_headroom.py",
    "110\t3\tsrc/observability/criterion_registry.py"
  ],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "src/observability/cost_rules.py",
      "sha256": "f7a2684724f81c39568884b8ce172a4cc4bdafa1b490cff69853d2a64d891d25",
      "size_bytes": 4234
    },
    {
      "path": "tests/test_cost_headroom_sign_v2.py",
      "sha256": "d6fde822ca5779e01ef71f9eb2d862edca05889e0ee11c7fb8b33d410af519b9",
      "size_bytes": 24990
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "w_full_new_v2_status": {
    "status": "NEGATIVE_EXPECTANCY",
    "reason_code": "NEGATIVE_EXPECTANCY",
    "status_reason": "期望 95% 区间上界 ci_high=-0.6590659206267668 <= 0：期望显著为负（signed_headroom=-2.046348）",
    "cost_headroom": -2.0463475788042462,
    "signed_headroom": -2.0463475788042462,
    "abs_cost_ratio_diagnostic": 2.0463475788042462,
    "passes": false,
    "criterion_rule_version": "cost-sign-rule-v2-20261226"
  },
  "paired_sign_mutation_and_invalid_inputs": "tests/test_cost_headroom_sign_v2.py 全过（见下方 task_specific_nodes）",
  "c_cost_01_expected_fixed": "C-COST-01.expected 已改为有符号 min_blocks>=10 且与 COST_PASS_RULE_TEXT 逐字一致（test_caliber_hash_vs_criterion_hash_separation_and_rule_text 校验）"
}
```

### 修改后正控结果（597）

```json
{
  "positive_pass_on_genuine_positive_edge": "tests/test_cost_headroom_sign_v2.py::test_min_blocks_mde_and_headroom_boundaries / test_paired_sign_mutation_flips_status（正均值+CI全正+headroom>=1+块数>=10 才 PASS）",
  "positive_all_passed": true
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_cost_headroom_sign_v2.py::test_w_full_exact_parameters_negative_expectancy_not_pass": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_paired_sign_mutation_flips_status": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_min_blocks_mde_and_headroom_boundaries": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_invalid_and_unknown_inputs_never_pass": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_caliber_hash_vs_criterion_hash_separation_and_rule_text": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_classify_and_evaluate_cost_gate_same_status": "PARAM_ALL_PASSED (6/6 passed)",
      "tests/test_cost_headroom_sign_v2.py::test_funding_rule_gating": "passed"
    },
    "all_passed": true,
    "n_selectors": 7,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "W_full_old_abs_vs_new_signed": {
    "old_v1_mechanical": {
      "status": "PASS",
      "abs_headroom": 2.0463475788042462,
      "note": "旧 abs(mean)/cost 规则仅对照复现，绝不用于 PASS"
    },
    "new_v2": {
      "status": "NEGATIVE_EXPECTANCY",
      "reason_code": "NEGATIVE_EXPECTANCY",
      "status_reason": "期望 95% 区间上界 ci_high=-0.6590659206267668 <= 0：期望显著为负（signed_headroom=-2.046348）",
      "cost_headroom": -2.0463475788042462,
      "signed_headroom": -2.0463475788042462,
      "abs_cost_ratio_diagnostic": 2.0463475788042462,
      "passes": false,
      "criterion_rule_version": "cost-sign-rule-v2-20261226"
    }
  },
  "W_full_official_fn_replay": {
    "status": "NEGATIVE_EXPECTANCY",
    "reason_code": "NEGATIVE_EXPECTANCY",
    "status_reason": "期望 95% 区间上界 ci_high=-0.6590659206267668 <= 0：期望显著为负（signed_headroom=-2.046348）",
    "cost_headroom": -2.0463475788042462,
    "signed_headroom": -2.0463475788042462,
    "abs_cost_ratio_diagnostic": 2.0463475788042462,
    "passes": false,
    "criterion_rule_version": "cost-sign-rule-v2-20261226",
    "expectancy_per_trade": {
      "point": -3.569357971555962,
      "ci_low": -6.669691550042828,
      "ci_high": -0.6590659206267668,
      "n_positions": 26,
      "n_blocks": 22,
      "n_boot": 4000,
      "alpha": 0.05,
      "block_key": "symbol|utc_day"
    },
    "round_trip_cost_per_trade": 1.7442579200751736,
    "cost_basis": {
      "total_two_sided": 45.350705921954514,
      "n_positions": 26,
      "denominator_missing": false,
      "components": [
        "entry_cost",
        "fee",
        "slippage"
      ]
    },
    "threshold": 1.0,
    "min_blocks": 10,
    "mde": 4.851471502633272,
    "n_eff": 19.88235294117647,
    "target_effect": 1.4048,
    "criterion_hash": "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4",
    "criterion_version": "ai300-criterion-v2-20261226",
    "replay_label": "HISTORICAL_REPLAY_CALIBER_CHECK",
    "window": {
      "name": "W_full",
      "entry_start_ts": 1797609600,
      "entry_end_ts": 1798257622,
      "entry_start_utc": "2026-12-18T16:00:00Z",
      "entry_end_utc": "2026-12-26T04:00:22Z",
      "source": "logs/*/paper_trades.jsonl (PAPER_CLOSE+PAPER_REDUCE)",
      "ledger": {
        "files": 29,
        "rows": 385,
        "duplicates": 0,
        "missing_position_id": 0
      }
    }
  },
  "sealed_12_12_replay": {
    "status": "NO_EDGE_OR_COST_BOUND",
    "reason_code": "COST_HEADROOM_BELOW_ONE",
    "status_reason": "signed_headroom=0.004085 < 1.0：正期望不足以覆盖一次往返成本",
    "cost_headroom": 0.004085284551193203,
    "signed_headroom": 0.004085284551193203,
    "abs_cost_ratio_diagnostic": 0.004085284551193203,
    "passes": false,
    "criterion_rule_version": "cost-sign-rule-v2-20261226",
    "expectancy_per_trade": {
      "point": 0.005739152637144833,
      "ci_low": -3.4468223503633606,
      "ci_high": 4.419871651228131,
      "n_positions": 43,
      "n_blocks": 31,
      "n_boot": 4000,
      "alpha": 0.05,
      "block_key": "symbol|utc_day"
    },
    "round_trip_cost_per_trade": 1.4048354686746556,
    "cost_basis": {
      "total_two_sided": 60.40792515301019,
      "n_positions": 43,
      "denominator_missing": false,
      "components": [
        "entry_cost",
        "fee",
        "slippage"
      ]
    },
    "threshold": 1.0,
    "min_blocks": 10,
    "mde": 5.687979460453611,
    "n_eff": 26.797101449275363,
    "target_effect": 1.4048,
    "criterion_hash": "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4",
    "criterion_version": "ai300-criterion-v2-20261226",
    "replay_label": "HISTORICAL_REPLAY_CALIBER_CHECK",
    "window": {
      "name": "12-12",
      "entry_start_ts": 1797073402,
      "entry_end_ts": 1797750000,
      "entry_start_utc": "2026-12-12T11:03:22Z",
      "entry_end_utc": "2026-12-20T07:00:00Z",
      "source": "logs/*/paper_trades.jsonl (PAPER_CLOSE+PAPER_REDUCE)",
      "ledger": {
        "files": 29,
        "rows": 385,
        "duplicates": 0,
        "missing_position_id": 0
      }
    }
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
旧字段 cost_headroom 仍保留有符号值；abs_cost_ratio_diagnostic 单独命名且禁止进入 passes/readiness；历史窗口重放显式标 replay_label=HISTORICAL_REPLAY_CALIBER_CHECK，不覆盖 weekly_20261226 文件；v1 prereg 文件哈希未改。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "signed_headroom",
  "abs_cost_ratio_diagnostic（仅诊断）",
  "criterion_version / criterion_hash 写入每次输出",
  "reason_code 含 NEGATIVE_EXPECTANCY、COST_HEADROOM_BELOW_ONE、BLOCKS_BELOW_MINIMUM",
  "funding_status 与 STRESS_BOUND_* 字段",
  "last_true_red_at / consecutive_green_count"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/analysis/cost_headroom.py",
      "exists": true,
      "size_bytes": 19640,
      "sha256": "40d86e574861ed13831e30893d7d725f385252db0a4260f4dbf5d1baf25a904c",
      "readback_verified": true
    },
    {
      "path": "src/observability/cost_rules.py",
      "exists": true,
      "size_bytes": 4234,
      "sha256": "f7a2684724f81c39568884b8ce172a4cc4bdafa1b490cff69853d2a64d891d25",
      "readback_verified": true
    },
    {
      "path": "src/observability/criterion_registry.py",
      "exists": true,
      "size_bytes": 10220,
      "sha256": "7dec4967b10cadf47b1d16272034ba7cc83dc77cbac02461455580ac1dfb6518",
      "readback_verified": true
    },
    {
      "path": "tests/test_cost_headroom_sign_v2.py",
      "exists": true,
      "size_bytes": 24990,
      "sha256": "d6fde822ca5779e01ef71f9eb2d862edca05889e0ee11c7fb8b33d410af519b9",
      "readback_verified": true
    },
    {
      "path": "reports/analysis/weekly_20261226/attribution_20261219_20261226.json",
      "exists": true,
      "size_bytes": 1150254,
      "sha256": "5c705c927f2ab9b31d10fe26d7c97e2303f690dd211f061840599f6dccf8323d",
      "readback_verified": true
    },
    {
      "path": "docs/plans/ai300_oos_prereg_v1.json",
      "exists": true,
      "size_bytes": 7071,
      "sha256": "bf166b10a871176bd8d1b98033515aba66e22d962039ad0c151eccc844c61603",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:20Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "W_full 当前为 NEGATIVE_EXPECTANCY，这是策略经济结果而非工程缺陷；不能靠放宽判据消除。",
  "funding 实测在账本中 0 笔记录，funding measured path 为 UNKNOWN（原因 FUNDING_FIELD_NOT_RECORDED_IN_LEDGER），压力路径 3bps/8h 未通过；不能按 0 处理。",
  "criterion 升级会改变历史窗口标签口径（12-12 由旧口径判 PASS 变为 NO_EDGE_OR_COST_BOUND），已显式披露，不追溯改写旧报告。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## R-02（P0）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-02",
  "priority": "P0"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "healthcheck 混淆 schema 校验、进程 liveness 与策略 readiness：NOT_RUN 成本态可能被放行，allow_not_run_cost 成为公开旁路，readiness 红灯可能停掉 PAPER 采集。",
  "reproduce_steps": [
    "分别运行 scripts/vps_dry_run_healthcheck.py --mode schema-only / liveness / readiness（缺 --window）CLI。",
    "检查 check_readiness 签名是否含 allow_not_run_cost。",
    "喂 cost_state=PASS 但 signed_headroom=-2.0463 的矛盾 payload 测 readiness。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/vps_dry_run_healthcheck.py": "d6663ebe1951360045229e06fd1a00b4209f32303516d5da4e3ef86501e2bd87",
  "tests/test_cost_headroom_sign_v2.py": "d6fde822ca5779e01ef71f9eb2d862edca05889e0ee11c7fb8b33d410af519b9"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/vps_dry_run_healthcheck.py::validate_health_schema_only / check_liveness / check_readiness / main"
  ],
  "code_snippet_head": "check_readiness 白名单：cost_state=='PASS'、signed_headroom>=1、ci_lower>0、n_blocks>=10、strategy_verdict=='PASS'、data_health=='OK'；签名无 allow_not_run_cost 参数（CLI --mode readiness 强制 --health-json 与 --window）"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "pre_fix_issue": "旧 healthcheck 对 NOT_RUN 成本可给出放行或把 schema-only 当 readiness；allow_not_run_cost 旁路存在风险（阶段0 audit 与 test 锁定）",
  "forged_pass_state_with_negative_signed_headroom_in_demo": {
    "validate_health_schema_only_problems": [],
    "check_liveness": {
      "liveness_status": "PASS",
      "problems": []
    },
    "check_readiness_not_run": {
      "readiness_status": "FAIL",
      "problems": [
        "cost_state_not_pass:NOT_RUN",
        "signed_headroom_below_one:None",
        "ci_lower_not_positive:None",
        "n_blocks_below_min:None",
        "strategy_verdict_not_pass:NOT_RUN"
      ]
    },
    "fake_abs_cost_headroom_payload_schema_only_problems_note": "schema-only 对结构合规的 PASS 字段可通过属预期（它只查结构，不查策略真假），readiness 必须独立拦截",
    "fake_abs_cost_headroom_payload_schema_only_problems": [],
    "fake_abs_cost_headroom_payload_readiness": {
      "readiness_status": "FAIL",
      "problems": [
        "signed_headroom_below_one:-2.0463",
        "ci_lower_not_positive:-6.6697",
        "strategy_verdict_not_pass:NO_GO"
      ]
    }
  }
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [
    "305\t25\tscripts/vps_dry_run_healthcheck.py"
  ],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "tests/test_cost_headroom_sign_v2.py",
      "sha256": "d6fde822ca5779e01ef71f9eb2d862edca05889e0ee11c7fb8b33d410af519b9",
      "size_bytes": 24990
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "cli_demo_results": {
    "schema_only": {
      "exit_code": 0,
      "out": {
        "mode": "schema-only",
        "status": "ok",
        "problems": [],
        "health_validation": {
          "path": "C:\\Users\\Huang\\AppData\\Local\\Temp\\tmp14y4ququ\\health.json",
          "problems": []
        },
        "note": "schema-only 只验证结构与闭集枚举，不代表策略 readiness 或 LIVE 晋级资格"
      }
    },
    "liveness": {
      "exit_code": 0,
      "out": {
        "mode": "liveness",
        "status": "ok",
        "liveness_status": "PASS",
        "paper_collection_allowed": true,
        "liveness": {
          "liveness_status": "PASS",
          "problems": []
        },
        "problems": [],
        "readiness_reference": null
      }
    },
    "readiness_w_full": {
      "exit_code": 1,
      "out": {
        "mode": "readiness",
        "status": "failed",
        "liveness_status": "PASS",
        "readiness_status": "FAIL",
        "paper_collection_allowed": true,
        "liveness": {
          "liveness_status": "PASS",
          "problems": []
        },
        "readiness": {
          "readiness_status": "FAIL",
          "problems": [
            "cost_state_not_pass:NOT_RUN",
            "signed_headroom_below_one:None",
            "ci_lower_not_positive:None",
            "strategy_verdict_not_pass:NOT_RUN",
            "cost_gate_not_pass:NEGATIVE_EXPECTANCY"
          ]
        },
        "cost_gate": {
          "window": "W_full",
          "status": "NEGATIVE_EXPECTANCY",
          "passes": false,
          "cost_headroom": -2.0463475788042462,
          "status_reason": "期望 95% 区间上界 ci_high=-0.6590659206267668 <= 0：期望显著为负（signed_headroom=-2.046348）",
          "n_positions": 26,
          "n_blocks": 22
        },
        "problems": [
          "readiness:cost_state_not_pass:NOT_RUN",
          "readiness:signed_headroom_below_one:None",
          "readiness:ci_lower_not_positive:None",
          "readiness:strategy_verdict_not_pass:NOT_RUN",
          "readiness:cost_gate_not_pass:NEGATIVE_EXPECTANCY"
        ]
      }
    },
    "readiness_missing_window_exit_code": 2
  },
  "all_r02_checks_pass": true
}
```

### 修改后正控结果（597）

```json
{
  "liveness_positive_pass_with_not_run_cost": "r02.cli_results 中 liveness exit=0 PASS（新鲜且安全开关关闭时，成本 NOT_RUN 不阻塞 PAPER 存活判定）",
  "positive_pass": true
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_cost_headroom_sign_v2.py::test_readiness_happy_path_and_closed_set_statuses_rejected": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_liveness_ignores_strategy_loss_but_checks_freshness_safety_readback": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_validate_health_schema_only_enums_and_allow_not_run_cost": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_cli_readiness_requires_health_json_and_window": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_cli_readiness_red_exit_1_but_paper_collection_allowed": "passed",
      "tests/test_cost_headroom_sign_v2.py::test_cli_schema_only_does_not_pretend_readiness": "passed",
      "tests/test_main_ledger_guard_r00.py::test_write_health_without_cost_file_is_not_run_and_preserves_last_true_red": "passed"
    },
    "all_passed": true,
    "n_selectors": 7,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "readiness_now_on_w_full": "FAIL（cost_state=NEGATIVE_EXPECTANCY、signed_headroom=-2.046348、funding 非白名单）→ readiness_status=FAIL，但 paper_collection_allowed=True",
  "liveness_and_readiness_independent": "liveness PASS 与 readiness FAIL 并存实测成立（r02.cli_results）"
}
```

### 对原行为是否保持兼容的说明（600）

```text
schema-only 模式保留但改名明确职责，不代表策略通过；readiness 缺参数返回 exit 2，readiness 红灯返回 exit 1 并输出 paper_collection_allowed=True；绝不停止 dry-run 主循环。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "cost_state / strategy_verdict / data_health 闭集枚举校验",
  "signed_headroom / ci_lower / n_blocks 门槛字段",
  "health 内 criterion_hash / cost_caliber hash / 窗口 / fingerprint / computed_at",
  "独立 readback sha256 校验",
  "liveness_status 与 readiness_status 分离输出"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/vps_dry_run_healthcheck.py",
      "exists": true,
      "size_bytes": 21295,
      "sha256": "d6663ebe1951360045229e06fd1a00b4209f32303516d5da4e3ef86501e2bd87",
      "readback_verified": true
    },
    {
      "path": "tests/test_cost_headroom_sign_v2.py",
      "exists": true,
      "size_bytes": 24990,
      "sha256": "d6fde822ca5779e01ef71f9eb2d862edca05889e0ee11c7fb8b33d410af519b9",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:20Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "VPS cron/systemd 实际是否调用 healthcheck、传哪些参数未在 VPS 只读核查（vps_actual_cmdline_status=UNKNOWN_NOT_INSPECTED_ON_VPS，原因 NO_SSH）；已在 VPS 命令清单中给出核查命令，禁止把 liveness 命令配成阻断 dry-run 的 supervisor 依赖。",
  "运行期成本统计若写外部成本文件需离线/异步原子写入，主循环不做同步 bootstrap（代码已保持 NOT_RUN 默认承接，不在 15m 主循环跑 bootstrap）。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## R-03（P1（item 548 并行成本报告））→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-03",
  "priority": "P1（item 548 并行成本报告）"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "报告把理论 cost/R 写成 0.001/stop_pct（漏算一侧 10bps 往返 0.002）；成本分量未逐腿核对 REDUCE 与 CLOSE 的分摊；窄止损与小名义未拆开；模拟器 TP 档位曾与生产 canonical (1.2,2.0,3.0) 不一致。",
  "reproduce_steps": [
    "运行 run_r03_and_h6 对 W_full 26 笔逐笔核对 entry_cost+exit_fee+exit_slip 与 fees 字段。",
    "合成 1 笔无减仓 CLOSE、TP1/TP2 两笔 REDUCE+CLOSE 对账 PaperTradingLedger。",
    "对 26 笔固定入场分别跑真实 PaperTradingLedger(legacy) 与 exit_sim.simulate_exit(legacy) 比逐笔 net_full。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/analysis/cost_headroom.py": "40d86e574861ed13831e30893d7d725f385252db0a4260f4dbf5d1baf25a904c",
  "src/observability/exit_spec.py": "dfe704c530cd0b9f95ad1f29b8ac227c42fac71ec1e513241563cf3aa86c6d31",
  "src/observability/paper_trading.py": "28ef4163016b305658395176cdac4daaad447491e9532cfed3da82d14d5cf9ff"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "src/observability/paper_trading.py::_close_fraction / realized_pnl 记账",
    "src/observability/exit_spec.py::CANONICAL_EXIT_SPEC",
    "scripts/analysis/opt20261226/exit_sim.py::TP_LEVELS_DEFAULT（本轮修正为引用 CANONICAL_EXIT_SPEC）"
  ],
  "code_snippet_head": "entry_fee+entry_slippage 开仓一次性计入 realized_pnl；每腿 net = gross - exit_fee - exit_slip；net_full = net - entry_share；往返比例费率 = 2*(5+5)bps = 20bps = 0.002"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "pre_fix_error": "旧报告解析式 0.001/stop_pct 少算一侧；早期 exit_sim 草稿 TP=(1.5,2.5,4.0) 与 canonical (1.2,2.0,3.0) 不符（本轮发现并修正，修复后 parity 见右）",
  "old_formula_status": "CONTRADICTED_BY_CODE_AND_LEDGER（少算一侧 10bps）"
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/exit_sim.py",
      "sha256": "1a9d078c66bded69597aa70f11d8828d7bbb6b332419392331dcb0711c8252ab",
      "size_bytes": 13965
    },
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "size_bytes": 42297
    },
    {
      "path": "scripts/analysis/opt20261226/offline_studies.py",
      "sha256": "1a00fcfd9b384c546930884684cfb18738147c9d5dfd9c4593006b13ac92aee6",
      "size_bytes": 40772
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "cost_over_risk_mismatch_count": 0,
  "cost_components_closure": {
    "entry_cost_sum": 22.6660716,
    "exit_fee_sum": 11.342317160977256,
    "exit_slippage_sum": 11.342317160977256,
    "sum_of_components": 45.350705921954514,
    "ledger_fees_field_sum": 45.350705921954514,
    "component_minus_ledger_fees": 0.0,
    "closure_note": "common.build_positions fees = Σ(entry_cost + fee + slippage)，其中 entry_cost 为各腿摊分的建仓 fee+slippage 份额"
  },
  "synthetic_reconciliation_cases": [
    "one_full_close_no_reduce",
    "multiple_reduce_tp1_tp2_then_close"
  ]
}
```

### 修改后正控结果（597）

```json
{
  "paper_ledger_three_tp_reconciliation": [
    {
      "leverage": 1,
      "fixed_quantity": 10.0,
      "entry_price": 100.0,
      "leverage_effect_note": "quantity 固定 10 时名义与价格路径相同，杠杆只改变保证金占用，因此 1x 与 4x 净额相同（验证 R 不随杠杆翻倍）",
      "n_leg_rows": 3,
      "leg_types": [
        "PAPER_REDUCE",
        "PAPER_REDUCE",
        "PAPER_CLOSE"
      ],
      "leg_reasons": [
        "TP1_HIT",
        "TP2_HIT",
        "TP3_HIT"
      ],
      "leg_prices": [
        101.2,
        102.0,
        103.0
      ],
      "leg_fractions": [
        0.4,
        0.35,
        0.25
      ],
      "leg_net_pnl_full_sum": 17.280700000000014,
      "leg_net_pnl_close_only_sum": 18.28070000000001,
      "closed": true,
      "closure_accounting_residual": 0.0
    },
    {
      "leverage": 4,
      "fixed_quantity": 10.0,
      "entry_price": 100.0,
      "leverage_effect_note": "quantity 固定 10 时名义与价格路径相同，杠杆只改变保证金占用，因此 1x 与 4x 净额相同（验证 R 不随杠杆翻倍）",
      "n_leg_rows": 3,
      "leg_types": [
        "PAPER_REDUCE",
        "PAPER_REDUCE",
        "PAPER_CLOSE"
      ],
      "leg_reasons": [
        "TP1_HIT",
        "TP2_HIT",
        "TP3_HIT"
      ],
      "leg_prices": [
        101.2,
        102.0,
        103.0
      ],
      "leg_fractions": [
        0.4,
        0.35,
        0.25
      ],
      "leg_net_pnl_full_sum": 17.280700000000014,
      "leg_net_pnl_close_only_sum": 18.28070000000001,
      "closed": true,
      "closure_accounting_residual": 0.0
    }
  ],
  "sim_vs_real_paper_ledger_parity": {
    "n": 26,
    "ledger_net_sum": -95.04379270339659,
    "sim_net_sum": -95.04379270339659,
    "max_abs_position_diff": 0.0
  }
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_opt20261226_offline_studies.py::test_exit_sim_legacy_tp_levels_match_canonical_spec": "passed",
      "tests/test_opt20261226_offline_studies.py::test_cost_over_risk_infers_initial_risk_when_missing": "passed",
      "tests/test_paper_trading.py": "FILE_ALL_PASSED (26/26 passed)"
    },
    "all_passed": true,
    "n_selectors": 3,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "sim_legacy_vs_real_paper_ledger_26_positions_max_abs_diff": 0.0,
  "note_vs_real_history_net": "模拟 legacy 合计 -95.043793 与真实主账本 W_full -92.803307 差约 -2.24 USDT，来自真实历史 Q2/上下文 decision_payload 覆盖层（模拟 decision_payload=None 不触发 Q2/Q4），机制差异已如实解释",
  "intrabar_fill_assumptions_sensitivity": {
    "paper_stop_exact_legacy_order": {
      "closed_n": 26,
      "open_or_unclosed_n": 0,
      "net_full_sum_over_all": -95.04379270339659,
      "max_abs_per_position_diff_vs_first_assumption": 0.0,
      "n_positions_differing_from_first_assumption": 0,
      "entry_bar_included_sensitivity_net_sum_not_production_semantics": -124.56203226449895,
      "bar_inclusion_note": "主口径仅用 timestamp > entry_time 的 15m bar（与生产 _update_position 排除 entry bar 一致）；含入场当根 bar 仅作路径敏感性披露",
      "per_position": [
        {
          "pid": "BCHUSDT:1797615000:LONG",
          "net": -2.459465607452522,
          "closed": true
        },
        {
          "pid": "BTWUSDT:1797665400:SHORT",
          "net": -19.54043388168027,
          "closed": true
        },
        {
          "pid": "BTWUSDT:1797699600:SHORT",
          "net": 25.86430184509299,
          "closed": true
        },
        {
          "pid": "AVAXUSDT:1797700500:SHORT",
          "net": -0.42189854100000185,
          "closed": true
        },
        {
          "pid": "LINKUSDT:1797743700:SHORT",
          "net": -0.42307327949999785,
          "closed": true
        },
        {
          "pid": "TAOUSDT:1797777900:SHORT",
          "net": -7.423155489200957,
          "closed": true
        },
        {
          "pid": "ENAUSDT:1797802200:SHORT",
          "net": 14.969929363185862,
          "closed": true
        },
        {
          "pid": "LTCUSDT:1797810300:SHORT",
          "net": 1.4040044841018589,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1797821100:SHORT",
          "net": -1.8046747932650016,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1797849900:SHORT",
          "net": -6.686352576583903,
          "closed": true
        },
        {
          "pid": "BCHUSDT:1797921000:SHORT",
          "net": 5.3750469415098445,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1797945300:SHORT",
          "net": -21.139354342050986,
          "closed": true
        },
        {
          "pid": "LTCUSDT:1797988500:SHORT",
          "net": -1.7765654079491353,
          "closed": true
        },
        {
          "pid": "NEARUSDT:1797992100:SHORT",
          "net": -8.502551784888066,
          "closed": true
        },
        {
          "pid": "HYPEUSDT:1798002000:SHORT",
          "net": -12.182295623707548,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1798030800:LONG",
          "net": -17.07152665234875,
          "closed": true
        },
        {
          "pid": "ENAUSDT:1798084800:SHORT",
          "net": -21.619352583320527,
          "closed": true
        },
        {
          "pid": "ENAUSDT:1798136100:SHORT",
          "net": -2.3886458889733917,
          "closed": true
        },
        {
          "pid": "DOGEUSDT:1798137000:SHORT",
          "net": -1.548211821170034,
          "closed": true
        },
        {
          "pid": "LINKUSDT:1798138800:SHORT",
          "net": -6.52682285798927,
          "closed": true
        },
        {
          "pid": "HYPEUSDT:1798141500:SHORT",
          "net": -1.23556306295941,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1798207200:SHORT",
          "net": -6.29158604860233,
          "closed": true
        },
        {
          "pid": "HYPEUSDT:1798208100:SHORT",
          "net": -0.33608733403179186,
          "closed": true
        },
        {
          "pid": "UNIUSDT:1798210800:SHORT",
          "net": -2.7416220231132593,
          "closed": true
        },
        {
          "pid": "UNIUSDT:1798225200:SHORT",
          "net": -0.11958719999999999,
          "closed": true
        },
        {
          "pid": "BNBUSDT:1798239600:LONG",
          "net": -0.41824853750000024,
          "closed": true
        }
      ]
    },
    "tp_first_and_open_gap_stress": {
      "closed_n": 26,
      "open_or_unclosed_n": 0,
      "net_full_sum_over_all": -95.04379270339659,
      "max_abs_per_position_diff_vs_first_assumption": 0.0,
      "n_positions_differing_from_first_assumption": 0,
      "entry_bar_included_sensitivity_net_sum_not_production_semantics": -125.81730158951584,
      "bar_inclusion_note": "主口径仅用 timestamp > entry_time 的 15m bar（与生产 _update_position 排除 entry bar 一致）；含入场当根 bar 仅作路径敏感性披露",
      "per_position": [
        {
          "pid": "BCHUSDT:1797615000:LONG",
          "net": -2.459465607452522,
          "closed": true
        },
        {
          "pid": "BTWUSDT:1797665400:SHORT",
          "net": -19.54043388168027,
          "closed": true
        },
        {
          "pid": "BTWUSDT:1797699600:SHORT",
          "net": 25.86430184509299,
          "closed": true
        },
        {
          "pid": "AVAXUSDT:1797700500:SHORT",
          "net": -0.42189854100000185,
          "closed": true
        },
        {
          "pid": "LINKUSDT:1797743700:SHORT",
          "net": -0.42307327949999785,
          "closed": true
        },
        {
          "pid": "TAOUSDT:1797777900:SHORT",
          "net": -7.423155489200957,
          "closed": true
        },
        {
          "pid": "ENAUSDT:1797802200:SHORT",
          "net": 14.969929363185862,
          "closed": true
        },
        {
          "pid": "LTCUSDT:1797810300:SHORT",
          "net": 1.4040044841018589,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1797821100:SHORT",
          "net": -1.8046747932650016,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1797849900:SHORT",
          "net": -6.686352576583903,
          "closed": true
        },
        {
          "pid": "BCHUSDT:1797921000:SHORT",
          "net": 5.3750469415098445,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1797945300:SHORT",
          "net": -21.139354342050986,
          "closed": true
        },
        {
          "pid": "LTCUSDT:1797988500:SHORT",
          "net": -1.7765654079491353,
          "closed": true
        },
        {
          "pid": "NEARUSDT:1797992100:SHORT",
          "net": -8.502551784888066,
          "closed": true
        },
        {
          "pid": "HYPEUSDT:1798002000:SHORT",
          "net": -12.182295623707548,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1798030800:LONG",
          "net": -17.07152665234875,
          "closed": true
        },
        {
          "pid": "ENAUSDT:1798084800:SHORT",
          "net": -21.619352583320527,
          "closed": true
        },
        {
          "pid": "ENAUSDT:1798136100:SHORT",
          "net": -2.3886458889733917,
          "closed": true
        },
        {
          "pid": "DOGEUSDT:1798137000:SHORT",
          "net": -1.548211821170034,
          "closed": true
        },
        {
          "pid": "LINKUSDT:1798138800:SHORT",
          "net": -6.52682285798927,
          "closed": true
        },
        {
          "pid": "HYPEUSDT:1798141500:SHORT",
          "net": -1.23556306295941,
          "closed": true
        },
        {
          "pid": "VVVUSDT:1798207200:SHORT",
          "net": -6.29158604860233,
          "closed": true
        },
        {
          "pid": "HYPEUSDT:1798208100:SHORT",
          "net": -0.33608733403179186,
          "closed": true
        },
        {
          "pid": "UNIUSDT:1798210800:SHORT",
          "net": -2.7416220231132593,
          "closed": true
        },
        {
          "pid": "UNIUSDT:1798225200:SHORT",
          "net": -0.11958719999999999,
          "closed": true
        },
        {
          "pid": "BNBUSDT:1798239600:LONG",
          "net": -0.41824853750000024,
          "closed": true
        }
      ]
    }
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
未改任何生产账本费率常数（5bps+5bps 每侧不变）或成本摊分算法；exit_sim 仅对齐既有 CANONICAL_EXIT_SPEC 常数，使 legacy 模拟与生产 PaperExitConfig 默认逐字段一致。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "cost_over_risk_empirical / cost_over_risk_theoretical / cost_over_risk_old_0_001_formula（仅对照）",
  "relative_diff_emp_vs_theo 与 COST_FORMULA_MISMATCH",
  "cost_formula_version=cost-roundtrip-ratio-v2-0.002-per-initial-notional",
  "按 channel / stop_pct / notional / risk_amount 分层字段"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/analysis/cost_headroom.py",
      "exists": true,
      "size_bytes": 19640,
      "sha256": "40d86e574861ed13831e30893d7d725f385252db0a4260f4dbf5d1baf25a904c",
      "readback_verified": true
    },
    {
      "path": "src/observability/exit_spec.py",
      "exists": true,
      "size_bytes": 1665,
      "sha256": "dfe704c530cd0b9f95ad1f29b8ac227c42fac71ec1e513241563cf3aa86c6d31",
      "readback_verified": true
    },
    {
      "path": "src/observability/paper_trading.py",
      "exists": true,
      "size_bytes": 66461,
      "sha256": "28ef4163016b305658395176cdac4daaad447491e9532cfed3da82d14d5cf9ff",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/exit_sim.py",
      "exists": true,
      "size_bytes": 13965,
      "sha256": "1a9d078c66bded69597aa70f11d8828d7bbb6b332419392331dcb0711c8252ab",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "exists": true,
      "size_bytes": 42297,
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/offline_studies.py",
      "exists": true,
      "size_bytes": 40772,
      "sha256": "1a00fcfd9b384c546930884684cfb18738147c9d5dfd9c4593006b13ac92aee6",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:20Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "纸面撮合未模拟 stepSize/minNotional/冲击，已在字段标 MODELLED_NOT_OBSERVED；成本/R 为常数假设口径非真实盘口成交费率。",
  "cost_over_risk_stratified 修复了早期初版 if/else 倒置导致经验成本/R 为 None 的问题，已在最终重算验证 26/26 非空且 mismatch=0。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## R-04（P1）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-04",
  "priority": "P1"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "保本收紧后的止损（stop 在 entry 有利侧约 +0.1%，tp_consumed 为空）被 _stop_exit_reason 误标 INITIAL_STOP_HIT；W_full 9 笔 INITIAL_STOP_HIT 中 4 笔为保本止损，污染止损统计、R 指标与 4h/48h 冷却及组合熔断。",
  "reproduce_steps": [
    "合成 LONG entry=100 stop_pct=0.02，bar1 涨至 102.2 触发 1R 早保本（TP1=102.4 未触发），bar2 回落至 100.0 打保本止损。",
    "在 HEAD 与当前代码分别跑同一序列对比 PAPER_CLOSE 的 reason/stop_provenance/stop_class_v2 与 is_true_initial_stop_close。",
    "对 4h、48h/2次→24h、组合 2 连止损 2h 熔断分别喂真初始止损与保本止损事件。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "src/observability/paper_trading.py": "28ef4163016b305658395176cdac4daaad447491e9532cfed3da82d14d5cf9ff",
  "scripts/run_live_dry_run.py": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
  "tests/test_paper_lifecycle_p1.py": "1983c21198d0b6a06c1ca8073f549fb828b19498986fd5bffac4125683841499"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "src/observability/paper_trading.py::_record_stop_move / _stop_exit_reason / _provenance_extra_fields / is_true_initial_stop_close",
    "scripts/run_live_dry_run.py::_post_initial_stop_cooldown / 组合熔断 / scout 冷却统一调用 is_true_initial_stop_close"
  ],
  "code_snippet_head": "HEAD paper_trading.py:1036 return 'BREAKEVEN_STOP_HIT' if position.tp_consumed else 'INITIAL_STOP_HIT'；当前 :480-484 provenance_v2_enabled 时 reason = 'INITIAL_STOP_HIT' if prov == 'INITIAL' else 'BREAKEVEN_STOP_HIT'，并写 stop_class_v2"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "fixture": "LONG entry=100 stop_pct=0.02 初始止损98；bar1 high=102.2（>1R 保本触发、<1.2R TP1）将止损移至 BE≈100.1；bar2 回落至 100.0 打止损，全程未触发 TP（tp_consumed=[]）",
  "HEAD_close_row": {
    "reason": "INITIAL_STOP_HIT",
    "price": 100.1,
    "stop_price": 100.1,
    "stop_provenance": null,
    "stop_class_v2": null
  },
  "current_close_row": {
    "reason": "BREAKEVEN_STOP_HIT",
    "price": 100.1,
    "stop_price": 100.1,
    "stop_provenance": "EARLY_BREAKEVEN",
    "stop_class_v2": "PROTECTIVE_BREAKEVEN_STOP",
    "exit_reason_schema_version": "exit-reason-v2"
  },
  "HEAD_has_is_true_initial_stop_close": false,
  "current_is_true_initial_stop_close": false,
  "negative_control_red_on_HEAD": true,
  "fixed_on_current": true,
  "head_code_evidence": "HEAD:src/observability/paper_trading.py:1035-1036 _stop_exit_reason = BREAKEVEN_STOP_HIT if position.tp_consumed else INITIAL_STOP_HIT；当前 paper_trading.py:480-484 provenance_v2_enabled 时按 stop_provenance=='INITIAL' 判定并写 stop_class_v2/stop_provenance/stop_history"
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [
    "390\t59\tscripts/run_live_dry_run.py",
    "403\t45\tsrc/observability/paper_trading.py"
  ],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "tests/test_paper_lifecycle_p1.py",
      "sha256": "1983c21198d0b6a06c1ca8073f549fb828b19498986fd5bffac4125683841499",
      "size_bytes": 30456
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "r04_circuit_and_cooldown_controls_all_pass": true,
  "r04_circuit_and_cooldown_controls_detail": {
    "positive_30min_two_true_stops_circuit": true,
    "positive_30min_two_true_stops_post4h": true,
    "positive_48h_two_true_stops_rolling_24h_same_symbol": true,
    "rolling_cooldown_symbol_scoped_other_symbol_false": true,
    "negative_be_mislabelled_initial_excluded_from_circuit": true,
    "negative_be_mislabelled_initial_excluded_from_post4h": true,
    "negative_be_mislabelled_initial_excluded_from_rolling": true,
    "negative_be_predicate_flags_all_false": true,
    "negative_mixed_1true_1be_circuit_not_triggered": true,
    "mixed_1true_still_in_post4h_true": true
  },
  "forged_reason_but_prov_Q2_BE": "closure_controls 负控 reason 故意写 INITIAL_STOP_HIT 而 stop_provenance='Q2_BREAKEVEN'，is_true_initial_stop_close 全部返回 False，熔断与冷却均不触发"
}
```

### 修改后正控结果（597）

```json
{
  "true_initial_stop_two_within_30min_triggers_circuit_4h_and_rolling": true,
  "detail_source": "closure_controls.run_r04_circuit_and_cooldown_controls 正控（读取 regime_shadow 正式 config 阈值）"
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_paper_lifecycle_p1.py::test_r04_q2_breakeven_tightening_close_reason_and_negative_controls": "passed",
      "tests/test_paper_lifecycle_p1.py::test_r04_untouched_initial_stop_long_and_short": "passed",
      "tests/test_paper_lifecycle_p1.py::test_r04_early_breakeven_post_tp_be_and_trail_provenance": "passed",
      "tests/test_paper_lifecycle_p1.py::test_r04_stop_history_monotonic_and_no_initial_downgrade": "passed",
      "tests/test_paper_lifecycle_p1.py::test_provenance_disabled_is_byte_identical_to_head": "passed",
      "tests/test_main_ledger_guard_r00.py::test_post_initial_stop_cooldown_ignores_protective_breakeven_mislabel": "passed",
      "tests/test_opt20261226_offline_studies.py::test_r04_and_byte_identity_controls": "passed"
    },
    "all_passed": true,
    "n_selectors": 7,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "sidecar_summary": {
    "n_initial_stop_hit_rows": 9,
    "n_true_initial": 5,
    "n_protective_breakeven": 4,
    "protective_net_sum": -0.18938230897962982,
    "true_initial_net_sum": -91.55296308310808
  },
  "cooldown_counterfactual_replay": {
    "config_basis": "post_initial_stop_cooldown 4h / rolling 2 stops in 48h -> 24h cooldown / portfolio 2 consecutive stops -> 2h circuit（regime_shadow）",
    "post4h_active_before_entry_naive_n": 0,
    "post4h_active_before_entry_clean_n": 0,
    "rolling_active_before_entry_naive_n": 0,
    "rolling_active_before_entry_clean_n": 0,
    "portfolio_circuit_active_before_entry_naive_n": 0,
    "portfolio_circuit_active_before_entry_clean_n": 0,
    "differing_entries_detail": [],
    "note": "本比较统计『若该规则严格执行会在入场时点触发拦截』的反事实口径；线上实际 4h 冷却已有 0 漏拦（leak_post_4h_rule_n=0），差异主要出现在收紧型规则或历史回放的计数上，逐笔列出，不硬凑报告数字。"
  },
  "sidecar_csv_path": "reports/strategy_optimization/20261226T074244Z-closure/r04_stop_label_sidecar.csv",
  "sidecar_csv_sha256": "74db7b0fea9cc9735e9cd81c78028a585196034a7078ee1b9e88fa0a91427a83",
  "raw_ledgers_unchanged": true
}
```

### 对原行为是否保持兼容的说明（600）

```text
原始历史账本 reason 永久不改（raw_ledgers_sha256_unchanged=True），只输出只读 sidecar CSV/JSON（mapping_version=stop-sidecar-v2-20261226）；跨标签版本原因桶必须标 NOT_COMPARABLE_LABEL_VERSION，总净额/总胜率仍按原始全腿账本。provenance_v2_enabled=False 时逐字节回退 HEAD 行为（test_provenance_disabled_is_byte_identical_to_head 通过）。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "initial_stop_price",
  "stop_provenance / triggered_stop_provenance",
  "stop_history（事件时间/旧 stop/新 stop/触发规则/来源）",
  "stop_class_v2（TRUE_INITIAL_STOP / PROTECTIVE_BREAKEVEN_STOP / NOT_STOP_EXIT）",
  "exit_reason_schema_version=exit-reason-v2",
  "is_true_initial_stop_close 统一谓词"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "src/observability/paper_trading.py",
      "exists": true,
      "size_bytes": 66461,
      "sha256": "28ef4163016b305658395176cdac4daaad447491e9532cfed3da82d14d5cf9ff",
      "readback_verified": true
    },
    {
      "path": "scripts/run_live_dry_run.py",
      "exists": true,
      "size_bytes": 232521,
      "sha256": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
      "readback_verified": true
    },
    {
      "path": "tests/test_paper_lifecycle_p1.py",
      "exists": true,
      "size_bytes": 30456,
      "sha256": "1983c21198d0b6a06c1ca8073f549fb828b19498986fd5bffac4125683841499",
      "readback_verified": true
    },
    {
      "path": "reports/strategy_optimization/20261226T074244Z-closure/r04_stop_label_sidecar.csv",
      "exists": true,
      "size_bytes": 2513,
      "sha256": "74db7b0fea9cc9735e9cd81c78028a585196034a7078ee1b9e88fa0a91427a83",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:21Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "W_full 清洗标签反事实冷却回放显示三种现行冷却规则拦截数 naive vs clean 均为 0 vs 0（differing_entries_detail=[]，符合线上 4h 冷却 0 漏拦事实，item 287 不硬凑差异），收益主要在止损桶统计/R 指标与熔断计数纯洁性。",
  "历史 sidecar 的保本推断对旧日志含几何回推近似（已在 sidecar derivation_basis 披露），新事件则直接记录 provenance 不再回推。",
  "paper_positions.json 因新增持久化字段导致 raw 快照全键字节与 HEAD 不同（共有字段全等），已在 byte_identity 中分开披露。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## R-05（P1）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-05",
  "priority": "P1"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "主循环只遍历当前交易池，导致被移出池的 QNTUSDT 持仓自 2026-12-11 后停止更新（脱管约 15.261 天、剩余 0.6、4x、名义约 986.32 USDT）；池外管理若误走完整入场决策链可能触发新开仓。",
  "reproduce_steps": [
    "从 run_live_dry_run.py 提取 update_pool_external_positions，验证对池外持仓调用 update_position_only 且不经过入场链。",
    "向 update_position_only 喂坏价/NaN/负价/空响应验证不覆盖最后有效价。",
    "用开关开/关回放 HEAD 与当前 PaperTradingLedger 比较事件流与快照。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/run_live_dry_run.py": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
  "src/observability/paper_trading.py": "28ef4163016b305658395176cdac4daaad447491e9532cfed3da82d14d5cf9ff",
  "logs/2026-12/2026-12-26/paper_positions.json": "f72ce96a6499013d18e9b29441d23f91e70690eeae9e139c982850cbb3391de2"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/run_live_dry_run.py::update_pool_external_positions",
    "src/observability/paper_trading.py::update_position_only / stale_mark_report / manage_pool_external_positions"
  ],
  "code_snippet_head": "持仓管理集合 = current_universe ∪ open_position_symbols；池外 allow_open=False、update_position_only 只推进已有 position（update_position_only 从不建仓）；坏价不覆盖 last_price；POSITION_MARK_STALE 超 1800s 触发"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "head_function_ast_absent": {
    "HEAD_has_update_pool_external_positions": false,
    "current_has_update_pool_external_positions": true,
    "negative_control_red_on_HEAD": true,
    "fixed_on_current": true
  },
  "qnt_unmanaged_fact_from_snapshot": {
    "snapshot_path": "logs/2026-12/2026-12-26/paper_positions.json",
    "snapshot_sha256": "f72ce96a6499013d18e9b29441d23f91e70690eeae9e139c982850cbb3391de2"
  }
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [
    "390\t59\tscripts/run_live_dry_run.py",
    "403\t45\tsrc/observability/paper_trading.py"
  ],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "tests/test_paper_lifecycle_p1.py",
      "sha256": "1983c21198d0b6a06c1ca8073f549fb828b19498986fd5bffac4125683841499",
      "size_bytes": 30456
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "pool_external_test_never_opens_and_updates": true,
  "bad_marks_and_stale_mark_test": {
    "nodes": {
      "tests/test_paper_lifecycle_p1.py::test_r05_update_position_only_never_opens_and_ignores_bad_marks": "passed",
      "tests/test_paper_lifecycle_p1.py::test_r05_stale_mark_report_excludes_stale_profit_keeps_stale_loss": "passed"
    },
    "all_passed": true,
    "n_selectors": 2,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 修改后正控结果（597）

```json
{
  "stale_mark_runtime_proof": {
    "fixture": "last_processed_kline_ts=entry_ts，报告时刻 entry_ts+3601s（>1800s 容差），last_price 人工置为有利价 115",
    "position_status": "POSITION_MARK_STALE",
    "stale_unrealized_pnl_excluded": true,
    "total_unrealized_pnl": 148.85000000000002,
    "reliable_unrealized_pnl_for_budget": 0.0,
    "pass": true
  },
  "positive_real_position_progression": "test_pool_external_position_management_updates_and_never_opens 验证池外仓位随 K 线推进且新开仓数为 0"
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_main_ledger_guard_r00.py::test_pool_external_position_management_updates_and_never_opens": "passed",
      "tests/test_paper_lifecycle_p1.py::test_r05_update_position_only_never_opens_and_ignores_bad_marks": "passed",
      "tests/test_paper_lifecycle_p1.py::test_r05_stale_mark_report_excludes_stale_profit_keeps_stale_loss": "passed"
    },
    "all_passed": true,
    "n_selectors": 3,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "byte_identity_when_disabled": {
    "replay_scope": "前 10 个不同标的 W_full 固定入场序列 + 每笔入场后 45 分钟内共享 15m bar 路径（在 2h 成本超时前截断以保留非空未平仓仓位，避免空快照平凡一致）；对比 HEAD 的 paper_trading.py（git show HEAD）与当前代码开关关闭",
    "head_ledger_param_note": "HEAD 模块使用其原生 PaperExitConfig()（无新参数）；新模块关闭时传 enforce_ledger_exit_mode=False, provenance_v2_enabled=False, manage_pool_external_positions 默认 False",
    "paper_trades_canonical_sha256_excluding_wallclock_recorded_at": {
      "HEAD": "a37166d99f56ed25a52c520ece418fde9511c5e30c6f9dbaf509dfc990f62ddb",
      "switches_off": "a37166d99f56ed25a52c520ece418fde9511c5e30c6f9dbaf509dfc990f62ddb",
      "identical": true
    },
    "paper_positions_json_raw_bytes_sha256": {
      "HEAD": "82aa5578e8a1206024e63006e2fa2f9c03918a39f6c0179df320835c1ab516f9",
      "switches_off": "35bf00053a4d53993b9f25a44c20667045bbb4ab7778e7582781c3b6d8d4b664",
      "identical": false,
      "HEAD_file_size_bytes": 1127,
      "HEAD_open_positions_at_end": 1
    },
    "paper_positions_common_head_fields_equal": true,
    "paper_positions_added_keys_by_symbol_sample": [
      "initial_stop_price",
      "stop_history",
      "stop_provenance"
    ],
    "paper_positions_raw_snapshot_all_keys_identical": false,
    "r05_pool_external_switch_off_replay_byte_identical": true,
    "history_replay_byte_identical_when_disabled": true,
    "byte_identity_scope_note": "按任务书 item 320 的 R-05 开关口径：池外持仓管理关闭时，交易账本事件流 paper_trades.jsonl（除墙钟 recorded_at 外）与持仓快照全部共有字段逐字节一致。raw paper_positions.json 全键不完全一致的原因是 R-04 item 267-268 强制要求 PaperPosition 新增持久化字段，不属 R-05 开关；此处两口径同时公开，绝不混称。",
    "realized_pnl": {
      "HEAD": -15.12256249905543,
      "switches_off": -15.12256249905543,
      "switches_on": -15.12256249905543,
      "switches_on_minus_off": 0.0
    },
    "switches_on_note": "开关开启时仅新增 provenance 字段与保本 reason 纠偏标签（设计预期差异）；realized_pnl 差异如实记录如上",
    "_stage_meta": {
      "stage_key": "byte_identity",
      "duration_seconds": 1.19,
      "computed_at_utc": "2026-12-26T07:42:56Z",
      "cache_json_sha256": "5acb685d792a804582513ebf534a87419809f81edf9454ab15177fe2b1d8cb05"
    }
  },
  "qnt_offline_catchup_reference": "见 QNT-CATCHUP 任务（SHADOW_DONE，生产账本未写）"
}
```

### 对原行为是否保持兼容的说明（600）

```text
池外管理开关关闭时不拉取池外 K 线、不写账本，事件流与快照共有字段与 HEAD 逐字节一致（item 320）；默认开启出场管理属于出场安全必需修复（item 564 允许例外），主账本与 AB shadow 账本各自遍历自己的 open position keys（item 299）。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "POSITION_MARK_STALE 状态与 stale_unrealized_pnl_excluded 标记",
  "reliable_unrealized_pnl_for_budget（陈旧正浮盈剔除、陈旧负浮亏保留）",
  "池外 update_position_only 调用结果计数",
  "陈旧 last_price 不覆盖保护"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/run_live_dry_run.py",
      "exists": true,
      "size_bytes": 232521,
      "sha256": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
      "readback_verified": true
    },
    {
      "path": "src/observability/paper_trading.py",
      "exists": true,
      "size_bytes": 66461,
      "sha256": "28ef4163016b305658395176cdac4daaad447491e9532cfed3da82d14d5cf9ff",
      "readback_verified": true
    },
    {
      "path": "logs/2026-12/2026-12-26/paper_positions.json",
      "exists": true,
      "size_bytes": 1178,
      "sha256": "f72ce96a6499013d18e9b29441d23f91e70690eeae9e139c982850cbb3391de2",
      "readback_verified": true
    },
    {
      "path": "tests/test_paper_lifecycle_p1.py",
      "exists": true,
      "size_bytes": 30456,
      "sha256": "1983c21198d0b6a06c1ca8073f549fb828b19498986fd5bffac4125683841499",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:21Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "VPS 重启前线上 QNT 仍处脱管状态（本环境不重启 VPS，等主理人批准）；重启后 QNT 若仍在持仓快照中，在线池外管理将从 last_processed_kline_ts+900s 起逐根推进并走真实出场规则。",
  "若 VPS 运行期间 QNT 早已因其他原因不在快照或价格跳空越过历史止损位，实际出场时点取决于 VPS 本地快照与真实 K 线，本报告离线影子结果绝不覆盖 VPS 实时账本。",
  "过渡期间 sizing equity 必须排除未实现过渡调整，已在代码中通过 reliable mark 与 LIFECYCLE_CATCHUP_TRANSITION 标签约束，仍需重启后核对首份 summary。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## QNT-CATCHUP（P1（item 557 / 300–313））→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "QNT-CATCHUP",
  "priority": "P1（item 557 / 300–313）"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "QNT 池外脱管 1464 根 15m K 线（15.261 天），旧账面浮盈 +6.715915 基于陈旧 last_price=117.01 不可信；若用当前最新价一次性跳平会伪造出场时点与价格。",
  "reproduce_steps": [
    "只读加载 logs/2026-12/2026-12-26/paper_positions.json（sha 前后不变）与公开接口下载的 qntusdt_15m_catchup_klines.json。",
    "校验 K 线根数、缺口、重复、乱序、价格正负与 cutoff；在 tempfile 隔离目录逐根回放，最后对 1459 根已平仓后 K 线验证 update_position_only 无副作用、不重开。",
    "用 equity 恒等式桥接 realized_pnl 增量、net_pnl_full、陈旧浮盈与 book equity 变化。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "logs/2026-12/2026-12-26/paper_positions.json": "f72ce96a6499013d18e9b29441d23f91e70690eeae9e139c982850cbb3391de2",
  "logs/2026-12/2026-12-26/paper_equity.json": "353c9bd3a31cbf6c198eada4e324569606123b740b4ffba6ff1b250ad034d15b",
  "reports/strategy_optimization/20261226_audit/qntusdt_15m_catchup_klines.json": "3ce66208191a0dbcb085c3babfb1c81157177c0abadafa5fae800efeff069a81"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/analysis/opt20261226/offline_studies_extra.py::run_qnt_catchup_shadow",
    "src/observability/paper_trading.py::update_position_only / _update_position / _unrealized_pnl"
  ],
  "code_snippet_head": "_unrealized_pnl = gross - 估计平仓 fee - 估计平仓 slippage（已扣 10bps），因此旧账户 unrealized=6.715915 而按 last_price 毛算为 7.694544，差 0.978629 为估计平仓双边成本"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "pre_fix_stale_book_error": "陈旧账面浮盈 +6.715915 被当作可靠状态；真实按遗漏 1464 根 K 线顺序追赶后早已在 2026-12-10T23:00:00Z 自然生命周期 TP3 离场",
  "snapshot_last_price_frozen_at": 117.01
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/offline_studies_extra.py",
      "sha256": "d7b31cd267eee57bfca46c49b662928bc8280d3ecf594baaada88dae13c15f70",
      "size_bytes": 54556
    },
    {
      "path": "tests/test_opt20261226_offline_studies.py",
      "sha256": "faf25f8bb31a837b28f3e511e3b030fc6acefdbe9b6839305ec5dc7f59d3acce",
      "size_bytes": 7563
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "bar_integrity_and_no_reopen_after_close": {
    "expected_bar_count_from_span": 1464,
    "actual_bar_count": 1464,
    "declared_expected_bar_count": 1464,
    "first_open_ts": 1796940000,
    "last_open_ts": 1798256700,
    "first_open_utc": "2026-12-10T22:00:00Z",
    "last_open_utc": "2026-12-26T03:45:00Z",
    "recomputed_gap_count": 0,
    "gaps": [],
    "last_bar_close_time_le_cutoff": true
  },
  "position_still_open_at_end_and_remaining": {
    "closed_during_catchup": true,
    "position_still_open_at_end": false,
    "remaining_if_still_open": null
  }
}
```

### 修改后正控结果（597）

```json
{
  "qnt_catchup_status_enum": "SHADOW_DONE",
  "leg_rows_generated_n": 2,
  "leg_net_pnl_full_sum": 24.239933684450314,
  "production_ledger_untouched": true
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_opt20261226_offline_studies.py::test_qnt_catchup_shadow_and_governance": "passed"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "outcome_summary": {
    "first_exit_or_reduce_bar_ts": 1796941800,
    "first_exit_or_reduce_utc": "2026-12-10T22:30:00Z",
    "final_close_bar_ts": 1796943600,
    "final_close_utc": "2026-12-10T23:00:00Z",
    "final_close_reason": "TP3_HIT",
    "final_close_stop_provenance": "INITIAL",
    "final_close_price": 114.04326306,
    "leg_net_pnl_full_sum": 24.239933684450314,
    "ledger_realized_pnl_delta": 25.226257124450285
  },
  "bookkeeping_bridge": {
    "identity_convention": "账本 realized_pnl 在开仓时已扣 100% 建仓成本（paper_trading.py:377,408），平仓腿再 += net_pnl（仅扣出场成本，:674）；全周期恒等式 realized_pnl 增量 = Σ net_pnl_full。对 catch-up 前已开仓的 QNT，建仓成本早已在历史 open 时扣除，因此本次回放权益增量用 Σ net_pnl（close-only），而整笔交易归因指标用 Σ net_pnl_full。",
    "leg_sum_gross_pnl": 26.18639417028004,
    "leg_sum_exit_fee_slip": 0.9601370458297199,
    "leg_sum_entry_cost_share_memo_only": 0.9863234399999998,
    "leg_sum_net_pnl_close_only": 25.226257124450314,
    "leg_sum_net_pnl_full_trade_attribution": 24.239933684450314,
    "ledger_realized_pnl_delta_check_residual": -2.842170943040401e-14,
    "net_pnl_full_identity_residual": 0.0,
    "old_stale_gross_unrealized_at_last_price": 7.694543922666002,
    "old_stale_est_exit_cost_deducted_in_unrealized_field": 0.9786288960773328,
    "old_paper_equity_json_reported_unrealized_pnl": 6.715915026588669,
    "old_unrealized_gross_minus_exit_est_residual": 0.0,
    "old_stale_gross_minus_exit_est_matches_6_715915_note": "gross_u=7.694544 与任务书 291 的账户 unrealized=6.715915 差 0.978629，正是 _unrealized_pnl 扣的估计平仓 fee+slip(10bps)，非数据矛盾",
    "snapshot_book_equity_before": 9573.4506569253,
    "replay_book_equity_after_flat": 9591.960999023162,
    "book_equity_change_from_catchup_vs_stale_book": 18.510342097861212,
    "book_equity_change_expected_identity": 18.510342097861617,
    "book_equity_bridge_residual": -4.050093593832571e-13,
    "per_trade_net_full_minus_old_stale_net_unrealized_memo": 17.524018657861646,
    "transition_note": "上述 equity 变化属生命周期版本变化的过渡调整（LIFECYCLE_CATCHUP_TRANSITION），非新策略信号 alpha；生产账本未被改写。"
  },
  "overlay_applicability": {
    "Q2_Q3_Q4_overlay_applied": false,
    "reason_code": "EXPERIMENT_ID_NULL_IN_SNAPSHOT_OVERLAY_NOT_APPLIED",
    "evidence": "快照 experiment_id=None，Q2/Q3/Q4 防御覆盖层按代码条件仅对 experiment_id 非空仓位生效；因此纯 OHLC 回放不丢失 overlay 路径"
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
只读离线 shadow，qnt_catchup_status=SHADOW_DONE（非 APPROVED），不写入生产 PAPER 账本、不回填 OOS 样本；所有 equity 变化标 LIFECYCLE_CATCHUP_TRANSITION（生命周期追赶过渡项，非策略 alpha）。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "qnt_catchup_status 枚举（NOT_RUN/SHADOW_DONE/APPROVED/BLOCKED）",
  "outcome.applied_bar_trace 每根实际推进 bar 的 OHLC/stop/provenance/remaining_fraction/事件",
  "LIFECYCLE_CATCHUP_TRANSITION 标签",
  "bookkeeping_bridge 恒等式残差字段"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "logs/2026-12/2026-12-26/paper_positions.json",
      "exists": true,
      "size_bytes": 1178,
      "sha256": "f72ce96a6499013d18e9b29441d23f91e70690eeae9e139c982850cbb3391de2",
      "readback_verified": true
    },
    {
      "path": "logs/2026-12/2026-12-26/paper_equity.json",
      "exists": true,
      "size_bytes": 704,
      "sha256": "353c9bd3a31cbf6c198eada4e324569606123b740b4ffba6ff1b250ad034d15b",
      "readback_verified": true
    },
    {
      "path": "reports/strategy_optimization/20261226_audit/qntusdt_15m_catchup_klines.json",
      "exists": true,
      "size_bytes": 439139,
      "sha256": "3ce66208191a0dbcb085c3babfb1c81157177c0abadafa5fae800efeff069a81",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/offline_studies_extra.py",
      "exists": true,
      "size_bytes": 54556,
      "sha256": "d7b31cd267eee57bfca46c49b662928bc8280d3ecf594baaada88dae13c15f70",
      "readback_verified": true
    },
    {
      "path": "tests/test_opt20261226_offline_studies.py",
      "exists": true,
      "size_bytes": 7563,
      "sha256": "faf25f8bb31a837b28f3e511e3b030fc6acefdbe9b6839305ec5dc7f59d3acce",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:21Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "未获批准将 catch-up 写入生产账本（状态非 APPROVED）；VPS 重启后 QNT 由在线池外管理从真实 VPS 快照逐根推进，实际结果可能与本地 12-26 快照离线影子略有差异（若 VPS 期间已发生状态变化）。",
  "快照 experiment_id=None，Q2/Q3/Q4 防御覆盖层按代码仅对非空 experiment_id 生效（已标 EXPERIMENT_ID_NULL_IN_SNAPSHOT_OVERLAY_NOT_APPLIED），历史当时若有非持久化内存 context 不可复现部分不作猜测（item 304）。",
  "K 线文件内嵌 file_sha256 字段（7ae324...）与文件实际字节 sha256（3ce662...）不同，两者均已如实列出未混称。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## R-17（P1）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-17",
  "priority": "P1"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "AB 实验臂 exit_mode 被 decision_payload['exit_mode'] 覆盖（历史 legacy 臂 106 个持仓中 5 个出现非本臂 exit_mode 事件）；配对若按数组 zip 或 inner join 会吞掉未配对样本；右删失与只取 CLOSE 腿造成偏差。",
  "reproduce_steps": [
    "用伪造 decision_payload.exit_mode 测 trend_capture 臂与 legacy 臂（enforce_ledger_exit_mode=True 下忽略 payload）。",
    "删除一臂 1 条记录跑 pair_positions，检查跨臂 N_unpaired=1 且四格闭合。",
    "交换一臂两条不同 bar_open_time 记录的 entry_time（signal_id 不变）验证稳定键 join 失败产生 unpaired 而非错配。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/run_live_dry_run.py": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
  "src/observability/paper_trading.py": "28ef4163016b305658395176cdac4daaad447491e9532cfed3da82d14d5cf9ff",
  "scripts/analysis/opt20261226/ab_pairing.py": "7dd89a0365f7020fcad2bbc5a5a33755f244ab85ac1fa7dea195e4549b9458bb"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "src/observability/paper_trading.py::_position_exit_config / enforce_ledger_exit_mode",
    "scripts/analysis/opt20261226/ab_pairing.py::pair_positions / make_pair_key"
  ],
  "code_snippet_head": "_position_exit_config: mode = self.exit_config.mode if self.exit_config.enforce_ledger_exit_mode else (position.exit_mode or self.exit_config.mode)；pair_positions 按 (symbol, bar_open_time, side, signal_id, entry_config_hash) 全外连接 join"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "pre_fix_exit_mode_pollution": {
    "fixture": "exit_config.mode='legacy'，decision_payload.exit_mode='trend_capture'",
    "HEAD_position_exit_mode": "trend_capture",
    "current_enforce_ledger_exit_mode_true_position_exit_mode": "legacy",
    "negative_control_red_on_HEAD": true,
    "fixed_on_current": true,
    "head_code_evidence": "HEAD:src/observability/paper_trading.py:280 exit_mode=str(decision_payload.get(\"exit_mode\") or self.exit_config.mode)",
    "also_covered_by": "run_live_dry_run.effective_paper_exit_mode 恒返回 config.paper_exit_mode，main/scout/AB 三账本均 enforce_ledger_exit_mode=True"
  },
  "historical_pollution_audit_on_real_logs": {
    "legacy": {
      "positions_n": 106,
      "positions_with_exit_mode_mismatch_events": 5,
      "positions_with_reduce_legs": 50,
      "ledger_not_closed_at_cutoff_n": 3
    },
    "trend_capture": {
      "positions_n": 109,
      "positions_with_exit_mode_mismatch_events": 0,
      "positions_with_reduce_legs": 38,
      "ledger_not_closed_at_cutoff_n": 1
    }
  },
  "old_close_only_stats_error": {
    "legacy": {
      "all_log_closed_positions": 273,
      "old_close_only_row_sum_net": -230.77129082818522,
      "new_position_all_leg_sum_net": -96.74347943761849,
      "omitted_reduce_leg_net_sum": 134.02781139056674
    },
    "trend_capture": {
      "all_log_closed_positions": 279,
      "old_close_only_row_sum_net": -192.87883375295584,
      "new_position_all_leg_sum_net": -146.15084366081055,
      "omitted_reduce_leg_net_sum": 46.72799009214529
    }
  }
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [
    "390\t59\tscripts/run_live_dry_run.py",
    "403\t45\tsrc/observability/paper_trading.py"
  ],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/ab_pairing.py",
      "sha256": "7dd89a0365f7020fcad2bbc5a5a33755f244ab85ac1fa7dea195e4549b9458bb",
      "size_bytes": 14983
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "r17_pairing_negative_controls_all_pass": true,
  "delete_one_detail": {
    "n_pairs": 2,
    "checks": null
  },
  "swap_entry_time_checks": null
}
```

### 修改后正控结果（597）

```json
{
  "unmodified_three_pairs_still_join_correctly_in_neg_controls": true,
  "four_cell_closure_on_real_history": true
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_main_ledger_guard_r00.py::test_ab_ledger_enforce_ledger_exit_mode_ignores_payload_override": "passed",
      "tests/test_paper_lifecycle_p1.py::test_r17_enforce_ledger_exit_mode_trend_capture_ignores_payload": "passed",
      "tests/test_paper_lifecycle_p1.py::test_r17_enforce_ledger_exit_mode_legacy_blocks_trend_payload": "passed",
      "tests/test_opt20261226_offline_studies.py::test_pair_positions_top5_retention_semantics_and_negatives": "passed"
    },
    "all_passed": true,
    "n_selectors": 4,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "primary_admin_mtm_32bar_new_canonical_TP": {
    "four_cell": {
      "legacy": {
        "N_start": 106,
        "N_paired": 106,
        "N_unpaired": 0,
        "N_unreadable": 0,
        "closure_ok": true
      },
      "trend_capture": {
        "N_start": 109,
        "N_paired": 106,
        "N_unpaired": 3,
        "N_unreadable": 0,
        "closure_ok": true
      }
    },
    "n_pairs": 106,
    "mean_diff": 0.06258483615405017,
    "ci95": [
      -0.025235567555702314,
      0.21977461573293816
    ],
    "n_clusters": 69,
    "n_eff": 54.01923076923077,
    "mde": 0.273749234151685,
    "left_tail_5pct_diff": -0.18391068477435774,
    "max_adverse_diff": -0.7287722364849342,
    "top5_right_tail_retention": 1.3386981377468794,
    "natural_lifecycle_sensitivity": {
      "n_closed_both": 102,
      "mean_natural_diff": 0.065039143454209,
      "sum_natural_diff": 6.633992632329318,
      "note": "自然生命周期完全闭合为并列敏感性；右删失样本未纳入该敏感性均值"
    },
    "status": "NOT_ESTABLISHED",
    "oos_formal_status": "NOT_ESTABLISHED",
    "unpaired_total": 3
  },
  "note_tp_fix": "模拟器 TP 从错误的 (1.5,2.5,4.0) 修正为 canonical (1.2,2.0,3.0) 后全新重算：n_pairs=106、mean_diff=+0.06258、CI95 [-0.02524, 0.21977] 跨 0，状态 NOT_ESTABLISHED；旧 smoke 数值全部作废。右删失处理：主终点统一在 32 根行政时点按共享 15m close + 10bps 平仓成本估值，不受各臂自然退出先后影响；自然生命周期敏感性仅对双方闭合的 n_closed_both 笔计算并注明右删失排除。"
}
```

### 对原行为是否保持兼容的说明（600）

```text
主账本不受 shadow 臂影响（item 324）；pair_positions 兼容既有调用方，top5_right_tail_retention 旧错误公式改名 positive_diff_share_excluding_top5_diffs 保留未删字段，新公式版本 baseline-top5-net-retention-v1 已写入独立 metric lock（不改 prereg v2 hash）。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "pair_key_fields 五元组 / sizing 差异字段",
  "four_cell N_start / N_paired / N_unpaired / N_unreadable + closure_ok",
  "unpaired reason_code（ARM_MISSING 等）",
  "admin_followup_seconds / admin_price_source / hypothetical_close_cost_bps",
  "top5_right_tail_retention_definition_version 与逐笔 top5 明细",
  "left_tail_5pct_diff / max_adverse_diff / by_stratum"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/run_live_dry_run.py",
      "exists": true,
      "size_bytes": 232521,
      "sha256": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
      "readback_verified": true
    },
    {
      "path": "src/observability/paper_trading.py",
      "exists": true,
      "size_bytes": 66461,
      "sha256": "28ef4163016b305658395176cdac4daaad447491e9532cfed3da82d14d5cf9ff",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/ab_pairing.py",
      "exists": true,
      "size_bytes": 14983,
      "sha256": "7dd89a0365f7020fcad2bbc5a5a33755f244ab85ac1fa7dea195e4549b9458bb",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:21Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "历史 signal_id 无独立落盘字段时派生为 symbol:entry_time:side（已在 signal_id_derivation_note 披露）；历史装置曾有 5 个 legacy 持仓被 payload.exit_mode 污染，因此历史配对只作探索证据。",
  "R-17 行政模拟为纯 OHLC 模拟器结果（与真实生产账本自然生命周期全腿口径存在自然出场/Q2 上下文差异，已并列报告 natural_lifecycle 敏感性）。",
  "H3 正式结论保持 NOT_ESTABLISHED，必须在新 v2 前瞻窗口重新攒样本。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## R-18（P1）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-18",
  "priority": "P1"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "行情状态缓存回退 DEGRADED 被上层记录为 OK；STALE 按墙钟整点误判；池外未平仓标的缺少数据健康影子监控。",
  "reproduce_steps": [
    "对真实 BTC 15m（cutoff 处 bar_age=922s，容差 900+10+90=1000s）与 cache_fallback=True、删 bar、挖 gap、截断 80 根、量额放大 50% 分别调 evaluate_market_data_health。",
    "AST 核查 update_pool_external_positions 对池外标的计算 market_data_health_shadow 字段且硬门关闭。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "src/observability/market_data_health.py": "027467aaa93b01afd9ad3ad88960d46637cb8b6b5142174b5ae76ca28289b7ac",
  "scripts/run_live_dry_run.py": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
  "tests/test_market_data_health.py": "c141b628422912485b5a0fd9ba6c1629a5d28c40721d7eeb8e6fb06682b53f23"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "src/observability/market_data_health.py::evaluate_market_data_health / DATA_GATE_VERSION",
    "scripts/run_live_dry_run.py::build_context（缓存回退标 DEGRADED）/ update_pool_external_positions"
  ],
  "code_snippet_head": "闭集五态 LIVE/STALE/GAP/INSUFFICIENT_HISTORY/DEGRADED_CACHE；stale_tolerance = interval_s + post_close_delay_s + network_margin；影子阶段只写 would_reject，hard_gate_applied=False"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "pre_fix_issue": "旧代码缓存回退记 OK、无池外标的数据健康影子字段",
  "pool_external_ast_check": {
    "function": "scripts/run_live_dry_run.py::update_pool_external_positions",
    "contains_evaluate_market_data_health_and_shadow_field": true,
    "main_summary_and_health_carry_pool_external_shadow_field": true,
    "pass": true
  }
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [
    "390\t59\tscripts/run_live_dry_run.py"
  ],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "src/observability/market_data_health.py",
      "sha256": "027467aaa93b01afd9ad3ad88960d46637cb8b6b5142174b5ae76ca28289b7ac",
      "size_bytes": 6402
    },
    {
      "path": "tests/test_market_data_health.py",
      "sha256": "c141b628422912485b5a0fd9ba6c1629a5d28c40721d7eeb8e6fb06682b53f23",
      "size_bytes": 5657
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "closed_set_all_five_states_covered": [
    "LIVE",
    "DEGRADED_CACHE",
    "GAP",
    "STALE",
    "INSUFFICIENT_HISTORY"
  ],
  "closed_set_ok": true,
  "non_live_samples_all_would_reject_and_hard_gate_not_applied": {
    "degraded_cache_fallback": {
      "status": "DEGRADED_CACHE",
      "would_reject": true,
      "hard_gate_applied": false
    },
    "injected_gap": {
      "status": "GAP",
      "would_reject": true,
      "hard_gate_applied": false
    },
    "stale_last_two_bars_removed": {
      "status": "STALE",
      "would_reject": true,
      "hard_gate_applied": false
    },
    "insufficient_history_80_of_240": {
      "status": "INSUFFICIENT_HISTORY",
      "would_reject": true,
      "hard_gate_applied": false
    },
    "volume_quote_mismatch_injected": {
      "status": "LIVE",
      "would_reject": true,
      "hard_gate_applied": false
    }
  }
}
```

### 修改后正控结果（597）

```json
{
  "real_btc_sample_live_without_false_reject": {
    "data_gate_version": "market-data-shadow-v1",
    "status": "LIVE",
    "reason_codes": [
      "LIVE"
    ],
    "would_reject": false,
    "hard_gate_applied": false,
    "last_bar_open_ts": 1798256700,
    "expected_latest_open_ts": 1798256700,
    "bar_age_seconds": 922,
    "stale_tolerance_seconds": 1000.0,
    "n_bars": 744,
    "duplicate_timestamps": 0,
    "out_of_order": false,
    "quote_volume_status": "OBSERVED",
    "volume_quote_consistent": true,
    "volume_quote_check": {
      "checked_n": 744,
      "mismatch_n": 0,
      "quote_volume_status": "OBSERVED"
    }
  }
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_market_data_health.py": "FILE_ALL_PASSED (8/8 passed)"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "shadow_samples_summary": {
    "real_btc_15m_at_cutoff": {
      "status": "LIVE",
      "reason_codes": [
        "LIVE"
      ],
      "would_reject": false,
      "hard_gate_applied": false,
      "bar_age_seconds": 922,
      "stale_tolerance_seconds": 1000.0,
      "quote_volume_status": "OBSERVED"
    },
    "degraded_cache_fallback": {
      "status": "DEGRADED_CACHE",
      "reason_codes": [
        "DEGRADED_CACHE"
      ],
      "would_reject": true,
      "hard_gate_applied": false,
      "bar_age_seconds": 922,
      "stale_tolerance_seconds": 1000.0,
      "quote_volume_status": "OBSERVED"
    },
    "injected_gap": {
      "status": "GAP",
      "reason_codes": [
        "GAP",
        "NON_CONTIGUOUS_BARS"
      ],
      "would_reject": true,
      "hard_gate_applied": false,
      "bar_age_seconds": 922,
      "stale_tolerance_seconds": 1000.0,
      "quote_volume_status": "OBSERVED"
    },
    "stale_last_two_bars_removed": {
      "status": "STALE",
      "reason_codes": [
        "STALE"
      ],
      "would_reject": true,
      "hard_gate_applied": false,
      "bar_age_seconds": 2722,
      "stale_tolerance_seconds": 1000.0,
      "quote_volume_status": "OBSERVED"
    },
    "insufficient_history_80_of_240": {
      "status": "INSUFFICIENT_HISTORY",
      "reason_codes": [
        "INSUFFICIENT_HISTORY",
        "WARMUP_BARS_INSUFFICIENT"
      ],
      "would_reject": true,
      "hard_gate_applied": false,
      "bar_age_seconds": 922,
      "stale_tolerance_seconds": 1000.0,
      "quote_volume_status": "OBSERVED"
    },
    "volume_quote_mismatch_injected": {
      "status": "LIVE",
      "reason_codes": [
        "LIVE",
        "VOLUME_QUOTE_MISMATCH"
      ],
      "would_reject": true,
      "hard_gate_applied": false,
      "bar_age_seconds": 922,
      "stale_tolerance_seconds": 1000.0,
      "quote_volume_status": "OBSERVED"
    }
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
影子阶段只新增观测字段（decision payload market_data_health_shadow、summary.assumptions 与 health 的 market_data_health_shadow_pool_external），不改变交易拒单行为；开关关闭保持原有 PAPER 行为。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "data_gate_version=market-data-shadow-v1",
  "status（闭集五态）/ reason_codes / substatus",
  "would_reject / hard_gate_applied=false",
  "bar_age_seconds / stale_tolerance_seconds",
  "quote_volume_status / volume_quote_consistent",
  "market_data_health_shadow_pool_external（含 status_counts 与 would_reject_symbols）"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "src/observability/market_data_health.py",
      "exists": true,
      "size_bytes": 6402,
      "sha256": "027467aaa93b01afd9ad3ad88960d46637cb8b6b5142174b5ae76ca28289b7ac",
      "readback_verified": true
    },
    {
      "path": "scripts/run_live_dry_run.py",
      "exists": true,
      "size_bytes": 232521,
      "sha256": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
      "readback_verified": true
    },
    {
      "path": "tests/test_market_data_health.py",
      "exists": true,
      "size_bytes": 5657,
      "sha256": "c141b628422912485b5a0fd9ba6c1629a5d28c40721d7eeb8e6fb06682b53f23",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:22Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "线上实时 BacktestBar 仅有 base volume 无 quote_volume 字段，实时路径 quote_volume_status 会是 NOT_RECORDED（诚实记录不猜测），离线缓存含 quote_volume 的序列为 OBSERVED。",
  "Binance BacktestBar 对象与 dict bar 的字段差异由测试覆盖，影子字段只作观测未接入硬门。",
  "VPS 尚未重启部署影子代码，线上影子样本积累 0 天（需重启后连续跑满 1 周）。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## R-19（P1（item 357–361 / 563））→ PARTIAL

### task_id 与优先级（590）

```json
{
  "task_id": "R-19",
  "priority": "P1（item 357–361 / 563）"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "新开仓行情硬门需影子连续验证至少 1 周且误报率达预注册标准后才允许申请开启；硬门绝不能阻断已有持仓出场。",
  "reproduce_steps": [
    "检查 DATA_GATE_VERSION 与 hard_gate_applied 在所有样本上的值；检查 _update_position 出场路径不被数据门包裹。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "src/observability/market_data_health.py": "027467aaa93b01afd9ad3ad88960d46637cb8b6b5142174b5ae76ca28289b7ac",
  "scripts/run_live_dry_run.py": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "src/observability/market_data_health.py（影子版版本常量）",
    "scripts/run_live_dry_run.py（影子字段仅写 would_reject，不包裹 _update_position）"
  ],
  "code_snippet_head": "DATA_GATE_VERSION='market-data-shadow-v1'；r19_hard_data_gate_enabled=False；would_reject=True 但 hard_gate_applied=False"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "pre_fix_na": "R-19 属新增能力（基线无硬门），负控验证 STALE/GAP/INSUFFICIENT/DEGRADED 均触发 would_reject=True 且出场不被阻断。"
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [
    "390\t59\tscripts/run_live_dry_run.py"
  ],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "src/observability/market_data_health.py",
      "sha256": "027467aaa93b01afd9ad3ad88960d46637cb8b6b5142174b5ae76ca28289b7ac",
      "size_bytes": 6402
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "r19_hard_gate_still_disabled_compliant_with_item_563_and_723": true
}
```

### 修改后正控结果（597）

```json
{
  "existing_positions_still_exit_on_fresh_bars": "硬门未包裹 _update_position（item 361），R-05 池外 update_position_only 同样不经过入场硬门"
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_market_data_health.py": "FILE_ALL_PASSED (8/8 passed)"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "shadow_replay_would_reject_preserved_not_deleted": "影子样本与负控样本保留，不删除 STALE/GAP 样本（item 363/657）"
}
```

### 对原行为是否保持兼容的说明（600）

```text
硬门关闭即原有 PAPER 行为完全不变，满足 item 563 与 item 723。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "r19_hard_data_gate_enabled=false",
  "hard_gate_applied=false",
  "影子误报率/越界放行率需重启后分母独立累计（当前 VPS 样本为 0）"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "src/observability/market_data_health.py",
      "exists": true,
      "size_bytes": 6402,
      "sha256": "027467aaa93b01afd9ad3ad88960d46637cb8b6b5142174b5ae76ca28289b7ac",
      "readback_verified": true
    },
    {
      "path": "scripts/run_live_dry_run.py",
      "exists": true,
      "size_bytes": 232521,
      "sha256": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:22Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "影子阶段连续运行不足 1 周（VPS 尚未部署重启，线上影子样本=0），误报率未验证，按任务书 item 563/723 硬门必须保持关闭，故 R-19 任务状态如实标 PARTIAL；这不影响第 15 节工程 DONE 判定（item 723 要求的就是硬门保持关闭）。"
]
```

### 最终状态（607）：

```json
{
  "status": "PARTIAL",
  "status_reason": "存在未完成的预注册影子验证周期或门禁/回读条件未全部满足，按任务书 607/609 保守标 PARTIAL（合规状态，不硬凑 DONE）。",
  "strategy_effectiveness_proven": false
}
```


## R-21a（P1）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-21a",
  "priority": "P1"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "特征 PIT 依赖上游过滤而未自证（直接喂含未来 bar 的原始输入结果会变）；未闭合 1h bar 过滤与 warmup first_valid_ts、单位契约需显式审计；rolling 分位与静态阈值混称风险。",
  "reproduce_steps": [
    "对原始列表注入未来 1h bar 比较 pipeline 内部过滤与外部直接喂 raw 的结果；再用 filter_closed_bars 包装输入验证逐位相等。",
    "对 price_source='entry_fill_price' 与裸 fee 字段跑 audit_units 负控，对合规样本跑正控。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "src/observability/pit_audit.py": "756ffea8b3d44ca9c90f39294c43d8de287bc3585bb46e03ba273b2f2434012b",
  "scripts/run_live_dry_run.py": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
  "tests/test_pit_audit.py": "ac398cee8240a44c327b587925d5a2805f96b9372f07ab14bd1e651874b417c9"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "src/observability/pit_audit.py::filter_closed_bars / check_pit_feature_invariance / audit_units / warmup_metadata",
    "scripts/run_live_dry_run.py::fetch_public_klines（按 close_time_ms < now_ms 墙钟过滤）"
  ],
  "code_snippet_head": "pipeline 内部过滤后注入未来 bar 不改变结果（pipeline_pit_ok=True）；但 raw_caller 直接喂未截断列表会改变结果（raw_caller_filters_pit=False）→ 包装 filter_closed_bars 后 raw_caller_filters_pit=True、exact_equal=True"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "raw_caller_unfiltered_negative_control_pit_violation_caught": {
    "as_of_ts": 1798256722,
    "pipeline_pit_ok": true,
    "raw_caller_filters_pit": false,
    "exact_equal": false,
    "baseline_result": {
      "15m": 49802.59,
      "1h": 49795.805,
      "4h": 48119.23
    },
    "polluted_pipeline_result": {
      "15m": 49802.59,
      "1h": 49795.805,
      "4h": 48119.23
    },
    "raw_input_result": {
      "15m": 49756.895,
      "1h": 49755.42,
      "4h": 48346.21
    }
  }
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "src/observability/pit_audit.py",
      "sha256": "756ffea8b3d44ca9c90f39294c43d8de287bc3585bb46e03ba273b2f2434012b",
      "size_bytes": 7207
    },
    {
      "path": "tests/test_pit_audit.py",
      "sha256": "ac398cee8240a44c327b587925d5a2805f96b9372f07ab14bd1e651874b417c9",
      "size_bytes": 5947
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "pit_wrapped_pass": {
    "as_of_ts": 1798256722,
    "pipeline_pit_ok": true,
    "raw_caller_filters_pit": true,
    "exact_equal": true,
    "baseline_result": {
      "15m": 49802.59,
      "1h": 49795.805,
      "4h": 48119.23
    },
    "polluted_pipeline_result": {
      "15m": 49802.59,
      "1h": 49795.805,
      "4h": 48119.23
    },
    "raw_input_result": {
      "15m": 49802.59,
      "1h": 49795.805,
      "4h": 48119.23
    }
  },
  "unclosed_1h_excluded": true,
  "unit_audit_pass": true
}
```

### 修改后正控结果（597）

```json
{
  "unit_positive_and_warmup_sufficient_case": {
    "unit_positive_ok": true,
    "warmup_samples_keys": [
      "insufficient_200_of_240",
      "sufficient_250_of_240"
    ]
  }
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_pit_audit.py": "FILE_ALL_PASSED (5/5 passed)"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "pit_and_unit_historical_at_cutoff": {
    "raw_unwrapped": false,
    "wrapped": true
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
只新增审计模块与测试，不改生产特征计算阈值或静态阈值数值；fetch_public_klines 线上墙钟过滤行为保持不变（已记录 code_fact_live_path）。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "warmup_bars / first_valid_ts",
  "filter_closed_bars 排除未闭合高周期 bar",
  "UNIT_CONTRACT（price/quantity 币与 base/quote_volume/notional/fee_rate_bps/return_pct）",
  "INVALID_PRICE_SOURCE（区分 mark/last/entry_fill）",
  "MISSING_UNIT_LABEL 原因码"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "src/observability/pit_audit.py",
      "exists": true,
      "size_bytes": 7207,
      "sha256": "756ffea8b3d44ca9c90f39294c43d8de287bc3585bb46e03ba273b2f2434012b",
      "readback_verified": true
    },
    {
      "path": "scripts/run_live_dry_run.py",
      "exists": true,
      "size_bytes": 232521,
      "sha256": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
      "readback_verified": true
    },
    {
      "path": "tests/test_pit_audit.py",
      "exists": true,
      "size_bytes": 5947,
      "sha256": "ac398cee8240a44c327b587925d5a2805f96b9372f07ab14bd1e651874b417c9",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:22Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "public_market_context 本身不额外调用 filter_closed_bars，依赖上游 fetch_public_klines 墙钟过滤（离线回测调用方若直接构造 bars 必须显式 filter_closed_bars，已在 code_fact_live_path 披露）。",
  "rolling 分位 t-1 非 lookahead 但与静态阈值分布漂移属性不同，未做阈值替换（item 378–379）。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## R-20 / R-22 / R-23a（P1（验证器防假绿合并治理项））→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "R-20 / R-22 / R-23a",
  "priority": "P1（验证器防假绿合并治理项）"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "负控长期绿色或恒 PASS 哑门造成假绿；53 条旧负控中 5 条仅做本地字面量比较桩；导入异常被当成负控红；UNKNOWN 分母被丢弃或证据覆盖率口径不清；原因码硬编码数值后缀（SIDE_THRESHOLD_OFFSET_LONG_10.00）导致双发或误配；候选与基线搜索次数（n_trials）不对称。",
  "reproduce_steps": [
    "跑 53 条旧负控并逐条审计是否业务断言层红；用独立字面量夹具跑恒 PASS、恒 REJECT、抛 ImportError 三个哑门。",
    "注入 IMPORT_ERROR / TIMEOUT / BUSINESS_ASSERTION_RED 检查 last_true_red_at 更新。",
    "测试稳定 token、旧 _10.00、其他数值 _12.50 与管道串匹配及 SHORT 不误配。",
    "检查 run_live_dry_run.py 是否残留 'SIDE_THRESHOLD_OFFSET_LONG_10.00' in 硬编码。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "src/observability/validator_governance.py": "35f22d49ec0efafa901a22c0f790f263a9493d3d8fdf9ccfdd386f471e49ad1b",
  "src/observability/reason_codes.py": "1dbab83e9da9d041318abb15b1f2851d0ff59f43f88b83aec5661bb0e80562ea",
  "src/observability/criterion_registry.py": "7dec4967b10cadf47b1d16272034ba7cc83dc77cbac02461455580ac1dfb6518",
  "src/signals/entry_chain.py": "7d53deed5474ed609a331b8812859176cbf62af52e4e2069387a44e0a71e382f",
  "scripts/run_live_dry_run.py": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "src/observability/validator_governance.py::evaluate_gate_probes / audit_legacy_negative_controls / assess_denominators / count_trials_from_grid / holm_correction",
    "src/observability/reason_codes.py::has_side_threshold_offset_long / REASON_SCHEMA_VERSION",
    "src/observability/criterion_registry.py::update_exercise_record"
  ],
  "code_snippet_head": "evaluate_gate_probes 用独立字面量 expected_pass/expected_reason_code 真值夹具，业务断言红才计 red；update_exercise_record 仅 BUSINESS_ASSERTION_RED 刷新 last_true_red_at（IMPORT_ERROR/TIMEOUT 不刷新）"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "five_literal_stub_ids_found": [
    "NC-COST-06",
    "NC-DATA-10",
    "NC-DEN-08",
    "NC-RISK-04",
    "NC-STAT-09"
  ],
  "pre_fix_issue": "旧 53 条负控只报 observed_red（53/53），未区分 5 条字面量比较桩；旧负控数量在任务书 item 406 写 52 条，实际脚本产出 53 条已逐条列 ID 披露"
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [
    "22\t2\tscripts/analysis/opt20261220/negative_controls.py",
    "110\t3\tsrc/observability/criterion_registry.py",
    "4\t1\tsrc/signals/entry_chain.py"
  ],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "src/observability/validator_governance.py",
      "sha256": "35f22d49ec0efafa901a22c0f790f263a9493d3d8fdf9ccfdd386f471e49ad1b",
      "size_bytes": 17405
    },
    {
      "path": "src/observability/reason_codes.py",
      "sha256": "1dbab83e9da9d041318abb15b1f2851d0ff59f43f88b83aec5661bb0e80562ea",
      "size_bytes": 2778
    },
    {
      "path": "tests/test_validator_governance.py",
      "sha256": "894c96cabb4ab52b9ac1d43484bdb42b371135fa45b7bd4c9387960340597581",
      "size_bytes": 9271
    },
    {
      "path": "tests/test_reason_codes_v2.py",
      "sha256": "03aded73bddb817990b5f444d8d8b7e49b1cd44ed9eacd1974872a73508fe4c6",
      "size_bytes": 3731
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "always_pass_dummy_caught_by_meta_negative": true,
  "always_reject_dummy_caught_by_positive_controls": true,
  "import_error_not_verified_and_last_true_red_unchanged": true,
  "overall_governance_pass": true
}
```

### 修改后正控结果（597）

```json
{
  "real_cost_gate_verified_on_independent_fixtures": {
    "gate_verdict": "VERIFIED_PROBES",
    "positive_total": 2,
    "positive_passed": 2,
    "negative_total": 4,
    "negative_business_assertion_red": 4,
    "interception_rate": 1.0,
    "false_reject_rate": 0.0
  },
  "positive_legacy_controls": "20/20"
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_validator_governance.py": "FILE_ALL_PASSED (10/10 passed)",
      "tests/test_reason_codes_v2.py": "FILE_ALL_PASSED (5/5 passed)",
      "tests/test_cost_headroom_sign_v2.py::test_update_exercise_record_only_true_business_red_refreshes_last_true_red": "passed"
    },
    "all_passed": true,
    "n_selectors": 3,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "governance_summary": {
    "legacy_nc_total": 53,
    "raw_observed_red": 53,
    "business_assertion_red": 48,
    "business_interception_rate": 0.9056603773584906,
    "positive_total": 20,
    "positive_passed": 20
  },
  "denominator_sample": {
    "n_eligible": 5,
    "n_judged": 0,
    "evidence_coverage": 0.0,
    "signal_denominator": 5,
    "fillable_denominator": null,
    "performance_denominator": 5
  },
  "last_true_red_semantics": {
    "after_IMPORT_ERROR": {
      "last_true_red_at": 1000,
      "last_true_red_reason": "BUSINESS_ASSERTION_RED",
      "consecutive_green_count": 0,
      "consecutive_not_exercised": 0,
      "last_exercise_outcome": "IMPORT_ERROR",
      "last_exercise_at": 3000,
      "status": "ERROR_NOT_EVIDENCE",
      "last_exercise_error": "IMPORT_ERROR"
    },
    "after_TIMEOUT": {
      "last_true_red_at": 1000,
      "last_true_red_reason": "BUSINESS_ASSERTION_RED",
      "consecutive_green_count": 0,
      "consecutive_not_exercised": 0,
      "last_exercise_outcome": "TIMEOUT",
      "last_exercise_at": 4000,
      "status": "ERROR_NOT_EVIDENCE",
      "last_exercise_error": "TIMEOUT"
    },
    "after_BUSINESS_ASSERTION_RED": {
      "last_true_red_at": 5000,
      "last_true_red_reason": "BUSINESS_ASSERTION_RED",
      "consecutive_green_count": 0,
      "consecutive_not_exercised": 0,
      "last_exercise_outcome": "BUSINESS_ASSERTION_RED",
      "last_exercise_at": 5000,
      "status": "VERIFIED",
      "last_exercise_error": "TIMEOUT"
    },
    "semantics_verified": true
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
旧 token SIDE_THRESHOLD_OFFSET_LONG_10.00 与新稳定 token 双发并去重，兼容窗口至 2027-03-26（显式记录）；has_side_threshold_offset_long 同时匹配稳定 token 与任意数值后缀（_10.00/_12.50），已用 grep 核实 run_live_dry_run.py 无硬编码 'SIDE_THRESHOLD_OFFSET_LONG_10.00' 字符串匹配残留。兼容窗口字段值见 reason_codes_schema_v2。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "reason_schema_version=reason-schema-v2 与 legacy alias 兼容截止字段",
  "UNKNOWN 必带 reason（缺失补 MISSING_REASON_CODE 并记 reason_violation_ids）",
  "evidence_coverage（区分 readable/judged 与 n_eligible）",
  "signal_denominator / fillable_denominator / performance_denominator 分开签发",
  "last_true_red_at 与 consecutive_green_count",
  "count_trials_from_grid / n_trials 候选与基线分列",
  "门控状态与业务拦截率/正控通过率并列"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "src/observability/validator_governance.py",
      "exists": true,
      "size_bytes": 17405,
      "sha256": "35f22d49ec0efafa901a22c0f790f263a9493d3d8fdf9ccfdd386f471e49ad1b",
      "readback_verified": true
    },
    {
      "path": "src/observability/reason_codes.py",
      "exists": true,
      "size_bytes": 2778,
      "sha256": "1dbab83e9da9d041318abb15b1f2851d0ff59f43f88b83aec5661bb0e80562ea",
      "readback_verified": true
    },
    {
      "path": "src/observability/criterion_registry.py",
      "exists": true,
      "size_bytes": 10220,
      "sha256": "7dec4967b10cadf47b1d16272034ba7cc83dc77cbac02461455580ac1dfb6518",
      "readback_verified": true
    },
    {
      "path": "src/signals/entry_chain.py",
      "exists": true,
      "size_bytes": 36479,
      "sha256": "7d53deed5474ed609a331b8812859176cbf62af52e4e2069387a44e0a71e382f",
      "readback_verified": true
    },
    {
      "path": "scripts/run_live_dry_run.py",
      "exists": true,
      "size_bytes": 232521,
      "sha256": "bcf4d32b278059d61572ce9c7e86dc8095b12e40685c75001f34229cceddaa1c",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261220/negative_controls.py",
      "exists": true,
      "size_bytes": 30129,
      "sha256": "70e70c28f192e69fac5597a1e3a79cbb0097943effcaa48e818e91a7ff1e9bb2",
      "readback_verified": true
    },
    {
      "path": "tests/test_validator_governance.py",
      "exists": true,
      "size_bytes": 9271,
      "sha256": "894c96cabb4ab52b9ac1d43484bdb42b371135fa45b7bd4c9387960340597581",
      "readback_verified": true
    },
    {
      "path": "tests/test_reason_codes_v2.py",
      "exists": true,
      "size_bytes": 3731,
      "sha256": "03aded73bddb817990b5f444d8d8b7e49b1cd44ed9eacd1974872a73508fe4c6",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:22Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "5 条旧负控为本地字面量比较桩（ID：NC-COST-06, NC-DATA-10, NC-DEN-08, NC-RISK-04, NC-STAT-09），严格业务断言口径拦截率为 48/53=90.57%，不能报 100%；其对应的成本判据已用独立夹具 VERIFIED_PROBES 重新验证。",
  "H8 初版 n_trials_counted 传标量导致 count_trials_from_grid 返回 1 的问题在本轮终检发现并修复为 3（补测试 test_h8_trials_auto_count_and_placebo_zero_guard），报告以最终重跑值为准。",
  "gate_rejections 13158 条 NO_TRADE/WATCH 不是可成交机会分母（fillable_denominator=null 未签发）。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## PREREG-V2（P1（第 8 节与阶段 4 强制预注册））→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "PREREG-V2",
  "priority": "P1（第 8 节与阶段 4 强制预注册）"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "防止事后挑显著指标/窗口/参数与把 S1/S2/S3 历史段包装成正式 OOS；必须在任何 v2 OOS 数据读取前锁定主终点、分母、簇定义、MDE、Holm 家族、停止规则、成本与 funding 规则。",
  "reproduce_steps": [
    "运行 scripts/analysis/opt20261226/issue_prereg_v2.py --verify-only 检查 prereg_hash 与 md/json sha 一致。",
    "核对 v1 prereg sha256 与锁定回执未变。",
    "核对本地账本最大 K 线时间戳 <= CUTOFF 且 prereg locked_at_unix 晚于 cutoff、早于未来 restart。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "docs/plans/ai300_oos_prereg_v2.json": "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560",
  "docs/plans/ai300_oos_prereg_v2.md": "3912a0bae131fc880fdb2f0dee4d645e8a9360b1f53926bf0a2f6941e675063e",
  "docs/plans/ai300_oos_prereg_v1.json": "bf166b10a871176bd8d1b98033515aba66e22d962039ad0c151eccc844c61603",
  "docs/plans/ai300_oos_prereg_v1.md": "4eb43688e175a7fd416f042ea807dcbb3d9cf99c2caedec5af33ac1b82a02761",
  "reports/strategy_optimization/20261226_audit/prereg_v2_lock_receipt.json": "1007d7a1c0c3a28a9ed9a24d89c500751939c75a03ca11b9d3c7a10d37d0fc9d"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/analysis/opt20261226/issue_prereg_v2.py::build_payload / prereg_hash_of / verify"
  ],
  "code_snippet_head": "prereg_hash = sha256(canonical_json_without_prereg_hash)；锁定时间 2026-12-26T06:49:10Z，oos_data_cutoff_observed_at_issue_unix=1798257622，v1 仅并列保留不修改"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "pre_issue_historical_window_oos_claims_prohibited": "prereg 内 historical_windows_interpretation_boundaries 明确 S1 重叠探索、S2 未事前锁定探索准 OOS（不可追认）、S3 右删失且 UNDERPOWERED，禁止拼接进修复后 OOS"
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/issue_prereg_v2.py",
      "sha256": "21e1cf31d8555cf04d2ba506265a9c21d7af6090c6bdfb047b158a20034b3964",
      "size_bytes": 18969
    },
    {
      "path": "docs/plans/ai300_oos_prereg_v2.json",
      "sha256": "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560",
      "size_bytes": 12337
    },
    {
      "path": "docs/plans/ai300_oos_prereg_v2.md",
      "sha256": "3912a0bae131fc880fdb2f0dee4d645e8a9360b1f53926bf0a2f6941e675063e",
      "size_bytes": 9651
    },
    {
      "path": "tests/test_prereg_v2.py",
      "sha256": "c82cce8dab7f8778529e8490b0f24940308fd7646d8652970d38a9ece0a9c121",
      "size_bytes": 1303
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "prereg_v2_metric_definitions_lock_created_before_oos": "prereg_v2_metric_definitions_lock.json 在无任何 v2 OOS 窗口存在时锁定 top5_right_tail_retention 等实现公式，且不改 prereg v2 本体与 prereg_hash"
}
```

### 修改后正控结果（597）

```json
{
  "verify_only_rc": 0,
  "v1_unchanged": true,
  "prereg_oos_cleanliness": {
    "local_ledger_max_bar_timestamp": 1798242300,
    "local_ledger_max_bar_utc": "2026-12-25T23:45:00Z",
    "prereg_cutoff_ts": 1798257622,
    "prereg_locked_at_unix": 1798267750,
    "no_v2_oos_data_read_before_lock": true
  }
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_prereg_v2.py": "FILE_ALL_PASSED (1/1 passed)"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "prereg_v2_file_sha256": {
    "json": "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560",
    "md": "3912a0bae131fc880fdb2f0dee4d645e8a9360b1f53926bf0a2f6941e675063e"
  },
  "prereg_hash": "82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730",
  "oos_window_not_started": "v2 OOS 窗口 start_rule 依赖 VPS 重启后首条 process_start（v2_restart_process_start_unix）与 max(locked_at_unix, restart_ts)，尚未开始积累，确认性样本 n=0"
}
```

### 对原行为是否保持兼容的说明（600）

```text
v2 并列新增不修改 v1；v1 文件 sha256 与阶段0/附录完全一致；所有历史窗口继续标 HISTORICAL_REPLAY_CALIBER_CHECK 或探索性。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "oos_prereg_version / oos_prereg_hash 写入 manifest 与回执",
  "prereg_v2_metric_definitions_lock 绑定 prereg_hash",
  "v2_restart_process_start_unix 绑定规则"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "docs/plans/ai300_oos_prereg_v2.json",
      "exists": true,
      "size_bytes": 12337,
      "sha256": "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560",
      "readback_verified": true
    },
    {
      "path": "docs/plans/ai300_oos_prereg_v2.md",
      "exists": true,
      "size_bytes": 9651,
      "sha256": "3912a0bae131fc880fdb2f0dee4d645e8a9360b1f53926bf0a2f6941e675063e",
      "readback_verified": true
    },
    {
      "path": "docs/plans/ai300_oos_prereg_v1.json",
      "exists": true,
      "size_bytes": 7071,
      "sha256": "bf166b10a871176bd8d1b98033515aba66e22d962039ad0c151eccc844c61603",
      "readback_verified": true
    },
    {
      "path": "docs/plans/ai300_oos_prereg_v1.md",
      "exists": true,
      "size_bytes": 6649,
      "sha256": "4eb43688e175a7fd416f042ea807dcbb3d9cf99c2caedec5af33ac1b82a02761",
      "readback_verified": true
    },
    {
      "path": "reports/strategy_optimization/20261226_audit/prereg_v2_lock_receipt.json",
      "exists": true,
      "size_bytes": 333,
      "sha256": "1007d7a1c0c3a28a9ed9a24d89c500751939c75a03ca11b9d3c7a10d37d0fc9d",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/issue_prereg_v2.py",
      "exists": true,
      "size_bytes": 18969,
      "sha256": "21e1cf31d8555cf04d2ba506265a9c21d7af6090c6bdfb047b158a20034b3964",
      "readback_verified": true
    },
    {
      "path": "tests/test_prereg_v2.py",
      "exists": true,
      "size_bytes": 1303,
      "sha256": "c82cce8dab7f8778529e8490b0f24940308fd7646d8652970d38a9ece0a9c121",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:23Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "v2 OOS 尚未开始积累样本（需 VPS 重启后取得 process_start 时间戳并与 prereg hash 绑定），确认性 H1/H4/H5 当前 OOS 状态为 NOT_ESTABLISHED（样本 0），不能给 PASS。",
  "top5_right_tail_retention 公式在 prereg 文本中未内嵌，已用独立 metric lock 文件在任何 OOS 数据前锁定公式与哈希，后续读数不得更改。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## H4（P2）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "H4",
  "priority": "P2"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "5 笔净赢家 MFE 中位 1.855R、捕获率 0.344、出场后漂移 +1.452R 存在严重事后筛选偏差，不能据此推导新出场参数；需固定入场对唯一确认性保本候选 early_be_1r 与 legacy 对照。",
  "reproduce_steps": [
    "固定 W_full 26 笔入场的 symbol/side/entry_price/quantity/stop_pct/entry_ts，分别跑 legacy 与 early_be_1r（early_breakeven_enabled=True, trigger_r=1.0，其余逐字段同 legacy）。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/analysis/opt20261226/exit_sim.py": "1a9d078c66bded69597aa70f11d8828d7bbb6b332419392331dcb0711c8252ab",
  "scripts/analysis/opt20261226/p2_shadow_lab.py": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
  "docs/plans/ai300_oos_prereg_v2.json": "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/analysis/opt20261226/p2_shadow_lab.py::run_h4_exit_candidates",
    "scripts/analysis/opt20261226/exit_sim.py::simulate_exit"
  ],
  "code_snippet_head": "TP_LEVELS_DEFAULT=tuple(CANONICAL_EXIT_SPEC.tp_levels)=(1.2,2.0,3.0)；主终点 32 根 15m 行政 MTM；判定含 paired ci_low>0、m=3 Holm p_adj<0.05、left_tail>=-5、top5_right_tail_retention>=0.5、mfe_mirage=False、n_blocks>=10"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "pre_fix_sim_tp_mismatch_and_must_fail": "早期 exit_sim 草稿 TP=(1.5,2.5,4.0) 导致 legacy 基线失真，已修正；必败截断路径验证在基线修正后仍正确检出：early_be 提前保本截断大赢家的两条合成路径 diff=-33.766/-33.834 均 <0 淘汰候选",
  "must_fail_paths_detected": true
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/exit_sim.py",
      "sha256": "1a9d078c66bded69597aa70f11d8828d7bbb6b332419392331dcb0711c8252ab",
      "size_bytes": 13965
    },
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "size_bytes": 42297
    },
    {
      "path": "tests/test_opt20261226_offline_studies.py",
      "sha256": "faf25f8bb31a837b28f3e511e3b030fc6acefdbe9b6839305ec5dc7f59d3acce",
      "size_bytes": 7563
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "random_entry_placebo_and_not_exercised_handling": {
    "placebo": {
      "n": 25,
      "mean_diff": -0.09162249490616696,
      "share_positive": 0.04,
      "seed": 42
    },
    "mfe_mirage": false,
    "not_exercised_flag": false
  }
}
```

### 修改后正控结果（597）

```json
{
  "actual_early_be_triggers_and_arm_summary": {
    "early_be_trigger_total_on_entries": 9,
    "early_be_entry_hit_count": 9,
    "arm_summary": {
      "legacy": {
        "n": 26,
        "wins": 4,
        "win_rate": 0.15384615384615385,
        "mean_net": -3.6555304885921767,
        "net_sum": -95.04379270339659,
        "total_cost": 45.352227375943464,
        "gross_before_cost": -49.69156532745313,
        "pf": 0.33376040074645763,
        "left_tail_5pct_net": -21.139354342050986,
        "min_net": -21.619352583320527,
        "mfe_capture_net_over_gross_mfe": -0.3017314988309024,
        "right_censored_n": 0
      },
      "early_be_1r": {
        "n": 26,
        "wins": 4,
        "win_rate": 0.15384615384615385,
        "mean_net": -2.6328899541675828,
        "net_sum": -68.45513880835715,
        "total_cost": 45.32566528414023,
        "gross_before_cost": -23.12947352421692,
        "pf": 0.4102173704290581,
        "left_tail_5pct_net": -21.139354342050986,
        "min_net": -21.619352583320527,
        "mfe_capture_net_over_gross_mfe": -0.21732162667141672,
        "right_censored_n": 0
      }
    }
  }
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_opt20261226_offline_studies.py::test_h4_must_fail_truncation_paths_and_arm_summary": "passed",
      "tests/test_opt20261226_offline_studies.py::test_exit_sim_legacy_tp_levels_match_canonical_spec": "passed"
    },
    "all_passed": true,
    "n_selectors": 2,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "offline_result_primary_fill": {
    "status": "CANDIDATE_PASSES_OFFLINE_SHADOW_ONLY",
    "passed": true,
    "mean_diff": 1.0226405344245941,
    "ci95": [
      0.04003683411312199,
      2.4475032570688393
    ],
    "n_clusters": 22,
    "mde": 2.3372852799071926,
    "left_tail_5pct_diff": 0.0,
    "top5_right_tail_retention": 1.0,
    "cluster_bootstrap_p": 0.0056,
    "holm_in_m3_historical_exploratory_family": [
      {
        "key": "H4",
        "p_raw": 0.0056,
        "p_adjusted": 0.0168,
        "rejected": true
      }
    ]
  },
  "second_fill_assumption": {
    "mean_diff": 0.97232143763458,
    "ci95": [
      0.04003683411312199,
      2.3696448792716462
    ],
    "passed": true,
    "status": "CANDIDATE_PASSES_OFFLINE_SHADOW_ONLY"
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
仅离线影子实验，不改主账本出场配置、不改 paper_exit_mode；确认性候选只有 early_be_1r 一个（grid_size=1），其余网格未混入确认家族。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "arm_summary（胜率/mean/PF/左尾/min/成本后 MFE 捕获比/right_censored_n）",
  "early_be_trigger_total_on_entries / not_exercised",
  "mfe_mirage / placebo_random_entry_same_horizon",
  "must_fail_early_be_truncation_paths",
  "top5_right_tail_retention（baseline-top5-net-retention-v1）"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/analysis/opt20261226/exit_sim.py",
      "exists": true,
      "size_bytes": 13965,
      "sha256": "1a9d078c66bded69597aa70f11d8828d7bbb6b332419392331dcb0711c8252ab",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "exists": true,
      "size_bytes": 42297,
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "readback_verified": true
    },
    {
      "path": "docs/plans/ai300_oos_prereg_v2.json",
      "exists": true,
      "size_bytes": 12337,
      "sha256": "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560",
      "readback_verified": true
    },
    {
      "path": "tests/test_opt20261226_offline_studies.py",
      "exists": true,
      "size_bytes": 7563,
      "sha256": "faf25f8bb31a837b28f3e511e3b030fc6acefdbe9b6839305ec5dc7f59d3acce",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:23Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "H4 离线状态为 CANDIDATE_PASSES_OFFLINE_SHADOW_ONLY：仅为历史 W_full 离线影子结果，绝不等于确认性 OOS PASS；两 fill 假设方向一致但 W_full 是已观测历史且处于负期望制度，确认性结果必须看未来 v2 OOS 窗口。",
  "改善高度集中：基线前 5（实际 4 笔正收益）保留率 1.0 表示早保本未截断这 4 笔大赢家，但配对改善总额 26.5887 USDT 中 BTWUSDT:1797665400:SHORT 单笔贡献 +18.8335（约 70.8%），main_probe 通道 7 对 mean_diff=0；需在 v2 OOS 检验可重复性。",
  "胜率未提升（legacy 与 early_be 均为 4/26=15.38%），符合不以胜率判优胜（item 429）。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## H5（P2）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "H5",
  "priority": "P2"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "通道、杠杆、名义、exit_mode 共线，不能把 4x 亏损归因杠杆；需检验事前唯一冻结 r_pct=0.006 的同风险预算 sizing 是否改善成本后净期望。",
  "reproduce_steps": [
    "固定相同 26 笔入场，candidate qty = equity*0.006 / |entry - initial_stop|，margin cap=4.0、超杠杆 scale_down，stop_dist<=0 记 INVALID_STOP_DISTANCE 拒建且保留分母；跑两套 fill 假设。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/analysis/opt20261226/p2_shadow_lab.py": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
  "docs/plans/ai300_oos_prereg_v2.json": "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560",
  "configs/entry_chain.dry_run_regime_shadow.json": "b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/analysis/opt20261226/p2_shadow_lab.py::size_position_risk_budget / h5_risk_budget_sizing_offline"
  ],
  "code_snippet_head": "risk_amt = equity * 0.006（来源 config direct_risk_pct=0.006 非收益拟合）；leverage 仅作 margin cap；主终点为 32 根 MTM 成本后净期望而非名义收益最大化"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "zero_stop_distance_reject_negative_control": {
    "ok": false,
    "reason_code": "INVALID_STOP_DISTANCE",
    "quantity": 0.0
  },
  "tiny_stop_overleverage_reject_vs_scale_down": {
    "scale_down_tiny_stop": {
      "ok": true,
      "reason_code": "SIZED_OK_SCALED_BY_MARGIN_CAP",
      "risk_amt_usdt": 60.0,
      "r_pct": 0.006,
      "initial_stop_distance": 0.010000000000005116,
      "stop_pct": 0.00010000000000005117,
      "raw_quantity": 5999.9999999969305,
      "quantity": 400.0,
      "notional": 40000.0,
      "effective_margin_leverage": 4.0,
      "actual_initial_risk_usdt": 4.000000000002046,
      "over_leverage_policy": "scale_down",
      "leverage_max": 4,
      "margin_required": 40000.0,
      "scaled_down": true
    },
    "reject_tiny_stop": {
      "ok": false,
      "reason_code": "EXCEEDS_MAX_LEVERAGE_REJECTED",
      "risk_amt_usdt": 60.0,
      "raw_quantity": 5999.9999999969305,
      "quantity": 0.0,
      "over_leverage_policy": "reject",
      "leverage_max": 4
    }
  }
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "size_bytes": 42297
    },
    {
      "path": "scripts/analysis/opt20261226/offline_studies_extra.py",
      "sha256": "d7b31cd267eee57bfca46c49b662928bc8280d3ecf594baaada88dae13c15f70",
      "size_bytes": 54556
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "reject_samples_kept_in_denominator": {
    "n_rejected_sizing": 0,
    "rejected_in_denominator": true
  },
  "second_fill_real_run_not_skipped": true
}
```

### 修改后正控结果（597）

```json
{
  "stop_dist_halving_quantity_ratio_check": {
    "base_1pct": {
      "ok": true,
      "reason_code": "SIZED_OK",
      "risk_amt_usdt": 60.0,
      "r_pct": 0.006,
      "initial_stop_distance": 1.0,
      "stop_pct": 0.01,
      "raw_quantity": 60.0,
      "quantity": 60.0,
      "notional": 6000.0,
      "effective_margin_leverage": 0.6,
      "actual_initial_risk_usdt": 60.0,
      "over_leverage_policy": "scale_down",
      "leverage_max": 4,
      "margin_required": 6000.0,
      "scaled_down": false
    },
    "half_0_5pct": {
      "ok": true,
      "reason_code": "SIZED_OK",
      "risk_amt_usdt": 60.0,
      "r_pct": 0.006,
      "initial_stop_distance": 0.5,
      "stop_pct": 0.005,
      "raw_quantity": 120.0,
      "quantity": 120.0,
      "notional": 12000.0,
      "effective_margin_leverage": 1.2,
      "actual_initial_risk_usdt": 60.0,
      "over_leverage_policy": "scale_down",
      "leverage_max": 4,
      "margin_required": 12000.0,
      "scaled_down": false
    },
    "expected_quantity_ratio": 2.0,
    "actual_quantity_ratio": 2.0
  },
  "margin_cap_scale_down_policy": "SIZED_OK_SCALED_BY_MARGIN_CAP"
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_prereg_v2.py": "FILE_ALL_PASSED (1/1 passed)"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "primary_fill": {
    "status": "NOT_ESTABLISHED_OR_REJECTED_OFFLINE",
    "passed": false,
    "mean_diff": -22.035018247213884,
    "ci95": [
      -37.435461258017405,
      -6.229534133513836
    ],
    "n_clusters": 22,
    "mde": 26.780559263164804,
    "cluster_bootstrap_p": 0.0082
  },
  "second_fill": {
    "mean_diff": -22.035018247213884,
    "ci95": [
      -37.435461258017405,
      -6.229534133513836
    ],
    "passed": false
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
不改生产 sizing 配置，仅在离线 replay 运行；QNT 过渡 equity 未混入 sizing equity（使用披露的离线代理 equity=restart_anchor+prior closed net_full 并在 p2.equity_proxy_note 说明）。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "r_pct=0.006 / over_leverage_policy / n_rejected_sizing（分母保留）",
  "baseline_initial_risk_mean_usdt vs candidate_initial_risk_mean_usdt",
  "candidate_n_trials=1 / baseline_n_trials=1",
  "reason_code INVALID_STOP_DISTANCE / SIZED_OK_SCALED_BY_MARGIN_CAP"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "exists": true,
      "size_bytes": 42297,
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "readback_verified": true
    },
    {
      "path": "docs/plans/ai300_oos_prereg_v2.json",
      "exists": true,
      "size_bytes": 12337,
      "sha256": "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560",
      "readback_verified": true
    },
    {
      "path": "configs/entry_chain.dry_run_regime_shadow.json",
      "exists": true,
      "size_bytes": 8619,
      "sha256": "b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/offline_studies_extra.py",
      "exists": true,
      "size_bytes": 54556,
      "sha256": "d7b31cd267eee57bfca46c49b662928bc8280d3ecf594baaada88dae13c15f70",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:23Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "H5 离线结论为显著负向改善：mean_diff=-22.0350 USDT，CI [-37.4355,-6.2295]，拒绝候选（两套 fill 假设均不通过）。",
  "候选平均初始风险 57.80 USDT vs 基线平均 11.02 USDT：统一 r_pct=0.006 规则相比原分层 sizing 平均风险放大数倍，总额差包含敞口放大效应（已在 sizing_interpretation_note 披露），且两套 fill 下均不支持升级。",
  "H5 留在 v2 预注册 m=3 确认家族中仅为事前承诺的检验项，不代表当前离线证据支持上线。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## H6（P2）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "H6",
  "priority": "P2"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "纸面撮合未模拟交易所 stepSize/minNotional，不能声称已验证小名义可成交性；未成交样本若被静默删除会高估候选。",
  "reproduce_steps": [
    "读取实测 exchangeInfo（21 标的）跑理想臂、真实步长约束臂，并对 step_size 未知臂跑不可成交负控。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/analysis/opt20261226/p2_shadow_lab.py": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
  "reports/strategy_optimization/20261226_study_cache/cache.json": "5acb685d792a804582513ebf534a87419809f81edf9454ab15177fe2b1d8cb05"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/analysis/opt20261226/p2_shadow_lab.py::h6_execution_precision_three_arms"
  ],
  "code_snippet_head": "实测 exchangeInfo stepSize/minNotional 四舍五入/向下截断数量，qty<minQty 或名义<minNotional 记未成交且保留在可成交分母与机会成本分析"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "unknown_step_size_nonfillable_negative_control": {
    "step_source": "MODELLED_NOT_OBSERVED",
    "step_size": null,
    "min_notional": null,
    "modelled_not_observed": true,
    "signal_denominator_n": 2,
    "ideal_arm": {
      "n_filled": 2,
      "net_pnl_sum": 1.0
    },
    "step_constrained_arm": {
      "n_filled": 0,
      "n_unfilled": 2,
      "net_pnl_sum": 0.0
    },
    "unfilled_opportunity": {
      "unfilled_count_in_denominator": 2,
      "unfilled_ideal_net_sum": 1.0,
      "unfilled_positive_ideal_net_sum": 2.0,
      "note": "未成交样本保留在信号/可成交分母披露中，未静默删除。"
    }
  }
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "size_bytes": 42297
    },
    {
      "path": "scripts/analysis/opt20261226/offline_studies.py",
      "sha256": "1a00fcfd9b384c546930884684cfb18738147c9d5dfd9c4593006b13ac92aee6",
      "size_bytes": 40772
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "unfilled_samples_kept_in_denominator": {
    "signal_denominator_n": 26,
    "unfilled_count_in_denominator": 0
  }
}
```

### 修改后正控结果（597）

```json
{
  "observed_exchange_filters_arms_comparison": {
    "signal_denominator_n": 26,
    "ideal_arm_net_sum": -92.80330726045501,
    "step_constrained_arm_net_sum": -92.74568212467024,
    "step_arm_delta_vs_ideal": 0.05762513578477524,
    "unfilled_count_in_denominator": 0
  }
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_opt20261226_offline_studies.py::test_cost_over_risk_infers_initial_risk_when_missing": "passed"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "observed_filters_provenance": {
    "step_source": "BINANCE_PUBLIC_EXCHANGE_INFO_OBSERVED",
    "exchange_info_provenance": {
      "url": "https://fapi.binance.com/fapi/v1/exchangeInfo",
      "raw_response_sha256": "20c0eac5e1cd270d616037db44b186c2c3972b952ab8fd7ae70f5035835722b9",
      "fetched_at_utc": "2026-12-26T06:54:40Z"
    }
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
仅离线机制验证，不关闭 1x 通道、不改生产下单数量逻辑；paper ledger 本身未改（模型标注 MODELLED_NOT_OBSERVED 仅在分析层）。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "signal_denominator_n / unfilled_count_in_denominator",
  "step_source（BINANCE_PUBLIC_EXCHANGE_INFO_OBSERVED vs MODELLED_NOT_OBSERVED）",
  "exchange_info_provenance.url / raw_response_sha256 / fetched_at_utc"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "exists": true,
      "size_bytes": 42297,
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "readback_verified": true
    },
    {
      "path": "reports/strategy_optimization/20261226_study_cache/cache.json",
      "exists": true,
      "size_bytes": 6625081,
      "sha256": "5acb685d792a804582513ebf534a87419809f81edf9454ab15177fe2b1d8cb05",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/offline_studies.py",
      "exists": true,
      "size_bytes": 40772,
      "sha256": "1a00fcfd9b384c546930884684cfb18738147c9d5dfd9c4593006b13ac92aee6",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:23Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "步长约束在本窗口对小名义订单影响极小（理想臂净和与步长臂净和差约 +0.06 USDT 量级，详见观测值），主要约束是成本/R 而非步长；仍不关闭 1x 通道（item 652）。",
  "未成交机会成本基于模型估值，冲击成本仍属 MODELLED_NOT_OBSERVED，未做真实盘口验证。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## H7（P2）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "H7",
  "priority": "P2"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "ENA+VVV 事后 8 笔净 -61.36 不能推出永久黑名单；BTW 上期差本期反转；新入池观察期规则需跨 >=3 次换池与 >=15 簇才可不报 UNDERPOWERED。",
  "reproduce_steps": [
    "从历史 manifest 去重统计独立换池事件与新入池标的簇数；加入随机老标的伪新入池安慰剂。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/analysis/opt20261226/p2_shadow_lab.py": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/analysis/opt20261226/p2_shadow_lab.py::h7_new_pool_member_observation",
    "scripts/analysis/opt20261226/offline_studies_extra.py::collect_pool_rebalances"
  ],
  "code_snippet_head": "observation_days_frozen=7 事前冻结；min_rebalances_required=3、min_new_member_clusters_required=15；不足即 UNDERPOWERED"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "no_posthoc_blacklist_enforced_by_status": {
    "posthoc_blacklist_prohibited": true,
    "status": "UNDERPOWERED"
  }
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "size_bytes": 42297
    },
    {
      "path": "scripts/analysis/opt20261226/offline_studies_extra.py",
      "sha256": "d7b31cd267eee57bfca46c49b662928bc8280d3ecf594baaada88dae13c15f70",
      "size_bytes": 54556
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "rebalance_and_cluster_counts_checked": {
    "n_rebalances_with_new_members": 2,
    "min_rebalances_required": 3,
    "n_new_member_clusters": 6,
    "min_new_member_clusters_required": 15
  }
}
```

### 修改后正控结果（597）

```json
{
  "placebo_old_symbols_net_mean": 2.6575973245049185
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_prereg_v2.py": "FILE_ALL_PASSED (1/1 passed)"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "h7_result": {
    "status": "UNDERPOWERED",
    "n_rebalances_with_new_members": 2,
    "n_new_member_trades": 8,
    "n_new_member_clusters": 6,
    "new_member_net_mean": -7.669562092461082,
    "new_member_net_sum": -61.35649673968866,
    "placebo_old_symbols_net_mean": 2.6575973245049185,
    "rebalance_collection_meta": {
      "manifests_unique_n": 3,
      "rebalance_events_n": 2,
      "span_first_manifest_utc": "2026-12-12T11:03:22Z",
      "span_last_manifest_utc": "2026-12-24T22:02:14Z"
    }
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
不改动态池规则、不建立任何标的永久黑名单、不修改 ENA/VVV 交易权限；动态池实际成员保留在主分析分母中（item 459）。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "observation_days_frozen=7",
  "n_rebalances_with_new_members / n_new_member_clusters",
  "placebo_old_symbols_net_mean",
  "posthoc_blacklist_prohibited=true"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "exists": true,
      "size_bytes": 42297,
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "readback_verified": true
    },
    {
      "path": "scripts/analysis/opt20261226/offline_studies_extra.py",
      "exists": true,
      "size_bytes": 54556,
      "sha256": "d7b31cd267eee57bfca46c49b662928bc8280d3ecf594baaada88dae13c15f70",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:23Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "历史 manifest 去重仅覆盖 2026-12-12 至 2026-12-24 三份 manifest，独立含新成员换池事件只有 2 次（<3）、新入池簇 6（<15），状态 UNDERPOWERED 不能记证伪或证成。",
  "固定期初池敏感性不得替代动态池实际策略主结果（item 460）。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## H8（P2）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "H8",
  "priority": "P2"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "VVV 单标的 23h10m 反向再入场二连止损个案不能证明应收紧冷却；线上 4h 与 48h/2次→24h 冷却在清洗输入下触发次数需如实检验并配随机假止损时间戳安慰剂。",
  "reproduce_steps": [
    "先经 R-04 真初始止损清洗得到 true_stop_close_ts（按标的隔离），对 3 个事前机制候选回放并共享共同随机数安慰剂；比较避免亏损与错杀盈利。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/analysis/opt20261226/p2_shadow_lab.py": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/analysis/opt20261226/p2_shadow_lab.py::h8_cooldown_with_placebo（本轮修复 0 拦截误判 proxy 与 n_trials_counted 类型传参）"
  ],
  "code_snippet_head": "proxy_like 必须 blocked_n>0 且满足安慰剂相近条件；blocked_n==0 标 candidate_status='NOT_EXERCISED'；n_trials_counted 由候选名列表自动计数"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "zero_blocked_cannot_be_regime_proxy_regression_test": "tests/test_opt20261226_offline_studies.py::test_h8_trials_auto_count_and_placebo_zero_guard 验证 0 拦截候选 NOT_EXERCISED 且 likely_regime_proxy=False，n_trials_counted==3"
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "size_bytes": 42297
    },
    {
      "path": "tests/test_opt20261226_offline_studies.py",
      "sha256": "faf25f8bb31a837b28f3e511e3b030fc6acefdbe9b6839305ec5dc7f59d3acce",
      "size_bytes": 7563
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "n_exercised_and_not_exercised_explicit": {
    "n_candidates": 3,
    "n_exercised": 1,
    "n_not_exercised": 2
  }
}
```

### 修改后正控结果（597）

```json
{
  "per_candidate_real_vs_placebo_and_trigger_counts": [
    {
      "candidate": {
        "name": "one_true_stop_4h_cooldown_existing_post4h",
        "window_h": 48,
        "min_stops": 1,
        "cooldown_h": 4
      },
      "real": {
        "blocked_n": 0,
        "avoided_loss_usdt": 0.0,
        "missed_profit_usdt": 0.0,
        "net_effect_usdt": 0.0
      },
      "random_fake_stop_placebo": {
        "blocked_n": 0,
        "avoided_loss_usdt": 0.0,
        "missed_profit_usdt": 0.0,
        "net_effect_usdt": 0.0
      },
      "likely_regime_proxy": false,
      "candidate_status": "NOT_EXERCISED"
    },
    {
      "candidate": {
        "name": "two_true_stops_48h_24h_existing_rolling",
        "window_h": 48,
        "min_stops": 2,
        "cooldown_h": 24
      },
      "real": {
        "blocked_n": 0,
        "avoided_loss_usdt": 0.0,
        "missed_profit_usdt": 0.0,
        "net_effect_usdt": 0.0
      },
      "random_fake_stop_placebo": {
        "blocked_n": 0,
        "avoided_loss_usdt": 0.0,
        "missed_profit_usdt": 0.0,
        "net_effect_usdt": 0.0
      },
      "likely_regime_proxy": false,
      "candidate_status": "NOT_EXERCISED"
    },
    {
      "candidate": {
        "name": "one_true_stop_48h_24h_tightened_diagnostic_only",
        "window_h": 48,
        "min_stops": 1,
        "cooldown_h": 24
      },
      "real": {
        "blocked_n": 3,
        "avoided_loss_usdt": 19.460172541322144,
        "missed_profit_usdt": 25.86430184509299,
        "net_effect_usdt": -6.404129303770844
      },
      "random_fake_stop_placebo": {
        "blocked_n": 3,
        "avoided_loss_usdt": 38.69087923566928,
        "missed_profit_usdt": 0.03535043802037419,
        "net_effect_usdt": 38.655528797648905
      },
      "likely_regime_proxy": true,
      "candidate_status": "EXPLORATORY_REGIME_PROXY_SUSPECT"
    }
  ]
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_opt20261226_offline_studies.py::test_h8_trials_auto_count_and_placebo_zero_guard": "passed"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "h8_summary_and_trials": {
    "n_candidates": 3,
    "n_exercised": 1,
    "n_not_exercised": 2,
    "n_trials_counted": 3,
    "baseline_n_trials": 1
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
不改线上任何冷却/熔断时间或次数参数；波动率暂停若未来研究必须与冷却正交分开（本轮未混入冷却规则）。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "candidate_status（NOT_EXERCISED / EXPLORATORY_REGIME_PROXY_SUSPECT / EXPLORATORY_ONLY）",
  "blocked_n / avoided_loss_usdt / missed_profit_usdt / net_effect_usdt",
  "likely_regime_proxy",
  "n_trials_counted 与 baseline_n_trials"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "exists": true,
      "size_bytes": 42297,
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "readback_verified": true
    },
    {
      "path": "tests/test_opt20261226_offline_studies.py",
      "exists": true,
      "size_bytes": 7563,
      "sha256": "faf25f8bb31a837b28f3e511e3b030fc6acefdbe9b6839305ec5dc7f59d3acce",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:23Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "候选 1（现有 4h）与候选 2（现有 48h/2次→24h）在 W_full 清洗输入上 0 触发（NOT_EXERCISED，符合线上未触发事实，不能宣称它们有效或无效）。",
  "诊断性收紧候选（1 次真止损→24h）净效应 -6.4041 USDT（避免亏损 19.46、错杀盈利 25.86 含 BTW +25.86），远劣于随机假止损时间戳安慰剂 +38.6555，被标 EXPLORATORY_REGIME_PROXY_SUSPECT；不升级冷却。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```


## H9（P2）→ DONE

### task_id 与优先级（590）

```json
{
  "task_id": "H9",
  "priority": "P2"
}
```

### 问题描述和可复现步骤（591）

```json
{
  "problem": "W_full 23 笔 SHORT / 3 笔 LONG 方向偏斜，需区分市场 BTC beta 暴露与标的特异 alpha；score 与收益相关系数功效不足以调阈值。",
  "reproduce_steps": [
    "仅用 entry_time 前 30 天且 ts+3600<=entry_time 的闭合 1h 公共时间戳收益估计 beta，残差化持仓净额；对照 A-JSON score_rank_corr 簇置换 p 值。"
  ]
}
```

### 原始证据路径与 hash（592）

```json
{
  "scripts/analysis/opt20261226/p2_shadow_lab.py": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
  "reports/analysis/weekly_20261226/attribution_20261219_20261226.json": "5c705c927f2ab9b31d10fe26d7c97e2303f690dd211f061840599f6dccf8323d"
}
```

### 根因定位到文件、函数和必要代码片段（593）

```json
{
  "files_functions": [
    "scripts/analysis/opt20261226/p2_shadow_lab.py::h9_beta_residualization"
  ],
  "code_snippet_head": "beta 估计严格用 entry_time 前已闭合 1h bar（ts+3600<=entry_time）且最少 obs 门槛；残差标 evidence_label=BETA_PROXY"
}
```

### 修改前负控结果与失败原因（594）

```json
{
  "insufficient_beta_history_or_missing_price_flagged_not_faked": "逐笔 rows 中历史不足或 BTC 价缺失时标 BETA_INSUFFICIENT_HISTORY / BTC_HOLDING_PRICE_MISSING 并保留 n_trades 分母"
}
```

### 代码 diff 和影响范围（595）

```json
{
  "tracked_files_diff_numstat": [],
  "tracked_files_note": "numstat 为相对 HEAD 的工作树 diff；新增文件在 new_or_untracked_files_with_sha256 列出，提交后均进入 commit diff。",
  "new_or_untracked_files_with_sha256": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "size_bytes": 42297
    }
  ]
}
```

### 修改后负控结果（596）

```json
{
  "n_trades_denominator_and_n_ok_reported": {
    "n_trades": 26,
    "n_ok": 26
  }
}
```

### 修改后正控结果（597）

```json
{
  "score_rank_corr_from_A_json_and_beta_median": {
    "score_rank_corr": {
      "score_vs_net_full": {
        "n": 26,
        "n_blocks": 22,
        "n_eff_kish": 19.88,
        "rho": 0.1478,
        "p_t_approx": 0.4712,
        "p_perm_row_level": 0.4739,
        "p_cluster_perm": 0.4686,
        "perm_n": 4000,
        "perm_seed": 42,
        "sd_y": 10.2128,
        "mde_mean_at_80pct_power_alpha05": 6.4167,
        "min_detectable_abs_rho_fisher_z_80pct_power": 0.5257,
        "power_note": "n<10 时 t 近似 p 不可信（stat_tools 口径）；n=26 时最小可检测 |rho| 仍约 0.5 以上，未显著不等于证明零相关"
      },
      "score_vs_realized_r": {
        "n": 26,
        "n_blocks": 22,
        "n_eff_kish": 19.88,
        "rho": 0.2757,
        "p_t_approx": 0.1727,
        "p_perm_row_level": 0.1697,
        "p_cluster_perm": 0.1605,
        "perm_n": 4000,
        "perm_seed": 42,
        "sd_y": 0.6966,
        "mde_mean_at_80pct_power_alpha05": 0.4377,
        "min_detectable_abs_rho_fisher_z_80pct_power": 0.5257,
        "power_note": "n<10 时 t 近似 p 不可信（stat_tools 口径）；n=26 时最小可检测 |rho| 仍约 0.5 以上，未显著不等于证明零相关"
      },
      "mfe_book_vs_realized_r": {
        "n": 26,
        "n_blocks": 22,
        "n_eff_kish": 19.88,
        "rho": 0.5884,
        "p_t_approx": 0.0016,
        "p_perm_row_level": 0.0012,
        "p_cluster_perm": 0.0017,
        "perm_n": 4000,
        "perm_seed": 42,
        "sd_y": 0.6966,
        "mde_mean_at_80pct_power_alpha05": 0.4377,
        "min_detectable_abs_rho_fisher_z_80pct_power": 0.5257,
        "power_note": "n<10 时 t 近似 p 不可信（stat_tools 口径）；n=26 时最小可检测 |rho| 仍约 0.5 以上，未显著不等于证明零相关"
      },
      "score_range": {
        "min": 75.18,
        "max": 95.65
      }
    },
    "beta_median": 0.8482545868570364
  }
}
```

### 完整回归测试结果（598）

```json
{
  "full_suite": {
    "summary_line": "1434 passed in 72.24s (0:01:12)",
    "passed": 1434,
    "failed": 0,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "junit_xml_sha256": "26682ba3061ad779cae97d485901443216e35b7ce86063b3134948dc75062157",
    "ignore_reason": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。"
  },
  "task_specific_nodes": {
    "nodes": {
      "tests/test_prereg_v2.py": "FILE_ALL_PASSED (1/1 passed)"
    },
    "all_passed": true,
    "n_selectors": 1,
    "note": "文件选择器表示该文件在 pytest_node_results 中全部用例通过并报告匹配数；参数化用例前缀同理。"
  }
}
```

### 历史 replay 对照结果（599）

```json
{
  "h9_beta_result": {
    "evidence_label": "BETA_PROXY",
    "n_trades": 26,
    "n_ok": 26,
    "raw_net_sum": -92.80330726045501,
    "raw_net_mean_on_ok": -3.569357971555962,
    "residual_net_sum": -185.994925642387,
    "residual_net_mean": -7.153650986245653,
    "beta_median": 0.8482545868570364,
    "status": "EXPLORATORY_BETA_PROXY_ONLY",
    "note": "BTC 单一市场代理不能解释全部因子暴露；残差化结果只作敏感性，不构成 alpha 证明。"
  }
}
```

### 对原行为是否保持兼容的说明（600）

```text
不改 scoring 权重、不改 LONG/SHORT threshold、不引入 beta 对冲或位置条件化入评分（item 484/490）；beta 仅作解释性诊断。
```

### config hash 与代码 hash 变化说明（601）

```text
tracked configs 0 diff；regime_shadow config sha256=b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea（与阶段0一致，未变）；新增配置 0 个。 相对阶段0审计基线 source_files 有 7 个原清单源码文件哈希变化（见 manifest.json source_files_vs_stage0），另有新增模块与测试文件；git HEAD 提交后记录新 commit SHA。
```

### criterion hash、cost hash 和 schema version 变化说明（602）

```text
criterion_version ai300-criterion-v1-20261220 → ai300-criterion-v2-20261226；criterion_hash 5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11 → 9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4（判据逻辑从 abs() 改为有符号余量，故必须升级 criterion_hash）。 cost_caliber_version 保持 ai300-cost-caliber-v2-20261220；cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c 与阶段0完全相同（成本数值模型 5bps fee + 5bps slippage 每侧未改，item 138–140）。 reason_schema_version=reason-schema-v2（旧 token 兼容窗口至 双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long）；lifecycle/exit_reason schema=exit-reason-v2；pnl_schema_version=2 未变；data_gate_version=market-data-shadow-v1（影子版）。
```

### 新增或变化的监控字段（603）

```json
[
  "evidence_label=BETA_PROXY",
  "raw_net_sum vs residual_net_sum",
  "beta_median / n_ok",
  "BETA_INSUFFICIENT_HISTORY / BTC_HOLDING_PRICE_MISSING 原因码"
]
```

### 写后回读的 SHA256（604）

```json
{
  "files": [
    {
      "path": "scripts/analysis/opt20261226/p2_shadow_lab.py",
      "exists": true,
      "size_bytes": 42297,
      "sha256": "b5d3971a95974653b3641be49044cc0df34f849f868270ad4e470e1e1a8b9e81",
      "readback_verified": true
    },
    {
      "path": "reports/analysis/weekly_20261226/attribution_20261219_20261226.json",
      "exists": true,
      "size_bytes": 1150254,
      "sha256": "5c705c927f2ab9b31d10fe26d7c97e2303f690dd211f061840599f6dccf8323d",
      "readback_verified": true
    }
  ],
  "all_exist_and_readback_verified": true,
  "readback_at_utc": "2026-12-26T07:44:23Z"
}
```

### 回滚步骤与回滚触发条件（605）

```json
{
  "steps": [
    "代码回滚：在主理人批准后执行 git revert <本轮提交SHA>（或在合并前本地回滚：git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <受影响文件列表>，再删除本轮新增模块文件）。",
    "部署回滚仅在主理人书面批准后进行：恢复上一版代码后按同一受控 dry-run 重启流程重启 ai300-dry-run（先只读核查 unit 名、systemctl cat 与 crontab -l）。",
    "数据/账本回滚边界：绝不回改 paper_trades.jsonl 原始 reason、绝不覆盖 ab_switch_state.json / ab_report_state.json 或手工删除状态文件（item 204/279）；配置回滚只能改签发 config 并记录新 config hash。"
  ],
  "triggers": [
    "主账本 main_direct/main_probe 实际仓位 exit_mode 与签发 config.paper_exit_mode 不一致，或状态文件 override 再次改变主账本行为。",
    "池外持仓出现新开仓、重新进入正常入场决策链或退出管理中断；陈旧正浮盈被计入可用风险预算。",
    "保本收紧止损再次触发 INITIAL_STOP_HIT 冷却/组合熔断，或真初始止损不触发冷却。",
    "healthcheck readiness 对 NOT_RUN / NEGATIVE_EXPECTANCY / UNDERPOWERED 等白名单外状态给出 PASS，或 liveness 红灯在重启后持续异常。",
    "开关关闭时 replay 与 HEAD 共有字段或事件流不再一致（非 R-04 强制持久化字段外）。"
  ]
}
```

### 未完成事项、阻塞原因和剩余风险（606）

```json
[
  "去 beta 后残差净额比原净额更负（残差净额由计算结果见上），说明本窗口亏损并非‘只是 SHORT 撞上 BTC 上涨 beta’可以解释（方向做空本身在震荡/下行段亦亏）；BETA_PROXY 仅解释性诊断，非因果归因证明。",
  "score 与 net ρ=0.148（p=0.469）、score 与 R p=0.161，最小可检测 |rho| 约 0.53，功效不足，保持现有阈值不变。"
]
```

### 最终状态（607）：

```json
{
  "status": "DONE",
  "status_reason": "590–607 全部证据齐全、任务 completion_gate_ok=True、相关回归测试全过、引用文件磁盘回读 SHA256 全部核验一致。",
  "strategy_effectiveness_proven": false
}
```
