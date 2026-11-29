# 20261121 日志瘦身计划

> 目标：日志从 **429 MB / 21 天（约 20 MB/天）** 降到 **~130 MB（约 6 MB/天）**，减 70%。
> 硬约束：**不得破坏现有分析脚本的可运行性**。每个"停写"的文件都必须先确认无读取方，或同步改读取方。

## 0. 现状盘点（本地 `logs/2026-11`，21 天）

| 文件 | 总量 | 单日 | 写入点 | 读取方 |
|---|---:|---:|---|---|
| `decisions.jsonl` | **175 MB** | 8.3 MB | `DecisionAuditWriter` | 多处分析（必需） |
| `attribution.jsonl` | **170 MB** | 8.1 MB | 同上 | **仅 `attr_20261018.py` 取一个 stop_pct** |
| `order_drafts.jsonl` | 47.6 MB | 2.3 MB | 同上 | **无** |
| `runtime.out.*.log` | 31.9 MB | 1.5 MB | stdout 重定向 | 人看 / 排障 |
| `gate_rejections.jsonl` | 6.6 MB | 0.3 MB | 同上 | `funnel_recount` / `restart_attribution` |
| `gate_rejections.csv` | 3.8 MB | 0.2 MB | 同上 | **无（与 jsonl 重复）** |
| `paper_*`（3 个） | 2.9 MB | — | `PaperTradingLedger` | 账本分析（必需） |
| `near_misses.jsonl` | 1.9 MB | 0.09 MB | `DecisionAuditWriter` | 5 个脚本（必需，唯一 `opposition_dist_r` 来源） |
| `scout_decisions.jsonl` | 0.7 MB | 0.03 MB | 同上 | **无** |
| `summary.json` / `health.json` | 0.4 MB | — | 主循环 | 报告（必需） |

## 1. 核心发现：attribution 是 decisions 的完全冗余副本

- `attribution.jsonl` 每行 2560 B，其中 **`decision` 字段占 89.1%（2281 B）**，内嵌完整决策快照。
- 其 `decision.metadata.entry_context` 与 `decisions.jsonl` 的 `entry_context` **19 个键完全同构，值逐位相同**（已抽样核对 `stop_pct = 0.009673041092425097` 两处一致）。
- 唯一的真实消费者 `scripts/analysis/attr_20261018.py::load_stops` 只取 `decision.symbol` + `decision.metadata.entry_context.stop_pct`，用于算 per-symbol 中位止损。

**结论：170 MB 只为传递一个已在 `decisions.jsonl` 里的值。**

## 2. 处置清单

### A. 停写（无读取方，或已改读取方）

| 文件 | 前置动作 |
|---|---|
| `attribution.jsonl` | **先**把 `attr_20261018.py::load_stops` 改为读 `decisions.jsonl`（`row["entry_context"]["stop_pct"]`），并保留 attribution 作为 fallback（历史目录仍有该文件） |
| `order_drafts.jsonl` | 无 |
| `gate_rejections.csv` | 无（jsonl 保留，CSV 是重复视图） |
| `scout_decisions.jsonl` | 无 |
| `s1_core` **字段**（非文件） | 无（234 B/行，占 decisions 4.6%） |

### B. 瘦身（保留能力，去冗余）

| 对象 | 现状 | 处置 |
|---|---|---|
| `decisions.jsonl` 的 `warmup` 字段 | 132 B/行，每行值相同（240/240/240/240） | 只在该文件**首行**写一次，其余写 `null`；或整体移除并改记为日级 `health.json` |
| `component_points_v2_meta.volatility_regime_gauss_v2` | 3 个 sigma 的敏感性中间值（~150 B/行） | 移除；`volatility_regime_clip_v1` 主值保留 |
| `score_detail.diagnostics` 的固定字段 | `cost_bps_used_by_score` / `geometry_version` 每行恒定 | 保留（各 20 B，不值得动） |

### C. runtime 日志精简（**第二大收益**）

当前 5625 行/6h，其中：

| 行型 | 占比 | 处置 |
|---|---:|---|
| `K线预热: source=... ready=True` | 10.7% | **删**（每标的每根重复，零信息） |
| `K线价格(15m): open=...` | 10.7% | **删**（`decisions.kline` 已有） |
| `风险检查: liquidity_ratio=...` | 10.7% | **删**（`decisions.liquidity_ratio` 已有） |
| `评分明细: score=...` | 10.7% | **删**（`decisions.score_detail` 已有） |
| `规则上下文: side=...` | 10.7% | **删**（`decisions.entry_context` 已有） |
| `HOLD归因: entry chain action does not allow` | 10.6% | **删**（固定字符串） |
| `决策原因: ...` | 10.7% | **删**（`decisions.reasons` 已有） |
| `调度等待` / `本轮扫描完成` / `当前权益` / 启动预热 | ~2% | **保留**（运维需要） |
| 异常 / `WARN` / `ERROR` / `SIZING_TRACE_ASSERT` | 少量 | **保留** |

新增配置 `log_profile: "full" | "lean"`。`lean` 下只打：`process_start`、`交易对宇宙`、`启动预热完成`（一行汇总）、`当前权益`、`本轮扫描完成`、`调度等待`、所有 `WARN/ERROR/异常`、以及 `orders_submitted` 汇总。

## 3. 配置

新增 `log_profile: str = "full"`（代码默认保持 full，避免影响其他 17 个配置），生产 `regime_shadow.json` 显式写 `"lean"`。

## 4. 验证要求

1. **分析脚本必须仍可运行**：改完后依次跑
   - `python scripts/analysis/attribution_20261114.py --since-utc 2026-11-14T00:00:00 --since-restart`
   - `python scripts/analysis/funnel_recount_20261031.py`（若支持本地日志）
   - `python -c "from scripts.analysis.attr_20261018 import load_stops; print(len(load_stops()))"`
   三者都必须成功，且 `load_stops()` 返回的标的数不得下降。
2. **新旧日志都能读**：历史目录仍有 attribution/order_drafts，读取方必须向后兼容（有则用、无则跳过），不得 KeyError/FileNotFoundError。
3. `lean` 模式下单日日志量对比：用同一份历史日志无法直接预演 runtime 缩减，但必须给出**行数减少比例**的实测（对 11-19 那天的日志按新过滤规则重放，统计保留行数）。
4. 全量 pytest 全绿。
5. `log_profile="full"` 时行为与现在逐位一致（文件、内容、行数）。

## 5. 不做

- 不删历史日志（用户自己决定何时清理；本次只改写入侧）
- 不动 `near_misses.jsonl`（唯一 `opposition_dist_r` 来源）
- 不动 `paper_*`（账本）
- 不动 `gate_rejections.jsonl`（漏斗分析依赖）
- 不改 `component_points_v2` 主字段（4 个分析脚本在用）
