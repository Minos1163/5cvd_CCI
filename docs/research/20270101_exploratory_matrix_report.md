# AI300 `20270101` A0–A9 Pre-v2 探索实验矩阵报告（Task 4）

> **顶层结论（贯穿全文与所有产物）**：`strategy_verdict = "NO_GO"`，`live_permission = "NO_GO"`。
> 本报告全部数值来自 **pre-v2 探索性实验**（`EXPLORATORY_PRE_V2_NOT_CONFIRMATORY`），不构成任何确认性 alpha 证据；正式 v2 确认家族 `H1 / H4 / H5` 状态恒为 `NOT_RUN`，须待 **2027-01-11 16:00 BJT** 之后由主理人按已锁定 `docs/plans/ai300_oos_prereg_v2.json` 一次性 readout。

## 1. 执行摘要与最重要的诚实性结论

1. **没有任何候选展示正的成本后净期望**：所有完成计算且产生仓位的候选主净均值 `net_mean`（`net_pnl_full` 口径，含费用与滑点）均为负值。A6/A7 为 `NOT_EVALUATED`（指标 `None` / CSV 空串，绝不写 0）。
2. **【极重要】Holm 拒绝是「显著为负」的负侧拒绝，不是 alpha 通过**：探索家族中 A2、A3、A5、A9 的双侧 bootstrap `p_raw = 0.001996…`，经 Holm（`m=5`）调整后 `p_holm = 0.009980… < 0.05` 且 `holm_reject_alpha_05=True`。这 4 个拒绝全部拒绝「净期望 = 0」原假设的**亏损方向**（净成本拖累显著为负），**绝不能被解读为正收益 alpha 显著**。A4 `p_raw=p_holm=0.16966` 不拒绝。
3. **fold 翻号如实暴露**：A4（主臂 MR 与备选臂 TC 均翻号）与 A8 的 `train/val/lockbox` 净均值出现正负翻号，报告显式标注 `folds_sign_flip_flag=True`，不做池化掩盖。
4. **A1 负控如实报 `MISS`**：A1 真实 pre-v2 BTC regime 指标平移负控结果为 `MISS`（`m18_negative_control_result="MISS"`、`negative_controls.status="FAIL"`），未伪造 red；但合成植入强效应正控捕获成功、六字段 PIT 时间戳验证与 CSV 独立回读全部通过，因此工程完整性 `execution_integrity_status="PASS"` 与策略/负控结论分列。
5. **工程与数据边界全部闭合**：实验 bar 最大 open 时间戳 `1798271100 < 1798272000`，v2 OOS bar 违规数 `0`；PIT 5 类注入负控捕获 `5/5`（`ratio=1.0`）；10/10 run 目录磁盘 CSV 独立回读重算一致（`metrics_max_abs_diff=0.0`）；`failed_run_overwrite_n=0`、`overwrites_performed_n=0`。
6. **质量审查修复后的 canonical run 目录与 superseded 保留声明**：当前顶层 `20270101_candidate_matrix.csv` 与 `20270101_candidate_matrix_summary.json` 指向 Fix-2（`param_wiring_audit` 元数据真实性修正）轮 **`20270101_prereg_70f2fb84d2d5_q2_A0` … `20270101_prereg_70f2fb84d2d5_q2_A9`**（目录 `reports/research/runs/20270101_prereg_70f2fb84d2d5_q2_A{0..9}/`）。前两轮共 20 个旧 canonical run 目录——首批 q0 **`20270101_prereg_70f2fb84d2d5_A0` … `20270101_prereg_70f2fb84d2d5_A9`** 与上一轮 q1 **`20270101_prereg_70f2fb84d2d5_q1_A0` … `20270101_prereg_70f2fb84d2d5_q1_A9`**——**全部逐字节原样保留、0 覆盖**，均登记在 summary 的 `superseded_runs`（共 **20** 条，含旧 `run_id`/`run_dir`/CSV/result sha256）：q0 10 条 `reason="QUALITY_REVIEW_SUPERSEDED_PRESERVED_NOT_OVERWRITTEN"`（初审后 superseded），q1 10 条 `reason="PARAM_WIRING_AUDIT_METADATA_ACCURACY_FIX_SUPERSEDED_PRESERVED_NOT_OVERWRITTEN"`（接线审计元数据修正后 superseded）。Fix-2 不改变任何策略规则与计价逻辑，q1 vs q2 全部 10 个候选 `n_positions`、`net_mean`、`net_sum` 差异均为 `0` / `0.0`（详见 §12.4）。

## 2. 数据窗口、pre-v2 边界与缓存核验

- **时间边界（UTC epoch 秒）**：warmup 起点 `1787184000`（2026-08-20 00:00:00Z，仅特征预热，禁止开仓）→ 实验入场起点 `1788220800`（2026-09-01 00:00:00Z）→ v2 OOS 起点 `1798272000`（2026-12-26 08:00:00Z，严格排他上界）。
- **K 线缓存**：`market_cache/pre_v2_bars_20270101.json`，`fetched_at_utc=2027-01-01T13:03:17Z`，文件 sha256 `c2b09317b454ca822440a010dd95d68bf6cb2cba2874a32f49011a69c7fee40f`，payload sha256 `6f12831944e0a71c7a41c30738c498be7d22671669bd6074146885b05dc29e3e`。目标 30 个 symbol（PIT 29 个并集 symbol + BTCUSDT），15m 成功 `30/30`、1h 成功 `30/30`，**抓取失败数 0**（`fetch_errors_by_symbol_and_endpoint={}`，无 `-1121` 退市/无效 symbol；因此本轮**退市抓取失败名单为空**，但这不等于历史无生存偏差，见 §3）。每币 15m `12320` 根、1h `3080` 根，所有 discontinuity gap 对数均为 0。
- **最大 bar open 时间戳**：15m 最大 open `1798271100`（其收盘 `1798271100+900 = 1798272000` 恰好不越界）；1h 最大 open `1798268400`（收盘 `1798272000`）。矩阵汇总 `experiment_max_bar_open_ts = 1798271100`、`max_experiment_bar_ts = 1798271100` 均 `< 1798272000`，`v2_oos_bar_violation_count = 0`。runner 内部 `_Context.touch_bar` 对任何 `t >= 1798272000` 或 `t + interval_s > 1798272000` 立即抛断言并计入 `v2_violations`。
- **重叠 OHLC 交叉核对**：与受保护只读 `reports/strategy_optimization/20261226_study_cache/cache.json`（sha256 `5acb685d792a804582513ebf534a87419809f81edf9454ab15177fe2b1d8cb05`）重叠 `14880` 根 15m bar，OHLC 不一致数 `0`、最大绝对差 `0.0`。
- **资金费缓存**：`market_cache/pre_v2_funding_20270101.json`，`fetched_at_utc=2027-01-01T13:03:19Z`，文件 sha256 `75332968f0cf5956dc3b52567329400483303d039d2b7edf0a557f8a7682db9c`；30/30 symbol 有记录，`max funding_time_ms = 1798268400000`（`< 1798272000000`）。总 GET 请求数 `requests_total_count = 423`（其中 `klines` 端点 362 次 + `fundingRate` 端点 61 次；funding 缓存中的 61 条 `requests_provenance_funding_only` 正是同一批 funding GET 记录，已包含在 423 内，绝不重复相加为 484）。`--verify-only` 实测 `verify_ok=true`。
- **成交价与右删失规则**：信号在 bar 收盘后决策、下一根 bar open 成交（`fill_anchor="next_bar_open"`）；持仓到 cutoff 仍未自然闭合的仓位在最后 pre-v2 bar close 行政 MTM，并扣除不利方向 10bps 假设平仓成本，标 `right_censored=True`（建模假设，非真实平仓成交，见 §12 限制清单）。主 PnL 字段为 `net_pnl_full`（含费用+滑点），close-only 桥接单独列示。
  - **右删失保守成本叠加披露**：行政 MTM 价已含不利方向 10bps 折让，成本场景重定价（`cost_scenarios` 各场景 `net_pnl_full` 重算）又在该 MTM 出场价基础上另加退出 fee+slippage，属**保守叠加假设（压低净额、方向保守）**，并非重复计费 bug 的隐藏修正；公式本身不改，已在代码注释、`result.json['right_censored_cost_rule']` 与 MD 同步声明。各 run 实测 `right_censored_row_n`（按 trades CSV 行计，A4 为腿行）：A0=`0`、A1=`0`、A2=`5`、A3=`4033`、A4=`22`（腿行）、A5=`0`、A6=`0`、A7=`0`、A8=`0`、A9=`4`（A9 主 horizon 右删失在漂移子样本另计，见 §7）。

## 3. PIT universe 构建、池假设与生存偏差边界

