"""Task 1 Phase 0/1：F01–F14 哈希盘点、A/C 隔离重跑与 W_all 基线独立复现。

安全铁律：
- 完全离线只读 ``logs/`` 与既有报告，不访问网络、不下单、不重启进程、不改任何生产/预注册文件；
- A/C 隔离重跑全部输出到 ``tempfile.TemporaryDirectory()``，显式传 ``--root``、A 传
  ``--out-json`` / ``--out-md``、C 传 ``--out``，绝不触碰封存产物；
- PnL 主口径为持仓全周期 ``net_pnl_full``；桥接账本 ``realized_pnl`` 增量时单独标明
  close-only ``net_pnl`` 与 OPEN 成本时点口径，两者分列不混加。
"""
from __future__ import annotations

import argparse
import ast
import collections
import copy
import datetime as dt
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.analysis.stat_tools import average_ranks, block_bootstrap  # noqa: E402
from src.observability.criterion_registry import criterion_hash  # noqa: E402

UTC = dt.timezone.utc
BJT = dt.timezone(dt.timedelta(hours=8))

W_ALL_LO = int(dt.datetime(2026, 12, 26, 0, 0, 0, tzinfo=BJT).timestamp())       # 1798214400
CUTOFF_TS = int(dt.datetime(2027, 1, 1, 15, 15, 0, tzinfo=BJT).timestamp())      # 1798787700
V2_START_TS = int(dt.datetime(2026, 12, 26, 16, 0, 0, tzinfo=BJT).timestamp())  # 1798272000
V2_RESTART_PROCESS_START_TS = 1798271536

DEFAULT_OUT_REL = "reports/research/20270101_baseline_reproduction.json"
SEALED_F10_COMMIT = "9814ae6f98b7397ffa23220470cb045bdf32fda0"
BASE_COMMIT_5AA9A8F = "5aa9a8fb80bee2ce5f198556411ce7f5de6802db"
EXPECTED_CRITERION_HASH = "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4"

PROTECTED_PATHS_SPEC = [
    "src/",
    "configs/",
    "scripts/run_live_dry_run.py",
    "scripts/vps_dry_run_healthcheck.py",
    "scripts/analysis/opt20261226/exit_sim.py",
    "docs/plans/ai300_oos_prereg_v2.json",
    "docs/plans/ai300_oos_prereg_v2.md",
    "reports/analysis/",
    "reports/strategy_optimization/",
]
# 报告类受保护目录内非忽略的 untracked 文件也纳入违规检查；
# configs/ 与 docs/plans/ 下存在 3 个任务前已存在的历史 untracked 文件，故未跟踪检查只针对上述报告目录
# （已跟踪文件修改/暂存/相对 BASE 差异对全部 PROTECTED_PATHS_SPEC 生效）。
PROTECTED_UNTRACKED_REPORT_DIRS = ["reports/analysis/", "reports/strategy_optimization/"]

F01_F14_EXPECTED = {
    "F01": {"path": "reports/analysis/weekly_20270101/attribution_20261226_20270101.json", "sha256": "ddb13026aba959018323b4486f00a2db34d377e8e8c2850faa1b6e46d44d73d4"},
    "F02": {"path": "reports/analysis/weekly_20270101/counterfactual_20261226_20270101.json", "sha256": "2d27d9f57e8a4068482e05d6ce78c304b85ec9eac7998b81a10639820091e2d7"},
    "F03": {"path": "reports/analysis/weekly_20270101/attribution_member_report.md", "sha256": "93dea74ddda651a7474ad005c25675fbc384948820ad7908cf904fcc0b32f6a1"},
    "F04": {"path": "reports/analysis/weekly_20270101/external_advice_20261226_20270101.json", "sha256": "3a9d5f02d3183437edcf4bfb7b7d75949a3efc1003df5f080e4a4a6ce527fe8e"},
    "F05": {"path": "reports/analysis/weekly_20270101/external_advice_20261226_20270101.md", "sha256": "77c63b51c35cfdcbf305ba2bfe6da635ac5144f8b15661c03007e3a25fd05440"},
    "F06": {"path": "reports/analysis/weekly_20270101/external_advice_member_report.md", "sha256": "421563ef696391a02280278e85976e9a04475d92de22a90c6b7aa5645b56d8c8"},
    "F07": {"path": "scripts/analysis/weekly_attribution_20270101.py", "sha256": "86b9c130b19eb54a73ca6aae66e42a75b5b01af64be4e434b4860ddcab1a7bf1"},
    "F08": {"path": "scripts/analysis/weekly_counterfactual_20270101.py", "sha256": "71d20f3cd0a15eaa18ddca2dd24c9c8a4b235a662650fecf547866f7c0284008"},
    "F09": {"path": ".workbuddy/weekly_0101/build_deliverables.py", "sha256": "4c84a51ff8434fa1b8c2864afafeac8c5a2fe70b4c54439e51ed137f5251cd80"},
    "F10": {"path": "scripts/analysis/cost_headroom.py", "sha256": "40d86e574861ed13831e30893d7d725f385252db0a4260f4dbf5d1baf25a904c"},
    "F11": {"path": "docs/plans/ai300_oos_prereg_v2.json", "sha256": "caf7f71bb9736341ef96c394137fdd6f209ef26f817cf026f67d1f5c569d7560"},
    "F12": {"path": "docs/plans/ai300_oos_prereg_v2.md", "sha256": "3912a0bae131fc880fdb2f0dee4d645e8a9360b1f53926bf0a2f6941e675063e"},
    "F13": {"path": "logs/2026-12/2026-12-26/run_manifest-20261226T075216Z-b637ffb2.json", "sha256": "35b54edd7b2d691b3294cf66f86faca102e81098a9e13365f3ca515dbfe0a40e"},
    "F14": {"path": "docs/analysis/2026-12-26_AI300_12-19至12-26窗口盈亏归因与外部建议综合.md", "sha256": "e866c24138d96e5611f1c5541e60d37de5c97a6e66d92b782c9bc8bf1a9c2c4d"},
}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def write_json_lf(path, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _git(root: Path, args: list[str], *, check: bool = True, timeout: float = 30.0) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True, check=check, timeout=timeout)


def check_protected_paths_clean(root: Path, *, timeout: float = 30.0) -> dict:
    """实测受保护路径相对 BASE 5aa9a8f 及未提交（staged/unstaged）变更是否为 0，报告目录无新增未忽略 untracked。

    git 子进程超时（subprocess.TimeoutExpired）在此处收敛为 clean=False，使 baseline_status 判失败而非报告生成崩溃。
    """
    root = Path(root)
    try:
        diff_vs_base = sorted(set(_git(root, ["diff", "--name-only", BASE_COMMIT_5AA9A8F, "--", *PROTECTED_PATHS_SPEC], timeout=timeout).stdout.split()))
        unstaged = sorted(set(_git(root, ["diff", "--name-only", "--", *PROTECTED_PATHS_SPEC], timeout=timeout).stdout.split()))
        staged = sorted(set(_git(root, ["diff", "--cached", "--name-only", "--", *PROTECTED_PATHS_SPEC], timeout=timeout).stdout.split()))
        untracked_report = sorted(set(_git(
            root, ["ls-files", "--others", "--exclude-standard", "--", *PROTECTED_UNTRACKED_REPORT_DIRS], timeout=timeout
        ).stdout.split()))
        git_error = None
    except subprocess.TimeoutExpired as exc:
        diff_vs_base, unstaged, staged, untracked_report = [], [], [], []
        git_error = f"TIMEOUT: {exc}"
    flagged = sorted(set(diff_vs_base) | set(unstaged) | set(staged) | set(untracked_report))
    return {
        "clean": (not flagged) and git_error is None,
        "error": git_error,
        "git_timeout_s": timeout,
        "protected_paths": list(PROTECTED_PATHS_SPEC),
        "base_commit": BASE_COMMIT_5AA9A8F,
        "diff_vs_base_paths": diff_vs_base,
        "unstaged_tracked_diff_paths": unstaged,
        "staged_tracked_diff_paths": staged,
        "untracked_nonignored_paths_in_protected_report_dirs": untracked_report,
        "flagged_paths": flagged,
        "note": (
            "已跟踪文件覆盖全部 9 类保护路径（含 src/ configs/ 等）；configs/、docs/plans/ 下 3 个任务前已存在的历史 untracked 文件"
            "非本轮改动，不作为保护路径被改证据；reports/analysis/ 与 reports/strategy_optimization/ 另检查非忽略 untracked（尊重 .gitignore）。"
        ),
    }


