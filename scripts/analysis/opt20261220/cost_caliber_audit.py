"""成本拆项、成本状态机与成本余量闸门（任务书 §4）。"""
from __future__ import annotations

import datetime as dt
import math
import os
import sys
from typing import Any, Iterable, Mapping, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from src.observability.cost_caliber import (  # noqa: E402
    COST_CALIBER_SPEC,
    COST_CALIBER_VERSION,
    COST_MODEL_VERSION,
    FEE_SCHEDULE_VERSION,
    FUNDING_RATE_VERSION,
    cost_caliber_hash,
)

try:  # 包导入
    from .common import canonical_json, f, sha256_bytes  # noqa: E402
    from scripts.analysis.cost_headroom import classify_cost_headroom  # noqa: E402
    from scripts.analysis.stat_tools import block_bootstrap, effective_sample_size  # noqa: E402
except ImportError:  # 直接运行脚本
    from common import canonical_json, f, sha256_bytes  # type: ignore[no-redef]
    from scripts.analysis.cost_headroom import classify_cost_headroom  # type: ignore[no-redef]
    from scripts.analysis.stat_tools import block_bootstrap, effective_sample_size  # type: ignore[no-redef]

STATE_VERSION = "cost-state-v2"
REQUIRED_COST_FIELDS = ("entry_cost", "fee_close", "slippage_close")
MIN_REGISTERED_BLOCKS = 10  # 预注册：块数 < 10 即使点估计过线也判 UNDERPOWERED

REASON_CODES = {
    "COST_DENOMINATOR_ZERO",
    "COST_FIELD_MISSING",
    "COST_CLOSE_LEG_MISSING",
    "FUNDING_MISSING",
    "MAKER_TAKER_CONFLICT",
    "COST_SIGN_ERROR",
    "COST_DUPLICATE_FEE",
    "COST_HEADROOM_BELOW_ONE",
    "CI_CROSSES_ZERO",
    "BLOCKS_BELOW_MINIMUM",
    "COST_OK",
}


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fingerprint(positions: Sequence[Mapping[str, Any]]) -> str:
    rows = [
        {
            "position_id": p.get("position_id"),
            "gross": p.get("gross"),
            "entry_cost": p.get("entry_cost"),
            "fee_close": p.get("fee_close"),
            "slippage_close": p.get("slippage_close"),
            "net": p.get("net_full"),
        }
        for p in positions
    ]
    return sha256_bytes(canonical_json(rows).encode("utf-8"))


def detect_duplicate_fee(legs: Sequence[Mapping[str, Any]]) -> bool:
    """同一 (position_id, event, recorded_at, reason, fraction) 的成本行出现两次 → 重复计费。"""
    seen: set = set()
    for leg in legs:
        key = (
            leg.get("position_id"),
            leg.get("event"),
            leg.get("recorded_at"),
            leg.get("reason"),
            leg.get("fraction"),
        )
        if key in seen:
            return True
        seen.add(key)
    return False


def detect_cost_sign_error(positions: Sequence[Mapping[str, Any]]) -> bool:
    """成本项应为非负；出现负成本或闭合残差超容差即判符号/记账错误。"""
    for p in positions:
        for key in ("entry_cost", "fee_close", "slippage_close"):
            value = p.get(key)
            if value is not None and float(value) < 0:
                return True
        residual = abs(float(p.get("gross", 0.0)) - float(p.get("fees", 0.0)) - float(p.get("net_full", 0.0)))
        if residual > 1e-4:
            return True
    return False