- **来源与算法**：只读扫描 `logs/**/run_manifest-*.json` 共 16 个（全部采用，跳过 0 个），按 `started_at_utc` 转 epoch `start_ts` 排序；同一 `start_ts` 多 manifest 采用并集规则 `UNION_AT_IDENTICAL_START_TS`。分段为左闭右开 `[start_ts_i, start_ts_(i+1))`，末段开区间。`pool_members_at(ts)` 用 `bisect_right` 返回 `(frozenset_symbols, pool_version, manifest_sha256, segment_start_ts)`。
- **分段统计**：`segment_count = 16`，`min_segment_start_ts = 1794228871`，`max_segment_start_ts = 1798271536`；`distinct_pool_symbol_sets_n = 11`（>2 个不同集合），历史并集去重 symbol `29` 个；最新段池大小 17 个 symbol，**与最新段不同的历史段数量 = 15/16**，证明没有把今天的池回填进历史。
- **池保持假设**：`POOL_ASSUMED_HELD_FROM_MANIFEST_START_UNTIL_NEXT_MANIFEST_START` —— manifest 间隔内的实际换池/调仓未被历史日志记录，池被视为在相邻两次 manifest 之间保持不变。`pre_first_segment_policy = NO_MANIFEST_SEGMENT_YET_EMPTY_POOL_NO_BACKFILL_OF_LATEST_POOL`：首个 manifest 之前不拿最新池回填，`pool_members_at` 返回空集与版本 `NO_MANIFEST_SEGMENT_YET`。本轮 A0/A3 等入场池规则为：当存在 manifest 分段时要求 `symbol ∈ pool_members_at(entry_ts)` 否则记入 skipped（`OUT_OF_POOL_AT_ENTRY`）；首段之前的未观测期准入但显式标 `pool_at_entry=False` 与统一 `pool_gate_status=PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL`，避免 train fold 被缺失 manifest 人为抽空（详见各 `result.json` 的 `pool_filter_rule` 原文）。锁定 `prereg.json` 的 `universe.pool_gate_rule_detail` 原文写作 `PRE_MANIFEST_UNOBSERVED_ADMITTED`（不带 `_NO_BACKFILL` 后缀），二者为**同一放行不回填语义的别名对应**，prereg 原文字节不改，代码 `_pool_info` 与 CSV/summary 统一输出带 `_NO_BACKFILL` 后缀的标签并在 `pool_gate_label_note` 与 `param_wiring_audit.locked_prereg_note_aliases` 记录别名关系。

  **首 manifest 前准入占比与已知段拒入核对（Obs 1）**：首 manifest `min_segment_start_ts=1794228871`（约 2026-11-08）之前的 train 早段无历史 manifest 池证据，该段信号按锁定规则放行但 `pool_at_entry=False`。这部分**属于「首 manifest 前（9/1–11/8）无历史池证据时的锁定放行规则，非 PIT 池已验证样本」**，绝不计入已验证池成员；在已知 manifest 段内，池外信号全部拒入 `skipped_opportunities.csv`（`OUT_OF_POOL_AT_ENTRY`），已知段内 `pool_at_entry=False` 成交数为 **0**（`pool_row_counts.known_segment_pool_at_entry_false_n=0`，全部 10 个 run 实测为 0）。matrix CSV 新增 `pool_at_entry_true_n`、`pool_at_entry_false_n`、`pre_manifest_admitted_n` 三列并与 `trades.csv` 逐行核对一致（`trades_csv_row_n` 同为真实磁盘行数）：

  | 候选 | trades CSV 行数 `trades_csv_row_n` | `pool_at_entry=True` 行数 | 首 manifest 前放行数 `pre_manifest_admitted_n`（=`pool_at_entry=False`） | 首 manifest 前放行占比 | 已知段 `pool_at_entry=False` 成交 |
  |---|---|---|---|---|---|
  | A0 / A1 / A5 | 436 | 274 | 162 | 37.16% | 0 |
  | A2 | 12585 | 3989 | 8596 | 68.30% | 0 |
  | A3 | 9077 | 2878 | 6199 | 68.29% | 0 |
  | A4（腿行） | 4815 | 1823 | 2992 | 62.14% | 0 |
  | A6 / A7 | 0 | 0 | 0 | — | 0 |
  | A8 | 1904 | 650 | 1254 | 65.86% | 0 |
  | A9 | 15342 | 4956 | 10386 | 67.70% | 0 |
- **掉池与生命周期**：`pool_at_entry` 与 `pool_at_exit`（按实际出场或 cutoff 时间戳计算）两列分别记录；以 `pool_at_entry` 定义入场队列；若持仓期间币种掉出池，**仍正常平仓闭合、绝不从分母删除**。A0 冻结 `trades.csv` 中存在 1 笔 `pool_at_entry=True` 且 `pool_at_exit=False` 的真实平仓样本（全样本逐行重算 `pool_members_at` 与 CSV 布尔值 mismatch = 0）。
- **诚实标注的未记录字段**：每段 `hysteresis_before_after = "NOT_RECORDED_IN_MANIFEST"`，掉池原因 `underlying_exchange_drop_cause = "UNKNOWN_NOT_RECORDED_IN_MANIFEST"`（manifest 只记录 `resolved_symbols` 结果，未记录换池触发阈值/迟滞状态或交易所下架原因，绝不编造）；`volume_24h_quote` 仅用 `start_ts` 前已收盘 15m bar 的 `qv` 之和，warmup 窗口不足时标 `NO_PRE_V2_BARS_IN_WARMUP_WINDOW`（值 `None`）。
- **生存偏差（survival bias）边界讨论**：好的一面是池来自当时运行的历史 `run_manifest.resolved_symbols` 而非当前池回填，避免了「用今天还活着的币种回测过去」的典型前视型生存偏差；坏的一面是样本池仍受限于「当时被生产运行器选入 manifest」的条件——从未进入 manifest 的币种、manifest 覆盖空白期内的池变化、以及历史上下架但未触发任何 manifest 记录的标的无法被还原。本轮抓取的 29 个历史并集 symbol + BTC 在公网端点 30/30 全部返回数据、退市抓取失败为 0，但 **30/30 抓取成功 ≠ 池成员选择无偏**。因此所有结果只做探索性描述。

## 4. Prereg 锁定与首次运行时间证明、Holm 家族分离

- **锁定 hash**：`prereg.json` canonical `prereg_sha256 = 70f2fb84d2d52a7d6d95ceb699a08c1e20aef74e27a3a59a7d0b5367a491c76f`，与 `prereg_lock_receipt.json`、10 个 `result.json`、matrix CSV 和 summary 中的 `prereg_sha256` 完全一致；文件字节 sha256 `b5939a065a80e0d3aaefe603afb0fc27fd178b4a45f01b8add764cde7b7ed172`。canonical 算法为 `prereg_common.compute_prereg_sha256`（`sort_keys=True, separators=(',',':'), ensure_ascii=False, allow_nan=False`，排除 `prereg_sha256` 与 `locked_at_unix` 后 sha256）。
- **时间先后证明**：`prereg.locked_at_utc = 2027-01-01T13:09:27.045Z` **严格早于** `first_matrix_run_lock.json` 的 `first_run_started_at_utc = 2027-01-01T13:30:03.612Z`（相差 20 分 36.567 秒），且早于 10 个候选各自的 `candidate_run_started_at_utc`。`first_matrix_run_lock.json` 以 `"x"` 排他创建，文件 sha256 `ea662f51cc00a909be573404dab9de02a99b0c19144c432e3bb2d9583967c3e1`，`first_run_lock_prereg_sha256_matches = True`。`run_matrix` 在创建任何 run 目录或 summary/CSV 之前先校验 canonical hash 与 receipt，篡改即抛含 `PREREG_HASH_MISMATCH` 的 `CostPreregMismatchError`。
- **锁定参数不可改**：`prereg.json` 覆盖全部 §6.5 块与 A0–A9 锁定数值（train `[2026-09-01, 2026-11-01)`、val `[2026-11-01, 2026-12-01)`、lockbox `[2026-12-01, 1798272000)`，按 `entry_time` 划分、`no_random_shuffle=True`，lockbox 类型标签 `PRE_V2_HISTORICAL_HOLDOUT_NOT_V2_CONFIRMATORY_OOS`）。所有规则事前锁定，未做任何参数选择或择优。
- **家族分离**：探索 Holm 家族 `task4_pre_v2_exploration_family` = `['A2', 'A3', 'A4', 'A5', 'A9']`，`m = 5`，`alpha = 0.05`。v2 确认家族 `v2_confirmatory_family` = `['H1', 'H4', 'H5']`，`m = 3`，`status = "NOT_RUN"`，`holm_called_on_v2_family = False`，`v2_holm_p_adj` 全为 `None`。矩阵 summary `exploration_vs_v2_holm_separated = True`。未进入探索家族的候选在 CSV 标 `holm_family = not_in_exploration_holm_family`，A6/A7 标 `holm_family = v2_confirmatory_family` 且 `p_holm_exploration` 为空。
- **非评估成员不缩分母**：`holm_adjust` 对 `None` 的 p 值以 `p_for_holm = 1.0` 参与排序但保留原 `m`（且 `p_raw` 仍为 `None`），绝不通过把 `NOT_EVALUATED` 成员踢出家族来缩小分母。输入防御加固：非 `None` 的 p 值若为非数值/bool/NaN/inf 或不在 `[0,1]`、`alpha` 若为非有限/bool 或不在 `(0,1)` 均抛 `ValueError`；每项输出记录实际阈值 `alpha_used`（历史键名 `holm_reject_alpha_05` 保留兼容但判定阈值以传入 `alpha` 为准，docstring 已注明）。

## 5. A0–A9 总矩阵（中文可读表）

说明：`n/cluster/sk` 分别为仓位数 / `symbol|utc_day` 聚类数 / 跳过行数；`CI` 为 cluster bootstrap 95% CI；`lt5` 为 `left_tail_5pct`（USDT）；fold 均值顺序为 train / val / lockbox 净均值。A6/A7 指标为 `None`（表中记 `—`，CSV 中为空串，**不是 0**）。

| ID | status / 工程完整性 | n / cluster / sk | 意图分母 | net_mean (USDT) | net_sum (USDT) | 95% CI | MDE | lt5 | folds train/val/lockbox（翻号?） | NC 状态（关键结果） | p_raw / p_holm（探索） | Holm 拒绝 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A0 | `NOT_ESTABLISHED` / `PASS` | 436 / 333 / 2 | 438 | -0.6443 | -280.92 | [-0.9291, -0.3677] | 0.4286 | -4.0330 | -0.4784 / -0.7661 / -0.6987（否） | PASS | 0.001996 / — | 否 |
| A1 | `NOT_ESTABLISHED` / `PASS` | 436 / 333 / 2 | 438 | -0.6443 | -280.92 | [-0.9294, -0.3566] | 0.4181 | -4.0330 | -0.4784 / -0.7661 / -0.6987（否） | FAIL（真实 M18=MISS；合成捕获） | 0.001996 / — | 否 |
| A2 | `NOT_ESTABLISHED` / `PASS` | 12585 / 3117 / 9838 | 22423 | -0.3806 | -4790.07 | [-0.4159, -0.3462] | 0.0504 | -2.6454 | -0.3920 / -0.3279 / -0.4146（否） | PASS | 0.001996 / 0.009980 | 是（负侧） |
| A3 | `NOT_ESTABLISHED` / `PASS` | 9077 / 3082 / 22821 | 31898 | -0.3874 | -3516.80 | [-0.4918, -0.2675] | 0.1593 | -4.7776 | -0.4290 / -0.4147 / -0.1947（否） | PASS | 0.001996 / 0.009980 | 是（负侧） |
| A4 | `NOT_ESTABLISHED` / `PASS` | 681 / 620 / 0 | 4815 | -0.2539 | -172.91 | [-0.6156, 0.0937] | 0.5438 | -5.8486 | -0.3605 / 0.5426 / -0.7502（是） | PASS（beta PIT/合成2/乱序 NC 全过） | 0.169661 / 0.169661 | 否 |
| A5 | `NOT_ESTABLISHED` / `PASS` | 436 / 333 / 2 | 438 | -3.3222 | -1448.46 | [-3.7072, -2.9646] | 0.5314 | -7.1331 | -2.8682 / -3.1818 / -3.8716（否） | PASS | 0.001996 / 0.009980 | 是（负侧） |
| A6 | `NOT_EVALUATED` / `NOT_EVALUATED` | — / — / 0 | 0 | — | — | — | — | — | — | `NOT_RUN`（v2 未运行） | — / — | 否（不进 Holm） |
| A7 | `NOT_EVALUATED` / `NOT_EVALUATED` | — / — / 0 | 0 | — | — | — | — | — | — | `NOT_RUN`（v2 未运行） | — / — | 否（不进 Holm） |
| A8 | `NOT_ESTABLISHED` / `PASS` | 1904 / 1113 / 190 | 2094 | -0.1735 | -330.28 | [-1.0712, 0.5921] | 1.1597 | -17.8363 | -0.2551 / 0.0392 / -0.2118（是） | PASS（funding 时间平移捕获） | 0.704591 / — | 否 |
| A9 | `NOT_ESTABLISHED` / `PASS` | 15342 / 3140 / 52702 | 68044 | -1.0644 | -16330.09 | [-1.1643, -0.9542] | 0.1614 | -8.0272 | -1.0887 / -0.9108 / -1.1856（否） | PASS（±1 bar 时间平移捕获） | 0.001996 / 0.009980 | 是（负侧） |

