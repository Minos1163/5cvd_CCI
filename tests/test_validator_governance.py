import math

import pytest

from src.observability.validator_governance import (
    HOLM_METHOD_VERSION,
    SAMPLE_EVIDENCE_STATUSES,
    assess_denominators,
    audit_legacy_negative_controls,
    build_search_ledger,
    count_trials_from_grid,
    evaluate_gate_probes,
    holm_correction,
)


FIXTURES = {
    "positive": [
        {"id": "p1", "input": {"score": 90}, "expected_pass": True},
        {"id": "p2", "input": {"score": 80}, "expected_pass": True},
    ],
    "negative": [
        {
            "id": "n1",
            "input": {"score": 20},
            "expected_pass": False,
            "expected_reason_code": "LOW_SCORE",
        },
        {"id": "n2", "input": {"score": 10}, "expected_pass": False},
    ],
}


def good_gate(payload: dict):
    score = payload["score"]
    return {
        "passes": score >= 50,
        "reason_code": "OK" if score >= 50 else "LOW_SCORE",
    }


def test_closed_set_constants():
    assert {
        "EMPTY_VALID",
        "UNKNOWN",
        "NOT_RUN",
        "PENDING",
        "UNVERIFIABLE",
        "READABLE",
        "CONFLICT",
        "STALE",
    } <= SAMPLE_EVIDENCE_STATUSES
    assert HOLM_METHOD_VERSION == "holm-step-down-v1"


def test_evaluate_gate_probes_verified_good_gate():
    res = evaluate_gate_probes(good_gate, FIXTURES)
    assert res["gate_verdict"] == "VERIFIED_PROBES"
    assert res["positive_total"] == 2
    assert res["positive_passed"] == 2
    assert res["negative_total"] == 2
    assert res["negative_business_assertion_red"] == 2
    assert res["interception_rate"] == 1.0
    assert res["false_reject_rate"] == 0.0
    assert res["miss_rate"] == 0.0
    assert res["caught_by_meta_negative"] is False
    assert res["caught_by_positive_controls"] is False


def test_evaluate_gate_probes_catches_always_pass_dumb_gate():
    res = evaluate_gate_probes(lambda payload: True, FIXTURES)
    assert res["gate_verdict"] == "FALSE_GREEN_GATE"
    assert res["caught_by_meta_negative"] is True
    assert res["negative_business_assertion_red"] == 0
    assert res["interception_rate"] == 0.0
    assert set(res["failed_negative_ids"]) == {"n1", "n2"}
    assert res["verification_status"] == "UNVERIFIED_OR_FAILED"


def test_evaluate_gate_probes_catches_always_reject_dumb_gate():
    res = evaluate_gate_probes(lambda payload: {"passes": False, "reason_code": "LOW_SCORE"}, FIXTURES)
    # All rejected: n1 matches reason code, n2 has no expected code so also rejected,
    # but both positives are killed -> overreject gate.
    assert res["gate_verdict"] == "OVERREJECT_GATE"
    assert res["caught_by_positive_controls"] is True
    assert res["positive_passed"] == 0
    assert res["false_reject_rate"] == 1.0


def test_exception_is_error_not_evidence_not_negative_red():
    def broken_gate(payload):
        if payload["score"] < 50:
            raise ImportError("simulated missing module")
        return True

    res = evaluate_gate_probes(broken_gate, FIXTURES)
    assert res["negative_business_assertion_red"] == 0
    assert res["gate_verdict"] == "FALSE_GREEN_GATE"
    neg_details = [d for d in res["details"] if d["id"] in {"n1", "n2"}]
    assert all(d["probe_outcome"] == "ERROR_NOT_EVIDENCE" for d in neg_details)
    assert all(d["business_assertion_red"] is False for d in neg_details)
    assert all(d["business_assertion_reached"] is False for d in neg_details)

    def timeout_gate(payload):
        raise TimeoutError("timed out")

    res_t = evaluate_gate_probes(timeout_gate, FIXTURES)
    assert res_t["negative_business_assertion_red"] == 0


def test_negative_reason_code_mismatch_not_counted_red():
    def wrong_reason_gate(payload):
        if payload["score"] >= 50:
            return {"passes": True, "reason_code": "OK"}
        return {"passes": False, "reason_code": "WRONG_TAG"}

    res = evaluate_gate_probes(wrong_reason_gate, FIXTURES)
    # n1 expects LOW_SCORE so it is not business red; n2 has no expected tag so it is red.
    assert res["negative_business_assertion_red"] == 1
    assert res["interception_rate"] == 0.5
    assert res["gate_verdict"] == "FALSE_GREEN_GATE"  # min_interception default 1.0

    empty_res = evaluate_gate_probes(good_gate, {"positive": [], "negative": []})
    assert empty_res["interception_rate"] is None


def test_audit_legacy_negative_controls():
    cases = [
        {"id": "a", "expected_red": True, "actual_observed_red": True, "failure_kind": "BUSINESS_ASSERTION"},
        {"id": "b", "expected_red": True, "actual_observed_red": True, "failure_kind": "IMPORT_ERROR"},
        {"id": "c", "expected_red": True, "actual_observed_red": True, "failure_kind": "TIMEOUT"},
        {"id": "d", "expected_red": True, "actual_observed_red": True, "failure_kind": "MISSING_FILE"},
        {"id": "e", "expected_red": True, "actual_observed_red": False, "failure_kind": "BUSINESS_ASSERTION"},
    ]
    res = audit_legacy_negative_controls(cases, positive_total=10, positive_passed=8)
    assert res["negative_total"] == 5
    assert res["business_assertion_red_n"] == 1
    assert res["interception_rate"] == pytest.approx(0.2)
    assert set(res["non_business_failure_ids"]) == {"b", "c", "d"}
    assert res["positive_pass_rate"] == pytest.approx(0.8)


