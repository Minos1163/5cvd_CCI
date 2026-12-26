# 事实包 · 周度盈亏归因（2026-12-19 00:00 BJT → 数据截止 2026-12-26 12:00:22 BJT）

- 主理人专用精简事实包；所有数字来自同目录 `attribution_20261219_20261226.json`（简称 A-JSON）与 `counterfactual_20261219_20261226.json`（简称 C-JSON）。
- 账户为 PAPER dry-run，`orders_submitted=0`（runtime 扫描行非零笔数=0，summary/health 均为 0）。【日志实跑】
- W_full 起点 epoch=1797609600（2026-12-18 16:00:00 UTC / 2026-12-19 00:00:00 BJT，由 datetime 计算）。
- 数据截止 cutoff epoch=1798257622（2026-12-26 04:00:22 UTC / 2026-12-26 12:00:22 BJT），取已完成周期 `cycle_finished_utc` 与快照 `updated_at` 最大值；排除调度日志未来 `next_review_utc`。
- 最后可用 15m K 线 `kline.timestamp` epoch=1798256700（2026-12-26 03:45:00 UTC / 2026-12-26 11:45:00 BJT）；最后一笔交易写账 `recorded_at` 为 2026-12-26 00:00:17 UTC / 2026-12-26 08:00:17 BJT（距 cutoff 4.001h，期间周期仍运行、`run_status=running`）。【日志实跑】
- 扫描 2026-12-18..26 全部 `runtime.out*.log`：`process_start` 命中 2 条（去重时间戳 2 次）→ R1=2026-12-20 15:21:35 UTC（2026-12-20 23:21:35 BJT，epoch=1797780095，manifest `20261220T152135Z-b637ffb2`）、R2=2026-12-24 22:02:14 UTC（2026-12-25 06:02:14 BJT，epoch=1798149734，manifest `20261224T220214Z-b637ffb2`）。窗口前基线重启 R0=2026-12-12 11:03:22 UTC（manifest `20261212T110322Z-b637ffb2`）。【日志实跑】
- S1=[12-19 00:00:00, 12-20 23:21:35) BJT (entry_time)；S2=[12-20 23:21:35, 12-25 06:02:14) BJT (entry_time)；S3=[12-25 06:02:14, 12-26 12:00:22] BJT (entry_time)；周日起点变体 W_sun=[周日 2026-12-20 00:00:00, 2026-12-26 12:00:22] BJT (entry_time 变体)。
- PnL 口径：只认 `net_pnl_full`，按 `(ledger_id, position_id)` 聚合 `PAPER_CLOSE`+`PAPER_REDUCE`（主账本 `ledger_id='main'`）；成本=双边 `entry_cost+fee+slippage`；`margin_pnl` deprecated 禁用；资金费未记录（`NOT_RECORDED_V1`）。剔尘胜率*=剔除 `|net_full|<0.005` USDT 后的胜率。
- 金额显示 2 位小数（JSON 存 4 位小数），分项显示值相加可能有 ±0.01 尾差，以 A-JSON `overall.net/gross/cost` 为准。

## 0. 一句话结论与核心可证伪发现

