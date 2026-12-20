# 事实包 · 2026-12-20（AI300 12-12 窗口）

- 窗口起点：2026-12-12 11:03:22 UTC / 2026-12-12 19:03:22 BJT
- 扫描日志目录：2026-12-12, 2026-12-13, 2026-12-14, 2026-12-15, 2026-12-16, 2026-12-17, 2026-12-18, 2026-12-19, 2026-12-20
- process_start 命中：1 条
  - 2026-12-12/runtime.out.06.log: === AI300_DRY_RUN process_start @ 2026-12-12 11:03:22 UTC === [mode=public-binance, kline_align=ON, tf=900s]
- 权益首末：{'equity': 9669.32857328044, 'equity_peak': 10171.83932146167, 'initial_equity': 10000.0, 'latest_kline_timestamp': 1797118200, 'margin_equity': 8968.670129206248, 'margin_pnl_status': 'deprecated_leverage_double_count', 'max_drawdown': 0.05862271196597674, 'open_positions': 1, 'pnl_accounting_mode': 'notional_primary_margin_reporting', 'pnl_schema_version': 2, 'realized_margin_pnl': -1058.1935309001071, 'realized_notional_pnl': -337.38734174614865, 'realized_pnl': -337.38734174614865, 'timestamp': 1797118200, 'unrealized_margin_pnl': 26.863660106354676, 'unrealized_notional_pnl': 6.715915026588669, 'unrealized_pnl': 6.715915026588669, 'updated_at': 1797119115} → {'equity': 9669.813837437468, 'equity_peak': 10171.83932146167, 'initial_equity': 10000.0, 'latest_kline_timestamp': 1797772500, 'margin_equity': 9002.00024143371, 'margin_pnl_status': 'deprecated_leverage_double_count', 'max_drawdown': 0.05862271196597674, 'open_positions': 1, 'pnl_accounting_mode': 'notional_primary_margin_reporting', 'pnl_schema_version': 2, 'realized_margin_pnl': -1024.8634186726454, 'realized_notional_pnl': -336.9020775891206, 'realized_pnl': -336.9020775891206, 'timestamp': 1797772500, 'unrealized_margin_pnl': 26.863660106354676, 'unrealized_notional_pnl': 6.715915026588669, 'unrealized_pnl': 6.715915026588669, 'updated_at': 1797773416}
- 窗口前基线（2026-12-11 快照）：{'paper_equity': {'timestamp': 1797031800, 'updated_at': 1797032714, 'equity': 9669.783811156482, 'realized_pnl': -336.9321038701068, 'unrealized_pnl': 6.715915026588669, 'open_positions': 1, 'max_drawdown': 0.05862271196597674, 'win_rate': None}, 'paper_summary': {'timestamp': 1797032710, 'updated_at': 1797032714, 'equity': 9669.783811156482, 'realized_pnl': -336.9321038701068, 'unrealized_pnl': 6.715915026588669, 'open_positions': 1, 'max_drawdown': 0.05862271196597674, 'win_rate': 0.2887700534759358}}
- 数据质量：{"trade_rows_raw": 120, "trade_rows_deduped": 120, "duplicate_rows_removed": 0, "ledger_ids": {"main": 46}, "filepart_files": []}

## 1. 主账本（持仓级）

- 窗口内已平仓持仓：**43 笔**，净额 **0.25**
- 重启前持仓：3 笔 / -0.22；未平仓：0
- 总量：{"n": 43, "sum": 0.25, "avg": 0.01, "win_rate": 0.3023, "pf": 1.001, "avg_win": 12.84, "avg_loss": -5.56}

### by_reason

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| INITIAL_STOP_HIT | 16 | -113.64 | -7.1 | 0.0625 | 0.0 |
| COST_BREAKEVEN_TIMEOUT | 10 | -51.62 | -5.16 | 0.0 | 0.0 |
| Q4_DEFENSIVE_EXIT | 5 | -1.41 | -0.28 | 0.0 | 0.0 |
| TP2_HIT | 1 | 0.25 | 0.25 | 1.0 | None |
| MAX_HOLD_EXIT | 1 | 22.39 | 22.39 | 1.0 | None |
| BREAKEVEN_STOP_HIT | 6 | 38.34 | 6.39 | 1.0 | None |
| TP3_HIT | 4 | 105.95 | 26.49 | 1.0 | None |

