"""§9 M18 判据治理 + 冻结分母先行签发 + 判据半衰期三层归因 + S26-01 重测报告（纯离线）。

纪律要点：
- ``m18_prereg.json`` 与 ``m18_denominator_manifest.json`` 在跑任何 M18 合成评估矩阵前先锁定落盘；
  若文件已存在，锁函数幂等返回已有内容，绝不覆盖旧文件（也不因后验模拟结果改锁参数）。
- 评估分母恒等于 manifest 的 ``expected_n = len(cases)``：漏跑 case 留在分母记 ``NOT_EVALUATED``；
  清单外 ``case_id`` 记入 ``unexpected_case_ids`` 而不计入分母。
- 五格闭集 ``criterion_result ∈ {PASS, FAIL, WEAK_NEGATIVE, NOT_EVALUATED, UNKNOWN}`` 与策略臂
  ``strategy_arm_status`` 严格分离：对负控门（``criterion_scope="NEGATIVE_CONTROL_GATE"``），抓到病灶时
  ``strategy_arm_status="FAIL_EXPECTED_NEGATIVE_CONTROL"``（策略臂绝不是 PASS），而门检查项 ``criterion_result="PASS"``。
"""
from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import random
import subprocess
import sys
from typing import Any, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.analysis.opt20261226.offline_studies_extra import window_positions
from scripts.analysis.opt20261220 import negative_controls as nc_mod
from scripts.analysis.opt20261226.offline_studies_extra import run_validator_governance
from scripts.analysis.opt20270101.baseline_reproduction import UTC, write_json_lf
from src.observability.criterion_registry import criterion_hash as production_criterion_hash, update_exercise_record

M18_PREREG_REL = "research/strategy_brainstorm_20270101/m18_prereg.json"
M18_MANIFEST_REL = "research/strategy_brainstorm_20270101/m18_denominator_manifest.json"
M18_REPORT_REL = "reports/research/20270101_m18_governance.json"
S2601_RETEST_REL = "reports/research/20270101_s2601_negative_controls_retest.json"
EXPECTED_CRIT_HASH = "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"
REPLACED_5_IDS = ["NC-COST-06", "NC-DATA-10", "NC-DEN-08", "NC-STAT-09", "NC-RISK-04"]
CRITERION_RESULT_ENUM = ("PASS", "FAIL", "WEAK_NEGATIVE", "NOT_EVALUATED", "UNKNOWN")


def canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _utc_now_iso() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- M18 锁文件（先锁后跑）


def lock_m18_prereg(path: str | Path) -> dict:
    """生成（或幂等读取已有）M18 预登记参数锁文件；已存在绝不覆盖。"""
    p = Path(path)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    body = {
        "locked_at_utc": _utc_now_iso(),
        "method": "M18",
        "formula": "delta_min = max(kappa * SE_null, q95_abs_delta_null, delta_floor)",
        "kappa": 2.0,
        "kappa_rationale": "双侧 alpha=0.05 正态临界值 z_0.975≈1.96 向上取整为 2.0（保守方向，防止宽松阈值放弱负控过关）。",
        "delta_floor": 2.0,
        "delta_floor_unit": "USDT/笔（net_pnl_full 净收益量纲）",
        "delta_floor_rationale": "单笔净收益差至少 2.0 USDT 才具最小经济区分意义，防止近零微小差值被当作强负控红。",
        "direction": 1,
        "direction_convention": "+1 表示预期观测 delta 正向偏离为零假设病灶方向；各用例 input_payload.direction 可指定 +1 或 -1 覆盖默认值。",
        "SE_null": 3.0,
        "SE_null_source": "跑前解析估计：sd_null=15.6 USDT/笔、有效独立簇 n_eff≈27 时 SE_null≈sd_null/sqrt(n_eff)=15.6/sqrt(27)≈3.00 USDT/笔；先以解析值锁定，锁文件落盘后才用 seed=20270101、n_sim=20000 零分布模拟复核（不回改锁定值）。",
        "q95_abs_delta_null": 5.88,
        "q95_abs_delta_null_source": "跑前解析正态近似：q95(|N(0, SE_null^2)|) = z_0.975 * SE_null = 1.959964*3.0 ≈ 5.88 USDT/笔（alpha=0.05 双侧）；锁后 n_sim=20000 蒙特卡洛仅作复核并列披露。",
        "null_distribution_spec": {
            "family": "Gaussian_null_abs_delta",
            "alpha": 0.05,
            "n_sim": 20000,
            "seed": 20270101,
            "locked_before_simulation": True,
            "order_contract": "1) 写 m18_prereg.json 与 m18_denominator_manifest.json；2) 校验文件落盘存在；3) 才用锁定 seed 运行零分布复核与 M18 评估序列。",
        },
        "n_sim_for_power_type1": {
            "n_sim_null_check": 20000,
            "synthetic_matrix_cases": 44,
            "seed_matrix": 20270101,
            "note": "M18 主判定是固定 delta_min 阈值的确定性判别；合成矩阵覆盖 PASS/WEAK_NEGATIVE/FAIL(NOT_EVALUATED/UNKNOWN) 五格，不以事后挑选阈值提升通过率。",
        },
        "delta_min_locked_value": 6.0,
    }
    body["prereg_canonical_sha256"] = canonical_sha256(body)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json_lf(p, body)
    return body


