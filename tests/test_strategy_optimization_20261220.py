"""2026-12-20 策略优化与工程闭环：正控、负控、历史回放与边界测试。

对应任务书 §4/§5/§6/§7/§8/§9/§13/§14/§18.1。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analysis.opt20261220 import cluster_stats as cs  # noqa: E402
from scripts.analysis.opt20261220 import cooldown_audit as cda  # noqa: E402
from scripts.analysis.opt20261220 import cost_caliber_audit as cca  # noqa: E402
from scripts.analysis.opt20261220 import criteria as crit  # noqa: E402
from scripts.analysis.opt20261220 import data_quality as dq  # noqa: E402
from scripts.analysis.opt20261220 import exit_ab_replay as abr  # noqa: E402
from scripts.analysis.opt20261220 import negative_controls as nc  # noqa: E402
from scripts.analysis.opt20261220 import risk_stop_audit as rsa  # noqa: E402
from scripts.analysis.opt20261220 import universe_audit as una  # noqa: E402
from scripts.analysis.opt20261220.common import (  # noqa: E402
    RESTART_TS,
    load_price_series,
    window_positions,
)
from scripts.analysis.cost_headroom import window_cost_headroom  # noqa: E402
from scripts.analysis.stat_tools import (  # noqa: E402
    cluster_permutation_spearman,
    effective_sample_size,
    mde_two_sided,
)
from scripts.vps_dry_run_healthcheck import validate_health_payload  # noqa: E402
from src.observability.cost_caliber import (  # noqa: E402
    COST_CALIBER_VERSION,
    cost_caliber_hash,
    cost_caliber_metadata,
)
from src.observability.criterion_registry import (  # noqa: E402
    CRITERIA,
    CRITERION_VERSION,
    criterion_hash,
)


@pytest.fixture(scope="module")
def positions() -> list[dict]:
    win, _ = window_positions()
    return win


@pytest.fixture(scope="module")
def price_series() -> dict:
    return load_price_series()


# ---------------------------------------------------------------- 成本闸门正控 / 边界


def _mk(pid: str, net: float, cost: float, symbol: str, day: str, gross: float | None = None) -> dict:
    g = net + cost if gross is None else gross
    return {
        "position_id": pid, "symbol": symbol, "entry_utc_day": day, "net_full": net,
        "gross": g, "fees": cost, "entry_cost": cost / 2.0, "fee_close": cost / 4.0,
        "slippage_close": cost / 4.0, "closed": True, "final_reason": "TP3_HIT",
        "entry_time": 1797100000, "final_ts": 1797103600, "leverage": 4, "notional": 1000.0,
        "stop_pct": 0.01,
    }


def test_positive_control_cost_gate_passes_with_strong_edge() -> None:
    rows = [_mk(f"P{i}", net=1.6, cost=1.4, symbol=f"S{i % 10}USDT", day=f"2026-12-{14 + i % 5:02d}", gross=3.0)
            for i in range(40)]
    gate = cca.evaluate_cost_gate(rows, n_boot=1000)
    assert gate["status"] == "PASS", gate
    assert gate["passes"] is True
    assert gate["cost_headroom"] >= 1.0


def test_negative_control_cost_gate_fails_when_gross_below_cost() -> None:
    rows = [_mk(f"P{i}", net=-0.4, cost=1.4, symbol=f"S{i % 10}USDT", day=f"2026-12-{14 + i % 5:02d}", gross=1.0)
            for i in range(40)]
    gate = cca.evaluate_cost_gate(rows, n_boot=1000)
    # 有符号口径：net 恒为 -0.4 → CI=[-0.4,-0.4] 全负，直接判 NEGATIVE_EXPECTANCY
    assert gate["status"] == "NEGATIVE_EXPECTANCY"
    assert gate["passes"] is False
    assert gate["reason_code"] == "NEGATIVE_EXPECTANCY"
    assert gate["cost_headroom"] < 0


def test_cost_gate_ci_crosses_zero_is_not_established() -> None:
    rows = []
    for i in range(30):
        net = 3.0 if i % 2 == 0 else -0.5
        rows.append(_mk(f"P{i}", net=net, cost=1.4, symbol=f"S{i % 6}USDT", day=f"2026-12-{14 + i % 5:02d}"))
    gate = cca.evaluate_cost_gate(rows, n_boot=500)
    assert gate["status"] in ("NOT_ESTABLISHED", "UNDERPOWERED", "NO_EDGE_OR_COST_BOUND")
    assert gate["passes"] is False


def test_cost_gate_zero_denominator_is_unknown_not_pass() -> None:
    rows = [_mk(f"P{i}", net=3.0, cost=0.0, symbol="S1USDT", day="2026-12-15", gross=3.0) for i in range(5)]
    gate = cca.evaluate_cost_gate(rows)
    assert gate["status"] == "UNKNOWN"
    assert gate["passes"] is False
    assert gate["reason_code"] == "COST_DENOMINATOR_ZERO"


def test_funding_missing_is_unknown_not_zero() -> None:
    row = _mk("P1", net=1.0, cost=1.4, symbol="S1USDT", day="2026-12-15")
    row["entry_time"] = 1797100000
    row["final_ts"] = 1797100000 + 10 * 3600
    funding = cca.funding_state_for(row)
    assert funding["funding_events"] >= 1
    assert funding["funding_state"] == "UNKNOWN"
    assert funding["funding_paid"] is None


# ---------------------------------------------------------------- 历史回放（硬断言）


def test_replay_12_12_window_headroom_is_no_edge(positions) -> None:
    gate = cca.evaluate_cost_gate(positions, n_boot=4000)
    assert gate["n_positions"] == 43
    assert gate["status"] == "NO_EDGE_OR_COST_BOUND"
    assert gate["passes"] is False
    assert gate["cost_headroom"] == pytest.approx(0.0041, abs=0.0002)
    assert gate["n_blocks"] == 31
    assert gate["ci_low"] <= 0.0 <= gate["ci_high"]


def test_replay_12_05_window_is_not_pass() -> None:
    report = window_cost_headroom("12-05", root=str(ROOT), n_boot=500)
    assert report["status"] == "NO_EDGE_OR_COST_BOUND"
    assert report["passes"] is False
    assert report["expectancy_per_trade"]["n_positions"] == 42


def test_replay_12_12_closure_and_reasons(positions) -> None:
    assert len(positions) == 43
    assert sum(p["gross"] for p in positions) == pytest.approx(60.65, abs=0.01)
    assert sum(p["fees"] for p in positions) == pytest.approx(60.41, abs=0.01)
    assert sum(p["net_full"] for p in positions) == pytest.approx(0.2468, abs=0.001)
    assert max(abs(p["closure_residual"]) for p in positions) < 1e-6
    by_reason = {}
    for p in positions:
        by_reason.setdefault(p["final_reason"], []).append(p["net_full"])
    assert len(by_reason["INITIAL_STOP_HIT"]) == 16
    assert sum(by_reason["INITIAL_STOP_HIT"]) == pytest.approx(-113.64, abs=0.01)
    assert len(by_reason["COST_BREAKEVEN_TIMEOUT"]) == 10
    assert sum(by_reason["COST_BREAKEVEN_TIMEOUT"]) == pytest.approx(-51.62, abs=0.01)
    assert len(by_reason["Q4_DEFENSIVE_EXIT"]) == 5
    assert sum(by_reason["Q4_DEFENSIVE_EXIT"]) == pytest.approx(-1.41, abs=0.01)
    assert len(by_reason["TP3_HIT"]) == 4
    assert sum(by_reason["TP3_HIT"]) == pytest.approx(105.95, abs=0.01)
    assert len(by_reason["BREAKEVEN_STOP_HIT"]) == 6
    assert sum(by_reason["BREAKEVEN_STOP_HIT"]) == pytest.approx(38.34, abs=0.01)


def test_replay_cluster_stats_concentration(positions) -> None:
    stats = cs.build_cluster_stats(positions, n_boot=1000)
    assert stats["n_trades"] == 43
    assert stats["n_clusters"] == 31
    assert stats["n_eff"] < 43
    assert stats["concentration"]["top3_days_removed"]["remaining_sum"] == pytest.approx(-41.59, abs=0.05)
    assert stats["concentration"]["btw_plus_ltc"]["sum"] == pytest.approx(-101.07, abs=0.05)
    assert stats["concentration"]["btw_plus_ltc"]["n"] == 14
    assert stats["score_rank_corr"]["rho"] == pytest.approx(-0.031, abs=0.002)
    assert stats["score_rank_corr"]["method"] == "cluster_block_shuffle_v1"
    assert stats["mde"]["underpowered"] is True


def test_replay_universe_43_of_43_in_pool(positions) -> None:
    audit = una.build_universe_audit(positions)
    assert audit["status"] == "PASS"
    assert audit["trade_check"]["pool_size"] == 20
    assert audit["trade_check"]["n_in_pool"] == 43
    assert audit["trade_check"]["n_after_window_start"] == 43
    assert audit["multi_pool_in_window"] is False
    assert set(audit["hysteresis"]["retained_by_band"]) == {"XMRUSDT", "XLMUSDT", "UNIUSDT", "TAOUSDT", "PAXGUSDT"}
    assert set(audit["hysteresis"]["dropped"]) == {"TRXUSDT", "XAUTUSDT", "CCUSDT", "HBARUSDT", "QNTUSDT"}


def test_replay_risk_stop_three_way_split(positions, price_series) -> None:
    audit = rsa.build_risk_stop_audit(positions, price_series)
    assert audit["status"] == "PASS"
    assert audit["n_stops"] == 16
    assert audit["stop_price_equals_fill_count"] == 16
    assert audit["fill_vs_stop_distribution"]["max"] == 0.0
    hi = audit["stop_groups"]["high_leverage_3_4x"]
    assert hi["n"] == 6 and hi["gross_r_all_within_tol"] is True
    one = audit["stop_groups"]["one_x_q1"]
    assert one["n"] == 10
    assert 0.19 <= one["cost_over_risk_min"] <= 0.20
    assert 0.39 <= one["cost_over_risk_max"] <= 0.41
    assert audit["legacy_stop_slippage_r"]["interpretation"] == "NOT_EXECUTION_SLIPPAGE"
    assert audit["path_mae_entry_to_8h_reached_1r"] == 13
    # 任何把 0.43R 当执行滑点的报告必须失败
    assert "0.43" in str(audit["legacy_stop_slippage_r"]["note"]) or audit["legacy_stop_slippage_r"]["values_distribution"]["median"] == pytest.approx(0.43, abs=0.02)


def test_replay_exit_ab_pairs(positions) -> None:
    ab = abr.build_exit_ab_replay()
    assert ab["paired_n"] == 37
    assert ab["identical_n"] == 25
    assert ab["divergent_n"] == 12
    assert ab["divergent_negative_n"] == 6
    assert ab["divergent_positive_n"] == 6
    assert ab["pair_diff_sum"] == pytest.approx(-54.60, abs=0.05)
    assert ab["worst3_sum"] == pytest.approx(-64.94, abs=0.05)
    assert ab["rest_sum"] == pytest.approx(10.34, abs=0.05)
    assert ab["status"] == "NOT_ESTABLISHED"


def test_replay_cooldown_counts(positions) -> None:
    audit = cda.build_cooldown_audit(positions)
    assert audit["n_trades"] == 43
    assert audit["max_count_48h_before_entry"] == 1
    assert audit["triggered_count"] == 0
    assert audit["gate_rejection_counts"].get("SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN", 0) == 0
    assert audit["rule"]["reason_code"] == "SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN"
    btw = [r for r in audit["tightened_rule_impact"]["blocked_rows"]
           if r["symbol"] == "BTWUSDT" and abs(float(r["net"]) - 25.86) < 0.05]
    assert btw, "收紧冷却必须报出 BTW 12-20 01:00 +25.86 被拦的影响"


def test_replay_12_19_final_snapshot_not_empty() -> None:
    path = ROOT / "logs" / "2026-12" / "2026-12-19" / "paper_trades.jsonl"
    info = dq.inspect_jsonl_file(str(path))
    assert info["state"] == "OK"
    assert info["rows"] == 8


# ---------------------------------------------------------------- 负控矩阵


def test_all_negative_controls_red(positions) -> None:
    audit = cda.build_cooldown_audit(positions)
    cases = nc.run_all_negative_controls({"positions": positions, "cooldown_audit": audit})
    failed = [c for c in cases if not c["observed_red"]]
    assert not failed, [(c["id"], c["expected_reason"], c["actual_reason"]) for c in failed]
    ids = {c["id"] for c in cases}
    for required in (
        "NC-COST-01", "NC-COST-05", "NC-COST-07", "NC-COST-09",
        "NC-DATA-01", "NC-DATA-03", "NC-DATA-04", "NC-DATA-05", "NC-DATA-06", "NC-DATA-07",
        "NC-DEN-01", "NC-DEN-06", "NC-DEN-07", "NC-DEN-08",
        "NC-STAT-02", "NC-STAT-05", "NC-STAT-06", "NC-STAT-07", "NC-STAT-09", "NC-STAT-10",
        "NC-RISK-01", "NC-RISK-02", "NC-RISK-03", "NC-RISK-04",
        "NC-POOL-01", "NC-POOL-02", "NC-POOL-03",
        "NC-COOL-01", "NC-COOL-02", "NC-COOL-03", "NC-COOL-04", "NC-COOL-05", "NC-COOL-06",
        "NC-SAFE-01",
    ):
        assert required in ids, f"缺少负控 {required}"
    assert all(c["category"] in {"cost", "data", "denominator", "stat", "risk", "pool", "cooldown", "safety"} for c in cases)


def test_negative_control_categories_cover_matrix() -> None:
    audit = cda.build_cooldown_audit(window_positions()[0])
    cases = nc.run_all_negative_controls({"positions": window_positions()[0], "cooldown_audit": audit})
    cats = {c["category"] for c in cases}
    assert cats == {"cost", "data", "denominator", "stat", "risk", "pool", "cooldown", "safety"}
    assert len(cases) >= 50


# ---------------------------------------------------------------- 数据状态机边界


def test_data_state_machine_rules(tmp_path: Path) -> None:
    # 目录不存在 -> NOT_RUN
    assert dq.inspect_jsonl_file(str(tmp_path / "missing" / "x.jsonl"))["state"] == "NOT_RUN"
    # 目录存在、文件缺失 -> INTERRUPTED
    (tmp_path / "d").mkdir()
    assert dq.inspect_jsonl_file(str(tmp_path / "d" / "x.jsonl"))["state"] == "INTERRUPTED"
    # 0 字节无回执 -> MISSING_OR_PARTIAL
    (tmp_path / "z").mkdir()
    p0 = tmp_path / "z" / "x.jsonl"
    p0.write_bytes(b"")
    assert dq.inspect_jsonl_file(str(p0))["state"] == "MISSING_OR_PARTIAL"
    # 0 字节有回执 -> EMPTY_VALID
    assert dq.inspect_jsonl_file(str(p0), upstream_empty_receipt=True)["state"] == "EMPTY_VALID"
    # .filepart -> PARTIAL
    (tmp_path / "z" / "x.jsonl.filepart").write_bytes(b"x")
    assert dq.inspect_jsonl_file(str(p0))["state"] == "PARTIAL"


def test_write_readback_detects_tamper(tmp_path: Path) -> None:
    p = tmp_path / "a.json"
    receipt = dq.write_artifact_with_readback(str(p), {"run_id": "ignored", "v": 1}, run_id="r1")
    assert receipt["readback_status"] == "MATCH"
    ok = dq.read_artifact_by_run_id(str(p), expected_run_id="r1", expected_sha256=receipt["sha256"])
    assert ok["status"] == "MATCH"
    p.write_text(p.read_text(encoding="utf-8") + " ", encoding="utf-8")
    bad = dq.read_artifact_by_run_id(str(p), expected_run_id="r1", expected_sha256=receipt["sha256"])
    assert bad["status"] == "CONFLICT"
    assert bad["reason_code"] == "READBACK_HASH_MISMATCH"
    wrong_id = dq.read_artifact_by_run_id(str(p), expected_run_id="r2")
    assert wrong_id["reason_code"] == "READBACK_RUN_ID_MISMATCH"


# ---------------------------------------------------------------- 统计工具边界


def test_cluster_permutation_reproducible_and_method_version() -> None:
    xs = [80 + i for i in range(20)]
    ys = [float((i * 7) % 11) for i in range(20)]
    blocks = [f"B{i // 4}" for i in range(20)]
    r1 = cluster_permutation_spearman(xs, ys, blocks, n_perm=200, seed=42)
    r2 = cluster_permutation_spearman(xs, ys, blocks, n_perm=200, seed=42)
    assert r1 == r2
    assert r1["method"] == "cluster_block_shuffle_v1"
    assert r1["n_blocks"] == 5


def test_effective_sample_size_and_mde() -> None:
    assert effective_sample_size([1, 1, 1, 1]) == 4.0
    assert effective_sample_size([4]) == 1.0
    mde_small = mde_two_sided(2.0, 100.0)
    mde_large = mde_two_sided(2.0, 25.0)
    assert mde_small < mde_large
    assert mde_two_sided(0.0, 10.0) is None


def test_verdict_priority_is_deterministic() -> None:
    v1 = crit.evaluate_strategy_verdict(cost_state="NO_EDGE_OR_COST_BOUND", ci_low=-1, ci_high=2,
                                        mde=1.0, target_effect=1.4)
    assert v1["verdict"] == "NO_EDGE_OR_COST_BOUND"
    v2 = crit.evaluate_strategy_verdict(cost_state="PASS", ci_low=-1, ci_high=2, mde=1.0,
                                        target_effect=1.4, cost_passes=True)
    assert v2["verdict"] == "NOT_ESTABLISHED"
    v3 = crit.evaluate_strategy_verdict(cost_state="PASS", ci_low=1, ci_high=2, mde=5.0,
                                        target_effect=1.4, cost_passes=True)
    assert v3["verdict"] == "UNDERPOWERED"
    v4 = crit.evaluate_strategy_verdict(cost_state="PASS", ci_low=1, ci_high=2, mde=0.5,
                                        target_effect=1.4, cost_passes=True)
    assert v4["verdict"] == "PASS"


def test_denominator_freeze_and_four_cell() -> None:
    frozen = crit.freeze_denominator(["a", "b", "c"], filter_spec={"w": 1})
    assert frozen["n"] == 3
    ok = crit.reconcile_denominator(frozen, started_n=3, reached_m=2, exited_k=1, undecided_j=0)
    assert ok["status"] == "PASS"
    bad = crit.reconcile_denominator(frozen, started_n=4, reached_m=4, exited_k=0, undecided_j=0)
    assert bad["reason_code"] == "DENOMINATOR_DRIFT_FROM_FROZEN"


def test_cooldown_boundary_rules() -> None:
    t0 = 1797100000
    assert cda.cooldown_decision(stop_timestamps=[], entry_ts=t0)["triggered"] is False
    assert cda.cooldown_decision(stop_timestamps=[t0 - 3600], entry_ts=t0)["triggered"] is False
    d = cda.cooldown_decision(stop_timestamps=[t0 - 10 * 3600, t0 - 2 * 3600], entry_ts=t0)
    assert d["triggered"] is True and d["reason_code"] == "SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN"
    # 48h 外不计数
    assert cda.cooldown_decision(stop_timestamps=[t0 - 48 * 3600 - 1, t0 - 10 * 3600], entry_ts=t0)["count_48h"] == 1
    # 48h 边界上计入
    assert cda.cooldown_decision(stop_timestamps=[t0 - 48 * 3600, t0 - 10 * 3600], entry_ts=t0)["count_48h"] == 2
    # 24h 边界严格小于
    assert cda.cooldown_decision(stop_timestamps=[t0 - 30 * 3600, t0 - 24 * 3600], entry_ts=t0)["triggered"] is False


# ---------------------------------------------------------------- health / healthcheck 接入


def test_health_v2_schema_and_fail_closed() -> None:
    from scripts.run_live_dry_run import write_health

    out = ROOT / "logs" / "_health_test"
    out.mkdir(parents=True, exist_ok=True)
    try:
        write_health(out, ["BTCUSDT", "ETHUSDT"], 0, "OK", {"source": "market_cap_rank"}, {}, 240,
                     run_id="r-test", manifest_hash="m" * 64)
        payload = json.loads((out / "health.json").read_text(encoding="utf-8"))
        assert validate_health_payload(payload, allow_not_run_cost=True) == []
        assert any(p.startswith("cost_state_fail_closed") for p in validate_health_payload(payload))
        assert payload["schema_version"] == 2
        assert payload["cost_state"] == "NOT_RUN"
        assert payload["cost_caliber"] == COST_CALIBER_VERSION
        assert payload["criterion_version"] == CRITERION_VERSION
        assert payload["universe_members_hash"]
        # 缺失字段 -> fail-closed
        broken = dict(payload)
        broken.pop("cost_state")
        assert any(p.startswith("missing_field:cost_state") for p in validate_health_payload(broken, allow_not_run_cost=True))
        # 把 UNKNOWN 映射成 OK/PASS 必须被拒
        forged = dict(payload, cost_state="UNKNOWN")
        assert any("cost_state_fail_closed" in p for p in validate_health_payload(forged, allow_not_run_cost=True))
        mutated = dict(payload, exchange_mutation_enabled=True)
        assert "exchange_mutation_enabled_not_false" in validate_health_payload(mutated, allow_not_run_cost=True)
    finally:
        for f in out.glob("*"):
            f.unlink()
        out.rmdir()


def test_healthcheck_cost_gate_nonzero_for_current_window() -> None:
    proc = subprocess.run(
        [sys.executable, "scripts/vps_dry_run_healthcheck.py",
         "--config", "configs/entry_chain.dry_run_fib_pa_v12.json", "--window", "12-12"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    assert proc.returncode != 0
    payload = json.loads(proc.stdout)
    assert payload["status"] == "failed"
    assert payload["cost_gate"]["status"] == "NO_EDGE_OR_COST_BOUND"
    assert payload["cost_gate"]["passes"] is False


def test_cost_caliber_and_criterion_registry_stable() -> None:
    meta = cost_caliber_metadata()
    assert meta["cost_caliber"] == COST_CALIBER_VERSION
    assert meta["cost_caliber_hash"] == cost_caliber_hash()
    assert len(cost_caliber_hash()) == 64
    assert criterion_hash() == criterion_hash()
    assert len(CRITERIA) >= 8
    assert all(c["must_fail_sample"].startswith("NC-") for c in CRITERIA)


# ---------------------------------------------------------------- 已生成的 run 目录可独立验证


def test_existing_strategy_optimization_runs_verify() -> None:
    base = ROOT / "reports" / "strategy_optimization"
    run_dirs = [p for p in sorted(base.glob("*")) if p.is_dir() and (p / "result.json").exists()] if base.exists() else []
    if not run_dirs:
        pytest.skip("尚未生成 reports/strategy_optimization/<run_id> 产物")
    from scripts.analysis.opt20261220.verify_run import verify_run

    for run_dir in run_dirs:
        if run_dir.name.startswith("dbg_"):
            continue
        report = verify_run(str(run_dir))
        assert report["status"] == "PASS", (run_dir.name, report["problems"])
