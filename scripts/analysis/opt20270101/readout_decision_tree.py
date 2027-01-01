"""S26-11 & 任务书 §11.3 readout 终态晋级决策树（纯策略模拟，正式 H1/H4/H5 一律 NOT_RUN）。

铁律：
- 只读取终态 readout / 治理 / 风险字段；禁止任何中期 W_all / score / interim 输入；
- 直接传入含 `midterm`/`interim`/`w_all`/`score` 子串（大小写不敏感）或显式禁用键时抛
  `ValueError`（代码 `MIDTERM_READOUT_INPUT_FORBIDDEN`）；未知键与非有限数值同样拒绝；
- 所有分支 `live_permission="NO_GO"`、`strategy_verdict="NO_GO"`；分支 8 仅允许申请
  paper/shadow 独立审批（`PAPER_SHADOW_INDEPENDENT_APPROVAL_REQUIRED`）。
"""
from __future__ import annotations

import argparse
import dataclasses
import inspect
import json
import math
from pathlib import Path
import sys

_REPO_ROOT_BOOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT_BOOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT_BOOT))
from typing import Any, Mapping, Sequence

from scripts.analysis.opt20270101.prereg_common import (
    PREREG_REL,
    ROOT,
    load_and_verify_prereg,
    now_utc_iso,
    write_json_lf,
)

MODULE_VERSION = "readout-decision-tree-v1"
DEFAULT_OUT_REL = "reports/research/20270101_readout_decision_tree.json"

LABELS_CLOSED_SET: tuple[str, ...] = (
    "NO_GO_DATA",
    "NO_GO_GOVERNANCE",
    "FALSIFIED_OR_NEGATIVE_EXPECTANCY",
    "UNDERPOWERED",
    "NOT_ESTABLISHED",
    "NO_EDGE_OR_COST_BOUND",
    "NO_GO_RISK",
    "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY",
)
LABEL_SET = frozenset(LABELS_CLOSED_SET)

BOOL_FIELDS: tuple[str, ...] = (
    "data_credibility_ok",
    "execution_model_ok",
    "prereg_complete",
    "data_hash_matches",
    "strategy_hash_matches",
    "left_tail_ok",
    "top5_concentration_ok",
    "right_tail_retention_ok",
    "funding_gate_ok",
    "cost_stress_ok",
    "market_beta_constraint_ok",
)
NUMERIC_FIELDS: tuple[str, ...] = (
    "gross_mean",
    "net_mean",
    "ci_low",
    "ci_high",
    "mde",
    "n_blocks",
    "n_clusters",
    "min_n_blocks_required",
    "min_clusters_required",
    "mde_max",
)
TERMINAL_INPUT_KEYS: frozenset[str] = frozenset(BOOL_FIELDS + NUMERIC_FIELDS)
TERMINAL_INPUT_KEYS_SORTED: tuple[str, ...] = tuple(sorted(TERMINAL_INPUT_KEYS))

FORBIDDEN_SUBSTRINGS_CASE_INSENSITIVE = ("midterm", "interim", "w_all", "score")
EXPLICIT_FORBIDDEN_EXACT_KEYS = frozenset({
    "w_all", "midterm_w_all", "interim_w_all", "score", "mid_score",
    "midterm_score", "interim_score", "w_all_score", "midterm_w_all_score",
    "w_all_mid", "w_all_mid_score",
})

RISK_CHECKS_INPUT_MAP: tuple[tuple[str, str], ...] = (
    ("left_tail", "left_tail_ok"),
    ("top5_concentration", "top5_concentration_ok"),
    ("right_tail_retention", "right_tail_retention_ok"),
    ("funding_gate", "funding_gate_ok"),
    ("cost_stress", "cost_stress_ok"),
    ("market_beta_constraint", "market_beta_constraint_ok"),
)

