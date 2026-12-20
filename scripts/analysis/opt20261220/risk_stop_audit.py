"""止损/风险三拆与路径区间口径（任务书 §5）。"""
from __future__ import annotations

import math
import statistics as st
from typing import Any, Mapping, Sequence

try:
    from .common import f
except ImportError:
    from common import f  # type: ignore[no-redef]


def _dist(xs: Sequence[float]) -> dict[str, Any]:
    vals = [float(x) for x in xs if x is not None]
    if not vals:
        return {}
    s = sorted(vals)
    return {
        "n": len(s),
        "mean": f(st.mean(s), 4),
        "median": f(st.median(s), 4),
        "min": f(s[0], 4),
        "max": f(s[-1], 4),
        "p10": f(s[int(0.10 * (len(s) - 1))], 4),
        "p90": f(s[int(0.90 * (len(s) - 1))], 4),
    }


def fill_vs_stop_r(position: Mapping[str, Any]) -> float | None:
    """成交价相对止损价的偏差（R 单位，正=不利方向滑出，负=优于止损价）。

    只描述实际成交价 vs 止损价，**不包含**成本。
    """
    exit_price = position.get("exit_price")
    stop_price = position.get("stop_price")
    entry_price = position.get("entry_price")
    stop_pct = position.get("stop_pct")
    if None in (exit_price, stop_price, entry_price, stop_pct) or not entry_price or not stop_pct:
        return None
    risk_price = abs(float(entry_price) * float(stop_pct))
    if risk_price <= 0:
        return None
    sign = 1.0 if str(position.get("side")).upper() == "LONG" else -1.0
    return sign * (float(stop_price) - float(exit_price)) / risk_price


def path_metrics(position: Mapping[str, Any], series: Sequence[tuple[int, float]]) -> dict[str, Any]:
    """用 15m 收盘价重建路径：实际在场区间与出场后反事实区间严格分开。"""
    entry = position.get("entry_time")
    exit_ts = position.get("final_ts")
    entry_price = position.get("entry_price")
    stop_pct = position.get("stop_pct")
    if not series or not entry or not entry_price or not stop_pct:
        return {"path_status": "NOT_RUN"}
    sign = 1.0 if str(position.get("side")).upper() == "LONG" else -1.0
    horizon = int(entry) + 8 * 3600

    def r_of(close: float) -> float:
        return sign * (float(close) - float(entry_price)) / float(entry_price) / float(stop_pct)

    in_pos: list[tuple[int, float]] = []
    after: list[tuple[int, float]] = []
    for ts, close in series:
        if ts <= int(entry):
            continue
        if ts > horizon and (exit_ts is None or ts > int(exit_ts)):
            continue
        r = r_of(close)
        if exit_ts is not None and ts <= int(exit_ts):
            in_pos.append((ts, r))
        else:
            after.append((ts, r))
    t_points: dict[str, Any] = {}
    close_map = {int(t): float(c) for t, c in series}
    for hours in (2, 4, 8):
        target = int(entry) + hours * 3600
        cand = [t for t in close_map if int(entry) < t <= target]
        if not cand:
            t_points[f"t{hours}h"] = {"r": None, "counterfactual": None}
            continue
        ts_best = max(cand)
        t_points[f"t{hours}h"] = {
            "r": f(r_of(close_map[ts_best]), 4),
            "bar_ts": ts_best,
            "counterfactual": bool(exit_ts is not None and int(exit_ts) < target),
            "anchored_at": "entry_time",
        }
    return {
        "path_status": "VERIFIED_15M_CLOSE",
        "intrabar_status": "UNVERIFIED_INTRABAR",
        "mfe_in_position": f(max((r for _, r in in_pos), default=None), 4) if in_pos else None,
        "mae_in_position": f(min((r for _, r in in_pos), default=None), 4) if in_pos else None,
        "mfe_counterfactual_after_exit": f(max((r for _, r in after), default=None), 4) if after else None,
        "mae_counterfactual_after_exit": f(min((r for _, r in after), default=None), 4) if after else None,
        "mfe_counterfactual_entry_to_8h": f(
            max((r for _, r in in_pos + after), default=None), 4
        ) if (in_pos or after) else None,
        "mae_counterfactual_entry_to_8h": f(
            min((r for _, r in in_pos + after), default=None), 4
        ) if (in_pos or after) else None,
        **t_points,
    }


