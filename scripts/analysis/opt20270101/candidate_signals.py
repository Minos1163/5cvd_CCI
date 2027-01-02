"""Task 4 clean-room 纯 Python 信号与因果断言实现（A1/A2/A3/A4/A8/A9）。

所有影响信号/指标的参数均从调用方传入的 locked ``prereg.json`` ``candidate_definitions`` 字典读取；
本模块不写死实验阈值。仅实现数学公式与确定性规则（不复制任何外部仓库源码）。
"""
from __future__ import annotations

import bisect
import math
import random
import statistics
from typing import Any, Mapping, Sequence

from scripts.analysis.opt20270101.pit_harness import (
    atr_series,
    donchian_prior_channel,
    ema_series,
    make_feature,
    quantile_linear,
    rolling_quantile_at,
    validate_feature_pit,
)


class MatrixNegativeControlError(Exception):
    """矩阵业务断言负控异常；``.code`` 为预注册断言码。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        super().__init__(f"{self.code}: {detail}" if detail else self.code)


def _h(b: Mapping[str, Any]) -> float:
    return float(b["h"] if "h" in b else b["high"])


def _l(b: Mapping[str, Any]) -> float:
    return float(b["l"] if "l" in b else b["low"])


def _c(b: Mapping[str, Any]) -> float:
    return float(b["c"] if "c" in b else b["close"])


def _o(b: Mapping[str, Any]) -> float:
    return float(b["o"] if "o" in b else b["open"])


def _t(b: Mapping[str, Any]) -> int:
    return int(b["t"] if "t" in b else b["timestamp"])


def lag_cost_usdt(side: str, fill_price: float, ref_price: float, qty: float) -> float:
    """正向不利滑点成本公式 ``side_sign*(fill-ref)*qty``（side_sign=+1 LONG, -1 SHORT）。

    LONG 买贵（fill>ref）为正成本；SHORT 卖便宜（fill<ref）为正成本（卖出价更低更差）。
    """
    s = 1.0 if side == "LONG" else -1.0
    return s * (float(fill_price) - float(ref_price)) * float(qty)


# ---------------------------------------------------------------------------
# A1: BTC 1h regime context (MEASUREMENT)
# ---------------------------------------------------------------------------

REGIME_LABELS = ("TREND_UP", "TREND_DOWN", "CHOP")


def compute_btc_regime_series(bars_1h: Sequence[Mapping[str, Any]], params: Mapping[str, Any]) -> list[dict[str, Any]]:
    """每根 1h bar 收盘后计算的状态标签（EMA20-EMA50 相对 ATR14 归一化差值，阈值 ``regime_atr_band``）。"""
    closes = [_c(b) for b in bars_1h]
    ef = ema_series(closes, int(params["ema_fast"]))
    es = ema_series(closes, int(params["ema_slow"]))
    atr = atr_series(bars_1h, period=int(params["atr_period"]))
    band = float(params["regime_atr_band"])
    out = []
    for i, b in enumerate(bars_1h):
        label = None
        diff_norm = None
        if ef[i] is not None and es[i] is not None and atr[i] is not None and atr[i] > 0:
            diff_norm = (float(ef[i]) - float(es[i])) / float(atr[i])
            if diff_norm >= band:
                label = "TREND_UP"
            elif diff_norm <= -band:
                label = "TREND_DOWN"
            else:
                label = "CHOP"
        t = _t(b)
        out.append({
            "bar_open_ts": t, "close_ts": t + 3600, "published_at": t + 3600,
            "ema_fast": ef[i], "ema_slow": es[i], "atr14": atr[i],
            "ema_diff_over_atr": diff_norm, "label": label,
        })
    return out


def regime_label_at_decision(
    regime_rows: Sequence[Mapping[str, Any]],
    decision_ts: float | int,
    interval_s: int = 3600,
) -> tuple[str | None, dict[str, Any] | None]:
    """返回 ``decision_ts`` 时已完成（``close_ts <= decision_ts``）的最后一根 regime 行及六字段 PIT 特征。"""
    closes = [r["close_ts"] for r in regime_rows]
    idx = bisect.bisect_right(closes, decision_ts) - 1
    while idx >= 0 and regime_rows[idx]["label"] is None:
        idx -= 1
    if idx < 0:
        return None, None
    r = regime_rows[idx]
    feat = make_feature(
        r["label"], r["bar_open_ts"], r["published_at"],
        max(r["published_at"], r["close_ts"]), r["close_ts"] + 1, decision_ts,
    )
    # observed_at = published_at, computed_at = published_at + 1s <= as_of_cutoff (decision_ts >= close_ts+? decision>=close_ts)
    feat["computed_at"] = r["close_ts"]
    feat["observed_at"] = r["close_ts"]
    validate_feature_pit(feat, bar_interval_s=interval_s, as_of_cutoff=decision_ts)
    return str(r["label"]), {"feature": feat, "regime_bar_close_ts": r["close_ts"], "bar_open_ts": r["bar_open_ts"]}


def classify_last_completed_regime(
    bars_1h: Sequence[Mapping[str, Any]], decision_ts: float | int, params: Mapping[str, Any]
) -> str | None:
    rows = compute_btc_regime_series(bars_1h, params)
    lbl, _ = regime_label_at_decision(rows, decision_ts, interval_s=3600)
    return lbl


def regime_transition_count(labels: Sequence[str | None]) -> int:
    vals = [x for x in labels if x is not None]
    return sum(1 for i in range(1, len(vals)) if vals[i] != vals[i - 1])


def run_a1_positive_control(params: Mapping[str, Any]) -> dict[str, Any]:
    """合成已知三态序列 → 指定精确收盘时间戳上标签 100% 匹配（含时间戳逐一相等检查）。"""
    closes = []
    expected_points: list[tuple[int, str]] = []
    start_t = 1700000000
    # segment A: 260 flat bars -> CHOP at bar index 259
    for _ in range(260):
        closes.append(200.0)
    # segment B: 200 bars strong rise -> TREND_UP at index 260+199
    for i in range(200):
        closes.append(200.0 + 2.0 * (i + 1))
    # segment C: 200 bars strong fall -> TREND_DOWN at index 460+199
    top = closes[-1]
    for i in range(200):
        closes.append(top - 2.0 * (i + 1))
    bars = [{"t": start_t + i * 3600, "o": c, "h": c + 0.2, "l": c - 0.2, "c": c, "v": 10.0} for i, c in enumerate(closes)]
    expected_by_idx = {259: "CHOP", 459: "TREND_UP", 659: "TREND_DOWN"}
    rows = compute_btc_regime_series(bars, params)
    matched = 0
    ts_exact = 0
    pairs = []
    for idx, exp_lbl in expected_by_idx.items():
        r = rows[idx]
        obs_lbl = r["label"]
        exp_ts = start_t + idx * 3600 + 3600
        ok_lbl = (obs_lbl == exp_lbl)
        ok_ts = (r["close_ts"] == exp_ts and r["published_at"] == exp_ts)
        if ok_lbl:
            matched += 1
        if ok_ts:
            ts_exact += 1
        pairs.append({"bar_index": idx, "expected_label": exp_lbl, "observed_label": obs_lbl, "expected_close_ts": exp_ts, "observed_close_ts": r["close_ts"], "match": bool(ok_lbl and ok_ts)})
    checked = len(expected_by_idx)
    full_match = sum(1 for p in pairs if p["match"])
    return {
        "positive_control_label_match_rate": full_match / checked,
        "checked_n": checked, "matched_n": full_match,
        "label_matched_n": matched, "timestamp_exact_match_n": ts_exact,
        "timestamp_exact_match": ts_exact == checked,
        "pairs": pairs,
    }


def _regime_spread(labels: Sequence[str], r_fwd: Sequence[float]) -> float | None:
    ups = [r for l, r in zip(labels, r_fwd) if l == "TREND_UP"]
    dns = [r for l, r in zip(labels, r_fwd) if l == "TREND_DOWN"]
    if not ups or not dns:
        return None
    return sum(ups) / len(ups) - sum(dns) / len(dns)


def evaluate_a1_m18_series(
    labels: Sequence[str],
    r_fwd: Sequence[float],
    shift_bars: int,
    n_null: int,
    seed: int,
    kappa: float,
    delta_floor: float,
    null_block_size: int = 8,
) -> dict[str, Any]:
    """M18 最小崩塌幅度负控评估（§9.1）。

    Null 分布：固定 ``r_fwd``，在长度 ``null_block_size`` 的块内打乱 regime 标签（无泄漏基线下标签与收益错配），
    计算每次 ``spread`` 得到 null metric 分布；``se_null = stdev(null_metrics)``，
    ``q95_abs_delta_null = q95(|null_metric - mean(null_metrics)|)``，
    ``delta_min = max(kappa*se_null, q95_abs_delta_null, delta_floor)``。
    崩塌判据：``abs(metric_shifted) < abs(metric_clean)``（方向朝 0）且 ``collapse_amount >= delta_min``。
    """
    clean_m = _regime_spread(labels, r_fwd)
    s = int(shift_bars)
    shifted = [labels[0]] * min(s, len(labels)) + list(labels[:-s]) if 0 < s <= len(labels) else list(labels)
    shift_m = _regime_spread(shifted, r_fwd)
    if clean_m is None or shift_m is None:
        return {
            "m18_verdict": "NOT_EVALUATED", "negative_control_caught": False,
            "reason_code": "INSUFFICIENT_UP_OR_DOWN_LABELS_FOR_SPREAD",
            "metric_clean": clean_m, "metric_shifted": shift_m,
        }
    rng = random.Random(int(seed))
    null_metrics = []
    bs = max(1, int(null_block_size))
    for _ in range(int(n_null)):
        perm = list(labels)
        for b0 in range(0, len(perm), bs):
            seg = perm[b0:b0 + bs]
            rng.shuffle(seg)
            perm[b0:b0 + bs] = seg
        m = _regime_spread(perm, r_fwd)
        if m is not None:
            null_metrics.append(m)
    if len(null_metrics) < 2:
        # 空/单个 null 样本无法构成 null 分布（se 与 q95 无定义）：绝不能把 0 当统计量导致伪通过
        return {
            "m18_verdict": "NOT_EVALUATED", "negative_control_caught": False,
            "reason_code": "INSUFFICIENT_NULL_SAMPLES",
            "metric_clean": clean_m, "metric_shifted": shift_m,
            "n_null_requested": int(n_null), "n_null_effective": len(null_metrics),
        }
    mean_null = sum(null_metrics) / len(null_metrics)
    se_null = statistics.stdev(null_metrics)
    q95_null = quantile_linear([abs(m - mean_null) for m in null_metrics], 0.95) or 0.0
    delta_min = max(float(kappa) * se_null, q95_null, float(delta_floor))
    collapse_amount = abs(clean_m) - abs(shift_m)
    closer_to_zero = abs(shift_m) < abs(clean_m)
    if not closer_to_zero:
        verdict = "MISS"
        caught = False
    elif collapse_amount >= delta_min:
        verdict = "FAIL_EXPECTED_NEGATIVE_CONTROL"
        caught = True
    else:
        verdict = "WEAK_NEGATIVE"
        caught = False
    return {
        "m18_verdict": verdict,
        "negative_control_caught": caught,
        "expected_verdict_for_red_capture": "FAIL_EXPECTED_NEGATIVE_CONTROL",
        "metric_clean": clean_m, "metric_shifted": shift_m,
        "abs_metric_shifted_lt_clean": closer_to_zero,
        "collapse_amount": collapse_amount, "delta_min": delta_min,
        "se_null": se_null, "q95_abs_delta_null": q95_null,
        "kappa": float(kappa), "delta_floor": float(delta_floor),
        "shift_bars": int(shift_bars), "n_null": int(n_null), "seed": int(seed),
        "null_block_size": bs, "n_paired_obs": len(labels), "n_null_effective": len(null_metrics),
    }


def run_a1_m18_synthetic_control(
    regime_params: Mapping[str, Any], shift_bars: int = 2, n_null: int = 200,
    seed: int = 20270101, kappa: float = 1.0, delta_floor: float = 0.0005,
) -> dict[str, Any]:
    """合成强机制 planted 序列（4 bar UP / 4 bar DOWN 交替块 + 强前向收益），主平移 ``shift_bars=2`` 半周期应崩塌至 0。"""
    n_blocks = 150
    labels: list[str] = []
    for _ in range(n_blocks):
        labels.extend(["TREND_UP"] * 4)
        labels.extend(["TREND_DOWN"] * 4)
    r_fwd = []
    for l in labels:
        if l == "TREND_UP":
            r_fwd.append(0.012 + 0.0002 * 0.5)
        else:
            r_fwd.append(-0.012 + 0.0002 * 0.5)
    # use clean symmetric values + deterministic zero-mean noise per block position
    r_fwd = []
    for i, l in enumerate(labels):
        base = 0.012 if l == "TREND_UP" else -0.012
        r_fwd.append(base + (0.0003 if (i % 4) < 2 else -0.0003))
    primary = evaluate_a1_m18_series(labels, r_fwd, shift_bars, n_null, seed, kappa, delta_floor, null_block_size=8)
    sidecars = {
        "shift_plus_1": evaluate_a1_m18_series(labels, r_fwd, 1, n_null, seed, kappa, delta_floor, null_block_size=8),
        "shift_minus_4": evaluate_a1_m18_series(labels, r_fwd, 4, n_null, seed, kappa, delta_floor, null_block_size=8),
    }
    out = dict(primary)
    out["sidecar_shift_directions"] = sidecars
    out["positive_control_synthetic_caught"] = bool(primary["negative_control_caught"])
    return out


def compute_real_btc_next4h_spread_inputs(bars_1h: Sequence[Mapping[str, Any]], regime_rows: Sequence[Mapping[str, Any]]) -> tuple[list[str], list[float]]:
    """真实 BTC 1h：标签取 bar ``i`` 收盘已发布 regime（``published_at = t_i + 3600``），后向 4h 收益为 bar ``i+1..i+4`` 收益 ``log(c[i+4]/c[i])``。

    注意 ``r_fwd`` 是事后用于条件期望评估的前向收益（measurement only），标签本身只使用 ``<= close_ts[i]`` 已收盘信息。
    """
    label_by_open = {r["bar_open_ts"]: r["label"] for r in regime_rows}
    labels: list[str] = []
    r_fwd: list[float] = []
    for i in range(0, len(bars_1h) - 4):
        lbl = label_by_open.get(_t(bars_1h[i]))
        if lbl in ("TREND_UP", "TREND_DOWN"):
            ret = math.log(_c(bars_1h[i + 4]) / _c(bars_1h[i]))
            labels.append(lbl)
            r_fwd.append(ret)
    return labels, r_fwd


# ---------------------------------------------------------------------------
# A2: 15m pullback / reclaim
# ---------------------------------------------------------------------------

def _a2_bar_matches(bars: Sequence[Mapping[str, Any]], i: int, trend_up: bool, trend_dn: bool, ema20: Sequence[float | None], atr: Sequence[float | None], params: Mapping[str, Any]) -> str | None:
    if i < 1 or ema20[i] is None or ema20[i - 1] is None or atr[i] is None:
        return None
    c_now = _c(bars[i])
    c_prev = _c(bars[i - 1])
    e_now = float(ema20[i])
    e_prev = float(ema20[i - 1])
    tol_atr = float(params["pullback_touch_tol_atr_mult"]) * float(atr[i])
    lb = int(params["pullback_lookback_bars"])
    seg = bars[max(0, i - lb + 1):i + 1]
    min_low = min(_l(b) for b in seg)
    max_high = max(_h(b) for b in seg)
    if trend_up and c_prev < e_prev and c_now > e_now and min_low <= e_now + tol_atr:
        return "LONG"
    if trend_dn and c_prev > e_prev and c_now < e_now and max_high >= e_now - tol_atr:
        return "SHORT"
    return None


def generate_a2_signals(
    bars_15m: Sequence[Mapping[str, Any]],
    bars_1h: Sequence[Mapping[str, Any]],
    symbol: str,
    params: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """1h 趋势定方向 + 15m 前一根跌破/站上 EMA20 且当根收回 EMA20 另一侧的回撤再启动。"""
    if not bars_15m:
        return []
    e15 = ema_series([_c(b) for b in bars_15m], int(params["pullback_ema_15m"]))
    atr15 = atr_series(bars_15m, period=int(params["atr_period_15m"]))
    h1_closes = [_c(b) for b in bars_1h]
    e1_fast = ema_series(h1_closes, int(params["ema_trend_fast_1h"]))
    e1_slow = ema_series(h1_closes, int(params["ema_trend_slow_1h"]))
    h1_close_ts = [_t(b) + 3600 for b in bars_1h]
    out: list[dict[str, Any]] = []
    for i, b in enumerate(bars_15m):
        t = _t(b)
        decision_ts = t + 900
        j1 = bisect.bisect_right(h1_close_ts, decision_ts) - 1
        if j1 < 0 or e1_fast[j1] is None or e1_slow[j1] is None:
            continue
        t_up = float(e1_fast[j1]) > float(e1_slow[j1])
        t_dn = float(e1_fast[j1]) < float(e1_slow[j1])
        side = _a2_bar_matches(bars_15m, i, t_up, t_dn, e15, atr15, params)
        if side is None:
            continue
        out.append({
            "symbol": symbol, "side": side,
            "signal_bar_open_ts": t, "signal_time": t,
            "signal_bar_close_ts": decision_ts, "decision_time": decision_ts,
            "expected_fill_time": t + 900, "fill_bar_open_ts": t + 900,
            "fill_anchor": "next_bar_open", "signal_close": _c(b),
            "ema20_15m": e15[i], "atr14_15m": atr15[i],
            "h1_ema_fast": e1_fast[j1], "h1_ema_slow": e1_slow[j1],
            "h1_source_max_close_ts": h1_close_ts[j1],
        })
    return out


def verify_a2_reclaim_pairing(
    bars_15m: Sequence[Mapping[str, Any]],
    bars_1h: Sequence[Mapping[str, Any]],
    signals: Sequence[Mapping[str, Any]],
    params: Mapping[str, Any],
) -> bool:
    """重算每个信号 bar 的回撤收回条件并检查信号时间顺序（打乱信号↔bar 配对或顺序 → 精确断言红）。"""
    code = "A2_ASSERT_RECLAIM_PAIRING_INTACT"
    t_list = [_t(b) for b in bars_15m]
    t_to_idx = {t: i for i, t in enumerate(t_list)}
    e15 = ema_series([_c(b) for b in bars_15m], int(params["pullback_ema_15m"]))
    atr15 = atr_series(bars_15m, period=int(params["atr_period_15m"]))
    e1_fast = ema_series([_c(b) for b in bars_1h], int(params["ema_trend_fast_1h"]))
    e1_slow = ema_series([_c(b) for b in bars_1h], int(params["ema_trend_slow_1h"]))
    h1_close_ts = [_t(b) + 3600 for b in bars_1h]
    prev_ts = None
    for s in signals:
        ts = s.get("signal_bar_open_ts")
        if prev_ts is not None and (ts is None or int(ts) < prev_ts):
            raise MatrixNegativeControlError(code, "signals out of chronological order")
        prev_ts = int(ts) if ts is not None else None
        i = t_to_idx.get(ts)
        if i is None:
            raise MatrixNegativeControlError(code, f"signal bar ts {ts} not found in bars")
        decision_ts = ts + 900
        j1 = bisect.bisect_right(h1_close_ts, decision_ts) - 1
        if j1 < 0 or e1_fast[j1] is None or e1_slow[j1] is None:
            raise MatrixNegativeControlError(code, f"no completed 1h trend at {decision_ts}")
        t_up = float(e1_fast[j1]) > float(e1_slow[j1])
        t_dn = float(e1_fast[j1]) < float(e1_slow[j1])
        expected_side = _a2_bar_matches(bars_15m, i, t_up, t_dn, e15, atr15, params)
        if expected_side is None or expected_side != s.get("side"):
            raise MatrixNegativeControlError(code, f"reclaim side mismatch at bar {ts}: expected {expected_side} got {s.get('side')}")
        if abs(float(s["signal_close"]) - _c(bars_15m[i])) > 1e-12:
            raise MatrixNegativeControlError(code, f"signal_close mismatch at {ts}")
        if int(s["expected_fill_time"]) != ts + 900:
            raise MatrixNegativeControlError(code, "expected_fill_time != signal_bar_close_ts")
        if s.get("h1_source_max_close_ts") is not None and int(s["h1_source_max_close_ts"]) > decision_ts:
            raise MatrixNegativeControlError(code, "h1 source close after decision_time")
    return True


# ---------------------------------------------------------------------------
# A3: Donchian 20/10 + ATR stop benchmark
# ---------------------------------------------------------------------------

def generate_a3_signals(
    bars: Sequence[Mapping[str, Any]], params: Mapping[str, Any], symbol: str | None = None
) -> list[dict[str, Any]]:
    lb = int(params["entry_lookback"])
    period = int(params["atr_period"])
    atr = atr_series(bars, period=period)
    out = []
    for i in range(max(lb, period - 1), len(bars)):
        upper, lower = donchian_prior_channel(bars, i, lb)
        c = _c(bars[i])
        side = "LONG" if c > upper else ("SHORT" if c < lower else None)
        if side is None:
            continue
        t = _t(bars[i])
        out.append({
            "symbol": symbol, "side": side,
            "signal_bar_open_ts": t, "signal_time": t,
            "signal_bar_close_ts": t + 900, "decision_time": t + 900,
            "expected_fill_time": t + 900, "fill_bar_open_ts": t + 900,
            "fill_anchor": "next_bar_open", "signal_close": c,
            "upper_channel": upper, "lower_channel": lower,
            "channel_max_source_open_ts": _t(bars[i - 1]),
            "atr_at_signal": atr[i], "atr_source_max_ts": _t(bars[i]),
            "atr_source_max_close_ts": _t(bars[i]) + 900,
        })
    return out


def verify_a3_signals_match_recomputed(
    bars: Sequence[Mapping[str, Any]], signals: Sequence[Mapping[str, Any]], params: Mapping[str, Any]
) -> bool:
    code = "A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING"
    lb = int(params["entry_lookback"])
    period = int(params["atr_period"])
    t_to_idx = {_t(b): i for i, b in enumerate(bars)}
    prev_t = None
    for s in signals:
        ts = s.get("signal_bar_open_ts")
        if prev_t is not None and (ts is None or int(ts) <= prev_t):
            raise MatrixNegativeControlError(code, "signals not strictly chronological (order shuffled)")
        prev_t = int(ts) if ts is not None else None
        i = t_to_idx.get(ts)
        if i is None or i < lb:
            raise MatrixNegativeControlError(code, f"bar index invalid for ts {ts}")
        upper, lower = donchian_prior_channel(bars, i, lb)
        c = _c(bars[i])
        exp_side = "LONG" if c > upper else ("SHORT" if c < lower else None)
        if exp_side is None or exp_side != s.get("side"):
            raise MatrixNegativeControlError(code, f"breakout side mismatch at {ts}: {s.get('side')} vs recomputed {exp_side}")
        if abs(float(s["upper_channel"]) - upper) > 1e-12 or abs(float(s["lower_channel"]) - lower) > 1e-12:
            raise MatrixNegativeControlError(code, f"channel values mismatch at {ts}")
        if int(s["expected_fill_time"]) != int(ts) + 900:
            raise MatrixNegativeControlError(code, "fill anchor not next bar open ts")
        atr_val = atr_series(bars[:i + 1], period=period)[i]
        if s.get("atr_at_signal") is not None and (atr_val is None or abs(float(s["atr_at_signal"]) - atr_val) > 1e-9):
            raise MatrixNegativeControlError(code, f"ATR value mismatch at {ts}")
        if int(s.get("channel_max_source_open_ts", ts)) > int(ts):
            raise MatrixNegativeControlError(code, "channel source timestamp after signal bar")
    return True


def verify_a3_channel_pit(bars: Sequence[Mapping[str, Any]], signal: Mapping[str, Any], lookback: int) -> bool:
    code = "A3_ASSERT_CHANNEL_PIT_NO_FUTURE_BAR"
    ts = int(signal["signal_bar_open_ts"])
    t_list = [_t(b) for b in bars]
    i = bisect.bisect_left(t_list, ts)
    if i >= len(bars) or t_list[i] != ts or i < int(lookback):
        raise MatrixNegativeControlError(code, f"signal bar ts {ts} invalid or warmup insufficient")
    u, lo = donchian_prior_channel(bars, i, int(lookback))
    max_src = _t(bars[i - 1])
    rec_max = int(signal.get("channel_max_source_open_ts", -1))
    if rec_max > ts or rec_max != max_src:
        raise MatrixNegativeControlError(code, f"channel_max_source_open_ts {rec_max} != expected {max_src} or > {ts}")
    if abs(float(signal["upper_channel"]) - u) > 1e-12 or abs(float(signal["lower_channel"]) - lo) > 1e-12:
        raise MatrixNegativeControlError(code, "attached channel differs from causal prior-window channel")
    return True


def verify_a3_reverse_channel_pit(bars: Sequence[Mapping[str, Any]], j: int, exit_lookback: int, recorded_upper: float, recorded_lower: float) -> bool:
    if j < int(exit_lookback):
        raise MatrixNegativeControlError("A3_ASSERT_REVERSE_CHANNEL_PIT", "insufficient warmup")
    u, lo = donchian_prior_channel(bars, j, int(exit_lookback))
    if abs(float(recorded_upper) - u) > 1e-12 or abs(float(recorded_lower) - lo) > 1e-12:
        raise MatrixNegativeControlError("A3_ASSERT_REVERSE_CHANNEL_PIT", "reverse channel includes current/future bar")
    return True


def simulate_a3_position(
    bars: Sequence[Mapping[str, Any]],
    fill_index: int,
    side: str,
    stop_atr_mult: float,
    exit_lookback: int,
    max_exit_index_exclusive: int,
    qty: float = 1.0,
    atr_period: int = 14,
    gap_through_stop: bool = False,
    atr_value_at_signal: float | None = None,
) -> dict[str, Any]:
    """A3 持仓模拟：fill bar 开盘进入（``bars[fill_index]["o"]``），初始止损 ``2*ATR``（或参数 ``stop_atr_mult``）。

    - 持仓每根 bar 先查初始止损 intrabar 触发（主口径 exact stop；``gap_through_stop=True`` 时 ``min(open,stop)`` LONG / ``max(open,stop)`` SHORT 跳空压力）；
    - 未触发止损则在收盘检查反向 ``exit_lookback`` Donchian 通道（严格排除当根 bar）突破：下一根 bar 开盘平仓（绝不按信号 bar 收盘价平仓）；
    - 若到达预 v2 允许的最后一根 bar（``max_exit_index_exclusive - 1``）仍未平，按该 bar 收盘价行政 MTM（``ADMIN_PRE_V2_CUTOFF_MTM``，``right_censored=True``），绝不读取后续 bar。
    """
    sig_i = fill_index - 1
    if fill_index < 1 or fill_index >= max_exit_index_exclusive:
        raise ValueError("invalid fill_index or max_exit_index_exclusive")
    if atr_value_at_signal is not None:
        atr_sig = float(atr_value_at_signal)
    else:
        atr_arr = atr_series(bars[:fill_index], period=atr_period)
        atr_sig = atr_arr[sig_i]
    if atr_sig is None or atr_sig <= 0:
        raise ValueError("ATR at signal is None or non-positive")
    entry_price = _o(bars[fill_index])
    stop_dist = float(stop_atr_mult) * float(atr_sig)
    stop_price = entry_price - stop_dist if side == "LONG" else entry_price + stop_dist
    qty = float(qty)
    mfe_p = 0.0
    mae_p = 0.0
    closed = False
    exit_price = None
    exit_bar_ts = None
    exit_reason = None
    right_censored = False
    exit_mode = None
    bars_held = 0
    last_j = fill_index - 1

    def _gross_at(px: float) -> float:
        return (px - entry_price) * qty if side == "LONG" else (entry_price - px) * qty

    j = fill_index
    while j < int(max_exit_index_exclusive):
        b = bars[j]
        h, l, o, c = _h(b), _l(b), _o(b), _c(b)
        if side == "LONG":
            mfe_p = max(mfe_p, h - entry_price)
            mae_p = max(mae_p, entry_price - l)
            stop_hit = l <= stop_price
        else:
            mfe_p = max(mfe_p, entry_price - l)
            mae_p = max(mae_p, h - entry_price)
            stop_hit = h >= stop_price
        last_j = j
        bars_held = j - fill_index + 1
        if stop_hit:
            if gap_through_stop:
                fill_p = min(o, stop_price) if side == "LONG" else max(o, stop_price)
            else:
                fill_p = stop_price
            exit_price = float(fill_p)
            exit_bar_ts = _t(b)
            exit_reason = "INITIAL_STOP_HIT_GAP_STRESS" if (gap_through_stop and abs(exit_price - stop_price) > 1e-12) else "INITIAL_STOP_HIT"
            exit_mode = "INTRABAR_STOP"
            closed = True
            break
        if j >= int(exit_lookback):
            u_rev, l_rev = donchian_prior_channel(bars, j, int(exit_lookback))
            rev = (c < l_rev) if side == "LONG" else (c > u_rev)
            if rev:
                if j + 1 < int(max_exit_index_exclusive) and (j + 1) < len(bars):
                    nb = bars[j + 1]
                    # next bar open price only (do not read next bar high/low/close for excursion)
                    exit_price = _o(nb)
                    exit_bar_ts = _t(nb)
                    exit_reason = "REVERSE_CHANNEL_EXIT"
                    exit_mode = "NEXT_BAR_OPEN_AFTER_REVERSE_SIGNAL"
                    exit_signal_close_ts = _t(b) + 900
                    closed = True
                    bars_held = (j + 1) - fill_index
                    return {
                        "entry_price": entry_price, "fill_bar_ts": _t(bars[fill_index]),
                        "stop_price": stop_price, "atr_at_signal": float(atr_sig), "qty": qty,
                        "exit_price": exit_price, "exit_bar_ts": exit_bar_ts,
                        "exit_signal_bar_ts": _t(b), "exit_signal_bar_close_ts": exit_signal_close_ts,
                        "exit_reason": exit_reason, "exit_mode": exit_mode,
                        "right_censored": False, "gross_pnl": _gross_at(exit_price),
                        "mfe_usdt": max(0.0, mfe_p * qty), "mae_usdt": max(0.0, mae_p * qty),
                        "holding_bars": bars_held, "last_bar_open_ts_used": max(_t(b), exit_bar_ts),
                        "initial_risk_usdt": abs(entry_price - stop_price) * qty,
                        "reverse_channel_upper": u_rev, "reverse_channel_lower": l_rev,
                    }
        j += 1

    # admin MTM at last allowed pre-v2 bar close (never read a later bar)
    last_b = bars[last_j]
    exit_price = _c(last_b)
    exit_bar_ts = _t(last_b)
    exit_reason = "ADMIN_PRE_V2_CUTOFF_MTM"
    exit_mode = "ADMIN_MTM_AT_LAST_PRE_V2_CLOSE"
    right_censored = True
    return {
        "entry_price": entry_price, "fill_bar_ts": _t(bars[fill_index]),
        "stop_price": stop_price, "atr_at_signal": float(atr_sig), "qty": qty,
        "exit_price": exit_price, "exit_bar_ts": exit_bar_ts,
        "exit_signal_bar_ts": None, "exit_signal_bar_close_ts": None,
        "exit_reason": exit_reason, "exit_mode": exit_mode,
        "right_censored": right_censored, "gross_pnl": _gross_at(exit_price),
        "mfe_usdt": max(0.0, mfe_p * qty), "mae_usdt": max(0.0, mae_p * qty),
        "holding_bars": max(1, last_j - fill_index + 1),
        "last_bar_open_ts_used": _t(last_b),
        "initial_risk_usdt": abs(entry_price - stop_price) * qty,
        "initial_stop_price": stop_price,
    }


# ---------------------------------------------------------------------------
# A4: rolling PIT beta and residuals
# ---------------------------------------------------------------------------

def compute_pit_betas(
    btc_bars_1h: Sequence[Mapping[str, Any]],
    asset_bars_1h: Sequence[Mapping[str, Any]],
    params: Mapping[str, Any],
) -> dict[int, dict[str, Any] | None]:
    """对齐时间戳简单收益 ``r=c/c_prev-1``（要求相邻 1h 连续），Winsorize ``±ret_clip`` 后滚动 OLS beta。

    ``betas[t]`` 使用截至 bar 开盘 ``t`` 当根收盘 ``t+3600`` 为止的最近 ``W=beta_window`` 个收益（含 ``t`` 对应收益），
    故 ``max_source_close_ts = t + 3600``；只有 ``decision_ts >= t + 3600`` 时才可用（``verify_a4_beta_pit`` 强制）。
    """
    w = int(params["beta_window"])
    clip = float(params["ret_clip"])
    btc_map = {_t(b): _c(b) for b in btc_bars_1h}
    asset_map = {_t(b): _c(b) for b in asset_bars_1h}
    common_ts = sorted(set(btc_map) & set(asset_map))
    rb_raw: list[float | None] = []
    ra_raw: list[float | None] = []
    ts_ret: list[int] = []
    for i, t in enumerate(common_ts):
        if i == 0 or t - common_ts[i - 1] != 3600:
            ts_ret.append(t)
            rb_raw.append(None)
            ra_raw.append(None)
            continue
        c0 = btc_map[common_ts[i - 1]]
        c1 = asset_map[common_ts[i - 1]]
        if c0 <= 0 or c1 <= 0:
            ts_ret.append(t)
            rb_raw.append(None)
            ra_raw.append(None)
            continue
        ts_ret.append(t)
        rb_raw.append(float(btc_map[t]) / c0 - 1.0)
        ra_raw.append(float(asset_map[t]) / c1 - 1.0)
    n = len(ts_ret)
    out: dict[int, dict[str, Any] | None] = {}
    for i in range(n):
        t = ts_ret[i]
        beta = None
        rc = "INSUFFICIENT_BETA_WINDOW"
        win = 0
        if i + 1 >= w:
            idxs = list(range(i - w + 1, i + 1))
            if all(rb_raw[k] is not None and ra_raw[k] is not None for k in idxs):
                xs = [max(-clip, min(clip, float(rb_raw[k]))) for k in idxs]
                ys = [max(-clip, min(clip, float(ra_raw[k]))) for k in idxs]
                mx = sum(xs) / w
                my = sum(ys) / w
                cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / w
                var = sum((x - mx) ** 2 for x in xs) / w
                win = w
                if var > 0:
                    beta = cov / var
                    rc = "OK_OLS_BETA_WINDOW_W"
                else:
                    rc = "BTC_RETURN_VAR_ZERO"
        out[t] = {
            "t": t, "beta": beta, "max_source_close_ts": t + 3600,
            "window_n": win, "reason_code": rc,
            "r_btc": rb_raw[i], "r_asset": ra_raw[i],
        }
    return out


def verify_a4_beta_pit(beta_record: Mapping[str, Any], decision_ts: float | int) -> bool:
    if beta_record.get("beta") is None or int(beta_record["max_source_close_ts"]) > int(decision_ts):
        raise MatrixNegativeControlError("A4_ASSERT_BETA_WINDOW_PAST_ONLY", f"beta max close {beta_record.get('max_source_close_ts')} > decision {decision_ts} or beta None")
    if int(beta_record["max_source_close_ts"]) != int(beta_record["t"]) + 3600:
        raise MatrixNegativeControlError("A4_ASSERT_BETA_WINDOW_PAST_ONLY", "beta max_source_close_ts inconsistent with bar close")
    return True


def verify_a4_beta_alignment(
    ts_list: Sequence[int], attached_betas: Sequence[float], expected_map: Mapping[int, float], tol: float = 1e-9
) -> bool:
    if len(ts_list) != len(attached_betas):
        raise MatrixNegativeControlError("A4_ASSERT_BETA_TIMESTAMP_ALIGNMENT", "length mismatch")
    for t, b in zip(ts_list, attached_betas):
        exp = expected_map.get(int(t))
        if exp is None or b is None or abs(float(b) - float(exp)) > tol:
            raise MatrixNegativeControlError("A4_ASSERT_BETA_TIMESTAMP_ALIGNMENT", f"beta mismatch at t={t}: {b} vs {exp}")
    return True


# ---------------------------------------------------------------------------
# A8: funding as-of alignment & cashflow pure helpers
# ---------------------------------------------------------------------------

def funding_cashflow_usdt(side: str, qty: float, price_ref: float, funding_rate: float) -> float:
    """Task 3 预注册现金流符号公式 ``-sign * qty * price_ref * rate``（sign=+1 LONG, -1 SHORT；rate>0 时 LONG 支付、SHORT 收取）。"""
    s = 1.0 if side == "LONG" else -1.0
    return -s * float(qty) * float(price_ref) * float(funding_rate)


def verify_a8_funding_asof_alignment(
    original_funding_rows: Sequence[Mapping[str, Any]],
    attached_matched_ts_by_grid: Mapping[int, int | None],
    grid_ts_list: Sequence[int],
) -> bool:
    """验证 attached as-of 匹配结算时刻与原始不可变资金费计划重算的最近 ``funding_time_s <= t`` 完全一致。"""
    sched = sorted(int(r["funding_time_s"]) for r in original_funding_rows)
    for t in grid_ts_list:
        idx = bisect.bisect_right(sched, int(t)) - 1
        exp = sched[idx] if idx >= 0 else None
        got = attached_matched_ts_by_grid.get(int(t))
        if got != exp:
            raise MatrixNegativeControlError(
                "A8_ASSERT_FUNDING_ASOF_ALIGNMENT",
                f"grid t={t}: attached funding ts {got} != immutable schedule expected {exp}",
            )
    return True


# ---------------------------------------------------------------------------
# A9: failed breakout reversal (full potential denominator)
# ---------------------------------------------------------------------------

def generate_a9_signals(
    bars: Sequence[Mapping[str, Any]], symbol: str, params: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """失败突破反向信号（签名仅 ``bars, symbol, params``，绝不接收原持仓/止损历史）。

    - 潜在突破事件：bar ``b`` ``high > prior_high_N``（向上突破触碰 → 反向候选 SHORT）或 ``low < prior_low_N``（向下触碰 → 反向候选 LONG），
      其中 ``prior_high_N/prior_low_N`` 严格取 ``bars[b-N:b]``（剔除当根 b）。
    - 每个潜在事件独立一行：``event_id = f"{symbol}:{t_b}:{reversal_side}"``。
    - 冷却：距上次实际触发信号 bar 索引差 ``< cooldown_bars`` 的事件标 ``COOLDOWN_ACTIVE_AFTER_SIGNAL``（仍在分母）。
    - 触发窗口：``j ∈ [b, b+K-1]``，取**第一根**满足收盘回到事件参考通道内的 bar（向上假突破 ``c[j] < prior_high_N`` → SHORT；
      向下假突破 ``c[j] > prior_low_N`` → LONG）；若该首根收回 bar 成交量比 ``v_b / median(v_{b-vol_lookback:b}) >= vol_ratio_min``
      则触发信号，否则该事件以 ``BREAKOUT_VOLUME_BELOW_PREREG_MIN`` 不触发（不延后继续找）。
    - 信号入场锚点：触发 bar ``j`` 收盘后下一根 15m bar 开盘 ``expected_fill_time = t_j + 900``。
    """
    n = int(params["N"])
    k = int(params["K"])
    vlb = int(params["vol_lookback"])
    vmin = float(params["vol_ratio_min"])
    cd = int(params["cooldown_bars"])
    events: list[dict[str, Any]] = []
    signals: list[dict[str, Any]] = []
    last_trig_j: int | None = None

    touches: list[tuple[int, str, float, float]] = []
    for b in range(max(n, vlb), len(bars)):
        u, lo = donchian_prior_channel(bars, b, n)
        if _h(bars[b]) > u:
            touches.append((b, "SHORT", u, lo))
        if _l(bars[b]) < lo:
            touches.append((b, "LONG", u, lo))

    # Process in chronological bar order (touches already appended in b order; SHORT then LONG deterministic)
    for b_idx, rev_side, prior_u, prior_lo in touches:
        t_b = _t(bars[b_idx])
        eid = f"{symbol}:{t_b}:{rev_side}"
        vb = float(bars[b_idx].get("v", bars[b_idx].get("volume", 0.0)))
        vseg = [float(bars[j].get("v", bars[j].get("volume", 0.0))) for j in range(max(0, b_idx - vlb), b_idx)]
        vmed = float(statistics.median(vseg)) if vseg else None
        vratio = (vb / vmed) if (vmed and vmed > 0) else None
        base_ev = {
            "event_id": eid, "symbol": symbol, "breakout_bar_ts": t_b,
            "direction": rev_side, "prior_high_N": prior_u, "prior_low_N": prior_lo,
            "volume_ratio": vratio, "vol_ratio_min": vmin, "K": k, "N": n,
        }
        if last_trig_j is not None and (b_idx - last_trig_j) < cd:
            events.append({**base_ev, "triggered_reversal": False, "trigger_bar_ts": None,
                           "non_trigger_reason_code": "COOLDOWN_ACTIVE_AFTER_SIGNAL"})
            continue

        window_end = min(b_idx + k - 1, len(bars) - 1)
        full_window_available = (b_idx + k - 1) <= (len(bars) - 1)
        trig_j = None
        vol_fail_j = None
        for j in range(b_idx, window_end + 1):
            cj = _c(bars[j])
            reenter = (cj < prior_u) if rev_side == "SHORT" else (cj > prior_lo)
            if reenter:
                if vratio is not None and vratio >= vmin:
                    trig_j = j
                else:
                    vol_fail_j = j
                break
        if trig_j is not None:
            t_j = _t(bars[trig_j])
            seg_ext = bars[b_idx:trig_j + 1]
            extreme = max(_h(x) for x in seg_ext) if rev_side == "SHORT" else min(_l(x) for x in seg_ext)
            events.append({
                **base_ev, "triggered_reversal": True, "trigger_bar_ts": t_j,
                "non_trigger_reason_code": "TRIGGERED",
            })
            signals.append({
                "symbol": symbol, "event_id": eid, "side": rev_side,
                "breakout_bar_ts": t_b, "trigger_bar_ts": t_j,
                "signal_bar_open_ts": t_j, "signal_time": t_j,
                "signal_bar_close_ts": t_j + 900, "decision_time": t_j + 900,
                "expected_fill_time": t_j + 900, "fill_bar_open_ts": t_j + 900,
                "fill_anchor": "next_bar_open_after_trigger_close",
                "prior_high_N": prior_u, "prior_low_N": prior_lo,
                "volume_ratio": vratio, "vol_ratio_min": vmin,
                "stop_extreme_price": extreme,
                "trigger_close": _c(bars[trig_j]),
            })
            last_trig_j = trig_j
        else:
            if vol_fail_j is not None:
                rc = "BREAKOUT_VOLUME_BELOW_PREREG_MIN"
            elif not full_window_available:
                rc = "INSUFFICIENT_K_WINDOW_BARS_PRE_V2_CUTOFF"
            else:
                rc = "CLOSE_DID_NOT_REENTER_WITHIN_K"
            events.append({**base_ev, "triggered_reversal": False, "trigger_bar_ts": None, "non_trigger_reason_code": rc})
    return events, signals


def verify_a9_event_timestamp_alignment(
    bars: Sequence[Mapping[str, Any]], signals: Sequence[Mapping[str, Any]], params: Mapping[str, Any]
) -> bool:
    """重算潜在突破事件 bar 与**首根**窗口内收回触发 bar，验证信号时间戳配对（±1 bar 平移负控必红）。"""
    code = "A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT"
    n = int(params["N"])
    k = int(params["K"])
    t_to_idx = {_t(b): i for i, b in enumerate(bars)}
    for s in signals:
        sym = s.get("symbol")
        b_ts = s.get("breakout_bar_ts")
        j_ts = s.get("trigger_bar_ts", s.get("signal_bar_open_ts"))
        b_idx = t_to_idx.get(b_ts)
        j_idx = t_to_idx.get(j_ts)
        if b_idx is None or j_idx is None or b_idx < n:
            raise MatrixNegativeControlError(code, f"breakout/trigger ts not found: {b_ts}, {j_ts}")
        if not (b_idx <= j_idx <= b_idx + k - 1):
            raise MatrixNegativeControlError(code, f"trigger bar index {j_idx} outside [{b_idx}, {b_idx+k-1}]")
        if int(s["signal_bar_open_ts"]) != int(j_ts) or int(s["decision_time"]) != int(j_ts) + 900 or int(s["expected_fill_time"]) != int(j_ts) + 900:
            raise MatrixNegativeControlError(code, "decision/fill anchors inconsistent with trigger bar close")
        u, lo = donchian_prior_channel(bars, b_idx, n)
        side = s.get("side")
        if side == "SHORT":
            if not (_h(bars[b_idx]) > u and _c(bars[j_idx]) < u):
                raise MatrixNegativeControlError(code, "upside-fail reentry condition false at recorded bars")
            # first close-reentry in [b, j) must NOT exist
            for earlier in range(b_idx, j_idx):
                if _c(bars[earlier]) < u:
                    raise MatrixNegativeControlError(code, "recorded trigger is not first close re-entry bar")
        elif side == "LONG":
            if not (_l(bars[b_idx]) < lo and _c(bars[j_idx]) > lo):
                raise MatrixNegativeControlError(code, "downside-fail reentry condition false at recorded bars")
            for earlier in range(b_idx, j_idx):
                if _c(bars[earlier]) > lo:
                    raise MatrixNegativeControlError(code, "recorded trigger is not first close re-entry bar")
        else:
            raise MatrixNegativeControlError(code, f"invalid side {side}")
        expected_eid = f"{sym}:{int(b_ts)}:{side}"
        if s.get("event_id") != expected_eid:
            raise MatrixNegativeControlError(code, f"event_id mismatch: {s.get('event_id')} != {expected_eid}")
        if s.get("prior_high_N") is not None and (abs(float(s["prior_high_N"]) - u) > 1e-12 or abs(float(s["prior_low_N"]) - lo) > 1e-12):
            raise MatrixNegativeControlError(code, "recorded channel values mismatch event bar channel")
    return True
