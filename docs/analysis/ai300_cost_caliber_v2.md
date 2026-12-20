# AI300 成本口径 v2（`ai300-cost-caliber-v2-20261220`）

> 单一真相源：`src/observability/cost_caliber.py`（`COST_CALIBER_VERSION` / `COST_CALIBER_SPEC` / `cost_caliber_hash()`）。
> 本文件是口径说明；任何字段改动必须升版本、重算哈希并重跑必败样本。

## 1. 为什么有 v2

旧口径 `entry_cost + fee + slippage` 只给一个"全成本"合计，无法回答四个问题：
手续费开/平两侧各多少、滑点是决策价还是成交价、资金费有没有算、maker/taker 档位是什么。
v2 保留旧字段（**deprecated 但保留，不覆盖**），在其旁边增加拆项与独立状态字段。

## 2. 字段与来源

| 字段 | 值 / 来源 | 状态 |
|---|---|---|
| `fee_open` / `slippage_open` | `entry_cost / 2`（账本只有开仓侧合计；`fee_bps == slippage_bps == 5` 常数假设下 50/50 还原） | `ASSUMED_CONSTANT_5BPS` |
| `fee_close` / `slippage_close` | 平仓/减仓行 `fee` / `slippage` 求和 | 账本实测字段（常数假设生成） |
| `fee_rate_open` / `fee_rate_close` | `0.0005`（5bps） | 假设值，非账户真实 tier |
| `maker_taker_open` / `maker_taker_close` | `UNKNOWN` | 账本 `cost_source=constant_assumption`，无成交档位 |
| `fee_schedule_version` | `constant_5bps_assumed_v1` | — |
| `decision_price` | 账本 `entry_price` | 账本字段 |
| `arrival_price` / `spread_bps` | `None`（无盘口快照） | `NOT_RECORDED` |
| `fill_vwap` | 账本 `exit_price`（单腿近似，非多笔成交 VWAP） | 近似 |
| `funding_paid` / `funding_received` | `None`；`funding_events` 只数跨越的 8h 时点 | **`UNKNOWN`（禁止补 0）** |
| `impact_cost` / `participation_rate` | `None` | `MODELLED_NOT_OBSERVED` |
| `partial_fill_qty` / `unfilled_qty` / `cancel_reason` | `None` | `NOT_RECORDED` |
| `borrow_financing` | `NOT_APPLICABLE`（USDT 永续不涉借币；资金费另列） | 显式不适用 |
| `gross_pnl` / `total_cost` / `net_pnl_full` | 独立字段，互不覆盖 | 闭合校验 `gross − total_cost − net = 0` |
| `allocation_method` | `per_position_two_sided_leg_sum`（按持仓汇总两腿；开仓侧 `equal_split_open_leg`） | 已注册 |

## 3. 状态机（fail-closed）

判定顺序（`cost_caliber_audit.evaluate_cost_gate`）：

1. 缺字段 / 缺平仓腿 / 空样本 → `UNKNOWN`（`COST_FIELD_MISSING` / `COST_CLOSE_LEG_MISSING` / `COST_DENOMINATOR_ZERO`）
2. 成本符号或闭合错误 → `CONFLICT`（`COST_SIGN_ERROR`）
3. `|expectancy| / cost_per_trade < 1.0` → `NO_EDGE_OR_COST_BOUND`（`COST_HEADROOM_BELOW_ONE`）
4. 95% CI 跨 0 或块数 < 2 → `NOT_ESTABLISHED`（`CI_CROSSES_ZERO` / `BLOCKS_BELOW_MINIMUM`）
5. 块数 < 10（预注册下限）→ `UNDERPOWERED`
6. 资金费 `UNKNOWN` 且点估计本可 PASS → 降级 `NOT_ESTABLISHED`（`FUNDING_MISSING`）
7. 否则 `PASS`

所有结果带 `reason_code`、`state_version`、`computed_at`、`input_fingerprint`。

## 4. 2026-12-12 窗口回放（强制）

- 43 笔；毛额 +60.65；双边成本 +60.41；净额未舍入 +0.2468；单笔往返成本 1.4048 USDT。
- `cost_headroom = |0.00574| / 1.4048 = 0.0041`，状态 `NO_EDGE_OR_COST_BOUND`，`passes=false`。
- 分块 bootstrap：31 个 `symbol|utc_day` 块，4000 次，seed 42；均值 0.01，95% CI [−3.45, +4.42]。
- 成本敏感性（×0.5/×1.0/×1.5/×2.0）只评估安全边际，不用于反拟合成本参数。

## 5. 必败样本（对应 `negative_controls.json`）

NC-COST-01 分母为 0 → `UNKNOWN`；02 字段缺失 → `UNKNOWN`；03 缺平仓腿 → `UNKNOWN`；
04 毛 1.0/成本 1.4 → `NO_EDGE_OR_COST_BOUND`；05 资金费应计但缺失 → `UNKNOWN` 不补 0；
06 maker 标签与 taker 成交冲突 → `CONFLICT`；07 费用重复记 → 判重失败；08 成本符号错误 → `CONFLICT`；
09 1x 小 R 与 4x 混算 → 必须分组；10 乐观滑点 0 vs 高滑点 → 敏感性差异必须暴露。

## 6. 变更记录

- v1：`entry_cost + fee + slippage` 合计（2026-12-12 前）。
- v2（2026-12-20）：拆项、状态机、`cost_caliber_hash`、healthcheck / health.json 接入；不改历史 v1 字段语义。
