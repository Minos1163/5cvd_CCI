# AI300 20270101 Task 3：成交/止损双序与跳空压力、成本与 Funding 四场景、终态 Readout 决策树报告

> 研究范围声明（最高优先级）【配置声明】【代码事实】：本报告仅覆盖离线只读市场数据缓存、对已观测 `W_all` 23 笔平仓持仓的描述性成交/成本压力测试，以及纯合成终态输入的 §11.3 决策树策略模拟。全程遵守 `NO_LIVE / NO_EXCHANGE_MUTATION / OOS_PARAMETER_FREEZE`：未下任何实盘或测试网订单、未触碰交易所账户/持仓状态、未重启任何 VPS 或进程、未修改任何生产策略参数、未运行正式确认性 H1/H4/H5 Holm 裁决（`formal_h1_h4_h5_status = "NOT_RUN"`）。顶层 `strategy_verdict = "NO_GO"`、`live_permission = "NO_GO"` 恒成立；各 JSON 顶层 `status = "PASS"` 仅表示工程计算完整性、parity、不变量与负控校验通过（`status_semantics` 已显式声明），绝不代表策略盈利或实盘准入。

- 生成基准时间：fill `2027-01-01T12:28:41.782Z`、cost `2027-01-01T12:28:43.825Z`、tree `2027-01-01T12:28:44.087Z`（`readout_decision_tree.json` 另记 `computed_at_utc`）。

- 预注册锁定【代码事实】：`research/strategy_brainstorm_20270101/cost_scenarios_prereg.json`，`prereg_version=task3-fill-cost-tree-prereg-v1`，`locked_at_utc=2027-01-01T11:58:15.470Z`，canonical `prereg_sha256=73a898f2a3ec9f1f23c63aede72b32927e459261503e0738847c09eadf145a31`，文件 `prereg_file_sha256=20f484f65fca7ebe980185cee8cd8cff94a17f33b34c1b2e259da171fa2d05d6`。三个批算模块均验证 `prereg_locked_before_compute=True`（锁时间严格早于 `computed_at_utc`），哈希篡改抛 `CostPreregMismatchError`（测试覆盖 3 个批算入口）。

- 治理哈希与保护路径【代码事实】：`criterion_hash()` = `9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4`；`scripts/analysis/opt20261226/exit_sim.py` 相对 `9814ae6f98b7397ffa23220470cb045bdf32fda0` 与 `BASE_SHA=d525646...` diff 均为空（`exit_sim_file_sha256=1a9d078c66bded69597aa70f11d8828d7bbb6b332419392331dcb0711c8252ab`）。规范保护目录与 Task 2 `m18_prereg.json` / `m18_denominator_manifest.json` 相对 BASE 0 diff（SEALED 时点前已存在的受保护文件相对 SEALED 亦无修改/删除；SEALED→BASE 间新增的周度报告为 Task 1/2 既有提交产物，本任务未触碰）。

- OOS 污染风险声明【日志实跑】：已向 `research/strategy_brainstorm_20270101/oos_deviation_log.jsonl` 幂等追加唯一事件 `event_id="task3_offline_fill_cost_tree_20270101"`（`event_type="offline_experiment"`、`risk_tag="OOS_CONTAMINATION_RISK"`、`contamination_risk_level="MEDIUM"`、`vps_restarted=False`）。追加前字节长度 3650、SHA256 `4bb0d6c0103156186a6b56733b2756b8e1ccbcfac2f06c95bb7d2724ca8d7d0a`；追加后长度 4407、SHA256 `66a6506931f9516615dd2d5b2a23be63b294aa681d6f68e87664b02b632f121c`，旧字节为严格前缀，重复调用 `append_oos_event` 返回 `False` 不重复追加。**`W_all` 已观测持仓与 v2 OOS 窗口（`start_ts=1798272000` 至 `2027-01-09 16:00 BJT`）重叠，本报告所有描述性结论严禁用于调参 v2 H1/H4/H5。**


## 1. 代码事实锚点（精确 file:line）与为何 exact stop 不等于实盘成交

【代码事实】以下行号均从当前工作树逐行动态核实（完整记录见 `20270101_fill_model_stress.json` `code_facts`）：

| 锚点文件:行号 | 当前行文本 | 含义 |
|---|---|---|
| `src/observability/paper_trading.py:478` | `if _stop_hit(position.side, high, low, position.stop_price):` | 纸面账本 `_stop_hit` 命中后以 `position.stop_price` 传入平仓 |
| `src/observability/paper_trading.py:487` | `position.stop_price,` | 纸面账本 `_stop_hit` 命中后以 `position.stop_price` 传入平仓 |
| `src/observability/paper_trading.py:543` | `tp_price,` | 纸面账本止盈以 `tp_price` 传入 |
| `src/observability/paper_trading.py:502` | `reason = "Q4_DEFENSIVE_EXIT"` | Q4 防御平仓分支入口 / `_close_fraction` 定义行 |
| `src/observability/paper_trading.py:650` | `def _close_fraction(` | Q4 防御平仓分支入口 / `_close_fraction` 定义行 |
| `src/observability/paper_trading.py:444` | `"cost_source": "constant_assumption",` | 成本来源标记 `constant_assumption`（固定费率常数模型） |
| `scripts/analysis/opt20261226/exit_sim.py:72` | `FILL_ASSUMPTIONS = (` | `FILL_ASSUMPTIONS` 元组定义起点 |
| `scripts/analysis/opt20261226/exit_sim.py:213` | `fill_p = stop_price` | `fill_p = stop_price`（默认止损精确价成交） |
| `scripts/analysis/opt20261226/exit_sim.py:216` | `if side == "LONG" and o < stop_price:` | `tp_first` 分支下开盘跳空穿止损才改用 `o` |
| `scripts/analysis/opt20261226/exit_sim.py:228` | `# TP 判定（每根最多触发一档，与现有 paper_trading 一致）` | 每根 15m bar 最多触发一档 TP（注释与规则起点） |
| `scripts/analysis/opt20261226/exit_sim.py:245` | `# 敏感性分支：同 bar TP 后把新止损再查一次（若同 bar 回踩到 BE）` | `tp_first` 下 TP 后同 bar 再查新止损（如回踩保本位）的敏感性分支 |

【代码事实】生产纸面账本 PaperTradingLedger 在 15m bar 循环中一旦 _stop_hit 成立，直接以 position.stop_price 作为成交价格参数调用 _close_fraction（成交时序 timestamp 为 kline bar timestamp，即 15m bar 开盘秒），并不按 bar open 跳空穿价调整成交价；TP 以 tp_price 成交，Q4/Q3 防御/成本保本超时/最大持有以 bar close 成交。在 _close_fraction 内再按固定 fee_bps=5 / slippage_bps=5 常数另扣成本（cost_source='constant_assumption'）。离线 exit_sim.py 同样在 paper_stop_exact_legacy_order 下恒以 fill_p = stop_price 成交（仅 tp_first 分支在开盘穿止损时用 bar open）。因此『止损恒等于 stop_price 成交』是纸面账本与离线模拟器的记账约定，绝非实盘止损单无滑点、必能在 stop_price 成交的证明；实盘 stop-market 在跳空/流动性缺口时成交价由交易所撮合决定，可能显著差于 stop_price。

补充【代码事实】：纸面账本常规平仓、Q4 防御/超时与最大持有平仓使用 15m bar `close`（见 `paper_trading.py` bar 循环及 `_close_fraction` 实现），费用与滑点在 `_close_fraction` 内按常数 `fee_bps=5`、`slippage_bps=5` 另扣，`cost_source="constant_assumption"`。`decisions.jsonl` 本地 15m OHLC 聚合与冻结 1m 聚合在共享 2787 根 15m bar 上 `max_abs_d=0.0`；本地账本 `net_pnl_full` 合计 `-62.7701`（精确 `-62.77005875151046`），固定入场 legacy 模拟基线合计 `-61.39696`（与 C-JSON `baseline_sum=-61.397` 差 `0.0`），差额来源于账本自然生命周期/Q3/Q4 防御覆盖与模拟器 32-bar 行政持有口径差异（已在 JSON `ledger_baseline_reference` 中单独标注，绝不混淆 `close-only net_pnl` 与全周期 `net_pnl_full`）。


## 2. 公开数据冻结缓存 provenance、离线保证与网络 GET 请求计数

【日志实跑】缓存仅通过公开只读 REST `GET https://fapi.binance.com/fapi/v1/klines`（`interval=1m, limit=1500`）与 `GET https://fapi.binance.com/fapi/v1/fundingRate`（`limit=1000`）获取；`timeout=(5, 20)`，直连最多 3 次有界退避重试，直连失败才回退代理 `http://127.0.0.1:12334`；无任何下单/账户/签名接口。脚本 `requests` 仅用于一次性抓取，测试与批算完全不导入触发网络。

| 项目 | 1m Klines 缓存 | Funding 缓存 |
|---|---|---|
| 路径 | `research/strategy_brainstorm_20270101/market_cache/klines_1m_w_all_fill_stress_20270101.json` | `research/strategy_brainstorm_20270101/market_cache/funding_history_w_all_20270101.json` |
| 抓取时间 `fetched_at_utc` | `2027-01-01T11:56:40Z` | `2027-01-01T11:56:41Z` |
| 行数 | `41820` bars | `230` 行 |
| symbol 列表 | `BCHUSDT, BNBUSDT, ENAUSDT, NEARUSDT, SOLUSDT, SUIUSDT, TAOUSDT, UNIUSDT`（8 个） | `BCHUSDT, BNBUSDT, ENAUSDT, NEARUSDT, SOLUSDT, SUIUSDT, TAOUSDT, UNIUSDT`（8 个） |
| 覆盖范围（秒，unix seconds） | `[1798223400, 1798775940]`（`close_time_s = open_time_s + 59`） | `{"unit": "unix_seconds", "min_funding_time_s": 1798142400, "max_funding_time_s": 1798790400}` |
| 请求 URL 数 | `31`（每请求原始响应 `response_sha256` 共 `31` 个） | `8` |
| 规范化行 `payload_sha256` | `6ab367bcd6e1870aabbfca1f0f9a1d11ea3a7f1ce2a8d8f8337120fa7c2c931c` | `080417a22ae6ca7765e42b3a314f9973d2668497b5f852237b3dc2ae81ee9182` |
| 落盘文件 SHA256 | `68d276e45dbd139127ef94bf32c6c1a8946a366e7aa9e5edc874352da38f8f92` | `41951533110625ec8a4726b631fa153c1e2c486327ec20b216683af1d8848a67` |
| 单次缓存任务 GET 统计 | `klines_success=31, funding_success=8, total_success=39, total_http_attempts=39`（全部直连第 1 次尝试成功、0 重试、0 代理回退） | 与 1m 同一抓取会话内完成 8 个 funding 请求 |