1. **主窗口整体显著负期望（F2 cost_headroom 状态名存在取绝对值陷阱）**：W_full 26 笔，净 **-92.80**（毛 -47.45 − 双边成本 45.35），胜率 19.23%（剔尘 19.23%），PF 0.336，单笔期望 -3.57 USDT，均值 95% 分块 CI **[-6.67, -0.66]**（22 块，**整段位于 0 以下**，显著负期望）。F2 `classify_cost_headroom` 因分子取 `|expectancy|` 且仅检查 CI 不跨 0，给出 `status=PASS`（`passes=True`、比值 2.0463）——**这是「负期望显著不为 0」触发的绝对值口径伪 PASS，绝不代表正期望通过或具备实盘准入资格**。【日志实跑+代码事实】
2. **亏损高度集中在 S2 与少数真止损**：S2 净 -79.71（15 笔），占 W_full 净亏 85.89%；S1 净 -3.86（6 笔）、S3 净 -9.23（5 笔）。9 笔 `INITIAL_STOP_HIT` 中，**5 笔真初始止损合计净 -91.55（占 W_full 净亏 98.65%）**，另外 **4 笔保本类收紧止损合计净仅 -0.19**（净额 R 在 -0.20~+0.08 之间）。【日志实跑+代码事实】
3. **三次重启之间策略规则未变，变的是池成员**：三份 `resolved_config` 逐键 diff 均为空（比较 213 键）、`config_sha256` 相同、成本 5+5bps 相同。git `739d264→ce494bc` 对 `scripts/run_live_dry_run.py` 的改动 hunk 只落在 `run()` 的 manifest hash 与 `write_health()` 元数据（见 A-JSON `section1.git_hunk_headers_run_live_dry_run`），新增两个 `src/observability/*.py` 仅为 health 元数据常量模块。但 R1 池重采样新增 **ENAUSDT, VVVUSDT**（8 笔合计净 **-61.36**，占 W_full 净亏 66.11%，其中 VVV 5 笔净 -52.32、ENA 3 笔净 -9.04）；R1 移出的 AAVEUSDT, BTWUSDT, PAXGUSDT, XLMUSDT, XMRUSDT 在移出前窗口内仅 2 笔、净 6.32（BTW 一亏 -19.54 后一赚 +25.86）。【配置声明+代码事实+日志实跑】注意：三份 manifest `working_tree_dirty=true`，VPS 未提交代码改动【未能确认】。
4. **通道、杠杆、exit_mode 严格共线**：W_full 的 `by_channel_leverage_exit` 只有 4 个组合：`q1_trend_launch|1x|trend_capture`（8 笔）、`main_probe|3x|legacy`（7 笔）、`main_direct|4x|legacy`（7 笔）、`main_direct|5x|legacy`（4 笔）。**不能把通道间差异读成纯杠杆效应，也不能把 1x 与 3-5x 的差异读成纯出场模式效应**。【日志实跑】
5. **冷却无执行漏放，但规则阈值挡不住第 2 次止损**：4h 码 `SYMBOL_POST_INITIAL_STOP_COOLDOWN` 拒单 1 次、滚动码 `SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN` 拒单 0 次；26 笔实际入场在三种回看口径下触发冷却仍入场（漏放）数均为 0 / 0。真正的口子：滚动规则需 48h 内 **≥2** 次止损才冷却，VVV 在 12-22 首笔真止损 -21.14 后仅隔 23h10m 再入场（越过 4h 冷却、未达 2 次阈值），30 分钟后再亏 -17.07。收紧测算见第 4 节表（拦掉首亏后 24h 内再入场会同时拦掉 BTW +25.86 盈利单）。【代码事实+日志实跑】
6. **唯一未平仓主账本持仓是冻结遗留仓**：QNTUSDT SHORT 剩 0.6（4x，main_direct），2026-12-11 04:00 BJT 开仓，最后处理 K 线 2026-12-11 05:45:00 BJT，价格已 **15.261 天**未更新（因 QNT 自 12-12 掉出池）。账面浮盈（扣预计出场成本）6.715915 USDT（浮盈 0.37R 按初始 1R），QNT 自身账面价与剩余仓状态在 12-11..12-26 全部 16 个日快照中冻结不变（`qnt_position_mark_frozen_since_1211=True`，QNT 独有未平仓的 11 个日快照账户浮盈均精确为 6.715915；账户总浮盈在其余 6 天因另有 TAO/UNI/NEAR/BNB 第二持仓而偏高）；真实当前浮盈【未能确认】（日志无 12-10 后 QNT 行情）。【日志实跑+代码事实】

## 1. 核心绩效表（W_full 与 S1/S2/S3/W_sun）

| 窗口 | 笔数 | 净额 | 毛额 | 双边成本 | 盈/亏 | 胜率 | 剔尘胜率* | PF | 期望 | 均值95%CI | 块数 | cost_headroom | 闭合残差 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| W_full | 26 | -92.80 | -47.45 | 45.35 | 5/21 | 19.23% | 19.23% | 0.336 | -3.57 | [-6.67, -0.66] | 22 | PASS (2.0463) | 0.00000000 |
| S1 | 6 | -3.86 | 5.76 | 9.63 | 1/5 | 16.67% | 16.67% | 0.870 | -0.64 | [-4.51, 2.03] | 5 | NO_EDGE_OR_COST_BOUND (0.4013) | -0.00000000 |
| S2 | 15 | -79.71 | -50.66 | 29.04 | 3/12 | 20.00% | 20.00% | 0.208 | -5.31 | [-9.84, -0.40] | 13 | PASS (2.7443) | 0.00000000 |
| S3 | 5 | -9.23 | -2.55 | 6.68 | 1/4 | 20.00% | 20.00% | 0.004 | -1.85 | [-4.71, -0.01] | 4 | PASS (1.3823) | 0.00000000 |
| W_sun | 24 | -70.80 | -29.28 | 41.52 | 5/19 | 20.83% | 20.83% | 0.398 | -2.95 | [-6.70, 1.25] | 21 | NOT_ESTABLISHED (1.7051) | 0.00000000 |

