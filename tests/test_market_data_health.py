from dataclasses import dataclass

from src.observability.market_data_health import (
    DATA_GATE_VERSION,
    MARKET_DATA_STATUSES,
    evaluate_market_data_health,
)


@dataclass(frozen=True)
class FakeBar:
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float


def make_bars(start_ts: int, count: int, step: int = 900) -> list[dict]:
    return [
        {
            "timestamp": start_ts + i * step,
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 10.0,
            "quote_volume": 1000.0,
        }
        for i in range(count)
    ]


def test_closed_set_and_shadow_version():
    assert MARKET_DATA_STATUSES == frozenset(
        {"LIVE", "STALE", "GAP", "INSUFFICIENT_HISTORY", "DEGRADED_CACHE"}
    )
    assert DATA_GATE_VERSION == "market-data-shadow-v1"


def test_live_within_delay_and_margin_window_not_wallclock_stale():
    # Bar open at 9000 closes at 9900. now=9980 is 80s after close, within 10+90s margin.
    bars = make_bars(9000 - 4 * 900, 5)
    res = evaluate_market_data_health(bars, now_ts=9980)
    assert res["status"] == "LIVE"
    assert res["would_reject"] is False
    assert res["hard_gate_applied"] is False
    assert res["data_gate_version"] == DATA_GATE_VERSION
    assert res["last_bar_open_ts"] == 9000
    assert res["expected_latest_open_ts"] == 9000
    assert res["stale_tolerance_seconds"] == 10.0 + 90.0 + 900

    # 101s after close: expected latest open rolls forward to 9900 -> STALE.
    stale = evaluate_market_data_health(bars, now_ts=10001)
    assert stale["status"] == "STALE"
    assert stale["would_reject"] is True
    assert stale["expected_latest_open_ts"] == 9900
    assert "STALE" in stale["reason_codes"]


def test_object_bars_open_time_and_missing_quote_volume_not_failure():
    bars = [FakeBar(9000 + i * 900, 100, 101, 99, 100, 5.0) for i in range(4)]
    res = evaluate_market_data_health(bars, now_ts=9000 + 3 * 900 + 920)
    assert res["status"] == "LIVE"
    assert res["volume_quote_consistent"] is True
    assert res["volume_quote_check"]["quote_volume_status"] == "NOT_RECORDED"
    assert res["volume_quote_check"]["mismatch_n"] == 0

    open_time_bars = [{"open_time": b.timestamp, "close": 100.0, "volume": 5.0} for b in bars]
    res2 = evaluate_market_data_health(open_time_bars, now_ts=9000 + 3 * 900 + 920)
    assert res2["last_bar_open_ts"] == bars[-1].timestamp


def test_gap_takes_priority_over_stale_and_lists_substatuses():
    bars = make_bars(0, 5)
    # Remove one internal bar -> internal gap of 1800s; last bar far older than expected.
    del bars[2]
    res = evaluate_market_data_health(bars, now_ts=36000)
    assert res["status"] == "GAP"
    assert "GAP" in res["reason_codes"]
    assert "STALE" in res["reason_codes"]
    assert res["would_reject"] is True


def test_insufficient_history_and_empty_bars():
    res = evaluate_market_data_health([], now_ts=10000)
    assert res["status"] == "INSUFFICIENT_HISTORY"
    assert "NO_BARS" in res["reason_codes"]
    assert res["would_reject"] is True

    bars = make_bars(0, 10)
    del bars[3]  # also a GAP, but INSUFFICIENT_HISTORY wins
    res2 = evaluate_market_data_health(bars, now_ts=9000 + 950, required_warmup_bars=20)
    assert res2["status"] == "INSUFFICIENT_HISTORY"
    assert "INSUFFICIENT_HISTORY" in res2["reason_codes"]


def test_cache_fallback_degraded_and_reject_flag():
    bars = make_bars(9000, 3)
    now = 9000 + 2 * 900 + 920
    res = evaluate_market_data_health(bars, now_ts=now, cache_fallback=True)
    assert res["status"] == "DEGRADED_CACHE"
    assert res["would_reject"] is True
    assert res["hard_gate_applied"] is False

    res_no_reject = evaluate_market_data_health(
        bars, now_ts=now, cache_fallback=True, reject_on_degraded_cache=False
    )
    assert res_no_reject["status"] == "DEGRADED_CACHE"
    assert res_no_reject["would_reject"] is False


def test_duplicate_and_out_of_order_fields():
    bars = make_bars(0, 4)
    dup = bars + [dict(bars[-1])]
    res_dup = evaluate_market_data_health(dup, now_ts=3 * 900 + 920)
    assert res_dup["duplicate_timestamps"] == 1
    assert res_dup["status"] == "GAP"

    unordered = [bars[0], bars[2], bars[1], bars[3]]
    res_u = evaluate_market_data_health(unordered, now_ts=3 * 900 + 920)
    assert res_u["out_of_order"] is True
    assert res_u["status"] == "GAP"


def test_volume_quote_mismatch_sets_flag_without_breaking_five_states():
    bars = make_bars(9000, 3)
    bars[-1]["quote_volume"] = 2000.0  # expected 1000, 100% mismatch
    res = evaluate_market_data_health(bars, now_ts=9000 + 2 * 900 + 920)
    assert res["status"] in MARKET_DATA_STATUSES
    assert res["status"] == "LIVE"
    assert res["volume_quote_consistent"] is False
    assert res["volume_quote_check"]["checked_n"] == 3
    assert res["volume_quote_check"]["mismatch_n"] == 1
    assert res["volume_quote_check"]["quote_volume_status"] == "OBSERVED"
    assert "VOLUME_QUOTE_MISMATCH" in res["reason_codes"]
    assert res["would_reject"] is True

    # zero base volume with positive quote volume is anomalous
    bars2 = make_bars(9000, 3)
    bars2[1]["volume"] = 0.0
    bars2[1]["quote_volume"] = 50.0
    res2 = evaluate_market_data_health(bars2, now_ts=9000 + 2 * 900 + 920)
    assert res2["volume_quote_consistent"] is False

    # partial quote_volume recording
    bars3 = make_bars(9000, 3)
    del bars3[0]["quote_volume"]
    res3 = evaluate_market_data_health(bars3, now_ts=9000 + 2 * 900 + 920)
    assert res3["volume_quote_check"]["quote_volume_status"] == "PARTIAL"
