#!/usr/bin/env python
"""AI300 周度反事实路径探针（2026-12-26 00:00 BJT 至固定 CUTOFF 2027-01-01 15:15 BJT）。

离线只读复算，绝不调用 QuantDinger / 交易所，绝不修改生产代码、配置、日志或历史报告。
确定性设计：
- 所有窗口边界、CUTOFF、预注册 v2 时间戳均为写死常量（由 BJT/UTC 时间构造，附 epoch 与字符串）；
- 账本事件只使用 recorded_at <= CUTOFF_TS 的行；K 线路径只使用 kline.timestamp < CUTOFF_TS 的 bar；
  因此即使 VPS 继续同步写入 CUTOFF 之后的新日志，重跑本脚本产物仍逐字节一致；
- bootstrap / permutation / 安慰剂 seed=42，N_BOOT=4000（与 weekly_20261226 一致）。

口径：
- PnL 只认 net_pnl_full（PAPER_CLOSE + PAPER_REDUCE 全腿按 (ledger_id, position_id) 聚合）；
  成本 = entry_cost + fee + slippage；margin_pnl 禁用；资金费 NOT_RECORDED_V1（净额不含资金费）。
- K 线时间锚点用 kline.timestamp（15m bar 开盘时间），不用 decisions.timestamp（处理时刻晚约 910s）。
- 出场后路径 4h/8h/24h：bars 取 exit_kline_ts < ts <= exit_kline_ts + h*3600；仅当窗口末端 <= 该标的可用
  最后 kline_ts 且 bar 数达到 h*4（900s 连续）时计入完整覆盖均值/中位数，截断样本另报样本量与参考均值。
"""
from __future__ import annotations

import bisect
import collections
import datetime as dt
import glob
import json
import math
import os
import re
import statistics as st
import sys
from typing import Any, Mapping, Sequence

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
_SCRIPT_DIR = os.path.join(ROOT, "scripts", "analysis")
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import weekly_counterfactual_20261226 as wcf  # noqa: E402
from scripts.analysis.opt20261226.exit_sim import (  # noqa: E402
    EXIT_PROFILES, FILL_ASSUMPTIONS, simulate_exit,
)
from scripts.analysis.opt20261226.ab_pairing import pair_positions  # noqa: E402

UTC = dt.timezone.utc
BJT = dt.timezone(dt.timedelta(hours=8))
SEED = 42
N_BOOT = 4000

# ---------------------------------------------------------------------------
# 写死时间常量（禁止运行时墙钟）
# ---------------------------------------------------------------------------


def _mk_ts(y: int, m: int, d: int, hh: int = 0, mm: int = 0, ss: int = 0, tz=BJT) -> int:
    return int(dt.datetime(y, m, d, hh, mm, ss, tzinfo=tz).timestamp())


