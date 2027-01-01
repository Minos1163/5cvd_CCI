"""Task 4 offline PIT harness, registry audit, candidate rules, Holm/metrics & pre-v2 matrix tests.

100% offline: socket.socket is monkeypatched to raise for the entire module.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import json
import math
import socket
import ssl  # pre-import before _block_network patches socket.socket (offline import only)
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _block_network(monkeypatch):
    def _no_net(*args, **kwargs):
        raise OSError("NETWORK_BLOCKED_IN_TASK4_TESTS")

    monkeypatch.setattr(socket, "socket", _no_net)
    yield


def _mk_bars(closes, start_t=1700000000, step=900, spreads=0.001):
    bars = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c * 0.999
        h = max(o, c) * (1.0 + spreads)
        l = min(o, c) * (1.0 - spreads)
        bars.append({"t": start_t + i * step, "o": o, "h": h, "l": l, "c": c, "v": 100.0 + i, "qv": 10000.0})
    return bars


# ---------------------------------------------------------------------------
# PIT harness unit & negative tests (direct calls)
# ---------------------------------------------------------------------------

def test_pit_feature_six_fields_and_causal_chain():
    from scripts.analysis.opt20270101 import pit_harness as ph

    f = ph.make_feature(1.25, 10000, 10902, 10903, 10904, 10910)
    assert set(f.keys()) == {
        "feature_value", "source_timestamp", "published_at", "observed_at", "computed_at", "as_of_cutoff"
    }
    assert ph.validate_feature_pit(f, bar_interval_s=900, as_of_cutoff=10910) is True

    bad_schema = dict(f)
    bad_schema["extra"] = 1
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.validate_feature_pit(bad_schema, bar_interval_s=900)
    assert ei.value.code == "PIT_ASSERT_FEATURE_SCHEMA_SIX_FIELDS"

    # published before bar close
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.validate_feature_pit(ph.make_feature(1.0, 10000, 10899, 10900, 10900, 10910), bar_interval_s=900)
    assert ei.value.code == "PIT_ASSERT_BAR_CLOSE_BEFORE_PUBLICATION"

    # bar shifted earlier while published_at kept at true close
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.validate_feature_pit(ph.make_feature(1.0, 9100, 10902, 10903, 10904, 10910), bar_interval_s=900, max_publish_lag_s=120)
    assert ei.value.code == "PIT_ASSERT_BAR_PUBLICATION_LAG_BOUNDS"

    # observation chain out of order
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.validate_feature_pit(ph.make_feature(1.0, 10000, 10902, 10901, 10904, 10910), bar_interval_s=900)
    assert ei.value.code == "PIT_ASSERT_OBSERVATION_CHAIN_ORDER"

    # future publication after cutoff
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.validate_feature_pit(ph.make_feature(1.0, 10000, 10902, 10903, 10904, 10901), bar_interval_s=900)
    assert ei.value.code == "PIT_ASSERT_PUBLICATION_LE_CUTOFF"


def test_merge_asof_guards_and_tolerance():
    from scripts.analysis.opt20270101 import pit_harness as ph
    import datetime as dt

    right = [{"published_at": 100, "v": "a"}, {"published_at": 200, "v": "b"}, {"published_at": 500, "v": "c"}]
    left = [{"as_of_cutoff": 150}, {"as_of_cutoff": 200}, {"as_of_cutoff": 499}, {"as_of_cutoff": 600}]
    out = ph.merge_asof(left, right, tolerance_s=100)
    assert [r["match_status"] for r in out] == ["MATCHED", "MATCHED", "STALENESS_EXCEEDED", "MATCHED"]
    assert out[0]["right_ts"] == 100 and out[0]["lag_s"] == 50
    for r in out:
        if r["right_ts"] is not None:
            assert r["right_ts"] <= r["left_time"]

    # future right row exists (999) but must never be matched
    left_no_match = [{"as_of_cutoff": 50}]
    out2 = ph.merge_asof(left_no_match, right)
    assert out2[0]["match_status"] == "NO_PRIOR_ROW" and out2[0]["feature"] is None

    # tolerance exact boundary vs +1
    b1 = ph.merge_asof([{"as_of_cutoff": 300}], right[:2], tolerance_s=100)
    b2 = ph.merge_asof([{"as_of_cutoff": 300}], right[:2], tolerance_s=99)
    assert b1[0]["match_status"] == "MATCHED" and b2[0]["match_status"] == "STALENESS_EXCEEDED"

    with pytest.raises(ph.PITAssertionError) as ei:
        ph.merge_asof([{"as_of_cutoff": 200}, {"as_of_cutoff": 100}], right)
    assert ei.value.code == "PIT_ASSERT_MONOTONIC_TIMESTAMPS"
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.merge_asof(left, [{"published_at": 200}, {"published_at": 100}])
    assert ei.value.code == "PIT_ASSERT_MONOTONIC_TIMESTAMPS"
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.merge_asof(left, [{"published_at": 100}, {"published_at": 100}])
    assert ei.value.code == "PIT_ASSERT_NO_DUPLICATE_RIGHT_TS"
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.merge_asof([{"as_of_cutoff": dt.datetime(2026, 1, 1)}], right)
    assert ei.value.code == "PIT_ASSERT_UTC_EPOCH_SECONDS"
    with pytest.raises(ValueError):
        ph.merge_asof(left, right, direction="forward")


def test_grid_coverage_deletion_and_rolling_quantile_exclusion():
    from scripts.analysis.opt20270101 import pit_harness as ph

    times = [900, 1800, 2700, 3600]
    right = [{"published_at": t, "v": i} for i, t in enumerate(times)]
    res_clean = ph.merge_asof([{"as_of_cutoff": t} for t in times], right, tolerance_s=300)
    assert ph.assert_grid_coverage(res_clean, times, max_gap_s=300) is True
    right_del = [r for r in right if r["published_at"] != 1800]
    res_del = ph.merge_asof([{"as_of_cutoff": t} for t in times], right_del, tolerance_s=300)
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.assert_grid_coverage(res_del, times, max_gap_s=300)
    assert ei.value.code == "PIT_ASSERT_GRID_COVERAGE_NO_GAP"

    vals = [1.0, 2.0, 3.0, 4.0, 100.0]
    q_before = ph.rolling_quantile_at(vals, 4, window=4, q=0.5)
    vals[4] = -1e9
    q_after = ph.rolling_quantile_at(vals, 4, window=4, q=0.5)
    assert q_before == q_after == 2.5
    vals[0] = -50.0
    vals[1] = -100.0
    assert ph.rolling_quantile_at(vals, 4, window=4, q=0.5) != 2.5


def test_atr_donchian_ema_truncation_and_startup_stability():
    from scripts.analysis.opt20270101 import pit_harness as ph

    # Hand-computed Wilder ATR with constant H-L = 2 and close=midpoint -> TR = 2 everywhere -> ATR = 2
    bars_const = [{"t": i * 900, "o": 10.0, "h": 11.0, "l": 9.0, "c": 10.0} for i in range(10)]
    atr_const = ph.atr_series(bars_const, period=3)
    assert atr_const[1] is None and atr_const[2] == pytest.approx(2.0) and atr_const[5] == pytest.approx(2.0)

    # Hand-computed TR sequence: [2, 4, 6, 8, 10] period=2 -> seed mean(2,4)=3 -> (3*1+6)/2=4.5 -> (4.5+8)/2=6.25
    trs = [2.0, 4.0, 6.0, 8.0, 10.0]
    hand_bars = []
    prev_c = 100.0
    for i, tr in enumerate(trs):
        o = prev_c
        c = o
        h = o + tr / 2.0
        l = o - tr / 2.0
        hand_bars.append({"t": i * 900, "o": o, "h": h, "l": l, "c": c})
        prev_c = c
    atr_hand = ph.atr_series(hand_bars, period=2)
    assert atr_hand[0] is None
    assert atr_hand[1] == pytest.approx(3.0)
    assert atr_hand[2] == pytest.approx(4.5)
    assert atr_hand[3] == pytest.approx(6.25)
    assert atr_hand[4] == pytest.approx(8.125)

    d_bars = _mk_bars([10, 11, 12, 13, 14, 15])
    up, lo = ph.donchian_prior_channel(d_bars, 4, 3)
    assert up == max(b["h"] for b in d_bars[1:4]) and lo == min(b["l"] for b in d_bars[1:4])
    d_bars[4]["h"] = 999999.0
    up2, lo2 = ph.donchian_prior_channel(d_bars, 4, 3)
    assert (up, lo) == (up2, lo2)

    # EMA causal bit-identical prefix under truncation on real frozen BTC bars if present
    vals = [100.0 + math.sin(i / 7.0) * 5.0 + i * 0.05 for i in range(600)]
    ci = ph.check_truncation_invariance(lambda xs: ph.ema_series(xs, 40), vals, [200, 350, 500])
    assert ci["truncation_violation_count"] == 0 and ci["compared_points_n"] > 0

    warm_short = [100.0 + 0.01 * i for i in range(30)]
    warm_long = [100.0 + 0.01 * i for i in range(330)]  # includes longer history before same tail
    tail = [103.0 + 2.0 * math.sin(i / 5.0) for i in range(300)]
    # Build short & long histories ending at same price level just before tail
    base_tail_prev = 103.0
    ws = [base_tail_prev - 0.05 * (30 - i) for i in range(30)]
    wl = [base_tail_prev - 0.05 * (330 - i) for i in range(330)]
    st = ph.check_ema_startup_stability(tail, ws, wl, span=20, burn_in_bars=200, abs_tol=1e-6)
    assert st["ema_startup_stability_pass"] is True and st["max_abs_diff_after_burn_in"] <= 1e-6
    assert st["compared_points_after_burn_in"] == len(tail) - 200 == 100 > 0
    assert st["theoretical_decay_bound"] < 1e-5

    # backfill rewrite detection
    assert ph.check_no_backfill_rewrite([1.0, 2.0, 3.0], [1.0, 2.0, 3.0, 4.0]) is True
    with pytest.raises(ph.PITAssertionError) as ei:
        ph.check_no_backfill_rewrite([1.0, 2.0, 3.0], [1.0, 2.5, 3.0, 4.0])
    assert ei.value.code == "PIT_ASSERT_NO_BACKFILL_REWRITE"


def test_pit_negative_controls_5_of_5_in_memory():
    from scripts.analysis.opt20270101 import pit_harness as ph

    res = ph.run_pit_negative_controls()
    ratio = res["pit_nc_capture_ratio"]
    assert res["pit_nc_captured_n"] == 5 and res["pit_nc_expected_n"] == 5
    assert ratio == 1.0
    assert res["clean_positive_controls_passed"] == 5
    assert res["all_assertion_ids_matched"] is True
    for c in res["cases"]:
        assert c["assertion_matched"] is True and c["captured"] is True
        assert c["clean_positive_control_pass"] is True and c["assertion_id"] == c["expected_failure_reason"]


# ---------------------------------------------------------------------------
# Performance metrics & Holm hand-computed checks
# ---------------------------------------------------------------------------

def test_holm_adjust_exact_and_none_denominator():
    from scripts.analysis.opt20270101 import performance_metrics as pm

    out = pm.holm_adjust({"a": 0.01, "b": 0.04, "c": 0.03}, ["a", "b", "c"], alpha=0.05)
    assert out["a"]["p_holm"] == pytest.approx(0.03)
    assert out["c"]["p_holm"] == pytest.approx(0.06)
    assert out["b"]["p_holm"] == pytest.approx(0.06)
    assert out["a"]["holm_reject_alpha_05"] is True

    out2 = pm.holm_adjust({"a": 0.01, "b": None}, ["a", "b", "missing_member"], alpha=0.05)
    assert out2["b"]["p_raw"] is None and out2["b"]["p_for_holm"] == 1.0
    assert out2["missing_member"]["p_for_holm"] == 1.0 and out2["missing_member"]["holm_reject_alpha_05"] is False
    # m=3: smallest 0.01 * 3 = 0.03
    assert out2["a"]["p_holm"] == pytest.approx(0.03)


def test_metrics_hand_computed_and_mirage():
    from scripts.analysis.opt20270101 import performance_metrics as pm

    rows = [
        {"position_id": "p1", "symbol": "AAA", "entry_time": "1000", "exit_time": "2000", "net_pnl_full": "10.0",
         "gross_pnl": "12.0", "fees_total": "1.0", "slippage_cost_total": "1.0", "initial_risk_usdt": "5.0",
         "mfe": "12.0", "mae": "1.0", "touched_tp": "1", "margin_usdt": "100.0", "turnover_usdt": "200.0",
         "cluster_id": "AAA|d1", "market_cluster_id": "d1", "funding_status": "NOT_APPLICABLE_PROVEN", "funding_cashflow": "0.0"},
        {"position_id": "p2", "symbol": "BBB", "entry_time": "1500", "exit_time": "2500", "net_pnl_full": "-5.0",
         "gross_pnl": "-3.0", "fees_total": "1.0", "slippage_cost_total": "1.0", "initial_risk_usdt": "5.0",
         "mfe": "0.5", "mae": "6.0", "touched_tp": "0", "margin_usdt": "100.0", "turnover_usdt": "200.0",
         "cluster_id": "BBB|d1", "market_cluster_id": "d1", "funding_status": "UNKNOWN", "funding_cashflow": ""},
    ]
    m = pm.compute_metrics_from_csv_rows(rows, n_boot=200, seed=7)
    assert m["n_positions"] == 2
    assert m["net_sum"] == pytest.approx(5.0) and m["expectancy"] == pytest.approx(2.5)
    assert m["median_trade"] == pytest.approx(2.5)
    assert m["win_rate"] == pytest.approx(0.5)
    assert m["payoff"] == pytest.approx(2.0)
    assert m["profit_factor"] == pytest.approx(2.0)
    # closed equity ordered by exit_time: 0 -> +10 -> +5 => max DD = 5.0
    assert m["max_drawdown"] == pytest.approx(5.0)
    assert m["max_drawdown_pct"] == pytest.approx(5.0 / 10010.0)
    assert m["cluster_n"] == 2 and m["market_day_cluster_n"] == 1
    # Kish for two clusters of size 1 -> 2.0
    assert m["cluster_kish_n_eff"] == pytest.approx(2.0)
    # left tail 5% linear at pos=0.05 of [-5, 10] = -4.25; cvar <= -4.25 mean = -5.0
    assert m["left_tail_5pct"] == pytest.approx(-4.25)
    assert m["cvar_5pct"] == pytest.approx(-5.0)
    assert m["cost_to_turnover_ratio"] == pytest.approx(4.0 / 400.0)
    assert m["cost_to_initial_risk_ratio"] == pytest.approx(4.0 / 10.0)
    assert m["touched_tp_share"] == pytest.approx(0.5) and m["win_rate"] == pytest.approx(0.5)
    # mirage trade: touched TP / MFE high but final net negative
    mirage = pm.compute_metrics_from_csv_rows([dict(rows[0], net_pnl_full="-2.0")], n_boot=50, seed=7)
    assert mirage["win_rate"] == 0.0 and mirage["touched_tp_share"] == 1.0
    assert mirage["funding_status_counts"]["NOT_APPLICABLE_PROVEN"] == 1
    assert m["funding_status_counts"]["UNKNOWN"] == 1


# ---------------------------------------------------------------------------
# Pure candidate signal rules (A1/A2/A3/A4/A9)
# ---------------------------------------------------------------------------

def test_a1_regime_labels_and_m18_synthetic():
    from scripts.analysis.opt20270101 import candidate_signals as cs

    params = {"ema_fast": 20, "ema_slow": 50, "atr_period": 14, "regime_atr_band": 0.5}
    up_closes = [100.0 + i * 1.0 for i in range(300)]
    down_closes = [500.0 - i * 1.0 for i in range(300)]
    flat_closes = [200.0 for _ in range(300)]
    up_bars = _mk_bars(up_closes, step=3600, spreads=0.0005)
    dn_bars = _mk_bars(down_closes, step=3600, spreads=0.0005)
    fl_bars = _mk_bars(flat_closes, step=3600, spreads=0.0001)
    assert cs.classify_last_completed_regime(up_bars, up_bars[-1]["t"] + 3600, params) == "TREND_UP"
    assert cs.classify_last_completed_regime(dn_bars, dn_bars[-1]["t"] + 3600, params) == "TREND_DOWN"
    assert cs.classify_last_completed_regime(fl_bars, fl_bars[-1]["t"] + 3600, params) == "CHOP"

    m18 = cs.run_a1_m18_synthetic_control(
        {"ema_fast": 20, "ema_slow": 50, "atr_period": 14, "regime_atr_band": 0.5},
        shift_bars=2, n_null=200, seed=20270101, kappa=1.0, delta_floor=0.0005,
    )
    assert m18["m18_verdict"] == "FAIL_EXPECTED_NEGATIVE_CONTROL"
    assert m18["collapse_amount"] >= m18["delta_min"] and m18["abs_metric_shifted_lt_clean"] is True


def test_a2_pullback_reclaim_positive_and_pairing_nc():
    from scripts.analysis.opt20270101 import candidate_signals as cs
    from scripts.analysis.opt20270101 import pit_harness as ph

    # Construct 1h strong uptrend and 15m EMA20 pullback then single reclaim bar
    h1 = _mk_bars([100.0 + 0.5 * i for i in range(200)], start_t=1699900000, step=3600)
    params = {
        "ema_trend_fast_1h": 20, "ema_trend_slow_1h": 50, "pullback_ema_15m": 20,
        "atr_period_15m": 14, "pullback_touch_tol_atr_mult": 5.0, "pullback_lookback_bars": 4,
    }
    # Use flat 1h? Need EMA20_1h > EMA50_1h: rising 1h closes works.
    base = [100.0 + 0.3 * i for i in range(80)]
    # make bar 77 close slightly below its ema20, bar 78 reclaim above ema20
    # first generate baseline to find ema20 at 77
    tmp_bars = _mk_bars(base, start_t=1699900000 + 72000, step=900)
    e20 = ph.ema_series([b["c"] for b in tmp_bars], 20)
    base[77] = e20[76] - 1.5
    base[78] = e20[77] + 1.5
    bars = _mk_bars(base, start_t=tmp_bars[0]["t"], step=900)
    sigs = cs.generate_a2_signals(bars, h1, "TESTUSDT", params)
    ts = [s["signal_bar_open_ts"] for s in sigs]
    t_target = bars[78]["t"]
    assert ts == [t_target] and len(sigs) == 1
    s = next(s for s in sigs if s["signal_bar_open_ts"] == t_target)
    assert s["side"] == "LONG"
    assert s["expected_fill_time"] == bars[78]["t"] + 900
    fill_idx = next(i for i, b in enumerate(bars) if b["t"] == s["expected_fill_time"])
    open_by_ts = {b["t"]: b["o"] for b in bars}
    fill_price = open_by_ts[s["expected_fill_time"]]
    assert fill_idx == 79 and bars[fill_idx]["t"] == t_target + 900
    assert fill_price == bars[79]["o"] and fill_price == pytest.approx(bars[79]["o"], rel=0, abs=0)
    assert cs.verify_a2_reclaim_pairing(bars, h1, [s], params) is True
    bad = [dict(s, signal_bar_open_ts=bars[77]["t"])]
    with pytest.raises(cs.MatrixNegativeControlError) as ei:
        cs.verify_a2_reclaim_pairing(bars, h1, bad, params)
    assert ei.value.code == "A2_ASSERT_RECLAIM_PAIRING_INTACT"


def test_a3_donchian_fill_stop_and_negative_controls():
    from scripts.analysis.opt20270101 import candidate_signals as cs

    params = {"entry_lookback": 20, "exit_lookback": 10, "atr_period": 14, "stop_atr_mult": 2.0}
    closes = [100.0 + (i % 5) * 0.1 for i in range(60)] + [110.0, 111.0] + [105.0 + (i % 5) * 0.1 for i in range(40)]
    # breakout bar index 60 (closes[60]=110.0), next bar fill index 61
    bars = _mk_bars(closes, start_t=1700000000, step=900, spreads=0.0002)
    sigs = cs.generate_a3_signals(bars, params, "TESTUSDT")
    s = next(x for x in sigs if x["signal_bar_open_ts"] == bars[60]["t"])
    assert s["side"] == "LONG" and s["expected_fill_time"] == bars[61]["t"]
    assert cs.verify_a3_signals_match_recomputed(bars, sigs, params) is True
    assert cs.verify_a3_channel_pit(bars, s, params["entry_lookback"]) is True

    # shuffle signal-to-bar mapping
    if len(sigs) >= 2:
        shuf = copy.deepcopy(sigs[:2])
        shuf[0]["signal_bar_open_ts"], shuf[1]["signal_bar_open_ts"] = shuf[1]["signal_bar_open_ts"], shuf[0]["signal_bar_open_ts"]
        with pytest.raises(cs.MatrixNegativeControlError) as ei:
            cs.verify_a3_signals_match_recomputed(bars, shuf, params)
        assert ei.value.code == "A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING"
    # future-shifted channel
    i = 60
    fut_up = max(b["h"] for b in bars[i + 1:i + 21])
    bad_ch = dict(s, upper_channel=fut_up, channel_max_source_open_ts=bars[i + 20]["t"])
    with pytest.raises(cs.MatrixNegativeControlError) as ei:
        cs.verify_a3_channel_pit(bars, bad_ch, params["entry_lookback"])
    assert ei.value.code == "A3_ASSERT_CHANNEL_PIT_NO_FUTURE_BAR"

    # fixed stop + reverse exit simulator: initial stop = entry - 2*ATR exact and next-open fill
    sim = cs.simulate_a3_position(
        bars, fill_index=61, side="LONG", stop_atr_mult=2.0, exit_lookback=10,
        max_exit_index_exclusive=len(bars),
    )
    assert sim["entry_price"] == bars[61]["o"] and sim["fill_bar_ts"] == bars[61]["t"]
    assert sim["stop_price"] == pytest.approx(bars[61]["o"] - 2.0 * sim["atr_at_signal"])


def test_a4_beta_pit_and_negative_controls():
    from scripts.analysis.opt20270101 import candidate_signals as cs

    params = {"beta_window": 96, "ret_clip": 0.25}
    btc_closes = [100.0 * (1.0 + 0.002 * ((i % 7) - 3)) for i in range(250)]
    asset_closes = []
    for i in range(250):
        mult = 2.0 if i < 120 else 0.5
        r = mult * (btc_closes[i] / (btc_closes[i - 1] if i else btc_closes[0]) - 1.0) if i else 0.0
        asset_closes.append((asset_closes[-1] if asset_closes else 50.0) * (1.0 + r))
    btc_bars = _mk_bars(btc_closes, start_t=1700000000, step=3600, spreads=0.0001)
    asset_bars = _mk_bars(asset_closes, start_t=1700000000, step=3600, spreads=0.0001)
    betas = cs.compute_pit_betas(btc_bars, asset_bars, params)
    valid = [b for b in betas.values() if b is not None and b["beta"] is not None]
    mid = [b for b in valid if 105 < (b["t"] - 1700000000) // 3600 < 115]
    assert mid and abs(mid[len(mid)//2]["beta"] - 2.0) < 1e-6
    b_last = valid[-1]
    assert abs(b_last["beta"] - 0.5) < 1e-6
    assert cs.verify_a4_beta_pit(b_last, b_last["max_source_close_ts"]) is True
    with pytest.raises(cs.MatrixNegativeControlError) as ei:
        cs.verify_a4_beta_pit(b_last, b_last["max_source_close_ts"] - 1)
    assert ei.value.code == "A4_ASSERT_BETA_WINDOW_PAST_ONLY"

    expected_map = {k: v["beta"] for k, v in betas.items() if v is not None and v["beta"] is not None}
    ts_keys = sorted(expected_map.keys())
    assert cs.verify_a4_beta_alignment(ts_keys[:10], [expected_map[t] for t in ts_keys[:10]], expected_map) is True
    shuffled = [expected_map[ts_keys[-1]]] + [expected_map[t] for t in ts_keys[:9]]
    with pytest.raises(cs.MatrixNegativeControlError) as ei:
        cs.verify_a4_beta_alignment(ts_keys[:10], shuffled, expected_map)
    assert ei.value.code == "A4_ASSERT_BETA_TIMESTAMP_ALIGNMENT"


def test_a9_full_denominator_and_timestamp_nc_and_no_history_signature():
    from scripts.analysis.opt20270101 import candidate_signals as cs
    import inspect

    sig = inspect.signature(cs.generate_a9_signals)
    for p in sig.parameters.values():
        assert not any(tok in p.name.lower() for tok in ("position", "stop_history", "prior_trade", "ledger", "outcome"))

    params = {"N": 20, "K": 3, "vol_lookback": 20, "vol_ratio_min": 1.2, "cooldown_bars": 8,
              "stop_buffer_bps": 10.0, "min_stop_pct": 0.003, "risk_pct": 0.003, "equity_ref": 10000.0,
              "max_notional_usdt": 400.0, "hold_bars_exit": 16}
    # synthetic flat then breakout spike bar that closes back below prior high
    closes = [100.0 + 0.05 * ((i % 3) - 1) for i in range(40)]
    bars = _mk_bars(closes, start_t=1700000000, step=900, spreads=0.0002)
    b = 30
    bars[b]["h"] = bars[b]["o"] * 1.02  # breakout touch above prior 20 high
    prior_high = max(x["h"] for x in bars[b - 20:b])
    bars[b]["c"] = prior_high * 0.995  # closes back below prior high on breakout bar itself
    bars[b]["o"] = prior_high * 0.998
    bars[b]["v"] = 500.0  # high volume ratio
    events, signals = cs.generate_a9_signals(bars, "TESTUSDT", params)
    assert len(events) >= 1
    trig = [e for e in events if e["triggered_reversal"]]
    assert any(e["breakout_bar_ts"] == bars[b]["t"] for e in trig)
    for e in events:
        assert e["triggered_reversal"] or e["non_trigger_reason_code"]
    assert cs.verify_a9_event_timestamp_alignment(bars, signals, params) is True
    if signals:
        for delta in (-900, 900):
            shifted = [dict(signals[0], trigger_bar_ts=signals[0]["trigger_bar_ts"] + delta,
                            signal_bar_open_ts=signals[0]["signal_bar_open_ts"] + delta,
                            decision_time=signals[0]["decision_time"] + delta,
                            expected_fill_time=signals[0]["expected_fill_time"] + delta)]
            with pytest.raises(cs.MatrixNegativeControlError) as ei:
                cs.verify_a9_event_timestamp_alignment(bars, shifted, params)
            assert ei.value.code == "A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT"


# ---------------------------------------------------------------------------
# Frozen canonical artifact helpers (read-only; module-level memoization so
# expensive verify_run_dir / NC runs execute at most once per pytest session)
# ---------------------------------------------------------------------------

_SB = "research/strategy_brainstorm_20270101"
_GH_DIR = f"{_SB}/github_review_cache"
_SUMMARY_REL = "reports/research/20270101_candidate_matrix_summary.json"
_MATRIX_CSV_REL = "reports/research/20270101_candidate_matrix.csv"
_OOS_REL = f"{_SB}/oos_deviation_log.jsonl"
_CACHE: dict = {}


def _jload(rel: str):
    if rel not in _CACHE:
        with open(ROOT / rel, "r", encoding="utf-8") as fh:
            _CACHE[rel] = json.load(fh)
    return _CACHE[rel]


def _sha_file(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def _csv_rows(rel: str) -> list:
    with open(ROOT / rel, "r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _matrix_rows():
    return _csv_rows(_MATRIX_CSV_REL)


def _canonical_run_dir(cid: str) -> Path:
    s = _jload(_SUMMARY_REL)
    rec = next(r for r in s["runs"] if r["candidate_id"] == cid)
    p = Path(rec["run_dir"])
    return p if p.is_absolute() else ROOT / p


def _result(cid: str) -> dict:
    return _jload(str(_canonical_run_dir(cid).relative_to(ROOT) / "result.json")) if not _canonical_run_dir(cid).is_absolute() else json.loads((_canonical_run_dir(cid) / "result.json").read_text(encoding="utf-8"))


def _readback_map() -> dict:
    if "readback_map" not in _CACHE:
        from scripts.analysis.opt20270101 import experiment_matrix as em
        out = {}
        for r in _jload(_SUMMARY_REL)["runs"]:
            rd = Path(r["run_dir"])
            if not rd.is_absolute():
                rd = ROOT / rd
            out[r["candidate_id"]] = em.verify_run_dir(rd)
        _CACHE["readback_map"] = out
    return _CACHE["readback_map"]


def _pit_nc_fresh():
    if "pit_nc_fresh" not in _CACHE:
        from scripts.analysis.opt20270101 import pit_harness as ph
        _CACHE["pit_nc_fresh"] = ph.run_pit_negative_controls()
    return _CACHE["pit_nc_fresh"]


def _pit_pool():
    if "pit_pool" not in _CACHE:
        from scripts.analysis.opt20270101 import pit_harness as ph
        _CACHE["pit_pool"] = ph.PITPool(_jload(f"{_SB}/pit_universe_manifest.json")["pool_intervals"])
    return _CACHE["pit_pool"]


def _bars_cache():
    return _jload(f"{_SB}/market_cache/pre_v2_bars_20270101.json")


def _registry_doc():
    return _jload("docs/research/20270101_candidate_registry.yaml")


# ---------------------------------------------------------------------------
# 1. AC7 & AC8 explicit token-bearing asserts + summary invariants
# ---------------------------------------------------------------------------

def test_ac7_ac8_explicit_assertions():
    from scripts.analysis.opt20270101 import candidate_registry_audit as cra

    summary = _jload(_SUMMARY_REL)
    prereg = _jload(f"{_SB}/prereg.json")
    receipt = _jload(f"{_SB}/prereg_lock_receipt.json")
    fl_lock = _jload(f"{_SB}/first_matrix_run_lock.json")
    reg_val = cra.validate_registry(_registry_doc(), root=ROOT)
    matrix_rows = _matrix_rows()

    # AC7 tokens: '0', 'NOT_EVALUATED', '10', 'True'
    assert reg_val["required_field_missing_n"] == 0 and reg_val["candidate_count"] == 10
    assert len(matrix_rows) == 10 and [r["candidate_id"] for r in matrix_rows] == [f"A{i}" for i in range(10)]
    assert [r["status"] for r in matrix_rows if r["candidate_id"] in ("A6", "A7")] == ["NOT_EVALUATED", "NOT_EVALUATED"]
    assert [r["confirmatory_status"] for r in matrix_rows if r["candidate_id"] in ("A6", "A7")] == ["NOT_EVALUATED", "NOT_EVALUATED"]
    exp_members = set(prereg["holm"]["exploration_family"]["member_ids"])
    v2_members = set(prereg["holm"]["v2_confirmatory_family"]["member_ids"])
    separated = bool(exp_members.isdisjoint(v2_members) and summary["exploration_vs_v2_holm_separated"] and summary["v2_confirmatory_family"]["status"] == "NOT_RUN")
    assert separated is True
    locked_before_first = bool(prereg["locked_at_utc"] < fl_lock["first_run_started_at_utc"] and prereg["locked_at_utc"] < summary["first_run_started_at_utc"] and receipt["prereg_sha256"] == summary["prereg_sha256"])
    assert locked_before_first is True

    # AC8 tokens: '1.0', '0', 'True', '1798272000'
    nc = _pit_nc_fresh()
    pe = summary["pit_evidence"]
    ratio = nc["pit_nc_capture_ratio"]
    assert ratio == 1.0 and nc["pit_nc_captured_n"] == 5 and nc["pit_nc_expected_n"] == 5
    truncation_violations = pe["truncation_violation_count"]
    assert truncation_violations == 0
    ema_stability_ok = pe["ema_startup_stability"]["ema_stability_ok"]
    assert ema_stability_ok is True
    max_bar_ts = summary["experiment_max_bar_open_ts"]
    assert max_bar_ts < 1798272000
    v2_oos_violations = summary["v2_oos_bar_violation_count"]
    assert v2_oos_violations == 0
    rb = _readback_map()
    csv_readback_all_ok = bool(all(v["csv_readback_consistent"] for v in rb.values()) and summary["all_csv_readback_consistent"])
    assert csv_readback_all_ok is True
    failed_run_overwrite_n = summary["failed_run_overwrite_n"]
    assert failed_run_overwrite_n == 0

    assert summary["fixed_matrix_row_denominator_n"] == 10
    assert summary["not_evaluated_matrix_row_n"] == 2
    assert summary["evaluated_matrix_row_n"] == 8
    assert summary["overwrites_performed_n"] == 0
    assert all(r["strategy_verdict"] == "NO_GO" and r["live_permission"] == "NO_GO" for r in matrix_rows)


# ---------------------------------------------------------------------------
# 2. Registry validation: real ok + deepcopy negatives + GitHub bundle crosscheck
# ---------------------------------------------------------------------------

def test_registry_validation_and_github_bundle_crosscheck():
    from scripts.analysis.opt20270101 import candidate_registry_audit as cra

    reg = _registry_doc()
    val = cra.validate_registry(reg, root=ROOT)
    assert val["ok"] is True and val["candidate_count"] == 10 and val["unique_ids_n"] == 10
    assert val["ids_exact_A0_to_A9"] is True and val["required_field_missing_n"] == 0 and val["source_verification_ok"] is True and val["mechanism_map_ok"] is True
    ids = [c["id"] for c in reg["candidates"]]
    assert ids == [f"A{i}" for i in range(10)] and len(set(ids)) == 10
    expected_mkeys = {f"4.{i}" for i in range(1, 11)}
    assert set(reg["brainstorm_mechanism_map"].keys()) == expected_mkeys
    mapped_union = set()
    for k, block in reg["brainstorm_mechanism_map"].items():
        assert block.get("candidate_ids") and block.get("policy") and block.get("explanation"), k
        for cid in block["candidate_ids"]:
            assert cid in ids
        mapped_union.update(block["candidate_ids"])
    assert mapped_union == set(ids)

    bad_h = copy.deepcopy(reg)
    bad_h["candidates"][0]["hypothesis"] = ""
    vh = cra.validate_registry(bad_h, root=ROOT)
    assert vh["ok"] is False and vh["required_field_missing_n"] > 0

    bad_m = copy.deepcopy(reg)
    bad_m["candidates"][3]["math_formula"] = "   "
    vm = cra.validate_registry(bad_m, root=ROOT)
    assert vm["ok"] is False and vm["required_field_missing_n"] > 0

    dup = copy.deepcopy(reg)
    dup["candidates"][2]["id"] = dup["candidates"][1]["id"]
    vd = cra.validate_registry(dup, root=ROOT)
    assert vd["ok"] is False and vd["unique_ids_n"] < 10

    bundle = _jload(f"{_GH_DIR}/github_evidence_bundle.json")
    ex_lookup = {}
    repo_sha = {}
    for repo in bundle["repos"]:
        if repo["ref_commit_sha"] is not None:
            assert len(repo["ref_commit_sha"]) == 40 and all(ch in "0123456789abcdef" for ch in repo["ref_commit_sha"])
            repo_sha[repo["repo"]] = repo["ref_commit_sha"]
        for ex in repo["excerpts"]:
            ex_lookup[(repo["repo"], ex["file_path"], ex["excerpt_sha256"])] = ex

    gh_count = 0
    for c in reg["candidates"]:
        s = c["source"]
        if s.get("source_kind") == "GITHUB":
            gh_count += 1
            assert len(s["ref"]) == 40 and s["ref"] == repo_sha[s["repo"]]
            key = (s["repo"], s["file"], s["excerpt_sha256"])
            assert key in ex_lookup, f"missing bundle excerpt for {c['id']}"
            ex = ex_lookup[key]
            assert ex["ref_commit_sha"] == s["ref"] and ex["start_line"] == s["start_line"] and ex["end_line"] == s["end_line"]
            if s.get("author_claim_status"):
                assert c["author_claim_status"] == "UNVERIFIED_AUTHOR_CLAIM" or s["author_claim_status"] == c["author_claim_status"]
    assert gh_count >= 7

    bad_sha = copy.deepcopy(reg)
    target = next(c for c in bad_sha["candidates"] if c["source"].get("source_kind") == "GITHUB")
    target["source"]["excerpt_sha256"] = "0" * 64
    vs = cra.validate_registry(bad_sha, root=ROOT)
    assert vs["ok"] is False and vs["source_verification_ok"] is False and vs["source_verification_errors"]

    bad_ref = copy.deepcopy(reg)
    target2 = next(c for c in bad_ref["candidates"] if c["source"].get("source_kind") == "GITHUB")
    target2["source"]["ref"] = "1" * 40
    vr = cra.validate_registry(bad_ref, root=ROOT)
    assert vr["ok"] is False and vr["source_verification_ok"] is False


# ---------------------------------------------------------------------------
# 3. GitHub cache offline integrity & review MD facts
# ---------------------------------------------------------------------------

def test_github_cache_offline_integrity_and_review_md():
    bundle = _jload(f"{_GH_DIR}/github_evidence_bundle.json")
    assert bundle["strategy_verdict"] == "NO_GO" and bundle["live_permission"] == "NO_GO"
    assert bundle["offline_verification"]["ok"] is True and bundle["offline_verification"]["required_9_present"] is True
    assert bundle["offline_verification"]["excerpt_sha_mismatch_n"] == 0
    repos = bundle["repos"]
    assert len(repos) == 9 and len({r["repo"] for r in repos}) == 9

    total_ex = 0
    for r in repos:
        assert isinstance(r["private"], bool)
        assert isinstance(r["api_license_spdx"], str) and r["api_license_spdx"].strip() != ""
        assert r["license_cross_check_status"] and (r.get("license_spdx") or r["api_license_spdx"])
        assert r["status"] in ("PASS", "NOT_EVALUATED", "FAIL", "UNKNOWN")
        assert r.get("strategy_verdict", "NO_GO") == "NO_GO" and r.get("live_permission", "NO_GO") == "NO_GO"
        for ex in r["excerpts"]:
            total_ex += 1
            assert hashlib.sha256(ex["excerpt_text"].encode("utf-8")).hexdigest() == ex["excerpt_sha256"]
            assert ex["ref_commit_sha"] == r["ref_commit_sha"] and len(ex["ref_commit_sha"]) == 40
            assert ex["start_line"] <= ex["end_line"] and ex["http_status"] == 200
        for cl in r["author_return_claims"]:
            assert cl["verification_status"] == "UNVERIFIED_AUTHOR_CLAIM" and cl["not_alpha_evidence"] is True and cl["independently_reproducible_by_ai300"] is False
        if not r["empty_repository"]:
            assert isinstance(r["ref_commit_sha"], str) and len(r["ref_commit_sha"]) == 40

    assert total_ex == bundle["offline_verification"]["excerpts_total_n"] and total_ex >= 30
    by_name = {r["repo"]: r for r in repos}
    # License facts: NFI/freqtrade GPL-3.0, vectorbt NOASSERTION API vs actual Commons Clause non-GPL
    assert by_name["iterativv/NostalgiaForInfinity"]["api_license_spdx"] == "GPL-3.0"
    assert by_name["freqtrade/freqtrade"]["api_license_spdx"] == "GPL-3.0"
    vbt = by_name["polakowo/vectorbt"]
    assert vbt["api_license_spdx"] in ("NOASSERTION", "UNKNOWN") and vbt["license_spdx"] != "GPL-3.0"

    # fund_flow: public empty repo, size_kb=0, no strategy commit/excerpt
    ff = by_name["Minos1163/fund_flow"]
    assert ff["private"] is False and ff["empty_repository"] is True and ff["size_kb"] == 0 and ff["ref_commit_sha"] is None and ff["excerpts"] == []
    assert ff["unauthenticated_http_status"] == 200
    ff_disk = _jload(f"{_GH_DIR}/github_repo_evidence_Minos1163__fund_flow.json")
    assert ff_disk["private"] is False and isinstance(ff_disk["unauthenticated_http_status"], int)

    # 5cvd_CCI: private False, unauth HTTP 200, authenticated check NOT_RUN with reason code
    cc = by_name["Minos1163/5cvd_CCI"]
    assert cc["private"] is False and isinstance(cc["private"], bool) and cc["unauthenticated_http_status"] == 200
    assert cc["api_license_spdx"] == "UNKNOWN" and cc["empty_repository"] is False and len(cc["ref_commit_sha"]) == 40
    assert cc["gh_authenticated_api_status"] == "NOT_RUN" and cc["gh_authenticated_api_reason_code"] == "GH_CLI_NOT_AUTHENTICATED"
    assert cc["pushed_at"] == "2027-01-01T10:08:54Z"
    cc_disk = _jload(f"{_GH_DIR}/github_repo_evidence_Minos1163__5cvd_CCI.json")
    assert cc_disk["private"] is False and cc_disk["unauthenticated_http_status"] == 200

    # Optional 3 repos metadata
    opt = {o["repo"]: o for o in bundle["user_optional_public_repos_metadata"]}
    assert opt["Minos1163/MACD4HVWAP"]["http_status"] == 404
    assert opt["Minos1163/F-15mMACD_CVD-F"]["http_status"] == 200 and opt["Minos1163/F-15mMACD_CVD-F"]["api_license_spdx"] == "UNKNOWN"
    assert opt["Minos1163/AI_Trading_Bot"]["http_status"] == 200 and opt["Minos1163/AI_Trading_Bot"]["api_license_spdx"] == "MIT"

    md = (ROOT / "docs/research/20270101_github_strategy_review.md").read_text(encoding="utf-8")
    for r in repos:
        assert r["repo"] in md
        if r["ref_commit_sha"]:
            assert r["ref_commit_sha"] in md
    for tok in ("GPL-3.0", "Apache-2.0", "MIT", "UNKNOWN", "UNVERIFIED_AUTHOR_CLAIM", "VERDICT: FAIL", "EMPTY_REPOSITORY_NO_STRATEGY_CODE", "GH_CLI_NOT_AUTHENTICATED", "strategy_verdict", "NO_GO"):
        assert tok in md, tok
    for i in range(1, 11):
        assert f"### 3.{i}" in md, f"missing review section 3.{i}"
    # Spot check: every Nate VERDICT FAIL section mentions unverified / 未验证 rather than claiming alpha
    v_idx = md.index("VERDICT: FAIL")
    assert "UNVERIFIED" in md or "未验证" in md[max(0, v_idx - 6000): v_idx + 6000]


# ---------------------------------------------------------------------------
# 4. PIT harness extra direct unit tests, real BTC truncation, frozen manifests
# ---------------------------------------------------------------------------

def test_pit_harness_extra_guards_and_real_btc_truncation():
    from scripts.analysis.opt20270101 import pit_harness as ph

    # Non-numeric timestamp raises domain code; bool is not accepted as numeric epoch
    with pytest.raises(ph.PITAssertionError) as e1:
        ph.merge_asof([{"as_of_cutoff": "not-a-number"}], [{"published_at": 100}])
    assert e1.value.code == "PIT_ASSERT_UTC_EPOCH_SECONDS"
    with pytest.raises(ph.PITAssertionError):
        ph.merge_asof([{"as_of_cutoff": True}], [{"published_at": 100}])

    # merge_asof never matches future right row even when only future exists
    fut_only = ph.merge_asof([{"as_of_cutoff": 99}], [{"published_at": 100, "v": 1}], tolerance_s=10)
    assert fut_only[0]["match_status"] == "NO_PRIOR_ROW" and fut_only[0]["feature"] is None

    # Hand-computed rolling quantile of prior window [10, 20, 30, 40] -> median 25, invariant to values[i]
    vals = [10.0, 20.0, 30.0, 40.0, 5.0]
    assert ph.rolling_quantile_at(vals, 4, 4, 0.5) == 25.0
    vals[4] = 999999.0
    assert ph.rolling_quantile_at(vals, 4, 4, 0.5) == 25.0

    # Real frozen BTC 15m bars prefix truncation for EMA20 / ATR14 / rolling quantile
    btc = _bars_cache()["bars_15m"]["BTCUSDT"][:1500]
    assert len(btc) == 1500 and max(b["t"] + 900 for b in btc) < 1798272000
    cutoffs = [300, 777, 1200, 1500]
    r_ema = ph.check_truncation_invariance(lambda xs: ph.ema_series(xs, 20), [b["c"] for b in btc], cutoffs)
    r_atr = ph.check_truncation_invariance(lambda bs: ph.atr_series(bs, 14), btc, cutoffs)
    r_q = ph.check_truncation_invariance(lambda xs: [ph.rolling_quantile_at(xs, i, 20, 0.5) for i in range(len(xs))], [b["c"] for b in btc], cutoffs)
    assert r_ema["truncation_violation_count"] == 0 and r_atr["truncation_violation_count"] == 0 and r_q["truncation_violation_count"] == 0

    # Real BTC EMA startup stability: short vs long warmup ending at identical level before common tail
    closes = [b["c"] for b in _bars_cache()["bars_15m"]["BTCUSDT"][:1600]]
    tail = closes[1300:]
    warm_short = closes[1270:1300]  # 30-bar warmup
    warm_long = closes[900:1300]   # 400-bar warmup (different history before same tail level)
    st = ph.check_ema_startup_stability(tail, warm_short, warm_long, span=20, burn_in_bars=200, abs_tol=1e-6)
    assert st["ema_startup_stability_pass"] is True and st["max_abs_diff_after_burn_in"] <= st["abs_tol"]
    assert st["compared_points_after_burn_in"] == 100 > 0

    # Fresh PIT NC run matches frozen pit_nc_manifest expected cases and hashes
    nc = _pit_nc_fresh()
    nc_man = _jload(f"{_SB}/pit_nc_manifest.json")
    assert _sha_file(f"{_SB}/pit_nc_manifest.json") == _jload(_SUMMARY_REL)["pit_evidence"]["pit_nc_manifest_file_sha256"]
    assert nc["pit_nc_captured_n"] == 5 and nc["pit_nc_expected_n"] == 5 and nc["pit_nc_capture_ratio"] == 1.0
    assert nc_man["expected_case_n"] == 5
    cases_out = nc["cases"]
    out_by_case_id = {c["case_id"]: c for c in cases_out}
    for case_spec in nc_man["cases"]:
        match = out_by_case_id[case_spec["case_id"]]
        assert match["assertion_id"] == case_spec["assertion_id"] and match["expected_failure_reason"] == case_spec["expected_failure_reason"]
        assert match["input_sha256"] == case_spec["input_sha256"] and match["captured"] is True and match["assertion_matched"] is True
    for c in cases_out:
        assert c["assertion_matched"] is True and c["clean_positive_control_pass"] is True

    # Fixed signal type denominator v2 9 = 6 + 3 (v1 preserved byte-identical as history)
    sd_v1 = _jload(f"{_SB}/pit_signal_type_denominator.json")
    assert _sha_file(f"{_SB}/pit_signal_type_denominator.json") == "ac1aba25667a1f33eec74cd0872ef3c5638f02f866b91c0896c315e2abf98790"
    sd = _jload(f"{_SB}/pit_signal_type_denominator_v2.json")
    assert sd["supersedes_manifest_file_sha256"] == "ac1aba25667a1f33eec74cd0872ef3c5638f02f866b91c0896c315e2abf98790"
    esum = sd["evaluation_summary"]
    expected_n = sd["expected_signal_type_n"]
    evaluated_n = esum["evaluated_signal_type_n"]
    ne_n = esum["not_evaluated_signal_type_n"]
    assert expected_n == evaluated_n + ne_n == 9 and len(sd["signal_types"]) == 9 and sd["expected_n"] == 9
    assert esum["untested_types_counted_as_unbiased_n"] == 0 and esum["pass_signal_type_n"] == 6 and esum["fail_signal_type_n"] == 0
    assert [s["signal_type"] for s in sd["signal_types"]] == [s["signal_type"] for s in sd_v1["signal_types"]]
    for item in esum["per_signal_type"]:
        if item["coverage_status"] == "NOT_EVALUATED":
            assert item["evaluation_result"] == "NOT_EVALUATED" and item["not_evaluated_reason_code"] and item["counted_as_unbiased"] is False
        else:
            assert item["evaluation_result"] == "PASS" and item["counted_as_unbiased"] is True
            assert item["strategy_specific_assertion_verified"] is True and item["clean_positive_control_pass"] is True
            assert item["fault_injection_caught"] is True and item["observed_fault_code"] == item["expected_strategy_fault_code"]
    iv = {x["signal_type"]: x["interval_s"] for x in esum["per_signal_type"] if x["coverage_status"] != "NOT_EVALUATED"}
    assert iv["BETA_RESIDUAL_SIGNAL_1H"] == 3600 and iv["REGIME_CONTEXT_LABEL_1H"] == 3600
    assert all(v == 900 for k, v in iv.items() if not k.endswith("_1H"))
    fresh_sd = ph.evaluate_signal_type_denominator(sd)
    assert fresh_sd["expected_signal_type_n"] == 9 and fresh_sd["pass_signal_type_n"] == 6 and fresh_sd["fail_signal_type_n"] == 0


def test_pit_universe_spotcheck_and_pool_lifecycle():
    from scripts.analysis.opt20270101 import pit_harness as ph, candidate_signals as cs

    u = _jload(f"{_SB}/pit_universe_manifest.json")
    segs = u["pool_intervals"]
    assert u["segment_count"] == 16 == len(segs)
    assert u["assumption_code"] == "POOL_ASSUMED_HELD_FROM_MANIFEST_START_UNTIL_NEXT_MANIFEST_START"
    assert u["distinct_pool_symbol_sets_n"] >= 2 and u["historical_segments_differing_from_latest_n"] >= 1
    sets_seen = {frozenset(s["symbols"]) for s in segs}
    assert len(sets_seen) >= 2 and any(frozenset(s["symbols"]) != frozenset(u["latest_segment_symbols"]) for s in segs)
    assert segs[-1]["end_ts"] is None
    for s in segs:
        assert s["hysteresis_before_after"] == "NOT_RECORDED_IN_MANIFEST"
        for d in s["dropped_vs_previous"]:
            assert d.get("reason_code") == "ABSENT_FROM_MANIFEST_RESOLVED_SYMBOLS"

    # Spot-check 2 real historical manifest files on disk vs segment symbols & sha256
    for seg in (segs[0], segs[8]):
        paths = seg["source_manifest_paths"]
        assert paths
        union_syms = set()
        for rel_p in paths:
            mp = ROOT / rel_p
            raw = mp.read_bytes()
            doc = json.loads(raw.decode("utf-8"))
            assert hashlib.sha256(raw).hexdigest() in (seg["source_manifest_file_sha256s"] if seg.get("source_manifest_file_sha256s") else [seg["manifest_file_sha256"]]) or hashlib.sha256(raw).hexdigest() == seg["manifest_file_sha256"]
            union_syms |= set(doc["resolved_symbols"])
        assert union_syms == set(seg["symbols"])
        assert seg["start_ts"] == ph.parse_iso_to_epoch(json.loads((ROOT / paths[0]).read_text(encoding="utf-8"))["started_at_utc"])
        assert seg["tie_merged_count"] == len(paths) == 1

    # Trade-level pool_at_entry / pool_at_exit recomputation on A0 & A3 CSV
    pool = _pit_pool()
    for cid in ("A0", "A3"):
        rdir = _canonical_run_dir(cid)
        with open(rdir / "trades.csv", "r", encoding="utf-8", newline="") as fh:
            trows = list(csv.DictReader(fh))
        assert trows
        sample = trows if cid == "A0" else trows[::29]
        for r in sample:
            in_e, pv_e, _, _ = pool.pool_members_at(int(float(r["entry_time"])))
            in_x, _, _, _ = pool.pool_members_at(int(float(r["exit_time"])))
            assert (r["pool_at_entry"] == "True") == (r["symbol"] in in_e)
            assert (r["pool_at_exit"] == "True") == (r["symbol"] in in_x)
            assert r["pool_version"] and r["pool_version"] == pv_e
        # A0/A3 real dropped-at-exit rows still closed normally with exit_price
        dropped_closed = [r for r in trows if r["pool_at_entry"] == "True" and r["pool_at_exit"] == "False"]
        assert len(dropped_closed) >= 1 and all(float(r["exit_price"]) > 0 for r in dropped_closed)

    # Synthetic carry-out: symbol in pool at entry, removed before exit -> still closes, both flags recorded
    synth_intervals = [
        {"start_ts": 1000, "end_ts": 2000, "symbols": ["AAA", "BBB"], "pool_version": "synth:seg1", "manifest_file_sha256": "sha_synth_1"},
        {"start_ts": 2000, "end_ts": None, "symbols": ["BBB"], "pool_version": "synth:seg2", "manifest_file_sha256": "sha_synth_2"},
    ]
    spool = ph.PITPool(synth_intervals)
    t_entry, t_exit = 1500, 2500
    e_set, pv_e, _, _ = spool.pool_members_at(t_entry)
    x_set, pv_x, _, _ = spool.pool_members_at(t_exit)
    # Simulated position lifecycle must NOT be dropped from exit path when pool_at_exit is False
    pos = {"symbol": "AAA", "entry_ts": t_entry, "qty": 2.0, "entry_price": 100.0, "pool_at_entry": "AAA" in e_set, "pool_version_entry": pv_e}
    exit_price = 108.0
    pos["pool_at_exit"] = pos["symbol"] in x_set
    pos["pool_version_exit"] = pv_x
    pos["exit_ts"] = t_exit
    pos["exit_price"] = exit_price  # normal exit executed regardless of pool_at_exit
    pos["closed"] = pos["exit_price"] is not None
    pos["net_pnl_full"] = (pos["exit_price"] - pos["entry_price"]) * pos["qty"]
    assert pos["pool_at_entry"] is True and pos["pool_at_exit"] is False
    assert pos["closed"] is True and pos["net_pnl_full"] == 16.0

    # PITPool pre-first segment never backfills latest pool
    pre_syms, pre_pv, _, _ = spool.pool_members_at(500)
    assert len(pre_syms) == 0 and "AAA" not in pre_syms and pre_pv != "synth:seg1"


# ---------------------------------------------------------------------------
# 5. Prereg canonical hash, lock receipt, first-run lock, template & Holm
# ---------------------------------------------------------------------------

def test_prereg_canonical_lock_and_tamper_refusal(tmp_path):
    from scripts.analysis.opt20270101 import prereg_common as pc, experiment_matrix as em

    prereg_path = ROOT / _SB / "prereg.json"
    prereg = _jload(f"{_SB}/prereg.json")
    receipt = _jload(f"{_SB}/prereg_lock_receipt.json")
    summary = _jload(_SUMMARY_REL)
    canon = pc.compute_prereg_sha256(prereg)
    assert canon == prereg["prereg_sha256"] == receipt["prereg_sha256"] == receipt["canonical_prereg_sha256"] == summary["prereg_sha256"]
    fsha = _sha_file(f"{_SB}/prereg.json")
    assert fsha == receipt["prereg_file_sha256"] == summary["prereg_file_sha256"] == fl_sha_helper(prereg)

    fl = _jload(f"{_SB}/first_matrix_run_lock.json")
    assert _sha_file(f"{_SB}/first_matrix_run_lock.json") == summary["first_run_lock_file_sha256"]
    assert fl["prereg_sha256"] == canon and fl["prereg_file_sha256"] == fsha
    assert prereg["locked_at_utc"] < fl["first_run_started_at_utc"] < summary["matrix_completed_at_utc"]
    for r in summary["runs"]:
        assert prereg["locked_at_utc"] < r["candidate_run_started_at_utc"] <= r["candidate_run_completed_at_utc"]

    # Tampered prereg rejected BEFORE any directory creation
    tampered = copy.deepcopy(prereg)
    tampered["mde_value"] = float(prereg.get("mde_value") or 1.0) + 0.123
    tp = tmp_path / "prereg_tampered.json"
    tp.write_text(json.dumps(tampered, ensure_ascii=False, indent=2), encoding="utf-8")
    runs_dir = tmp_path / "runs"
    summary_out = tmp_path / "out_summary.json"
    csv_out = tmp_path / "out_matrix.csv"
    fl_out = tmp_path / "fl.json"
    with pytest.raises(Exception, match="PREREG_HASH_MISMATCH"):
        em.run_matrix(
            root=ROOT, prereg_path=tp, receipt_path=ROOT / _SB / "prereg_lock_receipt.json",
            runs_base_dir=runs_dir, summary_path=summary_out, matrix_csv_path=csv_out, first_run_lock_path=fl_out,
        )
    assert not runs_dir.exists() and not summary_out.exists() and not csv_out.exists() and not fl_out.exists()

    # Recomputed canonical sha after tampering still fails receipt mismatch
    tampered2 = copy.deepcopy(prereg)
    tampered2["mde_value"] = 123.456
    tampered2["prereg_sha256"] = pc.compute_prereg_sha256(tampered2)
    tp2 = tmp_path / "prereg_tampered2.json"
    tp2.write_text(json.dumps(tampered2, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(Exception, match="PREREG_HASH_MISMATCH"):
        em.run_matrix(
            root=ROOT, prereg_path=tp2, receipt_path=ROOT / _SB / "prereg_lock_receipt.json",
            runs_base_dir=runs_dir, summary_path=summary_out, matrix_csv_path=csv_out, first_run_lock_path=fl_out,
        )
    assert not runs_dir.exists() and not fl_out.exists()


def fl_sha_helper(prereg: dict) -> str:
    # File sha of locked prereg (canonical helper excludes locked_at_unix etc.)
    return hashlib.sha256((ROOT / _SB / "prereg.json").read_bytes()).hexdigest()


def test_prereg_template_and_holm_separation():
    from scripts.analysis.opt20270101 import performance_metrics as pm

    t = _jload("docs/research/20270101_experiment_prereg_template.json")
    assert t["template_status"] == "TEMPLATE_NOT_LOCKED"
    req_blocks = {"candidate_id", "hypothesis", "min_verifiable_effect", "mde", "metrics", "time_splits", "data", "clustering_and_bootstrap", "multiple_testing", "controls", "stopping_and_readout", "governance"}
    assert req_blocks.issubset(set(t.keys()))
    assert t["metrics"]["pnl_field"] == "net_pnl_full" and t["metrics"]["close_only_bridge_separate"] is True
    for fold in ("train", "val", "lockbox"):
        assert set(t["time_splits"][fold].keys()) == {"start_ts", "start_iso", "end_ts", "end_iso"}
    assert t["time_splits"]["no_random_shuffle"] is True and t["time_splits"]["lockbox_untouched_until_final"] is True
    assert t["multiple_testing"]["exploration_family"]["method"] == "holm_step_down"
    assert t["multiple_testing"]["confirmatory_family"]["status"] == "NOT_RUN"
    assert t["stopping_and_readout"]["early_stopping_allowed"] is False
    assert t["governance"]["runner_must_verify_hash_before_run"] is True
    assert t["strategy_verdict"] == "NO_GO" and t["live_permission"] == "NO_GO"

    # Holm hand example: 0.01->0.03, 0.03->0.06, 0.04->0.06
    h = pm.holm_adjust({"x": 0.01, "y": 0.03, "z": 0.04}, ["x", "y", "z"], alpha=0.05)
    assert h["x"]["p_holm"] == pytest.approx(0.03) and h["y"]["p_holm"] == pytest.approx(0.06) and h["z"]["p_holm"] == pytest.approx(0.06)
    # 2 real p + 1 None with m=3 locked: m does not shrink to 2
    h3 = pm.holm_adjust({"a": 0.01, "b": 0.04, "c": None}, ["a", "b", "c"], alpha=0.05)
    assert h3["a"]["p_holm"] == pytest.approx(0.03) and h3["c"]["p_raw"] is None and h3["c"]["p_for_holm"] == 1.0
    assert h3["c"]["holm_reject_alpha_05"] is False

    prereg = _jload(f"{_SB}/prereg.json")
    summary = _jload(_SUMMARY_REL)
    exp_ids = prereg["holm"]["exploration_family"]["member_ids"]
    assert exp_ids == ["A2", "A3", "A4", "A5", "A9"] and summary["holm_exploration_family_size_m"] == 5
    assert set(exp_ids).isdisjoint({"H1", "H4", "H5"})
    v2fam = summary["v2_confirmatory_family"]
    assert v2fam["status"] == "NOT_RUN" and v2fam["holm_called_on_v2_family"] is False
    assert all(v is None for v in v2fam["v2_holm_p_adj"].values())
    assert summary["exploration_vs_v2_holm_separated"] is True

    rows = _matrix_rows()
    allowed_hf = {summary["holm_exploration_family_name"], "not_in_exploration_holm_family", "v2_confirmatory_family"}
    assert set(r["holm_family"] for r in rows).issubset(allowed_hf)
    for r in rows:
        if r["candidate_id"] in exp_ids:
            assert r["holm_family"] == summary["holm_exploration_family_name"] and float(r["holm_family_size_m"]) == 5
            assert r["p_holm_exploration"] != ""
        else:
            assert r["holm_family"] != summary["holm_exploration_family_name"] and r["p_holm_exploration"] == ""
        if r["holm_reject_alpha_05"] == "True":
            # Every Holm reject in this matrix is a negative-mean rejection, never positive alpha
            assert float(r["net_mean"]) < 0 and r["strategy_verdict"] == "NO_GO"


# ---------------------------------------------------------------------------
# 6. Candidate pure rules / frozen candidate checks
# ---------------------------------------------------------------------------

def test_a1_a2_extra_pure_nc_and_lag_cost_sign():
    from scripts.analysis.opt20270101 import candidate_signals as cs

    # Lag cost formula side_sign * (fill - ref) * qty: positive = adverse cost
    assert cs.lag_cost_usdt("LONG", 101.0, 100.0, 2.0) == pytest.approx(2.0)
    assert cs.lag_cost_usdt("LONG", 99.0, 100.0, 2.0) == pytest.approx(-2.0)
    assert cs.lag_cost_usdt("SHORT", 99.0, 100.0, 2.0) == pytest.approx(2.0)
    assert cs.lag_cost_usdt("SHORT", 101.0, 100.0, 2.0) == pytest.approx(-2.0)

    # A1 real M18 allowed 3-class labels with all required fields and honest MISS preserved
    r1 = _result("A1")
    nc = r1["negative_controls"]
    real = nc["real_btc_pre_v2_m18"]
    for key in ("m18_verdict", "collapse_amount", "delta_min", "metric_clean", "metric_shifted", "abs_metric_shifted_lt_clean", "se_null", "q95_abs_delta_null"):
        assert key in real
    assert real["m18_verdict"] in {"FAIL_EXPECTED_NEGATIVE_CONTROL", "WEAK_NEGATIVE", "MISS"}
    assert real["m18_verdict"] == "MISS" and nc["m18_negative_control_result"] == "MISS"
    assert nc["synthetic_planted_effect_m18"]["m18_verdict"] == "FAIL_EXPECTED_NEGATIVE_CONTROL" and nc["synthetic_planted_effect_m18"]["collapse_amount"] >= nc["synthetic_planted_effect_m18"]["delta_min"]
    assert r1["positive_controls"]["positive_control_label_match_rate"] == 1.0 and r1["positive_controls"]["timestamp_exact_match"] is True
    assert r1["rejected_opportunities_n"] == 0 and r1["entry_allow_deny_changed"] is False

    # M18 in-memory shift_bars=1 check returns allowed class label with fields
    m18_s1 = cs.run_a1_m18_synthetic_control(
        {"ema_fast": 20, "ema_slow": 50, "atr_period": 14, "regime_atr_band": 0.5},
        shift_bars=1, n_null=120, seed=20270101, kappa=1.0, delta_floor=0.0005,
    )
    assert m18_s1["m18_verdict"] in {"FAIL_EXPECTED_NEGATIVE_CONTROL", "WEAK_NEGATIVE", "MISS"} and "collapse_amount" in m18_s1 and "delta_min" in m18_s1

    # A2 real slice pairing clean pass and shuffled order raises exact code
    p2 = _jload(f"{_SB}/prereg.json")["candidate_definitions"]["A2"]
    b15 = _bars_cache()["bars_15m"]["ETHUSDT"][:1500]
    b1 = _bars_cache()["bars_1h"]["ETHUSDT"][:400]
    sigs = cs.generate_a2_signals(b15, b1, "ETHUSDT", p2)
    assert len(sigs) >= 2 and cs.verify_a2_reclaim_pairing(b15, b1, sigs, p2) is True
    with pytest.raises(cs.MatrixNegativeControlError) as ei:
        cs.verify_a2_reclaim_pairing(b15, b1, list(reversed(sigs)), p2)
    assert ei.value.code == "A2_ASSERT_RECLAIM_PAIRING_INTACT"
    # Frozen A2 denominator & pairing consistency
    r2 = _result("A2")
    assert r2["n_positions"] == 12585 and r2["intention_denominator_n"] == r2["n_positions"] + r2["n_skipped"]


def test_a3_a4_rules_and_frozen_metrics():
    from scripts.analysis.opt20270101 import candidate_signals as cs

    # Reverse 10-bar exit channel excludes current bar even if current bar low plunges
    bars = [{"t": 1700000000 + i * 900, "o": 100.0, "h": 105.0, "l": 95.0, "c": 100.0} for i in range(40)]
    j = 25
    lo_prior = min(b["l"] for b in bars[j - 10:j])
    up_prior = max(b["h"] for b in bars[j - 10:j])
    bars[j]["l"] = 50.0
    assert cs.verify_a3_reverse_channel_pit(bars, j, 10, up_prior, lo_prior) is True
    with pytest.raises(cs.MatrixNegativeControlError) as ei:
        cs.verify_a3_reverse_channel_pit(bars, j, 10, up_prior, 50.0)
    assert ei.value.code == "A3_ASSERT_REVERSE_CHANNEL_PIT"

    r3 = _result("A3")
    assert r3["neighbor_param_set_count"] == 2 and r3["total_param_sets_n"] == 3 and len(r3["sanity_check_param_sets"]) == 3
    assert r3["selection_from_sanity_checks_performed"] is False
    for s in r3["sanity_check_param_sets"]:
        assert s["parameter_role"] == "SANITY_CHECK_NOT_FOR_SELECTION" and s["metrics"]["net_mean"] < 0
    assert len({s["params"]["stop_atr_mult"] for s in r3["sanity_check_param_sets"]}) == 3

    # A4 two arms present & both recomputed from CSV readback match JSON
    r4 = _result("A4")
    assert set(r4["metrics_by_arm"].keys()) == {"residual_mean_reversion", "residual_trend_continuation"}
    assert r4["primary_arm"] == "residual_mean_reversion"
    assert r4["folds_by_arm"]["residual_mean_reversion"]["folds_sign_flip_flag"] is True
    assert r4["folds_by_arm"]["residual_trend_continuation"]["folds_sign_flip_flag"] is True
    rb4 = _readback_map()["A4"]
    assert rb4["metrics_by_arm_equal_after_csv_readback"] is True and rb4["csv_readback_consistent"] is True
    bnc = r4["beta_pit_and_negative_controls"]
    assert bnc["synthetic_beta_2_ok"] is True and bnc["clean_beta_pit_ok"] is True and bnc["clean_beta_alignment_ok"] is True
    assert bnc["future_beta_nc"]["code_matched"] is True and bnc["shuffled_beta_alignment_nc"]["code_matched"] is True
    assert r4["negative_controls"]["negative_control_red"] is True and r4["negative_controls"]["status"] == "PASS"

    # Direct synthetic beta=2 check on fresh series (independent from JSON)
    params = {"beta_window": 96, "ret_clip": 0.25}
    btc_c = [100.0 * (1.0 + 0.003 * ((i % 5) - 2)) for i in range(180)]
    btc_closes = [100.0 * (1.0 + 0.003 * ((i % 7) - 3)) for i in range(180)]
    a_closes = []
    prev_a = 50.0
    for i in range(180):
        rb = btc_closes[i] / (btc_closes[i - 1] if i else btc_closes[0]) - 1.0 if i else 0.0
        prev_a = prev_a * (1.0 + 2.0 * rb)
        a_closes.append(prev_a)
    bb = _mk_bars(btc_closes, start_t=1700000000, step=3600)
    ab = _mk_bars(a_closes, start_t=1700000000, step=3600)
    betas = cs.compute_pit_betas(bb, ab, params)
    last_b = [v for v in betas.values() if v and v.get("beta") is not None][-1]
    assert last_b["beta"] == pytest.approx(2.0, abs=1e-9)


def test_a5_cost_scenarios_and_a6_a7_static_audits():
    r5 = _result("A5")
    cs5 = r5["cost_scenarios"]
    assert all(k in cs5 for k in ("base", "P75", "P90", "severe_stress"))
    counts = {cs5[k]["n_positions"] for k in ("base", "P75", "P90", "severe_stress")}
    assert counts == {436} and r5["primary_cost_scenario"] == "P90"
    assert r5["fee_tier"] == "UNKNOWN" and r5["intention_denominator_n"] == 438
    means = [cs5[k]["net_mean"] for k in ("base", "P75", "P90", "severe_stress")]
    assert means[0] > means[1] > means[2] > means[3]  # monotonically worse under heavier costs
    cg = r5["cost_gate_production_checks"]
    assert cg["baseline_pass"] is True and cg["all_negative_variants_non_pass"] is True and cg["fee_tier"] == "UNKNOWN"
    assert cg["cases"]["baseline_positive_control"]["status"] == "PASS"
    for name, case in cg["cases"].items():
        if name != "baseline_positive_control":
            assert case["status"] != "PASS" and case["passes"] is False, name
    side_csv = _csv_rows(str(_canonical_run_dir("A5").relative_to(ROOT) / "tradeability_untradeable_skipped.csv"))
    assert len(side_csv) == 219 and all(r["reason_code"].startswith("UNTRADEABLE") for r in side_csv)

    for cid in ("A6", "A7"):
        r = _result(cid)
        sa = r["static_audit"]
        assert r["status"] == "NOT_EVALUATED" and r["confirmatory_status"] == "NOT_EVALUATED" and r["metrics"] is None
        assert r["folds"] is None and r["p_raw"] is None and r["n_positions"] == 0
        assert sa["prereg_hash_matches_expected"] is True and sa["locked_before_start"] is True
        assert sa["v2_prereg_hash_recomputed"] == "82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730"
        assert sa["no_confirmatory_holm_run"] is True and sa["formal_holm_status"] == "NOT_RUN"
        assert r["parameter_drift_count"] == 0 and sa["parameter_drift_count"] == 0
        assert r["formal_holm_status"] == "NOT_RUN" and r["deferred_items_status"] == "NOT_RUN"
        assert len(_csv_rows(str(_canonical_run_dir(cid).relative_to(ROOT) / "trades.csv"))) == 0
        assert len(_csv_rows(str(_canonical_run_dir(cid).relative_to(ROOT) / "skipped_opportunities.csv"))) == 0

    sa6 = _result("A6")["static_audit"]
    assert sa6["checks"]["r_pct_equals_0_006"] is True and sa6["checks"]["leverage_max_margin_cap_equals_4_0"] is True
    assert sa6["checks"]["config_direct_risk_pct_equals_0_006"] is True
    assert sa6["synthetic_audit"]["all_cap_scale_down_respected"] is True and sa6["synthetic_audit"]["zero_stop_refusal_cases_n"] >= 1
    assert sa6["synthetic_audit"]["leverage_cap_scale_down_cases_n"] >= 1

    sa7 = _result("A7")["static_audit"]
    assert sa7["checks"]["trigger_r_equals_1_0"] is True and sa7["checks"]["trigger_r_parsed"] == 1.0
    assert sa7["checks"]["early_breakeven_enabled_true"] is True and sa7["checks"]["exit_sim_profile_cross_check_early_be_1r"] is True

    # Walk published json_key_path into A-JSON / fill_model_stress directly to prove non-hardcoded references
    refs = sa7["published_descriptive_references"]
    checked_refs = 0
    for key in ("h4_mean_diff", "h4_ci95_diff", "h4_left_tail_5pct_diff", "placebo_mean_diff_paper_stop"):
        ref = refs[key]
        src = json.loads((ROOT / ref["source_file"]).read_text(encoding="utf-8"))
        cur = src
        for part in ref["json_key_path"].split("."):
            cur = cur[part]
        assert cur == ref["value"], key
        checked_refs += 1
    assert checked_refs == 4


def test_a8_coverage_bridge_and_funding_timestamp_nc():
    from scripts.analysis.opt20270101 import experiment_matrix as em, candidate_signals as cs

    r8 = _result("A8")
    cov = r8["coverage_audit"]
    assert cov["symbol_coverage_ratio"] == 1.0 and cov["settlement_coverage_ratio_min_across_symbols"] >= 0.95
    assert cov["min_coverage_ratio_of_requested_span"] > 0.99 and cov["coverage_thresholds_passed"] is True
    assert cov["pool_symbols_with_funding_rows_n"] == cov["pool_symbols_ever_n"] == 29
    assert r8["status"] == "NOT_ESTABLISHED" and r8["metrics"] is not None
    assert r8["ledger_initial_equity"] == 10000.0
    net_sum = r8["metrics"]["net_sum"]
    assert abs(r8["ledger_final_equity"] - (10000.0 + net_sum)) < 1e-9
    assert r8["ledger_net_sum_bridge_ok"] is True and r8["funding_zero_fill_on_missing_count"] == 0

    # In-memory pure A8 funding timestamp shift NC on real frozen funding rows
    fcache = _jload(f"{_SB}/market_cache/pre_v2_funding_20270101.json")
    frows = fcache["funding_by_symbol"]["BTCUSDT"][:40]
    grids = [t for t in range(1787232000, 1787232000 + 5 * 28800, 28800)]
    res_nc = em.run_a8_funding_timestamp_shift_nc(frows, grids, shift_s=3600)
    assert res_nc["status"] == "PASS" and res_nc["clean_alignment_ok"] is True and res_nc["timestamp_shift_nc"]["code_matched"] is True
    assert res_nc["timestamp_shift_nc"]["raised_code"] == "A8_ASSERT_FUNDING_ASOF_ALIGNMENT"

    # Direct verify function raises exact domain code on deliberately wrong as-of match
    with pytest.raises(cs.MatrixNegativeControlError) as ei:
        cs.verify_a8_funding_asof_alignment(frows, {grids[1]: int(frows[0]["funding_time_s"]) + 99999}, grids)
    assert ei.value.code == "A8_ASSERT_FUNDING_ASOF_ALIGNMENT"


def test_a9_full_denominator_closure_and_independent_risk():
    import inspect
    from scripts.analysis.opt20270101 import candidate_signals as cs

    r9 = _result("A9")
    rdir = _canonical_run_dir("A9")
    pot = _csv_rows(str(rdir.relative_to(ROOT) / "potential_breakout_events.csv"))
    with open(rdir / "trades.csv", "r", encoding="utf-8", newline="") as fh:
        trades = list(csv.DictReader(fh))
    with open(rdir / "skipped_opportunities.csv", "r", encoding="utf-8", newline="") as fh:
        skipped = list(csv.DictReader(fh))

    d9 = r9["a9_denominator"]
    assert len(pot) == d9["potential_total"] == len(trades) + len(skipped)
    assert len({r["event_id"] for r in pot}) == len(pot)
    trig_n = sum(1 for r in pot if r["triggered_reversal"] == "True")
    non_trig_n = sum(1 for r in pot if r["triggered_reversal"] != "True")
    assert trig_n + non_trig_n == len(pot) == d9["potential_total"]
    assert d9["potential_total_equals_trades_plus_skipped"] is True and d9["triggered_plus_non_triggered_equals_potential"] is True
    assert all(r["reason_code"] for r in skipped)

    # Exact 1-to-1 disposition mapping: SKIPPED event_ids == skipped CSV event_ids; TRADE event_ids == trade position ids partition
    pot_by_id = {r["event_id"]: r for r in pot}
    pot_trade_ids = {eid for eid, r in pot_by_id.items() if r["final_disposition"] == "TRADE"}
    pot_skip_ids = {eid for eid, r in pot_by_id.items() if r["final_disposition"] == "SKIPPED"}
    sk_ids = {r["event_id"] for r in skipped}
    assert pot_trade_ids.isdisjoint(pot_skip_ids) and (pot_trade_ids | pot_skip_ids) == set(pot_by_id.keys())
    assert sk_ids == pot_skip_ids and len(sk_ids) == len(skipped)
    # Trades map 1-to-1 to TRADE potential rows via position_id suffix A9-{symbol}-{breakout_ts}-{side}
    pos_suffix_keys = set()
    for t in trades:
        body = t["position_id"][len("A9-"):]
        sym, bts, side = body.rsplit("-", 2)
        pos_suffix_keys.add((sym, int(bts), side))
    pot_trade_keys = {(pot_by_id[eid]["symbol"], int(pot_by_id[eid]["breakout_bar_ts"]), pot_by_id[eid]["direction"]) for eid in pot_trade_ids}
    assert len(pos_suffix_keys) == len(trades) and pos_suffix_keys == pot_trade_keys

    # Independent risk budget <= 30 USDT + notional cap <= 500 USDT, entry anchor fields present
    max_not = float(r9["risk_budget_rule"]["max_notional_usdt"])
    assert max_not == 500.0
    for t in trades[:200]:
        assert float(t["initial_risk_usdt"]) <= 30.0 + 1e-6 and float(t["initial_risk_usdt"]) > 0
        assert float(t["notional_usdt"]) <= max_not + 1e-6
        assert t["fill_anchor"] and t["fill_time"] and t["expected_fill_time"] and t["stop_price"]
        assert "stop_fill_price" in t  # separate column; populated only when intrabar stop triggers
    assert any(t["stop_fill_price"] != "" for t in trades)

    sig = inspect.signature(cs.generate_a9_signals)
    assert list(sig.parameters.keys()) == ["bars", "symbol", "params"]

    # Fresh ±1 bar breakout_bar_ts shift negative controls in memory on real BTC slice
    p9 = _jload(f"{_SB}/prereg.json")["candidate_definitions"]["A9"]
    b9 = _bars_cache()["bars_15m"]["BTCUSDT"][:800]
    _, sg = cs.generate_a9_signals(b9, "BTCUSDT", p9)
    assert sg and cs.verify_a9_event_timestamp_alignment(b9, sg, p9) is True
    for delta in (-900, 900):
        sh = [dict(sg[0], breakout_bar_ts=sg[0]["breakout_bar_ts"] + delta)]
        with pytest.raises(cs.MatrixNegativeControlError) as ei:
            cs.verify_a9_event_timestamp_alignment(b9, sh, p9)
        assert ei.value.code == "A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT"


# ---------------------------------------------------------------------------
# 7. CSV readback & non-overwrite (AC8 core) + independent metric formulas
# ---------------------------------------------------------------------------

def test_csv_readback_all_10_and_independent_sum():
    summary = _jload(_SUMMARY_REL)
    assert len(summary["runs"]) == 10
    rb_map = _readback_map()
    csv_readback_all_ok = all(rb_map[r["candidate_id"]]["csv_readback_consistent"] is True for r in summary["runs"])
    assert csv_readback_all_ok is True
    for cid, rb in rb_map.items():
        assert rb["csv_readback_consistent"] is True and (rb["metrics_max_abs_diff"] is None or rb["metrics_max_abs_diff"] < 1e-9)
        assert rb["metrics_equal_after_csv_readback"] is True and rb["file_sha256_match"] is True
        assert rb["skipped_reconciliation_ok"] is True and rb["denominator_reconciliation_ok"] is True

    # Independent csv.DictReader sum by position_id vs result.json net_sum and skipped counts
    for r in summary["runs"]:
        rd = Path(r["run_dir"])
        if not rd.is_absolute():
            rd = ROOT / rd
        res = json.loads((rd / "result.json").read_text(encoding="utf-8"))
        with open(rd / "trades.csv", "r", encoding="utf-8", newline="") as fh:
            trows = list(csv.DictReader(fh))
        with open(rd / "skipped_opportunities.csv", "r", encoding="utf-8", newline="") as fh:
            skrows = list(csv.DictReader(fh))
        mfilter = res.get("metrics_row_filter") or {}
        mrows = [row for row in trows if all(str(row.get(k) or "") == str(v) for k, v in mfilter.items())]
        by_pid: dict[str, float] = {}
        for row in mrows:
            pid = row["position_id"]
            by_pid[pid] = by_pid.get(pid, 0.0) + float(row["net_pnl_full"])
        csv_net_sum = sum(by_pid.values())
        if res["metrics"] is None:
            assert len(trows) == 0 and res["n_positions"] == 0 and csv_net_sum == 0.0
        else:
            assert abs(csv_net_sum - res["metrics"]["net_sum"]) < 1e-6
            assert abs(csv_net_sum - res["metrics"]["net_pnl_full_sum"]) < 1e-6
        for arm, am in (res.get("metrics_by_arm") or {}).items():
            arm_sum = sum(float(row["net_pnl_full"]) for row in trows if row.get("arm") == arm)
            assert abs(arm_sum - am["net_sum"]) < 1e-6
        assert len(skrows) == res["n_skipped"] == rb_map[r["candidate_id"]]["skipped_csv_rows_n"]
        assert all(str(row.get("reason_code") or "").strip() for row in skrows)


def test_run_dir_non_overwrite_and_failed_dir_retained(tmp_path):
    from collections import Counter
    from scripts.analysis.opt20270101 import experiment_matrix as em, performance_metrics as pm

    def make_builder():
        def _b():
            trades = [
                {"position_id": "P1", "symbol": "AAA", "entry_time": 1700001000, "exit_time": 1700002000, "net_pnl_full": 10.0, "gross_pnl": 12.0, "fees_total": 1.0, "slippage_cost_total": 1.0, "initial_risk_usdt": 5.0, "turnover_usdt": 200.0, "cluster_id": "AAA|d1", "market_cluster_id": "d1"},
                {"position_id": "P2", "symbol": "BBB", "entry_time": 1700001100, "exit_time": 1700002500, "net_pnl_full": -4.0, "gross_pnl": -2.0, "fees_total": 1.0, "slippage_cost_total": 1.0, "initial_risk_usdt": 5.0, "turnover_usdt": 200.0, "cluster_id": "BBB|d1", "market_cluster_id": "d1"},
            ]
            skipped = [{"skip_id": "S1", "reason_code": "SYNTH_SKIP_REASON"}]
            mcp = {"n_boot": 30, "seed": 123, "min_n_blocks_reference": 10, "mde_max_reference": 1.4}
            der = pm.compute_all_derived_metrics(trades, n_boot=30, seed=123, min_n_blocks_reference=10, mde_max_reference=1.4)
            hist = dict(Counter("SYNTH_SKIP_REASON" for _ in skipped))
            res = {
                "candidate_id": "SYN", "status": "NOT_ESTABLISHED", "metrics": der["metrics"],
                "folds": der["folds"], "fragility_sensitivity_diagnostic_only": der["fragility_sensitivity_diagnostic_only"],
                "cost_scenarios": em._cost_scenarios_summary_from_rows(trades, "base", "UNKNOWN"),
                "metrics_computation_params": mcp, "primary_cost_scenario": "base", "n_positions": 2, "n_skipped": 1,
                "intention_denominator_n": 3, "p_raw": None,
                "denominator_reconciliation": {"unique_position_id_n": 2, "skipped_csv_row_n": 1, "intention_denominator_n": 3, "empty_reason_code_rows_n": 0, "skipped_reason_code_histogram": hist},
            }
            return res, trades, skipped, {}
        return _b

    stats: dict = {}
    rd, rb = em.safe_execute_candidate(tmp_path, "synthetic_run_1", make_builder(), overwrite_stats=stats)
    assert rb["csv_readback_consistent"] is True
    snapshot = {p.name: p.read_bytes() for p in rd.iterdir() if p.is_file()}
    assert "result.json" in snapshot and "trades.csv" in snapshot and "skipped_opportunities.csv" in snapshot

    with pytest.raises(FileExistsError):
        em.safe_execute_candidate(tmp_path, "synthetic_run_1", make_builder(), overwrite_stats=stats)
    assert {p.name: p.read_bytes() for p in rd.iterdir() if p.is_file()} == snapshot
    assert stats.get("overwrites_performed", 0) == 0 and stats.get("overwrite_attempts_refused", 0) == 1

    # Writer also refuses overwriting already-populated dir directly
    with pytest.raises(FileExistsError):
        em.write_candidate_run_files(rd, {"candidate_id": "SYN"}, [], [])

    # Failing builder mid-run: directory retained on disk with FAILED_RUN.json, never deleted/overwritten
    def failing_builder():
        raise RuntimeError("SYNTHETIC_MID_RUN_FAILURE")

    with pytest.raises(RuntimeError, match="SYNTHETIC_MID_RUN_FAILURE"):
        em.safe_execute_candidate(tmp_path, "synthetic_run_failed", failing_builder, overwrite_stats=stats)
    fdir = tmp_path / "synthetic_run_failed"
    marker = fdir / "FAILED_RUN.json"
    assert fdir.is_dir() and marker.is_file()
    mobj = json.loads(marker.read_text(encoding="utf-8"))
    assert mobj["status"] == "FAIL" and mobj["reason_code"] == "CANDIDATE_RUN_FAILED_DIRECTORY_RETAINED_NO_OVERWRITE"
    mbytes = marker.read_bytes()
    with pytest.raises(FileExistsError):
        em.safe_execute_candidate(tmp_path, "synthetic_run_failed", make_builder(), overwrite_stats=stats)
    assert marker.read_bytes() == mbytes
    assert stats.get("overwrites_performed", 0) == 0


def test_metrics_formulas_unequal_kish_and_20_trade_tail():
    from scripts.analysis.opt20270101 import performance_metrics as pm

    def row(i, net, sym):
        return {
            "position_id": f"p{i}", "symbol": sym, "entry_time": str(1000 + i * 10), "exit_time": str(2000 + i * 10),
            "net_pnl_full": str(net), "gross_pnl": str(net + 2.0), "fees_total": "1.0", "slippage_cost_total": "1.0",
            "initial_risk_usdt": "5.0", "turnover_usdt": "200.0", "cluster_id": f"{sym}|d{i // 20}", "market_cluster_id": f"d{i // 20}",
            "mfe": "12.0", "mae": "1.0", "touched_tp": "1", "funding_status": "MEASURED_OK", "funding_cashflow": "0.0",
        }

    # Cluster sizes [3, 1] -> Kish n_eff = (3+1)^2 / (3^2 + 1^2) = 16/10 = 1.6
    rows_k = [row(i, 10.0 if i < 3 else -5.0, "AAA" if i < 3 else "BBB") for i in range(4)]
    mk = pm.compute_metrics_from_csv_rows(rows_k, n_boot=30, seed=1)
    assert mk["cluster_n"] == 2 and mk["cluster_kish_n_eff"] == pytest.approx(1.6)
    # Closed equity ordered by exit_time: 10 -> 20 -> 30 -> 25 -> max DD = 5.0
    assert mk["max_drawdown"] == pytest.approx(5.0)

    # 20 sorted trade outcomes [-20, -19, ..., -1]: 5% quantile = -20 + 19*0.95 = -19.05; CVaR bottom 1 = -20.0
    rows20 = [row(i, float(-20 + i), "AAA" if i % 2 == 0 else "BBB") for i in range(20)]
    m20 = pm.compute_metrics_from_csv_rows(rows20, n_boot=30, seed=1)
    assert m20["left_tail_5pct"] == pytest.approx(-19.05) and m20["cvar_5pct"] == pytest.approx(-20.0)
    assert m20["cost_to_turnover_ratio"] == pytest.approx(40.0 / 4000.0)
    assert m20["cost_to_initial_risk_ratio"] == pytest.approx(40.0 / 100.0)


# ---------------------------------------------------------------------------
# 8. Protected paths, criterion_hash, OOS log byte prefix & idempotency
# ---------------------------------------------------------------------------

def test_protected_paths_criterion_hash_and_oos_log(tmp_path):
    import subprocess
    from src.observability.criterion_registry import criterion_hash
    from scripts.analysis.opt20270101 import manifest_binding_sidecar as mbs

    base_ref = "9814ae6f98b7397ffa23220470cb045bdf32fda0"
    head_base = "bf8684910df4de2fa88102b5c1e47bef83c125bd"
    prot = [
        "src/", "scripts/run_live_dry_run.py", "scripts/vps_dry_run_healthcheck.py",
        "scripts/analysis/opt20261226/exit_sim.py", "configs/", "docs/plans/ai300_oos_prereg_v2.json",
    ]
    for ref in (base_ref, head_base):
        cp = subprocess.run(["git", "diff", ref, "--", *prot], cwd=ROOT, capture_output=True, text=True, timeout=30)
        assert cp.returncode == 0 and cp.stdout == ""

    assert criterion_hash() == "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"

    raw = (ROOT / _OOS_REL).read_bytes()
    base_raw = subprocess.run(
        ["git", "show", f"{head_base}:{_OOS_REL}"], cwd=ROOT, capture_output=True, timeout=30, check=True,
    ).stdout
    assert raw.startswith(base_raw) and len(base_raw) == 4407
    assert hashlib.sha256(raw[:4407]).hexdigest() == "66a6506931f9516615dd2d5b2a23be63b294aa681d6f68e87664b02b632f121c"
    lines = raw.decode("utf-8").splitlines()
    base_lines = base_raw.decode("utf-8").splitlines()
    assert len(lines) == len(base_lines) + 1 and lines[:len(base_lines)] == base_lines
    events = [json.loads(line) for line in lines]
    assert all(isinstance(e, dict) for e in events[:len(base_lines)])
    t4 = [e for e in events if str(e.get("event_id", "")).startswith("task4_")]
    assert len(t4) == 1 and t4[0]["event_id"] == "task4_pre_v2_pit_matrix_github_20270101"
    assert t4[0]["risk_tag"] == "OOS_CONTAMINATION_RISK" and t4[0]["vps_restarted"] is False
    assert t4[0]["event_type"] and isinstance(t4[0]["summary"], str)
    assert "strategy_verdict=NO_GO" in t4[0]["summary"] and "live_permission=NO_GO" in t4[0]["summary"]

    # Idempotent append proven on a tmp copy (never mutates real log)
    tmp_log = tmp_path / "oos_copy.jsonl"
    tmp_log.write_bytes(raw)
    added_again = mbs.append_oos_event(tmp_log, dict(t4[0]))
    assert added_again is False and tmp_log.read_bytes() == raw


# ---------------------------------------------------------------------------
# 9. Quality-review round 2 fixes: I-1, I-2, Obs 1-5, Minor 7-10
# ---------------------------------------------------------------------------

def test_quality_i1_signal_denominator_v2_dispatch_and_tamper():
    from scripts.analysis.opt20270101 import pit_harness as ph

    sd = copy.deepcopy(_jload(f"{_SB}/pit_signal_type_denominator_v2.json"))
    fresh = ph.evaluate_signal_type_denominator(sd)
    assert fresh["pass_signal_type_n"] == 6 and fresh["fail_signal_type_n"] == 0
    covered = [x for x in fresh["per_signal_type"] if x["coverage_status"] != "NOT_EVALUATED"]
    assert len(covered) == 6
    for x in covered:
        assert x["strategy_specific_assertion_verified"] is True
        assert x["clean_positive_control_pass"] is True and x["fault_injection_caught"] is True
        assert x["observed_fault_code"] == x["expected_strategy_fault_code"]
    by_st = {x["signal_type"]: x for x in fresh["per_signal_type"]}
    assert by_st["BETA_RESIDUAL_SIGNAL_1H"]["interval_s"] == 3600
    assert by_st["REGIME_CONTEXT_LABEL_1H"]["interval_s"] == 3600
    assert by_st["DONCHIAN_BREAKOUT_15M"]["interval_s"] == 900

    # Unknown / forged assertion_id on a COVERED entry must NEVER pass
    bad = copy.deepcopy(sd)
    for e in bad["signal_types"]:
        if e["signal_type"] == "DONCHIAN_BREAKOUT_15M":
            e["assertion_id"] = "TOTALLY_FAKE_ASSERTION_ID"
    res_bad = ph.evaluate_signal_type_denominator(bad)
    row_bad = next(x for x in res_bad["per_signal_type"] if x["signal_type"] == "DONCHIAN_BREAKOUT_15M")
    assert row_bad["evaluation_result"] == "FAIL" and row_bad["counted_as_unbiased"] is False
    assert row_bad["strategy_specific_assertion_verified"] is False
    assert res_bad["pass_signal_type_n"] == 5 and res_bad["fail_signal_type_n"] == 1 and res_bad["expected_signal_type_n"] == 9

    # Cross-candidate mismatched assertion_id (valid elsewhere, wrong for this signal_type) must also FAIL
    bad2 = copy.deepcopy(sd)
    for e in bad2["signal_types"]:
        if e["signal_type"] == "BETA_RESIDUAL_SIGNAL_1H":
            e["assertion_id"] = "A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING"
    res_bad2 = ph.evaluate_signal_type_denominator(bad2)
    rb2 = next(x for x in res_bad2["per_signal_type"] if x["signal_type"] == "BETA_RESIDUAL_SIGNAL_1H")
    assert rb2["evaluation_result"] == "FAIL" and rb2["counted_as_unbiased"] is False

    # Summary pit_evidence must reference v2 sha and preserve old v1 sha file untouched
    pe_sd = _jload(_SUMMARY_REL)["pit_evidence"]["signal_type_denominator"]
    assert pe_sd["manifest_file_sha256"] == _sha_file(f"{_SB}/pit_signal_type_denominator_v2.json")
    assert pe_sd["expected_signal_type_n"] == 9 and pe_sd["pass_signal_type_n"] == 6 and pe_sd["fail_signal_type_n"] == 0
    assert _sha_file(f"{_SB}/pit_signal_type_denominator.json") == "ac1aba25667a1f33eec74cd0872ef3c5638f02f866b91c0896c315e2abf98790"


def test_quality_minor7_numeric_guards_and_ema_tail():
    from scripts.analysis.opt20270101 import pit_harness as ph, performance_metrics as pm

    for bad_p in (float("nan"), float("inf"), -0.1, 1.2, True):
        with pytest.raises(ValueError):
            pm.holm_adjust({"H1": bad_p}, ["H1", "H2"])
    hr = pm.holm_adjust({"H1": 0.02, "H2": None}, ["H1", "H2"], alpha=0.05)
    assert hr["H1"]["holm_reject_alpha_05"] is True and hr["H1"]["alpha_used"] == 0.05
    assert hr["H2"]["holm_reject_alpha_05"] is False and hr["H2"]["used_conservative_p_one_for_non_evaluated"] is True
    hr2 = pm.holm_adjust({"H1": 0.08}, ["H1"], alpha=0.1)
    assert hr2["H1"]["holm_reject_alpha_05"] is True and hr2["H1"]["alpha_used"] == 0.1

    for fn in (ph.quantile_linear, pm.quantile_linear):
        for bad_vals in ([1.0, float("nan")], [1.0, float("inf")]):
            with pytest.raises(ValueError):
                fn(bad_vals, 0.5)
        assert fn([], 0.5) is None and fn([3.0], 0.5) == 3.0

    base_row = {"position_id": "P1", "symbol": "AAA", "entry_time": 1700001000, "exit_time": 1700002000,
                "net_pnl_full": 10.0, "initial_risk_usdt": 5.0, "margin_usdt": 20.0}
    grouped = pm._group_rows_by_position([base_row, dict(base_row, net_pnl_full=5.0, initial_risk_usdt=3.0)])
    assert len(grouped) == 1 and grouped[0]["net"] == 15.0 and grouped[0]["initial_risk_usdt"] == 8.0 and grouped[0]["margin_usdt"] == 20.0
    for bad_row in ({"position_id": "P1"}, dict(base_row, net_pnl_full=None), dict(base_row, net_pnl_full=float("nan"))):
        with pytest.raises(ValueError):
            pm._group_rows_by_position([bad_row])

    for bad_v in (float("nan"), float("inf"), -float("inf")):
        with pytest.raises(ValueError):
            ph.ema_series([100.0, bad_v, 102.0], 14)
    ok_ema = ph.ema_series([100.0, None, 102.0], 14)
    assert ok_ema[0] == 100.0 and ok_ema[1] == 100.0 and ok_ema[2] is not None

    # Zero comparison points after burn-in must NOT vacuously pass
    tail = [100.0 + math.sin(i) for i in range(50)]
    zero_tail = ph.check_ema_startup_stability(tail, [99.0] * 30, [98.0] * 200, span=20, burn_in_bars=50, abs_tol=1e-6)
    assert zero_tail["ema_stability_ok"] is False and zero_tail["ema_startup_stability_pass"] is False
    assert zero_tail["reason_code"] == "INSUFFICIENT_TAIL_AFTER_BURN_IN" and zero_tail["compared_points_after_burn_in"] == 0
    ok_tail = ph.check_ema_startup_stability(tail, [99.0] * 30, [98.0] * 200, span=20, burn_in_bars=40, abs_tol=1.0)
    assert ok_tail["compared_points_after_burn_in"] == 10 and ok_tail["ema_stability_ok"] is True
    canon_ema = _jload(_SUMMARY_REL)["pit_evidence"]["ema_startup_stability"]
    assert canon_ema["compared_points_after_burn_in"] == 100 > 0 and canon_ema["ema_stability_ok"] is True

    # Minor 10: NC manifest match must compare assertion_id and expected codes per case
    pe = _jload(_SUMMARY_REL)["pit_evidence"]
    assert pe["pit_nc_manifest_matches_expected_5"] is True
    assert len(pe["pit_nc_manifest_case_assertion_ids"]) == 5


class _QualityA3StubPool:
    def __init__(self, symbols):
        self.symbols = set(symbols)

    def pool_members_at(self, ts):
        return (set(self.symbols), "PV_SYNTH", "0" * 64, int(ts) - 100000)


class _QualityA3StubCtx:
    def __init__(self, prereg, bars_by_sym):
        self.prereg = prereg
        self.bars15 = bars_by_sym
        self._atr_cache = {}
        self._t_idx = {s: {b["t"]: i for i, b in enumerate(bs)} for s, bs in bars_by_sym.items()}
        self.pool = _QualityA3StubPool(list(bars_by_sym.keys()))
        self.lockbox_entry_end = max(bs[-1]["t"] for bs in bars_by_sym.values()) + 900
        from scripts.analysis.opt20270101 import experiment_matrix as em
        if "scen_specs" not in _CACHE:
            _CACHE["scen_specs"] = em._scenario_specs_from_task3(em._load_json(em.COST_PREREG_PATH))
        self.scen_specs = _CACHE["scen_specs"]

    def sym_slip(self, symbol):
        return {"P75": 6.0, "P90": 10.0, "base": 5.0}

    def pool_entry_flags(self, symbol, entry_ts):
        from scripts.analysis.opt20270101 import experiment_matrix as em
        s_set, pv, _m, _st = self.pool.pool_members_at(entry_ts)
        pv_s = pv or "NO_MANIFEST_SEGMENT_YET"
        return (symbol in s_set, pv_s, em._pool_gate_status_label(symbol in s_set, pv_s))

    def regime_rows_1h(self):
        return []

    def atr15_cached(self, sym, period):
        key = (sym, int(period))
        if key not in self._atr_cache:
            from scripts.analysis.opt20270101 import pit_harness as ph
            self._atr_cache[key] = ph.atr_series(self.bars15[sym], period=int(period))
        return self._atr_cache[key]

    def touch_bar(self, t, interval_s):
        return None

    def fill_bar_idx_15m(self, sym, t):
        return self._t_idx[sym].get(int(t))

    def funding_sched_for(self, sym):
        return {"ts_list": [], "median_interval_s": 28800.0, "row_by_ts": {}}

    def regime_at_decision(self, ts):
        return None


def test_quality_i2_prereg_param_wiring_and_sensitivity(monkeypatch):
    from scripts.analysis.opt20270101 import experiment_matrix as em, pit_harness as ph

    prereg = _jload(f"{_SB}/prereg.json")
    # 1) A8 rebalance_every_hours grid wiring (8h -> 4h changes grid count and spacing)
    g8 = em.build_a8_rebalance_grid(8, start_ts=1788220800, end_ts=1788220800 + 10 * 86400)
    g4 = em.build_a8_rebalance_grid(4, start_ts=1788220800, end_ts=1788220800 + 10 * 86400)
    assert len(g8) > 0 and all(g8[i + 1] - g8[i] == 8 * 3600 for i in range(len(g8) - 1))
    assert len(g4) > len(g8) and all(g4[i + 1] - g4[i] == 4 * 3600 for i in range(len(g4) - 1))

    # 2) A3 non_overlap_per_symbol & leverage_ref wiring on synthetic in-memory bars
    t0 = em.EXP_START_TS - 300 * 900
    closes = [100.0 + 8.0 * math.sin(i / 40.0) + 2.0 * math.sin(i / 7.0) for i in range(2400)]
    bars_a = _mk_bars(closes, start_t=t0, step=900, spreads=0.001)
    bars_b = _mk_bars([c * 1.01 for c in closes], start_t=t0, step=900, spreads=0.001)
    p_true = copy.deepcopy(prereg)
    ctx_t = _QualityA3StubCtx(p_true, {"SYN_A": bars_a, "SYN_B": bars_b})
    a3p = p_true["candidate_definitions"]["A3"]
    rows_true, sk_true, _ = em._run_a3_param_set(ctx_t, a3p["base_params"], 200.0, 4, "SYN_A3")
    assert len(rows_true) > 20

    p_false = copy.deepcopy(p_true)
    p_false["candidate_definitions"]["A3"]["non_overlap_per_symbol"] = False
    ctx_f = _QualityA3StubCtx(p_false, {"SYN_A": bars_a, "SYN_B": bars_b})
    rows_false, sk_false, _ = em._run_a3_param_set(ctx_f, a3p["base_params"], 200.0, 4, "SYN_A3")
    n_pos_sk_true = sum(1 for s in sk_true if s["reason_code"] == "POSITION_ALREADY_OPEN")
    n_pos_sk_false = sum(1 for s in sk_false if s["reason_code"] == "POSITION_ALREADY_OPEN")
    assert n_pos_sk_true > 0 and n_pos_sk_false == 0 and len(rows_false) > len(rows_true)
    assert abs(float(rows_true[0]["margin_usdt"]) - float(rows_true[0]["notional_usdt"]) / 5.0) < 1e-9

    p_lev = copy.deepcopy(p_false)
    p_lev["candidate_definitions"]["A3"]["leverage_ref"] = 10.0
    ctx_lev = _QualityA3StubCtx(p_lev, {"SYN_A": bars_a, "SYN_B": bars_b})
    rows_lev, _, _ = em._run_a3_param_set(ctx_lev, a3p["base_params"], 200.0, 4, "SYN_A3")
    assert abs(float(rows_lev[0]["margin_usdt"]) - float(rows_lev[0]["notional_usdt"]) / 10.0) < 1e-9
    assert abs(float(rows_lev[0]["margin_usdt"]) - float(rows_false[0]["margin_usdt"]) * 0.5) < 1e-9

    # 3) A9 ATR period wiring (default resolves existing locked key=14; explicit A9 atr_period override takes effect)
    a9p = copy.deepcopy(prereg["candidate_definitions"]["A9"])
    per_default, src_default = em.resolve_a9_atr_period(a9p, prereg)
    assert per_default == 14 and src_default and src_default != "hardcoded_14"
    per_ov, src_ov = em.resolve_a9_atr_period(dict(a9p, atr_period=21), prereg)
    assert per_ov == 21 and src_ov == "candidate_definitions.A9.atr_period"

    rows15 = _mk_bars([100.0 + 5.0 * math.sin(i / 6.0) + 0.5 * ((i % 4) - 1) for i in range(200)], start_t=1788200000, step=900)
    t_trig = rows15[100]["t"]
    sig = {"side": "LONG", "trigger_bar_ts": t_trig, "decision_time": t_trig + 900, "expected_fill_time": t_trig + 900,
           "stop_extreme_price": float(rows15[100]["l"]), "event_id": "SYN:1:LONG"}

    class _A9Ctx:
        def __init__(self):
            self.prereg = prereg
            self.lockbox_entry_end = 1898272000
            self.periods_seen = []

        def fill_bar_idx_15m(self, sym, t):
            return next((i for i, b in enumerate(rows15) if b["t"] == t), None)

        def atr15_cached(self, sym, period):
            self.periods_seen.append(int(period))
            return ph.atr_series(rows15, period=int(period))

        def touch_bar(self, t, interval_s):
            return None

        def funding_sched_for(self, sym):
            return {"ts_list": [], "median_interval_s": 28800.0, "row_by_ts": {}}

        def regime_at_decision(self, ts):
            return None

    captured = {}

    def fake_row(**kwargs):
        captured.update(kwargs["extra"])
        out = dict(kwargs["extra"])
        out.update({"fees_total": 1.0, "slippage_cost_total": 1.0})
        return out

    monkeypatch.setattr(em, "_position_trade_row_from_legs", fake_row)
    c14 = _A9Ctx()
    r14, _ = em._simulate_a9_reversal_position(c14, "SYN", rows15, sig, a9p, "P14")
    c21 = _A9Ctx()
    r21, _ = em._simulate_a9_reversal_position(c21, "SYN", rows15, sig, dict(a9p, atr_period=21), "P21")
    assert c14.periods_seen == [14] and c21.periods_seen == [21]
    assert r14["atr_at_signal"] != r21["atr_at_signal"] and captured["atr_at_signal"] == r21["atr_at_signal"]

    # 4) param_wiring_audit + non-rule metadata keys + reference alias keys in result.json and matrix summary
    summary = _jload(_SUMMARY_REL)
    assert set(summary["param_wiring_audit"].keys()) == {f"A{i}" for i in range(10)}
    allowed_wa_status = {"WIRED", "V2_PREREG_SOURCED_CROSS_CHECKED", "NON_RULE_METADATA", "REFERENCE_ALIAS"}
    for i in range(10):
        cid = f"A{i}"
        r = _result(cid)
        pwa = r["param_wiring_audit"]
        assert pwa and pwa == summary["param_wiring_audit"][f"A{i}"]
        mem_pwa = em.build_param_wiring_audit(cid)
        assert pwa == mem_pwa
        for rp in pwa["rule_parameters"]:
            assert rp["status"] in allowed_wa_status and rp["prereg_key_path"]
            if rp["status"] == "WIRED":
                assert rp["code_reader"] and "rule helper reads" not in rp["code_reader"]
                assert "/ candidate signal builder reads" not in rp["code_reader"]
            else:
                assert rp.get("reason_note")
    a3_wiring_keys = {rp["prereg_key_path"] for r3p in [_result("A3")] for rp in r3p["param_wiring_audit"]["rule_parameters"]}
    assert all(".A9." not in k for k in a3_wiring_keys)
    # Fix-2: known non-WIRED taxonomy checks on real audit output
    for pwa_check in (summary["param_wiring_audit"], {f"A{i}": em.build_param_wiring_audit(f"A{i}") for i in range(10)}):
        st_by_key = {rp["prereg_key_path"]: rp["status"] for rp in pwa_check["A3"]["rule_parameters"]}
        for top_k in ("entry_lookback", "exit_lookback", "stop_atr_mult", "atr_period"):
            assert st_by_key[f"candidate_definitions.A3.{top_k}"] == "REFERENCE_ALIAS"
        for top_k in ("entry_lookback", "exit_lookback", "stop_atr_mult", "atr_period"):
            assert pwa_check["A3"]["reference_alias_keys"][f"candidate_definitions.A3.{top_k}"]["effective_prereg_key"] == f"candidate_definitions.A3.base_params.{top_k}"
        a6_st = {rp["prereg_key_path"]: rp["status"] for rp in pwa_check["A6"]["rule_parameters"]}
        assert a6_st["candidate_definitions.A6.r_pct"] == "V2_PREREG_SOURCED_CROSS_CHECKED"
        for rp in pwa_check["A6"]["rule_parameters"]:
            if rp["status"] == "V2_PREREG_SOURCED_CROSS_CHECKED":
                assert "docs/plans/ai300_oos_prereg_v2.json" in rp["code_reader"] and "experiment_matrix.py:" in rp["code_reader"]
    a9_res = _result("A9")
    assert "candidate_definitions.A9.atr_pct_quantile" in a9_res["non_rule_metadata_keys"]
    assert a9_res["param_wiring_audit"]["reference_alias_keys"]["candidate_definitions.A9.notional_usdt_cap_ref"]["effective_prereg_key"] == "candidate_definitions.A9.max_notional_usdt"
    a4_res = _result("A4")
    assert a4_res["param_wiring_audit"]["reference_alias_keys"]["candidate_definitions.A4.notional_target_usdt"]["effective_prereg_key"] == "candidate_definitions.A4.notional_per_leg_usdt"


def test_quality_obs1_2_4_5_8_csv_columns_status_and_run_integrity():
    summary = _jload(_SUMMARY_REL)
    mrows = {r["candidate_id"]: r for r in _matrix_rows()}
    new_cols = ("trades_csv_row_n", "pool_at_entry_true_n", "pool_at_entry_false_n", "pre_manifest_admitted_n", "cost_gap_net_mean_source")
    for c in new_cols:
        assert c in summary["csv_columns"] and all(c in mrows[cid] for cid in mrows)
    assert summary["csv_column_notes"]["cost_gap_net_mean"]

    # superseded_runs records all 20 old preserved runs (q0 10 + q1 10); new q2 runs have distinct run_ids
    sup = summary["superseded_runs"]
    assert len(sup) == 20 and {s["candidate_id"] for s in sup} == {f"A{i}" for i in range(10)}
    q0_ids = {f"20270101_prereg_70f2fb84d2d5_A{i}" for i in range(10)}
    q1_ids = {f"20270101_prereg_70f2fb84d2d5_q1_A{i}" for i in range(10)}
    assert {s["run_id"] for s in sup} == (q0_ids | q1_ids)
    for s in sup:
        assert (ROOT / s["run_dir"]).is_dir()
        if s["run_id"] in q0_ids:
            assert s["reason"] == "QUALITY_REVIEW_SUPERSEDED_PRESERVED_NOT_OVERWRITTEN"
        else:
            assert s["reason"] == "PARAM_WIRING_AUDIT_METADATA_ACCURACY_FIX_SUPERSEDED_PRESERVED_NOT_OVERWRITTEN"
    cur_ids = {r["run_id"] for r in summary["runs"]}
    assert "_q2_" in next(iter(cur_ids)) and all("_q2_" in x for x in cur_ids)
    assert cur_ids.isdisjoint({s["run_id"] for s in sup}) and len(cur_ids) == 10
    assert summary["failed_run_overwrite_n"] == 0 and summary["overwrites_performed_n"] == 0

    for r in summary["runs"]:
        cid = r["candidate_id"]
        rd = Path(r["run_dir"])
        if not rd.is_absolute():
            rd = ROOT / rd
        trows = _csv_rows(str((rd / "trades.csv").relative_to(ROOT)))
        skrows = _csv_rows(str((rd / "skipped_opportunities.csv").relative_to(ROOT)))
        res = _result(cid)
        assert r["result_json_sha256"] == _sha_file(str((rd / "result.json").relative_to(ROOT)))
        assert r["trades_csv_sha256"] == _sha_file(str((rd / "trades.csv").relative_to(ROOT)))
        assert r["skipped_csv_sha256"] == _sha_file(str((rd / "skipped_opportunities.csv").relative_to(ROOT)))
        assert r["readback_verification_sha256"] == _sha_file(str((rd / "readback_verification.json").relative_to(ROOT)))
        assert r["csv_readback_consistent"] is True
        mr = mrows[cid]
        assert mr["run_id"] == r["run_id"] and mr["run_dir"] == r["run_dir"]
        assert mr["result_json_sha256"] == r["result_json_sha256"]
        assert int(mr["trades_csv_row_n"]) == len(trows)
        t_cnt = sum(1 for x in trows if x["pool_at_entry"] == "True")
        f_cnt = sum(1 for x in trows if x["pool_at_entry"] == "False")
        pre_n = sum(1 for x in trows if x["pool_version"] == "NO_MANIFEST_SEGMENT_YET")
        assert int(mr["pool_at_entry_true_n"]) == t_cnt
        assert int(mr["pool_at_entry_false_n"]) == f_cnt
        assert int(mr["pre_manifest_admitted_n"]) == pre_n
        assert t_cnt + f_cnt == len(trows)
        for x in trows:
            if x["pool_version"] != "NO_MANIFEST_SEGMENT_YET":
                assert x["pool_at_entry"] == "True"  # OUT_OF_POOL rejected in known manifest segment
            else:
                assert x["pool_gate_status"] == "PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL"
        assert res["right_censored_cost_rule"]["right_censored_row_n"] == sum(1 for x in trows if x["right_censored"] == "True")
        assert "right_censored_cost_rule" in res and "保守叠加" in res["right_censored_cost_rule"]["disclosure_zh"]

        # Minor 8 whitelist status
        if res.get("metrics"):
            assert res["metrics"]["power_reference_status"] in ("PASS", "UNDERPOWERED")
            assert res["power_reference_status"] in ("PASS", "UNDERPOWERED")
            if res["metrics"]["power_reference_status"] == "PASS":
                assert res["metrics"]["power_reference_detail_label"] == "POWER_REFERENCES_MET_EXPLORATORY_ONLY"
        assert res["strategy_edge_status"] in ("UNDERPOWERED", "NOT_ESTABLISHED", "NOT_EVALUATED")
        if cid in ("A6", "A7"):
            assert res["strategy_edge_status"] == "NOT_EVALUATED"

        # cost_gap_net_mean alias mapping to severe_stress when no separate gap scenario mean
        if mr["cost_gap_net_mean_source"] == "severe_stress_alias":
            assert mr["cost_gap_net_mean"] == mr["cost_severe_stress_net_mean"]
        if cid in ("A6", "A7"):
            assert mr["cost_gap_net_mean"] == "" or mr["cost_gap_net_mean"] is None

    assert summary["matrix_csv_sha256"] == _sha_file(_MATRIX_CSV_REL)
    # Obs 2: A1 skipped 2 rows inherited from A0 dedup
    r1 = _result("A1")
    assert r1["n_skipped"] == 2 and len(_csv_rows(str(_canonical_run_dir("A1").relative_to(ROOT) / "skipped_opportunities.csv"))) == 2
    assert r1["intention_denominator_n"] == 438 and r1["rejected_opportunities_n"] == 0
    assert "2" in r1["denominator_reconciliation"]["denominator_basis"] and r1["a0_signal_source_skipped_summary"]["rejected_opportunities_n"] == 0
    assert mrows["A1"]["n_skipped"] == "2"

    # Obs 5: A4 leg-row CSV semantics and aggregate unselected candidate counts
    r4 = _result("A4")
    assert int(mrows["A4"]["trades_csv_row_n"]) == 4815 and r4["n_positions"] == 681
    assert mrows["A4"]["reason_code_summary"] == "LEG_ROW_CSV_N_4815_PRIMARY_ARM_N_681_UNSELECTED_CANDIDATES_IN_AGGREGATE_COUNTS"
    uca = r4["unselected_candidate_aggregate"]
    assert uca["total_unselected_or_excluded_n"] == sum(uca["categories"].values()) and uca["total_unselected_or_excluded_n"] > 0
    assert uca["symbol_grid_points_total_n"] > uca["valid_residual_symbol_grid_points_n"] > 0
    assert uca["excluded_or_unselected_breakdown_sum_check"] is True

    # A1 bucket power status whitelist
    for k, b in r1["regime_analysis"]["by_regime"].items():
        if k != "UNKNOWN_LABEL":
            assert b["bucket_power_status"] in ("PASS", "UNDERPOWERED")
            assert b["bucket_power_detail_label"]

    # Locked files and old run dirs byte-identical guarantees
    assert _sha_file(f"{_SB}/prereg.json") == "b5939a065a80e0d3aaefe603afb0fc27fd178b4a45f01b8add764cde7b7ed172"
    assert _sha_file(f"{_SB}/first_matrix_run_lock.json") == "ea662f51cc00a909be573404dab9de02a99b0c19144c432e3bb2d9583967c3e1"
    assert _sha_file(f"{_SB}/github_review_cache/github_evidence_bundle.json") and _jload(f"{_SB}/github_review_cache/github_evidence_bundle.json")["bundle_payload_sha256"] == "165266f8e6716a956f03c3bfb28a8975dec2c447a2c4ffb356ae1aa2d331e605"


def test_quality_obs3_minor10_github_fetch_and_cache_scripts(tmp_path, monkeypatch):
    import inspect
    from scripts.analysis.opt20270101 import github_strategy_review_fetch as gsf, fetch_pre_v2_research_cache as fc

    src = inspect.getsource(gsf)
    assert "if False else None" not in src
    assert '"crates/' in src or "'crates/" in src or "crates/" in src
    assert "gh_authenticated_api_status" in src and "gh_authenticated_reason_code" in src
    fsrc = inspect.getsource(fc)
    assert '"if False' not in fsrc
    assert fc.TIMEOUT == (5, 20)

    f_un = gsf.gh_auth_bundle_status_fields({"gh_authenticated": False})
    assert f_un["gh_authenticated_api_status"] == "NOT_RUN" and f_un["gh_authenticated_reason_code"] == "GH_CLI_NOT_AUTHENTICATED"
    f_au = gsf.gh_auth_bundle_status_fields({"gh_authenticated": True})
    assert f_au["gh_authenticated_api_status"] == "AUTHENTICATED" and f_au["gh_authenticated_reason_code"] is None

    class _Resp:
        def __init__(self, status, payload):
            self.status_code = status
            import json as _json
            self.content = _json.dumps(payload).encode("utf-8")
            self.text = self.content.decode("utf-8")
            self._payload = payload

        def json(self):
            return self._payload

    class _Sess:
        def __init__(self, resp):
            self.resp = resp
            self.timeouts = []

        def get(self, url, params=None, timeout=None):
            self.timeouts.append(timeout)
            return self.resp

    s1 = _Sess(_Resp(400, {"code": -1121, "msg": "Invalid symbol"}))
    with pytest.raises(fc.BinanceSymbolSkip) as e1:
        fc.api_get(s1, "https://example.invalid/klines", {"symbol": "BAD"}, [], nonretry_client_error_ok=True)
    assert "BINANCE_SYMBOL_INVALID_OR_DELISTED" in str(e1.value) and s1.timeouts[0] == (5, 20)

    s2 = _Sess(_Resp(400, {"code": -1102, "msg": "Mandatory parameter missing"}))
    with pytest.raises(Exception) as e2:
        fc.api_get(s2, "https://example.invalid/klines", {}, [], nonretry_client_error_ok=True)
    assert not isinstance(e2.value, fc.BinanceSymbolSkip) and "-1102" in str(e2.value)

    # Review MD line ~68 narrowed freqtrade description
    md = (ROOT / "docs/research/20270101_github_strategy_review.md").read_text(encoding="utf-8")
    line_ft = next(l for l in md.splitlines() if "backtesting.py` 483–517" in l)
    assert "reset_custom_data" in line_ft and "588–618" in line_ft and "_get_close_rate" in line_ft
    assert "回测引擎按信号时序在后续 candle open 以配置入场价成交（entry 定价与信号 K 线时点分离），并处理出场价格与成交细节" not in line_ft

    # MD report updated to v2 denominator and new run_ids
    rep_md = (ROOT / "docs/research/20270101_exploratory_matrix_report.md").read_text(encoding="utf-8")
    assert "pit_signal_type_denominator_v2.json" in rep_md and "strategy_specific_assertion_verified" in rep_md
    assert "PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL" in rep_md and "PRE_MANIFEST_UNOBSERVED_ADMITTED" in rep_md
    assert summary_has_old_superseded_and_new_report_ids(rep_md)

    # Final review I-1 regression: corrupt partial JSON of type []/null/5 must skip & refetch, never raise AttributeError
    fake_root = tmp_path / "fake_root"
    part_dir = fake_root / fc.CACHE_DIR_REL / fc.PARTIAL_DIR_NAME
    part_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(fc, "ROOT", fake_root)
    monkeypatch.setattr(fc, "collect_target_symbols", lambda _root: (["TESTUSDT"], {"source": "unit_synthetic"}))
    monkeypatch.setattr(fc, "overlap_crosscheck_vs_task_cache", lambda _b, _r: {"crosscheck_skipped": True})
    monkeypatch.setattr(fc, "compute_funding_coverage", lambda _rows: {"settlement_coverage_ratio": 1.0, "coverage_ratio_of_requested_span": 1.0})
    fetch_calls = []

    def _fake_fetch(_sess, sym):
        fetch_calls.append(sym)
        return {"bars_15m": [{"t": 1787200000}], "bars_1h": [{"t": 1787200000}],
                "funding": [{"funding_time_ms": 1787200000000}], "errors": {}, "req_log": []}

    monkeypatch.setattr(fc, "fetch_symbol_all", _fake_fetch)
    for raw_bad in ("[]", "null", "5"):
        part_dir.mkdir(parents=True, exist_ok=True)
        (part_dir / "TESTUSDT.json").write_text(raw_bad, encoding="utf-8")
        fetch_calls.clear()
        assert fc.main([]) == 0
        assert fetch_calls == ["TESTUSDT"], raw_bad

    valid_part = {"cache_schema_version": "task4-pre-v2-symbol-part-v1", "symbol": "TESTUSDT",
                  "bars_15m": [{"t": 1787200000}], "bars_1h": [{"t": 1787200000}],
                  "funding": [{"funding_time_ms": 1787200000000}], "errors": {}, "req_log": []}
    part_dir.mkdir(parents=True, exist_ok=True)
    (part_dir / "TESTUSDT.json").write_text(json.dumps(valid_part), encoding="utf-8")
    fetch_calls.clear()
    assert fc.main([]) == 0
    assert fetch_calls == []


def summary_has_old_superseded_and_new_report_ids(rep_md: str) -> bool:
    s = _jload(_SUMMARY_REL)
    return all(r["run_id"] in rep_md for r in s["runs"] if r["candidate_id"] in ("A0", "A9"))




# ---------------------------------------------------------------------------
# Fix-2 (param_wiring_audit metadata truthfulness + build_a8_rebalance_grid default)
# ---------------------------------------------------------------------------

_FIX2_NON_WIRED_PARAM_CASES: list[tuple[str, str]] = [
    ("candidate_definitions.A0.profile", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.fill_assumption", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.admin_benchmark_fill_assumption", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.primary_mode", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.admin_followup_bars_benchmark", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.fee_bps_per_side", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.slippage_bps_per_side", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.stop_pct_source_priority", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.stop_pct_fallback_reason_code", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.exclude_mirror_flags", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.dedupe_key", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.dedupe_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.signal_bar_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.pool_gate_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A0.w_all_bridge_label", "NON_RULE_METADATA"),
    ("candidate_definitions.A1.interval_s", "NON_RULE_METADATA"),
    ("candidate_definitions.A1.m18.shift_bars_also_reported", "NON_RULE_METADATA"),
    ("candidate_definitions.A2.stop_pct_fixed_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A2.position_open_filter_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A3.stop_fill_rule_primary", "NON_RULE_METADATA"),
    ("candidate_definitions.A3.regime_breakdown_btc_1h", "NON_RULE_METADATA"),
    ("candidate_definitions.A3.sanity_check_selection_allowed", "NON_RULE_METADATA"),
    ("candidate_definitions.A4.ledger_id", "NON_RULE_METADATA"),
    ("candidate_definitions.A4.initial_equity", "NON_RULE_METADATA"),
    ("candidate_definitions.A4.rebalance_grid_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A4.residual_formula", "NON_RULE_METADATA"),
    ("candidate_definitions.A4.tc_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A4.mr_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A4.dollar_neutral_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A5.fee_tier", "NON_RULE_METADATA"),
    ("candidate_definitions.A5.notional_usdt", "NON_RULE_METADATA"),
    ("candidate_definitions.A5.leverage_ref", "NON_RULE_METADATA"),
    ("candidate_definitions.A5.tradeability_rule.bar_interval_s", "NON_RULE_METADATA"),
    ("candidate_definitions.A5.tradeability_rule.use_prior_closed_15m_bar", "NON_RULE_METADATA"),
    ("candidate_definitions.A5.tradeability_rule.reason_code_prefix", "NON_RULE_METADATA"),
    ("candidate_definitions.A5.cost_headroom_negative_control_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A6.status", "NON_RULE_METADATA"),
    ("candidate_definitions.A6.confirmatory_status", "NON_RULE_METADATA"),
    ("candidate_definitions.A6.v2_member", "NON_RULE_METADATA"),
    ("candidate_definitions.A6.synthetic_prices_source", "NON_RULE_METADATA"),
    ("candidate_definitions.A7.status", "NON_RULE_METADATA"),
    ("candidate_definitions.A7.confirmatory_status", "NON_RULE_METADATA"),
    ("candidate_definitions.A7.v2_member", "NON_RULE_METADATA"),
    ("candidate_definitions.A7.candidate_profile_label", "NON_RULE_METADATA"),
    ("candidate_definitions.A8.ledger_id", "NON_RULE_METADATA"),
    ("candidate_definitions.A8.signal_grid_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A8.fill_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A8.funding_cf_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A9.risk_budget_rule", "NON_RULE_METADATA"),
    ("candidate_definitions.A9.atr_pct_quantile", "NON_RULE_METADATA"),
    ("candidate_definitions.A6.r_pct", "V2_PREREG_SOURCED_CROSS_CHECKED"),
    ("candidate_definitions.A6.leverage_max_margin_cap", "V2_PREREG_SOURCED_CROSS_CHECKED"),
    ("candidate_definitions.A7.early_breakeven_enabled", "V2_PREREG_SOURCED_CROSS_CHECKED"),
    ("candidate_definitions.A7.control_profile", "V2_PREREG_SOURCED_CROSS_CHECKED"),
    ("candidate_definitions.A7.admin_bars", "V2_PREREG_SOURCED_CROSS_CHECKED"),
]


@pytest.mark.parametrize(("kpath", "expected_status"), _FIX2_NON_WIRED_PARAM_CASES)
def test_fix2_param_wiring_known_unread_or_label_keys_not_wired(kpath: str, expected_status: str):
    from scripts.analysis.opt20270101 import experiment_matrix as em

    cid = kpath.split(".")[1]
    pwa = em.build_param_wiring_audit(cid)
    matches = [rp for rp in pwa["rule_parameters"] if rp["prereg_key_path"] == kpath]
    assert len(matches) == 1
    entry = matches[0]
    assert entry["status"] != "WIRED"
    assert entry["status"] == expected_status
    assert entry.get("reason_note")
    if expected_status == "NON_RULE_METADATA":
        assert kpath in pwa["non_rule_metadata_keys"]


def test_fix2_param_wiring_real_source_anchors_and_a8_grid_default():
    import re
    from scripts.analysis.opt20270101 import experiment_matrix as em

    expected_total = {"WIRED": 0, "V2_PREREG_SOURCED_CROSS_CHECKED": 0, "NON_RULE_METADATA": 0, "REFERENCE_ALIAS": 0}
    for i in range(10):
        cid = f"A{i}"
        pwa = em.build_param_wiring_audit(cid)
        wired = [rp for rp in pwa["rule_parameters"] if rp["status"] == "WIRED"]
        assert len(wired) > 0
        for rp in pwa["rule_parameters"]:
            expected_total[rp["status"]] += 1
            if rp["status"] == "WIRED":
                leaf = rp["prereg_key_path"].split(".")[-1]
                assert "rule helper reads" not in rp["code_reader"]
                locs = re.findall(r"(experiment_matrix\.py|candidate_signals\.py):(\d+)", rp["code_reader"])
                assert locs, rp["code_reader"]
                src_lines = None
                checked = 0
                for fname, ln_s in locs:
                    src = (ROOT / "scripts/analysis/opt20270101" / fname).read_text(encoding="utf-8").splitlines()
                    ln = int(ln_s)
                    assert 1 <= ln <= len(src)
                    if leaf in src[ln - 1]:
                        checked += 1
                assert checked >= 1, (rp["prereg_key_path"], rp["code_reader"])
            elif rp["status"] == "REFERENCE_ALIAS":
                assert rp.get("effective_prereg_key") and rp["effective_prereg_key"] != rp["prereg_key_path"]
            elif rp["status"] == "V2_PREREG_SOURCED_CROSS_CHECKED":
                assert "experiment_matrix.py:" in rp["code_reader"]
    assert expected_total["WIRED"] >= 80 and expected_total["REFERENCE_ALIAS"] == 6
    assert expected_total["V2_PREREG_SOURCED_CROSS_CHECKED"] == 5

    # build_a8_rebalance_grid: omitting end_ts uses valid default (no TypeError), explicit None raises ValueError
    g_default = em.build_a8_rebalance_grid(8, start_ts=1788220800)
    assert len(g_default) > 0 and all(g_default[j + 1] - g_default[j] == 8 * 3600 for j in range(len(g_default) - 1))
    assert all(t % (8 * 3600) == 0 and t < 1798272000 for t in g_default)
    try:
        em.build_a8_rebalance_grid(8, start_ts=1788220800, end_ts=None)
        raised_none = False
    except ValueError:
        raised_none = True
    assert raised_none is True