注：A0/A8 不在探索 Holm 家族内（CSV `p_holm_exploration` 为空串）；A1 是 MEASUREMENT 上下文标注，不进 Holm 家族；所有行的 `strategy_verdict` 与 `live_permission` 均为 `NO_GO`。A1 的 `negative_controls.status = FAIL` 是真实数据 M18 `MISS` 的如实映射，其工程 `execution_integrity_status = PASS` 依据 spec §A1 规定（正控、时间戳与 CSV 回读通过且负控诚实评估）。

### 5.1 探索 Holm 精确数值表（`m=5`）

| 候选 | p_raw（双侧 bootstrap） | p_for_holm | p_holm | holm_reject_alpha_05 | 净均值符号与含义 |
|---|---|---|---|---|---|
| A2 | 0.001996007984031936 | 0.001996007984031936 | 0.00998003992015968 | `True` | `net_mean=-0.380617 < 0`：拒绝「均值为 0」但方向为显著亏损，**非 alpha** |
| A3 | 0.001996007984031936 | 0.001996007984031936 | 0.00998003992015968 | `True` | `net_mean=-0.387440 < 0`：拒绝「均值为 0」但方向为显著亏损，**非 alpha** |
| A4 | 0.16966067864271456 | 0.16966067864271456 | 0.16966067864271456 | `False` | `net_mean=-0.253902 < 0`：未拒绝（不显著，且点估计同样为负） |
| A5 | 0.001996007984031936 | 0.001996007984031936 | 0.00998003992015968 | `True` | `net_mean=-3.322154 < 0`：拒绝「均值为 0」但方向为显著亏损，**非 alpha** |
| A9 | 0.001996007984031936 | 0.001996007984031936 | 0.00998003992015968 | `True` | `net_mean=-1.064405 < 0`：拒绝「均值为 0」但方向为显著亏损，**非 alpha** |

## 6. A0 基线、A1 regime 测量与 M18 `MISS` 背景

### 6.1 A0（BASELINE）与 W_all `-62.7701` vs `-61.3970` 桥接

- A0 pre-v2 主结果：436 笔仓位（聚类 333、Kish `n_eff=273.1264`），源信号分母 438（2 条重复决策去重跳过，见 `skipped_opportunities.csv`）。净均值 `-0.6443066925`、净和 `-280.9177179418`，95% CI `[-0.929082, -0.367717]`，MDE `0.428627`，`lt5=-4.033003`，CVaR5 `-5.533575`。train/val/lockbox 净均值分别为 `-0.478369` / `-0.766107` / `-0.698672`，无翻号但全部为负。主模式 `natural_legacy_exit`（`exit_sim` legacy 出场，max_hold_bars=32），`admin_32bar_mtm` 并行基准见 `result.json['admin_32bar_mtm_benchmark']`（两者均与 CSV 主行口径清楚分离）。
- **W_all 已发布桥接（`label=W_ALL_PUBLISHED_DESCRIPTIVE_BRIDGE_ONLY_NOT_PRE_V2_METRICS`，绝不混入 pre-v2 CSV 指标）**：
  - 账本实际全腿 `ledger_net_pnl_full = -62.7701`（精确 `-62.77005875151046`，来源 `reports/research/20270101_fill_model_stress.json` 路径 `ledger_baseline_reference.net_pnl_full_sum_ledger`，并在 `baseline_reproduction.json` `w_all_independent_rebuild.net_exact` 独立复现）。
  - `exit_sim` 模拟基线 `sim_baseline_sum = -61.397`（精确 `-61.39695963944961`）。精确差 `sim - book = +1.3730991120608493`（即账本 − 模拟 ≈ `-1.3731` USDT）。
  - **代码事实原因**：只读 `scripts/analysis/opt20261226/exit_sim.py` 不实现 Q3/Q4 `Q4_DEFENSIVE_EXIT` 动态减仓/平仓及部分象限动态收紧规则；且模拟采用固定入场与固定 32 bar 行政 MTM 约定，而账本为真实生命周期出场，成本口径还存在 close-only 与 full cost 差异。非 Q4 防御样本校准：平均绝对差 `0.0383` USDT、中位差 `0.0` USDT（来源 `section6_counterfactual_and_mechanism_audit.simulator_vs_book_calibration_from_C`），印证 `-1.3731` 差异主要来自未建模的 Q4 防御规则与终点/成本约定，而非模拟器算术错误。
  - **样本与窗口范围区别**：W_all 桥接是已发布窗口账本闭合队列 `n=23`（`W_all ledger closed cohort n=23 (published window, not pre-v2 Sep-Dec full universe)`）；本报告 pre-v2 A0 是 `[2026-09-01, 1798272000)` 内所有 pre-v2 日志信号固定 200 USDT 名义仓位 `n=436`。两者绝不能互相替代或混算。

### 6.2 A1（MEASUREMENT）regime 上下文与 M18 负控诚实结果

- A1 不修改入场许可（`entry_allow_deny_changed=False`；A1 **自身拒绝数** `rejected_opportunities_n=0`，但继承 A0 源信号去重的 **2 条 `DUPLICATE_DECISION_DEDUPED` skipped**，故 `skipped_opportunities.csv` 实际 **2 行**、`n_skipped=2`、`intention_denominator_n = 436 + 2 = 438`，`denominator_basis` 与 note 已按此更正，与 CSV 行数一致），在 A0 的 436 笔交易上标注 BTC 1h 收盘已确认的三态 regime。状态覆盖率：`TREND_UP=0.2170`、`TREND_DOWN=0.4234`、`CHOP=0.3596`；regime 切换率 `1.0233` 次/天；持仓期发生 regime 切换的交易 `44` 笔。
  - 桶 `TREND_UP`：`n=108`、`cluster_n=86`、`net_mean=-0.545523`、CI `[-1.071681, -0.030473]`、`lt5=-3.583581`（三个桶净均值同样全部为负，仅作上下文描述，不作入场过滤建议）。
  - 桶 `TREND_DOWN`：`n=180`、`cluster_n=139`、`net_mean=-0.532984`、CI `[-0.939148, -0.083072]`、`lt5=-4.123287`（三个桶净均值同样全部为负，仅作上下文描述，不作入场过滤建议）。
  - 桶 `CHOP`：`n=148`、`cluster_n=126`、`net_mean=-0.851784`、CI `[-1.330086, -0.354447]`、`lt5=-3.427193`（三个桶净均值同样全部为负，仅作上下文描述，不作入场过滤建议）。
  - `UNKNOWN_LABEL` 桶单独列出（`n_trades=0`，`counted_without_fabricated_label=True`），不编造标签。
- **正控**：合成 BTC 植入 regime 序列标签匹配率 `1.0`（精确时间戳匹配 `True`）。
- **负控（M18）**：合成植入强效应测试得到 `m18_verdict=FAIL_EXPECTED_NEGATIVE_CONTROL`（`collapse_amount=0.023918 >= delta_min=0.001402`，`negative_control_caught=True`）。但**真实 pre-v2 BTC**（指标 `spread_next4h`，shift=4 根 1h bar）：`metric_clean=2.31522127e-05`、`metric_shifted=-6.27254136e-04`、`collapse_amount=-6.04101923e-04`（负值，方向未向零坍缩）< `delta_min=0.0005`，故 `m18_verdict = MISS`；shift+1 sidecar 同样 `MISS`。
- **含义与外部参照**：真实数据上干净 regime 指标本身已极微弱（2.3e-5），平移后并未比噪声更塌缩，说明该 regime 价差指标对时间配对不敏感、M18 判据在此指标上未能区分——这是判据/指标局限的诚实信号，绝不粉饰。外部 Nate `nateemma/strategies` 的 `regime/VERDICT.md` 同样给出 `VERDICT: FAIL`（见 GitHub 审查报告 §3.4，标 `UNVERIFIED_AUTHOR_CLAIM` / G1 文档内容观察），两边独立指向 regime 择时过滤缺乏稳健增量。A1 的 skipped CSV 中 2 条继承自 A0 源级重复去重，已在 `denominator_basis` 中披露。A1 `by_regime` 各桶 `bucket_power_status` 仅取白名单值 `PASS`/`UNDERPOWERED`（原说明串移至 `bucket_power_detail_label`）；同理全矩阵 `metrics.power_reference_status` 仅取 `PASS`/`UNDERPOWERED`，原说明串移至 `power_reference_detail_label`（`POWER_REFERENCES_MET_EXPLORATORY_ONLY` / `UNDER_POWERED_CLUSTER_OR_MDE_REFERENCE_NOT_MET`），不改变任何 power 判定结果。

## 7. A2 回撤收回、A3 通道突破基准（非择优）

