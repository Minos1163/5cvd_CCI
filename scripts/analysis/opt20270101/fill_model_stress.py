"""Task 3 §5.5 / S26-02：止损成交与 TP/SL 双序压力、跳空穿价、公开 1m 路径约束回放。

只读离线模块（Python 标准库 + 只读引用 ``exit_sim`` 常量/``simulate_exit`` 做基准 parity 校验）：
- 绝不修改 ``exit_sim.py``、``paper_trading.py`` 或任何生产参数；
- 绝不在计算或测试中访问网络；离线缓存缺失抛 ``FileNotFoundError``；
- 显式区分 trigger / decision / submit / fill / mark 价格与 trigger_time / order_submit_time / fill_time；
- 顶层层位状态机（OPEN / REDUCED / CLOSED）每根 bar 最多一次状态转移（按 bar 起止净状态记录一次），
  同 bar 内的多条 TP/SL 腿在 ``execution_events`` 中全部显式保留并打 ``same_bar_multi_leg_fill`` 标记；
- 精确 stop_price 成交是纸面账本/离线模拟器约定，不是实盘无滑点成交证明。
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import statistics as st
from pathlib import Path
import sys

_REPO_ROOT_BOOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT_BOOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT_BOOT))
from typing import Any, Mapping, Sequence

from scripts.analysis.opt20261226.exit_sim import EXIT_PROFILES, simulate_exit
from scripts.analysis.opt20270101.prereg_common import (
    PREREG_REL,
    ROOT,
    canonical_sha256,
    load_and_verify_prereg,
    now_utc_iso,
    quantile_linear,
    sha256_file,
    write_json_lf,
)

MODULE_VERSION = "fill-model-stress-v1"
KLINES_1M_REL = "research/strategy_brainstorm_20270101/market_cache/klines_1m_w_all_fill_stress_20270101.json"
FUNDING_REL = "research/strategy_brainstorm_20270101/market_cache/funding_history_w_all_20270101.json"
FILL_JSON_REL = "reports/research/20270101_fill_model_stress.json"
FILL_CSV_REL = "reports/research/20270101_fill_model_stress_variants.csv"
C_JSON_REL = "reports/analysis/weekly_20270101/counterfactual_20261226_20270101.json"
SEALED_BASE_SHA = "9814ae6f98b7397ffa23220470cb045bdf32fda0"

MAIN_VARIANT_NAMES = [
    "paper_stop_exact_legacy_order",
    "stop_first",
    "tp_first",
    "dual_order_mean",
    "stop_first_gap_exact_stop",
    "stop_first_open_plus_slippage_10bps",
    "stop_first_open_plus_slippage_25bps",
    "public_1m_path_constrained",
    "public_1m_path_tp_first",
]

_STOP_ALIASES = {
    "stop": "exact_stop",
    "exact_stop": "exact_stop",
}
_OPEN_ALIASES = {
    "open": "open_if_gapped_else_stop",
    "open_if_gapped_else_stop": "open_if_gapped_else_stop",
}
_BAND_ALIASES = {
    "open_plus_extra_slippage_band": "open_plus_extra_slippage_band",
    "open_extra_slippage_band": "open_plus_extra_slippage_band",
}


def stop_fill_price(
    side: str,
    bar_open: float,
    stop_price: float,
    hypothesis: str,
    extra_slippage_bps: float = 0.0,
) -> float:
    """止损成交价假设（纯函数）。详见 prereg ``open_gap_fill_hypotheses.formula``。

    - ``exact_stop``/``stop``: ``stop_price``；
    - ``open_if_gapped_else_stop``/``open``: LONG ``min(open, stop)`` / SHORT ``max(open, stop)``；
    - ``open_plus_extra_slippage_band``: 在上述更差参考价上再叠加不利方向滑点带 bps。
    """
    s = str(side).upper()
    if s not in ("LONG", "SHORT"):
        raise ValueError(f"invalid side {side!r}")
    o = float(bar_open)
    sp = float(stop_price)
    h = str(hypothesis)
    if h in _STOP_ALIASES:
        return sp
    if h in _OPEN_ALIASES:
        return min(o, sp) if s == "LONG" else max(o, sp)
    if h in _BAND_ALIASES:
        ref = min(o, sp) if s == "LONG" else max(o, sp)
        bps = float(extra_slippage_bps)
        return ref * (1.0 - bps / 10000.0) if s == "LONG" else ref * (1.0 + bps / 10000.0)
    raise ValueError(f"unknown stop gap hypothesis {hypothesis!r}")


def _gross(side: str, entry: float, exit_p: float, qty: float) -> float:
    return (entry - exit_p) * qty if side == "SHORT" else (exit_p - entry) * qty


def _be_price(entry: float, side: str, buf: float) -> float:
    return entry * (1.0 + buf) if side == "LONG" else entry * (1.0 - buf)


def _pos_state(rem_frac: float, tp_consumed: set[int]) -> str:
    if rem_frac <= 0:
        return "CLOSED"
    if rem_frac >= 1.0 - 1e-12 and not tp_consumed:
        return "OPEN"
    return "REDUCED"


def _touch_sl(side: str, high: float, low: float, stop_p: float) -> bool:
    return (low <= stop_p) if side == "LONG" else (high >= stop_p)


def _touch_tp(side: str, high: float, low: float, tp_p: float) -> bool:
    return (high >= tp_p) if side == "LONG" else (low <= tp_p)


def aggregate_1m_to_15m(bars_1m: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """由冻结 1m 聚合完整 15m bar（要求 15 根连续对齐 1m 才产出该 15m bar，不填补缺失分钟）。"""
    groups: dict[int, list[Mapping[str, Any]]] = collections.defaultdict(list)
    for b in bars_1m:
        groups[(int(b["t"]) // 900) * 900].append(b)
    out = []
    for ts in sorted(groups):
        g = sorted(groups[ts], key=lambda x: int(x["t"]))
        if len(g) == 15 and [int(x["t"]) for x in g] == [ts + 60 * i for i in range(15)]:
            out.append({
                "timestamp": ts,
                "open": float(g[0]["o"]),
                "high": max(float(x["h"]) for x in g),
                "low": min(float(x["l"]) for x in g),
                "close": float(g[-1]["c"]),
            })
    return out


def load_klines_1m_cache(root: Path | str = ROOT, offline: bool = True) -> dict[str, Any]:
    if not offline:
        raise ValueError("compute is offline-only (offline=False is never permitted here)")
    p = Path(root) / KLINES_1M_REL
    if not p.is_file():
        raise FileNotFoundError(str(p))
    kc = json.loads(p.read_text(encoding="utf-8"))
    if canonical_sha256(kc["bars_by_symbol"]) != kc.get("payload_sha256"):
        raise ValueError("klines 1m cache payload_sha256 mismatch (corrupted/tampered cache)")
    return kc


def load_funding_cache_summary(root: Path | str = ROOT) -> dict[str, Any]:
    p = Path(root) / FUNDING_REL
    if not p.is_file():
        raise FileNotFoundError(str(p))
    fc = json.loads(p.read_text(encoding="utf-8"))
    if canonical_sha256(fc["funding_by_symbol"]) != fc.get("payload_sha256"):
        raise ValueError("funding cache payload_sha256 mismatch")
    return {
        "path": FUNDING_REL,
        "file_sha256": sha256_file(p),
        "payload_sha256": fc["payload_sha256"],
        "fetched_at_utc": fc["fetched_at_utc"],
        "funding_row_count": fc["funding_row_count"],
        "source_endpoint": fc["source_endpoint"],
    }


def _require_finite_pos(name: str, value: Any) -> float:
    """非 bool、有限且严格 >0 的浮点数校验（NaN/inf/0/负值/bool 一律 ValueError）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{name} must be a finite non-bool number > 0, got {value!r}")
    v = float(value)
    if v <= 0.0:
        raise ValueError(f"{name} must be > 0, got {value!r}")
    return v


def _require_finite_number(name: str, value: Any, *, allow_zero: bool = True) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{name} must be finite non-bool number, got {value!r}")
    v = float(value)
    if not allow_zero and v == 0.0:
        raise ValueError(f"{name} must be nonzero, got {value!r}")
    return v


def _validate_side(side: Any) -> str:
    if not isinstance(side, str) or side.upper() not in ("LONG", "SHORT"):
        raise ValueError(f"side must be LONG or SHORT, got {side!r}")
    return side.upper()


def _validate_ohlc_15m(bar: Mapping[str, Any]) -> None:
    vals = []
    for k in ("open", "high", "low", "close"):
        vals.append(_require_finite_pos(f"bar.{k}", bar.get(k)))
    o, h, l, c = vals
    if l > h:
        raise ValueError(f"invalid 15m OHLC range l>h (o={o}, h={h}, l={l}, c={c})")


def _validate_ohlc_1m(bar: Mapping[str, Any]) -> None:
    vals = []
    for k in ("o", "h", "l", "c"):
        vals.append(_require_finite_pos(f"1m_bar.{k}", bar.get(k)))
    o, h, l, c = vals
    if l > h:
        raise ValueError(f"invalid 1m OHLC range l>h (o={o}, h={h}, l={l}, c={c})")