- ⚠️ **`cost_headroom` 列的 `PASS` 警示**：W_full/S2/S3 的 `status=PASS` 是 F2 公式 `|expectancy|/cost` 取绝对值 + CI 不跨 0 的机械输出（三者的 CI 上限分别为 -0.66/-0.40/-0.01，**全部小于 0**）。按有符号期望与实盘准入语义，它们全是**显著或接近显著负期望、不准入**；S1 为 `NO_EDGE_OR_COST_BOUND`（比值 0.40<1 且 CI 跨 0）；W_sun 为 `NOT_ESTABLISHED`（比值 1.71 但 CI [-6.70, +1.25] 跨 0）。【代码事实+日志实跑】
- S1+S2+S3 对 W_full 可加性：`True`（笔数 26 vs 26，净额精确相加差 0.0）。【日志实跑】
- 周日起点变体 W_sun（12-20 00:00 BJT 起）相对 W_full 少 2 笔（12-19 的 BCH -2.46 与 BTW -19.54，两笔合计净 -22.00），W_sun 净 -70.80 vs W_full -92.80，即少亏 **22.00 USDT**（W_sun − W_full = 22.00）。【日志实跑】

## 2. 闭合与 realized_pnl 桥接

| 窗口 | 持仓口径净额(cohort) | 窗口内全腿Σnet_full | 窗口内开仓前持仓腿Σnet_full(B) | cohort窗口外腿Σnet_full | Δrealized_pnl(replay) | 事件桥残差 | cohort桥残差 |
|---|---|---|---|---|---|---|---|
| W_full | -92.8033 | -92.8033 | 0.0000 | 0.0000 | -92.8033 | -0.00000000 | 0.00000000 |
| S1 | -3.8633 | 3.5599 | 0.0000 | -7.4232 | 1.7995 | 0.00000000 | 0.00000049 |
| S2 | -79.7084 | -87.1316 | -7.4232 | 0.0000 | -85.3712 | -0.00000000 | 0.00000000 |
| S3 | -9.2316 | -9.2316 | 0.0000 | 0.0000 | -9.2316 | 0.00000000 | -0.00000000 |

- 桥接恒等式（A-JSON `section2_reconciliation.by_window.<W>.realized_bridge`）：`Δrealized_pnl = Σ legs(net_pnl_full) + Σ legs(entry_cost) − Σ opens(fee+slippage)`（对 `lo < recorded_at <= hi` 的所有腿）。【代码事实+日志实跑】
- 校验：逐日 `paper_equity.json` 快照 `realized_pnl` 与回放最大绝对差 **0.0** USDT（26 个日快照）；runtime `当前权益` 打印值（2 位小数）与回放最大绝对差 **0.0048** USDT（1361 个 cycle 快照）。行级 `assert_cost_closed` 全部通过，全账本最大单笔闭合残差 0.0 USDT。【日志实跑】
- W_full 窗口前开仓、窗口内平仓腿（carry-in）= **0 笔**；W_full cohort 窗口外发生的腿净额 = 0.000000。W_full 内 `Δrealized_pnl=-92.803307` 与持仓 cohort 净额 `-92.803307` 完全相等（差 0.00000000）。S1/S2 存在跨子窗口平仓腿（见 JSON `cohort_legs_outside_positions`），这正是子窗口 `entry_time` cohort 净额与按 `recorded_at` 的 realized 变动不同的原因。【日志实跑】

## 3. W_full 盈亏结构要点（完整分窗表见主报告）

### 按最终退出原因 + 保本类止损拆分（by_reason_detail）

