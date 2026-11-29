# 20261129 实施计划：核实报告 + 只修可证伪的缺陷

> 依据：用户提供的 ChatGPT《11-22 窗口亏损归因与风控评审报告》。
> 该报告**自述"未独立复现代码行为"**，因此本文先逐条核实，再决定改什么。
> 分支 `20261129`，VPS `/root/AIBOT`，用户手动重启。

## 0. 三个必须先说清的前提

### 0.1 报告的数字无法用日志复现

报告：30 笔 / 毛亏 −201.78 / 净亏 −169.11 / PF 0.164。

我按 11-22 起的各种窗口与切分键复算，**没有任何组合得到 −169.11**：

| 口径 | n | 净额 | 毛利 | 毛损 | PF |
|---|---:|---:|---:|---:|---:|
| 11-22 起，`net_pnl_full`（正确口径） | 27 | **−163.27** | +33.14 | −196.42 | 0.169 |
| 11-22 起，`net_pnl`（close-only，少建仓成本） | 27 | −141.91 | +35.74 | −177.65 | — |
| 11-22 起，`margin_pnl`（杠杆双计，废弃） | 27 | −530.62 | +127.91 | −658.53 | — |
| 11-21 起 | 34 | −92.39 | +112.52 | −204.90 | 0.549 |

**唯一对得上的是盈利笔 +33.14**。所以报告的亏损总额与笔数不可采信，本计划以自己的复算为基线：**27 笔、−163.27、胜率 7.4%、PF 0.169**。

注意 11-21 起算会得到 −92.39 —— 跨重启点混算会把结果显著美化，这与 11-14 那次「−76.72 被 5 笔旧代码掩盖」是同一类错误。

### 0.2 "实盘准入 NO-GO" 是伪命题

报告给出"实盘 NO-GO"的四条理由。但 AI300 **没有实盘路径**：`exchange_mutation_enabled=False`，`orders_submitted` 启动时初始化为 0 且全程无自增，仓库内不存在交易所下单客户端。

报告说的"实盘结果显示无新开仓、下单数量 0"，那是 **dry-run 的正常状态**，不是异常。它把 paper 账本的分析写成了"实盘准入评审"，属于口径错位。

**因此"是否允许实盘"这个问题不成立**——系统设计上就只跑 paper。真正有意义的问题是"paper 亏损的结构是什么、哪条保护失效了"。

### 0.3 报告的核心 P0 建议违背项目设计原则

报告建议实现 `LONG_TRANSITION_PENDING / READY / PROBE / CONFIRMED` 状态机与"双层阈值机制"。

但仓库里有两处白纸黑字把它列为**禁止项**：

```
src/core/project_spec.py:72      PROJECT_NON_GOALS = (..., "no_complex_watchlist_promotion_chain", ...)
src/core/strategy_philosophy.py:88  PHILOSOPHY_FORBIDDEN_PATTERNS = ["complex_watchlist_promotion_chain", ...]
```

**"复杂的 watchlist 提升链"是本项目明令的非目标与禁止模式。** 报告要求的正是它。

除非用户显式推翻这条设计原则，否则**不实施**。这不是"保守"，是项目自己写的边界。

## 1. 逐条核实结果

| # | 报告断言 | 核实结论 | 证据 |
|---|---|---|---|
| 1 | 敞口上限从未触发（72.5%/83.4%） | **成立**（我算 84.7%/84.7%，限 110%/160%） | 53640 行决策 `entry_context` 扫描，最大 total=0.8473 |
| 2 | `war_fund` 只护实验通道 | **成立** | `run_live_dry_run.py:1917` 用 `_experiment_pnl(experiment_ledgers)`，只累计 `experiment_id` 非空账本。本窗口主通道 17 笔 **−159.09**，实验通道 10 笔 −4.18 → 主通道完全在保护外 |
| 3 | `net_beta` 仅观察 | **成立，且更严重**：`net_beta_exposure_within_limit` **从未被调用**，只 `compute_net_beta_exposure` 把值写进日志 | `grep` 全仓仅 import 与定义，无调用点 |
| 4 | 拒单 `primary_reason` 无信息量 | **成立** | 11-22~11-28 共 **16771** 条，`primary_reason` **100% = `FIB_PA_ARCHITECTURE_WEIGHTS`**，而 `reasons` **100% 含多个标签** |
| 5 | 主通道无 Q2/Q3/Q4 保护 | **成立** | 同上，`experiment_id=None` 的 17 笔走主通道 |
| 6 | `apply_dry_run_decision_controls` 实盘缺失 | **不成立（伪命题）** | 系统无实盘路径，见 §0.2 |
| 7 | LONG 缺 Promotion 闭环 | **不采纳** | 属禁止设计模式，见 §0.3 |
| 8 | 日志缺 `entry_score_source` / `promotion_reason` 等 | **部分成立** | `candidate_reason` 类字段确无；但 `promotion_reason` 属禁止链，不建议加 |
| 9 | 30 笔 / −169.11 | **无法复现** | 见 §0.1 |
| 10 | 反事实 +40.89 是理论上界 | **成立** | 忽略成本与并发约束，不应作为目标 |