### by_symbol

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| BTWUSDT | 8 | -57.78 | -7.22 | 0.125 | 0.309 |
| LTCUSDT | 6 | -43.29 | -7.21 | 0.1667 | 0.11 |
| BCHUSDT | 3 | -2.56 | -0.85 | 0.3333 | 0.0 |
| PAXGUSDT | 2 | -0.15 | -0.07 | 0.5 | 0.625 |
| AVAXUSDT | 1 | -0.06 | -0.06 | 0.0 | 0.0 |
| BNBUSDT | 1 | -0.02 | -0.02 | 0.0 | 0.0 |
| AAVEUSDT | 1 | 5.0 | 5.0 | 1.0 | None |
| TAOUSDT | 2 | 6.4 | 3.2 | 0.5 | 29.762 |
| HYPEUSDT | 3 | 7.37 | 2.46 | 0.3333 | 1.755 |
| LINKUSDT | 5 | 13.98 | 2.8 | 0.2 | 22.554 |
| NEARUSDT | 7 | 33.07 | 4.72 | 0.2857 | 2.6 |
| UNIUSDT | 4 | 38.3 | 9.57 | 0.75 | 738.631 |

### by_quadrant

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| Q1 | 38 | -45.46 | -1.2 | 0.2368 | 0.723 |
| Q2 | 2 | 2.75 | 1.38 | 0.5 | 2.062 |
| Q3 | 3 | 42.96 | 14.32 | 1.0 | None |

### by_side

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| SHORT | 30 | -4.7 | -0.16 | 0.2667 | 0.962 |
| LONG | 13 | 4.95 | 0.38 | 0.3846 | 1.115 |

### by_channel

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| q1_trend_launch | 17 | -2.56 | -0.15 | 0.1765 | 0.24 |
| main_direct | 13 | 1.37 | 0.11 | 0.3846 | 1.014 |
| main_probe | 13 | 1.43 | 0.11 | 0.3846 | 1.023 |

### by_score_bucket

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| 80-90 | 34 | -43.51 | -1.28 | 0.2647 | 0.705 |
| >=90 | 3 | 21.73 | 7.24 | 0.3333 | 6.263 |
| 70-80 | 6 | 22.02 | 3.67 | 0.5 | 2.46 |

### by_leverage

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| 4 | 12 | -24.49 | -2.04 | 0.3333 | 0.756 |
| 1 | 17 | -2.56 | -0.15 | 0.1765 | 0.24 |
| 3 | 13 | 1.43 | 0.11 | 0.3846 | 1.023 |
| 5 | 1 | 25.86 | 25.86 | 1.0 | None |

### by_day_utc

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| 2026-12-16 | 10 | -24.73 | -2.47 | 0.2 | 0.225 |
| 2026-12-13 | 4 | -17.54 | -4.39 | 0.25 | 0.0 |
| 2026-12-18 | 6 | -5.1 | -0.85 | 0.1667 | 0.047 |
| 2026-12-12 | 1 | -0.24 | -0.24 | 0.0 | 0.0 |
| 2026-12-20 | 1 | -0.24 | -0.24 | 0.0 | 0.0 |
| 2026-12-19 | 3 | 6.26 | 2.09 | 0.3333 | 1.32 |
| 2026-12-14 | 4 | 8.43 | 2.11 | 0.25 | 1.364 |
| 2026-12-15 | 7 | 9.38 | 1.34 | 0.5714 | 1.431 |
| 2026-12-17 | 7 | 24.03 | 3.43 | 0.4286 | 1.513 |

### by_cohort

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| no_midwindow_resample | 43 | 0.25 | 0.01 | 0.3023 | 1.001 |

### by_hour_bjt

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| 16 | 4 | -55.39 | -13.85 | 0.25 | 0.004 |
| 13 | 3 | -22.65 | -7.55 | 0.0 | 0.0 |
| 15 | 1 | -19.54 | -19.54 | 0.0 | 0.0 |
| 10 | 3 | -16.91 | -5.64 | 0.0 | 0.0 |
| 23 | 1 | -9.66 | -9.66 | 0.0 | 0.0 |
| 18 | 2 | -6.03 | -3.01 | 0.0 | 0.0 |
| 22 | 2 | -5.57 | -2.79 | 0.5 | 0.543 |
| 12 | 1 | -3.89 | -3.89 | 0.0 | 0.0 |
| 02 | 1 | -3.62 | -3.62 | 0.0 | 0.0 |
| 04 | 1 | -3.26 | -3.26 | 0.0 | 0.0 |
| 11 | 1 | -0.61 | -0.61 | 0.0 | 0.0 |
| 21 | 2 | -0.34 | -0.17 | 0.0 | 0.0 |
| 17 | 1 | -0.09 | -0.09 | 0.0 | 0.0 |
| 19 | 1 | 0.0 | 0.0 | 1.0 | None |
| 06 | 1 | 0.56 | 0.56 | 1.0 | None |
| 20 | 3 | 4.55 | 1.52 | 0.3333 | 11.066 |
| 03 | 2 | 5.32 | 2.66 | 0.5 | 255.763 |
| 07 | 2 | 5.96 | 2.98 | 0.5 | 27.8 |
| 08 | 4 | 13.35 | 3.34 | 0.25 | 2.476 |
| 00 | 1 | 31.61 | 31.61 | 1.0 | None |
| 01 | 4 | 37.97 | 9.49 | 0.5 | 16.072 |
| 05 | 2 | 48.47 | 24.24 | 1.0 | None |