CONTINUATION_ACTIONS_ENUM = (
    "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
    "CONTINUE_PRECOMMITTED_OOS_ONLY_WITH_NO_PARAM_CHANGE",
    "NO_EXTENSION_BY_DEFAULT",
    "APPLY_FOR_PAPER_SHADOW_INDEPENDENT_REVIEW_ONLY",
)
CONTINUATION_POLICY_MAPPING = {
    "NO_GO_DATA": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
    "NO_GO_GOVERNANCE": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
    "FALSIFIED_OR_NEGATIVE_EXPECTANCY": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
    "UNDERPOWERED": "CONTINUE_PRECOMMITTED_OOS_ONLY_WITH_NO_PARAM_CHANGE",
    "NOT_ESTABLISHED": "NO_EXTENSION_BY_DEFAULT",
    "NO_EDGE_OR_COST_BOUND": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
    "NO_GO_RISK": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
    "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY": "APPLY_FOR_PAPER_SHADOW_INDEPENDENT_REVIEW_ONLY",
}
CONTINUATION_TEXT = {
    "UNDERPOWERED": (
        "仅允许按既有已锁定 v2 OOS 预注册终点完成原已承诺观测且零参数改动，禁止临时延长窗口或改参；到期仍功效不足则停臂。"
        " / Continue only the already-committed v2 OOS window to its pre-registered endpoint with ZERO parameter changes "
        "and no ad-hoc horizon extension; if still underpowered at endpoint, stop arm."
    ),
    "NOT_ESTABLISHED": (
        "默认不延长窗口、不追加样本刷显著性；新假设必须重新预注册独立周期，不得在原 OOS 改参续跑。"
        " / No extension or sample-peeking by default; any new hypothesis requires an independent newly pre-registered cycle."
    ),
    "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY": (
        "最多允许提交 paper/shadow 独立审批申请；live_permission 恒 NO_GO，绝不自动上线。"
        " / At most submit for independent paper/shadow approval; live_permission remains NO_GO."
    ),
    "STOP": (
        "停止当前出场臂/候选的晋级路径；如要重试须先修复对应数据/治理/成本/风险缺陷并重新预注册独立周期。"
        " / Stop this arm/candidate promotion path; any retry requires fixing the specific defect and a fresh independent prereg."
    ),
}

RULE_PRECEDENCE = (
    "1_NO_GO_DATA",
    "2_NO_GO_GOVERNANCE",
    "3_FALSIFIED_OR_NEGATIVE_EXPECTANCY",
    "4A_UNDERPOWERED_POWER_SAMPLE",
    "5_NO_EDGE_OR_COST_BOUND",
    "4B_6_NOT_ESTABLISHED_CI_LOWER_NOT_POSITIVE",
    "7_NO_GO_RISK",
    "8_ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY",
)


def default_terminal_case() -> dict[str, Any]:
    """一个全条件满足的默认终态输入（§11.3 分支 8）；阈值取 v2 锁定值作政策模拟默认值。"""
    d: dict[str, Any] = {k: True for k in BOOL_FIELDS}
    d.update({
        "gross_mean": 12.0,
        "net_mean": 8.0,
        "ci_low": 3.0,
        "ci_high": 13.0,
        "mde": 0.9,
        "n_blocks": 14,
        "n_clusters": 14,
        "min_n_blocks_required": 10,
        "min_clusters_required": 10,
        "mde_max": 1.4048,
    })
    return d


def _coerce_mapping(case: Mapping[str, Any] | Any) -> dict[str, Any]:
    if isinstance(case, Mapping):
        return dict(case)
    if dataclasses.is_dataclass(case) and not isinstance(case, type):
        return dataclasses.asdict(case)
    raise ValueError(f"case must be a Mapping or dataclass instance, got {type(case).__name__}")


