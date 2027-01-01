"""Task 4 §8.1/§8.2/§8.3 统一绩效指标、聚类 bootstrap、MDE、fold 与脆弱性诊断、Holm 校正。

纯 Python 标准库，无任何网络/随机全局状态副作用。所有指标均可从 trades CSV 行独立重算并精确一致
（浮点比较容差 < 1e-9）。`metrics=None` 语义由调用方对 NOT_EVALUATED / NOT_RUN 处理；本模块对空交易列表
返回 `n_positions=0` 且统计量为 `None`（绝不把缺失统计量写成 0）。
"""
from __future__ import annotations

import datetime as dt
import math
import random
import statistics
from collections import defaultdict
from typing import Any, Mapping, Sequence

UTC = dt.timezone.utc
EQUITY0_DEFAULT = 10000.0
MDE_FORMULA_TEXT = "(1.959963984540054 + 0.8416212335729143) * statistics.stdev(cluster_bootstrap_replicate_means)"


def _f(v: Any) -> float | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _i(v: Any) -> int | None:
    x = _f(v)
    return int(x) if x is not None else None


def quantile_linear(values: Sequence[float], q: float) -> float | None:
    raw = list(values)
    for v in raw:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise ValueError(f"quantile_linear requires finite numeric values, got {v!r}")
    xs = sorted(float(v) for v in raw)
    if not xs:
        return None
    if isinstance(q, bool) or not math.isfinite(float(q)) or not (0.0 <= float(q) <= 1.0):
        raise ValueError(f"q out of [0,1]: {q}")
    if len(xs) == 1:
        return xs[0]
    pos = float(q) * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(xs) - 1)
    return float(xs[lo] + (xs[hi] - xs[lo]) * (pos - lo))


def utc_day_str(ts: float | int) -> str:
    return dt.datetime.fromtimestamp(int(ts), tz=UTC).strftime("%Y-%m-%d")


def month_str(ts: float | int) -> str:
    return dt.datetime.fromtimestamp(int(ts), tz=UTC).strftime("%Y-%m")


def iso_week_str(ts: float | int) -> str:
    iso = dt.datetime.fromtimestamp(int(ts), tz=UTC).isocalendar()
    return f"{iso[0]}-W{int(iso[1]):02d}"


