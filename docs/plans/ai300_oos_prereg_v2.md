# AI300 OOS 预注册 v2（2026-12-26 锁定）

- `prereg_version`: `ai300-oos-prereg-v2-20261226`
- `locked_at`: `2026-12-26T06:49:10Z`（unix `1798267750`）
- `prereg_hash`: `82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730`
- 签发时已观测账本截止 `timestamp=1798257622`（2026-12-26 12:00:22 BJT）；**本预注册在任何 OOS v2 窗口数据产生或读取之前锁定**。
- v1 预注册文件保持不变（SHA256 见 JSON `v1_reference_sha256`），本文件并列新增，不覆盖历史。

## 1. 安全与运行时硬约束
- PAPER/dry-run only：`orders_submitted=0`、`exchange_mutation_enabled=false`、`live_permission=false`。
- 主账本 exit_mode 锁定：`main_ledger_exit_mode_guard=LOCKED_TO_CONFIG`，`paper_exit_mode_override` 仅作 shadow 建议。
- 判据版本 `ai300-criterion-v2-20261226`，criterion_hash=`9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4`，cost_caliber_hash=`db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c`。
- 不改任何生产策略参数（direct_threshold、止损/止盈宽度、杠杆、冷却、标的池、费率/滑点常数一律不动）。

## 2. H1 有符号成本余量判据（与 cost_rules.COST_PASS_RULE_TEXT 逐字一致）

cost-sign-rule-v2-20261226 有符号成本余量规则（signed cost-headroom rule）: PASS 当且仅当以下全部同时成立 (PASS iff ALL hold simultaneously): (1) mean>0 且 ci_low>0 且 ci_high>0（95% CI 不跨 0 且下界严格大于 0; ci_low==0 不 PASS）; (2) signed_headroom = mean/cost >= min_headroom（默认 1.0）; (3) n_blocks >= min_blocks（默认 MIN_BLOCKS=10, symbol|utc_day 簇数; 9 簇必 UNDERPOWERED）; (4) 若提供 mde 则 mde <= target_effect（默认 DEFAULT_TARGET_EFFECT_USDT=1.4048）; (5) 若 funding_required=True 则 funding_status ∈ {MEASURED_OK, STRESS_BOUND_OK, NOT_APPLICABLE_PROVEN} （funding UNKNOWN / NOT_RECORDED / None 不放行）。状态优先级 COST_STATUS_PRIORITY（UNDERPOWERED 分块数与 MDE 两段触发，精确判定顺序如下）: 1) INVALID_INPUT（NaN/inf/负 cost/负 n_blocks/负 n_positions 等非法输入） -> 2) UNKNOWN（cost 缺失 COST_INPUT_MISSING / 为 0 COST_DENOMINATOR_ZERO / n_positions<=0 / expectancy 缺失或 NaN） -> 3) UNDERPOWERED（n_blocks<min_blocks, reason=BLOCKS_BELOW_MINIMUM） -> 4) UNKNOWN（块数达标但 CI 缺失, reason=CI_MISSING） -> 5) NEGATIVE_EXPECTANCY（ci_high<=0, reason=NEGATIVE_EXPECTANCY） -> 6) NO_EDGE_OR_COST_BOUND（mean<=0 且 ci_high>0 时 reason=NEGATIVE_EXPECTANCY；或 mean>0 且 signed_headroom<min_headroom 时 reason=COST_HEADROOM_BELOW_ONE；点估计证伪先于 MDE 判定） -> 7) UNDERPOWERED（mde>target_effect, reason=MDE_ABOVE_TARGET） -> 8) NOT_ESTABLISHED（ci_low<0<ci_high reason=CI_CROSSES_ZERO 或 ci_low==0 reason=CI_LOWER_NOT_POSITIVE；或 funding_required 且 funding_status 非预注册允许值 reason=FUNDING_RULE_NOT_SATISFIED） -> 9) UNKNOWN（funding_required 且 funding_status 为 UNKNOWN/NOT_RECORDED/None, reason=FUNDING_MISSING） -> PASS。输出 cost_headroom 与 signed_headroom 均为有符号 mean/cost 全精度浮点；abs_cost_ratio_diagnostic = abs(mean)/cost 仅作诊断，绝不参与 passes 或 readiness/LIVE 判定；所有 UNKNOWN / INVALID_INPUT / 非 PASS 状态 passes=False，passes 严格等于 status==PASS。