- **A2**（15m EMA20 回撤+收回，1h EMA20/50 定方向，固定 legacy 出场）：`n_positions=12585`、聚类 `3117`、`skipped=9838`、意图分母 `22423`；净均值 `-0.380617`、净和 `-4790.07`、CI `[-0.415896, -0.346242]`、MDE `0.050401`、`lt5=-2.645446`，三 fold 全负无翻号。`gross_to_cost_ratio`（ratio of sums）= `0.0483`（毛收益仅为成本的负/极低比，成本吞噬严重）。
  - 漂移（下一 bar open 起）：`T+1h` 毛漂移均值 `1.9264` bps、扣成本后均值 `-0.3614` USDT（右删失 `1` 笔）；主 horizon `T+2h` 毛漂移 `2.7549` bps、扣成本后 `-0.3448` USDT（右删失 `4` 笔）；`T+4h` 扣成本后 `-0.2958` USDT。`lag_cost_usdt` 公式为 `side_sign*(fill_price - signal_close)*qty`（正数=不利滑点成本，LONG gap-up 为正）。
  - 配对负控：clean 信号重算与 `verify_a2_reclaim_pairing` 通过，打乱 signal↔bar 配对抛精确 `A2_ASSERT_RECLAIM_PAIRING_INTACT`。`pairing_integrity_checks` 同时披露乱序配对样本净均值（clean 子样本 `-0.534684` vs shuffled 子样本 `-0.510479`）仅作描述性敏感性——**负控证明依赖断言抛错（red），不依赖随机打乱后的 PnL 符号**。
- **A3**（Donchian 20/10 通道排除当根、Wilder ATR14、2×ATR 初始止损、反向 10 通道排除当根出场、下一 open 成交）：主参数 `n_positions=9077`、聚类 `3082`、`skipped=22821`、意图分母 `31898`；净均值 `-0.387440`、净和 `-3516.80`、CI `[-0.491790, -0.267530]`、`lt5=-4.777596`。注意其 `gross_pnl_sum` 约 `+114.31` USDT 而费用+滑点合计约 `3631.10` USDT，毛 edge 近乎为零、成本将净值打为深负。
- **A3 三组参数全部 `parameter_role = SANITY_CHECK_NOT_FOR_SELECTION`（绝不择优）**：

| 参数组 | entry/exit lookback | stop_atr_mult | is_primary | n_positions | net_mean | parameter_role |
|---|---|---|---|---|---|---|
| 20/10/ATR×2.0 | 20 / 10 | 2.0 | `True` | 9077 | -0.387440 | `SANITY_CHECK_NOT_FOR_SELECTION` |
| 20/10/ATR×1.5 | 20 / 10 | 1.5 | `False` | 9765 | -0.371009 | `SANITY_CHECK_NOT_FOR_SELECTION` |
| 20/10/ATR×2.5 | 20 / 10 | 2.5 | `False` | 8643 | -0.392771 | `SANITY_CHECK_NOT_FOR_SELECTION` |

尽管邻近参数 `stop_atr_mult=1.5` 的 `net_mean=-0.3710` 数值上略高于主参数 `-0.3874`，按预注册纪律 `selection_from_sanity_checks_performed=False`，绝不挑选较好者替换主参数。A3 乱序信号配对与未来函数通道两类负控均精确抛 `A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING` 与 `A3_ASSERT_CHANNEL_PIT_NO_FUTURE_BAR`。

## 8. A4 beta 残差截面多空（双臂独立结果、腿成本/资金费/容量）

A4 在 1h 网格（`decision_ts = t_sig + 3600`）计算 PIT beta（窗口 W=96 根 1h simple return、`ret_clip=0.25`、OLS cov/var），残差 `resid_j = r_asset_j - beta_j * r_btc_j` 严格使用逐 bar 当时 beta。两臂**各自独立腿子账本**，不混算：

| 臂（arm） | 角色 | n_positions（腿） | cluster_n | net_mean（主口径 ex-funding） | net_sum | 95% CI | MDE | lt5 | folds train / val / lockbox | 翻号 |
|---|---|---|---|---|---|---|---|---|---|---|
| `residual_mean_reversion`（z 分数回归，主臂） | 主臂（进矩阵主 metrics） | 681 | 620 | -0.253902 | -172.9070 | [-0.615587, 0.093726] | 0.543779 | -5.848598 | -0.360488 / 0.542606 / -0.750202 | **True** |
| `residual_trend_continuation`（残差动量延续，备选臂） | 备选臂（独立结果） | 4134 | 1513 | -0.167021 | -690.4653 | [-0.427011, 0.104283] | 0.374906 | -7.410126 | -0.267342 / -0.220176 / 0.146132 | **True** |

- **分母与腿粒度约定**：`trades.csv` 共 4815 行腿（MR 681 + TC 4134 = 4815，每腿唯一 `position_id`、共享批次 `pair_id` 与 `arm`/`leg_role` 列）；`n_skipped=0`；`intention_denominator_n` 按全臂唯一腿口径为 4815（已在 `denominator_reconciliation.convention` 说明），而主矩阵行 `n_positions=681`、`metrics` 只统计主臂 MR（`metrics_row_filter={"arm": "residual_mean_reversion"}`）。备选臂 `metrics_by_arm` 用独立 seed 重算并与按 `arm` 过滤磁盘 CSV 完全一致。CSV 新增 `trades_csv_row_n=4815`（真实磁盘 CSV 数据行数），A4 的 CSV `reason_code_summary` 为 `LEG_ROW_CSV_N_4815_PRIMARY_ARM_N_681_UNSELECTED_CANDIDATES_IN_AGGREGATE_COUNTS`（明确指出 4815 是双臂腿行 CSV 数、主臂仓位 681，未选候选在聚合计数中而非 skipped CSV）。
  - **聚合未选/排除候选计数 `unselected_candidate_aggregate`**：`symbol_grid_points_total_n=20242` = 互斥漏斗排除 `2017`（全部为首 manifest 已知/可判段中的 `excluded_out_of_pool_at_entry`）+ `valid_residual_symbol_grid_points_n=18225`（其余 5 个排除类均为 `0`）；双臂候选维度未选计数 `arm_signal_eligible_exceeding_topk_unselected=14782` + `arm_topk_chosen_but_dropped_by_side_imbalance=838` = `15620`；`total_unselected_or_excluded_n = sum(categories.values()) = 17637`（注意前 6 项按 `symbol×grid` 去重、后 2 项按 `arm×batch` 候选计数，单位口径已在 `unit_note` 声明，且 `excluded_or_unselected_breakdown_sum_check=True`、`arm_selected_leg_intentions_before_leg_gates_n=4815`）。
- **腿成本与 funding 桥**：`leg_cost = entry_fee+exit_fee+entry_slippage+exit_slippage+spread+impact`（主 base 场景），主行 `gross_pnl - fees_total - slippage_cost_total = net_pnl_full`（ex-funding）；资金费以 `funding_cashflow` 与 `net_incl_funding_overlay` 单独桥接，不掩盖主口径成本。
- **容量与敞口**：单腿容量上限 `min(100 USDT, 0.01 × 前 24 根 1h quote_volume 之和)`（严格 PIT），低于 5 USDT 记 skip；本轮 698 个调仓网格、1396 条批次记录（507 批无信号跳过），`capacity_truncated_leg_rows_n = 0`、`capacity_excess_notional_usdt_total = 0.0`。腿间 `net_dollar_exposure_mean_abs ≈ 26.21` USDT（多/空桶名义近似等额的美元中性目标，但 beta 加权敞口 `portfolio_beta_exposure_mean_abs ≈ 181.08` 非零——说明美元中性不等于 beta 中性，组合层面仍暴露方向性 beta 风险，这也是 flip/亏损来源之一）。
- **beta PIT 与负控**：合成 `r_asset = 2*r_btc` 正控 `max_abs_err = 0.0`；未来 beta 窗口与乱序 beta 分别精确抛 `A4_ASSERT_BETA_WINDOW_PAST_ONLY` 和 `A4_ASSERT_BETA_TIMESTAMP_ALIGNMENT`；横截面 beta 洗牌描述性 IC 对比 clean `0.008214` vs permuted `-0.024042`。`max_beta_source_close_minus_decision_s = 0`（无未来数据）。

## 9. A5 成本场景与可交易性边界

A5 固定复用 A0 的同一组信号与意图分母（主 `n_positions=436`、`n_skipped=2`、`intention_denominator_n=438`），主 `trades.csv` 与主 `metrics` 采用预锁主成本场景 `primary_cost_scenario="P90"`，`cost_base_net` 等列同时保留其它场景值。`fee_tier = "UNKNOWN"`（生产账户费率档位未经交易所私有接口核实，禁止编造 VIP 档位）。

| 成本场景 | net_mean (USDT) | net_sum (USDT) | n_positions（固定信号集） | 是否主口径 |
|---|---|---|---|---|
| `base` | -0.6443066925 | -280.9177 | 436 | `False` |
| `P75` | -2.4389019697 | -1063.3613 | 436 | `False` |
| `P90` | -3.3221537379 | -1448.4590 | 436 | `True` |
| `severe_stress` | -6.8457030733 | -2984.7265 | 436 | `False` |
| `gap_open_stress` | -0.7454004533 | -324.9946 | 436 | `False` |

- **四主场景同信号数**：`base / P75 / P90 / severe_stress` 均作用于固定 436 笔成交信号（意图分母恒为 438），成本从 base 的 `-0.6443` 单调恶化至 severe_stress 的 `-6.8457`；A0 主口径在 base 已为负，提高成本只是放大负期望。
- **可交易性不可成交过滤（独立 sidecar，不污染主分母）**：按信号锁定的 15m 前一根已收盘 bar `min quote_volume = 50000 USDT`、`max range = 80 bps` 规则，不可交易跳过记录写入独立文件 `tradeability_untradeable_skipped.csv`（219 行 `UNTRADEABLE...` reason code），不重复计入主 `skipped_opportunities.csv`（2 行），保证 A5 与 A0 信号分母严格可比。`fee_tier` 与不可交易规则细节见 `tradeability_gate_sidecar`。
- **生产 `classify_cost_headroom` 负控**：`baseline_pass = True`，6 个负控变体（`cost_double`、`cost_inject_large_spread`、`cost_missing`、`mean_negative`、`funding_missing_unknown`、`ci_crosses_zero`）全部返回非 PASS（`all_negative_variants_non_pass = True`）。

## 10. A6 / A7（v2 确认成员）：仅静态审计，`NOT_EVALUATED`

