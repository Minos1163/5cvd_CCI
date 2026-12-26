"""2026-12-26 离线只读研究计算集合（不触碰任何生产账本、config json 或历史报告）。"""
from __future__ import annotations

import collections
import csv
import datetime as dt
import glob
import hashlib
import json
import os
import shutil
import statistics as st
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[3]
import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.observability.paper_trading import (
    EXIT_REASON_SCHEMA_VERSION,
    STOP_PROVENANCE_VALUES,
    PaperExitConfig,
    PaperTradingLedger,
    is_true_initial_stop_close,
)
from src.observability.cost_rules import COST_CRITERION_RULE_VERSION, COST_PASS_RULE_TEXT
from src.observability.cost_caliber import COST_CALIBER_VERSION, cost_caliber_hash
from src.observability.criterion_registry import (
    criterion_hash,
    criterion_metadata,
    update_exercise_record,
)
from src.observability.market_data_health import DATA_GATE_VERSION, evaluate_market_data_health
from src.observability.pit_audit import (
    UNIT_CONTRACT,
    audit_units,
    check_pit_feature_invariance,
    filter_closed_bars,
    warmup_metadata,
)
from src.observability.reason_codes import (
    REASON_SCHEMA_VERSION,
    has_side_threshold_offset_long,
)
from src.observability.validator_governance import (
    assess_denominators,
    audit_legacy_negative_controls,
    count_trials_from_grid,
    evaluate_gate_probes,
    holm_correction,
)
from scripts.analysis.cost_headroom import (
    WINDOW_12_12_END_TS,
    WINDOW_12_19_END_TS,
    WINDOW_12_19_START_TS,
    classify_cost_headroom,
    cluster_mde_and_n_eff,
    cost_headroom,
    position_metrics,
    window_cost_headroom,
)
from scripts.analysis.stat_tools import (
    block_bootstrap,
    effective_sample_size,
    ledger_legs_from_logs,
    mde_two_sided,
    select_window_legs,
)
from scripts.analysis.opt20261220.common import (
    LOG_DIRS,
    RESTART_TS,
    build_positions,
    dedupe,
    load_jsonl,
    trade_key,
    window_positions,
)
from scripts.analysis.opt20261220 import cost_caliber_audit as cca
from scripts.analysis.opt20261220.negative_controls import run_all_negative_controls
from scripts.analysis.opt20261226.exit_sim import FILL_ASSUMPTIONS, simulate_exit
from scripts.analysis.opt20261226.ab_pairing import (
    aggregate_full_legs_net,
    cluster_bootstrap_p_value,
    pair_positions,
)
from scripts.analysis.opt20261226 import p2_shadow_lab as p2

UTC = dt.timezone.utc
W0 = WINDOW_12_19_START_TS
CUTOFF = WINDOW_12_19_END_TS