### funding 预注册规则
- 实测路径：若账本含 funding 实测记录则按实测资金费净额纳入净额与成本复核（funding_status=MEASURED_OK）。
- 压力上界路径：对每个跨越 8h 资金费时点的持仓，按 |名义价值| * 0.0003（3bps/8h）在最不利方向（永远计为额外成本，正 funding 收益不计）重算压力净额，压力净额下仍满足 mean>0/ci_low>0/signed_headroom>=1 则 funding_status=STRESS_BOUND_OK。
- 不适用证明：所有持仓 open_time 与 close_time 落在同一 8h 资金费区间 [00:00,08:00),[08:00,16:00),[16:00,24:00) UTC 内则记 NOT_APPLICABLE_PROVEN 并附时间戳审计。
- 缺失处理：funding_required=True 时 funding_status 为 UNKNOWN/NOT_RECORDED/None 或不在白名单 -> 不 PASS。

## 3. OOS 窗口、停止规则与簇口径
- 起点：start_ts = 首个满足 open_time >= max(locked_at_unix, v2_restart_process_start_unix) 的 15m bar open_time（左闭）。
- 重启身份：v2_restart_process_start_unix 取分支 20261226 代码在 VPS 重启后第一条 runtime.out process_start 行的时间戳（UTC），写入 run_manifest 并与本预注册 hash 绑定。
- 长度：end_ts = start_ts + 14 * 86400（entry_time 左闭右开 [start_ts, end_ts)）；读数时点：readout_ts = end_ts + 48*3600（最长持仓 max_hold_bars=32 根 15m = 8h，48h 宽限充分闭合；届时仍未闭合者按 end_ts 收盘价 MTM + 10bps 假设平仓成本计入，并单列标记 ADMIN_MTM_FALLBACK）。
- 停止规则：固定行政窗口：禁止因显著而提前停读、禁止因不足功效而事后延长窗口；14 天到期 + 48h 宽限后一次性读确认性结果；窗口内只允许 liveness/readiness 非确认性监控（INTERIM_MONITOR_NON_CONFIRMATORY），不得宣布 GO。
- 功效规则：读数时若 n_blocks < 10 或 mde > target_effect -> verdict=UNDERPOWERED（既不记 PASS 也不记证伪 FALSIFIED）。
- 主簇口径：`symbol|utc_day`；敏感性簇：utc_day_all_portfolio（同一 UTC 日全部标的归为同一簇，检验跨标的同日共振）、symbol（同一标的整窗合并为一簇）。
- Beta 残差化敏感性（`BETA_PROXY`）：用每个持仓 entry_ts 之前 30 天（且严格早于 entry_ts 的已闭合 1h bar）估计其对 BTCUSDT 的对数收益 beta_i（仅历史窗口，PIT 安全）；残差收益 r_net_resid_i = net_i - beta_i * btc_ret_over_holding_usdt_i；BTC beta 代理本身标 evidence_label=BETA_PROXY（未做因子归因证明）。
- 敏感性约束：主口径 symbol|utc_day 与 UTC 日全组合簇敏感性方向一致（点估计符号与 CI 方向同时披露）；若主口径 PASS 但 UTC 日全组合簇 ci_low<=0，必须显式标注 CORRELATED_DAY_CLUSTER_FRAGILITY 且不得包装成无条件 LIVE 资格。

