from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.observability.cost_caliber import COST_CALIBER_VERSION, cost_caliber_hash
from src.observability.criterion_registry import CRITERION_VERSION, criterion_hash
from src.signals.entry_chain_config import load_entry_chain_config

#: health.json v2 必填字段与类型（fail-closed：缺失或类型不对即判失败）。
HEALTH_REQUIRED_FIELDS: dict[str, type | tuple[type, ...]] = {
    "schema_version": int,
    "mode": str,
    "symbols": list,
    "orders_submitted": int,
    "exchange_mutation_enabled": bool,
    "data_health": str,
    "timestamp": int,
    "run_id": (str, type(None)),
    "run_status": str,
    "result_hash": (str, type(None)),
    "readback_status": str,
    "cost_headroom": (int, float, type(None)),
    "cost_state": str,
    "cost_caliber": str,
    "cost_caliber_hash": str,
    "strategy_verdict": str,
    "n_trades": (int, type(None)),
    "n_clusters": (int, type(None)),
    "n_eff": (int, float, type(None)),
    "ci_lower": (int, float, type(None)),
    "ci_upper": (int, float, type(None)),
    "data_status": str,
    "as_of": int,
    "snapshot_hash": (str, type(None)),
    "manifest_hash": (str, type(None)),
    "universe_version": (str, type(None)),
    "universe_members_hash": str,
    "criterion_version": str,
    "criterion_hash": str,
    "last_true_red_at": (int, float, type(None)),
    "consecutive_green_count": int,
}

#: 这些状态不允许被当作"正常"放过。
FAIL_CLOSED_STATES = frozenset({"UNKNOWN", "CONFLICT", "STALE", "PARTIAL", "MISSING_OR_PARTIAL", "NOT_RUN"})


def validate_health_payload(payload: dict, *, allow_not_run_cost: bool = False) -> list[str]:
    """返回缺失/不合规项；空列表才算通过。

    `allow_not_run_cost=True` 只用于校验"运行期刚写出的 health.json 结构"——
    此时 `cost_state="NOT_RUN"` 是诚实占位；作为验收输入（默认）时一律 fail-closed。
    """
    problems: list[str] = []
    if not isinstance(payload, dict):
        return ["health.json 不是 JSON 对象"]
    for key, expected_type in HEALTH_REQUIRED_FIELDS.items():
        if key not in payload:
            problems.append(f"missing_field:{key}")
            continue
        value = payload[key]
        # bool 是 int 子类：数值字段不允许 bool 混入
        if expected_type is int and isinstance(value, bool):
            problems.append(f"wrong_type:{key}:bool")
            continue
        if not isinstance(value, expected_type):
            problems.append(f"wrong_type:{key}:{type(value).__name__}")
    if payload.get("exchange_mutation_enabled") is not False:
        problems.append("exchange_mutation_enabled_not_false")
    if payload.get("orders_submitted") != 0:
        problems.append("orders_submitted_nonzero")
    if payload.get("mode") != "dry_run":
        problems.append("mode_not_dry_run")
    if payload.get("cost_caliber") != COST_CALIBER_VERSION:
        problems.append("cost_caliber_version_mismatch")
    if payload.get("cost_caliber_hash") != cost_caliber_hash():
        problems.append("cost_caliber_hash_mismatch")
    if payload.get("criterion_version") != CRITERION_VERSION:
        problems.append("criterion_version_mismatch")
    if payload.get("criterion_hash") != criterion_hash():
        problems.append("criterion_hash_mismatch")
    if payload.get("readback_status") != "MATCH":
        problems.append("readback_not_match")
    fail_closed_states = FAIL_CLOSED_STATES - ({"NOT_RUN"} if allow_not_run_cost else set())
    if payload.get("cost_state") in fail_closed_states:
        problems.append(f"cost_state_fail_closed:{payload.get('cost_state')}")
    return problems


def run_cost_gate(window: str) -> dict:
    from scripts.analysis.cost_headroom import window_cost_headroom

    report = window_cost_headroom(window, root=str(ROOT), n_boot=4000, seed=42)
    return {
        "window": window,
        "status": report["status"],
        "passes": bool(report["passes"]),
        "cost_headroom": report["cost_headroom"],
        "status_reason": report["status_reason"],
        "n_positions": report["expectancy_per_trade"]["n_positions"],
        "n_blocks": report["expectancy_per_trade"]["n_blocks"],
    }


def main() -> None:
    args = parse_args()
    config = load_entry_chain_config(args.config)
    dry_run_source = Path("scripts/run_live_dry_run.py").read_text(encoding="utf-8")
    forbidden = [token for token in ("submit_order(", "cancel_order(") if token in dry_run_source]
    binance_client_exists = Path("src/api/binance_client.py").exists()
    output_dir_ok = True
    if args.output_dir:
        path = Path(args.output_dir)
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".healthcheck"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()

    problems: list[str] = []
    cost_gate: dict | None = None
    if args.window:
        cost_gate = run_cost_gate(args.window)
        if not cost_gate["passes"]:
            problems.append(f"cost_gate_not_pass:{cost_gate['status']}")

    health_validation: dict | None = None
    if args.health_json:
        health_path = Path(args.health_json)
        if not health_path.exists():
            problems.append("health_json_missing")
            health_validation = {"path": str(health_path), "problems": ["missing_file"]}
        else:
            try:
                payload = json.loads(health_path.read_text(encoding="utf-8"))
                health_problems = validate_health_payload(payload)
            except (OSError, ValueError) as exc:
                health_problems = [f"unreadable:{exc}"]
            health_validation = {"path": str(health_path), "problems": health_problems}
            problems.extend(f"health:{p}" for p in health_problems)

    if forbidden:
        problems.append("forbidden_exchange_tokens")
    if not output_dir_ok:
        problems.append("output_dir_not_writable")

    payload = {
        "status": "ok" if not problems else "failed",
        "dry_run_safe": not forbidden,
        "binance_client_exists": binance_client_exists,
        "forbidden_tokens": forbidden,
        "problems": problems,
        "cost_gate": cost_gate,
        "health_validation": health_validation,
        "cost_caliber": COST_CALIBER_VERSION,
        "cost_caliber_hash": cost_caliber_hash(),
        "criterion_version": CRITERION_VERSION,
        "config": {
            "direct_threshold": config.direct_threshold,
            "probe_threshold": config.probe_threshold,
            "daily_max_trades_base": config.daily_max_trades_base,
        },
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if payload["status"] != "ok":
        raise SystemExit(1)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate AI300 VPS dry-run deployment prerequisites.")
    # configs/entry_chain.dry_run.json was deleted from the working tree; it was value-identical
    # to the conservative tier, so this default keeps the exact same behaviour as before.
    parser.add_argument("--config", default="configs/entry_chain.dry_run_conservative.json")
    parser.add_argument("--output-dir")
    parser.add_argument(
        "--window",
        choices=("11-29", "12-05", "12-12"),
        help="可选：对该窗口执行 F2 成本余量闸门；非 PASS 时以非零退出（fail-closed）",
    )
    parser.add_argument("--health-json", help="可选：校验运行期 health.json（schema v2）必填字段")
    return parser.parse_args()


if __name__ == "__main__":
    main()