def replay_position(
    *,
    side: str,
    entry_price: float,
    quantity: float,
    stop_pct: float,
    bars: Sequence[Mapping[str, Any]],
    profile: str | Mapping[str, Any] = "legacy",
    order_mode: str = "legacy_stop_first",
    stop_gap_hypothesis: str | None = None,
    extra_slippage_bps: float = 0.0,
    fee_bps: float = 5.0,
    slippage_cost_bps: float = 5.0,
    admin_followup_bars: int | None = 32,
    order_fill_ratio: float = 1.0,
    entry_bar_ts: int | None = None,
) -> dict[str, Any]:
    """显式纯 Python 状态机回放（15m bar 序列，``timestamp`` 为 bar 开盘秒）。

    与 ``exit_sim.simulate_exit`` 逐行同构的出场/BE/成本超时/最大持有/费用分摊逻辑，
    增加显式事件字段、层位状态转移不变量与可配止损跳空成交假设、部分成交比例。
    """
    side = _validate_side(side)
    if order_mode not in ("legacy_stop_first", "stop_first", "tp_first"):
        raise ValueError(f"invalid order_mode {order_mode!r}")
    _require_finite_number("order_fill_ratio", order_fill_ratio)
    if float(order_fill_ratio) <= 0 or float(order_fill_ratio) > 1.0 + 1e-12:
        raise ValueError(f"order_fill_ratio must be in (0,1], got {order_fill_ratio}")
    _require_finite_number("extra_slippage_bps", extra_slippage_bps)
    _require_finite_number("fee_bps", fee_bps)
    _require_finite_number("slippage_cost_bps", slippage_cost_bps)
    if stop_gap_hypothesis is None:
        stop_gap_hypothesis = "exact_stop" if order_mode == "legacy_stop_first" else "open_if_gapped_else_stop"

    cfg = dict(EXIT_PROFILES[profile] if isinstance(profile, str) else profile)
    entry_price = _require_finite_pos("entry_price", entry_price)
    quantity = _require_finite_pos("quantity", quantity)
    stop_pct = _require_finite_pos("stop_pct", stop_pct)
    bars = list(bars)
    for _b in bars:
        _validate_ohlc_15m(_b)

    risk_dist = entry_price * float(stop_pct)
    stop_price = entry_price - risk_dist if side == "LONG" else entry_price + risk_dist
    initial_stop_price = stop_price
    tp_levels = tuple(cfg["tp_levels"])
    tp_fracs = tuple(cfg["tp_fractions"])
    tp_prices = [
        entry_price + risk_dist * lv if side == "LONG" else entry_price - risk_dist * lv
        for lv in tp_levels
    ]
    tp_consumed: set[int] = set()
    rem_frac = 1.0
    best_price = entry_price
    worst_price = entry_price
    mfe_r = 0.0
    hold_bars = 0
    legs: list[dict[str, Any]] = []
    closed = False
    exit_ts = None
    exit_reason = None
    early_be_triggers = 0
    stop_prov = "INITIAL"
    stop_trigger_count = 0
    dual_touch_bars = 0
    same_bar_tp_sl_bars = 0
    qty_closed_sum = 0.0
    unfilled_intent_count = 0
    state_transitions: list[dict[str, Any]] = []

    entry_cost_total = entry_price * quantity * (fee_bps + slippage_cost_bps) / 10000.0

    def close_part(ts: int, price: float, req_frac: float, reason: str, prov: str,
                   trigger_price: float, decision_price: float, submit_price: float,
                   mark_price: float) -> None:
        nonlocal rem_frac, closed, exit_ts, exit_reason, qty_closed_sum, unfilled_intent_count
        q_req = quantity * req_frac
        q = q_req * float(order_fill_ratio)
        # 防御浮点溢出：成交数量不超过剩余数量
        q = min(q, quantity * rem_frac) if req_frac > rem_frac else q
        frac = q / quantity
        gross = _gross(side, entry_price, price, q)
        exit_notional = abs(q * price)
        fee_s = exit_notional * fee_bps / 10000.0
        slip_s = exit_notional * slippage_cost_bps / 10000.0
        entry_share = entry_cost_total * frac
        nf = gross - fee_s - slip_s - entry_share
        rem_frac = round(max(0.0, rem_frac - frac), 10)
        qty_closed_sum += q
        rem_qty = max(0.0, quantity - qty_closed_sum)
        partial = bool(q < q_req - 1e-12)
        is_stop = reason in ("INITIAL_STOP_HIT", "BREAKEVEN_STOP_HIT")
        leg = {
            "ts": int(ts), "event": "PAPER_CLOSE" if rem_frac <= 0 else "PAPER_REDUCE",
            "reason": reason, "stop_provenance": prov, "price": float(price),
            "fraction": float(frac), "quantity": q, "gross": gross,
            "cost": entry_share + fee_s + slip_s, "net_pnl_full": nf,
            # 显式执行事件字段（§5.5 / §7.6）
            "trigger_time": int(ts),
            "trigger_price": float(trigger_price),
            "order_submit_time": int(ts),
            "order_submit_price": float(submit_price),
            "submit_price": float(submit_price),
            "decision_price": float(decision_price),
            "mark_price": float(mark_price),
            "mark_price_proxy": "BAR_CLOSE",
            "order_submit_time_resolution": "TRIGGER_BAR_TS_PROXY_INTRABAR_SECOND_UNOBSERVED",
            "fill_time": int(ts),
            "fill_price": float(price),
            "fill_vwap": float(price),
            "fill_quantity": q,
            "requested_quantity": q_req,
            "remaining_quantity": rem_qty,
            "remaining_fraction": rem_frac,
            "partial_fill": partial,
            "is_stop_exit": is_stop,
            "order_submit_price_kind": (
                "STOP_TRIGGER_LEVEL_REFERENCE" if is_stop else ("TP_LEVEL_PRICE" if reason.startswith("TP") else "BAR_CLOSE_DECISION_PRICE")
            ),
            "decision_vs_submit_vs_fill_note": "decision_price/stop level, order submit reference and fill_price are separate fields; mark_price is bar close proxy",
        }
        legs.append(leg)
        if partial:
            unfilled_intent_count += 1
        if rem_frac <= 0:
            closed = True
            exit_ts = int(ts)
            exit_reason = reason



    def apply_be_or_trail(prov_label: str, ts: int) -> None:
        nonlocal stop_price, stop_prov
        be = _be_price(entry_price, side, float(cfg["be_buffer"]))
        mode = cfg["mode"]
        if mode != "trend_capture":
            if (side == "LONG" and be > stop_price) or (side == "SHORT" and be < stop_price):
                stop_price = be
                stop_prov = "POST_TP_BE"
            return
        fav_r = abs(best_price - entry_price) / risk_dist
        if fav_r < float(cfg["trend_trigger_r"]):
            if (side == "LONG" and be > stop_price) or (side == "SHORT" and be < stop_price):
                stop_price = be
                stop_prov = "POST_TP_BE"
            return
        trail = (best_price + risk_dist * float(cfg["trailing_r_mult"])) if side == "SHORT" else (best_price - risk_dist * float(cfg["trailing_r_mult"]))
        new_s = min(stop_price, trail) if side == "SHORT" else max(stop_price, trail)
        if new_s != stop_price:
            stop_price = new_s
            stop_prov = "POST_TP_TRAIL" if abs(new_s - be) > 1e-12 else "POST_TP_BE"

    def step_bar(bar: Mapping[str, Any]) -> None:
        nonlocal stop_price, stop_prov, hold_bars, best_price, worst_price, mfe_r
        nonlocal stop_trigger_count, dual_touch_bars, same_bar_tp_sl_bars, early_be_triggers

        ts = int(bar["timestamp"])
        o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
        hold_bars += 1
        best_price = max(best_price, h) if side == "LONG" else min(best_price, l)
        worst_price = min(worst_price, l) if side == "LONG" else max(worst_price, h)
        mfe_r = max(mfe_r, abs(best_price - entry_price) / risk_dist)

        if cfg["early_breakeven_enabled"] and not tp_consumed and mfe_r >= float(cfg["early_breakeven_trigger_r"]):
            be = _be_price(entry_price, side, float(cfg["be_buffer"]))
            new_s = max(stop_price, be) if side == "LONG" else min(stop_price, be)
            if new_s != stop_price:
                stop_price = new_s
                stop_prov = "EARLY_BREAKEVEN"
                early_be_triggers += 1
        if tp_consumed:
            apply_be_or_trail("POST_TP", ts)

        sl_touch = _touch_sl(side, h, l, stop_price)
        tp_touch_any = any(
            (i not in tp_consumed) and _touch_tp(side, h, l, tp_prices[i])
            for i in range(len(tp_prices))
        )
        if sl_touch and tp_touch_any:
            dual_touch_bars += 1

        flags = {"tp": False, "sl": False}

        def check_stop() -> bool:
            nonlocal stop_trigger_count
            if not _touch_sl(side, h, l, stop_price):
                return False
            stop_trigger_count += 1
            flags["sl"] = True
            fill_p = stop_fill_price(side, o, stop_price, stop_gap_hypothesis, extra_slippage_bps)
            reason = "INITIAL_STOP_HIT" if stop_prov == "INITIAL" else "BREAKEVEN_STOP_HIT"
            close_part(ts, fill_p, rem_frac, reason, stop_prov, stop_price, stop_price, stop_price, c)
            return True

        def do_tp() -> bool:
            nonlocal rem_frac
            for i, tp_p in enumerate(tp_prices):
                if rem_frac <= 0:
                    break
                if i in tp_consumed:
                    continue
                if _touch_tp(side, h, l, tp_p):
                    tp_consumed.add(i)
                    flags["tp"] = True
                    close_part(ts, tp_p, min(rem_frac, tp_fracs[i]), f"TP{i + 1}_HIT", stop_prov, tp_p, tp_p, tp_p, c)
                    if i == 0 and rem_frac > 0:
                        apply_be_or_trail("POST_TP", ts)
                    return True
            return False

        if order_mode in ("legacy_stop_first", "stop_first"):
            if check_stop():
                return
            do_tp()
        else:  # tp_first (等价 exit_sim tp_first_and_open_gap_stress)
            do_tp()
            if closed or rem_frac <= 0:
                return
            if check_stop():
                return

        # 标记同 bar 多腿成交（TP 与 SL 同 bar 均执行）
        if flags["tp"] and flags["sl"]:
            same_bar_tp_sl_bars += 1

        if closed or rem_frac <= 0:
            return

        ct_bars = max(1, int(cfg["cost_timeout_bars"]))
        if hold_bars >= ct_bars and not tp_consumed:
            qty_rem = quantity * max(0.0, rem_frac)
            gross_now = _gross(side, entry_price, c, qty_rem)
            exit_n = abs(qty_rem * c)
            entry_share = entry_cost_total * rem_frac
            rt_cost_est = entry_share + exit_n * (fee_bps + slippage_cost_bps) / 10000.0
            if gross_now < rt_cost_est * float(cfg["cost_breakeven_buffer_mult"]):
                close_part(ts, c, rem_frac, "COST_BREAKEVEN_TIMEOUT", stop_prov, c, c, c, c)
                return
        if hold_bars >= int(cfg["max_hold_bars"]):
            close_part(ts, c, rem_frac, "MAX_HOLD_EXIT", stop_prov, c, c, c, c)

    for bar in bars:
        if closed:
            break
        if admin_followup_bars is not None and hold_bars >= int(admin_followup_bars):
            break
        state_start = _pos_state(rem_frac, tp_consumed)
        ts_bar = int(bar["timestamp"])
        legs_before = len(legs)
        step_bar(bar)
        state_end = _pos_state(rem_frac, tp_consumed)
        legs_in_bar = len(legs) - legs_before
        # 给本 bar 的每条执行事件打多腿标记
        for lg in legs[legs_before:]:
            lg["legs_executed_in_this_bar"] = legs_in_bar
            lg["same_bar_multi_leg_fill"] = legs_in_bar > 1
        if state_end != state_start:
            state_transitions.append({
                "bar_ts": ts_bar,
                "from_state": state_start,
                "to_state": state_end,
                "legs_executed_in_bar": legs_in_bar,
                "exit_reason_in_bar": legs[-1]["reason"] if legs else None,
            })

    # 按 bar_ts 统计顶层状态转移次数（state_transitions 构造保证每 bar 至多 1 条）
    tr_counts = collections.Counter(t["bar_ts"] for t in state_transitions)
    max_tr_per_bar = max(tr_counts.values()) if tr_counts else 0
    one_tr_ok = max_tr_per_bar <= 1

    last_ts = int(bars[hold_bars - 1]["timestamp"]) if hold_bars > 0 else (int(entry_bar_ts) if entry_bar_ts is not None else None)
    last_close = float(bars[hold_bars - 1]["close"]) if hold_bars > 0 else entry_price
    mtm_cost = 0.0
    closed_legs_net_full = sum(l["net_pnl_full"] for l in legs)
    net_full_all_legs = closed_legs_net_full
    if not closed and rem_frac > 0:
        qty_rem = quantity * rem_frac
        mtm_gross = _gross(side, entry_price, last_close, qty_rem)
        mtm_cost = abs(qty_rem * last_close) * (fee_bps + slippage_cost_bps) / 10000.0
        admin_net_full = closed_legs_net_full - entry_cost_total * rem_frac + mtm_gross - mtm_cost
    else:
        admin_net_full = closed_legs_net_full

    mfe_usdt = _gross(side, entry_price, best_price, quantity)
    mae_usdt = _gross(side, entry_price, worst_price, quantity)
    initial_risk_usdt = entry_price * quantity * stop_pct
    intended_exit_orders = len(legs)
    unfilled_n = unfilled_intent_count
    return {
        "order_mode": order_mode,
        "stop_gap_hypothesis": stop_gap_hypothesis,
        "extra_slippage_bps": float(extra_slippage_bps),
        "quantity": float(quantity),
        "initial_stop_price": initial_stop_price,
        "closed": closed,
        "natural_closed": closed,
        "right_censored_at_horizon": (not closed and admin_followup_bars is not None),
        "exit_ts": exit_ts,
        "exit_reason": exit_reason,
        "exit_price": legs[-1]["price"] if legs else None,
        "hold_bars": hold_bars,
        "entry_cost_total": entry_cost_total,
        "initial_risk_usdt": initial_risk_usdt,
        "net_full_all_legs": net_full_all_legs,
        "admin_net_full": admin_net_full,
        "net": admin_net_full,  # 主终点：32 bar 行政端点净额（sim_net_after_fee_model）
        "natural_net_full": closed_legs_net_full if closed else None,
        "leg_net_full_sum": closed_legs_net_full,
        "admin_mtm_exit_cost": mtm_cost,
        "last_mark_ts": last_ts,
        "last_mark_close": last_close,
        "remaining_fraction_at_end": rem_frac,
        "remaining_quantity": max(0.0, quantity - qty_closed_sum),
        "mfe_r": mfe_r,
        "mae_r": mae_usdt / initial_risk_usdt if initial_risk_usdt else 0.0,
        "mfe_usdt": mfe_usdt,
        "mae_usdt": mae_usdt,
        "early_be_trigger_count": early_be_triggers,
        "legs": legs,
        "execution_events": legs,
        "state_transitions": state_transitions,
        "top_level_transitions_count": len(state_transitions),
        "max_top_level_transitions_per_bar": max_tr_per_bar,
        "one_transition_per_bar_invariant_ok": one_tr_ok,
        "stop_trigger_count": stop_trigger_count,
        "trigger_count": stop_trigger_count,
        "fill_event_count": len(legs),
        "intended_exit_order_count": intended_exit_orders,
        "unfilled_intent_count": unfilled_n,
        "fill_failure_rate": (float(unfilled_n) / intended_exit_orders) if intended_exit_orders else None,
        "fill_failure_rate_reason_code": ("COMPUTED_NO_UNFILLED_INTENTS_FULL_FILL_MODEL" if unfilled_n == 0 else "PARTIAL_FILL_MODEL_NONZERO"),
        "dual_touch_15m_bar_count": dual_touch_bars,
        "same_bar_tp_and_sl_bar_count": same_bar_tp_sl_bars,
        "exit_vwap": (
            sum(l["fill_price"] * l["fill_quantity"] for l in legs) / sum(l["fill_quantity"] for l in legs)
            if legs and sum(l["fill_quantity"] for l in legs) > 0 else None
        ),
        "ambiguity": False,
        "ambiguity_reason_codes": [],
        "intrabar_path_source": "15M_OHLC_NO_1M_CONSTRAINT",
        "missing_1m_bar_count": 0,
    }