| 分组 | 笔数 | 毛额 | 双边成本 | 净额 | 胜率 | PF | 单笔期望 | 持仓h中位 |
|---|---|---|---|---|---|---|---|---|
| INITIAL_STOP_HIT | 5 | -78.93 | 12.62 | -91.55 | 0.00% | 0.000 | -18.31 | 0.75 |
| COST_BREAKEVEN_TIMEOUT | 10 | -21.57 | 24.77 | -46.34 | 0.00% | 0.000 | -4.63 | 2.00 |
| Q4_DEFENSIVE_EXIT | 3 | -1.09 | 0.45 | -1.55 | 0.00% | 0.000 | -0.52 | 0.50 |
| INITIAL_STOP_HIT__BREAKEVEN_LIKE | 4 | 0.38 | 0.57 | -0.19 | 25.00% | 0.157 | -0.05 | 0.75 |
| TP2_HIT | 1 | 0.83 | 0.21 | 0.62 | 100.00% | 无亏损/NA | 0.62 | 7.00 |
| BREAKEVEN_STOP_HIT | 2 | 25.04 | 4.69 | 20.34 | 100.00% | 无亏损/NA | 10.17 | 2.00 |
| TP3_HIT | 1 | 27.90 | 2.04 | 25.86 | 100.00% | 无亏损/NA | 25.86 | 2.00 |

- 非盈利持仓（`net<=0`）共 21 笔，其中 **6 笔毛盈亏为正**（毛合计 1.94），双边成本合计 8.23 将其翻成净亏（净合计 -6.29）。【日志实跑】
- Top5 亏损单净额合计 -91.55，占全部非盈利笔净亏 65.55%、占窗口净亏 98.65%。【日志实跑】

#### 赢家明细（net>0 全部列出）

| 标的 | 向 | 入场 BJT | 出场K线 BJT | 通道\|杠杆\|出场模式 | 分 | 最终原因 | 毛额 | 成本 | 净额 | R | MFE账本 | MFE_close | 持仓h | 减数/减净 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BTWUSDT | SHORT | 2026-12-20 01:00 | 2026-12-20 03:00 | main_direct\|5x\|legacy | 95.65 | TP3_HIT | 27.90 | 2.04 | 25.86 | 1.789 | 6.75 | 5.21 | 2.00 | 2/15.53 |
| ENAUSDT | SHORT | 2026-12-21 05:30 | 2026-12-21 07:30 | main_direct\|5x\|legacy | 91.70 | BREAKEVEN_STOP_HIT | 17.40 | 2.43 | 14.97 | 1.034 | 3.04 | 1.85 | 2.00 | 2/15.28 |
| BCHUSDT | SHORT | 2026-12-22 14:30 | 2026-12-22 16:30 | main_probe\|3x\|legacy | 80.20 | BREAKEVEN_STOP_HIT | 7.64 | 2.26 | 5.38 | 0.371 | 1.24 | 1.05 | 2.00 | 1/6.06 |
| LTCUSDT | SHORT | 2026-12-21 07:45 | 2026-12-21 14:45 | q1_trend_launch\|1x\|trend_capture | 90.69 | TP2_HIT | 0.83 | 0.21 | 0.62 | 0.664 | 2.40 | 2.19 | 7.00 | 2/0.46 |
| HYPEUSDT | SHORT | 2026-12-25 22:15 | 2026-12-26 02:15 | q1_trend_launch\|1x\|trend_capture | 87.69 | INITIAL_STOP_HIT | 0.15 | 0.12 | 0.04 | 0.078 | 1.14 | 1.05 | 4.00 | 1/0.07 |

#### Top5 亏损单

| 标的 | 向 | 入场 BJT | 出场K线 BJT | 通道\|杠杆\|出场模式 | 分 | 最终原因 | 毛额 | 成本 | 净额 | R | MFE账本 | MFE_close | 持仓h | 减数/减净 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ENAUSDT | SHORT | 2026-12-24 12:00 | 2026-12-24 13:30 | main_direct\|4x\|legacy | 85.30 | INITIAL_STOP_HIT | -18.01 | 3.60 | -21.62 | -1.200 | 0.43 | 0.23 | 1.50 | 0/0.00 |
| VVVUSDT | SHORT | 2026-12-22 21:15 | 2026-12-22 22:00 | main_direct\|4x\|legacy | 86.09 | INITIAL_STOP_HIT | -18.13 | 3.01 | -21.14 | -1.166 | 0.13 | -0.00 | 0.75 | 0/0.00 |
| BTWUSDT | SHORT | 2026-12-19 15:30 | 2026-12-19 16:15 | main_direct\|4x\|legacy | 83.79 | INITIAL_STOP_HIT | -18.11 | 1.43 | -19.54 | -1.079 | 1.06 | 0.65 | 0.75 | 0/0.00 |
| VVVUSDT | LONG | 2026-12-23 21:00 | 2026-12-23 21:30 | main_probe\|3x\|legacy | 90.15 | INITIAL_STOP_HIT | -14.44 | 2.63 | -17.07 | -1.182 | 0.26 | 0.04 | 0.50 | 0/0.00 |
| HYPEUSDT | SHORT | 2026-12-23 13:00 | 2026-12-23 15:00 | main_probe\|3x\|legacy | 88.69 | INITIAL_STOP_HIT | -10.24 | 1.94 | -12.18 | -1.189 | 0.58 | 0.33 | 2.00 | 0/0.00 |

