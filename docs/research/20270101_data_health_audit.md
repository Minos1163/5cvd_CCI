# 2027-01-01 数据健康离线审计报告（§5.1 陈旧 K 线扫描 + §5.2 健康六维分离）

- 审计性质：**纯离线只读审计**；未下真实订单、未写交易所、未重启 VPS（`vps_restarted=False`）、未修改生产 `src/` 与线上脚本/配置（`0 diff`）。
- 策略结论：`strategy_verdict = NO_GO`；v2 OOS 治理合规结论：`NOT_EVALUATED`（readout 2027-01-11 16:00:00 BJT 前禁止确认性裁决）。
- 证据分级标签：【日志实跑】直接读 `logs/` 落盘实跑数据复算；【代码事实】直接核对仓库源码/行号；【配置声明】配置文件声明值；【推论】基于事实的机制推断；【未能确认】受落盘裁剪或离线边界限制无法核实而如实标 `UNKNOWN`。
- 关联证据链 sidecar：`reports/research/20270101_manifest_binding_sidecar.json`（`evidence_chain_status=EVIDENCE_CHAIN_BOUND`，`governance_compliance_status=NOT_EVALUATED`）。注意：哈希证据链绑定成立不等于 OOS 治理合规 PASS。

## 1. §5.1 主新鲜度口径与状态机

### 1.1 物理已收盘发布规则 vs 生产 `evaluate_market_data_health` 口径对照

【代码事实+日志实跑】本模块主口径采用**物理收盘发布规则**（closed-bar publication rule）：信号 bar `T`（open）的收盘边界为 `T+900`，发布可读要求 `T+900 + post_close_delay_s <= decision_wallclock_ts`（默认 `post_close_delay_s=10s`）。墙钟 `now` 时刻期望的最新**已收盘**信号 bar 开盘为：

```text
expected_latest_closed_open = ((int(now - post_close_delay_s)) // 900) * 900 - 900
```

验证：当 `now` 为整刻收盘后 10s（`now = C + 10`，`C` 为 900 整数倍）时，公式恰给出刚收盘 bar open `C - 900`（如真实日志 `08:00:10` 对应 `07:45:00` bar open）。此时若信号 bar 滞后 1 根（`last_open = C - 1800 < C - 900`）必判 `STALE`（或显式回退 `FALLBACK`），绝无 forming bar 容差漏判。

并列输出的 `shadow_mdh_status` / `shadow_mdh_reason_codes` 只读复用生产 `src/observability/market_data_health.py::evaluate_market_data_health`，两者差异如下：

| 维度 | 本审计主口径（物理已收盘发布规则） | 生产影子 `evaluate_market_data_health`（并列 `shadow_mdh_*`） |
| --- | --- | --- |
| 期望最新 open 公式 | `int(now - post_close_delay_s)//900*900 - 900` | `int(now - post_close_delay_s - network_margin_s)//900*900` |
| 对 forming bar 的处理 | 只承认已收盘 bar；当前 forming bar 不计入期望已收盘信号 | 允许已开盘未收盘的 forming bar：收盘后超过 `post_close_delay(10)+network_margin(90)=100s`，期望 open 滚到当前 forming bar open `C` |
| 数值例（`C=1798416000`，`now=C+600`） | 期望 open 仍为刚收盘 bar `C-900`，最新为 `C-900` 判 `LIVE` | `expected_latest_open=C`，若最新 bar 为 `C-900` 则影子判 `STALE`（本测试已实测） |
| 空序列/多版本/回退闭集 | 7 态闭集含 `MISSING/CONFLICT/FALLBACK/UNKNOWN` | `LIVE/STALE/GAP/INSUFFICIENT_HISTORY/DEGRADED_CACHE` 5 态，冲突重复时间戳进 `GAP` 并附 `DUPLICATE_TIMESTAMPS` |
| 网络 margin 敏感性 | 主值 `post_close_delay=10s` 不加 margin 放宽；负控注入在收盘后 35s，即使考察 `margin=0/90s` 对照，8 条真实滞后样本（lag≥2430min）非 LIVE 结论稳健；负控在发布后 10s 已生效故 5 档滞后负控均精确 STALE | 默认 `network_margin_s=90s`，相当于把陈旧容忍窗口放宽到 forming-bar 滚动口径（在收盘后 10–100s 内甚至会把刚收盘 bar 视为期望 open） |