def cluster_bootstrap_mean_ci(
    cluster_sums: Mapping[str, float],
    cluster_counts: Mapping[str, int],
    n_boot: int = 500,
    seed: int = 20270101,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """对簇有放回重采样 ``n_boot`` 次（每次抽 ``n_clusters`` 个簇，含簇内全部持仓）。

    每次重采样均值精确等于 ``sum(抽中簇的 net_sum) / sum(抽中簇的 n)``（无需展开持仓列表，精确且快速）。
    双侧 bootstrap p = ``min(1.0, (2*min(c_le0, c_ge0) + 1)/(n_boot + 1))``。
    """
    keys = sorted(cluster_sums.keys())
    k = len(keys)
    if k == 0 or n_boot <= 0:
        return {
            "ci_low": None, "ci_high": None, "se": None, "mde": None,
            "boot_means_count": 0, "p_two_sided": None,
        }
    rng = random.Random(int(seed))
    means: list[float] = []
    sums_list = [float(cluster_sums[key]) for key in keys]
    cnts_list = [int(cluster_counts[key]) for key in keys]
    for _ in range(int(n_boot)):
        s_tot = 0.0
        n_tot = 0
        for _j in range(k):
            idx = rng.randrange(k)
            s_tot += sums_list[idx]
            n_tot += cnts_list[idx]
        if n_tot > 0:
            means.append(s_tot / n_tot)
    if not means:
        return {"ci_low": None, "ci_high": None, "se": None, "mde": None, "boot_means_count": 0, "p_two_sided": None}
    lo = quantile_linear(means, alpha / 2.0)
    hi = quantile_linear(means, 1.0 - alpha / 2.0)
    se = statistics.stdev(means) if len(means) >= 2 else None
    z_a = 1.959963984540054
    z_p = 0.8416212335729143
    mde = (z_a + z_p) * se if se is not None else None
    c_le0 = sum(1 for m in means if m <= 0.0)
    c_ge0 = sum(1 for m in means if m >= 0.0)
    p_two = min(1.0, (2 * min(c_le0, c_ge0) + 1) / (len(means) + 1))
    return {
        "ci_low": lo, "ci_high": hi, "se": se, "mde": mde,
        "boot_means_count": len(means), "p_two_sided": p_two,
    }


def _group_rows_by_position(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        pid = str(r.get("position_id", ""))
        groups[pid].append(r)
    positions = []
    for pid in sorted(groups):
        g = groups[pid]
        # net_pnl_full 缺失/非有限绝不静默当 0：抛 ValueError 暴露数据缺口（canonical CSV 实测 0 缺失）
        nets = []
        for r in g:
            nv = _f(r.get("net_pnl_full"))
            if nv is None:
                raise ValueError(f"missing or non-finite net_pnl_full for position_id={pid}: {r.get('net_pnl_full')!r}")
            nets.append(nv)
        net = sum(nets)
        # 多行同一 position_id（如分腿出场合并行）时 initial_risk_usdt 按行求和、margin_usdt 取首行（避免保证金重复累加）；
        # canonical 每个 position_id 恰 1 行，求和与取首行均等价于该行原值，行为不变。
        risk_vals_pre = [_f(r.get("initial_risk_usdt")) for r in g]
        gross_vals = [_f(r.get("gross_pnl")) for r in g]
        fees_vals = [_f(r.get("fees_total")) for r in g]
        slip_vals = [_f(r.get("slippage_cost_total")) for r in g]
        f_vals = [_f(r.get("funding_cashflow")) for r in g]
        co_vals = [_f(r.get("close_only_net_pnl")) for r in g]
        entries = [v for v in (_i(r.get("entry_time")) for r in g) if v is not None]
        exits = [v for v in (_i(r.get("exit_time")) for r in g) if v is not None]
        entry_t = min(entries) if entries else 0
        exit_t = max(exits) if exits else entry_t
        symbol = str(g[0].get("symbol") or "UNKNOWN")
        risk_vals = risk_vals_pre
        init_risk = sum(v for v in risk_vals if v is not None) if any(v is not None for v in risk_vals) else None
        mfe_vals = [v for v in (_f(r.get("mfe")) for r in g) if v is not None]
        mae_vals = [v for v in (_f(r.get("mae")) for r in g) if v is not None]
        turn_vals = [v for v in (_f(r.get("turnover_usdt")) for r in g) if v is not None]
        margins = [_f(r.get("margin_usdt")) for r in g]
        margin = margins[0] if margins and margins[0] is not None else (sum(v for v in margins if v is not None) if any(v is not None for v in margins) else 0.0)
        fstat = str(g[0].get("funding_status") or "UNKNOWN")
        touched = 1 if any(str(r.get("touched_tp")) in ("1", "1.0", "True") for r in g) else 0
        positions.append({
            "position_id": pid,
            "net": net,
            "net_missing": False,
            "gross": sum(v for v in gross_vals if v is not None) if any(v is not None for v in gross_vals) else None,
            "fees": sum(v for v in fees_vals if v is not None) if any(v is not None for v in fees_vals) else None,
            "slippage": sum(v for v in slip_vals if v is not None) if any(v is not None for v in slip_vals) else None,
            "funding": sum(v for v in f_vals if v is not None) if any(v is not None for v in f_vals) else None,
            "funding_any_measured": any(v is not None for v in f_vals),
            "funding_status": fstat,
            "close_only_net": sum(v for v in co_vals if v is not None) if all(v is not None for v in co_vals) and co_vals else None,
            "entry_time": entry_t,
            "exit_time": exit_t,
            "symbol": symbol,
            "utc_day": str(g[0].get("utc_day") or utc_day_str(entry_t)),
            "month": month_str(entry_t),
            "cluster_id": str(g[0].get("cluster_id") or f"{symbol}|{utc_day_str(entry_t)}"),
            "market_cluster_id": str(g[0].get("market_cluster_id") or utc_day_str(entry_t)),
            "initial_risk_usdt": init_risk,
            "mfe": max(mfe_vals) if mfe_vals else None,
            "mae": max(mae_vals) if mae_vals else None,
            "turnover": sum(turn_vals) if turn_vals else 0.0,
            "margin_usdt": float(margin or 0.0),
            "touched_tp": touched,
        })
    return positions


def _capital_usage(positions: Sequence[Mapping[str, Any]], equity0: float) -> dict[str, Any]:
    if not positions:
        return {"capital_usage_mean_margin_ratio": None, "capital_usage_peak_margin_ratio": None, "peak_concurrent_positions": 0}
    events: list[tuple[int, int, float]] = []
    for p in positions:
        e = int(p["entry_time"])
        x = max(int(p["exit_time"]), e + 1)
        m = float(p["margin_usdt"])
        # half-open [entry, exit): exits (delta negative) processed before entries at same timestamp
        events.append((e, 1, m))
        events.append((x, -1, m))
    events.sort(key=lambda ev: (ev[0], 0 if ev[1] == -1 else 1))
    t0 = min(e for e, _, _ in events)
    t1 = max(e for e, _, _ in events)
    cur_m = 0.0
    cur_n = 0
    peak_m = 0.0
    peak_n = 0
    area = 0.0
    by_t: dict[int, list[tuple[int, float]]] = defaultdict(list)
    for e, kind, m in events:
        by_t[e].append((kind, m))
    cur_m = 0.0
    cur_n = 0
    prev_t = min(by_t)
    for t in sorted(by_t):
        if t > prev_t:
            area += cur_m * (t - prev_t)
            prev_t = t
        for kind, m in sorted(by_t[t], key=lambda kv: 0 if kv[0] == -1 else 1):
            cur_m += m if kind == 1 else -m
            cur_n += 1 if kind == 1 else -1
        cur_m = max(0.0, cur_m)
        peak_m = max(peak_m, cur_m)
        peak_n = max(peak_n, cur_n)
    span = (t1 - t0) if t1 > t0 else 0
    mean_m = (area / span) if span > 0 else 0.0
    return {
        "capital_usage_mean_margin_ratio": (mean_m / equity0) if equity0 else None,
        "capital_usage_peak_margin_ratio": (peak_m / equity0) if equity0 else None,
        "peak_concurrent_positions": peak_n,
    }


def compute_metrics_from_csv_rows(
    rows: Sequence[Mapping[str, Any]],
    n_boot: int = 500,
    seed: int = 20270101,
    min_n_blocks_reference: int = 10,
    mde_max_reference: float = 1.4048,
    initial_equity: float = EQUITY0_DEFAULT,
) -> dict[str, Any]:
    """按 ``position_id`` 聚合行（同 position 多行 sum `net_pnl_full`、min entry / max exit）并计算 §8.1/§8.2 指标。"""
    positions = _group_rows_by_position(rows)
    n = len(positions)
    empty_base: dict[str, Any] = {
        "n_positions": n,
        "expectancy": None, "net_mean": None, "net_sum": None, "net_pnl_full_sum": None,
        "median_trade": None, "win_rate": None, "payoff": None, "profit_factor": None,
        "gross_pnl_sum": None, "fees_sum": None, "slippage_cost_sum": None,
        "funding_overlay_sum": None, "close_only_net_pnl_sum": None,
        "r_mean": None, "r_median": None, "r_multiple_mean": None, "r_multiple_median": None,
        "max_drawdown": None, "max_drawdown_pct": None,
        "max_drawdown_curve_definition": "CLOSED_POSITION_CUMULATIVE_NET_ORDERED_BY_EXIT_TIME",
        "left_tail_5pct": None, "cvar_5pct": None,
        "turnover_usdt": sum(p["turnover"] for p in positions),
        "turnover_x_initial_equity": (sum(p["turnover"] for p in positions) / initial_equity) if initial_equity else None,
        "top1_profit_share": None, "top3_profit_share": None, "top5_profit_share": None,
        "top1_share_of_net_sum": None, "top3_share_of_net_sum": None, "top5_share_of_net_sum": None,
        "largest_loss_share": None, "gini_of_positive_profits": None, "gini_net_pnl": None,
        "largest_winning_cluster_share": None,
        "by_symbol_net": {}, "by_utc_day_net": {}, "by_month_net": {},
        "mfe_mean": None, "mfe_median": None, "mae_mean": None, "mae_median": None,
        "ever_in_profit_share": None, "mfe_ge_1r_share": None, "touched_tp_share": None,
        "cost_to_turnover_ratio": None, "cost_to_initial_risk_ratio": None,
        "cluster_n": 0, "market_day_cluster_n": 0,
        "cluster_size_min": None, "cluster_size_mean": None, "cluster_size_max": None,
        "cluster_kish_n_eff": None, "kish_n_eff": None,
        "cluster_bootstrap_ci_low": None, "cluster_bootstrap_ci_high": None,
        "ci_low": None, "ci_high": None,
        "market_day_bootstrap_ci_low": None, "market_day_bootstrap_ci_high": None,
        "cluster_se": None, "mde": None, "mde_formula": MDE_FORMULA_TEXT, "n_blocks": 0,
        "power_reference_status": "UNDERPOWERED", "power_reference_detail_label": "UNDER_POWERED_CLUSTER_OR_MDE_REFERENCE_NOT_MET", "underpowered_by_cluster_n": True, "underpowered_by_mde": None,
        "p_raw": None, "p_two_sided_cluster_bootstrap": None,
        "funding_status_counts": {},
        "funding_measured_positions_n": 0, "funding_none_positions_n": 0,
    }
    fcounts: dict[str, int] = defaultdict(int)
    for p in positions:
        fcounts[p["funding_status"]] += 1
    empty_base["funding_status_counts"] = dict(sorted(fcounts.items()))
    empty_base["funding_measured_positions_n"] = sum(1 for p in positions if p["funding_any_measured"])
    empty_base["funding_none_positions_n"] = sum(1 for p in positions if not p["funding_any_measured"])
    if n == 0:
        return empty_base

    nets = [p["net"] for p in positions]
    pos_nets = [x for x in nets if x > 0]
    neg_nets = [x for x in nets if x < 0]
    net_sum = sum(nets)
    exp = net_sum / n
    med = quantile_linear(nets, 0.5)
    win_rate = sum(1 for x in nets if x > 0) / n
    payoff = (sum(pos_nets) / len(pos_nets)) / abs(sum(neg_nets) / len(neg_nets)) if (pos_nets and neg_nets) else None
    pf = (sum(pos_nets) / abs(sum(neg_nets))) if (neg_nets and abs(sum(neg_nets)) > 0) else None

    ordered = sorted(positions, key=lambda p: (int(p["exit_time"]), p["position_id"]))
    eq = float(initial_equity)
    peak = eq
    max_dd = 0.0
    max_dd_pct = 0.0
    for p in ordered:
        eq += p["net"]
        peak = max(peak, eq)
        dd = peak - eq
        if dd > max_dd:
            max_dd = dd
            max_dd_pct = (dd / peak) if peak > 0 else 0.0

    lt5 = quantile_linear(nets, 0.05)
    cvar5 = (sum(x for x in nets if lt5 is not None and x <= lt5) / sum(1 for x in nets if lt5 is not None and x <= lt5)) if lt5 is not None else None
    turnover = sum(p["turnover"] for p in positions)
    gross_sum = sum(p["gross"] for p in positions if p["gross"] is not None) if any(p["gross"] is not None for p in positions) else None
    fees_sum = sum(p["fees"] for p in positions if p["fees"] is not None) if any(p["fees"] is not None for p in positions) else None
    slip_sum = sum(p["slippage"] for p in positions if p["slippage"] is not None) if any(p["slippage"] is not None for p in positions) else None
    fund_sum = sum(p["funding"] for p in positions if p["funding"] is not None) if any(p["funding_any_measured"] for p in positions) else None
    co_sum = sum(p["close_only_net"] for p in positions) if all(p["close_only_net"] is not None for p in positions) else None
    r_vals = [(p["net"] / p["initial_risk_usdt"]) for p in positions if p["initial_risk_usdt"] and p["initial_risk_usdt"] > 0]
    cost_total = (fees_sum or 0.0) + (slip_sum or 0.0) if (fees_sum is not None or slip_sum is not None) else None
    risk_sum = sum(p["initial_risk_usdt"] for p in positions if p["initial_risk_usdt"] is not None) if any(p["initial_risk_usdt"] is not None for p in positions) else None

    pos_sorted_desc = sorted(pos_nets, reverse=True)
    sum_pos = sum(pos_nets)
    net_sum_nonzero = abs(net_sum) > 1e-12

    def _top_share(k: int) -> float | None:
        return (sum(pos_sorted_desc[:k]) / sum_pos) if sum_pos > 0 else None

    def _top_net_share(k: int) -> float | None:
        return (sum(pos_sorted_desc[:k]) / net_sum) if (net_sum > 0 and net_sum_nonzero) else None

    loss_abs_sum = sum(abs(x) for x in neg_nets)
    largest_loss_share = (abs(min(nets)) / loss_abs_sum) if loss_abs_sum > 0 else None
    # Gini over positive profits only: sum_{i,j}|x_i-x_j| / (2*n_pos*sum(x_i))
    if pos_nets and sum_pos > 0:
        # 精确等价 O(n log n) 公式：sum_{i,j}|y_i-y_j| = 2 * sum_{r=1..m} (2r - m - 1) * y_sorted[r-1]
        ys = sorted(pos_nets)
        m_pos = len(ys)
        weighted = sum((2 * r - m_pos - 1) * val for r, val in enumerate(ys, 1))
        gini_pos = weighted / (m_pos * sum_pos)
    else:
        gini_pos = None

    clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
    mclusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in positions:
        clusters[p["cluster_id"]].append(p)
        mclusters[p["market_cluster_id"]].append(p)
    cluster_sizes = [len(v) for v in clusters.values()]
    c_n = len(clusters)
    kish = ((sum(cluster_sizes) ** 2) / sum(s * s for s in cluster_sizes)) if c_n and sum(s * s for s in cluster_sizes) > 0 else None

    cluster_sums = {k: sum(p["net"] for p in v) for k, v in clusters.items()}
    cluster_cnts = {k: len(v) for k, v in clusters.items()}
    positive_cluster_sums = [v for v in cluster_sums.values() if v > 0]
    largest_win_cluster_share = (max(positive_cluster_sums) / sum(positive_cluster_sums)) if positive_cluster_sums and sum(positive_cluster_sums) > 0 else None

    cb = cluster_bootstrap_mean_ci(cluster_sums, cluster_cnts, n_boot=n_boot, seed=seed)
    mcb = cluster_bootstrap_mean_ci(
        {k: sum(p["net"] for p in v) for k, v in mclusters.items()},
        {k: len(v) for k, v in mclusters.items()},
        n_boot=n_boot, seed=int(seed) + 7919,
    )
    mde = cb["mde"]
    u_cn = bool(c_n < int(min_n_blocks_reference))
    u_mde = bool(mde is not None and mde > float(mde_max_reference)) if mde is not None else None
    power_met = bool(not u_cn and mde is not None and mde <= float(mde_max_reference))
    power_status = "PASS" if power_met else "UNDERPOWERED"
    # Descriptive label preserved separately so main status stays in whitelist {"PASS", "UNDERPOWERED"} and never means strategy PASS
    power_detail_label = "POWER_REFERENCES_MET_EXPLORATORY_ONLY" if power_met else "UNDER_POWERED_CLUSTER_OR_MDE_REFERENCE_NOT_MET"

    mfe_vals = [p["mfe"] for p in positions if p["mfe"] is not None]
    mae_vals = [p["mae"] for p in positions if p["mae"] is not None]
    mfe_gt_zero = (sum(1 for v in mfe_vals if v > 0) / len(mfe_vals)) if mfe_vals else None
    risk_pos = [p for p in positions if p["initial_risk_usdt"] and p["initial_risk_usdt"] > 0 and p["mfe"] is not None]
    mfe_ge_1r = (sum(1 for p in risk_pos if p["mfe"] >= p["initial_risk_usdt"]) / len(risk_pos)) if risk_pos else None

    def _dist(key: str) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for p in positions:
            k = str(p[key])
            rec = out.setdefault(k, {"n_positions": 0, "net_sum": 0.0})
            rec["n_positions"] += 1
            rec["net_sum"] += p["net"]
        return dict(sorted(out.items()))

    cap = _capital_usage(positions, initial_equity)
    out = dict(empty_base)
    out.update({
        "expectancy": exp, "net_mean": exp, "net_sum": net_sum, "net_pnl_full_sum": net_sum,
        "median_trade": med, "win_rate": win_rate, "payoff": payoff, "profit_factor": pf,
        "gross_pnl_sum": gross_sum, "fees_sum": fees_sum, "slippage_cost_sum": slip_sum,
        "funding_overlay_sum": fund_sum, "close_only_net_pnl_sum": co_sum,
        "r_mean": (sum(r_vals) / len(r_vals)) if r_vals else None,
        "r_median": quantile_linear(r_vals, 0.5) if r_vals else None,
        "r_multiple_mean": (sum(r_vals) / len(r_vals)) if r_vals else None,
        "r_multiple_median": quantile_linear(r_vals, 0.5) if r_vals else None,
        "max_drawdown": max_dd, "max_drawdown_pct": max_dd_pct,
        "left_tail_5pct": lt5, "cvar_5pct": cvar5,
        "turnover_usdt": turnover,
        "turnover_x_initial_equity": (turnover / initial_equity) if initial_equity else None,
        "top1_profit_share": _top_share(1), "top3_profit_share": _top_share(3), "top5_profit_share": _top_share(5),
        "top1_share_of_net_sum": _top_net_share(1), "top3_share_of_net_sum": _top_net_share(3), "top5_share_of_net_sum": _top_net_share(5),
        "largest_loss_share": largest_loss_share,
        "gini_of_positive_profits": gini_pos, "gini_net_pnl": gini_pos,
        "gini_definition": "Gini over positive net profits only: sum_{i,j}|x_i-x_j|/(2*n_pos*sum(x)); largest_winning_cluster_share by symbol|utc_day cluster net",
        "largest_winning_cluster_share": largest_win_cluster_share,
        "by_symbol_net": _dist("symbol"), "by_utc_day_net": _dist("utc_day"), "by_month_net": _dist("month"),
        "mfe_mean": (sum(mfe_vals) / len(mfe_vals)) if mfe_vals else None,
        "mfe_median": quantile_linear(mfe_vals, 0.5) if mfe_vals else None,
        "mae_mean": (sum(mae_vals) / len(mae_vals)) if mae_vals else None,
        "mae_median": quantile_linear(mae_vals, 0.5) if mae_vals else None,
        "ever_in_profit_share": mfe_gt_zero, "mfe_ge_1r_share": mfe_ge_1r,
        "touched_tp_share": sum(p["touched_tp"] for p in positions) / n,
        "cost_to_turnover_ratio": (cost_total / turnover) if (cost_total is not None and turnover > 0) else None,
        "cost_to_initial_risk_ratio": (cost_total / risk_sum) if (cost_total is not None and risk_sum and risk_sum > 0) else None,
        "cluster_n": c_n, "market_day_cluster_n": len(mclusters),
        "cluster_size_min": min(cluster_sizes), "cluster_size_mean": sum(cluster_sizes) / c_n, "cluster_size_max": max(cluster_sizes),
        "cluster_kish_n_eff": kish, "kish_n_eff": kish,
        "cluster_bootstrap_ci_low": cb["ci_low"], "cluster_bootstrap_ci_high": cb["ci_high"],
        "ci_low": cb["ci_low"], "ci_high": cb["ci_high"],
        "market_day_bootstrap_ci_low": mcb["ci_low"], "market_day_bootstrap_ci_high": mcb["ci_high"],
        "cluster_se": cb["se"], "mde": mde, "n_blocks": c_n,
        "power_reference_status": power_status,
        "power_reference_detail_label": power_detail_label,
        "underpowered_by_cluster_n": u_cn, "underpowered_by_mde": u_mde,
        "p_raw": cb["p_two_sided"], "p_two_sided_cluster_bootstrap": cb["p_two_sided"],
        **cap,
    })
    return out


def compute_fold_metrics(
    rows: Sequence[Mapping[str, Any]],
    time_splits: Mapping[str, Mapping[str, Any]],
    n_boot: int = 500,
    seed: int = 20270101,
    min_n_blocks_reference: int = 10,
    mde_max_reference: float = 1.4048,
) -> dict[str, Any]:
    """按 ``entry_time`` 落入 ``[start_ts, end_ts)`` 划分 train/val/lockbox，报告各 fold 独立指标与反号标记。"""
    folds: dict[str, Any] = {}
    for idx, name in enumerate(("train", "val", "lockbox")):
        sp = time_splits[name]
        s, e = int(sp["start_ts"]), int(sp["end_ts"])
        sub_rows = [r for r in rows if (s <= int(float(r["entry_time"])) < e)]
        m = compute_metrics_from_csv_rows(
            sub_rows, n_boot=n_boot, seed=int(seed) + 1009 * (idx + 1),
            min_n_blocks_reference=min_n_blocks_reference, mde_max_reference=mde_max_reference,
        )
        folds[name] = {
            "start_ts": s, "end_ts": e,
            "n_positions": m["n_positions"], "cluster_n": m["cluster_n"],
            "net_sum": m["net_sum"], "net_mean": m["net_mean"], "win_rate": m["win_rate"],
            "left_tail_5pct": m["left_tail_5pct"], "ci_low": m["cluster_bootstrap_ci_low"],
            "ci_high": m["cluster_bootstrap_ci_high"],
        }
    nonempty_means = [folds[k]["net_mean"] for k in ("train", "val", "lockbox") if folds[k]["net_mean"] is not None and folds[k]["n_positions"] > 0]
    has_pos = any(x > 0 for x in nonempty_means)
    has_neg = any(x < 0 for x in nonempty_means)
    sign_flip = bool(has_pos and has_neg)
    return {
        "train": folds["train"], "val": folds["val"], "lockbox": folds["lockbox"],
        "folds_sign_flip_flag": sign_flip,
        "fold_sign_flip_vs_positive": bool(any(x < 0 for x in nonempty_means) and any(x > 0 for x in nonempty_means)),
        "fold_sign_warning": ("FOLD_NET_MEAN_SIGN_FLIPS_REPORTED_EXPLICITLY_NO_POOLING_CONCEALMENT" if sign_flip else None),
    }


def _summarize_subset(sub_positions: Sequence[Mapping[str, Any]], n_boot: int, seed: int) -> dict[str, Any]:
    # 轻量精确重算（只算子集所需的 n/net/cluster bootstrap CI，数学口径与 compute_metrics_from_csv_rows 一致）
    nets = [float(p["net"]) for p in sub_positions]
    n = len(nets)
    c_sums: dict[str, float] = defaultdict(float)
    c_cnts: dict[str, int] = defaultdict(int)
    for p in sub_positions:
        c_sums[p["cluster_id"]] += float(p["net"])
        c_cnts[p["cluster_id"]] += 1
    cb = cluster_bootstrap_mean_ci(c_sums, c_cnts, n_boot=n_boot, seed=seed)
    net_sum = sum(nets) if n else None
    return {
        "n_positions": n, "net_sum": net_sum, "net_mean": (net_sum / n if n else None),
        "cluster_bootstrap_ci_low": cb["ci_low"], "cluster_bootstrap_ci_high": cb["ci_high"],
    }


def compute_fragility_diagnostics(
    rows: Sequence[Mapping[str, Any]],
    n_boot: int = 500,
    seed: int = 20270101,
) -> dict[str, Any]:
    """预注册 4 类剔除 + leave-out 最大簇诊断（仅诊断，绝不当作无偏策略估计）。"""
    pos = _group_rows_by_position(rows)
    out: dict[str, Any] = {
        "diagnostic_only": True,
        "interpretation_warning": "PRE_REGISTERED_CONCENTRATION_SENSITIVITY_NOT_AN_UNBIASED_STRATEGY_ESTIMATE",
    }
    if not pos:
        for k in ("exclude_single_largest_winner", "exclude_best_utc_day", "exclude_best_net_symbol", "exclude_best_utc_week", "leave_out_largest_cluster_ci"):
            out[k] = {"status": "NOT_EVALUATED", "reason_code": "ZERO_POSITIONS_IN_SAMPLE", "diagnostic_only": True, "n_positions": 0, "net_sum": None, "net_mean": None, "cluster_bootstrap_ci_low": None, "cluster_bootstrap_ci_high": None}
        return out

    def _pack(sub: list[dict[str, Any]], sub_seed: int, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        s = _summarize_subset(sub, n_boot, sub_seed)
        s.update({"status": "EVALUATED_DIAGNOSTIC_ONLY", "diagnostic_only": True, "interpretation_warning": out["interpretation_warning"]})
        if extra:
            s.update(extra)
        return s

    top_w = sorted(pos, key=lambda p: (-p["net"], p["position_id"]))[0]
    day_sums: dict[str, float] = defaultdict(float)
    sym_sums: dict[str, float] = defaultdict(float)
    week_sums: dict[str, float] = defaultdict(float)
    for p in pos:
        day_sums[p["utc_day"]] += p["net"]
        sym_sums[p["symbol"]] += p["net"]
        week_sums[iso_week_str(p["entry_time"])] += p["net"]
    best_day = sorted(day_sums.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    best_sym = sorted(sym_sums.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    best_week = sorted(week_sums.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

    out["exclude_single_largest_winner"] = _pack(
        [p for p in pos if p["position_id"] != top_w["position_id"]], seed + 101, {"dropped_position_id": top_w["position_id"]}
    )
    out["exclude_best_utc_day"] = _pack(
        [p for p in pos if p["utc_day"] != best_day], seed + 202, {"dropped_utc_day": best_day}
    )
    out["exclude_best_net_symbol"] = _pack(
        [p for p in pos if p["symbol"] != best_sym], seed + 303, {"dropped_symbol": best_sym}
    )
    out["exclude_best_utc_week"] = _pack(
        [p for p in pos if iso_week_str(p["entry_time"]) != best_week], seed + 404, {"dropped_iso_week": best_week}
    )

    cl_counts: dict[str, int] = defaultdict(int)
    for p in pos:
        cl_counts[p["cluster_id"]] += 1
    largest_cid = sorted(cl_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    rem = [p for p in pos if p["cluster_id"] != largest_cid]
    out["leave_out_largest_cluster_ci"] = _pack(rem, seed + 505, {
        "cluster_n": len({p["cluster_id"] for p in rem}), "dropped_cluster_id": largest_cid,
    })
    return out


def compute_all_derived_metrics(
    rows: Sequence[Mapping[str, Any]],
    n_boot: int = 500,
    seed: int = 20270101,
    min_n_blocks_reference: int = 10,
    mde_max_reference: float = 1.4048,
    time_splits: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    metrics = compute_metrics_from_csv_rows(
        rows, n_boot=n_boot, seed=seed, min_n_blocks_reference=min_n_blocks_reference,
        mde_max_reference=mde_max_reference,
    )
    folds = compute_fold_metrics(rows, time_splits, n_boot=n_boot, seed=seed + 5000,
                                 min_n_blocks_reference=min_n_blocks_reference, mde_max_reference=mde_max_reference) if time_splits else None
    frag = compute_fragility_diagnostics(rows, n_boot=n_boot, seed=seed + 9000)
    return {"metrics": metrics, "folds": folds, "fragility_sensitivity_diagnostic_only": frag}


def holm_adjust(
    p_values_by_id: Mapping[str, float | None],
    family_member_ids: Sequence[str],
    alpha: float = 0.05,
) -> dict[str, dict[str, Any]]:
    """Holm step-down：固定分母 ``m = len(family_member_ids)``，None（NOT_EVALUATED 等）保守赋 ``p_for_holm=1.0``。

    数值防御：非 None 的 p 必须为非 bool、有限且在 [0,1] 内，否则抛 ValueError。
    注意 ``holm_reject_alpha_05`` 键名为历史兼容保留，实际判定阈值以传入 ``alpha`` 参数为准（同步见 ``alpha_used``）。
    """
    if isinstance(alpha, bool) or not math.isfinite(float(alpha)) or not (0.0 < float(alpha) < 1.0):
        raise ValueError(f"alpha must be finite in (0,1): {alpha!r}")
    members = list(family_member_ids)
    if len(set(members)) != len(members):
        raise ValueError("family_member_ids must be unique")
    m = len(members)
    if m == 0:
        return {}
    p_used: dict[str, float] = {}
    p_raw_map: dict[str, float | None] = {}
    for mid in members:
        pr = p_values_by_id.get(mid)
        if pr is not None:
            if isinstance(pr, bool) or not isinstance(pr, (int, float)) or not math.isfinite(float(pr)) or not (0.0 <= float(pr) <= 1.0):
                raise ValueError(f"invalid p-value for {mid}: {pr!r} (must be finite in [0,1] or None)")
            p_raw_map[mid] = float(pr)
        else:
            p_raw_map[mid] = None
        p_used[mid] = 1.0 if pr is None else float(pr)
    ordered = sorted(members, key=lambda mid: (p_used[mid], mid))
    prev_adj = 0.0
    out: dict[str, dict[str, Any]] = {}
    for i, mid in enumerate(ordered):
        adj = min(1.0, max(prev_adj, (m - i) * p_used[mid]))
        prev_adj = adj
        pr = p_raw_map[mid]
        out[mid] = {
            "p_raw": pr,
            "p_for_holm": p_used[mid],
            "p_holm": adj,
            "holm_reject_alpha_05": bool(adj <= float(alpha) and pr is not None),
            "alpha_used": float(alpha),
            "used_conservative_p_one_for_non_evaluated": (pr is None),
        }
    # Also include any unexpected keys? Never shrink denominator: ignore extras, return exact family members.
    return {mid: out[mid] for mid in members}