def _default_m18_case_definitions() -> list[dict]:
    """固定 seed=20270101 确定性构造 44 个合成用例定义（4 种 M18 结果 + UNKNOWN 输入无效 + NOT_EVALUATED）。"""
    rng = random.Random(20270101)
    cases: list[dict] = []

    def _add(cid: str, aid: str, direction: int, delta: Any, evaluated: bool, expected_result: str, expected_reason: str, kind_desc: str, extra_payload: dict | None = None) -> None:
        payload = {
            "direction": direction,
            "delta": delta,
            "evaluated": evaluated,
            "valid_input": expected_result != "UNKNOWN",
            "lesion_scenario": kind_desc,
        }
        if extra_payload:
            payload.update(extra_payload)
        cases.append({
            "case_id": cid,
            "assertion_id": aid,
            "expected_result": expected_result,
            "expected_failure_reason": expected_reason,
            "input_hash": canonical_sha256(payload),
            "input_payload": payload,
        })

    aid_nc = "m18.negative_control_gate.delta_min"
    for i in range(18):
        d = 1 if i % 2 == 0 else -1
        val = round(rng.uniform(7.5, 28.0), 4)
        _add(f"M18-S-{i + 1:02d}", aid_nc, d, d * val, True, "PASS", "FAIL_EXPECTED_NEGATIVE_CONTROL", f"strong lesion direction={d} magnitude={val}")
    for i in range(8):
        d = 1 if i % 2 == 0 else -1
        val = round(rng.uniform(0.5, 5.4), 4)
        _add(f"M18-W-{i + 1:02d}", aid_nc, d, d * val, True, "WEAK_NEGATIVE", "WEAK_NEGATIVE_BELOW_DELTA_MIN", f"weak lesion same direction but below delta_min={val}")
    for i in range(8):
        d = 1 if i % 2 == 0 else -1
        val = 0.0 if i < 2 else round(rng.uniform(2.0, 15.0), 4)
        delta = 0.0 if i < 2 else -d * val
        _add(f"M18-M-{i + 1:02d}", aid_nc, d, delta, True, "FAIL", "MISS", f"wrong direction or zero delta ({delta}) MISS")
    for i in range(5):
        d = 1 if i % 2 == 0 else -1
        _add(f"M18-NE-{i + 1:02d}", aid_nc, d, None, False, "NOT_EVALUATED", "LESION_INJECTED_SIGNAL_NOT_TRIGGERED", "病灶已注入但触发样本未出现/信号未触发，必须留 expected_n 分母记 NOT_EVALUATED", {"not_evaluated_reason": "LESION_INJECTED_SIGNAL_NOT_TRIGGERED"})
    for i in range(5):
        d = 1 if i % 2 == 0 else -1
        _add(f"M18-U-{i + 1:02d}", aid_nc, d, "NON_NUMERIC_DELTA_SENTINEL", False, "UNKNOWN", "INVALID_INPUT_TYPE_OR_DOMAIN", "评估输入 delta 非数值/域非法，判据输出 UNKNOWN 且 sub_status 记原因码")
    return cases


def lock_m18_denominator_manifest(path: str | Path, cases: Sequence[Mapping[str, Any]] | None = None) -> dict:
    """在评估执行前独立先行签发冻结分母清单；已存在则幂等读取，绝不覆盖。"""
    p = Path(path)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    case_list = [dict(c) for c in cases] if cases is not None else _default_m18_case_definitions()
    doc = {
        "manifest_version": "m18-frozen-denominator-v1-20270101",
        "locked_at_utc": _utc_now_iso(),
        "expected_n": len(case_list),
        "denominator_rule": "评估器只接受本 manifest 的 case_id 集合作为分母；漏跑 case 保留在分母记 NOT_EVALUATED；清单外 case_id 记 unexpected_case_ids 且不计入分母。",
        "hash_formula": "sha256(json.dumps(cases, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8'))",
        "input_hash_formula": "对每个 case.input_payload 做同样 canonical compact JSON sha256，写入 input_hash",
        "cases_canonical_sha256": canonical_sha256(case_list),
        "cases": case_list,
    }
    p.parent.mkdir(parents=True, exist_ok=True)
    write_json_lf(p, doc)
    return doc


# ---------------------------------------------------------------- M18 判定与五格汇总


def _is_valid_m18_direction(value: Any) -> bool:
    """预登记约定方向仅为数值 ±1（排除 bool、字符串、0、NaN/inf 及非 ±1 方向）。"""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) in (-1.0, 1.0)
    )