def replay_1m_path_position(
    *,
    side: str,
    entry_price: float,
    quantity: float,
    stop_pct: float,
    bars_15m: Sequence[Mapping[str, Any]],
    bars_1m: Sequence[Mapping[str, Any]],
    intrabar_order: str = "stop_first",
    profile: str | Mapping[str, Any] = "legacy",
    stop_gap_hypothesis: str = "open_if_gapped_else_stop",
    extra_slippage_bps: float = 0.0,
    fee_bps: float = 5.0,
    slippage_cost_bps: float = 5.0,
    admin_followup_bars: int | None = 32,
) -> dict[str, Any]:
    """用冻结 1m 序列约束每个 15m bar 内的 TP/SL/BE 触发顺序。

    规则（prereg ``one_m_path_rule``）：
    - 每个 15m bar 期望 15 根连续 1m bar；任一缺失则不捏造，回退该 15m OHLC 双序规则并标
      ``intrabar_path_source="15M_ONLY_1M_GAP"``（若 15m 初始止损双触或 stop_first/tp_first 子路径成交腿/净额分歧则
      ``ambiguity=True``，原因码分别为 ``15M_ONLY_1M_GAP_DUAL_TOUCH`` 与 ``FALLBACK_15M_SUBPATH_FILL_DIVERGENCE``）；
    - 完整 1m 时逐 1m 推进：跨分钟 TP 后回踩 BE/止损能被发现；同一 1m 内按 ``intrabar_order``
      决定先后；同一 1m 同时触及 SL 与 eligible TP → ``ambiguity=True``；
    - 每个 15m bar 最多触发 1 档 TP（``tp_used_this_15m``），与 legacy 每 bar 1 档一致；
    - 成本超时与最大持有在 15m bar 边界检查（若仓位仍未闭合）。
    """
    side = _validate_side(side)
    if intrabar_order not in ("stop_first", "tp_first"):
        raise ValueError(f"invalid intrabar_order {intrabar_order!r}")
    entry_price = _require_finite_pos("entry_price", entry_price)
    quantity = _require_finite_pos("quantity", quantity)
    stop_pct = _require_finite_pos("stop_pct", stop_pct)
    _require_finite_number("extra_slippage_bps", extra_slippage_bps)
    _require_finite_number("fee_bps", fee_bps)
    _require_finite_number("slippage_cost_bps", slippage_cost_bps)
    bars_15m = list(bars_15m)
    bars_1m = list(bars_1m)
    for _b in bars_15m:
        _validate_ohlc_15m(_b)
    for _m in bars_1m:
        _validate_ohlc_1m(_m)
    cfg = dict(EXIT_PROFILES[profile] if isinstance(profile, str) else profile)
    risk_dist = entry_price * float(stop_pct)
    stop_price = entry_price - risk_dist if side == "LONG" else entry_price + risk_dist
    initial_stop_price = stop_price
    tp_levels = tuple(cfg["tp_levels"])
    tp_fracs = tuple(cfg["tp_fractions"])
    tp_prices = [
        entry_price + risk_dist * lv if side == "LONG" else entry_price - risk_dist * lv
        for lv in tp_levels
    ]
    m_by_t = {int(b["t"]): b for b in bars_1m}
    tp_consumed: set[int] = set()
    rem_frac = 1.0
    best_price = entry_price
    worst_price = entry_price
    mfe_r = 0.0
    hold_bars = 0
    legs: list[dict[str, Any]] = []
    closed = False
    exit_ts = None
    exit_reason = None
    stop_prov = "INITIAL"
    qty_closed_sum = 0.0
    stop_trigger_count = 0
    unfilled_intent_count = 0
    ambiguity = False
    ambiguity_codes: list[str] = []
    ambiguous_1m_bar_count = 0
    missing_1m_bar_count = 0
    expected_1m_bar_count = 0
    used_fallback = False
    dual_touch_15m = 0
    same_bar_tp_sl_bars = 0
    state_transitions: list[dict[str, Any]] = []
    entry_cost_total = entry_price * quantity * (fee_bps + slippage_cost_bps) / 10000.0

    def close_part(ts: int, price: float, req_frac: float, reason: str, prov: str,
                   trigger_price: float, decision_price: float, submit_price: float,
                   mark_price: float, path_src: str, interval_s: int) -> None:
        nonlocal rem_frac, closed, exit_ts, exit_reason, qty_closed_sum, unfilled_intent_count
        q_req = quantity * req_frac
        q = q_req
        frac = q / quantity
        gross = _gross(side, entry_price, price, q)
        exit_notional = abs(q * price)
        fee_s = exit_notional * fee_bps / 10000.0
        slip_s = exit_notional * slippage_cost_bps / 10000.0
        entry_share = entry_cost_total * frac
        nf = gross - fee_s - slip_s - entry_share
        rem_frac = round(max(0.0, rem_frac - frac), 10)
        qty_closed_sum += q
        rem_qty = max(0.0, quantity - qty_closed_sum)
        leg = {
            "ts": int(ts), "event": "PAPER_CLOSE" if rem_frac <= 0 else "PAPER_REDUCE",
            "reason": reason, "stop_provenance": prov, "price": float(price),
            "fraction": float(frac), "quantity": q, "gross": gross,
            "cost": entry_share + fee_s + slip_s, "net_pnl_full": nf,
            "trigger_time": int(ts), "trigger_price": float(trigger_price),
            "order_submit_time": int(ts), "order_submit_price": float(submit_price), "submit_price": float(submit_price),
            "decision_price": float(decision_price), "mark_price": float(mark_price), "mark_price_proxy": "BAR_CLOSE_1M" if interval_s == 60 else "BAR_CLOSE_15M",
            "order_submit_time_resolution": f"{interval_s}S_BAR_OPEN_TS_PROXY_INTRABAR_SECOND_UNOBSERVED",
            "fill_time": int(ts), "fill_price": float(price), "fill_vwap": float(price),
            "fill_quantity": q, "requested_quantity": q_req, "remaining_quantity": rem_qty,
            "remaining_fraction": rem_frac, "partial_fill": False,
            "is_stop_exit": reason in ("INITIAL_STOP_HIT", "BREAKEVEN_STOP_HIT"),
            "bar_interval_seconds": interval_s,
            "intrabar_path_source": path_src,
        }
        legs.append(leg)
        if rem_frac <= 0:
            closed = True
            exit_ts = int(ts)
            exit_reason = reason

    def apply_be_or_trail(ts: int) -> None:
        nonlocal stop_price, stop_prov
        be = _be_price(entry_price, side, float(cfg["be_buffer"]))
        if cfg["mode"] != "trend_capture":
            if (side == "LONG" and be > stop_price) or (side == "SHORT" and be < stop_price):
                stop_price = be
                stop_prov = "POST_TP_BE"
            return
        fav_r = abs(best_price - entry_price) / risk_dist
        if fav_r < float(cfg["trend_trigger_r"]):
            if (side == "LONG" and be > stop_price) or (side == "SHORT" and be < stop_price):
                stop_price = be
                stop_prov = "POST_TP_BE"
            return
        trail = (best_price + risk_dist * float(cfg["trailing_r_mult"])) if side == "SHORT" else (best_price - risk_dist * float(cfg["trailing_r_mult"]))
        new_s = min(stop_price, trail) if side == "SHORT" else max(stop_price, trail)
        if new_s != stop_price:
            stop_price = new_s
            stop_prov = "POST_TP_TRAIL" if abs(new_s - be) > 1e-12 else "POST_TP_BE"

    def _snapshot_state() -> dict[str, Any]:
        return {
            "stop_price": stop_price, "stop_prov": stop_prov, "rem_frac": rem_frac,
            "closed": closed, "exit_ts": exit_ts, "exit_reason": exit_reason,
            "qty_closed_sum": qty_closed_sum, "unfilled_intent_count": unfilled_intent_count,
            "best_price": best_price, "worst_price": worst_price, "mfe_r": mfe_r,
            "stop_trigger_count": stop_trigger_count, "same_bar_tp_sl_bars": same_bar_tp_sl_bars,
            "tp_consumed": set(tp_consumed), "legs": list(legs),
        }

    def _restore_state(s: Mapping[str, Any]) -> None:
        nonlocal stop_price, stop_prov, rem_frac, closed, exit_ts, exit_reason
        nonlocal qty_closed_sum, unfilled_intent_count, best_price, worst_price, mfe_r
        nonlocal stop_trigger_count, same_bar_tp_sl_bars
        stop_price = s["stop_price"]
        stop_prov = s["stop_prov"]
        rem_frac = s["rem_frac"]
        closed = s["closed"]
        exit_ts = s["exit_ts"]
        exit_reason = s["exit_reason"]
        qty_closed_sum = s["qty_closed_sum"]
        unfilled_intent_count = s["unfilled_intent_count"]
        best_price = s["best_price"]
        worst_price = s["worst_price"]
        mfe_r = s["mfe_r"]
        stop_trigger_count = s["stop_trigger_count"]
        same_bar_tp_sl_bars = s["same_bar_tp_sl_bars"]
        tp_consumed.clear()
        tp_consumed.update(s["tp_consumed"])
        legs[:] = list(s["legs"])

    def _fallback_body(b15: Mapping[str, Any], o: float, h: float, l: float, c: float, ts: int, path_src: str) -> None:
        nonlocal stop_trigger_count, same_bar_tp_sl_bars
        tp_flag = [False]
        sl_flag = [False]

        def sl_once() -> bool:
            nonlocal stop_trigger_count
            if not _touch_sl(side, h, l, stop_price):
                return False
            stop_trigger_count += 1
            sl_flag[0] = True
            fp = stop_fill_price(side, o, stop_price, stop_gap_hypothesis, extra_slippage_bps)
            reason = "INITIAL_STOP_HIT" if stop_prov == "INITIAL" else "BREAKEVEN_STOP_HIT"
            close_part(ts, fp, rem_frac, reason, stop_prov, stop_price, stop_price, stop_price, c, path_src, 900)
            return True

        def tp_once() -> bool:
            for i, tp_p in enumerate(tp_prices):
                if rem_frac <= 0 or i in tp_consumed:
                    continue
                if _touch_tp(side, h, l, tp_p):
                    tp_consumed.add(i)
                    tp_flag[0] = True
                    close_part(ts, tp_p, min(rem_frac, tp_fracs[i]), f"TP{i + 1}_HIT", stop_prov, tp_p, tp_p, tp_p, c, path_src, 900)
                    if i == 0 and rem_frac > 0:
                        apply_be_or_trail(ts)
                    return True
            return False

        if intrabar_order == "stop_first":
            if not sl_once():
                tp_once()
        else:
            tp_once()
            if not closed and rem_frac > 0:
                sl_once()
        if tp_flag[0] and sl_flag[0]:
            same_bar_tp_sl_bars += 1

    for b15 in bars_15m:
        if closed:
            break
        if admin_followup_bars is not None and hold_bars >= int(admin_followup_bars):
            break
        state_start = _pos_state(rem_frac, tp_consumed)
        b15_ts = int(b15["timestamp"])
        hold_bars += 1
        exp_ts = [b15_ts + 60 * k for k in range(15)]
        present_1m = [m_by_t[t] for t in exp_ts if t in m_by_t]
        missing_here = 15 - len(present_1m)
        missing_1m_bar_count += missing_here
        expected_1m_bar_count += 15

        bar_path_src = "PUBLIC_1M_PATH"
        tp_used_this_15m = False
        tp_legs_before = len(legs)

        # 15m 双触价统计（用本 15m 开始时的活动止损价与未消费 TP 价位）
        stop_at_b15_start = stop_price
        sl15_touch = _touch_sl(side, float(b15["high"]), float(b15["low"]), stop_at_b15_start)
        tp15_touch = any(
            (i not in tp_consumed) and _touch_tp(side, float(b15["high"]), float(b15["low"]), tp_prices[i])
            for i in range(len(tp_prices))
        )
        if sl15_touch and tp15_touch:
            dual_touch_15m += 1

        if missing_here == 0:
            for m in present_1m:
                if closed or rem_frac <= 0:
                    break
                mo, mh, ml, mc = float(m["o"]), float(m["h"]), float(m["l"]), float(m["c"])
                mt = int(m["t"])
                best_price = max(best_price, mh) if side == "LONG" else min(best_price, ml)
                worst_price = min(worst_price, ml) if side == "LONG" else max(worst_price, mh)
                mfe_r = max(mfe_r, abs(best_price - entry_price) / risk_dist)
                if cfg["early_breakeven_enabled"] and not tp_consumed and mfe_r >= float(cfg["early_breakeven_trigger_r"]):
                    be = _be_price(entry_price, side, float(cfg["be_buffer"]))
                    new_s = max(stop_price, be) if side == "LONG" else min(stop_price, be)
                    if new_s != stop_price:
                        stop_price = new_s
                        stop_prov = "EARLY_BREAKEVEN"

                sl_t = _touch_sl(side, mh, ml, stop_price)
                tp_t = (not tp_used_this_15m) and any(
                    (i not in tp_consumed) and _touch_tp(side, mh, ml, tp_prices[i])
                    for i in range(len(tp_prices))
                )
                if sl_t and tp_t:
                    ambiguity = True
                    ambiguous_1m_bar_count += 1
                    if "SAME_1M_BAR_TP_AND_SL_TOUCH" not in ambiguity_codes:
                        ambiguity_codes.append("SAME_1M_BAR_TP_AND_SL_TOUCH")

                def do_1m_sl() -> bool:
                    nonlocal stop_trigger_count
                    if not _touch_sl(side, mh, ml, stop_price):
                        return False
                    stop_trigger_count += 1
                    fp = stop_fill_price(side, mo, stop_price, stop_gap_hypothesis, extra_slippage_bps)
                    reason = "INITIAL_STOP_HIT" if stop_prov == "INITIAL" else "BREAKEVEN_STOP_HIT"
                    close_part(mt, fp, rem_frac, reason, stop_prov, stop_price, stop_price, stop_price, mc, bar_path_src, 60)
                    return True

                def do_1m_tp() -> bool:
                    nonlocal tp_used_this_15m
                    if tp_used_this_15m:
                        return False
                    for i, tp_p in enumerate(tp_prices):
                        if rem_frac <= 0:
                            break
                        if i in tp_consumed:
                            continue
                        if _touch_tp(side, mh, ml, tp_p):
                            tp_consumed.add(i)
                            tp_used_this_15m = True
                            close_part(mt, tp_p, min(rem_frac, tp_fracs[i]), f"TP{i + 1}_HIT", stop_prov, tp_p, tp_p, tp_p, mc, bar_path_src, 60)
                            if i == 0 and rem_frac > 0:
                                apply_be_or_trail(mt)
                            return True
                    return False

                if intrabar_order == "stop_first":
                    if do_1m_sl():
                        continue  # 下一根 1m（若仍 open 的部分成交极端情况）；closed 由循环顶 break
                    do_1m_tp()
                else:
                    do_1m_tp()
                    if closed or rem_frac <= 0:
                        continue
                    do_1m_sl()
        else:
            # 缺失 1m：回退 15m OHLC，绝不捏造 1m
            used_fallback = True
            bar_path_src = "15M_ONLY_1M_GAP"
            best_price = max(best_price, float(b15["high"])) if side == "LONG" else min(best_price, float(b15["low"]))
            worst_price = min(worst_price, float(b15["low"])) if side == "LONG" else max(worst_price, float(b15["high"]))
            mfe_r = max(mfe_r, abs(best_price - entry_price) / risk_dist)
            o15, h15, l15, c15_fb = float(b15["open"]), float(b15["high"]), float(b15["low"]), float(b15["close"])
            # 先跑本 intrabar_order 实际子路径，再从同一 pre-bar 快照试算相反顺序子路径比对分歧
            pre_fb_snap = _snapshot_state()
            _fallback_body(b15, o15, h15, l15, c15_fb, b15_ts, bar_path_src)
            actual_legs_bar = [dict(lg) for lg in legs[tp_legs_before:]]
            actual_sig = [(lg["reason"], round(float(lg["price"]), 12), round(float(lg["fraction"]), 12)) for lg in actual_legs_bar]
            actual_net_bar = sum(float(lg["net_pnl_full"]) for lg in actual_legs_bar)
            post_fb_snap = _snapshot_state()

            _restore_state(pre_fb_snap)
            other_order = "tp_first" if intrabar_order == "stop_first" else "stop_first"
            orig_order = intrabar_order
            intrabar_order = other_order
            try:
                _fallback_body(b15, o15, h15, l15, c15_fb, b15_ts, bar_path_src)
            finally:
                intrabar_order = orig_order
            opp_legs_bar = [dict(lg) for lg in legs[tp_legs_before:]]
            opp_sig = [(lg["reason"], round(float(lg["price"]), 12), round(float(lg["fraction"]), 12)) for lg in opp_legs_bar]
            opp_net_bar = sum(float(lg["net_pnl_full"]) for lg in opp_legs_bar)
            _restore_state(post_fb_snap)

            if actual_sig != opp_sig or abs(actual_net_bar - opp_net_bar) > 1e-12:
                ambiguity = True
                if "FALLBACK_15M_SUBPATH_FILL_DIVERGENCE" not in ambiguity_codes:
                    ambiguity_codes.append("FALLBACK_15M_SUBPATH_FILL_DIVERGENCE")
            if sl15_touch and tp15_touch:
                ambiguity = True
                if "15M_ONLY_1M_GAP_DUAL_TOUCH" not in ambiguity_codes:
                    ambiguity_codes.append("15M_ONLY_1M_GAP_DUAL_TOUCH")
            # 后续 15m bar 若 1m 完整仍回到 1m 路径

        # 统计同 15m 内 TP 与 SL 腿都发生（用于 1m tp_first 同分钟/跨分钟多腿透明披露）
        bar_reasons = [l["reason"] for l in legs[tp_legs_before:]]
        has_tp_leg = any(r.startswith("TP") for r in bar_reasons)
        has_sl_leg = any(r in ("INITIAL_STOP_HIT", "BREAKEVEN_STOP_HIT") for r in bar_reasons)
        if has_tp_leg and has_sl_leg:
            same_bar_tp_sl_bars += 1

        # 15m 边界成本超时与最大持有（仅当仓位仍 open）
        c15 = float(b15["close"])
        if not closed and rem_frac > 0:
            ct_bars = max(1, int(cfg["cost_timeout_bars"]))
            if hold_bars >= ct_bars and not tp_consumed:
                qty_rem = quantity * max(0.0, rem_frac)
                gross_now = _gross(side, entry_price, c15, qty_rem)
                exit_n = abs(qty_rem * c15)
                entry_share = entry_cost_total * rem_frac
                rt_cost_est = entry_share + exit_n * (fee_bps + slippage_cost_bps) / 10000.0
                if gross_now < rt_cost_est * float(cfg["cost_breakeven_buffer_mult"]):
                    close_part(b15_ts, c15, rem_frac, "COST_BREAKEVEN_TIMEOUT", stop_prov, c15, c15, c15, c15, bar_path_src, 900)
            if not closed and hold_bars >= int(cfg["max_hold_bars"]):
                close_part(b15_ts, c15, rem_frac, "MAX_HOLD_EXIT", stop_prov, c15, c15, c15, c15, bar_path_src, 900)

        state_end = _pos_state(rem_frac, tp_consumed)
        if state_end != state_start:
            state_transitions.append({
                "bar_ts": b15_ts, "from_state": state_start, "to_state": state_end,
                "legs_executed_in_bar": len(legs) - tp_legs_before,
            })

    tr_counts = collections.Counter(t["bar_ts"] for t in state_transitions)
    max_tr = max(tr_counts.values()) if tr_counts else 0
    closed_legs_net_full = sum(l["net_pnl_full"] for l in legs)
    last_close = float(bars_15m[hold_bars - 1]["close"]) if hold_bars > 0 else entry_price
    mtm_cost = 0.0
    if not closed and rem_frac > 0:
        qty_rem = quantity * rem_frac
        mtm_gross = _gross(side, entry_price, last_close, qty_rem)
        mtm_cost = abs(qty_rem * last_close) * (fee_bps + slippage_cost_bps) / 10000.0
        admin_net_full = closed_legs_net_full - entry_cost_total * rem_frac + mtm_gross - mtm_cost
    else:
        admin_net_full = closed_legs_net_full
    unfilled_n = sum(1 for e in legs if e["partial_fill"])
    intended_n = len(legs)
    cov = (expected_1m_bar_count - missing_1m_bar_count) / expected_1m_bar_count if expected_1m_bar_count else 0.0
    return {
        "intrabar_order": intrabar_order,
        "quantity": float(quantity),
        "initial_stop_price": initial_stop_price,
        "closed": closed,
        "natural_closed": closed,
        "exit_ts": exit_ts,
        "exit_reason": exit_reason,
        "hold_bars": hold_bars,
        "net_full_all_legs": closed_legs_net_full,
        "admin_net_full": admin_net_full,
        "net": admin_net_full,
        "mfe_r": mfe_r,
        "mae_r": (_gross(side, entry_price, worst_price, quantity) / (entry_price * quantity * stop_pct)),
        "mfe_usdt": _gross(side, entry_price, best_price, quantity),
        "mae_usdt": _gross(side, entry_price, worst_price, quantity),
        "legs": legs,
        "execution_events": legs,
        "state_transitions": state_transitions,
        "max_top_level_transitions_per_bar": max_tr,
        "one_transition_per_bar_invariant_ok": max_tr <= 1,
        "stop_trigger_count": stop_trigger_count,
        "trigger_count": stop_trigger_count,
        "fill_event_count": len(legs),
        "intended_exit_order_count": intended_n,
        "unfilled_intent_count": unfilled_n,
        "fill_failure_rate": (float(unfilled_n) / intended_n) if intended_n else None,
        "dual_touch_15m_bar_count": dual_touch_15m,
        "same_bar_tp_and_sl_bar_count": same_bar_tp_sl_bars,
        "ambiguity": ambiguity,
        "ambiguity_reason_codes": ambiguity_codes,
        "ambiguous_1m_bar_count": ambiguous_1m_bar_count,
        "intrabar_path_source": "15M_ONLY_1M_GAP" if used_fallback else "PUBLIC_1M_PATH",
        "missing_1m_bar_count": missing_1m_bar_count,
        "expected_1m_bar_count": expected_1m_bar_count,
        "holding_1m_coverage_fraction": cov,
        "fabricated_1m_bar_count": 0,
    }


