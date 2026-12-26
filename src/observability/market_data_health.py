"""R-18/R-19 market data health shadow evaluation (offline, standard library only).

Shadow stage contract:
- This module NEVER places orders, cancels orders, or alters position exits. It only
  emits a closed-set ``status`` plus ``would_reject`` and ``hard_gate_applied=False``.
- A future hard data gate (which MUST bump ``DATA_GATE_VERSION`` to a hard-gate version)
  may only intercept NEW entries (DIRECT/PROBE). It must NEVER wrap or block the
  ``_update_position`` exit path, and STALE/GAP historical samples must never be
  silently deleted from research or backtest datasets.
"""

from __future__ import annotations

from typing import Any, Mapping

MARKET_DATA_STATUSES = frozenset(
    {"LIVE", "STALE", "GAP", "INSUFFICIENT_HISTORY", "DEGRADED_CACHE"}
)
DATA_GATE_VERSION = "market-data-shadow-v1"


def _get_field(bar: Any, name: str, default: Any = None) -> Any:
    if isinstance(bar, Mapping):
        return bar.get(name, default)
    return getattr(bar, name, default)


def _bar_open_ts(bar: Any) -> float | int | None:
    ts = _get_field(bar, "timestamp")
    if ts is None:
        ts = _get_field(bar, "open_time")
    return ts


def evaluate_market_data_health(
    bars_15m,
    *,
    now_ts: int,
    interval_s: int = 900,
    post_close_delay_s: float = 10.0,
    network_margin_s: float = 90.0,
    required_warmup_bars: int | None = None,
    cache_fallback: bool = False,
    reject_on_degraded_cache: bool = True,
    expect_contiguous: bool = True,
    tolerance_ratio: float = 0.05,
) -> dict:
    """Evaluate 15m bar health against a close+delay+margin visibility window.

    Staleness is NOT a wall-clock quarter-hour check: a bar is expected visible only
    after its close plus post-close delay plus network margin has elapsed.
    """
    if interval_s <= 0:
        raise ValueError("interval_s must be positive")

    bars_list = list(bars_15m or [])
    n_bars = len(bars_list)
    raw_ts = [_bar_open_ts(b) for b in bars_list]
    ts_list = [t for t in raw_ts if t is not None]
    n_valid_ts = len(ts_list)

    duplicate_timestamps = n_valid_ts - len(set(ts_list))
    out_of_order = any(b < a for a, b in zip(ts_list, ts_list[1:]))
    sorted_unique_ts = sorted(set(ts_list))
    internal_gap = expect_contiguous and any(
        (b - a) != interval_s for a, b in zip(sorted_unique_ts, sorted_unique_ts[1:])
    )
    has_gap = bool(
        expect_contiguous and (internal_gap or duplicate_timestamps > 0 or out_of_order)
    )

    last_open = max(ts_list) if ts_list else None
    elapsed_close = now_ts - post_close_delay_s - network_margin_s
    expected_latest_open = (int(elapsed_close) // interval_s) * interval_s
    is_stale = bool(last_open is not None and last_open < expected_latest_open)

    no_bars = n_bars == 0
    warmup_short = (
        required_warmup_bars is not None and n_valid_ts < required_warmup_bars
    )
    is_insufficient = no_bars or warmup_short

    # Main status priority: INSUFFICIENT_HISTORY -> GAP -> STALE -> DEGRADED_CACHE -> LIVE.
    if is_insufficient:
        status = "INSUFFICIENT_HISTORY"
    elif has_gap:
        status = "GAP"
    elif is_stale:
        status = "STALE"
    elif cache_fallback:
        status = "DEGRADED_CACHE"
    else:
        status = "LIVE"

    reason_codes: list[str] = [status]
    if no_bars:
        reason_codes.append("NO_BARS")
    if warmup_short and not no_bars:
        reason_codes.append("WARMUP_BARS_INSUFFICIENT")
    if has_gap:
        if "GAP" not in reason_codes:
            reason_codes.append("GAP")
        if internal_gap:
            reason_codes.append("NON_CONTIGUOUS_BARS")
        if duplicate_timestamps:
            reason_codes.append("DUPLICATE_TIMESTAMPS")
        if out_of_order:
            reason_codes.append("OUT_OF_ORDER_BARS")
    if is_stale and "STALE" not in reason_codes:
        reason_codes.append("STALE")
    if cache_fallback and "DEGRADED_CACHE" not in reason_codes:
        # Surface cache fallback as a sub-status even when a higher-priority state wins.
        reason_codes.append("DEGRADED_CACHE")

    # Volume / quote-volume consistency check.
    qv_present_n = sum(1 for b in bars_list if _get_field(b, "quote_volume") is not None)
    if n_bars == 0 or qv_present_n == 0:
        quote_volume_status = "NOT_RECORDED"
    elif qv_present_n == n_bars:
        quote_volume_status = "OBSERVED"
    else:
        quote_volume_status = "PARTIAL"

    mismatch_n = 0
    for b in bars_list:
        qv = _get_field(b, "quote_volume")
        if qv is None:
            continue
        base_v = _get_field(b, "volume")
        close_v = _get_field(b, "close")
        if base_v is None or close_v is None:
            mismatch_n += 1
            continue
        expected_qv = base_v * close_v
        if expected_qv > 0:
            if abs(qv - expected_qv) / expected_qv > tolerance_ratio:
                mismatch_n += 1
        else:
            # e.g. base_volume == 0 with quote_volume > 0 is anomalous
            if base_v <= 0 and qv > 0:
                mismatch_n += 1
            elif abs(qv - expected_qv) > tolerance_ratio * max(1.0, abs(expected_qv)):
                mismatch_n += 1

    volume_quote_consistent = mismatch_n == 0
    if not volume_quote_consistent:
        reason_codes.append("VOLUME_QUOTE_MISMATCH")

    would_reject = (
        not volume_quote_consistent
        or status in {"STALE", "GAP", "INSUFFICIENT_HISTORY"}
        or (status == "DEGRADED_CACHE" and bool(reject_on_degraded_cache))
    )

    return {
        "data_gate_version": DATA_GATE_VERSION,
        "status": status,
        "reason_codes": reason_codes,
        "would_reject": bool(would_reject),
        "hard_gate_applied": False,
        "last_bar_open_ts": last_open,
        "expected_latest_open_ts": expected_latest_open,
        "bar_age_seconds": (now_ts - last_open) if last_open is not None else None,
        "stale_tolerance_seconds": post_close_delay_s + network_margin_s + interval_s,
        "n_bars": n_bars,
        "duplicate_timestamps": duplicate_timestamps,
        "out_of_order": out_of_order,
        "quote_volume_status": quote_volume_status,
        "volume_quote_consistent": volume_quote_consistent,
        "volume_quote_check": {
            "checked_n": qv_present_n,
            "mismatch_n": mismatch_n,
            "quote_volume_status": quote_volume_status,
        },
    }
