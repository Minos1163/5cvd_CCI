"""2026-12-26 离线研究与闭环控制装置单测（只读仓库快照，临时目录回放，不改任何生产账本/配置）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.observability.exit_spec import CANONICAL_EXIT_SPEC
from src.observability.paper_trading import PaperExitConfig
from scripts.analysis.opt20261226.ab_pairing import pair_positions
from scripts.analysis.opt20261226.closure_controls import (
    run_disabled_switch_byte_identity_replay,
    run_r04_circuit_and_cooldown_controls,
    run_r17_pairing_negative_controls,
)
from scripts.analysis.opt20261226.exit_sim import EXIT_PROFILES, simulate_exit
from scripts.analysis.opt20261226 import p2_shadow_lab as p2
from scripts.analysis.opt20261226.offline_studies_extra import (
    run_qnt_catchup_shadow,
    run_validator_governance,
)

ROOT = Path(__file__).resolve().parents[1]
CACHE_PATH = ROOT / "reports/strategy_optimization/20261226_study_cache/cache.json"


def test_exit_sim_legacy_tp_levels_match_canonical_spec() -> None:
    assert tuple(EXIT_PROFILES["legacy"]["tp_levels"]) == tuple(CANONICAL_EXIT_SPEC.tp_levels)
    assert tuple(EXIT_PROFILES["early_be_1r"]["tp_levels"]) == tuple(CANONICAL_EXIT_SPEC.tp_levels)
    for k, v in EXIT_PROFILES["legacy"].items():
        if k == "early_breakeven_enabled":
            continue
        assert EXIT_PROFILES["early_be_1r"][k] == v, f"early_be_1r 与 legacy 不一致字段: {k}"


def test_cost_over_risk_infers_initial_risk_when_missing() -> None:
    rows = [{"position_id": "x", "symbol": "XUSDT", "channel": "q1_trend_launch", "leverage": 1,
             "notional": 60.0, "stop_pct": 0.005, "cost": 0.12, "net_full": -1.0}]
    out = p2.cost_over_risk_stratified(rows)
    r0 = out["rows"][0]
    assert r0["initial_risk_usdt"] == pytest.approx(0.3)
    assert r0["cost_over_risk_empirical"] == pytest.approx(0.4)
    assert r0["cost_over_risk_theoretical"] == pytest.approx(0.4)
    assert r0["cost_over_risk_old_0_001_formula"] == pytest.approx(0.2)


def test_pair_positions_top5_retention_semantics_and_negatives() -> None:
    def rec(sym: str, ts: int, net: float, bnet: float) -> dict:
        return {"symbol": sym, "bar_open_time": ts, "entry_time": ts, "side": "SHORT",
                "signal_id": f"{sym}:{ts}:SHORT", "entry_config_hash": "h", "entry_channel": "main_direct",
                "admin_net_full": net, "natural_net_full": net, "closed": True, "natural_closed": True}

    b = [rec("A", 100, 10.0, 0), rec("B", 200, 20.0, 0), rec("C", 300, 30.0, 0), rec("D", 400, -5.0, 0)]
    t = [rec("A", 100, 5.0, 0), rec("B", 200, 0.0, 0), rec("C", 300, 30.0, 0), rec("D", 400, -5.0, 0)]
    b_nets = [10.0, 20.0, 30.0, -5.0]
    b_recs = []
    for r, bn in zip(b, b_nets):
        rr = dict(r)
        rr["admin_net_full"] = bn
        rr["natural_net_full"] = bn
        b_recs.append(rr)
    out = pair_positions({"legacy": b_recs, "t": t}, baseline_arm="legacy", treatment_arm="t")
    # 基线正收益前 3 笔合计 60；候选在这 3 笔上合计 5+0+30=35 -> 35/60
    assert out["top5_right_tail_retention"] == pytest.approx(35.0 / 60.0)
    assert out["top5_right_tail_retention_definition_version"] == "baseline-top5-net-retention-v1"
    assert out["four_cell_all_closed"] is True

    nc = run_r17_pairing_negative_controls()
    assert nc["all_pass"] is True


def test_h4_must_fail_truncation_paths_and_arm_summary() -> None:
    entries = [
        {"symbol": "FAKE", "side": "LONG", "entry_price": 100.0, "quantity": 10.0, "stop_pct": 0.01,
         "entry_ts": 1000, "signal_id": "FAKE:1000:LONG", "entry_config_hash": "h", "equity": 10000.0}
    ]
    # 单标的合成 bars 不足以触发真实候选统计，但必败路径与触发字段必须自洽
    bars = []
    for i in range(40):
        ts = 1000 + (i + 1) * 900
        bars.append({"timestamp": ts, "open": 100.0, "high": 100.3, "low": 99.7, "close": 100.0})
    out = p2.run_h4_exit_candidates(entries, {"FAKE": bars})
    assert out["must_fail_paths_detected"] is True
    assert all(p["diff"] < 0 for p in out["must_fail_early_be_truncation_paths"])
    assert out["early_be_entry_hit_count"] == 0 and out["not_exercised"] is True
    assert out["status"] == "NOT_EXERCISED" and out["passed"] is False
    assert "arm_summary" in out and "legacy" in out["arm_summary"]


def test_r04_and_byte_identity_controls() -> None:
    r04c = run_r04_circuit_and_cooldown_controls()
    assert r04c["all_pass"] is True, r04c["checks"]
    cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    fake_pos = []
    for sym, et in (("AAVEUSDT", 1797615000), ("ADAUSDT", 1797618600)):
        bs = cache["bars_15m"][sym]
        b0 = next(b for b in bs if int(b["timestamp"]) == et)
        fake_pos.append({"symbol": sym, "side": "SHORT", "entry_time": et, "entry_price": float(b0["open"]),
                         "quantity": 1.0, "leverage": 3, "stop_pct": 0.01, "channel": "main_direct"})
    ident = run_disabled_switch_byte_identity_replay(cache, fake_pos)
    assert ident["history_replay_byte_identical_when_disabled"] is True
    assert ident["paper_positions_raw_snapshot_all_keys_identical"] is False  # R-04 item 267-269 强制新字段
    assert "stop_provenance" in ident["paper_positions_added_keys_by_symbol_sample"]


def test_qnt_catchup_shadow_and_governance() -> None:
    q = run_qnt_catchup_shadow()
    assert q["qnt_catchup_status"] == "SHADOW_DONE"
    assert q["provenance"]["snapshot_unchanged_during_replay"] is True
    assert q["bar_integrity_independent_check"]["recomputed_gap_count"] == 0
    assert q["bar_integrity_independent_check"]["actual_bar_count"] == 1464
    bb = q["bookkeeping_bridge"]
    assert abs(bb["book_equity_bridge_residual"]) < 1e-8
    assert abs(bb["old_unrealized_gross_minus_exit_est_residual"]) < 1e-8
    assert abs(bb["old_paper_equity_json_reported_unrealized_pnl"] - 6.715915026588669) < 1e-9
    g = run_validator_governance()
    assert g["overall_governance_checks_pass"] is True
    assert g["meta_gate_probes"]["always_pass_dummy_gate"]["caught_by_meta_negative"] is True
    assert g["meta_gate_probes"]["always_reject_dummy_gate"]["caught_by_positive_controls"] is True


def test_h8_trials_auto_count_and_placebo_zero_guard() -> None:
    from scripts.analysis.opt20261226.p2_shadow_lab import h8_cooldown_with_placebo

    cands = [
        {"name": "c1_existing_4h", "window_h": 48, "min_stops": 1, "cooldown_h": 4},
        {"name": "c2_need_two_stops", "window_h": 1, "min_stops": 2, "cooldown_h": 24},
        {"name": "c3_need_three_stops", "window_h": 48, "min_stops": 3, "cooldown_h": 24},
    ]
    entries = [
        {"symbol": "AAAUSDT", "ts": 2000, "net": -5.0},
        {"symbol": "BBBUSDT", "ts": 2500, "net": 4.0},
    ]
    out = h8_cooldown_with_placebo(
        cands, [{"symbol": "AAAUSDT", "ts": 1000}], entries, seed=42,
    )
    assert out["cooldown_grid_trials"] == 3
    assert out["n_trials_counted"] == 3
    assert out["n_candidates"] == 3
    assert out["n_exercised"] == 1 and out["n_not_exercised"] == 2
    # 同标的冷却隔离：AAA 止损只拦截 AAA 入场，不拦截 BBB
    assert out["candidates"][0]["real"]["blocked_n"] == 1
    assert out["candidates"][0]["real"]["avoided_loss_usdt"] == 5.0
    # 零触发候选不得因 0 >= 0.8*0 被误判为 regime proxy
    for c in out["candidates"]:
        if c["real"]["blocked_n"] == 0:
            assert c["candidate_status"] == "NOT_EXERCISED"
            assert c["likely_regime_proxy"] is False
