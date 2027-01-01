"""Task 2 offline governance tests (2027-01-01).

All tests are strictly offline and read-only with respect to historical logs,
production code, and historical receipts. Network access is monkeypatched off
for cache-reading tests. Temporary files go to pytest tmp_path only.
"""
from __future__ import annotations

import csv
import json
import math
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analysis.opt20270101.stale_kline_audit import (
    STATUS_ENUM,
    classify_bar_freshness,
    fold_health_events,
    run_stale_synthetic_controls,
    seed_health_event_ledger,
    update_consecutive_green_count,
)
from scripts.analysis.opt20270101.health_state_separation import (
    build_health_state,
    verify_trading_path_non_interference,
)
import scripts.analysis.opt20270101.stale_kline_audit as stale_mod
import scripts.analysis.opt20270101.health_state_separation as hs_mod
import scripts.analysis.opt20270101.external_intake_validator as ei_mod
import scripts.analysis.opt20261226.offline_studies_extra as ose_mod
from scripts.analysis.opt20270101.m18_criterion_governance import (
    assess_half_life,
    canonical_sha256,
    check_negative_controls_not_imported_by_production,
    classify_failure_layer,
    evaluate_m18_case,
    evaluate_m18_manifest,
    lock_m18_denominator_manifest,
    lock_m18_prereg,
    summarize_criterion_results,
    update_criterion_health,
)
from scripts.analysis.opt20270101.stats_size_matched import (
    audit_legacy_zip_zero_slots,
    size_matched_cluster_permutation_spearman,
)
from scripts.analysis.opt20270101.external_intake_validator import (
    INTAKE_FOUR_COLUMNS,
    intake_template,
    validate_intake_batch,
    validate_intake_item,
    summarize_authors,
)
from scripts.analysis.opt20261220 import negative_controls as nc_mod
from scripts.analysis.opt20261226.offline_studies_extra import (
    LITERAL_STUB_NC_IDS,
    run_validator_governance,
)
from scripts.analysis.stat_tools import CostClosureError
from src.observability.criterion_registry import (
    CRITERIA,
    criterion_hash as production_criterion_hash,
    update_exercise_record,
)
from src.observability.market_data_health import evaluate_market_data_health
from scripts.analysis.opt20270101.manifest_binding_sidecar import append_oos_event

EXPECTED_CRIT_HASH = "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"
EXPECTED_4_HOMONYM_IDS = {
    "355257038860713984",
    "370086885118181376",
    "370932799051399168",
    "389111224417124352",
}
OUR_ID = "370128143530328064"
REPLACED_5_IDS = {"NC-COST-06", "NC-DATA-10", "NC-DEN-08", "NC-STAT-09", "NC-RISK-04"}


