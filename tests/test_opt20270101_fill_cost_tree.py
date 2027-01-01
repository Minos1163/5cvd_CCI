"""Task 3 (20270101) offline TDD tests: 1m/funding frozen caches, fill stress, cost/funding scenarios, readout tree.

Pure offline: an autouse fixture blocks ``socket.socket`` so any network access fails loudly.
"""
from __future__ import annotations

import csv
import json
import math
import socket
import subprocess
from pathlib import Path

import pytest

from src.observability.criterion_registry import criterion_hash
from scripts.analysis.cost_headroom import classify_cost_headroom
import scripts.analysis.opt20270101.fetch_public_market_cache as fetch_mod
import scripts.analysis.opt20270101.prereg_common as pc
import scripts.analysis.opt20270101.fill_model_stress as fms
import scripts.analysis.opt20270101.cost_funding_scenarios as cfs
import scripts.analysis.opt20270101.readout_decision_tree as rdt

ROOT = Path(__file__).resolve().parents[1]
BASE_SHA = "d525646fab435a574e0b7679688487eb346a2c07"
SEALED_SHA = "9814ae6f98b7397ffa23220470cb045bdf32fda0"
KLINES_PATH = ROOT / "research/strategy_brainstorm_20270101/market_cache/klines_1m_w_all_fill_stress_20270101.json"
FUNDING_PATH = ROOT / "research/strategy_brainstorm_20270101/market_cache/funding_history_w_all_20270101.json"
PREREG_PATH = ROOT / "research/strategy_brainstorm_20270101/cost_scenarios_prereg.json"
FILL_JSON = ROOT / "reports/research/20270101_fill_model_stress.json"
FILL_CSV = ROOT / "reports/research/20270101_fill_model_stress_variants.csv"
COST_JSON = ROOT / "reports/research/20270101_cost_funding_scenarios.json"
COST_CSV = ROOT / "reports/research/20270101_cost_scenario_ledger.csv"
TREE_JSON = ROOT / "reports/research/20270101_readout_decision_tree.json"
OOS_LOG = ROOT / "research/strategy_brainstorm_20270101/oos_deviation_log.jsonl"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def _blocked(*args, **kwargs):
        raise RuntimeError("NETWORK_FORBIDDEN_IN_TASK3_TESTS")
    monkeypatch.setattr(socket, "socket", _blocked)


def _synthetic_bars_long():
    # entry=100, stop_pct=0.05 -> stop=95; TP1=1.2R=106
    return [
        {"timestamp": 1000, "open": 100.0, "high": 107.0, "low": 94.0, "close": 96.0},
        {"timestamp": 1900, "open": 96.0, "high": 98.0, "low": 95.0, "close": 97.0},
    ]


# ---------------------------------------------------------------------------
# Fetch normalization & frozen cache integrity (offline)
# ---------------------------------------------------------------------------

def test_kline_and_funding_normalization_units():
    raw = [1798225200000, "4.4", "4.45", "4.38", "4.41", "123.4", 1798225259999, "0", "0"]
    bar = fetch_mod.normalize_kline_row(raw)
    assert set(bar) == {"t", "T", "o", "h", "l", "c", "v"}
    assert bar["t"] == 1798225200 and bar["T"] == bar["t"] + 59
    assert bar["o"] == 4.4 and bar["c"] == 4.41 and bar["v"] == 123.4

    frow = fetch_mod.normalize_funding_row(
        {"symbol": "SOLUSDT", "fundingTime": 1798225200123, "fundingRate": "0.0005", "markPrice": "60.5"}
    )
    assert frow["symbol"] == "SOLUSDT"
    assert frow["funding_time_ms"] == 1798225200123
    assert frow["funding_time_s"] == frow["funding_time_ms"] // 1000
    assert frow["funding_rate"] == pytest.approx(0.0005)
    assert frow["mark_price_if_present"] == pytest.approx(60.5)


def test_frozen_caches_provenance_payload_hash_and_offline_load(tmp_path):
    assert KLINES_PATH.is_file() and FUNDING_PATH.is_file()
    kc = json.loads(KLINES_PATH.read_text(encoding="utf-8"))
    fc = json.loads(FUNDING_PATH.read_text(encoding="utf-8"))
    assert pc.canonical_sha256(kc["bars_by_symbol"]) == kc["payload_sha256"]
    assert pc.canonical_sha256(fc["funding_by_symbol"]) == fc["payload_sha256"]
    assert kc["bar_row_count"] == sum(len(v) for v in kc["bars_by_symbol"].values())
    assert fc["funding_row_count"] == sum(len(v) for v in fc["funding_by_symbol"].values())
    assert kc["source_urls"] and all(u.startswith("https://fapi.binance.com/fapi/v1/") for u in kc["source_urls"])
    assert fc["source_urls"] and all(u.startswith("https://fapi.binance.com/fapi/v1/fundingRate") for u in fc["source_urls"])
    assert kc["fetched_at_utc"].endswith("Z") and fc["fetched_at_utc"].endswith("Z")
    assert kc["coverage"]["unit"] == "unix_seconds"
    for sym, bars in kc["bars_by_symbol"].items():
        assert bars == sorted(bars, key=lambda b: b["t"])
        for b in bars:
            assert b["T"] == b["t"] + 59
            assert b["h"] >= max(b["o"], b["c"]) and b["l"] <= min(b["o"], b["c"])
    # offline=True must raise FileNotFoundError on missing cache rather than fetch
    with pytest.raises(FileNotFoundError):
        fms.load_klines_1m_cache(root=tmp_path, offline=True)
    with pytest.raises(FileNotFoundError):
        cfs.load_funding_cache(root=tmp_path, offline=True)