**为什么决策日志单行扫描不在 08:15:10 等后续新鲜行上重复判 `GAP`：** 决策日志每行只落一根信号 `kline`（不携带多根 `bars_15m` 序列）。缺失的期望 bar 槽位（如 07:45）已经在 08:00:10 那条陈旧行本身计为缺失/陈旧，08:15:10 那行实际使用的 08:00 bar 已新鲜就位；若在 08:15 行重复判历史序列空洞为 GAP，会把同一缺失槽位双重归责到后续健康行（实测若误用全窗历史缺口提示会把 1409 条后续新鲜行误标 GAP，违背单根信号 bar 归属事实）。序列级 `GAP`（相邻 open 间隔 >900s 且最新 bar 新鲜）由 `classify_bar_freshness(history_bars=...)` 提供并在合成正控中验证。

### 1.2 闭集互斥状态机（绝不默认 LIVE/OK）

`STATUS_ENUM = ("LIVE", "STALE", "GAP", "MISSING", "CONFLICT", "FALLBACK", "UNKNOWN")`（7 态互斥）。
优先级从高到低固定为 `STATUS_PRIORITY = ("UNKNOWN", "CONFLICT", "FALLBACK", "MISSING", "GAP", "STALE", "LIVE")`：

| 状态 | 触发条件（高优先级先判，判中即返回） | 正交布尔 |
| --- | --- | --- |
| `UNKNOWN` | 缺 `kline` 且未显式确认缺失，或缺 bar 时间戳/处理墙钟；或 `last_open > expected_closed`（未收盘 forming bar/超前或未来 bar，原因码 `UNEXPECTED_NEWER_OR_UNCLOSED_BAR_OPEN`） | `is_stale=False`（无法定量） |
| `CONFLICT` | 同 open 多 OHLC 版本，或重抓公开 K 线与记录同 open OHLC 不一致；`evidence_sha256_versions` 保留全部版本 sha256 | 视 lag 而定 |
| `FALLBACK` | 显式 `cache_fallback=True` 或复用启动静态预热快照（1798270200）且非应得 bar | `is_fallback=True`；lag 超限则 `is_stale=True` |
| `MISSING` | 显式确认应有序列/bar 整体缺失且当前无数据行 | `is_stale=False` |
| `GAP` | 相邻 bar open 间隔 >900s 内部空洞且最新 bar 新鲜 | `is_stale=False` |
| `STALE` | 非 fallback、无内部空洞，最新 open < 期望最新已收盘 open | `is_stale=True, is_fallback=False` |
| `LIVE` | 以上均不触发且 `last_open == expected_closed`（已收盘且已过 post_close_delay）：最新已收盘 bar 就位、单版本一致、非 fallback | `is_stale=False, is_fallback=False` |

## 2. 真实日志扫描与 8 条陈旧样本明细

- 扫描窗口：处理墙钟 `timestamp ∈ [1798214400, 1798787700)`（2026-12-26 00:00:00 至 2027-01-01 15:15:00 BJT 处理墙钟），按 A 口径 `(symbol, timestamp)` 首次出现去重。
- 去重决策行总数：`11021`（与 A 的 `w_all_unique_decision_rows_n=11021` 完全一致）；带 `market_data_health_shadow` 字段行数仅 `41`（主路径 `evaluate_symbol_in_cycle` 未拷该字段）。
- 状态分布【日志实跑】：`{"LIVE": 11013, "STALE": 0, "GAP": 0, "MISSING": 0, "CONFLICT": 0, "FALLBACK": 8, "UNKNOWN": 0}`；非 LIVE 行恰好 **8** 条，与 A-JSON `stale_kline_rows_detail` 8 条逐一对应（`missing_symbol_bar_slots_equal_8_expected_opens=True`）。
- 主标签说明：8 条全部复用启动静态预热快照 open `1798270200`（2026-12-26 15:30 BJT），按优先级判主标签 `FALLBACK`，同时输出 `is_stale=True`、`is_fallback=True`；全部非 LIVE 判定 100% 明确。

