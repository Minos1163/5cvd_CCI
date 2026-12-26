"""R-20 validator anti-false-green probes and R-23 multiple-testing ledgers.

Core principle: a negative control only counts as RED (intercepted) when the test
path executes normally and fails on a BUSINESS ASSERTION (the gate returns a reject
decision, optionally with the expected reason code). ImportError, TimeoutError,
missing files, or any raised exception are ``ERROR_NOT_EVIDENCE`` and never count as
successful negative-control interception.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Callable

SAMPLE_EVIDENCE_STATUSES = frozenset(
    {
        "EMPTY_VALID",
        "UNKNOWN",
        "NOT_RUN",
        "PENDING",
        "UNVERIFIABLE",
        "READABLE",
        "CONFLICT",
        "STALE",
    }
)
HOLM_METHOD_VERSION = "holm-step-down-v1"

_NON_JUDGED_STATUSES = ("UNKNOWN", "NOT_RUN", "PENDING", "UNVERIFIABLE")


def _extract_gate_result(raw) -> tuple[bool, str | None, list[str]]:
    if isinstance(raw, bool):
        return raw, None, []
    if isinstance(raw, Mapping):
        passes_val = raw.get("passes", raw.get("pass"))
        passes = bool(passes_val)
        reason_code = raw.get("reason_code")
        reason_codes = raw.get("reason_codes")
        codes = [str(c) for c in reason_codes] if isinstance(reason_codes, (list, tuple)) else []
        return passes, reason_code, codes
    return bool(raw), None, []


def evaluate_gate_probes(
    gate_fn: Callable[[Mapping], Mapping | bool],
    fixtures: Mapping,
    *,
    min_interception: float = 1.0,
    min_positive_pass: float = 1.0,
) -> dict:
    """Evaluate gate probes against literal, pre-registered independent truth fixtures.

    ``expected_pass`` and ``expected_reason_code`` come ONLY from ``fixtures`` — never
    computed by ``gate_fn`` or a formula shared with ``gate_fn``. A dummy gate that
    always PASSes fails negative controls (FALSE_GREEN_GATE); a dummy gate that always
    REJECTs fails positive controls (OVERREJECT_GATE).
    """
    positive_fixtures = list(fixtures.get("positive") or [])
    negative_fixtures = list(fixtures.get("negative") or [])

    details: list[dict] = []
    positive_details: list[dict] = []
    negative_details: list[dict] = []

    positive_passed = 0
    for sample in positive_fixtures:
        expected_pass = bool(sample.get("expected_pass", True))
        try:
            raw = gate_fn(sample["input"])
            passes, reason_code, _codes = _extract_gate_result(raw)
        except Exception as exc:
            detail = {
                "id": sample.get("id"),
                "expected_pass": expected_pass,
                "probe_outcome": "ERROR_NOT_EVIDENCE",
                "business_assertion_reached": False,
                "business_assertion_red": None,
                "control_passed": False,
                "passes": None,
                "reason_code": None,
                "failure_reason": f"{type(exc).__name__}: {exc}",
            }
        else:
            ok = passes is expected_pass
            if ok and expected_pass:
                positive_passed += 1
            detail = {
                "id": sample.get("id"),
                "expected_pass": expected_pass,
                "probe_outcome": "POSITIVE_PASS" if ok else "POSITIVE_FALSE_REJECT",
                "business_assertion_reached": True,
                "business_assertion_red": None,
                "control_passed": bool(ok),
                "passes": passes,
                "reason_code": reason_code,
                "failure_reason": None if ok else "POSITIVE_INPUT_REJECTED_OR_UNEXPECTED",
            }
        positive_details.append(detail)
        details.append(detail)

    neg_red = 0
    failed_negative_ids: list = []
    for sample in negative_fixtures:
        expected_pass = bool(sample.get("expected_pass", False))
        expected_reason = sample.get("expected_reason_code")
        try:
            raw = gate_fn(sample["input"])
            passes, reason_code, reason_codes = _extract_gate_result(raw)
        except Exception as exc:
            # Exception != business assertion red. Never count ImportError/Timeout as red.
            detail = {
                "id": sample.get("id"),
                "expected_pass": expected_pass,
                "probe_outcome": "ERROR_NOT_EVIDENCE",
                "business_assertion_reached": False,
                "business_assertion_red": False,
                "passes": None,
                "reason_code": None,
                "failure_reason": f"{type(exc).__name__}: {exc}",
            }
        else:
            rejected = not passes
            reason_match = True
            if expected_reason is not None:
                reason_match = (reason_code == expected_reason) or (
                    expected_reason in reason_codes
                )
            is_red = bool(rejected and reason_match and not expected_pass)
            if is_red:
                neg_red += 1
                outcome = "BUSINESS_ASSERTION_RED"
                failure_reason = None
            else:
                if not rejected:
                    outcome = "FALSE_GREEN_NOT_REJECTED"
                    failure_reason = "NEGATIVE_INPUT_NOT_REJECTED"
                elif not reason_match:
                    outcome = "REASON_CODE_MISMATCH"
                    failure_reason = (
                        f"EXPECTED_REASON_CODE_MISMATCH: expected {expected_reason!r}, "
                        f"got {reason_code!r}"
                    )
                else:
                    outcome = "UNEXPECTED_EXPECTED_PASS"
                    failure_reason = "FIXTURE_EXPECTED_PASS_TRUE_ON_NEGATIVE"
            detail = {
                "id": sample.get("id"),
                "expected_pass": expected_pass,
                "probe_outcome": outcome,
                "business_assertion_reached": True,
                "business_assertion_red": is_red,
                "passes": passes,
                "reason_code": reason_code,
                "failure_reason": failure_reason,
            }
        if not detail["business_assertion_red"]:
            failed_negative_ids.append(sample.get("id"))
        negative_details.append(detail)
        details.append(detail)

    positive_total = len(positive_fixtures)
    negative_total = len(negative_fixtures)
    interception_rate = (neg_red / negative_total) if negative_total else None
    false_reject_rate = (
        (1.0 - positive_passed / positive_total) if positive_total else None
    )
    miss_rate = (1.0 - interception_rate) if interception_rate is not None else None

    caught_by_meta_negative = bool(
        negative_total > 0
        and interception_rate is not None
        and interception_rate < min_interception
    )
    caught_by_positive_controls = bool(
        positive_total > 0
        and (positive_passed / positive_total) < min_positive_pass
    )

    if caught_by_meta_negative and caught_by_positive_controls:
        gate_verdict = "MIXED_FAILURE"
    elif caught_by_meta_negative:
        gate_verdict = "FALSE_GREEN_GATE"
    elif caught_by_positive_controls:
        gate_verdict = "OVERREJECT_GATE"
    else:
        gate_verdict = "VERIFIED_PROBES"

    verification_status = (
        "VERIFIED"
        if gate_verdict == "VERIFIED_PROBES" and not failed_negative_ids
        else "UNVERIFIED_OR_FAILED"
    )

    return {
        "gate_verdict": gate_verdict,
        "verdict": gate_verdict,
        "verification_status": verification_status,
        "gate_criterion_status": verification_status,
        "min_interception": min_interception,
        "min_positive_pass": min_positive_pass,
        "positive_total": positive_total,
        "positive_passed": positive_passed,
        "negative_total": negative_total,
        "negative_business_assertion_red": neg_red,
        "interception_rate": interception_rate,
        "false_reject_rate": false_reject_rate,
        "miss_rate": miss_rate,
        "false_green_rate": miss_rate,
        "caught_by_meta_negative": caught_by_meta_negative,
        "caught_by_positive_controls": caught_by_positive_controls,
        "failed_negative_ids": failed_negative_ids,
        "positive_details": positive_details,
        "negative_details": negative_details,
        "details": details,
    }


def audit_legacy_negative_controls(
    cases: Sequence[Mapping],
    *,
    positive_total: int | None = None,
    positive_passed: int | None = None,
    positive_pass_rate: float | None = None,
) -> dict:
    """Re-audit historical negative-control tables using strict business-red rules."""
    negative_cases = [c for c in cases if c.get("expected_red", True)]
    negative_total = len(negative_cases)
    business_red_ids: list = []
    non_business_failure_ids: list = []
    untriggered_negative_ids: list = []

    for c in negative_cases:
        kind = c.get("failure_kind")
        observed_red = bool(c.get("actual_observed_red"))
        if kind != "BUSINESS_ASSERTION":
            non_business_failure_ids.append(c.get("id"))
        if observed_red and kind == "BUSINESS_ASSERTION":
            business_red_ids.append(c.get("id"))
        elif not observed_red:
            untriggered_negative_ids.append(c.get("id"))

    if positive_pass_rate is None and positive_total and positive_passed is not None:
        positive_pass_rate = positive_passed / positive_total

    return {
        "negative_total": negative_total,
        "business_assertion_red_n": len(business_red_ids),
        "business_assertion_red_ids": business_red_ids,
        "interception_rate": (
            len(business_red_ids) / negative_total if negative_total else None
        ),
        "non_business_failure_ids": non_business_failure_ids,
        "untriggered_negative_ids": untriggered_negative_ids,
        "positive_total": positive_total,
        "positive_passed": positive_passed,
        "positive_pass_rate": positive_pass_rate,
    }


def assess_denominators(
    eligible_ids: Sequence[str],
    evidence_by_id: Mapping[str, Mapping],
    signal_ids: Sequence[str] | None = None,
    fillable_ids: Sequence[str] | None = None,
) -> dict:
    """Assess independent denominators and evidence coverage without silent drops.

    ``eligible_ids`` is the independently defined should-be-evaluated set (never
    derived from the gate under test). Missing evidence rows remain in the denominator
    and are counted as unreadable/missing. NO_TRADE/WATCH counts in gate_rejections
    are signal decision distributions, NOT the number of intercepted fillable
    opportunities; fillable denominators must be supplied independently.
    """
    unique_eligible = list(dict.fromkeys(eligible_ids))
    n_eligible = len(unique_eligible)
    n_judged = 0
    n_unreadable = 0
    counts = {s: 0 for s in _NON_JUDGED_STATUSES}
    missing_reason_ids: list = []
    unreadable_ids: list = []
    normalized_reasons: dict[str, str | None] = {}
    status_counts: dict[str, int] = {}

    for item_id in unique_eligible:
        rec = evidence_by_id.get(item_id)
        if rec is None or not isinstance(rec, Mapping):
            n_unreadable += 1
            unreadable_ids.append(item_id)
            normalized_reasons[item_id] = "MISSING_EVIDENCE_RECORD"
            continue
        status = rec.get("status")
        status_counts[str(status)] = status_counts.get(str(status), 0) + 1
        if status in _NON_JUDGED_STATUSES:
            counts[status] += 1
            reason = rec.get("reason") or rec.get("reason_code")
            if not reason:
                reason = "MISSING_REASON_CODE"
                missing_reason_ids.append(item_id)
            normalized_reasons[item_id] = reason
        if status == "READABLE" or rec.get("judged") is True:
            n_judged += 1

    evidence_coverage = (n_judged / n_eligible) if n_eligible else None
    if n_eligible == 0:
        denominator_state = (
            "EMPTY_VALID" if (evidence_by_id or signal_ids) else "NOT_RUN"
        )
    elif not evidence_by_id:
        denominator_state = "NOT_RUN"
    elif n_judged == n_eligible:
        denominator_state = "READABLE_COMPLETE"
    elif n_judged == 0 and (counts["UNKNOWN"] + n_unreadable) == n_eligible:
        denominator_state = "UNKNOWN"
    else:
        denominator_state = "READABLE_PARTIAL"

    n_signal = len(set(signal_ids)) if signal_ids is not None else None
    n_fillable = len(set(fillable_ids)) if fillable_ids is not None else None

    return {
        "n_eligible": n_eligible,
        "n_judged": n_judged,
        "n_unreadable": n_unreadable,
        "n_unreadable_or_missing": n_unreadable,
        "unreadable_ids": unreadable_ids,
        "n_unknown": counts["UNKNOWN"],
        "n_not_run": counts["NOT_RUN"],
        "n_pending": counts["PENDING"],
        "n_unverifiable": counts["UNVERIFIABLE"],
        "status_counts": status_counts,
        "evidence_coverage": evidence_coverage,
        "denominator_state": denominator_state,
        "signal_denominator": n_signal,
        "n_signal": n_signal,
        "fillable_denominator": n_fillable,
        "n_fillable": n_fillable,
        "performance_denominator": n_eligible,
        "n_performance": n_eligible,
        "missing_reason_ids": missing_reason_ids,
        "reason_violation_ids": list(missing_reason_ids),
        "normalized_reasons": normalized_reasons,
    }


def count_trials_from_grid(grid_spec: Mapping) -> int:
    """Compute Cartesian-product search trial count from a parameter grid."""
    total = 1
    for value in grid_spec.values():
        if isinstance(value, Mapping):
            if "fixed" in value:
                n = 1
            elif "values" in value and isinstance(value["values"], (list, tuple, set, frozenset, range)):
                n = len(value["values"])
            else:
                n = 1
        elif isinstance(value, (list, tuple, set, frozenset, range)):
            n = len(value)
        else:
            n = 1
        total *= n
    return total


def build_search_ledger(candidate_grid_or_count, baseline_grid_or_count) -> dict:
    """Build candidate vs baseline trial-count ledger (R-23 asymmetric-search guard)."""
    candidate_n = (
        count_trials_from_grid(candidate_grid_or_count)
        if isinstance(candidate_grid_or_count, Mapping)
        else int(candidate_grid_or_count)
    )
    baseline_n = (
        count_trials_from_grid(baseline_grid_or_count)
        if isinstance(baseline_grid_or_count, Mapping)
        else int(baseline_grid_or_count)
    )
    symmetric = candidate_n == baseline_n
    return {
        "candidate_n_trials": candidate_n,
        "baseline_n_trials": baseline_n,
        "symmetric": symmetric,
        "asymmetry_warning": not symmetric,
        "asymmetry_note": (
            None
            if symmetric
            else (
                f"Asymmetric search budget: candidate ran {candidate_n} trials while "
                f"baseline ran {baseline_n}; comparisons are not like-for-like unless "
                "the baseline is evaluated over a matched search budget."
            )
        ),
    }


def holm_correction(
    p_values: Sequence[float] | Mapping[str, float],
    alpha: float = 0.05,
    family_id: str = "default",
) -> dict:
    """Standard Holm step-down multiple-testing correction."""
    if not isinstance(alpha, (int, float)) or not math.isfinite(alpha) or not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must be in (0, 1), got {alpha!r}")

    if isinstance(p_values, Mapping):
        pairs = [(k, p_values[k]) for k in p_values]
    else:
        pairs = [(idx, p) for idx, p in enumerate(p_values)]

    for key, p in pairs:
        if not isinstance(p, (int, float)) or not math.isfinite(p) or not (0.0 <= p <= 1.0):
            raise ValueError(f"p-value for {key!r} must be finite and in [0, 1], got {p!r}")

    m = len(pairs)
    if m == 0:
        return {
            "method": HOLM_METHOD_VERSION,
            "family_id": family_id,
            "alpha": alpha,
            "m": 0,
            "items": [],
        }

    # Stable sort by p-value ascending; track original position for reconstruction.
    order = sorted(range(m), key=lambda i: (float(pairs[i][1]), i))
    p_sorted = [float(pairs[i][1]) for i in order]

    p_adj_sorted = [0.0] * m
    running_max = 0.0
    for i in range(m):
        factor = m - i  # (m - j + 1) with 1-based rank j = i + 1
        running_max = max(running_max, factor * p_sorted[i])
        p_adj_sorted[i] = min(1.0, running_max)

    rejected_sorted = [False] * m
    still_rejecting = True
    for i in range(m):
        threshold = alpha / (m - i)
        if still_rejecting and p_sorted[i] <= threshold:
            rejected_sorted[i] = True
        else:
            still_rejecting = False
            rejected_sorted[i] = False

    items_by_pos: list[dict | None] = [None] * m
    for rank, original_idx in enumerate(order):
        items_by_pos[original_idx] = {
            "key": pairs[original_idx][0],
            "p_raw": float(pairs[original_idx][1]),
            "p_adjusted": p_adj_sorted[rank],
            "rejected": bool(rejected_sorted[rank]),
        }

    return {
        "method": HOLM_METHOD_VERSION,
        "family_id": family_id,
        "alpha": alpha,
        "m": m,
        "items": items_by_pos,
    }