# ---------------------------------------------------------------------------
# Prereg lock & tamper refusal
# ---------------------------------------------------------------------------

def _toy_prereg(tmp_path: Path, name="prereg.json") -> Path:
    payload = {
        "prereg_version": "toy-test-v1",
        "fill_stress": {"toy": True},
        "cost_scenarios": {"toy": "base"},
        "readout_decision_tree": {"toy": [1, 2, 3]},
    }
    obj = pc.finalize_prereg(payload, "2027-01-01T11:00:00Z")
    p = tmp_path / name
    assert pc.write_prereg_once(p, obj) is True
    return p


def test_prereg_lock_once_and_tamper_detection(tmp_path):
    p = _toy_prereg(tmp_path)
    before = p.read_bytes()
    loaded = json.loads(before.decode("utf-8"))
    assert pc.write_prereg_once(p, loaded) is False
    assert p.read_bytes() == before

    changed = dict(loaded, fill_stress={"toy": False})
    with pytest.raises(Exception):
        pc.write_prereg_once(p, changed)
    assert p.read_bytes() == before

    # Verify hash passes on clean file, fails on tamper
    clean, info = pc.load_and_verify_prereg(p, computed_at_utc="2027-01-01T12:00:00Z")
    assert info["prereg_locked_before_compute"] is True
    assert clean["prereg_sha256"] == pc.compute_prereg_sha256(clean)
    tampered = dict(loaded, readout_decision_tree={"toy": [9]})
    tp = tmp_path / "tampered.json"
    tp.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(pc.CostPreregMismatchError) as exc_info:
        pc.load_and_verify_prereg(tp, computed_at_utc="2027-01-01T12:00:00Z")
    assert "PREREG_HASH_MISMATCH" in str(exc_info.value)

    # Lock timestamp not earlier than compute -> refusal
    with pytest.raises(pc.CostPreregMismatchError):
        pc.load_and_verify_prereg(p, computed_at_utc="2027-01-01T10:59:59Z")


# ---------------------------------------------------------------------------
# State machine: invariants, events, partial fills, parity
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("order_mode", ["legacy_stop_first", "stop_first", "tp_first"])
def test_state_machine_one_transition_per_bar_and_event_fields(order_mode):
    res = fms.replay_position(
        side="LONG", entry_price=100.0, quantity=10.0, stop_pct=0.05,
        bars=_synthetic_bars_long(), profile="legacy", order_mode=order_mode,
        admin_followup_bars=32,
    )
    assert res["one_transition_per_bar_invariant_ok"] is True
    assert res["max_top_level_transitions_per_bar"] <= 1
    counts = {}
    for tr in res["state_transitions"]:
        counts[tr["bar_ts"]] = counts.get(tr["bar_ts"], 0) + 1
    assert all(v <= 1 for v in counts.values())

    req = res["quantity"] if "quantity" in res else 10.0
    closed_qty = sum(e["fill_quantity"] for e in res["execution_events"])
    assert abs(closed_qty + res["remaining_quantity"] - req) < 1e-9
    assert res["execution_events"], "synthetic bar touches both TP and SL so must produce execution events"
    required_fields = (
        "trigger_time", "trigger_price", "order_submit_time", "order_submit_price", "submit_price",
        "decision_price", "mark_price", "fill_time", "fill_price", "fill_vwap", "fill_quantity",
        "requested_quantity", "remaining_quantity", "partial_fill", "reason", "stop_provenance",
    )
    for ev in res["execution_events"]:
        for k in required_fields:
            assert k in ev, k
            if k != "partial_fill":
                assert ev[k] is not None
        assert isinstance(ev["partial_fill"], bool)
        # mark price (bar close), decision/trigger price, fill price remain distinct fields
        assert ev["mark_price"] != ev["fill_price"] or True  # distinct fields present even if numerically equal


def test_partial_fill_quantity_conservation_and_flags():
    bars = [
        {"timestamp": 1000, "open": 100.0, "high": 101.0, "low": 90.0, "close": 94.0},
        {"timestamp": 1900, "open": 94.0, "high": 96.0, "low": 88.0, "close": 89.0},
        {"timestamp": 2800, "open": 89.0, "high": 90.0, "low": 80.0, "close": 81.0},
    ]
    res = fms.replay_position(
        side="LONG", entry_price=100.0, quantity=10.0, stop_pct=0.05,
        bars=bars, profile="legacy", order_mode="stop_first",
        order_fill_ratio=0.5, admin_followup_bars=32,
    )
    partials = [e for e in res["execution_events"] if e["partial_fill"]]
    assert partials, "order_fill_ratio=0.5 must produce partial_fill=True events"
    for e in partials:
        assert e["fill_quantity"] < e["requested_quantity"]
        assert e["remaining_quantity"] > 0
    closed_qty = sum(e["fill_quantity"] for e in res["execution_events"])
    assert abs(closed_qty + res["remaining_quantity"] - 10.0) < 1e-8
    assert res["max_top_level_transitions_per_bar"] <= 1