| # | 标的 | 处理墙钟 BJT (epoch) | 记录 kline open (epoch) | 期望已收盘 open (epoch) | lag min (vs 墙钟 / vs 期望已收盘 bar 收盘) | lag bars | 动作 / score | 主状态 / is_stale / is_fallback | 观测 cache_fallback | 观测异常类名 / UNKNOWN 原因码 | shadow_mdh | 重抓 OHLC 一致 / 期望 bar 已发布 / 开仓数 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | BNBUSDT | 2026-12-28 08:00:10 (1798416010) | 1798270200 | 1798415100 | 2430.17 / 0.17 | 161 | NO_TRADE / 48.0 | FALLBACK / True / True | True | TimeoutError / — | STALE | True / True / 0 |
| 2 | LTCUSDT | 2026-12-28 08:00:10 (1798416010) | 1798270200 | 1798415100 | 2430.17 / 0.17 | 161 | WATCH / 72.59 | FALLBACK / True / True | False | UNKNOWN / LEAN_CROPPED_NON_FIRST_ROW | STALE | True / True / 0 |
| 3 | SOLUSDT | 2026-12-28 09:00:10 (1798419610) | 1798270200 | 1798418700 |  2490.17 / 0.17 | 165 | NO_TRADE / 56.59 | FALLBACK / True / True | False | UNKNOWN / LEAN_CROPPED_NON_FIRST_ROW | STALE | True / True / 0 |
| 4 | SOLUSDT | 2026-12-28 17:00:10 (1798448410) | 1798270200 | 1798447500 |  2970.17 / 0.17 | 197 | NO_TRADE / 56.59 | FALLBACK / True / True | False | UNKNOWN / LEAN_CROPPED_NON_FIRST_ROW | STALE | True / True / 0 |
| 5 | BNBUSDT | 2026-12-31 01:00:10 (1798650010) | 1798270200 | 1798649100 |  6330.17 / 0.17 | 421 | NO_TRADE / 48.0 | FALLBACK / True / True | False | UNKNOWN / LEAN_CROPPED_NON_FIRST_ROW | STALE | True / True / 0 |
| 6 | DOGEUSDT | 2026-12-31 09:00:10 (1798678810) | 1798270200 | 1798677900 |  6810.17 / 0.17 | 453 | NO_TRADE / 35.0 | FALLBACK / True / True | False | UNKNOWN / LEAN_CROPPED_NON_FIRST_ROW | STALE | True / True / 0 |
| 7 | XRPUSDT | 2027-01-01 00:00:10 (1798732810) | 1798270200 | 1798731900 |  7710.17 / 0.17 | 513 | NO_TRADE / 41.0 | FALLBACK / True / True | False | UNKNOWN / LEAN_CROPPED_NON_FIRST_ROW | STALE | True / True / 0 |
| 8 | SOLUSDT | 2027-01-01 00:00:10 (1798732810) | 1798270200 | 1798731900 |  7710.17 / 0.17 | 513 | NO_TRADE / 56.59 | FALLBACK / True / True | False | UNKNOWN / LEAN_CROPPED_NON_FIRST_ROW | STALE | True / True / 0 |

### 2.1 异常类名 UNKNOWN 的诚实边界与 0 交易交叉核对

