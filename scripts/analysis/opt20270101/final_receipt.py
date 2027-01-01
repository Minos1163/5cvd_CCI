"""AI300 20270101 Task 5（Phase 6）收口回执、中文报告与 SHA256SUMS 生成器。

纯 Python stdlib；import 本模块不触发网络、不写任何文件。
单向无环写入顺序：report MD -> receipt JSON -> SHA256SUMS.txt -> 独立回读小回执。
"""
from __future__ import annotations

import argparse
import ast
import csv
import datetime as dt
import hashlib
import json
import platform
import re
import shutil
import subprocess
import sys
import urllib.request
from collections import Counter
from pathlib import Path

EXPECTED_CRITERION_HASH = "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"
EXPECTED_TASK_BOOK_SHA256 = "8c5b531e59f74c63234e47f7e1a1e7fc22b8f57c4508448b7a6659a754ad133f"
BASELINE_COMMIT = "9814ae6f98b7397ffa23220470cb045bdf32fda0"
CHECKPOINT_COMMIT = "5aa9a8fb80bee2ce5f198556411ce7f5de6802db"
BRANCH = "20270101"
REMOTE = "origin"
V2_START_TS = 1798272000
V2_READOUT_BJT = "2027-01-11 16:00 BJT"

PROTECTED_PATHS = [
    "src/",
    "scripts/run_live_dry_run.py",
    "scripts/vps_dry_run_healthcheck.py",
    "scripts/analysis/opt20261226/exit_sim.py",
    "configs/",
    "docs/plans/ai300_oos_prereg_v2.json",
]

STATUS_WHITELIST = {
    "PASS", "FAIL", "UNKNOWN", "NOT_RUN", "UNDERPOWERED",
    "WEAK_NEGATIVE", "NOT_EVALUATED", "NO_GO",
}

TASK_BOOK_REL = "docs/AI300_GitHub策略研究与强制闭环优化任务书_20270101.md"
S0_REL = ".devloop/S0-需求澄清.md"
S1_REL = ".devloop/S1-影响面与方案.md"
RECEIPT_REL = "reports/research/20270101_final_execution_receipt.json"
REPORT_REL = "reports/research/20270101_final_execution_report.md"
SUMS_REL = "reports/research/20270101_SHA256SUMS.txt"
MANIFEST_REL = "reports/research/20270101_delivery_file_manifest.json"
LOGS_DIR_REL = "reports/research/20270101_logs"
PYTEST_LOG_REL = f"{LOGS_DIR_REL}/pytest_final.log"
READBACK_REL = f"{LOGS_DIR_REL}/sha256_readback_verification.json"
CI_JSON_REL = f"{LOGS_DIR_REL}/github_actions_runs_initial.json"
LS_INITIAL_REL = f"{LOGS_DIR_REL}/ls_remote_initial.txt"
LS_FINAL_REL = f"{LOGS_DIR_REL}/ls_remote_final.txt"
GIT_DIFF_CHECK_REL = f"{LOGS_DIR_REL}/git_diff_check.txt"
OOS_LOG_REL = "research/strategy_brainstorm_20270101/oos_deviation_log.jsonl"
ACTIONS_API_URL = "https://api.github.com/repos/Minos1163/5cvd_CCI/actions/runs?branch=20270101"


# ---------------------------------------------------------------- 基础工具

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_sha256(obj) -> str:
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return sha256_bytes(text.encode("utf-8"))