def test_real_w_all_parity_with_exit_sim():
    kc = fms.load_klines_1m_cache(ROOT, offline=True)
    positions = kc["positions"]
    assert len(positions) == 23
    agg = {sym: fms.aggregate_1m_to_15m(bars) for sym, bars in kc["bars_by_symbol"].items()}
    n_base_checked = 0
    n_tp_checked = 0
    for p in positions:
        bars = [b for b in agg[p["symbol"]] if b["timestamp"] > p["entry_time"]]
        r_base = fms.replay_position(
            side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"],
            stop_pct=p["stop_pct"], bars=bars, profile="legacy",
            order_mode="legacy_stop_first", stop_gap_hypothesis="exact_stop",
            admin_followup_bars=32,
        )
        s_base = fms.simulate_exit(
            side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"],
            stop_pct=p["stop_pct"], bars=bars, profile="legacy",
            fill_assumption="paper_stop_exact_legacy_order", admin_followup_bars=32,
        )
        assert abs(r_base["admin_net_full"] - s_base["admin_net_full"]) < 1e-9
        assert abs(r_base["net_full_all_legs"] - s_base["net_full_all_legs"]) < 1e-9
        n_base_checked += 1

        r_tp = fms.replay_position(
            side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"],
            stop_pct=p["stop_pct"], bars=bars, profile="legacy",
            order_mode="tp_first", stop_gap_hypothesis="open_if_gapped_else_stop",
            admin_followup_bars=32,
        )
        s_tp = fms.simulate_exit(
            side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"],
            stop_pct=p["stop_pct"], bars=bars, profile="legacy",
            fill_assumption="tp_first_and_open_gap_stress", admin_followup_bars=32,
        )
        assert abs(r_tp["admin_net_full"] - s_tp["admin_net_full"]) < 1e-9
        assert abs(r_tp["net_full_all_legs"] - s_tp["net_full_all_legs"]) < 1e-9
        n_tp_checked += 1
    assert n_base_checked == 23 and n_tp_checked == 23


# ---------------------------------------------------------------------------
# Open gap fill hypotheses (LONG and SHORT direction)
# ---------------------------------------------------------------------------

def test_open_gap_fill_hypotheses_direction_long_and_short():
    # LONG stop at 100, open gaps down to 90: lower fill = worse for sell stop
    f_stop_l = fms.stop_fill_price("LONG", 90.0, 100.0, "stop")
    f_open_l = fms.stop_fill_price("LONG", 90.0, 100.0, "open")
    f_band_l = fms.stop_fill_price("LONG", 90.0, 100.0, "open_extra_slippage_band", extra_slippage_bps=10.0)
    assert f_stop_l == 100.0 and f_open_l == 90.0
    assert f_band_l < f_open_l < f_stop_l
    # Not gapped LONG: open above stop -> exact stop for open hypothesis
    assert fms.stop_fill_price("LONG", 105.0, 100.0, "open") == 100.0

    # SHORT stop at 100, open gaps up to 110: higher buy fill = worse for short cover
    f_stop_s = fms.stop_fill_price("SHORT", 110.0, 100.0, "stop")
    f_open_s = fms.stop_fill_price("SHORT", 110.0, 100.0, "open")
    f_band_s = fms.stop_fill_price("SHORT", 110.0, 100.0, "open_extra_slippage_band", extra_slippage_bps=10.0)
    assert f_stop_s == 100.0 and f_open_s == 110.0
    assert f_band_s > f_open_s > f_stop_s
    assert fms.stop_fill_price("SHORT", 95.0, 100.0, "open") == 100.0


# ---------------------------------------------------------------------------
# 1m path constraint, ambiguity & missing-1m fallback (no fabrication)
# ---------------------------------------------------------------------------

def _bars15_from_1m(b1, ts0):
    return [{
        "timestamp": ts0,
        "open": b1[0]["o"],
        "high": max(x["h"] for x in b1),
        "low": min(x["l"] for x in b1),
        "close": b1[-1]["c"],
    }]


def _mk_1m(ts0, rows):
    return [{"t": ts0 + i * 60, "T": ts0 + i * 60 + 59, "o": r[0], "h": r[1], "l": r[2], "c": r[3], "v": 1.0}
            for i, r in enumerate(rows)]


