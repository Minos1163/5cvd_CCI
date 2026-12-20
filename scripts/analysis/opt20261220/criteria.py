"""确定性判据算子：分母冻结/四格账、策略 verdict、工程状态（任务书 §6.4 / §12 / §20）。"""
from __future__ import annotations

import datetime as dt
from typing import Any, Mapping, Sequence

try:
    from .common import canonical_json, sha256_bytes
except ImportError:
    from common import canonical_json, sha256_bytes  # type: ignore[no-redef]

VERDICTS = (
    "PASS",
    "NO_EDGE_OR_COST_BOUND",
    "NOT_ESTABLISHED",
    "UNDERPOWERED",
    "FAIL",
    "NOT_RUN",
)
ENGINEERING_STATUSES = ("COMPLETED", "FAIL", "UNKNOWN", "NOT_RUN")


def freeze_denominator(
    member_ids: Sequence[str],
    *,
    filter_spec: Mapping[str, Any],
    frozen_at: str | None = None,
    denominator_kind: str = "performance",
) -> dict[str, Any]:
    members = sorted(str(m) for m in member_ids)
    payload = {"kind": denominator_kind, "members": members, "filter_spec": dict(filter_spec)}
    return {
        "denominator_kind": denominator_kind,
        "n": len(members),
        "members": members,
        "members_hash": sha256_bytes(canonical_json(payload).encode("utf-8")),
        "filter_spec": dict(filter_spec),
        "frozen_at": frozen_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "FROZEN",
    }


def reconcile_denominator(
    frozen: Mapping[str, Any],
    *,
    started_n: int,
    reached_m: int,
    exited_k: int,
    undecided_j: int,
) -> dict[str, Any]:
    """四格对账：启动 N = 到终点 M + 中途退出 K + 未判 J；冻结分母不得重算。"""
    total = int(reached_m) + int(exited_k) + int(undecided_j)
    problems = []
    if int(started_n) != total:
        problems.append("FOUR_CELL_NOT_CLOSED")
    if int(started_n) != int(frozen.get("n", -1)):
        problems.append("DENOMINATOR_DRIFT_FROM_FROZEN")
    return {
        "status": "PASS" if not problems else "FAIL",
        "reason_code": problems[0] if problems else "DENOMINATOR_OK",
        "started_n": int(started_n),
        "reached_m": int(reached_m),
        "exited_k": int(exited_k),
        "undecided_j": int(undecided_j),
        "four_cell_sum": total,
        "frozen_n": frozen.get("n"),
        "frozen_members_hash": frozen.get("members_hash"),
        "problems": problems,
    }


def relabel_append_only(
    frozen: Mapping[str, Any],
    supplement_rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """补标只允许新增补充记录，不得重算旧分母。"""
    return {
        "frozen_members_hash": frozen.get("members_hash"),
        "frozen_n": frozen.get("n"),
        "supplement_n": len(supplement_rows),
        "supplement": [dict(r) for r in supplement_rows],
        "status": "APPEND_ONLY",
    }


def evaluate_strategy_verdict(
    *,
    cost_state: str,
    ci_low: float | None,
    ci_high: float | None,
    mde: float | None,
    target_effect: float | None,
    ci_crosses_zero: bool | None = None,
    cost_passes: bool = False,
) -> dict[str, Any]:
    """确定性策略 verdict（优先级：否定性成本结论 > 确定性失败 > 证据不足 > PASS）。"""
    if cost_state == "NO_EDGE_OR_COST_BOUND":
        return {"verdict": "NO_EDGE_OR_COST_BOUND", "reason_code": "COST_HEADROOM_BELOW_ONE",
                "passes": False}
    if cost_state in ("FAIL", "CONFLICT"):
        return {"verdict": "FAIL", "reason_code": f"COST_STATE_{cost_state}", "passes": False}
    if cost_state in ("UNKNOWN", "NOT_RUN", "STALE"):
        return {"verdict": cost_state, "reason_code": f"COST_STATE_{cost_state}", "passes": False}
    if ci_crosses_zero is None:
        ci_crosses_zero = ci_low is None or ci_high is None or (float(ci_low) <= 0.0 <= float(ci_high))
    if ci_crosses_zero:
        return {"verdict": "NOT_ESTABLISHED", "reason_code": "CI_CROSSES_ZERO", "passes": False}
    if mde is not None and target_effect is not None and mde > target_effect:
        return {"verdict": "UNDERPOWERED", "reason_code": "MDE_EXCEEDS_TARGET_EFFECT", "passes": False}
    if cost_state == "PASS" and cost_passes:
        return {"verdict": "PASS", "reason_code": "COST_AND_INTERVAL_OK", "passes": True}
    return {"verdict": "NOT_ESTABLISHED", "reason_code": "COST_GATE_NOT_PASS", "passes": False}


def evaluate_engineering_status(checks: Mapping[str, bool | None]) -> dict[str, Any]:
    """三格：写端写入 / 独立读回 / 负控必红。任一 False -> FAIL；任一 None -> UNKNOWN。"""
    failed = [k for k, v in checks.items() if v is False]
    unknown = [k for k, v in checks.items() if v is None]
    if failed:
        return {"status": "FAIL", "reason_code": "ENGINEERING_CHECK_FAILED", "failed": failed, "unknown": unknown}
    if unknown:
        return {"status": "UNKNOWN", "reason_code": "ENGINEERING_CHECK_UNKNOWN", "failed": [], "unknown": unknown}
    return {"status": "COMPLETED", "reason_code": "ALL_CHECKS_PASSED", "failed": [], "unknown": []}


def dedupe_with_audit(rows: Sequence[Mapping[str, Any]], key_field: str) -> dict[str, Any]:
    seen: dict[str, int] = {}
    kept: list[Mapping[str, Any]] = []
    duplicate_events = 0
    for row in rows:
        key = str(row.get(key_field))
        if key in seen:
            seen[key] += 1
            duplicate_events += 1
            continue
        seen[key] = 1
        kept.append(row)
    return {
        "kept": kept,
        "duplicate_events": duplicate_events,
        "unique_n": len(kept),
        "raw_n": len(rows),
        "counts": seen,
    }


def detect_multiple_testing_registry(*, tested_hypotheses: int, registered_ids: Sequence[str]) -> dict[str, Any]:
    unregistered = max(0, int(tested_hypotheses) - len(set(registered_ids)))
    return {
        "status": "PASS" if unregistered == 0 else "FAIL",
        "reason_code": "MULTIPLE_TESTING_OK" if unregistered == 0 else "MULTIPLE_TESTING_UNREGISTERED",
        "tested_hypotheses": int(tested_hypotheses),
        "registered_n": len(set(registered_ids)),
        "unregistered_n": unregistered,
    }
