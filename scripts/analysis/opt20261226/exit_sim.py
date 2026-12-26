"""离线共享路径出场模拟器（固定入场、固定费用、可切换 intrabar 成交假设）。

用途（任务书 2026-12-26）：
- item 110–115：纸面撮合按 stop_price 成交且不模拟跳空穿价；同 bar 先止损还是先 TP、
  TP 后新保本止损当 bar 是否重查，都有路径不确定性。本模拟器把这两组假设做成显式参数，
  离线诊断**同时**跑 `legacy_paper` 与 `tp_first_gap_aware` 两套假设，绝不只报一种。
- item 414–421：H4 出场候选必须共享同一批入场（symbol/side/entry_price/quantity/stop_pct）、
  同一条价格路径与同一成本口径，只有出场规则可变。

本模块只用于离线/影子研究，不修改 `PaperTradingLedger` 的生产行为。
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from src.observability.exit_spec import CANONICAL_EXIT_SPEC

FEE_BPS = 5.0
SLIPPAGE_BPS = 5.0
# 必须与生产 PaperExitConfig 默认（CANONICAL_EXIT_SPEC）完全一致：
# H4 预注册要求 early_be_1r 除 early_breakeven_enabled/trigger_r 外"其余与 legacy 完全一致"。
TP_LEVELS_DEFAULT = tuple(CANONICAL_EXIT_SPEC.tp_levels)
TP_FRACTIONS_DEFAULT = tuple(CANONICAL_EXIT_SPEC.tp_fractions)

#: 出场规则参数（全部来自现有配置/规范或预注册常量，不允许临时杜撰阈值扫描当主假设）。
EXIT_PROFILES: dict[str, dict[str, Any]] = {
    "legacy": {
        "mode": "legacy",
        "trend_trigger_r": 1.5,
        "trailing_r_mult": 1.0,
        "early_breakeven_enabled": False,
        "early_breakeven_trigger_r": 1.0,
        "cost_breakeven_buffer_mult": 0.5,
        "cost_timeout_bars": 8,
        "max_hold_bars": 32,
        "tp_levels": TP_LEVELS_DEFAULT,
        "tp_fractions": TP_FRACTIONS_DEFAULT,
        "be_buffer": 0.001,
    },
    # 现有 trend_capture 规则（与 paper_trading._apply_post_tp_stop 对应）
    "trend_capture": {
        "mode": "trend_capture",
        "trend_trigger_r": 1.5,
        "trailing_r_mult": 1.0,
        "early_breakeven_enabled": False,
        "early_breakeven_trigger_r": 1.0,
        "cost_breakeven_buffer_mult": 0.5,
        "cost_timeout_bars": 8,
        "max_hold_bars": 32,
        "tp_levels": TP_LEVELS_DEFAULT,
        "tp_fractions": TP_FRACTIONS_DEFAULT,
        "be_buffer": 0.001,
    },
    # 唯一确认性保本变体（来自既有 PaperExitConfig.early_breakeven 机制，参数取既有默认 1.0R）：
    # 仅把「未触发 TP 时的保本触发」打开，不动止损宽度/超时/其他参数。
    "early_be_1r": {
        "mode": "legacy",
        "trend_trigger_r": 1.5,
        "trailing_r_mult": 1.0,
        "early_breakeven_enabled": True,
        "early_breakeven_trigger_r": 1.0,
        "cost_breakeven_buffer_mult": 0.5,
        "cost_timeout_bars": 8,
        "max_hold_bars": 32,
        "tp_levels": TP_LEVELS_DEFAULT,
        "tp_fractions": TP_FRACTIONS_DEFAULT,
        "be_buffer": 0.001,
    },
}

#: 两种预注册 intrabar / 成交假设（item 114–115：不得只报一种 OHLC 顺序假设）。
FILL_ASSUMPTIONS = (
    "paper_stop_exact_legacy_order",       # 纸面口径：先判旧止损再判 TP，成交价恒为 stop_price
    "tp_first_and_open_gap_stress",        # 敏感性：同 bar 先 TP 再查新止损 + 跳空按 bar open 穿价成交
)


def _f(v: Any) -> float:
    return float(v)


def _gross(side: str, entry: float, exit_p: float, qty: float) -> float:
    return (entry - exit_p) * qty if side == "SHORT" else (exit_p - entry) * qty


def _be_price(entry: float, side: str, buf: float) -> float:
    return entry * (1.0 + buf) if side == "LONG" else entry * (1.0 - buf)


def simulate_exit(
    *,
    side: str,
    entry_price: float,
    quantity: float,
    stop_pct: float,
    bars: Sequence[Mapping[str, Any]],
    profile: str | Mapping[str, Any] = "legacy",
    fill_assumption: str = "paper_stop_exact_legacy_order",
    entry_bar_ts: int | None = None,
    admin_followup_bars: int | None = None,
) -> dict[str, Any]:
    """从入场后开始逐根推进（`bars` 必须是入场**之后**的 15m bar，按开盘时间升序）。

    `entry_price`/`quantity` 已确定，不再重算入场；`stop_pct` 为初始止损比例。
    若传 `admin_followup_bars`（预注册固定行政随访 bar 数，如 32 根=8h），到达该 bar 后
    若仓位仍未自然结束，则在该 bar close 按 mark-to-market **假设全部平仓并扣平仓双边成本**
    作为行政终点净值（主终点）；自然闭合结果另列 `natural_net_full` 供敏感性对照。
    返回所有 REDUCE+CLOSE 全腿聚合值与逐腿明细。
    """
    if fill_assumption not in FILL_ASSUMPTIONS:
        raise ValueError(f"未知 fill_assumption {fill_assumption!r}")
    cfg = dict(EXIT_PROFILES[profile] if isinstance(profile, str) else profile)
    if stop_pct <= 0 or entry_price <= 0 or quantity <= 0:
        raise ValueError("entry_price/quantity/stop_pct 必须为正")

    side = side.upper()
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
    mfe_r = 0.0
    hold_bars = 0
    legs: list[dict[str, Any]] = []
    closed = False
    exit_ts = None
    exit_reason = None
    early_be_triggers = 0

    entry_cost_total = entry_price * quantity * (FEE_BPS + SLIPPAGE_BPS) / 10000.0

    def close_part(ts: int, price: float, frac: float, reason: str, prov: str) -> None:
        nonlocal rem_frac, closed, exit_ts, exit_reason
        q = quantity * frac
        gross = _gross(side, entry_price, price, q)
        exit_notional = abs(q * price)
        fee_s = exit_notional * FEE_BPS / 10000.0
        slip_s = exit_notional * SLIPPAGE_BPS / 10000.0
        entry_share = entry_cost_total * frac
        nf = gross - fee_s - slip_s - entry_share
        rem_frac = round(max(0.0, rem_frac - frac), 10)
        legs.append({
            "ts": int(ts), "event": "PAPER_CLOSE" if rem_frac <= 0 else "PAPER_REDUCE",
            "reason": reason, "stop_provenance": prov, "price": float(price),
            "fraction": float(frac), "quantity": q, "gross": gross,
            "cost": entry_share + fee_s + slip_s, "net_pnl_full": nf,
        })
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

    stop_prov = "INITIAL"
    tp_first = fill_assumption == "tp_first_and_open_gap_stress"

    for bar in bars:
        if closed:
            break
        if admin_followup_bars is not None and hold_bars >= int(admin_followup_bars):
            # 固定行政随访时点：强制假设平仓（mark-to-market 含假设平仓成本）
            break
        ts = int(bar["timestamp"])
        o, h, l, c = _f(bar["open"]), _f(bar["high"]), _f(bar["low"]), _f(bar["close"])
        hold_bars += 1
        best_price = max(best_price, h) if side == "LONG" else min(best_price, l)
        mfe_r = max(mfe_r, abs(best_price - entry_price) / risk_dist)

        # 未 TP 时的 early breakeven（仅 trend_capture/early_be 配置开启）
        if cfg["early_breakeven_enabled"] and not tp_consumed and mfe_r >= float(cfg["early_breakeven_trigger_r"]):
            be = _be_price(entry_price, side, float(cfg["be_buffer"]))
            new_s = max(stop_price, be) if side == "LONG" else min(stop_price, be)
            if new_s != stop_price:
                stop_price = new_s
                stop_prov = "EARLY_BREAKEVEN"
                early_be_triggers += 1

        if tp_consumed:
            apply_be_or_trail("POST_TP", ts)

        def check_stop() -> bool:
            nonlocal closed
            hit = (l <= stop_price) if side == "LONG" else (h >= stop_price)
            if not hit:
                return False
            fill_p = stop_price
            if tp_first:
                # 跳空穿价压力：若开盘已越过止损，则按更差开盘价成交（不再假设恒为 stop_price）
                if side == "LONG" and o < stop_price:
                    fill_p = o
                elif side == "SHORT" and o > stop_price:
                    fill_p = o
            reason = "INITIAL_STOP_HIT" if stop_prov == "INITIAL" else "BREAKEVEN_STOP_HIT"
            close_part(ts, fill_p, rem_frac, reason, stop_prov)
            return True

        if not tp_first:
            if check_stop():
                continue

        # TP 判定（每根最多触发一档，与现有 paper_trading 一致）
        for i, tp_p in enumerate(tp_prices):
            if rem_frac <= 0:
                break
            if i in tp_consumed:
                continue
            t_hit = (h >= tp_p) if side == "LONG" else (l <= tp_p)
            if t_hit:
                tp_consumed.add(i)
                close_part(ts, tp_p, min(rem_frac, tp_fracs[i]), f"TP{i + 1}_HIT", stop_prov)
                if i == 0 and rem_frac > 0:
                    apply_be_or_trail("POST_TP", ts)
                break

        if closed or rem_frac <= 0:
            continue
        if tp_first:
            # 敏感性分支：同 bar TP 后把新止损再查一次（若同 bar 回踩到 BE）
            if check_stop():
                continue

        # 成本保本超时与最大持有
        ct_bars = max(1, int(cfg["cost_timeout_bars"]))
        if hold_bars >= ct_bars and not tp_consumed:
            qty_rem = quantity * max(0.0, rem_frac)
            gross_now = _gross(side, entry_price, c, qty_rem)
            exit_n = abs(qty_rem * c)
            entry_share = entry_cost_total * rem_frac
            rt_cost_est = entry_share + exit_n * (FEE_BPS + SLIPPAGE_BPS) / 10000.0
            if gross_now < rt_cost_est * float(cfg["cost_breakeven_buffer_mult"]):
                close_part(ts, c, rem_frac, "COST_BREAKEVEN_TIMEOUT", stop_prov)
                continue
        if hold_bars >= int(cfg["max_hold_bars"]):
            close_part(ts, c, rem_frac, "MAX_HOLD_EXIT", stop_prov)

    # 净值口径（无歧义推导）：
    # - 开仓时已按初始名义全额支付建仓双边成本 entry_cost_total；
    # - 每条平仓腿 leg.net_pnl_full = leg.gross - leg.exit_cost - entry_cost_total * leg.fraction，
    #   故完全平仓（Σfraction=1）时 Σ leg.net_pnl_full 恰为 Σgross - Σexit_cost - entry_cost_total；
    # - 若行政时点尚有 rem_frac 未平，这部分对应的建仓成本份额（entry_cost_total*rem_frac）已付但还没在任何腿里扣过，
    #   所以剩余仓位的净价值 = -entry_cost_total*rem_frac + mtm_gross - mtm_exit_cost，再加已平腿的 net_pnl_full。
    last_ts = int(bars[hold_bars - 1]["timestamp"]) if hold_bars > 0 else (int(entry_bar_ts) if entry_bar_ts is not None else None)
    last_close = _f(bars[hold_bars - 1]["close"]) if hold_bars > 0 else entry_price
    mtm_cost = 0.0
    closed_legs_net_full = sum(l["net_pnl_full"] for l in legs)
    net_full_all_legs = closed_legs_net_full
    if not closed and rem_frac > 0:
        qty_rem = quantity * rem_frac
        mtm_gross = _gross(side, entry_price, last_close, qty_rem)
        mtm_cost = abs(qty_rem * last_close) * (FEE_BPS + SLIPPAGE_BPS) / 10000.0
        admin_net_full = closed_legs_net_full - entry_cost_total * rem_frac + mtm_gross - mtm_cost
    else:
        admin_net_full = closed_legs_net_full

    initial_risk_usdt = entry_price * quantity * stop_pct
    return {
        "profile_mode": cfg["mode"],
        "fill_assumption": fill_assumption,
        "closed": closed,
        "natural_closed": closed,
        "right_censored_at_horizon": (not closed and admin_followup_bars is not None),
        "exit_ts": exit_ts,
        "exit_reason": exit_reason,
        "exit_price": legs[-1]["price"] if legs else None,
        "hold_bars": hold_bars,
        "stop_provenance_at_exit": legs[-1]["stop_provenance"] if legs else stop_prov,
        "initial_stop_price": initial_stop_price,
        "entry_cost_total": entry_cost_total,
        "initial_risk_usdt": initial_risk_usdt,
        "net_full_all_legs": net_full_all_legs,
        "admin_net_full": admin_net_full,
        "natural_net_full": closed_legs_net_full if closed else None,
        "leg_net_full_sum": closed_legs_net_full,
        "admin_mtm_exit_cost": mtm_cost,
        "last_mark_ts": last_ts,
        "last_mark_close": last_close,
        "remaining_fraction_at_end": rem_frac,
        "mfe_r": mfe_r,
        "early_be_trigger_count": early_be_triggers,
        "legs": legs,
    }