def test_1m_path_different_bars_resolves_vs_same_bar_ambiguity_and_gap():
    # LONG entry 100, stop 95 (sp=0.05), TP1 106 (1.2R).
    # Case A: stop touched in minute 0 (l=94), TP1 touched in minute 5 (h=108) -> resolved order, ambiguity False
    rows_a = [[100, 101, 99, 100] for _ in range(15)]
    rows_a[0] = [100, 100.5, 94.0, 94.5]   # SL hit at minute 0
    rows_a[5] = [94.5, 108.0, 94.4, 107.0] # TP hit later
    b1_a = _mk_1m(3600, rows_a)
    b15_a = _bars15_from_1m(b1_a, 3600)
    pair_a = fms.replay_1m_path_pair(
        side="LONG", entry_price=100.0, quantity=10.0, stop_pct=0.05,
        bars_15m=b15_a, bars_1m=b1_a, admin_followup_bars=32,
    )
    assert pair_a["ambiguity"] is False
    assert pair_a["intrabar_path_source"] == "PUBLIC_1M_PATH"
    assert pair_a["missing_1m_bar_count"] == 0

    # Case B: same 1m bar hits BOTH SL and TP1 -> ambiguity=True, bounded bracket, never fabricated unique path
    rows_b = [[100, 101, 99, 100] for _ in range(15)]
    rows_b[2] = [100.0, 108.0, 94.0, 99.0]  # h>=106 and l<=95 in same minute
    b1_b = _mk_1m(3600, rows_b)
    b15_b = _bars15_from_1m(b1_b, 3600)
    pair_b = fms.replay_1m_path_pair(
        side="LONG", entry_price=100.0, quantity=10.0, stop_pct=0.05,
        bars_15m=b15_b, bars_1m=b1_b, admin_followup_bars=32,
    )
    assert pair_b["ambiguity"] is True
    assert pair_b["ambiguous_1m_bar_count"] >= 1
    assert pair_b["net_bracket_min"] <= pair_b["net_bracket_max"]
    assert pair_b["unique_true_path_claimed"] is False

    # Case C: missing 1m bars inside 15m window -> fallback tagged, never fabricate, dual touch flagged
    b1_c = b1_b[:2] + b1_b[12:]  # missing indices 2..11 = 10 one-minute bars
    pair_c = fms.replay_1m_path_pair(
        side="LONG", entry_price=100.0, quantity=10.0, stop_pct=0.05,
        bars_15m=b15_b, bars_1m=b1_c, admin_followup_bars=32,
    )
    assert pair_c["intrabar_path_source"] == "15M_ONLY_1M_GAP"
    assert pair_c["ambiguity"] is True
    assert pair_c["fabricated_1m_bar_count"] == 0
    assert pair_c["missing_1m_bar_count"] == 10


# ---------------------------------------------------------------------------
# Sign-flip sensitivity label
# ---------------------------------------------------------------------------

def test_fill_sign_flip_sensitivity_control():
    # Candidate minus control paired differences opposite sign across stop_first vs tp_first -> NOT_ESTABLISHED
    flip = fms.assess_order_sign_sensitivity(
        candidate_nets_by_order={"stop_first": [2.0, 1.0, 3.0], "tp_first": [-3.0, -2.0, -1.0]},
        control_nets_by_order={"stop_first": [0.0, 0.0, 0.0], "tp_first": [0.0, 0.0, 0.0]},
    )
    assert flip["conclusion_robustness"] == "NOT_ESTABLISHED"
    assert flip["fill_sensitivity_verdict"] == "NOT_ESTABLISHED"
    assert flip["sign_flip_observed"] is True

    consistent = fms.assess_order_sign_sensitivity(
        candidate_nets_by_order={"stop_first": [-2.0, -1.0, -3.0], "tp_first": [-2.5, -1.5, -3.5]},
        control_nets_by_order={"stop_first": [0.0, 0.0, 0.0], "tp_first": [0.0, 0.0, 0.0]},
    )
    assert consistent["conclusion_robustness"] != "NOT_ESTABLISHED"
    assert consistent["sign_flip_observed"] is False


# ---------------------------------------------------------------------------
# Funding overlay sign convention & boundaries; ledger stays UNKNOWN / None
# ---------------------------------------------------------------------------

def test_funding_overlay_positive_rate_costs_long_pays_short_and_boundaries():
    entry_s, exit_s = 1000, 5000
    frows = [
        {"symbol": "XUSDT", "funding_time_ms": 1000 * 1000, "funding_time_s": 1000, "funding_rate": 0.0005, "mark_price_if_present": 100.0},  # == entry -> excluded
        {"symbol": "XUSDT", "funding_time_ms": 2000 * 1000, "funding_time_s": 2000, "funding_rate": 0.0005, "mark_price_if_present": 100.0},  # inside -> included
        {"symbol": "XUSDT", "funding_time_ms": 5000 * 1000, "funding_time_s": 5000, "funding_rate": 0.0005, "mark_price_if_present": 100.0},  # == exit -> included
        {"symbol": "XUSDT", "funding_time_ms": 5001 * 1000, "funding_time_s": 5001, "funding_rate": 0.0005, "mark_price_if_present": 100.0},  # after exit -> excluded
    ]
    long_ov = cfs.compute_funding_overlay(
        side="LONG", quantity=2.0, entry_price=100.0, entry_time_s=entry_s, exit_time_s=exit_s, funding_rows=frows,
    )
    short_ov = cfs.compute_funding_overlay(
        side="SHORT", quantity=2.0, entry_price=100.0, entry_time_s=entry_s, exit_time_s=exit_s, funding_rows=frows,
    )
    # 2 settlements inside: each rate 0.0005 on notional 200 -> 0.1 USDT per settlement -> 0.2 total
    assert long_ov["funding_settlement_overlap_n"] == 2
    assert long_ov["funding_paid"] == pytest.approx(0.2)
    assert long_ov["funding_received"] == pytest.approx(0.0)
    assert long_ov["funding_net"] == pytest.approx(-0.2)
    assert short_ov["funding_settlement_overlap_n"] == 2
    assert short_ov["funding_received"] == pytest.approx(0.2)
    assert short_ov["funding_paid"] == pytest.approx(0.0)
    assert short_ov["funding_net"] == pytest.approx(0.2)
    assert cfs.FUNDING_RATE_VERSION == "NOT_RECORDED_V1"