- 【日志实跑】只有 12-28 文件第 1 行 `BNBUSDT 08:00:10` 保留了非空 `warmup` 对象：`cache_fallback=True, error='TimeoutError'`，故其 `cache_fallback_observed_flag=True`、`exception_type_observed='TimeoutError'`。
- 【代码事实】其余 7 行 `warmup=None` 是 lean writer 落盘裁剪（`src/observability/decision_audit.py:163` 非首行 `payload['warmup'] = None`），**不是**未发生回退的证据，但也**无法**从日志直接观测其具体异常类名：故这 7 行 `exception_type_observed='UNKNOWN'`、`unknown_exception_reason_code='LEAN_CROPPED_NON_FIRST_ROW'`，绝不编造 `TimeoutError`。
- 【推论（高置信）】7 条非首行与 BNB 首行共享完全相同的 `kline.timestamp=1798270200` 启动静态快照、超高处理 latency 与同一回退机制特征，可高置信推断「同属启动静态预热快照回退」，但具体异常类型仍标 `UNKNOWN`（【未能确认】精确异常类名）。
- 动作分布：7 `NO_TRADE` + 1 `WATCH`（LTC score=72.59），0 `PROBE/DIRECT`。交叉核对方法：`主账本 paper_trades.jsonl PAPER_OPEN/CLOSE/REDUCE 聚合 position 后，核对 (symbol, entry_time == kline.timestamp) 交集；并核对 8 行 action 无 PROBE/DIRECT` → 8 行 `trades_opened_on_stale_signal` 全为 **0**（合计 0 笔）。
- lag 口径说明：`lag_minutes_vs_wallclock = (decision_ts - kline_open)/60`（范围 2430.17–7710.17 min）；`lag_minutes_vs_expected_bar_close` 公式为 `(decision_ts - (expected_latest_closed_open + 900)) / 60`，即决策时刻相对期望最新已收盘 bar 收盘时刻的分钟差（8 条决策均在期望 bar 收盘后 10s 做出，故该列均为 `0.17` min；此前误用所记录旧 bar 的 `kline_open+900` 属列名公式不一致缺陷，已修正公式并保留列名不变）。

## 3. 公开 K 线重抓验证（一次性冻结缓存，测试与后续计算绝不联网）

- 数据源：Binance USD-M 公开只读 `GET https://fapi.binance.com/fapi/v1/klines`（无鉴权、无订单/写操作），抓取完成时间 `2027-01-01T11:12:13Z`，仅在 `--refresh-cache` 模式访问一次网络；非 `--refresh-cache` 只读本地冻结缓存（缓存缺失直接抛 `FileNotFoundError` 并提示显式 `--refresh-cache`，绝不静默联网），本次离线重跑 `network_used_in_this_run=False`。
- 冻结缓存文件：`research/strategy_brainstorm_20270101/market_cache/klines_15m_stale8_20270101.json`；`cache_canonical_sha256 = b8079f06c9b6cf96fa41b0e7e8d98e88acd2c449f865bea9419bd7cc1323c602`（自校验通过 `True`），8 次请求 URL 参数与响应 sha256 全部落盘，抓取异常数 `fetch_errors_n=0`。
- 验证① 陈旧 bar OHLC 一致性：`8/8` 重抓回的 `1798270200` bar OHLC 与 decision 日志记录 OHLC 完全一致（容差 1e-9）→ 证明不是脏 OHLC，而是把旧 bar **静态复用**。
- 验证② 期望最新 bar 当时已发布可读：`8/8` 满足 `expected_bar_close_ts <= decision.timestamp - post_close_delay_s(10s)`（8 条期望 bar close_time_ms 均满足 `open_time_ms + 900000 - 1` 规则且远早于处理墙钟）→ `expected_bar_was_published_at_decision_wallclock=True`（8/8），证明当时接口数据「已发布且可读」，不是接口尚未出数。

## 4. 正负控汇总（合成控制独立落盘，绝不混入 8 行 CSV）

- 合成控制完整 JSON：`reports/research/20270101_stale_kline_controls.json`（CSV 严格恰好 8 数据行，已验证 `stale_row_count=8`）。
- 负控（注入在收盘后 35s 非边界墙钟、跨日相位 23:00 BJT 整刻后，全部不注入 fallback 标记）：

