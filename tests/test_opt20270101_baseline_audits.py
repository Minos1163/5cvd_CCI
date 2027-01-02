"""Task 1（20270101 离线任务包）基线复现、manifest sidecar、止损来源与四账本隔离审计测试。

安全边界：全程离线只读 logs/，不写 src/、configs/、logs/、历史报告；A/C 隔离重跑只写系统临时目录。
"""
from __future__ import annotations

import ast
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analysis.opt20270101 import baseline_reproduction as br  # noqa: E402
from scripts.analysis.opt20270101 import ledger_isolation_audit as lia  # noqa: E402
from scripts.analysis.opt20270101 import manifest_binding_sidecar as mbs  # noqa: E402
from scripts.analysis.opt20270101 import reason_provenance_audit as rpa  # noqa: E402
from src.observability.criterion_registry import criterion_hash  # noqa: E402

EXPECTED_CRITERION_HASH = "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"
REQUIRED_ENUM_CLASSES = {
    "TRUE_INITIAL_STOP",
    "PRE_TP_PROTECTIVE_STOP",
    "POST_TP_BE_STOP",
    "TP2_HIT",
    "TP3_HIT",
    "COST_BREAKEVEN_TIMEOUT",
}


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_f01_f14_hashes_f10_sealed_blob_and_criterion_hash():
    checks = {r["id"]: r for r in br.check_f01_f14_hashes(ROOT)}
    assert set(checks) == set(br.F01_F14_EXPECTED)
    assert len(checks) == 14
    for fid, rec in checks.items():
        assert rec["exists_on_disk"] is True
        assert isinstance(rec["is_tracked_by_git"], bool)
        assert rec["path"] == br.F01_F14_EXPECTED[fid]["path"]
        assert isinstance(rec["storage_note"], str) and rec["storage_note"]
    for fid in checks:
        if fid == "F10":
            continue
        assert checks[fid]["working_tree_matches_expected"] is True, fid
        assert checks[fid]["working_tree_sha256"] == br.F01_F14_EXPECTED[fid]["sha256"]
        assert checks[fid]["verification_status"] == "WORKING_TREE_SHA256_MATCHED"
    f10 = checks["F10"]
    assert f10["working_tree_matches_expected"] is False
    assert f10["sealed_git_blob_sha256_verified"] is True
    assert f10["sealed_git_commit"] == "9814ae6f98b7397ffa23220470cb045bdf32fda0"
    assert f10["sealed_git_blob_sha256"] == "40d86e574861ed13831e30893d7d725f385252db0a4260f4dbf5d1baf25a904c"
    assert f10["classify_cost_headroom_ast_identical"] is True
    assert f10["verification_status"] == "SEALED_BLOB_VERIFIED_WITH_DOCUMENTED_LOCAL_FIX"

    assert criterion_hash() == EXPECTED_CRITERION_HASH
    assert criterion_hash() == "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"
    rep_fast = br.run_baseline_reproduction(ROOT, run_isolated_reruns=False)
    assert rep_fast["baseline_status"] == "NOT_RUN"
    assert rep_fast["detail_status"] == "BASELINE_REPRODUCTION_RERUNS_NOT_RUN"
    assert rep_fast["isolated_reruns"]["executed"] is False
    assert rep_fast["protected_paths_zero_diff_vs_5aa9a8f"] is True
    assert rep_fast["protected_paths_check"]["clean"] is True
    assert rep_fast["criterion_hash_matches"] is True


@pytest.fixture(scope="module")
def baseline_full():
    return br.run_baseline_reproduction(ROOT, run_isolated_reruns=True)


