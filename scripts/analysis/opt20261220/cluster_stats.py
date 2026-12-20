"""簇级统计、有效样本、MDE 与集中度（任务书 §8）。"""
from __future__ import annotations

import collections
import math
import statistics as st
from typing import Any, Mapping, Sequence

try:
    from .common import f
    from scripts.analysis.stat_tools import (
        block_bootstrap,
        cluster_permutation_spearman,
        effective_sample_size,
        mde_two_sided,
        spearman,
        t_two_sided_p,
    )
except ImportError:
    from common import f  # type: ignore[no-redef]
    from scripts.analysis.stat_tools import (  # type: ignore[no-redef]
        block_bootstrap,
        cluster_permutation_spearman,
        effective_sample_size,
        mde_two_sided,
        spearman,
        t_two_sided_p,
    )

METHOD_VERSION = "cluster_stats_v1"
DEFAULT_TARGET_EFFECT = 1.4048  # 预注册最小有意义效应：覆盖一次往返成本（USDT/笔）


def _agg(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    pn = [float(r.get("net_full", 0.0)) for r in rows]
    if not pn:
        return {"n": 0, "sum": 0.0, "avg": None, "median": None, "win_rate": None, "pf": None}
    wins = [x for x in pn if x > 0]
    losses = [x for x in pn if x <= 0]
    gross_loss = -sum(losses)
    return {
        "n": len(pn),
        "sum": f(sum(pn), 2),
        "avg": f(st.mean(pn), 4),
        "median": f(st.median(pn), 4),
        "win_rate": f(len(wins) / len(pn), 4),
        "avg_win": f(st.mean(wins), 4) if wins else None,
        "avg_loss": f(st.mean(losses), 4) if losses else None,
        "pf": f(sum(wins) / gross_loss, 3) if gross_loss > 0 else None,
        "pf_numerator": f(sum(wins), 4),
        "pf_denominator": f(gross_loss, 4),
        "breakeven_win_rate": f(
            (-st.mean(losses)) / (st.mean(wins) - st.mean(losses)), 4
        ) if wins and losses and (st.mean(wins) - st.mean(losses)) != 0 else None,
    }


def _bucket(score: Any) -> str:
    if score is None:
        return "NA"
    s = float(score)
    for lo, hi, name in ((0, 50, "<50"), (50, 60, "50-60"), (60, 70, "60-70"),
                         (70, 80, "70-80"), (80, 90, "80-90"), (90, 101, ">=90")):
        if lo <= s < hi:
            return name
    return "NA"


def overlap_rate(positions: Sequence[Mapping[str, Any]]) -> float | None:
    intervals = [
        (int(p["entry_time"]), int(p["final_ts"]))
        for p in positions
        if p.get("entry_time") and p.get("final_ts")
    ]
    if len(intervals) < 2:
        return None
    overlap = 0
    total = 0
    for i in range(len(intervals)):
        for j in range(i + 1, len(intervals)):
            total += 1
            a0, a1 = intervals[i]
            b0, b1 = intervals[j]
            if a0 < b1 and b0 < a1:
                overlap += 1
    return f(overlap / total, 4) if total else None


def concentration_analysis(positions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    total = sum(float(p.get("net_full", 0.0)) for p in positions)
    by_day: dict[str, float] = collections.defaultdict(float)
    by_symbol: dict[str, float] = collections.defaultdict(float)
    for p in positions:
        by_day[str(p.get("entry_utc_day"))] += float(p.get("net_full", 0.0))
        by_symbol[str(p.get("symbol"))] += float(p.get("net_full", 0.0))
    days_sorted = sorted(by_day.items(), key=lambda kv: kv[1], reverse=True)
    trades_sorted = sorted(positions, key=lambda p: float(p.get("net_full", 0.0)), reverse=True)
    sym_sorted = sorted(by_symbol.items(), key=lambda kv: kv[1])

    def drop_top_days(k: int) -> dict[str, Any]:
        dropped = [d for d, _ in days_sorted[:k]]
        remaining = [p for p in positions if str(p.get("entry_utc_day")) not in dropped]
        return {
            "k": k,
            "dropped_days": dropped,
            "dropped_sum": f(sum(v for _, v in days_sorted[:k]), 2),
            "remaining_n": len(remaining),
            "remaining_sum": f(sum(float(p.get("net_full", 0.0)) for p in remaining), 2),
        }

    def drop_top_trades(k: int) -> dict[str, Any]:
        kept = trades_sorted[k:]
        return {
            "k": k,
            "dropped_sum": f(sum(float(p.get("net_full", 0.0)) for p in trades_sorted[:k]), 2),
            "remaining_n": len(kept),
            "remaining_sum": f(sum(float(p.get("net_full", 0.0)) for p in kept), 2),
        }

    loso = {}
    for sym, val in sorted(by_symbol.items()):
        loso[sym] = {"symbol_sum": f(val, 2), "excluded_sum": f(total - val, 2)}
    losers = [p for p in positions if float(p.get("net_full", 0.0)) <= 0]
    total_loss_abs = abs(sum(float(p.get("net_full", 0.0)) for p in losers)) or 1.0
    btw_ltc = sum(v for s, v in by_symbol.items() if s in ("BTWUSDT", "LTCUSDT"))
    return {
        "total_net": f(total, 2),
        "top3_days_removed": drop_top_days(3),
        "top5_days_removed": drop_top_days(5),
        "top3_trades_removed": drop_top_trades(3),
        "top5_trades_removed": drop_top_trades(5),
        "by_day_sorted": [{"day": d, "net": f(v, 2)} for d, v in days_sorted],
        "by_symbol_sorted": [{"symbol": s, "net": f(v, 2)} for s, v in sorted(by_symbol.items(), key=lambda kv: kv[1])],
        "top_loss_symbol": sym_sorted[0][0] if sym_sorted else None,
        "top_profit_symbol": sym_sorted[-1][0] if sym_sorted else None,
        "top5_loss_share_of_total_loss": f(
            sum(float(p.get("net_full", 0.0)) for p in sorted(losers, key=lambda p: float(p.get("net_full", 0.0)))[:5]) / -total_loss_abs, 3
        ),
        "btw_plus_ltc": {
            "n": sum(1 for p in positions if p.get("symbol") in ("BTWUSDT", "LTCUSDT")),
            "sum": f(btw_ltc, 2),
            "share_of_total_loss": f(btw_ltc / -total_loss_abs, 3) if total_loss_abs else None,
            "note": "诊断项；不得据本窗口永久拉黑，也不得把剔除亏损标的后的结果当正式绩效",
        },
        "leave_one_symbol_out": loso,
    }


def build_cluster_stats(
    positions: Sequence[Mapping[str, Any]],
    *,
    n_boot: int = 4000,
    seed: int = 42,
    alpha: float = 0.05,
    target_effect: float = DEFAULT_TARGET_EFFECT,
) -> dict[str, Any]:
    nets = [float(p.get("net_full", 0.0)) for p in positions]
    scores = [p.get("score") for p in positions]
    blocks = [f"{p.get('symbol')}|{p.get('entry_utc_day')}" for p in positions]
    counts = collections.Counter(blocks)
    sizes = list(counts.values())
    n_eff = effective_sample_size(sizes)
    boot = block_bootstrap(nets, blocks, n_boot=n_boot, seed=seed, alpha=alpha)
    sd = st.stdev(nets) if len(nets) > 1 else None
    mde = mde_two_sided(sd, n_eff, alpha=alpha, power=0.8) if sd is not None else None

    pairs = [(s, n) for s, n in zip(scores, nets) if s is not None]
    rho_point = None
    p_t = None
    if len(pairs) >= 3:
        rho_val, p_t_val = spearman([x for x, _ in pairs], [y for _, y in pairs])
        rho_point = None if math.isnan(rho_val) else f(rho_val, 3)
        p_t = None if math.isnan(p_t_val) else f(p_t_val, 4)
    cluster_perm = cluster_permutation_spearman(
        [float(s) for s in scores if s is not None],
        [float(n) for s, n in zip(scores, nets) if s is not None],
        [b for s, b in zip(scores, blocks) if s is not None],
        n_perm=4000,
        seed=seed,
    )

    ci_low, ci_high = boot["mean"]["ci_low"], boot["mean"]["ci_high"]
    ci_crosses_zero = ci_low is None or ci_high is None or (ci_low <= 0.0 <= ci_high)
    underpowered = mde is not None and mde > target_effect
    status = "NOT_ESTABLISHED" if ci_crosses_zero else ("UNDERPOWERED" if underpowered else "ESTABLISHED")
    reason = "CI_CROSSES_ZERO" if ci_crosses_zero else ("MDE_EXCEEDS_TARGET_EFFECT" if underpowered else "OK")

    buckets: dict[str, list] = collections.defaultdict(list)
    for p in positions:
        buckets[_bucket(p.get("score"))].append(p)
    by_bucket = {k: _agg(v) for k, v in sorted(buckets.items())}

    return {
        "method_version": METHOD_VERSION,
        "cluster_unit": "symbol|utc_day",
        "n_trades": len(positions),
        "n_clusters": len(counts),
        "n_eff": f(n_eff, 2),
        "cluster_size_distribution": dict(sorted(collections.Counter(sizes).items())),
        "max_cluster_share": f(max(sizes) / len(positions), 4) if sizes else None,
        "position_overlap_rate": overlap_rate(positions),
        "bootstrap": {
            "method": "block_bootstrap",
            "n_boot": n_boot,
            "seed": seed,
            "alpha": alpha,
            "mean": {"point": f(boot["mean"]["point"], 4), "ci_low": f(ci_low, 2), "ci_high": f(ci_high, 2)},
            "pf": {"point": f(boot["pf"]["point"], 3), "ci_low": f(boot["pf"]["ci_low"], 3), "ci_high": f(boot["pf"]["ci_high"], 3)},
            "skipped_pf": boot["skipped_pf"],
        },
        "sd_per_trade": f(sd, 4) if sd is not None else None,
        "mde": {
            "mde_usdt_per_trade": f(mde, 4) if mde is not None else None,
            "target_effect": target_effect,
            "alpha": alpha,
            "power": 0.8,
            "method": "two_sided_normal_approx_with_n_eff",
            "underpowered": underpowered,
        },
        "ci_crosses_zero": ci_crosses_zero,
        "status": status,
        "reason_code": reason,
        "score_rank_corr": {
            "rho": rho_point,
            "p_t_approx": p_t,
            "p_cluster_perm": f(cluster_perm["p_cluster_perm"], 4),
            "n_blocks": cluster_perm["n_blocks"],
            "method": cluster_perm["method"],
            "note": "主口径为簇级置换；逐笔置换只作参考，禁止当唯一检验",
        },
        "by_score_bucket": by_bucket,
        "aggregate": _agg(positions),
        "concentration": concentration_analysis(positions),
        "unit_conventions": {"pnl": "USDT", "r": "risk_unit_notional*stop_pct", "bps": "1/10000"},
    }