分 symbol 1m 覆盖与缺口【代码事实】（单位：open_time unix 秒，每桶 15 根连续 1m 聚合为 1 根 15m，缺失不补造）：

| Symbol | bar 数 | min_open_ts | max_open_ts（最后一根 t） | 连续预期根数 | gap_count |
|---|---:|---:|---:|---:|---:|
| `BCHUSDT` | 5700 | 1798418700 | 1798760640 | 5700 | 0 |
| `BNBUSDT` | 5760 | 1798237800 | 1798583340 | 5760 | 0 |
| `ENAUSDT` | 4350 | 1798506900 | 1798767840 | 4350 | 0 |
| `NEARUSDT` | 8655 | 1798256700 | 1798775940 | 8655 | 0 |
| `SOLUSDT` | 570 | 1798370100 | 1798404240 | 570 | 0 |
| `SUIUSDT` | 570 | 1798505100 | 1798539240 | 570 | 0 |
| `TAOUSDT` | 7080 | 1798257600 | 1798682340 | 7080 | 0 |
| `UNIUSDT` | 9135 | 1798223400 | 1798771440 | 9135 | 0 |

窗口与上下文说明【配置声明】：每个仓位 1m 覆盖 `floor_min(entry_time)-30*60` 至 `max(ceil_min(close_ts)+2*3600, ceil_min(entry+32*900)+3600)`（并夹到已收盘时间），因此同时满足 close+2h 规范要求与 H4 方法备案所需的 32 根 15m 出场模拟上下文；同 symbol 多仓位窗口取连续并集后分页。23 笔持仓入场后可用 15m bar 数最少为 `35` 根。funding 抓取窗口为 `[min_entry_time - 86400, max_close_ts + 86400]`。funding 行同时保存显式命名的 `funding_time_ms` 与 `funding_time_s = funding_time_ms // 1000`（消除毫秒/秒混用歧义）。

网络 GET 总尝试次数如实披露【日志实跑】：第一次运行抓取脚本（39 次成功 GET：31 klines + 8 funding，直连全部一次成功）后发现本地落盘 dict 漏写 `bars_by_symbol`/`funding_by_symbol` 行数据键（仅统计行数有值），修复序列化字段后用 `--force` 重跑一次完整抓取并落盘（再次 39 次成功 GET，零重试、零代理）。**全过程累计公开网络 GET 尝试 = 78 次（39×2），其中成功响应 = 78 次；两次抓取得到的规范化行 `payload_sha256` 完全一致（行数据确定性相同），最终冻结缓存采用第二次完整落盘文件（`fetched_at_utc` 为 11:56:40Z / 11:56:41Z），缓存内 `network_get_stats_for_whole_cache_job` 记录的是该单次落盘任务的 39 次请求。** 修复重抓发生在任何策略/成本批算与预注册锁定之前（批算在 11:58:15.470Z 锁预注册之后才运行）。

离线保证【代码事实】：所有计算函数默认 `offline=True`，缓存缺失直接抛 `FileNotFoundError`，绝不回退联网；`tests/test_opt20270101_fill_cost_tree.py` 的 autouse fixture 用 monkeypatch 将 `socket.socket` 替换为抛 `RuntimeError` 的函数，22 个测试全程在断网条件下通过。


## 3. 执行事件状态机、显式成交字段与数量守恒（不改 exit_sim.py）

【代码事实】新模块 `scripts/analysis/opt20270101/fill_model_stress.py` 实现纯 Python 显式状态机回放，不修改 `exit_sim.py`，而是只读导入 `simulate_exit` 与 `EXIT_PROFILES` 做交叉核验。关键设计（全部已写入锁定预注册）：

1. **固定入场 legacy profile**：`risk_dist = entry * stop_pct`，TP 档 `TP_LEVELS=(1.2, 2.0, 3.0)` / 比例 `TP_FRACTIONS=(0.4, 0.35, 0.25)`（源自 `CANONICAL_EXIT_SPEC`），保本/追踪偏移 `be_buffer=0.001`（复用 `apply_be_or_trail`）；`cost_timeout_bars=8`（仅未 TP 且 `gross < rt_cost_est*0.5` 时按 bar close 平），`max_hold_bars=32`；费用 `fee_bps=5`/`slippage_bps=5` 并按 `entry_cost_total*frac` 摊分，`rem_frac` 每腿扣减后 `round(..., 10)`。

2. **顶层层位状态机每 bar 最多 1 次转移**：状态按 bar 起止净仓位定义——`OPEN`（`rem_frac==1` 且无 TP 消耗）、`CLOSED`（`rem_frac<=0`）、其余 `REDUCED`；仅当 bar 起止状态不同才发出 **1 条** `state_transition` 记录（如 `OPEN -> CLOSED` 或 `OPEN -> REDUCED`）。同 bar 内的多条 TP/SL 执行腿仍逐腿显式写入 `execution_events` 与 CSV `events_json`（含 `same_bar_multi_leg_fill` / `legs_executed_in_this_bar` 标记），绝不隐藏同 bar 多腿或双触。实测真实 15m/1m 回放 `max_top_level_transitions_per_bar_observed = 1`、`one_transition_per_bar_invariant_ok = True`；合成同 bar 同时触 TP+SL 与跳空测试亦通过。

3. **TP/SL 同 bar 规则**：主规则与 legacy 对齐——默认/legacy 顺序每根 15m bar 先查 SL，未平完才查 TP，TP 每 bar 最多 1 档后 `break`；`stop_first` 显式按止损优先并在穿价时取不利成交价；`tp_first` 先查 TP 触发并执行保本/追踪移动后，在该 bar 剩余价格区间内基于**移动后的当前 `stop_price`** 重查 SL（修复了早期用 bar 初旧 `sl_touch` 导致 0.743 USDT 偏差的缺陷后，parity 恢复 `max_abs_diff=0.0`）。

4. **显式执行事件字段**【代码事实】：每条 stop/exit 执行事件均记录 `trigger_time`（触发 bar 的 ts 秒）、`trigger_price`（止损触发时当前 `stop_price` 或 TP 触发价/超时参考价）、`order_submit_time`（模型显式设为 `ts`，并附 `order_submit_time_resolution` 说明 bar 开盘秒代理、真实 bar 内下单秒不可观测）、`order_submit_price`（模型当前与参考价相同）、`fill_time`（等于该腿 bar ts）、`fill_price` 与 `fill_vwap`、`fill_quantity`、`requested_quantity`、`remaining_quantity`、`partial_fill`（bool）。三个价格字段按代码实际传参严格区分（读 `close_part` 调用点核实）：止损腿 `decision_price = stop_price`、`submit_price = stop_price`；TP 腿 `decision_price = tp_p`（TP 档位价）、`submit_price = tp_p`；成本超时/最大持有按收盘价平仓腿 `decision_price = c15`（bar close）。`mark_price` 传当前执行腿所在 bar 的 `close`（15m 主路径传 `c` 15m 收盘价，1m 路径传 `mc` 1m 收盘价，15m 边界/回退腿传 `c15`），并以 `mark_price_proxy` 标记 `BAR_CLOSE` / `BAR_CLOSE_1M` / `BAR_CLOSE_15M`——`mark_price` 与 `fill_price` 数值可相等，但字段语义独立，绝不混同。外加 `reason` 与 `stop_provenance`。数量守恒断言 `sum(closed_qty) + remaining_qty == initial_quantity`（容差内）通过；`order_fill_ratio=0.5` 部分成交单测验证 `remaining_quantity`、未成交意图计数与 `partial_fill=True` 均正确。


## 4. 成交/止损变体结果、parity、1m 路径约束与合理顺序反号

### 4.1 Parity 与不变量【代码事实】

- `paper_stop_exact_legacy_order` vs `exit_sim.simulate_exit`：23 笔全部核对，`baseline_parity_n=23`、`max_abs_diff_baseline=0.0`（容差 1e-9）。

- `tp_first` vs `simulate_exit(..., fill_assumption='tp_first_and_open_gap_stress')`：`tp_first_parity_n=23`、`tp_first_max_abs_diff=0.0`。

- 合计 `parity_check_count=46`（baseline + tp_first 两侧总检查数），其中 `baseline_parity_check_count=23`、`baseline_parity_mismatch_count=0`、`tp_first_parity_check_count=23`、`tp_first_parity_mismatch_count=0`；`parity_mismatch_count=0` 口径为两侧总 mismatch 之和（baseline + tp_first，实测均为 0）。`exit_sim.py` diff 为 `0`。

- 指标口径【配置声明】：变体表 `net_sum` / `net_mean` 为模拟器扣除上述 fee/slippage 常数模型后的全腿净额 `sim_net_after_fee_model`（不是账本 `net_pnl_full`，账本 `net_pnl_full` 单列为 `-62.7701`）；`left_tail_5pct` 为线性插值 `pos=q*(n-1)` 在 `q=0.05` 的分位数；MFE/MAE 为持仓路径上的浮动盈亏 USDT 均值/中位数（同一固定入场持仓集计算）；`fill_failure_rate` 分母为出场意图订单数 `intended_exit_order_count`（出场单全部按模型成交时为真实计算得到的 `0.0`，`dual_order_mean` 因是合成均值中点而非可执行路径，按规范置 `None` 不补 0 并给 `reason_code`）。


### 4.2 全部 9 个主变体表（n=23）【代码事实】

