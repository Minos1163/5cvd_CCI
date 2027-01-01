"""Task 3 共享纯工具：canonical JSON sha256、一次性预注册锁与防篡改校验、线性分位数。

仅使用 Python 标准库；无任何网络或生产参数副作用。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[3]
PREREG_REL = "research/strategy_brainstorm_20270101/cost_scenarios_prereg.json"
PREREG_VERSION = "task3-fill-cost-tree-prereg-v1"
UTC = dt.timezone.utc

SELF_HASH_EXCLUDED_KEYS = ("prereg_sha256", "locked_at_unix")


class CostPreregMismatchError(ValueError):
    """预注册 hash 或锁定时序校验失败（硬失败，不静默继续）。"""


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def canonical_sha256(obj: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(obj)).hexdigest()


def sha256_file(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def now_utc_iso() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_utc_iso(text: str) -> dt.datetime:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty ISO timestamp")
    t = text.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    d = dt.datetime.fromisoformat(t)
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return d.astimezone(UTC)


def write_json_lf(path, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def write_compact_json_lf(path, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(
            json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        )


def prereg_payload_for_hash(prereg: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in prereg.items() if k not in SELF_HASH_EXCLUDED_KEYS}


def compute_prereg_sha256(prereg: Mapping[str, Any]) -> str:
    return canonical_sha256(prereg_payload_for_hash(prereg))


def finalize_prereg(payload: Mapping[str, Any], locked_at_utc: str) -> dict[str, Any]:
    parse_utc_iso(locked_at_utc)
    obj = dict(payload)
    obj.setdefault("prereg_version", PREREG_VERSION)
    obj["locked_at_utc"] = locked_at_utc
    obj["prereg_sha256"] = compute_prereg_sha256(obj)
    return obj


def verify_prereg_dict(prereg: Mapping[str, Any]) -> None:
    if not isinstance(prereg, Mapping):
        raise CostPreregMismatchError("PREREG_HASH_MISMATCH: prereg is not a mapping")
    expected = prereg.get("prereg_sha256")
    if not isinstance(expected, str) or not expected:
        raise CostPreregMismatchError("PREREG_HASH_MISMATCH: missing prereg_sha256")
    actual = compute_prereg_sha256(prereg)
    if actual != expected:
        raise CostPreregMismatchError(
            f"PREREG_HASH_MISMATCH: expected {expected}, computed {actual}"
        )
    if not prereg.get("locked_at_utc"):
        raise CostPreregMismatchError("PREREG_LOCK_TIME_MISSING: locked_at_utc required")


def write_prereg_once(path, prereg: dict[str, Any]) -> bool:
    """一次性原子写入预注册锁文件（排他模式 ``"x"``，消除先查后写 TOCTOU 竞态）。

    若文件已由其他写者创建：内容与 canonical 语义完全一致则幂等返回 False（不覆盖、不改字节），
    否则抛 ``FileExistsError``。首次写入字节格式与 ``write_json_lf`` 完全一致（UTF-8、indent=2、LF 换行）。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        fh = open(p, "x", encoding="utf-8", newline="\n")
    except FileExistsError:
        existing_raw = p.read_bytes()
        existing = json.loads(existing_raw.decode("utf-8"))
        if (
            isinstance(existing, dict)
            and existing.get("prereg_sha256") == prereg.get("prereg_sha256")
            and canonical_json_bytes(existing) == canonical_json_bytes(prereg)
        ):
            return False
        raise FileExistsError(f"PREREG_IMMUTABLE_LOCK_REFUSE_OVERWRITE: {p}") from None
    # 排他创建成功后：先验证再写；任何失败关闭并清理本次新建文件，不残留半成品
    try:
        verify_prereg_dict(prereg)
        text = json.dumps(prereg, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        fh.write(text)
        fh.close()
    except BaseException:
        try:
            fh.close()
        finally:
            p.unlink(missing_ok=True)
        raise
    return True


def load_and_verify_prereg(
    path,
    *,
    computed_at_utc: str | None = None,
    require_before_compute: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    raw = p.read_bytes()
    prereg = json.loads(raw.decode("utf-8"))
    verify_prereg_dict(prereg)
    comp_ts = computed_at_utc or now_utc_iso()
    lock_dt = parse_utc_iso(prereg["locked_at_utc"])
    comp_dt = parse_utc_iso(comp_ts)
    before = lock_dt < comp_dt
    if require_before_compute and not before:
        raise CostPreregMismatchError(
            f"PREREG_LOCK_TIME_NOT_BEFORE_COMPUTE: locked_at_utc={prereg['locked_at_utc']} "
            f">= computed_at_utc={comp_ts}"
        )
    rel = str(p)
    try:
        rel = p.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        rel = str(p)
    info = {
        "prereg_path": rel,
        "prereg_sha256": prereg["prereg_sha256"],
        "prereg_file_sha256": hashlib.sha256(raw).hexdigest(),
        "prereg_version": prereg.get("prereg_version"),
        "prereg_locked_at_utc": prereg["locked_at_utc"],
        "computed_at_utc": comp_ts,
        "prereg_locked_before_compute": bool(before),
    }
    return prereg, info


def quantile_linear(values: Sequence[float], q: float) -> float | None:
    """线性插值分位数（``pos = q*(n-1)``，与 ``ab_pairing._quantile`` 完全一致）。"""
    xs = sorted(float(v) for v in values)
    if not xs:
        return None
    if not (0.0 <= float(q) <= 1.0):
        raise ValueError(f"q out of [0,1]: {q}")
    if len(xs) == 1:
        return xs[0]
    pos = float(q) * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(xs) - 1)
    return float(xs[lo] + (xs[hi] - xs[lo]) * (pos - lo))


def build_task3_prereg_payload() -> dict[str, Any]:
    """Task 3 预注册载荷（不含 locked_at_utc/prereg_sha256，由 finalize_prereg 一次性封存）。

    所有参数在任何 fill_model_stress / cost_funding_scenarios 批量实算之前固定；
    其中 mde_min_blocks 等模拟默认值引用 v2 锁定值（1.4048 / 10），不修改 v2 预注册。
    """
    labels = [
        "NO_GO_DATA",
        "NO_GO_GOVERNANCE",
        "FALSIFIED_OR_NEGATIVE_EXPECTANCY",
        "UNDERPOWERED",
        "NOT_ESTABLISHED",
        "NO_EDGE_OR_COST_BOUND",
        "NO_GO_RISK",
        "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY",
    ]
    return {
        "prereg_version": PREREG_VERSION,
        "task_scope": "Task 3: §5.5/S26-02 成交与止损双序压力 + §5.7/A5 成本 funding 四场景 + S26-11/§11.3 readout 决策树",
        "governance_boundary": {
            "no_live": True,
            "no_exchange_mutation": True,
            "oos_parameter_freeze": True,
            "no_vps_restart": True,
            "formal_h1_h4_h5_status": "NOT_RUN",
            "strategy_verdict": "NO_GO",
            "live_permission": "NO_GO",
        },
        "fill_stress": {
            "main_variant_names": [
                "paper_stop_exact_legacy_order",
                "stop_first",
                "tp_first",
                "dual_order_mean",
                "stop_first_gap_exact_stop",
                "stop_first_open_plus_slippage_10bps",
                "stop_first_open_plus_slippage_25bps",
                "public_1m_path_constrained",
                "public_1m_path_tp_first",
            ],
            "state_machine_rule": {
                "max_top_level_transitions_per_bar": 1,
                "top_level_states": ["OPEN", "REDUCED", "CLOSED"],
                "top_level_state_definition": (
                    "bar-start vs bar-end net position state: OPEN iff rem_frac==1 and no TP consumed, "
                    "CLOSED iff rem_frac<=0, else REDUCED. Emit one state_transition record per bar iff "
                    "start_state != end_state. Individual TP/SL legs inside the bar remain explicit in "
                    "execution_events with same_bar_multi_leg_fill flags; ambiguous double-trigger is never hidden."
                ),
                "tp_per_15m_bar_limit": 1,
                "tp_per_1m_bar_limit": 1,
                "post_tp_be_rule": (
                    "EXIT_PROFILES['legacy'] apply_be_or_trail after TP1(index=0) when rem_frac>0; "
                    "be_buffer=0.001 -> BE = entry*(1+buf) LONG / entry*(1-buf) SHORT; stop moves favorable only; "
                    "stop_provenance=POST_TP_BE"
                ),
                "sl_recheck_same_15m_bar_after_tp_by_order_mode": {
                    "legacy_stop_first": False,
                    "stop_first": False,
                    "tp_first": True,
                },
                "tp_first_definition": (
                    "TP leg first (at most 1 TP/15m bar), apply post-TP BE, then if still open check SL once — "
                    "equivalent to exit_sim tp_first_and_open_gap_stress (exit_sim.py:224-247); SL fill uses "
                    "open_if_gapped_else_stop. Counts as one bar-level top-level transition (start->end), "
                    "with explicit same_bar_tp_and_sl flag when TP and SL legs both execute in one bar."
                ),
                "order_submit_time_assumption": (
                    "order_submit_time = trigger bar ts (immediate stop-market trigger assumption); "
                    "15m replay uses 15m bar open ts as proxy (order_submit_time_resolution=BAR_OPEN_TS_PROXY_"
                    "INTRABAR_SECOND_UNOBSERVED); 1m walk uses touching 1m bar open ts."
                ),
                "decision_vs_submit_vs_fill_vs_mark_fields": {
                    "decision_price": "trigger level (stop_price / tp_price) for stop/TP legs, bar close for timeout/max_hold",
                    "order_submit_price_and_submit_price": "order submit reference = stop_price for stop orders, tp_price for TP limit-like model legs, close for bar-close exits",
                    "fill_price_and_fill_vwap": "executed model fill price (stop hypothesis adjusted or TP price or bar close); 1 fill per leg so fill_vwap == fill_price",
                    "mark_price": "bar close of replay bar (15m close or 1m close on 1m walk), labeled mark_price_proxy=BAR_CLOSE — never conflated with fill_price",
                },
                "default_order_fill_ratio": 1.0,
                "horizon_rule": (
                    "15m bars with timestamp > entry_time (strictly after entry bar open ts, matching C-JSON fut_bars_by_pid); "
                    "admin_followup_bars=32 primary endpoint admin_net_full plus natural closed-legs net_full_all_legs; "
                    "legacy max_hold_bars=32, cost_timeout_bars=8 (only when no TP consumed, cost_breakeven_buffer_mult=0.5)."
                ),
                "sim_parity_cost_model": {
                    "fee_bps": 5.0,
                    "slippage_cost_bps": 5.0,
                    "label": "sim_net_after_fee_model (constant assumption; MODELLED_NOT_OBSERVED slippage)",
                    "entry_cost_allocation": "entry_cost_total = entry_notional*(fee_bps+slippage_cost_bps)/1e4; per-leg deduction = entry_cost_total*leg_fraction",
                },
                "bars_source": (
                    "15m bars aggregated from frozen public 1m bars (complete 15 contiguous 1m bars per 900s bucket); "
                    "independently cross-checked vs local logs decisions.jsonl 15m OHLC and C-JSON baseline_sum"
                ),
            },
            "open_gap_fill_hypotheses": {
                "exact_stop": {"aliases": ["stop", "exact_stop"], "formula": "fill_price = stop_price (paper/simulator convention, NOT live slippage proof)"},
                "open_if_gapped_else_stop": {
                    "aliases": ["open", "open_if_gapped_else_stop"],
                    "formula": "LONG: min(open, stop_price); SHORT: max(open, stop_price) (equals open iff open already gapped past stop, else stop_price)",
                },
                "open_plus_extra_slippage_band": {
                    "aliases": ["open_plus_extra_slippage_band", "open_extra_slippage_band"],
                    "formula": (
                        "reference = min(open, stop_price) LONG / max(open, stop_price) SHORT; "
                        "fill_price = reference*(1 - band_bps/1e4) LONG / reference*(1 + band_bps/1e4) SHORT "
                        "(strictly adverse direction on stop sell for LONG and stop buy cover for SHORT)"
                    ),
                },
                "open_gap_slippage_bands_bps": [10.0, 25.0],
            },
            "one_m_path_rule": {
                "order_sub_variants": ["stop_first", "tp_first"],
                "primary_variant": "public_1m_path_constrained",
                "primary_net_definition": "net of 1m stop_first sub-path (PRE_REGISTERED_PRIMARY_1M_ORDER_STOP_FIRST), with net_bracket_min/net_bracket_max always reported alongside",
                "bracket_definition": "net_bracket_min = min(net_1m_stop_first, net_1m_tp_first), net_bracket_max = max(...); never claims a unique true path when ambiguity=True",
                "ambiguity_rule": (
                    "ambiguity=True if any walked 1m bar touches BOTH active SL and any TP-eligible level in the same 1m bar "
                    "(OHLC within 1m still cannot resolve order), OR if a missing-1m fallback 15m bar touches both TP and SL."
                ),
                "missing_1m_fallback_rule": (
                    "if any of the 15 expected contiguous 1m bars [b15_ts + 60*k, k=0..14] is absent from frozen cache, "
                    "do NOT fabricate: set intrabar_path_source='15M_ONLY_1M_GAP' for that 15m bar and replay that 15m bar by "
                    "OHLC order rule (intrabar_order stop/tp); else intrabar_path_source='PUBLIC_1M_PATH'. fabricated_1m_bar_count=0."
                ),
                "timeout_max_hold_rule": "evaluated at 15m bar boundary after walking that 15m bar's 1m bars if position still open (close = 15m bar close, matching legacy hold_bars semantics).",
            },
            "stop_width_stress": {
                "multipliers": [0.75, 1.0, 1.25],
                "min_stop_pct": 0.005,
                "max_stop_pct": 0.04,
                "clamp_source": "logs/2026-12/2026-12-26/run_manifest-20261226T075216Z-b637ffb2.json resolved_config min_stop_pct/max_stop_pct; formula max(min_stop, min(max_stop, sp0*mult)) per weekly_counterfactual_20270101.py:787-789",
                "source_script_anchor": "scripts/analysis/weekly_counterfactual_20270101.py:781-838 (run_exit_pairing) and :997-1006 (0.75/1.25 scenarios)",
                "sizing_modes": {
                    "fixed_quantity": "q_arm = q0 (control also q0 when mult=1.0)",
                    "fixed_1R_risk_scaled_qty": "q_arm = q0 * (sp0 / sp_arm); control mult=1.0 -> sp_b=clamp(sp0, min, max) and qb = q0*(sp0/sp_b) (equals q0 for all sp0 in [min,max])",
                },
                "fill_stress_modes": {
                    "exact_stop": {"order_mode": "legacy_stop_first", "stop_gap_hypothesis": "exact_stop", "extra_slippage_bps": 0.0},
                    "stop_first_open_gap": {"order_mode": "stop_first", "stop_gap_hypothesis": "open_if_gapped_else_stop", "extra_slippage_bps": 0.0},
                    "stop_first_gap_slip_10bps": {"order_mode": "stop_first", "stop_gap_hypothesis": "open_plus_extra_slippage_band", "extra_slippage_bps": 10.0},
                    "stop_first_gap_slip_25bps": {"order_mode": "stop_first", "stop_gap_hypothesis": "open_plus_extra_slippage_band", "extra_slippage_bps": 25.0},
                },
                "primary_second_fill_gap_comparison": "exact_stop vs stop_first_open_gap vs stop_first_gap_slip_10bps vs stop_first_gap_slip_25bps",
                "pairing_rule": (
                    "match candidate and control (mult=1.0, same sizing convention and fill_stress_mode) strictly by position_id; "
                    "require paired n==23, unmatched==0, identical position_id sets and identical (symbol, entry_time, side)."
                ),
            },
            "h4_method_beifa_candidate": {
                "candidate_profile": "early_be_1r",
                "control_profile": "legacy",
                "label": "DESCRIPTIVE_METHOD_ONLY_NOT_CONFIRMATORY_H4_VERDICT",
                "formal_h4_status": "NOT_RUN",
                "rule": "same fixed entry and bars; candidate uses EXIT_PROFILES['early_be_1r'] (early_breakeven_enabled=True, trigger_r=1.0), compared under paper_stop_exact_legacy_order / stop_first / tp_first and dual-order direction.",
            },
            "metrics_definitions": {
                "quantile_method": "linear interpolation at pos=q*(n-1) (same as scripts/analysis/opt20261226/ab_pairing.py:55-63 _quantile)",
                "left_tail_5pct": "quantile_linear(variant net values, 0.05)",
                "left_tail_5pct_diff": "quantile_linear(variant_net - baseline_net paired differences, 0.05) (C-JSON definition); left_tail_5pct_level_diff separately reported",
                "sim_net_label": "sim_net_after_fee_model (admin_net_full primary net column named net in CSV); ledger net_pnl_full kept separate as ledger_baseline",
                "mfe_mae": "mfe_usdt = signed favorable excursion from entry over visited bars * initial qty (>=0); mae_usdt = signed adverse excursion from entry * initial qty (<=0); mfe_r/mae_r in initial risk units also reported",
                "fill_failure_rate": "unfilled_intent_count / intended_exit_order_count (unfilled/partial order intent = final event fill_quantity < requested_quantity - 1e-12); stop_trigger_count and fill_event_count reported separately",
                "trigger_count": "trigger_count = stop_trigger_count (number of stop exit execution events); dual_touch_15m_bar_count reported separately",
            },
            "sensitivity_sign_flip_rule": {
                "reasonable_orders": ["paper_stop_exact_legacy_order", "stop_first", "tp_first"],
                "candidate_control_rule": (
                    "for candidate-minus-control paired net differences d_o per reasonable order: if max(d_o) > 0 and min(d_o) < 0 "
                    "(strict sign change across reasonable orders), or specifically stop_first vs tp_first mean paired diffs "
                    "have strict opposite signs (product < 0), then sign_flip_observed=True and conclusion_robustness="
                    "fill_sensitivity_verdict='NOT_ESTABLISHED'; zero diff is not a flip (recorded with reason code). Never cherry-pick."
                ),
                "tight_stop_second_gap_sign_rule": "if paired_net_mean_diff for 0.75x fixed_quantity across exact_stop vs open_gap/gap_slip stress modes changes strict nonzero sign -> tight_stop_sign_flips_between_exact_and_gap_fill_stress=True and tight_stop_conclusion_robustness='NOT_ESTABLISHED'.",
            },
        },
        "cost_scenarios": {
            "FUNDING_RATE_VERSION": "NOT_RECORDED_V1",
            "ledger_funding_version": "NOT_RECORDED_V1",
            "ledger_funding_status": "UNKNOWN",
            "ledger_funding_pnl": None,
            "actual_fee_tier_status": "UNKNOWN",
            "fee_tier": "UNKNOWN",
            "fee_tier_note": "no real account fee tier record exists in ledger beyond constant_assumption fee_bps=5/slippage_bps=5; base explicitly labeled ASSUMED_BASELINE_5_5_BPS, never claimed VIP tier",
            "funding_overlay": {
                "source_label": "BINANCE_PUBLIC_HISTORICAL_FUNDING_SUPPLEMENT",
                "settlement_inclusion_rule": "entry_time_s < funding_time_s <= exit_time_s (strictly after entry second, inclusive of exit second)",
                "exit_time_s_definition": "final simulated legacy exit leg bar timestamp (same kline timestamp convention as exit_sim/paper_trading close event)",
                "cashflow_formula": "funding_cashflow_to_position = -sign * qty * price_ref * funding_rate with sign=+1 LONG, -1 SHORT (positive rate costs LONG, pays SHORT)",
                "price_ref_rule": "mark_price_if_present when non-null else position entry_price (fallback reason code FUNDING_MARK_PRICE_MISSING_USE_ENTRY_PRICE recorded per settlement)",
                "qty_basis": "INITIAL_QUANTITY_HELD_ASSUMPTION (fixed-entry initial quantity held across overlapping settlements; disclosed approximation 【推论】)",
                "funding_net_sign": "funding_net = sum(cashflow) = funding_received - funding_paid (signed cashflow to position: + receive / - pay); funding_paid and funding_received are non-negative magnitudes",
                "zero_overlap_semantics": "funding_settlement_overlap_n == 0 is a real count of zero overlapping settlements, NOT missing ledger funding; ledger_funding_status stays UNKNOWN regardless of overlay",
                "scenario_net_columns": "scenario_net_ex_funding excludes funding (comparable to ledger net_pnl_full ex-funding); scenario_net_with_public_funding_overlay = scenario_net_ex_funding + funding_net (supplementary overlay net, separately labeled)",
            },
            "itemized_formulas": {
                "entry_notional": "entry_price * initial_quantity",
                "entry_fee": "entry_notional * fee_bps_per_side / 1e4",
                "entry_slippage": "entry_notional * slippage_bps_side / 1e4",
                "entry_cost": "entry_fee + entry_slippage (total modeled entry cost; matches ledger entry_cost definition)",
                "exit_fee": "sum over exit legs of abs(q_leg * p_leg_scen) * fee_bps_per_side / 1e4",
                "exit_slippage": "sum over exit legs of abs(q_leg * p_leg_scen) * slippage_bps_side / 1e4",
                "spread_cost": "sum over entry+exit legs of abs(q * p) * spread_bps_per_side / 1e4 (0.0 in base/P75/P90 because spread proxy is carried inside slippage_bps_side — MODELLED_NOT_OBSERVED, not observed zero spread; 5.0 bps explicit stress spread in severe_stress)",
                "impact_cost": "sum over entry+exit legs of abs(q * p) * impact_bps_per_side / 1e4 (always impact_status=MODELLED_NOT_OBSERVED)",
                "trading_cost_total": "entry_cost + exit_fee + exit_slippage + spread_cost + impact_cost",
                "scenario_gross_pnl": "sum over legs of side_gross(entry_price, p_leg_scen, q_leg) where p_leg_scen includes stop_gap_extra_slippage_bps price adjustment on stop legs (0 for base/P75/P90)",
                "scenario_net_ex_funding": "scenario_gross_pnl - trading_cost_total",
                "borrow_financing": "None (null) with borrow_financing_status='NOT_APPLICABLE_OR_UNKNOWN' — USDT perpetual has no margin borrow leg observed and no account statement available",
                "partial_fill_unfilled_cost": "None (null) with status MODELLED_NOT_OBSERVED (column + unfilled_order_intent_count + reason code; never claimed observed)",
                "unfilled_opportunity": "None (null) with unfilled_opportunity_cost_status='MODELLED_NOT_OBSERVED' and reason code",
            },
            "quantile_method": "linear interpolation pos=q*(n-1)",
            "proxy_definition": {
                "observable": "frozen 1m bar range bps = (h - l) / o * 10000 over all frozen 1m bars of that symbol in klines cache",
                "half_range_factor": 0.5,
                "slippage_bps_side_formula": "slippage_bps_side(symbol) = slippage_multiplier * 0.5 * quantile_linear(symbol_1m_range_bps, q)",
                "proxy_nature": "bar range is a volatility/liquidity proxy, NOT observed bid-ask spread or order-book slippage — all derived components tagged MODELLED_NOT_OBSERVED",
                "min_bars_for_symbol_quantile": 30,
                "fallback_rule": "if symbol sample_n < min_bars -> use pooled half-range quantile across all symbols' bars with reason_code=INSUFFICIENT_SYMBOL_1M_BARS_FALLBACK_TO_POOLED (never silent)",
                "small_sample_caveat": "single-window W_all symbol set (8 symbols) over ~4-6 days per symbol; per-symbol quantiles reduce cross-sectional flat-bps bias but do not eliminate regime/time-of-day dependence; time-of-day stratification NOT separately applied due to per-hour-bucket sample fragmentation (recorded as caveat, not claimed done)",
            },
            "scenarios": {
                "base": {
                    "fee_bps_per_side": 5.0,
                    "slippage_mode": "fixed",
                    "slippage_bps_per_side": 5.0,
                    "spread_bps_per_side": 0.0,
                    "impact_bps_per_side": 0.0,
                    "stop_gap_extra_slippage_bps": 0.0,
                    "fee_assumption_label": "ASSUMED_BASELINE_5_5_BPS",
                    "description": "legacy 5+5 bps fee+slippage per side constant modeling assumption (ledger fee_bps=5, slippage_bps=5); preserved as reference scenario for cross-period comparability",
                },
                "P75": {
                    "fee_bps_per_side": 5.0,
                    "slippage_mode": "per_symbol_1m_half_range_quantile",
                    "quantile": 0.75,
                    "slippage_multiplier": 1.0,
                    "spread_bps_per_side": 0.0,
                    "impact_bps_per_side": 0.0,
                    "stop_gap_extra_slippage_bps": 0.0,
                    "fee_assumption_label": "ASSUMED_BASELINE_FEE_BPS_HELD_AT_5",
                },
                "P90": {
                    "fee_bps_per_side": 5.0,
                    "slippage_mode": "per_symbol_1m_half_range_quantile",
                    "quantile": 0.90,
                    "slippage_multiplier": 1.0,
                    "spread_bps_per_side": 0.0,
                    "impact_bps_per_side": 0.0,
                    "stop_gap_extra_slippage_bps": 0.0,
                    "fee_assumption_label": "ASSUMED_BASELINE_FEE_BPS_HELD_AT_5",
                },
                "severe_stress": {
                    "fee_bps_per_side": 5.0,
                    "slippage_mode": "per_symbol_1m_half_range_quantile",
                    "quantile": 0.90,
                    "slippage_multiplier": 2.0,
                    "spread_bps_per_side": 5.0,
                    "impact_bps_per_side": 5.0,
                    "stop_gap_extra_slippage_bps": 25.0,
                    "stop_gap_price_rule": "for stop exit legs (reason INITIAL_STOP_HIT or BREAKEVEN_STOP_HIT) multiply p_leg by (1 - stop_gap_extra_slippage_bps/1e4) LONG / (1 + ...) SHORT BEFORE computing gross and exit notional cost; non-stop legs (TP/timeout/max_hold) unadjusted in price (their notional slippage/spread/impact charged via itemized columns)",
                    "fee_assumption_label": "ASSUMED_BASELINE_FEE_BPS_HELD_AT_5",
                    "correspondence": "task book §5.7 fourth scenario = gap/stress (severe_stress)",
                },
            },
            "stop_price_adjusted_leg_rule_note": "for all scenarios stop_gap_extra_slippage_bps is applied on stop legs (0 in base/P75/P90); slippage_bps_side also charges exit_slippage on notional so severe_stress deliberately layers gap price impact plus per-notional slippage stress — explicit double-layer stress disclosed in scenario description.",
            "cost_gate_negative_controls": {
                "rule_reference": "scripts/analysis/cost_headroom.py classify_cost_headroom + src/observability/cost_rules.py COST_PASS_RULE_TEXT (cost-sign-rule-v2-20261226)",
                "baseline_input": {
                    "expectancy_point": 5.0, "ci_low": 3.0, "ci_high": 7.0, "cost_per_trade": 3.0,
                    "n_positions": 50, "n_blocks": 20, "min_headroom": 1.0, "min_blocks": 10,
                    "mde": 1.0, "target_effect": 1.4048,
                    "funding_required": True, "funding_status": "MEASURED_OK",
                },
                "controls": {
                    "cost_double": "same baseline except cost_per_trade = baseline cost_per_trade * 2 (=6.0 -> headroom 5/6=0.8333 < 1); subcase cost_inject_large_spread cost_per_trade + 5.0",
                    "mean_negative": "same baseline except expectancy_point = -1.0 (ci_high stays 7.0 -> NO_EDGE_OR_COST_BOUND); subcase ci_high=-0.5 -> NEGATIVE_EXPECTANCY",
                    "cost_missing": "same baseline except cost_per_trade = None -> UNKNOWN / COST_INPUT_MISSING",
                    "funding_missing": "same baseline with funding_required=True and funding_status in (None, 'UNKNOWN', 'NOT_RECORDED_V1') — all must be non-PASS; real ledger funding status is 'UNKNOWN' (in FUNDING_MISSING_STATUSES, not in FUNDING_PASS_STATUSES)",
                    "ci_crosses_zero": "same baseline except ci_low=-1.0 (CI_CROSSES_ZERO); subcase ci_low=0.0 (CI_LOWER_NOT_POSITIVE) — both non-PASS",
                },
                "portfolio_scenario_stress": {
                    "gross_expectancy_usdt": 4.0,
                    "gross_ci_low_usdt": 2.0,
                    "gross_ci_high_usdt": 6.0,
                    "total_net_drag_definition": "total_net_drag_s = mean(trading_cost_total_s) + mean(stop_gap_price_loss_vs_unadjusted_s) over the 23 W_all positions",
                    "inputs_formula": "expectancy_point = gross_expectancy_usdt - total_net_drag_s; ci_low = gross_ci_low_usdt - total_net_drag_s; ci_high = gross_ci_high_usdt - total_net_drag_s; cost_per_trade = total_net_drag_s; n_positions=23, n_blocks=10, min_blocks=10, mde=1.0, target_effect=1.4048, funding_required=False",
                    "must_degrade_from_pass_scenarios": ["P90", "severe_stress"],
                },
            },
            "tradeability_demo_parameters": {
                "min_entry_1m_quote_volume_usdt": 5000.0,
                "max_entry_1m_range_bps_for_tradable": 15.0,
                "entry_bar_rule": "PIT previous closed 1m bar at t = floor_min(entry_time) - 60 (strictly closed before entry_time)",
                "range_bps_formula": "(h - l) / o * 10000 of that closed 1m bar",
                "quote_volume_formula": "v * c of that closed 1m bar (approx USDT quote turnover proxy, not orderbook depth)",
                "unfilled_rule": "apply_tradeability_filter(intents, scenario) requires scenario keys min_entry_1m_quote_volume_usdt and max_entry_1m_range_bps_for_tradable; UNTRADEABLE intents kept in intention_denominator_n with reason_code (ENTRY_1M_RANGE_ABOVE_SCENARIO_MAX and/or ENTRY_1M_QUOTE_VOLUME_BELOW_SCENARIO_MIN); unfilled realized cashflow = 0.0 labeled UNFILLED_NO_POSITION_OPENED_ZERO_CASHFLOW; unfilled_opportunity cost reported MODELLED_NOT_OBSERVED/None separately",
                "hit_rate_rule": "hit_rate_intention_denominator = winning filled intents / intention_denominator_n (UNTRADEABLE stay in denominator); fill_rate = filled_n / intention_denominator_n",
            },
            "experiment_fingerprint_versions": {
                "cost_model_version": "task3-cost-funding-model-v1",
                "backtest_simulator_version": "exit_sim-legacy-parity-20270101 + fill_model_stress-replay-v1",
                "strategy_version_source": "run_manifest config_sha256 + CANONICAL_EXIT_SPEC legacy tp_levels/tp_fractions/max_hold_bars",
                "data_version_rule": "sha256 of canonical (klines payload_sha256, funding payload_sha256, prereg_sha256)",
            },
        },
        "readout_decision_tree": {
            "label_closed_set": labels,
            "rule_precedence_order": [
                "1_NO_GO_DATA",
                "2_NO_GO_GOVERNANCE",
                "3_FALSIFIED_OR_NEGATIVE_EXPECTANCY",
                "4A_UNDERPOWERED_POWER_SAMPLE",
                "5_NO_EDGE_OR_COST_BOUND",
                "4B_6_NOT_ESTABLISHED_CI_LOWER_NOT_POSITIVE",
                "7_NO_GO_RISK",
                "8_ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY",
            ],
            "precedence_tie_break_explanation": (
                "Primary precedence follows §11.3 numeric order 1->8. Within rule 4/5/6 overlap: power/sample failure "
                "(rule 4 UNDERPOWERED) is checked first (numeric rule 4 before rule 5); next rule 5 specific economic "
                "condition gross_mean>0 and net_mean<=0 -> NO_EDGE_OR_COST_BOUND precedes generic rule 4 CI-crossing / "
                "rule 6 CI-lower-not-positive NOT_ESTABLISHED (tie-break documented to avoid labeling gross+/net<=0 as "
                "mere uncertainty); then ci_low<=0.0 -> NOT_ESTABLISHED; then rule 7 risk checks; then rule 8."
            ),
            "classifier_formulas": {
                "significantly_negative": "net_mean < 0 and ci_high <= 0.0 (consistent with production NEGATIVE_EXPECTANCY ci_high<=0 convention plus negative point mean)",
                "underpowered": "n_blocks < min_n_blocks_required or n_clusters < min_clusters_required or mde > mde_max",
                "no_edge_or_cost_bound": "gross_mean > 0 and net_mean <= 0",
                "not_established_ci": "ci_low <= 0.0 (covers CI crossing zero ci_low<0<ci_high and touching zero ci_low==0)",
                "risk_checks_input_map": {
                    "left_tail": "left_tail_ok",
                    "top5_concentration": "top5_concentration_ok",
                    "right_tail_retention": "right_tail_retention_ok",
                    "funding_gate": "funding_gate_ok",
                    "cost_stress": "cost_stress_ok",
                    "market_beta_constraint": "market_beta_constraint_ok",
                },
                "no_go_data_inputs": "data_credibility_ok is False or execution_model_ok is False",
                "no_go_governance_inputs": "prereg_complete is False or data_hash_matches is False or strategy_hash_matches is False",
            },
            "simulation_defaults": {
                "min_n_blocks_required": 10,
                "min_clusters_required": 10,
                "mde_max": 1.4048,
                "label": "POLICY_SIMULATION_DEFAULTS_FROM_V2_LOCKED_NOT_MODIFICATION",
                "source": "docs/plans/ai300_oos_prereg_v2.json h1_cost_gate.min_blocks=10, h1_cost_gate.mde_max=1.4048, window.hard_min_blocks=10",
                "live_permission": "NO_GO",
                "strategy_verdict": "NO_GO",
                "branch8_next_stage_permission": "PAPER_SHADOW_INDEPENDENT_APPROVAL_REQUIRED",
                "execution_scope": "SIMULATION_POLICY_ONLY_FORMAL_H1_H4_H5_NOT_RUN",
            },
            "forbidden_midterm_rule": {
                "forbidden_substrings_case_insensitive": ["midterm", "interim", "w_all", "score"],
                "explicit_forbidden_exact_keys": [
                    "w_all", "midterm_w_all", "interim_w_all", "score", "mid_score",
                    "midterm_score", "interim_score", "w_all_score", "midterm_w_all_score",
                    "w_all_mid", "w_all_mid_score",
                ],
                "error_code": "MIDTERM_READOUT_INPUT_FORBIDDEN",
                "unknown_keys_rejected": True,
                "unknown_key_error_code": "UNKNOWN_READOUT_INPUT_KEY",
                "non_finite_error_code": "NON_FINITE_OR_MISSING_TERMINAL_NUMERIC",
            },
            "continuation_actions_enum": [
                "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
                "CONTINUE_PRECOMMITTED_OOS_ONLY_WITH_NO_PARAM_CHANGE",
                "NO_EXTENSION_BY_DEFAULT",
                "APPLY_FOR_PAPER_SHADOW_INDEPENDENT_REVIEW_ONLY",
            ],
            "continuation_policy_mapping": {
                "NO_GO_DATA": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
                "NO_GO_GOVERNANCE": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
                "FALSIFIED_OR_NEGATIVE_EXPECTANCY": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
                "UNDERPOWERED": "CONTINUE_PRECOMMITTED_OOS_ONLY_WITH_NO_PARAM_CHANGE",
                "NOT_ESTABLISHED": "NO_EXTENSION_BY_DEFAULT",
                "NO_EDGE_OR_COST_BOUND": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
                "NO_GO_RISK": "STOP_ARM_OR_REDESIGN_AFTER_READOUT",
                "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY": "APPLY_FOR_PAPER_SHADOW_INDEPENDENT_REVIEW_ONLY",
            },
            "continuation_condition_text": {
                "UNDERPOWERED": "仅允许按既有已锁定 v2 OOS 预注册终点/窗口完成原已承诺观测且零参数改动（OOS_PARAMETER_FREEZE），禁止因功效不足临时延长窗口或改参数；到期仍功效不足则停臂（STOP_ARM）。英文: Continue only the already-committed v2 OOS window to its pre-registered endpoint with ZERO parameter changes and no ad-hoc horizon extension; if still underpowered at endpoint, stop arm.",
                "NOT_ESTABLISHED": "默认不延长窗口、不追加样本刷显著性；如需新假设必须重新预注册独立新周期（v3 prereg），不得在原 OOS 上改参续跑。英文: No extension or sample-peeking by default; any new hypothesis requires an independent newly pre-registered cycle.",
                "ELIGIBLE_FOR_PAPER_SHADOW_APPROVAL_ONLY": "全部主效应与风险条件通过时最多允许提交 paper/shadow 独立审批申请；live_permission 恒 NO_GO，绝不自动上线。英文: At most submit for independent paper/shadow approval; live_permission remains NO_GO.",
            },
            "replay_minimum_cases": 12,
        },
    }