A6（H5 sizing）与 A7（H4 `early_be_1r`）属于 `v2_confirmatory_family`，正式 readout 未到期，因此 `status`、`strategy_edge_status`、`confirmatory_status`、`execution_status`、`execution_integrity_status` 均为 `NOT_EVALUATED`，`metrics=None`、CSV 数值列为空串、`n_positions=0`、trades/skipped CSV 均为 0 数据行（0 表示审计运行未产生模拟仓位，指标本身为 `None` 而非 0），`formal_holm_status="NOT_RUN"`、`deferred_items_status="NOT_RUN"`、`v2_oos_returns_simulated=False`。

- **共同 v2 prereg 审计**：`prereg_hash` 重算值 `82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730` 与记录值 `82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730` 完全一致；`locked_at_unix = 1798267750 < start_ts = 1798272000`（锁定早于窗口起点）；`git diff` vs `9814ae6f…` 与 BASE `bf868491…` 均为空；`no_confirmatory_holm_run=True`。
- **A6 静态审计**：`r_pct=0.006`、杠杆保证金上限 `leverage_max_margin_cap=4.0` 与只读 config `configs/entry_chain.dry_run_regime_shadow.json` 的 `direct_risk_pct=0.006` 一致（checks 全 True）；用 `decimal.Decimal` + `ROUND_DOWN` 步长取整审计三类用例（正常止损量、微止损触发 4x 名义上限 scale-down、零/非正止损距离 `INVALID_STOP_DISTANCE` 拒单并保留分母披露）。注意 `exchange_filters`（来自只读 `cache.json`，21 个 symbol）不含 prereg 列出的 `ETHUSDT`，实际精度用例按 prereg 顺序保留可用 symbol 并确定性补齐为 `['BTCUSDT', 'BCHUSDT', 'AAVEUSDT']`，替换原因完整记录于 `synthetic_audit.symbol_substitution_note`。`parameter_drift_count=0`。
- **A7 静态审计**：正则从候选文本解析 `trigger_r = 1.0`、`early_breakeven_enabled = True`，并与只读 `exit_sim.py` 的 `EXIT_PROFILES['early_be_1r']` 交叉核对通过（`early_breakeven_trigger_r=1.0`、`early_breakeven_enabled=True`）。所有 A-JSON / `fill_model_stress.json` 引用均带精确 `json_key_path` 动态读取并标 `PUBLISHED_DESCRIPTIVE_REFERENCE_ONLY_NOT_NEW_CONFIRMATION`（非硬编码），例如 H4 `paper_stop_exact_legacy_order` 已发布 `mean_diff=-0.4741`、CI `[-1.3392, 0.3245]`、`left_tail_5pct_diff=-5.7078`、`top5_right_tail_retention=0.9094`（配对 95% CI 跨 0、左尾差为负，即便在已发布 W_all 描述性反事实中也未通过确认标准）以及 placebo 均值差 `-0.2514`。`parameter_drift_count=0`。

## 11. A8 资金费 carry、覆盖审计、10000 账本桥与 A9 分母闭合

### 11.1 A8（资金费截面多空，不在探索 Holm 家族）

- **覆盖审计**：池 29 个历史 symbol 全部有 funding 记录（`symbol_coverage_ratio = 1.0`，`29/29`），跨 symbol `settlement_coverage_ratio` min/median 均为 `1.0`，span 覆盖率 min `0.997135`（阈值 0.9，过阈值 `coverage_thresholds_passed=True`）。覆盖率分母与数值均由冻结 funding 缓存逐 symbol 重算。
  - **预期结算次数两公式差异说明（只披露、不改冻结缓存 JSON）**：冻结缓存内嵌 `expected_count_from_cache`（如 `AAVEUSDT` 为 `349`）与本矩阵 `coverage_audit.per_symbol[*].expected_count_formula` 的 `floor((requested_end_ts - requested_start_ts)/median_interval_s) + 1`（同例 `formula_expected_count = 350`，含左端点的整数商估计）相差至多 1 次边界结算（由窗口端点与首笔结算相位造成）；因此 `settlement_coverage_ratio_from_cache`（分母 `349` → `1.0`）与 `coverage_ratio_of_requested_span`（分母 `350` → `min 0.997134670487106`）并存报告，二者均通过 `0.9` 阈值，冻结缓存 JSON 原字节不动。
- **PIT 时间纪律**：8h 网格 `t_grid`（8h 整数倍），`published_at = funding_time_s <= t_grid` 且 staleness `<= 28800s`，特征六字段 `validate_feature_pit` 全过（`feature_pit_validation.passed_n/checked_n = 10470/10470`）。最低 funding rate K=3 LONG、最高 K=3 SHORT，每腿 200 USDT，下一 15m open 入场、24h 后下一 15m open 出场（超 cutoff 行政 MTM±10bps）。
- **结果与 10000 账本桥**：执行 `1904` 条腿（聚类 `1113`），skipped `190` 腿（含池外跳过 `175` 与 funding 非 `MEASURED_OK`/`NOT_APPLICABLE_PROVEN` 跳过 `15` 腿，**缺失 funding 绝不按 0 填补**：`funding_zero_fill_on_missing_count = 0`），意图分母 `2094`。
- **独立账本恒等式**：`ledger_initial_equity = 10000.0`，`ledger_final_equity = 9669.72145608432`，`net_sum = -330.27854391567934`，`ledger_final_equity - (10000 + net_sum)` 在 `<1e-9` 内成立（`ledger_net_sum_bridge_ok = True`）。主口径把核心 funding 现金流折入 `gross_pnl`/`net_pnl_full`：价格毛 PnL `-123.3598` + funding 现金流 `555.4138` = 含 funding 毛 PnL `432.0540`，再扣成本后净和 `-330.2785`，净均值 `-0.173466`，CI `[-1.071160, 0.592141]`（跨 0）。
- **敏感性与 NC**：folds 净均值 `-0.2551` / `0.0392` / `-0.2118` **出现翻号（True）**；剔除最大 1 笔正 funding 现金流后 `net_sum = -334.6115`、剔除最大 3 笔后 `net_sum = -342.9852`，仍为负。funding 时间戳平移 3600s 负控 `status = PASS`（抛 `A8_ASSERT_FUNDING_ASOF_ALIGNMENT`，`code_matched=True`）。

### 11.2 A9（假突破反转，全分母闭合与独立风险）

- **全分母精确闭合**（`potential_breakout_events.csv` 68044 行，每个 `(symbol, breakout_bar_ts, side)` 唯一 `event_id` 恰好映射到 1 行 trades 或 1 行 skipped）：
  - `potential_total = 68044` = `trade_row_count (15342)` + `skipped_row_count (52702)` = 68044；唯一 `event_id` 数 `68044`。
  - `triggered_event_n (17267)` + `non_triggered_event_n (50777)` = `68044` = `potential_total`；未成交/被跳过的已触发事件 `1925` 笔与非触发事件合计 `52702` = `skipped_row_count`。所有 skipped 行 `reason_code` 非空。
- **独立风险预算与成交锚点**：参考权益 10000 USDT、单笔风险 `risk_pct=0.003` → `risk_amt = 30 USDT`；止损距离 `stop_dist = abs(entry_price - stop_price)`（突破极值 ±10bps 缓冲并设 25bps 最小止损比例下限），数量 `qty = min(max_notional_usdt / entry_price, risk_amt / stop_dist)`（币单位量纲一致：前项限制名义本金上限 `max_notional_usdt=500` USDT，后项限制止损触发风险不超过 30 USDT——prereg 字符串中的 `/entry_price` 作用于名义上限项，精确公式与说明见 `risk_budget_rule.qty_formula_exact_dimension_units`；`initial_risk_usdt = abs(entry_price - stop_price) * qty` 为名义封顶后的实际初始风险）。止损触发以 `stop_price` / `stop_fill_price` 分列，时间出场 `H_exit_bars=16` 后下一 open 或 cutoff MTM+10bps；`atr_pct_rank` 窗口严格排除信号当根。
- **结果与独立性**：成交 15342 笔（LONG `8033` / SHORT `7309`），`net_mean = -1.064405`、`net_sum = -16330.09`、CI `[-1.164314, -0.954195]`、MDE `0.161380`、`lt5=-8.027238`，folds `-1.0887` / `-0.9108` / `-1.1856`（无翻号，全负）。`inspect.signature(generate_a9_signals)` 仅含 `bars / symbol / params` 三个参数，无任何历史仓位、历史止损或账本状态参数（无路径依赖/事后挑止损）。`breakout_bar_ts` 平移 ±900s（1 根 15m bar）双向均精确触发 `A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT`（`code_matched=True`），事件时间戳对齐负控 red 成立。
- **A9 `max_drawdown` 与 `capital_usage_peak_margin_ratio` 口径区分（不可混读）**：A9 `metrics.max_drawdown = 16659.248540792312`（`max_drawdown_pct ≈ 1.6659`）是 `max_drawdown_curve_definition = "CLOSED_POSITION_CUMULATIVE_NET_ORDERED_BY_EXIT_TIME"` 下的**固定名义独立信号平仓累计净额曲线回撤**，不封底于初始权益 `10000` USDT，故回撤绝对值可以超过 `10000`。而 `capital_usage_peak_margin_ratio = 0.37`（实测 `0.37000000000000005`，`capital_usage_mean_margin_ratio ≈ 0.113728`）衡量的是**并发保证金扫描线占用峰值占初始权益 `10000` 的比例**，两者衡量对象完全不同：`max_drawdown > 10000` 绝不代表保证金占用超过 10000 USDT 或账户穿仓。此外 A9 closed-equity 曲线为 paper/sim 独立信号研究口径，**无保证金追缴（margin call）模型**。

## 12. PIT 证据汇总、CSV 独立回读与 UNKNOWN / NOT_RUN / 限制项清单

### 12.1 PIT 五类注入负控、截断不变性、EMA 稳定性与信号类型固定分母

- **五类注入负控**：纯内存 `run_pit_negative_controls()` 实测捕获 `5/5`，`pit_nc_capture_ratio = 1.0`，`clean_positive_controls_passed = 5`，`all_assertion_ids_matched = True`。冻结 `pit_nc_manifest.json`（文件 sha256 `b01456d0612404e82278e1e14bbcd9a520e24642584bb571eb77ad59703d6309`）期望 assertion ID 与实际抛错逐一相等：
  - `PIT_ASSERT_PUBLICATION_LE_CUTOFF`
  - `PIT_ASSERT_NO_BACKFILL_REWRITE`
  - `PIT_ASSERT_MONOTONIC_TIMESTAMPS`
  - `PIT_ASSERT_GRID_COVERAGE_NO_GAP`
  - `PIT_ASSERT_BAR_PUBLICATION_LAG_BOUNDS`