def trade_key(r: dict):
    """与 A/C 完全一致的跨日去重键。"""
    return (r.get("ledger_id"), r.get("position_id"), r.get("event"), r.get("recorded_at"), r.get("fraction"), r.get("reason"))


def iter_day_dirs(root, start_day="2026-11-01", end_day="2027-01-01"):
    root = Path(root)
    out = []
    logs = root / "logs"
    if not logs.is_dir():
        return out
    for ym_dir in sorted(logs.iterdir()):
        if not ym_dir.is_dir() or len(ym_dir.name) != 7 or ym_dir.name[4] != "-":
            continue
        for ddir in sorted(ym_dir.iterdir()):
            base = ddir.name
            if ddir.is_dir() and len(base) == 10 and base[4] == "-" and base[7] == "-" and start_day <= base <= end_day:
                out.append((base, ddir))
    return out


def load_ledger_events(root, subpath=(), cutoff_ts=CUTOFF_TS, main_filter=False):
    """从单个账本自己的目录树读取 ``paper_trades.jsonl``，去重并过滤 recorded_at <= cutoff。

    绝不跨账本合并事件；``subpath=()`` 为主账本（按 A 口径保留 ledger_id 为 None/'main'）。
    """
    sub = tuple(subpath)
    raw = []
    files_n = 0
    bad_lines = 0
    for _day, ddir in iter_day_dirs(root):
        p = ddir.joinpath(*sub, "paper_trades.jsonl") if sub else ddir / "paper_trades.jsonl"
        if not p.exists():
            continue
        files_n += 1
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    bad_lines += 1
                    continue
                rec = r.get("recorded_at")
                if rec is None or int(rec) > cutoff_ts:
                    continue
                if main_filter and r.get("ledger_id") not in (None, "main"):
                    continue
                raw.append(r)
    seen = {}
    dups = 0
    for r in raw:
        k = trade_key(r)
        if k in seen:
            dups += 1
        else:
            seen[k] = r
    ded = sorted(seen.values(), key=lambda r: (int(r.get("recorded_at") or 0), int(r.get("timestamp") or 0)))
    return ded, {
        "files_count": files_n,
        "raw_rows_selected": len(raw),
        "unique_rows": len(ded),
        "duplicates_removed": dups,
        "bad_json_lines": bad_lines,
        "dedupe_key": "(ledger_id, position_id, event, recorded_at, fraction, reason)",
        "cutoff_filter": f"recorded_at <= {cutoff_ts}",
    }


