# AI300 样本外预注册 v1（`ai300-oos-prereg-v1`）

> 状态：**已签发、未读取任何 OOS 结果**。机器可读版本：`docs/plans/ai300_oos_prereg_v1.json`（同字段，含 `prereg_hash`）。
> 签发时间：2026-12-20T00:00:00Z（UTC）。在下一独立窗口数据产生前锁定；修改主假设或判定线必须另起版本并把本轮标为探索性。

## 0. 不可变更声明

- 本文件签发后，主假设、唯一主变量、目标效应、判定线与分母规则**不可修改**。
- 若需修改：新建 `v2`，旧版本保留；使用旧版本的窗口仍按旧判定线出结论。
- 本轮（12-12 窗口）是**规则选择/探索样本**，不得当作 OOS；下一窗口必须与 12-12 窗口完全不重叠。

## 1. 窗口与数据

| 字段 | 值 |
|---|---|
| 样本起止 | 下一独立 `process_start` 起，至其后第 8 个完整 UTC 日或下一次重启（取先到者） |
| 时区 | UTC（机器主时间）；BJT 仅展示 |
| 市场状态 | 全市场状态，不筛行情；分层只允许用当时已知信息 |
| Universe | 以该窗口起点 manifest 的 `resolved_symbols` 为准，记录 `universe_version` 与 `universe_members_hash` |
| 数据源 | Binance USDT 永续公开 K 线（15m 决策/路径）；`paper_trades.jsonl` / `decisions.jsonl` / `run_manifest-*.json` |
| 数据版本 | schema v2；窗口内若池/成本模型/判据任一升级 → 切分窗口并标 `NOT_COMPARABLE` |

## 2. 分母与过滤（预注册）

- **信号分母**：窗口内满足候选扫描条件的全部事件（`decisions.jsonl` 中进入评估的 symbol×bar）；首次生成即冻结成员 ID、过滤条件、时间与 hash。
- **绩效分母**：窗口内开仓且已平仓持仓（`entry_time >= window_start`）；重启前开仓、窗口内平仓的持仓单列，不计入绩效分母。
- 剔除规则：不剔除任何已平仓交易；`UNKNOWN`/`NOT_RUN` 单列，不并入成功或失败；四格账 `启动 N / 到终点 M / 中途退出 K / 未判 J` 必须闭合。
- 重复 `position_id` 去重并记录重复事件；同一交易只允许一个键。

## 3. 成本模型（冻结）

- `cost_caliber = ai300-cost-caliber-v2-20261220`，`cost_caliber_hash` 见 JSON。
- 成交价格锚点：bar 收盘生成信号，成交锚点按现行 `kline_align=ON` + `post_close_delay_seconds=10` 的延迟价格规则。
- 手续费/滑点：账本常数 5bps + 5bps（maker/taker 真实档位 `UNKNOWN`）；资金费 `UNKNOWN`（不补 0）；冲击 `MODELLED_NOT_OBSERVED`。
- 主指标：持仓级 `net_pnl_full`（USDT/笔）与 `cost_headroom = |mean(net_pnl_full)| / mean(total_cost)`。

## 4. 假设与唯一主变量

每个假设只有一个主终点；其余为探索性指标；多重检验用 Holm（家族错误率 0.05），主假设优先。

