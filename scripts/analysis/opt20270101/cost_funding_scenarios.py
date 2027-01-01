"""Task 3 §5.7 / §7.6 (cost part)：成本 funding 四预注册场景 + funding 补充叠加 + 成本门负控。

铁律：
- 账本未记录 funding 一律 `ledger_funding_status="UNKNOWN"`、`ledger_funding_pnl=None`，
  `missing_funding_zero_fill_n == 0`（绝不补 0，绝不标 OK/PASS），版本常量 `NOT_RECORDED_V1`；
- 公开历史 funding 只作单独补充叠加层 `BINANCE_PUBLIC_HISTORICAL_FUNDING_SUPPLEMENT`，绝不覆盖账本 UNKNOWN；
- 四场景 `base`/`P75`/`P90`/`severe_stress` 参数全部来自预注册锁文件，锁时间必须早于实算时间；
- 模型滑点/价差/冲击全部标 `MODELLED_NOT_OBSERVED`、`actual_orderbook_observed=false`；fee tier 标 `UNKNOWN`；
- 生产 `classify_cost_headroom` 真实调用做正控与 5 类负控 + 组合场景压力降级验证，绝不伪造结果。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics as st
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

_REPO_ROOT_BOOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT_BOOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT_BOOT))

from scripts.analysis.cost_headroom import classify_cost_headroom  # noqa: E402
from src.observability.cost_rules import (  # noqa: E402
    COST_CRITERION_RULE_VERSION,
    COST_PASS_RULE_TEXT,
    FUNDING_MISSING_STATUSES,
    FUNDING_PASS_STATUSES,
    MIN_BLOCKS,
)
from scripts.analysis.opt20270101 import fill_model_stress as fms  # noqa: E402
from scripts.analysis.opt20270101.prereg_common import (  # noqa: E402
    PREREG_REL,
    ROOT,
    canonical_sha256,
    load_and_verify_prereg,
    now_utc_iso,
    quantile_linear,
    sha256_file,
    write_json_lf,
)

MODULE_VERSION = "cost-funding-scenarios-v1"
FUNDING_RATE_VERSION = "NOT_RECORDED_V1"
FUNDING_OVERLAY_SOURCE = "BINANCE_PUBLIC_HISTORICAL_FUNDING_SUPPLEMENT"
FUNDING_FILENAME_REL = "research/strategy_brainstorm_20270101/market_cache/funding_history_w_all_20270101.json"
COST_JSON_REL = "reports/research/20270101_cost_funding_scenarios.json"
COST_CSV_REL = "reports/research/20270101_cost_scenario_ledger.csv"
C_JSON_REL = "reports/analysis/weekly_20270101/counterfactual_20261226_20270101.json"

SCENARIO_KEYS_ORDER = ("base", "P75", "P90", "severe_stress")


def load_funding_cache(root: Path | str = ROOT, offline: bool = True) -> dict[str, Any]:
    if not offline:
        raise ValueError("funding cache loader is offline-only")
    p = Path(root) / FUNDING_FILENAME_REL
    if not p.is_file():
        raise FileNotFoundError(str(p))
    fc = json.loads(p.read_text(encoding="utf-8"))
    if canonical_sha256(fc["funding_by_symbol"]) != fc.get("payload_sha256"):
        raise ValueError("funding cache payload_sha256 mismatch")
    return fc


def compute_funding_overlay(
    *,
    side: str,
    quantity: float,
    entry_price: float,
    entry_time_s: int,
    exit_time_s: int,
    funding_rows: Sequence[Mapping[str, Any]],
    symbol: str | None = None,
) -> dict[str, Any]:
    """公开 funding 补充叠加（不改账本 funding UNKNOWN）。

    现金流公式（写入 prereg 并单测）：
        ``funding_cashflow_to_position = -sign * qty * price_ref * rate``
        其中 ``sign = +1``（LONG）/ ``-1``（SHORT），故正 fundingRate 对 LONG 为负（付费）、对 SHORT 为正（收费）。
    结算窗口边界：``entry_time_s < funding_time_s <= exit_time_s``（开仓秒严格之后、平仓秒含端点）。
    """
    s = str(side).upper()
    if s not in ("LONG", "SHORT"):
        raise ValueError(f"invalid side {side!r}")
    sign = 1.0 if s == "LONG" else -1.0
    qty = float(quantity)
    inc = []
    for r in sorted(funding_rows, key=lambda x: int(x["funding_time_ms"])):
        if symbol is not None and r.get("symbol") is not None and r["symbol"] != symbol:
            continue
        ft_s = int(r["funding_time_s"])
        if not (int(entry_time_s) < ft_s <= int(exit_time_s)):
            continue
        rate = float(r["funding_rate"])
        mp = r.get("mark_price_if_present")
        if mp is not None and float(mp) > 0:
            price_ref = float(mp)
            basis = "BINANCE_FUNDING_MARK_PRICE"
        else:
            price_ref = float(entry_price)
            basis = "ENTRY_PRICE_FALLBACK_MARK_PRICE_MISSING"
        cf = -sign * qty * price_ref * rate
        inc.append({
            "funding_time_ms": int(r["funding_time_ms"]),
            "funding_time_s": ft_s,
            "symbol": str(r.get("symbol") or symbol or ""),
            "position_side": s,
            "funding_rate": rate,
            "price_ref": price_ref,
            "price_ref_basis": basis,
            "notional_usdt_basis": qty * price_ref,
            "quantity_basis": "INITIAL_QUANTITY_HELD_ASSUMPTION",
            "funding_cashflow_to_position": cf,
        })
    cfs = [x["funding_cashflow_to_position"] for x in inc]
    paid = sum(-c for c in cfs if c < 0)
    received = sum(c for c in cfs if c > 0)
    net_cf = sum(cfs)
    fallback_n = sum(1 for x in inc if x["price_ref_basis"] != "BINANCE_FUNDING_MARK_PRICE")
    return {
        "funding_settlement_overlap_n": len(inc),
        "funding_paid": paid,
        "funding_received": received,
        "funding_net": net_cf,
        "funding_net_cost_positive_usdt": -net_cf,
        "funding_mark_price_fallback_n": fallback_n,
        "settlements": inc,
        "settlement_inclusion_rule": "entry_time_s < funding_time_s <= exit_time_s (strict after entry, inclusive at exit second)",
        "direction_sign_convention": "funding_cashflow_to_position = -sign * qty * price_ref * rate, sign=+1 LONG / -1 SHORT; positive rate costs LONG and pays SHORT",
        "funding_net_sign_convention": "funding_net = sum(cashflow) = funding_received - funding_paid (+ receive / - pay)",
        "zero_overlap_note": "overlap_n == 0 是真实 0 次重叠结算计数，不是缺失账本 funding；账本 funding 仍为 UNKNOWN",
    }


def compute_symbol_range_quantiles(
    klines_cache: Mapping[str, Any],
    quantile_qs: tuple[float, float] = (0.75, 0.90),
    min_bars: int = 30,
    half_range_factor: float = 0.5,
) -> dict[str, dict[str, Any]]:
    bars_by_sym = klines_cache["bars_by_symbol"]
    pooled_ranges: list[float] = []
    sym_ranges: dict[str, list[float]] = {}
    for sym, bars in bars_by_sym.items():
        rb = [(float(b["h"]) - float(b["l"])) / float(b["o"]) * 10000.0 for b in bars if float(b["o"]) > 0]
        sym_ranges[sym] = rb
        pooled_ranges.extend(rb)
    pooled_q = {q: quantile_linear(pooled_ranges, q) for q in quantile_qs}
    out = {}
    for sym, rb in sorted(sym_ranges.items()):
        sufficient = len(rb) >= int(min_bars)
        qvals = {}
        for q in quantile_qs:
            qvals[q] = quantile_linear(rb, q) if sufficient else pooled_q[q]
        key75 = f"p{int(round(float(quantile_qs[0]) * 100))}_half_range_bps"
        key90 = f"p{int(round(float(quantile_qs[1]) * 100))}_half_range_bps"
        out[sym] = {
            "symbol": sym,
            "sample_n": len(rb),
            "min_bars_required": int(min_bars),
            "fallback_used": (not sufficient),
            "reason_code": ("SYMBOL_1M_SAMPLE_SUFFICIENT" if sufficient else "INSUFFICIENT_SYMBOL_1M_BARS_FALLBACK_TO_POOLED"),
            "proxy_observable": "1m high-low range bps (h-l)/o*10000; MODELLED_NOT_OBSERVED volatility/liquidity proxy, not bid-ask spread",
            key75: float(half_range_factor) * float(qvals[quantile_qs[0]]),
            key90: float(half_range_factor) * float(qvals[quantile_qs[1]]),
            "q75_range_bps": qvals[quantile_qs[0]],
            "q90_range_bps": qvals[quantile_qs[1]],
        }
    return out


def apply_tradeability_filter(
    intents: Sequence[Mapping[str, Any]], scenario: Mapping[str, Any]
) -> dict[str, Any]:
    """可交易性过滤：不可成交意图保留在意图分母，标 `UNTRADEABLE` + 原因码，绝不丢弃分母。

    规则参数从 `scenario` 读取：`min_entry_1m_quote_volume_usdt` 与
    `max_entry_1m_range_bps_for_tradable`。未成交意图实际现金盈亏为 0（未建仓，附
    `UNFILLED_NO_POSITION_OPENED_ZERO_CASHFLOW` 原因码），机会成本单独标 `MODELLED_NOT_OBSERVED` 为 None。
    """
    min_q = float(scenario["min_entry_1m_quote_volume_usdt"])
    max_rng = float(scenario["max_entry_1m_range_bps_for_tradable"])
    out_rows = []
    for it in intents:
        rng = it.get("entry_1m_range_bps")
        vol = it.get("entry_1m_quote_volume_usdt")
        reasons = []
        if rng is None or vol is None or not (math.isfinite(float(rng)) and math.isfinite(float(vol))):
            reasons.append("ENTRY_1M_METRIC_MISSING_CONSERVATIVE_UNTRADEABLE")
        else:
            if float(rng) > max_rng:
                reasons.append("ENTRY_1M_RANGE_ABOVE_SCENARIO_MAX")
            if float(vol) < min_q:
                reasons.append("ENTRY_1M_QUOTE_VOLUME_BELOW_SCENARIO_MIN")
        tradeable = (not reasons)
        hypo_net = it.get("filled_sim_net_usdt")
        would_win = bool(it.get("would_win", (float(hypo_net) > 0 if hypo_net is not None else False)))
        if tradeable:
            status = "TRADEABLE"
            rc = "TRADEABLE_UNDER_SCENARIO_FILTER"
            realized_net = float(hypo_net) if hypo_net is not None else 0.0
            hit_in_den = would_win
            filled = True
        else:
            status = "UNTRADEABLE"
            rc = ";".join(reasons)
            realized_net = 0.0  # 未建仓的已实现现金流恒 0（非缺失 funding 补零）
            hit_in_den = False
            filled = False
        out_rows.append({
            "intent_id": it.get("intent_id"),
            "position_id": it.get("position_id"),
            "symbol": it.get("symbol"),
            "entry_1m_range_bps": rng,
            "entry_1m_quote_volume_usdt": vol,
            "tradeability_status": status,
            "filled": filled,
            "reason_code": rc,
            "realized_net_usdt": realized_net,
            "realized_cashflow_reason_code": ("INTENT_FILLED_MODEL_CASHFLOW" if filled else "UNFILLED_NO_POSITION_OPENED_ZERO_CASHFLOW"),
            "hypothetical_net_if_filled_diagnostic_only": hypo_net,
            "hit_counted_in_intention_rate": hit_in_den,
            "unfilled_opportunity_usdt": None,
            "unfilled_opportunity_cost_status": "MODELLED_NOT_OBSERVED",
        })
    n_int = len(out_rows)
    n_fill = sum(1 for r in out_rows if r["filled"])
    n_unt = n_int - n_fill
    n_win = sum(1 for r in out_rows if r["hit_counted_in_intention_rate"])
    return {
        "intention_denominator_n": n_int,
        "filled_n": n_fill,
        "untradeable_n": n_unt,
        "fill_rate": (n_fill / n_int if n_int else None),
        "unfilled_rate": (n_unt / n_int if n_int else None),
        "winners_count_in_intention_numerator": n_win,
        "hit_rate_intention_denominator": (n_win / n_int if n_int else None),
        "hit_rate_filled_only_diagnostic": (n_win / n_fill if n_fill else None),
        "intention_denominator_rule": "all intents including UNTRADEABLE stay in intention_denominator_n; hit_rate_intention_denominator uses that denominator",
        "unfilled_opportunity_cost_status": "MODELLED_NOT_OBSERVED",
        "scenario_filter_parameters": {"min_entry_1m_quote_volume_usdt": min_q, "max_entry_1m_range_bps_for_tradable": max_rng},
        "rows": out_rows,
    }


def _nc_summary(name: str, inp: Mapping[str, Any], res: Mapping[str, Any]) -> dict[str, Any]:
    non_pass = (res["status"] != "PASS" and res["passes"] is False)
    return {
        "name": name,
        "input_summary": dict(inp),
        "status": res["status"],
        "reason_code": res["reason_code"],
        "passes": res["passes"],
        "non_pass_confirmed": bool(non_pass),
        "degraded_from_pass": bool(non_pass),
        "full_production_result": dict(res),
    }


def run_cost_gate_negative_controls(
    *,
    baseline_input: Mapping[str, Any] | None = None,
    scenario_drags: Mapping[str, float] | None = None,
    portfolio_params: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """调用生产 `classify_cost_headroom` 真实判定：1 正控 PASS + 5 类负控（含子用例）全部非 PASS。"""
    base_in = dict(baseline_input) if baseline_input is not None else {
        "expectancy_point": 5.0, "ci_low": 3.0, "ci_high": 7.0, "cost_per_trade": 3.0,
        "n_positions": 50, "n_blocks": 20, "min_headroom": 1.0, "min_blocks": 10,
        "mde": 1.0, "target_effect": 1.4048, "funding_required": True, "funding_status": "MEASURED_OK",
    }
    base_res = classify_cost_headroom(**base_in)
    base_pass = (base_res["status"] == "PASS" and base_res["passes"] is True)
    baseline_block = {
        "input_summary": dict(base_in),
        "status": base_res["status"],
        "reason_code": base_res["reason_code"],
        "passes": base_res["passes"],
        "cost_headroom": base_res["cost_headroom"],
        "full_production_result": dict(base_res),
    }

    def _run(name: str, **overrides):
        inp = dict(base_in, **overrides)
        res = classify_cost_headroom(**inp)
        return _nc_summary(name, inp, res)

    controls = {
        "cost_double": _run("cost_double", cost_per_trade=float(base_in["cost_per_trade"]) * 2.0),
        "mean_negative": _run("mean_negative", expectancy_point=-1.0),
        "cost_missing": _run("cost_missing", cost_per_trade=None),
        "funding_missing": _run("funding_missing", funding_required=True, funding_status="UNKNOWN"),
        "ci_crosses_zero": _run("ci_crosses_zero", ci_low=-1.0, ci_high=float(base_in["ci_high"])),
    }
    subcases = {
        "cost_double": [_run("cost_inject_large_spread", cost_per_trade=float(base_in["cost_per_trade"]) + 5.0)],
        "mean_negative": [_run("mean_negative_ci_high_negative", expectancy_point=-1.0, ci_high=-0.5)],
        "cost_missing": [],
        "funding_missing": [
            _run("funding_none_required", funding_required=True, funding_status=None),
            _run("funding_not_recorded_v1_version_string", funding_required=True, funding_status=FUNDING_RATE_VERSION),
            _run("funding_not_recorded_missing_status", funding_required=True, funding_status="NOT_RECORDED"),
        ],
        "ci_crosses_zero": [_run("ci_low_touches_zero", ci_low=0.0, ci_high=float(base_in["ci_high"]))],
    }
    all_main_ok = all(c["non_pass_confirmed"] and c["degraded_from_pass"] for c in controls.values())
    all_sub_ok = True
    for key, subs in subcases.items():
        controls[key]["subcases"] = subs
        all_sub_ok = all_sub_ok and all(s["non_pass_confirmed"] for s in subs)

    portfolio_block = None
    portfolio_ok = True
    if scenario_drags is not None and portfolio_params is not None:
        g0 = float(portfolio_params["gross_expectancy_usdt"])
        gl0 = float(portfolio_params["gross_ci_low_usdt"])
        gh0 = float(portfolio_params["gross_ci_high_usdt"])
        per_s = {}
        for skey, drag in scenario_drags.items():
            d = float(drag)
            inp = {
                "expectancy_point": g0 - d, "ci_low": gl0 - d, "ci_high": gh0 - d,
                "cost_per_trade": d, "n_positions": 23, "n_blocks": 10, "min_blocks": MIN_BLOCKS,
                "mde": 1.0, "target_effect": float(portfolio_params.get("target_effect", 1.4048)),
                "funding_required": False,
            }
            res = classify_cost_headroom(**inp)
            nc = _nc_summary(f"portfolio_cost_scenario_{skey}", inp, res)
            nc["total_net_drag_per_trade_usdt"] = d
            per_s[skey] = nc
        must_deg = list(portfolio_params.get("must_degrade_from_pass_scenarios") or ["P90", "severe_stress"])
        portfolio_ok = bool(per_s["base"]["status"] == "PASS" and all(
            per_s[s]["status"] != "PASS" and per_s[s]["passes"] is False and per_s[s]["degraded_from_pass"] for s in must_deg
        ))
        portfolio_block = {
            "formula": "expectancy_point = G - total_net_drag_s; CI = [ci_low_gross - d, ci_high_gross - d]; cost_per_trade = total_net_drag_s (deterministic cost drag shift)",
            "per_scenario": per_s,
            "must_degrade_from_pass_scenarios": must_deg,
            "all_required_degraded_from_pass": portfolio_ok,
        }

    overall_ok = bool(base_pass and all_main_ok and all_sub_ok and portfolio_ok)
    return {
        "production_function": "scripts/analysis/cost_headroom.py::classify_cost_headroom (real calls, no mocking)",
        "criterion_rule_version": COST_CRITERION_RULE_VERSION,
        "cost_pass_rule_text": COST_PASS_RULE_TEXT,
        "funding_pass_statuses_whitelist": sorted(FUNDING_PASS_STATUSES),
        "funding_missing_statuses": sorted(FUNDING_MISSING_STATUSES),
        "min_blocks_constant": MIN_BLOCKS,
        "funding_rate_version_in_pass_whitelist": FUNDING_RATE_VERSION in FUNDING_PASS_STATUSES,
        "real_ledger_funding_status_UNKNOWN_in_pass_whitelist": "UNKNOWN" in FUNDING_PASS_STATUSES,
        "baseline_pass": baseline_block,
        "controls": controls,
        "portfolio_scenario_stress": portfolio_block,
        "cost_gate_negative_controls_pass": overall_ok,
    }


COST_CSV_FIELDS = [
    "position_id", "symbol", "side", "scenario", "entry_time", "entry_price", "exit_time_s", "quantity",
    "entry_notional", "scenario_gross_pnl", "entry_cost", "entry_fee", "exit_fee", "entry_slippage",
    "exit_slippage", "spread_cost", "impact_cost", "trading_cost_total",
    "funding_paid", "funding_received", "funding_net",
    "borrow_financing", "partial_fill_unfilled_cost", "unfilled_opportunity", "unfilled_opportunity_cost_status",
    "unfilled_reason_code", "unfilled_order_intent_count",
    "scenario_net_ex_funding", "mean_net", "scenario_net_with_public_funding_overlay", "ledger_anchor_cost_bridge_net",
    "ledger_net_pnl_full", "ledger_cost_ref",
    "ledger_funding_status", "ledger_funding_pnl", "ledger_funding_version", "funding_rate_version",
    "ledger_funding_zero_fill_contribution",
    "funding_overlay_source", "funding_settlement_overlap_n",
    "slippage_bps_per_side", "slippage_status", "spread_status", "impact_status", "actual_orderbook_observed",
    "actual_fee_tier_status", "fee_tier", "fee_assumption_label", "borrow_financing_status",
    "reason_code", "experiment_fingerprint_sha256",
    "stop_gap_price_loss_usdt",  # 追加列（保留全部既有列顺序与值不变）
]

COST_ITEM_KEYS = (
    "entry_cost", "entry_fee", "exit_fee", "entry_slippage", "exit_slippage",
    "spread_cost", "impact_cost", "trading_cost_total", "funding_paid", "funding_received", "funding_net",
    "stop_gap_price_loss_usdt",
)


def _gross_pos(side: str, entry: float, exit_p: float, qty: float) -> float:
    return (entry - exit_p) * qty if side == "SHORT" else (exit_p - entry) * qty


def verify_cost_csv_readback(csv_path: Path | str, scenarios_summary: Mapping[str, Any]) -> dict[str, Any]:
    """从磁盘独立 csv.DictReader 回读重算场景均值净额与 funding 合计，与 JSON 对比（1e-6）。"""
    with open(csv_path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    mismatches = []
    for skey in SCENARIO_KEYS_ORDER:
        sub = [r for r in rows if r["scenario"] == skey]
        mean_net = sum(float(r["scenario_net_ex_funding"]) for r in sub) / len(sub) if sub else None
        fnet = sum(float(r["funding_net"]) for r in sub)
        js = scenarios_summary[skey]
        if len(sub) != 23:
            mismatches.append({"scenario": skey, "field": "n", "got": len(sub), "expected": 23})
        if mean_net is None or abs(mean_net - js["net_mean"]) >= 1e-6:
            mismatches.append({"scenario": skey, "field": "net_mean", "got": mean_net, "expected": js["net_mean"]})
        if abs(fnet - js["funding_net_sum"]) >= 1e-6:
            mismatches.append({"scenario": skey, "field": "funding_net_sum", "got": fnet, "expected": js["funding_net_sum"]})
        if any(r["ledger_funding_status"] != "UNKNOWN" or r["ledger_funding_pnl"] != "" for r in sub):
            mismatches.append({"scenario": skey, "field": "ledger_funding_unknown_or_nonnull"})
    return {
        "csv_readback_consistent": (not mismatches),
        "mismatches": mismatches,
        "rows_read": len(rows),
        "recomputed_independently_from_disk": True,
    }


def run_cost_funding_scenarios(
    root: Path | str = ROOT,
    *,
    prereg_path: Path | str | None = None,
    offline: bool = True,
    write_outputs: bool = True,
    out_json_path: Path | str | None = None,
    out_csv_path: Path | str | None = None,
) -> dict[str, Any]:
    if not offline:
        raise ValueError("cost_funding_scenarios is offline-only")
    root = Path(root).resolve()
    pp = Path(prereg_path) if prereg_path is not None else root / PREREG_REL
    prereg, prereg_info = load_and_verify_prereg(pp, computed_at_utc=now_utc_iso(), require_before_compute=True)
    cpr = prereg["cost_scenarios"]
    assert cpr["FUNDING_RATE_VERSION"] == FUNDING_RATE_VERSION == "NOT_RECORDED_V1"
    assert set(cpr["scenarios"].keys()) == set(SCENARIO_KEYS_ORDER)

    kc = fms.load_klines_1m_cache(root, offline=True)
    fc = load_funding_cache(root, offline=True)
    positions = kc["positions"]
    assert len(positions) == 23
    # 核验 23 笔账本 funding 均未记录（非空数值数必须为 0）
    non_null_funding_total = sum(int(p["ledger_funding_non_null_values_n"]) for p in positions)
    assert non_null_funding_total == 0, f"unexpected non-null ledger funding values: {non_null_funding_total}"
    missing_funding_zero_fill_n = 0  # 代码逻辑从不给缺失 funding 赋 0；下面逐行断言 pnl is None

    q_by_sym = compute_symbol_range_quantiles(
        kc,
        quantile_qs=(0.75, 0.90),
        min_bars=int(cpr["proxy_definition"]["min_bars_for_symbol_quantile"]),
        half_range_factor=float(cpr["proxy_definition"]["half_range_factor"]),
    )
    # 通用按场景 q 与 multiplier 计算（若场景 q 非 0.75/0.90 也能直接算）
    sym_ranges = {
        sym: [(float(b["h"]) - float(b["l"])) / float(b["o"]) * 10000.0 for b in bars]
        for sym, bars in kc["bars_by_symbol"].items()
    }
    agg15 = {sym: fms.aggregate_1m_to_15m(bars) for sym, bars in kc["bars_by_symbol"].items()}
    m1_by_sym = {sym: {int(b["t"]): b for b in bars} for sym, bars in kc["bars_by_symbol"].items()}
    cj = json.loads((root / C_JSON_REL).read_text(encoding="utf-8"))
    crows_by_pid = {r["position_id"]: r for r in cj["rows_W_all"]}

    # 固定入场 legacy 自然生命周期基准路径（所有 23 笔在 32 bar 内自然闭合）
    base_res_by_pid = {}
    for p in positions:
        fut15 = [b for b in agg15[p["symbol"]] if b["timestamp"] > p["entry_time"]]
        r = fms.replay_position(
            side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"], stop_pct=p["stop_pct"],
            bars=fut15, profile="legacy", order_mode="legacy_stop_first", stop_gap_hypothesis="exact_stop",
            admin_followup_bars=None,
        )
        assert r["closed"], f"expected natural close within 32 bars for {p['position_id']}"
        base_res_by_pid[p["position_id"]] = r

    fp_ver = cpr["experiment_fingerprint_versions"]
    data_version = {
        "klines_1m_payload_sha256": kc["payload_sha256"],
        "funding_payload_sha256": fc["payload_sha256"],
        "prereg_sha256": prereg_info["prereg_sha256"],
    }
    manifest = kc["baseline_crosscheck_provenance"]
    strategy_version = {
        "manifest_config_sha256": manifest.get("config_sha256"),
        "profile": "legacy fixed-entry (exit_sim EXIT_PROFILES['legacy'])",
    }

    scenarios_summary: dict[str, dict[str, Any]] = {}
    csv_rows: list[dict[str, Any]] = []
    scenario_fingerprints: dict[str, str] = {}
    scenario_drags_for_gate: dict[str, float] = {}

    for skey in SCENARIO_KEYS_ORDER:
        spec = cpr["scenarios"][skey]
        fee_bps = float(spec["fee_bps_per_side"])
        spread_bps = float(spec["spread_bps_per_side"])
        impact_bps = float(spec["impact_bps_per_side"])
        gap_bps = float(spec["stop_gap_extra_slippage_bps"])
        sym_slip_bps: dict[str, float] = {}
        sym_slip_reason: dict[str, str] = {}
        for sym in kc["symbols"]:
            if spec["slippage_mode"] == "fixed":
                sym_slip_bps[sym] = float(spec["slippage_bps_per_side"])
                sym_slip_reason[sym] = "FIXED_SCENARIO_PARAMETER_BPS"
            else:
                qv = float(spec["quantile"])
                mult = float(spec["slippage_multiplier"])
                if qv == 0.75:
                    qhalf = q_by_sym[sym]["p75_half_range_bps"]  # 已含 0.5 因子
                    reason = q_by_sym[sym]["reason_code"]
                    val = mult * qhalf
                elif qv == 0.90:
                    qhalf = q_by_sym[sym]["p90_half_range_bps"]
                    reason = q_by_sym[sym]["reason_code"]
                    val = mult * qhalf
                else:
                    rb = sym_ranges[sym]
                    if len(rb) >= int(cpr["proxy_definition"]["min_bars_for_symbol_quantile"]):
                        val = mult * 0.5 * float(quantile_linear(rb, qv))
                        reason = "SYMBOL_1M_SAMPLE_SUFFICIENT"
                    else:
                        val = mult * 0.5 * float(quantile_linear([x for arr in sym_ranges.values() for x in arr], qv))
                        reason = "FALLBACK"
                sym_slip_bps[sym] = val
                sym_slip_reason[sym] = reason

        rows_s: list[dict[str, Any]] = []
        for p in positions:
            sym = p["symbol"]
            side = p["side"]
            ep = float(p["entry_price"])
            qty = float(p["quantity"])
            entry_notional = ep * qty
            slip_bps = float(sym_slip_bps[sym])
            base_r = base_res_by_pid[p["position_id"]]
            legs = base_r["legs"]
            exit_time_s = int(legs[-1]["ts"])

            entry_fee = entry_notional * fee_bps / 10000.0
            entry_slip = entry_notional * slip_bps / 10000.0
            entry_cost = entry_fee + entry_slip
            entry_spread = entry_notional * spread_bps / 10000.0
            entry_impact = entry_notional * impact_bps / 10000.0

            exit_fee = 0.0
            exit_slip = 0.0
            exit_spread = 0.0
            exit_impact = 0.0
            gross_scen = 0.0
            stop_gap_price_loss = 0.0
            for lg in legs:
                q_leg = float(lg["quantity"])
                p0 = float(lg["price"])
                p_scen = p0
                if lg["reason"] in ("INITIAL_STOP_HIT", "BREAKEVEN_STOP_HIT") and gap_bps != 0.0:
                    p_scen = p0 * (1.0 - gap_bps / 10000.0) if side == "LONG" else p0 * (1.0 + gap_bps / 10000.0)
                n_leg = abs(q_leg * p_scen)
                exit_fee += n_leg * fee_bps / 10000.0
                exit_slip += n_leg * slip_bps / 10000.0
                exit_spread += n_leg * spread_bps / 10000.0
                exit_impact += n_leg * impact_bps / 10000.0
                gross_scen += _gross_pos(side, ep, p_scen, q_leg)
                stop_gap_price_loss += (_gross_pos(side, ep, p0, q_leg) - _gross_pos(side, ep, p_scen, q_leg))

            spread_cost = entry_spread + exit_spread
            impact_cost = entry_impact + exit_impact
            trading_cost_total = entry_cost + exit_fee + exit_slip + spread_cost + impact_cost
            net_ex_funding = gross_scen - trading_cost_total

            if skey == "base":
                # 与 replay_position 基准全腿净额交叉校验（同 fee/slippage 参数时恒等）
                assert abs(net_ex_funding - base_r["net_full_all_legs"]) < 1e-9

            ov = compute_funding_overlay(
                side=side, quantity=qty, entry_price=ep,
                entry_time_s=int(p["entry_time"]), exit_time_s=exit_time_s,
                funding_rows=fc["funding_by_symbol"][sym], symbol=sym,
            )
            assert ov["funding_net"] is not None
            f_net = float(ov["funding_net"])
            net_with_overlay = net_ex_funding + f_net
            ledger_net_full = float(p["c_json_net_pnl_full"])
            ledger_cost_ref = float(crows_by_pid[p["position_id"]]["cost"])
            # 账本锚定成本桥：在账本 net_pnl_full 上扣除 stop gap 价格损失并替换账本成本项为场景成本
            ledger_bridge_net = ledger_net_full - stop_gap_price_loss - (trading_cost_total - ledger_cost_ref)

            ledger_funding_status = "UNKNOWN"
            ledger_funding_pnl = None
            zero_fill_contrib = 0  # 未对缺失 funding 补 0 的计数贡献
            assert ledger_funding_pnl is None and ledger_funding_status == "UNKNOWN"

            fp_scen_obj = {
                "cost_model_version": fp_ver["cost_model_version"],
                "backtest_simulator_version": fp_ver["backtest_simulator_version"],
                "strategy_version": strategy_version,
                "data_version": data_version,
                "scenario_key": skey,
                "scenario_params": spec,
                "symbol_slippage_bps_per_side": sym_slip_bps,
            }
            fp_scen_sha = canonical_sha256(fp_scen_obj)
            scenario_fingerprints[skey] = fp_scen_sha

            reason_code = (
                "LEDGER_FUNDING_UNRECORDED_UNKNOWN_SIMULATOR_PATH_SCENARIO_NET"
                if net_ex_funding is not None else "COMPUTE_MISSING"
            )
            rec = {
                "position_id": p["position_id"], "symbol": sym, "side": side, "scenario": skey,
                "entry_time": int(p["entry_time"]), "entry_price": ep, "exit_time_s": exit_time_s, "quantity": qty,
                "entry_notional": entry_notional, "scenario_gross_pnl": gross_scen,
                "entry_cost": entry_cost, "entry_fee": entry_fee, "exit_fee": exit_fee,
                "entry_slippage": entry_slip, "exit_slippage": exit_slip,
                "spread_cost": spread_cost, "impact_cost": impact_cost, "trading_cost_total": trading_cost_total,
                "funding_paid": float(ov["funding_paid"]), "funding_received": float(ov["funding_received"]), "funding_net": f_net,
                "borrow_financing": None,
                "partial_fill_unfilled_cost": None, "unfilled_opportunity": None,
                "unfilled_opportunity_cost_status": "MODELLED_NOT_OBSERVED",
                "unfilled_reason_code": "NO_UNFILLED_ORDER_INTENT_IN_FULL_FILL_SIM_PATH_BUT_OPPORTUNITY_COST_MODELLED_NOT_OBSERVED",
                "unfilled_order_intent_count": int(base_r["unfilled_intent_count"]),
                "stop_gap_price_loss_usdt": stop_gap_price_loss,
                "scenario_net_ex_funding": net_ex_funding,
                "mean_net": net_ex_funding,
                "scenario_net_with_public_funding_overlay": net_with_overlay,
                "ledger_anchor_cost_bridge_net": ledger_bridge_net,
                "ledger_net_pnl_full": ledger_net_full,
                "ledger_cost_ref": ledger_cost_ref,
                "ledger_funding_status": ledger_funding_status,
                "ledger_funding_pnl": ledger_funding_pnl,
                "ledger_funding_version": FUNDING_RATE_VERSION,
                "funding_rate_version": FUNDING_RATE_VERSION,
                "ledger_funding_zero_fill_contribution": zero_fill_contrib,
                "funding_overlay_source": FUNDING_OVERLAY_SOURCE,
                "funding_settlement_overlap_n": int(ov["funding_settlement_overlap_n"]),
                "funding_mark_price_fallback_n": int(ov["funding_mark_price_fallback_n"]),
                "slippage_bps_per_side": slip_bps,
                "slippage_bps_reason_code": sym_slip_reason[sym],
                "slippage_status": "MODELLED_NOT_OBSERVED",
                "spread_status": "MODELLED_NOT_OBSERVED",
                "impact_status": "MODELLED_NOT_OBSERVED",
                "actual_orderbook_observed": False,
                "actual_fee_tier_status": "UNKNOWN",
                "fee_tier": "UNKNOWN",
                "fee_assumption_label": spec["fee_assumption_label"],
                "borrow_financing_status": "NOT_APPLICABLE_OR_UNKNOWN",
                "reason_code": reason_code,
                "experiment_fingerprint_sha256": fp_scen_sha,
                "experiment_fingerprint": fp_scen_obj,
            }
            rows_s.append(rec)
            csv_rec = {k: rec.get(k) for k in COST_CSV_FIELDS}
            csv_rec["actual_orderbook_observed"] = "false"
            csv_rows.append(csv_rec)

        n = len(rows_s)
        mean_net = sum(r["scenario_net_ex_funding"] for r in rows_s) / n
        nets = [r["scenario_net_ex_funding"] for r in rows_s]
        itemized_sums = {k: sum(float(r[k]) for r in rows_s) for k in COST_ITEM_KEYS}
        itemized_means = {k: itemized_sums[k] / n for k in COST_ITEM_KEYS}
        scenario_drags_for_gate[skey] = itemized_means["trading_cost_total"] + itemized_means["stop_gap_price_loss_usdt"]
        # 真实 symbol|utc_day 簇数
        import datetime as _dt
        cluster_ids = {
            f"{p['symbol']}|{_dt.datetime.fromtimestamp(int(p['entry_time']), _dt.timezone.utc).strftime('%Y-%m-%d')}"
            for p in positions
        }
        n_blocks_real = len(cluster_ids)
        cost_gate_real = classify_cost_headroom(
            expectancy_point=mean_net,
            ci_low=quantile_linear(nets, 0.025),
            ci_high=quantile_linear(nets, 0.975),
            cost_per_trade=itemized_means["trading_cost_total"],
            n_positions=n, n_blocks=n_blocks_real, min_blocks=MIN_BLOCKS,
            funding_required=True, funding_status="UNKNOWN",
        )

        scenarios_summary[skey] = {
            "scenario_key": skey,
            "compute_status": "PASS",
            "description": spec.get("description") or ("task book §5.7 fourth gap/stress scenario" if skey == "severe_stress" else f"per-symbol 1m half-range quantile q={spec.get('quantile')}"),
            "correspondence": spec.get("correspondence", "base = 既有 5+5bps 参考基线；P75/P90 = 分 symbol 实证分位滑点代理场景"),
            "n": n,
            "net_mean": mean_net,
            "mean_net": mean_net,
            "net_sum": sum(nets),
            "scenario_net_ex_funding_mean": mean_net,
            "scenario_net_ex_funding_sum": sum(nets),
            "left_tail_5pct": quantile_linear(nets, 0.05),
            "scenario_net_with_public_funding_overlay_mean": sum(r["scenario_net_with_public_funding_overlay"] for r in rows_s) / n,
            "scenario_net_with_public_funding_overlay_sum": sum(r["scenario_net_with_public_funding_overlay"] for r in rows_s),
            "ledger_anchor_cost_bridge_net_mean": sum(r["ledger_anchor_cost_bridge_net"] for r in rows_s) / n,
            "ledger_anchor_cost_bridge_net_sum": sum(r["ledger_anchor_cost_bridge_net"] for r in rows_s),
            "funding_net_sum": itemized_sums["funding_net"],
            "funding_net_mean": itemized_means["funding_net"],
            "funding_settlement_overlap_n_sum": sum(r["funding_settlement_overlap_n"] for r in rows_s),
            "positions_with_funding_overlap_n": sum(1 for r in rows_s if r["funding_settlement_overlap_n"] > 0),
            "positions_with_zero_funding_overlap_n": sum(1 for r in rows_s if r["funding_settlement_overlap_n"] == 0),
            "funding_mark_price_fallback_total_n": sum(r["funding_mark_price_fallback_n"] for r in rows_s),
            "itemized_sums": itemized_sums,
            "itemized_means": itemized_means,
            "per_symbol_slippage_bps_per_side": sym_slip_bps,
            "per_position_slippage_bps_range": [min(r["slippage_bps_per_side"] for r in rows_s), max(r["slippage_bps_per_side"] for r in rows_s)],
            "spread_zero_param_note": "spread_cost=0.0 为参数化结构零（价差代理并入 slippage_bps 不重复计），标 MODELLED_NOT_OBSERVED，绝非观测到零买卖价差" if spread_bps == 0.0 else "explicit spread bps charged separately in scenario",
            "fee_bps_per_side": fee_bps,
            "actual_fee_tier_status": "UNKNOWN",
            "fee_tier": "UNKNOWN",
            "fee_assumption_label": spec["fee_assumption_label"],
            "slippage_status": "MODELLED_NOT_OBSERVED",
            "spread_status": "MODELLED_NOT_OBSERVED",
            "impact_status": "MODELLED_NOT_OBSERVED",
            "actual_orderbook_observed": False,
            "ledger_funding_status": "UNKNOWN",
            "ledger_funding_pnl_all_null": all(r["ledger_funding_pnl"] is None for r in rows_s),
            "experiment_fingerprint": rows_s[0]["experiment_fingerprint"],
            "experiment_fingerprint_sha256": scenario_fingerprints[skey],
            "production_cost_gate_with_real_ledger_funding_UNKNOWN": {
                "input_ci_method": "descriptive cross-position linear quantiles (q=0.025,0.975) — NOT formal block-bootstrap CI",
                "n_blocks_symbol_utc_day": n_blocks_real,
                "status": cost_gate_real["status"],
                "reason_code": cost_gate_real["reason_code"],
                "passes": cost_gate_real["passes"],
                "cost_headroom": cost_gate_real["cost_headroom"],
            },
        }

    # 账本 funding 与 overlay 汇总（各场景共享同一自然路径 exit_time，overlay 相同）
    base_sc = scenarios_summary["base"]
    funding_overlay_summary = {
        "funding_quantity_basis": "INITIAL_QUANTITY",
        "funding_quantity_model_assumption_note": (
            "按初始持仓数量 qty（prereg qty_basis=INITIAL_QUANTITY_HELD_ASSUMPTION）计算整个重叠期名义，"
            "未随分批 TP 后剩余数量递减；模型约定另注：部分成交下 TP 档一旦尝试即加入 tp_consumed，"
            "该档未成交剩余部分不在后续 bar 重试同一档 TP（剩余数量仍守恒并标 partial_fill）。"
        ),
        "funding_overlay_source": FUNDING_OVERLAY_SOURCE,
        "funding_overlay_fetch_timestamp_utc": fc["fetched_at_utc"],
        "source_endpoint": fc["source_endpoint"],
        "funding_cache_version": fc["cache_version"],
        "funding_cache_payload_sha256": fc["payload_sha256"],
        "funding_cache_file_sha256": sha256_file(root / FUNDING_FILENAME_REL),
        "total_settlement_overlap_events": base_sc["funding_settlement_overlap_n_sum"],
        "positions_with_overlap_n": base_sc["positions_with_funding_overlap_n"],
        "positions_with_zero_overlap_n": base_sc["positions_with_zero_funding_overlap_n"],
        "zero_overlap_positions_semantics": "真实 0 次重叠结算的持仓数（非缺失 funding 计数；所有 23 笔账本 funding 仍 UNKNOWN）",
        "funding_paid_sum_usdt": base_sc["itemized_sums"]["funding_paid"],
        "funding_received_sum_usdt": base_sc["itemized_sums"]["funding_received"],
        "funding_net_cashflow_sum_usdt": base_sc["funding_net_sum"],
        "funding_mark_price_fallback_total_n": base_sc["funding_mark_price_fallback_total_n"],
        "direction_sign_convention": "funding_cashflow_to_position = -sign*qty*price_ref*rate (sign +1 LONG / -1 SHORT); positive rate costs LONG & pays SHORT",
    }

    # 可交易性演示（基于真实冻结 1m 的入场前一根已收盘 1m bar；意图分母保留 UNTRADEABLE）
    td_params = cpr["tradeability_demo_parameters"]
    intents = []
    base_net_by_pid = {r["position_id"]: r for r in rows_s}
    for p in positions:
        t_prev = (int(p["entry_time"]) // 60) * 60 - 60
        b_prev = m1_by_sym[p["symbol"]].get(t_prev)
        assert b_prev is not None, f"missing PIT 1m bar at {t_prev} for {p['symbol']}"
        rng = (float(b_prev["h"]) - float(b_prev["l"])) / float(b_prev["o"]) * 10000.0
        qv = float(b_prev["v"]) * float(b_prev["c"])
        intents.append({
            "intent_id": f"intent_{p['position_id']}",
            "position_id": p["position_id"],
            "symbol": p["symbol"],
            "entry_1m_range_bps": rng,
            "entry_1m_quote_volume_usdt": qv,
            "filled_sim_net_usdt": float(p["c_json_net_pnl_full"]),
            "would_win": float(p["c_json_net_pnl_full"]) > 0,
        })
    td_out = apply_tradeability_filter(intents, td_params)
    td_out["demo_source"] = "23 real W_all entry signals evaluated on PIT previous closed 1m bar (t=floor_min(entry_time)-60) with pre-registered scenario filter thresholds; counterfactual ledger net only used for diagnostic would_win flag, never added as cashflow to UNTRADEABLE rows"
    td_out["real_ledger_filled_positions_n_separate"] = 23

    # 生产成本门负控（组合压力总拖累 = 平均交易成本 + 平均 stop gap 价格损失）
    nc_params = cpr["cost_gate_negative_controls"]
    nc_out = run_cost_gate_negative_controls(
        baseline_input=nc_params["baseline_input"],
        scenario_drags=scenario_drags_for_gate,
        portfolio_params=nc_params["portfolio_scenario_stress"],
    )

    overall_fp = {
        "cost_model_version": fp_ver["cost_model_version"],
        "backtest_simulator_version": fp_ver["backtest_simulator_version"],
        "strategy_version": strategy_version,
        "data_version": data_version,
        "scenario_fingerprint_sha256_by_scenario": scenario_fingerprints,
    }
    overall_fp_sha = canonical_sha256(overall_fp)

    base_scen_ref_sum = scenarios_summary["base"]["net_sum"]
    status_ok = bool(
        prereg_info["prereg_locked_before_compute"]
        and nc_out["cost_gate_negative_controls_pass"]
        and missing_funding_zero_fill_n == 0
        and set(SCENARIO_KEYS_ORDER).issubset(scenarios_summary.keys())
        and len(csv_rows) == 92
        and td_out["intention_denominator_n"] == len(td_out["rows"])
    )

    report = {
        "module_version": MODULE_VERSION,
        "computed_at_utc": prereg_info["computed_at_utc"],
        "status": "PASS" if status_ok else "FAIL",
        "status_semantics": "compute integrity / negative control verification status only — NOT strategy live readiness",
        "strategy_verdict": "NO_GO",
        "live_permission": "NO_GO",
        "formal_h1_h4_h5_status": "NOT_RUN",
        "prereg": prereg_info,
        "prereg_sha256": prereg_info["prereg_sha256"],
        "FUNDING_RATE_VERSION": FUNDING_RATE_VERSION,
        "funding_rate_version": FUNDING_RATE_VERSION,
        "ledger_funding_version": FUNDING_RATE_VERSION,
        "ledger_funding_status": "UNKNOWN",
        "ledger_funding_pnl": None,
        "ledger_funding_pnl_all_null": all(r["ledger_funding_pnl"] is None for r in csv_rows),
        "missing_funding_zero_fill_n": missing_funding_zero_fill_n,
        "ledger_funding_zero_filled_count": 0,
        "ledger_funding_non_null_values_observed_in_ledger": non_null_funding_total,
        "ledger_funding_evidence_note": "23 笔持仓全部本地 paper_trades.jsonl 行均无 funding 键（keys_found 为空、non_null_values=0），故记 UNKNOWN + pnl=None，绝不补 0；公共 funding 仅作旁列叠加。",
        "funding_overlay_source": FUNDING_OVERLAY_SOURCE,
        "funding_overlay_summary": funding_overlay_summary,
        "symbol_range_quantiles": q_by_sym,
        "symbol_range_quantiles_meta": {
            "quantile_method": cpr["quantile_method"],
            "proxy_definition": cpr["proxy_definition"],
            "small_sample_caveat": cpr["proxy_definition"]["small_sample_caveat"],
            "time_of_day_stratification_status": "NOT_RUN (sample fragmentation across UTC hour buckets documented; formula/proxy limitation disclosed)",
        },
        "scenarios": scenarios_summary,
        "four_scenarios_complete": set(SCENARIO_KEYS_ORDER).issubset(scenarios_summary.keys()),
        "base_5_5_bps_reference": {
            "label": "ASSUMED_BASELINE_5_5_BPS (fee 5bps/side + slippage 5bps/side constant model, MODELLED_NOT_OBSERVED slippage)",
            "scenario_net_sum_ex_funding": scenarios_summary["base"]["scenario_net_ex_funding_sum"],
            "scenario_net_mean_ex_funding": scenarios_summary["base"]["scenario_net_ex_funding_mean"],
            "ledger_net_pnl_full_sum_reference": sum(float(p["c_json_net_pnl_full"]) for p in positions),
            "ledger_net_pnl_full_mean_reference": sum(float(p["c_json_net_pnl_full"]) for p in positions) / len(positions),
            "base_replay_net_identity_checked": True,
        },
        "itemized_cost_columns_documentation": cpr["itemized_formulas"],
        "modelled_not_observed_disclosure": (
            "所有 entry_slippage/exit_slippage/spread_cost/impact_cost 均为模型化常数或 1m 波幅代理，非真实订单簿滑点/买卖价差/冲击；"
            "actual_orderbook_observed=false, impact_status=slippage_status=MODELLED_NOT_OBSERVED；borrow_financing=None（NOT_APPLICABLE_OR_UNKNOWN），"
            "unfilled_opportunity / partial_fill_unfilled_cost=None（MODELLED_NOT_OBSERVED）。"
        ),
        "tradeability_demo": td_out,
        "tradeability_real_ledger_note": "真实账本 23 笔已成交持仓与模拟意图 UNTRADEABLE 过滤严格分开：UNTRADEABLE 是场景下不可成交假设的意图筛选，保留在意图命中率分母，不修改真实账本。",
        "cost_gate_negative_controls": nc_out,
        "cost_gate_negative_controls_pass": nc_out["cost_gate_negative_controls_pass"],
        "experiment_fingerprint": overall_fp,
        "experiment_fingerprint_sha256": overall_fp_sha,
        "funding_quantity_basis": "INITIAL_QUANTITY",
        "partial_fill_tp_consumed_model_assumption": (
            "部分成交情景下，某档 TP 触发并执行 close_part 后即把该档索引加入 tp_consumed；"
            "order_fill_ratio<1 造成的该档未成交剩余部分不在后续 bar 重试该档 TP（剩余数量继续由后续 SL/超时/最大持有管理，"
            "数量守恒 sum(fill_quantity)+remaining_quantity=initial_quantity）。公共 funding 名义按初始 quantity（INITIAL_QUANTITY）。"
        ),
        "csv_artifact": {
            "path": COST_CSV_REL,
            "row_count": len(csv_rows),
            "layout": "long format: 23 positions x 4 scenarios = 92 rows (每行含 itemized cost + scenario_net_ex_funding + mean_net + scenario_net_with_public_funding_overlay + ledger_anchor_cost_bridge_net)",
            "columns": COST_CSV_FIELDS,
            "null_encoding": "CSV 中空字符串 '' 代表 None/null（ledger_funding_pnl, borrow_financing, partial_fill_unfilled_cost, unfilled_opportunity）；ledger_funding_zero_fill_contribution 为整数计数贡献 0",
            "primary_net_column": "scenario_net_ex_funding (mean_net 同值别名) 对应 JSON scenarios[s].net_mean；funding_net 为公开叠加净现金流列（正收负付）",
            "column_algebra_identities": {
                "entry_cost_non_additive_subtotal": "entry_cost = entry_fee + entry_slippage（非加总小计：计算 trading_cost_total 时绝不能再把 entry_fee/entry_slippage 单独加一遍）",
                "trading_cost_total": "trading_cost_total = entry_cost + exit_fee + exit_slippage + spread_cost + impact_cost",
                "scenario_gross_pnl_and_stop_gap": "scenario_gross_pnl 为场景价格 p_scen（已含止损腿 gap_bps 价格不利调整）下的毛盈亏；stop_gap_price_loss_usdt = gross_pnl(无跳空价 p0) - gross_pnl(场景价 p_scen)（>=0 为价格不利损失，在 severe_stress 下为正）",
                "scenario_net_ex_funding": "scenario_net_ex_funding = scenario_gross_pnl - trading_cost_total（同时 mean_net == scenario_net_ex_funding）",
                "scenario_net_with_public_funding_overlay": "scenario_net_with_public_funding_overlay = scenario_net_ex_funding + funding_net",
                "ledger_anchor_cost_bridge_net": "ledger_anchor_cost_bridge_net = ledger_net_pnl_full - stop_gap_price_loss_usdt - (trading_cost_total - ledger_cost_ref)",
            },
        },
    }

    if write_outputs:
        jp = Path(out_json_path) if out_json_path is not None else root / COST_JSON_REL
        cp = Path(out_csv_path) if out_csv_path is not None else root / COST_CSV_REL
        cp.parent.mkdir(parents=True, exist_ok=True)
        with open(cp, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=COST_CSV_FIELDS, lineterminator="\n", extrasaction="ignore")
            writer.writeheader()
            for r in csv_rows:
                writer.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in COST_CSV_FIELDS})
        rb = verify_cost_csv_readback(cp, scenarios_summary)
        report["csv_readback_verification"] = rb
        report["csv_readback_consistent"] = rb["csv_readback_consistent"]
        report["csv_artifact"]["csv_file_sha256"] = sha256_file(cp)
        if not rb["csv_readback_consistent"]:
            report["status"] = "FAIL"
        write_json_lf(jp, report)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Offline cost & funding scenarios on frozen caches")
    p.add_argument("--root", default=str(ROOT))
    p.add_argument("--prereg", default=None)
    args = p.parse_args(argv)
    rep = run_cost_funding_scenarios(args.root, prereg_path=args.prereg, write_outputs=True)
    print(json.dumps({
        "status": rep["status"],
        "missing_funding_zero_fill_n": rep["missing_funding_zero_fill_n"],
        "ledger_funding_status": rep["ledger_funding_status"],
        "scenarios_net_mean": {k: round(v["net_mean"], 6) for k, v in rep["scenarios"].items()},
        "funding_net_sum_usdt": rep["funding_overlay_summary"]["funding_net_cashflow_sum_usdt"],
        "funding_overlap_events": rep["funding_overlay_summary"]["total_settlement_overlap_events"],
        "cost_gate_negative_controls_pass": rep["cost_gate_negative_controls_pass"],
        "csv_readback_consistent": rep["csv_readback_consistent"],
        "tradeability_intention_denominator_n": rep["tradeability_demo"]["intention_denominator_n"],
        "tradeability_untradeable_n": rep["tradeability_demo"]["untradeable_n"],
    }, ensure_ascii=False, indent=2))
    return 0 if rep["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