| Variant | net_sum | net_mean | paired_mean_diff vs base | left_tail_5% | L5_diff | MFE mean/med | MAE mean/med | fill_failure_rate | trigger / stop_trigger / fill_events |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `paper_stop_exact_legacy_order` | -61.3970 | -2.6694 | 0.0000 | -20.2183 | 0.0000 | 11.7427/2.1535 | -9.1167/-6.9923 | 0.0 | 15 / 15 / 37 |
| `stop_first` | -61.4894 | -2.6735 | -0.0040 | -20.2183 | 0.0000 | 11.7427/2.1535 | -9.1167/-6.9923 | 0.0 | 15 / 15 / 37 |
| `tp_first` | -62.1400 | -2.7017 | -0.0323 | -20.2183 | 0.0000 | 11.7427/2.1535 | -8.7741/-5.4621 | 0.0 | 15 / 15 / 37 |
| `dual_order_mean` | -61.8147 | -2.6876 | -0.0182 | -20.2183 | -0.0416 | 11.7427/2.1535 | -8.9454/-5.4621 | None | 0 / 0 / 0 |
| `stop_first_gap_exact_stop` | -61.3970 | -2.6694 | 0.0000 | -20.2183 | 0.0000 | 11.7427/2.1535 | -9.1167/-6.9923 | 0.0 | 15 / 15 / 37 |
| `stop_first_open_plus_slippage_10bps` | -73.9907 | -3.2170 | -0.5476 | -21.3724 | -1.3903 | 11.7427/2.1535 | -9.1167/-6.9923 | 0.0 | 15 / 15 / 37 |
| `stop_first_open_plus_slippage_25bps` | -92.7426 | -4.0323 | -1.3629 | -23.1035 | -3.4757 | 11.7427/2.1535 | -9.1167/-6.9923 | 0.0 | 15 / 15 / 37 |
| `public_1m_path_constrained` | -61.3970 | -2.6694 | 0.0000 | -20.2183 | 0.0000 | 11.7245/2.1535 | -8.1745/-5.4621 | 0.0 | 15 / 15 / 37 |
| `public_1m_path_tp_first` | -61.3970 | -2.6694 | 0.0000 | -20.2183 | 0.0000 | 11.7245/2.1535 | -8.1745/-5.4621 | 0.0 | 15 / 15 / 37 |

注：基线 `paper_stop_exact_legacy_order` 对自身配对差 `paired_mean_diff` 与 `left_tail_5pct_diff` 恒为 `0.0`（JSON `paired_vs_paper_stop_exact_baseline` 中为真实计算 `0.0`，非缺测 None）。

解读【代码事实】【推论】：

- `paper_stop_exact_legacy_order` net_sum `-61.3970`（mean `-2.6694`）；`stop_first` `-61.4894`（配对均差 `-0.0040`，仅 1 笔差 `-0.0924`，22 笔为 0）；`tp_first` `-62.1400`（相对 baseline 更差 `-0.7431` sum，主要源于 TP 后 BE 重查在同 bar 回踩保本）；`dual_order_mean` `-61.8147`（仅为 `stop_first`/`tp_first` 算术平均的合成中点，不可当作真实路径）。

- 跳空穿价与额外滑点压力对结果影响远大于止损/止盈先后顺序：10bps 额外滑点带变体 `stop_first_open_plus_slippage_10bps` net_sum `-73.9907`（左尾 5% 恶化至 `-21.3724`），25bps 变体 `-92.7426`（左尾 `-23.1035`）。止损穿价滑点带函数：LONG 卖出止损在 `open < stop` 跳空时 `min(open, stop)`（即 `open`）再向下扣额外 bps；SHORT 买入止损在 `open > stop` 跳空时 `max(open, stop)`（即 `open`）再向上加额外 bps；`open` 假设在跳空时取 `open`、未跳空取 `stop`；`stop` 假设恒取 `stop`。单测验证 LONG/SHORT 两方向不利价格排序。


### 4.3 1m 路径约束、双触与歧义【代码事实】

- 23 笔持仓持有窗口 1m 覆盖率：均值 `1.0`、最小 `1.0`；持有窗口缺失 1m bar 总数 `0`；回退 `15M_ONLY_1M_GAP` 的持仓数 `0`（`fabricated_1m_bar_count=0`，任何缺失绝不捏造 1m bar）。

- 真实 15m 双触 bar 计数：`dual_touch_15m_bar_count`（legacy 基线访问口径）`0`，1m 路径口径 `0`；`ambiguity_position_count=0`，同 1m 歧义 bar 数 `0`。因此 1m bracket `[net_bracket_min, net_bracket_max]` 合计 = `[-61.3970, -61.3970]`，平均 bracket 宽 `0.0000`。

- 1m 逐根走 `stop_first` 子路径 mean net `-2.6694` 与 `tp_first` 子路径 mean net `-2.6694` 完全相等，两子路径与 `paper_stop_exact_legacy_order` 基线净额差均为 `0.0`（因为真实样本 15m 双触数为 0 且无同 1m 双触）。

- 合成测试已单独证明规则有效性：15m 内不同分钟分别触 TP/SL 时由 1m 顺序确定（`ambiguity=False`）；同一根 1m 内同时触及 TP 与 SL 时设 `ambiguity=True` 并输出 min/max 净额 bracket；缺 10 根 1m 时输出 `intrabar_path_source="15M_ONLY_1M_GAP"`、缺失计数 10 且不补造 bar。


### 4.4 H4 方法备案（仅方法描述，非正式 H4 裁决）与合理顺序反号规则

【代码事实】候选方法为 `early_be_1r` 固定入场对照（标签 `DESCRIPTIVE_METHOD_ONLY_NOT_CONFIRMATORY_H4_VERDICT`），正式 H4 仍为 `NOT_RUN`。三种合理顺序下 candidate-minus-control 配对差：

| 合理顺序 | 配对 n | candidate net sum | control net sum | paired net mean diff | left_tail_5pct_diff | min/max 单笔差 |
|---|---:|---:|---:|---:|---:|---|
| `paper_stop_exact_legacy_order` | 23 | -72.3022 | -61.3970 | -0.4741 | -5.7078 | -7.9708/3.4075 |
| `stop_first` | 23 | -73.5407 | -61.4894 | -0.5240 | -5.6246 | -9.2092/3.4075 |
| `tp_first` | 23 | -58.7325 | -62.1400 | 0.1482 | 0.0000 | 0.0000/3.4075 |

- 反号检验【代码事实】：mean paired diff 分别为 `-0.474142`（`paper_stop_exact_legacy_order`）、`-0.523968`（`stop_first`）、`+0.148153`（`tp_first`），严格跨 0 反号（`sign_flip_observed=True`、`reason_code=SIGN_FLIP_ACROSS_REASONABLE_FILL_ORDERS`）。按预注册反号规则，绝不挑选对候选最有利的 `tp_first`，输出 `fill_sensitivity_verdict="NOT_ESTABLISHED"`、`conclusion_robustness="NOT_ESTABLISHED"`。

- 双序偏向【代码事实】：`paired_mean_diff_stop_first - paired_mean_diff_tp_first = -0.6721` USDT，标签 `FAVORS_CONTROL_IN_STOP_FIRST_RELATIVE_TO_TP_FIRST`——即在 `stop_first` 相对 `tp_first` 下结果更偏向 control（legacy）而非 `early_be_1r` 候选。

- 预注册反号规则【配置声明】：对合理顺序集合 `{paper_stop_exact_legacy_order, stop_first, tp_first}` 的 candidate-minus-control 配对均差 `d_o`，若 `max(d_o)>0 且 min(d_o)<0`，或 `stop_first` 与 `tp_first` 配对均差严格异号（乘积 `<0`），则判反号并标 `NOT_ESTABLISHED`；差恰为 0 不算反号（记原因码）；第二层跳空压力规则为 0.75x `fixed_quantity` 在 exact 与 open_gap/gap_slip 间配对均差严格非零变号。单测正控（同号不反号）与反控（异号判 `NOT_ESTABLISHED`）均通过。


## 5. 0.75x / 1.25x 止损宽度配对闭合（n=23）与第二跳空压力

【代码事实】复用 `weekly_counterfactual_20270101.py` 的止损宽度与 clamp 约定（`min_stop_pct=0.005`、`max_stop_pct=0.04`），只读交叉核对 C-JSON：0.75x 与 1.25x 的 `exact_stop` 各单元 candidate/baseline sum 与 C-JSON 四舍五入后差异均为 `0.0`。所有配对按固定 `position_id` 闭合：

- `stop_0_75x_paired_n = 23`，`stop_1_25x_paired_n = 23`，`pairing_closure_n = 23`，`unmatched_count = 0`，`paired_position_ids_match_control = True`。

- 配对指标口径：`left_tail_5pct_diff = quantile_linear(候选减对照逐笔配对差序列, 0.05)`（与 `ab_pairing`/C-JSON 一致），同时 JSON 另列 `left_tail_5pct_level_diff`（左尾水平值之差）。

| 宽度单元 | clamp 笔数 | fill_stress 模式 | paired n | candidate net sum | candidate mean | paired mean diff | L5 diff | min/max 单笔差 |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| `stop_tight_0_75x__fixed_quantity` | 20 | `exact_stop` | 23 | -57.4739 | -2.4989 | 0.1706 | -8.2127 | -18.2455/8.1278 |
| `stop_tight_0_75x__fixed_quantity` | 20 | `stop_first_open_gap` | 23 | -57.5663 | -2.5029 | 0.1706 | -8.2127 | -18.2455/8.1278 |
| `stop_tight_0_75x__fixed_quantity` | 20 | `stop_first_gap_slip_10bps` | 23 | -71.2094 | -3.0961 | 0.1209 | -8.2127 | -18.6867/7.4797 |
| `stop_tight_0_75x__fixed_quantity` | 20 | `stop_first_gap_slip_25bps` | 23 | -91.6741 | -3.9858 | 0.0465 | -8.2127 | -19.3486/6.5076 |
| `stop_tight_0_75x__fixed_1R_risk_scaled_qty` | 20 | `exact_stop` | 23 | -76.2334 | -3.3145 | -0.6451 | -2.0052 | -22.5386/9.3408 |
| `stop_tight_0_75x__fixed_1R_risk_scaled_qty` | 20 | `stop_first_open_gap` | 23 | -76.3567 | -3.3199 | -0.6464 | -2.0052 | -22.5386/9.3408 |
| `stop_tight_0_75x__fixed_1R_risk_scaled_qty` | 20 | `stop_first_gap_slip_10bps` | 23 | -94.4879 | -4.1082 | -0.8912 | -2.1632 | -23.3416/8.4767 |
| `stop_tight_0_75x__fixed_1R_risk_scaled_qty` | 20 | `stop_first_gap_slip_25bps` | 23 | -121.6847 | -5.2906 | -1.2584 | -2.5497 | -24.5462/7.1883 |
| `stop_wide_1_25x__fixed_quantity` | 0 | `exact_stop` | 23 | -65.4629 | -2.8462 | -0.1768 | -4.4880 | -6.9028/11.2579 |
| `stop_wide_1_25x__fixed_quantity` | 0 | `stop_first_open_gap` | 23 | -65.4629 | -2.8462 | -0.1728 | -4.4880 | -6.8104/11.2579 |
| `stop_wide_1_25x__fixed_quantity` | 0 | `stop_first_gap_slip_10bps` | 23 | -74.8743 | -3.2554 | -0.0384 | -4.4925 | -6.0462/12.4190 |
| `stop_wide_1_25x__fixed_quantity` | 0 | `stop_first_gap_slip_25bps` | 23 | -88.9913 | -3.8692 | 0.1631 | -4.4992 | -4.8998/14.1605 |
| `stop_wide_1_25x__fixed_1R_risk_scaled_qty` | 0 | `exact_stop` | 23 | -52.3703 | -2.2770 | 0.3925 | -5.8635 | -6.5356/13.0535 |
| `stop_wide_1_25x__fixed_1R_risk_scaled_qty` | 0 | `stop_first_open_gap` | 23 | -52.3703 | -2.2770 | 0.3965 | -5.8635 | -6.4432/13.0535 |
| `stop_wide_1_25x__fixed_1R_risk_scaled_qty` | 0 | `stop_first_gap_slip_10bps` | 23 | -59.8994 | -2.6043 | 0.6127 | -5.2773 | -6.3302/14.2145 |
| `stop_wide_1_25x__fixed_1R_risk_scaled_qty` | 0 | `stop_first_gap_slip_25bps` | 23 | -71.1931 | -3.0954 | 0.9369 | -4.2457 | -6.3302/15.9561 |

