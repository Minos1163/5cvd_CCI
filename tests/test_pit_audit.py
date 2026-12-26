from types import SimpleNamespace

import pytest

from src.observability.pit_audit import (
    UNIT_CONTRACT,
    audit_units,
    check_pit_feature_invariance,
    filter_closed_bars,
    warmup_metadata,
)


AS_OF = 1_700_000_000
INTERVALS = {"15m": 900, "1h": 3600}


def make_series(tf: str, n: int = 6) -> list[dict]:
    interval = INTERVALS[tf]
    # Last closed bar has ts + interval == AS_OF; append one unclosed bar after it.
    first_ts = AS_OF - n * interval
    bars = [
        {"timestamp": first_ts + i * interval, "open": 100.0 + i, "close": 100.0 + i}
        for i in range(n)
    ]
    # Unclosed bar: open_time is strictly inside (AS_OF - interval, AS_OF)
    unclosed_ts = AS_OF - interval // 2
    bars.append({"timestamp": unclosed_ts, "open": 999.0, "close": 999.0})
    # Future bar
    bars.append({"timestamp": AS_OF + interval, "open": 99999.0, "close": 99999.0})
    return bars


def bars_map() -> dict[str, list[dict]]:
    return {"15m": make_series("15m", 12), "1h": make_series("1h", 6)}


def test_filter_closed_bars_excludes_unclosed_and_future_preserves_order():
    bars = [
        {"open_time": AS_OF - 3600, "close": 1.0},
        {"open_time": AS_OF - 1800, "close": 2.0},  # 1h bar only 30m old -> unclosed
        {"open_time": AS_OF - 7200, "close": 0.5},
        {"open_time": AS_OF + 100, "close": 9.0},
    ]
    # Deliberately unsorted input order must be preserved
    kept = filter_closed_bars(bars, AS_OF, 3600)
    assert [b["close"] for b in kept] == [1.0, 0.5]

    obj_bars = [SimpleNamespace(timestamp=AS_OF - 900, close=10.0), SimpleNamespace(timestamp=AS_OF - 100, close=99.0)]
    assert len(filter_closed_bars(obj_bars, AS_OF, 900)) == 1
    # Original inputs untouched
    assert len(bars) == 4


def test_pit_invariance_good_feature_fn_and_future_1h_injection():
    def feature_fn(raw: dict, as_of_ts: int) -> dict:
        # Well-behaved feature entry point filters closed bars itself
        out = {}
        for tf in ("15m", "1h"):
            closed = filter_closed_bars(raw[tf], as_of_ts, INTERVALS[tf])
            out[tf] = {"n": len(closed), "last_close": closed[-1]["close"] if closed else None}
        return out

    res = check_pit_feature_invariance(
        feature_fn, bars_map(), as_of_ts=AS_OF, intervals_s=INTERVALS
    )
    assert res["pipeline_pit_ok"] is True
    assert res["raw_caller_filters_pit"] is True
    assert res["baseline_result"] == res["polluted_pipeline_result"]
    assert res["baseline_result"]["1h"]["n"] == 6
    assert res["baseline_result"]["1h"]["last_close"] == 105.0

    # Deleting everything after AS_OF on already-truncated input changes nothing bitwise
    clean1 = {tf: filter_closed_bars(b, AS_OF, INTERVALS[tf]) for tf, b in bars_map().items()}
    clean2 = {tf: filter_closed_bars(b, AS_OF, INTERVALS[tf]) for tf, b in bars_map().items()}
    assert feature_fn(clean1, AS_OF) == feature_fn(clean2, AS_OF)


def test_pit_invariance_negative_control_catches_non_filtering_feature_fn():
    def buggy_feature_fn(raw: dict, as_of_ts: int) -> dict:
        # Bug: reads last bar without filtering unclosed/future bars
        return {tf: raw[tf][-1]["close"] for tf in ("15m", "1h")}

    res = check_pit_feature_invariance(
        buggy_feature_fn, bars_map(), as_of_ts=AS_OF, intervals_s=INTERVALS
    )
    assert res["pipeline_pit_ok"] is True
    assert res["raw_caller_filters_pit"] is False
    assert res["raw_input_result"]["1h"] != res["baseline_result"]["1h"]


def test_warmup_metadata():
    bars = [SimpleNamespace(timestamp=1000 + i * 900) for i in range(5)]
    ready = warmup_metadata(bars, 3, 900)
    assert ready == {
        "warmup_bars": 3,
        "actual_bars": 5,
        "first_valid_ts": 1000 + 2 * 900,
        "status": "READY",
    }
    insufficient = warmup_metadata(bars, 6, 900)
    assert insufficient["first_valid_ts"] is None
    assert insufficient["status"] == "INSUFFICIENT_HISTORY"
    assert insufficient["actual_bars"] == 5


def test_unit_contract_and_audit_units():
    assert UNIT_CONTRACT["price"] == "USDT_per_base_asset"
    assert UNIT_CONTRACT["quantity"] == "base_asset"
    assert UNIT_CONTRACT["quote_volume"] == "USDT"
    assert UNIT_CONTRACT["notional"] == "USDT"
    assert UNIT_CONTRACT["fee_rate_bps"] == "bps_of_notional"
    assert "base" in UNIT_CONTRACT["contract_unit_note"].lower()

    good = {
        "price": 50000.0,
        "quantity": 0.1,
        "quote_volume": 1_000_000.0,
        "notional": 5000.0,
        "fee_rate_bps": 4.0,
        "return_pct": 0.012,
        "price_source": "mark_price",
        "units": {
            "price": "USDT_per_base_asset",
            "quantity": "base_asset",
            "quote_volume": "USDT",
            "notional": "USDT",
            "fee_rate_bps": "bps_of_notional",
            "return_pct": "fraction_not_percent_number",
        },
    }
    assert audit_units(good) == {"ok": True, "problems": []}

    good_legacy_labels = {
        "price": 100.0,
        "quantity": 2.0,
        "price_source": "last_price",
        "_unit_price": "USDT_per_base_asset",
        "_unit_quantity": "base_asset",
    }
    assert audit_units(good_legacy_labels)["ok"] is True

    bad_unit = dict(good, units={**good["units"], "quantity": "contracts"})
    r = audit_units(bad_unit)
    assert r["ok"] is False
    assert any("quantity" in p for p in r["problems"])

    bad_price_source = dict(good, price_source="mystery")
    assert audit_units(bad_price_source)["ok"] is False

    missing_price_source = dict(good_legacy_labels)
    del missing_price_source["price_source"]
    assert audit_units(missing_price_source)["ok"] is False

    # USDT fee amount passed in fee field must not be accepted as bps
    fee_confusion = dict(good_legacy_labels, fee=5.0, fee_unit="USDT")
    r_fee = audit_units(fee_confusion)
    assert r_fee["ok"] is False
    assert any("fee" in p.lower() for p in r_fee["problems"])