| ID | 研究问题 | 唯一主变量 | Control | Treatment | 主终点 | 目标效应 / 判定线 | 失败方向 |
|---|---|---|---|---|---|---|---|
| H1 | 扣完整成本后持仓级期望是否为正且覆盖成本 | 无（观测） | 现行 legacy 主账本 | — | `mean(net_pnl_full)` 与 `cost_headroom` | `cost_headroom ≥ 1` 且 95% 簇级 CI 不跨 0 | `cost_headroom < 1` 或 CI 跨 0 |
| H2 | score 是否有 OOS 排序能力（控制 regime 后仍有增量） | score 排名 | 无 score 排序 | score 排序 | score vs 净额 Spearman（簇级置换） | `|ρ| ≥ 0.15` 且簇级 p < 0.05；控制 regime 后仍同向 | ρ 不显著或控制后消失 → 状态代理 |
| H3 | `trend_capture` 是否改善净收益分布 | 出场规则 | `legacy` | `trend_capture` | 配对净收益差（簇级 bootstrap CI） | 差值中位 > 0 且 95% CI 下界 > 0 | CI 跨 0 或方向为负 |
| H4 | 保本/移动止盈候选是否改善捕获率且不显著增加左尾 | 保本触发定义（单一预注册值） | 现行保本 | 候选保本 | 配对净收益差与 5% 分位亏损 | 净收益差 CI 下界 > 0 且左尾不恶化 | 左尾显著恶化或净收益变差 |
| H5 | 相同风险预算下通道/杠杆是否有独立净收益差异 | 通道（同风险预算） | 3–4x 主通道 | 1x `q1_trend_launch` | 风险标准化净收益差 | 差 CI 下界 > 0 | CI 跨 0 或方向为负 |
| H6 | 1x 小风险金额通道是否因成本地板结构性负期望 | 通道成本地板 | 关闭 1x 通道 | 开启 1x 通道 | 1x 净期望与 `cost_over_risk` | 1x 期望 > 0 且 `cost_over_risk` 中位 < 0.15 | 期望 ≤ 0 或成本/风险过高 |
| H7 | BTW/LTC 亏损是可复现条件还是集中噪声 | 标的准入条件（预注册条件） | 保留 | 剔除/条件化 | 剔除后窗口净额与条件命中率 | 条件命中率在独立窗口可复现且剔除后净额改善 CI 下界 > 0 | 不可复现或仅少数日期贡献 |

## 5. 统计协议（冻结）

- 聚类单位：`symbol|utc_day`（与 12-12 窗口一致）；报告 `n_trades`、`n_clusters`、`n_eff`（Kish）、持仓重叠率、最大簇占比。
- Bootstrap：按簇整块重抽，4000 次，seed 42，α=0.05。
- 置换：**簇级**置换（块大小保持，4000 次）；逐笔置换仅作参考，禁止当唯一检验。
- 显著性水平 0.05；目标功效 0.80；最小有意义效应 `target_effect = 1.4048 USDT/笔`（覆盖一次往返成本）。
- MDE 由 `(z_{1-α/2}+z_power)·sd/√n_eff` 计算；MDE > target_effect → `UNDERPOWERED`。
- 停止规则：窗口结束或达到预注册样本量即停止；不因中途结果延长窗口。
- 多重检验：登记测试假设总数；主假设 H1 优先；次要假设用 Holm 校正。

## 6. 预注册敏感性

- 剔除盈利最高的 3 个 UTC 日、5 个 UTC 日；
- 剔除 top-3 / top-5 单笔交易；
- leave-one-symbol-out；top-loss-symbol / top-profit-symbol；
- BTW+LTC 合并诊断（只作诊断，不作正式绩效）；
- 成本敏感性：手续费/滑点/资金费/冲击分别 ×0.5/×1.0/×1.5/×2.0。

## 7. 运行纪律

- 时间顺序切分，不随机打乱；持仓跨切分边界采用 embargo/purge。
- 同一窗口必须使用同一数据快照、代码版本、判据版本。
- 不根据第一轮 OOS 结果反复改候选；候选失败后新建版本并等新窗口。
- 代码/配置/依赖 hash、随机种子、运行脚本 hash 必须写入本轮 manifest。

## 8. 版本与签发

- `criterion_version = ai300-criterion-v1-20261220`
- `cost_caliber = ai300-cost-caliber-v2-20261220`
- 签发人：AI300 研发闭环执行代理（WorkBuddy）；签发时间：2026-12-20T00:00:00Z
- `locked_at`：首次 OOS 运行启动时写入；`prereg_hash = a1dfa644dde08a7a12f8fb48d9fd49e6a48258c34e819d0c20928747fff38911`