def test_baseline_full_report_and_real_isolated_reruns(baseline_full):
    rep = baseline_full
    assert rep["baseline_status"] == "BASELINE_REPRODUCED"
    assert rep["orders_submitted"] == 0
    assert rep["exchange_mutation_enabled"] is False
    assert rep["pnl_caliber"] == "net_pnl_full"

    rr = rep["isolated_reruns"]
    assert rr["executed"] is True
    assert rr["status"] == "PASS"
    assert rr["passed"] is True
    assert rr["protected_outputs_untouched"] is True
    assert rr["protected_outputs_sha256_before"] == rr["protected_outputs_sha256_after"]
    assert rr["protected_outputs_sha256_before_list"] == rr["protected_outputs_sha256_after_list"]
    assert set(rr["protected_outputs_sha256_before"]) == {"F01", "F02", "F03"}
    assert rep["protected_paths_zero_diff_vs_5aa9a8f"] is True
    assert rep["protected_paths_check"]["clean"] is True
    assert rr["c"]["exit_code"] == 0
    assert rr["c"]["byte_identical"] is True
    assert rr["c"]["out_sha256"] == br.F01_F14_EXPECTED["F02"]["sha256"]
    assert rr["a"]["exit_code"] == 0
    ad = rr["a_diff"]
    # untracked 计数可能恰好等于封存值而不产生 diff 路径，不能硬断言该路径必须出现；所有实际出现的 diff 必须全部白名单化
    assert ad["unexpected_diff_paths"] == []
    assert ad["semantic_and_metric_fields_identical"] is True
    assert ad["spec_whitelist_untracked_count"]["reason"] == "EXPECTED_UNTRACKED_FILE_COUNT_ENV_DIFF"
    u_before = ad["spec_whitelist_untracked_count"]["before"]
    u_after = ad["spec_whitelist_untracked_count"]["after"]
    assert isinstance(u_before, int) and not isinstance(u_before, bool) and u_before >= 0
    assert isinstance(u_after, int) and not isinstance(u_after, bool) and u_after >= 0
    diff_details = ad["diff_details"] if "diff_details" in ad else ad["all_diffs"]
    for d in diff_details:
        assert d["whitelisted"] is True, d

    w = rep["w_all_independent_rebuild"]
    assert w["n"] == 23
    assert w["wins"] == 8
    assert w["non_winners_n"] == 15
    assert w["net_4dp"] == -62.7701
    assert w["net_4dp_str"] == "-62.7701"
    assert abs(w["net_exact"] - rep["w_all_independent_rebuild"]["a_reference"]["net_exact"]) < 1e-6
    assert w["winners_net_4dp_str"] == "94.0850"
    assert w["non_winners_net_4dp_str"] == "-156.8551"
    assert round(w["gross_6dp"], 4) == -22.7842
    assert round(w["cost_6dp"], 4) == 39.9858
    assert w["closure_max_abs_residual"] < 1e-6
    assert w["clusters_n"] == 19
    assert w["kish_n_eff_a_display"] == 17.06
    assert w["cluster_bootstrap_ci95"] == [-8.5204, 2.8184]
    assert w["mde_4dp"] == 8.6812
    assert w["score_spearman_rho_4dp"] == 0.0568

    le = rep["loss_engines"]
    assert le["four_non_winner_buckets_cover_15_only"] is True
    assert le["all_23_unique_assignment"] is True
    assert le["total_assigned_n"] == 23
    assert le["all_23_assigned_count_sum"] == 23
    assert le["buckets"]["engine_A_true_initial_stop"]["n"] == 9
    assert le["buckets"]["engine_A_true_initial_stop"]["net_4dp"] == -149.0861
    assert le["buckets"]["engine_B_cost_breakeven_timeout"]["n"] == 2
    assert le["buckets"]["engine_B_cost_breakeven_timeout"]["net_4dp"] == -6.7501
    assert le["buckets"]["q4_defensive_small_loss"]["n"] == 3
    assert le["buckets"]["q4_defensive_small_loss"]["net_4dp"] == -0.9591
    assert le["buckets"]["pre_restart_be_mislabelled_as_initial"]["n"] == 1
    assert le["buckets"]["pre_restart_be_mislabelled_as_initial"]["net_4dp"] == -0.0599
    assert abs(le["non_winner_15_net_sum_4dp"] - (-156.8551)) < 1e-6

    st = rep["stale_kline_baseline"]
    assert st["stale_rows_n"] == 8
    assert st["expected_symbol_bars"] == 10812
    assert st["present_fresh_symbol_bars"] == 10804
    assert st["global_union_expected_grid_points"] == 636
    assert st["lag_minutes_min"] == 2430.17
    assert st["lag_minutes_max"] == 7710.17
    assert st["action_counts"].get("NO_TRADE") == 7
    assert st["action_counts"].get("WATCH") == 1
    assert st["probe_or_direct_n"] == 0
    assert st["trades_opened_on_stale_signals_n"] == 0

    brg = rep["bridge_check"]
    assert brg["cohort_net_4dp"] == -62.7701
    assert brg["delta_realized_4dp"] == -43.4185
    assert brg["bridge_gap_4dp"] == 19.3516
    assert brg["qnt_two_legs_close_only_4dp"] == 25.2263
    assert brg["other_three_legs_close_only_4dp"] == -5.8747
    assert abs(brg["algebraic_closure_residual"]) < 1e-4

    h4 = rep["h4_and_ab_descriptive"]
    assert h4["descriptive_only"] is True
    assert h4["confirmatory_holm_evaluated"] is False
    assert h4["ab_non_mirror_pairs"] == 21
    assert h4["ab_non_mirror_zero_diff_pairs"] == 14
    assert abs(h4["h4_main_fill"]["baseline_sum"] - (-61.3970)) < 1e-4


def test_baseline_cli_skip_reruns_to_tmp(tmp_path):
    out = tmp_path / "b.json"
    rc = br.main(["--root", str(ROOT), "--out", str(out), "--skip-reruns"])
    assert rc != 0
    assert rc == 3
    obj = json.loads(out.read_text(encoding="utf-8"))
    assert obj["baseline_status"] == "NOT_RUN"
    assert obj["detail_status"] == "BASELINE_REPRODUCTION_RERUNS_NOT_RUN"
    assert obj["isolated_reruns"]["executed"] is False
    assert obj["protected_paths_check"]["clean"] is True


