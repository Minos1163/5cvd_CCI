#!/usr/bin/env python
"""周度反事实路径探针（2026-12-19 00:00 BJT 起，至日志数据截止时间）。

只读 logs/，不修改任何运行时状态或配置；纯标准库，确定性输出。
- 账本口径：按 (ledger_id, position_id) 聚合 PAPER_CLOSE + PAPER_REDUCE 的 net_pnl_full；
  成本 = entry_cost + fee + slippage（双边）；毛-成本-净逐笔闭合。
- 价格路径：decisions.jsonl 的 kline.close，按 kline.timestamp（K 线开盘时间，与 paper_trades
  的 entry_time / CLOSE 行 timestamp 同源）对齐，不用 decisions.timestamp（处理时刻，晚约 910s）。
  只用 15m 收盘价（不含盘中 high/low），与 12-20 参考脚本的 close 口径一致。
- 时间锚点严格区分：
  * 入场锚点：entry_time + {2,4,8}h；
  * 出场锚点：exit_kline_ts（PAPER_CLOSE 行 timestamp）+ {2,4,8}h（同时记录 recorded_at 差）。
  每个期限若 target_ts > 该标的最后可用 kline_ts 或缺 K 线，则该期限样本剔除（不计入均值/中位数），
  并记录 valid_n / excluded_n。
- MAE/MFE 两种口径同时给出：
  * hold_*：仅持仓期 [entry_time, exit_kline_ts]；
  * ext_*：路径截止到 max(entry_time + 8h, exit_kline_ts)，汇总均值仅在 ext_full_coverage=True
    子集上计算（避免末尾截断偏差），同时记录含截断样本的参考均值。
"""
from __future__ import annotations

import argparse
import bisect
import collections
import datetime as dt
import glob
import json
import os
import statistics as st

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UTC = dt.timezone.utc
BJT = dt.timezone(dt.timedelta(hours=8))


def f(x, nd=4):
    return None if x is None else round(float(x), nd)


def bjt_str(ts, fmt="%Y-%m-%d %H:%M:%S"):
    return dt.datetime.fromtimestamp(int(ts), BJT).strftime(fmt) if ts is not None else None


def utc_str(ts, fmt="%Y-%m-%d %H:%M:%S"):
    return dt.datetime.fromtimestamp(int(ts), UTC).strftime(fmt) if ts is not None else None


def load_jsonl(path):
    out = []
    bad = 0
    if not os.path.exists(path):
        return out, bad
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
                if isinstance(r, dict):
                    out.append(r)
                else:
                    bad += 1
            except Exception:
                bad += 1
    return out, bad


def trade_key(r):
    return (r.get("ledger_id"), r.get("position_id"), r.get("event"),
            r.get("recorded_at"), r.get("fraction"), r.get("reason"))


def dedupe(rows):
    seen = {}
    dups = 0
    for r in rows:
        k = trade_key(r)
        if k in seen:
            dups += 1
        else:
            seen[k] = r
    return list(seen.values()), dups


def load_main_trades(root=ROOT, include_nov=True):
    patterns = []
    if include_nov:
        patterns.extend(sorted(glob.glob(os.path.join(root, "logs", "2026-11", "2026-11-*", "paper_trades.jsonl"))))
    patterns.extend(sorted(glob.glob(os.path.join(root, "logs", "2026-12", "2026-12-*", "paper_trades.jsonl"))))
    raw = []
    bad_total = 0
    files = []
    for p in patterns:
        rows, bad = load_jsonl(p)
        bad_total += bad
        raw.extend(rows)
        files.append(os.path.relpath(p, root).replace("\\", "/"))
    return raw, files, bad_total


def load_scout_trades(root=ROOT):
    raw = []
    for p in sorted(glob.glob(os.path.join(root, "logs", "2026-12", "2026-12-*", "scout_micro", "paper_trades.jsonl"))):
        rows, _ = load_jsonl(p)
        raw.extend(rows)
    return raw