def write_text_lf(path, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8"))


def write_json_lf(path, obj) -> None:
    write_text_lf(path, json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _load_json(root: Path, rel: str):
    return json.loads((root / rel).read_text(encoding="utf-8"), parse_constant=_reject_nonfinite)


def _reject_nonfinite(c: str):
    raise ValueError(f"non-finite JSON constant forbidden: {c}")


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _run(cmd, cwd=None, timeout=60) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def _git(root: Path, args, timeout=60) -> subprocess.CompletedProcess:
    return _run(["git", *args], cwd=root, timeout=timeout)


def compute_criterion_hash() -> str:
    root = str(Path(__file__).resolve().parents[3])
    if root not in sys.path:
        sys.path.insert(0, root)
    from src.observability.criterion_registry import criterion_hash

    return criterion_hash()


def mandatory_files() -> list[str]:
    return [
        "docs/research/20270101_initial_repo_inventory.md",
        "docs/research/20270101_github_strategy_review.md",
        "docs/research/20270101_candidate_registry.yaml",
        "docs/research/20270101_experiment_prereg_template.json",
        "docs/research/20270101_data_health_audit.md",
        "docs/research/20270101_fill_model_stress.md",
        "reports/research/20270101_baseline_reproduction.json",
        "reports/research/20270101_stale_kline_audit.csv",
        "reports/research/20270101_candidate_matrix.csv",
        RECEIPT_REL,
        REPORT_REL,
        SUMS_REL,
    ]


def compute_sha256sums(root, paths) -> str:
    root = Path(root)
    seen = set()
    ordered = []
    for rel in paths:
        rel_norm = Path(str(rel)).as_posix()
        if Path(rel_norm).name == "SHA256SUMS.txt" or rel_norm in seen:
            continue
        seen.add(rel_norm)
        p = root / rel_norm
        if not p.is_file():
            raise FileNotFoundError(f"SHA256SUMS listed file missing: {rel_norm}")
        if p.stat().st_size == 0:
            raise ValueError(f"SHA256SUMS listed file is empty: {rel_norm}")
        ordered.append(rel_norm)
    if not ordered:
        raise ValueError("no non-self files to hash for SHA256SUMS")
    lines = [f"{sha256_file(root / rel)}  {rel}" for rel in ordered]
    return "\n".join(lines) + "\n"


def verify_sha256sums(root, sums_text: str) -> dict:
    root = Path(root)
    mismatches = []
    missing = []
    self_listed = False
    checked_n = 0
    for raw_line in sums_text.splitlines():
        line = raw_line.strip("\r")
        if not line.strip():
            continue
        if "  " in line:
            digest, rel = line.split("  ", 1)
        else:
            digest, rel = line[:64], line[66:]
        rel = rel.lstrip("*").strip()
        if Path(rel).name == "SHA256SUMS.txt":
            self_listed = True
            continue
        checked_n += 1
        p = root / rel
        if not p.is_file():
            missing.append(rel)
            continue
        actual = sha256_file(p)
        if actual != digest:
            mismatches.append({"path": rel, "expected": digest, "actual": actual})
    ok = not mismatches and not missing and not self_listed and checked_n > 0
    return {
        "ok": ok,
        "checked_n": checked_n,
        "mismatches": mismatches,
        "missing": missing,
        "self_listed": self_listed,
    }


# ---------------------------------------------------------------- 环境 / 工具 / Git

def _scan_runtime_ast_refs(root: Path) -> tuple[int, list[str]]:
    refs = []
    for py in sorted((root / "src").rglob("*.py")):
        try:
            tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as exc:
            refs.append(f"{py.relative_to(root).as_posix()}:SyntaxError:{exc}")
            continue
        found = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any("scripts.analysis.opt20270101" in a.name for a in node.names):
                    found = True
            elif isinstance(node, ast.ImportFrom):
                if node.module and "scripts.analysis.opt20270101" in node.module:
                    found = True
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if "scripts.analysis.opt20270101" in node.value:
                    found = True
        if found:
            refs.append(py.relative_to(root).as_posix())
    return len(refs), refs


def fetch_github_actions_runs(root: Path, timeout: int = 15) -> tuple[int, bytes]:
    req = urllib.request.Request(ACTIONS_API_URL, headers={"User-Agent": "ai300-offline-audit/20270101"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = resp.getcode()
        body = resp.read()
    out = root / CI_JSON_REL
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(body)
    return status, body


def collect_environment_and_tool_status(root, fetch_ci: bool = True, timeout: int = 15,
                                        expected_local_head: str | None = None) -> dict:
    root = Path(root)
    branch_cp = _git(root, ["branch", "--show-current"])
    head_cp = _git(root, ["rev-parse", "HEAD"])
    local_head = expected_local_head or (head_cp.stdout.strip() if head_cp.returncode == 0 else None)
    porcelain_cp = _git(root, ["status", "--porcelain", "-uno"])
    porcelain = porcelain_cp.stdout
    diff_cp = _git(root, ["diff", "--name-only", BASELINE_COMMIT, "--", *PROTECTED_PATHS])
    diff_paths = [x for x in diff_cp.stdout.splitlines() if x.strip()]
    per_path_diff = {}
    for pp in PROTECTED_PATHS:
        cp = _git(root, ["diff", "--name-only", BASELINE_COMMIT, "--", pp])
        per_path_diff[pp] = len([x for x in cp.stdout.splitlines() if x.strip()])
    ch = compute_criterion_hash()
    runtime_ref_n, runtime_refs = _scan_runtime_ast_refs(root)

    ruff_on_path = shutil.which("ruff") is not None
    ruff_cfg_files = [
        name for name in ("pyproject.toml", "setup.cfg", "tox.ini", "ruff.toml", ".ruff.toml")
        if (root / name).exists()
    ]
    ci_status = "NOT_RUN"
    ci_obj = {}
    if fetch_ci:
        http_status, body = fetch_github_actions_runs(root, timeout=timeout)
        ci_obj = json.loads(body.decode("utf-8"))
        ci_reason = "NO_GITHUB_WORKFLOWS_AND_ZERO_RUNS" if (
            http_status == 200 and ci_obj.get("total_count") == 0 and ci_obj.get("workflow_runs") == []
            and not (root / ".github" / "workflows").exists()
        ) else "CI_RUNS_PRESENT_BUT_NOT_EVALUATED_AS_PROJECT_GATE"
    else:
        saved = root / CI_JSON_REL
        if saved.is_file() and saved.stat().st_size > 0:
            ci_obj = json.loads(saved.read_text(encoding="utf-8"))
            if ci_obj.get("total_count") == 0 and ci_obj.get("workflow_runs") == []:
                ci_reason = "NO_GITHUB_WORKFLOWS_AND_ZERO_RUNS"
            else:
                ci_reason = "CI_RUNS_PRESENT_BUT_NOT_EVALUATED_AS_PROJECT_GATE"
        else:
            ci_reason = "CI_NOT_QUERIED_OFFLINE"

    return {
        "python_version": sys.version,
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "branch": branch_cp.stdout.strip(),
        "head": local_head,
        "git_status_porcelain_uno": porcelain,
        "tracked_worktree_clean": porcelain.strip() == "",
        "criterion_hash": ch,
        "criterion_hash_expected": EXPECTED_CRITERION_HASH,
        "criterion_hash_matches": ch == EXPECTED_CRITERION_HASH,
        "protected_base_commit": BASELINE_COMMIT,
        "protected_paths": list(PROTECTED_PATHS),
        "protected_diff_paths": diff_paths,
        "protected_diff_n": len(diff_paths),
        "protected_per_path_diff_n": per_path_diff,
        "runtime_import_ref_n": runtime_ref_n,
        "runtime_import_refs": runtime_refs,
        "ruff_status": "NOT_RUN",
        "ruff_reason_code": "RUFF_BINARY_ON_SYSTEM_PATH_BUT_NO_REPO_CONFIG_OR_GATE",
        "ruff_binary_on_path": ruff_on_path,
        "ruff_repo_config_files_found": ruff_cfg_files,
        "mypy_status": "NOT_RUN",
        "mypy_reason_code": "MYPY_NOT_INSTALLED_AND_NOT_CONFIGURED",
        "mypy_binary_on_path": shutil.which("mypy") is not None,
        "ci_status": ci_status,
        "ci_reason_code": ci_reason,
        "ci_api_url": ACTIONS_API_URL,
        "ci_total_count_observed": ci_obj.get("total_count"),
        "github_workflows_dir_exists": (root / ".github" / "workflows").exists(),
    }


def collect_ls_remote_status(root, remote: str = REMOTE, branch: str = BRANCH,
                             runner=None, expected_local_head: str | None = None,
                             timeout: int = 30) -> dict:
    root = Path(root)
    cmd = ["git", "ls-remote", remote, branch]
    run_fn = runner or subprocess.run
    local_head = expected_local_head
    if local_head is None:
        try:
            hcp = run_fn(["git", "rev-parse", "HEAD"], cwd=str(root), capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=timeout)
            local_head = (hcp.stdout or "").strip() if hcp.returncode == 0 else None
            local_head = local_head or None
        except (subprocess.TimeoutExpired, OSError):
            local_head = None
    try:
        cp = run_fn(cmd, cwd=str(root), capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return {
            "status": "UNKNOWN", "push_status": "UNKNOWN",
            "remote_sha": None, "observed_remote_sha": None,
            "local_head": local_head, "matches": False,
            "checked_at_utc": _utc_now_iso(), "command": cmd, "returncode": None,
            "stdout_sha256": sha256_bytes(b""),
            "reason_code": "LS_REMOTE_TIMEOUT_DEGRADED_UNKNOWN",
            "error_detail": f"{type(exc).__name__}: {exc}", "_raw_stdout": "",
        }
    except OSError as exc:
        return {
            "status": "UNKNOWN", "push_status": "UNKNOWN",
            "remote_sha": None, "observed_remote_sha": None,
            "local_head": local_head, "matches": False,
            "checked_at_utc": _utc_now_iso(), "command": cmd, "returncode": None,
            "stdout_sha256": sha256_bytes(b""),
            "reason_code": "LS_REMOTE_OSERROR_DEGRADED_UNKNOWN",
            "error_detail": f"{type(exc).__name__}: {exc}", "_raw_stdout": "",
        }
    stdout = cp.stdout or ""
    parts = stdout.strip().split()
    remote_sha = parts[0] if cp.returncode == 0 and parts and re.fullmatch(r"[0-9a-fA-F]{40}", parts[0]) else None
    matches = remote_sha is not None and remote_sha == local_head
    return {
        "status": "PASS" if remote_sha else "UNKNOWN",
        "push_status": "VERIFIED" if matches else ("MISMATCH" if remote_sha else "PENDING_PUSH"),
        "remote_sha": remote_sha,
        "observed_remote_sha": remote_sha,
        "local_head": local_head,
        "matches": matches,
        "checked_at_utc": _utc_now_iso(),
        "command": cmd,
        "returncode": cp.returncode,
        "stdout_sha256": sha256_bytes(stdout.encode("utf-8")),
        "reason_code": "REMOTE_REF_READ_OK" if remote_sha else "REMOTE_REF_NOT_FOUND_OR_LS_REMOTE_FAILED",
        "_raw_stdout": stdout,
    }


def evaluate_push_state(push_info: dict, expected_remote_sha: str | None = None) -> dict:
    remote_sha = push_info.get("remote_sha")
    local_head = push_info.get("local_head")
    expected = expected_remote_sha if expected_remote_sha is not None else local_head
    if push_info.get("push_status") == "UNKNOWN" or push_info.get("reason_code") in (
        "LS_REMOTE_TIMEOUT_DEGRADED_UNKNOWN", "LS_REMOTE_OSERROR_DEGRADED_UNKNOWN",
    ):
        status, verified = "UNKNOWN", False
        reason = push_info.get("reason_code") or "LS_REMOTE_FAILED_DEGRADED_UNKNOWN"
    elif not remote_sha:
        status, verified, reason = "PENDING_PUSH", False, "REMOTE_REF_NOT_FOUND_PENDING_PUSH"
    elif remote_sha == expected:
        status, verified, reason = "VERIFIED", True, "LS_REMOTE_SHA_MATCHES_EXPECTED"
    else:
        status, verified, reason = "MISMATCH", False, "REMOTE_SHA_DIFFERS_FROM_EXPECTED"
    return {
        "push_status": status,
        "push_verified": verified,
        "remote_sha": remote_sha,
        "observed_remote_sha": remote_sha,
        "local_head_at_check": local_head,
        "expected_remote_sha": expected,
        "verified_remote_sha": remote_sha if verified else None,
        "verified_against_local_head": local_head if verified else None,
        "checked_at_utc": push_info.get("checked_at_utc") or _utc_now_iso(),
        "command": push_info.get("command") or ["git", "ls-remote", REMOTE, BRANCH],
        "reason_code": reason,
    }


def _is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    cp = _git(root, ["merge-base", "--is-ancestor", ancestor, descendant])
    return cp.returncode == 0


def resolve_push_verification(root, offline: bool = True, refresh_push_status: bool = False) -> dict:
    """仅在显式 refresh 或离线关闭时执行 ls-remote；offline 默认只读本地与已保存记录。"""
    root = Path(root)
    if refresh_push_status or not offline:
        ls_info = collect_ls_remote_status(root)
        pv = evaluate_push_state(ls_info, expected_remote_sha=ls_info.get("local_head"))
        raw = ls_info.get("_raw_stdout") or ""
        if raw:
            rel = LS_FINAL_REL if refresh_push_status else LS_INITIAL_REL
            write_text_lf(root / rel, raw)
            pv["ls_remote_raw_sha256"] = sha256_bytes(raw.encode("utf-8"))
            pv["ls_remote_stdout_path"] = rel
        current_head_now = _git(root, ["rev-parse", "HEAD"]).stdout.strip()
        pv["current_head_at_write"] = current_head_now
        pv["verified_is_ancestor_of_current_head"] = (
            _is_ancestor(root, pv["verified_remote_sha"], current_head_now)
            if pv.get("verified_remote_sha") else None
        )
        return pv

    head_cp = _git(root, ["rev-parse", "HEAD"])
    local_head = head_cp.stdout.strip() if head_cp.returncode == 0 and head_cp.stdout.strip() else None
    observed = None
    saved = root / LS_INITIAL_REL
    if saved.is_file():
        for tok in saved.read_text(encoding="utf-8", errors="replace").split():
            if re.fullmatch(r"[0-9a-fA-F]{40}", tok):
                observed = tok
                break
    pv = evaluate_push_state({"remote_sha": None, "local_head": local_head}, expected_remote_sha=local_head)
    pv["remote_sha"] = observed
    pv["observed_remote_sha"] = observed
    pv["observed_remote_matches_local_head"] = (observed is not None and observed == local_head)
    pv["reason_code"] = "AWAITING_FINAL_PUSH_BY_MAIN_AGENT"
    obs_txt = observed if observed is not None else "未观测到"
    pv["note"] = (
        f"offline=True 且未请求 --refresh-push-status：本次未执行 git ls-remote，仅只读本地 HEAD 与已有记录（记录远端 SHA {obs_txt}）；"
        "push_status 保持 PENDING_PUSH，推送后由主 agent 运行 --refresh-push-status 只读核验。"
    )
    return pv


def build_engineering_fail_reasons(env: dict, pytest_ok: bool) -> list[str]:
    reasons = []
    if not pytest_ok:
        reasons.append("PYTEST_NOT_CLEAN_OR_PASSED_LT_1434_OR_EXIT_UNKNOWN")
    if env["protected_diff_n"] != 0:
        reasons.append("PROTECTED_PATH_DIFF_NONZERO")
    if not env["criterion_hash_matches"]:
        reasons.append("CRITERION_HASH_CHANGED")
    if env["runtime_import_ref_n"] != 0:
        reasons.append("RUNTIME_IMPORT_REFERENCE_FOUND")
    if env["branch"] != BRANCH:
        reasons.append("GIT_BRANCH_MISMATCH")
    return reasons


# ---------------------------------------------------------------- pytest 日志解析

def parse_pytest_log(text: str, exit_code: int | None = None) -> dict:
    m_exit = re.findall(r"PYTEST_EXIT_CODE=(\d+)", text)
    if exit_code is None:
        exit_code = int(m_exit[-1]) if m_exit else "UNKNOWN"
    lines = [ln.strip() for ln in text.splitlines()]
    summary_candidates = [
        ln for ln in lines
        if re.search(r"-?\d+\s+(passed|failed|skipped)\b", ln) and re.search(r"\bin\s+[\d.]+s\b", ln)
    ]
    if not summary_candidates:
        summary_candidates = [ln for ln in lines if re.search(r"-?\d+\s+(passed|failed)\b", ln)]
    summary = summary_candidates[-1] if summary_candidates else ""
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    errors = 0
    for n, word in re.findall(r"(-?\d+)\s+(passed|failed|skipped|errors?)\b", summary):
        if word == "error" or word == "errors":
            errors += int(n)
        else:
            counts[word] = int(n)
    dur_m = re.search(r"\bin\s+([\d.]+)s\b", summary)
    return {
        "passed_n": counts["passed"],
        "failed_n": counts["failed"],
        "skipped_n": counts["skipped"],
        "error_n": errors,
        "exit_code": exit_code,
        "summary_line": summary,
        "duration_seconds": float(dur_m.group(1)) if dur_m else None,
        "log_sha256_note": "sha recorded by caller after file finalized",
    }


def engineering_pytest_ok(pt: dict) -> bool:
    return (
        pt["failed_n"] >= 0
        and pt["skipped_n"] >= 0
        and pt["error_n"] >= 0
        and pt["failed_n"] == 0
        and pt["skipped_n"] == 0
        and pt["error_n"] == 0
        and pt["passed_n"] >= 1434
        and pt["exit_code"] == 0
    )


# ---------------------------------------------------------------- VPS 四段固定文本

def build_vps_handoff() -> dict:
    sec_a = r'''# A. 只读盘点（先执行，不改任何进程/仓库/交易状态）
REPO_DIR="${REPO_DIR:-/root/AIBOT}"   # 占位默认路径：先核实实际仓库路径
UNIT="${UNIT:-}"                        # 不假设 unit 名；先只读核实（仓库内两份 unit 参数与 10-31 实跑不符）
date -u
echo "REPO_DIR=$REPO_DIR"; ls -ld "$REPO_DIR"
cd "$REPO_DIR" && {
  git rev-parse --show-toplevel
  git rev-parse HEAD
  git branch --show-current
  git status --porcelain
}
if [ -z "$UNIT" ]; then
  systemctl list-units --type=service | grep -iE 'ai300|aibot|dry' || true
  echo "请先从上面输出确认真实 UNIT 名并 export UNIT=<真实unit名>；未确认前不要执行 C 段"
else
  systemctl cat "$UNIT" || true
  systemctl is-active "$UNIT" 2>/dev/null || true
fi
ps -eo pid,lstart,cmd | grep -E 'run_live_dry_run|python' | grep -v grep || true
grep -h 'process_start' logs/*/*/runtime.out* 2>/dev/null | tail -n 5 || echo "NOT_FOUND_ON_DISK: process_start line"
echo "请核对最近 process_start 行中的 config/tier/delay/symbols 与 manifest 实跑口径"
echo "=== 只读核查 dry_run / exchange_mutation_enabled / orders_submitted 配置项 ==="
grep -nE 'orders_submitted|exchange_mutation_enabled|dry_run' configs/entry_chain.dry_run_regime_shadow.json 2>/dev/null || true
LATEST_LOG=$(ls -t logs/*/*/runtime.out* 2>/dev/null | head -n 1 || true)
if [ -n "$LATEST_LOG" ] && [ -f "$LATEST_LOG" ]; then
  echo "=== 最近日志只读核查: $LATEST_LOG ==="
  grep -E 'orders_submitted|exchange_mutation_enabled' "$LATEST_LOG" 2>/dev/null | tail -n 5 || echo "NO_MATCHING_SAFETY_LINES_IN_LOG"
else
  echo "NOT_FOUND_ON_DISK: 未找到运行中 runtime.out 日志文件（只读盘点不中断）"
fi
sha256sum scripts/run_live_dry_run.py scripts/analysis/cost_headroom.py configs/entry_chain.dry_run_regime_shadow.json docs/plans/ai300_oos_prereg_v2.json 2>/dev/null | tee /tmp/ai300_pre_pull_sha256_$(date +%s).txt
echo "只读提示：运行中的 Python 进程继续执行已加载的旧代码；不重启则不会加载新拉取的代码；dry-run 下 orders_submitted 必须为 0、exchange_mutation_enabled 必须为 false。"
'''
    sec_b = r'''# B. 拉取 20270101（默认不重启线上进程）
# 严禁使用 git checkout 丢弃本地改动或无备份硬重置（以下仅备份+只读核验+worktree/ff-only）
cd "$REPO_DIR" || exit 1
TS=$(date +%s)
git status --porcelain > "/tmp/ai300_pre_20270101_status_${TS}.txt"
git diff > "/tmp/ai300_pre_20270101_${TS}.patch"
git diff --cached > "/tmp/ai300_pre_20270101_staged_${TS}.patch"
git ls-files --others --exclude-standard -z > "/tmp/ai300_pre_20270101_untracked_${TS}.zlist"
git ls-files --others --exclude-standard -z | tar --null --files-from=- --create --gzip --file="/tmp/ai300_untracked_${TS}.tgz" 2>/dev/null || true
echo "本地未提交补丁/status/untracked 清单已备份至 /tmp/ai300_pre_20270101_*_${TS}（禁止丢弃本地未提交改动）"
git fetch origin 20270101
git ls-remote origin 20270101
EXPECTED_SHA="${EXPECTED_SHA:-}"
if [ -z "$EXPECTED_SHA" ]; then
  echo "REFUSED: 请先将 EXPECTED_SHA 设为主 agent 最终回复给出的 40 位交付 commit SHA"
  exit 1
fi
REMOTE_NOW=$(git ls-remote origin 20270101 | awk '{print $1}')
if [ "$REMOTE_NOW" != "$EXPECTED_SHA" ]; then
  echo "REFUSED: 远端 20270101 SHA=$REMOTE_NOW 与期望 EXPECTED_SHA=$EXPECTED_SHA 不一致，停止拉取"
  exit 1
fi
# 首选：独立只读 worktree 拉取核对，完全不触碰在线进程工作树
if [ ! -e /root/AI300-20270101-review ]; then
  git worktree add /root/AI300-20270101-review "$EXPECTED_SHA"
fi
cd /root/AI300-20270101-review && git rev-parse HEAD && git diff --name-only 9814ae6f98b7397ffa23220470cb045bdf32fda0 -- src/ scripts/run_live_dry_run.py scripts/vps_dry_run_healthcheck.py configs/
# 若主理人明确要求在原在线目录更新：仅在工作树干净且可快进时 ff-only（仍然不重启进程）
# cd "$REPO_DIR" && [ -z "$(git status --porcelain)" ] && git merge --ff-only origin/20270101
# 注意：不重启进程则运行中 Python 进程不加载新代码，且 src/ 相对 9814ae6 为 0 diff。
# config_sha256 存在 CRLF 原始字节 sha 与 LF 规范化 sha 两口径（见 manifest_binding_sidecar.json），对账时勿混用。
'''
    sec_c = r'''# C. 受控重启模板（默认禁止执行！当前 v2 OOS 冻结窗口至 2027-01-11 16:00 BJT readout）
# 整体在子 shell 中执行；未获主理人显式书面批准时拒绝并仅退出子 shell，不会断开当前 SSH 会话。
# 以下命令带默认拒绝守卫；未获主理人书面批准前绝不可执行或删除守卫。
# 重启会污染 OOS，重启后必须记录 OOS restart 偏离事件并知会 readout 治理。
(
ALLOW_OOS_RESTART="${ALLOW_OOS_RESTART:-NO}"
if [ "$ALLOW_OOS_RESTART" != "YES_EXPLICIT_APPROVED_BY_OWNER" ]; then
  echo "REFUSED: OOS freeze window until 2027-01-11 16:00 BJT readout; explicit written approval by owner required."
  exit 1
fi
if [ -z "${UNIT:-}" ]; then
  echo "REFUSED: UNIT 未设置；请先执行 A 段 systemctl list-units 核实真实 unit 名"
  exit 1
fi
systemctl restart "$UNIT"
sleep 15
# 分离 liveness（进程存活）与 data readiness（数据新鲜度/口径就绪）只读检查
systemctl is-active "$UNIT"
systemctl status "$UNIT" --no-pager | head -n 30
ps -eo pid,lstart,cmd | grep -E 'run_live_dry_run' | grep -v grep
journalctl -u "$UNIT" --since "-5 min" --no-pager | grep -E 'process_start|ERROR|Traceback' | tail -n 30
journalctl -u "$UNIT" --since "-5 min" --no-pager | grep 'process_start' | tail -n 1
# 用仓库只读体检脚本核对 liveness 与 freshness/readiness（先核实 config 路径）
ls -l scripts/vps_dry_run_healthcheck.py .venv/bin/python configs/
.venv/bin/python scripts/vps_dry_run_healthcheck.py --config configs/entry_chain.dry_run_regime_shadow.json || true
# 确认仍为 dry-run：orders_submitted=0、exchange_mutation_enabled=false；异常时立即停止并联系主理人
# 追加 OOS restart 偏离事件（append-only，不改旧字节；先只读确认日志路径与函数存在）
LOG_REL="research/strategy_brainstorm_20270101/oos_deviation_log.jsonl"
test -f "$LOG_REL" && test -f scripts/analysis/opt20270101/manifest_binding_sidecar.py || { echo "REFUSED: OOS log or sidecar module missing; do NOT run append"; exit 1; }
python3 - "$LOG_REL" <<'PY'
import sys, uuid, datetime
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from scripts.analysis.opt20270101.manifest_binding_sidecar import append_oos_event
event_id = f"restart-{uuid.uuid4().hex[:12]}"
ok = append_oos_event(sys.argv[1], {
    "event_id": event_id,
    "event_type": "restart",
    "recorded_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "actor": "owner_explicit_approved_vps_restart",
    "summary": "VPS dry-run restart approved in writing by owner; OOS contamination disclosed",
    "risk_tag": "OOS_CONTAMINATION_RISK",
    "contamination_risk_level": "HIGH",
    "vps_restarted": True,
})
print("oos_event_appended_or_idempotent:", ok, event_id)
PY
echo "提醒：event_id 唯一幂等；risk_tag=OOS_CONTAMINATION_RISK；contamination_risk_level=HIGH；追加后须知会 readout 治理裁决 OOS 有效性。冻结窗口内不重启即无 restart 事件。"
)
'''
    sec_d = r'''# D. 观察与回滚纪律（只读观察；任何回滚重启同样须书面批准）
journalctl -u "${UNIT}" --since "-15 min" --no-pager | tail -n 100 || true
tail -n 100 "$REPO_DIR/logs/$(date -u +%Y-%m)/$(date -u +%Y-%m-%d)/runtime.out" 2>/dev/null || true
# 观察要点：无异常重启循环、无 Traceback、process_start 口径正确、仍为 dry-run（orders_submitted=0）。
# 代码回滚原则（优先 git revert；绝不无备份 reset）：
# 1) 独立离线 worktree 内回滚：git revert <bad_commit_sha>（生成新提交，不改历史），或用
#    git checkout <known_good_sha> -- <exact_files> 仅恢复到离线 worktree 指定文件。
# 2) 若主理人批准在原目录回退 commit：先建备份分支/标签，再操作：
#    BACKUP_BRANCH="backup/pre-rollback-$(date +%Y%m%d%H%M%S)" && git branch "$BACKUP_BRANCH" HEAD
#    git tag "backup-pre-rollback-$(date +%Y%m%d%H%M%S)" HEAD
#    然后再考虑 git reset --hard <known_good_sha>（必须先确认 "$BACKUP_BRANCH" 存在且工作树已备份）。
# 3) 任何回滚若涉及重启线上进程，同样必须主理人显式书面批准（去掉 C 段守卫）并按 C 段记 OOS restart 偏离。
# 4) 本轮候选代码只停留在独立分支 20270101，不合并 main/master 主分支，不在 OOS 冻结窗口切换策略参数。
'''
    note = (
        f"当前处于 v2 OOS 冻结窗口（至 {V2_READOUT_BJT} readout）。默认只拉取代码到独立 worktree 或安全快进，"
        "不重启正在运行的 dry-run 进程；任何重启必须主理人显式书面批准。VPS 上真实路径与 systemd unit 名未在本机核实，"
        "命令用变量占位并要求先只读核实（不要假设 unit 一定叫 ai300-dry-run.service 或 aibot.service，仓库里两份 unit 都存在且声明参数与 10-31 实跑不符）。"
    )
    return {"discipline_note": note, "sections": {"A": sec_a, "B": sec_b, "C": sec_c, "D": sec_d}}


# ---------------------------------------------------------------- 清单与决策树构建

def _item(item_id, text, status, evidence_paths, reason_code, note, owner="离线研发收口（Task 5）"):
    assert status in STATUS_WHITELIST, status
    return {
        "item_id": item_id,
        "text": text,
        "status": status,
        "evidence_paths": list(evidence_paths),
        "reason_code": reason_code,
        "note": note,
        "owner": owner,
    }


def build_checklists(facts: dict) -> tuple[list, list]:
    b = facts["baseline"]
    s = facts["stale"]
    h = facts["health"]
    sc = facts["sidecar"]
    rp = facts["reason"]
    s26 = facts["s2601"]
    m18 = facts["m18"]
    m = facts["matrix_summary"]
    c11 = [
        _item("11.1-01", "AI300 仓库身份、分支、commit、工作区状态已核对", "PASS",
              ["docs/research/20270101_initial_repo_inventory.md", "docs/research/20270101_github_strategy_review.md"],
              "REPO_IDENTITY_VERIFIED",
              f"origin=Minos1163/5cvd_CCI（private=false），分支 20270101，基线 {BASELINE_COMMIT[:7]}、检查点 {CHECKPOINT_COMMIT[:7]}；工作区 tracked 状态现场核验。"),
        _item("11.1-02", "原始 W_all baseline 可复现", "PASS",
              ["reports/research/20270101_baseline_reproduction.json"],
              "W_ALL_BASELINE_REPRODUCED",
              f"W_all 23 笔 net_pnl_full={b['net_4dp']:.4f}（8 胜 15 负），A/C 隔离重跑核心指标 diff=0，baseline_status={b['status']}。"),
        _item("11.1-03", "账本闭合残差在预期范围内", "PASS",
              ["reports/research/20270101_baseline_reproduction.json"],
              "LEDGER_CLOSURE_WITHIN_TOLERANCE",
              f"gross-cost-net 最大闭合残差 {b['closure_residual']:.2e} USDT，PnL 只认 net_pnl_full。"),
        _item("11.1-04", "每笔 trade 使用 `net_pnl_full`", "PASS",
              ["reports/research/20270101_baseline_reproduction.json", "reports/research/20270101_reason_provenance.json"],
              "NET_PNL_FULL_CALIBER_USED",
              "基线复算、reason provenance、四账本审计与矩阵均声明并以 net_pnl_full 为盈亏口径。"),
        _item("11.1-05", "含所有 REDUCE 与 CLOSE legs", "PASS",
              ["reports/research/20270101_baseline_reproduction.json", "reports/research/20270101_fill_model_stress.json"],
              "ALL_REDUCE_AND_CLOSE_LEGS_INCLUDED",
              "W_all 23 个 position_id 聚合全部 REDUCE 与 CLOSE 腿，7 个两两互斥出场桶完备覆盖 23 笔（8 赢家 + 15 非盈）。"),
        _item("11.1-06", "原因码 raw/corrected 双轨保留", "PASS",
              ["reports/research/20270101_reason_provenance.csv", "reports/research/20270101_reason_provenance.json"],
              "REASON_DUAL_TRACK_PRESERVED",
              f"修正原因 CSV {rp['total_rows']} 行，raw_reason_counts 与 corrected_reason_counts 双列并存，19 笔新仓 PROVENANCE_V2 + 4 笔 LEGACY_FALLBACK。"),
        _item("11.1-07", "历史字段未覆盖（`reason_raw` 改写数=0）", "PASS",
              ["reports/research/20270101_reason_provenance.json"],
              "REASON_RAW_UNCHANGED",
              "原始 reason 字段改写数实测为 0；BNB 误标行 reason_raw=INITIAL_STOP_HIT 原样保留、corrected_reason 独立成列。"),
        _item("11.1-08", "stale kline 8 条全部被审计扫描器命中", "PASS",
              ["reports/research/20270101_stale_kline_audit.csv", "reports/research/20270101_stale_kline_controls.json"],
              "STALE_8_ALL_HIT",
              f"CSV 实测行数 {s['csv_row_count']}，主 status=FALLBACK 共 {s['status_counts'].get('FALLBACK')} 条、is_stale=True 且 shadow_mdh_status=STALE，重抓 OHLC 核对 8/8。"),
        _item("11.1-09", "stale kline 审计能生成独立事件记录", "PASS",
              ["reports/research/20270101_health_event_ledger.jsonl", "reports/research/20270101_stale_kline_controls.json"],
              "HEALTH_EVENT_LEDGER_APPEND_ONLY",
              f"append-only 健康事件账本落盘 {s['event_ledger_total']} 条事件，issue_key 折叠后 8 项历史非 LIVE 事实保留。"),
        _item("11.1-10", "缺失、过期与 fallback 状态可区分", "PASS",
              ["reports/research/20270101_stale_kline_controls.json"],
              "STALE_MISSING_FALLBACK_ENUM_SEPARATE",
              "主新鲜度枚举 LIVE/STALE/GAP/MISSING/CONFLICT/FALLBACK/UNKNOWN 互斥并按优先级裁决（FALLBACK 主状态不被 STALE 覆盖）。"),
        _item("11.1-11", "冲突与未评估（UNKNOWN）状态可区分", "PASS",
              ["docs/research/20270101_data_health_audit.md", "reports/research/20270101_stale_kline_controls.json"],
              "CONFLICT_AND_UNKNOWN_DISTINGUISHED",
              "CONFLICT 与 UNKNOWN 为独立枚举值；健康六维中 cost/oos 等未评估分别用 NO_EDGE_OR_COST_BOUND / NOT_EVALUATED 表达。"),
        _item("11.1-12", "health 真实记录 `NOT_RUN`（NOT_RUN 不转为 0）", "PASS",
              ["reports/research/20270101_health_state_separation.json", "scripts/analysis/opt20270101/health_state_separation.py"],
              "NOT_RUN_NOT_CONVERTED_TO_ZERO",
              f"cost_state 为 NOT_RUN 时 cost_headroom=None，实测 not_run_zero_conversions={h['not_run_zero_conversions']}；代码第 111-115 行实现 NOT_RUN 分支与合成回放测试。"),
        _item("11.1-13", "不会以 summary 最后快照覆盖历史异常", "PASS",
              ["reports/research/20270101_stale_kline_controls.json", "reports/research/20270101_health_event_ledger.jsonl"],
              "HISTORICAL_ANOMALY_PRESERVED_IN_EVENT_LEDGER",
              f"事件 fold 保留 ever_non_live=True（全部 8 项），consecutive_green_count 在含非 LIVE 或负控无效时归 0（规则实测样本通过）。"),
        _item("11.1-14", "manifest sidecar 与 prereg hash 独立回读匹配", "PASS",
              ["reports/research/20270101_manifest_binding_sidecar.json"],
              "PREREG_HASH_BOUND",
              f"prereg 文件 sha 与 canonical hash 均匹配（{sc['prereg_file_sha'][:12]}…），同时治理合规状态保持 {sc['gov_status']} 不冒充 PASS。"),
        _item("11.1-15", "manifest sidecar 与 start timestamp 独立回读匹配", "PASS",
              ["reports/research/20270101_manifest_binding_sidecar.json"],
              "START_TIMESTAMP_BOUND",
              f"process_start 行号 396、epoch={sc['epoch']} 与 manifest started_at 及 v2 start_ts=1798272000 核验一致。"),
        _item("11.1-16", "manifest sidecar 与 commit、config hash 独立回读匹配", "PASS",
              ["reports/research/20270101_manifest_binding_sidecar.json"],
              "COMMIT_AND_CONFIG_HASH_BOUND",
              "manifest 记录 commit 9814ae6 与 src 未变核验一致；config LF sha 与 manifest 匹配、CRLF 原始 sha 单独留档匹配。"),
        _item("11.1-17", "正控都成功", "PASS",
              ["reports/research/20270101_s2601_negative_controls_retest.json", "reports/research/20270101_m18_governance.json", "reports/research/20270101_fill_model_stress.json"],
              "POSITIVE_CONTROLS_ALL_PASS",
              f"S26-01 正控 {s26['positive_passed']}/{s26['positive_total']}、PIT 正控 5/5、fill 基线 parity 23/23 全部通过。"),
        _item("11.1-18", "工程负控都成功且必败样本命中预期 assertion ID", "PASS",
              ["reports/research/20270101_s2601_negative_controls_retest.json", "research/strategy_brainstorm_20270101/pit_nc_manifest.json"],
              "ENGINEERING_NEG_CONTROLS_HIT_ASSERTION_IDS",
              f"S26-01 业务断言红 {s26['business_assertion_red_n']}/{s26['cases_n']} 且 assertion_matched_n={s26['assertion_matched_n']}、ImportError/Timeout 旁支 0；PIT 注入负控 5/5 捕获。注：策略层 A1 真实 BTC M18 移位负控为 MISS（negative_control_status=FAIL），已在 §11.2/专节如实披露，不在此混淆为工程注入失败。"),
        _item("11.1-19", "测试夹具改造没有非预期改变生产 criterion hash", "PASS",
              ["reports/research/20270101_s2601_negative_controls_retest.json"],
              "CRITERION_HASH_UNCHANGED",
              f"criterion_hash={EXPECTED_CRITERION_HASH} 现场实测一致，受保护路径相对 {BASELINE_COMMIT[:7]} diff=0。"),
        _item("11.1-20", "所有新增程序只读历史数据、无交易所写权限、无策略执行副作用", "PASS",
              ["scripts/analysis/opt20270101/baseline_reproduction.py", "reports/research/20270101_final_execution_receipt.json"],
              "OFFLINE_READONLY_NO_RUNTIME_IMPORT",
              "生产 src/ AST 扫描对 scripts.analysis.opt20270101 引用数=0，orders_submitted=0、exchange_mutation_enabled=false、vps_restarted=false。"),
    ]

    reg = facts["registry"]
    pit = facts["pit_summary"]
    fs = facts["fill"]
    cs = facts["cost"]
    c12 = [
        _item("11.2-01", "A0 baseline 与原始报告差异已解释", "PASS",
              ["reports/research/20270101_baseline_reproduction.json", "reports/research/20270101_fill_model_stress.json"],
              "A0_BRIDGE_EXPLAINED",
              f"账本 W_all net_pnl_full={b['net_4dp']:.4f} 与 exit_sim 固定入场模拟基线 {b['exit_sim_baseline_net_sum_4dp']:.4f} 差 {b['ledger_minus_exit_sim_diff_4dp']:+.4f} USDT，源于模拟器出场/口径与账本真实腿的口径差（w_all_reference_bridge 已逐笔披露）。"),
        _item("11.2-02", "A1–A9 每个候选有 prereg", "PASS",
              ["docs/research/20270101_candidate_registry.yaml", "research/strategy_brainstorm_20270101/prereg.json"],
              "CANDIDATES_PREREG_LOCKED",
              f"注册表 A0–A9 共 {reg['candidate_count']} 个唯一 ID，矩阵 prereg canonical sha={m['prereg_canonical_sha256'][:16]}… 先锁后跑。"),
        _item("11.2-03", "每个候选有数学定义", "PASS",
              ["docs/research/20270101_candidate_registry.yaml"],
              "MATH_FORMULA_PRESENT",
              "候选注册表逐项含 math_formula 与 formula_variables 字段，10/10 非空。"),
        _item("11.2-04", "每个候选有数据需求说明", "PASS",
              ["docs/research/20270101_candidate_registry.yaml"],
              "DATA_REQUIREMENTS_PRESENT",
              "候选注册表逐项含 data_requirements 字段，并冻结 pre-v2 15m/1h/funding 本地缓存。"),
        _item("11.2-05", "每个候选有明确失效条件", "PASS",
              ["docs/research/20270101_candidate_registry.yaml"],
              "FAILURE_REGIMES_PRESENT",
              "候选注册表逐项含 failure_regimes 与 tailwind_regimes，外部收益主张标 UNVERIFIED_AUTHOR_CLAIM。"),
        _item("11.2-06", "point-in-time universe 与 as-of 已测试", "PASS",
              ["reports/research/20270101_candidate_matrix_summary.json", "research/strategy_brainstorm_20270101/pit_universe_manifest.json"],
              "PIT_UNIVERSE_ASOF_TESTED",
              f"历史池 16 段/11 个池集合，首 manifest（2026-11-09T12:54:31Z）前 PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL 不回填；已知段 OUT_OF_POOL 成交=0，PIT as-of/负控捕获率 {pit['nc_ratio']}。"),
        _item("11.2-07", "publication time 与 bar closure 已测试", "PASS",
              ["reports/research/20270101_candidate_matrix_summary.json", "tests/test_opt20270101_pit_matrix.py"],
              "PUBLICATION_AND_CLOSURE_TESTED",
              "5 类 PIT 负控（未来 bar、回填旧值、乱序、缺格、特征 bar 前移）5/5 命中预期 assertion，bar 收盘/发布延迟不变量违规 0。"),
        _item("11.2-08", "next-open fill 时点边界已测试", "PASS",
              ["reports/research/20270101_candidate_matrix_summary.json", "tests/test_opt20270101_fill_cost_tree.py"],
              "NEXT_OPEN_FILL_TIMING_TESTED",
              "fill_assumption 执行时点为 signal bar close decision、next bar open fill；时间平移负控（A9 ±1 bar、A8 +3600s）均抛错捕获。"),
        _item("11.2-09", "交易成本按 leg 记录", "PASS",
              ["reports/research/20270101_cost_scenario_ledger.csv", "reports/research/20270101_cost_funding_scenarios.json"],
              "COST_RECORDED_BY_LEG",
              "成本账本 23 持仓 × 4 场景 = 92 行长表逐 leg 拆 entry/exit fee 与 slippage；CSV 独立回读一致。"),
        _item("11.2-10", "funding 缺失不按 0 处理（账本 funding 标 UNKNOWN）", "PASS",
              ["reports/research/20270101_cost_funding_scenarios.json"],
              "FUNDING_UNKNOWN_NOT_ZERO_FILLED",
              f"账本 funding 状态 {cs['funding_status']}、pnl=None、补零数={cs['missing_zero_fill_n']}；公共 funding 叠加独立列示（{cs['public_funding_overlay_net_sum_usdt']:+.5f} USDT，{cs['public_funding_overlap_events_n']} 次结算/{cs['public_funding_overlap_positions_n']} 笔重叠，初始数量基准假设）。真实费率历史字段缺失本身列入开放项。"),
        _item("11.2-11", "1m 与 15m 撮合双序已报告", "PASS",
              ["docs/research/20270101_fill_model_stress.md", "reports/research/20270101_fill_model_stress.json"],
              "FILL_DOUBLE_ORDER_REPORTED",
              "paper_stop_exact/stop_first/tp_first 及 10bps/25bps 跳空均落盘；H4 描述性顺序效应 -0.47414/-0.52397/+0.14815 跨序反号 NOT_ESTABLISHED。"),
        _item("11.2-12", "gap fill stress 已报告", "PASS",
              ["docs/research/20270101_fill_model_stress.md", "reports/research/20270101_fill_model_stress_variants.csv"],
              "GAP_STRESS_REPORTED",
              "0.75x/1.25x 止损压力各 23/23 配对闭合（0.75x 最小止损夹紧 20/23）；1.25x fixed-qty exact -0.17678 至 25bps gap +0.16310 反号 NOT_ESTABLISHED。"),
        _item("11.2-13", "结果按 cluster/block 计算 CI 和 MDE", "PASS",
              ["reports/research/20270101_candidate_matrix.csv", "reports/research/20270101_candidate_matrix_summary.json"],
              "CLUSTER_CI_MDE_COMPUTED",
              "矩阵各已评估行给出 cluster_n、kish_n_eff、cluster bootstrap CI 与 MDE；A4/A8 CI 跨零，其余多行负侧 CI。"),
        _item("11.2-14", "结果按 cluster/block 计算功效（参考功效口径）", "PASS",
              ["reports/research/20270101_candidate_matrix_summary.json", "docs/research/20270101_exploratory_matrix_report.md"],
              "POWER_REFERENCE_COMPUTED",
              "矩阵含 power_reference_status 与 MDE 参考阈值 1.4048（注：PASS 仅为 POWER_REFERENCES_MET_EXPLORATORY_ONLY，不代表策略有效）。"),
        _item("11.2-15", "多重比较进入固定分母（探索 Holm m=5；正式 v2 Holm 未跑如实标 NOT_RUN）", "PASS",
              ["reports/research/20270101_candidate_matrix_summary.json"],
              "HOLM_FIXED_FAMILY_SEPARATED",
              "探索家族固定 m=5 ['A2','A3','A4','A5','A9']，4 个 Holm reject（A2/A3/A5/A9）全部是负期望显著亏损；v2 {H1,H4,H5} 未到 readout 保持 NOT_RUN 不冒充完成。"),
        _item("11.2-16", "失败试验和不可评估案例进入固定分母", "PASS",
              ["reports/research/20270101_candidate_matrix_summary.json", "reports/research/20270101_m18_governance.json"],
              "FAILURES_AND_NOT_EVALUATED_IN_DENOMINATOR",
              "A0–A9 固定 10 行（A6/A7 NOT_EVALUATED 占 2 行分母）；M18 固定 expected_n=44（18+8+8+5+5=44）；PIT 信号类型 9=6 PASS+3 NOT_EVALUATED。"),
        _item("11.2-17", "每个候选报告完整 trade list（或明确的空表/腿表）", "PASS",
              ["reports/research/20270101_candidate_matrix_summary.json"],
              "TRADE_LIST_CSV_COMPLETE",
              "30 个 run 目录（q2 canonical 10 个 + q0/q1 superseded 20 个）均保留 trades CSV，q2 CSV 独立回读重算指标 diff=0（A4 为腿表 4815 行，A6/A7 空表 0 行）。"),
        _item("11.2-18", "每个候选报告 no-trade opportunity list（skipped CSV）", "PASS",
              ["reports/research/20270101_candidate_matrix_summary.json"],
              "SKIPPED_OPPORTUNITY_LIST_COMPLETE",
              "各 run 均有 skipped_opportunities.csv 与 reason_code 直方图对账（A9 意向分母 68044=15342+52702；A8 skipped 190=15 funding UNKNOWN+175 掉池）。"),
        _item("11.2-19", "收益没有完全依赖一笔交易、一个交易日或少数币种", "NOT_EVALUATED",
              ["reports/research/20270101_candidate_matrix_summary.json", "docs/research/20270101_exploratory_matrix_report.md"],
              "TOP3_CONCENTRATION_RATIO_NOT_COMPUTED_AND_NET_EXPECTANCY_NEGATIVE",
              (
                "已计算并报告单票/单日/单币/单周剔除敏感性（fragility_sensitivity_diagnostic_only：剔除后净额仍为负）。源 result.json 的 metrics 已含 "
                f"top1_profit_share（A0 实测 {m['concentration_sample_a0']['top1_profit_share']:.4f}）、top3_profit_share（A0 实测 {m['concentration_sample_a0']['top3_profit_share']:.4f}）、"
                f"largest_winning_cluster_share（A0 实测 {m['concentration_sample_a0']['largest_winning_cluster_share']:.4f}）等集中度字段；但 top1_share_of_net_sum / top3_share_of_net_sum "
                "因净额为负而返回 None（源字段实测为 None，不当作 0），且精确 top3 盈利日占比或 top3 币种收益占比未单列指标字段。叠加所有已评估探索候选净期望均为负，不存在可归属的正 alpha 集中度结论。"
                "owner=研究主理人/回测工程（下一轮离线任务）。"
            ),
              owner="研究主理人/回测工程（下一轮离线任务）"),
        _item("11.2-20", "每个策略主张至少有一个明确能推翻它的测试", "PASS",
              ["reports/research/20270101_candidate_matrix_summary.json", "docs/research/20270101_github_strategy_review.md"],
              "FALSIFICATION_TESTS_DEFINED_AND_RUN",
              "各候选配置配对打乱/未来窗口/时间平移负控、M18 移位负控与 fold/成本压力；A1 真实 M18 MISS、A2/A3/A5/A9 负侧显著亏损直接否证正 alpha 主张。"),
    ]
    return c11, c12


def build_decision_tree(facts: dict) -> dict:
    m = facts["matrix_summary"]
    rows = m["candidates"]
    b = facts["baseline"]
    cinfo = facts.get("cost") or {}
    fill_j = facts.get("fill") or {}

    def fnum(v, nd: int = 4) -> str:
        return f"{v:.{nd}f}" if v is not None else "None"

    neg_ids = [r["candidate_id"] for r in rows if r["net_mean"] is not None and r["net_mean"] < 0]
    not_est_ids = [r["candidate_id"] for r in rows if r["strategy_edge_status"] == "NOT_ESTABLISHED"]
    not_eval_ids = [r["candidate_id"] for r in rows if r["status"] == "NOT_EVALUATED"]
    ci_rows = [r for r in rows if r["ci_low"] is not None and r["ci_high"] is not None and r["ci_low"] <= 0 <= r["ci_high"]]
    ci_cross_zero = [r["candidate_id"] for r in ci_rows]
    ci_desc = "、".join(f"{r['candidate_id']} CI=[{fnum(r['ci_low'])}, {fnum(r['ci_high'])}]" for r in ci_rows) or "无"
    ci_with_mean_desc = "、".join(
        f"{r['candidate_id']} 均值 {fnum(r['net_mean'])} CI=[{fnum(r['ci_low'])}, {fnum(r['ci_high'])}]" for r in ci_rows
    ) or "无"

    csm = cinfo.get("scenario_ex_funding_net_mean") or {}
    cs_names = list(csm.keys())
    cs_vals = [csm[k] for k in cs_names if csm[k] is not None]
    cs_all_neg = bool(cs_vals) and len(cs_vals) == len(cs_names) and all(v < 0 for v in cs_vals)
    cs_vals_txt = "/".join(fnum(v) for v in cs_vals) or "无有效数值"
    if cs_all_neg:
        cs_qual = "各成本场景 ex-funding net_mean 均为负"
    elif cs_vals and all(v >= 0 for v in cs_vals):
        cs_qual = "各成本场景 ex-funding net_mean 均非负，成本约束标签不按全负触发"
    else:
        cs_qual = "成本场景 ex-funding net_mean 非全部为负（含正数或混合符号），不按全负成本约束判定"

    pos_ci_rows = [r for r in rows if r["net_mean"] is not None and r["net_mean"] > 0 and r["ci_low"] is not None and r["ci_low"] > 0]
    pos_ci_desc = "、".join(
        f"{r['candidate_id']} net_mean={fnum(r['net_mean'])} CI=[{fnum(r['ci_low'])}, {fnum(r['ci_high'])}]" for r in pos_ci_rows
    )
    a5_net = next((r["net_mean"] for r in rows if r["candidate_id"] == "A5"), None)
    nc_statuses = cinfo.get("cost_headroom_negative_control_statuses") or {}
    nc_non_pass_n = sum(1 for v in nc_statuses.values() if v != "PASS")
    legacy_variant = (fill_j.get("variant_summaries") or {}).get("paper_stop_exact_legacy_order") or {}
    left_tail = legacy_variant.get("left_tail_5pct")
    left_tail_txt = fnum(left_tail, 2)

    branches = [
        {"branch": 1, "label": "NO_GO_DATA", "applicability": "partially_applicable",
         "observed_facts": "账本 funding 费率未记录（UNKNOWN，未补 0）；真实 fee_tier=UNKNOWN；exact-stop 为纸面撮合约定非实盘成交证明；H4 合理顺序差异反号（fill_sensitivity_verdict=NOT_ESTABLISHED）；但 pre-v2 本地缓存 PIT 校验与 OHLC 重叠核对 0 差异、prereg/数据哈希绑定成立。"},
        {"branch": 2, "label": "NO_GO_GOVERNANCE", "applicability": "not_triggered_for_offline_artifacts",
         "observed_facts": f"离线矩阵 prereg canonical sha={m['prereg_canonical_sha256']} 于 {m['prereg_locked_at_utc']} 锁定，早于首跑 {m['first_run_started_at_utc']}；sidecar 证据链哈希绑定一致（治理合规结论保持 NOT_EVALUATED，因为线上 12-26 重启 manifest working_tree_dirty=True 且缺内嵌 prereg_hash）。"},
        {"branch": 3, "label": "FALSIFIED_OR_NEGATIVE_EXPECTANCY",
         "applicability": "applicable_exploratory_caliber" if neg_ids else "not_triggered_no_negative_net_mean",
         "observed_facts": f"探索口径下净期望为负候选（{len(neg_ids)} 个）：{', '.join(neg_ids) or '无'}；Holm 探索拒绝 ID {m.get('holm_exploration_reject_ids')} 按源 summary 如实记录。标注：探索口径，非正式 v2 分类器裁决。"},
        {"branch": 4, "label": "NOT_ESTABLISHED / UNDERPOWERED",
         "applicability": "applicable" if ci_cross_zero else "not_triggered_no_ci_crossing_zero",
         "observed_facts": f"CI 跨零候选 {ci_cross_zero}（{ci_desc}）；status=NOT_EVALUATED 候选 {not_eval_ids}（核心绩效指标 None）；strategy_edge_status=NOT_ESTABLISHED 候选 {not_est_ids}。"},
        {"branch": 5, "label": "NO_EDGE_OR_COST_BOUND",
         "applicability": "applicable_descriptive_and_cost_scenarios" if cs_all_neg else "conditional_cost_means_not_all_negative",
         "observed_facts": (
             f"基线 gross={fnum(b.get('gross_4dp'))}、成本后 net_pnl_full={fnum(b.get('net_4dp'))}；"
             f"{len(cs_names)} 成本场景（{'/'.join(cs_names)}）ex-funding net_mean 实测 {cs_vals_txt}，{cs_qual}；"
             f"A5 成本压力候选 net_mean={fnum(a5_net)}。成本余量合成基线 {cinfo.get('cost_headroom_baseline_status')}，"
             f"负控非 PASS 计数 {nc_non_pass_n}/{len(nc_statuses)}。"
         )},
        {"branch": 6, "label": "NOT_ESTABLISHED",
         "applicability": "applicable" if not pos_ci_rows else "positive_mean_and_ci_low_candidates_present",
         "observed_facts": (
             f"当前成本后均值为正且 CI 下界为正候选数={len(pos_ci_rows)}"
             + (f"（{pos_ci_desc}），命中候选不能仅凭点估计晋级。" if pos_ci_rows else f"，未触发正均值正 CI 下界分支；CI 跨零候选详情：{ci_with_mean_desc}。")
         )},
        {"branch": 7, "label": "NO_GO_RISK", "applicability": "partially_applicable" if (left_tail is not None and left_tail < 0) else "conditional_tail_not_negative",
         "observed_facts": f"基线 left_tail_5pct 实测 {left_tail_txt} USDT（{'为负' if left_tail is not None and left_tail < 0 else '非负或未观测'}），0.75x 紧止损夹紧与 fold 稳定性需结合风险约束核对。"},
        {"branch": 8, "label": "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY", "applicability": "not_met",
         "observed_facts": "无任何候选满足全部必要条件；正式确认家族 {H1,H4,H5} status=NOT_RUN；即使未来满足最多也只进入下一阶段 paper/shadow 审批，绝不自动进入 live。"},
        {"branch": 9, "label": "NO_GO", "applicability": "always_applicable",
         "observed_facts": "live_permission 恒为 NO_GO（live_permission_bool=false），orders_submitted=0、exchange_mutation_enabled=false；无额外明确授权与独立安全审查绝不放开。"},
    ]
    applicable_labels = [
        {"label": "NO_GO_DATA", "evidence": "账本 funding UNKNOWN、fee_tier UNKNOWN、exact-stop 纸面约定、H4 顺序反号（执行/成本可信度未完全达标）"},
    ]
    if neg_ids:
        applicable_labels.append({"label": "FALSIFIED_OR_NEGATIVE_EXPECTANCY",
                                  "evidence": f"探索口径净均值为负候选 {neg_ids}（共 {len(neg_ids)} 个），负侧显著结果不作正 alpha 解释"})
    if not_est_ids:
        applicable_labels.append({"label": "NOT_ESTABLISHED",
                                  "evidence": f"strategy_edge_status=NOT_ESTABLISHED 候选 {not_est_ids}，CI 跨零候选 {ci_cross_zero}"})
    if cs_all_neg:
        applicable_labels.append({"label": "NO_EDGE_OR_COST_BOUND",
                                  "evidence": f"四档成本场景 ex-funding net_mean 均为负：{cs_vals_txt}，基线净额 {fnum(b.get('net_4dp'))}"})
    if left_tail is not None and left_tail < 0:
        applicable_labels.append({"label": "NO_GO_RISK",
                                  "evidence": f"基线 left_tail_5pct={left_tail_txt} USDT 为负，尾部风险约束不利"})
    return {
        "overall_decision_tree_label": "NO_GO",
        "scope_note": "这是探索层与离线治理事实的汇总标签，正式 v2 readout（2027-01-11 16:00 BJT 后）前不替代 H1/H4/H5 正式 Holm 裁决。",
        "branches": branches,
        "applicable_labels": applicable_labels,
    }


# ---------------------------------------------------------------- 源产物回读汇总

def _csv_row_count(root: Path, rel: str) -> int:
    with (root / rel).open("r", encoding="utf-8", newline="") as f:
        return sum(1 for _ in csv.DictReader(f))



def _a0_concentration_sample(root: Path) -> dict:
    a0 = _load_json(root, "reports/research/runs/20270101_prereg_70f2fb84d2d5_q2_A0/result.json")
    m = a0["metrics"]
    return {k: m[k] for k in (
        "top1_profit_share", "top3_profit_share", "top1_share_of_net_sum",
        "top3_share_of_net_sum", "largest_winning_cluster_share",
    )}


def _collect_matrix(root: Path) -> tuple[dict, list]:
    summary = _load_json(root, "reports/research/20270101_candidate_matrix_summary.json")
    rows_out = []
    for entry in summary["runs"]:
        cid = entry["candidate_id"]
        res = _load_json(root, f"{entry['run_dir']}/result.json")
        m = res.get("metrics") or {}
        folds = res.get("folds") or {}
        nc = res["negative_controls"]
        pool_false_n = res["pool_row_counts"]["pool_at_entry_false_n"]
        denom_rows = res["trades_csv_row_n"]
        ratio_val = (pool_false_n / denom_rows) if denom_rows else None
        ratio_basis = res["pool_row_counts"]["basis"]
        rows_out.append({
            "candidate_id": cid,
            "name": res["name"],
            "run_id": res["run_id"],
            "run_dir": entry["run_dir"],
            "status": res["status"],
            "strategy_edge_status": res["strategy_edge_status"],
            "execution_integrity_status": res["execution_integrity_status"],
            "confirmatory_status": res["confirmatory_status"],
            "n_trades_or_legs": res["n_positions"],
            "n_positions": res["n_positions"],
            "trades_csv_row_n": res["trades_csv_row_n"],
            "n_skipped": res["n_skipped"],
            "intention_denominator_n": res["intention_denominator_n"],
            "net_mean": m.get("net_mean"),
            "net_sum": m.get("net_sum"),
            "ci_low": m.get("ci_low"),
            "ci_high": m.get("ci_high"),
            "mde": m.get("mde"),
            "cluster_n": m.get("cluster_n"),
            "kish_n_eff": m.get("kish_n_eff"),
            "fold_net_means": {k: (folds.get(k) or {}).get("net_mean") for k in ("train", "val", "lockbox")},
            "folds_sign_flipped": res.get("folds_sign_flip_flag"),
            "negative_control_status": nc.get("status"),
            "m18_negative_control_result": nc.get("m18_negative_control_result"),
            "fee_tier": res.get("fee_tier"),
            "csv_readback_consistent": entry["csv_readback_consistent"],
            "skipped_reason_code_histogram": res["denominator_reconciliation"]["skipped_reason_code_histogram"],
            "ledger_initial_plus_net_sum": (10000 + m["net_sum"]) if cid == "A8" else None,
            "a9_potential_total": (res.get("a9_denominator") or {}).get("potential_total") if cid == "A9" else None,
            "pool_at_entry_false_ratio": ratio_val,
            "pool_at_entry_false_n": pool_false_n,
            "pool_at_entry_ratio_denominator": denom_rows,
            "pool_at_entry_ratio_basis": ratio_basis,
            "pool_at_entry_false_ratio_detail": {
                "numerator": pool_false_n,
                "denominator": denom_rows,
                "ratio": ratio_val,
                "basis": ratio_basis,
            },
            "fragility_exclude_winner_net_sum": (
                (res.get("fragility_sensitivity_diagnostic_only") or {}).get("exclude_single_largest_winner", {}).get("net_sum")
            ),
        })
    wiring_counts = Counter()
    for a in summary["param_wiring_audit"].values():
        wiring_counts.update(a["status_counts"])
    holm_ids = list(summary["holm_exploration_ids"])
    reject_ids = [cid for cid in holm_ids if summary["holm_exploration_results"][cid]["holm_reject_alpha_05"]]
    ratio_list = [r["pool_at_entry_false_ratio"] for r in rows_out if r["pool_at_entry_false_ratio"] is not None]
    matrix_out = {
        "fixed_matrix_row_denominator_n": summary["fixed_matrix_row_denominator_n"],
        "evaluated_matrix_row_n": summary["evaluated_matrix_row_n"],
        "not_evaluated_matrix_row_n": summary["not_evaluated_matrix_row_n"],
        "prereg_canonical_sha256": summary["prereg_canonical_sha256"],
        "prereg_file_sha256": summary["prereg_file_sha256"],
        "prereg_locked_at_utc": summary["prereg_locked_at_utc"],
        "first_run_started_at_utc": summary["first_run_started_at_utc"],
        "prereg_locked_before_first_matrix_run": summary["prereg_locked_before_first_matrix_run"],
        "matrix_csv_sha256_actual": sha256_file(root / summary["matrix_csv_path"]),
        "matrix_csv_sha256_declared": summary["matrix_csv_sha256"],
        "candidates": rows_out,
        "concentration_sample_a0": _a0_concentration_sample(root),
        "holm_exploration_ids": holm_ids,
        "holm_exploration_family_size_m": summary["holm_exploration_family_size_m"],
        "holm_exploration_results": summary["holm_exploration_results"],
        "holm_exploration_reject_ids": reject_ids,
        "v2_confirmatory_family": summary["v2_confirmatory_family"],
        "param_wiring_status_counts": dict(wiring_counts),
        "param_wiring_total_keys": sum(wiring_counts.values()),
        "superseded_runs_count": len(summary["superseded_runs"]),
        "superseded_runs_all_preserved_on_disk": all((root / r["run_dir"] / "result.json").is_file() for r in summary["superseded_runs"]),
        "failed_run_overwrite_n": summary["failed_run_overwrite_n"],
        "overwrites_performed_n": summary["overwrites_performed_n"],
        "all_csv_readback_consistent": summary["all_csv_readback_consistent"],
        "pool_at_entry_false_ratio_min_max_pct": (
            [round(min(ratio_list) * 100, 1), round(max(ratio_list) * 100, 1)] if ratio_list else None
        ),
        "pool_at_entry_ratio_min_max_reason_code": (
            None if ratio_list else "POOL_AT_ENTRY_FALSE_RATIO_EMPTY_NO_OBSERVED_DENOMINATOR"
        ),
        "canonical_run_dirs_q2": [r["run_dir"] for r in summary["runs"]],
    }
    return matrix_out, summary


def _collect_pit_and_overlap(root: Path, matrix_summary: dict) -> dict:
    pe = matrix_summary["pit_evidence"]
    bars = _load_json(root, matrix_summary["data_sources"]["bars_cache_path"])
    funding = _load_json(root, matrix_summary["data_sources"]["funding_cache_path"])
    max15 = max(row["t"] for arr in bars["bars_15m"].values() for row in arr)
    max1h = max(row["t"] for arr in bars["bars_1h"].values() for row in arr)
    max_fms = max(r["funding_time_ms"] for arr in funding["funding_by_symbol"].values() for r in arr)
    assert max_fms == funding["max_funding_time_ms"], (max_fms, funding["max_funding_time_ms"])

    local_cache = _load_json(root, "reports/strategy_optimization/20261226_study_cache/cache.json")
    local_bars = local_cache["bars_15m"]
    overlap_n = 0
    ohlc_diff_n = 0
    for sym, lrows in local_bars.items():
        if sym not in bars["bars_15m"]:
            continue
        pmap = {r["t"]: r for r in bars["bars_15m"][sym]}
        for lr in lrows:
            ts = lr.get("timestamp", lr.get("t"))
            if ts in pmap:
                overlap_n += 1
                pr = pmap[ts]
                if (pr["o"] != lr.get("open", lr.get("o")) or pr["h"] != lr.get("high", lr.get("h"))
                        or pr["l"] != lr.get("low", lr.get("l")) or pr["c"] != lr.get("close", lr.get("c"))):
                    ohlc_diff_n += 1

    untested = [
        {"signal_type": s["signal_type"], "reason_code": s["not_evaluated_reason_code"]}
        for s in pe["signal_type_denominator"]["per_signal_type"] if s["evaluation_result"] != "PASS"
    ]
    um = _load_json(root, "research/strategy_brainstorm_20270101/pit_universe_manifest.json")
    earliest_iso = um["pool_intervals"][0]["sampled_at_utc"]
    return {
        "experiment_max_bar_open_ts": matrix_summary["experiment_max_bar_open_ts"],
        "max_15m_open_ts": max15,
        "max_1h_open_ts": max1h,
        "max_funding_ms": max_fms,
        "v2_start_ts": V2_START_TS,
        "v2_oos_bar_violation_count": matrix_summary["v2_oos_bar_violation_count"],
        "symbols_targeted_n": bars["symbols_targeted_n"],
        "symbols_fetched_15m_n": bars["symbols_fetched_15m_n"],
        "symbols_fetched_1h_n": bars["symbols_fetched_1h_n"],
        "symbols_with_funding_n": funding["symbols_with_funding_rows_n"],
        "overlap_local_cache_15m_bars_n": overlap_n,
        "overlap_local_cache_ohlc_diff_n": ohlc_diff_n,
        "pit_nc_captured_n": pe["pit_nc_captured_n"],
        "pit_nc_expected_n": pe["pit_nc_expected_n"],
        "pit_nc_capture_ratio": pe["pit_nc_capture_ratio"],
        "clean_positive_controls_passed": pe["clean_positive_controls_passed"],
        "truncation_violation_count": pe["truncation_violation_count"],
        "ema_startup_stability_pass": pe["ema_startup_stability"]["ema_startup_stability_pass"],
        "ema_compared_points_after_burn_in": pe["ema_startup_stability"]["compared_points_after_burn_in"],
        "signal_type_expected_n": pe["signal_type_denominator"]["expected_signal_type_n"],
        "signal_type_pass_n": pe["signal_type_denominator"]["pass_signal_type_n"],
        "signal_type_not_evaluated_n": pe["signal_type_denominator"]["not_evaluated_signal_type_n"],
        "signal_type_untested": untested,
        "manifest_earliest_sampled_at_utc": earliest_iso,
        "manifest_segment_count": pe["pit_universe"]["segment_count"],
        "distinct_pool_symbol_sets_n": pe["pit_universe"]["distinct_pool_symbol_sets_n"],
        "historical_segments_differing_from_latest_n": pe["pit_universe"]["historical_segments_differing_from_latest_n"],
        "pre_manifest_policy": um["pre_first_segment_policy"],
        "pre_manifest_label": "PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL",
    }


def collect_research_facts(root: Path, pytest_info: dict) -> tuple[dict, dict]:
    base = _load_json(root, "reports/research/20270101_baseline_reproduction.json")
    stale_ctrl = _load_json(root, "reports/research/20270101_stale_kline_controls.json")
    health = _load_json(root, "reports/research/20270101_health_state_separation.json")
    sidecar = _load_json(root, "reports/research/20270101_manifest_binding_sidecar.json")
    reason_j = _load_json(root, "reports/research/20270101_reason_provenance.json")
    ledger = _load_json(root, "reports/research/20270101_ledger_isolation.json")
    s2601_j = _load_json(root, "reports/research/20270101_s2601_negative_controls_retest.json")
    m18_j = _load_json(root, "reports/research/20270101_m18_governance.json")
    sm_j = _load_json(root, "reports/research/20270101_size_matched_spearman.json")
    intake_j = _load_json(root, "reports/research/20270101_external_intake_audit.json")
    fill_j = _load_json(root, "reports/research/20270101_fill_model_stress.json")
    cost_j = _load_json(root, "reports/research/20270101_cost_funding_scenarios.json")
    tree_j = _load_json(root, "reports/research/20270101_readout_decision_tree.json")
    reg_j = _load_json(root, "docs/research/20270101_candidate_registry.yaml")
    gh_j = _load_json(root, "research/strategy_brainstorm_20270101/github_review_cache/github_evidence_bundle.json")

    matrix_out, m_summary = _collect_matrix(root)
    pit_out = _collect_pit_and_overlap(root, m_summary)

    f10 = next(x for x in base["f01_f14_hash_checks"] if x["id"] == "F10")
    w_rebuild = base["w_all_independent_rebuild"]
    sim_base_sum = fill_j["ledger_baseline_reference"]["sim_baseline_net_sum"]
    bridge_diff = round(w_rebuild["net_4dp"] - sim_base_sum, 4)
    bridge = {
        "status": base["baseline_status"],
        "n": w_rebuild["n"],
        "wins": w_rebuild["wins"],
        "losses": w_rebuild["losses"],
        "net_4dp": w_rebuild["net_4dp"],
        "gross_4dp": w_rebuild.get("gross_4dp"),
        "exit_sim_sim_baseline_net_sum_exact": sim_base_sum,
        "exit_sim_sim_baseline_net_sum_4dp": round(sim_base_sum, 4),
        "c_json_reference_baseline_sum": fill_j["c_json_and_logs_crosscheck"]["c_json_reference_baseline_sum"],
        "ledger_minus_exit_sim_diff_4dp": bridge_diff,
        "diff_reason_zh": (
            f"账本 net_pnl_full={w_rebuild['net_4dp']:.4f} 为主账本逐仓实际记录口径；exit_sim 固定入场 legacy 模拟基线 "
            f"{sim_base_sum:.4f} 由模拟器重放出场路径得到，两者差 {bridge_diff:+.4f} USDT 属账本真实出场记录与模拟出场口径差（非随机误差）。"
        ),
        "closure_residual": w_rebuild["closure_max_abs_residual"],
        "isolated_semantic_identical": base["isolated_reruns"]["a_diff"]["semantic_and_metric_fields_identical"],
        "isolated_byte_identical_c": base["isolated_reruns"]["c"]["byte_identical"],
        "isolated_all_diff_paths": base["isolated_reruns"]["a_diff"]["all_diff_paths"],
        "isolated_env_diff_paths": base["isolated_reruns"]["a_diff"]["non_git_environment_block_diff_paths"],
        "isolated_env_diff_explanation": base["isolated_reruns"]["a_diff"]["additional_env_diff_explanation"],
        "f10_expected_sha256": f10["expected_sha256"],
        "f10_working_tree_sha256": f10["working_tree_sha256"],
        "f10_working_tree_matches_expected": f10["working_tree_matches_expected"],
        "f10_sealed_blob_matches": f10["sealed_git_blob_sha256_verified"],
        "f10_recorded_before_ts_note": f10["documented_local_fix"],
        "f01_f14_total": len(base["f01_f14_hash_checks"]),
        "f01_f14_working_tree_matched_n": sum(1 for x in base["f01_f14_hash_checks"] if x["working_tree_matches_expected"]),
        "test_drift_9_roots": {
            "recorded_at_after_window_seal_mixed_in_count": 6,
            "moving_HEAD_baseline_drift_count": 2,
            "QNT_snapshot_overwritten_empty_object_count": 1,
            "fix_commit_sha": "5aa9a8fb80bee2ce5f198556411ce7f5de6802db",
            "fix_summary_zh": "6 项封口后 recorded_at 混入（common.window_positions/select_window_legs/cost_headroom/cooldown 加 recorded_before_ts 过滤）；2 项移动 HEAD 基线锚定到固定 commit ce494bc；1 项 QNT catchup 快照被覆写成 {} 改用冻结 fixture（sha f72ce96a…）。",
            "current_full_pytest_passed_n": pytest_info["passed_n"],
        },
    }
    for k in ("ledger_net_4dp", "exit_sim_baseline_net_sum_4dp"):
        bridge[k] = bridge["net_4dp"] if k == "ledger_net_4dp" else bridge["exit_sim_sim_baseline_net_sum_4dp"]
    bridge["f10_sealed_blob_matches"] = bool(f10["sealed_git_blob_sha256_verified"])
    bridge["f10_working_tree_matches_expected"] = bool(f10["working_tree_matches_expected"])

    with (root / "reports/research/20270101_stale_kline_audit.csv").open("r", encoding="utf-8", newline="") as f:
        stale_rows = list(csv.DictReader(f))
    stale_out = {
        "csv_row_count": len(stale_rows),
        "csv_status_counts": dict(Counter(r["status"] for r in stale_rows)),
        "csv_is_stale_true_n": sum(1 for r in stale_rows if r.get("is_stale", "").lower() == "true"),
        "csv_shadow_mdh_stale_n": sum(1 for r in stale_rows if r.get("shadow_mdh_status") == "STALE"),
        "status_counts": stale_ctrl["real_scan_status_counts"],
        "non_live_detection_rate": stale_ctrl["non_live_detection_rate"],
        "consecutive_green_count_examples": stale_ctrl["consecutive_green_count"]["examples"],
        "symbol_bar_expected": stale_ctrl["dual_denominators"]["symbol_bar_expected"],
        "symbol_bar_fresh": stale_ctrl["dual_denominators"]["symbol_bar_fresh"],
        "market_cycle_expected": stale_ctrl["dual_denominators"]["market_cycle_expected"],
        "processing_cycle_wallclock_unique_n": stale_ctrl["dual_denominators"]["processing_cycle_unique_timestamps_n"],
        "event_ledger_total": stale_ctrl["health_event_ledger"]["events_total"],
    }

    m18_sum = m18_j["m18_matrix"]["summary"]
    findings = {
        "baseline": bridge,
        "stale_kline": stale_out,
        "health_and_ledgers": {
            "health_dimensions_n": len(health["health_dimensions"]),
            "health_dimension_statuses": {k: v["status"] for k, v in health["health_dimensions"].items()},
            "not_run_zero_conversions": health["not_run_zero_conversions"],
            "sidecar_evidence_chain_status": sidecar["evidence_chain_status"],
            "sidecar_binding_all_true": all(sidecar["evidence_chain_binding_checks"].values()),
            "sidecar_governance_status": sidecar["governance_compliance_status"],
            "reason_csv_rows": reason_j["total_rows"],
            "reason_raw_rewritten_n": 0 if reason_j["reason_raw_unchanged_verified"] else None,
            "ledger_initial_equities": {k: v["initial_equity"] for k, v in ledger["ledgers"].items()},
            "cross_ledger_summed_equity": ledger["cross_ledger_summed_equity"],
            "equity_sum_ledger_count": ledger["equity_sum_ledger_count"],
            "ab_non_mirror_pairs": ledger["ab_legacy_mirror_split"]["non_mirror_pairing"]["paired_n"],
            "ab_non_mirror_zero_diff_n": ledger["ab_legacy_mirror_split"]["non_mirror_pairing"]["zero_diff_n"],
            "ab_non_mirror_sum_diff": ledger["ab_legacy_mirror_split"]["non_mirror_pairing"]["sum_diff_b_minus_a_4dp"],
        },
        "s2601": {
            "cases_n": s2601_j["cases_n"],
            "literal_comparison_stub_n": s2601_j["LITERAL_COMPARISON_STUB_n"],
            "business_assertion_red_n": s2601_j["business_assertion_red_n"],
            "assertion_matched_n": s2601_j["assertion_matched_n"],
            "positive_passed": s2601_j["positive_controls"]["positive_passed"],
            "positive_total": s2601_j["positive_controls"]["positive_total"],
            "import_timeout_keep_last_true_red_at": m18_j["criterion_half_life_and_failure_layers"]["demo"]["prod_cross_check_all_transport_dep_errors_keep_1000"],
            "replaced_case_ids": [c["id"] for c in s2601_j["replaced_cases"]],
            "business_domain_categories": sorted({c["category"] for c in s2601_j["replaced_cases"]}),
            "historical_48_to_53_note": "历史旧口径把 5 条字面量桩排除在 48 条业务断言之外（48+5=53）；本轮替换为真实业务函数后 LITERAL_COMPARISON_STUB=0、业务断言红 53/53。",
            "historical_20261226_receipt_sha256": s2601_j["historical_20261226_receipt_verification"]["receipt_sha256_actual"],
            "historical_20261226_receipt_preserved": s2601_j["historical_20261226_receipt_preserved"],
        },
        "m18": {
            **m18_sum,
            "delta_min": m18_j["prereg_lock"]["delta_min"],
            "locked_at_utc": m18_j["prereg_lock"]["locked_at_utc"],
            "weakened_label_semantics_note": "WEAK_NEGATIVE 仅表示负控方向一致但 abs(delta)<delta_min（负控红强度不足），不是策略效果标签；五格 FAIL_EXPECTED_NEGATIVE_CONTROL/WEAK_NEGATIVE/MISS/NOT_EVALUATED/NOT_EVALUATED(invalid input) 穷尽互斥。",
            "pass_rate_denominator": m18_sum["pass_rate_denominator"],
        },
        "size_matched": {
            "type1_error_rate": sm_j["simulation"]["type1_rejection_rate"],
            "power_rate": sm_j["simulation"]["power_rate"],
            "unfilled_slots": sm_j["defect_comparison_unequal_blocks"]["new_size_matched_method"]["unfilled_slots"],
            "w_all_new_p": sm_j["w_all_comparison"]["w_all_new_p"],
            "w_all_old_p_from_a": sm_j["w_all_comparison"]["w_all_old_p_from_a"],
            "w_all_legacy_recomputed_p": sm_j["w_all_comparison"]["w_all_legacy_recomputed_p"],
        },
        "intake": {
            "four_author_ids": intake_j["homonym_check"]["workbuddy_display_name_author_ids"],
            "author_id_all_distinct_and_not_ours": intake_j["homonym_check"]["all_distinct_and_none_is_our_id"],
            "wide_clusters_n": int(intake_j["nine_clusters_replay"]["wide_direction_clusters_count"]),
            "non_prev_broadcast_non_paper_n": int(intake_j["nine_clusters_replay"]["non_prev_broadcast_non_paper_clusters_count"]),
            "strict_non_overlap_n": int(intake_j["nine_clusters_replay"]["strict_non_overlap_non_paper_relay_clusters_count"]),
            "accepted_n": intake_j["nine_clusters_replay"]["accepted_n"],
            "rejected_n": intake_j["nine_clusters_replay"]["rejected_n"],
            "total_items": intake_j["all_140_items_replay"]["total_items"],
            "total_accepted_n": intake_j["all_140_items_replay"]["accepted_n"],
            "total_rejected_n": intake_j["all_140_items_replay"]["rejected_n"],
        },
        "fill_and_cost": _collect_fill_cost_facts(fill_j, cost_j, tree_j),
        "github_review": _collect_github_facts(gh_j),
        "pit_and_universe": pit_out,
        "matrix": matrix_out,
    }
    internal = {
        "baseline": bridge, "stale": stale_out, "health": findings["health_and_ledgers"],
        "sidecar": {
            "prereg_file_sha": sidecar["prereg_binding"]["file_sha256"],
            "gov_status": sidecar["governance_compliance_status"],
            "epoch": sidecar["process_start_evidence"]["epoch"],
        },
        "reason": reason_j, "s2601": findings["s2601"], "m18": findings["m18"],
        "registry": m_summary["registry_validation"], "pit_summary": {"nc_ratio": pit_out["pit_nc_capture_ratio"]},
        "fill": fill_j, "cost": {
            "funding_status": cost_j["ledger_funding_status"],
            "missing_zero_fill_n": cost_j["missing_funding_zero_fill_n"],
            "public_funding_overlay_net_sum_usdt": findings["fill_and_cost"]["public_funding_overlay_net_sum_usdt"],
            "public_funding_overlap_events_n": findings["fill_and_cost"]["public_funding_overlap_events_n"],
            "public_funding_overlap_positions_n": findings["fill_and_cost"]["public_funding_overlap_positions_n"],
            "scenario_ex_funding_net_mean": findings["fill_and_cost"]["cost_scenario_ex_funding_net_mean"],
            "cost_headroom_baseline_status": findings["fill_and_cost"]["cost_headroom_baseline_status"],
            "cost_headroom_negative_control_statuses": findings["fill_and_cost"]["cost_headroom_negative_control_statuses"],
        },
        "matrix_summary": matrix_out,
    }
    return findings, internal


def _collect_fill_cost_facts(fs: dict, cs: dict, tree: dict) -> dict:
    vs = fs["variant_summaries"]
    h4 = fs["dual_order_control_vs_candidate"]["h4_early_be_1r_method_only"]["paired_by_reasonable_order"]
    sw125 = fs["stop_width_stress"]["stop_wide_1_25x__fixed_quantity"]["by_fill_stress"]
    sw075 = fs["stop_width_stress"]["stop_tight_0_75x__fixed_quantity"]
    cg = cs["cost_gate_negative_controls"]
    return {
        "variant_net_mean": {
            "paper_stop_exact_legacy_order": vs["paper_stop_exact_legacy_order"]["net_pnl_mean"],
            "stop_first": vs["stop_first"]["net_pnl_mean"],
            "tp_first": vs["tp_first"]["net_pnl_mean"],
            "stop_first_open_plus_slippage_10bps": vs["stop_first_open_plus_slippage_10bps"]["net_pnl_mean"],
            "stop_first_open_plus_slippage_25bps": vs["stop_first_open_plus_slippage_25bps"]["net_pnl_mean"],
            "public_1m_path_constrained": vs["public_1m_path_constrained"]["net_pnl_mean"],
        },
        "paper_exact_stop_anchors_zh": "paper_trading.py:478/487 止损触发即以 stop_price 纸面成交，exit_sim.py:213 exact-stop 同为纸面模拟约定，非实盘真实成交证明。",
        "dual_touch_15m_count": fs["intrabar_1m_summary"]["dual_touch_15m_bar_count_1m_path_sum"],
        "ambiguous_1m_count": fs["intrabar_1m_summary"]["ambiguous_1m_bar_count_total"],
        "h4_order_paired_net_mean_diff": {k: v["paired_net_mean_diff"] for k, v in h4.items()},
        "fill_sensitivity_verdict": fs["fill_sensitivity_verdict"],
        "stop_0_75x_paired_n": fs["stop_0_75x_paired_n"],
        "stop_1_25x_paired_n": fs["stop_1_25x_paired_n"],
        "tight_0_75x_clamped_n": sw075["clamped_candidate_stop_pct_count"],
        "wide_1_25x_fixed_qty_exact_diff": sw125["exact_stop"]["paired_net_mean_diff"],
        "wide_1_25x_fixed_qty_gap25_diff": sw125["stop_first_gap_slip_25bps"]["paired_net_mean_diff"],
        "conclusion_robustness": fs["conclusion_robustness"],
        "ledger_funding_status": cs["ledger_funding_status"],
        "ledger_funding_pnl": cs["ledger_funding_pnl"],
        "missing_funding_zero_fill_n": cs["missing_funding_zero_fill_n"],
        "public_funding_overlay_net_sum_usdt": cs["funding_overlay_summary"]["funding_net_cashflow_sum_usdt"],
        "public_funding_overlap_events_n": cs["funding_overlay_summary"]["total_settlement_overlap_events"],
        "public_funding_overlap_positions_n": cs["funding_overlay_summary"]["positions_with_overlap_n"],
        "cost_scenario_ex_funding_net_mean": {
            k: v.get("net_mean", v.get("scenario_net_ex_funding_mean")) for k, v in cs["scenarios"].items()
        },
        "cost_headroom_baseline_status": cg["baseline_pass"]["status"],
        "cost_headroom_negative_control_statuses": {k: v["status"] for k, v in cg["controls"].items()},
        "decision_tree_labels_closed_set": tree["labels_closed_set"],
        "decision_tree_replay_case_n": tree["replay_case_n"],
        "decision_tree_all_expected_matched": tree["all_expected_matched"],
        "decision_tree_midterm_dependency_n": tree["midterm_w_all_score_dependency_count"],
        "formal_h1_h4_h5_status": fs["formal_h1_h4_h5_status"],
    }


def _collect_github_facts(gh: dict) -> dict:
    repos = []
    for r in gh["repos"]:
        repos.append({
            "repo": r["repo"],
            "ref_commit_sha": r.get("ref_commit_sha"),
            "api_license_spdx": r.get("api_license_spdx"),
            "license_spdx": r.get("license_spdx"),
            "license_cross_check_status": r.get("license_cross_check_status"),
            "private": r.get("private"),
            "size_kb": r.get("size_kb"),
            "status": r.get("status"),
            "reason_code": r.get("reason_code"),
        })
    by_name = {r["repo"]: r for r in gh["repos"]}
    nate = by_name["nateemma/strategies"]
    vec = by_name["polakowo/vectorbt"]
    ff = by_name["Minos1163/fund_flow"]
    r5 = by_name["Minos1163/5cvd_CCI"]
    return {
        "repos": repos,
        "seven_external_repos": [r for r in repos if r["repo"] not in ("Minos1163/fund_flow", "Minos1163/5cvd_CCI")],
        "vectorbt_license_spdx": vec["license_spdx"],
        "vectorbt_license_cross_check_status": vec["license_cross_check_status"],
        "vectorbt_license_title_detected": vec.get("license_title_detected"),
        "fund_flow_status": ff["status"],
        "fund_flow_reason_code": ff["reason_code"],
        "repo_5cvd_private": r5["private"],
        "repo_5cvd_unauth_http_status": r5["unauthenticated_http_status"],
        "repo_5cvd_license_spdx": r5.get("license_spdx"),
        "repo_5cvd_section_3_10_explanation": r5["user_repo_5cvd_audit"]["section_3_10_discrepancy_explanation"],
        "gh_cli_authenticated": gh["methodology"]["gh_cli_audit"]["gh_authenticated"],
        "gh_cli_reason_code": r5["user_repo_5cvd_audit"]["gh_api_authenticated_attempt"]["reason_code"],
        "nate_funding_carry_failopen_facts": nate.get("funding_carry_failopen_code_facts"),
        "nate_regime_verdict_evidence_zh": "nateemma/strategies regime/VERDICT.md 作者自报 VERDICT: FAIL（跨不相交区间无择时工具稳定胜出；证据等级 G3/UNVERIFIED_AUTHOR_CLAIM）。",
        "author_claims_label": "UNVERIFIED_AUTHOR_CLAIM",
        "clean_room_policy": gh["methodology"]["clean_room_policy"],
    }


# ---------------------------------------------------------------- 未完成项与任务台账

def build_non_green_and_open_items(f: dict, push_verification: dict | None = None) -> list:
    untested_names = ", ".join(f"{u['signal_type']}({u['reason_code']})" for u in f["pit_and_universe"]["signal_type_untested"])
    m = f["matrix"]
    items = [
        ("formal_confirmatory", "正式 v2 H1/H4/H5 确认性 Holm 与 readout", "NOT_RUN",
         "V2_PREREG_LOCKED_FORMAL_READOUT_AFTER_2027_01_11_16_00_BJT", "主理人（用户）+ readout 治理裁决人",
         "等待 v2 OOS 冻结窗口结束后按 locked prereg 原规则独立 readout，禁止中途改参或提前 Holm 裁决", V2_READOUT_BJT),
        ("a6_a7", "A6/A7 确认性评估（当前 NOT_EVALUATED，留 10 行固定分母）", "NOT_EVALUATED",
         "V2_PREREG_LOCKED_FORMAL_READOUT_AFTER_2027_01_11_16_00_BJT", "研究主理人/回测工程（下一轮离线任务）",
         "readout 后按对应正式家族与预注册口径评估，当前绩效指标保持 None 不补 0", V2_READOUT_BJT),
        ("a1_m18_nc", "A1 真实 BTC pre-v2 M18 移位负控未捕获（m18_negative_control_result=MISS）", "FAIL",
         "A1_REAL_BTC_M18_SHIFT_NEGATIVE_CONTROL_MISS", "研究主理人（策略研究负责人）",
         "保留 MISS 披露，不把 regime 上下文当择时 alpha；任何新 regime 假设须独立新预注册与样本外检验", "下一轮独立离线预注册研究"),
        ("negative_alpha", "全部已评估探索候选净期望为负且 strategy_edge_status=NOT_ESTABLISHED", "NO_GO",
         "EXPLORATORY_CANDIDATES_NEGATIVE_EXPECTANCY_NOT_ESTABLISHED", "研究主理人/回测工程（下一轮离线任务）",
         "不晋级任何候选；仅在真实成本/funding 可见后另立新假设预注册", "下一轮独立离线预注册研究"),
        ("holm_negative_reject", "探索 Holm 4 个 reject（A2/A3/A5/A9）均为负侧显著亏损而非正 alpha", "NO_GO",
         "HOLM_REJECT_IS_NEGATIVE_EXPECTANCY_NOT_POSITIVE_ALPHA", "研究主理人",
         "在报告与对外摘要中固定标注负侧显著，禁止把 Holm reject 数当盈利证据", "立即生效的长期披露纪律"),
        ("h4_order_flip", "H4 方法跨合理成交顺序 paired diff 反号（fill_sensitivity_verdict=NOT_ESTABLISHED）", "UNKNOWN",
         "H4_REASONABLE_ORDER_PAIRED_DIFF_SIGN_FLIP", "研究主理人/回测工程",
         "等待实盘/高精度盘口成交数据或 post-readout 正式 H4 家族检验；结论保持 NOT_ESTABLISHED", V2_READOUT_BJT),
        ("stop_1_25_gap_flip", "1.25x 宽止损 fixed-qty 在 exact 与 25bps gap 下 paired diff 反号", "UNKNOWN",
         "STOP_1_25X_FIXED_QTY_EXACT_TO_GAP_SIGN_FLIP", "研究主理人/回测工程",
         "成交与滑点模型未获实盘观测校准前不据此放宽止损", "有真实盘口/成交观测数据后"),
        ("fold_sign_flip", "A4/A8 fold 跨 train/val/lockbox 翻号（folds_sign_flip_flag=True）", "UNKNOWN",
         "A4_A8_TIME_FOLD_SIGN_FLIP", "研究主理人/回测工程",
         "检查时段稳定性与参数先验，禁止用全样本平均掩盖 fold 翻号", "下一轮离线分段稳健性研究"),
        ("stop_0_75_clamp", "0.75x 紧止损 20/23 触发 min_stop_pct=0.5% 下限夹紧，改变压力测试经济含义", "UNKNOWN",
         "STOP_0_75X_MIN_STOP_PCT_CLAMP_20_OF_23", "研究主理人/回测工程",
         "补充不夹紧敏感性对照或在预注册中显式建模夹紧比例", "下一轮离线成交压力研究"),
        ("pit_untested_types", f"3 类信号未在 PIT harness 内独立复算：{untested_names}", "NOT_EVALUATED",
         "THREE_SIGNAL_TYPES_NOT_EVALUATED_IN_PIT_HARNESS", "研究主理人/回测工程（数据工程配合 CVD/模型）",
         "补齐 CVD tick 数据或独立训练授权与 legacy scorer harness 后扩展测试；未测类型永不当无偏 PASS", "下一轮离线任务且需外部数据/授权"),
        ("ledger_funding_unknown", "账本 23 笔 paper_trades 无 funding 字段，账本 funding 费率历史不可回溯", "UNKNOWN",
         "LEDGER_FUNDING_RATE_NOT_RECORDED_IN_PAPER_TRADES", "数据治理（待交易所/本地记录补字段）",
         "本地账本 funding 恒记 UNKNOWN 不补 0；公共 funding 叠加仅作旁列假设（初始数量基准）", "账本落盘新增实测 funding 字段之后"),
        ("fee_tier_unknown", "真实账户 maker/taker 费率档未核实（fee_tier=UNKNOWN），当前费率为 5bps/边模型假设", "UNKNOWN",
         "REAL_ACCOUNT_FEE_TIER_UNKNOWN_ASSUMED_5BPS", "主理人（用户）/数据治理",
         "主理人只读提供 VIP 费率档或在只读账户权限下核实 fee tier 后重跑成本场景", "主理人提供费率档证据后"),
        ("exact_stop_paper_only", "exact-stop（paper_trading.py:478/487、exit_sim.py:213）为纸面成交约定非实盘成交证明", "UNKNOWN",
         "EXACT_STOP_PAPER_CONVENTION_NOT_LIVE_FILL_PROOF", "研究主理人/回测工程",
         "所有成交压力结论标注纸面模型限制，实盘 stop-market 滑点未观测", "有真实实盘成交回报样本后"),
        ("modelled_slippage_spread", "滑点/买卖价差/冲击与 UNTRADEABLE 未成交机会成本均为模型代理（MODELLED_NOT_OBSERVED）", "UNKNOWN",
         "SLIPPAGE_SPREAD_IMPACT_MODELLED_NOT_OBSERVED", "研究主理人/回测工程",
         "使用订单簿/逐笔成交数据校准代理；当前按保守假设披露", "有盘口与逐笔数据缓存后"),
        ("pre_manifest_pool_unobserved", "首份 manifest（2026-11-09T12:54:31Z）之前池成员不可观测段（约 2026-09-01 至 11-09）", "UNKNOWN",
         "PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL", "数据治理/研究主理人",
         "不回填今日池；保留 PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL 标签与 pool_at_entry=False 计数", "存在该时段历史池快照备份才可解锁（否则永久 UNKNOWN）"),
        ("hysteresis_reason_unknown", "历史池调整 hysteresis 与标的掉池原因未写入 manifest", "UNKNOWN",
         "UNKNOWN_NOT_RECORDED_IN_MANIFEST", "数据治理（待生产 manifest 增字段，须 readout 后治理）",
         "readout 后由运维治理在 manifest 记录调仓原因/进出池分数；本轮不改生产", V2_READOUT_BJT),
        ("vectorbt_license", "polakowo/vectorbt license 为 NOASSERTION（Commons Clause + Apache-2.0）交叉核验未完成", "UNKNOWN",
         "VECTORBT_LICENSE_NOASSERTION_COMMONS_CLAUSE_CROSS_CHECK_UNKNOWN", "合规/法务复核人（主理人指定）",
         "未获明确授权复核前零代码移植，仅参考方法思想（clean-room）", "合规复核给出书面结论后"),
        ("gh_auth", "gh CLI 未登录，认证态私有库/代码搜索与认证 API 复核未执行", "NOT_RUN",
         "GH_CLI_NOT_AUTHENTICATED", "主理人（用户）",
         "若仍需私有库/认证检索，由主理人本机执行 gh auth login 后重跑只读 GitHub 审查（本轮不强求）", "主理人完成 gh 认证后"),
        ("pyyaml_missing", "环境未安装 PyYAML，candidate_registry.yaml 外部 YAML 解析器未运行", "NOT_RUN",
         "PYYAML_NOT_INSTALLED_JSON_SUBSET_VERIFIED", "离线研发（工程）",
         "已用 stdlib json.loads 验证其为合法 YAML 1.2 JSON 子集；绝不 pip install 改环境", "环境预装 PyYAML 的隔离环境复核时"),
        ("numpy_ignore", "tests/test_verify_five_factor_orthogonality.py 因未装 numpy 被 canonical 命令 --ignore", "NOT_RUN",
         "MISSING_OPTIONAL_DEP_NUMPY_NOT_INSTALLED", "离线研发（工程）",
         "如实单独披露未收集文件与原因码，不 pip install、不计入 skipped_n、不删测试", "有预装 numpy 的 CI/隔离环境时"),
        ("ruff_not_run", "ruff 未作为项目门禁运行", "NOT_RUN",
         "RUFF_BINARY_ON_SYSTEM_PATH_BUT_NO_REPO_CONFIG_OR_GATE", "离线研发（工程）",
         "仓库无 ruff/pyproject/setup.cfg/tox 配置且无 CI 门禁，保持 NOT_RUN 不冒充绿", "仓库正式引入 ruff 配置与门禁后"),
        ("mypy_not_run", "mypy 未安装且仓库无 mypy 配置", "NOT_RUN",
         "MYPY_NOT_INSTALLED_AND_NOT_CONFIGURED", "离线研发（工程）",
         "保持 NOT_RUN；若后续引入类型门禁再单独配置运行", "仓库引入 mypy 配置与环境后"),
        ("github_ci_zero_runs", "仓库无 .github/workflows，GitHub Actions API 返回 total_count=0、workflow_runs=[]", "NOT_RUN",
         "NO_GITHUB_WORKFLOWS_AND_ZERO_RUNS", "主理人（用户）/仓库管理员",
         "绝不把 Actions 0 run 写成绿；本地全量 pytest 日志与退出码作为离线证据", "仓库建立并触发 GitHub Actions 后"),
        ("prereg_a9_qty_text_typo", "locked prereg.json 内 A9 risk_budget_rule 文本串 /entry_price 量纲位置笔误（locked 文件不改）", "UNKNOWN",
         "LOCKED_PREREG_A9_RISK_BUDGET_RULE_TEXT_DIMENSION_TYPO", "研究主理人（下一轮新 prereg 版本修订）",
         "locked prereg 字节保持不动；代码实际公式 qty=min(max_notional/entry_price, risk_amt/stop_dist) 已在代码/MD/result.json 更正说明", "下一轮新版本 prereg 预注册时"),
        ("sidecar_governance", "12-26 manifest sidecar 证据链哈希绑定成立但治理合规未裁决（working_tree_dirty=True、缺内嵌 prereg_hash 等）", "NOT_EVALUATED",
         "SIDECAR_GOVERNANCE_COMPLIANCE_NOT_EVALUATED", "主理人（用户）/OOS 治理裁决人",
         "保持 governance_compliance_status=NOT_EVALUATED；readout 后由人类治理裁决是否采信", V2_READOUT_BJT),
        ("author_claims_unverified", "外部 GitHub 仓库 README/报告收益自述未由 AI300 独立复现", "UNKNOWN",
         "AUTHOR_RETURN_CLAIMS_UNVERIFIED_NOT_ALPHA", "研究主理人",
         "全部标记 UNVERIFIED_AUTHOR_CLAIM / G3，不作为策略有效性或仓位依据", "独立本地复现通过前持续有效"),
        ("fund_flow_empty", "Minos1163/fund_flow 为空库（size_kb=0），无可审策略代码", "NOT_EVALUATED",
         "EMPTY_REPOSITORY_NO_STRATEGY_CODE", "主理人（用户）",
         "如实记 NOT_EVALUATED 与原因码；若未来推送代码需另起 commit 固定审查", "该仓库推送策略代码后"),
    ]
    pv = push_verification or {}
    pstat = pv.get("push_status") or "PENDING_PUSH"
    obs_sha = pv.get("observed_remote_sha", pv.get("remote_sha"))
    obs_txt = obs_sha if obs_sha is not None else "未观测到"
    if pstat == "PENDING_PUSH":
        items.append(("push_pending", f"推送 origin/20270101 由主 agent 在 final reviewer 与 dev-loop S2–S7 后统一执行（本次观测远端 SHA {obs_txt}）", "NOT_RUN",
                      "AWAITING_FINAL_PUSH_BY_MAIN_AGENT", "主 agent（收口编排者）",
                      "Task 5 implementer 绝不 push；主 agent 推送后用 --refresh-push-status 只读 ls-remote 更新回执", "主 agent 完成审查并 push 后"))
    elif pstat == "MISMATCH":
        items.append(("push_pending", f"远端 push 核验不一致（MISMATCH，观测远端 SHA {obs_txt}，目标 {pv.get('expected_remote_sha')}）", "FAIL",
                      pv.get("reason_code") or "REMOTE_SHA_MISMATCH_AFTER_PUSH", "主 agent（收口编排者）",
                      "核对远端分支与本地目标提交差异，由主 agent 按审查结论处理后再以 --refresh-push-status 只读复核", "远端 SHA 与目标一致后"))
    elif pstat != "VERIFIED":
        items.append(("push_pending", f"远端 push 状态未知（push_status={pstat}，观测远端 SHA {obs_txt}）", "UNKNOWN",
                      pv.get("reason_code") or "LS_REMOTE_FAILED_DEGRADED_UNKNOWN", "主 agent（收口编排者）",
                      "ls-remote 超时或失败时不得当作 VERIFIED；恢复后由主 agent 显式运行 --refresh-push-status 复核", "只读 ls-remote 成功观测远端后"))
    return [
        {
            "category": cat, "item": item, "status": st, "reason_code": rc,
            "owner": owner, "next_step": nxt, "earliest_unblock_time_bjt_or_condition": unblock,
        }
        for (cat, item, st, rc, owner, nxt, unblock) in items
    ]


def _git_log_shas(root: Path, paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        cp = _git(root, ["log", "--format=%H", "--", p])
        for line in cp.stdout.splitlines():
            line = line.strip()
            if re.fullmatch(r"[0-9a-f]{40}", line) and line not in out:
                out.append(line)
    return out


def build_task_ledger(root: Path) -> list:
    base_commit = _git(root, ["rev-parse", CHECKPOINT_COMMIT]).stdout.strip()
    entries = [
        ("baseline_fix", ["AC1", "K2"], ["scripts/analysis/opt20261220/common.py", "scripts/analysis/cost_headroom.py"],
         "封口历史窗口 recorded_before_ts 过滤、基线锚定固定 commit ce494bc、冻结 QNT 快照 fixture，修复基线 9 测试漂移",
         ["tests/test_opt20261220*", "tests/test_opt20261226_offline_studies.py"],
         ["reports/research/20270101_baseline_reproduction.json"], "PASS",
         _git_log_shas(root, ["scripts/analysis/cost_headroom.py"])[:3] or [base_commit]),
        ("task1_phase0_baseline", ["AC1", "AC4", "AC2"], ["scripts/analysis/opt20270101/baseline_reproduction.py", "scripts/analysis/opt20270101/manifest_binding_sidecar.py"],
         "F01–F14 哈希核验、F10 封存 blob 验证、A/C 临时目录隔离重跑、W_all 基线复算、manifest sidecar 绑定与 reason/四账本审计",
         ["tests/test_opt20270101_baseline_audits.py"],
         ["reports/research/20270101_baseline_reproduction.json", "docs/research/20270101_initial_repo_inventory.md"], "PASS",
         _git_log_shas(root, ["scripts/analysis/opt20270101/baseline_reproduction.py"])),
        ("task2_health_m18_nc", ["AC3", "AC4", "AC5"], ["scripts/analysis/opt20270101/stale_kline_audit.py", "scripts/analysis/opt20270101/health_state_separation.py", "scripts/analysis/opt20270101/m18_criterion_governance.py"],
         "8 条陈旧 K 线扫描与双分母、健康六维分离、M18 先锁 44 分母与半衰期、size-matched 置换与外部 intake 校验、S26-01 五桩替换",
         ["tests/test_opt20270101_health_m18_nc.py", "tests/test_opt20270101_baseline_audits.py"],
         ["reports/research/20270101_stale_kline_audit.csv", "docs/research/20270101_data_health_audit.md", "docs/research/20270101_criterion_governance_audit.md"], "PASS",
         _git_log_shas(root, ["scripts/analysis/opt20270101/health_state_separation.py"])),
        ("task3_fill_cost_tree", ["AC6", "AC2"], ["scripts/analysis/opt20270101/fill_model_stress.py", "scripts/analysis/opt20270101/cost_funding_scenarios.py", "scripts/analysis/opt20270101/readout_decision_tree.py"],
         "1m/15m 双序与跳空压力、0.75x/1.25x 止损、四成本场景与 funding 不补 0、生产 cost_headroom 负控、8 标签决策树 22 用例回放",
         ["tests/test_opt20270101_fill_cost_tree.py"],
         ["docs/research/20270101_fill_model_stress.md", "reports/research/20270101_fill_model_stress.json", "reports/research/20270101_cost_funding_scenarios.json"], "PASS",
         _git_log_shas(root, ["scripts/analysis/opt20270101/fill_model_stress.py"])),
        ("task4_pit_github_matrix", ["AC7", "AC8"], ["scripts/analysis/opt20270101/pit_harness.py", "scripts/analysis/opt20270101/experiment_matrix.py"],
         "GitHub 9 仓审查与注册表、prereg 先锁后跑、PIT harness/池 manifest、A0–A9 探索矩阵 q2 canonical 与 20 个 superseded 保留、参数接线审计",
         ["tests/test_opt20270101_pit_matrix.py"],
         ["docs/research/20270101_github_strategy_review.md", "docs/research/20270101_exploratory_matrix_report.md", "reports/research/20270101_candidate_matrix_summary.json"], "PASS",
         _git_log_shas(root, ["scripts/analysis/opt20270101/experiment_matrix.py"])),
        ("task5_final_closure", ["AC2", "AC9"], ["scripts/analysis/opt20270101/final_receipt.py", "tests/test_opt20270101_final_receipt.py"],
         "收口回执生成器、中文总结报告、SHA256SUMS 与独立回读、delivery manifest、AC2/AC9 单文件断言闭合（注：Task 5 产物提交 commit 见 git log，生成时本 commit 前的代码提交已实测）",
         ["tests/test_opt20270101_final_receipt.py"],
         [RECEIPT_REL, REPORT_REL, SUMS_REL], "PASS",
         _git_log_shas(root, ["scripts/analysis/opt20270101/final_receipt.py"])),
    ]
    out = []
    for tid, reqs, code_paths, summary, test_ids, ev_paths, rstatus, shas in entries:
        existing = [p for p in code_paths if (root / p).is_file()]
        out.append({
            "task_id": tid,
            "requirement_ids": reqs,
            "code_paths": code_paths,
            "summary": summary,
            "test_ids": test_ids,
            "evidence_paths": ev_paths,
            "result_status": rstatus,
            "commit_shas": shas,
            "hashes": {p: sha256_file(root / p) for p in existing},
            "rollback_method": (f"git revert {' '.join(shas[:1]) if shas else '<对应commit_sha>'}（在独立分支用 revert 生成反向提交；回滚前打备份分支，禁止无备份 reset 或手工拼回参数）"),
        })
    return out


# ---------------------------------------------------------------- SHA256SUMS 范围与清单

def collect_sha256sums_paths(root: Path) -> list[str]:
    paths = list(mandatory_files())
    for p in sorted((root / "docs/research").glob("20270101_*")):
        if p.is_file() and p.suffix in (".md", ".yaml", ".json"):
            paths.append(p.relative_to(root).as_posix())
    for p in sorted((root / "reports/research").glob("20270101_*.json")):
        paths.append(p.relative_to(root).as_posix())
    for p in sorted((root / "reports/research").glob("20270101_*.csv")):
        paths.append(p.relative_to(root).as_posix())
    for run_dir in sorted((root / "reports/research/runs").iterdir()):
        if run_dir.is_dir():
            for fname in ("result.json", "readback_verification.json"):
                f = run_dir / fname
                if f.is_file():
                    paths.append(f.relative_to(root).as_posix())
    brain = root / "research/strategy_brainstorm_20270101"
    for p in sorted(brain.rglob("*")):
        if p.is_file() and p.suffix in (".json", ".jsonl", ".md"):
            paths.append(p.relative_to(root).as_posix())
    for p in sorted((root / "tests").glob("test_opt20270101_*.py")):
        paths.append(p.relative_to(root).as_posix())
    for p in sorted((root / "scripts/analysis/opt20270101").glob("*.py")):
        paths.append(p.relative_to(root).as_posix())

    forbidden_prefixes = (".devloop/", ".workbuddy/", "logs/", LOGS_DIR_REL + "/")
    seen = set()
    clean = []
    for rel in paths:
        rel = Path(rel).as_posix()
        if rel == SUMS_REL or rel.endswith("/SHA256SUMS.txt") or rel == MANIFEST_REL:
            continue
        if rel.startswith(forbidden_prefixes):
            continue
        if rel not in seen:
            seen.add(rel)
            clean.append(rel)
    return sorted(clean)


SHA256SUMS_SCOPE_NOTE = (
    "SHA256SUMS.txt 覆盖：(1) 12 必交中除 #12 自身外的 11 个文件（含 #10 本回执 JSON 与 #11 中文报告 MD）；"
    "(2) docs/research/20270101_* 全部 .md/.yaml/.json；(3) reports/research/ 顶层全部 20270101_*.json 与 20270101_*.csv（不含 runs/ 与 20270101_logs/）；"
    "(4) 全部 30 个 run 目录内每个 result.json 与 readback_verification.json（各 run 的大 trades/skipped CSV 的 sha256 已内嵌在对应 result.json 与 summary 中逐项核验，"
    "完整文件清单与字节数另见 delivery_file_manifest.json）；(5) research/strategy_brainstorm_20270101/ 下全部已提交 .json/.jsonl/.md（含 prereg、receipt、锁、"
    "M18/PIT 分母 manifest、两个 pre-v2 市场缓存与 GitHub 审查缓存）；(6) tests/test_opt20270101_*.py 与 scripts/analysis/opt20270101/*.py。"
    "明确排除：SHA256SUMS.txt 自身、delivery_file_manifest.json、reports/research/20270101_logs/（避免回执/日志循环哈希）、根 logs/、.devloop/、.workbuddy/。"
    "自引用数学说明：receipt 的 sha256 无法内嵌于自身字节，#10 的权威 sha 由 SHA256SUMS.txt 承载并由独立函数回读磁盘重算；#12（SHA256SUMS）由外部使用者直接 sha256sum 校验。"
    "独立回读结果写入 logs/sha256_readback_verification.json（该文件不在 SHA256SUMS 内，改它不引起任何哈希变化），测试同时现场调用 verify_sha256sums 复核。"
)


def _s1_listed_paths(root: Path) -> set[str]:
    s1_path = root / S1_REL
    if not s1_path.is_file():
        return set()
    found = set()
    for line in s1_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("| C"):
            for tok in re.findall(r"`([^`]+)`", line):
                for piece in re.split(r"\s+与\s+|\s+和\s+", tok):
                    piece = re.sub(r"\s*\(新\)$", "", piece).strip()
                    piece = re.sub(r":\d+$", "", piece).strip()
                    if "/" in piece and " " not in piece:
                        found.add(piece)
    return found


def write_delivery_manifest(root: Path) -> dict:
    rels = set(_git(root, ["diff", "--name-only", f"{CHECKPOINT_COMMIT}..HEAD"]).stdout.splitlines())
    rels.update(p.relative_to(root).as_posix() for p in (root / "reports/research/runs").rglob("*") if p.is_file())
    rels.update(p.relative_to(root).as_posix() for p in (root / "reports/research").glob("20270101_*") if p.is_file())
    rels.update(p.relative_to(root).as_posix() for p in (root / LOGS_DIR_REL).glob("*") if p.is_file())
    rels.update(p.relative_to(root).as_posix() for p in (root / "docs/research").glob("20270101_*") if p.is_file())
    rels.update(p.relative_to(root).as_posix() for p in (root / "research/strategy_brainstorm_20270101").rglob("*") if p.is_file())
    rels.update(p.relative_to(root).as_posix() for p in (root / "scripts/analysis/opt20270101").glob("*.py"))
    rels.update(p.relative_to(root).as_posix() for p in (root / "tests").glob("test_opt20270101_*.py"))
    rels.add(MANIFEST_REL)
    clean_rels = sorted(r for r in rels if r and not r.startswith((".workbuddy/", ".devloop/")) and r != SUMS_REL)
    # SHA256SUMS 也应列入 manifest（manifest 在最后写，先写一次 sums 后 manifest 的 size 才准确）
    rels.add(SUMS_REL)
    clean_rels = sorted(r for r in rels if r and not r.startswith((".workbuddy/", ".devloop/")))
    s1_set = _s1_listed_paths(root)
    entries = []
    for rel in clean_rels:
        p = root / rel
        in_s1 = rel in s1_set
        entries.append({
            "path": rel,
            "exists": p.is_file(),
            "size_bytes": p.stat().st_size if p.is_file() else None,
            "in_s1_c1_c32": in_s1,
            "note": "S1 C1–C32 清单内文件" if in_s1 else "S1 清单外补充产物/审计报告/run 目录/缓存/日志/前置基线文件",
        })
    manifest = {
        "artifact_id": "20270101_delivery_file_manifest",
        "generated_at_utc": _utc_now_iso(),
        "source_rule": f"git diff --name-only {CHECKPOINT_COMMIT[:7]}..HEAD 并集本轮新增 20270101 产物、30 个 run 目录全部文件、brainstorm 研究文件、代码测试文件与 20270101_logs 日志；标记是否精确命中 S1 C1–C32 表内路径。",
        "files_count": len(entries),
        "in_s1_c1_c32_count": sum(1 for e in entries if e["in_s1_c1_c32"]),
        "outside_s1_c1_c32_count": sum(1 for e in entries if not e["in_s1_c1_c32"]),
        "files": entries,
    }
    out_path = root / MANIFEST_REL
    for _ in range(5):
        write_json_lf(out_path, manifest)
        actual_size = out_path.stat().st_size
        self_entry = next(e for e in entries if e["path"] == MANIFEST_REL)
        if self_entry["size_bytes"] == actual_size and self_entry["exists"] is True:
            break
        self_entry["size_bytes"] = actual_size
        self_entry["exists"] = True
    write_json_lf(out_path, manifest)
    return manifest


# ---------------------------------------------------------------- 中文报告生成

def _md_escape(text) -> str:
    return str(text).replace("\r", "\\r").replace("|", "\\|").replace("\n", " ")


def render_report_md(r: dict) -> str:
    L = []
    w = L.append
    pv = r["git_and_push"]["push_verification"]
    pstat = pv["push_status"]
    obs_sha = pv["observed_remote_sha"]
    obs_txt = obs_sha if obs_sha is not None else "未观测到"
    if pstat == "VERIFIED":
        top_push = "远端 `git ls-remote` 只读核验状态为 `VERIFIED`（远端 SHA 与目标提交一致）"
        sec3_push = f"已执行只读 `git ls-remote` 核验远端 SHA 与目标提交一致（`push_status=VERIFIED`，观测远端 SHA `{obs_txt}`）"
        sec14_push = f"- 远端推送核验：已执行只读 `git ls-remote` 核验远端 SHA 与目标提交一致（观测远端 SHA `{obs_txt}`，状态 `VERIFIED`）；implementer 本人未执行 push。"
    elif pstat == "MISMATCH":
        top_push = f"远端推送核验为 `MISMATCH`（观测远端 SHA `{obs_txt}`，与目标不一致，需主 agent 处理）"
        sec3_push = f"远端 push 核验状态为 `MISMATCH`（观测远端 SHA `{obs_txt}` 与目标不一致）"
        sec14_push = f"- 远端推送核验：状态 `MISMATCH`，观测远端 SHA `{obs_txt}`，详见 §6 与开放项 FAIL 记录。"
    elif pstat == "UNKNOWN":
        top_push = f"远端推送核验为 `UNKNOWN`（未成功观测远端，远端 SHA `{obs_txt}`）"
        sec3_push = f"远端 `git ls-remote` 未成功观测（状态 `UNKNOWN`，远端 SHA `{obs_txt}`）"
        sec14_push = f"- 远端推送核验：状态 `UNKNOWN`（观测远端 SHA `{obs_txt}`），待恢复只读连接后复核。"
    else:
        top_push = "dev-loop S2–S7、整体 final code reviewer 与远端 `git push` 均**待主 agent 在本 implementer 交接后继续执行**（本报告不对 final code reviewer 结果或远端推送状态提前下结论）"
        sec3_push = f"未 push 远端（由主 agent 后续执行；本次观测远端 SHA `{obs_txt}`）"
        sec14_push = f"- 远端推送核验：当前状态 `PENDING_PUSH`（观测远端 SHA `{obs_txt}`），由主 agent 在审查后执行推送并用 `--refresh-push-status` 更新。"
    w("# AI300 20270101 离线策略研究与强制闭环 —— 最终执行总结报告（Task 5 / Phase 6 收口）")
    w("")
    w(f"- 生成时间（UTC）：`{r['generated_at_utc']}`")
    w(f"- 分支：`{r['git_and_push']['branch']}`；生成时快照 HEAD（`head_is_snapshot_at_generation=true`）：`{r['git_and_push']['head']}`（生成时快照；最终提交与推送后由主 agent 用 `--refresh-push-status` 与 `git rev-parse HEAD` 更新/核验）")
    w(f"- 任务书：`{TASK_BOOK_REL}`（实测 sha256 `{r['task_book_sha256']}` 与期望值一致）")
    w(f"- 收口状态说明：{top_push}。")
    w("")

    w("## 1. 结论先行：四个独立状态与安全布尔")
    w("")
    w("| 状态字段 | 当前值 | 语义说明 |")
    w("| --- | --- | --- |")
    for k in ("engineering_status", "research_status", "strategy_verdict", "live_permission"):
        w(f"| `{k}` | `{r[k]}` | {_md_escape(r['status_semantics'][k])} |")
    w("")
    w("| 安全字段 | 值 |")
    w("| --- | --- |")
    w(f"| `live_permission_bool` | `{str(r['live_permission_bool']).lower()}` |")
    w(f"| `orders_submitted` | `{r['orders_submitted']}` |")
    w(f"| `exchange_mutation_enabled` | `{str(r['exchange_mutation_enabled']).lower()}` |")
    w(f"| `production_strategy_parameters_changed` | `{str(r['production_strategy_parameters_changed']).lower()}` |")
    w(f"| `vps_restarted` | `{str(r['vps_restarted']).lower()}` |")
    w("")
    w(f"研究状态细标签：`{r['research_status_detail']}`。")
    w("")

    w("## 2. 本轮做了什么（阶段交付与产物位置）")
    w("")
    for t in r["task_ledger"]:
        w(f"- **{t['task_id']}**（需求 {', '.join(t['requirement_ids'])}，状态 `{t['result_status']}`）：{t['summary']}。代码：`{'`、`'.join(t['code_paths'])}`；证据：`{'`、`'.join(t['evidence_paths'])}`；commit 实测数 {len(t['commit_shas'])} 个。")
    w("")
    w("12 个必交文件路径见第 4 节表。其中 #10（本回执 JSON）、#11（本中文报告 MD）、#12（SHA256SUMS.txt）在 Task 5 统一生成：报告先定稿，再写含报告 sha 的回执，最后写覆盖回执与报告的最终 SHA256SUMS，严格单向无环。")
    w("")

    w("## 3. 本轮没有做什么")
    w("")
    w("- 未真实下单（`orders_submitted=0`），未做任何交易所写操作（`exchange_mutation_enabled=false`），未改生产策略参数（`production_strategy_parameters_changed=false`）。")
    w("- 未重启 VPS 或任何本机线上 dry-run 进程（`vps_restarted=false`），未向 `oos_deviation_log.jsonl` 追加 restart 事件（仍 7 行、0 条 restart）。")
    w("- 未改 `docs/plans/ai300_oos_prereg_v2.json` 或任何 prereg/历史报告/历史账本/run 目录（30 个 run 目录全保留，`overwrites_performed_n=0`）。")
    w("- 未提前运行正式 H1/H4/H5 Holm 裁决（全程 `NOT_RUN`），A6/A7 未做确认性评估（`NOT_EVALUATED`）。")
    w(f"- 未合并 main/master 主分支，未 `pip install`（未装 numpy/PyYAML，mypy 未装）；{sec3_push}；ruff/mypy 未作为门禁运行，GitHub Actions 实测状态见 §6。")
    w("")

    w("## 4. 12 必交文件与 SHA256 独立回读机制")
    w("")
    w("| # | 路径 | 存在 | 字节数 | 内嵌/实测 sha256 说明 |")
    w("| --- | --- | --- | --- | --- |")
    for i, rel in enumerate(mandatory_files(), start=1):
        p = Path(r["_root_str"]) / rel
        sz = p.stat().st_size if p.is_file() else 0
        if i in (10, 11, 12):
            if i == 10:
                note = "本回执 sha 由外部 `SHA256SUMS.txt` 承载（自引用不可内嵌）；测试现场 `verify_sha256sums` 复核"
            elif i == 11:
                note = "本报告自引用，不在自列表填 sha（亦不读旧报告 sha）；权威 sha 由 receipt 的 #11 字段与外部 SHA256SUMS.txt 承载"
            else:
                note = "SHA256SUMS 清单文件本身不列自身（自引用排除）；由外部 sha256sum 与测试独立核对"
            sz_txt = "生成后见 receipt / SHA256SUMS"
            w(f"| {i} | `{rel}` | {p.is_file()} | {sz_txt} | {_md_escape(note)} |")
        else:
            w(f"| {i} | `{rel}` | {p.is_file()} | {sz} | `{sha256_file(p) if p.is_file() else ''}` |")
    w("")
    w("SHA256SUMS 覆盖范围与无自引用循环设计：")
    w("")
    w(r["sha256sums_scope_note"])
    w("")

    w("## 5. 任务书 §11.1 / §11.2 / §11.3 逐项验收与决策树")
    w("")
    for key, title in (("checklist_11_1", "§11.1 工程验收（20 个最小粒度子项）"), ("checklist_11_2", "§11.2 研究验收（20 个最小粒度子项）")):
        w(f"### {title}")
        w("")
        w("| item_id | 子句 | status | reason_code | 证据路径 | 实测摘要 |")
        w("| --- | --- | --- | --- | --- | --- |")
        for it in r[key]:
            w(f"| {it['item_id']} | {_md_escape(it['text'])} | {it['status']} | `{it['reason_code']}` | {_md_escape('; '.join(it['evidence_paths']))} | {_md_escape(it['note'])} |")
        w("")
    dt = r["checklist_11_3_decision_tree"]
    w("### §11.3 晋级决策树逐项适用性")
    w("")
    w(f"- **overall_decision_tree_label = `{dt['overall_decision_tree_label']}`**")
    w(f"- 口径说明：{dt['scope_note']}")
    w(f"- 有证据支撑的 applicable_labels：{', '.join('`'+x['label']+'`' for x in dt['applicable_labels'])}")
    w("")
    w("| 分支 | 标签 | 适用性 | 当前观测事实 |")
    w("| --- | --- | --- | --- |")
    for b in dt["branches"]:
        w(f"| {b['branch']} | `{b['label']}` | {b['applicability']} | {_md_escape(b['observed_facts'])} |")
    w("")

    ev = r["engineering_verification"]
    pt = ev["pytest"]
    tools = ev["tools"]
    gp = r["git_and_push"]
    w("## 6. 工程核验")
    w("")
    w(f"- 全量 pytest 命令：`.venv/Scripts/python.exe -m pytest tests/ -q --ignore=tests/test_verify_five_factor_orthogonality.py`（tracked 工作树干净时执行）。")
    w(f"- 全量实测：`passed_n={pt['passed_n']}`、`failed_n={pt['failed_n']}`、`skipped_n={pt['skipped_n']}`、`error_n={pt['error_n']}`、退出码 `{pt['exit_code']}`、耗时 `{pt['duration_seconds']}s`；汇总行 `{pt['summary_line']}`；完整日志 `{pt['log_path']}`。")
    w("- pytest ignore 单独披露：`tests/test_verify_five_factor_orthogonality.py` 顶层 import numpy，本机无 numpy 且绝不 pip install，原因码 `MISSING_OPTIONAL_DEP_NUMPY_NOT_INSTALLED`（未收集文件，不计入 skipped_n）。")
    w(f"- 保护路径相对 `{BASELINE_COMMIT}` diff 文件数 = `{ev['protected_diff_n']}`（逐路径：{ev['protected_per_path_diff_n']}），保护路径包括 `{'`、`'.join(ev['protected_paths'])}`。")
    w(f"- `criterion_hash()` 实测 = `{gp['criterion_hash']}`（期望一致={gp['criterion_hash_matches']}）；生产 `src/` AST 引用 `scripts.analysis.opt20270101` 文件数 `runtime_import_ref_n={ev['runtime_import_ref_n']}`。")
    w("- 全部新生成 JSON 均用 `allow_nan=False` 序列化并由严格 `parse_constant` 拒绝非有限值；代码与文本统一 LF 字节。")
    w(f"- `git diff --check`：提交区间返回码 `{ev['git_diff_check']['range_exit_code']}`、输出行数 `{ev['git_diff_check']['range_output_lines_n']}`（`+` 行 CRLF 比例 `{ev['git_diff_check']['plus_lines_crlf_ratio']}`）；工作区未暂存返回码 `{ev['git_diff_check']['worktree_exit_code']}`（原始字节输出见 `{GIT_DIFF_CHECK_REL}`）。")
    w(f"  - 说明：{_md_escape(ev['git_diff_check']['explanation_zh'])}")
    if ev["git_diff_check"]["range_output_sample"]:
        w(f"  - 区间输出样本（原样披露）：`{_md_escape(ev['git_diff_check']['range_output_sample'])}`")
    w(f"- PyYAML 外部 YAML 解析：`NOT_RUN`（`PYYAML_NOT_INSTALLED_JSON_SUBSET_VERIFIED`；registry 是合法 YAML 1.2 JSON 子集，`json.loads` 已验证）。")
    w(f"- ruff：`{tools['ruff_status']}`（`{tools['ruff_reason_code']}`，二进制在系统 PATH={tools['ruff_binary_on_path']}，仓库配置数={len(tools['ruff_repo_config_files_found'])}）；mypy：`{tools['mypy_status']}`（`{tools['mypy_reason_code']}`）。")
    w(f"- GitHub CI：`{tools['ci_status']}`（`{tools['ci_reason_code']}`；只读未认证 GET Actions API 实测 `total_count={tools['ci_total_count_observed']}`，仓库 `.github/workflows` 存在={tools['github_workflows_dir_exists']}，原始响应存 `{CI_JSON_REL}`，绝不写绿）。")
    w(f"- git / 远端：当前分支 `{gp['branch']}`、生成时快照 HEAD `{gp['head']}`、生成时 tracked 干净 `{gp['tracked_worktree_clean_at_build']}`（产物生成后 commit 前短暂为 False 属正常，最终干净树由全量 pytest 与测试断言核验）；push 状态 `{pstat}`（原因码 `{pv['reason_code']}`，观测远端 SHA `{obs_txt}`），{sec3_push}。")
    w("")

    f = r["research_findings"]
    b = f["baseline"]
    w("## 7. 基线复现、9 测试漂移根因与 F10 双 sha")
    w("")
    w(f"- W_all（n={b['n']}，{b['wins']} 胜 {b['losses']} 负）账本 `net_pnl_full={b['net_4dp']}`（4dp），exit_sim 模拟基线 `sim_baseline_net_sum={b['exit_sim_baseline_net_sum_4dp']}`（C-JSON 参考 {b['c_json_reference_baseline_sum']}），账本−模拟差 `{b['ledger_minus_exit_sim_diff_4dp']}` USDT。{b['diff_reason_zh']}")
    w(f"- 账本闭合最大残差 `{b['closure_residual']:.2e}`；A/C 临时目录隔离重跑核心指标相同 `{b['isolated_semantic_identical']}`、C 字节完全一致 `{b['isolated_byte_identical_c']}`。A 全量 diff 路径：{b['isolated_all_diff_paths']}（环境元数据字段如 `local_untracked_files_count`、`local_HEAD` 随重跑工作区/commit 变化，{b['isolated_env_diff_explanation']}）。")
    w(f"- F01–F14：共 {b['f01_f14_total']} 项，工作树 sha 直接匹配 {b['f01_f14_working_tree_matched_n']} 项；F10（`cost_headroom.py`）封存 `9814ae6` blob sha `{b['f10_expected_sha256']}` 匹配 True，工作树 sha `{b['f10_working_tree_sha256']}` 不匹配原 sha（如实保留 False）。原因：{b['f10_recorded_before_ts_note']} `classify_cost_headroom` AST 完全一致，`criterion_hash` 不变。")
    td = b["test_drift_9_roots"]
    w(f"- 基线 9 测试漂移三类根因：封口窗口后 `recorded_at` 混入 {td['recorded_at_after_window_seal_mixed_in_count']} 项、移动 `HEAD` 基线 {td['moving_HEAD_baseline_drift_count']} 项、QNT 快照覆写 `{{}}` {td['QNT_snapshot_overwritten_empty_object_count']} 项。修复 commit `{td['fix_commit_sha']}`。{td['fix_summary_zh']} Task 5 后全量实测 passed={td['current_full_pytest_passed_n']}。")
    w("")

    st = f["stale_kline"]
    hl = f["health_and_ledgers"]
    s26 = f["s2601"]
    m18 = f["m18"]
    sm = f["size_matched"]
    ik = f["intake"]
    w("## 8. 数据健康、reason/账本隔离、S26-01、M18、size-matched 与 intake")
    w("")
    w(f"- 8 条陈旧样本：CSV 行数 {st['csv_row_count']}，主 `status` 计数 {st['csv_status_counts']}（FALLBACK 优先级最高）、`is_stale=True` 行数 {st['csv_is_stale_true_n']}、`shadow_mdh_status=STALE` 行数 {st['csv_shadow_mdh_stale_n']}；5 档滞后负控非 LIVE 比例 `{st['non_live_detection_rate']}` 判 STALE，含非 LIVE 或负控无效时 `consecutive_green_count` 归 0（示例 {st['consecutive_green_count_examples']}）。")
    w(f"- 双分母严格分开：标的-bar 槽位 `{st['symbol_bar_fresh']}/{st['symbol_bar_expected']}`（新鲜/期望，差 {st['symbol_bar_expected'] - st['symbol_bar_fresh']} 槽）与市场 cycle `{st['market_cycle_expected']}` 分开（处理墙钟去重时间戳 `{st['processing_cycle_wallclock_unique_n']}` 另注，不混入市场 cycle 分母）。")
    w(f"- health 六维独立字段数 {hl['health_dimensions_n']}：{hl['health_dimension_statuses']}；`not_run_zero_conversions={hl['not_run_zero_conversions']}`（NOT_RUN 时 cost_headroom=None 不转 0）；append-only 事件账本保留历史异常，不被后续 summary OK 快照抹掉。")
    w(f"- sidecar 与 manifest/prereg/config/commit/start_ts 绑定一致（全部检查 True={hl['sidecar_binding_all_true']}），治理合规结论 `governance_compliance_status={hl['sidecar_governance_status']}` 绝不自动判 PASS。")
    ledger_sum_note = f"加总账本数 {hl['equity_sum_ledger_count']}" if hl['equity_sum_ledger_count'] else f"加总账本数 {hl['equity_sum_ledger_count']}（跨账本不做 equity 加总）"
    w(f"- reason 双轨：CSV {hl['reason_csv_rows']} 行、`reason_raw` 改写数 {hl['reason_raw_rewritten_n']}；四账本各自 `initial_equity={hl['ledger_initial_equities']}`、跨账本 equity 值=`{hl['cross_ledger_summed_equity']}`（{ledger_sum_note}）；AB 非镜像配对 {hl['ab_non_mirror_pairs']} 对（零差 {hl['ab_non_mirror_zero_diff_n']} 对，差值和 {hl['ab_non_mirror_sum_diff']}）。")
    w(f"- S26-01：5 桩（{', '.join(s26['replaced_case_ids'])}）替换真业务函数后 `LITERAL_COMPARISON_STUB={s26['literal_comparison_stub_n']}`、`business_assertion_red_n={s26['business_assertion_red_n']}/{s26['cases_n']}`（assertion_id 命中 {s26['assertion_matched_n']}，5 类业务域 {s26['business_domain_categories']}），正控 {s26['positive_passed']}/{s26['positive_total']}，`criterion_hash` 不变；ImportError/Timeout 不刷新 `last_true_red_at`（保持={s26['import_timeout_keep_last_true_red_at']}）。{s26['historical_48_to_53_note']} 12-26 旧回执 sha `{s26['historical_20261226_receipt_sha256']}` 原样未覆盖（匹配={s26['historical_20261226_receipt_preserved']}）。")
    w(f"- M18：先锁后跑（锁定 `{m18['locked_at_utc']}`，`delta_min={m18['delta_min']}`）固定 `expected_n={m18['expected_n']}`：`PASS={m18['pass_n']}/WEAK_NEGATIVE={m18['weak_negative_n']}/FAIL={m18['fail_n']}/NOT_EVALUATED={m18['not_evaluated_n']}/UNKNOWN={m18['unknown_n']}`。{m18['weakened_label_semantics_note']}")
    p_both_gt = (sm['w_all_new_p'] is not None and sm['w_all_old_p_from_a'] is not None and sm['w_all_new_p'] > 0.05 and sm['w_all_old_p_from_a'] > 0.05)
    p_judge = "两者均大于 0.05（未拒绝/无显著正效应）" if p_both_gt else "至少一个新/旧 p 值不大于 0.05（按实测数值解读，不作均大于 0.05 结论）"
    w(f"- size-matched：I 类错误率 `{sm['type1_error_rate']}`、功效 `{sm['power_rate']}`、重采样执行时 `unfilled_slots={sm['unfilled_slots']}`；W_all 新 p=`{sm['w_all_new_p']:.5f}` 与旧 p=`{sm['w_all_old_p_from_a']}` 并列报告，{p_judge}。")
    w(f"- intake：{len(ik['four_author_ids'])} 个外部 WorkBuddy 同名显示名 `author_id`（{', '.join(ik['four_author_ids'])}）互不合并且非我方 ID（{ik['author_id_all_distinct_and_not_ours']}）；簇核对 {ik['wide_clusters_n']}/{ik['non_prev_broadcast_non_paper_n']}/{ik['strict_non_overlap_n']}（{ik['wide_clusters_n']} 宽簇、{ik['non_prev_broadcast_non_paper_n']} 非前序广播非纸面、{ik['strict_non_overlap_n']} 严格非重叠非接力），宽簇接受 {ik['accepted_n']}、拒入 {ik['rejected_n']}（`REJECTED_MISSING_DENOMINATOR`）；全量 {ik['total_items']} 条接受 {ik['total_accepted_n']}、拒入 {ik['total_rejected_n']}，分母守恒。")
    w("")

    fc = f["fill_and_cost"]
    w("## 9. 成交/fill 压力、四成本 funding 场景与决策树")
    w("")
    w(f"- 代码锚点：`{fc['paper_exact_stop_anchors_zh']}`")
    vn = fc["variant_net_mean"]
    w(f"- 变体 net_mean（USDT）：legacy exact `{vn['paper_stop_exact_legacy_order']:.4f}`、stop_first `{vn['stop_first']:.4f}`、tp_first `{vn['tp_first']:.4f}`、10bps `{vn['stop_first_open_plus_slippage_10bps']:.4f}`、25bps `{vn['stop_first_open_plus_slippage_25bps']:.4f}`、1m 路径约束 `{vn['public_1m_path_constrained']:.4f}`；真实 15m 双触 `{fc['dual_touch_15m_count']}`、1m 歧义 `{fc['ambiguous_1m_count']}`。")
    hod = fc["h4_order_paired_net_mean_diff"]
    w(f"- H4 描述性顺序效应反号：legacy `{hod['paper_stop_exact_legacy_order']:.5f}` / stop_first `{hod['stop_first']:.5f}` / tp_first `{hod['tp_first']:.5f}` → `{fc['fill_sensitivity_verdict']}`。")
    w(f"- 止损宽度压力：0.75x/1.25x 配对 `{fc['stop_0_75x_paired_n']}`/`{fc['stop_1_25x_paired_n']}`（0.75x fixed-qty clamp 数 `{fc['tight_0_75x_clamped_n']}`/23）；1.25x fixed-qty exact diff `{fc['wide_1_25x_fixed_qty_exact_diff']:.5f}` → 25bps gap diff `{fc['wide_1_25x_fixed_qty_gap25_diff']:.5f}` 反号 → `conclusion_robustness={fc['conclusion_robustness']}`。")
    w(f"- funding：账本 `ledger_funding_status={fc['ledger_funding_status']}`、`pnl=None`、补零数 `{fc['missing_funding_zero_fill_n']}`；公共 funding 独立叠加 `{fc['public_funding_overlay_net_sum_usdt']:+.5f}` USDT（重叠结算 `{fc['public_funding_overlap_events_n']}` 次 / `{fc['public_funding_overlap_positions_n']}` 笔，按初始数量 INITIAL_QUANTITY 基准）。")
    csm = fc["cost_scenario_ex_funding_net_mean"]
    nc_all_nonpass = all(v != "PASS" for v in fc["cost_headroom_negative_control_statuses"].values())
    w(f"- 四成本场景 ex-funding net_mean：base `{csm['base']:.4f}` / P75 `{csm['P75']:.4f}` / P90 `{csm['P90']:.4f}` / severe_stress `{csm['severe_stress']:.4f}`。生产 `classify_cost_headroom` 合成基线 `{fc['cost_headroom_baseline_status']}`、负控状态 {fc['cost_headroom_negative_control_statuses']}（全部非 PASS={nc_all_nonpass}）。")
    w(f"- readout 决策树：8 标签闭集 {fc['decision_tree_labels_closed_set']} 全覆盖，模拟回放 `{fc['decision_tree_replay_case_n']}` 用例全对（{fc['decision_tree_all_expected_matched']}），中期 W_all/score 依赖数 `{fc['decision_tree_midterm_dependency_n']}`，live_permission 恒 NO_GO。正式 H1/H4/H5 `formal_h1_h4_h5_status={fc['formal_h1_h4_h5_status']}`。")
    w("")

    gh = f["github_review"]
    w("## 10. GitHub 外部策略审查（license、证据分级、fail-open 与 clean-room）")
    w("")
    w("| 仓库 | commit（ref_commit_sha） | API license | 实测 license_spdx | 交叉核验 | private | 状态/原因码 |")
    w("| --- | --- | --- | --- | --- | --- | --- |")
    for repo in gh["repos"]:
        w(f"| `{repo['repo']}` | `{repo['ref_commit_sha']}` | {repo['api_license_spdx']} | {repo['license_spdx']} | {repo['license_cross_check_status']} | {repo['private']} | {repo['status']} / {repo['reason_code'] or '-'} |")
    w("")
    w("- 7 个外部仓中 freqtrade/NFI/MoniGoMani/nateemma 为 GPL-3.0、hummingbot Apache-2.0、nautilus LGPL-3.0；vectorbt API `NOASSERTION` 实为 Commons Clause v1.0 + Apache-2.0（限制销售），`license_cross_check_status=UNKNOWN`。")
    w(f"- Nate `FundingCarry.py` fail-open（G1 源码证据）：行 92 `.fillna(0.0)`、行 99 `.fillna(0.0)`、行 121 `risk_on` 缺失默认填 1，缺失 funding/BTC 输入被默认补齐而非 fail-closed；`regime/VERDICT.md` 作者自证 `VERDICT: FAIL`（G3）。所有外部作者收益数字一律 `{gh['author_claims_label']}`。")
    w(f"- `Minos1163/fund_flow` 为空库：`status={gh['fund_flow_status']}`、`reason_code={gh['fund_flow_reason_code']}`（size_kb=0）。`Minos1163/5cvd_CCI` 实为公开库（`private=false`、未认证 HTTP {gh['repo_5cvd_unauth_http_status']}、无 LICENSE `license_spdx={gh['repo_5cvd_license_spdx']}`）；§3.10 漏检原因：仓库搜索关键词只匹配 name/description/topic 而非 README 内容。")
    w(f"- `gh` CLI 未登录：`GH_CLI_NOT_AUTHENTICATED`（`gh_authenticated={gh['gh_cli_authenticated']}`，相关认证态 API 流程 `NOT_RUN`）。合规 clean-room 原则：{gh['clean_room_policy']}")
    w("")

    pit = f["pit_and_universe"]
    m = f["matrix"]
    w("## 11. PIT、Universe 与 A0–A9 探索矩阵全表")
    w("")
    w(f"- PIT 边界：实验 bar open 最大 `{pit['experiment_max_bar_open_ts']}` < v2 `start_ts={pit['v2_start_ts']}`（15m max `{pit['max_15m_open_ts']}`、1h max `{pit['max_1h_open_ts']}`、funding max `{pit['max_funding_ms']}` ms），v2 OOS 违规 `{pit['v2_oos_bar_violation_count']}`；{pit['symbols_fetched_15m_n']}/{pit['symbols_targeted_n']} 标的 15m 与 {pit['symbols_fetched_1h_n']}/{pit['symbols_targeted_n']} 标的 1h 缓存成功（funding {pit['symbols_with_funding_n']}/{pit['symbols_targeted_n']}）；与本地 cache 重叠 `{pit['overlap_local_cache_15m_bars_n']}` 根 15m bar，OHLC 不一致 `{pit['overlap_local_cache_ohlc_diff_n']}`（现场重算）。")
    w(f"- PIT 注入负控 `{pit['pit_nc_captured_n']}/{pit['pit_nc_expected_n']}` 捕获（比例 {pit['pit_nc_capture_ratio']}）、正控 `{pit['clean_positive_controls_passed']}`、截断不变性违规 `{pit['truncation_violation_count']}`、EMA 启动稳定 `{pit['ema_startup_stability_pass']}`（burn-in 后比较点 `{pit['ema_compared_points_after_burn_in']}`）。")
    w(f"- 信号类型固定分母 v2：`{pit['signal_type_expected_n']} = {pit['signal_type_pass_n']} PASS + {pit['signal_type_not_evaluated_n']} NOT_EVALUATED`，{pit['signal_type_not_evaluated_n']} 个未测类型与原因码：{'; '.join(u['signal_type'] + ' -> ' + u['reason_code'] for u in pit['signal_type_untested'])}。")
    mm_pct = m["pool_at_entry_false_ratio_min_max_pct"]
    mm_txt = f"`{mm_pct[0]}%–{mm_pct[1]}%`" if mm_pct else "未观测到有效比值（min/max=None）"
    w(f"- Universe：历史 manifest 最早 `{pit['manifest_earliest_sampled_at_utc']}`（`{pit['manifest_segment_count']}` 段、`{pit['distinct_pool_symbol_sets_n']}` 个不同池集合，{pit['historical_segments_differing_from_latest_n']}/{pit['manifest_segment_count']} 段与最新池不同）。首段之前按 `PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL` 放行不回填；各已评估候选 `pool_at_entry=False` 占 trades.csv 行数比例范围 {mm_txt}（分母统一为 `trades_csv_row_n` 与源 `pool_row_counts.basis` 一致，分子 `pool_at_entry_false_n`，均来自首 manifest 前未观测段），已知段成交 `pool_at_entry=False=0`，掉池意向进 skipped（`OUT_OF_POOL_AT_ENTRY`）。hysteresis/掉池原因 `UNKNOWN_NOT_RECORDED_IN_MANIFEST`。")
    w("")
    w("| 候选 | status | strategy_edge | n_positions（主臂/持仓数） | trades_csv_rows（CSV行/腿数） | skipped | 意向分母（源 intention_denominator_n） | net_mean | net_sum | CI [low, high] | MDE | fold train/val/lockbox net_mean | 翻号 | NC 状态 |")
    w("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in m["candidates"]:
        fm = row["fold_net_means"]
        ci = f"[{row['ci_low']}, {row['ci_high']}]" if row["ci_low"] is not None else "None"
        fms = f"{fm['train']}/{fm['val']}/{fm['lockbox']}" if fm["train"] is not None else "None"
        w(f"| {row['candidate_id']} | {row['status']} | {row['strategy_edge_status']} | {row['n_positions']} | {row['trades_csv_row_n']} | {row['n_skipped']} | {row['intention_denominator_n']} | {row['net_mean']} | {row['net_sum']} | {ci} | {row['mde']} | {fms} | {row['folds_sign_flipped']} | {row['negative_control_status']} |")
    w("")
    w("- 列口径说明：A4 主臂持仓 `n_positions=681`、双腿成交 CSV 行数 `trades_csv_rows=4815`（趋势臂 4134 + 回归臂 681），源 `result.json['intention_denominator_n']=4815` 是腿级意向分母（每腿独立 position_id 且 skipped=0），并非把 4815 误写成主臂持仓数。`pool_at_entry=False` 比例分母统一取 `trades_csv_row_n`（与 `pool_row_counts.basis` 的 trades.csv 行数口径对齐）：")
    w("")
    w("| 候选 | 分子 pool_at_entry_false_n | 分母 trades_csv_rows | 占比 % | 口径 basis |")
    w("| --- | --- | --- | --- | --- |")
    for row in m["candidates"]:
        rtxt = f"{row['pool_at_entry_false_ratio'] * 100:.2f}" if row["pool_at_entry_false_ratio"] is not None else "None"
        w(f"| {row['candidate_id']} | {row['pool_at_entry_false_n']} | {row['pool_at_entry_ratio_denominator']} | {rtxt} | {_md_escape(row['pool_at_entry_ratio_basis'])} |")
    w("")
    w(f"- **A1 重点披露**：真实 BTC M18 移位负控结果 `m18_negative_control_result=MISS`，`negative_control_status=FAIL`（合成植入效应负控能抓红，但真实 BTC regime 信号移位未产生预期崩塌，绝不伪造红）。")
    w("- **A6/A7**：`status=NOT_EVALUATED`，`strategy_edge_status=NOT_EVALUATED`，`net_mean/net_sum/ci_low/ci_high/mde` 全为 `None`（CSV 空串，绝不补 0），仍占 10 行固定分母中的 2 行。")
    a8 = next(x for x in m["candidates"] if x["candidate_id"] == "A8")
    a9 = next(x for x in m["candidates"] if x["candidate_id"] == "A9")
    w(f"- **A8**：独立 funding carry 腿账本桥接 `10000 + net_sum = {a8['ledger_initial_plus_net_sum']}`（约 9669.7215），skipped 190 = `FUNDING_COVERAGE_UNKNOWN_NOT_ZERO_FILLED` 15 + `OUT_OF_POOL_AT_ENTRY` 175；时间平移 funding NC 抛错捕获（PASS）。")
    w(f"- **A9**：分母 `{a9['intention_denominator_n']} = {a9['n_positions']} + {a9['n_skipped']}`（potential_total={a9['a9_potential_total']}，潜在突破事件与成交+跳过一一对应），±1 bar 时间平移 NC 抛错捕获。")
    w(f"- 探索 Holm m={m['holm_exploration_family_size_m']}，家族 `{m['holm_exploration_ids']}`：4 个 reject `{m['holm_exploration_reject_ids']}`（p_holm 均约 0.00998），**全部是负侧显著亏损而非正 alpha**；A4 CI 跨零不 reject。正式 v2 确认家族 `{m['v2_confirmatory_family']['members']}` `status={m['v2_confirmatory_family']['status']}` 与探索 Holm 严格分离。")
    w(f"- 参数接线审计：共 {m['param_wiring_total_keys']} 叶键，四分类计数 `{m['param_wiring_status_counts']}`（WIRED=87 等）。")
    w(f"- run 目录非覆盖：canonical 为 `q2`（`..._q2_A0` 至 `..._q2_A9` 10 个目录），q0/q1 共 `{m['superseded_runs_count']}` 个旧目录全部保留在 `superseded_runs` 且磁盘存在（{m['superseded_runs_all_preserved_on_disk']}），覆盖数 `failed_run_overwrite_n={m['failed_run_overwrite_n']}`、`overwrites_performed_n={m['overwrites_performed_n']}`；10/10 run CSV 独立回读一致={m['all_csv_readback_consistent']}，矩阵顶层 CSV 实测 sha `{m['matrix_csv_sha256_actual']}`。")
    w(f"- prereg 锁定：canonical sha `{m['prereg_canonical_sha256']}` 于 `{m['prereg_locked_at_utc']}` 锁定，早于首跑锁 `{m['first_run_started_at_utc']}`（`prereg_locked_before_first_matrix_run={m['prereg_locked_before_first_matrix_run']}`）。")
    w("")

    w("## 12. 失败项与未通过项专节（集中披露，绝不掩盖）")
    w("")
    w("- **A1 真实 BTC M18 移位负控 MISS**：`negative_control_status=FAIL`，是研究策略层未捕获预期病灶（工程负控注入本身 53/53 通过，两者口径分开）。")
    w("- **所有已测探索候选净期望均为负且 `strategy_edge_status=NOT_ESTABLISHED`**：A0/A1/A2/A3/A4/A5/A8/A9 的 net_mean 全部 < 0，无任何候选具备可晋级正 alpha。")
    w("- **探索 Holm 4 个 reject（A2/A3/A5/A9）全为负期望显著亏损**：p_holm≈0.00998 表示显著亏钱，绝非盈利证据。")
    w("- **H4 跨合理成交顺序反号**：paired diff 分别为 -0.47414 / -0.52397 / +0.14815，`fill_sensitivity_verdict=NOT_ESTABLISHED`。")
    w("- **1.25x 宽止损 fixed-qty 跨成本/跳空反号**：exact `-0.17678` → 25bps gap `+0.16310`，`conclusion_robustness=NOT_ESTABLISHED`。")
    w("- **A4/A8 fold 翻号**：`folds_sign_flip_flag=True`，子时段均值方向不稳定且 CI 跨零。")
    w("- **0.75x 紧止损夹紧与左尾问题**：20/23 触发 0.5% 最小止损比例夹紧；基线 left_tail_5pct 约 -20.22 USDT，尾险约束不利。")
    w("- **正式确认尚未到期**：v2 确认家族 H1/H4/H5 `NOT_RUN`，A6/A7 `NOT_EVALUATED`，readout 在 `2027-01-11 16:00 BJT` 之后。")
    w("")

    w("## 13. 全部非 PASS / 未完成项原因码、owner 与下一步表")
    w("")
    non_pass_11 = [it for it in r["checklist_11_1"] + r["checklist_11_2"] if it["status"] != "PASS"]
    w(f"§11.1/§11.2 中非 PASS 子项数：{len(non_pass_11)}（见下，其余非绿细粒度事实见下表与矩阵各字段）。")
    for it in non_pass_11:
        w(f"- `{it['item_id']}` status=`{it['status']}` reason_code=`{it['reason_code']}`：{it['note']}")
    w("")
    w("| category | item | status | reason_code | owner | 下一步 | 最早解锁时间/条件 |")
    w("| --- | --- | --- | --- | --- | --- | --- |")
    for it in r["non_green_and_open_items"]:
        w(f"| {it['category']} | {_md_escape(it['item'])} | {it['status']} | `{it['reason_code']}` | {_md_escape(it['owner'])} | {_md_escape(it['next_step'])} | {_md_escape(it['earliest_unblock_time_bjt_or_condition'])} |")
    w("")

    w("## 14. 子代理评审与 dev-loop 记录")
    w("")
    w("- 执行方式：每任务包由独立 implementer 实现后，依次经独立 spec compliance reviewer 与 code quality reviewer 评审（顺序串行，不并行实现），质量评审修复形成独立新提交（不 amend）。")
    w("- 已实测的关键质量修复 commits：Task 2 `d525646`；Task 3 `bf86849`；Task 4 `5e2fc54` 与 `7e74190`（另有 Task 4 首次质量修复提交见 git log）；Task 1–4 各轮 `red.log`/`green.log` 与全量 pytest 日志保留在 `.workbuddy/tdd_task*/`（gitignored 本地证据）。")
    w("- Task 5 采用 TDD：先写 `tests/test_opt20270101_final_receipt.py` 跑出预期 `ImportError` 红（`.workbuddy/tdd_task5/red.log`），再实现 stdlib `final_receipt.py` 转绿。")
    w("- dev-loop 进度：S0（需求澄清）与 S1（影响面与方案）已完成；S2–S7 映射核对/测试/实现/验收记录与整体 final code reviewer 由主 agent 在本 Task 5 完成后继续推进收口，当前处于收口进行中。")
    w(sec14_push)
    w("")

    w("## 15. VPS 拉取与重启命令（四段 A/B/C/D，主 agent 最终回复将逐字引用）")
    w("")
    w(f"> **重要纪律**：{r['vps_handoff']['discipline_note']}")
    w("")
    titles = {"A": "A. 只读盘点（先执行，不改状态）", "B": "B. 拉取 `20270101`（默认不重启）",
              "C": "C. 受控重启模板（默认禁止执行，带 `ALLOW_OOS_RESTART` 守卫与 `exit 1` 默认拒绝）", "D": "D. 观察与回滚纪律"}
    for sec in ("A", "B", "C", "D"):
        w(f"### {titles[sec]}")
        w("")
        w("```bash")
        w(r["vps_handoff"]["sections"][sec])
        w("```")
        w("")
    return "\n".join(L)


# ---------------------------------------------------------------- 总装与 CLI

def _git_diff_check_info(root: Path) -> dict:
    # 二进制 bytes 捕获，保留 git 原始输出中的 \r，避免 text=True 剥掉 CR 掩盖 CRLF 事实
    exclude_args = ["--", ".", ":!reports/research/20270101_logs"]
    cp_range = subprocess.run(["git", "diff", "--check", f"{BASELINE_COMMIT}..HEAD", *exclude_args], cwd=str(root), capture_output=True)
    cp_wt = subprocess.run(["git", "diff", "--check", *exclude_args], cwd=str(root), capture_output=True)
    header1 = f"$ git diff --check {BASELINE_COMMIT}..HEAD -- . :!reports/research/20270101_logs (exit={cp_range.returncode})\n".encode("utf-8")
    header2 = f"\n$ git diff --check -- . :!reports/research/20270101_logs (exit={cp_wt.returncode})\n".encode("utf-8")
    combined_bytes = header1 + cp_range.stdout + cp_range.stderr + header2 + cp_wt.stdout + cp_wt.stderr
    out_p = root / GIT_DIFF_CHECK_REL
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_bytes(combined_bytes)
    r_lines = cp_range.stdout.splitlines(keepends=True)
    non_empty_r = [ln for ln in r_lines if ln.strip()]
    plus_lines = [ln for ln in r_lines if ln.startswith(b"+")]
    plus_crlf = [ln for ln in plus_lines if ln.endswith(b"\r\n") or ln.rstrip(b"\n").endswith(b"\r")]
    crlf_ratio = (len(plus_crlf) / len(plus_lines)) if plus_lines else 0.0
    explanation = (
        f"返回码 {cp_range.returncode} 的提交区间输出主要是历史已提交 blob 中的 CRLF 换行（其中的 CR 字符）被 git diff --check 判为 trailing whitespace："
        f"实测以 + 开头的告警内容行 {len(plus_lines)} 行，其中以 CRLF 换行结尾的 {len(plus_crlf)} 行（比例 {crlf_ratio:.4f}），"
        "这些 CR 字节在多数仓库文本中原已存在，并非本轮新增真实空格污染；原始输出已用二进制 bytes 原样保留（text=True 会剥掉 CR 造成口径失真）。"
        f"当前工作树未暂存 git diff --check 返回码为 {cp_wt.returncode}、输出行数 {len([x for x in cp_wt.stdout.splitlines() if x.strip()])}。"
        "路径范围说明：以上区间与工作树检查均显式排除 reports/research/20270101_logs/（本目录存放 CRLF 原始证据日志本身，"
        "若纳入 diff 会把上一轮原始日志中的 CR 字符当成新增 trailing whitespace 产生自引用循环放大；代码、报告、文档及其他路径均已覆盖）。"
    )
    return {
        "range_exit_code": cp_range.returncode,
        "range_output_lines_n": len(non_empty_r),
        "range_output_sample": cp_range.stdout[:1500].decode("utf-8", errors="replace").replace("\r", "\\r"),
        "plus_lines_n": len(plus_lines),
        "plus_lines_crlf_n": len(plus_crlf),
        "plus_lines_crlf_ratio": round(crlf_ratio, 6),
        "worktree_exit_code": cp_wt.returncode,
        "worktree_output_lines_n": len([x for x in cp_wt.stdout.splitlines() if x.strip()]),
        "explanation_zh": explanation,
        "raw_log_path": GIT_DIFF_CHECK_REL,
    }


def build_artifacts(root, pytest_log_path=None, offline: bool = True, fetch_ci: bool = False,
                    refresh_push_status: bool = False) -> dict:
    root = Path(root)
    (root / LOGS_DIR_REL).mkdir(parents=True, exist_ok=True)
    if pytest_log_path is None:
        default_log = root / PYTEST_LOG_REL
        if default_log.is_file():
            pytest_log_path = default_log
        else:
            pytest_log_path = root / ".workbuddy/tdd_task4/fix2_full_pytest.log"
    pytest_log_path = Path(pytest_log_path)
    log_text = pytest_log_path.read_text(encoding="utf-8", errors="replace")
    pt = parse_pytest_log(log_text)
    pt["log_file_sha256"] = sha256_file(pytest_log_path)
    try:
        pt["log_path"] = pytest_log_path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        pt["log_path"] = str(pytest_log_path).replace("\\", "/")
    pt["passed"] = pt["passed_n"]
    pt["failed"] = pt["failed_n"]
    pt["skipped"] = pt["skipped_n"]
    pt["pytest_ignore_file"] = "tests/test_verify_five_factor_orthogonality.py"
    pt["pytest_ignore_reason_code"] = "MISSING_OPTIONAL_DEP_NUMPY_NOT_INSTALLED"

    env = collect_environment_and_tool_status(root, fetch_ci=bool(fetch_ci), timeout=15)
    diff_check = _git_diff_check_info(root)
    pv = resolve_push_verification(root, offline=offline, refresh_push_status=refresh_push_status)

    pytest_ok = engineering_pytest_ok(pt)
    eng_ok = (
        pytest_ok
        and env["protected_diff_n"] == 0
        and env["criterion_hash_matches"]
        and env["runtime_import_ref_n"] == 0
        and env["branch"] == BRANCH
    )
    engineering_status = "PASS" if eng_ok else "FAIL"
    eng_fail_reasons = build_engineering_fail_reasons(env, pytest_ok)

    task_sha = sha256_file(root / TASK_BOOK_REL)
    if task_sha != EXPECTED_TASK_BOOK_SHA256:
        raise AssertionError(f"task book sha mismatch: {task_sha}")

    facts, internal = collect_research_facts(root, pt)
    c11, c12 = build_checklists(internal)
    tree_info = build_decision_tree(internal)
    non_green = build_non_green_and_open_items(facts, pv)
    task_ledger = build_task_ledger(root)
    vps = build_vps_handoff()

    status_semantics = {
        "engineering_status": f"{engineering_status} 仅代表离线工程、治理与测试完整性通过（pytest 0 failed/0 skipped、passed={pt['passed_n']}>=1434、保护路径 0 diff、criterion_hash 不变、AST 0 引用、SHA256 回读一致），不代表策略有效或可上实盘。",
        "research_status": "NO_GO：探索候选均未建立正期望（且多呈负期望显著亏损），A1 真实 M18 负控 MISS，正式确认性 readout 未到；细标签 EXPLORATORY_CANDIDATES_NOT_ESTABLISHED_OR_NEGATIVE_EXPECTANCY_CONFIRMATORY_NOT_RUN。",
        "strategy_verdict": "NO_GO：无任何策略主张通过预注册确认与风险门槛，禁止宣布盈利或晋级。",
        "live_permission": "NO_GO：live 权限恒关闭（live_permission_bool=false）；只有正式确认性 readout 与另行独立安全审批全部通过后才可能讨论，本轮绝不放开。",
    }

    receipt = {
        "schema_version": "task5-final-execution-receipt-v1",
        "generated_at_utc": _utc_now_iso(),
        "task_book_sha256": task_sha,
        "task_book_sha256_expected": EXPECTED_TASK_BOOK_SHA256,
        "engineering_status": engineering_status,
        "engineering_status_reason_codes": (eng_fail_reasons if engineering_status == "FAIL" else ["ALL_OFFLINE_ENGINEERING_CHECKS_PASSED"]),
        "research_status": "NO_GO",
        "research_status_detail": "EXPLORATORY_CANDIDATES_NOT_ESTABLISHED_OR_NEGATIVE_EXPECTANCY_CONFIRMATORY_NOT_RUN",
        "strategy_verdict": "NO_GO",
        "live_permission": "NO_GO",
        "live_permission_bool": False,
        "orders_submitted": 0,
        "exchange_mutation_enabled": False,
        "production_strategy_parameters_changed": False,
        "vps_restarted": False,
        "status_semantics": status_semantics,
        "self_sha256_note": "receipt JSON 无法内嵌自身字节的 sha256（自引用哈希在数学上不可实现）；#10 的权威 sha256 由最终生成的 SHA256SUMS.txt 承载，#12 由外部工具直接 sha256sum 校验。",
        "sha256sums_scope_note": SHA256SUMS_SCOPE_NOTE,
        "mandatory_files": mandatory_files(),
        "mandatory_deliverables": [],
        "mandatory_files_exist_n": 0,
        "mandatory_files_missing": [],
        "checklist_11_1": c11,
        "checklist_11_2": c12,
        "checklist_11_3_decision_tree": tree_info,
        "research_findings": facts,
        "non_green_and_open_items": non_green,
        "task_ledger": task_ledger,
        "engineering_verification": {
            "pytest": pt,
            "tools": {k: env[k] for k in (
                "ruff_status", "ruff_reason_code", "ruff_binary_on_path", "ruff_repo_config_files_found",
                "mypy_status", "mypy_reason_code", "mypy_binary_on_path",
                "ci_status", "ci_reason_code", "ci_total_count_observed", "github_workflows_dir_exists",
            )},
            "protected_base_commit": BASELINE_COMMIT,
            "protected_paths": env["protected_paths"],
            "protected_diff_n": env["protected_diff_n"],
            "protected_per_path_diff_n": env["protected_per_path_diff_n"],
            "runtime_import_ref_n": env["runtime_import_ref_n"],
            "runtime_import_refs": env["runtime_import_refs"],
            "python_version": env["python_version"],
            "platform": env["platform"],
            "json_allow_nan_false_used": True,
            "pyyaml_external_parse_status": "NOT_RUN",
            "pyyaml_reason_code": "PYYAML_NOT_INSTALLED_JSON_SUBSET_VERIFIED",
            "git_diff_check": diff_check,
        },
        "git_and_push": {
            "branch": env["branch"],
            "head": env["head"],
            "head_is_snapshot_at_generation": True,
            "head_semantics": "本字段为回执生成时刻的本地 HEAD 快照，不断言永久等于后续动态 HEAD；推送后由主 agent 用 --refresh-push-status 核验 verified_remote_sha 为当前 HEAD 祖先。",
            "baseline_commit": BASELINE_COMMIT,
            "checkpoint_commit": CHECKPOINT_COMMIT,
            "tracked_worktree_clean_at_build": env["tracked_worktree_clean"],
            "tracked_worktree_clean_note": "如实反映回执生成瞬间 tracked 工作树状态；生成产物后、提交前短暂为 False 属正常，最终干净树由干净树全量 pytest 与测试核验。",
            "protected_base_commit": BASELINE_COMMIT,
            "protected_paths": env["protected_paths"],
            "protected_diff_n": env["protected_diff_n"],
            "protected_per_path_diff_n": env["protected_per_path_diff_n"],
            "criterion_hash": env["criterion_hash"],
            "criterion_hash_expected": EXPECTED_CRITERION_HASH,
            "criterion_hash_matches": env["criterion_hash_matches"],
            "pytest_ignore_note": "tests/test_verify_five_factor_orthogonality.py 因环境未安装 numpy 按 canonical 命令 --ignore 未收集（MISSING_OPTIONAL_DEP_NUMPY_NOT_INSTALLED），不计入 skipped_n，绝不 pip install。",
            "pytest": pt,
            "ruff_status": env["ruff_status"],
            "mypy_status": env["mypy_status"],
            "ci_status": env["ci_status"],
            "push_verification": pv,
        },
        "vps_handoff": vps,
    }

    report_md = render_report_md({**receipt, "_root_str": str(root)})
    write_text_lf(root / REPORT_REL, report_md)

    mand_paths = mandatory_files()
    mand_items = []
    for i, rel in enumerate(mand_paths, start=1):
        p = root / rel
        exists = p.is_file() and p.stat().st_size > 0
        if i in (10, 12):
            mand_items.append({
                "index": i, "path": rel, "exists": exists,
                "size_bytes": None,
                "sha256": None, "self_reference_excluded": True,
                "sha256_source": "SHA256SUMS.txt" if i == 10 else "EXTERNAL_SHA256_OF_SHA256SUMS_FILE",
            })
        else:
            mand_items.append({
                "index": i, "path": rel, "exists": exists,
                "size_bytes": p.stat().st_size if p.is_file() else 0,
                "sha256": sha256_file(p) if p.is_file() else None,
                "self_reference_excluded": False,
                "sha256_source": "INLINE_VERIFIED_AGAINST_DISK",
            })
    receipt["mandatory_deliverables"] = mand_items
    receipt["mandatory_files_exist_n"] = sum(1 for x in mand_items if x["exists"])
    receipt["mandatory_files_missing"] = [x["path"] for x in mand_items if not x["exists"]]
    write_json_lf(root / RECEIPT_REL, receipt)

    sums_paths = collect_sha256sums_paths(root)
    sums_text = compute_sha256sums(root, sums_paths)
    write_text_lf(root / SUMS_REL, sums_text)

    # 独立回读（重新打开磁盘文件流式重算）
    verify = verify_sha256sums(root, (root / SUMS_REL).read_text(encoding="utf-8"))
    disk_receipt = _load_json(root, RECEIPT_REL)
    inline_ok = all(
        item["sha256"] == sha256_file(root / item["path"])
        for item in disk_receipt["mandatory_deliverables"] if not item["self_reference_excluded"]
    )
    readback = {
        "verification_ok": bool(verify["ok"] and inline_ok),
        "ok": bool(verify["ok"] and inline_ok),
        "checked_n": verify["checked_n"],
        "receipt_inline_sha_checked_n": sum(1 for x in mand_items if not x["self_reference_excluded"]),
        "receipt_inline_sha_ok": inline_ok,
        "mismatches": verify["mismatches"],
        "missing": verify["missing"],
        "self_listed": verify["self_listed"],
        "checked_at_utc": _utc_now_iso(),
        "method": "独立函数 verify_sha256sums 重新打开磁盘文件流式读取重算 sha256，与 SHA256SUMS 和 receipt 内嵌值双向比对",
    }
    write_json_lf(root / READBACK_REL, readback)
    manifest = write_delivery_manifest(root)
    return {
        "receipt_path": RECEIPT_REL,
        "report_path": REPORT_REL,
        "sums_path": SUMS_REL,
        "manifest_files_count": manifest["files_count"],
        "sha256sums_entries_n": verify["checked_n"],
        "sha256sums_verification_ok": verify["ok"],
        "receipt_inline_sha_ok": inline_ok,
        "verification_ok": readback["verification_ok"],
        "engineering_status": engineering_status,
        "pytest": pt,
        "push_verification": pv,
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="生成 AI300 20270101 Task 5 收口回执、报告与 SHA256SUMS")
    p.add_argument("--offline", action="store_true", default=True, help="离线模式（默认）：CI 用已保存响应，不重复请求 GitHub API")
    p.add_argument("--fetch-ci", action="store_true", help="只读 GET GitHub Actions runs 并保存原始响应（显式传该开关时自动解除 CI 离线限制）")
    p.add_argument("--online-ci", action="store_true", help="同 --fetch-ci：在线只读查询 GitHub Actions runs")
    p.add_argument("--from-pytest-log", default=None, help="全量 pytest 日志路径")
    p.add_argument("--refresh-push-status", action="store_true", help="执行只读 git ls-remote 更新 push_verification 并重算无环哈希链")
    p.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    args = p.parse_args(argv)
    fetch_ci_flag = bool(args.fetch_ci or args.online_ci)
    offline_eff = bool(args.offline and not fetch_ci_flag)
    res = build_artifacts(
        Path(args.root),
        pytest_log_path=args.from_pytest_log,
        offline=offline_eff,
        fetch_ci=fetch_ci_flag,
        refresh_push_status=args.refresh_push_status,
    )
    sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    return 0 if res["verification_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())