def evaluate_m18_case(case: Mapping[str, Any], locked_prereg: Mapping[str, Any], null_params: Mapping[str, Any] | None = None) -> dict:
    """对单用例执行 M18 判定并同时输出四分类 m18_status 与 §9.2 五格 criterion_result。

    输入域约束（非法输入不抛异常，统一 ``criterion_result="UNKNOWN"``、
    ``sub_status="INVALID_INPUT_TYPE_OR_DOMAIN"``，``m18_status`` 映射至 UNKNOWN 对应的 ``NOT_EVALUATED`` 非通过格）：
    - ``direction`` 必须是有限非 bool 数值且按预登记约定 ``direction ∈ {-1, +1}``；
    - ``kappa`` / ``SE_null`` / ``q95_abs_delta_null`` / ``delta_floor`` 均须有限，计算出的 ``delta_min`` 须有限；
    - ``delta`` 若非 ``None`` 则必须是有限非 bool 数值（NaN/inf 判 INVALID_INPUT_TYPE_OR_DOMAIN 而非 MISS/FAIL）。
    """
    np_ = dict(null_params or {})
    try:
        kappa = float(locked_prereg["kappa"])
        se_null = float(np_.get("SE_null", locked_prereg["SE_null"]))
        q95_null = float(np_.get("q95_abs_delta_null", locked_prereg["q95_abs_delta_null"]))
        delta_floor = float(locked_prereg["delta_floor"])
    except (TypeError, ValueError, KeyError):
        kappa = se_null = q95_null = delta_floor = float("nan")
    delta_min_raw = max(kappa * se_null, q95_null, delta_floor)
    delta_min_valid = (
        all(math.isfinite(v) for v in (kappa, se_null, q95_null, delta_floor))
        and math.isfinite(delta_min_raw)
    )
    delta_min = delta_min_raw if delta_min_valid else None

    payload = case.get("input_payload") if isinstance(case.get("input_payload"), Mapping) else {}
    direction = case.get("direction", payload.get("direction", locked_prereg.get("direction", 1)))
    delta = case.get("delta", payload.get("delta"))
    evaluated = case.get("evaluated", payload.get("evaluated", True))
    valid_flag = case.get("valid_input", payload.get("valid_input", True))
    not_eval_reason = case.get("not_evaluated_reason") or payload.get("not_evaluated_reason") or "OBSERVATION_NOT_EVALUATED_OR_DELTA_MISSING"

    direction_valid = _is_valid_m18_direction(direction)
    delta_is_num = isinstance(delta, (int, float)) and not isinstance(delta, bool) and math.isfinite(float(delta))
    input_invalid = (valid_flag is False) or (not direction_valid) or (not delta_min_valid) or (delta is not None and not delta_is_num)

    m18_status = ""
    criterion_result = ""
    sub_status = None
    neg_red_passed = False
    strategy_arm_status = ""

    if input_invalid:
        m18_status = "NOT_EVALUATED"
        criterion_result = "UNKNOWN"
        sub_status = "INVALID_INPUT_TYPE_OR_DOMAIN"
        strategy_arm_status = "NOT_EVALUATED"
    elif delta is None or evaluated is False:
        m18_status = "NOT_EVALUATED"
        criterion_result = "NOT_EVALUATED"
        sub_status = not_eval_reason
        strategy_arm_status = "NOT_EVALUATED"
    else:
        direction_f = float(direction)
        delta_f = float(delta)
        if direction_f * delta_f > 0 and abs(delta_f) >= delta_min:
            m18_status = "FAIL_EXPECTED_NEGATIVE_CONTROL"
            criterion_result = "PASS"
            neg_red_passed = True
            strategy_arm_status = "FAIL_EXPECTED_NEGATIVE_CONTROL"
        elif direction_f * delta_f > 0:
            m18_status = "WEAK_NEGATIVE"
            criterion_result = "WEAK_NEGATIVE"
            sub_status = "WEAK_NEGATIVE_BELOW_DELTA_MIN"
            neg_red_passed = False
            strategy_arm_status = "WEAK_NEGATIVE"
        else:
            m18_status = "MISS"
            criterion_result = "FAIL"
            sub_status = "MISS"
            neg_red_passed = False
            strategy_arm_status = "MISS"

    direction_out = str(direction) if (isinstance(direction, float) and not math.isfinite(direction)) else direction
    comp_k_se = kappa * se_null
    out = {
        "case_id": case.get("case_id"),
        "assertion_id": case.get("assertion_id"),
        "direction": direction_out,
        "delta": delta if (delta is None or delta_is_num) else str(delta),
        "delta_min": delta_min,
        "components": {
            "kappa_times_SE_null": comp_k_se if math.isfinite(comp_k_se) else None,
            "q95_abs_delta_null": q95_null if math.isfinite(q95_null) else None,
            "delta_floor": delta_floor if math.isfinite(delta_floor) else None,
        },
        "m18_status": m18_status,
        "criterion_result": criterion_result,
        "criterion_scope": "NEGATIVE_CONTROL_GATE",
        "sub_status": sub_status,
        "strategy_arm_status": strategy_arm_status,
        "negative_control_red_passed": neg_red_passed,
        "criterion_hash": production_criterion_hash(),
        "scope_separation_note": "criterion_result=PASS 仅表示 NEGATIVE_CONTROL_GATE 判据门抓到了预期病灶；strategy_arm_status=FAIL_EXPECTED_NEGATIVE_CONTROL 表示策略臂本身失效，策略绝不是 PASS。",
    }
    if "expected_result" in case:
        out["expected_result"] = case.get("expected_result")
        out["expected_failure_reason"] = case.get("expected_failure_reason")
        out["expectation_matched"] = (criterion_result == case.get("expected_result") and (sub_status or m18_status) == case.get("expected_failure_reason") or (case.get("expected_failure_reason") == "FAIL_EXPECTED_NEGATIVE_CONTROL" and m18_status == "FAIL_EXPECTED_NEGATIVE_CONTROL"))
    return out


def summarize_criterion_results(results: Sequence[Mapping[str, Any]], expected_n: int) -> dict:
    """五格闭集互斥完备计数；分母恒 expected_n，pass_rate = pass_n / expected_n（0 时分母返回 None）。"""
    exp = int(expected_n)
    items = [r for r in list(results)[:exp]]
    pass_n = fail_n = weak_negative_n = not_evaluated_n = unknown_n = 0
    for r in items:
        cr = r.get("criterion_result") if isinstance(r, Mapping) else "UNKNOWN"
        if cr == "PASS":
            pass_n += 1
        elif cr == "FAIL":
            fail_n += 1
        elif cr == "WEAK_NEGATIVE":
            weak_negative_n += 1
        elif cr == "NOT_EVALUATED":
            not_evaluated_n += 1
        else:
            unknown_n += 1
    # 若调用方少传 results 而 expected_n 固定，差额仍归入 not_evaluated_n 保证完备闭合。
    overflow_excluded = max(0, len(list(results)) - exp)
    if len(items) < exp:
        not_evaluated_n += (exp - len(items))
    evaluated_n = pass_n + fail_n + weak_negative_n + unknown_n
    assert exp == pass_n + fail_n + weak_negative_n + not_evaluated_n + unknown_n
    assert evaluated_n + not_evaluated_n == exp
    return {
        "expected_n": exp,
        "evaluated_n": evaluated_n,
        "pass_n": pass_n,
        "fail_n": fail_n,
        "weak_negative_n": weak_negative_n,
        "not_evaluated_n": not_evaluated_n,
        "unknown_n": unknown_n,
        "pass_rate": (pass_n / exp) if exp > 0 else None,
        "pass_rate_denominator": "expected_n",
        "closure_formula": "expected_n == pass_n + fail_n + weak_negative_n + not_evaluated_n + unknown_n；evaluated_n = pass_n + fail_n + weak_negative_n + unknown_n，故 evaluated_n + not_evaluated_n == expected_n",
        "overflow_results_excluded_n": overflow_excluded,
    }


