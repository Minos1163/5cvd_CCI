"""VPS dry-run healthcheck（R-02：schema-only / liveness / readiness 三分离）。

语义边界（任务书 §4.3 item 241-256）
------------------------------------
- ``--mode schema-only``（或 ``--schema-only``）：只校验 ``health.json`` 结构与闭集枚举，
  **不代表策略可晋级 LIVE**（``validate_health_payload`` 同为 schema-only 校验）。
- ``--mode liveness``：只回答进程/数据是否推进、文件是否写后读回一致、安全开关是否关闭、
  数据健康是否非 UNKNOWN。liveness 红灯/策略负期望与 LIVE 晋级资格无关。
- ``--mode readiness``：回答策略是否有资格晋级 LIVE（白名单严格匹配，无任何旁路参数）。
  readiness 红灯退出码为 1，**仅作为禁止 LIVE 晋级的门禁信号**；它**绝不停止**只读观测与
  PAPER dry-run 采集（输出固定带 ``paper_collection_allowed: true``，也不会向运行期进程发停止信号）。

不带 ``--mode`` 时保持旧版部署前提检查行为（供既有部署脚本与测试调用）。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.observability.cost_caliber import COST_CALIBER_VERSION, cost_caliber_hash
from src.observability.cost_rules import MIN_BLOCKS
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

#: strategy_verdict 闭集枚举（禁止任意字符串冒充通过或有效状态）。
STRATEGY_VERDICT_ENUM = frozenset({
    "PASS", "NO_GO", "NO_EDGE_OR_COST_BOUND", "NEGATIVE_EXPECTANCY",
    "NOT_ESTABLISHED", "UNDERPOWERED", "NOT_RUN", "UNKNOWN", "FAIL",
})

#: data_health 闭集枚举（DEGRADED 等非 OK 值可以合法表达降级，但 readiness 只放行 OK）。
DATA_HEALTH_ENUM = frozenset({
    "OK", "DEGRADED", "STALE", "GAP", "INSUFFICIENT_HISTORY",
    "DEGRADED_CACHE", "UNKNOWN", "NOT_RUN",
})


def validate_health_payload(payload: dict, *, allow_not_run_cost: bool = False) -> list[str]:
    """**仅做 schema 校验（schema-only）**，返回不合规项列表（空列表 = schema 合规）。

    本函数**不是 readiness 判定**：`allow_not_run_cost=True` 只允许运行期刚写出的
    `cost_state="NOT_RUN"` 诚实占位通过 schema 检查，绝不代表成本闸门通过，也绝不会被
    `check_readiness` 使用。策略是否可晋级 LIVE 必须调用 `check_readiness`。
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
    if "strategy_verdict" in payload and payload["strategy_verdict"] not in STRATEGY_VERDICT_ENUM:
        problems.append(f"strategy_verdict_not_in_enum:{payload['strategy_verdict']}")
    if "data_health" in payload and payload["data_health"] not in DATA_HEALTH_ENUM:
        problems.append(f"data_health_not_in_enum:{payload['data_health']}")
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


def validate_health_schema_only(payload: dict) -> list[str]:
    """schema-only 别名：允许运行期 ``NOT_RUN`` 占位，但只做结构/枚举校验，不代表 readiness。"""
    return validate_health_payload(payload, allow_not_run_cost=True)


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def check_liveness(
    payload: Mapping[str, Any],
    *,
    now_ts: int | None = None,
    max_age_seconds: int = 1200,
) -> dict[str, Any]:
    """只查进程/数据推进、写后读回与安全开关（不看策略期望正负或成本余量是否达标）。

    - 时间新鲜度：``as_of``（缺失时取 ``timestamp``）与 ``now_ts`` 差值 <= ``max_age_seconds``；
      缺失/None/非数值 -> FAIL；
    - ``readback_status == "MATCH"``；
    - 安全开关：``mode == "dry_run"``、``exchange_mutation_enabled is False``、``orders_submitted == 0``；
    - ``data_health`` 非空且非 ``"UNKNOWN"``（``DEGRADED`` 等已知降级仍属进程存活范畴）。
    """
    problems: list[str] = []
    if not isinstance(payload, Mapping):
        return {"liveness_status": "FAIL", "problems": ["payload_not_mapping"]}
    now = int(time.time()) if now_ts is None else int(now_ts)
    ts = payload.get("as_of")
    if ts is None:
        ts = payload.get("timestamp")
    if not _is_finite_number(ts):
        problems.append("as_of_missing_or_invalid")
    elif abs(now - float(ts)) > float(max_age_seconds):
        problems.append(f"stale_payload:age={abs(now - float(ts)):.0f}s>{max_age_seconds}s")
    if payload.get("readback_status") != "MATCH":
        problems.append("readback_not_match")
    if payload.get("mode") != "dry_run":
        problems.append("mode_not_dry_run")
    if payload.get("exchange_mutation_enabled") is not False:
        problems.append("exchange_mutation_enabled_not_false")
    if payload.get("orders_submitted") != 0 or isinstance(payload.get("orders_submitted"), bool):
        problems.append("orders_submitted_nonzero")
    dh = payload.get("data_health")
    if not isinstance(dh, str) or not dh or dh == "UNKNOWN":
        problems.append(f"data_health_not_live:{dh}")
    return {"liveness_status": "PASS" if not problems else "FAIL", "problems": problems}


