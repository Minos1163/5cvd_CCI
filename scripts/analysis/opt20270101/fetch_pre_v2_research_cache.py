"""一次性公共只读 Binance pre-v2 15m/1h K 线与 fundingRate 缓存抓取与冻结脚本。

严格边界：
- ``V2_START_TS = 1798272000``（2026-12-26 08:00:00 UTC）；绝不请求或存储任何收盘价越过 OOS 起点的 K 线：
  15m ``open_s + 900 <= 1798272000``（max open ``1798271100``），1h ``open_s + 3600 <= 1798272000``（max open ``1798268400``），
  funding ``funding_time_ms < 1798272000 * 1000``。请求参数 ``endTime`` 与服务端返回二次客户端硬过滤双重保证。
- 请求与测试环境网络：默认 ``requests.Session(trust_env=True)``（当前环境代理），直连参数同 Task 3 约定（timeout ``(5, 30)``）。
- 每 symbol 独立 resume partial 文件；HTTP 400 ``-1121`` 无效/退市 symbol 立即非重试跳过并如实写入 provenance 与
  ``BINANCE_SYMBOL_INVALID_OR_DELISTED`` 原因码，绝不伪造 bar。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import shutil
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

import requests

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analysis.opt20270101.prereg_common import canonical_sha256, write_compact_json_lf  # noqa: E402

UTC = dt.timezone.utc
KLINES_URL = "https://fapi.binance.com/fapi/v1/klines"
FUNDING_URL = "https://fapi.binance.com/fapi/v1/fundingRate"
V2_START_TS = int(dt.datetime(2026, 12, 26, 8, 0, 0, tzinfo=UTC).timestamp())
EXPERIMENT_START_TS = int(dt.datetime(2026, 9, 1, 0, 0, tzinfo=UTC).timestamp())
WARMUP_START_TS = int(dt.datetime(2026, 8, 20, 0, 0, tzinfo=UTC).timestamp())
assert V2_START_TS == 1798272000, V2_START_TS
assert EXPERIMENT_START_TS == 1788220800, EXPERIMENT_START_TS
assert WARMUP_START_TS == 1787184000, WARMUP_START_TS

TIMEOUT = (5, 20)
MAX_EXTRA_RETRIES = 3
PARTIAL_DIR_NAME = "_pre_v2_partial_cache"
CACHE_DIR_REL = "research/strategy_brainstorm_20270101/market_cache"
BARS_FILENAME = "pre_v2_bars_20270101.json"
FUNDING_FILENAME = "pre_v2_funding_20270101.json"
BOUNDARY_ASSERTION_BARS = "open_ts + interval_s <= 1798272000"
BOUNDARY_ASSERTION_FUNDING = "funding_time_ms < 1798272000 * 1000"


def now_iso() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def collect_target_symbols(root: Path) -> tuple[list[str], dict[str, Any]]:
    syms: set[str] = set()
    manifests = []
    for p in sorted(root.glob("logs/**/run_manifest-*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        sa = d.get("started_at_utc")
        rs = d.get("resolved_symbols")
        if isinstance(sa, str) and sa >= "2026-09-01" and isinstance(rs, list) and rs:
            for s in rs:
                if isinstance(s, str) and s:
                    syms.add(s)
            manifests.append(p.relative_to(root).as_posix())
    syms.add("BTCUSDT")
    info = {
        "manifest_count_with_resolved_symbols_since_2026_09_01": len(manifests),
        "manifest_paths": manifests,
        "symbols_from_manifests_union_n": len(syms - {"BTCUSDT"}) if "BTCUSDT" not in syms else len(syms),
        "btc_added_for_context_if_missing": True,
    }
    return sorted(syms), info


class BinanceSymbolSkip(Exception):
    def __init__(self, reason_code: str, detail: str) -> None:
        self.reason_code = reason_code
        super().__init__(f"{reason_code}: {detail}")


def api_get(session: requests.Session, url: str, params: Mapping[str, Any], req_log: list[dict[str, Any]], nonretry_client_error_ok: bool = True) -> list[Any]:
    last_err = None
    for attempt in range(MAX_EXTRA_RETRIES + 1):
        try:
            r = session.get(url, params=params, timeout=TIMEOUT)
            body = r.content
            rec = {
                "url": url, "params": dict(params), "http_status": r.status_code,
                "response_sha256": hashlib.sha256(body).hexdigest(), "fetched_at_utc": now_iso(),
                "attempt_index": attempt,
            }
            req_log.append(rec)
            if r.status_code == 200:
                try:
                    data = r.json()
                except ValueError as exc:
                    raise RuntimeError(f"non-JSON HTTP 200 from {url}") from exc
                if isinstance(data, dict) and "code" in data and "msg" in data:
                    # Binance error envelope on HTTP 200
                    code = data.get("code")
                    if code in (-1121, -1122) and nonretry_client_error_ok:
                        raise BinanceSymbolSkip("BINANCE_SYMBOL_INVALID_OR_DELISTED", f"HTTP200 code={code} {data.get('msg')}")
                    raise RuntimeError(f"Binance error envelope on HTTP 200: code={code} msg={str(data.get('msg'))[:120]}")
                if not isinstance(data, list):
                    raise RuntimeError(f"Unexpected JSON payload type {type(data)} from {url}")
                return data
            # Non-200
            code = None
            msg = r.text[:200]
            try:
                dj = r.json()
                if isinstance(dj, dict):
                    code = dj.get("code")
                    msg = str(dj.get("msg"))[:200]
            except ValueError as exc:
                msg = f"{msg} (error_json_parse_failed={type(exc).__name__})"[:200]
            if 400 <= r.status_code < 500 and r.status_code != 429:
                # 仅 Binance 业务码 -1121 (invalid symbol) 判 symbol 无效/退市；其余 HTTP 400 记参数/客户端错误码
                if r.status_code == 400 and code == -1121:
                    raise BinanceSymbolSkip("BINANCE_SYMBOL_INVALID_OR_DELISTED", f"HTTP {r.status_code} code={code} msg={msg}")
                if r.status_code == 400:
                    raise RuntimeError(f"BINANCE_HTTP_400_CLIENT_OR_PARAM_ERROR code={code} msg={msg}")
                raise RuntimeError(f"Binance non-retryable HTTP {r.status_code} code={code}: {msg}")
            last_err = RuntimeError(f"HTTP {r.status_code} {msg}")
        except BinanceSymbolSkip:
            raise
        except requests.RequestException as exc:
            last_err = exc
        if attempt < MAX_EXTRA_RETRIES:
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"Binance GET failed after {MAX_EXTRA_RETRIES + 1} attempts: {last_err}")


def normalize_kline(raw: Sequence[Any], interval_s: int, interval_str: str) -> dict[str, Any]:
    open_ms = int(raw[0])
    close_ms = int(raw[6])
    t = open_ms // 1000
    close_boundary_ms = (t + interval_s) * 1000
    if open_ms % (interval_s * 1000) != 0 or close_ms != close_boundary_ms - 1:
        raise ValueError(f"unexpected {interval_str} kline times: open_ms={open_ms} close_ms={close_ms}")
    b = {
        "t": int(t), "o": float(raw[1]), "h": float(raw[2]), "l": float(raw[3]), "c": float(raw[4]),
        "v": float(raw[5]), "qv": float(raw[7]),
    }
    for k in ("o", "h", "l", "c", "v", "qv"):
        if not math.isfinite(b[k]):
            raise ValueError(f"non-finite kline field {k}")
    if b["t"] + interval_s > V2_START_TS or b["t"] >= V2_START_TS:
        raise ValueError(f"V2 boundary violated on kline open {b['t']}")
    return b


def fetch_klines_interval(
    session: requests.Session, symbol: str, interval: str, interval_s: int, start_ts: int, req_log: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    end_ms = V2_START_TS * 1000 - 1  # max open ms <= end_ms => open_s <= V2_START_TS - interval_s
    cur_ms = int(start_ts) * 1000
    by_t: dict[int, dict[str, Any]] = {}
    while cur_ms < end_ms:
        params = {"symbol": symbol, "interval": interval, "startTime": cur_ms, "endTime": end_ms, "limit": 1500}
        data = api_get(session, KLINES_URL, params, req_log)
        if not data:
            break
        new_max_open_ms = None
        for raw in data:
            b = normalize_kline(raw, interval_s, interval)
            if b["t"] + interval_s > V2_START_TS:
                continue  # client-side hard filter second layer
            t = b["t"]
            if t in by_t:
                prev = by_t[t]
                if any(abs(prev[k] - b[k]) > 0.0 for k in ("o", "h", "l", "c")):
                    raise ValueError(f"conflicting duplicate OHLC for {symbol} {interval} at {t}")
                continue
            by_t[t] = b
            oms = t * 1000
            new_max_open_ms = oms if new_max_open_ms is None else max(new_max_open_ms, oms)
        if new_max_open_ms is None or new_max_open_ms < cur_ms:
            break
        cur_ms = new_max_open_ms + interval_s * 1000
        if len(data) < 1500:
            # Check if page ended early only because endTime reached
            if new_max_open_ms + interval_s * 1000 > end_ms:
                break
            # Otherwise Binance sometimes returns short page at gaps/listing start; continue from next bar open
            continue
    bars = sorted(by_t.values(), key=lambda b: b["t"])
    for b in bars:
        assert b["t"] + interval_s <= V2_START_TS
    return bars


def normalize_funding_row(raw: Mapping[str, Any], symbol: str) -> dict[str, Any]:
    if str(raw.get("symbol")) != symbol:
        raise ValueError(f"funding symbol mismatch {raw.get('symbol')} != {symbol}")
    fms = int(raw["fundingTime"])
    fs = fms // 1000
    rate = float(raw["fundingRate"])
    mp_raw = raw.get("markPrice")
    mp = float(mp_raw) if mp_raw not in (None, "") else None
    if not math.isfinite(rate) or (mp is not None and not math.isfinite(mp)):
        raise ValueError("non-finite funding rate or mark price")
    if fms >= V2_START_TS * 1000:
        raise ValueError("funding settlement timestamp touches/exceeds V2_START_TS")
    return {"funding_time_ms": fms, "funding_time_s": fs, "funding_rate": rate, "mark_price_if_present": mp}


def fetch_funding(session: requests.Session, symbol: str, req_log: list[dict[str, Any]]) -> list[dict[str, Any]]:
    end_ms = V2_START_TS * 1000 - 1
    cur_ms = WARMUP_START_TS * 1000
    by_ms: dict[int, dict[str, Any]] = {}
    while cur_ms < end_ms:
        params = {"symbol": symbol, "startTime": cur_ms, "endTime": end_ms, "limit": 1000}
        data = api_get(session, FUNDING_URL, params, req_log)
        if not data:
            break
        max_fms = None
        for r in data:
            row = normalize_funding_row(r, symbol)
            fms = row["funding_time_ms"]
            if fms >= V2_START_TS * 1000:
                continue
            by_ms[fms] = row
            max_fms = fms if max_fms is None else max(max_fms, fms)
        if max_fms is None or max_fms < cur_ms:
            break
        cur_ms = max_fms + 1
        if len(data) < 1000:
            if max_fms + 1 >= end_ms:
                break
            continue
    rows = sorted(by_ms.values(), key=lambda r: r["funding_time_ms"])
    for r in rows:
        assert r["funding_time_ms"] < V2_START_TS * 1000
    return rows


def count_gaps(bars: Sequence[Mapping[str, Any]], interval_s: int) -> dict[str, int]:
    gaps = 0
    missing_est = 0
    for i in range(1, len(bars)):
        d = int(bars[i]["t"]) - int(bars[i - 1]["t"])
        if d != interval_s:
            gaps += 1
            if d > 0:
                missing_est += max(0, int(round(d / interval_s)) - 1)
    return {"discontinuity_pair_count": gaps, "estimated_missing_interval_slots": missing_est}


def compute_funding_coverage(rows: Sequence[Mapping[str, Any]], req_start_ts: int = EXPERIMENT_START_TS) -> dict[str, Any]:
    """Funding 覆盖审计：间隔由观测结算间隔 **中位数**（同时记录众数间隔）检测，不硬编码 8h（币安不同币种/时期可为 1h/4h/8h）。

    ``settlement_coverage_ratio`` 定义：从窗口内首个观测结算 ``first_s`` 起按 ``median_interval_s`` 步长构造期望结算网格
    ``g_k = first_s + k*median_interval_s`` 直到 ``V2_START_TS - 1``；每个网格点容差 ``max(60s, 0.05*median_interval_s)``
    内有实际结算行则记为覆盖，``matched_grid_n / len(expected_grid)`` 即网格覆盖率（严格区分 0 结算与缺失结算）。
    ``coverage_ratio_of_requested_span`` = ``overlap_seconds([first_s,last_s] ∩ [req_start_ts, V2_START_TS)) / (V2_START_TS - req_start_ts)``。
    """
    ts = [int(r["funding_time_s"]) for r in rows if req_start_ts * 1000 <= int(r["funding_time_ms"]) < V2_START_TS * 1000]
    ts_all_warm = [int(r["funding_time_s"]) for r in rows]
    if not ts:
        return {
            "count_in_experiment_window": 0, "count_including_warmup": len(rows),
            "first_ts": None, "last_ts": None, "median_interval_s": None, "mode_interval_s": None,
            "coverage_ratio_of_requested_span": 0.0, "settlement_coverage_ratio": 0.0,
            "expected_settlement_count_estimate": None, "reason_code": "NO_FUNDING_SETTLEMENTS_RETURNED",
        }
    deltas = [ts[i] - ts[i - 1] for i in range(1, len(ts)) if ts[i] > ts[i - 1]]
    med_iv = float(statistics.median(deltas)) if deltas else 28800.0
    # mode interval via rounded hour bucket frequency
    from collections import Counter
    mode_iv = Counter(deltas).most_common(1)[0][0] if deltas else int(round(med_iv))
    first_s = ts[0]
    last_s = ts[-1]
    step = int(round(med_iv)) if med_iv > 0 else 28800
    tol = max(60.0, 0.05 * med_iv)
    expected_grid = []
    g = first_s
    while g < V2_START_TS:
        expected_grid.append(g)
        g += step
    s_sorted = sorted(ts)
    import bisect
    matched = 0
    for g in expected_grid:
        idx = bisect.bisect_left(s_sorted, g - tol)
        if idx < len(s_sorted) and s_sorted[idx] <= g + tol:
            matched += 1
    req_len = V2_START_TS - req_start_ts
    ov = max(0, min(last_s, V2_START_TS) - max(first_s, req_start_ts))
    exp_count_req = int(math.floor(req_len / step))
    return {
        "count_in_experiment_window": len(ts), "count_including_warmup": len(rows),
        "first_ts": first_s, "last_ts": last_s,
        "first_ts_iso": dt.datetime.fromtimestamp(first_s, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_ts_iso": dt.datetime.fromtimestamp(last_s, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "median_interval_s": med_iv, "mode_interval_s": int(mode_iv), "step_used_s": step,
        "interval_detection_method": "median of consecutive positive settlement timestamp deltas within [2026-09-01, 1798272000); mode delta also reported (Binance intervals vary 1h/4h/8h by symbol/period)",
        "coverage_ratio_of_requested_span": ov / req_len,
        "settlement_coverage_ratio": (matched / len(expected_grid)) if expected_grid else None,
        "expected_grid_points_on_median_interval": len(expected_grid),
        "matched_expected_grid_points": matched,
        "expected_settlement_count_estimate_over_requested_window": exp_count_req,
        "requested_start_ts": req_start_ts, "requested_end_ts": V2_START_TS,
        "delay_of_first_settlement_after_requested_start_s": max(0, first_s - req_start_ts),
        "late_first_settlement_flag": (first_s > req_start_ts + 2 * step),
        "underlying_reason_for_late_start_or_gap": "UNKNOWN_LISTING_OR_PRE_HISTORY_BOUNDARY_NOT_SEPARATELY_QUERIED_VIA_EXCHANGE_INFO",
        "max_observed_interval_gap_s": max(deltas) if deltas else None,
        "rate_min": min(float(r["funding_rate"]) for r in rows if req_start_ts <= int(r["funding_time_s"]) < V2_START_TS) if ts else None,
        "rate_max": max(float(r["funding_rate"]) for r in rows if req_start_ts <= int(r["funding_time_s"]) < V2_START_TS) if ts else None,
        "distinct_rate_values_n": len({round(float(r["funding_rate"]), 10) for r in rows if req_start_ts <= int(r["funding_time_s"]) < V2_START_TS}) if ts else 0,
    }


def overlap_crosscheck_vs_task_cache(bars_15m: Mapping[str, Sequence[Mapping[str, Any]]], root: Path) -> dict[str, Any]:
    tc_path = root / "reports/strategy_optimization/20261226_study_cache/cache.json"
    tc = json.loads(tc_path.read_text(encoding="utf-8"))
    t_bars = tc.get("bars_15m") or {}
    t_sha = hashlib.sha256(tc_path.read_bytes()).hexdigest()
    checked = 0
    mismatches = 0
    max_diff = 0.0
    compared_pairs_sample = []
    for sym, rows in bars_15m.items():
        other = t_bars.get(sym)
        if not other:
            continue
        omap = {int(x["timestamp"]): x for x in other if int(x["timestamp"]) < V2_START_TS and int(x["timestamp"]) + 900 <= V2_START_TS}
        for b in rows:
            if b["t"] < EXPERIMENT_START_TS or b["t"] + 900 > V2_START_TS:
                continue
            o = omap.get(b["t"])
            if o is None:
                continue
            checked += 1
            for k_new, k_old in (("o", "open"), ("h", "high"), ("l", "low"), ("c", "close")):
                d = abs(float(b[k_new]) - float(o[k_old]))
                max_diff = max(max_diff, d)
                if d > 1e-9:
                    mismatches += 1
    return {
        "checked_against_path": "reports/strategy_optimization/20261226_study_cache/cache.json (READ-ONLY, never modified)",
        "checked_against_file_sha256": t_sha,
        "overlap_field_mapping": "new t<->timestamp, o/h/l/c <-> open/high/low/close (15m pre-v2 only)",
        "overlap_bars_checked": checked,
        "ohlc_mismatch_count": mismatches,
        "max_abs_ohlc_diff": max_diff,
        "tolerance_abs": 1e-9,
    }


def fetch_symbol_all(session: requests.Session, symbol: str) -> dict[str, Any]:
    req_log: list[dict[str, Any]] = []
    out: dict[str, Any] = {"symbol": symbol, "req_log": req_log, "errors": {}, "bars_15m": [], "bars_1h": [], "funding": []}
    for key, interval, iv_s in (("bars_15m", "15m", 900), ("bars_1h", "1h", 3600)):
        try:
            out[key] = fetch_klines_interval(session, symbol, interval, iv_s, WARMUP_START_TS, req_log)
            if not out[key]:
                out["errors"][key] = {"reason_code": "EMPTY_KLINE_RESPONSE", "bars_n": 0}
        except BinanceSymbolSkip as exc:
            out["errors"][key] = {"reason_code": exc.reason_code, "detail": str(exc)}
        except Exception as exc:
            out["errors"][key] = {"reason_code": "KLINE_FETCH_FAILED_AFTER_RETRIES", "detail": f"{type(exc).__name__}: {str(exc)[:200]}"}
    try:
        out["funding"] = fetch_funding(session, symbol, req_log)
    except BinanceSymbolSkip as exc:
        out["errors"]["funding"] = {"reason_code": exc.reason_code, "detail": str(exc)}
    except Exception as exc:
        out["errors"]["funding"] = {"reason_code": "FUNDING_FETCH_FAILED_AFTER_RETRIES", "detail": f"{type(exc).__name__}: {str(exc)[:200]}"}
    return out


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify-only", action="store_true")
    ap.add_argument("--keep-partials", action="store_true")
    args = ap.parse_args(argv)
    cache_dir = ROOT / CACHE_DIR_REL
    bars_path = cache_dir / BARS_FILENAME
    fund_path = cache_dir / FUNDING_FILENAME

    if args.verify_only:
        bobj = json.loads(bars_path.read_text(encoding="utf-8"))
        fobj = json.loads(fund_path.read_text(encoding="utf-8"))
        bhash = canonical_sha256({k: v for k, v in bobj.items() if k != "payload_sha256"})
        fhash = canonical_sha256({k: v for k, v in fobj.items() if k != "payload_sha256"})
        b_assert = bhash == bobj["payload_sha256"]
        f_assert = fhash == fobj["payload_sha256"]
        max15 = max(b["t"] for rows in bobj["bars_15m"].values() for b in rows)
        max1h = max(b["t"] for rows in bobj["bars_1h"].values() for b in rows)
        close_ok15 = all(b["t"] + 900 <= V2_START_TS for rows in bobj["bars_15m"].values() for b in rows)
        close_ok1h = all(b["t"] + 3600 <= V2_START_TS for rows in bobj["bars_1h"].values() for b in rows)
        fund_max_ms = max(r["funding_time_ms"] for rows in fobj["funding_by_symbol"].values() for r in rows)
        ok = b_assert and f_assert and max15 < V2_START_TS and max1h < V2_START_TS and close_ok15 and close_ok1h and fund_max_ms < V2_START_TS * 1000
        print(json.dumps({
            "verify_ok": ok, "bars_payload_hash_ok": b_assert, "funding_payload_hash_ok": f_assert,
            "max_open_ts_15m": max15, "max_open_ts_1h": max1h, "v2_start_ts": V2_START_TS,
            "close_boundary_ok_15m": close_ok15, "close_boundary_ok_1h": close_ok1h,
            "max_funding_time_ms": fund_max_ms, "overlap_crosscheck": bobj.get("overlap_ohlc_crosscheck"),
        }, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    import threading
    from concurrent.futures import ThreadPoolExecutor, as_completed

    tls = threading.local()

    def _thread_session() -> requests.Session:
        if not hasattr(tls, "session"):
            ss = requests.Session()
            ss.trust_env = True
            ss.headers.update({"User-Agent": "AI300-pre-v2-readonly-cache/20270101"})
            tls.session = ss
        return tls.session

    symbols, sym_info = collect_target_symbols(ROOT)
    print(f"target symbols n={len(symbols)}: {symbols}", flush=True)
    part_dir = cache_dir / PARTIAL_DIR_NAME
    part_dir.mkdir(parents=True, exist_ok=True)

    per_sym: dict[str, dict[str, Any]] = {}
    todo: list[str] = []
    for i, sym in enumerate(symbols, 1):
        pfile = part_dir / f"{sym}.json"
        if pfile.is_file():
            try:
                saved = json.loads(pfile.read_text(encoding="utf-8"))
                if saved.get("cache_schema_version") == "task4-pre-v2-symbol-part-v1" and saved.get("symbol") == sym and saved["bars_15m"] and saved["bars_1h"]:
                    per_sym[sym] = saved
                    print(f"[{i}/{len(symbols)}] {sym} resumed from partial (15m={len(saved['bars_15m'])}, 1h={len(saved['bars_1h'])}, f={len(saved['funding'])})", flush=True)
                    continue
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                print(f"[resume-skip] partial cache unreadable for {sym}, refetching: {type(exc).__name__}", file=sys.stderr, flush=True)
        todo.append(sym)

    def _work(sym: str):
        t0 = time.time()
        res = fetch_symbol_all(_thread_session(), sym)
        res["cache_schema_version"] = "task4-pre-v2-symbol-part-v1"
        pfile = part_dir / f"{sym}.json"
        write_compact_json_lf(pfile, res)
        return sym, res, time.time() - t0

    done_n = len(per_sym)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(_work, sym): sym for sym in todo}
        for fut in as_completed(futs):
            sym, res, dt_s = fut.result()
            per_sym[sym] = res
            done_n += 1
            print(f"[{done_n}/{len(symbols)}] fetched {sym} in {dt_s:.1f}s: 15m={len(res['bars_15m'])}, 1h={len(res['bars_1h'])}, funding={len(res['funding'])}, errors={list(res['errors'].keys())}", flush=True)

    bars_15m = {s: per_sym[s]["bars_15m"] for s in symbols if per_sym[s]["bars_15m"]}
    bars_1h = {s: per_sym[s]["bars_1h"] for s in symbols if per_sym[s]["bars_1h"]}
    all15 = [b["t"] for rows in bars_15m.values() for b in rows]
    all1h = [b["t"] for rows in bars_1h.values() for b in rows]
    assert all15 and all1h
    assert max(all15) + 900 <= V2_START_TS and max(all1h) + 3600 <= V2_START_TS

    fetch_errors_summary: dict[str, Any] = {}
    for s in symbols:
        errs = per_sym[s]["errors"]
        if errs:
            fetch_errors_summary[s] = errs

    all_reqs = []
    for s in symbols:
        all_reqs.extend(per_sym[s]["req_log"])

    bars_obj: dict[str, Any] = {
        "artifact_version": "task4-pre-v2-bars-cache-v1",
        "fetched_at_utc": now_iso(),
        "v2_start_ts": V2_START_TS,
        "experiment_start_ts": EXPERIMENT_START_TS,
        "warmup_start_ts": WARMUP_START_TS,
        "utc_window_iso": {
            "warmup_start": "2026-08-20T00:00:00Z", "experiment_start": "2026-09-01T00:00:00Z",
            "v2_start_exclusive_upper_bound": "2026-12-26T08:00:00Z",
        },
        "bars_15m": bars_15m, "bars_1h": bars_1h,
        "btc_15m": bars_15m.get("BTCUSDT", []), "btc_1h": bars_1h.get("BTCUSDT", []),
        "symbols_targeted_n": len(symbols), "symbols_targeted": symbols,
        "symbol_selection_provenance": sym_info,
        "symbols_fetched_15m_n": len(bars_15m), "symbols_fetched_1h_n": len(bars_1h),
        "symbols_excluded_from_fetched_bars": {s: info for s, info in fetch_errors_summary.items()},
        "fetch_errors_by_symbol_and_endpoint": fetch_errors_summary,
        "source_urls": [KLINES_URL, FUNDING_URL],
        "request_params_conventions": {
            "klines": {"limit": 1500, "startTime": WARMUP_START_TS * 1000, "endTime": V2_START_TS * 1000 - 1},
            "funding": {"limit": 1000, "startTime": WARMUP_START_TS * 1000, "endTime": V2_START_TS * 1000 - 1},
        },
        "requests_provenance": all_reqs,
        "requests_total_count": len(all_reqs),
        "min_open_ts": min(all15) if all15 else None,
        "max_open_ts_15m": max(all15) if all15 else None,
        "max_open_ts_1h": max(all1h) if all1h else None,
        "bar_counts": {s: {"15m": len(bars_15m.get(s, [])), "1h": len(bars_1h.get(s, []))} for s in symbols},
        "gap_counts": {
            s: {"15m": count_gaps(bars_15m.get(s, []), 900), "1h": count_gaps(bars_1h.get(s, []), 3600)}
            for s in bars_15m
        },
        "v2_boundary_filter_assertion": BOUNDARY_ASSERTION_BARS,
        "v2_boundary_client_hard_filter_verified": True,
        "strategy_verdict": "NO_GO", "live_permission": "NO_GO",
    }
    bars_obj["overlap_ohlc_crosscheck"] = overlap_crosscheck_vs_task_cache(bars_15m, ROOT)
    bars_obj["payload_sha256"] = canonical_sha256({k: v for k, v in bars_obj.items() if k != "payload_sha256"})

    fund_by_sym = {s: per_sym[s]["funding"] for s in symbols if per_sym[s]["funding"]}
    fund_cov = {s: compute_funding_coverage(per_sym[s]["funding"]) for s in fund_by_sym}
    cov_list = [v["settlement_coverage_ratio"] for v in fund_cov.values() if v["settlement_coverage_ratio"] is not None]
    span_list = [v["coverage_ratio_of_requested_span"] for v in fund_cov.values()]
    max_fms = max(r["funding_time_ms"] for rows in fund_by_sym.values() for r in rows) if fund_by_sym else None
    assert max_fms is not None and max_fms < V2_START_TS * 1000

    fund_obj: dict[str, Any] = {
        "artifact_version": "task4-pre-v2-funding-cache-v1",
        "fetched_at_utc": now_iso(),
        "v2_start_ts": V2_START_TS, "experiment_start_ts": EXPERIMENT_START_TS, "warmup_start_ts": WARMUP_START_TS,
        "funding_by_symbol": fund_by_sym,
        "symbols_with_funding_rows_n": len(fund_by_sym),
        "symbols_targeted_n": len(symbols),
        "fetch_errors_funding_only": {s: e["funding"] for s, e in fetch_errors_summary.items() if "funding" in e},
        "symbol_coverage": fund_cov,
        "aggregate_funding_coverage_summary": {
            "symbol_coverage_ratio_over_target_symbols": len(fund_by_sym) / len(symbols),
            "min_settlement_coverage_ratio_across_symbols": min(cov_list) if cov_list else None,
            "median_settlement_coverage_ratio_across_symbols": float(statistics.median(cov_list)) if cov_list else None,
            "min_coverage_ratio_of_requested_span": min(span_list) if span_list else None,
            "median_coverage_ratio_of_requested_span": float(statistics.median(span_list)) if span_list else None,
            "symbols_below_95pct_settlement_coverage": sorted(s for s, c in fund_cov.items() if (c["settlement_coverage_ratio"] or 0.0) < 0.95),
            "symbols_with_late_first_settlement_vs_sep1": sorted(s for s, c in fund_cov.items() if c.get("late_first_settlement_flag")),
        },
        "source_urls": [FUNDING_URL],
        "requests_provenance_funding_only": [r for s in symbols for r in per_sym[s]["req_log"] if r["url"] == FUNDING_URL],
        "v2_boundary_filter_assertion": BOUNDARY_ASSERTION_FUNDING,
        "max_funding_time_ms": max_fms, "max_funding_time_s": max_fms // 1000,
        "strategy_verdict": "NO_GO", "live_permission": "NO_GO",
    }
    fund_obj["payload_sha256"] = canonical_sha256({k: v for k, v in fund_obj.items() if k != "payload_sha256"})

    write_compact_json_lf(bars_path, bars_obj)
    write_compact_json_lf(fund_path, fund_obj)
    if not args.keep_partials:
        shutil.rmtree(part_dir, ignore_errors=True)
    print("bars cache written:", bars_path, "MB:", round(bars_path.stat().st_size / 1e6, 2), "sha:", bars_obj["payload_sha256"], flush=True)
    print("funding cache written:", fund_path, "MB:", round(fund_path.stat().st_size / 1e6, 2), "sha:", fund_obj["payload_sha256"], flush=True)
    print("aggregate funding coverage:", json.dumps(fund_obj["aggregate_funding_coverage_summary"], ensure_ascii=False), flush=True)
    print("overlap crosscheck:", json.dumps(bars_obj["overlap_ohlc_crosscheck"], ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
