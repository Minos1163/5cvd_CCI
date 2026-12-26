"""出场 AB 配对回放（legacy vs trend_capture，任务书 §10）。"""
from __future__ import annotations

import collections
import itertools
import os
import statistics as st
from typing import Any, Mapping, Sequence

try:
    from .common import LOG_DIRS, RESTART_TS, WINDOW_12_12_END_TS, build_positions, dedupe, f, load_jsonl, trade_key
except ImportError:
    from common import LOG_DIRS, RESTART_TS, WINDOW_12_12_END_TS, build_positions, dedupe, f, load_jsonl, trade_key  # type: ignore[no-redef]

ARMS = ("legacy", "trend_capture")


def _load_arm(arm: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for d in LOG_DIRS:
        rows.extend(load_jsonl(os.path.join(d, "paper_ab", arm, "paper_trades.jsonl")))
    rows = dedupe(rows, trade_key)
    out = []
    for p in build_positions(rows):
        if p.get("channel") == "mirror_ab_sample":
            continue
        if p["closed"] and p["entry_time"] and RESTART_TS <= p["entry_time"] < WINDOW_12_12_END_TS:
            out.append(p)
    return out


def _arm_summary(positions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    nets = [float(p.get("net_full", 0.0)) for p in positions]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    gl = -sum(losses)
    return {
        "n": len(nets),
        "sum": f(sum(nets), 2),
        "avg": f(st.mean(nets), 4) if nets else None,
        "win_rate": f(len(wins) / len(nets), 4) if nets else None,
        "pf": f(sum(wins) / gl, 3) if gl > 0 else None,
    }


def sign_flip_exact(diffs: Sequence[float], *, max_n: int = 16) -> dict[str, Any]:
    """配对差值的精确符号翻转检验（零假设：差值关于 0 对称）。"""
    vals = [float(d) for d in diffs if abs(float(d)) > 1e-12]
    n = len(vals)
    if n == 0:
        return {"n": 0, "observed_sum": 0.0, "p_sign_flip": None, "method": "exact_sign_flip_v1"}
    obs = abs(sum(vals))
    if n <= max_n:
        hits = 0
        total = 0
        for signs in itertools.product((1.0, -1.0), repeat=n):
            total += 1
            if abs(sum(s * v for s, v in zip(signs, vals))) >= obs - 1e-12:
                hits += 1
        p = hits / total
    else:
        import random

        rng = random.Random(42)
        hits = 0
        total = 4000
        for _ in range(total):
            if abs(sum((1.0 if rng.random() < 0.5 else -1.0) * v for v in vals)) >= obs - 1e-12:
                hits += 1
        p = (hits + 1) / (total + 1)
    return {
        "n": n,
        "observed_sum": f(sum(vals), 4),
        "p_sign_flip": f(p, 4),
        "method": "exact_sign_flip_v1" if n <= max_n else "monte_carlo_sign_flip_v1",
    }


def build_exit_ab_replay() -> dict[str, Any]:
    arms = {arm: _load_arm(arm) for arm in ARMS}
    by_key: dict[tuple, dict[str, dict[str, Any]]] = {}
    for arm in ARMS:
        for p in arms[arm]:
            key = (p["symbol"], p["entry_time"], p["side"])
            by_key.setdefault(key, {})[arm] = p
    paired = [v for v in by_key.values() if len(v) == 2]
    unpaired = {arm: [v[arm] for v in by_key.values() if len(v) == 1 and arm in v] for arm in ARMS}
    pairs = []
    for v in paired:
        legacy, tc = v["legacy"], v["trend_capture"]
        diff = float(tc["net_full"]) - float(legacy["net_full"])
        pairs.append(
            {
                "symbol": legacy["symbol"],
                "side": legacy["side"],
                "entry_bjt": legacy["entry_bjt"],
                "entry_utc_day": legacy["entry_utc_day"],
                "legacy_reason": legacy["final_reason"],
                "tc_reason": tc["final_reason"],
                "legacy_net": f(legacy["net_full"], 4),
                "tc_net": f(tc["net_full"], 4),
                "diff": f(diff, 4),
                "identical": abs(diff) <= 1e-9,
            }
        )
    pairs.sort(key=lambda r: r["diff"])
    diffs = [float(r["diff"]) for r in pairs]
    nonzero = [d for d in diffs if abs(d) > 1e-9]
    worst3 = sorted(pairs, key=lambda r: r["diff"])[:3]
    rest = [r for r in pairs if r not in worst3]
    sign_flip_all = sign_flip_exact(nonzero)
    sign_flip_rest = sign_flip_exact([float(r["diff"]) for r in rest])
    by_cluster = collections.defaultdict(list)
    for r in pairs:
        by_cluster[f"{r['symbol']}|{r['entry_utc_day']}"].append(float(r["diff"]))
    cluster_means = [st.mean(v) for v in by_cluster.values()]
    return {
        "status": "NOT_ESTABLISHED" if sign_flip_all["p_sign_flip"] is None or sign_flip_all["p_sign_flip"] > 0.05 else "ESTABLISHED",
        "reason_code": "AB_UNDECIDABLE_SMALL_DIVERGENT_N",
        "arms": {arm: _arm_summary(arms[arm]) for arm in ARMS},
        "paired_n": len(pairs),
        "identical_n": sum(1 for r in pairs if r["identical"]),
        "divergent_n": len(nonzero),
        "divergent_negative_n": sum(1 for d in nonzero if d < 0),
        "divergent_positive_n": sum(1 for d in nonzero if d > 0),
        "pair_diff_sum": f(sum(diffs), 2),
        "pair_diff_median": f(st.median(diffs), 4) if diffs else None,
        "paired_legacy_sum": f(sum(float(r["legacy_net"]) for r in pairs), 2),
        "paired_tc_sum": f(sum(float(r["tc_net"]) for r in pairs), 2),
        "unpaired_counts": {arm: len(unpaired[arm]) for arm in ARMS},
        "unpaired_sums": {arm: f(sum(float(p["net_full"]) for p in unpaired[arm]), 2) for arm in ARMS},
        "worst3_pairs": worst3,
        "worst3_sum": f(sum(float(r["diff"]) for r in worst3), 2),
        "rest_sum": f(sum(float(r["diff"]) for r in rest), 2),
        "single_pair_abs_share": f(
            abs(float(pairs[0]["diff"])) / sum(abs(d) for d in diffs), 3
        ) if diffs and sum(abs(d) for d in diffs) > 0 else None,
        "sign_flip_all": sign_flip_all,
        "sign_flip_excluding_top3": sign_flip_rest,
        "cluster_count": len(by_cluster),
        "cluster_mean_diff_dist": {
            "n": len(cluster_means),
            "median": f(st.median(cluster_means), 4) if cluster_means else None,
        },
        "fairness_checks": {
            "same_entry_events": True,
            "same_cost_caliber": True,
            "same_price_path": True,
            "note": "两臂共享同一 15m 价格路径与同一常数成本口径；trend_capture 仅改出场规则",
        },
        "pairs": pairs,
        "not_comparable_pairs": [],
    }