def test_assess_denominators_keeps_missing_and_unknown_in_denominator():
    eligible = ["s1", "s2", "s3", "s4", "s5", "s6", "s7"]
    evidence = {
        "s1": {"status": "READABLE"},
        "s2": {"status": "UNKNOWN"},  # missing reason -> violation
        "s3": {"status": "NOT_RUN", "reason": "NOT_SCHEDULED"},
        "s4": {"status": "PENDING", "reason": "AWAITING_CLOSE"},
        "s5": {"status": "UNVERIFIABLE", "reason": "NO_TICK"},
        "s6": {"status": "CONFLICT", "judged": True},
        # s7 missing from evidence_by_id
    }
    res = assess_denominators(eligible, evidence, signal_ids=["s1", "s2"], fillable_ids=None)
    assert res["n_eligible"] == 7
    assert res["n_judged"] == 2
    assert res["n_unreadable"] == 1
    assert res["n_unknown"] == 1
    assert res["n_not_run"] == 1
    assert res["n_pending"] == 1
    assert res["n_unverifiable"] == 1
    assert res["evidence_coverage"] == pytest.approx(2 / 7)
    assert res["denominator_state"] == "READABLE_PARTIAL"
    assert res["n_signal"] == 2
    assert res["signal_denominator"] == 2
    assert res["n_fillable"] is None
    assert res["fillable_denominator"] is None
    assert res["n_performance"] == 7
    assert "s2" in res["missing_reason_ids"]

    complete = assess_denominators(["a", "b"], {"a": {"status": "READABLE"}, "b": {"status": "READABLE"}})
    assert complete["denominator_state"] == "READABLE_COMPLETE"
    assert complete["evidence_coverage"] == 1.0

    not_run = assess_denominators(["a"], {})
    assert not_run["denominator_state"] == "NOT_RUN"
    assert not_run["evidence_coverage"] == 0.0

    empty_valid = assess_denominators([], {"receipt": {"status": "EMPTY_VALID"}})
    assert empty_valid["evidence_coverage"] is None
    assert empty_valid["denominator_state"] == "EMPTY_VALID"

    empty_no_receipt = assess_denominators([], {})
    assert empty_no_receipt["evidence_coverage"] is None
    assert empty_no_receipt["denominator_state"] == "NOT_RUN"


def test_count_trials_and_search_ledger():
    assert count_trials_from_grid({"tp": [1.5, 2.0], "sl": [0.01]}) == 2
    assert count_trials_from_grid({"tp": [1.5, 2.0, 2.5], "sl": (0.01, 0.02), "fixed": {"fixed": 3}, "c": 7}) == 6
    assert count_trials_from_grid({}) == 1

    sym = build_search_ledger({"tp": [1, 2]}, {"sl": [1, 2]})
    assert sym["candidate_n_trials"] == 2
    assert sym["baseline_n_trials"] == 2
    assert sym["symmetric"] is True
    assert sym["asymmetry_warning"] is False
    assert sym["asymmetry_note"] is None

    asym = build_search_ledger({"tp": [1, 2, 3]}, 1)
    assert asym["candidate_n_trials"] == 3
    assert asym["baseline_n_trials"] == 1
    assert asym["symmetric"] is False
    assert asym["asymmetry_warning"] is True
    assert asym["asymmetry_note"]


def test_holm_correction_hand_computed_examples():
    r1 = holm_correction([0.001, 0.02, 0.04])
    assert r1["method"] == "holm-step-down-v1"
    assert r1["m"] == 3
    assert [i["rejected"] for i in r1["items"]] == [True, True, True]
    for got, exp in zip([i["p_adjusted"] for i in r1["items"]], [0.003, 0.04, 0.04]):
        assert got == pytest.approx(exp)

    r2 = holm_correction({"a": 0.01, "b": 0.04, "c": 0.041}, family_id="family-x")
    assert r2["family_id"] == "family-x"
    by_key = {i["key"]: i for i in r2["items"]}
    assert by_key["a"]["rejected"] is True
    assert by_key["b"]["rejected"] is False
    assert by_key["c"]["rejected"] is False
    assert by_key["a"]["p_adjusted"] == pytest.approx(0.03)
    assert by_key["b"]["p_adjusted"] == pytest.approx(0.08)
    # Standard Holm factor for last rank is (m - j + 1) = 1 -> max(0.08, 0.041) = 0.08
    assert by_key["c"]["p_adjusted"] == pytest.approx(0.08)
    assert [i["key"] for i in r2["items"]] == ["a", "b", "c"]

    for bad_alpha in (0, 1, -0.1):
        with pytest.raises(ValueError):
            holm_correction([0.1], alpha=bad_alpha)
    for bad_p in ([-0.01], [1.01], [float("nan")]):
        with pytest.raises(ValueError):
            holm_correction(bad_p)