## 4. 冷却收紧反事实测算（W_full，候选时点=decisions.timestamp，止损时点=平仓行 timestamp）

- **48h 内任意 1 次 INITIAL_STOP_HIT 即拦**：拦下 7 笔，被拦交易净额合计 -15.66，若拦下则净盈亏改善（净节省）**15.66**（正=少亏，负=错杀盈利大于避免亏损）。【推论】
- **24h 内真初始止损（剔保本类）即拦**：拦下 3 笔，被拦交易净额合计 6.40，若拦下则净盈亏改善（净节省）**-6.40**（正=少亏，负=错杀盈利大于避免亏损）。【推论】
- 被拦明细：
  - `tightened_block_any_stop_48h`: BCHUSDT 2026-12-19 01:30 净-2.4595（前48h码计数1）；BTWUSDT 2026-12-19 15:30 净-19.5404（前48h码计数1）；BTWUSDT 2026-12-20 01:00 净25.8643（前48h码计数1）；VVVUSDT 2026-12-23 21:00 净-17.0715（前48h码计数1）；ENAUSDT 2026-12-25 02:15 净-2.3886（前48h码计数1）；HYPEUSDT 2026-12-25 03:45 净-0.1047（前48h码计数1）；HYPEUSDT 2026-12-25 22:15 净0.0354（前48h码计数1）
  - `tightened_block_true_stop_24h`: BTWUSDT 2026-12-20 01:00 净25.8643（前48h码计数1）；VVVUSDT 2026-12-23 21:00 净-17.0715（前48h码计数1）；ENAUSDT 2026-12-25 02:15 净-2.3886（前48h码计数1）

## 5. 反事实关键摘要（15m 收盘价；锚点严格分开）

- 漂移 R 定义：`side_sign*(p_future - exit_price)/(entry_price*stop_pct)`。表中 `T+4顺向%`/`T+8顺向%` = `drift>0` 比例（即出场后价格朝原持仓盈利方向走的比例：对止损单 = “反弹回原方向”比例，该值越低说明止损后越继续逆向/下跌；对赢家 = 出场后继续踏空方向的比例）。【日志实跑】
| 分组 | n | 净额 | 持仓MAE中位 | 持仓MFE中位 | 入场T+2/4/8均值R | 入场有效n | 出场T+4漂移均/中 | 出场T+8漂移均/中 | 出场T+4/8有效n | T+4顺向% | T+8顺向% |
|---|---|---|---|---|---|---|---|---|---|---|---|
| INITIAL_STOP_ALL | 9 | -91.74 | -1.01 | 0.04 | -1.32/-1.48/-1.58 | 9/9/8 | -1.15 / -1.99 | -0.60 / -0.75 | 9/8 | 33.33% | 37.50% |
| INITIAL_STOP_TRUE_INITIAL | 5 | -91.55 | -1.10 | 0.23 | -1.54/-1.23/-1.50 | 5/5/5 | 0.09 / 0.61 | -0.04 / 0.66 | 5/5 | 60.00% | 60.00% |
| INITIAL_STOP_BREAKEVEN_LIKE | 4 | -0.19 | -0.52 | 0.00 | -1.05/-1.80/-1.70 | 4/4/3 | -2.70 / -2.73 | -1.54 / -1.17 | 4/3 | 0.00% | 0.00% |
| COST_BREAKEVEN_TIMEOUT | 10 | -46.35 | -0.23 | 0.45 | 0.08/-0.09/-0.04 | 10/10/10 | -0.07 / -0.00 | 0.05 / -0.35 | 10/10 | 50.00% | 40.00% |
| NET_WINNERS | 5 | 46.87 | -0.10 | 1.85 | 1.23/2.24/2.44 | 5/5/5 | 1.45 / 0.57 | 1.24 / 1.29 | 5/5 | 80.00% | 80.00% |
| ALL | 26 | -92.80 | -0.38 | 0.38 | -0.28/-0.26/-0.17 | 26/26/25 | -0.20 / -0.10 | -0.06 / -0.32 | 26/25 | 46.15% | 48.00% |