- 0.75x clamp 影响【代码事实】：23 笔中有 20 笔原始止损宽 ×0.75 后低于下限 `0.005` 被 clamp 夹住，因此 0.75x 候选与 1.0 对照高度重合；`fixed_quantity` exact 配对均差 `+0.17057`（但 L5 diff 为 `-8.21266`、最小单笔差 `-18.24546`，左尾尾部风险并未改善反而个体差异大），gap 10/25bps 下配对均差降至 `+0.12092 / +0.04646`，均未反号（`tight_stop_sign_flips_between_exact_and_gap_fill_stress=False`）。

- 1.25x 第二跳空压力反号【代码事实】：`fixed_quantity` 在 `exact_stop` 下配对均差为 `-0.17678`（负，候选更差），在 `stop_first_gap_slip_25bps` 下变为 `+0.16310`（正）——即在 1.25x fixed_quantity 上跨 exact 与 25bps 跳空滑点发生反号。机器可读字段路径：`stop_width_stress["stop_wide_1_25x__fixed_quantity"]["second_fill_gap_stress_summary"]["stop_width_sign_flips_between_exact_and_gap_fill_stress"] = True` 且同对象 `conclusion_robustness = "NOT_ESTABLISHED"`（新增语义准确别名键 `stop_width_sign_flips_between_exact_and_gap_fill_stress` 用于所有宽度 cell；为向后兼容保留旧键 `tight_stop_sign_flips_between_exact_and_gap_fill_stress` 值相同，1.25x 宽止损语境请以新键与 `stop_width_stress[cell]` 路径为准，不要用 `tight_stop_0_75x_second_fill_gap_stress` 读取 1.25x）。`fixed_1R_risk_scaled_qty` 下 0.75x exact 均差 `-0.64506`（candidate sum `-76.2334`），1.25x exact 均差 `+0.39246`（candidate sum `-52.3703`），说明 fixed-qty 与 fixed-1R 结论方向不同，风险缩放口径不可混比。

- 0.75x/1.25x 相对 1.0x 跨合理顺序敏感性【代码事实】：`dual_order_control_vs_candidate.stop_width_0_75x_1_25x_vs_1_0x` 中，0.75x 与 1.25x 在三种合理顺序下 candidate-minus-control 均差均无跨 0 反号（0.75x 三序均约 `+0.17057`；1.25x 为 `-0.17678 / -0.17276 / -0.17678`），但这仅是固定入场 23 笔描述性反号规则结果，不改变顶层 `strategy_verdict="NO_GO"` 与账本 `net_pnl_full=-62.7701` 亏损事实。


## 6. 成本与 Funding 四场景、Funding 未知账本纪律、可交易性分母与生产负控

### 6.1 账本 funding 缺失纪律 vs 公共 funding 补充叠加【代码事实】

- 常量 `FUNDING_RATE_VERSION = "NOT_RECORDED_V1"`（`ledger_funding_version` 同值）。逐行检查本地 `paper_trades.jsonl`：23 笔持仓记录中 funding 键集合为空、非空 funding 值计数 `0`。因此全局 `ledger_funding_status="UNKNOWN"`、`ledger_funding_pnl=None`（CSV 92 行全部为空字符串表示 null）、`missing_funding_zero_fill_n = 0`（`ledger_funding_zero_filled_count = 0`），绝不补 0，也不把 funding 标成 OK/PASS。真实调用生产 `classify_cost_headroom(funding_required=True, funding_status="UNKNOWN")` 亦返回非 PASS（不在白名单 `{MEASURED_OK, STRESS_BOUND_OK, NOT_APPLICABLE_PROVEN}` 内）。

- 公共 funding 补充叠加独立字段 `funding_overlay_source="BINANCE_PUBLIC_HISTORICAL_FUNDING_SUPPLEMENT"`（绝不覆盖账本 `UNKNOWN`）：抓取时间 `2027-01-01T11:56:41Z`，端点 `https://fapi.binance.com/fapi/v1/fundingRate`，缓存 `payload_sha256=080417a22ae6ca7765e42b3a314f9973d2668497b5f852237b3dc2ae81ee9182`。结算窗口严格为 `entry_time < funding_time_s <= exit_time_s`（左开右闭：入场时刻恰好等于结算时刻不计入，出场时刻等于结算时刻计入——边界由单测锁定）。名义基准（`funding_quantity_basis="INITIAL_QUANTITY"`，与锁定 prereg `funding_overlay.qty_basis = INITIAL_QUANTITY_HELD_ASSUMPTION` 完全一致）：每次结算名义按**初始持仓数量 qty**（不随分批 TP 成交后剩余持仓数量递减的模型约定，标签 `INITIAL_QUANTITY_HELD_ASSUMPTION`）乘 `price_ref`（`mark_price_if_present` 非空且 >0 时取之，否则回退 `entry_price` 并计 `funding_mark_price_fallback_total_n`，本次 `0`）；方向公式 `funding_cashflow_to_position = -sign * qty * price_ref * rate`，`sign=+1` 表示 LONG、`-1` 表示 SHORT——因此**正 funding rate 对 LONG 是成本（付费）、对 SHORT 是收益（收款）**，单测用已知正费率验证两方向及边界。

- 部分成交下 TP 消费与未成交部分模型约定【代码事实】【配置声明】：在 `replay_position`（部分成交 `order_fill_ratio` 情景）与 1m 回放中，某档 TP 触发并执行成交后即把该档索引加入 `tp_consumed`；`order_fill_ratio<1` 导致该档只成交部分数量时，**该档未成交剩余部分不在后续 bar 重试同一档 TP**（由后续 SL/保本止损/成本超时/最大持有继续管理剩余仓位，数量守恒由 `remaining_quantity` 与 `unfilled_intent_count`/`partial_fill` 显式披露）。此为模型假设，锁定 prereg 未修改。

- 叠加统计：总重叠结算次数 `10`，有重叠持仓数 `8`，0 次重叠结算持仓数 `15`（注意：**0 次重叠是真实结算次数计数，不是 funding 缺失计数**；15 笔 0 重叠持仓的账本 funding 状态依然是 `UNKNOWN`）。累计 `funding_paid=0.147861`、`funding_received=0.342405`、净现金流 `funding_net_cashflow_sum=0.194544` USDT（正数表示对持仓净收入，成本正幅度在 JSON itemized 说明中区分定义）。


### 6.2 四档预注册场景结果与 itemized 成本分解

【配置声明】四档参数在 `cost_scenarios_prereg.json` 锁定后才批算：`base` 为 legacy `fee=5bps/side + slippage=5bps/side` 常数建模基线（标签 `ASSUMED_BASELINE_5_5_BPS`）；`P75` / `P90` 按 symbol 从冻结 1m bar 振幅代理 `(h-l)/o*10000` 计算 `quantile_linear` 的 75/90 分位数并乘 `0.5` 半幅系数作为每边滑点代理 bps；`severe_stress` 为预注册严重压力（`2×P90` 半幅滑点 + `5bps/side` 显式 spread + `5bps/side` impact + 止损成交腿额外 25bps 跳空价格不利调整，对应任务书第 4 档跳空/极端压力场景）。全部 `fee_tier="UNKNOWN"`、`actual_fee_tier_status="UNKNOWN"`（无真实账户 VIP 费率档记录）。

| 场景 | fee bps/side | 各笔滑点 bps 范围（每边） | net_mean / sum（ex funding） | L5% | 叠加公共 funding 后 mean / sum | ledger_anchor_cost_bridge mean / sum |
|---|---:|---|---:|---:|---|---|
| `base` | 5.0 | [5.0000, 5.0000] | -2.669433 / -61.396960 | -20.2183 | -2.660975 / -61.202416 | -2.729168 / -62.770867 |
| `P75` | 5.0 | [3.7066, 12.5673] | -3.705567 / -85.228047 | -21.9352 | -3.697109 / -85.033503 | -3.765302 / -86.601954 |
| `P90` | 5.0 | [5.3614, 19.2685] | -4.579808 / -105.335578 | -23.4397 | -4.571349 / -105.141034 | -4.639543 / -106.709485 |
| `severe_stress` | 5.0 | [10.7227, 38.5370] | -10.460098 / -240.582246 | -32.9908 | -10.451639 / -240.387702 | -10.519833 / -241.956153 |

itemized 成本合计（USDT，23 笔）【代码事实】：