def build_risk_stop_audit(
    positions: Sequence[Mapping[str, Any]],
    price_series: Mapping[str, Sequence[tuple[int, float]]] | None = None,
) -> dict[str, Any]:
    series_map = price_series or {}
    stops = [p for p in positions if p.get("final_reason") == "INITIAL_STOP_HIT"]
    rows = []
    for p in positions:
        risk = float((p.get("notional") or 0) * (p.get("stop_pct") or 0))
        gross = float(p.get("gross", 0.0))
        net = float(p.get("net_full", 0.0))
        fees = float(p.get("fees", 0.0))
        row = {
            "position_id": p.get("position_id"),
            "symbol": p.get("symbol"),
            "side": p.get("side"),
            "channel": p.get("channel"),
            "leverage": p.get("leverage"),
            "reason": p.get("final_reason"),
            "entry_price": p.get("entry_price"),
            "exit_price": p.get("exit_price"),
            "stop_price": p.get("stop_price"),
            "price_equals_stop": (
                p.get("exit_price") is not None
                and p.get("stop_price") is not None
                and abs(float(p["exit_price"]) - float(p["stop_price"])) <= 1e-9
            ),
            "notional": f(p.get("notional"), 2),
            "stop_pct": p.get("stop_pct"),
            "risk_usdt": f(risk, 4),
            "gross_pnl": f(gross, 4),
            "fees": f(fees, 4),
            "net_pnl_full": f(net, 4),
            "fill_vs_stop": f(fill_vs_stop_r(p), 6) if p.get("exit_price") is not None else None,
            "cost_over_risk": f(fees / risk, 4) if risk > 0 else None,
            "gross_r": f(gross / risk, 4) if risk > 0 else None,
            "net_r": f(net / risk, 4) if risk > 0 else None,
            "path_mae": None,
            "path": path_metrics(p, series_map.get(str(p.get("symbol")), [])) if series_map else None,
        }
        if row["path"] and row["path"].get("mae_in_position") is not None:
            row["path_mae"] = row["path"]["mae_in_position"]
        rows.append(row)

    stop_rows = [r for r in rows if r["reason"] == "INITIAL_STOP_HIT"]
    high_lev = [r for r in stop_rows if (r["leverage"] or 0) >= 3]
    one_x = [r for r in stop_rows if (r["leverage"] or 0) == 1]
    price_eq_stop = sum(1 for r in stop_rows if r["price_equals_stop"])
    high_lev_gross_ok = all(
        abs((r["gross_r"] or 0.0) + 1.0) <= 0.001 for r in high_lev
    ) if high_lev else False
    # 旧的混合指标：保留数值但明确标注不是执行滑点
    legacy_mixed = [(r["net_r"] or 0.0) + 1.0 for r in stop_rows]
    return {
        "status": "PASS" if (len(stop_rows) == 16 and price_eq_stop == 16 and high_lev_gross_ok) else "FAIL",
        "reason_code": "STOP_SPLIT_OK" if (len(stop_rows) == 16 and price_eq_stop == 16 and high_lev_gross_ok) else "STOP_SPLIT_MISMATCH",
        "n_positions": len(rows),
        "n_stops": len(stop_rows),
        "stop_price_equals_fill_count": price_eq_stop,
        "stop_price_equals_fill_all": price_eq_stop == len(stop_rows) and bool(stop_rows),
        "fill_vs_stop_distribution": _dist([r["fill_vs_stop"] for r in stop_rows]),
        "stop_groups": {
            "high_leverage_3_4x": {
                "n": len(high_lev),
                "gross_sum": f(sum(float(p.get("gross", 0.0)) for p in stops if (p.get("leverage") or 0) >= 3), 4),
                "net_sum": f(sum(float(p.get("net_full", 0.0)) for p in stops if (p.get("leverage") or 0) >= 3), 4),
                "cost_sum": f(sum(float(p.get("fees", 0.0)) for p in stops if (p.get("leverage") or 0) >= 3), 4),
                "gross_r_all_within_tol": high_lev_gross_ok,
                "cost_over_risk": _dist([r["cost_over_risk"] for r in high_lev]),
                "net_r": _dist([r["net_r"] for r in high_lev]),
            },
            "one_x_q1": {
                "n": len(one_x),
                "gross_sum": f(sum(float(p.get("gross", 0.0)) for p in stops if (p.get("leverage") or 0) == 1), 4),
                "net_sum": f(sum(float(p.get("net_full", 0.0)) for p in stops if (p.get("leverage") or 0) == 1), 4),
                "cost_sum": f(sum(float(p.get("fees", 0.0)) for p in stops if (p.get("leverage") or 0) == 1), 4),
                "risk_usdt": _dist([r["risk_usdt"] for r in one_x]),
                "cost_over_risk": _dist([r["cost_over_risk"] for r in one_x]),
                "cost_over_risk_min": f(min((r["cost_over_risk"] for r in one_x if r["cost_over_risk"] is not None), default=None), 4),
                "cost_over_risk_max": f(max((r["cost_over_risk"] for r in one_x if r["cost_over_risk"] is not None), default=None), 4),
                "net_r": _dist([r["net_r"] for r in one_x]),
            },
        },
        "legacy_stop_slippage_r": {
            "values_distribution": _dist(legacy_mixed),
            "interpretation": "NOT_EXECUTION_SLIPPAGE",
            "note": "旧 cuts.stop_slippage_r（中位 0.43R）是 6 笔 3-4x 与 10 笔 1x 小分母的混合，禁止解读为平均滑出 0.43R",
        },
        "path_mae_distribution": _dist([r["path_mae"] for r in stop_rows if r["path_mae"] is not None]),
        "path_mae_reached_1r": sum(1 for r in stop_rows if (r["path_mae"] or 0.0) <= -1.0),
        "path_mae_entry_to_8h_reached_1r": sum(
            1 for r in stop_rows
            if r.get("path") and (r["path"].get("mae_counterfactual_entry_to_8h") or 0.0) <= -1.0
        ),
        "path_mae_definition": "in-position 15m close (exit 后价格不计入实际持仓 MAE)；entry_to_8h 为反事实口径",
        "cross_leverage_r_comparability": "NOT_COMPARABLE_WITHOUT_RISK_NORMALIZATION",
        "rows": rows,
    }