REASON_SCHEMA_VERSION_STR = REASON_SCHEMA_VERSION


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def iso_utc(ts: int | float | None) -> str | None:
    if ts is None:
        return None
    return dt.datetime.fromtimestamp(int(ts), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_main_ledger_positions() -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    raw: list[dict[str, Any]] = []
    for d in LOG_DIRS:
        raw.extend(load_jsonl(os.path.join(d, "paper_trades.jsonl")))
    trades = [dict(r) for r in dedupe(raw, trade_key)]
    positions = build_positions(trades)
    by_pid_legs: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for r in trades:
        if r.get("position_id"):
            by_pid_legs[str(r["position_id"])].append(r)
    return positions, by_pid_legs, trades


def enrich_positions(positions: Sequence[Mapping[str, Any]], legs_by_pid: Mapping[str, list[Mapping[str, Any]]]) -> list[dict[str, Any]]:
    out = []
    for p in positions:
        pid = str(p["position_id"])
        legs = legs_by_pid.get(pid, [])
        opens = [l for l in legs if l.get("event") == "PAPER_OPEN"]
        closes = [l for l in legs if l.get("event") == "PAPER_CLOSE"]
        reduces = [l for l in legs if l.get("event") == "PAPER_REDUCE"]
        first_open = opens[0] if opens else (legs[0] if legs else {})
        last_close = closes[-1] if closes else {}
        net_all = sum(float(l.get("net_pnl_full") or 0.0) for l in reduces + closes)
        entry_price = float(p.get("entry_price") or first_open.get("entry_price") or 0.0)
        notional = float(p.get("notional") or first_open.get("notional") or 0.0)
        quantity = float(first_open.get("quantity") or (notional / entry_price if entry_price else 0.0))
        stop_pct = float(p.get("stop_pct") or first_open.get("stop_pct") or 0.0)
        open_stop = first_open.get("stop_price")
        close_ts = int(last_close.get("timestamp") or p.get("final_bar_ts") or p.get("final_ts") or 0)
        out.append({
            **p,
            "net_full": net_all if closes else float(p.get("net_full") or 0.0),
            "quantity": quantity,
            "entry_price": entry_price,
            "initial_notional": entry_price * quantity if entry_price and quantity else notional,
            "notional": entry_price * quantity if entry_price and quantity else notional,
            "open_stop_price": float(open_stop) if open_stop is not None else None,
            "final_stop_price": last_close.get("stop_price"),
            "close_bar_ts": close_ts,
            "close_recorded_at": p.get("final_ts"),
            "exit_price": p.get("exit_price") or last_close.get("price"),
            "n_reduce_legs": len(reduces),
            "n_close_legs": len(closes),
            "entry_utc_day": dt.datetime.fromtimestamp(int(p["entry_time"]), tz=UTC).strftime("%Y-%m-%d") if p.get("entry_time") else None,
            "stop_price_provenance_field": last_close.get("stop_provenance"),
            "stop_class_v2_raw": last_close.get("stop_class_v2"),
            "exit_reason_schema_version_raw": last_close.get("exit_reason_schema_version"),
        })
    return out


# --------------------------------------------------------------- R-01 / funding


def funding_stress_eval(positions: Sequence[Mapping[str, Any]], stress_bps_per_8h: float = 3.0) -> dict[str, Any]:
    """资金费压力上界路径（永远计为不利成本，正 funding 收益不计）与跨越时点审计。"""
    stress_cost_per_unit = stress_bps_per_8h / 10000.0
    n_cross_total = 0
    cross_pos_n = 0
    adj_nets, adj_costs, orig_nets, orig_costs, blocks, details = [], [], [], [], [], []
    for p in positions:
        et = int(p["entry_time"])
        ct = int(p.get("close_bar_ts") or p.get("final_ts") or et)
        # 资金费时点 UTC 00:00 / 08:00 / 16:00（28800 秒倍数），在 (entry, close] 区间计一次扣款
        first_fp = ((et // 28800) + 1) * 28800
        fps = [t for t in range(first_fp, ct + 1, 28800)] if ct >= first_fp else []
        n_cross_total += len(fps)
        if fps:
            cross_pos_n += 1
        cost = float(p.get("fees") or p.get("cost") or 0.0)
        net = float(p["net_full"])
        extra = len(fps) * float(p.get("notional") or 0.0) * stress_cost_per_unit
        orig_nets.append(net)
        orig_costs.append(cost)
        adj_nets.append(net - extra)
        adj_costs.append(cost + extra)
        blocks.append(f"{p['symbol']}|{p['entry_utc_day']}")
        details.append({"position_id": p["position_id"], "funding_crossings": len(fps), "extra_stress_cost": extra})

    def _summ(nets: list[float], costs: list[float]) -> dict[str, Any]:
        if not nets:
            return {"n_positions": 0}
        mean_net = sum(nets) / len(nets)
        mean_cost = sum(costs) / len(costs)
        boot = block_bootstrap(nets, blocks, n_boot=4000, seed=20261226)
        cl = boot["mean"]["ci_low"]
        ch = boot["mean"]["ci_high"]
        hr = (mean_net / mean_cost) if mean_cost > 0 else None
        return {
            "n_positions": len(nets), "mean_net": mean_net, "ci_low": cl, "ci_high": ch,
            "mean_cost": mean_cost, "signed_headroom": hr,
        }

    orig = _summ(orig_nets, orig_costs)
    stress = _summ(adj_nets, adj_costs)
    if n_cross_total == 0:
        status = "NOT_APPLICABLE_PROVEN"
    else:
        status = (
            "STRESS_BOUND_OK"
            if (stress["mean_net"] > 0 and (stress["ci_low"] or 0) > 0 and (stress["signed_headroom"] or 0) >= 1.0)
            else "STRESS_BOUND_FAILED"
        )
    return {
        "stress_bps_per_8h": stress_bps_per_8h,
        "stress_policy": "正 funding 收益不计，跨资金费点按名义 * 3bps 最坏方向加计额外成本",
        "positions_crossing_funding_n": cross_pos_n,
        "funding_crossings_total": n_cross_total,
        "funding_status": status,
        "measured_funding_recorded_n": sum(1 for p in positions if p.get("funding_paid") is not None),
        "measured_path_note": "账本 PAPER_CLOSE/REDUCE 无实测 funding 金额字段（模型口径 const 5bps+5bps 不含 funding）-> 实测路径 UNKNOWN（不记 0）",
        "measured_path_funding_status": "UNKNOWN" if n_cross_total > 0 else "NOT_APPLICABLE_PROVEN",
        "original": orig,
        "stress_bound": stress,
        "per_position": details,
    }


def run_r01_replay(positions_wf: Sequence[Mapping[str, Any]], btc_1h: Sequence[Mapping[str, Any]], bars_1h: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
    crit_meta = criterion_metadata()
    # 12-12 与 W_full 官方窗口函数（已封口）
    w12_12 = window_cost_headroom("12-12")
    w_wfull = window_cost_headroom("W_full")

    # W_full 逐腿精确重构（common.build_positions 口径）并与 weekly JSON 核对
    nets = [float(p["net_full"]) for p in positions_wf]
    costs = [float(p["fees"]) for p in positions_wf]
    n = len(positions_wf)
    mean_net = sum(nets) / n
    mean_cost = sum(costs) / n
    blocks = [f"{p['symbol']}|{p['entry_utc_day']}" for p in positions_wf]
    mde, n_eff = cluster_mde_and_n_eff(nets, blocks)
    boot = block_bootstrap(nets, blocks, n_boot=10000, seed=20261226)
    cl, ch = boot["mean"]["ci_low"], boot["mean"]["ci_high"]
    new_v2 = classify_cost_headroom(
        expectancy_point=mean_net, ci_low=cl, ci_high=ch, cost_per_trade=mean_cost,
        n_positions=n, n_blocks=len(set(blocks)), mde=mde, target_effect=1.4048,
    )
    # 旧 v1 机械判据的 abs 规则独立复算（用旧源码逻辑 abs(mean)/cost + CI 不跨 0，仅作对照复现）
    old_abs_headroom = abs(mean_net) / mean_cost
    old_mechanical_status = "PASS" if (old_abs_headroom >= 1.0 and cl is not None and not (cl <= 0 <= ch)) else "NOT_ESTABLISHED_OR_NO_EDGE"

    # 簇口径敏感性
    sens_rows = []
    for label, keyfn in (
        ("symbol|utc_day", lambda p: f"{p['symbol']}|{p['entry_utc_day']}"),
        ("utc_day_all_portfolio", lambda p: str(p["entry_utc_day"])),
        ("symbol", lambda p: str(p["symbol"])),
    ):
        b_ids = [keyfn(p) for p in positions_wf]
        mde_s, neff_s = cluster_mde_and_n_eff(nets, b_ids)
        bs = block_bootstrap(nets, b_ids, n_boot=4000, seed=20261226)
        v = classify_cost_headroom(
            expectancy_point=mean_net, ci_low=bs["mean"]["ci_low"], ci_high=bs["mean"]["ci_high"],
            cost_per_trade=mean_cost, n_positions=n, n_blocks=len(set(b_ids)), mde=mde_s, target_effect=1.4048,
        )
        sens_rows.append({
            "cluster_definition": label, "n_blocks": len(set(b_ids)), "n_eff": neff_s, "mde": mde_s,
            "mean_net": mean_net, "ci_low": bs["mean"]["ci_low"], "ci_high": bs["mean"]["ci_high"],
            "signed_headroom": mean_net / mean_cost, "status": v["status"], "passes": v["passes"],
            "ci_reused": False,
        })

    # H9 beta 残差化敏感性（在 R-03 之后或内部调用）
    h9 = p2.h9_beta_residualization(positions_wf, bars_1h, btc_1h)
    resid_map = {r["position_id"]: r["residual_net"] for r in h9["rows"] if r.get("residual_net") is not None}
    resid_nets = [float(resid_map.get(p["position_id"], p["net_full"])) for p in positions_wf]
    mde_r, _ = cluster_mde_and_n_eff(resid_nets, blocks)
    br = block_bootstrap(resid_nets, blocks, n_boot=4000, seed=20261226)
    resid_hr = (sum(resid_nets) / len(resid_nets)) / mean_cost
    v_resid = classify_cost_headroom(
        expectancy_point=sum(resid_nets) / len(resid_nets), ci_low=br["mean"]["ci_low"], ci_high=br["mean"]["ci_high"],
        cost_per_trade=mean_cost, n_positions=n, n_blocks=len(set(blocks)), mde=mde_r, target_effect=1.4048,
    )

    funding = funding_stress_eval(positions_wf)
    return {
        "replay_label": "HISTORICAL_REPLAY_CALIBER_CHECK",
        "criterion_rule_version": COST_CRITERION_RULE_VERSION,
        "criterion_version": crit_meta["criterion_version"],
        "criterion_hash": criterion_hash(),
        "cost_caliber_version": COST_CALIBER_VERSION,
        "cost_caliber_hash": cost_caliber_hash(),
        "cost_pass_rule_text": COST_PASS_RULE_TEXT,
        "W_full": {
            "n_positions": n, "net_sum": sum(nets), "gross_minus_cost_check_net": sum(nets), "cost_sum": sum(costs),
            "mean_net": mean_net, "mean_cost": mean_cost, "ci95": [cl, ch], "n_blocks": len(set(blocks)), "n_eff": n_eff, "mde": mde,
            "old_v1_mechanical_abs_formula": {
                "headroom": old_abs_headroom, "status": old_mechanical_status, "passes": old_mechanical_status == "PASS",
                "formula": "abs(expectancy_point)/cost_per_trade（P0 缺陷：负期望取绝对值后跨 0 CI 因负号反被当成显著而 PASS）",
            },
            "old_v1_recorded_from_weekly_json": {"status": "PASS", "cost_headroom": 2.0463475788042462, "passes": True},
            "new_v2_signed_rule": {
                "status": new_v2["status"], "reason_code": new_v2["reason_code"], "passes": new_v2["passes"],
                "signed_headroom": new_v2["signed_headroom"], "cost_headroom": new_v2["cost_headroom"],
                "abs_cost_ratio_diagnostic": new_v2["abs_cost_ratio_diagnostic"],
                "criterion_hash": criterion_hash(), "criterion_rule_version": COST_CRITERION_RULE_VERSION,
            },
            "w_full_official_window_cost_headroom_fn": w_wfull,
            "cluster_sensitivity": sens_rows,
            "beta_residualized_sensitivity": {
                "label": "BETA_PROXY", "n_resid_used": len(resid_nets), "mean_resid_net": sum(resid_nets) / len(resid_nets),
                "ci95": [br["mean"]["ci_low"], br["mean"]["ci_high"]], "signed_headroom_on_resid": resid_hr,
                "status": v_resid["status"], "passes": v_resid["passes"],
            },
            "funding_audit": funding,
        },
        "sealed_12_12_window": w12_12,
        "readiness_interpretation": {
            "w_full_cost_state": new_v2["status"],
            "readiness_can_pass_now": False,
            "paper_collection_must_continue": True,
            "note": "成本闸门红灯只阻止 readiness/LIVE 准入宣告，绝不停止 PAPER 数据采集。",
        },
    }


# --------------------------------------------------------------- R-03 / H6


def run_r03_and_h6(positions_wf: Sequence[Mapping[str, Any]], legs_by_pid: Mapping[str, list[Mapping[str, Any]]], cache: Mapping[str, Any]) -> dict[str, Any]:
    cs = p2.cost_over_risk_stratified([
        {
            "position_id": p["position_id"], "symbol": p["symbol"], "channel": p.get("channel") or p.get("entry_channel"),
            "leverage": p.get("leverage"), "notional": p["initial_notional"], "stop_pct": p["stop_pct"],
            "cost": p["fees"], "net_full": p["net_full"],
            "initial_risk_usdt": float(p.get("risk_usdt") or (p["initial_notional"] * p["stop_pct"])),
        }
        for p in positions_wf
    ])
    # 分量核对：entry_cost / exit fee / exit slip
    sum_entry = sum(float(p.get("entry_cost") or 0.0) for p in positions_wf)
    sum_exit_fee = sum(float(p.get("fee_close") or 0.0) for p in positions_wf)
    sum_exit_slip = sum(float(p.get("slippage_close") or 0.0) for p in positions_wf)
    sum_total_fees_field = sum(float(p.get("fees") or 0.0) for p in positions_wf)
    comp_sum = sum_entry + sum_exit_fee + sum_exit_slip

    # 合成对账：无减仓一笔、一次 REDUCE+CLOSE、多次 REDUCE(TP1/TP2)+CLOSE，以及腿金额不完整拒绝
    syn_cases = []
    for name, legs in (
        ("one_full_close_no_reduce", [
            {"event": "PAPER_CLOSE", "fraction": 1.0, "net_pnl_full": 2.0, "entry_cost": 1.0, "fee": 0.5, "slippage": 0.5},
        ]),
        ("multiple_reduce_tp1_tp2_then_close", [
            {"event": "PAPER_REDUCE", "fraction": 0.4, "net_pnl_full": 4.0, "entry_cost": 0.4, "fee": 0.2, "slippage": 0.2},
            {"event": "PAPER_REDUCE", "fraction": 0.35, "net_pnl_full": 3.5, "entry_cost": 0.35, "fee": 0.175, "slippage": 0.175},
            {"event": "PAPER_CLOSE", "fraction": 0.25, "net_pnl_full": 2.5, "entry_cost": 0.25, "fee": 0.125, "slippage": 0.125},
        ]),
    ):
        agg = aggregate_full_legs_net(legs)
        cost_sum = sum(l["entry_cost"] + l["fee"] + l["slippage"] for l in legs)
        frac_sum = sum(l["fraction"] for l in legs)
        syn_cases.append({"name": name, "n_legs": len(legs), "fraction_sum": frac_sum, "leg_net_full_sum": agg, "leg_cost_sum": cost_sum})

    # 真实 PaperTradingLedger 分三档 TP 出场对账（4x 与 1x 各一）
    real_ledger_check = []
    for lev in (1, 4):
        with tempfile.TemporaryDirectory() as tmp:
            led = PaperTradingLedger(tmp)
            led.on_decision(
                symbol="SYNUSDT",
                decision_payload={"action": "DIRECT", "side": "LONG", "leverage": lev, "stop_pct": 0.01, "entry_channel": "synthetic_reconcile"},
                draft_payload={"approved": True, "request": {"position_side": "LONG", "quantity": 10.0, "price": 100.0}},
                kline={"timestamp": 1000, "open": 100.0, "high": 100.2, "low": 99.8, "close": 100.0},
                timestamp=1000,
            )
            # TP 价 = 101.5 / 102.5 / 104.0（1.5R/2.5R/4R, R=1）
            for ts, px in ((1900, 101.6), (2800, 102.6), (3700, 104.1)):
                led.on_decision(
                    symbol="SYNUSDT",
                    decision_payload={"action": "WATCH", "side": "LONG"},
                    draft_payload={"approved": False},
                    kline={"timestamp": ts, "open": px - 0.3, "high": px + 0.1, "low": px - 0.4, "close": px},
                    timestamp=ts,
                )
            evs = [r for r in led.trade_events() if r.get("event") in ("PAPER_REDUCE", "PAPER_CLOSE")]
            leg_net_sum = sum(float(r.get("net_pnl_full") or 0.0) for r in evs)
            # 账本已实现净额 = 所有 close/reduce 的 net_pnl_full 合计（建仓成本已在 entry_cost 份额中摊分）
            real_ledger_check.append({
                "leverage": lev, "fixed_quantity": 10.0, "entry_price": 100.0,
                "leverage_effect_note": "quantity 固定 10 时名义与价格路径相同，杠杆只改变保证金占用，因此 1x 与 4x 净额相同（验证 R 不随杠杆翻倍）",
                "n_leg_rows": len(evs),
                "leg_types": [r["event"] for r in evs],
                "leg_reasons": [r.get("reason") for r in evs],
                "leg_prices": [r.get("price") for r in evs],
                "leg_fractions": [r.get("fraction") for r in evs],
                "leg_net_pnl_full_sum": leg_net_sum,
                "leg_net_pnl_close_only_sum": sum(float(r.get("net_pnl") or 0.0) for r in evs),
                "closed": not bool(led.positions),
                "closure_accounting_residual": round(sum(float(r.get("gross_pnl") or 0) - float(r.get("fee") or 0) - float(r.get("slippage") or 0) - float(r.get("entry_cost") or 0) - float(r.get("net_pnl_full") or 0) for r in evs), 10),
            })

    # 同一固定入场在两种 intrabar/跳空假设下的模拟差异
    intrabar = {}
    for fa in FILL_ASSUMPTIONS:
        recs = []
        for p in positions_wf:
            fut = [b for b in cache["bars_15m"].get(p["symbol"], []) if int(b["timestamp"]) > int(p["entry_time"])]
            r = simulate_exit(
                side=p["side"], entry_price=float(p["entry_price"]), quantity=float(p["quantity"]),
                stop_pct=float(p["stop_pct"]), bars=fut, profile="legacy", fill_assumption=fa,
                entry_bar_ts=int(p["entry_time"]), admin_followup_bars=None,
            )
            recs.append({"pid": p["position_id"], "net": r["net_full_all_legs"], "closed": r["closed"]})
        # 敏感性：若把入场当根 bar 也纳入（entry_time >= ts，注意生产 _update_position 排除 ts<=entry_time）
        incl_entry_sum = 0.0
        for p in positions_wf:
            bars_inc = [b for b in cache["bars_15m"].get(p["symbol"], []) if int(b["timestamp"]) >= int(p["entry_time"])]
            r_inc = simulate_exit(
                side=p["side"], entry_price=float(p["entry_price"]), quantity=float(p["quantity"]),
                stop_pct=float(p["stop_pct"]), bars=bars_inc, profile="legacy", fill_assumption=fa,
                entry_bar_ts=int(p["entry_time"]), admin_followup_bars=None,
            )
            incl_entry_sum += r_inc["net_full_all_legs"]
        diffs = [abs(x["net"] - y["net"]) for x, y in zip(recs, intrabar.get(FILL_ASSUMPTIONS[0], {}).get("per_position", recs))]
        intrabar[fa] = {
            "closed_n": sum(1 for r in recs if r["closed"]),
            "open_or_unclosed_n": sum(1 for r in recs if not r["closed"]),
            "net_full_sum_over_all": sum(r["net"] for r in recs),
            "max_abs_per_position_diff_vs_first_assumption": max(diffs) if diffs else 0.0,
            "n_positions_differing_from_first_assumption": sum(1 for d in diffs if d > 1e-9),
            "entry_bar_included_sensitivity_net_sum_not_production_semantics": incl_entry_sum,
            "bar_inclusion_note": "主口径仅用 timestamp > entry_time 的 15m bar（与生产 _update_position 排除 entry bar 一致）；含入场当根 bar 仅作路径敏感性披露",
            "per_position": recs,
        }

    # 离线模拟器 legacy 与真实 PaperTradingLedger（同一固定入场/同一段 bar/decision_payload=None）一致性核查
    parity_rows = []
    with tempfile.TemporaryDirectory() as tmp_root:
        for idx, p in enumerate(positions_wf):
            sub = Path(tmp_root) / f"pos_{idx}"
            led_p = PaperTradingLedger(
                sub, state_dir=sub, ledger_id="main",
                exit_config=PaperExitConfig(mode="legacy", enforce_ledger_exit_mode=True, provenance_v2_enabled=True),
            )
            et = int(p["entry_time"])
            epx = float(p["entry_price"])
            led_p.on_decision(
                symbol=str(p["symbol"]),
                decision_payload={"action": "DIRECT", "side": p["side"], "leverage": int(p["leverage"] or 1), "stop_pct": float(p["stop_pct"]), "entry_channel": p.get("channel")},
                draft_payload={"approved": True, "request": {"position_side": p["side"], "quantity": float(p["quantity"]), "price": epx}},
                kline={"timestamp": et, "open": epx, "high": epx, "low": epx, "close": epx},
                timestamp=et,
            )
            bars_p = sorted([b for b in cache["bars_15m"].get(p["symbol"], []) if int(b["timestamp"]) > et], key=lambda b: int(b["timestamp"]))
            for b in bars_p:
                bts = int(b["timestamp"])
                led_p.update_position_only(str(p["symbol"]), {"open": float(b["open"]), "high": float(b["high"]), "low": float(b["low"]), "close": float(b["close"])}, bts, decision_payload=None) if str(p["symbol"]) in led_p.positions else None
            evs_p = [r for r in led_p.trade_events() if r.get("event") in ("PAPER_REDUCE", "PAPER_CLOSE")]
            ledger_net = sum(float(r.get("net_pnl_full") or 0.0) for r in evs_p)
            sim_r = simulate_exit(
                side=p["side"], entry_price=epx, quantity=float(p["quantity"]),
                stop_pct=float(p["stop_pct"]), bars=bars_p, profile="legacy",
                fill_assumption=FILL_ASSUMPTIONS[0], entry_bar_ts=et, admin_followup_bars=None,
            )
            parity_rows.append({
                "position_id": p["position_id"],
                "ledger_net_full": ledger_net,
                "sim_legacy_net_full": sim_r["net_full_all_legs"],
                "ledger_minus_sim": ledger_net - sim_r["net_full_all_legs"],
                "ledger_closed": not bool(led_p.positions),
                "sim_closed": sim_r["closed"],
            })
    parity_diffs = [abs(r["ledger_minus_sim"]) for r in parity_rows]
    sim_ledger_parity = {
        "n": len(parity_rows),
        "ledger_net_sum": sum(r["ledger_net_full"] for r in parity_rows),
        "sim_net_sum": sum(r["sim_legacy_net_full"] for r in parity_rows),
        "max_abs_position_diff": max(parity_diffs) if parity_diffs else 0.0,
        "mean_abs_position_diff": (sum(parity_diffs) / len(parity_diffs)) if parity_diffs else 0.0,
        "note": "模拟器为纯 OHLC 规则近似（decision_payload=None 不触发 Q2/Q4 上下文层）；差额逐笔披露，用于量化离线模拟与生产账本机制的近似误差",
        "rows": parity_rows,
    }

    # H6 三臂：使用实测 exchangeInfo stepSize/minNotional（附 provenance）与 MODELLED 占位两口径
    h6_sig = []
    exf = cache.get("exchange_filters", {})
    for p in positions_wf:
        step = (exf.get(p["symbol"]) or {}).get("step_size") or 0.0
        q_step = (int(p["quantity"] / step) * step) if step > 0 else p["quantity"]
        h6_sig.append({
            "position_id": p["position_id"], "symbol": p["symbol"],
            "quantity": float(p["quantity"]), "price": float(p["entry_price"]),
            "ideal_net_pnl": float(p["net_full"]),
            "step_size_symbol": step or None,
        })
    # h6_execution_precision_three_arms 接收单一全局 step；改为按标的各自实测 step 调用并按信号汇总
    ideal_sum = sum(s["ideal_net_pnl"] for s in h6_sig)
    step_net_sum, n_unfilled, unf_pos_net, unf_net = 0.0, 0, 0.0, 0.0
    per_h6 = []
    for s in h6_sig:
        f = exf.get(s["symbol"]) or {}
        step, mn = f.get("step_size"), f.get("min_notional")
        r = p2.h6_execution_precision_three_arms([s], step_size=step, min_notional=mn,
                                                 step_source=f.get("filter_source") or "MODELLED_NOT_OBSERVED")
        sc = r["step_constrained_arm"]
        step_net_sum += sc["net_pnl_sum"]
        n_unfilled += sc["n_unfilled"]
        unf_pos_net += r["unfilled_opportunity"]["unfilled_positive_ideal_net_sum"]
        unf_net += r["unfilled_opportunity"]["unfilled_ideal_net_sum"]
        per_h6.append({"symbol": s["symbol"], "step_size": step, "min_notional": mn, **r})
    h6_agg = {
        "step_source": "BINANCE_PUBLIC_EXCHANGE_INFO_OBSERVED",
        "exchange_info_provenance": cache.get("exchange_info_provenance"),
        "signal_denominator_n": len(h6_sig),
        "ideal_arm_net_sum": ideal_sum,
        "step_constrained_arm_net_sum": step_net_sum,
        "step_arm_delta_vs_ideal": step_net_sum - ideal_sum,
        "unfilled_count_in_denominator": n_unfilled,
        "unfilled_ideal_net_sum": unf_net,
        "unfilled_positive_ideal_net_sum": unf_pos_net,
        "per_signal_detail_count": len(per_h6),
        "per_signal_examples_first5": per_h6[:5],
    }
    return {
        "cost_components_w_full": {
            "entry_cost_sum": sum_entry, "exit_fee_sum": sum_exit_fee, "exit_slippage_sum": sum_exit_slip,
            "sum_of_components": comp_sum, "ledger_fees_field_sum": sum_total_fees_field,
            "component_minus_ledger_fees": comp_sum - sum_total_fees_field,
            "closure_note": "common.build_positions fees = Σ(entry_cost + fee + slippage)，其中 entry_cost 为各腿摊分的建仓 fee+slippage 份额",
        },
        "cost_over_risk_stratified": cs,
        "synthetic_leg_reconciliation": syn_cases,
        "paper_ledger_three_tp_reconciliation": real_ledger_check,
        "intrabar_and_gap_fill_assumptions": intrabar,
        "sim_legacy_vs_real_paper_ledger_parity": sim_ledger_parity,
        "h6_execution_precision_three_arms_observed_filters": h6_agg,
    }


# --------------------------------------------------------------- R-04 sidecar & cooldown


def classify_historical_stop(row: Mapping[str, Any]) -> tuple[str, str | None, str]:
    """返回 (derived_stop_class_v2, inferred_provenance, basis)。只读推导，不改历史行。"""
    reason = row.get("final_reason") or row.get("reason")
    prov_raw = row.get("stop_price_provenance_field") or row.get("stop_provenance")
    if reason != "INITIAL_STOP_HIT":
        return "NOT_STOP_EXIT", None, "reason_not_INITIAL_STOP_HIT"
    if prov_raw in STOP_PROVENANCE_VALUES:
        if prov_raw == "INITIAL" and row.get("stop_class_v2_raw") != "PROTECTIVE_BREAKEVEN_STOP":
            return "TRUE_INITIAL_STOP", prov_raw, "explicit_v2_stop_provenance"
        return "PROTECTIVE_BREAKEVEN_STOP", prov_raw, "explicit_v2_stop_provenance"
    entry_px = float(row.get("entry_price") or 0.0)
    stop_px = float(row.get("final_stop_price") or row.get("stop_price") or 0.0)
    side = str(row.get("side") or "").upper()
    if entry_px > 0 and stop_px > 0 and side in ("LONG", "SHORT"):
        # 有利方向偏移比例（>0 表示止损已移动到开仓价有利一侧）
        fav_pct = ((stop_px - entry_px) / entry_px) if side == "LONG" else ((entry_px - stop_px) / entry_px)
        # 主账本 _breakeven_stop 缓冲为 +0.1%（0.001）；early_be 在生产主账本未开启（early_breakeven_enabled 未传 -> False）
        if 0.0005 <= fav_pct <= 0.0025:
            # tp_consumed 由 legs 中的 TP 理由推断；common 未存 tp_consumed，传 leg reasons 外部判断在调用方覆盖
            return "PROTECTIVE_BREAKEVEN_STOP", "Q2_BREAKEVEN", (
                f"inferred_from_stop_geometry: favorable_stop_offset={fav_pct:.6f}~0.001 BE buffer, "
                "experiment_id=" + str(row.get("experiment_id"))
            )
        return "TRUE_INITIAL_STOP", "INITIAL", f"inferred_from_stop_geometry: initial stop side, favorable_offset={fav_pct:.6f}"
    return "TRUE_INITIAL_STOP", "INITIAL", "fallback_reason_only_missing_stop_price_geometry"


def run_r04_sidecar_and_cooldown(
    out_dir: Path, positions_wf: Sequence[Mapping[str, Any]], legs_by_pid: Mapping[str, list[Mapping[str, Any]]], raw_trades_before_sha: Mapping[str, str]
) -> dict[str, Any]:
    sidecar_rows = []
    clean_class_by_pid: dict[str, str] = {}
    for p in sorted(positions_wf, key=lambda x: (x.get("close_bar_ts") or 0, str(x["position_id"]))):
        cls, prov_inf, basis = classify_historical_stop(p)
        # 检查 TP 腿与 Q3 减仓腿证据
        legs = legs_by_pid.get(str(p["position_id"]), [])
        tp_legs = [l for l in legs if str(l.get("reason") or "").startswith("TP")]
        q3_legs = [l for l in legs if str(l.get("reason") or "").startswith("Q3")]
        if cls == "PROTECTIVE_BREAKEVEN_STOP" and tp_legs:
            prov_inf = "POST_TP_BE"
            basis += f"; but TP legs present n={len(tp_legs)} -> reclass provenance POST_TP_BE"
        clean_class_by_pid[str(p["position_id"])] = cls
        if p.get("final_reason") == "INITIAL_STOP_HIT":
            sidecar_rows.append({
                "position_id": p["position_id"],
                "old_reason": p["final_reason"],
                "derived_stop_class_v2": cls,
                "inferred_stop_provenance": prov_inf,
                "mapping_version": "stop-sidecar-v2-20261226",
                "derivation_basis": basis,
                "entry_price": p["entry_price"],
                "final_stop_price": p["final_stop_price"],
                "experiment_id": p.get("experiment_id"),
                "tp_leg_count": len(tp_legs),
                "q3_reduce_leg_count": len(q3_legs),
                "n_reduce_legs": p["n_reduce_legs"],
                "net_full": p["net_full"],
            })
    csv_path = out_dir / "r04_stop_label_sidecar.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(sidecar_rows[0].keys()))
        w.writeheader()
        w.writerows(sidecar_rows)
    sidecar_json_path = out_dir / "r04_stop_label_sidecar.json"
    sidecar_json_path.write_text(json.dumps({
        "mapping_version": "stop-sidecar-v2-20261226",
        "read_only": True,
        "production_ledgers_written": False,
        "n_sidecar_rows": len(sidecar_rows),
        "n_true_initial": sum(1 for r in sidecar_rows if r["derived_stop_class_v2"] == "TRUE_INITIAL_STOP"),
        "n_protective_breakeven": sum(1 for r in sidecar_rows if r["derived_stop_class_v2"] == "PROTECTIVE_BREAKEVEN_STOP"),
        "rows": sidecar_rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    # 冷却重放：比较 naive reason=="INITIAL_STOP_HIT" vs 清洗后的真初始止损（4h、滚动48h/2次/24h、组合2连止损2h 熔断）
    # 构造 W_full 窗口内所有已平仓持仓（含窗口前开仓但在窗口内平仓者，冷却锚点是平仓时间）
    all_pos = []
    raw_all: list[dict] = []
    for d in LOG_DIRS:
        raw_all.extend(load_jsonl(os.path.join(d, "paper_trades.jsonl")))
    all_built = build_positions(dedupe(raw_all, trade_key))
    closed_all = [p for p in all_built if p["closed"] and p.get("final_bar_ts") and p["final_bar_ts"] > 1797200000]
    close_events = []
    for p in closed_all:
        legs_p = legs_by_pid.get(str(p["position_id"]), [])
        closes = [l for l in legs_p if l.get("event") == "PAPER_CLOSE"]
        close_bar_ts = int((closes[-1].get("timestamp") if closes else p.get("final_bar_ts")) or 0)
        open_stop = None
        opens = [l for l in legs_p if l.get("event") == "PAPER_OPEN"]
        if opens and opens[0].get("stop_price") is not None and p.get("entry_price"):
            open_stop = float(opens[0]["stop_price"])
        fav = 0.0
        st_px = p.get("stop_price") or 0.0
        if p.get("entry_price") and st_px:
            fav = ((st_px - p["entry_price"]) / p["entry_price"]) if p["side"] == "LONG" else ((p["entry_price"] - st_px) / p["entry_price"])
        naive_is = p.get("final_reason") == "INITIAL_STOP_HIT"
        clean_is = naive_is and not (0.0005 <= fav <= 0.0025 and not any(str(l.get("reason") or "").startswith("TP") for l in legs_p))
        close_events.append({
            "symbol": p["symbol"], "ts": close_bar_ts, "reason": p.get("final_reason"),
            "naive_initial_stop": naive_is, "clean_initial_stop": clean_is,
        })
    close_events.sort(key=lambda r: r["ts"])
    entries_sorted = sorted(positions_wf, key=lambda x: int(x["entry_time"]))
    n_4h_naive, n_4h_clean, n_roll_naive, n_roll_clean, n_cir_naive, n_cir_clean = 0, 0, 0, 0, 0, 0
    diffs_detail = []
    for e in entries_sorted:
        et = int(e["entry_time"])
        sym = e["symbol"]
        prior4 = [c for c in close_events if c["symbol"] == sym and 0 <= et - c["ts"] <= 4 * 3600]
        prior48 = [c for c in close_events if c["symbol"] == sym and 0 <= et - c["ts"] <= 48 * 3600]
        n4n = any(c["naive_initial_stop"] for c in prior4)
        n4c = any(c["clean_initial_stop"] for c in prior4)
        latest48n = max((c["ts"] for c in prior48 if c["naive_initial_stop"]), default=None)
        latest48c = max((c["ts"] for c in prior48 if c["clean_initial_stop"]), default=None)
        rn = sum(1 for c in prior48 if c["naive_initial_stop"]) >= 2 and latest48n is not None and et < latest48n + 24 * 3600
        rc = sum(1 for c in prior48 if c["clean_initial_stop"]) >= 2 and latest48c is not None and et < latest48c + 24 * 3600
        # 组合连续止损熔断：入场前最近 2 笔全组合 PAPER_CLOSE 均为初始止损且距今 <= 2h
        prior_all = [c for c in close_events if c["ts"] <= et]
        last2 = prior_all[-2:]
        cn = len(last2) == 2 and all(c["naive_initial_stop"] for c in last2) and et < last2[-1]["ts"] + 2 * 3600
        cc = len(last2) == 2 and all(c["clean_initial_stop"] for c in last2) and et < last2[-1]["ts"] + 2 * 3600
        n_4h_naive += int(n4n); n_4h_clean += int(n4c)
        n_roll_naive += int(rn); n_roll_clean += int(rc)
        n_cir_naive += int(cn); n_cir_clean += int(cc)
        if (n4n != n4c) or (rn != rc) or (cn != cc):
            diffs_detail.append({
                "symbol": sym, "entry_time": et, "entry_utc": iso_utc(et), "net_full": e["net_full"],
                "post4h_naive": n4n, "post4h_clean": n4c,
                "rolling_naive": rn, "rolling_clean": rc,
                "circuit_naive": cn, "circuit_clean": cc,
            })
    # 宽口径假设（只作诊断）：若 4h 冷却对所有 INITIAL_STOP_HIT 都触发则误拦哪些笔
    naive4h_blocked_rows = [
        {"symbol": e["symbol"], "entry_utc": iso_utc(e["entry_time"]), "net_full": e["net_full"]}
        for e in entries_sorted
        if any(c["symbol"] == e["symbol"] and c["naive_initial_stop"] and 0 <= int(e["entry_time"]) - c["ts"] <= 4 * 3600 for c in close_events)
    ]
    clean4h_blocked_rows = [
        {"symbol": e["symbol"], "entry_utc": iso_utc(e["entry_time"]), "net_full": e["net_full"]}
        for e in entries_sorted
        if any(c["symbol"] == e["symbol"] and c["clean_initial_stop"] and 0 <= int(e["entry_time"]) - c["ts"] <= 4 * 3600 for c in close_events)
    ]
    raw_after_sha = {}
    # 校验读取未写生产账本（原始文件 sha 在调用方比对）
    return {
        "sidecar_csv_path": str(csv_path.resolve().relative_to(ROOT)).replace("\\", "/"),
        "sidecar_csv_sha256": sha256_file(csv_path),
        "sidecar_json_sha256": sha256_file(sidecar_json_path),
        "w_full_initial_stop_label_summary": {
            "n_initial_stop_hit_rows": len(sidecar_rows),
            "n_true_initial": sum(1 for r in sidecar_rows if r["derived_stop_class_v2"] == "TRUE_INITIAL_STOP"),
            "n_protective_breakeven": sum(1 for r in sidecar_rows if r["derived_stop_class_v2"] == "PROTECTIVE_BREAKEVEN_STOP"),
            "protective_net_sum": sum(r["net_full"] for r in sidecar_rows if r["derived_stop_class_v2"] == "PROTECTIVE_BREAKEVEN_STOP"),
            "true_initial_net_sum": sum(r["net_full"] for r in sidecar_rows if r["derived_stop_class_v2"] == "TRUE_INITIAL_STOP"),
        },
        "cooldown_replay_comparison_w_full": {
            "config_basis": "post_initial_stop_cooldown 4h / rolling 2 stops in 48h -> 24h cooldown / portfolio 2 consecutive stops -> 2h circuit（regime_shadow）",
            "post4h_active_before_entry_naive_n": n_4h_naive,
            "post4h_active_before_entry_clean_n": n_4h_clean,
            "rolling_active_before_entry_naive_n": n_roll_naive,
            "rolling_active_before_entry_clean_n": n_roll_clean,
            "portfolio_circuit_active_before_entry_naive_n": n_cir_naive,
            "portfolio_circuit_active_before_entry_clean_n": n_cir_clean,
            "differing_entries_detail": diffs_detail,
            "note": "本比较统计『若该规则严格执行会在入场时点触发拦截』的反事实口径；线上实际 4h 冷却已有 0 漏拦（leak_post_4h_rule_n=0），差异主要出现在收紧型规则或历史回放的计数上，逐笔列出，不硬凑报告数字。",
        },
        "if_4h_applied_to_all_initial_code_naive_vs_clean": {
            "naive_n": len(naive4h_blocked_rows), "clean_n": len(clean4h_blocked_rows),
            "naive_blocked_net_sum": sum(r["net_full"] for r in naive4h_blocked_rows),
            "clean_blocked_net_sum": sum(r["net_full"] for r in clean4h_blocked_rows),
            "naive_blocked_rows": naive4h_blocked_rows, "clean_blocked_rows": clean4h_blocked_rows,
        },
        "raw_ledgers_sha256_unchanged": None,  # 由调用方填
        "exit_reason_schema_version": EXIT_REASON_SCHEMA_VERSION,
    }