- **截断不变性**：在真实冻结 BTC 15m 前 `1500` 根 bar 上对 EMA20、ATR14、20 根 rolling quantile 做前缀截断重算，`truncation_violation_count = 0`（截断后前缀序列逐点相等，无未来数据渗入历史指标）；`check_no_backfill_rewrite` 对历史回填篡改抛 `PIT_ASSERT_NO_BACKFILL_REWRITE`。
- **EMA 启动长度稳定性**：`ema_stability_ok = True`（`ema_startup_stability_pass = True`），`burn_in_bars = 300` 后 `compared_points_after_burn_in = 100 > 0`、`max_abs_diff_after_burn_in = 0.0`（`<= abs_tol = 1e-06`；初始未预热最大差 `0.664177`，说明 EMA 预热长度不足会造成显著启动偏差，burn-in 后收敛）。新增防空泛通过防御：若 burn-in 后非空可比对点数为 `0`，`check_ema_startup_stability` 返回 `ok=False`（`ema_stability_ok=False`）并标 `reason_code="INSUFFICIENT_TAIL_AFTER_BURN_IN"` 与 `compared_points_after_burn_in=0`；全点有值但超容差时标 `MAX_DIFF_EXCEEDS_ABS_TOL`。
- **负控清单匹配加固**：`pit_nc_manifest_match`（summary 字段 `pit_nc_manifest_matches_expected_5`）不再只数 code 个数，而是逐 case 比对 `(case_id, assertion_id, expected_failure_reason)` 三元组与清单期望完全一致、且 `expected_failure_reason` 排序列表与实际捕获 `observed_assertion_code` 排序列表一致；summary 同时列出 `pit_nc_manifest_case_assertion_ids` 供审计。
- **信号类型固定分母 v2（新文件 `research/strategy_brainstorm_20270101/pit_signal_type_denominator_v2.json`，文件 sha256 `ad166c6d45d5ec628a3216f409205897b484deb0d07de84f9dd5473e8eeadb79`）**：v2 取代 v1 作为当前评估清单，通过 `supersedes_manifest_file_sha256 = ac1aba25667a1f33eec74cd0872ef3c5638f02f866b91c0896c315e2abf98790` 显式引用 v1；旧文件 `pit_signal_type_denominator.json` **逐字节保留未改**（sha 仍为 `ac1aba25…`）。summary `pit_evidence.signal_type_denominator` 指向 v2 路径与 sha，记录 `version="v2"`、`matches_frozen_embedded_summary=True`、`strategy_specific_assertions_all_verified=True`。
  - 分母不变：`expected_signal_type_n = 9`（v2 同时写 `expected_n = 9`）= `evaluated (6)` + `not_evaluated (3)`（`6 + 3 = 9`），已评估 6 类全部 PASS，未测 3 类全部 `NOT_EVALUATED` 且 `counted_as_unbiased=False`、`strategy_specific_assertion_verified=False`（原 reason code 保持）：
    - `LEGACY_AI300_FULL_SCORER_CHAIN` → `NOT_EVALUATED`，reason = `LEGACY_SCORER_CHAIN_REUSED_VIA_LOGGED_DECISIONS_NOT_REIMPLEMENTED_IN_HARNESS`
    - `CVD_ORDERFLOW_SIGNAL` → `NOT_EVALUATED`，reason = `CVD_TICK_DATA_NOT_AVAILABLE_IN_PRE_V2_CACHE`
    - `ML_FEATURE_SIGNAL` → `NOT_EVALUATED`，reason = `ML_MODEL_NOT_TRAINED_NOT_AUTHORIZED`
  - **I-1 按 `signal_type` 取 interval 与策略级断言分派**：interval 不再一刀切 900s，而按类型区分 `1h = 3600s`、`15m = 900s`。`evaluate_signal_type_denominator` 先按 `(signal_type, assertion_id)` 白名单映射表 `_SIGNAL_TYPE_ASSERT_DISPATCH` 匹配：**伪造/未知 `assertion_id`（如 `TOTALLY_FAKE_ASSERTION_ID`）或跨候选错配 `assertion_id` 一律输出 `evaluation_result="FAIL"`、`counted_as_unbiased=False`、`strategy_specific_assertion_verified=False`、`failure_reason_code="UNKNOWN_OR_UNAUTHORIZED_ASSERTION_ID_FOR_SIGNAL_TYPE"`**，绝不落入通用 PIT 检查冒称策略断言通过。命中白名单的 6 类各自执行真实策略级断言函数 + 干净正控 + 专属故障注入（捕获 `PITAssertionError`/`MatrixNegativeControlError` 的 `.code` 精确比对），并在六字段信封上以对应 `interval_s` 验证（含 future lag 注入捕获 `PIT_ASSERT_PUBLICATION_LE_CUTOFF`）：

  | signal_type | interval_s | `assertion_id`（策略专属码） | 分派的策略断言/校验函数 | 干净正控 | 注入专属故障实测 `.code`（`observed_fault_code`） | `strategy_specific_assertion_verified` |
  |---|---|---|---|---|---|---|
  | `DONCHIAN_BREAKOUT_15M` | 900 | `A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING` | `verify_a3_signals_match_recomputed` + `verify_a3_channel_pit` | PASS | `A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING` | `True` |
  | `DONCHIAN_REVERSE_EXIT_15M` | 900 | `A3_ASSERT_REVERSE_CHANNEL_PIT` | `verify_a3_reverse_channel_pit`（反向通道排除当根 low） | PASS | `A3_ASSERT_REVERSE_CHANNEL_PIT`（当根插针 low 注入） | `True` |
  | `PULLBACK_RECLAIM_ENTRY` | 900 | `A2_ASSERT_RECLAIM_PAIRING_INTACT` | `verify_a2_reclaim_pairing`（锁定 A2 参数合成信号） | PASS | `A2_ASSERT_RECLAIM_PAIRING_INTACT`（翻转 side 配对） | `True` |
  | `BETA_RESIDUAL_SIGNAL_1H` | 3600 | `A4_ASSERT_BETA_WINDOW_PAST_ONLY` | `verify_a4_beta_pit`（1h bar 收盘 `t+3600` 对齐 beta 源时点） | PASS | `A4_ASSERT_BETA_WINDOW_PAST_ONLY`（未来窗口 beta） | `True` |
  | `FAILED_BREAKOUT_REVERSAL_ENTRY` | 900 | `A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT` | `verify_a9_event_timestamp_alignment`（锁定 A9 参数合成事件） | PASS | `A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT`（`breakout_bar_ts - interval` 平移） | `True` |
  | `REGIME_CONTEXT_LABEL_1H` | 3600 | `PIT_ASSERT_PUBLICATION_LE_CUTOFF` | `compute_btc_regime_series` + `regime_label_at_decision(interval_s=3600)` 收盘时戳 `close_ts == src+3600 <= decision_ts` + `validate_feature_pit` | PASS | `PIT_ASSERT_PUBLICATION_LE_CUTOFF`（未收盘 1h bar cutoff=`close_ts-1`） | `True` |

### 12.2 CSV 独立回读与防覆盖验证

- **10/10 独立磁盘回读一致**：`verify_run_dir` 对每个 canonical run 目录用全新 `open` + `csv.DictReader` 从磁盘读取 `trades.csv` 与 `skipped_opportunities.csv`（绝不复用 builder 内存对象），按列类型解析（int/bool/str 列显式转换、数值列 float、空串 `None`），并用 `result.json` 内的 `metrics_computation_params` 与 `fold_time_splits` 重新调用 `compute_all_derived_metrics` / fold / fragility / cost_scenarios 计算。全部 10 个目录 `csv_readback_consistent = True`，`metrics_max_abs_diff` 全为 `0.0`（容差 `<1e-9`）；A4 额外按 `arm` 过滤重算 `metrics_by_arm` 也全部一致；每个 `readback_verification.json` 落盘且记录三个文件 sha256。
- **summary 汇总**：`all_csv_readback_consistent = True`、`csv_readback_all_ok = True`、`fixed_matrix_row_denominator_n = 10`（CSV 表头+严格 10 行数据）、`not_evaluated_matrix_row_n = 2`、`evaluated_matrix_row_n = 8`。
- **run 目录非覆盖**：`safe_execute_candidate` 先排他 `mkdir`，同名 `run_id` 抛 `FileExistsError` 且原目录字节完全不变；builder 中途异常保留目录并写入排他 `FAILED_RUN.json`。本轮 `failed_run_overwrite_n = 0`、`overwrites_performed_n = 0`、`overwrite_attempts_refused_n = 0`：Fix-2 未重跑或覆盖首批 q0（`20270101_prereg_70f2fb84d2d5_A{0..9}`）与上一轮 q1（`20270101_prereg_70f2fb84d2d5_q1_A{0..9}`）共 20 个旧目录，而是以新 `run_id_prefix = 20270101_prereg_70f2fb84d2d5_q2` 排他生成 10 个全新目录并提升顶层 CSV/summary；20 个旧目录全部登记于 `superseded_runs`（q0 10 条 `reason="QUALITY_REVIEW_SUPERSEDED_PRESERVED_NOT_OVERWRITTEN"`、q1 10 条 `reason="PARAM_WIRING_AUDIT_METADATA_ACCURACY_FIX_SUPERSEDED_PRESERVED_NOT_OVERWRITTEN"`），`first_matrix_run_lock.json` 已存在故只读引用（`first_run_lock_exclusively_created_now=False` 如实记录，首跑锁字节与时间 `2027-01-01T13:30:03.612Z` 不变）。
- **CSV 新增列与字段映射说明**：新增 `trades_csv_row_n`（trades CSV 真实数据行数，A4=4815、A9=15342 等）、`pool_at_entry_true_n`、`pool_at_entry_false_n`、`pre_manifest_admitted_n`（首 manifest 前放行数，恒等于本批 `pool_at_entry_false_n`）；`cost_gap_net_mean` 列在存在 `gap_open_stress` 场景时取其净均值（`cost_gap_net_mean_source = "gap_open_stress"`），无单独 gap 变体时（如 A4、A8）映射 `severe_stress` 值（`cost_gap_net_mean_source = "severe_stress_alias"`，A4 `-2.9803009510341676`、A8 `-6.621812837462903`），A6/A7 无成本场景时为空串（source `not_applicable_no_cost_scenarios`）；映射关系同时写入 summary `csv_column_notes`。