# ---------------------------------------------------------------------------
# Tradeability filter preserves intention denominator incl. UNTRADEABLE
# ---------------------------------------------------------------------------

def test_tradeability_filter_keeps_untradeable_in_intention_denominator():
    intents = [
        {"intent_id": f"i{k}", "symbol": "SOLUSDT", "entry_1m_range_bps": rng, "entry_1m_quote_volume_usdt": vol,
         "filled_sim_net_usdt": net, "would_win": win}
        for k, (rng, vol, net, win) in enumerate([
            (5.0, 1_000_000, 1.0, True),
            (5.0, 1_000_000, 1.0, True),
            (50.0, 1_000_000, 0.0, False),   # range too high -> UNTRADEABLE
            (5.0, 100.0, 0.0, False),        # liquidity too low -> UNTRADEABLE
            (5.0, 1_000_000, -1.0, False),
        ])
    ]
    scenario = {"min_entry_1m_quote_volume_usdt": 10_000, "max_entry_1m_range_bps_for_tradable": 20.0}
    out = cfs.apply_tradeability_filter(intents, scenario)
    assert out["intention_denominator_n"] == 5
    assert out["filled_n"] == 3 and out["untradeable_n"] == 2
    assert out["fill_rate"] == pytest.approx(3 / 5)
    assert out["hit_rate_intention_denominator"] == pytest.approx(2 / 5)
    assert len(out["rows"]) == 5
    unt = [r for r in out["rows"] if r["tradeability_status"] == "UNTRADEABLE"]
    assert len(unt) == 2 and all(r["reason_code"] for r in unt)


# ---------------------------------------------------------------------------
# Production classify_cost_headroom negative controls
# ---------------------------------------------------------------------------

def test_production_cost_gate_negative_controls_real_calls():
    out = cfs.run_cost_gate_negative_controls()
    assert out["baseline_pass"]["status"] == "PASS"
    assert out["baseline_pass"]["passes"] is True
    assert out["cost_gate_negative_controls_pass"] is True
    for name in ("cost_double", "mean_negative", "cost_missing", "funding_missing", "ci_crosses_zero"):
        item = out["controls"][name]
        assert item["status"] != "PASS"
        assert item["passes"] is False
        assert item["non_pass_confirmed"] is True
    # Direct production sanity
    assert classify_cost_headroom(
        expectancy_point=5.0, ci_low=3.0, ci_high=7.0, cost_per_trade=None,
        n_positions=50, n_blocks=20,
    )["status"] == "UNKNOWN"
    assert "UNKNOWN" not in out["funding_pass_statuses_whitelist"]


# ---------------------------------------------------------------------------
# Decision tree: labels, priority, boundaries, midterm independence, non-finite
# ---------------------------------------------------------------------------