def test_manifest_binding_sidecar_fields_and_readonly_invariants():
    f11 = ROOT / "docs/plans/ai300_oos_prereg_v2.json"
    f13 = ROOT / "logs/2026-12/2026-12-26/run_manifest-20261226T075216Z-b637ffb2.json"
    sha11_before = _sha256_file(f11)
    sha13_before = _sha256_file(f13)
    assert sha11_before == "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560"
    assert sha13_before == "35b54edd7b2d691b3294cf66f86faca102e81098a9e13365f3ca515dbfe0a40e"

    sc = mbs.build_manifest_binding_sidecar(ROOT, write=False)
    assert _sha256_file(f11) == sha11_before
    assert _sha256_file(f13) == sha13_before

    assert sc["evidence_chain_status"] == "EVIDENCE_CHAIN_BOUND"
    assert sc["evidence_chain_failed_checks"] == []
    mb = sc["manifest_binding"]
    assert mb["manifest_file_sha256"] == sha13_before
    assert mb["git_commit"] == "9814ae6"
    assert mb["started_at_utc"] == "2026-12-26T07:52:16Z"
    assert mb["working_tree_dirty"] is True
    assert mb["config_lf_sha_matches_manifest"] is True
    assert mb["config_raw_crlf_sha256"] == "b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea"
    assert mb["config_lf_normalized_sha256"] == mb["config_sha256"]

    pe = sc["process_start_evidence"]
    assert pe["line_number"] == 396
    assert pe["epoch"] == 1798271536
    assert pe["epoch_utc_iso"] == "2026-12-26T07:52:16+00:00"
    assert pe["epoch_bjt_str"] == "2026-12-26 15:52:16"
    assert "07:52:16 UTC" in pe["line_text"]

    pb = sc["prereg_binding"]
    assert pb["file_sha256"] == sha11_before
    assert pb["prereg_hash_canonical_compact"] == "82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730"
    assert pb["canonical_compact_hash_matches"] is True
    assert pb["locked_at_unix"] == 1798267750
    assert pb["start_ts"] == 1798272000
    assert pb["start_ts_bjt"] == "2026-12-26 16:00:00"
    assert pb["start_ts_utc"] == "2026-12-26 08:00:00"
    assert pb["start_minus_restart_epoch_seconds"] == 464

    cb = sc["code_commit_binding"]
    assert cb["runtime_process_git_commit"] == "9814ae6"
    assert len(cb["sidecar_generated_at_git_head"]) == 40
    assert cb["src_diff_9814ae6_to_head_empty"] is True

    assert sc["uncommitted_diff_content_hash_at_restart"] == "UNKNOWN"
    assert sc["untracked_file_inventory_hash_at_restart"] == "UNKNOWN"
    assert sc["unknown_reason_code"] == "NOT_RECORDED_IN_MANIFEST_AT_RESTART"
    assert sc["governance_compliance_status"] == "NOT_EVALUATED"
    assert sc["governance_compliance_status"] != "PASS"
    assert sc["governance_decision_owner"] == "human_principal_post_readout_or_explicit_ruling"
    assert sc["online_confirmatory_execution_status"] == "NOT_RUN"
    assert sc["vps_restarted"] is False
    assert sc["orders_submitted"] == 0


