"""2026-12-20 策略优化闭环：共享装载器（只读 logs/，不改运行时状态）。"""
from __future__ import annotations

import collections
import datetime as dt
import glob
import hashlib
import json
import os
from typing import Any, Iterable, Mapping

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
LOG_DIRS = [
    d
    for d in sorted(glob.glob(os.path.join(ROOT, "logs", "2026-12", "2026-12-*")))
    if os.path.basename(d) >= "2026-12-12"
]
RESTART_TS = 1797073402  # 2026-12-12 11:03:22 UTC
#: 12-12 窗口封口上界（左闭右开 [RESTART_TS, WINDOW_12_12_END_TS)）：2026-12-20 07:00:00 UTC。
#: 12-20 基线报告生成于 2026-12-20T15:10:01Z，当时最后一笔已平仓窗口内开仓为第 43 笔
#: （entry_time=1797743700，2026-12-20T05:15:00Z）；下一笔开仓 entry_time=1797777900（14:45 UTC）。
#: 该封口保证历史基线 43 笔、net_full=+0.246784、31 个 symbol|utc_day 簇不随后续日志追加而漂移。
WINDOW_12_12_END_TS = 1797750000
UTC = dt.timezone.utc
BJT = dt.timezone(dt.timedelta(hours=8))

PAPER_TRADE_EVENTS = ("PAPER_OPEN", "PAPER_CLOSE", "PAPER_REDUCE")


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
            except Exception:
                continue
    return out