| 场景 | entry_cost | entry_fee | exit_fee | entry_slippage | exit_slippage | spread_cost | impact_cost | trading_cost_total | stop_gap_price_loss_usdt | borrow_financing | partial_fill_unfilled_cost / unfilled_opportunity |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| `base` | 19.9910 | 9.9955 | 9.9976 | 9.9955 | 9.9976 | 0.0000 | 0.0000 | 39.9863 | 0.0000 | None (`NOT_APPLICABLE_OR_UNKNOWN`) | None / None (`MODELLED_NOT_OBSERVED`) |
| `P75` | 31.9051 | 9.9955 | 9.9976 | 21.9096 | 21.9146 | 0.0000 | 0.0000 | 63.8174 | 0.0000 | None (`NOT_APPLICABLE_OR_UNKNOWN`) | None / None (`MODELLED_NOT_OBSERVED`) |
| `P90` | 41.9575 | 9.9955 | 9.9976 | 31.9620 | 31.9697 | 0.0000 | 0.0000 | 83.9249 | 0.0000 | None (`NOT_APPLICABLE_OR_UNKNOWN`) | None / None (`MODELLED_NOT_OBSERVED`) |
| `severe_stress` | 73.9196 | 9.9955 | 10.0075 | 63.9241 | 64.0048 | 20.0030 | 20.0030 | 187.9378 | 31.2338 | None (`NOT_APPLICABLE_OR_UNKNOWN`) | None / None (`MODELLED_NOT_OBSERVED`) |

说明【代码事实】【推论】：

- `entry_cost = entry_fee + entry_slippage`（入场总建模成本，与账本 `entry_cost` 口径一致），`entry_fee/exit_fee` 与 `entry_slippage/exit_slippage` 分项独立列示；`base/P75/P90` 的 `spread_cost=0.0` 是**参数化结构零**（价差代理已包含在半幅滑点中避免重复计费），标签仍为 `MODELLED_NOT_OBSERVED`，绝不是实测买卖价差为零。`severe_stress` 的止损跳空价格不利调整作为价格损益项 `stop_gap_price_loss_usdt` 单列（与仓位 net 一起进入场景净额及组合拖累），不伪装成订单簿冲击。

- P75/P90 分 symbol 半幅滑点来自真实 1m 波幅分位数，但**1m bar high-low range 是波动率/流动性代理，不是真实买卖价差（bid-ask spread）或订单簿滑点**；所有派生 `entry_slippage/exit_slippage/spread_cost` 标 `slippage_status=MODELLED_NOT_OBSERVED`、`spread_status=MODELLED_NOT_OBSERVED`，`impact_cost` 标 `impact_status=MODELLED_NOT_OBSERVED`，全局 `actual_orderbook_observed=false`。符号级分位数样本充足（最少 570 根 1m，`min_bars_required=30`），`fallback_used=False`（代码真实回退原因码 `INSUFFICIENT_SYMBOL_1M_BARS_FALLBACK_TO_POOLED` 未触发），`P75 <= P90` 对每个 symbol 单调成立。USDT 永续无借币融资项，`borrow_financing=None`（`borrow_financing_status=NOT_APPLICABLE_OR_UNKNOWN`）；部分成交未成交成本与未成交机会成本置 `None` 并标 `MODELLED_NOT_OBSERVED`。

- CSV itemized 非加总小计与列间恒等式【代码事实】：`entry_cost = entry_fee + entry_slippage` 是**非加总小计**——计算总成本时绝不可再把 `entry_fee` 与 `entry_slippage` 单独加一次。`trading_cost_total = entry_cost + exit_fee + exit_slippage + spread_cost + impact_cost`；`scenario_gross_pnl` 为场景止损价 `p_scen` 下的毛盈亏（已含止损跳空价格不利调整），`stop_gap_price_loss_usdt` 列（已追加到 `COST_CSV_FIELDS` 末尾，全部原有列与值不变）等于 `gross_pnl(无跳空价 p0) - gross_pnl(场景价 p_scen)`（>=0 的损失额，`base` 为 0.0，`severe_stress` 下为正合计），其桥接恒等式为 `scenario_net_ex_funding = scenario_gross_pnl - trading_cost_total`、`scenario_net_with_public_funding_overlay = scenario_net_ex_funding + funding_net`、`ledger_anchor_cost_bridge_net = ledger_net_pnl_full - stop_gap_price_loss_usdt - (trading_cost_total - ledger_cost_ref)`，全部 92 行经测试断言闭合误差 `<1e-9`。JSON `csv_artifact.csv_file_sha256` 记录落盘 CSV 的实际 sha256。

- 四档 `scenario_net_ex_funding` 均已加 `left_tail_5pct` 与净均值，`base` 的 `base` 回放全腿净额与 `replay_position` 恒等核对通过（`base_replay_net_identity_checked=True`），且 `base` 的 `production_cost_gate_with_real_ledger_funding_UNKNOWN` 直接对真实账本（funding UNKNOWN）判 `NO_EDGE_OR_COST_BOUND` / `NEGATIVE_EXPECTANCY`（`passes=False`）。

- 实验指纹【代码事实】：`experiment_fingerprint_sha256 = fc88becf4e94404511a542c6444f92c5d8ee167a8a4d63d01f52d2a2e0b8212b`，含 `cost_model_version=task3-cost-funding-model-v1`、`backtest_simulator_version`、策略 manifest config sha 与 legacy profile、数据版本（1m payload sha、funding payload sha、prereg sha）以及四场景各自的 `scenario_fingerprint_sha256`。


### 6.3 分 symbol 1m 振幅半幅分位数表【代码事实】

| Symbol | 样本 1m 根数 | P75 半幅 bps | P90 半幅 bps | fallback_used | reason_code |
|---|---:|---:|---:|---|---|
| `BCHUSDT` | 5700 | 6.3511 | 9.0112 | False | `SYMBOL_1M_SAMPLE_SUFFICIENT` |
| `BNBUSDT` | 5760 | 3.7066 | 5.3614 | False | `SYMBOL_1M_SAMPLE_SUFFICIENT` |
| `ENAUSDT` | 4350 | 11.5338 | 16.5789 | False | `SYMBOL_1M_SAMPLE_SUFFICIENT` |
| `NEARUSDT` | 8655 | 11.9000 | 17.2741 | False | `SYMBOL_1M_SAMPLE_SUFFICIENT` |
| `SOLUSDT` | 570 | 4.9560 | 6.6778 | False | `SYMBOL_1M_SAMPLE_SUFFICIENT` |
| `SUIUSDT` | 570 | 7.1540 | 9.1111 | False | `SYMBOL_1M_SAMPLE_SUFFICIENT` |
| `TAOUSDT` | 7080 | 12.5673 | 19.2685 | False | `SYMBOL_1M_SAMPLE_SUFFICIENT` |
| `UNIUSDT` | 9135 | 8.9146 | 12.7883 | False | `SYMBOL_1M_SAMPLE_SUFFICIENT` |

### 6.4 `UNTRADEABLE` 保留在意图分母的演示（`apply_tradeability_filter`）

【代码事实】`apply_tradeability_filter(intents, scenario)` 以预注册演示阈值（`min_entry_1m_quote_volume_usdt=5000.0`、`max_entry_1m_range_bps_for_tradable=15.0`）过滤 23 个模拟入场意图：`intention_denominator_n=23` 保留全部意图，`filled_n=9`、`untradeable_n=14`（附 `UNTRADEABLE` 状态与具体原因码 `ENTRY_1M_QUOTE_VOLUME_BELOW_SCENARIO_MIN` / `ENTRY_1M_RANGE_ABOVE_SCENARIO_MAX`），`fill_rate=0.3913`。命中率对比清晰展示分母效应：意图分母命中率 `hit_rate_intention_denominator=0.0870`（`2/23`），若错误剔除未成交只看已成交则为 `0.2222`（`2/9`）。未成交意图现金流出为 0 的原因码为 `UNFILLED_NO_POSITION_OPENED_ZERO_CASHFLOW`（真实 0 现金流），而 `unfilled_opportunity_usdt=None` 标 `MODELLED_NOT_OBSERVED`。真实账本 23 笔已成交持仓与模拟 `UNTRADEABLE` 筛选严格分离（`tradeability_real_ledger_note`）。


### 6.5 生产 `classify_cost_headroom` 真实正控与负控（全部实调，无 mock）

【代码事实】调用 `scripts.analysis.cost_headroom.classify_cost_headroom`（规则版本 `cost-sign-rule-v2-20261226`，`min_blocks=10`）。合成正期望基线（`mean=5, CI=[3,7], cost=3, n_blocks=20, mde=1.0, funding_status='MEASURED_OK'`）真实返回 `status=PASS`。五类主负控与子用例结果：

| 负控名 | 观测 status | reason_code | passes | degraded_from_pass |
|---|---|---|---|---|
| 正控基线 | `PASS` | `COST_OK` | True | False（正控应 PASS） |
| `cost_double` | `NO_EDGE_OR_COST_BOUND` | `COST_HEADROOM_BELOW_ONE` | False | True |
| ↳ 子用例 `cost_inject_large_spread` | `NO_EDGE_OR_COST_BOUND` | `COST_HEADROOM_BELOW_ONE` | False | True |
| `mean_negative` | `NO_EDGE_OR_COST_BOUND` | `NEGATIVE_EXPECTANCY` | False | True |
| ↳ 子用例 `mean_negative_ci_high_negative` | `NEGATIVE_EXPECTANCY` | `NEGATIVE_EXPECTANCY` | False | True |
| `cost_missing` | `UNKNOWN` | `COST_INPUT_MISSING` | False | True |
| `funding_missing` | `UNKNOWN` | `FUNDING_MISSING` | False | True |
| ↳ 子用例 `funding_none_required` | `UNKNOWN` | `FUNDING_MISSING` | False | True |
| ↳ 子用例 `funding_not_recorded_v1_version_string` | `NOT_ESTABLISHED` | `FUNDING_RULE_NOT_SATISFIED` | False | True |
| ↳ 子用例 `funding_not_recorded_missing_status` | `UNKNOWN` | `FUNDING_MISSING` | False | True |
| `ci_crosses_zero` | `NOT_ESTABLISHED` | `CI_CROSSES_ZERO` | False | True |
| ↳ 子用例 `ci_low_touches_zero` | `NOT_ESTABLISHED` | `CI_LOWER_NOT_POSITIVE` | False | True |

组合场景成本拖累压力（合成正毛期望 `G=4.0, CI=[2.0,6.0]` 平移公式 `expectancy = G - total_net_drag_s`、`CI = [ci_low_gross - d, ci_high_gross - d]`）【代码事实】：

