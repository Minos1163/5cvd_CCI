"""候选注册表（JSON 语法的 YAML 1.2）与 GitHub 证据交叉核验审计器（纯标准库，离线）。

``validate_registry`` 供生成脚本与 pytest 共用，非硬编码 True：删除/置空任一必填字段、重复 ID、
非法 ``experiment_tier``、错误 GitHub ``excerpt_sha256``/``ref`` 或不存在的本地 source 文件均返回 ``ok=False``。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[3]
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
EXPECTED_IDS = [f"A{i}" for i in range(10)]
TIERS_ENUM = frozenset({
    "BASELINE", "MEASUREMENT", "ENTRY_EXPERIMENT", "EXIT_EXPERIMENT",
    "SIZING_EXPERIMENT", "PORTFOLIO_EXPERIMENT", "COST_EXPERIMENT",
})
FOUR_LAYER_KEYS = frozenset({
    "layer_1_category", "layer_2_domain", "layer_3_mechanism", "layer_4_experiment_role",
})
LAYER4_ENUM = frozenset({"CONTROL", "CONTEXT_MEASUREMENT", "CANDIDATE", "BENCHMARK", "LOCKED_CONFIRMATORY_ARM"})
MECHANISM_KEYS = [f"4.{i}" for i in range(1, 11)]

CANDIDATE_REQUIRED_NONEMPTY_FIELDS = (
    "id", "name", "four_layer_classification", "experiment_tier", "hypothesis",
    "math_formula", "formula_variables", "data_requirements", "tailwind_regimes",
    "failure_regimes", "single_primary_variable_vs_baseline", "mde", "cost_model",
    "owner", "source", "license_spdx", "evidence_grade", "status",
)

REGISTRY_TOP_REQUIRED = (
    "_format_note", "registry_version", "created_at_utc", "research_scope",
    "strategy_verdict", "live_permission", "candidates", "brainstorm_mechanism_map",
    "baseline_and_v2_crosswalk", "yaml_parser_verification", "yaml_parser_not_run_reason_code",
)


def _nonempty(v: Any) -> bool:
    if v is None:
        return False
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, (list, dict, tuple, set)):
        return len(v) > 0
    return True


def validate_registry(
    registry: Mapping[str, Any],
    root: Path | str = ROOT,
    github_bundle: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    root_p = Path(root)
    if github_bundle is None:
        bpath = root_p / "research/strategy_brainstorm_20270101/github_review_cache/github_evidence_bundle.json"
        if bpath.is_file():
            github_bundle = json.loads(bpath.read_text(encoding="utf-8"))
    gh_repos = {r["repo"]: r for r in (github_bundle or {}).get("repos", [])}

    missing_fields: list[str] = []
    structural_errors: list[str] = []
    source_errors: list[str] = []

    for k in REGISTRY_TOP_REQUIRED:
        if k not in registry or not _nonempty(registry.get(k)):
            missing_fields.append(f"top.{k}")
    if registry.get("strategy_verdict") != "NO_GO" or registry.get("live_permission") != "NO_GO":
        structural_errors.append("top-level strategy_verdict and live_permission must both be NO_GO")
    if registry.get("research_scope") != "EXPLORATORY_PRE_V2_NOT_CONFIRMATORY":
        structural_errors.append("research_scope must be EXPLORATORY_PRE_V2_NOT_CONFIRMATORY")
    if registry.get("yaml_parser_verification") != "NOT_RUN":
        structural_errors.append("yaml_parser_verification must be NOT_RUN (PyYAML absent)")

    cands = registry.get("candidates")
    if not isinstance(cands, list):
        cands = []
        missing_fields.append("top.candidates_not_list")
    ids = [c.get("id") if isinstance(c, Mapping) else None for c in cands]
    id_strs = [i for i in ids if isinstance(i, str)]
    unique_ids_n = len(set(id_strs))
    has_dups = len(id_strs) != len(set(id_strs))
    if has_dups:
        structural_errors.append(f"DUPLICATE_CANDIDATE_ID: ids={ids}")
    ids_exact = (len(cands) == 10 and sorted(id_strs) == EXPECTED_IDS and unique_ids_n == 10 and not has_dups)
    if not ids_exact:
        structural_errors.append(f"CANDIDATE_IDS_NOT_EXACT_A0_A9: {ids}")

    for idx, c in enumerate(cands):
        cid = c.get("id") if isinstance(c, Mapping) else None
        tag = str(cid or f"idx{idx}")
        if not isinstance(c, Mapping):
            missing_fields.append(f"{tag}.<candidate_not_object>")
            continue
        for f in CANDIDATE_REQUIRED_NONEMPTY_FIELDS:
            if f not in c or not _nonempty(c.get(f)):
                missing_fields.append(f"{tag}.{f}")
        # Four-layer exact keys and enum domains
        flc = c.get("four_layer_classification")
        if isinstance(flc, Mapping) and _nonempty(flc):
            if set(flc.keys()) != FOUR_LAYER_KEYS:
                structural_errors.append(f"{tag}: four_layer_classification keys != exact 4 keys: {sorted(flc.keys())}")
            for lk, lv in flc.items():
                if not isinstance(lv, str) or not lv.strip():
                    missing_fields.append(f"{tag}.four_layer_classification.{lk}")
            if flc.get("layer_4_experiment_role") not in LAYER4_ENUM:
                structural_errors.append(f"{tag}: invalid layer_4_experiment_role {flc.get('layer_4_experiment_role')}")
        if c.get("experiment_tier") not in TIERS_ENUM:
            structural_errors.append(f"{tag}: experiment_tier {c.get('experiment_tier')!r} not in §6.4 enum")
        mde = c.get("mde")
        if not isinstance(mde, Mapping):
            missing_fields.append(f"{tag}.mde_not_object")
        else:
            val = mde.get("value")
            if val is None or not isinstance(val, (int, float)) or isinstance(val, bool):
                missing_fields.append(f"{tag}.mde.value_non_numeric_or_null")
            if mde.get("unit") != "USDT_PER_TRADE":
                structural_errors.append(f"{tag}: mde.unit must be USDT_PER_TRADE")
            if not _nonempty(mde.get("derivation")):
                missing_fields.append(f"{tag}.mde.derivation")
        cm = c.get("cost_model")
        if isinstance(cm, Mapping) and cm:
            cm_s = json.dumps(cm, ensure_ascii=False)
            for sc in ("base", "P75", "P90", "severe_stress"):
                if sc not in cm_s:
                    missing_fields.append(f"{tag}.cost_model.{sc}_reference")
            if cm.get("fee_tier") != "UNKNOWN" and "UNKNOWN" not in str(cm.get("fee_tier_status")):
                structural_errors.append(f"{tag}: cost_model.fee_tier must be UNKNOWN")
            if "funding" not in cm_s.lower():
                missing_fields.append(f"{tag}.cost_model.funding_status_handling")
        # source checks
        src = c.get("source")
        if isinstance(src, Mapping) and src:
            for sf in ("repo", "file", "ref", "excerpt_sha256", "license_spdx"):
                if not _nonempty(src.get(sf)):
                    missing_fields.append(f"{tag}.source.{sf}")
            ref = src.get("ref")
            if isinstance(ref, str) and ref and not HEX40_RE.match(ref):
                source_errors.append(f"{tag}: source.ref not 40-hex commit sha: {ref}")
            s_kind = src.get("source_kind") or "GITHUB"
            if s_kind == "GITHUB":
                repo_name = src.get("repo")
                rent = gh_repos.get(repo_name)
                if rent is None:
                    source_errors.append(f"{tag}: repo {repo_name} not found in GitHub evidence bundle")
                else:
                    if rent.get("ref_commit_sha") != ref:
                        source_errors.append(f"{tag}: source.ref {ref} != pinned repo ref_commit_sha {rent.get('ref_commit_sha')}")
                    matches = [
                        e for e in rent.get("excerpts", [])
                        if e.get("file_path") == src.get("file") and e.get("excerpt_sha256") == src.get("excerpt_sha256")
                    ]
                    if not matches:
                        source_errors.append(f"{tag}: excerpt_sha256 {src.get('excerpt_sha256')} not found for repo={repo_name} file={src.get('file')} in frozen GitHub bundle")
            elif s_kind == "LOCAL_REPO":
                fp = root_p / str(src.get("file") or "")
                rule = src.get("excerpt_hash_rule", "SHA256_OF_LOCAL_FILE_BYTES_AT_SOURCE_REF")
                if not fp.is_file():
                    source_errors.append(f"{tag}: local source file missing: {src.get('file')}")
                elif rule == "SHA256_OF_LOCAL_FILE_BYTES_AT_SOURCE_REF":
                    digest = hashlib.sha256(fp.read_bytes()).hexdigest()
                    if digest != src.get("excerpt_sha256"):
                        source_errors.append(f"{tag}: local file sha256 {digest} != source.excerpt_sha256 {src.get('excerpt_sha256')}")
                else:
                    source_errors.append(f"{tag}: unsupported local excerpt_hash_rule {rule}")
            else:
                source_errors.append(f"{tag}: invalid source_kind {s_kind}")
        # Candidate-specific lifecycle status rules
        if cid in ("A6", "A7"):
            if c.get("status") != "NOT_EVALUATED":
                structural_errors.append(f"{tag}: registry status must be NOT_EVALUATED")
        else:
            if c.get("status") != "EXPLORATORY_PRE_V2_REGISTERED":
                structural_errors.append(f"{tag}: registry status must be EXPLORATORY_PRE_V2_REGISTERED")
        if cid in ("A3",):
            if c.get("single_primary_variable_vs_baseline") is None:
                missing_fields.append(f"{tag}.single_primary_variable_vs_baseline")

    # brainstorm mechanism map 4.1..4.10
    bmap = registry.get("brainstorm_mechanism_map")
    map_errors = 0
    if not isinstance(bmap, Mapping):
        map_errors += 1
        structural_errors.append("brainstorm_mechanism_map missing or not object")
        bmap = {}
    for k in MECHANISM_KEYS:
        node = bmap.get(k)
        if not isinstance(node, Mapping) or not _nonempty(node.get("explanation")) or not _nonempty(node.get("candidate_ids")):
            map_errors += 1
            missing_fields.append(f"brainstorm_mechanism_map.{k}")
            continue
        cids = node.get("candidate_ids")
        if not isinstance(cids, list) or any(x not in EXPECTED_IDS for x in cids):
            map_errors += 1
            structural_errors.append(f"brainstorm_mechanism_map.{k}: invalid candidate_ids {cids}")
    n410 = bmap.get("4.10") or {}
    if isinstance(n410, Mapping):
        if n410.get("ml_implementation_status") != "NOT_RUN" or n410.get("ml_not_run_reason_code") != "MEASUREMENT_ONLY_GOVERNANCE_NO_TRADING_MODEL_AUTHORIZED":
            map_errors += 1
            structural_errors.append("4.10 ml_implementation_status/reason mismatch")

    source_ok = (len(source_errors) == 0)
    ok = bool(
        ids_exact and not missing_fields and not structural_errors and source_ok
        and map_errors == 0 and registry.get("strategy_verdict") == "NO_GO" and registry.get("live_permission") == "NO_GO"
    )
    return {
        "ok": ok,
        "candidate_count": len(cands),
        "unique_ids_n": unique_ids_n,
        "ids_exact_A0_to_A9": ids_exact,
        "required_field_missing_n": len(missing_fields),
        "missing_fields": missing_fields,
        "structural_errors": structural_errors,
        "source_verification_ok": source_ok,
        "source_verification_errors": source_errors,
        "mechanism_map_ok": map_errors == 0,
        "mechanism_map_keys": sorted(bmap.keys()),
        "strategy_verdict": "NO_GO",
        "live_permission": "NO_GO",
    }