- 止损成交价 `price==stop_price` 比例：INITIAL_STOP_ALL = 100.00%（9/9），原因：【代码事实】`paper_trading.py:417` 直接以 `position.stop_price` 调 `_close_fraction` 作为成交价；价差滑点仅按固定 5bps 另扣。真初始止损成本÷1R 风险比均值 0.1634、中位 0.1824，故真初始止损 R 在 -1.08~-1.20 而 `realized_r+1` 中位数为 -0.182——**负的 stop_slippage_r 不是“反向滑点赚了”，而是成本把 -1R 推到 -1.16R；若混入 4 笔保本止损（realized_r+1 ≈ +0.80~+1.08），该指标完全失真**。【代码事实+日志实跑】
- 覆盖剔除：仅 BNBUSDT 12-26 07:00 BJT 一笔因距 cutoff 不足 8h，T+8h（入场锚点与出场锚点）各剔除 1 个样本（INITIAL_STOP_ALL T+8h 有效 n=8，其余 T+2/T+4 均满 n=9）；BNB 的 ext 扩展路径亦为截断（`ext_full_coverage=false`），ext 均值只用完整覆盖子集。【日志实跑】

## 6. 信号 score、AB、闸门、数据质量速览

- W_full score Spearman：score vs net  ρ=0.148（p_t=0.4712，p_perm=0.4739，p_cluster=0.4686）；score vs R ρ=0.276（p_t=0.1727，p_cluster=0.1605）。n=26、n_eff=19.88、80% 功效最小可检测 |ρ|≈0.526 → 功效不足，不能据此判 score 无效或有效。【日志实跑】
| 窗口 | 配对样本口径 | 对数 | legacy和 | tc和 | 差和(tc-legacy) | 差均值 | 差95%CI | 完全相同占比 | 差正/负对数 |
|---|---|---|---|---|---|---|---|---|---|
| W_full | 专用镜像 mirror_ab_sample | 83 | -7.57 | -12.66 | -5.10 | -0.06 | [-0.10, -0.03] | 79.52% | 2/15 |
| W_full | 非镜像真 legacy vs tc 子集 | 15 | -80.94 | -64.78 | 16.16 | 1.08 | [0.14, 2.36] | 66.67% | 5/0 |
| W_full | 非镜像全部配对(含q1同模式) | 20 | -80.81 | -64.80 | 16.01 | 0.80 | [0.09, 1.82] | 70.00% | 5/1 |
| S1 | 专用镜像 mirror_ab_sample | 23 | -1.17 | -3.48 | -2.30 | -0.10 | [-0.18, -0.02] | 73.91% | 1/5 |
| S1 | 非镜像真 legacy vs tc 子集 | 2 | -9.88 | -9.88 | 0.00 | 0.00 | [0.00, 0.00] | 100.00% | 0/0 |
| S1 | 非镜像全部配对(含q1同模式) | 3 | -10.13 | -10.13 | 0.00 | 0.00 | [0.00, 0.00] | 100.00% | 0/0 |
| S2 | 专用镜像 mirror_ab_sample | 43 | -3.28 | -4.84 | -1.57 | -0.04 | [-0.07, -0.01] | 81.40% | 1/7 |
| S2 | 非镜像真 legacy vs tc 子集 | 11 | -62.03 | -45.86 | 16.16 | 1.47 | [0.23, 3.08] | 54.55% | 5/0 |
| S2 | 非镜像全部配对(含q1同模式) | 13 | -61.51 | -45.50 | 16.01 | 1.23 | [0.20, 2.69] | 53.85% | 5/1 |
| S3 | 专用镜像 mirror_ab_sample | 17 | -3.12 | -4.34 | -1.23 | -0.07 | [-0.13, 0.00] | 82.35% | 0/3 |
| S3 | 非镜像真 legacy vs tc 子集 | 2 | -9.03 | -9.03 | 0.00 | 0.00 | [0.00, 0.00] | 100.00% | 0/0 |
| S3 | 非镜像全部配对(含q1同模式) | 4 | -9.17 | -9.17 | 0.00 | 0.00 | [0.00, 0.00] | 100.00% | 0/0 |

