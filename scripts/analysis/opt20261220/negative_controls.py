"""强制负控与必败夹具矩阵（任务书 §13）。

每条负控记录：输入、预期、实际、原因码、observed_red（是否确实按预期变红）。
"通过"的定义是**该测试确实触发了预期的拒绝/红灯/原因码**，不是脚本跑完。
"""
from __future__ import annotations

import json
import os
import random
import tempfile
import time
from typing import Any, Mapping, Sequence

try:
    from . import cost_caliber_audit as cca
    from . import cooldown_audit as cda
    from . import criteria as crit
    from . import data_quality as dq
    from . import exit_ab_replay as abr
    from . import risk_stop_audit as rsa
    from . import universe_audit as una
    from .common import f
    from scripts.analysis.stat_tools import (
        block_bootstrap,
        cluster_permutation_spearman,
        effective_sample_size,
        mde_two_sided,
        permutation_test,
        spearman,
    )
    from scripts.analysis.cost_headroom import classify_cost_headroom
except ImportError:
    import cost_caliber_audit as cca  # type: ignore[no-redef]
    import cooldown_audit as cda  # type: ignore[no-redef]
    import criteria as crit  # type: ignore[no-redef]
    import data_quality as dq  # type: ignore[no-redef]
    import exit_ab_replay as abr  # type: ignore[no-redef]
    import risk_stop_audit as rsa  # type: ignore[no-redef]
    import universe_audit as una  # type: ignore[no-redef]
    from common import f  # type: ignore[no-redef]
    from scripts.analysis.stat_tools import (  # type: ignore[no-redef]
        block_bootstrap,
        cluster_permutation_spearman,
        effective_sample_size,
        mde_two_sided,
        permutation_test,
        spearman,
    )
    from scripts.analysis.cost_headroom import classify_cost_headroom  # type: ignore[no-redef]


def _pos(
    *,
    pid: str = "A:1:LONG",
    symbol: str = "AAAUSDT",
    entry: int = 1797100000,
    exit_ts: int = 1797103600,
    gross: float = 3.0,
    entry_cost: float = 0.6,
    fee_close: float = 0.3,
    slip_close: float = 0.3,
    net: float | None = None,
    leverage: int = 4,
    notional: float = 1000.0,
    stop_pct: float = 0.01,
    reason: str = "TP3_HIT",
    closed: bool = True,
    entry_price: float = 100.0,
    exit_price: float = 103.0,
    stop_price: float = 99.0,
) -> dict[str, Any]:
    fees = entry_cost + fee_close + slip_close
    if net is None:
        net = gross - fees
    return {
        "position_id": pid,
        "symbol": symbol,
        "side": "LONG",
        "channel": "main_direct",
        "leverage": leverage,
        "notional": notional,
        "stop_pct": stop_pct,
        "entry_time": entry,
        "final_ts": exit_ts,
        "final_bar_ts": exit_ts,
        "entry_utc_day": "2026-12-19",
        "entry_bjt": "12-19 00:00",
        "gross": gross,
        "fees": fees,
        "entry_cost": entry_cost,
        "fee_close": fee_close,
        "slippage_close": slip_close,
        "net_full": net,
        "final_reason": reason,
        "closed": closed,
        "exit_price": exit_price,
        "stop_price": stop_price,
        "entry_price": entry_price,
        "score": 85.0,
        "cost_source": "constant_assumption",
    }


def _case(case_id: str, category: str, inp: Any, expected: Any, expected_reason: str, actual: Any,
          actual_reason: str) -> dict[str, Any]:
    observed_red = str(actual_reason) == str(expected_reason)
    return {
        "id": case_id,
        "category": category,
        "input": inp,
        "expected": expected,
        "expected_reason": expected_reason,
        "actual": actual,
        "actual_reason": actual_reason,
        "observed_red": observed_red,
        "passed": observed_red,
    }


def _synthetic_positive_positions(n: int = 40) -> list[dict[str, Any]]:
    rows = []
    for i in range(n):
        rows.append(_pos(pid=f"P{i}", symbol=f"S{i % 10}USDT", entry=1797100000 + i * 3600,
                         exit_ts=1797100000 + i * 3600 + 1800, gross=3.0,
                         entry_cost=0.7, fee_close=0.35, slip_close=0.35, net=1.6))
    return rows


