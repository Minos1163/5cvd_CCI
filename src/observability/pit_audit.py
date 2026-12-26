"""R-21a PIT (point-in-time), unit, and warmup audit helpers.

Rolling quantile note: a rolling quantile computed only from bars <= t-1 (strictly
prior to t) is NOT lookahead bias, even though its window moves and may exhibit
distribution drift. Rolling self-referential diagnostics should be reported
separately from static-threshold drift diagnostics; do NOT replace a rolling
reference with an unvalidated hard-coded threshold merely to eliminate self-reference.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

UNIT_CONTRACT = {
    "price": "USDT_per_base_asset",
    "quantity": "base_asset",
    "quote_volume": "USDT",
    "notional": "USDT",
    "fee_rate_bps": "bps_of_notional",
    "return_pct": "fraction_not_percent_number",
    "contract_unit_note": (
        "Binance USDT-margined perpetual quantity is measured in base asset units "
        "(币/base 数量); exchange contracts (张) and base coins must not be mixed "
        "without explicit contract-size conversion."
    ),
}

_UNIT_FIELDS = (
    "price",
    "quantity",
    "quote_volume",
    "notional",
    "fee_rate_bps",
    "return_pct",
)


def _bar_ts(bar: Any) -> Any:
    if isinstance(bar, Mapping):
        ts = bar.get("timestamp")
        if ts is None:
            ts = bar.get("open_time")
        return bar.get("ts") if ts is None else ts
    ts = getattr(bar, "timestamp", None)
    if ts is None:
        ts = getattr(bar, "open_time", None)
    return getattr(bar, "ts", None) if ts is None else ts


def _bar_close(bar: Any) -> float:
    val = bar.get("close", 1.0) if isinstance(bar, Mapping) else getattr(bar, "close", 1.0)
    try:
        return float(val)
    except (TypeError, ValueError):
        return 1.0


def filter_closed_bars(bars, as_of_ts: int, interval_s: int) -> list:
    """Keep only bars fully closed and available at ``as_of_ts`` (original order).

    A bar with open time ``t`` and period ``interval_s`` closes at ``t + interval_s``;
    it is visible at ``as_of_ts`` iff ``t + interval_s <= as_of_ts``. This also drops
    every future bar with ``t >= as_of_ts``.
    """
    return [b for b in bars if (_bar_ts(b) is not None and _bar_ts(b) + interval_s <= as_of_ts)]


def _make_polluted_bar(template: Any, new_ts: int) -> dict:
    if isinstance(template, Mapping):
        d = dict(template)
    else:
        try:
            d = dict(vars(template))
        except TypeError:
            d = {"close": _bar_close(template)}
    old_close = _bar_close(template)
    for key in ("open", "high", "low", "close"):
        if key in d and isinstance(d[key], (int, float)):
            d[key] = d[key] * 100.0
    if "close" not in d:
        d["close"] = old_close * 100.0
    d["timestamp"] = new_ts
    d["open_time"] = new_ts
    return d


def check_pit_feature_invariance(
    feature_fn,
    bars_by_tf: Mapping[str, Sequence],
    *,
    as_of_ts: int,
    intervals_s: Mapping[str, int],
) -> dict:
    """Audit PIT invariance under future/unclosed-bar injection.

    - ``pipeline_pit_ok``: compares ``feature_fn`` on PIT-filtered input against
      ``feature_fn`` on PIT-filtered *polluted* input (original bars + injected future
      and unclosed bars). Verifies the ``filter_closed_bars`` pipeline truncation.
    - ``raw_caller_filters_pit``: compares ``feature_fn`` directly on the unfiltered
      original ``bars_by_tf`` against ``feature_fn`` on PIT-filtered input. True only
      when the tested feature entry point filters closed bars internally.
    """
    clean_input = {
        tf: filter_closed_bars(bars, as_of_ts, intervals_s[tf])
        for tf, bars in bars_by_tf.items()
    }
    polluted_raw: dict[str, list] = {}
    for tf, bars in bars_by_tf.items():
        interval = intervals_s[tf]
        items = list(bars)
        template = items[-1] if items else {"timestamp": as_of_ts - interval, "close": 1.0}
        # 1) Unclosed bar whose open_time is strictly before as_of_ts but closes later.
        unclosed_open = as_of_ts - max(1, interval // 4)
        # 2) Bars with future open_time > as_of_ts (plus a second further future bar).
        future_open_1 = as_of_ts + interval
        future_open_2 = as_of_ts + 2 * interval
        polluted_items = list(items) + [
            _make_polluted_bar(template, unclosed_open),
            _make_polluted_bar(template, future_open_1),
            _make_polluted_bar(template, future_open_2),
        ]
        polluted_raw[tf] = polluted_items

    polluted_filtered = {
        tf: filter_closed_bars(polluted_raw[tf], as_of_ts, intervals_s[tf])
        for tf in bars_by_tf
    }

    baseline_result = feature_fn(clean_input, as_of_ts)
    polluted_pipeline_result = feature_fn(polluted_filtered, as_of_ts)
    raw_input_result = feature_fn(bars_by_tf, as_of_ts)

    pipeline_pit_ok = baseline_result == polluted_pipeline_result
    raw_caller_filters_pit = baseline_result == raw_input_result
    return {
        "as_of_ts": as_of_ts,
        "pipeline_pit_ok": bool(pipeline_pit_ok),
        "raw_caller_filters_pit": bool(raw_caller_filters_pit),
        "exact_equal": bool(pipeline_pit_ok and raw_caller_filters_pit),
        "baseline_result": baseline_result,
        "polluted_pipeline_result": polluted_pipeline_result,
        "raw_input_result": raw_input_result,
    }


def warmup_metadata(bars, warmup_bars: int, interval_s: int) -> dict:
    bars_list = list(bars or [])
    actual_bars = len(bars_list)
    ready = actual_bars >= warmup_bars
    if ready and actual_bars > 0:
        idx = min(max(warmup_bars - 1, 0), actual_bars - 1)
        first_valid_ts = _bar_ts(bars_list[idx])
    else:
        first_valid_ts = None
    return {
        "warmup_bars": warmup_bars,
        "actual_bars": actual_bars,
        "first_valid_ts": first_valid_ts,
        "status": "READY" if ready else "INSUFFICIENT_HISTORY",
    }


def audit_units(sample: Mapping) -> dict:
    """Validate declared units, price source declaration, and fee bps semantics."""
    problems: list[str] = []
    units_map = sample.get("units")
    if not isinstance(units_map, Mapping):
        units_map = {}

    for field in _UNIT_FIELDS:
        declared = units_map.get(field, sample.get(f"_unit_{field}"))
        if field in sample or declared is not None:
            if declared is None:
                problems.append(f"MISSING_UNIT_LABEL:{field}")
            elif declared != UNIT_CONTRACT[field]:
                problems.append(f"UNIT_MISMATCH:{field}:{declared}")

    if "price_source" in sample:
        if sample["price_source"] not in {"last_price", "mark_price"}:
            problems.append(f"INVALID_PRICE_SOURCE:{sample['price_source']}")
    elif "price" in sample:
        problems.append("MISSING_PRICE_SOURCE:last_price_or_mark_price_required")

    # A `fee` field without an explicit bps unit is a USDT amount, never a rate_bps.
    if "fee" in sample:
        fee_unit = sample.get("fee_unit", units_map.get("fee", "USDT"))
        if str(fee_unit).lower() not in {"bps", "bps_of_notional"}:
            problems.append("FEE_FIELD_NOT_BPS:fee_is_usdt_amount_not_rate_bps")

    return {"ok": len(problems) == 0, "problems": problems}