def evaluate_m18_manifest(
    manifest: Mapping[str, Any],
    observed_cases: Sequence[Mapping[str, Any]],
    locked_prereg: Mapping[str, Any],
    null_params: Mapping[str, Any] | None = None,
) -> dict:
    """只以 manifest 的 case_id 集合为分母评估；漏跑记 NOT_EVALUATED，清单外记 unexpected_case_ids。"""
    manifest_ids = [str(c["case_id"]) for c in manifest["cases"]]
    manifest_id_set = set(manifest_ids)
    expected_n = len(manifest_ids)

    # 观察输入若本身已是评估结果（含 m18_status 与 criterion_result）直接采用；否则现场评估。
    obs_map: dict[str, dict] = {}
    for item in observed_cases:
        cid = str(item.get("case_id"))
        if "m18_status" in item and "criterion_result" in item:
            obs_map[cid] = dict(item)
        else:
            obs_map[cid] = evaluate_m18_case(item, locked_prereg, null_params)

    results = []
    for cdef in manifest["cases"]:
        cid = str(cdef["case_id"])
        if cid in obs_map:
            r = dict(obs_map[cid])
            r["run_status"] = "EVALUATED_IN_RUN"
        else:
            r = evaluate_m18_case({
                "case_id": cid,
                "assertion_id": cdef.get("assertion_id"),
                "delta": None,
                "evaluated": False,
                "direction": (cdef.get("input_payload") or {}).get("direction", locked_prereg.get("direction", 1)),
                "not_evaluated_reason": "OMITTED_FROM_RUN_RETAINED_IN_FROZEN_DENOMINATOR",
            }, locked_prereg, null_params)
            r["run_status"] = "MISSING_FROM_RUN_DEFAULTED_NOT_EVALUATED"
        r["in_manifest_denominator"] = True
        results.append(r)

    unexpected = sorted(cid for cid in obs_map if cid not in manifest_id_set)
    summary = summarize_criterion_results(results, expected_n)
    return {
        "expected_n": expected_n,
        "results": results,
        "summary": summary,
        "unexpected_case_ids": unexpected,
        "unexpected_cases_included_in_denominator": False,
        "manifest_cases_canonical_sha256_verified": canonical_sha256(list(manifest["cases"])) == manifest.get("cases_canonical_sha256"),
    }


# ---------------------------------------------------------------- 判据半衰期与三层失败归因


def classify_failure_layer(kind_or_exception: Any) -> str:
    """三层失败归因：TRANSPORT / PARSE / BUSINESS_RULE；其余 UNKNOWN（普通 ValueError 不滥归 PARSE）。"""
    import json as _json
    import subprocess as _sp

    transport_types = (ImportError, TimeoutError, _sp.TimeoutExpired, ConnectionError)
    parse_types = (_json.JSONDecodeError, UnicodeDecodeError)

    if isinstance(kind_or_exception, str):
        s = kind_or_exception.strip()
        if s in ("BUSINESS_ASSERTION_RED", "BUSINESS_ASSERTION", "BUSINESS_RULE"):
            return "BUSINESS_RULE"
        if s in ("IMPORT_ERROR", "TIMEOUT", "TRANSPORT", "DEPENDENCY_ERROR"):
            return "TRANSPORT"
        if s in ("PARSE_ERROR", "JSON_DECODE_ERROR", "PARSE"):
            return "PARSE"
        return "UNKNOWN"

    exc_cls = kind_or_exception if (isinstance(kind_or_exception, type) and issubclass(kind_or_exception, BaseException)) else type(kind_or_exception)
    if not issubclass(exc_cls, BaseException):
        return "UNKNOWN"
    if issubclass(exc_cls, transport_types):
        return "TRANSPORT"
    if issubclass(exc_cls, parse_types):
        return "PARSE"
    if issubclass(exc_cls, AssertionError):
        return "BUSINESS_RULE"
    return "UNKNOWN"


def update_criterion_health(
    record: dict,
    outcome: dict,
    *,
    now_ts: int,
    half_life_seconds: int,
    max_consecutive_green_rounds: int,
    current_round_nc_valid: bool,
) -> dict:
    """包装生产 update_exercise_record：业务红刷新 last_true_red_at；传输/解析/超时绝不刷新。"""
    rec = dict(record or {})
    okind = str(outcome.get("outcome_kind") or "")
    has_trigger_sample = bool(outcome.get("has_trigger_sample", True))
    prev_last_red = rec.get("last_true_red_at")
    prev_last_red_reason = rec.get("last_true_red_reason")
    prev_green_rounds = int(rec.get("consecutive_green_rounds", rec.get("consecutive_green_count", 0)) or 0)

    prod_map = {
        "BUSINESS_ASSERTION_RED": "BUSINESS_ASSERTION_RED",
        "IMPORT_ERROR": "IMPORT_ERROR",
        "TIMEOUT": "TIMEOUT",
        "PARSE_ERROR": "DEPENDENCY_ERROR",  # 生产枚举的依赖/环境错误出口，同样不刷 last_true_red_at
        "JSON_DECODE_ERROR": "DEPENDENCY_ERROR",
        "GREEN": "GREEN",
        "GREEN_NO_TRIGGER_SAMPLE": "GREEN_NO_TRIGGER_SAMPLE",
    }
    prod_kind = prod_map.get(okind, "HOST_ERROR")
    out = update_exercise_record(rec, prod_kind, now_ts=int(now_ts), has_trigger_sample=has_trigger_sample)

    if okind != "BUSINESS_ASSERTION_RED":
        out["last_true_red_at"] = prev_last_red
        if prev_last_red_reason is not None:
            out["last_true_red_reason"] = prev_last_red_reason
        elif "last_true_red_reason" in out and prev_last_red is None:
            out.pop("last_true_red_reason", None)
    out["last_exercise_outcome"] = okind

    # 有效业务负控红且触发样本有效且本轮负控有效，才更新 last_valid_negative_control_at
    last_valid_nc = rec.get("last_valid_negative_control_at")
    if okind == "BUSINESS_ASSERTION_RED" and has_trigger_sample and current_round_nc_valid is True:
        last_valid_nc = int(now_ts)
    out["last_valid_negative_control_at"] = last_valid_nc

    # 连续绿灯轮数：仅业务正控通过且无传输/解析异常且负控有效时递增；非业务红灯/传输/解析异常清 0。
    if okind == "GREEN" and outcome.get("positive_control_ok", True) is True and current_round_nc_valid is True:
        consec_green = prev_green_rounds + 1
    else:
        consec_green = 0
    out["consecutive_green_rounds"] = consec_green
    out["consecutive_green_count"] = consec_green

    layer_by_kind = {
        "BUSINESS_ASSERTION_RED": "BUSINESS_RULE",
        "IMPORT_ERROR": "TRANSPORT",
        "TIMEOUT": "TRANSPORT",
        "PARSE_ERROR": "PARSE",
        "JSON_DECODE_ERROR": "PARSE",
        "GREEN": "BUSINESS_RULE",
    }
    out["last_failure_layer"] = layer_by_kind.get(okind, "UNKNOWN")
    out["half_life_seconds"] = int(half_life_seconds)
    out["max_consecutive_green_rounds"] = int(max_consecutive_green_rounds)
    return out