### by_partial

| 组 | n | 净额 | 均值 | 胜率 | PF |
|---|---|---|---|---|---|
| no_partial | 24 | -164.96 | -6.87 | 0.0 | 0.0 |
| with_partial | 19 | 165.21 | 8.7 | 0.6842 | 97.261 |

### hold_h_by_reason / mfe_capture

- BREAKEVEN_STOP_HIT: hold_h={'n': 6, 'mean': 3.42, 'median': 3.25, 'p10': 1.0, 'p90': 5.0, 'min': 1.0, 'max': 5.75} mfe_capture={'mfe_r': {'n': 6, 'mean': 1.98, 'median': 1.86, 'p10': 1.52, 'p90': 1.97, 'min': 1.52, 'max': 2.99}, 'realized_r': {'n': 6, 'mean': 0.56, 'median': 0.37, 'p10': 0.34, 'p90': 0.91, 'min': 0.34, 'max': 1.01}, 'partial_pnl': 42.11}
- COST_BREAKEVEN_TIMEOUT: hold_h={'n': 10, 'mean': 2.73, 'median': 2.63, 'p10': 2.25, 'p90': 3.0, 'min': 2.25, 'max': 4.5} mfe_capture={'mfe_r': {'n': 10, 'mean': 0.73, 'median': 0.64, 'p10': 0.46, 'p90': 1.02, 'min': 0.46, 'max': 1.1}, 'realized_r': {'n': 10, 'mean': -0.34, 'median': -0.23, 'p10': -0.79, 'p90': -0.17, 'min': -0.79, 'max': -0.09}, 'partial_pnl': 0.0}
- INITIAL_STOP_HIT: hold_h={'n': 16, 'mean': 1.25, 'median': 1.12, 'p10': 0.75, 'p90': 1.5, 'min': 0.75, 'max': 2.5} mfe_capture={'mfe_r': {'n': 16, 'mean': 0.57, 'median': 0.46, 'p10': 0.12, 'p90': 1.06, 'min': 0.04, 'max': 1.7}, 'realized_r': {'n': 16, 'mean': -0.61, 'median': -0.57, 'p10': -1.19, 'p90': -0.1, 'min': -1.33, 'max': 0.0}, 'partial_pnl': -0.63}
- MAX_HOLD_EXIT: hold_h={'n': 1, 'mean': 8.25, 'median': 8.25, 'p10': 8.25, 'p90': 8.25, 'min': 8.25, 'max': 8.25} mfe_capture={'mfe_r': {'n': 1, 'mean': 2.28, 'median': 2.28, 'p10': 2.28, 'p90': 2.28, 'min': 2.28, 'max': 2.28}, 'realized_r': {'n': 1, 'mean': 1.55, 'median': 1.55, 'p10': 1.55, 'p90': 1.55, 'min': 1.55, 'max': 1.55}, 'partial_pnl': 15.27}
- Q4_DEFENSIVE_EXIT: hold_h={'n': 5, 'mean': 0.95, 'median': 0.75, 'p10': 0.75, 'p90': 1.0, 'min': 0.75, 'max': 1.5} mfe_capture={'mfe_r': {'n': 5, 'mean': 0.43, 'median': 0.28, 'p10': 0.04, 'p90': 0.7, 'min': 0.04, 'max': 0.92}, 'realized_r': {'n': 5, 'mean': -0.61, 'median': -0.73, 'p10': -0.81, 'p90': -0.54, 'min': -0.81, 'max': -0.18}, 'partial_pnl': -0.02}
- TP2_HIT: hold_h={'n': 1, 'mean': 6.25, 'median': 6.25, 'p10': 6.25, 'p90': 6.25, 'min': 6.25, 'max': 6.25} mfe_capture={'mfe_r': {'n': 1, 'mean': 2.08, 'median': 2.08, 'p10': 2.08, 'p90': 2.08, 'min': 2.08, 'max': 2.08}, 'realized_r': {'n': 1, 'mean': 0.83, 'median': 0.83, 'p10': 0.83, 'p90': 0.83, 'min': 0.83, 'max': 0.83}, 'partial_pnl': 0.2}
- TP3_HIT: hold_h={'n': 4, 'mean': 3.12, 'median': 2.62, 'p10': 2.25, 'p90': 2.75, 'min': 2.25, 'max': 5.0} mfe_capture={'mfe_r': {'n': 4, 'mean': 4.25, 'median': 3.52, 'p10': 3.21, 'p90': 3.69, 'min': 3.21, 'max': 6.75}, 'realized_r': {'n': 4, 'mean': 1.75, 'median': 1.75, 'p10': 1.74, 'p90': 1.75, 'min': 1.74, 'max': 1.79}, 'partial_pnl': 63.29}
- giveback: {'losers_n': 30, 'losers_mfe_ge_1r': 5, 'losers_mfe_ge_0_5r': 15, 'losers_median_mfe_r': 0.51, 'winners_n': 13, 'winners_median_mfe_r': 2.08, 'winners_capture_ratio_median': 0.34}

