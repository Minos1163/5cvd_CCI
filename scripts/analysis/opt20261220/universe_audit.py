"""Universe / 交易池版本治理与逐笔池内校验（任务书 §7）。"""
from __future__ import annotations

import glob
import json
import os
import sys
from typing import Any, Mapping, Sequence

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    from .common import LOG_DIRS, RESTART_TS, WINDOW_12_12_END_TS, canonical_json, sha256_bytes
except ImportError:
    from common import LOG_DIRS, RESTART_TS, WINDOW_12_12_END_TS, canonical_json, sha256_bytes  # type: ignore[no-redef]


def members_hash(symbols: Sequence[str]) -> str:
    return sha256_bytes(canonical_json(sorted(str(s) for s in symbols)).encode("utf-8"))


def load_window_manifests(
    log_dirs: Sequence[str] | None = None,
    *,
    window_end_ts: int = WINDOW_12_12_END_TS,
) -> list[dict[str, Any]]:
    import datetime as _dt

    end_iso = _dt.datetime.fromtimestamp(int(window_end_ts), tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    dirs = list(log_dirs or LOG_DIRS)
    manifests: list[dict[str, Any]] = []
    for d in dirs:
        for path in sorted(glob.glob(os.path.join(d, "run_manifest-*.json"))):
            try:
                payload = json.load(open(path, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            # 窗口封口：started_at_utc 在上界之后的 manifest 属于后续窗口，不计入本窗口池版本审计
            if str(payload.get("started_at_utc") or "") >= end_iso:
                continue
            payload["_path"] = os.path.relpath(path, _ROOT).replace("\\", "/")
            manifests.append(payload)
    return manifests


def audit_trades_against_universe(
    positions: Sequence[Mapping[str, Any]],
    *,
    pool_symbols: Sequence[str],
    window_start_ts: int = RESTART_TS,
) -> dict[str, Any]:
    pool = sorted(str(s) for s in pool_symbols)
    pool_set = set(pool)
    out_rows = []
    mismatches = []
    for p in positions:
        symbol = str(p.get("symbol"))
        entry = p.get("entry_time")
        in_pool = symbol in pool_set
        after_start = entry is not None and int(entry) >= int(window_start_ts)
        row = {
            "position_id": p.get("position_id"),
            "symbol": symbol,
            "entry_time": entry,
            "in_pool": in_pool,
            "after_window_start": after_start,
            "status": "OK" if (in_pool and after_start) else "UNIVERSE_MISMATCH",
        }
        out_rows.append(row)
        if not (in_pool and after_start):
            mismatches.append(row)
    return {
        "pool_size": len(pool),
        "pool_members_hash": members_hash(pool),
        "n_trades": len(out_rows),
        "n_in_pool": sum(1 for r in out_rows if r["in_pool"]),
        "n_after_window_start": sum(1 for r in out_rows if r["after_window_start"]),
        "mismatches": mismatches,
        "rows": out_rows,
        "status": "PASS" if not mismatches else "FAIL",
        "reason_code": "UNIVERSE_OK" if not mismatches else "UNIVERSE_MISMATCH",
    }


def build_universe_audit(
    positions: Sequence[Mapping[str, Any]],
    *,
    manifest_path: str | None = None,
    log_dirs: Sequence[str] | None = None,
) -> dict[str, Any]:
    manifests = load_window_manifests(log_dirs)
    if manifest_path is None:
        # 窗口起点的 manifest：started_at_utc 最早的那份
        manifest_path = None
        target = None
        for m in manifests:
            started = str(m.get("started_at_utc") or "")
            if target is None or (started and started < target):
                target = started
                manifest_path = os.path.join(_ROOT, m["_path"])
    if not manifest_path or not os.path.exists(manifest_path):
        return {
            "status": "NOT_RUN",
            "reason_code": "UNIVERSE_MANIFEST_MISSING",
            "manifest_path": manifest_path,
            "manifests_in_window": len(manifests),
        }
    manifest = json.load(open(manifest_path, encoding="utf-8"))
    pool = list(manifest.get("resolved_symbols") or [])
    hysteresis = manifest.get("universe_hysteresis") or {}
    versions = sorted({str(m.get("universe_version")) for m in manifests if m.get("universe_version")})
    hashes = sorted({members_hash(m.get("resolved_symbols") or []) for m in manifests})
    trades_audit = audit_trades_against_universe(positions, pool_symbols=pool)
    multi_pool = len(versions) > 1 or len(hashes) > 1
    status = trades_audit["status"]
    reason = trades_audit["reason_code"]
    if multi_pool:
        status = "FAIL"
        reason = "MULTI_POOL_IN_WINDOW"
    return {
        "status": status,
        "reason_code": reason,
        "manifest_path": os.path.relpath(manifest_path, _ROOT).replace("\\", "/") if os.path.isabs(manifest_path) else manifest_path,
        "manifest_run_id": manifest.get("run_id"),
        "started_at_utc": manifest.get("started_at_utc"),
        "universe_version": manifest.get("universe_version"),
        "universe_members_hash": trades_audit["pool_members_hash"],
        "resolved_symbols": sorted(pool),
        "hysteresis": {
            "applied": hysteresis.get("applied"),
            "band_active": hysteresis.get("band_active"),
            "min_quote_volume_24h": hysteresis.get("min_quote_volume_24h"),
            "min_quote_volume_retain_24h": hysteresis.get("min_quote_volume_retain_24h"),
            "retained_by_band": hysteresis.get("retained_by_band") or [],
            "dropped": hysteresis.get("dropped") or [],
            "previous_pool_size": hysteresis.get("previous_pool_size"),
        },
        "manifests_in_window": len(manifests),
        "distinct_universe_versions_in_window": versions,
        "distinct_members_hashes_in_window": hashes,
        "multi_pool_in_window": multi_pool,
        "trade_check": trades_audit,
        "cross_window_comparability": "NOT_COMPARABLE_WITH_12_05_OR_12_10",
        "out_of_pool_existing_positions_policy": "存量仓位单列追踪退出，不因池剔除自动平仓",
    }