def aggregate_positions(events, default_ledger_id="main") -> dict:
    """按 ``position_id`` 在本账本内聚合仓位（合并同仓历史 ledger_id None 标签，不跨账本）。"""
    by_pid = collections.defaultdict(list)
    for t in events:
        pid = t.get("position_id")
        if pid:
            by_pid[pid].append(t)
    out = {}
    for pid, legs in by_pid.items():
        legs = sorted(legs, key=lambda r: (int(r.get("recorded_at") or 0), int(r.get("timestamp") or 0), str(r.get("event") or "")))
        open_rows = [r for r in legs if r.get("event") == "PAPER_OPEN"]
        close_rows = [r for r in legs if r.get("event") == "PAPER_CLOSE"]
        reduce_rows = [r for r in legs if r.get("event") == "PAPER_REDUCE"]
        exit_legs = [r for r in legs if r.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE")]
        o = open_rows[0] if open_rows else legs[0]
        c = close_rows[-1] if close_rows else None
        lid = next((r.get("ledger_id") for r in legs if r.get("ledger_id")), default_ledger_id)
        ep = (o.get("entry_price") if o.get("entry_price") is not None else (legs[0].get("entry_price")))
        et = next((r.get("entry_time") for r in legs if r.get("entry_time") is not None), None)
        sp0 = o.get("stop_price")
        if sp0 is None and c is not None:
            sp0 = c.get("initial_stop_price")
        sfin = c.get("stop_price") if c else None
        notional = float(o.get("notional") or 0.0)
        if not notional:
            notional = max([float(r.get("notional") or 0.0) for r in legs] or [0.0])
        score = None
        for r in legs:
            if r.get("score") is not None:
                score = r.get("score")
        ch = None
        for r in legs:
            if r.get("entry_channel") is not None:
                ch = r.get("entry_channel")
        ex_mode = o.get("exit_mode") if o.get("exit_mode") is not None else legs[0].get("exit_mode")
        net_full = sum(float(r.get("net_pnl_full") or 0.0) for r in exit_legs)
        gross = sum(float(r.get("gross_pnl") or 0.0) for r in exit_legs)
        ec_sum = sum(float(r.get("entry_cost") or 0.0) for r in exit_legs)
        fee_sum = sum(float(r.get("fee") or 0.0) for r in exit_legs)
        slip_sum = sum(float(r.get("slippage") or 0.0) for r in exit_legs)
        cost = ec_sum + fee_sum + slip_sum
        entry_utc_day = dt.datetime.fromtimestamp(int(et), tz=UTC).strftime("%Y-%m-%d") if et is not None else None
        sgn = 1.0 if o.get("side") == "LONG" else -1.0
        stop_move_pct = (sgn * (sfin - ep) / ep) if (ep and sfin is not None) else None
        stop_disp_price = (sgn * (sfin - sp0)) if (sp0 is not None and sfin is not None) else None
        out[pid] = {
            "position_id": pid,
            "ledger_id": lid,
            "symbol": o.get("symbol") or legs[0].get("symbol"),
            "side": o.get("side") or legs[0].get("side"),
            "entry_time": int(et) if et is not None else None,
            "entry_price": ep,
            "initial_stop_price": sp0,
            "final_stop_price": sfin,
            "final_price": c.get("price") if c else None,
            "initial_notional": notional,
            "quantity": float(o.get("quantity")) if o.get("quantity") is not None else None,
            "leverage": o.get("leverage"),
            "score": score,
            "channel": ch,
            "exit_mode": ex_mode,
            "open_row": o if open_rows else None,
            "close_row": c,
            "close_rows": close_rows,
            "reduce_rows": reduce_rows,
            "exit_legs": exit_legs,
            "legs": legs,
            "closed": bool(close_rows),
            "final_reason": c.get("reason") if c else None,
            "final_ts": int(c["recorded_at"]) if c and c.get("recorded_at") is not None else None,
            "final_kline_ts": int(c["timestamp"]) if c and c.get("timestamp") is not None else None,
            "net_full": net_full,
            "gross": gross,
            "entry_cost_sum": ec_sum,
            "exit_fee_sum": fee_sum,
            "exit_slip_sum": slip_sum,
            "cost": cost,
            "net_exit_only_sum": sum(float(r.get("net_pnl") or 0.0) for r in exit_legs),
            "closure_residual": gross - cost - net_full,
            "stop_move_pct": stop_move_pct,
            "stop_displacement_price": stop_disp_price,
            "entry_utc_day": entry_utc_day,
            "block_id": f"{o.get('symbol')}|{entry_utc_day}" if entry_utc_day else f"{o.get('symbol')}|NA",
            "has_tp_reduce": any(r.get("reason") in ("TP1_HIT", "TP2_HIT", "TP3_HIT") for r in reduce_rows),
            "partial_reduces": len(reduce_rows),
        }
    return out


def _ast_function_dump(src_text: str, fn_name: str):
    tree = ast.parse(src_text)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == fn_name:
            return ast.dump(node)
    return None


def check_f01_f14_hashes(root) -> list[dict]:
    root = Path(root)
    out = []
    for fid in sorted(F01_F14_EXPECTED):
        spec = F01_F14_EXPECTED[fid]
        rel = spec["path"]
        exp = spec["sha256"]
        p = root / rel
        exists = p.is_file()
        wt_sha = sha256_file(p) if exists else None
        git_ls_timeout = False
        try:
            ls = _git(root, ["ls-files", "--", rel], check=False, timeout=30)
            tracked = bool(ls.stdout.strip())
        except subprocess.TimeoutExpired:
            tracked = False
            git_ls_timeout = True
        note_parts = []
        if tracked:
            note_parts.append("git tracked file; hash computed on raw working-tree bytes")
        else:
            note_parts.append("untracked by git (e.g. .workbuddy workspace or gitignored logs/ runtime file); disk bytes still hashed directly")
        rec = {
            "id": fid,
            "path": rel,
            "expected_sha256": exp,
            "exists_on_disk": exists,
            "working_tree_sha256": wt_sha,
            "working_tree_matches_expected": bool(exists and wt_sha == exp),
            "is_tracked_by_git": tracked,
            "storage_note": "; ".join(note_parts),
            "verification_status": "WORKING_TREE_SHA256_MATCHED" if (exists and wt_sha == exp) else "WORKING_TREE_SHA256_MISMATCH",
        }
        if git_ls_timeout:
            rec["git_ls_files_timeout"] = True
        if fid == "F10":
            # cost_headroom.py 在 S6 封口提交 5aa9a8f 中修改了 window_cost_headroom 的窗口过滤；
            # 纯函数 classify_cost_headroom 未变。必须核验封存 git blob 并比对目标函数 AST。
            try:
                sealed = subprocess.run(
                    ["git", "show", f"{SEALED_F10_COMMIT}:scripts/analysis/cost_headroom.py"],
                    cwd=str(root), capture_output=True, check=True, timeout=30,
                ).stdout
                sealed_sha = sha256_bytes(sealed)
                ast_eq = (
                    _ast_function_dump(sealed.decode("utf-8"), "classify_cost_headroom")
                    == _ast_function_dump(p.read_text(encoding="utf-8"), "classify_cost_headroom")
                ) if exists else False
                rec.update({
                    "sealed_git_commit": SEALED_F10_COMMIT,
                    "sealed_git_blob_sha256": sealed_sha,
                    "sealed_git_blob_sha256_verified": sealed_sha == exp,
                    "classify_cost_headroom_ast_identical": bool(ast_eq),
                    "documented_local_fix": (
                        "commit 5aa9a8f 为封口历史窗口测试在 window_cost_headroom 增加 recorded_before_ts=end_ts 过滤，"
                        "改变整文件 sha256；纯函数 classify_cost_headroom 源码 AST 逐节点完全一致，因此工作树 sha 不符如实保留 False。"
                    ),
                })
                if rec["sealed_git_blob_sha256_verified"] and rec["classify_cost_headroom_ast_identical"] and not rec["working_tree_matches_expected"]:
                    rec["verification_status"] = "SEALED_BLOB_VERIFIED_WITH_DOCUMENTED_LOCAL_FIX"
            except subprocess.TimeoutExpired:
                rec.update({
                    "sealed_git_commit": SEALED_F10_COMMIT,
                    "sealed_git_blob_sha256": None,
                    "sealed_git_blob_sha256_verified": False,
                    "classify_cost_headroom_ast_identical": False,
                    "error": "TIMEOUT",
                    "timeout_s": 30,
                    "verification_status": "SEALED_GIT_SHOW_TIMEOUT",
                })
        out.append(rec)
    return out


def _recursive_diff(o1, o2, path="", out=None):
    if out is None:
        out = []
    if type(o1) is not type(o2) and not (isinstance(o1, (int, float)) and isinstance(o2, (int, float)) and not isinstance(o1, bool) and not isinstance(o2, bool)):
        out.append({"path": path, "before": o1, "after": o2})
        return out
    if isinstance(o1, dict):
        for k in sorted(set(o1) | set(o2)):
            sub = f"{path}.{k}" if path else str(k)
            if k not in o1 or k not in o2:
                out.append({"path": sub, "before": o1.get(k, "<MISSING>"), "after": o2.get(k, "<MISSING>")})
            else:
                _recursive_diff(o1[k], o2[k], sub, out)
    elif isinstance(o1, list):
        if len(o1) != len(o2):
            out.append({"path": f"{path}.__length__", "before": len(o1), "after": len(o2)})
        else:
            for i, (x, y) in enumerate(zip(o1, o2)):
                _recursive_diff(x, y, f"{path}[{i}]", out)
    else:
        if o1 != o2:
            out.append({"path": path, "before": o1, "after": o2})
    return out


P_UNTRACKED_DIFF = "section1_run_and_rules_stability.git_and_working_tree.local_untracked_files_count"
P_HEAD_DIFF = "section1_run_and_rules_stability.git_and_working_tree.local_HEAD"


def run_isolated_reruns(root, *, timeout: float = 300.0, subprocess_runner=None) -> dict:
    """在系统临时目录隔离重跑 A（--out-json/--out-md）与 C（--out）并做递归 diff / 字节比对。

    子进程超时（默认 300s，可通过 ``timeout`` 参数调整）由本函数捕获 ``subprocess.TimeoutExpired``：
    对应子进程记录 ``exit_code=None``、``error="TIMEOUT"``、``timeout_s=timeout``，顶层 ``passed=False``，
    临时目录仍由 ``TemporaryDirectory`` 上下文正常清理。``subprocess_runner`` 仅供测试注入模拟运行器。
    """
    root = Path(root).resolve()
    run_fn = subprocess_runner or subprocess.run
    a_script = root / "scripts/analysis/weekly_attribution_20270101.py"
    c_script = root / "scripts/analysis/weekly_counterfactual_20270101.py"
    f01_bytes = (root / F01_F14_EXPECTED["F01"]["path"]).read_bytes()
    f02_bytes = (root / F01_F14_EXPECTED["F02"]["path"]).read_bytes()
    protected_ids = ["F01", "F02", "F03"]
    protected_paths = {fid: root / F01_F14_EXPECTED[fid]["path"] for fid in protected_ids}
    protected_before = {fid: sha256_file(p) for fid, p in protected_paths.items()}

    def _exec_subprocess(cmd: list[str]):
        t0 = time.monotonic()
        try:
            cp = run_fn(cmd, cwd=str(root), capture_output=True, text=True, timeout=timeout)
            dt_s = time.monotonic() - t0
            rc_val = cp.returncode
            err_val = None if rc_val == 0 else f"EXIT_CODE_{rc_val}"
            stderr_txt = cp.stderr or ""
            timed_out = False
        except subprocess.TimeoutExpired as exc:
            dt_s = time.monotonic() - t0
            rc_val = None
            err_val = "TIMEOUT"
            se = exc.stderr or ""
            stderr_txt = se.decode("utf-8", errors="replace") if isinstance(se, bytes) else str(se)
            timed_out = True
        return {
            "exit_code": rc_val,
            "error": err_val,
            "timeout_s": timeout,
            "timed_out": timed_out,
            "duration_seconds": round(dt_s, 3),
            "stderr_tail": stderr_txt[-500:] if (rc_val != 0 or timed_out) else "",
        }

    with tempfile.TemporaryDirectory(prefix="opt20270101_rerun_") as td:
        tdp = Path(td)
        a_json_out = tdp / "a.json"
        a_md_out = tdp / "a_member.md"
        c_out = tdp / "c.json"
        cmd_a = [sys.executable, str(a_script), "--root", str(root), "--out-json", str(a_json_out), "--out-md", str(a_md_out)]
        cmd_c = [sys.executable, str(c_script), "--root", str(root), "--out", str(c_out)]
        pa = _exec_subprocess(cmd_a)
        pc = _exec_subprocess(cmd_c)

        a_info = {
            "script": "scripts/analysis/weekly_attribution_20270101.py",
            "command": cmd_a,
            **pa,
            "out_json_in_tempdir": True,
            "out_md_in_tempdir": True,
            "out_json_sha256": sha256_file(a_json_out) if a_json_out.exists() else None,
            "out_md_sha256": sha256_file(a_md_out) if a_md_out.exists() else None,
        }
        c_info = {
            "script": "scripts/analysis/weekly_counterfactual_20270101.py",
            "command": cmd_c,
            **pc,
            "out_in_tempdir": True,
            "out_sha256": sha256_file(c_out) if c_out.exists() else None,
            "expected_f02_sha256": sha256_bytes(f02_bytes),
            "byte_identical": bool(pc["exit_code"] == 0 and c_out.exists() and c_out.read_bytes() == f02_bytes),
        }
        a_diff = {
            "computed": False,
            "all_diff_paths": [],
            "all_diffs": [],
            "diff_details": [],
            "unexpected_diff_paths": [],
            "semantic_and_metric_fields_identical": False,
        }
        if a_info["exit_code"] == 0 and not a_info["timed_out"] and a_json_out.exists():
            try:
                a_new = json.loads(a_json_out.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                a_new = None
        else:
            a_new = None
        if a_new is not None:
            a_old = json.loads(f01_bytes.decode("utf-8"))
            diffs = _recursive_diff(a_old, a_new)
            paths = [d["path"] for d in diffs]
            unexpected = []
            annotated = []
            for d in diffs:
                p = d["path"]
                if p == P_UNTRACKED_DIFF:
                    annotated.append({**d, "reason": "EXPECTED_UNTRACKED_FILE_COUNT_ENV_DIFF", "whitelisted": True})
                elif p == P_HEAD_DIFF:
                    before_h, after_h = str(d["before"]), str(d["after"])
                    try:
                        anc = _git(root, ["merge-base", "--is-ancestor", before_h, after_h], check=False, timeout=30).returncode == 0
                        src_diff = _git(root, ["diff", "--name-only", f"{before_h}..{after_h}", "--", "src/"], check=False, timeout=30).stdout.strip()
                    except subprocess.TimeoutExpired:
                        anc, src_diff = False, "<GIT_TIMEOUT>"
                    env_ok = bool(anc and src_diff == "")
                    annotated.append({
                        **d,
                        "reason": "EXPECTED_GIT_HEAD_MOVED_SINCE_F01_SEAL_VERIFIED_NO_SRC_CHANGE" if env_ok else "GIT_HEAD_DIFF_NOT_VERIFIED_SAFE",
                        "is_ancestor_chain": bool(anc),
                        "src_diff_between_heads_empty": src_diff == "",
                        "whitelisted": env_ok,
                    })
                    if not env_ok:
                        unexpected.append(p)
                else:
                    annotated.append({**d, "reason": "UNEXPECTED_DIFF_OUTSIDE_ENV_METADATA", "whitelisted": False})
                    unexpected.append(p)
            # 额外显式遮蔽核验：仅将两处 git 环境元数据对齐后，整棵 JSON 必须逐节点全等
            masked_old, masked_new = copy.deepcopy(a_old), copy.deepcopy(a_new)
            masked_old["section1_run_and_rules_stability"]["git_and_working_tree"]["local_untracked_files_count"] = None
            masked_new["section1_run_and_rules_stability"]["git_and_working_tree"]["local_untracked_files_count"] = None
            masked_old["section1_run_and_rules_stability"]["git_and_working_tree"]["local_HEAD"] = None
            masked_new["section1_run_and_rules_stability"]["git_and_working_tree"]["local_HEAD"] = None
            masked_equal = json.dumps(masked_old, sort_keys=True, ensure_ascii=False) == json.dumps(masked_new, sort_keys=True, ensure_ascii=False)
            non_git_block_diffs = [p for p in paths if not p.startswith("section1_run_and_rules_stability.git_and_working_tree.")]
            u_item = next((d for d in annotated if d["path"] == P_UNTRACKED_DIFF), None)
            a_diff = {
                "computed": True,
                "all_diff_paths": paths,
                "all_diffs": annotated,
                "diff_details": annotated,
                "spec_whitelist_path": P_UNTRACKED_DIFF,
                "spec_whitelist_untracked_count": {
                    "before": u_item["before"] if u_item else a_old["section1_run_and_rules_stability"]["git_and_working_tree"]["local_untracked_files_count"],
                    "after": u_item["after"] if u_item else a_new["section1_run_and_rules_stability"]["git_and_working_tree"]["local_untracked_files_count"],
                    "reason": "EXPECTED_UNTRACKED_FILE_COUNT_ENV_DIFF",
                    "note": "实时观测值，不作为固定整数硬判据；本轮新增脚本/产物或既有 untracked 文件变化只影响该环境计数。",
                },
                "additional_env_diff_paths_beyond_spec_single_whitelist_disclosed": (
                    [P_HEAD_DIFF] if P_HEAD_DIFF in paths else []
                ),
                "additional_env_diff_explanation": (
                    "诚实披露：F01 封存时 git HEAD 尚为 9814ae6（S6 基线测试隔离提交 5aa9a8f 及本轮任务提交尚未落盘），"
                    "因此除任务书白名单的 local_untracked_files_count 外，git_and_working_tree.local_HEAD 也随提交前移。"
                    "该差异不隐瞒、不判为业务指标差异：仅在通过 git merge-base 祖先链验证且 9814ae6..HEAD 对 src/ 的 diff 为空时"
                    "视为已核实的环境元数据差异；若出现任何其他路径差异则 unexpected_diff_paths 非空且 baseline_status=BASELINE_REPRODUCTION_FAIL。"
                ),
                "unexpected_diff_paths": unexpected,
                "non_git_environment_block_diff_paths": non_git_block_diffs,
                "semantic_and_metric_fields_identical": bool(not unexpected and not non_git_block_diffs and masked_equal),
                "identical_after_masking_env_git_fields": masked_equal,
            }
    protected_after = {fid: sha256_file(p) for fid, p in protected_paths.items()}
    protected_untouched = protected_before == protected_after
    any_timeout = bool(a_info["timed_out"] or c_info["timed_out"])
    passed = bool(
        not any_timeout
        and a_info["exit_code"] == 0
        and c_info["exit_code"] == 0
        and c_info["byte_identical"]
        and a_diff["semantic_and_metric_fields_identical"]
        and not a_diff["unexpected_diff_paths"]
        and protected_untouched
    )
    return {
        "executed": True,
        "status": "PASS" if passed else "FAIL",
        "passed": passed,
        "error": ("TIMEOUT" if any_timeout else (None if passed else "RERUN_CHECK_FAILED")),
        "timeout_s": timeout,
        "a": a_info,
        "c": c_info,
        "a_diff": a_diff,
        "temporary_directory_cleaned_up": True,
        "protected_outputs_untouched": protected_untouched,
        "protected_output_ids_order": protected_ids,
        "protected_outputs_paths": {fid: F01_F14_EXPECTED[fid]["path"] for fid in protected_ids},
        "protected_outputs_sha256_before": protected_before,
        "protected_outputs_sha256_after": protected_after,
        "protected_outputs_sha256_before_list": [protected_before[fid] for fid in protected_ids],
        "protected_outputs_sha256_after_list": [protected_after[fid] for fid in protected_ids],
    }


def _spearman_rho(xs: list[float], ys: list[float]) -> float:
    rx, ry = average_ranks(xs), average_ranks(ys)
    n = len(rx)
    mx, my = sum(rx) / n, sum(ry) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    return cov / math.sqrt(vx * vy)


def _cluster_mde_and_kish(nets: list[float], bids: list[str]):
    clusters = collections.defaultdict(list)
    for v, b in zip(nets, bids):
        clusters[b].append(float(v))
    sizes = [len(v) for v in clusters.values()]
    n_eff = (sum(sizes) ** 2) / sum(s * s for s in sizes) if sizes else 0.0
    means = [sum(v) / len(v) for v in clusters.values() if v]
    if len(means) >= 2:
        mean_of_means = sum(means) / len(means)
        sd = math.sqrt(sum((m - mean_of_means) ** 2 for m in means) / (len(means) - 1))
        mde = (1.959963984540054 + 0.8416212335729143) * sd / math.sqrt(n_eff)
    else:
        mde = 0.0
    return mde, n_eff, sizes


def rebuild_w_all(root, a_json: dict) -> tuple[dict, dict]:
    """从原始 main paper_trades.jsonl 独立重建 W_all 已平仓 cohort 并核对基线统计。"""
    events, meta = load_ledger_events(root, (), CUTOFF_TS, main_filter=True)
    pos_map = aggregate_positions(events, "main")
    coh = sorted(
        [p for p in pos_map.values() if p["closed"] and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS],
        key=lambda p: (p["entry_time"], p["position_id"]),
    )
    a_w = a_json["section2_ledger_closure_and_overall"]["windows_stats"]["W_all"]
    nets = [p["net_full"] for p in coh]
    wins = [p for p in coh if p["net_full"] > 0.0]
    nonw = [p for p in coh if p["net_full"] <= 0.0]
    w_net = sum(p["net_full"] for p in wins)
    nw_net = sum(p["net_full"] for p in nonw)
    net_exact = sum(nets)
    gross_exact = sum(p["gross"] for p in coh)
    cost_exact = sum(p["cost"] for p in coh)
    max_res = max([abs(p["closure_residual"]) for p in coh] or [0.0])
    bids = [p["block_id"] for p in coh]
    boot = block_bootstrap(nets, bids, n_boot=4000, seed=42, alpha=0.05)
    mde_exact, kish_exact, _sizes = _cluster_mde_and_kish(nets, bids)
    scores = [float(p["score"]) for p in coh]
    rho_exact = _spearman_rho(scores, nets)
    a_s5 = a_json["section5_score_information"]["by_window"]["W_all"]["score_vs_net_full"]
    a_mde = a_json["section2_ledger_closure_and_overall"]["cost_headroom_v2_pure_function"]["W_all"]["book_no_funding_gate"]["mde"]

    # 逐仓 gross - cost 与原始逐腿 net_pnl_full 闭合（每腿 PAPER_CLOSE/REDUCE 亦独立闭合）
    leg_res_max = 0.0
    for p in coh:
        for leg in p["exit_legs"]:
            lg = float(leg.get("gross_pnl") or 0.0)
            lc = float(leg.get("entry_cost") or 0.0) + float(leg.get("fee") or 0.0) + float(leg.get("slippage") or 0.0)
            ln = float(leg.get("net_pnl_full") or 0.0)
            leg_res_max = max(leg_res_max, abs(lg - lc - ln))

    block = {
        "window": {"lo": W_ALL_LO, "hi": CUTOFF_TS, "cut_rule": "entry_time ∈ [lo, hi)，按 position_id 合并本账本 PAPER_CLOSE/REDUCE 全腿", "label_bjt": "[2026-12-26 00:00:00, 2027-01-01 15:15:00) BJT"},
        "pnl_caliber": "net_pnl_full",
        "load_meta": meta,
        "n": len(coh),
        "wins": len(wins),
        "losses": len([p for p in coh if p["net_full"] < 0.0]),
        "flats": len([p for p in coh if p["net_full"] == 0.0]),
        "non_winners_n": len(nonw),
        "net_exact": net_exact,
        "net_4dp": round(net_exact, 4),
        "net_4dp_str": f"{net_exact:.4f}",
        "winners_net_exact": w_net,
        "winners_net_4dp": round(w_net, 4),
        "winners_net_4dp_str": f"{w_net:.4f}",
        "non_winners_net_exact": nw_net,
        "non_winners_net_4dp": round(nw_net, 4),
        "non_winners_net_4dp_str": f"{nw_net:.4f}",
        "gross_exact": gross_exact,
        "gross_6dp": round(gross_exact, 6),
        "gross_4dp": round(gross_exact, 4),
        "cost_exact": cost_exact,
        "cost_6dp": round(cost_exact, 6),
        "cost_4dp": round(cost_exact, 4),
        "closure_max_abs_residual": max_res,
        "leg_level_gross_minus_cost_minus_net_full_max_abs_residual": leg_res_max,
        "closure_formula": "cost = Σ_exit_legs(entry_cost + fee + slippage)（entry_cost 为按平仓比例摊分的建仓成本份额）；net_pnl_full = gross_pnl - cost（残差 <1e-6）",
        "clusters_n": len(set(bids)),
        "block_key": "symbol|utc_day（按 entry_time 的 UTC 日期）",
        "kish_n_eff_exact": kish_exact,
        "kish_n_eff_4dp": round(kish_exact, 4),
        "kish_n_eff_a_display": round(kish_exact, 2),
        "kish_rounding_note": "A-JSON 存储 round(n_eff, 2)=17.06（精确值 17.064516…，round 4dp 为 17.0645）；此处并列给出精确值、4dp 值与 A 展示 2dp 值，按 A 舍入精度核对相等。",
        "cluster_bootstrap_ci95": [round(boot["mean"]["ci_low"], 4), round(boot["mean"]["ci_high"], 4)],
        "cluster_bootstrap_ci95_exact": [boot["mean"]["ci_low"], boot["mean"]["ci_high"]],
        "cluster_bootstrap_spec": {"n_boot": 4000, "seed": 42, "alpha": 0.05},
        "mde_exact": mde_exact,
        "mde_4dp": round(mde_exact, 4),
        "mde_formula": "MDE = (z_0.975 + z_0.8) * sd(cluster_mean_net) / sqrt(n_eff_kish)，与 cost_headroom.cluster_mde_and_n_eff 同定义",
        "score_spearman_rho_exact": rho_exact,
        "score_spearman_rho_4dp": round(rho_exact, 4),
        "score_spearman_p_cluster_perm_from_a_descriptive": a_s5["p_cluster_perm"],
        "position_ids": [p["position_id"] for p in coh],
        "a_reference": {
            "n": a_w["n"], "wins": a_w["wins"], "losses": a_w["losses"], "flats": a_w["flats"],
            "net_exact": a_w["net_exact"], "net": a_w["net"], "gross": a_w["gross"], "cost": a_w["cost"],
            "n_eff_kish": a_w["bootstrap"]["n_eff_kish"],
            "mean_net_ci": [a_w["bootstrap"]["mean_net_ci_low"], a_w["bootstrap"]["mean_net_ci_high"]],
            "mde": a_mde, "score_rho": a_s5["rho"],
        },
    }
    checks = {
        "n_matches": block["n"] == 23 == a_w["n"],
        "wins_matches": block["wins"] == 8 == a_w["wins"],
        "non_winners_matches": block["non_winners_n"] == 15,
        "net_exact_within_1e_6_of_a": abs(net_exact - a_w["net_exact"]) < 1e-6,
        "net_4dp_matches": block["net_4dp"] == -62.7701 == a_w["net"],
        "winners_net_4dp_matches": round(w_net, 4) == 94.085,
        "non_winners_net_4dp_matches": round(nw_net, 4) == -156.8551,
        "gross_matches_a_6dp": round(gross_exact, 6) == a_w["gross"],
        "cost_matches_a_6dp": round(cost_exact, 6) == a_w["cost"],
        "closure_residual_below_1e_6": max_res < 1e-6 and leg_res_max < 1e-6,
        "clusters_19": block["clusters_n"] == 19 == a_w["bootstrap"]["n_blocks"],
        "kish_matches_a_display": round(kish_exact, 2) == a_w["bootstrap"]["n_eff_kish"],
        "ci_matches_a_4dp": block["cluster_bootstrap_ci95"] == [a_w["bootstrap"]["mean_net_ci_low"], a_w["bootstrap"]["mean_net_ci_high"]] == [-8.5204, 2.8184],
        "mde_matches_a_4dp": round(mde_exact, 4) == a_mde == 8.6812,
        "spearman_matches_a_4dp": round(rho_exact, 4) == a_s5["rho"] == 0.0568,
    }
    block["checks"] = checks
    block["passed"] = all(checks.values())
    return block, coh


def build_loss_engines(a_json: dict, coh: list[dict], class_rows_by_pid: dict) -> dict:
    a_le = a_json["section4_losses"]["loss_engines_summary"]
    key_by_bucket = [
        ("engine_A_true_initial_stop", "TRUE_INITIAL_STOP", False),
        ("engine_B_cost_breakeven_timeout", "COST_BREAKEVEN_TIMEOUT", False),
        ("q4_defensive_small_loss", "Q4_DEFENSIVE_EXIT", False),
        ("pre_restart_be_mislabelled_as_initial", "PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL", False),
    ]
    pid_set = {p["position_id"] for p in coh}
    p_by_id = {p["position_id"]: p for p in coh}
    buckets = {}
    assigned = {}
    for bkey, target_cr, is_winner_b in key_by_bucket:
        members = [
            p for p in coh
            if p["net_full"] <= 0.0 and class_rows_by_pid[p["position_id"]]["computed_corrected_reason"] == target_cr
        ]
        net_ex = sum(p["net_full"] for p in members)
        a_ref = a_le[bkey]
        for p in members:
            if p["position_id"] in assigned:
                raise ValueError(f"position assigned to multiple loss-engine buckets: {p['position_id']}")
            assigned[p["position_id"]] = bkey
        buckets[bkey] = {
            "n": len(members),
            "net_exact": net_ex,
            "net_4dp": round(net_ex, 4),
            "a_n": a_ref["n"],
            "a_net": a_ref["net"],
            "n_matches_a": len(members) == a_ref["n"],
            "net_4dp_matches_a": round(net_ex, 4) == a_ref["net"],
            "is_winner_bucket": is_winner_b,
        }
    # 赢家 8 笔另列互斥三桶，补齐 23 笔完备覆盖
    winner_specs = [
        ("winner_tp_exit", lambda r: r["loss_engine"] == "TP_EXIT"),
        ("winner_post_tp_stop_after_partial_tp", lambda r: r["loss_engine"] == "POST_TP_STOP_AFTER_PARTIAL_TP"),
        ("winner_time_exit_max_hold", lambda r: r["loss_engine"] == "TIME_EXIT_MAX_HOLD"),
    ]
    for bkey, pred in winner_specs:
        members = [p for p in coh if p["net_full"] > 0.0 and pred(class_rows_by_pid[p["position_id"]])]
        net_ex = sum(p["net_full"] for p in members)
        for p in members:
            if p["position_id"] in assigned:
                raise ValueError(f"position assigned to multiple winner loss-engine buckets: {p['position_id']}")
            assigned[p["position_id"]] = bkey
        buckets[bkey] = {
            "n": len(members),
            "net_exact": net_ex,
            "net_4dp": round(net_ex, 4),
            "is_winner_bucket": True,
        }
    nonw_keys = [k for k, _, _ in key_by_bucket]
    nonw_15_n = sum(buckets[k]["n"] for k in nonw_keys)
    nonw_15_net = sum(buckets[k]["net_exact"] for k in nonw_keys)
    all4_ok = all(buckets[k]["n_matches_a"] and buckets[k]["net_4dp_matches_a"] for k in nonw_keys)
    missing_assign = pid_set - set(assigned)
    win_buckets = {k: buckets[k] for k in ("winner_tp_exit", "winner_post_tp_stop_after_partial_tp", "winner_time_exit_max_hold")}
    nonw_counts_sum = "+".join(str(buckets[k]["n"]) for k in nonw_keys)
    win_n_total = sum(v["n"] for v in win_buckets.values())
    win_net_exact_sum = sum(v["net_exact"] for v in win_buckets.values())
    win_net_sum_str = f"{win_net_exact_sum:+.4f}"
    total_n_assigned = sum(v["n"] for v in buckets.values())
    total_net_4dp_str = f"{(nonw_15_net + win_net_exact_sum):.4f}"
    return {
        "four_non_winner_buckets_cover_15_only": bool(nonw_15_n == 15 and all4_ok and sum(buckets[k]["n"] for k in nonw_keys) == 15),
        "coverage_and_exclusivity_explanation": (
            f"A-JSON section4_losses.loss_engines_summary 的 4 个键只统计 W_all 的 {nonw_15_n} 笔非盈仓（{nonw_counts_sum}={nonw_15_n}，净额合计 {nonw_15_net:.4f}），"
            f"不含 {win_n_total} 笔盈利仓；本报告补齐 {win_n_total} 笔赢家的 3 个互斥出场桶（TP_EXIT {win_buckets['winner_tp_exit']['n']} 笔、"
            f"POST_TP_STOP_AFTER_PARTIAL_TP {win_buckets['winner_post_tp_stop_after_partial_tp']['n']} 笔、"
            f"TIME_EXIT_MAX_HOLD {win_buckets['winner_time_exit_max_hold']['n']} 笔，净额合计 {win_net_sum_str}），"
            f"形成 {len(buckets)} 个两两互斥且完备覆盖全部 {total_n_assigned} 笔（合计净额 {total_net_4dp_str}）的唯一归属标签。"
        ),
        "buckets": buckets,
        "non_winner_15_n": nonw_15_n,
        "non_winner_15_net_sum_4dp": round(nonw_15_net, 4),
        "winners_8_n": sum(v["n"] for v in buckets.values() if v["is_winner_bucket"]),
        "winners_8_net_4dp": round(sum(v["net_exact"] for v in buckets.values() if v["is_winner_bucket"]), 4),
        "all_23_unique_assignment": len(assigned) == 23 and not missing_assign,
        "total_assigned_n": len(assigned),
        "all_23_assigned_count_sum": sum(v["n"] for v in buckets.values()),
        "per_position_assignment": [
            {
                "position_id": p["position_id"],
                "assigned_bucket": assigned[p["position_id"]],
                "is_winner": p["net_full"] > 0.0,
                "a_loss_engine": class_rows_by_pid[p["position_id"]]["loss_engine"],
                "net_pnl_full_exact": p["net_full"],
            }
            for p in sorted(coh, key=lambda x: (x["entry_time"], x["position_id"]))
        ],
    }


def check_stale_klines(root, main_events: list[dict]) -> dict:
    """从原始 decisions.jsonl 独立复核 8 条静态缓存回退与 K 线网格槽位（区分两类分母）。"""
    root = Path(root)
    days = ["2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"]
    dec_by_proc = {}
    sym_kt_map = collections.defaultdict(set)
    all_kt_union = set()
    for d in days:
        p = root / "logs" / d[:7] / d / "decisions.jsonl"
        if not p.exists():
            continue
        with open(p, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if not line.strip():
                    continue
                r = json.loads(line)
                ts = r.get("timestamp") or 0
                kt = (r.get("kline") or {}).get("timestamp")
                if ts and W_ALL_LO <= ts < CUTOFF_TS:
                    k2 = (r.get("symbol"), int(ts))
                    if k2 not in dec_by_proc:
                        dec_by_proc[k2] = r
                if kt and W_ALL_LO <= kt < CUTOFF_TS and ts and ts < CUTOFF_TS:
                    sym_kt_map[r["symbol"]].add(int(kt))
                    all_kt_union.add(int(kt))
    m26 = json.loads((root / F01_F14_EXPECTED["F13"]["path"]).read_text(encoding="utf-8"))
    pool_post = sorted(m26["resolved_symbols"])
    exp_grid = list(range(W_ALL_LO, CUTOFF_TS - 900, 900))
    exp_set = set(exp_grid)
    expected_bars = len(pool_post) * len(exp_grid)
    present_bars = sum(len(sym_kt_map[s] & exp_set) for s in pool_post)
    missing_per_sym = {s: sorted(exp_set - sym_kt_map[s]) for s in pool_post if exp_set - sym_kt_map[s]}

    stale = []
    for r in dec_by_proc.values():
        kt = (r.get("kline") or {}).get("timestamp")
        if kt is None:
            continue
        lag_s = int(r["timestamp"]) - int(kt)
        if lag_s > 1200:
            stale.append((r, int(kt), lag_s))
    stale.sort(key=lambda x: (int(x[0]["timestamp"]), x[0]["symbol"]))
    lag_2dp = [round(lag_s / 60.0, 2) for _, _, lag_s in stale]
    lag_exact = [lag_s / 60.0 for _, _, lag_s in stale]
    actions = collections.Counter(r.get("action") for r, _, _ in stale)
    probe_direct = sum(actions[a] for a in ("PROBE", "DIRECT"))
    # 交叉核对 0 笔主账本仓位开在这些陈旧信号的 K 线时间戳上
    open_pos = aggregate_positions(main_events, "main")
    stale_signal_keys = {(r["symbol"], kt) for r, kt, _ in stale}
    hit_pos = [
        p["position_id"] for p in open_pos.values()
        if (p["symbol"], p["entry_time"]) in stale_signal_keys and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS
    ]
    return {
        "stale_rows_n": len(stale),
        "stale_rows_detail": [
            {
                "symbol": r["symbol"],
                "kline_ts": kt,
                "processing_ts": int(r["timestamp"]),
                "lag_minutes": round(lag_s / 60.0, 2),
                "action": r.get("action"),
                "score": r.get("score"),
            }
            for r, kt, lag_s in stale
        ],
        "lag_minutes_min": min(lag_2dp) if lag_2dp else None,
        "lag_minutes_max": max(lag_2dp) if lag_2dp else None,
        "lag_minutes_min_exact": min(lag_exact) if lag_exact else None,
        "lag_minutes_max_exact": max(lag_exact) if lag_exact else None,
        "lag_summary_range_minutes_integer": "2430–7710" if len(stale) == 8 else None,
        "lag_definition_note": "lag_minutes = (decisions.timestamp 处理墙钟 - kline.timestamp 开盘时间)/60，2dp 展示值 min=2430.17、max=7710.17（A 文本摘要四舍五入到分钟写 2430–7710）；若相对 bar 收盘各减 15 分钟",
        "stale_distinct_processing_timestamps_n": len({int(r["timestamp"]) for r, _, _ in stale}),
        "missing_symbol_bar_slots_n": sum(len(v) for v in missing_per_sym.values()),
        "per_symbol_missing_count": {s: len(v) for s, v in missing_per_sym.items()},
        "expected_symbol_bars": expected_bars,
        "present_fresh_symbol_bars": present_bars,
        "global_union_expected_grid_points": len(exp_grid),
        "global_union_distinct_kline_ts_present": len(all_kt_union & exp_set),
        "denominator_separation_note": (
            "两类分母严格分开：① 标的-bar 槽位分母 = 持续在池 17 标的 × 636 槽 = 10812，实际新鲜槽位 10804（缺失 8 个标的-bar 槽位）；"
            "② 市场 cycle/全局 K 线时间网格分母 = 636 个 15m 开盘时间并集点（实际并集覆盖 636/636，因同一缺失时刻其他正常标的仍产出该时刻 bar）。两者不可混用。"
        ),
        "action_counts": dict(sorted(actions.items())),
        "probe_or_direct_n": probe_direct,
        "trades_opened_on_stale_signals_n": len(hit_pos),
        "trades_opened_on_stale_signals_ids": hit_pos,
        "cross_check_method": "① 8 条陈旧行动作 0 PROBE/DIRECT；② 主账本 W_all 全部仓位 (symbol, entry_time) 与 8 条陈旧 (symbol, kline.timestamp) 交集为空（entry_time 与信号 bar 开盘对齐口径）",
        "passed": bool(
            len(stale) == 8 and expected_bars == 10812 and present_bars == 10804
            and len(exp_grid) == 636 and probe_direct == 0 and len(hit_pos) == 0
            and actions.get("NO_TRADE") == 7 and actions.get("WATCH") == 1
        ),
    }


def check_bridge(root, main_events: list[dict], w_block: dict, a_json: dict) -> dict:
    coh_pids = set(w_block["position_ids"])
    win_exit_legs = [r for r in main_events if r.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE") and W_ALL_LO < int(r["recorded_at"]) <= CUTOFF_TS]
    win_open_legs = [r for r in main_events if r.get("event") == "PAPER_OPEN" and W_ALL_LO < int(r["recorded_at"]) <= CUTOFF_TS]
    sum_nf_exit = sum(float(r.get("net_pnl_full") or 0.0) for r in win_exit_legs)
    sum_ec_exit = sum(float(r.get("entry_cost") or 0.0) for r in win_exit_legs)
    sum_close_only_exit = sum(float(r.get("net_pnl") or 0.0) for r in win_exit_legs)
    sum_open_cost = sum(float(r.get("fee") or 0.0) + float(r.get("slippage") or 0.0) for r in win_open_legs)
    delta_realized_from_legs = sum_close_only_exit - sum_open_cost
    bridge_rhs = sum_nf_exit + sum_ec_exit - sum_open_cost

    # 累计回放交叉核对 realized_pnl 增量
    def replay_realized(until_ts):
        tot = 0.0
        for r in main_events:
            if int(r["recorded_at"]) > until_ts:
                continue
            if r.get("event") == "PAPER_OPEN":
                tot -= float(r.get("fee") or 0.0) + float(r.get("slippage") or 0.0)
            elif r.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE"):
                tot += float(r.get("net_pnl") or 0.0)
        return tot

    delta_replay_cum = replay_realized(CUTOFF_TS) - replay_realized(W_ALL_LO)

    carry_legs = [r for r in win_exit_legs if r.get("position_id") not in coh_pids]
    qnt_legs = [r for r in carry_legs if str(r.get("symbol")).startswith("QNT")]
    other_legs = [r for r in carry_legs if not str(r.get("symbol")).startswith("QNT")]
    qnt_close_only = sum(float(r.get("net_pnl") or 0.0) for r in qnt_legs)
    other_close_only = sum(float(r.get("net_pnl") or 0.0) for r in other_legs)
    carry_close_only_sum = sum(float(r.get("net_pnl") or 0.0) for r in carry_legs)
    carry_net_full_sum = sum(float(r.get("net_pnl_full") or 0.0) for r in carry_legs)

    cohort_net_exact = float(w_block["net_exact"])
    gap_exact = delta_realized_from_legs - cohort_net_exact
    a_b = a_json["section2_ledger_closure_and_overall"]["main_realized_vs_cohort_bridge_decomposition"]
    res = {
        "cohort_net_exact_net_pnl_full": cohort_net_exact,
        "cohort_net_4dp": round(cohort_net_exact, 4),
        "delta_realized_by_recorded_at_exact": delta_realized_from_legs,
        "delta_realized_4dp": round(delta_realized_from_legs, 4),
        "delta_realized_window_rule": "W_ALL_LO < recorded_at <= CUTOFF_TS（与 A 一致）",
        "bridge_gap_exact": gap_exact,
        "bridge_gap_4dp": round(gap_exact, 4),
        "carry_in_exit_legs_count": len(carry_legs),
        "carry_in_exit_legs_close_only_net_pnl_sum_exact": carry_close_only_sum,
        "carry_in_exit_legs_net_pnl_full_sum_exact_NOT_for_close_only_bridge": carry_net_full_sum,
        "qnt_legs_n": len(qnt_legs),
        "qnt_two_legs_close_only_exact": qnt_close_only,
        "qnt_two_legs_close_only_4dp": round(qnt_close_only, 4),
        "other_three_legs_n": len(other_legs),
        "other_three_legs_close_only_exact": other_close_only,
        "other_three_legs_close_only_4dp": round(other_close_only, 4),
        "sum_exit_leg_net_pnl_full_in_window": sum_nf_exit,
        "sum_exit_leg_entry_cost_share_in_window": sum_ec_exit,
        "sum_exit_leg_close_only_net_pnl_in_window": sum_close_only_exit,
        "n_open_events_in_window_by_recorded_at": len(win_open_legs),
        "sum_open_cost_fee_slip_in_window": sum_open_cost,
        "identity_residual_bridge_rhs_minus_delta": bridge_rhs - delta_realized_from_legs,
        "cumulative_replay_minus_leg_sum_residual": delta_replay_cum - delta_realized_from_legs,
        "algebraic_closure_residual": (cohort_net_exact + carry_close_only_sum) - delta_realized_from_legs,
        "caliber_note": (
            "口径严格分列：cohort_net_* 为本窗新开仓 cohort 的全腿 net_pnl_full 合计；账本 realized_pnl 增量在 OPEN 时扣 fee+slippage、"
            "在 CLOSE/REDUCE 时加出场侧 close-only 的 net_pnl（不含建仓成本，建仓成本已在 OPEN 扣除），因此桥差必须对应 carry-in 出场腿的 close-only net_pnl 之和"
            "（QNT 两腿 close-only +25.2263 抵 VVV/UNI/HYPE 三腿 -5.8747 = +19.3516），绝不把 close-only 与 net_pnl_full 混加。"
        ),
        "a_reference": {
            "cohort": a_b["W_all_cohort_net_full_sum"],
            "delta_realized": a_b["main_delta_realized_by_recorded_at"],
            "gap": a_b["delta_realized_minus_cohort_net_4dp_diff"],
            "qnt": a_b["carry_in_qnt_close_only_4dp"],
            "other3": a_b["carry_in_other3_close_only_4dp"],
        },
    }
    res["passed"] = bool(
        res["cohort_net_4dp"] == -62.7701
        and res["delta_realized_4dp"] == -43.4185
        and res["bridge_gap_4dp"] == 19.3516
        and res["qnt_two_legs_close_only_4dp"] == 25.2263
        and res["other_three_legs_close_only_4dp"] == -5.8747
        and abs(res["algebraic_closure_residual"]) < 1e-4
        and abs(res["identity_residual_bridge_rhs_minus_delta"]) < 1e-9
        and abs(res["cumulative_replay_minus_leg_sum_residual"]) < 1e-9
        and len(qnt_legs) == 2 and len(other_legs) == 3
    )
    return res


def check_h4_and_ab(root, a_json: dict) -> dict:
    root = Path(root)
    cj = json.loads((root / F01_F14_EXPECTED["F02"]["path"]).read_text(encoding="utf-8"))
    scen = cj["counterfactual_scenarios_W_all"]
    m_fill = scen["H4_early_be_1r__paper_stop_exact_legacy_order"]
    s_fill = scen["H4_early_be_1r__tp_first_and_open_gap_stress"]
    ab_nm = a_json["section6_counterfactual_and_mechanism_audit"]["ab_mechanism_audit"]["pairing_results"]["W_all_NON_MIRROR__W_all"]

    # 独立从原始 AB 账本腿重算非镜像配对与零差对数
    abl_ev, _ = load_ledger_events(root, ("paper_ab", "legacy"), CUTOFF_TS)
    abt_ev, _ = load_ledger_events(root, ("paper_ab", "trend_capture"), CUTOFF_TS)
    p_abl = aggregate_positions(abl_ev, "ab_legacy")
    p_abt = aggregate_positions(abt_ev, "ab_trend_capture")
    a_nm = [p for p in p_abl.values() if p["closed"] and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS and p["channel"] != "mirror_ab_sample"]
    b_nm = {(p["symbol"], p["entry_time"], p["side"]): p for p in p_abt.values() if p["closed"] and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS and p["channel"] != "mirror_ab_sample"}
    diffs = []
    for p in a_nm:
        q = b_nm.get((p["symbol"], p["entry_time"], p["side"]))
        if q is not None:
            diffs.append(q["net_full"] - p["net_full"])
    indep_zero = sum(1 for d in diffs if abs(d) <= 1e-9)

    def pick_h4(d):
        return {
            "label": d["label"],
            "control_arm": d["control_arm"],
            "candidate_arm": d["candidate_arm"],
            "n_pairs": d["n_pairs"],
            "baseline_sum": d["baseline_sum"],
            "candidate_sum": d["candidate_sum"],
            "sum_diff": d["sum_diff"],
            "mean_diff": d["mean_diff"],
            "ci95_diff": d["ci95_diff"],
        }

    out = {
        "descriptive_only": True,
        "confirmatory_holm_evaluated": False,
        "interpretation_tag": "DESCRIPTIVE_NON_CONFIRMATORY_ONLY —— 不计算、不触发 v2 正式 H1/H4/H5 Holm p_adj 确认性裁决",
        "h4_main_fill": pick_h4(m_fill),
        "h4_stress_fill": pick_h4(s_fill),
        "fill_assumption_note": (
            "主 fill = paper_stop_exact_legacy_order（纸面止损价 stop_price 精确成交 + legacy 先止损后 TP 顺序）；"
            "压力 fill = tp_first_and_open_gap_stress（同 bar 同时触及时 TP 先触/开盘跳空穿越止损压力顺序与 gap 成交假设）。"
            "两者方向结论相反（主 fill sum_diff=-10.9053，压力 fill sum_diff=+3.4075），按任务书 §5.5 属 NOT_ESTABLISHED，且仅描述非确认性。"
        ),
        "simulator_vs_book_note": {
            "simulator_control_baseline_sum": m_fill["baseline_sum"],
            "book_w_all_net": -62.7701,
            "simulator_baseline_minus_book": round(m_fill["baseline_sum"] - (-62.77005875151046), 4),
            "reason": "离线 exit_sim 未实现象限防御 Q3/Q4_DEFENSIVE 动态减仓/平仓规则，模拟器 control baseline（-61.3970）不同于账本 book cohort（-62.7701）；同臂对比用模拟器内 control 基准。",
        },
        "ab_non_mirror_pairs": ab_nm["n_paired"],
        "ab_non_mirror_zero_diff_pairs": ab_nm["concentration"]["zero_diffs_count"],
        "ab_non_mirror_sum_diff": ab_nm["sum_diff"],
        "ab_non_mirror_independent_recompute": {
            "ab_legacy_non_mirror_n": len(a_nm),
            "ab_trend_capture_non_mirror_n": len(b_nm),
            "paired_n": len(diffs),
            "zero_diff_n": indep_zero,
            "sum_diff_4dp": round(sum(diffs), 4),
            "matches_a_json": len(diffs) == 21 and indep_zero == 14 and round(sum(diffs), 4) == ab_nm["sum_diff"],
        },
    }
    out["passed"] = bool(
        out["ab_non_mirror_pairs"] == 21 and out["ab_non_mirror_zero_diff_pairs"] == 14
        and out["ab_non_mirror_independent_recompute"]["matches_a_json"]
        and abs(m_fill["baseline_sum"] - (-61.397)) < 1e-6
    )
    return out


def run_baseline_reproduction(root, *, run_isolated_reruns=True, out_path=None, rerun_timeout: float = 300.0, rerun_fn=None) -> dict:
    from scripts.analysis.opt20270101.reason_provenance_audit import compute_reason_provenance

    root = Path(root).resolve()
    hash_checks = check_f01_f14_hashes(root)
    non_f10_ok = all(r["working_tree_matches_expected"] for r in hash_checks if r["id"] != "F10")
    f10_rec = next(r for r in hash_checks if r["id"] == "F10")
    f10_ok = (
        f10_rec["working_tree_matches_expected"] is False
        and f10_rec["sealed_git_blob_sha256_verified"] is True
        and f10_rec["classify_cost_headroom_ast_identical"] is True
        and f10_rec["verification_status"] == "SEALED_BLOB_VERIFIED_WITH_DOCUMENTED_LOCAL_FIX"
    )
    crit_val = criterion_hash()

    a_json = json.loads((root / F01_F14_EXPECTED["F01"]["path"]).read_text(encoding="utf-8"))
    w_block, coh = rebuild_w_all(root, a_json)
    _cr_rows, _cr_summary, class_rows_by_pid = compute_reason_provenance(root)
    le_block = build_loss_engines(a_json, coh, class_rows_by_pid)
    main_events, _ = load_ledger_events(root, (), CUTOFF_TS, main_filter=True)
    stale_block = check_stale_klines(root, main_events)
    stale_ok = bool(
        stale_block["stale_rows_n"] == 8
        and stale_block["expected_symbol_bars"] == 10812
        and stale_block["present_fresh_symbol_bars"] == 10804
        and stale_block["global_union_expected_grid_points"] == 636
        and stale_block["action_counts"].get("NO_TRADE") == 7
        and stale_block["action_counts"].get("WATCH") == 1
        and stale_block["probe_or_direct_n"] == 0
        and stale_block["trades_opened_on_stale_signals_n"] == 0
        and stale_block["lag_minutes_min"] == 2430.17
        and stale_block["lag_minutes_max"] == 7710.17
    )
    stale_block["passed"] = stale_ok
    bridge_block = check_bridge(root, main_events, w_block, a_json)
    h4_block = check_h4_and_ab(root, a_json)

    if run_isolated_reruns:
        try:
            if rerun_fn is None:
                rr_block = run_isolated_reruns_fn(root, timeout=rerun_timeout)
            else:
                try:
                    rr_block = rerun_fn(root, timeout=rerun_timeout)
                except TypeError:
                    rr_block = rerun_fn(root)
        except subprocess.TimeoutExpired as exc:
            rr_block = {
                "executed": True,
                "status": "FAIL",
                "passed": False,
                "error": "TIMEOUT",
                "timeout_s": rerun_timeout,
                "detail": str(exc),
                "protected_outputs_untouched": False,
            }
    else:
        rr_block = {"executed": False, "status": "NOT_RUN", "passed": None, "reason": "run_isolated_reruns=False / --skip-reruns（调用方显式跳过）"}

    protected_check = check_protected_paths_clean(root)
    non_rerun_core_pass = bool(
        non_f10_ok and f10_ok and crit_val == EXPECTED_CRITERION_HASH
        and w_block["passed"] and le_block["four_non_winner_buckets_cover_15_only"] and le_block["all_23_unique_assignment"]
        and stale_block["passed"] and bridge_block["passed"] and h4_block["passed"]
        and protected_check["clean"]
    )
    if not run_isolated_reruns:
        core_pass = False
        status = "NOT_RUN"
        detail_status = "BASELINE_REPRODUCTION_RERUNS_NOT_RUN"
    elif non_rerun_core_pass and bool(rr_block.get("passed")) and rr_block.get("protected_outputs_untouched") is True:
        core_pass = True
        status = "BASELINE_REPRODUCED"
        detail_status = "ALL_CORE_CHECKS_AND_ISOLATED_RERUNS_PASSED"
    else:
        core_pass = False
        status = "BASELINE_REPRODUCTION_FAIL"
        detail_status = "BASELINE_REPRODUCTION_CORE_CHECK_FAILED"
    rep = {
        "report_id": "20270101_task1_baseline_reproduction",
        "baseline_status": status,
        "detail_status": detail_status,
        "core_pass": core_pass,
        "non_rerun_core_checks_pass": non_rerun_core_pass,
        "orders_submitted": 0,
        "exchange_mutation_enabled": False,
        "vps_restarted": False,
        "network_access_performed": False,
        "pnl_caliber": "net_pnl_full",
        "protected_paths_zero_diff_vs_5aa9a8f": not protected_check["diff_vs_base_paths"],
        "protected_paths_clean_including_uncommitted": protected_check["clean"],
        "protected_paths_check": protected_check,
        "f01_f14_hash_checks": hash_checks,
        "f10_hash_policy_passed": f10_ok,
        "non_f10_13_hashes_all_matched": non_f10_ok,
        "criterion_hash": crit_val,
        "criterion_hash_expected": EXPECTED_CRITERION_HASH,
        "criterion_hash_matches": crit_val == EXPECTED_CRITERION_HASH,
        "isolated_reruns": rr_block,
        "w_all_independent_rebuild": w_block,
        "loss_engines": le_block,
        "stale_kline_baseline": stale_block,
        "bridge_check": bridge_block,
        "h4_and_ab_descriptive": h4_block,
    }
    if out_path is not None:
        write_json_lf(out_path, rep)
    return rep


# 别名避免参数名遮蔽模块级函数
run_isolated_reruns_fn = run_isolated_reruns


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="20270101 Task 1 基线复现（离线只读，A/C 重跑写临时目录）")
    ap.add_argument("--root", default=str(_REPO_ROOT))
    ap.add_argument("--out", default=None)
    ap.add_argument("--skip-reruns", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    out = Path(args.out).resolve() if args.out else root / DEFAULT_OUT_REL
    rep = run_baseline_reproduction(root, run_isolated_reruns=not args.skip_reruns, out_path=out)
    print(json.dumps({
        "baseline_status": rep["baseline_status"],
        "detail_status": rep["detail_status"],
        "out": str(out),
        "reruns_executed": rep["isolated_reruns"]["executed"],
        "unexpected_diff_paths": rep["isolated_reruns"].get("a_diff", {}).get("unexpected_diff_paths") if rep["isolated_reruns"]["executed"] else None,
    }, ensure_ascii=False))
    if rep["baseline_status"] == "BASELINE_REPRODUCED":
        return 0
    if rep["baseline_status"] == "NOT_RUN":
        return 3
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
