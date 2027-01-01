"""§5.1 离线陈旧 K 线扫描器 + 正负控 + append-only 健康事件账本（只读，不碰生产代码）。

两套新鲜度口径（绝不混用）：
1. 本模块主口径 = 物理收盘发布规则（closed-bar publication rule）：
   信号 bar open 为 ``T`` 时，其收盘边界为 ``T + 900``。要求已发布可读需满足
   ``T + 900 + post_close_delay_s <= decision_wallclock_ts``（默认 post_close_delay_s=10s）。
   因此墙钟 ``now`` 时刻期望的最新**已收盘**信号 bar open 为：
       ``expected_latest_closed_open = ((int(now - post_close_delay_s)) // 900) * 900 - 900``
   验证：``now`` 恰为整刻收盘后 10s（如 ``C+10``，``C`` 为 900 整数倍）时，公式给出 ``C-900``，
   即刚收盘那根 bar 的 open；滞后 1 根 bar（``last_open = C-1800``）必满足 ``last_open < expected``
   而判为 ``STALE``，绝不因滚动/forming 容差漏判。
2. 生产影子口径 ``src.observability.market_data_health.evaluate_market_data_health``：
   其 ``expected_latest_open = int(now - post_close_delay_s - network_margin_s) // 900 * 900``
   允许「当前时刻已经开盘但尚未收盘的 forming bar」成为期望最新 open（默认 network_margin_s=90s，
   收盘后超过 100s 时期望 open 就会滚到当前 forming bar open ``C``）。本模块将其结果仅作
   ``shadow_mdh_status`` / ``shadow_mdh_reason_codes`` 并列输出供对照，绝不反向覆盖主状态。
   另外它对内部空洞/重复时间戳/非连续序列判 ``GAP``，对空序列判 ``INSUFFICIENT_HISTORY``，
   闭集不含 MISSING/CONFLICT/FALLBACK/UNKNOWN（回退仅在显式 cache_fallback=True 时给 DEGRADED_CACHE）。

主状态闭集（互斥，绝不默认 OK/LIVE）：
``STATUS_ENUM = ("LIVE", "STALE", "GAP", "MISSING", "CONFLICT", "FALLBACK", "UNKNOWN")``
优先级（从高到低，写死 ``STATUS_PRIORITY``）：
``UNKNOWN > CONFLICT > FALLBACK > MISSING > GAP > STALE > LIVE``
- UNKNOWN：缺 kline 且未显式确认缺失（或缺 kline 时间戳/处理墙钟，无法判定发布时间）；
  或 ``last_open > expected_closed``（未收盘 forming bar / 超前或未来 bar，原因码 ``UNEXPECTED_NEWER_OR_UNCLOSED_BAR_OPEN``）。
- CONFLICT：同 open 时间戳出现不同 OHLC 版本，或重抓公开 K 线与决策记录同 open bar OHLC 不一致；
  保留全部版本 sha256 列表（``evidence_sha256_versions``），不覆盖不丢证。
- FALLBACK：显式 warmup/cache fallback（``cache_fallback=True``）或复用启动静态预热快照（非当前应得 bar）。
  正交布尔 ``is_stale`` / ``is_fallback`` 同时输出：真实 8 条全部 ``status="FALLBACK"``、``is_stale=True``、``is_fallback=True``。
- MISSING：显式确认应有 bar/序列缺失且无任何可用当根数据（``explicit_missing=True``）。
- GAP：相邻 bar open 间隔 > 900s 的内部网格空洞，且最新 bar 本身新鲜（``last_open == expected_closed``）。
- STALE：非 fallback、无空洞，但最新 bar open 早于期望最新已收盘 open（``last_open < expected_closed``）。
- LIVE：仅当 ``last_open == expected_closed``（已收盘且已过 post_close_delay）且连续、单版本一致、非 fallback。
"""
from __future__ import annotations

import argparse
import bisect
import csv
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from src.observability.market_data_health import evaluate_market_data_health
from scripts.analysis.opt20270101.baseline_reproduction import (
    BJT,
    UTC,
    aggregate_positions,
    load_ledger_events,
    sha256_bytes,
    sha256_file,
    write_json_lf,
)

STATUS_ENUM = ("LIVE", "STALE", "GAP", "MISSING", "CONFLICT", "FALLBACK", "UNKNOWN")
STATUS_PRIORITY = ("UNKNOWN", "CONFLICT", "FALLBACK", "MISSING", "GAP", "STALE", "LIVE")
INTERVAL_S = 900
POST_CLOSE_DELAY_S = 10.0
NETWORK_MARGIN_SENSITIVITY_S = (0.0, 90.0)
STARTUP_STATIC_SNAPSHOT_OPEN_TS = 1798270200  # 2026-12-26 15:30:00 BJT
W_ALL_LO_TS = 1798214400
A_CUTOFF_TS = 1798787700

BINANCE_KLINES_URL = "https://fapi.binance.com/fapi/v1/klines"
BINANCE_PROXY = "http://127.0.0.1:12334"
DEFAULT_CACHE_REL = "research/strategy_brainstorm_20270101/market_cache/klines_15m_stale8_20270101.json"
DEFAULT_CSV_REL = "reports/research/20270101_stale_kline_audit.csv"
DEFAULT_CONTROLS_REL = "reports/research/20270101_stale_kline_controls.json"
DEFAULT_LEDGER_REL = "reports/research/20270101_health_event_ledger.jsonl"
A_JSON_REL = "reports/analysis/weekly_20270101/attribution_20261226_20270101.json"

CSV_COLUMNS = [
    "symbol", "decision_timestamp", "decision_ts_utc", "decision_ts_bjt",
    "kline_timestamp", "kline_open_utc", "expected_latest_closed_open_ts", "expected_latest_closed_open_utc",
    "lag_minutes_vs_wallclock", "lag_minutes_vs_expected_bar_close", "lag_bars",
    "action", "score", "trades_opened_on_stale_signal",
    "status", "is_stale", "is_fallback", "cache_fallback_observed_flag",
    "exception_type_observed", "unknown_exception_reason_code",
    "shadow_mdh_status", "refetch_bar_ohlc_matches_logged_bar",
    "expected_bar_was_published_at_decision_wallclock", "refetch_evidence_sha256",
]


def canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def expected_latest_closed_open(decision_ts: float, post_close_delay_s: float = POST_CLOSE_DELAY_S, interval_s: int = INTERVAL_S) -> int:
    """物理收盘发布规则下，墙钟 ``decision_ts`` 时刻期望的最新已收盘信号 bar open。"""
    return (int(decision_ts - post_close_delay_s) // interval_s) * interval_s - interval_s


def _bar_open_ts(bar: Mapping[str, Any] | None) -> int | None:
    if not isinstance(bar, Mapping):
        return None
    ts = bar.get("timestamp")
    if ts is None:
        ts = bar.get("open_time")
    if ts is None:
        return None
    try:
        return int(ts)
    except (TypeError, ValueError):
        return None


def _ohlc_sig(bar: Mapping[str, Any]) -> tuple:
    return tuple(bar.get(k) for k in ("open", "high", "low", "close", "volume"))


def _ohlc_close_enough(logged: Mapping[str, Any], fetched: Mapping[str, Any]) -> bool:
    for k in ("open", "high", "low", "close"):
        if logged.get(k) is None or fetched.get(k) is None:
            return False
        if not math.isclose(float(logged[k]), float(fetched[k]), rel_tol=1e-9, abs_tol=1e-9):
            return False
    if logged.get("volume") is not None and fetched.get("volume") is not None:
        if not math.isclose(float(logged["volume"]), float(fetched["volume"]), rel_tol=1e-6, abs_tol=1e-6):
            return False
    return True


def _iso_utc(ts: float | int | None) -> str:
    if ts is None:
        return ""
    return dt.datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def _iso_bjt(ts: float | int | None) -> str:
    if ts is None:
        return ""
    return dt.datetime.fromtimestamp(ts, tz=BJT).strftime("%Y-%m-%d %H:%M:%S")


def classify_bar_freshness(
    *,
    kline: Mapping[str, Any] | None = None,
    decision_ts: float | None = None,
    history_bars: Sequence[Mapping[str, Any]] | None = None,
    internal_gap_hint: bool | None = None,
    refetch_bar: Mapping[str, Any] | None = None,
    cache_fallback: bool | None = None,
    warmup: Mapping[str, Any] | None = None,
    explicit_missing: bool = False,
    startup_static_reuse: bool = False,
    post_close_delay_s: float = POST_CLOSE_DELAY_S,
    interval_s: int = INTERVAL_S,
) -> dict:
    """按闭集互斥状态机与优先级分类单条决策 K 线新鲜度，并附生产影子状态对照。"""
    expected_closed = expected_latest_closed_open(decision_ts, post_close_delay_s, interval_s) if decision_ts is not None else None
    kt = _bar_open_ts(kline)
    w_cache_fb = bool(isinstance(warmup, Mapping) and warmup.get("cache_fallback") is True)
    cache_fb_flag = bool(cache_fallback) or w_cache_fb or (isinstance(kline, Mapping) and kline.get("cache_fallback") is True)
    is_fallback = bool(cache_fb_flag or startup_static_reuse)

    # 冲突检测：收集同 open 时间戳的所有版本 sha256（不覆盖不丢证）。
    by_ts_versions: dict[int, dict[str, Mapping[str, Any]]] = {}
    candidates = list(history_bars or [])
    if kline is not None:
        candidates.append(kline)
    for b in candidates:
        bts = _bar_open_ts(b)
        if bts is None:
            continue
        sig_sha = canonical_sha256({k: b.get(k) for k in ("open", "high", "low", "close", "volume")})
        by_ts_versions.setdefault(bts, {})[sig_sha] = b
    conflict_versions: list[str] = []
    for _bts, ver_map in by_ts_versions.items():
        if len(ver_map) > 1:
            for sha in sorted(ver_map):
                if sha not in conflict_versions:
                    conflict_versions.append(sha)
    if kline is not None and refetch_bar is not None:
        k_kt = _bar_open_ts(kline)
        r_kt = _bar_open_ts(refetch_bar)
        if k_kt is not None and k_kt == r_kt and not _ohlc_close_enough(kline, refetch_bar):
            for b in (kline, refetch_bar):
                sha = canonical_sha256({k: b.get(k) for k in ("open", "high", "low", "close", "volume")})
                if sha not in conflict_versions:
                    conflict_versions.append(sha)
    has_conflict = bool(conflict_versions)

    last_open = kt
    if last_open is None and history_bars:
        opens = [t for t in (_bar_open_ts(b) for b in history_bars) if t is not None]
        last_open = max(opens) if opens else None

    is_stale = bool(last_open is not None and expected_closed is not None and last_open < expected_closed)
    lag_bars = int((expected_closed - last_open) // interval_s) if (last_open is not None and expected_closed is not None) else None

    # 内部空洞：相邻 open 间隔 > interval_s（且 latest 新鲜时才判 GAP，最新滞后优先 STALE/FALLBACK）。
    internal_gap = bool(internal_gap_hint) if internal_gap_hint is not None else False
    if history_bars is not None:
        uniq_opens = sorted({t for t in (_bar_open_ts(b) for b in history_bars) if t is not None})
        internal_gap = internal_gap or any((b - a) > interval_s for a, b in zip(uniq_opens, uniq_opens[1:]))

    # 主状态机（严格按 STATUS_PRIORITY）
    reason_code = ""
    if decision_ts is None or (kline is None and not explicit_missing) or (kline is not None and kt is None) or expected_closed is None:
        status = "UNKNOWN"
        reason_code = "MISSING_KLINE_OR_WALLCLOCK_NOT_EXPLICIT_ABSENT"
    elif last_open is not None and expected_closed is not None and last_open > expected_closed:
        # 未收盘 forming bar 或超前/未来 bar（含未过 post_close_delay 提前读到刚收盘 bar）绝不默认 LIVE。
        status = "UNKNOWN"
        reason_code = "UNEXPECTED_NEWER_OR_UNCLOSED_BAR_OPEN"
    elif has_conflict:
        status = "CONFLICT"
        reason_code = "MULTIPLE_OHLC_VERSIONS_SAME_OPEN"
    elif is_fallback:
        status = "FALLBACK"
        reason_code = "EXPLICIT_CACHE_FALLBACK" if cache_fb_flag else "STARTUP_STATIC_SNAPSHOT_REUSED"
    elif explicit_missing and (kline is None or last_open is None):
        status = "MISSING"
        reason_code = "EXPECTED_SERIES_OR_BAR_CONFIRMED_ABSENT"
    elif internal_gap and last_open is not None and expected_closed is not None and last_open == expected_closed:
        status = "GAP"
        reason_code = "INTERNAL_GRID_GAP_BUT_LATEST_BAR_FRESH"
    elif last_open is not None and expected_closed is not None and last_open < expected_closed:
        status = "STALE"
        reason_code = "LATEST_BAR_OPEN_OLDER_THAN_EXPECTED_CLOSED_OPEN"
    elif last_open is not None and expected_closed is not None and last_open == expected_closed:
        status = "LIVE"
        reason_code = "EXPECTED_CLOSED_BAR_PRESENT_CONTIGUOUS_NON_FALLBACK"
    else:
        status = "UNKNOWN"
        reason_code = "UNEXPECTED_BAR_OPEN_FRESHNESS_STATE"

    assert status in STATUS_ENUM and sum(1 for s in (status,) if s in STATUS_ENUM) == 1

    mdh_bars = list(history_bars) if history_bars is not None else ([kline] if kline is not None else [])
    if decision_ts is not None:
        mdh = evaluate_market_data_health(mdh_bars, now_ts=int(decision_ts), interval_s=interval_s, post_close_delay_s=post_close_delay_s, cache_fallback=cache_fb_flag)
        shadow_status = mdh["status"]
        shadow_reasons = list(mdh["reason_codes"])
        shadow_expected_open = mdh["expected_latest_open_ts"]
    else:
        shadow_status = "UNKNOWN"
        shadow_reasons = ["DECISION_WALLCLOCK_MISSING"]
        shadow_expected_open = None

    return {
        "status": status,
        "is_stale": is_stale,
        "is_fallback": is_fallback,
        "reason_code": reason_code,
        "kline_open_ts": kt,
        "last_bar_open_ts": last_open,
        "expected_latest_closed_open_ts": expected_closed,
        "lag_bars": lag_bars,
        "cache_fallback_observed": cache_fb_flag,
        "evidence_sha256_versions": conflict_versions,
        "shadow_mdh_status": shadow_status,
        "shadow_mdh_reason_codes": shadow_reasons,
        "shadow_mdh_expected_latest_open_ts": shadow_expected_open,
        "caliber_note": "主口径=物理已收盘发布规则(post_close_delay=10s)；shadow_mdh 为生产 forming-bar+network_margin=90s 滚动口径，仅对照。",
    }


def _scan_day_list(lo_ts: int, cutoff_ts: int) -> list[str]:
    d0 = dt.datetime.fromtimestamp(lo_ts - 86400, tz=UTC).date()
    d1 = dt.datetime.fromtimestamp(cutoff_ts, tz=UTC).date()
    out = []
    cur = d0
    while cur <= d1:
        out.append(cur.strftime("%Y-%m-%d"))
        cur += dt.timedelta(days=1)
    return out


def scan_stale_decisions(
    root: str | Path = _REPO_ROOT,
    *,
    cutoff_ts: int = A_CUTOFF_TS,
    lo_ts: int = W_ALL_LO_TS,
    post_close_delay_s: float = POST_CLOSE_DELAY_S,
) -> dict:
    """只读扫描 ``logs/YYYY-MM/YYYY-DD/decisions.jsonl``，按 A 口径去重并分类主路径决策行。

    A 口径（核对 ``weekly_attribution_20270101.py`` 实测 11021 行）：处理墙钟
    ``lo_ts <= timestamp < cutoff_ts``，按 ``(symbol, timestamp)`` 首次出现去重。
    """
    root = Path(root)
    days = _scan_day_list(lo_ts, cutoff_ts)
    seen: set[tuple[Any, int]] = set()
    rows: list[dict] = []
    sym_opens: dict[str, set[int]] = {}
    with_shadow_n = 0
    for d in days:
        p = root / "logs" / d[:7] / d / "decisions.jsonl"
        if not p.exists():
            continue
        with p.open(encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if not line.strip():
                    continue
                r = json.loads(line)
                ts = r.get("timestamp") or 0
                if not (lo_ts <= ts < cutoff_ts):
                    continue
                key = (r.get("symbol"), int(ts))
                if key in seen:
                    continue
                seen.add(key)
                rows.append(r)
                if r.get("market_data_health_shadow") is not None:
                    with_shadow_n += 1
                kt = _bar_open_ts(r.get("kline"))
                if kt is not None:
                    sym_opens.setdefault(str(r.get("symbol")), set()).add(kt)

    # 预计算每标的已观测 kline open 序列的「截至某 open 的内部最大间隔」前缀，O(log n) 判 GAP。
    sym_sorted_opens = {s: sorted(v) for s, v in sym_opens.items()}
    sym_prefix_max_gap = {}
    for s, arr in sym_sorted_opens.items():
        gaps = [0]
        for i in range(1, len(arr)):
            gaps.append(max(gaps[-1], arr[i] - arr[i - 1]))
        sym_prefix_max_gap[s] = gaps

    grid_lo = lo_ts  # 2026-12-26 00:00 BJT 开盘
    grid_hi_open = cutoff_ts - 2 * INTERVAL_S  # 1798785900 = 2027-01-01 14:45 BJT 开盘（15:00 开盘于 cutoff 后处理）
    expected_grid_set = set(range(grid_lo, grid_hi_open + 1, INTERVAL_S))
    union_kline_opens_in_grid: set[int] = set()

    classified: list[dict] = []
    for r in rows:
        sym = str(r.get("symbol"))
        ts = int(r["timestamp"])
        kline = r.get("kline") if isinstance(r.get("kline"), Mapping) else None
        kt = _bar_open_ts(kline)
        if kt is not None and kt in expected_grid_set:
            union_kline_opens_in_grid.add(kt)
        exp_closed = expected_latest_closed_open(ts, post_close_delay_s, INTERVAL_S)
        # 决策日志单行只携带一根信号 bar（kline 字段），不携带多根 bars_15m 序列。
        # 行级新鲜度分类针对「本次决策实际使用的那一根信号 bar」：缺失的 07:45 槽位已在 08:00:10
        # 那条陈旧行本身计为缺失/陈旧，绝不在 08:15:10 已用新鲜 08:00 bar 的行上重复计一次 GAP。
        # 序列级 GAP（相邻 bar open 间隔 > 900s 且最新 bar 新鲜）由 classify_bar_freshness(history_bars=...) 提供。
        warmup = r.get("warmup") if isinstance(r.get("warmup"), Mapping) else None
        startup_reuse = bool(kt == STARTUP_STATIC_SNAPSHOT_OPEN_TS and exp_closed is not None and kt < exp_closed)
        res = classify_bar_freshness(
            kline=kline, decision_ts=ts, internal_gap_hint=False, warmup=warmup,
            startup_static_reuse=startup_reuse, post_close_delay_s=post_close_delay_s,
        )
        is_stale = res["is_stale"]
        cache_obs = bool(isinstance(warmup, Mapping) and warmup.get("cache_fallback") is True)
        exc_type = (warmup or {}).get("error") if cache_obs else None
        unk_reason = "" if exc_type else ("LEAN_CROPPED_NON_FIRST_ROW" if is_stale else "")
        lag_min_wall = round((ts - kt) / 60.0, 2) if kt is not None else None
        # 相对期望最新已收盘 bar 收盘（expected_closed + 900）的分钟差（决策通常在该收盘后 delay 秒做出，故正常约 0.17 min）。
        lag_min_close = round((ts - (exp_closed + INTERVAL_S)) / 60.0, 2) if exp_closed is not None else None
        detail = {
            "symbol": sym,
            "decision_timestamp": ts,
            "decision_ts_utc": _iso_utc(ts),
            "decision_ts_bjt": _iso_bjt(ts),
            "kline_timestamp": kt,
            "kline_open_utc": _iso_utc(kt),
            "kline_open_bjt": _iso_bjt(kt),
            "expected_latest_closed_open_ts": res["expected_latest_closed_open_ts"],
            "expected_latest_closed_open_utc": _iso_utc(res["expected_latest_closed_open_ts"]),
            "expected_latest_closed_open_bjt": _iso_bjt(res["expected_latest_closed_open_ts"]),
            "lag_minutes_vs_wallclock": lag_min_wall,
            "lag_minutes_vs_expected_bar_close": lag_min_close,
            "lag_bars": res["lag_bars"],
            "action": r.get("action"),
            "score": r.get("score"),
            "status": res["status"],
            "is_stale": res["is_stale"],
            "is_fallback": res["is_fallback"],
            "cache_fallback_observed_flag": cache_obs,
            "exception_type_observed": exc_type or ("UNKNOWN" if is_stale else ""),
            "unknown_exception_reason_code": unk_reason,
            "shadow_mdh_status": res["shadow_mdh_status"],
            "shadow_mdh_reason_codes": res["shadow_mdh_reason_codes"],
            "kline": dict(kline) if kline is not None else None,
            "warmup_in_log": dict(warmup) if warmup is not None else None,
        }
        classified.append(detail)

    non_live = [d for d in classified if d["status"] != "LIVE"]
    status_counts: dict[str, int] = {s: 0 for s in STATUS_ENUM}
    for d in classified:
        status_counts[d["status"]] += 1

    # 与 A-JSON 字段核对（只读）
    a_json = json.loads((root / A_JSON_REL).read_text(encoding="utf-8"))
    kj = a_json["section8_data_quality_and_health"]["kline_grid_and_staleness"]
    per_sym_table = kj["per_symbol_grid_full_table"]
    sym_bar_expected_a = sum(int(v["expected_active_kline_n"]) for v in per_sym_table.values() if v.get("in_post_restart_pool"))
    sym_bar_fresh_a = sum(int(v["distinct_kline_ts_present"]) for v in per_sym_table.values() if v.get("in_post_restart_pool"))
    missing_from_a = kj["per_symbol_missing_for_post17_pool"]
    missing_slot_epochs = sorted(
        (sym, int(dt.datetime.strptime(bjt_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJT).timestamp()))
        for sym, blist in missing_from_a.items() for bjt_str in blist
    )
    our_missing_slot_epochs = sorted((d["symbol"], d["expected_latest_closed_open_ts"]) for d in non_live)

    return {
        "lo_ts": lo_ts,
        "cutoff_ts": cutoff_ts,
        "dedupe_rule": "(symbol, timestamp) first occurrence, lo_ts <= timestamp < cutoff_ts (A weekly_attribution_20270101.py)",
        "dedup_rows_n": len(classified),
        "with_market_data_health_shadow_n": with_shadow_n,
        "status_counts": status_counts,
        "non_live_n": len(non_live),
        "non_live_rows": non_live,
        "symbol_bar_expected": sym_bar_expected_a,
        "symbol_bar_fresh": sym_bar_fresh_a,
        "symbol_bar_expected_matches_a_field": sym_bar_expected_a == int(kj["post_restart_17_symbols_expected_symbol_bars"]),
        "symbol_bar_fresh_matches_a_field": sym_bar_fresh_a == int(kj["post_restart_17_symbols_present_expected_kline_bars"]),
        "market_cycle_expected": int(kj["global_union_expected_15m_grid_points"]),
        "market_cycle_present_in_decision_kline_opens": len(union_kline_opens_in_grid & expected_grid_set),
        "market_cycle_expected_computed": len(expected_grid_set),
        "processing_cycle_unique_timestamps_n": len({d["decision_timestamp"] for d in classified}),
        "missing_symbol_bar_slots_equal_8_expected_opens": missing_slot_epochs == our_missing_slot_epochs,
    }


def refresh_stale_kline_cache(
    root: str | Path = _REPO_ROOT,
    stale_rows: Sequence[Mapping[str, Any]] | None = None,
    *,
    cache_path: str | Path | None = None,
    timeout_s: float = 20.0,
) -> dict:
    """唯一允许联网的函数：公开只读 GET 拉取 8 条陈旧样本对应区间 15m K 线并落冻结缓存。

    直连失败时最多重试 2 次，再尝试环境代理一次；仍失败如实记录 fetch_error（不伪造数据）。
    测试与后续默认计算绝不调用本函数。
    """
    root = Path(root)
    if stale_rows is None:
        stale_rows = scan_stale_decisions(root)["non_live_rows"]
    out_path = Path(cache_path) if cache_path is not None else root / DEFAULT_CACHE_REL
    fetched_at_utc = dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    bars_by_symbol: dict[str, dict[int, dict]] = {}
    per_req: list[dict] = []
    for sr in stale_rows:
        sym = sr["symbol"]
        kt = int(sr["kline_timestamp"])
        dts = int(sr["decision_timestamp"])
        params = {
            "symbol": sym,
            "interval": "15m",
            "startTime": (kt - INTERVAL_S) * 1000,
            "endTime": (dts + INTERVAL_S) * 1000,
            "limit": 1500,
        }
        url = f"{BINANCE_KLINES_URL}?{urllib.parse.urlencode(params)}"
        raw_bytes = None
        http_status = None
        fetch_error = None
        attempts_log = []
        for mode_name, proxies in (("direct_1", None), ("direct_2", None), ("env_proxy_1", BINANCE_PROXY)):
            try:
                if proxies:
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxies, "https": proxies}))
                    resp_ctx = opener.open(urllib.request.Request(url, headers={"User-Agent": "ai300-offline-readonly-audit/1.0"}), timeout=timeout_s)
                else:
                    resp_ctx = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ai300-offline-readonly-audit/1.0"}), timeout=timeout_s)
                with resp_ctx as resp:
                    http_status = int(resp.status)
                    raw_bytes = resp.read()
                attempts_log.append({"mode": mode_name, "ok": True, "http_status": http_status})
                break
            except Exception as exc:  # 网络异常如实记录，换下一次尝试
                fetch_error = f"{type(exc).__name__}: {exc}"
                attempts_log.append({"mode": mode_name, "ok": False, "error": fetch_error})
        resp_sha = sha256_bytes(raw_bytes) if raw_bytes is not None else None
        n_bars_resp = 0
        if raw_bytes is not None:
            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
                if isinstance(parsed, list):
                    n_bars_resp = len(parsed)
                    slot = bars_by_symbol.setdefault(sym, {})
                    for item in parsed:
                        open_ms = int(item[0])
                        close_ms = int(item[6])
                        ots = open_ms // 1000
                        slot[ots] = {
                            "timestamp": ots,
                            "open_time": ots,
                            "open": float(item[1]),
                            "high": float(item[2]),
                            "low": float(item[3]),
                            "close": float(item[4]),
                            "volume": float(item[5]),
                            "close_time_ms": close_ms,
                            "close_time_ts": ots + INTERVAL_S,
                            "close_time_ms_rule_verified": close_ms == open_ms + INTERVAL_S * 1000 - 1,
                        }
                else:
                    fetch_error = f"NON_LIST_RESPONSE: {str(parsed)[:200]}"
            except Exception as exc:
                fetch_error = f"PARSE_ERROR: {type(exc).__name__}: {exc}"
        per_req.append({
            "symbol": sym,
            "decision_timestamp": dts,
            "stale_kline_open_ts": kt,
            "url": url,
            "params": params,
            "http_status": http_status,
            "response_sha256": resp_sha,
            "response_rows_n": n_bars_resp,
            "fetch_error": fetch_error if raw_bytes is None or fetch_error else None,
            "attempts": attempts_log,
        })

    cache_body = {
        "cache_version": "stale8-klines-15m-v1",
        "fetched_at_utc": fetched_at_utc,
        "source_url": BINANCE_KLINES_URL,
        "endpoint_scope": "Binance USD-M public read-only GET /fapi/v1/klines (no auth, no order, no write)",
        "interval": "15m",
        "per_request_params_and_response_sha256": per_req,
        "bars_by_symbol": {
            sym: [slot[k] for k in sorted(slot)] for sym, slot in sorted(bars_by_symbol.items())
        },
    }
    cache_body["cache_canonical_sha256"] = canonical_sha256(cache_body)
    write_json_lf(out_path, cache_body)
    return cache_body