## 4. 确认性假设家族（H1 + H4 + H5，Holm family-wise）
- Holm 家族：['H1', 'H4', 'H5']，m=3，alpha=0.05，方法 `holm-step-down-v1（标准 step-down 单调校正）`。
- p 值规则：簇级 bootstrap（n_boot=10000, seed 预注册固定 20261226）双侧 p = min(1, 2*min(P_boot(mean<=0), P_boot(mean>=0)))；H1/H4/H5 均要求方向为正且 Holm 校正后 p_adj < 0.05。
- **H1**：主账本入场信号在 regime_shadow 既有参数下的净期望与成本余量（见 h1_cost_gate）；production 策略参数 0 改动。
- **H4**（唯一保本候选）：control=`legacy` vs candidate=`early_be_1r（唯一确认性保本变体：early_breakeven_enabled=True, trigger_r=1.0，其余与 legacy 完全一致）`；主终点 固定行政随访 32 根 15m（8h）的 MTM 净价值（含建仓份额成本与假设平仓成本 10bps）；敏感性 自然生命周期闭合全腿 net_pnl_full（并列报告右删失数）；额外通过条件：paired mean_diff ci_low>0 且 Holm p_adj<0.05 且 left_tail_5pct_diff >= -5 USDT 且 top5_right_tail_retention >= 0.5 且 mfe_mirage=False（随机时点同持有期安慰剂均值 < 0.5*真实改善）且 n_blocks>=10。
- **H5**（同风险预算 sizing）：冻结 `r_pct=0.006`（来源：configs/entry_chain.dry_run_regime_shadow.json 的既有 direct_risk_pct=0.006（非本轮收益拟合））；超杠杆处理 `scale_down（事前冻结：名义超 equity*4 时等比缩量；绝不中途切换策略）`（杠杆上限 `4.0`）；主终点 固定行政随访 32 根 15m（8h）MTM 净价值（同一路径同一入场时点）。

## 5. 历史窗口解释边界（不作确认性 OOS）
- **W_full**（2026-12-19 00:00:00 至 2026-12-26 12:00:22 BJT（entry_time，lo=1797609600, hi=1798257622））：n=26, net=-92.8033 USDT, signed_headroom=-2.0463, n_blocks=22；跨 3 个运行/池版本段（含 12-20 与 12-24 两次 process_start） → 描述性归因基线，跨三个池版本且含装置污染，不得作为确认性 OOS；旧机械判据 abs 给出 PASS(2.0463) 系已修复缺陷。
- **S1**（[12-19 00:00:00, 12-20 23:21:35) BJT（lo=1797609600, hi=1797780095））：n=6, net=-3.8633 USDT（12-20 重启前第一段） → 历史子段、样本极小（n=6 < 10 簇门槛），仅作分段描述，不作独立确认。
- **S2**（[12-20 23:21:35, 12-25 06:02:14) BJT（lo=1797780095, hi=1798149734））：n=15, net=-79.7084 USDT（最长单一进程段） → 历史单进程段，但属已观测历史且规则/池已知、非事前锁定，标探索性（EXPLORATORY），不作确认性 OOS。
- **S3**（[12-25 06:02:14, 12-26 12:00:22] BJT（lo=1798149734, hi=1798257622））：n=5（仅 4 个 symbol|utc_day 簇）, net=-9.2316 USDT → n_blocks=4 < 10，统计功效不足 -> UNDERPOWERED，不得包装成证伪也不得记为通过。

## 6. 探索层与禁止捷径
- 探索层：H6 stepSize/minNotional 三臂与成本/R 分层、H7 新入池成员观察期（<3 次换池或 <15 簇一律 UNDERPOWERED）、H8 冷却候选（带随机假止损时间戳安慰剂）、H9 BTC beta 残差化（BETA_PROXY）。
- 禁止 ENA/VVV 或任何单一标的永久黑名单（除非走独立的正式池规则修订与 OOS 预注册）
- 禁止直接收紧线上冷却时间或直接把生产 paper_exit_mode 切到 trend_capture
- 禁止修改 v1 预注册文件、weekly_20261226 原始归因/反事实 JSON 或历史账本以美化结果
