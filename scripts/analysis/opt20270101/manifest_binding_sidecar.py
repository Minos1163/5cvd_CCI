"""只读 manifest / prereg / config / process_start sidecar 绑定与 append-only OOS deviation log。

治理立场（不可混淆）：
- 当所有可程序验证的哈希与时间戳绑定成立时，``evidence_chain_status = "EVIDENCE_CHAIN_BOUND"``，
  只表示证据链在密码学/时间戳层面可追溯绑定；任何绑定失败则为 ``"FAIL"`` 并列出失败项。
- ``governance_compliance_status`` 恒为 ``"NOT_EVALUATED"``（绝不自动给 PASS）：重启时 manifest 记录
  ``working_tree_dirty=True``、缺 ``prereg_hash`` 与 ``v2_restart_process_start_unix`` 内嵌字段，且未捕获
  未提交 diff 内容哈希与未跟踪文件清单哈希（如实标 ``UNKNOWN`` / ``NOT_RECORDED_IN_MANIFEST_AT_RESTART``），
  是否接受为合规 OOS 证据只能由 ``human_principal_post_readout_or_explicit_ruling`` 决定。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.analysis.opt20270101.baseline_reproduction import (
    BJT,
    UTC,
    sha256_bytes,
    sha256_file,
    write_json_lf,
)

EXPECTED_MANIFEST_SHA256 = "35b54edd7b2d691b3294cf66f86faca102e81098a9e13365f3ca515dbfe0a40e"
EXPECTED_PREREG_FILE_SHA256 = "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560"
EXPECTED_PREREG_CANONICAL_HASH = "82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730"
EXPECTED_CONFIG_RAW_CRLF_SHA256 = "b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea"
EXPECTED_CONFIG_LF_SHA256 = "b637ffb280fb8e97887ef12b4cb660fc4d49c549f0b6b6a3b48d324818758104"
EXPECTED_LOCKED_AT_UNIX = 1798267750
EXPECTED_RESTART_EPOCH = 1798271536
EXPECTED_START_TS = 1798272000

MANIFEST_REL = "logs/2026-12/2026-12-26/run_manifest-20261226T075216Z-b637ffb2.json"
PREREG_REL = "docs/plans/ai300_oos_prereg_v2.json"
PROCESS_LOG_REL = "logs/2026-12/2026-12-26/runtime.out.06.log"
DEFAULT_SIDECAR_REL = "reports/research/20270101_manifest_binding_sidecar.json"
DEFAULT_OOS_LOG_REL = "research/strategy_brainstorm_20270101/oos_deviation_log.jsonl"

EVENT_TYPES = frozenset({"offline_read", "offline_experiment", "offline_commit", "restart", "online_config_change"})
REQUIRED_EVENT_FIELDS = ("event_id", "event_type", "recorded_at_utc", "actor", "summary", "risk_tag")
OOS_RISK_TAG = "OOS_CONTAMINATION_RISK"
CONTAMINATION_LEVEL_BY_TYPE = {
    "offline_read": "LOW",
    "offline_experiment": "LOW",
    "offline_commit": "LOW",
    "restart": "HIGH",
    "online_config_change": "HIGH",
}


def append_oos_event(log_path, event: dict) -> bool:
    """以 append-only 方式追加一条 JSON 行；同 event_id 已存在则幂等返回 False（不重写旧字节）。

    并发契约：调用方需串行执行（单写者/串行调用场景，如离线 CLI 与 pytest）。本函数刻意不创建
    `.lock` 文件，以避免进程异常中断时在 `research/` 留下残留锁文件或 TOCTOU 清理竞争。
    """
    if not isinstance(event, dict):
        raise ValueError("event must be a dict")
    for k in REQUIRED_EVENT_FIELDS:
        if k not in event or not isinstance(event[k], str) or not event[k].strip():
            raise ValueError(f"missing or invalid required field: {k}")
    et = event["event_type"]
    if et not in EVENT_TYPES:
        raise ValueError(f"invalid event_type: {et}")
    if event["risk_tag"] != OOS_RISK_TAG:
        raise ValueError(f"risk_tag must be {OOS_RISK_TAG}")

    rec = dict(event)
    default_level = CONTAMINATION_LEVEL_BY_TYPE[et]
    lvl = rec.get("contamination_risk_level", default_level)
    if lvl not in ("LOW", "MEDIUM", "HIGH"):
        raise ValueError(f"invalid contamination_risk_level: {lvl}")
    if et in ("restart", "online_config_change") and lvl != "HIGH":
        raise ValueError(f"{et} requires contamination_risk_level=HIGH")
    rec["contamination_risk_level"] = lvl
    vr = rec.get("vps_restarted", False)
    if not isinstance(vr, bool):
        raise ValueError("vps_restarted must be bool")
    rec["vps_restarted"] = vr

    p = Path(log_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    existing_ids = set()
    old_bytes = b""
    if p.exists():
        old_bytes = p.read_bytes()
        for line in old_bytes.decode("utf-8").splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and obj.get("event_id"):
                existing_ids.add(obj["event_id"])
    if rec["event_id"] in existing_ids:
        return False

    payload = json.dumps(rec, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n"
    # 若旧文件末尾缺换行，仅在末尾补一个 LF（旧字节仍为严格前缀，不修改旧行内容）
    prefix_fix = b"\n" if (old_bytes and not old_bytes.endswith(b"\n")) else b""
    with open(p, "ab") as fh:
        fh.write(prefix_fix + payload)
    return True


def seed_initial_oos_events(log_path) -> int:
    """用固定 event_id 幂等播种初始只读/离线提交盘点事件；重复调用返回 0 且行数不变。"""
    events = [
        {
            "event_id": "oos-20270101-prereg-v2-f11-f13-readonly-inventory",
            "event_type": "offline_read",
            "recorded_at_utc": "2027-01-01T10:12:00Z",
            "actor": "workbuddy-offline-task1",
            "summary": "只读盘点预注册 v2（F11/F12）与 v2 重启 manifest（F13）：locked_at=1798267750、restart process_start=1798271536、start_ts=1798272000、working_tree_dirty=True；未修改预注册与 manifest。",
            "risk_tag": OOS_RISK_TAG,
            "contamination_risk_level": "LOW",
            "vps_restarted": False,
        },
        {
            "event_id": "oos-20270101-s6-baseline-isolation-offline-commit-5aa9a8f",
            "event_type": "offline_commit",
            "recorded_at_utc": "2027-01-01T10:09:05Z",
            "actor": "workbuddy-offline-task1",
            "summary": "记录本地离线基线测试隔离提交 5aa9a8fb80bee2ce5f198556411ce7f5de6802db（S6）：封存历史窗口 cutoff 与测试隔离，cost_headroom.py 的 window_cost_headroom 加 recorded_before_ts=end_ts 过滤；不改 src/ 与生产配置、不重启 VPS。",
            "risk_tag": OOS_RISK_TAG,
            "contamination_risk_level": "LOW",
            "vps_restarted": False,
            "commit_sha": "5aa9a8fb80bee2ce5f198556411ce7f5de6802db",
        },
        {
            "event_id": "oos-20270101-f01-f14-baseline-hash-offline-read",
            "event_type": "offline_read",
            "recorded_at_utc": "2027-01-01T12:05:00Z",
            "actor": "workbuddy-offline-task1",
            "summary": "只读核验 F01–F14 哈希与 W_all 基线复算（n=23、net=-62.7701、非镜像 AB 21 对中 14 对零差）：13 项工作树/封存口径核实，F10 工作树 sha 因 S6 修复变化但封存 git blob 与 classify_cost_headroom AST 完全一致。",
            "risk_tag": OOS_RISK_TAG,
            "contamination_risk_level": "LOW",
            "vps_restarted": False,
        },
        {
            "event_id": "oos-20270101-sidecar-reason-ledger-offline-audit",
            "event_type": "offline_experiment",
            "recorded_at_utc": "2027-01-01T12:30:00Z",
            "actor": "workbuddy-offline-task1",
            "summary": "离线只读计算 manifest sidecar 绑定、§5.4 stop provenance 分层审计与 §5.6 四账本隔离审计；未运行确认性 H1/H4/H5 Holm 裁决，未做 2×2 析因实验（NOT_EVALUATED），未访问交易所写接口。",
            "risk_tag": OOS_RISK_TAG,
            "contamination_risk_level": "LOW",
            "vps_restarted": False,
        },
    ]
    return sum(1 for ev in events if append_oos_event(log_path, ev))


def _git(root: Path, args: list[str], *, timeout: float = 30.0) -> str:
    return subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True, check=True, timeout=timeout).stdout.strip()


def build_manifest_binding_sidecar(root, *, write: bool = False, out_path=None, extra_meta: dict | None = None) -> dict:
    root = Path(root)
    m_p = root / MANIFEST_REL
    prereg_p = root / PREREG_REL
    cfg_rel_from_manifest = None

    m_bytes = m_p.read_bytes()
    m_sha = sha256_bytes(m_bytes)
    m = json.loads(m_bytes.decode("utf-8"))
    prereg_file_bytes = prereg_p.read_bytes()
    prereg_sha = sha256_bytes(prereg_file_bytes)
    prereg = json.loads(prereg_file_bytes.decode("utf-8"))

    cfg_rel = m["config_path"]
    cfg_rel_from_manifest = cfg_rel
    cfg_bytes = (root / cfg_rel_from_manifest).read_bytes()
    cfg_raw_sha = sha256_bytes(cfg_bytes)
    cfg_lf_sha = sha256_bytes(cfg_bytes.replace(b"\r\n", b"\n"))

    # process_start 证据行程序定位（核验含精确 UTC 时间戳）
    log_p = root / PROCESS_LOG_REL
    raw_lines = log_p.read_bytes().splitlines(keepends=True)
    needle_a = b"AI300_DRY_RUN process_start @"
    needle_b = b"2026-12-26 07:52:16 UTC"
    matches = [(i + 1, ln) for i, ln in enumerate(raw_lines) if needle_a in ln and needle_b in ln]
    line_no = matches[0][0] if matches else None
    raw_ln = matches[0][1] if matches else b""
    eol_style = "CRLF" if raw_ln.endswith(b"\r\n") else ("LF" if raw_ln.endswith(b"\n") else "NO_EOL")
    raw_no_eol = raw_ln.rstrip(b"\r\n")
    line_text = raw_no_eol.decode("utf-8")
    line_sha_no_eol = sha256_bytes(raw_no_eol)
    line_sha_with_eol = sha256_bytes(raw_ln)

    # epoch 1798271536 与行文本/UTC/B JT 双向程序换算核验
    restart_epoch = EXPECTED_RESTART_EPOCH
    dt_utc = dt.datetime.fromtimestamp(restart_epoch, tz=UTC)
    epoch_utc_iso = dt_utc.isoformat()
    epoch_bjt_str = dt_utc.astimezone(BJT).strftime("%Y-%m-%d %H:%M:%S")
    parsed_ts_from_text = int(dt.datetime.strptime("2026-12-26 07:52:16 UTC", "%Y-%m-%d %H:%M:%S %Z").replace(tzinfo=UTC).timestamp())
    started_at_epoch_from_iso = int(dt.datetime.strptime(m["started_at_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp())

    # prereg canonical hash（排除自引用 prereg_hash 字段）
    prereg_body = {k: v for k, v in prereg.items() if k != "prereg_hash"}
    canon_compact_bytes = json.dumps(prereg_body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    canon_compact_sha = sha256_bytes(canon_compact_bytes)
    canon_default_sep_sha = sha256_bytes(json.dumps(prereg_body, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    locked_at = int(prereg["locked_at_unix"])
    restart_epoch_formula_base = max(locked_at, restart_epoch)
    start_ts_calc = ((restart_epoch_formula_base + 899) // 900) * 900
    start_ts = start_ts_calc
    start_dt_utc = dt.datetime.fromtimestamp(start_ts, tz=UTC)

    a_json = json.loads((root / "reports/analysis/weekly_20270101/attribution_20261226_20270101.json").read_text(encoding="utf-8"))
    a_pr = a_json["prereg_v2_interim_status"]

    head_commit = _git(root, ["rev-parse", "HEAD"])
    runtime_commit_full = _git(root, ["rev-parse", f"{m['git_commit']}^{{commit}}"])
    src_diff_stat = _git(root, ["diff", "--stat", f"{m['git_commit']}..HEAD", "--", "src/"])
    src_diff_names = _git(root, ["diff", "--name-only", f"{m['git_commit']}..HEAD", "--", "src/"])
    is_anc = subprocess.run(["git", "merge-base", "--is-ancestor", m["git_commit"], "HEAD"], cwd=str(root), timeout=30).returncode == 0

    manifest_binding = {
        "manifest_path": MANIFEST_REL,
        "manifest_file_sha256": m_sha,
        "expected_manifest_sha256": EXPECTED_MANIFEST_SHA256,
        "manifest_sha_matches_expected": m_sha == EXPECTED_MANIFEST_SHA256,
        "git_commit": m.get("git_commit"),
        "git_branch_recorded_in_manifest": m.get("git_branch"),
        "started_at_utc": m.get("started_at_utc"),
        "working_tree_dirty": m.get("working_tree_dirty"),
        "config_path": cfg_rel_from_manifest,
        "config_sha256": m.get("config_sha256"),
        "config_raw_crlf_sha256": cfg_raw_sha,
        "config_lf_normalized_sha256": cfg_lf_sha,
        "config_lf_sha_matches_manifest": cfg_lf_sha == m.get("config_sha256") == EXPECTED_CONFIG_LF_SHA256,
        "config_raw_crlf_sha256_matches_expected_local_crlf": cfg_raw_sha == EXPECTED_CONFIG_RAW_CRLF_SHA256,
        "config_raw_crlf_differs_from_lf_note": "本地 config 为 CRLF 行尾，原始字节 sha 与 manifest 的 LF 规范化口径 sha 不同；manifest.config_sha256 对应 LF 规范化字节。",
        "exit_mode": m.get("exit_mode"),
        "main_ledger_exit_mode_guard": m.get("main_ledger_exit_mode_guard"),
        "exit_mode_guard_verified": m.get("exit_mode") == "legacy" and m.get("main_ledger_exit_mode_guard") == "LOCKED_TO_CONFIG",
        "schema_version": m.get("schema_version"),
        "lifecycle_caliber_version": m.get("lifecycle_caliber_version"),
        "reason_schema_version": m.get("reason_schema_version"),
        "pnl_schema_version": m.get("pnl_schema_version"),
        "pnl_accounting_mode": m.get("pnl_accounting_mode"),
        "prereg_hash_present_in_manifest": "prereg_hash" in m,
        "v2_restart_process_start_unix_present_in_manifest": "v2_restart_process_start_unix" in m,
        "manifest_missing_fields": [k for k in ("prereg_hash", "v2_restart_process_start_unix") if k not in m],
        "manifest_missing_fields_gap_note": "F13 生成于旧 schema，仅落 working_tree_dirty=True，未内嵌 prereg_hash 与 v2_restart_process_start_unix；sidecar 通过只读外部证据行与 F11 重算哈希补齐证据绑定，但不回填修改 F13。",
    }

    process_start_evidence = {
        "file_path": PROCESS_LOG_REL,
        "line_number": line_no,
        "expected_line_number_verified": line_no == 396,
        "match_count_for_timestamp_and_process_start": len(matches),
        "line_text": line_text,
        "line_ending_style": eol_style,
        "line_sha256": line_sha_no_eol,
        "line_sha256_without_eol": line_sha_no_eol,
        "line_sha256_with_eol": line_sha_with_eol,
        "line_sha256_convention_note": "字段 line_sha256 与 line_sha256_without_eol 采用「不含行尾换行符（LF/CRLF）的 UTF-8 字节」口径；line_sha256_with_eol 另列含原始行尾（本文件为 LF）字节 sha 以便交叉复核。",
        "epoch": restart_epoch,
        "epoch_matches_timestamp_parsed_from_line": parsed_ts_from_text == restart_epoch,
        "epoch_matches_manifest_started_at_utc": started_at_epoch_from_iso == restart_epoch,
        "epoch_utc_iso": epoch_utc_iso,
        "epoch_utc_str": dt_utc.strftime("%Y-%m-%d %H:%M:%S"),
        "epoch_bjt_str": epoch_bjt_str,
        "matches_a_prereg_interim_status_restart_unix": a_pr["v2_restart_process_start_unix"] == restart_epoch and a_pr["process_start_evidence_line_text"] == line_text,
    }

    prereg_binding = {
        "file_path": PREREG_REL,
        "file_sha256": prereg_sha,
        "expected_file_sha256": EXPECTED_PREREG_FILE_SHA256,
        "file_sha_matches_expected": prereg_sha == EXPECTED_PREREG_FILE_SHA256,
        "prereg_version": prereg.get("prereg_version") or prereg.get("version"),
        "prereg_hash_embedded_in_file": prereg.get("prereg_hash"),
        "prereg_hash_algorithm_declared_in_file": prereg.get("prereg_hash_algorithm"),
        "prereg_hash_canonical_compact": canon_compact_sha,
        "expected_prereg_hash_canonical_compact": EXPECTED_PREREG_CANONICAL_HASH,
        "canonical_compact_hash_matches": canon_compact_sha == EXPECTED_PREREG_CANONICAL_HASH == prereg.get("prereg_hash") == a_pr["prereg_hash_recalc_canonical_compact"],
        "prereg_hash_default_separators": canon_default_sep_sha,
        "separator_caliber_note": "canonical compact 口径：json.dumps(prereg_剔除_prereg_hash键后对象, sort_keys=True, separators=(',',':'), ensure_ascii=False).encode('utf-8')；默认分隔符带空格 sha=a8b3a4c2… 不同，已记录但不作为正式口径。",
        "locked_at_unix": locked_at,
        "locked_at_unix_matches_expected_and_a": locked_at == EXPECTED_LOCKED_AT_UNIX == a_pr["locked_at_unix"],
        "start_ts": start_ts,
        "start_ts_formula": "start_ts = ceil_to_900(max(locked_at_unix, v2_restart_process_start_unix))",
        "start_ts_matches_a_and_1798272000": start_ts == EXPECTED_START_TS == a_pr["start_ts"],
        "start_ts_bjt": start_dt_utc.astimezone(BJT).strftime("%Y-%m-%d %H:%M:%S"),
        "start_ts_utc": start_dt_utc.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
        "start_ts_bjt_iso": start_dt_utc.astimezone(BJT).isoformat(),
        "start_ts_utc_iso": start_dt_utc.isoformat(),
        "start_minus_restart_epoch_seconds": start_ts - restart_epoch,
        "end_ts": start_ts + 14 * 86400,
        "end_ts_bjt": dt.datetime.fromtimestamp(start_ts + 14 * 86400, tz=BJT).strftime("%Y-%m-%d %H:%M:%S"),
        "readout_ts": start_ts + 14 * 86400 + 48 * 3600,
        "readout_ts_bjt": dt.datetime.fromtimestamp(start_ts + 14 * 86400 + 48 * 3600, tz=BJT).strftime("%Y-%m-%d %H:%M:%S"),
    }

    code_commit_binding = {
        "runtime_process_git_commit": m.get("git_commit"),
        "runtime_process_git_commit_full": runtime_commit_full,
        "sidecar_generated_at_git_head": head_commit,
        "head_will_move_with_subsequent_task_commits_note": "sidecar_generated_at_git_head 如实记录本 sidecar 文件生成时刻的 git HEAD；随后提交任务文件会使 HEAD 前移，属正常版本演进，不重写本快照字段。",
        "runtime_commit_is_ancestor_of_head": is_anc,
        "src_diff_9814ae6_to_head_stat": src_diff_stat,
        "src_diff_9814ae6_to_head_name_only": src_diff_names,
        "src_diff_9814ae6_to_head_empty": (src_diff_names == "" and src_diff_stat == ""),
        "post_runtime_commit_changes_are_offline_only_for_src": bool(src_diff_names == ""),
        "note": "运行进程 commit（9814ae6）之后的提交均为离线测试/文档/审计脚本提交；git diff 9814ae6..HEAD -- src/ 实测为空（未改生产 src/）。",
    }

    checks = {
        "manifest_file_sha_matches": manifest_binding["manifest_sha_matches_expected"],
        "config_lf_sha_matches_manifest": manifest_binding["config_lf_sha_matches_manifest"],
        "config_raw_crlf_sha_matches_known_local": manifest_binding["config_raw_crlf_sha256_matches_expected_local_crlf"],
        "exit_mode_guard_ok": manifest_binding["exit_mode_guard_verified"],
        "process_start_line_396_and_epoch_verified": bool(
            process_start_evidence["expected_line_number_verified"]
            and process_start_evidence["match_count_for_timestamp_and_process_start"] == 1
            and process_start_evidence["epoch_matches_timestamp_parsed_from_line"]
            and process_start_evidence["epoch_matches_manifest_started_at_utc"]
            and process_start_evidence["matches_a_prereg_interim_status_restart_unix"]
        ),
        "prereg_file_sha_matches": prereg_binding["file_sha_matches_expected"],
        "prereg_canonical_compact_hash_matches": prereg_binding["canonical_compact_hash_matches"],
        "prereg_times_and_start_ts_verified": bool(
            prereg_binding["locked_at_unix_matches_expected_and_a"]
            and prereg_binding["start_ts_matches_a_and_1798272000"]
            and prereg_binding["start_ts_bjt"] == "2026-12-26 16:00:00"
            and prereg_binding["start_ts_utc"] == "2026-12-26 08:00:00"
            and prereg_binding["start_minus_restart_epoch_seconds"] == 464
        ),
        "src_untouched_since_runtime_commit": code_commit_binding["src_diff_9814ae6_to_head_empty"],
        "manifest_working_tree_dirty_true_as_recorded": m.get("working_tree_dirty") is True,
    }
    failed = sorted([k for k, v in checks.items() if not v])
    evidence_status = "EVIDENCE_CHAIN_BOUND" if not failed else "FAIL"

    out = {
        "sidecar_id": "20270101_manifest_binding_sidecar",
        "schema_sidecar_version": "manifest-sidecar-v1-20270101",
        "read_only_binding": True,
        "original_files_modified": False,
        "evidence_chain_status": evidence_status,
        "evidence_chain_failed_checks": failed,
        "evidence_chain_binding_checks": checks,
        "governance_compliance_status": "NOT_EVALUATED",
        "governance_decision_owner": "human_principal_post_readout_or_explicit_ruling",
        "governance_note": "证据链哈希绑定 != OOS 治理合规 PASS。重启 manifest 记录 working_tree_dirty=True、缺 prereg_hash 与 v2_restart_process_start_unix，且未记录未提交 diff 内容哈希与未跟踪文件清单哈希；是否采信为有效 OOS 证据只能由 human_principal 在 readout 后或显式裁决决定，本脚本恒不输出 PASS。",
        "manifest_binding": manifest_binding,
        "process_start_evidence": process_start_evidence,
        "prereg_binding": prereg_binding,
        "code_commit_binding": code_commit_binding,
        "uncommitted_diff_content_hash_at_restart": "UNKNOWN",
        "untracked_file_inventory_hash_at_restart": "UNKNOWN",
        "unknown_reason_code": "NOT_RECORDED_IN_MANIFEST_AT_RESTART",
        "unknown_fields_reason_detail": "F13 manifest 仅记录 working_tree_dirty=True，未写入未提交补丁内容哈希（git diff 内容）或重启时未跟踪文件清单及其内容哈希；事后无法从现有日志无损重建当时精确未提交字节状态，故按纪律标 UNKNOWN 而不猜测。",
        "online_confirmatory_execution_status": "NOT_RUN",
        "confirmatory_h1_h4_h5_holm_status": "NOT_RUN",
        "confirmatory_holm_evaluated": False,
        "orders_submitted": 0,
        "exchange_mutation_enabled": False,
        "vps_restarted": False,
        "network_access_performed": False,
    }
    if extra_meta:
        out["generation_extra_meta"] = dict(extra_meta)
    if write or out_path is not None:
        target = Path(out_path) if out_path is not None else root / DEFAULT_SIDECAR_REL
        write_json_lf(target, out)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成只读 manifest 绑定 sidecar 并幂等播种 OOS deviation log")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    ap.add_argument("--out", default=None)
    ap.add_argument("--log", default=None)
    ap.add_argument("--skip-log-seed", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    log_path = Path(args.log).resolve() if args.log else root / DEFAULT_OOS_LOG_REL
    added = 0
    if not args.skip_log_seed:
        added = seed_initial_oos_events(log_path)
    out_path = Path(args.out).resolve() if args.out else root / DEFAULT_SIDECAR_REL
    sc = build_manifest_binding_sidecar(
        root, write=True, out_path=out_path,
        extra_meta={"oos_log_path": str(log_path.relative_to(root)).replace("\\", "/"), "oos_log_seed_events_added_this_run": added},
    )
    print(json.dumps({
        "evidence_chain_status": sc["evidence_chain_status"],
        "governance_compliance_status": sc["governance_compliance_status"],
        "failed_checks": sc["evidence_chain_failed_checks"],
        "out": str(out_path),
        "log": str(log_path),
        "log_seed_added": added,
    }, ensure_ascii=False))
    return 0 if sc["evidence_chain_status"] == "EVIDENCE_CHAIN_BOUND" else 1


if __name__ == "__main__":
    raise SystemExit(main())