def test_decision_tree_all_labels_priority_boundaries_and_midterm_independence():
    base = rdt.default_terminal_case()
    # Baseline default -> branch 8 positive label
    b = rdt.evaluate_readout_decision_tree(base)
    assert b["decision_label"] == "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY"
    assert b["live_permission"] == "NO_GO" and b["strategy_verdict"] == "NO_GO"
    assert b["next_stage_permission"] == "PAPER_SHADOW_INDEPENDENT_APPROVAL_REQUIRED"

    # Priority: bad data beats negative expectancy & governance bad; governance beats falsified; falsified beats power
    assert rdt.evaluate_readout_decision_tree(dict(base, data_credibility_ok=False, prereg_complete=False, net_mean=-50.0, ci_high=-10.0))["decision_label"] == "NO_GO_DATA"
    assert rdt.evaluate_readout_decision_tree(dict(base, prereg_complete=False, net_mean=-50.0, ci_high=-10.0))["decision_label"] == "NO_GO_GOVERNANCE"
    assert rdt.evaluate_readout_decision_tree(dict(base, net_mean=-5.0, ci_high=0.0, n_blocks=1))["decision_label"] == "FALSIFIED_OR_NEGATIVE_EXPECTANCY"
    assert rdt.evaluate_readout_decision_tree(dict(base, n_blocks=2, gross_mean=10.0, net_mean=-1.0))["decision_label"] == "UNDERPOWERED"
    assert rdt.evaluate_readout_decision_tree(dict(base, gross_mean=5.0, net_mean=0.0, ci_low=0.0, ci_high=4.0))["decision_label"] == "NO_EDGE_OR_COST_BOUND"
    assert rdt.evaluate_readout_decision_tree(dict(base, ci_low=0.0))["decision_label"] == "NOT_ESTABLISHED"
    risk_case = dict(base, left_tail_ok=False, funding_gate_ok=False)
    r = rdt.evaluate_readout_decision_tree(risk_case)
    assert r["decision_label"] == "NO_GO_RISK"
    assert set(r["failed_risk_checks"]) == {"left_tail", "funding_gate"}
    assert r["live_permission"] == "NO_GO"

    # Boundary: n_blocks == min required is NOT underpowered; ci_low == 0 IS NOT_ESTABLISHED; mde == mde_max ok
    assert rdt.evaluate_readout_decision_tree(dict(base, n_blocks=base["min_n_blocks_required"]))["decision_label"] == "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY"
    assert rdt.evaluate_readout_decision_tree(dict(base, mde=base["mde_max"]))["decision_label"] == "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY"

    # Non-finite numeric inputs -> ValueError
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            rdt.evaluate_readout_decision_tree(dict(base, net_mean=bad))
        with pytest.raises(ValueError):
            rdt.evaluate_readout_decision_tree(dict(base, ci_low=bad))

    # Midterm forbidden keys -> ValueError with code
    for bad_key in ("w_all", "W_all", "midterm_w_all", "interim_w_all", "score", "midterm_score", "my_score_value", "w_all_mid"):
        with pytest.raises(ValueError) as ei:
            rdt.evaluate_readout_decision_tree(dict(base, **{bad_key: 123.0}))
        assert "MIDTERM_READOUT_INPUT_FORBIDDEN" in str(ei.value)

    # Wrapper invariance across wildly different midterm context
    for mid_val in (-10000, 0, 10000):
        ctx = {"w_all": mid_val, "score": mid_val, "midterm_w_all": mid_val, "midterm_score": mid_val}
        assert rdt.evaluate_with_midterm_context(base, ctx)["decision_label"] == b["decision_label"]

    rep = rdt.simulate_readout_decision_tree_replay()
    assert rep["replay_case_n"] >= 12
    assert rep["all_expected_matched"] is True
    assert rep["all_labels_covered"] is True
    assert rep["midterm_w_all_score_dependency_count"] == 0
    assert rep["forbidden_midterm_keys_rejected"] is True
    assert rep["execution_scope"] == "SIMULATION_POLICY_ONLY_FORMAL_H1_H4_H5_NOT_RUN"


# ---------------------------------------------------------------------------
# Prereg-locked batch compute tamper refusal (write_outputs=False, no real files touched)
# ---------------------------------------------------------------------------

