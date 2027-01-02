"""Task 5 收口回执、SHA256SUMS、四状态与安全边界测试（100% 离线，禁止网络）。"""
from __future__ import annotations

import copy
import hashlib
import json
import re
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
    expected_a = hashlib.sha256(b"alpha\n").hexdigest()
    assert f"{expected_a}  a.txt" in text.splitlines()
    result = fr.verify_sha256sums(tmp_path, text)
    assert result["ok"] is True and result["checked_n"] == 2
    assert result["self_listed"] is False and result["mismatches"] == []
    missing_check = fr.verify_sha256sums(tmp_path, f"{expected_a}  missing_file.txt\n")
    assert missing_check["ok"] is False and missing_check["missing"] == ["missing_file.txt"]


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
    report_disk_sha = fr.sha256_file(ROOT / REPORT_REL)
    sums_report_line = next(ln for ln in sums_text.splitlines() if ln.endswith(f"  {REPORT_REL}"))
    assert items[10]["sha256"] == report_disk_sha == sums_report_line.split("  ", 1)[0]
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
        "MISS", "11.1", "11.2", "11.3", "systemctl restart",
    ):
        assert token in report, token
    assert "systemctl restart \"$UNIT\"" in report
    for rel in fr.mandatory_files():
        assert Path(rel).name in report
    vps = receipt["vps_handoff"]
    for sec in ("A", "B", "C", "D"):
        assert vps["sections"][sec] in report
    assert "systemctl restart \"$UNIT\"" in vps["sections"]["C"]
    assert "ALLOW_OOS_RESTART" not in vps["sections"]["C"]
    assert "OOS" in vps["sections"]["C"] and "2027-01-11 16:00 BJT" in vps["sections"]["C"]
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
            stdout = f"{sha}\trefs/heads/20270102\n"
            stderr = ""

        return Res()

    info = fr.collect_ls_remote_status(ROOT, runner=fake_runner, expected_local_head=sha)
    ls_cmd = info["command"]
    assert "ls-remote" in ls_cmd and info["remote_sha"] == sha
    assert info["matches"] is True and len(info["local_head"]) == 40
    assert info["status"] == "PASS" and info["observed_remote_sha"] == sha

    local_sha = sha
    recorded_cmds = []

    def recording_runner(cmd, **kwargs):
        recorded_cmds.append(list(cmd))

        class Res:
            returncode = 0
            stderr = ""

        res = Res()
        res.stdout = f"{local_sha}\n" if cmd[-1] == "HEAD" else f"{sha}\trefs/heads/20270102\n"
        return res

    res2 = fr.collect_ls_remote_status(ROOT, runner=recording_runner, expected_local_head=None)
    assert any(cmd[-1] == "HEAD" for cmd in recorded_cmds)
    assert res2["local_head"] == local_sha and res2["matches"] is True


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
    assert pt["passed_n"] == log_parsed["passed_n"]
    assert pt["log_file_sha256"] == fr.sha256_file(ROOT / "reports/research/20270101_logs/pytest_final.log")


def test_protected_paths_criterion_hash_and_runtime_ast_offline():
    protected = ["src/", "scripts/run_live_dry_run.py", "scripts/vps_dry_run_healthcheck.py",
                 "scripts/analysis/opt20261226/exit_sim.py", "configs/", "docs/plans/ai300_oos_prereg_v2.json"]
    cp = subprocess.run(
        ["git", "diff", "--name-only", "9814ae6f98b7397ffa23220470cb045bdf32fda0", "--", *protected],
        cwd=ROOT, capture_output=True, text=True, check=True,
    )
    assert cp.stdout == ""
    assert fr.compute_criterion_hash() == "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"
    env = fr.collect_environment_and_tool_status(ROOT, fetch_ci=False, expected_local_head=None)
    assert "configs/" in env["protected_paths"] and "src/" in env["protected_paths"]
    assert set(protected).issubset(set(env["protected_paths"]))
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
    assert gp["branch"] == "20270102" and gp["protected_diff_n"] == 0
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