def replay_1m_path_pair(
    *,
    side: str,
    entry_price: float,
    quantity: float,
    stop_pct: float,
    bars_15m: Sequence[Mapping[str, Any]],
    bars_1m: Sequence[Mapping[str, Any]],
    profile: str | Mapping[str, Any] = "legacy",
    stop_gap_hypothesis: str = "open_if_gapped_else_stop",
    extra_slippage_bps: float = 0.0,
    fee_bps: float = 5.0,
    slippage_cost_bps: float = 5.0,
    admin_followup_bars: int | None = 32,
) -> dict[str, Any]:
    kw = dict(
        side=side, entry_price=entry_price, quantity=quantity, stop_pct=stop_pct,
        bars_15m=bars_15m, bars_1m=bars_1m, profile=profile,
        stop_gap_hypothesis=stop_gap_hypothesis, extra_slippage_bps=extra_slippage_bps,
        fee_bps=fee_bps, slippage_cost_bps=slippage_cost_bps, admin_followup_bars=admin_followup_bars,
    )
    a = replay_1m_path_position(**kw, intrabar_order="stop_first")
    b = replay_1m_path_position(**kw, intrabar_order="tp_first")
    na, nb = a["admin_net_full"], b["admin_net_full"]
    src = "15M_ONLY_1M_GAP" if (a["intrabar_path_source"] == "15M_ONLY_1M_GAP" or b["intrabar_path_source"] == "15M_ONLY_1M_GAP") else "PUBLIC_1M_PATH"
    return {
        "ambiguity": bool(a["ambiguity"] or b["ambiguity"]),
        "ambiguous_1m_bar_count": max(a["ambiguous_1m_bar_count"], b["ambiguous_1m_bar_count"]),
        "ambiguous_1m_bar_count_stop_first": a["ambiguous_1m_bar_count"],
        "ambiguous_1m_bar_count_tp_first": b["ambiguous_1m_bar_count"],
        "intrabar_path_source": src,
        "missing_1m_bar_count": max(a["missing_1m_bar_count"], b["missing_1m_bar_count"]),
        "fabricated_1m_bar_count": 0,
        "dual_touch_15m_bar_count": a["dual_touch_15m_bar_count"],
        "net": na,
        "net_stop_first_1m": na,
        "net_tp_first_1m": nb,
        "net_bracket_min": min(na, nb),
        "net_bracket_max": max(na, nb),
        "net_bracket_width_usdt": abs(na - nb),
        "unique_true_path_claimed": False,
        "sub_stop_first": a,
        "sub_tp_first": b,
    }


def assess_order_sign_sensitivity(
    *,
    candidate_nets_by_order: Mapping[str, Sequence[float]],
    control_nets_by_order: Mapping[str, Sequence[float]],
) -> dict[str, Any]:
    """预注册合理成交顺序反号检验：candidate-minus-control 平均配对差跨合理顺序严格变号则 NOT_ESTABLISHED。"""
    orders = list(candidate_nets_by_order.keys())
    mean_diffs: dict[str, float] = {}
    for o in orders:
        cn = list(candidate_nets_by_order[o])
        bn = list(control_nets_by_order[o])
        if len(cn) != len(bn) or not cn:
            raise ValueError(f"paired nets length mismatch for order {o}: {len(cn)} vs {len(bn)}")
        mean_diffs[o] = sum(c - b for c, b in zip(cn, bn)) / len(cn)
    vals = list(mean_diffs.values())
    cross_zero = (max(vals) > 0 and min(vals) < 0)
    sf_vs_tf_opposite = False
    if "stop_first" in mean_diffs and "tp_first" in mean_diffs:
        sf_vs_tf_opposite = (mean_diffs["stop_first"] * mean_diffs["tp_first"]) < 0
    flip = bool(cross_zero or sf_vs_tf_opposite)
    return {
        "orders_checked": orders,
        "mean_paired_diff_cand_minus_control_by_order": mean_diffs,
        "cross_zero_across_orders": cross_zero,
        "stop_first_vs_tp_first_opposite_sign": sf_vs_tf_opposite,
        "sign_flip_observed": flip,
        "fill_sensitivity_verdict": "NOT_ESTABLISHED" if flip else "ROBUST_NO_SIGN_FLIP_ACROSS_REASONABLE_ORDERS",
        "conclusion_robustness": "NOT_ESTABLISHED" if flip else "NO_SIGN_FLIP",
        "reason_code": "SIGN_FLIP_ACROSS_REASONABLE_FILL_ORDERS" if flip else "NO_SIGN_FLIP_UNDER_PREREGISTERED_RULE",
        "rule_reference": "prereg fill_stress.sensitivity_sign_flip_rule (zero diff is not a flip; never cherry-pick)",
    }


def _summarize_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    nets = [float(r["net"]) for r in rows]
    nat = [float(r["net_full_all_legs"]) for r in rows]
    mfe = [float(r["mfe_usdt"]) for r in rows]
    mae = [float(r["mae_usdt"]) for r in rows]
    intended = sum(int(r["intended_exit_order_count"]) for r in rows)
    unfilled = sum(int(r["unfilled_intent_count"]) for r in rows)
    fill_rates = [float(r["fill_failure_rate"]) for r in rows if r.get("fill_failure_rate") is not None]
    return {
        "n": n,
        "net_pnl_sum": sum(nets),
        "net_pnl_mean": (sum(nets) / n if n else None),
        "mean_net": (sum(nets) / n if n else None),
        "sim_net_after_fee_model_sum": sum(nets),
        "sim_net_after_fee_model_mean": (sum(nets) / n if n else None),
        "net_full_all_legs_sum": sum(nat),
        "net_full_all_legs_mean": (sum(nat) / n if n else None),
        "left_tail_5pct": quantile_linear(nets, 0.05),
        "mfe_mean": (sum(mfe) / n if n else None),
        "mfe_median": st.median(mfe) if mfe else None,
        "mae_mean": (sum(mae) / n if n else None),
        "mae_median": st.median(mae) if mae else None,
        "mfe_r_mean": (sum(float(r["mfe_r"]) for r in rows) / n if n else None),
        "mae_r_mean": (sum(float(r["mae_r"]) for r in rows) / n if n else None),
        "mfe_mae_unit": "USDT excursion from entry on initial quantity (mfe>=0 favorable, mae<=0 adverse signed excursion)",
        "fill_failure_rate": (float(unfilled) / intended) if intended else None,
        "fill_failure_rate_pooled": (float(unfilled) / intended) if intended else None,
        "mean_position_fill_failure_rate": (sum(fill_rates) / len(fill_rates)) if fill_rates else None,
        "intended_exit_order_count": intended,
        "unfilled_intent_count": unfilled,
        "fill_failure_rate_reason_code": ("COMPUTED_ZERO_NO_UNFILLED_UNDER_FULL_FILL_MODEL" if unfilled == 0 else "PARTIAL_FILL_MODEL_NONZERO"),
        "stop_trigger_count": sum(int(r["stop_trigger_count"]) for r in rows),
        "trigger_count": sum(int(r["trigger_count"]) for r in rows),
        "fill_event_count": sum(int(r["fill_event_count"]) for r in rows),
        "dual_touch_15m_bar_count": sum(int(r.get("dual_touch_15m_bar_count") or 0) for r in rows),
        "same_bar_tp_and_sl_bar_count": sum(int(r.get("same_bar_tp_and_sl_bar_count") or 0) for r in rows),
        "ambiguity_position_count": sum(1 for r in rows if r.get("ambiguity")),
    }