### 12.3 UNKNOWN / NOT_RUN / NOT_EVALUATED / MODELLED_NOT_OBSERVED 限制项与下一责任方

| 项目 | 状态 / 标记 | 原因 / 边界说明 | 下一责任方与处理时点 |
|---|---|---|---|
| 正式 v2 `H1 / H4 / H5` | `NOT_RUN` | v2 14 天窗口 + 48h 宽限未完成，禁止提前跑确认 Holm | 主理人：2027-01-11 16:00 BJT 后一次性按 `docs/plans/ai300_oos_prereg_v2.json` readout |
| A6 / A7（H5 sizing / H4 保本） | `NOT_EVALUATED` | v2 确认家族锁定成员，本轮仅静态审计，指标 `None`、不进探索 Holm | 主理人：同上 readout 时点；本轮 `parameter_drift_count=0` 保持冻结 |
| 生产实际费率档位 `fee_tier` | `UNKNOWN` | 禁止触碰交易所私有接口核实账户费率档位；仅用公开/预注册成本场景建模 | 主理人（仅在离线授权审计或既有只读账单导出可用时核对）；本轮 A5 以多场景覆盖不确定性 |
| 资金费缺失腿 | 跳过而非 0（非 `UNKNOWN` 填零） | 15 腿因 `FUNDING_COVERAGE_UNKNOWN` 等非证明可用状态跳过；`funding_zero_fill_on_missing_count=0` | 离线研究实现者（后续若扩展缓存需重新走新预注册轮次） |
| 历史池 hysteresis / 掉池原因 | `UNKNOWN`（`NOT_RECORDED_IN_MANIFEST`） | 历史 `run_manifest` 不记录迟滞状态与下架/掉池触发原因 | 主理人 / 运维侧（如未来要记录需在 `src/` 治理流程另行提案，本轮禁改 `src/`） |
| 3 个未覆盖信号类型 | `NOT_EVALUATED` | `LEGACY_SCORER_CHAIN_REUSED_VIA_LOGGED_DECISIONS_NOT_REIMPLEMENTED_IN_HARNESS`、`CVD_TICK_DATA_NOT_AVAILABLE_IN_PRE_V2_CACHE`、`ML_MODEL_NOT_TRAINED_NOT_AUTHORIZED` | 离线研究实现者 / 主理人（分别需要 legacy 链路纯函数化、合规历史 CVD tick 数据、以及明确 ML 治理授权，当前均无） |
| A1 真实 BTC M18 负控 | `negative_control_status=FAIL`（`m18_verdict=MISS`） | 干净指标本身极微弱，平移未向 0 坍缩；判据在该指标上区分力不足 | 研究主理人（不得通过调指标/调平移参数事后凑 red；如需新判据须新预注册） |
| 行政 MTM 出场价、建模滑点/冲击/点差 | `MODELLED_NOT_OBSERVED` | 右删失仓位按最后 pre-v2 close ±10bps 行政 MTM 而非真实市场平仓成交；滑点/冲击为预注册成本模型而非逐笔盘口实测成交 | 全体研究者解释结果时保留此限制；A5 成本压力场景仅作敏感性上界参考 |
| A8 组合 funding 毛收益集中度与翻号 | 探索性风险提示（非独立状态词） | 剔除 top1/top3 极端正 funding print 后净和仍负；val fold 净均值微正造成 fold 翻号 | 主理人（不进入探索 Holm，不据此追加参数微调） |

### 12.4 参数接线审计（I-2）、新旧 run 核心指标对比与质量审查修复核验

- **Prereg 参数接线（`param_wiring_audit`，Fix-2 元数据真实性修正）**：锁定 `prereg.json` 未改一字节。每个候选的 `result.json` 与 matrix summary 均写入同一 `param_wiring_audit`（两者逐字段一致），`rule_parameters` 完整覆盖该候选全部叶级 prereg 键（`_flatten_prereg_leaf_keys` 与 `rule_parameters` 键集有自检相等断言，不等即抛 `PARAM_WIRING_SPEC_COVERAGE_MISMATCH`，已取消「非文本/非别名一律默认 `WIRED`」分支），共 **148** 个叶键按真实代码读取事实分为四类状态：
  - `WIRED`（**87** 个）：代码确实从该 prereg 路径读取并影响规则/计价/核验的键；`code_reader` 非空、写明真实变量/表达式与函数并带实测行号锚点（禁止模板泛串），由测试逐条回读引用源码行确认含对应叶键名。
  - `V2_PREREG_SOURCED_CROSS_CHECKED`（**5** 个）：A6 `r_pct`、`leverage_max_margin_cap`（实际读 v2 `confirmatory_family.H5.*`）与 A7 `early_breakeven_enabled`（`exit_sim.EXIT_PROFILES`）、`control_profile`、`admin_bars`（v2 `H4`/profile 核对）；`code_reader` 写明真实来源 `docs/plans/ai300_oos_prereg_v2.json …` / `EXIT_PROFILES` 及 `experiment_matrix.py:<实测行号>`。
  - `NON_RULE_METADATA`（**50** 个，汇总进各候选 `non_rule_metadata_keys` 与 `non_rule_metadata_key_notes`）：未按键读取的键、文本规则说明串或纯状态/标签回显字段（每条附真实原因与实际生效来源，`code_reader=""`），例如 A0 `profile`/`fill_assumption`/`admin_followup_bars_benchmark`（代码用字面量 `32`）/`fee_bps_per_side` 与 `slippage_bps_per_side`（实际读 Task 3 cost prereg `spec.get`）/`exclude_mirror_flags`（实际用 `is_mirror`）/`dedupe_key` 等 15 键、A1 `interval_s`（字面量 `3600`）与 `m18.shift_bars_also_reported`、A3 `regime_breakdown_btc_1h`（无条件计算）与 `sanity_check_selection_allowed`（硬编码 `False`）、A5 `notional_usdt`/`leverage_ref`（经 `build_a0` 读 `a0p` 生效）与 `tradeability_rule.*` 未读子键、A6/A7 `status`/`confirmatory_status`/`v2_member`/A7 `candidate_profile_label` 标签键、A9 `risk_budget_rule` 与 `atr_pct_quantile`。
  - `REFERENCE_ALIAS`（**6** 个，汇总进 `reference_alias_keys`，`code_reader=""` 且附 `effective_prereg_key`）：A3 顶层 `entry_lookback`/`exit_lookback`/`stop_atr_mult`/`atr_period` 指向真实生效键 `candidate_definitions.A3.base_params.*`（其中顶层 `atr_period` 另被 A9 `resolve_a9_atr_period` 作为回退读取），以及 A4 `notional_target_usdt` 与 A9 `notional_usdt_cap_ref`。
  - 各候选 `status_counts`（WIRED / V2 / NON_RULE_METADATA / REFERENCE_ALIAS）：A0=`4/0/15/0`、A1=`17/0/2/0`、A2=`9/0/2/0`、A3=`9/0/3/4`、A4=`13/0/7/1`、A5=`8/0/7/0`、A6=`2/2/4/0`、A7=`1/3/4/0`、A8=`11/0/4/0`、A9=`13/0/2/1`。`code_line_reference_basis` 如实声明行号由 `_src_loc` 按代码片段 needle 在当前源码实测定位（排除审计定义块自身区间防自引用），非手填固定行号。
  - **A8 `rebalance_every_hours`**：读 `a8p["rebalance_every_hours"]`（锁定值 `8`，乘 3600 = `28800s`），经 `build_a8_rebalance_grid` 生成调仓网格（旧代码写死 8h 常量，锁定值下结果不变；敏感性测试改 4h 网格点数增加）。
  - **A8 `primary_cost_scenario`**：读 `primary_scen = str(a8p["primary_cost_scenario"])`（锁定值实测 `"base"`），替换硬编码 `"base"`，行构造与 `cost_scenarios` 汇总均使用该变量；`result.json['primary_cost_scenario']` 如实汇报 `"base"`。
  - **A3 `non_overlap_per_symbol`**：读 `non_overlap_cfg = bool(a3_cfg["non_overlap_per_symbol"])`（锁定 `True`）控制 `fill_ts < busy_until` 的 `POSITION_ALREADY_OPEN` 拒绝；内存敏感性测试中 `True` 时 `POSITION_ALREADY_OPEN` 拒绝 1808 次，改 `False` 后降为 0、仓位显著增多，证明参数真实生效。
  - **A3 `leverage_ref`**：读 `lev_ref_cfg = float(a3_cfg["leverage_ref"])`（锁定 `5.0`），与 `a0p_lev(ctx) = 5.0` **相等**，故主样本 `margin_usdt = notional / lev_ref`（200/5 = 40 USDT）完全不变；敏感性测试改 `10.0` 时保证金减半。
  - **A3 `atr_pct_rank` 窗口**：改用 A3 自身 `base_params.entry_lookback`（`param_source_key="candidate_definitions.A3.base_params.entry_lookback"`，值 `20`），不再借用 A9 的 `atr_pct_lookback_bars=96`。该列仅为描述列（不进信号、止损或出场规则），故新 A3 `trades.csv` 中 `atr_pct_rank` 列值随窗口更正变化，但 `n_positions`/`net_mean`/`net_sum` 与全部绩效指标与旧 run 完全一致（`result.json['a3_rule_param_sources']` 记录来源键）。
  - **A9 `atr15_cached` 周期**：A9 锁定 prereg 中**无独立数值 `atr_period` 键**（只有 `atr_pct_lookback_bars=96` 与非规则 `atr_pct_quantile=0.5`），如实记录而不编造。`resolve_a9_atr_period(a9p, prereg)` 优先读 `candidate_definitions.A9.atr_period`（若存在覆盖则生效，`param_source_key="candidate_definitions.A9.atr_period"`），当前正式运行显式回退共享锁定 15m ATR 周期键 `candidate_definitions.A3.atr_period`（值 `14`，`param_source_key="candidate_definitions.A3.atr_period"`，resolution 说明写入 `param_wiring_audit` 与 A9 `independence_and_signature_audit.atr_period_resolution`）；`_simulate_a9_reversal_position` 改调 `ctx.atr15_cached(sym, atr_period_resolved)`。敏感性测试验证显式注入 `A9.atr_period=21` 时读取的 ATR 序列周期与数值随之改变。
  - **非规则元数据键声明**：`candidate_definitions.A9.atr_pct_quantile = 0.5` 为**非规则说明键**——不参与信号过滤、分位过滤、仓位计算或任何输出过滤，其 `status="NON_RULE_METADATA"`。A9 的 `result.json` 顶层 `non_rule_metadata_keys` 现如实列出全部 2 个非规则键（`candidate_definitions.A9.risk_budget_rule`、`candidate_definitions.A9.atr_pct_quantile`），与 `param_wiring_audit.non_rule_metadata_keys` 一致，A9 原有 `non_rule_metadata_keys_declaration` 亦保留；全矩阵 10 个 `result.json` 顶层 `non_rule_metadata_keys` 合计 50 个非规则键；locked prereg 键不删改。
  - **参考别名对照（`reference_alias_keys`）**：6 个别名条目的 `rule_parameters.status` 均为 `REFERENCE_ALIAS`，而 `reference_alias_keys` 映射内另保留细分对照说明字段（值一致且代码未读该别名键时 `status="REFERENCE_ALIAS_SAME_VALUE_UNUSED_BY_CODE"`）。A4 `notional_target_usdt` 对照实际生效键 `notional_per_leg_usdt`；A9 `notional_usdt_cap_ref` 对照实际生效键 `max_notional_usdt`（均为 `500.0`，代码读 `max_notional_usdt`）。
  - **locked prereg 文本说明**：`risk_budget_rule` 字符串中 `/entry_price` 量纲位置笔误与 `pool_gate_rule_detail` 中 `PRE_MANIFEST_UNOBSERVED_ADMITTED` 标签别名仅在代码注释、`locked_prereg_note_aliases` 与 MD 解释，`prereg.json` 字节 sha256 `b5939a06…`、canonical `prereg_sha256=70f2fb84…` 不变。
