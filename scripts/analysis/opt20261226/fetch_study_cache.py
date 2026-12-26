#!/usr/bin/env python
"""拉取离线研究所需的 Binance 公共 15m/1h K 线与 exchangeInfo 过滤参数（只到 cutoff，不取 cutoff 后 bar）。

落盘：`reports/strategy_optimization/20261226_study_cache/cache.json`
每条记录保存 URL、抓取 UTC 时间、原始响应 SHA256、bar 数与连续性审计，便于复核。
"""
from __future__ import annotations

import datetime as dt
import glob
import hashlib
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PROXY = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or "http://127.0.0.1:12334"
os.environ.setdefault("HTTPS_PROXY", PROXY)
os.environ.setdefault("HTTP_PROXY", PROXY)

OUT_DIR = ROOT / "reports/strategy_optimization/20261226_study_cache"
CACHE_PATH = OUT_DIR / "cache.json"

W0 = 1797609600          # 2026-12-19 00:00 BJT
CUTOFF = 1798257622      # 2026-12-26 12:00:22 BJT
BTC_1H_START = 1792512000  # 覆盖最早入场前 30 天以上的 1h 历史


def http_get_json(url: str) -> tuple[object, str, str]:
    fetched_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with urllib.request.urlopen(url, timeout=30) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest(), fetched_at


def fetch_klines(symbol: str, interval: str, start_s: int, end_s: int) -> tuple[list[dict], list[dict]]:
    interval_ms = 15 * 60 * 1000 if interval == "15m" else 60 * 60 * 1000
    interval_s = interval_ms // 1000
    cur_ms = int(start_s) * 1000
    end_ms = int(end_s) * 1000
    bars: dict[int, dict] = {}
    reqs = []
    while cur_ms <= end_ms:
        url = (
            "https://fapi.binance.com/fapi/v1/klines"
            f"?symbol={symbol}&interval={interval}&startTime={cur_ms}&endTime={end_ms}&limit=1500"
        )
        rows, sha, fetched_at = http_get_json(url)
        reqs.append({"url": url, "raw_response_sha256": sha, "fetched_at_utc": fetched_at, "rows": len(rows)})
        if not rows:
            break
        for r in rows:
            open_s = int(r[0]) // 1000
            close_ms = int(r[6])
            if close_ms > int(CUTOFF) * 1000:
                continue  # 严格只用 cutoff 前已闭合 bar
            bars[open_s] = {
                "timestamp": open_s,
                "open": float(r[1]),
                "high": float(r[2]),
                "low": float(r[3]),
                "close": float(r[4]),
                "volume": float(r[5]),
                "quote_volume": float(r[7]),
            }
        last_open_ms = int(rows[-1][0])
        nxt = last_open_ms + interval_ms
        if nxt <= cur_ms:
            break
        cur_ms = nxt
        time.sleep(0.08)
    out = [bars[k] for k in sorted(bars)]
    ts = [b["timestamp"] for b in out]
    gaps = [
        {"prev_ts": a, "next_ts": b, "missing_bars": (b - a) // interval_s - 1}
        for a, b in zip(ts, ts[1:]) if b - a != interval_s
    ]
    audit = {"n_bars": len(out), "first_open_ts": ts[0] if ts else None, "last_open_ts": ts[-1] if ts else None,
             "gap_count": len(gaps), "gaps": gaps[:20], "requests": reqs}
    return out, [audit]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    syms = set()
    for arm in ("main", "legacy", "trend_capture"):
        for d in sorted(glob.glob(str(ROOT / "logs/2026-12/2026-12-*"))):
            p = os.path.join(d, "paper_trades.jsonl") if arm == "main" else os.path.join(d, "paper_ab", arm, "paper_trades.jsonl")
            if not os.path.exists(p):
                continue
            for line in open(p, encoding="utf-8"):
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                et = r.get("entry_time") or 0
                if W0 <= int(et) <= CUTOFF and r.get("symbol"):
                    syms.add(str(r["symbol"]).upper())
    symbols = sorted(syms)
    all_15m = sorted(set(symbols) | {"BTCUSDT"})
    m15: dict[str, list[dict]] = {}
    audits_15m: dict[str, dict] = {}
    for sym in all_15m:
        # 起点略提前 6h，保证入场前最近 bar 可得
        bars, aud = fetch_klines(sym, "15m", W0 - 6 * 3600, CUTOFF)
        m15[sym] = bars
        audits_15m[sym] = aud[0]
        print(f"15m {sym}: {len(bars)} bars gaps={aud[0]['gap_count']}", flush=True)
    btc_1h, aud_btc1h = fetch_klines("BTCUSDT", "1h", BTC_1H_START, CUTOFF)
    # 对 H9 需要各标的 1h bar 计算 beta
    a_1h: dict[str, list[dict]] = {}
    audits_1h: dict[str, dict] = {}
    for sym in sorted(syms):
        bars, aud = fetch_klines(sym, "1h", BTC_1H_START, CUTOFF)
        a_1h[sym] = bars
        audits_1h[sym] = aud[0]
    ex_url = "https://fapi.binance.com/fapi/v1/exchangeInfo"
    ex_json, ex_sha, ex_time = http_get_json(ex_url)
    filters_map: dict[str, dict] = {}
    wanted = set(all_15m) | {"QNTUSDT"}
    for s in ex_json.get("symbols", []):
        sym = s.get("symbol")
        if sym not in wanted:
            continue
        lot = next((f for f in s.get("filters", []) if f.get("filterType") == "LOT_SIZE"), {})
        mn = next((f for f in s.get("filters", []) if f.get("filterType") in ("MIN_NOTIONAL", "NOTIONAL")), {})
        filters_map[sym] = {
            "step_size": float(lot.get("stepSize") or 0.0),
            "min_qty": float(lot.get("minQty") or 0.0),
            "min_notional": float(mn.get("minNotional") or mn.get("notional") or 0.0),
            "filter_source": "BINANCE_PUBLIC_EXCHANGE_INFO_OBSERVED",
        }
    payload = {
        "created_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cutoff_ts": CUTOFF,
        "w0_ts": W0,
        "proxy_used": PROXY,
        "bars_15m": m15,
        "bars_1h": a_1h,
        "btc_1h": btc_1h,
        "audits": {"15m": audits_15m, "1h": audits_1h, "btc_1h": aud_btc1h[0]},
        "exchange_filters": filters_map,
        "exchange_info_provenance": {"url": ex_url, "raw_response_sha256": ex_sha, "fetched_at_utc": ex_time},
    }
    CACHE_PATH.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    file_sha = hashlib.sha256(CACHE_PATH.read_bytes()).hexdigest()
    receipt = {
        "cache_path": str(CACHE_PATH.relative_to(ROOT)).replace("\\", "/"),
        "cache_file_sha256": file_sha,
        "size_bytes": CACHE_PATH.stat().st_size,
        "n_symbols_15m": len(m15),
        "n_symbols_1h": len(a_1h),
        "exchange_filter_symbols": len(filters_map),
    }
    (OUT_DIR / "cache_receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
