"""P2 策略候选离线/影子研究实验装置（H4–H9）。

纪律（任务书 §7）：
- 全部只离线/影子运行，不改任何生产参数、config json 或主账本。
- 确认性候选数在预注册里冻结（本轮 H4 仅 1 个保本变体 `early_be_1r`，H5 仅 1 个固定 r_pct）；
  任何网格探索都通过 `count_trials_from_grid` 计入 `grid_size`/`n_trials` 并走 Holm 家族校正。
- 每个候选带安慰剂/必败夹具：随机时点同持有期安慰剂（MFE_MIRAGE 检测）、提前保本截断大赢家的
  必败路径、伪新入池标的安慰剂、随机假止损时间戳冷却安慰剂。
- 找不到真实触发分支的候选标 `NOT_EXERCISED`；事后切片（如剔除 ENA/VVV）只标 diagnostic。
"""
from __future__ import annotations

import collections
import math
import random
import statistics as st
from typing import Any, Mapping, Sequence

from scripts.analysis.opt20261226.exit_sim import simulate_exit
from scripts.analysis.opt20261226.ab_pairing import (
    pair_positions,
    make_pair_key,
    cluster_bootstrap_p_value,
)
from src.observability.validator_governance import holm_correction, count_trials_from_grid

ALPHA = 0.05