def assess_half_life(record: dict, *, now_ts: int, half_life_seconds: int, max_consecutive_green_rounds: int) -> dict:
    last_red = record.get("last_true_red_at")
    green_rounds = int(record.get("consecutive_green_rounds", record.get("consecutive_green_count", 0)) or 0)
    base = {
        "now_ts": int(now_ts),
        "last_true_red_at": last_red,
        "last_valid_negative_control_at": record.get("last_valid_negative_control_at"),
        "consecutive_green_rounds": green_rounds,
        "half_life_seconds": int(half_life_seconds),
        "max_consecutive_green_rounds": int(max_consecutive_green_rounds),
    }
    if last_red is None:
        return {**base, "status": "NO_TRUE_RED_EVER", "forced_negative_control_required": True, "reason_code": "NO_TRUE_RED_EVER"}
    age_red = int(now_ts) - int(last_red)
    last_nc = record.get("last_valid_negative_control_at")
    age_nc = (int(now_ts) - int(last_nc)) if last_nc is not None else (int(half_life_seconds) + 1)
    reasons = []
    if age_red > half_life_seconds:
        reasons.append("TIME_SINCE_LAST_TRUE_RED_EXCEEDS_HALF_LIFE")
    if age_nc > half_life_seconds:
        reasons.append("TIME_SINCE_LAST_VALID_NC_EXCEEDS_HALF_LIFE")
    if green_rounds >= max_consecutive_green_rounds:
        reasons.append("CONSECUTIVE_GREEN_ROUNDS_REACHED_LIMIT")
    if reasons:
        return {**base, "status": "FORCE_NEGATIVE_CONTROL_RERUN", "forced_negative_control_required": True, "reason_code": reasons[0], "trigger_reasons": reasons, "age_since_last_true_red_s": age_red, "age_since_last_valid_nc_s": age_nc}
    return {**base, "status": "WITHIN_HALF_LIFE", "forced_negative_control_required": False, "reason_code": "WITHIN_HALF_LIFE", "age_since_last_true_red_s": age_red, "age_since_last_valid_nc_s": age_nc}


def _run_half_life_demo() -> dict:
    kw = dict(half_life_seconds=10000, max_consecutive_green_rounds=5)
    rec = {"last_true_red_at": 1000, "last_true_red_reason": "BUSINESS_ASSERTION_RED", "consecutive_green_rounds": 4}
    timeline = []
    seq = [
        ("IMPORT_ERROR", 3000, False),
        ("TIMEOUT", 4000, False),
        ("JSON_DECODE_ERROR", 4500, False),
        ("GREEN", 4700, True),
        ("BUSINESS_ASSERTION_RED", 5000, True),
        ("GREEN", 5100, True),
        ("GREEN", 5200, True),
        ("GREEN", 5300, True),
    ]
    for okind, ts, nc_valid in seq:
        rec = update_criterion_health(rec, {"outcome_kind": okind, "positive_control_ok": True}, now_ts=ts, current_round_nc_valid=nc_valid, **kw)
        timeline.append({"outcome_kind": okind, "now_ts": ts, "last_true_red_at": rec["last_true_red_at"], "last_valid_negative_control_at": rec["last_valid_negative_control_at"], "consecutive_green_rounds": rec["consecutive_green_rounds"], "status": rec["status"]})

    prod_rec = {"last_true_red_at": 1000}
    prod_checks = []
    for okind, ts in (("IMPORT_ERROR", 3000), ("TIMEOUT", 4000), ("DEPENDENCY_ERROR", 4500)):
        prod_rec = update_exercise_record(prod_rec, okind, now_ts=ts)
        prod_checks.append({"prod_outcome_kind": okind, "now_ts": ts, "prod_last_true_red_at": prod_rec["last_true_red_at"]})

    return {
        "demo_initial_last_true_red_at": 1000,
        "timeline": timeline,
        "production_update_exercise_record_cross_check": prod_checks,
        "prod_cross_check_all_transport_dep_errors_keep_1000": all(p["prod_last_true_red_at"] == 1000 for p in prod_checks),
        "assessments": {
            "no_true_red_ever": assess_half_life({"last_true_red_at": None}, now_ts=5300, **kw),
            "within_half_life_after_red_and_3_greens": assess_half_life(rec, now_ts=5350, **kw),
            "force_after_max_consecutive_green_rounds": assess_half_life(rec, now_ts=5350, half_life_seconds=10000, max_consecutive_green_rounds=3),
            "force_after_time_half_life_exceeded": assess_half_life(rec, now_ts=5000 + 10001, **kw),
        },
        "layer_classification_examples": {
            "ImportError": classify_failure_layer(ImportError("x")),
            "TimeoutError": classify_failure_layer(TimeoutError("x")),
            "TimeoutExpired": classify_failure_layer(subprocess.TimeoutExpired(["cmd"], 1)),
            "ConnectionError": classify_failure_layer(ConnectionError("x")),
            "json.JSONDecodeError": classify_failure_layer(json.JSONDecodeError("m", "{}", 0)),
            "plain_ValueError_not_parse": classify_failure_layer(ValueError("plain")),
            "BUSINESS_ASSERTION_RED": classify_failure_layer("BUSINESS_ASSERTION_RED"),
            "RuntimeError": classify_failure_layer(RuntimeError("x")),
        },
    }