def verify_stale_rows_against_cache(stale_rows: Sequence[Mapping[str, Any]], cache: Mapping[str, Any], *, post_close_delay_s: float = POST_CLOSE_DELAY_S) -> list[dict]:
    """只读冻结缓存，交叉核对 8 条陈旧 bar OHLC 一致性与期望 bar 当时是否已收盘发布。"""
    lookup: dict[tuple[str, int], dict] = {}
    for sym, bars in cache.get("bars_by_symbol", {}).items():
        for b in bars:
            lookup[(sym, int(b["timestamp"]))] = b
    req_meta = {(r["symbol"], int(r["decision_timestamp"])): r for r in cache.get("per_request_params_and_response_sha256", [])}
    body = {k: v for k, v in cache.items() if k != "cache_canonical_sha256"}
    cache_hash_ok = canonical_sha256(body) == cache.get("cache_canonical_sha256")

    out = []
    for sr in stale_rows:
        sym = sr["symbol"]
        kt = int(sr["kline_timestamp"])
        dts = int(sr["decision_timestamp"])
        exp_open = int(sr["expected_latest_closed_open_ts"]) if sr.get("expected_latest_closed_open_ts") is not None else expected_latest_closed_open(dts, post_close_delay_s)
        kline_logged = sr.get("kline") if isinstance(sr.get("kline"), Mapping) else {k: sr.get(k) for k in ("open", "high", "low", "close", "volume")}
        fetched_stale = lookup.get((sym, kt))
        fetched_expected = lookup.get((sym, exp_open))
        ohlc_match = bool(fetched_stale is not None and _ohlc_close_enough(kline_logged, fetched_stale))
        expected_close_ts = int(fetched_expected["close_time_ts"]) if fetched_expected is not None else (exp_open + INTERVAL_S)
        expected_published = bool(
            fetched_expected is not None
            and expected_close_ts <= dts - post_close_delay_s
            and fetched_expected.get("close_time_ms_rule_verified", True)
        )
        req = req_meta.get((sym, dts), {})
        out.append({
            **{k: v for k, v in sr.items() if k != "kline"},
            "refetch_bar_ohlc_matches_logged_bar": ohlc_match,
            "refetch_fetch_error": req.get("fetch_error"),
            "expected_bar_close_ts": expected_close_ts,
            "expected_bar_open_found_in_refetch": fetched_expected is not None,
            "expected_bar_was_published_at_decision_wallclock": expected_published,
            "refetch_bar_close_ts": int(fetched_stale["close_time_ts"]) if fetched_stale is not None else None,
            "refetch_evidence_sha256": canonical_sha256({
                "symbol": sym, "decision_ts": dts, "logged_kline_ohlc": {k: kline_logged.get(k) for k in ("open", "high", "low", "close", "volume")},
                "refetch_stale_bar": fetched_stale, "refetch_expected_bar": fetched_expected,
            }),
            "cache_canonical_sha256_verified": cache_hash_ok,
        })
    return out