def classify_cost_inputs(positions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """先判输入完整性：缺失/冲突/符号错误优先级高于收益判定（fail-closed）。"""
    if not positions:
        return {"state": "UNKNOWN", "reason_code": "COST_DENOMINATOR_ZERO", "missing": ["positions"]}
    missing: list[str] = []
    close_missing: list[str] = []
    for p in positions:
        if p.get("closed") is False or p.get("final_reason") is None:
            close_missing.append(str(p.get("position_id")))
            continue
        if any(p.get(key) is None for key in REQUIRED_COST_FIELDS):
            missing.append(str(p.get("position_id")))
    if close_missing:
        return {"state": "UNKNOWN", "reason_code": "COST_CLOSE_LEG_MISSING", "missing": close_missing}
    if missing:
        return {"state": "UNKNOWN", "reason_code": "COST_FIELD_MISSING", "missing": missing}
    if detect_cost_sign_error(positions):
        return {"state": "CONFLICT", "reason_code": "COST_SIGN_ERROR", "missing": []}
    return {"state": "OK", "reason_code": "COST_OK", "missing": []}


def funding_state_for(position: Mapping[str, Any]) -> dict[str, Any]:
    """资金费：账本未记录 → 只数跨越的 8h 时点，金额固定 UNKNOWN，绝不补 0。"""
    entry = position.get("entry_time")
    exit_ts = position.get("final_ts")
    events = 0
    if entry and exit_ts and exit_ts > entry:
        first = ((int(entry) // 28800) + 1) * 28800
        events = max(0, int((int(exit_ts) - first) // 28800) + 1) if first <= int(exit_ts) else 0
    return {
        "funding_paid": None,
        "funding_received": None,
        "funding_events": events,
        "funding_rate_version": FUNDING_RATE_VERSION,
        "funding_state": "UNKNOWN" if events > 0 else "NOT_APPLICABLE",
        "funding_reason": "FUNDING_MISSING" if events > 0 else "NO_FUNDING_BOUNDARY_CROSSED",
    }


def build_cost_breakdown(positions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """逐笔与分组成本拆项（v2）。旧字段保留，新字段不覆盖旧字段。"""
    rows: list[dict[str, Any]] = []
    total_gross = total_cost = total_net = 0.0
    for p in positions:
        gross = float(p.get("gross", 0.0))
        cost = float(p.get("fees", 0.0))
        net = float(p.get("net_full", 0.0))
        entry_cost = float(p.get("entry_cost", 0.0))
        fee_close = float(p.get("fee_close", 0.0))
        slip_close = float(p.get("slippage_close", 0.0))
        # 开仓侧按 50/50 均分还原（fee_bps == slippage_bps 的常数假设下）
        fee_open = entry_cost / 2.0
        slip_open = entry_cost / 2.0
        funding = funding_state_for(p)
        total_gross += gross
        total_cost += cost
        total_net += net
        rows.append(
            {
                "position_id": p.get("position_id"),
                "symbol": p.get("symbol"),
                "side": p.get("side"),
                "channel": p.get("channel"),
                "leverage": p.get("leverage"),
                "reason": p.get("final_reason"),
                # 旧口径（历史兼容，deprecated 但保留）
                "entry_cost": f(entry_cost, 6),
                "fee": f(fee_close, 6),
                "slippage": f(slip_close, 6),
                "gross_pnl": f(gross, 6),
                "total_cost": f(cost, 6),
                "net_pnl_full": f(net, 6),
                "closure_residual": f(gross - cost - net, 8),
                # v2 拆项
                "fee_open": f(fee_open, 6),
                "fee_close": f(fee_close, 6),
                "slippage_open": f(slip_open, 6),
                "slippage_close": f(slip_close, 6),
                "fee_rate_open": COST_CALIBER_SPEC["fee_bps_assumed"] / 10000.0,
                "fee_rate_close": COST_CALIBER_SPEC["fee_bps_assumed"] / 10000.0,
                "maker_taker_open": "UNKNOWN",
                "maker_taker_close": "UNKNOWN",
                "fee_schedule_version": FEE_SCHEDULE_VERSION,
                "decision_price": p.get("entry_price"),
                "arrival_price": None,
                "fill_vwap": p.get("exit_price"),
                "spread_bps": None,
                "slippage_bps": COST_CALIBER_SPEC["slippage_bps_assumed"],
                "funding_paid": funding["funding_paid"],
                "funding_received": funding["funding_received"],
                "funding_events": funding["funding_events"],
                "funding_rate_version": funding["funding_rate_version"],
                "funding_state": funding["funding_state"],
                "funding_reason": funding["funding_reason"],
                "impact_cost": None,
                "impact_state": "MODELLED_NOT_OBSERVED",
                "participation_rate": None,
                "partial_fill_qty": None,
                "unfilled_qty": None,
                "cancel_reason": None,
                "borrow_financing": "NOT_APPLICABLE",
                "cost_caliber": COST_CALIBER_VERSION,
                "cost_caliber_hash": cost_caliber_hash(),
                "allocation_method": COST_CALIBER_SPEC["allocation_method"],
                "cost_model_version": COST_MODEL_VERSION,
                "source": p.get("cost_source") or "constant_assumption",
                "as_of": _utc_now(),
                "observed_at": p.get("final_ts"),
                "status": "OK" if abs(gross - cost - net) <= 1e-4 else "CONFLICT",
                "raw_ref": f"paper_trades.jsonl:{p.get('position_id')}",
            }
        )
    per_pos = [r["total_cost"] for r in rows]
    cost_per = (total_cost / len(rows)) if rows else None
    return {
        "cost_caliber": COST_CALIBER_VERSION,
        "cost_caliber_hash": cost_caliber_hash(),
        "cost_model_version": COST_MODEL_VERSION,
        "allocation_method": COST_CALIBER_SPEC["allocation_method"],
        "n_positions": len(rows),
        "totals": {
            "gross_pnl": f(total_gross, 6),
            "total_cost": f(total_cost, 6),
            "net_pnl_full": f(total_net, 6),
            "closure_residual": f(total_gross - total_cost - total_net, 8),
            "closure_max_abs_residual": f(max((abs(r["closure_residual"]) for r in rows), default=0.0), 8),
            "closure_all_closed": all(r["status"] == "OK" for r in rows),
            "cost_share_of_gross_profit": f(total_cost / total_gross, 4) if total_gross > 0 else None,
            "round_trip_cost_per_trade": f(cost_per, 4) if cost_per is not None else None,
            "round_trip_cost_per_trade_raw": cost_per,
            "single_side_cost_per_trade": f(cost_per / 2.0, 4) if cost_per is not None else None,
            "cost_min": f(min(per_pos), 4) if per_pos else None,
            "cost_max": f(max(per_pos), 4) if per_pos else None,
        },
        "states": {
            "fee": "ASSUMED_CONSTANT_5BPS",
            "funding": "UNKNOWN",
            "impact": "MODELLED_NOT_OBSERVED",
            "maker_taker": "UNKNOWN",
            "borrow_financing": "NOT_APPLICABLE",
            "partial_fills": "NOT_RECORDED",
            "unfilled_cancelled": "NOT_RECORDED",
        },
        "rows": rows,
    }


def cost_sensitivity(positions: Sequence[Mapping[str, Any]], *, multiples: Sequence[float] = (0.5, 1.0, 1.5, 2.0)) -> dict[str, Any]:
    """成本敏感性：净收益与 cost_headroom 随成本倍数的变化（只做评估，不反拟合）。"""
    base = build_cost_breakdown(positions)
    total_cost = float(base["totals"]["total_cost"] or 0.0)
    gross = float(base["totals"]["gross_pnl"] or 0.0)
    n = len(positions)
    out = {}
    for m in multiples:
        cost_m = total_cost * m
        net_m = gross - cost_m
        exp = net_m / n if n else None
        per = cost_m / n if n else None
        headroom = abs(exp) / per if exp is not None and per else None
        out[str(m)] = {
            "cost_multiple": m,
            "total_cost": f(cost_m, 4),
            "net": f(net_m, 4),
            "expectancy": f(exp, 4),
            "cost_per_trade": f(per, 4),
            "cost_headroom": f(headroom, 4) if headroom is not None else None,
        }
    return {"multiples": out, "note": "敏感性只评估安全边际，不得反向拟合成本参数使策略通过"}


def evaluate_cost_gate(
    positions: Sequence[Mapping[str, Any]],
    *,
    n_boot: int = 4000,
    seed: int = 42,
    alpha: float = 0.05,
    min_headroom: float = 1.0,
    min_blocks: int = MIN_REGISTERED_BLOCKS,
    funding_required: bool = False,
) -> dict[str, Any]:
    """成本余量闸门（fail-closed）。返回带 reason_code 的结构化状态。"""
    inputs = classify_cost_inputs(positions)
    base = {
        "state_version": STATE_VERSION,
        "computed_at": _utc_now(),
        "input_fingerprint": _fingerprint(positions),
        "cost_caliber": COST_CALIBER_VERSION,
        "cost_caliber_hash": cost_caliber_hash(),
        "cost_model_version": COST_MODEL_VERSION,
        "allocation_method": COST_CALIBER_SPEC["allocation_method"],
        "funding_state": "UNKNOWN",
        "impact_state": "MODELLED_NOT_OBSERVED",
        "maker_taker_state": "UNKNOWN",
        "n_positions": len(positions),
    }
    if inputs["state"] != "OK":
        return {
            **base,
            "state": inputs["state"],
            "status": inputs["state"],
            "passes": False,
            "reason_code": inputs["reason_code"],
            "missing": inputs["missing"],
            "cost_headroom": None,
            "expectancy_per_trade": None,
            "ci_low": None,
            "ci_high": None,
            "n_blocks": 0,
            "round_trip_cost_per_trade": None,
        }
    n = len(positions)
    total_cost = sum(float(p.get("fees", 0.0)) for p in positions)
    cost_per = total_cost / n if n else 0.0
    if cost_per <= 0.0:
        return {
            **base,
            "status": "UNKNOWN",
            "passes": False,
            "reason_code": "COST_DENOMINATOR_ZERO",
            "cost_headroom": None,
            "expectancy_per_trade": None,
            "ci_low": None,
            "ci_high": None,
            "n_blocks": 0,
            "round_trip_cost_per_trade": cost_per,
        }
    nets = [float(p["net_full"]) for p in positions]
    blocks = [f"{p.get('symbol')}|{p.get('entry_utc_day')}" for p in positions]
    boot = block_bootstrap(nets, blocks, n_boot=n_boot, seed=seed, alpha=alpha)
    point = boot["mean"]["point"]
    ci_low, ci_high = boot["mean"]["ci_low"], boot["mean"]["ci_high"]
    n_blocks = int(boot.get("n_blocks") or 0)
    verdict = classify_cost_headroom(
        expectancy_point=point,
        ci_low=ci_low,
        ci_high=ci_high,
        cost_per_trade=cost_per,
        n_positions=n,
        n_blocks=n_blocks,
        min_headroom=min_headroom,
    )
    status = verdict["status"]
    reason = "COST_OK"
    if status == "NO_EDGE_OR_COST_BOUND":
        reason = "COST_HEADROOM_BELOW_ONE"
    elif status == "NOT_ESTABLISHED":
        reason = "BLOCKS_BELOW_MINIMUM" if n_blocks < 2 else "CI_CROSSES_ZERO"
    elif status == "UNKNOWN":
        reason = "COST_DENOMINATOR_ZERO"
    elif status == "PASS" and n_blocks < min_blocks:
        status = "UNDERPOWERED"
        reason = "BLOCKS_BELOW_MINIMUM"
        verdict = {**verdict, "passes": False}
    # 资金费未记录：策略结论已是否定态时不改判；若点估计本可 PASS，则降级为 NOT_ESTABLISHED
    funding_any = any(funding_state_for(p)["funding_events"] > 0 for p in positions)
    funding_state = "UNKNOWN" if funding_any else "NOT_APPLICABLE"
    if funding_state == "UNKNOWN" and status == "PASS":
        status = "NOT_ESTABLISHED"
        reason = "FUNDING_MISSING"
        verdict = {**verdict, "passes": False}
    if funding_required and funding_state == "UNKNOWN":
        status = "UNKNOWN"
        reason = "FUNDING_MISSING"
        verdict = {**verdict, "passes": False}
    return {
        **base,
        "status": status,
        "passes": bool(verdict["passes"]),
        "reason_code": reason,
        "status_reason": verdict["status_reason"],
        "cost_headroom": f(verdict["cost_headroom"], 4) if verdict.get("cost_headroom") is not None else None,
        "cost_headroom_raw": verdict.get("cost_headroom"),
        "expectancy_per_trade": f(point, 4),
        "expectancy_per_trade_raw": point,
        "ci_low": f(ci_low, 2) if ci_low is not None else None,
        "ci_high": f(ci_high, 2) if ci_high is not None else None,
        "n_blocks": n_blocks,
        "n_eff": f(effective_sample_size([sum(1 for b in blocks if b == k) for k in set(blocks)]), 2),
        "round_trip_cost_per_trade": f(cost_per, 4),
        "round_trip_cost_per_trade_raw": cost_per,
        "funding_state": funding_state,
        "funding_events_total": sum(funding_state_for(p)["funding_events"] for p in positions),
    }


def replay_reference_headroom() -> dict[str, Any]:
    """12-12 窗口强制回放：必须得到 cost_headroom≈0.0041 且 NO_EDGE_OR_COST_BOUND。"""
    try:
        from .common import window_positions as _wp
    except ImportError:
        from common import window_positions as _wp  # type: ignore[no-redef]

    positions, _ = _wp()
    return evaluate_cost_gate(positions)