| 负控 ID | 注入滞后秒数 | 预期主状态 | 实测主状态 | is_stale | is_fallback | 非 LIVE |
| --- | --- | --- | --- | --- | --- | --- |
| lag_1_bar | 900 | STALE | STALE | True | False | True |
| lag_2_bars | 1800 | STALE | STALE | True | False | True |
| lag_1h | 3600 | STALE | STALE | True | False | True |
| lag_24h | 86400 | STALE | STALE | True | False | True |
| lag_gt_24h | 108000 | STALE | STALE | True | False | True |

- 负控非 LIVE 检出率 `non_live_detection_rate = 1.0`（5/5 精确 `STALE`）。

| 正控类别 | 实测主状态 | 关键核验点 |
| --- | --- | --- |
| 正常新鲜 bar | LIVE | 最新 open == 期望已收盘 open |
| API 短延迟后追上（两段轮询轨迹） | LIVE → LIVE | C+2s(open=1798728300)=LIVE → C+12s(open=1798729200)=LIVE：收盘后第 2s 仍在 10s 延迟窗口内，读到上一根不误红；第 12s 新 bar 已到判 LIVE |
| 源冲突（记录 vs 重抓不一致） | CONFLICT | 保留两版本 sha256 列表长度 2 |
| 源冲突（同 open 两版本 bars） | CONFLICT | 同 open 不同 close 双证据保留 |
| K 线缺失（显式应有序列缺失） | MISSING | `explicit_missing=True, kline=None` |
| 内部网格空洞（最新 bar 新鲜） | GAP | `[C-2700, C-900]` 相邻间隔 1800s 但最新 `C-900` 就位 |
| warmup fallback | FALLBACK | `is_fallback=True` 且同时 `is_stale=True` |

合成正负控总通过：`all_controls_pass=True`。

## 5. 双分母分开报告（严禁合并成一个分母）

| 分母口径 | 期望分母 | 实到/新鲜 | 缺失数 | 含义与差异解释 |
| --- | --- | --- | --- | --- |
| **标的-bar 槽位分母**（重启后 17 个在池标的 × 各自活跃窗口 636） | `symbol_bar_expected = 10812` | `symbol_bar_fresh = 10804` | 8（覆盖率 99.926008%） | 17×636=10812；缺失的 8 个标的-bar 槽位与 8 条陈旧行各自应产出的 `expected_latest_closed_open` 一一对应（实测 `missing_symbol_bar_slots_equal_8_expected_opens=True`，BNB 2、SOL 3、LTC/DOGE/XRP 各 1） |
| **市场 cycle / 全局 15m K 线开盘网格分母**（全局时间并集） | `market_cycle_expected = 636` | 全局并集实到 `636`（A 记录 `636`） | 0（全局并集层面） | 636 是全局 `kline.timestamp ∈ [2026-12-26 00:00, 2027-01-01 14:45]` BJT 网格点数；因其他 12 个标的在每个槽位正常产出新鲜 bar，全局时间并集仍为 636/636，掩盖不了标的层面的 8 槽位缺失 |
| 参考：处理墙钟唯一 cycle 时刻数 | — | `processing_cycle_unique_timestamps_n = 637` | — | 处理墙钟唯一时刻计数（含窗前 00:00 时点等相位边界），与 K 线开盘网格 636 口径不同，单列展示不混入上述任一分母 |

## 6. Append-only `health_event_ledger` 与 `consecutive_green_count`