def _paired_summary(cand_rows: Sequence[Mapping[str, Any]], ctrl_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    cmap = {r["position_id"]: r for r in cand_rows}
    bmap = {r["position_id"]: r for r in ctrl_rows}
    common = sorted(set(cmap) & set(bmap))
    unmatched_c = sorted(set(cmap) - set(bmap))
    unmatched_b = sorted(set(bmap) - set(cmap))
    diffs = [float(cmap[pid]["net"]) - float(bmap[pid]["net"]) for pid in common]
    meta_match = all(
        cmap[pid]["symbol"] == bmap[pid]["symbol"]
        and int(cmap[pid]["entry_time"]) == int(bmap[pid]["entry_time"])
        and cmap[pid]["side"] == bmap[pid]["side"]
        for pid in common
    )
    cnets = [float(cmap[pid]["net"]) for pid in common]
    bnets = [float(bmap[pid]["net"]) for pid in common]
    return {
        "paired_n": len(common),
        "unmatched_count": len(unmatched_c) + len(unmatched_b),
        "unmatched_candidate_ids": unmatched_c,
        "unmatched_control_ids": unmatched_b,
        "paired_position_ids_match_control": (len(unmatched_c) == 0 and len(unmatched_b) == 0 and len(common) == len(cmap) == len(bmap)),
        "pairing_closure_n": len(common),
        "symbol_entry_time_side_match": meta_match,
        "candidate_net_sum": sum(cnets),
        "control_net_sum": sum(bnets),
        "candidate_net_mean": (sum(cnets) / len(common) if common else None),
        "control_net_mean": (sum(bnets) / len(common) if common else None),
        "paired_net_mean_diff": (sum(diffs) / len(diffs) if diffs else None),
        "paired_net_sum_diff": sum(diffs),
        "left_tail_5pct_diff": quantile_linear(diffs, 0.05),
        "left_tail_5pct_diff_definition": "quantile_linear(variant_net - control_net paired diffs, 0.05) per ab_pairing/C-JSON convention",
        "candidate_left_tail_5pct": quantile_linear(cnets, 0.05),
        "control_left_tail_5pct": quantile_linear(bnets, 0.05),
        "left_tail_5pct_level_diff": (
            quantile_linear(cnets, 0.05) - quantile_linear(bnets, 0.05) if common else None
        ),
        "min_single_trade_paired_diff": min(diffs) if diffs else None,
        "max_single_trade_paired_diff": max(diffs) if diffs else None,
        "n_diff_pos": sum(1 for d in diffs if d > 0),
        "n_diff_neg": sum(1 for d in diffs if d < 0),
        "n_diff_zero": sum(1 for d in diffs if d == 0),
    }


def _find_line(rel_path: str, needle: str, root: Path, occurrence: int = 1) -> dict[str, Any]:
    lines = (root / rel_path).read_text(encoding="utf-8").splitlines()
    hits = [i + 1 for i, line in enumerate(lines) if needle in line]
    if len(hits) < occurrence:
        raise ValueError(f"code anchor not found: {rel_path} needle {needle!r} occurrence {occurrence}")
    ln = hits[occurrence - 1]
    return {"file_line": f"{rel_path}:{ln}", "line_no": ln, "line_text": lines[ln - 1].strip()}


def collect_code_facts(root: Path) -> dict[str, Any]:
    anchors = {
        "paper_trading_stop_hit_and_exact_stop_close": [
            _find_line("src/observability/paper_trading.py", "if _stop_hit(position.side, high, low, position.stop_price):", root),
            _find_line("src/observability/paper_trading.py", "position.stop_price,", root),
        ],
        "paper_trading_bar_close_tp_price": [_find_line("src/observability/paper_trading.py", "tp_price,", root)],
        "paper_trading_q4_defensive_close_bar_close_price": [
            _find_line("src/observability/paper_trading.py", "reason = \"Q4_DEFENSIVE_EXIT\"", root),
            _find_line("src/observability/paper_trading.py", "def _close_fraction(", root),
        ],
        "paper_trading_close_fraction_cost_model": [
            _find_line("src/observability/paper_trading.py", "cost_source\": \"constant_assumption\"", root),
        ],
        "exit_sim_fill_assumptions": [_find_line("scripts/analysis/opt20261226/exit_sim.py", "FILL_ASSUMPTIONS = (", root)],
        "exit_sim_stop_price_fill": [_find_line("scripts/analysis/opt20261226/exit_sim.py", "fill_p = stop_price", root)],
        "exit_sim_open_gap_only_tp_first": [_find_line("scripts/analysis/opt20261226/exit_sim.py", "if side == \"LONG\" and o < stop_price:", root)],
        "exit_sim_tp_per_bar_break": [
            _find_line("scripts/analysis/opt20261226/exit_sim.py", "# TP 判定（每根最多触发一档，与现有 paper_trading 一致）", root),
        ],
        "exit_sim_tp_first_post_tp_recheck": [_find_line("scripts/analysis/opt20261226/exit_sim.py", "# 敏感性分支：同 bar TP 后把新止损再查一次", root)],
    }
    return {
        "anchors_verified_against_working_tree": anchors,
        "exact_stop_convention_explanation_zh": (
            "【代码事实】生产纸面账本 PaperTradingLedger 在 15m bar 循环中一旦 _stop_hit 成立，直接以 position.stop_price "
            "作为成交价格参数调用 _close_fraction（成交时序 timestamp 为 kline bar timestamp，即 15m bar 开盘秒），"
            "并不按 bar open 跳空穿价调整成交价；TP 以 tp_price 成交，Q4/Q3 防御/成本保本超时/最大持有以 bar close 成交。"
            "在 _close_fraction 内再按固定 fee_bps=5 / slippage_bps=5 常数另扣成本（cost_source='constant_assumption'）。"
            "离线 exit_sim.py 同样在 paper_stop_exact_legacy_order 下恒以 fill_p = stop_price 成交（仅 tp_first 分支在开盘穿止损时用 bar open）。"
            "因此『止损恒等于 stop_price 成交』是纸面账本与离线模拟器的记账约定，绝非实盘止损单无滑点、必能在 stop_price 成交的证明；"
            "实盘 stop-market 在跳空/流动性缺口时成交价由交易所撮合决定，可能显著差于 stop_price。"
        ),
        "exit_sim_file_sha256": sha256_file(root / "scripts/analysis/opt20261226/exit_sim.py"),
        "exit_sim_diff_vs_sealed_9814ae6": _git_diff_vs(root, SEALED_BASE_SHA, "scripts/analysis/opt20261226/exit_sim.py"),
    }


def _git_diff_vs(root: Path, rev: str, rel: str) -> str:
    import subprocess
    cp = subprocess.run(["git", "diff", rev, "--", rel], cwd=str(root), capture_output=True, text=True, check=True, timeout=30)
    return cp.stdout


def aggregate_and_summarize_c_json_parity(root: Path, positions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """只读 logs 15m 序列复跑 baseline 对照 C-JSON baseline_sum（独立交叉核验）。"""
    import glob
    import re
    sym_set = {p["symbol"] for p in positions}
    kmap: dict[tuple[str, int], dict[str, float]] = {}
    # CUTOFF 确定性：只读 CUTOFF(2027-01-01 15:15:00 BJT) 前已落盘的 kline（day<=2027-01-01 且 kt<CUTOFF 且 row.timestamp<=snapshot_ts），
    # 避免 VPS 持续追加的新日/新行改变交叉核验结果。
    cutoff_ts = 1798787700
    asof_snapshot_ts = 1798787715
    for fp in sorted(glob.glob(str(root / "logs/2026-12/*/decisions.jsonl")) + glob.glob(str(root / "logs/2027-01/*/decisions.jsonl"))):
        day_dir = Path(fp).parent.name
        if day_dir < "2026-12-24" or day_dir > "2027-01-01":
            continue
        with open(fp, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                kl = r.get("kline") or {}
                sym = r.get("symbol")
                kt = kl.get("timestamp")
                if sym not in sym_set or not kt or int(kt) % 900 != 0 or kl.get("close") is None:
                    continue
                if int(kt) >= cutoff_ts or (r.get("timestamp") or 0) > asof_snapshot_ts:
                    continue
                kmap[(sym, int(kt))] = {
                    "timestamp": int(kt), "open": float(kl.get("open", kl["close"])),
                    "high": float(kl.get("high", kl["close"])), "low": float(kl.get("low", kl["close"])),
                    "close": float(kl["close"]),
                }
    total_base = 0.0
    total_tight_fq = 0.0
    min_stop, max_stop = 0.005, 0.04
    per_pid_base = {}
    for p in positions:
        fut = [b for (s, t), b in sorted(kmap.items()) if s == p["symbol"] and t > p["entry_time"]]
        s0 = simulate_exit(side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"], stop_pct=p["stop_pct"],
                           bars=fut, profile="legacy", fill_assumption="paper_stop_exact_legacy_order", admin_followup_bars=32)
        total_base += s0["admin_net_full"]
        per_pid_base[p["position_id"]] = s0["admin_net_full"]
    cj = json.loads((root / C_JSON_REL).read_text(encoding="utf-8"))
    ref_base = float(cj["counterfactual_scenarios_W_all"]["stop_tight_0_75x__fixed_quantity"]["baseline_sum"])
    return {
        "logs_15m_source": "local logs/2026-12,2027-01/*/decisions.jsonl kline (15m open-aligned)",
        "logs_15m_baseline_admin_net_sum": total_base,
        "c_json_reference_baseline_sum": ref_base,
        "abs_diff_vs_c_json_baseline_sum": abs(round(total_base, 4) - ref_base),
        "per_position_base_net": per_pid_base,
    }


CSV_FIELDS = [
    "row_group", "variant", "stop_mult", "sizing_mode", "fill_stress_mode", "arm",
    "position_id", "symbol", "side", "entry_time", "entry_price", "initial_quantity", "stop_pct",
    "closed", "exit_ts", "exit_reason", "hold_bars",
    "net", "admin_net_full", "net_full_all_legs", "paired_net_diff_vs_control",
    "mfe_usdt", "mae_usdt", "mfe_r", "mae_r",
    "trigger_count", "stop_trigger_count", "fill_event_count", "fill_failure_rate",
    "intended_exit_order_count", "unfilled_intent_count",
    "dual_touch_15m_bar_count", "same_bar_tp_and_sl_bar_count",
    "ambiguity", "ambiguity_reason_codes", "ambiguous_1m_bar_count",
    "intrabar_path_source", "missing_1m_bar_count", "net_bracket_min", "net_bracket_max",
    "stop_provenance", "last_trigger_time", "last_order_submit_time", "last_fill_time",
    "last_trigger_price", "last_order_submit_price", "last_decision_price", "last_mark_price",
    "last_fill_price", "last_fill_vwap", "last_fill_quantity", "last_requested_quantity",
    "last_remaining_quantity", "last_partial_fill", "reason_code", "events_json",
    "series_key",
]


def _event_row(**kw: Any) -> dict[str, Any]:
    row = {k: "" for k in CSV_FIELDS}
    row.update(kw)
    rg = row.get("row_group")
    if rg == "main_variant":
        row["series_key"] = f"main|{row['variant']}"
    elif rg == "stop_width_stress":
        row["series_key"] = f"stop_width|{row['arm']}|{float(row['stop_mult'])}|{row['variant']}"
    else:
        row["series_key"] = f"{rg}|{row.get('variant')}"
    return row


def _fill_event_columns(row: dict[str, Any], res: Mapping[str, Any], reason_code: str) -> None:
    evs = res.get("execution_events") or []
    row["stop_provenance"] = evs[-1]["stop_provenance"] if evs else res.get("stop_prov", "")
    row["reason_code"] = reason_code
    row["events_json"] = json.dumps(evs, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if evs:
        last = evs[-1]
        row.update({
            "last_trigger_time": last["trigger_time"],
            "last_order_submit_time": last["order_submit_time"],
            "last_fill_time": last["fill_time"],
            "last_trigger_price": last["trigger_price"],
            "last_order_submit_price": last["order_submit_price"],
            "last_decision_price": last["decision_price"],
            "last_mark_price": last["mark_price"],
            "last_fill_price": last["fill_price"],
            "last_fill_vwap": last["fill_vwap"],
            "last_fill_quantity": last["fill_quantity"],
            "last_requested_quantity": last["requested_quantity"],
            "last_remaining_quantity": last["remaining_quantity"],
            "last_partial_fill": last["partial_fill"],
            "stop_provenance": last["stop_provenance"],
        })


def _base_row_common(p: Mapping[str, Any], res: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "position_id": p["position_id"], "symbol": p["symbol"], "side": p["side"],
        "entry_time": p["entry_time"], "entry_price": p["entry_price"],
        "initial_quantity": res["quantity"], "stop_pct": p["stop_pct"],
        "closed": res["closed"], "exit_ts": res.get("exit_ts"), "exit_reason": res.get("exit_reason"), "hold_bars": res["hold_bars"],
        "net": res["net"], "admin_net_full": res["admin_net_full"], "net_full_all_legs": res["net_full_all_legs"],
        "mfe_usdt": res["mfe_usdt"], "mae_usdt": res["mae_usdt"], "mfe_r": res["mfe_r"], "mae_r": res["mae_r"],
        "trigger_count": res["trigger_count"], "stop_trigger_count": res["stop_trigger_count"],
        "fill_event_count": res["fill_event_count"], "fill_failure_rate": res.get("fill_failure_rate"),
        "intended_exit_order_count": res["intended_exit_order_count"], "unfilled_intent_count": res["unfilled_intent_count"],
        "dual_touch_15m_bar_count": res.get("dual_touch_15m_bar_count"), "same_bar_tp_and_sl_bar_count": res.get("same_bar_tp_and_sl_bar_count"),
        "ambiguity": res.get("ambiguity", False),
        "ambiguity_reason_codes": ";".join(res.get("ambiguity_reason_codes") or []),
        "ambiguous_1m_bar_count": res.get("ambiguous_1m_bar_count"),
        "intrabar_path_source": res.get("intrabar_path_source"),
        "missing_1m_bar_count": res.get("missing_1m_bar_count"),
        "net_bracket_min": res.get("net_bracket_min"), "net_bracket_max": res.get("net_bracket_max"),
    }


def run_fill_model_stress(
    root: Path | str = ROOT,
    *,
    prereg_path: Path | str | None = None,
    offline: bool = True,
    write_outputs: bool = True,
    out_json_path: Path | str | None = None,
    out_csv_path: Path | str | None = None,
) -> dict[str, Any]:
    if not offline:
        raise ValueError("fill_model_stress is offline-only")
    root = Path(root).resolve()
    pp = Path(prereg_path) if prereg_path is not None else root / PREREG_REL
    prereg, prereg_info = load_and_verify_prereg(pp, computed_at_utc=now_utc_iso(), require_before_compute=True)
    fpr = prereg["fill_stress"]

    kc = load_klines_1m_cache(root, offline=True)
    fcache_summary = load_funding_cache_summary(root)
    positions = kc["positions"]
    assert len(positions) == 23
    base_prov = kc["baseline_crosscheck_provenance"]

    # 检查固定入场仓位与 C-JSON 一致（只读）
    cj = json.loads((root / C_JSON_REL).read_text(encoding="utf-8"))
    crows_by_pid = {r["position_id"]: r for r in cj["rows_W_all"]}
    assert {p["position_id"] for p in positions} == set(crows_by_pid) and len(crows_by_pid) == 23

    agg15 = {sym: aggregate_1m_to_15m(bars) for sym, bars in kc["bars_by_symbol"].items()}
    bars15_by_pid = {}
    bars1m_by_sym = {s: {int(b["t"]): b for b in bars} for s, bars in kc["bars_by_symbol"].items()}

    code_facts = collect_code_facts(root)
    exit_sim_diff = code_facts["exit_sim_diff_vs_sealed_9814ae6"]
    assert exit_sim_diff == ""

    # 主 variant 结果
    main_results: dict[str, list[dict[str, Any]]] = {v: [] for v in MAIN_VARIANT_NAMES}
    base_parity_rows = []
    tp_parity_rows = []
    h4_cand_results_by_order: dict[str, list[dict[str, Any]]] = {o: [] for o in fpr["sensitivity_sign_flip_rule"]["reasonable_orders"]}
    ctrl_results_for_orders: dict[str, list[dict[str, Any]]] = {o: [] for o in fpr["sensitivity_sign_flip_rule"]["reasonable_orders"]}
    # 用于跨合理顺序 0.75x/1.25x 候选敏感性（fixed_quantity）
    mult_order_results: dict[str, dict[str, list[dict[str, Any]]]] = {
        "0.75": {o: [] for o in fpr["sensitivity_sign_flip_rule"]["reasonable_orders"]},
        "1.25": {o: [] for o in fpr["sensitivity_sign_flip_rule"]["reasonable_orders"]},
    }

    base_nets_by_pid: dict[str, float] = {}
    all_res_for_invariant: list[Mapping[str, Any]] = []
    one_m_pair_meta_by_pid: dict[str, dict[str, Any]] = {}

    for p in positions:
        sym = p["symbol"]
        fut15 = [b for b in agg15[sym] if b["timestamp"] > p["entry_time"]]
        bars15_by_pid[p["position_id"]] = fut15
        common_kw = dict(
            side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"], stop_pct=p["stop_pct"],
            bars=fut15, profile="legacy", admin_followup_bars=32,
        )
        rb = replay_position(**common_kw, order_mode="legacy_stop_first", stop_gap_hypothesis="exact_stop")
        sb = simulate_exit(side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"], stop_pct=p["stop_pct"],
                           bars=fut15, profile="legacy", fill_assumption="paper_stop_exact_legacy_order", admin_followup_bars=32)
        d_admin_b = abs(rb["admin_net_full"] - sb["admin_net_full"])
        d_nat_b = abs(rb["net_full_all_legs"] - sb["net_full_all_legs"])
        base_parity_rows.append((p["position_id"], max(d_admin_b, d_nat_b)))
        base_nets_by_pid[p["position_id"]] = rb["admin_net_full"]

        r1m_pair = replay_1m_path_pair(
            side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"], stop_pct=p["stop_pct"],
            bars_15m=fut15, bars_1m=[b for b in kc["bars_by_symbol"][sym] if int(fut15[0]["timestamp"]) <= b["t"] < int(fut15[0]["timestamp"]) + 32 * 900],
            admin_followup_bars=32,
        )
        sub_a, sub_b = r1m_pair["sub_stop_first"], r1m_pair["sub_tp_first"]
        pair_extra = {
            "ambiguity": r1m_pair["ambiguity"],
            "ambiguity_reason_codes": sorted(set(sub_a["ambiguity_reason_codes"] + sub_b["ambiguity_reason_codes"])),
            "ambiguous_1m_bar_count": r1m_pair["ambiguous_1m_bar_count"],
            "intrabar_path_source": r1m_pair["intrabar_path_source"],
            "missing_1m_bar_count": r1m_pair["missing_1m_bar_count"],
            "net_bracket_min": r1m_pair["net_bracket_min"],
            "net_bracket_max": r1m_pair["net_bracket_max"],
        }
        sub_a_e = dict(sub_a, **pair_extra, net=sub_a["admin_net_full"])
        sub_b_e = dict(sub_b, **pair_extra, net=sub_b["admin_net_full"])
        one_m_pair_meta_by_pid[p["position_id"]] = {
            "net_stop_first_1m": r1m_pair["net_stop_first_1m"],
            "net_tp_first_1m": r1m_pair["net_tp_first_1m"],
            "net_bracket_min": r1m_pair["net_bracket_min"],
            "net_bracket_max": r1m_pair["net_bracket_max"],
            "ambiguity": r1m_pair["ambiguity"],
            "intrabar_path_source": r1m_pair["intrabar_path_source"],
            "missing_1m_bar_count": r1m_pair["missing_1m_bar_count"],
        }

        r_stop = replay_position(**common_kw, order_mode="stop_first", stop_gap_hypothesis="open_if_gapped_else_stop")
        r_tp = replay_position(**common_kw, order_mode="tp_first", stop_gap_hypothesis="open_if_gapped_else_stop")
        s_tp = simulate_exit(side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"], stop_pct=p["stop_pct"],
                             bars=fut15, profile="legacy", fill_assumption="tp_first_and_open_gap_stress", admin_followup_bars=32)
        d_tp = max(abs(r_tp["admin_net_full"] - s_tp["admin_net_full"]), abs(r_tp["net_full_all_legs"] - s_tp["net_full_all_legs"]))
        tp_parity_rows.append((p["position_id"], d_tp))

        r_gap_ex = replay_position(**common_kw, order_mode="stop_first", stop_gap_hypothesis="exact_stop")
        r_b10 = replay_position(**common_kw, order_mode="stop_first", stop_gap_hypothesis="open_plus_extra_slippage_band", extra_slippage_bps=10.0)
        r_b25 = replay_position(**common_kw, order_mode="stop_first", stop_gap_hypothesis="open_plus_extra_slippage_band", extra_slippage_bps=25.0)

        for lst, res in (
            (main_results["paper_stop_exact_legacy_order"], rb),
            (main_results["stop_first"], r_stop),
            (main_results["tp_first"], r_tp),
            (main_results["stop_first_gap_exact_stop"], r_gap_ex),
            (main_results["stop_first_open_plus_slippage_10bps"], r_b10),
            (main_results["stop_first_open_plus_slippage_25bps"], r_b25),
            (main_results["public_1m_path_constrained"], sub_a_e),
            (main_results["public_1m_path_tp_first"], sub_b_e),
        ):
            r_en = dict(res)
            r_en["position_id"] = p["position_id"]
            r_en["symbol"] = p["symbol"]
            r_en["side"] = p["side"]
            r_en["entry_time"] = p["entry_time"]
            r_en["entry_price"] = p["entry_price"]
            r_en["stop_pct"] = p["stop_pct"]
            lst.append(r_en)
            all_res_for_invariant.append(r_en)

        # dual_order_mean 合成中点（不是可实现路径）
        mid_net = 0.5 * (r_stop["net"] + r_tp["net"])
        mid_row = {
            "position_id": p["position_id"], "symbol": p["symbol"], "side": p["side"],
            "entry_time": p["entry_time"], "entry_price": p["entry_price"], "quantity": p["quantity"],
            "stop_pct": p["stop_pct"],
            "closed": bool(r_stop["closed"] and r_tp["closed"]),
            "exit_ts": None, "exit_reason": "SYNTHETIC_MIDPOINT_NO_SINGLE_EXIT", "hold_bars": r_stop["hold_bars"],
            "net": mid_net, "admin_net_full": mid_net, "net_full_all_legs": 0.5 * (r_stop["net_full_all_legs"] + r_tp["net_full_all_legs"]),
            "mfe_usdt": 0.5 * (r_stop["mfe_usdt"] + r_tp["mfe_usdt"]),
            "mae_usdt": 0.5 * (r_stop["mae_usdt"] + r_tp["mae_usdt"]),
            "mfe_r": 0.5 * (r_stop["mfe_r"] + r_tp["mfe_r"]), "mae_r": 0.5 * (r_stop["mae_r"] + r_tp["mae_r"]),
            "trigger_count": 0, "stop_trigger_count": 0, "fill_event_count": 0,
            "fill_failure_rate": None, "intended_exit_order_count": 0, "unfilled_intent_count": 0,
            "dual_touch_15m_bar_count": rb["dual_touch_15m_bar_count"],
            "same_bar_tp_and_sl_bar_count": 0, "ambiguity": False, "ambiguity_reason_codes": ["SYNTHETIC_MIDPOINT"],
            "ambiguous_1m_bar_count": None, "intrabar_path_source": "SYNTHETIC_MEAN_OF_TWO_PATHS",
            "missing_1m_bar_count": 0, "execution_events": [], "state_transitions": [],
            "max_top_level_transitions_per_bar": 0, "one_transition_per_bar_invariant_ok": True,
            "synthetic_midpoint": True,
        }
        main_results["dual_order_mean"].append(mid_row)
        all_res_for_invariant.append(mid_row)

        # H4 method备案 early_be_1r vs legacy（描述性，非确认性 H4 裁决）
        for o, gap_h in (("paper_stop_exact_legacy_order", "exact_stop"), ("stop_first", "open_if_gapped_else_stop"), ("tp_first", "open_if_gapped_else_stop")):
            omode = "legacy_stop_first" if o == "paper_stop_exact_legacy_order" else ("stop_first" if o == "stop_first" else "tp_first")
            rc = replay_position(**common_kw, order_mode=omode, stop_gap_hypothesis=gap_h)
            rc_h4 = replay_position(side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"], stop_pct=p["stop_pct"],
                                    bars=fut15, profile="early_be_1r", admin_followup_bars=32, order_mode=omode, stop_gap_hypothesis=gap_h)
            for rr in (rc, rc_h4):
                rr["position_id"] = p["position_id"]
                rr["symbol"] = p["symbol"]
                rr["side"] = p["side"]
                rr["entry_time"] = p["entry_time"]
            ctrl_results_for_orders[o].append(rc)
            h4_cand_results_by_order[o].append(rc_h4)
            if o in ("paper_stop_exact_legacy_order", "tp_first"):
                sim_fa = "paper_stop_exact_legacy_order" if o == "paper_stop_exact_legacy_order" else "tp_first_and_open_gap_stress"
                sref = simulate_exit(side=p["side"], entry_price=p["entry_price"], quantity=p["quantity"], stop_pct=p["stop_pct"],
                                     bars=fut15, profile="early_be_1r", fill_assumption=sim_fa, admin_followup_bars=32)
                assert abs(rc_h4["admin_net_full"] - sref["admin_net_full"]) < 1e-9


    # 止损宽度 0.75x / 1.25x 压力（两种 sizing、5 种 fill stress mode，严格 position_id 配对）
    min_stop = float(fpr["stop_width_stress"]["min_stop_pct"])
    max_stop = float(fpr["stop_width_stress"]["max_stop_pct"])
    assert abs(min_stop - float(base_prov["min_stop_pct"])) < 1e-12 and abs(max_stop - float(base_prov["max_stop_pct"])) < 1e-12
    fill_stress_modes = dict(fpr["stop_width_stress"]["fill_stress_modes"])
    extra_pure_modes = {
        "stop_first_exact_stop_diagnostic": {"order_mode": "stop_first", "stop_gap_hypothesis": "exact_stop", "extra_slippage_bps": 0.0},
    }
    all_fill_modes = {**fill_stress_modes, **extra_pure_modes}

    stop_width_stress: dict[str, Any] = {}
    csv_rows: list[dict[str, Any]] = []

    # 主 variant CSV 行
    for vname in MAIN_VARIANT_NAMES:
        vs_rows = main_results[vname]
        for r in vs_rows:
            pid = r["position_id"]
            cr = _base_row_common(
                {"position_id": pid, "symbol": r["symbol"], "side": r["side"], "entry_time": r["entry_time"],
                 "entry_price": r["entry_price"], "stop_pct": r["stop_pct"]},
                r,
            )
            er = _event_row(
                row_group="main_variant", variant=vname, stop_mult=1.0, sizing_mode="fixed_quantity",
                fill_stress_mode="variant_default", arm="baseline_mult_1",
                paired_net_diff_vs_control=(r["net"] - base_nets_by_pid[pid]) if vname != "dual_order_mean" else (r["net"] - base_nets_by_pid[pid]),
                **cr,
            )
            if vname == "dual_order_mean":
                _fill_event_columns(er, {"execution_events": []}, "SYNTHETIC_MIDPOINT_OF_STOP_FIRST_AND_TP_FIRST_NOT_A_REALIZABLE_PATH")
                er["fill_failure_rate"] = ""  # 合成中点无真实撮合分母 -> 留空并说明
                er["trigger_count"] = ""
                er["stop_trigger_count"] = ""
            else:
                _fill_event_columns(er, r, ("AMBIGUOUS_1M_OR_GAP_DUAL_TOUCH_BRACKETED" if r.get("ambiguity") else "COMPUTED_DETERMINISTIC_REPLAY_PATH"))
            csv_rows.append(er)

    # 宽度压力
    for mult, tag in ((0.75, "stop_tight_0_75x"), (1.25, "stop_wide_1_25x")):
        for sizing in ("fixed_quantity", "fixed_1R_risk_scaled_qty"):
            cell_key = f"{tag}__{sizing}"
            by_fill: dict[str, Any] = {}
            clamp_count = 0
            cand_order_nets: dict[str, list[float]] = {o: [] for o in fpr["sensitivity_sign_flip_rule"]["reasonable_orders"]}
            ctrl_order_nets: dict[str, list[float]] = {o: [] for o in fpr["sensitivity_sign_flip_rule"]["reasonable_orders"]}

            for fmode, fspec in all_fill_modes.items():
                b_rows, c_rows = [], []
                for p in positions:
                    sp0 = float(p["stop_pct"])
                    sp_b = max(min_stop, min(max_stop, sp0 * 1.0))
                    sp_c = max(min_stop, min(max_stop, sp0 * float(mult)))
                    if abs(sp_c - sp0 * float(mult)) > 1e-12:
                        clamp_count += 1
                    q0 = float(p["quantity"])
                    qb = q0 if sizing == "fixed_quantity" else q0 * (sp0 / sp_b)
                    qc = q0 if sizing == "fixed_quantity" else q0 * (sp0 / sp_c)
                    fut15 = bars15_by_pid[p["position_id"]]
                    rb = replay_position(
                        side=p["side"], entry_price=p["entry_price"], quantity=qb, stop_pct=sp_b,
                        bars=fut15, profile="legacy", order_mode=fspec["order_mode"],
                        stop_gap_hypothesis=fspec["stop_gap_hypothesis"],
                        extra_slippage_bps=float(fspec["extra_slippage_bps"]), admin_followup_bars=32,
                    )
                    rc = replay_position(
                        side=p["side"], entry_price=p["entry_price"], quantity=qc, stop_pct=sp_c,
                        bars=fut15, profile="legacy", order_mode=fspec["order_mode"],
                        stop_gap_hypothesis=fspec["stop_gap_hypothesis"],
                        extra_slippage_bps=float(fspec["extra_slippage_bps"]), admin_followup_bars=32,
                    )
                    for rr, sp_used in ((rb, sp_b), (rc, sp_c)):
                        rr["position_id"] = p["position_id"]
                        rr["symbol"] = p["symbol"]
                        rr["side"] = p["side"]
                        rr["entry_time"] = p["entry_time"]
                        rr["entry_price"] = p["entry_price"]
                        rr["stop_pct_used"] = sp_used
                    b_rows.append(rb)
                    c_rows.append(rc)

                ps = _paired_summary(c_rows, b_rows)
                ps["clamped_candidate_stop_pct_count"] = clamp_count
                ps["n_unmatched_from_pairing"] = ps["unmatched_count"]
                by_fill[fmode] = ps

                # CSV 行（候选 paired_net_diff_vs_control 记录与 control 配对差）
                bnet_map = {r["position_id"]: r["net"] for r in b_rows}
                for arm_label, rows_arm, mult_arm in (("control", b_rows, 1.0), ("candidate", c_rows, float(mult))):
                    for r in rows_arm:
                        cr = _base_row_common(
                            {"position_id": r["position_id"], "symbol": r["symbol"], "side": r["side"],
                             "entry_time": r["entry_time"], "entry_price": r["entry_price"], "stop_pct": r["stop_pct_used"]},
                            r,
                        )
                        diff_v = (r["net"] - bnet_map[r["position_id"]]) if arm_label == "candidate" else 0.0
                        er = _event_row(
                            row_group="stop_width_stress", variant=f"{tag}__{sizing}__{fmode}", stop_mult=mult_arm,
                            sizing_mode=sizing, fill_stress_mode=fmode, arm=arm_label,
                            paired_net_diff_vs_control=diff_v, **cr,
                        )
                        _fill_event_columns(er, r, "STOP_WIDTH_SECOND_FILL_GAP_STRESS_PAIR")
                        csv_rows.append(er)

            # C-JSON 对应口径对照（exact_stop 且 legacy_stop_first 与 C-JSON 同口径）
            exact_cell = by_fill["exact_stop"]
            cj_ref = cj["counterfactual_scenarios_W_all"][cell_key]
            cj_crosscheck = {
                "c_json_baseline_sum_ref": cj_ref["baseline_sum"],
                "recomputed_control_net_sum": exact_cell["control_net_sum"],
                "abs_diff_control_vs_c_json": abs(round(exact_cell["control_net_sum"], 4) - float(cj_ref["baseline_sum"])),
                "c_json_candidate_sum_ref": cj_ref["candidate_sum"],
                "recomputed_candidate_net_sum": exact_cell["candidate_net_sum"],
                "abs_diff_candidate_vs_c_json": abs(round(exact_cell["candidate_net_sum"], 4) - float(cj_ref["candidate_sum"])),
            }

            # 跨合理订单（paper_stop_exact / stop_first / tp_first）候选敏感性（固定 fill 逻辑下的 order_mode 切换）
            for p in positions:
                sp0 = float(p["stop_pct"])
                sp_b = max(min_stop, min(max_stop, sp0 * 1.0))
                sp_c = max(min_stop, min(max_stop, sp0 * float(mult)))
                q0 = float(p["quantity"])
                qb = q0 if sizing == "fixed_quantity" else q0 * (sp0 / sp_b)
                qc = q0 if sizing == "fixed_quantity" else q0 * (sp0 / sp_c)
                fut15 = bars15_by_pid[p["position_id"]]
                for o in fpr["sensitivity_sign_flip_rule"]["reasonable_orders"]:
                    omode = "legacy_stop_first" if o == "paper_stop_exact_legacy_order" else o
                    gap_h = "exact_stop" if o == "paper_stop_exact_legacy_order" else "open_if_gapped_else_stop"
                    rb_o = replay_position(side=p["side"], entry_price=p["entry_price"], quantity=qb, stop_pct=sp_b,
                                           bars=fut15, profile="legacy", order_mode=omode, stop_gap_hypothesis=gap_h, admin_followup_bars=32)
                    rc_o = replay_position(side=p["side"], entry_price=p["entry_price"], quantity=qc, stop_pct=sp_c,
                                           bars=fut15, profile="legacy", order_mode=omode, stop_gap_hypothesis=gap_h, admin_followup_bars=32)
                    ctrl_order_nets[o].append(rb_o["net"])
                    cand_order_nets[o].append(rc_o["net"])
            order_sens = assess_order_sign_sensitivity(candidate_nets_by_order=cand_order_nets, control_nets_by_order=ctrl_order_nets)

            # 纯止损成交跳空压力（同一 stop_first order_mode 下 exact vs open vs band）与跨模式 sign flip
            pure_keys = ["stop_first_exact_stop_diagnostic", "stop_first_open_gap", "stop_first_gap_slip_10bps", "stop_first_gap_slip_25bps"]
            pure_diff_means = {k: by_fill[k]["paired_net_mean_diff"] for k in pure_keys}
            pure_nonzero_signs = { (1 if v > 0 else (-1 if v < 0 else 0)) for v in pure_diff_means.values() if abs(v) > 1e-12 }
            exact_vs_gap_means = {k: by_fill[k]["paired_net_mean_diff"] for k in ("exact_stop", "stop_first_open_gap", "stop_first_gap_slip_10bps", "stop_first_gap_slip_25bps")}
            all_modes_nonzero_signs = {(1 if v > 0 else (-1 if v < 0 else 0)) for v in exact_vs_gap_means.values() if abs(v) > 1e-12}
            sign_flip_gap = bool(len(pure_nonzero_signs) > 1)
            sign_flip_exact_vs_gap = bool(len(all_modes_nonzero_signs) > 1)

            stop_width_stress[cell_key] = {
                "mult": float(mult), "sizing_mode": sizing,
                "paired_n": exact_cell["paired_n"],
                "pairing_closure_n": exact_cell["pairing_closure_n"],
                "paired_position_ids_match_control": exact_cell["paired_position_ids_match_control"],
                "unmatched_count": max(c["unmatched_count"] for c in by_fill.values()),
                "min_stop_clamp": min_stop, "max_stop_clamp": max_stop,
                "clamped_candidate_stop_pct_count": clamp_count,
                "by_fill_stress": by_fill,
                "c_json_crosscheck_exact_stop": cj_crosscheck,
                "reasonable_order_sensitivity": order_sens,
                "second_fill_gap_stress_summary": {
                    "pure_stop_first_order_controlled_paired_mean_diff_by_mode": pure_diff_means,
                    "prereg_exact_and_gap_modes_paired_mean_diff": exact_vs_gap_means,
                    "pure_order_controlled_gap_sign_flip": sign_flip_gap,
                    "sign_flips_including_exact_legacy_order_mode": sign_flip_exact_vs_gap,
                    "stop_width_sign_flips_between_exact_and_gap_fill_stress": sign_flip_exact_vs_gap,
                    "tight_stop_sign_flips_between_exact_and_gap_fill_stress": sign_flip_exact_vs_gap,
                    "conclusion_robustness": "NOT_ESTABLISHED" if sign_flip_exact_vs_gap else "NO_SIGN_FLIP",
                    "note": "exact_stop uses legacy stop-first-before-TP order (C-JSON baseline order); pure_stop_first_order_controlled holds stop_first order fixed to isolate fill price gap effect only. Both reported transparently.",
                },
            }

    # H4 方法备案汇总（非确认性 H4）
    h4_sens_cand = {o: h4_cand_results_by_order[o] for o in h4_cand_results_by_order}
    h4_sens_ctrl = {o: ctrl_results_for_orders[o] for o in ctrl_results_for_orders}
    h4_order_sens = assess_order_sign_sensitivity(
        candidate_nets_by_order={o: [r["net"] for r in rows] for o, rows in h4_sens_cand.items()},
        control_nets_by_order={o: [r["net"] for r in rows] for o, rows in h4_sens_ctrl.items()},
    )
    h4_pair_by_order = {
        o: _paired_summary(h4_cand_results_by_order[o], ctrl_results_for_orders[o])
        for o in h4_cand_results_by_order
    }
    # 双序差方向（stop_first 与 tp_first 之间差值偏向 control 还是 candidate）
    d_sf_cand = h4_pair_by_order["stop_first"]["paired_net_mean_diff"]
    d_tf_cand = h4_pair_by_order["tp_first"]["paired_net_mean_diff"]
    direction_diff = d_sf_cand - d_tf_cand

    # 0.75 / 1.25 双序对 control vs candidate 影响（fixed_quantity）
    width_dual_order = {}
    for mult_key, label in (("0.75", "stop_tight_0_75x"), ("1.25", "stop_wide_1_25x")):
        # 使用 stop_width_stress 中已有配对与 sensitivity 结果
        cell = stop_width_stress[f"{label}__fixed_quantity"]
        width_dual_order[mult_key] = {
            "reasonable_order_sensitivity": cell["reasonable_order_sensitivity"],
        }

    # 1m 路径覆盖与歧义汇总（独立按持仓持有区间与32bar随访窗核算）
    cov_rows = []
    for p in positions:
        bmap = bars1m_by_sym[p["symbol"]]
        t_start = (int(p["entry_time"]) // 60) * 60
        # 持有到模拟自然退出所在 15m bar 结束
        r_base_rows = [r for r in main_results["paper_stop_exact_legacy_order"] if r["position_id"] == p["position_id"]][0]
        hold_end_s = (int(r_base_rows["exit_ts"]) if r_base_rows["exit_ts"] is not None else int(p["close_ts"])) + 900
        exp_t = list(range(t_start, max(t_start, hold_end_s), 60))
        present = sum(1 for t in exp_t if t in bmap)
        missing = len(exp_t) - present
        meta1 = one_m_pair_meta_by_pid[p["position_id"]]
        cov_rows.append({
            "position_id": p["position_id"], "symbol": p["symbol"],
            "expected_1m_bars_in_holding_window": len(exp_t), "present_1m_bars_in_holding_window": present,
            "missing_1m_bars_in_holding_window": missing,
            "coverage_fraction": (present / len(exp_t) if exp_t else 1.0),
            "sim_missing_1m_bar_count_visited": meta1["missing_1m_bar_count"],
        })
    amb_pos_count = sum(1 for m in one_m_pair_meta_by_pid.values() if m["ambiguity"])
    path1m_summary = {
        "positions_checked_n": 23,
        "holding_window_1m_coverage_fraction_mean": sum(c["coverage_fraction"] for c in cov_rows) / len(cov_rows),
        "holding_window_min_coverage_fraction": min(c["coverage_fraction"] for c in cov_rows),
        "missing_1m_bar_count_holding_windows_total": sum(c["missing_1m_bars_in_holding_window"] for c in cov_rows),
        "positions_with_1m_gap_fallback_count": sum(1 for m in one_m_pair_meta_by_pid.values() if m["intrabar_path_source"] == "15M_ONLY_1M_GAP"),
        "dual_touch_15m_bar_count_baseline_visited_sum": _summarize_rows(main_results["paper_stop_exact_legacy_order"])["dual_touch_15m_bar_count"],
        "dual_touch_15m_bar_count_1m_path_sum": sum(main_results["public_1m_path_constrained"][i]["dual_touch_15m_bar_count"] for i in range(len(positions))),
        "ambiguous_1m_bar_count_total": sum(main_results["public_1m_path_constrained"][i]["ambiguous_1m_bar_count"] for i in range(len(positions))),
        "ambiguity_position_count": amb_pos_count,
        "net_bracket_min_sum_usdt": sum(m["net_bracket_min"] for m in one_m_pair_meta_by_pid.values()),
        "net_bracket_max_sum_usdt": sum(m["net_bracket_max"] for m in one_m_pair_meta_by_pid.values()),
        "mean_abs_bracket_width_usdt": sum(abs(m["net_bracket_max"] - m["net_bracket_min"]) for m in one_m_pair_meta_by_pid.values()) / len(positions),
        "mean_net_1m_stop_first": sum(m["net_stop_first_1m"] for m in one_m_pair_meta_by_pid.values()) / len(positions),
        "mean_net_1m_tp_first": sum(m["net_tp_first_1m"] for m in one_m_pair_meta_by_pid.values()) / len(positions),
        "per_position_coverage": cov_rows,
    }

    variant_summaries = {}
    base_summary = _summarize_rows(main_results["paper_stop_exact_legacy_order"])
    for vname in MAIN_VARIANT_NAMES:
        s = _summarize_rows(main_results[vname])
        s["paired_vs_paper_stop_exact_baseline"] = _paired_summary(main_results[vname], main_results["paper_stop_exact_legacy_order"])
        s["reason_code"] = (
            "SYNTHETIC_MIDPOINT_NOT_REALIZABLE_PATH" if vname == "dual_order_mean"
            else ("1M_PATH_WITH_AMBIGUITY_BRACKETED" if s["ambiguity_position_count"] > 0 else "OFFLINE_SIMULATED_NET_AFTER_CONSTANT_FEE_SLIPPAGE_MODEL")
        )
        s["cost_basis_label"] = "sim_net_after_fee_model (fee 5bps + slippage 5bps per side constant model; MODELLED_NOT_OBSERVED)"
        variant_summaries[vname] = s

    logs_cross = aggregate_and_summarize_c_json_parity(root, positions)

    base_parity_max = max(d for _, d in base_parity_rows) if base_parity_rows else None
    tp_parity_max = max(d for _, d in tp_parity_rows) if tp_parity_rows else None
    base_mismatches = sum(1 for _, d in base_parity_rows if d >= 1e-9)
    tp_mismatches = sum(1 for _, d in tp_parity_rows if d >= 1e-9)
    one_tr_overall = all(r["one_transition_per_bar_invariant_ok"] and r["max_top_level_transitions_per_bar"] <= 1 for r in all_res_for_invariant)

    all_matched_ok = all(
        c["paired_position_ids_match_control"] and c["paired_n"] == 23 and c["unmatched_count"] == 0
        for cell in stop_width_stress.values() for c in cell["by_fill_stress"].values()
    )
    p075_n = stop_width_stress["stop_tight_0_75x__fixed_quantity"]["paired_n"]
    p125_n = stop_width_stress["stop_wide_1_25x__fixed_quantity"]["paired_n"]
    status_ok = bool(
        base_mismatches == 0 and tp_mismatches == 0 and one_tr_overall
        and prereg_info["prereg_locked_before_compute"] and all_matched_ok
        and p075_n == 23 and p125_n == 23 and exit_sim_diff == ""
    )

    report = {
        "module_version": MODULE_VERSION,
        "computed_at_utc": prereg_info["computed_at_utc"],
        "status": "PASS" if status_ok else "FAIL",
        "status_semantics": "engineering/compute integrity status only (parity, invariants, pairing closure, prereg binding) — NOT strategy profitability or live approval",
        "execution_scope": "OFFLINE_DESCRIPTIVE_FILL_STRESS_ON_ALREADY_OBSERVED_W_ALL_PLUS_METHOD_BEIFA_H4_NOT_RUN",
        "strategy_verdict": "NO_GO",
        "live_permission": "NO_GO",
        "formal_h1_h4_h5_status": "NOT_RUN",
        "h4_method_beifa_label": "DESCRIPTIVE_METHOD_ONLY_NOT_CONFIRMATORY_H4_VERDICT",
        "prereg": prereg_info,
        "prereg_sha256": prereg_info["prereg_sha256"],
        "cache_provenance": {
            "klines_1m_path": KLINES_1M_REL,
            "klines_1m_file_sha256": sha256_file(root / KLINES_1M_REL),
            "klines_1m_payload_sha256": kc["payload_sha256"],
            "klines_1m_fetched_at_utc": kc["fetched_at_utc"],
            "klines_1m_bar_row_count": kc["bar_row_count"],
            "klines_1m_symbols": kc["symbols"],
            "klines_1m_coverage": kc["coverage"]["unit"],
            "klines_source_urls_count": len(kc["source_urls"]),
            "funding": fcache_summary,
            "offline_guarantee": "compute and tests read only local frozen caches/logs/read-only JSONs; network sockets blocked in test suite; missing cache raises FileNotFoundError",
            "per_request_response_sha256_n": len(kc["per_request_response_sha256"]),
        },
        "code_facts": code_facts,
        "exit_sim_py_diff_vs_9814ae6_empty": (exit_sim_diff == ""),
        "ledger_baseline_reference": {
            "n": len(positions),
            "net_pnl_full_sum_ledger": sum(p["c_json_net_pnl_full"] for p in positions),
            "net_pnl_full_sum_ledger_exact": base_prov["ledger_legs_net_pnl_full_sum_exact"],
            "net_pnl_full_mean_ledger": sum(p["c_json_net_pnl_full"] for p in positions) / len(positions),
            "sim_baseline_net_sum_label": "sim_net_after_fee_model (not ledger net_pnl_full; simulator omits Q3/Q4 defensive overlays — see C-JSON simulator_vs_book_calibration)",
            "sim_baseline_net_sum": base_summary["net_pnl_sum"],
            "sim_baseline_net_mean": base_summary["net_pnl_mean"],
            "note": "ledger net_pnl_full (-62.7701) vs fixed-entry legacy simulator baseline (-61.3970) difference reflects simulator scope & fixed admin32 convention, not an error",
        },
        "c_json_and_logs_crosscheck": logs_cross,
        "bar_source_15m_aggregation": {
            "rule": "15 contiguous frozen 1m bars per 900s bucket; no fabricated bars",
            "agg_15m_bar_count_by_symbol": {s: len(b) for s, b in agg15.items()},
            "min_post_entry_15m_bars_available": min(len(v) for v in bars15_by_pid.values()),
        },
        "baseline_parity": {
            "reference": "scripts/analysis/opt20261226/exit_sim.py simulate_exit (read-only import, file sha unchanged)",
            "tolerance": 1e-9,
            "baseline_parity_n": len(base_parity_rows),
            "baseline_parity_check_count": len(base_parity_rows),
            "baseline_parity_mismatch_count": base_mismatches,
            "tp_first_parity_check_count": len(tp_parity_rows),
            "parity_check_count": len(base_parity_rows) + len(tp_parity_rows),
            "parity_mismatch_count": base_mismatches + tp_mismatches,
            "parity_mismatch_count_semantics": "total mismatches across BOTH parity checks = baseline_parity_mismatch_count + tp_first_parity_mismatch_count (real data both 0)",
            "max_abs_diff_baseline": base_parity_max,
            "tp_first_parity_n": len(tp_parity_rows),
            "tp_first_parity_mismatch_count": tp_mismatches,
            "tp_first_max_abs_diff": tp_parity_max,
            "per_position_baseline_max_abs_diff": {pid: d for pid, d in base_parity_rows},
        },
        "state_machine_invariant": {
            "rule": fpr["state_machine_rule"]["top_level_state_definition"],
            "max_top_level_transitions_per_bar_allowed": 1,
            "max_top_level_transitions_per_bar_observed": max((r["max_top_level_transitions_per_bar"] for r in all_res_for_invariant), default=0),
            "same_bar_multi_leg_events_explicit_in_csv": True,
            "dual_order_mean_synthetic_exempt_from_real_events": True,
        },
        "one_transition_per_bar_invariant_ok": one_tr_overall,
        "variant_summaries": variant_summaries,
        "intrabar_1m_summary": path1m_summary,
        "dual_order_control_vs_candidate": {
            "h4_early_be_1r_method_only": {
                "interpretation_tag": "DESCRIPTIVE_METHOD_ONLY_NOT_CONFIRMATORY_H4_VERDICT",
                "paired_by_reasonable_order": h4_pair_by_order,
                "sensitivity": h4_order_sens,
                "dual_order_direction_numeric": {
                    "paired_mean_diff_stop_first": d_sf_cand,
                    "paired_mean_diff_tp_first": d_tf_cand,
                    "diff_stop_first_minus_tp_first_of_paired_mean_diff": direction_diff,
                    "interpretation": "正值表示 stop_first 相对 tp_first 更偏向 candidate（early_be_1r）净额，负值表示更偏向 control（legacy）",
                    "dual_order_bias_label": ("FAVORS_CANDIDATE_IN_STOP_FIRST_RELATIVE_TO_TP_FIRST" if direction_diff > 0 else ("FAVORS_CONTROL_IN_STOP_FIRST_RELATIVE_TO_TP_FIRST" if direction_diff < 0 else "NEUTRAL_EQUAL")),
                },
            },
            "stop_width_0_75x_1_25x_vs_1_0x": width_dual_order,
        },
        "fill_sensitivity_verdict": (
            "NOT_ESTABLISHED" if (h4_order_sens["sign_flip_observed"] or any(v["reasonable_order_sensitivity"]["sign_flip_observed"] for v in width_dual_order.values()) or stop_width_stress["stop_tight_0_75x__fixed_quantity"]["second_fill_gap_stress_summary"]["sign_flips_including_exact_legacy_order_mode"]) else "NO_SIGN_FLIP_ON_TESTED_COMPARISONS"
        ),
        "conclusion_robustness": (
            "NOT_ESTABLISHED" if (h4_order_sens["sign_flip_observed"] or any(v["reasonable_order_sensitivity"]["sign_flip_observed"] for v in width_dual_order.values())) else "NO_SIGN_FLIP_ACROSS_REASONABLE_ORDERS"
        ),
        "sensitivity_sign_flip_rule": fpr["sensitivity_sign_flip_rule"],
        "stop_0_75x_paired_n": p075_n,
        "stop_1_25x_paired_n": p125_n,
        "pairing_closure_n": 23 if (p075_n == 23 and p125_n == 23 and all_matched_ok) else 0,
        "paired_position_ids_match_control": all_matched_ok,
        "unmatched_count": 0 if all_matched_ok else None,
        "stop_width_stress": stop_width_stress,
        "tight_stop_0_75x_second_fill_gap_stress": {
            "fixed_quantity": stop_width_stress["stop_tight_0_75x__fixed_quantity"]["second_fill_gap_stress_summary"],
            "fixed_1R_risk_scaled_qty": stop_width_stress["stop_tight_0_75x__fixed_1R_risk_scaled_qty"]["second_fill_gap_stress_summary"],
            "left_tail_5pct_diff_fixed_quantity_exact_stop": stop_width_stress["stop_tight_0_75x__fixed_quantity"]["by_fill_stress"]["exact_stop"]["left_tail_5pct_diff"],
            "min_single_trade_diff_fixed_quantity_exact_stop": stop_width_stress["stop_tight_0_75x__fixed_quantity"]["by_fill_stress"]["exact_stop"]["min_single_trade_paired_diff"],
            "clamped_note": "0.75x stop widths are clamped by min_stop_pct=0.005 on 20 of 23 positions, so fixed_quantity 0.75x differs from 1.0x control on only 3 unclamped positions.",
        },
        "csv_artifact": {
            "path": FILL_CSV_REL,
            "row_count": len(csv_rows),
            "columns": CSV_FIELDS,
            "schema_notes": {
                "row_group": "main_variant (9 variants x 23 = 207 rows, mult=1.0 fixed_quantity) | stop_width_stress (mult in 0.75/1.25 x 2 sizing x 5 fill modes x 2 arms x 23)",
                "series_key": "safe groupby key appended at end of schema: main|{variant} or stop_width|{arm}|{stop_mult_float}|{variant} (never mixes control and candidate arms)",
                "net": "primary sim net after constant fee/slippage model = admin_net_full (32-bar admin endpoint; all 23 close naturally so equals net_full_all_legs on main 15m paths); dual_order_mean row net = arithmetic midpoint net of stop_first & tp_first",
                "paired_net_diff_vs_control": "on candidate stop_width rows = candidate net - control net on identical position_id/sizing/fill_mode (control rows carry 0.0 structural zero as self-minus-self); on main_variant rows = variant net - baseline net",
                "null_encoding": "empty CSV cell represents Python None/null; reason_code explains nulls (e.g. dual_order_mean synthetic path has no single execution event list)",
                "events_json": "compact JSON array of full per-leg execution event dicts with trigger/order_submit/fill/decision/mark prices and quantities",
            },
        },
    }

    if write_outputs:
        jp = Path(out_json_path) if out_json_path is not None else root / FILL_JSON_REL
        cp = Path(out_csv_path) if out_csv_path is not None else root / FILL_CSV_REL
        cp.parent.mkdir(parents=True, exist_ok=True)
        with open(cp, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n", extrasaction="ignore")
            writer.writeheader()
            for r in csv_rows:
                writer.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in CSV_FIELDS})
        report["csv_artifact"]["csv_file_sha256"] = sha256_file(cp)
        write_json_lf(jp, report)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Offline fill model stress on frozen caches")
    p.add_argument("--root", default=str(ROOT))
    p.add_argument("--prereg", default=None)
    args = p.parse_args(argv)
    rep = run_fill_model_stress(args.root, prereg_path=args.prereg, write_outputs=True)
    print(json.dumps({
        "status": rep["status"],
        "stop_0_75x_paired_n": rep["stop_0_75x_paired_n"],
        "stop_1_25x_paired_n": rep["stop_1_25x_paired_n"],
        "baseline_parity_mismatches": rep["baseline_parity"]["parity_mismatch_count"],
        "fill_sensitivity_verdict": rep["fill_sensitivity_verdict"],
        "conclusion_robustness": rep["conclusion_robustness"],
        "ambiguity_position_count": rep["intrabar_1m_summary"]["ambiguity_position_count"],
        "csv_rows": rep["csv_artifact"]["row_count"],
    }, ensure_ascii=False, indent=2))
    return 0 if rep["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
