#!/usr/bin/env python
"""第二轮独立验证（任务书 §18.1）：独立进程重新读 manifest/JSON/报告并重算 SHA-256。

不调用第一轮内存对象、不复用第一轮计算结果；所有判断来自磁盘文件与原始日志重算。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from scripts.analysis.opt20261220.common import (  # noqa: E402
    RESTART_TS,
    canonical_json,
    sha256_bytes,
    sha256_file,
    window_positions,
)


def verify_run(run_dir: str) -> dict[str, Any]:
    problems: list[str] = []
    result_path = os.path.join(run_dir, "result.json")
    sha_path = os.path.join(run_dir, "result.sha256")
    if not os.path.exists(result_path):
        return {"status": "FAIL", "problems": ["result.json missing"]}
    result = json.load(open(result_path, encoding="utf-8"))
    run_id = result.get("run_id")
    manifest_lines = []
    if os.path.exists(sha_path):
        for line in open(sha_path, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            digest, name = line.split(None, 1)
            manifest_lines.append((digest, name.strip()))
    else:
        problems.append("result.sha256 missing")

    file_checks = []
    for digest, name in manifest_lines:
        path = os.path.join(run_dir, name)
        if not os.path.exists(path):
            problems.append(f"missing_artifact:{name}")
            file_checks.append({"file": name, "status": "MISSING"})
            continue
        actual = sha256_file(path)
        ok = actual == digest
        run_id_ok = True
        if name.endswith(".json"):
            try:
                payload = json.load(open(path, encoding="utf-8"))
                run_id_ok = payload.get("run_id") == run_id
            except (OSError, ValueError):
                run_id_ok = False
        if not ok:
            problems.append(f"sha256_mismatch:{name}")
        if not run_id_ok:
            problems.append(f"run_id_mismatch:{name}")
        file_checks.append({"file": name, "status": "MATCH" if (ok and run_id_ok) else "CONFLICT",
                            "sha256_match": ok, "run_id_match": run_id_ok})

    # 从原始日志独立重算关键数字（不读第一轮产物）
    positions, stats = window_positions()
    gross = sum(float(p.get("gross", 0.0)) for p in positions)
    cost = sum(float(p.get("fees", 0.0)) for p in positions)
    net = sum(float(p.get("net_full", 0.0)) for p in positions)
    blocks = {f"{p.get('symbol')}|{p.get('entry_utc_day')}" for p in positions}
    recomputed = {
        "n_closed": len(positions),
        "n_pre_restart_closed": stats["pre_restart_closed"],
        "gross": round(gross, 4),
        "cost": round(cost, 4),
        "net_raw": round(net, 6),
        "n_clusters": len(blocks),
    }
    expected = {
        "n_closed": result.get("n_closed"),
        "n_pre_restart_closed": result.get("n_pre_restart_closed"),
        "gross": 60.65,
        "cost": 60.41,
        "net_raw": 0.2468,
        "n_clusters": result.get("n_clusters"),
    }
    for key in ("n_closed", "n_pre_restart_closed", "n_clusters"):
        if recomputed[key] != expected[key]:
            problems.append(f"recompute_mismatch:{key}:{recomputed[key]}!={expected[key]}")
    for key, tol in (("gross", 0.01), ("cost", 0.01), ("net_raw", 0.001)):
        if abs(recomputed[key] - expected[key]) > tol:
            problems.append(f"recompute_mismatch:{key}:{recomputed[key]}!={expected[key]}")

    # 读回 result.json 的 artifacts 数组与 result.sha256 对账
    artifacts = result.get("artifacts") or []
    sha_map = {name: digest for digest, name in manifest_lines}
    for a in artifacts:
        name = a.get("path")
        if sha_map.get(name) != a.get("sha256"):
            problems.append(f"artifact_array_mismatch:{name}")
    output_manifest_hash = sha256_bytes(
        canonical_json([{"path": a.get("path"), "sha256": a.get("sha256")} for a in artifacts]).encode("utf-8")
    )
    if output_manifest_hash != result.get("output_manifest_hash"):
        problems.append("output_manifest_hash_mismatch")

    # 负控是否全部变红（从磁盘文件重读）
    nc_path = os.path.join(run_dir, "negative_controls.json")
    nc_ok = False
    if os.path.exists(nc_path):
        nc = json.load(open(nc_path, encoding="utf-8"))
        nc_ok = all(c.get("observed_red") for c in nc.get("cases", [])) and bool(nc.get("cases"))
    if not nc_ok:
        problems.append("negative_controls_not_all_red")

    return {
        "status": "PASS" if not problems else "FAIL",
        "run_id": run_id,
        "verified_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "checked_at_ts": RESTART_TS,
        "files_checked": len(file_checks),
        "file_checks": file_checks,
        "recomputed_from_raw_logs": recomputed,
        "negative_controls_all_red": nc_ok,
        "problems": problems,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args()
    report = verify_run(args.run_dir)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
