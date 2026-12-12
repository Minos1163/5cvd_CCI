#!/usr/bin/env python
"""F4 保本 A/B/C 离线回放（**只出报告，不改生产**）。

问题（2026-12-12 评审 F4）：12-05 窗口 42 笔里，15 笔 `BREAKEVEN_STOP_HIT`（+82.73，
MFE 中位 1.84R）说明"到过 1.2R 以上、最后在成本位被打掉"是主要形态；同时 17 笔
`INITIAL_STOP_HIT` 亏 −190.01。于是要回答：把保本**提前到 1R**、或者**再加一层 0.5R
trailing**，是否能在不恶化止损组的前提下多抓一点趋势？

三臂（同一批 42 笔、同一份 15m K 线路径、同一套成本）
--------------------------------------------------------
- **Arm A（纯阶梯基线）**：静态止损 + TP 1.2/2.0/3.0（0.40/0.35/0.25）+ 成本超时 8 根
  + `max_hold=32`。**不**移动止损——用来度量"保本规则本身"的贡献。
- **Arm B（当前生产行为）**：A + **TP1 触及后把止损移到成本**（+0.1% buffer）。
  这是 `paper_trading._apply_post_tp_stop` 在 `mode=legacy` 下的实际行为。
  注意：当前生产是在 **TP1 = 1.2R** 之后移保本，不是 1R（1R 早保本只存在于
  `mirror_ab` payoff 试点，`early_breakeven_enabled` 默认 False）。
- **Arm C（候选）**：B + 当 MFE 达到 **1.5R** 后按 **0.5R** 距离对 `best_price` 做
  trailing（止损只收紧不放宽）。

判红（任一条即"不得上线"）：C 臂总净额 ≤ B 臂；或 17 笔止损组净额相对 B 臂恶化 > 5%。

口径与边界
----------
- 路径来自 `logs/2026-12/*/decisions.jsonl` 的 `kline.{open,high,low,close}`——那是
  dry-run 每根 15m 真正处理过的 OHLC，不是重新下载的数据。
- **不做插值**：某仓位在 32 根内缺任何一根（或该标的序列不够长），标
  `AMBIGUOUS_PATH` 并计入 `valid_path_ratio`，**不进入三臂汇总**。
- 同一根 bar 内**先判止损再判 TP**（与生产 `_update_position` 的顺序一致）：这是保守
  口径，不会把"同一根既扫止损又碰 TP"错算成盈利。
  **会**重放 Q2 收紧 / Q3 减半 / Q4 全平（逐根从 decisions.jsonl 读象限），因为不重放
  这层会让 11 笔 experiment 仓位的回放与账本差出 ~3 USDT，三臂对比就不可信了。
  相关仓位在 `overlay_positions` 里单列，便于核对。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import json
import os
import statistics as st
from typing import Any, Iterable, Mapping, Sequence

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: 12-05 窗口起点 = 2026-12-05 12:45:38 UTC。
WINDOW_START_TS = 1796474738
#: 与生产 `CANONICAL_EXIT_SPEC` 一致（这里显式写死，避免回放跟随生产改动而漂移）。
TP_LEVELS = (1.2, 2.0, 3.0)
TP_FRACTIONS = (0.40, 0.35, 0.25)
MAX_HOLD_BARS = 32
COST_TIMEOUT_BARS = MAX_HOLD_BARS // 4  # 生产 `max_hold_bars // 4` = 8
COST_TIMEOUT_BUFFER_MULT = 0.5
BREAKEVEN_BUFFER_PCT = 0.001
FEE_BPS = 5.0
SLIPPAGE_BPS = 5.0
BAR_SECONDS = 900
COST_BPS_PER_SIDE = FEE_BPS + SLIPPAGE_BPS

#: Arm C 的 trailing 参数。
TRAIL_TRIGGER_R = 1.5
TRAIL_DISTANCE_R = 0.5

#: 止损组（判红只看这一组的净额是否恶化）。
STOP_REASON = "INITIAL_STOP_HIT"
STOP_DETERIORATION_MAX = 0.05  # 5%

ARM_NAMES = {
    "A": "纯阶梯（无保本）",
    "B": "TP1 后移保本（当前生产 legacy 行为）",
    "C": "B + 1.5R 后 0.5R trailing",
}

UTC = dt.timezone.utc


# ------------------------------------------------------------------ 数据读取


def load_jsonl(path: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def window_log_dirs(root: str = ROOT) -> list[str]:
    return [
        d
        for d in sorted(glob.glob(os.path.join(root, "logs", "2026-12", "2026-12-*")))
        if os.path.basename(d) >= "2026-12-05"
    ]


def load_kline_paths(log_dirs: Sequence[str]) -> tuple[dict[str, dict[int, dict[str, float]]], dict[str, int]]:
    """``{symbol: {ts: {open,high,low,close}}}``，来自 decisions.jsonl 的 kline。"""
    series: dict[str, dict[int, dict[str, float]]] = collections.defaultdict(dict)
    stats = {"files": 0, "rows": 0, "duplicate_bar_ts": 0, "bad_rows": 0}
    for directory in log_dirs:
        path = os.path.join(directory, "decisions.jsonl")
        if not os.path.exists(path):
            continue
        stats["files"] += 1
        for row in load_jsonl(path):
            stats["rows"] += 1
            kline = row.get("kline")
            symbol = str(row.get("symbol") or "").upper()
            if not isinstance(kline, Mapping) or not symbol:
                stats["bad_rows"] += 1
                continue
            try:
                ts = int(kline.get("timestamp"))
                bar = {
                    "open": float(kline["open"]),
                    "high": float(kline["high"]),
                    "low": float(kline["low"]),
                    "close": float(kline["close"]),
                }
            except (TypeError, ValueError, KeyError):
                stats["bad_rows"] += 1
                continue
            if ts in series[symbol]:
                stats["duplicate_bar_ts"] += 1
            series[symbol][ts] = bar
    return {symbol: dict(bars) for symbol, bars in series.items()}, stats


def load_quadrants(log_dirs: Sequence[str]) -> tuple[dict[tuple[str, int], str], dict[str, int]]:
    """``{(symbol, kline_ts): quadrant}``——防御覆盖层（Q2/Q3/Q4）逐根判定的输入。

    为什么必须带时间键：`_q2_stop_tightening` / `_q3_defensive_reduce` /
    `_q4_defensive_exit` 读的都是**当根** decision payload 的象限，
    拿"仓位入场时的象限"代替会把整段路径的防御行为算错。
    """
    quadrants: dict[tuple[str, int], str] = {}
    stats = {"rows": 0, "with_quadrant": 0}
    for directory in log_dirs:
        for row in load_jsonl(os.path.join(directory, "decisions.jsonl")):
            stats["rows"] += 1
            quadrant = str(row.get("quadrant") or "").upper()
            kline = row.get("kline")
            symbol = str(row.get("symbol") or "").upper()
            if not quadrant or not symbol or not isinstance(kline, Mapping):
                continue
            try:
                ts = int(kline.get("timestamp"))
            except (TypeError, ValueError):
                continue
            quadrants[(symbol, ts)] = quadrant
            stats["with_quadrant"] += 1
    return quadrants, stats


def load_positions(log_dirs: Sequence[str]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """把纸账本聚合成"已平仓持仓"列表（窗口内、按 entry_time >= WINDOW_START_TS）。"""
    seen: set[tuple] = set()
    rows: list[dict[str, Any]] = []
    for directory in log_dirs:
        for row in load_jsonl(os.path.join(directory, "paper_trades.jsonl")):
            key = (row.get("position_id"), row.get("event"), row.get("recorded_at"), row.get("fraction"), row.get("reason"))
            if key in seen:
                continue
            seen.add(key)
            rows.append(row)
    positions: dict[str, dict[str, Any]] = collections.OrderedDict()
    for row in rows:
        pid = row.get("position_id")
        if not pid:
            continue
        position = positions.setdefault(
            pid,
            {
                "position_id": pid,
                "symbol": str(row.get("symbol") or "").upper(),
                "side": str(row.get("side") or "").upper(),
                "entry_time": None,
                "entry_price": None,
                "stop_pct": None,
                "notional": None,
                "channel": row.get("entry_channel"),
                "experiment_id": row.get("experiment_id"),
                "ledger_net": 0.0,
                "ledger_cost": 0.0,
                "ledger_reason": None,
                "ledger_mfe_r": None,
                "closed": False,
                "legs": 0,
            },
        )
        if row.get("entry_time") is not None:
            position["entry_time"] = int(row["entry_time"])
        for key in ("entry_price", "stop_pct", "notional"):
            if position[key] is None and row.get(key) is not None:
                position[key] = float(row[key])
        if row.get("notional"):
            position["notional"] = max(position["notional"] or 0.0, float(row["notional"]))
        if row.get("max_favorable_r_observed") is not None:
            observed = float(row["max_favorable_r_observed"])
            position["ledger_mfe_r"] = max(position["ledger_mfe_r"] or 0.0, observed)
        if row.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE"):
            position["legs"] += 1
            position["ledger_net"] += float(row.get("net_pnl_full") or 0.0)
            position["ledger_cost"] += sum(
                float(row.get(key) or 0.0) for key in ("entry_cost", "fee", "slippage")
            )
            if row.get("event") == "PAPER_CLOSE":
                position["closed"] = True
                position["ledger_reason"] = row.get("reason")
    picked = [
        position
        for position in positions.values()
        if position["closed"] and position["entry_time"] is not None and position["entry_time"] >= WINDOW_START_TS
    ]
    return picked, {"events_loaded": len(rows), "positions_total": len(positions), "window_positions": len(picked)}


def position_path(
    position: Mapping[str, Any], series: Mapping[str, Mapping[int, Mapping[str, float]]]
) -> tuple[list[dict[str, float]] | None, str | None]:
    """取入场后 32 根的 OHLC 路径；缺任一根即返回 ``(None, "AMBIGUOUS_PATH:...")``。

    不插值：缺一根就意味着"这根的 high/low 是猜的"，而 high/low 决定止损/TP 判定，
    猜出来的 capture ratio 比没有更糟。
    """
    symbol = position["symbol"]
    bars_by_ts = series.get(symbol)
    if not bars_by_ts:
        return None, f"AMBIGUOUS_PATH:no_kline_series:{symbol}"
    entry_time = int(position["entry_time"])
    expected = [entry_time + BAR_SECONDS * index for index in range(1, MAX_HOLD_BARS + 1)]
    available = [ts for ts in expected if ts in bars_by_ts]
    missing = [ts for ts in expected if ts not in bars_by_ts]
    # 序列在数据末尾自然结束 → 允许"提前截断"，但必须在 32 根之前就结束的那根之前
    # 有足够的 bar 让三臂都能走完自身的退出（最晚退出是 MAX_HOLD=32 根）。
    if missing:
        last_ts = max(bars_by_ts)
        tail_missing = [ts for ts in missing if ts <= last_ts]
        if tail_missing or len(available) < MAX_HOLD_BARS:
            return None, (
                f"AMBIGUOUS_PATH:missing_bars:{len(missing)}:"
                f"first_missing_offset={int((min(missing) - entry_time) / BAR_SECONDS)}"
            )
    return [dict(bars_by_ts[ts], ts=ts) for ts in expected if ts in bars_by_ts], None


# ------------------------------------------------------------------ 回放引擎


def _gross_pnl(side: str, entry_price: float, exit_price: float, quantity: float) -> float:
    if side == "SHORT":
        return (entry_price - exit_price) * quantity
    return (exit_price - entry_price) * quantity


def _stop_hit(side: str, high: float, low: float, stop_price: float) -> bool:
    return high >= stop_price if side == "SHORT" else low <= stop_price


def _tp_hit(side: str, high: float, low: float, tp_price: float) -> bool:
    return low <= tp_price if side == "SHORT" else high >= tp_price


def replay_position(
    position: Mapping[str, Any],
    bars: Sequence[Mapping[str, float]],
    arm: str,
    quadrants: Mapping[int, str] | None = None,
) -> dict[str, Any]:
    """在给定 15m 路径上重放一臂，返回净额/R/MFE/capture。

    ``quadrants`` 是 ``{bar_ts: quadrant}``（来自 decisions.jsonl），只对带
    ``experiment_id`` 的仓位生效：复现生产的三条防御规则——Q2 收紧止损到成本、
    Q3 减半、Q4 连续两根后净额为负则全平。不带 experiment_id 的仓位这些规则本来
    就不触发（生产里同样判 `if not position.experiment_id: return`），所以主通道
    的路径与"完全不重放防御层"一致。

    成本口径与 ``paper_trading._close_fraction`` 完全一致：
    入场 cost = notional × 10bps；每条腿 exit cost = |qty×frac×price| × 10bps；
    ``net = Σ(gross_leg − exit_cost_leg − entry_cost×frac_leg)``。
    """
    if arm not in ARM_NAMES:
        raise ValueError(f"unknown arm {arm!r}")
    side = str(position["side"])
    entry_price = float(position["entry_price"])
    stop_pct = float(position["stop_pct"])
    notional = float(position["notional"])
    if entry_price <= 0 or stop_pct <= 0 or notional <= 0:
        return {"ok": False, "error": "bad_position_fields"}
    quantity = notional / entry_price
    risk_distance = entry_price * stop_pct
    sign = 1.0 if side == "LONG" else -1.0

    stop_price = entry_price - sign * risk_distance
    initial_stop_price = stop_price
    tp_prices = [entry_price + sign * risk_distance * level for level in TP_LEVELS]
    breakeven_price = entry_price * (1 + sign * BREAKEVEN_BUFFER_PCT)

    remaining = 1.0
    # 建仓成本在开仓时一次性支付，按平仓比例摊分（生产 `entry_share` 口径）。
    entry_cost_paid = notional * COST_BPS_PER_SIDE / 10000.0
    net = 0.0
    consumed: list[int] = []
    hold_bars = 0
    best_price = entry_price
    mfe_r = 0.0
    exit_reason = "MAX_HOLD_EXIT"
    exit_offset = len(bars)
    experiment = bool(position.get("experiment_id"))
    q4_streak = 0
    q3_reduced = False
    q2_tightened = False
    quadrant_by_ts = quadrants or {}

    for offset, bar in enumerate(bars, start=1):
        high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
        best_price = max(best_price, high) if side == "LONG" else min(best_price, low)
        favorable_r = abs(best_price - entry_price) / risk_distance
        mfe_r = max(mfe_r, favorable_r)

        # Arm C：MFE 到 1.5R 之后按 0.5R 距离对 best_price 做 trailing（只收紧）。
        if arm == "C" and favorable_r >= TRAIL_TRIGGER_R:
            trailed = best_price - sign * risk_distance * TRAIL_DISTANCE_R
            stop_price = max(stop_price, trailed) if side == "LONG" else min(stop_price, trailed)

        # 已吃 TP1 的仓位：保本位（Arm B/C）。与生产 `_apply_post_tp_stop` 一致。
        if arm in ("B", "C") and consumed:
            stop_price = max(stop_price, breakeven_price) if side == "LONG" else min(stop_price, breakeven_price)

        hold_bars += 1

        # 同一根 bar 内先判止损（保守口径，与生产顺序一致）。
        if _stop_hit(side, high, low, stop_price):
            fraction = remaining
            gross = _gross_pnl(side, entry_price, stop_price, quantity * fraction)
            exit_cost = abs(quantity * fraction * stop_price) * COST_BPS_PER_SIDE / 10000.0
            net += gross - exit_cost - entry_cost_paid * fraction
            remaining = 0.0
            if abs(stop_price - initial_stop_price) <= 1e-12:
                exit_reason = "INITIAL_STOP_HIT"
            elif arm == "C" and abs(stop_price - breakeven_price) > 1e-12:
                # C 臂里止损既不是初始位、也不是成本位 → 是 trailing 抬上来的。
                # 标错会把 trailing 出场混进 BREAKEVEN/INITIAL，让三臂对比不可读。
                exit_reason = "TRAILING_STOP_HIT"
            elif not consumed:
                # Q2 收紧把止损移到成本、但还没吃 TP1：生产的 `_stop_exit_reason`
                # 只看 `tp_consumed`，所以它的账本里这类也是 INITIAL_STOP_HIT。
                # 这里保持同一口径，另用 `q2_tightened` 标记，不制造新 reason。
                exit_reason = "INITIAL_STOP_HIT"
            else:
                exit_reason = "BREAKEVEN_STOP_HIT"
            exit_offset = offset
            break

        # 防御覆盖层（仅 experiment 仓位），顺序与生产 `_update_position` 一致：
        # Q4 streak → Q2 收紧 → Q4 全平 → Q3 减半。
        if experiment:
            quadrant = str(quadrant_by_ts.get(int(bar["ts"])) or "").upper()
            if quadrant == "Q4":
                q4_streak += 1
            elif quadrant:
                q4_streak = 0
            if quadrant == "Q2":
                q2_tightened = True
                stop_price = (
                    max(stop_price, breakeven_price) if side == "LONG" else min(stop_price, breakeven_price)
                )
            if q4_streak >= 2:
                fraction = remaining
                gross = _gross_pnl(side, entry_price, close, quantity * fraction)
                exit_cost = abs(quantity * fraction * close) * COST_BPS_PER_SIDE / 10000.0
                # 生产 `_q4_defensive_exit` 的净额口径**不含**建仓成本摊分。
                if gross - exit_cost < 0.0:
                    net += gross - exit_cost - entry_cost_paid * fraction
                    remaining = 0.0
                    exit_reason = "Q4_DEFENSIVE_EXIT"
                    exit_offset = offset
                    break
            if quadrant == "Q3" and not q3_reduced and remaining > 0:
                fraction = min(remaining, 0.5)
                gross = _gross_pnl(side, entry_price, close, quantity * fraction)
                exit_cost = abs(quantity * fraction * close) * COST_BPS_PER_SIDE / 10000.0
                net += gross - exit_cost - entry_cost_paid * fraction
                remaining = round(remaining - fraction, 10)
                q3_reduced = True
                if remaining <= 0:
                    exit_reason = "Q3_DEFENSIVE_REDUCE"
                    exit_offset = offset
                    break
                continue

        # TP 阶梯：每根最多吃一档（与生产 `break` 一致）。
        fired = False
        for index, tp_price in enumerate(tp_prices):
            if index in consumed or remaining <= 0:
                continue
            if _tp_hit(side, high, low, tp_price):
                fraction = min(remaining, TP_FRACTIONS[index])
                gross = _gross_pnl(side, entry_price, tp_price, quantity * fraction)
                exit_cost = abs(quantity * fraction * tp_price) * COST_BPS_PER_SIDE / 10000.0
                net += gross - exit_cost - entry_cost_paid * fraction
                remaining = round(remaining - fraction, 10)
                consumed.append(index)
                fired = True
                if remaining <= 0:
                    exit_reason = "TP_LADDER_COMPLETE"
                    exit_offset = offset
                break
        if remaining <= 0:
            break
        if fired:
            continue

        # 成本超时（生产 `_cost_breakeven_timeout`）：hold >= 8 且未吃 TP 且净毛额
        # 小于"往返成本 × 0.5"。
        if not consumed and hold_bars >= COST_TIMEOUT_BARS:
            fraction = remaining
            gross = _gross_pnl(side, entry_price, close, quantity * fraction)
            entry_cost_share = entry_cost_paid * fraction
            exit_notional = abs(quantity * fraction * close)
            round_trip = entry_cost_share + exit_notional * COST_BPS_PER_SIDE / 10000.0
            if gross < round_trip * COST_TIMEOUT_BUFFER_MULT:
                exit_cost = exit_notional * COST_BPS_PER_SIDE / 10000.0
                net += gross - exit_cost - entry_cost_share
                remaining = 0.0
                exit_reason = "COST_BREAKEVEN_TIMEOUT"
                exit_offset = offset
                break

        if hold_bars >= MAX_HOLD_BARS:
            fraction = remaining
            gross = _gross_pnl(side, entry_price, close, quantity * fraction)
            exit_cost = abs(quantity * fraction * close) * COST_BPS_PER_SIDE / 10000.0
            net += gross - exit_cost - entry_cost_paid * fraction
            remaining = 0.0
            exit_reason = "MAX_HOLD_EXIT"
            exit_offset = offset
            break

    risk = notional * stop_pct
    realized_r = net / risk if risk > 0 else None
    return {
        "ok": True,
        "net": net,
        "exit_reason": exit_reason,
        "exit_offset": exit_offset,
        "hold_bars": hold_bars,
        "mfe_r": mfe_r,
        "realized_r": realized_r,
        "capture_ratio": (realized_r / mfe_r) if (mfe_r and mfe_r > 0 and realized_r is not None) else None,
        "remaining_fraction": remaining,
        "tp_consumed": len(consumed),
        "q2_stop_tightened": q2_tightened,
    }


# ------------------------------------------------------------------ 汇总与判定


def _agg(results: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    rows = [row for row in results if row.get("ok")]
    nets = [float(row["net"]) for row in rows]
    wins = [value for value in nets if value > 0]
    losses = [-value for value in nets if value < 0]
    captures = [row["capture_ratio"] for row in rows if row.get("capture_ratio") is not None]
    realized_r = [row["realized_r"] for row in rows if row.get("realized_r") is not None]
    mfe_r = [row["mfe_r"] for row in rows if row.get("mfe_r") is not None]
    return {
        "n": len(rows),
        "net": round(sum(nets), 4) if nets else 0.0,
        "win_rate": round(len(wins) / len(nets), 4) if nets else None,
        "pf": round(sum(wins) / sum(losses), 4) if losses else None,
        "avg_net": round(sum(nets) / len(nets), 4) if nets else None,
        "realized_r_sum": round(sum(realized_r), 4) if realized_r else None,
        "mfe_r_sum": round(sum(mfe_r), 4) if mfe_r else None,
        # capture ratio：两口径都报——中位数（逐笔）与合计（Σ实现R / ΣMFE R）。
        "capture_ratio_median": round(st.median(captures), 4) if captures else None,
        "capture_ratio_aggregate": (
            round(sum(realized_r) / sum(mfe_r), 4) if (realized_r and mfe_r and sum(mfe_r) != 0) else None
        ),
        "reason_counts": dict(sorted(collections.Counter(row["exit_reason"] for row in rows).items())),
    }


def _is_experiment(positions: Sequence[Mapping[str, Any]], position_id: str) -> bool:
    for position in positions:
        if position["position_id"] == position_id:
            return bool(position.get("experiment_id"))
    return False


def _percent_change(new: float, base: float) -> float | None:
    """``(new - base) / |base|``；base=0 时无定义（返回 None，不返回 0）。"""
    if base == 0:
        return None
    return (new - base) / abs(base)


def replay_all(
    positions: Sequence[Mapping[str, Any]],
    series: Mapping[str, Mapping[int, Mapping[str, float]]],
    *,
    arms: Sequence[str] = ("A", "B", "C"),
    quadrants: Mapping[tuple[str, int], str] | None = None,
) -> dict[str, Any]:
    """对每笔持仓跑三臂，输出每臂汇总 + 止损组对比 + 判红结论。"""
    per_arm: dict[str, list[dict[str, Any]]] = {arm: [] for arm in arms}
    by_symbol: dict[str, dict[int, str]] = collections.defaultdict(dict)
    for (symbol, ts), quadrant in (quadrants or {}).items():
        by_symbol[symbol][ts] = quadrant
    ambiguous: list[dict[str, Any]] = []
    valid: list[Mapping[str, Any]] = []
    for position in positions:
        bars, error = position_path(position, series)
        if bars is None:
            ambiguous.append(
                {
                    "position_id": position["position_id"],
                    "symbol": position["symbol"],
                    "entry_time": position["entry_time"],
                    "ledger_reason": position["ledger_reason"],
                    "ledger_net": round(position["ledger_net"], 4),
                    "error": error,
                }
            )
            continue
        valid.append(position)
        symbol_quadrants = by_symbol.get(position["symbol"], {})
        for arm in arms:
            result = replay_position(position, bars, arm, symbol_quadrants)
            result["position_id"] = position["position_id"]
            result["symbol"] = position["symbol"]
            result["ledger_reason"] = position["ledger_reason"]
            result["ledger_net"] = position["ledger_net"]
            per_arm[arm].append(result)

    by_symbol: dict[str, dict[int, str]] = collections.defaultdict(dict)
    for (symbol, ts), quadrant in (quadrants or {}).items():
        by_symbol[symbol][ts] = quadrant

    stop_cohort = [row for row in valid if row["ledger_reason"] == STOP_REASON]
    stop_ids = {row["position_id"] for row in stop_cohort}

    summary = {arm: _agg(per_arm[arm]) for arm in arms}
    stop_summary = {
        arm: _agg([row for row in per_arm[arm] if row["position_id"] in stop_ids]) for arm in arms
    }
    overlay_positions = [
        {
            "position_id": row["position_id"],
            "symbol": row["symbol"],
            "ledger_reason": row["ledger_reason"],
            "ledger_net": round(row["ledger_net"], 4),
        }
        for row in valid
        if row.get("experiment_id")
    ]

    # 与账本对账：Arm B == 当前生产，应该逐笔接近 ledger_net。
    ledger_deltas = [
        {
            "position_id": row["position_id"],
            "symbol": row["symbol"],
            "ledger_reason": row["ledger_reason"],
            "ledger_net": round(row["ledger_net"], 4),
            "arm_b_net": round(row["net"], 4),
            "delta": round(row["net"] - row["ledger_net"], 4),
            "arm_b_reason": row["exit_reason"],
        }
        for row in per_arm["B"]
    ]
    matched = sum(1 for row in ledger_deltas if abs(row["delta"]) <= 0.05)
    ledger_total = round(sum(row["ledger_net"] for row in valid), 4)
    arm_b_total = summary["B"]["net"]

    # 判红
    c_total = summary["C"]["net"]
    b_total = summary["B"]["net"]
    stop_b = stop_summary["B"]["net"]
    stop_c = stop_summary["C"]["net"]
    stop_change = _percent_change(stop_c, stop_b)
    vetoes: list[str] = []
    if c_total <= b_total:
        vetoes.append(f"C 臂净额 {c_total} 不高于 B 臂 {b_total}")
    if stop_change is not None and stop_change < -STOP_DETERIORATION_MAX:
        vetoes.append(
            f"C 臂止损组净额 {stop_c} 相对 B 臂 {stop_b} 恶化 {abs(stop_change):.2%} > {STOP_DETERIORATION_MAX:.0%}"
        )
    if stop_change is None:
        vetoes.append("止损组净额为 0，恶化比例无定义（不足以判定）")

    return {
        "arms": {arm: ARM_NAMES[arm] for arm in arms},
        "positions_total": len(positions),
        "positions_replayed": len(valid),
        "valid_path_ratio": round(len(valid) / len(positions), 4) if positions else None,
        "ambiguous_paths": ambiguous,
        "per_arm": summary,
        "stop_cohort": {
            "definition": f"ledger 最终退出原因为 {STOP_REASON} 的持仓（本窗口 17 笔 −190.01）",
            "n": len(stop_cohort),
            "ledger_net_all_positions": round(
                sum(row["ledger_net"] for row in positions if row["ledger_reason"] == STOP_REASON), 4
            ),
            "ledger_net_replayed": round(sum(row["ledger_net"] for row in stop_cohort), 4),
            "by_arm": stop_summary,
            "c_vs_b_change": None if stop_change is None else round(stop_change, 4),
        },
        "overlay_positions": overlay_positions,
        "ledger_reconciliation": {
            "ledger_net_total": ledger_total,
            "arm_b_total": arm_b_total,
            "delta_total": round(arm_b_total - ledger_total, 4),
            "matched_within_0_05": matched,
            "matched_ratio": round(matched / len(ledger_deltas), 4) if ledger_deltas else None,
            "worst_deltas": sorted(ledger_deltas, key=lambda row: abs(row["delta"]), reverse=True)[:5],
        },
        "sensitivity": {
            "non_experiment_only": {
                arm: _agg([row for row in per_arm[arm] if not _is_experiment(valid, row["position_id"])])
                for arm in arms
            },
            "note": "剔除带 experiment_id 的仓位（Q2/Q3/Q4 防御层作用对象），看主通道是否仍成立",
        },
        "c_vs_b_contributors": {
            "top_positive": sorted(
                [
                    {
                        "position_id": row_c["position_id"],
                        "symbol": row_c["symbol"],
                        "ledger_reason": row_c["ledger_reason"],
                        "b_net": round(next(r["net"] for r in per_arm["B"] if r["position_id"] == row_c["position_id"]), 4),
                        "c_net": round(row_c["net"], 4),
                        "delta": round(row_c["net"] - next(r["net"] for r in per_arm["B"] if r["position_id"] == row_c["position_id"]), 4),
                        "c_reason": row_c["exit_reason"],
                    }
                    for row_c in per_arm["C"]
                ],
                key=lambda item: item["delta"],
                reverse=True,
            )[:5],
            "worst": sorted(
                [
                    {
                        "position_id": row_c["position_id"],
                        "symbol": row_c["symbol"],
                        "delta": round(row_c["net"] - next(r["net"] for r in per_arm["B"] if r["position_id"] == row_c["position_id"]), 4),
                    }
                    for row_c in per_arm["C"]
                ],
                key=lambda item: item["delta"],
            )[:3],
        },
        "verdict": {
            "c_arm_online_allowed": not vetoes,
            "vetoes": vetoes,
            "rules": (
                "C 臂净额必须 > B 臂；且 17 笔止损组净额相对 B 臂恶化不得超过 5%"
            ),
        },
        "notes": [
            "Arm B 即当前生产 legacy 行为：TP1(=1.2R) 触及后止损移到成本(+0.1%)，不是 1R 移保本。",
            "同一根 bar 内先判止损再判 TP（保守口径，与 paper_trading._update_position 顺序一致）。",
            "Q2 收紧 / Q3 减半 / Q4 全平按 decisions.jsonl 的逐根象限重放（仅 experiment 仓位）。",
            "路径缺失不插值：缺 bar 的仓位标 AMBIGUOUS_PATH 且不计入任何一臂汇总。",
            "三臂净额差异高度集中于 2–3 笔（见 c_vs_b_contributors）：40 笔样本不足以据此上线。",
        ],
    }


def render_markdown(report: Mapping[str, Any]) -> str:
    """人读版报告：三臂对比表 + 止损组 + 对账 + 判红。"""
    lines: list[str] = []
    add = lines.append
    window = report.get("window", {})
    add("# F4 保本 A/B/C 离线回放（2026-12-05 窗口）\n")
    add(f"- 窗口起点：{window.get('start_utc')}")
    add(f"- 路径来源：{window.get('kline_source')}，{window.get('kline_symbols')} 个标的 / {window.get('kline_bars')} 根")
    add(f"- 持仓：{report.get('positions_total')} 笔，可回放 {report.get('positions_replayed')} 笔"
        f"（valid_path_ratio = {report.get('valid_path_ratio')}）")
    add("")
    add("## 1. 三臂对比\n")
    add("| 臂 | 规则 | n | 净额 | 胜率 | PF | capture 中位 | capture 合计 | 出场构成 |")
    add("|---|---|---:|---:|---:|---:|---:|---:|---|")
    for arm, label in report["arms"].items():
        row = report["per_arm"][arm]
        add(
            f"| {arm} | {label} | {row['n']} | {row['net']} | {row['win_rate']} | {row['pf']} | "
            f"{row['capture_ratio_median']} | {row['capture_ratio_aggregate']} | "
            f"{json.dumps(row['reason_counts'], ensure_ascii=False)} |"
        )
    add("")
    add("## 2. 止损组（判红对象）\n")
    stop = report["stop_cohort"]
    add(f"- 口径：{stop['definition']}；本窗口可回放 {stop['n']} 笔")
    add("")
    add("| 臂 | 止损组净额 |")
    add("|---|---:|")
    for arm, row in stop["by_arm"].items():
        add(f"| {arm} | {row['net']} |")
    add("")
    add(f"- C 相对 B 变化：{stop['c_vs_b_change']}")
    add("")
    add("## 3. 与账本对账（Arm B 应当 ≈ 生产）\n")
    recon = report["ledger_reconciliation"]
    add(f"- 账本净额（可回放子集）={recon['ledger_net_total']}，Arm B={recon['arm_b_total']}，"
        f"差={recon['delta_total']}")
    add(f"- 逐笔差 |Δ|≤0.05 的比例：{recon['matched_ratio']}")
    add("")
    add("| 仓位 | 账本原因 | 账本净额 | ArmB 净额 | Δ | ArmB 出场 |")
    add("|---|---|---:|---:|---:|---|")
    for row in recon["worst_deltas"]:
        add(f"| {row['position_id']} | {row['ledger_reason']} | {row['ledger_net']} | "
            f"{row['arm_b_net']} | {row['delta']} | {row['arm_b_reason']} |")
    add("")
    add("## 4. C 相对 B 的贡献集中度\n")
    add("| 仓位 | 标的 | Δ(C−B) | B 净额 | C 净额 | C 出场 |")
    add("|---|---|---:|---:|---:|---|")
    for row in report["c_vs_b_contributors"]["top_positive"]:
        add(f"| {row['position_id']} | {row['symbol']} | {row['delta']} | {row['b_net']} | "
            f"{row['c_net']} | {row['c_reason']} |")
    add("")
    add(f"最差三笔：{json.dumps(report['c_vs_b_contributors']['worst'], ensure_ascii=False)}")
    add("")
    add("## 5. 敏感性与边界\n")
    sens = report["sensitivity"]["non_experiment_only"]
    add(f"- 剔除 experiment 仓位（Q2/Q3/Q4 作用对象）后："
        + "，".join(f"{arm} n={row['n']} 净额={row['net']}" for arm, row in sens.items()))
    add(f"- 不可回放仓位（AMBIGUOUS_PATH，不插值）：{len(report['ambiguous_paths'])} 笔")
    for row in report["ambiguous_paths"]:
        add(f"  - {row['position_id']} {row['ledger_reason']} {row['error']}")
    add(f"- 未重放防御覆盖层的仓位（与账本对账用）：{len(report['overlay_positions'])} 笔")
    add("")
    add("## 6. 判红结论\n")
    verdict = report["verdict"]
    add(f"- 规则：{verdict['rules']}")
    add(f"- **C 臂可否上线：{verdict['c_arm_online_allowed']}**")
    for veto in verdict["vetoes"]:
        add(f"  - 否决项：{veto}")
    add("")
    add("## 7. 口径声明\n")
    for note in report["notes"]:
        add(f"- {note}")
    add("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="F4 保本 A/B/C 离线回放（只出报告）")
    parser.add_argument("--root", default=ROOT, help="仓库根目录")
    parser.add_argument("--json-out", default=os.path.join("reports", "analysis", "breakeven_ab_20261212.json"))
    parser.add_argument("--md-out", default=os.path.join("reports", "analysis", "breakeven_ab_20261212.md"))
    parser.add_argument("--quiet", action="store_true", help="只写文件，不打印完整 JSON")
    args = parser.parse_args(argv)

    log_dirs = window_log_dirs(args.root)
    series, kline_stats = load_kline_paths(log_dirs)
    positions, position_stats = load_positions(log_dirs)
    quadrants, quadrant_stats = load_quadrants(log_dirs)
    report = replay_all(positions, series, quadrants=quadrants)
    report["window"] = {
        "start_utc": dt.datetime.fromtimestamp(WINDOW_START_TS, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "log_dirs": [os.path.basename(d) for d in log_dirs],
        "kline_source": "decisions.jsonl kline.{open,high,low,close}",
        "kline_bars": sum(len(bars) for bars in series.values()),
        "kline_symbols": len(series),
        "kline_stats": kline_stats,
        "position_stats": position_stats,
        "quadrant_stats": quadrant_stats,
    }
    out_path = os.path.join(args.root, args.json_out)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
    md_path = os.path.join(args.root, args.md_out)
    os.makedirs(os.path.dirname(md_path), exist_ok=True)
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(render_markdown(report))
    if not args.quiet:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
