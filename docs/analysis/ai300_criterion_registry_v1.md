# AI300 确定性判据注册表 v1（`ai300-criterion-v1-20261220`）

> 单一真相源：`src/observability/criterion_registry.py`（`CRITERIA` / `CRITERION_VERSION` / `criterion_hash()`）。
> 规则：判据只有在**必败样本上真实变红过**才标 `VERIFIED`；从未变红的一律 `UNVERIFIED`（任务书 §12.3）。

## 1. 判据台账

| ID | 风险 | 输入 | 预期 | 必败样本 | 生命周期 |
|---|---|---|---|---|---|
| C-SAFE-01 | P0 安全边界 | `exchange_mutation_enabled`, `orders_submitted` | 必须 False / 0；否则 fail-closed | NC-SAFE-01 | 由 healthcheck 每次校验 |
| C-COST-01 | P1 成本余量 | expectancy, CI, cost_per_trade, n_blocks | headroom≥1 且 CI 不跨 0 且块数达标才 PASS；分母 0 → UNKNOWN | NC-COST-01 | 每次成本闸门回放 |
| C-DATA-01 | P1 数据完整性 | file state, .filepart, size, 末行解析, 空集回执 | 0 字节无回执 / .filepart / 截断 → 非 EMPTY_VALID | NC-DATA-01 | 每次扫描 |
| C-DEN-01 | P1 分母冻结 | frozen members, N/M/K/J | N = M + K + J；冻结分母不可重算 | NC-DEN-01 | 每次指标签发 |
| C-STAT-01 | P2 统计口径 | n_trades, n_clusters, n_eff, MDE | 簇级 bootstrap/置换；CI 跨 0 → NOT_ESTABLISHED；MDE 超目标 → UNDERPOWERED | NC-STAT-05 | 每次统计报告 |
| C-RISK-01 | P1 止损口径 | exit/stop price, gross, fees, risk | fill_vs_stop 单列；禁止把 cost_over_risk 混称 0.43R 滑点 | NC-RISK-01 | 每次止损归因 |
| C-POOL-01 | P1 交易池版本 | universe hash/version, 逐笔 symbol, entry_time | 43/43 池内且入场不早于窗口起点 | NC-POOL-01 | 每次窗口回放 |
| C-COOL-01 | P2 冷却规则 | 48h 止损计数, 最新止损, 入场时刻 | 计数≥2 且入场 < 最新止损+24h 才拒；原因码受控 | NC-COOL-03 | 每次逐笔回放 |
| C-READBACK-01 | P1 产物完整性 | write/read receipt, sha256, run_id | 写端/读端一致且 run_id 匹配，否则 CONFLICT | NC-DATA-05 | 每轮管线 |

## 2. 生命周期与治理

- 便宜判据（数据/读回/安全）：3 轮未变红即按预注册降级复核；昂贵判据（统计/出场 OOS）：10 轮。
- 判据到期、输入版本、数据源或 schema 变化 → 触发重新验证（`criterion_version` 升级并重跑旧基线与全部必败样本）。
- 历史报告永远保留原判据结论；新判据不得覆盖历史 verdict。
- 每次管线运行在 `reports/strategy_optimization/<run_id>/negative_controls.json` 的 `criterion_registry` 中回填 `last_true_red_at` 与 `status`。

## 3. 2026-12-20 运行结果

- 52 条负控全部按预期变红（cost/data/denominator/stat/risk/pool/cooldown/safety 八类）。
- 9 条判据全部 `VERIFIED`（每条至少一个必败样本实测变红，证据在 `negative_controls.json`）。
- 说明：`VERIFIED` 只表示"判据能红"，不表示策略有效；策略 verdict 仍为 `NO_EDGE_OR_COST_BOUND`。

## 4. 禁止事项

- 不得把 `UNKNOWN` / `NOT_RUN` / `STALE` / `CONFLICT` / `UNDERPOWERED` 映射成 `OK` 或 `PASS`。
- 不得运行时随意改阈值；判据变更必须生成新 `criterion_version`。
- 不得在负控未变红时把判据当有效防线。