### 成本

{"gross_sum": 60.65, "cost_two_sided": 60.41, "net_sum": 0.25, "closure_residual": 0.0, "closure_per_position_max_abs_residual": 0.0, "closure_per_position_all_closed": true, "cost_pct_of_traded_notional": 0.002, "cost_per_position": 1.4, "cost_share_of_gross_profit": 0.9959, "bootstrap_mean_net": {"point": 0.01, "ci_low": -3.45, "ci_high": 4.42, "n": 43, "n_blocks": 31, "n_boot": 4000, "alpha": 0.05, "block_key": "symbol|utc_day", "seed": 42}, "bootstrap_pf": {"point": 1.001, "ci_low": 0.299, "ci_high": 2.832, "skipped_pf": 0}, "cost_headroom": {"status": "NO_EDGE_OR_COST_BOUND", "status_reason": "|expectancy|/cost=0.0041 < 1.0：期望不足以覆盖一次往返成本，实盘准入结论作废", "passes": false, "cost_headroom": 0.0041, "expectancy_per_trade": 0.01, "round_trip_cost_per_trade": 1.4048}}

### 时间簇（同 entry_time ≥2 单）

{"n_clusters_ge2": 0, "worst": []}

### 重复入场

{"BTWUSDT": {"n": 8, "median_gap_h": 9.5, "sum": -57.78, "same_dir_repeat": 3}, "LTCUSDT": {"n": 6, "median_gap_h": 14.0, "sum": -43.29, "same_dir_repeat": 2}, "BCHUSDT": {"n": 3, "median_gap_h": 62.88, "sum": -2.56, "same_dir_repeat": 1}, "PAXGUSDT": {"n": 2, "median_gap_h": 68.0, "sum": -0.15, "same_dir_repeat": 0}, "TAOUSDT": {"n": 2, "median_gap_h": 62.5, "sum": 6.4, "same_dir_repeat": 1}, "HYPEUSDT": {"n": 3, "median_gap_h": 45.12, "sum": 7.37, "same_dir_repeat": 2}, "LINKUSDT": {"n": 5, "median_gap_h": 44.5, "sum": 13.98, "same_dir_repeat": 2}, "NEARUSDT": {"n": 7, "median_gap_h": 12.88, "sum": 33.07, "same_dir_repeat": 5}, "UNIUSDT": {"n": 4, "median_gap_h": 27.5, "sum": 38.3, "same_dir_repeat": 2}}

{"symbols_repeated": 9, "sum_all_repeats": -4.66}

### 秩相关（Spearman，置换 4000 次）

{"score_vs_pnl": {"n": 43, "rho": -0.031, "p_perm": 0.842}, "score_vs_realized_r": {"n": 43, "rho": -0.072, "p_perm": 0.6491}, "mfe_vs_realized_r": {"n": 43, "rho": 0.733, "p_perm": 0.0002}}

### 切片