def load_days(rel: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for d in LOG_DIRS:
        out.extend(load_jsonl(os.path.join(d, rel)))
    return out


def dedupe(rows: Iterable[Mapping[str, Any]], keyfn) -> list[Mapping[str, Any]]:
    seen: set = set()
    out: list[Mapping[str, Any]] = []
    for r in rows:
        k = keyfn(r)
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


def trade_key(r: Mapping[str, Any]):
    return (
        r.get("ledger_id"),
        r.get("position_id"),
        r.get("event"),
        r.get("recorded_at"),
        r.get("fraction"),
        r.get("reason"),
    )


def f(x: Any, nd: int = 2):
    if x is None:
        return None
    try:
        return round(float(x), nd)
    except (TypeError, ValueError):
        return None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_positions(trades: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """按 (ledger_id, position_id) 聚合持仓，口径与 restart_attribution_* 一致。"""
    pos: "collections.OrderedDict[tuple, dict[str, Any]]" = collections.OrderedDict()
    for t in trades:
        pid = t.get("position_id")
        if not pid:
            continue
        key = (t.get("ledger_id") or "main", pid)
        p = pos.setdefault(
            key,
            {
                "position_id": pid,
                "ledger_id": t.get("ledger_id"),
                "symbol": t.get("symbol"),
                "side": t.get("side"),
                "quadrant": t.get("source_quadrant"),
                "channel": t.get("entry_channel"),
                "entry_time": t.get("entry_time"),
                "entry_price": t.get("entry_price"),
                "notional": None,
                "leverage": t.get("leverage"),
                "score": t.get("score"),
                "stop_pct": t.get("stop_pct"),
                "stop_price": None,
                "exit_price": None,
                "exit_mode": t.get("exit_mode"),
                "net_full": 0.0,
                "gross": 0.0,
                "fees": 0.0,
                "entry_cost": 0.0,
                "fee_close": 0.0,
                "slippage_close": 0.0,
                "mfe_r": None,
                "partial_reduces": 0,
                "partial_pnl": 0.0,
                "legs": [],
                "final_reason": None,
                "final_ts": None,
                "final_bar_ts": None,
                "closed": False,
                "experiment_id": t.get("experiment_id"),
                "cost_source": t.get("cost_source"),
                "fee_bps": t.get("fee_bps"),
                "slippage_bps": t.get("slippage_bps"),
            },
        )
        if t.get("notional"):
            p["notional"] = max(p["notional"] or 0, t["notional"])
        if t.get("score") is not None:
            p["score"] = t["score"]
        if t.get("max_favorable_r_observed") is not None:
            p["mfe_r"] = max(p["mfe_r"] or 0, t["max_favorable_r_observed"])
        if t.get("stop_price") is not None:
            p["stop_price"] = t.get("stop_price")
        ev = t.get("event")
        if ev in ("PAPER_CLOSE", "PAPER_REDUCE"):
            p["net_full"] += t.get("net_pnl_full") or 0.0
            p["gross"] += t.get("gross_pnl") or 0.0
            p["fees"] += (t.get("fee") or 0.0) + (t.get("slippage") or 0.0) + (t.get("entry_cost") or 0.0)
            p["entry_cost"] += t.get("entry_cost") or 0.0
            p["fee_close"] += t.get("fee") or 0.0
            p["slippage_close"] += t.get("slippage") or 0.0
            p["legs"].append(
                {
                    "ev": ev,
                    "pnl": f(t.get("net_pnl_full")),
                    "gross": f(t.get("gross_pnl")),
                    "reason": t.get("reason"),
                    "frac": t.get("fraction"),
                    "ts": t.get("recorded_at"),
                    "bar_ts": t.get("timestamp"),
                    "price": t.get("price"),
                    "stop_price": t.get("stop_price"),
                }
            )
            if ev == "PAPER_REDUCE":
                p["partial_reduces"] += 1
                p["partial_pnl"] += t.get("net_pnl_full") or 0.0
            else:
                p["closed"] = True
                p["final_reason"] = t.get("reason")
                p["final_ts"] = t.get("recorded_at")
                p["final_bar_ts"] = t.get("timestamp")
                p["exit_price"] = t.get("price")
                if t.get("stop_price") is not None:
                    p["stop_price"] = t.get("stop_price")
    out: list[dict[str, Any]] = []
    for p in pos.values():
        if p["final_ts"] and p["entry_time"]:
            p["hold_h"] = f((p["final_ts"] - p["entry_time"]) / 3600.0)
            risk = (p["notional"] or 0) * (p["stop_pct"] or 0)
            p["risk_usdt"] = risk
            p["realized_r"] = f(p["net_full"] / risk, 3) if risk > 0 else None
        else:
            p["hold_h"] = None
            p["risk_usdt"] = (p["notional"] or 0) * (p["stop_pct"] or 0)
            p["realized_r"] = None
        p["entry_bjt"] = (
            dt.datetime.fromtimestamp(p["entry_time"], BJT).strftime("%m-%d %H:%M")
            if p["entry_time"]
            else None
        )
        p["exit_bjt"] = (
            dt.datetime.fromtimestamp(p["final_ts"], BJT).strftime("%m-%d %H:%M")
            if p["final_ts"]
            else None
        )
        p["entry_utc_day"] = (
            dt.datetime.fromtimestamp(p["entry_time"], UTC).strftime("%Y-%m-%d")
            if p["entry_time"]
            else None
        )
        p["closure_residual"] = p["gross"] - p["fees"] - p["net_full"]
        out.append(p)
    return out


def window_positions(root: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """返回 12-12 窗口内开仓且已平仓的持仓 + 原始数据统计。"""
    log_dirs = LOG_DIRS
    if root is not None:
        base = os.path.join(root, "logs", "2026-12")
        log_dirs = [
            d
            for d in sorted(glob.glob(os.path.join(base, "2026-12-*")))
            if os.path.basename(d) >= "2026-12-12"
        ]
    raw: list[dict[str, Any]] = []
    for d in log_dirs:
        raw.extend(load_jsonl(os.path.join(d, "paper_trades.jsonl")))
    trades = dedupe(raw, trade_key)
    # 封口纪律：不仅按 entry_time 切窗口，事件腿本身也必须 record 在封口时点之前。
    # 否则历史窗口内开仓、封口之后才平仓的仓位，会把封口后追加的平仓腿混入窗口统计。
    sealed_trades = [
        r for r in trades
        if (r.get("recorded_at") if r.get("recorded_at") is not None else r.get("timestamp") or 0) < WINDOW_12_12_END_TS
    ]
    allpos = build_positions(sealed_trades)
    win = [
        p for p in allpos
        if p["closed"] and p["entry_time"] and RESTART_TS <= p["entry_time"] < WINDOW_12_12_END_TS
    ]
    pre = [p for p in allpos if p["closed"] and p["entry_time"] and p["entry_time"] < RESTART_TS]
    post_window = [
        p for p in allpos if p["closed"] and p["entry_time"] and p["entry_time"] >= WINDOW_12_12_END_TS
    ]
    opened = [p for p in allpos if not p["closed"]]
    stats = {
        "rows_raw": len(raw),
        "rows_deduped": len(trades),
        "duplicates_removed": len(raw) - len(trades),
        "events_after_window_seal_excluded": len(trades) - len(sealed_trades),
        "positions_total": len(allpos),
        "window_start_ts": RESTART_TS,
        "window_end_ts": WINDOW_12_12_END_TS,
        "window_closed": len(win),
        "pre_restart_closed": len(pre),
        "post_window_closed": len(post_window),
        "open": len(opened),
        "pre_restart_detail": [
            {"position_id": p["position_id"], "symbol": p["symbol"], "entry_bjt": p["entry_bjt"],
             "net": f(p["net_full"]), "reason": p["final_reason"]}
            for p in pre
        ],
        "open_detail": [
            {"position_id": p["position_id"], "symbol": p["symbol"], "entry_bjt": p["entry_bjt"],
             "partial_reduces": p["partial_reduces"]}
            for p in opened
        ],
    }
    return win, stats


def load_price_series() -> dict[str, list[tuple[int, float]]]:
    """从 decisions.jsonl 的 15m kline close 重建每个标的的价格序列。"""
    px: dict[str, dict[int, float]] = collections.defaultdict(dict)
    for d in LOG_DIRS:
        for r in load_jsonl(os.path.join(d, "decisions.jsonl")):
            sym, ts, close = r.get("symbol"), r.get("timestamp"), (r.get("kline") or {}).get("close")
            if not sym or not ts or not close:
                continue
            px[sym][int(ts)] = float(close)
    return {s: sorted(v.items()) for s, v in px.items()}
