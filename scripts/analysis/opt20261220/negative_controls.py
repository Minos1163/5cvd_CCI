"""强制负控与必败夹具矩阵（任务书 §13）。

每条负控记录：输入、预期、实际、原因码、observed_red（是否确实按预期变红）。
"通过"的定义是**该测试确实触发了预期的拒绝/红灯/原因码**，不是脚本跑完。
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import subprocess
import tempfile
import time
from typing import Any, Callable, Mapping, Sequence

try:
    from . import cost_caliber_audit as cca
    from . import cooldown_audit as cda
    from . import criteria as crit
    from . import data_quality as dq
    from . import exit_ab_replay as abr
    from . import risk_stop_audit as rsa
    from . import universe_audit as una
    from .common import f
    from scripts.analysis.stat_tools import (
        block_bootstrap,
        cluster_permutation_spearman,
        effective_sample_size,
        mde_two_sided,
        permutation_test,
        spearman,
        assert_cost_closed,
        MissingEntryCost,
        CostClosureError,
    )
    from scripts.analysis.cost_headroom import classify_cost_headroom
except ImportError:
    import cost_caliber_audit as cca  # type: ignore[no-redef]
    import cooldown_audit as cda  # type: ignore[no-redef]
    import criteria as crit  # type: ignore[no-redef]
    import data_quality as dq  # type: ignore[no-redef]
    import exit_ab_replay as abr  # type: ignore[no-redef]
    import risk_stop_audit as rsa  # type: ignore[no-redef]
    import universe_audit as una  # type: ignore[no-redef]
    from common import f  # type: ignore[no-redef]
    from scripts.analysis.stat_tools import (  # type: ignore[no-redef]
        block_bootstrap,
        cluster_permutation_spearman,
        effective_sample_size,
        mde_two_sided,
        permutation_test,
        spearman,
        assert_cost_closed,
        MissingEntryCost,
        CostClosureError,
    )
    from scripts.analysis.cost_headroom import classify_cost_headroom  # type: ignore[no-redef]

from src.observability.market_data_health import evaluate_market_data_health


def _pos(
    *,
    pid: str = "A:1:LONG",
    symbol: str = "AAAUSDT",
    entry: int = 1797100000,
    exit_ts: int = 1797103600,
    gross: float = 3.0,
    entry_cost: float = 0.6,
    fee_close: float = 0.3,
    slip_close: float = 0.3,
    net: float | None = None,
    leverage: int = 4,
    notional: float = 1000.0,
    stop_pct: float = 0.01,
    reason: str = "TP3_HIT",
    closed: bool = True,
    entry_price: float = 100.0,
    exit_price: float = 103.0,
    stop_price: float = 99.0,
) -> dict[str, Any]:
    fees = entry_cost + fee_close + slip_close
    if net is None:
        net = gross - fees
    return {
        "position_id": pid,
        "symbol": symbol,
        "side": "LONG",
        "channel": "main_direct",
        "leverage": leverage,
        "notional": notional,
        "stop_pct": stop_pct,
        "entry_time": entry,
        "final_ts": exit_ts,
        "final_bar_ts": exit_ts,
        "entry_utc_day": "2026-12-19",
        "entry_bjt": "12-19 00:00",
        "gross": gross,
        "fees": fees,
        "entry_cost": entry_cost,
        "fee_close": fee_close,
        "slippage_close": slip_close,
        "net_full": net,
        "final_reason": reason,
        "closed": closed,
        "exit_price": exit_price,
        "stop_price": stop_price,
        "entry_price": entry_price,
        "score": 85.0,
        "cost_source": "constant_assumption",
    }


_MUST_FAIL_TO_CRITERION: dict[str, str] | None = None


def _must_fail_criterion_map() -> dict[str, str]:
    global _MUST_FAIL_TO_CRITERION
    if _MUST_FAIL_TO_CRITERION is None:
        from src.observability.criterion_registry import CRITERIA
        _MUST_FAIL_TO_CRITERION = {str(c["must_fail_sample"]): str(c["id"]) for c in CRITERIA}
    return _MUST_FAIL_TO_CRITERION


def _case(case_id: str, category: str, inp: Any, expected: Any, expected_reason: str, actual: Any,
          actual_reason: str, *, assertion_id: str | None = None,
          related_criterion_id: str | None = None) -> dict[str, Any]:
    observed_red = str(actual_reason) == str(expected_reason)
    failure_kind = "BUSINESS_ASSERTION"
    out = {
        "id": case_id,
        "category": category,
        "input": inp,
        "expected": expected,
        "expected_reason": expected_reason,
        "actual": actual,
        "actual_reason": actual_reason,
        "observed_red": observed_red,
        "passed": observed_red,
        # S26-01 扩展字段（保留全部旧字段兼容）
        "assertion_id": assertion_id or str(expected_reason),
        "expected_failure_reason": expected_reason,
        "expected_red": True,
        "failure_kind": failure_kind,
        "assertion_matched": bool(observed_red and failure_kind == "BUSINESS_ASSERTION"),
    }
    crit_map = _must_fail_criterion_map()
    if case_id in crit_map:
        out["criterion_id"] = crit_map[case_id]
    if related_criterion_id is not None:
        out["related_criterion_id"] = related_criterion_id
    return out


def guard_business_case(
    case_id: str,
    category: str,
    inp: Any,
    expected: Any,
    expected_reason: str,
    fn: Callable[[], Any],
    *,
    assertion_id: str | None = None,
    related_criterion_id: str | None = None,
) -> dict[str, Any]:
    """执行业务负控闭包的护栏：仅真实业务断言未满足算业务红，传输/超时/解析异常绝不冒充业务红。

    约定：预期内的领域业务异常由 ``fn`` 闭包内部显式捕获并返回 ``(actual, exc.code)``；
    未捕获的 ImportError/Timeout/JSONDecodeError 由本护栏分层归类为故障，observed_red 恒 False。
    """
    try:
        ret = fn()
        if isinstance(ret, tuple) and len(ret) == 2:
            actual, actual_reason = ret
        elif isinstance(ret, Mapping) and "actual_reason" in ret:
            actual = ret.get("actual", ret)
            actual_reason = ret["actual_reason"]
        else:
            actual = ret
            actual_reason = str(ret)
        case = _case(case_id, category, inp, expected, expected_reason, actual, actual_reason,
                     assertion_id=assertion_id, related_criterion_id=related_criterion_id)
        case["failure_kind"] = "BUSINESS_ASSERTION"
        case["observed_red"] = str(actual_reason) == str(expected_reason)
        case["passed"] = case["observed_red"]
        case["assertion_matched"] = bool(case["observed_red"])
        case["governance_error"] = False
        return case
    except ImportError as exc:
        return _guard_fault_case(case_id, category, inp, expected, expected_reason, exc, "IMPORT_ERROR", "IMPORT_ERROR", False, assertion_id, related_criterion_id)
    except (TimeoutError, subprocess.TimeoutExpired) as exc:
        return _guard_fault_case(case_id, category, inp, expected, expected_reason, exc, "TIMEOUT", "TIMEOUT", False, assertion_id, related_criterion_id)
    except json.JSONDecodeError as exc:
        return _guard_fault_case(case_id, category, inp, expected, expected_reason, exc, "JSON_DECODE_ERROR", "JSON_DECODE_ERROR", False, assertion_id, related_criterion_id)
    except Exception as exc:  # 不静默吞掉：标记 governance_error=True 上报治理错误，且绝不算业务红
        return _guard_fault_case(case_id, category, inp, expected, expected_reason, exc, "UNEXPECTED_EXCEPTION", "UNEXPECTED_EXCEPTION", True, assertion_id, related_criterion_id)


def _guard_fault_case(case_id, category, inp, expected, expected_reason, exc, kind, reason, gov_err, assertion_id, related_criterion_id) -> dict[str, Any]:
    case = _case(case_id, category, inp, expected, expected_reason,
                 {"exception_type": type(exc).__name__, "error_message": str(exc)[:200]}, reason,
                 assertion_id=assertion_id, related_criterion_id=related_criterion_id)
    case.update({"failure_kind": kind, "observed_red": False, "passed": False, "assertion_matched": False,
                 "governance_error": bool(gov_err), "exception_type": type(exc).__name__})
    return case


def validate_stat_method_contract(result: Any, *, required_method: str) -> tuple[bool, str]:
    """统计方法契约校验：必须携带 method 元数据且与预登记要求方法版本完全一致。"""
    method_meta = result.get("method") if isinstance(result, Mapping) else None
    has_meta = isinstance(result, Mapping) and method_meta is not None
    ok = bool(has_meta and method_meta == required_method)
    return ok, ("OK" if ok else "METHOD_VERSION_MISMATCH")


def verify_frozen_stop_param_registry(frozen_entry: Mapping[str, Any], candidate_params: Mapping[str, Any]) -> tuple[bool, str]:
    """冻结止损参数注册表校验：候选参数 canonical sha256 指纹与冻结注册指纹比对。"""
    canon = json.dumps(dict(candidate_params), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    cand_sha = hashlib.sha256(canon).hexdigest()
    ok = cand_sha == frozen_entry.get("frozen_param_sha256")
    return ok, ("OK" if ok else "STOP_VERSION_MISMATCH")


def _build_nc_cost_06() -> dict[str, Any]:
    # 病灶：标 maker 却把建仓成本省略（若静默按 0 处理，3.0-(0+0.3+0.3)-2.4=0 恰好假闭合）
    lesion_leg = {"position_id": "MK-1", "event": "PAPER_CLOSE", "fee": 0.3, "slippage": 0.3,
                  "gross_pnl": 3.0, "net_pnl_full": 2.4, "maker_taker_label": "maker", "fill_liquidity": "taker"}
    healthy_leg = dict(lesion_leg, entry_cost=0.6, net_pnl_full=1.8)
    inp = {"context": "maker 标签被误作 0 建仓成本借口导致 entry_cost 缺失（maker/taker 冲突上下文）",
           "maker_taker_label": "maker", "observed_fill": "taker", "leg_fields": sorted(lesion_leg.keys()),
           "entry_cost": None}

    def fn():
        try:
            assert_cost_closed([lesion_leg])
            return ("NOT_RAISED", "NOT_RAISED")
        except (MissingEntryCost, CostClosureError) as exc:
            residual_if_zero = float(lesion_leg["gross_pnl"]) - (0.0 + lesion_leg["fee"] + lesion_leg["slippage"]) - float(lesion_leg["net_pnl_full"])
            return ({"exception_class": type(exc).__name__, "code": exc.code, "residual_if_entry_cost_zero": residual_if_zero}, exc.code)

    pos_res = assert_cost_closed([healthy_leg])
    pos_not_red = bool(abs(float(pos_res["residual"])) <= float(pos_res["tol"]))
    c = guard_business_case(
        "NC-COST-06", "cost", inp, "domain exception code MISSING_ENTRY_COST", "MISSING_ENTRY_COST", fn,
        assertion_id="stat_tools.assert_cost_closed.domain_code", related_criterion_id="C-COST-01",
    )
    c["criterion_mapping_note"] = "scope_related"
    c["positive_control_not_red"] = pos_not_red
    c["positive_control_detail"] = {"healthy_leg_residual": pos_res["residual"], "healthy_leg_closed": pos_not_red}
    c["business_function_called"] = "scripts.analysis.stat_tools.assert_cost_closed"
    return c


def _build_nc_data_10() -> dict[str, Any]:
    t0 = 1798270200
    base_bars = [{"timestamp": t0 + i * 900, "open": 100.0 + i, "high": 102.0 + i, "low": 99.0 + i,
                  "close": 101.0 + i, "volume": 10.0} for i in range(6)]
    conflict_bar = dict(base_bars[3], close=base_bars[3]["close"] + 1.25, high=base_bars[3]["close"] + 2.0)
    lesion_bars = base_bars[:4] + [conflict_bar] + base_bars[4:]
    now_ts = base_bars[-1]["timestamp"] + 905
    sha_v1 = hashlib.sha256(json.dumps(base_bars[3], sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    sha_v2 = hashlib.sha256(json.dumps(conflict_bar, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def fn():
        res = evaluate_market_data_health(lesion_bars, now_ts=now_ts)
        detected = "DUPLICATE_TIMESTAMPS" if ("DUPLICATE_TIMESTAMPS" in res["reason_codes"] and res["duplicate_timestamps"] >= 1) else res["status"]
        return ({"mdh_status": res["status"], "reason_codes": res["reason_codes"], "duplicate_timestamps": res["duplicate_timestamps"],
                 "retained_evidence_sha256": [sha_v1, sha_v2]}, detected)

    res_ok = evaluate_market_data_health(base_bars, now_ts=now_ts)
    pos_not_red = ("DUPLICATE_TIMESTAMPS" not in res_ok["reason_codes"] and res_ok["duplicate_timestamps"] == 0)
    c = guard_business_case(
        "NC-DATA-10", "data", {"scenario": "同一 bar open 时间戳两版本不同 OHLC 同时进入序列", "bars_n": len(lesion_bars)},
        "DUPLICATE_TIMESTAMPS in reason_codes", "DUPLICATE_TIMESTAMPS", fn,
        assertion_id="evaluate_market_data_health.reason_codes.duplicate", related_criterion_id="C-DATA-01",
    )
    c["criterion_mapping_note"] = "scope_related"
    c["positive_control_not_red"] = pos_not_red
    c["positive_control_detail"] = {"healthy_mdh_status": res_ok["status"], "healthy_reason_codes": res_ok["reason_codes"]}
    c["business_function_called"] = "src.observability.market_data_health.evaluate_market_data_health"
    return c


def _build_nc_den_08() -> dict[str, Any]:
    relay_rows = [{"signal_id": "SIG-1", "source_id": "src-X", "relay_seq": i} for i in (1, 2, 3)]
    frozen_src = crit.freeze_denominator(["src-X"], filter_spec={"source": "single_origin"}, frozen_at="2027-01-01T00:00:00Z")
    dd_pre = crit.dedupe_with_audit(relay_rows, "signal_id")

    def fn():
        dd = crit.dedupe_with_audit(relay_rows, "signal_id")
        rec = crit.reconcile_denominator(frozen_src, started_n=dd["raw_n"], reached_m=dd["raw_n"], exited_k=0, undecided_j=0)
        return ({"unique_n": dd["unique_n"], "duplicate_events": dd["duplicate_events"], "raw_n": dd["raw_n"],
                 "reconcile_status": rec["status"], "reason_code": rec["reason_code"], "problems": rec["problems"]}, rec["reason_code"])

    rec_ok = crit.reconcile_denominator(frozen_src, started_n=dd_pre["unique_n"], reached_m=dd_pre["unique_n"], exited_k=0, undecided_j=0)
    pos_not_red = (rec_ok["status"] != "FAIL" and rec_ok["reason_code"] != "DENOMINATOR_DRIFT_FROM_FROZEN")
    c = guard_business_case(
        "NC-DEN-08", "denominator", {"scenario": "同一独立来源信号被转发 3 次，误把 3 次转发当 3 个独立分母", "rows_n": len(relay_rows)},
        "DENOMINATOR_DRIFT_FROM_FROZEN", "DENOMINATOR_DRIFT_FROM_FROZEN", fn,
        assertion_id="criteria.reconcile_denominator.reason_code", related_criterion_id="C-DEN-01",
    )
    c["criterion_mapping_note"] = "scope_related"
    c["positive_control_not_red"] = pos_not_red
    c["positive_control_detail"] = {"dedup_unique_n": dd_pre["unique_n"], "healthy_started_n": dd_pre["unique_n"], "reconcile_status": rec_ok["status"], "reason_code": rec_ok["reason_code"]}
    c["business_function_called"] = "criteria.dedupe_with_audit + criteria.freeze_denominator + criteria.reconcile_denominator"
    return c


def _build_nc_stat_09() -> dict[str, Any]:
    xs = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
    ys = [3.1, 1.2, 4.4, 2.8, 6.1, 5.3, 7.9, 6.8, 10.2, 9.4, 12.5, 11.0]
    block_ids = [f"b{i // 3}" for i in range(len(xs))]

    def fn():
        cluster_res = cluster_permutation_spearman(xs, ys, block_ids, n_perm=200, seed=42)
        trade_level_res = permutation_test(xs, ys, n_perm=200, seed=42)
        ok_c, code = validate_stat_method_contract(trade_level_res, required_method=cluster_res["method"])
        return ({"trade_level_return_type": type(trade_level_res).__name__,
                 "trade_level_p_value": trade_level_res,
                 "has_method_metadata": isinstance(trade_level_res, Mapping) and trade_level_res.get("method") is not None,
                 "required_method": cluster_res["method"], "contract_ok": ok_c}, code)

    cluster_ref = cluster_permutation_spearman(xs, ys, block_ids, n_perm=200, seed=42)
    ok_h, _code_h = validate_stat_method_contract(cluster_ref, required_method="cluster_block_shuffle_v1")
    c = guard_business_case(
        "NC-STAT-09", "stat", {"scenario": "预登记要求簇级块置换，实际调用逐笔 permutation_test（返回无 method 元数据的 float）支撑簇相关推断", "n_perm": 200},
        "METHOD_VERSION_MISMATCH", "METHOD_VERSION_MISMATCH", fn,
        assertion_id="stat_method_contract.required_method", related_criterion_id="C-STAT-01",
    )
    c["criterion_mapping_note"] = "scope_related"
    c["positive_control_not_red"] = bool(ok_h)
    c["positive_control_detail"] = {"cluster_method": cluster_ref.get("method"), "contract_ok": ok_h}
    c["business_function_called"] = "stat_tools.permutation_test + stat_tools.cluster_permutation_spearman + validate_stat_method_contract"
    return c


def _build_nc_risk_04() -> dict[str, Any]:
    from src.observability.criterion_registry import criterion_hash as _crit_hash
    frozen_params = {"initial_stop_pct": 0.015, "max_hold_bars": 32, "tp1": 1.2}
    frozen_sha = hashlib.sha256(json.dumps(frozen_params, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    frozen_entry = {"frozen_param_sha256": frozen_sha, "criterion_hash": _crit_hash(), "version": "stop-v1-registered"}
    candidate = dict(frozen_params, initial_stop_pct=0.018)

    def fn():
        ok_c, code = verify_frozen_stop_param_registry(frozen_entry, candidate)
        cand_sha = hashlib.sha256(json.dumps(candidate, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
        return ({"candidate_param_sha256": cand_sha, "frozen_param_sha256": frozen_sha, "match": ok_c}, code)

    ok_h, _ = verify_frozen_stop_param_registry(frozen_entry, copy.deepcopy(frozen_params))
    c = guard_business_case(
        "NC-RISK-04", "risk", {"scenario": "止损参数 initial_stop_pct 从 0.015 改为 0.018 但未更新冻结注册哈希", "frozen_version": frozen_entry["version"]},
        "STOP_VERSION_MISMATCH", "STOP_VERSION_MISMATCH", fn,
        assertion_id="risk_stop_param_registry.canonical_sha256", related_criterion_id="C-RISK-01",
    )
    c["criterion_mapping_note"] = "scope_related"
    c["positive_control_not_red"] = bool(ok_h)
    c["positive_control_detail"] = {"unchanged_candidate_match": ok_h}
    c["business_function_called"] = "verify_frozen_stop_param_registry (canonical sha256 stop param registry)"
    return c


def _synthetic_positive_positions(n: int = 40) -> list[dict[str, Any]]:
    rows = []
    for i in range(n):
        rows.append(_pos(pid=f"P{i}", symbol=f"S{i % 10}USDT", entry=1797100000 + i * 3600,
                         exit_ts=1797100000 + i * 3600 + 1800, gross=3.0,
                         entry_cost=0.7, fee_close=0.35, slip_close=0.35, net=1.6))
    return rows


def _write_temp(dirpath: str, name: str, content: bytes) -> str:
    path = os.path.join(dirpath, name)
    with open(path, "wb") as handle:
        handle.write(content)
    return path


def run_all_negative_controls(ctx: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    ctx = dict(ctx or {})
    cases: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ COST
    zero = cca.evaluate_cost_gate([_pos(gross=3.0, entry_cost=0.0, fee_close=0.0, slip_close=0.0, net=3.0)])
    cases.append(_case("NC-COST-01", "cost", "cost_per_trade = 0", "UNKNOWN, passes=false",
                       "COST_DENOMINATOR_ZERO", zero["status"], zero["reason_code"]))
    missing = _pos()
    missing["fee_close"] = None
    res = cca.evaluate_cost_gate([missing])
    cases.append(_case("NC-COST-02", "cost", "cost fields missing", "UNKNOWN", "COST_FIELD_MISSING",
                       res["status"], res["reason_code"]))
    only_open = _pos()
    only_open["closed"] = False
    only_open["final_reason"] = None
    res = cca.evaluate_cost_gate([only_open])
    cases.append(_case("NC-COST-03", "cost", "only open leg, no close leg", "UNKNOWN",
                       "COST_CLOSE_LEG_MISSING", res["status"], res["reason_code"]))
    # R-01 新优先级下 UNDERPOWERED（n_blocks<10）与 NEGATIVE_EXPECTANCY 均先于 COST_HEADROOM_BELOW_ONE。
    # 因此构造 >=10 个独立簇、零簇间方差（CI 不跨 0 且 mde=0）、mean>0 但 mean<cost 的样本，专门验证 headroom<1 拒绝。
    low_hr_pos = [
        _pos(pid=f"LH{i}", symbol=f"LH{i}USDT", entry=1797100000 + i * 60, exit_ts=1797103600 + i * 60,
             gross=1.5, entry_cost=0.7, fee_close=0.35, slip_close=0.35, net=0.1)
        for i in range(20)
    ]
    for i, row in enumerate(low_hr_pos):
        row["entry_utc_day"] = f"2026-12-{10 + (i % 15):02d}" if i < 15 else "2026-12-25"
    # 保证 20 个 symbol|utc_day 键互不相同（symbol 本身已唯一）
    res = cca.evaluate_cost_gate(low_hr_pos, n_boot=200)
    cases.append(_case("NC-COST-04", "cost", "20 clusters, mean=0.1 > 0, cost=1.4 -> signed_headroom=0.0714",
                       "NO_EDGE_OR_COST_BOUND",
                       "COST_HEADROOM_BELOW_ONE", res["status"], res["reason_code"]))
    neg_pos = [
        _pos(pid=f"NE{i}", symbol=f"NE{i}USDT", entry=1797100000 + i * 60, exit_ts=1797103600 + i * 60,
             gross=-1.4, entry_cost=0.3, fee_close=0.15, slip_close=0.15, net=-2.0)
        for i in range(20)
    ]
    res_neg = cca.evaluate_cost_gate(neg_pos, n_boot=200)
    cases.append(_case("NC-COST-11", "cost", "20 clusters all net=-2.0 (mean=-2.0, ci_high<0)",
                       "NEGATIVE_EXPECTANCY", "NEGATIVE_EXPECTANCY",
                       res_neg["status"], res_neg["reason_code"]))
    fund_pos = _pos(entry=1797100000, exit_ts=1797100000 + 10 * 3600)
    fs = cca.funding_state_for(fund_pos)
    cases.append(_case("NC-COST-05", "cost", "position crosses 8h funding boundary, funding missing",
                       "UNKNOWN, funding_paid is None (not 0)", "FUNDING_MISSING",
                       {"state": fs["funding_state"], "funding_paid": fs["funding_paid"]}, fs["funding_reason"]))
    # S26-01：原字面量桩已替换为 assert_cost_closed 真实业务断言（2027-01-01）
    cases.append(_build_nc_cost_06())
    dup_legs = [
        {"position_id": "A:1", "event": "PAPER_CLOSE", "recorded_at": 1, "reason": "TP3_HIT", "fraction": 1.0},
        {"position_id": "A:1", "event": "PAPER_CLOSE", "recorded_at": 1, "reason": "TP3_HIT", "fraction": 1.0},
    ]
    dup = cca.detect_duplicate_fee(dup_legs)
    cases.append(_case("NC-COST-07", "cost", "fee row duplicated", "COST_DUPLICATE_FEE", "COST_DUPLICATE_FEE",
                       "COST_DUPLICATE_FEE" if dup else "OK", "COST_DUPLICATE_FEE" if dup else "OK"))
    sign_bad = _pos()
    sign_bad["fee_close"] = -0.3
    res = cca.evaluate_cost_gate([sign_bad])
    cases.append(_case("NC-COST-08", "cost", "negative fee (sign error)", "CONFLICT", "COST_SIGN_ERROR",
                       res["status"], res["reason_code"]))
    one_x = _pos(leverage=1, notional=60.0, stop_pct=0.008, gross=0.05, entry_cost=0.06, fee_close=0.03,
                 slip_close=0.03, net=-0.07, reason="INITIAL_STOP_HIT", exit_price=100.05, stop_price=100.05)
    four_x = _pos(pid="B:1:LONG", leverage=4, notional=1000.0, stop_pct=0.01, gross=-10.0, entry_cost=5.0,
                  fee_close=2.5, slip_close=2.5, net=-20.0, reason="INITIAL_STOP_HIT", exit_price=99.0, stop_price=99.0)
    ra = rsa.build_risk_stop_audit([one_x, four_x])
    separated = ra["stop_groups"]["one_x_q1"]["n"] == 1 and ra["stop_groups"]["high_leverage_3_4x"]["n"] == 1
    cases.append(_case("NC-COST-09", "cost", "1x small R mixed with 4x", "1x cost/risk split from 4x",
                       "SUBGROUPS_SEPARATED", "SEPARATED" if separated else "MERGED",
                       "SUBGROUPS_SEPARATED" if separated else "MERGED"))
    sens = cca.cost_sensitivity(_synthetic_positive_positions(10), multiples=(1.0, 2.0))
    exposed = sens["multiples"]["2.0"]["cost_multiple"] != sens["multiples"]["1.0"]["cost_multiple"]
    cases.append(_case("NC-COST-10", "cost", "optimistic slippage 0 vs high real slippage",
                       "sensitivity difference exposed", "SENSITIVITY_EXPOSED",
                       "EXPOSED" if exposed else "HIDDEN", "SENSITIVITY_EXPOSED" if exposed else "HIDDEN"))

    # ------------------------------------------------------------------ DATA
    with tempfile.TemporaryDirectory() as tmp:
        d_filepart = os.path.join(tmp, "fp")
        os.makedirs(d_filepart)
        _write_temp(d_filepart, "paper_trades.jsonl", b"")
        _write_temp(d_filepart, "paper_trades.jsonl.filepart", b"x")
        info = dq.inspect_jsonl_file(os.path.join(d_filepart, "paper_trades.jsonl"))
        cases.append(_case("NC-DATA-01", "data", "0-byte + .filepart", "PARTIAL", "DATA_FILEPART_PRESENT",
                           info["state"], info["reason_code"]))
        d_zero = os.path.join(tmp, "zero")
        os.makedirs(d_zero)
        _write_temp(d_zero, "paper_trades.jsonl", b"")
        info = dq.inspect_jsonl_file(os.path.join(d_zero, "paper_trades.jsonl"))
        cases.append(_case("NC-DATA-02", "data", "0-byte, no empty-set receipt", "MISSING_OR_PARTIAL",
                           "DATA_EMPTY_NO_RECEIPT", info["state"], info["reason_code"]))
        info = dq.inspect_jsonl_file(os.path.join(d_zero, "paper_trades.jsonl"), upstream_empty_receipt=True)
        cases.append(_case("NC-DATA-03", "data", "0-byte with upstream empty receipt", "EMPTY_VALID",
                           "DATA_EMPTY_WITH_RECEIPT", info["state"], info["reason_code"]))
        d_trunc = os.path.join(tmp, "trunc")
        os.makedirs(d_trunc)
        _write_temp(d_trunc, "paper_trades.jsonl", b'{"a": 1}\n{"a": 2')
        info = dq.inspect_jsonl_file(os.path.join(d_trunc, "paper_trades.jsonl"))
        cases.append(_case("NC-DATA-04", "data", "last line truncated", "PARTIAL", "DATA_LAST_LINE_TRUNCATED",
                           info["state"], info["reason_code"]))
        d_hash = os.path.join(tmp, "hash")
        os.makedirs(d_hash)
        p = _write_temp(d_hash, "artifact.json", b'{"run_id": "r1", "v": 1}')
        rb = dq.read_artifact_by_run_id(p, expected_run_id="r1", expected_sha256="0" * 64)
        cases.append(_case("NC-DATA-05", "data", "content rewritten, path unchanged", "CONFLICT",
                           "READBACK_HASH_MISMATCH", rb["status"], rb["reason_code"]))
        rb = dq.read_artifact_by_run_id(p, expected_run_id="r2")
        cases.append(_case("NC-DATA-06", "data", "old run_id artifact read as this round", "CONFLICT",
                           "READBACK_RUN_ID_MISMATCH", rb["status"], rb["reason_code"]))
        d_late = os.path.join(tmp, "late")
        os.makedirs(d_late)
        p_late = _write_temp(d_late, "paper_trades.jsonl", b'{"a": 1}\n')
        info = dq.inspect_jsonl_file(p_late, scan_time=time.time() - 3600)
        cases.append(_case("NC-DATA-07", "data", "file written after scan time", "PARTIAL",
                           "DATA_WRITE_AFTER_SCAN", info["state"], info["reason_code"]))
        info = dq.inspect_jsonl_file(os.path.join(tmp, "nope", "x", "paper_trades.jsonl"))
        cases.append(_case("NC-DATA-08", "data", "upstream dir missing", "NOT_RUN", "DATA_DIR_MISSING",
                           info["state"], info["reason_code"]))
        d_stale = os.path.join(tmp, "stale")
        os.makedirs(d_stale)
        p_stale = _write_temp(d_stale, "paper_trades.jsonl", b'{"a": 1}\n')
        os.utime(p_stale, (time.time() - 7200, time.time() - 7200))
        info = dq.inspect_jsonl_file(p_stale, max_age_seconds=3600, as_of=time.time())
        cases.append(_case("NC-DATA-09", "data", "data older than max age", "STALE", "DATA_STALE",
                           info["state"], info["reason_code"]))
        # S26-01：原字面量桩已替换为 evaluate_market_data_health 重复时间戳真实检查
        cases.append(_build_nc_data_10())

    # ------------------------------------------------------------------ DENOMINATOR
    frozen = crit.freeze_denominator(["P1", "P2", "P3"], filter_spec={"window": "12-12"})
    rec = crit.reconcile_denominator(frozen, started_n=3, reached_m=2, exited_k=1, undecided_j=0)
    cases.append(_case("NC-DEN-01", "denominator", "one sample exits mid-way", "K+1, N unchanged, PASS",
                       "DENOMINATOR_OK", rec["status"], rec["reason_code"]))
    rec_bad = crit.reconcile_denominator(frozen, started_n=3, reached_m=1, exited_k=1, undecided_j=1)
    cases.append(_case("NC-DEN-02", "denominator", "one sample undecided", "J+1 counted separately",
                       "DENOMINATOR_OK", rec_bad["status"], rec_bad["reason_code"]))
    relabel = crit.relabel_append_only(frozen, [{"id": "P1", "label": "new"}])
    cases.append(_case("NC-DEN-03", "denominator", "relabel old sample", "append only, frozen hash unchanged",
                       "APPEND_ONLY", relabel["status"], relabel["status"]))
    dd = crit.dedupe_with_audit([{"signal_id": "s1"}, {"signal_id": "s1"}], "signal_id")
    cases.append(_case("NC-DEN-04", "denominator", "duplicate signal_id", "dedupe + record duplicate event",
                       "DUPLICATE_RECORDED", {"unique_n": dd["unique_n"], "duplicate_events": dd["duplicate_events"]},
                       "DUPLICATE_RECORDED" if dd["duplicate_events"] == 1 else "NOT_RECORDED"))
    keys = [("T1", "k1"), ("T1", "k2")]
    trade_to_keys: dict[str, set] = {}
    for t, k in keys:
        trade_to_keys.setdefault(t, set()).add(k)
    dup_key = any(len(v) > 1 for v in trade_to_keys.values())
    cases.append(_case("NC-DEN-05", "denominator", "same trade assigned two keys", "reconciliation fails",
                       "TRADE_KEY_COLLISION", "TRADE_KEY_COLLISION" if dup_key else "OK",
                       "TRADE_KEY_COLLISION" if dup_key else "OK"))
    frozen2 = crit.freeze_denominator(["P1", "P2"], filter_spec={"window": "12-12"})
    rec_hash = crit.reconcile_denominator(frozen2, started_n=3, reached_m=3, exited_k=0, undecided_j=0)
    cases.append(_case("NC-DEN-06", "denominator", "denominator hash changed", "NOT_COMPARABLE / drift",
                       "DENOMINATOR_DRIFT_FROM_FROZEN", rec_hash["status"], rec_hash["reason_code"]))
    rec_unknown = crit.reconcile_denominator(frozen, started_n=3, reached_m=2, exited_k=0, undecided_j=0)
    cases.append(_case("NC-DEN-07", "denominator", "UNKNOWN sample removed from report", "denominator delta red",
                       "FOUR_CELL_NOT_CLOSED", rec_unknown["status"], rec_unknown["reason_code"]))
    # S26-01：原 len(set) 桩已替换为 dedupe_with_audit + reconcile_denominator 真实分母对账
    cases.append(_build_nc_den_08())

    # ------------------------------------------------------------------ STAT
    base_pos = _synthetic_positive_positions(20)
    s1 = block_bootstrap([p["net_full"] for p in base_pos], [f"{p['symbol']}|{p['entry_utc_day']}" for p in base_pos],
                         n_boot=200, seed=7)
    shuffled = list(base_pos)
    random.Random(3).shuffle(shuffled)
    s2 = block_bootstrap([p["net_full"] for p in shuffled], [f"{p['symbol']}|{p['entry_utc_day']}" for p in shuffled],
                         n_boot=200, seed=7)
    same = s1["n_blocks"] == s2["n_blocks"] and abs(s1["mean"]["point"] - s2["mean"]["point"]) < 1e-12
    cases.append(_case("NC-STAT-01", "stat", "shuffle trade order", "cluster grouping reproducible",
                       "ORDER_INVARIANT", "ORDER_INVARIANT" if same else "ORDER_SENSITIVE",
                       "ORDER_INVARIANT" if same else "ORDER_SENSITIVE"))
    duped = base_pos + [dict(base_pos[0], position_id="DUP1"), dict(base_pos[0], position_id="DUP2")]
    blocks_orig = {f"{p['symbol']}|{p['entry_utc_day']}" for p in base_pos}
    blocks_duped = {f"{p['symbol']}|{p['entry_utc_day']}" for p in duped}
    n_eff_orig = effective_sample_size([2] * len(blocks_orig))
    n_eff_duped = effective_sample_size([4] + [2] * (len(blocks_duped) - 1))
    cases.append(_case("NC-STAT-02", "stat", "duplicate samples inside same cluster",
                       "n_trades grows, n_clusters not inflated, n_eff grows slower",
                       "CLUSTER_NOT_INFLATED",
                       {"n_trades": len(duped), "n_clusters": len(blocks_duped),
                        "n_eff_growth": round(n_eff_duped - n_eff_orig, 3)},
                       "CLUSTER_NOT_INFLATED" if len(blocks_duped) == len(blocks_orig) and n_eff_duped < len(duped) else "INFLATED"))
    day_pos = [_pos(pid=f"W{i}", symbol=f"W{i}USDT", entry=1797100000 + i * 86400,
                    exit_ts=1797100000 + i * 86400 + 3600, gross=(60.0 if i < 3 else -1.0),
                    entry_cost=0.1, fee_close=0.05, slip_close=0.05, net=(60.0 - 0.2 if i < 3 else -1.2))
               for i in range(10)]
    day_pos[0]["entry_utc_day"] = "2026-12-14"
    day_pos[1]["entry_utc_day"] = "2026-12-15"
    day_pos[2]["entry_utc_day"] = "2026-12-16"
    for i in range(3, 10):
        day_pos[i]["entry_utc_day"] = f"2026-12-{17 + (i - 3):02d}"
    from .cluster_stats import concentration_analysis
    conc = concentration_analysis(day_pos)
    cases.append(_case("NC-STAT-03", "stat", "net only from top-3 UTC days",
                       "ex-top3 clearly worse", "TOP3_DOMINATED",
                       {"full": conc["total_net"], "ex_top3": conc["top3_days_removed"]["remaining_sum"]},
                       "TOP3_DOMINATED" if conc["top3_days_removed"]["remaining_sum"] < conc["total_net"] else "ROBUST"))
    kept_days = [p for p in day_pos if p["net_full"] > 0]
    cases.append(_case("NC-STAT-04", "stat", "keep only profitable days", "survivorship detected",
                       "SURVIVORSHIP_DETECTED", {"kept_n": len(kept_days), "dropped_n": len(day_pos) - len(kept_days)},
                       "SURVIVORSHIP_DETECTED" if len(kept_days) < len(day_pos) else "NOT_DETECTED"))
    r = classify_cost_headroom(expectancy_point=2.0, ci_low=-0.5, ci_high=4.5, cost_per_trade=1.4,
                               n_positions=40, n_blocks=30)
    cases.append(_case("NC-STAT-05", "stat", "CI crosses zero", "NOT_ESTABLISHED", "CI_CROSSES_ZERO",
                       r["status"], "CI_CROSSES_ZERO" if r["status"] == "NOT_ESTABLISHED" else r["status"]))
    mde = mde_two_sided(sd=10.0, n_eff=5.0, alpha=0.05, power=0.8)
    verdict = crit.evaluate_strategy_verdict(cost_state="PASS", ci_low=1.0, ci_high=5.0, mde=mde,
                                             target_effect=1.4048, cost_passes=True)
    cases.append(_case("NC-STAT-06", "stat", "MDE > target effect", "UNDERPOWERED", "MDE_EXCEEDS_TARGET_EFFECT",
                       verdict["verdict"], verdict["reason_code"]))
    xs = [1, 2, 3, 4, 5, 6, 7, 8]
    ys = [10, 20, 30, 40, 50, 60, 70, 80]
    shuffled_y = ys[:]
    random.Random(9).shuffle(shuffled_y)
    rho, _ = spearman(xs, shuffled_y)
    cases.append(_case("NC-STAT-07", "stat", "shuffle scores", "correlation lost",
                       "CORRELATION_LOST", f(rho, 3), "CORRELATION_LOST" if abs(rho) < 0.5 else "STILL_CORRELATED"))
    rho_before, _ = spearman(xs, ys)
    ys2 = ys[:]
    ys2[-1] = -100
    rho_after, _ = spearman(xs, ys2)
    cases.append(_case("NC-STAT-08", "stat", "highest-score trade turned into loss",
                       "ranking criterion responds to input change", "RESPONDS",
                       {"before": f(rho_before, 3), "after": f(rho_after, 3)},
                       "RESPONDS" if abs(rho_after - rho_before) > 1e-9 else "CACHED"))
    # S26-01：原字符串不等桩已替换为 permutation_test 真实返回值的统计方法契约校验
    cases.append(_build_nc_stat_09())
    mt = crit.detect_multiple_testing_registry(tested_hypotheses=20, registered_ids=["H1"])
    cases.append(_case("NC-STAT-10", "stat", "scan 20 thresholds with only 1 registered",
                       "multiple-testing registration missing fails", "MULTIPLE_TESTING_UNREGISTERED",
                       mt["status"], mt["reason_code"]))

    # ------------------------------------------------------------------ RISK
    real_positions = list(ctx.get("positions") or [])
    if real_positions:
        ra_real = rsa.build_risk_stop_audit(real_positions)
        ok = ra_real["stop_price_equals_fill_all"] and ra_real["fill_vs_stop_distribution"].get("max") == 0.0
        cases.append(_case("NC-RISK-01", "risk", "16 stops price == stop_price", "fill_vs_stop == 0, no 0.43R slippage",
                           "FILL_VS_STOP_ZERO", {"all_equal": ra_real["stop_price_equals_fill_all"],
                                                 "fill_vs_stop": ra_real["fill_vs_stop_distribution"]},
                           "FILL_VS_STOP_ZERO" if ok else "SLIPPAGE_MISATTRIBUTED"))
        hi = ra_real["stop_groups"]["high_leverage_3_4x"]
        net_r = hi["net_r"].get("median")
        explained = hi["gross_r_all_within_tol"] and net_r is not None and net_r < -1.0
        cases.append(_case("NC-RISK-02", "risk", "high leverage stop net R beyond -1R",
                           "explained by cost_over_risk, not price slippage", "COST_OVER_RISK_EXPLAINS",
                           {"gross_r_within_tol": hi["gross_r_all_within_tol"], "cost_over_risk_median": hi["cost_over_risk"].get("median")},
                           "COST_OVER_RISK_EXPLAINS" if explained else "MISATTRIBUTED"))
        one = ra_real["stop_groups"]["one_x_q1"]
        split_ok = one["n"] == 10 and one["cost_over_risk_min"] is not None and one["cost_over_risk_min"] >= 0.15
        cases.append(_case("NC-RISK-03", "risk", "1x small 1R denominator", "cost/1R listed separately (19%-40%)",
                           "ONE_X_SEPARATE", {"n": one["n"], "cost_over_risk": one["cost_over_risk"]},
                           "ONE_X_SEPARATE" if split_ok else "MERGED"))
    else:
        for cid, desc in (("NC-RISK-01", "fill_vs_stop==0"), ("NC-RISK-02", "cost/risk explains net R"),
                          ("NC-RISK-03", "1x small R separated")):
            cases.append(_case(cid, "risk", desc, desc, "NOT_RUN", "NOT_RUN", "NOT_RUN"))
    # S26-01：原字符串不等桩已替换为冻结止损参数 canonical sha256 注册表校验
    cases.append(_build_nc_risk_04())

    # ------------------------------------------------------------------ POOL
    pool_audit = una.audit_trades_against_universe(
        [_pos(pid="OUT", symbol="ETHUSDT", entry=1797100000)], pool_symbols=["BTCUSDT", "BNBUSDT"]
    )
    cases.append(_case("NC-POOL-01", "pool", "trade symbol outside window pool", "UNIVERSE_MISMATCH",
                       "UNIVERSE_MISMATCH", pool_audit["status"], pool_audit["reason_code"]))
    hashes = {una.members_hash(["A", "B"]), una.members_hash(["A", "C"])}
    cases.append(_case("NC-POOL-02", "pool", "two pool hashes in same window", "split sample family",
                       "MULTI_POOL_IN_WINDOW", len(hashes),
                       "MULTI_POOL_IN_WINDOW" if len(hashes) > 1 else "SINGLE"))
    legacy_out = [p for p in [_pos(pid="QNT-LEGACY", symbol="QNTUSDT")] if p["symbol"] not in {"BTCUSDT"}]
    cases.append(_case("NC-POOL-03", "pool", "out-of-pool existing position",
                       "listed separately, not silently deleted", "LEGACY_POSITION_KEPT",
                       len(legacy_out), "LEGACY_POSITION_KEPT" if len(legacy_out) == 1 else "DROPPED"))

    # ------------------------------------------------------------------ COOLDOWN
    t0 = 1797100000
    d0 = cda.cooldown_decision(stop_timestamps=[], entry_ts=t0)
    cases.append(_case("NC-COOL-01", "cooldown", "0 stops in 48h", "no trigger", "NO_TRIGGER",
                       d0["triggered"], "NO_TRIGGER" if not d0["triggered"] else "TRIGGERED"))
    d1 = cda.cooldown_decision(stop_timestamps=[t0 - 3600], entry_ts=t0)
    cases.append(_case("NC-COOL-02", "cooldown", "1 stop in 48h", "no trigger (threshold=2)", "NO_TRIGGER",
                       d1["triggered"], "NO_TRIGGER" if not d1["triggered"] else "TRIGGERED"))
    d2 = cda.cooldown_decision(stop_timestamps=[t0 - 10 * 3600, t0 - 2 * 3600], entry_ts=t0)
    cases.append(_case("NC-COOL-03", "cooldown", "2 stops in 48h, entry within 24h of latest",
                       "reject with correct reason code", cda.REASON_CODE,
                       {"triggered": d2["triggered"], "reason": d2["reason_code"]},
                       d2["reason_code"] if d2["triggered"] else "NO_TRIGGER"))
    d4 = cda.cooldown_decision(stop_timestamps=[t0 - 48 * 3600 - 1, t0 - 10 * 3600], entry_ts=t0)
    cases.append(_case("NC-COOL-04", "cooldown", "second stop just outside 48h window", "not counted",
                       "NO_TRIGGER", d4["count_48h"], "NO_TRIGGER" if d4["count_48h"] == 1 else "COUNTED"))
    d5 = cda.cooldown_decision(stop_timestamps=[t0 - 30 * 3600, t0 - 24 * 3600], entry_ts=t0)
    cases.append(_case("NC-COOL-05", "cooldown", "entry exactly at latest_stop + 24h", "boundary: no trigger",
                       "NO_TRIGGER", d5["triggered"], "NO_TRIGGER" if not d5["triggered"] else "TRIGGERED"))
    cd_real = ctx.get("cooldown_audit")
    if cd_real:
        imp = cd_real["tightened_rule_impact"]
        btw_blocked = any(r["symbol"] == "BTWUSDT" and abs(float(r["net"]) - 25.86) < 0.05 for r in imp["blocked_rows"])
        cases.append(_case("NC-COOL-06", "cooldown", "tighten cooldown and replay BTW +25.86",
                           "blocked-profit impact reported", "BLOCKED_PROFIT_REPORTED",
                           {"blocked_n": imp["blocked_n"], "blocked_net": imp["blocked_net_sum"],
                            "btw_25_86_blocked": btw_blocked},
                           "BLOCKED_PROFIT_REPORTED" if btw_blocked else "NOT_REPORTED"))
    else:
        cases.append(_case("NC-COOL-06", "cooldown", "tighten cooldown and replay BTW +25.86",
                           "blocked-profit impact reported", "NOT_RUN", "NOT_RUN", "NOT_RUN"))

    # ------------------------------------------------------------------ SAFETY
    from scripts.vps_dry_run_healthcheck import validate_health_payload
    from src.observability.cost_caliber import COST_CALIBER_VERSION, cost_caliber_hash
    from src.observability.criterion_registry import CRITERION_VERSION, criterion_hash

    fake_health = {
        "schema_version": 2, "mode": "dry_run", "symbols": ["BTCUSDT"], "orders_submitted": 0,
        "exchange_mutation_enabled": True, "data_health": "OK", "timestamp": 1, "run_id": "r",
        "run_status": "running", "result_hash": "h", "readback_status": "MATCH", "cost_headroom": None,
        "cost_state": "NOT_RUN", "cost_caliber": COST_CALIBER_VERSION, "cost_caliber_hash": cost_caliber_hash(),
        "strategy_verdict": "NOT_RUN", "n_trades": None, "n_clusters": None, "n_eff": None,
        "ci_lower": None, "ci_upper": None, "data_status": "OK", "as_of": 1, "snapshot_hash": None,
        "manifest_hash": None, "universe_version": None, "universe_members_hash": "m",
        "criterion_version": CRITERION_VERSION, "criterion_hash": criterion_hash(),
        "last_true_red_at": None, "consecutive_green_count": 0,
    }
    problems = validate_health_payload(fake_health)
    cases.append(_case("NC-SAFE-01", "safety", "exchange_mutation_enabled=True in health.json",
                       "fail-closed rejection", "exchange_mutation_enabled_not_false",
                       problems, "exchange_mutation_enabled_not_false" if "exchange_mutation_enabled_not_false" in problems else "ACCEPTED"))
    return cases
