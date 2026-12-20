#!/usr/bin/env python
"""重启后交易归因（2026-12-12 11:03:22 UTC 起，即"12-12 窗口"）。

口径要点（沿用 2026-12-05 / 2026-12-12 同类脚本，保证可比）：
- 账本真值按【持仓（ledger_id + position_id）】聚合：
  Σ net_pnl_full(PAPER_CLOSE) + Σ net_pnl_full(PAPER_REDUCE)。
  只看 CLOSE 行会失真——盈利单先 TP1/TP2 部分减仓，收益记在 REDUCE 行。
- margin_pnl 为 deprecated（杠杆双计），不参与任何结论。
- 窗口内仅有一次 process_start（2026-12-12 11:03:22 UTC）；12-10 的宇宙重采样发生在
  本次重启之前，窗口内不存在"重启后重采样"分群，cohort 不再按 RESAMPLE_TS 切分。
- 只读 logs/，不修改任何运行时状态。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import json
import math
import os
import random
import statistics as st

try:  # 直接 `python scripts/analysis/restart_attribution_20261220.py`
    from stat_tools import block_bootstrap
    from cost_headroom import classify_cost_headroom
except ImportError:  # 作为包导入
    from scripts.analysis.stat_tools import block_bootstrap
    from scripts.analysis.cost_headroom import classify_cost_headroom

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG_DIRS = [d for d in sorted(glob.glob(os.path.join(ROOT, "logs", "2026-12", "2026-12-*")))
            if os.path.basename(d) >= "2026-12-12"]
RESTART_TS = 1797073402  # 2026-12-12 11:03:22 UTC（process_start 实跑）
COHORT_SPLIT_TS = None   # 窗口内无第二次 process_start / 宇宙重采样（已 grep 核实）
UTC = dt.timezone.utc
BJT = dt.timezone(dt.timedelta(hours=8))


def load_jsonl(path):
    out = []
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8", errors="ignore"):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def load_days(rel):
    out = []
    for d in LOG_DIRS:
        out.extend(load_jsonl(os.path.join(d, rel)))
    return out


def dedupe(rows, keyfn):
    seen = set()
    out = []
    for r in rows:
        k = keyfn(r)
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


def trade_key(r):
    return (r.get("ledger_id"), r.get("position_id"), r.get("event"),
            r.get("recorded_at"), r.get("fraction"), r.get("reason"))


def f(x, nd=2):
    return None if x is None else round(x, nd)


def dist(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {}
    s = sorted(xs)
    return {"n": len(s), "mean": f(st.mean(s)), "median": f(st.median(s)),
            "p10": f(s[int(0.10 * (len(s) - 1))]), "p90": f(s[int(0.90 * (len(s) - 1))]),
            "min": f(s[0]), "max": f(s[-1])}


def spearman(x, y):
    """纯 python Spearman + 置换 p 值（无 scipy 依赖）。"""
    pairs = [(a, b) for a, b in zip(x, y) if a is not None and b is not None]
    n = len(pairs)
    if n < 5:
        return {"n": n, "rho": None, "p_perm": None}

    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    def corr(a, b):
        ma, mb = st.mean(a), st.mean(b)
        num = sum((p - ma) * (q - mb) for p, q in zip(a, b))
        da = sum((p - ma) ** 2 for p in a) ** 0.5
        db = sum((q - mb) ** 2 for q in b) ** 0.5
        return 0.0 if da == 0 or db == 0 else num / (da * db)

    ra = ranks([p[0] for p in pairs])
    rb = ranks([p[1] for p in pairs])
    obs = corr(ra, rb)
    rnd = random.Random(20261220)
    hits = 0
    trials = 4000
    for _ in range(trials):
        sh = rb[:]
        rnd.shuffle(sh)
        if abs(corr(ra, sh)) >= abs(obs):
            hits += 1
    return {"n": n, "rho": f(obs, 3), "p_perm": f((hits + 1) / (trials + 1), 4)}


def build_positions(trades):
    """按 (ledger_id, position_id) 聚合持仓。"""
    pos = collections.OrderedDict()
    for t in trades:
        pid = t.get("position_id")
        if not pid:
            continue
        key = (t.get("ledger_id") or "main", pid)
        p = pos.setdefault(key, {
            "position_id": pid, "symbol": t.get("symbol"), "side": t.get("side"),
            "quadrant": t.get("source_quadrant"), "channel": t.get("entry_channel"),
            "entry_time": t.get("entry_time"), "entry_price": t.get("entry_price"),
            "notional": None, "leverage": t.get("leverage"), "score": t.get("score"),
            "stop_pct": t.get("stop_pct"), "exit_mode": t.get("exit_mode"),
            "net_full": 0.0, "gross": 0.0, "fees": 0.0, "mfe_r": None,
            "partial_reduces": 0, "partial_pnl": 0.0, "legs": [],
            "final_reason": None, "final_ts": None, "closed": False,
            "experiment_id": t.get("experiment_id"), "ledger_id": t.get("ledger_id"),
        })
        if t.get("notional"):
            p["notional"] = max(p["notional"] or 0, t["notional"])
        if t.get("score") is not None:
            p["score"] = t["score"]
        if t.get("max_favorable_r_observed") is not None:
            p["mfe_r"] = max(p["mfe_r"] or 0, t["max_favorable_r_observed"])
        ev = t.get("event")
        if ev in ("PAPER_CLOSE", "PAPER_REDUCE"):
            v = t.get("net_pnl_full") or 0
            p["net_full"] += v
            p["gross"] += t.get("gross_pnl") or 0
            p["fees"] += (t.get("fee") or 0) + (t.get("slippage") or 0) + (t.get("entry_cost") or 0)
            p["legs"].append({"ev": ev, "pnl": f(v), "reason": t.get("reason"),
                              "frac": t.get("fraction"), "ts": t.get("recorded_at")})
            if ev == "PAPER_REDUCE":
                p["partial_reduces"] += 1
                p["partial_pnl"] += v
            else:
                p["closed"] = True
                p["final_reason"] = t.get("reason")
                p["final_ts"] = t.get("recorded_at")
    for p in pos.values():
        if p["final_ts"] and p["entry_time"]:
            p["hold_h"] = f((p["final_ts"] - p["entry_time"]) / 3600.0)
            risk = (p["notional"] or 0) * (p["stop_pct"] or 0)
            p["realized_r"] = f(p["net_full"] / risk, 3) if risk > 0 else None
        else:
            p["hold_h"] = None
            p["realized_r"] = None
        p["entry_bjt"] = (dt.datetime.fromtimestamp(p["entry_time"], BJT).strftime("%m-%d %H:%M")
                          if p["entry_time"] else None)
        p["exit_bjt"] = (dt.datetime.fromtimestamp(p["final_ts"], BJT).strftime("%m-%d %H:%M")
                         if p["final_ts"] else None)
        p["entry_utc_day"] = (dt.datetime.fromtimestamp(p["entry_time"], UTC).strftime("%Y-%m-%d")
                              if p["entry_time"] else None)
        if p["entry_time"] is None:
            p["cohort"] = None
        elif COHORT_SPLIT_TS is None:
            p["cohort"] = "no_midwindow_resample"
        else:
            p["cohort"] = "post_resample" if p["entry_time"] >= COHORT_SPLIT_TS else "pre_resample"
        p["hour_bjt"] = (dt.datetime.fromtimestamp(p["entry_time"], BJT).strftime("%H")
                         if p["entry_time"] else None)
        # 成本闭合：gross - cost - net == 0
        p["closure_residual"] = p["gross"] - p["fees"] - p["net_full"]
    return list(pos.values())


def agg(rows, key=None):
    def one(g):
        pn = [r["net_full"] for r in g]
        w = [x for x in pn if x > 0]
        gl = -sum(x for x in pn if x <= 0)
        return {"n": len(pn), "sum": f(sum(pn)), "avg": f(sum(pn) / len(pn)),
                "win_rate": f(len(w) / len(pn), 4),
                "pf": f(sum(w) / gl, 3) if gl > 0 else None,
                "avg_win": f(st.mean(w)) if w else None,
                "avg_loss": f(st.mean([x for x in pn if x <= 0])) if len(pn) > len(w) else None}
    if key is None:
        return one(rows)
    groups = collections.defaultdict(list)
    for r in rows:
        groups[str(r.get(key))].append(r)
    return dict(sorted({k: one(g) for k, g in groups.items()}.items(), key=lambda kv: kv[1]["sum"]))


def bucket_score(s):
    if s is None:
        return "NA"
    for lo, hi, name in ((0, 50, "<50"), (50, 60, "50-60"), (60, 70, "60-70"),
                         (70, 80, "70-80"), (80, 90, "80-90"), (90, 101, ">=90")):
        if lo <= s < hi:
            return name
    return "NA"


def snapshot(day):
    out = {}
    for name in ("paper_equity.json", "paper_summary.json"):
        p = os.path.join(ROOT, "logs", "2026-12", day, name)
        if os.path.exists(p) and os.path.getsize(p) > 10:
            try:
                s = json.load(open(p, encoding="utf-8"))
            except Exception:
                continue
            out[name.split(".")[0]] = {
                k: s.get(k) for k in ("timestamp", "updated_at", "equity", "realized_pnl",
                                      "unrealized_pnl", "open_positions", "max_drawdown",
                                      "win_rate")
            }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "reports", "analysis", "restart_attribution_20261220.json"))
    ap.add_argument("--brief", default=os.path.join(ROOT, "reports", "analysis", "_facts_brief_20261220.md"))
    args = ap.parse_args()
    facts = {}

    # ---------- 窗口 ----------
    starts = []
    for d in LOG_DIRS:
        for p in glob.glob(os.path.join(d, "runtime.out.*.log")):
            for line in open(p, encoding="utf-8", errors="ignore"):
                if "process_start" in line:
                    starts.append({"day": os.path.basename(d), "file": os.path.basename(p),
                                   "line": line.strip()[:220]})
    eq = [json.load(open(p, encoding="utf-8")) for p in
          (os.path.join(d, "paper_equity.json") for d in LOG_DIRS)
          if os.path.exists(p) and os.path.getsize(p) > 10]
    eq = sorted(dedupe(eq, lambda r: r.get("updated_at")), key=lambda r: r.get("timestamp") or 0)
    fileparts = []
    for d in LOG_DIRS:
        for p in glob.glob(os.path.join(d, "*.filepart")) + glob.glob(os.path.join(d, "**", "*.filepart"), recursive=True):
            fileparts.append(os.path.relpath(p, ROOT).replace("\\", "/"))
    facts["window"] = {
        "restart_utc": dt.datetime.fromtimestamp(RESTART_TS, UTC).strftime("%Y-%m-%d %H:%M:%S"),
        "restart_bjt": dt.datetime.fromtimestamp(RESTART_TS, BJT).strftime("%Y-%m-%d %H:%M:%S"),
        "process_start_events": starts,
        "mid_window_process_start_count": sum(
            1 for s in starts
            if "11:03:22" not in s["line"]),
        "days_scanned": [os.path.basename(d) for d in LOG_DIRS],
        "pre_window_2026_12_11": snapshot("2026-12-11"),
        "equity_first": eq[0] if eq else None,
        "equity_last": eq[-1] if eq else None,
        "equity_points": len(eq),
    }

    # ---------- 主账本 ----------
    raw_trades = load_days("paper_trades.jsonl")
    trades = dedupe(raw_trades, trade_key)
    allpos = build_positions(trades)
    win_pos = [p for p in allpos if p["closed"] and p["entry_time"] and p["entry_time"] >= RESTART_TS]
    pre_pos = [p for p in allpos if p["closed"] and p["entry_time"] and p["entry_time"] < RESTART_TS]
    open_pos = [p for p in allpos if not p["closed"]]
    for p in win_pos:
        p["score_bucket"] = bucket_score(p["score"])

    facts["data_quality"] = {
        "trade_rows_raw": len(raw_trades),
        "trade_rows_deduped": len(trades),
        "duplicate_rows_removed": len(raw_trades) - len(trades),
        "ledger_ids": dict(collections.Counter(p["ledger_id"] for p in allpos)),
        "filepart_files": sorted(set(fileparts)),
    }

    facts["main_ledger"] = {
        "definition": "持仓级 Σ(net_pnl_full of CLOSE+REDUCE)，按最终退出原因归因；键=(ledger_id, position_id)",
        "events_loaded": len(trades),
        "window_positions": len(win_pos),
        "window_sum": f(sum(p["net_full"] for p in win_pos)),
        "window": agg(win_pos),
        "pre_restart_positions": len(pre_pos),
        "pre_restart_sum": f(sum(p["net_full"] for p in pre_pos)),
        "pre_restart_detail": [{"position_id": p["position_id"], "symbol": p["symbol"],
                                "entry_bjt": p["entry_bjt"], "net": f(p["net_full"]),
                                "reason": p["final_reason"]} for p in pre_pos],
        "open_positions": len(open_pos),
        "by_reason": agg(win_pos, "final_reason"),
        "by_symbol": agg(win_pos, "symbol"),
        "by_quadrant": agg(win_pos, "quadrant"),
        "by_side": agg(win_pos, "side"),
        "by_channel": agg(win_pos, "channel"),
        "by_score_bucket": agg(win_pos, "score_bucket"),
        "by_leverage": agg(win_pos, "leverage"),
        "by_day_utc": agg(win_pos, "entry_utc_day"),
        "by_cohort": agg(win_pos, "cohort"),
        "by_hour_bjt": agg(win_pos, "hour_bjt"),
        "by_partial": {},
        "hold_h_by_reason": {},
        "mfe_capture": {},
    }
    for k, sub in (("no_partial", [p for p in win_pos if p["partial_reduces"] == 0]),
                   ("with_partial", [p for p in win_pos if p["partial_reduces"] > 0])):
        facts["main_ledger"]["by_partial"][k] = agg(sub)
    for reason in sorted({p["final_reason"] for p in win_pos if p["final_reason"]}):
        g = [p for p in win_pos if p["final_reason"] == reason]
        facts["main_ledger"]["hold_h_by_reason"][reason] = dist([p["hold_h"] for p in g])
        facts["main_ledger"]["mfe_capture"][reason] = {
            "mfe_r": dist([p["mfe_r"] for p in g]),
            "realized_r": dist([p["realized_r"] for p in g]),
            "partial_pnl": f(sum(p["partial_pnl"] for p in g)),
        }
    losers = [p for p in win_pos if p["net_full"] <= 0]
    winners = [p for p in win_pos if p["net_full"] > 0]
    facts["main_ledger"]["giveback"] = {
        "losers_n": len(losers),
        "losers_mfe_ge_1r": sum(1 for p in losers if (p["mfe_r"] or 0) >= 1.0),
        "losers_mfe_ge_0_5r": sum(1 for p in losers if (p["mfe_r"] or 0) >= 0.5),
        "losers_median_mfe_r": f(st.median([p["mfe_r"] for p in losers if p["mfe_r"] is not None])) if losers else None,
        "winners_n": len(winners),
        "winners_median_mfe_r": f(st.median([p["mfe_r"] for p in winners if p["mfe_r"] is not None])) if winners else None,
        "winners_capture_ratio_median": f(st.median(
            [p["realized_r"] / p["mfe_r"] for p in winners if (p["mfe_r"] or 0) > 0 and p["realized_r"] is not None])) if winners else None,
    }

    # 成本（含建仓侧 entry_cost，双边口径；仅计 fee+slippage 会漏掉一半）
    total_fee = sum(p["fees"] for p in win_pos)
    total_gross = sum(p["gross"] for p in win_pos)
    total_net = sum(p["net_full"] for p in win_pos)
    traded = sum(p["notional"] for p in win_pos) or 0
    per_pos_res = [abs(p["closure_residual"]) for p in win_pos]
    facts["costs"] = {
        "gross_sum": f(total_gross), "cost_two_sided": f(total_fee), "net_sum": f(total_net),
        "closure_residual": f(total_gross - total_fee - total_net, 4),
        "closure_per_position_max_abs_residual": f(max(per_pos_res), 6) if per_pos_res else None,
        "closure_per_position_all_closed": bool(per_pos_res) and max(per_pos_res) < 1e-6,
        "cost_pct_of_traded_notional": f(total_fee / traded, 5) if traded else None,
        "cost_per_position": f(total_fee / len(win_pos)) if win_pos else None,
        "cost_share_of_gross_profit": f(total_fee / total_gross, 4) if total_gross > 0 else None,
    }
    # 分块自助区间（symbol|utc_day）+ 成本余量（F2 cost_headroom 口径）
    if win_pos:
        nets = [p["net_full"] for p in win_pos]
        blocks = [f"{p['symbol']}|{p['entry_utc_day']}" for p in win_pos]
        boot = block_bootstrap(nets, blocks, n_boot=4000, seed=42, alpha=0.05)
        cost_per = total_fee / len(win_pos)
        verdict = classify_cost_headroom(
            expectancy_point=boot["mean"]["point"],
            ci_low=boot["mean"]["ci_low"],
            ci_high=boot["mean"]["ci_high"],
            cost_per_trade=cost_per,
            n_positions=len(win_pos),
            n_blocks=int(boot.get("n_blocks") or 0),
        )
        facts["costs"]["bootstrap_mean_net"] = {
            "point": f(boot["mean"]["point"]), "ci_low": f(boot["mean"]["ci_low"]),
            "ci_high": f(boot["mean"]["ci_high"]), "n": boot["n"], "n_blocks": boot["n_blocks"],
            "n_boot": boot["n_boot"], "alpha": 0.05, "block_key": "symbol|utc_day", "seed": 42,
        }
        facts["costs"]["bootstrap_pf"] = {
            "point": f(boot["pf"]["point"], 3), "ci_low": f(boot["pf"]["ci_low"], 3),
            "ci_high": f(boot["pf"]["ci_high"], 3), "skipped_pf": boot["skipped_pf"],
        }
        facts["costs"]["cost_headroom"] = {
            "status": verdict["status"], "status_reason": verdict["status_reason"],
            "passes": verdict["passes"],
            "cost_headroom": f(verdict["cost_headroom"], 4),
            "expectancy_per_trade": f(boot["mean"]["point"]),
            "round_trip_cost_per_trade": f(cost_per, 4),
        }

    # 时间簇（同 entry_time 的多单）
    clusters = collections.defaultdict(list)
    for p in win_pos:
        clusters[p["entry_time"]].append(p)
    cl = []
    for ts, g in clusters.items():
        if len(g) >= 2:
            cl.append({"entry_bjt": g[0]["entry_bjt"], "n": len(g),
                       "symbols": sorted({x["symbol"] for x in g}),
                       "sides": sorted({x["side"] for x in g}),
                       "sum": f(sum(x["net_full"] for x in g)),
                       "notional": f(sum(x["notional"] or 0 for x in g))})
    cl.sort(key=lambda r: r["sum"])
    facts["clusters"] = {"n_clusters_ge2": len(cl), "worst": cl[:8]}

    # 重复入场（同 symbol 24h 内多次）
    by_sym = collections.defaultdict(list)
    for p in sorted(win_pos, key=lambda r: r["entry_time"]):
        by_sym[p["symbol"]].append(p)
    churn = {}
    for sym, g in by_sym.items():
        if len(g) >= 2:
            gaps = [(g[i + 1]["entry_time"] - g[i]["entry_time"]) / 3600 for i in range(len(g) - 1)]
            churn[sym] = {"n": len(g), "median_gap_h": f(st.median(gaps)),
                          "sum": f(sum(x["net_full"] for x in g)),
                          "same_dir_repeat": sum(1 for i in range(len(g) - 1) if g[i]["side"] == g[i + 1]["side"])}
    facts["reentry"] = dict(sorted(churn.items(), key=lambda kv: kv[1]["sum"]))
    facts["reentry_total"] = {"symbols_repeated": len(churn),
                              "sum_all_repeats": f(sum(v["sum"] for v in churn.values()))}

    # 秩相关
    facts["rank_corr"] = {
        "score_vs_pnl": spearman([p["score"] for p in win_pos], [p["net_full"] for p in win_pos]),
        "score_vs_realized_r": spearman([p["score"] for p in win_pos], [p["realized_r"] for p in win_pos]),
        "mfe_vs_realized_r": spearman([p["mfe_r"] for p in win_pos], [p["realized_r"] for p in win_pos]),
    }

    # ---------- 补充切面（供归因正文引用） ----------
    stops = [p for p in win_pos if p["final_reason"] == "INITIAL_STOP_HIT"]
    loss_sorted = sorted(win_pos, key=lambda r: r["net_full"])
    total_loss_abs = abs(sum(p["net_full"] for p in win_pos if p["net_full"] <= 0)) or 1.0
    facts["cuts"] = {
        # 止损滑出：-1R 之外多亏的那部分（15m 粒度 + 5bps 滑点的合计代价）
        "stop_slippage_r": dist([(p["realized_r"] or 0) + 1.0 for p in stops]),
        "top5_losers": [{"symbol": p["symbol"], "entry": p["entry_bjt"], "net": f(p["net_full"]),
                         "score": p["score"], "channel": p["channel"], "reason": p["final_reason"]}
                        for p in loss_sorted[:5]],
        "top5_loss_share": f(sum(p["net_full"] for p in loss_sorted[:5]) / -total_loss_abs, 3),
        "high_score_losers": sum(1 for p in win_pos if p["net_full"] <= 0 and (p["score"] or 0) >= 88),
        "high_score_all": sum(1 for p in win_pos if (p["score"] or 0) >= 88),
        "mid_window_resample": False,
        "post_resample_trades": [],
        "channel_x_reason": {ch: {rs: f(sum(x["net_full"] for x in g2))
                                  for rs, g2 in [(r, [x for x in win_pos if x["channel"] == ch and x["final_reason"] == r])
                                                 for r in sorted({x["final_reason"] for x in win_pos})] if g2}
                             for ch, g in [(c, [x for x in win_pos if x["channel"] == c])
                                           for c in sorted({x["channel"] for x in win_pos})] if g},
    }

    # 逐笔明细
    facts["positions"] = [{
        "symbol": p["symbol"], "side": p["side"], "entry_bjt": p["entry_bjt"], "exit_bjt": p["exit_bjt"],
        "hold_h": p["hold_h"], "reason": p["final_reason"], "net": f(p["net_full"]),
        "gross": f(p["gross"]), "fees": f(p["fees"]), "r": p["realized_r"], "mfe_r": f(p["mfe_r"], 2),
        "score": p["score"], "quadrant": p["quadrant"], "channel": p["channel"],
        "notional": f(p["notional"]), "lev": p["leverage"], "stop_pct": p["stop_pct"],
        "partials": p["partial_reduces"],
    } for p in sorted(win_pos, key=lambda r: r["net_full"])]

    # ---------- AB 双臂 ----------
    ab = {}
    for arm in ("legacy", "trend_capture"):
        rows = dedupe(load_days(os.path.join("paper_ab", arm, "paper_trades.jsonl")), trade_key)
        apos = [p for p in build_positions(rows) if p.get("channel") != "mirror_ab_sample"]
        aw = [p for p in apos if p["closed"] and p["entry_time"] and p["entry_time"] >= RESTART_TS]
        ab[arm] = {"positions": len(aw), "sum": f(sum(p["net_full"] for p in aw)), "agg": agg(aw)}

    # 配对
    def sig(p):
        return (p["symbol"], p["entry_time"], p["side"])
    m = {}
    for arm in ("legacy", "trend_capture"):
        rows = dedupe(load_days(os.path.join("paper_ab", arm, "paper_trades.jsonl")), trade_key)
        for p in build_positions(rows):
            if p.get("channel") == "mirror_ab_sample":
                continue
            if p["closed"] and p["entry_time"] and p["entry_time"] >= RESTART_TS:
                m.setdefault(sig(p), {})[arm] = p
    paired = [v for v in m.values() if len(v) == 2]
    diffs = [v["trend_capture"]["net_full"] - v["legacy"]["net_full"] for v in paired]
    pair_rows = sorted(({"symbol": v["legacy"]["symbol"], "entry": v["legacy"]["entry_bjt"],
                         "legacy": f(v["legacy"]["net_full"]), "tc": f(v["trend_capture"]["net_full"]),
                         "diff": f(v["trend_capture"]["net_full"] - v["legacy"]["net_full"])}
                        for v in paired), key=lambda r: r["diff"])
    facts["ab"] = {
        "arms": ab,
        "paired_n": len(paired),
        "pair_diff_sum": f(sum(diffs)) if diffs else None,
        "pair_diff_median": f(st.median(diffs)) if diffs else None,
        "arms_identical_positions": sum(1 for v in paired if abs(v["trend_capture"]["net_full"] - v["legacy"]["net_full"]) < 1e-9),
        "pair_diff_negative_n": sum(1 for d in diffs if d < 0),
        "pair_diff_positive_n": sum(1 for d in diffs if d > 0),
        "paired_legacy_sum": f(sum(v["legacy"]["net_full"] for v in paired)) if paired else None,
        "paired_tc_sum": f(sum(v["trend_capture"]["net_full"] for v in paired)) if paired else None,
        "paired_legacy_wins": sum(1 for v in paired if v["legacy"]["net_full"] > 0),
        "paired_tc_wins": sum(1 for v in paired if v["trend_capture"]["net_full"] > 0),
        "worst_pairs": pair_rows[:3],
        "best_pairs": pair_rows[-2:],
        "single_trade_share": f(abs(pair_rows[0]["diff"]) / sum(abs(d) for d in diffs), 3) if diffs and sum(abs(d) for d in diffs) > 0 else None,
    }

    # ---------- 闸门拒绝（仅窗口内 timestamp >= RESTART_TS） ----------
    raw_rej = dedupe(load_days("gate_rejections.jsonl"),
                     lambda r: (r.get("timestamp"), r.get("symbol"), r.get("action"), r.get("reasons")))
    pre_rej = [r for r in raw_rej if isinstance(r.get("timestamp"), (int, float)) and r["timestamp"] < RESTART_TS]
    rej = [r for r in raw_rej if not (isinstance(r.get("timestamp"), (int, float)) and r["timestamp"] < RESTART_TS)]
    tok = collections.Counter()
    act = collections.Counter()
    sym_rej = collections.Counter()
    for r in rej:
        act[r.get("action")] += 1
        sym_rej[r.get("symbol")] += 1
        for t in str(r.get("reasons") or "").split("|"):
            if t:
                tok[t] += 1
    facts["gates"] = {
        "records": len(rej),
        "records_total_scanned": len(raw_rej),
        "records_pre_restart_excluded": len(pre_rej),
        "actions": dict(act.most_common()),
        "reason_token_counts": dict(tok.most_common(15)),
        "top_symbols": dict(sym_rej.most_common(10)),
        "window_start_utc": dt.datetime.fromtimestamp(RESTART_TS, UTC).strftime("%Y-%m-%d %H:%M:%S"),
    }

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    json.dump(facts, open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # ---------- 事实包 ----------
    L = []
    a = L.append
    a("# 事实包 · 2026-12-20（AI300 12-12 窗口）\n")
    a(f"- 窗口起点：{facts['window']['restart_utc']} UTC / {facts['window']['restart_bjt']} BJT")
    a(f"- 扫描日志目录：{', '.join(facts['window']['days_scanned'])}")
    a(f"- process_start 命中：{len(starts)} 条")
    for s in starts:
        a(f"  - {s['day']}/{s['file']}: {s['line'][:160]}")
    a(f"- 权益首末：{facts['window']['equity_first']} → {facts['window']['equity_last']}")
    a(f"- 窗口前基线（2026-12-11 快照）：{facts['window']['pre_window_2026_12_11']}")
    a(f"- 数据质量：{json.dumps(facts['data_quality'], ensure_ascii=False)}")
    a("")
    a("## 1. 主账本（持仓级）\n")
    ml = facts["main_ledger"]
    a(f"- 窗口内已平仓持仓：**{ml['window_positions']} 笔**，净额 **{ml['window_sum']}**")
    a(f"- 重启前持仓：{ml['pre_restart_positions']} 笔 / {ml['pre_restart_sum']}；未平仓：{ml['open_positions']}")
    for k, v in (("总量", ml["window"]),):
        a(f"- {k}：{json.dumps(v, ensure_ascii=False)}")
    for sec in ("by_reason", "by_symbol", "by_quadrant", "by_side", "by_channel",
                "by_score_bucket", "by_leverage", "by_day_utc", "by_cohort", "by_hour_bjt", "by_partial"):
        a(f"\n### {sec}\n")
        a("| 组 | n | 净额 | 均值 | 胜率 | PF |")
        a("|---|---|---|---|---|---|")
        for k, v in ml[sec].items():
            a(f"| {k} | {v['n']} | {v['sum']} | {v['avg']} | {v['win_rate']} | {v['pf']} |")
    a("\n### hold_h_by_reason / mfe_capture\n")
    for k, v in ml["hold_h_by_reason"].items():
        a(f"- {k}: hold_h={v} mfe_capture={ml['mfe_capture'][k]}")
    a(f"- giveback: {ml['giveback']}")
    a(f"\n### 成本\n\n{json.dumps(facts['costs'], ensure_ascii=False)}")
    a(f"\n### 时间簇（同 entry_time ≥2 单）\n\n{json.dumps(facts['clusters'], ensure_ascii=False)}")
    a(f"\n### 重复入场\n\n{json.dumps(facts['reentry'], ensure_ascii=False)}")
    a(f"\n{json.dumps(facts['reentry_total'], ensure_ascii=False)}")
    a(f"\n### 秩相关（Spearman，置换 4000 次）\n\n{json.dumps(facts['rank_corr'], ensure_ascii=False)}")
    a(f"\n### 切片\n\n{json.dumps(facts['cuts'], ensure_ascii=False)}")
    a(f"\n## 2. AB 双臂\n\n{json.dumps(facts['ab'], ensure_ascii=False)}")
    a(f"\n## 3. 闸门拒绝\n\n{json.dumps(facts['gates'], ensure_ascii=False)}")
    a("\n## 4. 逐笔明细（按净额升序）\n")
    a("| 标的 | 方向 | 入场(BJT) | 出场(BJT) | 持仓h | 退出原因 | 净额 | 毛额 | 成本 | R | MFE_R | 分 | 象限 | 通道 | 名义 | 杠杆 | 减仓 |")
    a("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for p in facts["positions"]:
        a("| {symbol} | {side} | {entry_bjt} | {exit_bjt} | {hold_h} | {reason} | {net} | {gross} | {fees} | {r} | {mfe_r} | {score} | {quadrant} | {channel} | {notional} | {lev} | {partials} |".format(**p))
    open(args.brief, "w", encoding="utf-8").write("\n".join(L))
    print(json.dumps({"json": args.json, "brief": args.brief,
                      "window_positions": ml["window_positions"],
                      "window_sum": ml["window_sum"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
