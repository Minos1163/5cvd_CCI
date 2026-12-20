#!/usr/bin/env python
"""12-12 窗口反事实探针：用 decisions.jsonl 的 15m 收盘价重建每笔持仓的价路。

只回答一个问题：止损单是"方向看错"还是"方向对但入场时点/止损宽度不对"。
- 对每笔已平仓持仓，取 symbol 在 entry_time 之后的 15m 收盘序列；
- MAE / MFE 用价格算（与账本 max_favorable_r_observed 交叉校验）；
- 报 T+2h / T+4h / T+8h 的顺向收益（以 R 为单位，R = |entry_price * stop_pct|）。
- 窗口起点：2026-12-12 11:03:22 UTC（epoch 1797073402），日志目录 2026-12-12 .. 2026-12-20。
只读 logs/，不写运行时状态。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import json
import os
import statistics as st

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOG_DIRS = [d for d in sorted(glob.glob(os.path.join(ROOT, "logs", "2026-12", "2026-12-*")))
            if os.path.basename(d) >= "2026-12-12"]
RESTART_TS = 1797073402  # 2026-12-12 11:03:22 UTC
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


def f(x, nd=2):
    return None if x is None else round(x, nd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=os.path.join(ROOT, "reports", "analysis", "restart_counterfactual_20261220.json"))
    args = ap.parse_args()

    # ---- 价格序列 ----
    px = collections.defaultdict(dict)
    dups = 0
    for d in LOG_DIRS:
        p = os.path.join(d, "decisions.jsonl")
        for r in load_jsonl(p):
            sym, ts, close = r.get("symbol"), r.get("timestamp"), (r.get("kline") or {}).get("close")
            if not sym or not ts or not close:
                continue
            if ts in px[sym]:
                dups += 1
            px[sym][ts] = close
    series = {s: sorted(v.items()) for s, v in px.items()}

    # ---- 持仓 ----
    trades = load_days("paper_trades.jsonl")
    pos = {}
    for t in trades:
        pid = t.get("position_id")
        if not pid:
            continue
        p = pos.setdefault(pid, {"pid": pid, "symbol": t.get("symbol"), "side": t.get("side"),
                                 "entry_time": t.get("entry_time"), "entry_price": t.get("entry_price"),
                                 "stop_pct": t.get("stop_pct"), "notional": t.get("notional"),
                                 "closed": None, "exit_ts": None, "net": 0.0, "mfe_r_book": None})
        if t.get("notional"):
            p["notional"] = max(p["notional"] or 0, t["notional"])
        if t.get("max_favorable_r_observed") is not None:
            p["mfe_r_book"] = max(p["mfe_r_book"] or 0, t["max_favorable_r_observed"])
        if t.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE"):
            p["net"] += t.get("net_pnl_full") or 0
            if t.get("event") == "PAPER_CLOSE":
                p["closed"] = t.get("reason")
                p["exit_ts"] = t.get("recorded_at")
    rows = [p for p in pos.values() if p["closed"] and p["entry_time"] and p["entry_time"] >= RESTART_TS]

    out = []
    for p in rows:
        s = series.get(p["symbol"]) or []
        if not s:
            continue
        try:
            i0 = max(i for i, (ts, _) in enumerate(s) if ts <= p["entry_time"])
        except ValueError:
            i0 = 0
        ep = p["entry_price"]
        sign = 1.0 if p["side"] == "LONG" else -1.0
        risk_pct = p["stop_pct"] or 0.02
        horizon = p["entry_time"] + 8 * 3600
        path = [(ts, c) for ts, c in s[i0:] if ts <= max(horizon, p["exit_ts"] or 0)]
        if len(path) < 2:
            continue
        r_moves = [sign * (c - ep) / ep / risk_pct for _, c in path]
        mfe = max(r_moves)
        mae = min(r_moves)

        def at(hours):
            target = p["entry_time"] + hours * 3600
            cand = [(abs(ts - target), sign * (c - ep) / ep / risk_pct) for ts, c in path if ts <= target]
            if not cand:
                return None
            return min(cand, key=lambda x: x[0])[1]

        # 窗口内该标的涨跌（全窗口）
        all_s = series.get(p["symbol"]) or []
        win_ret = f((all_s[-1][1] - all_s[0][1]) / all_s[0][1], 4) if len(all_s) > 1 else None

        out.append({
            "symbol": p["symbol"], "side": p["side"], "reason": p["closed"],
            "entry_bjt": dt.datetime.fromtimestamp(p["entry_time"], BJT).strftime("%m-%d %H:%M"),
            "hold_h": f(((p["exit_ts"] or p["entry_time"]) - p["entry_time"]) / 3600),
            "net": f(p["net"]), "r_book": f(p["mfe_r_book"]),
            "mae_r": f(mae), "mfe_r_px": f(mfe),
            "t2h_r": f(at(2)), "t4h_r": f(at(4)), "t8h_r": f(at(8)),
            "symbol_win_ret": win_ret,
            "entry_side_aligned_with_win_ret": (win_ret is not None and sign * win_ret > 0),
        })

    # ---- 汇总 ----
    def seg(pred, name):
        g = [r for r in out if pred(r)]
        if not g:
            return {name: {"n": 0}}
        return {name: {
            "n": len(g), "net": f(sum(x["net"] for x in g)),
            "t4h_pos": sum(1 for x in g if (x["t4h_r"] or 0) > 0),
            "t8h_pos": sum(1 for x in g if (x["t8h_r"] or 0) > 0),
            "t4h_median": f(st.median([x["t4h_r"] for x in g if x["t4h_r"] is not None])) if any(x["t4h_r"] is not None for x in g) else None,
            "t8h_median": f(st.median([x["t8h_r"] for x in g if x["t8h_r"] is not None])) if any(x["t8h_r"] is not None for x in g) else None,
            "mae_median": f(st.median([x["mae_r"] for x in g])),
            "mfe_median": f(st.median([x["mfe_r_px"] for x in g])),
            "aligned_share": f(sum(1 for x in g if x["entry_side_aligned_with_win_ret"]) / len(g), 3),
        }}

    summary = {}
    summary.update(seg(lambda r: r["reason"] == "INITIAL_STOP_HIT", "INITIAL_STOP_HIT"))
    summary.update(seg(lambda r: r["reason"] == "COST_BREAKEVEN_TIMEOUT", "COST_BREAKEVEN_TIMEOUT"))
    summary.update(seg(lambda r: r["reason"] in ("BREAKEVEN_STOP_HIT", "TP3_HIT", "MAX_HOLD_EXIT"), "WINNERS"))
    summary.update(seg(lambda r: r["reason"] == "Q4_DEFENSIVE_EXIT", "Q4_DEFENSIVE_EXIT"))
    summary.update(seg(lambda r: r["reason"] == "TP2_HIT", "TP2_HIT"))
    summary.update(seg(lambda r: r["net"] <= 0, "ALL_LOSERS"))
    summary.update(seg(lambda r: r["net"] > 0, "NET_WINNERS"))
    summary.update(seg(lambda r: True, "ALL"))

    # 价格 MAE 超过 1R 的比例（持仓期间是否真的碰过 1R）
    stop_rows = [r for r in out if r["reason"] == "INITIAL_STOP_HIT"]
    summary["stop_mae_ge_1r"] = sum(1 for r in stop_rows if (r["mae_r"] or 0) <= -1.0)

    # 位置：MFE 先到 1R 之后才被止损（够到 1R 又回吐）
    summary["stop_reached_1r_then_lost"] = sum(1 for r in stop_rows if (r["mfe_r_px"] or 0) >= 1.0)

    # 账本 MFE 与价格重建 MFE 交叉校验
    pairs = [(r["r_book"], r["mfe_r_px"]) for r in out if r["r_book"] is not None]
    if pairs:
        diffs = [a - b for a, b in pairs]
        summary["mfe_crosscheck"] = {
            "n": len(pairs),
            "median_abs_diff": f(st.median([abs(d) for d in diffs]), 3),
            "median_diff_book_minus_px": f(st.median(diffs), 3),
            "within_0_25r_share": f(sum(1 for d in diffs if abs(d) <= 0.25) / len(diffs), 3),
            "book_ge_px_share": f(sum(1 for d in diffs if d >= -1e-9) / len(diffs), 3),
        }

    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    json.dump({"summary": summary, "rows": sorted(out, key=lambda r: r["net"]), "dups": dups,
               "window": {"restart_ts": RESTART_TS,
                          "restart_utc": dt.datetime.fromtimestamp(RESTART_TS, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                          "days_scanned": [os.path.basename(d) for d in LOG_DIRS]}},
              open(args.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