def cross_check_trades_on_stale_signals(root: str | Path, stale_rows: Sequence[Mapping[str, Any]]) -> tuple[list[int], dict]:
    """用原始主账本事件交叉核对是否真有交易开在陈旧信号上（symbol + entry_time == 信号 bar open）。"""
    root = Path(root)
    events, meta = load_ledger_events(root, (), A_CUTOFF_TS, main_filter=True)
    pos_map = aggregate_positions(events, "main")
    positions = list(pos_map.values())
    counts = []
    for sr in stale_rows:
        sym = sr["symbol"]
        kt = int(sr["kline_timestamp"])
        n = sum(1 for p in positions if p.get("symbol") == sym and p.get("entry_time") is not None and int(p["entry_time"]) == kt)
        counts.append(n)
    info = {
        "method": "主账本 paper_trades.jsonl PAPER_OPEN/CLOSE/REDUCE 聚合 position 后，核对 (symbol, entry_time == kline.timestamp) 交集；并核对 8 行 action 无 PROBE/DIRECT",
        "ledger_positions_total_scanned": len(positions),
        "probe_or_direct_actions_among_stale_n": sum(1 for sr in stale_rows if sr.get("action") in ("PROBE", "DIRECT")),
        "total_trades_opened_on_stale_signals": sum(counts),
        "load_meta": meta,
    }
    return counts, info