| 成本场景 | 组合 gate status | reason_code | passes | degraded_from_pass |
|---|---|---|---|---|
| `base` | `PASS` | `COST_OK` | True | False |
| `P75` | `NO_EDGE_OR_COST_BOUND` | `COST_HEADROOM_BELOW_ONE` | False | True |
| `P90` | `NO_EDGE_OR_COST_BOUND` | `COST_HEADROOM_BELOW_ONE` | False | True |
| `severe_stress` | `NEGATIVE_EXPECTANCY` | `NEGATIVE_EXPECTANCY` | False | True |

全部 5 类负控及子用例均从 PASS 降级为非 PASS，组合 `P75/P90/severe_stress` 成本拖累亦使合成正毛期望降级为非 PASS（`base` 在该特定 `G=4.0` 合成假设下仍为 PASS 已如实列出，未隐瞒）；总标记 `cost_gate_negative_controls_pass=True`。注意：真实账本 funding 为 `UNKNOWN`（不在 PASS 白名单内），叠加公共 funding 补充层也不能把账本 funding 改成白名单通过态。


## 7. S26-11 / §11.3 终态 Readout 决策树（纯终态输入、0 中期依赖）

【代码事实】模块 `scripts/analysis/opt20270101/readout_decision_tree.py` 提供 `evaluate_readout_decision_tree(case)`。`execution_scope="SIMULATION_POLICY_ONLY_FORMAL_H1_H4_H5_NOT_RUN"`，`formal_h1_h4_h5_status="NOT_RUN"`，`strategy_verdict="NO_GO"`，所有分支 `live_permission="NO_GO"`（包括分支 8 正标签 `ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY`，其 `next_stage_permission="PAPER_SHADOW_INDEPENDENT_APPROVAL_REQUIRED"`，仅允许申请独立 paper/shadow 审批，绝非实盘放行）。模拟默认阈值 `min_n_blocks_required=10`、`mde_max=1.4048` 引用 v2 已锁定参数作**模拟默认值**（标签 `POLICY_SIMULATION_DEFAULTS_FROM_V2_LOCKED_NOT_MODIFICATION`，未修改 v2 prereg）。

- 标签闭集（8 个，全覆盖 `all_labels_covered=True`）：`["NO_GO_DATA", "NO_GO_GOVERNANCE", "FALSIFIED_OR_NEGATIVE_EXPECTANCY", "UNDERPOWERED", "NOT_ESTABLISHED", "NO_EDGE_OR_COST_BOUND", "NO_GO_RISK", "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY"]`。

- 规则优先级与 tie-break【配置声明】：`["1_NO_GO_DATA", "2_NO_GO_GOVERNANCE", "3_FALSIFIED_OR_NEGATIVE_EXPECTANCY", "4A_UNDERPOWERED_POWER_SAMPLE", "5_NO_EDGE_OR_COST_BOUND", "4B_6_NOT_ESTABLISHED_CI_LOWER_NOT_POSITIVE", "7_NO_GO_RISK", "8_ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY"]`；重叠消解 tie-break：`§11.3 numeric order 1->8 primary; within 4/5/6: power UNDERPOWERED first (rule 4 before 5), then rule 5 gross_mean>0 & net_mean<=0 NO_EDGE_OR_COST_BOUND before generic CI-crossing NOT_ESTABLISHED, then ci_low<=0 -> NOT_ESTABLISHED. Pre-registered in cost_scenarios_prereg.json.`。精确判定公式：`significantly_negative: net_mean < 0 and ci_high <= 0.0`（规则 3 `FALSIFIED_OR_NEGATIVE_EXPECTANCY`），`underpowered: n_blocks < min_n_blocks_required or n_clusters < min_clusters_required or mde > mde_max`（规则 4A `UNDERPOWERED`），`no_edge_or_cost_bound: gross_mean > 0 and net_mean <= 0`（规则 5，置于 4A 之后、4B/6 CI 判定之前，预注册明确此 tie-break），`not_established_ci: ci_low <= 0.0`（规则 4B/6，含 `ci_low==0` 边界）；规则 7 主效应通过但左尾/Top5/右尾留存/funding/成本压力/市场 beta 任一约束失败时输出 `NO_GO_RISK` 及 `failed_risk_checks` 列表。

- 输入域硬校验与 fail-open 封堵【代码事实】：`_validate_case` 拒绝任何 `mde < 0`、`mde_max < 0`、`ci_low > ci_high`、`ci_low > net_mean` 或 `ci_high < net_mean`（`net_mean` 不在 CI 内）、`NaN`/`inf`（含 `gross_mean` 在内所有数值键）、bool 充当数值以及非负计数为负，全部抛 `ValueError`，绝不 fail-open 进入分支 8。为配合该自洽约束修正了 4 个旧合成夹具中人为倒错的 CI（`case_06`、`case_07` 的 `ci_low` 由 `3.0` 改为 `-14.0` 使 CI `[-14,-1]` 含 `net_mean=-10`；`case_17` 的 `ci_high` 由 `4.0` 改为 `12.0` 使 CI `[-2,12]` 含 `net_mean=8` 且仍跨零；`case_22` 的 `ci_low` 由 `3.0` 改为 `-7.0` 使 CI `[-7,-1]` 含 `net_mean=-4`），四处期望 label 全部不变，完整记录于 JSON `ci_fixture_consistency_adjustments`；锁定的 prereg 文件未修改。

- 0 中期依赖双独立证明【代码事实】：(a) 静态签名仅含白名单终态参数（`static_signature_clean=True`），禁用子串（大小写不敏感 `['midterm', 'interim', 'w_all', 'score']`）及精确禁用键探针 `12` 个全部被 `ValueError(MIDTERM_READOUT_INPUT_FORBIDDEN)` 拒绝（`forbidden_midterm_keys_rejected=True`），且优先级高于未知键报错。(b) 行为不变性：包装器 `evaluate_with_midterm_context(tree_input, midterm_context)` 仅把白名单终态键传给核心函数，在注入 `midterm_context` 为 `-10000` 与 `+10000` 的 `w_all/midterm_w_all/score/midterm_score` 时，全部用例输出与无注入完全一致，`midterm_w_all_score_dependency_count=0`；二次运行确定性 `determinism_replay_identical=True`。

- 模拟回放用例数 `replay_case_n=22`（≥12 要求满足），`all_expected_matched=True`，全部用例 `live_permission="NO_GO"`（`all_live_permission_no_go=True`）：

| # | case_id | 说明 | 预期标签 | 实际标签 | branch_id | reason_code | continuation_action | 匹配 |
|---:|---|---|---|---|---|---|---|---|
| 1 | `case_01_all_pass_branch8` | 分支8全通过（正标签） | `ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY` | `ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY` | `R8` | `ALL_PREREGISTERED_TERMINAL_CONDITIONS_MET` | `APPLY_FOR_PAPER_SHADOW_INDEPENDENT_REVIEW_ONLY` | True |
| 2 | `case_02_data_credibility_fail` | 数据可信度不达标 | `NO_GO_DATA` | `NO_GO_DATA` | `R1` | `DATA_OR_EXECUTION_CREDIBILITY_FAILED` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 3 | `case_03_execution_model_fail` | 执行模型可信度不达标 | `NO_GO_DATA` | `NO_GO_DATA` | `R1` | `DATA_OR_EXECUTION_CREDIBILITY_FAILED` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 4 | `case_04_prereg_incomplete` | 预注册不完整 | `NO_GO_GOVERNANCE` | `NO_GO_GOVERNANCE` | `R2` | `PREREG_OR_HASH_MISMATCH` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 5 | `case_05_data_hash_mismatch` | 数据 hash 不匹配 | `NO_GO_GOVERNANCE` | `NO_GO_GOVERNANCE` | `R2` | `PREREG_OR_HASH_MISMATCH` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 6 | `case_06_governance_beats_falsified` | 策略 hash 不匹配优先于负期望证伪 | `NO_GO_GOVERNANCE` | `NO_GO_GOVERNANCE` | `R2` | `PREREG_OR_HASH_MISMATCH` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 7 | `case_07_bad_data_beats_gov_and_falsified` | 数据坏+治理坏+负期望 → 规则1优先 | `NO_GO_DATA` | `NO_GO_DATA` | `R1` | `DATA_OR_EXECUTION_CREDIBILITY_FAILED` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 8 | `case_08_falsified_ci_high_eq_zero` | ci_high==0 且 net_mean<0 显著为负边界 | `FALSIFIED_OR_NEGATIVE_EXPECTANCY` | `FALSIFIED_OR_NEGATIVE_EXPECTANCY` | `R3` | `NET_EXPECTANCY_SIGNIFICANTLY_NEGATIVE` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 9 | `case_09_underpowered_n_blocks` | n_blocks 低于门槛 | `UNDERPOWERED` | `UNDERPOWERED` | `R4A` | `POWER_OR_SAMPLE_PREREQUISITES_FAIL` | `CONTINUE_PRECOMMITTED_OOS_ONLY_WITH_NO_PARAM_CHANGE` | True |
| 10 | `case_10_underpowered_n_clusters` | n_clusters 低于门槛 | `UNDERPOWERED` | `UNDERPOWERED` | `R4A` | `POWER_OR_SAMPLE_PREREQUISITES_FAIL` | `CONTINUE_PRECOMMITTED_OOS_ONLY_WITH_NO_PARAM_CHANGE` | True |
| 11 | `case_11_underpowered_mde` | MDE 高于上限 | `UNDERPOWERED` | `UNDERPOWERED` | `R4A` | `POWER_OR_SAMPLE_PREREQUISITES_FAIL` | `CONTINUE_PRECOMMITTED_OOS_ONLY_WITH_NO_PARAM_CHANGE` | True |
| 12 | `case_12_boundary_n_eq_min_mde_eq_max` | n_blocks==min 且 mde==mde_max 不算 UNDERPOWERED | `ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY` | `ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY` | `R8` | `ALL_PREREGISTERED_TERMINAL_CONDITIONS_MET` | `APPLY_FOR_PAPER_SHADOW_INDEPENDENT_REVIEW_ONLY` | True |
| 13 | `case_13_underpowered_beats_cost_bound` | 功效不足与毛正净负同时出现 → UNDERPOWERED 优先（数字顺序4在5前） | `UNDERPOWERED` | `UNDERPOWERED` | `R4A` | `POWER_OR_SAMPLE_PREREQUISITES_FAIL` | `CONTINUE_PRECOMMITTED_OOS_ONLY_WITH_NO_PARAM_CHANGE` | True |
| 14 | `case_14_cost_bound_gross_pos_net_zero` | gross>0 且 net==0 边界 → NO_EDGE_OR_COST_BOUND | `NO_EDGE_OR_COST_BOUND` | `NO_EDGE_OR_COST_BOUND` | `R5` | `GROSS_POSITIVE_NET_NONPOSITIVE_AFTER_COST` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 15 | `case_15_cost_bound_tiebreak_over_ci_cross` | gross>0 net<0 且 CI 跨零 → 预注册 tie-break NO_EDGE_OR_COST_BOUND | `NO_EDGE_OR_COST_BOUND` | `NO_EDGE_OR_COST_BOUND` | `R5` | `GROSS_POSITIVE_NET_NONPOSITIVE_AFTER_COST` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 16 | `case_16_boundary_ci_low_eq_zero` | ci_low==0 边界 → NOT_ESTABLISHED | `NOT_ESTABLISHED` | `NOT_ESTABLISHED` | `R4B_R6` | `CI_LOWER_NOT_POSITIVE` | `NO_EXTENSION_BY_DEFAULT` | True |
| 17 | `case_17_ci_crosses_zero_powered` | 功效达标但 CI 跨零 → NOT_ESTABLISHED | `NOT_ESTABLISHED` | `NOT_ESTABLISHED` | `R4B_R6` | `CI_CROSSES_ZERO` | `NO_EXTENSION_BY_DEFAULT` | True |
| 18 | `case_18_ci_low_tiny_positive` | ci_low 极小正数严格>0 → 不误判 NOT_ESTABLISHED | `ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY` | `ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY` | `R8` | `ALL_PREREGISTERED_TERMINAL_CONDITIONS_MET` | `APPLY_FOR_PAPER_SHADOW_INDEPENDENT_REVIEW_ONLY` | True |
| 19 | `case_19_risk_left_tail_top5` | 左尾与 Top5 集中度约束失败 | `NO_GO_RISK` | `NO_GO_RISK` | `R7` | `POST_EDGE_RISK_CONSTRAINT_FAILED` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 20 | `case_20_risk_cost_stress_beta` | 成本压力与 market beta 约束失败 | `NO_GO_RISK` | `NO_GO_RISK` | `R7` | `POST_EDGE_RISK_CONSTRAINT_FAILED` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 21 | `case_21_risk_funding_right_tail` | funding 门与右尾保留约束失败 | `NO_GO_RISK` | `NO_GO_RISK` | `R7` | `POST_EDGE_RISK_CONSTRAINT_FAILED` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |
| 22 | `case_22_falsified_beats_underpowered` | 显著负期望优先于功效不足（规则3在4前） | `FALSIFIED_OR_NEGATIVE_EXPECTANCY` | `FALSIFIED_OR_NEGATIVE_EXPECTANCY` | `R3` | `NET_EXPECTANCY_SIGNIFICANTLY_NEGATIVE` | `STOP_ARM_OR_REDESIGN_AFTER_READOUT` | True |


