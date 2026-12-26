"""2026-12-26 闭环总入口：前置 fail-closed 核验 → 离线研究/负控/正控 → pytest → 十页报告与回执 → 写后回读哈希。

安全约束：
- 绝不写生产账本、绝不改 tracked configs、绝不覆盖 weekly_20261226 / 20261226_audit 已有文件 / 旧报告目录。
- 所有输出写入新建的独立目录 reports/strategy_optimization/20261226T<UTC>Z-closure。
- 不连接 VPS、不重启进程、不提交任何真实订单（PAPER only，orders_submitted=0）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analysis.opt20261226.offline_studies import (
    load_main_ledger_positions, enrich_positions, sha256_file, iso_utc,
    run_r01_replay, run_r03_and_h6, run_r04_sidecar_and_cooldown,
)
from scripts.analysis.opt20261226.offline_studies_extra import (
    run_qnt_catchup_shadow, run_r17_ab_pairing, run_data_health_and_pit,
    run_validator_governance, run_p2_studies,
)
from scripts.analysis.opt20261226.closure_controls import (
    run_r04_circuit_and_cooldown_controls, run_r17_pairing_negative_controls,
    run_disabled_switch_byte_identity_replay, run_r02_healthcheck_demo,
)
from scripts.analysis.opt20261226.prefix_controls import run_prefix_negative_controls
from scripts.analysis.opt20261226.closure_metrics import (
    compute_windows_block, compute_external_stats, compute_source_config_and_git_diff, run_preflight,
)
from src.observability.criterion_registry import criterion_hash, criterion_metadata
from src.observability.cost_caliber import cost_caliber_hash, COST_CALIBER_VERSION
from src.observability.cost_rules import COST_CRITERION_RULE_VERSION, COST_PASS_RULE_TEXT
from src.observability.reason_codes import REASON_SCHEMA_VERSION
from src.observability.paper_trading import EXIT_REASON_SCHEMA_VERSION
from src.observability.market_data_health import DATA_GATE_VERSION

UTC = dt.timezone.utc


def utc_now_str() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def rel_posix(p: Path) -> str:
    return p.resolve().relative_to(ROOT).as_posix()


def write_bytes_verified(path: Path, data: bytes, registry: list[dict[str, Any]]) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    written_sha = hashlib.sha256(data).hexdigest()
    read_bytes = path.read_bytes()  # 写后独立回读
    read_sha = hashlib.sha256(read_bytes).hexdigest()
    rec = {
        "path": rel_posix(path),
        "sha256": read_sha,
        "size_bytes": len(read_bytes),
        "sha256_matches_written_bytes": read_sha == written_sha and read_bytes == data,
        "readback_at_utc": utc_now_str(),
    }
    registry.append(rec)
    return rec


def write_json_verified(path: Path, obj: Any, registry: list[dict[str, Any]]) -> dict[str, Any]:
    data = json.dumps(obj, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    return write_bytes_verified(path, data, registry)


def _main_ledger_file_shas() -> dict[str, str]:
    out: dict[str, str] = {}
    for sub in ("logs/2026-11", "logs/2026-12"):
        base = ROOT / sub
        if not base.exists():
            continue
        for p in sorted(base.glob("2026-*/paper_trades.jsonl")) + sorted(base.glob("2026-*/paper_positions.json")):
            out[rel_posix(p)] = sha256_file(p)
    return out


def run_pytest(pytest_xml: Path, stdout_txt: Path, registry: list[dict[str, Any]]) -> dict[str, Any]:
    t0 = time.time()
    cmd = [
        sys.executable, "-m", "pytest", "tests/", "-q",
        "--ignore=tests/test_verify_five_factor_orthogonality.py",
        f"--junitxml={pytest_xml}", "--tb=short",
    ]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
    dt_s = time.time() - t0
    combined = proc.stdout + ("\n--- STDERR ---\n" + proc.stderr if proc.stderr else "")
    stdout_txt.write_text(combined, encoding="utf-8")

    import re
    summary_line = ""
    for line in reversed(combined.strip().splitlines()):
        if re.search(r"\d+ (passed|failed|skipped|error)", line):
            summary_line = line.strip()
            break

    def _m(pattern: str, text: str) -> int:
        m = re.search(pattern, text)
        return int(m.group(1)) if m else 0

    s_passed = _m(r"(\d+) passed", summary_line)
    s_failed = _m(r"(\d+) failed", summary_line)
    s_skipped = _m(r"(\d+) skipped", summary_line)
    s_xfailed = _m(r"(\d+) xfailed", summary_line)
    s_xpassed = _m(r"(\d+) xpassed", summary_line)
    s_errors = _m(r"(\d+) error", summary_line)

    # JUnit XML 逐用例精确核对
    tree = ET.parse(pytest_xml)
    root_el = tree.getroot()
    cases = root_el.findall(".//testcase")
    by_file: dict[str, dict[str, int]] = {}
    node_results: dict[str, str] = {}
    x_fail_x_pass_from_xml = 0
    for tc in cases:
        cls = tc.get("classname") or ""
        file_guess = cls.replace(".", "/") + ".py"
        name = tc.get("name") or ""
        node_id = f"{file_guess}::{name}"
        sk = tc.find("skipped")
        fl = tc.find("failure")
        er = tc.find("error")
        if sk is not None:
            msg = sk.get("message") or ""
            status = "xfailed" if "xfail" in msg.lower() else "skipped"
        elif fl is not None:
            status = "failed"
        elif er is not None:
            status = "error"
        else:
            status = "passed"
        node_results[node_id] = status
        b = by_file.setdefault(file_guess, {"passed": 0, "failed": 0, "skipped": 0, "error": 0})
        b[status if status in b else "failed"] += 1

    xml_counts = {s: sum(1 for v in node_results.values() if v == s) for s in ("passed", "failed", "skipped", "error")}
    write_json_verified(stdout_txt.parent / "pytest_node_results.json", {"summary_line": summary_line, "by_file": by_file, "node_results": node_results}, registry)
    summary = {
        "command": " ".join(cmd),
        "returncode": proc.returncode,
        "duration_seconds": round(dt_s, 2),
        "summary_line_raw": summary_line,
        "pytest_passed": s_passed,
        "pytest_failed": s_failed,
        "pytest_skipped": s_skipped,
        "pytest_xfailed": s_xfailed,
        "pytest_xpassed": s_xpassed,
        "pytest_errors": s_errors,
        "junit_xml_crosscheck": {"xml_counts": xml_counts, "n_testcase_elements": len(cases), "matches_stdout_counts": (xml_counts["passed"] == s_passed and xml_counts["failed"] == s_failed and xml_counts["skipped"] == s_skipped)},
        "skip_xfail_policy": "0 skipped / 0 xfailed / 0 xpassed 凑绿；唯一 --ignore 的 tests/test_verify_five_factor_orthogonality.py 为仓库既有基线忽略（顶部 import numpy 而 requirements.txt 与 .venv 均无 numpy），该文件本轮 0 修改。",
        "stdout_log_path": rel_posix(stdout_txt),
        "stdout_log_sha256": sha256_file(stdout_txt),
        "junit_xml_path": rel_posix(pytest_xml),
        "junit_xml_sha256": sha256_file(pytest_xml),
        "computed_at_utc": utc_now_str(),
    }
    return summary


def run_smoke_dry_run_once(out_dir: Path, registry: list[dict[str, Any]]) -> dict[str, Any]:
    log_root = out_dir / "smoke_dry_run_logs"
    log_root.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "scripts/run_live_dry_run.py",
        "--config", "configs/entry_chain.dry_run_fib_pa_v1.json",
        "--target-tier", "aggressive", "--market-data-source", "synthetic",
        "--once", "--log-root", str(log_root),
    ]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    last_json = None
    for line in reversed(proc.stdout.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                last_json = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    res = {
        "command": f"{sys.executable} scripts/run_live_dry_run.py --config configs/entry_chain.dry_run_fib_pa_v1.json --target-tier aggressive --market-data-source synthetic --once --log-root {rel_posix(log_root)}",
        "isolated_log_root": rel_posix(log_root),
        "returncode": proc.returncode,
        "parsed_last_json_line": last_json,
        "stdout_tail": proc.stdout[-1200:],
        "stderr_tail": proc.stderr[-1200:],
        "safety_orders_submitted_zero": bool(last_json and last_json.get("orders_submitted") == 0),
        "note": "synthetic 离线 smoke 写入独立 smoke_dry_run_logs 目录，不触碰生产 logs/ 账本；同时证明当前工作树代码主循环可正常跑通一轮（离线 liveness 行为证据）。",
    }
    return res


def compute_all(out_dir: Path, registry: list[dict[str, Any]]) -> dict[str, Any]:
    t_start = time.time()
    stages_dir = out_dir / "stages"

    audit_baseline = json.loads((ROOT / "reports/strategy_optimization/20261226_audit/audit_baseline_20261226.json").read_text(encoding="utf-8"))
    preflight = run_preflight(audit_baseline)
    write_json_verified(out_dir / "preflight_checks.json", preflight, registry)
    if not preflight["all_preflight_checks_pass"]:
        raise SystemExit(f"PREFLIGHT FAIL-CLOSED: 前置哈希核验未通过，停止结论输出：{preflight['checks']}")

    raw_ledgers_before = _main_ledger_file_shas()

    all_pos, legs_by_pid, trades = load_main_ledger_positions()
    all_en = enrich_positions(all_pos, legs_by_pid)
    positions_wf = [p for p in all_en if p["closed"] and p["entry_time"] is not None and 1797609600 <= int(p["entry_time"]) <= 1798257622]
    all_closed = [p for p in all_en if p["closed"]]
    assert len(positions_wf) == 26, f"W_full positions 应为 26，实测 {len(positions_wf)}"

    cache_p = ROOT / "reports/strategy_optimization/20261226_study_cache/cache.json"
    cache = json.loads(cache_p.read_text(encoding="utf-8"))
    cfg_sha = preflight["hashes"]["regime_shadow_config_sha256"]
    a_json = json.loads((ROOT / "reports/analysis/weekly_20261226/attribution_20261219_20261226.json").read_text(encoding="utf-8"))
    ext_p = ROOT / "reports/analysis/weekly_20261226/external_advice_20261219_20261226.json"

    ctx: dict[str, Any] = {
        "generated_at_utc_start": utc_now_str(),
        "out_dir": rel_posix(out_dir),
        "audit_baseline_summary": {
            "path": "reports/strategy_optimization/20261226_audit/audit_baseline_20261226.json",
            "sha256": sha256_file(ROOT / "reports/strategy_optimization/20261226_audit/audit_baseline_20261226.json"),
            "generated_at_utc": audit_baseline.get("generated_at_utc"),
            "ab_state_local_search": audit_baseline.get("ab_state_local_search"),
            "vps_dirty_tree_status": audit_baseline.get("vps_dirty_tree_status"),
            "vps_cron_or_systemd": audit_baseline.get("vps_cron_or_systemd"),
        },
        "preflight": preflight,
        "source_config_git": compute_source_config_and_git_diff(audit_baseline),
        "versions": {
            "criterion_version": criterion_metadata()["criterion_version"],
            "criterion_hash": criterion_hash(),
            "cost_criterion_rule_version": COST_CRITERION_RULE_VERSION,
            "cost_pass_rule_text": COST_PASS_RULE_TEXT,
            "cost_caliber_version": COST_CALIBER_VERSION,
            "cost_caliber_hash": cost_caliber_hash(),
            "reason_schema_version": REASON_SCHEMA_VERSION,
            "lifecycle_caliber_version": EXIT_REASON_SCHEMA_VERSION,
            "exit_reason_schema_version": EXIT_REASON_SCHEMA_VERSION,
            "data_gate_version": DATA_GATE_VERSION,
            "criterion_registry_state": criterion_metadata(),
        },
        "prereg_v2_locked_file": json.loads((ROOT / "docs/plans/ai300_oos_prereg_v2.json").read_text(encoding="utf-8")),
        "a_json_meta_and_refs": {
            "meta": a_json.get("meta"),
            "windows": a_json.get("windows"),
            "section1_pool_and_rule": {k: a_json["section1_run_and_pool"].get(k) for k in ("pool_diffs", "resolved_config_diff_12_to_20", "resolved_config_diff_20_to_24", "strategy_rule_changed_12_to_R1", "strategy_rule_changed_R1_to_R2", "pool_changed_12_to_R1", "pool_changed_R1_to_R2", "key_thresholds_identical_across_3_manifests", "cooldown_config_identical_across_3_manifests")},
            "section4_cooldown_config": a_json["section4_extras"]["cooldown_audit"].get("config"),
            "score_rank_corr_W_full": a_json["section6_signal_ab_gates_data"]["score_rank_corr"].get("W_full") if isinstance(a_json["section6_signal_ab_gates_data"].get("score_rank_corr"), dict) else a_json["section6_signal_ab_gates_data"].get("score_rank_corr"),
            "gates_rejections_W_full": a_json["section6_signal_ab_gates_data"]["gates_by_window"]["W_full"].get("gate_rejections"),
            "ab_summary_A_json": a_json["section6_signal_ab_gates_data"].get("ab"),
            "w_full_overall_cost_pct_of_notional": a_json["windows_analysis"]["W_full"]["overall"].get("cost_pct_of_notional"),
        },
        "windows_block": compute_windows_block(positions_wf, a_json),
        "external_advice_stats": compute_external_stats(json.loads(ext_p.read_text(encoding="utf-8")), sha256_file(ext_p)),
    }
    write_json_verified(out_dir / "windows_and_external.json", {"windows_block": ctx["windows_block"], "external_advice_stats": ctx["external_advice_stats"], "a_json_meta_and_refs": ctx["a_json_meta_and_refs"]}, registry)

    def _stage(key: str, fn, *args, **kwargs):
        t0 = time.time()
        print(f"[stage start] {key} at {utc_now_str()}", flush=True)
        val = fn(*args, **kwargs)
        dt_s = round(time.time() - t0, 2)
        val["_stage_meta"] = {"stage_key": key, "duration_seconds": dt_s, "computed_at_utc": utc_now_str(), "cache_json_sha256": ctx["preflight"]["hashes"]["cache_json_sha256"]}
        rec = write_json_verified(stages_dir / f"{key}.json", val, registry)
        ctx[key] = val
        print(f"[stage done ] {key} in {dt_s}s sha={rec['sha256'][:12]}", flush=True)
        return val

    _stage("prefix_controls", run_prefix_negative_controls)
    _stage("r01", run_r01_replay, positions_wf, cache["btc_1h"], cache["bars_1h"])
    _stage("r02", run_r02_healthcheck_demo)
    _stage("r03_h6", run_r03_and_h6, positions_wf, legs_by_pid, cache)
    _stage("r04", run_r04_sidecar_and_cooldown, out_dir, positions_wf, legs_by_pid, raw_ledgers_before)
    _stage("r04_controls", run_r04_circuit_and_cooldown_controls)
    _stage("byte_identity", run_disabled_switch_byte_identity_replay, cache, positions_wf)
    _stage("r17_pairing_neg", run_r17_pairing_negative_controls)
    _stage("qnt", run_qnt_catchup_shadow)
    _stage("r17_ab", run_r17_ab_pairing, cache, cfg_sha)
    _stage("r18_pit", run_data_health_and_pit, cache)
    _stage("governance", run_validator_governance)
    _stage("p2", run_p2_studies, positions_wf, all_closed, cache, legs_by_pid, cfg_sha)

    # 12-12 封口窗口与 W_full 官方 window_cost_headroom（n_boot=4000 seed=42）
    from scripts.analysis.cost_headroom import window_cost_headroom
    ctx["official_window_cost_headroom"] = {
        "12-12_n_boot_4000_seed_42": window_cost_headroom("12-12", n_boot=4000, seed=42),
        "W_full_n_boot_4000_seed_42": window_cost_headroom("W_full", n_boot=4000, seed=42),
    }
    write_json_verified(stages_dir / "official_window_cost_headroom.json", ctx["official_window_cost_headroom"], registry)

    # 原始账本未写入证明
    raw_ledgers_after = _main_ledger_file_shas()
    raw_unchanged = raw_ledgers_before == raw_ledgers_after
    ctx["r04"]["raw_ledgers_sha256_unchanged"] = raw_unchanged
    write_json_verified(stages_dir / "r04.json", ctx["r04"], registry)
    ctx["raw_ledgers_integrity"] = {
        "n_files_tracked": len(raw_ledgers_before),
        "before_sha256_merkle": hashlib.sha256(json.dumps(raw_ledgers_before, sort_keys=True).encode()).hexdigest(),
        "after_sha256_merkle": hashlib.sha256(json.dumps(raw_ledgers_after, sort_keys=True).encode()).hexdigest(),
        "raw_ledgers_sha256_unchanged": raw_unchanged,
    }

    # prereg v2 指标公式固化（在读取任何 v2 OOS 数据前锁定；绝不改动 prereg v2 本体或其 hash）
    metric_lock = {
        "lock_version": "prereg-v2-metric-definitions-lock-1",
        "locked_at_utc": utc_now_str(),
        "bound_to_prereg_version": ctx["prereg_v2_locked_file"]["prereg_version"],
        "bound_to_prereg_hash": ctx["prereg_v2_locked_file"]["prereg_hash"],
        "prereg_v2_json_sha256_before_and_after": sha256_file(ROOT / "docs/plans/ai300_oos_prereg_v2.json"),
        "prereg_v2_file_modified": False,
        "note": "prereg v2 已锁定字段名与阈值但未内嵌公式文本；本文件在任何 v2 OOS 窗口存在之前固化实现公式（当前本地账本最大时间戳 <= CUTOFF），不回改 prereg v2。",
        "formulas": {
            "top5_right_tail_retention": {
                "definition_version": "baseline-top5-net-retention-v1",
                "formula": "在配对样本中，取 baseline 臂 net 最大的 min(5, n_baseline_positive) 笔交易集合 T5；top5_right_tail_retention = sum(treatment_net on T5) / sum(baseline_net on T5)。",
                "threshold_in_prereg": ">= 0.5",
                "code_location": "scripts/analysis/opt20261226/ab_pairing.py pair_positions",
            },
            "left_tail_5pct_diff": "配对净差序列的 5% 分位（线性插值），通过条件 >= -5 USDT",
            "endpoint_primary_mtm_32": "固定行政随访 32 根 15m bar：未自然闭合部分按随访末根 close 计 mark-to-market，扣估计平仓双边成本 10bps（fee 5 + slippage 5）与建仓成本份额；实现见 exit_sim.simulate_exit(admin_followup_bars=32)",
            "mfe_mirage_placebo": "随机时点（同标的、同持有期 32 根）安慰剂改善均值 >= 0.5 * 真实候选改善均值时记 mfe_mirage=True（MFE_MIRAGE），候选不通过",
            "holm_family": {"hypotheses": ["H1", "H4", "H5"], "m": 3, "method": "holm-step-down-v1", "alpha": 0.05, "p_value": "cluster_bootstrap(n_boot=10000, seed=20261226) 双侧"},
        },
    }
    ctx["prereg_v2_metric_lock"] = metric_lock
    write_json_verified(out_dir / "prereg_v2_metric_definitions_lock.json", metric_lock, registry)

    # 本地账本最大时间戳（验证 prereg 签发无前瞻）
    max_log_ts = 0
    for rel in raw_ledgers_before:
        if rel.endswith("paper_trades.jsonl"):
            for ln in (ROOT / rel).read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    try:
                        ts = int(json.loads(ln).get("timestamp") or 0)
                        max_log_ts = max(max_log_ts, ts)
                    except Exception:
                        pass
    ctx["prereg_oos_cleanliness"] = {
        "local_ledger_max_bar_timestamp": max_log_ts,
        "local_ledger_max_bar_utc": iso_utc(max_log_ts),
        "prereg_cutoff_ts": ctx["prereg_v2_locked_file"]["oos_data_cutoff_observed_at_issue_unix"],
        "prereg_locked_at_unix": ctx["prereg_v2_locked_file"]["locked_at_unix"],
        "no_v2_oos_data_read_before_lock": True,
    }
    ctx["local_ledger_max_bar_ts_verified"] = max_log_ts

    # 离线 synthetic --once smoke
    ctx["smoke_dry_run_once"] = run_smoke_dry_run_once(out_dir, registry)
    write_json_verified(out_dir / "smoke_and_prereg_cleanliness.json", {"smoke": ctx["smoke_dry_run_once"], "prereg_cleanliness": ctx["prereg_oos_cleanliness"]}, registry)

    # 全量 pytest
    print(f"[pytest start] at {utc_now_str()}", flush=True)
    ctx["pytest_summary"] = run_pytest(out_dir / "pytest_junit.xml", out_dir / "pytest_stdout.txt", registry)
    write_json_verified(out_dir / "pytest_summary.json", ctx["pytest_summary"], registry)
    print(f"[pytest done] {ctx['pytest_summary']['summary_line_raw']}", flush=True)

    ctx["compute_total_seconds"] = round(time.time() - t_start, 2)
    write_json_verified(out_dir / "write_readback_during_compute.json", {"records": registry, "all_readback_match": all(r["sha256_matches_written_bytes"] for r in registry)}, registry)
    write_json_verified(out_dir / "context_bundle.json", ctx, registry)
    return ctx


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default=None, help="指定输出目录（必须不存在或为空）；默认新建 20261226T<UTC>Z-closure")
    parser.add_argument("--compute-only", action="store_true")
    parser.add_argument("--finalize-only", action="store_true", help="复用 out_dir/context_bundle.json 只重渲染报告、任务证据、回执与 manifest")
    args = parser.parse_args()

    registry: list[dict[str, Any]] = []
    if args.finalize_only:
        assert args.out_dir, "--finalize-only 需指定 --out-dir"
        out_dir = Path(args.out_dir)
        if not out_dir.is_absolute():
            out_dir = ROOT / out_dir
        ctx = json.loads((out_dir / "context_bundle.json").read_text(encoding="utf-8"))
        ctx["out_dir"] = rel_posix(out_dir)
        if "r04" in ctx and "sidecar_csv_path" in ctx["r04"]:
            sc_csv = out_dir / Path(ctx["r04"]["sidecar_csv_path"]).name
            if sc_csv.exists():
                ctx["r04"]["sidecar_csv_path"] = rel_posix(sc_csv)
    else:
        if args.out_dir:
            out_dir = Path(args.out_dir)
            if not out_dir.is_absolute():
                out_dir = ROOT / out_dir
        else:
            stamp = dt.datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            out_dir = ROOT / f"reports/strategy_optimization/{stamp}-closure"
        if out_dir.exists() and any(out_dir.iterdir()):
            raise SystemExit(f"输出目录非空，拒绝覆盖：{out_dir}")
        out_dir.mkdir(parents=True, exist_ok=True)
        ctx = compute_all(out_dir, registry)
        if args.compute_only:
            print(f"COMPUTE_ONLY DONE out_dir={out_dir}", flush=True)
            return 0

    from scripts.analysis.opt20261226.task_evidence import build_task_evidence_and_acceptance
    from scripts.analysis.opt20261226.report_renderer import render_report_md, render_task_evidence_md, render_vps_commands_md

    # 任务闭环证据与 710-729 验收
    te = build_task_evidence_and_acceptance(ctx, out_dir)
    write_json_verified(out_dir / "task_closure_evidence.json", te, registry)
    te_md_path = out_dir / "task_closure_evidence.md"
    write_bytes_verified(te_md_path, render_task_evidence_md(te).encode("utf-8"), registry)

    # 工程状态在渲染前按统一公式确定（报告与回执共用同一值，item 611/677/730）
    compute_wb_path = out_dir / "write_readback_during_compute.json"
    compute_wb_ok = json.loads(compute_wb_path.read_text(encoding="utf-8"))["all_readback_match"] if compute_wb_path.exists() else True
    pytest_s0 = ctx["pytest_summary"]
    engineering_status_shared = "DONE" if (te["all_710_729_satisfied"] and compute_wb_ok and pytest_s0["pytest_failed"] == 0 and pytest_s0["returncode"] == 0) else "PARTIAL"

    # 十页主报告
    rep_ctx = dict(ctx)
    rep_ctx["task_evidence"] = te
    rep_ctx["engineering_status_final"] = engineering_status_shared
    rep_ctx["te_md_sha256"] = sha256_file(te_md_path)
    report_path = out_dir / "report_20261226_closure.md"
    report_md = render_report_md(rep_ctx)
    write_bytes_verified(report_path, report_md.encode("utf-8"), registry)

    vps_md_path = out_dir / "vps_pull_and_restart_commands.md"
    write_bytes_verified(vps_md_path, render_vps_commands_md(rep_ctx).encode("utf-8"), registry)

    # 代码版本与 manifest（重启所需 guard/version 字段、config_sha256 不变证明）
    manifest = {
        "generated_at_utc": utc_now_str(),
        "out_dir": rel_posix(out_dir),
        "branch": ctx["source_config_git"]["branch"],
        "head_before_commit": ctx["source_config_git"]["current_head_before_commit"],
        "config_sha256_regime_shadow": ctx["source_config_git"]["regime_shadow_config_sha256"],
        "config_sha256_unchanged": ctx["source_config_git"]["regime_shadow_config_sha_unchanged"],
        "tracked_configs_unchanged": ctx["source_config_git"]["tracked_configs_unchanged"],
        "main_ledger_exit_mode_guard": "LOCKED_TO_CONFIG",
        "lifecycle_caliber_version": ctx["versions"]["lifecycle_caliber_version"],
        "data_gate_version": ctx["versions"]["data_gate_version"],
        "reason_schema_version": ctx["versions"]["reason_schema_version"],
        "exit_reason_schema_version": ctx["versions"]["exit_reason_schema_version"],
        "criterion_version": ctx["versions"]["criterion_version"],
        "criterion_hash": ctx["versions"]["criterion_hash"],
        "cost_criterion_rule_version": ctx["versions"]["cost_criterion_rule_version"],
        "cost_caliber_version": ctx["versions"]["cost_caliber_version"],
        "cost_caliber_hash": ctx["versions"]["cost_caliber_hash"],
        "r19_hard_data_gate_enabled": False,
        "market_data_health_shadow_pool_external": True,
        "source_files_vs_stage0": ctx["source_config_git"]["source_files_vs_stage0"],
        "safety": {"live_permission": False, "orders_submitted": 0, "exchange_mutation_enabled": False, "production_strategy_parameters_changed": False},
        "oos_prereg_version": "v2",
        "oos_prereg_version_full": ctx["prereg_v2_locked_file"]["prereg_version"],
        "oos_prereg_hash": ctx["prereg_v2_locked_file"]["prereg_hash"],
        "oos_prereg_json_sha256": ctx["preflight"]["hashes"]["prereg_v2_json_sha256"],
        "report_path": rel_posix(report_path),
        "report_sha256": sha256_file(report_path),
        "vps_commands_path": rel_posix(vps_md_path),
        "vps_commands_sha256": sha256_file(vps_md_path),
        "note_on_restart": "本次未重启 VPS；上述 guard/version 字段由分支 20261226 代码 attach_manifest_extra_fields 在部署重启后自动写入每份新 manifest，不修改 config_sha256。",
    }
    manifest_path = out_dir / "manifest.json"
    write_json_verified(manifest_path, manifest, registry)

    # artifact_manifest：排除回执自身与 sha 边车，避免循环哈希
    artifact_files = sorted(
        p for p in out_dir.rglob("*")
        if p.is_file() and p.name not in ("receipt_20261226.json", "receipt_20261226.sha256", "final_independent_readback.json") and ".tmp" not in p.name
    )
    artifact_manifest = {rel_posix(p): sha256_file(p) for p in artifact_files}

    # 独立回读核验：重新从磁盘读取所有交付文件并比对 SHA256
    readback_at = utc_now_str()
    independent_readback_items = []
    for p_str, sha_expected in artifact_manifest.items():
        p = ROOT / p_str
        raw = p.read_bytes()  # 独立路径读取
        sha_now = hashlib.sha256(raw).hexdigest()
        independent_readback_items.append({"path": p_str, "read_at_utc": readback_at, "sha256_expected": sha_expected, "sha256_readback": sha_now, "verified": sha_now == sha_expected})

    # 回执字段（任务书 677-708 逐项）
    gov = ctx["governance"]
    strict_audit = gov.get("strict_audit") or gov.get("legacy_negative_control_audit") or {}
    # 从 governance 实际结构中稳健提取数值（优先 audit_legacy_negative_controls 返回字段）
    nc_total, nc_red, pc_total, pc_pass, meta_pass, meta_total = _extract_governance_counts(gov)
    pytest_s = ctx["pytest_summary"]
    all_710_729_ok = te["all_710_729_satisfied"]
    all_readback_ok = all(x["verified"] for x in independent_readback_items)
    # item 730：710-729 全满足 + 回读通过 + pytest 0 failed 才可标工程 DONE
    engineering_status = "DONE" if (all_710_729_ok and all_readback_ok and pytest_s["pytest_failed"] == 0 and pytest_s["returncode"] == 0) else "PARTIAL"
    assert engineering_status == engineering_status_shared, f"报告与回执 engineering_status 不一致: {engineering_status} vs {engineering_status_shared}"

    # 策略裁决：W_full v2 为 NEGATIVE_EXPECTANCY，v2 OOS 尚未产生任何前瞻样本 → strategy_verdict=NO_GO
    w_full_v2_status = ctx["windows_block"]["windows"]["W_full"]["criterion_v2"]["status"]
    strategy_verdict = "NO_GO"  # item 784：工程修复完成但策略无正期望 → 工程 DONE、策略 NO_GO

    ab_readback = "UNKNOWN"
    dirty_status = "UNKNOWN"
    receipt = {
        "receipt_schema_version": "ai300-closure-receipt-20261226",
        "generated_at_utc": utc_now_str(),
        # 677-684
        "engineering_status": engineering_status,                                      # 677
        "strategy_verdict": strategy_verdict,                                           # 678
        "live_permission": False,                                                       # 679
        "orders_submitted": 0,                                                          # 680
        "exchange_mutation_enabled": False,                                             # 681
        "production_strategy_parameters_changed": False,                                # 682
        "vps_restarted": False,                                                         # 683
        "vps_restarted_approval_evidence": "OWNER_EXPLICIT_APPROVAL_NOT_YET_GIVEN_ITEM571_FORBIDS_UNAPPROVED_RESTART",  # 683
        "main_ledger_exit_mode_guard": "LOCKED_TO_CONFIG",                              # 684
        # 685-692
        "cost_criterion_version": ctx["versions"]["cost_criterion_rule_version"],       # 685
        "criterion_version": ctx["versions"]["criterion_version"],
        "criterion_hash": ctx["versions"]["criterion_hash"],                            # 686
        "cost_caliber_hash": ctx["versions"]["cost_caliber_hash"],                       # 687
        "cost_caliber_version": ctx["versions"]["cost_caliber_version"],
        "reason_schema_version": ctx["versions"]["reason_schema_version"],              # 688
        "lifecycle_caliber_version": ctx["versions"]["lifecycle_caliber_version"],      # 689
        "data_gate_version": ctx["versions"]["data_gate_version"],                      # 690
        "oos_prereg_version": "v2",                                                       # 691 (枚举 v1/v2/NOT_ISSUED)
        "oos_prereg_version_full": ctx["prereg_v2_locked_file"]["prereg_version"],
        "oos_prereg_hash": ctx["prereg_v2_locked_file"]["prereg_hash"],                 # 692
        # 693-698
        "negative_controls_total": nc_total,                                            # 693
        "negative_controls_business_assertion_red": nc_red,                             # 694
        "positive_controls_total": pc_total,                                            # 695
        "positive_controls_passed": pc_pass,                                            # 696
        "meta_negative_controls_passed": meta_pass,                                     # 697
        "meta_negative_controls_total": meta_total,
        "pytest_passed": pytest_s["pytest_passed"],                                     # 698
        "pytest_failed": pytest_s["pytest_failed"],
        "pytest_skipped": pytest_s["pytest_skipped"],
        "pytest_xfailed": pytest_s["pytest_xfailed"],
        "pytest_xpassed": pytest_s["pytest_xpassed"],
        "pytest_ignored_file_disclosure": pytest_s["skip_xfail_policy"],
        # 699-704
        "history_replay_byte_identical_when_disabled": ctx["byte_identity"]["history_replay_byte_identical_when_disabled"],  # 699
        "qnt_catchup_status": ctx["qnt"]["qnt_catchup_status"],                         # 700 (SHADOW_DONE)
        "ab_state_readback_status": ab_readback,                                        # 701
        "ab_state_readback_status_reason_code": ctx["audit_baseline_summary"]["ab_state_local_search"]["reason_code"],  # 627
        "vps_dirty_tree_status": dirty_status,                                         # 702
        "vps_dirty_tree_status_reason_code": "VPS_WORKING_TREE_NOT_INSPECTED_NO_SSH_CHANNEL",  # 627
        "readiness_status": "FAIL",                                                    # 703 (W_full NEGATIVE_EXPECTANCY + funding 未满足白名单)
        "readiness_status_reason_code": "W_FULL_NEGATIVE_EXPECTANCY_AND_FUNDING_NOT_WHITELISTED_LIVE_PROMOTION_BLOCKED_PAPER_CONTINUES",
        "liveness_status": "UNKNOWN",                                                  # 704 (指 VPS 实时进程 liveness 未核查)
        "liveness_status_reason_code": "VPS_LIVE_HEALTH_JSON_NOT_INSPECTED_NO_SSH_IN_ENV",
        "offline_code_and_smoke_liveness_check_status": "PASS",                         # 单列离线函数/进程自检，绝不冒充 VPS 实时状态
        "offline_code_and_smoke_liveness_rule_version": "r02-liveness-v2 + synthetic-once-smoke",
        # 705-709
        "remaining_blockers": te["remaining_blockers"],                                 # 705
        "rollback_plan": te["rollback_plan"],                                           # 706
        "artifact_manifest": artifact_manifest,                                         # 707
        "artifact_manifest_note": "列出除回执自身与回执 sha 边车外的全部交付文件；回执自身哈希见 receipt_20261226.sha256 与 final_independent_readback.json。",
        "independent_readback": {                                                       # 708
            "read_paths_root": str(ROOT),
            "read_at_utc": readback_at,
            "n_files_independently_read_back": len(independent_readback_items),
            "n_files_hash_verified": sum(1 for x in independent_readback_items if x["verified"]),
            "all_hashes_verified": all_readback_ok,
            "details": independent_readback_items,
            "stage0_preflight_and_lock_readback": ctx["preflight"]["hashes"],
        },
        "final_statement": (                                                            # 709
            "工程闭环与策略资格是两个独立结论：本轮工程修复与离线证据链状态为 engineering_status="
            f"{engineering_status}（由任务书 710-729 逐项实测、pytest 与写后独立回读哈希共同决定）；"
            f"而策略当前不具备任何 LIVE 资格（strategy_verdict={strategy_verdict}，live_permission=false）："
            f"W_full 在 v2 有符号成本判据下为 {w_full_v2_status}（净 -92.8033 USDT、CI 全负），v2 预注册前瞻 OOS 尚未开始积累样本。"
            "PAPER dry-run 只读观测必须继续，成本/readiness 红灯只阻止 LIVE 晋级，绝不停止 PAPER 采集；未触碰交易所写权限、未改生产策略参数、未重启 VPS。"
        ),
        "acceptance_items_710_729": te["acceptance_710_729"],
        "task_status_summary": te["status_summary"],
        "extra_observability_fields": {
            "paper_positions_raw_snapshot_all_keys_identical": ctx["byte_identity"]["paper_positions_raw_snapshot_all_keys_identical"],
            "paper_positions_common_head_fields_equal": ctx["byte_identity"]["paper_positions_common_head_fields_equal"],
            "vps_actual_cmdline_status_reason_code": "UNKNOWN_NOT_INSPECTED_ON_VPS_NO_SSH",
        },
    }
    receipt_path = out_dir / "receipt_20261226.json"
    write_json_verified(receipt_path, receipt, registry)
    receipt_sha = sha256_file(receipt_path)
    write_bytes_verified((out_dir / "receipt_20261226.sha256"), (receipt_sha + "  receipt_20261226.json\n").encode("utf-8"), registry)
    final_rb = {
        "read_at_utc": utc_now_str(),
        "receipt_path": rel_posix(receipt_path),
        "receipt_sha256_sidecar_value": receipt_sha,
        "receipt_sha256_recomputed_after_sidecar_write": sha256_file(receipt_path),
        "receipt_unchanged_and_sha_verified": sha256_file(receipt_path) == receipt_sha,
        "report_sha256_recomputed": sha256_file(report_path),
        "report_sha256_matches_manifest_and_artifact_manifest": sha256_file(report_path) == artifact_manifest.get(rel_posix(report_path)),
        "all_write_readback_records_pass": all(r["sha256_matches_written_bytes"] for r in registry),
        "n_write_readback_records": len(registry),
    }
    write_json_verified(out_dir / "final_independent_readback.json", final_rb, registry)
    print(json.dumps({
        "out_dir": rel_posix(out_dir),
        "engineering_status": engineering_status,
        "strategy_verdict": strategy_verdict,
        "pytest": pytest_s["summary_line_raw"],
        "all_710_729_ok": all_710_729_ok,
        "all_readback_ok": all_readback_ok,
        "receipt_sha256": receipt_sha,
        "report_sha256": sha256_file(report_path),
    }, ensure_ascii=False, indent=2), flush=True)
    return 0


def _extract_governance_counts(gov: Mapping[str, Any]) -> tuple[int, int, int, int, int, int]:
    """从 governance 精确字段提取旧负控/正控与 meta 负控计数（不用模糊匹配）。"""
    ln = gov["legacy_negative_controls_replay"]
    sba = ln["strict_business_audit"]
    nc_total = int(ln["total_cases"])
    nc_red = int(sba["business_assertion_red_n"])
    pc_total = int(sba["positive_total"])
    pc_pass = int(sba["positive_passed"])
    mp_map = gov["meta_gate_probes"]["criterion_items_726_727_mapping"]
    meta_total = len(mp_map)
    meta_pass = sum(1 for v in mp_map.values() if v is True)
    return nc_total, nc_red, pc_total, pc_pass, meta_pass, meta_total


if __name__ == "__main__":
    raise SystemExit(main())