def build_positions(trades):
    """按 (ledger_id, position_id) 聚合持仓；支持 PAPER_OPEN 的初始止损/初始名义。"""
    pos = collections.OrderedDict()
    for t in sorted(trades, key=lambda r: (r.get("recorded_at") or 0, r.get("timestamp") or 0)):
        pid = t.get("position_id")
        if not pid:
            continue
        key = (t.get("ledger_id") or "main", pid)
        p = pos.setdefault(key, {
            "ledger_id": key[0], "position_id": pid, "symbol": t.get("symbol"),
            "side": t.get("side"), "quadrant": t.get("source_quadrant"),
            "channel": t.get("entry_channel"), "exit_mode": t.get("exit_mode"),
            "entry_time": t.get("entry_time"), "entry_price": t.get("entry_price"),
            "initial_notional": None, "max_notional_seen": 0.0,
            "leverage": t.get("leverage"), "score": t.get("score"),
            "stop_pct": t.get("stop_pct"), "initial_stop_price": None,
            "open_fee": 0.0, "open_slippage": 0.0, "open_recorded_at": None,
            "net_full": 0.0, "gross": 0.0, "cost": 0.0,
            "entry_cost_sum": 0.0, "exit_fee_sum": 0.0, "exit_slip_sum": 0.0,
            "net_exit_only_sum": 0.0, "mfe_r": None,
            "partial_reduces": 0, "partial_pnl": 0.0, "legs": [],
            "final_reason": None, "final_ts": None, "final_kline_ts": None,
            "final_price": None, "final_stop_price": None, "closed": False,
            "experiment_id": t.get("experiment_id"),
        })
        if t.get("notional"):
            p["max_notional_seen"] = max(p["max_notional_seen"], float(t["notional"]))
        if t.get("event") == "PAPER_OPEN":
            if t.get("notional"):
                p["initial_notional"] = float(t["notional"])
            if t.get("stop_price") is not None:
                p["initial_stop_price"] = t.get("stop_price")
            p["open_fee"] = float(t.get("fee") or 0.0)
            p["open_slippage"] = float(t.get("slippage") or 0.0)
            p["open_recorded_at"] = t.get("recorded_at")
            if t.get("entry_price") is not None:
                p["entry_price"] = t.get("entry_price")
            if t.get("entry_time") is not None:
                p["entry_time"] = t.get("entry_time")
        if t.get("score") is not None:
            p["score"] = t["score"]
        if t.get("max_favorable_r_observed") is not None:
            p["mfe_r"] = max(p["mfe_r"] or 0.0, float(t["max_favorable_r_observed"]))
        ev = t.get("event")
        if ev in ("PAPER_CLOSE", "PAPER_REDUCE"):
            nf = float(t.get("net_pnl_full") or 0.0)
            ec = float(t.get("entry_cost") or 0.0)
            ef = float(t.get("fee") or 0.0)
            es = float(t.get("slippage") or 0.0)
            p["net_full"] += nf
            p["gross"] += float(t.get("gross_pnl") or 0.0)
            p["entry_cost_sum"] += ec
            p["exit_fee_sum"] += ef
            p["exit_slip_sum"] += es
            p["cost"] += ec + ef + es
            p["net_exit_only_sum"] += float(t.get("net_pnl") or 0.0)
            p["legs"].append({
                "ev": ev, "reason": t.get("reason"), "frac": t.get("fraction"),
                "ts": t.get("timestamp"), "rec": t.get("recorded_at"),
                "net_full": f(nf, 6), "net_exit_only": f(t.get("net_pnl"), 6),
                "gross": f(t.get("gross_pnl"), 6), "cost": f(ec + ef + es, 6),
                "price": t.get("price"), "stop_price": t.get("stop_price"),
            })
            if ev == "PAPER_REDUCE":
                p["partial_reduces"] += 1
                p["partial_pnl"] += nf
            else:
                p["closed"] = True
                p["final_reason"] = t.get("reason")
                p["final_ts"] = t.get("recorded_at")
                p["final_kline_ts"] = t.get("timestamp")
                p["final_price"] = t.get("price")
                p["final_stop_price"] = t.get("stop_price")
    out = []
    for p in pos.values():
        if p["initial_notional"] is None:
            p["initial_notional"] = p["max_notional_seen"]
        risk = (p["initial_notional"] or 0.0) * (p["stop_pct"] or 0.0)
        p["risk_1r_usdt"] = risk
        p["realized_r"] = p["net_full"] / risk if (risk > 0 and p["closed"]) else None
        if p["closed"] and p["entry_time"]:
            if p["final_kline_ts"] is not None:
                p["hold_h_bar"] = (p["final_kline_ts"] - p["entry_time"]) / 3600.0
            else:
                p["hold_h_bar"] = None
            p["hold_h_rec"] = ((p["final_ts"] or 0) - p["entry_time"]) / 3600.0
        else:
            p["hold_h_bar"] = None
            p["hold_h_rec"] = None
        p["entry_bjt"] = bjt_str(p["entry_time"])
        p["exit_bjt"] = bjt_str(p["final_ts"])
        p["entry_bjt_min"] = bjt_str(p["entry_time"], "%Y-%m-%d %H:%M")
        p["exit_bjt_min"] = bjt_str(p["final_ts"], "%Y-%m-%d %H:%M")
        p["entry_utc_day"] = utc_str(p["entry_time"], "%Y-%m-%d") if p["entry_time"] else None
        p["closure_residual"] = p["gross"] - p["cost"] - p["net_full"]
        # 初始止损相对入场的距离（价格百分比，正数=初始止损幅度）
        ep = p["entry_price"]
        sp0 = p["initial_stop_price"]
        p["initial_stop_dist_pct"] = abs(sp0 - ep) / ep if (ep and sp0) else None
        # 最终止损相对入场价的顺向偏移（正数=已锁利/进入盈利侧；负数=仍在初始亏损侧）
        sfin = p["final_stop_price"]
        sign = 1.0 if p["side"] == "LONG" else -1.0
        p["final_stop_move_pct"] = sign * (sfin - ep) / ep if (ep and sfin) else None
        out.append(p)
    return out