## 8. CSV 产物 schema、独立回读对账与 AC6 单文件 token 自验

【代码事实】交付 5 个机器可读产物均位于 `reports/research/`（新文件名，不覆盖任何历史报告；因 `.gitignore` 的 `/reports/` 规则，使用 `git add -f <精确路径>` 白名单加入）：

1. `20270101_fill_model_stress.json`：摘要、代码锚点、缓存与 prereg 绑定、parity、变体摘要、双序/歧义、反号标签、0.75/1.25 配对与跳空压力、治理字段。

2. `20270101_fill_model_stress_variants.csv`：长表共 **1127 行**（`row_group='main_variant'` 207 行；`row_group='stop_width_stress'` 920 行）。核心列：`row_group, variant, stop_mult, sizing_mode, fill_stress_mode, arm, position_id, stop_pct, net, admin_net_full, paired_net_diff_vs_control, mfe_usdt, mae_usdt, trigger_count, stop_trigger_count, fill_event_count, fill_failure_rate, intended_exit_order_count, unfilled_intent_count, dual_touch_15m_bar_count, ambiguity, ambiguity_reason_codes, intrabar_path_source, missing_1m_bar_count, net_bracket_min, net_bracket_max, last_trigger_time, last_order_submit_time, last_fill_time, last_trigger_price, last_order_submit_price, last_decision_price, last_mark_price, last_fill_price, last_fill_vwap, last_fill_quantity, last_requested_quantity, last_remaining_quantity, last_partial_fill, reason_code, events_json`，并在**末尾追加** `series_key` 列（原有列名与值不变）。外部安全分组请用 `series_key`（`main|{variant}` 或 `stop_width|{arm}|{stop_mult_float}|{variant}`，绝不把 control 与 candidate 混在一组）或显式 `(row_group, variant, arm)` 三元组——仅按 `variant` 分组在 stop_width 行会混入双臂。CSV 空字符串表示 `None`；`control` 臂行 `stop_mult=1.0`。JSON `csv_artifact.csv_file_sha256` 记录落盘 CSV 的实际 sha256。

3. `20270101_cost_funding_scenarios.json` 与 `20270101_cost_scenario_ledger.csv`：CSV 为 **23 持仓 × 4 场景 = 92 行长表**；保留全部原有列并在末尾追加 `stop_gap_price_loss_usdt` 列，每行含 `ledger_funding_status='UNKNOWN'`、`ledger_funding_pnl` 空值、`ledger_funding_version='NOT_RECORDED_V1'`、`ledger_funding_zero_fill_contribution=0`、`funding_net`、`borrow_financing` 空值等。模块内独立磁盘回读与测试内 `csv.DictReader` 回读均一致（含全部列间恒等式 `<1e-9` 断言），JSON 记录 `csv_file_sha256` 与 `funding_quantity_basis="INITIAL_QUANTITY"`。

4. `20270101_readout_decision_tree.json`：8 标签闭集、优先级/tie-break、22 个回放用例完整输入输出、0 中期依赖与确定性布尔证据。

5. AC6 单文件 token 覆盖【日志实跑】：按规范用 `C:/Users/Huang/.workbuddy/skills/dev-loop/scripts/acceptance.py` 的 `ac_rows` / `expected_tokens` / `evidence_text(Path('.'), 'tests/test_opt20270101_fill_cost_tree.py')` 自验：

   - `AC6 expect` 原文见 `.devloop/S0-需求澄清.md` AC6 行（含 `` `exit_sim.py` ``、`` `UNKNOWN` ``、`` `base`/`P75`/`P90`/`severe_stress` `` 行内代码标记，正文未做任何改写）。

   - `expected_tokens` = `{'0', '12', '23', 'P75', 'P90', 'UNKNOWN', 'base', 'exit_sim.py', 'severe_stress'}`

   - `missing = []`（全部 token 出现在 `test_ac6_artifacts_and_single_file_evidence` 的显式 assert 行或其引用变量的赋值行中，不依赖 helper 文件）。


## 9. TDD、测试与不可变治理核验摘要

- TDD RED【日志实跑】：实现前测试因模块不存在经历 RED-1 `ImportError`、调整导入形式后 RED-1b 精确 `ModuleNotFoundError`；随后对桩模块运行测试得到 RED-2 `20 failed, 2 passed`（`NotImplementedError`/断言失败），完整命令与输出保存在 `.workbuddy/tdd_task3/red.log`（该目录与 `.workbuddy` 全部 gitignored，绝不提交）。

- TDD GREEN【日志实跑】：实现中修复的真实缺陷与回归测试（`tp_first` 同 bar TP 后 BE 止损位更新重查、CSV 配对臂筛选、prereg 嵌套键路径、SEALED→BASE 合法新增文件 diff 口径、缺 1m 切片长度）均保留在 `.workbuddy/tdd_task3/` 修复日志中；最终新测试文件 22 passed 与提交后全量 pytest 输出写入 `.workbuddy/tdd_task3/green.log`。

- 保护路径与不可变文件【代码事实】：`criterion_hash()` 恒为 `9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4`；`exit_sim.py`、`paper_trading.py`、`src/`、`configs/`、v2 prereg、`logs/`、`reports/analysis/`、`reports/strategy_optimization/`（含 F01–F14 与 `.workbuddy/weekly_0101/build_deliverables.py`）相对 BASE 全部 0 diff；Task 2 `m18_prereg.json`、`m18_denominator_manifest.json` 与 15m 冻结缓存相对 BASE 0 diff；未新建任何 `result.json` 于 `reports/strategy_optimization/`；未修改 `.devloop/`。


## 10. UNKNOWN / NOT_RUN / MODELLED_NOT_OBSERVED / ambiguity 与边界事项清单（含原因码与下一负责人）