def _pct(vals: Sequence[float], q: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    pos = q * (len(s) - 1)
    lo, hi = int(math.floor(pos)), min(int(math.floor(pos)) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _arm_metrics(recs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """候选/基线臂各自的胜率、均值、PF、成本、左尾、右尾与成本后捕获率（item 421）。"""
    nets = [float(r.get("admin_net_full") or 0.0) for r in recs]
    n = len(nets)
    if n == 0:
        return {"n": 0}
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x < 0]
    sum_loss = sum(losses)
    sorted_nets = sorted(nets)
    total_cost = sum(float(r.get("cost_total") or 0.0) for r in recs)
    mfe_gross_sum = sum(max(0.0, float(r.get("mfe_gross_usdt") or 0.0)) for r in recs)
    net_sum = sum(nets)
    return {
        "n": n,
        "wins": len(wins),
        "win_rate": len(wins) / n,
        "mean_net": net_sum / n,
        "net_sum": net_sum,
        "total_cost": total_cost,
        "gross_before_cost": net_sum + total_cost,
        "pf": (sum(wins) / abs(sum_loss)) if sum_loss < 0 else None,
        "left_tail_5pct_net": sorted_nets[int(0.05 * (n - 1))],
        "min_net": min(nets),
        "mfe_capture_net_over_gross_mfe": (net_sum / mfe_gross_sum) if mfe_gross_sum > 0 else None,
        "right_censored_n": sum(1 for r in recs if r.get("right_censored_at_horizon")),
    }


def run_h4_exit_candidates(
    entries: Sequence[Mapping[str, Any]],
    bars_by_symbol: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    control_profile: str = "legacy",
    candidate_profile: str = "early_be_1r",
    admin_followup_bars: int = 32,
    fill_assumption: str = "paper_stop_exact_legacy_order",
    seed: int = 42,
    family_p_values: Mapping[str, float] | None = None,
    family_id: str = "H1_H4_H5_confirmatory",
) -> dict[str, Any]:
    """固定入场（symbol/side/entry_price/quantity/stop_pct/signal_id/entry_ts）比较出场候选。

    `entries` 每项含上述字段与 `entry_channel`（分层用）。`bars_by_symbol` 为该标的升序 15m bars。
    """
    def bars_after(symbol: str, entry_ts: int, limit_n: int = 400) -> list[Mapping[str, Any]]:
        out = [b for b in bars_by_symbol.get(symbol, []) if int(b["timestamp"]) > int(entry_ts)]
        return out[:limit_n]

    base_recs: list[dict[str, Any]] = []
    cand_recs: list[dict[str, Any]] = []
    early_be_trigger_total = 0
    early_be_entry_hits = 0
    for e in entries:
        future = bars_after(str(e["symbol"]), int(e["entry_ts"]))
        common = dict(
            side=str(e["side"]).upper(), entry_price=float(e["entry_price"]),
            quantity=float(e["quantity"]), stop_pct=float(e["stop_pct"]),
            bars=future, fill_assumption=fill_assumption,
            entry_bar_ts=int(e["entry_ts"]), admin_followup_bars=admin_followup_bars,
        )
        rb = simulate_exit(profile=control_profile, **common)
        rc = simulate_exit(profile=candidate_profile, **common)
        be_cnt = int(rc.get("early_be_trigger_count") or 0)
        early_be_trigger_total += be_cnt
        if be_cnt > 0:
            early_be_entry_hits += 1
        for store, r in ((base_recs, rb), (cand_recs, rc)):
            store.append({
                "symbol": e["symbol"], "bar_open_time": int(e["entry_ts"]),
                "side": str(e["side"]).upper(), "signal_id": str(e["signal_id"]),
                "entry_config_hash": str(e.get("entry_config_hash") or "frozen_entry"),
                "entry_channel": e.get("entry_channel"),
                "admin_net_full": r["admin_net_full"], "net_full": r["net_full_all_legs"],
                "natural_net_full": r["natural_net_full"], "closed": r["closed"],
                "natural_closed": r["closed"], "right_censored_at_horizon": r["right_censored_at_horizon"],
                "cost_total": sum(float(l.get("cost") or 0.0) for l in r.get("legs", [])),
                "mfe_gross_usdt": float(r.get("mfe_r") or 0.0) * float(r.get("initial_risk_usdt") or 0.0),
            })

    paired = pair_positions({control_profile: base_recs, candidate_profile: cand_recs}, baseline_arm=control_profile, treatment_arm=candidate_profile)

    # 随机时点同持有期安慰剂：从所有 bars 的随机 (symbol, ts) 抽同数量伪入场（方向随机），跑同样的控制 vs 候选。
    rng = random.Random(seed)
    all_pool = [(sym, int(b["timestamp"]), float(b["close"])) for sym, bs in bars_by_symbol.items() for b in bs]
    placebo_diffs: list[float] = []
    n_placebo = len(paired["pairs"])
    if all_pool and n_placebo > 0:
        for _ in range(n_placebo):
            sym, ts, px = rng.choice(all_pool)
            fut = [b for b in bars_by_symbol[sym] if int(b["timestamp"]) > ts][:400]
            if len(fut) < admin_followup_bars:
                continue
            side = "LONG" if rng.random() < 0.5 else "SHORT"
            sp = 0.015  # 预注册固定安慰剂止损比例 1.5%（不参与调参）
            cm = dict(side=side, entry_price=px, quantity=100.0 / px, stop_pct=sp, bars=fut,
                      fill_assumption=fill_assumption, entry_bar_ts=ts, admin_followup_bars=admin_followup_bars)
            rb = simulate_exit(profile=control_profile, **cm)
            rc = simulate_exit(profile=candidate_profile, **cm)
            placebo_diffs.append(rc["admin_net_full"] - rb["admin_net_full"])
    placebo_mean = st.mean(placebo_diffs) if placebo_diffs else None
    real_mean = paired["mean_diff"]
    # 若随机时点安慰剂的平均改善也 >= 真实候选改善的 50%，提示可能只是持仓时长/路径结构带来的幻象
    mfe_mirage = bool(placebo_mean is not None and real_mean is not None and real_mean > 0 and placebo_mean >= 0.5 * real_mean)

    # 必败路径：专门构造“先冲高触发保本、随后继续大涨”的 LONG 路径（以及 SHORT 镜像路径），
    # 验证测试装置确实能抓到“保本提前截断大赢家导致净差转负、候选被淘汰”。
    must_fail_paths: list[dict[str, Any]] = []
    for side in ("LONG", "SHORT"):
        # 一根 bar 冲到 1.2R（触发 1R early BE 把 stop 移到 entry±0.1%），下一根回落打到新 BE，第三根直接冲向 +5R。
        e0 = 100.0 if side == "LONG" else 100.0
        sp = 0.01
        risk = e0 * sp
        if side == "LONG":
            # TP1 为 1.2R（canonical），故冲高设在 1.08R：触发 1.0R 早保本但不触发 TP1
            p_bars = [
                {"timestamp": 900, "open": e0, "high": e0 + 1.08 * risk, "low": e0 + 0.2 * risk, "close": e0 + 0.8 * risk},
                {"timestamp": 1800, "open": e0 + 0.8 * risk, "high": e0 + 0.9 * risk, "low": e0 - 0.05 * risk, "close": e0},
                {"timestamp": 2700, "open": e0, "high": e0 + 6.0 * risk, "low": e0 - 0.02 * risk, "close": e0 + 5.0 * risk},
            ]
        else:
            p_bars = [
                {"timestamp": 900, "open": e0, "high": e0 - 0.2 * risk, "low": e0 - 1.08 * risk, "close": e0 - 0.8 * risk},
                {"timestamp": 1800, "open": e0 - 0.8 * risk, "high": e0 + 0.05 * risk, "low": e0 - 0.9 * risk, "close": e0},
                {"timestamp": 2700, "open": e0, "high": e0 + 0.02 * risk, "low": e0 - 6.0 * risk, "close": e0 - 5.0 * risk},
            ]
        # 构造 TP1 远离的路径以隔离 early BE 影响：用 profile 副本把 tp_levels 调远？不允许改 tp_levels（属其他参数）。
        # 改用固定 1R 早保本配置 vs 关闭早保本但其余完全相同的 control：直接调用 simulate_exit，TP 结构保持一致。
        base_r = simulate_exit(side=side, entry_price=e0, quantity=10.0, stop_pct=sp, bars=p_bars, profile=control_profile, admin_followup_bars=32)
        cand_r = simulate_exit(side=side, entry_price=e0, quantity=10.0, stop_pct=sp, bars=p_bars, profile=candidate_profile, admin_followup_bars=32)
        # 若 TP 提前止盈使两臂差异被对冲，另外构造 TP1 命中后的对比由 legs 真实触发次数说明：
        must_fail_paths.append({
            "side": side,
            "control_net": base_r["admin_net_full"],
            "candidate_net": cand_r["admin_net_full"],
            "diff": cand_r["admin_net_full"] - base_r["admin_net_full"],
            "early_be_triggers": cand_r["early_be_trigger_count"],
            "control_exit_reason": base_r["exit_reason"],
            "candidate_exit_reason": cand_r["exit_reason"],
        })

    # 真实簇级配对 bootstrap 双侧 p 值（非占位常数）
    pair_diffs = [float(p["diff_treatment_minus_control"]) for p in paired["pairs"]]
    pair_blocks = [str(p["block_id"]) for p in paired["pairs"]]
    boot_p = cluster_bootstrap_p_value(pair_diffs, pair_blocks, n_boot=10000, seed=20261226)
    confirmatory_p = boot_p["p_value"] if boot_p["p_value"] is not None else 1.0
    family_size_actual = 1
    if family_p_values is not None:
        fp = dict(family_p_values)
        fp["H4"] = confirmatory_p
        holm = holm_correction(fp, alpha=ALPHA, family_id=family_id)
        family_size_actual = len(fp)
        own_item = next((it for it in holm["items"] if it["key"] == "H4"), None)
    else:
        holm = holm_correction({"H4": confirmatory_p}, alpha=ALPHA, family_id="standalone_non_familywise")
        own_item = holm["items"][0]
    holm_rejected = bool(own_item and own_item["rejected"])
    left_tail_ok = (paired["left_tail_5pct_diff"] is not None and paired["left_tail_5pct_diff"] >= -5.0)
    right_tail_ok = (paired["top5_right_tail_retention"] is not None and paired["top5_right_tail_retention"] >= 0.5)
    power_ok = int(paired.get("n_clusters") or 0) >= 10
    passed = bool(
        paired["ci95"][0] is not None and paired["ci95"][0] > 0
        and holm_rejected and power_ok
        and left_tail_ok and right_tail_ok and not mfe_mirage
        and early_be_trigger_total > 0
    )
    return {
        "hypothesis": "H4",
        "control_profile": control_profile,
        "candidate_profile": candidate_profile,
        "n_entries": len(entries),
        "n_trials": 1,
        "grid_size": 1,
        "exploratory_grid_trials_excluded": 0,
        "paired": paired,
        "arm_summary": {control_profile: _arm_metrics(base_recs), candidate_profile: _arm_metrics(cand_recs)},
        "placebo_random_entry_same_horizon": {
            "n": len(placebo_diffs), "mean_diff": placebo_mean,
            "share_positive": (sum(1 for d in placebo_diffs if d > 0) / len(placebo_diffs)) if placebo_diffs else None,
            "seed": seed,
        },
        "mfe_mirage": mfe_mirage,
        "must_fail_early_be_truncation_paths": must_fail_paths,
        "must_fail_paths_detected": all(p["diff"] < 0 for p in must_fail_paths),
        "early_be_trigger_total_on_entries": early_be_trigger_total,
        "early_be_entry_hit_count": early_be_entry_hits,
        "not_exercised": early_be_trigger_total == 0,
        "cluster_bootstrap_p": boot_p,
        "holm": holm,
        "family_size": family_size_actual,
        "selection_bias_note": "W_full 5 笔赢家出场后 T+4h 顺向漂移是先按净盈利筛选的事后切片，不能据此推 trailing 参数。",
        "passed": passed,
        "status": ("CANDIDATE_PASSES_OFFLINE_SHADOW_ONLY" if passed else ("NOT_EXERCISED" if early_be_trigger_total == 0 else "NOT_ESTABLISHED_OR_REJECTED_OFFLINE")),
    }


def size_position_risk_budget(
    *,
    equity: float,
    r_pct: float,
    entry_price: float,
    initial_stop_price: float,
    leverage_max: int,
    current_leverage_for_margin: int = 1,
    over_leverage_policy: str = "scale_down",
    side: str = "LONG",
) -> dict[str, Any]:
    """H5 同风险预算 sizing（item 431–445）。

    - `risk_amt = equity * r_pct`（`r_pct` 预注册唯一值，不在此函数内搜索）。
    - 数量由风险金额与**初始**止损距离决定：`qty = risk_amt / stop_distance_price`。
    - 杠杆只是保证金上限/约束：若初始保证金占用超过账户允许或超杠杆上限，按事前冻结的
      `over_leverage_policy` 处理：`"scale_down"` 按比例缩量或 `"reject"` 拒建——函数运行中绝不切换策略。
    - `stop_dist <= 0` 或极小（相对价格 < 1e-8）不得产生无穷数量 -> `INVALID_STOP_DISTANCE`。
    """
    if equity <= 0 or r_pct <= 0 or entry_price <= 0 or leverage_max <= 0:
        return {"ok": False, "reason_code": "INVALID_SIZING_INPUT", "quantity": 0.0}
    stop_dist = abs(float(entry_price) - float(initial_stop_price))
    if stop_dist <= 0 or (stop_dist / entry_price) < 1e-8:
        return {"ok": False, "reason_code": "INVALID_STOP_DISTANCE", "quantity": 0.0}
    risk_amt = equity * r_pct
    raw_qty = risk_amt / stop_dist
    raw_notional = raw_qty * entry_price
    # 初始止损距离对应的风险额即 risk_amt（有效名义/风险比 = risk_amt / stop_pct）
    max_notional_by_margin = equity * leverage_max
    policy = str(over_leverage_policy).lower()
    if policy not in ("scale_down", "reject"):
        raise ValueError(f"未知超杠杆处理策略 {policy!r}（必须预注册 scale_down 或 reject）")
    scaled = False
    if raw_notional > max_notional_by_margin + 1e-9:
        if policy == "reject":
            return {
                "ok": False, "reason_code": "EXCEEDS_MAX_LEVERAGE_REJECTED",
                "risk_amt_usdt": risk_amt, "raw_quantity": raw_qty, "quantity": 0.0,
                "over_leverage_policy": policy, "leverage_max": leverage_max,
            }
        scale = max_notional_by_margin / raw_notional
        qty = raw_qty * scale
        scaled = True
    else:
        qty = raw_qty
    notional = qty * entry_price
    actual_init_risk = qty * stop_dist
    return {
        "ok": True,
        "reason_code": "SIZED_OK_SCALED_BY_MARGIN_CAP" if scaled else "SIZED_OK",
        "risk_amt_usdt": risk_amt,
        "r_pct": float(r_pct),
        "initial_stop_distance": stop_dist,
        "stop_pct": stop_dist / entry_price,
        "raw_quantity": raw_qty,
        "quantity": qty,
        "notional": notional,
        "effective_margin_leverage": notional / equity,
        "actual_initial_risk_usdt": actual_init_risk,
        "over_leverage_policy": policy,
        "leverage_max": leverage_max,
        "margin_required": notional / min(current_leverage_for_margin, leverage_max) if current_leverage_for_margin else notional,
        "scaled_down": scaled,
    }


def cost_over_risk_stratified(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """H6 / R-03：成本/R 拆成账本实测、理论比例成本与压力上界，并按通道/stop_pct/名义/风险额分层。

    代码事实（`src/observability/paper_trading.py`）：
    - 每侧扣 `fee(notional, 5bps) + fee(notional, 5bps slippage)` = 10bps = 0.001 × 该侧名义；
    - 开仓按初始名义计 entry_cost（fee+slippage=0.001），每次 REDUCE/CLOSE 按当次出场名义扣 fee+slip 并按平仓比例摊分 entry_share，
      全额平仓 Σfraction=1 时往返成本 ≈ 0.001*initial_notional + 0.001*Σ(exit_leg_notional) ≈ **0.002 × 初始名义**。
    - 因此理论 `cost_over_risk ≈ 0.002 / stop_pct`（而非 0.001/stop_pct）；旧报告 `0.001/stop_pct` 少算了一个边。
    - 比例型费率下成本/R 由 **stop_pct（止损宽度）** 决定，**不随名义金额变小而变大**（item 162）；
      小名义真正受影响的是交易所 stepSize/minNotional 可成交性与最低下单约束（另一条独立机制）。
    """
    out_rows = []
    for r in rows:
        net = r["net_full"] if "net_full" in r else r.get("net", 0.0)
        cost = float(r["cost"])
        notional = float(r.get("initial_notional") or r.get("notional") or 0.0)
        sp = float(r.get("stop_pct") or 0.0)
        if sp <= 0 or notional <= 0:
            ir = None
        elif r.get("initial_risk_usdt") not in (None, 0):
            ir = float(r["initial_risk_usdt"])
        else:
            ir = notional * sp  # 初始仓位初始止损风险（非剩余仓位风险）
        emp = (cost / ir) if (ir and ir > 0) else None
        theo = (0.002 / sp) if sp > 0 else None
        rel_err = (abs(emp - theo) / theo) if (emp is not None and theo) else None
        # 残差主要来自 TP 后 exit_notional 偏离 entry notional（盈利 TP 出场名义略大/小），容差 5%
        mismatch = bool(rel_err is not None and rel_err > 0.05)
        out_rows.append({
            "position_id": r.get("position_id"),
            "symbol": r.get("symbol"),
            "channel": r.get("channel") or r.get("entry_channel"),
            "leverage": r.get("leverage"),
            "notional": notional,
            "stop_pct": sp,
            "cost": cost,
            "net": net,
            "initial_risk_usdt": ir,
            "cost_over_risk_empirical": emp,
            "cost_over_risk_theoretical": theo,
            "cost_over_risk_old_0_001_formula": (0.001 / sp) if sp > 0 else None,
            "theoretical_stress_2x_cost": (theo * 2.0) if theo is not None else None,
            "relative_diff_emp_vs_theo": rel_err,
            "cost_formula_mismatch": mismatch,
            "reason_code": "COST_FORMULA_MISMATCH" if mismatch else "OK",
        })

    def group(key_fn):
        groups: dict[str, list] = collections.defaultdict(list)
        for x in out_rows:
            groups[key_fn(x)].append(x)
        res = {}
        for k, xs in sorted(groups.items(), key=lambda kv: str(kv[0])):
            emps = [v["cost_over_risk_empirical"] for v in xs if v["cost_over_risk_empirical"] is not None]
            res[str(k)] = {
                "n": len(xs),
                "cost_over_risk_median": st.median(emps) if emps else None,
                "cost_over_risk_min": min(emps) if emps else None,
                "cost_over_risk_max": max(emps) if emps else None,
                "stop_pct_median": st.median([v["stop_pct"] for v in xs]) if xs else None,
                "notional_median": st.median([v["notional"] for v in xs]) if xs else None,
                "net_sum": sum(v["net"] for v in xs),
            }
        return res

    return {
        "cost_formula_version": "cost-roundtrip-ratio-v2-0.002-per-initial-notional",
        "fee_bps_per_side": 5.0, "slippage_bps_per_side": 5.0,
        "round_trip_bps_assumed": 20.0,
        "analytic_formula": "cost_over_risk ≈ (0.001*entry_notional + 0.001*sum_exit_leg_notional) / (initial_notional*stop_pct) ≈ 0.002 / stop_pct",
        "old_report_formula_0_001_status": "CONTRADICTED_BY_CODE_AND_LEDGER（少算一侧 10bps）",
        "small_notional_causality_note": "比例费率下成本/R 与名义大小无关，主要取决于 stop_pct；小名义约束来自 stepSize/minNotional 可成交性（纸面撮合未模拟，标 MODELLED_NOT_OBSERVED）。",
        "n": len(out_rows),
        "mismatch_count": sum(1 for x in out_rows if x["cost_formula_mismatch"]),
        "rows": out_rows,
        "by_channel": group(lambda x: x["channel"]),
        "by_stop_pct_bucket": group(lambda x: "<=0.6%" if x["stop_pct"] <= 0.006 else ("0.6-1.2%" if x["stop_pct"] <= 0.012 else ">1.2%")),
        "by_notional_bucket": group(lambda x: "<200U" if x["notional"] < 200 else ("200-1000U" if x["notional"] < 1000 else ">=1000U")),
        "by_risk_amount_bucket": group(lambda x: "<3U" if (x["initial_risk_usdt"] or 0) < 3 else ("3-10U" if (x["initial_risk_usdt"] or 0) < 10 else ">=10U")),
    }


def h6_execution_precision_three_arms(
    signals: Sequence[Mapping[str, Any]],
    *,
    step_size: float | None,
    min_notional: float | None,
    step_source: str = "MODELLED_NOT_OBSERVED",
) -> dict[str, Any]:
    """H6 三臂回放：理想可成交 vs 真实步长约束（MODELLED）vs 不可成交机会成本。

    `step_size` / `min_notional` 若未知必须传 None 并保留 `step_source=MODELLED_NOT_OBSERVED`，
    不得声称已验证交易所真实过滤值（item 451）。
    未成交样本**不删除**：进入可成交分母披露与机会成本统计。
    """
    def apply_constraints(sig: Mapping[str, Any], enforce: bool) -> dict[str, Any]:
        qty = float(sig["quantity"])
        px = float(sig["price"])
        if not enforce:
            return {"executable": True, "filled_qty": qty, "notional": qty * px}
        if step_size is None or min_notional is None or step_size <= 0:
            return {"executable": False, "filled_qty": 0.0, "notional": 0.0, "reason_code": "STEP_FILTER_PARAMETERS_UNKNOWN"}
        q_step = math.floor(qty / step_size) * step_size
        # 向下取整到 step 后若低于 minNotional，不向上凑（避免超风险预算），直接记不可成交
        if q_step * px < min_notional or q_step <= 0:
            return {"executable": False, "filled_qty": 0.0, "notional": 0.0, "reason_code": "BELOW_MIN_NOTIONAL_OR_STEP"}
        return {"executable": True, "filled_qty": q_step, "notional": q_step * px}

    ideal_pnl_sum = sum(float(s.get("ideal_net_pnl", 0.0)) for s in signals)
    ideal_n = len(signals)
    exec_rows = [apply_constraints(s, True) for s in signals]
    exec_n = sum(1 for r in exec_rows if r["executable"])
    # 步长约束臂：可成交的按实际成交数量比例缩放理想净额（近似），不可成交的为 0（真实机会成本单列）
    step_pnl_sum = 0.0
    unfilled_ideal_net = 0.0
    unfilled_pos_net = 0.0
    for s, r in zip(signals, exec_rows):
        ideal_net = float(s.get("ideal_net_pnl", 0.0))
        ratio = (r["filled_qty"] / float(s["quantity"])) if float(s["quantity"]) > 0 else 0.0
        step_pnl_sum += ideal_net * ratio
        if not r["executable"]:
            unfilled_ideal_net += ideal_net
            if ideal_net > 0:
                unfilled_pos_net += ideal_net
    return {
        "step_source": step_source,
        "step_size": step_size,
        "min_notional": min_notional,
        "modelled_not_observed": step_size is None or min_notional is None or "MODELLED" in step_source,
        "signal_denominator_n": ideal_n,
        "ideal_arm": {"n_filled": ideal_n, "net_pnl_sum": ideal_pnl_sum},
        "step_constrained_arm": {"n_filled": exec_n, "n_unfilled": ideal_n - exec_n, "net_pnl_sum": step_pnl_sum},
        "unfilled_opportunity": {
            "unfilled_count_in_denominator": ideal_n - exec_n,
            "unfilled_ideal_net_sum": unfilled_ideal_net,
            "unfilled_positive_ideal_net_sum": unfilled_pos_net,
            "note": "未成交样本保留在信号/可成交分母披露中，未静默删除。",
        },
    }


def h7_new_pool_member_observation(
    rebalance_events: Sequence[Mapping[str, Any]],
    trades: Sequence[Mapping[str, Any]],
    *,
    min_rebalances: int = 3,
    min_new_member_clusters: int = 15,
    observation_days: int = 7,
    seed: int = 42,
) -> dict[str, Any]:
    """H7 新入池成员观察期候选（预注册机制，跨 >=3 次独立换池、>=15 个新入池标的簇）。

    禁止使用本窗口 ENA/VVV 的事后表现反推观察天数或黑名单。加入随机“伪新入池”老标的安慰剂。
    """
    obs_s = observation_days * 86400
    new_member_clusters = 0
    new_member_nets: list[float] = []
    new_member_block_ids: list[str] = []
    rebalance_coverage: list[str] = []
    for idx, ev in enumerate(rebalance_events):
        ev_ts = int(ev["ts"])
        new_syms = set(ev.get("added_symbols") or [])
        prev_syms = set(ev.get("previous_symbols") or [])
        if not new_syms:
            continue
        rebalance_coverage.append(str(ev.get("run_id") or idx))
        for t in trades:
            if t.get("symbol") in new_syms and ev_ts <= int(t.get("entry_time") or 0) < ev_ts + obs_s and t.get("closed", True):
                net = float(t.get("net_full", 0.0))
                new_member_nets.append(net)
                day = int(t.get("entry_time")) // 86400 * 86400
                new_member_block_ids.append(f"{t.get('symbol')}|{day}")
        # 伪新入池安慰剂：随机从老池挑同样数量的标的
    rng = random.Random(seed)
    placebo_nets: list[float] = []
    for ev in rebalance_events:
        old_syms = sorted(set(ev.get("previous_symbols") or []))
        k = len(ev.get("added_symbols") or [])
        if not old_syms or k == 0:
            continue
        fake_syms = set(rng.sample(old_syms, min(k, len(old_syms))))
        ev_ts = int(ev["ts"])
        for t in trades:
            if t.get("symbol") in fake_syms and ev_ts <= int(t.get("entry_time") or 0) < ev_ts + obs_s and t.get("closed", True):
                placebo_nets.append(float(t.get("net_full", 0.0)))
    # 标的簇数（标的×事件去重更严，这里按 symbol 或 symbol|entry-window 块计）
    clusters = len(set(new_member_block_ids))
    n_rb_with_add = len(rebalance_coverage)
    underpowered = (n_rb_with_add < min_rebalances or clusters < min_new_member_clusters)
    return {
        "hypothesis": "H7",
        "observation_days_frozen": observation_days,
        "n_rebalances_with_new_members": n_rb_with_add,
        "min_rebalances_required": min_rebalances,
        "n_new_member_trades": len(new_member_nets),
        "n_new_member_clusters": clusters,
        "min_new_member_clusters_required": min_new_member_clusters,
        "new_member_net_mean": st.mean(new_member_nets) if new_member_nets else None,
        "new_member_net_sum": sum(new_member_nets) if new_member_nets else None,
        "placebo_old_symbols_net_mean": st.mean(placebo_nets) if placebo_nets else None,
        "status": "UNDERPOWERED" if underpowered else "EXPLORATORY_ONLY",
        "posthoc_blacklist_prohibited": True,
    }


def h8_cooldown_with_placebo(
    candidates: Sequence[Mapping[str, Any]],
    true_stop_close_ts: Sequence[Any],
    entry_events: Sequence[Mapping[str, Any]],
    *,
    seed: int = 42,
) -> dict[str, Any]:
    """H8 冷却候选评估（先经 R-04 真初始止损清洗后的输入，按标的隔离冷却历史）。

    `true_stop_close_ts` 支持纯时间戳（视为全局组合止损）或 {"symbol", "ts"} 事件（推荐，按标的匹配）。
    随机假止损安慰剂在标的内部一次性生成（共同随机数，跨候选共享同一组假时间戳，公平比较）。
    """
    if len(candidates) > 4:
        raise ValueError("冷却候选最多 3–4 个事前机制假设")
    structured = bool(true_stop_close_ts and isinstance(next(iter(true_stop_close_ts)), Mapping))
    rng = random.Random(seed)
    stops_by_sym: dict[str, list[int]] = collections.defaultdict(list)
    for item in true_stop_close_ts:
        if isinstance(item, Mapping):
            stops_by_sym[str(item.get("symbol") or "")].append(int(item["ts"]))
        else:
            stops_by_sym["*"].append(int(item))
    entry_lo = min((int(e["ts"]) for e in entry_events), default=0)
    entry_hi = max((int(e["ts"]) for e in entry_events), default=0) + 3600

    # 一次性生成共同随机假止损（按标的保持与真实止损完全相同的条数）
    placebo_by_sym: dict[str, list[int]] = {}
    for sym, ts_list in stops_by_sym.items():
        lo = max(entry_lo - 10 * 86400, entry_lo - 5 * 86400) if entry_lo else (min(ts_list) - 86400 if ts_list else 0)
        hi = entry_hi if entry_hi > lo else (max(ts_list) + 86400 if ts_list else lo + 86400)
        placebo_by_sym[sym] = sorted(rng.randint(lo, hi) for _ in ts_list)

    def sim(pool_map: Mapping[str, list[int]], c: Mapping[str, Any]) -> dict[str, Any]:
        avoided_loss = 0.0
        missed_profit = 0.0
        blocked_n = 0
        for e in entry_events:
            ts = int(e["ts"])
            sym = str(e.get("symbol") or "")
            key = sym if structured else "*"
            net = float(e["net"])
            w_s = ts - int(c["window_h"]) * 3600
            recent = [s for s in pool_map.get(key, []) if w_s <= s <= ts]
            latest = max(recent) if recent else None
            trig = (len(recent) >= int(c["min_stops"]) and latest is not None and ts < latest + int(c["cooldown_h"]) * 3600)
            if trig:
                blocked_n += 1
                if net < 0:
                    avoided_loss += -net
                else:
                    missed_profit += net
        return {
            "blocked_n": blocked_n, "avoided_loss_usdt": avoided_loss,
            "missed_profit_usdt": missed_profit, "net_effect_usdt": avoided_loss - missed_profit,
        }

    out = []
    for c in candidates:
        real = sim(stops_by_sym, c)
        pl = sim(placebo_by_sym, c) if stops_by_sym else {"net_effect_usdt": None}
        proxy_like = bool(real["blocked_n"] > 0 and pl["net_effect_usdt"] is not None and abs(pl["net_effect_usdt"]) >= 0.8 * abs(real["net_effect_usdt"]))
        cand_status = "NOT_EXERCISED" if real["blocked_n"] == 0 else ("EXPLORATORY_REGIME_PROXY_SUSPECT" if proxy_like else "EXPLORATORY_ONLY")
        out.append({
            "candidate": dict(c), "real": real, "random_fake_stop_placebo": pl,
            "likely_regime_proxy": proxy_like, "candidate_status": cand_status,
        })
    return {
        "hypothesis": "H8",
        "cooldown_grid_trials": len(candidates),
        "n_trials_counted": count_trials_from_grid({"cooldown_candidate_names": [str(c.get("name")) for c in candidates]}),
        "structured_symbol_scoped": structured,
        "placebo_common_random_numbers": True,
        "note": "候选全部留在探索层；防止二连亏不是唯一终点，主看总净期望与机会成本。冷却仅匹配同标的真初始止损，避免跨标的伪相关。",
        "candidates": out,
        "n_candidates": len(out),
        "n_exercised": sum(1 for x in out if x["real"]["blocked_n"] > 0),
        "n_not_exercised": sum(1 for x in out if x["real"]["blocked_n"] == 0),
        "baseline_n_trials": 1,
        "status": "EXPLORATORY_ONLY",
    }

def h5_risk_budget_sizing_offline(
    entries: Sequence[Mapping[str, Any]],
    bars_by_symbol: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    r_pct: float = 0.006,
    leverage_max_margin_cap: float = 4.0,
    over_leverage_policy: str = "scale_down",
    profile: str = "legacy",
    fill_assumption: str = "paper_stop_exact_legacy_order",
    admin_followup_bars: int = 32,
    family_p_values: Mapping[str, float] | None = None,
    family_id: str = "H1_H4_H5_confirmatory",
) -> dict[str, Any]:
    """H5 同风险预算 sizing 离线对照（固定入场路径，只改仓位数量计算规则）。"""
    base_recs, cand_recs = [], []
    reject_n = 0
    base_risks, cand_risks = [], []
    for e in entries:
        sym = str(e["symbol"])
        ts = int(e["entry_ts"])
        entry_px = float(e["entry_price"])
        sp = float(e["stop_pct"])
        fut = [b for b in bars_by_symbol.get(sym, []) if int(b["timestamp"]) > ts][:400]
        rb = simulate_exit(
            side=str(e["side"]).upper(), entry_price=entry_px, quantity=float(e["quantity"]),
            stop_pct=sp, bars=fut, profile=profile, fill_assumption=fill_assumption, admin_followup_bars=admin_followup_bars,
        )
        side_u = str(e["side"]).upper()
        init_stop_px = entry_px * (1.0 - sp) if side_u == "LONG" else entry_px * (1.0 + sp)
        eq = float(e.get("equity") or 10000.0)
        sized = size_position_risk_budget(
            equity=eq, r_pct=r_pct, entry_price=entry_px, initial_stop_price=init_stop_px,
            leverage_max=int(leverage_max_margin_cap), over_leverage_policy=over_leverage_policy, side=side_u,
        )
        common = dict(symbol=sym, bar_open_time=ts, side=side_u, signal_id=str(e["signal_id"]),
                      entry_config_hash=str(e.get("entry_config_hash") or "frozen_entry"),
                      entry_channel=e.get("entry_channel"), closed=rb["closed"], natural_closed=rb["closed"],
                      right_censored_at_horizon=rb["right_censored_at_horizon"])
        b_nat = rb["natural_net_full"] if rb["natural_net_full"] is not None else rb["net_full_all_legs"]
        base_recs.append({**common, "admin_net_full": rb["admin_net_full"], "net_full": rb["net_full_all_legs"],
                          "natural_net_full": b_nat,
                          "cost_total": sum(float(l.get("cost") or 0.0) for l in rb.get("legs", [])),
                          "mfe_gross_usdt": float(rb.get("mfe_r") or 0.0) * float(rb.get("initial_risk_usdt") or 0.0)})
        base_risks.append(entry_px * float(e["quantity"]) * sp)
        if sized["ok"]:
            rc = simulate_exit(
                side=side_u, entry_price=entry_px, quantity=float(sized["quantity"]),
                stop_pct=sp, bars=fut, profile=profile, fill_assumption=fill_assumption, admin_followup_bars=admin_followup_bars,
            )
            c_nat = rc["natural_net_full"] if rc["natural_net_full"] is not None else rc["net_full_all_legs"]
            cand_recs.append({**common, "admin_net_full": rc["admin_net_full"], "net_full": rc["net_full_all_legs"],
                              "natural_net_full": c_nat,
                              "cost_total": sum(float(l.get("cost") or 0.0) for l in rc.get("legs", [])),
                              "mfe_gross_usdt": float(rc.get("mfe_r") or 0.0) * float(rc.get("initial_risk_usdt") or 0.0)})
            cand_risks.append(float(sized["actual_initial_risk_usdt"]))
        else:
            reject_n += 1
            # 拒建样本不删除：保留在全外连接中，候选净收益按未开仓 0 计并单列拒建分母
            cand_recs.append({**common, "admin_net_full": 0.0, "net_full": 0.0, "natural_net_full": 0.0,
                              "cost_total": 0.0, "mfe_gross_usdt": 0.0,
                              "sizing_rejected": True, "sizing_reason_code": sized["reason_code"]})
            cand_risks.append(0.0)

    paired = pair_positions({profile + "_baseline": base_recs, "H5_risk_budget": cand_recs},
                            baseline_arm=profile + "_baseline", treatment_arm="H5_risk_budget")
    diffs = [float(p["diff_treatment_minus_control"]) for p in paired["pairs"]]
    blocks = [str(p["block_id"]) for p in paired["pairs"]]
    bp = cluster_bootstrap_p_value(diffs, blocks, n_boot=10000, seed=20261226)
    p_raw = bp["p_value"] if bp["p_value"] is not None else 1.0
    if family_p_values is not None:
        fp = dict(family_p_values)
        fp["H5"] = p_raw
        holm = holm_correction(fp, alpha=ALPHA, family_id=family_id)
        own = next((it for it in holm["items"] if it["key"] == "H5"), None)
    else:
        holm = holm_correction({"H5": p_raw}, alpha=ALPHA, family_id="standalone_non_familywise")
        own = holm["items"][0]
    # 负控：零止损距离必须拒建而非无穷大仓位
    neg_zero_stop = size_position_risk_budget(
        equity=10000.0, r_pct=r_pct, entry_price=100.0, initial_stop_price=100.0,
        leverage_max=4, over_leverage_policy=over_leverage_policy,
    )
    passed = bool(
        paired["ci95"][0] is not None and paired["ci95"][0] > 0
        and own and own["rejected"] and int(paired.get("n_clusters") or 0) >= 10
        and neg_zero_stop["reason_code"] == "INVALID_STOP_DISTANCE"
    )
    return {
        "hypothesis": "H5",
        "r_pct": float(r_pct),
        "leverage_max_margin_cap": leverage_max_margin_cap,
        "over_leverage_policy": over_leverage_policy,
        "n_entries": len(entries),
        "n_rejected_sizing": reject_n,
        "rejected_in_denominator": True,
        "baseline_initial_risk_mean_usdt": st.mean(base_risks) if base_risks else None,
        "candidate_initial_risk_mean_usdt": st.mean(cand_risks) if cand_risks else None,
        "paired": paired,
        "arm_summary": {profile + "_baseline": _arm_metrics(base_recs), "H5_risk_budget": _arm_metrics(cand_recs)},
        "fill_assumption": fill_assumption,
        "candidate_n_trials": 1,
        "baseline_n_trials": 1,
        "cluster_bootstrap_p": bp,
        "holm": holm,
        "negative_control_zero_stop_distance": neg_zero_stop,
        "passed": passed,
        "status": "CANDIDATE_PASSES_OFFLINE_SHADOW_ONLY" if passed else "NOT_ESTABLISHED_OR_REJECTED_OFFLINE",
    }


def h9_beta_residualization(
    trades: Sequence[Mapping[str, Any]],
    asset_bars_1h: Mapping[str, Sequence[Mapping[str, Any]]],
    btc_bars_1h: Sequence[Mapping[str, Any]],
    *,
    beta_lookback_seconds: int = 30 * 86400,
    min_beta_obs: int = 168,
) -> dict[str, Any]:
    """H9 BTC beta 残差化（PIT：只用严格早于 entry_time 的已闭合 1h bar；标签 BETA_PROXY）。"""
    btc_sorted = sorted(btc_bars_1h, key=lambda b: int(b["timestamp"]))

    def closed_at_or_before(bars, ts):
        # bar 闭合时间 = open_ts + 3600 <= ts
        elig = [b for b in bars if int(b["timestamp"]) + 3600 <= int(ts)]
        return elig[-1] if elig else None

    out_rows = []
    for t in trades:
        sym = str(t["symbol"])
        et = int(t["entry_time"])
        xt = int(t.get("final_ts") or et)
        b_asset = sorted(asset_bars_1h.get(sym, []), key=lambda b: int(b["timestamp"]))
        hist_a = [b for b in b_asset if int(b["timestamp"]) + 3600 <= et and int(b["timestamp"]) + 3600 >= et - beta_lookback_seconds - 3600]
        hist_b = [b for b in btc_sorted if int(b["timestamp"]) + 3600 <= et and int(b["timestamp"]) + 3600 >= et - beta_lookback_seconds - 3600]
        bmap_a = {int(b["timestamp"]): float(b["close"]) for b in hist_a}
        bmap_b = {int(b["timestamp"]): float(b["close"]) for b in hist_b}
        common_ts = sorted(set(bmap_a) & set(bmap_b))
        ra, rb = [], []
        for i in range(1, len(common_ts)):
            t0, t1 = common_ts[i - 1], common_ts[i]
            if t1 - t0 != 3600:
                continue
            ra.append(bmap_a[t1] / bmap_a[t0] - 1.0)
            rb.append(bmap_b[t1] / bmap_b[t0] - 1.0)
        net = float(t.get("net_full", 0.0))
        notional = float(t.get("notional") or t.get("initial_notional") or 0.0)
        dir_sign = 1.0 if str(t.get("side")).upper() == "LONG" else -1.0
        row = {"position_id": t.get("position_id"), "symbol": sym, "net_full": net}
        if len(ra) < min_beta_obs:
            row.update({"status": "BETA_INSUFFICIENT_HISTORY", "n_obs": len(ra), "beta": None, "residual_net": None})
            out_rows.append(row)
            continue
        ma, mb = st.mean(ra), st.mean(rb)
        var_b = sum((x - mb) ** 2 for x in rb)
        cov = sum((a - ma) * (b - mb) for a, b in zip(ra, rb))
        beta = (cov / var_b) if var_b > 0 else 0.0
        e_b0 = closed_at_or_before(btc_sorted, et)
        e_b1 = closed_at_or_before(btc_sorted, xt)
        if e_b0 is None or e_b1 is None or not notional:
            row.update({"status": "BTC_HOLDING_PRICE_MISSING", "beta": beta, "residual_net": None})
            out_rows.append(row)
            continue
        btc_ret = float(e_b1["close"]) / float(e_b0["close"]) - 1.0
        expected_mkt_pnl = dir_sign * beta * notional * btc_ret
        row.update({
            "status": "OK", "n_obs": len(ra), "beta": beta, "btc_holding_ret": btc_ret,
            "expected_market_pnl_usdt": expected_mkt_pnl, "residual_net": net - expected_mkt_pnl,
        })
        out_rows.append(row)
    ok = [r for r in out_rows if r["status"] == "OK"]
    return {
        "hypothesis": "H9",
        "evidence_label": "BETA_PROXY",
        "pit_rule": "beta 仅用 entry_time 前 30 天且 close_ts<=entry_time 的已闭合 1h bar；持仓期 BTC 价格亦取 close_ts<=entry/final_ts 的闭合 bar",
        "n_trades": len(out_rows),
        "n_ok": len(ok),
        "raw_net_sum": sum(float(r["net_full"]) for r in out_rows),
        "raw_net_mean_on_ok": st.mean([r["net_full"] for r in ok]) if ok else None,
        "residual_net_sum": sum(r["residual_net"] for r in ok) if ok else None,
        "residual_net_mean": st.mean([r["residual_net"] for r in ok]) if ok else None,
        "beta_median": st.median([r["beta"] for r in ok]) if ok else None,
        "rows": out_rows,
        "status": "EXPLORATORY_BETA_PROXY_ONLY",
        "note": "BTC 单一市场代理不能解释全部因子暴露；残差化结果只作敏感性，不构成 alpha 证明。",
    }