# ---------------------------------------------------------------- S26-01 AST / 零 diff / 重测报告


def check_negative_controls_not_imported_by_production(root: str | Path = _REPO_ROOT) -> bool:
    root = Path(root)
    targets = [root / "scripts/run_live_dry_run.py", root / "scripts/vps_dry_run_healthcheck.py"] + sorted((root / "src").rglob("*.py"))
    for p in targets:
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for nm in names:
                if nm == "negative_controls" or nm.endswith(".negative_controls") or "opt20261220.negative_controls" in nm:
                    return False
    return True


def _check_12_26_receipt_preserved(root: Path) -> dict:
    closure_dir = root / "reports/strategy_optimization/20261226T074244Z-closure"
    rjson = closure_dir / "receipt_20261226.json"
    rside = closure_dir / "receipt_20261226.sha256"
    sha_now = hashlib.sha256(rjson.read_bytes()).hexdigest() if rjson.exists() else None
    sha_expected = rside.read_text(encoding="utf-8").split()[0].strip() if rside.exists() else None
    git_hist = subprocess.run(
        ["git", "status", "--porcelain", "--", "logs/", "reports/strategy_optimization/", "reports/analysis/", "docs/analysis/"],
        cwd=str(root), capture_output=True, text=True, check=True,
    ).stdout
    tracked_modified = [ln for ln in git_hist.splitlines() if ln and not ln.startswith("??")]
    return {
        "receipt_path": "reports/strategy_optimization/20261226T074244Z-closure/receipt_20261226.json",
        "receipt_sha256_actual": sha_now,
        "receipt_sha256_sidecar_expected": sha_expected,
        "receipt_bytes_match_its_own_sha256_sidecar": bool(sha_now and sha_now == sha_expected),
        "historical_tracked_files_modified_count": len(tracked_modified),
        "historical_20261226_receipt_preserved": bool(sha_now and sha_now == sha_expected and not tracked_modified),
    }


def build_s2601_retest_report(root: str | Path = _REPO_ROOT) -> dict:
    root = Path(root)
    positions, _ = window_positions()
    legacy_cases = nc_mod.run_all_negative_controls({"positions": positions})
    gov = run_validator_governance()
    sba = gov["legacy_negative_controls_replay"]["strict_business_audit"]

    cases_n = len(legacy_cases)
    business_red_n = sum(1 for c in legacy_cases if c.get("observed_red") is True and (c.get("failure_kind") or "BUSINESS_ASSERTION") == "BUSINESS_ASSERTION")
    literal_stub_ids = [c["id"] for c in legacy_cases if (c.get("failure_kind") or "") == "LITERAL_COMPARISON_STUB"]
    assertion_matched_n = sum(1 for c in legacy_cases if c.get("assertion_matched") is True)
    non_biz_ids = [c["id"] for c in legacy_cases if (c.get("failure_kind") or "BUSINESS_ASSERTION") != "BUSINESS_ASSERTION"]
    by_id = {c["id"]: c for c in legacy_cases}

    src_diff = subprocess.run(["git", "diff", "5aa9a8f", "--", "src/"], cwd=str(root), capture_output=True, text=True, check=True).stdout
    ast_ok = check_negative_controls_not_imported_by_production(root)
    receipt_check = _check_12_26_receipt_preserved(root)
    crit_hash_now = production_criterion_hash()

    pos5 = {cid: bool(by_id[cid].get("positive_control_not_red") is True) for cid in REPLACED_5_IDS}
    replaced_detail = []
    for cid in REPLACED_5_IDS:
        c = by_id[cid]
        replaced_detail.append({
            "id": c["id"],
            "category": c["category"],
            "assertion_id": c.get("assertion_id"),
            "expected_failure_reason": c.get("expected_failure_reason"),
            "actual_reason": c.get("actual_reason"),
            "related_criterion_id": c.get("related_criterion_id"),
            "criterion_id": c.get("criterion_id"),
            "criterion_mapping_note": c.get("criterion_mapping_note"),
            "positive_control_not_red": bool(c.get("positive_control_not_red") is True),
            "failure_kind": c.get("failure_kind"),
            "observed_red": bool(c.get("observed_red")),
            "assertion_matched": bool(c.get("assertion_matched")),
            "business_function_called": c.get("business_function_called"),
        })

    doc = {
        "artifact_id": "20270101_s2601_negative_controls_retest",
        "retested_at_utc": _utc_now_iso(),
        "cases_n": cases_n,
        "business_assertion_red_n": business_red_n,
        "business_assertion_red_n_from_run_validator_governance_strict_audit": sba["business_assertion_red_n"],
        "literal_stub_n": len(literal_stub_ids),
        "LITERAL_COMPARISON_STUB_n": len(literal_stub_ids),
        "assertion_matched_n": assertion_matched_n,
        "non_business_failure_kind_n": len(non_biz_ids),
        "non_business_failure_kind_ids": non_biz_ids,
        "untriggered_negative_ids": sba["untriggered_negative_ids"],
        "positive_controls": {
            "positive_total": sba["positive_total"],
            "positive_passed": sba["positive_passed"],
            "source": "run_validator_governance() -> strict_audit positive_total=20, positive_passed=20",
            "replaced_five_positive_control_not_red": pos5,
            "replaced_five_all_not_red": all(pos5.values()),
        },
        "criterion_hash": crit_hash_now,
        "expected_criterion_hash": EXPECTED_CRIT_HASH,
        "criterion_hash_unchanged": crit_hash_now == EXPECTED_CRIT_HASH,
        "protected_src_zero_diff": (src_diff == ""),
        "src_diff_base_commit": "5aa9a8fb80bee2ce5f198556411ce7f5de6802db",
        "ast_not_imported_by_production_runtime": ast_ok,
        "historical_20261226_receipt_preserved": receipt_check["historical_20261226_receipt_preserved"],
        "historical_20261226_receipt_verification": receipt_check,
        "historical_20261226_literal_stub_ids": list(REPLACED_5_IDS),
        "historical_20261226_note": "2026-12-26 已发布回执 receipt_20261226.json 字节与其 .sha256 sidecar 完全一致、原封未动；旧 5 桩 ID 仅作历史追溯参考字段保留，绝不拿本次新重测结果覆盖旧回执。",
        "run_all_negative_controls_governance_error_count": sum(1 for c in legacy_cases if c.get("governance_error") is True),
        "overall_governance_checks_pass": gov["overall_governance_checks_pass"],
        "replaced_cases": replaced_detail,
    }
    write_json_lf(root / S2601_RETEST_REL, doc)
    return doc


