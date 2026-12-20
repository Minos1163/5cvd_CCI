# AI300 策略优化与工程闭环 · 最终报告（20261220T151001Z-59576e4f）

- 生成时间（UTC）：2026-12-20T15:10:52Z　分支：`59576e4`　git_dirty：True
- 工程状态 `engineering_status`：**COMPLETED**　策略结论 `strategy_verdict`：**NO_EDGE_OR_COST_BOUND**
- 成本口径：`ai300-cost-caliber-v2-20261220`（hash `db59af8274e3b10e…`）；判据：`ai300-criterion-v1-20261220`

## 1. 基线复现与逐字段差异
- 窗口 2026-12-12 11:03:22 UTC 起；43 笔已平仓（重启前 3 笔单列 / 未平仓 0 笔）。
- 毛额 **60.6547** / 双边成本 **60.4079** / 净额未舍入 **0.246784**（显示 0.25），闭合残差 0.0。
- 逐字段对照：36/36 匹配；不匹配项：[]。
- 46 笔账本合计 +0.03 与 43 笔策略净额 +0.25 的差 −0.22 = 重启前 3 笔（已单列，不计入 43 笔分母）。

## 2. 成本模型与成本余量
- `cost_headroom` = **0.0041**（原始 0.004085284551193203），状态 **NO_EDGE_OR_COST_BOUND**，`reason_code=COST_HEADROOM_BELOW_ONE`，`passes=False`。
- 单笔往返成本 1.4048 USDT；成本占毛利 0.9959；期望 95% CI [-3.45, 4.42]（31 个 `symbol|utc_day` 块，4000 次）。
- 覆盖：手续费（开/平分列，常数 5bps 假设）、滑点（5bps 假设）、建仓/平仓腿；**资金费 `UNKNOWN`（不补 0）**、冲击成本 `MODELLED_NOT_OBSERVED`、maker/taker 真实档位 `UNKNOWN`、未成交/撤单 `NOT_RECORDED`、借贷 `NOT_APPLICABLE`。
- 负控：成本分母置 0 → `UNKNOWN`；缺字段/缺平仓腿/符号错误/重复计费/1x 小分母均已单列并变红。

## 3. 止损三拆与路径口径
- 16/16 止损 `price == stop_price`（fill_vs_stop=0），状态 PASS；3–4x 组毛额≈−1R（within_tol=True），净 R 超出部分由 `cost_over_risk` 解释。
- 1x 组 n=10，成本/1R 区间 [0.1922, 0.3998]，与 3–4x 不可直接比 R。
- 旧 `stop_slippage_r` 中位 0.4257 标注为 `NOT_EXECUTION_SLIPPAGE`；路径 MAE ≤ −1R：实际在场区间 4/16，反事实入场后 8h 口径 13/16。
- `mfe_in_position` 与 `mfe_counterfactual_after_exit` 分列；T+2/4/8h 以入场时点为锚并标注 counterfactual；盘中触价标 `UNVERIFIED_INTRABAR`。

## 4. Universe 版本与逐笔校验
- `universe_version` = `market_cap_rank+min_quote_volume_24h=50000000@sampled_at=2026-12-12 11:03:17 UTC`；members_hash `8391d6a4ed34d4c5…`；池 20 只。
- 43/43 笔在池内且入场晚于窗口起点：PASS（UNIVERSE_OK）；窗口内池版本数 1。
- 带内保留 ['XMRUSDT', 'XLMUSDT', 'UNIUSDT', 'TAOUSDT', 'PAXGUSDT']；被剔 ['TRXUSDT', 'XAUTUSDT', 'CCUSDT', 'HBARUSDT', 'QNTUSDT']；跨窗口 `NOT_COMPARABLE`；QNT 存量仓位单列不自动平仓。

## 5. 统计、分数与 AB
- 43 笔 / 31 簇 / n_eff 26.8；块分布 {1: 20, 2: 10, 3: 1}；持仓重叠率 0.0277；MDE 6.6208 vs 目标 1.4048（underpowered=True）。
- 期望 CI [-3.45, 4.42] 跨 0；PF 1.001 CI [0.299, 2.832]。
- score ρ=-0.031，簇级置换 p=0.8528（逐笔 p≈0.846 仅参考）；阈值锁定未调参。
- 集中度：剔除 top-3 UTC 日后净额 -41.59；top-5 日 -47.62；BTW+LTC -101.07（0.606 总净亏，诊断项）。
- AB：配对 37（相同 25 / 分歧 12 = 6 正 6 负），差值和 -54.6，worst3 贡献 -64.94，其余 10.34；符号翻转 p=0.2344 → **NOT_ESTABLISHED**（不可裁决）。
- 冷却：逐笔回看 48h 同标的止损次数最高 1、触发 0（与代码/日志自洽）；收紧规则的被拦净影响 -2.23（含 BTW 12-20 01:00 +25.86）。

## 6. 负控与测试
- 负控：预期 52 条，按预期变红 52 条，全部通过=True。
- 测试：passed 1353 / failed 0 / skipped 1 / not_run 0（命令见 execution.log）。
- 读回：MATCH（写端/读端 SHA-256 一致，按 run_id 直读）。

## 7. 结论与未决项
- **工程结论**：COMPLETED —— ALL_CHECKS_PASSED。
- **策略结论**：NO_EDGE_OR_COST_BOUND —— 尚未证明存在可覆盖双边成本的稳定边际；保持 PAPER / dry-run，不据此窗口调参或放行 LIVE。
- 未决/阻塞：资金费与真实 maker/taker/冲击成本未观测（`UNKNOWN` / `MODELLED_NOT_OBSERVED`）；样本仅 43 笔 / 31 簇，MDE 大于目标效应；OOS 窗口尚未产生，预注册已签发（`docs/plans/ai300_oos_prereg_v1.md`），OOS verdict 为 `NOT_RUN`。
- 参数未动：direct_threshold=82.0、止损、杠杆、冷却、交易池、legacy 主账本、Q4 防御退出全部保持原值。

## 8. 本轮修改文件
- 新增：`src/observability/cost_caliber.py`、`src/observability/criterion_registry.py`、`scripts/analysis/opt20261220/*`、`tests/test_strategy_optimization_20261220.py`、`docs/analysis/ai300_cost_caliber_v2.md`、`docs/analysis/ai300_criterion_registry_v1.md`、`docs/plans/ai300_oos_prereg_v1.md`（+ `.json`）。
- 修改：`scripts/run_live_dry_run.py`（health.json v2）、`scripts/vps_dry_run_healthcheck.py`（成本闸门 + health 校验）、`scripts/analysis/stat_tools.py`（12-12 窗口上界、簇级置换、n_eff、MDE）、`scripts/analysis/cost_headroom.py`（12-12 窗口与 12-05 上界）、`tests/test_negative_controls.py`（单 run 上界）。
- 回滚：上述新增文件删除即可；修改文件按 git diff 逐文件回滚；无历史 run 目录被覆盖。