W_ALL_LO = _mk_ts(2026, 12, 26, 0, 0, 0, BJT)                 # 1798214400
PREV_REPORT_CUTOFF = _mk_ts(2026, 12, 26, 12, 0, 22, BJT)       # 1798257622
CUTOFF_TS = _mk_ts(2027, 1, 1, 15, 15, 0, BJT)                  # 1798787700
LOCKED_AT_TS = _mk_ts(2026, 12, 26, 6, 49, 10, UTC)             # 1798267750
V2_RESTART_PROCESS_START_TS = _mk_ts(2026, 12, 26, 7, 52, 16, UTC)  # 1798271536
_max_start_rule = max(LOCKED_AT_TS, V2_RESTART_PROCESS_START_TS)
V2_START_TS = ((int(_max_start_rule) + 899) // 900) * 900       # 1798272000 (16:00 BJT)
V2_END_TS = V2_START_TS + 14 * 86400                            # 1799481600
V2_READOUT_TS = V2_END_TS + 48 * 3600                           # 1799654400
# 分析开始前已核实的 CUTOFF 时刻快照参照值（仅作交叉核对常数，不随 CUTOFF 后日志增长而漂移）
VERIFIED_CUTOFF_SNAPSHOT_REFERENCE = {
    "main": {
        "source_file": "logs/2027-01/2027-01-01/paper_equity.json",
        "equity": 9529.424693188472, "realized_pnl": -470.5753068115289,
        "unrealized_pnl": 0.0, "open_positions": 0, "equity_peak": 10171.83932146167,
        "max_drawdown": 0.06637993112977571, "snapshot_timestamp": 1798787715,
        "latest_kline_timestamp": 1798786800, "initial_equity": 10000.0,
    },
    "ab_legacy": {
        "source_file": "logs/2027-01/2027-01-01/paper_ab/legacy/paper_equity.json",
        "equity": 9509.846497996496, "realized_pnl": -490.1535020035047,
        "unrealized_pnl": 0.0, "open_positions": 0,
        "prev_day_snapshot_realized_pnl": -489.48973835631074,
        "prev_day_snapshot_updated_at": 1798760716, "initial_equity": 10000.0,
    },
    "ab_trend_capture": {
        "source_file": "logs/2027-01/2027-01-01/paper_ab/trend_capture/paper_equity.json",
        "equity": 9109.806104749016, "realized_pnl": -890.1938952509843,
        "unrealized_pnl": 0.0, "open_positions": 0, "initial_equity": 10000.0,
    },
    "scout_micro": {
        "source_file": "logs/2027-01/2027-01-01/scout_micro/paper_equity.json",
        "equity": 9979.278422317191, "realized_pnl": -20.721577682808924,
        "unrealized_pnl": 0.0, "open_positions": 0, "initial_equity": 10000.0,
    },
}

# 代码行号定位（2027-01-01 本地 HEAD 9814ae6 已逐行核对；脚本内仍动态复核）
CODE_LOCATIONS_EXPECTED = {
    "scripts/run_live_dry_run.py:230": "MAIN_LEDGER_EXIT_MODE_GUARD = LOCKED_TO_CONFIG",
    "scripts/run_live_dry_run.py:443": "update_pool_external_positions 调用",
    "scripts/run_live_dry_run.py:489-495": "R-00 主账本 exit_mode 热偏离自动恢复",
    "scripts/run_live_dry_run.py:1157-1176": "paper_exit_config 主账本恒取 config.paper_exit_mode 且 enforce_ledger_exit_mode=True",
    "scripts/run_live_dry_run.py:1214-1304": "update_pool_external_positions（R-05 position-only 池外追赶）",
    "scripts/run_live_dry_run.py:1330-1338": "effective_paper_exit_mode 恒返回 config.paper_exit_mode",
    "scripts/run_live_dry_run.py:1466-1502": "maybe_update_paper_ab_auto_switch 仅写 shadow_only 建议（main_ledger_applied=False）",
    "scripts/run_live_dry_run.py:3145-3166": "_post_initial_stop_cooldown_active（4h 单次真初始止损冷却）",
    "scripts/run_live_dry_run.py:3169-3191": "_rolling_initial_stop_cooldown_active（48h>=2 次真初始止损冷却 24h）",
    "scripts/run_live_dry_run.py:3194-3211": "_portfolio_consecutive_stop_circuit_active（2h 连续 2 真止损熔断）",
    "src/observability/paper_trading.py:51-69": "is_true_initial_stop_close（stop_class_v2 > stop_provenance > reason 回退）",
    "src/observability/paper_trading.py:142": "enforce_ledger_exit_mode 默认 False，但 paper_exit_config 显式传 True",
    "src/observability/paper_trading.py:145": "provenance_v2_enabled 默认 True",
    "src/observability/paper_trading.py:479-481": "provenance_v2_enabled 时按 provenance==INITIAL 区分 INITIAL/BREAKEVEN_STOP_HIT",
    "src/observability/paper_trading.py:606-622": "_provenance_extra_fields 写 stop_class_v2 / stop_provenance / stop_history",
    "src/observability/paper_trading.py:627-648": "_position_exit_config enforce_ledger_exit_mode 时强制账本 mode",
    "src/observability/paper_trading.py:995": "realized_pnl 从 state_dir/paper_equity.json 恢复（非进程会话清零）",
    "src/observability/paper_trading.py:822-845": "recent_closed_trades（仅 PAPER_CLOSE，按 row.timestamp 过滤）",
    "src/observability/paper_trading.py:1009-1010": "_read_trade_events 读 state_dir/paper_trades.jsonl（跨日持久）",
    "src/observability/cost_caliber.py:30": "FUNDING_RATE_VERSION = NOT_RECORDED_V1（资金费未记录）",
    "scripts/analysis/cost_headroom.py:114-230": "classify_cost_headroom 有符号 v2 规则（rule_version=cost-sign-rule-v2-20261226）",
}


def f(x, nd=4):
    return None if x is None else round(float(x), nd)


def bjt_str(ts, fmt="%Y-%m-%d %H:%M:%S"):
    return dt.datetime.fromtimestamp(int(ts), BJT).strftime(fmt) if ts is not None else None


def utc_str(ts, fmt="%Y-%m-%d %H:%M:%S"):
    return dt.datetime.fromtimestamp(int(ts), UTC).strftime(fmt) if ts is not None else None


def ts_dict(ts):
    if ts is None:
        return None
    return {"ts": int(ts), "bjt": bjt_str(ts), "utc": utc_str(ts)}


WIN_SPECS = collections.OrderedDict([
    ("W_all", {
        "lo": W_ALL_LO, "hi": CUTOFF_TS,
        "label_bjt": f"[{bjt_str(W_ALL_LO)}, {bjt_str(CUTOFF_TS)}) BJT",
        "cut": "entry_time（K 线开盘时间戳）∈ [lo, hi)",
        "interpretation_tag": "CROSS_V2_START_DESCRIPTIVE_RECONCILIATION_ONLY",
        "interpretation_note": "跨 v2 起点切分点（12-26 16:00 BJT），含预注册前重叠与 v2 未到期中段；仅作账本事实对账与描述性归因，非确认性 OOS 读数",
    }),
    ("W_new", {
        "lo": PREV_REPORT_CUTOFF, "hi": CUTOFF_TS,
        "label_bjt": f"[{bjt_str(PREV_REPORT_CUTOFF)}, {bjt_str(CUTOFF_TS)}) BJT",
        "cut": "entry_time ∈ [lo, hi)（扣除上期报告 cutoff 12-26 12:00:22 BJT 重叠段）",
        "interpretation_tag": "CROSS_V2_START_DESCRIPTIVE_RECONCILIATION_ONLY",
        "interpretation_note": "跨 v2 起点切分点（起点 12:00:22 早于 v2_start 16:00:00），含预注册前段；非确认性 OOS 读数",
    }),
    ("OVERLAP_1226_PREV_CUTOFF", {
        "lo": W_ALL_LO, "hi": PREV_REPORT_CUTOFF,
        "label_bjt": f"[{bjt_str(W_ALL_LO)}, {bjt_str(PREV_REPORT_CUTOFF)}) BJT",
        "cut": "entry_time ∈ [lo, hi)（W_all 中被上期 W_full 覆盖的重叠段）",
        "interpretation_tag": "HISTORICAL_OVERLAP_DESCRIPTIVE",
        "interpretation_note": "上期 W_full 覆盖的 12-26 00:00:00→12:00:22 BJT 开仓重叠段，描述性对账",
    }),
    ("PRE_V2_OVERLAP", {
        "lo": W_ALL_LO, "hi": V2_START_TS,
        "label_bjt": f"[{bjt_str(W_ALL_LO)}, {bjt_str(V2_START_TS)}) BJT",
        "cut": "entry_time ∈ [lo, v2_start_ts)",
        "interpretation_tag": "PRE_V2_DESCRIPTIVE_BASELINE_NON_OOS",
        "interpretation_note": "预注册锁定前/启动前已可观测段（描述性基线，非确认性 OOS）",
    }),
    ("V2_OOS_INTERIM", {
        "lo": V2_START_TS, "hi": CUTOFF_TS,
        "label_bjt": f"[{bjt_str(V2_START_TS)}, {bjt_str(CUTOFF_TS)}) BJT",
        "cut": "entry_time ∈ [v2_start_ts, CUTOFF)",
        "interpretation_tag": "INTERIM_MONITOR_NON_CONFIRMATORY",
        "interpretation_note": "正式 v2 OOS 窗口内未到期中段（INTERIM_MONITOR_NON_CONFIRMATORY）：只作描述性 liveness/readiness 监控；禁止据此宣布 GO/PASS/FALSIFIED，禁止确认性 H1/H4/H5 Holm p_adj 结论",
    }),
])


def in_win(ts, spec):
    return ts is not None and spec["lo"] <= ts < spec["hi"]


def load_jsonl_safe(path):
    return wcf.load_jsonl(path)


def list_date_dirs(root, start_day="2026-11-01", end_day="2027-01-01"):
    out = []
    for ym in ("2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "2027-01"):
        for p in sorted(glob.glob(os.path.join(root, "logs", ym, "*"))):
            base = os.path.basename(p)
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", base) and start_day <= base <= end_day and os.path.isdir(p):
                out.append((base, p))
    return out


def load_main_trades_filtered(root=ROOT, cutoff_ts=CUTOFF_TS):
    """读取当前主账本时代全部日分区文件；只保留 ledger_id=='main' 或当前时代无 ledger_id 的行，
    且 recorded_at <= cutoff_ts。排除 2026-10B 备份目录与非日期目录。"""
    raw = []
    bad_total = 0
    files = []
    for day, ddir in list_date_dirs(root, start_day="2026-11-01"):
        p = os.path.join(ddir, "paper_trades.jsonl")
        if not os.path.exists(p):
            continue
        rows, bad = load_jsonl_safe(p)
        for r in rows:
            lid = r.get("ledger_id")
            if lid not in (None, "main"):
                continue
            rec = r.get("recorded_at")
            if rec is None or int(rec) > cutoff_ts:
                continue
            raw.append(r)
        bad_total += bad
        files.append(os.path.relpath(p, root).replace("\\", "/"))
    ded, dups = wcf.dedupe(raw)
    # 按 recorded_at 升序固定（build_positions 内部还会再排序）
    return ded, {
        "files_count": len(files),
        "raw_rows_selected": len(raw),
        "unique_rows": len(ded),
        "duplicate_rows_removed": dups,
        "bad_json_lines": bad_total,
        "ledger_id_counter_unique": dict(collections.Counter(str(r.get("ledger_id")) for r in ded)),
        "min_recorded_at_bjt": bjt_str(min(r["recorded_at"] for r in ded if r.get("recorded_at"))) if ded else None,
        "max_recorded_at_bjt": bjt_str(max(r["recorded_at"] for r in ded if r.get("recorded_at"))) if ded else None,
        "max_recorded_at_epoch": max((int(r["recorded_at"]) for r in ded if r.get("recorded_at")), default=None),
        "file_date_partition_rule": "按 recorded_at 的 UTC 日期分目录（UTC 00:00 切日，非 BJT 00:00）；跨日去重键=(ledger_id, position_id, event, recorded_at, fraction, reason)",
        "cutoff_filter": "仅纳入 recorded_at <= CUTOFF_TS(1798787700) 的事件行；CUTOFF 后新追加行对结果零影响",
    }


def load_ledger_trades_filtered(root, subpath_parts, cutoff_ts=CUTOFF_TS, start_day="2026-11-01"):
    """subpath_parts 如 ('paper_ab','legacy') 或 ('scout_micro',) 或 ()（空=主账本）。"""
    raw = []
    bad_total = 0
    for day, ddir in list_date_dirs(root, start_day=start_day):
        p = os.path.join(ddir, *subpath_parts, "paper_trades.jsonl")
        if not os.path.exists(p):
            continue
        rows, bad = load_jsonl_safe(p)
        for r in rows:
            rec = r.get("recorded_at")
            if rec is None or int(rec) > cutoff_ts:
                continue
            raw.append(r)
        bad_total += bad
    ded, dups = wcf.dedupe(raw)
    return ded, {"raw_rows": len(raw), "unique_rows": len(ded), "dups_removed": dups, "bad_lines": bad_total}


def build_open_row_map(trades):
    out = {}
    for t in sorted(trades, key=lambda r: (r.get("recorded_at") or 0)):
        if t.get("event") == "PAPER_OPEN" and t.get("position_id"):
            out[t["position_id"]] = t
    return out


def build_close_row_map(trades):
    out = {}
    for t in sorted(trades, key=lambda r: (r.get("recorded_at") or 0)):
        if t.get("event") == "PAPER_CLOSE" and t.get("position_id"):
            out[t["position_id"]] = t  # 多次 CLOSE 取最后一条；主账本已核实每仓最多一条 CLOSE
    return out


def build_close_counts(trades):
    c = collections.Counter(r.get("position_id") for r in trades if r.get("event") == "PAPER_CLOSE")
    return dict(c)


def load_ohlc_series(root=ROOT, start_day="2026-12-24", cutoff_ts=CUTOFF_TS):
    """decisions.jsonl 的 15m kline OHLC，按 kline.timestamp < cutoff_ts 截断，按 (symbol, ts) 去重。"""
    bars_by_sym: dict[str, dict[int, dict]] = collections.defaultdict(dict)
    dup_rows = 0
    mismatch_close_dups = 0
    files = 0; asof_snapshot_ts = VERIFIED_CUTOFF_SNAPSHOT_REFERENCE["main"]["snapshot_timestamp"]
    for ym in ("2026-12", "2027-01"):
        for p in sorted(glob.glob(os.path.join(root, "logs", ym, "*", "decisions.jsonl"))):
            day = os.path.basename(os.path.dirname(p))
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or day < start_day or day > dt.datetime.fromtimestamp(cutoff_ts, UTC).strftime("%Y-%m-%d"):
                continue
            files += 1
            with open(p, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue
                    kl = r.get("kline") or {}
                    kt = kl.get("timestamp")
                    sym = r.get("symbol")
                    if not sym or not kt or kt >= cutoff_ts or (r.get("timestamp") or 0) > asof_snapshot_ts:
                        continue
                    if kl.get("close") is None:
                        continue
                    rec = {
                        "timestamp": int(kt),
                        "open": float(kl.get("open") if kl.get("open") is not None else kl["close"]),
                        "high": float(kl.get("high") if kl.get("high") is not None else kl["close"]),
                        "low": float(kl.get("low") if kl.get("low") is not None else kl["close"]),
                        "close": float(kl["close"]),
                    }
                    if int(kt) in bars_by_sym[sym]:
                        dup_rows += 1
                        if abs(bars_by_sym[sym][int(kt)]["close"] - rec["close"]) > 1e-12:
                            mismatch_close_dups += 1
                    bars_by_sym[sym][int(kt)] = rec
    series = {}
    for sym, mp in bars_by_sym.items():
        tss = sorted(mp)
        bs = [mp[t] for t in tss]
        series[sym] = {
            "ts": tss,
            "bars": bs,
            "close": [b["close"] for b in bs],
            "map": mp,
            "last_ts": tss[-1] if tss else None,
        }
    meta = {
        "decisions_files_scanned": files,
        "start_day_dir": start_day,
        "cutoff_kline_ts_exclusive": cutoff_ts,
        "max_kline_ts_in_series": max((s["last_ts"] for s in series.values() if s["last_ts"]), default=None),
        "max_kline_ts_bjt": bjt_str(max((s["last_ts"] for s in series.values() if s["last_ts"]), default=0)),
        "symbols_count": len(series),
        "duplicate_symbol_kline_rows": dup_rows,
        "mismatch_close_on_dup_rows": mismatch_close_dups,
    }
    return series, meta


def bar_close_at(sinfo, target, tol=0):
    if sinfo is None or target > sinfo["last_ts"]:
        return None, "beyond_last_kline"
    if target in sinfo["map"]:
        return sinfo["map"][target]["close"], "exact"
    if tol <= 0:
        return None, "missing_exact_bar"
    tss = sinfo["ts"]
    i = bisect.bisect_left(tss, target)
    cands = ([tss[i - 1]] if i > 0 else []) + ([tss[i]] if i < len(tss) else [])
    best = min(cands, key=lambda t: abs(t - target))
    if abs(best - target) <= tol:
        return sinfo["map"][best]["close"], "near_bar"
    return None, "gap_gt_tol"


def price_r(side, entry_price, stop_pct, price):
    if price is None or not entry_price or not stop_pct:
        return None
    s = 1.0 if side == "LONG" else -1.0
    return s * (price - entry_price) / (entry_price * stop_pct)


def classify_exit_detail(p: Mapping[str, Any], close_row: Mapping[str, Any] | None):
    """返回 (corrected_reason, loss_engine, provenance_effective, anomaly_flags)。

    corrected_reason 互斥标签：
      TRUE_INITIAL_STOP / PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL / POST_TP_BE_STOP /
      PRE_TP_PROTECTIVE_BE_STOP / 原始非止损原因（COST_BREAKEVEN_TIMEOUT 等）
    """
    raw_r = p.get("final_reason") or ""
    prov = (close_row or {}).get("stop_provenance")
    scv2 = (close_row or {}).get("stop_class_v2")
    hist = (close_row or {}).get("stop_history") or []
    hist_provs = sorted({str(h.get("provenance")) for h in hist if h.get("provenance")})
    move_pct = p.get("final_stop_move_pct")
    anomalies: list[str] = []
    if scv2 is None and prov is None and raw_r in ("INITIAL_STOP_HIT", "BREAKEVEN_STOP_HIT"):
        anomalies.append("PRE_RESTART_OR_V1_ROW_NO_STOP_PROVENANCE")

    prov_eff = prov
    corrected = raw_r
    engine = "OTHER_EXIT"

    is_raw_stop_label = raw_r in ("INITIAL_STOP_HIT", "BREAKEVEN_STOP_HIT")
    if raw_r == "INITIAL_STOP_HIT":
        is_be_like = False
        if scv2 == "TRUE_INITIAL_STOP":
            is_be_like = False
            prov_eff = prov_eff or "INITIAL"
        elif scv2 == "PROTECTIVE_BREAKEVEN_STOP":
            is_be_like = True
        elif prov and prov != "INITIAL":
            is_be_like = True
        elif move_pct is not None and move_pct > 0:
            # v1 行回退：止损价已被推到入场价有利侧（+0.1% BE buffer）
            is_be_like = True
        if is_be_like:
            corrected = "PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL"
            engine = "PRE_TP_BE_PROTECTOR"
            anomalies.append("MISLABELLED_BE_AS_INITIAL_STOP")
            if prov_eff in (None, "INITIAL"):
                prov_eff = "INFERRED_PRE_TP_BE"
        else:
            corrected = "TRUE_INITIAL_STOP"
            engine = "TRUE_INITIAL_STOP"
            prov_eff = prov_eff or "INITIAL"
    elif raw_r == "BREAKEVEN_STOP_HIT":
        if prov in ("POST_TP_BE", "POST_TP_TRAIL"):
            corrected = "POST_TP_BE_STOP"
            engine = "POST_TP_STOP_AFTER_PARTIAL_TP"
        elif prov in ("Q2_BREAKEVEN", "EARLY_BREAKEVEN") and scv2 == "PROTECTIVE_BREAKEVEN_STOP":
            # v2 语义下非 TP 保本止损也可能打 BREAKEVEN_STOP_HIT；按 provenance 区分
            corrected = "PRE_TP_PROTECTIVE_BE_STOP"
            engine = "PRE_TP_BE_PROTECTOR"
        else:
            # 旧版 _stop_exit_reason：BREAKEVEN_STOP_HIT 当且仅当 tp_consumed（含部分止盈腿）
            corrected = "POST_TP_BE_STOP"
            engine = "POST_TP_STOP_AFTER_PARTIAL_TP"
            if prov is None:
                prov_eff = "POST_TP_BE_INFERRED_LEGACY_LABEL"
        if p.get("partial_reduces", 0) == 0 and corrected == "POST_TP_BE_STOP":
            anomalies.append("BE_STOP_WITHOUT_PARTIAL_REDUCE_LEG_CHECK")
    elif raw_r == "COST_BREAKEVEN_TIMEOUT":
        engine = "COST_TIMEOUT"
        corrected = "COST_BREAKEVEN_TIMEOUT"
    elif raw_r in ("Q4_DEFENSIVE_EXIT", "Q3_DEFENSIVE_EXIT"):
        engine = "DEFENSIVE_QUADRANT_EXIT"
        corrected = raw_r
    elif raw_r in ("MAX_HOLD_EXIT",):
        engine = "TIME_EXIT_MAX_HOLD"
        corrected = raw_r
    elif raw_r in ("TP1_HIT", "TP2_HIT", "TP3_HIT"):
        engine = "TP_EXIT"
        corrected = raw_r
    if p.get("gross", 0.0) > 0 and p.get("net_full", 0.0) <= 0:
        anomalies.append("GROSS_POSITIVE_NET_NONPOSITIVE")
    if raw_r == "INITIAL_STOP_HIT" and is_raw_stop_label and prov_eff not in (None, "INITIAL"):
        anomalies.append(f"TRIGGERED_PROVENANCE_{prov_eff}")
    return corrected, engine, prov_eff, anomalies


def score_bucket(s):
    if s is None:
        return "NA"
    if s < 80:
        return "<80"
    if s < 88:
        return "80-88"
    if s < 90:
        return "88-90"
    return ">=90"


def hold_bucket(h):
    if h is None:
        return "NA"
    if h < 2:
        return "<2h"
    if h < 6:
        return "2-6h"
    if h < 24:
        return "6-24h"
    return ">=24h"


def session_bjt_6h(hour):
    if hour < 6:
        return "00-06"
    if hour < 12:
        return "06-12"
    if hour < 18:
        return "12-18"
    return "18-24"


def session_asia_eu_us(ts_bjt_hour):
    """非重叠 3 段近似划分（UTC 8h 块）：美盘 UTC16-24 = BJT 00-08；亚盘 UTC00-08 = BJT 08-16；欧盘 UTC08-16 = BJT 16-24。"""
    if 0 <= ts_bjt_hour < 8:
        return "美盘_BJT00-08(UTC16-24)"
    if 8 <= ts_bjt_hour < 16:
        return "亚盘_BJT08-16(UTC00-08)"
    return "欧盘_BJT16-24(UTC08-16)"


WEEKDAY_ZH = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def summarize_post_exit_paths(paths):
    """对一组持仓汇总出场后 4/8/24h 完整覆盖子集的 MFE/MAE/drift（单位 R 与 相对出场价 %）。"""
    out = {}
    for h in (4, 8, 24):
        full = [x for x in paths if x.get(f"p{h}_full_cov")]
        any_cov = [x for x in paths if x.get(f"p{h}_mfe_r") is not None]
        out[f"{h}h"] = {
            "n_total": len(paths),
            "n_full_coverage": len(full),
            "n_excluded_not_full_coverage": len(paths) - len(full),
            "n_with_any_bar_observed": len(any_cov),
            "mfe_r_mean_full": f(st.mean([x[f"p{h}_mfe_r"] for x in full]) if full else None, 4),
            "mfe_r_median_full": f(st.median([x[f"p{h}_mfe_r"] for x in full]) if full else None, 4),
            "mae_r_mean_full": f(st.mean([x[f"p{h}_mae_r"] for x in full]) if full else None, 4),
            "mae_r_median_full": f(st.median([x[f"p{h}_mae_r"] for x in full]) if full else None, 4),
            "drift_r_mean_full": f(st.mean([x[f"p{h}_drift_r"] for x in full]) if full else None, 4),
            "drift_r_median_full": f(st.median([x[f"p{h}_drift_r"] for x in full]) if full else None, 4),
            "share_drift_pos_full": f(sum(1 for x in full if x[f"p{h}_drift_r"] > 0) / len(full) if full else None, 4),
            "mfe_pct_from_exit_mean_full": f(st.mean([x[f"p{h}_mfe_pct"] for x in full]) if full else None, 4),
            "mae_pct_from_exit_mean_full": f(st.mean([x[f"p{h}_mae_pct"] for x in full]) if full else None, 4),
            "drift_pct_from_exit_mean_full": f(st.mean([x[f"p{h}_drift_pct"] for x in full]) if full else None, 4),
            "drift_pct_from_exit_median_full": f(st.median([x[f"p{h}_drift_pct"] for x in full]) if full else None, 4),
            "mfe_r_mean_all_incl_trunc_ref_only": f(st.mean([x[f"p{h}_mfe_r"] for x in any_cov]) if any_cov else None, 4),
            "drift_r_mean_all_incl_trunc_ref_only": f(st.mean([x[f"p{h}_drift_r"] for x in any_cov]) if any_cov else None, 4),
        }
    out["definition"] = (
        "bars 取 exit_kline_ts < ts <= exit_kline_ts + h*3600（15m bar 开盘时间）；"
        "mfe_r/mae_r = 相对原入场方向的最大有利/不利幅度（以出场成交价 exit_fill_price 为锚点换算到 R："
        "1R = entry_price*stop_pct），drift_r = 窗口末端 close 相对 exit_fill_price 的顺向 R 漂移；"
        "正 mfe/drift 表示出场后价格继续朝原持仓盈利方向走（赢家若过早离场则 mfe/drift 为正）。"
        "mfe_pct/mae_pct/drift_pct 为相对 exit_fill_price 的价格百分比变动（%）。"
        "完整覆盖要求 end_ts <= 标的最后可用 kline_ts 且区间内 900s 连续 bar 数 >= h*4"
    )
    return out


def attach_path_fields(p, sinfo):
    """给单仓计算持仓期与出场后 4/8/24h 路径字段（浮点原值存内部键，输出时 round）。"""
    ep = p["entry_price"]
    rpct = p["stop_pct"] or 0.0
    side = p["side"]
    sign = 1.0 if side == "LONG" else -1.0
    et = p["entry_time"]
    xt = p["final_kline_ts"] or int(p["final_ts"])
    last_px = p.get("final_price") or ep
    out = {}
    if sinfo is None or not ep or rpct <= 0:
        for h in (4, 8, 24):
            for k in ("mfe_r", "mae_r", "drift_r", "mfe_pct", "mae_pct", "drift_pct"):
                out[f"p{h}_{k}"] = None
            out[f"p{h}_full_cov"] = False
        out.update({"hold_mfe_r_close": None, "hold_mae_r_close": None, "hold_mfe_pct_hl": None, "hold_mae_pct_hl": None, "hold_n_bars": 0, "entry_t2h_r": None, "entry_t4h_r": None, "entry_t8h_r": None})
        return out

    # 持仓期 close MFE/MAE 与 high/low MFE/MAE（含入场 bar 与出场 bar，与 last week 区间 [et, xt] 一致）
    hold_bars = [b for b in sinfo["bars"] if et <= b["timestamp"] <= xt]
    hclose_r = [price_r(side, ep, rpct, b["close"]) for b in hold_bars]
    hhigh_r = [price_r(side, ep, rpct, b["high"] if side == "LONG" else b["low"]) for b in hold_bars]
    hlow_r = [price_r(side, ep, rpct, b["low"] if side == "LONG" else b["high"]) for b in hold_bars]
    out["hold_mfe_r_close"] = max(hclose_r) if hclose_r else None
    out["hold_mae_r_close"] = min(hclose_r) if hclose_r else None
    out["hold_mfe_pct_hl"] = (max(hhigh_r) * rpct * 100.0) if hhigh_r else None  # R*pct*100 = 价格%（近似精确：r*stop_pct*100）
    out["hold_mae_pct_hl"] = (min(hlow_r) * rpct * 100.0) if hlow_r else None
    out["hold_mfe_hl_exact_pct"] = (sign * (max(b["high"] for b in hold_bars) - ep) / ep * 100.0) if (side == "LONG" and hold_bars) else ((sign * (min(b["low"] for b in hold_bars) - ep) / ep * 100.0) if hold_bars else None)
    if side == "SHORT" and hold_bars:
        out["hold_mfe_hl_exact_pct"] = sign * (ep - min(b["low"] for b in hold_bars)) / ep * 100.0
        out["hold_mae_hl_exact_pct"] = sign * (ep - max(b["high"] for b in hold_bars)) / ep * 100.0
    elif side == "LONG" and hold_bars:
        out["hold_mae_hl_exact_pct"] = sign * (min(b["low"] for b in hold_bars) - ep) / ep * 100.0
    else:
        out["hold_mae_hl_exact_pct"] = None
    out["hold_n_bars"] = len(hold_bars)
    out["entry_exact_kline_match"] = et in sinfo["map"]

    for h in (2, 4, 8):
        px, how = bar_close_at(sinfo, et + h * 3600, tol=0)
        out[f"entry_t{h}h_r"] = price_r(side, ep, rpct, px)

    for h in (4, 8, 24):
        end_t = xt + h * 3600
        pbs = [b for b in sinfo["bars"] if xt < b["timestamp"] <= end_t]
        n_exp = h * 4
        ts_set = [b["timestamp"] for b in pbs]
        contig = len(pbs) == n_exp and (not pbs or (ts_set[-1] - ts_set[0] == 900 * (len(ts_set) - 1) and all((ts_set[i + 1] - ts_set[i]) == 900 for i in range(len(ts_set) - 1))))
        full_cov = bool(sinfo["last_ts"] is not None and end_t <= sinfo["last_ts"] and len(pbs) == n_exp and contig)
        # 顺向最大有利/不利（相对出场成交价，R 单位）
        mfe_pct_vals = []
        mae_pct_vals = []
        for b in pbs:
            # 多单有利=high，不利=low；空单有利=low（跌），不利=high（涨）
            fav_px = b["high"] if side == "LONG" else b["low"]
            adv_px = b["low"] if side == "LONG" else b["high"]
            mfe_pct_vals.append(sign * (fav_px - last_px) / last_px * 100.0)
            mae_pct_vals.append(sign * (adv_px - last_px) / last_px * 100.0)
        if pbs:
            end_close = pbs[-1]["close"]
            mfe_pct_max = max(mfe_pct_vals)
            mae_pct_min = min(mae_pct_vals)
            drift_pct = sign * (end_close - last_px) / last_px * 100.0
            # R 换算：pct / (stop_pct*100) -> (pct/100)/stop_pct
            mfe_r = mfe_pct_max / 100.0 / rpct
            mae_r = mae_pct_min / 100.0 / rpct
            drift_r = drift_pct / 100.0 / rpct
        else:
            mfe_pct_max = mae_pct_min = drift_pct = mfe_r = mae_r = drift_r = None
        out[f"p{h}_full_cov"] = full_cov
        out[f"p{h}_bars_obs"] = len(pbs)
        out[f"p{h}_mfe_r"] = mfe_r
        out[f"p{h}_mae_r"] = mae_r
        out[f"p{h}_drift_r"] = drift_r
        out[f"p{h}_mfe_pct"] = mfe_pct_max
        out[f"p{h}_mae_pct"] = mae_pct_min
        out[f"p{h}_drift_pct"] = drift_pct
    return out


def make_position_detail(p, open_row, close_row, trades, pool_pre, pool_post, restart_ts, sinfo):
    corrected, engine, prov_eff, anomalies = classify_exit_detail(p, close_row)
    paths = attach_path_fields(p, sinfo)
    ep = p["entry_price"] or 0.0
    lev = p["leverage"] or 1
    notional = p["initial_notional"] or 0.0
    qty_init = float((open_row or {}).get("quantity") or (notional / ep if ep else 0.0))
    margin_init = float((open_row or {}).get("margin_used") or (notional / lev if lev else 0.0))
    et = p["entry_time"]
    pool_version = "POOL_PRE_1226_RESTART_20" if (et is not None and et < restart_ts) else "POOL_POST_1226_RESTART_17"
    pool_set = pool_pre if (et is not None and et < restart_ts) else pool_post
    # 入场 K 线小时 BJT
    hr_bjt = int(bjt_str(et, "%H")) if et else None
    wd_idx = int(dt.datetime.fromtimestamp(int(et), BJT).weekday()) if et else None
    partial_net = float(p.get("partial_pnl") or 0.0)
    pos_trades = [t for t in trades if t.get("position_id") == p["position_id"]]
    mfe_book_vals = [float(t["max_favorable_r_observed"]) for t in pos_trades if t.get("max_favorable_r_observed") is not None]
    mfe_book = max(mfe_book_vals) if mfe_book_vals else p.get("mfe_r")
    fin_mv = p.get("final_stop_move_pct")
    stop_hist = (close_row or {}).get("stop_history") or []
    early_be_in_hist = any("early" in str(h.get("rule", "")).lower() for h in stop_hist)

    row = {
        "position_id": p["position_id"],
        "position_id_short": f"{p['symbol'].replace('USDT', '')}:{bjt_str(et, '%m-%d %H:%M')}",
        "ledger_id": p["ledger_id"],
        "symbol": p["symbol"],
        "side": p["side"],
        "entry_time": et,
        "entry_time_bjt": bjt_str(et),
        "entry_time_utc": utc_str(et),
        "entry_utc_day": utc_str(et, "%Y-%m-%d") if et else None,
        "entry_weekday_bjt": WEEKDAY_ZH[wd_idx] if wd_idx is not None else None,
        "entry_hour_bjt": hr_bjt,
        "exit_kline_ts": p["final_kline_ts"],
        "exit_kline_bjt": bjt_str(p["final_kline_ts"]),
        "exit_recorded_at": p["final_ts"],
        "exit_recorded_bjt": bjt_str(p["final_ts"]),
        "hold_h_bar": f(p["hold_h_bar"], 2),
        "hold_bars_bar": int(round((p["final_kline_ts"] - et) / 900.0)) if (et and p["final_kline_ts"]) else None,
        "hold_h_rec": f(p["hold_h_rec"], 2),
        "entry_price": ep,
        "exit_fill_price": p["final_price"],
        "initial_stop_price": p["initial_stop_price"],
        "final_stop_price": p["final_stop_price"],
        "stop_pct": p["stop_pct"],
        "final_stop_move_pct": f(fin_mv, 6),
        "initial_notional": f(notional, 4),
        "margin_used_initial": f(margin_init, 4),
        "quantity_initial": f(qty_init, 8),
        "leverage": lev,
        "gross": f(p["gross"], 4),
        "cost": f(p["cost"], 4),
        "entry_cost": f(p["entry_cost_sum"], 4),
        "exit_fee": f(p["exit_fee_sum"], 4),
        "exit_slip": f(p["exit_slip_sum"], 4),
        "net_pnl_full": f(p["net_full"], 4),
        "net_exit_only_sum": f(p["net_exit_only_sum"], 4),
        "r_multiple": f(p["realized_r"], 4),
        "risk_1r_usdt": f(p["risk_1r_usdt"], 4),
        "reason_raw": p["final_reason"],
        "corrected_reason": corrected,
        "loss_engine": engine,
        "stop_provenance_raw": (close_row or {}).get("stop_provenance"),
        "stop_provenance_effective": prov_eff,
        "stop_class_v2": (close_row or {}).get("stop_class_v2"),
        "exit_reason_schema_version": (close_row or {}).get("exit_reason_schema_version"),
        "stop_history_rules": [str(h.get("rule")) for h in stop_hist],
        "early_be_triggered_in_history": bool(early_be_in_hist),
        "anomaly_flags": anomalies,
        "channel": p["channel"],
        "exit_mode": p["exit_mode"],
        "quadrant": p["quadrant"],
        "score": f(p["score"], 2),
        "score_bucket": score_bucket(p["score"]),
        "hold_bucket": hold_bucket(p["hold_h_bar"]),
        "session_bjt_6h": session_bjt_6h(hr_bjt) if hr_bjt is not None else "NA",
        "session_asia_eu_us": session_asia_eu_us(hr_bjt) if hr_bjt is not None else "NA",
        "pool_version_at_entry": pool_version,
        "in_pool_at_entry": p["symbol"] in pool_set,
        "in_pool_at_cutoff": p["symbol"] in pool_post,
        "partial_reduces": p["partial_reduces"],
        "partial_net_full": f(partial_net, 4),
        "close_leg_net_full": f(p["net_full"] - partial_net, 4),
        "leg_reasons": [lg["reason"] for lg in p["legs"]],
        "leg_net_fulls": [f(lg["net_full"], 4) for lg in p["legs"]],
        "mfe_r_book": f(mfe_book, 4),
        "hold_mae_r_close": f(paths.get("hold_mae_r_close"), 4),
        "hold_mfe_r_close": f(paths.get("hold_mfe_r_close"), 4),
        "hold_mfe_hl_exact_pct": f(paths.get("hold_mfe_hl_exact_pct"), 4),
        "hold_mae_hl_exact_pct": f(paths.get("hold_mae_hl_exact_pct"), 4),
        "hold_n_bars_close_path": paths.get("hold_n_bars"),
        "entry_exact_kline_match": paths.get("entry_exact_kline_match"),
        "entry_t2h_r": f(paths.get("entry_t2h_r"), 4),
        "entry_t4h_r": f(paths.get("entry_t4h_r"), 4),
        "entry_t8h_r": f(paths.get("entry_t8h_r"), 4),
        "closure_residual": f(p["closure_residual"], 8),
        "subwindow_vs_v2": ("PRE_V2_OVERLAP" if et is not None and et < V2_START_TS else "V2_OOS_INTERIM"),
    }
    for h in (4, 8, 24):
        row[f"post_exit_{h}h"] = {
            "full_coverage": bool(paths.get(f"p{h}_full_cov")),
            "bars_obs": paths.get(f"p{h}_bars_obs"),
            "mfe_r": f(paths.get(f"p{h}_mfe_r"), 4),
            "mae_r": f(paths.get(f"p{h}_mae_r"), 4),
            "drift_r": f(paths.get(f"p{h}_drift_r"), 4),
            "mfe_pct": f(paths.get(f"p{h}_mfe_pct"), 4),
            "mae_pct": f(paths.get(f"p{h}_mae_pct"), 4),
            "drift_pct": f(paths.get(f"p{h}_drift_pct"), 4),
        }
    return row, paths


# ---------------------------------------------------------------------------
# 固定入场反事实（复用锁定 exit_sim.simulate_exit 与 ab_pairing.pair_positions）
# ---------------------------------------------------------------------------


def _compact_pair_summary(paired, base_arm_label, cand_arm_label, extra=None):
    pairs = paired["pairs"]
    diffs = [p["diff_treatment_minus_control"] for p in pairs]
    pos_diffs = sorted([d for d in diffs if d > 1e-12], reverse=True)
    sum_pos = sum(pos_diffs)
    sum_diff = sum(diffs)
    top1_pos = pos_diffs[0] if pos_diffs else 0.0
    top3_pos_sum = sum(pos_diffs[:3])
    # 找最大单笔改善对明细
    ranked_pairs = sorted(pairs, key=lambda x: (-x["diff_treatment_minus_control"], x["symbol"]))
    base_wins = sum(1 for p in pairs if p["baseline_net"] > 0)
    cand_wins = sum(1 for p in pairs if p["treatment_net"] > 0)
    out = {
        "label": "DESCRIPTIVE_COUNTERFACTUAL_NOT_CONFIRMATORIAL",
        "control_arm": base_arm_label, "candidate_arm": cand_arm_label,
        "four_cell": paired["four_cell"],
        "four_cell_all_closed": paired["four_cell_all_closed"],
        "n_pairs": len(pairs),
        "n_exact_admin32_horizon_pairs": paired.get("_n_exact_admin32_pairs"),
        "n_excluded_not_exact_admin32": paired.get("_n_excluded_not_exact_admin32"),
        "baseline_sum": f(sum(p["baseline_net"] for p in pairs), 4),
        "candidate_sum": f(sum(p["treatment_net"] for p in pairs), 4),
        "sum_diff": f(sum_diff, 4),
        "mean_diff": f(paired["mean_diff"], 4),
        "median_diff": f(paired["median_diff_diagnostic"], 4),
        "ci95_diff": [f(paired["ci95"][0], 4), f(paired["ci95"][1], 4)] if paired.get("ci95") else [None, None],
        "ci_crosses_zero": bool(paired["ci95"][0] is not None and paired["ci95"][1] is not None and paired["ci95"][0] <= 0 <= paired["ci95"][1]),
        "n_clusters": paired["n_clusters"], "n_eff_kish": f(paired["n_eff"], 2), "mde": f(paired["mde"], 4),
        "bootstrap_spec": paired["ci95_bootstrap_spec"],
        "left_tail_5pct_diff": f(paired["left_tail_5pct_diff"], 4),
        "max_adverse_diff": f(paired["max_adverse_diff"], 4),
        "top5_right_tail_retention": f(paired["top5_right_tail_retention"], 4),
        "top5_right_tail_retention_definition_version": paired["top5_right_tail_retention_definition_version"],
        "baseline_top5_net_sum": f(paired["baseline_top5_net_sum"], 4),
        "treatment_on_baseline_top5_sum": f(paired["treatment_on_baseline_top5_sum"], 4),
        "natural_lifecycle_sensitivity": paired["natural_lifecycle_sensitivity"],
        "baseline_wins": base_wins, "candidate_wins": cand_wins,
        "diff_pos_n": sum(1 for d in diffs if d > 1e-12),
        "diff_neg_n": sum(1 for d in diffs if d < -1e-12),
        "diff_zero_n": sum(1 for d in diffs if abs(d) <= 1e-12),
        "concentration": {
            "sum_of_positive_diffs": f(sum_pos, 4),
            "top1_positive_diff": f(top1_pos, 4),
            "top1_share_of_sum_positive_diffs": f(top1_pos / sum_pos if sum_pos > 0 else None, 4),
            "top3_share_of_sum_positive_diffs": f(top3_pos_sum / sum_pos if sum_pos > 0 else None, 4),
            "top1_share_of_net_sum_diff": f(top1_pos / sum_diff if sum_diff > 0 else None, 4),
            "top1_share_of_net_sum_diff_note": "仅当净差总和 sum_diff>0 时有比例意义；上期 70.83% = BTW 改善 18.8335 / 配对改善净差总和 26.5887",
            "top5_positive_diffs_detail": [
                {"symbol": p["symbol"], "signal_id": p["signal_id"], "baseline_net": f(p["baseline_net"], 4),
                 "treatment_net": f(p["treatment_net"], 4), "diff": f(p["diff_treatment_minus_control"], 4)}
                for p in ranked_pairs[:5] if p["diff_treatment_minus_control"] > 0
            ],
        },
        "pairs_detail": [
            {"position_id": p["signal_id"], "symbol": p["symbol"], "side": p["side"],
             "bar_open_time": p["bar_open_time"], "base_net": f(p["baseline_net"], 4),
             "cand_net": f(p["treatment_net"], 4), "diff": f(p["diff_treatment_minus_control"], 4)}
            for p in sorted(pairs, key=lambda x: x["bar_open_time"])
        ],
    }
    if extra:
        out.update(extra)
    return out


def run_exit_pairing(entries_for_sim, fut_bars_by_pid, candidate_profile, fill_assumption, admin_bars=32,
                     control_profile="legacy", candidate_stop_mult=None, control_stop_mult=None,
                     scale_qty_for_risk=False, min_stop=0.005, max_stop=0.04):
    """跑固定入场配对。admin 主终点仅在精确覆盖子集（双臂均在观测 bar 内自然闭合，或已有 >=admin_bars 根后续 bar）上统计。"""
    base_recs, cand_recs = [], []
    exact_flags = {}
    for e in entries_for_sim:
        fut = fut_bars_by_pid[e["position_id"]]
        sp0 = float(e["stop_pct"])
        sp_b = max(min_stop, min(max_stop, sp0 * control_stop_mult)) if control_stop_mult is not None else sp0
        sp_c = max(min_stop, min(max_stop, sp0 * candidate_stop_mult)) if candidate_stop_mult is not None else sp0
        q0 = float(e["quantity"])
        qb = q0 * (sp0 / sp_b) if scale_qty_for_risk else q0
        qc = q0 * (sp0 / sp_c) if scale_qty_for_risk else q0
        cm = dict(side=e["side"], bars=fut, fill_assumption=fill_assumption, entry_bar_ts=int(e["entry_time"]), admin_followup_bars=admin_bars)
        rb = simulate_exit(entry_price=float(e["entry_price"]), quantity=qb, stop_pct=sp_b, profile=control_profile, **cm)
        rc = simulate_exit(entry_price=float(e["entry_price"]), quantity=qc, stop_pct=sp_c, profile=candidate_profile, **cm)
        be_cnt = int(rc.get("early_be_trigger_count") or 0)
        # 该臂 admin 值精确条件：自然闭合在已观测 bar 内，或后续 bar 覆盖 >= admin_bars
        eb = bool(rb["closed"] or len(fut) >= admin_bars)
        ec = bool(rc["closed"] or len(fut) >= admin_bars)
        exact_pair = eb and ec
        exact_flags[e["position_id"]] = exact_pair
        common_rec = {
            "symbol": e["symbol"], "bar_open_time": int(e["entry_time"]), "side": e["side"],
            "signal_id": e["position_id"], "entry_config_hash": e["config_hash"],
            "entry_channel": e["channel"],
        }
        # 非精确覆盖对不入主 admin 样本；单列剔除计数与（可选）自然闭合参考
        if exact_pair:
            base_recs.append({**common_rec, "admin_net_full": rb["admin_net_full"], "net_full": rb["net_full_all_legs"],
                              "natural_net_full": rb["natural_net_full"], "closed": rb["closed"],
                              "right_censored_at_horizon": not rb["closed"]})
            cand_recs.append({**common_rec, "admin_net_full": rc["admin_net_full"], "net_full": rc["net_full_all_legs"],
                              "natural_net_full": rc["natural_net_full"], "closed": rc["closed"],
                              "right_censored_at_horizon": not rc["closed"]})
    # 内部 arm key 必须唯一：止损倍率档 control_profile 与 candidate_profile 同名（均为 legacy），
    # 若直接用 profile 名作 dict key 会互相覆盖导致 diff 恒 0。
    paired = pair_positions({"__control__": base_recs, "__candidate__": cand_recs},
                            baseline_arm="__control__", treatment_arm="__candidate__")
    paired["baseline_arm"] = control_profile
    paired["treatment_arm"] = candidate_profile
    paired["_n_exact_admin32_pairs"] = len(paired["pairs"])
    paired["_n_excluded_not_exact_admin32"] = len(entries_for_sim) - len(paired["pairs"])
    # 附上候选臂 reason 与 early_be 计数（按 position_id 对齐）便于集中度解释
    # 为获取逐对 reason，重新映射模拟结果
    rc_map = {}
    rb_map = {}
    for e in entries_for_sim:
        if e["position_id"] not in exact_flags or not exact_flags[e["position_id"]]:
            continue
        fut = fut_bars_by_pid[e["position_id"]]
        sp0 = float(e["stop_pct"])
        sp_b = max(min_stop, min(max_stop, sp0 * control_stop_mult)) if control_stop_mult is not None else sp0
        sp_c = max(min_stop, min(max_stop, sp0 * candidate_stop_mult)) if candidate_stop_mult is not None else sp0
        q0 = float(e["quantity"])
        qb = q0 * (sp0 / sp_b) if scale_qty_for_risk else q0
        qc = q0 * (sp0 / sp_c) if scale_qty_for_risk else q0
        cm = dict(side=e["side"], bars=fut, fill_assumption=fill_assumption, entry_bar_ts=int(e["entry_time"]), admin_followup_bars=admin_bars)
        rb_map[e["position_id"]] = simulate_exit(entry_price=float(e["entry_price"]), quantity=qb, stop_pct=sp_b, profile=control_profile, **cm)
        rc_map[e["position_id"]] = simulate_exit(entry_price=float(e["entry_price"]), quantity=qc, stop_pct=sp_c, profile=candidate_profile, **cm)
    extra = {}
    be_hits = sum(1 for r in rc_map.values() if (r.get("early_be_trigger_count") or 0) > 0)
    extra["early_be_trigger_total"] = sum(int(r.get("early_be_trigger_count") or 0) for r in rc_map.values())
    extra["early_be_entries_hit_n"] = be_hits
    out = _compact_pair_summary(paired, f"{control_profile}", f"{candidate_profile}", extra)
    # 给 pairs_detail 补 reason
    rmap_extra = {pid: {
        "base_exit_reason_sim": rb_map[pid]["exit_reason"], "cand_exit_reason_sim": rc_map[pid]["exit_reason"],
        "cand_stop_prov_sim": rc_map[pid]["stop_provenance_at_exit"],
        "cand_early_be_triggers": rc_map[pid]["early_be_trigger_count"],
    } for pid in rc_map}
    for pr in out["pairs_detail"]:
        pr.update(rmap_extra.get(pr["position_id"], {}))
    # 重排 top5 detail 带 reason
    top_det = sorted(out["pairs_detail"], key=lambda x: -x["diff"])[:5]
    out["concentration"]["top5_positive_diffs_detail"] = [
        {k: x[k] for k in ("symbol", "position_id", "base_net", "cand_net", "diff", "base_exit_reason_sim", "cand_exit_reason_sim")}
        for x in top_det if x["diff"] > 0
    ]
    return out


def run_sim_calibration(positions, fut_bars_by_pid, series):
    """对照模拟器 legacy profile 自然闭合 net_full_all_legs 与账本实际 net_full，披露模拟器未建模项。"""
    rows = []
    for p in positions:
        et = p["entry_time"]
        ep = float(p["entry_price"])
        sp = float(p["stop_pct"] or 0.0)
        q0 = float(p["initial_notional"] or 0.0) / ep if ep else 0.0
        sinfo = series.get(p["symbol"])
        fut_all = [b for b in (sinfo["bars"] if sinfo else []) if b["timestamp"] > et]
        # 模拟自然闭合仅跑到实际出场 K 线或全部可用 bar：两种都跑用于说明截断影响
        fut_to_exit = [b for b in fut_all if b["timestamp"] <= (p["final_kline_ts"] or et)]
        r_nat = simulate_exit(side=p["side"], entry_price=ep, quantity=q0, stop_pct=sp,
                              bars=fut_all, profile="legacy", fill_assumption="paper_stop_exact_legacy_order",
                              entry_bar_ts=et, admin_followup_bars=None)
        rows.append({
            "position_id": p["position_id"], "symbol": p["symbol"], "reason_book": p["final_reason"],
            "book_net_full": f(p["net_full"], 4), "sim_natural_net_full": f(r_nat["net_full_all_legs"], 4),
            "abs_diff": f(abs(r_nat["net_full_all_legs"] - p["net_full"]), 4),
            "sim_closed": r_nat["closed"], "book_partial_reduces": p["partial_reduces"],
            "sim_legs_n": len(r_nat["legs"]), "sim_exit_reason": r_nat["exit_reason"],
        })
    non_def = [r for r in rows if r["reason_book"] not in ("Q4_DEFENSIVE_EXIT", "Q3_DEFENSIVE_EXIT")]
    all_diffs = [r["abs_diff"] for r in rows]
    nd_diffs = [r["abs_diff"] for r in non_def]
    return {
        "note": "离线 exit_sim 未实现象限防御 Q3/Q4_DEFENSIVE 减仓/平仓及部分 quadrant 动态收紧规则；因此 H4 配对比较以模拟器内 control=legacy 为基准（同入场同路径同成本），账本真实 net_pnl_full 仅作参照",
        "n": len(rows),
        "median_abs_diff_usdt_all": f(st.median(all_diffs) if all_diffs else None, 4),
        "median_abs_diff_usdt_excl_q4_defensive": f(st.median(nd_diffs) if nd_diffs else None, 4),
        "mean_abs_diff_usdt_excl_q4_defensive": f(st.mean(nd_diffs) if nd_diffs else None, 4),
        "rows": rows,
    }


def run_placebo_for_early_be(entries_for_sim, bars_ohlc_series, candidate_profile="early_be_1r", control_profile="legacy",
                             fill_assumption=FILL_ASSUMPTIONS[0], admin_followup_bars=32, seed=SEED):
    """复用 p2_shadow_lab 口径的随机时点同持有期安慰剂（每个入场抽 1 个随机时点，方向随机，止损比例固定 1.5%）。"""
    import random
    rng = random.Random(seed)
    all_pool = []
    for sym, sinfo in sorted(bars_ohlc_series.items()):
        for b in sinfo["bars"]:
            all_pool.append((sym, int(b["timestamp"]), float(b["close"])))
    diffs = []
    for _ in entries_for_sim:
        sym, ts, px = rng.choice(all_pool)
        fut = [b for b in bars_ohlc_series[sym]["bars"] if int(b["timestamp"]) > ts][:400]
        if len(fut) < admin_followup_bars:
            continue
        side = "LONG" if rng.random() < 0.5 else "SHORT"
        sp = 0.015
        cm = dict(side=side, entry_price=px, quantity=100.0 / px, stop_pct=sp, bars=fut,
                  fill_assumption=fill_assumption, entry_bar_ts=ts, admin_followup_bars=admin_followup_bars)
        rb = simulate_exit(profile=control_profile, **cm)
        rc = simulate_exit(profile=candidate_profile, **cm)
        diffs.append(rc["admin_net_full"] - rb["admin_net_full"])
    mean_diff = st.mean(diffs) if diffs else None
    return {
        "n_placebo_drawn": len(entries_for_sim), "n_placebo_valid": len(diffs),
        "placebo_mean_diff": f(mean_diff, 4), "seed": seed,
        "spec_source": "scripts/analysis/opt20261226/p2_shadow_lab.py run_h4_exit_candidates 随机时点同持有期安慰剂口径（sp=1.5% 固定）",
        "note": "单轮 n_placebo=n_entries 小样本安慰剂分辨率有限，仅作 mfe_mirage 描述性参考，不构成确认性检验",
    }


def compute_counterfactual(root=ROOT):
    root = os.path.normcase(os.path.abspath(root))
    m26_path = os.path.join(root, "logs", "2026-12", "2026-12-26", "run_manifest-20261226T075216Z-b637ffb2.json")
    m24_path = os.path.join(root, "logs", "2026-12", "2026-12-24", "run_manifest-20261224T220214Z-b637ffb2.json")
    m26 = json.load(open(m26_path, encoding="utf-8"))
    m24 = json.load(open(m24_path, encoding="utf-8"))
    pool_pre = set(m24["resolved_symbols"])
    pool_post = set(m26["resolved_symbols"])
    config_hash = m26["config_sha256"]

    ded_trades, trade_meta = load_main_trades_filtered(root, CUTOFF_TS)
    positions = wcf.build_positions(ded_trades)
    open_map = build_open_row_map(ded_trades)
    close_map = build_close_row_map(ded_trades)
    close_counts = build_close_counts(ded_trades)
    multi_close_pids = sorted(pid for pid, n in close_counts.items() if n > 1)

    series, px_meta = load_ohlc_series(root, start_day="2026-12-24", cutoff_ts=CUTOFF_TS)
    restart_ts = V2_RESTART_PROCESS_START_TS

    # 全部窗口 cohort（已平仓）构建 detail 与内部 path 缓存
    win_details = collections.OrderedDict()
    all_w_all_detail = []
    all_w_all_paths = {}
    for wname, spec in WIN_SPECS.items():
        coh = [p for p in positions if p["closed"] and in_win(p["entry_time"], spec)]
        coh = sorted(coh, key=lambda x: (x["entry_time"], x["position_id"]))
        rows = []
        paths_map = {}
        for p in coh:
            row, paths = make_position_detail(
                p, open_map.get(p["position_id"]), close_map.get(p["position_id"]), ded_trades,
                pool_pre, pool_post, restart_ts, series.get(p["symbol"]),
            )
            rows.append(row)
            paths_map[p["position_id"]] = paths
        win_details[wname] = {"spec": spec, "positions_objs": coh, "rows": rows, "paths_map": paths_map}
        if wname == "W_all":
            all_w_all_detail = rows
            all_w_all_paths = paths_map

    # 反事实 entries（W_all 全部已平仓 cohort）
    entries_for_sim = []
    fut_bars_by_pid = {}
    for p in win_details["W_all"]["positions_objs"]:
        op = open_map.get(p["position_id"]) or {}
        ep = float(p["entry_price"])
        q0 = float(op.get("quantity") or (float(p["initial_notional"] or 0.0) / ep))
        entries_for_sim.append({
            "position_id": p["position_id"], "symbol": p["symbol"], "side": p["side"],
            "entry_time": int(p["entry_time"]), "entry_price": ep, "quantity": q0,
            "stop_pct": float(p["stop_pct"]), "channel": p["channel"], "config_hash": config_hash,
        })
        sinfo = series.get(p["symbol"])
        fut_bars_by_pid[p["position_id"]] = [b for b in (sinfo["bars"] if sinfo else []) if b["timestamp"] > int(p["entry_time"])]

    min_stop = float(m26["resolved_config"].get("min_stop_pct") or 0.005)
    max_stop = float(m26["resolved_config"].get("max_stop_pct") or 0.04)

    scenarios_w_all = {}
    for fa in FILL_ASSUMPTIONS:
        scenarios_w_all[f"H4_early_be_1r__{fa}"] = run_exit_pairing(
            entries_for_sim, fut_bars_by_pid, "early_be_1r", fa, admin_bars=32, control_profile="legacy",
            min_stop=min_stop, max_stop=max_stop,
        )
    # 止损更紧/更宽档（0.75x / 1.25x），同时给固定数量与固定 1R 风险（缩量）两种口径
    for mult, label in ((0.75, "stop_tight_0_75x"), (1.25, "stop_wide_1_25x")):
        for scale_qty, qtag in ((False, "fixed_quantity"), (True, "fixed_1R_risk_scaled_qty")):
            scenarios_w_all[f"{label}__{qtag}"] = run_exit_pairing(
                entries_for_sim, fut_bars_by_pid, "legacy", FILL_ASSUMPTIONS[0], admin_bars=32, control_profile="legacy",
                candidate_stop_mult=mult, control_stop_mult=1.0, scale_qty_for_risk=scale_qty,
                min_stop=min_stop, max_stop=max_stop,
            )
    scenarios_w_all["trend_capture_profile__exploratory_primary_fill"] = run_exit_pairing(
        entries_for_sim, fut_bars_by_pid, "trend_capture", FILL_ASSUMPTIONS[0], admin_bars=32, control_profile="legacy",
        min_stop=min_stop, max_stop=max_stop,
    )

    # V2_OOS_INTERIM 子集上的 early_be_1r 描述性配对（显式 INTERIM 标签）
    interim_pids = {r["position_id"] for r in win_details["V2_OOS_INTERIM"]["rows"]}
    entries_interim = [e for e in entries_for_sim if e["position_id"] in interim_pids]
    scenarios_v2_interim = {
        f"H4_early_be_1r__{fa}": {
            **run_exit_pairing(entries_interim, fut_bars_by_pid, "early_be_1r", fa, admin_bars=32, control_profile="legacy",
                               min_stop=min_stop, max_stop=max_stop),
            "interpretation_tag": "INTERIM_MONITOR_NON_CONFIRMATORY",
            "confirmatory_warning": "未到期中段描述性固定入场反事实；禁止 Holm p_adj 结论，禁止据此宣布 GO/PASS/FALSIFIED 或改线上参数",
        }
        for fa in FILL_ASSUMPTIONS
    }

    placebo_primary = run_placebo_for_early_be(entries_for_sim, series, seed=SEED)
    placebo_primary_second_fill = run_placebo_for_early_be(
        entries_for_sim, series, fill_assumption=FILL_ASSUMPTIONS[1], seed=SEED
    )

    # 赢家出场后路径分组（按互斥 corrected_reason 与引擎）
    w_rows = all_w_all_detail
    winners = [r for r in w_rows if r["net_pnl_full"] > 0]
    all_closed_rows_paths = []
    for r in w_rows:
        # summarize_post_exit_paths 需要扁平 p4_* 键；用 paths_map 原始值（未 round）
        flat = dict(all_w_all_paths[r["position_id"]])
        all_closed_rows_paths.append((r, flat))

    def paths_summary_for(subset_rows):
        flats = [all_w_all_paths[r["position_id"]] for r in subset_rows]
        return summarize_post_exit_paths(flats)

    winner_post_exit = {
        "ALL_WINNERS_net_gt_0": paths_summary_for(winners),
        "BY_CORRECTED_REASON": {
            cr: paths_summary_for([r for r in winners if r["corrected_reason"] == cr])
            for cr in sorted({r["corrected_reason"] for r in winners})
        },
        "TP_EXIT_ONLY": paths_summary_for([r for r in winners if r["loss_engine"] == "TP_EXIT"]),
        "POST_TP_BE_STOP_WINNERS": paths_summary_for([r for r in winners if r["corrected_reason"] == "POST_TP_BE_STOP"]),
        "NON_TP_WINNERS_MAX_HOLD_OR_TIMEOUT": paths_summary_for([r for r in winners if r["reason_raw"] in ("MAX_HOLD_EXIT", "COST_BREAKEVEN_TIMEOUT")]),
        "early_be_on_main_note": "主账本 PaperExitConfig 由 paper_exit_config(config, scout=False) 构造（run_live_dry_run.py:1157-1176），未传 early_breakeven_enabled → 默认 False（paper_trading.py:142-144 附近默认关闭）；赢家 stop_history 中 early_breakeven_trigger 次数="
                                 + str(sum(1 for r in winners if r["early_be_triggered_in_history"])),
    }
    stop_post_exit = {
        "TRUE_INITIAL_STOP_ALL_LOSERS": paths_summary_for([r for r in w_rows if r["corrected_reason"] == "TRUE_INITIAL_STOP"]),
        "ALL_LOSERS_net_le_0": paths_summary_for([r for r in w_rows if r["net_pnl_full"] <= 0]),
    }

    # 真实 initial stop 修正前后对照汇总（供 A-JSON 引用）
    mislabelled = [r for r in w_rows if r["corrected_reason"] == "PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL"]

    cross_checks = {
        "multi_close_position_ids_in_full_ledger": multi_close_pids,
        "positions_missing_open_row_in_w_all": sum(1 for r in w_rows if r["position_id"] not in open_map),
        "positions_missing_initial_stop_or_notional_in_w_all": sum(
            1 for p in win_details["W_all"]["positions_objs"] if p["initial_stop_price"] is None or p["initial_notional"] is None
        ),
        "entry_kline_exact_match_n": sum(1 for r in w_rows if r["entry_exact_kline_match"]),
        "entry_kline_exact_match_total": len(w_rows),
        "all_positions_closed_at_cutoff": all(p["closed"] for p in positions if p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS),
        "early_be_triggered_among_winners_n": sum(1 for r in winners if r["early_be_triggered_in_history"]),
    }

    # 清理 positions_objs 不可 JSON 序列化引用（不含对象，干净序列化）
    by_window_paths = collections.OrderedDict()
    for wname, wd in win_details.items():
        rows = wd["rows"]
        wins = [r for r in rows if r["net_pnl_full"] > 0]
        loss_stops_true = [r for r in rows if r["corrected_reason"] == "TRUE_INITIAL_STOP"]
        by_window_paths[wname] = {
            "interpretation_tag": wd["spec"]["interpretation_tag"],
            "winners_post_exit_summary": summarize_post_exit_paths([wd["paths_map"][r["position_id"]] for r in wins]),
            "true_initial_stop_post_exit_summary": summarize_post_exit_paths([wd["paths_map"][r["position_id"]] for r in loss_stops_true]),
        }

    return {
        "method": {
            "price_source": "decisions.jsonl kline（15m open/high/low/close）；时间键为 kline.timestamp（bar 开盘），非 decisions.timestamp",
            "cutoff_rule": "账本事件 recorded_at <= CUTOFF_TS；K 线 kline.timestamp < CUTOFF_TS（最后一根完整 K 线开盘 2027-01-01 15:00:00 BJT，收盘边界 15:15:00 BJT）",
            "r_unit": "1R = initial_notional * stop_pct；价格 R = side_sign*(price-entry_price)/(entry_price*stop_pct)；出场后路径 R 以 exit_fill_price 为锚点换算",
            "post_exit_path_definition": winner_post_exit["ALL_WINNERS_net_gt_0"]["definition"],
            "counterfactual_engine": "scripts/analysis/opt20261226/exit_sim.py simulate_exit（TP 1.2/2.0/3.0、份额 0.40/0.35/0.25、max_hold 32 bar=8h、fee 5bps+slip 5bps）",
            "pairing_engine": "scripts/analysis/opt20261226/ab_pairing.py pair_positions（FULL OUTER JOIN，四格账，配对均值差+symbol|utc_day 簇 bootstrap n_boot=4000 seed=42；block_id 以 epoch day 等价分组）",
            "admin_32_endpoint": "entry 之后 ts>entry_time 的 32 根 15m bar（8h）；未自然闭合按第 32 根 close MTM 扣假设平仓双边 10bps 与未平份额建仓成本；主统计仅在双臂精确覆盖子集",
            "fixed_entry_bias_note": "固定入场配对仅重放出场规则，假设 symbol/side/entry_price/quantity/stop_pct 与入场信号不因出场规则改变（忽略资金占用、组合敞口、冷却/互斥开仓变化等一般均衡反馈）→【推论】离线偏差声明",
            "no_holm_confirmatory_rule": "本 JSON 不计算确认性 H1/H4/H5 Holm p_adj；所有反事实仅作离线描述与探索性证据",
        },
        "window": {
            "w_all_lo": W_ALL_LO, "w_all_lo_bjt": bjt_str(W_ALL_LO), "w_all_lo_utc": utc_str(W_ALL_LO),
            "prev_report_cutoff": PREV_REPORT_CUTOFF, "prev_report_cutoff_bjt": bjt_str(PREV_REPORT_CUTOFF),
            "cutoff_ts": CUTOFF_TS, "cutoff_bjt": bjt_str(CUTOFF_TS), "cutoff_utc": utc_str(CUTOFF_TS),
            "v2_restart_process_start_ts": V2_RESTART_PROCESS_START_TS, "v2_start_ts": V2_START_TS,
            "v2_start_bjt": bjt_str(V2_START_TS), "v2_start_utc": utc_str(V2_START_TS),
            "v2_end_ts": V2_END_TS, "v2_end_bjt": bjt_str(V2_END_TS),
            "v2_readout_ts": V2_READOUT_TS, "v2_readout_bjt": bjt_str(V2_READOUT_TS),
            "definitions": {k: {"lo": v["lo"], "hi": v["hi"], "label_bjt": v["label_bjt"], "cut": v["cut"],
                               "interpretation_tag": v["interpretation_tag"], "interpretation_note": v["interpretation_note"]}
                           for k, v in WIN_SPECS.items()},
        },
        "code_locations": CODE_LOCATIONS_EXPECTED,
        "data_quality": {
            "main_trade_load": trade_meta, "price_series_meta": px_meta,
        },
        "cross_checks": cross_checks,
        "w_all_exit_label_correction_summary": {
            "n_closed_w_all": len(w_rows),
            "raw_reason_counts": dict(sorted(collections.Counter(r["reason_raw"] for r in w_rows).items())),
            "corrected_reason_counts": dict(sorted(collections.Counter(r["corrected_reason"] for r in w_rows).items())),
            "mislabelled_be_as_initial_n": len(mislabelled),
            "mislabelled_be_as_initial_rows": [
                {"position_id": r["position_id"], "symbol": r["symbol"], "entry_time_bjt": r["entry_time_bjt"],
                 "net_pnl_full": r["net_pnl_full"], "final_stop_move_pct": r["final_stop_move_pct"], "anomaly_flags": r["anomaly_flags"]}
                for r in mislabelled
            ],
        },
        "simulator_vs_book_calibration": run_sim_calibration(win_details["W_all"]["positions_objs"], fut_bars_by_pid, series),
        "post_exit_by_window": by_window_paths,
        "winner_post_exit_w_all": winner_post_exit,
        "stop_post_exit_w_all": stop_post_exit,
        "counterfactual_scenarios_W_all": scenarios_w_all,
        "counterfactual_scenarios_V2_OOS_INTERIM": scenarios_v2_interim,
        "early_be_placebo": {
            FILL_ASSUMPTIONS[0]: {**placebo_primary, "real_mean_diff_ref": scenarios_w_all[f"H4_early_be_1r__{FILL_ASSUMPTIONS[0]}"]["mean_diff"],
                                  "mfe_mirage_descriptive_flag": bool(
                                      placebo_primary["placebo_mean_diff"] is not None
                                      and scenarios_w_all[f"H4_early_be_1r__{FILL_ASSUMPTIONS[0]}"]["mean_diff"] is not None
                                      and scenarios_w_all[f"H4_early_be_1r__{FILL_ASSUMPTIONS[0]}"]["mean_diff"] > 0
                                      and placebo_primary["placebo_mean_diff"] >= 0.5 * scenarios_w_all[f"H4_early_be_1r__{FILL_ASSUMPTIONS[0]}"]["mean_diff"]
                                  )},
            FILL_ASSUMPTIONS[1]: {**placebo_primary_second_fill, "real_mean_diff_ref": scenarios_w_all[f"H4_early_be_1r__{FILL_ASSUMPTIONS[1]}"]["mean_diff"],
                                  "mfe_mirage_descriptive_flag": bool(
                                      placebo_primary_second_fill["placebo_mean_diff"] is not None
                                      and scenarios_w_all[f"H4_early_be_1r__{FILL_ASSUMPTIONS[1]}"]["mean_diff"] is not None
                                      and scenarios_w_all[f"H4_early_be_1r__{FILL_ASSUMPTIONS[1]}"]["mean_diff"] > 0
                                      and placebo_primary_second_fill["placebo_mean_diff"] >= 0.5 * scenarios_w_all[f"H4_early_be_1r__{FILL_ASSUMPTIONS[1]}"]["mean_diff"]
                                  )},
        },
        # 主报告明细表直接用（全字段）
        "rows_W_all": w_rows,
        "rows_W_new": win_details["W_new"]["rows"],
        "rows_PRE_V2_OVERLAP": win_details["PRE_V2_OVERLAP"]["rows"],
        "rows_V2_OOS_INTERIM": win_details["V2_OOS_INTERIM"]["rows"],
    }


def main():
    import argparse
    ap = argparse.ArgumentParser(description="AI300 周度反事实路径探针（2026-12-26 至 2027-01-01 CUTOFF）")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--out", default=os.path.join(ROOT, "reports", "analysis", "weekly_20270101",
                                                  "counterfactual_20261226_20270101.json"))
    args = ap.parse_args()
    res = compute_counterfactual(os.path.abspath(args.root))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    text = json.dumps(res, ensure_ascii=False, indent=1, sort_keys=False, allow_nan=False)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(json.dumps({
        "out": os.path.abspath(args.out),
        "cutoff_ts": CUTOFF_TS, "cutoff_bjt": bjt_str(CUTOFF_TS),
        "w_all_n": len(res["rows_W_all"]),
        "w_new_n": len(res["rows_W_new"]),
        "w_all_net": f(sum(r["net_pnl_full"] for r in res["rows_W_all"]), 4),
        "mislabelled_be_as_initial_n": res["w_all_exit_label_correction_summary"]["mislabelled_be_as_initial_n"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