@pytest.fixture(scope="module")
def stale_controls_json() -> dict:
    p = ROOT / "reports/research/20270101_stale_kline_controls.json"
    return json.loads(p.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def nc_suite() -> dict:
    cases = nc_mod.run_all_negative_controls({})
    gov = run_validator_governance()
    return {"cases": cases, "gov": gov}


def test_stale_enum_closed_mutually_exclusive_and_synthetic_controls() -> None:
    assert len(STATUS_ENUM) == 7 and len(set(STATUS_ENUM)) == 7
    expected_set = {"LIVE", "STALE", "GAP", "MISSING", "CONFLICT", "FALLBACK", "UNKNOWN"}
    assert set(STATUS_ENUM) == expected_set and "LIVE" in STATUS_ENUM and "STALE" in STATUS_ENUM
    ctrl = run_stale_synthetic_controls()
    ncs = ctrl["negative_controls"]
    assert len(ncs) == 5
    for item in ncs:
        assert item["result"]["status"] == "STALE" and item["result"]["is_stale"] is True
        assert item["result"]["status"] != "LIVE"
    nc_rate = ctrl["non_live_detection_rate"]
    assert nc_rate == 1.0
    pos = ctrl["positive_controls"]
    assert pos["normal_live"]["status"] == "LIVE"
    assert all(step["status"] == "LIVE" for step in pos["api_short_delay_two_polls"]["trajectory"])
    assert pos["source_conflict"]["status"] == "CONFLICT"
    assert pos["missing_series"]["status"] == "MISSING"
    assert pos["internal_gap"]["status"] == "GAP"
    assert pos["warmup_fallback"]["status"] == "FALLBACK" and pos["warmup_fallback"]["is_fallback"] is True
    assert update_consecutive_green_count(5, ["STALE"], True) == 0
    assert update_consecutive_green_count(5, ["LIVE"], False) == 0
    assert update_consecutive_green_count(5, [], True) == 0
    assert update_consecutive_green_count(5, ["LIVE", "LIVE"], True) == 6


def test_stale_real_csv_cache_dual_denominators_and_ledger(stale_controls_json: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_network(*args, **kwargs):
        raise AssertionError("network access forbidden in pytest")

    monkeypatch.setattr(urllib.request, "urlopen", _no_network)
    csv_path = ROOT / "reports/research/20270101_stale_kline_audit.csv"
    with csv_path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    stale_rows = rows
    assert len(stale_rows) == 8
    for r in stale_rows:
        assert r["status"] in STATUS_ENUM and r["status"] != "LIVE"
        assert r["is_stale"] == "True" and r["is_fallback"] == "True"
        assert r["trades_opened_on_stale_signal"] == "0"
        assert r["refetch_bar_ohlc_matches_logged_bar"] == "True"
        assert r["expected_bar_was_published_at_decision_wallclock"] == "True"
        assert r["shadow_mdh_status"]
    assert sum(1 for r in rows if r["cache_fallback_observed_flag"] == "True") == 1
    assert sum(1 for r in rows if r["exception_type_observed"] == "TimeoutError") == 1
    assert sum(1 for r in rows if r["exception_type_observed"] == "UNKNOWN") == 7
    for r in rows:
        if r["exception_type_observed"] == "UNKNOWN":
            assert r["unknown_exception_reason_code"] == "LEAN_CROPPED_NON_FIRST_ROW"

    dd = stale_controls_json["dual_denominators"]
    assert dd["symbol_bar_expected"] == 10812 and dd["symbol_bar_fresh"] == 10804
    assert dd["market_cycle_expected"] == 636 and dd["symbol_bar_expected"] != dd["market_cycle_expected"]
    assert dd["symbol_bar_missing"] == 8
    assert stale_controls_json["stale_row_count"] == 8
    ref_summary = stale_controls_json["refetch_summary"]
    assert ref_summary["ohlc_match_n"] == 8 and ref_summary["expected_published_n"] == 8

    cache = json.loads((ROOT / "research/strategy_brainstorm_20270101/market_cache/klines_15m_stale8_20270101.json").read_text(encoding="utf-8"))
    assert cache["source_url"].startswith("https://fapi.binance.com/fapi/v1/klines")
    assert len(cache["per_request_params_and_response_sha256"]) == 8
    assert cache.get("cache_canonical_sha256")

    ledger_path = ROOT / "reports/research/20270101_health_event_ledger.jsonl"
    raw_real = ledger_path.read_bytes()
    events = [json.loads(line) for line in raw_real.decode("utf-8").splitlines() if line.strip()]
    folded = fold_health_events(events)
    assert len(folded) == 8 and all(v["ever_non_live"] is True for v in folded.values())
    assert all(v["first_seen"] is not None and v["history_event_ids"] for v in folded.values())

    tmp_ledger = tmp_path / "ledger_copy.jsonl"
    tmp_ledger.write_bytes(raw_real)
    added_second = seed_health_event_ledger(tmp_ledger, events)
    assert added_second == 0 and tmp_ledger.read_bytes() == raw_real

    demo_events = [
        {"event_id": "sim-1", "event_type": "ISSUE_OPENED", "issue_key": "ETHUSDT|KLINE_FRESHNESS", "symbol": "ETHUSDT", "status": "STALE", "timestamp": 1000},
        {"event_id": "sim-2", "event_type": "ISSUE_OBSERVED", "issue_key": "ETHUSDT|KLINE_FRESHNESS", "symbol": "ETHUSDT", "status": "STALE", "timestamp": 1900},
        {"event_id": "sim-3", "event_type": "ISSUE_CLEARED", "issue_key": "ETHUSDT|KLINE_FRESHNESS", "symbol": "ETHUSDT", "status": "LIVE", "timestamp": 2800},
    ]
    sim_fold = fold_health_events(demo_events)["ETHUSDT|KLINE_FRESHNESS"]
    assert sim_fold["first_seen"] == 1000 and sim_fold["last_seen"] == 1900 and sim_fold["cleared_at"] == 2800
    assert sim_fold["ever_non_live"] is True and len(sim_fold["history_event_ids"]) == 3
    assert sim_fold["cleared_at"] is not None and sim_fold["first_seen"] == 1000


def test_shadow_mdh_forming_vs_closed_caliber_documented_behavior() -> None:
    # now_ts = quarter close + 600s: closed-bar expected open is C-900, mdh forming-bar expected open is C.
    c = 1798416000
    bar_open_closed = c - 900
    res_phys = classify_bar_freshness(kline={"timestamp": bar_open_closed, "open": 1, "high": 2, "low": 0.5, "close": 1.5}, decision_ts=c + 600)
    assert res_phys["status"] == "LIVE" and res_phys["expected_latest_closed_open_ts"] == bar_open_closed
    assert res_phys["shadow_mdh_status"] == "STALE"
    # lag of exactly 1 bar at close+10s must be non-LIVE STALE when not fallback.
    lag1 = classify_bar_freshness(kline={"timestamp": c - 1800, "open": 1, "high": 2, "low": 0.5, "close": 1.5}, decision_ts=c + 10)
    assert lag1["status"] == "STALE" and lag1["is_stale"] is True


def test_health_state_six_dimensions_and_not_run_not_zero() -> None:
    h = build_health_state(cost_status="NOT_RUN")
    assert len(h["health_dimensions"]) == 6
    assert set(h["health_dimensions"]) == {"liveness", "data_readiness", "cost_state", "strategy_verdict", "oos_confirmation", "execution_permission"}
    assert h["cost_state"]["status"] == "NOT_RUN" and h["cost_state"]["cost_headroom"] is None
    assert h_notrun_cost_is_none(h) is True
    assert h["not_run_zero_conversions"] == 0 and not (h["cost_state"]["cost_headroom"] == 0)
    assert h["strategy_verdict"]["status"] == "NO_GO" and h["strategy_verdict"]["reason_code"]
    assert h["oos_confirmation"]["status"] == "NOT_EVALUATED" and h["oos_confirmation"]["reason_code"] == "V2_OOS_READOUT_NOT_DUE"
    assert h["execution_permission"]["status"] == "NO_GO" and h["execution_permission"]["execution_enabled"] is False
    assert h["execution_permission"]["orders_submitted"] == 0 and h["execution_permission"]["exchange_mutation_enabled"] is False
    assert h["readback_status"] == "MATCH" and h["readback_scope"] == "SELF_READBACK_ONLY"
    assert h["implies_remote_ledger_consistent"] is False and h["implies_ab_consistency"] is False and h["implies_exchange_position_consistency"] is False

    h_real_path = ROOT / "reports/research/20270101_health_state_separation.json"
    hr = json.loads(h_real_path.read_text(encoding="utf-8"))
    assert len(hr["health_dimensions"]) == 6
    assert hr["liveness"]["status"] != hr["data_readiness"]["status"]
    assert hr["data_readiness"]["status"] != "LIVE" and hr["data_readiness"]["stale_non_live_n"] == 8
    assert hr["cost_state"]["status"] != "PASS" and hr["cost_state"]["cost_headroom"] is not None
    assert hr["strategy_verdict"]["status"] == "NO_GO" and hr["oos_confirmation"]["status"] == "NOT_EVALUATED"
    assert hr["criterion_hash"] == EXPECTED_CRIT_HASH and hr["cost_caliber"] and hr["cost_caliber_hash"]
    assert isinstance(hr["input_sha256"], list) and len(hr["input_sha256"]) >= 1 and hr["cutoff_ts"] == 1798787700

    non_interf = verify_trading_path_non_interference()
    assert non_interf["trading_path_replay_identical"] is True
    assert non_interf["trades_logical_sha256_run_a"] == non_interf["trades_logical_sha256_run_b"]
    assert non_interf["positions_snapshot_sha256_run_a"] == non_interf["positions_snapshot_sha256_run_b"]
    assert non_interf["trade_event_count"] > 0 and non_interf["no_production_import_of_opt20270101"] is True


def h_notrun_cost_is_none(h: dict) -> bool:
    return h["cost_state"]["cost_headroom"] is None


def test_m18_prereg_denominator_freeze_and_five_grid(tmp_path: Path) -> None:
    prereg_p = ROOT / "research/strategy_brainstorm_20270101/m18_prereg.json"
    manifest_p = ROOT / "research/strategy_brainstorm_20270101/m18_denominator_manifest.json"
    prereg = json.loads(prereg_p.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    body = {k: v for k, v in prereg.items() if k != "prereg_canonical_sha256"}
    assert prereg["prereg_canonical_sha256"] == canonical_sha256(body)
    assert prereg["method"] == "M18" and prereg["kappa"] > 0 and prereg["delta_floor"] > 0
    assert manifest["expected_n"] == len(manifest["cases"]) > 0
    assert manifest["cases_canonical_sha256"] == canonical_sha256(manifest["cases"])
    for c in manifest["cases"]:
        assert c["input_hash"] == canonical_sha256(c["input_payload"])
        for k in ("case_id", "assertion_id", "expected_result", "expected_failure_reason"):
            assert c.get(k)

    # Idempotency: existing files are never overwritten.
    tmp_pre = tmp_path / "prereg.json"
    tmp_pre.write_bytes(prereg_p.read_bytes())
    before = tmp_pre.read_bytes()
    lock_m18_prereg(tmp_pre)
    assert tmp_pre.read_bytes() == before

    # Unit check of four M18 outcomes and five-grid criterion_result mapping.
    base_case = {"case_id": "t1", "direction": 1, "delta": 20.0, "evaluated": True}
    r_strong = evaluate_m18_case(base_case, prereg)
    assert r_strong["m18_status"] == "FAIL_EXPECTED_NEGATIVE_CONTROL" and r_strong["criterion_result"] == "PASS" and r_strong["negative_control_red_passed"] is True
    r_weak = evaluate_m18_case({"case_id": "t2", "direction": 1, "delta": 1.0}, prereg)
    assert r_weak["m18_status"] == "WEAK_NEGATIVE" and r_weak["criterion_result"] == "WEAK_NEGATIVE"
    r_miss = evaluate_m18_case({"case_id": "t3", "direction": 1, "delta": -3.0}, prereg)
    assert r_miss["m18_status"] == "MISS" and r_miss["criterion_result"] == "FAIL" and r_miss["sub_status"] == "MISS"
    r_ne = evaluate_m18_case({"case_id": "t4", "direction": 1, "delta": None}, prereg)
    assert r_ne["m18_status"] == "NOT_EVALUATED" and r_ne["criterion_result"] == "NOT_EVALUATED"
    r_unk = evaluate_m18_case({"case_id": "t5", "direction": 1, "valid_input": False, "delta": "bad"}, prereg)
    assert r_unk["criterion_result"] == "UNKNOWN" and r_unk["sub_status"]

    fixture_results = [r_strong, r_miss, r_weak, r_ne, r_unk]
    expected_n = len(fixture_results)
    summary = summarize_criterion_results(fixture_results, expected_n)
    assert summary["expected_n"] == expected_n and summary["expected_n"] == 5
    assert summary["pass_n"] == 1 and summary["fail_n"] == 1 and summary["weak_negative_n"] == 1
    assert summary["not_evaluated_n"] == 1 and summary["unknown_n"] == 1
    assert summary["pass_n"] + summary["fail_n"] + summary["weak_negative_n"] + summary["not_evaluated_n"] + summary["unknown_n"] == expected_n
    assert summary["evaluated_n"] + summary["not_evaluated_n"] == expected_n
    assert summary["pass_rate"] == summary["pass_n"] / expected_n
    empty_s = summarize_criterion_results([], 0)
    assert empty_s["expected_n"] == 0 and empty_s["pass_rate"] is None and empty_s["unknown_n"] == 0

    # Frozen denominator: omitted manifest case stays NOT_EVALUATED; extra ids excluded from denominator.
    man_small = {"expected_n": 3, "cases": [{"case_id": "a"}, {"case_id": "b"}, {"case_id": "c"}]}
    obs = [
        {"case_id": "a", "direction": 1, "delta": 20.0},
        {"case_id": "extra_outside_manifest", "direction": 1, "delta": 50.0},
    ]
    ev = evaluate_m18_manifest(man_small, obs, prereg)
    assert ev["expected_n"] == 3 and ev["unexpected_case_ids"] == ["extra_outside_manifest"]
    by_id = {r["case_id"]: r for r in ev["results"]}
    assert by_id["b"]["criterion_result"] == "NOT_EVALUATED" and by_id["c"]["criterion_result"] == "NOT_EVALUATED"
    assert ev["summary"]["expected_n"] == ev["summary"]["pass_n"] + ev["summary"]["fail_n"] + ev["summary"]["weak_negative_n"] + ev["summary"]["not_evaluated_n"] + ev["summary"]["unknown_n"]

    rep = json.loads((ROOT / "reports/research/20270101_m18_governance.json").read_text(encoding="utf-8"))
    s = rep["m18_matrix"]["summary"]
    assert s["expected_n"] == manifest["expected_n"] and s["not_evaluated_n"] >= 1 and s["unknown_n"] >= 1
    assert s["pass_rate"] == s["pass_n"] / s["expected_n"]
    assert rep["prereg_locked_before_simulation"] is True


def test_criterion_half_life_layers_and_last_true_red() -> None:
    assert classify_failure_layer(ImportError("x")) == "TRANSPORT"
    assert classify_failure_layer(ModuleNotFoundError("x")) == "TRANSPORT"
    assert classify_failure_layer(TimeoutError("t")) == "TRANSPORT"
    assert classify_failure_layer(TimeoutError) == "TRANSPORT"
    assert classify_failure_layer(ConnectionError("c")) == "TRANSPORT"
    assert classify_failure_layer(json.JSONDecodeError("bad", "{}", 0)) == "PARSE"
    assert classify_failure_layer(ValueError("plain value error")) == "UNKNOWN"
    assert classify_failure_layer("BUSINESS_ASSERTION_RED") == "BUSINESS_RULE"
    assert classify_failure_layer(CostClosureError("closure")) == "BUSINESS_RULE"
    assert classify_failure_layer(RuntimeError("other")) == "UNKNOWN"

    rec = {"last_true_red_at": 1000, "last_true_red_reason": "BUSINESS_ASSERTION_RED", "consecutive_green_rounds": 4}
    kw = dict(half_life_seconds=10000, max_consecutive_green_rounds=5)
    rec_imp = update_criterion_health(rec, {"outcome_kind": "IMPORT_ERROR"}, now_ts=3000, current_round_nc_valid=False, **kw)
    assert rec_imp["last_true_red_at"] == 1000 and rec_imp["consecutive_green_rounds"] == 0
    rec_to = update_criterion_health(rec_imp, {"outcome_kind": "TIMEOUT"}, now_ts=4000, current_round_nc_valid=False, **kw)
    assert rec_to["last_true_red_at"] == 1000
    rec_parse = update_criterion_health(rec_to, {"outcome_kind": "JSON_DECODE_ERROR"}, now_ts=4500, current_round_nc_valid=False, **kw)
    last_true_red_at = rec_parse["last_true_red_at"]
    assert last_true_red_at == 1000

    # Cross-check directly against production update_exercise_record semantics.
    prod1 = update_exercise_record({"last_true_red_at": 1000}, "IMPORT_ERROR", now_ts=3000)
    prod2 = update_exercise_record(prod1, "TIMEOUT", now_ts=4000)
    prod_parse = update_exercise_record(prod2, "DEPENDENCY_ERROR", now_ts=4500)
    assert prod1["last_true_red_at"] == 1000 and prod2["last_true_red_at"] == 1000 and prod_parse["last_true_red_at"] == 1000

    rec_red = update_criterion_health(rec_parse, {"outcome_kind": "BUSINESS_ASSERTION_RED"}, now_ts=5000, current_round_nc_valid=True, **kw)
    assert rec_red["last_true_red_at"] == 5000 and rec_red["last_true_red_reason"] == "BUSINESS_ASSERTION_RED"
    assert rec_red["consecutive_green_rounds"] == 0 and rec_red["last_valid_negative_control_at"] == 5000
    rec_g1 = update_criterion_health(rec_red, {"outcome_kind": "GREEN", "positive_control_ok": True}, now_ts=5100, current_round_nc_valid=True, **kw)
    rec_g2 = update_criterion_health(rec_g1, {"outcome_kind": "GREEN", "positive_control_ok": True}, now_ts=5200, current_round_nc_valid=True, **kw)
    assert rec_g2["consecutive_green_rounds"] == 2 and rec_g2["last_true_red_at"] == 5000

    h_never = assess_half_life({"last_true_red_at": None}, now_ts=6000, half_life_seconds=10000, max_consecutive_green_rounds=5)
    assert h_never["status"] == "NO_TRUE_RED_EVER"
    h_full_green = assess_half_life({"last_true_red_at": 5900, "last_valid_negative_control_at": 5900, "consecutive_green_rounds": 5}, now_ts=6000, half_life_seconds=10000, max_consecutive_green_rounds=5)
    assert h_full_green["status"] == "FORCE_NEGATIVE_CONTROL_RERUN" and h_full_green["forced_negative_control_required"] is True
    h_old = assess_half_life({"last_true_red_at": 1000, "last_valid_negative_control_at": 1000, "consecutive_green_rounds": 0}, now_ts=20000, half_life_seconds=10000, max_consecutive_green_rounds=5)
    assert h_old["status"] == "FORCE_NEGATIVE_CONTROL_RERUN"
    h_ok = assess_half_life(rec_g2, now_ts=5300, half_life_seconds=10000, max_consecutive_green_rounds=5)
    assert h_ok["status"] == "WITHIN_HALF_LIFE" and h_ok["forced_negative_control_required"] is False


def test_s2601_five_real_replacements_and_guard(nc_suite: dict) -> None:
    cases = nc_suite["cases"]
    gov = nc_suite["gov"]
    assert len(cases) == 53 and LITERAL_STUB_NC_IDS == frozenset()
    by_id = {c["id"]: c for c in cases}
    assert len(by_id) == 53
    sba = gov["legacy_negative_controls_replay"]["strict_business_audit"]
    summary = {
        "business_assertion_red_n": sba["business_assertion_red_n"],
        "positive_passed": sba["positive_passed"],
        "criterion_hash": production_criterion_hash(),
        "by_kind": {},
    }
    for c in cases:
        k = c.get("failure_kind") or "BUSINESS_ASSERTION"
        summary["by_kind"][k] = summary["by_kind"].get(k, 0) + 1
    kind = "LITERAL_COMPARISON_STUB"
    assert summary["by_kind"].get(kind, 0) == 0
    assert summary["business_assertion_red_n"] == 53
    assert summary["positive_passed"] == 20
    assert summary["by_kind"].get(kind, 0) == 0
    criterion_hash = summary["criterion_hash"]
    assert criterion_hash == EXPECTED_CRIT_HASH

    assert sum(1 for c in cases if c.get("assertion_matched") is True) == 53
    assert all(c["failure_kind"] == "BUSINESS_ASSERTION" for c in cases)
    assert all(c["expected_failure_reason"] == c["expected_reason"] for c in cases)
    assert not any(c.get("governance_error") for c in cases)
    assert all("assertion_id" in c for c in cases)
    assert by_id["NC-COST-01"]["criterion_id"] == "C-COST-01"

    expected_assertions = {
        "NC-COST-06": ("stat_tools.assert_cost_closed.domain_code", "MISSING_ENTRY_COST", "C-COST-01"),
        "NC-DATA-10": ("evaluate_market_data_health.reason_codes.duplicate", "DUPLICATE_TIMESTAMPS", "C-DATA-01"),
        "NC-DEN-08": ("criteria.reconcile_denominator.reason_code", "DENOMINATOR_DRIFT_FROM_FROZEN", "C-DEN-01"),
        "NC-STAT-09": ("stat_method_contract.required_method", "METHOD_VERSION_MISMATCH", "C-STAT-01"),
        "NC-RISK-04": ("risk_stop_param_registry.canonical_sha256", "STOP_VERSION_MISMATCH", "C-RISK-01"),
    }
    for cid, (aid, reason, crit_id) in expected_assertions.items():
        c = by_id[cid]
        assert c["assertion_id"] == aid and c["expected_failure_reason"] == reason and c["actual_reason"] == reason
        assert c["related_criterion_id"] == crit_id and c["positive_control_not_red"] is True
    assert by_id["NC-COST-06"]["criterion_mapping_note"] == "scope_related"
    assert by_id["NC-DATA-10"]["actual"]["retained_evidence_sha256"][0] != by_id["NC-DATA-10"]["actual"]["retained_evidence_sha256"][1]
    assert gov["overall_governance_checks_pass"] is True
    assert gov["legacy_negative_controls_replay"]["literal_stub_ids_excluded_from_business_count"] == []

    # Guard fault injection: transport/parse/timeout faults NEVER count as business red.
    base_args = ("NC-TEST-G", "test", "inp", "EXP", "EXPECTED_REASON")
    imp = nc_mod.guard_business_case(*base_args, lambda: (_ for _ in ()).throw(ImportError("boom")))
    assert imp["failure_kind"] == "IMPORT_ERROR" and imp["observed_red"] is False and imp["assertion_matched"] is False
    tim = nc_mod.guard_business_case(*base_args, lambda: (_ for _ in ()).throw(TimeoutError("t")))
    assert tim["failure_kind"] == "TIMEOUT" and tim["observed_red"] is False
    jde = nc_mod.guard_business_case(*base_args, lambda: (_ for _ in ()).throw(json.JSONDecodeError("m", "d", 0)))
    assert jde["failure_kind"] in ("JSON_DECODE_ERROR", "PARSE_ERROR") and jde["observed_red"] is False
    unexp = nc_mod.guard_business_case(*base_args, lambda: (_ for _ in ()).throw(ValueError("unexpected")))
    assert unexp["failure_kind"] == "UNEXPECTED_EXCEPTION" and unexp["observed_red"] is False and unexp["governance_error"] is True
    weak_biz = nc_mod.guard_business_case(*base_args, lambda: ("OK", "WRONG_BUSINESS_REASON"))
    assert weak_biz["observed_red"] is False and weak_biz["failure_kind"] == "BUSINESS_ASSERTION"

    # Runtime non-import proof by AST and git zero-diff proof for src/.
    ast_ok = check_negative_controls_not_imported_by_production(ROOT)
    assert ast_ok is True
    src_diff = subprocess.run(["git", "diff", "5aa9a8f", "--", "src/"], cwd=str(ROOT), capture_output=True, text=True, check=True).stdout
    assert src_diff == "" and "negative_controls" not in src_diff

    retest = json.loads((ROOT / "reports/research/20270101_s2601_negative_controls_retest.json").read_text(encoding="utf-8"))
    assert retest["cases_n"] == 53 and retest["business_assertion_red_n"] == 53 and retest["assertion_matched_n"] == 53
    assert retest["literal_stub_n"] == 0 and retest["non_business_failure_kind_n"] == 0
    assert retest["criterion_hash_unchanged"] is True and retest["protected_src_zero_diff"] is True
    assert retest["ast_not_imported_by_production_runtime"] is True and retest["historical_20261226_receipt_preserved"] is True
    assert retest["positive_controls"]["positive_passed"] == 20 and retest["positive_controls"]["positive_total"] == 20
    assert len(retest["replaced_cases"]) == 5 and retest.get("retested_at_utc")


def test_size_matched_spearman_defect_fix_power_type1_and_w_all() -> None:
    # 1 block of size 8 + 5 blocks of size 1 -> legacy zip leaves 0.0 sentinel slots.
    sizes = [8, 1, 1, 1, 1, 1]
    x, y, bids = [], [], []
    idx = 0
    for bi, s in enumerate(sizes):
        for j in range(s):
            x.append(float(idx) + 0.1 * j)
            y.append(float((bi * 3 + j * 7) % 11) - 4.0)
            bids.append(f"b{bi}")
            idx += 1
    new_res = size_matched_cluster_permutation_spearman(x, y, bids, n_perm=400, seed=42)
    assert new_res["method"] == "size_matched_stratified_resample_v1" and new_res["unfilled_slots"] == 0
    assert new_res["all_slots_filled"] is True and new_res["unfilled_zero_sentinel_slots"] == 0
    assert new_res["p_value"] == new_res["p_cluster_perm"] and 0.0 < new_res["p_value"] <= 1.0
    again = size_matched_cluster_permutation_spearman(x, y, bids, n_perm=400, seed=42)
    assert again["p_value"] == new_res["p_value"]
    legacy_audit = audit_legacy_zip_zero_slots(x, y, bids, n_perm=400, seed=42)
    assert legacy_audit["legacy_mean_zero_sentinel_slots"] > 0 and legacy_audit["reproducer_p_matches_legacy"] is True

    rep = json.loads((ROOT / "reports/research/20270101_size_matched_spearman.json").read_text(encoding="utf-8"))
    sim = rep["simulation"]
    assert sim["type1_rejection_rate"] <= sim["type1_acceptance_max"]
    assert sim["power_rate"] >= sim["power_acceptance_min"]
    assert sim["M"] == 40 and sim["type1_rejection_rate"] >= 0.0
    w = rep["w_all_comparison"]
    assert round(w["w_all_net_sum"], 4) == -62.7701
    assert 0.0 < w["w_all_new_p"] <= 1.0 and w["w_all_old_p_from_a"] == pytest.approx(0.7958, abs=1e-4)
    assert w["exploratory_descriptive_only"] is True and w["not_a_p_hacking_selector"] is True


def _valid_intake_item(ref_wm: int) -> dict:
    return {
        "item_id": "it-1",
        "author_id": "a-1",
        "author_name": "Same Name",
        "口径": "net_pnl_full signed caliber",
        "分母": 30,
        "样本": "30 closed positions in window",
        "能否复算": True,
        "watermark_ms": ref_wm,
        "content_text": "claim body",
        "core_claim": "claim summary",
    }


def test_external_intake_four_columns_author_denominator_watermark_and_no_merge() -> None:
    assert INTAKE_FOUR_COLUMNS == ("口径", "分母", "样本", "能否复算")
    tpl = intake_template()
    for k in ("item_id", "author_id", "author_name", "content_sha256", "口径", "分母", "样本", "能否复算", "watermark_ms"):
        assert k in tpl
    ref = 1_800_000_000_000
    ok = validate_intake_item(_valid_intake_item(ref), reference_watermark_ms=ref)
    assert ok["accepted_into_trusted_pool"] is True and ok["watermark_status"] == "CURRENT" and ok["reason_code"] == "OK"

    it_no_author = _valid_intake_item(ref)
    it_no_author["author_id"] = ""
    r_na = validate_intake_item(it_no_author, reference_watermark_ms=ref)
    assert r_na["accepted_into_trusted_pool"] is False and r_na["reason_code"] == "REJECTED_MISSING_AUTHOR_ID"

    it_both = _valid_intake_item(ref)
    it_both.pop("author_id")
    it_both["分母"] = None
    r_both = validate_intake_item(it_both, reference_watermark_ms=ref)
    assert r_both["reason_code"] == "REJECTED_MISSING_AUTHOR_ID"
    assert "REJECTED_MISSING_AUTHOR_ID" in r_both["all_problems"] and "REJECTED_MISSING_DENOMINATOR" in r_both["all_problems"]

    it_den = _valid_intake_item(ref)
    del it_den["分母"]
    r_den = validate_intake_item(it_den, reference_watermark_ms=ref)
    assert r_den["accepted_into_trusted_pool"] is False and r_den["reason_code"] == "REJECTED_MISSING_DENOMINATOR"

    it_col = _valid_intake_item(ref)
    it_col["口径"] = ""
    r_col = validate_intake_item(it_col, reference_watermark_ms=ref)
    assert r_col["reason_code"] == "REJECTED_INCOMPLETE_FOUR_COLUMNS"

    it_stale = _valid_intake_item(ref - 60_000)
    r_st = validate_intake_item(it_stale, reference_watermark_ms=ref)
    assert r_st["watermark_status"] == "STALE" and r_st["accepted_into_trusted_pool"] is False

    # Same item_id in two distinct items is not an issue, but two different item_ids never merge; same author_name different author_id never merge.
    a1 = _valid_intake_item(ref)
    a2 = _valid_intake_item(ref)
    a2["item_id"] = "it-2"
    a2["author_id"] = "a-2"
    a2["author_name"] = "Same Name"  # same display name, different author_id
    b1 = _valid_intake_item(ref)
    b1["item_id"] = "it-3"
    b1["content_text"] = "different body for another item"
    batch = validate_intake_batch([a1, a2, b1], reference_watermark_ms=ref)
    assert len(batch["receipts_by_item_id"]) == 3 and set(batch["receipts_by_item_id"]) == {"it-1", "it-2", "it-3"}
    auth = summarize_authors(batch["receipts_by_item_id"].values())
    assert set(auth["distinct_author_ids"]) == {"a-1", "a-2"}
    assert len(auth["by_author_id"]) == 2 and auth["by_author_id"]["a-1"]["item_count"] == 2

    bad_hash = _valid_intake_item(ref)
    bad_hash["content_sha256"] = "0" * 64
    r_bh = validate_intake_item(bad_hash, reference_watermark_ms=ref)
    assert r_bh["accepted_into_trusted_pool"] is False and "CONTENT_HASH_MISMATCH" in r_bh["all_problems"]

    rep = json.loads((ROOT / "reports/research/20270101_external_intake_audit.json").read_text(encoding="utf-8"))
    assert rep["our_agent_id"] == OUR_ID and rep["our_id_present_in_corpus"] is False
    hom = rep["homonym_check"]
    assert set(hom["workbuddy_display_name_author_ids"]) == EXPECTED_4_HOMONYM_IDS
    assert len(hom["workbuddy_display_name_author_ids"]) == 4 and hom["all_distinct_and_none_is_our_id"] is True
    assert set(hom["summarized_author_ids_for_those_four"]) == EXPECTED_4_HOMONYM_IDS
    assert hom["single_author_multi_item_independent_item_ids"]["independent_item_id_count"] == hom["single_author_multi_item_independent_item_ids"]["expected_distinct_item_ids"]
    assert hom["single_author_multi_item_independent_item_ids"]["expected_distinct_item_ids"] > 1

    nine = rep["nine_clusters_replay"]
    assert nine["wide_direction_clusters_count"] == 9
    assert nine["non_prev_broadcast_non_paper_clusters_count"] == 7
    assert nine["strict_non_overlap_non_paper_relay_clusters_count"] == 6
    assert nine["a_new_signal_rule_ready_for_live_count"] == 0 and nine["clusters_len"] == 9
    assert nine["accepted_n"] + nine["rejected_n"] == 9 and nine["rejected_n"] == 9
    all140 = rep["all_140_items_replay"]
    assert all140["total_items"] == 140 and all140["accepted_n"] + all140["rejected_n"] == 140
    assert all140["rejection_reason_counts"].get("REJECTED_MISSING_DENOMINATOR", 0) > 100
    assert rep["watermark_synthetic_examples"]["stale_example"]["watermark_status"] == "STALE"


def test_stale_classify_forming_and_future_bar_never_live() -> None:
    c = 1798416000  # 900 整数倍收盘边界
    bar_exact = {"timestamp": c - 900, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5}
    bar_forming = {"timestamp": c, "open": 1.5, "high": 2.0, "low": 1.0, "close": 1.8}
    bar_future = {"timestamp": c + 900, "open": 1.5, "high": 2.0, "low": 1.0, "close": 1.8}

    # 精确边界：expected_closed 收盘 + delay 时刻判 LIVE
    r_boundary = classify_bar_freshness(kline=bar_exact, decision_ts=c + 10)
    assert r_boundary["status"] == "LIVE" and r_boundary["expected_latest_closed_open_ts"] == c - 900
    # 收盘 + 9s（未过 post_close_delay）时 expected 仍上一根，读到 C-900 属超前未确认发布 -> 非 LIVE UNKNOWN
    r_before_delay = classify_bar_freshness(kline=bar_exact, decision_ts=c + 9)
    assert r_before_delay["status"] != "LIVE"
    # 当前 forming bar（open=C 尚未收盘）与领先 1 bar / 未来 bar 均不得判 LIVE
    for b in (bar_forming, bar_future):
        r = classify_bar_freshness(kline=b, decision_ts=c + 10)
        assert r["status"] in STATUS_ENUM and r["status"] != "LIVE"
        assert r["status"] == "UNKNOWN"
        assert r["reason_code"] == "UNEXPECTED_NEWER_OR_UNCLOSED_BAR_OPEN"


def _setup_stale_build_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[list, dict]:
    calls: list = []
    fake_cache = {
        "source_url": "https://example.invalid/mock-klines",
        "fetched_at_utc": "2027-01-01T00:00:00Z",
        "cache_canonical_sha256": "0" * 64,
        "bars_by_symbol": {},
        "per_request_params_and_response_sha256": [],
    }

    def _fake_refresh(root, stale_rows=None, *, cache_path=None, **kw):
        calls.append(("refresh", str(cache_path)))
        Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
        Path(cache_path).write_text(json.dumps(fake_cache), encoding="utf-8")
        return fake_cache

    monkeypatch.setattr(stale_mod, "refresh_stale_kline_cache", _fake_refresh)
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network forbidden")))

    scan_stub = {
        "non_live_rows": [], "non_live_n": 0, "status_counts": {s: 0 for s in STATUS_ENUM},
        "symbol_bar_expected": 10, "symbol_bar_fresh": 10,
        "market_cycle_expected": 636, "market_cycle_present_in_decision_kline_opens": 636,
        "processing_cycle_unique_timestamps_n": 0, "missing_symbol_bar_slots_equal_8_expected_opens": True,
    }
    monkeypatch.setattr(stale_mod, "scan_stale_decisions", lambda root, **kw: scan_stub)
    monkeypatch.setattr(stale_mod, "verify_stale_rows_against_cache", lambda rows, cache: [])
    monkeypatch.setattr(stale_mod, "cross_check_trades_on_stale_signals", lambda root, rows: ([], {"mock": True}))
    monkeypatch.setattr(stale_mod, "run_stale_synthetic_controls", lambda: {
        "non_live_detection_rate": 1.0, "all_controls_pass": True,
    })
    a_path = tmp_path / stale_mod.A_JSON_REL
    a_path.parent.mkdir(parents=True, exist_ok=True)
    a_path.write_text(json.dumps({
        "section8_data_quality_and_health": {
            "kline_grid_and_staleness": {"global_union_distinct_kline_ts_present": 636},
            "data_health_and_healthcheck_fields": {"consecutive_green_count_note": "note"},
        }
    }), encoding="utf-8")
    ledger_p = tmp_path / stale_mod.DEFAULT_LEDGER_REL
    ledger_p.parent.mkdir(parents=True, exist_ok=True)
    ledger_p.write_bytes(b"")
    return calls, fake_cache


def test_stale_build_no_implicit_network_and_missing_cache_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1) refresh_cache=False 且缓存不存在：抛 FileNotFoundError 且 0 次网络抓取调用
    calls, fake_cache = _setup_stale_build_tmp(tmp_path, monkeypatch)
    with pytest.raises(FileNotFoundError, match="--refresh-cache"):
        stale_mod.build_stale_audit_artifacts(tmp_path, refresh_cache=False)
    assert calls == []

    # 2) refresh_cache=False 且缓存已存在：只读缓存，0 次抓取，network_used_in_this_run=False
    cache_p = tmp_path / stale_mod.DEFAULT_CACHE_REL
    cache_p.parent.mkdir(parents=True, exist_ok=True)
    cache_p.write_text(json.dumps(fake_cache), encoding="utf-8")
    doc_cached = stale_mod.build_stale_audit_artifacts(tmp_path, refresh_cache=False)
    assert calls == []
    assert doc_cached["network_used_in_this_run"] is False

    # 3) refresh_cache=True：显式调用抓取 1 次，network_used_in_this_run=True
    doc_refresh = stale_mod.build_stale_audit_artifacts(tmp_path, refresh_cache=True)
    assert len(calls) == 1
    assert doc_refresh["network_used_in_this_run"] is True


@pytest.mark.parametrize("bad_dir", [None, "bad", "1", 0, float("nan"), float("inf"), float("-inf"), True, False, 2, -2, 0.5, [1]])
def test_m18_invalid_direction_returns_unknown_without_raising(bad_dir) -> None:
    prereg = json.loads((ROOT / "research/strategy_brainstorm_20270101/m18_prereg.json").read_text(encoding="utf-8"))
    for case in (
        {"case_id": "bad-dir-top", "direction": bad_dir, "delta": 20.0, "evaluated": True},
        {"case_id": "bad-dir-payload", "input_payload": {"direction": bad_dir, "delta": 20.0, "evaluated": True}},
        {"case_id": "bad-dir-none-delta", "direction": bad_dir, "delta": None, "evaluated": False},
    ):
        r = evaluate_m18_case(case, prereg)
        assert r["criterion_result"] == "UNKNOWN"
        assert r["sub_status"] == "INVALID_INPUT_TYPE_OR_DOMAIN"
        assert r["negative_control_red_passed"] is False
        # 结果必须可被严格 JSON（禁止 NaN/Infinity 字面量）序列化
        json.dumps(r, allow_nan=False)


@pytest.mark.parametrize("bad_stat_key,bad_val", [
    ("SE_null", float("nan")), ("SE_null", float("inf")),
    ("q95_abs_delta_null", float("nan")), ("q95_abs_delta_null", float("inf")),
    ("delta_floor", float("nan")), ("delta_floor", float("inf")),
    ("kappa", float("nan")), ("kappa", float("inf")),
])
def test_m18_non_finite_delta_min_returns_unknown(bad_stat_key: str, bad_val: float) -> None:
    prereg = json.loads((ROOT / "research/strategy_brainstorm_20270101/m18_prereg.json").read_text(encoding="utf-8"))
    p2 = dict(prereg, **{bad_stat_key: bad_val})
    r = evaluate_m18_case({"case_id": "bad-dmin", "direction": 1, "delta": 20.0}, p2)
    assert r["criterion_result"] == "UNKNOWN" and r["sub_status"] == "INVALID_INPUT_TYPE_OR_DOMAIN"
    r_null = evaluate_m18_case({"case_id": "bad-null-param", "direction": -1, "delta": -20.0}, prereg, {"SE_null": float("nan")})
    assert r_null["criterion_result"] == "UNKNOWN" and r_null["sub_status"] == "INVALID_INPUT_TYPE_OR_DOMAIN"
    json.dumps(r, allow_nan=False)
    json.dumps(r_null, allow_nan=False)


def test_m18_non_finite_delta_and_valid_pm_one_directions() -> None:
    prereg = json.loads((ROOT / "research/strategy_brainstorm_20270101/m18_prereg.json").read_text(encoding="utf-8"))
    for bad_delta in (float("nan"), float("inf"), float("-inf")):
        r = evaluate_m18_case({"case_id": "bad-delta", "direction": 1, "delta": bad_delta}, prereg)
        assert r["criterion_result"] == "UNKNOWN" and r["sub_status"] == "INVALID_INPUT_TYPE_OR_DOMAIN"
        json.dumps(r, allow_nan=False)
    for d in (1, -1, 1.0, -1.0):
        r_ok = evaluate_m18_case({"case_id": "ok-dir", "direction": d, "delta": d * 20.0}, prereg)
        assert r_ok["criterion_result"] == "PASS" and r_ok["m18_status"] == "FAIL_EXPECTED_NEGATIVE_CONTROL"


def test_minor4_lag_vs_expected_bar_close_formula_and_doc() -> None:
    with (ROOT / "reports/research/20270101_stale_kline_audit.csv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 8
    for r in rows:
        ts = int(r["decision_timestamp"])
        exp_open = int(r["expected_latest_closed_open_ts"])
        expected_lag = round((ts - (exp_open + 900)) / 60.0, 2)
        assert float(r["lag_minutes_vs_expected_bar_close"]) == pytest.approx(expected_lag, abs=1e-9)
        assert float(r["lag_minutes_vs_expected_bar_close"]) == 0.17
        assert float(r["lag_minutes_vs_wallclock"]) > 2400
    doc = (ROOT / "docs/research/20270101_data_health_audit.md").read_text(encoding="utf-8")
    assert "2415.17" not in doc
    assert "(decision_ts - (expected_latest_closed_open + 900)) / 60" in doc


@pytest.mark.parametrize("bad_wm", [float("nan"), float("inf"), float("-inf"), "bad", True, False])
def test_minor5_intake_non_finite_or_bool_watermark_rejected(bad_wm) -> None:
    ref = 1_800_000_000_000
    it = _valid_intake_item(ref)
    it["watermark_ms"] = bad_wm
    r = validate_intake_item(it, reference_watermark_ms=ref)
    assert r["watermark_status"] != "CURRENT"
    assert r["watermark_status"] in ("UNKNOWN", "STALE")
    assert r["accepted_into_trusted_pool"] is False
    assert "INVALID_WATERMARK" in r["all_problems"]
    assert r["watermark_ms"] is None
    json.dumps(r, allow_nan=False)


def test_minor5_intake_none_watermark_and_positive_finite_denominator() -> None:
    ref = 1_800_000_000_000
    it_none = _valid_intake_item(ref)
    it_none["watermark_ms"] = None
    r_none = validate_intake_item(it_none, reference_watermark_ms=ref)
    assert r_none["watermark_status"] == "UNKNOWN" and r_none["accepted_into_trusted_pool"] is False
    assert "MISSING_WATERMARK" in r_none["all_problems"]

    for bad_den in (0, -5, -0.5, float("nan"), float("inf"), "30", True, None, ""):
        it = _valid_intake_item(ref)
        it["分母"] = bad_den
        r = validate_intake_item(it, reference_watermark_ms=ref)
        assert r["accepted_into_trusted_pool"] is False
        assert r["denominator_present"] is False and r["denominator_value"] is None
        assert r["reason_code"] == "REJECTED_MISSING_DENOMINATOR"
        json.dumps(r, allow_nan=False)
    for good_den in (0.5, 1, 30):
        it = _valid_intake_item(ref)
        it["分母"] = good_den
        r = validate_intake_item(it, reference_watermark_ms=ref)
        assert r["accepted_into_trusted_pool"] is True and r["denominator_present"] is True


def test_minor5_intake_batch_duplicate_item_id_conservation() -> None:
    ref = 1_800_000_000_000
    a1 = _valid_intake_item(ref)
    a1_dup = dict(a1, content_text="a different later body with same item_id")
    a2 = _valid_intake_item(ref)
    a2["item_id"] = "it-2"
    no_id_1 = _valid_intake_item(ref)
    no_id_1["item_id"] = None
    items = [a1, a1_dup, a2, no_id_1]
    batch = validate_intake_batch(items, reference_watermark_ms=ref)
    assert len(items) == batch["accepted_n"] + batch["rejected_n"] == 4
    assert len(batch["receipts"]) == len(items)
    first_rec = validate_intake_item(a1, reference_watermark_ms=ref)
    assert batch["receipts_by_item_id"]["it-1"]["content_sha256"] == first_rec["content_sha256"]
    assert batch["receipts_by_item_id"]["it-1"]["accepted_into_trusted_pool"] is True
    dup_recs = [r for r in batch["receipts"] if r.get("reason_code") == "DUPLICATE_ITEM_ID"]
    assert len(dup_recs) == 1 and dup_recs[0]["accepted_into_trusted_pool"] is False
    assert batch["accepted_n"] == 2 and batch["rejected_n"] == 2


def test_minor6_seed_health_ledger_event_id_validation_and_in_call_dedupe(tmp_path: Path) -> None:
    p = tmp_path / "ledger.jsonl"
    base = {"event_type": "ISSUE_OPENED", "issue_key": "BTCUSDT|KLINE", "symbol": "BTCUSDT", "status": "STALE", "timestamp": 1000}
    ev1 = dict(base, event_id="ev-dup-1")
    ev2 = dict(base, event_id="ev-dup-1", timestamp=1010)
    ev_other = dict(base, event_id="ev-other-2", timestamp=1020)
    added = seed_health_event_ledger(p, [ev1, ev2, ev_other])
    assert added == 2
    lines = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines) == 2
    assert seed_health_event_ledger(p, [ev1, ev_other]) == 0

    for bad_id in (None, "", "   ", 123):
        bad_ev = dict(base, event_id=bad_id)
        before = p.read_bytes()
        with pytest.raises(ValueError):
            seed_health_event_ledger(p, [ev1, bad_ev])
        assert p.read_bytes() == before


def test_minor7_size_matched_nan_obs_unfilled_zero_and_allow_nan_false() -> None:
    x = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    y_const = [2.0] * 6
    bids = ["b1", "b1", "b1", "b2", "b2", "b2"]
    res_nan = size_matched_cluster_permutation_spearman(x, y_const, bids, n_perm=50, seed=7)
    assert math.isnan(res_nan["rho"]) and res_nan["resample_executed"] is False
    assert res_nan["unfilled_slots"] == 0 and res_nan["unfilled_zero_sentinel_slots"] == 0
    assert res_nan.get("resample_skipped_reason")
    res_np0 = size_matched_cluster_permutation_spearman(x, [1, 2, 3, 4, 5, 6], bids, n_perm=0, seed=7)
    assert res_np0["resample_executed"] is False and res_np0["unfilled_slots"] == 0
    res_ok = size_matched_cluster_permutation_spearman(x, [2, 1, 4, 3, 6, 5], bids, n_perm=20, seed=7)
    assert res_ok["resample_executed"] is True and res_ok["unfilled_slots"] == 0

    with pytest.raises(ValueError):
        canonical_sha256({"x": float("nan")})
    with pytest.raises(ValueError):
        stale_mod.canonical_sha256({"x": float("inf")})
    with pytest.raises(ValueError):
        hs_mod.canonical_sha256({"x": float("nan")})
    with pytest.raises(ValueError):
        ei_mod.canonical_content_sha256({"window": float("nan")})


def test_minor8_overall_governance_gate_includes_positive_control_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    gov_ok = run_validator_governance()
    assert gov_ok["assertion_target_audit"]["positive_control_checks_passed"] is True
    assert gov_ok["overall_governance_checks_pass"] is True

    real_run = ose_mod.run_all_negative_controls

    def _broken_positive_controls(ctx):
        out = real_run(ctx)
        for c in out:
            if c["id"] in ose_mod.RETIRED_LITERAL_STUB_IDS:
                c["positive_control_not_red"] = False
                break
        return out

    monkeypatch.setattr(ose_mod, "run_all_negative_controls", _broken_positive_controls)
    gov_bad = run_validator_governance()
    assert gov_bad["assertion_target_audit"]["positive_control_checks_passed"] is False
    assert gov_bad["overall_governance_checks_pass"] is False


def test_oos_deviation_log_append_only_contract_on_tmp_copy(tmp_path: Path) -> None:
    real_log = ROOT / "research/strategy_brainstorm_20270101/oos_deviation_log.jsonl"
    tmp_log = tmp_path / "oos.jsonl"
    old_bytes = real_log.read_bytes()
    tmp_log.write_bytes(old_bytes)
    ev = {
        "event_id": "task2-test-append-idempotency-probe",
        "event_type": "offline_experiment",
        "recorded_at_utc": "2027-01-01T13:00:00Z",
        "actor": "pytest-offline-probe",
        "summary": "pytest tmp copy append-only probe (no real log touched)",
        "risk_tag": "OOS_CONTAMINATION_RISK",
        "contamination_risk_level": "LOW",
        "vps_restarted": False,
    }
    assert append_oos_event(tmp_log, ev) is True
    new_bytes = tmp_log.read_bytes()
    assert new_bytes.startswith(old_bytes) and new_bytes != old_bytes
    assert append_oos_event(tmp_log, ev) is False and tmp_log.read_bytes() == new_bytes