## 2. 要修的三项（全部属"补缺失的保护/修统计口径"，不改评分）

### F1 主通道熔断（P0，**改行为**）

当前 `_experiment_pnl` 只累计实验账本，主通道 17 笔 −159.09 不受任何累计亏损保护。

新增配置 `main_channel_war_fund_loss_limit: float = -150.0`，与 `experiment_war_fund_loss_limit` 同量级。当**主通道**（`experiment_id` 为空）累计已实现亏损 ≤ 该值时，阻断主通道新开仓。

- 实现：在 `experiment_entry_circuit_active` 旁新增 `main_channel_circuit_active(...)`，或在现有函数里加一路判定
- 熔断原因写入 reasons（`MAIN_CHANNEL_WAR_FUND_CIRCUIT`），便于审计
- **默认开启**（理由：这是补一条本应存在的保护；当前 17 笔 −159.09 已越过 −150）
- 回滚：配置改 `0`（非负即禁用）

### F2 net_beta 门限落地（P0）

`net_beta_exposure_within_limit` 从未被调用，配置写得像生效、实际完全不判——正是"死配置被当成有效机制"。

新增 `net_beta_enforcement: bool = False`。为 True 时，在开仓前置检查里调用 `net_beta_exposure_within_limit(net_beta_exposure_pct, NET_BETA_EXPOSURE_CAP_PCT)`，不通过则拒绝并写 `NET_BETA_EXCEEDED`。

**默认 False**：打开会改行为，而本窗口从未接近该阈值（历史最大同向 84.7%，cap 是另一个量纲），先让它可被显式启用，并在配置里显式写 `false` + 注释"当前未启用"，避免继续假装生效。

### F3 拒单统计口径（P1，纯新增字段）

`gate_rejections.jsonl` 的 `primary_reason` 恒为 `FIB_PA_ARCHITECTURE_WEIGHTS`，任何按它分组统计的结论都是假象。

- 新增 `reason_tags: list[str]`：`reasons` 去掉架构标记（`*_ARCHITECTURE_WEIGHTS` / `SCORING_ARCHITECTURE_EXPLICIT_*`）后的去重标签
- 新增 `primary_reason_v2`：`reason_tags` 的第一个，空则 `None`
- **不改** `primary_reason`（历史可比性）
- 新增 `scripts/analysis/rejection_breakdown.py`：按 `primary_reason_v2` 与 `reason_tags` 出分布，可直接跑历史日志（对旧行回退到解析 `reasons`）

## 3. 明确不做

| 项 | 理由 |
|---|---|
| Long Promotion Engine / 双层阈值 / 状态机 | `PROJECT_NON_GOALS` 与 `PHILOSOPHY_FORBIDDEN_PATTERNS` 双重禁止 |
| `apply_dry_run_decision_controls` 迁移到实盘 | 无实盘路径 |
| 敞口阈值 1.1/1.6 调低 | 27 笔、最大 84.7%，无证据支持具体数值；调低会直接砍掉当前所有仓位 |
| 止损收窄 / TP1 降到 0.8R | 报告自己证否（收紧止损只影响 5 笔，其余 MFE>2.5R 会亏更深） |
| 反事实 +40.89 作为目标 | 忽略成本，是上界不是预期 |
| 基于 27 笔调任何评分权重 | 样本不足（与 11-21 同结论） |

## 4. 验证要求

1. 全量 pytest 全绿（基线 1209 + 新增）
2. F1 关闭（阈值 0）时，27 笔重放 `action`/`score`/`notional`/`leverage` **逐位不变**
3. F1 开启时，给出"11-22 起 27 笔里，从第几笔开始会被阻断、少几笔、净额变成多少"——**这是改行为，必须量化**
4. F2 默认 False 时零变化；True 时给出会被拒的笔数
5. F3 对历史日志（11-22~11-28）跑一遍 `rejection_breakdown.py`，给出真实的拒绝原因分布（证明 `primary_reason` 之外有信息）
6. 任何"必红"测试：F1 在阈值设为 0 时必须不阻断；设为 −1 时必须阻断

## 5. 上线

- 分支 `20261129`，推送
- VPS `git fetch` + 切分支 + 用户手动重启
- F1 默认开启（行为变更，已量化）；F2 默认关闭
