"""Task 4 PIT 防前视 harness、纯指标函数、PIT 五类负控与 PIT universe 构建。

纯 Python 标准库；只读历史 ``logs/`` manifest 与本地冻结缓存；无任何网络或生产副作用。

时间锚点约定：
- ``source_timestamp`` = bar 的 **开盘时间** epoch 秒（UTC）。
- 当传入 ``bar_interval_s`` 时，bar 收盘时刻为 ``source_timestamp + bar_interval_s``，必须满足
  ``published_at >= close_ts`` 且发布滞后 ``published_at - close_ts <= max_publish_lag_s``（默认 120s）。
  该双向滞后约束同时捕获：(a) 数据尚未收盘即发布（负滞后）；(b) 特征 bar 时间戳被人为前移/backdate
  （真实 published_at 不变时滞后膨胀为 ``interval + 实际延迟``，超过 ``max_publish_lag_s``）。
"""
from __future__ import annotations

import bisect
import datetime as dt
import hashlib
import json
import math
import random
import statistics
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

UTC = dt.timezone.utc
ROOT = Path(__file__).resolve().parents[3]

PIT_ASSERT_FEATURE_SCHEMA_SIX_FIELDS = "PIT_ASSERT_FEATURE_SCHEMA_SIX_FIELDS"
PIT_ASSERT_FEATURE_NUMERIC_FINITE = "PIT_ASSERT_FEATURE_NUMERIC_FINITE"
PIT_ASSERT_BAR_CLOSE_BEFORE_PUBLICATION = "PIT_ASSERT_BAR_CLOSE_BEFORE_PUBLICATION"
PIT_ASSERT_BAR_PUBLICATION_LAG_BOUNDS = "PIT_ASSERT_BAR_PUBLICATION_LAG_BOUNDS"
PIT_ASSERT_OBSERVATION_CHAIN_ORDER = "PIT_ASSERT_OBSERVATION_CHAIN_ORDER"
PIT_ASSERT_PUBLICATION_LE_CUTOFF = "PIT_ASSERT_PUBLICATION_LE_CUTOFF"
PIT_ASSERT_UTC_EPOCH_SECONDS = "PIT_ASSERT_UTC_EPOCH_SECONDS"
PIT_ASSERT_MONOTONIC_TIMESTAMPS = "PIT_ASSERT_MONOTONIC_TIMESTAMPS"
PIT_ASSERT_NO_DUPLICATE_RIGHT_TS = "PIT_ASSERT_NO_DUPLICATE_RIGHT_TS"
PIT_ASSERT_GRID_COVERAGE_NO_GAP = "PIT_ASSERT_GRID_COVERAGE_NO_GAP"
PIT_ASSERT_NO_BACKFILL_REWRITE = "PIT_ASSERT_NO_BACKFILL_REWRITE"

FEATURE_SIX_KEYS = frozenset({
    "feature_value", "source_timestamp", "published_at", "observed_at", "computed_at", "as_of_cutoff",
})
TIME_KEYS_SIX = ("source_timestamp", "published_at", "observed_at", "computed_at", "as_of_cutoff")