- **AB 结论速览**：两类样本方向相反！专用镜像 `mirror_ab_sample`（同一信号镜像进两臂，微仓名义中位 50 USDT）W_full 83 对中 tc 比 legacy **多亏 -5.10 USDT**（CI [-0.0978, -0.0303] 全负，tc 胜率 8 胜 vs legacy 20 胜，17 个有差异对里 tc 仅 2 对占优）；非镜像 `main_direct/main_probe` 真 legacy vs tc 15 对则 tc **少亏 +16.16 USDT**（CI [+0.14, +2.36] 全正），但 10/15 对完全相同、正差全部来自 S2 的 5 笔（尤其 ENA +7.27 与 VVV +5.42 两笔尾部）。**不能笼统宣称 trend_capture 更优或更差**，详见报告 6.2 节。【日志实跑+推论】

- 闸门拒单：W_full 13158 条。TOP10 剔除通用前缀 `FIB_PA_ARCHITECTURE_WEIGHTS` 后为：{"SIDE_THRESHOLD_OFFSET_LONG_10.00": 4792, "SYMBOL_BLACKLISTED": 1349, "FIB_EXTENSION_EXHAUSTION_BLOCK": 1188, "SYMBOL_WATCH_ONLY": 935, "SYMBOL_POSITION_ALREADY_OPEN": 200, "PROBE_BELOW_FIBONACCI_LOCATION_MINIMUM_GAP_3.0": 160, "SYMBOL_DAILY_TRADE_BUDGET_USED": 118, "DAILY_TRADE_BUDGET_USED": 94, "PROBE_BELOW_FIBONACCI_LOCATION_MINIMUM_GAP_6.0": 68, "PROBE_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_2.0": 61}。冷却/熔断/预算码计数：{"SYMBOL_DAILY_TRADE_BUDGET_USED": 118, "DAILY_TRADE_BUDGET_USED": 94, "SYMBOL_POST_INITIAL_STOP_COOLDOWN": 1}。【日志实跑】
- near_misses：W_full 351 条，TOP5 primary_reason：{"SIDE_THRESHOLD_OFFSET_LONG_10.00": 161, "SYMBOL_BLACKLISTED": 53, "DIRECT_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_0.5": 19, "SYMBOL_POSITION_ALREADY_OPEN": 19, "SYMBOL_WATCH_ONLY": 18}。【日志实跑】
- 数据质量：`.filepart` 文件 0 个；主账本 Dec 原始行 360、去重后 360（重复移除 0，坏 JSON 行 0）；W_full 腿数账本对账 34 vs 34；`entry_time` 与 `decisions.kline.timestamp` 精确对齐 26/26；成本来源 `constant_assumption` 占比 {'constant_assumption': 34}。【日志实跑】
- `scout_micro` 独立账本（不计入上述主账本数字）：W_full 平仓 17 笔、净 -1.22（毛 0.43、成本 1.65），截止时未平仓 0 笔。【日志实跑】

## 7. 12-12 基准引用与不可比警示

- 12-20 报告（12-12 窗口，只读引用）：43 笔，发布净额 0.25，胜率 30.23%，PF 1.001，`cost_headroom` 状态 `NO_EDGE_OR_COST_BOUND`（值 0.0041）。
- 重叠警示：该 43 笔中，按入场时间 < 2026-12-19 00:00 BJT 的有 38 笔（净和 -3.31），≥ 该时点的有 5 笔（净和 3.56）。与 S1 匹配上 5/6 笔（S1 未进旧报告的交易：['TAOUSDT|12-20 22:45']）。**12-12 窗口与 S1 高度重叠，不是独立样本外对照**。【日志实跑+推论】

## 附：关键 JSON 路径索引
- 核心窗口指标：`windows_analysis.<W_full|S1|S2|S3|W_sun>.overall`
- 账本桥接：`windows_analysis.*.realized_bridge`（摘要重复于 `section2_reconciliation.by_window`）
- 切片/赢亏明细：`windows_analysis.*.cuts` / `.winners` / `.losers` / `.all_positions`
- 冷却与杠杆/池影响：`section4_extras.cooldown_audit` / `.leverage_and_cost_w_full` / `.pool_change_impact_w_full`
- 反事实分段：`section5_counterfactual_ref.by_window`（逐笔全字段见 C-JSON `rows`）
- 信号/AB/闸门/质量：`section6_signal_ab_gates_data`；未平仓：`section7_open_positions`；基准：`baseline_1212_comparison`