def scan_process_starts(root=ROOT, days=None):
    if days is None:
        days = [f"2026-12-{d:02d}" for d in range(18, 27)]
    starts = []
    for day in days:
        for p in sorted(glob.glob(os.path.join(root, "logs", "2026-12", day, "runtime.out*.log"))):
            with open(p, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if "process_start" in line and "AI300_DRY_RUN process_start @" in line:
                        import re
                        m = re.search(r"process_start @ (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC", line)
                        ts = int(dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
                                 .replace(tzinfo=UTC).timestamp()) if m else None
                        starts.append({"day": day, "file": os.path.basename(p), "ts": ts,
                                       "utc": utc_str(ts) if ts else None,
                                       "bjt": bjt_str(ts) if ts else None,
                                       "line": line.strip()[:200]})
    # 同一 process_start 是否会在相邻日文件重复？按 ts 去重计数同时保留全部命中
    uniq_ts = sorted({s["ts"] for s in starts if s["ts"] is not None})
    return starts, uniq_ts


def compute_data_cutoff(root=ROOT, last_kline_ts=None):
    import re
    max_cycle_fin = 0
    for day in [f"2026-12-{d:02d}" for d in range(18, 27)]:
        for p in sorted(glob.glob(os.path.join(root, "logs", "2026-12", day, "runtime.out*.log"))):
            txt = open(p, encoding="utf-8", errors="ignore").read()
            for m in re.finditer(r"cycle_finished_utc=(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC", txt):
                ts = int(dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
                         .replace(tzinfo=UTC).timestamp())
                max_cycle_fin = max(max_cycle_fin, ts)
    snap_upd = 0
    for day in [f"2026-12-{d:02d}" for d in range(18, 27)]:
        for fn in ("paper_equity.json", "paper_summary.json", "summary.json"):
            p = os.path.join(root, "logs", "2026-12", day, fn)
            if os.path.exists(p) and os.path.getsize(p) > 10:
                try:
                    s = json.load(open(p, encoding="utf-8"))
                    snap_upd = max(snap_upd, int(s.get("updated_at") or 0))
                except Exception:
                    pass
    h_p = os.path.join(root, "logs", "2026-12", "2026-12-26", "health.json")
    health_ts = 0
    if os.path.exists(h_p):
        health_ts = int(json.load(open(h_p, encoding="utf-8")).get("timestamp") or 0)
    cutoff = max(max_cycle_fin, snap_upd, health_ts)
    return {
        "cutoff_ts": cutoff,
        "cutoff_utc": utc_str(cutoff),
        "cutoff_bjt": bjt_str(cutoff),
        "cutoff_epoch_check": int(dt.datetime(2026, 12, 26, 4, 0, 22, tzinfo=UTC).timestamp()) == cutoff,
        "sources": {
            "max_cycle_finished_utc_in_runtime": {"ts": max_cycle_fin, "utc": utc_str(max_cycle_fin), "bjt": bjt_str(max_cycle_fin)},
            "max_snapshot_updated_at": {"ts": snap_upd, "utc": utc_str(snap_upd), "bjt": bjt_str(snap_upd)},
            "health_json_timestamp": {"ts": health_ts, "utc": utc_str(health_ts), "bjt": bjt_str(health_ts)},
            "max_kline_timestamp_decisions": {"ts": last_kline_ts, "utc": utc_str(last_kline_ts), "bjt": bjt_str(last_kline_ts)} if last_kline_ts else None,
        },
        "note": "cutoff 取已完成周期 cycle_finished_utc 与快照 updated_at 的最大值；排除调度日志中尚未发生的 next_review_utc。",
    }


def load_price_series(root=ROOT, start_day="2026-12-10", end_day="2026-12-26"):
    px = collections.defaultdict(dict)
    quads = collections.defaultdict(dict)
    dups = 0
    mismatch_close_dups = 0
    max_proc_ts = 0
    for p in sorted(glob.glob(os.path.join(root, "logs", "2026-12", "2026-12-*", "decisions.jsonl"))):
        day = os.path.basename(os.path.dirname(p))
        if day < start_day or day > end_day:
            continue
        rows, _ = load_jsonl(p)
        for r in rows:
            sym = r.get("symbol")
            kl = r.get("kline") or {}
            ts = kl.get("timestamp")
            close = kl.get("close")
            if not sym or not ts or close is None:
                continue
            if ts in px[sym]:
                dups += 1
                if abs(float(px[sym][ts]) - float(close)) > 1e-12:
                    mismatch_close_dups += 1
            px[sym][ts] = float(close)
            quads[sym][ts] = r.get("quadrant")
            if isinstance(r.get("timestamp"), (int, float)):
                max_proc_ts = max(max_proc_ts, int(r["timestamp"]))
    series = {}
    for sym, d in px.items():
        ts_list = sorted(d)
        series[sym] = {
            "ts": ts_list, "close": [d[t] for t in ts_list], "map": d,
            "last_ts": ts_list[-1] if ts_list else None, "quads": quads[sym],
        }
    return series, {"duplicate_symbol_kline_rows": dups,
                    "mismatch_close_on_dup_rows": mismatch_close_dups,
                    "max_decision_processing_ts": max_proc_ts,
                    "max_decision_processing_utc": utc_str(max_proc_ts) if max_proc_ts else None}


def bar_at(sinfo, target, tol=450):
    """取 target 时刻的收盘价：优先精确 K 线 ts；缺失时取 ±tol 秒最近一根；超覆盖返回 None。"""
    if sinfo is None or target > sinfo["last_ts"]:
        return None, "beyond_last_kline"
    if target in sinfo["map"]:
        return sinfo["map"][target], "exact"
    ts_list = sinfo["ts"]
    i = bisect.bisect_left(ts_list, target)
    cands = []
    if i > 0:
        cands.append(ts_list[i - 1])
    if i < len(ts_list):
        cands.append(ts_list[i])
    if not cands:
        return None, "no_near_bar"
    best = min(cands, key=lambda t: abs(t - target))
    if abs(best - target) <= tol:
        return sinfo["map"][best], "near_bar"
    return None, "gap_gt_tol"


def r_mult(p, price):
    ep = p["entry_price"]
    rpct = p["stop_pct"] or 0.0
    sign = 1.0 if p["side"] == "LONG" else -1.0
    if not ep or rpct <= 0:
        return None
    return sign * (price - ep) / ep / rpct


def _mean(xs):
    vals = [x for x in xs if x is not None]
    return sum(vals) / len(vals) if vals else None


def _median(xs):
    vals = [x for x in xs if x is not None]
    return st.median(vals) if vals else None


def summarize_segment(rows, name):
    n = len(rows)
    if n == 0:
        return {"n": 0}
    out = {
        "n": n,
        "net_sum": f(sum(r["net"] for r in rows), 2),
        "gross_sum": f(sum(r["gross"] for r in rows), 2),
        "cost_sum": f(sum(r["cost"] for r in rows), 2),
        "realized_r_median": f(_median([r["realized_r"] for r in rows]), 3),
        "hold_mae_r_mean": f(_mean([r["hold_mae_r"] for r in rows]), 3),
        "hold_mae_r_median": f(_median([r["hold_mae_r"] for r in rows]), 3),
        "hold_mfe_r_mean": f(_mean([r["hold_mfe_r"] for r in rows]), 3),
        "hold_mfe_r_median": f(_median([r["hold_mfe_r"] for r in rows]), 3),
        "mfe_r_book_median": f(_median([r["mfe_r_book"] for r in rows if r["mfe_r_book"] is not None]), 3),
    }
    # 捕获率 = 实得 R / 持仓期 close MFE（只在 MFE>0.5R 子集计算，避免小 MFE 除数爆炸）
    cap_px = [r["realized_r"] / r["hold_mfe_r"] for r in rows
              if (r["hold_mfe_r"] or 0) > 0.5 and r.get("realized_r") is not None]
    cap_bk = [r["realized_r"] / r["mfe_r_book"] for r in rows
              if (r.get("mfe_r_book") or 0) > 0.5 and r.get("realized_r") is not None]
    out["mfe_capture"] = {
        "hold_px_mfe_gt_0_5": {
            "n": len(cap_px),
            "ratio_mean": f(_mean(cap_px), 3), "ratio_median": f(_median(cap_px), 3),
            "realized_r_sum": f(sum(r["realized_r"] for r in rows if (r["hold_mfe_r"] or 0) > 0.5 and r.get("realized_r") is not None), 3),
            "hold_mfe_sum": f(sum(r["hold_mfe_r"] for r in rows if (r["hold_mfe_r"] or 0) > 0.5 and r.get("realized_r") is not None), 3),
            "aggregate_realized_over_mfe": f(sum(r["realized_r"] for r in rows if (r["hold_mfe_r"] or 0) > 0.5 and r.get("realized_r") is not None) / sum(r["hold_mfe_r"] for r in rows if (r["hold_mfe_r"] or 0) > 0.5), 3) if cap_px else None,
        },
        "book_mfe_gt_0_5": {
            "n": len(cap_bk),
            "ratio_mean": f(_mean(cap_bk), 3), "ratio_median": f(_median(cap_bk), 3),
            "aggregate_realized_over_mfe": f(sum(r["realized_r"] for r in rows if (r.get("mfe_r_book") or 0) > 0.5 and r.get("realized_r") is not None) / sum(r["mfe_r_book"] for r in rows if (r.get("mfe_r_book") or 0) > 0.5), 3) if cap_bk else None,
        },
        "formula": "ratio_i = realized_r_i / mfe_i；aggregate = Σrealized_r / Σmfe（同一 MFE>0.5R 子集）",
    }
    # 截止到 max(entry+8h, exit) 的扩展路径：只在完整覆盖子集求均值/中位数
    ext_full = [r for r in rows if r["ext_full_coverage"]]
    out["ext_path"] = {
        "definition": "bars in [entry_time, max(entry_time+8h, exit_kline_ts)]，15m close",
        "n_total": n,
        "n_full_coverage": len(ext_full),
        "n_excluded_truncated": n - len(ext_full),
        "mae_r_mean_full": f(_mean([r["ext_mae_r"] for r in ext_full]), 3),
        "mae_r_median_full": f(_median([r["ext_mae_r"] for r in ext_full]), 3),
        "mfe_r_mean_full": f(_mean([r["ext_mfe_r"] for r in ext_full]), 3),
        "mfe_r_median_full": f(_median([r["ext_mfe_r"] for r in ext_full]), 3),
        "mae_r_mean_all_incl_trunc": f(_mean([r["ext_mae_r"] for r in rows]), 3),
        "mfe_r_mean_all_incl_trunc": f(_mean([r["ext_mfe_r"] for r in rows]), 3),
    }
    # 入场锚点 T+2/4/8h
    for h in (2, 4, 8):
        vals = [r[f"entry_t{h}h_r"] for r in rows if r[f"entry_t{h}h_r"] is not None]
        out[f"entry_t{h}h"] = {
            "anchor": "entry_time + h*3600 (kline.timestamp)",
            "valid_n": len(vals), "excluded_n": n - len(vals),
            "mean_r": f(_mean(vals), 3), "median_r": f(_median(vals), 3),
            "pos_share": f(sum(1 for v in vals if v > 0) / len(vals), 4) if vals else None,
        }
    # 出场锚点 T+2/4/8h（相对出场成交价的方向漂移；正=顺原仓位方向继续走）
    for h in (2, 4, 8):
        vals = [r[f"post_exit_t{h}h_drift_r"] for r in rows if r[f"post_exit_t{h}h_drift_r"] is not None]
        from_entry = [r[f"post_exit_t{h}h_r_from_entry"] for r in rows if r[f"post_exit_t{h}h_r_from_entry"] is not None]
        out[f"post_exit_t{h}h"] = {
            "anchor": "exit_kline_ts (PAPER_CLOSE.timestamp) + h*3600",
            "formula": "drift_r = side_sign*(close_future - exit_fill_price)/(entry_price*stop_pct)；drift_r>0 表示出场后价格继续朝原持仓盈利方向走",
            "valid_n": len(vals), "excluded_n": n - len(vals),
            "drift_mean_r": f(_mean(vals), 3), "drift_median_r": f(_median(vals), 3),
            "from_entry_mean_r": f(_mean(from_entry), 3),
            "share_drift_pos": f(sum(1 for v in vals if v > 0) / len(vals), 4) if vals else None,
            "share_drift_neg": f(sum(1 for v in vals if v < 0) / len(vals), 4) if vals else None,
        }
    # 止损单常用汇总指标显式字段（便于报告直接引用）
    if name.startswith("INITIAL_STOP"):
        for h in (4, 8):
            seg = out[f"post_exit_t{h}h"]
            seg["stop_continued_adverse_share"] = seg["share_drift_neg"]
            seg["stop_continued_adverse_note"] = "drift_r<0 = 出场后价格继续朝原持仓亏损方向走（如多单止损后继续下跌），越高说明止损方向判断越对"
        out["cost_to_1r_ratio_mean"] = f(_mean([r["cost_to_1r"] for r in rows]), 4)
        out["cost_to_1r_ratio_median"] = f(_median([r["cost_to_1r"] for r in rows]), 4)
        out["price_eq_stop_share"] = f(sum(1 for r in rows if r["price_eq_stop"]) / n, 4)
        out["stop_slippage_r_plus1_median"] = f(_median([r["stop_slippage_r_plus1"] for r in rows]), 3)
    return out


def compute_counterfactual(root=ROOT):
    raw, files, bad = load_main_trades(root, include_nov=False)
    trades, dup_removed = dedupe([r for r in raw if (r.get("ledger_id") or "main") == "main"])
    positions = build_positions(trades)

    # 先扫描 W_full 标的，构建价格序列（从 12-10 起，覆盖所有 W_full 标的与遗留未平仓标的）
    w0 = int(dt.datetime(2026, 12, 19, 0, 0, 0, tzinfo=BJT).timestamp())
    series, px_meta = load_price_series(root, start_day="2026-12-10", end_day="2026-12-26")
    all_kline_max = max((s["last_ts"] for s in series.values() if s["last_ts"]), default=None)
    cutoff_info = compute_data_cutoff(root, last_kline_ts=all_kline_max)

    starts, uniq_starts = scan_process_starts(root)
    r_ts = [t for t in uniq_starts if w0 <= t <= cutoff_info["cutoff_ts"]]
    r1 = r_ts[0] if len(r_ts) >= 1 else int(dt.datetime(2026, 12, 20, 15, 21, 35, tzinfo=UTC).timestamp())
    r2 = r_ts[1] if len(r_ts) >= 2 else int(dt.datetime(2026, 12, 24, 22, 2, 14, tzinfo=UTC).timestamp())

    w_closed = [p for p in positions if p["closed"] and p["entry_time"] and w0 <= p["entry_time"] <= cutoff_info["cutoff_ts"]]

    rows = []
    entry_align_exact = 0
    for p in sorted(w_closed, key=lambda x: x["entry_time"]):
        sinfo = series.get(p["symbol"])
        if not sinfo:
            continue
        ep = p["entry_price"]
        sign = 1.0 if p["side"] == "LONG" else -1.0
        risk_pct = p["stop_pct"] or 0.0
        et = p["entry_time"]
        xt = p["final_kline_ts"] or p["final_ts"]
        if et in sinfo["map"]:
            entry_align_exact += 1
        # 持仓期路径（entry_time <= ts <= exit_kline_ts）
        hold_bars = [(t, c) for t, c in zip(sinfo["ts"], sinfo["close"]) if et <= t <= xt]
        hold_r = [r_mult(p, c) for _, c in hold_bars] if hold_bars else []
        # 扩展路径：max(entry+8h, exit)
        ext_end = max(et + 8 * 3600, xt)
        ext_bars = [(t, c) for t, c in zip(sinfo["ts"], sinfo["close"]) if et <= t <= ext_end]
        ext_r = [r_mult(p, c) for _, c in ext_bars] if ext_bars else []
        ext_full_cov = (sinfo["last_ts"] is not None and ext_end <= sinfo["last_ts"])

        rec = {
            "ledger_id": p["ledger_id"], "position_id": p["position_id"],
            "symbol": p["symbol"], "side": p["side"], "channel": p["channel"],
            "leverage": p["leverage"], "exit_mode": p["exit_mode"], "score": p["score"],
            "reason": p["final_reason"], "entry_time": et, "exit_kline_ts": xt,
            "exit_recorded_at": p["final_ts"], "entry_bjt": p["entry_bjt_min"],
            "exit_bjt": bjt_str(p["final_ts"], "%Y-%m-%d %H:%M"),
            "hold_h_bar": f(p["hold_h_bar"], 2), "hold_h_rec": f(p["hold_h_rec"], 2),
            "net": f(p["net_full"], 4), "gross": f(p["gross"], 4), "cost": f(p["cost"], 4),
            "realized_r": f(p["realized_r"], 4),             "mfe_r_book": p["mfe_r"],
            "mfe_r_book_raw": p["mfe_r"], "stop_pct": p["stop_pct"],
            "q2_bars_in_hold": sum(1 for t in sinfo["ts"] if et < t <= xt and sinfo["quads"].get(t) == "Q2"),
            "entry_price": ep, "exit_fill_price": p["final_price"],
            "initial_stop_price": p["initial_stop_price"],
            "final_stop_price": p["final_stop_price"],
            "stop_price_changed_vs_open": (p["final_stop_price"] is not None and p["initial_stop_price"] is not None
                                           and abs(p["final_stop_price"] - p["initial_stop_price"]) > 1e-9),
            "final_stop_move_pct": f(p["final_stop_move_pct"], 6),
            "stop_is_breakeven_like": bool(p["final_stop_move_pct"] is not None and p["final_stop_move_pct"] > 0),
            "price_eq_stop": (p["final_price"] is not None and p["final_stop_price"] is not None
                              and abs(p["final_price"] - p["final_stop_price"]) <= 1e-9),
            "price_stop_diff_bps": (f(abs(p["final_price"] - p["final_stop_price"]) / p["final_stop_price"] * 1e4, 4)
                                    if (p["final_price"] is not None and p["final_stop_price"]) else None),
            "cost_to_1r": (p["cost"] / p["risk_1r_usdt"] if p["risk_1r_usdt"] > 0 else None),
            "stop_slippage_r_plus1": (p["realized_r"] + 1.0 if p["realized_r"] is not None else None),
            "partial_reduces": p["partial_reduces"],
            "leg_reasons": [lg["reason"] for lg in p["legs"] if lg["ev"] == "PAPER_REDUCE"],
            "hold_mae_r": f(min(hold_r), 4) if hold_r else None,
            "hold_mfe_r": f(max(hold_r), 4) if hold_r else None,
            "hold_n_bars": len(hold_bars),
            "ext_mae_r": f(min(ext_r), 4) if ext_r else None,
            "ext_mfe_r": f(max(ext_r), 4) if ext_r else None,
            "ext_full_coverage": ext_full_cov,
        }
        # 内部浮点精度字段供汇总用（写 JSON 时剔除）
        rec["_hold_mae"] = min(hold_r) if hold_r else None
        rec["_hold_mfe"] = max(hold_r) if hold_r else None
        rec["_ext_mae"] = min(ext_r) if ext_r else None
        rec["_ext_mfe"] = max(ext_r) if ext_r else None
        rec["hold_mae_r"] = rec["_hold_mae"]
        rec["hold_mfe_r"] = rec["_hold_mfe"]
        rec["ext_mae_r"] = rec["_ext_mae"]
        rec["ext_mfe_r"] = rec["_ext_mfe"]

        # 入场锚点 T+2/4/8h
        for h in (2, 4, 8):
            target = et + h * 3600
            px_v, how = bar_at(sinfo, target)
            rec[f"entry_t{h}h_r"] = f(r_mult(p, px_v), 4) if px_v is not None else None
            rec[f"entry_t{h}h_r_raw"] = r_mult(p, px_v) if px_v is not None else None
            rec[f"entry_t{h}h_source"] = how

        # 出场锚点 T+2/4/8h（基于 exit_kline_ts；同时计算 recorded_at 锚点差作对照）
        for h in (2, 4, 8):
            target = xt + h * 3600
            px_v, how = bar_at(sinfo, target)
            drift_r = None
            r_fe = None
            if px_v is not None and p["final_price"]:
                drift_r = sign * (px_v - p["final_price"]) / ep / risk_pct
                r_fe = r_mult(p, px_v)
            rec[f"post_exit_t{h}h_drift_r"] = drift_r
            rec[f"post_exit_t{h}h_r_from_entry"] = r_fe
            rec[f"post_exit_t{h}h_drift_pct_from_exit"] = (sign * (px_v - p["final_price"]) / p["final_price"] * 100
                                                           if (px_v is not None and p["final_price"]) else None)
            rec[f"post_exit_t{h}h_source"] = how
            target_rec = (p["final_ts"] or xt) + h * 3600
            px_r, _ = bar_at(sinfo, target_rec)
            rec[f"post_exit_rec_t{h}h_drift_r"] = (sign * (px_r - p["final_price"]) / ep / risk_pct
                                                   if (px_r is not None and p["final_price"]) else None)
        # 赢家 MFE>0.5R 子集标记（两种 MFE 口径）
        rec["mfe_hold_px_ge_0_5r"] = (rec["hold_mfe_r"] is not None and rec["hold_mfe_r"] > 0.5)
        rec["mfe_book_ge_0_5r"] = (p["mfe_r"] is not None and p["mfe_r"] > 0.5)

        # 汇总用内部精度映射
        for h in (2, 4, 8):
            rec[f"entry_t{h}h_r"] = rec[f"entry_t{h}h_r_raw"]
        rows.append(rec)

    # 为窗口打标签（S1/S2/S3 按 entry_time 切分 W_full；W_sun 变体另算）
    w_sun_ts = int(dt.datetime(2026, 12, 20, 0, 0, 0, tzinfo=BJT).timestamp())
    for r in rows:
        et = r["entry_time"]
        r["subwindow"] = "S1" if et < r1 else ("S2" if et < r2 else "S3")

    def all_segments(subset):
        specs = [
            ("INITIAL_STOP_ALL", lambda r: r["reason"] == "INITIAL_STOP_HIT"),
            ("INITIAL_STOP_TRUE_INITIAL", lambda r: r["reason"] == "INITIAL_STOP_HIT" and not r["stop_is_breakeven_like"]),
            ("INITIAL_STOP_BREAKEVEN_LIKE", lambda r: r["reason"] == "INITIAL_STOP_HIT" and r["stop_is_breakeven_like"]),
            ("COST_BREAKEVEN_TIMEOUT", lambda r: r["reason"] == "COST_BREAKEVEN_TIMEOUT"),
            ("Q4_DEFENSIVE_EXIT", lambda r: r["reason"] == "Q4_DEFENSIVE_EXIT"),
            ("BREAKEVEN_STOP_HIT", lambda r: r["reason"] == "BREAKEVEN_STOP_HIT"),
            ("TP2_HIT", lambda r: r["reason"] == "TP2_HIT"),
            ("TP3_HIT", lambda r: r["reason"] == "TP3_HIT"),
            ("MAX_HOLD_EXIT", lambda r: r["reason"] == "MAX_HOLD_EXIT"),
            ("NET_WINNERS", lambda r: r["net"] > 0),
            ("NET_WINNERS_MFE_HOLD_GT_0_5R", lambda r: r["net"] > 0 and r["mfe_hold_px_ge_0_5r"]),
            ("NET_WINNERS_MFE_BOOK_GT_0_5R", lambda r: r["net"] > 0 and r["mfe_book_ge_0_5r"]),
            ("BREAKEVEN_STOP_OR_POS", lambda r: r["reason"] == "BREAKEVEN_STOP_HIT" or r["net"] > 0),
            ("ALL_LOSERS_NET_LE_0", lambda r: r["net"] <= 0),
            ("ALL", lambda r: True),
        ]
        out = {}
        for name, pred in specs:
            g = [r for r in subset if pred(r)]
            # summarize_segment 返回 dict；取其内部值（保持精度字段一致）
            if not g:
                out[name] = {"n": 0}
            else:
                s = summarize_segment(g, name)
                # summarize_segment 使用 r["hold_mae_r"] 等（上面已写回原始浮点）与 realized_r 四位小数；可接受
                out[name] = s
        return out

    by_window = {
        "W_full": all_segments(rows),
        "S1": all_segments([r for r in rows if r["subwindow"] == "S1"]),
        "S2": all_segments([r for r in rows if r["subwindow"] == "S2"]),
        "S3": all_segments([r for r in rows if r["subwindow"] == "S3"]),
        "W_sun": all_segments([r for r in rows if r["entry_time"] >= w_sun_ts]),
    }

    # 止损 MFE 到过 1R 后又止损、MAE<=-1R 等交叉校验（仅持仓期 close 路径）
    stops_all = [r for r in rows if r["reason"] == "INITIAL_STOP_HIT"]
    stops_true = [r for r in stops_all if not r["stop_is_breakeven_like"]]
    cross = {
        "all_stop_n": len(stops_all),
        "true_initial_stop_n": len(stops_true),
        "breakeven_like_stop_n": len(stops_all) - len(stops_true),
        "true_initial_stop_reached_1r_then_stopped_n": sum(1 for r in stops_true if (r["hold_mfe_r"] or 0) >= 1.0),
        "all_stop_reached_1r_then_stopped_n": sum(1 for r in stops_all if (r["hold_mfe_r"] or 0) >= 1.0),
        "all_stop_mfe_ge_0_5r_n": sum(1 for r in stops_all if (r["hold_mfe_r"] or 0) >= 0.5),
        "mfe_book_vs_hold_px": {
            "n": sum(1 for r in rows if r["mfe_r_book"] is not None and r["hold_mfe_r"] is not None),
            "median_abs_diff_r": f(_median([abs(r["mfe_r_book"] - r["hold_mfe_r"]) for r in rows if r["mfe_r_book"] is not None and r["hold_mfe_r"] is not None]), 3),
            "share_book_ge_px": f(sum(1 for r in rows if r["mfe_r_book"] is not None and r["hold_mfe_r"] is not None and r["mfe_r_book"] >= r["hold_mfe_r"] - 1e-9) / max(1, sum(1 for r in rows if r["mfe_r_book"] is not None and r["hold_mfe_r"] is not None)), 3),
            "note": "账本 max_favorable_r_observed 基于 K 线 high/low 极值（_update_best_price），此处 close 路径 MFE 仅基于 15m 收盘价，故账本 MFE 通常不小于 close MFE",
        },
        "entry_kline_exact_match_n": entry_align_exact,
        "entry_kline_exact_match_total": len(rows),
    }

    # 清理内部重复字段（entry_t*h_r_raw 冗余但保留 source；移除 *_raw 减少体积，保留浮点足够精度 6 位）
    clean_rows = []
    for r in rows:
        c = {k: v for k, v in r.items() if not k.endswith("_raw") and k not in ("mfe_r_book_raw",)}
        for h in (2, 4, 8):
            if c.get(f"entry_t{h}h_r") is not None:
                c[f"entry_t{h}h_r"] = round(c[f"entry_t{h}h_r"], 4)
            if c.get(f"post_exit_t{h}h_drift_r") is not None:
                c[f"post_exit_t{h}h_drift_r"] = round(c[f"post_exit_t{h}h_drift_r"], 4)
        clean_rows.append(c)

    return {
        "window": {
            "w0_ts": w0, "w0_utc": utc_str(w0), "w0_bjt": bjt_str(w0),
            "r1_ts": r1, "r1_utc": utc_str(r1), "r1_bjt": bjt_str(r1),
            "r2_ts": r2, "r2_utc": utc_str(r2), "r2_bjt": bjt_str(r2),
            "w_sun_ts": w_sun_ts, "w_sun_bjt": bjt_str(w_sun_ts),
            "s1": f"[{bjt_str(w0)}, {bjt_str(r1)}) BJT (entry_time)",
            "s2": f"[{bjt_str(r1)}, {bjt_str(r2)}) BJT (entry_time)",
            "s3": f"[{bjt_str(r2)}, {cutoff_info['cutoff_bjt']} BJT] (entry_time)",
            "cutoff": cutoff_info,
            "n_closed_w_full": len(rows),
        },
        "method": {
            "price_source": "decisions.jsonl kline.close（15m 收盘价，不含盘中 high/low）",
            "time_key": "kline.timestamp（与 paper_trades.entry_time / CLOSE.timestamp 对齐）；非 decisions.timestamp（处理时刻）",
            "mae_mfe_paths": ["hold：仅持仓期 [entry_time, exit_kline_ts]", "ext：截至 max(entry_time+8h, exit_kline_ts)，均值仅用完整覆盖子集"],
            "anchor_entry": "entry_time + {2,4,8}*3600",
            "anchor_exit": "PAPER_CLOSE.timestamp (exit_kline_ts) + {2,4,8}*3600；另给 recorded_at 锚点字段",
            "coverage_rule": "target_ts <= 该标的最后 kline_ts 且存在 K 线（±450s 容差内近似标记 source）才计入该期限均值；否则剔除并记 excluded_n",
            "r_unit": "1R = initial_notional * stop_pct（USDT）；价格 R = side_sign*(price-entry_price)/(entry_price*stop_pct)",
            "stop_price_eq_note": "账本 _close_fraction 在止损触发时以 position.stop_price 作为成交价（paper_trading.py:417），故 price==stop_price 为模型设定；价差滑点另按固定 slippage_bps=5 计入成本，不含跳空缺口冲击",
        },
        "data_quality": {
            "trade_rows_raw_dec": len(raw), "trade_rows_dedup_main": len(trades),
            "duplicate_rows_removed_main": dup_removed, "bad_json_lines": bad,
            "price_series_symbols": len(series), "price_meta": px_meta,
        },
        "process_starts_scanned": starts,
        "process_start_unique_ts": uniq_starts,
        "cross_checks": cross,
        "by_window": by_window,
        "rows": clean_rows,
    }


def main():
    ap = argparse.ArgumentParser(description="周度反事实路径（2026-12-19 BJT 起）")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--out", default=os.path.join(ROOT, "reports", "analysis", "weekly_20261226",
                                                 "counterfactual_20261219_20261226.json"))
    args = ap.parse_args()
    res = compute_counterfactual(os.path.abspath(args.root))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print(json.dumps({
        "out": os.path.abspath(args.out),
        "cutoff_utc": res["window"]["cutoff"]["cutoff_utc"],
        "cutoff_bjt": res["window"]["cutoff"]["cutoff_bjt"],
        "n_rows": len(res["rows"]),
        "w_full_stop_true": res["by_window"]["W_full"]["INITIAL_STOP_TRUE_INITIAL"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