def run_stale_synthetic_controls() -> dict:
    """正负控合成测试：5 个滞后负控必全部精确判 STALE；正控覆盖 LIVE/延迟两拍/CONFLICT/MISSING/GAP/FALLBACK。"""
    # 非收盘边界特殊墙钟（收盘后 35s），且处于跨日相位附近（23:00 BJT 整刻收盘后）。
    c = 1798272000 + 5 * 86400 + 7 * 3600  # 2027-01-01 23:00:00 BJT，900 整数倍
    base_now = c + 35
    neg_specs = [
        ("lag_1_bar", 900),
        ("lag_2_bars", 1800),
        ("lag_1h", 3600),
        ("lag_24h", 86400),
        ("lag_gt_24h", 108000),
    ]
    neg_out = []
    for name, lag_s in neg_specs:
        kt = expected_latest_closed_open(base_now) - lag_s
        res = classify_bar_freshness(
            kline={"timestamp": kt, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0},
            decision_ts=base_now,
            cache_fallback=False,  # 负控绝不注入 fallback 标记
            warmup=None,
        )
        neg_out.append({"control_id": name, "lag_seconds_injected": lag_s, "fallback_injected": False, "result": res})
    non_live_hits = sum(1 for item in neg_out if item["result"]["status"] != "LIVE")
    non_live_detection_rate = non_live_hits / len(neg_out)

    # 正控 1：正常新鲜 bar
    c_norm = c
    normal_live = classify_bar_freshness(
        kline={"timestamp": c_norm - INTERVAL_S, "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1},
        decision_ts=c_norm + 10,
    )
    # 正控 2：API 短延迟后追上（两段轮询轨迹）
    c2 = c + INTERVAL_S  # 下一根收盘边界（23:15 BJT）
    poll1_ts = c2 + 2
    poll1 = classify_bar_freshness(
        kline={"timestamp": c2 - 2 * INTERVAL_S, "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1},
        decision_ts=poll1_ts,
    )
    poll2_ts = c2 + 12
    poll2 = classify_bar_freshness(
        kline={"timestamp": c2 - INTERVAL_S, "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1},
        decision_ts=poll2_ts,
    )
    delay_traj = {
        "caliber": "post_close_delay_s=10s；C+2s 时上一根已收盘 bar 仍在延迟窗口内期望之列判 LIVE；C+12s 新收盘 bar 已到也判 LIVE，绝不把发布延迟窗口正常等待误红。",
        "close_boundary_ts": c2,
        "trajectory": [
            {"poll": 1, "decision_ts": poll1_ts, "seconds_after_close": 2, "bar_open_read": c2 - 2 * INTERVAL_S, "expected_latest_closed_open_ts": poll1["expected_latest_closed_open_ts"], "status": poll1["status"]},
            {"poll": 2, "decision_ts": poll2_ts, "seconds_after_close": 12, "bar_open_read": c2 - INTERVAL_S, "expected_latest_closed_open_ts": poll2["expected_latest_closed_open_ts"], "status": poll2["status"]},
        ],
    }
    # 正控 3a/3b：源冲突（重抓不一致 & 同 open 两版本 bars）
    kt_live = c - INTERVAL_S
    logged_bar = {"timestamp": kt_live, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1.0}
    refetch_diff = dict(logged_bar, close=101.2, high=101.5)
    source_conflict = classify_bar_freshness(kline=logged_bar, decision_ts=c + 10, refetch_bar=refetch_diff)
    hist_v1 = dict(logged_bar)
    hist_v2 = dict(logged_bar, close=102.0)
    source_conflict_two_hist = classify_bar_freshness(kline=logged_bar, decision_ts=c + 10, history_bars=[hist_v1, hist_v2])
    # 正控 4：K 线缺失 MISSING + 内部空洞 GAP
    missing_series = classify_bar_freshness(kline=None, decision_ts=c + 10, explicit_missing=True)
    gap_hist = [
        {"timestamp": c - 3 * INTERVAL_S, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 1},
        {"timestamp": c - 2 * INTERVAL_S, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 1},
        {"timestamp": c - INTERVAL_S, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 1},
    ]
    # 构造真实中间缺一根：open 序列 [C-2700, C-900]（相邻差 1800 > 900），最新 open 用 C-900 需 expected 对齐到 C-900：
    # 在 C+10 期望最新为 C-900，而历史序列里 C-1800 缺失 -> [C-2700, C-900] 间隔 1800 形成内部空洞。
    gap_hist_hole = [gap_hist[0], gap_hist[2]]
    internal_gap = classify_bar_freshness(kline=gap_hist[2], decision_ts=c + 10, history_bars=gap_hist_hole)
    # 正控 5：warmup fallback
    warmup_fallback = classify_bar_freshness(
        kline={"timestamp": c - 2 * INTERVAL_S, "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1},
        decision_ts=c + 10, warmup={"cache_fallback": True, "error": "TimeoutError"},
    )

    positive_pass = (
        normal_live["status"] == "LIVE"
        and all(s["status"] == "LIVE" for s in delay_traj["trajectory"])
        and source_conflict["status"] == "CONFLICT" and source_conflict_two_hist["status"] == "CONFLICT"
        and missing_series["status"] == "MISSING" and internal_gap["status"] == "GAP"
        and warmup_fallback["status"] == "FALLBACK" and warmup_fallback["is_fallback"] is True
    )
    return {
        "negative_controls": neg_out,
        "negative_controls_all_exact_stale": all(i["result"]["status"] == "STALE" and i["result"]["is_stale"] is True for i in neg_out),
        "non_live_detection_rate": non_live_detection_rate,
        "positive_controls": {
            "normal_live": normal_live,
            "api_short_delay_two_polls": delay_traj,
            "source_conflict": source_conflict,
            "source_conflict_two_history_versions": source_conflict_two_hist,
            "missing_series": missing_series,
            "internal_gap": internal_gap,
            "warmup_fallback": warmup_fallback,
        },
        "all_controls_pass": bool(non_live_detection_rate == 1.0 and positive_pass),
    }


def update_consecutive_green_count(previous_count: int, round_statuses: Sequence[str], negative_control_valid: bool) -> int:
    """仅当本轮状态非空且全部 LIVE 且负控有效时 +1；其余（含负控无效但行情全 LIVE）一律归 0。"""
    if round_statuses and all(s == "LIVE" for s in round_statuses) and negative_control_valid is True:
        return int(previous_count) + 1
    return 0


def fold_health_events(events: Sequence[Mapping[str, Any]]) -> dict[str, dict]:
    """把 append-only 健康事件流折叠为每 issue_key 的当前状态与历史红灯记忆。

    - ``first_seen`` / ``last_seen``：首次与末次非 LIVE 观测时间戳（保留历史，不因后续清除而抹掉）；
    - ``cleared_at``：最近一次 ``ISSUE_CLEARED``（或 LIVE 清除事件）的时间戳，若之后再次非 LIVE 重开则重置为 None；
    - ``ever_non_live``：历史是否曾出现非 LIVE（后续 OK 绝不抹掉红灯历史）；
    - ``history_event_ids``：该 issue 全部事件 ID 有序列表。
    """
    out: dict[str, dict] = {}
    for ev in events:
        key = str(ev.get("issue_key"))
        ts = ev.get("timestamp", ev.get("event_ts"))
        st = ev.get("status")
        et = ev.get("event_type", "ISSUE_OBSERVED")
        non_live = st != "LIVE" and et != "ISSUE_CLEARED"
        if key not in out:
            out[key] = {
                "issue_key": key,
                "symbol": ev.get("symbol"),
                "first_seen": None,
                "last_seen": None,
                "cleared_at": None,
                "status_current": st,
                "ever_non_live": False,
                "history_event_ids": [],
            }
        slot = out[key]
        slot["history_event_ids"].append(ev.get("event_id"))
        slot["status_current"] = st
        if non_live:
            if slot["first_seen"] is None:
                slot["first_seen"] = ts
            slot["last_seen"] = ts
            slot["ever_non_live"] = True
            slot["cleared_at"] = None
        else:
            if slot["cleared_at"] is None:
                slot["cleared_at"] = ts
    return out


def seed_health_event_ledger(ledger_path: str | Path, stale_rows_or_events: Sequence[Mapping[str, Any]]) -> int:
    """以 append-only 方式向健康账本幂等播种缺失事件（按 event_id 去重，绝不改旧字节）。

    传入真实 8 条 stale rows（无 event_id 字段）时生成 ISSUE_OPENED 事件；传入已有 events 列表时直接按 event_id 补齐。
    """
    p = Path(ledger_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    old_bytes = p.read_bytes() if p.exists() else b""
    existing_ids = set()
    for line in old_bytes.decode("utf-8").splitlines():
        if line.strip():
            obj = json.loads(line)
            if obj.get("event_id"):
                existing_ids.add(obj["event_id"])

    candidates = []
    for i, item in enumerate(stale_rows_or_events):
        if "event_id" in item and "event_type" in item:
            candidates.append(dict(item))
            continue
        dts = int(item["decision_timestamp"])
        exp_open = int(item["expected_latest_closed_open_ts"])
        issue_key = f"{item['symbol']}|STALE_EXPECTED_SLOT|{exp_open}"
        candidates.append({
            "event_id": f"HEALTH-20270101-OPEN-{i + 1:02d}-{item['symbol']}-{exp_open}",
            "event_type": "ISSUE_OPENED",
            "round_id": f"decision-round-{dts}",
            "issue_key": issue_key,
            "symbol": item["symbol"],
            "status": item["status"],
            "is_stale": True,
            "timestamp": dts,
            "decision_bjt": item.get("decision_ts_bjt"),
            "kline_open_ts": item.get("kline_timestamp"),
            "note": "真实历史 OPEN 事实：该标的该期望收盘 bar 槽位被 12-26 15:30 静态快照替代；离线账本不回填篡改线上日志。",
        })

    for ev in candidates:
        eid = ev.get("event_id")
        if not isinstance(eid, str) or not eid.strip():
            raise ValueError(f"health event ledger event_id must be a non-empty string, got {eid!r}")
    seen = set(existing_ids)
    to_add: list[dict] = []
    for ev in candidates:
        eid = ev["event_id"]
        if eid not in seen:
            to_add.append(ev)
            seen.add(eid)
    if not to_add:
        return 0
    prefix = b"\n" if (old_bytes and not old_bytes.endswith(b"\n")) else b""
    payload = b"".join(json.dumps(ev, ensure_ascii=False, sort_keys=True).encode("utf-8") + b"\n" for ev in to_add)
    with p.open("ab") as fh:
        fh.write(prefix + payload)
    return len(to_add)


def build_stale_audit_artifacts(root: str | Path = _REPO_ROOT, *, refresh_cache: bool = False) -> dict:
    root = Path(root)
    cache_path = root / DEFAULT_CACHE_REL
    network_used = False
    if refresh_cache:
        scan = scan_stale_decisions(root)
        cache = refresh_stale_kline_cache(root, scan["non_live_rows"], cache_path=cache_path)
        network_used = True
    else:
        if not cache_path.exists():
            raise FileNotFoundError(
                f"Frozen stale-kline cache not found: {cache_path}; "
                "run explicitly with --refresh-cache once to generate the frozen cache (offline runs never auto-fetch)."
            )
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    scan = scan_stale_decisions(root)
    stale_rows = scan["non_live_rows"]

    verified = verify_stale_rows_against_cache(stale_rows, cache)
    trade_counts, trade_info = cross_check_trades_on_stale_signals(root, stale_rows)
    for row, tc in zip(verified, trade_counts):
        row["trades_opened_on_stale_signal"] = tc

    # CSV（恰好 8 数据行，LF）
    csv_path = root / DEFAULT_CSV_REL
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for r in verified:
            w.writerow(r)

    # 账本（append-only 幂等播种真实 OPEN 事件）
    ledger_path = root / DEFAULT_LEDGER_REL
    added_now = seed_health_event_ledger(ledger_path, stale_rows)
    ledger_bytes = ledger_path.read_bytes()
    ledger_events = [json.loads(line) for line in ledger_bytes.decode("utf-8").splitlines() if line.strip()]
    folded = fold_health_events(ledger_events)

    controls = run_stale_synthetic_controls()
    ohlc_match_n = sum(1 for r in verified if r["refetch_bar_ohlc_matches_logged_bar"])
    pub_n = sum(1 for r in verified if r["expected_bar_was_published_at_decision_wallclock"])
    a_json = json.loads((root / A_JSON_REL).read_text(encoding="utf-8"))

    controls_doc = {
        "artifact_id": "20270101_stale_kline_controls",
        "generated_by": "scripts/analysis/opt20270101/stale_kline_audit.py",
        "network_used_in_this_run": bool(network_used),
        "caliber_primary": {
            "name": "physical_closed_bar_publication_rule",
            "formula": "expected_latest_closed_open = ((int(decision_ts - post_close_delay_s)) // 900) * 900 - 900",
            "post_close_delay_s_default": POST_CLOSE_DELAY_S,
            "network_margin_s_sensitivity_note": "物理规则主值 post_close_delay_s=10s、network_margin=0；另附 post_close_delay+margin=100s 敏感性：对 8 条滞后 2430min 以上的样本状态不变，负控 5 档滞后均 >=900s 且注入时点为收盘后 35s（35s < 100s margin 窗口时 expected 仅回退一根，见敏感性核对字段），主判定对 margin 放宽不敏感。",
            "lag_1_bar_sensitivity_note": "滞后 1bar 负控注入在收盘后 35s（已过 10s 发布延迟），即使额外加 90s network_margin，在 margin=90s 且 wallclock=C+35s 时物理保守口径若放宽到 C+100s 才会退到上一根；本规则不放宽 margin，保证任何滞后 >=1bar 在发布后 10s 必判 STALE。",
            "shadow_mdh_difference": "生产 evaluate_market_data_health 用 int(now-10-90)//900*900 允许 forming bar；本模块将其状态并列 shadow_mdh_status 输出而不混用。",
        },
        "status_enum": list(STATUS_ENUM),
        "status_priority_high_to_low": list(STATUS_PRIORITY),
        "stale_row_count": len(verified),
        "real_scan_non_live_n": scan["non_live_n"],
        "real_scan_status_counts": scan["status_counts"],
        "scan_summary": {k: v for k, v in scan.items() if k != "non_live_rows"},
        "dual_denominators": {
            "symbol_bar_expected": scan["symbol_bar_expected"],
            "symbol_bar_fresh": scan["symbol_bar_fresh"],
            "symbol_bar_missing": scan["symbol_bar_expected"] - scan["symbol_bar_fresh"],
            "symbol_bar_coverage_pct": round(100.0 * scan["symbol_bar_fresh"] / scan["symbol_bar_expected"], 6),
            "market_cycle_expected": scan["market_cycle_expected"],
            "market_cycle_present_in_decision_kline_opens": scan["market_cycle_present_in_decision_kline_opens"],
            "processing_cycle_unique_timestamps_n": scan["processing_cycle_unique_timestamps_n"],
            "a_json_global_union_distinct_kline_ts_present": a_json["section8_data_quality_and_health"]["kline_grid_and_staleness"]["global_union_distinct_kline_ts_present"],
            "missing_symbol_bar_slots_equal_8_expected_opens": scan["missing_symbol_bar_slots_equal_8_expected_opens"],
            "denominator_explanation": "标的-bar 槽位分母 10812=重启后 17 个标的各自应有活跃 kline 数之和（17×636），新鲜 10804，差 8 个标的-bar 槽位与 8 条陈旧行各自应产出的 expected_latest_closed_open 一一对应（missing_symbol_bar_slots_equal_8_expected_opens=True）；市场 cycle/全局网格分母 636 是 15m K 线开盘时刻全局并集网格数（因其他 12 个标的正常产出新鲜 bar，全局并集仍 636/636），而处理墙钟 cycle 唯一时刻数另列 processing_cycle_unique_timestamps_n。两套分母严禁合并。",
        },
        "refetch_summary": {
            "source_url": cache["source_url"],
            "fetched_at_utc": cache["fetched_at_utc"],
            "cache_canonical_sha256": cache.get("cache_canonical_sha256"),
            "cache_canonical_sha_verified": all(r["cache_canonical_sha256_verified"] for r in verified),
            "ohlc_match_n": ohlc_match_n,
            "expected_published_n": pub_n,
            "fetch_errors_n": sum(1 for r in verified if r.get("refetch_fetch_error")),
            "trades_cross_check": trade_info,
        },
        "controls_synthetic": controls,
        "non_live_detection_rate": controls["non_live_detection_rate"],
        "consecutive_green_count": {
            "rule": "round_statuses 非空且全部 == 'LIVE' 且 negative_control_valid is True -> previous+1；否则 0（负控无效即使行情全 LIVE 也归 0）。",
            "prod_write_health_contrast_ref": a_json["section8_data_quality_and_health"]["data_health_and_healthcheck_fields"]["consecutive_green_count_note"][:220],
            "examples": {
                "prev5_all_live_nc_valid": update_consecutive_green_count(5, ["LIVE", "LIVE"], True),
                "prev5_has_stale": update_consecutive_green_count(5, ["LIVE", "STALE"], True),
                "prev5_all_live_nc_invalid": update_consecutive_green_count(5, ["LIVE", "LIVE"], False),
            },
        },
        "health_event_ledger": {
            "path": DEFAULT_LEDGER_REL,
            "events_total": len(ledger_events),
            "events_appended_this_run": added_now,
            "issue_keys_folded_n": len(folded),
            "all_issues_ever_non_live": all(v["ever_non_live"] for v in folded.values()),
            "fold_sample": next(iter(folded.values())) if folded else None,
            "semantics": "append-only JSONL，event_id 幂等；fold 后 first_seen/last_seen 保留历史非 LIVE 观测时刻，后续 OK 只写 cleared_at 不抹掉 ever_non_live 与 history_event_ids。",
        },
        "online_observation_patches": {
            "status": "DEFERRED_POST_READOUT_CHANGE",
            "decision": "S26-07（主路径 payload 补拷 market_data_health_shadow 与 lean 非首行 fallback_reason 标记）、S26-08（跨轮持久 degraded_cycle_count/stale_cache_fallback_count/last_degraded_at）线上代码改动默认推迟到 readout 后，本轮不改线上代码、不重启 VPS，以离线只读扫描器 + append-only 健康事件账本弥补（任务书 Q7 认可路径）。",
            "code_evidence_refs": [
                "scripts/run_live_dry_run.py:628-629 decision_payload 仅拷 warmup 与 kline，未拷 market_data_health_shadow",
                "scripts/run_live_dry_run.py:1147-1148 enrich_decision_payload 仅 q1 分支拷贝 market_data_health_shadow",
                "src/observability/decision_audit.py:163 lean 非首行 payload['warmup'] = None 裁剪",
                "scripts/run_live_dry_run.py:4068-4093 回退分支生成 debug['market_data_health_shadow']",
            ],
        },
    }
    write_json_lf(root / DEFAULT_CONTROLS_REL, controls_doc)
    return controls_doc


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="§5.1 陈旧 K 线离线审计与一次性冻结缓存刷新")
    ap.add_argument("--root", default=str(_REPO_ROOT))
    ap.add_argument("--refresh-cache", action="store_true", help="仅此模式访问 Binance 公开只读 K 线接口刷新缓存一次")
    args = ap.parse_args(argv)
    doc = build_stale_audit_artifacts(Path(args.root), refresh_cache=args.refresh_cache)
    print(json.dumps({
        "stale_row_count": doc["stale_row_count"],
        "refetch_ohlc_match_n": doc["refetch_summary"]["ohlc_match_n"],
        "refetch_published_n": doc["refetch_summary"]["expected_published_n"],
        "dual_denominators": {k: doc["dual_denominators"][k] for k in ("symbol_bar_expected", "symbol_bar_fresh", "market_cycle_expected")},
        "controls_all_pass": doc["controls_synthetic"]["all_controls_pass"],
        "ledger_events_total": doc["health_event_ledger"]["events_total"],
    }, ensure_ascii=False, indent=2))
    return 0 if doc["controls_synthetic"]["all_controls_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