- **I-2 参数敏感性测试（纯内存合成，离线）**：`tests/test_opt20270101_pit_matrix.py::test_quality_i2_prereg_param_wiring_and_sensitivity` 覆盖 A8 `rebalance_every_hours`（8h vs 4h 网格长度与步长 `28800` vs `14400`s）、A3 `non_overlap_per_symbol`（True/False）与 `leverage_ref`（5/10）以及 A9 ATR 周期（14 默认 / 21 显式 override）对实际模拟输出的影响，并核对 summary 与全部新 run `result.json` 的 `param_wiring_audit` 及 A3 不引用 A9 键。

**新旧 run 核心指标逐候选对比**（下表为上一轮 q0 → q1 对比存档，来源 `q1_old_new_metric_comparison.json` 与新旧 `result.json` 实测；旧目录逐字节未动）。**本轮 q1 → q2 对比**：q2 仅修正 `param_wiring_audit` 元数据分类与 `code_reader` 锚点说明、并为 `build_a8_rebalance_grid` 的 `end_ts` 提供有效默认 `V2_START_TS`（所有既有调用点本已显式传入 `end_ts`，故运行路径不变）；实测 q1 vs q2 全部 10 个候选 `n_positions` 全等、`net_mean` 差 `0.0`、`net_sum` 差 `0.0`（A6/A7 三项均为 `None`，保持一致 `NOT_EVALUATED`），下表 q0/q1 数值即 q2 当前数值。当前 canonical CSV sha256 为 `ae4851b2125ac66ade07192f069a79b6ca05290cec8ca12fe48a241a60bef4bb`，summary JSON sha256 为 `62fb3c914e7c015a7a7483f722ee177f5575cc8c82959b2b49b0acac2fd41170`（README 同步记录）：

| 候选 | 旧 `n_positions` → 新 `n_positions` | 旧 `net_mean` | 新 `net_mean` | 旧 `net_sum` | 新 `net_sum` | `abs(diff)`（n / mean / sum） | 差异原因说明 |
|---|---|---|---|---|---|---|---|
| A0 | 436 → 436 | -0.6443066925270253 | -0.6443066925270253 | -280.91771794178305 | -280.91771794178305 | 0 / 0.0 / 0.0 | 无（仅 `pool_gate_status` 标签字符串与新增审计/元数据字段） |
| A1 | 436 → 436 | -0.6443066925270253 | -0.6443066925270253 | -280.91771794178305 | -280.91771794178305 | 0 / 0.0 / 0.0 | 无（仅 A1 skipped note/`denominator_basis` 文字更正与桶状态白名单拆分） |
| A2 | 12585 → 12585 | -0.380617285213136 | -0.380617285213136 | -4790.068534407316 | -4790.068534407316 | 0 / 0.0 / 0.0 | 无（仅池标签字符串） |
| A3 | 9077 → 9077 | -0.38744031210735924 | -0.38744031210735924 | -3516.7957129984998 | -3516.7957129984998 | 0 / 0.0 / 0.0 | 绩效零差异；仅描述列 `atr_pct_rank` 窗口改 A3 `entry_lookback=20` 与池标签字符串变化 |
| A4 | 681 → 681 | -0.2539016662510501 | -0.2539016662510501 | -172.90703471696511 | -172.90703471696511 | 0 / 0.0 / 0.0 | 无（新增聚合未选计数与 `reason_code_summary`/`trades_csv_row_n` 列值；`verify_a4_beta_pit` 去重复算不改结果） |
| A5 | 436 → 436 | -3.322153737918018 | -3.322153737918018 | -1448.4590297322559 | -1448.4590297322559 | 0 / 0.0 / 0.0 | 无（仅池标签字符串） |
| A6 | `None` → `None` | —（`None`） | —（`None`） | —（`None`） | —（`None`） | 不变（均 `NOT_EVALUATED`） | 无（v2 确认家族禁跑） |
| A7 | `None` → `None` | —（`None`） | —（`None`） | —（`None`） | —（`None`） | 不变（均 `NOT_EVALUATED`） | 无（v2 确认家族禁跑） |
| A8 | 1904 → 1904 | -0.17346562180445343 | -0.17346562180445343 | -330.27854391567934 | -330.27854391567934 | 0 / 0.0 / 0.0 | 无（`rebalance_every_hours=8`/`primary_cost_scenario="base"` 读出值与原硬编码一致） |
| A9 | 15342 → 15342 | -1.0644045695904634 | -1.0644045695904634 | -16330.094906656888 | -16330.094906656888 | 0 / 0.0 / 0.0 | 无（`resolve_a9_atr_period` 回退值 `14` 与原硬编码周期一致） |

- **Minor 修复汇总锚点**：
  - Obs 1：统一池标签 + 3 个池 CSV 列 + `trades_csv_row_n` + `pool_row_counts` 写入 `result.json` 并在 `verify_run_dir` 独立磁盘核对（`pool_row_counts_match` 等键纳入 `readback_verification.json` 与 `denominator_reconciliation_ok`）；A0≈37.16%、A2≈68.30%、A3≈68.29% 首 manifest 前放行占比已在上文披露。
  - Obs 2：A1 `n_skipped=2`、2 行 skipped CSV、自身拒绝 0 与继承 2 条去重 skipped、意图分母 438，测试断言 `n_skipped == 2`。
  - Obs 3：`docs/research/20270101_github_strategy_review.md:68` 收窄为 483–517 `reset_custom_data`/OHLCV 准备、588–618 `_get_close_rate`/`_get_close_rate_for_stoploss` 出场/止损定价；`github_strategy_review_fetch.py` 删除 `if False else None`、nautilus 候选路径支持 `crates/`（`.py/.pyx/.rs`）、未来重跑 bundle 顶层含 `gh_authenticated_api_status`/`gh_authenticated_reason_code`（经 `gh_auth_bundle_status_fields`），**冻结 bundle 与 per-repo JSON 字节不动**（bundle `bundle_payload_sha256` 恒为 `165266f8e6716a956f03c3bfb28a8975dec2c447a2c4ffb356ae1aa2d331e605`）。
  - Obs 4：右删失保守叠加公式不改，代码注释 + `result.json.right_censored_cost_rule` + MD 披露与实测行数（见 §2）。
  - Obs 5 / Minor 8 / Minor 7 / Minor 9 / Minor 10：`trades_csv_row_n`、A4 `reason_code_summary` 与聚合未选分类计数；`power_reference_status`/`bucket_power_status` 白名单 `PASS`/`UNDERPOWERED` 与 detail label；`cost_gap_net_mean` `severe_stress` 别名映射及 `cost_gap_net_mean_source` 列与 `csv_column_notes`；`holm_adjust` 非 bool/有限/`[0,1]` p 值与 `(0,1)` alpha 校验并写 `alpha_used`、`quantile_linear` 与 `ema_series` 拒绝 NaN/inf、`_group_rows_by_position` 缺/非有限 `net_pnl_full` 抛 `ValueError`（并注释同 position 多行时 risk 求和、margin 取首行的规则）、`check_ema_startup_stability` burn-in 后 0 点返回失败与 `INSUFFICIENT_TAIL_AFTER_BURN_IN`；测试中原 4 处恒真断言全部改为时间戳索引/open 查表价格、`tie_merged_count`、beta NC 字段与 OOS log 事件字段的实质断言；`fetch_pre_v2_research_cache.py` `TIMEOUT=(5,20)` 且 HTTP 400 仅 `code==-1121` 判 symbol 无效/退市、其余 400 抛含错误码的客户端/参数错误；`run_matrix` 的 `8`/`2` 改用 `evaluated_row_n`/`not_evaluated_row_n`；`pit_nc_manifest_match` 完整比对 case/assertion/reason 三元组；预期结算次数两公式差异已在上文说明（不改缓存 JSON）。

## 13. 最终声明

本轮 Task 4 全部产物仅用于 AI300 `20270101` 研究闭环的离线 pre-v2 探索与 PIT/工程完整性验证。所有探索候选的成本后净期望均为负或未评估；Holm 调整后的 4 个统计拒绝全部是**显著亏损方向**的拒绝而非正 alpha；真实 regime M18 负控 `MISS` 与 fold 翻号均已如实披露。正式 v2 `H1 / H4 / H5` 仍为 `NOT_RUN`，须等待 **2027-01-11 16:00 BJT** 之后按锁定预注册执行。

`strategy_verdict = "NO_GO"`  
`live_permission = "NO_GO"`
