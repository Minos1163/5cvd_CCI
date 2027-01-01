"""同标的滚动止损冷却：逐笔回放与边界判定（任务书 §9.5 / §13.5）。"""
from __future__ import annotations

import datetime as dt
import os
from typing import Any, Mapping, Sequence

try:
    from .common import BJT, LOG_DIRS, WINDOW_12_12_END_TS, f, load_jsonl
except ImportError:
    from common import BJT, LOG_DIRS, WINDOW_12_12_END_TS, f, load_jsonl  # type: ignore[no-redef]

REASON_CODE = "SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN"
WINDOW_HOURS = 48
COOLDOWN_HOURS = 24
STOP_THRESHOLD = 2


def cooldown_decision(
    *,
    stop_timestamps: Sequence[int],
    entry_ts: int,
    window_hours: float = WINDOW_HOURS,
    cooldown_hours: float = COOLDOWN_HOURS,
    threshold: int = STOP_THRESHOLD,
) -> dict[str, Any]:
    """纯函数：复刻 `_rolling_initial_stop_cooldown_active` 的口径（无 side 维度）。

    回看窗是闭区间 [entry - window, entry]；触发条件是计数 >= threshold 且
    entry < 最新止损 + cooldown（严格小于，边界时刻不触发）。
    """
    window_sec = int(window_hours * 3600)
    cooldown_sec = int(cooldown_hours * 3600)
    since = int(entry_ts) - window_sec
    in_window = [int(t) for t in stop_timestamps if since <= int(t) <= int(entry_ts)]
    if len(in_window) < max(1, int(threshold)):
        return {
            "triggered": False,
            "reason_code": None,
            "count_48h": len(in_window),
            "latest_stop_ts": max(in_window) if in_window else None,
            "latest_stop_bjt": dt.datetime.fromtimestamp(max(in_window), BJT).strftime("%m-%d %H:%M") if in_window else None,
        }
    latest = max(in_window)
    triggered = int(entry_ts) < latest + cooldown_sec
    return {
        "triggered": triggered,
        "reason_code": REASON_CODE if triggered else None,
        "count_48h": len(in_window),
        "latest_stop_ts": latest,
        "latest_stop_bjt": dt.datetime.fromtimestamp(latest, BJT).strftime("%m-%d %H:%M"),
    }


def build_cooldown_audit(positions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    stops_by_symbol: dict[str, list[int]] = {}
    for p in positions:
        if p.get("final_reason") == "INITIAL_STOP_HIT":
            ts = p.get("final_bar_ts") or p.get("final_ts")
            if ts is not None:
                stops_by_symbol.setdefault(str(p.get("symbol")), []).append(int(ts))
    rows = []
    for p in sorted(positions, key=lambda x: int(x.get("entry_time") or 0)):
        symbol = str(p.get("symbol"))
        entry_ts = int(p.get("entry_time") or 0)
        decision = cooldown_decision(stop_timestamps=stops_by_symbol.get(symbol, []), entry_ts=entry_ts)
        rows.append(
            {
                "position_id": p.get("position_id"),
                "symbol": symbol,
                "entry_bjt": p.get("entry_bjt"),
                "entry_ts": entry_ts,
                "count_48h_before_entry": decision["count_48h"],
                "latest_stop_bjt": decision["latest_stop_bjt"],
                "triggered": decision["triggered"],
                "reason_code": decision["reason_code"],
                "net": f(p.get("net_full")),
            }
        )
    # 运行时 gate_rejections 中的实际原因码计数
    gate_counts: dict[str, int] = {}
    for d in LOG_DIRS:
        for r in load_jsonl(os.path.join(d, "gate_rejections.jsonl")):
            ts = r.get("timestamp")
            if not isinstance(ts, (int, float)) or ts < 1797073402 or ts >= WINDOW_12_12_END_TS:
                continue
            for token in str(r.get("reasons") or "").split("|"):
                if token in (REASON_CODE, "SYMBOL_POST_INITIAL_STOP_COOLDOWN"):
                    gate_counts[token] = gate_counts.get(token, 0) + 1

    # 若收紧为"任意一次止损后 48h 内同标的禁止入场"：被拦信号净影响（含 BTW 12-20 01:00）
    blocked = []
    for p in sorted(positions, key=lambda x: int(x.get("entry_time") or 0)):
        symbol = str(p.get("symbol"))
        entry_ts = int(p.get("entry_time") or 0)
        prior = [t for t in stops_by_symbol.get(symbol, []) if entry_ts - WINDOW_HOURS * 3600 <= t <= entry_ts]
        if prior:
            blocked.append(
                {
                    "position_id": p.get("position_id"),
                    "symbol": symbol,
                    "entry_bjt": p.get("entry_bjt"),
                    "prior_stop_bjt": dt.datetime.fromtimestamp(max(prior), BJT).strftime("%m-%d %H:%M"),
                    "net": f(p.get("net_full")),
                }
            )
    return {
        "status": "PASS" if all(r["count_48h_before_entry"] < 2 for r in rows) and not any(r["triggered"] for r in rows) else "FAIL",
        "reason_code": "COOLDOWN_REPLAY_OK" if all(r["count_48h_before_entry"] < 2 for r in rows) else "COOLDOWN_TRIGGERED_UNEXPECTEDLY",
        "rule": {
            "window_hours": WINDOW_HOURS,
            "cooldown_hours": COOLDOWN_HOURS,
            "stop_threshold": STOP_THRESHOLD,
            "reason_code": REASON_CODE,
            "side_dimension": "NONE",
            "anchor": "candidate_entry_timestamp_backward_48h",
        },
        "n_trades": len(rows),
        "max_count_48h_before_entry": max((r["count_48h_before_entry"] for r in rows), default=0),
        "triggered_count": sum(1 for r in rows if r["triggered"]),
        "gate_rejection_counts": gate_counts,
        "rows": rows,
        "tightened_rule_impact": {
            "rule": "any_initial_stop_within_48h_blocks_reentry",
            "blocked_n": len(blocked),
            "blocked_net_sum": f(sum(float(b["net"]) for b in blocked), 2),
            "blocked_rows": blocked,
            "note": "收紧前必须看被拦盈利单净影响；BTW 12-20 01:00 +25.86 会被该口径拦掉",
        },
    }