- 真实账本文件：`reports/research/20270101_health_event_ledger.jsonl`（JSONL 纯追加，提交使用 `git add -f`）。本次播种 8 条真实 `ISSUE_OPENED` 历史事件（`events_total=8`，按固定 `event_id` 幂等去重，重跑返回 `added=0` 且文件字节不变；测试已验证追加旧字节严格为新字节前缀）。
- 事件结构字段：`event_id`（唯一/幂等）、`event_type`（`ISSUE_OPENED`/`ISSUE_OBSERVED`/`ISSUE_CLEARED`）、`round_id`、`issue_key`（`symbol|STALE_EXPECTED_SLOT|expected_open`）、`symbol`、`status`、`is_stale`、`timestamp`（真实处理墙钟 epoch）。
- `fold_health_events(events)` 折叠语义：输出 `{first_seen, last_seen, cleared_at, status_current, ever_non_live, history_event_ids}`。真实账本折叠出 `8` 个独立 `issue_key`，全部 `ever_non_live=True`（历史 OPEN 事实不回填篡改线上日志，`cleared_at=None`）。
- 跨轮演示与测试（在 pytest `tmp_path` 隔离目录进行，绝不污染真实账本）：模拟 `ISSUE_OPENED(STALE, t=1000)` → `ISSUE_OBSERVED(STALE, t=1900)` → `ISSUE_CLEARED(LIVE, t=2800)`，fold 结果 `first_seen=1000, last_seen=1900, cleared_at=2800, ever_non_live=True, history_event_ids=[sim-1,sim-2,sim-3]`。证明后续 OK 只写 `cleared_at`，**绝不抹掉红灯历史**（`first_seen`/`last_seen`/`ever_non_live` 全保留）；若清除后再次非 LIVE 会自动重开并置 `cleared_at=None`。
- `update_consecutive_green_count(previous_count, round_statuses, negative_control_valid)` 纯函数语义：当且仅当 `round_statuses` 非空、**全部** `== "LIVE"` 且 `negative_control_valid is True` 时返回 `previous_count + 1`，否则归 `0`。
  - 实测例：`prev=5, ['LIVE','LIVE'], nc_valid=True → 6`；`prev=5, ['LIVE','STALE'], True → 0`；**行情全 LIVE 但负控无效** `prev=5, ['LIVE','LIVE'], False → 0`。
- 【代码事实】对照线上缺陷：A-JSON 已核实生产 `write_health` 只是把旧 `health.json` 的 `consecutive_green_count` 无条件 `+1`（单轮 `DEGRADED` 不清零），且 `data_health` 每轮重置为 `'OK'`。离线账本+严格 `consecutive_green_count` 弥补了这一观测盲区。

## 7. S26-07 / S26-08 线上观测补丁推迟说明（POST_READOUT_CHANGE）

- 状态：`DEFERRED_POST_READOUT_CHANGE`。决定：S26-07（主路径 payload 补拷 market_data_health_shadow 与 lean 非首行 fallback_reason 标记）、S26-08（跨轮持久 degraded_cycle_count/stale_cache_fallback_count/last_degraded_at）线上代码改动默认推迟到 readout 后，本轮不改线上代码、不重启 VPS，以离线只读扫描器 + append-only 健康事件账本弥补（任务书 Q7 认可路径）。
- 代码证据位置（只读 grep 核实，未改文件）：
  - scripts/run_live_dry_run.py:628-629 decision_payload 仅拷 warmup 与 kline，未拷 market_data_health_shadow
  - scripts/run_live_dry_run.py:1147-1148 enrich_decision_payload 仅 q1 分支拷贝 market_data_health_shadow
  - src/observability/decision_audit.py:163 lean 非首行 payload['warmup'] = None 裁剪
  - scripts/run_live_dry_run.py:4068-4093 回退分支生成 debug['market_data_health_shadow']
- 本轮弥补方式：离线只读扫描器（`stale_kline_audit.py`）+ 主路径 payload 漏拷字段的离线对照 + append-only 健康事件账本与严格绿灯计数，符合任务书 Q7 认可路径。线上代码（`src/`、`scripts/run_live_dry_run.py`、`scripts/vps_dry_run_healthcheck.py`）保持 `0 diff`、不重启 VPS。

## 8. §5.2 健康六维状态分离（health_state_separation.py）

产物：`reports/research/20270101_health_state_separation.json`（`len(health_dimensions) = 6`，恰好 6 个 key：`liveness/data_readiness/cost_state/strategy_verdict/oos_confirmation/execution_permission`，各自独立持有 `status` 与 `reason_code`，互不覆盖）。

