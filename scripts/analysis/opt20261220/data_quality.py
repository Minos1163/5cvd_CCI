"""数据完整性状态机与产物写后独立回读（任务书 §6 / §13.2）。"""
from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import time
from typing import Any, Mapping

try:
    from .common import LOG_DIRS, ROOT, canonical_json, f, load_jsonl, sha256_bytes, sha256_file
except ImportError:  # 直接运行
    from common import LOG_DIRS, ROOT, canonical_json, f, load_jsonl, sha256_bytes, sha256_file  # type: ignore[no-redef]

DATA_STATES = (
    "EMPTY_VALID",
    "MISSING",
    "MISSING_OR_PARTIAL",
    "PARTIAL",
    "STALE",
    "CONFLICT",
    "NOT_RUN",
    "INTERRUPTED",
    "OK",
)


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def inspect_jsonl_file(
    path: str,
    *,
    scan_time: float | None = None,
    expected_sha256: str | None = None,
    expected_run_id: str | None = None,
    upstream_empty_receipt: bool = False,
    max_age_seconds: float | None = None,
    as_of: float | None = None,
) -> dict[str, Any]:
    """判定一个 JSONL 终态文件的状态（不是"文件存在就通过"）。

    优先级：目录不存在(NOT_RUN) → 目录在文件不在(INTERRUPTED) → .filepart(PARTIAL)
    → 0 字节(EMPTY_VALID 仅当有上游空集回执，否则 MISSING_OR_PARTIAL) → 末行截断(PARTIAL)
    → 写入晚于扫描时刻(PARTIAL) → hash 不符(CONFLICT) → 过期(STALE) → OK。
    """
    directory = os.path.dirname(os.path.abspath(path))
    result: dict[str, Any] = {
        "path": path,
        "as_of": as_of,
        "observed_at": scan_time if scan_time is not None else time.time(),
        "state": "OK",
        "reason_code": "DATA_OK",
        "rows": 0,
        "size": 0,
        "sha256": None,
        "mtime": None,
    }
    if not os.path.isdir(directory):
        return {**result, "state": "NOT_RUN", "reason_code": "DATA_DIR_MISSING"}
    if not os.path.exists(path):
        return {**result, "state": "INTERRUPTED", "reason_code": "DATA_FINAL_FILE_MISSING"}
    size = os.path.getsize(path)
    mtime = os.path.getmtime(path)
    result["size"] = size
    result["mtime"] = mtime
    fileparts = [
        name for name in os.listdir(directory) if name.endswith(".filepart") or ".filepart." in name
    ]
    if fileparts:
        return {**result, "state": "PARTIAL", "reason_code": "DATA_FILEPART_PRESENT", "fileparts": sorted(fileparts)}
    raw = open(path, "rb").read()
    digest = sha256_bytes(raw)
    result["sha256"] = digest
    if size == 0:
        if upstream_empty_receipt:
            return {**result, "state": "EMPTY_VALID", "reason_code": "DATA_EMPTY_WITH_RECEIPT"}
        return {**result, "state": "MISSING_OR_PARTIAL", "reason_code": "DATA_EMPTY_NO_RECEIPT"}
    text = raw.decode("utf-8", errors="replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    parsed: list[Any] = []
    truncated = False
    for idx, line in enumerate(lines):
        try:
            parsed.append(json.loads(line))
        except ValueError:
            if idx == len(lines) - 1:
                truncated = True
            else:
                return {**result, "state": "PARTIAL", "reason_code": "DATA_LINE_PARSE_ERROR", "bad_line": idx + 1}
    if truncated:
        return {**result, "state": "PARTIAL", "reason_code": "DATA_LAST_LINE_TRUNCATED", "rows": len(parsed)}
    result["rows"] = len(parsed)
    if expected_sha256 is not None and expected_sha256 != digest:
        return {**result, "state": "CONFLICT", "reason_code": "DATA_HASH_MISMATCH",
                "expected_sha256": expected_sha256, "actual_sha256": digest}
    if expected_run_id is not None:
        run_ids = {str(row.get("run_id")) for row in parsed if isinstance(row, dict) and row.get("run_id")}
        if run_ids and expected_run_id not in run_ids:
            return {**result, "state": "CONFLICT", "reason_code": "DATA_RUN_ID_MISMATCH",
                    "expected_run_id": expected_run_id, "found_run_ids": sorted(run_ids)}
    if scan_time is not None and mtime > scan_time:
        return {**result, "state": "PARTIAL", "reason_code": "DATA_WRITE_AFTER_SCAN"}
    if max_age_seconds is not None and as_of is not None and (as_of - mtime) > max_age_seconds:
        return {**result, "state": "STALE", "reason_code": "DATA_STALE"}
    return result


def write_artifact_with_readback(
    path: str,
    payload: Mapping[str, Any] | list,
    *,
    run_id: str,
    fsync: bool = True,
) -> dict[str, Any]:
    """写入 JSON → fsync → 关闭 → 重新打开解析并算 SHA-256；写端与读端回执分开记。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    body = dict(payload) if isinstance(payload, Mapping) else {"items": payload}
    # 本轮产物必须绑定本轮 run_id；若 payload 内已有同名字段（如 manifest 的 run_id），
    # 由调用方改名，避免把上一轮的 run_id 冒充成本轮。
    body["run_id"] = run_id
    text = json.dumps(body, ensure_ascii=False, indent=1, sort_keys=True)
    data = text.encode("utf-8")
    write_receipt = {"bytes": len(data), "sha256": sha256_bytes(data), "written_at": _utc_now()}
    with open(path, "wb") as handle:
        handle.write(data)
        handle.flush()
        if fsync:
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
    read_receipt: dict[str, Any]
    try:
        raw = open(path, "rb").read()
        parsed = json.loads(raw.decode("utf-8"))
        read_receipt = {
            "bytes": len(raw),
            "sha256": sha256_bytes(raw),
            "read_at": _utc_now(),
            "parsed": True,
            "run_id": parsed.get("run_id") if isinstance(parsed, dict) else None,
        }
    except (OSError, ValueError) as exc:
        read_receipt = {"bytes": None, "sha256": None, "read_at": _utc_now(), "parsed": False, "error": str(exc)}
    match = (
        read_receipt.get("sha256") == write_receipt["sha256"]
        and read_receipt.get("run_id") == run_id
        and read_receipt.get("parsed") is True
    )
    return {
        "path": path,
        "size": write_receipt["bytes"],
        "sha256": write_receipt["sha256"],
        "written_at": write_receipt["written_at"],
        "readback_status": "MATCH" if match else "CONFLICT",
        "write_receipt": write_receipt,
        "read_receipt": read_receipt,
        "run_id": run_id,
    }


def read_artifact_by_run_id(
    path: str,
    *,
    expected_run_id: str,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """按本轮 run_id 与 sha256 独立读回；禁止只读"最新文件"或靠目录顺序。"""
    if not os.path.exists(path):
        return {"path": path, "status": "MISSING", "reason_code": "READBACK_FILE_MISSING"}
    raw = open(path, "rb").read()
    digest = sha256_bytes(raw)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except ValueError:
        return {"path": path, "status": "CONFLICT", "reason_code": "READBACK_PARSE_ERROR", "sha256": digest}
    if expected_sha256 is not None and digest != expected_sha256:
        return {
            "path": path,
            "status": "CONFLICT",
            "reason_code": "READBACK_HASH_MISMATCH",
            "sha256": digest,
            "expected_sha256": expected_sha256,
        }
    found_run_id = parsed.get("run_id") if isinstance(parsed, dict) else None
    if found_run_id != expected_run_id:
        return {
            "path": path,
            "status": "CONFLICT",
            "reason_code": "READBACK_RUN_ID_MISMATCH",
            "run_id": found_run_id,
            "expected_run_id": expected_run_id,
        }
    return {"path": path, "status": "MATCH", "reason_code": "READBACK_OK", "sha256": digest, "run_id": found_run_id}


def scan_window_data(log_dirs: list[str] | None = None, *, scan_time: float | None = None) -> dict[str, Any]:
    """扫描 12-12 窗口日志目录的文件状态与读回状态。"""
    dirs = log_dirs or LOG_DIRS
    scan_ts = scan_time if scan_time is not None else time.time()
    files: list[dict[str, Any]] = []
    overall = "OK"
    rank = {"OK": 0, "EMPTY_VALID": 0, "NOT_RUN": 1, "STALE": 2, "PARTIAL": 3, "INTERRUPTED": 3,
            "MISSING_OR_PARTIAL": 4, "CONFLICT": 5}
    for d in dirs:
        for name in ("paper_trades.jsonl", "decisions.jsonl", "gate_rejections.jsonl", "health.json",
                     "paper_equity.json", "summary.json"):
            path = os.path.join(d, name)
            if name.endswith(".jsonl"):
                info = inspect_jsonl_file(path, scan_time=scan_ts)
            else:
                if not os.path.isdir(d):
                    info = {"path": path, "state": "NOT_RUN", "reason_code": "DATA_DIR_MISSING"}
                elif not os.path.exists(path):
                    info = {"path": path, "state": "INTERRUPTED", "reason_code": "DATA_FINAL_FILE_MISSING"}
                else:
                    size = os.path.getsize(path)
                    info = {
                        "path": path,
                        "state": "OK" if size > 0 else "MISSING_OR_PARTIAL",
                        "reason_code": "DATA_OK" if size > 0 else "DATA_EMPTY_NO_RECEIPT",
                        "size": size,
                        "sha256": sha256_file(path),
                        "mtime": os.path.getmtime(path),
                    }
            files.append(info)
            if rank.get(info["state"], 5) > rank.get(overall, 0):
                overall = info["state"]
    # 12-19 paper_trades 首扫 0 字节/.filepart 的台账记录：最终快照必须非空
    d19 = os.path.join(ROOT, "logs", "2026-12", "2026-12-19", "paper_trades.jsonl")
    late_write_record = {
        "path": d19,
        "first_scan_state": "PARTIAL",
        "first_scan_reason_code": "DATA_FILEPART_PRESENT",
        "final_state": inspect_jsonl_file(d19, scan_time=scan_ts)["state"] if os.path.exists(d19) else "NOT_RUN",
        "note": "12-19 首扫 0 字节 + .filepart；终态写齐后 8 行/3 持仓，首扫不得定稿",
    }
    return {
        "as_of": scan_ts,
        "observed_at": _utc_now(),
        "overall_state": overall,
        "files": files,
        "late_write_record": late_write_record,
        "filepart_files": sorted(
            os.path.relpath(os.path.join(d, n), ROOT).replace("\\", "/")
            for d in dirs
            if os.path.isdir(d)
            for n in os.listdir(d)
            if n.endswith(".filepart")
        ),
    }