def check_readiness(
    payload: Mapping[str, Any],
    *,
    cost_gate: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """LIVE 晋级 readiness 白名单判定（严格白名单，**没有任何放行旁路参数**）。

    必须同时满足：
    - ``cost_state == "PASS"``；
    - 有符号余量（``signed_headroom`` 优先，缺省回退 ``cost_headroom``）>= 1.0（绝不读取 abs 诊断值）；
    - ``ci_lower > 0``（非 None）；
    - ``n_clusters >= 10``（为 None 时回退 ``cost_gate["n_blocks"]``）；
    - ``strategy_verdict == "PASS"`` 且在闭集枚举内；
    - ``data_health == "OK"``；
    - 安全开关关闭（``exchange_mutation_enabled is False``、``orders_submitted == 0``）；
    - ``readback_status == "MATCH"``；
    - ``criterion_hash`` 与 ``cost_caliber_hash`` 与当前注册表一致；
    - 若提供 ``cost_gate``，还须 ``cost_gate["passes"] is True`` 且 ``cost_gate["status"] == "PASS"``。

    readiness 红灯只禁止 LIVE 晋级，不停止 PAPER dry-run 采集。
    """
    problems: list[str] = []
    if not isinstance(payload, Mapping):
        return {"readiness_status": "FAIL", "problems": ["payload_not_mapping"]}

    if payload.get("cost_state") != "PASS":
        problems.append(f"cost_state_not_pass:{payload.get('cost_state')}")

    hr = payload.get("signed_headroom")
    if hr is None:
        hr = payload.get("cost_headroom")
    if not _is_finite_number(hr) or float(hr) < 1.0:
        problems.append(f"signed_headroom_below_one:{hr}")

    ci_lower = payload.get("ci_lower")
    if ci_lower is None and "ci_lower" not in payload:
        ci_lower = payload.get("ci_low")
    if not _is_finite_number(ci_lower) or float(ci_lower) <= 0.0:
        problems.append(f"ci_lower_not_positive:{ci_lower}")

    n_blocks = payload.get("n_clusters")
    if n_blocks is None and cost_gate is not None:
        n_blocks = cost_gate.get("n_blocks")
    if not _is_finite_number(n_blocks) or float(n_blocks) < MIN_BLOCKS:
        problems.append(f"n_blocks_below_min:{n_blocks}")

    sv = payload.get("strategy_verdict")
    if sv not in STRATEGY_VERDICT_ENUM:
        problems.append(f"strategy_verdict_not_in_enum:{sv}")
    elif sv != "PASS":
        problems.append(f"strategy_verdict_not_pass:{sv}")

    dh = payload.get("data_health")
    if dh not in DATA_HEALTH_ENUM:
        problems.append(f"data_health_not_in_enum:{dh}")
    elif dh != "OK":
        problems.append(f"data_health_not_ok:{dh}")

    if payload.get("exchange_mutation_enabled") is not False:
        problems.append("exchange_mutation_enabled_not_false")
    if payload.get("orders_submitted") != 0 or isinstance(payload.get("orders_submitted"), bool):
        problems.append("orders_submitted_nonzero")
    if payload.get("readback_status") != "MATCH":
        problems.append("readback_not_match")
    if payload.get("criterion_hash") != criterion_hash():
        problems.append("criterion_hash_mismatch")
    if payload.get("cost_caliber_hash") != cost_caliber_hash():
        problems.append("cost_caliber_hash_mismatch")

    if cost_gate is not None:
        if cost_gate.get("passes") is not True or cost_gate.get("status") != "PASS":
            problems.append(f"cost_gate_not_pass:{cost_gate.get('status')}")

    return {"readiness_status": "PASS" if not problems else "FAIL", "problems": problems}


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


def _load_health_file(path_str: str) -> tuple[dict | None, list[str]]:
    path = Path(path_str)
    if not path.exists():
        return None, ["health_json_missing"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, [f"unreadable:{exc}"]
    if not isinstance(data, dict):
        return None, ["health_json_not_object"]
    return data, []


def _run_legacy_main(args: argparse.Namespace) -> int:
    """旧版部署前提检查（不带 ``--mode`` 时保持原行为）。"""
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
        payload, load_problems = _load_health_file(args.health_json)
        if load_problems:
            health_validation = {"path": str(args.health_json), "problems": load_problems}
            problems.extend(f"health:{p}" for p in load_problems)
        else:
            health_problems = validate_health_payload(payload or {})
            health_validation = {"path": str(args.health_json), "problems": health_problems}
            problems.extend(f"health:{p}" for p in health_problems)

    if forbidden:
        problems.append("forbidden_exchange_tokens")
    if not output_dir_ok:
        problems.append("output_dir_not_writable")

    out = {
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
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["status"] == "ok" else 1


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：返回进程退出码（argparse 参数错误抛 SystemExit(2)）。

    ``readiness`` 红灯返回 1 只是 LIVE 晋级门禁信号，PAPER 采集继续（``paper_collection_allowed=True``）。
    """
    parser = argparse.ArgumentParser(description="Validate AI300 VPS dry-run deployment prerequisites.")
    _add_arguments(parser)
    args = parser.parse_args(argv)

    if args.schema_only:
        mode = "schema-only"
    else:
        mode = args.mode

    if mode is None:
        return _run_legacy_main(args)

    if mode == "schema-only":
        if not args.health_json:
            parser.error("--mode schema-only 必须提供 --health-json")
        health_payload, load_problems = _load_health_file(args.health_json)
        schema_problems = load_problems if load_problems else validate_health_schema_only(health_payload or {})
        out = {
            "mode": "schema-only",
            "status": "ok" if not schema_problems else "failed",
            "problems": schema_problems,
            "health_validation": {"path": args.health_json, "problems": schema_problems},
            "note": "schema-only 只验证结构与闭集枚举，不代表策略 readiness 或 LIVE 晋级资格",
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if not schema_problems else 1

    if mode == "readiness":
        if not args.health_json or not args.window:
            parser.error("--mode readiness 必须同时提供 --health-json 与 --window")
        health_payload, load_problems = _load_health_file(args.health_json)
        cost_gate = run_cost_gate(args.window)
        live = (
            check_liveness(health_payload)
            if health_payload is not None
            else {"liveness_status": "FAIL", "problems": load_problems}
        )
        ready = (
            check_readiness(health_payload, cost_gate=cost_gate)
            if health_payload is not None
            else {"readiness_status": "FAIL", "problems": list(load_problems)}
        )
        ready_ok = ready["readiness_status"] == "PASS"
        problems = list(load_problems) + [f"readiness:{p}" for p in ready["problems"]]
        out = {
            "mode": "readiness",
            "status": "ok" if ready_ok else "failed",
            "liveness_status": live["liveness_status"],
            "readiness_status": ready["readiness_status"],
            "paper_collection_allowed": True,
            "liveness": live,
            "readiness": ready,
            "cost_gate": cost_gate,
            "problems": problems,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if ready_ok else 1

    # mode == "liveness"
    if args.health_json:
        health_payload, load_problems = _load_health_file(args.health_json)
        live = (
            check_liveness(health_payload)
            if health_payload is not None
            else {"liveness_status": "FAIL", "problems": load_problems}
        )
        liveness_problems = list(live["problems"])
    else:
        # 未给 health.json 时退化为部署前提存活检查（不含成本闸门）
        dry_run_source = Path("scripts/run_live_dry_run.py").read_text(encoding="utf-8")
        liveness_problems = [
            token for token in ("submit_order(", "cancel_order(") if token in dry_run_source
        ]
        live = {"liveness_status": "PASS" if not liveness_problems else "FAIL", "problems": liveness_problems}

    live_ok = live["liveness_status"] == "PASS"
    readiness_info: dict[str, Any] | None = None
    if args.window:
        # 可选附带只读成本闸门参考，但绝不因 readiness 红灯让 liveness 命令失败
        cost_ref = run_cost_gate(args.window)
        readiness_info = {"window": args.window, "cost_gate": cost_ref, "note": "readiness_reference_only"}
    out = {
        "mode": "liveness",
        "status": "ok" if live_ok else "failed",
        "liveness_status": live["liveness_status"],
        "paper_collection_allowed": True,
        "liveness": live,
        "problems": liveness_problems,
        "readiness_reference": readiness_info,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if live_ok else 1


def _add_arguments(parser: argparse.ArgumentParser) -> None:
    # configs/entry_chain.dry_run.json was deleted from the working tree; it was value-identical
    # to the conservative tier, so this default keeps the exact same behaviour as before.
    parser.add_argument("--config", default="configs/entry_chain.dry_run_conservative.json")
    parser.add_argument("--output-dir")
    parser.add_argument(
        "--window",
        choices=("11-29", "12-05", "12-12", "12-19", "W_full"),
        help="可选：对该窗口执行成本余量闸门；readiness 模式下必填",
    )
    parser.add_argument("--health-json", help="可选：校验运行期 health.json（schema v2）必填字段")
    parser.add_argument(
        "--mode",
        choices=("liveness", "readiness", "schema-only"),
        default=None,
        help="liveness 与 readiness 分离；不指定时走旧版部署前提检查",
    )
    parser.add_argument("--schema-only", action="store_true", help="等价 --mode schema-only")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate AI300 VPS dry-run deployment prerequisites.")
    _add_arguments(parser)
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main())