{"stop_slippage_r": {"n": 16, "mean": 0.39, "median": 0.43, "p10": -0.19, "p90": 0.9, "min": -0.33, "max": 1.0}, "top5_losers": [{"symbol": "LTCUSDT", "entry": "12-15 13:15", "net": -21.36, "score": 84.59, "channel": "main_direct", "reason": "INITIAL_STOP_HIT"}, {"symbol": "BTWUSDT", "entry": "12-19 15:30", "net": -19.54, "score": 83.79, "channel": "main_direct", "reason": "INITIAL_STOP_HIT"}, {"symbol": "BTWUSDT", "entry": "12-17 16:00", "net": -19.18, "score": 85.59, "channel": "main_direct", "reason": "INITIAL_STOP_HIT"}, {"symbol": "BTWUSDT", "entry": "12-14 16:00", "net": -19.18, "score": 87.15, "channel": "main_direct", "reason": "INITIAL_STOP_HIT"}, {"symbol": "NEARUSDT", "entry": "12-13 16:00", "net": -17.27, "score": 85.19, "channel": "main_probe", "reason": "INITIAL_STOP_HIT"}], "top5_loss_share": 0.579, "high_score_losers": 5, "high_score_all": 6, "mid_window_resample": false, "post_resample_trades": [], "channel_x_reason": {"main_direct": {"BREAKEVEN_STOP_HIT": 12.81, "COST_BREAKEVEN_TIMEOUT": -20.98, "INITIAL_STOP_HIT": -79.26, "TP3_HIT": 88.81}, "main_probe": {"BREAKEVEN_STOP_HIT": 24.97, "COST_BREAKEVEN_TIMEOUT": -30.64, "INITIAL_STOP_HIT": -32.43, "MAX_HOLD_EXIT": 22.39, "TP3_HIT": 17.14}, "q1_trend_launch": {"BREAKEVEN_STOP_HIT": 0.56, "INITIAL_STOP_HIT": -1.95, "Q4_DEFENSIVE_EXIT": -1.41, "TP2_HIT": 0.25}}}

## 2. AB 双臂

{"arms": {"legacy": {"positions": 37, "sum": 1.64, "agg": {"n": 37, "sum": 1.64, "avg": 0.04, "win_rate": 0.3243, "pf": 1.012, "avg_win": 11.75, "avg_loss": -5.58}}, "trend_capture": {"positions": 40, "sum": -55.1, "agg": {"n": 40, "sum": -55.1, "avg": -1.38, "win_rate": 0.2, "pf": 0.565, "avg_win": 8.96, "avg_loss": -3.96}}}, "paired_n": 37, "pair_diff_sum": -54.6, "pair_diff_median": 0.0, "arms_identical_positions": 25, "pair_diff_negative_n": 6, "pair_diff_positive_n": 6, "paired_legacy_sum": 1.64, "paired_tc_sum": -52.96, "paired_legacy_wins": 12, "paired_tc_wins": 8, "worst_pairs": [{"symbol": "NEARUSDT", "entry": "12-17 08:30", "legacy": 22.39, "tc": -1.18, "diff": -23.57}, {"symbol": "UNIUSDT", "entry": "12-15 00:15", "legacy": 31.61, "tc": 8.34, "diff": -23.27}, {"symbol": "HYPEUSDT", "entry": "12-18 05:00", "legacy": 17.14, "tc": -0.96, "diff": -18.1}], "best_pairs": [{"symbol": "HYPEUSDT", "entry": "12-16 23:00", "legacy": -9.66, "tc": -0.96, "diff": 8.69}, {"symbol": "LTCUSDT", "entry": "12-16 22:30", "legacy": -12.19, "tc": -1.41, "diff": 10.78}], "single_trade_share": 0.189}

## 3. 闸门拒绝

{"records": 15511, "records_total_scanned": 16273, "records_pre_restart_excluded": 762, "actions": {"NO_TRADE": 13480, "WATCH": 2031}, "reason_token_counts": {"FIB_PA_ARCHITECTURE_WEIGHTS": 15511, "SIDE_THRESHOLD_OFFSET_LONG_10.00": 5204, "SYMBOL_BLACKLISTED": 1461, "SYMBOL_WATCH_ONLY": 1440, "FIB_EXTENSION_EXHAUSTION_BLOCK": 1237, "SYMBOL_POSITION_ALREADY_OPEN": 317, "DAILY_TRADE_BUDGET_USED": 277, "SYMBOL_DAILY_TRADE_BUDGET_USED": 273, "PROBE_BELOW_FIBONACCI_LOCATION_MINIMUM_GAP_3.0": 207, "PROBE_BELOW_FIBONACCI_LOCATION_MINIMUM_GAP_6.0": 110, "PROBE_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_2.0": 93, "PROBE_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_4.0": 76, "PROBE_BELOW_RISK_REWARD_GEOMETRY_MINIMUM_GAP_0.5": 62, "PROBE_BELOW_ELITE_STRUCTURE_GATE": 53, "Q1_SYMBOL_BLACKLISTED": 43}, "top_symbols": {"XRPUSDT": 778, "SOLUSDT": 778, "ZECUSDT": 778, "DOGEUSDT": 778, "XMRUSDT": 778, "ADAUSDT": 778, "XLMUSDT": 778, "SUIUSDT": 778, "BNBUSDT": 777, "AVAXUSDT": 777}, "window_start_utc": "2026-12-12 11:03:22"}