| 事项 | 状态/取值（按规范白名单或字段分离的原因码） | 原因码 / 解释 | 下一负责人 |
|---|---|---|---|
| 账本 funding 费率与盈亏 | `ledger_funding_status="UNKNOWN"`；`ledger_funding_pnl=None`；`FUNDING_RATE_VERSION="NOT_RECORDED_V1"` | CSV `reason_code` 实值为 `LEDGER_FUNDING_UNRECORDED_UNKNOWN_SIMULATOR_PATH_SCENARIO_NET`（23 笔本地账本行均无 funding 键，非 0 费率）；`missing_funding_zero_fill_n=0`。公共 funding 叠加层为 `BINANCE_PUBLIC_HISTORICAL_FUNDING_SUPPLEMENT` 旁列补充，不覆盖账本 UNKNOWN，也不满足生产 funding PASS 白名单 | 成本/账本研究负责人（后续如需真实账本 funding，须在交易/账本记录层显式落字段并走预注册审批，本任务不改生产代码） |
| 真实账户手续费率档 `fee_tier` | `fee_tier="UNKNOWN"`、`actual_fee_tier_status="UNKNOWN"` | 原因码 `NO_ACCOUNT_FEE_TIER_RECORD_IN_LEDGER`；仅有纸面/模拟常数假设 `fee_bps=5`（标签 `ASSUMED_BASELINE_5_5_BPS`） | 执行/账户研究负责人（只读核对账户费率档后才可在新预注册中更新） |
| 模型化滑点/价差/冲击与 1m 振幅代理 | `slippage_status="MODELLED_NOT_OBSERVED"`、`spread_status="MODELLED_NOT_OBSERVED"`、`impact_status="MODELLED_NOT_OBSERVED"`、`actual_orderbook_observed=false` | 原因码 `NO_ORDERBOOK_DEPTH_OR_QUOTE_SPREAD_CAPTURED`；P75/P90 为 1m `(h-l)/o` 半幅波幅代理而非实测 bid-ask；`base/P75/P90` 的 `spread_cost=0.0` 是参数化避免重复计费的结构零 | 执行微观结构研究负责人 |
| `borrow_financing` / `unfilled_opportunity` / `partial_fill_unfilled_cost` | 全部为 `None`（CSV 空串） | CSV 状态列分别为 `borrow_financing_status`（`NOT_APPLICABLE_OR_UNKNOWN`）与 `unfilled_opportunity_cost_status=MODELLED_NOT_OBSERVED`，`unfilled_reason_code=NO_UNFILLED_ORDER_INTENT_IN_FULL_FILL_SIM_PATH_BUT_OPPORTUNITY_COST_MODELLED_NOT_OBSERVED`；`UNTRADEABLE` 未成交意图的现金流出为真实 0（原因码 `UNFILLED_NO_POSITION_OPENED_ZERO_CASHFLOW`），与机会成本 `None` 严格区分 | 成本模型负责人 |
| 部分成交与 `order_fill_ratio` | 主回放 23 笔出场单模型内 `fill_failure_rate=0.0`（真实计算的模型内未成交率 0）；`dual_order_mean` 的 `fill_failure_rate=None` | `dual_order_mean` 是合成均值中点而非可执行路径（reason_code 见 JSON）；合成部分成交仅由 `order_fill_ratio=0.5` 情景模拟，真实市场部分成交率未经订单簿验证 | 成交模型负责人 |
| 15m 双触、1m 同 bar 歧义与 15m 回退分歧 | 真实样本 `dual_touch_15m_bar_count=0`、`ambiguity_position_count=0`（真实计数 0，非 unknown）；合成歧义与回退分歧 `ambiguity=True` + bracket | 代码内 `ambiguity_reason_codes` 闭集三码：`SAME_1M_BAR_TP_AND_SL_TOUCH`（完整 1m 下同 1m 双触）、`15M_ONLY_1M_GAP_DUAL_TOUCH`（缺失 1m 回退且触及 15m 初始止损双触）与新增 `FALLBACK_15M_SUBPATH_FILL_DIVERGENCE`（缺失 1m 回退 15m bar 内，stop_first 与 tp_first 子路径的成交腿 `(reason, price, fraction)` 序列或净额不一致，含 TP 后 BE 新止损差异）。回退分支两子路径分别干跑比对且完整恢复实际子路径状态；正常无分歧回退不误报（已测无触价与单纯 SL 触价负例）。真实样本 1m 覆盖 100% 无回退故仍为 0 | 成交压力测试负责人 |
| 合理顺序敏感性与反号结论 | H4 方法备案候选 `early_be_1r`：`fill_sensitivity_verdict="NOT_ESTABLISHED"`、`conclusion_robustness="NOT_ESTABLISHED"`；1.25x fixed-qty exact→25bps 跳空亦发生方向翻转 | 原因码 `SIGN_FLIP_ACROSS_REASONABLE_FILL_ORDERS` / 跳空滑点跨零；预注册禁止挑选最有利顺序。0.75x fixed-qty 自身未反号但 L5 diff 与单笔极值显示尾部恶化风险 | 策略评审负责人（H4 候选不得凭 `tp_first` 单序正差晋级） |
| 正式 H1/H4/H5 Holm 确认性裁决与策略/Live 结论 | `formal_h1_h4_h5_status="NOT_RUN"`（相关正式指标值按规范为 `None`/不计算，绝不补 0）；`strategy_verdict="NO_GO"`；`live_permission="NO_GO"` | 原因码 `FROZEN_OOS_CONFIRMATION_WINDOW_NOT_READ_OUT_AND_NO_LIVE_AUTHORITY`；v2 OOS 窗口至 `2027-01-09 16:00 BJT` 结束、计划 readout `2027-01-11 16:00 BJT`，本任务禁止提前运行确认性 Holm 裁决 | 主研究负责人 + 人类 principal（独立审批前不得进入 live） |
| 分支 8 `ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY` 语义 | 合成策略模拟标签，非当前策略真实晋级；`next_stage_permission="PAPER_SHADOW_INDEPENDENT_APPROVAL_REQUIRED"`、`live_permission="NO_GO"` | 原因码 `SIMULATION_ONLY_BRANCH_8_POSITIVE_LABEL`；回放用例 01 为纯合成终态通过输入，真实账本 W_all 当前净期望为负且账本 funding `UNKNOWN` | 治理审批人（独立 paper/shadow 审批另走流程） |

---

【未能确认】事项：真实交易所账户历史实际成交滑点、真实买卖价差分布、账户 VIP 费率档、账本逐笔实际 funding 现金流均未在本地日志中记录，本任务未也无法在 `NO_LIVE` 与只读约束下补造或确认这些值，全部如实标记上述 `UNKNOWN` / `MODELLED_NOT_OBSERVED` / `None`。

## 11. 质量评审修复记录（Important 1–4 与 Minor 5–10）
- 预注册与缓存铁律【代码事实】【日志实跑】：修复全程未改动已锁定 `cost_scenarios_prereg.json`（文件 sha256 始终为 `20f484f65fca7ebe980185cee8cd8cff94a17f33b34c1b2e259da171fa2d05d6`，canonical `prereg_sha256=73a898f2a3ec9f1f23c63aede72b32927e459261503e0738847c09eadf145a31` 不变），未改任何 Task 2 冻结文件或保护路径，未重新联网抓缓存（`fetch_public_market_cache.py --verify-only` 返回 `klines_hash_ok=true, funding_hash_ok=true`，缓存文件 sha 不变）。
- TDD RED→GREEN【日志实跑】：先写全部失败测试并保存 `.workbuddy/tdd_task3/fix_quality_red.log`（实现修改前运行：14 failed, 36 passed，含缺 1m 回退 TP→BE→SL 漏标歧义、CI 倒错/负 MDE fail-open、HTTP 200 Binance 错误信封、冲突分页、NaN/非正输入、CSV 新列与计数拆分断言）；随后修改实现并重算离线批算，GREEN 输出保存至 `.workbuddy/tdd_task3/fix_quality_green.log`。
- 真实 23 笔主结果不变性【代码事实】：重算前后逐字段比对 `variant_summaries` 全部 net/mean/L5%/MFE/MAE/trigger/fill_failure_rate、`stop_width_stress` 全部 `by_fill_stress` 配对指标、配对闭合 n、`intrabar_1m_summary`（除新字段外全量）、成本四场景 `net_mean/net_sum/left_tail/itemized/per_symbol_slippage` 与 `funding_overlay` 合计、决策树 22 例核心指标——数值 diff 计数 `0`（`.workbuddy/tdd_task3/fix_quality_batch_run.log` 记录 `REAL_23_NUMERIC_DIFFS_COUNT: 0`）。变更仅限结构/审计字段：成本 CSV 追加 `stop_gap_price_loss_usdt` 列、fill CSV 追加 `series_key` 列（两者均保留全部原有列与值，JSON 增记 `csv_file_sha256` 等元数据）、JSON 新增计数拆分/别名字段与批算 `computed_at_utc` 时间戳；真实 23 笔输入域与逻辑校验不影响其结果。
- Important 1：缺 1m 回退分支现对 `stop_first`/`tp_first` 两子路径从同一 pre-bar 快照分别干跑比对（含 TP 后 BE/SL 腿与净额），分歧置 `ambiguity=True` 并打 `FALLBACK_15M_SUBPATH_FILL_DIVERGENCE`；reviewer 合成探针（`entry=100, stop_pct=0.05, o=100, h=108, l=100.05`，缺 13 根 1m）已验证 `ambiguity=True` 且 bracket `[min(na,nb), max(na,nb)]` 包含两路径净额，另有 2 个无分歧回退负例保证不误报；删除原空 `pass` 死分支。
- Important 2：决策树输入域拒绝负 MDE/负 `mde_max`、CI 上下界倒错、`net_mean` 在 CI 外及非有限 `gross_mean`，并修正 4 个合成夹具 CI 自洽（详见第 7 节与 JSON 调整记录），期望 label 不变。
- Important 3：抓取器 `requests` 在模块顶层导入（避免测试 monkeypatch `socket.socket` 后延迟导入 `ssl` 失败）；HTTP 200 错误信封 `dict` 含 `code/msg` 与 HTTP 4xx（除 429）作为非重试客户端/协议错误立即抛受控 `PublicFetchError`（继承 `RuntimeError`），记 `ok=False`、`error_code/error_msg`、`non_retryable_client_error=True`，绝不返回错误 dict、绝不计 `http_get_success_total`；JSON 解析 `ValueError` 与非 list 非信封载荷纳入有界重试/代理回退；每次 `session.get` 恰好记 1 条 attempt。`MAX_RETRIES=3` 明确为初始失败后的**额外重试次数**（每路由最多 `1+3=4` 次尝试，直连 4 + 代理 4 = 总上限 8 次），Fake session 单测断言实际尝试次数与 labels（`direct_1..4`, `proxy_1..4`）一致。
- Important 4：`_fetch_klines_span` 每页先按 `open_time` 升序排序，重复 `t` 规范化字段不一致立即抛含 `symbol` 与 `open_time` 的 `ValueError`，完全相同才幂等去重；游标按页内 `max_open_time + 60000ms` 推进并断言严格递增（funding 游标亦加 max 与单调保护）。Fake 分页测试覆盖同页/跨页冲突、跨页相同去重、乱序页按 max 推进与倒退防死循环。
- Minor 5–10：去除测试 `or True` 改为数值有限/正数/关系实质断言；`pytest.raises(Exception)` 收窄为 `FileExistsError`；补 3 个批算 `write_outputs=True` + `tmp_path` 预写文件在篡改 prereg 下字节完全未变断言。回放函数校验 `entry_price/quantity/stop_pct` 非 bool 有限 >0、`side` ∈ {LONG,SHORT}、bar OHLC 有限 >0 且 `l<=h`（NaN 用 `math.isfinite` 拒绝）。`write_prereg_once` 改用 `open(p, 'x')` 排他创建消除 TOCTOU 竞态，已存在文件相同返回 False、不同抛 `FileExistsError`，新建文件 UTF-8/LF 格式字节与旧 `write_json_lf` 完全一致，失败自动清理新建文件；已存在的真实锁定 prereg 绝不重写。
