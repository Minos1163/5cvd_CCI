"""一次性公共只读 Binance USD-M 1m klines / fundingRate 冻结缓存抓取脚本（CLI 运行）。

铁律边界：
- 仅公开 GET ``/fapi/v1/klines`` 与 ``/fapi/v1/fundingRate``；绝不访问账户/签名/下单端点；
- 直连 ``timeout=(5, 20)``，``MAX_RETRIES=3`` 表示初始尝试失败后的**额外重试次数**（每路由最多
  ``1 + MAX_RETRIES = 4`` 次尝试；直连 4 次仍失败回退代理 ``http://127.0.0.1:12334`` 亦最多 4 次，单请求总尝试上限 8）；
  非重试客户端错误（HTTP 4xx 除 429 外、HTTP 200 Binance 错误信封含 code/msg）立即抛出；绝不 pip install；
- 默认拒绝覆盖已冻结缓存文件（除非显式 ``--force``）；测试与离线计算只读本地冻结文件。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import sys
import time
import requests
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analysis.opt20270101.prereg_common import (  # noqa: E402
    canonical_sha256,
    sha256_file,
    write_compact_json_lf,
)

UTC = dt.timezone.utc
KLINES_ENDPOINT = "https://fapi.binance.com/fapi/v1/klines"
FUNDING_ENDPOINT = "https://fapi.binance.com/fapi/v1/fundingRate"
FALLBACK_PROXY = "http://127.0.0.1:12334"
TIMEOUT = (5, 20)
MAX_RETRIES = 3

KLINES_FILENAME = "klines_1m_w_all_fill_stress_20270101.json"
FUNDING_FILENAME = "funding_history_w_all_20270101.json"
DEFAULT_OUT_DIR_REL = "research/strategy_brainstorm_20270101/market_cache"
A_JSON_REL = "reports/analysis/weekly_20270101/attribution_20261226_20270101.json"
C_JSON_REL = "reports/analysis/weekly_20270101/counterfactual_20261226_20270101.json"
MANIFEST_REL = "logs/2026-12/2026-12-26/run_manifest-20261226T075216Z-b637ffb2.json"


def normalize_kline_row(raw: Sequence[Any]) -> dict[str, Any]:
    """Binance kline 数组 → ``{t, T, o, h, l, c, v}``（秒单位；``T = t + 59``）。

    Binance ``openTime`` 为整分钟毫秒（60000 整数倍），``closeTime = openTime + 59999``，
    对 closeTime 毫秒做整数除 1000 恰为 ``open_s + 59``（该秒最后一毫秒为 ``t+59.999``），
    不产生 ms/s 混用。非 60s 对齐或 closeTime 偏移异常时抛 ValueError。
    """
    open_ms = int(raw[0])
    close_ms = int(raw[6])
    t = open_ms // 1000
    T = close_ms // 1000
    if open_ms % 60000 != 0 or T != t + 59 or close_ms - open_ms != 59999:
        raise ValueError(f"unexpected 1m kline timestamps: open_ms={open_ms}, close_ms={close_ms}")
    bar = {
        "t": int(t),
        "T": int(T),
        "o": float(raw[1]),
        "h": float(raw[2]),
        "l": float(raw[3]),
        "c": float(raw[4]),
        "v": float(raw[5]),
    }
    for k in ("o", "h", "l", "c", "v"):
        if not math.isfinite(bar[k]):
            raise ValueError(f"non-finite kline field {k}")
    return bar


def normalize_funding_row(
    row: Mapping[str, Any], expected_symbol: str | None = None
) -> dict[str, Any]:
    fms = int(row["fundingTime"])
    fs = fms // 1000
    if fms - fs * 1000 not in range(1000):  # pragma: no cover - trivial invariant
        raise ValueError(f"bad funding ms {fms}")
    rate = float(row["fundingRate"])
    if not math.isfinite(rate):
        raise ValueError(f"non-finite funding rate: {row}")
    mp = row.get("markPrice")
    mp_val = float(mp) if mp not in (None, "") else None
    if mp_val is not None and not math.isfinite(mp_val):
        raise ValueError(f"non-finite markPrice: {row}")
    sym = str(row["symbol"])
    if expected_symbol is not None and sym != expected_symbol:
        raise ValueError(f"symbol mismatch: {sym} != {expected_symbol}")
    return {
        "symbol": sym,
        "funding_time_ms": fms,
        "funding_time_s": fs,
        "funding_rate": rate,
        "mark_price_if_present": mp_val,
    }


def _now_utc_iso() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _floor_min_s(ts: int) -> int:
    return (int(ts) // 60) * 60


def _ceil_min_s(ts: int) -> int:
    return ((int(ts) + 59) // 60) * 60


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            s = line.strip()
            if not s:
                continue
            try:
                rows.append(json.loads(s))
            except Exception:
                continue
    return rows


def collect_w_all_positions_and_provenance(root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """从本地 C-JSON 锁定 23 笔 W_all，并用 A-JSON 与本地 paper_trades.jsonl 交叉核验。"""
    a_path = root / A_JSON_REL
    c_path = root / C_JSON_REL
    a = json.loads(a_path.read_text(encoding="utf-8"))
    c = json.loads(c_path.read_text(encoding="utf-8"))
    m_path = root / MANIFEST_REL
    manifest = json.loads(m_path.read_text(encoding="utf-8")) if m_path.is_file() else {}
    resolved_cfg = manifest.get("resolved_config") or {}

    w_stat = a["section2_ledger_closure_and_overall"]["windows_stats"]["W_all"]
    rows_c = c["rows_W_all"]
    assert len(rows_c) == 23, f"expected 23 W_all rows, got {len(rows_c)}"
    assert int(w_stat["n"]) == 23 and abs(float(w_stat["net"]) - (-62.7701)) < 1e-9

    pids = {r["position_id"] for r in rows_c}
    open_map: dict[str, dict[str, Any]] = {}
    funding_keys: dict[str, set[str]] = {pid: set() for pid in pids}
    funding_non_null_n: dict[str, int] = {pid: 0 for pid in pids}
    close_ts_map: dict[str, int] = {}
    leg_net_sum: dict[str, float] = {pid: 0.0 for pid in pids}
    source_log_files: set[str] = set()

    for pattern in ("logs/2026-12/*/paper_trades.jsonl", "logs/2027-01/*/paper_trades.jsonl"):
        for lp in sorted(root.glob(pattern)):
            hit_any = False
            for r in _load_jsonl(lp):
                pid = r.get("position_id")
                if pid not in pids or r.get("ledger_id") not in (None, "main"):
                    continue
                hit_any = True
                for k in r.keys():
                    if "fund" in k.lower():
                        funding_keys[pid].add(k)
                        if r.get(k) is not None:
                            funding_non_null_n[pid] += 1
                if r.get("event") == "PAPER_OPEN":
                    if pid not in open_map or int(r.get("recorded_at") or 0) < int(open_map[pid].get("recorded_at") or 0):
                        open_map[pid] = r
                if r.get("event") == "PAPER_CLOSE":
                    ts = r.get("timestamp")
                    if ts is not None:
                        close_ts_map[pid] = int(ts)
                    if r.get("net_pnl_full") is not None:
                        leg_net_sum[pid] += float(r["net_pnl_full"])
                elif r.get("event") == "PAPER_REDUCE" and r.get("net_pnl_full") is not None:
                    leg_net_sum[pid] += float(r["net_pnl_full"])
            if hit_any:
                source_log_files.add(lp.relative_to(root).as_posix())

    positions = []
    for r in sorted(rows_c, key=lambda x: (x["entry_time"], x["position_id"])):
        pid = r["position_id"]
        op = open_map.get(pid) or {}
        qty = float(op.get("quantity") if op.get("quantity") is not None else r["quantity_initial"])
        ep = float(op.get("entry_price") if op.get("entry_price") is not None else r["entry_price"])
        sp = float(op.get("stop_pct") if op.get("stop_pct") is not None else r["stop_pct"])
        assert abs(sp - float(r["stop_pct"])) < 1e-6
        close_ts = int(close_ts_map.get(pid, r["exit_kline_ts"]))
        positions.append({
            "position_id": pid,
            "symbol": str(r["symbol"]),
            "side": str(r["side"]).upper(),
            "entry_time": int(r["entry_time"]),
            "close_ts": close_ts,
            "close_kline_ts": int(r["exit_kline_ts"]),
            "close_bar_end_ts": int(r["exit_kline_ts"]) + 900,
            "close_recorded_at": int(r["exit_recorded_at"]) if r.get("exit_recorded_at") is not None else None,
            "entry_price": ep,
            "quantity": qty,
            "stop_pct": sp,
            "initial_stop_price": float(r["initial_stop_price"]),
            "ledger_net_pnl_full_exact_from_legs": leg_net_sum[pid],
            "c_json_net_pnl_full": float(r["net_pnl_full"]),
            "ledger_funding_field_keys_found": sorted(funding_keys[pid]),
            "ledger_funding_non_null_values_n": int(funding_non_null_n[pid]),
            "ledger_funding_status_observed": (
                "UNKNOWN" if funding_non_null_n[pid] == 0 else "PRESENT_REVIEW_REQUIRED"
            ),
            "ledger_fee_bps_constant": float(op["fee_bps"]) if op.get("fee_bps") is not None else None,
            "ledger_slippage_bps_constant": (
                float(op["slippage_bps"]) if op.get("slippage_bps") is not None else None
            ),
        })

    sum_ledger_exact = sum(p["ledger_net_pnl_full_exact_from_legs"] for p in positions)
    assert round(sum_ledger_exact, 4) == -62.7701, f"ledger sum mismatch: {sum_ledger_exact}"
    prov = {
        "a_json_path": A_JSON_REL,
        "a_json_sha256": sha256_file(a_path),
        "a_w_all_n": w_stat["n"],
        "a_w_all_net": w_stat["net"],
        "a_w_all_net_exact": w_stat.get("net_exact"),
        "c_json_path": C_JSON_REL,
        "c_json_sha256": sha256_file(c_path),
        "c_rows_w_all_n": len(rows_c),
        "c_w_all_net_pnl_full_sum": sum(float(r["net_pnl_full"]) for r in rows_c),
        "ledger_legs_net_pnl_full_sum_exact": sum_ledger_exact,
        "manifest_path": MANIFEST_REL if m_path.is_file() else None,
        "manifest_sha256": sha256_file(m_path) if m_path.is_file() else None,
        "min_stop_pct": float(resolved_cfg.get("min_stop_pct") or 0.005),
        "max_stop_pct": float(resolved_cfg.get("max_stop_pct") or 0.04),
        "config_sha256": manifest.get("config_sha256"),
        "ledger_log_files_with_w_all_rows": sorted(source_log_files),
        "funding_non_null_values_total_across_23_positions": sum(
            p["ledger_funding_non_null_values_n"] for p in positions
        ),
    }
    return positions, prov


class PublicFetchError(RuntimeError):
    """受控公开 GET 失败异常（继承 RuntimeError，携带结构化状态与 Binance 错误码）。"""

    def __init__(self, message: str, *, http_status: int | None = None, error_code: Any = None,
                 error_msg: str | None = None, non_retryable_client_error: bool = False):
        super().__init__(message)
        self.http_status = http_status
        self.error_code = error_code
        self.error_msg = error_msg
        self.non_retryable_client_error = non_retryable_client_error


class PublicHttpFetcher:
    """只发公共 GET 的抓取器，记录每次请求 URL、参数、响应 sha256 与尝试历史。

    重试语义（明确区分 ``MAX_RETRIES`` 与总尝试次数）：``max_retries`` 是**初始尝试失败后的额外重试次数**
    （默认取 ``MAX_RETRIES=3``），故直连（direct）最多 ``1 + max_retries``（默认 4）次尝试；直连耗尽后
    回退代理（proxy）同样最多 ``1 + max_retries`` 次尝试，单请求总尝试上限 ``2 * (1 + max_retries)``（默认 8）。
    ``attempts`` 每次实际 ``session.get`` 调用恰好追加 1 条记录（成功或失败），不会重复记账。

    非重试语义（立即抛出 ``PublicFetchError``，绝不进重试/代理回退，绝不计 ``http_get_success_total``）：
    - HTTP 非 200 且 ``status < 500 and status != 429``（客户端参数/权限等 4xx 错误）；
    - HTTP 200 但 JSON 解析结果为 ``dict`` 且含 ``"code"`` 或 ``"msg"``（Binance 错误信封，如
      ``{"code": -1121, "msg": "Invalid symbol."}``）——此类确定性协议/参数错误立即抛出，记 ``ok=False``、
      ``error_code``/``error_msg`` 与 ``non_retryable_client_error=True``，绝不把错误 dict 当 list 返回。

    可重试失败（走有界退避 + 代理回退）：网络 ``RequestException``、HTTP 5xx / 429、HTTP 200 但
    JSON 解析 ``ValueError``（含 ``requests.exceptions.JSONDecodeError``）或返回非 list 且非错误信封的异常载荷。
    """

    def __init__(self, session: Any | None = None, sleep_fn: Callable[[float], Any] | None = None,
                 max_retries: int | None = None) -> None:
        self.requests = requests
        self.session = session if session is not None else requests.Session()
        self._sleep = sleep_fn if sleep_fn is not None else time.sleep
        mr = int(MAX_RETRIES if max_retries is None else max_retries)
        if mr < 0:
            raise ValueError(f"max_retries must be >= 0, got {mr}")
        self.max_retries = mr
        self.max_attempts_per_route = mr + 1
        self.per_request: list[dict[str, Any]] = []
        self.http_get_attempts_total = 0
        self.http_get_success_total = 0

    def get_json(self, endpoint: str, params: dict[str, Any]) -> list[Any]:
        """公开 GET 并返回 JSON list；``max_retries`` 为初始失败后的额外重试次数（直连最多 1+max_retries 次，代理同）。

        错误信封（HTTP 200 dict 含 code/msg）与非重试 4xx 立即抛 ``PublicFetchError``；其余瞬态错误按有界退避重试/回退代理。
        """
        _req = requests

        req_obj = _req.Request("GET", endpoint, params=params)
        exact_url = req_obj.prepare().url
        max_att_route = self.max_attempts_per_route
        modes = (
            [("direct", None)] * max_att_route
            + [("proxy", {"http": FALLBACK_PROXY, "https": FALLBACK_PROXY})] * max_att_route
        )
        rec: dict[str, Any] = {
            "url": exact_url,
            "endpoint": endpoint,
            "params": dict(params),
            "ok": False,
            "http_status": None,
            "response_sha256": None,
            "response_rows_n": None,
            "error_code": None,
            "error_msg": None,
            "non_retryable_client_error": False,
            "max_retries": self.max_retries,
            "max_attempts_per_route": max_att_route,
            "retry_semantics": "MAX_RETRIES/max_retries = extra retries after initial attempt per route; max attempts per route = 1 + max_retries",
            "attempts": [],
        }
        last_err_desc = "UNKNOWN_FETCH_FAILURE"
        for idx, (mode_name, proxies) in enumerate(modes):
            route_pos = idx if mode_name == "direct" else idx - max_att_route
            label = f"{mode_name}_{route_pos + 1}"
            self.http_get_attempts_total += 1
            try:
                resp = self.session.get(endpoint, params=params, timeout=TIMEOUT, proxies=proxies)
            except _req.exceptions.RequestException as exc:
                last_err_desc = f"{type(exc).__name__}: {str(exc)[:200]}"
                rec["attempts"].append({
                    "mode": label, "http_status": None, "ok": False,
                    "error_class": type(exc).__name__, "error": str(exc)[:200],
                })
            else:
                status = int(resp.status_code)
                if status == 200:
                    raw = resp.content
                    rec["http_status"] = status
                    rec["response_sha256"] = hashlib.sha256(raw).hexdigest()
                    try:
                        data = resp.json()
                    except ValueError as exc:
                        # 含 requests.exceptions.JSONDecodeError（ValueError 子类）
                        last_err_desc = f"JSON_DECODE_VALUE_ERROR: {str(exc)[:160]}"
                        rec["attempts"].append({
                            "mode": label, "http_status": status, "ok": False,
                            "error_class": type(exc).__name__, "error": str(exc)[:200],
                        })
                    else:
                        if isinstance(data, list):
                            rec["ok"] = True
                            rec["response_rows_n"] = len(data)
                            rec["attempts"].append({"mode": label, "http_status": status, "ok": True})
                            self.per_request.append(rec)
                            self.http_get_success_total += 1
                            return data
                        if isinstance(data, dict) and ("code" in data or "msg" in data):
                            # Binance 错误信封：确定性参数/协议错误 -> 非重试，立即受控抛出
                            ecode = data.get("code")
                            emsg = str(data.get("msg", ""))[:300]
                            rec["ok"] = False
                            rec["error_code"] = ecode
                            rec["error_msg"] = emsg
                            rec["non_retryable_client_error"] = True
                            rec["error"] = f"BINANCE_ERROR_ENVELOPE_NON_RETRYABLE: code={ecode} msg={emsg}"
                            rec["attempts"].append({
                                "mode": label, "http_status": status, "ok": False,
                                "error_class": "BinanceErrorEnvelope", "error": rec["error"][:240],
                                "error_code": ecode,
                            })
                            self.per_request.append(rec)
                            raise PublicFetchError(
                                f"Binance public GET error envelope ({ecode}): {emsg} [{exact_url}]",
                                http_status=status, error_code=ecode, error_msg=emsg,
                                non_retryable_client_error=True,
                            )
                        last_err_desc = f"NON_LIST_JSON_PAYLOAD_TYPE_{type(data).__name__}"
                        rec["attempts"].append({
                            "mode": label, "http_status": status, "ok": False,
                            "error_class": "NonListJsonPayload", "error": last_err_desc,
                        })
                else:
                    # 非 200 HTTP：记录恰好 1 条失败 attempt
                    body_snip = (getattr(resp, "text", "") or "")[:200]
                    rec["http_status"] = status
                    rec["attempts"].append({
                        "mode": label, "http_status": status, "ok": False,
                        "error": f"HTTP_{status}: {body_snip}"[:220],
                    })
                    if status < 500 and status != 429:
                        ecode = None
                        emsg = body_snip
                        try:
                            jd = resp.json()
                            if isinstance(jd, dict):
                                ecode = jd.get("code")
                                emsg = str(jd.get("msg", body_snip))[:300]
                        except ValueError as exc:
                            rec["error_json_parse_error"] = type(exc).__name__
                        rec["ok"] = False
                        rec["error_code"] = ecode
                        rec["error_msg"] = emsg
                        rec["non_retryable_client_error"] = True
                        rec["error"] = f"HTTP_{status}_NON_RETRYABLE"
                        self.per_request.append(rec)
                        raise PublicFetchError(
                            f"HTTP {status} non-retryable for {exact_url}: {body_snip}",
                            http_status=status, error_code=ecode, error_msg=emsg,
                            non_retryable_client_error=True,
                        )
                    last_err_desc = f"HTTP_{status}"

            if idx < len(modes) - 1:
                self._sleep(min(4.0, 0.8 * (idx + 1)))

        rec["ok"] = False
        rec["error"] = f"FETCH_EXHAUSTED_RETRIES: {last_err_desc}"
        rec["error_msg"] = last_err_desc[:300]
        self.per_request.append(rec)
        raise PublicFetchError(
            f"failed public GET {exact_url} after bounded retries ({self.http_get_attempts_total} cumulative attempts): {rec['error']}",
            http_status=rec["http_status"], error_code=rec["error_code"], error_msg=rec["error_msg"],
            non_retryable_client_error=False,
        )


def _fetch_klines_span(
    http: PublicHttpFetcher, symbol: str, start_s: int, end_s: int, now_ms: int
) -> dict[int, dict[str, Any]]:
    by_t: dict[int, dict[str, Any]] = {}
    end_ms = min(int(end_s) * 1000 - 1, now_ms - 1)
    cur_ms = int(start_s) * 1000
    pages = 0
    while cur_ms <= end_ms:
        pages += 1
        if pages > 50:
            raise RuntimeError(f"pagination guard tripped for {symbol}")
        params = {
            "symbol": symbol,
            "interval": "1m",
            "startTime": cur_ms,
            "endTime": end_ms,
            "limit": 1500,
        }
        data = http.get_json(KLINES_ENDPOINT, params)
        if not data:
            break
        # 每页先按 open_time 升序排序，游标按页内 max_open_time 推进（避免乱序页游标倒退）
        sorted_rows = sorted(data, key=lambda r: int(r[0]))
        max_open_time_ms = int(sorted_rows[-1][0])
        for row in sorted_rows:
            b = normalize_kline_row(row)
            if start_s <= b["t"] and b["t"] * 1000 <= end_ms and int(row[6]) < now_ms:
                prev = by_t.get(b["t"])
                if prev is not None and any(prev[k] != b[k] for k in ("T", "o", "h", "l", "c", "v")):
                    raise ValueError(
                        f"conflicting 1m kline OHLCV for {symbol} open_time={b['t']} "
                        f"(existing={prev}, new={b})"
                    )
                by_t[b["t"]] = b  # 完全相同才允许幂等去重覆盖
        if len(data) < 1500:
            break
        next_cur_ms = max_open_time_ms + 60000
        if next_cur_ms <= cur_ms:
            raise ValueError(
                f"pagination cursor did not advance for {symbol}: cur_ms={cur_ms}, next_cur_ms={next_cur_ms}"
            )
        cur_ms = next_cur_ms
    return dict(sorted(by_t.items()))


def _fetch_funding_span(
    http: PublicHttpFetcher, symbol: str, start_s: int, end_s: int, now_ms: int
) -> dict[int, dict[str, Any]]:
    by_ms: dict[int, dict[str, Any]] = {}
    end_ms = min(int(end_s) * 1000, now_ms - 1)
    cur_ms = int(start_s) * 1000
    pages = 0
    while cur_ms <= end_ms:
        pages += 1
        if pages > 20:
            raise RuntimeError(f"funding pagination guard tripped for {symbol}")
        params = {
            "symbol": symbol,
            "startTime": cur_ms,
            "endTime": end_ms,
            "limit": 1000,
        }
        data = http.get_json(FUNDING_ENDPOINT, params)
        if not data:
            break
        sorted_fdata = sorted(data, key=lambda r: int(r["fundingTime"]))
        max_ft = int(sorted_fdata[-1]["fundingTime"])
        for row in sorted_fdata:
            fr = normalize_funding_row(row, expected_symbol=symbol)
            if fr["funding_time_ms"] <= end_ms:
                by_ms[fr["funding_time_ms"]] = fr
        if len(data) < 1000:
            break
        next_cur_ms = max_ft + 1
        if next_cur_ms <= cur_ms:
            raise ValueError(f"funding pagination cursor did not advance for {symbol}")
        cur_ms = next_cur_ms
    return dict(sorted(by_ms.items()))


def fetch_public_caches(root: Path | str = ROOT, out_dir: Path | str | None = None, *, force: bool = False) -> dict[str, Any]:
    root = Path(root).resolve()
    out_dir = Path(out_dir).resolve() if out_dir is not None else root / DEFAULT_OUT_DIR_REL
    k_path = out_dir / KLINES_FILENAME
    f_path = out_dir / FUNDING_FILENAME
    if (k_path.exists() or f_path.exists()) and not force:
        raise FileExistsError(
            f"Frozen cache already exists (use --force only deliberately): {k_path} / {f_path}"
        )

    positions, base_prov = collect_w_all_positions_and_provenance(root)
    min_stop_pct = base_prov["min_stop_pct"]
    max_stop_pct = base_prov["max_stop_pct"]
    now_ms = int(time.time() * 1000)
    now_s = now_ms // 1000

    symbols = sorted({p["symbol"] for p in positions})
    min_entry_time = min(p["entry_time"] for p in positions)
    max_close_ts = max(p["close_ts"] for p in positions)

    # 每个仓位的规范请求窗口 + 32 根 15m 后续上下文；按 symbol 合并连续区间（减少请求、消除缝隙）
    per_position_windows = {}
    sym_start: dict[str, int] = {}
    sym_end: dict[str, int] = {}
    for p in positions:
        req_start = _floor_min_s(p["entry_time"]) - 30 * 60
        close_leg_end = _ceil_min_s(max(p["close_ts"], p["close_bar_end_ts"])) + 2 * 3600
        h4_leg_end = _ceil_min_s(p["entry_time"] + 32 * 900) + 3600
        req_end = min(max(close_leg_end, h4_leg_end), _floor_min_s(now_s) - 120)
        per_position_windows[p["position_id"]] = {
            "symbol": p["symbol"],
            "entry_floor_min_minus_30m_s": _floor_min_s(p["entry_time"]) - 30 * 60,
            "close_plus_2h_s": close_leg_end,
            "h4_32bar_followup_context_end_s": h4_leg_end,
            "merged_symbol_fetch_start_s": req_start,
            "merged_symbol_fetch_end_s": req_end,
        }
        sym = p["symbol"]
        sym_start[sym] = min(sym_start.get(sym, req_start), req_start)
        sym_end[sym] = max(sym_end.get(sym, req_end), req_end)

    http = PublicHttpFetcher()
    bars_by_symbol: dict[str, list[dict[str, Any]]] = {}
    coverage_by_symbol = {}
    for sym in symbols:
        bmap = _fetch_klines_span(http, sym, sym_start[sym], sym_end[sym], now_ms)
        bars = [bmap[t] for t in sorted(bmap)]
        bars_by_symbol[sym] = bars
        ts_list = [b["t"] for b in bars]
        gaps = [
            {"after_t": a, "before_t": b, "missing_minutes": (b - a) // 60 - 1}
            for a, b in zip(ts_list, ts_list[1:]) if b - a != 60
        ]
        coverage_by_symbol[sym] = {
            "min_open_ts": ts_list[0] if ts_list else None,
            "max_open_ts": ts_list[-1] if ts_list else None,
            "unit": "unix_seconds_open_time",
            "bar_count": len(bars),
            "expected_contiguous_bar_count": (
                (ts_list[-1] - ts_list[0]) // 60 + 1 if ts_list else 0
            ),
            "gap_count": len(gaps),
            "gaps_sample": gaps[:10],
        }

    all_ts = [b["t"] for bars in bars_by_symbol.values() for b in bars]
    klines_payload_sha = canonical_sha256(bars_by_symbol)
    klines_cache = {
        "cache_version": "task3-public-binance-1m-v1",
        "fetched_at_utc": _now_utc_iso(),
        "source_endpoint": KLINES_ENDPOINT,
        "endpoint_scope": "Binance USD-M public read-only GET /fapi/v1/klines (no auth, no account, no order, no mutation)",
        "interval": "1m",
        "symbols": symbols,
        "unit": "seconds: t=open_time_s, T=last_second_of_bar_s=t+59 (Binance closeTime_ms=t*1000+59999 floor-div 1000); o/h/l/c/v floats",
        "params": {
            "interval": "1m",
            "limit": 1500,
            "per_symbol_window_s": {
                s: {"start_s": sym_start[s], "end_s": sym_end[s]} for s in symbols
            },
            "per_position_windows": per_position_windows,
            "span_rule": "per-symbol continuous union covering each position's [floor_min(entry_time)-1800, max(ceil_min(close)+7200, ceil_min(entry+32*900)+3600)]",
        },
        "source_urls": [r["url"] for r in http.per_request if r["endpoint"] == KLINES_ENDPOINT],
        "per_request": [r for r in http.per_request if r["endpoint"] == KLINES_ENDPOINT],
        "per_request_response_sha256": [
            r["response_sha256"] for r in http.per_request if r["endpoint"] == KLINES_ENDPOINT
        ],
        "bars_by_symbol": bars_by_symbol,
        "bar_row_count": sum(len(v) for v in bars_by_symbol.values()),
        "coverage": {
            "unit": "unix_seconds",
            "min_open_ts": min(all_ts) if all_ts else None,
            "max_open_ts": max(all_ts) if all_ts else None,
            "by_symbol": coverage_by_symbol,
        },
        "positions": positions,
        "baseline_crosscheck_provenance": base_prov,
        "payload_sha256": klines_payload_sha,
        "payload_sha256_scope": "canonical sha256 of bars_by_symbol (json sort_keys, separators=(',',':'), ensure_ascii=False, allow_nan=False)",
    }
    write_compact_json_lf(k_path, klines_cache)

    # funding 请求单独计数（上面 per_request 已含 klines，下面记录 funding 增量）
    k_req_n = len(http.per_request)
    k_attempts_after_k = http.http_get_attempts_total
    funding_by_symbol: dict[str, list[dict[str, Any]]] = {}
    f_start = min_entry_time - 86400
    f_end = max_close_ts + 86400
    for sym in symbols:
        fmap = _fetch_funding_span(http, sym, f_start, f_end, now_ms)
        funding_by_symbol[sym] = [fmap[k] for k in sorted(fmap)]
    f_per_request = http.per_request[k_req_n:]
    f_all_rows = [r for rows in funding_by_symbol.values() for r in rows]
    funding_payload_sha = canonical_sha256(funding_by_symbol)
    funding_cache = {
        "cache_version": "task3-public-binance-funding-v1",
        "fetched_at_utc": _now_utc_iso(),
        "source_endpoint": FUNDING_ENDPOINT,
        "endpoint_scope": "Binance USD-M public read-only GET /fapi/v1/fundingRate (no auth, no account, no order, no mutation)",
        "symbols": symbols,
        "unit": "funding_time_ms exact Binance fundingTime in ms; funding_time_s = funding_time_ms // 1000 (settlement boundary rule uses funding_time_s)",
        "params": {
            "limit": 1000,
            "window_rule": "[min_entry_time - 86400, max_close_ts + 86400] where close_ts = PAPER_CLOSE timestamp",
            "min_entry_time_s": min_entry_time,
            "max_close_ts_s": max_close_ts,
            "startTime_ms": f_start * 1000,
            "endTime_ms": f_end * 1000,
        },
        "source_urls": [r["url"] for r in f_per_request],
        "per_request": f_per_request,
        "per_request_response_sha256": [r["response_sha256"] for r in f_per_request],
        "funding_by_symbol": funding_by_symbol,
        "funding_row_count": sum(len(v) for v in funding_by_symbol.values()),
        "funding_row_count_by_symbol": {s: len(v) for s, v in funding_by_symbol.items()},
        "coverage": {
            "unit": "unix_seconds",
            "min_funding_time_s": min(r["funding_time_s"] for r in f_all_rows) if f_all_rows else None,
            "max_funding_time_s": max(r["funding_time_s"] for r in f_all_rows) if f_all_rows else None,
        },
        "note_on_klines_requests_in_funding_fetcher_session": {
            "klines_request_count": k_req_n,
            "klines_http_attempts": k_attempts_after_k,
        },
        "payload_sha256": funding_payload_sha,
        "payload_sha256_scope": "canonical sha256 of funding_by_symbol",
    }
    # funding cache 记录整个会话总 GET 统计 + 本文件 funding 请求数
    funding_cache["network_get_stats_for_whole_cache_job"] = {
        "klines_success_requests": len(klines_cache["per_request"]),
        "funding_success_requests": len(f_per_request),
        "total_success_requests": http.http_get_success_total,
        "total_http_attempts_including_retries": http.http_get_attempts_total,
    }
    klines_cache["network_get_stats_for_whole_cache_job"] = funding_cache["network_get_stats_for_whole_cache_job"]
    write_compact_json_lf(k_path, klines_cache)
    write_compact_json_lf(f_path, funding_cache)

    return {
        "klines_path": k_path.relative_to(root).as_posix() if k_path.is_relative_to(root) else str(k_path),
        "funding_path": f_path.relative_to(root).as_posix() if f_path.is_relative_to(root) else str(f_path),
        "klines_file_sha256": sha256_file(k_path),
        "funding_file_sha256": sha256_file(f_path),
        "klines_payload_sha256": klines_payload_sha,
        "funding_payload_sha256": funding_payload_sha,
        "bar_row_count": klines_cache["bar_row_count"],
        "funding_row_count": funding_cache["funding_row_count"],
        "symbols": symbols,
        "fetched_at_utc_klines": klines_cache["fetched_at_utc"],
        "fetched_at_utc_funding": funding_cache["fetched_at_utc"],
        "network_get_stats": funding_cache["network_get_stats_for_whole_cache_job"],
        "min_stop_pct": min_stop_pct,
        "max_stop_pct": max_stop_pct,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Freeze public Binance 1m klines and fundingRate into local cache")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--force", action="store_true", help="explicitly overwrite existing frozen cache")
    parser.add_argument("--verify-only", action="store_true", help="no network: only recompute payload hashes")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    out_dir = Path(args.out_dir).resolve() if args.out_dir else root / DEFAULT_OUT_DIR_REL
    if args.verify_only:
        kc = json.loads((out_dir / KLINES_FILENAME).read_text(encoding="utf-8"))
        fc = json.loads((out_dir / FUNDING_FILENAME).read_text(encoding="utf-8"))
        ok_k = canonical_sha256(kc["bars_by_symbol"]) == kc["payload_sha256"]
        ok_f = canonical_sha256(fc["funding_by_symbol"]) == fc["payload_sha256"]
        print(json.dumps({"klines_hash_ok": ok_k, "funding_hash_ok": ok_f}, ensure_ascii=False))
        return 0 if (ok_k and ok_f) else 1
    summary = fetch_public_caches(root, out_dir, force=args.force)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
