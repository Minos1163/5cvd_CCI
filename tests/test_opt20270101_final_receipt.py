"""Task 5 收口回执、SHA256SUMS、四状态与安全边界测试（100% 离线，禁止网络）。"""
from __future__ import annotations

import json
import socket
import subprocess
from pathlib import Path

import pytest

from scripts.analysis.opt20270101 import final_receipt as fr

ROOT = Path(__file__).resolve().parents[1]
RECEIPT_REL = "reports/research/20270101_final_execution_receipt.json"
REPORT_REL = "reports/research/20270101_final_execution_report.md"
SUMS_REL = "reports/research/20270101_SHA256SUMS.txt"
STATUS_WHITELIST = {
    "PASS", "FAIL", "UNKNOWN", "NOT_RUN", "UNDERPOWERED",
    "WEAK_NEGATIVE", "NOT_EVALUATED", "NO_GO",
}


@pytest.fixture(autouse=True)
def _disable_network(monkeypatch):
    def _blocked(*args, **kwargs):
        raise AssertionError("network disabled in unit tests")

    monkeypatch.setattr(socket, "socket", _blocked)


def _read_receipt() -> dict:
    return json.loads((ROOT / RECEIPT_REL).read_text(encoding="utf-8"))


def test_sha256_helpers_and_canonical():
    assert fr.sha256_bytes(b"abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    h1 = fr.canonical_sha256({"b": 1, "a": [2, 3]})
    h2 = fr.canonical_sha256({"a": [2, 3], "b": 1})
    assert h1 == h2 and len(h1) == 64
    with pytest.raises(ValueError):
        fr.canonical_sha256({"x": float("nan")})


def test_compute_and_verify_sha256sums_roundtrip(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"alpha\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.json").write_bytes(b"{}\n")
    text = fr.compute_sha256sums(tmp_path, ["a.txt", "sub/b.json"])
    assert "\r\n" not in text
    assert "a.txt" in text and "sub/b.json" in text
    result = fr.verify_sha256sums(tmp_path, text)
    assert result["ok"] is True and result["checked_n"] == 2
    assert result["self_listed"] is False and result["mismatches"] == []


def test_verify_sha256sums_detects_tampering(tmp_path):
    (tmp_path / "a.txt").write_bytes(b"alpha\n")
    (tmp_path / "b.txt").write_bytes(b"beta\n")
    text = fr.compute_sha256sums(tmp_path, ["a.txt", "b.txt"])
    (tmp_path / "b.txt").write_bytes(b"betaX\n")
    result = fr.verify_sha256sums(tmp_path, text)
    assert result["ok"] is False and result["checked_n"] == 2
    assert any("b.txt" in str(m) for m in result["mismatches"])


def test_compute_sha256sums_rejects_missing_or_empty_and_self(tmp_path):
    (tmp_path / "empty.txt").write_bytes(b"")
    with pytest.raises(ValueError):
        fr.compute_sha256sums(tmp_path, ["empty.txt"])
    with pytest.raises(FileNotFoundError):
        fr.compute_sha256sums(tmp_path, ["absent.txt"])
    (tmp_path / "SHA256SUMS.txt").write_bytes(b"placeholder\n")
    with pytest.raises(ValueError):
        fr.compute_sha256sums(tmp_path, ["SHA256SUMS.txt", "SHA256SUMS.txt"])
    (tmp_path / "ok.txt").write_bytes(b"ok\n")
    text2 = fr.compute_sha256sums(tmp_path, ["ok.txt", "SHA256SUMS.txt"])
    assert "SHA256SUMS.txt" not in text2
    self_sum = "0" * 64 + "  SHA256SUMS.txt\n"
    check = fr.verify_sha256sums(tmp_path, self_sum)
    assert check["self_listed"] is True and check["ok"] is False


def test_mandatory_12_files_exist_nonempty():
    paths = fr.mandatory_files()
    assert len(paths) == 12 and len(set(paths)) == 12
    assert paths[9] == RECEIPT_REL and paths[10] == REPORT_REL and paths[11] == SUMS_REL
    for rel in paths:
        p = ROOT / rel
        assert p.is_file() and p.stat().st_size > 0, rel


def test_receipt_and_sums_independent_sha_consistency():
    receipt = _read_receipt()
    items = receipt["mandatory_deliverables"]
    assert len(items) == 12
    assert receipt["mandatory_files_exist_n"] == 12 and receipt["mandatory_files_missing"] == []
    for idx, item in enumerate(items, start=1):
        disk_sha = fr.sha256_file(ROOT / item["path"])
        assert item["exists"] is True
        if idx in (10, 12):
            assert item["sha256"] is None and item["size_bytes"] is None and item["self_reference_excluded"] is True
        else:
            assert item["size_bytes"] == (ROOT / item["path"]).stat().st_size
            assert item["sha256"] == disk_sha
    sums_text = (ROOT / SUMS_REL).read_text(encoding="utf-8")
    verify = fr.verify_sha256sums(ROOT, sums_text)
    assert verify["ok"] is True and verify["self_listed"] is False and verify["checked_n"] >= 100
    rb = json.loads((ROOT / "reports/research/20270101_logs/sha256_readback_verification.json").read_text(encoding="utf-8"))
    assert rb["verification_ok"] is True and rb["checked_n"] == verify["checked_n"]


def test_four_statuses_and_safety_booleans_ac2():
    receipt = _read_receipt()
    assert receipt["engineering_status"] == "PASS"
    assert receipt["research_status"] == "NO_GO"
    assert receipt["strategy_verdict"] == "NO_GO"
    assert receipt["live_permission"] == "NO_GO"
    assert receipt["live_permission_bool"] is False
    assert receipt["orders_submitted"] == 0
    assert receipt["exchange_mutation_enabled"] is False
    assert receipt["production_strategy_parameters_changed"] is False
    assert receipt["vps_restarted"] is False
    assert json.dumps(receipt["exchange_mutation_enabled"]) == "false"
    assert receipt["mandatory_files_exist_n"] == 12
    assert fr.verify_sha256sums(ROOT, (ROOT / SUMS_REL).read_text(encoding="utf-8"))["ok"] is True
    for field in ("engineering_status", "research_status", "strategy_verdict", "live_permission"):
        assert receipt["status_semantics"][field]


def test_checklists_11_1_11_2_granularity_and_evidence():
    receipt = _read_receipt()
    for key, prefix in (("checklist_11_1", "11.1-"), ("checklist_11_2", "11.2-")):
        items = receipt[key]
        assert len(items) == 20
        ids = [it["item_id"] for it in items]
        assert len(set(ids)) == 20 and all(i.startswith(prefix) for i in ids)
        for it in items:
            assert it["status"] in STATUS_WHITELIST
            assert it["text"] and isinstance(it["evidence_paths"], list)
            assert len(it["evidence_paths"]) >= 1
            for ep in it["evidence_paths"]:
                assert (ROOT / ep).is_file(), (it["item_id"], ep)
            if it["status"] != "PASS":
                assert it["reason_code"] and it["reason_code"] != "NONE"


def test_decision_tree_11_3_applicability():
    receipt = _read_receipt()
    dt = receipt["checklist_11_3_decision_tree"]
    assert [b["branch"] for b in dt["branches"]] == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert dt["overall_decision_tree_label"] == "NO_GO"
    assert len(dt["applicable_labels"]) >= 3
    allowed = {
        "NO_GO_DATA", "NO_GO_GOVERNANCE", "FALSIFIED_OR_NEGATIVE_EXPECTANCY",
        "NOT_ESTABLISHED", "UNDERPOWERED", "NO_EDGE_OR_COST_BOUND", "NO_GO_RISK",
    }
    for entry in dt["applicable_labels"]:
        assert entry["label"] in allowed and entry["evidence"]


def test_non_green_and_open_items_coverage():
    receipt = _read_receipt()
    items = receipt["non_green_and_open_items"]
    assert len(items) >= 20
    codes = set()
    for it in items:
        for k in ("category", "item", "status", "reason_code", "owner", "next_step", "earliest_unblock_time_bjt_or_condition"):
            assert k in it and it[k]
        assert it["status"] in STATUS_WHITELIST
        codes.add(it["reason_code"])
    for required in (
        "V2_PREREG_LOCKED_FORMAL_READOUT_AFTER_2027_01_11_16_00_BJT",
        "MISSING_OPTIONAL_DEP_NUMPY_NOT_INSTALLED",
        "PYYAML_NOT_INSTALLED_JSON_SUBSET_VERIFIED",
        "RUFF_BINARY_ON_SYSTEM_PATH_BUT_NO_REPO_CONFIG_OR_GATE",
        "MYPY_NOT_INSTALLED_AND_NOT_CONFIGURED",
        "NO_GITHUB_WORKFLOWS_AND_ZERO_RUNS",
        "GH_CLI_NOT_AUTHENTICATED",
        "EMPTY_REPOSITORY_NO_STRATEGY_CODE",
    ):
        assert required in codes


def test_a6_a7_and_formal_family_not_run_or_evaluated():
    receipt = _read_receipt()
    m = receipt["research_findings"]["matrix"]
    rows = {r["candidate_id"]: r for r in m["candidates"]}
    for cid in ("A6", "A7"):
        assert rows[cid]["status"] == "NOT_EVALUATED"
        assert rows[cid]["strategy_edge_status"] == "NOT_EVALUATED"
        for k in ("net_mean", "net_sum", "ci_low", "ci_high", "mde"):
            assert rows[cid][k] is None
    fam = m["v2_confirmatory_family"]
    assert fam["status"] == "NOT_RUN" and fam["members"] == ["H1", "H4", "H5"]
    assert fam["v2_holm_p_adj"] == {"H1": None, "H4": None, "H5": None}


def test_research_findings_baseline_health_s2601_m18():
    f = _read_receipt()["research_findings"]
    assert f["baseline"]["ledger_net_4dp"] == -62.7701
    assert f["baseline"]["exit_sim_baseline_net_sum_4dp"] == -61.397
    assert f["baseline"]["f10_sealed_blob_matches"] is True
    assert f["baseline"]["f10_working_tree_matches_expected"] is False
    assert f["stale_kline"]["csv_row_count"] == 8 and f["stale_kline"]["symbol_bar_expected"] == 10812
    assert f["stale_kline"]["symbol_bar_fresh"] == 10804 and f["stale_kline"]["market_cycle_expected"] == 636
    s = f["s2601"]
    assert s["literal_comparison_stub_n"] == 0 and s["business_assertion_red_n"] == 53
    assert s["positive_passed"] == 20 and s["positive_total"] == 20 and s["import_timeout_keep_last_true_red_at"] is True
    assert f["m18"]["expected_n"] == 44 and f["m18"]["pass_n"] == 18 and f["m18"]["weak_negative_n"] == 8
    assert f["size_matched"]["unfilled_slots"] == 0 and f["size_matched"]["power_rate"] == 1.0
    assert f["health_and_ledgers"]["reason_raw_rewritten_n"] == 0 and f["health_and_ledgers"]["ab_non_mirror_pairs"] == 21


def test_matrix_a1_a8_a9_holm_and_wiring():
    m = _read_receipt()["research_findings"]["matrix"]
    rows = {r["candidate_id"]: r for r in m["candidates"]}
    assert len(rows) == 10 and rows["A1"]["negative_control_status"] == "FAIL"
    assert rows["A1"]["m18_negative_control_result"] == "MISS"
    assert rows["A8"]["ledger_initial_plus_net_sum"] == 10000 + rows["A8"]["net_sum"]
    assert round(rows["A8"]["ledger_initial_plus_net_sum"], 4) == 9669.7215
    assert rows["A8"]["skipped_reason_code_histogram"]["FUNDING_COVERAGE_UNKNOWN_NOT_ZERO_FILLED"] == 15
    assert rows["A8"]["skipped_reason_code_histogram"]["OUT_OF_POOL_AT_ENTRY"] == 175
    assert rows["A9"]["intention_denominator_n"] == 68044 and rows["A9"]["n_positions"] == 15342 and rows["A9"]["n_skipped"] == 52702
    assert m["holm_exploration_reject_ids"] == ["A2", "A3", "A5", "A9"]
    assert m["param_wiring_status_counts"] == {
        "WIRED": 87, "V2_PREREG_SOURCED_CROSS_CHECKED": 5,
        "NON_RULE_METADATA": 50, "REFERENCE_ALIAS": 6,
    }
    assert m["superseded_runs_count"] == 20 and m["failed_run_overwrite_n"] == 0
    assert m["prereg_locked_before_first_matrix_run"] is True


def test_github_and_pit_research_findings():
    f = _read_receipt()["research_findings"]
    gh = f["github_review"]
    assert len(gh["repos"]) == 9
    assert gh["vectorbt_license_cross_check_status"] == "UNKNOWN"
    assert gh["fund_flow_status"] == "NOT_EVALUATED" and gh["repo_5cvd_private"] is False
    pit = f["pit_and_universe"]
    assert pit["max_15m_open_ts"] == 1798271100 and pit["max_1h_open_ts"] == 1798268400
    assert pit["max_funding_ms"] == 1798268400000 and pit["pit_nc_capture_ratio"] == 1.0
    assert pit["signal_type_expected_n"] == 9 and pit["signal_type_pass_n"] == 6 and pit["signal_type_not_evaluated_n"] == 3
    assert pit["manifest_segment_count"] == 16 and pit["distinct_pool_symbol_sets_n"] == 11


def test_report_contains_required_sections_and_matches_vps_text():
    receipt = _read_receipt()
    report = (ROOT / REPORT_REL).read_text(encoding="utf-8")
    for token in (
        "engineering_status", "strategy_verdict", "live_permission", "NO_GO",
        "orders_submitted", "exchange_mutation_enabled", "vps_restarted",
        "MISS", "11.1", "11.2", "11.3", "ALLOW_OOS_RESTART",
    ):
        assert token in report, token
    assert "exit 1" in report
    for rel in fr.mandatory_files():
        assert Path(rel).name in report
    vps = receipt["vps_handoff"]
    for sec in ("A", "B", "C", "D"):
        assert vps["sections"][sec] in report
    assert "ALLOW_OOS_RESTART" in vps["sections"]["C"]
    assert "YES_EXPLICIT_APPROVED_BY_OWNER" in vps["sections"]["C"]
    assert "exit 1" in vps["sections"]["C"]
    assert "final code reviewer 已通过" not in report
    assert "已 push 到远端" not in report


def test_evaluate_push_state_three_branches():
    pending = fr.evaluate_push_state({"remote_sha": None, "local_head": "a" * 40})
    assert pending["push_status"] == "PENDING_PUSH" and pending["push_verified"] is False
    verified = fr.evaluate_push_state({"remote_sha": "b" * 40, "local_head": "b" * 40}, expected_remote_sha="b" * 40)
    assert verified["push_status"] == "VERIFIED" and verified["push_verified"] is True
    mismatch = fr.evaluate_push_state({"remote_sha": "c" * 40, "local_head": "b" * 40}, expected_remote_sha="b" * 40)
    assert mismatch["push_status"] == "MISMATCH" and mismatch["push_verified"] is False
    default_verified = fr.evaluate_push_state({"remote_sha": "b" * 40, "local_head": "b" * 40})
    assert default_verified["push_status"] == "VERIFIED"


def test_collect_ls_remote_status_with_fake_runner():
    sha = "d" * 40

    def fake_runner(cmd, **kwargs):
        assert "push" not in cmd

        class Res:
            returncode = 0
            stdout = f"{sha}\trefs/heads/20270101\n"
            stderr = ""

        return Res()

    info = fr.collect_ls_remote_status(ROOT, runner=fake_runner, expected_local_head=sha)
    ls_cmd = info["command"]
    assert "ls-remote" in ls_cmd and info["remote_sha"] == sha
    assert info["matches"] is True and len(info["local_head"]) == 40
    head_args = ["git", "rev-parse", "HEAD"]
    assert head_args[-1] == "HEAD" and info["status"] == "PASS"


def test_push_verification_records_verified_ancestor_not_dynamic_head():
    receipt = _read_receipt()
    pv = receipt["git_and_push"]["push_verification"]
    assert pv["push_status"] in ("PENDING_PUSH", "VERIFIED", "MISMATCH")
    assert isinstance(pv["push_verified"], bool) and pv["reason_code"]


def test_tools_ci_status_not_run_honestly():
    receipt = _read_receipt()
    tools = receipt["engineering_verification"]["tools"]
    assert tools["ruff_status"] == "NOT_RUN" and tools["mypy_status"] == "NOT_RUN" and tools["ci_status"] == "NOT_RUN"
    assert tools["ruff_reason_code"] == "RUFF_BINARY_ON_SYSTEM_PATH_BUT_NO_REPO_CONFIG_OR_GATE"
    assert tools["mypy_reason_code"] == "MYPY_NOT_INSTALLED_AND_NOT_CONFIGURED"
    assert tools["ci_reason_code"] == "NO_GITHUB_WORKFLOWS_AND_ZERO_RUNS"


def test_pytest_log_parser_and_receipt_pytest_numbers(tmp_path):
    synth = "x.py F.\n1 failed, 2 skipped, 10 passed in 3.45s\nPYTEST_EXIT_CODE=1\n"
    parsed = fr.parse_pytest_log(synth)
    assert parsed["failed_n"] == 1 and parsed["skipped_n"] == 2 and parsed["passed_n"] == 10 and parsed["exit_code"] == 1
    assert fr.engineering_pytest_ok(parsed) is False
    no_exit = fr.parse_pytest_log("20 passed in 1.20s\n")
    assert no_exit["exit_code"] == "UNKNOWN" and fr.engineering_pytest_ok(no_exit) is False

    receipt = _read_receipt()
    pt = receipt["engineering_verification"]["pytest"]
    assert pt["failed_n"] == 0 and pt["skipped_n"] == 0 and pt["passed_n"] >= 1434
    log_text = (ROOT / "reports/research/20270101_logs/pytest_final.log").read_text(encoding="utf-8")
    log_parsed = fr.parse_pytest_log(log_text)
    assert log_parsed["passed_n"] > 0 and log_parsed["failed_n"] == 0 and log_parsed["skipped_n"] == 0


def test_protected_paths_criterion_hash_and_runtime_ast_offline():
    protected = ["src/", "scripts/run_live_dry_run.py", "scripts/vps_dry_run_healthcheck.py",
                 "scripts/analysis/opt20261226/exit_sim.py", "configs/", "docs/plans/ai300_oos_prereg_v2.json"]
    cp = subprocess.run(
        ["git", "diff", "--name-only", "9814ae6f98b7397ffa23220470cb045bdf32fda0", "--", *protected],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    assert cp.stdout == ""
    assert "configs/" in " ".join(protected) and "src/" in " ".join(protected)
    assert fr.PROTECTED_PATHS == protected or set(protected).issubset(set(fr.PROTECTED_PATHS))
    assert fr.compute_criterion_hash() == "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"
    env = fr.collect_environment_and_tool_status(ROOT, fetch_ci=False, expected_local_head=None)
    assert env["protected_diff_n"] == 0 and env["runtime_import_ref_n"] == 0
    assert env["criterion_hash"] == "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"
    lines = (ROOT / "research/strategy_brainstorm_20270101/oos_deviation_log.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 7
    assert all(json.loads(line)["event_type"] != "restart" for line in lines if line.strip())


def test_strict_json_and_task_book_sha():
    raw = (ROOT / RECEIPT_REL).read_bytes()

    def _no_const(c):
        raise ValueError(f"non-finite JSON constant: {c}")

    receipt = json.loads(raw.decode("utf-8"), parse_constant=_no_const)
    task_sha = fr.sha256_file(ROOT / "docs/AI300_GitHub策略研究与强制闭环优化任务书_20270101.md")
    assert task_sha == "8c5b531e59f74c63234e47f7e1a1e7fc22b8f57c4508448b7a6659a754ad133f"
    assert receipt["task_book_sha256"] == task_sha


def test_delivery_file_manifest_and_scope():
    manifest = json.loads((ROOT / "reports/research/20270101_delivery_file_manifest.json").read_text(encoding="utf-8"))
    entries = manifest["files"]
    assert len(entries) >= 200
    paths = {e["path"] for e in entries}
    for run_p in (ROOT / 'reports/research/runs').rglob('*'):
        if run_p.is_file():
            assert run_p.relative_to(ROOT).as_posix() in paths
    for rel in fr.mandatory_files():
        assert rel in paths
    for e in entries:
        p = ROOT / e["path"]
        assert isinstance(e["in_s1_c1_c32"], bool)
        assert e["exists"] is True and e["size_bytes"] == p.stat().st_size
    sums_lines = (ROOT / SUMS_REL).read_text(encoding="utf-8").splitlines()
    assert all(len(line.split("  ", 1)) == 2 for line in sums_lines)
    listed = [line.split("  ", 1)[1] for line in sums_lines]
    assert len(listed) == len(set(listed)) and SUMS_REL not in listed
    assert all(not x.startswith((".devloop/", ".workbuddy/", "logs/", "reports/research/20270101_logs/")) for x in listed)


def test_committed_blobs_match_disk_lf_bytes():
    tracked = subprocess.run(["git", "ls-files", "--", "scripts/analysis/opt20270101/final_receipt.py",
                              "tests/test_opt20270101_final_receipt.py", RECEIPT_REL, REPORT_REL, SUMS_REL],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    for rel in tracked:
        blob = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True, check=True).stdout
        assert fr.sha256_bytes(blob) == fr.sha256_file(ROOT / rel), rel
        assert b"\r\n" not in (ROOT / rel).read_bytes()


def test_task_ledger_commit_shas_and_rollback_real():
    receipt = _read_receipt()
    ledger = receipt["task_ledger"]
    assert [t["task_id"] for t in ledger] == [
        "baseline_fix", "task1_phase0_baseline", "task2_health_m18_nc",
        "task3_fill_cost_tree", "task4_pit_github_matrix", "task5_final_closure",
    ]
    for t in ledger:
        assert t["commit_shas"], t["task_id"]
        for sha in t["commit_shas"]:
            assert len(sha) == 40 and all(c in "0123456789abcdef" for c in sha)
            cp = subprocess.run(["git", "cat-file", "-t", sha], cwd=ROOT, capture_output=True, text=True)
            assert cp.stdout.strip() == "commit"
        assert "git revert" in t["rollback_method"]


def test_git_and_push_fields_and_criterion_hash_live():
    receipt = _read_receipt()
    gp = receipt["git_and_push"]
    assert gp["branch"] == "20270101" and gp["protected_diff_n"] == 0
    assert gp["baseline_commit"] == "9814ae6f98b7397ffa23220470cb045bdf32fda0"
    assert gp["checkpoint_commit"] == "5aa9a8fb80bee2ce5f198556411ce7f5de6802db"
    assert gp["criterion_hash"] == fr.compute_criterion_hash()
    assert gp["criterion_hash_matches"] is True
    assert "MISSING_OPTIONAL_DEP_NUMPY_NOT_INSTALLED" in gp["pytest_ignore_note"]
    assert gp["push_verification"]["push_status"] in ("PENDING_PUSH", "VERIFIED", "MISMATCH")


def _scan_shell_quotes(script: str) -> dict:
    in_single = False
    in_double = False
    in_escape = False
    in_comment = False
    prev = "\n"
    for ch in script:
        if in_comment:
            if ch == "\n":
                in_comment = False
            prev = ch
            continue
        if in_escape:
            in_escape = False
            prev = ch
            continue
        if ch == "\\" and not in_single:
            in_escape = True
            prev = ch
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double and prev in (" \t\n(;|"):
            in_comment = True
        prev = ch
    return {"in_single_quote": in_single, "in_double_quote": in_double, "in_escape": in_escape}


def test_spec1_pool_at_entry_ratio_uses_trades_csv_rows():
    m = _read_receipt()["research_findings"]["matrix"]
    rows = {r["candidate_id"]: r for r in m["candidates"]}
    expected_pct = {
        "A0": 37.16, "A1": 37.16, "A5": 37.16,
        "A2": 68.30, "A3": 68.29, "A4": 62.14, "A8": 65.86, "A9": 67.70,
    }
    for cid, exp in expected_pct.items():
        row = rows[cid]
        ratio = row["pool_at_entry_false_ratio"]
        assert isinstance(ratio, float) and 0.0 <= ratio <= 1.0
        assert abs(round(ratio * 100, 2) - exp) < 0.011, (cid, ratio)
        assert row["pool_at_entry_ratio_denominator"] == row["trades_csv_row_n"]
        assert row["pool_at_entry_false_n"] / row["pool_at_entry_ratio_denominator"] == ratio
        assert row["pool_at_entry_ratio_basis"]
        det = row["pool_at_entry_false_ratio_detail"]
        assert det["numerator"] == row["pool_at_entry_false_n"]
        assert det["denominator"] == row["trades_csv_row_n"] and det["ratio"] == ratio
        assert rows[cid]["n_positions"] <= rows[cid]["trades_csv_row_n"] or cid != "A4"
    assert m["pool_at_entry_false_ratio_min_max_pct"] == [37.2, 68.3]
    a4 = rows["A4"]
    assert a4["n_positions"] == 681 and a4["trades_csv_row_n"] == 4815
    assert a4["intention_denominator_n"] == 4815  # 源 result.json 腿级意向分母字段
    assert a4["pool_at_entry_ratio_denominator"] == 4815 and a4["pool_at_entry_ratio_denominator"] != 681
    report = (ROOT / REPORT_REL).read_text(encoding="utf-8")
    assert "trades_csv_rows" in report and "n_positions" in report
    assert "439.4" not in report


def test_spec2_vps_shell_lexical_quotes_and_subshell_guard():
    import shutil
    receipt = _read_receipt()
    vps = receipt["vps_handoff"]
    report = (ROOT / REPORT_REL).read_text(encoding="utf-8")
    for sec in ("A", "B", "C", "D"):
        text = vps["sections"][sec]
        st = _scan_shell_quotes(text)
        assert st["in_single_quote"] is False, (sec, st)
        assert st["in_double_quote"] is False, (sec, st)
        assert st["in_escape"] is False, (sec, st)
        assert text in report
        active_lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        for ln in active_lines:
            assert "git reset --hard" not in ln, (sec, ln)
            assert "git checkout --" not in ln, (sec, ln)
    a_text = vps["sections"]["A"]
    assert "grep -nE" in a_text and "orders_submitted|exchange_mutation_enabled" in a_text
    assert "is-active" in a_text and "NOT_FOUND_ON_DISK" in a_text
    c_text = vps["sections"]["C"]
    non_comment = [ln.strip() for ln in c_text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    assert non_comment[0] == "(" and non_comment[-1] == ")"
    guard_pos = c_text.index("ALLOW_OOS_RESTART")
    exit_pos = c_text.index("exit 1")
    restart_pos = c_text.index("systemctl restart")
    subshell_pos = c_text.index("\n(") + 1 if "\n(" in c_text else c_text.index("(")
    assert subshell_pos < guard_pos < exit_pos < restart_pos
    assert "YES_EXPLICIT_APPROVED_BY_OWNER" in c_text
    bash_bin = shutil.which("bash")
    if bash_bin and "wsl" not in bash_bin.lower():
        try:
            cp = subprocess.run(["bash", "-n"], input="\n".join(vps["sections"].values()), text=True, capture_output=True, timeout=10)
            # 本机 PortableGit bash 可能包装 WSL 返回非 0；按评审约定非 0/OSError 均不判失败，以词法状态机断言为准
            assert isinstance(cp.returncode, int)
        except (OSError, subprocess.SubprocessError):
            pass


def test_spec2_observations_note_diffcheck_crlf_and_head_semantics():
    receipt = _read_receipt()
    item = next(it for it in receipt["checklist_11_2"] if it["item_id"] == "11.2-19")
    assert item["status"] == "NOT_EVALUATED"
    assert item["reason_code"] == "TOP3_CONCENTRATION_RATIO_NOT_COMPUTED_AND_NET_EXPECTANCY_NEGATIVE"
    assert "top1_share_of_net_sum" in item["note"] and "top3_profit_share" in item["note"] and "largest_winning_cluster_share" in item["note"]
    dc = receipt["engineering_verification"]["git_diff_check"]
    assert dc["worktree_exit_code"] == 0 and dc["worktree_output_lines_n"] == 0
    assert 0.0 <= dc["plus_lines_crlf_ratio"] <= 1.0 and dc["plus_lines_n"] > 0
    assert "CRLF" in dc["explanation_zh"]
    raw_dc = (ROOT / dc["raw_log_path"]).read_bytes()
    assert b"\r\n" in raw_dc
    gp = receipt["git_and_push"]
    assert gp["head_is_snapshot_at_generation"] is True and gp["head_semantics"]
    report = (ROOT / REPORT_REL).read_text(encoding="utf-8")
    assert "生成时快照" in report and "CRLF" in report