# ---------------------------------------------------------------- 汇总报告构建（先锁后跑）


def build_m18_governance_report(root: str | Path = _REPO_ROOT) -> dict:
    root = Path(root)
    prereg_p = root / M18_PREREG_REL
    manifest_p = root / M18_MANIFEST_REL
    prereg = lock_m18_prereg(prereg_p)
    manifest = lock_m18_denominator_manifest(manifest_p)

    # 顺序核验：prereg 与 manifest 文件均已落盘存在后，才允许生成零分布与评估序列
    locked_files_exist = prereg_p.exists() and manifest_p.exists()
    assert locked_files_exist

    # 锁后零分布蒙特卡洛复核（seed/n_sim 来自锁定 prereg，不回改锁定参数）
    nspec = prereg["null_distribution_spec"]
    rng_null = random.Random(int(nspec["seed"]))
    draws = [rng_null.gauss(0.0, float(prereg["SE_null"])) for _ in range(int(nspec["n_sim"]))]
    abs_sorted = sorted(abs(x) for x in draws)
    q95_mc = abs_sorted[int(0.95 * (len(abs_sorted) - 1))]
    mean_mc = sum(draws) / len(draws)
    se_mc = math.sqrt(sum((x - mean_mc) ** 2 for x in draws) / (len(draws) - 1))
    null_mc_review = {
        "seed": nspec["seed"],
        "n_sim": nspec["n_sim"],
        "alpha": nspec["alpha"],
        "locked_SE_null": prereg["SE_null"],
        "locked_q95_abs_delta_null": prereg["q95_abs_delta_null"],
        "mc_mean_near_zero": round(mean_mc, 4),
        "mc_sample_sd": round(se_mc, 4),
        "mc_q95_abs_delta": round(q95_mc, 4),
        "locked_values_unchanged_after_mc": True,
    }

    observed_inputs = []
    for c in manifest["cases"]:
        item = dict(c["input_payload"])
        item["case_id"] = c["case_id"]
        item["assertion_id"] = c["assertion_id"]
        item["expected_result"] = c["expected_result"]
        item["expected_failure_reason"] = c["expected_failure_reason"]
        observed_inputs.append(item)

    m18_eval = evaluate_m18_manifest(manifest, observed_inputs, prereg)

    # 分母治理自验（另跑独立演示对象，不污染主矩阵）
    man_omit_demo = evaluate_m18_manifest(manifest, observed_inputs[2:], prereg)
    extra_obs = list(observed_inputs) + [{"case_id": "OUTSIDE_MANIFEST_EXTRA_1", "direction": 1, "delta": 99.0}]
    extra_demo = evaluate_m18_manifest(manifest, extra_obs, prereg)

    half_life_demo = _run_half_life_demo()

    doc = {
        "artifact_id": "20270101_m18_governance",
        "offline_experiment_only": True,
        "strategy_verdict": "NO_GO",
        "prereg_locked_before_simulation": locked_files_exist,
        "prereg_lock": {
            "path": M18_PREREG_REL,
            "locked_at_utc": prereg["locked_at_utc"],
            "prereg_canonical_sha256": prereg["prereg_canonical_sha256"],
            "file_sha256": hashlib.sha256(prereg_p.read_bytes()).hexdigest(),
            "kappa": prereg["kappa"],
            "delta_floor": prereg["delta_floor"],
            "SE_null": prereg["SE_null"],
            "q95_abs_delta_null": prereg["q95_abs_delta_null"],
            "delta_min": max(prereg["kappa"] * prereg["SE_null"], prereg["q95_abs_delta_null"], prereg["delta_floor"]),
        },
        "denominator_manifest_lock": {
            "path": M18_MANIFEST_REL,
            "locked_at_utc": manifest["locked_at_utc"],
            "expected_n": manifest["expected_n"],
            "cases_canonical_sha256": manifest["cases_canonical_sha256"],
            "file_sha256": hashlib.sha256(manifest_p.read_bytes()).hexdigest(),
        },
        "null_distribution_post_lock_review": null_mc_review,
        "five_grid_mapping_table": [
            {"m18_status": "FAIL_EXPECTED_NEGATIVE_CONTROL", "strategy_arm_status": "FAIL_EXPECTED_NEGATIVE_CONTROL", "criterion_result": "PASS", "criterion_scope": "NEGATIVE_CONTROL_GATE", "negative_control_red_passed": True, "meaning": "策略臂在负控下按预期失效；负控判据门成功抓错（策略本身绝不是 PASS）"},
            {"m18_status": "WEAK_NEGATIVE", "strategy_arm_status": "WEAK_NEGATIVE", "criterion_result": "WEAK_NEGATIVE", "negative_control_red_passed": False, "meaning": "方向一致但 abs(delta)<delta_min，负控红不够强"},
            {"m18_status": "MISS", "strategy_arm_status": "MISS", "criterion_result": "FAIL", "sub_status": "MISS", "negative_control_red_passed": False, "meaning": "方向错或 delta==0，负控门未抓到病灶"},
            {"m18_status": "NOT_EVALUATED", "strategy_arm_status": "NOT_EVALUATED", "criterion_result": "NOT_EVALUATED", "negative_control_red_passed": False, "meaning": "未评估/病灶未触发样本，仍占 expected_n 分母"},
            {"m18_status": "NOT_EVALUATED(invalid input)", "criterion_result": "UNKNOWN", "sub_status": "INVALID_INPUT_TYPE_OR_DOMAIN", "negative_control_red_passed": False, "meaning": "输入无效或评估异常，sub_status 记原因码"},
        ],
        "m18_matrix": {
            "description": "44 个固定 seed 合成负控/边界用例（先锁 prereg+manifest 后评估），仅作离线判据门自验，绝非策略 PASS。",
            "synthetic_m18_is_not_strategy_pass": True,
            "unexpected_case_ids": m18_eval["unexpected_case_ids"],
            "summary": m18_eval["summary"],
            "expected_result_mismatches": [
                r["case_id"] for r in m18_eval["results"] if r.get("expected_result") is not None and r.get("expectation_matched") is not True
            ],
            "results": m18_eval["results"],
        },
        "denominator_integrity_self_checks": {
            "omitted_cases_stay_not_evaluated": {
                "dropped_first_2_cases_from_run": True,
                "expected_n_unchanged": man_omit_demo["summary"]["expected_n"] == manifest["expected_n"],
                "summary": man_omit_demo["summary"],
                "first_2_results": [man_omit_demo["results"][0]["criterion_result"], man_omit_demo["results"][1]["criterion_result"]],
            },
            "unexpected_case_ids_excluded_from_denominator": {
                "injected_case_ids": extra_demo["unexpected_case_ids"],
                "expected_n_unchanged": extra_demo["summary"]["expected_n"] == manifest["expected_n"],
                "summary": extra_demo["summary"],
            },
        },
        "real_baseline_descriptive_m18_note": {
            "descriptive_mapping_only": True,
            "not_a_strategy_pass": True,
            "w_all_net_sum": -62.7701,
            "w_all_mean_net_per_trade": round(-62.7701 / 23, 6),
            "note": "真实 W_all 23 笔均值 -2.7291 USDT/笔、score Spearman rho=0.0568（p_cluster_perm=0.7958）。若把「score 正相关预测收益」作为待检方向，观测效应远低于 delta_min=6.0 USDT 且 p 大，描述性 M18 视角属于弱/未达阈效应（不能作为策略有效证据）；本映射只做描述对照，不运行 v2 H1/H4/H5 Holm 确认性裁决。",
        },
        "criterion_half_life_and_failure_layers": {
            "layer_rules": {
                "TRANSPORT": "ImportError/ModuleNotFoundError/TimeoutError/TimeoutExpired/ConnectionError",
                "PARSE": "json.JSONDecodeError/UnicodeDecodeError（普通 ValueError 归 UNKNOWN 不滥判 PARSE）",
                "BUSINESS_RULE": "BUSINESS_ASSERTION_RED 或业务断言异常（AssertionError 子类如 CostClosureError）",
                "UNKNOWN": "其余未识别异常或标记",
            },
            "production_semantics": "包装 src.observability.criterion_registry.update_exercise_record；IMPORT_ERROR/TIMEOUT/DEPENDENCY_ERROR 不刷 last_true_red_at 且不刷 last_valid_negative_control_at；PARSE_ERROR/JSON_DECODE_ERROR 映射生产 DEPENDENCY_ERROR 并额外保护恢复 prev last_true_red_at；BUSINESS_ASSERTION_RED 刷 last_true_red_at/last_true_red_reason 且清零 consecutive_green_rounds；last_valid_negative_control_at 仅有效业务红+触发样本有效+current_round_nc_valid 时更新。",
            "demo": half_life_demo,
        },
        "oos_confirmation": "NOT_EVALUATED",
    }
    write_json_lf(root / M18_REPORT_REL, doc)
    return doc


def main() -> int:
    m18_doc = build_m18_governance_report(_REPO_ROOT)
    nc_doc = build_s2601_retest_report(_REPO_ROOT)
    print(json.dumps({
        "m18_summary": m18_doc["m18_matrix"]["summary"],
        "m18_expected_mismatches": m18_doc["m18_matrix"]["expected_result_mismatches"],
        "s2601_cases_n": nc_doc["cases_n"],
        "s2601_business_red_n": nc_doc["business_assertion_red_n"],
        "s2601_assertion_matched_n": nc_doc["assertion_matched_n"],
        "s2601_literal_stub_n": nc_doc["literal_stub_n"],
        "s2601_positive_passed": nc_doc["positive_controls"]["positive_passed"],
        "criterion_hash_unchanged": nc_doc["criterion_hash_unchanged"],
        "overall_governance_checks_pass": nc_doc["overall_governance_checks_pass"],
    }, ensure_ascii=False, indent=2))
    return 0 if (nc_doc["business_assertion_red_n"] == 53 and nc_doc["overall_governance_checks_pass"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