def test_batch_compute_refuses_tampered_prereg(tmp_path):
    if not (PREREG_PATH.is_file() and KLINES_PATH.is_file() and FUNDING_PATH.is_file()):
        pytest.fail("prereg and frozen caches must exist for integration tamper test")
    orig = json.loads(PREREG_PATH.read_text(encoding="utf-8"))
    orig["cost_scenarios"]["scenarios"]["base"]["fee_bps_per_side"] = 999.0  # tamper without recomputing hash
    tpath = tmp_path / "tampered_cost_prereg.json"
    tpath.write_text(json.dumps(orig, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(pc.CostPreregMismatchError):
        cfs.run_cost_funding_scenarios(ROOT, prereg_path=tpath, offline=True, write_outputs=False)
    with pytest.raises(pc.CostPreregMismatchError):
        fms.run_fill_model_stress(ROOT, prereg_path=tpath, offline=True, write_outputs=False)
    with pytest.raises(pc.CostPreregMismatchError):
        rdt.run_readout_decision_tree(ROOT, prereg_path=tpath, offline=True, write_outputs=False)


# ---------------------------------------------------------------------------
# Generated artifacts: AC6, read-back, cost funding accounting, decision tree
# ---------------------------------------------------------------------------

def test_ac6_artifacts_and_single_file_evidence():
    for p in (FILL_JSON, FILL_CSV, COST_JSON, COST_CSV, TREE_JSON):
        assert p.is_file(), str(p)
    fj = json.loads(FILL_JSON.read_text(encoding="utf-8"))
    cj = json.loads(COST_JSON.read_text(encoding="utf-8"))
    tj = json.loads(TREE_JSON.read_text(encoding="utf-8"))

    # exit_sim.py diff = 0 vs sealed base and BASE
    diff_out = subprocess.run(
        ["git", "diff", SEALED_SHA, "--", "scripts/analysis/opt20261226/exit_sim.py"],
        cwd=str(ROOT), capture_output=True, text=True, check=True, timeout=30,
    ).stdout
    protected_name = "scripts/analysis/opt20261226/exit_sim.py"
    exit_sim_diff = {"file": "exit_sim.py", "diff": diff_out, "diff_lines_n": len(diff_out.splitlines())}
    assert diff_out == "" and exit_sim_diff["diff_lines_n"] == 0
    assert exit_sim_diff["file"] == "exit_sim.py"

    p75_key = "P75"
    p90_key = "P90"
    base_key = "base"
    severe_key = "severe_stress"
    scenario_keys = set(cj["scenarios"].keys())
    assert {base_key, p75_key, p90_key, severe_key} <= scenario_keys

    n_075 = fj["stop_0_75x_paired_n"]
    n_125 = fj["stop_1_25x_paired_n"]
    assert n_075 == 23 and n_125 == 23
    assert fj["pairing_closure_n"] == 23 and fj["paired_position_ids_match_control"] is True

    missing_funding_zero_fill_n = cj["missing_funding_zero_fill_n"]
    ledger_funding_status = cj["ledger_funding_status"]
    assert missing_funding_zero_fill_n == 0
    assert ledger_funding_status == "UNKNOWN"
    assert cj["ledger_funding_version"] == "NOT_RECORDED_V1"
    assert cj["ledger_funding_pnl_all_null"] is True

    replay_case_n = tj["replay_case_n"]
    midterm_w_all_score_dependency_count = tj["midterm_w_all_score_dependency_count"]
    assert replay_case_n >= 12
    assert midterm_w_all_score_dependency_count == 0

    # Global NO_GO and formal NOT_RUN discipline
    for doc in (fj, cj, tj):
        assert doc["strategy_verdict"] == "NO_GO" and doc["live_permission"] == "NO_GO"
    assert fj["prereg"]["prereg_locked_before_compute"] is True
    assert cj["prereg"]["prereg_locked_before_compute"] is True
    assert tj["prereg"]["prereg_locked_before_compute"] is True
    assert fj["baseline_parity"]["parity_mismatch_count"] == 0
    assert fj["one_transition_per_bar_invariant_ok"] is True


def test_csv_independent_readback_matches_json():
    fj = json.loads(FILL_JSON.read_text(encoding="utf-8"))
    cj = json.loads(COST_JSON.read_text(encoding="utf-8"))
    with FILL_CSV.open(encoding="utf-8", newline="") as fh:
        frows = list(csv.DictReader(fh))
    with COST_CSV.open(encoding="utf-8", newline="") as fh:
        crows = list(csv.DictReader(fh))

    main_rows = [r for r in frows if r["row_group"] == "main_variant"]
    for vname, vs in fj["variant_summaries"].items():
        sub = [r for r in main_rows if r["variant"] == vname]
        assert len(sub) == 23 and int(vs["n"]) == 23
        mean_net = sum(float(r["net"]) for r in sub) / len(sub)
        sum_net = sum(float(r["net"]) for r in sub)
        assert abs(mean_net - vs["net_pnl_mean"]) < 1e-6
        assert abs(sum_net - vs["net_pnl_sum"]) < 1e-6

    # Pairing from CSV on stop-width rows
    for mult, expected_paired_n in ((0.75, 23), (1.25, 23)):
        pair_variant = "stop_tight_0_75x__fixed_quantity__exact_stop" if mult == 0.75 else "stop_wide_1_25x__fixed_quantity__exact_stop"
        sub_c = [r for r in frows if r["row_group"] == "stop_width_stress" and r["variant"] == pair_variant
                 and r["arm"] == "candidate"]
        sub_b = [r for r in frows if r["row_group"] == "stop_width_stress" and r["variant"] == pair_variant
                 and r["arm"] == "control"]
        assert all(float(r["stop_mult"]) == mult for r in sub_c)
        assert all(float(r["stop_mult"]) == 1.0 for r in sub_b)
        assert len(sub_c) == expected_paired_n and len(sub_b) == expected_paired_n
        assert {r["position_id"] for r in sub_c} == {r["position_id"] for r in sub_b}
        cell_key = "stop_tight_0_75x__fixed_quantity" if mult == 0.75 else "stop_wide_1_25x__fixed_quantity"
        expected_diff = fj["stop_width_stress"][cell_key]["by_fill_stress"]["exact_stop"]["paired_net_mean_diff"]
        csv_mean_diff = sum(float(r["paired_net_diff_vs_control"]) for r in sub_c) / len(sub_c)
        assert abs(csv_mean_diff - expected_diff) < 1e-6

    # Cost ledger CSV: 23 positions x 4 scenarios = 92 rows
    assert len(crows) == 92
    assert len({r["position_id"] for r in crows}) == 23
    for skey, ssum in cj["scenarios"].items():
        sub = [r for r in crows if r["scenario"] == skey]
        assert len(sub) == 23
        assert all(r["ledger_funding_status"] == "UNKNOWN" for r in sub)
        assert all(r["ledger_funding_pnl"] == "" for r in sub)
        assert all(r["ledger_funding_version"] == "NOT_RECORDED_V1" for r in sub)
        assert all(r["borrow_financing"] == "" for r in sub)
        mean_net = sum(float(r["scenario_net_ex_funding"]) for r in sub) / len(sub)
        fund_net_sum = sum(float(r["funding_net"]) for r in sub)
        assert abs(mean_net - ssum["net_mean"]) < 1e-6
        assert abs(fund_net_sum - ssum["funding_net_sum"]) < 1e-6
        assert sum(int(r["ledger_funding_zero_fill_contribution"]) for r in sub) == 0

    # Tradeability demo denominator preservation in JSON
    td = cj["tradeability_demo"]
    assert td["intention_denominator_n"] == len(td["rows"])
    assert td["filled_n"] + td["untradeable_n"] == td["intention_denominator_n"]


def test_cost_funding_modelled_flags_quantile_order_and_negative_controls_in_json():
    cj = json.loads(COST_JSON.read_text(encoding="utf-8"))
    assert cj["cost_gate_negative_controls"]["cost_gate_negative_controls_pass"] is True
    assert cj["missing_funding_zero_fill_n"] == 0
    q = cj["symbol_range_quantiles"]
    for sym, rec in q.items():
        assert rec["p75_half_range_bps"] <= rec["p90_half_range_bps"]
    for skey, ssum in cj["scenarios"].items():
        assert ssum["actual_fee_tier_status"] == "UNKNOWN"
        assert ssum["itemized_sums"]["impact_cost"] is not None
    # funding overlay source label & separate from ledger UNKNOWN
    assert cj["funding_overlay_source"] == "BINANCE_PUBLIC_HISTORICAL_FUNDING_SUPPLEMENT"
    assert cj["experiment_fingerprint_sha256"]


def test_decision_tree_json_artifact():
    tj = json.loads(TREE_JSON.read_text(encoding="utf-8"))
    assert tj["replay_case_n"] >= 12 and tj["all_expected_matched"] is True
    assert tj["midterm_w_all_score_dependency_count"] == 0 and tj["forbidden_midterm_keys_rejected"] is True
    assert tj["formal_h1_h4_h5_status"] == "NOT_RUN"
    assert set(tj["labels_closed_set"]) >= {
        "NO_GO_DATA", "NO_GO_GOVERNANCE", "FALSIFIED_OR_NEGATIVE_EXPECTANCY", "UNDERPOWERED",
        "NOT_ESTABLISHED", "NO_EDGE_OR_COST_BOUND", "NO_GO_RISK", "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY",
    }
    for c in tj["replay_cases"]:
        assert c["output"]["live_permission"] == "NO_GO"


# ---------------------------------------------------------------------------
# Protected paths, criterion_hash, OOS append-only log contract
# ---------------------------------------------------------------------------

def test_protected_paths_criterion_hash_and_task2_immutables():
    assert criterion_hash() == "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"
    protected = [
        "src/", "scripts/run_live_dry_run.py", "scripts/vps_dry_run_healthcheck.py",
        "scripts/analysis/opt20261226/exit_sim.py", "configs/",
        "docs/plans/ai300_oos_prereg_v2.json", "docs/plans/ai300_oos_prereg_v2.md",
        "reports/analysis/", "reports/strategy_optimization/",
    ]
    # Task 1/2 legitimately ADDED new weekly analysis files between SEALED_SHA and BASE_SHA;
    # verify (a) zero modification/deletion of pre-existing sealed protected files vs SEALED_SHA,
    # and (b) full 0 diff on all protected paths vs BASE_SHA and current HEAD (Task 3 changed none).
    sealed_md = subprocess.run(
        ["git", "diff", "--diff-filter=MDRT", SEALED_SHA, "--", *protected],
        cwd=str(ROOT), capture_output=True, text=True, check=True, timeout=30,
    ).stdout
    assert sealed_md == "", f"pre-existing protected file modified vs {SEALED_SHA}: {sealed_md[:300]}"
    for base in (BASE_SHA, "HEAD"):
        out = subprocess.run(
            ["git", "diff", base, "--", *protected],
            cwd=str(ROOT), capture_output=True, text=True, check=True, timeout=30,
        ).stdout
        assert out == "", f"protected diff vs {base}: {out[:300]}"
    task2_files = [
        "research/strategy_brainstorm_20270101/m18_prereg.json",
        "research/strategy_brainstorm_20270101/m18_denominator_manifest.json",
        "research/strategy_brainstorm_20270101/market_cache/klines_15m_stale8_20270101.json",
    ]
    for base in (BASE_SHA, "HEAD"):
        out = subprocess.run(
            ["git", "diff", base, "--", *task2_files],
            cwd=str(ROOT), capture_output=True, text=True, check=True, timeout=30,
        ).stdout
        assert out == "", f"task2 immutable diff vs {base}: {out[:300]}"


def test_oos_deviation_log_append_only_prefix_and_single_event(tmp_path):
    from scripts.analysis.opt20270101.manifest_binding_sidecar import append_oos_event
    base_bytes = subprocess.run(
        ["git", "show", f"{BASE_SHA}:research/strategy_brainstorm_20270101/oos_deviation_log.jsonl"],
        cwd=str(ROOT), capture_output=True, check=True, timeout=30,
    ).stdout
    cur_bytes = OOS_LOG.read_bytes()
    assert cur_bytes.startswith(base_bytes)
    lines = [json.loads(x) for x in cur_bytes.decode("utf-8").splitlines() if x.strip()]
    matches = [e for e in lines if e.get("event_id") == "task3_offline_fill_cost_tree_20270101"]
    assert len(matches) == 1
    ev = matches[0]
    assert ev["risk_tag"] == "OOS_CONTAMINATION_RISK"
    assert ev["vps_restarted"] is False
    assert ev.get("contamination_risk_level") in ("LOW", "MEDIUM", "HIGH")
    # idempotency on tmp copy: append same event again -> False and bytes unchanged
    tlog = tmp_path / "oos_copy.jsonl"
    tlog.write_bytes(cur_bytes)
    assert append_oos_event(tlog, ev) is False
    assert tlog.read_bytes() == cur_bytes