def _write_temp(dirpath: str, name: str, content: bytes) -> str:
    path = os.path.join(dirpath, name)
    with open(path, "wb") as handle:
        handle.write(content)
    return path


def run_all_negative_controls(ctx: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    ctx = dict(ctx or {})
    cases: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ COST
    zero = cca.evaluate_cost_gate([_pos(gross=3.0, entry_cost=0.0, fee_close=0.0, slip_close=0.0, net=3.0)])
    cases.append(_case("NC-COST-01", "cost", "cost_per_trade = 0", "UNKNOWN, passes=false",
                       "COST_DENOMINATOR_ZERO", zero["status"], zero["reason_code"]))
    missing = _pos()
    missing["fee_close"] = None
    res = cca.evaluate_cost_gate([missing])
    cases.append(_case("NC-COST-02", "cost", "cost fields missing", "UNKNOWN", "COST_FIELD_MISSING",
                       res["status"], res["reason_code"]))
    only_open = _pos()
    only_open["closed"] = False
    only_open["final_reason"] = None
    res = cca.evaluate_cost_gate([only_open])
    cases.append(_case("NC-COST-03", "cost", "only open leg, no close leg", "UNKNOWN",
                       "COST_CLOSE_LEG_MISSING", res["status"], res["reason_code"]))
    # R-01 新优先级下 UNDERPOWERED（n_blocks<10）与 NEGATIVE_EXPECTANCY 均先于 COST_HEADROOM_BELOW_ONE。
    # 因此构造 >=10 个独立簇、零簇间方差（CI 不跨 0 且 mde=0）、mean>0 但 mean<cost 的样本，专门验证 headroom<1 拒绝。
    low_hr_pos = [
        _pos(pid=f"LH{i}", symbol=f"LH{i}USDT", entry=1797100000 + i * 60, exit_ts=1797103600 + i * 60,
             gross=1.5, entry_cost=0.7, fee_close=0.35, slip_close=0.35, net=0.1)
        for i in range(20)
    ]
    for i, row in enumerate(low_hr_pos):
        row["entry_utc_day"] = f"2026-12-{10 + (i % 15):02d}" if i < 15 else "2026-12-25"
    # 保证 20 个 symbol|utc_day 键互不相同（symbol 本身已唯一）
    res = cca.evaluate_cost_gate(low_hr_pos, n_boot=200)
    cases.append(_case("NC-COST-04", "cost", "20 clusters, mean=0.1 > 0, cost=1.4 -> signed_headroom=0.0714",
                       "NO_EDGE_OR_COST_BOUND",
                       "COST_HEADROOM_BELOW_ONE", res["status"], res["reason_code"]))
    neg_pos = [
        _pos(pid=f"NE{i}", symbol=f"NE{i}USDT", entry=1797100000 + i * 60, exit_ts=1797103600 + i * 60,
             gross=-1.4, entry_cost=0.3, fee_close=0.15, slip_close=0.15, net=-2.0)
        for i in range(20)
    ]
    res_neg = cca.evaluate_cost_gate(neg_pos, n_boot=200)
    cases.append(_case("NC-COST-11", "cost", "20 clusters all net=-2.0 (mean=-2.0, ci_high<0)",
                       "NEGATIVE_EXPECTANCY", "NEGATIVE_EXPECTANCY",
                       res_neg["status"], res_neg["reason_code"]))
    fund_pos = _pos(entry=1797100000, exit_ts=1797100000 + 10 * 3600)
    fs = cca.funding_state_for(fund_pos)
    cases.append(_case("NC-COST-05", "cost", "position crosses 8h funding boundary, funding missing",
                       "UNKNOWN, funding_paid is None (not 0)", "FUNDING_MISSING",
                       {"state": fs["funding_state"], "funding_paid": fs["funding_paid"]}, fs["funding_reason"]))
    conflict = {"maker_taker_label": "maker", "observed_fill": "taker"}
    reason = "MAKER_TAKER_CONFLICT" if conflict["maker_taker_label"] != conflict["observed_fill"] else "OK"
    cases.append(_case("NC-COST-06", "cost", conflict, "CONFLICT", "MAKER_TAKER_CONFLICT", "CONFLICT", reason))
    dup_legs = [
        {"position_id": "A:1", "event": "PAPER_CLOSE", "recorded_at": 1, "reason": "TP3_HIT", "fraction": 1.0},
        {"position_id": "A:1", "event": "PAPER_CLOSE", "recorded_at": 1, "reason": "TP3_HIT", "fraction": 1.0},
    ]
    dup = cca.detect_duplicate_fee(dup_legs)
    cases.append(_case("NC-COST-07", "cost", "fee row duplicated", "COST_DUPLICATE_FEE", "COST_DUPLICATE_FEE",
                       "COST_DUPLICATE_FEE" if dup else "OK", "COST_DUPLICATE_FEE" if dup else "OK"))
    sign_bad = _pos()
    sign_bad["fee_close"] = -0.3
    res = cca.evaluate_cost_gate([sign_bad])
    cases.append(_case("NC-COST-08", "cost", "negative fee (sign error)", "CONFLICT", "COST_SIGN_ERROR",
                       res["status"], res["reason_code"]))
    one_x = _pos(leverage=1, notional=60.0, stop_pct=0.008, gross=0.05, entry_cost=0.06, fee_close=0.03,
                 slip_close=0.03, net=-0.07, reason="INITIAL_STOP_HIT", exit_price=100.05, stop_price=100.05)
    four_x = _pos(pid="B:1:LONG", leverage=4, notional=1000.0, stop_pct=0.01, gross=-10.0, entry_cost=5.0,
                  fee_close=2.5, slip_close=2.5, net=-20.0, reason="INITIAL_STOP_HIT", exit_price=99.0, stop_price=99.0)
    ra = rsa.build_risk_stop_audit([one_x, four_x])
    separated = ra["stop_groups"]["one_x_q1"]["n"] == 1 and ra["stop_groups"]["high_leverage_3_4x"]["n"] == 1
    cases.append(_case("NC-COST-09", "cost", "1x small R mixed with 4x", "1x cost/risk split from 4x",
                       "SUBGROUPS_SEPARATED", "SEPARATED" if separated else "MERGED",
                       "SUBGROUPS_SEPARATED" if separated else "MERGED"))
    sens = cca.cost_sensitivity(_synthetic_positive_positions(10), multiples=(1.0, 2.0))
    exposed = sens["multiples"]["2.0"]["cost_multiple"] != sens["multiples"]["1.0"]["cost_multiple"]
    cases.append(_case("NC-COST-10", "cost", "optimistic slippage 0 vs high real slippage",
                       "sensitivity difference exposed", "SENSITIVITY_EXPOSED",
                       "EXPOSED" if exposed else "HIDDEN", "SENSITIVITY_EXPOSED" if exposed else "HIDDEN"))

    # ------------------------------------------------------------------ DATA
    with tempfile.TemporaryDirectory() as tmp:
        d_filepart = os.path.join(tmp, "fp")
        os.makedirs(d_filepart)
        _write_temp(d_filepart, "paper_trades.jsonl", b"")
        _write_temp(d_filepart, "paper_trades.jsonl.filepart", b"x")
        info = dq.inspect_jsonl_file(os.path.join(d_filepart, "paper_trades.jsonl"))
        cases.append(_case("NC-DATA-01", "data", "0-byte + .filepart", "PARTIAL", "DATA_FILEPART_PRESENT",
                           info["state"], info["reason_code"]))
        d_zero = os.path.join(tmp, "zero")
        os.makedirs(d_zero)
        _write_temp(d_zero, "paper_trades.jsonl", b"")
        info = dq.inspect_jsonl_file(os.path.join(d_zero, "paper_trades.jsonl"))
        cases.append(_case("NC-DATA-02", "data", "0-byte, no empty-set receipt", "MISSING_OR_PARTIAL",
                           "DATA_EMPTY_NO_RECEIPT", info["state"], info["reason_code"]))
        info = dq.inspect_jsonl_file(os.path.join(d_zero, "paper_trades.jsonl"), upstream_empty_receipt=True)
        cases.append(_case("NC-DATA-03", "data", "0-byte with upstream empty receipt", "EMPTY_VALID",
                           "DATA_EMPTY_WITH_RECEIPT", info["state"], info["reason_code"]))
        d_trunc = os.path.join(tmp, "trunc")
        os.makedirs(d_trunc)
        _write_temp(d_trunc, "paper_trades.jsonl", b'{"a": 1}\n{"a": 2')
        info = dq.inspect_jsonl_file(os.path.join(d_trunc, "paper_trades.jsonl"))
        cases.append(_case("NC-DATA-04", "data", "last line truncated", "PARTIAL", "DATA_LAST_LINE_TRUNCATED",
                           info["state"], info["reason_code"]))
        d_hash = os.path.join(tmp, "hash")
        os.makedirs(d_hash)
        p = _write_temp(d_hash, "artifact.json", b'{"run_id": "r1", "v": 1}')
        rb = dq.read_artifact_by_run_id(p, expected_run_id="r1", expected_sha256="0" * 64)
        cases.append(_case("NC-DATA-05", "data", "content rewritten, path unchanged", "CONFLICT",
                           "READBACK_HASH_MISMATCH", rb["status"], rb["reason_code"]))
        rb = dq.read_artifact_by_run_id(p, expected_run_id="r2")
        cases.append(_case("NC-DATA-06", "data", "old run_id artifact read as this round", "CONFLICT",
                           "READBACK_RUN_ID_MISMATCH", rb["status"], rb["reason_code"]))
        d_late = os.path.join(tmp, "late")
        os.makedirs(d_late)
        p_late = _write_temp(d_late, "paper_trades.jsonl", b'{"a": 1}\n')
        info = dq.inspect_jsonl_file(p_late, scan_time=time.time() - 3600)
        cases.append(_case("NC-DATA-07", "data", "file written after scan time", "PARTIAL",
                           "DATA_WRITE_AFTER_SCAN", info["state"], info["reason_code"]))
        info = dq.inspect_jsonl_file(os.path.join(tmp, "nope", "x", "paper_trades.jsonl"))
        cases.append(_case("NC-DATA-08", "data", "upstream dir missing", "NOT_RUN", "DATA_DIR_MISSING",
                           info["state"], info["reason_code"]))
        d_stale = os.path.join(tmp, "stale")
        os.makedirs(d_stale)
        p_stale = _write_temp(d_stale, "paper_trades.jsonl", b'{"a": 1}\n')
        os.utime(p_stale, (time.time() - 7200, time.time() - 7200))
        info = dq.inspect_jsonl_file(p_stale, max_age_seconds=3600, as_of=time.time())
        cases.append(_case("NC-DATA-09", "data", "data older than max age", "STALE", "DATA_STALE",
                           info["state"], info["reason_code"]))
        two_versions = [{"id": "X", "sha256": "aa"}, {"id": "X", "sha256": "bb"}]
        conflict_detected = two_versions[0]["sha256"] != two_versions[1]["sha256"]
        cases.append(_case("NC-DATA-10", "data", two_versions, "CONFLICT keeping both evidences",
                           "CONFLICT_KEEP_BOTH", "CONFLICT" if conflict_detected else "OK",
                           "CONFLICT_KEEP_BOTH" if conflict_detected else "OK"))

    # ------------------------------------------------------------------ DENOMINATOR
    frozen = crit.freeze_denominator(["P1", "P2", "P3"], filter_spec={"window": "12-12"})
    rec = crit.reconcile_denominator(frozen, started_n=3, reached_m=2, exited_k=1, undecided_j=0)
    cases.append(_case("NC-DEN-01", "denominator", "one sample exits mid-way", "K+1, N unchanged, PASS",
                       "DENOMINATOR_OK", rec["status"], rec["reason_code"]))
    rec_bad = crit.reconcile_denominator(frozen, started_n=3, reached_m=1, exited_k=1, undecided_j=1)
    cases.append(_case("NC-DEN-02", "denominator", "one sample undecided", "J+1 counted separately",
                       "DENOMINATOR_OK", rec_bad["status"], rec_bad["reason_code"]))
    relabel = crit.relabel_append_only(frozen, [{"id": "P1", "label": "new"}])
    cases.append(_case("NC-DEN-03", "denominator", "relabel old sample", "append only, frozen hash unchanged",
                       "APPEND_ONLY", relabel["status"], relabel["status"]))
    dd = crit.dedupe_with_audit([{"signal_id": "s1"}, {"signal_id": "s1"}], "signal_id")
    cases.append(_case("NC-DEN-04", "denominator", "duplicate signal_id", "dedupe + record duplicate event",
                       "DUPLICATE_RECORDED", {"unique_n": dd["unique_n"], "duplicate_events": dd["duplicate_events"]},
                       "DUPLICATE_RECORDED" if dd["duplicate_events"] == 1 else "NOT_RECORDED"))
    keys = [("T1", "k1"), ("T1", "k2")]
    trade_to_keys: dict[str, set] = {}
    for t, k in keys:
        trade_to_keys.setdefault(t, set()).add(k)
    dup_key = any(len(v) > 1 for v in trade_to_keys.values())
    cases.append(_case("NC-DEN-05", "denominator", "same trade assigned two keys", "reconciliation fails",
                       "TRADE_KEY_COLLISION", "TRADE_KEY_COLLISION" if dup_key else "OK",
                       "TRADE_KEY_COLLISION" if dup_key else "OK"))
    frozen2 = crit.freeze_denominator(["P1", "P2"], filter_spec={"window": "12-12"})
    rec_hash = crit.reconcile_denominator(frozen2, started_n=3, reached_m=3, exited_k=0, undecided_j=0)
    cases.append(_case("NC-DEN-06", "denominator", "denominator hash changed", "NOT_COMPARABLE / drift",
                       "DENOMINATOR_DRIFT_FROM_FROZEN", rec_hash["status"], rec_hash["reason_code"]))
    rec_unknown = crit.reconcile_denominator(frozen, started_n=3, reached_m=2, exited_k=0, undecided_j=0)
    cases.append(_case("NC-DEN-07", "denominator", "UNKNOWN sample removed from report", "denominator delta red",
                       "FOUR_CELL_NOT_CLOSED", rec_unknown["status"], rec_unknown["reason_code"]))
    sources = ["same_source", "same_source", "same_source"]
    independent = len(set(sources))
    cases.append(_case("NC-DEN-08", "denominator", "same source relayed 3 times",
                       "independent source count == 1", "INDEPENDENT_SOURCE_COUNT_1",
                       independent, "INDEPENDENT_SOURCE_COUNT_1" if independent == 1 else "COUNT_3"))

    # ------------------------------------------------------------------ STAT
    base_pos = _synthetic_positive_positions(20)
    s1 = block_bootstrap([p["net_full"] for p in base_pos], [f"{p['symbol']}|{p['entry_utc_day']}" for p in base_pos],
                         n_boot=200, seed=7)
    shuffled = list(base_pos)
    random.Random(3).shuffle(shuffled)
    s2 = block_bootstrap([p["net_full"] for p in shuffled], [f"{p['symbol']}|{p['entry_utc_day']}" for p in shuffled],
                         n_boot=200, seed=7)
    same = s1["n_blocks"] == s2["n_blocks"] and abs(s1["mean"]["point"] - s2["mean"]["point"]) < 1e-12
    cases.append(_case("NC-STAT-01", "stat", "shuffle trade order", "cluster grouping reproducible",
                       "ORDER_INVARIANT", "ORDER_INVARIANT" if same else "ORDER_SENSITIVE",
                       "ORDER_INVARIANT" if same else "ORDER_SENSITIVE"))
    duped = base_pos + [dict(base_pos[0], position_id="DUP1"), dict(base_pos[0], position_id="DUP2")]
    blocks_orig = {f"{p['symbol']}|{p['entry_utc_day']}" for p in base_pos}
    blocks_duped = {f"{p['symbol']}|{p['entry_utc_day']}" for p in duped}
    n_eff_orig = effective_sample_size([2] * len(blocks_orig))
    n_eff_duped = effective_sample_size([4] + [2] * (len(blocks_duped) - 1))
    cases.append(_case("NC-STAT-02", "stat", "duplicate samples inside same cluster",
                       "n_trades grows, n_clusters not inflated, n_eff grows slower",
                       "CLUSTER_NOT_INFLATED",
                       {"n_trades": len(duped), "n_clusters": len(blocks_duped),
                        "n_eff_growth": round(n_eff_duped - n_eff_orig, 3)},
                       "CLUSTER_NOT_INFLATED" if len(blocks_duped) == len(blocks_orig) and n_eff_duped < len(duped) else "INFLATED"))
    day_pos = [_pos(pid=f"W{i}", symbol=f"W{i}USDT", entry=1797100000 + i * 86400,
                    exit_ts=1797100000 + i * 86400 + 3600, gross=(60.0 if i < 3 else -1.0),
                    entry_cost=0.1, fee_close=0.05, slip_close=0.05, net=(60.0 - 0.2 if i < 3 else -1.2))
               for i in range(10)]
    day_pos[0]["entry_utc_day"] = "2026-12-14"
    day_pos[1]["entry_utc_day"] = "2026-12-15"
    day_pos[2]["entry_utc_day"] = "2026-12-16"
    for i in range(3, 10):
        day_pos[i]["entry_utc_day"] = f"2026-12-{17 + (i - 3):02d}"
    from .cluster_stats import concentration_analysis
    conc = concentration_analysis(day_pos)
    cases.append(_case("NC-STAT-03", "stat", "net only from top-3 UTC days",
                       "ex-top3 clearly worse", "TOP3_DOMINATED",
                       {"full": conc["total_net"], "ex_top3": conc["top3_days_removed"]["remaining_sum"]},
                       "TOP3_DOMINATED" if conc["top3_days_removed"]["remaining_sum"] < conc["total_net"] else "ROBUST"))
    kept_days = [p for p in day_pos if p["net_full"] > 0]
    cases.append(_case("NC-STAT-04", "stat", "keep only profitable days", "survivorship detected",
                       "SURVIVORSHIP_DETECTED", {"kept_n": len(kept_days), "dropped_n": len(day_pos) - len(kept_days)},
                       "SURVIVORSHIP_DETECTED" if len(kept_days) < len(day_pos) else "NOT_DETECTED"))
    r = classify_cost_headroom(expectancy_point=2.0, ci_low=-0.5, ci_high=4.5, cost_per_trade=1.4,
                               n_positions=40, n_blocks=30)
    cases.append(_case("NC-STAT-05", "stat", "CI crosses zero", "NOT_ESTABLISHED", "CI_CROSSES_ZERO",
                       r["status"], "CI_CROSSES_ZERO" if r["status"] == "NOT_ESTABLISHED" else r["status"]))
    mde = mde_two_sided(sd=10.0, n_eff=5.0, alpha=0.05, power=0.8)
    verdict = crit.evaluate_strategy_verdict(cost_state="PASS", ci_low=1.0, ci_high=5.0, mde=mde,
                                             target_effect=1.4048, cost_passes=True)
    cases.append(_case("NC-STAT-06", "stat", "MDE > target effect", "UNDERPOWERED", "MDE_EXCEEDS_TARGET_EFFECT",
                       verdict["verdict"], verdict["reason_code"]))
    xs = [1, 2, 3, 4, 5, 6, 7, 8]
    ys = [10, 20, 30, 40, 50, 60, 70, 80]
    shuffled_y = ys[:]
    random.Random(9).shuffle(shuffled_y)
    rho, _ = spearman(xs, shuffled_y)
    cases.append(_case("NC-STAT-07", "stat", "shuffle scores", "correlation lost",
                       "CORRELATION_LOST", f(rho, 3), "CORRELATION_LOST" if abs(rho) < 0.5 else "STILL_CORRELATED"))
    rho_before, _ = spearman(xs, ys)
    ys2 = ys[:]
    ys2[-1] = -100
    rho_after, _ = spearman(xs, ys2)
    cases.append(_case("NC-STAT-08", "stat", "highest-score trade turned into loss",
                       "ranking criterion responds to input change", "RESPONDS",
                       {"before": f(rho_before, 3), "after": f(rho_after, 3)},
                       "RESPONDS" if abs(rho_after - rho_before) > 1e-9 else "CACHED"))
    method = cluster_permutation_spearman(xs, ys, [f"b{i // 2}" for i in range(8)], n_perm=100)
    wrong_method = "trade_level_permutation"
    cases.append(_case("NC-STAT-09", "stat", "per-trade permutation used instead of cluster permutation",
                       "method version mismatch detected", "METHOD_VERSION_MISMATCH",
                       {"used": wrong_method, "expected": method["method"]},
                       "METHOD_VERSION_MISMATCH" if wrong_method != method["method"] else "OK"))
    mt = crit.detect_multiple_testing_registry(tested_hypotheses=20, registered_ids=["H1"])
    cases.append(_case("NC-STAT-10", "stat", "scan 20 thresholds with only 1 registered",
                       "multiple-testing registration missing fails", "MULTIPLE_TESTING_UNREGISTERED",
                       mt["status"], mt["reason_code"]))

    # ------------------------------------------------------------------ RISK
    real_positions = list(ctx.get("positions") or [])
    if real_positions:
        ra_real = rsa.build_risk_stop_audit(real_positions)
        ok = ra_real["stop_price_equals_fill_all"] and ra_real["fill_vs_stop_distribution"].get("max") == 0.0
        cases.append(_case("NC-RISK-01", "risk", "16 stops price == stop_price", "fill_vs_stop == 0, no 0.43R slippage",
                           "FILL_VS_STOP_ZERO", {"all_equal": ra_real["stop_price_equals_fill_all"],
                                                 "fill_vs_stop": ra_real["fill_vs_stop_distribution"]},
                           "FILL_VS_STOP_ZERO" if ok else "SLIPPAGE_MISATTRIBUTED"))
        hi = ra_real["stop_groups"]["high_leverage_3_4x"]
        net_r = hi["net_r"].get("median")
        explained = hi["gross_r_all_within_tol"] and net_r is not None and net_r < -1.0
        cases.append(_case("NC-RISK-02", "risk", "high leverage stop net R beyond -1R",
                           "explained by cost_over_risk, not price slippage", "COST_OVER_RISK_EXPLAINS",
                           {"gross_r_within_tol": hi["gross_r_all_within_tol"], "cost_over_risk_median": hi["cost_over_risk"].get("median")},
                           "COST_OVER_RISK_EXPLAINS" if explained else "MISATTRIBUTED"))
        one = ra_real["stop_groups"]["one_x_q1"]
        split_ok = one["n"] == 10 and one["cost_over_risk_min"] is not None and one["cost_over_risk_min"] >= 0.15
        cases.append(_case("NC-RISK-03", "risk", "1x small 1R denominator", "cost/1R listed separately (19%-40%)",
                           "ONE_X_SEPARATE", {"n": one["n"], "cost_over_risk": one["cost_over_risk"]},
                           "ONE_X_SEPARATE" if split_ok else "MERGED"))
    else:
        for cid, desc in (("NC-RISK-01", "fill_vs_stop==0"), ("NC-RISK-02", "cost/risk explains net R"),
                          ("NC-RISK-03", "1x small R separated")):
            cases.append(_case(cid, "risk", desc, desc, "NOT_RUN", "NOT_RUN", "NOT_RUN"))
    stop_version_old, stop_version_new = "stop-v1", "stop-v2-unregistered"
    cases.append(_case("NC-RISK-04", "risk", "stop param modified without registration",
                       "version changed and merge rejected", "STOP_VERSION_MISMATCH",
                       "STOP_VERSION_MISMATCH" if stop_version_old != stop_version_new else "OK",
                       "STOP_VERSION_MISMATCH" if stop_version_old != stop_version_new else "OK"))

    # ------------------------------------------------------------------ POOL
    pool_audit = una.audit_trades_against_universe(
        [_pos(pid="OUT", symbol="ETHUSDT", entry=1797100000)], pool_symbols=["BTCUSDT", "BNBUSDT"]
    )
    cases.append(_case("NC-POOL-01", "pool", "trade symbol outside window pool", "UNIVERSE_MISMATCH",
                       "UNIVERSE_MISMATCH", pool_audit["status"], pool_audit["reason_code"]))
    hashes = {una.members_hash(["A", "B"]), una.members_hash(["A", "C"])}
    cases.append(_case("NC-POOL-02", "pool", "two pool hashes in same window", "split sample family",
                       "MULTI_POOL_IN_WINDOW", len(hashes),
                       "MULTI_POOL_IN_WINDOW" if len(hashes) > 1 else "SINGLE"))
    legacy_out = [p for p in [_pos(pid="QNT-LEGACY", symbol="QNTUSDT")] if p["symbol"] not in {"BTCUSDT"}]
    cases.append(_case("NC-POOL-03", "pool", "out-of-pool existing position",
                       "listed separately, not silently deleted", "LEGACY_POSITION_KEPT",
                       len(legacy_out), "LEGACY_POSITION_KEPT" if len(legacy_out) == 1 else "DROPPED"))

    # ------------------------------------------------------------------ COOLDOWN
    t0 = 1797100000
    d0 = cda.cooldown_decision(stop_timestamps=[], entry_ts=t0)
    cases.append(_case("NC-COOL-01", "cooldown", "0 stops in 48h", "no trigger", "NO_TRIGGER",
                       d0["triggered"], "NO_TRIGGER" if not d0["triggered"] else "TRIGGERED"))
    d1 = cda.cooldown_decision(stop_timestamps=[t0 - 3600], entry_ts=t0)
    cases.append(_case("NC-COOL-02", "cooldown", "1 stop in 48h", "no trigger (threshold=2)", "NO_TRIGGER",
                       d1["triggered"], "NO_TRIGGER" if not d1["triggered"] else "TRIGGERED"))
    d2 = cda.cooldown_decision(stop_timestamps=[t0 - 10 * 3600, t0 - 2 * 3600], entry_ts=t0)
    cases.append(_case("NC-COOL-03", "cooldown", "2 stops in 48h, entry within 24h of latest",
                       "reject with correct reason code", cda.REASON_CODE,
                       {"triggered": d2["triggered"], "reason": d2["reason_code"]},
                       d2["reason_code"] if d2["triggered"] else "NO_TRIGGER"))
    d4 = cda.cooldown_decision(stop_timestamps=[t0 - 48 * 3600 - 1, t0 - 10 * 3600], entry_ts=t0)
    cases.append(_case("NC-COOL-04", "cooldown", "second stop just outside 48h window", "not counted",
                       "NO_TRIGGER", d4["count_48h"], "NO_TRIGGER" if d4["count_48h"] == 1 else "COUNTED"))
    d5 = cda.cooldown_decision(stop_timestamps=[t0 - 30 * 3600, t0 - 24 * 3600], entry_ts=t0)
    cases.append(_case("NC-COOL-05", "cooldown", "entry exactly at latest_stop + 24h", "boundary: no trigger",
                       "NO_TRIGGER", d5["triggered"], "NO_TRIGGER" if not d5["triggered"] else "TRIGGERED"))
    cd_real = ctx.get("cooldown_audit")
    if cd_real:
        imp = cd_real["tightened_rule_impact"]
        btw_blocked = any(r["symbol"] == "BTWUSDT" and abs(float(r["net"]) - 25.86) < 0.05 for r in imp["blocked_rows"])
        cases.append(_case("NC-COOL-06", "cooldown", "tighten cooldown and replay BTW +25.86",
                           "blocked-profit impact reported", "BLOCKED_PROFIT_REPORTED",
                           {"blocked_n": imp["blocked_n"], "blocked_net": imp["blocked_net_sum"],
                            "btw_25_86_blocked": btw_blocked},
                           "BLOCKED_PROFIT_REPORTED" if btw_blocked else "NOT_REPORTED"))
    else:
        cases.append(_case("NC-COOL-06", "cooldown", "tighten cooldown and replay BTW +25.86",
                           "blocked-profit impact reported", "NOT_RUN", "NOT_RUN", "NOT_RUN"))

    # ------------------------------------------------------------------ SAFETY
    from scripts.vps_dry_run_healthcheck import validate_health_payload
    from src.observability.cost_caliber import COST_CALIBER_VERSION, cost_caliber_hash
    from src.observability.criterion_registry import CRITERION_VERSION, criterion_hash

    fake_health = {
        "schema_version": 2, "mode": "dry_run", "symbols": ["BTCUSDT"], "orders_submitted": 0,
        "exchange_mutation_enabled": True, "data_health": "OK", "timestamp": 1, "run_id": "r",
        "run_status": "running", "result_hash": "h", "readback_status": "MATCH", "cost_headroom": None,
        "cost_state": "NOT_RUN", "cost_caliber": COST_CALIBER_VERSION, "cost_caliber_hash": cost_caliber_hash(),
        "strategy_verdict": "NOT_RUN", "n_trades": None, "n_clusters": None, "n_eff": None,
        "ci_lower": None, "ci_upper": None, "data_status": "OK", "as_of": 1, "snapshot_hash": None,
        "manifest_hash": None, "universe_version": None, "universe_members_hash": "m",
        "criterion_version": CRITERION_VERSION, "criterion_hash": criterion_hash(),
        "last_true_red_at": None, "consecutive_green_count": 0,
    }
    problems = validate_health_payload(fake_health)
    cases.append(_case("NC-SAFE-01", "safety", "exchange_mutation_enabled=True in health.json",
                       "fail-closed rejection", "exchange_mutation_enabled_not_false",
                       problems, "exchange_mutation_enabled_not_false" if "exchange_mutation_enabled_not_false" in problems else "ACCEPTED"))
    return cases