## 4. 逐笔明细（按净额升序）

| 标的 | 方向 | 入场(BJT) | 出场(BJT) | 持仓h | 退出原因 | 净额 | 毛额 | 成本 | R | MFE_R | 分 | 象限 | 通道 | 名义 | 杠杆 | 减仓 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| LTCUSDT | SHORT | 12-15 13:15 | 12-15 14:45 | 1.5 | INITIAL_STOP_HIT | -21.36 | -18.1 | 3.26 | -1.18 | 0.34 | 84.59 | Q1 | main_direct | 1618.58 | 4 | 0 |
| BTWUSDT | SHORT | 12-19 15:30 | 12-19 16:30 | 1.0 | INITIAL_STOP_HIT | -19.54 | -18.11 | 1.43 | -1.079 | 1.06 | 83.79 | Q1 | main_direct | 707.61 | 4 | 0 |
| BTWUSDT | SHORT | 12-17 16:00 | 12-17 17:00 | 1.0 | INITIAL_STOP_HIT | -19.18 | -18.05 | 1.13 | -1.063 | 0.44 | 85.59 | Q1 | main_direct | 555.83 | 4 | 0 |
| BTWUSDT | SHORT | 12-14 16:00 | 12-14 16:45 | 0.75 | INITIAL_STOP_HIT | -19.18 | -18.08 | 1.1 | -1.061 | 0.63 | 87.15 | Q1 | main_direct | 543.33 | 4 | 0 |
| NEARUSDT | LONG | 12-13 16:00 | 12-13 16:45 | 0.75 | INITIAL_STOP_HIT | -17.27 | -14.49 | 2.77 | -1.191 | 0.04 | 85.19 | Q1 | main_probe | 1394.73 | 3 | 0 |
| BTWUSDT | LONG | 12-17 10:45 | 12-17 12:15 | 1.5 | INITIAL_STOP_HIT | -15.16 | -14.45 | 0.71 | -1.049 | 0.33 | 85.75 | Q1 | main_probe | 361.3 | 3 | 0 |
| LTCUSDT | SHORT | 12-16 22:30 | 12-17 03:00 | 4.5 | COST_BREAKEVEN_TIMEOUT | -12.19 | -9.37 | 2.82 | -0.673 | 1.02 | 89.69 | Q1 | main_direct | 1407.69 | 4 | 0 |
| HYPEUSDT | SHORT | 12-16 23:00 | 12-17 01:15 | 2.25 | COST_BREAKEVEN_TIMEOUT | -9.66 | -7.72 | 1.94 | -0.787 | 1.1 | 83.15 | Q1 | main_probe | 965.32 | 3 | 0 |
| LTCUSDT | SHORT | 12-17 08:00 | 12-17 10:15 | 2.25 | COST_BREAKEVEN_TIMEOUT | -8.88 | -6.03 | 2.85 | -0.614 | 0.56 | 79.19 | Q1 | main_probe | 1419.84 | 3 | 0 |
| BTWUSDT | SHORT | 12-14 12:00 | 12-14 14:45 | 2.75 | COST_BREAKEVEN_TIMEOUT | -3.89 | -2.59 | 1.3 | -0.215 | 0.72 | 90.75 | Q1 | main_direct | 650.7 | 4 | 0 |
| LTCUSDT | LONG | 12-18 02:15 | 12-18 05:00 | 2.75 | COST_BREAKEVEN_TIMEOUT | -3.62 | -1.65 | 1.97 | -0.251 | 0.49 | 79.09 | Q1 | main_probe | 983.67 | 3 | 0 |
| BTWUSDT | LONG | 12-16 18:00 | 12-16 20:30 | 2.51 | COST_BREAKEVEN_TIMEOUT | -3.43 | -2.71 | 0.72 | -0.237 | 0.56 | 82.75 | Q1 | main_probe | 362.33 | 3 | 0 |
| BTWUSDT | SHORT | 12-17 04:30 | 12-17 07:15 | 2.75 | COST_BREAKEVEN_TIMEOUT | -3.26 | -2.06 | 1.2 | -0.18 | 0.46 | 83.15 | Q1 | main_direct | 597.86 | 4 | 0 |
| LTCUSDT | SHORT | 12-16 18:30 | 12-16 21:30 | 3.0 | COST_BREAKEVEN_TIMEOUT | -2.59 | -0.51 | 2.08 | -0.179 | 0.79 | 76.5846 | Q2 | main_probe | 1041.78 | 3 | 0 |
| BCHUSDT | LONG | 12-19 01:30 | 12-19 03:45 | 2.25 | COST_BREAKEVEN_TIMEOUT | -2.46 | -0.07 | 2.39 | -0.17 | 0.53 | 81.19 | Q1 | main_probe | 1196.3 | 3 | 0 |
| NEARUSDT | SHORT | 12-18 10:00 | 12-18 12:15 | 2.25 | COST_BREAKEVEN_TIMEOUT | -1.64 | 1.32 | 2.96 | -0.091 | 1.02 | 89.15 | Q1 | main_direct | 1480.08 | 4 | 0 |
| NEARUSDT | SHORT | 12-18 13:00 | 12-18 14:15 | 1.25 | INITIAL_STOP_HIT | -1.05 | -0.83 | 0.21 | -0.948 | 0.47 | 85.09 | Q1 | q1_trend_launch | 105.66 | 1 | 1 |
| NEARUSDT | LONG | 12-16 11:00 | 12-16 11:45 | 0.75 | Q4_DEFENSIVE_EXIT | -0.61 | -0.4 | 0.21 | -0.537 | 0.2 | 86.69 | Q1 | q1_trend_launch | 105.69 | 1 | 0 |
| PAXGUSDT | LONG | 12-15 20:30 | 12-15 22:00 | 1.5 | INITIAL_STOP_HIT | -0.4 | -0.28 | 0.12 | -1.328 | 0.37 | 84.7 | Q1 | q1_trend_launch | 60.19 | 1 | 1 |
| LINKUSDT | SHORT | 12-20 13:15 | 12-20 14:00 | 0.75 | Q4_DEFENSIVE_EXIT | -0.24 | -0.12 | 0.12 | -0.809 | 0.28 | 82.19 | Q1 | q1_trend_launch | 60.4 | 1 | 0 |
| LINKUSDT | SHORT | 12-12 21:30 | 12-12 22:30 | 1.0 | Q4_DEFENSIVE_EXIT | -0.24 | -0.12 | 0.12 | -0.79 | 0.7 | 90.1 | Q1 | q1_trend_launch | 60.39 | 1 | 0 |
| TAOUSDT | SHORT | 12-14 07:30 | 12-14 08:15 | 0.75 | Q4_DEFENSIVE_EXIT | -0.22 | -0.1 | 0.12 | -0.731 | 0.04 | 83.2 | Q1 | q1_trend_launch | 60.28 | 1 | 0 |
| BCHUSDT | SHORT | 12-18 08:30 | 12-18 09:30 | 1.0 | INITIAL_STOP_HIT | -0.11 | 0.11 | 0.21 | -0.116 | 0.12 | 84.75 | Q1 | q1_trend_launch | 105.68 | 1 | 0 |
| LINKUSDT | SHORT | 12-16 21:30 | 12-16 22:30 | 1.0 | INITIAL_STOP_HIT | -0.11 | 0.11 | 0.21 | -0.122 | 1.7 | 85.09 | Q1 | q1_trend_launch | 105.61 | 1 | 0 |
| HYPEUSDT | SHORT | 12-14 10:45 | 12-14 12:00 | 1.25 | INITIAL_STOP_HIT | -0.1 | 0.02 | 0.12 | -0.2 | 0.48 | 87.69 | Q1 | q1_trend_launch | 60.28 | 1 | 1 |
| NEARUSDT | SHORT | 12-18 17:45 | 12-18 19:15 | 1.5 | Q4_DEFENSIVE_EXIT | -0.09 | 0.03 | 0.12 | -0.179 | 0.92 | 82.09 | Q1 | q1_trend_launch | 60.37 | 1 | 1 |
| LINKUSDT | SHORT | 12-16 08:45 | 12-16 09:30 | 0.75 | INITIAL_STOP_HIT | -0.06 | 0.06 | 0.12 | -0.103 | 0.33 | 82.09 | Q1 | q1_trend_launch | 60.39 | 1 | 0 |
| AVAXUSDT | SHORT | 12-20 01:15 | 12-20 02:00 | 0.75 | INITIAL_STOP_HIT | -0.06 | 0.06 | 0.12 | -0.2 | 0.63 | 88.7 | Q1 | q1_trend_launch | 60.23 | 1 | 0 |
| UNIUSDT | SHORT | 12-13 20:45 | 12-13 22:15 | 1.5 | INITIAL_STOP_HIT | -0.05 | 0.07 | 0.12 | -0.105 | 0.34 | 83.2 | Q1 | q1_trend_launch | 60.28 | 1 | 1 |
| BNBUSDT | LONG | 12-16 03:00 | 12-16 05:00 | 2.0 | INITIAL_STOP_HIT | -0.02 | 0.1 | 0.12 | -0.035 | 0.7 | 83.69 | Q1 | q1_trend_launch | 60.26 | 1 | 1 |
| BCHUSDT | SHORT | 12-13 19:45 | 12-13 22:15 | 2.5 | INITIAL_STOP_HIT | 0.0 | 0.12 | 0.12 | 0.002 | 1.13 | 85.19 | Q1 | q1_trend_launch | 60.28 | 1 | 1 |
| PAXGUSDT | SHORT | 12-18 16:30 | 12-18 22:45 | 6.25 | TP2_HIT | 0.25 | 0.37 | 0.12 | 0.828 | 2.08 | 86.1 | Q1 | q1_trend_launch | 60.37 | 1 | 2 |
| UNIUSDT | LONG | 12-17 06:30 | 12-17 09:15 | 2.75 | BREAKEVEN_STOP_HIT | 0.56 | 0.68 | 0.12 | 0.906 | 1.97 | 85.19 | Q1 | q1_trend_launch | 60.25 | 1 | 2 |
| AAVEUSDT | LONG | 12-15 20:15 | 12-15 21:15 | 1.0 | BREAKEVEN_STOP_HIT | 5.0 | 7.76 | 2.77 | 0.346 | 1.52 | 86.3 | Q3 | main_probe | 1378.94 | 3 | 1 |
| LTCUSDT | LONG | 12-16 03:15 | 12-16 05:30 | 2.25 | BREAKEVEN_STOP_HIT | 5.34 | 7.62 | 2.28 | 0.37 | 1.75 | 79.29 | Q2 | main_probe | 1135.51 | 3 | 1 |
| UNIUSDT | SHORT | 12-16 07:00 | 12-16 10:45 | 3.75 | BREAKEVEN_STOP_HIT | 6.18 | 9.77 | 3.58 | 0.342 | 1.65 | 82.7 | Q1 | main_direct | 1797.33 | 4 | 1 |
| TAOUSDT | SHORT | 12-16 22:00 | 12-17 03:00 | 5.0 | BREAKEVEN_STOP_HIT | 6.62 | 9.58 | 2.96 | 0.366 | 1.97 | 87.8 | Q3 | main_direct | 1485.28 | 4 | 1 |
| LINKUSDT | LONG | 12-16 01:45 | 12-16 07:30 | 5.75 | BREAKEVEN_STOP_HIT | 14.63 | 17.4 | 2.77 | 1.012 | 2.99 | 78.7 | Q1 | main_probe | 1376.49 | 3 | 2 |
| HYPEUSDT | SHORT | 12-18 05:00 | 12-18 07:45 | 2.75 | TP3_HIT | 17.14 | 19.04 | 1.9 | 1.737 | 3.35 | 79.19 | Q1 | main_probe | 961.37 | 3 | 2 |
| NEARUSDT | LONG | 12-17 08:30 | 12-17 16:45 | 8.25 | MAX_HOLD_EXIT | 22.39 | 24.77 | 2.38 | 1.549 | 2.28 | 81.75 | Q1 | main_probe | 1178.06 | 3 | 2 |
| BTWUSDT | SHORT | 12-20 01:00 | 12-20 03:15 | 2.25 | TP3_HIT | 25.86 | 27.9 | 2.04 | 1.789 | 6.75 | 95.65 | Q1 | main_direct | 1031.67 | 5 | 2 |
| NEARUSDT | SHORT | 12-18 05:30 | 12-18 08:00 | 2.5 | TP3_HIT | 31.34 | 34.8 | 3.46 | 1.738 | 3.21 | 85.3 | Q3 | main_direct | 1748.83 | 4 | 2 |
| UNIUSDT | SHORT | 12-15 00:15 | 12-15 05:15 | 5.0 | TP3_HIT | 31.61 | 34.82 | 3.21 | 1.752 | 3.69 | 85.7 | Q1 | main_direct | 1622.94 | 4 | 2 |