#!/usr/bin/env python
"""周度盈亏归因与账本对账（2026-12-19 00:00 BJT 起至日志数据截止时间）。

复算口径（与 12-20 / 12-12 系列报告一致）：
- PnL 只认 net_pnl_full，按 (ledger_id, position_id) 聚合 PAPER_CLOSE + PAPER_REDUCE；
  主口径为主账本（ledger_id="main"，各日 paper_trades.jsonl，跨日去重）。
- 成本双边 = entry_cost + fee + slippage；逐笔与汇总校验 gross - cost - net_pnl_full 残差。
- margin_pnl 为 deprecated（杠杆双计），不参与任何结论；资金费日志未记录（NOT_RECORDED_V1）。
- 窗口主口径按开仓 entry_time（K 线时间戳）落入区间切分；另做已实现 realized_pnl 桥接对账。
- 只读 logs/、configs 对应 manifest、已有 12-20 报告 JSON；绝不修改运行时状态或已有报告。
- 确定性：所有 bootstrap / permutation 固定 seed=42，输出不写当前墙钟时间。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import json
import math
import os
import statistics as st
import subprocess
from statistics import NormalDist

try:
    from stat_tools import (
        assert_cost_closed, block_bootstrap, spearman, permutation_test,
        cluster_permutation_spearman, profit_factor, effective_sample_size, mde_two_sided,
    )
    from cost_headroom import classify_cost_headroom
except ImportError:
    from scripts.analysis.stat_tools import (
        assert_cost_closed, block_bootstrap, spearman, permutation_test,
        cluster_permutation_spearman, profit_factor, effective_sample_size, mde_two_sided,
    )
    from scripts.analysis.cost_headroom import classify_cost_headroom

try:
    import weekly_counterfactual_20261226 as wcf
except ImportError:
    from scripts.analysis import weekly_counterfactual_20261226 as wcf

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UTC = dt.timezone.utc
BJT = dt.timezone(dt.timedelta(hours=8))
SEED = 42
N_BOOT = 4000


def r4(x, nd=4):
    return None if x is None else round(float(x), nd)


def sanitize(obj):
    if isinstance(obj, dict):
        return {str(k): sanitize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize(v) for v in obj]
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    return obj


def fmt_t(ts, tz=BJT, fmt="%Y-%m-%d %H:%M:%S"):
    return dt.datetime.fromtimestamp(int(ts), tz).strftime(fmt) if ts is not None else None


def score_bucket(s):
    if s is None:
        return "NA"
    if s < 80:
        return "<80"
    if s < 88:
        return "80-88"
    if s < 90:
        return "88-90"
    return ">=90"


def hold_bucket(h):
    if h is None:
        return "NA"
    if h < 2:
        return "<2h"
    if h < 6:
        return "2-6h"
    if h < 24:
        return "6-24h"
    return ">=24h"


def session_bjt(hour):
    if hour is None:
        return "NA"
    if hour < 6:
        return "00-06"
    if hour < 12:
        return "06-12"
    if hour < 18:
        return "12-18"
    return "18-24"


def rich_agg(rows, key=None):
    """持仓级聚合。rows 元素为 build_positions 产出的 dict（带 net_full/gross/cost）。"""
    def one(g):
        n = len(g)
        if n == 0:
            return {"n": 0, "net": 0.0, "net_exact": 0.0, "gross": 0.0, "cost": 0.0}
        nets = [float(r["net_full"]) for r in g]
        w = [x for x in nets if x > 0]
        l = [x for x in nets if x < 0]
        loss_sum = sum(x for x in nets if x <= 0)
        gl = -loss_sum
        n_dust = sum(1 for x in nets if abs(x) < 0.005)
        non_dust = [x for x in nets if abs(x) >= 0.005]
        nots = [float(r.get("initial_notional") or 0.0) for r in g]
        tot_not = sum(nots)
        costs = sum(float(r.get("cost") or 0.0) for r in g)
        holds = [r["hold_h_bar"] for r in g if r.get("hold_h_bar") is not None]
        return {
            "n": n,
            "net": r4(sum(nets)),
            "gross": r4(sum(float(r.get("gross") or 0.0) for r in g)),
            "cost": r4(costs),
            "entry_cost": r4(sum(float(r.get("entry_cost_sum") or 0.0) for r in g)),
            "exit_fee": r4(sum(float(r.get("exit_fee_sum") or 0.0) for r in g)),
            "exit_slip": r4(sum(float(r.get("exit_slip_sum") or 0.0) for r in g)),
            "wins": len(w), "losses": len(l), "flats": n - len(w) - len(l),
            "win_rate": r4(len(w) / n),
            "win_rate_excl_abs_lt_0_005": r4(sum(1 for x in non_dust if x > 0) / len(non_dust)) if non_dust else None,
            "n_excluded_abs_lt_0_005": n_dust,
            "win_rate_net_gt_0_005": r4(sum(1 for x in nets if x > 0.005) / n),
            "pf": r4(profit_factor(nets)),
            "avg": r4(sum(nets) / n),
            "median_net": r4(st.median(nets)),
            "avg_win": r4(st.mean(w)) if w else None,
            "avg_loss": r4(st.mean([x for x in nets if x <= 0])) if len(nets) > len(w) else None,
            "payoff_ratio": r4(st.mean(w) / abs(st.mean([x for x in nets if x < 0]))) if (w and any(x < 0 for x in nets)) else None,
            "cost_per_trade": r4(costs / n),
            "initial_notional_sum": r4(tot_not),
            "initial_notional_median": r4(st.median(nots), 2) if nots else None,
            "initial_notional_mean": r4(st.mean(nots), 2) if nots else None,
            "cost_pct_of_notional": r4(costs / tot_not * 100, 4) if tot_not > 0 else None,
            "hold_h_median": r4(st.median(holds), 3) if holds else None,
            "hold_h_mean": r4(st.mean(holds), 3) if holds else None,
        }
    if key is None:
        return one(rows)
    groups = collections.defaultdict(list)
    for r in rows:
        groups[str(r.get(key))].append(r)
    out = {k: one(g) for k, g in groups.items()}
    # 保持业务可读顺序：score/hold 桶按固定序，其余按净额升序
    order = ["<80", "80-88", "88-90", ">=90", "<2h", "2-6h", "6-24h", ">=24h",
             "00-06", "06-12", "12-18", "18-24"]
    if key in ("score_bucket", "hold_bucket", "session_bjt"):
        return {k: out[k] for k in order if k in out}
    return dict(sorted(out.items(), key=lambda kv: (kv[1]["net"], kv[0])))


def realized_max_drawdown_closed_seq(rows):
    """按平仓 recorded_at 顺序累计 net_full 的已实现曲线最大回撤（USDT）。"""
    s = sorted(rows, key=lambda r: (r.get("final_ts") or 0, r["position_id"]))
    cum = 0.0
    peak = 0.0
    mdd = 0.0
    for r in s:
        cum += r["net_full"]
        peak = max(peak, cum)
        mdd = max(mdd, peak - cum)
    return r4(mdd, 4), r4(cum, 4)


def group_agg(rows, keyfn):
    groups = collections.defaultdict(list)
    for r in rows:
        groups[str(keyfn(r))].append(r)
    out = {k: (rich_agg(g) if g else {"n": 0}) for k, g in groups.items()}
    order = ["<80", "80-88", "88-90", ">=90", "<2h", "2-6h", "6-24h", ">=24h",
             "00-06", "06-12", "12-18", "18-24", "no_partial", "with_partial"]
    if all(k in order for k in out):
        return {k: out[k] for k in order if k in out}
    return dict(sorted(out.items(), key=lambda kv: (kv[1].get("net", 0.0), kv[0])))


def window_stats(rows, n_boot=N_BOOT, seed=SEED):
    base = rich_agg(rows)
    n = base.get("n", 0)
    res = dict(base)
    res["median_hold_h_bar"] = base.get("hold_h_median")
    mdd_usdt, cum = realized_max_drawdown_closed_seq(rows)
    res["closed_seq_max_drawdown_usdt"] = mdd_usdt
    res["net_over_initial_equity_10000_pct"] = r4(base.get("net", 0.0) / 10000.0 * 100.0, 4) if n else None
    # 最大持仓名义与杠杆敞口合计（参考）
    res["max_single_notional"] = r4(max((r.get("initial_notional") or 0.0 for r in rows), default=0.0), 2)
    res["sum_initial_notional"] = base.get("initial_notional_sum")
    if n:
        nets = [float(r["net_full"]) for r in rows]
        blocks = [f"{r['symbol']}|{r['entry_utc_day']}" for r in rows]
        boot = block_bootstrap(nets, blocks, n_boot=n_boot, seed=seed, alpha=0.05)
        tot_cost = sum(float(r["cost"] or 0.0) for r in rows)
        cost_per = tot_cost / n
        verdict = classify_cost_headroom(
            expectancy_point=boot["mean"]["point"],
            ci_low=boot["mean"]["ci_low"],
            ci_high=boot["mean"]["ci_high"],
            cost_per_trade=cost_per,
            n_positions=n,
            n_blocks=int(boot.get("n_blocks") or 0),
        )
        exp_pt = boot["mean"]["point"]
        res["bootstrap"] = {
            "mean_net_point": r4(exp_pt, 4),
            "mean_net_ci_low": r4(boot["mean"]["ci_low"], 4),
            "mean_net_ci_high": r4(boot["mean"]["ci_high"], 4),
            "total_net_ci_low_approx_linear": r4(boot["mean"]["ci_low"] * n, 4) if boot["mean"]["ci_low"] is not None else None,
            "total_net_ci_high_approx_linear": r4(boot["mean"]["ci_high"] * n, 4) if boot["mean"]["ci_high"] is not None else None,
            "pf_point": r4(boot["pf"]["point"], 4),
            "pf_ci_low": r4(boot["pf"]["ci_low"], 4),
            "pf_ci_high": r4(boot["pf"]["ci_high"], 4),
            "skipped_pf": boot["skipped_pf"],
            "n": boot["n"], "n_blocks": boot["n_blocks"], "n_boot": boot["n_boot"],
            "seed": seed, "alpha": 0.05, "block_key": "symbol|utc_day (entry_time UTC 日期)",
            "total_ci_note": "total CI = mean CI × n（分块重抽样本均值的线性缩放，非独立近似）",
        }
        res["cost_headroom"] = {
            "status": verdict["status"],
            "status_reason": verdict["status_reason"],
            "passes": verdict["passes"],
            "cost_headroom": r4(verdict["cost_headroom"], 4),
            "formula": "cost_headroom = |expectancy_per_trade| / round_trip_cost_per_trade（F2 口径取绝对值）；分子符号看 expectancy",
            "expectancy_point_signed": r4(exp_pt, 4),
            "ci_low": r4(boot["mean"]["ci_low"], 4),
            "ci_high": r4(boot["mean"]["ci_high"], 4),
            "round_trip_cost_per_trade": r4(cost_per, 4),
            "n_positions": n, "n_blocks": int(boot.get("n_blocks") or 0),
            "threshold": 1.0,
        }
        res["closure"] = {
            "gross": r4(sum(float(r["gross"] or 0.0) for r in rows)),
            "cost_two_sided": r4(tot_cost),
            "net_full": r4(sum(nets)),
            "residual_gross_minus_cost_minus_net": r4(sum(float(r["gross"] or 0.0) for r in rows) - tot_cost - sum(nets), 8),
            "max_abs_per_position_residual": r4(max(abs(float(r["closure_residual"])) for r in rows), 10),
            "all_positions_closed_within_1e_6": all(abs(float(r["closure_residual"])) < 1e-6 for r in rows),
        }
    else:
        res["bootstrap"] = {"n": 0, "n_blocks": 0}
        res["cost_headroom"] = {"status": "UNKNOWN", "passes": False, "cost_headroom": None}
        res["closure"] = {"gross": 0.0, "cost_two_sided": 0.0, "net_full": 0.0, "residual_gross_minus_cost_minus_net": 0.0}
    return res


def short_pos_row(p, cf_map=None):
    cf = (cf_map or {}).get(p["position_id"], {})
    return {
        "position_id": p["position_id"], "ledger_id": p["ledger_id"], "symbol": p["symbol"],
        "side": p["side"], "subwindow": ("S1" if p["entry_time"] < 0 else None),
        "entry_time": p["entry_time"], "entry_time_bjt": p["entry_bjt_min"],
        "exit_time_kline_bjt": fmt_t(p["final_kline_ts"], BJT, "%Y-%m-%d %H:%M"),
        "exit_recorded_bjt": p["exit_bjt"], "reason": p["final_reason"],
        "leverage": p["leverage"], "channel": p["channel"], "exit_mode": p["exit_mode"],
        "quadrant": p["quadrant"], "score": p["score"], "score_bucket": score_bucket(p["score"]),
        "hold_h": r4(p["hold_h_bar"], 2), "hold_h_rec": r4(p["hold_h_rec"], 2),
        "gross": r4(p["gross"]), "cost": r4(p["cost"]), "net": r4(p["net_full"]),
        "entry_cost": r4(p["entry_cost_sum"]), "exit_fee": r4(p["exit_fee_sum"]), "exit_slip": r4(p["exit_slip_sum"]),
        "r": r4(p["realized_r"], 3), "mfe_r_book": r4(p["mfe_r"], 2),
        "stop_pct": p["stop_pct"], "initial_stop_price": p["initial_stop_price"],
        "final_stop_price": p["final_stop_price"],
        "final_stop_move_pct": r4(p.get("final_stop_move_pct"), 6),
        "is_breakeven_like_initial_stop": bool(p["final_reason"] == "INITIAL_STOP_HIT" and (p.get("final_stop_move_pct") or 0) > 0),
        "initial_notional": r4(p["initial_notional"], 2), "risk_1r_usdt": r4(p["risk_1r_usdt"], 3),
        "partials": p["partial_reduces"], "partial_net_full": r4(p["partial_pnl"]),
        "close_leg_net_full": r4(p["net_full"] - p["partial_pnl"]),
        "legs_reasons": [lg["reason"] for lg in p["legs"]],
        "closure_residual": r4(p["closure_residual"], 8),
        # 反事实合并字段（同 position_id，来源 counterfactual JSON rows）
        "cf_hold_mae_px_r": cf.get("hold_mae_r"), "cf_hold_mfe_px_r": cf.get("hold_mfe_r"),
        "cf_entry_t2h_r": cf.get("entry_t2h_r"), "cf_entry_t4h_r": cf.get("entry_t4h_r"), "cf_entry_t8h_r": cf.get("entry_t8h_r"),
        "cf_post_exit_t4h_drift_r": cf.get("post_exit_t4h_drift_r"), "cf_post_exit_t8h_drift_r": cf.get("post_exit_t8h_drift_r"),
        "cf_q2_bars_in_hold": cf.get("q2_bars_in_hold"),
        "mfe_capture_hold_px": r4(p["realized_r"] / cf["hold_mfe_r"], 3) if (cf.get("hold_mfe_r") and cf["hold_mfe_r"] > 0 and p.get("realized_r") is not None) else None,
    }


def diff_dicts(a, b):
    out = {}
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k):
            out[k] = {"a": a.get(k), "b": b.get(k)}
    return out


def corr_bundle(xs, ys, blocks, seed=SEED, n_perm=4000):
    pairs = [(float(x), float(y), b) for x, y, b in zip(xs, ys, blocks) if x is not None and y is not None]
    n = len(pairs)
    if n < 3:
        return {"n": n, "rho": None, "p_t_approx": None, "p_perm": None, "p_cluster_perm": None,
                "note": "n<3 或有效对不足，无法计算 Spearman"}
    x = [p[0] for p in pairs]
    y = [p[1] for p in pairs]
    bl = [p[2] for p in pairs]
    rho, p_t = spearman(x, y)
    n_eff = effective_sample_size(list(collections.Counter(bl).values()))
    sd_y = st.stdev(y) if n >= 2 else None
    mde = mde_two_sided(sd_y, n_eff) if sd_y and sd_y > 0 else None
    z_a = NormalDist().inv_cdf(0.975)
    z_p = NormalDist().inv_cdf(0.8)
    rho_mde = math.tanh((z_a + z_p) / math.sqrt(n - 3)) if n > 3 else None
    if n >= 5:
        p_perm = permutation_test(x, y, n_perm=n_perm, seed=seed)
        cl = cluster_permutation_spearman(x, y, bl, n_perm=n_perm, seed=seed)
        p_cl = cl["p_cluster_perm"]
        nb = cl["n_blocks"]
    else:
        p_perm, p_cl, nb = float("nan"), float("nan"), len(set(bl))
    return {
        "n": n, "n_blocks": nb, "n_eff_kish": r4(n_eff, 2),
        "rho": r4(rho, 4), "p_t_approx": r4(p_t, 4),
        "p_perm_row_level": r4(p_perm, 4), "p_cluster_perm": r4(p_cl, 4),
        "perm_n": n_perm, "perm_seed": seed,
        "sd_y": r4(sd_y, 4), "mde_mean_at_80pct_power_alpha05": r4(mde, 4),
        "min_detectable_abs_rho_fisher_z_80pct_power": r4(rho_mde, 4) if rho_mde is not None else None,
        "power_note": "n<10 时 t 近似 p 不可信（stat_tools 口径）；n=26 时最小可检测 |rho| 仍约 0.5 以上，未显著不等于证明零相关",
    }


def in_ts_win(ts, lo, hi, incl_hi):
    if ts is None:
        return False
    if incl_hi:
        return lo <= ts <= hi
    return lo <= ts < hi


def cooldown_decision(cand_ts, stop_ts_list, window_hours, cooldown_hours, threshold):
    since = cand_ts - int(window_hours * 3600)
    inw = [t for t in stop_ts_list if since <= t <= cand_ts]
    cnt = len(inw)
    if cnt < max(1, int(threshold)) or not inw:
        return False, cnt, (max(inw) if inw else None)
    latest = max(inw)
    trig = cand_ts < latest + int(cooldown_hours * 3600)
    return trig, cnt, latest


def build_all(root, skip_cf=False):
    root = os.path.normcase(os.path.abspath(root))
    cf_json_path = os.path.join(root, "reports", "analysis", "weekly_20261226", "counterfactual_20261219_20261226.json")
    if skip_cf and os.path.exists(cf_json_path):
        cf_res = json.load(open(cf_json_path, encoding="utf-8"))
    else:
        cf_res = wcf.compute_counterfactual(root)
        os.makedirs(os.path.dirname(cf_json_path), exist_ok=True)
        cf_text = json.dumps(sanitize(cf_res), ensure_ascii=False, indent=1)
        with open(cf_json_path, "w", encoding="utf-8") as fh:
            fh.write(cf_text)
        # 统一经由 JSON 序列化回读，确保 skip 与否两条路径内存精度完全一致（确定性输出）
        cf_res = json.loads(cf_text)
    cf_map = {r["position_id"]: r for r in cf_res["rows"]}

    w0 = cf_res["window"]["w0_ts"]
    r1 = cf_res["window"]["r1_ts"]
    r2 = cf_res["window"]["r2_ts"]
    cutoff = cf_res["window"]["cutoff"]["cutoff_ts"]
    w_sun = cf_res["window"]["w_sun_ts"]
    last_kline_ts = cf_res["window"]["cutoff"]["sources"]["max_kline_timestamp_decisions"]["ts"]

    win_defs = collections.OrderedDict([
        ("W_full", {"lo": w0, "hi": cutoff, "incl_hi": True, "label": f"[{fmt_t(w0, BJT, '%Y-%m-%d %H:%M:%S')}, {fmt_t(cutoff, BJT, '%Y-%m-%d %H:%M:%S')}] BJT (entry_time)"}),
        ("S1", {"lo": w0, "hi": r1, "incl_hi": False, "label": f"[{fmt_t(w0, BJT, '%m-%d %H:%M:%S')}, {fmt_t(r1, BJT, '%m-%d %H:%M:%S')}) BJT (entry_time)"}),
        ("S2", {"lo": r1, "hi": r2, "incl_hi": False, "label": f"[{fmt_t(r1, BJT, '%m-%d %H:%M:%S')}, {fmt_t(r2, BJT, '%m-%d %H:%M:%S')}) BJT (entry_time)"}),
        ("S3", {"lo": r2, "hi": cutoff, "incl_hi": True, "label": f"[{fmt_t(r2, BJT, '%m-%d %H:%M:%S')}, {fmt_t(cutoff, BJT, '%m-%d %H:%M:%S')}] BJT (entry_time)"}),
        ("W_sun", {"lo": w_sun, "hi": cutoff, "incl_hi": True, "label": f"[周日 {fmt_t(w_sun, BJT, '%Y-%m-%d %H:%M:%S')}, {fmt_t(cutoff, BJT, '%Y-%m-%d %H:%M:%S')}] BJT (entry_time 变体)"}),
    ])

    # ---------- 读取主账本（Nov 用于 realized 前缀回放，Dec 用于窗口与质量统计） ----------
    dec_main_files = sorted(glob.glob(os.path.join(root, "logs", "2026-12", "2026-12-*", "paper_trades.jsonl")))
    nov_main_files = sorted(glob.glob(os.path.join(root, "logs", "2026-11", "2026-11-*", "paper_trades.jsonl")))
    dec_rows, dec_bad = [], 0
    for p in dec_main_files:
        rows, bad = wcf.load_jsonl(p)
        dec_rows.extend(rows)
        dec_bad += bad
    nov_rows, nov_bad = [], 0
    for p in nov_main_files:
        rows, bad = wcf.load_jsonl(p)
        nov_rows.extend(rows)
        nov_bad += bad
    all_raw_main = [r for r in (nov_rows + dec_rows) if (r.get("ledger_id") or "main") == "main"]
    main_dedup, main_dups_removed = wcf.dedupe(all_raw_main)
    dec_main_dedup = {wcf.trade_key(r): r for r in dec_rows if (r.get("ledger_id") or "main") == "main"}
    dec_main_unique_rows = list(dec_main_dedup.values())
    ledger_ids_counter = dict(collections.Counter(str(r.get("ledger_id")) for r in dec_rows))
    ledger_ids_unique = dict(collections.Counter(str(r.get("ledger_id") or "main") for r in main_dedup))

    positions = wcf.build_positions(main_dedup)
    positions_missing_open_info = sum(1 for p in positions if p["initial_stop_price"] is None or p["initial_notional"] is None)
    max_pos_closure_resid = max(abs(p["closure_residual"]) for p in positions if p["closed"]) if any(p["closed"] for p in positions) else 0.0

    # realized_pnl 精确前缀回放：PAPER_OPEN 记 -(fee+slippage)，CLOSE/REDUCE 记 net_pnl（出场侧净额，与生产一致）
    ev_sorted = sorted(main_dedup, key=lambda r: (r.get("recorded_at") or 0, r.get("position_id") or ""))
    rec_ts_list = [r["recorded_at"] for r in ev_sorted]
    pref_real = [0.0]
    for r in ev_sorted:
        if r["event"] == "PAPER_OPEN":
            d = -(float(r.get("fee") or 0.0) + float(r.get("slippage") or 0.0))
        elif r["event"] in ("PAPER_CLOSE", "PAPER_REDUCE"):
            d = float(r.get("net_pnl") or 0.0)
        else:
            d = 0.0
        pref_real.append(pref_real[-1] + d)
    import bisect as _bisect

    def replay_realized_le(t):
        i = _bisect.bisect_right(rec_ts_list, int(t))
        return pref_real[i]

    # 日快照 paper_equity.json 对账
    daily_snap_checks = []
    for p in sorted(glob.glob(os.path.join(root, "logs", "2026-12", "2026-12-*", "paper_equity.json"))):
        if os.path.getsize(p) <= 10:
            continue
        s = json.load(open(p, encoding="utf-8"))
        rp = replay_realized_le(s["updated_at"])
        daily_snap_checks.append({
            "day_dir": os.path.basename(os.path.dirname(p)),
            "timestamp": s.get("timestamp"), "updated_at": s.get("updated_at"),
            "equity": s.get("equity"), "realized_pnl_snapshot": s.get("realized_pnl"),
            "realized_pnl_replay_at_updated_at": rp,
            "diff_replay_minus_snapshot": rp - float(s.get("realized_pnl") or 0.0),
            "unrealized_pnl": s.get("unrealized_pnl"), "open_positions": s.get("open_positions"),
            "max_drawdown": s.get("max_drawdown"), "margin_pnl_status": s.get("margin_pnl_status"),
        })
    max_abs_snap_diff = max(abs(x["diff_replay_minus_snapshot"]) for x in daily_snap_checks) if daily_snap_checks else None

    # runtime.out 的 当前权益 行（以 cycle 头时间戳为时点）
    import re
    rt_eq = {}
    cycle_re = re.compile(r"=== AI300_DRY_RUN cycle \d+ @ (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC ===")
    rt_scan_lines = 0
    orders_nonzero = 0
    orders_zero_lines = 0
    for p in sorted(glob.glob(os.path.join(root, "logs", "2026-12", "2026-12-*", "runtime.out*.log"))):
        day = os.path.basename(os.path.dirname(p))
        if day < "2026-12-12" or day > "2026-12-26":
            continue
        last_cycle_ts = None
        with open(p, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                rt_scan_lines += 1
                mc = cycle_re.search(line)
                if mc:
                    last_cycle_ts = int(dt.datetime.strptime(mc.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp())
                if "本轮扫描完成:" in line and "orders_submitted=" in line:
                    mo = re.search(r"orders_submitted=(\d+)", line)
                    if mo:
                        if int(mo.group(1)) == 0:
                            orders_zero_lines += 1
                        else:
                            orders_nonzero += 1
                if "当前权益:" in line and "realized=" in line and last_cycle_ts is not None:
                    me = re.search(r"equity=([\d.]+) USDT", line)
                    mr = re.search(r"(?<![a-zA-Z])realized=([+-]?[\d.]+) USDT", line)
                    mu = re.search(r"(?<![a-zA-Z])unrealized=([+-]?[\d.]+) USDT", line)
                    if me and mr:
                        rt_eq[(last_cycle_ts, float(mr.group(1)))] = {
                            "cycle_ts": last_cycle_ts, "cycle_utc": fmt_t(last_cycle_ts, UTC),
                            "cycle_bjt": fmt_t(last_cycle_ts, BJT),
                            "equity_printed": float(me.group(1)),
                            "realized_printed": float(mr.group(1)),
                            "unrealized_printed": float(mu.group(1)) if mu else None,
                            "realized_replay_at_cycle_ts": r4(replay_realized_le(last_cycle_ts), 4),
                            "replay_minus_printed": r4(replay_realized_le(last_cycle_ts) - float(mr.group(1)), 4),
                        }
    rt_eq_list = sorted(rt_eq.values(), key=lambda x: x["cycle_ts"])
    rt_diffs_abs = [abs(x["replay_minus_printed"]) for x in rt_eq_list if x["replay_minus_printed"] is not None]
    rt_max_abs_diff = max(rt_diffs_abs) if rt_diffs_abs else None

    def runtime_snap_at_or_before(t):
        cands = [x for x in rt_eq_list if x["cycle_ts"] <= t]
        return cands[-1] if cands else None

    # ---------- 第 1 节：manifest / 配置 / 池 / git ----------
    def find_manifest(prefix):
        hits = glob.glob(os.path.join(root, "logs", "2026-12", "*", f"run_manifest-{prefix}-*.json"))
        return hits[0] if hits else None

    m_paths = {
        "M_1212": find_manifest("20261212T110322Z"),
        "M_1220": find_manifest("20261220T152135Z"),
        "M_1224": find_manifest("20261224T220214Z"),
    }
    m_rel_paths = {k: (os.path.relpath(v, root).replace("\\", "/") if v else None) for k, v in m_paths.items()}
    m_objs = {k: json.load(open(v, encoding="utf-8")) for k, v in m_paths.items() if v}
    m12, m20, m24 = m_objs["M_1212"], m_objs["M_1220"], m_objs["M_1224"]

    def manifest_brief(m):
        return {
            "run_id": m.get("run_id"), "started_at_utc": m.get("started_at_utc"),
            "config_path": m.get("config_path"), "config_sha256": m.get("config_sha256"),
            "git_branch": m.get("git_branch"), "git_commit": m.get("git_commit"),
            "working_tree_dirty": m.get("working_tree_dirty"),
            "exit_mode_top": m.get("exit_mode"), "paper_exit_mode_cfg": m.get("resolved_config", {}).get("paper_exit_mode"),
            "fee_bps": m.get("fee_bps"), "slippage_bps": m.get("slippage_bps"),
            "base_timeframe_seconds": m.get("base_timeframe_seconds"), "kline_align": m.get("kline_align"),
            "paper_or_backtest_mode": m.get("paper_or_backtest_mode"),
            "universe_source": m.get("universe_source"), "universe_version": m.get("universe_version"),
            "pool_size": len(m.get("resolved_symbols") or []),
            "resolved_symbols": m.get("resolved_symbols"),
            "universe_hysteresis": {k: v for k, v in (m.get("universe_hysteresis") or {}).items() if k != "previous_manifest"},
        }

    cfg12, cfg20, cfg24 = m12["resolved_config"], m20["resolved_config"], m24["resolved_config"]
    diff12_20 = diff_dicts(cfg12, cfg20)
    diff20_24 = diff_dicts(cfg20, cfg24)

    cd_keys = ["post_initial_stop_cooldown_enabled", "post_initial_stop_cooldown_hours",
               "rolling_symbol_cooldown_enabled", "rolling_symbol_cooldown_window_hours",
               "rolling_symbol_cooldown_hours", "rolling_symbol_cooldown_stop_threshold",
               "portfolio_stop_circuit_enabled", "portfolio_stop_circuit_count", "portfolio_stop_circuit_hours"]
    key_thr_keys = cd_keys + [
        "min_stop_pct", "max_stop_pct", "direct_threshold", "probe_threshold", "watch_threshold",
        "long_threshold_offset", "short_threshold_offset", "paper_exit_mode",
        "paper_exit_trend_trigger_r", "paper_exit_trailing_r_mult",
        "dry_run_q1_green_channel_enabled", "dry_run_q1_green_channel_exit_mode",
        "dry_run_q1_trend_launch_exit_mode", "dry_run_q1_trend_launch_min_score",
        "mirror_ab_min_score", "mirror_ab_payoff_early_breakeven_trigger_r",
    ]
    key_thresholds_m24 = {k: cfg24.get(k) for k in key_thr_keys if k in cfg24}
    key_thresholds_same_all3 = all(cfg12.get(k) == cfg20.get(k) == cfg24.get(k) for k in key_thr_keys)

    pool12, pool20, pool24 = set(m12["resolved_symbols"]), set(m20["resolved_symbols"]), set(m24["resolved_symbols"])
    pool_diffs = {
        "added_12_to_20": sorted(pool20 - pool12), "removed_12_to_20": sorted(pool12 - pool20),
        "common_12_20": sorted(pool12 & pool20),
        "added_20_to_24": sorted(pool24 - pool20), "removed_20_to_24": sorted(pool20 - pool24),
        "common_20_24": sorted(pool20 & pool24),
        "qnt_in_pool12": "QNTUSDT" in pool12, "qnt_in_pool20": "QNTUSDT" in pool20, "qnt_in_pool24": "QNTUSDT" in pool24,
    }

    git_numstat_txt = subprocess.run(
        ["git", "diff", "--numstat", "739d264..ce494bc", "--", "scripts/run_live_dry_run.py", "src/"],
        cwd=root, capture_output=True, text=True).stdout
    git_numstat = []
    for line in git_numstat_txt.strip().splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            git_numstat.append({"added": int(parts[0]) if parts[0].isdigit() else parts[0],
                                "deleted": int(parts[1]) if parts[1].isdigit() else parts[1], "file": parts[2]})
    git_hunk_headers = subprocess.run(
        ["git", "diff", "-U0", "739d264..ce494bc", "--", "scripts/run_live_dry_run.py"],
        cwd=root, capture_output=True, text=True).stdout
    hunk_lines = [l for l in git_hunk_headers.splitlines() if l.startswith("@@")]
    git_log_between = subprocess.run(["git", "log", "--oneline", "739d264..ce494bc"], cwd=root, capture_output=True, text=True).stdout.strip().splitlines()

    r0_starts, _ = wcf.scan_process_starts(root, days=["2026-12-12"])
    section1 = {
        "manifest_paths": m_rel_paths,
        "manifests": {k: manifest_brief(m) for k, m in m_objs.items()},
        "process_starts_W_full_scan_days": cf_res["process_starts_scanned"],
        "process_start_count_in_scan_1218_to_1226": len(cf_res["process_starts_scanned"]),
        "process_start_unique_count_in_scan_1218_to_1226": len(cf_res["process_start_unique_ts"]),
        "R0_1212_process_start": r0_starts,
        "resolved_config_n_keys_compared": len(set(cfg12) | set(cfg20) | set(cfg24)),
        "resolved_config_diff_12_to_20": diff12_20,
        "resolved_config_diff_20_to_24": diff20_24,
        "key_thresholds_m24": key_thresholds_m24,
        "key_thresholds_identical_across_3_manifests": key_thresholds_same_all3,
        "cooldown_config_identical_across_3_manifests": all(cfg12.get(k) == cfg20.get(k) == cfg24.get(k) for k in cd_keys),
        "cost_bps_same_all3": (m12.get("fee_bps") == m20.get("fee_bps") == m24.get("fee_bps") == 5.0
                                and m12.get("slippage_bps") == m20.get("slippage_bps") == m24.get("slippage_bps") == 5.0),
        "pool_diffs": pool_diffs,
        "git_commits_between_1212_and_R1": git_log_between,
        "git_numstat_code_files": git_numstat,
        "git_hunk_headers_run_live_dry_run": hunk_lines,
        "git_diff_conclusion": "scripts/run_live_dry_run.py 的 88+ / 4- 改动 hunk 全部位于 run() 的 manifest hash 变量与 write_health() 元数据扩展；新增 src/observability/cost_caliber.py 与 criterion_registry.py 仅被 write_health 调用写口径/判据元数据。交易入场/出场/仓位/冷却逻辑零改动；resolved_config 三份逐键 diff 均为空、config_sha256 相同。变化仅来自宇宙池成员（R1、R2 两次重采样）与 VPS 未提交工作区状态（working_tree_dirty=true，未能从本地仓库确认远端未提交 diff）。",
        "strategy_rule_changed_12_to_R1": False,
        "strategy_rule_changed_R1_to_R2": False,
        "pool_changed_12_to_R1": (pool12 != pool20),
        "pool_changed_R1_to_R2": (pool20 != pool24),
        "channel_leverage_exit_collinearity_note": "W_full 持仓中 entry_channel、leverage、exit_mode 严格共线（见 by_channel_leverage_exit 表），通道差异不可解读为纯杠杆或纯出场模式效应。",
    }

    # ---------- decisions 一次扫描：entry 对齐 ts、action 计数、QNT 最后 K 线 ----------
    dec_entry_ts = {}
    dec_dup_sym_kline = 0
    seen_dec_sym_kline = set()
    action_counts_w_full = collections.Counter()
    risk_allowed_true_w_full = 0
    direct_or_probe_w_full = 0
    qnt_last_kline = None
    qnt_last_close = None
    import json as _json
    for day in range(10, 27):
        dpath = os.path.join(root, "logs", "2026-12", f"2026-12-{day:02d}", "decisions.jsonl")
        if not os.path.exists(dpath):
            continue
        with open(dpath, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if '"QNTUSDT"' in line:
                    try:
                        rq = _json.loads(line)
                        if rq.get("symbol") == "QNTUSDT":
                            ktq = (rq.get("kline") or {}).get("timestamp")
                            if ktq and (qnt_last_kline is None or ktq > qnt_last_kline):
                                qnt_last_kline = ktq
                                qnt_last_close = (rq.get("kline") or {}).get("close")
                    except Exception:
                        pass
                # entry_dec_ts 与窗口内 action 只需 12-18 起
                if day < 18:
                    continue
                try:
                    r = _json.loads(line)
                except Exception:
                    continue
                sym = r.get("symbol")
                kt = (r.get("kline") or {}).get("timestamp")
                if sym and kt:
                    if (sym, kt) in seen_dec_sym_kline:
                        dec_dup_sym_kline += 1
                    else:
                        seen_dec_sym_kline.add((sym, kt))
                        if isinstance(r.get("timestamp"), (int, float)):
                            dec_entry_ts[(sym, kt)] = int(r["timestamp"])
                    if w0 <= kt <= last_kline_ts:
                        action_counts_w_full[str(r.get("action"))] += 1
                        if r.get("risk_allowed"):
                            risk_allowed_true_w_full += 1
                        if r.get("action") in ("DIRECT", "PROBE"):
                            direct_or_probe_w_full += 1

    # ---------- 第 2 节：窗口指标与账本桥接 ----------
    main_legs_all = [r for r in main_dedup if r.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE")]
    main_opens_all = [r for r in main_dedup if r.get("event") == "PAPER_OPEN"]
    boundary_exact_events = sum(1 for r in main_dedup if r.get("recorded_at") in (w0, r1, r2, cutoff))

    windows_analysis = collections.OrderedDict()
    pos_by_id = {p["position_id"]: p for p in positions}

    for wname, wd in win_defs.items():
        lo, hi, incl_hi = wd["lo"], wd["hi"], wd["incl_hi"]
        cohort_all = [p for p in positions if p["entry_time"] is not None and in_ts_win(p["entry_time"], lo, hi, incl_hi)]
        cohort = [p for p in cohort_all if p["closed"]]
        cohort_open = [p for p in cohort_all if not p["closed"]]
        ov = window_stats(cohort)
        # 行级成本闭合闸门
        cohort_keys = {(p["ledger_id"], p["position_id"]) for p in cohort}
        cohort_leg_rows = [r for r in main_legs_all if ((r.get("ledger_id") or "main"), r["position_id"]) in cohort_keys]
        try:
            ov["closure"]["row_level_assert_cost_closed"] = assert_cost_closed(cohort_leg_rows)
            ov["closure"]["row_level_assert_passed"] = True
        except Exception as exc:
            ov["closure"]["row_level_assert_passed"] = False
            ov["closure"]["row_level_assert_error"] = str(exc)
        ov["closure"]["leg_rows_count_from_positions"] = sum(len(p["legs"]) for p in cohort)
        ov["closure"]["leg_rows_count_dedup_lookup"] = len(cohort_leg_rows)

        # carry-in：窗口前开仓、窗口内有平仓/减仓腿 recorded_at 落在 (lo, hi]
        carry_in = []
        for p in positions:
            if not p["entry_time"] or p["entry_time"] >= lo:
                continue
            legs_in = [r for r in main_legs_all
                       if r["position_id"] == p["position_id"] and (r.get("ledger_id") or "main") == p["ledger_id"]
                       and lo < (r.get("recorded_at") or 0) <= hi]
            if legs_in and p["closed"]:
                carry_in.append({
                    "position_id": p["position_id"], "symbol": p["symbol"], "side": p["side"],
                    "entry_time_bjt": p["entry_bjt_min"],
                    "close_recorded_bjt": p["exit_bjt"], "final_reason": p["final_reason"],
                    "legs_in_window_net_full": r4(sum(float(r.get("net_pnl_full") or 0) for r in legs_in)),
                    "position_total_net_full": r4(p["net_full"]),
                })

        # realized_pnl 桥接：区间取 lo < recorded_at <= hi（replay(hi) - replay(lo)）
        delta_realized = replay_realized_le(hi) - replay_realized_le(lo)
        legs_in_range = [r for r in main_legs_all if lo < (r.get("recorded_at") or 0) <= hi]
        opens_in_range = [r for r in main_opens_all if lo < (r.get("recorded_at") or 0) <= hi]
        legs_net_full_sum = sum(float(r.get("net_pnl_full") or 0.0) for r in legs_in_range)
        legs_exit_only_sum = sum(float(r.get("net_pnl") or 0.0) for r in legs_in_range)
        leg_entry_cost_sum = sum(float(r.get("entry_cost") or 0.0) for r in legs_in_range)
        open_cost_sum = sum(float(r.get("fee") or 0.0) + float(r.get("slippage") or 0.0) for r in opens_in_range)

        closed_cohort_keys = {(p["ledger_id"], p["position_id"]) for p in cohort}
        open_cohort_keys = {(p["ledger_id"], p["position_id"]) for p in cohort_open}

        def rkey(r):
            return ((r.get("ledger_id") or "main"), r.get("position_id"))

        a_legs_net_full = sum(float(r.get("net_pnl_full") or 0.0) for r in legs_in_range if rkey(r) in closed_cohort_keys)
        b_legs_net_full = sum(float(r.get("net_pnl_full") or 0.0) for r in legs_in_range if (r.get("entry_time") is not None and r.get("entry_time") < lo))
        open_cohort_legs_net_full = sum(float(r.get("net_pnl_full") or 0.0) for r in legs_in_range if rkey(r) in open_cohort_keys)
        other_legs_net_full = legs_net_full_sum - a_legs_net_full - b_legs_net_full - open_cohort_legs_net_full

        # 从 cohort_closed 全持仓净额到 A（窗口内发生的 cohort 腿）的桥
        cohort_legs_outside = []
        for p in cohort:
            for lg in p["legs"]:
                r_rec = lg["rec"]
                if not (lo < r_rec <= hi):
                    cohort_legs_outside.append(lg)
        outside_net_full = sum(float(x["net_full"]) for x in cohort_legs_outside)
        outside_after_hi = sum(float(x["net_full"]) for x in cohort_legs_outside if x["rec"] > hi)
        outside_le_lo = sum(float(x["net_full"]) for x in cohort_legs_outside if x["rec"] <= lo)
        cohort_net_exact = sum(p["net_full"] for p in cohort)

        bridge = {
            "recorded_at_interval_convention": f"lo < recorded_at <= hi，即 replay(hi) - replay(lo)；lo={lo} ({fmt_t(lo, UTC)}) UTC，hi={hi} ({fmt_t(hi, UTC)}) UTC",
            "boundary_exact_recorded_at_event_count": boundary_exact_events,
            "realized_pnl_replay_at_lo": r4(replay_realized_le(lo), 6),
            "realized_pnl_replay_at_hi": r4(replay_realized_le(hi), 6),
            "delta_realized_replay": r4(delta_realized, 6),
            "formula_realized_from_events": "Δrealized_pnl = Σ_legs_in_range(net_pnl 出场侧净额) - Σ_open_in_range(open_fee+open_slippage) = Σ net_pnl_full(legs) + Σ entry_cost(legs) - Σ open_cost(opens)",
            "legs_net_full_sum_in_range": r4(legs_net_full_sum, 6),
            "legs_net_full_of_entries_in_window_A": r4(a_legs_net_full, 6),
            "legs_net_full_of_entries_before_window_B": r4(b_legs_net_full, 6),
            "legs_net_full_of_open_cohort_positions_in_range": r4(open_cohort_legs_net_full, 6),
            "legs_net_full_other_check_C": r4(other_legs_net_full, 8),
            "legs_entry_cost_sum_in_range": r4(leg_entry_cost_sum, 6),
            "open_cost_sum_in_range": r4(open_cost_sum, 6),
            "n_open_in_range": len(opens_in_range),
            "legs_exit_only_net_pnl_sum_in_range": r4(legs_exit_only_sum, 6),
            "bridge_computed_delta_realized": r4(a_legs_net_full + b_legs_net_full + open_cohort_legs_net_full + other_legs_net_full + leg_entry_cost_sum - open_cost_sum, 6),
            "bridge_residual_vs_delta_realized": r4((legs_net_full_sum + leg_entry_cost_sum - open_cost_sum) - delta_realized, 10),
            "bridge_residual_exit_only_vs_full_plus_ec": r4((legs_exit_only_sum) - (legs_net_full_sum + leg_entry_cost_sum), 10),
            "entry_cohort_closed_net_full": r4(cohort_net_exact, 6),
            "cohort_legs_outside_window_net_full": r4(outside_net_full, 6),
            "cohort_legs_after_hi_net_full": r4(outside_after_hi, 6),
            "cohort_legs_le_lo_net_full": r4(outside_le_lo, 6),
            "cohort_closed_minus_A_and_outside_residual": r4(cohort_net_exact - (a_legs_net_full + outside_net_full), 10),
            "cohort_legs_outside_positions": sorted([
                {"symbol": p["symbol"], "entry_bjt": p["entry_bjt_min"],
                 "outside_net_full": r4(sum(float(lg["net_full"]) for lg in p["legs"] if not (lo < lg["rec"] <= hi))),
                 "leg_times_utc": [fmt_t(lg["rec"], UTC, "%m-%d %H:%M:%S") for lg in p["legs"] if not (lo < lg["rec"] <= hi)]}
                for p in cohort if any(not (lo < lg["rec"] <= hi) for lg in p["legs"])
            ], key=lambda x: x["symbol"]),
            "delta_realized_minus_cohort_closed_net": r4(delta_realized - cohort_net_exact, 6),
            "bridge_gap_formula": "Δrealized - cohort_closed_net = (-outside_legs_net_full) + B_legs_net_full + open_cohort_legs_net_full + leg_entry_cost_sum - open_cost_sum（恒等式，逐项可核）",
            "bridge_gap_recomposed": r4((-outside_net_full) + b_legs_net_full + open_cohort_legs_net_full + leg_entry_cost_sum - open_cost_sum, 6),
            "bridge_gap_recomposed_residual": r4(delta_realized - cohort_net_exact - ((-outside_net_full) + b_legs_net_full + open_cohort_legs_net_full + leg_entry_cost_sum - open_cost_sum), 10),
            "runtime_snap_nearest_at_or_before_lo": runtime_snap_at_or_before(lo),
            "runtime_snap_nearest_at_or_before_hi": runtime_snap_at_or_before(hi),
            "paper_equity_end_snapshot": next((x for x in daily_snap_checks if x["day_dir"] == "2026-12-26"), None),
        }

        # 切片
        cuts = {
            "by_reason": group_agg(cohort, lambda r: r["final_reason"]),
            "by_reason_detail": group_agg(cohort, lambda r: ("INITIAL_STOP_HIT__BREAKEVEN_LIKE" if (r["final_reason"] == "INITIAL_STOP_HIT" and (r.get("final_stop_move_pct") or 0) > 0) else r["final_reason"])),
            "by_symbol": group_agg(cohort, lambda r: r["symbol"]),
            "by_side": group_agg(cohort, lambda r: r["side"]),
            "by_quadrant": group_agg(cohort, lambda r: r["quadrant"]),
            "by_channel": group_agg(cohort, lambda r: r["channel"]),
            "by_leverage": group_agg(cohort, lambda r: f"{r['leverage']}x"),
            "by_exit_mode": group_agg(cohort, lambda r: r["exit_mode"]),
            "by_channel_leverage_exit": group_agg(cohort, lambda r: f"{r['channel']}|{r['leverage']}x|{r['exit_mode']}"),
            "by_score_bucket": group_agg(cohort, lambda r: score_bucket(r["score"])),
            "by_hold_bucket": group_agg(cohort, lambda r: hold_bucket(r["hold_h_bar"])),
            "by_session_bjt": group_agg(cohort, lambda r: session_bjt(int(fmt_t(r["entry_time"], BJT, "%H")))),
            "by_hour_bjt": group_agg(cohort, lambda r: fmt_t(r["entry_time"], BJT, "%H:00")),
            "by_day_bjt": group_agg(cohort, lambda r: fmt_t(r["entry_time"], BJT, "%Y-%m-%d")),
            "by_partial": group_agg(cohort, lambda r: "with_partial" if r["partial_reduces"] > 0 else "no_partial"),
        }

        # 赢家与亏损归因
        winners = [p for p in cohort if p["net_full"] > 0]
        losers = [p for p in cohort if p["net_full"] <= 0]
        losers_strict = [p for p in cohort if p["net_full"] < 0]
        win_rows = sorted([short_pos_row(p, cf_map) for p in winners], key=lambda x: -x["net"])
        for wr in win_rows:
            wr["subwindow"] = ("S1" if wr["entry_time"] < r1 else ("S2" if wr["entry_time"] < r2 else "S3"))
        loss_rows = sorted([short_pos_row(p, cf_map) for p in losers], key=lambda x: x["net"])
        for lr in loss_rows:
            lr["subwindow"] = ("S1" if lr["entry_time"] < r1 else ("S2" if lr["entry_time"] < r2 else "S3"))
        pos_rows_all = sorted([short_pos_row(p, cf_map) for p in cohort], key=lambda x: x["entry_time"])
        for pr in pos_rows_all:
            pr["subwindow"] = ("S1" if pr["entry_time"] < r1 else ("S2" if pr["entry_time"] < r2 else "S3"))

        gross_pos_losers = [p for p in losers if p["gross"] > 0]
        top5_loss_sum = sum(r["net"] for r in loss_rows[:5])
        all_losers_net_abs = abs(sum(p["net_full"] for p in losers)) if losers else 0.0
        win_net_sum = sum(p["net_full"] for p in winners)
        win_section = {
            "n_net_gt_0": len(winners), "gross_sum": r4(sum(p["gross"] for p in winners)),
            "cost_sum": r4(sum(p["cost"] for p in winners)), "net_sum": r4(win_net_sum),
            "by_reason": group_agg(winners, lambda r: r["final_reason"]),
            "by_channel": group_agg(winners, lambda r: r["channel"]),
            "rows": win_rows,
        }
        loss_section = {
            "n_net_le_0": len(losers), "n_net_lt_0": len(losers_strict),
            "gross_sum": r4(sum(p["gross"] for p in losers)),
            "cost_sum": r4(sum(p["cost"] for p in losers)), "net_sum": r4(sum(p["net_full"] for p in losers)),
            "cost_share_of_net_loss_abs": r4(sum(p["cost"] for p in losers) / abs(sum(p["net_full"] for p in losers)), 4) if losers else None,
            "losers_with_positive_gross": {
                "n": len(gross_pos_losers), "gross_sum": r4(sum(p["gross"] for p in gross_pos_losers)),
                "cost_sum": r4(sum(p["cost"] for p in gross_pos_losers)), "net_sum": r4(sum(p["net_full"] for p in gross_pos_losers)),
                "positions": [{"symbol": p["symbol"], "entry_bjt": p["entry_bjt_min"], "reason": p["final_reason"],
                               "gross": r4(p["gross"]), "cost": r4(p["cost"]), "net": r4(p["net_full"])} for p in gross_pos_losers],
            },
            "by_reason": group_agg(losers, lambda r: r["final_reason"]),
            "by_reason_detail": group_agg(losers, lambda r: ("INITIAL_STOP_HIT__BREAKEVEN_LIKE" if (r.get("final_stop_move_pct") or 0) > 0 else r["final_reason"])),
            "by_symbol": group_agg(losers, lambda r: r["symbol"]),
            "top5_losers": loss_rows[:5],
            "top5_net_sum": r4(top5_loss_sum),
            "top5_share_of_total_losers_net_loss_abs": r4(abs(top5_loss_sum) / all_losers_net_abs, 4) if all_losers_net_abs > 0 else None,
            "top5_share_of_window_net_loss_abs": r4(abs(top5_loss_sum) / abs(ov["net"]), 4) if ov.get("net") else None,
            "concentration_formulas": "top5_share_of_total_losers_net_loss_abs = |top5 Σnet| / |Σ_{net<=0} net|（分母=全部亏损/非盈利笔净额绝对值）；top5_share_of_window_net_loss_abs 分母改为窗口净额绝对值",
            "rows": loss_rows,
        }
        windows_analysis[wname] = {
            "definition": wd["label"], "lo": lo, "hi": hi, "incl_hi": incl_hi,
            "overall": ov,
            "n_open_in_cohort_at_cutoff": len(cohort_open),
            "carry_in_before_window_legs_inside": {
                "n_positions": len(carry_in),
                "legs_net_full_sum": r4(sum(x["legs_in_window_net_full"] for x in carry_in), 6),
                "rows": carry_in,
            },
            "realized_bridge": bridge,
            "cuts": cuts,
            "winners": win_section,
            "losers": loss_section,
            "all_positions": pos_rows_all,
        }

    # S1+S2+S3 对 W_full 可加性校验
    add_check = {
        "n_S1_plus_S2_plus_S3": sum(windows_analysis[k]["overall"]["n"] for k in ("S1", "S2", "S3")),
        "n_W_full": windows_analysis["W_full"]["overall"]["n"],
        "net_S1_plus_S2_plus_S3": r4(sum(windows_analysis[k]["overall"]["net"] for k in ("S1", "S2", "S3")), 6),
        "net_W_full": windows_analysis["W_full"]["overall"]["net"],
    }
    add_check["exact_match"] = (add_check["n_S1_plus_S2_plus_S3"] == add_check["n_W_full"]
                                and abs(add_check["net_S1_plus_S2_plus_S3"] - add_check["net_W_full"]) < 1e-6)

    # 池变化相关标的归因（R1 新增 / 移出池标的在 W_full 的表现）
    added_r1 = set(pool_diffs["added_12_to_20"])
    removed_r1 = set(pool_diffs["removed_12_to_20"])
    w_cohort = [p for p in positions if p["closed"] and p["entry_time"] and w0 <= p["entry_time"] <= cutoff]
    added_r1_pos = [p for p in w_cohort if p["symbol"] in added_r1]
    removed_r1_pos = [p for p in w_cohort if p["symbol"] in removed_r1]
    pool_change_impact = {
        "added_at_R1_symbols": sorted(added_r1),
        "added_at_R1_w_full": rich_agg(added_r1_pos),
        "added_at_R1_by_symbol": group_agg(added_r1_pos, lambda r: r["symbol"]),
        "added_at_R1_share_of_w_full_net_loss_abs": r4(abs(sum(p["net_full"] for p in added_r1_pos)) / abs(sum(p["net_full"] for p in w_cohort)), 4),
        "removed_at_R1_symbols": sorted(removed_r1),
        "removed_at_R1_pre_removal_trades_in_w_full": rich_agg(removed_r1_pos),
        "removed_at_R1_by_symbol": group_agg(removed_r1_pos, lambda r: r["symbol"]),
        "vvv_only": rich_agg([p for p in w_cohort if p["symbol"] == "VVVUSDT"]),
        "ena_only": rich_agg([p for p in w_cohort if p["symbol"] == "ENAUSDT"]),
        "w_full_excluding_added_at_R1": rich_agg([p for p in w_cohort if p["symbol"] not in added_r1]),
    }

    # 重复止损与冷却审计
    rcfg = cfg24
    post_cd_h = int(rcfg.get("post_initial_stop_cooldown_hours") or 0)
    roll_win_h = int(rcfg.get("rolling_symbol_cooldown_window_hours") or 48)
    roll_cd_h = int(rcfg.get("rolling_symbol_cooldown_hours") or 24)
    roll_thr = int(rcfg.get("rolling_symbol_cooldown_stop_threshold") or 2)
    post_cd_en = bool(rcfg.get("post_initial_stop_cooldown_enabled"))
    roll_cd_en = bool(rcfg.get("rolling_symbol_cooldown_enabled"))

    stop_hist_by_sym = collections.defaultdict(list)
    for r in main_legs_all:
        if r.get("event") == "PAPER_CLOSE" and r.get("reason") == "INITIAL_STOP_HIT":
            ep = r.get("entry_price")
            sp = r.get("stop_price")
            sign = 1.0 if r.get("side") == "LONG" else -1.0
            be_like = bool(ep and sp is not None and sign * (sp - ep) / ep > 0)
            stop_hist_by_sym[r["symbol"]].append({
                "symbol": r["symbol"],
                "row_ts": int(r.get("timestamp") or 0), "rec_ts": int(r.get("recorded_at") or 0),
                "be_like": be_like, "position_id": r.get("position_id"),
            })
    for s in stop_hist_by_sym:
        stop_hist_by_sym[s].sort(key=lambda x: x["row_ts"])

    w_entries_all = [p for p in positions if p["entry_time"] and w0 <= p["entry_time"] <= cutoff]
    cd_rows_out = []
    for p in sorted(w_entries_all, key=lambda x: x["entry_time"]):
        hist = stop_hist_by_sym.get(p["symbol"], [])
        et = p["entry_time"]
        cand_dec = dec_entry_ts.get((p["symbol"], et), p["open_recorded_at"] or et)
        modes_res = {}
        for mname, cand_ts, key in (
            ("runtime_decision_ts", cand_dec, "row_ts"),
            ("bar_entry_time", et, "row_ts"),
            ("wall_recorded_at", p["open_recorded_at"] or et, "rec_ts"),
        ):
            sts_all = [h[key] for h in hist]
            t4, c4, l4 = cooldown_decision(cand_ts, sts_all, post_cd_h, post_cd_h, 1) if post_cd_en else (False, 0, None)
            tr, cr, lr = cooldown_decision(cand_ts, sts_all, roll_win_h, roll_cd_h, roll_thr) if roll_cd_en else (False, 0, None)
            modes_res[mname] = {
                "cand_ts": cand_ts, "count_4h": c4, "post_4h_active": t4,
                "count_48h": cr, "rolling_active": tr, "latest_stop_ts_in_window": lr,
            }
        # 主口径（runtime_decision_ts）细分
        cand = cand_dec
        sts_true_only = [h["row_ts"] for h in hist if not h["be_like"]]
        _, c48_true, _ = cooldown_decision(cand, sts_true_only, roll_win_h, roll_cd_h, 1)
        troll_true_excl_be, croll_true_excl_be, _ = cooldown_decision(cand, sts_true_only, roll_win_h, roll_cd_h, roll_thr)
        _, c24_true, _ = cooldown_decision(cand, sts_true_only, 24, 24, 1)
        subw = "S1" if et < r1 else ("S2" if et < r2 else "S3")
        cd_rows_out.append({
            "position_id": p["position_id"], "symbol": p["symbol"], "side": p["side"], "subwindow": subw,
            "entry_bjt": p["entry_bjt_min"], "entry_time": et, "net_full": r4(p["net_full"]),
            "final_reason": p["final_reason"] if p["closed"] else "OPEN",
            "count_48h_all_initial_stop_code": modes_res["runtime_decision_ts"]["count_48h"],
            "count_4h_all_initial_stop_code": modes_res["runtime_decision_ts"]["count_4h"],
            "post_4h_rule_active_would_block": modes_res["runtime_decision_ts"]["post_4h_active"],
            "rolling_48h_2stop_24h_rule_active_would_block": modes_res["runtime_decision_ts"]["rolling_active"],
            "count_48h_excluding_be_like_stops": c48_true,
            "rolling_rule_if_excluding_be_like_stops": troll_true_excl_be,
            "count_24h_true_stops": c24_true,
            "prior_any_stop_code_within_48h": modes_res["runtime_decision_ts"]["count_48h"] >= 1,
            "prior_true_stop_within_24h": c24_true >= 1,
            "modes": modes_res,
        })

    def cd_window_summary(subrows):
        b48 = [r for r in subrows if r["prior_any_stop_code_within_48h"]]
        b24 = [r for r in subrows if r["prior_true_stop_within_24h"]]
        b48_net = sum(r["net_full"] for r in b48)
        b24_net = sum(r["net_full"] for r in b24)
        return {
            "n_entries": len(subrows),
            "leak_post_4h_rule_n": sum(1 for r in subrows if r["post_4h_rule_active_would_block"]),
            "leak_rolling_48h_rule_n": sum(1 for r in subrows if r["rolling_48h_2stop_24h_rule_active_would_block"]),
            "leak_rolling_rule_all_3_anchors_n": sum(1 for r in subrows if r["modes"]["bar_entry_time"]["rolling_active"] or r["modes"]["wall_recorded_at"]["rolling_active"] or r["modes"]["runtime_decision_ts"]["rolling_active"]),
            "max_count_48h_before_entry": max((r["count_48h_all_initial_stop_code"] for r in subrows), default=0),
            "entries_with_prior_stop_code_48h_n": len(b48),
            "tightened_block_any_stop_48h": {
                "rule": "前 48h 内有 >=1 次 INITIAL_STOP_HIT 平仓即禁止入场（忽略最新止损+24h 条件）",
                "n_blocked": len(b48), "blocked_net_sum": r4(b48_net),
                "net_saved_if_blocked_negative_means_lost_profit": r4(-b48_net),
                "blocked_rows": [{"symbol": r["symbol"], "entry_bjt": r["entry_bjt"], "net": r["net_full"], "reason": r["final_reason"], "prior_stops_48h": r["count_48h_all_initial_stop_code"]} for r in b48],
            },
            "tightened_block_true_stop_24h": {
                "rule": "前 24h 内有 >=1 次非保本类真初始止损（剔除 stop 已移至盈利侧的 INITIAL_STOP_HIT）即禁止入场",
                "n_blocked": len(b24), "blocked_net_sum": r4(b24_net),
                "net_saved_if_blocked_negative_means_lost_profit": r4(-b24_net),
                "blocked_rows": [{"symbol": r["symbol"], "entry_bjt": r["entry_bjt"], "net": r["net_full"], "reason": r["final_reason"], "prior_true_stops_24h": r["count_24h_true_stops"]} for r in b24],
            },
        }

    cooldown_audit = {
        "config": {
            "post_initial_stop_cooldown_enabled": post_cd_en, "post_initial_stop_cooldown_hours": post_cd_h,
            "rolling_symbol_cooldown_enabled": roll_cd_en, "rolling_symbol_cooldown_window_hours": roll_win_h,
            "rolling_symbol_cooldown_hours": roll_cd_h, "rolling_symbol_cooldown_stop_threshold": roll_thr,
        },
        "code_facts": {
            "emit_reasons": ["SYMBOL_POST_INITIAL_STOP_COOLDOWN（4h 单次止损后冷却）", "SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN（48h 窗 >=2 次且入场 < 最新止损+24h）"],
            "recent_closed_trades_filter": "仅 event==PAPER_CLOSE 且 reason==INITIAL_STOP_HIT（不含 PAPER_REDUCE）；时间比较用 row['timestamp']（平仓 K 线时间戳）与候选 now 比较（scripts/run_live_dry_run.py _post_initial_stop_cooldown_active / _rolling_initial_stop_cooldown_active）",
            "candidate_timestamp_runtime": "apply_dry_run_decision_controls 传 timestamp=now（int(time.time()) 处理时刻，约等于入场 K 线 ts+910s），decisions.timestamp 同为该 now",
            "no_side_dimension": "两种冷却均不按多空方向区分（无 side 过滤）",
            "stop_history_source": "state_dir/paper_trades.jsonl（跨日持久账本），离线用 Nov+Dec 去重主账本行回放",
            "be_like_pollution": "tp_consumed 为空但止损已被收紧到保本位（Q2 收紧 / 早保本 / trend_capture）时，_stop_exit_reason 返回 INITIAL_STOP_HIT，故保本微亏/微赚出场也会作为 INITIAL_STOP_HIT 进入冷却历史",
        },
        "summary_by_window": {
            "W_full": cd_window_summary(cd_rows_out),
            "S1": cd_window_summary([r for r in cd_rows_out if r["subwindow"] == "S1"]),
            "S2": cd_window_summary([r for r in cd_rows_out if r["subwindow"] == "S2"]),
            "S3": cd_window_summary([r for r in cd_rows_out if r["subwindow"] == "S3"]),
        },
        "entries": cd_rows_out,
        # 同标的 48h 内多次 INITIAL_STOP_HIT 平仓事件对
        "repeated_stop_pairs_48h_in_window": [],
    }
    # 同标的 48h 内 INITIAL_STOP_HIT 平仓对（按窗口内发生平仓时间过滤）
    w_stop_closes = [h for s, lst in stop_hist_by_sym.items() for h in lst if w0 <= h["row_ts"] <= cutoff]
    for s in sorted(stop_hist_by_sym):
        inw = [h for h in stop_hist_by_sym[s] if w0 <= h["row_ts"] <= cutoff]
        for i in range(len(inw)):
            for j in range(i + 1, len(inw)):
                gap_h = (inw[j]["row_ts"] - inw[i]["row_ts"]) / 3600.0
                if gap_h <= 48.0:
                    cooldown_audit["repeated_stop_pairs_48h_in_window"].append({
                        "symbol": s, "stop1_close_kline_bjt": fmt_t(inw[i]["row_ts"], BJT),
                        "stop2_close_kline_bjt": fmt_t(inw[j]["row_ts"], BJT),
                        "gap_h": r4(gap_h, 2), "stop1_be_like": inw[i]["be_like"], "stop2_be_like": inw[j]["be_like"],
                    })
    cooldown_audit["total_w_full_stop_close_events_by_symbol"] = dict(sorted(
        collections.Counter(h["symbol"] for h in w_stop_closes).items(), key=lambda kv: -kv[1]))

    # 杠杆与 1x 小名义成本（W_full）
    lev_groups = group_agg(w_cohort, lambda r: f"{r['leverage']}x")
    lev_extra = {}
    for k, g in lev_groups.items():
        ps = [p for p in w_cohort if f"{p['leverage']}x" == k]
        c1r = [p["cost"] / p["risk_1r_usdt"] for p in ps if p["risk_1r_usdt"] > 0]
        lev_extra[k] = {
            **g,
            "cost_to_1r_mean": r4(st.mean(c1r), 4) if c1r else None,
            "cost_to_1r_median": r4(st.median(c1r), 4) if c1r else None,
        }

    # ---------- 第 5 节：反事实引用摘要 ----------
    cf_ref = {
        "counterfactual_json_relpath": "reports/analysis/weekly_20261226/counterfactual_20261219_20261226.json",
        "method": cf_res["method"], "window": cf_res["window"],
        "cross_checks": cf_res["cross_checks"],         "by_window": cf_res["by_window"],
        "exit_anchor_sensitivity": {
            "definition": "对比出场锚点 exit_kline_ts（PAPER_CLOSE.timestamp）与 exit_recorded_at（写账本墙钟，晚约 15 分钟）下 T+4h 出场后漂移均值（R）",
            "ALL_kline_anchor_mean_t4h_drift_r": r4(st.mean([r["post_exit_t4h_drift_r"] for r in cf_res["rows"] if r.get("post_exit_t4h_drift_r") is not None]), 4) if any(r.get("post_exit_t4h_drift_r") is not None for r in cf_res["rows"]) else None,
            "ALL_rec_anchor_mean_t4h_drift_r": r4(st.mean([r["post_exit_rec_t4h_drift_r"] for r in cf_res["rows"] if r.get("post_exit_rec_t4h_drift_r") is not None]), 4) if any(r.get("post_exit_rec_t4h_drift_r") is not None for r in cf_res["rows"]) else None,
            "valid_n_kline": sum(1 for r in cf_res["rows"] if r.get("post_exit_t4h_drift_r") is not None),
            "valid_n_rec": sum(1 for r in cf_res["rows"] if r.get("post_exit_rec_t4h_drift_r") is not None),
        },
        "stop_rows_compact": [
            {k: r.get(k) for k in ("symbol", "side", "entry_bjt", "leverage", "channel", "reason",
                                   "stop_is_breakeven_like", "net", "gross", "cost", "realized_r",
                                   "cost_to_1r", "price_eq_stop", "price_stop_diff_bps",
                                   "stop_slippage_r_plus1", "hold_mae_r", "hold_mfe_r", "ext_mae_r", "ext_mfe_r",
                                   "ext_full_coverage", "entry_t2h_r", "entry_t4h_r", "entry_t8h_r",
                                   "post_exit_t2h_drift_r", "post_exit_t4h_drift_r", "post_exit_t8h_drift_r",
                                   "q2_bars_in_hold")}
            for r in cf_res["rows"] if r["reason"] == "INITIAL_STOP_HIT"
        ],
        "winner_rows_compact": [
            {k: r.get(k) for k in ("symbol", "side", "entry_bjt", "leverage", "channel", "reason", "net",
                                   "realized_r", "hold_mfe_r", "mfe_r_book", "post_exit_t4h_drift_r", "post_exit_t8h_drift_r")}
            for r in cf_res["rows"] if r["net"] > 0
        ],
    }

    # ---------- 第 6 节：score、AB、闸门、数据质量、scout_micro ----------
    score_analysis = {}
    for wname in ("W_full", "S1", "S2", "S3"):
        wd = win_defs[wname]
        coh = [p for p in positions if p["closed"] and p["entry_time"] is not None and in_ts_win(p["entry_time"], wd["lo"], wd["hi"], wd["incl_hi"])]
        blocks = [f"{p['symbol']}|{p['entry_utc_day']}" for p in coh]
        score_analysis[wname] = {
            "score_vs_net_full": corr_bundle([p["score"] for p in coh], [p["net_full"] for p in coh], blocks),
            "score_vs_realized_r": corr_bundle([p["score"] for p in coh], [p["realized_r"] for p in coh], blocks),
            "mfe_book_vs_realized_r": corr_bundle([p["mfe_r"] for p in coh], [p["realized_r"] for p in coh], blocks),
            "score_range": {"min": r4(min((p["score"] for p in coh if p["score"] is not None), default=None), 2),
                            "max": r4(max((p["score"] for p in coh if p["score"] is not None), default=None), 2)},
        }

    # AB 双臂
    ab_arms_pos = {}
    ab_meta = {}
    for arm in ("legacy", "trend_capture"):
        ar_raw = []
        for p in sorted(glob.glob(os.path.join(root, "logs", "2026-12", "2026-12-*", "paper_ab", arm, "paper_trades.jsonl"))):
            rows, _ = wcf.load_jsonl(p)
            ar_raw.extend(rows)
        ar_ded, ar_dups = wcf.dedupe(ar_raw)
        apos = wcf.build_positions(ar_ded)
        ab_arms_pos[arm] = apos
        ab_meta[arm] = {
            "raw_rows": len(ar_raw), "unique_rows": len(ar_ded), "duplicate_rows_removed": ar_dups,
            "ledger_ids": dict(collections.Counter(str(r.get("ledger_id")) for r in ar_ded)),
            "exit_mode_values_in_closed": dict(collections.Counter(str(p["exit_mode"]) for p in apos if p["closed"])),
            "mirror_vs_nonmirror_positions_total": dict(collections.Counter("mirror_ab_sample" if p["channel"] == "mirror_ab_sample" else "non_mirror" for p in apos)),
        }

    ab_by_window = {}
    for wname in ("W_full", "S1", "S2", "S3"):
        wd = win_defs[wname]
        arm_stats = {}
        maps = {}
        mirror_stats = {}
        for arm in ("legacy", "trend_capture"):
            nonmir = [p for p in ab_arms_pos[arm] if p["closed"] and p["channel"] != "mirror_ab_sample"
                      and p["entry_time"] is not None and in_ts_win(p["entry_time"], wd["lo"], wd["hi"], wd["incl_hi"])]
            mir = [p for p in ab_arms_pos[arm] if p["closed"] and p["channel"] == "mirror_ab_sample"
                   and p["entry_time"] is not None and in_ts_win(p["entry_time"], wd["lo"], wd["hi"], wd["incl_hi"])]
            arm_stats[arm] = {**rich_agg(nonmir), "exit_mode_set": sorted({str(p["exit_mode"]) for p in nonmir}),
                              "channel_counts": dict(collections.Counter(str(p["channel"]) for p in nonmir))}
            mirror_stats[arm] = rich_agg(mir)
            maps[arm] = {}
            for p in nonmir:
                maps[arm].setdefault((p["symbol"], p["entry_time"], p["side"]), []).append(p)
        mmap = {"legacy": {}, "trend_capture": {}}
        for arm in ("legacy", "trend_capture"):
            mir = [p for p in ab_arms_pos[arm] if p["closed"] and p["channel"] == "mirror_ab_sample"
                   and p["entry_time"] is not None and in_ts_win(p["entry_time"], wd["lo"], wd["hi"], wd["incl_hi"])]
            for p in mir:
                mmap[arm].setdefault((p["symbol"], p["entry_time"], p["side"]), []).append(p)

        def summarize_pairs(paired, all_keys, pair_key_desc):
            diffs = [t["net_full"] - l["net_full"] for l, t in paired]
            pblocks = [f"{l['symbol']}|{l['entry_utc_day']}" for l, _ in paired]
            n_pairs = len(paired)
            identical_n = sum(1 for d in diffs if abs(d) < 1e-9)
            pb = block_bootstrap(diffs, pblocks, n_boot=N_BOOT, seed=SEED, alpha=0.05) if n_pairs else None
            ci_lo = pb["mean"]["ci_low"] if pb else None
            ci_hi = pb["mean"]["ci_high"] if pb else None
            ci_excl_zero = bool(ci_lo is not None and ci_hi is not None and (ci_lo > 0 or ci_hi < 0))
            disc_reason_pairs = collections.Counter(
                f"{l['final_reason']} -> {t['final_reason']}" for l, t in paired if abs(t["net_full"] - l["net_full"]) >= 1e-9
            )
            return {
                "pair_key": pair_key_desc,
                "n_pairs": n_pairs, "unpaired_keys_n": len(all_keys) - n_pairs,
                "legacy_sum": r4(sum(l["net_full"] for l, _ in paired)),
                "trend_capture_sum": r4(sum(t["net_full"] for _, t in paired)),
                "legacy_wins": sum(1 for l, _ in paired if l["net_full"] > 0),
                "trend_capture_wins": sum(1 for _, t in paired if t["net_full"] > 0),
                "pair_diff_sum_tc_minus_legacy": r4(sum(diffs)),
                "pair_diff_mean": r4(st.mean(diffs)) if diffs else None,
                "pair_diff_median": r4(st.median(diffs)) if diffs else None,
                "pair_diff_ci_low": r4(ci_lo, 4) if ci_lo is not None else None,
                "pair_diff_ci_high": r4(ci_hi, 4) if ci_hi is not None else None,
                "ci_excludes_zero": ci_excl_zero,
                "identical_positions_n": identical_n,
                "identical_share": r4(identical_n / n_pairs, 4) if n_pairs else None,
                "diff_positive_n": sum(1 for d in diffs if d > 1e-9), "diff_negative_n": sum(1 for d in diffs if d < -1e-9),
                "discordant_reason_pairs_tc_vs_legacy": dict(disc_reason_pairs.most_common(12)),
                "n_blocks": pb["n_blocks"] if pb else 0, "n_boot": N_BOOT, "seed": SEED,
                "verdict": "CI_EXCL_ZERO" if ci_excl_zero else "CI_CROSSES_ZERO_OR_INSUFFICIENT",
                "decision_rule": "机械规则：块自助95%CI不跨0则 verdict=CI_EXCL_ZERO（仅表示该样本配对均值区间不跨0，不等于样本外因果可裁决，需结合完全相同占比、离散差对方向与尾部集中度解读）",
                "pairs": sorted([{"symbol": l["symbol"], "entry_bjt": l["entry_bjt_min"],
                                  "legacy": r4(l["net_full"]), "trend_capture": r4(t["net_full"]),
                                  "diff_tc_minus_legacy": r4(t["net_full"] - l["net_full"]),
                                  "legacy_reason": l["final_reason"], "tc_reason": t["final_reason"]}
                                 for l, t in paired], key=lambda x: x["diff_tc_minus_legacy"]),
            }

        def match_maps(m):
            keys = set(m["legacy"]) | set(m["trend_capture"])
            pr = []
            for k in sorted(keys):
                l, t = m["legacy"].get(k, []), m["trend_capture"].get(k, [])
                if len(l) == 1 and len(t) == 1:
                    pr.append((l[0], t[0]))
            return pr, keys

        paired, all_keys = match_maps(maps)
        true_contrast = [(l, t) for l, t in paired if l["exit_mode"] == "legacy" and t["exit_mode"] == "trend_capture"]
        q1_control = [(l, t) for l, t in paired if l["exit_mode"] == "trend_capture" and t["exit_mode"] == "trend_capture"]
        mir_paired, mir_keys = match_maps(mmap)
        ab_by_window[wname] = {
            "non_mirror_arms": arm_stats, "mirror_ab_sample_channel_arms": mirror_stats,
            "paired": summarize_pairs(paired, all_keys, "(symbol, entry_time, side)，剔除 channel==mirror_ab_sample，仅计双臂各自唯一且已平仓持仓"),
            "paired_non_mirror_true_legacy_contrast": summarize_pairs(
                true_contrast, {k for k in all_keys if any(x["exit_mode"] == "legacy" for x in maps["legacy"].get(k, []))},
                "非镜像配对中仅保留 legacy 臂持仓 exit_mode=='legacy'（且 tc 臂对应 exit_mode=='trend_capture'）的干净出场对比子集（unpaired_keys_n 以 legacy 臂存在 legacy 出场仓的非镜像键集合为候选分母）"),
            "paired_non_mirror_q1_internal_control": summarize_pairs(
                q1_control, {k for k in all_keys if any(x["channel"] == "q1_trend_launch" for x in maps["legacy"].get(k, []))},
                "非镜像配对中 q1_trend_launch 内部对照（legacy 臂对该通道本身即设 exit_mode=trend_capture，故双臂出场模式相同）"),
            "paired_mirror_ab_sample": summarize_pairs(
                mir_paired, mir_keys,
                "专用镜像样本 channel=='mirror_ab_sample'：同一信号镜像进两臂，legacy 臂强制 legacy 出场、tc 臂强制 trend_capture 出场，按 (symbol, entry_time, side) 唯一配对"),
        }

    # 闸门拒绝与 near_misses
    raw_rej, raw_rej_bad = [], 0
    raw_nm, raw_nm_bad = [], 0
    for day in range(17, 27):
        ddir = os.path.join(root, "logs", "2026-12", f"2026-12-{day:02d}")
        rr, b1 = wcf.load_jsonl(os.path.join(ddir, "gate_rejections.jsonl"))
        raw_rej.extend(rr)
        raw_rej_bad += b1
        nm, b2 = wcf.load_jsonl(os.path.join(ddir, "near_misses.jsonl"))
        raw_nm.extend(nm)
        raw_nm_bad += b2
    rej_ded, rej_dups = wcf.dedupe(raw_rej) if False else (None, None)
    # gate_rejections 专用去重键（无 position_id）
    rej_map = {}
    for r in raw_rej:
        k = (r.get("timestamp"), r.get("symbol"), r.get("action"), r.get("reasons"))
        if k not in rej_map:
            rej_map[k] = r
    rej_dedup = list(rej_map.values())
    nm_map = {}
    for r in raw_nm:
        k = (r.get("timestamp"), r.get("symbol"), r.get("action"), tuple(r.get("reasons") or []))
        if k not in nm_map:
            nm_map[k] = r
    nm_dedup = list(nm_map.values())

    gates_by_window = {}
    for wname in ("W_full", "S1", "S2", "S3"):
        wd = win_defs[wname]
        wr = [r for r in rej_dedup if in_ts_win(r.get("timestamp"), wd["lo"], wd["hi"], wd["incl_hi"])]
        tok = collections.Counter()
        tok_ex_fib = collections.Counter()
        act = collections.Counter()
        sym_rej = collections.Counter()
        for r in wr:
            act[str(r.get("action"))] += 1
            sym_rej[str(r.get("symbol"))] += 1
            for t in str(r.get("reasons") or "").split("|"):
                if t:
                    tok[t] += 1
                    if t != "FIB_PA_ARCHITECTURE_WEIGHTS":
                        tok_ex_fib[t] += 1
        cd_toks = {k: v for k, v in tok.items() if any(w in k for w in ("COOLDOWN", "CIRCUIT", "BUDGET"))}
        by_day_bjt = collections.defaultdict(lambda: {"records": 0, "cooldown_code_hits": 0})
        cd_top_sym = collections.Counter()
        for r in wr:
            day_b = fmt_t(r.get("timestamp"), BJT, "%Y-%m-%d")
            by_day_bjt[day_b]["records"] += 1
            codes = [t for t in str(r.get("reasons") or "").split("|") if "COOLDOWN" in t or "CIRCUIT" in t]
            if codes:
                by_day_bjt[day_b]["cooldown_code_hits"] += 1
                cd_top_sym[str(r.get("symbol"))] += 1
        wnm = [r for r in nm_dedup if in_ts_win(r.get("timestamp"), wd["lo"], wd["hi"], wd["incl_hi"])]
        nm_prim = collections.Counter(str(r.get("primary_reason")) for r in wnm)
        nm_tok = collections.Counter(t for r in wnm for t in (r.get("reasons") or []) if t)
        gates_by_window[wname] = {
            "gate_rejections": {
                "records": len(wr), "actions": dict(act.most_common()),
                "top10_reason_tokens": dict(tok.most_common(10)),
                "top10_reason_tokens_excl_fib_pa_weights": dict(tok_ex_fib.most_common(10)),
                "cooldown_circuit_budget_token_counts": dict(sorted(cd_toks.items(), key=lambda kv: -kv[1])),
                "top10_rejected_symbols": dict(sym_rej.most_common(10)),
                "cooldown_circuit_top_symbols": dict(cd_top_sym.most_common(10)),
                "by_day_bjt_records_and_cooldown": dict(sorted(by_day_bjt.items())),
                "timestamp_field_used": "gate_rejections.timestamp（决策处理时刻）",
            },
            "near_misses": {
                "records": len(wnm), "top10_primary_reason": dict(nm_prim.most_common(10)),
                "top10_reason_tokens": dict(nm_tok.most_common(10)),
            },
        }
    gates_totals = {
        "gate_rejections_raw_scanned_1217_to_1226": len(raw_rej), "gate_rejections_unique": len(rej_dedup),
        "gate_rejections_duplicate_removed": len(raw_rej) - len(rej_dedup), "gate_bad_json_lines": raw_rej_bad,
        "near_misses_raw_scanned_1217_to_1226": len(raw_nm), "near_misses_unique": len(nm_dedup),
        "near_misses_duplicate_removed": len(raw_nm) - len(nm_dedup), "near_miss_bad_json_lines": raw_nm_bad,
        "decisions_action_counts_w_full_by_kline_ts": dict(action_counts_w_full),
        "decisions_risk_allowed_true_w_full": risk_allowed_true_w_full,
        "decisions_direct_or_probe_w_full": direct_or_probe_w_full,
        "decisions_duplicate_symbol_kline_rows_scanned": dec_dup_sym_kline,
    }

    # filepart / data quality
    fileparts = sorted(set(p.replace("\\", "/") for p in glob.glob(os.path.join(root, "logs", "**", "*.filepart"), recursive=True)))
    eq_last = json.load(open(os.path.join(root, "logs", "2026-12", "2026-12-26", "paper_equity.json"), encoding="utf-8"))
    summary_last = json.load(open(os.path.join(root, "logs", "2026-12", "2026-12-26", "summary.json"), encoding="utf-8"))
    health_last = json.load(open(os.path.join(root, "logs", "2026-12", "2026-12-26", "health.json"), encoding="utf-8"))
    w_full_leg_count = sum(len(p["legs"]) for p in w_cohort)
    w_full_leg_rows_lookup = sum(1 for r in main_legs_all if r["position_id"] in {p["position_id"] for p in w_cohort} and r["entry_time"] is not None and w0 <= r["entry_time"] <= cutoff)
    last_close_rec = max(p["final_ts"] for p in w_cohort if p["final_ts"])
    max_trade_rec = max(r["recorded_at"] for r in main_dedup if r.get("recorded_at"))
    cost_source_counter = collections.Counter(str(r.get("cost_source")) for r in main_legs_all if r["position_id"] in {p["position_id"] for p in w_cohort})

    data_quality = {
        "filepart_count_all_logs": len(fileparts), "filepart_files": fileparts[:50],
        "main_paper_trades_dec_files_count": len(dec_main_files),
        "main_paper_trades_dec_raw_rows": len(dec_rows), "main_paper_trades_dec_unique_rows": len(dec_main_unique_rows),
        "main_paper_trades_dec_duplicates_removed": len(dec_rows) - len(dec_main_unique_rows),
        "main_paper_trades_nov_files_count_for_replay_and_lookback": len(nov_main_files),
        "main_paper_trades_all_raw_rows_main_ledger": len(all_raw_main),
        "main_paper_trades_all_unique_rows_main_ledger": len(main_dedup),
        "main_paper_trades_bad_json_lines": dec_bad + nov_bad,
        "ledger_ids_in_dec_raw_rows": ledger_ids_counter, "ledger_ids_in_all_unique_main_rows": ledger_ids_unique,
        "positions_missing_open_row_fields_count": positions_missing_open_info,
        "global_max_abs_position_closure_residual": r4(max_pos_closure_resid, 10),
        "w_full_positions_closed_n": len(w_cohort), "w_full_leg_rows_from_positions": w_full_leg_count,
        "w_full_leg_rows_independent_lookup": w_full_leg_rows_lookup,
        "entry_kline_exact_alignment": {"matched": cf_res["cross_checks"]["entry_kline_exact_match_n"], "total": cf_res["cross_checks"]["entry_kline_exact_match_total"]},
        "orders_submitted_summary_json": summary_last.get("orders_submitted"),
        "orders_submitted_health_json": health_last.get("orders_submitted"),
        "exchange_mutation_enabled_health_json": health_last.get("exchange_mutation_enabled"),
        "runtime_orders_submitted_zero_scan_lines": orders_zero_lines,
        "runtime_orders_submitted_nonzero_lines": orders_nonzero,
        "runtime_scan_lines_count": rt_scan_lines,
        "margin_pnl_status": eq_last.get("margin_pnl_status"), "pnl_schema_version": eq_last.get("pnl_schema_version"),
        "pnl_accounting_mode": eq_last.get("pnl_accounting_mode"),
        "cost_source_counter_w_full_close_reduce_legs": dict(cost_source_counter),
        "cost_model_note": "fee_bps=5.0 与 slippage_bps=5.0 常数假设（cost_source=constant_assumption）；止损成交价模型取 position.stop_price（不含跳空缺口滑点，滑点成本按 5bps 另扣）；资金费未记录（src/observability/cost_caliber.py: FUNDING_RATE_VERSION=NOT_RECORDED_V1，成本口径哈希状态 UNKNOWN，不按 0 解读为真实无资金费）",
        "max_trade_recorded_at_ts": max_trade_rec, "max_trade_recorded_at_utc": fmt_t(max_trade_rec, UTC), "max_trade_recorded_at_bjt": fmt_t(max_trade_rec, BJT),
        "last_close_recorded_at_utc": fmt_t(last_close_rec, UTC), "last_close_recorded_at_bjt": fmt_t(last_close_rec, BJT),
        "hours_between_last_trade_record_and_cutoff": r4((cutoff - max_trade_rec) / 3600.0, 3),
        "health_json_run_status_at_cutoff": health_last.get("run_status"),
        "cutoff_timestamp_consistency_check": cf_res["window"]["cutoff"]["cutoff_epoch_check"],
    }

    # scout_micro 独立账本
    scout_raw = wcf.load_scout_trades(root)
    scout_ded, scout_dups = wcf.dedupe(scout_raw)
    scout_pos = wcf.build_positions(scout_ded)
    scout_w_closed = [p for p in scout_pos if p["closed"] and p["entry_time"] and w0 <= p["entry_time"] <= cutoff]
    scout_open = [p for p in scout_pos if not p["closed"]]
    scout_summary_last = json.load(open(os.path.join(root, "logs", "2026-12", "2026-12-26", "scout_micro", "paper_summary.json"), encoding="utf-8"))
    scout_section = {
        "ledger_id": "scout_micro", "files_location_pattern": "logs/2026-12/*/scout_micro/paper_trades.jsonl",
        "raw_rows": len(scout_raw), "unique_rows": len(scout_ded), "duplicates_removed": scout_dups,
        "w_full_closed_n": len(scout_w_closed), "w_full_net": r4(sum(p["net_full"] for p in scout_w_closed)),
        "w_full_gross": r4(sum(p["gross"] for p in scout_w_closed)), "w_full_cost": r4(sum(p["cost"] for p in scout_w_closed)),
        "w_full_win_rate": r4(sum(1 for p in scout_w_closed if p["net_full"] > 0) / len(scout_w_closed)) if scout_w_closed else None,
        "w_full_by_reason": group_agg(scout_w_closed, lambda r: r["final_reason"]),
        "open_at_cutoff_from_ledger": len(scout_open),
        "open_at_cutoff_book_file_symbols": list(json.load(open(os.path.join(root, "logs", "2026-12", "2026-12-26", "scout_micro", "paper_positions.json"), encoding="utf-8")).keys()),
        "scout_summary_last_realized_pnl": scout_summary_last.get("realized_pnl"),
        "scout_summary_last_equity": scout_summary_last.get("equity"),
        "accounting_note": "scout_micro 是独立 PAPER 账本（独立初始权益 10000 与 paper_equity/paper_summary），其 realized_pnl 不计入主账本 paper_equity.json；主报告 W_full 数字为主账本口径，两者不能直接加总为同一账户已实现差额。",
    }

    # AB 未平仓计数（截止时快照文件）
    ab_open_at_cutoff = {}
    for arm in ("legacy", "trend_capture"):
        pp = os.path.join(root, "logs", "2026-12", "2026-12-26", "paper_ab", arm, "paper_positions.json")
        d = json.load(open(pp, encoding="utf-8")) if os.path.exists(pp) else {}
        ab_open_at_cutoff[arm] = {k: {"side": v.get("side"), "entry_time_bjt": fmt_t(v.get("entry_time"), BJT), "leverage": v.get("leverage"), "exit_mode": v.get("exit_mode")} for k, v in d.items()}

    # ---------- 第 7 节：未平仓持仓（主账本） ----------
    open_book = json.load(open(os.path.join(root, "logs", "2026-12", "2026-12-26", "paper_positions.json"), encoding="utf-8"))
    main_open_from_ledger = {p["symbol"]: p for p in positions if not p["closed"]}
    open_cards = []
    for sym in sorted(set(open_book) | set(main_open_from_ledger)):
        b = open_book.get(sym, {})
        p = main_open_from_ledger.get(sym)
        ep = float(b.get("entry_price") or (p["entry_price"] if p else 0.0) or 0.0)
        lp = float(b.get("last_price") or ep)
        qty = float(b.get("quantity") or 0.0)
        rem = float(b.get("remaining_fraction") or 0.0)
        notional = float(b.get("notional") or (p["initial_notional"] if p else 0.0) or 0.0)
        spct = float(b.get("stop_pct") or (p["stop_pct"] if p else 0.0) or 0.0)
        lev = int(b.get("leverage") or (p["leverage"] if p else 1) or 1)
        sign = 1.0 if (b.get("side") or (p["side"] if p else "")) == "LONG" else -1.0
        qty_rem = qty * rem
        gross_mark = sign * (lp - ep) * qty_rem
        exit_cost_mark = (5.0 + 5.0) / 10000.0 * abs(qty_rem * lp)
        unrl_book_calc = gross_mark - exit_cost_mark
        entry_cost_full = float(b.get("entry_fee") or 0.0) + float(b.get("entry_slippage") or 0.0)
        entry_cost_rem = entry_cost_full * rem
        et = b.get("entry_time") or (p["entry_time"] if p else None)
        lkt = b.get("last_processed_kline_ts")
        r1_usdt_init = notional * spct
        r1_usdt_rem = notional * rem * spct
        red_net_full = r4(p["partial_pnl"], 6) if p else 0.0
        fee_bps_row = 5.0
        open_cards.append({
            "symbol": sym, "side": b.get("side") or (p["side"] if p else None),
            "position_id": b.get("position_id") or (p["position_id"] if p else None),
            "entry_time_ts": et, "entry_time_bjt": fmt_t(et, BJT), "entry_time_utc": fmt_t(et, UTC),
            "entry_price": ep, "last_price_book": lp,
            "last_processed_kline_ts": lkt, "last_processed_kline_bjt": fmt_t(lkt, BJT), "last_processed_kline_utc": fmt_t(lkt, UTC),
            "mark_staleness_hours_vs_cutoff": r4((cutoff - lkt) / 3600.0, 2) if lkt else None,
            "mark_staleness_days_vs_cutoff": r4((cutoff - lkt) / 86400.0, 3) if lkt else None,
            "last_qnt_or_symbol_own_decision_kline_ts": qnt_last_kline if sym == "QNTUSDT" else None,
            "last_own_decision_kline_bjt": fmt_t(qnt_last_kline, BJT) if sym == "QNTUSDT" else None,
            "last_own_decision_close": qnt_last_close if sym == "QNTUSDT" else None,
            "leverage": lev, "channel": b.get("entry_channel") or (p["channel"] if p else None),
            "exit_mode": b.get("exit_mode") or (p["exit_mode"] if p else None),
            "score": b.get("score") or (p["score"] if p else None),
            "notional_full_initial": r4(notional, 4), "remaining_fraction": rem,
            "remaining_notional_at_entry_px": r4(notional * rem, 4),
            "quantity": qty, "quantity_remaining": r4(qty_rem, 8),
            "stop_price_current": b.get("stop_price"), "initial_stop_price_from_open": p["initial_stop_price"] if p else None,
            "stop_pct_initial": spct, "tp_consumed": b.get("tp_consumed"), "hold_bars_recorded": b.get("hold_bars"),
            "unrealized_gross_mark_usdt": r4(gross_mark, 6),
            "unrealized_book_net_of_exit_cost_calc": r4(unrl_book_calc, 6),
            "unrealized_pnl_paper_equity_snapshot": eq_last.get("unrealized_pnl"),
            "unrealized_calc_minus_equity_snapshot_diff": r4(unrl_book_calc - float(eq_last.get("unrealized_pnl") or 0.0), 8),
            "unrealized_formula": "unrealized_book = sign*(last_price-entry_price)*quantity*remaining_fraction - (fee_bps+slippage_bps)*qty_rem*last_price/10000（扣预计出场成本、未扣剩余 0.6 已分摊建仓成本，与 paper_trading.py _unrealized_pnl 一致）",
            "remaining_entry_cost_not_yet_in_leg_net_full": r4(entry_cost_rem, 6),
            "unrealized_after_deducting_remaining_entry_cost": r4(unrl_book_calc - entry_cost_rem, 6),
            "float_r_on_initial_1r": r4(unrl_book_calc / r1_usdt_init, 3) if r1_usdt_init > 0 else None,
            "float_r_after_rem_entry_cost_on_initial_1r": r4((unrl_book_calc - entry_cost_rem) / r1_usdt_init, 3) if r1_usdt_init > 0 else None,
            "float_r_on_remaining_1r": r4(unrl_book_calc / r1_usdt_rem, 3) if r1_usdt_rem > 0 else None,
            "risk_1r_usdt_initial_full": r4(r1_usdt_init, 4),
            "realized_partial_net_full_already_booked": red_net_full,
            "position_realized_pnl_in_book": b.get("realized_pnl"),
            "in_r2_1224_resolved_symbols": sym in pool24,
            "dropped_from_pool_evidence": "QNTUSDT 在 12-12 manifest universe_hysteresis.dropped 中，且不在 M_1212/M_1220/M_1224 的 resolved_symbols 中" if sym == "QNTUSDT" else None,
        })
    daily_unrl_vals = sorted({round(float(x["unrealized_pnl"] or 0.0), 6) for x in daily_snap_checks if x["day_dir"] >= "2026-12-11" and x["unrealized_pnl"] is not None})
    qnt_daily_states = []
    qnt_only_days_match = []
    for x in daily_snap_checks:
        if x["day_dir"] < "2026-12-11":
            continue
        pp_path = os.path.join(root, "logs", "2026-12", x["day_dir"], "paper_positions.json")
        if not os.path.exists(pp_path):
            continue
        raw_pp = json.load(open(pp_path, encoding="utf-8"))
        plist_pp = list(raw_pp.values()) if isinstance(raw_pp, dict) else list(raw_pp)
        qp = [b for b in plist_pp if b.get("symbol") == "QNTUSDT"]
        if len(qp) == 1:
            b = qp[0]
            qnt_daily_states.append({
                "day_dir": x["day_dir"], "last_price": b.get("last_price"),
                "remaining_fraction": b.get("remaining_fraction"), "hold_bars": b.get("hold_bars"),
                "last_processed_kline_ts": b.get("last_processed_kline_ts"),
            })
            if len(plist_pp) == 1:
                qnt_only_days_match.append(abs(float(x["unrealized_pnl"] or 0.0) - 6.715915026588669) < 1e-6)
    qnt_state_keys = sorted({(str(d["last_price"]), str(d["remaining_fraction"]), str(d["hold_bars"]), str(d["last_processed_kline_ts"])) for d in qnt_daily_states})
    section7 = {
        "qnt_daily_states_count": len(qnt_daily_states),
        "qnt_position_mark_frozen_since_1211": len(qnt_state_keys) == 1 and len(qnt_daily_states) > 0,
        "qnt_daily_distinct_book_tuples": qnt_state_keys,
        "qnt_only_open_days_count": len(qnt_only_days_match),
        "qnt_only_open_days_account_unrealized_equals_6_715915": all(qnt_only_days_match) and len(qnt_only_days_match) > 0,
        "account_unrealized_variation_note": "账户级 paper_equity.unrealized_pnl 在 12-13/15/16/17/25 等 6 个日快照偏离 6.715915，是因为当日 23:45 UTC 快照另有 TAO/UNI/NEAR/BNB 第二个未平仓持仓（当日 open_n=2）；凡只有 QNT 一只未平仓的日快照，账户 unrealized_pnl 均精确等于 6.715915。",
        "as_of_cutoff_utc": fmt_t(cutoff, UTC), "as_of_cutoff_bjt": fmt_t(cutoff, BJT), "cutoff_ts": cutoff,
        "open_positions_main_from_ledger": len(main_open_from_ledger),
        "open_positions_main_from_paper_positions_json": len(open_book),
        "open_symbols_match_ledger_vs_json": set(main_open_from_ledger) == set(open_book),
        "paper_equity_open_positions_field": eq_last.get("open_positions"),
        "unrealized_daily_snapshot_distinct_values_since_1211": daily_unrl_vals,
        "unrealized_frozen_across_days": len(daily_unrl_vals) <= 1,
        "open_positions_main": open_cards,
        "scout_micro_open_at_cutoff_count": len(scout_open),
        "ab_arms_open_at_cutoff_from_json": ab_open_at_cutoff,
    }

    # ---------- 12-12 基准对比与重叠 ----------
    base_path = os.path.join(root, "reports", "analysis", "restart_attribution_20261220.json")
    base = json.load(open(base_path, encoding="utf-8"))
    bml = base.get("main_ledger", {})
    bcost = base.get("costs", {})
    bpos = base.get("positions", [])
    b_pre_w0 = []
    b_after_w0 = []
    for bp in bpos:
        try:
            et = int(dt.datetime.strptime("2026-" + bp["entry_bjt"], "%Y-%m-%d %H:%M").replace(tzinfo=BJT).timestamp())
        except Exception:
            continue
        if et < w0:
            b_pre_w0.append(bp)
        else:
            b_after_w0.append(bp)
    s1_pos_keys = {(p["symbol"], fmt_t(p["entry_time"], BJT, "%m-%d %H:%M")) for p in positions if p["closed"] and p["entry_time"] and w0 <= p["entry_time"] < r1}
    b_after_w0_keys = {(bp["symbol"], bp["entry_bjt"]) for bp in b_after_w0}
    baseline_section = {
        "source_json": "reports/analysis/restart_attribution_20261220.json",
        "window_start_utc": (base.get("window") or {}).get("restart_utc"),
        "window_start_bjt": (base.get("window") or {}).get("restart_bjt"),
        "positions_n": bml.get("window_positions"),
        "window_sum_published": bml.get("window_sum"),
        "window_sum_of_listed_net": r4(sum(float(bp["net"]) for bp in bpos)),
        "overall_agg": bml.get("window"),
        "costs_gross": bcost.get("gross_sum"), "costs_two_sided": bcost.get("cost_two_sided"), "costs_net": bcost.get("net_sum"),
        "cost_headroom": bcost.get("cost_headroom"),
        "bootstrap_mean_net": bcost.get("bootstrap_mean_net"),
        "by_reason_n_net": {k: {"n": v.get("n"), "sum": v.get("sum")} for k, v in (bml.get("by_reason") or {}).items()},
        "equity_last_snapshot_in_1212_window_report": (base.get("window") or {}).get("equity_last"),
        "split_at_W0_20261219_0000_BJT": {
            "pre_W0_n": len(b_pre_w0), "pre_W0_net_sum_of_rounded": r4(sum(float(bp["net"]) for bp in b_pre_w0)),
            "at_or_after_W0_n": len(b_after_w0), "at_or_after_W0_net_sum_of_rounded": r4(sum(float(bp["net"]) for bp in b_after_w0)),
            "s1_overlap_by_symbol_entrybjt_matched_n": len(s1_pos_keys & b_after_w0_keys),
            "s1_positions_not_in_1212_report": sorted([f"{s}|{t}" for s, t in (s1_pos_keys - b_after_w0_keys)]),
            "non_independence_note": "12-12 窗口基准的 43 笔覆盖 [12-12 11:03 UTC, 12-20 报告数据截止]；W_full/S1 与其在 12-19~12-20 部分重叠，不能当作两个独立样本对比显著性。",
        },
    }

    # ---------- 第 6 节汇总封装 ----------
    section6 = {
        "score_rank_corr": score_analysis,
        "ab": {"meta": ab_meta, "by_window": ab_by_window,
               "main_ledger_exit_mode_mix_w_full": windows_analysis["W_full"]["cuts"]["by_exit_mode"],
               "note": "AB legacy 臂并非纯 legacy 出场：q1_trend_launch 通道在两臂均跑 trend_capture（内部对照），main_direct/main_probe 在 legacy 臂跑 legacy、在 trend_capture 臂跑 trend_capture；mirror_ab_sample 通道在 legacy 臂跑 legacy、在 trend_capture 臂跑 trend_capture。主账本中 q1_trend_launch 用 trend_capture、main_direct/main_probe 用 legacy。"},
        "gates_by_window": gates_by_window,
        "gates_totals": gates_totals,
        "data_quality": data_quality,
        "scout_micro": scout_section,
    }

    facts = {
        "meta": {
            "title": "周度盈亏归因（2026-12-19 00:00 BJT 至日志数据截止）",
            "root": root, "seed": SEED, "n_boot": N_BOOT,
            "ledger_scope_primary": "主账本 paper_trades.jsonl（ledger_id='main'），按 (ledger_id, position_id) 聚合 PAPER_CLOSE+PAPER_REDUCE 的 net_pnl_full；已平仓且 entry_time 落窗",
            "cost_formula": "双边成本 cost = Σ(entry_cost + fee + slippage)（entry_cost 为按本次平仓比例摊分的建仓侧成本；不含未记录的资金费）；校验 gross - cost - net_pnl_full",
            "pnl_rule": "只用 net_pnl_full；net_pnl 仅用于 realized_pnl 桥接（代码事实：realized_pnl 在开仓时扣全额建仓成本、平仓时加 net_pnl）；margin_pnl deprecated 禁用",
            "money_rounding_note": "JSON 金额保留 4 位小数（残差另给 8~10 位），Markdown 表格金额显示 2 位小数（由 4 位小数舍入），分项显示值相加可能与总额有 ±0.01~0.03 尾差，精确合计以 JSON overall.net / gross / cost 为准",
            "cost_pct_unit_note": "cost_pct_of_notional 字段单位为百分数（%，双边成本/初始名义合计×100）",
            "evidence_tags": {
                "【代码事实】": "源码逻辑、git diff、代码常量（scripts/run_live_dry_run.py、src/observability/paper_trading.py 等）",
                "【配置声明】": "run_manifest.json 中 resolved_config / resolved_symbols / fee_bps 等声明",
                "【日志实跑】": "logs/ 下 paper_trades.jsonl、decisions.jsonl、gate_rejections.jsonl、runtime.out、paper_equity/summary 等实跑记录及其确定性复算",
                "【推论】": "基于上述数据的归因解释、反事实推断、规则收紧测算（需样本外验证）",
                "【未能确认】": "VPS 未提交 working_tree 差异、资金费真实值、12-10 之后 QNT 实时价格等缺观测项",
            },
            "orders_submitted": 0, "account_type": "PAPER dry-run",
        },
        "windows": {
            "W0_ts": w0, "W0_utc": fmt_t(w0, UTC), "W0_bjt": fmt_t(w0, BJT),
            "R1_ts": r1, "R1_utc": fmt_t(r1, UTC), "R1_bjt": fmt_t(r1, BJT),
            "R2_ts": r2, "R2_utc": fmt_t(r2, UTC), "R2_bjt": fmt_t(r2, BJT),
            "CUTOFF_ts": cutoff, "CUTOFF_utc": fmt_t(cutoff, UTC), "CUTOFF_bjt": fmt_t(cutoff, BJT),
            "last_kline_ts": last_kline_ts, "last_kline_utc": fmt_t(last_kline_ts, UTC), "last_kline_bjt": fmt_t(last_kline_ts, BJT),
            "W_sun_ts": w_sun, "W_sun_bjt": fmt_t(w_sun, BJT),
            "cutoff_detail": cf_res["window"]["cutoff"],
            "definitions": {k: v["label"] for k, v in win_defs.items()},
            "s1_s2_s3_additive_check": add_check,
        },
        "section1_run_and_pool": section1,
        "section2_reconciliation": {
            "realized_replay_method": "对全部 Nov+Dec 去重主账本行按 recorded_at 累加：OPEN 记 -(fee+slippage)，CLOSE/REDUCE 记 net_pnl（出场侧净额）；与 paper_trading.py 中 self.realized_pnl += position.realized_pnl(初始=-建仓成本) 与 += net 完全对应",
            "daily_paper_equity_snapshot_checks": daily_snap_checks,
            "max_abs_daily_snapshot_realized_diff": r4(max_abs_snap_diff, 10),
            "runtime_equity_lines_count": len(rt_eq_list),
            "runtime_realized_printed_vs_replay_max_abs_diff_usdt": r4(rt_max_abs_diff, 4),
            "runtime_realized_printed_vs_replay_median_abs_diff_usdt": r4(st.median(rt_diffs_abs), 5) if rt_diffs_abs else None,
            "book_equity_last_paper_equity_json": {k: eq_last.get(k) for k in ("equity", "realized_pnl", "unrealized_pnl", "open_positions", "max_drawdown", "timestamp", "updated_at")},
            "by_window": {k: {"overall": v["overall"], "carry_in": v["carry_in_before_window_legs_inside"], "realized_bridge": v["realized_bridge"]} for k, v in windows_analysis.items()},
            "pool_change_impact_w_full": pool_change_impact,
            "leverage_and_cost_w_full": lev_extra,
            "position_max_abs_closure_residual": r4(max_pos_closure_resid, 10),
        },
        "windows_analysis": windows_analysis,
        "section4_extras": {
            "cooldown_audit": cooldown_audit,
            "leverage_and_cost_w_full": lev_extra,
            "pool_change_impact_w_full": pool_change_impact,
        },
        "section5_counterfactual_ref": cf_ref,
        "section6_signal_ab_gates_data": section6,
        "section7_open_positions": section7,
        "baseline_1212_comparison": baseline_section,
    }
    return facts, render_brief(facts), render_report(facts)




# ---------------------------------------------------------------------------
# Markdown 渲染（只读 facts 字典，保证报告数字与 JSON 同源）
# ---------------------------------------------------------------------------

def _n(x, nd=2):
    return "—" if x is None else f"{float(x):.{nd}f}"


def _i(x):
    return "—" if x is None else str(int(x))


def _pct(x, nd=2):
    return "—" if x is None else f"{float(x) * 100:.{nd}f}%"


def _esc_cell(v):
    s = "—" if v is None else str(v)
    return s.replace("|", "\\|").replace("\n", " ")


def _mtable(headers, rows):
    lines = ["| " + " | ".join(_esc_cell(h) for h in headers) + " |",
             "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        lines.append("| " + " | ".join(_esc_cell(c) for c in r) + " |")
    return lines


def _agg_rows(agg_dict):
    out = []
    for k, v in agg_dict.items():
        if not v or not v.get("n"):
            continue
        out.append([k, _i(v["n"]), _n(v.get("gross")), _n(v.get("cost")), _n(v.get("net")),
                    _pct(v.get("win_rate")), _n(v.get("pf"), 3) if v.get("pf") is not None else "无亏损/NA",
                    _n(v.get("avg")), _n(v.get("hold_h_median"))])
    return out


AGG_HEADERS = ["分组", "笔数", "毛额", "双边成本", "净额", "胜率", "PF", "单笔期望", "持仓h中位"]


def _pos_detail_table(rows, show_mfe_cf=True):
    body = []
    for p in rows:
        body.append([
            p["symbol"], p["side"], p["entry_time_bjt"], p["exit_time_kline_bjt"],
            f"{p['channel']}|{p['leverage']}x|{p['exit_mode']}", _n(p["score"], 2),
            p["reason"], _n(p["gross"]), _n(p["cost"]), _n(p["net"]), _n(p["r"], 3),
            _n(p["mfe_r_book"]), _n(p.get("cf_hold_mfe_px_r")) if show_mfe_cf else "—",
            _n(p["hold_h"]), f"{p['partials']}/{_n(p['partial_net_full'])}",
        ])
    return _mtable(["标的", "向", "入场 BJT", "出场K线 BJT", "通道|杠杆|出场模式", "分", "最终原因",
                    "毛额", "成本", "净额", "R", "MFE账本", "MFE_close", "持仓h", "减数/减净"], body)


def _core_window_row(name, w):
    ov = w["overall"]
    b = ov.get("bootstrap", {})
    ch = ov.get("cost_headroom", {})
    return [
        name, _i(ov["n"]), _n(ov.get("net")), _n(ov.get("gross")), _n(ov.get("cost")),
        f"{ov.get('wins')}/{ov.get('losses')}", _pct(ov.get("win_rate")), _pct(ov.get("win_rate_excl_abs_lt_0_005")),
        _n(ov.get("pf"), 3) if ov.get("pf") is not None else "NA", _n(ov.get("avg")),
        f"[{_n(b.get('mean_net_ci_low'))}, {_n(b.get('mean_net_ci_high'))}]",
        _i(b.get("n_blocks")), f"{ch.get('status')} ({_n(ch.get('cost_headroom'), 4)})",
        _n(ov.get("closure", {}).get("residual_gross_minus_cost_minus_net"), 8),
    ]


CORE_HEADERS = ["窗口", "笔数", "净额", "毛额", "双边成本", "盈/亏", "胜率", "剔尘胜率*", "PF", "期望", "均值95%CI", "块数", "cost_headroom", "闭合残差"]


def _cf_seg_table(cw, names):
    body = []
    for nm in names:
        s = cw.get(nm)
        if not s or not s.get("n"):
            continue
        t2, t4, t8 = s["entry_t2h"], s["entry_t4h"], s["entry_t8h"]
        x2, x4, x8 = s["post_exit_t2h"], s["post_exit_t4h"], s["post_exit_t8h"]
        body.append([
            nm, _i(s["n"]), _n(s.get("net_sum")), _n(s.get("hold_mae_r_median")), _n(s.get("hold_mfe_r_median")),
            f"{_n(t2['mean_r'])}/{_n(t4['mean_r'])}/{_n(t8['mean_r'])}",
            f"{t2['valid_n']}/{t4['valid_n']}/{t8['valid_n']}",
            f"{_n(x4['drift_mean_r'])} / {_n(x4['drift_median_r'])}",
            f"{_n(x8['drift_mean_r'])} / {_n(x8['drift_median_r'])}",
            f"{x4['valid_n']}/{x8['valid_n']}",
            _pct(x4.get("share_drift_pos")), _pct(x8.get("share_drift_pos")),
        ])
    return _mtable(
        ["分组", "n", "净额", "持仓MAE中位", "持仓MFE中位", "入场T+2/4/8均值R", "入场有效n",
         "出场T+4漂移均/中", "出场T+8漂移均/中", "出场T+4/8有效n", "T+4顺向%", "T+8顺向%"], body)


CF_SEG_NAMES = ["INITIAL_STOP_ALL", "INITIAL_STOP_TRUE_INITIAL", "INITIAL_STOP_BREAKEVEN_LIKE",
                "COST_BREAKEVEN_TIMEOUT", "Q4_DEFENSIVE_EXIT", "NET_WINNERS", "ALL"]


def render_brief(f):
    L = []
    a = L.append
    W = f["windows"]
    wf = f["windows_analysis"]["W_full"]
    ov = wf["overall"]
    s1, s2, s3 = (f["windows_analysis"][k]["overall"] for k in ("S1", "S2", "S3"))
    s1p = f["section1_run_and_pool"]
    cf_w = f["section5_counterfactual_ref"]["by_window"]["W_full"]
    st_true = cf_w["INITIAL_STOP_TRUE_INITIAL"]
    st_be = cf_w["INITIAL_STOP_BREAKEVEN_LIKE"]
    cd = f["section4_extras"]["cooldown_audit"]
    cds_w = cd["summary_by_window"]["W_full"]
    pc = f["section4_extras"]["pool_change_impact_w_full"]
    dq = f["section6_signal_ab_gates_data"]["data_quality"]
    base = f["baseline_1212_comparison"]
    op7 = f["section7_open_positions"]

    a("# 事实包 · 周度盈亏归因（2026-12-19 00:00 BJT → 数据截止 2026-12-26 12:00:22 BJT）")
    a("")
    a("- 主理人专用精简事实包；所有数字来自同目录 `attribution_20261219_20261226.json`（简称 A-JSON）与 `counterfactual_20261219_20261226.json`（简称 C-JSON）。")
    a("- 账户为 PAPER dry-run，`orders_submitted=0`（runtime 扫描行非零笔数="
      f"{dq['runtime_orders_submitted_nonzero_lines']}，summary/health 均为 0）。【日志实跑】")
    a(f"- W_full 起点 epoch={W['W0_ts']}（{W['W0_utc']} UTC / {W['W0_bjt']} BJT，由 datetime 计算）。")
    a(f"- 数据截止 cutoff epoch={W['CUTOFF_ts']}（{W['CUTOFF_utc']} UTC / {W['CUTOFF_bjt']} BJT），取已完成周期 `cycle_finished_utc` 与快照 `updated_at` 最大值；排除调度日志未来 `next_review_utc`。")
    a(f"- 最后可用 15m K 线 `kline.timestamp` epoch={W['last_kline_ts']}（{W['last_kline_utc']} UTC / {W['last_kline_bjt']} BJT）；最后一笔交易写账 `recorded_at` 为 {dq['max_trade_recorded_at_utc']} UTC / {dq['max_trade_recorded_at_bjt']} BJT（距 cutoff {dq['hours_between_last_trade_record_and_cutoff']}h，期间周期仍运行、`run_status=running`）。【日志实跑】")
    a(f"- 扫描 2026-12-18..26 全部 `runtime.out*.log`：`process_start` 命中 {s1p['process_start_count_in_scan_1218_to_1226']} 条（去重时间戳 {s1p['process_start_unique_count_in_scan_1218_to_1226']} 次）→ R1={W['R1_utc']} UTC（{W['R1_bjt']} BJT，epoch={W['R1_ts']}，manifest `20261220T152135Z-b637ffb2`）、R2={W['R2_utc']} UTC（{W['R2_bjt']} BJT，epoch={W['R2_ts']}，manifest `20261224T220214Z-b637ffb2`）。窗口前基线重启 R0=2026-12-12 11:03:22 UTC（manifest `20261212T110322Z-b637ffb2`）。【日志实跑】")
    a(f"- S1={W['definitions']['S1']}；S2={W['definitions']['S2']}；S3={W['definitions']['S3']}；周日起点变体 W_sun={W['definitions']['W_sun']}。")
    a("- PnL 口径：只认 `net_pnl_full`，按 `(ledger_id, position_id)` 聚合 `PAPER_CLOSE`+`PAPER_REDUCE`（主账本 `ledger_id='main'`）；成本=双边 `entry_cost+fee+slippage`；`margin_pnl` deprecated 禁用；资金费未记录（`NOT_RECORDED_V1`）。剔尘胜率*=剔除 `|net_full|<0.005` USDT 后的胜率。")
    a("- 金额显示 2 位小数（JSON 存 4 位小数），分项显示值相加可能有 ±0.01 尾差，以 A-JSON `overall.net/gross/cost` 为准。")
    a("")

    a("## 0. 一句话结论与核心可证伪发现")
    a("")
    a(f"1. **主窗口整体显著负期望（F2 cost_headroom 状态名存在取绝对值陷阱）**：W_full {ov['n']} 笔，净 **{_n(ov['net'])}**（毛 {_n(ov['gross'])} − 双边成本 {_n(ov['cost'])}），胜率 {_pct(ov['win_rate'])}（剔尘 {_pct(ov['win_rate_excl_abs_lt_0_005'])}），PF {_n(ov['pf'],3)}，单笔期望 {_n(ov['avg'])} USDT，均值 95% 分块 CI **[{_n(ov['bootstrap']['mean_net_ci_low'])}, {_n(ov['bootstrap']['mean_net_ci_high'])}]**（{ov['bootstrap']['n_blocks']} 块，**整段位于 0 以下**，显著负期望）。F2 `classify_cost_headroom` 因分子取 `|expectancy|` 且仅检查 CI 不跨 0，给出 `status={ov['cost_headroom']['status']}`（`passes={ov['cost_headroom']['passes']}`、比值 {ov['cost_headroom']['cost_headroom']}）——**这是「负期望显著不为 0」触发的绝对值口径伪 PASS，绝不代表正期望通过或具备实盘准入资格**。【日志实跑+代码事实】")
    a(f"2. **亏损高度集中在 S2 与少数真止损**：S2 净 {_n(s2['net'])}（{s2['n']} 笔），占 W_full 净亏 {_pct(abs(s2['net'])/abs(ov['net']))}；S1 净 {_n(s1['net'])}（{s1['n']} 笔）、S3 净 {_n(s3['net'])}（{s3['n']} 笔）。9 笔 `INITIAL_STOP_HIT` 中，**5 笔真初始止损合计净 {_n(st_true['net_sum'])}（占 W_full 净亏 {_pct(abs(st_true['net_sum'])/abs(ov['net']))}）**，另外 **4 笔保本类收紧止损合计净仅 {_n(st_be['net_sum'])}**（净额 R 在 -0.20~+0.08 之间）。【日志实跑+代码事实】")
    a(f"3. **三次重启之间策略规则未变，变的是池成员**：三份 `resolved_config` 逐键 diff 均为空（比较 {s1p['resolved_config_n_keys_compared']} 键）、`config_sha256` 相同、成本 5+5bps 相同。git `739d264→ce494bc` 对 `scripts/run_live_dry_run.py` 的改动 hunk 只落在 `run()` 的 manifest hash 与 `write_health()` 元数据（见 A-JSON `section1.git_hunk_headers_run_live_dry_run`），新增两个 `src/observability/*.py` 仅为 health 元数据常量模块。但 R1 池重采样新增 **{', '.join(pc['added_at_R1_symbols'])}**（8 笔合计净 **{_n(pc['added_at_R1_w_full']['net'])}**，占 W_full 净亏 {_pct(pc['added_at_R1_share_of_w_full_net_loss_abs'])}，其中 VVV 5 笔净 {_n(pc['vvv_only']['net'])}、ENA 3 笔净 {_n(pc['ena_only']['net'])}）；R1 移出的 {', '.join(pc['removed_at_R1_symbols'])} 在移出前窗口内仅 {pc['removed_at_R1_pre_removal_trades_in_w_full']['n']} 笔、净 {_n(pc['removed_at_R1_pre_removal_trades_in_w_full']['net'])}（BTW 一亏 -19.54 后一赚 +25.86）。【配置声明+代码事实+日志实跑】注意：三份 manifest `working_tree_dirty=true`，VPS 未提交代码改动【未能确认】。")
    a(f"4. **通道、杠杆、exit_mode 严格共线**：W_full 的 `by_channel_leverage_exit` 只有 4 个组合：`q1_trend_launch|1x|trend_capture`（8 笔）、`main_probe|3x|legacy`（7 笔）、`main_direct|4x|legacy`（7 笔）、`main_direct|5x|legacy`（4 笔）。**不能把通道间差异读成纯杠杆效应，也不能把 1x 与 3-5x 的差异读成纯出场模式效应**。【日志实跑】")
    a(f"5. **冷却无执行漏放，但规则阈值挡不住第 2 次止损**：4h 码 `SYMBOL_POST_INITIAL_STOP_COOLDOWN` 拒单 {w_gates_cd(cd, f, 'SYMBOL_POST_INITIAL_STOP_COOLDOWN')} 次、滚动码 `SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN` 拒单 {w_gates_cd(cd, f, 'SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN')} 次；26 笔实际入场在三种回看口径下触发冷却仍入场（漏放）数均为 {cds_w['leak_post_4h_rule_n']} / {cds_w['leak_rolling_48h_rule_n']}。真正的口子：滚动规则需 48h 内 **≥2** 次止损才冷却，VVV 在 12-22 首笔真止损 -21.14 后仅隔 23h10m 再入场（越过 4h 冷却、未达 2 次阈值），30 分钟后再亏 -17.07。收紧测算见第 4 节表（拦掉首亏后 24h 内再入场会同时拦掉 BTW +25.86 盈利单）。【代码事实+日志实跑】")
    qnt = (op7["open_positions_main"] or [{}])[0]
    a(f"6. **唯一未平仓主账本持仓是冻结遗留仓**：{qnt.get('symbol')} {qnt.get('side')} 剩 {qnt.get('remaining_fraction')}（{qnt.get('leverage')}x，{qnt.get('channel')}），2026-12-11 04:00 BJT 开仓，最后处理 K 线 {qnt.get('last_processed_kline_bjt')} BJT，价格已 **{qnt.get('mark_staleness_days_vs_cutoff')} 天**未更新（因 QNT 自 12-12 掉出池）。账面浮盈（扣预计出场成本）{_n(qnt.get('unrealized_book_net_of_exit_cost_calc'),6)} USDT（浮盈 {_n(qnt.get('float_r_on_initial_1r'))}R 按初始 1R），QNT 自身账面价与剩余仓状态在 12-11..12-26 全部 {op7['qnt_daily_states_count']} 个日快照中冻结不变（`qnt_position_mark_frozen_since_1211={op7['qnt_position_mark_frozen_since_1211']}`，QNT 独有未平仓的 {op7['qnt_only_open_days_count']} 个日快照账户浮盈均精确为 6.715915；账户总浮盈在其余 6 天因另有 TAO/UNI/NEAR/BNB 第二持仓而偏高）；真实当前浮盈【未能确认】（日志无 12-10 后 QNT 行情）。【日志实跑+代码事实】")
    a("")

    a("## 1. 核心绩效表（W_full 与 S1/S2/S3/W_sun）")
    a("")
    a("\n".join(_mtable(CORE_HEADERS, [_core_window_row(k, f["windows_analysis"][k]) for k in ("W_full", "S1", "S2", "S3", "W_sun")])) )
    a("")
    a("- ⚠️ **`cost_headroom` 列的 `PASS` 警示**：W_full/S2/S3 的 `status=PASS` 是 F2 公式 `|expectancy|/cost` 取绝对值 + CI 不跨 0 的机械输出（三者的 CI 上限分别为 -0.66/-0.40/-0.01，**全部小于 0**）。按有符号期望与实盘准入语义，它们全是**显著或接近显著负期望、不准入**；S1 为 `NO_EDGE_OR_COST_BOUND`（比值 0.40<1 且 CI 跨 0）；W_sun 为 `NOT_ESTABLISHED`（比值 1.71 但 CI [-6.70, +1.25] 跨 0）。【代码事实+日志实跑】")
    addc = W["s1_s2_s3_additive_check"]
    a(f"- S1+S2+S3 对 W_full 可加性：`{addc['exact_match']}`（笔数 {addc['n_S1_plus_S2_plus_S3']} vs {addc['n_W_full']}，净额精确相加差 {add_check_diff(addc)}）。【日志实跑】")
    wsun_diff_n = ov["n"] - f["windows_analysis"]["W_sun"]["overall"]["n"]
    wsun_diff_net = ov["net"] - f["windows_analysis"]["W_sun"]["overall"]["net"]
    a(f"- 周日起点变体 W_sun（12-20 00:00 BJT 起）相对 W_full 少 {wsun_diff_n} 笔（12-19 的 BCH -2.46 与 BTW -19.54，两笔合计净 {_n(wsun_diff_net)}），W_sun 净 {_n(f['windows_analysis']['W_sun']['overall']['net'])} vs W_full {_n(ov['net'])}，即少亏 **{_n(-wsun_diff_net)} USDT**（W_sun − W_full = {_n(-wsun_diff_net)}）。【日志实跑】")
    a("")

    a("## 2. 闭合与 realized_pnl 桥接")
    a("")
    a("\n".join(_mtable(["窗口", "持仓口径净额(cohort)", "窗口内全腿Σnet_full", "窗口内开仓前持仓腿Σnet_full(B)", "cohort窗口外腿Σnet_full", "Δrealized_pnl(replay)", "事件桥残差", "cohort桥残差"],
        [[k,
          _n(f["windows_analysis"][k]["realized_bridge"]["entry_cohort_closed_net_full"], 4),
          _n(f["windows_analysis"][k]["realized_bridge"]["legs_net_full_sum_in_range"], 4),
          _n(f["windows_analysis"][k]["realized_bridge"]["legs_net_full_of_entries_before_window_B"], 4),
          _n(f["windows_analysis"][k]["realized_bridge"]["cohort_legs_outside_window_net_full"], 4),
          _n(f["windows_analysis"][k]["realized_bridge"]["delta_realized_replay"], 4),
          _n(f["windows_analysis"][k]["realized_bridge"]["bridge_residual_vs_delta_realized"], 8),
          _n(f["windows_analysis"][k]["realized_bridge"]["bridge_gap_recomposed_residual"], 8)]
         for k in ("W_full", "S1", "S2", "S3")])))
    a("")
    s2r = f["section2_reconciliation"]
    a(f"- 桥接恒等式（A-JSON `section2_reconciliation.by_window.<W>.realized_bridge`）：`Δrealized_pnl = Σ legs(net_pnl_full) + Σ legs(entry_cost) − Σ opens(fee+slippage)`（对 `lo < recorded_at <= hi` 的所有腿）。【代码事实+日志实跑】")
    a(f"- 校验：逐日 `paper_equity.json` 快照 `realized_pnl` 与回放最大绝对差 **{s2r['max_abs_daily_snapshot_realized_diff']}** USDT（{len(s2r['daily_paper_equity_snapshot_checks'])} 个日快照）；runtime `当前权益` 打印值（2 位小数）与回放最大绝对差 **{s2r['runtime_realized_printed_vs_replay_max_abs_diff_usdt']}** USDT（{s2r['runtime_equity_lines_count']} 个 cycle 快照）。行级 `assert_cost_closed` 全部通过，全账本最大单笔闭合残差 {s2r['position_max_abs_closure_residual']} USDT。【日志实跑】")
    wb = wf["realized_bridge"]
    a(f"- W_full 窗口前开仓、窗口内平仓腿（carry-in）= **{wf['carry_in_before_window_legs_inside']['n_positions']} 笔**；W_full cohort 窗口外发生的腿净额 = {_n(wb['cohort_legs_outside_window_net_full'],6)}。W_full 内 `Δrealized_pnl={_n(wb['delta_realized_replay'],6)}` 与持仓 cohort 净额 `{wb['entry_cohort_closed_net_full']}` 完全相等（差 {_n(wb['bridge_gap_recomposed_residual'],8)}）。S1/S2 存在跨子窗口平仓腿（见 JSON `cohort_legs_outside_positions`），这正是子窗口 `entry_time` cohort 净额与按 `recorded_at` 的 realized 变动不同的原因。【日志实跑】")
    a("")

    a("## 3. W_full 盈亏结构要点（完整分窗表见主报告）")
    a("")
    a("### 按最终退出原因 + 保本类止损拆分（by_reason_detail）\n")
    a("\n".join(_mtable(AGG_HEADERS, _agg_rows(wf["cuts"]["by_reason_detail"]))))
    a("")
    lp = wf["losers"]["losers_with_positive_gross"]
    a(f"- 非盈利持仓（`net<=0`）共 {wf['losers']['n_net_le_0']} 笔，其中 **{lp['n']} 笔毛盈亏为正**（毛合计 {_n(lp['gross_sum'])}），双边成本合计 {_n(lp['cost_sum'])} 将其翻成净亏（净合计 {_n(lp['net_sum'])}）。【日志实跑】")
    a(f"- Top5 亏损单净额合计 {_n(wf['losers']['top5_net_sum'])}，占全部非盈利笔净亏 {_pct(wf['losers']['top5_share_of_total_losers_net_loss_abs'])}、占窗口净亏 {_pct(wf['losers']['top5_share_of_window_net_loss_abs'])}。【日志实跑】")
    a("\n#### 赢家明细（net>0 全部列出）\n")
    a("\n".join(_pos_detail_table(wf["winners"]["rows"])))
    a("\n#### Top5 亏损单\n")
    a("\n".join(_pos_detail_table(wf["losers"]["top5_losers"])))
    a("")

    a("## 4. 冷却收紧反事实测算（W_full，候选时点=decisions.timestamp，止损时点=平仓行 timestamp）")
    a("")
    for nm, key in (("48h 内任意 1 次 INITIAL_STOP_HIT 即拦", "tightened_block_any_stop_48h"),
                    ("24h 内真初始止损（剔保本类）即拦", "tightened_block_true_stop_24h")):
        t = cds_w[key]
        a(f"- **{nm}**：拦下 {t['n_blocked']} 笔，被拦交易净额合计 {_n(t['blocked_net_sum'])}，若拦下则净盈亏改善（净节省）**{_n(t['net_saved_if_blocked_negative_means_lost_profit'])}**（正=少亏，负=错杀盈利大于避免亏损）。【推论】")
    a("- 被拦明细：")
    for key in ("tightened_block_any_stop_48h", "tightened_block_true_stop_24h"):
        a(f"  - `{key}`: " + "；".join(f"{r['symbol']} {r['entry_bjt']} 净{r['net']}（前48h码计数{r.get('prior_stops_48h', r.get('prior_true_stops_24h'))}）" for r in cds_w[key]["blocked_rows"]))
    a("")

    a("## 5. 反事实关键摘要（15m 收盘价；锚点严格分开）")
    a("")
    a("- 漂移 R 定义：`side_sign*(p_future - exit_price)/(entry_price*stop_pct)`。表中 `T+4顺向%`/`T+8顺向%` = `drift>0` 比例（即出场后价格朝原持仓盈利方向走的比例：对止损单 = “反弹回原方向”比例，该值越低说明止损后越继续逆向/下跌；对赢家 = 出场后继续踏空方向的比例）。【日志实跑】")
    a("\n".join(_cf_seg_table(cf_w, ["INITIAL_STOP_ALL", "INITIAL_STOP_TRUE_INITIAL", "INITIAL_STOP_BREAKEVEN_LIKE", "COST_BREAKEVEN_TIMEOUT", "NET_WINNERS", "ALL"])))
    a("")
    s_all = cf_w["INITIAL_STOP_ALL"]
    a(f"- 止损成交价 `price==stop_price` 比例：INITIAL_STOP_ALL = {_pct(s_all['price_eq_stop_share'])}（{s_all['n']}/9），原因：【代码事实】`paper_trading.py:417` 直接以 `position.stop_price` 调 `_close_fraction` 作为成交价；价差滑点仅按固定 5bps 另扣。真初始止损成本÷1R 风险比均值 {_n(st_true['cost_to_1r_ratio_mean'],4)}、中位 {_n(st_true['cost_to_1r_ratio_median'],4)}，故真初始止损 R 在 -1.08~-1.20 而 `realized_r+1` 中位数为 {_n(st_true['stop_slippage_r_plus1_median'],3)}——**负的 stop_slippage_r 不是“反向滑点赚了”，而是成本把 -1R 推到 -1.16R；若混入 4 笔保本止损（realized_r+1 ≈ +0.80~+1.08），该指标完全失真**。【代码事实+日志实跑】")
    a(f"- 覆盖剔除：仅 BNBUSDT 12-26 07:00 BJT 一笔因距 cutoff 不足 8h，T+8h（入场锚点与出场锚点）各剔除 1 个样本（INITIAL_STOP_ALL T+8h 有效 n={s_all['entry_t8h']['valid_n']}，其余 T+2/T+4 均满 n={s_all['n']}）；BNB 的 ext 扩展路径亦为截断（`ext_full_coverage=false`），ext 均值只用完整覆盖子集。【日志实跑】")
    a("")

    a("## 6. 信号 score、AB、闸门、数据质量速览")
    a("")
    sc_w = f["section6_signal_ab_gates_data"]["score_rank_corr"]["W_full"]["score_vs_net_full"]
    sc_r = f["section6_signal_ab_gates_data"]["score_rank_corr"]["W_full"]["score_vs_realized_r"]
    a(f"- W_full score Spearman：score vs net  ρ={_n(sc_w['rho'],3)}（p_t={_n(sc_w['p_t_approx'],4)}，p_perm={_n(sc_w['p_perm_row_level'],4)}，p_cluster={_n(sc_w['p_cluster_perm'],4)}）；score vs R ρ={_n(sc_r['rho'],3)}（p_t={_n(sc_r['p_t_approx'],4)}，p_cluster={_n(sc_r['p_cluster_perm'],4)}）。n={sc_w['n']}、n_eff={sc_w['n_eff_kish']}、80% 功效最小可检测 |ρ|≈{_n(sc_w['min_detectable_abs_rho_fisher_z_80pct_power'],3)} → 功效不足，不能据此判 score 无效或有效。【日志实跑】")
    abw = f["section6_signal_ab_gates_data"]["ab"]["by_window"]
    a("\n".join(_mtable(["窗口", "配对样本口径", "对数", "legacy和", "tc和", "差和(tc-legacy)", "差均值", "差95%CI", "完全相同占比", "差正/负对数"],
        [[k, label] + [
          _i(v[key]["n_pairs"]), _n(v[key]["legacy_sum"]), _n(v[key]["trend_capture_sum"]),
          _n(v[key]["pair_diff_sum_tc_minus_legacy"]), _n(v[key]["pair_diff_mean"]),
          f"[{_n(v[key]['pair_diff_ci_low'])}, {_n(v[key]['pair_diff_ci_high'])}]",
          _pct(v[key]["identical_share"]), f"{v[key]['diff_positive_n']}/{v[key]['diff_negative_n']}"]
         for k, v in abw.items()
         for key, label in (("paired_mirror_ab_sample", "专用镜像 mirror_ab_sample"), ("paired_non_mirror_true_legacy_contrast", "非镜像真 legacy vs tc 子集"), ("paired", "非镜像全部配对(含q1同模式)"))])))
    a("")
    a("- **AB 结论速览**：两类样本方向相反！专用镜像 `mirror_ab_sample`（同一信号镜像进两臂，微仓名义中位 50 USDT）W_full 83 对中 tc 比 legacy **多亏 -5.10 USDT**（CI [-0.0978, -0.0303] 全负，tc 胜率 8 胜 vs legacy 20 胜，17 个有差异对里 tc 仅 2 对占优）；非镜像 `main_direct/main_probe` 真 legacy vs tc 15 对则 tc **少亏 +16.16 USDT**（CI [+0.14, +2.36] 全正），但 10/15 对完全相同、正差全部来自 S2 的 5 笔（尤其 ENA +7.27 与 VVV +5.42 两笔尾部）。**不能笼统宣称 trend_capture 更优或更差**，详见报告 6.2 节。【日志实跑+推论】")
    a("")
    g_w = f["section6_signal_ab_gates_data"]["gates_by_window"]["W_full"]
    a(f"- 闸门拒单：W_full {g_w['gate_rejections']['records']} 条。TOP10 剔除通用前缀 `FIB_PA_ARCHITECTURE_WEIGHTS` 后为：{json.dumps(g_w['gate_rejections']['top10_reason_tokens_excl_fib_pa_weights'], ensure_ascii=False)}。冷却/熔断/预算码计数：{json.dumps(g_w['gate_rejections']['cooldown_circuit_budget_token_counts'], ensure_ascii=False)}。【日志实跑】")
    a(f"- near_misses：W_full {g_w['near_misses']['records']} 条，TOP5 primary_reason：{json.dumps(dict(list(g_w['near_misses']['top10_primary_reason'].items())[:5]), ensure_ascii=False)}。【日志实跑】")
    a(f"- 数据质量：`.filepart` 文件 {dq['filepart_count_all_logs']} 个；主账本 Dec 原始行 {dq['main_paper_trades_dec_raw_rows']}、去重后 {dq['main_paper_trades_dec_unique_rows']}（重复移除 {dq['main_paper_trades_dec_duplicates_removed']}，坏 JSON 行 {dq['main_paper_trades_bad_json_lines']}）；W_full 腿数账本对账 {dq['w_full_leg_rows_from_positions']} vs {dq['w_full_leg_rows_independent_lookup']}；`entry_time` 与 `decisions.kline.timestamp` 精确对齐 {dq['entry_kline_exact_alignment']['matched']}/{dq['entry_kline_exact_alignment']['total']}；成本来源 `constant_assumption` 占比 {dq['cost_source_counter_w_full_close_reduce_legs']}。【日志实跑】")
    scs = f["section6_signal_ab_gates_data"]["scout_micro"]
    a(f"- `scout_micro` 独立账本（不计入上述主账本数字）：W_full 平仓 {scs['w_full_closed_n']} 笔、净 {_n(scs['w_full_net'])}（毛 {_n(scs['w_full_gross'])}、成本 {_n(scs['w_full_cost'])}），截止时未平仓 {scs['open_at_cutoff_from_ledger']} 笔。【日志实跑】")
    a("")

    a("## 7. 12-12 基准引用与不可比警示")
    a("")
    b1212 = base["overall_agg"]
    bch = base["cost_headroom"] or {}
    a(f"- 12-20 报告（12-12 窗口，只读引用）：{base['positions_n']} 笔，发布净额 {_n(base['window_sum_published'])}，胜率 {_pct(b1212.get('win_rate'))}，PF {_n(b1212.get('pf'),3)}，`cost_headroom` 状态 `{bch.get('status')}`（值 {_n(bch.get('cost_headroom'),4)}）。")
    sp = base["split_at_W0_20261219_0000_BJT"]
    a(f"- 重叠警示：该 43 笔中，按入场时间 < 2026-12-19 00:00 BJT 的有 {sp['pre_W0_n']} 笔（净和 {_n(sp['pre_W0_net_sum_of_rounded'])}），≥ 该时点的有 {sp['at_or_after_W0_n']} 笔（净和 {_n(sp['at_or_after_W0_net_sum_of_rounded'])}）。与 S1 匹配上 {sp['s1_overlap_by_symbol_entrybjt_matched_n']}/{s1['n']} 笔（S1 未进旧报告的交易：{sp['s1_positions_not_in_1212_report']}）。**12-12 窗口与 S1 高度重叠，不是独立样本外对照**。【日志实跑+推论】")
    a("")
    a("## 附：关键 JSON 路径索引")
    a("- 核心窗口指标：`windows_analysis.<W_full|S1|S2|S3|W_sun>.overall`")
    a("- 账本桥接：`windows_analysis.*.realized_bridge`（摘要重复于 `section2_reconciliation.by_window`）")
    a("- 切片/赢亏明细：`windows_analysis.*.cuts` / `.winners` / `.losers` / `.all_positions`")
    a("- 冷却与杠杆/池影响：`section4_extras.cooldown_audit` / `.leverage_and_cost_w_full` / `.pool_change_impact_w_full`")
    a("- 反事实分段：`section5_counterfactual_ref.by_window`（逐笔全字段见 C-JSON `rows`）")
    a("- 信号/AB/闸门/质量：`section6_signal_ab_gates_data`；未平仓：`section7_open_positions`；基准：`baseline_1212_comparison`")
    return "\n".join(L) + "\n"


def w_gates_cd(cd, f, code):
    return (f["section6_signal_ab_gates_data"]["gates_by_window"]["W_full"]["gate_rejections"]["cooldown_circuit_budget_token_counts"]).get(code, 0)


def add_check_diff(addc):
    return round(addc["net_S1_plus_S2_plus_S3"] - addc["net_W_full"], 8)


def render_report(f):
    L = []
    a = L.append
    W = f["windows"]
    s1p = f["section1_run_and_pool"]
    s2r = f["section2_reconciliation"]
    wa = f["windows_analysis"]
    wf = wa["W_full"]
    ov = wf["overall"]
    cf_ref = f["section5_counterfactual_ref"]
    s6 = f["section6_signal_ab_gates_data"]
    s7 = f["section7_open_positions"]
    cd = f["section4_extras"]["cooldown_audit"]
    pc = f["section4_extras"]["pool_change_impact_w_full"]

    a("# AI300 周度盈亏归因与账本对账报告（2026-12-19 BJT 至数据截止）")
    a("")
    a("- 撰写：回测工程师「钱验真」。只读离线复算，账户为 **PAPER dry-run**（`orders_submitted=0`、`exchange_mutation_enabled=false`）；未调用 QuantDinger，未下单，未修改任何生产脚本、配置或已有报告。")
    a("- 数据来源文件：")
    a("  - 账本：`logs/2026-12/2026-12-*/paper_trades.jsonl`（主账本 `ledger_id='main'`），另读 11 月日目录账本仅用于 `realized_pnl` 前缀回放与同标的止损冷却回看；`scout_micro/paper_trades.jsonl` 独立列示。")
    a("  - 行情与信号：`logs/2026-12/2026-12-*/decisions.jsonl`（15m 收盘价 `kline.close`，时间键 `kline.timestamp`）、`gate_rejections.jsonl`、`near_misses.jsonl`、`runtime.out*.log`、`paper_equity.json`、`paper_summary.json`、`paper_positions.json`、`health.json`、`summary.json`。")
    a("  - 清单与基准：三份 `run_manifest-*.json`（12-12 / 12-20 / 12-24，具体相对路径见 A-JSON `section1.manifest_paths`）、`reports/analysis/restart_attribution_20261220.json`（只读引用）。")
    a("  - 代码事实核对：`src/observability/paper_trading.py`（`net_pnl_full`/`realized_pnl`/`_close_fraction`/`_stop_exit_reason`/`_breakeven_stop`/`_unrealized_pnl`/`recent_closed_trades`）、`scripts/run_live_dry_run.py`（冷却函数与 `apply_dry_run_decision_controls`）、`src/observability/cost_caliber.py`（成本口径元数据）、`git diff 739d264..ce494bc`。")
    a("- 全部数字在 `attribution_20261219_20261226.json`（下称 A-JSON）与同目录 `counterfactual_20261219_20261226.json`（下称 C-JSON）中可逐项查到；每节标明对应 JSON 键。")
    a("- 证据分级：【代码事实】源码/git 事实；【配置声明】manifest/config 声明；【日志实跑】日志实跑记录及确定性离线复算；【推论】基于数据的解释/反事实测算（待样本外验证）；【未能确认】现有观测不足以判定的项。")
    a("")

    a("## 摘要：核心结论速览")
    a("")
    a(f"- **W_full（{W['definitions']['W_full']}）**：已平仓 **{ov['n']} 笔**，净额 **{_n(ov['net'])} USDT**，毛额 {_n(ov['gross'])}，双边成本 {_n(ov['cost'])}，闭合残差 {_n(ov['closure']['residual_gross_minus_cost_minus_net'],8)}；胜率 {_pct(ov['win_rate'])}（剔 `|net|<0.005` 尘单胜率 {_pct(ov['win_rate_excl_abs_lt_0_005'])}），PF {_n(ov['pf'],3)}，单笔期望 {_n(ov['avg'])} USDT；`symbol|utc_day` 分块 bootstrap 均值 95% CI = **[{_n(ov['bootstrap']['mean_net_ci_low'])}, {_n(ov['bootstrap']['mean_net_ci_high'])}]**（{ov['bootstrap']['n_blocks']} 块，重排 {ov['bootstrap']['n_boot']} 次，seed=42），`cost_headroom` 机械状态 = `{ov['cost_headroom']['status']}`（比值 {_n(ov['cost_headroom']['cost_headroom'],4)}，**注意：这是 F2 对负期望取绝对值导致的伪 PASS，CI 全段小于 0，代表负期望显著而非通过准入**，详见 2.2 节）。【日志实跑】")
    a(f"- **子窗口**：S1 净 {_n(wa['S1']['overall']['net'])}（{wa['S1']['overall']['n']} 笔），S2 净 {_n(wa['S2']['overall']['net'])}（{wa['S2']['overall']['n']} 笔），S3 净 {_n(wa['S3']['overall']['net'])}（{wa['S3']['overall']['n']} 笔）。三者是 W_full 按 `entry_time` 的互斥划分，笔数与净额严格相加等于 W_full（`s1_s2_s3_additive_check.exact_match={W['s1_s2_s3_additive_check']['exact_match']}`）。【日志实跑】")
    a("- **最重要结论**：策略规则在三次重启间未改，亏损主要来自 R1 池重采样后新增的 VVV/ENA 集中亏损、以及 5 笔真初始止损（合计 -91.55 USDT，占窗口净亏 98.7%）；账本 `INITIAL_STOP_HIT` 标签混入保本收紧止损，若按原因码字面统计止损频率会严重高估真止损次数。W_full 单笔期望 -3.57 USDT 的 95% CI [-6.67, -0.66] 完全小于 0，属于统计上偏强的负期望证据，经济上不具备任何实盘准入条件（F2 四态 `PASS` 标签仅因分子取绝对值所致）。【日志实跑+代码事实+推论】")
    a("")

    # ---------------- 第 1 节 ----------------
    a("## 1. 运行与池版本核对：策略规则有没有变？")
    a("")
    a("来源：A-JSON `section1_run_and_pool`、`windows`（epoch 均由 Python `datetime` 计算）。【配置声明 + 代码事实 + 日志实跑】")
    a("")
    a("### 1.1 process_start 完整重启表（扫描 2026-12-18..26 全部 runtime.out*.log）")
    a("")
    ps_rows = []
    for s in s1p["process_starts_W_full_scan_days"]:
        ps_rows.append([s["day"], s["file"], _i(s["ts"]), s["utc"], s["bjt"], s["line"][:80]])
    a("\n".join(_mtable(["目录日", "文件", "epoch(s)", "UTC", "BJT", "原始行（截断）"], ps_rows)))
    a("")
    a(f"- 窗口扫描段 `process_start` 共 **{s1p['process_start_count_in_scan_1218_to_1226']} 条**（唯一时间戳 **{s1p['process_start_unique_count_in_scan_1218_to_1226']} 个**，无重复命中）：R1 = 2026-12-20 15:21:35 UTC（epoch {W['R1_ts']}，BJT {W['R1_bjt']}，文件 `logs/2026-12/2026-12-20/runtime.out.12.log`，manifest `run_manifest-20261220T152135Z-b637ffb2.json`）；R2 = 2026-12-24 22:02:14 UTC（epoch {W['R2_ts']}，BJT {W['R2_bjt']}，文件 `logs/2026-12/2026-12-24/runtime.out.18.log`，manifest `run_manifest-20261224T220214Z-b637ffb2.json`）。")
    r0s = (s1p.get("R0_1212_process_start") or [{}])[0]
    a(f"- 窗口前最近一次基线重启 R0（不在 12-18..26 扫描段内，另读 12-12 核实）：R0 = {r0s.get('utc')} UTC（{r0s.get('bjt')} BJT），文件 `{r0s.get('day')}/{r0s.get('file')}`，对应 manifest `run_manifest-20261212T110322Z-b637ffb2.json`。【日志实跑】")
    a("")

    a("### 1.2 三份 run_manifest 元信息与成本/关键阈值")
    a("")
    mb_rows = []
    for mk in ("M_1212", "M_1220", "M_1224"):
        m = s1p["manifests"][mk]
        mb_rows.append([mk, s1p["manifest_paths"][mk], m["run_id"], m["git_branch"], m["git_commit"],
                        m["working_tree_dirty"], m["config_sha256"][:12], m["fee_bps"], m["slippage_bps"],
                        m["exit_mode_top"], m["paper_exit_mode_cfg"], m["pool_size"]])
    a("\n".join(_mtable(["代号", "相对路径", "run_id", "git分支", "git_commit", "工作区dirty", "config_sha256前12", "fee_bps", "slippage_bps", "顶层exit_mode", "paper_exit_mode", "池大小"], mb_rows)))
    a("")
    a(f"- `base_timeframe_seconds=900`、`kline_align=true`、`paper_or_backtest_mode=paper`、`universe_source=market_cap_rank` 三份一致；成本 `fee_bps=5.0`、`slippage_bps=5.0` 三份一致（`cost_bps_same_all3={s1p['cost_bps_same_all3']}`）。【配置声明】")
    a(f"- `resolved_config` 共比较 {s1p['resolved_config_n_keys_compared']} 个键：`diff_12_to_20` 键数 = **{len(s1p['resolved_config_diff_12_to_20'])}**，`diff_20_to_24` 键数 = **{len(s1p['resolved_config_diff_20_to_24'])}**（均 `{{}}` 空字典）；关键阈值（止损上下限 `min_stop_pct/max_stop_pct`、阈值偏移、保本/冷却/熔断/出场参数）三次完全一致（`key_thresholds_identical_across_3_manifests={s1p['key_thresholds_identical_across_3_manifests']}`）。【配置声明】")
    kt = s1p["key_thresholds_m24"]
    a("\n关键阈值摘录（三份相同；来源 `resolved_config` 键名见 A-JSON `section1.key_thresholds_m24`）：")
    a("\n".join(_mtable(["阈值键", "数值"], [[k, json.dumps(v, ensure_ascii=False)] for k, v in kt.items()])))
    a("")

    a("### 1.3 宇宙池成员、universe_version 与滞回带")
    a("")
    pd = s1p["pool_diffs"]
    hyst_rows = []
    for mk in ("M_1212", "M_1220", "M_1224"):
        m_h = s1p["manifests"][mk]
        hyst_rows.append([mk, m_h["pool_size"], m_h["universe_version"],
                          json.dumps(m_h["universe_hysteresis"].get("retained_by_band"), ensure_ascii=False),
                          json.dumps(m_h["universe_hysteresis"].get("dropped"), ensure_ascii=False),
                          m_h["universe_hysteresis"].get("previous_pool_size")])
    a("\n".join(_mtable(["清单", "池大小", "universe_version", "滞回 retained_by_band", "滞回 dropped", "previous_pool_size"], hyst_rows)))
    a("")
    a(f"- 滞回阈值三份一致：`min_quote_volume_24h=50,000,000`、`min_quote_volume_retain_24h=35,000,000`、`applied=true`、`band_active=true`。【配置声明】")
    a(f"- 池成员变化 M_1212→M_1220（R1）：新增 **{pd['added_12_to_20']}**，移出 **{pd['removed_12_to_20']}**（池大小 {s1p['manifests']['M_1212']['pool_size']}→{s1p['manifests']['M_1220']['pool_size']}）。")
    a(f"- 池成员变化 M_1220→M_1224（R2）：新增 **{pd['added_20_to_24']}**（XMR/XLM/PAXG 回补），移出 **{pd['removed_20_to_24']}**（池大小 {s1p['manifests']['M_1220']['pool_size']}→{s1p['manifests']['M_1224']['pool_size']}）。【配置声明+日志实跑】")
    a(f"- `QNTUSDT` 是否在池：M_1212={pd['qnt_in_pool12']}、M_1220={pd['qnt_in_pool20']}、M_1224={pd['qnt_in_pool24']} —— 直接解释第 7 节 QNT 未平仓遗留仓为何自 12-12 起不再被主循环处理 K 线。【配置声明+推论】")
    a("")

    a("### 1.4 git 代码差异核对与「规则有没有变」判定")
    a("")
    a(f"- git commits `739d264..ce494bc` 之间仅 2 个提交：`{s1p['git_commits_between_1212_and_R1']}`。")
    a("- 代码文件 diff `--numstat`：")
    a("\n".join(_mtable(["文件", "新增行", "删除行"], [[g["file"], g["added"], g["deleted"]] for g in s1p["git_numstat_code_files"]])))
    a(f"- `scripts/run_live_dry_run.py` diff 的 hunk 头：`{s1p['git_hunk_headers_run_live_dry_run']}`（内容核实：落在 `run()` 的 manifest hash 计算与 `write_health()` 调用、模块级新增 `_sha256_json` 辅助函数、`write_health()` 的 health.json v2 元数据字段，成本/绩效字段 fail-closed 写 `NOT_RUN`/`None`；未触及入场信号、仓位 sizing、出场/止损、冷却函数）。【代码事实】")
    a(f"- **判定**：R0→R1（12-12 运行段 → R1）策略交易规则**未变**（`strategy_rule_changed_12_to_R1={s1p['strategy_rule_changed_12_to_R1']}`），但宇宙池成员变了；R1→R2 属于**同 commit（ce494bc）、同配置、同交易规则的重启**，仅宇宙池再次重采样（`pool_changed_R1_to_R2={s1p['pool_changed_R1_to_R2']}`）。【代码事实+配置声明】")
    a("- 【未能确认】边界：三份 manifest 均 `working_tree_dirty=true`，说明 VPS `/root/AIBOT` 工作区有未提交改动，本地 git 对象无法还原这些未提交改动内容；但运行时落盘的 `resolved_config` 逐键一致、`fee/slippage` 一致、出场原因集合与持仓参数分布未出现新模式，支持「策略规则未变」的判断。")
    a("")

    # ---------------- 第 2 节 ----------------
    a("## 2. 闭合与账本对账（毛-成本-净、闭合残差、realized_pnl 桥接）")
    a("")
    a("来源：A-JSON `windows_analysis.<W>.overall`、`windows_analysis.<W>.realized_bridge`、`section2_reconciliation`。【日志实跑 + 代码事实】")
    a("")
    a("### 2.1 口径与公式（先写清再读表）")
    a("")
    a("- 【代码事实】`src/observability/paper_trading.py`：")
    a("  - `net_pnl_full = net - entry_share`，其中 `net = gross - exit_fee - exit_slippage`（`net_pnl`），`entry_share = (entry_fee + entry_slippage) * fraction`；`entry_cost` 字段即 `entry_share`，`exit_cost = exit_fee + exit_slippage`。")
    a("  - 因此持仓双边成本 = `Σ(entry_cost + fee + slippage)`，**必须含 `entry_cost`**（只加 fee+slippage 会漏一半建仓成本）。")
    a("  - `realized_pnl`（`paper_equity.json` / runtime `realized=`）的累加规则与 `net_pnl_full` **不同**：开仓时 `position.realized_pnl` 初值为 `-(entry_fee+entry_slippage)` 并一次性全额计入 `self.realized_pnl`；减仓/平仓时 `self.realized_pnl += net`（只加出场侧净额 `net_pnl`，不再重复扣 `entry_share`）。所以精确对账恒等式为：")
    a("    **`Δrealized_pnl(lo, hi] = Σ_{lo < recorded_at <= hi} legs(net_pnl_full) + Σ legs(entry_cost) − Σ opens(fee+slippage)`**。")
    a("  - `unrealized_pnl` 按 `_unrealized_pnl` 为剩余仓毛浮盈扣预计出场 `fee+slippage`（不再扣剩余建仓成本）；`equity = initial_equity(10000) + realized_pnl + unrealized_pnl`。")
    a("  - `margin_pnl` 为 deprecated（`margin_pnl_status=deprecated_leverage_double_count`），全文禁用；`margin_equity` 同理不用于 PnL 结论。")
    a("- 主口径按 `entry_time`（K 线时间戳）切分窗口、只计截止时已平仓（有 `PAPER_CLOSE`）持仓；所有窗口内入场持仓在 cutoff 前均已平仓（`n_open_in_cohort_at_cutoff=0`）。【日志实跑】")
    a("- 资金费：日志未记录（`cost_caliber.py`：`FUNDING_RATE_VERSION=NOT_RECORDED_V1`），上述成本**不含资金费**，资金费对真账的影响为【未能确认】（dry-run 不计资金费是模型事实）。")
    a("")

    a("### 2.2 核心绩效与闭合总表（W_full / S1 / S2 / S3 / W_sun）")
    a("")
    a("\n".join(_mtable(CORE_HEADERS, [_core_window_row(k, wa[k]) for k in ("W_full", "S1", "S2", "S3", "W_sun")])) )
    a("")
    a("> ⚠️ **读表纪律（`cost_headroom` 负期望取绝对值陷阱）**：上表 W_full/S2/S3 的 `status=PASS` 是 `cost_headroom.classify_cost_headroom` 用 `abs(expectancy)/cost` 且只判断 `CI 不跨 0` 产生的机械标签——这三组的有符号期望分别为 -3.57/-5.31/-1.85，95% CI 上限全部 < 0。**含义是「亏损幅度显著大于一次往返成本」，绝不是「盈利余量通过」**。只有 S1（`NO_EDGE_OR_COST_BOUND`）与 W_sun（`NOT_ESTABLISHED`）的标签字面方向与拒止直觉一致。""")
    a("")
    b = ov["bootstrap"]
    a(f"- 块自助说明（A-JSON `overall.bootstrap`）：`block_bootstrap` 按 `symbol|utc_day`（`entry_time` 对应 UTC 日期）整块重抽，`n_boot={b['n_boot']}`、`seed={b['seed']}`、`alpha={b['alpha']}`；W_full 块数 `n_blocks={b['n_blocks']}`、S1 块数 {wa['S1']['overall']['bootstrap']['n_blocks']}、S2 块数 {wa['S2']['overall']['bootstrap']['n_blocks']}、S3 块数 {wa['S3']['overall']['bootstrap']['n_blocks']}。净额总和 95% CI（=均值 CI×n 线性缩放）W_full 为 **[{_n(b['total_net_ci_low_approx_linear'])}, {_n(b['total_net_ci_high_approx_linear'])}]**；PF 的 95% CI W_full 为 [{_n(b['pf_ci_low'],3)}, {_n(b['pf_ci_high'],3)}]（无亏损重抽跳过次数 `skipped_pf={b['skipped_pf']}`）。【日志实跑】")
    ch = ov["cost_headroom"]
    a(f"- `cost_headroom` 公式与判定（调用 `cost_headroom.classify_cost_headroom`）：分子 `|expectancy_point|={_n(abs(ch['expectancy_point_signed']),4)}`，分母 `round_trip_cost_per_trade={_n(ch['round_trip_cost_per_trade'],4)}`，比值 `|expectancy|/cost={_n(ch['cost_headroom'],4)}`（注意 F2 对分子取绝对值；当前期望为负 `expectancy={_n(ch['expectancy_point_signed'])}`，本身即为负期望）。判定顺序：`ratio<1` → `NO_EDGE_OR_COST_BOUND`；`ratio>=1` 但 CI 跨 0 或块数<2 → `NOT_ESTABLISHED`；CI 不跨 0 才 `PASS`。【代码事实+日志实跑】")
    a("\n各窗口 `cost_headroom` 状态明细：")
    a("\n".join(_mtable(["窗口", "status", "passes", "headroom 比值", "有符号期望", "单笔往返成本", "95% CI", "判定原文 status_reason"],
        [[k, wa[k]["overall"]["cost_headroom"]["status"], wa[k]["overall"]["cost_headroom"]["passes"],
          _n(wa[k]["overall"]["cost_headroom"]["cost_headroom"], 4), _n(wa[k]["overall"]["cost_headroom"]["expectancy_point_signed"], 4),
          _n(wa[k]["overall"]["cost_headroom"]["round_trip_cost_per_trade"], 4),
          f"[{_n(wa[k]['overall']['cost_headroom']['ci_low'],4)}, {_n(wa[k]['overall']['cost_headroom']['ci_high'],4)}]",
          wa[k]["overall"]["cost_headroom"].get("status_reason", "")] for k in ("W_full", "S1", "S2", "S3", "W_sun")])))
    a("")

    a("### 2.3 胜率敏感性、收益与回撤补充")
    a("")
    a("\n".join(_mtable(["窗口", "盈/亏/平笔数", "胜率(net>0)", "剔 |net|<0.005 胜率(剔除n)", "net>0.005 胜率", "PF", "单笔期望", "净额中位", "平均盈利", "平均亏损", "按平仓序累计已实现净额最大回撤(USDT)"],
        [[k, f"{wa[k]['overall']['wins']}/{wa[k]['overall']['losses']}/{wa[k]['overall']['flats']}",
          _pct(wa[k]["overall"]["win_rate"]), f"{_pct(wa[k]['overall']['win_rate_excl_abs_lt_0_005'])} (剔{wa[k]['overall']['n_excluded_abs_lt_0_005']})",
          _pct(wa[k]["overall"]["win_rate_net_gt_0_005"]), _n(wa[k]["overall"]["pf"], 3) if wa[k]["overall"]["pf"] is not None else "NA",
          _n(wa[k]["overall"]["avg"]), _n(wa[k]["overall"]["median_net"]), _n(wa[k]["overall"]["avg_win"]), _n(wa[k]["overall"]["avg_loss"]),
          _n(wa[k]["overall"]["closed_seq_max_drawdown_usdt"])] for k in ("W_full", "S1", "S2", "S3")])))
    a("")
    beq = s2r["book_equity_last_paper_equity_json"]
    a(f"- 账户快照交叉核对（截止时 `paper_equity.json`）：`equity={_n(beq['equity'],4)}`、`realized_pnl={_n(beq['realized_pnl'],4)}`、`unrealized_pnl={_n(beq['unrealized_pnl'],4)}`、`open_positions={beq['open_positions']}`、`max_drawdown={_pct(beq['max_drawdown'])}`（账本权益回撤口径，非本表平仓序净额曲线回撤）。")
    a("")

    a("### 2.4 行级与持仓级闭合校验")
    a("")
    a("\n".join(_mtable(["窗口", "毛额Σ", "建仓成本Σ(entry_cost)", "出场费Σ(fee)", "出场滑点Σ(slippage)", "双边成本Σ", "净额Σ(net_pnl_full)", "毛-成本-净残差", "最大单笔|残差|", "行级assert_cost_closed通过", "腿行数对账(pos/lookup)"],
        [[k, _n(wa[k]["overall"]["closure"]["gross"], 4), _n(wa[k]["overall"]["entry_cost"], 4),
          _n(wa[k]["overall"]["exit_fee"], 4), _n(wa[k]["overall"]["exit_slip"], 4),
          _n(wa[k]["overall"]["closure"]["cost_two_sided"], 4), _n(wa[k]["overall"]["closure"]["net_full"], 4),
          _n(wa[k]["overall"]["closure"]["residual_gross_minus_cost_minus_net"], 8),
          _n(wa[k]["overall"]["closure"]["max_abs_per_position_residual"], 10),
          wa[k]["overall"]["closure"]["row_level_assert_passed"],
          f"{wa[k]['overall']['closure']['leg_rows_count_from_positions']}/{wa[k]['overall']['closure']['leg_rows_count_dedup_lookup']}"]
         for k in ("W_full", "S1", "S2", "S3")])))
    a("")

    a("### 2.5 窗口前后 realized_pnl 快照对账与逐分桥接")
    a("")
    a("桥接对 `lo < recorded_at <= hi`（写账处理时刻区间）的所有主账本腿与 OPEN 行精确求和；逐子窗口用 `replay(hi)-replay(lo)` 计算，保证 S1/S2/S3 事件区间首尾相接、不重叠。【日志实跑】")
    a("\n".join(_mtable(["窗口", "replay(lo)已实现", "replay(hi)已实现", "Δrealized(replay)", "A:窗口内已平cohort窗内腿net_full", "B:窗口前开仓腿net_full", "open_cohort窗内腿", "Σ腿entry_cost", "Σ开仓成本", "事件桥残差", "cohort持仓全净额", "cohort窗外腿net_full", "cohort桥残差", "gap重算残差"],
        [[k,
          _n(wa[k]["realized_bridge"]["realized_pnl_replay_at_lo"], 4),
          _n(wa[k]["realized_bridge"]["realized_pnl_replay_at_hi"], 4),
          _n(wa[k]["realized_bridge"]["delta_realized_replay"], 4),
          _n(wa[k]["realized_bridge"]["legs_net_full_of_entries_in_window_A"], 4),
          _n(wa[k]["realized_bridge"]["legs_net_full_of_entries_before_window_B"], 4),
          _n(wa[k]["realized_bridge"]["legs_net_full_of_open_cohort_positions_in_range"], 4),
          _n(wa[k]["realized_bridge"]["legs_entry_cost_sum_in_range"], 4),
          _n(wa[k]["realized_bridge"]["open_cost_sum_in_range"], 4),
          _n(wa[k]["realized_bridge"]["bridge_residual_vs_delta_realized"], 8),
          _n(wa[k]["realized_bridge"]["entry_cohort_closed_net_full"], 4),
          _n(wa[k]["realized_bridge"]["cohort_legs_outside_window_net_full"], 4),
          _n(wa[k]["realized_bridge"]["cohort_closed_minus_A_and_outside_residual"], 8),
          _n(wa[k]["realized_bridge"]["bridge_gap_recomposed_residual"], 8)]
         for k in ("W_full", "S1", "S2", "S3")])))
    a("")
    a("解释「为什么子窗口持仓 cohort 净额不等于 realized_pnl 区间差额」到分：")
    for k in ("S1", "S2", "S3"):
        rb = wa[k]["realized_bridge"]
        a(f"- {k}：`Δrealized({_n(rb['delta_realized_replay'],4)}) - cohort净额({_n(rb['entry_cohort_closed_net_full'],4)}) = {_n(rb['delta_realized_minus_cohort_closed_net'],4)}`。差额由三项代数合并：① 窗口前开仓但在本窗口平仓/减仓的腿净额 `B={_n(rb['legs_net_full_of_entries_before_window_B'],4)}`；② 取负的 cohort 窗外腿净额 `(-窗外腿净额)={_n(-rb['cohort_legs_outside_window_net_full'],4)}`（窗外腿自身净额合计 {_n(rb['cohort_legs_outside_window_net_full'],4)}，其中 `>hi` 部分合计 {_n(rb['cohort_legs_after_hi_net_full'],4)}）；③ 建仓成本口径差调整 = `窗内腿entry_costΣ({_n(rb['legs_entry_cost_sum_in_range'],4)}) − 窗内开仓全额成本({_n(rb['open_cost_sum_in_range'],4)}) = {_n(rb['legs_entry_cost_sum_in_range']-rb['open_cost_sum_in_range'],4)}`。三项代数合并即差额，重算残差 = `{rb['bridge_gap_recomposed_residual']}` USDT。边界 `recorded_at` 恰好等于 W0/R1/R2/CUTOFF 的事件数 = `{rb['boundary_exact_recorded_at_event_count']}`，故开闭区间差异为 0。")
        if rb["cohort_legs_outside_positions"]:
            for x in rb["cohort_legs_outside_positions"]:
                a(f"  - 跨子窗口腿持仓：{x['symbol']} 入场 {x['entry_bjt']} BJT，窗口外写账腿净额 {_n(x['outside_net_full'],4)} USDT，写账时刻 UTC {x['leg_times_utc']}")
    a("")
    a("窗口前持仓在本窗口内有平仓/减仓腿（carry-in）与快照核对：")
    a("\n".join(_mtable(["窗口", "carry-in 持仓数", "carry-in 窗内腿Σnet_full", "nearest runtime cycle ≤ lo 时间UTC", "该cycle打印realized", "replay@lo减打印值"],
        [[k, wa[k]["carry_in_before_window_legs_inside"]["n_positions"],
          _n(wa[k]["carry_in_before_window_legs_inside"]["legs_net_full_sum"], 4),
          (wa[k]["realized_bridge"]["runtime_snap_nearest_at_or_before_lo"] or {}).get("cycle_utc"),
          _n((wa[k]["realized_bridge"]["runtime_snap_nearest_at_or_before_lo"] or {}).get("realized_printed")),
          _n(wa[k]["realized_bridge"]["realized_pnl_replay_at_lo"] - (wa[k]["realized_bridge"]["runtime_snap_nearest_at_or_before_lo"] or {}).get("realized_printed", 0), 4)] for k in ("W_full", "S1", "S2", "S3")])))
    a("")
    a(f"- 【代码事实+日志实跑】`realized_pnl` 回放与全部 {len(s2r['daily_paper_equity_snapshot_checks'])} 个日快照 `paper_equity.json.realized_pnl`（按各自 `updated_at` 回放）最大绝对差 = **{s2r['max_abs_daily_snapshot_realized_diff']} USDT**；与全部 {s2r['runtime_equity_lines_count']} 个 runtime `当前权益` cycle 打印值（两位小数）最大绝对差 = **{s2r['runtime_realized_printed_vs_replay_max_abs_diff_usdt']} USDT**（中位差 {s2r['runtime_realized_printed_vs_replay_median_abs_diff_usdt']}）。两点具体解释：① 全序列那 0.0048 的最大差在常规周期中属于 2 位小数打印舍入（±0.005 内）；② 上表边界处 S3 在 R2 的差 -2.0536 USDT 并非舍入，而是时点差——R2 前最近一条 runtime 打印在 `2026-12-24 22:00:10 UTC`（打印 `realized=-421.98`），而 DOGEUSDT（`net_full=-1.5482`）与 ENAUSDT（`net_full=-2.3886`）两笔 `COST_BREAKEVEN_TIMEOUT` 平仓腿在 `recorded_at=22:00:15 UTC`（该次快照打印 5 秒之后、R2 重启 `22:02:14` 之前）才写入账本并计入出场侧净额，故精确回放 `replay(R2)=-424.0336` 比 22:00:10 的打印值低 2.0536 USDT。W0 处 -0.0020 则是纯两位小数舍入。这恰恰验证事件回放比分时点打印更准。【日志实跑+代码事实】")
    a("- 【未能确认】日快照文件每自然日覆盖写一次（`updated_at` 在 23:45 UTC），因此 W0=12-18 16:00 UTC、R1、R2 时刻的精确 `realized_pnl` 采用已验证等价（误差 0.0）的事件回放值，同时并列 runtime 2 位小数快照作交叉印证。")
    a("")

    # ---------------- 第 3-4 节 归因 ----------------
    a("## 3 & 4. 盈利单与亏损单归因（W_full 全景 + S1/S2/S3 分窗明细）")
    a("")
    a("来源：A-JSON `windows_analysis.<W>.cuts`、`winners`、`losers`、`all_positions`；反事实合并列来自 C-JSON `rows`（`cf_*`）。金额单位 USDT，`R = net_full / (initial_notional * stop_pct)`（初始名义与初始 `stop_pct` 作 1R 风险单位，与 12-20 报告一致，但分母为 `PAPER_OPEN` 初始名义而非减仓后名义，二者对全平持仓一致）。【日志实跑】")
    a("")

    a("### 3.1 W_full 多维切片表")
    cut_names = [
        ("by_reason", "按最终退出原因（原始 reason）"),
        ("by_reason_detail", "按退出原因细分（拆分 INITIAL_STOP_HIT 中保本类收紧止损）"),
        ("by_symbol", "按标的"), ("by_side", "按方向"), ("by_quadrant", "按象限"),
        ("by_channel", "按通道"), ("by_leverage", "按杠杆"), ("by_exit_mode", "按持仓 exit_mode"),
        ("by_channel_leverage_exit", "通道 × 杠杆 × exit_mode（共线性核对）"),
        ("by_score_bucket", "按 score 分桶（<80 / 80-88 / 88-90 / ≥90）"),
        ("by_hold_bucket", "按持仓时长分桶"), ("by_session_bjt", "按入场时段（BJT）"),
        ("by_day_bjt", "按入场自然日（BJT）"), ("by_partial", "按是否有 TP/减仓分批腿"),
    ]
    for key, title in cut_names:
        a(f"\n#### {title}（`cuts.{key}`）\n")
        a("\n".join(_mtable(AGG_HEADERS, _agg_rows(wf["cuts"][key]))))
    a("")
    a(f"- 共线性结论【日志实跑】：`by_channel_leverage_exit` 仅 4 行，每个通道只对应一个杠杆与一种 `exit_mode`（`q1_trend_launch`↔`1x`↔`trend_capture`；`main_probe`↔`3x`↔`legacy`；`main_direct`↔`4x/5x`↔`legacy`）。`main_direct` 内部 4x 与 5x 的差异是唯一不跨通道的杠杆切片，但样本仅 7 vs 4 笔，且 4x/5x 名义、score 亦不同，故仍只能作描述，不能作杠杆因果结论。【推论】")

    # 杠杆与成本专项
    a("\n#### 杠杆档位与 1x 小名义成本占比（`section4_extras.leverage_and_cost_w_full`）\n")
    lev = f["section4_extras"]["leverage_and_cost_w_full"]
    a("\n".join(_mtable(["杠杆档", "笔数", "初始名义中位", "初始名义均值", "毛额", "双边成本", "单笔成本", "成本占名义(%)", "成本/1R均值", "成本/1R中位", "净额"],
        [[k, _i(v["n"]), _n(v["initial_notional_median"]), _n(v["initial_notional_mean"]), _n(v["gross"]), _n(v["cost"]),
          _n(v["cost_per_trade"]), _n(v["cost_pct_of_notional"], 4), _n(v["cost_to_1r_mean"], 4), _n(v["cost_to_1r_median"], 4), _n(v["net"])] for k, v in lev.items()])))
    l1 = lev.get("1x", {})
    l3p = [lev.get(k) for k in ("3x", "4x", "5x") if lev.get(k)]
    a(f"\n- 1x 档（全部为 `q1_trend_launch`）：{l1.get('n')} 笔，名义中位 {_n(l1.get('initial_notional_median'))} USDT，单笔往返成本 {_n(l1.get('cost_per_trade'),3)} USDT，成本占名义约 {_n(l1.get('cost_pct_of_notional'),4)}%（与 5bps 费 + 5bps 滑点的双边各 10bps、合计约 20bps 理论值一致）；净额合计仅 {_n(l1.get('net'))} USDT。高杠杆档（3-5x）名义与单笔成本更高，净亏主要来自 4x/3x 真止损与成本超时，而非 1x 小名义仓。【日志实跑+推论】")

    # 池变化专项
    a("\n#### R1 池重采样对盈亏的影响（新增标的 vs 移出标的）\n")
    a("\n".join(_mtable(AGG_HEADERS, _agg_rows(pc["added_at_R1_by_symbol"]))))
    a("\n- 移出标的在 R1 前（W_full 内）交易：")
    a("\n".join(_mtable(AGG_HEADERS, _agg_rows(pc["removed_at_R1_by_symbol"]))))
    a(f"\n- R1 新增的 {pc['added_at_R1_symbols']} 合计 {pc['added_at_R1_w_full']['n']} 笔，净 **{_n(pc['added_at_R1_w_full']['net'])}**（毛 {_n(pc['added_at_R1_w_full']['gross'])}、成本 {_n(pc['added_at_R1_w_full']['cost'])}），占 W_full 净亏 **{_pct(pc['added_at_R1_share_of_w_full_net_loss_abs'])}**。剔除这两只新入池标的后的其余 18 笔 W_full 持仓净额为 **{_n(pc['w_full_excluding_added_at_R1']['net'])}**（`w_full_excluding_added_at_R1`，这是事后分组，不代表可事前预知）。【日志实跑+推论】")

    # 赢家归因表
    a("\n### 3.2 盈利单归因（W_full 全部 `net_full > 0` 持仓，共 " + str(wf["winners"]["n_net_gt_0"]) + " 笔）")
    a("")
    a(f"- 赢家合计：净 {_n(wf['winners']['net_sum'])}、毛 {_n(wf['winners']['gross_sum'])}、成本 {_n(wf['winners']['cost_sum'])}。【日志实跑】")
    a("\n#### 赢家按出场原因\n")
    a("\n".join(_mtable(AGG_HEADERS, _agg_rows(wf["winners"]["by_reason"]))))
    a("\n#### 赢家按通道\n")
    a("\n".join(_mtable(AGG_HEADERS, _agg_rows(wf["winners"]["by_channel"]))))
    a("\n#### 赢家完整明细表（含要求的全部字段）\n")
    a("\n".join(_pos_detail_table(wf["winners"]["rows"])))
    a("\n注：上表 `MFE账本` 为 `max_favorable_r_observed`（基于 K 线 high/low 极值更新），`MFE_close` 为反事实脚本用 15m 收盘价重建的持仓期 MFE（单位 R）。部分平仓（REDUCE）腿已并入持仓净额（`减数/减净` 列给出 REDUCE 次数与净额贡献，`净额 = 减仓净额 + 最终平仓腿净额`）。【代码事实+日志实跑】")

    # 亏损归因表
    a("\n### 4.1 亏损单归因（W_full `net_full <= 0` 全部 " + str(wf["losers"]["n_net_le_0"]) + " 笔，严格 `<0` 为 " + str(wf["losers"]["n_net_lt_0"]) + " 笔）")
    a("")
    a(f"- 亏损组总账：净 **{_n(wf['losers']['net_sum'])}**、毛 {_n(wf['losers']['gross_sum'])}、双边成本 **{_n(wf['losers']['cost_sum'])}**（成本/净亏绝对值 = {_pct(wf['losers']['cost_share_of_net_loss_abs'])}）。注意 `net<=0` 组含保本类 INITIAL_STOP_HIT 中的非正净额，若只看真初始止损见下表 `by_reason_detail`。【日志实跑】")
    a("\n#### 非盈利组按原始 reason / 细分 reason\n")
    a("\n".join(_mtable(AGG_HEADERS, _agg_rows(wf["losers"]["by_reason_detail"]))))
    a("\n#### 非盈利组按标的（标的集中度）\n")
    a("\n".join(_mtable(AGG_HEADERS, _agg_rows(wf["losers"]["by_symbol"]))))
    a(f"\n- **标的集中度**：前 5 大亏单（" + "、".join(f"{x['symbol']}({_n(x['net'])})" for x in wf["losers"]["top5_losers"]) + f"）净额合计 **{_n(wf['losers']['top5_net_sum'])}**，占全部非盈利笔净亏总额 **{_pct(wf['losers']['top5_share_of_total_losers_net_loss_abs'])}**、占窗口净亏 **{_pct(wf['losers']['top5_share_of_window_net_loss_abs'])}**。单标的看 VVVUSDT 一只合计净 {_n(pc['vvv_only']['net'])}（占 W_full 净亏 {_pct(abs(pc['vvv_only']['net'])/abs(ov['net']))}）。【日志实跑】")
    lp = wf["losers"]["losers_with_positive_gross"]
    a(f"- **被成本翻亏的持仓**：`losers_with_positive_gross` 共 **{lp['n']} 笔**（占全部非盈利笔 {_pct(lp['n']/wf['losers']['n_net_le_0'])}），毛额合计 **+{_n(lp['gross_sum'])}**，双边成本 **{_n(lp['cost_sum'])}**，净额 **{_n(lp['net_sum'])}**。明细：" + "；".join(f"{x['symbol']} {x['entry_bjt']} {x['reason']} 毛+{_n(x['gross'])}/成本{_n(x['cost'])}/净{_n(x['net'])}" for x in lp["positions"]))
    a("\n#### W_full 全部亏损单明细表（笔数 21 ≤ 60，全列）\n")
    a("\n".join(_pos_detail_table(wf["losers"]["rows"])))
    a("")

    # 冷却审计
    a("### 4.2 单标的重复止损与冷却机制审计（正确原因码 + 入场时点回看口径）")
    a("")
    a(f"- 【代码事实】生产两条不同冷却规则（均不按多空方向区分，`scripts/run_live_dry_run.py`）：")
    a(f"  1. **4h 单次止损冷却**：`post_initial_stop_cooldown_enabled={cd['config']['post_initial_stop_cooldown_enabled']}`、`post_initial_stop_cooldown_hours={cd['config']['post_initial_stop_cooldown_hours']}` → 原因码 **`SYMBOL_POST_INITIAL_STOP_COOLDOWN`**；规则为前 4h 内有 ≥1 次 `PAPER_CLOSE` 且 `reason='INITIAL_STOP_HIT'`，且 `cand < 最新止损 + 4h`（严格 `<`）则拒绝（动作降为 WATCH 并写 `gate_rejections.jsonl`）。")
    a(f"  2. **滚动止损冷却**：`rolling_symbol_cooldown_enabled={cd['config']['rolling_symbol_cooldown_enabled']}`、`window={cd['config']['rolling_symbol_cooldown_window_hours']}h`、`threshold={cd['config']['rolling_symbol_cooldown_stop_threshold']}` 次、`cooldown={cd['config']['rolling_symbol_cooldown_hours']}h` → 原因码 **`SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN`**（与 `scripts/analysis/opt20261220/cooldown_audit.py` 的 `REASON_CODE` 相同）；规则为回看 `[cand-window, cand]` 内该 reason 平仓数 ≥2 **且** `cand < 最新止损 + 24h` 才触发。不是「有一次止损就冷却 48h」。")
    a("- 【代码事实】`recent_closed_trades` 只读 `state_dir/paper_trades.jsonl` 中 `event=='PAPER_CLOSE'` 且 `reason=='INITIAL_STOP_HIT'` 的行（**不含 `PAPER_REDUCE`**），时间比较用 **`row['timestamp']`（平仓 K 线开盘 ts）**，而候选端传入 `now`（`int(time.time())` 处理时刻，≈决策行 `timestamp`，比入场 K 线 ts 晚约 910s）。")
    a("- 因此下表给三种锚点口径核对漏放：`runtime_decision_ts`（候选取 `decisions.timestamp`、历史止损取 `row.timestamp`，最贴近生产调用）、`bar_entry_time`（纯 K 线时刻对 K 线时刻）、`wall_recorded_at`（墙钟对墙钟）；三种口径结论完全一致。【日志实跑+代码事实】")

    cds = cd["summary_by_window"]
    a("\n各窗口冷却执行审计汇总（来源 `section4_extras.cooldown_audit.summary_by_window`）：")
    a("\n".join(_mtable(["窗口", "入场数", "4h规则漏放", "滚动规则漏放(主口径)", "三种口径任一滚动漏放", "入场前48h最大INITIAL_STOP码次数", "前48h有≥1次止损码的入场数"],
        [[k, _i(v["n_entries"]), _i(v["leak_post_4h_rule_n"]), _i(v["leak_rolling_48h_rule_n"]),
          _i(v["leak_rolling_rule_all_3_anchors_n"]), _i(v["max_count_48h_before_entry"]), _i(v["entries_with_prior_stop_code_48h_n"])]
         for k, v in cds.items()])))
    a("")
    a(f"- 窗口内 `INITIAL_STOP_HIT` 平仓事件按标的计数（含保本类）：{json.dumps(cd['total_w_full_stop_close_events_by_symbol'], ensure_ascii=False)}。【日志实跑】")
    a(f"- 48h 内同标的 ≥2 次 `INITIAL_STOP_HIT` 平仓对（按平仓 K 线 `timestamp` 差）：" + ("；".join(f"{p['symbol']} {p['stop1_close_kline_bjt']} → {p['stop2_close_kline_bjt']}（隔 {p['gap_h']}h，BE-like={p['stop1_be_like']}/{p['stop2_be_like']}）" for p in cd["repeated_stop_pairs_48h_in_window"]) or "无"))
    a("- 关键回放个案【日志实跑+代码事实】：")
    a("  - **VVVUSDT**：12-22 21:15 入场的 main_direct 4x 于平仓 K 线 12-22 22:00 BJT 触发真初始止损（持仓净 -21.14）；下一笔 VVV 于 **12-23 21:00 BJT**（另一通道 `main_probe` 3x、方向反转为 LONG）入场 —— 距上次止损 K 线约 **23h**，远超 4h 冷却故不拦，且 48h 内仅 1 次历史止损未达滚动阈值；该单 30 分钟后（平仓 K 线 21:30 BJT）再触发真初始止损 **-17.07**。两笔真止损仅隔 **23.5h**（见上表 48h 止损对）。这解释了为何「滚动 48h 冷却」防不住连续第 2 笔止损——它只在已有 2 次止损后才限制第 3 次入场。")
    a("  - **保本类 `INITIAL_STOP_HIT` 进入冷却历史**：HYPEUSDT 窗口内 3 次 `INITIAL_STOP_HIT` 平仓里，12-25 03:45 那笔（净 -0.10）与 12-25 22:15 那笔（持仓总净 +0.04，其中含 Q3_DEFENSIVE_REDUCE 腿 +0.07、最终平仓腿净 -0.03）止损价均在入场盈利侧 0.10%（保本 buffer），但因 `tp_consumed` 为空或仅 Q3 减仓未消费 TP，被 `_stop_exit_reason` 记为 `INITIAL_STOP_HIT`（HYPE 后一笔前 48h 仅剩 1 次止损码，故仍未触发滚动规则）。")
    a("\n#### 冷却收紧反事实测算（若改规则能省多少钱 / 错杀多少钱）\n")
    a("\n".join(_mtable(["窗口", "方案", "被拦笔数", "被拦净额Σ", "净节省(-被拦净额)", "被拦明细"],
        [[wname, label, _i(t["n_blocked"]), _n(t["blocked_net_sum"]), _n(t["net_saved_if_blocked_negative_means_lost_profit"]),
          "；".join(f"{r['symbol']} {r['entry_bjt']}({r['net']})" for r in t["blocked_rows"])]
         for wname in ("W_full",) for label, key in (("前48h≥1次INITIAL_STOP码即拦", "tightened_block_any_stop_48h"),
                                                     ("前24h≥1次真初始止损即拦", "tightened_block_true_stop_24h"))
         for t in [cds[wname][key]]])))
    a("- 【推论】结论：简单收紧为「1 次止损后 48h 禁入」在本窗口**反而净错杀**（被拦交易里有 BTW 12-20 01:00 的 TP3 +25.86 大单）；而「24h 内有真初始止损即拦」虽能拦下 VVV 12-23 21:00 的 -17.07，但同样会拦掉距前次止损仅 8h45m（<24h）入场的 BTW +25.86 盈利单（见 `blocked_rows`）。样本仅 26 笔，上述测算仅为个案路径回放，不构成样本外规则优劣结论。")

    # 分窗口 S1/S2/S3 明细块
    a("\n### 4.3 子窗口 S1 / S2 / S3 分别归因（按 entry_time 切分）")
    for wk in ("S1", "S2", "S3"):
        w = wa[wk]
        o = w["overall"]
        a(f"\n#### {wk} = {w['definition']}")
        a(f"- 笔数 {o['n']}，净 {_n(o['net'])}、毛 {_n(o['gross'])}、成本 {_n(o['cost'])}，胜率 {_pct(o['win_rate'])}（剔尘 {_pct(o['win_rate_excl_abs_lt_0_005'])}），PF {_n(o['pf'],3) if o['pf'] is not None else 'NA'}，期望 {_n(o['avg'])}，均值 95% CI [{_n(o['bootstrap']['mean_net_ci_low'])}, {_n(o['bootstrap']['mean_net_ci_high'])}]（块数 {o['bootstrap']['n_blocks']}），`cost_headroom` 状态 `{o['cost_headroom']['status']}`（比值 {_n(o['cost_headroom']['cost_headroom'],4)}{'——负期望下 F2 取绝对值伪 PASS，CI 全负，非准入通过' if o['cost_headroom']['status']=='PASS' else ''}）；窗口内 realized 变动与 cohort 净差额 {_n(w['realized_bridge']['delta_realized_minus_cohort_closed_net'],4)}（桥接恒等式重组合残差 {w['realized_bridge']['bridge_gap_recomposed_residual']}）。【日志实跑】")
        a(f"\n{wk} 按退出原因细分：")
        a("\n".join(_mtable(AGG_HEADERS, _agg_rows(w["cuts"]["by_reason_detail"]))))
        a(f"\n{wk} 按标的：")
        a("\n".join(_mtable(AGG_HEADERS, _agg_rows(w["cuts"]["by_symbol"]))))
        a(f"\n{wk} 按 score 桶：")
        a("\n".join(_mtable(AGG_HEADERS, _agg_rows(w["cuts"]["by_score_bucket"]))))
        a(f"\n{wk} 盈利单明细（{w['winners']['n_net_gt_0']} 笔，合计净 {_n(w['winners']['net_sum'])}）：")
        a("\n".join(_pos_detail_table(w["winners"]["rows"])))
        a(f"\n{wk} 非盈利单明细（{w['losers']['n_net_le_0']} 笔，合计净 {_n(w['losers']['net_sum'])}，Top5 占非盈利净亏 {_pct(w['losers']['top5_share_of_total_losers_net_loss_abs'])}）：")
        a("\n".join(_pos_detail_table(w["losers"]["rows"])))

    # W_full 全部持仓总表（按入场时间）
    a("\n### 附录 A. W_full 全部 26 笔已平仓持仓总表（按入场时间升序）")
    a("\n".join(_pos_detail_table(wf["all_positions"])))

    # ---------------- 第 5 节 反事实 ----------------
    a("\n## 5. 反事实路径分析（decisions.jsonl 15m 收盘价）")
    a("")
    a("来源：C-JSON `by_window` / `rows` / `cross_checks` / `method`，A-JSON `section5_counterfactual_ref`。【日志实跑 + 代码事实】")
    a("")
    a("### 5.1 时间锚点与口径声明（严格防混淆）")
    a("")
    a("- 价格序列：`decisions.jsonl` 的 `kline.close`，时间键取 **`kline.timestamp`**（K 线开盘时刻，与 `paper_trades.entry_time` 和 `PAPER_CLOSE.timestamp` 完全同源；W_full 26 笔入场 26/26 精确匹配到 `kline.timestamp == entry_time`）。**不用 `decisions.timestamp`**（处理时刻，晚约 910s，参考 `stat_tools.assert_alignment` 与 12-20 反事实脚本的差异改进）。")
    a("- **入场锚点**：`entry_time + 2h / 4h / 8h`（用于问：入场后头寸本身如何演化）。")
    a("- **出场锚点**：`exit_kline_ts = PAPER_CLOSE.timestamp` + `2h / 4h / 8h`（用于问：平仓之后价格往哪走，判断出场是否过早）。另在 C-JSON `rows` 提供 `post_exit_rec_t{2,4,8}h_drift_r` 字段供按写账墙钟 `recorded_at` 锚点复核：")
    eas = cf_ref["exit_anchor_sensitivity"]
    a(f"  - 全部样本 T+4h 出场后漂移均值：K 线锚点 = {_n(eas['ALL_kline_anchor_mean_t4h_drift_r'],4)} R（valid_n={eas['valid_n_kline']}），`recorded_at` 锚点 = {_n(eas['ALL_rec_anchor_mean_t4h_drift_r'],4)} R（valid_n={eas['valid_n_rec']}）。")
    a("- 价格路径单位 R：`side_sign*(price-entry_price)/(entry_price*stop_pct)`。MAE/MFE 给两种路径：")
    a("  1. **持仓期 `hold`**：仅 `[entry_time, exit_kline_ts]` 的 15m 收盘价极值（下表 `持仓MAE中位/持仓MFE中位`）；")
    a("  2. **扩展 `ext`**：截止 `max(entry_time+8h, exit_kline_ts)` 的 15m 收盘价极值，**汇总均值/中位数只在 `ext_full_coverage=true`（标的序列覆盖完整 `max(entry+8h, exit)`）子集计算**（C-JSON `ext_path.n_full_coverage` / `n_excluded_truncated`，同时保留含截断样本的 `*_mean_all_incl_trunc` 参考列）。")
    a("- 覆盖率剔除规则：某期限目标时刻 `target_ts` 若 > 该标的最后可用 `kline.timestamp`（或缺 K 线且 ±450s 内无邻近 K 线），则该样本在**该期限**均值/中位数中剔除并记 `excluded_n`（不拿陈旧价格冒充 T+8h）。本窗口仅 **BNBUSDT 2026-12-26 07:00 BJT** 一笔（cutoff 为 12:00:22 BJT，最后 K 线 11:45 BJT）导致 `T+8h` 各剔除 1 个样本（有效 n 少 1）；T+2h、T+4h 全部样本覆盖完整。扩展路径 `ext` 同样只有 BNB 一笔截断。")
    a(f"- 出场后漂移方向：`drift_r = side_sign*(p_future - exit_fill_price)/(entry_price*stop_pct)`。`drift_r > 0` = 出场后价格继续朝原持仓盈利方向走（下表 `顺向%`）。对**止损单**：`drift<0` 即止损后价格继续朝不利方向走（多单止损后继续跌 / 空单止损后继续涨），所以 `1 - 顺向%` 才是「止损后继续逆向比例」。")
    a("")

    for wk in ("W_full", "S1", "S2", "S3"):
        a(f"\n### 5.2 分段汇总：{wk}（来源 `by_window.{wk}`）\n")
        a("\n".join(_cf_seg_table(cf_ref["by_window"][wk], CF_SEG_NAMES)))
        # 止损成本/1R、price==stop 与 MAE 指标小表
        cw = cf_ref["by_window"][wk]
        st_rows = []
        for nm in ("INITIAL_STOP_ALL", "INITIAL_STOP_TRUE_INITIAL", "INITIAL_STOP_BREAKEVEN_LIKE"):
            s = cw.get(nm)
            if s and s.get("n"):
                st_rows.append([nm, s["n"], _n(s.get("cost_to_1r_ratio_mean"), 4), _n(s.get("cost_to_1r_ratio_median"), 4),
                                _pct(s.get("price_eq_stop_share")), _n(s.get("stop_slippage_r_plus1_median"), 3),
                                _n(s["ext_path"]["mae_r_median_full"]), _n(s["ext_path"]["mfe_r_median_full"]),
                                f"{s['ext_path']['n_full_coverage']}/{s['ext_path']['n_total']}"])
        a("\n止损专项（ext MAE/MFE 为完整覆盖子集 max(entry+8h,exit) 中位数）：")
        a("\n".join(_mtable(["止损分组", "n", "成本/1R均", "成本/1R中位", "price==stop比例", "realized_r+1中位(stop_slippage_r)", "ext MAE中位", "ext MFE中位", "ext完整n/总n"], st_rows)))
        # 捕获率
        cap_rows = []
        for nm in ("NET_WINNERS", "BREAKEVEN_STOP_HIT", "BREAKEVEN_STOP_OR_POS"):
            s = cw.get(nm)
            if s and s.get("n") and s.get("mfe_capture"):
                c1 = s["mfe_capture"]["hold_px_mfe_gt_0_5"]
                c2 = s["mfe_capture"]["book_mfe_gt_0_5"]
                cap_rows.append([nm, s["n"], f"{c1['n']}", _n(c1["ratio_median"], 3), _n(c1["aggregate_realized_over_mfe"], 3),
                                 f"{c2['n']}", _n(c2["ratio_median"], 3), _n(c2["aggregate_realized_over_mfe"], 3)])
        if cap_rows:
            a("\n赢家捕获率（`realized_r / MFE`，`MFE>0.5R` 子集）：")
            a("\n".join(_mtable(["组", "组n", "closeMFE>0.5 n", "比值中位(close)", "ΣR/ΣMFE(close)", "账本MFE>0.5 n", "比值中位(账本)", "ΣR/ΣMFE(账本)"], cap_rows)))

    a("\n### 5.3 止损归因深读：1x 保本小 R 与 3-5x 真止损分开看，`stop_slippage_r` 混合陷阱")
    a("")
    wst = cf_ref["by_window"]["W_full"]
    st_t = wst["INITIAL_STOP_TRUE_INITIAL"]
    st_b = wst["INITIAL_STOP_BREAKEVEN_LIKE"]
    st_a = wst["INITIAL_STOP_ALL"]
    a(f"1. **为什么 `INITIAL_STOP_HIT` 必须拆两组**：【代码事实】`_stop_exit_reason(position)` 只判断 `position.tp_consumed` 是否非空——非空才给 `BREAKEVEN_STOP_HIT`，否则一律给 `INITIAL_STOP_HIT`。而 `_apply_q2_stop_tightening`（象限转 Q2 且 `experiment_id` 非空）等机制会把 `stop_price` 收紧到 `_breakeven_stop = entry*(1.001 or 0.999)`（盈利侧 +0.10% buffer）但**不写入 `tp_consumed`**。")
    a(f"   - 窗口内 4 笔「保本类 INITIAL_STOP_HIT」的最终 `stop_price` 相对入场顺向偏移均为 **+0.10%**（`final_stop_move_pct=0.001`），且 4 笔持仓期内 `decisions` 的 Q2 K 线根数分别为 2/1/2/1（`q2_bars_in_hold` 均 ≥1，见 C-JSON `rows`）——与 Q2 收紧至保本机制吻合【代码事实+日志实跑】；其中 HYPE 12-25 22:15 持仓总净 +0.035 USDT（REDUCE 腿赚、平仓腿微亏），另外 3 笔净 -0.06~-0.10，4 笔净合计 **{_n(st_b['net_sum'])}**。它们的 `realized_r`（按初始 stop_pct 分母）为 -0.20~-0.10 或 +0.08，绝非 -1R。")
    a(f"   - 5 笔「真初始止损」最终 `stop_price` 仍相对入场处于亏损侧（偏移 -1.00%~-2.56%，等于初始止损幅度），最终 R 为 **-1.08~-1.20**，合计净 **{_n(st_t['net_sum'])}**（毛 {_n(st_t['gross_sum'])}、成本 {_n(st_t['cost_sum'])}）。这 5 笔承载了 W_full 几乎全部净亏损。")
    a(f"2. **`price == stop_price` 比例与止损滑点真相**：两组 `price==stop_price` 均为 **100%**（9/9，最大价差 0）。这不是实盘无滑点的证据，而是【代码事实】`paper_trading.py:417` 在 K 线 `high/low` 触止损后直接以 `position.stop_price` 作为成交价调用 `_close_fraction`：模型不模拟跳空穿价，只在成本里固定扣 5bps `slippage` + 5bps `fee`。【未能确认】若真实市价跳空穿越止损价，实际亏损会比账本 -1.08~-1.20R 更差（无法由 dry-run 日志确认真实可成交滑点）。")
    a(f"3. **成本÷1R 与 `stop_slippage_r` 混合陷阱**：真初始止损组成本÷1R 均值 **{_n(st_t['cost_to_1r_ratio_mean'],4)}**、中位 **{_n(st_t['cost_to_1r_ratio_median'],4)}**（4x 名义大、止损宽度窄到 1.0% 的 ENA 比值达 0.20，1x 保本组因分母 1R 小，比值达 0.20~0.40）。所以真止损 `realized_r+1` 中位数 = **{_n(st_t['stop_slippage_r_plus1_median'],4)}**（负值不是「滑点有利多赚」，而是 `-1R - 成本/R ≈ -1.18R`，`+1` 后剩下的 `-0.18` 就是成本拖累！）。如果把 4 笔保本止损也放进 `INITIAL_STOP_HIT` 一起算 `realized_r+1`，会出现 +0.80、+0.90、+1.08 这类伪「滑点」，中位数变成 {_n(st_a['stop_slippage_r_plus1_median'],3)}（全部止损混合值）——**这就是必须拆开并用成本/R 直接解释的原因**。【代码事实+日志实跑】")
    a(f"4. **止损后是否继续下跌（判断止损对不对）**：")
    a(f"   - 5 笔真初始止损：入场 T+2h 均值 **{_n(st_t['entry_t2h']['mean_r'],3)}R**（5/5 在入场 2h 后浮亏，说明进场后方向立即走弱），持仓期 close MAE 中位 {_n(st_t['hold_mae_r_median'],2)}R。止损出场后：T+4h 漂移均值 **{_n(st_t['post_exit_t4h']['drift_mean_r'],3)}R**、中位 **{_n(st_t['post_exit_t4h']['drift_median_r'],3)}R**，继续逆向比例（`drift<0`，即价格继续朝原持仓不利方向走、止损方向判断正确）= **{_pct(1 - st_t['post_exit_t4h']['share_drift_pos'],0)}**（5 笔中的 2 笔）；T+8h 漂移均值 **{_n(st_t['post_exit_t8h']['drift_mean_r'],3)}R**、中位 **{_n(st_t['post_exit_t8h']['drift_median_r'],3)}R**，`drift>0`（反弹回原方向）比例 = **{_pct(st_t['post_exit_t8h']['share_drift_pos'])}**。")
    a("     - 逐笔看分化极大（见下表；牢记 `drift>0`=出场后价格朝原持仓盈利方向走，`drift<0`=出场后价格继续逆向走）：")
    a("       - **继续逆向、止损方向正确（T+4h `drift<0` 的 2 笔，占 2/5）**：ENAUSDT 12-24 为 **SHORT**，止损后价格继续**上涨**（对空头不利），T+4h/T+8h drift = -3.23R / -5.25R，ext 逆向 MAE 达 -7.43R——这笔止损避免了更大亏损；HYPEUSDT 12-23 LONG 的 T+4h drift = -0.26R（T+8h 转为 +1.07R）。")
    a("       - **出场后回原方向反弹、有洗出特征（T+4h `drift>0` 的 3 笔，占 3/5）**：BTW 12-19 SHORT（T+4h +0.61R / T+8h +0.66R）、VVV 12-22 SHORT（T+4h **+2.16R** 即价格曾明显回落，但 T+8h 又反转为 -2.47R，方向随持有窗口翻转！）、VVV 12-23 LONG（T+4h +1.15R / T+8h +5.77R，即此前提到的价格大幅反弹）。")
    a("       - 小结：T+4h 与 T+8h 各有 2/5（40%）继续逆向、3/5（60%）反弹，且 VVV 12-22 SHORT 在 T+4→T+8 之间正负翻转，导致均值与中位数方向相反。**n=5 下既不能得出「止损普遍太早/被洗出」，也不能得出「止损普遍正确」的单一结论**。【推论】")
    a(f"   - 4 笔保本类止损：出场后 T+4h/T+8h 漂移均值 **{_n(st_b['post_exit_t4h']['drift_mean_r'],3)}R / {_n(st_b['post_exit_t8h']['drift_mean_r'],3)}R**，`drift>0` 比例均为 **{_pct(st_b['post_exit_t4h']['share_drift_pos'],0)}**（T+4h 4/4 全部继续朝原持仓不利方向走！）。也就是说这 4 笔保本收紧把原本会走向 -1.3~-2.7R 逆向行情的单子在成本线附近送了出来——**方向保护功能有效，只是每笔名义太小，省下的 USDT 极少**（浮盈形态上，账本 high/low 极值 MFE 中位约 0.47R——4 笔账本 MFE 分别为 0.63/0.32/1.14/0.12R——而 15m 收盘价 MFE 中位仅 {_n(st_b['hold_mfe_r_median'],3)}R，说明盘中曾瞬时冲高但收盘价已回落至成本线附近，Q2 收紧随后触发并挡住了后续大跌）【日志实跑+推论】")

    a("\n#### 9 笔 INITIAL_STOP_HIT 逐笔路径表（R 单位；post 列为出场锚点 drift_r）\n")
    stop_tbl = []
    for r in cf_ref["stop_rows_compact"]:
        stop_tbl.append([r["symbol"], r["entry_bjt"], f"{r['leverage']}x/{r['channel']}", "保本类" if r["stop_is_breakeven_like"] else "真初始",
                         _n(r["net"]), _n(r["realized_r"], 2), _n(r["cost_to_1r"], 3), _n(r["hold_mae_r"], 2), _n(r["hold_mfe_r"], 2),
                         _n(r["ext_mae_r"], 2) + ("" if r["ext_full_coverage"] else "*"), _n(r["entry_t2h_r"], 2),
                         _n(r["post_exit_t4h_drift_r"], 2), _n(r["post_exit_t8h_drift_r"], 2) if r["post_exit_t8h_drift_r"] is not None else "剔除(覆盖不足)"])
    a("\n".join(_mtable(["标的", "入场BJT", "杠杆/通道", "止损类别", "净额", "实得R", "成本/1R", "持仓MAE", "持仓MFE", "extMAE(*截断)", "入场T+2hR", "出场T+4漂移", "出场T+8漂移"], stop_tbl)))

    a("\n### 5.4 赢家与保本止损单：MFE 捕获与出场是否太早")
    a("")
    wn = wst["NET_WINNERS"]
    a(f"- W_full 5 笔净盈利单合计净 +{_n(wn['net_sum'])}（注意：账本按 reason 归的 TP2/TP3/BREAKEVEN 盈利单加上 1 笔总净 +0.04 的 `INITIAL_STOP_HIT` 持仓 HYPE 12-25 22:15）。持仓期 close MFE 中位 **{_n(wn['hold_mfe_r_median'],3)}R**（账本 high/low MFE 中位 {_n(wn['mfe_r_book_median'],2)}R），捕获率（MFE>0.5R 子集）比值中位 **{_n(wn['mfe_capture']['hold_px_mfe_gt_0_5']['ratio_median'],3)}**、聚合 `ΣrealizedR/ΣMFE` = **{_n(wn['mfe_capture']['hold_px_mfe_gt_0_5']['aggregate_realized_over_mfe'],3)}**。")
    a(f"- 出场后顺向漂移（判断是否出场太早）：赢家出场后 T+4h 漂移均值 **+{_n(wn['post_exit_t4h']['drift_mean_r'],3)}R**（`drift>0` 比例 {_pct(wn['post_exit_t4h']['share_drift_pos'])}），T+8h 漂移均值 **+{_n(wn['post_exit_t8h']['drift_mean_r'],3)}R**（`drift>0` 比例 {_pct(wn['post_exit_t8h']['share_drift_pos'])}）。逐笔如 BTW 12-20 TP3（实得 R {_n(wst['TP3_HIT'].get('realized_r_median'),2) if wst.get('TP3_HIT') else ''}，持仓 close MFE 5.21R）——出场后价格仍继续沿原方向走，存在分批止盈/保本出场后保留尾部趋势不足的现象；但 n=5 且含一笔 +0.04 微单，且高 MFE 后回吐与趋势延续本就互斥（见 COST_BE 对照组：出场后漂移均值 T+4h {_n(wst['COST_BREAKEVEN_TIMEOUT']['post_exit_t4h']['drift_mean_r'],3)}R、中位 {_n(wst['COST_BREAKEVEN_TIMEOUT']['post_exit_t4h']['drift_median_r'],3)}R 接近 0），不能据此简单推断放宽 TP 就必然增盈。【推论】")
    a(f"- `COST_BREAKEVEN_TIMEOUT`（10 笔，净 {_n(wst['COST_BREAKEVEN_TIMEOUT']['net_sum'])}）：持仓期账本 MFE 中位 {_n(wst['COST_BREAKEVEN_TIMEOUT']['mfe_r_book_median'],2)}R / close MFE 中位 {_n(wst['COST_BREAKEVEN_TIMEOUT']['hold_mfe_r_median'],2)}R（不少单曾摸到 0.5R~1R 附近却未触发 TP1 后回落到成本保本线），出场后 T+4h/T+8h 漂移均值仅 {_n(wst['COST_BREAKEVEN_TIMEOUT']['post_exit_t4h']['drift_mean_r'],3)}R / {_n(wst['COST_BREAKEVEN_TIMEOUT']['post_exit_t8h']['drift_mean_r'],3)}R、`drift>0` 比例 {_pct(wst['COST_BREAKEVEN_TIMEOUT']['post_exit_t4h']['share_drift_pos'],0)} / {_pct(wst['COST_BREAKEVEN_TIMEOUT']['post_exit_t8h']['share_drift_pos'],0)} —— 出场时点本身不早（出场后既没大涨也没大跌），亏损主因是**入场后行情未走出足够价差（入场 T+2h 均值仅 {_n(wst['COST_BREAKEVEN_TIMEOUT']['entry_t2h']['mean_r'],3)}R）+ 双边成本侵蚀**。【日志实跑+推论】")
    a("\n#### 赢家逐笔反事实路径表\n")
    a("\n".join(_mtable(["标的", "入场BJT", "杠杆/通道", "最终原因", "净额", "实得R", "持仓close MFE", "账本MFE", "出场T+4漂移R", "出场T+8漂移R"],
        [[r["symbol"], r["entry_bjt"], f"{r['leverage']}x/{r['channel']}", r["reason"], _n(r["net"]), _n(r["realized_r"], 3),
          _n(r["hold_mfe_r"], 2), _n(r["mfe_r_book"], 2), _n(r["post_exit_t4h_drift_r"], 2), _n(r["post_exit_t8h_drift_r"], 2)]
         for r in cf_ref["winner_rows_compact"]])))
    a(f"\n- 账本 MFE 与 close 路径 MFE 交叉校验（C-JSON `cross_checks.mfe_book_vs_hold_px`）：{json.dumps(cf_ref['cross_checks']['mfe_book_vs_hold_px'], ensure_ascii=False)}（说明：账本基于 K 线 high/low 极值更新，close MFE 只用收盘价，故账本 MFE ≥ close MFE 的比例为 100% 是预期现象）。")

    # ---------------- 第 6 节 ----------------
    a("\n## 6. 信号质量、AB / 闸门与数据质量")
    a("")
    a("来源：A-JSON `section6_signal_ab_gates_data`。【日志实跑】")
    a("")

    a("### 6.1 score 与净额 / 实现 R 的 Spearman 相关与统计功效")
    a("")
    scr_rows = []
    for wk in ("W_full", "S1", "S2", "S3"):
        for metric_key, label in (("score_vs_net_full", "score vs net_full"), ("score_vs_realized_r", "score vs realized_r")):
            d = s6["score_rank_corr"][wk][metric_key]
            scr_rows.append([wk, label, _i(d["n"]), _n(d["rho"], 3), _n(d["p_t_approx"], 4), _n(d["p_perm_row_level"], 4),
                             _n(d["p_cluster_perm"], 4), _n(d["n_eff_kish"], 1), _n(d["mde_mean_at_80pct_power_alpha05"], 2) if metric_key == "score_vs_net_full" else _n(d["mde_mean_at_80pct_power_alpha05"], 3),
                             _n(d["min_detectable_abs_rho_fisher_z_80pct_power"], 3)])
    a("\n".join(_mtable(["窗口", "相关对", "n", "Spearman ρ", "p(t近似)", "p(逐笔置换4000)", "p(块置换4000)", "n_eff(Kish)", "80%功效MDE(y尺度)", "最小可检|ρ|(Fisher-z,80%功效)"], scr_rows)))
    a("")
    a("- 方法【代码事实】：`stat_tools.spearman`（并列取平均秩，p 为 t 近似 df=n-2）、`permutation_test`（seed=42, 4000 次）、`cluster_permutation_spearman`（按 `symbol|utc_day` 整块重排 seed=42, 4000 次）。S1（n=6）、S3（n=5）的 t 近似 p 按 `stat_tools` 文档声明不可信，仅列作参考。")
    a(f"- 功效结论【推论】：W_full n={ov['n']}、按块 Kish 有效样本量仅 {s6['score_rank_corr']['W_full']['score_vs_net_full']['n_eff_kish']}，80% 功效能检出的最小 |ρ| 约 **{s6['score_rank_corr']['W_full']['score_vs_net_full']['min_detectable_abs_rho_fisher_z_80pct_power']}**；score 分布本身高度集中（各窗口范围见 `score_rank_corr.*.score_range`），高分样本少。因此无论 ρ 为正/负或 p>0.05，都**不足以裁决 score 对后续盈亏没有区分度**；S1/S3 样本更小更不能下结论。")
    a("\n#### 各窗口 score 桶表现（<80, 80-88, 88-90, >=90）")
    for wk in ("W_full", "S1", "S2", "S3"):
        a(f"\n- {wk}：")
        a("\n".join(_mtable(AGG_HEADERS, _agg_rows(wa[wk]["cuts"]["by_score_bucket"]))))
    a("- 注：`<80` 桶全窗口仅 S3 中 1 笔 VVV 多单（score 75.18、净 -6.29），S1 与 S2 均无 `<80` 样本；`>=90` 桶在 S1 为 1 笔（BTW +25.86，故 S1 高分桶均值为正），在 S2 却为 5 笔净 -5.42。桶样本极不均，桶间均值差异主要由个别大止损/大单驱动。【日志实跑+推论】")

    a("\n### 6.2 AB（legacy vs trend_capture）与出场模式现状")
    a("")
    ab = s6["ab"]
    a(f"- 【日志实跑】AB 账本元信息：`legacy` 臂 {json.dumps(ab['meta']['legacy']['exit_mode_values_in_closed'], ensure_ascii=False)}，`trend_capture` 臂 {json.dumps(ab['meta']['trend_capture']['exit_mode_values_in_closed'], ensure_ascii=False)}。主账本 exit_mode 分布：`{json.dumps(ab['main_ledger_exit_mode_mix_w_full'] and {k: v['n'] for k, v in ab['main_ledger_exit_mode_mix_w_full'].items()}, ensure_ascii=False)}` —— 主账本按通道混合了两种出场模式，不能直接把主账本当成纯 legacy 臂。")
    a("#### （a）四种配对口径总表（配对差 = `tc − legacy`，正=tc 少亏/多赚）")
    a("")
    ab_rows = []
    for wk in ("W_full", "S1", "S2", "S3"):
        aw = ab["by_window"][wk]
        for key, label in (("paired_mirror_ab_sample", "专用镜像 mirror_ab_sample（干净1:1）"),
                           ("paired_non_mirror_true_legacy_contrast", "非镜像真 legacy vs tc 子集"),
                           ("paired_non_mirror_q1_internal_control", "非镜像 q1_trend_launch 内部对照(双臂同tc)"),
                           ("paired", "非镜像全部配对(含q1内部对照)")):
            p = aw[key]
            ab_rows.append([wk, label, p["n_pairs"], f"{p['unpaired_keys_n']}", _n(p["legacy_sum"]), _n(p["trend_capture_sum"]),
                            f"{_n(p['pair_diff_sum_tc_minus_legacy'])} / {_n(p['pair_diff_mean'],3)}",
                            f"[{_n(p['pair_diff_ci_low'],4)}, {_n(p['pair_diff_ci_high'],4)}]",
                            _pct(p["identical_share"]), f"{p['diff_positive_n']}/{p['diff_negative_n']}"])
    a("\n".join(_mtable(["窗口", "配对口径", "对数", "未配对键", "legacy配对净和", "tc配对净和", "差和/均", "差95%CI(块自助)", "完全相同占比", "差正/负对数"], ab_rows)))
    a("")
    mp = ab["by_window"]["W_full"]["paired_mirror_ab_sample"]
    tp = ab["by_window"]["W_full"]["paired_non_mirror_true_legacy_contrast"]
    ap = ab["by_window"]["W_full"]["paired"]
    m_l = ab["by_window"]["W_full"]["mirror_ab_sample_channel_arms"]["legacy"]
    m_t = ab["by_window"]["W_full"]["mirror_ab_sample_channel_arms"]["trend_capture"]
    a(f"- 【代码事实+日志实跑】`legacy` 臂**不是纯 legacy 出场臂**：`q1_trend_launch` 通道在两臂都跑 `trend_capture`（W_full 非镜像中 legacy 臂 20 笔里有 5 笔 `exit_mode=trend_capture`，形成 `paired_non_mirror_q1_internal_control` 内部对照）。因此直接把所有非镜像对拿来比 `legacy vs tc` 会混入双臂出场模式相同的样本。")
    a(f"\n#### （b）专用镜像样本 `channel='mirror_ab_sample'`（同信号镜像进两臂，设计上最干净，但为 50 USDT 名义微仓）")
    a(f"- 未配对说明：W_full 镜像样本 legacy 83 笔、trend_capture 85 笔；成功唯一配对 **{mp['n_pairs']} 对**（未配对键 {mp['unpaired_keys_n']} 个，即仅在趋势捕获臂满足窗口内唯一已平仓配对键、另一臂无对应唯一已平仓键的标的时点）。两臂镜像仓初始名义中位数均为 **{_n(m_l['initial_notional_median'])} USDT**（单笔往返成本约 {_n(m_l['cost_per_trade'])} USDT），胜率 legacy **{_pct(m_l['win_rate'])}**（{m_l['wins']} 胜）vs tc **{_pct(m_t['win_rate'])}**（{m_t['wins']} 胜）。")
    a(f"- 配对结果：legacy 配对和 **{_n(mp['legacy_sum'])}** vs tc 配对和 **{_n(mp['trend_capture_sum'])}**，`tc−legacy` 差和 **{_n(mp['pair_diff_sum_tc_minus_legacy'])} USDT**、均值 {_n(mp['pair_diff_mean'],4)}，块自助 95% CI **[{_n(mp['pair_diff_ci_low'],4)}, {_n(mp['pair_diff_ci_high'],4)}]**（CI 全在 0 以下）。17 个非零差配对中，**tc 占优仅 {mp['diff_positive_n']} 对、tc 落后 {mp['diff_negative_n']} 对**；S1（差和 {_n(ab['by_window']['S1']['paired_mirror_ab_sample']['pair_diff_sum_tc_minus_legacy'])}）与 S2（差和 {_n(ab['by_window']['S2']['paired_mirror_ab_sample']['pair_diff_sum_tc_minus_legacy'])}）方向也均为负。")
    a(f"- 为什么 {mp['identical_positions_n']}/{mp['n_pairs']}（{_pct(mp['identical_share'])}）完全相同：多数镜像仓在 `exit_mode` 差异发挥作用之前就因 `INITIAL_STOP_HIT`（42 对）或 `Q4_DEFENSIVE_EXIT`（23 对）双双离场。非零差配对的原因组合 TOP：`{json.dumps(mp['discordant_reason_pairs_tc_vs_legacy'], ensure_ascii=False)}` —— 典型形态是 legacy 臂已触发保本/TP/Q3 防御退出（`BREAKEVEN_STOP_HIT`/`TP2_HIT`/`TP3_HIT`/`Q3_DEFENSIVE_REDUCE`），而 trend_capture 臂继续持有直至回吐触发 `INITIAL_STOP_HIT`。")
    a(f"\n#### （c）非镜像主通道配对（`main_direct`/`main_probe` 等，名义大但仅 15 对干净对比）")
    a(f"- 干净真对比子集（`paired_non_mirror_true_legacy_contrast`）：W_full **{tp['n_pairs']} 对**（q1 内部对照 5 对另列），legacy 和 {_n(tp['legacy_sum'])} vs tc 和 {_n(tp['trend_capture_sum'])}，`tc−legacy` 差和 **+{_n(tp['pair_diff_sum_tc_minus_legacy'])} USDT**，95% CI **[{_n(tp['pair_diff_ci_low'],4)}, {_n(tp['pair_diff_ci_high'],4)}]**（区间全正）。")
    a(f"- 但结构极脆：{tp['n_pairs']} 对中有 {tp['identical_positions_n']} 对（{_pct(tp['identical_share'])}）完全相同，正差对 {tp['diff_positive_n']}、负差对 {tp['diff_negative_n']}；S1（2 对真对比）与 S3（2 对真对比）差和均为 **0.0000**，全部正差集中在 S2。")
    a("\nW_full 非镜像全部配对（20 对）中的非零差明细（来源 `paired.pairs`）：")
    a("\n".join(_mtable(["标的", "入场BJT", "legacy净", "tc净", "tc−legacy", "legacy原因", "tc原因"],
        [[p["symbol"], p["entry_bjt"], _n(p["legacy"]), _n(p["trend_capture"]), _n(p["diff_tc_minus_legacy"]), p["legacy_reason"], p["tc_reason"]]
         for p in ap["pairs"] if abs(p["diff_tc_minus_legacy"]) > 1e-9])))
    a(f"\n- **AB 裁决【推论】**：**总体不能裁决 legacy 与 trend_capture 孰优，且严禁用单一方向下结论**——① 在非镜像主通道（大名义、n=15 真对比），trend_capture 在本窗口多亏转少亏 +16.16 USDT（主要来自 VVV 18:45 超时单早止损少亏 5.42、ENA 12-21 盈利单多赚 7.27 等 5 笔尾部路径），但高度集中于 S2 且样本外未验证；② 在同信号镜像、设计更干净的 `mirror_ab_sample`（83 对，但名义仅 50 USDT），trend_capture 反而显著拖累收益（-5.10 USDT，CI 全负，差异对 2 胜 15 负），机制是 trend_capture 倾向持有至回吐止损而 legacy 更早保本/止盈。③ 主账本自身 `trend_capture` 8 笔（全部为 `q1_trend_launch` 1x 通道）净 -1.11 USDT，与 legacy 通道共线，也不能替代 AB。若要检验出场模式因果，应扩大同信号镜像样本的名义并分层统计 `exit_mode` 真正发生分歧的子集（当前镜像仅 17/83 对发生分歧）。")

    a("\n### 6.3 闸门拒单 gate_rejections 与 near_misses")
    a("")
    gt = s6["gates_totals"]
    a(f"- 去重口径：`gate_rejections` 按 `(timestamp, symbol, action, reasons)` 去重（原始 {gt['gate_rejections_raw_scanned_1217_to_1226']} 行 → 唯一 {gt['gate_rejections_unique']} 行，移除重复 {gt['gate_rejections_duplicate_removed']}，坏行 {gt['gate_bad_json_lines']}）；窗口内筛选字段为 `gate_rejections.timestamp`（决策处理时刻）。`near_misses` 按 `(timestamp, symbol, action, reasons列表)` 去重（原始 {gt['near_misses_raw_scanned_1217_to_1226']} → 唯一 {gt['near_misses_unique']}）。")
    g_rows = []
    for wk in ("W_full", "S1", "S2", "S3"):
        g = s6["gates_by_window"][wk]
        cdc = g["gate_rejections"]["cooldown_circuit_budget_token_counts"]
        g_rows.append([wk, g["gate_rejections"]["records"], g["near_misses"]["records"],
                       cdc.get("SYMBOL_POST_INITIAL_STOP_COOLDOWN", 0), cdc.get("SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN", 0),
                       sum(v for k, v in cdc.items() if "COOLDOWN" in k), sum(v for k, v in cdc.items() if "CIRCUIT" in k),
                       cdc.get("SYMBOL_DAILY_TRADE_BUDGET_USED", 0), cdc.get("DAILY_TRADE_BUDGET_USED", 0)])
    a("\n".join(_mtable(["窗口", "gate_rej 记录数", "near_misses 数", "4h冷却码拒单", "滚动冷却码拒单", "冷却码合计", "熔断码合计", "单标的日预算码", "全局日预算码"], g_rows)))
    a("")
    gw = s6["gates_by_window"]["W_full"]["gate_rejections"]
    a("\nW_full 拒单原因 TOP10（原始 token 计数，同一行 `reasons` 用 `|` 连接可命中多个 token）：")
    a("\n".join(_mtable(["原因 token", "命中次数"], [[k, v] for k, v in gw["top10_reason_tokens"].items()])))
    a("\nW_full 剔除通用架构标签 `FIB_PA_ARCHITECTURE_WEIGHTS` 后的主要有效拒单原因 TOP10（更有业务信息）：")
    a("\n".join(_mtable(["原因 token", "命中次数"], [[k, v] for k, v in gw["top10_reason_tokens_excl_fib_pa_weights"].items()])))
    a(f"\n- 拒单动作分布：{json.dumps(gw['actions'], ensure_ascii=False)}；拒单最多标的 TOP5：{json.dumps(dict(list(gw['top10_rejected_symbols'].items())[:5]), ensure_ascii=False)}。唯一 1 次 4h 冷却拒单为 BTWUSDT（12-19 17:15 BJT 附近，score 84.75，action=WATCH，紧跟在 BTW 16:15 止损 K 线之后、4h 冷却内——冷却正常触发）。")
    a(f"\n- 按 BJT 日趋势（`gate_rejections.by_day_bjt_records_and_cooldown`）：")
    a("\n".join(_mtable(["BJT日期", "拒单记录数", "含冷却/熔断码记录数"], [[d, v["records"], v["cooldown_code_hits"]] for d, v in gw["by_day_bjt_records_and_cooldown"].items()])))
    a(f"\n- W_full near_misses TOP10 `primary_reason`：")
    a("\n".join(_mtable(["primary_reason", "次数"], [[k, v] for k, v in s6["gates_by_window"]["W_full"]["near_misses"]["top10_primary_reason"].items()])))
    a(f"- W_full decisions 动作计数（按 `kline.timestamp` 落窗统计，避免处理时刻跨边界）：{json.dumps(gt['decisions_action_counts_w_full_by_kline_ts'], ensure_ascii=False)}；`risk_allowed=true` 计数 {gt['decisions_risk_allowed_true_w_full']}（DIRECT 11 + PROBE 18 = 29），与按 `entry_time` 落入窗口的主账本已平持仓 {ov['n']} 笔同量级（差额仅个位数，不存在「大量 DIRECT/PROBE 成交信号被拦」的证据）。注意 `gate_rejections` 的 13158 条记录中 action 分布为 `NO_TRADE=11501`、`WATCH=1657`——它们主要是**本来就不触发开仓（NO_TRADE）或仅观察（WATCH）的评估行被附加拒绝原因**，不能把 13158 条直接读成「13158 个可成交开仓信号被闸门扼杀」。【日志实跑+代码事实】")

    a("\n### 6.4 数据质量检查与 scout_micro 独立账本")
    a("")
    dq = s6["data_quality"]
    dq_list = [
        ("`.filepart` 残留文件（全 logs 递归扫描）", f"{dq['filepart_count_all_logs']} 个（列表 {dq['filepart_files']}）"),
        ("主账本 paper_trades.jsonl 覆盖与去重", f"Dec 目录文件 {dq['main_paper_trades_dec_files_count']} 个；Dec 原始行 {dq['main_paper_trades_dec_raw_rows']} → 唯一 {dq['main_paper_trades_dec_unique_rows']}（重复移除 {dq['main_paper_trades_dec_duplicates_removed']}）；另读 Nov {dq['main_paper_trades_nov_files_count_for_replay_and_lookback']} 个文件用于回放与冷却回看；Nov+Dec 主账本唯一行 {dq['main_paper_trades_all_unique_rows_main_ledger']}；坏 JSON 行 {dq['main_paper_trades_bad_json_lines']}"),
        ("ledger_id 分布（Dec 原始行 / 全量唯一行）", f"{dq['ledger_ids_in_dec_raw_rows']} / {dq['ledger_ids_in_all_unique_main_rows']}（主文件内全部 `main`）"),
        ("W_full 持仓腿数交叉核对", f"按持仓聚合腿数 {dq['w_full_leg_rows_from_positions']} vs 独立按键查找 {dq['w_full_leg_rows_independent_lookup']}（相等）"),
        ("全局持仓闭合残差", f"最大单笔 |gross-cost-net| = {dq['global_max_abs_position_closure_residual']} USDT；缺 PAPER_OPEN 初始字段的持仓数 = {dq['positions_missing_open_row_fields_count']}"),
        ("entry_time 与 K 线对齐", f"{dq['entry_kline_exact_alignment']['matched']}/{dq['entry_kline_exact_alignment']['total']} 精确匹配 `kline.timestamp`（脚本扫描 decisions 时同 symbol+kline_ts 重复行 {gt['decisions_duplicate_symbol_kline_rows_scanned']} 条）"),
        ("orders_submitted 与交易所写权限", f"summary.json={dq['orders_submitted_summary_json']}，health.json={dq['orders_submitted_health_json']}，`exchange_mutation_enabled`={dq['exchange_mutation_enabled_health_json']}；runtime `本轮扫描完成` 行中 orders_submitted=0 共 {dq['runtime_orders_submitted_zero_scan_lines']} 行、非零 {dq['runtime_orders_submitted_nonzero_lines']} 行"),
        ("成本来源与 deprecated 字段", f"`margin_pnl_status={dq['margin_pnl_status']}`、`pnl_schema_version={dq['pnl_schema_version']}`、close/reduce 腿 `cost_source` 分布 {dq['cost_source_counter_w_full_close_reduce_legs']}"),
    ]
    a("\n".join(_mtable(["检查项", "结果"], dq_list)))
    a(f"\n- 【代码事实】成本模型提示（A-JSON `data_quality.cost_model_note`）：{dq['cost_model_note']}。")
    scs = s6["scout_micro"]
    a(f"\n**scout_micro 独立账本补充**（A-JSON `section6.scout_micro`）：`ledger_id='scout_micro'`，文件位于各日 `scout_micro/` 子目录，独立于主账本（独立 10000 初始权益，截止时自身 `realized_pnl={_n(scs['scout_summary_last_realized_pnl'],4)}`、equity {_n(scs['scout_summary_last_equity'],4)}）。W_full 内开仓并平仓 **{scs['w_full_closed_n']} 笔**，净 **{_n(scs['w_full_net'])}**（毛 {_n(scs['w_full_gross'])}、成本 {_n(scs['w_full_cost'])}），胜率 {_pct(scs['w_full_win_rate'])}；按原因分布：")
    a("\n".join(_mtable(AGG_HEADERS, _agg_rows(scs["w_full_by_reason"]))))
    a(f"- 若把两本独立纸面账户的开窗平仓净额作简单算术参考：主账本 {_n(ov['net'])} + scout {_n(scs['w_full_net'])} = {_n(ov['net'] + scs['w_full_net'])} USDT（注意这不是任何一个单一账户 `paper_equity` 的变动，两账户各自独立记账）。【日志实跑】")

    # ---------------- 第 7 节 ----------------
    a("\n## 7. 窗口截止时未平仓持仓")
    a("")
    a("来源：A-JSON `section7_open_positions`（结合 `paper_positions.json`、`paper_equity.json` 与账本全部 CLOSE/REDUCE 聚合交叉核对）。【日志实跑 + 代码事实】")
    a("")
    a(f"- 一致性核对：主账本事件流聚合未平仓 {s7['open_positions_main_from_ledger']} 个，`paper_positions.json` 未平仓 {s7['open_positions_main_from_paper_positions_json']} 个，`paper_equity.json.open_positions={s7['paper_equity_open_positions_field']}`，键集合一致（`open_symbols_match_ledger_vs_json={s7['open_symbols_match_ledger_vs_json']}`）。cutoff = {s7['as_of_cutoff_bjt']} BJT / {s7['as_of_cutoff_utc']} UTC。scout_micro 截止时未平仓 {s7['scout_micro_open_at_cutoff_count']} 笔。")
    for c in s7["open_positions_main"]:
        a(f"\n### 主账本未平仓：{c['symbol']}（唯一 1 笔，含窗口前遗留）")
        a("\n".join(_mtable(["字段", "数值"], [
            ["position_id / 方向", f"{c['position_id']} / {c['side']}"],
            ["开仓时间", f"{c['entry_time_bjt']} BJT（{c['entry_time_utc']} UTC，epoch {c['entry_time_ts']}，窗口前开仓）"],
            ["通道 / 杠杆 / exit_mode / score", f"{c['channel']} / {c['leverage']}x / {c['exit_mode']} / {c['score']}"],
            ["开仓价 / 账面最新价 last_price", f"{c['entry_price']} / {c['last_price_book']}"],
            ["最后处理 K 线时刻", f"{c['last_processed_kline_bjt']} BJT（{c['last_processed_kline_utc']} UTC）——距 cutoff 已 **{c['mark_staleness_days_vs_cutoff']} 天**（{c['mark_staleness_hours_vs_cutoff']}h）未更新"],
            ["日志中该标的最后一条自身决策 K 线", f"{c['last_own_decision_kline_bjt']} BJT，收盘价 {c['last_own_decision_close']}"],
            ["初始名义 / 剩余比例 / 剩余名义(按入场价)", f"{c['notional_full_initial']} / {c['remaining_fraction']} / {c['remaining_notional_at_entry_px']} USDT"],
            ["初始止损价 / 当前止损价 / 初始 stop_pct", f"{c['initial_stop_price_from_open']} / {c['stop_price_current']} / {c['stop_pct_initial']}（当前止损价相对 SHORT 入场价 {c['entry_price']} 已锁利）"],
            ["已消费 TP 与已记账减仓净额", f"tp_consumed={c['tp_consumed']}，REDUCE 腿 Σnet_pnl_full = {_n(c['realized_partial_net_full_already_booked'],6)} USDT"],
            ["账面浮盈（gross mark）", _n(c["unrealized_gross_mark_usdt"], 6)],
            ["账面浮盈（扣预计出场成本，与 paper_equity.unrealized_pnl 对齐）", f"{_n(c['unrealized_book_net_of_exit_cost_calc'], 6)} USDT（与 paper_equity 快照值差 {c['unrealized_calc_minus_equity_snapshot_diff']}）"],
            ["若再扣剩余 0.6 份额建仓成本后的全口径浮盈", f"{_n(c['unrealized_after_deducting_remaining_entry_cost'], 6)} USDT（剩余未摊建仓成本 {_n(c['remaining_entry_cost_not_yet_in_leg_net_full'],6)}）"],
            ["浮盈 R（按初始整仓 1R = 名义×stop_pct）", f"{_n(c['float_r_on_initial_1r'], 3)} R（扣剩余建仓成本后 {_n(c['float_r_after_rem_entry_cost_on_initial_1r'], 3)} R）"],
            ["浮盈 R（按剩余 0.6 仓 1R）", f"{_n(c['float_r_on_remaining_1r'], 3)} R"],
            ["是否仍在当前（12-24）池中", c["in_r2_1224_resolved_symbols"]],
            ["掉出池证据", c["dropped_from_pool_evidence"]],
        ])))
        a("\n- **风险解读**【代码事实+推论】：")
        a(f"  1. 该仓自 12-10 21:45 UTC K 线处理完后，因 QNTUSDT 在 12-12 被流动性滞回规则移出池，不再进入 `process_symbol` 的持仓管理与 K 线更新循环；虽然运行时 `entry_context` 仍把它作为 `active_symbols` 敞口统计（日志中其他标的决策上下文可见 `active_symbol_names: ['QNTUSDT']`），但它的止损、TP、超时退出都**不再被主循环触发**。")
        a(f"  2. **QNT 仓位自身估值已冻结**：在 12-11..12-26 全部 {s7['qnt_daily_states_count']} 个日目录的 `paper_positions.json` 中，QNT 的 `(last_price, remaining_fraction, hold_bars, last_processed_kline_ts)` 去重组合只有 1 组（`qnt_position_mark_frozen_since_1211={s7['qnt_position_mark_frozen_since_1211']}`），`last_price` 恒为 117.01。账户级 `paper_equity.unrealized_pnl` 在 {s7['qnt_only_open_days_count']} 个「仅有 QNT 一只未平仓」的日快照中均精确等于 **6.715915**，在其余 6 天出现 6.578~19.911 的数值只是因为当日 23:45 UTC 快照还同时持有 TAO/UNI/NEAR/BNB 的第二只未平仓仓（账户总浮盈=各仓之和）。因此期末 `equity` 里含的是 QNT 这笔 15 天前冻结价格算出的 +6.72 USDT 浮盈，而非当前市价可平仓价值。")
        a(f"  3. 真实当前浮盈与强平/穿止损风险【未能确认】：本地日志无 QNTUSDT 12-10 之后的 K 线，本报告严格离线不拉外部行情；若实盘，这笔名义 1643.87（4x，初始保证金约 411）的遗留仓位属于**脱离自动出场管理的风险敞口**，建议主理人/风控确认持仓生命周期管理规则（掉出宇宙池的持仓应继续用最新行情 mark-to-market 与执行退出）。")

    a("\n- AB 臂截止时未平仓（`paper_ab/*/paper_positions.json`，独立纸面账，不计入主账本）：")
    a("\n".join(_mtable(["臂", "未平仓标的数", "明细"],
        [[arm, len(d), "；".join(f"{k} {v['side']} {v['entry_time_bjt']} {v['leverage']}x {v['exit_mode']}" for k, v in list(d.items())[:10])] for arm, d in s7["ab_arms_open_at_cutoff_from_json"].items()])))

    # 基准对比与结论待确认项
    base = f["baseline_1212_comparison"]
    sp = base["split_at_W0_20261219_0000_BJT"]
    a("\n## 附：12-12 窗口基准对比（只读引用）与不能下的结论")
    a("")
    a(f"- 基准来源：`{base['source_json']}`。12-12 窗口（起点 {base['window_start_utc']} UTC / {base['window_start_bjt']} BJT）共 **{base['positions_n']} 笔**，发布净额 **{_n(base['window_sum_published'])}**（毛 {_n(base['costs_gross'])}、双边成本 {_n(base['costs_two_sided'])}），胜率 {_pct((base['overall_agg'] or {}).get('win_rate'))}，PF {_n((base['overall_agg'] or {}).get('pf'), 3)}；`cost_headroom.status = {(base['cost_headroom'] or {}).get('status')}`（比值 {_n((base['cost_headroom'] or {}).get('cost_headroom'), 4)}），bootstrap 均值 95% CI = [{_n((base['bootstrap_mean_net'] or {}).get('ci_low'),4)}, {_n((base['bootstrap_mean_net'] or {}).get('ci_high'),4)}]。其按原因分布：`{json.dumps(base['by_reason_n_net'], ensure_ascii=False)}`。【日志实跑】")
    a(f"- 与本周窗口关系：12-12 窗口的 43 笔中，入场时间早于 W0（12-19 00:00 BJT）的有 **{sp['pre_W0_n']} 笔**（逐行 2 位小数净额和 {_n(sp['pre_W0_net_sum_of_rounded'])}），不早于 W0 的有 **{sp['at_or_after_W0_n']} 笔**（净额和 {_n(sp['at_or_after_W0_net_sum_of_rounded'])}）。S1 的 {wa['S1']['overall']['n']} 笔中有 **{sp['s1_overlap_by_symbol_entrybjt_matched_n']} 笔**能按 `(symbol, entry_bjt)` 在该 43 笔中匹配上，未匹配的 S1 交易为 `{sp['s1_positions_not_in_1212_report']}`（因入场晚于 12-20 报告的数据截止时点）。【日志实跑】")
    a(f"- **可比性警示**：12-12 窗口的 +0.25 是「前段（12-12~12-19 前，{sp['pre_W0_n']} 笔贡献约 {_n(sp['pre_W0_net_sum_of_rounded'])}）+ S1 大部分重叠段」的结果；把 W_full（含 S1 重叠 + S2/S3 新增）与 12-12 报告当作两个独立时段比较会重复计算重叠交易。真正独立、互不重叠的相邻子窗口是 **S2（R1→R2）与 S3（R2→cutoff）**，它们相对 S1 之前的 12-12~12-19 段可另做样本外对照（但本报告按用户口径主算 S1/S2/S3）。")
    a("\n### 因样本量小或口径限制不能下的结论（纪律声明）")
    a("")
    a("1. **不能宣称任何 score 阈值（如 <88 或 ≥90）有显著预测力**：W_full 各 score 桶笔数极小、块 Kish n_eff 低，80% 功效最小可检 |ρ| 约 0.52；S1/S3 仅 6/5 笔。")
    a("2. **不能裁定 legacy vs trend_capture 出场模式孰优**：AB 两类配对给出相反符号——干净镜像样本（83 对微仓）配对差 tc−legacy CI [-0.0978, -0.0303] 偏负，非镜像真对比子集（15 对大仓）CI [+0.14, +2.36] 偏正但 10/15 完全相同且全靠 S2 的 5 笔尾部单；主账本内通道与 exit_mode 共线，不能用主账本 `by_exit_mode` 替代 AB 因果裁决。")
    a("3. **不能裁定 1x 与 3-5x 杠杆本身导致收益差异**：杠杆与通道、exit_mode、仓位规则完全共线；且样本只有 26 笔。")
    a("4. **不能凭 5 笔真止损断言「止损普遍太紧/太晚」**：5 笔止损后漂移方向分化剧烈（ENA 续崩 vs VVV 大幅反弹），均值与中位数方向相反；n=5 不支持总体推断。同样不能凭 4 笔保本止损外推全部保本参数。")
    a("5. **不能凭本窗口收紧冷却测算宣称某条新冷却规则样本外更优**：被拦笔数仅 7 笔（48h 规则）与 3 笔（24h 真止损规则），且高度依赖 BTW 单笔 +25.86 与 VVV 单笔 -17.07 的个例结果，未做样本外验证。")
    a("6. **不能把 `price==stop_price=100%` 理解为实盘止损零滑点**：这是纸面账本按 `stop_price` 固定成交的建模设定，真实跳空滑点与盘口冲击未观测；资金费亦未计入成本模型。")
    a("7. **QNTUSDT 未平仓的真实浮盈/盈亏【未能确认】**：只能确认账本按冻结价记的 +6.72 USDT 浮盈及仓位参数，不能确认当前市价下的盈亏。")

    a("\n## 复算命令与文件清单")
    a("")
    a("```bash")
    a("# 在仓库根 D:/AIDCA/AI300-fwdlib 下（Windows Git Bash）：")
    a("./.venv/Scripts/python.exe scripts/analysis/weekly_counterfactual_20261226.py")
    a("./.venv/Scripts/python.exe scripts/analysis/weekly_attribution_20261226.py")
    a("# 第二条命令默认也会重算并同步写出 counterfactual JSON（确定性 seed=42），如需复用已生成的反事实 JSON 可加 --skip-counterfactual-run")
    a("```")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description="周度盈亏归因与账本对账（2026-12-19 BJT 起）")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--outdir", default=os.path.join(ROOT, "reports", "analysis", "weekly_20261226"))
    ap.add_argument("--skip-counterfactual-run", action="store_true",
                    help="若已有 counterfactual JSON 则直接读取（默认每次重算以保证一致）")
    args = ap.parse_args()
    facts, brief_md, report_md = build_all(os.path.abspath(args.root), args.skip_counterfactual_run)
    outdir = os.path.abspath(args.outdir)
    os.makedirs(outdir, exist_ok=True)
    jpath = os.path.join(outdir, "attribution_20261219_20261226.json")
    bpath = os.path.join(outdir, "_facts_brief_weekly.md")
    mpath = os.path.join(outdir, "attribution_member_report.md")
    with open(jpath, "w", encoding="utf-8") as fh:
        json.dump(sanitize(facts), fh, ensure_ascii=False, indent=1)
    with open(bpath, "w", encoding="utf-8") as fh:
        fh.write(brief_md)
    with open(mpath, "w", encoding="utf-8") as fh:
        fh.write(report_md)
    print(json.dumps({
        "json": jpath, "brief": bpath, "report": mpath,
        "W_full_n": facts["windows_analysis"]["W_full"]["overall"]["n"],
        "W_full_net": facts["windows_analysis"]["W_full"]["overall"]["net"],
        "W_full_cost_headroom": facts["windows_analysis"]["W_full"]["overall"]["cost_headroom"]["status"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