| 维度 | status | reason_code | 关键独立字段/说明 |
| --- | --- | --- | --- |
| `liveness` | LIVE_AT_SAMPLE_CUTOFF | CONTINUOUS_DECISION_CADENCE_637_CYCLES_AT_CUTOFF_SNAPSHOT_NOT_NOW | 仅表示历史 cutoff=1798787700 快照时点存活（637 周期连续、无 >30min 断流）；`evaluated_at_historical_cutoff=True`、`claims_current_wallclock_alive=False`，不把历史 cutoff 当当前墙钟活着 |
| `data_readiness` | DEGRADED | STALE_OR_NON_LIVE_KLINE_DECISION_ROWS_PRESENT | 接 §5.1：`stale_non_live_n=8`（8 条陈旧非 LIVE），与 `liveness` 独立取值互不覆盖 |
| `cost_state` | NO_EDGE_OR_COST_BOUND | NEGATIVE_EXPECTANCY | 真实调用 `classify_cost_headroom` 对 W_all 23 笔有符号计算：`cost_headroom=-1.569808`、`passes=False`、`criterion_rule_version=cost-sign-rule-v2-20261226` |
| `strategy_verdict` | NO_GO | STRATEGY_NEGATIVE_EXPECTANCY_OR_COST_GATE_NOT_PASSING | 绝不因 liveness 健康自动 PASS |
| `oos_confirmation` | NOT_EVALUATED | V2_OOS_READOUT_NOT_DUE | v2 readout 前禁止确认 |
| `execution_permission` | NO_GO | OOS_READOUT_NOT_DUE_AND_EXECUTION_DISABLED | `execution_enabled=False, orders_submitted=0, exchange_mutation_enabled=False` |

- **`NOT_RUN` 不转 0**：测试覆盖 `build_health_state(cost_status='NOT_RUN')` → `cost_state.status='NOT_RUN'`、`cost_state.cost_headroom is None`（且 `cost_headroom != 0`）、顶层 `not_run_zero_conversions == 0`。`None` 不是 0。
- **`readback_status='MATCH'` 边界**：输出 `readback_status` 原值 `'MATCH'`，并明确 `readback_scope='SELF_READBACK_ONLY'`、`implies_remote_ledger_consistent=False`、`implies_ab_consistency=False`、`implies_exchange_position_consistency=False`（自读回一致不代表远端账本/AB/交易所仓位一致）。
- 审计元数据：`criterion_hash=9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4`、`cost_caliber=ai300-cost-caliber-v2-20261220`、`cost_caliber_hash=db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c`、`cutoff_ts=1798787700`、`window=[1798214400, 1798787700)`、`input_sha256` 共 10 个真实输入文件 sha256（含 A-JSON、K 线冻结缓存、§5.1 CSV、窗口内 7 日主账本 `paper_trades.jsonl`，路径→sha 映射见 `input_files_sha256`）。
- **回放不干扰交易路径证明**：`verify_trading_path_non_interference()` 用 `PaperTradingLedger` 在两个独立临时目录回放同一组合成入场+出场序列（共 6 条账本事件：PAPER_CLOSE, PAPER_OPEN, PAPER_REDUCE），B 路每次 bar 更新之间调用 `build_health_state()` 纯计算（含交替 STALE/NOT_RUN 输入）。剥离墙钟 `recorded_at` 后逻辑行 canonical sha 两边一致（`7b9771d21d17e623b93c3616ba017b85a0327b378b4af434c75c698317dc0f32` == `7b9771d21d17e623b93c3616ba017b85a0327b378b4af434c75c698317dc0f32`），持仓快照 `paper_positions.json` canonical sha 也一致（`44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a`）→ `trading_path_replay_identical=True`。AST 扫描 `src/` 与线上两脚本共 105 文件，无任何 `opt20270101`/`health_state_separation` import（`no_production_import_of_opt20270101=True`）。临时目录由 `tempfile.TemporaryDirectory` 自动清理。