class PITAssertionError(Exception):
    """PIT 领域断言异常；``.code`` 为预注册的断言/失败原因码（非 TypeError/ImportError 等程序 bug）。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        super().__init__(f"{self.code}: {detail}" if detail else self.code)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def quantile_linear(values: Sequence[float], q: float) -> float | None:
    raw = list(values)
    for v in raw:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise ValueError(f"quantile_linear requires finite numeric values, got {v!r}")
    xs = sorted(float(v) for v in raw)
    if not xs:
        return None
    if isinstance(q, bool) or not math.isfinite(float(q)) or not (0.0 <= float(q) <= 1.0):
        raise ValueError(f"q out of [0,1]: {q}")
    if len(xs) == 1:
        return xs[0]
    pos = float(q) * (len(xs) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(xs) - 1)
    return float(xs[lo] + (xs[hi] - xs[lo]) * (pos - lo))


def make_feature(
    feature_value: Any,
    source_timestamp: Any,
    published_at: Any,
    observed_at: Any,
    computed_at: Any,
    as_of_cutoff: Any,
) -> dict[str, Any]:
    """构造严格六字段特征信封（不添加任何额外 key）。"""
    return {
        "feature_value": feature_value,
        "source_timestamp": source_timestamp,
        "published_at": published_at,
        "observed_at": observed_at,
        "computed_at": computed_at,
        "as_of_cutoff": as_of_cutoff,
    }


def validate_feature_pit(
    feature: Mapping[str, Any],
    bar_interval_s: int | float | None = None,
    as_of_cutoff: int | float | None = None,
    max_publish_lag_s: float = 120.0,
) -> bool:
    """验证六字段 schema、bar 收盘/发布滞后边界、观测计算单调链、截止时间因果性。"""
    if not isinstance(feature, Mapping) or set(feature.keys()) != FEATURE_SIX_KEYS:
        raise PITAssertionError(PIT_ASSERT_FEATURE_SCHEMA_SIX_FIELDS, f"keys={sorted(feature.keys()) if isinstance(feature, Mapping) else type(feature)}")
    for k in TIME_KEYS_SIX:
        if not _is_num(feature[k]):
            raise PITAssertionError(PIT_ASSERT_FEATURE_NUMERIC_FINITE, f"{k}={feature[k]!r}")
    src = float(feature["source_timestamp"])
    pub = float(feature["published_at"])
    obs = float(feature["observed_at"])
    comp = float(feature["computed_at"])
    cutoff = float(as_of_cutoff if as_of_cutoff is not None else feature["as_of_cutoff"])
    if not _is_num(cutoff):
        raise PITAssertionError(PIT_ASSERT_FEATURE_NUMERIC_FINITE, "as_of_cutoff invalid")
    if not (pub <= obs <= comp):
        raise PITAssertionError(PIT_ASSERT_OBSERVATION_CHAIN_ORDER, f"pub={pub} obs={obs} comp={comp}")
    if pub > cutoff or comp > cutoff:
        raise PITAssertionError(PIT_ASSERT_PUBLICATION_LE_CUTOFF, f"pub={pub} comp={comp} cutoff={cutoff}")
    if bar_interval_s is not None:
        close_ts = src + float(bar_interval_s)
        if pub < close_ts:
            raise PITAssertionError(PIT_ASSERT_BAR_CLOSE_BEFORE_PUBLICATION, f"pub={pub} < close={close_ts}")
        lag = pub - close_ts
        if lag > float(max_publish_lag_s):
            raise PITAssertionError(
                PIT_ASSERT_BAR_PUBLICATION_LAG_BOUNDS,
                f"publish lag {lag}s exceeds max {max_publish_lag_s}s (feature bar backdated or delayed)",
            )
    return True


def _check_ts_key(v: Any) -> float:
    if not _is_num(v):
        raise PITAssertionError(PIT_ASSERT_UTC_EPOCH_SECONDS, f"non numeric epoch timestamp {v!r}")
    return float(v)


def merge_asof(
    left_rows: Sequence[Mapping[str, Any]],
    right_rows: Sequence[Mapping[str, Any]],
    left_time_key: str = "as_of_cutoff",
    right_time_key: str = "published_at",
    tolerance_s: float | None = None,
    max_staleness_s: float | None = None,
    direction: str = "backward",
) -> list[dict[str, Any]]:
    """严格 backward as-of 合并（只匹配 ``right_ts <= left_ts``，绝不匹配未来右表行）。"""
    if direction != "backward":
        raise ValueError(f"direction must be 'backward', got {direction!r}")
    lt = [_check_ts_key(r[left_time_key]) for r in left_rows]
    rt = [_check_ts_key(r[right_time_key]) for r in right_rows]
    for i in range(1, len(lt)):
        if lt[i] < lt[i - 1]:
            raise PITAssertionError(PIT_ASSERT_MONOTONIC_TIMESTAMPS, f"left[{i}]={lt[i]} < left[{i-1}]={lt[i-1]}")
    for i in range(1, len(rt)):
        if rt[i] < rt[i - 1]:
            raise PITAssertionError(PIT_ASSERT_MONOTONIC_TIMESTAMPS, f"right[{i}]={rt[i]} < right[{i-1}]={rt[i-1]}")
        if rt[i] == rt[i - 1]:
            raise PITAssertionError(PIT_ASSERT_NO_DUPLICATE_RIGHT_TS, f"duplicate right ts {rt[i]}")
    tol = max_staleness_s if max_staleness_s is not None else tolerance_s
    out: list[dict[str, Any]] = []
    for i, l in enumerate(left_rows):
        idx = bisect.bisect_right(rt, lt[i]) - 1
        if idx < 0:
            out.append({
                "left_index": i, "left_time": l[left_time_key], "right_ts": None,
                "lag_s": None, "match_status": "NO_PRIOR_ROW", "feature": None,
            })
            continue
        matched_ts = rt[idx]
        lag = lt[i] - matched_ts
        if tol is not None and lag > float(tol):
            out.append({
                "left_index": i, "left_time": l[left_time_key], "right_ts": matched_ts,
                "lag_s": lag, "match_status": "STALENESS_EXCEEDED", "feature": None,
            })
        else:
            out.append({
                "left_index": i, "left_time": l[left_time_key], "right_ts": matched_ts,
                "lag_s": lag, "match_status": "MATCHED", "feature": right_rows[idx],
            })
    return out


def assert_grid_coverage(
    merge_results: Sequence[Mapping[str, Any]],
    expected_times: Sequence[Any],
    max_gap_s: float | None = None,
    max_staleness_s: float | None = None,
) -> bool:
    """断言每个期望网格时刻都有 MATCHED 先验特征，且 lag 不超过阈值（删除中间数据负控命中点）。"""
    max_lag = max_staleness_s if max_staleness_s is not None else max_gap_s
    by_t = {float(r["left_time"]): r for r in merge_results}
    for t in expected_times:
        key = float(t)
        rec = by_t.get(key)
        if rec is None or rec.get("match_status") != "MATCHED" or rec.get("feature") is None:
            raise PITAssertionError(
                PIT_ASSERT_GRID_COVERAGE_NO_GAP,
                f"grid time {key} unmatched (status={rec.get('match_status') if rec else 'MISSING_LEFT'})",
            )
        if max_lag is not None and (rec.get("lag_s") is None or float(rec["lag_s"]) > float(max_lag)):
            raise PITAssertionError(
                PIT_ASSERT_GRID_COVERAGE_NO_GAP,
                f"grid time {key} lag {rec.get('lag_s')} > max_gap {max_lag}",
            )
    return True


def rolling_quantile_at(
    values: Sequence[float | None],
    i: int,
    window: int,
    q: float,
    min_periods: int | None = None,
) -> float | None:
    """截至索引 ``i`` 的滚动分位数，严格只取 ``values[max(0, i-window):i]``（剔除当根 ``values[i]``）。"""
    if i <= 0:
        return None
    mp = int(min_periods) if min_periods is not None else int(window)
    seg = [float(v) for v in values[max(0, i - int(window)):i] if v is not None]
    if len(seg) < mp or not seg:
        return None
    return quantile_linear(seg, q)


def cross_sectional_zscore_at_time(
    feature_rows_at_ts: Sequence[Mapping[str, Any]],
    as_of_cutoff: float | int,
    value_key: str = "feature_value",
) -> list[dict[str, Any]]:
    """同一时点 PIT 横截面 z-score；所有输入特征必须通过 ``published_at/computed_at <= as_of_cutoff`` 校验。"""
    vals: list[float] = []
    clean_rows: list[Mapping[str, Any]] = []
    for f in feature_rows_at_ts:
        validate_feature_pit(f, as_of_cutoff=as_of_cutoff)
        v = f[value_key]
        if _is_num(v):
            vals.append(float(v))
            clean_rows.append(f)
    n = len(vals)
    mean = sum(vals) / n if n else None
    var = sum((v - mean) ** 2 for v in vals) / n if n else None
    std = math.sqrt(var) if var is not None else None
    out = []
    for f in clean_rows:
        v = float(f[value_key])
        out.append({
            "feature_value": v,
            "zscore": (v - mean) / std if (std and std > 0) else 0.0,
            "cross_sectional_n": n,
            "cross_sectional_mean": mean,
            "cross_sectional_std": std,
            "published_at": f["published_at"],
        })
    return out


# ---------------------------------------------------------------------------
# Pure causal indicators
# ---------------------------------------------------------------------------

def _bar_val(b: Mapping[str, Any], short: str, long_name: str) -> float:
    v = b.get(short, b.get(long_name))
    return float(v)


def ema_series(values: Sequence[float | None], span: int) -> list[float | None]:
    """标准递归 EMA：``alpha=2/(span+1)``，种子 ``ema_0 = 首个非 None 值``，None 沿用前值（不前填未来）。"""
    if span < 1:
        raise ValueError("span must be >= 1")
    alpha = 2.0 / (float(span) + 1.0)
    ema: float | None = None
    out: list[float | None] = []
    for v in values:
        if v is not None:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
                raise ValueError(f"ema_series requires finite values or None, got {v!r}")
            x = float(v)
            ema = x if ema is None else alpha * x + (1.0 - alpha) * ema
        out.append(ema)
    return out


def sma(values: Sequence[float | None], n: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(values)):
        seg = values[max(0, i - n + 1):i + 1]
        if i + 1 >= n and all(v is not None for v in seg):
            out.append(sum(float(v) for v in seg) / float(n))
        else:
            out.append(None)
    return out


def atr_series(bars: Sequence[Mapping[str, Any]], period: int = 14, method: str = "wilder") -> list[float | None]:
    """Wilder ATR：``TR_0 = h_0 - l_0``，``TR_i = max(h-l, |h-c_prev|, |l-c_prev|)``。

    精确种子：``ATR[period-1] = mean(TR[0:period])``（前 ``period`` 个 TR 的简单均值），
    ``ATR[i] = (ATR[i-1]*(period-1) + TR[i])/period`` for ``i >= period``，``i < period-1`` 为 None。
    """
    if method != "wilder":
        raise ValueError(f"only wilder ATR supported, got {method!r}")
    if period < 1:
        raise ValueError("period must be >= 1")
    trs: list[float] = []
    prev_c: float | None = None
    for b in bars:
        h = _bar_val(b, "h", "high")
        l = _bar_val(b, "l", "low")
        c = _bar_val(b, "c", "close")
        tr = (h - l) if prev_c is None else max(h - l, abs(h - prev_c), abs(l - prev_c))
        trs.append(float(tr))
        prev_c = c
    out: list[float | None] = [None] * len(bars)
    if len(trs) < period:
        return out
    atr = sum(trs[:period]) / float(period)
    out[period - 1] = atr
    for i in range(period, len(trs)):
        atr = (atr * (period - 1) + trs[i]) / float(period)
        out[i] = atr
    return out


def donchian_prior_channel(bars: Sequence[Mapping[str, Any]], i: int, lookback: int) -> tuple[float, float]:
    """前 ``lookback`` 根 Donchian 通道，严格排除当前 bar ``bars[i]``：取 ``bars[i-lookback:i]``。"""
    if lookback < 1:
        raise ValueError("lookback must be >= 1")
    if i < lookback:
        raise ValueError(f"insufficient warmup for Donchian: i={i} < lookback={lookback}")
    seg = bars[i - lookback:i]
    upper = max(_bar_val(b, "h", "high") for b in seg)
    lower = min(_bar_val(b, "l", "low") for b in seg)
    return float(upper), float(lower)


def check_truncation_invariance(
    feature_fn: Callable[[Sequence[Any]], Sequence[Any]],
    bars_or_values: Sequence[Any],
    cutoffs: Sequence[int],
) -> dict[str, Any]:
    """比较完整序列特征与前缀截断 ``bars[:k]`` 在重叠区间 ``[0:k]`` 的一致性（因果特征应 bit-identical）。"""
    full = feature_fn(bars_or_values)
    violations = 0
    compared = 0
    max_diff = 0.0
    for k in cutoffs:
        part = feature_fn(bars_or_values[:k])
        for j in range(min(k, len(part), len(full))):
            a, b = part[j], full[j]
            if a is None and b is None:
                compared += 1
                continue
            if (a is None) != (b is None):
                violations += 1
                compared += 1
                continue
            diff = abs(float(a) - float(b))
            compared += 1
            if diff > max_diff:
                max_diff = diff
            if diff > 0.0:
                violations += 1
    return {
        "truncation_violation_count": violations,
        "compared_points_n": compared,
        "max_abs_diff": max_diff,
        "cutoffs_checked": list(cutoffs),
    }


def check_ema_startup_stability(
    values_common_tail: Sequence[float],
    warmup_series_a: Sequence[float],
    warmup_series_b: Sequence[float],
    span: int,
    burn_in_bars: int,
    abs_tol: float,
) -> dict[str, Any]:
    """不同 startup 历史长度 EMA 在公共评估尾段 ``burn_in_bars`` 之后收敛稳定性检查。"""
    ea = ema_series(list(warmup_series_a) + list(values_common_tail), span)
    eb = ema_series(list(warmup_series_b) + list(values_common_tail), span)
    start_a = len(warmup_series_a)
    start_b = len(warmup_series_b)
    tail_n = len(values_common_tail)
    max_after = 0.0
    max_init = 0.0
    compared_after = 0
    for j in range(tail_n):
        va = ea[start_a + j]
        vb = eb[start_b + j]
        if va is None or vb is None:
            continue
        d = abs(float(va) - float(vb))
        if j >= burn_in_bars:
            max_after = max(max_after, d)
            compared_after += 1
        else:
            max_init = max(max_init, d)
    alpha = 2.0 / (float(span) + 1.0)
    pool = list(warmup_series_a) + list(warmup_series_b)
    price_span = (max(pool) - min(pool)) if pool else 1.0
    decay_bound = ((1.0 - alpha) ** burn_in_bars) * max(price_span, 1.0)
    # Burn-in 后比较点数必须为 >0，杜绝公共尾长 <= burn_in_bars 时空泛通过
    enough_tail = compared_after > 0
    ok = bool(enough_tail and max_after <= float(abs_tol))
    return {
        "ema_startup_stability_pass": ok,
        "ema_stability_ok": ok,
        "reason_code": (None if ok else ("INSUFFICIENT_TAIL_AFTER_BURN_IN" if not enough_tail else "MAX_DIFF_EXCEEDS_ABS_TOL")),
        "max_abs_diff_after_burn_in": max_after,
        "max_abs_diff_initial": max_init,
        "compared_points_after_burn_in": int(compared_after),
        "abs_tol": float(abs_tol),
        "burn_in_bars": int(burn_in_bars),
        "theoretical_decay_bound": decay_bound,
        "span": int(span),
    }


def check_no_backfill_rewrite(
    point_in_time_prefix_values: Sequence[Any],
    later_full_series_values: Sequence[Any],
    tol: float = 0.0,
) -> bool:
    """同一时点已发布特征值不得被后续全量重算回填改写（前缀值逐一比对）。"""
    if len(later_full_series_values) < len(point_in_time_prefix_values):
        raise PITAssertionError(PIT_ASSERT_NO_BACKFILL_REWRITE, "later series shorter than PIT prefix")
    for idx, old in enumerate(point_in_time_prefix_values):
        new = later_full_series_values[idx]
        if old is None and new is None:
            continue
        if (old is None) != (new is None) or abs(float(old) - float(new)) > float(tol):
            raise PITAssertionError(
                PIT_ASSERT_NO_BACKFILL_REWRITE,
                f"index {idx}: historical published value {old!r} rewritten to {new!r}",
            )
    return True


# ---------------------------------------------------------------------------
# PIT 5-class injection negative controls
# ---------------------------------------------------------------------------

def build_pit_nc_case_specs() -> list[dict[str, Any]]:
    """五类负控预注册规格（assertion_id == expected_failure_reason）。"""
    specs = [
        ("NC1_FUTURE_BAR_LEAKAGE", "FUTURE_BAR_LEAKAGE", "PIT_ASSERT_PUBLICATION_LE_CUTOFF"),
        ("NC2_BACKFILL_OLD_VALUE", "BACKFILL_OLD_VALUE", "PIT_ASSERT_NO_BACKFILL_REWRITE"),
        ("NC3_ROW_ORDER_SHUFFLED", "ROW_ORDER_SHUFFLED", "PIT_ASSERT_MONOTONIC_TIMESTAMPS"),
        ("NC4_DELETE_INTERMEDIATE_DATA", "DELETE_INTERMEDIATE_DATA", "PIT_ASSERT_GRID_COVERAGE_NO_GAP"),
        ("NC5_FEATURE_BAR_SHIFTED_EARLIER", "FEATURE_BAR_SHIFTED_EARLIER", "PIT_ASSERT_BAR_PUBLICATION_LAG_BOUNDS"),
    ]
    out = []
    for cid, inj, code in specs:
        clean_input = _build_pit_nc_inputs(inj)["clean"]
        from scripts.analysis.opt20270101.prereg_common import canonical_sha256
        out.append({
            "case_id": cid,
            "injection_type": inj,
            "assertion_id": code,
            "expected_failure_reason": code,
            "expected_result": "PITAssertionError_WITH_MATCHING_CODE_AFTER_CLEAN_POSITIVE_PASS",
            "input_sha256": canonical_sha256(clean_input),
        })
    return out


def _build_pit_nc_inputs(injection_type: str) -> dict[str, Any]:
    if injection_type == "FUTURE_BAR_LEAKAGE":
        clean = ph_clean_feat = {
            "feature_value": 105.0, "source_timestamp": 10000, "published_at": 10902,
            "observed_at": 10903, "computed_at": 10904, "as_of_cutoff": 10910,
        }
        faulty = dict(ph_clean_feat, published_at=10911, observed_at=10911, computed_at=10911)
        return {"clean": clean, "faulty": faulty}
    if injection_type == "BACKFILL_OLD_VALUE":
        vals = [100.0 + i * 0.5 + math.sin(i / 5.0) for i in range(60)]
        prefix = ema_series(vals[:40], 14)[:40]
        later = ema_series(vals, 14)
        faulty_later = list(later)
        faulty_later[10] = float(faulty_later[10]) + 2.5
        return {"clean": {"prefix": prefix, "later_prefix_slice": later[:40]}, "faulty": {"prefix": prefix, "later": faulty_later}}
    if injection_type == "ROW_ORDER_SHUFFLED":
        right = [{"published_at": 900, "v": 1}, {"published_at": 1800, "v": 2}, {"published_at": 2700, "v": 3}]
        clean_left = [{"as_of_cutoff": 1800}, {"as_of_cutoff": 2700}, {"as_of_cutoff": 3600}]
        faulty_left = [{"as_of_cutoff": 2700}, {"as_of_cutoff": 1800}, {"as_of_cutoff": 3600}]
        return {"clean": {"left": clean_left, "right": right}, "faulty": {"left": faulty_left, "right": right}}
    if injection_type == "DELETE_INTERMEDIATE_DATA":
        times = [900, 1800, 2700, 3600]
        right = [{"published_at": t, "v": i} for i, t in enumerate(times)]
        left = [{"as_of_cutoff": t} for t in times]
        faulty_right = [r for r in right if r["published_at"] != 1800]
        return {"clean": {"left": left, "right": right, "times": times}, "faulty": {"left": left, "right": faulty_right, "times": times}}
    if injection_type == "FEATURE_BAR_SHIFTED_EARLIER":
        clean = {
            "feature_value": 101.0, "source_timestamp": 10000, "published_at": 10902,
            "observed_at": 10903, "computed_at": 10904, "as_of_cutoff": 10910,
        }
        faulty = dict(clean, source_timestamp=10000 - 900)
        return {"clean": clean, "faulty": faulty}
    raise ValueError(injection_type)


def _run_pit_case_payload(inj: str, payload: dict[str, Any]) -> bool:
    if inj == "FUTURE_BAR_LEAKAGE":
        return validate_feature_pit(payload, bar_interval_s=900, max_publish_lag_s=120)
    if inj == "BACKFILL_OLD_VALUE":
        later = payload["later"] if "later" in payload else payload["later_prefix_slice"]
        return check_no_backfill_rewrite(payload["prefix"], later, tol=0.0)
    if inj == "ROW_ORDER_SHUFFLED":
        return len(merge_asof(payload["left"], payload["right"])) == len(payload["left"])
    if inj == "DELETE_INTERMEDIATE_DATA":
        res = merge_asof(payload["left"], payload["right"], tolerance_s=300)
        return assert_grid_coverage(res, payload["times"], max_gap_s=300)
    if inj == "FEATURE_BAR_SHIFTED_EARLIER":
        return validate_feature_pit(payload, bar_interval_s=900, max_publish_lag_s=120)
    raise ValueError(inj)


def run_pit_negative_controls() -> dict[str, Any]:
    """纯内存执行 5 类注入负控：先跑干净正控，再验证故障输入抛出精确 ``PITAssertionError.code``。"""
    cases_out = []
    captured_n = 0
    clean_pass_n = 0
    all_matched = True
    for spec in build_pit_nc_case_specs():
        inj = spec["injection_type"]
        inputs = _build_pit_nc_inputs(inj)
        clean_ok = False
        try:
            clean_ok = bool(_run_pit_case_payload(inj, inputs["clean"]))
        except Exception:
            clean_ok = False
        if clean_ok:
            clean_pass_n += 1
        captured = False
        matched = False
        failure_kind = None
        got_code = None
        try:
            _run_pit_case_payload(inj, inputs["faulty"])
            failure_kind = "NOT_RAISED"
        except PITAssertionError as exc:
            got_code = exc.code
            captured = True
            if exc.code == spec["expected_failure_reason"]:
                matched = True
            else:
                failure_kind = "WRONG_ASSERTION_ID"
        except Exception as exc:  # ImportError/Timeout/TypeError 等绝不算业务断言红
            failure_kind = f"UNEXPECTED_EXCEPTION:{type(exc).__name__}"
        if captured and matched:
            captured_n += 1
        else:
            all_matched = False
        cases_out.append({
            "case_id": spec["case_id"],
            "injection_type": inj,
            "assertion_id": spec["assertion_id"],
            "expected_failure_reason": spec["expected_failure_reason"],
            "observed_assertion_code": got_code,
            "input_sha256": spec["input_sha256"],
            "clean_positive_control_pass": clean_ok,
            "captured": captured,
            "assertion_matched": matched,
            "failure_kind": failure_kind,
        })
    n_exp = len(cases_out)
    ratio = (captured_n / n_exp) if n_exp else 0.0
    return {
        "pit_nc_captured_n": captured_n,
        "pit_nc_expected_n": n_exp,
        "pit_nc_capture_ratio": ratio,
        "clean_positive_controls_passed": clean_pass_n,
        "all_assertion_ids_matched": bool(all_matched),
        "cases": cases_out,
    }


# ---------------------------------------------------------------------------
# PIT signal type fixed denominator (task book §9.2 / §6.3)
# ---------------------------------------------------------------------------

def signal_type_manifest_entries() -> list[dict[str, Any]]:
    covered = [
        ("DONCHIAN_BREAKOUT_15M", "A3 entry", "A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING"),
        ("DONCHIAN_REVERSE_EXIT_15M", "A3 exit", "A3_ASSERT_REVERSE_CHANNEL_PIT"),
        ("PULLBACK_RECLAIM_ENTRY", "A2", "A2_ASSERT_RECLAIM_PAIRING_INTACT"),
        ("BETA_RESIDUAL_SIGNAL_1H", "A4", "A4_ASSERT_BETA_WINDOW_PAST_ONLY"),
        ("FAILED_BREAKOUT_REVERSAL_ENTRY", "A9", "A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT"),
        ("REGIME_CONTEXT_LABEL_1H", "A1", "PIT_ASSERT_PUBLICATION_LE_CUTOFF"),
    ]
    not_eval = [
        ("LEGACY_AI300_FULL_SCORER_CHAIN", "LEGACY_SCORER_CHAIN_REUSED_VIA_LOGGED_DECISIONS_NOT_REIMPLEMENTED_IN_HARNESS"),
        ("CVD_ORDERFLOW_SIGNAL", "CVD_TICK_DATA_NOT_AVAILABLE_IN_PRE_V2_CACHE"),
        ("ML_FEATURE_SIGNAL", "ML_MODEL_NOT_TRAINED_NOT_AUTHORIZED"),
    ]
    out = []
    for sid, role, aid in covered:
        out.append({
            "signal_type": sid, "role": role, "coverage_status": "COVERED_BY_HARNESS_ASSERTIONS",
            "assertion_id": aid, "not_evaluated_reason_code": None,
        })
    for sid, rc in not_eval:
        out.append({
            "signal_type": sid, "role": "NOT_COVERED_FIXED_DENOMINATOR_MEMBER",
            "coverage_status": "NOT_EVALUATED", "assertion_id": None, "not_evaluated_reason_code": rc,
        })
    return out


SIGNAL_TYPE_INTERVAL_S = {
    "DONCHIAN_BREAKOUT_15M": 900,
    "DONCHIAN_REVERSE_EXIT_15M": 900,
    "PULLBACK_RECLAIM_ENTRY": 900,
    "BETA_RESIDUAL_SIGNAL_1H": 3600,
    "FAILED_BREAKOUT_REVERSAL_ENTRY": 900,
    "REGIME_CONTEXT_LABEL_1H": 3600,
}


def _synth_signal_bars(closes: Sequence[float], start_t: int, step: int, spread: float = 0.0005) -> list[dict[str, Any]]:
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c * 0.999
        h = max(o, c) * (1.0 + spread)
        l = min(o, c) * (1.0 - spread)
        out.append({"t": int(start_t + i * step), "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": 100.0 + i, "qv": (100.0 + i) * c})
    return out


def _locked_cd_params(cid: str) -> dict[str, Any]:
    p = json.loads((ROOT / "research/strategy_brainstorm_20270101/prereg.json").read_text(encoding="utf-8"))
    return p["candidate_definitions"][cid]


def _case_donchian_breakout(interval_s: int) -> dict[str, Any]:
    from scripts.analysis.opt20270101 import candidate_signals as cs
    params = dict(_locked_cd_params("A3")["base_params"])
    closes = [100.0 + (i % 5) * 0.1 for i in range(60)] + [110.0, 111.0] + [105.0 + (i % 5) * 0.1 for i in range(40)]
    bars = _synth_signal_bars(closes, 1700000000, interval_s, spread=0.0002)
    sigs = cs.generate_a3_signals(bars, params, "SYNTH15")
    clean_sigs = [s for s in sigs if s["signal_bar_open_ts"] == bars[60]["t"]][:1] or sigs[:1]

    def clean():
        return bool(clean_sigs) and cs.verify_a3_signals_match_recomputed(bars, clean_sigs, params) and cs.verify_a3_channel_pit(bars, clean_sigs[0], int(params["entry_lookback"]))

    s0 = clean_sigs[0] if clean_sigs else {"signal_bar_open_ts": bars[60]["t"]}
    bad = dict(s0, upper_channel=float(s0.get("upper_channel", 0.0)) + 3.0)
    return {
        "clean": clean,
        "fault": lambda: cs.verify_a3_signals_match_recomputed(bars, [bad], params),
        "expected_fault_code": "A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING",
        "strategy_function": "candidate_signals.verify_a3_signals_match_recomputed + verify_a3_channel_pit",
    }


def _case_donchian_reverse_exit(interval_s: int) -> dict[str, Any]:
    from scripts.analysis.opt20270101 import candidate_signals as cs
    bars = [{"t": 1700000000 + i * interval_s, "o": 100.0, "h": 105.0, "l": 95.0, "c": 100.0, "v": 10.0, "qv": 1000.0} for i in range(40)]
    j, elb = 25, 10
    u, lo = donchian_prior_channel(bars, j, elb)

    def clean():
        return cs.verify_a3_reverse_channel_pit(bars, j, elb, u, lo)

    def fault():
        bars_mut = [dict(b) for b in bars]
        bars_mut[j]["l"] = 50.0  # current bar plunges; reverse channel must exclude current bar low 50.0
        return cs.verify_a3_reverse_channel_pit(bars_mut, j, elb, u, 50.0)

    return {
        "clean": clean, "fault": fault,
        "expected_fault_code": "A3_ASSERT_REVERSE_CHANNEL_PIT",
        "strategy_function": "candidate_signals.verify_a3_reverse_channel_pit",
    }


def _case_pullback_reclaim(interval_s: int) -> dict[str, Any]:
    from scripts.analysis.opt20270101 import candidate_signals as cs
    a2p = _locked_cd_params("A2")
    h1 = _synth_signal_bars([100.0 + 0.5 * i for i in range(200)], 1699900000, 3600)
    base = [100.0 + 0.3 * i for i in range(80)]
    tmp = _synth_signal_bars(base, 1699900000 + 72000, interval_s)
    e20 = ema_series([b["c"] for b in tmp], int(a2p["pullback_ema_15m"]))
    base[77] = float(e20[76]) - 1.5
    base[78] = float(e20[77]) + 1.5
    bars = _synth_signal_bars(base, int(tmp[0]["t"]), interval_s)
    sigs = cs.generate_a2_signals(bars, h1, "SYNTH_A2", a2p)

    def clean():
        return bool(sigs) and cs.verify_a2_reclaim_pairing(bars, h1, sigs, a2p)

    s0 = sigs[0] if sigs else {"signal_bar_open_ts": bars[78]["t"], "side": "LONG"}
    wrong_side = "SHORT" if s0.get("side") == "LONG" else "LONG"
    bad_sigs = [dict(s0, side=wrong_side)] + [dict(s, side=s["side"]) for s in sigs[1:]]

    return {
        "clean": clean,
        "fault": lambda: cs.verify_a2_reclaim_pairing(bars, h1, bad_sigs, a2p),
        "expected_fault_code": "A2_ASSERT_RECLAIM_PAIRING_INTACT",
        "strategy_function": "candidate_signals.verify_a2_reclaim_pairing",
    }


def _case_beta_residual_1h(interval_s: int) -> dict[str, Any]:
    from scripts.analysis.opt20270101 import candidate_signals as cs
    t_open = 1700000000
    # Explicit 1h interval: bar close = t_open + 3600; decision at that close
    brec = {"t": t_open, "beta": 1.25, "max_source_close_ts": t_open + interval_s}
    decision_ts = t_open + interval_s
    fut_brec = {"t": t_open + interval_s, "beta": 1.25, "max_source_close_ts": t_open + 2 * interval_s}
    return {
        "clean": lambda: (int(brec["max_source_close_ts"]) - int(brec["t"]) == 3600 and cs.verify_a4_beta_pit(brec, decision_ts)),
        "fault": lambda: cs.verify_a4_beta_pit(fut_brec, decision_ts),
        "expected_fault_code": "A4_ASSERT_BETA_WINDOW_PAST_ONLY",
        "strategy_function": "candidate_signals.verify_a4_beta_pit (bar_interval_s=3600)",
    }


def _case_failed_breakout_reversal(interval_s: int) -> dict[str, Any]:
    from scripts.analysis.opt20270101 import candidate_signals as cs
    a9p = _locked_cd_params("A9")
    closes = [100.0 + 0.05 * ((i % 3) - 1) for i in range(40)]
    bars = _synth_signal_bars(closes, 1700000000, interval_s, spread=0.0002)
    b = 30
    bars[b]["h"] = bars[b]["o"] * 1.02
    prior_high = max(x["h"] for x in bars[b - 20:b])
    bars[b]["c"] = prior_high * 0.995
    bars[b]["o"] = prior_high * 0.998
    bars[b]["v"] = 500.0
    _ev, sigs = cs.generate_a9_signals(bars, "SYNTH_A9", a9p)
    shifted = [dict(s, breakout_bar_ts=int(s["breakout_bar_ts"]) - interval_s) for s in sigs]
    return {
        "clean": lambda: bool(sigs) and cs.verify_a9_event_timestamp_alignment(bars, sigs, a9p),
        "fault": lambda: cs.verify_a9_event_timestamp_alignment(bars, shifted, a9p),
        "expected_fault_code": "A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT",
        "strategy_function": "candidate_signals.verify_a9_event_timestamp_alignment",
    }


def _case_regime_closed_1h(interval_s: int) -> dict[str, Any]:
    from scripts.analysis.opt20270101 import candidate_signals as cs
    rp = _locked_cd_params("A1")
    closes = [200.0] * 260 + [200.0 + 2.0 * (i + 1) for i in range(200)] + [600.0 - 2.0 * (i + 1) for i in range(200)]
    bars_1h = [{"t": 1700000000 + i * interval_s, "o": c, "h": c + 0.2, "l": c - 0.2, "c": c, "v": 10.0} for i, c in enumerate(closes)]
    rrows = cs.compute_btc_regime_series(bars_1h, rp)
    decision_ts = 1700000000 + 459 * interval_s + interval_s

    def clean():
        lbl, fmeta = cs.regime_label_at_decision(rrows, decision_ts, interval_s=interval_s)
        if lbl is None or fmeta is None or lbl not in cs.REGIME_LABELS:
            return False
        src = int(fmeta["feature"]["source_timestamp"])
        close_ts = int(fmeta["regime_bar_close_ts"])
        # regime bar must be a completed 1h bar (close == open + 3600 <= decision_ts) and label non-fabricated
        return bool(close_ts == src + 3600 and close_ts <= decision_ts and interval_s == 3600 and validate_feature_pit(fmeta["feature"], bar_interval_s=interval_s, as_of_cutoff=decision_ts))

    def fault():
        # Inject an UNCLOSED 1h bar label at decision_ts = close_ts - 1s (bar not yet closed)
        lbl, fmeta = cs.regime_label_at_decision(rrows, decision_ts, interval_s=interval_s)
        src = int(fmeta["feature"]["source_timestamp"])
        close_ts = src + interval_s
        unclosed_cutoff = close_ts - 1
        unclosed_feat = make_feature(lbl, src, close_ts, close_ts, close_ts, unclosed_cutoff)
        return validate_feature_pit(unclosed_feat, bar_interval_s=interval_s, as_of_cutoff=unclosed_cutoff)

    return {
        "clean": clean, "fault": fault,
        "expected_fault_code": "PIT_ASSERT_PUBLICATION_LE_CUTOFF",
        "strategy_function": "candidate_signals.regime_label_at_decision + closed_1h_bar(close_ts=open+3600<=decision_ts) + validate_feature_pit(interval=3600)",
    }


_SIGNAL_TYPE_ASSERT_DISPATCH: dict[tuple[str, str], Callable[[int], dict[str, Any]]] = {
    ("DONCHIAN_BREAKOUT_15M", "A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING"): _case_donchian_breakout,
    ("DONCHIAN_REVERSE_EXIT_15M", "A3_ASSERT_REVERSE_CHANNEL_PIT"): _case_donchian_reverse_exit,
    ("PULLBACK_RECLAIM_ENTRY", "A2_ASSERT_RECLAIM_PAIRING_INTACT"): _case_pullback_reclaim,
    ("BETA_RESIDUAL_SIGNAL_1H", "A4_ASSERT_BETA_WINDOW_PAST_ONLY"): _case_beta_residual_1h,
    ("FAILED_BREAKOUT_REVERSAL_ENTRY", "A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT"): _case_failed_breakout_reversal,
    ("REGIME_CONTEXT_LABEL_1H", "PIT_ASSERT_PUBLICATION_LE_CUTOFF"): _case_regime_closed_1h,
}


def _capture_domain_code(fn: Callable[[], Any]) -> tuple[bool, str | None]:
    from scripts.analysis.opt20270101.candidate_signals import MatrixNegativeControlError
    try:
        out = fn()
        return bool(out is True), None
    except (PITAssertionError, MatrixNegativeControlError) as exc:
        return False, str(exc.code)
    except Exception:
        return False, "UNEXPECTED_NON_DOMAIN_EXCEPTION"


def evaluate_signal_type_denominator(manifest_obj: Mapping[str, Any]) -> dict[str, Any]:
    """对 COVERED 类型按 ``(signal_type, assertion_id)`` 白名单显式分派策略级 PIT 断言。

    - interval 由 ``signal_type`` 决定（1h 类型 3600s，15m 类型 900s），不再误用 coverage_status；
    - 未知/伪造 assertion_id 或跨候选错配 assertion_id 一律 ``FAIL`` 且 ``counted_as_unbiased=False``；
    - 每个类型实测干净正控通过 + 该策略断言专属故障注入被对应 ``.code`` 捕获 + 六字段信封以对应 interval 校验；
    - NOT_EVALUATED 类型保留固定分母 9、原 reason code，绝不计无偏。
    """
    entries = manifest_obj["signal_types"]
    expected_n = int(manifest_obj["expected_signal_type_n"])
    results = []
    evaluated_n = 0
    pass_n = 0
    ne_n = 0
    for e in entries:
        cov = e["coverage_status"]
        stype = e.get("signal_type")
        aid = e.get("assertion_id")
        if cov == "NOT_EVALUATED":
            ne_n += 1
            results.append({**e, "evaluation_result": "NOT_EVALUATED", "counted_as_unbiased": False, "strategy_specific_assertion_verified": False})
            continue
        evaluated_n += 1
        interval = SIGNAL_TYPE_INTERVAL_S.get(str(stype))
        dispatch_key = (str(stype), str(aid))
        handler = _SIGNAL_TYPE_ASSERT_DISPATCH.get(dispatch_key) if interval is not None else None
        if handler is None or interval is None:
            results.append({
                **e,
                "interval_s": interval,
                "evaluation_result": "FAIL",
                "counted_as_unbiased": False,
                "strategy_specific_assertion_verified": False,
                "clean_positive_control_pass": False,
                "fault_injection_caught": False,
                "expected_strategy_fault_code": None,
                "observed_fault_code": None,
                "failure_reason_code": "UNKNOWN_OR_UNAUTHORIZED_ASSERTION_ID_FOR_SIGNAL_TYPE",
            })
            continue
        case = handler(interval)
        clean_ok = False
        try:
            clean_ok = bool(case["clean"]()) is True
        except Exception:
            clean_ok = False
        fault_ok, obs_code = _capture_domain_code(case["fault"])
        expected_code = str(case["expected_fault_code"])
        fault_caught_matched = bool((not fault_ok) and obs_code == expected_code)

        # Envelope six-field PIT check using the signal_type-specific interval (3600 for 1h, 900 for 15m)
        envelope_ok = False
        try:
            base_t = 1700000000
            f = make_feature(1.0, base_t, base_t + interval, base_t + interval + 1, base_t + interval + 2, base_t + interval + 5)
            validate_feature_pit(f, bar_interval_s=interval, as_of_cutoff=base_t + interval + 5)
            ff = dict(f, published_at=base_t + interval + 100, observed_at=base_t + interval + 100, computed_at=base_t + interval + 100)
            _, env_fault_code = _capture_domain_code(lambda: validate_feature_pit(ff, bar_interval_s=interval, max_publish_lag_s=120, as_of_cutoff=base_t + interval + 5))
            envelope_ok = bool(env_fault_code == PIT_ASSERT_PUBLICATION_LE_CUTOFF)
        except Exception:
            envelope_ok = False

        verified = bool(clean_ok and fault_caught_matched and envelope_ok)
        if verified:
            pass_n += 1
        results.append({
            **e,
            "interval_s": int(interval),
            "evaluation_result": "PASS" if verified else "FAIL",
            "counted_as_unbiased": bool(verified),
            "strategy_specific_assertion_verified": bool(verified),
            "strategy_assertion_function": case["strategy_function"],
            "clean_positive_control_pass": bool(clean_ok),
            "fault_injection_caught": fault_caught_matched,
            "expected_strategy_fault_code": expected_code,
            "observed_fault_code": obs_code,
            "envelope_pit_interval_s": int(interval),
            "envelope_pit_pass_and_lag_injection_caught": bool(envelope_ok),
        })
    return {
        "expected_signal_type_n": expected_n,
        "evaluated_signal_type_n": evaluated_n,
        "pass_signal_type_n": pass_n,
        "fail_signal_type_n": evaluated_n - pass_n,
        "not_evaluated_signal_type_n": ne_n,
        "covered_pass_over_expected": (pass_n / expected_n) if expected_n else None,
        "pass_over_evaluated_labeled_only": (pass_n / evaluated_n) if evaluated_n else None,
        "untested_types_counted_as_unbiased_n": 0,
        "strategy_specific_dispatch_enforced": True,
        "per_signal_type": results,
    }


# ---------------------------------------------------------------------------
# PIT Universe from historical run manifests
# ---------------------------------------------------------------------------

def parse_iso_to_epoch(iso_text: str) -> int:
    t = iso_text.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    d = dt.datetime.fromisoformat(t)
    if d.tzinfo is None:
        d = d.replace(tzinfo=UTC)
    return int(d.astimezone(UTC).timestamp())


def build_pit_universe_manifest(root: Path | str = ROOT, bars_15m: Mapping[str, Sequence[Mapping[str, Any]]] | None = None) -> dict[str, Any]:
    """从 ``logs/**/run_manifest-*.json``（只读）构建分段常值 PIT 币池。

    确定性规则：
    - 仅纳入 ``started_at_utc >= "2026-09-01"`` 且 ``resolved_symbols`` 非空列表的 manifest；
    - 相同 ``start_ts`` 的多份 manifest 合并其 ``resolved_symbols`` **并集**（``tie_merge_rule=UNION_AT_IDENTICAL_START_TS``），
      文件 sha256 记录排序后的多文件 sha256 列表的 canonical sha256 并在 ``source_manifest_paths`` 列出全部路径；
    - 分段 ``[start_ts_i, start_ts_{i+1})``，最后一段 ``end_ts=None``；
    - 假设显式声明：``POOL_ASSUMED_HELD_FROM_MANIFEST_START_UNTIL_NEXT_MANIFEST_START``；
      首段之前的时刻（如 2026-09-01 至首个 manifest 前）无 PIT manifest 池证据，``pool_members_at`` 返回空池与
      ``NO_MANIFEST_SEGMENT_YET``（绝不回填今天的币池到历史）；
    - hysteresis 未在 manifest 记录 → 恒 ``NOT_RECORDED_IN_MANIFEST``；退市/剔除底层原因 → ``UNKNOWN_NOT_RECORDED_IN_MANIFEST``。
    """
    root_p = Path(root)
    raw_rows = []
    skipped = []
    for p in sorted(root_p.glob("logs/**/run_manifest-*.json")):
        try:
            raw = p.read_bytes()
            d = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            skipped.append({"path": p.relative_to(root_p).as_posix(), "reason_code": "MANIFEST_PARSE_ERROR", "detail": type(exc).__name__})
            continue
        sa = d.get("started_at_utc")
        syms = d.get("resolved_symbols")
        if not isinstance(sa, str) or not sa or not isinstance(syms, list) or not syms:
            skipped.append({"path": p.relative_to(root_p).as_posix(), "reason_code": "MISSING_STARTED_AT_OR_RESOLVED_SYMBOLS"})
            continue
        if sa < "2026-09-01":
            skipped.append({"path": p.relative_to(root_p).as_posix(), "reason_code": "BEFORE_2026_09_01_CUTOFF"})
            continue
        try:
            start_ts = parse_iso_to_epoch(sa)
        except Exception:
            skipped.append({"path": p.relative_to(root_p).as_posix(), "reason_code": "INVALID_STARTED_AT_UTC"})
            continue
        rel = p.relative_to(root_p).as_posix()
        raw_rows.append({
            "path": rel, "run_id": str(d.get("run_id") or Path(rel).stem),
            "started_at_utc": sa, "start_ts": start_ts,
            "symbols": sorted({str(s) for s in syms if isinstance(s, str) and s}),
            "manifest_file_sha256": hashlib.sha256(raw).hexdigest(),
        })
    by_ts: dict[int, list[dict[str, Any]]] = {}
    for r in raw_rows:
        by_ts.setdefault(r["start_ts"], []).append(r)
    groups = []
    for ts in sorted(by_ts):
        recs = sorted(by_ts[ts], key=lambda x: x["run_id"])
        sym_union = sorted({s for r in recs for s in r["symbols"]})
        from scripts.analysis.opt20270101.prereg_common import canonical_sha256
        msha = recs[0]["manifest_file_sha256"] if len(recs) == 1 else canonical_sha256([r["manifest_file_sha256"] for r in recs])
        groups.append({
            "start_ts": ts,
            "sampled_at_utc": recs[0]["started_at_utc"],
            "symbols": sym_union,
            "pool_version": ("manifest:" + recs[0]["run_id"]) if len(recs) == 1 else ("manifest_union:" + "+".join(r["run_id"] for r in recs)),
            "manifest_file_sha256": msha,
            "source_manifest_paths": [r["path"] for r in recs],
            "source_manifest_file_sha256s": [r["manifest_file_sha256"] for r in recs],
            "tie_merged_count": len(recs),
        })
    intervals = []
    prev_set: set[str] | None = None
    for i, g in enumerate(groups):
        cur_set = set(g["symbols"])
        end_ts = groups[i + 1]["start_ts"] if i + 1 < len(groups) else None
        vol_24h: dict[str, float | None] = {}
        vol_status: dict[str, str] = {}
        for s in g["symbols"]:
            bars = (bars_15m or {}).get(s)
            if not bars:
                vol_24h[s] = None
                vol_status[s] = "NO_PRE_V2_BARS_IN_WARMUP_WINDOW"
            else:
                closed = [float(b.get("qv", 0.0)) for b in bars if int(b["t"]) >= g["start_ts"] - 86400 and int(b["t"]) + 900 <= g["start_ts"]]
                if len(closed) >= 80:
                    vol_24h[s] = float(sum(closed))
                    vol_status[s] = "OK_PIT_TRAILING_24H_CLOSED_BARS"
                elif closed:
                    vol_24h[s] = float(sum(closed))
                    vol_status[s] = "PARTIAL_TRAILING_24H_CLOSED_BARS_LT_80"
                else:
                    vol_24h[s] = None
                    vol_status[s] = "NO_PRE_V2_BARS_IN_WARMUP_WINDOW"
        ranked = sorted([(v, s) for s, v in vol_24h.items() if v is not None], reverse=True)
        ranks = {s: idx + 1 for idx, (_, s) in enumerate(ranked)}
        retained = sorted(cur_set & prev_set) if prev_set is not None else sorted(cur_set)
        added = sorted(cur_set - prev_set) if prev_set is not None else sorted(cur_set)
        dropped = sorted(prev_set - cur_set) if prev_set is not None else []
        intervals.append({
            "start_ts": g["start_ts"],
            "end_ts": end_ts,
            "symbols": g["symbols"],
            "n_symbols": len(g["symbols"]),
            "pool_version": g["pool_version"],
            "manifest_file_sha256": g["manifest_file_sha256"],
            "sampled_at_utc": g["sampled_at_utc"],
            "source_manifest_paths": g["source_manifest_paths"],
            "source_manifest_file_sha256s": g["source_manifest_file_sha256s"],
            "tie_merged_count": g["tie_merged_count"],
            "retained_from_previous_n": len(retained),
            "retained_from_previous": retained,
            "added_vs_previous": [{"symbol": s, "reason_code": "APPEARED_IN_MANIFEST_RESOLVED_SYMBOLS"} for s in added],
            "dropped_vs_previous": [{"symbol": s, "reason_code": "ABSENT_FROM_MANIFEST_RESOLVED_SYMBOLS", "underlying_exchange_drop_cause": "UNKNOWN_NOT_RECORDED_IN_MANIFEST"} for s in dropped],
            "hysteresis_before_after": "NOT_RECORDED_IN_MANIFEST",
            "volume_24h_quote": vol_24h,
            "volume_24h_quote_status": vol_status,
            "volume_rank": {s: ranks.get(s) for s in g["symbols"]},
        })
        prev_set = cur_set
    distinct_sets = {tuple(iv["symbols"]) for iv in intervals}
    latest_syms = intervals[-1]["symbols"] if intervals else []
    hist_diff_latest = sum(1 for iv in intervals[:-1] if iv["symbols"] != latest_syms)
    all_syms = sorted({s for iv in intervals for s in iv["symbols"]})
    from scripts.analysis.opt20270101.prereg_common import now_utc_iso
    return {
        "artifact_version": "task4-pit-universe-manifest-v1",
        "generated_at_utc": now_utc_iso(),
        "assumption_code": "POOL_ASSUMED_HELD_FROM_MANIFEST_START_UNTIL_NEXT_MANIFEST_START",
        "pre_first_segment_policy": "NO_MANIFEST_SEGMENT_YET_EMPTY_POOL_NO_BACKFILL_OF_LATEST_POOL",
        "tie_merge_rule": "UNION_AT_IDENTICAL_START_TS",
        "pool_at_entry_and_exit_rule": "ENTRY_COHORT_BY_POOL_AT_ENTRY; EXIT_POOL_CHECKED_AT_ACTUAL_EXIT_OR_CUTOFF_TS; DROPPED_AT_EXIT_POSITION_STILL_CLOSES_NORMALLY",
        "segment_count": len(intervals),
        "manifests_scanned_count": len(raw_rows) + sum(1 for s in skipped if s["reason_code"] != "BEFORE_2026_09_01_CUTOFF"),
        "manifests_used_raw_count": len(raw_rows),
        "skipped_manifest_count": len(skipped),
        "skipped_manifests": skipped,
        "min_segment_start_ts": intervals[0]["start_ts"] if intervals else None,
        "max_segment_start_ts": intervals[-1]["start_ts"] if intervals else None,
        "distinct_pool_symbol_sets_n": len(distinct_sets),
        "distinct_symbols_ever_n": len(all_syms),
        "distinct_symbols_ever": all_syms,
        "latest_segment_symbols": latest_syms,
        "historical_segments_differing_from_latest_n": hist_diff_latest,
        "pool_intervals": intervals,
        "strategy_verdict": "NO_GO",
        "live_permission": "NO_GO",
    }


class PITPool:
    """分段常值 PIT 币池查询器（``bisect_right`` 查 ``start_ts <= ts`` 的最后一个分段）。"""

    def __init__(self, intervals: Sequence[Mapping[str, Any]]) -> None:
        self.intervals = sorted(intervals, key=lambda x: int(x["start_ts"]))
        self._starts = [int(iv["start_ts"]) for iv in self.intervals]
        self._sets = [frozenset(iv["symbols"]) for iv in self.intervals]

    def pool_members_at(self, ts: int | float) -> tuple[frozenset[str], str, str, int | None]:
        t = int(ts)
        idx = bisect.bisect_right(self._starts, t) - 1
        if idx < 0:
            return frozenset(), "NO_MANIFEST_SEGMENT_YET", "", None
        iv = self.intervals[idx]
        return self._sets[idx], str(iv["pool_version"]), str(iv["manifest_file_sha256"]), int(iv["start_ts"])

    def pool_interval_index_at(self, ts: int | float) -> int:
        return bisect.bisect_right(self._starts, int(ts)) - 1
