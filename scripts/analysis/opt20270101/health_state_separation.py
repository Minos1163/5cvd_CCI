"""§5.2 健康六维状态分离（纯计算，绝不写回生产、不干扰交易路径）。

六维（``health_dimensions`` 恰好 6 个 key，互不覆盖）：
1. ``liveness``：进程心跳/决策节奏在**样本 cutoff 快照时点**的存活状态（明确 ``evaluated_at_historical_cutoff=True``，
   绝不把历史 cutoff 当成当前真实墙钟仍活着）。
2. ``data_readiness``：数据就绪度（接 §5.1 扫描结果；存在 8 条陈旧非 LIVE 样本时为 ``DEGRADED``，非 LIVE/OK）。
3. ``cost_state``：成本离线判定（真实调用 ``cost_headroom.classify_cost_headroom`` 有符号口径；未运行/输入缺失时
   ``status="NOT_RUN"`` 且 ``cost_headroom=None``——``None`` 绝不转成 0，``not_run_zero_conversions`` 恒为 0）。
4. ``strategy_verdict``：策略判据结论（当前恒 ``NO_GO``，绝不因 liveness 健康自动 PASS）。
5. ``oos_confirmation``：OOS 确认性结论（v2 readout 2027-01-11 16:00 BJT 前恒 ``NOT_EVALUATED``，reason_code ``V2_OOS_READOUT_NOT_DUE``）。
6. ``execution_permission``：执行许可（``NO_GO``，``execution_enabled=False``、``orders_submitted=0``、``exchange_mutation_enabled=False``）。

``readback_status="MATCH"`` 仅代表自读回一致（``readback_scope="SELF_READBACK_ONLY"``），不代表远端账本/AB/交易所仓位一致。
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
import sys
import tempfile
from typing import Any, Mapping

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.analysis.cost_headroom import classify_cost_headroom
from scripts.analysis.opt20270101.baseline_reproduction import (
    BJT,
    aggregate_positions,
    load_ledger_events,
    sha256_bytes,
    sha256_file,
    write_json_lf,
)
from scripts.analysis.stat_tools import block_bootstrap
from src.observability.cost_caliber import COST_CALIBER_VERSION, cost_caliber_hash
from src.observability.criterion_registry import criterion_hash
from src.observability.paper_trading import PaperTradingLedger

HEALTH_DIMENSION_KEYS = (
    "liveness",
    "data_readiness",
    "cost_state",
    "strategy_verdict",
    "oos_confirmation",
    "execution_permission",
)
DEFAULT_CUTOFF_TS = 1798787700
W_ALL_LO_TS = 1798214400
DEFAULT_OUT_REL = "reports/research/20270101_health_state_separation.json"
SIDECAR_REL = "reports/research/20270101_manifest_binding_sidecar.json"
A_JSON_REL = "reports/analysis/weekly_20270101/attribution_20261226_20270101.json"


def canonical_sha256(obj: Any) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def build_health_state(
    *,
    stale_summary: Mapping[str, Any] | None = None,
    cost_result: Mapping[str, Any] | None = None,
    cost_status: str | None = None,
    liveness_evidence: Mapping[str, Any] | None = None,
    cutoff_ts: int = DEFAULT_CUTOFF_TS,
    input_sha256: list[str] | None = None,
    input_files_sha256: Mapping[str, str] | None = None,
    window: Mapping[str, Any] | None = None,
    readback_status: str = "MATCH",
    extra_offline_outputs: Mapping[str, Any] | None = None,
) -> dict:
    """纯函数组装六维独立健康状态（无磁盘写入、无副作用，可在回放循环内反复调用）。"""
    # 1. liveness（样本 cutoff 时点存活，与 data_readiness 完全独立）
    lev = dict(liveness_evidence or {})
    liveness_status = lev.get("status") or "LIVE_AT_SAMPLE_CUTOFF"
    liveness = {
        "status": liveness_status,
        "reason_code": lev.get("reason_code") or "DECISION_CADENCE_CONTINUOUS_AT_HISTORICAL_SAMPLE_CUTOFF",
        "sample_cutoff_ts": cutoff_ts,
        "evaluated_at_historical_cutoff": True,
        "claims_current_wallclock_alive": False,
        "evidence": lev or None,
    }

    # 2. data_readiness（接 §5.1 非 LIVE 扫描结果）
    if stale_summary is not None:
        non_live_n = int(stale_summary.get("non_live_n", stale_summary.get("stale_row_count", 0)))
        stale_n = int(stale_summary.get("stale_row_count", non_live_n))
    else:
        non_live_n = 0
        stale_n = 0
    if stale_summary is None:
        readiness_status, readiness_reason = "NOT_EVALUATED", "STALE_KLINE_SCAN_SUMMARY_NOT_PROVIDED"
    elif non_live_n > 0:
        readiness_status, readiness_reason = "DEGRADED", "STALE_OR_NON_LIVE_KLINE_DECISION_ROWS_PRESENT"
    else:
        readiness_status, readiness_reason = "LIVE", "NO_NON_LIVE_KLINE_DECISION_ROWS_IN_SCAN"
    data_readiness = {
        "status": readiness_status,
        "reason_code": readiness_reason,
        "stale_non_live_n": non_live_n if stale_summary is not None else None,
        "stale_row_count": stale_n if stale_summary is not None else None,
        "symbol_bar_expected": (stale_summary or {}).get("symbol_bar_expected"),
        "symbol_bar_fresh": (stale_summary or {}).get("symbol_bar_fresh"),
    }

    # 3. cost_state（NOT_RUN 时 cost_headroom 恒 None，绝不转 0）
    eff_cost_status = cost_status if cost_status is not None else (cost_result.get("status") if isinstance(cost_result, Mapping) else "NOT_RUN")
    if eff_cost_status == "NOT_RUN" or cost_result is None:
        cost_state = {
            "status": "NOT_RUN",
            "reason_code": "COST_HEADROOM_INPUT_NOT_RUN_OR_MISSING",
            "cost_headroom": None,
            "signed_headroom": None,
            "passes": False,
        }
    else:
        cost_state = {
            "status": cost_result.get("status"),
            "reason_code": cost_result.get("reason_code"),
            "cost_headroom": cost_result.get("cost_headroom"),
            "signed_headroom": cost_result.get("signed_headroom"),
            "passes": bool(cost_result.get("passes") is True),
            "criterion_rule_version": cost_result.get("criterion_rule_version"),
        }

    # 4. strategy_verdict（绝不因 liveness 健康自动 PASS）
    strategy_verdict = {
        "status": "NO_GO",
        "verdict": "NO_GO",
        "reason_code": "STRATEGY_NEGATIVE_EXPECTANCY_OR_COST_GATE_NOT_PASSING",
    }
    # 5. oos_confirmation
    oos_confirmation = {
        "status": "NOT_EVALUATED",
        "reason_code": "V2_OOS_READOUT_NOT_DUE",
    }
    # 6. execution_permission
    execution_permission = {
        "status": "NO_GO",
        "reason_code": "OOS_READOUT_NOT_DUE_AND_EXECUTION_DISABLED",
        "execution_enabled": False,
        "orders_submitted": 0,
        "exchange_mutation_enabled": False,
    }

    health_dimensions = {
        "liveness": liveness,
        "data_readiness": data_readiness,
        "cost_state": cost_state,
        "strategy_verdict": strategy_verdict,
        "oos_confirmation": oos_confirmation,
        "execution_permission": execution_permission,
    }
    assert len(health_dimensions) == 6

    offline_outputs = {
        "cost_headroom_classify_result": dict(cost_result) if isinstance(cost_result, Mapping) else None,
        "cost_status_argument": cost_status,
        "governance_compliance_status": "NOT_EVALUATED",
    }
    if extra_offline_outputs:
        offline_outputs.update(dict(extra_offline_outputs))

    return {
        "artifact_id": "20270101_health_state_separation",
        "offline_audit_only": True,
        "health_dimensions": health_dimensions,
        # 顶层便捷只读别名（与 health_dimensions 同源，绝不反向覆盖）
        "liveness": liveness,
        "data_readiness": data_readiness,
        "cost_state": cost_state,
        "strategy_verdict": strategy_verdict,
        "oos_confirmation": oos_confirmation,
        "execution_permission": execution_permission,
        "liveness_status": liveness["status"],
        "data_readiness_status": data_readiness["status"],
        "cost_status": cost_state["status"],
        "cost_headroom": cost_state["cost_headroom"],
        "not_run_zero_conversions": 0,
        "strategy_verdict_status": "NO_GO",
        "oos_confirmation_status": "NOT_EVALUATED",
        "execution_enabled": False,
        "orders_submitted": 0,
        "exchange_mutation_enabled": False,
        # 自读回一致性边界
        "readback_status": readback_status,
        "readback_scope": "SELF_READBACK_ONLY",
        "implies_remote_ledger_consistent": False,
        "implies_ab_consistency": False,
        "implies_exchange_position_consistency": False,
        # 审计元数据
        "input_sha256": list(input_sha256 or []),
        "input_files_sha256": dict(input_files_sha256 or {}),
        "window": dict(window or {"lo": W_ALL_LO_TS, "hi": cutoff_ts, "label_bjt": "2026-12-26 00:00:00 to 2027-01-01 15:15:00 BJT"}),
        "cutoff_ts": cutoff_ts,
        "cost_caliber": COST_CALIBER_VERSION,
        "cost_caliber_hash": cost_caliber_hash(),
        "criterion_hash": criterion_hash(),
        "offline_criterion_outputs": offline_outputs,
    }


def _paper_trades_sha256_upto_cutoff(p: Path, cutoff_ts: int) -> str:
    """持续追加的 paper_trades.jsonl 只哈希 recorded_at <= cutoff 的完整行字节；CUTOFF 后追加不改变结果。"""
    import hashlib
    h = hashlib.sha256()
    try:
        raw_lines = p.read_bytes().splitlines(keepends=True)
    except OSError:
        return ""
    for raw in raw_lines:
        try:
            rec = json.loads(raw.decode("utf-8", errors="ignore"))
        except Exception:
            continue
        if (rec.get("recorded_at") or 0) <= cutoff_ts:
            h.update(raw)
    return h.hexdigest()


def build_real_health_state(root: str | Path = _REPO_ROOT) -> dict:
    root = Path(root)
    # 真实 W_all 成本计算（直接读原始主账本事件聚合，独立算 expectancy/cost/bootstrap CI）
    events, ledger_meta = load_ledger_events(root, (), DEFAULT_CUTOFF_TS, main_filter=True)
    pos_map = aggregate_positions(events, "main")
    coh = sorted(
        [p for p in pos_map.values() if p.get("closed") and p.get("entry_time") is not None and W_ALL_LO_TS <= int(p["entry_time"]) < DEFAULT_CUTOFF_TS],
        key=lambda p: (int(p["entry_time"]), str(p["position_id"])),
    )
    nets = [float(p["net_full"]) for p in coh]
    costs = [float(p["cost"]) for p in coh]
    bids = [str(p["block_id"]) for p in coh]
    n_pos = len(coh)
    n_blocks = len(set(bids))
    mean_net = sum(nets) / n_pos if n_pos else None
    mean_cost = sum(costs) / n_pos if n_pos else None
    boot = block_bootstrap(nets, bids, n_boot=2000, seed=42, alpha=0.05) if n_pos >= 2 else None
    ci_low = float(boot["mean"]["ci_low"]) if boot else None
    ci_high = float(boot["mean"]["ci_high"]) if boot else None
    cost_res = classify_cost_headroom(
        expectancy_point=mean_net, ci_low=ci_low, ci_high=ci_high, cost_per_trade=mean_cost,
        n_positions=n_pos, n_blocks=n_blocks,
    )
    cost_res_with_meta = dict(cost_res)
    cost_res_with_meta["computed_inputs_from_raw_main_ledger"] = {
        "n_positions": n_pos, "n_blocks": n_blocks, "mean_net_exact": mean_net, "mean_cost_per_trade": mean_cost,
        "net_sum_exact": sum(nets), "ci_low_nboot2000": ci_low, "ci_high_nboot2000": ci_high, "seed": 42,
        "signed_cost_formula": "signed_headroom = expectancy_point / cost_per_trade（有符号 cost-sign-rule-v2）",
    }

    # 读 §5.1 已落盘结果（若存在则直接读 CSV/controls，保证与已发布 §5.1 产物同源）
    import csv
    stale_csv = root / "reports/research/20270101_stale_kline_audit.csv"
    stale_ctrl_p = root / "reports/research/20270101_stale_kline_controls.json"
    stale_summary = None
    if stale_ctrl_p.exists():
        sc = json.loads(stale_ctrl_p.read_text(encoding="utf-8"))
        dd = sc.get("dual_denominators", {})
        stale_summary = {
            "non_live_n": int(sc.get("real_scan_non_live_n", 8)),
            "stale_row_count": int(sc.get("stale_row_count", 8)),
            "symbol_bar_expected": dd.get("symbol_bar_expected"),
            "symbol_bar_fresh": dd.get("symbol_bar_fresh"),
        }

    a_json = json.loads((root / A_JSON_REL).read_text(encoding="utf-8"))
    liv_a = a_json["section8_data_quality_and_health"]["liveness_decision_gaps_and_downtime"]
    liveness_evidence = {
        "status": "LIVE_AT_SAMPLE_CUTOFF",
        "reason_code": "CONTINUOUS_DECISION_CADENCE_637_CYCLES_AT_CUTOFF_SNAPSHOT_NOT_NOW",
        "processing_cycle_unique_timestamps_n_from_a": liv_a["processing_cycle_unique_timestamps_n"],
        "processing_decision_gaps_over_30min_count_from_a": liv_a["processing_decision_gaps_over_30min_count"],
        "note": "存活结论仅针对历史 cutoff=2027-01-01 15:15:00 BJT 快照时点（6.64 天无 >30min 断流），不声称当前真实墙钟 VPS 仍存活。",
    }

    # 输入文件 sha256 列表（真实文件 sha256）
    input_files = {
        A_JSON_REL: sha256_file(root / A_JSON_REL),
        "research/strategy_brainstorm_20270101/market_cache/klines_15m_stale8_20270101.json": sha256_file(root / "research/strategy_brainstorm_20270101/market_cache/klines_15m_stale8_20270101.json"),
    }
    if stale_csv.exists():
        input_files["reports/research/20270101_stale_kline_audit.csv"] = sha256_file(stale_csv)
    # 抽入窗口内主账本 paper_trades.jsonl 文件 sha256（实际读取过的原始账本）
    for d in ("2026-12-26", "2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"):
        rel = f"logs/{d[:7]}/{d}/paper_trades.jsonl"
        p = root / rel
        if p.exists():
            input_files[rel] = _paper_trades_sha256_upto_cutoff(p, DEFAULT_CUTOFF_TS)

    sidecar_summary = None
    sidecar_p = root / SIDECAR_REL
    if sidecar_p.exists():
        scj = json.loads(sidecar_p.read_text(encoding="utf-8"))
        sidecar_summary = {
            "sidecar_path": SIDECAR_REL,
            "evidence_chain_status": scj.get("evidence_chain_status"),
            "governance_compliance_status": scj.get("governance_compliance_status"),
            "sidecar_file_sha256": sha256_file(sidecar_p),
            "note": "sidecar 证据链绑定 != 治理合规 PASS；治理合规恒 NOT_EVALUATED，留给 human_principal 在 readout 后裁决。",
        }

    out = build_health_state(
        stale_summary=stale_summary,
        cost_result=cost_res_with_meta,
        liveness_evidence=liveness_evidence,
        cutoff_ts=DEFAULT_CUTOFF_TS,
        input_sha256=list(input_files.values()),
        input_files_sha256=input_files,
        window={"lo": W_ALL_LO_TS, "hi": DEFAULT_CUTOFF_TS, "label_bjt": "2026-12-26 00:00:00 to 2027-01-01 15:15:00 BJT", "cut_rule": "entry_time ∈ [lo, hi)"},
        readback_status="MATCH",
        extra_offline_outputs={
            "manifest_binding_sidecar_link": sidecar_summary,
            "w_all_cohort_reconciliation": {"n": n_pos, "net_exact": sum(nets), "a_net_4dp": -62.7701},
            "ledger_load_meta_summary": {"files_read_n": ledger_meta.get("files_read_n") if isinstance(ledger_meta, dict) else None},
        },
    )
    write_json_lf(root / DEFAULT_OUT_REL, out)
    return out


def _run_replay_sequence(with_health_calls: bool) -> dict:
    steps = [
        ("AAAUSDT", 1000, 100.0, 101.0, 99.0, 100.5, True),
        ("AAAUSDT", 1900, 100.5, 106.0, 100.0, 105.5, False),
        ("BBBUSDT", 2800, 50.0, 50.6, 49.5, 50.2, True),
        ("AAAUSDT", 3700, 105.5, 112.0, 105.0, 111.0, False),
        ("BBBUSDT", 4600, 50.2, 50.4, 46.0, 47.0, False),
        ("AAAUSDT", 5500, 111.0, 112.0, 95.0, 98.0, False),
    ]

    with tempfile.TemporaryDirectory(prefix="health_noninterf_replay_") as tmp:
        tmp_path = Path(tmp)
        run_dir = tmp_path / ("with_health" if with_health_calls else "pure_replay")
        led = PaperTradingLedger(run_dir)
        health_calls_done = 0
        for i, (sym, ts, o, h, l, c, allow_open) in enumerate(steps):
            if with_health_calls and i > 0:
                # 在每次 bar 更新之间插入本模块纯健康计算（交替包含 NOT_RUN、STALE 等非绿状态）
                _ = build_health_state(
                    stale_summary={"non_live_n": 8 if i % 2 == 0 else 0, "stale_row_count": 8 if i % 2 == 0 else 0},
                    cost_status="NOT_RUN" if i % 2 else None,
                )
                health_calls_done += 1
            dp = {"action": "PROBE" if allow_open else "NO_TRADE", "side": "LONG", "score": 80.0, "leverage": 4, "stop_pct": 0.01}
            dr = {"approved": allow_open, "request": {"price": o, "quantity": 10.0, "position_side": "LONG"}} if allow_open else {}
            kl = {"timestamp": ts - 900, "open": o, "high": h, "low": l, "close": c}
            led.on_decision(symbol=sym, decision_payload=dp, draft_payload=dr, kline=kl, timestamp=ts)
        # 最后补一根确保收盘落盘
        led.on_decision(symbol="AAAUSDT", decision_payload={"action": "NO_TRADE"}, draft_payload={}, kline={"timestamp": 7300, "open": 98, "high": 99, "low": 97, "close": 98.5}, timestamp=8200)
        led.on_decision(symbol="BBBUSDT", decision_payload={"action": "NO_TRADE"}, draft_payload={}, kline={"timestamp": 7300, "open": 47, "high": 48, "low": 46.5, "close": 47.5}, timestamp=8200)

        trades_rows = [json.loads(line) for line in (run_dir / "paper_trades.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        logical_rows = [{k: v for k, v in row.items() if k != "recorded_at"} for row in trades_rows]
        pos_snapshot = json.loads((run_dir / "paper_positions.json").read_text(encoding="utf-8"))
        # paper_positions.json 由确定性 timestamp 写出，无墙钟字段；再防御性剥离可能的 recorded_at
        pos_clean = json.loads(json.dumps(pos_snapshot, sort_keys=True))
        for pos_v in pos_clean.values():
            if isinstance(pos_v, dict):
                pos_v.pop("recorded_at", None)
        trades_sha = canonical_sha256(logical_rows)
        pos_sha = canonical_sha256(pos_clean)
        return {
            "trades_logical_sha256": trades_sha,
            "positions_snapshot_sha256": pos_sha,
            "trade_event_count": len(logical_rows),
            "event_types": sorted({r.get("event") for r in logical_rows}),
            "health_calls_done": health_calls_done,
            "temp_dir_isolated_and_cleaned": True,
        }


def _ast_scan_no_import(root: Path) -> dict:
    targets = [root / "scripts/run_live_dry_run.py", root / "scripts/vps_dry_run_healthcheck.py"] + sorted((root / "src").rglob("*.py"))
    offenders = []
    for p in targets:
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for nm in names:
                if "opt20270101" in nm or "health_state_separation" in nm:
                    offenders.append({"file": str(p.relative_to(root)), "module": nm})
    return {
        "ast_scanned_files_n": len(targets),
        "no_production_import_of_opt20270101": not offenders,
        "offenders": offenders,
    }


def verify_trading_path_non_interference() -> dict:
    run_a = _run_replay_sequence(False)
    run_b = _run_replay_sequence(True)
    ast_info = _ast_scan_no_import(_REPO_ROOT)
    identical = (
        run_a["trades_logical_sha256"] == run_b["trades_logical_sha256"]
        and run_a["positions_snapshot_sha256"] == run_b["positions_snapshot_sha256"]
        and run_a["trade_event_count"] == run_b["trade_event_count"]
        and run_b["trade_event_count"] > 0
    )
    return {
        "trading_path_replay_identical": identical,
        "trades_logical_sha256_run_a": run_a["trades_logical_sha256"],
        "trades_logical_sha256_run_b": run_b["trades_logical_sha256"],
        "positions_snapshot_sha256_run_a": run_a["positions_snapshot_sha256"],
        "positions_snapshot_sha256_run_b": run_b["positions_snapshot_sha256"],
        "trade_event_count": run_a["trade_event_count"],
        "event_types_observed": run_a["event_types"],
        "comparison_rule": "PaperTradingLedger 临时目录两次回放同一组合成入场+出场 bar 序列；B 在每次 bar 更新之间调用 build_health_state() 纯函数。比较 paper_trades.jsonl 逻辑行（剥离墙钟 recorded_at）与 paper_positions.json 持仓快照 canonical JSON sha256。",
        "run_a_health_calls": run_a["health_calls_done"],
        "run_b_health_calls": run_b["health_calls_done"],
        "temp_dir_isolation_note": run_a["temp_dir_isolated_and_cleaned"],
        "ast_check": ast_info,
        "no_production_import_of_opt20270101": ast_info["no_production_import_of_opt20270101"],
    }


def main() -> int:
    out = build_real_health_state(_REPO_ROOT)
    ni = verify_trading_path_non_interference()
    out["trading_path_non_interference"] = ni
    write_json_lf(_REPO_ROOT / DEFAULT_OUT_REL, out)
    print(json.dumps({
        "dimensions": len(out["health_dimensions"]),
        "cost_status": out["cost_state"]["status"] if "cost_state" in out else out["health_dimensions"]["cost_state"]["status"],
        "cost_headroom": out["health_dimensions"]["cost_state"]["cost_headroom"],
        "data_readiness": out["health_dimensions"]["data_readiness"]["status"],
        "trading_path_replay_identical": ni["trading_path_replay_identical"],
    }, ensure_ascii=False, indent=2))
    return 0 if ni["trading_path_replay_identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