def _validate_case(case: Mapping[str, Any]) -> dict[str, Any]:
    d = _coerce_mapping(case)
    # 1) 禁用中期键优先检查（大小写不敏感子串 + 显式集合）
    for k in d:
        ks = str(k)
        kl = ks.lower()
        if kl in EXPLICIT_FORBIDDEN_EXACT_KEYS or any(
            sub in kl for sub in FORBIDDEN_SUBSTRINGS_CASE_INSENSITIVE
        ):
            raise ValueError(f"MIDTERM_READOUT_INPUT_FORBIDDEN: forbidden key {ks!r}")
    # 2) 未知键拒绝（杜绝偷渡其他未预注册字段）
    for k in d:
        if k not in TERMINAL_INPUT_KEYS:
            raise ValueError(f"UNKNOWN_READOUT_INPUT_KEY: {k!r} not in whitelisted terminal keys")
    missing = [k for k in sorted(TERMINAL_INPUT_KEYS) if k not in d]
    if missing:
        raise ValueError(f"MISSING_TERMINAL_INPUT_FIELDS: {missing}")
    for k in BOOL_FIELDS:
        if not isinstance(d[k], bool):
            raise ValueError(f"TERMINAL_BOOL_FIELD_REQUIRED: {k}={d[k]!r}")
    for k in NUMERIC_FIELDS:  # 含 gross_mean 在内全部数值键的有限性校验
        v = d[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise ValueError(f"NON_FINITE_OR_MISSING_TERMINAL_NUMERIC: {k}={v!r}")
        if k in ("n_blocks", "n_clusters", "min_n_blocks_required", "min_clusters_required") and float(v) < 0:
            raise ValueError(f"NEGATIVE_COUNT_INPUT: {k}={v!r}")
    if float(d["mde"]) < 0.0 or float(d["mde_max"]) < 0.0:
        raise ValueError(f"NEGATIVE_MDE_INPUT_FORBIDDEN: mde={d['mde']}, mde_max={d['mde_max']}")
    if d["ci_low"] > d["ci_high"]:
        raise ValueError(f"CI_BOUNDS_INVERTED: ci_low={d['ci_low']} > ci_high={d['ci_high']}")
    if d["ci_low"] > d["net_mean"] or d["ci_high"] < d["net_mean"]:
        raise ValueError(
            f"NET_MEAN_OUTSIDE_CI: net_mean={d['net_mean']} not in [{d['ci_low']}, {d['ci_high']}]"
        )
    return d


def evaluate_readout_decision_tree(case: Mapping[str, Any] | Any) -> dict[str, Any]:
    """按预注册 §11.3 数字顺序 1→8 与显式 4/5/6 tie-break 评估终态决策。"""
    d = _validate_case(case)

    def _finish(label: str, branch_id: str, reason_code: str, reason_zh: str, reason_en: str,
                failed_risk_checks: list[str] | None = None) -> dict[str, Any]:
        assert label in LABEL_SET, label
        is_b8 = label == "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY"
        if label in CONTINUATION_TEXT:
            ctext = CONTINUATION_TEXT[label]
        elif is_b8:
            ctext = CONTINUATION_TEXT[label]
        else:
            ctext = CONTINUATION_TEXT["STOP"]
        return {
            "decision_label": label,
            "branch_id": branch_id,
            "reason_code": reason_code,
            "reason_zh": reason_zh,
            "reason_en": reason_en,
            "failed_risk_checks": list(failed_risk_checks or []),
            "continuation_action": CONTINUATION_POLICY_MAPPING[label],
            "continuation_condition_text": ctext,
            "next_stage_permission": (
                "PAPER_SHADOW_INDEPENDENT_APPROVAL_REQUIRED" if is_b8 else "NO_NEXT_STAGE_PERMISSION_NO_GO"
            ),
            "branch8_eligible": bool(is_b8),
            "live_permission": "NO_GO",
            "strategy_verdict": "NO_GO",
            "formal_h1_h4_h5_status": "NOT_RUN",
        }

    # Rule 1
    if not (d["data_credibility_ok"] and d["execution_model_ok"]):
        bad = [k for k in ("data_credibility_ok", "execution_model_ok") if not d[k]]
        return _finish(
            "NO_GO_DATA", "R1", "DATA_OR_EXECUTION_CREDIBILITY_FAILED",
            f"数据/执行模型可信度未达标：{bad}", f"Data/execution model credibility failed: {bad}",
        )
    # Rule 2
    if not (d["prereg_complete"] and d["data_hash_matches"] and d["strategy_hash_matches"]):
        bad = [k for k in ("prereg_complete", "data_hash_matches", "strategy_hash_matches") if not d[k]]
        return _finish(
            "NO_GO_GOVERNANCE", "R2", "PREREG_OR_HASH_MISMATCH",
            f"预注册不完整或数据/策略 hash 不匹配：{bad}", f"Prereg incomplete or hash mismatch: {bad}",
        )
    # Rule 3
    if d["net_mean"] < 0 and d["ci_high"] <= 0.0:
        return _finish(
            "FALSIFIED_OR_NEGATIVE_EXPECTANCY", "R3", "NET_EXPECTANCY_SIGNIFICANTLY_NEGATIVE",
            f"净期望显著为负：net_mean={d['net_mean']}, ci_high={d['ci_high']}<=0",
            f"Net expectancy significantly negative: net_mean={d['net_mean']}, ci_high={d['ci_high']}<=0",
        )
    # Rule 4 power/sample
    power_reasons = []
    if d["n_blocks"] < d["min_n_blocks_required"]:
        power_reasons.append(f"n_blocks={d['n_blocks']}<min={d['min_n_blocks_required']}")
    if d["n_clusters"] < d["min_clusters_required"]:
        power_reasons.append(f"n_clusters={d['n_clusters']}<min={d['min_clusters_required']}")
    if d["mde"] > d["mde_max"]:
        power_reasons.append(f"mde={d['mde']}>mde_max={d['mde_max']}")
    if power_reasons:
        return _finish(
            "UNDERPOWERED", "R4A", "POWER_OR_SAMPLE_PREREQUISITES_FAIL",
            f"功效/样本前置条件未满足：{power_reasons}（预承诺零改参续跑或到期停臂，见 continuation_action）",
            f"Power/sample prerequisites fail: {power_reasons}",
        )
    # Rule 5 specific economic cost-bound (pre-registered tie-break before generic CI crossing)
    if d["gross_mean"] > 0 and d["net_mean"] <= 0:
        return _finish(
            "NO_EDGE_OR_COST_BOUND", "R5", "GROSS_POSITIVE_NET_NONPOSITIVE_AFTER_COST",
            f"毛期望为正但扣成本后净期望非正：gross_mean={d['gross_mean']}, net_mean={d['net_mean']}（预注册 tie-break 优先于泛化 CI 跨零标签）",
            f"Gross positive but net non-positive after cost: gross_mean={d['gross_mean']}, net_mean={d['net_mean']}",
        )
    # Rule 4 CI-crossing / Rule 6 CI lower not positive
    if d["ci_low"] <= 0.0:
        rc = "CI_CROSSES_ZERO" if (d["ci_low"] < 0 < d["ci_high"]) else "CI_LOWER_NOT_POSITIVE"
        return _finish(
            "NOT_ESTABLISHED", "R4B_R6", rc,
            f"功效达标但 CI 下界未严格大于 0：ci_low={d['ci_low']}<=0（预承诺默认不延长窗口 NO_EXTENSION_BY_DEFAULT）",
            f"Adequately powered but CI lower bound not strictly positive: ci_low={d['ci_low']}<=0",
        )
    # Rule 7 risk checks
    failed_risk = [name for name, field in RISK_CHECKS_INPUT_MAP if not d[field]]
    if failed_risk:
        return _finish(
            "NO_GO_RISK", "R7", "POST_EDGE_RISK_CONSTRAINT_FAILED",
            f"主效应达标但风险/尾部/资金费/成本压力/beta 约束未过：{failed_risk}",
            f"Main effect passes but risk constraints fail: {failed_risk}",
            failed_risk_checks=failed_risk,
        )
    # Rule 8
    return _finish(
        "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY", "R8", "ALL_PREREGISTERED_TERMINAL_CONDITIONS_MET",
        "全部预注册终态主效应与风险条件通过：最多进入 paper/shadow 独立审批，live_permission 恒 NO_GO",
        "All pre-registered terminal conditions pass: at most eligible to apply for independent paper/shadow approval; live_permission NO_GO",
    )


def evaluate_with_midterm_context(
    tree_input: Mapping[str, Any] | Any, midterm_context: Mapping[str, Any] | None
) -> dict[str, Any]:
    """纯包装器：只把白名单终态字段传给核心函数；`midterm_context` 内容从不读取进决策。"""
    raw = _coerce_mapping(tree_input)
    clean_terminal = {k: v for k, v in raw.items() if k in TERMINAL_INPUT_KEYS}
    # 注意：midterm_context 故意不迭代、不读取其值，确保对注入值零依赖
    return evaluate_readout_decision_tree(clean_terminal)


def simulate_readout_decision_tree_replay() -> dict[str, Any]:
    base = default_terminal_case()
    specs: list[tuple[str, str, str, dict[str, Any]]] = [
        ("case_01_all_pass_branch8", "分支8全通过（正标签）", "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY", {}),
        ("case_02_data_credibility_fail", "数据可信度不达标", "NO_GO_DATA", {"data_credibility_ok": False}),
        ("case_03_execution_model_fail", "执行模型可信度不达标", "NO_GO_DATA", {"execution_model_ok": False}),
        ("case_04_prereg_incomplete", "预注册不完整", "NO_GO_GOVERNANCE", {"prereg_complete": False}),
        ("case_05_data_hash_mismatch", "数据 hash 不匹配", "NO_GO_GOVERNANCE", {"data_hash_matches": False}),
        ("case_06_governance_beats_falsified", "策略 hash 不匹配优先于负期望证伪", "NO_GO_GOVERNANCE", {"strategy_hash_matches": False, "net_mean": -10.0, "ci_low": -14.0, "ci_high": -1.0}),
        ("case_07_bad_data_beats_gov_and_falsified", "数据坏+治理坏+负期望 → 规则1优先", "NO_GO_DATA", {"data_credibility_ok": False, "prereg_complete": False, "net_mean": -10.0, "ci_low": -14.0, "ci_high": -1.0}),
        ("case_08_falsified_ci_high_eq_zero", "ci_high==0 且 net_mean<0 显著为负边界", "FALSIFIED_OR_NEGATIVE_EXPECTANCY", {"net_mean": -0.5, "ci_high": 0.0, "ci_low": -2.0}),
        ("case_09_underpowered_n_blocks", "n_blocks 低于门槛", "UNDERPOWERED", {"n_blocks": 9}),
        ("case_10_underpowered_n_clusters", "n_clusters 低于门槛", "UNDERPOWERED", {"n_clusters": 9}),
        ("case_11_underpowered_mde", "MDE 高于上限", "UNDERPOWERED", {"mde": 1.6}),
        ("case_12_boundary_n_eq_min_mde_eq_max", "n_blocks==min 且 mde==mde_max 不算 UNDERPOWERED", "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY", {"n_blocks": 10, "min_n_blocks_required": 10, "mde": 1.4048, "mde_max": 1.4048}),
        ("case_13_underpowered_beats_cost_bound", "功效不足与毛正净负同时出现 → UNDERPOWERED 优先（数字顺序4在5前）", "UNDERPOWERED", {"n_blocks": 5, "gross_mean": 10.0, "net_mean": -2.0, "ci_low": -4.0, "ci_high": 1.0}),
        ("case_14_cost_bound_gross_pos_net_zero", "gross>0 且 net==0 边界 → NO_EDGE_OR_COST_BOUND", "NO_EDGE_OR_COST_BOUND", {"gross_mean": 5.0, "net_mean": 0.0, "ci_low": 0.0, "ci_high": 2.0}),
        ("case_15_cost_bound_tiebreak_over_ci_cross", "gross>0 net<0 且 CI 跨零 → 预注册 tie-break NO_EDGE_OR_COST_BOUND", "NO_EDGE_OR_COST_BOUND", {"gross_mean": 3.0, "net_mean": -0.5, "ci_low": -2.0, "ci_high": 1.0}),
        ("case_16_boundary_ci_low_eq_zero", "ci_low==0 边界 → NOT_ESTABLISHED", "NOT_ESTABLISHED", {"ci_low": 0.0}),
        ("case_17_ci_crosses_zero_powered", "功效达标但 CI 跨零 → NOT_ESTABLISHED", "NOT_ESTABLISHED", {"ci_low": -2.0, "ci_high": 12.0}),
        ("case_18_ci_low_tiny_positive", "ci_low 极小正数严格>0 → 不误判 NOT_ESTABLISHED", "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY", {"ci_low": 1e-9}),
        ("case_19_risk_left_tail_top5", "左尾与 Top5 集中度约束失败", "NO_GO_RISK", {"left_tail_ok": False, "top5_concentration_ok": False}),
        ("case_20_risk_cost_stress_beta", "成本压力与 market beta 约束失败", "NO_GO_RISK", {"cost_stress_ok": False, "market_beta_constraint_ok": False}),
        ("case_21_risk_funding_right_tail", "funding 门与右尾保留约束失败", "NO_GO_RISK", {"funding_gate_ok": False, "right_tail_retention_ok": False}),
        ("case_22_falsified_beats_underpowered", "显著负期望优先于功效不足（规则3在4前）", "FALSIFIED_OR_NEGATIVE_EXPECTANCY", {"net_mean": -4.0, "ci_low": -7.0, "ci_high": -1.0, "n_blocks": 2}),
    ]
    cases_out = []
    all_expected_matched = True
    all_live_no_go = True
    dependency_count = 0
    labels_seen: set[str] = set()
    for cid, desc, expected, overrides in specs:
        inp = dict(base, **overrides)
        out = evaluate_readout_decision_tree(inp)
        out_low = evaluate_with_midterm_context(
            inp, {"w_all": -10000, "score": -10000, "midterm_w_all": -10000, "midterm_score": -10000}
        )
        out_high = evaluate_with_midterm_context(
            inp, {"w_all": 10000, "score": 10000, "midterm_w_all": 10000, "midterm_score": 10000}
        )
        matched = (
            out["decision_label"] == expected
            and out["decision_label"] in LABEL_SET
            and out["live_permission"] == "NO_GO"
            and out["strategy_verdict"] == "NO_GO"
        )
        all_expected_matched = all_expected_matched and matched
        all_live_no_go = all_live_no_go and (out["live_permission"] == "NO_GO")
        if out_low["decision_label"] != out["decision_label"] or out_high["decision_label"] != out["decision_label"]:
            dependency_count += 1
        labels_seen.add(out["decision_label"])
        cases_out.append({
            "case_id": cid,
            "description_zh": desc,
            "expected_label": expected,
            "input": inp,
            "injected_midterm_context_low": {"w_all": -10000, "score": -10000, "midterm_w_all": -10000, "midterm_score": -10000},
            "injected_midterm_context_high": {"w_all": 10000, "score": 10000, "midterm_w_all": 10000, "midterm_score": 10000},
            "output": out,
            "output_label_with_midterm_low": out_low["decision_label"],
            "output_label_with_midterm_high": out_high["decision_label"],
            "matched_expected": matched,
        })

    # (a) 静态签名检查 + 禁用键探针
    sig_params = list(inspect.signature(evaluate_readout_decision_tree).parameters.keys())
    static_signature_clean = sig_params == ["case"]
    forbidden_probes = [
        "w_all", "W_all", "midterm_w_all", "interim_w_all", "score", "mid_score",
        "midterm_score", "interim_score", "w_all_score", "my_score_value", "w_all_mid", "foo_midterm_x",
    ]
    probe_rejected = 0
    for fk in forbidden_probes:
        try:
            evaluate_readout_decision_tree(dict(base, **{fk: 1.0}))
        except ValueError as exc:
            if "MIDTERM_READOUT_INPUT_FORBIDDEN" in str(exc):
                probe_rejected += 1
    forbidden_keys_rejected = bool(static_signature_clean and probe_rejected == len(forbidden_probes))
    labels_covered = sorted(labels_seen)
    all_labels_covered = LABEL_SET.issubset(labels_seen)
    return {
        "module_version": MODULE_VERSION,
        "labels_closed_set": list(LABELS_CLOSED_SET),
        "labels_covered": labels_covered,
        "all_labels_covered": all_labels_covered,
        "rule_precedence": list(RULE_PRECEDENCE),
        "rule_precedence_tie_break": (
            "§11.3 numeric order 1->8 primary; within 4/5/6: power UNDERPOWERED first (rule 4 before 5), "
            "then rule 5 gross_mean>0 & net_mean<=0 NO_EDGE_OR_COST_BOUND before generic CI-crossing NOT_ESTABLISHED, "
            "then ci_low<=0 -> NOT_ESTABLISHED. Pre-registered in cost_scenarios_prereg.json."
        ),
        "ci_fixture_consistency_adjustments": [
            {"case_id": "case_06_governance_beats_falsified", "old_ci": [3.0, -1.0], "new_ci": [-14.0, -1.0], "net_mean": -10.0, "expected_label_unchanged": "NO_GO_GOVERNANCE"},
            {"case_id": "case_07_bad_data_beats_gov_and_falsified", "old_ci": [3.0, -1.0], "new_ci": [-14.0, -1.0], "net_mean": -10.0, "expected_label_unchanged": "NO_GO_DATA"},
            {"case_id": "case_17_ci_crosses_zero_powered", "old_ci": [-2.0, 4.0], "new_ci": [-2.0, 12.0], "net_mean": 8.0, "expected_label_unchanged": "NOT_ESTABLISHED"},
            {"case_id": "case_22_falsified_beats_underpowered", "old_ci": [3.0, -1.0], "new_ci": [-7.0, -1.0], "net_mean": -4.0, "expected_label_unchanged": "FALSIFIED_OR_NEGATIVE_EXPECTANCY"},
        ],
        "input_domain_validation_rules": (
            "All NUMERIC_FIELDS (incl. gross_mean) must be non-bool finite; mde>=0 and mde_max>=0; "
            "ci_low<=ci_high; ci_low<=net_mean<=ci_high; violations raise ValueError (never fail-open to branch 8)."
        ),
        "classifier_formulas": {
            "significantly_negative": "net_mean < 0 and ci_high <= 0.0",
            "underpowered": "n_blocks < min_n_blocks_required or n_clusters < min_clusters_required or mde > mde_max",
            "no_edge_or_cost_bound": "gross_mean > 0 and net_mean <= 0",
            "not_established_ci": "ci_low <= 0.0",
        },
        "simulation_defaults_source": "v2 locked min_blocks=10 / MDE<=1.4048 (POLICY_SIMULATION_DEFAULTS_FROM_V2_LOCKED_NOT_MODIFICATION)",
        "forbidden_midterm_substrings_case_insensitive": list(FORBIDDEN_SUBSTRINGS_CASE_INSENSITIVE),
        "forbidden_midterm_exact_keys": sorted(EXPLICIT_FORBIDDEN_EXACT_KEYS),
        "static_signature_clean": static_signature_clean,
        "signature_parameters": sig_params,
        "forbidden_probes_tested_n": len(forbidden_probes),
        "forbidden_probes_rejected_n": probe_rejected,
        "forbidden_midterm_keys_rejected": forbidden_keys_rejected,
        "midterm_w_all_score_dependency_count": dependency_count,
        "midterm_invariance_context_values_tested": [-10000, 10000],
        "replay_case_n": len(cases_out),
        "replay_cases": cases_out,
        "all_expected_matched": bool(all_expected_matched),
        "all_live_permission_no_go": bool(all_live_no_go),
        "live_permission": "NO_GO",
        "strategy_verdict": "NO_GO",
        "formal_h1_h4_h5_status": "NOT_RUN",
        "execution_scope": "SIMULATION_POLICY_ONLY_FORMAL_H1_H4_H5_NOT_RUN",
        "deterministic_policy_version": MODULE_VERSION,
    }


def run_readout_decision_tree(
    root: Path | str = ROOT,
    *,
    prereg_path: Path | str | None = None,
    offline: bool = True,
    write_outputs: bool = True,
    out_path: Path | str | None = None,
) -> dict[str, Any]:
    if not offline:
        raise ValueError("readout decision tree compute is offline-only")
    root = Path(root).resolve()
    pp = Path(prereg_path) if prereg_path is not None else root / PREREG_REL
    _, prereg_info = load_and_verify_prereg(pp, computed_at_utc=now_utc_iso(), require_before_compute=True)
    prereg = json.loads(Path(pp).read_text(encoding="utf-8"))
    tsec = prereg["readout_decision_tree"]
    if set(tsec["label_closed_set"]) != LABEL_SET:
        raise ValueError("prereg label_closed_set mismatch with module LABEL_SET")
    if tsec["continuation_policy_mapping"] != CONTINUATION_POLICY_MAPPING:
        raise ValueError("prereg continuation_policy_mapping mismatch with module mapping")

    rep = simulate_readout_decision_tree_replay()
    # Determinism check: second evaluation byte-identical
    rep2 = simulate_readout_decision_tree_replay()
    rep["determinism_replay_identical"] = (rep2 == rep)
    rep.update({
        "prereg": prereg_info,
        "prereg_sha256": prereg_info["prereg_sha256"],
        "prereg_locked_at_utc": prereg_info["prereg_locked_at_utc"],
        "computed_at_utc": prereg_info["computed_at_utc"],
        "prereg_locked_before_compute": prereg_info["prereg_locked_before_compute"],
        "computed_status": "PASS" if (
            rep["all_expected_matched"] and rep["all_labels_covered"]
            and rep["midterm_w_all_score_dependency_count"] == 0
            and rep["forbidden_midterm_keys_rejected"] and rep["determinism_replay_identical"]
        ) else "FAIL",
        "status": "PASS" if (
            rep["all_expected_matched"] and rep["all_labels_covered"]
            and rep["midterm_w_all_score_dependency_count"] == 0
            and rep["forbidden_midterm_keys_rejected"] and rep["determinism_replay_identical"]
        ) else "FAIL",
    })
    if write_outputs:
        op = Path(out_path) if out_path is not None else root / DEFAULT_OUT_REL
        write_json_lf(op, rep)
    return rep


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Readout decision tree policy simulation (offline)")
    p.add_argument("--root", default=str(ROOT))
    p.add_argument("--prereg", default=None)
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    res = run_readout_decision_tree(args.root, prereg_path=args.prereg, write_outputs=True, out_path=args.out)
    print(json.dumps({
        "status": res["status"], "replay_case_n": res["replay_case_n"],
        "labels_covered": res["labels_covered"],
        "midterm_w_all_score_dependency_count": res["midterm_w_all_score_dependency_count"],
        "forbidden_midterm_keys_rejected": res["forbidden_midterm_keys_rejected"],
    }, ensure_ascii=False, indent=2))
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