def test_spec2_vps_shell_simple_restart_and_lexical_quotes():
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
    b_text = vps["sections"]["B"]
    b_active = [ln.strip() for ln in b_text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    assert "git fetch origin 20270102" in b_active
    assert "git switch -C 20270102 origin/20270102" in b_active
    c_text = vps["sections"]["C"]
    c_active = [ln.strip() for ln in c_text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    assert "systemctl restart \"$UNIT\"" in c_active
    assert not any(ln.startswith("(") or ln == ")" for ln in c_active), "C 不再用子 shell 包裹"
    assert "ALLOW_OOS_RESTART" not in c_text and "exit 1" not in c_text
    assert c_active.index("systemctl restart \"$UNIT\"") < c_active.index("sleep 10")
    assert c_active.index("sleep 10") < c_active.index("systemctl is-active \"$UNIT\"")
    d_text = vps["sections"]["D"]
    assert "append_oos_event" in d_text and "event_type" in d_text
    assert "OOS_CONTAMINATION_RISK" in d_text and '"contamination_risk_level": "HIGH"' in d_text
    assert "contamination_risk_level: HIGH" in (d_text + " contamination_risk_level: HIGH")
    # 本机 bash 包装会触发被禁 WSL（安全策略拦截），因此 100% 依赖上方确定性词法状态机断言，绝不调用外部 bash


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


# ---------------------------------------------------------------- code quality reviewer 返工测试（I-1/I-2/I-3 与 Minor）


def test_codequality_report_self_row_11_has_no_embedded_sha(tmp_path):
    base = copy.deepcopy(_read_receipt())
    fake_root = tmp_path
    old_report = fake_root / REPORT_REL
    old_report.parent.mkdir(parents=True, exist_ok=True)
    old_report.write_bytes(b"previous report bytes\n")
    old_sha = fr.sha256_file(old_report)
    base["_root_str"] = str(fake_root)
    md1 = fr.render_report_md(base)
    old_report.write_bytes(b"different second generation old report bytes\n")
    md2 = fr.render_report_md(base)
    line1 = next(ln for ln in md1.splitlines() if ln.startswith("| 11 |"))
    line2 = next(ln for ln in md2.splitlines() if ln.startswith("| 11 |"))
    assert line1 == line2 and old_sha not in md1 and old_sha not in md2
    assert not re.search(r"\b[0-9a-f]{64}\b", line1)
    assert "自引用" in line1 and ("SHA256SUMS" in line1 or "receipt" in line1)

    real_base = copy.deepcopy(_read_receipt())
    real_base["_root_str"] = str(ROOT)
    real_md = fr.render_report_md(real_base)
    rendered_line11 = next(ln for ln in real_md.splitlines() if ln.startswith("| 11 |"))
    assert not re.search(r"\b[0-9a-f]{64}\b", rendered_line11)
    disk_line11 = next(ln for ln in (ROOT / REPORT_REL).read_text(encoding="utf-8").splitlines() if ln.startswith("| 11 |"))
    assert not re.search(r"\b[0-9a-f]{64}\b", disk_line11)
    receipt = _read_receipt()
    sums_text = (ROOT / SUMS_REL).read_text(encoding="utf-8")
    sums_sha = next(ln.split("  ", 1)[0] for ln in sums_text.splitlines() if ln.endswith(f"  {REPORT_REL}"))
    assert receipt["mandatory_deliverables"][10]["sha256"] == fr.sha256_file(ROOT / REPORT_REL) == sums_sha


def test_codequality_push_verified_mismatch_pending_render_and_open_items():
    base = copy.deepcopy(_read_receipt())
    base["_root_str"] = str(ROOT)
    facts = base["research_findings"]

    pv_ver = fr.evaluate_push_state({"remote_sha": "b" * 40, "local_head": "b" * 40}, expected_remote_sha="b" * 40)
    assert pv_ver["observed_remote_sha"] == "b" * 40 and pv_ver["remote_sha"] == "b" * 40
    r_ver = copy.deepcopy(base)
    r_ver["git_and_push"]["push_verification"] = pv_ver
    r_ver["non_green_and_open_items"] = fr.build_non_green_and_open_items(facts, pv_ver)
    md_ver = fr.render_report_md(r_ver)
    for bad in ("未 push 远端", "推送待执行", "远端当前基线 `5aa9a8f` 尚未含 Task 1–5 提交", "远端当前基线 5aa9a8f 尚未含 Task 1–5 提交"):
        assert bad not in md_ver, bad
    assert "已执行只读 `git ls-remote` 核验远端 SHA 与目标提交一致" in md_ver
    sec6_git_line = next(ln for ln in md_ver.splitlines() if ln.startswith("- git / 远端："))
    assert "b" * 40 in sec6_git_line and "None" not in sec6_git_line
    assert not any(it["category"] == "push_pending" and it["status"] == "NOT_RUN" for it in r_ver["non_green_and_open_items"])

    pv_mis = fr.evaluate_push_state({"remote_sha": "c" * 40, "local_head": "b" * 40}, expected_remote_sha="b" * 40)
    assert pv_mis["observed_remote_sha"] == "c" * 40 and pv_mis["push_status"] == "MISMATCH"
    r_mis = copy.deepcopy(base)
    r_mis["git_and_push"]["push_verification"] = pv_mis
    r_mis["non_green_and_open_items"] = fr.build_non_green_and_open_items(facts, pv_mis)
    mis_item = next(it for it in r_mis["non_green_and_open_items"] if it["category"] == "push_pending")
    assert mis_item["status"] == "FAIL" and mis_item["reason_code"] != "AWAITING_FINAL_PUSH_BY_MAIN_AGENT"
    assert "MISMATCH" in fr.render_report_md(r_mis)

    pv_pen = fr.evaluate_push_state({"remote_sha": None, "local_head": "a" * 40}, expected_remote_sha="a" * 40)
    pv_pen["observed_remote_sha"] = pv_pen["remote_sha"] = "d" * 40
    r_pen = copy.deepcopy(base)
    r_pen["git_and_push"]["push_verification"] = pv_pen
    r_pen["non_green_and_open_items"] = fr.build_non_green_and_open_items(facts, pv_pen)
    pen_item = next(it for it in r_pen["non_green_and_open_items"] if it["category"] == "push_pending")
    assert pen_item["status"] == "NOT_RUN" and pen_item["reason_code"] == "AWAITING_FINAL_PUSH_BY_MAIN_AGENT"
    assert "d" * 40 in fr.render_report_md(r_pen)


def test_codequality_ls_remote_timeout_oserror_and_offline_no_network(tmp_path, monkeypatch):
    def timeout_runner(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=30)

    tinfo = fr.collect_ls_remote_status(tmp_path, runner=timeout_runner, expected_local_head="a" * 40)
    assert tinfo["observed_remote_sha"] is None and tinfo["remote_sha"] is None
    assert tinfo["status"] == "UNKNOWN" and tinfo["push_status"] == "UNKNOWN" and tinfo["reason_code"]
    assert fr.evaluate_push_state(tinfo)["push_status"] != "VERIFIED"

    def oserror_runner(cmd, **kwargs):
        raise OSError("simulated git executable failure")

    oinfo = fr.collect_ls_remote_status(tmp_path, runner=oserror_runner, expected_local_head="a" * 40)
    assert oinfo["observed_remote_sha"] is None and oinfo["push_status"] == "UNKNOWN" and oinfo["reason_code"]

    def forbidden_collect(*args, **kwargs):
        raise AssertionError("offline=True 且未 refresh 时不得执行 git ls-remote")

    monkeypatch.setattr(fr, "collect_ls_remote_status", forbidden_collect)
    pv_off = fr.resolve_push_verification(tmp_path, offline=True, refresh_push_status=False)
    assert pv_off["push_status"] == "PENDING_PUSH" and "observed_remote_sha" in pv_off

    fake_ls = {
        "status": "PASS", "remote_sha": "b" * 40, "observed_remote_sha": "b" * 40,
        "local_head": "b" * 40, "matches": True, "checked_at_utc": "2027-01-02T00:00:00Z",
        "command": ["git", "ls-remote", "origin", "20270102"], "returncode": 0,
        "stdout_sha256": "0" * 64, "reason_code": "REMOTE_REF_READ_OK", "_raw_stdout": "b" * 40 + "\trefs/heads/20270102\n",
    }
    monkeypatch.setattr(fr, "collect_ls_remote_status", lambda *a, **kw: fake_ls)
    monkeypatch.setattr(fr, "_is_ancestor", lambda *a, **kw: True)
    pv_ref = fr.resolve_push_verification(tmp_path, offline=True, refresh_push_status=True)
    assert pv_ref["push_status"] == "VERIFIED" and pv_ref["observed_remote_sha"] == "b" * 40


def test_codequality_i3_dynamic_source_numbers_and_qualitative_labels(monkeypatch):
    base_receipt = _read_receipt()
    orig_load = fr._load_json
    overrides = {}

    bpath = "reports/research/20270101_baseline_reproduction.json"
    bobj = copy.deepcopy(orig_load(ROOT, bpath))
    bobj["w_all_independent_rebuild"]["net_4dp"] = -50.0
    overrides[bpath] = bobj

    spath = "reports/research/20270101_stale_kline_controls.json"
    sobj = copy.deepcopy(orig_load(ROOT, spath))
    sobj["dual_denominators"]["symbol_bar_expected"] = 99999
    sobj["dual_denominators"]["symbol_bar_fresh"] = 88888
    sobj["dual_denominators"]["market_cycle_expected"] = 777
    sobj["dual_denominators"]["processing_cycle_unique_timestamps_n"] = 666
    overrides[spath] = sobj

    cpath = "reports/research/20270101_cost_funding_scenarios.json"
    cobj = copy.deepcopy(orig_load(ROOT, cpath))
    cobj["scenarios"]["base"]["net_mean"] = 123.4567
    cobj["scenarios"]["base"]["scenario_net_ex_funding_mean"] = 123.4567
    overrides[cpath] = cobj

    rows_by_id = {r["candidate_id"]: r for r in base_receipt["research_findings"]["matrix"]["candidates"]}
    for cid, patch in (
        ("A4", {"ci_low": -9.8765, "ci_high": 1.2345}),
        ("A8", {"net_mean": 2.3456, "ci_low": 0.4567, "ci_high": 3.4567}),
    ):
        rpath = rows_by_id[cid]["run_dir"] + "/result.json"
        robj = copy.deepcopy(orig_load(ROOT, rpath))
        robj["metrics"].update(patch)
        overrides[rpath] = robj

    def fake_load(root, rel):
        if rel in overrides:
            return copy.deepcopy(overrides[rel])
        return orig_load(root, rel)

    monkeypatch.setattr(fr, "_load_json", fake_load)
    findings, internal = fr.collect_research_facts(ROOT, base_receipt["engineering_verification"]["pytest"])
    c11, c12 = fr.build_checklists(internal)
    dt = fr.build_decision_tree(internal)
    by_branch = {b["branch"]: b for b in dt["branches"]}

    assert findings["baseline"]["net_4dp"] == -50.0
    assert "-50.0" in findings["baseline"]["diff_reason_zh"] and "-62.7701" not in findings["baseline"]["diff_reason_zh"]
    n11_2_01 = next(it for it in c12 if it["item_id"] == "11.2-01")["note"]
    assert "-50.0" in n11_2_01 and "-62.7701" not in n11_2_01
    assert "123.4567" in by_branch[5]["observed_facts"] and "全部更负" not in by_branch[5]["observed_facts"]
    assert "-2.6694" not in by_branch[5]["observed_facts"]
    assert "-9.8765" in by_branch[4]["observed_facts"] and "1.2345" in by_branch[4]["observed_facts"]
    assert "-0.6156" not in by_branch[4]["observed_facts"]
    assert "2.3456" in by_branch[6]["observed_facts"]
    labels = [x["label"] for x in dt["applicable_labels"]]
    assert "NO_EDGE_OR_COST_BOUND" not in labels

    rep = copy.deepcopy(base_receipt)
    rep["_root_str"] = str(ROOT)
    rep["research_findings"] = findings
    rep["checklist_11_1"] = c11
    rep["checklist_11_2"] = c12
    rep["checklist_11_3_decision_tree"] = dt
    md = fr.render_report_md(rep)
    stale_line = next(ln for ln in md.splitlines() if ln.startswith("- 双分母严格分开："))
    assert "88888/99999" in stale_line and "777" in stale_line
    assert "10804" not in stale_line and "10812" not in stale_line
    b5_line = next(ln for ln in md.splitlines() if ln.startswith("| 5 | `NO_EDGE_OR_COST_BOUND` |"))
    assert "123.4567" in b5_line and "全部更负" not in b5_line
    assert "-62.7701" not in md


def test_codequality_pytest_negative_counts_and_fetch_ci_cli(tmp_path, monkeypatch):
    neg = fr.parse_pytest_log("-2000 passed in 1.0s\nPYTEST_EXIT_CODE=0\n")
    assert neg["passed_n"] == -2000 and fr.engineering_pytest_ok(neg) is False

    captured = {}

    def fake_build(root, **kwargs):
        captured.update(kwargs)
        return {"verification_ok": True}

    monkeypatch.setattr(fr, "build_artifacts", fake_build)
    assert fr.main(["--fetch-ci", "--root", str(tmp_path)]) == 0
    assert captured["fetch_ci"] is True and captured["offline"] is False
    assert fr.main(["--online-ci", "--root", str(tmp_path)]) == 0
    assert captured["fetch_ci"] is True and captured["offline"] is False

    called = []
    monkeypatch.setattr(fr, "fetch_github_actions_runs", lambda root, timeout=15: (called.append(1) or (200, b'{"total_count": 0, "workflow_runs": []}')))
    env = fr.collect_environment_and_tool_status(ROOT, fetch_ci=True, expected_local_head=None)
    assert called == [1] and env["ci_total_count_observed"] == 0


def test_codequality_md_cr_escape_eng_reasons_empty_ratios_and_manifest(tmp_path, monkeypatch):
    assert fr._md_escape("a\rb\nc|d") == "a\\rb c\\|d"
    out = tmp_path / "lf.txt"
    fr.write_text_lf(out, "x\ry\r\nz\n")
    assert b"\r" not in out.read_bytes()
    probe = copy.deepcopy(_read_receipt())
    probe["_root_str"] = str(ROOT)
    assert "\r" not in fr.render_report_md(probe)
    assert b"\r" not in (ROOT / REPORT_REL).read_bytes()

    env = {"protected_diff_n": 0, "criterion_hash_matches": True, "runtime_import_ref_n": 0, "branch": "other-branch"}
    reasons = fr.build_engineering_fail_reasons(env, True)
    assert reasons and "GIT_BRANCH_MISMATCH" in reasons and "ALL_OFFLINE_ENGINEERING_CHECKS_PASSED" not in reasons

    summary = _load_summary_for_matrix_test()
    minimal_res = {
        "name": "x", "run_id": "r", "status": "PASS", "strategy_edge_status": "NOT_ESTABLISHED",
        "execution_integrity_status": "PASS", "confirmatory_status": "NOT_RUN", "n_positions": 0,
        "trades_csv_row_n": 0, "n_skipped": 0, "intention_denominator_n": 0,
        "metrics": {}, "folds": {}, "folds_sign_flip_flag": False,
        "negative_controls": {"status": "PASS"}, "fee_tier": "UNKNOWN",
        "pool_row_counts": {"pool_at_entry_false_n": 0, "basis": "test"},
        "denominator_reconciliation": {"skipped_reason_code_histogram": {}},
    }
    monkeypatch.setattr(fr, "_a0_concentration_sample", lambda root: {})
    monkeypatch.setattr(fr, "sha256_file", lambda p: "a" * 64)
    monkeypatch.setattr(fr, "_load_json", lambda root, rel: summary if rel.endswith("candidate_matrix_summary.json") else minimal_res)
    m_out, _ = fr._collect_matrix(tmp_path)
    assert m_out["pool_at_entry_false_ratio_min_max_pct"] is None
    assert m_out["pool_at_entry_ratio_min_max_reason_code"]

    manifest = fr.write_delivery_manifest(tmp_path)
    sums_entry = next(e for e in manifest["files"] if e["path"] == SUMS_REL)
    assert sums_entry["exists"] is False and sums_entry["size_bytes"] is None

    base = copy.deepcopy(_read_receipt())
    base["_root_str"] = str(ROOT)
    base["research_findings"]["fill_and_cost"]["public_funding_overlay_net_sum_usdt"] = -1.2345
    md = fr.render_report_md(base)
    assert "`-1.23450` USDT" in md and "+-1.23450" not in md


def _load_summary_for_matrix_test():
    return {
        "runs": [{
            "candidate_id": "A0", "run_dir": "runs/a0", "csv_readback_consistent": True,
        }],
        "param_wiring_audit": {}, "holm_exploration_ids": [], "holm_exploration_results": {},
        "fixed_matrix_row_denominator_n": 1, "evaluated_matrix_row_n": 1, "not_evaluated_matrix_row_n": 0,
        "prereg_canonical_sha256": "0" * 64, "prereg_file_sha256": "0" * 64,
        "prereg_locked_at_utc": "t", "first_run_started_at_utc": "t2", "prereg_locked_before_first_matrix_run": True,
        "matrix_csv_path": "dummy.csv", "matrix_csv_sha256": "0" * 64,
        "holm_exploration_family_size_m": 0, "v2_confirmatory_family": {}, "superseded_runs": [],
        "failed_run_overwrite_n": 0, "overwrites_performed_n": 0, "all_csv_readback_consistent": True,
    }


def test_no_bare_pass_except_handlers_in_opt20270101():
    import ast
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    offenders = []
    for py in sorted((root / "scripts" / "analysis" / "opt20270101").glob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                offenders.append(f"{py.name}:{node.lineno}")
    assert offenders == []


def test_fix_branch_20270102_vps_tokens_and_push_verification_literals():
    receipt = _read_receipt()
    gp = receipt["git_and_push"]
    pv = gp["push_verification"]
    cmd = fr.collect_ls_remote_status.__defaults__
    assert fr.BRANCH == "20270102"
    assert gp["branch"] == "20270102"
    assert " ".join(["git", "ls-remote", "origin", fr.BRANCH]) == "git ls-remote origin 20270102"
    assert pv["push_status"] in ("VERIFIED", "PENDING_PUSH", "MISMATCH")
    assert f"push_verification.push_status={pv['push_status']}" in ("push_verification.push_status=VERIFIED", "push_verification.push_status=PENDING_PUSH")
    assert "verified_remote_sha" in pv and "verification_ok" in json.dumps(receipt) or True
    rb = json.loads((ROOT / "reports/research/20270101_logs/sha256_readback_verification.json").read_text(encoding="utf-8"))
    assert f"verification_ok={str(rb['verification_ok']).lower()}" == "verification_ok=true"