def test_oos_deviation_log_append_only_idempotency_and_seeding(tmp_path):
    log_p = tmp_path / "oos" / "oos_deviation_log.jsonl"
    ev1 = {
        "event_id": "test-ev-1",
        "event_type": "offline_read",
        "recorded_at_utc": "2027-01-01T12:00:00Z",
        "actor": "unit-test",
        "summary": "first read-only event",
        "risk_tag": "OOS_CONTAMINATION_RISK",
        "contamination_risk_level": "LOW",
        "vps_restarted": False,
    }
    assert mbs.append_oos_event(log_p, ev1) is True
    b1 = log_p.read_bytes()
    # 同 event_id 幂等去重，不重写旧行
    assert mbs.append_oos_event(log_p, dict(ev1, summary="changed text must not overwrite")) is False
    assert log_p.read_bytes() == b1

    ev2 = dict(ev1, event_id="test-ev-2", event_type="restart", contamination_risk_level="HIGH", vps_restarted=True)
    assert mbs.append_oos_event(log_p, ev2) is True
    b2 = log_p.read_bytes()
    assert b2.startswith(b1)
    assert len(b2) > len(b1)
    rows = [json.loads(x) for x in b2.decode("utf-8").splitlines() if x.strip()]
    assert rows[0]["summary"] == "first read-only event"
    assert rows[1]["contamination_risk_level"] == "HIGH"
    assert rows[1]["risk_tag"] == "OOS_CONTAMINATION_RISK"

    with pytest.raises(ValueError):
        mbs.append_oos_event(log_p, dict(ev1, event_id="bad-risk", risk_tag="SAFE"))

    # 仓库实际 OOS 日志：幂等播种、restart=0、vps_restarted=false
    repo_log = ROOT / "research/strategy_brainstorm_20270101/oos_deviation_log.jsonl"
    assert repo_log.exists(), "committed OOS deviation log must exist"
    n_before = len(repo_log.read_bytes().splitlines())
    mbs.seed_initial_oos_events(repo_log)
    assert len(repo_log.read_bytes().splitlines()) == n_before
    # 临时目录内重复播种亦行数不变
    tmp_log = tmp_path / "seed.jsonl"
    mbs.seed_initial_oos_events(tmp_log)
    s1 = len(tmp_log.read_bytes().splitlines())
    mbs.seed_initial_oos_events(tmp_log)
    assert len(tmp_log.read_bytes().splitlines()) == s1
    assert s1 > 0
    seeded = [json.loads(x) for x in tmp_log.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert sum(1 for e in seeded if e["event_type"] == "restart") == 0
    assert all(e["vps_restarted"] is False for e in seeded)
    assert sum(1 for e in seeded if e["event_type"] == "offline_commit") >= 1
    assert sum(1 for e in seeded if e["event_type"] == "offline_read") >= 1


@pytest.fixture(scope="module")
def reason_audit_tmp(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("reason_prov")
    summary = rpa.write_reason_provenance_outputs(ROOT, out_dir=out_dir)
    return summary, out_dir


def _raw_close_reason_map(root: Path) -> dict:
    out = {}
    for p in sorted(root.glob("logs/*/*/paper_trades.jsonl")):
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                r = json.loads(line)
                if r.get("event") == "PAPER_CLOSE" and r.get("ledger_id") in (None, "main") and r.get("position_id"):
                    out.setdefault(r["position_id"], []).append(r["reason"])
    return out


def test_reason_provenance_csv_and_summary(reason_audit_tmp):
    summary, out_dir = reason_audit_tmp
    csv_p = out_dir / "20270101_reason_provenance.csv"
    assert csv_p.exists()
    with open(csv_p, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 23
    raw_map = _raw_close_reason_map(ROOT)
    net_sum = 0.0
    for r in rows:
        assert r["position_id"] in raw_map
        assert raw_map[r["position_id"]] == [r["reason_raw"]], r["position_id"]
        assert r["stop_class_v2"] in rpa.ALLOWED_CORRECTED_CLASSES
        assert r["stop_class_v2"] in summary["allowed_corrected_classes"]
        assert r["classification_confidence"] in ("PROVENANCE_V2", "LEGACY_FALLBACK")
        assert r["classification_version"] == "stop-provenance-v2-20270101"
        assert r["corrected_reason"]
        assert r["a_corrected_reason_match"] in ("True", "true")
        net_sum += float(r["net_pnl_full"])
    assert REQUIRED_ENUM_CLASSES.issubset(set(rpa.ALLOWED_CORRECTED_CLASSES))
    assert abs(net_sum - (-62.7701)) < 1e-4
    assert summary["reason_raw_unchanged_verified"] is True
    assert summary["a_corrected_reason_match_count"] == 23
    assert summary["a_corrected_reason_match_rate"] == 1.0

    bnb = next(r for r in rows if r["position_id"] == "BNBUSDT:1798239600:LONG")
    assert bnb["is_true_initial_stop"] == "False"
    assert abs(float(bnb["net_pnl_full"]) - (-0.0599)) < 1e-4
    assert bnb["reason_raw"] == "INITIAL_STOP_HIT"
    assert bnb["corrected_reason"] != "INITIAL_STOP_HIT"
    assert bnb["stop_class_v2"] != "TRUE_INITIAL_STOP"
    assert bnb["dual_track_note"]

    assert summary["new_positions_check"]["n"] == 19
    assert summary["new_positions_check"]["new_mislabel_n"] == 0
    cool = summary["cooldown_and_circuit_input"]
    assert "cooldown_input_true_initial_stop_n" in cool
    assert "cooldown_input_legacy_fallback_n" in cool
    assert cool["cooldown_input_true_initial_stop_n"] == 9
    assert cool["cooldown_input_provenance_v2_true_initial_stop_n"] + cool["legacy_fallback_true_initial_stop_n"] == 9
    assert cool["cooldown_input_legacy_fallback_n"] == cool["legacy_fallback_true_initial_stop_n"]
    assert isinstance(cool["by_symbol_true_initial_stop_counts"], dict) and sum(cool["by_symbol_true_initial_stop_counts"].values()) == 9

    # 已提交产物同步存在且行数一致
    committed_csv = ROOT / "reports/research/20270101_reason_provenance.csv"
    assert committed_csv.exists()
    with open(committed_csv, encoding="utf-8", newline="") as fh:
        assert len(list(csv.DictReader(fh))) == 23
    assert (ROOT / "reports/research/20270101_reason_provenance.json").exists()


def test_ledger_isolation_four_ledgers_no_equity_sum_and_2x2(tmp_path):
    rep = lia.compute_ledger_isolation(ROOT)
    out_p = tmp_path / "ledger.json"
    rep_written = lia.write_ledger_isolation(ROOT, out_path=out_p)
    assert out_p.exists()
    assert json.loads(out_p.read_text(encoding="utf-8"))["cross_ledger_summed_equity"] is None

    assert set(rep["ledgers"]) == {"main", "ab_legacy", "ab_trend_capture", "scout_micro"}
    for name, led in rep["ledgers"].items():
        assert led["initial_equity"] == 10000.0
        assert led["initial_equity"] == 10000
    assert rep["cross_ledger_summed_equity"] is None
    assert rep["equity_sum_ledger_count"] == 0
    assert rep["no_sum_rule"] == "four_ledgers_must_never_be_summed_into_one_equity_curve"
    assert rep["vps_restarted"] is False

    ms = rep["ab_legacy_mirror_split"]
    assert ms["w_all_cohort"]["total"] == 119
    assert ms["w_all_cohort"]["mirror"] == 98
    assert ms["w_all_cohort"]["non_mirror"] == 21
    assert ms["w_all_cohort"]["total"] == ms["w_all_cohort"]["mirror"] + ms["w_all_cohort"]["non_mirror"]
    assert ms["all_sample_le_cutoff"]["total"] == ms["all_sample_le_cutoff"]["mirror"] + ms["all_sample_le_cutoff"]["non_mirror"]
    assert ms["non_mirror_pairing"]["paired_n"] == 21
    assert ms["non_mirror_pairing"]["zero_diff_n"] == 14
    assert ms["non_mirror_pairing"]["matches_a_json"] is True

    for comp_name, comp in rep["pairing_purity"].items():
        assert comp["paired_n"] >= 0 and comp["pure_pair_n"] <= comp["paired_n"]
        assert comp["selection_effect_net_contribution"] is not None
        assert comp["exit_effect_net_contribution"] is not None
        assert abs(comp["decomposition_residual"]) < 1e-6
        assert isinstance(comp["mismatch_reason_counts"], dict) and comp["mismatch_reason_counts"]

    col = rep["exit_mode_early_be_collinearity"]
    assert col["status"] == "COLLINEAR_NOT_IDENTIFIABLE"
    assert col["contingency_table_ledger_config"]["cramers_v"] > 0.95
    plan = col["v3_post_readout_plan"]
    assert plan["status"] == "NOT_EVALUATED"
    assert plan["layer"] == "POST_READOUT_CHANGE"
    assert plan["executed_this_round"] is False
    assert rep_written["vps_restarted"] is False
    assert rep_written["online_2x2_execution_status"] == "NOT_RUN"

    committed = ROOT / "reports/research/20270101_ledger_isolation.json"
    assert committed.exists()
    assert json.loads(committed.read_text(encoding="utf-8"))["cross_ledger_summed_equity"] is None


def test_no_production_imports_opt20270101_and_protected_paths_zero_diff():
    targets = list((ROOT / "src").rglob("*.py")) + [
        ROOT / "scripts/run_live_dry_run.py",
        ROOT / "scripts/vps_dry_run_healthcheck.py",
    ]
    offenders = []
    for p in targets:
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if "opt20270101" in alias.name:
                        offenders.append((str(p), alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.module and "opt20270101" in node.module:
                    offenders.append((str(p), node.module))
    assert offenders == []

    r = subprocess.run(
        [
            "git",
            "diff",
            "--name-only",
            "5aa9a8f",
            "--",
            "src/",
            "configs/",
            "scripts/run_live_dry_run.py",
            "scripts/vps_dry_run_healthcheck.py",
            "scripts/analysis/opt20261226/exit_sim.py",
            "docs/plans/ai300_oos_prereg_v2.json",
            "docs/plans/ai300_oos_prereg_v2.md",
            "reports/analysis/",
            "reports/strategy_optimization/",
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert r.stdout.strip() == ""


def _fake_ok_reruns(root, timeout=300.0):
    return {
        "executed": True,
        "status": "PASS",
        "passed": True,
        "protected_outputs_untouched": True,
        "timeout_s": timeout,
        "error": None,
    }


def test_tampered_f_file_hash_blocks_baseline_reproduced(monkeypatch):
    real_sha = br.sha256_file
    f04_name = Path(br.F01_F14_EXPECTED["F04"]["path"]).name

    def fake_sha(path):
        if Path(path).name == f04_name:
            return "0" * 64
        return real_sha(path)

    monkeypatch.setattr(br, "sha256_file", fake_sha)
    checks = {r["id"]: r for r in br.check_f01_f14_hashes(ROOT)}
    assert checks["F04"]["working_tree_matches_expected"] is False
    assert checks["F04"]["verification_status"] == "WORKING_TREE_SHA256_MISMATCH"

    rep = br.run_baseline_reproduction(ROOT, run_isolated_reruns=True, rerun_fn=_fake_ok_reruns)
    assert rep["baseline_status"] != "BASELINE_REPRODUCED"
    assert rep["baseline_status"] == "BASELINE_REPRODUCTION_FAIL"
    assert rep["non_f10_13_hashes_all_matched"] is False
    assert rep["non_rerun_core_checks_pass"] is False


def test_rerun_nonzero_exit_timeout_and_git_timeout_branches(monkeypatch):
    # 1) 真实子进程在极小 timeout 下触发 TimeoutExpired，run_isolated_reruns 内部捕获且不抛异常
    rr_to = br.run_isolated_reruns(ROOT, timeout=0.001)
    assert rr_to["passed"] is False
    assert rr_to["status"] == "FAIL"
    assert rr_to["error"] == "TIMEOUT"
    assert rr_to["timeout_s"] == 0.001
    assert rr_to["a"]["exit_code"] is None and rr_to["a"]["error"] == "TIMEOUT" and rr_to["a"]["timeout_s"] == 0.001
    assert rr_to["c"]["exit_code"] is None and rr_to["c"]["error"] == "TIMEOUT" and rr_to["c"]["timeout_s"] == 0.001
    assert rr_to["protected_outputs_untouched"] is True

    # 2) A 子进程非零退出码（C 仍走真实子进程），整体 baseline_status 必须判 FAIL 而非 REPRODUCED
    real_run = subprocess.run

    def fake_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and any(str(x).endswith("weekly_attribution_20270101.py") for x in cmd):
            return subprocess.CompletedProcess(cmd, returncode=7, stdout="", stderr="simulated A failure")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    rep_nz = br.run_baseline_reproduction(ROOT, run_isolated_reruns=True, rerun_timeout=60.0)
    assert rep_nz["baseline_status"] == "BASELINE_REPRODUCTION_FAIL"
    assert rep_nz["isolated_reruns"]["passed"] is False
    assert rep_nz["isolated_reruns"]["a"]["exit_code"] == 7

    # 3) 通过参数传入极小 timeout，run_baseline_reproduction 整体判 FAIL 且报告含 TIMEOUT 信息
    monkeypatch.setattr(subprocess, "run", real_run)
    rep_to = br.run_baseline_reproduction(ROOT, run_isolated_reruns=True, rerun_timeout=0.001)
    assert rep_to["baseline_status"] == "BASELINE_REPRODUCTION_FAIL"
    assert rep_to["isolated_reruns"]["passed"] is False
    assert "TIMEOUT" in json.dumps(rep_to["isolated_reruns"], ensure_ascii=False)

    # 4) _git 超时不使整个保护路径检查崩溃，而是转为 clean=False
    def raising_git(*a, **kw):
        raise subprocess.TimeoutExpired(["git"], 30)

    monkeypatch.setattr(br, "_git", raising_git)
    pc = br.check_protected_paths_clean(ROOT)
    assert pc["clean"] is False


def _syn_pos(*, reason="INITIAL_STOP_HIT", prov=None, scv2=None, has_tp=False, move_pct=-0.01, pid="SYNTH:100:LONG"):
    close_row = {"reason": reason}
    if prov is not None:
        close_row["stop_provenance"] = prov
    if scv2 is not None:
        close_row["stop_class_v2"] = scv2
    return {
        "position_id": pid,
        "final_reason": reason,
        "close_row": close_row,
        "has_tp_reduce": has_tp,
        "stop_move_pct": move_pct,
    }


def test_classify_exit_provenance_synthetic_branches_and_missing_price():
    # 1. 显式 stop_provenance 非空分支（PROVENANCE_V2）
    c1 = rpa.classify_exit_provenance(_syn_pos(reason="BREAKEVEN_STOP_HIT", prov="POST_TP_BE", scv2="POST_TP_BE_STOP"))
    assert c1["confidence"] == "PROVENANCE_V2" and c1["cls"] == "POST_TP_BE_STOP" and c1["is_true_initial_stop"] is False
    c1b = rpa.classify_exit_provenance(_syn_pos(reason="INITIAL_STOP_HIT", prov="INITIAL", scv2="TRUE_INITIAL_STOP"))
    assert c1b["cls"] == "TRUE_INITIAL_STOP" and c1b["is_true_initial_stop"] is True

    # 2. 非止损出场优先按业务原因归类（不被 close 腿携带的 POST_TP_BE stop_provenance 误导）
    c2 = rpa.classify_exit_provenance(_syn_pos(reason="TP2_HIT", prov="POST_TP_BE", scv2="NOT_STOP_EXIT"))
    assert c2["cls"] == "TP2_HIT" and c2["confidence"] == "PROVENANCE_V2"
    c2b = rpa.classify_exit_provenance(_syn_pos(reason="TP3_HIT", scv2="NOT_STOP_EXIT"))
    assert c2b["cls"] == "TP3_HIT"
    c2c = rpa.classify_exit_provenance(_syn_pos(reason="Q4_DEFENSIVE_EXIT"))
    assert c2c["cls"] == "Q4_DEFENSIVE_EXIT" and c2c["confidence"] == "LEGACY_FALLBACK"

    # 3. has_tp_reduce / TP 腿回退分支（含 stop_move_pct=None 也不崩溃）
    c3 = rpa.classify_exit_provenance(_syn_pos(reason="BREAKEVEN_STOP_HIT", has_tp=True, move_pct=None))
    assert c3["cls"] == "POST_TP_BE_STOP" and c3["confidence"] == "LEGACY_FALLBACK"
    assert c3["is_true_initial_stop"] is False

    # 4. 无 TP 且止损顺向位移 > 0（BNB 型误标分支）
    c4 = rpa.classify_exit_provenance(_syn_pos(reason="INITIAL_STOP_HIT", has_tp=False, move_pct=0.001))
    assert c4["cls"] == "PRE_TP_PROTECTIVE_STOP" and c4["is_true_initial_stop"] is False
    assert c4["corrected_reason"] == "PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL"

    # 5. 无 TP 且价格缺失导致 stop_move_pct=None：不抛 TypeError，保守兜底且非真初始止损
    for raw_r in ("INITIAL_STOP_HIT", "BREAKEVEN_STOP_HIT"):
        cm = rpa.classify_exit_provenance(_syn_pos(reason=raw_r, has_tp=False, move_pct=None))
        assert cm["cls"] in rpa.ALLOWED_CORRECTED_CLASSES
        assert cm["is_true_initial_stop"] is False
        assert cm["confidence"] == "LEGACY_FALLBACK"
        assert "stop_move_pct_missing" in cm["dual_track_note"]

    # 无 TP、位移 <= 0 的非空数值仍走原回退分支，.6f 格式化正常
    c6 = rpa.classify_exit_provenance(_syn_pos(reason="INITIAL_STOP_HIT", has_tp=False, move_pct=-0.005))
    assert c6["cls"] == "TRUE_INITIAL_STOP" and "-0.005000" in c6["dual_track_note"]


def test_ledger_isolation_passed_summary_and_cli_exit(tmp_path):
    rep = lia.compute_ledger_isolation(ROOT)
    assert rep["passed"] is True
    out_p = tmp_path / "ledger_ok.json"
    assert lia.main(["--root", str(ROOT), "--out", str(out_p)]) == 0
    obj = json.loads(out_p.read_text(encoding="utf-8"))
    assert obj["passed"] is True
    assert obj["cross_ledger_summed_equity"] is None


# ---------------------------------------------------------------- 20270102 独立复核回归测试


def test_fix_m18_null_metrics_empty_or_single_is_not_evaluated_never_false_pass():
    from scripts.analysis.opt20270101 import candidate_signals as cs

    labels = ["TREND_UP"] * 4 + ["TREND_DOWN"] * 4
    r_fwd = [0.012 + (0.0003 if (i % 4) < 2 else -0.0003) if labels[i] == "TREND_UP"
             else -0.012 + (0.0003 if (i % 4) < 2 else -0.0003) for i in range(len(labels))]
    # 强机制 planted 序列在 shift=4 时崩塌幅度远大于 delta_floor；但 null 样本数 0/1 不能构成 null 分布
    for n_null in (0, 1):
        res = cs.evaluate_a1_m18_series(labels, r_fwd, 2, n_null, 20270101, 1.0, 0.0005, null_block_size=8)
        assert res["m18_verdict"] == "NOT_EVALUATED", n_null
        assert f"m18_verdict={res['m18_verdict']}" == "m18_verdict=NOT_EVALUATED"
        assert res["reason_code"] == "INSUFFICIENT_NULL_SAMPLES"
        assert f"reason_code={res['reason_code']}" == "reason_code=INSUFFICIENT_NULL_SAMPLES"
        assert res["negative_control_caught"] is False
        assert f"negative_control_caught={str(res['negative_control_caught']).lower()}" == "negative_control_caught=false"
        assert res["n_null_effective"] == n_null
        assert res["metric_clean"] is not None and res["metric_shifted"] is not None
    good = cs.run_a1_m18_synthetic_control(
        {"ema_fast": 20, "ema_slow": 50, "atr_period": 14, "regime_atr_band": 0.5},
        shift_bars=2, n_null=20, seed=20270101, kappa=1.0, delta_floor=0.0005,
    )
    assert good["m18_verdict"] == "FAIL_EXPECTED_NEGATIVE_CONTROL" and good["negative_control_caught"] is True


def test_fix_ledger_isolation_cutoff_deterministic_and_self_consistent():
    rep1 = lia.compute_ledger_isolation(ROOT)
    rep2 = lia.compute_ledger_isolation(ROOT)
    assert rep1 == rep2
    assert rep1["passed"] is True
    for name, led in rep1["ledgers"].items():
        op = led["open_positions_at_cutoff"]
        assert op["open_positions_count_from_paper_positions_json"] == op["open_positions_from_paper_equity_json"], name
        assert "cutoff_filter_rule" in op and "paper_positions_json_live_file_count_not_used" not in op
        assert "CUTOFF" in op["cutoff_filter_rule"]
        snap = led["equity_snapshots_and_mtm"]["end_cutoff_snapshot"]
        assert isinstance(snap["on_disk_snapshot_is_pinned_cutoff"], bool)
        assert "on_disk_updated_at_if_any" not in snap
        assert rep1["passed_checks"][f"{name}_open_positions_at_cutoff_matches_equity_snapshot"] is True
    assert f"passed={str(rep1['passed']).lower()}" == "passed=true"
    health_rep = ROOT / "reports/research/20270101_health_state_separation.json"
    assert hashlib.sha256(health_rep.read_bytes()).hexdigest() == "e0539ce6a71cc17c8faa63047535f955b232284f5e3bd609857f4f0d49ea3c7b"


def test_fix_health_state_paper_trades_hash_is_cutoff_truncated_and_stable(tmp_path):
    from scripts.analysis.opt20270101 import health_state_separation as hss

    p = tmp_path / "paper_trades.jsonl"
    pre1 = json.dumps({"recorded_at": 1798787600, "event": "PAPER_OPEN", "position_id": "A"}) + "\n"
    pre2 = json.dumps({"recorded_at": 1798787700, "event": "PAPER_CLOSE", "position_id": "A"}) + "\n"
    post = json.dumps({"recorded_at": 1798842600, "event": "PAPER_OPEN", "position_id": "B"}) + "\n"
    p.write_bytes((pre1 + pre2 + post).encode("utf-8"))
    h1 = hss._paper_trades_sha256_upto_cutoff(p, 1798787700)
    assert h1 == hashlib.sha256((pre1 + pre2).encode("utf-8")).hexdigest()
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"recorded_at": 1798846200, "event": "PAPER_OPEN", "position_id": "C"}) + "\n")
    assert hss._paper_trades_sha256_upto_cutoff(p, 1798787700) == h1
    committed = json.loads((ROOT / "reports/research/20270101_health_state_separation.json").read_text(encoding="utf-8"))
    real = ROOT / "logs/2027-01/2027-01-01/paper_trades.jsonl"
    assert committed["input_files_sha256"]["logs/2027-01/2027-01-01/paper_trades.jsonl"] == hss._paper_trades_sha256_upto_cutoff(real, 1798787700)


def test_fix_fill_model_crosscheck_ignores_post_cutoff_kline_rows(tmp_path, monkeypatch):
    from scripts.analysis.opt20270101 import fill_model_stress as fms

    root = tmp_path
    d1 = root / "logs/2026-12/2026-12-24"
    d2 = root / "logs/2027-01/2027-01-02"
    d1.mkdir(parents=True)
    d2.mkdir(parents=True)
    pre_row = {"symbol": "AAAUSDT", "timestamp": 1798000500, "kline": {"timestamp": 1798000000, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}}
    post_row = {"symbol": "AAAUSDT", "timestamp": 1798870500, "kline": {"timestamp": 1798870000, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}}
    edge_row = {"symbol": "AAAUSDT", "timestamp": 1798787716, "kline": {"timestamp": 1798786500, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}}
    (d1 / "decisions.jsonl").write_text(json.dumps(pre_row) + "\n", encoding="utf-8")
    (d2 / "decisions.jsonl").write_text(json.dumps(post_row) + "\n", encoding="utf-8")
    (d1 / "decisions.jsonl").write_text(json.dumps(pre_row) + "\n" + json.dumps(edge_row) + "\n" + "{broken\n", encoding="utf-8")
    cj = root / fms.C_JSON_REL
    cj.parent.mkdir(parents=True)
    cj.write_text(json.dumps({"counterfactual_scenarios_W_all": {"stop_tight_0_75x__fixed_quantity": {"baseline_sum": 0.0}}}), encoding="utf-8")

    captured = {}

    def fake_simulate_exit(**kw):
        captured["bars"] = kw["bars"]
        return {"admin_net_full": 0.0}

    monkeypatch.setattr(fms, "simulate_exit", fake_simulate_exit)
    pos = {"symbol": "AAAUSDT", "position_id": "P1", "entry_time": 1798000000, "side": "LONG",
           "entry_price": 100.0, "quantity": 1.0, "stop_pct": 0.01}
    out = fms.aggregate_and_summarize_c_json_parity(root, [pos])
    assert [b["timestamp"] for b in captured["bars"]] == []
    assert out["logs_15m_baseline_admin_net_sum"] == 0.0


def test_fix_cutoff_reproduction_matches_sealed_f02_and_baseline_reproduced(baseline_full):
    rep = baseline_full
    assert rep["baseline_status"] == "BASELINE_REPRODUCED"
    assert f"baseline_status={rep['baseline_status']}" == "baseline_status=BASELINE_REPRODUCED"
    assert rep["isolated_reruns"]["c"]["out_sha256"] == "2d27d9f57e8a4068482e05d6ce78c304b85ec9eac7998b81a10639820091e2d7"
    assert rep["isolated_reruns"]["a_diff"]["unexpected_diff_paths"] == []
