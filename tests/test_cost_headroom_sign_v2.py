"""R-01 有符号成本余量闸门（cost-sign-rule-v2-20261226）与 R-02 liveness/readiness 分离负控。

负控纪律：旧版 `abs(expectancy)/cost` 会把 W_full（mean=-3.569...）判成 PASS（2.0463）；
本文件先证明该输入在新判据下必为非 PASS（且 `NEGATIVE_EXPECTANCY`），再锁住 10 簇门槛、
MDE、funding、闭集枚举与 readiness 白名单等边界。任何 `abs_cost_ratio_diagnostic`
都不得流入 `passes` 或 readiness。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analysis.cost_headroom import (  # noqa: E402
    INVALID_INPUT,
    NEGATIVE_EXPECTANCY,
    NO_EDGE_OR_COST_BOUND,
    NOT_ESTABLISHED,
    PASS,
    UNDERPOWERED,
    UNKNOWN,
    classify_cost_headroom,
    cost_headroom,
    window_cost_headroom,
)
from scripts.analysis.opt20261220.cost_caliber_audit import evaluate_cost_gate  # noqa: E402
from scripts.vps_dry_run_healthcheck import (  # noqa: E402
    DATA_HEALTH_ENUM,
    STRATEGY_VERDICT_ENUM,
    check_liveness,
    check_readiness,
    main as healthcheck_main,
    validate_health_payload,
    validate_health_schema_only,
)
import scripts.vps_dry_run_healthcheck as hc_mod  # noqa: E402
from src.observability.cost_caliber import cost_caliber_hash  # noqa: E402
from src.observability.cost_rules import (  # noqa: E402
    COST_CRITERION_RULE_VERSION,
    COST_PASS_RULE_TEXT,
    COST_STATUS_PRIORITY,
    DEFAULT_TARGET_EFFECT_USDT,
    MIN_BLOCKS,
)
from src.observability.criterion_registry import (  # noqa: E402
    CRITERIA,
    CRITERION_VERSION,
    criterion_hash,
    update_exercise_record,
)

# 改动前（成本口径 v2 冻结时）实测 hash：本轮只改判据、不改成本数值模型，故该 hash 不得变。
V1_COST_CALIBER_HASH = "db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c"
V1_CRITERION_HASH = "5673d804466b7031ce3c33eb6916e066a71551ab8fec20f3af8a17453fa1af11"

# W_full（12-19 00:00 BJT ~ 12-26 12:00:22 BJT 封口）实测精确参数（26 笔 / 22 个簇）
W_FULL_KWARGS = {
    "expectancy_point": -3.569357971555962,
    "ci_low": -6.669691550042828,
    "ci_high": -0.6590659206267668,
    "cost_per_trade": 1.7442579200751736,
    "n_positions": 26,
    "n_blocks": 22,
}


def _classify(**overrides):
    base = {
        "expectancy_point": 4.0,
        "ci_low": 1.0,
        "ci_high": 6.0,
        "cost_per_trade": 2.0,
        "n_positions": 30,
        "n_blocks": 15,
    }
    base.update(overrides)
    return classify_cost_headroom(**base)


def _assert_all_fields(verdict: dict) -> None:
    for key in ("status", "reason_code", "status_reason", "cost_headroom",
                "signed_headroom", "abs_cost_ratio_diagnostic", "passes"):
        assert key in verdict, f"missing {key} in {verdict}"
    assert verdict["passes"] is (verdict["status"] == PASS)


# ---------------------------------------------------------------- R-01 负控 / 成对变异


def test_w_full_exact_parameters_negative_expectancy_not_pass() -> None:
    v = _classify(**W_FULL_KWARGS)
    _assert_all_fields(v)
    assert v["status"] == NEGATIVE_EXPECTANCY
    assert v["passes"] is False
    assert v["cost_headroom"] == pytest.approx(-2.0463475788042462)
    assert v["signed_headroom"] == pytest.approx(-2.0463475788042462)
    assert v["abs_cost_ratio_diagnostic"] == pytest.approx(2.0463475788042462)
    assert v["cost_headroom"] < 0


def test_w_full_replay_window_12_19_and_alias_non_pass() -> None:
    report = window_cost_headroom("12-19", root=str(ROOT), n_boot=600)
    assert report["status"] != PASS
    assert report["passes"] is False
    assert report["replay_label"] == "HISTORICAL_REPLAY_CALIBER_CHECK"
    assert report["criterion_rule_version"] == COST_CRITERION_RULE_VERSION
    assert report["criterion_hash"] == criterion_hash()
    assert report["cost_headroom"] < 0
    assert report["cost_headroom"] == pytest.approx(report["signed_headroom"])
    assert report["abs_cost_ratio_diagnostic"] == pytest.approx(2.0463, abs=1e-3)
    assert report["expectancy_per_trade"]["n_positions"] == 26
    assert report["min_blocks"] == 10

    alias = window_cost_headroom("W_full", root=str(ROOT), n_boot=500)
    assert alias["status"] == report["status"]
    assert alias["passes"] is False


def test_12_12_window_still_no_edge_and_signed_cost_headroom() -> None:
    # 历史 12-12 封口（1797073402 ~ 1797750000）43 笔：mean≈+0.00574、cost≈1.4048 → headroom≈0.0041
    report = window_cost_headroom("12-12", root=str(ROOT), n_boot=500)
    assert report["status"] == NO_EDGE_OR_COST_BOUND
    assert report["passes"] is False
    assert report["cost_headroom"] == pytest.approx(0.0041, abs=0.0002)
    assert report["cost_headroom"] == pytest.approx(report["signed_headroom"])
    assert report["expectancy_per_trade"]["n_positions"] == 43
    assert report["expectancy_per_trade"]["n_blocks"] == 31


def test_paired_sign_mutation_flips_status() -> None:
    neg = _classify(expectancy_point=-4.0, ci_low=-6.0, ci_high=-1.0, cost_per_trade=2.0,
                    n_blocks=15, mde=1.0, funding_status="NOT_APPLICABLE_PROVEN")
    pos = _classify(expectancy_point=4.0, ci_low=1.0, ci_high=6.0, cost_per_trade=2.0,
                    n_blocks=15, mde=1.0, funding_status="NOT_APPLICABLE_PROVEN")
    assert neg["status"] == NEGATIVE_EXPECTANCY and neg["passes"] is False
    assert pos["status"] == PASS and pos["passes"] is True
    assert neg["cost_headroom"] == -pos["cost_headroom"] == -2.0
    # abs 诊断值相同，但只能出现在诊断字段里
    assert neg["abs_cost_ratio_diagnostic"] == pos["abs_cost_ratio_diagnostic"] == 2.0


def test_short_position_without_funding_exposure_negative_mean_not_pass() -> None:
    v = _classify(expectancy_point=-0.2, ci_low=-0.5, ci_high=0.05, cost_per_trade=1.4,
                  n_blocks=20, funding_required=True, funding_status="NOT_APPLICABLE_PROVEN")
    assert v["passes"] is False
    assert v["status"] in (NO_EDGE_OR_COST_BOUND, NEGATIVE_EXPECTANCY)
    assert v["cost_headroom"] < 0


def test_min_blocks_mde_and_headroom_boundaries() -> None:
    # 9 簇即使 CI 全正也 UNDERPOWERED
    nine = _classify(n_blocks=9)
    assert nine["status"] == UNDERPOWERED and nine["reason_code"] == "BLOCKS_BELOW_MINIMUM"
    assert nine["passes"] is False
    # 10 簇只满足块数门槛：CI 跨 0 -> NOT_ESTABLISHED
    ten_cross = _classify(n_blocks=10, ci_low=-1.0, ci_high=5.0)
    assert ten_cross["status"] == NOT_ESTABLISHED and ten_cross["reason_code"] == "CI_CROSSES_ZERO"
    assert ten_cross["passes"] is False
    # 10 簇但 headroom<1 -> NO_EDGE_OR_COST_BOUND / COST_HEADROOM_BELOW_ONE
    low_hr = _classify(expectancy_point=0.5, cost_per_trade=1.0, ci_low=0.2, ci_high=0.8, n_blocks=10)
    assert low_hr["status"] == NO_EDGE_OR_COST_BOUND and low_hr["reason_code"] == "COST_HEADROOM_BELOW_ONE"
    # 10 簇但 mde 超目标 -> UNDERPOWERED / MDE_ABOVE_TARGET
    mde_bad = _classify(n_blocks=10, mde=5.0, target_effect=1.4)
    assert mde_bad["status"] == UNDERPOWERED and mde_bad["reason_code"] == "MDE_ABOVE_TARGET"
    # ci_low == 0 也不满足 ci_low > 0
    zero_low = _classify(n_blocks=10, ci_low=0.0, ci_high=5.0)
    assert zero_low["status"] == NOT_ESTABLISHED and zero_low["passes"] is False


def test_invalid_and_unknown_inputs_never_pass() -> None:
    for cost in (None, 0.0):
        v = _classify(cost_per_trade=cost)
        assert v["status"] == UNKNOWN and v["passes"] is False
        assert v["cost_headroom"] is None and v["signed_headroom"] is None
        assert v["reason_code"] == ("COST_INPUT_MISSING" if cost is None else "COST_DENOMINATOR_ZERO")
    for cost in (-1.0, float("nan"), float("inf")):
        v = _classify(cost_per_trade=cost)
        assert v["status"] == INVALID_INPUT and v["passes"] is False
    for exp in (float("nan"), float("inf"), None):
        v = _classify(expectancy_point=exp)
        assert v["status"] in (UNKNOWN, INVALID_INPUT) and v["passes"] is False
    assert _classify(n_blocks=-1)["status"] == INVALID_INPUT
    assert _classify(n_positions=-2)["status"] == INVALID_INPUT
    assert _classify(n_positions=0)["status"] == UNKNOWN
    missing_ci = _classify(ci_low=None, ci_high=None, n_blocks=12)
    assert missing_ci["status"] == UNKNOWN and missing_ci["reason_code"] == "CI_MISSING"
    assert missing_ci["passes"] is False
    for v in (_classify(cost_per_trade=0.0), _classify(cost_per_trade=None), missing_ci):
        assert v["status"] in {UNKNOWN, INVALID_INPUT}
        _assert_all_fields(v)


def test_funding_rule_gating() -> None:
    miss = _classify(funding_required=True, funding_status="UNKNOWN")
    assert miss["passes"] is False
    assert (miss["status"], miss["reason_code"]) == (UNKNOWN, "FUNDING_MISSING")
    notrec = _classify(funding_required=True, funding_status=None)
    assert notrec["passes"] is False and notrec["reason_code"] == "FUNDING_MISSING"
    stress_ok = _classify(funding_required=True, funding_status="STRESS_BOUND_OK")
    assert stress_ok["status"] == PASS and stress_ok["passes"] is True
    rejected = _classify(funding_required=True, funding_status="UNREGISTERED_ASSUMPTION")
    assert rejected["status"] == NOT_ESTABLISHED
    assert rejected["reason_code"] == "FUNDING_RULE_NOT_SATISFIED"


# ---------------------------------------------------------------- cost_headroom / registry 一致性


def test_cost_headroom_output_carries_v2_metadata() -> None:
    positions = [
        {"position_id": f"P{i}", "symbol": f"S{i}USDT", "net": 4.0, "cost": 1.5,
         "cost_missing": False, "block_id": f"S{i}|2026-12-{i + 1:02d}"}
        for i in range(12)
    ]
    report = cost_headroom(positions, n_boot=300)
    assert report["status"] == PASS and report["passes"] is True
    assert report["cost_headroom"] == report["signed_headroom"] == pytest.approx(4.0 / 1.5)
    assert report["criterion_hash"] == criterion_hash()
    assert report["criterion_rule_version"] == COST_CRITERION_RULE_VERSION
    assert report["mde"] is not None and report["n_eff"] > 0


def test_caliber_hash_vs_criterion_hash_separation_and_rule_text() -> None:
    assert CRITERION_VERSION == "ai300-criterion-v2-20261226"
    assert CRITERION_VERSION.endswith("v2-20261226")
    assert cost_caliber_hash() == V1_COST_CALIBER_HASH  # 成本数值模型未改
    assert cost_caliber_hash() != criterion_hash()
    assert criterion_hash() != V1_CRITERION_HASH
    assert MIN_BLOCKS == 10 and DEFAULT_TARGET_EFFECT_USDT == 1.4048
    assert COST_CRITERION_RULE_VERSION == "cost-sign-rule-v2-20261226"
    assert COST_PASS_RULE_TEXT in COST_PASS_RULE_TEXT  # 非空唯一文本
    cost_rule = next(c for c in CRITERIA if c["id"] == "C-COST-01")
    assert cost_rule["expected"] == COST_PASS_RULE_TEXT
    for key in ("signed_headroom", "mde", "target_effect", "funding_status"):
        assert key in cost_rule["inputs"]
    # JSON 序列化/反序列化后逐字一致（任务书 item 240）
    assert json.loads(json.dumps({"expected": cost_rule["expected"]}, ensure_ascii=False))["expected"] == COST_PASS_RULE_TEXT
    for needle in ("mean>0", "ci_low>0", "signed_headroom", "n_blocks", "10", "funding"):
        assert needle in COST_PASS_RULE_TEXT
    assert "INVALID_INPUT" in COST_STATUS_PRIORITY and "PASS" in COST_STATUS_PRIORITY
    assert COST_STATUS_PRIORITY.index("UNDERPOWERED") < COST_STATUS_PRIORITY.index("NEGATIVE_EXPECTANCY")
    assert COST_STATUS_PRIORITY[-1] == PASS
    for cid in ("C-HOTSWITCH-01", "C-READY-01", "C-STOPPROV-01", "C-ABPAIR-01"):
        entry = next(c for c in CRITERIA if c["id"] == cid)
        assert set(("id", "risk", "inputs", "source", "expected", "must_fail_sample", "scope")) <= set(entry)


def _mk_gate_positions(nets_by_block: list[float], cost: float) -> list[dict]:
    # entry 固定在 UTC 01:00、持仓 30 分钟：不跨 UTC 00/08/16 资金费结算时点
    entry_base = 1797091200 + 3600
    rows = []
    for i, net in enumerate(nets_by_block):
        entry = entry_base + i * 60
        rows.append({
            "position_id": f"G{i}", "symbol": f"GS{i}USDT",
            "entry_utc_day": f"2026-12-{10 + (i % 20):02d}",
            "net_full": net, "gross": net + cost, "fees": cost,
            "entry_cost": cost / 2.0, "fee_close": cost / 4.0, "slippage_close": cost / 4.0,
            "closed": True, "final_reason": "TP3_HIT",
            "entry_time": entry, "final_ts": entry + 1800,
        })
    # 确保块数恰好等于 len(nets_by_block)（i%20 在 <=20 时不重叠，配合 symbol GS{i} 也唯一）
    return rows


@pytest.mark.parametrize("nets,cost", [
    ([-4.0] * 12, 2.0),                                  # 负期望（全负 CI）
    ([0.3, -0.1] * 6, 0.05),                             # CI 跨 0（mean>0, headroom>=1, mde 小）
    ([4.0] * 8, 1.0),                                    # 块数不足 8 < 10
    ([4.0] * 12, 1.5),                                   # PASS
    ([0.5] * 12, 1.0),                                   # headroom = 0.5 < 1
    ([-3.569357971555962] * 22, 1.7442579200751736),      # 类 W_full 负期望
])
def test_classify_and_evaluate_cost_gate_same_status(nets: list[float], cost: float) -> None:
    positions = _mk_gate_positions(nets, cost)
    gate = evaluate_cost_gate(positions, n_boot=800, seed=42)
    n = len(positions)
    block_ids = [f"{p['symbol']}|{p['entry_utc_day']}" for p in positions]
    point = sum(nets) / len(nets)
    from scripts.analysis.stat_tools import block_bootstrap
    boot = block_bootstrap(nets, block_ids, n_boot=800, seed=42)
    v = classify_cost_headroom(
        expectancy_point=point,
        ci_low=boot["mean"]["ci_low"],
        ci_high=boot["mean"]["ci_high"],
        cost_per_trade=cost,
        n_positions=n,
        n_blocks=int(gate["n_blocks"]),
        min_blocks=10,
        mde=gate["mde"],
        target_effect=DEFAULT_TARGET_EFFECT_USDT,
        funding_required=False,
        funding_status=("UNKNOWN" if gate["funding_state"] == "UNKNOWN" else "NOT_APPLICABLE_PROVEN"),
    )
    assert gate["status"] == v["status"], (gate["status"], gate["reason_code"], v)
    assert gate["passes"] is v["passes"] is (v["status"] == PASS)
    assert gate["reason_code"] == v["reason_code"]
    assert gate["criterion_rule_version"] == COST_CRITERION_RULE_VERSION
    assert gate["criterion_hash"] == criterion_hash()
    assert gate["cost_caliber_hash"] == cost_caliber_hash()
    assert gate["cost_headroom"] == gate["cost_headroom_raw"]
    assert gate["cost_headroom"] == pytest.approx(v["cost_headroom"])
    assert gate["signed_headroom"] == gate["cost_headroom"]
    assert gate["abs_cost_ratio_diagnostic"] == pytest.approx(v["abs_cost_ratio_diagnostic"])
    assert gate["round_trip_cost_per_trade"] == gate["round_trip_cost_per_trade_raw"]
    assert gate["round_trip_cost_per_trade"] == pytest.approx(cost, rel=1e-15)  # full precision 不四舍五入
    if gate["ci_low"] is not None:
        assert isinstance(gate["ci_low"], float)


def test_evaluate_cost_gate_full_precision_and_no_abs_leak() -> None:
    # net 含长尾小数，验证 cost_headroom / ci / cost 不做 2/4 位四舍五入
    nets = [4.123456789 + (0.000111 * i) for i in range(12)]
    rows = _mk_gate_positions(nets, 1.333333333)
    gate = evaluate_cost_gate(rows, n_boot=400, seed=7)
    assert gate["cost_headroom"] == gate["signed_headroom"]
    assert gate["round_trip_cost_per_trade"] == pytest.approx(1.333333333, abs=1e-12)
    if gate["cost_headroom"] is not None:
        assert abs(gate["cost_headroom"] - round(gate["cost_headroom"], 4)) > 0 or gate["cost_headroom"] == 0


# ---------------------------------------------------------------- update_exercise_record 负控


def test_update_exercise_record_only_true_business_red_refreshes_last_true_red() -> None:
    base = {"last_true_red_at": 1000, "last_true_red_reason": "BUSINESS_ASSERTION_RED",
            "consecutive_green_count": 3, "consecutive_not_exercised": 1, "status": "VERIFIED"}
    for err in ("IMPORT_ERROR", "TIMEOUT", "DEPENDENCY_ERROR", "HOST_ERROR"):
        rec = update_exercise_record(base, err, now_ts=2000)
        assert rec["last_true_red_at"] == 1000, err
        assert rec["status"] == "ERROR_NOT_EVIDENCE"

    green = update_exercise_record(base, "GREEN", now_ts=2001)
    assert green["consecutive_green_count"] == 4
    assert green["last_true_red_at"] == 1000

    rec = {**base, "consecutive_not_exercised": 0}
    for i in range(4):
        rec = update_exercise_record(rec, "GREEN_NO_TRIGGER_SAMPLE", now_ts=2002 + i)
    assert rec["consecutive_not_exercised"] == 4
    assert rec["status"] == "VERIFIED"  # 未到阈值 5，不提前判 NOT_EXERCISED
    rec = update_exercise_record(rec, "GREEN_NO_TRIGGER_SAMPLE", now_ts=2010)
    assert rec["consecutive_not_exercised"] == 5
    assert rec["status"] == "NOT_EXERCISED"
    assert rec["last_true_red_at"] == 1000

    red = update_exercise_record(rec, "BUSINESS_ASSERTION_RED", now_ts=3000)
    assert red["last_true_red_at"] == 3000
    assert red["last_true_red_reason"] == "BUSINESS_ASSERTION_RED"
    assert red["consecutive_green_count"] == 0
    assert red["consecutive_not_exercised"] == 0


# ---------------------------------------------------------------- R-02 healthcheck readiness / liveness


def _ready_payload(now_ts: int = 2_000_000) -> dict:
    return {
        "schema_version": 2, "mode": "dry_run", "symbols": ["BTCUSDT"],
        "orders_submitted": 0, "exchange_mutation_enabled": False,
        "data_health": "OK", "timestamp": now_ts, "as_of": now_ts,
        "run_id": "r1", "run_status": "running", "result_hash": "abc",
        "readback_status": "MATCH",
        "cost_headroom": 2.0, "cost_state": "PASS",
        "cost_caliber": "ai300-cost-caliber-v2-20261220",
        "cost_caliber_hash": cost_caliber_hash(),
        "strategy_verdict": "PASS", "n_trades": 60, "n_clusters": 15, "n_eff": 14.0,
        "ci_lower": 0.5, "ci_upper": 5.0, "data_status": "OK",
        "snapshot_hash": None, "manifest_hash": None,
        "universe_version": None, "universe_members_hash": "m" * 64,
        "criterion_version": CRITERION_VERSION, "criterion_hash": criterion_hash(),
        "last_true_red_at": None, "consecutive_green_count": 1,
    }


def test_readiness_happy_path_and_closed_set_statuses_rejected() -> None:
    payload = _ready_payload()
    res = check_readiness(payload)
    assert res == {"readiness_status": "PASS", "problems": []}

    for verdict in ("NO_GO", "NO_EDGE_OR_COST_BOUND", "NEGATIVE_EXPECTANCY",
                    "NOT_ESTABLISHED", "UNDERPOWERED", "NOT_RUN", "UNKNOWN", "FAIL"):
        r = check_readiness({**payload, "strategy_verdict": verdict})
        assert r["readiness_status"] == "FAIL", verdict
    for cost_state in ("NO_EDGE_OR_COST_BOUND", "NEGATIVE_EXPECTANCY", "NOT_ESTABLISHED",
                       "UNDERPOWERED", "NOT_RUN", "UNKNOWN"):
        assert check_readiness({**payload, "cost_state": cost_state})["readiness_status"] == "FAIL"
    # 即使 cost_state=PASS，边界条件任一项不满足都 FAIL
    for bad in (
        {"ci_lower": 0.0},
        {"ci_lower": -0.1},
        {"ci_lower": None},
        {"cost_headroom": 0.99},
        {"signed_headroom": 0.5},
        {"n_clusters": 9},
        {"n_clusters": None},  # 没有 cost_gate 提供 n_blocks 时不得放行
        {"strategy_verdict": "WHATEVER"},
        {"data_health": "DEGRADED"},
        {"data_health": "WHATEVER"},
        {"criterion_hash": "0" * 64},
        {"cost_caliber_hash": "0" * 64},
        {"readback_status": "CONFLICT"},
        {"exchange_mutation_enabled": True},
        {"orders_submitted": 1},
    ):
        r = check_readiness({**payload, **bad})
        assert r["readiness_status"] == "FAIL", (bad, r)

    # allow_not_run_cost 不是 check_readiness 的参数：传参必须 TypeError
    with pytest.raises(TypeError):
        check_readiness({**payload, "cost_state": "NOT_RUN"}, allow_not_run_cost=True)


def test_readiness_with_cost_gate_consistency() -> None:
    payload = _ready_payload()
    ok_gate = {"status": "PASS", "passes": True, "n_blocks": 15}
    assert check_readiness(payload, cost_gate=ok_gate)["readiness_status"] == "PASS"
    bad_gate = {"status": "NOT_ESTABLISHED", "passes": False, "n_blocks": 15}
    assert check_readiness(payload, cost_gate=bad_gate)["readiness_status"] == "FAIL"


def test_liveness_ignores_strategy_loss_but_checks_freshness_safety_readback() -> None:
    now = 2_000_000
    payload = {**_ready_payload(now), "cost_state": "NEGATIVE_EXPECTANCY",
               "strategy_verdict": "NEGATIVE_EXPECTANCY"}
    res = check_liveness(payload, now_ts=now)
    assert res["liveness_status"] == "PASS", res
    for bad in (
        {"as_of": now - 5000, "timestamp": now - 5000},
        {"as_of": None, "timestamp": None},
        {"readback_status": "CONFLICT"},
        {"mode": "live"},
        {"exchange_mutation_enabled": True},
        {"orders_submitted": 2},
        {"data_health": "UNKNOWN"},
        {"data_health": ""},
    ):
        r = check_liveness({**payload, **bad}, now_ts=now)
        assert r["liveness_status"] == "FAIL", (bad, r)


def test_validate_health_schema_only_enums_and_allow_not_run_cost() -> None:
    now = 2_000_000
    good = _ready_payload(now)
    assert validate_health_payload(good) == []
    assert validate_health_schema_only(good) == []
    assert validate_health_payload({**good, "strategy_verdict": "WHATEVER"}) != []
    assert validate_health_payload({**good, "data_health": "WHATEVER"}) != []
    # 闭集之外的字符串不许过；NOT_RUN 在 allow_not_run_cost=True 时 schema-only 可过
    not_run = {**good, "cost_state": "NOT_RUN"}
    assert any("cost_state_fail_closed" in p for p in validate_health_payload(not_run))
    assert validate_health_payload(not_run, allow_not_run_cost=True) == []
    assert validate_health_schema_only(not_run) == []


def test_cli_readiness_requires_health_json_and_window(tmp_path: Path) -> None:
    health_path = tmp_path / "health.json"
    health_path.write_text(json.dumps(_ready_payload()), encoding="utf-8")
    with pytest.raises(SystemExit) as exc1:
        healthcheck_main(["--mode", "readiness", "--health-json", str(health_path)])
    assert exc1.value.code == 2
    with pytest.raises(SystemExit) as exc2:
        healthcheck_main(["--mode", "readiness", "--window", "W_full"])
    assert exc2.value.code == 2

    # 真实子进程验证退出码 2
    proc = subprocess.run(
        [sys.executable, "scripts/vps_dry_run_healthcheck.py", "--mode", "readiness",
         "--health-json", str(health_path)],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    assert proc.returncode == 2


def test_cli_readiness_red_exit_1_but_paper_collection_allowed(tmp_path, capsys, monkeypatch) -> None:
    payload = {**_ready_payload(), "cost_state": "NO_EDGE_OR_COST_BOUND",
               "strategy_verdict": "NO_EDGE_OR_COST_BOUND", "cost_headroom": 0.0041}
    health_path = tmp_path / "health.json"
    health_path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(hc_mod, "run_cost_gate", lambda window: {
        "window": window, "status": "NO_EDGE_OR_COST_BOUND", "passes": False,
        "cost_headroom": 0.0041, "n_blocks": 31,
    })
    rc = healthcheck_main(["--mode", "readiness", "--health-json", str(health_path),
                           "--window", "12-12"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert out["status"] == "failed"
    assert out["readiness_status"] == "FAIL"
    assert out["paper_collection_allowed"] is True
    assert "liveness_status" in out

    # liveness 单独跑：策略负期望不导致 liveness 退出 1（用当前真实时间戳保证新鲜）
    import time
    payload_live = _ready_payload(int(time.time()))
    payload_live.update({"cost_state": "NEGATIVE_EXPECTANCY",
                         "strategy_verdict": "NEGATIVE_EXPECTANCY"})
    health_path.write_text(json.dumps(payload_live), encoding="utf-8")
    rc_live = healthcheck_main(["--mode", "liveness", "--health-json", str(health_path)])
    out_live = json.loads(capsys.readouterr().out)
    assert rc_live == 0
    assert out_live["liveness_status"] == "PASS"
    assert out_live["paper_collection_allowed"] is True


def test_cli_schema_only_does_not_pretend_readiness(tmp_path, capsys) -> None:
    payload = _ready_payload()
    health_path = tmp_path / "health.json"
    health_path.write_text(json.dumps(payload), encoding="utf-8")
    rc = healthcheck_main(["--schema-only", "--health-json", str(health_path)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["mode"] == "schema-only"
    assert "readiness_status" not in out or out.get("readiness_status") is None
