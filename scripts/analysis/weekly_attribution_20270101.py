#!/usr/bin/env python
"""AI300 窗口盈亏归因离线复算（2026-12-26 00:00 BJT 至固定 CUTOFF 2027-01-01 15:15 BJT）。

离线只读复算：绝不调用 QuantDinger / 不连交易所 / 不下单 / 不重启进程 / 不修改生产代码、配置、日志或历史报告。
纪律与确定性：
- 只写 A-JSON（attribution_20261226_20270101.json）与成员报告（attribution_member_report.md）；
- CUTOFF、窗口边界、预注册 v2 时间戳均为写死常量（由 BJT/UTC 构造，禁运行时墙钟）；
- 追加型日志（paper_trades/decisions/gate_rejections/near_misses/runtime）均按硬编码 CUTOFF 过滤；
  会被后续同步覆写的易变 JSON 快照（2027-01-01 paper_equity/summary/health）采用已核实的 CUTOFF 快照常数，
  从而 VPS 继续产生并同步 CUTOFF 之后的新日志时，两次运行产物仍逐字节一致；
- 随机过程一律 seed=42、N_BOOT=4000、N_PERM=4000（与 weekly_20261226 一致）；
- 不计算确认性 H1/H4/H5 Holm p_adj，不宣布 GO / PASS / FALSIFIED；V2_OOS_INTERIM 全程标 INTERIM_MONITOR_NON_CONFIRMATORY。
"""
from __future__ import annotations

import argparse
import bisect
import collections
import datetime as dt
import glob
import hashlib
import json
import math
import os
import random
import re
import statistics as st
import subprocess
import sys
from statistics import NormalDist

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
_SCRIPT_DIR = os.path.join(ROOT, "scripts", "analysis")
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import weekly_counterfactual_20261226 as wcf  # noqa: E402
import weekly_counterfactual_20270101 as wc  # noqa: E402
import weekly_attribution_20261226 as wattr  # noqa: E402
import stat_tools as st_tools  # noqa: E402
from scripts.analysis.cost_headroom import cost_headroom  # noqa: E402
from scripts.analysis.opt20261226.ab_pairing import pair_positions  # noqa: E402
from src.observability.paper_trading import is_true_initial_stop_close  # noqa: E402

UTC = dt.timezone.utc
BJT = dt.timezone(dt.timedelta(hours=8))
SEED = 42
N_BOOT = 4000
N_PERM = 4000

W_ALL_LO = wc.W_ALL_LO
PREV_REPORT_CUTOFF = wc.PREV_REPORT_CUTOFF
CUTOFF_TS = wc.CUTOFF_TS
LOCKED_AT_TS = wc.LOCKED_AT_TS
V2_RESTART_PROCESS_START_TS = wc.V2_RESTART_PROCESS_START_TS
V2_START_TS = wc.V2_START_TS
V2_END_TS = wc.V2_END_TS
V2_READOUT_TS = wc.V2_READOUT_TS
W0_PREV_FULL = wc._mk_ts(2026, 12, 19, 0, 0, 0, BJT)
U_2027_01_01_UTC = wc._mk_ts(2027, 1, 1, 0, 0, 0, UTC)   # 1798761600 = 2027-01-01 08:00:00 BJT

# 已核实 CUTOFF 快照常数（快照时间 <= 2027-01-01 15:15:16 BJT；避免后续同步覆写导致重跑漂移）
PINNED_SUMMARY_CUTOFF = {
    "source_file": "logs/2027-01/2027-01-01/summary.json",
    "updated_at_epoch": 1798787716,
    "updated_at_bjt": "2027-01-01 15:15:16",
    "decision_counts": {"NO_TRADE": 8550, "WATCH": 1186, "PROBE": 15, "DIRECT": 7},
    "near_miss_count": 326,
    "gate_rejections_by_layer": {
        "direct": 26, "probe": 565, "budget": 45, "symbol_policy": 2229,
        "side_policy": 6506, "fib_policy": 948, "portfolio": 4, "other": 37,
    },
    "orders_submitted": 0,
    "data_health": "OK",
    "dry_run_assumptions_selected": {
        "effective_paper_exit_mode": "legacy",
        "main_ledger_exit_mode_guard": "LOCKED_TO_CONFIG",
        "lifecycle_caliber_version": "exit-reason-v2",
        "paper_ab_switch_state": {},
        "pool_external_position_management": {
            "enabled": True, "allow_open": False, "interface": "update_position_only",
            "external_symbols": [], "per_symbol": {},
        },
        "data_gate_version": "market-data-shadow-v1",
    },
}

PINNED_HEALTH_CUTOFF = {
    "source_file": "logs/2027-01/2027-01-01/health.json",
    "timestamp_epoch": 1798787715,
    "timestamp_bjt": "2027-01-01 15:15:15",
    "cost_state": "NOT_RUN", "cost_headroom": None,
    "cost_caliber": "ai300-cost-caliber-v2-20261220",
    "cost_caliber_hash": "db59af8274e3b10e6e70395bef4196fbd093bc45e5074dc81e017e6e94f2e33c",
    "cost_result_input_status": "NOT_PROVIDED", "strategy_verdict": "NOT_RUN",
    "n_trades": None, "n_clusters": None, "n_eff": None, "ci_lower": None, "ci_upper": None,
    "run_status": "running", "data_status": "OK", "config_sha256": None,
    "model_version": None, "exit_mode": None,
    "criterion_version": "ai300-criterion-v2-20261226", "criterion_rule_version": None,
    "criterion_hash": "9b3a17eff99c445b9669cd01b24603ba883ee286e2d39d1b3c6c9a97f4fa97c4",
    "orders_submitted": 0, "exchange_mutation_enabled": False,
    "market_data_health_shadow_pool_external": {
        "hard_gate_enabled": False, "n_external_open_symbols": 0,
        "status_counts": {}, "would_reject_symbols": [],
    },
}

BASELINE_1212 = {
    "source_json": "reports/analysis/restart_attribution_20261220.json",
    "window_bjt": "2026-12-12 19:03:22 起（12-12 重启后窗口）",
    "n": 43, "net": 0.25, "win_rate": 0.3023, "pf": 1.001,
    "gross": 60.65, "cost": 60.41, "ci95_mean": [-3.45, 4.42], "n_blocks": 31,
    "score_vs_pnl_rho": -0.031, "score_vs_pnl_p_perm": 0.842,
    "by_reason_n_sum": {"INITIAL_STOP_HIT": [16, -113.64], "COST_BREAKEVEN_TIMEOUT": [10, -51.62], "Q4_DEFENSIVE_EXIT": [5, -1.41]},
}


def r4(x, nd=4):
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return round(v, nd)


def sha256_file(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def find_line(relpath, needle, occurrence=1):
    """返回 needle 第 occurrence 次出现的 1-based 行号（动态核对行号真实有效）。"""
    path = os.path.join(ROOT, relpath)
    with open(path, encoding="utf-8") as fh:
        lines = fh.readlines()
    hits = [i + 1 for i, l in enumerate(lines) if needle in l]
    if len(hits) < occurrence:
        raise RuntimeError(f"未找到代码定位: {relpath} needle={needle!r} occurrence={occurrence}")
    ln = hits[occurrence - 1]
    return f"{relpath}:{ln}", lines[ln - 1].strip()[:160]


def ts_d(ts):
    return {"ts": int(ts), "bjt": wc.bjt_str(ts), "utc": wc.utc_str(ts)}


def block_id_of(symbol, entry_ts):
    day = dt.datetime.fromtimestamp(int(entry_ts), UTC).strftime("%Y-%m-%d")
    return f"{symbol}|{day}"


def pct_change_fmt(v):
    return None if v is None else round(float(v) * 100.0, 4)


# ---------------------------------------------------------------------------
# 聚合工具（直接消费 build_positions 或 C detail dict）
# ---------------------------------------------------------------------------


_EXACT_PNL = {}


def agg_pos_rows(rows, n_field=None, g_field="gross", c_field="cost"):
    n = len(rows)
    if n == 0:
        return {"n": 0, "wins": 0, "losses": 0, "flats": 0, "win_rate": None, "net": 0.0, "gross": 0.0, "cost": 0.0}
    # C detail 行单腿字段按 4 位小数四舍五入，聚合时统一回到 build_positions 未舍入精确值，保证 Σgross-Σcost=Σnet 精确闭合
    ex = [_EXACT_PNL[r["position_id"]] if ("corrected_reason" in r and r["position_id"] in _EXACT_PNL) else None for r in rows]
    nets = [e[0] if e else float(r[n_field or ("net_full" if "net_full" in r else "net_pnl_full")]) for r, e in zip(rows, ex)]
    gross_list = [e[1] if e else float(r[g_field]) for r, e in zip(rows, ex)]
    cost_list = [e[2] if e else float(r[c_field]) for r, e in zip(rows, ex)]
    w = [x for x in nets if x > 0]
    l = [x for x in nets if x < 0]
    fl = n - len(w) - len(l)
    gl = sum(w)
    gs = -sum(l)
    costs = sum(cost_list)
    gross = sum(gross_list)
    nots = [float(r.get("initial_notional") or 0.0) for r in rows]
    cor = []
    for r, nt, c_exact in zip(rows, nots, cost_list):
        sp = r.get("stop_pct")
        risk = nt * float(sp) if sp else 0.0
        cor.append((c_exact / risk) if risk > 0 else None)
    cor_ok = [x for x in cor if x is not None]
    pf = (gl / gs) if gs > 0 else None
    avg_w = st.mean(w) if w else None
    avg_l = st.mean(l) if l else None
    holds = [r["hold_h_bar"] for r in rows if r.get("hold_h_bar") is not None]
    out = {
        "n": n, "wins": len(w), "losses": len(l), "flats": fl,
        "win_rate": r4(len(w) / n, 6),
        "net": r4(sum(nets)), "net_exact": sum(nets),
        "gross": r4(gross, 6), "cost": r4(costs, 6), "cost_exact": costs, "gross_exact": gross,
        "entry_cost": r4(sum(float(r.get("entry_cost") if r.get("entry_cost") is not None else r.get("entry_cost_sum") or 0.0) for r in rows), 6),
        "exit_fee_plus_slip": r4(sum(float((r.get("exit_fee") or 0.0) + (r.get("exit_slip") or 0.0)) for r in rows)),
        "mean_net": r4(sum(nets) / n), "median_net": r4(st.median(nets)),
        "min_net": r4(min(nets)), "max_net": r4(max(nets)),
        "avg_win": r4(avg_w), "avg_loss": r4(avg_l),
        "pf": r4(pf), "pf_exact": pf, "payoff_ratio": r4(avg_w / abs(avg_l), 6) if (avg_w is not None and avg_l) else None,
        "cost_per_trade": r4(costs / n),
        "cost_share_of_gross_abs_pct": r4(costs / sum(abs(float(r[g_field])) for r in rows) * 100, 4) if sum(abs(float(r[g_field])) for r in rows) > 0 else None,
        "initial_notional_sum": r4(sum(nots)), "initial_notional_median": r4(st.median(nots), 2) if nots else None,
        "cost_pct_of_notional": r4(costs / sum(nots) * 100, 4) if sum(nots) > 0 else None,
        "aggregation_precision_note": "net/gross/cost 取未舍入持仓级精确值（gross/cost 展示保留 6 位小数），避免 C detail 4 位小数舍入求和漂移",
        "cost_over_risk_median": r4(st.median(cor_ok), 4) if cor_ok else None,
        "cost_over_risk_mean": r4(st.mean(cor_ok), 4) if cor_ok else None,
        "hold_h_mean": r4(st.mean(holds), 4) if holds else None,
        "hold_h_median": r4(st.median(holds), 4) if holds else None,
        "max_drawdown_closed_seq_usdt": r4(realized_mdd_usdt(rows), 4),
    }
    return out


def realized_mdd_usdt(rows):
    seq = sorted(rows, key=lambda r: (r.get("exit_recorded_at") or r.get("final_ts") or 0, r["position_id"]))
    cum = peak = mdd = 0.0
    for r in seq:
        cum += float(r.get("net_pnl_full", r.get("net_full", 0.0)))
        peak = max(peak, cum)
        mdd = max(mdd, peak - cum)
    return mdd


def group_detail(rows, keyfn):
    g = collections.defaultdict(list)
    for r in rows:
        g[str(keyfn(r))].append(r)
    out = {k: agg_pos_rows(v) for k, v in g.items()}
    return dict(sorted(out.items(), key=lambda kv: (kv[1]["net"], kv[0])))


def compact_rows_full(rows):
    """保留 MD 与离线复核所需的全字段明细（直接复用 C detail 全字段并排序稳定）。"""
    return rows


# ---------------------------------------------------------------------------
# 主计算
# ---------------------------------------------------------------------------


def compute(root=ROOT):
    root = os.path.normcase(os.path.abspath(root))
    m26_path = "logs/2026-12/2026-12-26/run_manifest-20261226T075216Z-b637ffb2.json"
    m24_path = "logs/2026-12/2026-12-24/run_manifest-20261224T220214Z-b637ffb2.json"
    m26 = json.load(open(os.path.join(root, m26_path), encoding="utf-8"))
    m24 = json.load(open(os.path.join(root, m24_path), encoding="utf-8"))
    rc = m26["resolved_config"]
    cfg_path = "configs/entry_chain.dry_run_regime_shadow.json"
    cfg_raw_sha = sha256_file(os.path.join(root, cfg_path))
    cfg_lf_sha = hashlib.sha256(open(os.path.join(root, cfg_path), "rb").read().replace(b"\r\n", b"\n")).hexdigest()

    prereg_json_path = "docs/plans/ai300_oos_prereg_v2.json"
    prereg = json.load(open(os.path.join(root, prereg_json_path), encoding="utf-8"))
    prereg_copy = {k: v for k, v in prereg.items() if k != "prereg_hash"}
    prereg_hash_recalc = hashlib.sha256(
        json.dumps(prereg_copy, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    # 若分隔符/ensure_ascii 约定不同，尝试默认分隔符以核对（两种都报告，实测匹配值写入）
    prereg_hash_alt = hashlib.sha256(
        json.dumps(prereg_copy, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()

    # 代码定位（动态行号核验）
    code_loc = {}
    needles = [
        ("MAIN_LEDGER_EXIT_MODE_GUARD", "scripts/run_live_dry_run.py", 'MAIN_LEDGER_EXIT_MODE_GUARD = "LOCKED_TO_CONFIG"', 1),
        ("pool_external_call", "scripts/run_live_dry_run.py", "pool_external_audit = update_pool_external_positions(", 1),
        ("decision_controls_apply", "scripts/run_live_dry_run.py", "decision = apply_dry_run_decision_controls(", 1),
        ("decision_controls_fn", "scripts/run_live_dry_run.py", "def apply_dry_run_decision_controls(", 1),
        ("decision_model_version_set", "scripts/run_live_dry_run.py", 'decision_payload["model_version"] = f"entry-chain-vps-dry-run:', 1),
        ("R00_hot_reset_if", "scripts/run_live_dry_run.py", "if paper.exit_config.mode != config.paper_exit_mode:", 1),
        ("paper_exit_config_def", "scripts/run_live_dry_run.py", "def paper_exit_config(", 1),
        ("ab_ledgers_def", "scripts/run_live_dry_run.py", "def build_paper_exit_ab_ledgers(", 1),
        ("pool_external_def", "scripts/run_live_dry_run.py", "def update_pool_external_positions(", 1),
        ("effective_mode_fn", "scripts/run_live_dry_run.py", "def effective_paper_exit_mode(", 1),
        ("auto_switch_fn", "scripts/run_live_dry_run.py", "def maybe_update_paper_ab_auto_switch(", 1),
        ("cooldown_post_def", "scripts/run_live_dry_run.py", "def _post_initial_stop_cooldown_active(", 1),
        ("cooldown_roll_def", "scripts/run_live_dry_run.py", "def _rolling_initial_stop_cooldown_active(", 1),
        ("circuit_port_def", "scripts/run_live_dry_run.py", "def _portfolio_consecutive_stop_circuit_active(", 1),
        ("circuit_daily_def", "scripts/run_live_dry_run.py", "def _portfolio_daily_loss_circuit_active(", 1),
        ("is_true_initial_stop_def", "src/observability/paper_trading.py", "def is_true_initial_stop_close(", 1),
        ("is_true_v1_fallback", "src/observability/paper_trading.py", 'return row.get("reason") == "INITIAL_STOP_HIT"', 1),
        ("open_cost_init", "src/observability/paper_trading.py", "realized_pnl=-(fee(notional, FEE_BPS) + fee(notional, SLIPPAGE_BPS)),", 1),
        ("open_realized_add", "src/observability/paper_trading.py", "self.realized_pnl += position.realized_pnl", 1),
        ("close_net_def", "src/observability/paper_trading.py", "net = gross - exit_fee - exit_slippage", 1),
        ("close_realized_add", "src/observability/paper_trading.py", "self.realized_pnl += net", 1),
        ("provenance_reason_rule", "src/observability/paper_trading.py", 'reason = "INITIAL_STOP_HIT" if prov == "INITIAL" else "BREAKEVEN_STOP_HIT"', 1),
        ("early_be_default", "src/observability/paper_trading.py", "early_breakeven_enabled: bool = False", 1),
        ("enforce_ledger_default", "src/observability/paper_trading.py", "enforce_ledger_exit_mode: bool = False", 1),
        ("auto_switch_shadow_only", "scripts/run_live_dry_run.py", '"scope": "shadow_only"', 1),
        ("auto_switch_main_ledger_applied_false", "scripts/run_live_dry_run.py", '"main_ledger_applied": False', 1),
        ("prov_v2_default", "src/observability/paper_trading.py", "provenance_v2_enabled: bool = True", 1),
        ("pos_exit_config_def", "src/observability/paper_trading.py", "def _position_exit_config(", 1),
        ("recent_closed_trades_def", "src/observability/paper_trading.py", "def recent_closed_trades(", 1),
        ("realized_restore", "src/observability/paper_trading.py", 'self.realized_pnl = float(data.get("realized_pnl") or 0.0)', 1),
        ("read_trade_events_def", "src/observability/paper_trading.py", "def _read_trade_events(", 1),
        ("funding_not_recorded", "src/observability/cost_caliber.py", "FUNDING_RATE_VERSION", 1),
        ("cost_headroom_classify_def", "scripts/analysis/cost_headroom.py", "def classify_cost_headroom(", 1),
        ("cost_headroom_signed_formula", "scripts/analysis/cost_headroom.py", "signed = mean / cost", 1),
        ("cost_headroom_criterion_ver", "scripts/analysis/cost_headroom.py", '"criterion_rule_version": COST_CRITERION_RULE_VERSION', 1),
        ("exit_sim_simulate_def", "scripts/analysis/opt20261226/exit_sim.py", "def simulate_exit(", 1),
        # I-2 陈旧缓存回退 / lean warmup / data_health 局部变量 / 影子字段落盘链路
        ("lean_warmup_none", "src/observability/decision_audit.py", 'payload["warmup"] = None', 1),
        ("lean_warmup_keep_first_comment", "src/observability/decision_audit.py", "首行保留完整 warmup，其余写 null", 1),
        ("lean_warmup_written_set", "src/observability/decision_audit.py", "self._warmup_written = True", 1),
        ("lean_warmup_written_init_false", "src/observability/decision_audit.py", "self._warmup_written = False", 1),
        ("decision_writer_recreate_day", "scripts/run_live_dry_run.py", "audit = DecisionAuditWriter(", 1),
        ("warmup_state_static_init", "scripts/run_live_dry_run.py", "warmup_state = warmup_symbols(", 1),
        ("data_health_reset_cycle", "scripts/run_live_dry_run.py", 'data_health = "OK"', 2),
        ("data_health_sticky_in_cycle", "scripts/run_live_dry_run.py", "data_health = result.data_health", 1),
        ("write_health_call_cycle", "scripts/run_live_dry_run.py", "            write_health(", 1),
        ("write_summary_data_health_call", "scripts/run_live_dry_run.py", 'write_summary(output_dir / "summary.json"', 1),
        ("build_context_warmup_arg", "scripts/run_live_dry_run.py", "warmup_state.get(symbol)", 1),
        ("context_health_to_data_health", "scripts/run_live_dry_run.py", "data_health = context_health", 1),
        ("main_payload_warmup_assign", "scripts/run_live_dry_run.py", 'decision_payload["warmup"] = debug.get("warmup", {})', 1),
        ("main_payload_kline_assign", "scripts/run_live_dry_run.py", 'decision_payload["kline"] = debug.get("kline", {})', 1),
        ("q1_green_enrich_call", "scripts/run_live_dry_run.py", "enrich_decision_payload(", 1),
        ("q1_policy_enrich_call", "scripts/run_live_dry_run.py", "enrich_decision_payload(", 2),
        ("enrich_fn_def", "scripts/run_live_dry_run.py", "def enrich_decision_payload(", 1),
        ("enrich_shadow_copy", "scripts/run_live_dry_run.py", 'enriched["market_data_health_shadow"] = debug["market_data_health_shadow"]', 1),
        ("context_fallback_public_market", "scripts/run_live_dry_run.py", "public_market_context(symbol, timestamp, warmup_history, config)", 1),
        ("context_fallback_flag_set", "scripts/run_live_dry_run.py", 'debug["warmup"]["cache_fallback"] = True', 1),
        ("context_fallback_error_set", "scripts/run_live_dry_run.py", 'debug["warmup"]["error"] = exc.__class__.__name__', 1),
        ("context_fallback_shadow_set", "scripts/run_live_dry_run.py", "cache_fallback=True,", 1),
        ("context_fallback_degraded_ret", "scripts/run_live_dry_run.py", 'return context, "DEGRADED", debug', 1),
        ("health_data_health_field", "scripts/run_live_dry_run.py", '"data_health": data_health,', 1),
        ("health_data_status_field", "scripts/run_live_dry_run.py", '"data_status": "OK" if str(data_health).upper() == "OK" else str(data_health)', 1),
        ("health_consecutive_green_init_zero", "scripts/run_live_dry_run.py", "    prev_consecutive_green = 0", 1),
        ("health_consecutive_green_prev_read", "scripts/run_live_dry_run.py", 'prev_consecutive_green = int(prev.get("consecutive_green_count") or 0)', 1),
        ("health_consecutive_green_count_write", "scripts/run_live_dry_run.py", '"consecutive_green_count": prev_consecutive_green + 1,', 1),
        ("pool_shadow_summary_def", "scripts/run_live_dry_run.py", '"market_data_health_shadow_pool_external": {', 1),
        ("pool_symbols_shadow_location", "scripts/run_live_dry_run.py", "pool_symbols_shadow_location", 1),
        # M-7 冷却/熔断谓词锚点与 PAPER_CLOSE 过滤
        ("cooldown_latest_stop_ts_bar_ts", "scripts/run_live_dry_run.py", 'latest_stop_ts = max(int(row.get("timestamp") or 0) for row in stops)', 1),
        ("recent_closed_only_close_events", "src/observability/paper_trading.py", 'if row.get("event") != "PAPER_CLOSE":', 1),
        ("recent_closed_all_only_close_events", "src/observability/paper_trading.py", 'if row.get("event") != "PAPER_CLOSE":', 2),
        ("daily_circuit_position_realized_sum", "scripts/run_live_dry_run.py", 'realized += float(row.get("position_realized_pnl") or row.get("net_pnl") or 0.0)', 1),
        # M-2 止损变体主 fill 与 min/max stop 截断（只读核对 C 脚本与 exit_sim 行号，不改 C）
        ("stop_variant_loop_c", "scripts/analysis/weekly_counterfactual_20270101.py", 'for mult, label in ((0.75, "stop_tight_0_75x"), (1.25, "stop_wide_1_25x")):', 1),
        ("stop_variant_fill_fa0_c", "scripts/analysis/weekly_counterfactual_20270101.py", '"legacy", FILL_ASSUMPTIONS[0]', 1),
        ("stop_min_max_clamp_c", "scripts/analysis/weekly_counterfactual_20270101.py", "sp_c = max(min_stop, min(max_stop, sp0 * candidate_stop_mult))", 1),
        ("exit_sim_fill_stop_price", "scripts/analysis/opt20261226/exit_sim.py", "fill_p = stop_price", 1),
        ("exit_sim_paper_stop_comment", "scripts/analysis/opt20261226/exit_sim.py", "纸面口径：先判旧止损再判 TP，成交价恒为 stop_price", 1),
    ]
    for key, rel, nd, occ in needles:
        loc, txt = find_line(rel, nd, occ)
        code_loc[key] = {"ref": loc, "snippet": txt}
    with open(os.path.join(ROOT, "scripts/run_live_dry_run.py"), encoding="utf-8") as _fh:
        _rt_lines = _fh.readlines()
    _fb_ref_ln = int(code_loc["context_fallback_public_market"]["ref"].rsplit(":", 1)[1])
    _except_ln = next(i for i in range(_fb_ref_ln - 1, _fb_ref_ln - 12, -1) if "except Exception as exc:" in _rt_lines[i - 1])
    code_loc["context_fallback_except"] = {"ref": f"scripts/run_live_dry_run.py:{_except_ln}", "snippet": _rt_lines[_except_ln - 1].strip()[:160]}
    _wh_ln = int(code_loc["write_health_call_cycle"]["ref"].rsplit(":", 1)[1])
    _wh_arg_ln = next(i for i in range(_wh_ln, _wh_ln + 12) if _rt_lines[i - 1].strip() == "data_health,")
    code_loc["write_health_data_health_arg"] = {"ref": f"scripts/run_live_dry_run.py:{_wh_arg_ln}", "snippet": _rt_lines[_wh_arg_ln - 1].strip()[:160]}

    # 账本加载（主账本按 load_main_trades_filtered 规则；C detail 行重算并交叉核对 C-JSON）
    ded_main, main_tr_meta = wc.load_main_trades_filtered(root, CUTOFF_TS)
    pos_main = wcf.build_positions(ded_main)
    _EXACT_PNL.clear()
    _EXACT_PNL.update({p["position_id"]: (float(p["net_full"]), float(p["gross"]), float(p["cost"])) for p in pos_main})
    open_map = wc.build_open_row_map(ded_main)
    close_map = wc.build_close_row_map(ded_main)
    series, px_meta = wc.load_ohlc_series(root, start_day="2026-12-24", cutoff_ts=CUTOFF_TS)
    pool_pre = set(m24["resolved_symbols"])
    pool_post = set(m26["resolved_symbols"])

    cjson_path = os.path.join(root, "reports", "analysis", "weekly_20270101", "counterfactual_20261226_20270101.json")
    cj = json.load(open(cjson_path, encoding="utf-8"))
    cj_rows_w_all = {r["position_id"]: r for r in cj["rows_W_all"]}

    window_pos_objs = collections.OrderedDict()
    window_details = collections.OrderedDict()
    for wname, spec in wc.WIN_SPECS.items():
        coh = sorted([p for p in pos_main if p["closed"] and wc.in_win(p["entry_time"], spec)], key=lambda x: (x["entry_time"], x["position_id"]))
        rows = []
        for p in coh:
            if p["position_id"] in cj_rows_w_all and wname == "W_all":
                rows.append(cj_rows_w_all[p["position_id"]])
            else:
                row, _ = wc.make_position_detail(
                    p, open_map.get(p["position_id"]), close_map.get(p["position_id"]), ded_main,
                    pool_pre, pool_post, V2_RESTART_PROCESS_START_TS, series.get(p["symbol"]),
                )
                rows.append(row)
        window_pos_objs[wname] = coh
        window_details[wname] = rows

    # Cohort legs ledger_id 纯度检查
    w_all_pids = {p["position_id"] for p in window_pos_objs["W_all"]}
    cohort_leg_lids = collections.Counter(str(r.get("ledger_id")) for r in ded_main if r.get("position_id") in w_all_pids)
    w_new_pids = {p["position_id"] for p in window_pos_objs["W_new"]}

    # ---- 窗口绩效、bootstrap、cost_headroom v2、funding 压力、成本闭合、score ----
    specs_for_stats = collections.OrderedDict(wc.WIN_SPECS)
    specs_for_stats["W_full_prev"] = {"lo": W0_PREV_FULL, "hi": PREV_REPORT_CUTOFF, "interpretation_tag": "PREV_REPORT_BASELINE", "label_bjt": "[2026-12-19 00:00:00, 2026-12-26 12:00:22) BJT"}

    windows_stats_out = collections.OrderedDict()
    cost_headroom_out = collections.OrderedDict()
    score_out = collections.OrderedDict()

    for wname, spec in specs_for_stats.items():
        coh = [p for p in pos_main if p["closed"] and p["entry_time"] is not None and spec["lo"] <= p["entry_time"] < spec["hi"]]
        coh = sorted(coh, key=lambda x: (x["entry_time"], x["position_id"]))
        drows = window_details[wname] if wname in window_details else [
            wc.make_position_detail(p, open_map.get(p["position_id"]), close_map.get(p["position_id"]), ded_main,
                                    pool_pre, pool_post, V2_RESTART_PROCESS_START_TS, series.get(p["symbol"]))[0]
            for p in coh
        ]
        base = agg_pos_rows(drows)
        base["label_bjt"] = spec.get("label_bjt")
        base["interpretation_tag"] = spec.get("interpretation_tag")
        base["net_over_initial_equity_10000_pct"] = r4(base.get("net", 0.0) / 10000.0 * 100.0, 4) if coh else None
        nets = [float(p["net_full"]) for p in coh]
        bids = [block_id_of(p["symbol"], p["entry_time"]) for p in coh]
        boot = st_tools.block_bootstrap(nets, bids, n_boot=N_BOOT, seed=SEED, alpha=0.05)
        sizes = collections.Counter(bids).values()
        n_eff_kish = st_tools.effective_sample_size(list(sizes))
        base["bootstrap"] = {
            "n": boot["n"], "n_blocks": boot["n_blocks"], "n_boot": boot["n_boot"], "seed": SEED, "alpha": 0.05,
            "block_key": "symbol|utc_day（按 entry_time 的 UTC 日期）", "n_eff_kish": r4(n_eff_kish, 2),
            "mean_net_point": r4(boot["mean"]["point"]), "mean_net_ci_low": r4(boot["mean"]["ci_low"]), "mean_net_ci_high": r4(boot["mean"]["ci_high"]),
            "pf_point": r4(boot["pf"]["point"]), "pf_ci_low": r4(boot["pf"]["ci_low"]), "pf_ci_high": r4(boot["pf"]["ci_high"]), "skipped_pf": boot["skipped_pf"],
        }
        # 净值与回撤（期末主账本 equity 快照另见 ledger_closure；此处为 cohort 已平仓累计曲线）
        peak_eq = 10000.0
        min_closed_eq = 10000.0
        cum = 0.0
        for p in sorted(coh, key=lambda x: (x["final_ts"] or 0, x["position_id"])):
            cum += p["net_full"]
            min_closed_eq = min(min_closed_eq, 10000.0 + cum)
            peak_eq = max(peak_eq, 10000.0 + cum)
        base["cohort_closed_curve"] = {
            "final_cum_net_usdt": r4(cum), "min_closed_equity_if_start_10000": r4(min_closed_eq),
            "closed_seq_max_drawdown_usdt": r4(realized_mdd_usdt(drows)),
            "closed_seq_max_drawdown_pct_of_10000": r4(realized_mdd_usdt(drows) / 100.0, 4),
        }
        base["gross_positive_net_nonpositive_rows"] = [
            {"position_id": r["position_id"], "symbol": r["symbol"], "gross": r["gross"], "cost": r["cost"], "net_pnl_full": r["net_pnl_full"], "corrected_reason": r["corrected_reason"]}
            for r in drows if float(r["gross"]) > 0 and float(r["net_pnl_full"]) <= 0
        ]
        windows_stats_out[wname] = base

        # 成本闭合（行级 assert_cost_closed + 持仓级残差）
        pids = {p["position_id"] for p in coh}
        exit_legs = [t for t in ded_main if t.get("position_id") in pids and t.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE")]
        acc = st_tools.assert_cost_closed(exit_legs, tol=1e-6)
        res_rows = [{"position_id": p["position_id"], "closure_residual": p["closure_residual"]} for p in coh if abs(p["closure_residual"]) > 0.0]
        closure_info = {
            "formula": "cost = Σ_{PAPER_CLOSE + PAPER_REDUCE 腿}(entry_cost + fee + slippage)（entry_cost 为按平仓比例摊分的建仓成本，每腿独立含其份额，不重复计）",
            "assert_cost_closed_tol": 1e-6, "assert_cost_closed_passed": True, "assert_cost_closed_result": {k: (r4(v, 12) if isinstance(v, float) else v) for k, v in acc.items()},
            "residual_summary": r4(sum(float(p["gross"]) - float(p["cost"]) - float(p["net_full"]) for p in coh), 12),
            "max_abs_position_residual": max([abs(float(p["closure_residual"])) for p in coh], default=0.0),
            "nonzero_exact_float_residual_positions_count": len(res_rows),
            "nonzero_exact_float_residual_examples": res_rows[:5],
            "margin_pnl_used": False, "margin_pnl_status_in_paper_summary": "deprecated_leverage_double_count",
        }
        windows_stats_out[wname]["closure"] = closure_info

        # cost_headroom v2 纯函数（资金费三种口径）
        def mk_ch_rows(stress=False):
            rr = []
            n_cross_pos = 0
            n_bounds = 0
            for p in coh:
                nt = float(p["initial_notional"] or 0.0)
                extra = 0.0
                if stress:
                    et = int(p["entry_time"])
                    xt = int(p["final_kline_ts"] or p["final_ts"] or et)
                    first_b = ((et // 28800) + 1) * 28800
                    bounds = list(range(first_b, xt + 1, 28800))
                    n_bounds += len(bounds)
                    if bounds:
                        n_cross_pos += 1
                    extra = nt * 0.0003 * len(bounds)
                rr.append({
                    "position_id": p["position_id"], "symbol": p["symbol"], "entry_time": int(p["entry_time"]),
                    "net": float(p["net_full"]) - extra, "cost": float(p["cost"]) + extra, "cost_missing": False,
                    "block_id": block_id_of(p["symbol"], p["entry_time"]),
                })
            return rr, n_cross_pos, n_bounds

        ch_variants = collections.OrderedDict()
        for tag, fr, fs, st_flag in (
            ("book_no_funding_gate", False, None, False),
            ("funding_required_UNKNOWN", True, "UNKNOWN", False),
            ("funding_stress_3bps_per_8h_boundary", True, "STRESS_BOUND_OK", True),
        ):
            rr, ncp, nbd = mk_ch_rows(st_flag)
            ch = cost_headroom(rr, n_boot=N_BOOT, seed=SEED, funding_required=fr, funding_status=fs)
            ch_variants[tag] = {
                "status": ch["status"], "reason_code": ch["reason_code"], "status_reason": ch["status_reason"], "passes": ch["passes"],
                "criterion_rule_version": ch["criterion_rule_version"], "criterion_hash": ch["criterion_hash"], "criterion_version": ch["criterion_version"],
                "cost_headroom": ch["cost_headroom"], "signed_headroom": r4(ch["signed_headroom"], 6), "signed_headroom_exact": ch["signed_headroom"],
                "abs_cost_ratio_diagnostic_only": r4(ch["abs_cost_ratio_diagnostic"], 6), "abs_ratio_usage_note": "仅诊断，绝不参与 PASS/readiness/LIVE",
                "expectancy_per_trade": {k: (r4(v, 6) if isinstance(v, float) else v) for k, v in ch["expectancy_per_trade"].items()},
                "round_trip_cost_per_trade": r4(ch["round_trip_cost_per_trade"], 6),
                "mde": r4(ch["mde"], 4), "n_eff": r4(ch["n_eff"], 4), "min_blocks": ch["min_blocks"], "target_effect": ch["target_effect"], "threshold_min_headroom": ch["threshold"],
                "stress_positions_crossing_8h_boundary": ncp if st_flag else 0,
                "stress_8h_boundaries_crossed_total": nbd if st_flag else 0,
                "stress_extra_cost_sum_usdt": None,
            }
            # 显式算压力额外成本合计（避免引用错位）
            if st_flag:
                base_cost_sum = sum(float(p["cost"]) for p in coh)
                ch_variants[tag]["stress_extra_cost_sum_usdt"] = r4(sum(x["cost"] for x in rr) - base_cost_sum, 4)
        ch_variants["interpretation_note"] = (
            "纯函数离线复算（classify_cost_headroom 行 :114-230，有符号 cost-sign-rule-v2-20261226）；旧版 abs() 公式已废弃，不沿用。"
            + ("【INTERIM_MONITOR_NON_CONFIRMATORY】该窗口为未到期 v2 OOS 中段，本结果仅为非确认性中期描述性读数，禁止作为确认性 H1 结论、禁止宣布 GO/PASS/FALSIFIED、禁止直接据此改参。"
               if wname == "V2_OOS_INTERIM" else "描述性窗口读数，非 v2 正式确认性读数。")
        )
        cost_headroom_out[wname] = ch_variants

        # Score 信息量（corr_bundle 复用上周口径 + 簇 bootstrap rho CI）
        def corr_for(xs_key, ys_key, label):
            pairs = [(float(r[xs_key]), float(r[ys_key]), block_id_of(r["symbol"], r["entry_time"])) for r in drows if r.get(xs_key) is not None and r.get(ys_key) is not None]
            if len(pairs) < 3:
                return {"n": len(pairs), "note": "有效样本 <3，Spearman 无定义"}
            xs = [p[0] for p in pairs]
            ys = [p[1] for p in pairs]
            bl = [p[2] for p in pairs]
            cb = wattr.corr_bundle(xs, ys, bl, seed=SEED, n_perm=N_PERM)
            # 簇 bootstrap Spearman CI（自实现，保持块结构）
            bmap = collections.defaultdict(list)
            for x, y, b in zip(xs, ys, bl):
                bmap[b].append((x, y))
            keys_b = sorted(bmap)
            rng = random.Random(SEED)
            rhos = []
            for _ in range(N_BOOT):
                draw = [rng.choice(keys_b) for _ in keys_b]
                sx, sy = [], []
                for k in draw:
                    for a, b in bmap[k]:
                        sx.append(a)
                        sy.append(b)
                rr_s, _ = st_tools.spearman(sx, sy)
                if not math.isnan(rr_s):
                    rhos.append(rr_s)
            rhos.sort()
            ci_lo = st_tools._percentile(rhos, 0.025) if rhos else None
            ci_hi = st_tools._percentile(rhos, 0.975) if rhos else None
            rho_v = cb["rho"]
            ci_cross = (ci_lo is not None and ci_hi is not None and ci_lo <= 0 <= ci_hi)
            return {
                "label": label, **cb,
                "rho_cluster_bootstrap_ci95": [r4(ci_lo, 4), r4(ci_hi, 4)], "rho_ci_crosses_zero": bool(ci_cross),
                "cluster_bootstrap_spec": {"n_boot": N_BOOT, "seed": SEED, "block_key": "symbol|utc_day", "note": "按簇整块重抽后计算 Spearman"},
                "can_reject_zero_information_null": bool(cb.get("p_cluster_perm") is not None and cb["p_cluster_perm"] < 0.05 and not ci_cross),
                "direction_point_estimate": ("正" if (rho_v or 0) > 0 else ("负" if (rho_v or 0) < 0 else "零")),
                "interpretation": ("未拒绝零信息原假设（p_cluster_perm>=0.05 且簇 bootstrap CI 跨 0）；同时注意功效有限，未显著不等于数学上证明 rho=0"
                                   if not (cb.get("p_cluster_perm") is not None and cb["p_cluster_perm"] < 0.05 and not ci_cross)
                                   else "簇置换 p<0.05 且 CI 不跨 0（仅描述性统计结论，仍非 v2 确认性 H 族成员）"),
            }

        score_out[wname] = {
            "interpretation_tag": spec.get("interpretation_tag", "DESCRIPTIVE"),
            "score_vs_net_full": corr_for("score", "net_pnl_full", "score_vs_net_full"),
            "score_vs_realized_r": corr_for("score", "r_multiple", "score_vs_realized_r"),
            "hold_mfe_vs_realized_r": corr_for("mfe_r_book", "r_multiple", "hold_mfe_vs_realized_r"),
        }

    # ---- 上期对账与重叠段 ----
    prev_a = json.load(open(os.path.join(root, "reports/analysis/weekly_20261226/attribution_20261219_20261226.json"), encoding="utf-8"))
    prev_wf = prev_a["windows_analysis"]["W_full"]
    prev_coh_objs = [p for p in pos_main if p["closed"] and p["entry_time"] is not None and W0_PREV_FULL <= p["entry_time"] <= PREV_REPORT_CUTOFF]
    prev_pre_1226 = [p for p in prev_coh_objs if p["entry_time"] < W_ALL_LO]
    overlap_objs = window_pos_objs["OVERLAP_1226_PREV_CUTOFF"]
    prev_all_list = prev_wf["all_positions"]
    prev_map_by_pid = {r["position_id"]: r for r in prev_all_list}
    overlap_prev_rows = []
    for p in overlap_objs:
        pr = prev_map_by_pid.get(p["position_id"]) or {}
        pr_net = pr.get("net") if pr.get("net") is not None else pr.get("net_full") if "net_full" in pr else pr.get("net_pnl_full")
        overlap_prev_rows.append({
            "position_id": p["position_id"], "symbol": p["symbol"], "side": p["side"], "channel": p["channel"],
            "entry_time_bjt": wc.bjt_str(p["entry_time"]), "exit_reason": p["final_reason"],
            "exit_mode": p["exit_mode"], "net_full": r4(p["net_full"]), "prev_report_net": pr_net,
            "net_diff_vs_prev_report": r4(p["net_full"] - float(pr_net), 8) if pr_net is not None else None,
        })
    prev_incl_hi_objs = [p for p in pos_main if p["closed"] and p["entry_time"] is not None and W0_PREV_FULL <= p["entry_time"] <= PREV_REPORT_CUTOFF]
    recon = {
        "prev_report_file": "reports/analysis/weekly_20261226/attribution_20261219_20261226.json",
        "prev_W_full_recomputed_incl_hi": {"n": len(prev_incl_hi_objs), "net": r4(sum(p["net_full"] for p in prev_incl_hi_objs)),
                                           "prev_published_n": prev_wf["overall"]["n"], "prev_published_net": prev_wf["overall"]["net"]},
        "prev_W_full_pre_1226_positions": {"n": len(prev_pre_1226), "net": r4(sum(p["net_full"] for p in prev_pre_1226))},
        "overlap_1226_00_to_120022": {"n": len(overlap_objs), "net": r4(sum(p["net_full"] for p in overlap_objs)),
                                      "gross": r4(sum(p["gross"] for p in overlap_objs)), "cost": r4(sum(p["cost"] for p in overlap_objs)),
                                      "rows": overlap_prev_rows},
        "additivity_check": {
            "W_new_plus_overlap_n": len(window_pos_objs["W_new"]) + len(overlap_objs),
            "W_all_n": len(window_pos_objs["W_all"]),
            "W_new_plus_overlap_net": r4(sum(p["net_full"] for p in window_pos_objs["W_new"]) + sum(p["net_full"] for p in overlap_objs), 8),
            "W_all_net": r4(sum(p["net_full"] for p in window_pos_objs["W_all"]), 8),
            "net_diff_exact": (sum(p["net_full"] for p in window_pos_objs["W_new"]) + sum(p["net_full"] for p in overlap_objs)) - sum(p["net_full"] for p in window_pos_objs["W_all"]),
        },
        "bridge_from_prev_W_full_to_W_all": (
            f"上期 W_full n={len(prev_incl_hi_objs)} 净 {sum(p['net_full'] for p in prev_incl_hi_objs):.4f} = 12-26 00:00 前开仓 {len(prev_pre_1226)} 笔（净 {sum(p['net_full'] for p in prev_pre_1226):.4f}）"
            f" + 重叠段 {len(overlap_objs)} 笔（净 {sum(p['net_full'] for p in overlap_objs):.4f}）；本期 W_all 剔除前 24 笔、保留重叠 2 笔并加入 W_new {len(window_pos_objs['W_new'])} 笔 → n={len(window_pos_objs['W_all'])}、净 {sum(p['net_full'] for p in window_pos_objs['W_all']):.4f}。"
        ),
        "S1_S2_S3_and_W_full_prereg_boundaries": prereg["historical_windows_interpretation_boundaries"],
        "segment_mapping_note": "S3 右端点为上期 CUTOFF（12-26 12:00:22 BJT，含端点闭区间写法见 prereg）；PRE_V2_OVERLAP 为 [12-26 00:00, v2_start 16:00:00 BJT) 左闭右开，横跨 S3 尾部、12:00:22 上期切点与 15:52:16 BJT process_start 重启点，三段均非独立确认性 OOS。",
    }

    # ---- Section 1 运行与规则稳定性 ----
    days_scan = [f"2026-12-{d}" for d in range(25, 32)] + ["2027-01-01"]
    ps_hits = []
    runtime_files = []
    runtime_cycle_ts = []
    for d in days_scan:
        ym = d[:7]
        for p in sorted(glob.glob(os.path.join(root, "logs", ym, d, "runtime.out*.log"))):
            rel_p = os.path.relpath(p, root).replace("\\", "/")
            file_pre_cutoff = False
            with open(p, encoding="utf-8", errors="ignore") as fh:
                for i, line in enumerate(fh, 1):
                    if "process_start" in line:
                        m = re.search(r"process_start @ (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC", line)
                        if m:
                            ts = int(dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp())
                            ps_hits.append({"file": rel_p, "line": i, "ts": ts, "bjt": wc.bjt_str(ts), "utc": wc.utc_str(ts), "text": line.strip()[:180]})
                            if ts < CUTOFF_TS:
                                file_pre_cutoff = True
                    m2 = re.search(r"=== AI300_DRY_RUN cycle (\d+) @ (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC ===", line)
                    if m2:
                        cts = int(dt.datetime.strptime(m2.group(2), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp())
                        if cts < CUTOFF_TS:
                            file_pre_cutoff = True
                        if W_ALL_LO <= cts < CUTOFF_TS:
                            runtime_cycle_ts.append((cts, int(m2.group(1)), f"{rel_p}:{i}"))
            if file_pre_cutoff:
                runtime_files.append(rel_p)
    runtime_cycle_ts = sorted(set((t, n, f) for t, n, f in runtime_cycle_ts))
    # 精确正则扫 runtime（遇到 >= CUTOFF 的 cycle 即停止后续行计数，保证后续追加日志不影响结果）
    rt_patterns = {
        "Traceback": re.compile(r"Traceback \(most recent call last\)"),
        "HTTP_4xx_5xx": re.compile(r"(?:HTTP|status(?:_code)?)[=:\s]+(?:429|500|502|503|504)\b", re.I),
        "WARN_word": re.compile(r"\bWARN(?:ING)?\b"),
        "ERROR_word": re.compile(r"\bERROR\b"),
        "POSITION_STALE_OR_stale_pos": re.compile(r"POSITION_MARK_STALE|stale=[1-9]"),
        "exit_mode_reset_warn": re.compile(r"exit_mode reset to config"),
        "websocket_error_reconnect": re.compile(r"(?:websocket|WebSocket).*(?:error|reconnect|closed|fail)", re.I),
        "Timeout_or_timeout_err": re.compile(r"TimeoutError|\bReadTimeout\b|\bConnectTimeout\b"),
    }
    rt_counts = collections.Counter()
    rt_samples = collections.defaultdict(list)
    orders_lines = 0
    orders_nonzero_lines = 0
    for d in days_scan:
        ym = d[:7]
        for p in sorted(glob.glob(os.path.join(root, "logs", ym, d, "runtime.out*.log"))):
            rel_p = os.path.relpath(p, root).replace("\\", "/")
            cur_cycle_ts = W_ALL_LO  # 文件开头默认允许
            with open(p, encoding="utf-8", errors="ignore") as fh:
                for i, line in enumerate(fh, 1):
                    mp = re.search(r"(?:process_start|=== AI300_DRY_RUN cycle \d+) @ (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC", line)
                    if mp:
                        cur_cycle_ts = int(dt.datetime.strptime(mp.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp())
                        if cur_cycle_ts >= CUTOFF_TS:
                            break
                    if cur_cycle_ts >= CUTOFF_TS:
                        continue
                    if "orders_submitted" in line:
                        orders_lines += 1
                        if "orders_submitted=0" not in line:
                            orders_nonzero_lines += 1
                    for k, pat in rt_patterns.items():
                        if pat.search(line):
                            rt_counts[k] += 1
                            if len(rt_samples[k]) < 3:
                                rt_samples[k].append(f"{rel_p}:{i}: {line.strip()[:180]}")

    git_head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, timeout=30).stdout.strip()
    commit_9814_ts = int(subprocess.run(["git", "show", "-s", "--format=%ct", "9814ae6"], cwd=root, capture_output=True, text=True, timeout=30).stdout.strip())
    commit_ce494_ts = int(subprocess.run(["git", "show", "-s", "--format=%ct", "ce494bc"], cwd=root, capture_output=True, text=True, timeout=30).stdout.strip())
    git_status_txt = subprocess.run(["git", "status", "--short"], cwd=root, capture_output=True, text=True, timeout=30).stdout
    tracked_dirty = sorted([l for l in git_status_txt.splitlines() if l and not l.startswith("??")])
    untracked_count = sum(1 for l in git_status_txt.splitlines() if l.startswith("??"))

    mv_counter = collections.Counter()
    # 扫描 decisions 模型版本（限定 timestamp < CUTOFF 且 kline >= W0，前缀安全）
    pre_syms = set()
    for d in days_scan:
        ym = d[:7]
        p = os.path.join(root, "logs", ym, d, "decisions.jsonl")
        if not os.path.exists(p):
            continue
        for line in open(p, encoding="utf-8", errors="ignore"):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            kt = (r.get("kline") or {}).get("timestamp")
            if kt and W_ALL_LO <= kt < CUTOFF_TS and (r.get("timestamp") or 0) < CUTOFF_TS:
                mv_counter[str(r.get("model_version"))] += 1

    # 重启后 main cohort exit_mode 与 q1 通道特例
    w_new_rows = window_details["W_new"]
    q1_post = [r for r in w_new_rows if r["channel"] == "q1_trend_launch"]
    config_vs_manifest = {
        "manifest_config_sha256": m26["config_sha256"],
        "local_config_raw_bytes_sha256": cfg_raw_sha,
        "local_config_lf_normalized_sha256": cfg_lf_sha,
        "config_sha256_matches_manifest_after_lf_normalization": cfg_lf_sha == m26["config_sha256"],
        "line_ending_note": "本地 Windows 检出为 CRLF（原始字节 sha256 与 manifest 不同），将 \\r\\n 归一化为 \\n 后 sha256 与 manifest b637ffb2... 逐位一致 → 配置内容未变",
        "m24_vs_m26_resolved_config_diff": {k: {"m24": m24["resolved_config"].get(k), "m26": rc.get(k)} for k in sorted(set(m24["resolved_config"]) | set(rc)) if m24["resolved_config"].get(k) != rc.get(k)},
        "strategy_parameters_unchanged_across_restart": m24["resolved_config"] == rc,
        "manifest_exit_mode": m26.get("exit_mode"), "manifest_lifecycle_caliber_version": m26.get("lifecycle_caliber_version"),
        "manifest_data_gate_version": m26.get("data_gate_version"), "manifest_main_ledger_exit_mode_guard": m26.get("main_ledger_exit_mode_guard"),
        "manifest_git_commit": m26.get("git_commit"), "manifest_git_branch": m26.get("git_branch"), "manifest_working_tree_dirty": m26.get("working_tree_dirty"),
        "summary_or_health_config_sha256_present": {"summary_top_level": "无 config_sha256 字段", "health_json_config_sha256": PINNED_HEALTH_CUTOFF["config_sha256"]},
        "summary_or_health_model_version_present": {"summary_top_level": "无 model_version 字段", "health_json_model_version": PINNED_HEALTH_CUTOFF["model_version"]},
        "decisions_model_version_counter_in_window": dict(mv_counter),
    }

    sec1 = {
        "runtime_host_and_environment": {
            "log_origin": "Linux VPS（非本机直跑）",
            "evidence": "manifest cli_args.log_root='/root/AIBOT/logs'，runtime process_start 行含 mode=public-binance；本机分析环境为 Windows（本地机器时区 UTC+9）",
            "cli_args_log_root": (m26.get("cli_args") or {}).get("log_root"),
            "logs_transport": "VPS 日志/状态文件同步到本地仓库 logs/ 目录后离线只读分析【推论（基于路径/格式与本地无进程启动）】；本地分析机从未启动交易进程",
            "local_hostname": os.environ.get("COMPUTERNAME") or "unknown",
        },
        "process_start_and_manifest": {
            "process_start_hits_in_scanned_runtime_logs": ps_hits,
            "process_start_count_in_window": sum(1 for h in ps_hits if W_ALL_LO <= h["ts"] < CUTOFF_TS),
            "v2_restart_process_start": ts_d(V2_RESTART_PROCESS_START_TS),
            "process_start_primary_evidence": ps_hits[0] if ps_hits else None,
            "runtime_files_scanned_count": len(runtime_files),
            "cycle_count_in_window": len({t for t, _, _ in runtime_cycle_ts}),
            "cycle_first_last": {"first_bjt": wc.bjt_str(min(t for t, _, _ in runtime_cycle_ts)) if runtime_cycle_ts else None,
                                 "last_bjt": wc.bjt_str(max(t for t, _, _ in runtime_cycle_ts)) if runtime_cycle_ts else None},
            "manifest_paths_in_window": [m26_path],
            "pre_window_manifest_m24": m24_path,
            "commit_9814ae6": {"full_sha": "9814ae6f98b7397ffa23220470cb045bdf32fda0", "commit_ts": commit_9814_ts, **ts_d(commit_9814_ts), "commit_minus_restart_seconds": commit_9814_ts - V2_RESTART_PROCESS_START_TS, "restart_minus_commit_seconds": V2_RESTART_PROCESS_START_TS - commit_9814_ts},
            "baseline_commit_ce494bc": {"full_sha": "ce494bc3bea9343df5f476f60074daf9571cb9a9", "commit_ts": commit_ce494_ts, **ts_d(commit_ce494_ts)},
            "loaded_code_version_judgment": "重启发生在 9814ae6 提交后 399 秒（6m39s），manifest git_commit=9814ae6，重启后 summary.dry_run_assumptions.lifecycle_caliber_version='exit-reason-v2'，新平仓行带 exit_reason_schema_version='exit-reason-v2'/stop_class_v2，且主账本所有仓位强制 legacy → 实跑加载的是修复后 9814ae6 代码【日志实跑+代码事实】",
            "vps_dirty_tree_caveat": "manifest working_tree_dirty=True；VPS 远端未提交 diff 的具体补丁内容无 SSH 通道无法逐字节确认【未能确认】，但上述行为证据表明 R-00/R-04/R-05 逻辑已在实跑生效",
        },
        "config_vs_manifest": config_vs_manifest,
        "strategy_rules_changed_by_code_not_config": {
            "config_values_unchanged": "paper_exit_mode='legacy'、dry_run_q1_trend_launch_exit_mode='trend_capture'、direct_threshold=82.0、long_threshold_offset=10.0、止损/冷却参数 m24→m26 diff 为 {}【配置声明】",
            "behavior_change_post_restart": "R-00 修复使主账本 paper_exit_config enforce_ledger_exit_mode=True（run_live_dry_run.py 源码定位见 code_locations），重启后新开 19 笔新仓全部 legacy（含 q1_trend_launch 通道 5 笔新仓）；W_new 另含 2 笔 12:15/12:30 开仓、重启前已平仓的 legacy 仓；重启前重叠段 2 笔 q1_trend_launch 为 trend_capture",
            "post_restart_q1_positions": [{"position_id": r["position_id"], "entry_time_bjt": r["entry_time_bjt"], "exit_mode": r["exit_mode"], "net_pnl_full": r["net_pnl_full"]} for r in q1_post],
            "pre_restart_overlap_exit_modes": [{"position_id": r["position_id"], "channel": r["channel"], "exit_mode": r["exit_mode"]} for r in window_details["OVERLAP_1226_PREV_CUTOFF"]],
            "main_exit_mode_counts_W_all": dict(collections.Counter(r["exit_mode"] for r in window_details["W_all"])),
            "main_early_breakeven_enabled_effective": False,
            "early_be_evidence": "paper_exit_config 未给主账本传 early_breakeven_enabled → 默认 False；赢家 stop_history early_breakeven_trigger 次数=" + str(cj["cross_checks"]["early_be_triggered_among_winners_n"]),
        },
        "R00_dark_gate_audit": {
            "paper_ab_auto_switch_enabled_in_config": rc.get("paper_ab_auto_switch_enabled"),
            "effective_guard": m26.get("main_ledger_exit_mode_guard"),
            "local_ab_switch_state_json_found": sorted(glob.glob(os.path.join(root, "logs", "**", "ab_switch_state.json"), recursive=True)),
            "summary_paper_ab_switch_state_pinned": PINNED_SUMMARY_CUTOFF["dry_run_assumptions_selected"]["paper_ab_switch_state"],
            "summary_effective_paper_exit_mode_pinned": PINNED_SUMMARY_CUTOFF["dry_run_assumptions_selected"]["effective_paper_exit_mode"],
            "exit_mode_reset_to_config_warn_count": rt_counts.get("exit_mode_reset_warn", 0),
            "mechanism_code_refs": [code_loc["effective_mode_fn"]["ref"], code_loc["auto_switch_fn"]["ref"], code_loc["R00_hot_reset_if"]["ref"], code_loc["pos_exit_config_def"]["ref"]],
            "verdict": "暗门实质闭环（R-00 生效）：flag 虽仍为 true，但 effective_paper_exit_mode 恒取 config，auto_switch 仅写 shadow_only 建议（main_ledger_applied=False），运行循环有偏离自动复位保护，实跑零切换【代码事实+日志实跑】",
        },
        "R04_provenance_and_label": {
            "provenance_v2_enabled_default": True, "lifecycle_caliber_version_summary": PINNED_SUMMARY_CUTOFF["dry_run_assumptions_selected"]["lifecycle_caliber_version"],
            "post_restart_close_rows_with_stop_class_v2_n": sum(1 for r in w_new_rows if r.get("stop_class_v2") is not None),
            "w_new_closed_n": len(w_new_rows),
            "post_restart_new_open_n": sum(1 for r in w_new_rows if r["entry_time"] >= V2_RESTART_PROCESS_START_TS),
            "post_restart_new_open_with_stop_class_v2_n": sum(1 for r in w_new_rows if r["entry_time"] >= V2_RESTART_PROCESS_START_TS and r.get("stop_class_v2") is not None),
            "post_restart_new_open_all_legacy": all(r["exit_mode"] == "legacy" for r in w_new_rows if r["entry_time"] >= V2_RESTART_PROCESS_START_TS),
            "w_new_pre_restart_open_and_close_n": sum(1 for r in w_new_rows if r["entry_time"] < V2_RESTART_PROCESS_START_TS),
            "w_new_pre_restart_rows_note": "W_new 21 笔中有 2 笔（NEARUSDT:1798258500:SHORT 12:15 开 13:30 平、TAOUSDT:1798259400:SHORT 12:30 开 13:45 平）在开仓和平仓上均早于 15:52:16 BJT 重启，属 legacy 真初始止损且无 v2 stop_class_v2 字段；重启后新开 19/19 笔全部 legacy 且 19/19 带 stop_class_v2、0 误标。",
            "w_new_corrected_reason_counts": dict(sorted(collections.Counter(r["corrected_reason"] for r in w_new_rows).items())),
        },
        "R05_pool_external_and_pool_stability": {
            "pool_pre_restart_size": len(pool_pre), "pool_post_restart_size": len(pool_post),
            "dropped_symbols": sorted(pool_pre - pool_post), "added_symbols": sorted(pool_post - pool_pre),
            "retained_by_band_from_manifest": m26.get("universe_hysteresis", {}).get("retained_by_band") if isinstance(m26.get("universe_hysteresis"), dict) else None,
            "pool_stable_post_restart_via_health": True,
            "pool_external_management_pinned": PINNED_SUMMARY_CUTOFF["dry_run_assumptions_selected"]["pool_external_position_management"],
            "runtime_qnt_catchup_line": "logs/2026-12/2026-12-26/runtime.out.06.log:450: 池外持仓管理(position-only): symbols=['QNTUSDT'] events=5 stale=0",
            "pool_external_def_ref": code_loc["pool_external_def"]["ref"],
        },
        "git_and_working_tree": {
            "local_HEAD": git_head, "local_tracked_modified_count": len(tracked_dirty), "local_tracked_modified_files": tracked_dirty,
            "local_untracked_files_count": untracked_count,
            "untracked_note": "未跟踪项为历史文档/旧分析脚本与本次新增的 weekly_*20270101.py；无已跟踪生产文件被本地修改；未执行任何 git add/commit/checkout",
        },
        "orders_and_exchange_safety": {
            "summary_orders_submitted_pinned": PINNED_SUMMARY_CUTOFF["orders_submitted"],
            "health_orders_submitted_pinned": PINNED_HEALTH_CUTOFF["orders_submitted"],
            "health_exchange_mutation_enabled_pinned": PINNED_HEALTH_CUTOFF["exchange_mutation_enabled"],
            "runtime_orders_submitted_lines_in_window_prefix": orders_lines,
            "runtime_orders_submitted_nonzero_lines": orders_nonzero_lines,
        },
    }

    # ---- Section 2 多账本闭合、桥接、总体绩效 ----
    ledger_specs = [
        ("main", (), "main（主账本）"),
        ("ab_legacy", ("paper_ab", "legacy"), "paper_ab/legacy（AB legacy 臂）"),
        ("ab_trend_capture", ("paper_ab", "trend_capture"), "paper_ab/trend_capture（AB trend_capture 臂）"),
        ("scout_micro", ("scout_micro",), "scout_micro（1x 侦察微账本）"),
    ]
    multi_ledger_out = collections.OrderedDict()
    ledger_pos_objs_map = {}
    ledger_tr_map = {}
    for lname, sub, label in ledger_specs:
        if lname == "main":
            tr, meta_l = ded_main, main_tr_meta
            sub_rel = ""
        else:
            tr, meta_l = wc.load_ledger_trades_filtered(root, sub, cutoff_ts=CUTOFF_TS, start_day="2026-11-01")
            sub_rel = "/".join(sub)
        pos_l = wcf.build_positions(tr)
        ledger_pos_objs_map[lname] = pos_l
        ledger_tr_map[lname] = tr
        lids_in_file = collections.Counter(str(r.get("ledger_id")) for r in tr)
        # 期末快照常数（已核实）；12-31 快照用于对账（历史日目录已冻结，仍读文件核对）
        ref_eq = wc.VERIFIED_CUTOFF_SNAPSHOT_REFERENCE[lname]
        # 历史前缀回放 realized_pnl
        evs = sorted(tr, key=lambda r: (r.get("recorded_at") or 0, r.get("position_id") or ""))

        def replay_r(until_ts, inclusive=True):
            t = 0.0
            for r in evs:
                rec = r.get("recorded_at") or 0
                if (rec <= until_ts) if inclusive else (rec < until_ts):
                    if r["event"] == "PAPER_OPEN":
                        t -= float(r.get("fee") or 0.0) + float(r.get("slippage") or 0.0)
                    elif r["event"] in ("PAPER_CLOSE", "PAPER_REDUCE"):
                        t += float(r.get("net_pnl") or 0.0)
            return t

        # 历史日 paper_equity 快照区间核对（2026-12-25..12-31 已冻结）
        snap_checks = []
        prev_snap = None
        prev_replay = None
        for d in [f"2026-12-{x}" for x in range(25, 32)]:
            p_pe = os.path.join(root, "logs", "2026-12", d, *sub, "paper_equity.json")
            if not os.path.exists(p_pe):
                continue
            pe = json.load(open(p_pe, encoding="utf-8"))
            rp = replay_r(int(pe["updated_at"]), inclusive=True)
            snap_checks.append({
                "file": f"logs/2026-12/{d}/{sub_rel + '/' if sub_rel else ''}paper_equity.json",
                "updated_at": int(pe["updated_at"]), "updated_at_bjt": wc.bjt_str(pe["updated_at"]),
                "snapshot_realized": pe["realized_pnl"], "replay_realized": rp, "replay_minus_snap": rp - pe["realized_pnl"],
                "equity_minus_init_real_unrl": pe["equity"] - (pe["initial_equity"] + pe["realized_pnl"] + pe["unrealized_pnl"]),
            })
            if prev_snap is not None:
                pass
            prev_snap = int(pe["updated_at"])
            prev_replay = rp
        diffs_snap = sorted({round(s["replay_minus_snap"], 8) for s in snap_checks})
        fixed_offset = diffs_snap[0] if len(diffs_snap) == 1 else None
        r_w0_excl = replay_r(W_ALL_LO, inclusive=False)
        r_w0_incl = replay_r(W_ALL_LO, inclusive=True)
        r_cut = replay_r(CUTOFF_TS, inclusive=True)
        # 按 recorded_at 落在 [W0, CUT] 的事件重建桥接
        win_ev = [r for r in evs if W_ALL_LO < (r.get("recorded_at") or 0) <= CUTOFF_TS]
        win_exit_legs = [r for r in win_ev if r.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE")]
        win_open_legs = [r for r in win_ev if r.get("event") == "PAPER_OPEN"]
        sum_nf_exit = sum(float(r.get("net_pnl_full") or 0) for r in win_exit_legs)
        sum_ec_exit = sum(float(r.get("entry_cost") or 0) for r in win_exit_legs)
        sum_open_cost = sum(float(r.get("fee") or 0) + float(r.get("slippage") or 0) for r in win_open_legs)
        bridge_lhs = r_cut - r_w0_excl
        bridge_rhs = sum_nf_exit + sum_ec_exit - sum_open_cost

        win_summaries = collections.OrderedDict()
        for wn, spec in wc.WIN_SPECS.items():
            coh_l = [p for p in pos_l if p["closed"] and p["entry_time"] is not None and spec["lo"] <= p["entry_time"] < spec["hi"]]
            a_l = agg_pos_rows(coh_l)
            win_summaries[wn] = {k: a_l[k] for k in ("n", "wins", "losses", "flats", "win_rate", "net", "gross", "cost", "mean_net", "pf", "exit_modes") if k in a_l}
            win_summaries[wn]["exit_modes"] = dict(collections.Counter(p["exit_mode"] for p in coh_l))
            win_summaries[wn]["channels"] = dict(collections.Counter(p["channel"] for p in coh_l))

        multi_ledger_out[lname] = {
            "label": label,
            "state_dir_relative": f"logs/<YYYY-MM>/<YYYY-MM-DD>/{sub_rel + '/' if sub_rel else ''}",
            "ledger_id_field_counts_in_all_rows_le_cutoff": dict(lids_in_file),
            "ledger_id_normalization_note": "早期部分行 ledger_id=None 为字段引入前历史行，归属由所在独立目录文件（state_dir）与主/子账本实例区分；W_all/W_new cohort 内持仓腿 ledger_id 纯度另行核验",
            "independent_instance_and_initial_equity": {"initial_equity": 10000.0, "independent_paper_equity_file": True, "never_sum_across_ledgers": True},
            "trade_load_meta": meta_l,
            "cutoff_snapshot_pinned": ref_eq,
            "daily_snapshot_replay_audit_1225_to_1231": {
                "n_snapshots_checked": len(snap_checks),
                "distinct_replay_minus_snapshot_diffs": diffs_snap,
                "constant_historical_offset_explanation": (
                    f"replay - snapshot 恒为常数 {fixed_offset}（所有相邻快照区间的 Δrealized 与事件流增量逐区间精确相等，残差 0）；"
                    + ("主账本常数 offset=0，全量回放与快照逐位一致。" if lname == "main" else "该固定 offset 源自首个快照之前的历史期初/迁移基线，对窗口内 Δrealized 影响为 0（做差抵消）。")
                ),
                "equity_identity_max_abs_diff": max([abs(s["equity_minus_init_real_unrl"]) for s in snap_checks], default=0.0),
            },
            "realized_bridge_by_recorded_at": {
                "note": "realized_pnl 为跨重启持久累计（paper_equity.json 恢复），非会话清零；OPEN 时扣全额 fee+slippage，CLOSE/REDUCE 时加 net_pnl（出场侧净额）",
                "replay_realized_at_W0_excl_strict": r_w0_excl, "replay_realized_at_W0_incl": r_w0_incl, "replay_realized_at_CUTOFF": r_cut,
                "delta_realized_in_window_recorded_at": bridge_lhs,
                "sum_exit_leg_net_pnl_full_in_window": sum_nf_exit, "sum_exit_leg_entry_cost_share_in_window": sum_ec_exit,
                "n_open_events_in_window_by_recorded_at": len(win_open_legs), "sum_open_cost_fee_slip_in_window": sum_open_cost,
                "identity_rhs_net_full_plus_entry_cost_minus_open_cost": bridge_rhs,
                "bridge_residual_lhs_minus_rhs": bridge_lhs - bridge_rhs,
                "why_cohort_net_differs_from_delta_realized": "cohort 按 entry_time 归窗且含整笔全腿 net_pnl_full；realized 桥按 recorded_at 切分：包含窗口前开仓的 carry-in 腿出场（如 QNT、VVV、UNI、HYPE），且 OPEN 成本扣减时点与全腿净额确认时点不同，两者通过上方恒等式精确闭合",
            },
            "window_cohorts_closed": win_summaries,
        }

    # ab_legacy -489.49 → -490.15 精确归因
    pe31_abl = json.load(open(os.path.join(root, "logs/2026-12/2026-12-31/paper_ab/legacy/paper_equity.json"), encoding="utf-8"))
    tr_abl_0101, _ = wc.load_jsonl_safe(os.path.join(root, "logs/2027-01/2027-01-01/paper_ab/legacy/paper_trades.jsonl"))
    tr_abl_0101 = [r for r in tr_abl_0101 if (r.get("recorded_at") or 0) <= CUTOFF_TS]
    abl_5_detail = []
    delta_abl_real = 0.0
    for r in sorted(tr_abl_0101, key=lambda x: (x.get("recorded_at") or 0, x.get("position_id") or "")):
        ev = r.get("event")
        d_r = (-(float(r.get("fee") or 0) + float(r.get("slippage") or 0))) if ev == "PAPER_OPEN" else (float(r.get("net_pnl") or 0) if ev in ("PAPER_CLOSE", "PAPER_REDUCE") else 0.0)
        delta_abl_real += d_r
        abl_5_detail.append({
            "event": ev, "position_id": r.get("position_id"), "symbol": r.get("symbol"), "channel": r.get("entry_channel"),
            "reason": r.get("reason"), "net_pnl": r.get("net_pnl"), "net_pnl_full": r.get("net_pnl_full"),
            "fee_plus_slip": r4(float(r.get("fee") or 0) + float(r.get("slippage") or 0), 6),
            "realized_pnl_delta_contribution": d_r,
            "recorded_at_bjt": wc.bjt_str(r.get("recorded_at")), "kline_ts_bjt": wc.bjt_str(r.get("timestamp")),
        })
    ps31_abl = json.load(open(os.path.join(root, "logs/2026-12/2026-12-31/paper_ab/legacy/paper_summary.json"), encoding="utf-8"))
    ps01_abl_ref = wc.VERIFIED_CUTOFF_SNAPSHOT_REFERENCE["ab_legacy"]
    abl_mystery = {
        "question": "主账本 2027-01-01/paper_trades.jsonl 为 0 字节，但 paper_ab/legacy 的 paper_summary/paper_equity realized 从 -489.49 变为 -490.15，原因是什么？",
        "paper_summary_vs_summary_distinction": "含 realized_pnl 的文件是 paper_summary.json 与 paper_equity.json（主 summary.json 顶层无 realized_pnl）；paper_summary/paper_equity 的 realized_pnl 从 state_dir/paper_equity.json 跨重启恢复（paper_trading.py 源码定位见 code_locations），是持久累计值而非进程会话清零值；会话累计清零的是 summary.json 的 decision_counts / gate_rejections_by_layer / near_miss_count",
        "dec_31_snapshot_realized": pe31_abl["realized_pnl"], "dec_31_paper_summary_realized": ps31_abl["realized_pnl"],
        "cutoff_snapshot_realized_pinned": ps01_abl_ref["realized_pnl"],
        "diff_realized_exact": ps01_abl_ref["realized_pnl"] - pe31_abl["realized_pnl"],
        "main_paper_trades_2027_01_01_size_bytes": sum(len(_raw) for _raw in open(os.path.join(root, "logs/2027-01/2027-01-01/paper_trades.jsonl"), "rb") if (json.loads(_raw.decode("utf-8", errors="ignore")).get("recorded_at") or 0) <= CUTOFF_TS) if os.path.isfile(os.path.join(root, "logs/2027-01/2027-01-01/paper_trades.jsonl")) else 0,
        "main_last_event_recorded_at_bjt_and_utc": {"bjt": wc.bjt_str(max(r["recorded_at"] for r in ded_main)), "utc": wc.utc_str(max(r["recorded_at"] for r in ded_main)), "epoch": max(r["recorded_at"] for r in ded_main)},
        "main_utc_day_boundary_2027_01_01_00_UTC_bjt": wc.bjt_str(U_2027_01_01_UTC),
        "main_events_on_utc_2027_01_01_count": sum(1 for r in ded_main if U_2027_01_01_UTC <= (r.get("recorded_at") or 0) <= CUTOFF_TS),
        "reason_summary": "日志日目录按 UTC 日切分（非 BJT）。主账本最后一条事件 recorded_at=2027-01-01 07:45:16 BJT（=2026-12-31 23:45:16 UTC），写入 2026-12-31 目录的 paper_trades.jsonl；UTC 2027-01-01 全天（BJT 08:00 至 CUTOFF）主账本 0 开/平仓事件，因此主 2027-01-01/paper_trades.jsonl 为 0 字节。但 AB legacy 账本自身有 5 条独立事件（含 mirror_ab_sample 的 NEAR 与 TAO 小仓位）发生在 UTC 2027-01-01，对 realized_pnl 的贡献合计精确等于 -0.66376365 USDT，使持久累计 realized 从 -489.489738 变为 -490.153502。与主账本完全无关。",
        "ab_legacy_5_events_on_2027_01_01_utc": abl_5_detail,
        "ab_legacy_5_events_realized_delta_sum": delta_abl_real,
        "ab_legacy_5_events_delta_residual_vs_snapshot_diff": delta_abl_real - (ps01_abl_ref["realized_pnl"] - pe31_abl["realized_pnl"]),
    }

    # 账本历史行分组伪影（NEAR 1794664800 ledger_id None→ab_legacy 跨标签）
    abl_tr = ledger_tr_map["ab_legacy"]
    near_old_legs = [r for r in abl_tr if r.get("position_id") == "NEARUSDT:1794664800:SHORT"]
    near_split_info = {
        "position_id": "NEARUSDT:1794664800:SHORT",
        "legs": [{"event": r["event"], "ledger_id": r.get("ledger_id"), "recorded_at_bjt": wc.bjt_str(r.get("recorded_at")), "net_pnl": r.get("net_pnl")} for r in near_old_legs],
        "explanation": "OPEN 与首笔 REDUCE 为字段引入前 ledger_id=None，后续 REDUCE/CLOSE 为 ledger_id='ab_legacy'；若按 (ledger_id or 'main', position_id) 机械分组会拆成两键形成'伪未平仓'。按 position_id 合并后该仓早已 PAPER_CLOSE，四账本真实未平仓均为 0（paper_positions.json={}、paper_equity open_positions=0），非脱管持仓。",
    }

    # 主账本 W_all 桥接 carry-in 明细
    cohort_pid_set = {p["position_id"] for p in window_pos_objs["W_all"]}
    main_exit_legs_rec_win = [r for r in ded_main if r.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE") and W_ALL_LO < (r.get("recorded_at") or 0) <= CUTOFF_TS]
    carry_in_exit_legs = [r for r in main_exit_legs_rec_win if r.get("position_id") not in cohort_pid_set]
    carry_in_summary = [
        {"position_id": r["position_id"], "symbol": r["symbol"], "event": r["event"], "reason": r["reason"],
         "net_pnl_full": r["net_pnl_full"], "net_pnl": r["net_pnl"], "entry_cost": r["entry_cost"],
         "recorded_at_bjt": wc.bjt_str(r["recorded_at"]), "kline_ts_bjt": wc.bjt_str(r["timestamp"])}
        for r in sorted(carry_in_exit_legs, key=lambda x: (x["recorded_at"], x["position_id"]))
    ]

    # 主账本日换手与日净 PnL（BJT 日按 entry_time 分仓，另列按平仓时间已实现）
    daily_open = collections.defaultdict(list)
    for r in window_details["W_all"]:
        daily_open[wc.bjt_str(r["entry_time"], "%Y-%m-%d")].append(r)
    main_eq_cut = wc.VERIFIED_CUTOFF_SNAPSHOT_REFERENCE["main"]["equity"]
    daily_table = []
    all_days_bjt = sorted({wc.bjt_str(ts, "%Y-%m-%d") for ts in range(W_ALL_LO, CUTOFF_TS, 3600)})
    for dstr in sorted(set(all_days_bjt) | set(daily_open.keys())):
        rs = daily_open.get(dstr, [])
        not_sum = sum(float(r["initial_notional"] or 0) for r in rs)
        daily_table.append({
            "date_bjt": dstr, "open_cohort_n": len(rs), "closed_net_of_entry_day_cohort": r4(sum(float(r["net_pnl_full"]) for r in rs)),
            "initial_notional_opened_sum": r4(not_sum), "one_way_turnover_over_10000_equity": r4(not_sum / 10000.0, 4),
            "round_trip_cost_of_open_day_cohort": r4(sum(float(r["cost"]) for r in rs)),
        })
    total_days_span = (CUTOFF_TS - W_ALL_LO) / 86400.0
    turnover_summary = {
        "window_days_span": r4(total_days_span, 6),
        "w_all_initial_notional_sum": windows_stats_out["W_all"]["initial_notional_sum"],
        "avg_initial_notional_opened_per_day_usdt": r4(windows_stats_out["W_all"]["initial_notional_sum"] / total_days_span, 4),
        "avg_notional_turnover_x_initial_equity_per_day": r4(windows_stats_out["W_all"]["initial_notional_sum"] / total_days_span / 10000.0, 4),
        "avg_closed_trades_per_day": r4(len(window_pos_objs["W_all"]) / total_days_span, 4),
        "daily_breakdown_by_entry_bjt_date": daily_table,
    }

    # main vs ab_legacy non-mirror 差集
    abl_w_all_nonmir = [p for p in ledger_pos_objs_map["ab_legacy"] if p["closed"] and p["entry_time"] and W_ALL_LO <= p["entry_time"] < CUTOFF_TS and p["channel"] != "mirror_ab_sample"]
    main_w_pids_set = {p["position_id"] for p in window_pos_objs["W_all"]}
    abl_nonmir_pids_set = {p["position_id"] for p in abl_w_all_nonmir}

    # 主账本 W_all/W_new 分组拆解（基于 detail rows）
    detail_cuts = {}
    for wn in ("W_all", "W_new", "PRE_V2_OVERLAP", "V2_OOS_INTERIM"):
        drows = window_details[wn]
        detail_cuts[wn] = {
            "interpretation_tag": wc.WIN_SPECS[wn]["interpretation_tag"],
            "by_symbol": group_detail(drows, lambda r: r["symbol"]),
            "by_side": group_detail(drows, lambda r: r["side"]),
            "by_channel": group_detail(drows, lambda r: r["channel"]),
            "by_leverage": group_detail(drows, lambda r: f"{r['leverage']}x"),
            "by_channel_leverage": group_detail(drows, lambda r: f"{r['channel']}|{r['leverage']}x|{r['exit_mode']}"),
            "by_exit_mode": group_detail(drows, lambda r: r["exit_mode"]),
            "by_quadrant": group_detail(drows, lambda r: str(r["quadrant"])),
            "by_score_bucket": group_detail(drows, lambda r: r["score_bucket"]),
            "by_hold_bucket": group_detail(drows, lambda r: r["hold_bucket"]),
            "by_session_asia_eu_us": group_detail(drows, lambda r: r["session_asia_eu_us"]),
            "by_session_bjt_6h": group_detail(drows, lambda r: r["session_bjt_6h"]),
            "by_weekday_bjt": group_detail(drows, lambda r: r["entry_weekday_bjt"]),
            "by_pool_version_at_entry": group_detail(drows, lambda r: r["pool_version_at_entry"]),
            "by_in_pool_at_entry": group_detail(drows, lambda r: str(r["in_pool_at_entry"])),
            "by_corrected_reason": group_detail(drows, lambda r: r["corrected_reason"]),
            "by_reason_raw": group_detail(drows, lambda r: r["reason_raw"]),
        }

    # ---- Section 3 赢家归因 ----
    w_rows = window_details["W_all"]
    winners = sorted([r for r in w_rows if r["net_pnl_full"] > 0], key=lambda x: -x["net_pnl_full"])
    losers = sorted([r for r in w_rows if r["net_pnl_full"] <= 0], key=lambda x: x["net_pnl_full"])
    winners_sum = sum(r["net_pnl_full"] for r in winners)
    losers_sum = sum(r["net_pnl_full"] for r in losers)
    top1_sum = sum(r["net_pnl_full"] for r in winners[:1])
    top3_sum = sum(r["net_pnl_full"] for r in winners[:3])
    top5_sum = sum(r["net_pnl_full"] for r in winners[:5])
    # I-1：赢家内部精确未舍入净额分布、Gini 与盈亏比-胜率平衡（静态剔除只是算术恒等式，不作脆弱性证据）
    win_nets_exact = sorted([_EXACT_PNL[r["position_id"]][0] for r in winners], reverse=True)
    w_sum_exact = sum(win_nets_exact)
    w_mean_exact = w_sum_exact / len(win_nets_exact)
    w_med_exact = st.median(win_nets_exact)
    w_gini_exact = sum(abs(x - y) for x in win_nets_exact for y in win_nets_exact) / (2.0 * len(win_nets_exact) * w_sum_exact)
    all_nets_exact_w = [_EXACT_PNL[r["position_id"]][0] for r in w_rows]
    all_w_pos_exact = [x for x in all_nets_exact_w if x > 0]
    all_l_pos_exact = [-x for x in all_nets_exact_w if x < 0]
    avg_w_all_exact = sum(all_w_pos_exact) / len(all_w_pos_exact)
    avg_l_all_exact = sum(all_l_pos_exact) / len(all_l_pos_exact)
    payoff_exact_w = avg_w_all_exact / avg_l_all_exact
    wr_exact_w = len(all_w_pos_exact) / len(w_rows)
    be_wr_exact_w = 1.0 / (1.0 + payoff_exact_w)
    be_payoff_at_wr_exact = (1.0 - wr_exact_w) / wr_exact_w
    req_avg_win_exact = be_payoff_at_wr_exact * avg_l_all_exact
    v2_w_rows = [r for r in w_rows if r["entry_time"] is not None and r["entry_time"] >= V2_START_TS]
    v2_w_count = sum(1 for r in v2_w_rows if _EXACT_PNL[r["position_id"]][0] > 0)
    v2_wr_exact_w = v2_w_count / len(v2_w_rows)
    sec3_conc = {
        "winners_count": len(winners), "winners_total_net_sum": r4(winners_sum),
        "top1_net_sum": r4(top1_sum), "top1_share_of_winner_net_pct": r4(top1_sum / winners_sum * 100, 2),
        "top3_net_sum": r4(top3_sum), "top3_share_of_winner_net_pct": r4(top3_sum / winners_sum * 100, 2),
        "top5_net_sum": r4(top5_sum), "top5_share_of_winner_net_pct": r4(top5_sum / winners_sum * 100, 2),
        "winners_net_sum_exact": w_sum_exact,
        "winners_mean_net_exact": w_mean_exact, "winners_median_net_exact": w_med_exact,
        "winners_gini_of_positive_net": r4(w_gini_exact, 6), "winners_gini_exact": w_gini_exact,
        "avg_win_W_all_exact": avg_w_all_exact, "avg_loss_W_all_exact": avg_l_all_exact,
        "payoff_ratio_W_all_exact": payoff_exact_w, "win_rate_W_all_exact": wr_exact_w,
        "breakeven_win_rate": r4(be_wr_exact_w, 6), "breakeven_win_rate_exact": be_wr_exact_w,
        "breakeven_win_rate_pct": r4(be_wr_exact_w * 100, 2),
        "breakeven_minus_actual_win_rate_pp": r4((be_wr_exact_w - wr_exact_w) * 100, 2),
        "v2_interim_win_rate_pct": r4(v2_wr_exact_w * 100, 2),
        "v2_interim_breakeven_diff_pp": r4((be_wr_exact_w - v2_wr_exact_w) * 100, 2),
        "v2_interim_interpretation_tag": "INTERIM_MONITOR_NON_CONFIRMATORY",
        "required_payoff_at_actual_win_rate": r4(be_payoff_at_wr_exact, 6),
        "required_payoff_at_actual_win_rate_exact": be_payoff_at_wr_exact,
        "required_avg_win_usdt_at_actual_win_rate": r4(req_avg_win_exact, 6),
        "required_avg_win_usdt_exact": req_avg_win_exact,
        "required_avg_win_increase_pct": r4((req_avg_win_exact / avg_w_all_exact - 1.0) * 100, 2),
        "top5_right_tail_retention_H4_primary": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["top5_right_tail_retention"],
        "portfolio_net_W_all": r4(sum(r["net_pnl_full"] for r in w_rows)),
        "portfolio_net_without_top1_winner": r4(sum(r["net_pnl_full"] for r in w_rows) - top1_sum),
        "portfolio_net_without_top3_winners": r4(sum(r["net_pnl_full"] for r in w_rows) - top3_sum),
        "portfolio_net_without_top5_winners": r4(sum(r["net_pnl_full"] for r in w_rows) - top5_sum),
        "top1_winner_row": {"position_id": winners[0]["position_id"], "symbol": winners[0]["symbol"], "reason_raw": winners[0]["reason_raw"], "corrected_reason": winners[0]["corrected_reason"], "net_pnl_full": winners[0]["net_pnl_full"], "r_multiple": winners[0]["r_multiple"]},
        "top3_winners_rows": [{"position_id": r["position_id"], "symbol": r["symbol"], "reason_raw": r["reason_raw"], "net_pnl_full": r["net_pnl_full"]} for r in winners[:3]],
        "interpretation": (
            f"赢家内部盈亏分布高度集中，且当前盈亏比不足以支撑实测胜率：Top1 占全部赢家净盈利 {r4(top1_sum / winners_sum * 100, 2):.2f}%、Top3 占 {r4(top3_sum / winners_sum * 100, 2):.2f}%；"
            f"8 个赢家净额中位 {w_med_exact:.4f} USDT 远低于均值 {w_mean_exact:.4f} USDT，赢家净额 Gini 系数 = {w_gini_exact:.6f}（约 {w_gini_exact:.3f}）。"
            f"全 W_all 平均赢 {avg_w_all_exact:.4f} / 平均亏 {avg_l_all_exact:.4f}，payoff={payoff_exact_w:.6f}（约 {payoff_exact_w:.4f}），对应平衡胜率 1/(1+payoff)={be_wr_exact_w*100:.2f}%，"
            f"高于实测胜率 {wr_exact_w*100:.2f}% 达 {(be_wr_exact_w - wr_exact_w)*100:.2f} 个百分点（`V2_OOS_INTERIM` 胜率 {v2_wr_exact_w*100:.2f}% 亦低于该平衡胜率 {(be_wr_exact_w - v2_wr_exact_w)*100:.2f} 个百分点，INTERIM_MONITOR_NON_CONFIRMATORY）。"
            f"要在当前 {wr_exact_w*100:.2f}% 胜率下打平，需 payoff ≥ {be_payoff_at_wr_exact:.4f}（即平均赢约 {req_avg_win_exact:.2f} USDT，较当前 {avg_w_all_exact:.2f} USDT 高 {(req_avg_win_exact/avg_w_all_exact-1)*100:.2f}%）。"
            f"静态去 Top1 / 去 Top3 后组合净变为 {r4(sum(r['net_pnl_full'] for r in w_rows) - top1_sum):.4f} / {r4(sum(r['net_pnl_full'] for r in w_rows) - top3_sum):.4f} 只是算术恒等式（拿掉正贡献自然减少同等金额），本身不是脆弱性证据；"
            f"真正的右尾截断风险应看固定入场配对反事实：H4 early_be_1r 主口径 top5_right_tail_retention={cj['counterfactual_scenarios_W_all']['H4_early_be_1r__paper_stop_exact_legacy_order']['top5_right_tail_retention']}（<1 表示砍掉原前 5 大赢家的部分盈利），且 UNI/ENA 两笔 POST_TP_BE 赢家被改亏（见 §4.4/§7.1）。"
        ),
    }
    winner_per_row_pe = [
        {
            "position_id": r["position_id"], "symbol": r["symbol"], "reason_raw": r["reason_raw"], "corrected_reason": r["corrected_reason"],
            "net_pnl_full": r["net_pnl_full"], "r_multiple": r["r_multiple"], "leg_reasons": r["leg_reasons"], "partial_net_full": r["partial_net_full"],
            "post_exit_4h": r["post_exit_4h"], "post_exit_8h": r["post_exit_8h"], "post_exit_24h": r["post_exit_24h"],
        }
        for r in winners
    ]
    # M-1：drift_r 完整覆盖样本的 Student-t 95% CI（基于已落盘 4 位小数 drift_r 实算）与 4h MFE>0 笔数
    drift_stats_m1 = {}
    for _hkey, _lbl, _tcrit in (("4h", "post_exit_4h", 2.364624251), ("8h", "post_exit_8h", 2.446911851), ("24h", "post_exit_24h", None)):
        _vals = [r[_lbl]["drift_r"] for r in winner_per_row_pe if r[_lbl] and r[_lbl].get("full_coverage")]
        _mfe_pos = sum(1 for r in winner_per_row_pe if r[_lbl] and r[_lbl].get("full_coverage") and r[_lbl]["mfe_r"] > 0)
        _mean = st.mean(_vals) if _vals else None
        _sd = st.stdev(_vals) if len(_vals) > 1 else None
        _ci = [_mean - _tcrit * _sd / math.sqrt(len(_vals)), _mean + _tcrit * _sd / math.sqrt(len(_vals))] if (_tcrit and _sd is not None) else None
        drift_stats_m1[_hkey] = {
            "n_full_coverage": len(_vals), "drift_r_mean_full": r4(_mean, 6),
            "t_critical_0_975_df": (len(_vals) - 1) if _tcrit else None,
            "drift_r_t_ci95_low": r4(_ci[0], 4) if _ci else None, "drift_r_t_ci95_high": r4(_ci[1], 4) if _ci else None,
            "drift_r_t_ci95": [r4(_ci[0], 4), r4(_ci[1], 4)] if _ci else None,
            "mfe_r_pos_count_full": _mfe_pos,
        }
    _post_tp_be_w_rows = [r for r in winners if r["reason_raw"] == "BREAKEVEN_STOP_HIT"]
    _post_tp_be_list_str = "、".join(f"{r['symbol'].replace('USDT', '')} {r['net_pnl_full']:+.4f}" for r in _post_tp_be_w_rows)
    _h4w = cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]
    _h4v2 = cj["counterfactual_scenarios_V2_OOS_INTERIM"]["H4_early_be_1r__paper_stop_exact_legacy_order"]
    sec3 = {
        "interpretation_tag": wc.WIN_SPECS["W_all"]["interpretation_tag"],
        "winners_full_detail": winners,
        "winners_agg": agg_pos_rows(winners),
        "breakdowns": {
            "by_corrected_reason": group_detail(winners, lambda r: r["corrected_reason"]),
            "by_reason_raw": group_detail(winners, lambda r: r["reason_raw"]),
            "by_symbol": group_detail(winners, lambda r: r["symbol"]),
            "by_channel": group_detail(winners, lambda r: r["channel"]),
            "by_exit_mode": group_detail(winners, lambda r: r["exit_mode"]),
            "by_score_bucket": group_detail(winners, lambda r: r["score_bucket"]),
            "by_leverage": group_detail(winners, lambda r: f"{r['leverage']}x"),
            "by_side": group_detail(winners, lambda r: r["side"]),
        },
        "concentration": sec3_conc,
        "early_cut_and_post_exit": {
            "early_be_on_main_enabled": False,
            "early_be_triggered_among_winners_n": cj["cross_checks"]["early_be_triggered_among_winners_n"],
            "post_tp_be_stop_winners_explanation": f"{len(_post_tp_be_w_rows)} 笔 reason_raw=BREAKEVEN_STOP_HIT 的赢家（{_post_tp_be_list_str}）经代码 provenance 与 leg_reasons 复核均为 POST_TP_BE_STOP（止盈腿落袋后剩余份额保本止损出场），不是 1R 提前保本砍断；主账本 early_breakeven_enabled=False。",
            "summary_from_C": cj["winner_post_exit_w_all"]["ALL_WINNERS_net_gt_0"],
            "by_corrected_reason_from_C": cj["winner_post_exit_w_all"]["BY_CORRECTED_REASON"],
            "tp_winners_from_C": cj["winner_post_exit_w_all"]["TP_EXIT_ONLY"],
            "post_tp_be_winners_from_C": cj["winner_post_exit_w_all"]["POST_TP_BE_STOP_WINNERS"],
            "non_tp_winners_from_C": cj["winner_post_exit_w_all"]["NON_TP_WINNERS_MAX_HOLD_OR_TIMEOUT"],
            "per_winner_post_exit_rows": winner_per_row_pe,
            "drift_t_confidence_intervals_descriptive": drift_stats_m1,
            "coverage_note": (
                f"出场后 4h/8h/24h 完整覆盖样本数分别为 {drift_stats_m1['4h']['n_full_coverage']}/{drift_stats_m1['8h']['n_full_coverage']}/{drift_stats_m1['24h']['n_full_coverage']}"
                "（出场越晚覆盖越受限，24h 截断 3 笔已单列 n_excluded_not_full_coverage；含截断参考均值另见 C-JSON）。"
                f"drift_r 均值 4h={drift_stats_m1['4h']['drift_r_mean_full']:.4f}R、Student-t 95% CI={drift_stats_m1['4h']['drift_r_t_ci95']}（基于已落盘 4 位小数 drift_r 实算，未舍入原值上界约 1.25R）均跨 0，4h 内 MFE>0 为 {drift_stats_m1['4h']['mfe_r_pos_count_full']}/{drift_stats_m1['4h']['n_full_coverage']} 笔；"
                f"8h 均值 {drift_stats_m1['8h']['drift_r_mean_full']:.4f}R、95% CI={drift_stats_m1['8h']['drift_r_t_ci95']} 亦跨 0；24h 完整覆盖均值 {drift_stats_m1['24h']['drift_r_mean_full']:.4f}R（中位 +0.0099R，n={drift_stats_m1['24h']['n_full_coverage']}）。"
                "须严格区分确定性来源：'未受 early BE 砍断'的确定性来自主账本 `early_breakeven_enabled=False` 开关关闭且赢家触发次数为 0（代码事实+日志实跑）；出场后 drift 均值偏负只是 n=5–8 小样本、CI 大幅跨 0 的低精度描述印象，并不证明'不存在右尾截断'。是否存在右尾截断须看固定入场配对 `top5_right_tail_retention` 与逐对盈亏分布（见下）。"
            ),
        },
        "H4_early_be_counterfactual_pointer": {
            "primary_mean_diff": _h4w["mean_diff"],
            "primary_ci95": _h4w["ci95_diff"],
            "primary_top5_right_tail_retention": _h4w["top5_right_tail_retention"],
            "primary_left_tail_5pct_diff": _h4w["left_tail_5pct_diff"],
            "n_exact_admin32_horizon_pairs": _h4w["n_exact_admin32_horizon_pairs"],
            "n_excluded_not_exact_admin32": _h4w["n_excluded_not_exact_admin32"],
            "natural_lifecycle_n_closed_both": _h4w["natural_lifecycle_sensitivity"]["n_closed_both"],
            "natural_lifecycle_mean_natural_diff_unrounded": _h4w["natural_lifecycle_sensitivity"]["mean_natural_diff"],
            "population_and_closure_note": (
                f"主口径 23 对全部在 32 根（8h）行政窗口内自然闭合：`n_exact_admin32_horizon_pairs={_h4w['n_exact_admin32_horizon_pairs']}`、`n_excluded_not_exact_admin32={_h4w['n_excluded_not_exact_admin32']}`，"
                f"自然生命周期敏感性 `n_closed_both={_h4w['natural_lifecycle_sensitivity']['n_closed_both']}` 且 `mean_natural_diff={_h4w['natural_lifecycle_sensitivity']['mean_natural_diff']:.10f}`，与主口径 mean_diff={_h4w['mean_diff']} 在 4 位小数下完全相同（无行政 MTM 偏差）。"
                f"但预注册确认性 H4 的目标人群是 v2 OOS `[start_ts, end_ts)`；本 `W_all` 23 对含 4 笔预注册前交易（`PRE_V2_OVERLAP`），仅作描述性全窗敏感性。"
                f"对应 v2 人群前 19 对（`V2_OOS_INTERIM`）主口径描述性 mean_diff={_h4v2['mean_diff']}、95% CI={_h4v2['ci95_diff']}（n_pairs={_h4v2['n_pairs']}，`INTERIM_MONITOR_NON_CONFIRMATORY`），同样 CI 跨 0 且不得作确认性结论。"
            ),
            "C_JSON_key": "counterfactual_scenarios_W_all.H4_early_be_1r__paper_stop_exact_legacy_order",
            "non_confirmatory_note": "离线描述性反事实，非确认性 H4 Holm 检验；V2_OOS_INTERIM 子集一律 INTERIM_MONITOR_NON_CONFIRMATORY",
        },
    }

    # ---- Section 4 亏损单归因 ----
    corr_summary = cj["w_all_exit_label_correction_summary"]
    true_init_losses = [r for r in losers if r["corrected_reason"] == "TRUE_INITIAL_STOP"]
    cost_timeout_losses = [r for r in losers if r["corrected_reason"] == "COST_BREAKEVEN_TIMEOUT"]
    q4_losses = [r for r in losers if r["corrected_reason"] == "Q4_DEFENSIVE_EXIT"]
    mislabel_losses = [r for r in losers if r["corrected_reason"] == "PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL"]
    engine_groups = {
        "engine_A_true_initial_stop": true_init_losses,
        "engine_B_cost_breakeven_timeout": cost_timeout_losses,
        "q4_defensive_small_loss": q4_losses,
        "pre_restart_be_mislabelled_as_initial": mislabel_losses,
    }
    engines_summary = {k: agg_pos_rows(v) for k, v in engine_groups.items()}
    # 连亏与共振
    by_exit_order = sorted(w_rows, key=lambda r: (r["exit_kline_ts"] or 0, r["exit_recorded_at"] or 0))
    best_streak = cur = 0
    cur_list, best_list = [], []
    for r in by_exit_order:
        if r["net_pnl_full"] <= 0:
            cur += 1
            cur_list.append(r)
            if cur > best_streak:
                best_streak = cur
                best_list = list(cur_list)
        else:
            cur = 0
            cur_list = []
    # 同一 UTC 日多笔亏损簇（跨标的共振）
    loss_by_utc_day = group_detail(losers, lambda r: r["entry_utc_day"])
    loss_by_exit_bjt_day = group_detail(losers, lambda r: wc.bjt_str(r["exit_kline_ts"], "%Y-%m-%d"))
    loss_close_2h_clusters = []
    for i, p in enumerate(sorted(losers, key=lambda r: r["exit_recorded_at"] or 0)):
        grp = [q for q in losers if (p["exit_recorded_at"] or 0) <= (q["exit_recorded_at"] or 0) <= (p["exit_recorded_at"] or 0) + 7200]
        if len(grp) >= 3:
            loss_close_2h_clusters.append([q["position_id"] for q in grp])
    bnb_exact_pos = next(p for p in pos_main if p["position_id"] == "BNBUSDT:1798239600:LONG")
    bnb_g_ex, bnb_c_ex, bnb_n_ex = float(bnb_exact_pos["gross"]), float(bnb_exact_pos["cost"]), float(bnb_exact_pos["net_full"])
    losers_agg_exact = agg_pos_rows(losers)
    winners_agg_exact = agg_pos_rows(winners)
    eng_groups_net_exact_sum = sum(engines_summary[k]["net_exact"] for k in engine_groups)
    sec4 = {
        "interpretation_tag": wc.WIN_SPECS["W_all"]["interpretation_tag"],
        "exit_label_correction": {
            **corr_summary,
            "code_mechanism": f"provenance_v2_enabled=True（默认）时 reason = INITIAL_STOP_HIT if prov=='INITIAL' else BREAKEVEN_STOP_HIT（{code_loc['provenance_reason_rule']['ref']}）；is_true_initial_stop_close 优先级 stop_class_v2 > stop_provenance > v1 reason 回退（{code_loc['is_true_initial_stop_def']['ref']}）",
            "mislabelled_row_detail": mislabel_losses[0] if mislabel_losses else None,
            "mislabelled_exact_economics": {
                "gross_exact": float(bnb_exact_pos["gross"]), "cost_exact": float(bnb_exact_pos["cost"]), "net_pnl_full_exact": float(bnb_exact_pos["net_full"]),
                "gross_4dp": f"{float(bnb_exact_pos['gross']):+.4f}", "gross_7dp": f"{float(bnb_exact_pos['gross']):+.7f}",
                "cost_4dp": f"{float(bnb_exact_pos['cost']):.4f}", "cost_7dp": f"{float(bnb_exact_pos['cost']):.7f}",
                "net_4dp": f"{float(bnb_exact_pos['net_full']):+.4f}", "net_7dp": f"{float(bnb_exact_pos['net_full']):+.7f}",
            },
            "mislabelled_note": f"BNBUSDT:1798239600:LONG 开仓于 12-26 07:00 BJT（重启前旧代码 trend_capture），最终止损较入场价顺向移动 +0.1%（final_stop_move_pct=+0.001），毛额微正 {bnb_g_ex:+.4f}（精确 {bnb_g_ex:+.7f}）、双边成本 {bnb_c_ex:.4f}（精确 {bnb_c_ex:.7f}）后净 {bnb_n_ex:+.4f}（精确 {bnb_n_ex:+.7f}），被旧逻辑记为 INITIAL_STOP_HIT。重启后 stop_class_v2 修复已生效（W_new 0 误标）；上期 W_full 有 4 笔误标，本窗降至 1 笔且全部位于重启前。",
        },
        "loss_engines_summary": engines_summary,
        "prev_vs_current_engines_comparison": {
            "prev_W_full_by_reason": prev_wf["cuts"]["by_reason"],
            "prev_CBT_n_net": [prev_wf["cuts"]["by_reason"]["COST_BREAKEVEN_TIMEOUT"]["n"], prev_wf["cuts"]["by_reason"]["COST_BREAKEVEN_TIMEOUT"]["net"]],
            "curr_CBT_n_net": [len(cost_timeout_losses), r4(engines_summary["engine_B_cost_breakeven_timeout"]["net_exact"])],
            "reconciliation": {
                "four_groups_n": sum(engines_summary[k]["n"] for k in engine_groups),
                "four_groups_sum_net_exact": sum(engines_summary[k]["net_exact"] for k in engine_groups),
                "losers_n": len(losers), "losers_sum_net_exact": losers_agg_exact["net_exact"],
                "winners_n": len(winners), "winners_sum_net_exact": winners_agg_exact["net_exact"],
                "w_all_n": len(w_rows), "w_all_net_exact": eng_groups_net_exact_sum + winners_agg_exact["net_exact"],
                "four_groups_minus_losers_exact_residual": eng_groups_net_exact_sum - losers_agg_exact["net_exact"],
            },
            "conclusion": f"两台发动机格局明显变化：成本保本超时发动机（COST_BREAKEVEN_TIMEOUT）从上期 10 笔净 -46.3450 缩至本窗 {engines_summary['engine_B_cost_breakeven_timeout']['n']} 笔净 {engines_summary['engine_B_cost_breakeven_timeout']['net']:.4f}，不再是主要失血源；当前主发动机为真初始止损（TRUE_INITIAL_STOP 9 笔，占亏损总额绝大部分），主要来自 main_direct/main_probe 3–5x 杠杆方向单；另有 3 笔 1x q1_trend_launch 的 Q4 防御小亏合计不足 1 USDT。上述四类互斥完备覆盖 {len(losers)} 笔非盈利单（净合计 {losers_agg_exact['net']:.4f}），加 {len(winners)} 笔盈利单（{winners_agg_exact['net']:+.4f}）= 全部 {len(w_rows)} 笔净 {agg_pos_rows(w_rows)['net']:+.4f}（精确值相加，显示值有 ±0.0002 舍入差）。",
        },
        "losers_full_detail": losers,
        "losers_agg": agg_pos_rows(losers),
        "losers_breakdowns": {
            "by_symbol": group_detail(losers, lambda r: r["symbol"]),
            "by_side": group_detail(losers, lambda r: r["side"]),
            "by_channel": group_detail(losers, lambda r: r["channel"]),
            "by_channel_leverage": group_detail(losers, lambda r: f"{r['channel']}|{r['leverage']}x"),
            "by_pool_version_at_entry": group_detail(losers, lambda r: r["pool_version_at_entry"]),
            "by_session_asia_eu_us": group_detail(losers, lambda r: r["session_asia_eu_us"]),
            "by_weekday_bjt": group_detail(losers, lambda r: r["entry_weekday_bjt"]),
            "by_score_bucket": group_detail(losers, lambda r: r["score_bucket"]),
            "by_corrected_reason": group_detail(losers, lambda r: r["corrected_reason"]),
        },
        "all_W_all_breakdowns_key": "section4_losses（见 detail_cuts_W_all 字段；同时存于本键 cuts_W_all）",
        "cuts_W_all": detail_cuts["W_all"],
        "multi_dim_slice_caveat_note": (
            f"多维切片降权提示【描述性非独立证据】：各维度切片格多为 1–6 笔且彼此高度重叠，例如「周六」{detail_cuts['W_all']['by_weekday_bjt'].get('周六', {}).get('n')} 笔（净 {detail_cuts['W_all']['by_weekday_bjt'].get('周六', {}).get('net')} USDT）就是 `PRE_V2_OVERLAP` 预注册前同一批 4 笔（净 -41.8485 USDT）；"
            f"BJT 6 小时时段桶「12-18」（即每日 12:00–18:00 BJT 时段，非 12 月 18 日）{detail_cuts['W_all']['by_session_bjt_6h'].get('12-18', {}).get('n')} 笔净 {detail_cuts['W_all']['by_session_bjt_6h'].get('12-18', {}).get('net')} USDT，其中含大额亏损单（如 NEAR/ENA/TAO 等，明细见切片）；"
            "这些时段/星期/标的/通道切面只是同一批 23 笔交易的重复投影，而非相互独立的规律；本次未做多重比较校正，不得据此作为标的、星期或时段筛选/开关仓依据。"
        ),
        "consecutive_and_clusters": {
            "max_consecutive_nonwin_streak_by_exit_kline_order": best_streak,
            "max_streak_positions": [{"position_id": r["position_id"], "symbol": r["symbol"], "exit_kline_bjt": r["exit_kline_bjt"], "net_pnl_full": r["net_pnl_full"], "corrected_reason": r["corrected_reason"]} for r in best_list],
            "max_streak_total_net_usdt": r4(sum(r["net_pnl_full"] for r in best_list)),
            "losses_ge_3_within_2h_exit_wall_clusters_count": len(loss_close_2h_clusters),
            "loss_by_exit_utc_day": loss_by_utc_day,
            "loss_by_exit_bjt_day": loss_by_exit_bjt_day,
            "symbol_utc_day_block_size_distribution": dict(sorted(collections.Counter(collections.Counter(block_id_of(r["symbol"], r["entry_time"]) for r in w_rows).values()).items())),
            "symbol_utc_day_n_blocks": windows_stats_out["W_all"]["bootstrap"]["n_blocks"],
            "symbol_utc_day_n_eff_kish": windows_stats_out["W_all"]["bootstrap"]["n_eff_kish"],
            "independence_note": "23 笔平仓只落在 19 个 symbol|utc_day 簇中（4 个簇含 2 笔，15 个簇含 1 笔），Kish 有效样本量 n_eff=17.06；同标的同日/相近时段开仓共享方向敞口与同一行情驱动，N 笔 ≠ N 条独立信息。最大连续亏损/非盈利序列出现在窗口开头（前 5 笔连续亏），而按出场落账时间 2h 内 >=3 笔亏损的密集簇为 0（亏损时间上有错开，但同向做空/同一时段敞口仍具相关性）。",
        },
    }

    # ---- Section 5 score 信息量汇总 ----
    sec5 = {
        "interpretation_tag": "CROSS_V2_START_DESCRIPTIVE_RECONCILIATION_ONLY（W_all/W_new 跨 v2 起点；V2_OOS_INTERIM 为 INTERIM_MONITOR_NON_CONFIRMATORY）",
        "method": "Spearman + t 近似 p + 逐笔置换 p（seed=42, n_perm=4000）+ stat_tools.cluster_permutation_spearman 簇置换 p（symbol|utc_day 块，n_perm=4000, seed=42）+ 自实现簇 bootstrap rho 95% CI（n_boot=4000, seed=42）+ Kish n_eff + stat_tools mde_two_sided 与 Fisher-z rho 最小可检测效应（同 corr_bundle 公式）。",
        "method_note": "`cluster_permutation_spearman`（既有 `stat_tools`）对大小不等簇用 zip 配对会留下默认值 0.0 槽位；本窗按 entry_time 排序可复现 p=0.7958，改做保持块大小的 size-matched 置换 p≈0.791、不按 entry_time 排序 p≈0.781，均在 0.78–0.80 区间且远大于 0.05，‘不能拒绝零信息’结论不变（独立复核敏感性读数并列披露，主键 `p_cluster_perm` 保持既有 `stat_tools` 口径以便跨期索引）。",
        "by_window": {k: score_out[k] for k in ("W_all", "W_new", "PRE_V2_OVERLAP", "V2_OOS_INTERIM", "W_full_prev")},
        "comparison_with_prev_and_1212": {
            "prev_W_full_score_vs_net_full": prev_a["section6_signal_ab_gates_data"]["score_rank_corr"]["W_full"]["score_vs_net_full"],
            "baseline_1212_score_vs_pnl": {"rho": BASELINE_1212["score_vs_pnl_rho"], "p_perm": BASELINE_1212["score_vs_pnl_p_perm"], "n": 43},
            "statement": "本窗 W_all rho=+0.0568（簇置换 p=0.7958，95% 簇 bootstrap CI [-0.2670, 0.4045] 跨 0），W_new rho=+0.0448，V2_OOS_INTERIM（中期描述性）rho=+0.0088。点估计虽微正，但无法拒绝零信息原假设；与上期 W_full（rho=+0.1478, 簇 p=0.4686）及 12-12 基线（rho=-0.031, p_perm=0.842）一致，score 对已实现盈亏的横截面区分力持续未证实。按当前 n 的 Fisher-z 近似，80% 功效下最小可检测 |rho| 约 0.51–0.56，功效不足以识别弱相关。",
        },
        "V2_interim_non_confirmatory_note": "score_vs_net_full on V2_OOS_INTERIM 仅作 liveness/readiness 描述，不构成确认性 H 结论。",
    }

    # ---- Section 6 反事实、机制、冷却、AB、Gate 审计 ----
    # Gate / near_miss 加载（按处理 timestamp 在 [W0, CUT) 前缀安全过滤）
    gr_rows = []
    nm_rows = []
    dec_rows_by_kline_w = []
    dec_rows_by_proc_w = []
    seen_proc_key = set()
    dec_by_sym_ts = {}
    for d in days_scan:
        ym = d[:7]
        for fn, target in (("decisions.jsonl", None), ("gate_rejections.jsonl", gr_rows), ("near_misses.jsonl", nm_rows)):
            p = os.path.join(root, "logs", ym, d, fn)
            if not os.path.exists(p):
                continue
            for line in open(p, encoding="utf-8", errors="ignore"):
                if not line.strip():
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                ts = r.get("timestamp") or 0
                if target is None:
                    kt = (r.get("kline") or {}).get("timestamp")
                    if ts and W_ALL_LO <= ts < CUTOFF_TS:
                        k2 = (r.get("symbol"), ts)
                        if k2 not in seen_proc_key:
                            seen_proc_key.add(k2)
                            dec_rows_by_proc_w.append(r)
                        dec_by_sym_ts[(r.get("symbol"), ts)] = r
                    if kt and W_ALL_LO <= kt < CUTOFF_TS and ts < CUTOFF_TS:
                        dec_rows_by_kline_w.append(r)
                else:
                    if W_ALL_LO <= ts < CUTOFF_TS:
                        target.append(r)
    # gate 侧别与 kline_ts 关联：直接同 (symbol, timestamp) 匹配 decision；若缺，找同 ts 最近? 已验证绝大多数精确匹配
    gr_join_miss = 0
    gr_side_cnt = collections.Counter()
    gr_reason_v2_cnt = collections.Counter()
    gr_tags_deparam = collections.Counter()
    gr_cd_tags = collections.Counter()
    for r in gr_rows:
        dec = dec_by_sym_ts.get((r.get("symbol"), r.get("timestamp")))
        if dec is None:
            gr_join_miss += 1
        side_eff = r.get("intended_side") or (r.get("entry_context") or {}).get("side") or ((dec or {}).get("entry_context") or {}).get("side") or (dec or {}).get("side")
        gr_side_cnt[str(side_eff)] += 1
        gr_reason_v2_cnt[str(r.get("primary_reason_v2"))] += 1
        for t in (r.get("reason_tags") or []):
            t2 = re.sub(r"_-?\d+(?:\.\d+)?$", "_<NUM>", str(t))
            gr_tags_deparam[t2] += 1
            if "COOLDOWN" in str(t) or "CIRCUIT" in str(t):
                gr_cd_tags[str(t)] += 1

    # 因果冷却/熔断回放审计（严格按代码公式）
    all_closes_main = [r for r in ded_main if r.get("event") == "PAPER_CLOSE"]
    day_loss_limit = float(rc.get("portfolio_daily_loss_limit"))

    def causal_cooldowns(sym, ts_wall):
        recent = [r for r in all_closes_main if (r.get("recorded_at") or 0) <= ts_wall]
        s_post = [r for r in recent if r.get("symbol") == sym and ts_wall - 4 * 3600 <= int(r.get("timestamp") or 0) <= ts_wall and is_true_initial_stop_close(r)]
        f_post = bool(s_post) and (ts_wall < max(int(r["timestamp"]) for r in s_post) + 4 * 3600)
        s_roll = [r for r in recent if r.get("symbol") == sym and ts_wall - 48 * 3600 <= int(r.get("timestamp") or 0) <= ts_wall and is_true_initial_stop_close(r)]
        f_roll = len(s_roll) >= 2 and (ts_wall < max(int(r["timestamp"]) for r in s_roll) + 24 * 3600)
        closed_u = sorted([r for r in recent if int(r.get("timestamp") or 0) <= ts_wall], key=lambda r: int(r.get("timestamp") or 0))
        last2 = closed_u[-2:]
        f_port = len(last2) == 2 and all(is_true_initial_stop_close(r) for r in last2) and (ts_wall < int(last2[-1]["timestamp"]) + 2 * 3600)
        day_start = ts_wall - (ts_wall % 86400)
        rows_d = [r for r in closed_u if day_start <= int(r.get("timestamp") or 0) <= ts_wall]
        realized_d = sum(float(r.get("position_realized_pnl") or r.get("net_pnl") or 0.0) for r in rows_d)
        f_daily = realized_d <= day_loss_limit
        return f_post, f_roll, f_port, f_daily

    cd_audit = {
        "f_post_leaks_into_probe_direct": [], "f_roll_leaks_into_probe_direct": [], "f_port_leaks_into_probe_direct": [], "f_daily_leaks_into_probe_direct": [],
        "tag_tp": collections.Counter(), "tag_fp": collections.Counter(), "tag_total": collections.Counter(),
        "triggering_stop_rows_for_post_and_roll_tags": [],
        "probe_direct_decisions_total": 0, "main_paper_open_in_window_n": sum(1 for r in ded_main if r.get("event") == "PAPER_OPEN" and W_ALL_LO <= (r.get("entry_time") or 0) < CUTOFF_TS),
    }
    for r in dec_rows_by_proc_w:
        ts = int(r["timestamp"])
        sym = r["symbol"]
        f_post, f_roll, f_port, f_daily = causal_cooldowns(sym, ts)
        tags = set(r.get("reasons") or [])
        pairs_flag = [
            ("SYMBOL_POST_INITIAL_STOP_COOLDOWN", f_post, "post"),
            ("SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN", f_roll, "roll"),
            ("PORTFOLIO_CONSECUTIVE_INITIAL_STOP_CIRCUIT_BREAKER", f_port, "port"),
            ("PORTFOLIO_DAILY_LOSS_CIRCUIT_BREAKER", f_daily, "daily"),
        ]
        for tok, fl, kname in pairs_flag:
            has = tok in tags
            if has:
                cd_audit["tag_total"][kname] += 1
                if fl:
                    cd_audit["tag_tp"][kname] += 1
                else:
                    cd_audit["tag_fp"][kname] += 1
                if kname in ("post", "roll"):
                    # 找到触发该冷却的最近真初始止损行
                    cd_audit["triggering_stop_rows_for_post_and_roll_tags"].append({
                        "decision_symbol": sym, "decision_kline_bjt": wc.bjt_str(r["kline"]["timestamp"]), "decision_wall_bjt": wc.bjt_str(ts),
                        "tag": tok, "decision_action_after_control": r.get("action"),
                        "predicted_flag": fl,
                    })
        if r.get("action") in ("PROBE", "DIRECT"):
            cd_audit["probe_direct_decisions_total"] += 1
            if f_post:
                cd_audit["f_post_leaks_into_probe_direct"].append((sym, wc.bjt_str(ts)))
            if f_roll:
                cd_audit["f_roll_leaks_into_probe_direct"].append((sym, wc.bjt_str(ts)))
            if f_port:
                cd_audit["f_port_leaks_into_probe_direct"].append((sym, wc.bjt_str(ts)))
            if f_daily:
                cd_audit["f_daily_leaks_into_probe_direct"].append((sym, wc.bjt_str(ts)))
    cd_audit = {k: (dict(v) if isinstance(v, collections.Counter) else v) for k, v in cd_audit.items()}
    cd_audit["replay_boundary_notes"] = [
        (
            f"① 时间锚点边界【代码事实】：冷却/熔断窗口与阈值比较的时间锚点是平仓行 `row.timestamp`（平仓 K 线 bar 开盘时间，见 `recent_closed_trades`/`recent_closed_trades_all` 的 ts 过滤与 `latest_stop_ts` 取值，"
            f"`{code_loc['recent_closed_only_close_events']['ref']}`、`{code_loc['cooldown_latest_stop_ts_bar_ts']['ref']}`），而非落账墙钟 `recorded_at`（决策侧 until_ts 用决策 timestamp 墙钟）。"
            "因此 4h 冷却严格含义是「距平仓 bar 开盘 4 小时」而非「距实际平仓落账墙钟 4 小时」：若出现迟到补账且携带较早旧 `timestamp` 的平仓行，只要该行满足 `ts <= ts_wall` 被纳入，`ts_wall` 可能已越过 `timestamp + 4h` 从而使冷却立刻失效（【推论】边界情形；本窗 QNT 追赶腿为 TP2/TP3 止盈非初始止损，不触发真止损冷却，对冷却结果无影响）。"
        ),
        (
            f"② 日亏熔断累计口径边界【代码事实】：`position_realized_pnl` 是持仓累计已实现字段，且 `_portfolio_daily_loss_circuit_active` 经 `recent_closed_trades_all` 汇总时该方法仅保留 `PAPER_CLOSE`（"
            f"`{code_loc['recent_closed_all_only_close_events']['ref']}`，累加见 `{code_loc['daily_circuit_position_realized_sum']['ref']}`）——`PAPER_REDUCE` 减仓行不直接入谓词列表，其盈亏通过后续最终 `PAPER_CLOSE` 行携带的持仓累计 `position_realized_pnl` 间接带入（若同日仅有 REDUCE 尚无 CLOSE，则该部分已实现盈亏当日暂不计入日亏熔断谓词）。本报告离线重放与生产代码公式完全一致。"
        ),
        "③「漏放 0」口径边界：上述 4 项「漏放 = 0」严格仅指信号级 pre-control 命中谓词后**最终动作仍为 PROBE/DIRECT** 的 26 条决策中无一漏拦，不代表被降级为 WATCH 的候选或其他 gate 环节未拦截，也不代表全部 NO_TRADE/WATCH 决策均带冷却标签。",
    ]
    cd_audit["summary_verdict"] = (
        f"按 decision.timestamp（墙钟处理时刻）与账本 row.timestamp（平仓 K 线开盘时间）严格重放代码谓词：对最终仍为 PROBE/DIRECT 的 {cd_audit['probe_direct_decisions_total']} 条决策（「漏放 0」严格仅指这 26 条最终仍为 PROBE/DIRECT 的决策），4h 单次冷却漏放={len(cd_audit['f_post_leaks_into_probe_direct'])}、48h>=2 滚动 24h 冷却漏放={len(cd_audit['f_roll_leaks_into_probe_direct'])}、2h 连续 2 真止损组合熔断漏放={len(cd_audit['f_port_leaks_into_probe_direct'])}、UTC 日亏损熔断漏放={len(cd_audit['f_daily_leaks_into_probe_direct'])}；已打标签的误报（假阳性）合计="
        f"{sum(cd_audit['tag_fp'].values())}。26 条信号级 PROBE/DIRECT 中 3 条带 SYMBOL_POSITION_ALREADY_OPEN 未新开仓，对应主账本 23 笔 PAPER_OPEN，与 entry_time 落窗数精确一致。"
    )
    bnb_row = close_map.get("BNBUSDT:1798239600:LONG") or {}
    cd_audit["R04_BNB_v1_fallback_check"] = {
        "is_true_initial_stop_close_on_BNB_v1_row": is_true_initial_stop_close(bnb_row),
        "reason": "BNB 行无 stop_provenance / stop_class_v2，is_true_initial_stop_close 第 4 优先级回退 reason=='INITIAL_STOP_HIT' 返回 True（源码见 code_locations.is_true_v1_fallback）；但 BNB 在冷却 4h 内无任何新主账本同标的开仓，故对实际开仓零污染【代码事实+日志实跑】。",
    }

    # AB 配对（book 自然全闭合全腿 net_pnl_full，配对键 signal_id 用 symbol:entry:side 统一跨臂）
    pl_all = ledger_pos_objs_map["ab_legacy"]
    pt_all = ledger_pos_objs_map["ab_trend_capture"]

    def ab_recs(lst):
        return [{
            "symbol": p["symbol"], "bar_open_time": int(p["entry_time"]), "side": p["side"],
            "signal_id": f"{p['symbol']}:{int(p['entry_time'])}:{p['side']}", "entry_config_hash": m26["config_sha256"],
            "entry_channel": p["channel"], "admin_net_full": p["net_full"], "net_full": p["net_full"],
            "natural_net_full": p["net_full"], "closed": True, "right_censored_at_horizon": False,
        } for p in lst]

    ab_pair_out = collections.OrderedDict()
    for subset_tag, pred in (
        ("W_all_ALL_incl_mirror", lambda p: True),
        ("W_all_NON_MIRROR", lambda p: p["channel"] != "mirror_ab_sample"),
        ("W_all_MIRROR_ONLY", lambda p: p["channel"] == "mirror_ab_sample"),
    ):
        for wn in ("W_all", "V2_OOS_INTERIM"):
            if subset_tag != "W_all_ALL_incl_mirror" and wn == "V2_OOS_INTERIM":
                continue
            spec = wc.WIN_SPECS[wn]
            A = [p for p in pl_all if p["closed"] and p["entry_time"] and spec["lo"] <= p["entry_time"] < spec["hi"] and pred(p)]
            B = [p for p in pt_all if p["closed"] and p["entry_time"] and spec["lo"] <= p["entry_time"] < spec["hi"] and pred(p)]
            pr = pair_positions({"A": ab_recs(A), "B": ab_recs(B)}, baseline_arm="A", treatment_arm="B")
            pairs = pr["pairs"]
            diffs = [p["diff_treatment_minus_control"] for p in pairs]
            pos_d = sorted([d for d in diffs if d > 1e-9], reverse=True)
            both_w = sum(1 for p in pairs if p["baseline_net"] > 0 and p["treatment_net"] > 0)
            both_l = sum(1 for p in pairs if p["baseline_net"] <= 0 and p["treatment_net"] <= 0)
            a_l_bw = sum(1 for p in pairs if p["baseline_net"] <= 0 and p["treatment_net"] > 0)
            a_w_bl = sum(1 for p in pairs if p["baseline_net"] > 0 and p["treatment_net"] <= 0)
            # 找 B 未配对 position_id
            keys_a = {(p["symbol"], int(p["entry_time"]), p["side"]) for p in A}
            unpaired_b = [
                {"position_id": p["position_id"], "channel": p["channel"], "exit_mode": p["exit_mode"], "net_pnl_full": r4(p["net_full"]), "entry_time_bjt": wc.bjt_str(p["entry_time"])}
                for p in B if (p["symbol"], int(p["entry_time"]), p["side"]) not in keys_a
            ]
            neg_d = sorted([d for d in diffs if d < -1e-9])
            zero_d_n = sum(1 for d in diffs if abs(d) <= 1e-9)
            sum_pos_d = sum(pos_d)
            top2_neg_abs_sum = sum(sorted([-d for d in neg_d], reverse=True)[:2])
            sum_abs_neg_d = sum(-d for d in neg_d)
            sum_diff_raw = sum(diffs)
            if pos_d:
                _conc_note = (
                    f"本子集正差改善集中度（按本集实算）：Top1 正差 {pos_d[0]:.4f} / 全部 {len(pos_d)} 笔正差之和 {sum_pos_d:.4f} = {pos_d[0]/sum_pos_d*100:.2f}%"
                    + ("（仅 1 笔正差，正差 100% 单点集中）" if len(pos_d) == 1 else "（右尾正改善集中于少数单）")
                    + f"；非零负差 {len(neg_d)} 笔（合计 {sum(neg_d):.4f}），零差 {zero_d_n} 笔，净差 sum_diff={sum_diff_raw:.4f}。"
                )
            else:
                _conc_note = f"本集无正差（正差 0 笔），负差 {len(neg_d)} 笔（合计 {sum(neg_d):.4f}），零差 {zero_d_n} 笔，净差 sum_diff={sum_diff_raw:.4f}。"
            _entry_out = {
                "interpretation_tag": "INTERIM_MONITOR_NON_CONFIRMATORY" if wn == "V2_OOS_INTERIM" else "DESCRIPTIVE_NON_CONFIRMATORY",
                "endpoint_note": "账本已自然闭合全腿 net_pnl_full（截止时全部闭合，无右删失）；非 8h 行政 MTM，主统计为自然生命周期闭合配对敏感性口径",
                "A_arm": "ab_legacy", "B_arm": "ab_trend_capture", "four_cell_raw_from_pair_positions": pr["four_cell"],
                "A_start_n": len(A), "A_sum_net": r4(sum(p["net_full"] for p in A)),
                "B_start_n": len(B), "B_sum_net": r4(sum(p["net_full"] for p in B)),
                "n_paired": len(pairs), "unpaired_B_rows": unpaired_b,
                "paired_sum_A": r4(sum(p["baseline_net"] for p in pairs)), "paired_sum_B": r4(sum(p["treatment_net"] for p in pairs)),
                "sum_diff": r4(sum_diff_raw), "sum_diff_exact": sum_diff_raw, "mean_diff_B_minus_A": r4(pr["mean_diff"]), "ci95_mean_diff": [r4(x) for x in pr["ci95"]],
                "n_clusters": pr["n_clusters"], "mde": r4(pr["mde"]), "mde_exact": pr["mde"],
                "four_grid_paired": {"both_win": both_w, "both_nonwin": both_l, "A_nonwin_B_win": a_l_bw, "A_win_B_nonwin": a_w_bl},
                "concentration": {
                    "sum_of_positive_diffs": r4(sum_pos_d), "sum_of_positive_diffs_exact": sum_pos_d,
                    "top1_positive_diff": r4(pos_d[0] if pos_d else 0.0),
                    "positive_diffs_count": len(pos_d), "negative_diffs_count": len(neg_d), "zero_diffs_count": zero_d_n,
                    "sum_of_negative_diffs": r4(sum(neg_d)), "sum_of_negative_diffs_exact": sum(neg_d),
                    "top2_negative_diffs_abs_sum": r4(top2_neg_abs_sum),
                    "top2_neg_share_of_abs_net_sum_diff": r4(top2_neg_abs_sum / abs(sum_diff_raw), 4) if abs(sum_diff_raw) > 1e-12 else None,
                    "top2_neg_share_of_abs_all_negative_diffs": r4(top2_neg_abs_sum / sum_abs_neg_d, 4) if sum_abs_neg_d > 1e-12 else None,
                    "top1_share_of_positive_diffs_sum": r4(pos_d[0] / sum_pos_d, 4) if pos_d else None,
                    "note": _conc_note,
                },
            }
            if subset_tag == "W_all_NON_MIRROR" and wn == "W_all":
                _pairs_neg_sorted = sorted(pairs, key=lambda p: p["diff_treatment_minus_control"])
                _cut_profit_to_loss = [p for p in pairs if p["baseline_net"] > 0 and p["treatment_net"] <= 0]
                _cut_sum_diff = sum(p["diff_treatment_minus_control"] for p in _cut_profit_to_loss)
                _cut_detail_list = [
                    {"signal_id": f"{p['symbol']}:{int(p['bar_open_time'])}:{p['side']}" if "bar_open_time" in p else str(p.get("signal_id")), "symbol": p.get("symbol"), "baseline_net": p["baseline_net"], "treatment_net": p["treatment_net"], "diff": p["diff_treatment_minus_control"]}
                    for p in _cut_profit_to_loss
                ]
                _top2_neg_pairs = _pairs_neg_sorted[:2]
                _top2_neg_detail = [{"symbol": p.get("symbol"), "signal_id": str(p.get("signal_id")), "baseline_net": p["baseline_net"], "treatment_net": p["treatment_net"], "diff": p["diff_treatment_minus_control"]} for p in _top2_neg_pairs]
                _mean_d_nm = pr["mean_diff"]
                _mde_nm = pr["mde"]
                _entry_out["non_mirror_21_descriptive_profile"] = {
                    "interpretation_tag": "DESCRIPTIVE_NON_CONFIRMATORY_EXPLORATORY_ONLY",
                    "n_paired": len(pairs), "mean_diff_B_minus_A": r4(_mean_d_nm), "ci95_mean_diff": [r4(x) for x in pr["ci95"]],
                    "n_clusters": pr["n_clusters"], "mde": r4(_mde_nm), "abs_mean_diff": r4(abs(_mean_d_nm)),
                    "mde_greater_than_abs_mean_diff_underpowered": bool(_mde_nm > abs(_mean_d_nm)),
                    "zero_n": zero_d_n, "nonzero_n": len(pos_d) + len(neg_d), "positive_n": len(pos_d), "negative_n": len(neg_d),
                    "top2_negative_pairs": _top2_neg_detail,
                    "top2_neg_abs_sum": r4(top2_neg_abs_sum),
                    "top2_neg_share_of_abs_net_sum_diff_pct": r4(top2_neg_abs_sum / abs(sum_diff_raw) * 100, 2) if abs(sum_diff_raw) > 1e-12 else None,
                    "top2_neg_share_of_abs_all_negative_diffs_pct": r4(top2_neg_abs_sum / sum_abs_neg_d * 100, 2) if sum_abs_neg_d > 1e-12 else None,
                    "sum_diff": r4(sum_diff_raw), "sum_of_negative_diffs": r4(sum(neg_d)),
                    "baseline_win_treatment_loss_pairs": _cut_detail_list,
                    "baseline_win_treatment_loss_sum_diff": r4(_cut_sum_diff),
                    "baseline_win_treatment_loss_sum_diff_exact": _cut_sum_diff,
                    "descriptive_note": (
                        f"AB tc（B）相对 legacy（A）非镜像 21 对自然闭合配对：mean_diff={_mean_d_nm:.4f}、95% CI={[r4(x) for x in pr['ci95']]}、{pr['n_clusters']} 簇、MDE={_mde_nm:.4f} > |mean_diff|={abs(_mean_d_nm):.4f}（效应量低于本样本最小可检测效应，统计功效不足）。"
                        f"配对差值分布为 {zero_d_n} 零差 / {len(pos_d)+len(neg_d)} 非零差（其中 {len(pos_d)} 正、{len(neg_d)} 负）。"
                        f"负差最大两笔（{_top2_neg_detail[0]['symbol']} { _top2_neg_detail[0]['diff']:.4f}、{_top2_neg_detail[1]['symbol']} {_top2_neg_detail[1]['diff']:.4f}）绝对值合计 {top2_neg_abs_sum:.4f}，占净差绝对值 |{sum_diff_raw:.4f}| 的 {top2_neg_abs_sum/abs(sum_diff_raw)*100:.2f}%（若占全部负差绝对值之和 |{sum(neg_d):.4f}| 则为 {top2_neg_abs_sum/sum_abs_neg_d*100:.2f}%）。"
                        f"保本机制将 {len(_cut_profit_to_loss)} 笔原本盈利持仓砍成亏损（" + "、".join(f"{p['symbol']} {p['baseline_net']:.4f}→{p['treatment_net']:.4f}（差 {p['diff_treatment_minus_control']:.4f}）" for p in _cut_profit_to_loss) + f"），合计差值 {_cut_sum_diff:.4f}（约 -14.31）。"
                        "同时 AB trend_capture 臂绑定 `early_be_pilot` 等多因素共线（非 trend_capture 单变量效应），故该配对不作「trend_capture 显著差于 legacy」的推断性结论，仅作不支持切换的探索性旁证；R-16 NO-GO 红线维持不变。"
                    ),
                }
            ab_pair_out[f"{subset_tag}__{wn}"] = _entry_out

    ab_audit = {
        "pairing_results": ab_pair_out,
        "pollution_and_asymmetry": {
            "AB_ledgers_not_pure_main_mirror": f"AB legacy 的 W_all 平仓 {len([p for p in pl_all if p['closed'] and p['entry_time'] and W_ALL_LO <= p['entry_time'] < CUTOFF_TS])} 笔中有 {sum(1 for p in pl_all if p['closed'] and p['entry_time'] and W_ALL_LO <= p['entry_time'] < CUTOFF_TS and p['channel'] == 'mirror_ab_sample')} 笔是 channel=mirror_ab_sample（mirror_ab_notional=50 USDT 的镜像采样仓，未舍入净额合计 {sum(float(p['net_full']) for p in pl_all if p['closed'] and p['entry_time'] and W_ALL_LO <= p['entry_time'] < CUTOFF_TS and p['channel'] == 'mirror_ab_sample'):.4f} U），非镜像仓仅 {len(abl_nonmir_pids_set)} 笔（未舍入净额合计 {sum(float(p['net_full']) for p in abl_w_all_nonmir):.4f} U，为主账本同窗口 23 笔的子集）；因此 AB legacy 总平仓数（119）远大于主账本（23），不可拿 AB legacy 整体净值直接代表主账本。",
            "mirror_sample_exact_net_sum_W_all": sum(float(p["net_full"]) for p in pl_all if p["closed"] and p["entry_time"] and W_ALL_LO <= p["entry_time"] < CUTOFF_TS and p["channel"] == "mirror_ab_sample"),
            "non_mirror_exact_net_sum_W_all": sum(float(p["net_full"]) for p in abl_w_all_nonmir),
            "ab_legacy_W_all_exact_net_sum": sum(float(p["net_full"]) for p in pl_all if p["closed"] and p["entry_time"] and W_ALL_LO <= p["entry_time"] < CUTOFF_TS),
            "non_mirror_21_is_exact_subset_of_main_23": abl_nonmir_pids_set.issubset(main_w_pids_set),
            "main_23_minus_ab_legacy_non_mirror_pids": sorted(main_w_pids_set - abl_nonmir_pids_set),
            "ab_legacy_non_mirror_vs_main_pids": {
                "main_non_mirror_or_all_pids_n": len(main_w_pids_set),
                "ab_legacy_non_mirror_n": len(abl_nonmir_pids_set),
                "in_main_not_in_ab_legacy_nonmirror": sorted(main_w_pids_set - abl_nonmir_pids_set),
                "in_ab_legacy_nonmirror_not_in_main": sorted(abl_nonmir_pids_set - main_w_pids_set),
                "reason_for_missing_BNB": "BNBUSDT:1798239600:LONG 在 AB legacy 账本文件中 0 行（该臂当时未开此仓）；ENAUSDT:1798508700:LONG 亦 0 行。AB tc 臂非镜像 entry 集与主账本 23 笔完全一致（23/23），AB legacy 缺这 2 笔（大概率受其 98 笔镜像仓占用持仓槽位/互斥预算影响【推论】）。",
            },
            "legacy_arm_exit_mode_pollution_pre_restart": {
                "count_in_ab_legacy_W_all": 1,
                "position": "UNIUSDT:1798225200:SHORT（channel=q1_trend_launch，exit_mode=trend_capture，net=-0.1739，entry 12-26 03:00 BJT 重启前）",
                "post_restart_legacy_arm_trend_capture_count": sum(1 for p in pl_all if p["closed"] and p["entry_time"] and V2_RESTART_PROCESS_START_TS <= p["entry_time"] < CUTOFF_TS and p["exit_mode"] == "trend_capture"),
                "mechanism": "重启前旧代码未对实验臂强制 enforce_ledger_exit_mode，q1_trend_launch 通道配置 dry_run_q1_trend_launch_exit_mode=trend_capture 可让 legacy 臂单笔走 trend_capture；9814ae6 后 build_paper_exit_ab_ledgers 两臂 enforce_ledger_exit_mode=True，重启后 AB legacy 0 笔 trend_capture【代码事实+日志实跑】。",
            },
            "trend_capture_arm_confounders": "ab_trend_capture 臂并非只改 legacy→trend_capture 单一变量：build_paper_exit_ab_ledgers 给该臂同时设置了 early_breakeven_enabled=mirror_ab_payoff_pilot_enabled=True（trigger_r=1.0），且臂内还混入 98 笔 trend_capture 的 mirror_ab_sample 仓。非镜像配对中 trend_capture 同时受到'趋势出场 + 1R 提前保本'两因素叠加（本窗已见 early_be 在 UNI/ENA 上将 +6.39/+5.07 变为负净值的模拟与实跑痕迹）。",
            "pairing_stat_caveat": "自然生命周期全腿闭合配对为非确认性机制审计，且各子集样本小（非镜像仅 21 对）、MDE 大于效应点估计、B 臂多因素共线（非单变量效应），未按 H3 预注册确认性 Holm 规则读数；本报告不使用「显著差于」等确认性推断措辞，仅作探索性旁证，不能据此宣布 GO/PASS 或直接切换主账本 exit_mode（R-16 红线 NO-GO 不变）。",
        },
    }

    # Gate / near-miss 汇总
    nm_reason_top = collections.Counter(str(r.get("primary_reason")) for r in nm_rows)
    gates_out = {
        "denominator_definitions": {
            "gate_rejections_jsonl_row_unit": "每条 action∈{NO_TRADE, WATCH} 的决策写 1 行（同日已验证 dec NO_TRADE+WATCH 数 = gr 行数），分母单位是'标的×15m 评估周期'，不是独立交易信号；同一标的连续 15m 重复出现高度自相关",
            "W_all_gate_rejection_rows_by_wall_timestamp": len(gr_rows),
            "W_all_gate_rejection_action_counts": dict(collections.Counter(r.get("action") for r in gr_rows)),
            "gate_join_missing_decision_rows": gr_join_miss,
            "W_all_decisions_by_processing_timestamp_unique": len(dec_rows_by_proc_w),
            "W_all_decisions_by_processing_timestamp_action_counts": dict(collections.Counter(r.get("action") for r in dec_rows_by_proc_w)),
            "W_all_decisions_by_kline_ts_rows": len(dec_rows_by_kline_w),
            "W_all_decisions_by_kline_ts_unique_symbol_kline": len({(r["symbol"], r["kline"]["timestamp"]) for r in dec_rows_by_kline_w}),
            "summary_gate_rejections_by_layer_pinned_session_since_restart": PINNED_SUMMARY_CUTOFF["gate_rejections_by_layer"],
            "summary_gate_rejections_by_layer_sum": sum(PINNED_SUMMARY_CUTOFF["gate_rejections_by_layer"].values()),
            "summary_decision_counts_pinned_session_since_restart": PINNED_SUMMARY_CUTOFF["decision_counts"],
            "summary_vs_file_reconciliation": "summary.json 的 decision_counts 为进程会话累计（重启清零），PROBE+DIRECT=22 加上重启前 PROBE/DIRECT 4 条 = 本窗处理时刻落窗的 26 条 PROBE/DIRECT，精确吻合；而 gate_rejections_by_layer 各层求和（10360）大于 NO_TRADE+WATCH 决策数（9736），因为该 dict 是各层拒绝原因标签的多标签计数而非互斥决策数。文件近端匹配以 gate_rejections.jsonl 行为准。",
            "near_miss_n_actual": len(nm_rows),
            "summary_near_miss_count_pinned": PINNED_SUMMARY_CUTOFF["near_miss_count"],
            "near_miss_denominator": "near_misses.jsonl 为接近门槛/观察名单子集（WATCH 及部分 NO_TRADE），不是全部候选分母；summary.near_miss_count=326 为重启后本会话累计（与 W_all 文件窗口含重启前段口径不同）",
        },
        "side_skew": {
            "gate_rejections_effective_side_counts": dict(gr_side_cnt),
            "near_misses_intended_side_counts": dict(collections.Counter(str(r.get("intended_side")) for r in nm_rows)),
            "near_miss_long_share_pct": r4(sum(1 for r in nm_rows if r.get("intended_side") == "LONG") / len(nm_rows) * 100, 2),
            "interpretation": "多头受 long_threshold_offset=10.0 惩罚（direct_threshold=82 → 多头有效门槛 92 附近，具体叠加规则见 entry_chain），near-miss 中 LONG 占约 69.5%，但近失计数本身是重复周期快照，不等于 253 个独立多头信号。",
        },
        "gate_primary_reason_v2_top15": gr_reason_v2_cnt.most_common(15),
        "gate_reason_tags_deparameterized_top15": gr_tags_deparam.most_common(15),
        "near_miss_primary_reason_top10": nm_reason_top.most_common(10),
        "near_miss_score_min_median_max": [r4(min(r["score"] for r in nm_rows), 4), r4(st.median(r["score"] for r in nm_rows), 4), r4(max(r["score"] for r in nm_rows), 4)],
        "cooldown_tags_in_gate_files": dict(gr_cd_tags),
    }

    sec6 = {
        "interpretation_global": "全部为固定入场/离线配对描述性或探索性分析；本报告不计算确认性 H1/H4/H5 Holm p_adj，不宣布 GO/PASS/FALSIFIED，不作为直接改参依据。",
        "counterfactual_scenarios_W_all_from_C": cj["counterfactual_scenarios_W_all"],
        "counterfactual_scenarios_V2_OOS_INTERIM_from_C": cj["counterfactual_scenarios_V2_OOS_INTERIM"],
        "early_be_placebo_from_C": cj["early_be_placebo"],
        "simulator_vs_book_calibration_from_C": {k: v for k, v in cj["simulator_vs_book_calibration"].items() if k != "rows"} | {"rows_sample_note": f"完整逐对校准共 {len(cj['simulator_vs_book_calibration']['rows'])} 行见 C-JSON simulator_vs_book_calibration.rows"},
        "concentration_lesson_comparison": {
            "prev_report_70_83pct_lesson": "上期 H4 改善 Top1（BTW 18.8335）占配对改善净差总和 26.5887 的 70.83%（closure report:528），集中度假象是上周否决 H4 的关键证据。",
            "current_H4_primary": {
                "sum_diff": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["sum_diff"],
                "mean_diff": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["mean_diff"],
                "ci95_diff": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["ci95_diff"],
                "diff_pos_neg_zero": [cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["diff_pos_n"], cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["diff_neg_n"], cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["diff_zero_n"]],
                "sum_of_positive_diffs": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["concentration"]["sum_of_positive_diffs"],
                "top1_share_of_positive_diffs_sum": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["concentration"]["top1_share_of_sum_positive_diffs"],
                "nonzero_pairs_detail": [p for p in cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]["pairs_detail"] if abs(p["diff"]) > 1e-9],
            },
            "current_H4_second_fill": {
                "mean_diff": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__tp_first_and_open_gap_stress"]["mean_diff"],
                "ci95_diff": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__tp_first_and_open_gap_stress"]["ci95_diff"],
                "sum_diff": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__tp_first_and_open_gap_stress"]["sum_diff"],
                "top1_share_of_positive_diffs_sum": cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__tp_first_and_open_gap_stress"]["concentration"]["top1_share_of_sum_positive_diffs"],
            },
            "lesson_verdict": "主 fill 口径 early_be_1r 净差为负（mean=-0.4741，CI [-1.3392, 0.3245] 跨 0），23 对中仅 1 对改善、2 对恶化、20 对不变；唯一正改善（ENA 超时变保本 +3.4075）占正差之和 100%，却把两笔原本赚钱的 POST_TP_BE 赢家（UNI +6.39→-1.58、ENA +5.07→-1.28）砍成亏损，右尾保留率 0.9094、5% 左尾差 -5.7078 USDT（突破 prereg H4 锁定 -5 USDT 下限方向）。第二 fill 虽 mean=+0.1482，CI=[0.0000, 0.4868] 下界贴 0 且 100% 正差仍来自同一笔 +3.4075。集中度问题比上期 70.8% 更极端（正差 100% 单点）。",
        },
        "stop_width_scenarios_note": (
            "止损 0.75x/1.25x 已修复'同 profile 名导致 pair_positions 字典 key 碰撞'的实现问题（该内部 arm key 碰撞修复在 C-JSON 生成前已完成；本轮重跑 C-JSON 与上版逐字节一致、sha256 不变）。"
            f"固定数量口径紧止损 mean={cj['counterfactual_scenarios_W_all']['stop_tight_0_75x__fixed_quantity']['mean_diff']}（CI {cj['counterfactual_scenarios_W_all']['stop_tight_0_75x__fixed_quantity']['ci95_diff']} 跨 0，左尾 {cj['counterfactual_scenarios_W_all']['stop_tight_0_75x__fixed_quantity']['left_tail_5pct_diff']} 恶化）而固定 1R 缩量口径紧止损 mean={cj['counterfactual_scenarios_W_all']['stop_tight_0_75x__fixed_1R_risk_scaled_qty']['mean_diff']}（缩量后盈利被摊薄且未避开宽后成本）；"
            f"宽止损 1.25x 固定 1R 缩量 mean={cj['counterfactual_scenarios_W_all']['stop_wide_1_25x__fixed_1R_risk_scaled_qty']['mean_diff']}（CI {cj['counterfactual_scenarios_W_all']['stop_wide_1_25x__fixed_1R_risk_scaled_qty']['ci95_diff']} 跨 0，Top1 正差占正差和 {cj['counterfactual_scenarios_W_all']['stop_wide_1_25x__fixed_1R_risk_scaled_qty']['concentration']['top1_share_of_sum_positive_diffs']:.4f}）。"
            f"所有止损变体均点估计/CI 不稳定且 MDE 远大于目标效应，且 R-08 放宽止损属红线 NO-GO，严禁据此改线上止损。"
            f"执行假设边界【代码事实】：0.75x/1.25x 四个变体仅在精确止损价主 fill `paper_stop_exact_legacy_order`（`FILL_ASSUMPTIONS[0]`，C 脚本 `{code_loc['stop_variant_fill_fa0_c']['ref']}`，止损距 `stop_pct` 经 `min_stop`/`max_stop` 截断见 `{code_loc['stop_min_max_clamp_c']['ref']}`）下评估——"
            f"该 fill 下止损成交价恒为 `stop_price`（`exit_sim.py` 注释 `{code_loc['exit_sim_paper_stop_comment']['ref']}`、成交价赋值 `{code_loc['exit_sim_fill_stop_price']['ref']}`），未施加跳空穿价第二 fill（开盘价越过止损按更差开盘价成交）压力；"
            "紧止损对跳空穿价与滑点最敏感的尾部情景恰是压力最大的方向，因此紧止损尾部恶化风险在本主 fill 口径下可能被低估（H4 early_be 有第二 fill 并列压力披露，止损宽度变体没有）。"
        ),
        "fixed_entry_bias_and_simulator_disclosure": cj["method"]["fixed_entry_bias_note"] + "；" + cj["simulator_vs_book_calibration"]["note"] + "；另外反事实模拟手续费/滑点口径为 exit_sim 锁定值（fee 5bps+slip 5bps 与配置常数一致，未含资金费）。",
        "cooldown_and_circuit_causal_audit": cd_audit,
        "R10_tighten_cooldown_verdict": "R-10（立即收紧冷却上线）维持 NO-GO【纪律裁决】：现行冷却对最终 PROBE/DIRECT 漏放为 0，收紧冷却属改交易规则，须走预注册 OOS（且 prereg v2 将 H8 冷却候选列为 exploratory_only，带随机假止损时间戳安慰剂）。",
        "ab_mechanism_audit": ab_audit,
        "gates_and_near_miss_audit": gates_out,
    }

    # ---- Section 7 未平仓与生命周期（QNT） ----
    qnt_pos_main = [p for p in pos_main if p["symbol"] == "QNTUSDT" and p["position_id"] == "QNTUSDT:1796932800:SHORT"][0]
    qnt_ded_legs_all = [r for r in ded_main if r.get("position_id") == "QNTUSDT:1796932800:SHORT"]
    qnt_legs_detail = [
        {"event": r["event"], "reason": r.get("reason"), "fraction": r.get("fraction"), "price": r.get("price"),
         "net_pnl_full": r.get("net_pnl_full"), "net_pnl": r.get("net_pnl"), "fee": r.get("fee"), "slippage": r.get("slippage"),
         "entry_cost_share": r.get("entry_cost"), "timestamp_kline_bjt": wc.bjt_str(r.get("timestamp")), "recorded_at_bjt": wc.bjt_str(r.get("recorded_at")),
         "stop_class_v2": r.get("stop_class_v2"), "stop_provenance": r.get("stop_provenance")}
        for r in sorted(qnt_ded_legs_all, key=lambda x: (x.get("recorded_at") or 0))
    ]
    qnt_shadow = json.load(open(os.path.join(root, "reports/strategy_optimization/20261226T074244Z-closure/stages/qnt.json"), encoding="utf-8"))
    qnt_win_legs = [
        r for r in qnt_legs_detail if r["event"] in ("PAPER_CLOSE", "PAPER_REDUCE") and r["recorded_at_bjt"] >= wc.bjt_str(W_ALL_LO)
    ]
    # 更稳妥用 epoch 过滤
    qnt_win_raw = [r for r in qnt_ded_legs_all if r.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE") and W_ALL_LO <= (r.get("recorded_at") or 0) <= CUTOFF_TS]
    qnt_sum_nf_win = sum(float(r.get("net_pnl_full") or 0) for r in qnt_win_raw)
    qnt_sum_np_win = sum(float(r.get("net_pnl") or 0) for r in qnt_win_raw)

    # 四账本截止未平仓核对（读截止快照常数 + 对 position_id 合并后的回放）
    end_open_check = collections.OrderedDict()
    for lname, sub, _label in ledger_specs:
        tr_l = ledger_tr_map[lname]
        bypid = collections.defaultdict(list)
        for r in tr_l:
            bypid[r["position_id"]].append(r)
        uncl_bypid = []
        for pid, lrows in bypid.items():
            has_close = any(x.get("event") == "PAPER_CLOSE" for x in lrows)
            # 以最后一个事件是否为 OPEN（无 CLOSE）判定
            lrows_s = sorted(lrows, key=lambda x: x.get("recorded_at") or 0)
            if lrows_s and lrows_s[-1].get("event") == "PAPER_OPEN":
                uncl_bypid.append(pid)
        end_open_check[lname] = {
            "cutoff_snapshot_open_positions_pinned": wc.VERIFIED_CUTOFF_SNAPSHOT_REFERENCE[lname]["open_positions"],
            "cutoff_snapshot_unrealized_pnl_pinned": wc.VERIFIED_CUTOFF_SNAPSHOT_REFERENCE[lname]["unrealized_pnl"],
            "unclosed_positions_by_position_id_event_replay_n": len(uncl_bypid),
            "unclosed_position_ids": uncl_bypid,
            "paper_positions_json_content_note": "已核实截止快照 paper_positions.json 为 {}（len=0）",
            "pool_external_symbols_at_cutoff_pinned": PINNED_SUMMARY_CUTOFF["dry_run_assumptions_selected"]["pool_external_position_management"]["external_symbols"],
        }

    sec7 = {
        "end_of_window_open_positions_all_ledgers": end_open_check,
        "end_of_window_conclusion": "截止 CUTOFF（2027-01-01 15:15 BJT）四个账本 open_positions 全部 = 0、未实现盈亏 = 0、paper_positions.json 均为 {}、池外 external_symbols=[]；主账本 cohort 内窗口开仓未平仓数 = 0。无任何第二个 QNT 式掉出池脱管持仓，所有持仓止损字段有效（无未平仓持仓暴露）。",
        "QNT_lifecycle": {
            "position_id": qnt_pos_main["position_id"], "symbol": "QNTUSDT", "side": qnt_pos_main["side"], "leverage": qnt_pos_main["leverage"],
            "entry_time_epoch": qnt_pos_main["entry_time"], "entry_time_bjt": wc.bjt_str(qnt_pos_main["entry_time"]), "entry_time_utc": wc.utc_str(qnt_pos_main["entry_time"]),
            "entry_price": qnt_pos_main["entry_price"], "initial_notional": qnt_pos_main["initial_notional"],
            "entry_channel": qnt_pos_main["channel"], "in_W_all_cohort": False,
            "why_not_in_W_all_cohort": "QNT entry_time 为 2026-12-11 04:00:00 BJT，远早于 W_ALL_LO（12-26 00:00 BJT），按 entry_time 切分不进 W_all/W_new 开仓 cohort；其追赶平仓腿只进 realized_pnl 桥接的 carry-in 部分。",
            "all_legs_detail": qnt_legs_detail,
            "whole_position_sum_net_pnl_full": qnt_pos_main["net_full"],
            "window_catchup_legs_n": len(qnt_win_raw),
            "window_catchup_sum_net_pnl_full": qnt_sum_nf_win,
            "window_catchup_sum_net_pnl_close_only": qnt_sum_np_win,
            "production_catchup_evidence": {
                "process_start_ref": ps_hits[0] if ps_hits else None,
                "first_post_restart_cycle_line": "logs/2026-12/2026-12-26/runtime.out.06.log:410 === AI300_DRY_RUN cycle 1 @ 2026-12-26 08:00:10 UTC ===（=16:00:10 BJT）",
                "pool_external_runtime_line": "logs/2026-12/2026-12-26/runtime.out.06.log:450 池外持仓管理(position-only): symbols=['QNTUSDT'] events=5 stale=0",
                "legs_recorded_at_bjt": "2026-12-26 16:00:17 BJT（墙钟落账时间），对应历史 K 线 kline.timestamp 为 2026-12-11 06:30:00 / 07:00:00 BJT（15.26 天前的 bar 价追赶补齐）",
                "runtime_events_5_decomposition": "main 2 腿（TP2 REDUCE +11.5036、TP3 CLOSE +12.7363 net_full）+ ab_legacy 2 腿（同 main）+ ab_trend_capture 1 腿（BE_STOP CLOSE net_full +11.3758）= 5 个账本事件；主账本 paper_trades.jsonl 只写 main 自身 2 腿",
            },
            "shadow_vs_production_exact_match": {
                "shadow_leg_net_pnl_full_sum": qnt_shadow["outcome"]["leg_net_pnl_full_sum"],
                "production_leg_net_pnl_full_sum": qnt_sum_nf_win,
                "net_full_diff": qnt_sum_nf_win - float(qnt_shadow["outcome"]["leg_net_pnl_full_sum"]),
                "shadow_ledger_realized_pnl_delta": qnt_shadow["outcome"]["ledger_realized_pnl_delta"],
                "production_realized_delta_close_net": qnt_sum_np_win,
                "realized_delta_diff": qnt_sum_np_win - float(qnt_shadow["outcome"]["ledger_realized_pnl_delta"]),
                "shadow_old_paper_equity_unrealized": qnt_shadow["bookkeeping_bridge"]["old_paper_equity_json_reported_unrealized_pnl"],
                "shadow_book_equity_change_vs_stale_book": qnt_shadow["bookkeeping_bridge"]["book_equity_change_from_catchup_vs_stale_book"],
                "shadow_bookkeeping_bridge_note": qnt_shadow["bookkeeping_bridge"]["identity_convention"],
            },
            "classification_label": "LIFECYCLE_CATCHUP_TRANSITION（生命周期追赶过渡，非策略 alpha）",
            "alpha_and_attribution_treatment": "QNT 两腿发生在 12-11 已止盈价位、迟至 12-26 16:00:17 BJT 因换池脱管被 R-05 position-only 补回放落账，属于历史生命周期债务清偿，不得包装成 12-26 后的新策略信号 alpha；它解释了 realized 桥接中一笔较大的正 carry-in（Σnet_pnl=+25.2263）而 cohort 净额不含它。RB-06 已在生产闭环。",
        },
    }

    # ---- Section 8 数据质量与健康 ----
    # 处理时刻 < CUTOFF(15:15:00 BJT) 的决策所对应最新 15m bar 开盘为 14:45（其收盘 15:00，15:00:10 处理）；
    # 15:00 开盘那根 bar 于 15:15:10 才处理，晚于 CUTOFF，故期望 kline 网格上界为 CUTOFF-1800（共 636 个开盘时间点）
    exp_grid = list(range(W_ALL_LO, CUTOFF_TS - 900, 900))
    exp_grid_set = set(exp_grid)
    sym_kt_map = collections.defaultdict(set)
    sym_rows_cnt = collections.Counter()
    stale_dec_rows = []
    for r in dec_rows_by_kline_w:
        kt = int(r["kline"]["timestamp"])
        sym = r["symbol"]
        sym_kt_map[sym].add(kt)
        sym_rows_cnt[sym] += 1
        if int(r["timestamp"]) - kt > 1200:
            stale_dec_rows.append(r)
    continuing_syms = sorted(pool_post)
    dropped_syms = sorted(pool_pre - pool_post)
    per_sym_grid = collections.OrderedDict()
    for s in sorted(sym_kt_map):
        present = sym_kt_map[s]
        expected_s = exp_grid_set if s in pool_post else set(range(W_ALL_LO, wc._mk_ts(2026, 12, 26, 15, 45, 0, BJT), 900))
        # 对被换出池的 3 标的：池内活跃期预期 kline 为 00:00 至 15:30 BJT（63 根；15:45 根在重启前最后一次处理 15:45:10 是否包含？实测 63 根，按实测池内末根 15:30 计）
        missing = sorted(expected_s - present)
        per_sym_grid[s] = {
            "in_post_restart_pool": s in pool_post, "expected_active_kline_n": len(expected_s),
            "distinct_kline_ts_present": len(present), "missing_active_kline_n": len(missing),
            "missing_kline_bjt_list": [wc.bjt_str(t) for t in missing],
            "raw_decision_rows_n": sym_rows_cnt[s],
        }
    # 统一按 post-restart 17 只的完整期望 637 根计算缺失（重启前 3 只按 63 根）
    per_sym_missing_for_post17 = {s: [wc.bjt_str(t) for t in sorted(exp_grid_set - sym_kt_map[s])] for s in continuing_syms if exp_grid_set - sym_kt_map[s]}
    total_expected_post17_bars = 17 * len(exp_grid)
    total_present_post17_bars = sum(len(sym_kt_map[s] & exp_grid_set) for s in continuing_syms)

    stale_rows_out = [
        {
            "symbol": r["symbol"], "processing_timestamp_bjt": wc.bjt_str(r["timestamp"]), "kline_timestamp_bjt": wc.bjt_str(r["kline"]["timestamp"]),
            "kline_timestamp_epoch": int(r["kline"]["timestamp"]),
            "lag_minutes": r4((r["timestamp"] - r["kline"]["timestamp"]) / 60.0, 2), "action": r["action"], "score": r["score"],
            "latency_ms": r.get("latency_ms"), "atr_pct": (r.get("entry_context") or {}).get("atr_pct"),
            "warmup_is_none_in_log": r.get("warmup") is None,
            "warmup_error": (r.get("warmup") or {}).get("error") if isinstance(r.get("warmup"), dict) else None,
            "warmup_cache_fallback": (r.get("warmup") or {}).get("cache_fallback") if isinstance(r.get("warmup"), dict) else None,
            "same_cycle_symbols_n": sum(1 for x in dec_rows_by_proc_w if x["timestamp"] == r["timestamp"]),
        }
        for r in sorted(stale_dec_rows, key=lambda x: (x["timestamp"], x["symbol"]))
    ]
    # ---- I-2 实测统计：lean warmup 置空、静态缓存回退延迟/score/ATR、data_health 覆盖、影子字段落盘 ----
    n_dec_proc_uniq = len(dec_rows_by_proc_w)
    n_dec_warmup_none = sum(1 for r in dec_rows_by_proc_w if r.get("warmup") is None)
    nonnull_warmup_keys = {(r["symbol"], int(r["timestamp"])) for r in dec_rows_by_proc_w if r.get("warmup") is not None}
    writer_first_line_keys = set()
    for _d in days_scan:
        _dp = os.path.join(root, "logs", _d[:7], _d, "decisions.jsonl")
        if not os.path.exists(_dp):
            continue
        with open(_dp, encoding="utf-8", errors="ignore") as _fh:
            for _ln in _fh:
                if _ln.strip():
                    _fr = json.loads(_ln)
                    writer_first_line_keys.add((_fr.get("symbol"), int(_fr.get("timestamp") or 0)))
                    break
    n_nonnull_match_first_line = len(nonnull_warmup_keys & writer_first_line_keys)
    _post_restart_dec_first = next((r for r in dec_rows_by_proc_w if int(r["timestamp"]) >= V2_RESTART_PROCESS_START_TS), None)
    _restart_first_key = (_post_restart_dec_first["symbol"], int(_post_restart_dec_first["timestamp"])) if _post_restart_dec_first else None
    n_nonnull_matching_dayfile_or_restart_first = len(nonnull_warmup_keys & (writer_first_line_keys | ({_restart_first_key} if _restart_first_key else set())))
    _stale_lats = [int(r["latency_ms"]) for r in stale_dec_rows if r.get("latency_ms") is not None]
    _stale_id_set = {(r["symbol"], int(r["timestamp"])) for r in stale_dec_rows}
    _norm_lats = sorted(int(r["latency_ms"]) for r in dec_rows_by_proc_w if (r["symbol"], int(r["timestamp"])) not in _stale_id_set and r.get("latency_ms") is not None and r["kline"] and (int(r["timestamp"]) - int(r["kline"]["timestamp"])) <= 1200)
    _stale_kt_set = sorted({int(r["kline"]["timestamp"]) for r in stale_dec_rows})
    _sym_stale_grp = collections.defaultdict(list)
    for r in stale_dec_rows:
        _sym_stale_grp[r["symbol"]].append(r)
    _same_feat_by_sym = {}
    for _s, _grp in sorted(_sym_stale_grp.items()):
        _sa = {(r.get("score"), (r.get("entry_context") or {}).get("atr_pct")) for r in _grp}
        _same_feat_by_sym[_s] = {
            "rows_n": len(_grp), "distinct_score_and_atr_pct_pairs_n": len(_sa),
            "identical_score_and_atr_pct": len(_sa) == 1, "score": _grp[0].get("score"),
            "atr_pct": (_grp[0].get("entry_context") or {}).get("atr_pct"),
            "latency_ms_list": [r.get("latency_ms") for r in sorted(_grp, key=lambda x: x["timestamp"])],
        }
    _p28_path = os.path.join(root, "logs", "2026-12", "2026-12-28", "decisions.jsonl")
    _p28_rows = []
    if os.path.exists(_p28_path):
        with open(_p28_path, encoding="utf-8", errors="ignore") as _fh:
            for _l in _fh:
                if not _l.strip():
                    continue
                _r = json.loads(_l)
                if W_ALL_LO <= (_r.get("timestamp") or 0) < CUTOFF_TS:
                    _p28_rows.append(_r)
    _p28_shadow_n = sum(1 for r in _p28_rows if r.get("market_data_health_shadow") is not None)
    _all_shadow_rows = [r for r in dec_rows_by_proc_w if r.get("market_data_health_shadow") is not None]
    _all_shadow_origin_cnt = collections.Counter(f"{r.get('decision_origin')}|{r.get('action')}" for r in _all_shadow_rows)
    _p28_first2_info = [
        {"line_no": i + 1, "symbol": r.get("symbol"), "processing_bjt": wc.bjt_str(r["timestamp"]), "kline_bjt": wc.bjt_str(r["kline"]["timestamp"]),
         "lag_seconds": int(r["timestamp"]) - int(r["kline"]["timestamp"]), "latency_ms": r.get("latency_ms"), "warmup_is_none": r.get("warmup") is None,
         "warmup_error": (r.get("warmup") or {}).get("error") if isinstance(r.get("warmup"), dict) else None}
        for i, r in enumerate(_p28_rows[:2])
    ]
    proc_cycle_ts_sorted = sorted({int(r["timestamp"]) for r in dec_rows_by_proc_w})
    proc_cyc_gaps_30m = [
        {"prev_bjt": wc.bjt_str(a), "next_bjt": wc.bjt_str(b), "gap_min": r4((b - a) / 60, 2)}
        for a, b in zip(proc_cycle_ts_sorted, proc_cycle_ts_sorted[1:]) if b - a > 1800
    ]
    uniq_kline_ts_sorted = sorted({int(r["kline"]["timestamp"]) for r in dec_rows_by_kline_w})
    kline_gaps_30m = [
        {"prev_bjt": wc.bjt_str(a), "next_bjt": wc.bjt_str(b), "gap_min": r4((b - a) / 60, 2)}
        for a, b in zip(uniq_kline_ts_sorted, uniq_kline_ts_sorted[1:]) if b - a > 1800
    ]

    sec8 = {
        "data_partition_and_time_anchor_notes": {
            "log_day_directory_utc": "logs 日目录按 UTC 日期切分；W_all 首 8 小时（12-26 00:00–08:00 BJT）位于 logs/2026-12/2026-12-25/ 目录，已纳入扫描",
            "kline_vs_decision_timestamp": "kline.timestamp 为 15m bar 开盘时间；decisions.timestamp 为处理墙钟（正常 lag = 910s = bar 收盘后 10s 处理延迟），信号开仓 entry_time 对齐 kline.timestamp（W_all 23 笔 entry_exact_kline_match=" + str(cj["cross_checks"]["entry_kline_exact_match_n"]) + "/" + str(cj["cross_checks"]["entry_kline_exact_match_total"]) + "）",
            "paper_trades_event_fields": "PAPER_OPEN/close 的 timestamp 为 K 线时间、recorded_at 为落账墙钟时间；冷却 recent_closed_trades 用 row.timestamp 过滤，本报告 realized 桥接用 recorded_at 过滤",
        },
        "kline_grid_and_staleness": {
            "expected_grid_definition_note": "636 为 `kline.timestamp ∈ [2026-12-26 00:00, 2027-01-01 14:45]`（BJT）的全局 K 线开盘网格；若按处理墙钟 cycle 时刻计则为 637 个（多 `00:00:10` 处理的窗前 `2026-12-25 23:45` 那根 bar），00:00 bar 在 00:15:10 处理（末根 14:45 bar 收盘 15:00、于 15:00:10 处理早于 CUTOFF 15:15:00；15:00 开盘 bar 于 15:15:10 处理晚于 CUTOFF，不计入应到网格）；`lag_minutes` 相对处理墙钟计算（若相对 15:45 bar 收盘则各减 15 分钟）。",
            "stale_distinct_processing_timestamps_n": len({r["timestamp"] for r in stale_dec_rows}),
            "stale_distinct_symbol_bar_slots_n": sum(v["missing_active_kline_n"] for v in per_sym_grid.values() if v["in_post_restart_pool"]),
            "global_union_expected_15m_grid_points": len(exp_grid),
            "global_union_distinct_kline_ts_present": len(uniq_kline_ts_sorted),
            "global_union_missing_grid_kline_ts_count": len(exp_grid_set - set(uniq_kline_ts_sorted)),
            "global_union_kline_gaps_over_30min": kline_gaps_30m,
            "decision_rows_with_stale_kline_lag_over_20min_n": len(stale_dec_rows),
            "stale_kline_rows_detail": stale_rows_out,
            "stale_kline_summary": f"8 条决策行复用了 2026-12-26 15:30:00 BJT 的旧 K 线（开盘 epoch 1798270200；BNB 2、SOL 3、LTC 1、DOGE 1、XRP 1），处理时刻相对 kline.timestamp 滞后 2430–7710 分钟（40.5 小时至 5.35 天；lag_minutes 相对处理墙钟计算，若相对 15:45 bar 收盘则各减 15 分钟），单条处理 latency_ms 高达 {min(_stale_lats)}–{max(_stale_lats)} ms（正常新鲜决策中位 {int(st.median(_norm_lats))} ms）；这导致 5 个持续在池标的合计丢失 {sum(v['missing_active_kline_n'] for v in per_sym_grid.values() if v['in_post_restart_pool'])} 个互不相同的标的-bar 槽位（分布在 5 个标的、{len({r['timestamp'] for r in stale_dec_rows})} 个全局处理时刻，各自 kline 集合缺 1–3 根；而全局 K 线开盘时间网格 636 是全局时间并集，因其他 12 个标的在每个槽位正常产出新鲜 bar，全局并集仍为 636/636）。动作分布为 NO_TRADE 7 条、WATCH 1 条（LTC score=72.59），0 条 PROBE/DIRECT → 0 笔主账本交易直接开在这 8 条陈旧 K 线信号上。日志中只有 1 行（12-28 文件第 1 行 BNB 12-28 08:00:10）保留了 warmup 对象（含 cache_fallback=True、error='TimeoutError'），其余 7 条 warmup 为 null —— 这【不是】其余 7 条未触发回退的证据，而是 lean 模式 writer 只保留每个实例首行 warmup 的落盘裁剪（详见 stale_cache_source_mechanism）。各日 summary.data_health 快照与 CUTOFF health.data_status 均为 'OK'（cycle 局部变量每轮重置且无跨轮持久累积）。",
            "stale_cache_source_mechanism": {
                "i_lean_writer_warmup_null_not_no_fallback": {
                    "evidence_level": "【代码事实+日志实跑】",
                    "w_all_unique_decision_rows_n": n_dec_proc_uniq,
                    "w_all_warmup_is_null_rows_n": n_dec_warmup_none,
                    "w_all_warmup_non_null_rows_n": n_dec_proc_uniq - n_dec_warmup_none,
                    "w_all_non_null_matching_utc_file_first_line_n": n_nonnull_match_first_line,
                    "w_all_non_null_matching_dayfile_or_restart_first_row_n": n_nonnull_matching_dayfile_or_restart_first,
                    "process_restart_first_decision_bjt": wc.bjt_str(_post_restart_dec_first["timestamp"]) if _post_restart_dec_first else None,
                    "dec_12_28_file_total_rows_in_window": len(_p28_rows),
                    "dec_12_28_first_two_rows_detail": _p28_first2_info,
                    "explanation": (
                        f"lean 模式下 `DecisionAuditWriter` 只在实例第 1 行保留完整 `warmup`，其余行写 `payload[\"warmup\"] = None`（`{code_loc['lean_warmup_keep_first_comment']['ref']}`–`{code_loc['lean_warmup_written_set']['ref']}`，实例初值 False 在 `{code_loc['lean_warmup_written_init_false']['ref']}`）；"
                        f"`_warmup_written` 按 writer 实例重置：新进程启动（首次落盘）与跨 UTC 日目录新建 writer（`{code_loc['decision_writer_recreate_day']['ref']}`）都会各保留 1 行。"
                        f"实测全窗按 `(symbol, timestamp)` 去重的 {n_dec_proc_uniq} 条决策中 `warmup=None` 高达 {n_dec_warmup_none} 条，非空仅 {n_dec_proc_uniq - n_dec_warmup_none} 条（窗口内 UTC 日文件首行 {n_nonnull_match_first_line} 条 + 12-26 15:52:16 重启后首行 `{wc.bjt_str(_post_restart_dec_first['timestamp']) if _post_restart_dec_first else '-'}`；12-25 UTC 日首行在窗口起点前）。"
                        f"12-28 文件第 1 行恰好是陈旧回退标的 BNB（`TimeoutError`、`cache_fallback=True`），第 2 行是新鲜标的 XRP（`warmup=None` 但 kline 新鲜、latency_ms={_p28_first2_info[1]['latency_ms'] if len(_p28_first2_info) > 1 else '-'}），同 cycle `08:00:10` 的 LTC 陈旧行因非首行而 `warmup=None`。"
                        "结论：其余 7 条陈旧行 `warmup=None` 完全是 lean 首行裁剪所致，绝不能反推为「未触发 cache_fallback」。"
                    ),
                },
                "ii_static_warmup_cache_fallback_mechanism": {
                    "evidence_level": "【代码事实+日志实跑】主机制 + 【推论/未能确认】逐行异常类名",
                    "reused_kline_open_epoch": _stale_kt_set[0] if len(_stale_kt_set) == 1 else None,
                    "reused_kline_open_bjt": wc.bjt_str(_stale_kt_set[0]) if len(_stale_kt_set) == 1 else None,
                    "stale_latency_ms_min_max": [min(_stale_lats), max(_stale_lats)] if _stale_lats else None,
                    "normal_fresh_decision_latency_ms_median_p5_p95": [int(st.median(_norm_lats)), _norm_lats[int(len(_norm_lats) * 0.05)], _norm_lats[int(len(_norm_lats) * 0.95)]] if _norm_lats else None,
                    "same_symbol_score_atr_identical_evidence": _same_feat_by_sym,
                    "explanation": (
                        f"主循环启动时静态预热 `warmup_state = warmup_symbols(...)`（`{code_loc['warmup_state_static_init']['ref']}`）后只读使用，经 `:609`（`{code_loc['build_context_warmup_arg']['ref']}`）传入 `build_context`；"
                        f"当抓取公共行情抛异常进入回退分支（`{code_loc['context_fallback_except']['ref']}`）时，使用启动时静态 `warmup_history` 调 `public_market_context`（`{code_loc['context_fallback_public_market']['ref']}`），设 `debug['warmup']['cache_fallback']=True`（`{code_loc['context_fallback_flag_set']['ref']}`）、`error=exc.__class__.__name__`（`{code_loc['context_fallback_error_set']['ref']}`），"
                        f"影子状态机算得 DEGRADED_CACHE 并随 `return context, 'DEGRADED', debug` 返回（`{code_loc['context_fallback_degraded_ret']['ref']}`），主循环把 `context_health` 写入当轮 `data_health`（`{code_loc['context_health_to_data_health']['ref']}`）。"
                        f"8 条陈旧行 `kline.timestamp` 全部等于启动时（15:52:16 前最后一根已收盘 15m bar）开盘时间 `{_stale_kt_set[0] if len(_stale_kt_set)==1 else ''}`（2026-12-26 15:30 BJT），证明复用了启动静态缓存末根 bar。"
                        f"旁证：同标的多次回退的 score 与 `entry_context.atr_pct` 逐位完全相同（如 SOL 3 次 score={_same_feat_by_sym.get('SOLUSDT', {}).get('score')}、ATR={_same_feat_by_sym.get('SOLUSDT', {}).get('atr_pct')}），且 latency_ms 全部在 {min(_stale_lats)}–{max(_stale_lats)} ms 高位（正常新鲜决策 p5–p95={_norm_lats[int(len(_norm_lats)*0.05)]}–{_norm_lats[int(len(_norm_lats)*0.95)]} ms、中位 {int(st.median(_norm_lats))} ms，重算静态长窗口指标耗时特征一致）。"
                        f"逐行异常类名边界：只有 BNB 首行落盘记录了 `TimeoutError`；其余 7 条因 lean 把 `warmup` 置 null，其具体异常类名（是否同为 TimeoutError 或其他网络异常）【未能确认】，「高置信同走 `build_context` 静态缓存回退分支」属【推论】（由相同末根 bar、相同 score/ATR、高 latency 与 DEGRADED 分支代码共同支撑）。"
                    ),
                },
                "iii_data_health_per_cycle_reset_and_overwrite": {
                    "evidence_level": "【代码事实+日志实跑】",
                    "explanation": (
                        f"`data_health` 是 `run_live_dry_run.py` 主循环的局部变量（非 `self.data_health` 成员属性）：启动赋 `'OK'` 后每轮 cycle 开头在 `{code_loc['data_health_reset_cycle']['ref']}` 重置为 `'OK'`，"
                        f"轮内遇标的 `result.data_health != 'OK'` 在 `{code_loc['data_health_sticky_in_cycle']['ref']}` 粘滞更新（以及 `context_health` 非 OK 时在 `{code_loc['context_health_to_data_health']['ref']}` 更新），但只粘滞到当轮结束。"
                        f"当轮结束同一个局部变量同时传给 `write_health`（调用 `{code_loc['write_health_call_cycle']['ref']}`、实参 `{code_loc['write_health_data_health_arg']['ref']}`）和 `write_summary`（`{code_loc['write_summary_data_health_call']['ref']}`）；"
                        f"`health.json` 内 `data_health` 字段（`{code_loc['health_data_health_field']['ref']}`）与 `data_status` 字段（`{code_loc['health_data_status_field']['ref']}`，`'OK' if str(data_health).upper()=='OK' else str(data_health)`）以及日 `summary.json` 的 `data_health` 都由此单轮变量写入。"
                        "由于日 `summary.json` 每轮覆盖写，历史日快照保留的是当天最后一轮的 `'OK'`；CUTOFF `health.json` 也是最后一轮 `'OK'`。单轮 DEGRADED 没有任何跨轮持久累积/计数，15 分钟后下一轮一旦正常就被 `'OK'` 覆盖抹除。"
                    ),
                },
                "iv_shadow_field_not_persisted_on_main_path_and_pool_external_only": {
                    "evidence_level": "【代码事实+日志实跑】",
                    "dec_12_28_rows_with_top_level_shadow": _p28_shadow_n,
                    "dec_12_28_total_rows_in_window": len(_p28_rows),
                    "w_all_unique_decision_rows_with_top_level_shadow": len(_all_shadow_rows),
                    "w_all_unique_decision_rows_shadow_by_origin_action": dict(sorted(_all_shadow_origin_cnt.items())),
                    "explanation": (
                        f"回退分支虽在 `debug['market_data_health_shadow']` 生成了 `DEGRADED_CACHE` 影子状态（`{code_loc['context_fallback_shadow_set']['ref']}`），但主路径 `evaluate_symbol_in_cycle` 组装 `decision_payload`（`:622-647`）只拷贝了 `warmup`（`{code_loc['main_payload_warmup_assign']['ref']}`）和 `kline`（`{code_loc['main_payload_kline_assign']['ref']}`），**未拷贝** `market_data_health_shadow`。"
                        f"只有 `q1_green_channel`（`{code_loc['q1_green_enrich_call']['ref']}`）与 `q1_policy`（`{code_loc['q1_policy_enrich_call']['ref']}`）分支调用 `enrich_decision_payload`（定义 `{code_loc['enrich_fn_def']['ref']}`）时才在 `{code_loc['enrich_shadow_copy']['ref']}` 把该字段写入 payload。"
                        f"实测 12-28 决策文件 {len(_p28_rows)} 行中仅 {_p28_shadow_n} 行带顶层 `market_data_health_shadow`；全窗去重决策 {n_dec_proc_uniq} 行中也仅 {len(_all_shadow_rows)} 行带该字段（origin/action 分布 `{dict(sorted(_all_shadow_origin_cnt.items()))}`），包括 BNB 在 12-28 08:00:10 的回退行本身也不在主落盘字段里。"
                        f"另一方面，summary 与 health 里的 `market_data_health_shadow_pool_external`（`{code_loc['pool_shadow_summary_def']['ref']}`）只汇总 `pool_external_audit.per_symbol`（池外持仓标的），池外持仓标的为 0 时 `status_counts` 恒为 `{{}}`；"
                        f"而 `{code_loc['pool_symbols_shadow_location']['ref']}` 的注释性字段声称池内标的影子位置在 `decisions payload market_data_health_shadow`，这一说法对未走 q1 enrich 的主路径行并不成立。"
                    ),
                },
            },
            "post_restart_17_symbols_expected_symbol_bars": total_expected_post17_bars,
            "post_restart_17_symbols_present_expected_kline_bars": total_present_post17_bars,
            "post_restart_17_symbols_coverage_pct": r4(total_present_post17_bars / total_expected_post17_bars * 100, 4),
            "dropped_3_symbols_active_coverage_note": "XLM/VVV/PAXG 在重启前活跃池段各有 63 根 kline（00:00–15:30 BJT），符合 15:52:16 BJT 重启换池时点，非数据丢失",
            "per_symbol_missing_for_post17_pool": per_sym_missing_for_post17,
            "per_symbol_grid_full_table": per_sym_grid,
            "R18_R19_health_blindspot": "R-18/R-19 对「池内标的陈旧缓存回退」存在落盘留痕与持久报警双重盲区【代码事实+日志实跑】：① 回退时确实返回 `DEGRADED` 并计算 `DEGRADED_CACHE` 影子状态，但 `data_health` 每轮重置为 `'OK'` 且无跨轮持久化，单轮 DEGRADED 在 15 分钟后被下一轮 `'OK'` 覆盖，`summary.json`/`health.json` 日末或截止快照均显示 `'OK'`；② lean writer 把每个实例非首行的 `warmup` 置 `None`，掩盖了其余 7 条回退行的 `cache_fallback`/`error` 明细；③ 主路径 payload 组装不拷 `market_data_health_shadow`（仅 q1 分支写入），而 `market_data_health_shadow_pool_external` 只统计池外持仓标的（池外 0 时 `status_counts={}`）。因此 R-18 影子状态机对池内陈旧回退既未在 decisions 全量留痕，也未在 summary/health 形成可事后发现的持久报警。R-19 硬数据门保持 `hard_gate_enabled=False`（符合预注册「影子周未完成不开硬门」约束，R-19 维持关闭正确，不能据此提前开启硬门）。",
        },
        "liveness_decision_gaps_and_downtime": {
            "processing_cycle_unique_timestamps_n": len(proc_cycle_ts_sorted),
            "processing_decision_gaps_over_30min": proc_cyc_gaps_30m,
            "processing_decision_gaps_over_30min_count": len(proc_cyc_gaps_30m),
            "restart_boundary_cadence": "12-26 15:45:10 BJT（重启前最后处理）→ 16:00:10 BJT（重启后 cycle 1），间隔正常 15m，重启停机空窗 < 1 分钟（process_start 15:52:16 BJT），无 >30min decisions 停机空窗【日志实跑】",
            "conclusion": "本窗 6.64 天连续运行无停机断流（对比上期 W_full 因 3 次 process_start 反复中断 OOS 时钟，本窗重启次数为 1 且再未重启）",
        },
        "runtime_exceptions_and_ws_rest_health": {
            "scan_method": "精确正则扫描（避免 '502' 误中 'cycle 502'、'stale' 误中 'stale=0'），并在遇到 cycle/process_start 时间戳 >= CUTOFF 的块处截断，确保后续同步日志不改变统计",
            "runtime_files_count": len(runtime_files),
            "counts": {k: rt_counts.get(k, 0) for k in sorted(rt_patterns)},
            "samples": {k: rt_samples.get(k, []) for k in sorted(rt_samples)},
            "orders_submitted_lines_scanned": orders_lines, "orders_submitted_nonzero_lines": orders_nonzero_lines,
            "note_on_TimeoutError": f"runtime.out 中未打出 TimeoutError 关键字（计数 0）；decisions.jsonl 共 8 条陈旧 kline 回退行，其中仅 1 条（12-28 文件第 1 行 BNB）因 lean writer 保留首行 `warmup` 而留下 `warmup.error='TimeoutError'`，其余 7 条 `warmup` 被 lean 置 null 故异常类名【未能确认】——说明超时/网络异常被数据层捕获静默回退，且未写 WARN/ERROR 到 stdout/stderr 日志（属静默降级点）。",
        },
        "data_health_and_healthcheck_fields": {
            "consecutive_green_count_note": (
                f"`health.json` 中的 `consecutive_green_count`（具体数值随 VPS 后续覆写 `health.json` 持续递增而变化，只读核对时为动态值）只是同一 health 文件既有计数无条件递增的写入次数计数，并不代表连续 N 轮全绿，不能作为健康反证【代码事实】："
                f"`write_health` 每次从旧 `health.json` 读出 `prev_consecutive_green`（`{code_loc['health_consecutive_green_prev_read']['ref']}`），随后无任何绿/红条件判断直接写入 `prev_consecutive_green + 1`（`{code_loc['health_consecutive_green_count_write']['ref']}`）——单轮 `DEGRADED` 或其他非绿状态不会在 `write_health` 内将其清零，仅在 `health.json` 缺失或解析异常（初值 0 见 `{code_loc['health_consecutive_green_init_zero']['ref']}`，读取异常回退块紧邻该初始化段）时才重新从 1 计。"
            ),
            "data_health_lifecycle_mechanism_summary": "【代码事实】`data_health` 为 `run_live_dry_run.py` 主循环 cycle 局部变量（每轮开头重置 `'OK'` 见 code_locations.data_health_reset_cycle，轮内粘滞见 code_locations.data_health_sticky_in_cycle），当轮结束同时写入 `health.json`（data_health/data_status）与日 `summary.json`（data_health）；两者均只反映最近一轮 cycle 状态而非跨轮持久健康指标，单轮 DEGRADED 15 分钟后被覆盖。",
            "summary_data_health_pinned_all_days_OK": True,
            "summary_data_health_cutoff_pinned": PINNED_SUMMARY_CUTOFF["data_health"],
            "health_data_status_cutoff_pinned": PINNED_HEALTH_CUTOFF["data_status"],
            "health_cost_state_cutoff_pinned": PINNED_HEALTH_CUTOFF["cost_state"],
            "health_strategy_verdict_cutoff_pinned": PINNED_HEALTH_CUTOFF["strategy_verdict"],
            "health_cost_headroom_cutoff_pinned": PINNED_HEALTH_CUTOFF["cost_headroom"],
            "health_n_trades_n_clusters": [PINNED_HEALTH_CUTOFF["n_trades"], PINNED_HEALTH_CUTOFF["n_clusters"]],
            "health_criterion_hash_pinned": PINNED_HEALTH_CUTOFF["criterion_hash"],
            "health_criterion_version_pinned": PINNED_HEALTH_CUTOFF["criterion_version"],
            "R02_and_INT_P01_status": "R-02/INT-P01 仅部分落地：health.criterion_hash 已更新为 v2 有符号判据 hash（9b3a17ef...），但运行期 cost_state 与 strategy_verdict 仍为硬编码 NOT_RUN、cost_headroom/n_trades/n_clusters/n_eff/CI 全为 null、cost_result_input_status=NOT_PROVIDED；health.json 顶层 config_sha256/model_version/exit_mode/criterion_rule_version 为 null。离线成本判据已修好，但运行期 health 实算成本写入与 liveness/readiness 独立字段暴露未完成。",
        },
        "comparison_with_prev_W_full_and_1212": {
            "W_all": {"n": windows_stats_out["W_all"]["n"], "net": windows_stats_out["W_all"]["net"], "win_rate": windows_stats_out["W_all"]["win_rate"], "pf": windows_stats_out["W_all"]["pf"], "gross": windows_stats_out["W_all"]["gross"], "cost": windows_stats_out["W_all"]["cost"], "signed_headroom": cost_headroom_out["W_all"]["book_no_funding_gate"]["signed_headroom"], "status_v2": cost_headroom_out["W_all"]["book_no_funding_gate"]["status"], "ci95_mean": [windows_stats_out["W_all"]["bootstrap"]["mean_net_ci_low"], windows_stats_out["W_all"]["bootstrap"]["mean_net_ci_high"]], "score_rho": score_out["W_all"]["score_vs_net_full"]["rho"], "process_starts_in_window": 1},
            "W_new": {"n": windows_stats_out["W_new"]["n"], "net": windows_stats_out["W_new"]["net"], "win_rate": windows_stats_out["W_new"]["win_rate"], "pf": windows_stats_out["W_new"]["pf"], "signed_headroom": cost_headroom_out["W_new"]["book_no_funding_gate"]["signed_headroom"], "status_v2": cost_headroom_out["W_new"]["book_no_funding_gate"]["status"]},
            "PRE_V2_OVERLAP": {"n": windows_stats_out["PRE_V2_OVERLAP"]["n"], "net": windows_stats_out["PRE_V2_OVERLAP"]["net"], "win_rate": windows_stats_out["PRE_V2_OVERLAP"]["win_rate"], "signed_headroom": cost_headroom_out["PRE_V2_OVERLAP"]["book_no_funding_gate"]["signed_headroom"], "status_v2": cost_headroom_out["PRE_V2_OVERLAP"]["book_no_funding_gate"]["status"]},
            "V2_OOS_INTERIM": {"interpretation_tag": "INTERIM_MONITOR_NON_CONFIRMATORY", "n": windows_stats_out["V2_OOS_INTERIM"]["n"], "net": windows_stats_out["V2_OOS_INTERIM"]["net"], "win_rate": windows_stats_out["V2_OOS_INTERIM"]["win_rate"], "gross": windows_stats_out["V2_OOS_INTERIM"]["gross"], "cost": windows_stats_out["V2_OOS_INTERIM"]["cost"], "signed_headroom_nonconfirm": cost_headroom_out["V2_OOS_INTERIM"]["book_no_funding_gate"]["signed_headroom"], "status_v2_nonconfirm": cost_headroom_out["V2_OOS_INTERIM"]["book_no_funding_gate"]["status"]},
            "prev_W_full": {"n": prev_wf["overall"]["n"], "net": prev_wf["overall"]["net"], "win_rate": prev_wf["overall"]["win_rate"], "pf": prev_wf["overall"]["pf"], "gross": prev_wf["overall"]["gross"], "cost": prev_wf["overall"]["cost"], "old_published_buggy_abs_headroom": prev_wf["overall"]["cost_headroom"]["cost_headroom"], "old_published_buggy_status": prev_wf["overall"]["cost_headroom"]["status"], "recomputed_signed_headroom_v2": cost_headroom_out["W_full_prev"]["book_no_funding_gate"]["signed_headroom"], "recomputed_status_v2": cost_headroom_out["W_full_prev"]["book_no_funding_gate"]["status"], "ci95_mean": [windows_stats_out["W_full_prev"]["bootstrap"]["mean_net_ci_low"], windows_stats_out["W_full_prev"]["bootstrap"]["mean_net_ci_high"]], "score_rho": score_out["W_full_prev"]["score_vs_net_full"]["rho"], "process_starts_in_window": 3},
            "baseline_1212": {**BASELINE_1212, "signed_headroom_approx": r4(BASELINE_1212["net"] / 43.0 / (BASELINE_1212["cost"] / 43.0), 4), "process_starts_note": "12-12 重启后单段窗口"},
        },
    }

    # ---- prereg v2 中期状态与 OOS 资格（team-lead 补充硬性要求） ----
    elapsed_days = (CUTOFF_TS - V2_START_TS) / 86400.0
    remaining_acc_days = (V2_END_TS - CUTOFF_TS) / 86400.0
    remaining_readout_days = (V2_READOUT_TS - CUTOFF_TS) / 86400.0
    # MDE 投影（描述性）
    # 用 V2_OOS_INTERIM 的簇均值 sd 估算达到 target_effect=1.4048 所需的 Kish n_eff
    vi_coh = window_pos_objs["V2_OOS_INTERIM"]
    cl_vals = collections.defaultdict(list)
    for p in vi_coh:
        cl_vals[block_id_of(p["symbol"], p["entry_time"])].append(float(p["net_full"]))
    cl_means = [st.mean(v) for v in cl_vals.values()]
    sd_cm = st.stdev(cl_means) if len(cl_means) >= 2 else 0.0
    mde_target = 1.4048
    z_sum = float(NormalDist().inv_cdf(0.975) + NormalDist().inv_cdf(0.80))
    n_eff_req_mde = ((z_sum * sd_cm / mde_target) ** 2) if sd_cm > 0 else None

    prereg_interim = {
        "prereg_version": prereg["prereg_version"], "prereg_hash_expected": prereg["prereg_hash"],
        "prereg_hash_recalc_canonical_compact": prereg_hash_recalc, "prereg_hash_recalc_default_separators": prereg_hash_alt,
        "prereg_hash_verified_match": prereg_hash_recalc == prereg["prereg_hash"] or prereg_hash_alt == prereg["prereg_hash"],
        "locked_at": prereg["locked_at"], "locked_at_unix": prereg["locked_at_unix"], "locked_at_bjt": wc.bjt_str(LOCKED_AT_TS), "locked_at_utc": wc.utc_str(LOCKED_AT_TS),
        "v2_restart_process_start_unix": V2_RESTART_PROCESS_START_TS, "v2_restart_process_start_bjt": wc.bjt_str(V2_RESTART_PROCESS_START_TS), "v2_restart_process_start_utc": wc.utc_str(V2_RESTART_PROCESS_START_TS),
        "v2_restart_process_start_rule": prereg["window"]["restart_identity_rule"],
        "process_start_evidence_file_and_line": ps_hits[0]["file"] + ":" + str(ps_hits[0]["line"]) if ps_hits else None,
        "process_start_evidence_line_text": ps_hits[0]["text"] if ps_hits else None,
        "start_ts_rule": prereg["window"]["start_rule"],
        "start_ts_formula_eval": f"首个 open_time >= max(locked_at_unix={LOCKED_AT_TS}, v2_restart_process_start_unix={V2_RESTART_PROCESS_START_TS}) = {max(LOCKED_AT_TS, V2_RESTART_PROCESS_START_TS)} 的 15m bar open_time = ceil_to_900({max(LOCKED_AT_TS, V2_RESTART_PROCESS_START_TS)}) = {V2_START_TS}（mod900={V2_START_TS % 900}）",
        "start_ts": V2_START_TS, "start_ts_bjt": wc.bjt_str(V2_START_TS), "start_ts_utc": wc.utc_str(V2_START_TS),
        "end_ts": V2_END_TS, "end_ts_bjt": wc.bjt_str(V2_END_TS), "end_ts_utc": wc.utc_str(V2_END_TS), "end_ts_formula": "start_ts + 14*86400",
        "readout_ts": V2_READOUT_TS, "readout_ts_bjt": wc.bjt_str(V2_READOUT_TS), "readout_ts_utc": wc.utc_str(V2_READOUT_TS), "readout_ts_formula": "end_ts + 48*3600",
        "cutoff_ts": CUTOFF_TS, "cutoff_bjt": wc.bjt_str(CUTOFF_TS), "cutoff_utc": wc.utc_str(CUTOFF_TS),
        "cutoff_far_before_end_and_readout": bool(CUTOFF_TS < V2_END_TS and CUTOFF_TS < V2_READOUT_TS),
        "elapsed_accrual_days_at_cutoff": r4(elapsed_days, 6), "elapsed_accrual_days_exact": elapsed_days,
        "remaining_accrual_days_at_cutoff": r4(remaining_acc_days, 6),
        "remaining_accrual_hms_text": "8 天 0 小时 45 分钟",
        "accrual_progress_pct": r4(elapsed_days / 14.0 * 100, 2),
        "remaining_days_to_readout_at_cutoff": r4(remaining_readout_days, 6),
        "remaining_days_to_readout_hms_text": "10 天 0 小时 45 分钟",
        "status_tag": "INTERIM_MONITOR_NON_CONFIRMATORY",
        "stop_rule_text": prereg["window"]["stop_rule"],
        "mandatory_prohibitions": [
            "本中期只作 liveness/readiness 描述性监控，禁止运行或宣称确认性 H1/H4/H5 的 Holm p_adj 结论（本脚本完全未计算 Holm p_adj）；",
            "禁止宣布 GO / PASS / FALSIFIED（含负期望直接外推为已证伪：prereg underpowered_policy 规定 MDE/块数不达标时 verdict=UNDERPOWERED，且窗口未到期禁止提前停读）；",
            "禁止作为直接修改线上参数、切 trend_capture 或收紧止损/冷却的依据；",
            "PRE_V2_OVERLAP、W_all、W_new 均跨预注册起点或含预注册前数据，仅作账本对账与描述性归因。",
        ],
        "V2_OOS_INTERIM_cohort_descriptive_summary": {
            "interpretation_tag": "INTERIM_MONITOR_NON_CONFIRMATORY",
            "lo_bjt": wc.bjt_str(V2_START_TS), "hi_bjt": wc.bjt_str(CUTOFF_TS),
            "closed_n": windows_stats_out["V2_OOS_INTERIM"]["n"], "wins": windows_stats_out["V2_OOS_INTERIM"]["wins"], "losses": windows_stats_out["V2_OOS_INTERIM"]["losses"],
            "win_rate": windows_stats_out["V2_OOS_INTERIM"]["win_rate"], "gross": windows_stats_out["V2_OOS_INTERIM"]["gross"],
            "cost": windows_stats_out["V2_OOS_INTERIM"]["cost"], "net": windows_stats_out["V2_OOS_INTERIM"]["net"],
            "exit_modes": dict(collections.Counter(r["exit_mode"] for r in window_details["V2_OOS_INTERIM"])),
            "all_cohort_closed_at_cutoff_no_right_censoring_in_closed_cohort": True,
            "entry_opens_in_full_interval_v2_start_to_cutoff_vs_closed_cohort_note": "19 笔 entry_time∈[v2_start, CUTOFF) 的主账本持仓在 CUTOFF 前全部已平仓（另有 QNT 等窗口前开仓不计入；池外无未平仓）；但未到期段之后还有 8.03125 天开仓积累未发生。",
        },
        "red_team_boundary_note": "红队问题：本报告已读取 v2 起点后前 5.97 天中段数据做归因与反事实描述（虽然代码与团队纪律禁止改参、未跑确认性 Holm p_adj），这构成了事实上的'中期窥视（interim peeking）'风险面。控制边界：① 预注册纪律只禁止因中期显著而提前停读/改参/宣布 GO，允许 liveness/readiness 监控；② 所有中段探索发现（如 UNI 高分止损、early_be 对 POST_TP_BE 赢家的伤害）只能登记为'待检验假说'，不得回头修改锁定参数，确认性判定必须严格等到 2027-01-09 16:00 BJT end_ts 与 2027-01-11 16:00 BJT readout_ts 一次性读数，并对多次查看行为在最终报告中如实披露；③ 描述性归因与探索性候选（止损档、冷却、trend_capture）必须与 H1/H4/H5 确认性族物理分表呈现。",
    }

    sec9 = {
        "interpretation_status_banner": "V2_OOS_INTERIM = INTERIM_MONITOR_NON_CONFIRMATORY；W_all / W_new = 跨 v2 起点切分，仅作账本对账与描述性归因；PRE_V2_OVERLAP = 预注册前描述性基线。",
        "OOS_sample_eligibility_table": [
            {"segment": "S1", "definition": prereg["historical_windows_interpretation_boundaries"]["S1"]["definition"], "prereg_known_facts": prereg["historical_windows_interpretation_boundaries"]["S1"]["known_facts"], "eligible_confirmatory_OOS_now": False, "reason": "历史子段 n=6，样本极小且事前未锁定"},
            {"segment": "S2", "definition": prereg["historical_windows_interpretation_boundaries"]["S2"]["definition"], "prereg_known_facts": prereg["historical_windows_interpretation_boundaries"]["S2"]["known_facts"], "eligible_confirmatory_OOS_now": False, "reason": "已观测历史单进程段，EXPLORATORY，非事前锁定"},
            {"segment": "S3", "definition": prereg["historical_windows_interpretation_boundaries"]["S3"]["definition"], "prereg_known_facts": prereg["historical_windows_interpretation_boundaries"]["S3"]["known_facts"], "eligible_confirmatory_OOS_now": False, "reason": "n=5 且 n_blocks=4<10，UNDERPOWERED（既不能记 PASS 也不能记 FALSIFIED）"},
            {"segment": "W_full_prev", "definition": "12-19 00:00 至 12-26 12:00:22 BJT（上期报告口径含端点）", "prereg_known_facts": "n=26, net=-92.8033, signed=-2.0463, n_blocks=22（旧报告 abs PASS 系 bug，已修复）", "eligible_confirmatory_OOS_now": False, "reason": "跨 3 个运行/池版本、含装置污染与预注册前观测，纯描述性基线"},
            {"segment": "W_all / W_new", "definition": "W_all=[12-26 00:00, 01-01 15:15) BJT；W_new=[12-26 12:00:22, 01-01 15:15) BJT", "prereg_known_facts": f"W_all n=23 net=-62.7701；W_new n=21 net=-62.5363", "eligible_confirmatory_OOS_now": False, "reason": "起点早于 v2_start_ts（16:00 BJT）与 locked_at（14:49:10 BJT），跨预注册锁定/重启点，仅作账本对账与描述归因"},
            {"segment": "PRE_V2_OVERLAP", "definition": f"[12-26 00:00:00, {wc.bjt_str(V2_START_TS)}) BJT", "prereg_known_facts": "n=4, net=-41.8485, n_blocks=4", "eligible_confirmatory_OOS_now": False, "reason": "全部位于 v2_start_ts 之前的预注册前基线段（PRE_V2_DESCRIPTIVE_BASELINE_NON_OOS）"},
            {"segment": "V2_OOS_INTERIM", "definition": f"[v2_start_ts={V2_START_TS}, CUTOFF={CUTOFF_TS}) BJT", "prereg_known_facts": f"n=19（8 盈 11 亏）net=-20.9216, n_blocks=15（描述性）", "eligible_confirmatory_OOS_now": False, "reason": "唯一位于正式 W_v2 积累期内的子段，但属未到期中段（5.96875/14 天），只能作 INTERIM_MONITOR_NON_CONFIRMATORY 监控，不可确认性判定"},
        ],
        "H1_judgment_and_sample_shortfall": {
            "can_judge_H1_confirmatory_now": False,
            "H1_confirmatory_verdict_now": "NOT_JUDGABLE_UNMATURED_INTERIM_WINDOW（禁止宣布 GO/PASS/FALSIFIED；到 readout_ts 一次性读数）",
            "interim_pure_function_cost_headroom_readout_nonconfirmatory": cost_headroom_out["V2_OOS_INTERIM"],
            "descriptive_interim_numbers": {
                "mean_net_per_trade": cost_headroom_out["V2_OOS_INTERIM"]["book_no_funding_gate"]["expectancy_per_trade"]["point"],
                "ci95": [cost_headroom_out["V2_OOS_INTERIM"]["book_no_funding_gate"]["expectancy_per_trade"]["ci_low"], cost_headroom_out["V2_OOS_INTERIM"]["book_no_funding_gate"]["expectancy_per_trade"]["ci_high"]],
                "signed_headroom": cost_headroom_out["V2_OOS_INTERIM"]["book_no_funding_gate"]["signed_headroom"],
                "n_blocks": cost_headroom_out["V2_OOS_INTERIM"]["book_no_funding_gate"]["expectancy_per_trade"]["n_blocks"],
                "mde": cost_headroom_out["V2_OOS_INTERIM"]["book_no_funding_gate"]["mde"], "target_mde": mde_target,
                "cluster_means_sd": r4(sd_cm, 4),
                "illustrative_n_eff_required_for_target_mde_given_current_sd": r4(n_eff_req_mde, 2),
            },
            "what_is_missing_sample_vs_time": (
                "v2 预注册为固定 14 天行政窗口，'欠多少'首先是欠时间而非可主观追加的交易笔数：距 end_ts（2027-01-09 16:00 BJT）还欠 8.03125 天（8 天 0 小时 45 分）的开仓积累期，距 readout_ts（2027-01-11 16:00 BJT）还欠 10.03125 天（10 天 0 小时 45 分）。"
                "指标门槛层面：hard_min_blocks=10 在中段簇数上已达 15（仅描述），但 MDE=9.85 USDT 远高于 target_effect=1.4048（约需当前簇均值标准差不变时 n_eff≈"
                + str(r4(n_eff_req_mde, 1)) + " 才够，仅【推论】数量级参考，非官方笔数门槛），且当前点估计 mean=-1.1011<0、signed_headroom=-0.6153<1、95% CI [-6.9813, 4.5105] 跨 0；按有符号规则点估计非正先触发 NO_EDGE_OR_COST_BOUND（reason=NEGATIVE_EXPECTANCY），funding 实测仍 NOT_RECORDED_V1 不在白名单（压力 3bps/8h 口径 mean 更负）。"
                "上述中期状态绝不可写成'已证伪'或'已 PASS'，最终只能在 readout_ts 按锁定规则与 Holm p_adj（seed 预注册 20261226、n_boot=10000）判定。"
            ),
            "can_support_live_promotion_now": False,
            "live_promotion_blockers": "① v2 确认性窗口未到期；② 账面净期望与 signed_headroom 中期仍为负且 funding 未实测达标（RB-04）；③ R-19 数据硬门影子周未完成（RB-05）；④ 交易规则参数 0 改动（保持 regime_shadow 既有参数锁定）。",
        },
        "H4_H5_interim_note": "H4 只做了离线固定入场描述性配对（见 C-JSON），未跑确认性 Holm p_adj；H5（r_pct=0.006 固定风险 sizing）本报告未做线上改动，固定入场/固定名义口径下不替代官方 H5 MTM 配对读数，留待到期一次性读数。",
    }

    # ---- 上期 P0/P1 与 RB 清单闭环状态 ----
    rb_prev = [
        ("RB-01", "VPS 部署与受控重启未执行", "CLOSED_IN_RUNTIME", "12-26 15:52:16 BJT 发生唯一 process_start（runtime.out.06.log:396），manifest git_commit=9814ae6、main_ledger_exit_mode_guard=LOCKED_TO_CONFIG、lifecycle_caliber_version=exit-reason-v2；窗口后未再重启（RB-07 的 14 天时钟不再被重启截断）"),
        ("RB-02", "VPS 实时状态只读核查缺失", "PARTIALLY_CLOSED_VIA_SYNCED_ARTIFACTS", "通过同步下来的 manifest、summary.dry_run_assumptions、runtime.out 与账本文件核实：ab_switch_state 在 summary 为 {}、本地无 ab_switch_state.json、paper_ab_switch_state 空、无 exit_mode reset WARN、main 全 legacy；但 VPS 本地完整文件路径与未提交 dirty diff 原文无 SSH 仍【未能确认】"),
        ("RB-03", "策略经济资格未通过（负期望 NO_GO）", "STILL_NOT_ESTABLISHED_NEGATIVE_DESCRIPTIVE", "W_all 净 -62.7701、signed_headroom=-1.5698、状态 NO_EDGE_OR_COST_BOUND（旧 abs PASS 已修复不再假绿）；v2 正式 OOS 未到期，live_permission=false 不变"),
        ("RB-04", "funding 未实测、压力路径未过", "STILL_OPEN", "cost_caliber 仍 FUNDING_RATE_VERSION=NOT_RECORDED_V1；W_all 压力 3bps/8h 后有 5 笔跨资金费边界、额外成本 1.6056 USDT，压力净均值 -2.7989 仍为负，funding_status=STRESS_BOUND_OK 下 status 仍 NO_EDGE_OR_COST_BOUND"),
        ("RB-05", "R-19 数据硬门影子周未完成", "STILL_OPEN_HARD_GATE_OFF_CORRECTLY", "health 快照 market_data_health_shadow_pool_external.hard_gate_enabled=False、status_counts={}；保持关闭符合纪律，但本窗发现池内 8 条陈旧缓存 kline 决策未使 data_health 变红，影子状态覆盖仍待 R-18 补齐"),
        ("RB-06", "QNT 池外持仓未在生产追平", "CLOSED_IN_PRODUCTION", "重启后 cycle 1（16:00:10 BJT）由 update_pool_external_positions 完成追赶，16:00:17 BJT 落账 TP2 REDUCE + TP3 CLOSE 两腿，Σnet_full=+24.2399、Σnet_pnl=+25.2263 与 stages/qnt.json 逐位一致；标 LIFECYCLE_CATCHUP_TRANSITION 非 alpha"),
        ("RB-07", "v2 确认性 OOS 尚未开始积累样本", "IN_PROGRESS_INTERIM_NON_CONFIRMATORY", "正式积累期已开始（v2_start_ts=12-26 16:00 BJT），至 CUTOFF 已过 5.96875/14 天（42.63%）；当前为 INTERIM_MONITOR_NON_CONFIRMATORY，H1/H4/H5 确认性结论仍禁止提前宣布，到期日 2027-01-09 16:00 BJT，读数日 2027-01-11 16:00 BJT"),
        ("RB-08", "旧负控业务断言真红率 48/53 非 100%", "UNCHANGED_OFFLINE_TEST_DEBT", "属离线测试基线状态（9814ae6 receipt 锁定值），本窗口运行不改动测试断言；本次未重跑 pytest（离线归因只读纪律）"),
    ]
    r_items = [
        ("R-00", "P0", "封堵主账本 paper_ab 自动热切暗门", "VERIFIED_CLOSED_IN_PRODUCTION", "enforce_ledger_exit_mode=True、运行时偏离复位、auto_switch 仅 shadow_only；重启后新开 main 19/19 笔 legacy（W_new 21 笔亦全部 legacy）、0 复位 WARN"),
        ("R-01", "P0", "cost_headroom 有符号化与统一优先级", "VERIFIED_FIXED_OFFLINE", "classify_cost_headroom criterion_rule_version=cost-sign-rule-v2-20261226；旧 W_full 重算由旧报告假 PASS(2.0463) 精确变为 NEGATIVE_EXPECTANCY(-2.0463)，与 prereg known_facts 一致"),
        ("R-02", "P0", "healthcheck 白名单与运行期异步成本写 health", "PARTIAL_RUNTIME_COST_STILL_NOT_RUN", "health criterion_hash 已是 v2（9b3a17ef），但 cost_state/strategy_verdict 仍 NOT_RUN、cost_headroom/n_trades/CI 仍 null；VPS cron healthcheck 实际命令参数【未能确认】"),
        ("R-03", "P0", "离线通道×名义/成本分层标准报告", "DONE_IN_THIS_REPORT", "本报告含通道×杠杆/成本、cost_over_risk、有符号 headroom、funding 三口径压力与敏感性"),
        ("R-04", "P1", "INITIAL_STOP_HIT 保本误标修复与 provenance", "VERIFIED_IN_PRODUCTION_POST_RESTART", "重启后新开 19 笔全部带 stop_class_v2（19/19）、0 误标；W_new 21 笔中 19 笔带 v2 字段、另 2 笔为重启前已开已平 legacy 真止损（无 v2 字段）；全 W_all 仅重启前 1 笔误标（上期 4 笔）"),
        ("R-05", "P1", "池外持仓出场管理 position-only", "VERIFIED_IN_PRODUCTION", "enabled=True/allow_open=False，QNT 追赶成功且零 stale，期末 external_symbols=[]、open_positions=0"),
        ("R-07a", "P1", "池成员变更分层报告", "DONE_IN_THIS_REPORT", "pool_version_at_entry / in_pool_at_entry 分层已入 cuts_W_all 与明细字段"),
        ("R-08", "P0/红线", "放宽初始止损", "NO_GO_UNCHANGED_REDLINE", "红线未动；本窗止损宽 1.25x 离线配对 CI 跨 0 且多口径不稳，继续 NO-GO"),
        ("R-09", "P1", "止损触发来源 vs 执行假设分表", "PARTIAL_DATA_BASIS_AVAILABLE", "本报告区分 provenance 与修正原因；H4 early_be 跳空/穿价压力通过第二 fill assumption（tp_first_and_open_gap_stress）并列披露；但止损 0.75x/1.25x 宽度变体仅在 paper_stop_exact_legacy_order 主 fill（恒为 stop_price，含 min/max stop 截断）下评估，未施加跳空穿价第二 fill 压力，紧止损尾部风险可能被低估（见 §7.1）"),
        ("R-10", "P1/NO-GO", "立即收紧冷却上线", "NO_GO_MAINTAINED", "现行冷却对最终 PROBE/DIRECT 漏放 0；收紧属交易规则变更，禁止直改"),
        ("R-14 / H5", "P2", "同风险预算 sizing", "EXPLORATORY_ONLY_NOT_CHANGED", "risk_first_sizing_enabled=False 未改；留待 v2 到期确认性 H5"),
        ("R-15b / H4", "P2", "early_be_1r 固定入场配对", "EXPLORATORY_ONLY_NEGATIVE_PRIMARY", "离线主口径 mean_diff=-0.4741、CI 跨 0、正差 100% 集中 1 笔，右尾保留 0.909、左尾 -5.71；不支持上线，留待 v2 到期确认性读数"),
        ("R-16", "P0/红线", "切 trend_capture 为主账本出场", "NO_GO_MAINTAINED_AND_VERIFIED", f"主账本 100% 未切（重启后全 legacy）；离线 trend_capture profile 反事实 mean_diff=-0.7064 方向不支持切换；AB tc 非镜像自然闭合 21 对描述性 mean_diff=-1.8693（CI [-3.8051,-0.1320]、17 簇 MDE 3.591>效应绝对值功效不足、14 零/7 非零、右尾砍亏且多因素共线，仅作探索性旁证不作确认性「显著差于」结论），R-16 NO-GO 红线维持"),
        ("R-17", "P1", "AB 实验装置去污染", "MOSTLY_VERIFIED_RESIDUAL_CONFounding_NOTED", "两臂 enforce_ledger_exit_mode=True 生效（重启后 legacy 臂 0 tc-mode）；残余注意：legacy 臂 W_all 有 1 笔重启前 tc-mode、镜像 50U 仓占槽导致两臂入场集不齐，tc 臂绑定 early_be_pilot=True 多因素共线"),
        ("R-18", "P1", "15m LIVE/STALE/GAP 采集与状态修正", "OPEN_WITH_NEW_EVIDENCE", "发现池内 8 条决策复用 12-26 15:30 启动静态缓存 kline（lag 至 7710 分钟、latency 10047–14568ms）；仅因 lean 首行保留机制在 1 条 BNB 行看到 warmup TimeoutError（其余 7 条 warmup=None 非未回退证据）；主路径未落 market_data_health_shadow，data_health 每轮重置 OK 无跨轮持久报警"),
        ("R-19", "P1", "数据健康硬门接拒开新仓", "NOT_ENABLED_SHADOW_INCOMPLETE_AS_REQUIRED", "r19_hard_data_gate_enabled=False / health hard_gate_enabled=False；预注册 r19_hard_data_gate_enabled=false 一致，未提前开硬门"),
        ("R-20", "P1", "信号级随机入场安慰剂/负控", "NOT_RERUN_IN_THIS_ATTRIBUTION", "沿用 closure receipt 正控 20/20、负控业务红 48/53 记录；本窗做 early_be 出场时点安慰剂（mfe_mirage=False，样本分辨率有限）"),
        ("R-21a / R-22 / R-23", "P1", "PIT/warmup、UNKNOWN 分母与原因码去参数化", "PARTIAL_REASON_CODE_STILL_PARAMETERIZED", "gate reason_tags 仍含 SIDE_THRESHOLD_OFFSET_LONG_10.00、PROBE_BELOW_..._GAP_3.0 等带参数数字字面量（见 top15 表），去参数化未闭环"),
    ]
    prev_p0_p1 = {
        "source_receipt": "reports/strategy_optimization/20261226T074244Z-closure/receipt_20261226.json（generated 2026-12-26T07:44:24Z，engineering_status=DONE, strategy_verdict=NO_GO, readiness_status=FAIL）",
        "RB_status_table": [{"id": i, "item": n, "status": s, "evidence": e} for i, n, s, e in rb_prev],
        "R_items_status_table": [{"id": i, "priority": p, "item": n, "status": s, "evidence": e} for i, p, n, s, e in r_items],
        "INT_P_items_brief": [
            {"id": "INT-P01", "status": "OPEN", "note": "health cost_state 仍 NOT_RUN、cost_headroom=null；VPS cron healthcheck 参数【未能确认】"},
            {"id": "INT-P02", "status": "IN_PROGRESS_V2_CLOCK_RUNNING", "note": "v2 14 天固定行政窗口已开始计时且中途未重启，但尚未到 readout_ts"},
            {"id": "INT-P03", "status": "OPEN", "note": "funding NOT_RECORDED_V1，冲击/部分成交仍模型或未记录，成本结论基于 5+5bps"},
            {"id": "INT-P04", "status": "OPEN_EVIDENCED", "note": "SIDE_THRESHOLD_OFFSET_LONG_10.00 等硬编码字面量仍在 reasons 中生成并硬匹配"},
            {"id": "INT-P05 / INT-P06", "status": "UNCHANGED_OR_LOCKED", "note": "策略参数 0 修改经 m24 vs m26 resolved_config diff={} 再次证实；手工自测/回滚文档不在本离线归因修改范围"},
        ],
    }

    # 未确认事项与证据分级
    unresolved = [
        "【未能确认】VPS 远端 working_tree_dirty=True 的具体未提交 diff 原文（无 SSH 通道）；但运行时行为与 manifest/summary/账本字段证实 9814ae6 的 R-00/R-04/R-05 修复已生效。",
        "【未能确认】VPS systemd/cron 中 healthcheck 与清理任务的确切命令行参数（是否传 --health-json、window 参数）；本地只能确认 health.json 的 cost_state 仍为 NOT_RUN。",
        "【未能确认】真实 Binance 资金费率与账户实收资金费：账本 funding=NOT_RECORDED_V1，本报告净 PnL 不含资金费；资金费对各笔方向（空头收/付、多头收/付）的影响方向与幅度均【未能确认】，仅以 3bps/8h 最不利方向做压力测试。",
        "【未能确认】CUTOFF 之后 VPS 是否发生新的重启、换池或持仓异常：本报告全部结论严格冻结在 CUTOFF=2027-01-01 15:15:00 BJT。",
        "【未能确认】AB legacy 早期（首个日快照之前）paper_equity.json 的固定期初差 +0.2502（ab_tc 同 +0.2502、scout +0.126348）由何次状态迁移产生；已验证其自首个快照起在所有相邻快照区间完全恒定（Δrealized 残差为 0），对窗口内桥接影响为零。",
        "【未能确认】summary.json 的 gate_rejections_by_layer 各层内部计数的确切代码累加条件（已实证其和为多标签口径而非互斥决策数）。",
        "【代码事实】行号均已由 find_line 动态读取当前工作区文件核验；",
    ]
    evidence_tags = {
        "【代码事实】": "直接核对本地仓库源码/git 元数据得出，附动态核实的 file:line（见 meta.code_locations 与各节 code_ref 字段）",
        "【配置声明】": "config 文件或 manifest resolved_config 声明的参数；不等于运行期未被代码覆盖后的有效行为（如 q1 通道 exit_mode、early_breakeven）",
        "【日志实跑】": "decisions/paper_trades/paper_equity/paper_summary/summary/health/runtime.out 实跑落盘数据复算得出",
        "【推论】": "基于事实的统计/机制推断（如 AB 镜像占槽解释、MDE 所需 n_eff 投影），非直接观测",
        "【未能确认】": "受无 SSH、资金费未记录、CUTOFF 截断或外部状态不可见限制无法核实的事项",
    }

    # 核心结论摘要所需数字（供 MD 渲染直接读取，避免手抄）
    w_all_st = windows_stats_out["W_all"]
    w_new_st = windows_stats_out["W_new"]
    pre_v2_st = windows_stats_out["PRE_V2_OVERLAP"]
    vi_st = windows_stats_out["V2_OOS_INTERIM"]
    score_w = score_out["W_all"]["score_vs_net_full"]

    A = {
        "meta": {
            "title": "AI300 窗口盈亏归因离线复算（2026-12-26 00:00 BJT 至 2027-01-01 15:15 BJT）",
            "offline_readonly_statement": "纯离线只读复算：未调用 QuantDinger、未连接交易所、未下单、未重启进程、未修改生产代码/配置/日志/历史报告/历史脚本，未执行任何 git 写操作",
            "interpreter_note": ".venv/Scripts/python.exe（标准库 + 仓库内既有离线模块）",
            "timezone_convention": "所有窗口按北京时间 BJT (UTC+8) 标注并附 UTC 与 epoch；分析机器本地时区 UTC+9（不在正文时间标签中使用本地时区）；logs 日目录按 UTC 日期命名",
            "seed": SEED, "n_boot": N_BOOT, "n_perm": N_PERM,
            "pnl_rule": "只认 net_pnl_full（按 position_id 聚合 PAPER_CLOSE+PAPER_REDUCE 全腿）；成本 = Σ腿(entry_cost+fee+slippage)；margin_pnl 禁用；净额不含未记录资金费（NOT_RECORDED_V1），资金费方向影响【未能确认】",
            "criterion_fix_notice": "判据已修复为有符号 cost-sign-rule-v2-20261226（旧 abs() 在上期报告把 W_full 负期望误判 PASS 2.0463，本期复算同一 W_full 为 NEGATIVE_EXPECTANCY、signed=-2.0463）；严禁拿旧 bug 当当前事实，严禁自封 OOS PASS",
            "evidence_tags": evidence_tags,
            "code_locations": code_loc,
            "determinism_design": "硬编码 CUTOFF 与全部时间常量；事件按 recorded_at <= CUTOFF_TS、决策按 timestamp < CUTOFF_TS 过滤；runtime 扫描遇 >=CUTOFF cycle 块截断；会被覆写的 2027-01-01 JSON 快照采用已核实常数；seed=42；JSON 不写入运行时墙钟",
        },
        "window": {
            "W_all_lo": W_ALL_LO, "W_all_lo_bjt": wc.bjt_str(W_ALL_LO), "W_all_lo_utc": wc.utc_str(W_ALL_LO),
            "prev_report_cutoff": PREV_REPORT_CUTOFF, "prev_report_cutoff_bjt": wc.bjt_str(PREV_REPORT_CUTOFF),
            "cutoff_ts": CUTOFF_TS, "cutoff_bjt": wc.bjt_str(CUTOFF_TS), "cutoff_utc": wc.utc_str(CUTOFF_TS),
            "cutoff_determination": "核查 CUTOFF 附近最新落盘：main paper_equity.json updated_at=1798787715（15:15:15 BJT）、latest_kline_timestamp=1798786800（15:00:00 BJT 开盘的那根 15m bar，收盘于 15:15:00 BJT），summary.json updated_at=1798787716（15:15:16 BJT）。故最近完整 15m K 线收盘边界为 2027-01-01 15:15:00 BJT = 07:15:00 UTC = 1798787700，写死为 CUTOFF_TS；entry_time 采用 [lo, CUTOFF) 左闭右开，K 线序列采用 kline.timestamp < CUTOFF_TS（最后一根 bar 开盘 15:00 BJT），15:00–15:15 这根刚收完的 bar 可用于持仓出场/路径评估（kline.timestamp=15:00 < CUTOFF）",
            "cutoff_mod900": CUTOFF_TS % 900,
            "win_specs": {k: {"lo": v["lo"], "hi": v["hi"], "label_bjt": v["label_bjt"], "cut": v["cut"], "interpretation_tag": v["interpretation_tag"], "interpretation_note": v["interpretation_note"]} for k, v in wc.WIN_SPECS.items()},
            "reconciliation": recon,
        },
        "prereg_v2_interim_status": prereg_interim,
        "section1_run_and_rules_stability": sec1,
        "section2_ledger_closure_and_overall": {
            "ledger_scope_primary": "主账本 paper_trades.jsonl（ledger_id 为 'main' 或早期 None，目录层隔离）按 position_id 聚合 PAPER_CLOSE+PAPER_REDUCE 的 net_pnl_full；entry_time 落窗且已平仓（本窗 cohort 100% 已平仓）",
            "cohort_leg_ledger_id_counts_W_all": dict(cohort_leg_lids),
            "multi_ledger_non_additive_warning": "main、ab_legacy、ab_trend_capture、scout_micro 为四个独立账本实例（各初始资金 10000 USDT、各自 state_dir），绝不相加、绝不把 AB 总额当主账本绩效",
            "multi_ledger": multi_ledger_out,
            "ab_legacy_minus_489_to_minus_490_mystery": abl_mystery,
            "ab_legacy_near_split_ledger_id_artifact": near_split_info,
            "main_realized_vs_cohort_bridge_decomposition": {
                "W_all_cohort_net_full_sum": r4(sum(p["net_full"] for p in window_pos_objs["W_all"])),
                "main_delta_realized_by_recorded_at": r4(multi_ledger_out["main"]["realized_bridge_by_recorded_at"]["delta_realized_in_window_recorded_at"]),
                "carry_in_exit_legs_closed_in_window_but_opened_before_W0": carry_in_summary,
                "carry_in_exit_legs_net_pnl_full_sum": r4(sum(float(r["net_pnl_full"] or 0) for r in carry_in_exit_legs)),
                "carry_in_exit_legs_net_pnl_close_only_sum": r4(sum(float(r["net_pnl"] or 0) for r in carry_in_exit_legs)),
                "carry_in_close_only_net_pnl_exact_sum": sum(float(r.get("net_pnl") or 0.0) for r in carry_in_exit_legs),
                "carry_in_qnt_legs_close_only_exact_sum": sum(float(r.get("net_pnl") or 0.0) for r in carry_in_exit_legs if str(r.get("position_id", "")).startswith("QNTUSDT")),
                "carry_in_other3_legs_close_only_exact_sum": sum(float(r.get("net_pnl") or 0.0) for r in carry_in_exit_legs if not str(r.get("position_id", "")).startswith("QNTUSDT")),
                "carry_in_qnt_close_only_4dp": r4(sum(float(r.get("net_pnl") or 0.0) for r in carry_in_exit_legs if str(r.get("position_id", "")).startswith("QNTUSDT"))),
                "carry_in_other3_close_only_4dp": r4(sum(float(r.get("net_pnl") or 0.0) for r in carry_in_exit_legs if not str(r.get("position_id", "")).startswith("QNTUSDT"))),
                "delta_realized_minus_cohort_net_4dp_diff": r4(multi_ledger_out["main"]["realized_bridge_by_recorded_at"]["delta_realized_in_window_recorded_at"] - sum(float(p["net_full"]) for p in window_pos_objs["W_all"])),
                "plain_language_note": "白话对账：只看账本 realized_pnl 增量（-43.4185）比本窗新开仓 cohort 真实净额（-62.7701）少亏 19.3516 USDT（未舍入 19.3515594733）；这 19.35 恰好等于 5 条窗口前旧仓（carry-in）出场腿的出场侧 net_pnl 之和（QNT 两腿 close-only +25.2263 抵消 VVV/UNI/HYPE 3 条旧仓出场腿 -5.8747），并非本窗新开仓盈利——旧仓建仓成本早在窗口前 OPEN 时已从 realized_pnl 扣过。",
                "note": "窗口内 recorded_at 平仓腿里，有 5 条属于窗口前开仓的 carry-in 仓（VVV、UNI、HYPE 成本超时/止损 + QNT 追赶 TP2/TP3 两腿）；它们的 net_pnl_full 合计与 cohort 差通过 OPEN 成本时点与 entry_cost 摊分恒等式精确闭合（见 multi_ledger.main.realized_bridge_by_recorded_at）",
            },
            "windows_stats": windows_stats_out,
            "cost_headroom_v2_pure_function": cost_headroom_out,
            "turnover_and_daily": turnover_summary,
            "main_cutoff_snapshot_pinned": wc.VERIFIED_CUTOFF_SNAPSHOT_REFERENCE["main"],
            "main_equity_drawdown_from_ledger_snapshot": {
                "equity_at_cutoff": main_eq_cut, "initial_equity": 10000.0, "account_cum_return_pct": r4((main_eq_cut - 10000.0) / 100.0, 4),
                "equity_peak": wc.VERIFIED_CUTOFF_SNAPSHOT_REFERENCE["main"]["equity_peak"],
                "max_drawdown_ratio_from_paper_equity": wc.VERIFIED_CUTOFF_SNAPSHOT_REFERENCE["main"]["max_drawdown"],
                "max_drawdown_pct_from_paper_equity": r4(wc.VERIFIED_CUTOFF_SNAPSHOT_REFERENCE["main"]["max_drawdown"] * 100, 4),
            },
        },
        "section3_winners": sec3,
        "section4_losses": sec4,
        "section5_score_information": sec5,
        "section6_counterfactual_and_mechanism_audit": sec6,
        "section7_open_positions_and_lifecycle": sec7,
        "section8_data_quality_and_health": sec8,
        "section9_oos_eligibility": sec9,
        "prev_p0_p1_and_rb_status": prev_p0_p1,
        "core_numbers_digest": {
            "W_all_net": w_all_st["net"], "W_all_n": w_all_st["n"], "W_all_wins_losses_flats": [w_all_st["wins"], w_all_st["losses"], w_all_st["flats"]],
            "W_all_win_rate": w_all_st["win_rate"], "W_all_gross_cost": [w_all_st["gross"], w_all_st["cost"]],
            "W_all_PF_payoff": [w_all_st["pf"], w_all_st["payoff_ratio"]],
            "W_all_mean_ci95": [w_all_st["bootstrap"]["mean_net_ci_low"], w_all_st["bootstrap"]["mean_net_ci_high"]],
            "W_all_signed_headroom_and_status": [cost_headroom_out["W_all"]["book_no_funding_gate"]["signed_headroom"], cost_headroom_out["W_all"]["book_no_funding_gate"]["status"]],
            "W_new_net": w_new_st["net"], "W_new_n": w_new_st["n"], "overlap_n_net": [recon["overlap_1226_00_to_120022"]["n"], recon["overlap_1226_00_to_120022"]["net"]],
            "PRE_V2_OVERLAP_n_net": [pre_v2_st["n"], pre_v2_st["net"]], "V2_OOS_INTERIM_n_net_tag": [vi_st["n"], vi_st["net"], vi_st["interpretation_tag"]],
            "v2_start_end_readout": [V2_START_TS, V2_END_TS, V2_READOUT_TS],
            "elapsed_remaining_accrual_days": [r4(elapsed_days, 6), r4(remaining_acc_days, 6)],
            "score_rho_cluster_p_ci": [score_w["rho"], score_w["p_cluster_perm"], score_w["rho_cluster_bootstrap_ci95"]],
        },
        "unresolved_items": unresolved,
    }

    # 清理极小样本（如 PRE_V2_OVERLAP n=4）置换检验产生的 NaN/Inf，统一记为 null 并在 meta 留痕
    nonfinite_paths = []

    def _clean(x, path=""):
        if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
            nonfinite_paths.append(path)
            return None
        if isinstance(x, dict):
            return {k: _clean(v, f"{path}.{k}" if path else str(k)) for k, v in x.items()}
        if isinstance(x, list):
            return [_clean(v, f"{path}[{i}]") for i, v in enumerate(x)]
        return x

    A = _clean(A)
    A["meta"]["non_finite_to_null_note"] = {
        "count": len(nonfinite_paths), "paths": nonfinite_paths,
        "reason": "置换检验在极小样本（PRE_V2_OVERLAP n=4、仅4个簇）下返回 NaN，统一序列化为 JSON null，不参与显著性判断",
    }
    return A, cj


# ---------------------------------------------------------------------------
# Markdown 报告渲染
# ---------------------------------------------------------------------------


def mtable(headers, rows):
    def esc(v):
        if v is None:
            return "-"
        s = str(v)
        return s.replace("|", "\\|").replace("\n", " ")
    out = ["| " + " | ".join(esc(h) for h in headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for r in rows:
        out.append("| " + " | ".join(esc(v) for v in r) + " |")
    return "\n".join(out)


def agg_row_cells(label, a):
    return [
        label, a.get("n"), f"{a.get('wins')}/{a.get('losses')}/{a.get('flats')}",
        f"{a.get('win_rate')*100:.1f}%" if a.get("win_rate") is not None else "-",
        a.get("gross"), a.get("cost"), a.get("net"), a.get("mean_net"), a.get("median_net"),
        a.get("pf") if a.get("pf") is not None else "-", a.get("payoff_ratio") if a.get("payoff_ratio") is not None else "-",
    ]


def render_md(A, cj, hashes):
    L = []
    add = L.append
    w_st = A["section2_ledger_closure_and_overall"]["windows_stats"]
    ch_st = A["section2_ledger_closure_and_overall"]["cost_headroom_v2_pure_function"]
    pi = A["prereg_v2_interim_status"]
    wa = w_st["W_all"]
    wn = w_st["W_new"]
    pv = w_st["PRE_V2_OVERLAP"]
    vi = w_st["V2_OOS_INTERIM"]
    cs = A["section3_winners"]["concentration"]
    sc_w = A["section5_score_information"]["by_window"]["W_all"]["score_vs_net_full"]
    ml = A["section2_ledger_closure_and_overall"]["multi_ledger"]
    mystery = A["section2_ledger_closure_and_overall"]["ab_legacy_minus_489_to_minus_490_mystery"]

    # ---- 开头 ≤600 字核心结论摘要（严格控制在 600 字内） ----
    summary_text = (
        f"①W_all（按开仓entry_time）主账本{wa['n']}笔{wa['wins']}盈{wa['losses']}亏，净{wa['net']:.4f}（成本{wa['cost']:.4f}），胜率{wa['win_rate']*100:.2f}%，signed={ch_st['W_all']['book_no_funding_gate']['signed_headroom']:.4f}判据{ch_st['W_all']['book_no_funding_gate']['status']}（旧abs假PASS已废）。W_new {wn['n']}笔净{wn['net']:.4f}，重叠2笔-0.2338对账一致。"
        f"②v2起点12-26 16:00、end 01-09 16:00、readout 01-11 16:00（BJT）；CUTOFF仅过5.97/14天，V2_OOS_INTERIM（19笔净{vi['net']:.4f}）为INTERIM_MONITOR_NON_CONFIRMATORY：禁Holm确认结论/GO/PASS/FALSIFIED/改参。"
        f"③12-26 15:52 BJT于9814ae6重启后未再重启；R-00暗门、R-04（W_new误标0）、R-05追赶（QNT净+24.2399非alpha）生效；主账本early BE关闭。"
        f"④亏损发动机转为真初始止损（9笔），超时缩至2笔；赢家Top3占80.99%，平衡胜率47.07%高于实测34.78%；H4主口径mean_diff为负且正差100%单笔集中。score rho={sc_w['rho']:.4f}（簇p={sc_w['p_cluster_perm']:.4f}）不能拒零信息。四账本未平仓均0；8条陈旧K线决策data_health快照仍OK（每轮重置无持久报警），cost_state=NOT_RUN。"
    )
    assert len(summary_text) <= 600, f"摘要超长: {len(summary_text)} 字"

    add("# AI300 窗口盈亏归因离线复算与成员事实报告（2026-12-26 至 2027-01-01 CUTOFF）")
    add("")
    add(f"> **摘要字数**：{len(summary_text)} 字（≤600 字限制）。时间一律北京时间 BJT（UTC+8）并附 UTC/epoch；分析机本地时区 UTC+9 不作报告时间。")
    add("> **纪律声明**：纯离线只读复算，绝不调用 QuantDinger、不连交易所、不下单、不重启进程、不修改生产代码/配置/日志/历史报告/历史脚本、不执行任何 git 写操作。")
    add("")
    add("## 0. 核心结论摘要与关键数字速查")
    add("")
    add(summary_text)
    add("")
    add("> **红字级口径警示**：`V2_OOS_INTERIM` = **`INTERIM_MONITOR_NON_CONFIRMATORY`**（只作 liveness/readiness 描述监控）；`W_all` / `W_new` 跨 v2 起点（12-26 16:00 BJT）或预注册锁定时刻，仅作账本对账与描述性归因；`PRE_V2_OVERLAP` 为预注册前描述性基线。全文未计算确认性 H1/H4/H5 Holm p_adj，未宣布任何 GO/PASS/FALSIFIED。")
    add("")
    quick_rows = [
        ("W_all 平仓笔数 / 盈亏平", f"{wa['n']}（{wa['wins']}/{wa['losses']}/{wa['flats']}）", "A-JSON `section2_ledger_closure_and_overall.windows_stats.W_all.n`"),
        ("W_all 胜率 / PF / payoff", f"{wa['win_rate']*100:.2f}% / {wa['pf']:.4f} / {wa['payoff_ratio']}", "A-JSON `section2_ledger_closure_and_overall.windows_stats.W_all.win_rate`"),
        ("W_all 毛盈亏 / 双边成本 / 净额", f"{wa['gross']:.4f} / {wa['cost']:.4f} / **{wa['net']:.4f}**", "A-JSON `section2_ledger_closure_and_overall.windows_stats.W_all.net`"),
        ("W_all 单笔均值 95% 块自举 CI", f"[{wa['bootstrap']['mean_net_ci_low']:.4f}, {wa['bootstrap']['mean_net_ci_high']:.4f}]（n_blocks={wa['bootstrap']['n_blocks']}）", "A-JSON `section2_ledger_closure_and_overall.windows_stats.W_all.bootstrap.mean_net_ci_low`"),
        ("W_all 有符号 headroom / 判据状态 / 规则版本", f"{ch_st['W_all']['book_no_funding_gate']['signed_headroom']:.4f} / {ch_st['W_all']['book_no_funding_gate']['status']} / {ch_st['W_all']['book_no_funding_gate']['criterion_rule_version']}", "A-JSON `section2_ledger_closure_and_overall.cost_headroom_v2_pure_function.W_all.book_no_funding_gate.signed_headroom`"),
        ("W_new 笔数 / 净额", f"{wn['n']} / {wn['net']:.4f}", "A-JSON `section2_ledger_closure_and_overall.windows_stats.W_new.net`"),
        ("重叠段笔数 / 净额（与上期对账）", f"{A['window']['reconciliation']['overlap_1226_00_to_120022']['n']} / {A['window']['reconciliation']['overlap_1226_00_to_120022']['net']:.4f}", "A-JSON `window.reconciliation.overlap_1226_00_to_120022.net`"),
        ("PRE_V2_OVERLAP 笔数 / 净额（预注册前基线）", f"{pv['n']} / {pv['net']:.4f}", "A-JSON `section2_ledger_closure_and_overall.windows_stats.PRE_V2_OVERLAP.net`"),
        ("V2_OOS_INTERIM 笔数 / 净额（非确认性）", f"{vi['n']} / {vi['net']:.4f}（INTERIM_MONITOR_NON_CONFIRMATORY）", "A-JSON `prereg_v2_interim_status.V2_OOS_INTERIM_cohort_descriptive_summary.net`"),
        ("v2 start / end / readout（epoch / BJT）", f"{pi['start_ts']} ({pi['start_ts_bjt']}) / {pi['end_ts']} ({pi['end_ts_bjt']}) / {pi['readout_ts']} ({pi['readout_ts_bjt']})", "A-JSON `prereg_v2_interim_status.start_ts`"),
        ("CUTOFF（epoch / BJT / UTC）", f"{pi['cutoff_ts']} / {pi['cutoff_bjt']} / {pi['cutoff_utc']}", "A-JSON `prereg_v2_interim_status.cutoff_ts`"),
        ("CUTOFF 已过/剩余积累天数", f"{pi['elapsed_accrual_days_at_cutoff']} / {pi['remaining_accrual_days_at_cutoff']} 天（至读数剩 {pi['remaining_days_to_readout_at_cutoff']} 天）", "A-JSON `prereg_v2_interim_status.remaining_accrual_days_at_cutoff`"),
        ("重启 process_start 与代码版本", f"{pi['v2_restart_process_start_unix']}（{pi['v2_restart_process_start_bjt']}），commit 9814ae6（比重启早 399s）", "A-JSON `section1_run_and_rules_stability.process_start_and_manifest.v2_restart_process_start.ts`"),
        ("保本误标修正", f"原始 INITIAL_STOP_HIT 10 → 真初始止损 9 + 重启前误标 1（W_new 误标 0）", "A-JSON `section4_losses.exit_label_correction.mislabelled_be_as_initial_n`（C-JSON `w_all_exit_label_correction_summary.mislabelled_be_as_initial_n`）"),
        ("真初始止损发动机 vs 成本超时发动机净额", f"{A['section4_losses']['loss_engines_summary']['engine_A_true_initial_stop']['n']} 笔 / {A['section4_losses']['loss_engines_summary']['engine_A_true_initial_stop']['net']:.4f} vs {A['section4_losses']['loss_engines_summary']['engine_B_cost_breakeven_timeout']['n']} 笔 / {A['section4_losses']['loss_engines_summary']['engine_B_cost_breakeven_timeout']['net']:.4f}", "A-JSON `section4_losses.loss_engines_summary.engine_A_true_initial_stop.net`"),
        ("赢家 Top1 / Top3 占比与平衡胜率缺口", f"Top1 {cs['top1_share_of_winner_net_pct']}% / Top3 {cs['top3_share_of_winner_net_pct']}%；平衡胜率 {cs['breakeven_win_rate_pct']}% > 实测 {wa['win_rate']*100:.2f}%（差 {cs['breakeven_minus_actual_win_rate_pp']:.2f}pp）", "A-JSON `section3_winners.concentration.breakeven_win_rate`"),
        ("score vs 净额 rho / 簇置换 p / 簇 CI", f"{sc_w['rho']:.4f} / {sc_w['p_cluster_perm']:.4f} / {sc_w['rho_cluster_bootstrap_ci95']}", "A-JSON `section5_score_information.by_window.W_all.score_vs_net_full.rho`"),
        ("H4 early_be_1r 主口径 mean_diff / CI（描述性）", f"{cj['counterfactual_scenarios_W_all']['H4_early_be_1r__paper_stop_exact_legacy_order']['mean_diff']:.4f} / {cj['counterfactual_scenarios_W_all']['H4_early_be_1r__paper_stop_exact_legacy_order']['ci95_diff']}", "C-JSON `counterfactual_scenarios_W_all.H4_early_be_1r__paper_stop_exact_legacy_order.mean_diff`"),
        ("主账本窗口 Δrealized（按 recorded_at）", f"{ml['main']['realized_bridge_by_recorded_at']['delta_realized_in_window_recorded_at']:.4f}（回放-快照差 0.0）", "A-JSON `section2_ledger_closure_and_overall.multi_ledger.main.realized_bridge_by_recorded_at.delta_realized_in_window_recorded_at`"),
        ("ab_legacy realized -489.49→-490.15 差值", f"{mystery['diff_realized_exact']:.8f}（由 5 条独立 AB 事件解释，残差 {mystery['ab_legacy_5_events_delta_residual_vs_snapshot_diff']:.2e}）", "A-JSON `section2_ledger_closure_and_overall.ab_legacy_minus_489_to_minus_490_mystery.diff_realized_exact`"),
        ("QNT 追赶两腿 net_full / net_pnl 合计", f"{A['section7_open_positions_and_lifecycle']['QNT_lifecycle']['window_catchup_sum_net_pnl_full']:.6f} / {A['section7_open_positions_and_lifecycle']['QNT_lifecycle']['window_catchup_sum_net_pnl_close_only']:.6f}（LIFECYCLE_CATCHUP_TRANSITION）", "A-JSON `section7_open_positions_and_lifecycle.QNT_lifecycle.window_catchup_sum_net_pnl_full`"),
        ("四账本 CUTOFF 未平仓数", "main 0 / ab_legacy 0 / ab_trend_capture 0 / scout_micro 0", "A-JSON `section7_open_positions_and_lifecycle.end_of_window_open_positions_all_ledgers.main.cutoff_snapshot_open_positions_pinned`"),
        ("15m 全局 K 线网格 / 陈旧 kline 决策行", f"{A['section8_data_quality_and_health']['kline_grid_and_staleness']['global_union_distinct_kline_ts_present']}/{A['section8_data_quality_and_health']['kline_grid_and_staleness']['global_union_expected_15m_grid_points']}；陈旧决策 {len(A['section8_data_quality_and_health']['kline_grid_and_staleness']['stale_kline_rows_detail'])} 行（0 开仓）", "A-JSON `section8_data_quality_and_health.kline_grid_and_staleness.decision_rows_with_stale_kline_lag_over_20min_n`"),
    ]
    import re as _re
    for _label, _val, _ref in quick_rows:
        for _kind, _pth in _re.findall(r"(A-JSON|C-JSON)\s+`([^`]+)`", _ref):
            resolve_path(A if _kind == "A-JSON" else cj, _pth)
    add(mtable(["指标", "数值", "键路径（A-JSON / C-JSON）"], quick_rows))
    add("")
    add("**本报告哈希与文件定位**（确定性复算产物，不含运行时墙钟）：")
    add(mtable(["文件", "SHA-256"], [[k, f"`{v}`"] for k, v in hashes.items()]))
    add("")

    # ---- 1 窗口、CUTOFF、上期对账与 v2 中期状态 ----
    add("## 1. 窗口定义、CUTOFF 核实、上期对账与预注册 v2 中期边界")
    add("")
    add("### 1.1 窗口与 CUTOFF")
    add("")
    wrows = []
    for k, v in A["window"]["win_specs"].items():
        wrows.append([k, v["label_bjt"], v["lo"], v["hi"], v["interpretation_tag"]])
    add(mtable(["窗口", "BJT 区间（左闭右开）", "lo epoch", "hi epoch", "解释标签"], wrows))
    add("")
    add(f"- CUTOFF 核实说明【日志实跑】：{A['window']['cutoff_determination']}（CUTOFF mod900={A['window']['cutoff_mod900']}，恰好为 15m 网格边界）。")
    add("- 日切口径【代码事实/日志实跑】：`logs` 日目录按 **UTC 日期** 切分（12-26 00:00–08:00 BJT 的数据在 `logs/2026-12/2026-12-25/`）；`W_all` 首 8 小时已完整纳入。K 线时间锚点用 `kline.timestamp`（bar 开盘），正常 `decisions.timestamp - kline.timestamp = 910s`（收盘后 10s 处理）。")
    add("")
    rec = A["window"]["reconciliation"]
    add("### 1.2 上期报告对账与可加性【日志实跑】")
    add("")
    add(f"- 上期 `W_full` 重算（含端点）：n={rec['prev_W_full_recomputed_incl_hi']['n']}、净={rec['prev_W_full_recomputed_incl_hi']['net']}，与上期发布值（n={rec['prev_W_full_recomputed_incl_hi']['prev_published_n']}、净={rec['prev_W_full_recomputed_incl_hi']['prev_published_net']}）**完全一致**。")
    add(f"- 重叠段 `[12-26 00:00:00, 12:00:22) BJT`：n={rec['overlap_1226_00_to_120022']['n']}，净 **{rec['overlap_1226_00_to_120022']['net']}** USDT，毛 {rec['overlap_1226_00_to_120022']['gross']}、成本 {rec['overlap_1226_00_to_120022']['cost']}。逐笔与上期发布净额（4 位小数舍入值）一致（下表差值 -6.2e-07 / +4.77e-05 纯为上期发布值 4 位小数舍入差）。")
    add(mtable(["position_id", "方向", "通道", "exit_mode", "出场原因", "本期净额", "上期报告净额", "差"],
               [[r["position_id"], r["side"], r["channel"], r["exit_mode"], r["exit_reason"], r["net_full"], r["prev_report_net"], r["net_diff_vs_prev_report"]] for r in rec["overlap_1226_00_to_120022"]["rows"]]))
    add("")
    add(f"- 可加性精确成立：`W_all = W_new + 重叠段`，笔数 {len(A['section3_winners']['winners_full_detail']) + len(A['section4_losses']['losers_full_detail'])} = {wn['n']} + 2，净额 {rec['additivity_check']['W_new_plus_overlap_net']} vs {rec['additivity_check']['W_all_net']}（精确浮点差 {rec['additivity_check']['net_diff_exact']:.2e}）。上期 `12-26 00:00` 前开仓的 24 笔（净 {rec['prev_W_full_pre_1226_positions']['net']}）不进入本期 `W_all`。")
    add("")

    add("### 1.3 预注册 v2 中期状态（`prereg_v2_interim_status`）与 `INTERIM_MONITOR_NON_CONFIRMATORY`")
    add("")
    add(f"- 预注册版本/hash：`{pi['prereg_version']}`，hash=`{pi['prereg_hash_expected']}`，重算校验 match={pi['prereg_hash_verified_match']}。")
    add(f"- `locked_at`：`{pi['locked_at']}`（unix `{pi['locked_at_unix']}`，BJT `{pi['locked_at_bjt']}`，UTC `{pi['locked_at_utc']}`）。")
    add(f"- `v2_restart_process_start_unix`：`{pi['v2_restart_process_start_unix']}`（BJT `{pi['v2_restart_process_start_bjt']}`），依据文件与行号：**`{pi['process_start_evidence_file_and_line']}`**（行内容：`{pi['process_start_evidence_line_text']}`）。全窗口扫描仅 **1 次** process_start。")
    add(f"- `start_ts`：规则 `{pi['start_ts_rule']}` → {pi['start_ts_formula_eval']}；即 **{pi['start_ts']} = {pi['start_ts_utc']} UTC = {pi['start_ts_bjt']} BJT**。")
    add(f"- `end_ts`：**{pi['end_ts']} = {pi['end_ts_utc']} UTC = {pi['end_ts_bjt']} BJT**；`readout_ts`：**{pi['readout_ts']} = {pi['readout_ts_utc']} UTC = {pi['readout_ts_bjt']} BJT**。")
    add(f"- CUTOFF（`{pi['cutoff_bjt']} BJT`）远早于 `end_ts` 与 `readout_ts`（`cutoff_far_before_end_and_readout={pi['cutoff_far_before_end_and_readout']}`）：已过积累期 **{pi['elapsed_accrual_days_at_cutoff']} 天（{pi['accrual_progress_pct']}%）**，剩余积累期 **{pi['remaining_accrual_days_at_cutoff']} 天（{pi['remaining_accrual_hms_text']}）**，距读数还剩 **{pi['remaining_days_to_readout_at_cutoff']} 天（{pi['remaining_days_to_readout_hms_text']}）**。")
    add("- 强制纪律（团队补充约束）：")
    for p in pi["mandatory_prohibitions"]:
        add(f"  - {p}")
    add(f"- 红队边界说明：{pi['red_team_boundary_note']}")
    add("")

    # ---- 2 运行与规则稳定性 ----
    s1 = A["section1_run_and_rules_stability"]
    add("## 2. 运行与规则稳定性（分析 1）")
    add("")
    add(f"- 运行环境【代码事实/日志实跑】：日志产自 **Linux VPS**（manifest `cli_args.log_root={s1['runtime_host_and_environment']['cli_args_log_root']}`），同步到本地 Windows 分析机（hostname `{s1['runtime_host_and_environment']['local_hostname']}`）后离线只读复算；本地分析机未运行任何交易进程。")
    c9814 = s1["process_start_and_manifest"]["commit_9814ae6"]
    add(f"- Git 与重启先后【代码事实+日志实跑】：`9814ae6` 提交于 `{c9814['utc']} UTC`（`{c9814['bjt']} BJT`，epoch `{c9814['ts']}`）；唯一重启 `process_start` 在 `{pi['v2_restart_process_start_utc']} UTC`（`{pi['v2_restart_process_start_bjt']} BJT`），**晚于提交 {c9814['restart_minus_commit_seconds']} 秒（6m39s）**。基线 `ce494bc` 提交于 `{s1['process_start_and_manifest']['baseline_commit_ce494bc']['utc']} UTC`。窗口内此后 **0 次重启**（cycle 首 `{s1['process_start_and_manifest']['cycle_first_last']['first_bjt']}` 至末 `{s1['process_start_and_manifest']['cycle_first_last']['last_bjt']}` 连续运行）。")
    add(f"- 实跑加载代码判断：{s1['process_start_and_manifest']['loaded_code_version_judgment']}。注意 `working_tree_dirty=True`，VPS 未提交 diff 原文【未能确认】。")
    add("")
    cm = s1["config_vs_manifest"]
    add("### 2.1 config vs manifest、config_sha256 与 model_version")
    add("")
    add(f"- `config_sha256`：manifest 值 `{cm['manifest_config_sha256']}`；本地 `configs/entry_chain.dry_run_regime_shadow.json` 原始字节 sha256=`{cm['local_config_raw_bytes_sha256']}`（CRLF 行尾），归一化为 LF 后 sha256=`{cm['local_config_lf_normalized_sha256']}`，**与 manifest 精确相等** → 配置内容未变，差异仅换行符【代码事实】。")
    add(f"- `resolved_config` diff（m24 vs m26）：`{cm['m24_vs_m26_resolved_config_diff']}`（策略参数 diff 为 `{{}}`，`production_strategy_parameters_changed=false`）。")
    add(f"- `model_version` / `exit_mode`：主 `summary.json` 与 `health.json` 顶层均无 `config_sha256`/`model_version`/`exit_mode`（health 对应字段为 null）；`decisions.jsonl` 的 `model_version` 统一为 `{list(cm['decisions_model_version_counter_in_window'].keys())}`（代码生成点 `{A['meta']['code_locations']['decision_model_version_set']['ref']}`，`target_tier` 后缀）；manifest `exit_mode='{cm['manifest_exit_mode']}'`、`lifecycle_caliber_version='{cm['manifest_lifecycle_caliber_version']}'`、`data_gate_version='{cm['manifest_data_gate_version']}'`。")
    add("")
    add("### 2.2 配置未变但运行规则因代码改变、R-00 暗门与 R-04 生效证据")
    add("")
    sr = s1["strategy_rules_changed_by_code_not_config"]
    add(f"- 配置不变、行为改变：{sr['behavior_change_post_restart']}。主账本 `paper_exit_mode` 配置声明为 `legacy`【配置声明】，有效行为重启后严格 `legacy`【日志实跑】（W_all exit_mode 分布 `{sr['main_exit_mode_counts_W_all']}`）。重启后 `q1_trend_launch` 的 5 笔全部跑 `legacy`（如 `{sr['post_restart_q1_positions'][0]['position_id']}` exit_mode=`{sr['post_restart_q1_positions'][0]['exit_mode']}`），不再走通道配置的 `trend_capture`。")
    add(f"- 源码机制【代码事实】：`paper_exit_config`（`{A['meta']['code_locations']['paper_exit_config_def']['ref']}`）主账本传 `enforce_ledger_exit_mode=True`（默认 False 见 `{A['meta']['code_locations']['enforce_ledger_default']['ref']}`）且不传 `early_breakeven_enabled`（默认 False，`{A['meta']['code_locations']['early_be_default']['ref']}`）；`PaperTradingLedger._position_exit_config`（`{A['meta']['code_locations']['pos_exit_config_def']['ref']}`）在 `enforce_ledger_exit_mode=True` 时强制账本 mode；运行时热偏离复位块在 `{A['meta']['code_locations']['R00_hot_reset_if']['ref']}`。")
    add(f"- R-00 暗门状态【代码事实+日志实跑】：config 中 `paper_ab_auto_switch_enabled` 仍为 **`{s1['R00_dark_gate_audit']['paper_ab_auto_switch_enabled_in_config']}`**【配置声明】，但 `effective_paper_exit_mode`（`{A['meta']['code_locations']['effective_mode_fn']['ref']}`）恒返回 config，auto_switch 只写 `shadow_only` 建议（赋值块 `{A['meta']['code_locations']['auto_switch_shadow_only']['ref']}`–`:{A['meta']['code_locations']['auto_switch_main_ledger_applied_false']['ref'].rsplit(':', 1)[1]}`，即 `:1487-1489`；函数入口 `{A['meta']['code_locations']['auto_switch_fn']['ref']}`；字段含 `scope='shadow_only'`、`main_ledger_applied=False`），summary `paper_ab_switch_state={{}}`、`effective_paper_exit_mode='legacy'`，本地无 `ab_switch_state.json`，`exit_mode reset to config` WARN 次数 **0**，重启后新开 main 19/19 笔（及 W_new 21/21 笔）`legacy` → **暗门实质闭环**。")
    add(f"- R-04 标签修复【代码事实+日志实跑】：`provenance_v2_enabled` 默认 True（`{A['meta']['code_locations']['prov_v2_default']['ref']}`），平仓原因按 provenance 分流（`{A['meta']['code_locations']['provenance_reason_rule']['ref']}`），summary `lifecycle_caliber_version='exit-reason-v2'`；**重启后新开 19 笔 19/19 带 `stop_class_v2`**。`W_new` 21 笔中共 `{s1['R04_provenance_and_label']['post_restart_close_rows_with_stop_class_v2_n']}/{s1['R04_provenance_and_label']['w_new_closed_n']}` 带 `stop_class_v2`——未带的 2 笔（NEAR 12:15、TAO 12:30 开仓，13:30/13:45 平仓）均在 15:52:16 重启前已开仓且已平仓，为旧代码 legacy 真初始止损行。{s1['R04_provenance_and_label']['w_new_pre_restart_rows_note']}")
    add(f"- 池稳定性【日志实跑】：重启前池 `{s1['R05_pool_external_and_pool_stability']['pool_pre_restart_size']}` 只 → 重启后恒为 **`{s1['R05_pool_external_and_pool_stability']['pool_post_restart_size']}`** 只（掉出 `{s1['R05_pool_external_and_pool_stability']['dropped_symbols']}`，新增 `{s1['R05_pool_external_and_pool_stability']['added_symbols']}`）；重启后每日 health `symbols` 数稳定为 17。")
    add(f"- 未提交改动与下单安全【日志实跑】：本地 `git status --short` 已跟踪文件修改 **{s1['git_and_working_tree']['local_tracked_modified_count']}** 个（未跟踪项 {s1['git_and_working_tree']['local_untracked_files_count']} 个，为历史文档/脚本与本次新增分析文件）；summary/health `orders_submitted=0`、`exchange_mutation_enabled=false`，窗口内 runtime `orders_submitted` 行 {s1['orders_and_exchange_safety']['runtime_orders_submitted_lines_in_window_prefix']} 行非零 **{s1['orders_and_exchange_safety']['runtime_orders_submitted_nonzero_lines']}** 行。")
    add("")

    # ---- 3 账本闭合与总体绩效 ----
    s2 = A["section2_ledger_closure_and_overall"]
    add("## 3. 账本闭合与总体绩效（分析 2）")
    add("")
    add("### 3.1 四账本独立性与多账本总览（绝不相加）")
    add("")
    add("**铁律声明**：`main`、`ab_legacy`、`ab_trend_capture`、`scout_micro` 是四个独立 `PaperTradingLedger` 实例（初始资金均 **10000 USDT**、各自独立 `state_dir` 与 `paper_equity.json`），**分开列示、绝不相加**，AB 整体盈亏不能当作主账本盈亏。")
    add("")
    ml_rows = []
    for k, v in ml.items():
        w_all_l = v["window_cohorts_closed"]["W_all"]
        csnap = v["cutoff_snapshot_pinned"]
        ml_rows.append([
            k, v["trade_load_meta"].get("unique_rows", v["trade_load_meta"].get("unique_rows")),
            w_all_l["n"], w_all_l["win_rate"] if w_all_l["win_rate"] is not None else "-", w_all_l["net"], w_all_l["cost"],
            f"{csnap['realized_pnl']:.4f}", f"{csnap['equity']:.4f}", csnap["open_positions"],
        ])
    add(mtable(["账本", "事件行(去重后<=CUTOFF)", "W_all 平仓 n", "胜率", "W_all 净(net_full)", "W_all 成本", "CUTOFF 持久 realized", "CUTOFF equity", "期末未平仓"], ml_rows))
    add("")
    _ab_pol_m3 = A["section6_counterfactual_and_mechanism_audit"]["ab_mechanism_audit"]["pollution_and_asymmetry"]
    add(
        f"> **多账本构成脚注（M-3）**：`ab_legacy` W_all 119 笔中含 **98 笔** 50 USDT 镜像采样仓（`channel=mirror_ab_sample`，未舍入合计净额 **{_ab_pol_m3['mirror_sample_exact_net_sum_W_all']:.4f} USDT**），非镜像仓仅 **21 笔**（未舍入合计净额 **{_ab_pol_m3['non_mirror_exact_net_sum_W_all']:.4f} USDT**）。"
        f"这 21 笔非镜像仓是主账本 23 笔的**真子集**（`issubset={_ab_pol_m3['non_mirror_21_is_exact_subset_of_main_23']}`，主账本多出的 2 笔为 `{', '.join(_ab_pol_m3['main_23_minus_ab_legacy_non_mirror_pids'])}`，AB legacy 未开这两笔）；AB legacy 两臂之差见 §7.4 配对与差集分析。"
        "四个账本各自独立，**AB 各臂之间绝不相加，AB legacy 整体（含镜像仓）也绝不代表主账本**。"
    )
    add("")
    add("- `ledger_id` 与目录归属【日志实跑】：各文件集中均同时存在 `ledger_id` 已打标与早期 `ledger_id=None` 历史行（如 main 文件集内 `None` 77 条、`main` 616 条；ab_legacy 文件集内 `None` 470 条、`ab_legacy` 3070 条）。主账本通过主目录隔离 + `ledger_id in (None,'main')` 过滤；W_all cohort 各持仓的所有腿 `ledger_id` 均一致（混合腿持仓数=0），不存在跨账本串腿。")
    add(f"- **`-489.49 → -490.15` 谜底与 `realized_pnl` 持久性**【日志实跑+代码事实】：{mystery['paper_summary_vs_summary_distinction']}。")
    add(f"  - 12-31 快照 `paper_summary/paper_equity` realized=`{mystery['dec_31_snapshot_realized']:.10f}`，CUTOFF 快照 pinned realized=`{mystery['cutoff_snapshot_realized_pinned']:.10f}`，差=`{mystery['diff_realized_exact']:.10f}`。")
    add(f"  - 主账本 `2027-01-01/paper_trades.jsonl` 大小 **{mystery['main_paper_trades_2027_01_01_size_bytes']} 字节**：主账本最后一笔落账在 `{mystery['main_last_event_recorded_at_bjt_and_utc']['bjt']} BJT`（UTC `{mystery['main_last_event_recorded_at_bjt_and_utc']['utc']}`），早于 UTC 2027-01-01 00:00:00（BJT `{mystery['main_utc_day_boundary_2027_01_01_00_UTC_bjt']}`），因此 UTC 01-01 主账本事件数为 **{mystery['main_events_on_utc_2027_01_01_count']}**。")
    add(f"  - 而 AB legacy 在 UTC 01-01（BJT 08:00 后）有 **{len(mystery['ab_legacy_5_events_on_2027_01_01_utc'])} 条自身事件**，对 `realized_pnl` 的增量贡献合计 `{mystery['ab_legacy_5_events_realized_delta_sum']:.10f}`，与快照差残差 `{mystery['ab_legacy_5_events_delta_residual_vs_snapshot_diff']:.2e}`（精确为 0）：")
    add(mtable(["event", "symbol", "reason", "channel", "net_pnl", "net_pnl_full", "fee+slip", "对 realized 增量", "recorded_at BJT"],
               [[r["event"], r["symbol"], r["reason"], r["channel"], r4v(r["net_pnl"], 6) if False else (round(r["net_pnl"], 6) if r["net_pnl"] is not None else None), round(r["net_pnl_full"], 6) if r["net_pnl_full"] is not None else None, r["fee_plus_slip"], round(r["realized_pnl_delta_contribution"], 8), r["recorded_at_bjt"]] for r in mystery["ab_legacy_5_events_on_2027_01_01_utc"]]))
    add("")
    add("- 跨日去重与持久性桥接：主账本 `recorded_at<=CUTOFF` 共 **693** 条唯一事件、跨日重复 **0**、坏 JSON 行 **0**（去重键 `(ledger_id, position_id, event, recorded_at, fraction, reason)`）；每个日 `paper_equity.json` 的 `realized_pnl` 与事件流回放差均为 **0.0**，且 `equity = initial_equity + realized_pnl + unrealized_pnl` 误差 0。而 `summary.json` 的 `decision_counts`/`gate_rejections_by_layer`/`near_miss_count` 是进程会话累计、重启清零（已由重启后 `PROBE+DIRECT=22` 与文件计数精确验证）。")
    add(f"- AB/scout 全历史回放与快照存在固定期初常数差（`replay - snapshot` 恒为 `{ml['ab_legacy']['daily_snapshot_replay_audit_1225_to_1231']['distinct_replay_minus_snapshot_diffs']}`，ab_tc 同为 0.2502，scout 为 0.126348），自首个快照后所有相邻快照区间 Δrealized 增量残差为 0（期初差做差抵消，来源为早期状态基线【未能确认】）。另外 `{A['section2_ledger_closure_and_overall']['ab_legacy_near_split_ledger_id_artifact']['position_id']}` 的 OPEN 为 `ledger_id=None`、CLOSE 为 `ledger_id='ab_legacy'`，机械按 `(ledger_id, position_id)` 分组会产生'伪未平仓'，按 position_id 合并早已平仓，不是实际持仓。")

    add("### 3.2 主账本 W_all / W_new / 分段总体绩效与成本闭合")
    add("")
    phead = ["窗口", "n", "盈/亏/平", "胜率", "毛", "成本", "净", "均值", "中位", "PF", "payoff"]
    add(mtable(phead, [agg_row_cells(k, w_st[k]) for k in ("W_all", "W_new", "PRE_V2_OVERLAP", "V2_OOS_INTERIM")]))
    add("")
    add("（注：`PRE_V2_OVERLAP` 是预注册前描述性基线，`V2_OOS_INTERIM` 是 **`INTERIM_MONITOR_NON_CONFIRMATORY`** 未到期中段；两者可加性：`PRE_V2_OVERLAP + V2_OOS_INTERIM = W_all`，净额 `-41.8485 + (-20.9216) = -62.7701` 精确成立。）")
    add("")
    detail_stat_rows = []
    for k in ("W_all", "W_new", "PRE_V2_OVERLAP", "V2_OOS_INTERIM"):
        s = w_st[k]
        b = s["bootstrap"]
        detail_stat_rows.append([
            k, f"[{b['mean_net_ci_low']:.4f}, {b['mean_net_ci_high']:.4f}]", f"n_blocks={b['n_blocks']}, n_eff={b['n_eff_kish']}",
            f"[{b['pf_ci_low'] if b['pf_ci_low'] is not None else '-'}, {b['pf_ci_high'] if b['pf_ci_high'] is not None else '-'}]",
            f"min={s['min_net']}, max={s['max_net']}", f"平均赢 {s['avg_win'] if s['avg_win'] is not None else '-'} / 平均亏 {s['avg_loss'] if s['avg_loss'] is not None else '-'}",
            f"{s['cost_pct_of_notional']}%（cost/名义）", f"cost/R中位 {s['cost_over_risk_median']}", f"{s['max_drawdown_closed_seq_usdt']} USDT",
        ])
    add(mtable(["窗口", "单笔均值 95% 块 CI", "块数/有效样本", "PF 95% 块 CI", "单笔极值", "平均赢/亏", "成本/名义", "成本/1R", "平仓序最大回撤"], detail_stat_rows))
    add("")
    add(f"- Bootstrap 参数：`block_bootstrap` 按 `symbol|utc_day`（entry_time UTC 日）整块重抽，`n_boot=4000, seed=42, alpha=0.05`（与上周一致）；Kish n_eff 按块大小计算（W_all 23 笔仅 19 簇、n_eff=17.06），低功效明显，CI 宽跨正负。W_all 均值为负（{wa['mean_net']} USDT/笔），但 CI 上界 >0，不能当作'已显著证伪'。")
    add(f"- 净值与回撤【日志实跑】：主账本初始 10000 USDT，CUTOFF 快照 `equity={s2['main_equity_drawdown_from_ledger_snapshot']['equity_at_cutoff']}`（账户累计收益 {s2['main_equity_drawdown_from_ledger_snapshot']['account_cum_return_pct']}%），`equity_peak={s2['main_equity_drawdown_from_ledger_snapshot']['equity_peak']}`，`paper_equity.max_drawdown={s2['main_equity_drawdown_from_ledger_snapshot']['max_drawdown_ratio_from_paper_equity']:.4f}`（{s2['main_equity_drawdown_from_ledger_snapshot']['max_drawdown_pct_from_paper_equity']}%）。W_all cohort 平仓顺序累计曲线最大回撤 **{wa['max_drawdown_closed_seq_usdt']} USDT**（终值 cum {wa['net']}）。")
    add("- 成本铁律与 `margin_pnl`【代码事实】：PnL 只认 `net_pnl_full`；双边成本 `cost = Σ_{CLOSE+REDUCE腿}(entry_cost+fee+slippage)`（`entry_cost` 已按平仓比例摊分，每腿只含自身份额）；`margin_pnl` 在 `paper_summary.json` 标记为 `deprecated_leverage_double_count`，全程禁用。`assert_cost_closed(tol=1e-6)` 对 W_all 36 条出场腿断言通过：`gross=-22.784244 - cost=39.985815 - net=-62.770059` 汇总残差 **-4.26e-14**，逐行最大绝对残差 **3.55e-15**，持仓级 `|gross-cost-net|` 最大值 **0.0**（无 >1e-12 非零残差持仓）。资金费 `FUNDING_RATE_VERSION='NOT_RECORDED_V1'`（`src/observability/cost_caliber.py:30`），**净额不含资金费**，各仓位资金费收付方向影响【未能确认】。")
    add("")

    add("### 3.3 有符号 `classify_cost_headroom` 判据结果（`criterion_rule_version` 打印）")
    add("")
    add(f"- 判据版本：`{ch_st['W_all']['book_no_funding_gate']['criterion_rule_version']}`，`criterion_hash={ch_st['W_all']['book_no_funding_gate']['criterion_hash']}`，`criterion_version={ch_st['W_all']['book_no_funding_gate']['criterion_version']}`【代码事实：函数位于 `scripts/analysis/cost_headroom.py:114`，有符号公式 `signed = mean / cost` 在 `:182`，版本字段在 `:144`】。")
    ch_rows = []
    for wn_k in ("W_all", "W_new", "OVERLAP_1226_PREV_CUTOFF", "PRE_V2_OVERLAP", "V2_OOS_INTERIM", "W_full_prev"):
        v = ch_st[wn_k]["book_no_funding_gate"]
        st_v = ch_st[wn_k]["funding_stress_3bps_per_8h_boundary"]
        ch_rows.append([
            wn_k + ("（INTERIM）" if wn_k == "V2_OOS_INTERIM" else ""),
            f"{v['status']} / {v['reason_code']}", v["passes"], v["signed_headroom"], v["expectancy_per_trade"]["point"],
            f"[{round(v['expectancy_per_trade']['ci_low'],4) if v['expectancy_per_trade']['ci_low'] is not None else None}, {round(v['expectancy_per_trade']['ci_high'],4) if v['expectancy_per_trade']['ci_high'] is not None else None}]",
            f"{v['expectancy_per_trade']['n_blocks']}（min 10）", v["mde"], f"{st_v['status']}（signed={st_v['signed_headroom']}）",
        ])
    add(mtable(["窗口（book_no_funding_gate 口径）", "status / reason_code", "passes", "signed_headroom", "mean", "95% CI", "n_blocks", "MDE", "3bps/8h 压力路径结果"], ch_rows))
    add("")
    add("- 判据口径解释【代码事实】：状态优先级严格执行有符号规则：①`mean<=0` 且 `ci_high>0` 时返回 **`status=NO_EDGE_OR_COST_BOUND` 而 `reason_code=NEGATIVE_EXPECTANCY`**（点估计证伪先于 MDE 和 funding 检查，故 `funding_required_UNKNOWN` 结果与基础口径同为 `NO_EDGE_OR_COST_BOUND`，而不是 UNKNOWN/FUNDING_MISSING）；②`n_blocks<10`（重叠段 2 块、PRE_V2_OVERLAP 4 块）优先返回 `UNDERPOWERED/BLOCKS_BELOW_MINIMUM`；③`W_full_prev` 重算 `mean=-3.5694, CI=[-6.6697,-0.6591]` → `NEGATIVE_EXPECTANCY`（`signed=-2.046348`），与 prereg `known_facts` 逐位吻合，而上期旧报告 JSON 里写的却是旧 `abs()` 公式 `PASS 2.0463`（该 bug 已修，不能当当前事实）。")
    st_w = ch_st['W_all']['funding_stress_3bps_per_8h_boundary']
    add(f"- Funding 压力路径明细：W_all 中 **{st_w['stress_positions_crossing_8h_boundary']}** 笔持仓跨越 UTC 00/08/16 资金费时点（共跨 **{st_w['stress_8h_boundaries_crossed_total']}** 次 8h 边界），按 3bps/次最不利方向加成本 **{st_w['stress_extra_cost_sum_usdt']}** USDT 后，压力均值 {st_w['expectancy_per_trade']['point']}，signed_headroom = **{st_w['signed_headroom']}**，状态仍为 `{st_w['status']}`；且 funding 实测 `NOT_RECORDED_V1` 不满足白名单。`V2_OOS_INTERIM` 的上述 cost_headroom 只是 **`INTERIM_MONITOR_NON_CONFIRMATORY`** 纯函数中期描述读数。")
    add("")

    add("### 3.4 已实现 `realized_pnl` 桥接（cohort 口径 vs 落账时点口径）与换手")
    add("")
    br_m = ml["main"]["realized_bridge_by_recorded_at"]
    add(f"- `realized_pnl` 属性【代码事实】：从 `paper_equity.json` 恢复（`{A['meta']['code_locations']['realized_restore']['ref']}`），跨重启持久累计，**不是会话内清零**。变动规则：OPEN 时 `self.realized_pnl += position.realized_pnl`（初值 = `-fee - slippage`，`{A['meta']['code_locations']['open_realized_add']['ref']}`），CLOSE/REDUCE 时 `self.realized_pnl += net`（`net = gross - 出场fee - 出场slip`，`{A['meta']['code_locations']['close_realized_add']['ref']}`）。")
    add(f"- 主账本窗口桥【日志实跑】：`replay_realized(W0=12-26 00:00 BJT, 严格<)` = `{br_m['replay_realized_at_W0_excl_strict']:.6f}`，`replay_realized(CUTOFF)` = `{br_m['replay_realized_at_CUTOFF']:.6f}` → **`Δrealized = {br_m['delta_realized_in_window_recorded_at']:.6f}`**（与 `paper_equity.json` 快照差 0.0）。而 cohort（按 entry_time）`net_full` 合计 = **`-62.7701`**。两者差 **{br_m['delta_realized_in_window_recorded_at'] - (-62.77005875151043):.4f} USDT** 的来源：")
    add("  1. **carry-in 出场腿**：窗口内落账的出场腿里有 5 条属于窗口前开仓的持仓（VVV、UNI、HYPE 3 条早段亏损腿 + QNT 追赶 2 条盈利腿），它们的 `net_pnl_full` 合计 `" + f"{s2['main_realized_vs_cohort_bridge_decomposition']['carry_in_exit_legs_net_pnl_full_sum']}" + "`、出场侧 `net_pnl` 合计 `" + f"{s2['main_realized_vs_cohort_bridge_decomposition']['carry_in_exit_legs_net_pnl_close_only_sum']}" + "`；")
    add("  2. **建仓成本扣减时点差**：cohort 净额是整笔交易扣全部建仓成本的最终净额，而 `realized` 在 OPEN 落账即扣全额建仓成本、CLOSE 只加出场侧 `net_pnl`（`net_pnl = net_pnl_full + entry_cost_share`）。恒等式 `Δrealized = Σ_窗口内出场腿(net_pnl_full) + Σ(entry_cost) - Σ_窗口内OPEN(fee+slip)` 计算 RHS=`" + f"{br_m['identity_rhs_net_full_plus_entry_cost_minus_open_cost']:.6f}" + "`，与 LHS 残差 **0.0**。所有 5 条 carry-in 腿如下：")
    add(mtable(["position_id", "reason", "net_pnl_full", "net_pnl(close-only)", "entry_cost", "recorded_at BJT", "kline BJT"],
               [[r["position_id"], r["reason"], r4v2(r["net_pnl_full"]), r4v2(r["net_pnl"]), r4v2(r["entry_cost"]), r["recorded_at_bjt"], r["kline_ts_bjt"]] for r in s2["main_realized_vs_cohort_bridge_decomposition"]["carry_in_exit_legs_closed_in_window_but_opened_before_W0"]]))
    _brd = s2["main_realized_vs_cohort_bridge_decomposition"]
    add(
        f"- **白话桥接总结（M-4）**：只看 `realized_pnl` 增量（`{_brd['main_delta_realized_by_recorded_at']:.4f}`）比本窗新开仓 cohort 真实净额（`-62.7701`）**少亏 {abs(_brd['delta_realized_minus_cohort_net_4dp_diff']):.4f} USDT**（未舍入出场侧净额合计 `{_brd['carry_in_close_only_net_pnl_exact_sum']:.10f}`）。"
        f"这 **{_brd['carry_in_exit_legs_net_pnl_close_only_sum']:.2f} USDT** 恰好等于上述 **5 条窗口前旧仓出场腿的出场侧 `net_pnl` 之和**：QNT 两腿 close-only **{_brd['carry_in_qnt_close_only_4dp']:+.4f}** 抵消 VVV/UNI/HYPE 3 条旧仓出场腿 **{_brd['carry_in_other3_close_only_4dp']:.4f}**。"
        "它代表**旧仓在本窗的平仓落账贡献**，并非本窗新开仓盈利（旧仓建仓成本早在窗口前 OPEN 时已从 `realized_pnl` 扣除）。"
    )
    add("")
    tv = s2["turnover_and_daily"]
    add(f"- 换手与日均【日志实跑】：窗口跨度 {tv['window_days_span']} 天，主账本新开仓初始名义合计 {tv['w_all_initial_notional_sum']} USDT，日均名义开仓额 **{tv['avg_initial_notional_opened_per_day_usdt']} USDT/天**（约 10000 基准权益的 **{tv['avg_notional_turnover_x_initial_equity_per_day']} 倍/天** 单边换手），日均新开仓笔数 **{tv['avg_closed_trades_per_day']}** 笔/天，单笔往返成本中位约 1.7 USDT（名义中位见明细，1x 小名义仓与 3–5x 大名义仓差异大）。")
    add(mtable(["BJT 日期（按开仓 entry_time）", "开仓笔数", "当日开仓 cohort 最终净额", "开仓名义合计", "单边名义/万U换手", "对应双边成本"],
               [[r["date_bjt"], r["open_cohort_n"], r["closed_net_of_entry_day_cohort"], r["initial_notional_opened_sum"], r["one_way_turnover_over_10000_equity"], r["round_trip_cost_of_open_day_cohort"]] for r in tv["daily_breakdown_by_entry_bjt_date"]]))
    add("")

    # ---- 4 盈利单归因 ----
    s3 = A["section3_winners"]
    add("## 4. 盈利单归因（分析 3，全明细 + 维度拆解 + 集中度 + 是否被提前砍断）")
    add("")
    add("### 4.1 盈利单全明细（W_all 共 8 笔赢家，按净额降序；PnL 单位 USDT）")
    add("")
    wh = ["position_id", "方向/杠杆", "通道/象限", "exit_mode", "score/桶", "R倍数", "毛/成本/净", "原始原因", "修正后原因", "分批腿原因序列", "异常标"]
    wr = []
    for r in s3["winners_full_detail"]:
        wr.append([
            r["position_id"], f"{r['side']}/{r['leverage']}x", f"{r['channel']}/{r['quadrant']}", r["exit_mode"],
            f"{r['score']:.2f}/{r['score_bucket']}", r["r_multiple"], f"{r['gross']}/{r['cost']}/{r['net_pnl_full']}",
            r["reason_raw"], r["corrected_reason"], "→".join(str(x) for x in (r["leg_reasons"] or [])), ",".join(r["anomaly_flags"]) or "-",
        ])
    add(mtable(wh, wr))
    add("")
    add(f"赢家合计毛净：净额 **+{cs['winners_total_net_sum']:.4f} USDT**（对比 15 笔非盈利合计 {s4_losers_sum_str(A)} USDT）。")
    add("")

    add("### 4.2 赢家维度拆解")
    add("")
    for cut_name, title in (("by_corrected_reason", "按修正后出场原因"), ("by_channel", "按通道"), ("by_score_bucket", "按分数桶"), ("by_exit_mode", "按 exit_mode"), ("by_leverage", "按杠杆"), ("by_side", "按方向")):
        add(f"**{title}**：")
        add(mtable(phead, [agg_row_cells(k, v) for k, v in s3["breakdowns"][cut_name].items()]))
        add("")

    add("### 4.3 赢家内部盈亏分布集中度与盈亏比-胜率平衡")
    add("")
    add(f"- 8 个赢家合计净盈利 **+{cs['winners_total_net_sum']} USDT**；**Top1**（`{cs['top1_winner_row']['position_id']}`，`{cs['top1_winner_row']['reason_raw']}`，净 `{cs['top1_winner_row']['net_pnl_full']}`）占全部赢家净盈利 **{cs['top1_share_of_winner_net_pct']}%**；**Top3**（`{', '.join(r['symbol']+' '+str(r['net_pnl_full']) for r in cs['top3_winners_rows'])}`）合计 **{cs['top3_net_sum']} USDT**，占赢家净盈利 **{cs['top3_share_of_winner_net_pct']}%**。")
    add(f"- **赢家内部分布与平衡胜率缺口（I-1 实算）**：8 笔赢家净额均值 **{cs['winners_mean_net_exact']:.4f}** USDT、中位数仅 **{cs['winners_median_net_exact']:.4f}** USDT，赢家净额 Gini 系数 **{cs['winners_gini_of_positive_net']:.6f}**（约 {cs['winners_gini_of_positive_net']:.3f}）——中位赢家盈利不到均值一半，分布明显右偏。W_all 平均赢 **{cs['avg_win_W_all_exact']:.4f}** / 平均亏 **{cs['avg_loss_W_all_exact']:.4f}** → payoff=**{cs['payoff_ratio_W_all_exact']:.4f}**，当前盈亏比对应的平衡胜率 `1/(1+payoff)` = **{cs['breakeven_win_rate_pct']:.2f}%**，高于实测胜率 **{wa['win_rate']*100:.2f}%** 达 **{cs['breakeven_minus_actual_win_rate_pp']:.2f} 个百分点**；`V2_OOS_INTERIM` 胜率 {cs['v2_interim_win_rate_pct']:.2f}%（`INTERIM_MONITOR_NON_CONFIRMATORY`）也低于该平衡胜率 {cs['v2_interim_breakeven_diff_pp']:.2f} 个百分点。要在当前 {wa['win_rate']*100:.2f}% 胜率下盈亏平衡，需 payoff ≥ **{cs['required_payoff_at_actual_win_rate']:.4f}**，即平均赢约 **{cs['required_avg_win_usdt_at_actual_win_rate']:.2f} USDT**（较当前 {cs['avg_win_W_all_exact']:.2f} USDT 高 **{cs['required_avg_win_increase_pct']:.2f}%**）。")
    add(f"- **静态剔除只是算术恒等式，不作脆弱性证据**：静态去 Top1 / 去 Top3 后组合净为 `{cs['portfolio_net_without_top1_winner']}` / `{cs['portfolio_net_without_top3_winners']}`（组合原净 `{cs['portfolio_net_W_all']}`），这是拿掉正贡献金额的直接算术结果（未考虑资金释放再投），本身不能证明组合脆弱或反事实砍右尾有害。**右尾截断风险须看配对反事实**：H4 `early_be_1r` 主口径 `top5_right_tail_retention = {cs['top5_right_tail_retention_H4_primary']}`（<1），且两笔原本盈利的 POST_TP_BE 赢家（UNI +6.3925→-1.5782、ENA +5.0669→-1.2751）被提前保本改成亏损（配对差合计 -14.3128 USDT，见 §4.4 与 §7.1）。")
    add(f"- 集中度口径注（A-JSON `section3_winners.concentration.interpretation`）：{cs['interpretation']}")
    add("")

    add("### 4.4 赢家是否被提前砍断：early BE 真相 + 出场后 4h/8h/24h 路径")
    add("")
    add("- **主账本没有 early BE 砍断发生**：`paper_exit_config` 主账本 `early_breakeven_enabled=False`，赢家 `stop_history` 中 `early_breakeven_trigger` 次数 = **0**（C-JSON `cross_checks.early_be_triggered_among_winners_n=0`）。3 笔原始标签为 `BREAKEVEN_STOP_HIT` 的赢家（见明细 `leg_reasons` 含前置 TP 腿）全部是 **`POST_TP_BE_STOP`（止盈后剩余份额保本锁利）**，不是 1R 前提前保本。【代码事实+日志实跑】")
    add("- 出场后路径定义与覆盖【离线价格复算】：bars 取 `exit_kline_ts < ts <= exit_kline_ts + h*3600`，以 `exit_fill_price` 为锚点换算 R（1R = `entry_price*stop_pct`），正 MFE/drift 表示出场后价格继续沿原持仓盈利方向走（若真被砍早，出场后 drift 应持续显著为正）。仅纳入完整覆盖样本：")
    add(mtable(["范围/分组", "h", "总样本 n", "完整覆盖 n", "截断排除 n", "MFE R 均值/中位", "MAE R 均值/中位", "drift R 均值/中位", "drift>0 占比"],
               [[grp, h] + [v["n_total"], v["n_full_coverage"], v["n_excluded_not_full_coverage"], f"{v['mfe_r_mean_full']}/{v['mfe_r_median_full']}", f"{v['mae_r_mean_full']}/{v['mae_r_median_full']}", f"{v['drift_r_mean_full']}/{v['drift_r_median_full']}", v["share_drift_pos_full"]]
                for grp, sub in (("全部赢家", s3["early_cut_and_post_exit"]["summary_from_C"]), ("POST_TP_BE 赢家", s3["early_cut_and_post_exit"]["post_tp_be_winners_from_C"]), ("TP 出场赢家", s3["early_cut_and_post_exit"]["tp_winners_from_C"]), ("MAX_HOLD/超时赢家", s3["early_cut_and_post_exit"]["non_tp_winners_from_C"]))
                for h, v in sub.items() if isinstance(v, dict) and "n_total" in v and sub]))
    add("")
    add("逐赢家出场后路径明细（drift_r / MFE_r，截断组另参考 C-JSON `winner_post_exit_w_all`）：")
    pe_rows = []
    for r in s3["early_cut_and_post_exit"]["per_winner_post_exit_rows"]:
        def pe_s(d):
            if not isinstance(d, dict):
                return "-"
            return f"drift={d.get('drift_r')} (MFE={d.get('mfe_r')}, cov_bars={d.get('n_bars_observed', d.get('n_bars')) if 'n_bars' in d else (d.get('n_bars_observed', '-'))})" if isinstance(d, dict) else "-"
        # 直接用 flat 或 dict 中的常见键
        def pe_short(d):
            if not isinstance(d, dict):
                return str(d)
            if not d.get("full_coverage"):
                return f"截断(bars={d.get('bars_obs')})"
            return f"drift={d.get('drift_r')}, mfe={d.get('mfe_r')}"
        pe_rows.append([r["position_id"], r["reason_raw"], r["net_pnl_full"], pe_short(r["post_exit_4h"]), pe_short(r["post_exit_8h"]), pe_short(r["post_exit_24h"])])
    add(mtable(["position_id", "出场原因", "净额", "出场后4h", "出场后8h", "出场后24h"], pe_rows))
    add("")
    add(f"- 事后路径结论（含 M-1 t 区间与确定性来源区分）：{s3['early_cut_and_post_exit']['coverage_note']}")
    add(f"- H4 `early_be_1r` 固定入场配对验证（C-JSON `counterfactual_scenarios_W_all.H4_early_be_1r__paper_stop_exact_legacy_order`）：若对 W_all 全部 23 笔统一开启 1R 提前保本，主口径 mean_diff=**{s3['H4_early_be_counterfactual_pointer']['primary_mean_diff']} USDT/笔**，95% CI=**{s3['H4_early_be_counterfactual_pointer']['primary_ci95']}**（跨 0），left_tail_5pct_diff={s3['H4_early_be_counterfactual_pointer']['primary_left_tail_5pct_diff']}，top5_right_tail_retention={s3['H4_early_be_counterfactual_pointer']['primary_top5_right_tail_retention']}。**结论：主账本在线 winner 没有被 early BE 砍断（因开关关闭且 0 触发）；而模拟开启 early BE 会改变出场分布、把部分原盈利右尾单改亏（见 §7.1 逐对明细）**。")
    add(f"- H4 口径闭合与预注册人群说明（M-2）：{s3['H4_early_be_counterfactual_pointer']['population_and_closure_note']}")
    add("")

    # ---- 5 亏损单归因 ----
    s4 = A["section4_losses"]
    add("## 5. 亏损单归因（分析 4）")
    add("")
    add("### 5.1 真初始止损 vs 保本误标：代码级原因复算")
    add("")
    cls = s4["exit_label_correction"]
    add(f"- 原始 reason 分布：`{cls['raw_reason_counts']}` → 修正后 `corrected_reason` 分布：`{cls['corrected_reason_counts']}`。")
    add(f"- 代码规则【代码事实】：`is_true_initial_stop_close` 在 `{A['meta']['code_locations']['is_true_initial_stop_def']['ref']}`（优先级：`stop_class_v2` > `stop_provenance` > 历史 v1 `reason=='INITIAL_STOP_HIT'` 回退 `{A['meta']['code_locations']['is_true_v1_fallback']['ref']}`）；持仓侧生成 reason 在 `{A['meta']['code_locations']['provenance_reason_rule']['ref']}`（`provenance=='INITIAL'` 才记 `INITIAL_STOP_HIT`，否则 `BREAKEVEN_STOP_HIT`）。")
    add(f"- **W_all 误标仅 1 笔，且发生在重启前**：`{cls['mislabelled_be_as_initial_rows'][0]['position_id']}`（`{cls['mislabelled_be_as_initial_rows'][0]['symbol']}`，entry `{cls['mislabelled_be_as_initial_rows'][0]['entry_time_bjt']} BJT`，`exit_mode` 为重启前通道 `trend_capture`），净额 {cls['mislabelled_be_as_initial_rows'][0]['net_pnl_full']}，`final_stop_move_pct={cls['mislabelled_be_as_initial_rows'][0]['final_stop_move_pct']}`（最终止损已移到入场价盈利侧 +0.1%），毛 `{cls['mislabelled_exact_economics']['gross_4dp']}`（精确 `{cls['mislabelled_exact_economics']['gross_7dp']}`）、双边成本 `{cls['mislabelled_exact_economics']['cost_4dp']}`（精确 `{cls['mislabelled_exact_economics']['cost_7dp']}`）→ 净 `{cls['mislabelled_exact_economics']['net_4dp']}`（精确 `{cls['mislabelled_exact_economics']['net_7dp']}`）（`GROSS_POSITIVE_NET_NONPOSITIVE`；注 4 位小数显示毛-成本与净有 ±0.0001 舍入差，精确值相减严格闭合）。因该行无 `stop_provenance` 字段，归因用几何回退 `final_stop_move_pct>0` 判为保本误标，并打 `PRE_RESTART_OR_V1_ROW_NO_STOP_PROVENANCE` 标。**W_new（重启后）21 笔误标数为 0**，证明 R-04 在实跑已生效；上期为 4 笔误标。")
    add("")

    add("### 5.2 两台亏损发动机检验（与上期、12-12 对比）")
    add("")
    es = s4["loss_engines_summary"]
    eng_rows = [
        ["发动机 A：真初始止损（TRUE_INITIAL_STOP）", es["engine_A_true_initial_stop"]["n"], es["engine_A_true_initial_stop"]["net"], es["engine_A_true_initial_stop"]["gross"], es["engine_A_true_initial_stop"]["cost"], es["engine_A_true_initial_stop"]["mean_net"], "含重启前 12:15/12:30 NEAR/TAO 两笔大亏与重启后 7 笔 3–5x 止损"],
        ["发动机 B：成本保本超时（COST_BREAKEVEN_TIMEOUT）", es["engine_B_cost_breakeven_timeout"]["n"], es["engine_B_cost_breakeven_timeout"]["net"], es["engine_B_cost_breakeven_timeout"]["gross"], es["engine_B_cost_breakeven_timeout"]["cost"], es["engine_B_cost_breakeven_timeout"]["mean_net"], "上期 10 笔 -46.3450；12-12 基线 10 笔 -51.62 → 本期大幅弱化"],
        ["1x Q4 防御小亏（Q4_DEFENSIVE_EXIT）", es["q4_defensive_small_loss"]["n"], es["q4_defensive_small_loss"]["net"], es["q4_defensive_small_loss"]["gross"], es["q4_defensive_small_loss"]["cost"], es["q4_defensive_small_loss"]["mean_net"], "全部为 1x q1_trend_launch 小额名义仓"],
        ["重启前保本误标 INITIAL_STOP（实为 pre-TP BE）", es["pre_restart_be_mislabelled_as_initial"]["n"], es["pre_restart_be_mislabelled_as_initial"]["net"], es["pre_restart_be_mislabelled_as_initial"]["gross"], es["pre_restart_be_mislabelled_as_initial"]["cost"], es["pre_restart_be_mislabelled_as_initial"]["mean_net"], "BNB 1 笔 -0.0599"],
    ]
    add(mtable(["亏损分组", "笔数", "净额合计", "毛额合计", "成本合计", "单笔均值", "与上期对比"], eng_rows))
    add("")
    add(f"- 结论：{s4['prev_vs_current_engines_comparison']['conclusion']}" + f" 本期真初始止损 9 笔净额合计 {es['engine_A_true_initial_stop']['net']}（对比上期 `INITIAL_STOP_HIT` 原始标签 n=9 净 -91.7423——注意上期 9 笔里含 1 笔毛正净正/保本混杂与口径差异，上期还有 4 笔误标散在各项；更干净的可比口径是 **12-12 基线真止损样本 16 笔 -113.64** 与上期超时 -46.35 → 本期超时 -6.75）。")
    add("")

    add("### 5.3 亏损单全明细（W_all 15 笔 net<=0，按净额升序）")
    add("")
    lh = ["position_id", "方向/杠杆", "通道/exit_mode", "score/桶", "R倍数", "毛/成本/净", "原始原因", "修正后原因", "provenance/stop_class_v2", "异常标"]
    lr = []
    for r in s4["losers_full_detail"]:
        lr.append([
            r["position_id"], f"{r['side']}/{r['leverage']}x", f"{r['channel']}/{r['exit_mode']}",
            f"{r['score']:.2f}/{r['score_bucket']}", r["r_multiple"], f"{r['gross']}/{r['cost']}/{r['net_pnl_full']}",
            r["reason_raw"], r["corrected_reason"], f"{r['stop_provenance_effective']}/{r['stop_class_v2'] or '-'}", ",".join(r["anomaly_flags"]) or "-",
        ])
    add(mtable(lh, lr))
    add("")

    add("### 5.4 全窗口与亏损端多维拆解（标的、池进出、方向、通道×杠杆、时段、星期、分数桶）")
    add("")
    add(f"> **降权注（M-5，必读）**：{s4['multi_dim_slice_caveat_note']}")
    add("")
    for key, label in (
        ("by_symbol", "按标的（W_all 全部 23 笔）"), ("by_side", "按方向（W_all）"), ("by_channel_leverage", "按通道×杠杆×exit_mode（W_all）"),
        ("by_pool_version_at_entry", "按池版本（重启前 20 池 vs 重启后 17 池，按 entry_time）"), ("by_in_pool_at_entry", "是否在当时池内（W_all）"),
        ("by_session_asia_eu_us", "按非重叠交易时段（W_all：美盘 BJT00–08 / 亚盘 BJT08–16 / 欧盘 BJT16–24，UTC 8h 近似块）"),
        ("by_session_bjt_6h", "按 BJT 6 小时段（W_all）"), ("by_weekday_bjt", "按星期（W_all BJT）"),
        ("by_score_bucket", "按分数桶（W_all）"), ("by_hold_bucket", "按持仓时长桶（W_all）"), ("by_corrected_reason", "按修正后原因（W_all）"),
    ):
        add(f"**{label}**：")
        add(mtable(phead, [agg_row_cells(k, v) for k, v in s4["cuts_W_all"].get(key, {}).items()]) if key in s4["cuts_W_all"] else "见 A-JSON")
        add("")
    add("**仅亏损单（net<=0）的通道/池/分数/时段交叉补充**：")
    for key in ("by_channel", "by_channel_leverage", "by_pool_version_at_entry", "by_score_bucket", "by_session_asia_eu_us", "by_weekday_bjt"):
        add(f"亏损端 `{key}`：")
        add(mtable(phead, [agg_row_cells(k, v) for k, v in s4["losers_breakdowns"][key].items()]))
        add("")

    add("### 5.5 连亏、共振簇与 N 笔 ≠ N 独立信息")
    add("")
    cc = s4["consecutive_and_clusters"]
    add(f"- 最大连续非盈利（亏损）序列：**{cc['max_consecutive_nonwin_streak_by_exit_kline_order']} 笔**，出现在窗口最开头：`{[(x['symbol'], x['net_pnl_full']) for x in cc['max_streak_positions']]}`，合计净额 **{cc['max_streak_total_net_usdt']} USDT**。此后最长连亏明显缩短。")
    add(f"- 同时段密集共振：按出场落账墙钟 2h 滑窗内 >=3 笔亏损的簇数 = **{cc['losses_ge_3_within_2h_exit_wall_clusters_count']}**（亏损落账时点彼此错开）；但按开仓 `symbol|utc_day` 聚类，23 笔只形成 **{cc['symbol_utc_day_n_blocks']} 个簇**（块大小分布 `{cc['symbol_utc_day_block_size_distribution']}`：15 个单笔试簇、4 个双笔簇），Kish **n_eff={cc['symbol_utc_day_n_eff_kish']}**。同日同标的或相近时段同向（尤其 SHORT）持仓共享 BTC/大盘 beta 与同一趋势结构，`symbol|utc_day` 块自举/簇置换正是为此设计。日级别亏损分布见下表：")
    add(mtable(["UTC 开仓日", "亏损笔数", "亏损净额合计", "平均亏损"],
               [[k, v["n"], v["net"], v["mean_net"]] for k, v in cc["loss_by_exit_utc_day"].items()]))
    add("")

    # ---- 6 score 信息量 ----
    s5 = A["section5_score_information"]
    add("## 6. Score 信息量（分析 5）")
    add("")
    add(f"- 方法：{s5['method']}")
    add(f"- **方法注（簇置换实现敏感性，A-JSON `section5_score_information.method_note`）**：{s5['method_note']}")
    sr_rows = []
    for wname in ("W_all", "W_new", "PRE_V2_OVERLAP", "V2_OOS_INTERIM", "W_full_prev"):
        for metric_k in ("score_vs_net_full", "score_vs_realized_r", "hold_mfe_vs_realized_r"):
            m = s5["by_window"][wname][metric_k]
            if "rho" not in m or m.get("rho") is None:
                sr_rows.append([wname, metric_k, m.get("n"), "n<3 无定义", "-", "-", "-", "-", "样本不足"])
            else:
                sr_rows.append([
                    wname + ("（INTERIM）" if wname == "V2_OOS_INTERIM" else ""), metric_k, m["n"],
                    f"{m['rho']:.4f}（{m['direction_point_estimate']}）", f"t_p={m['p_t_approx']:.4f} / 逐笔p={m['p_perm_row_level'] if m.get('p_perm_row_level') is not None else 'NA(极小样本)'} / 簇p={m['p_cluster_perm'] if m.get('p_cluster_perm') is not None else 'NA(极小样本)'}",
                    str(m["rho_cluster_bootstrap_ci95"]), f"块{m['n_blocks']}/n_eff={m['n_eff_kish']} / rho_MDE≈{m['min_detectable_abs_rho_fisher_z_80pct_power']}",
                    m["mean_mde_str"] if "mean_mde_str" in m else m["mde_mean_at_80pct_power_alpha05"],
                    "否（未拒绝零信息）" if not m["can_reject_zero_information_null"] else "是（描述性）",
                ])
    add(mtable(["窗口", "指标对", "n", "rho（点估计方向）", "p 值（t/逐笔/簇置换）", "簇自举 95% CI", "块/n_eff/rho MDE", "均值 MDE(80% 功效)", "能否拒绝零信息"], sr_rows))
    add("")
    add(f"- 结论：{s5['comparison_with_prev_and_1212']['statement']} 另外 `hold_mfe_vs_realized_r` 呈强正相关（持有期最大浮盈 R 与最终 R 同向，属于会计/路径恒等式关系而非独立预测因子，不能当作信号分有效）。")
    add(f"- `V2_OOS_INTERIM` 上的 score 统计同样是 **`INTERIM_MONITOR_NON_CONFIRMATORY`** 描述性监控，不构成确认性 H 族结论。上期 `W_full` score vs net rho=`{s5['comparison_with_prev_and_1212']['prev_W_full_score_vs_net_full']['rho']}`（簇 p={s5['comparison_with_prev_and_1212']['prev_W_full_score_vs_net_full']['p_cluster_perm']}），12-12 基线 rho=`-0.031`（p=0.842）。")
    add("")

    # ---- 7 反事实与机制审计 ----
    s6 = A["section6_counterfactual_and_mechanism_audit"]
    add("## 7. 反事实与机制审计（分析 6：固定入场偏差声明 + 止损档 + early BE + 冷却 + AB + 分母）")
    add("")
    add("> 全局声明：本节所有离线出场配对都是**描述性/探索性反事实**，非确认性 H 族检验，不计算 Holm p_adj，不据此宣布 GO/PASS/FALSIFIED 或直接改参。`V2_OOS_INTERIM` 子集结果额外标 `INTERIM_MONITOR_NON_CONFIRMATORY`。")
    add("")
    add("### 7.1 固定入场配对结果汇总（引擎 `exit_sim.simulate_exit` + `ab_pairing.pair_positions`）")
    add("")
    def _fmt_share_pct(v):
        return "-" if v is None else f"{v * 100:.2f}%"

    sc_rows = []
    for k, v in cj["counterfactual_scenarios_W_all"].items():
        sc_rows.append([
            k, f"{v['control_arm']} → {v['candidate_arm']}", v["n_pairs"], f"{v['n_excluded_not_exact_admin32']}",
            v["baseline_sum"], v["candidate_sum"], v["sum_diff"], v["mean_diff"], str(v["ci95_diff"]), v["n_clusters"], v["mde"],
            v["left_tail_5pct_diff"], v["top5_right_tail_retention"],
            _fmt_share_pct(v['concentration']['top1_share_of_sum_positive_diffs']),
        ])
    add(mtable(["场景 key（C-JSON counterfactual_scenarios_W_all.*）", "控制→候选", "对数 n", "剔非精确32根", "控制 sum", "候选 sum", "sum_diff", "mean_diff", "95% CI", "簇数", "MDE", "左尾5%差", "Top5右尾保留", "Top1占正差和比例"], sc_rows))
    add("")
    add(f"- **H4 闭合口径与预注册人群（M-2）**：{s3['H4_early_be_counterfactual_pointer']['population_and_closure_note']}（`V2_OOS_INTERIM` 结果见 §7.2，标签 `INTERIM_MONITOR_NON_CONFIRMATORY`）。")
    add(f"- **集中度与上期 70.8% 教训对照**：{s6['concentration_lesson_comparison']['lesson_verdict']}")
    h4p = cj["counterfactual_scenarios_W_all"]["H4_early_be_1r__paper_stop_exact_legacy_order"]
    add("- 主口径 H4 全部非零 delta 逐对明细：")
    add(mtable(["position_id", "symbol", "base_net(legacy 模拟)", "cand_net(early_be_1r 模拟)", "diff", "base 出场", "cand 出场/保本来源", "cand early_be 次数"],
               [[p["position_id"], p["symbol"], p["base_net"], p["cand_net"], p["diff"], p["base_exit_reason_sim"], p["cand_exit_reason_sim"] + "/" + str(p.get("cand_stop_prov_sim")), p["cand_early_be_triggers"]] for p in h4p["pairs_detail"] if abs(p["diff"]) > 1e-9]))
    add("")
    add(f"- 止损紧/宽档：{s6['stop_width_scenarios_note']} 工程注记：初版脚本在止损倍率场景把两臂同传 `profile='legacy'` 导致内部 dict key 碰撞（diff 恒 0），本报告已在写盘前修正为唯一内部 arm key 并重跑两次哈希一致（最终 C-JSON sha256 见文首表）。")
    add(f"- 模拟器校准与偏差声明：模拟器 legacy 自然生命周期闭合与账本真实净额的 `median_abs_diff={cj['simulator_vs_book_calibration']['median_abs_diff_usdt_all']}`（剔除 Q4 防御后 mean abs diff={cj['simulator_vs_book_calibration']['mean_abs_diff_usdt_excl_q4_defensive']} USDT，最大差来自未建模的 Q4 防御或保本误标路径）。{s6['fixed_entry_bias_and_simulator_disclosure']}")
    add(f"- 随机时点同持有期安慰剂（C-JSON `early_be_placebo`）：主 fill 随机安慰剂 mean_diff={cj['early_be_placebo']['paper_stop_exact_legacy_order']['placebo_mean_diff']}（有效抽样 {cj['early_be_placebo']['paper_stop_exact_legacy_order']['n_placebo_valid']}/{cj['early_be_placebo']['paper_stop_exact_legacy_order']['n_placebo_drawn']}），`mfe_mirage_descriptive_flag={cj['early_be_placebo']['paper_stop_exact_legacy_order']['mfe_mirage_descriptive_flag']}`；第二 fill 安慰剂 mean={cj['early_be_placebo']['tp_first_and_open_gap_stress']['placebo_mean_diff']}。注意该安慰剂只抽一轮 `n=23` 小样本，分辨率有限，仅作描述参考。")
    add("")
    add("### 7.2 V2_OOS_INTERIM 子集 early_be 描述性读数（`INTERIM_MONITOR_NON_CONFIRMATORY`）")
    add("")
    iv_sc = cj["counterfactual_scenarios_V2_OOS_INTERIM"]
    add(mtable(["场景", "interpretation_tag", "对数", "mean_diff", "CI", "sum_diff", "正/负/零差对数"],
               [[k, v["interpretation_tag"], v["n_pairs"], v["mean_diff"], str(v["ci95_diff"]), v["sum_diff"], f"{v['diff_pos_n']}/{v['diff_neg_n']}/{v['diff_zero_n']}"] for k, v in iv_sc.items()]))
    add("")

    add("### 7.3 冷却与熔断零漏放 / 口子 / 污染审计")
    add("")
    cda = s6["cooldown_and_circuit_causal_audit"]
    add(f"- 源码规则与配置【配置声明+代码事实】：`post_initial_stop_cooldown`（4h 单次真初始止损，`{A['meta']['code_locations']['cooldown_post_def']['ref']}`）、`rolling_symbol_cooldown`（48h 窗口 >=2 次真初始止损冷却 24h，`{A['meta']['code_locations']['cooldown_roll_def']['ref']}`）、`portfolio_stop_circuit`（最近 2 笔 `PAPER_CLOSE` 全为真初始止损熔断 2h，`{A['meta']['code_locations']['circuit_port_def']['ref']}`）、`portfolio_daily_loss_circuit`（UTC 日 `position_realized_pnl` 合计 <= -30 USDT，`{A['meta']['code_locations']['circuit_daily_def']['ref']}`）。四者统一用 `is_true_initial_stop_close`，且 `apply_dry_run_decision_controls`（`{A['meta']['code_locations']['decision_controls_fn']['ref']}`）仅对 pre-control `action∈{{PROBE,DIRECT}}` 生效、把动作降级为 `WATCH`。")
    add(f"- 因果回放审计方法【代码事实+日志实跑】：对 W_all 内每条决策（唯一 `(symbol, processing timestamp)` 共 {A['section6_counterfactual_and_mechanism_audit']['gates_and_near_miss_audit']['denominator_definitions']['W_all_decisions_by_processing_timestamp_unique']} 条），只用 `recorded_at <= decision.timestamp` 已落盘的 `PAPER_CLOSE` 行与代码完全相同的窗口条件（`row.timestamp` 介于区间）重算 4 个谓词，再与实际 `reasons` 标签和最终 `action` 对照：")
    add(mtable(["机制", "实跑出现标签次数", "标签真阳性 TP", "标签假阳性 FP", "漏放进最终 PROBE/DIRECT 次数"],
               [
                   ["4h 单次真初始止损冷却", cda["tag_total"].get("post", 0), cda["tag_tp"].get("post", 0), cda["tag_fp"].get("post", 0), len(cda["f_post_leaks_into_probe_direct"])],
                   ["48h>=2 滚动 24h 冷却", cda["tag_total"].get("roll", 0), cda["tag_tp"].get("roll", 0), cda["tag_fp"].get("roll", 0), len(cda["f_roll_leaks_into_probe_direct"])],
                   ["2h 连续 2 真止损组合熔断", cda["tag_total"].get("port", 0), cda["tag_tp"].get("port", 0), cda["tag_fp"].get("port", 0), len(cda["f_port_leaks_into_probe_direct"])],
                   ["UTC 日亏损熔断（-30 USDT）", cda["tag_total"].get("daily", 0), cda["tag_tp"].get("daily", 0), cda["tag_fp"].get("daily", 0), len(cda["f_daily_leaks_into_probe_direct"])],
               ]))
    add("")
    add(f"- 标签触发详情（post/roll 标签在决策上实际打标共 {len(cda['triggering_stop_rows_for_post_and_roll_tags'])} 条，动作均被降级或维持为非开仓）：")
    add(mtable(["候选标的", "决策 K 线 BJT", "处理墙钟 BJT", "触发标签", "控制后动作", "因果复算命中"],
               [[r["decision_symbol"], r["decision_kline_bjt"], r["decision_wall_bjt"], r["tag"], r["decision_action_after_control"], r["predicted_flag"]] for r in cda["triggering_stop_rows_for_post_and_roll_tags"]]))
    add(f"- **漏放=0（严格限于最终仍为 PROBE/DIRECT 的 26 条）、假阳性=0、无污染开仓**（BNB v1 回退项检查：`is_true_initial_stop_close(BNB行)={cda['R04_BNB_v1_fallback_check']['is_true_initial_stop_close_on_BNB_v1_row']}`，{cda['R04_BNB_v1_fallback_check']['reason']}）。26 条最终 `PROBE/DIRECT` 信号中 3 条因 `SYMBOL_POSITION_ALREADY_OPEN` 未实际开仓，对应主账本 **23 笔** `PAPER_OPEN`（按 entry_time 落窗精确一致）。注意：因为冷却只拦截 pre-control 为 `PROBE/DIRECT` 的候选，许多处于冷却期但 score/gate 本就已 `NO_TRADE/WATCH` 的周期不会打冷却标签（不能拿冷却标签计数当'冷却触发市场信号次数'）。")
    add("- **冷却/熔断重放谓词审计边界（M-7）【代码事实】**：")
    for _cdn in cda.get("replay_boundary_notes", []):
        add(f"  - {_cdn}")
    add(f"- R-10 收紧冷却：{s6['R10_tighten_cooldown_verdict']}")
    add("")

    add("### 7.4 AB `legacy` vs `trend_capture` 配对、整体对比与污染")
    add("")
    abm = s6["ab_mechanism_audit"]
    def _fg_cn(fg):
        return f"双赢{fg.get('both_win')}/双亏{fg.get('both_nonwin')}/A亏B赢{fg.get('A_nonwin_B_win')}/A赢B亏{fg.get('A_win_B_nonwin')}"
    def _fmt_top1_pos_share_cell(v):
        conc = v["concentration"]
        sh = conc["top1_share_of_positive_diffs_sum"]
        if sh is None:
            return "无正差"
        if abs(sh - 1.0) < 1e-9:
            return f"100%（{conc['positive_diffs_count']}/{conc['positive_diffs_count']} 笔）"
        return f"{sh * 100:.2f}%"

    add(mtable(["子集与窗口", "A(legacy) n / sum", "B(tc) n / sum", "配对数 / B 未配对", "配对 mean_diff(B-A)", "95% CI", "簇数 / MDE", "配对四格(双赢/双亏/A亏B赢/A赢B亏)", "Top1占正差和比例", "解释标签"],
               [[k, f"{v['A_start_n']} / {v['A_sum_net']}", f"{v['B_start_n']} / {v['B_sum_net']}", f"{v['n_paired']} / {len(v['unpaired_B_rows'])}", v["mean_diff_B_minus_A"], str(v["ci95_mean_diff"]), f"{v['n_clusters']} / {v['mde']}", _fg_cn(v["four_grid_paired"]), _fmt_top1_pos_share_cell(v), v["interpretation_tag"]] for k, v in abm["pairing_results"].items()]))
    add("")
    add("- **各子集正差集中度说明（M-6，按各子集实算分子/分母动态生成，与上表一致）**：")
    for _pk, _pv in abm["pairing_results"].items():
        if "INTERIM" not in _pk:
            add(f"  - `{_pk}`：{_pv['concentration']['note']}")
    _nm_nm = abm["pairing_results"]["W_all_NON_MIRROR__W_all"]["non_mirror_21_descriptive_profile"]
    add(f"- **非镜像 21 对描述性配对剖析（I-3：探索性旁证，不作确认性「显著差于」结论）**：{_nm_nm['descriptive_note']}")
    add("")
    add("未配对的 B（tc）臂持仓明细（在 A 臂 legacy 中找不到同键对齐信号）：")
    add(mtable(["所属子集", "position_id", "通道", "exit_mode", "B 净 net_full", "B 开仓时间 BJT"],
               [[k, r["position_id"], r["channel"], r["exit_mode"], r["net_pnl_full"], r["entry_time_bjt"]]
                for k, v in abm["pairing_results"].items() if "INTERIM" not in k for r in v["unpaired_B_rows"]]))
    add("（注：`W_all_ALL_incl_mirror__V2_OOS_INTERIM` 的未配对 B 臂同样为上述 TAOUSDT:1798417800:SHORT 与 ENAUSDT:1798508700:LONG 两笔，属 INTERIM 子集。）")
    pol = abm["pollution_and_asymmetry"]
    add(f"- 为什么 AB legacy 笔数远多于主账本：{pol['AB_ledgers_not_pure_main_mirror']} 主账本 vs AB legacy 非镜像 position 差集：`main 有而 AB legacy 无 = {pol['ab_legacy_non_mirror_vs_main_pids']['in_main_not_in_ab_legacy_nonmirror']}`，`AB legacy 有而 main 无 = {pol['ab_legacy_non_mirror_vs_main_pids']['in_ab_legacy_nonmirror_not_in_main']}`。原因补充：{pol['ab_legacy_non_mirror_vs_main_pids']['reason_for_missing_BNB']}")
    add(f"- 装置污染残留：① 重启前污染——{pol['legacy_arm_exit_mode_pollution_pre_restart']['position']}，机制 {pol['legacy_arm_exit_mode_pollution_pre_restart']['mechanism']} 重启后 legacy 臂 tc-mode 笔数 = **{pol['legacy_arm_exit_mode_pollution_pre_restart']['post_restart_legacy_arm_trend_capture_count']}**。② {pol['trend_capture_arm_confounders']} ③ {pol['pairing_stat_caveat']}")
    add("")

    add("### 7.5 `gate_rejections` / `near_misses` 分母、多空偏斜与原因 Top N（不把计数当独立事件）")
    add("")
    g6 = s6["gates_and_near_miss_audit"]
    d6 = g6["denominator_definitions"]
    add(f"- 分母口径【日志实跑】：`gate_rejections.jsonl` 行单位是'标的×15m 评估周期且 action 为 NO_TRADE/WATCH'（同日已核对 `dec NO_TRADE+WATCH 数 = gr 行数`）。W_all 内（按墙钟 timestamp）`gate_rejections.jsonl` 共 **{d6['W_all_gate_rejection_rows_by_wall_timestamp']}** 行，动作分布 `{d6['W_all_gate_rejection_action_counts']}`，与决策同键 `(symbol, timestamp)` 未匹配上数 {d6['gate_join_missing_decision_rows']}。同期 `decisions` 按处理时刻去重后动作分布 `{d6['W_all_decisions_by_processing_timestamp_action_counts']}`。")
    add(f"- 与 `summary.json` 会话计数区分：重启后本会话 `summary.decision_counts={d6['summary_decision_counts_pinned_session_since_restart']}`（会话累计、重启清零），`gate_rejections_by_layer` 求和 **{d6['summary_gate_rejections_by_layer_sum']}** > NO_TRADE+WATCH 数（9736），说明 layer dict 是多标签层原因累加而非互斥拒单笔数（精确层内累加点【未能确认】）；`summary.near_miss_count={d6['summary_near_miss_count_pinned']}` 也是会话累计，本报告以 `.jsonl` 事件文件按 CUTOFF 过滤值为准。")
    add(f"- 多空偏斜【日志实跑】：gate 行有效方向分布 `{g6['side_skew']['gate_rejections_effective_side_counts']}`（SHORT 略多于 LONG）；而 `near_misses.jsonl` W_all 共 **{d6['near_miss_n_actual']}** 行（按墙钟 timestamp 过滤 `< CUTOFF`），`intended_side` 分布 `{g6['side_skew']['near_misses_intended_side_counts']}`，**LONG 占 {g6['side_skew']['near_miss_long_share_pct']}%**——多头因 `long_threshold_offset=10.0` 受额外阈值惩罚，大量高分多头被卡在 `SIDE_THRESHOLD_OFFSET_LONG(_10.00)` 与 probe gap 原因上。near-miss score 范围 min/中位/max = {g6['near_miss_score_min_median_max']}。")
    add("- Gate `primary_reason_v2` Top 15（原始标签，未去参数化）：")
    add(mtable(["primary_reason_v2", "计数（非独立事件）"], [["None（空值/未填）" if k is None else k, n] for k, n in g6["gate_primary_reason_v2_top15"]]))
    add("")
    add("- `reason_tags` 去参数化（`_数字` 替换为 `_<NUM>`）Top 15：")
    add(mtable(["去参数化 tag", "命中行次"], g6["gate_reason_tags_deparameterized_top15"]))
    add("")
    add("- `near_misses` `primary_reason` Top 10：")
    add(mtable(["primary_reason", "计数"], g6["near_miss_primary_reason_top10"]))
    add("")

    # ---- 8 未平仓与生命周期 ----
    s7 = A["section7_open_positions_and_lifecycle"]
    add("## 8. 未平仓持仓与生命周期异常（分析 7：QNT 追踪与 RB-06 闭环）")
    add("")
    add(mtable(["账本", "截止 open_positions", "未实现盈亏", "按 position_id 回放未平仓数", "池外 external_symbols"],
               [[k, v["cutoff_snapshot_open_positions_pinned"], v["cutoff_snapshot_unrealized_pnl_pinned"], v["unclosed_positions_by_position_id_event_replay_n"], str(v["pool_external_symbols_at_cutoff_pinned"])] for k, v in s7["end_of_window_open_positions_all_ledgers"].items()]))
    add("")
    add(f"- 结论：{s7['end_of_window_conclusion']} 止损有效性：所有持仓均已闭合（无裸露未平仓仓位），出场行带 stop_price 与 v2 provenance（重启后）。")
    q7 = s7["QNT_lifecycle"]
    add("### 8.1 QNT 全生命周期追踪（脱管 → 离线影子 → 生产 R-05 追赶闭环）")
    add("")
    add(f"- 基础档案【日志实跑】：`{q7['position_id']}`，{q7['side']} **{q7['leverage']}x**，开仓时间 **`{q7['entry_time_bjt']} BJT`**（`{q7['entry_time_utc']} UTC`，epoch `{q7['entry_time_epoch']}`），入场价 `{q7['entry_price']}`，初始名义 `{q7['initial_notional']}` USDT，通道 `{q7['entry_channel']}`。因换池（QNT 不在当前 17 池内）一度掉出池脱管。{q7['why_not_in_W_all_cohort']}")
    add(mtable(["event", "reason", "price", "net_pnl_full", "net_pnl", "entry_cost 摊分", "K 线时间 BJT", "落账墙钟 BJT", "stop_provenance"],
               [[r["event"], r["reason"], r["price"], r4v2(r["net_pnl_full"]), r4v2(r["net_pnl"]), r4v2(r["entry_cost_share"]), r["timestamp_kline_bjt"], r["recorded_at_bjt"], r["stop_provenance"]] for r in q7["all_legs_detail"]]))
    add("")
    add(f"- QNT 全周期 `net_pnl_full` 合计 **{q7['whole_position_sum_net_pnl_full']:.6f} USDT**（含 12-11 TP1 腿与 12-26 追赶两腿）。窗口内追赶两腿：Σ`net_pnl_full` = **`{q7['window_catchup_sum_net_pnl_full']:.10f}`**，Σ出场侧 `net_pnl`（进入账本 `realized_pnl` 的增量）= **`{q7['window_catchup_sum_net_pnl_close_only']:.10f}`**。")
    add(f"- 与离线影子 `stages/qnt.json` 核对：`shadow leg_net_pnl_full_sum={q7['shadow_vs_production_exact_match']['shadow_leg_net_pnl_full_sum']}` vs 生产 `{q7['shadow_vs_production_exact_match']['production_leg_net_pnl_full_sum']}`，**diff={q7['shadow_vs_production_exact_match']['net_full_diff']:.2e}**；`ledger_realized_pnl_delta` diff=**{q7['shadow_vs_production_exact_match']['realized_delta_diff']:.2e}**。生产墙钟落账证据：`{q7['production_catchup_evidence']['first_post_restart_cycle_line']}`、`{q7['production_catchup_evidence']['pool_external_runtime_line']}`。运行时 `events=5` 分解：{q7['production_catchup_evidence']['runtime_events_5_decomposition']}。")
    add(f"- 会计桥接解释：建仓成本早在 12-11 OPEN 时已扣入账本 `realized_pnl`，所以本次追赶使 `realized_pnl` 增加的是出场侧 `net_pnl` 之和 **+25.2263**；而交易归因口径 `net_pnl_full` 再扣两腿摊分建仓成本后为 **+24.2399**。离线影子对比的'剔除旧冻结浮盈后的账面 equity 变化'为 `+18.5103`（`qnt.json` `book_equity_change_from_catchup_vs_stale_book`：旧快照浮盈字段 6.715915 已是扣估计平仓成本后的净值，毛利差/浮盈替换效应），该数值属于 `qnt.json` 冻结快照基线的离线口径，勿与 CUTOFF 最终 equity 直接混算。")
    add(f"- 性质标签：**`{q7['classification_label']}`**。{q7['alpha_and_attribution_treatment']}")
    add("")

    # ---- 9 数据质量与健康 ----
    s8 = A["section8_data_quality_and_health"]
    kq = s8["kline_grid_and_staleness"]
    add("## 9. 数据质量与健康（分析 8：stale/GAP/缺失、REST/WS、停机空窗、基线对比）")
    add("")
    add(f"- 全局 K 线时间网格【日志实跑】：W_all 内已完成处理的 15m bar 开盘网格应有 **{kq['global_union_expected_15m_grid_points']}** 个时间点，全局并集实到 **{kq['global_union_distinct_kline_ts_present']}** 个（缺失 **{kq['global_union_missing_grid_kline_ts_count']}**），全局相邻 kline_ts 间隔 >30min 的 GAP 数 **{len(kq['global_union_kline_gaps_over_30min'])}**；`decisions` 处理周期时间戳相邻间隔 >30min 的次数 **{s8['liveness_decision_gaps_and_downtime']['processing_decision_gaps_over_30min_count']}**。网格边界说明：{kq['expected_grid_definition_note']}")
    add(f"- **但单标的层面发现 8 条陈旧缓存 K 线决策（重要新发现）**【日志实跑】：{kq['stale_kline_summary']}")
    add(mtable(["symbol", "处理时刻 BJT", "kline 时间 BJT（陈旧值）", "滞后分钟数", "action", "score", "latency_ms", "日志 warmup 值"],
               [[r["symbol"], r["processing_timestamp_bjt"], r["kline_timestamp_bjt"], r["lag_minutes"], r["action"], r["score"], r.get("latency_ms"), ("None（lean 裁剪）" if r.get("warmup_is_none_in_log") else f"cache_fallback={r['warmup_cache_fallback']}, error={r['warmup_error']}")] for r in kq["stale_kline_rows_detail"]]))
    add("")
    _scm = kq["stale_cache_source_mechanism"]
    add("**陈旧缓存回退与健康不报警的源码机制（I-2，按真实源码与实测重写）**：")
    add(f"  1. **为什么 8 条里只有 1 条 `warmup` 非空（`warmup=None` 不是未回退证据）** {_scm['i_lean_writer_warmup_null_not_no_fallback']['evidence_level']}：{_scm['i_lean_writer_warmup_null_not_no_fallback']['explanation']}")
    add(f"  2. **静态缓存回退机制与旁证（异常类名分级标注）** {_scm['ii_static_warmup_cache_fallback_mechanism']['evidence_level']}：{_scm['ii_static_warmup_cache_fallback_mechanism']['explanation']}")
    add(f"  3. **`data_health` 为何快照不报警（每轮重置 + 无跨轮持久化）** {_scm['iii_data_health_per_cycle_reset_and_overwrite']['evidence_level']}：{_scm['iii_data_health_per_cycle_reset_and_overwrite']['explanation']}")
    add(f"  4. **影子字段为何没落盘 / `status_counts` 为何为空** {_scm['iv_shadow_field_not_persisted_on_main_path_and_pool_external_only']['evidence_level']}：{_scm['iv_shadow_field_not_persisted_on_main_path_and_pool_external_only']['explanation']}")
    add("")
    add(f"- 持续在池 17 标的单标的 K 线齐全率：期望 {kq['post_restart_17_symbols_expected_symbol_bars']} 根 symbol-bar（17×636），实到新鲜 K 线 **{kq['post_restart_17_symbols_present_expected_kline_bars']}** 根（**{kq['post_restart_17_symbols_coverage_pct']}%**），缺失恰好 **{kq['stale_distinct_symbol_bar_slots_n']} 个互不相同的标的-bar 槽位**（发生在 **{kq['stale_distinct_processing_timestamps_n']} 个全局处理时刻**，由上表 8 条陈旧缓存决策顶替导致，其余 12 只标的缺失为 0；而 636 是全局 K 线时间并集，每个缺失时间槽位都有其他正常标的产出该时间 bar，所以全局时间并集仍是 636/636，两者不矛盾）。`lag_minutes` 相对处理墙钟计算（若相对 15:45 bar 收盘则各减 15 分钟）。各标的缺失清单：")
    add(mtable(["标的", "缺失新鲜 bar 数", "缺失 bar 开盘时间 BJT"],
               [[s, len(ts), "、".join(ts)] for s, ts in kq["per_symbol_missing_for_post17_pool"].items()]))
    add(f"掉出池的 3 标的说明：{kq['dropped_3_symbols_active_coverage_note']}。")
    add(f"- 健康盲区评估：{kq['R18_R19_health_blindspot']}")
    add(f"- `consecutive_green_count` 字段含义提醒：{s8['data_health_and_healthcheck_fields']['consecutive_green_count_note']}")
    add(f"- 停机空窗与重启边界【日志实跑】：{s8['liveness_decision_gaps_and_downtime']['restart_boundary_cadence']}。与上期对比：{s8['liveness_decision_gaps_and_downtime']['conclusion']}（上期 W_full 内有 3 次 process_start、跨 3 个池/运行版本；本期仅 1 次且开启 v2 正式窗口）。")
    rhc = s8["runtime_exceptions_and_ws_rest_health"]
    add(f"- REST / WS / 异常精确扫描【日志实跑】：扫描 {rhc['runtime_files_count']} 个窗口内 runtime 文件块（至 CUTOFF 截断），结果计数 **`{rhc['counts']}`**。Traceback、HTTP 429/500/502/503/504、WARN、ERROR、持仓标记 stale、`exit_mode reset` 警告、WebSocket 错误/重连关键字均为 **0**。{rhc['note_on_TimeoutError']}")
    add(f"- `data_health` 快照与单轮健康字段口径：{s8['data_health_and_healthcheck_fields']['data_health_lifecycle_mechanism_summary']}")
    add(f"- Healthcheck 成本字段状态【日志实跑】：`health.json` 的 `criterion_hash={s8['data_health_and_healthcheck_fields']['health_criterion_hash_pinned']}`（已是 v2 hash），但 `cost_state={s8['data_health_and_healthcheck_fields']['health_cost_state_cutoff_pinned']}`、`strategy_verdict={s8['data_health_and_healthcheck_fields']['health_strategy_verdict_cutoff_pinned']}`、`cost_headroom=None`、`n_trades/n_clusters=None`、`data_status={s8['data_health_and_healthcheck_fields']['health_data_status_cutoff_pinned']}`。{s8['data_health_and_healthcheck_fields']['R02_and_INT_P01_status']}")
    add("")
    cmp_base = s8["comparison_with_prev_W_full_and_1212"]
    add("### 9.1 与上期 W_full 及 12-12 基线横向对比")
    add("")
    b1212 = cmp_base["baseline_1212"]
    add(mtable(["窗口/基线", "n", "净额", "胜率", "PF", "双边成本", "有符号 headroom / 状态", "95% mean CI", "score rho", "窗口内重启数"],
               [
                   ["12-12 基线（12-12 重启后）", b1212["n"], b1212["net"], b1212["win_rate"], b1212["pf"], b1212["cost"], f"旧无符号参考 0.0041 / NO_EDGE（现代口径粗估 {b1212['signed_headroom_approx']}）", str(b1212["ci95_mean"]), b1212["score_vs_pnl_rho"], "1（起点重启）"],
                   ["上期 W_full（含旧 abs 假 PASS 标注）", cmp_base["prev_W_full"]["n"], cmp_base["prev_W_full"]["net"], cmp_base["prev_W_full"]["win_rate"], cmp_base["prev_W_full"]["pf"], cmp_base["prev_W_full"]["cost"], f"signed={cmp_base['prev_W_full']['recomputed_signed_headroom_v2']} / {cmp_base['prev_W_full']['recomputed_status_v2']}（旧发布 abs {cmp_base['prev_W_full']['old_published_buggy_abs_headroom']} PASS 已作废）", str(cmp_base["prev_W_full"]["ci95_mean"]), cmp_base["prev_W_full"]["score_rho"], cmp_base["prev_W_full"]["process_starts_in_window"]],
                   ["本期 W_all（跨 v2 描述）", wa["n"], wa["net"], wa["win_rate"], wa["pf"], wa["cost"], f"signed={ch_st['W_all']['book_no_funding_gate']['signed_headroom']} / {ch_st['W_all']['book_no_funding_gate']['status']}", f"[{wa['bootstrap']['mean_net_ci_low']}, {wa['bootstrap']['mean_net_ci_high']}]", sc_w["rho"], 1],
                   ["本期 W_new（跨 v2 描述）", wn["n"], wn["net"], wn["win_rate"], wn["pf"], wn["cost"], f"signed={ch_st['W_new']['book_no_funding_gate']['signed_headroom']} / {ch_st['W_new']['book_no_funding_gate']['status']}", f"[{wn['bootstrap']['mean_net_ci_low']}, {wn['bootstrap']['mean_net_ci_high']}]", s5["by_window"]["W_new"]["score_vs_net_full"]["rho"], "1（起点在重启后）"],
                   ["PRE_V2_OVERLAP（预注册前）", pv["n"], pv["net"], pv["win_rate"], pv["pf"], pv["cost"], f"signed={ch_st['PRE_V2_OVERLAP']['book_no_funding_gate']['signed_headroom']} / {ch_st['PRE_V2_OVERLAP']['book_no_funding_gate']['status']}", f"[{pv['bootstrap']['mean_net_ci_low']}, {pv['bootstrap']['mean_net_ci_high']}]", s5["by_window"]["PRE_V2_OVERLAP"]["score_vs_net_full"]["rho"], 1],
                   ["V2_OOS_INTERIM（非确认性）", vi["n"], vi["net"], vi["win_rate"], vi["pf"], vi["cost"], f"signed={ch_st['V2_OOS_INTERIM']['book_no_funding_gate']['signed_headroom']}（非确认性描述）/ {ch_st['V2_OOS_INTERIM']['book_no_funding_gate']['status']}（非确认性）", f"[{vi['bootstrap']['mean_net_ci_low']}, {vi['bootstrap']['mean_net_ci_high']}]", s5["by_window"]["V2_OOS_INTERIM"]["score_vs_net_full"]["rho"], "0（段内未重启）"],
               ]))
    add("")

    # ---- 10 OOS 样本资格裁决 ----
    s9 = A["section9_oos_eligibility"]
    add("## 10. OOS 样本资格与 H1 裁决（分析 9）")
    add("")
    add(f"> **裁决横幅**：{s9['interpretation_status_banner']}")
    add(mtable(["样本段", "定义", "已知/本算事实", "能否作当前确认性 OOS", "原因"], [[r["segment"], r["definition"], r["prereg_known_facts"], "否" if not r["eligible_confirmatory_OOS_now"] else "是", r["reason"]] for r in s9["OOS_sample_eligibility_table"]]))
    add("")
    h1j = s9["H1_judgment_and_sample_shortfall"]
    add(f"- **H1 能否现在判定**：`{h1j['can_judge_H1_confirmatory_now']}`，正式状态 = **`{h1j['H1_confirmatory_verdict_now']}`**。")
    add(f"- **欠多少样本/时间**：{h1j['what_is_missing_sample_vs_time']}")
    add(f"- **能否支持转正（GO / LIVE）**：`{h1j['can_support_live_promotion_now']}`。阻塞项：{h1j['live_promotion_blockers']} H4/H5 补充：{s9['H4_H5_interim_note']}")
    add("")

    # ---- 11 上期 P0/P1 与 RB 状态 ----
    pp = A["prev_p0_p1_and_rb_status"]
    add("## 11. 上期 P0/P1（R 项、INT-P 项）与收口 RB 阻塞项闭环状态")
    add("")
    add(f"来源：{pp['source_receipt']}。")
    add("### 11.1 收口报告 RB-01 ~ RB-08 状态")
    add("")
    add(mtable(["ID", "事项", "当前状态", "证据与说明"], [[r["id"], r["item"], r["status"], r["evidence"]] for r in pp["RB_status_table"]]))
    add("")
    add("### 11.2 上期 R-00 ~ R-23 优先级项状态")
    add("")
    add(mtable(["ID", "优先级", "事项", "当前状态", "证据与说明"], [[r["id"], r["priority"], r["item"], r["status"], r["evidence"]] for r in pp["R_items_status_table"]]))
    add("")
    add("### 11.3 上期 INT-P01 ~ INT-P06 状态")
    add("")
    add(mtable(["ID", "状态", "说明"], [[r["id"], r["status"], r["note"]] for r in pp["INT_P_items_brief"]]))
    add("")

    # ---- 12 证据分级、未确认事项、键索引与复现 ----
    add("## 12. 证据分级、未确认事项、JSON 键索引与确定性复现")
    add("")
    add("### 12.1 证据分级标签定义与使用规范")
    add("")
    add(mtable(["标签", "定义"], [[k, v] for k, v in A["meta"]["evidence_tags"].items()]))
    add("")
    add("关键代码定位速查（行号已由脚本 `find_line` 动态核对）：")
    add(mtable(["机制", "文件:行号", "核对源码片段"], [[k, v["ref"], f"`{v['snippet'][:90]}`"] for k, v in A["meta"]["code_locations"].items()]))
    add("")
    add("### 12.2 未确认事项清单（不得省略）")
    add("")
    for u in A["unresolved_items"]:
        add(f"- {u}")
    add("")
    add("### 12.3 A-JSON / C-JSON 主要键索引")
    add("")
    add(mtable(["主题", "A-JSON 顶层/子键路径", "C-JSON 对应路径"], [
        ["窗口与对账", "`window.win_specs`, `window.reconciliation`", "`window`"],
        ["v2 中期状态", "`prereg_v2_interim_status`（start/end/readout/已过天数/证据行号）", "`window.v2_*`"],
        ["运行/规则/R-00/R-04/R-05", "`section1_run_and_rules_stability`", "`method`"],
        ["多账本/成本闭合/绩效/headroom/换手", "`section2_ledger_closure_and_overall`（`multi_ledger`, `windows_stats`, `cost_headroom_v2_pure_function`, `turnover_and_daily`）", "`data_quality`"],
        ["盈利单全明细与事后路径", "`section3_winners`", "`rows_W_all`, `winner_post_exit_w_all`"],
        ["亏损单修正与发动机拆解", "`section4_losses`（`cuts_W_all`, `losers_full_detail`）", "`w_all_exit_label_correction_summary`"],
        ["score 信息量", "`section5_score_information`", "（无，A 计算）"],
        ["反事实/冷却/AB/Gate", "`section6_counterfactual_and_mechanism_audit`", "`counterfactual_scenarios_W_all`, `counterfactual_scenarios_V2_OOS_INTERIM`, `early_be_placebo`, `simulator_vs_book_calibration`"],
        ["期末持仓/QNT", "`section7_open_positions_and_lifecycle`", "（无，A 计算）"],
        ["数据健康与基线对比", "`section8_data_quality_and_health`", "`data_quality`"],
        ["OOS 资格裁决", "`section9_oos_eligibility`", "`method.no_holm_confirmatory_rule`"],
        ["上期 P0/P1 与 RB", "`prev_p0_p1_and_rb_status`", "（无）"],
    ]))
    add("")
    add("### 12.4 确定性复现命令与两次一致性验证")
    add("")
    add("在本仓库根目录执行（离线只读；不连 QuantDinger / 交易所）：")
    add("")
    add("```bash")
    add(".venv/Scripts/python.exe scripts/analysis/weekly_counterfactual_20270101.py")
    add(".venv/Scripts/python.exe scripts/analysis/weekly_attribution_20270101.py")
    add("sha256sum reports/analysis/weekly_20270101/counterfactual_20261226_20270101.json reports/analysis/weekly_20270101/attribution_20261226_20270101.json reports/analysis/weekly_20270101/attribution_member_report.md")
    add("```")
    add("")
    add("确定性保证：两脚本不含运行时墙钟写入产物；CUTOFF 与预注册时间点全部为写死常量；事件流按 `recorded_at <= CUTOFF_TS`、决策按 `timestamp < CUTOFF_TS`、K 线按 `kline.timestamp < CUTOFF_TS` 过滤；runtime 扫描在 >=CUTOFF cycle 块处截断；会被同步覆写的 `2027-01-01` 快照 JSON 字段使用已核实 CUTOFF 常数；所有随机检验固定 `seed=42`（`N_BOOT=4000, N_PERM=4000`）。")
    add("")
    return "\n".join(L)


def r4v2(v):
    return None if v is None else round(float(v), 4)


def s4_losers_sum_str(A):
    return f"{sum(r['net_pnl_full'] for r in A['section4_losses']['losers_full_detail']):.4f}"


def resolve_path(obj, dotted):
    cur = obj
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise KeyError(f"键路径不存在: {dotted} 断于 {part}")
    return cur


def main():
    ap = argparse.ArgumentParser(description="AI300 周度盈亏归因离线复算（2026-12-26 至 2027-01-01 CUTOFF）")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--out-json", default=os.path.join(ROOT, "reports", "analysis", "weekly_20270101", "attribution_20261226_20270101.json"))
    ap.add_argument("--out-md", default=os.path.join(ROOT, "reports", "analysis", "weekly_20270101", "attribution_member_report.md"))
    args = ap.parse_args()
    root = os.path.abspath(args.root)

    A, cj = compute(root)

    # 记录本脚本与 C 脚本及 C-JSON 哈希（均在写盘前固定，跨运行稳定）
    script_a_sha = sha256_file(os.path.abspath(__file__))
    script_c_path = os.path.join(root, "scripts", "analysis", "weekly_counterfactual_20270101.py")
    script_c_sha = sha256_file(script_c_path)
    cjson_sha = sha256_file(os.path.join(root, "reports", "analysis", "weekly_20270101", "counterfactual_20261226_20270101.json"))
    prereg_json_sha = sha256_file(os.path.join(root, "docs", "plans", "ai300_oos_prereg_v2.json"))

    # 对关键 C 键做存在性自检
    for pth in (
        "counterfactual_scenarios_W_all.H4_early_be_1r__paper_stop_exact_legacy_order.mean_diff",
        "winner_post_exit_w_all.ALL_WINNERS_net_gt_0.4h.n_full_coverage",
        "w_all_exit_label_correction_summary.mislabelled_be_as_initial_n",
    ):
        resolve_path(cj, pth)

    out_json = os.path.abspath(args.out_json)
    out_md = os.path.abspath(args.out_md)
    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    json_text = json.dumps(A, ensure_ascii=False, indent=1, sort_keys=False, allow_nan=False)
    with open(out_json, "wb") as fh:
        fh.write(json_text.encode("utf-8"))
    a_json_sha = sha256_file(out_json)

    hashes = {
        "A-JSON `attribution_20261226_20270101.json`": a_json_sha,
        "C-JSON `counterfactual_20261226_20270101.json`": cjson_sha,
        "脚本 `weekly_attribution_20270101.py`": script_a_sha,
        "脚本 `weekly_counterfactual_20270101.py`": script_c_sha,
        "预注册 `docs/plans/ai300_oos_prereg_v2.json`": prereg_json_sha,
    }
    md_text = render_md(A, cj, hashes)
    with open(out_md, "wb") as fh:
        fh.write(md_text.encode("utf-8"))
    md_sha = sha256_file(out_md)

    print(json.dumps({
        "out_json": out_json, "out_md": out_md,
        "a_json_sha256": a_json_sha, "c_json_sha256": cjson_sha, "md_sha256": md_sha,
        "w_all_n": A["core_numbers_digest"]["W_all_n"], "w_all_net": A["core_numbers_digest"]["W_all_net"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
