"""Task 4 A0–A9 pre-v2 探索实验矩阵执行器与独立 CSV 回读验证器（纯标准库、严格离线）。

- 所有信号/出场/成本/组合阈值来自一次性锁定的 ``prereg.json``（canonical sha256 + lock receipt 双重核验）；
  非锁定篡改抛 ``CostPreregMismatchError``（消息含 ``PREREG_HASH_MISMATCH``）且发生在创建任何 run 目录之前。
- 严格 pre-v2 边界：读取的每根 bar 开盘 ``t < 1798272000`` 且收盘 ``t+interval <= 1798272000``；
  右删失持仓在最后一根 pre-v2 bar 收盘做行政 MTM（``ADMIN_PRE_V2_CUTOFF_MTM``，扣 10bps 平仓成本，``right_censored=True``）。
- 顶层恒为 ``strategy_verdict="NO_GO"``、``live_permission="NO_GO"``；正式 v2 ``H1/H4/H5`` 恒为 ``NOT_RUN``；
  A6/A7 恒为 ``status="NOT_EVALUATED"`` / ``confirmatory_status="NOT_EVALUATED"`` / ``metrics=None``。
- run 目录排他创建（``os.mkdir``），绝不覆盖；异常时保留目录并以排他 ``"x"`` 写 ``FAILED_RUN.json``。
- ``verify_run_dir`` 仅从磁盘重新打开 JSON/CSV 独立重算 §8.1/§8.2 指标、folds、脆弱性诊断与分母闭合（容差 ``1e-9``）。
"""
from __future__ import annotations

import bisect
import csv
import datetime as dt
import hashlib
import json
import math
import os
import random
import re
import statistics
import subprocess
import sys
import traceback
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

_REPO_ROOT_BOOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT_BOOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT_BOOT))

from scripts.analysis.cost_headroom import classify_cost_headroom
from scripts.analysis.opt20261226.exit_sim import simulate_exit
from scripts.analysis.opt20270101 import candidate_signals as cs
from scripts.analysis.opt20270101 import pit_harness as ph
from scripts.analysis.opt20270101.performance_metrics import (
    cluster_bootstrap_mean_ci,
    compute_all_derived_metrics,
    compute_fold_metrics,
    compute_fragility_diagnostics,
    compute_metrics_from_csv_rows,
    holm_adjust,
    quantile_linear,
    utc_day_str,
)
from scripts.analysis.opt20270101.prereg_common import (
    CostPreregMismatchError,
    canonical_sha256,
    compute_prereg_sha256,
    now_utc_iso,
    parse_utc_iso,
    sha256_file,
    verify_prereg_dict,
    write_json_lf,
)

ROOT = Path(__file__).resolve().parents[3]
UTC = dt.timezone.utc
V2_START_TS = 1798272000
EXP_START_TS = 1788220800
WARMUP_START_TS = 1787184000
LAST_15M_OPEN = 1798271100
LAST_1H_OPEN = 1798268400
BASE_GIT_REF = "9814ae6f98b7397ffa23220470cb045bdf32fda0"
LOCAL_BASE_COMMIT = "bf8684910df4de2fa88102b5c1e47bef83c125bd"
MDE_REF = 1.4048
MIN_BLOCKS_REF = 10

RES_DIR_REL = "research/strategy_brainstorm_20270101"
PREREG_DEFAULT = ROOT / RES_DIR_REL / "prereg.json"
RECEIPT_DEFAULT = ROOT / RES_DIR_REL / "prereg_lock_receipt.json"
FIRST_RUN_LOCK_DEFAULT = ROOT / RES_DIR_REL / "first_matrix_run_lock.json"
RUNS_BASE_DEFAULT = ROOT / "reports/research/runs"
SUMMARY_DEFAULT = ROOT / "reports/research/20270101_candidate_matrix_summary.json"
MATRIX_CSV_DEFAULT = ROOT / "reports/research/20270101_candidate_matrix.csv"
UNIVERSE_MANIFEST_PATH = ROOT / RES_DIR_REL / "pit_universe_manifest.json"
PIT_NC_MANIFEST_PATH = ROOT / RES_DIR_REL / "pit_nc_manifest.json"
SIGNAL_DENOM_V1_PATH = ROOT / RES_DIR_REL / "pit_signal_type_denominator.json"
SIGNAL_DENOM_PATH = ROOT / RES_DIR_REL / "pit_signal_type_denominator_v2.json"
REGISTRY_PATH = ROOT / "docs/research/20270101_candidate_registry.yaml"
BARS_CACHE_PATH = ROOT / RES_DIR_REL / "market_cache/pre_v2_bars_20270101.json"
FUNDING_CACHE_PATH = ROOT / RES_DIR_REL / "market_cache/pre_v2_funding_20270101.json"
BUNDLE_PATH = ROOT / RES_DIR_REL / "github_review_cache/github_evidence_bundle.json"
COST_PREREG_PATH = ROOT / RES_DIR_REL / "cost_scenarios_prereg.json"
V2_PREREG_PATH = ROOT / "docs/plans/ai300_oos_prereg_v2.json"
CONFIG_PATH = ROOT / "configs/entry_chain.dry_run_regime_shadow.json"
CACHE_JSON_PATH = ROOT / "reports/strategy_optimization/20261226_study_cache/cache.json"
A_JSON_PATH = ROOT / "reports/analysis/weekly_20270101/attribution_20261226_20270101.json"
BASELINE_REPRO_PATH = ROOT / "reports/research/20270101_baseline_reproduction.json"
FILL_STRESS_PATH = ROOT / "reports/research/20270101_fill_model_stress.json"

FUNDING_STATES = ("MEASURED_OK", "STRESS_BOUND_OK", "NOT_APPLICABLE_PROVEN", "UNKNOWN", "NOT_RECORDED")

TRADE_FIELDS = [
    "position_id", "pair_id", "arm", "leg_role", "symbol", "side",
    "entry_time", "exit_time", "decision_time", "signal_bar_open_ts", "expected_fill_time", "fill_time", "fill_anchor",
    "entry_price", "exit_price", "qty", "notional_usdt", "leverage_ref", "margin_usdt",
    "initial_stop_price", "stop_price", "stop_fill_price",
    "gross_pnl", "fees_total", "slippage_cost_total", "net_pnl_full", "close_only_net_pnl",
    "funding_cashflow", "funding_status", "net_incl_funding_overlay", "funding_settlement_count",
    "initial_risk_usdt", "r_multiple", "mfe", "mae", "touched_tp", "turnover_usdt",
    "cost_base_net", "cost_P75_net", "cost_P90_net", "cost_severe_stress_net", "cost_gap_net",
    "cluster_id", "market_cluster_id", "utc_day",
    "pool_at_entry", "pool_at_exit", "pool_version", "pool_version_exit", "pool_manifest_sha256", "pool_gate_status",
    "exit_reason", "right_censored", "holding_bars",
    "entry_regime", "holding_regime_change_count", "stop_pct_used", "stop_pct_source",
    "post_close_delay_s_observed", "lag_cost_usdt", "decision_wall_ts_logged",
    "volume_24h_quote_pit", "capacity_truncated", "leg_cost", "atr_at_signal", "atr_pct_rank",
    "entry_fee", "exit_fee", "entry_slippage", "exit_slippage", "spread_cost", "impact_cost",
    "price_gross_pnl_ex_funding",
]

SKIPPED_FIELDS = [
    "skip_id", "candidate_id", "symbol", "side", "signal_bar_open_ts", "decision_time", "expected_fill_time",
    "reason_code", "detail", "pool_at_entry", "pool_version", "entry_channel", "event_id", "triggered_reversal",
]

MATRIX_CSV_COLUMNS = [
    "candidate_id", "name", "experiment_tier", "status", "strategy_edge_status", "execution_integrity_status", "execution_status",
    "confirmatory_status", "evaluation_scope", "primary_variable", "status_semantics",
    "n_positions", "n_skipped", "intention_denominator_n", "trades_csv_row_n",
    "pool_at_entry_true_n", "pool_at_entry_false_n", "pre_manifest_admitted_n", "cluster_n", "kish_n_eff", "cluster_kish_n_eff",
    "net_mean", "net_median", "net_sum", "win_rate", "payoff", "profit_factor", "max_drawdown", "left_tail_5pct", "cvar_5pct",
    "ci_low", "ci_high", "mde", "p_raw", "holm_family", "holm_family_size_m", "p_holm_exploration", "holm_reject_alpha_05",
    "r_multiple_mean", "gross_to_cost_ratio", "funding_status_summary",
    "cost_base_net_mean", "cost_P75_net_mean", "cost_P90_net_mean", "cost_severe_stress_net_mean", "cost_gap_net_mean", "cost_gap_net_mean_source",
    "fold_train_net_mean", "fold_val_net_mean", "fold_lockbox_net_mean",
    "fold_train_cluster_n", "fold_val_cluster_n", "fold_lockbox_cluster_n",
    "folds_sign_flipped", "fold_sign_flip_vs_positive", "fold_sign_warning",
    "negative_control_status", "negative_control_detail", "positive_control_status",
    "prereg_sha256", "run_id", "run_dir", "result_json_sha256", "csv_readback_consistent",
    "strategy_verdict", "live_permission", "reason_code_summary",
]


# ---------------------------------------------------------------------------
# IO / run-dir safety / prereg lock verification
# ---------------------------------------------------------------------------

def _load_json(path: Path | str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write_json_x(path: Path | str, obj: Mapping[str, Any]) -> None:
    p = Path(path)
    text = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with open(p, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _csv_cell(v: Any) -> Any:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError(f"non-finite float in CSV: {v}")
        return repr(v)
    return v


def _write_csv_x(path: Path | str, rows: Sequence[Mapping[str, Any]], fieldnames: Sequence[str]) -> None:
    p = Path(path)
    with open(p, "x", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(fieldnames), lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: _csv_cell(r.get(k)) for k in fieldnames})


def create_new_run_dir(base_dir: Path | str, run_id: str) -> Path:
    """排他创建 run 目录（父目录可建，叶子目录必须不存在）；重复 run_id 抛 ``FileExistsError`` 且不写任何文件。"""
    base = Path(base_dir)
    base.mkdir(parents=True, exist_ok=True)
    run_dir = base / str(run_id)
    os.mkdir(run_dir)  # exist_ok=False 语义：已存在直接 FileExistsError
    return run_dir


def write_candidate_run_files(
    run_dir: Path | str,
    result_obj: Mapping[str, Any],
    trade_rows: Sequence[Mapping[str, Any]],
    skipped_rows: Sequence[Mapping[str, Any]],
    extra_csv_files: Mapping[str, tuple[Sequence[Mapping[str, Any]], Sequence[str]]] | None = None,
) -> dict[str, Any]:
    """向**刚排他创建的空目录**写入 CSV 与 result.json，再从磁盘回读验证并写 ``readback_verification.json``。

    若目录非本函数刚创建或非空（含已有 result.json），拒绝覆盖抛 ``FileExistsError``。
    """
    rd = Path(run_dir)
    if (rd / "result.json").exists() or (rd / "trades.csv").exists() or (rd / "readback_verification.json").exists():
        raise FileExistsError(f"RUN_DIR_ALREADY_POPULATED_REFUSE_OVERWRITE: {rd}")
    for extra_name in (extra_csv_files or {}):
        if (rd / extra_name).exists():
            raise FileExistsError(f"EXTRA_FILE_ALREADY_EXISTS_REFUSE_OVERWRITE: {rd / extra_name}")
    _write_csv_x(rd / "trades.csv", trade_rows, TRADE_FIELDS)
    _write_csv_x(rd / "skipped_opportunities.csv", skipped_rows, SKIPPED_FIELDS)
    for extra_name, (erows, efields) in (extra_csv_files or {}).items():
        _write_csv_x(rd / extra_name, erows, efields)
    res_to_write = dict(result_obj)
    res_to_write["trades_csv_sha256"] = sha256_file(rd / "trades.csv")
    res_to_write["skipped_csv_sha256"] = sha256_file(rd / "skipped_opportunities.csv")
    if extra_csv_files:
        res_to_write["extra_csv_file_sha256s"] = {name: sha256_file(rd / name) for name in sorted(extra_csv_files)}
    _write_json_x(rd / "result.json", res_to_write)
    rb = verify_run_dir(rd)
    _write_json_x(rd / "readback_verification.json", rb)
    if not rb["csv_readback_consistent"]:
        raise RuntimeError(f"CSV_READBACK_INCONSISTENT_AFTER_WRITE: {rd} mismatches={rb.get('mismatch_fields')}")
    return rb


def resolve_a9_atr_period(a9p: Mapping[str, Any], prereg: Mapping[str, Any]) -> tuple[int, str]:
    """解析 A9 ATR 周期：优先 A9 自有 ``atr_period``；锁定 prereg 中 A9 无独立数值键时显式回退到共享 ATR 周期键
    ``candidate_definitions.A3.atr_period``（锁定值 14），并返回实际 ``param_source_key`` 供落盘审计，绝不静默硬编码 14。
    """
    if a9p.get("atr_period") is not None:
        return int(a9p["atr_period"]), "candidate_definitions.A9.atr_period"
    return int(prereg["candidate_definitions"]["A3"]["atr_period"]), "candidate_definitions.A3.atr_period"


def build_a8_rebalance_grid(
    rebalance_every_hours: float | int,
    start_ts: int = EXP_START_TS,
    end_ts: int = V2_START_TS,
) -> list[int]:
    """按 ``rebalance_every_hours`` 生成对齐 UTC 的调仓时间网格 ``t_grid % (hours*3600) == 0``。"""
    step_s = int(round(float(rebalance_every_hours) * 3600.0))
    if step_s <= 0 or end_ts is None:
        raise ValueError(f"invalid rebalance_every_hours={rebalance_every_hours} or end_ts={end_ts}")
    first = int(math.ceil(float(start_ts) / float(step_s))) * step_s
    return [int(t) for t in range(first, int(end_ts), step_s)]


_PREREG_AUDIT_CACHE: dict[str, Any] = {}
_TEXT_FORMULA_PREREG_KEYS = {
    "risk_budget_rule", "rebalance_grid_rule", "residual_formula", "tc_rule", "mr_rule", "dollar_neutral_rule",
    "signal_grid_rule", "fill_rule", "funding_cf_rule", "stop_fill_rule_primary", "signal_bar_rule", "dedupe_rule",
    "pool_gate_rule", "stop_pct_fixed_rule", "position_open_filter_rule", "cost_headroom_negative_control_rule",
}
_AUDIT_SOURCE_CACHE: dict[str, list[str]] = {}
_AUDIT_STATUSES = ("WIRED", "V2_PREREG_SOURCED_CROSS_CHECKED", "NON_RULE_METADATA", "REFERENCE_ALIAS")


def _prereg_value_at_path(prereg: Mapping[str, Any], key_path: str) -> Any:
    cur: Any = prereg
    for part in key_path.split("."):
        cur = cur[part]
    return cur


def _src_line_no(filename: str, needle: str, occurrence: int = 1) -> int:
    """在 scripts/analysis/opt20270101/<filename> 实测定位含 needle 的第 occurrence 行（找不到即抛错）。"""
    if filename not in _AUDIT_SOURCE_CACHE:
        _AUDIT_SOURCE_CACHE[filename] = (Path(__file__).resolve().parent / filename).read_text(encoding="utf-8").splitlines()
    lines = _AUDIT_SOURCE_CACHE[filename]
    block_lo, block_hi = 0, 0
    if filename == "experiment_matrix.py":
        block_lo = next(i for i, l in enumerate(lines, 1) if l.startswith("_PREREG_AUDIT_CACHE: dict[str, Any]"))
        block_hi = next(i for i, l in enumerate(lines, 1) if l.startswith("def safe_execute_candidate("))
    hits = [i for i, l in enumerate(lines, 1) if needle in l and not (block_lo <= i < block_hi)]
    if occurrence > len(hits):
        raise RuntimeError(f"CODE_READER_ANCHOR_NOT_FOUND: {filename} {needle!r} occ={occurrence}")
    return hits[occurrence - 1]


def _src_loc(filename: str, needle: str, occurrence: int = 1) -> str:
    return f"{filename}:{_src_line_no(filename, needle, occurrence)}"


def _flatten_prereg_leaf_keys(d: Mapping[str, Any], prefix: str = "") -> list[str]:
    out: list[str] = []
    for k, v in d.items():
        rel = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, Mapping):
            out.extend(_flatten_prereg_leaf_keys(v, rel))
        else:
            out.append(rel)
    return out


def _em_line(needle: str, occurrence: int = 1) -> str:
    return _src_loc("experiment_matrix.py", needle, occurrence)


def _cs_line(needle: str, occurrence: int = 1) -> str:
    return _src_loc("candidate_signals.py", needle, occurrence)


def _build_param_wiring_spec(cid: str) -> dict[str, tuple[str, str, str, str | None]]:
    """返回 rel_key -> (status, code_reader, reason_note, effective_rel_or_None)。绝不默认 WIRED。"""
    W, V2, NRM, RA = _AUDIT_STATUSES
    spec: dict[str, tuple[str, str, str, str | None]] = {}

    def wire(rel: str, reader: str, note: str) -> None:
        spec[rel] = (W, reader, note, None)

    def nonrule(rel: str, note: str) -> None:
        spec[rel] = (NRM, "", note, None)

    def alias(rel: str, eff_rel: str, note: str) -> None:
        spec[rel] = (RA, "", note + "（生效键为同候选 " + eff_rel + "；本别名键不被该规则代码路径读取）", eff_rel)

    def v2src(rel: str, reader: str, note: str) -> None:
        spec[rel] = (V2, reader, note, None)

    if cid == "A0":
        wire("notional_usdt", "build_a0: qty = float(a0p['notional_usdt']) / fill_price (" + _em_line('qty = float(a0p["notional_usdt"]) / fill_price') + ") -> 决定入场数量 qty", "读取决定每笔入场数量 qty")
        wire("leverage_ref", "build_a0: extra_cols 传 a0p['leverage_ref'] (" + _em_line('extra_cols={"leverage_ref": a0p["leverage_ref"]}') + ") -> _position_trade_row_from_legs margin = notional / lev_ref (" + _em_line("margin = notional / lev_ref") + ")", "读取经 extra 进入保证金 margin_usdt 计算；a0p_lev 亦在 A2/A3 引用同键")
        wire("stop_pct_fallback", "build_a0: sp_val = float(a0p['stop_pct_fallback']) (" + _em_line('sp_val = float(a0p["stop_pct_fallback"])') + ")", "日志缺少有效 entry_context.stop_pct 时读取回退止损比例参与 exit_sim 止损模拟")
        wire("exclude_entry_channels", "collect_logged_baseline_intentions: exclude_channels = set(a0p['exclude_entry_channels']) (" + _em_line('exclude_channels = set(a0p["exclude_entry_channels"])') + ") -> is_mirror 过滤 (" + _em_line("is_mirror = (ch in exclude_channels)") + ")", "读取决定排除哪些 entry_channel（信号队列过滤）")
        nonrule("profile", "未按键读取（0 处 a0p['profile']）；'legacy' 出场由 _legacy_exit_and_row 固定 profile='legacy' 字面量执行")
        nonrule("fill_assumption", "非规则标签回显：仅在 build_a0 写入 res['fill_model']['fill_assumption'] 说明字段（experiment_matrix.py:" + str(_src_line_no("experiment_matrix.py", 'res["fill_model"] = {"profile": "legacy"')) + "）；实际模拟用字面量 fill_assumption='paper_stop_exact_legacy_order'")
        nonrule("admin_benchmark_fill_assumption", "未按键读取（0 处）；admin 32bar 基准在 build_a0 用字面量 fill_assumption='paper_stop_exact_legacy_order' 与 admin_followup_bars=32")
        nonrule("primary_mode", "非规则标签回显：仅在 build_a0 写 res['primary_mode']（experiment_matrix.py:" + str(_src_line_no("experiment_matrix.py", 'res["primary_mode"] = a0p["primary_mode"]')) + "），出场模式由固定 legacy 调用决定")
        nonrule("admin_followup_bars_benchmark", "未按键读取（0 处）；admin 32bar 基准参数写死字面量 admin_followup_bars=32（simulate_exit 调用行）")
        nonrule("fee_bps_per_side", "未从 A0 prereg 读取；实际费率来自 Task 3 cost_scenarios_prereg.json 场景 spec（ctx.scen_specs），由 reprice_legs_cost_scenarios 的 spec.get('fee_bps_per_side', 5.0) 读取")
        nonrule("slippage_bps_per_side", "未从 A0 prereg 读取；实际滑点来自 Task 3 cost_scenarios_prereg.json 场景 spec（fixed 模式 spec.get('slippage_bps_per_side', 5.0)，分位模式按 quantile/multiplier）")
        nonrule("stop_pct_source_priority", "未按键读取；代码直接在 build_a0 检查 rec.get('stop_pct_logged') 是否有效数值并在缺失时回退")
        nonrule("stop_pct_fallback_reason_code", "非规则审计标签：build_a0 读取后仅作回退来源标签写入 sp_src/stop_pct_source（不改 stop_pct 数值与价格计算）")
        nonrule("exclude_mirror_flags", "未按键读取；镜像过滤由 exclude_entry_channels 集合与记录自带布尔字段 bool(r.get('is_mirror')) 实现")
        nonrule("dedupe_key", "未按键读取；去重键在 collect_logged_baseline_intentions 中写死元组 (symbol, side, signal_bar_open_ts, action)")
        nonrule("dedupe_rule", "文本规则说明串未读取；去重排序保留最早 decision_wall_ts 的逻辑在 collect_logged_baseline_intentions 代码实现")
        nonrule("signal_bar_rule", "长公式文本说明串未读取；下一根 15m open 成交逻辑由 fill_bar_idx_15m 与 bars15 代码实现")
        nonrule("pool_gate_rule", "池规则标签串未按键读取；实际 PIT 池门控逻辑由 ctx.pool_entry_flags / _pool_info 实现")
        nonrule("w_all_bridge_label", "未按键读取（0 处）；W_all 桥接标签在桥接构造函数中以字面量写入")
    elif cid == "A1":
        wire("ema_fast", "compute_btc_regime_series: ef = ema_series(closes, int(params['ema_fast'])) (" + _cs_line('ef = ema_series(closes, int(params["ema_fast"]))') + ")；params 由 _Context.regime_rows_1h 传入 A1 prereg (" + _em_line("self._regime_rows = cs.compute_btc_regime_series(self.btc1h, self.prereg") + ")", "读取决定 regime EMA 快线周期")
        wire("ema_slow", "compute_btc_regime_series: es = ema_series(closes, int(params['ema_slow'])) (" + _cs_line('es = ema_series(closes, int(params["ema_slow"]))') + ")", "读取决定 regime EMA 慢线周期")
        wire("atr_period", "compute_btc_regime_series: atr = atr_series(bars_1h, period=int(params['atr_period'])) (" + _cs_line('atr = atr_series(bars_1h, period=int(params["atr_period"]))') + ")", "读取决定 regime ATR 周期")
        wire("regime_atr_band", "compute_btc_regime_series: band = float(params['regime_atr_band']) (" + _cs_line('band = float(params["regime_atr_band"])') + ")；build_a1 亦记录 a1p['regime_atr_band'] (" + _em_line('a1p["regime_atr_band"]') + ")", "读取决定 TREND_UP/TREND_DOWN/CHOP 阈值")
        for sub, expr in (("shift_bars", "int(m18p['shift_bars'])"), ("n_null", "int(m18p['n_null'])"), ("seed", "int(m18p['seed'])"), ("kappa", "float(m18p['kappa'])"), ("delta_floor", "float(m18p['delta_floor'])"), ("null_block_size", "int(m18p['null_block_size'])")):
            wire("m18." + sub, "build_a1: m18p = a1p['m18'] (" + _em_line('m18p = a1p["m18"]') + ")；real_nc = cs.evaluate_a1_m18_series 传参 " + expr + " (" + _em_line("real_nc = cs.evaluate_a1_m18_series") + ")", "读取作为真实 BTC M18 负控 evaluate_a1_m18_series 的 " + sub + " 参数")
        for sub, ln_needle in (("shift_bars", 'int(sm18p["shift_bars"])'), ("n_null", 'int(sm18p["n_null"])'), ("seed", 'int(sm18p["seed"])'), ("kappa", 'float(sm18p["kappa"])'), ("delta_floor", 'float(sm18p["delta_floor"])')):
            wire("synthetic_m18." + sub, "build_a1: sm18p = a1p['synthetic_m18'] (" + _em_line('sm18p = a1p["synthetic_m18"]') + ")；cs.run_a1_m18_synthetic_control 参数 (" + _em_line(ln_needle) + ")", "读取作为合成植入 M18 负控 run_a1_m18_synthetic_control 的 " + sub + " 参数")
        wire("min_bucket_cluster_n_for_power", "build_a1: bucket_power_status 比较 (" + _em_line('m["cluster_n"] < int(a1p["min_bucket_cluster_n_for_power"])') + ")", "读取决定 regime 分桶 power 状态 PASS/UNDERPOWERED 的 cluster_n 阈值")
        wire("positive_control_expected_match_rate", "build_a1: eng_ok 比较 pc['positive_control_label_match_rate'] == float(a1p['positive_control_expected_match_rate']) (" + _em_line('float(a1p["positive_control_expected_match_rate"])') + ")", "读取作为正控期望匹配率阈值影响 execution_integrity 判定")
        nonrule("interval_s", "未按键读取（0 处）；1h interval 在 build_a1 regime_label_at_decision/validate_feature_pit 中以字面量 3600 传入，K 线来自 ctx.bars1h")
        nonrule("m18.shift_bars_also_reported", "未按键读取（0 处）；shift+1 sidecar 负控在 build_a1 直接以字面量 1 调用 evaluate_a1_m18_series")
    elif cid == "A2":
        for k, needle in (("ema_trend_fast_1h", 'e1_fast = ema_series(h1_closes, int(params["ema_trend_fast_1h"]))'), ("ema_trend_slow_1h", 'e1_slow = ema_series(h1_closes, int(params["ema_trend_slow_1h"]))'), ("pullback_ema_15m", 'e15 = ema_series([_c(b) for b in bars_15m], int(params["pullback_ema_15m"]))'), ("atr_period_15m", 'atr15 = atr_series(bars_15m, period=int(params["atr_period_15m"]))'), ("pullback_touch_tol_atr_mult", 'tol_atr = float(params["pullback_touch_tol_atr_mult"])'), ("pullback_lookback_bars", 'lb = int(params["pullback_lookback_bars"])')):
            wire(k, "generate_a2_signals: " + needle + " (" + _cs_line(needle) + ")；build_a2 调 cs.generate_a2_signals(..., a2p) (" + _em_line("sigs_all = cs.generate_a2_signals(rows15, rows1h, sym, a2p)") + ")", "读取决定 A2 信号规则参数 " + k)
        wire("stop_pct_fixed", "_legacy_exit_and_row 调用: stop_pct=float(a2p['stop_pct_fixed']) (" + _em_line('stop_pct=float(a2p["stop_pct_fixed"])', 1) + ")", "读取决定固定止损比例并传入 exit_sim 止损模拟")
        wire("non_overlap_per_symbol", "_run_a2: if a2p.get('non_overlap_per_symbol', True) and fill_ts < busy_until: skip POSITION_ALREADY_OPEN (" + _em_line('if a2p.get("non_overlap_per_symbol", True) and fill_ts < busy_until:') + ")", "读取（.get 默认 True）控制同 symbol 持仓重叠拒绝")
        wire("notional_usdt", "qty = float(a2p['notional_usdt']) / float(rows15[fi]['o']) (" + _em_line('qty = float(a2p["notional_usdt"]) / float(rows15[fi]["o"])') + ")", "读取决定入场数量 qty")
        nonrule("stop_pct_fixed_rule", "文本规则说明串未读取；止损数值取自 stop_pct_fixed 键")
        nonrule("position_open_filter_rule", "文本规则说明串未读取；持仓重叠过滤由 non_overlap_per_symbol 与 busy_until 代码实现")
    elif cid == "A3":
        for k in ("entry_lookback", "exit_lookback", "stop_atr_mult", "atr_period"):
            extra_note = "；补充事实：该顶层 atr_period 另被 A9 resolve_a9_atr_period 作为 A9 回退周期读取（非 A3 自身规则读取）" if k == "atr_period" else ""
            alias(k, "base_params." + k, "A3 主/邻组规则模拟均传 a3p['base_params']（build_a3 base_params = dict(a3p['base_params'])），顶层同名键在 A3 自身规则中未直接读取" + extra_note)
        wire("base_params.entry_lookback", "build_a3 传 base_params 入 _run_a3_param_set (" + _em_line("base_rows, base_skips, _ = _run_a3_param_set(ctx, base_params,") + ")；lb = int(params['entry_lookback']) (" + _em_line('lb = int(params["entry_lookback"])') + ") 与描述列 atr_rank_lookback (" + _em_line('atr_rank_lookback = int(params["entry_lookback"])') + ")", "读取决定 Donchian 入场通道长度、ATR 分位描述列窗口与信号重算验证")
        wire("base_params.exit_lookback", "_run_a3_param_set: elb = int(params['exit_lookback']) (" + _em_line('elb = int(params["exit_lookback"])') + ")；反向通道验证 (" + _em_line('u_r, l_r = ph.donchian_prior_channel(bars, j_rev, int(base_params["exit_lookback"]))') + ")", "读取决定 Donchian 出场反向通道长度")
        wire("base_params.stop_atr_mult", "_run_a3_param_set: mult = float(params['stop_atr_mult']) (" + _em_line('mult = float(params["stop_atr_mult"])') + ")", "读取决定初始止损 ATR 倍数")
        wire("base_params.atr_period", "_run_a3_param_set: aper = int(params['atr_period']) (" + _em_line('aper = int(params["atr_period"])') + ")；generate_a3_signals period (" + _cs_line('period = int(params["atr_period"])') + ")", "读取决定 ATR 周期")
        wire("neighbor_param_sets", "build_a3: neighbors = [dict(x) for x in a3p['neighbor_param_sets']] (" + _em_line('neighbors = [dict(x) for x in a3p["neighbor_param_sets"]]') + ") 并迭代 (" + _em_line("for idx, pset in enumerate([base_params] + neighbors):") + ")", "读取作为两组邻参数 SANITY_CHECK_NOT_FOR_SELECTION 的参数集列表")
        wire("notional_usdt", "build_a3 传 _run_a3_param_set 名义参数 (" + _em_line('base_rows, base_skips, _ = _run_a3_param_set(ctx, base_params, float(a3p["notional_usdt"])') + ")", "读取作为 A3 仓位名义本金传入 _run_a3_param_set")
        wire("leverage_ref", "_run_a3_param_set: lev_ref_cfg = float(a3_cfg['leverage_ref']) (" + _em_line('lev_ref_cfg = float(a3_cfg["leverage_ref"])') + ") -> extra leverage_ref (" + _em_line('"leverage_ref": lev_ref_cfg,') + ")", "读取经 extra 进入 margin_usdt = notional / lev_ref")
        wire("non_overlap_per_symbol", "_run_a3_param_set: non_overlap_cfg = bool(a3_cfg['non_overlap_per_symbol']) (" + _em_line('non_overlap_cfg = bool(a3_cfg["non_overlap_per_symbol"])') + ")", "读取控制 busy_until 持仓重叠拒绝")
        wire("whipsaw_max_bars", "build_a3: whipsaw_max = int(a3p['whipsaw_max_bars']) (" + _em_line('whipsaw_max = int(a3p["whipsaw_max_bars"])') + ") -> _whipsaw_flag 计算 (" + _em_line('row["_whipsaw_flag"] = 1 if (int(sim["holding_bars"]) <= whipsaw_max_bars') + ")", "读取决定 whipsaw 诊断标志的最大持仓 bar 数")
        nonrule("stop_fill_rule_primary", "文本规则说明串未按键读取；止损成交价由 _legacy_exit_and_row 中 exit_sim.simulate_exit 实现")
        nonrule("regime_breakdown_btc_1h", "布尔键未按键读取（0 处）；regime breakdown 在 build_a3 无条件计算（regime_bd 循环）")
        nonrule("sanity_check_selection_allowed", "布尔键未按键读取（0 处）；build_a3 硬编码字面量 res['selection_from_sanity_checks_performed'] = False")
    elif cid == "A4":
        wire("beta_window", "compute_pit_betas: w = int(params['beta_window']) (" + _cs_line('w = int(params["beta_window"])') + ")；build_a4 W = int(a4p['beta_window']) (" + _em_line('W = int(a4p["beta_window"])') + ")", "读取决定滚动 OLS beta 窗口长度 W")
        wire("ret_clip", "compute_pit_betas: clip = float(params['ret_clip']) (" + _cs_line('clip = float(params["ret_clip"])') + ")；build_a4 传 a4p (" + _em_line("beta_maps[sym] = cs.compute_pit_betas(ctx.btc1h, ctx.bars1h[sym], a4p)") + ")", "读取决定收益 Winsorize 截断阈值")
        wire("resid_lookback_L", "build_a4: L = int(a4p['resid_lookback_L']) (" + _em_line('L = int(a4p["resid_lookback_L"])') + ")", "读取决定残差回看窗口 L（MR z 分数与 TC 残差和）")
        wire("mean_reversion_z_entry", "build_a4: z_entry = float(a4p['mean_reversion_z_entry']) (" + _em_line('z_entry = float(a4p["mean_reversion_z_entry"])') + ")", "读取决定 MR 臂 z 分数入场阈值")
        wire("top_bottom_K", "build_a4: K = int(a4p['top_bottom_K']) (" + _em_line('K = int(a4p["top_bottom_K"])') + ")", "读取决定截面 top/bottom 选币数 K")
        wire("rebalance_every_bars", "build_a4: step_h = int(a4p['rebalance_every_bars']) (" + _em_line('step_h = int(a4p["rebalance_every_bars"])') + ")", "读取决定调仓网格间隔小时数")
        wire("holding_H_bars", "build_a4: H_bars = int(a4p['holding_H_bars']) (" + _em_line('H_bars = int(a4p["holding_H_bars"])') + ")", "读取决定持仓期 H_bars")
        wire("notional_per_leg_usdt", "build_a4: notional_target = float(a4p['notional_per_leg_usdt']) (" + _em_line('notional_target = float(a4p["notional_per_leg_usdt"])') + ")", "读取作为单腿目标名义本金（容量截断前）")
        wire("participation_cap", "build_a4: part_cap = float(a4p['participation_cap']) (" + _em_line('part_cap = float(a4p["participation_cap"])') + ")", "读取作为单腿容量上限占 24h quote_volume 比例")
        wire("min_leg_notional_usdt", "build_a4: min_leg_notional = float(a4p['min_leg_notional_usdt']) (" + _em_line('min_leg_notional = float(a4p["min_leg_notional_usdt"])') + ")", "读取作为最小可交易腿名义阈值（低于则跳过）")
        wire("leverage_ref", "build_a4: lev_ref = float(a4p['leverage_ref']) (" + _em_line('lev_ref = float(a4p["leverage_ref"])') + ") -> 腿行 extra (" + _em_line('"leverage_ref": lev_ref,', 1) + ")", "读取决定腿保证金 margin_usdt")
        wire("primary_arm", "build_a4: primary_arm = str(a4p['primary_arm']) (" + _em_line('primary_arm = str(a4p["primary_arm"])') + ")", "读取决定主臂选择（主 metrics 口径与 seed 映射 metrics_row_filter）")
        wire("arms", "build_a4: arms = list(a4p['arms']) (" + _em_line('arms = list(a4p["arms"])') + ")", "读取决定模拟的双臂列表与独立子账本迭代")
        alias("notional_target_usdt", "notional_per_leg_usdt", "A4 参考别名：实际生效读 notional_per_leg_usdt（build_a4 notional_target = float(a4p['notional_per_leg_usdt'])）")
        nonrule("ledger_id", "非规则标签回显：build_a4 读取后仅写 res['ledger_id'] 标识字段（experiment_matrix.py:" + str(_src_line_no("experiment_matrix.py", 'res["ledger_id"] = a4p["ledger_id"]')) + "），不进入信号/仓位/计价")
        nonrule("initial_equity", "非规则标签元数据回显：仅写 res['ledger_isolation']['initial_equity']（experiment_matrix.py:" + str(_src_line_no("experiment_matrix.py", 'res["ledger_isolation"] = {"initial_equity": float(a4p["initial_equity"])')) + "）；A4 腿名义固定由 notional_per_leg_usdt 决定，initial_equity 不参与仓位规模或绩效计算")
        for k in ("rebalance_grid_rule", "residual_formula", "tc_rule", "mr_rule", "dollar_neutral_rule"):
            nonrule(k, "长公式文本说明串未读取（0 处）；规则由 A4 builder 与 candidate_signals 代码实现")
    elif cid == "A5":
        wire("primary_cost_scenario", "build_a5: primary_scen = str(a5p['primary_cost_scenario']) (" + _em_line('primary_scen = str(a5p["primary_cost_scenario"])') + ") -> build_a0 调用 (" + _em_line("root, ctx, prereg, prereg_file_sha, run_id, cid=cid, primary_cost_scenario=primary_scen, with_regime=False") + ")", "读取决定 A5 主成本场景（锁定 P90），作为 override_primary_scenario 计算主 net_pnl_full")
        wire("task3_cost_prereg_path", "build_a5 task3_cost_prereg_binding: sha256_file(root / a5p['task3_cost_prereg_path']) 比对 (" + _em_line('sha256_file(root / a5p["task3_cost_prereg_path"]) == a5p["task3_cost_prereg_file_sha256"]') + ")", "读取决定被核验的 Task 3 成本 prereg 路径（影响 bound_ok 绑定核验结果）")
        wire("task3_cost_prereg_sha256", "build_a5 task3_cost_prereg_binding: canonical sha 比对 (" + _em_line('ctx.cost_prereg["prereg_sha256"] == a5p["task3_cost_prereg_sha256"]') + ")", "读取作为 canonical sha 期望值参与 bound_ok 核验")
        wire("task3_cost_prereg_file_sha256", "build_a5 task3_cost_prereg_binding: 文件 sha 期望值比对 (" + _em_line('== a5p["task3_cost_prereg_file_sha256"]') + ")", "读取作为文件字节 sha 期望值参与 bound_ok 核验")
        wire("tradeability_rule.min_entry_15m_quote_volume_usdt", "build_a5 sidecar: min_q = float(tr['min_entry_15m_quote_volume_usdt']) (" + _em_line('min_q = float(tr["min_entry_15m_quote_volume_usdt"])') + ") -> if qv < min_q (" + _em_line("if qv < min_q:") + ")", "读取决定 sidecar 最低 quote_volume 可交易阈值")
        wire("tradeability_rule.max_entry_15m_range_bps_for_tradable", "build_a5 sidecar: max_r = float(tr['max_entry_15m_range_bps_for_tradable']) (" + _em_line('max_r = float(tr["max_entry_15m_range_bps_for_tradable"])') + ") -> if rng_bps > max_r (" + _em_line("if rng_bps > max_r:") + ")", "读取决定 sidecar 最大振幅 bps 可交易阈值")
        wire("tradeability_rule.reason_codes.quote_volume", "build_a5 sidecar: reasons.append(str(tr['reason_codes']['quote_volume'])) (" + _em_line('reasons.append(str(tr["reason_codes"]["quote_volume"]))') + ")", "读取决定 quote_volume 不足时写入 sidecar CSV 的 reason_code 值")
        wire("tradeability_rule.reason_codes.range", "build_a5 sidecar: reasons.append(str(tr['reason_codes']['range'])) (" + _em_line('reasons.append(str(tr["reason_codes"]["range"]))') + ")", "读取决定 range 超限时写入 sidecar CSV 的 reason_code 值")
        nonrule("fee_tier", "非规则标签回显：仅写 res['fee_tier']（experiment_matrix.py:" + str(_src_line_no("experiment_matrix.py", 'res["fee_tier"] = str(a5p.get("fee_tier"')) + "）；成本场景数值由 Task 3 cost_scenarios_prereg.json 固定 spec 决定，fee_tier 不修改费率计算")
        nonrule("notional_usdt", "未从 a5p 读取（0 处 a5p['notional_usdt']）；A5 调用 build_a0 固定复用 A0 信号仓位，有效名义键为 candidate_definitions.A0.notional_usdt（build_a0 内读取）")
        nonrule("leverage_ref", "未从 a5p 读取（0 处 a5p['leverage_ref']）；A5 仓位保证金沿用 build_a0 内 a0p['leverage_ref']，有效来源 candidate_definitions.A0.leverage_ref")
        nonrule("tradeability_rule.bar_interval_s", "未按键读取（0 处）；sidecar 直接以信号 bar 15m 时间戳 kts = int(r['signal_bar_open_ts']) 与 t15 索引定位该 15m bar，时间偏移写死 900")
        nonrule("tradeability_rule.use_prior_closed_15m_bar", "未按键读取（0 处）；取信号 bar（上一根已收盘 15m）由 bisect_left(ts_l, kts) 及 bar['t']==kts 判断无条件执行")
        nonrule("tradeability_rule.reason_code_prefix", "未按键读取（0 处）；缺 bar 原因码写死字面量 'UNTRADEABLE_PRIOR_15M_BAR_MISSING'")
        nonrule("cost_headroom_negative_control_rule", "长文本说明串未按键读取；负控输入直接读 ctx.cost_prereg['cost_scenarios']['cost_gate_negative_controls']（Task 3 锁定 JSON）并调用 classify_cost_headroom")
    elif cid == "A6":
        v2src("r_pct", "docs/plans/ai300_oos_prereg_v2.json confirmatory_family.H5.r_pct (" + _em_line('r_pct = float(h5["r_pct"])') + " r_pct = float(h5['r_pct']))", "prereg A6 同名键未被 a6p 直接读取；实际静态审计值读自 v2 prereg h5['r_pct'] 并用于风险金额计算及 checks 核对")
        v2src("leverage_max_margin_cap", "docs/plans/ai300_oos_prereg_v2.json confirmatory_family.H5.leverage_max_margin_cap (" + _em_line('cap = float(h5["leverage_max_margin_cap"])') + " cap = float(h5['leverage_max_margin_cap']))", "prereg A6 同名键未被 a6p 直接读取；杠杆上限值读自 v2 prereg h5['leverage_max_margin_cap'] 用于名义上限计算与静态核对")
        wire("synthetic_audit_symbols", "_build_a6_or_a7_static_only: req_syms = list(a6p['synthetic_audit_symbols']) (" + _em_line('req_syms = list(a6p["synthetic_audit_symbols"])') + ") -> actual_syms 过滤 (" + _em_line("actual_syms = [s for s in req_syms if s in filters]") + ")", "读取决定 A6 静态精度审计请求的 symbol 列表（A6 为静态审计，未运行交易模拟）")
        wire("synthetic_equity_ref", "_build_a6_or_a7_static_only: equity = float(a6p['synthetic_equity_ref']) (" + _em_line('equity = float(a6p["synthetic_equity_ref"])') + ") -> risk_amt 计算 (" + _em_line("risk_amt = Decimal(str(equity)) * Decimal(str(r_pct))") + ")", "读取作为静态精度审计参考权益计算 risk_amt 与 cap_notional")
        nonrule("status", "状态元数据键未从 a6p 读取；A6 result status 由静态审计固定 'NOT_EVALUATED' 字面量写入")
        nonrule("confirmatory_status", "状态元数据键未从 a6p 读取；结果中的 confirmatory_status 由 _base_result 固定 NOT_EVALUATED 状态给出")
        nonrule("v2_member", "标签字段未按键读取；代码硬编码字面量 res['v2_member'] = 'H5'（experiment_matrix.py:" + str(_src_line_no("experiment_matrix.py", 'res["v2_member"] = "H5"')) + "）")
        nonrule("synthetic_prices_source", "说明文本标签未按键读取；实际价格取自 ctx.bars1h.get(sym)[-1]['c'] 与 rows1h[-1]['t']")
    elif cid == "A7":
        wire("trigger_r", "_build_a6_or_a7_static_only (A7 checks) prereg_h4_trigger_r_matches_prereg_json_A7 比对 (" + _em_line('trig_r_val == a7p["trigger_r"]') + ")", "直接从 prereg a7p['trigger_r'] 读取并与 v2 h4 candidate_profile 正则解析值比对（A7 为静态审计）")
        v2src("early_breakeven_enabled", "scripts/analysis/opt20261226/exit_sim.py EXIT_PROFILES['early_be_1r'].early_breakeven_enabled (ex_prof.get，" + _em_line('"exit_sim_profile_cross_check_early_be_1r": bool(ex_prof.get("early_breakeven_enabled")') + ") 与 docs/plans/ai300_oos_prereg_v2.json confirmatory_family.H4.candidate_profile 正则解析 be_enabled_val (" + _em_line("m_be = re.search") + ")", "prereg A7 的 early_breakeven_enabled 键本身未被 a7p 直接读取；真实来源为 EXIT_PROFILES['early_be_1r'] 与 v2 H4 candidate_profile 文本解析，并在 checks 交叉核对")
        v2src("control_profile", "docs/plans/ai300_oos_prereg_v2.json confirmatory_family.H4.control_profile (h4.get('control_profile')，" + _em_line('"control_profile_is_legacy": h4.get("control_profile") == "legacy"') + ")", "prereg A7 control_profile 键未从 a7p 直接读取；核对值读自 v2 prereg h4.get('control_profile') 与 'legacy' 比较")
        v2src("admin_bars", "docs/plans/ai300_oos_prereg_v2.json confirmatory_family.H4.endpoint_primary 文本含 '32' 检查 (" + _em_line('"endpoint_admin_32_bars_15m_mtm_text_present"') + ") 与 exit_sim EXIT_PROFILES['early_be_1r'].max_hold_bars == 32 交叉核对 (" + _em_line('ex_prof.get("max_hold_bars") == 32') + ")", "prereg A7 admin_bars 键本身未按键读取；数值 32 由 v2 endpoint_primary 文本与 EXIT_PROFILES max_hold_bars==32 字面量交叉核对确认")
        nonrule("status", "状态元数据键未从 a7p 读取；A7 result status 由静态审计固定 'NOT_EVALUATED' 写入")
        nonrule("confirmatory_status", "状态元数据键未从 a7p 读取；由结果固定 NOT_EVALUATED 字段给出")
        nonrule("v2_member", "标签字段未按键读取；代码硬编码字面量 res['v2_member'] = 'H4'（experiment_matrix.py:" + str(_src_line_no("experiment_matrix.py", 'res["v2_member"] = "H4"')) + "）")
        nonrule("candidate_profile_label", "标签字段未按键读取（0 处）；实际 profile 名以字面量 'early_be_1r' 用于 EXIT_PROFILES.get('early_be_1r') 与 'early_be_1r' in prof_str 核对")
    elif cid == "A8":
        wire("initial_equity", "build_a8: eq0 = float(a8p['initial_equity']) (" + _em_line('eq0 = float(a8p["initial_equity"])') + ") -> ledger_final_eq = eq0 + net_sum (" + _em_line("ledger_final_eq = eq0 + net_sum") + ")", "读取作为独立账本初始权益计算 ledger_final_eq 与 bridge_ok 恒等式")
        wire("min_symbol_coverage_ratio", "build_a8 coverage_audit 阈值: a8p['min_symbol_coverage_ratio'] (" + _em_line('a8p["min_symbol_coverage_ratio"]') + ")", "读取作为 symbol 覆盖率门槛参与 coverage_thresholds_passed 判定")
        wire("min_settlement_coverage_ratio", "build_a8 coverage_audit 阈值: a8p['min_settlement_coverage_ratio'] (" + _em_line('a8p["min_settlement_coverage_ratio"]') + ")", "读取作为结算覆盖率 min 门槛参与覆盖审计判定")
        wire("min_per_symbol_settlement_coverage_ratio", "build_a8 coverage_audit 阈值: a8p['min_per_symbol_settlement_coverage_ratio'] (" + _em_line('a8p["min_per_symbol_settlement_coverage_ratio"]') + ")", "读取作为逐 symbol 结算覆盖率门槛参与覆盖审计判定")
        wire("rebalance_every_hours", "build_a8: rebalance_every_hours = float(a8p['rebalance_every_hours']) (" + _em_line('rebalance_every_hours = float(a8p["rebalance_every_hours"])') + ") -> build_a8_rebalance_grid (" + _em_line("grid_all = build_a8_rebalance_grid(rebalance_every_hours, EXP_START_TS, ctx.lockbox_entry_end)") + ")", "读取（小时×3600 转秒步长）生成调仓时间网格")
        wire("K", "build_a8: K = int(a8p['K']) (" + _em_line('K = int(a8p["K"])') + ")", "读取决定 funding 截面最低/最高 K 腿数")
        wire("max_staleness_s", "build_a8: max_stale = float(a8p['max_staleness_s']) (" + _em_line('max_stale = float(a8p["max_staleness_s"])') + ")", "读取决定 funding 数据最大陈旧秒数过滤")
        wire("holding_H_hours", "build_a8: H_h = int(a8p['holding_H_hours']) (" + _em_line('H_h = int(a8p["holding_H_hours"])') + ")", "读取决定持仓小时数 H（24h 退出时间）")
        wire("notional_per_leg_usdt", "build_a8: notional_per_leg = float(a8p['notional_per_leg_usdt']) (" + _em_line('notional_per_leg = float(a8p["notional_per_leg_usdt"])') + ")", "读取决定每条 funding 腿名义本金")
        wire("leverage_ref", "build_a8: lev_ref = float(a8p['leverage_ref']) (" + _em_line('lev_ref = float(a8p["leverage_ref"])') + ") -> 腿 extra (" + _em_line('"leverage_ref": lev_ref,', 2) + ")", "读取决定腿保证金 margin_usdt")
        wire("primary_cost_scenario", "build_a8: primary_scen = str(a8p['primary_cost_scenario']) (" + _em_line('primary_scen = str(a8p["primary_cost_scenario"])') + ") -> override_primary_scenario (" + _em_line("override_primary_scenario=primary_scen") + ")", "读取决定 A8 主成本场景（锁定 'base'）用于主净盈亏与场景汇总")
        nonrule("ledger_id", "非规则标签回显：build_a8 读取后仅写 res['ledger_id']（experiment_matrix.py:" + str(_src_line_no("experiment_matrix.py", 'res["ledger_id"] = a8p["ledger_id"]')) + "），不进入信号/仓位/计价")
        for k in ("signal_grid_rule", "fill_rule", "funding_cf_rule"):
            nonrule(k, "长公式文本说明串未读取（0 处）；规则由 build_a8 代码实现")
    elif cid == "A9":
        for k, needle in (("N", 'n = int(params["N"])'), ("K", 'k = int(params["K"])'), ("vol_lookback", 'vlb = int(params["vol_lookback"])'), ("vol_ratio_min", 'vmin = float(params["vol_ratio_min"])'), ("cooldown_bars", 'cd = int(params["cooldown_bars"])')):
            wire(k, "generate_a9_signals: " + needle + " (" + _cs_line(needle) + ")；build_a9 传 a9p (" + _em_line("events, sigs = cs.generate_a9_signals(rows15, sym, a9p)") + ")", "读取决定 A9 假突破信号规则参数 " + k)
        wire("H_exit_bars", "_simulate_a9_reversal_position: a9p['H_exit_bars'] (" + _em_line('a9p["H_exit_bars"]') + ")", "读取决定时间出场 bar 数 H_exit_bars")
        wire("stop_buffer_bps", "_simulate_a9_reversal_position: a9p['stop_buffer_bps'] (" + _em_line('a9p["stop_buffer_bps"]') + ")", "读取决定突破极值外止损缓冲 bps")
        wire("min_stop_dist_bps", "_simulate_a9_reversal_position: a9p['min_stop_dist_bps'] (" + _em_line('a9p["min_stop_dist_bps"]') + ")", "读取决定最小止损距离比例下限 bps")
        wire("equity_ref", "_simulate_a9_reversal_position: a9p['equity_ref'] (" + _em_line('a9p["equity_ref"]', 1) + ")", "读取作为风险预算参考权益 equity_ref")
        wire("risk_pct", "_simulate_a9_reversal_position: a9p['risk_pct'] (" + _em_line('a9p["risk_pct"]', 1) + ")", "读取决定单笔风险百分比 risk_amt = equity_ref * risk_pct")
        wire("max_notional_usdt", "_simulate_a9_reversal_position: a9p['max_notional_usdt'] (" + _em_line('a9p["max_notional_usdt"]', 1) + ")", "读取决定单笔名义本金上限（币单位量纲）")
        wire("leverage_ref", "_simulate_a9_reversal_position extra leverage_ref (" + _em_line('"leverage_ref": float(a9p["leverage_ref"])' ) + ")", "读取经 extra 决定保证金 margin_usdt")
        wire("atr_pct_lookback_bars", "_simulate_a9_reversal_position: a9p['atr_pct_lookback_bars'] (" + _em_line('a9p["atr_pct_lookback_bars"]') + ")", "读取决定描述列 atr_pct_rank 回看窗口（不进信号过滤）")
        alias("notional_usdt_cap_ref", "max_notional_usdt", "A9 参考别名：实际生效名义上限键为 max_notional_usdt（_simulate_a9_reversal_position 读 a9p['max_notional_usdt']）")
        nonrule("risk_budget_rule", "长公式文本说明串未按键参与计算；qty 公式由 equity_ref/risk_pct/max_notional_usdt 与 stop_dist 代码实现（文本 /entry_price 笔误仅在 locked_prereg_note_aliases 说明，原文不改）")
        nonrule("atr_pct_quantile", "预注册非规则说明键（锁定值 0.5）：未按键读取（0 处），不参与信号过滤、分位过滤、仓位计算或任何输出过滤")

    return spec


def build_param_wiring_audit(cid: str, prereg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """生成指定候选的参数接线审计（元数据真实性版）：
    - rule_parameters 列出该候选 prereg candidate_definitions 下全部叶级键（含嵌套子键），每条 status 精确标为
      WIRED / V2_PREREG_SOURCED_CROSS_CHECKED / NON_RULE_METADATA / REFERENCE_ALIAS，绝无默认 WIRED 分支；
    - WIRED 仅当代码确实从该 prereg 键路径读取并影响规则/计价/核验时使用，code_reader 给出真实表达式与实测 file.py:行号；
    - 非规则/标签/未读键标 NON_RULE_METADATA 且 code_reader 为空、reason_note 给出未读原因或真实来源/回显位置；
    - 别名键标 REFERENCE_ALIAS 并写入 reference_alias_keys 指向真实生效键。
    """
    if prereg is None:
        if "prereg" not in _PREREG_AUDIT_CACHE:
            _PREREG_AUDIT_CACHE["prereg"] = _load_json(PREREG_DEFAULT)
        prereg = _PREREG_AUDIT_CACHE["prereg"]
    cid_def = prereg["candidate_definitions"][cid]
    prefix = f"candidate_definitions.{cid}"
    spec = _build_param_wiring_spec(cid)
    leaves = _flatten_prereg_leaf_keys(cid_def)
    if set(spec.keys()) != set(leaves) or len(spec) != len(leaves):
        raise RuntimeError(f"PARAM_WIRING_SPEC_COVERAGE_MISMATCH for {cid}: missing={sorted(set(leaves) - set(spec))} extra={sorted(set(spec) - set(leaves))}")

    rule_parameters: list[dict[str, Any]] = []
    for rel in leaves:
        kpath = f"{prefix}.{rel}"
        st, reader, note, eff_rel = spec[rel]
        entry: dict[str, Any] = {
            "prereg_key_path": kpath,
            "value_from_prereg": _prereg_value_at_path(prereg, kpath),
            "status": st,
            "code_reader": reader if st in ("WIRED", "V2_PREREG_SOURCED_CROSS_CHECKED") else "",
            "reason_note": note,
        }
        if st == "REFERENCE_ALIAS" and eff_rel is not None:
            entry["effective_prereg_key"] = f"{prefix}.{eff_rel}"
        rule_parameters.append(entry)

    reference_alias_keys: dict[str, Any] = {}
    non_rule_keys: list[str] = []
    non_rule_notes: dict[str, str] = {}
    status_label_keys: list[str] = []
    formula_text_keys: list[str] = []
    status_counts = {s: 0 for s in _AUDIT_STATUSES}
    for e in rule_parameters:
        st = e["status"]
        status_counts[st] += 1
        kp = e["prereg_key_path"]
        if st == "REFERENCE_ALIAS":
            eff = e["effective_prereg_key"]
            av, ev = e["value_from_prereg"], _prereg_value_at_path(prereg, eff)
            reference_alias_keys[kp] = {
                "effective_prereg_key": eff, "effective_value": ev, "alias_value": av,
                "status": "REFERENCE_ALIAS_SAME_VALUE_UNUSED_BY_CODE" if av == ev else "REFERENCE_ALIAS_VALUE_DIFFERS_EFFECTIVE_KEY_GOVERNS",
                "note": e["reason_note"],
            }
        elif st == "NON_RULE_METADATA":
            non_rule_keys.append(kp)
            non_rule_notes[kp] = e["reason_note"]
            if isinstance(e["value_from_prereg"], str) and (len(e["value_from_prereg"]) > 45 or kp.split(".")[-1] in _TEXT_FORMULA_PREREG_KEYS):
                formula_text_keys.append(kp)
            if kp.split(".")[-1] in ("status", "confirmatory_status", "v2_member", "profile", "primary_mode", "ledger_id", "fee_tier", "candidate_profile_label"):
                status_label_keys.append(kp)

    extra: dict[str, Any] = {}
    if cid == "A9":
        per_val, per_src = resolve_a9_atr_period(a9p=cid_def, prereg=prereg)
        extra["cross_candidate_param_sources"] = [{
            "param_role": "A9 ATR 周期（ctx.atr15_cached 周期参数，非 candidate_definitions.A9 自有叶键）",
            "prereg_key_path_of_consumer": None,
            "resolved_param_source_key": per_src, "resolved_value": per_val,
            "code_reader": "resolve_a9_atr_period (" + _em_line('prereg["candidate_definitions"]["A3"]["atr_period"]') + ")；_simulate_a9_reversal_position (" + _em_line("atr_period_resolved, _atr_period_src = resolve_a9_atr_period(a9p, ctx.prereg)") + ") -> ctx.atr15_cached(sym, atr_period_resolved)",
            "note": "锁定 A9 prereg 无自有数值 atr_period 键（不虚构该键为 WIRED）；正式运行回退共享锁定键 candidate_definitions.A3.atr_period=14，显式 A9.atr_period 覆盖在测试中验证。",
        }]

    return {
        "candidate_id": cid,
        "prereg_sha256": prereg.get("prereg_sha256"),
        "rule_parameters": rule_parameters,
        "status_counts": status_counts,
        "rule_formula_text_keys_not_numeric_params": formula_text_keys,
        "non_rule_metadata_keys": non_rule_keys,
        "non_rule_metadata_key_notes": non_rule_notes,
        "status_label_metadata_keys": status_label_keys,
        "reference_alias_keys": reference_alias_keys,
        **extra,
        "locked_prereg_note_aliases": {
            "pool_gate_status_label": f"locked prereg universe.pool_gate_rule_detail 文本写作 PRE_MANIFEST_UNOBSERVED_ADMITTED；代码 _pool_info 与 trades CSV 统一标签为 {PRE_MANIFEST_POOL_GATE_LABEL}（同一放行不回填语义，别名对应，prereg 原文不动）。",
            "A9_risk_budget_rule_text": "locked prereg A9 risk_budget_rule 字符串中的 /entry_price 量纲位置为文本笔误，代码实际 qty = min(max_notional_usdt/entry_price, (equity_ref*risk_pct)/stop_dist) 两个币单位项取小；locked 字符串保持原字节不改。",
        },
        "code_line_reference_basis": "code_reader 中 file.py:行号 由 _src_loc 在生成时按精确代码片段 needle 在当前磁盘源码 scripts/analysis/opt20270101/ 下实测定位（行号不手填、随代码修订自动同步）；每个 WIRED 条目至少一个引用行含对应叶键名，并由测试逐条回读源码行验证。",
    }


def safe_execute_candidate(
    base_dir: Path | str,
    run_id: str,
    builder_fn: Callable[[], tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]],
    overwrite_stats: dict[str, int] | None = None,
) -> tuple[Path, dict[str, Any]]:
    """安全执行单个候选：先排他 mkdir（重复则抛 FileExistsError 且已有目录字节 0 改动）；失败保留目录并写 FAILED_RUN.json。"""
    try:
        rd = create_new_run_dir(base_dir, run_id)
    except FileExistsError:
        if overwrite_stats is not None:
            overwrite_stats["overwrite_attempts_refused"] = overwrite_stats.get("overwrite_attempts_refused", 0) + 1
        raise
    try:
        result_obj, trade_rows, skipped_rows, extra_csv = builder_fn()
        result_obj = dict(result_obj)
        result_obj["run_id"] = run_id
        # 落盘前统一附加可从 CSV 独立核对的行口径元数据（保证 summary 中 result_json_sha256 与磁盘一致）
        result_obj["trades_csv_row_n"] = len(trade_rows)
        t_p_true = sum(1 for r in trade_rows if r.get("pool_at_entry") in (True, "True"))
        t_p_false = sum(1 for r in trade_rows if r.get("pool_at_entry") in (False, "False"))
        t_pre = sum(1 for r in trade_rows if str(r.get("pool_version") or "") == "NO_MANIFEST_SEGMENT_YET")
        t_known_false = sum(1 for r in trade_rows if str(r.get("pool_version") or "") not in ("", "NO_MANIFEST_SEGMENT_YET") and r.get("pool_at_entry") in (False, "False"))
        result_obj["pool_row_counts"] = {
            "pool_at_entry_true_n": t_p_true, "pool_at_entry_false_n": t_p_false,
            "pre_manifest_admitted_n": t_pre, "known_segment_pool_at_entry_false_n": t_known_false,
            "basis": ("trades.csv row count (A4 = leg rows across both arms)" if result_obj.get("candidate_id") == "A4" else "trades.csv row count"),
        }
        rc_row_n = sum(1 for r in trade_rows if r.get("right_censored") in (True, "True"))
        result_obj["right_censored_cost_rule"] = {
            "admin_mtm_price_haircut": "10bps (price * (1 - 0.001) LONG / (1 + 0.001) SHORT)",
            "right_censored_row_n": rc_row_n,
            "row_basis": ("trades.csv leg rows across all arms" if result_obj.get("candidate_id") == "A4" else "trades.csv rows"),
            "disclosure_zh": "行政 MTM 价格已含 10bps 折让（1∓0.001），成本场景重定价另加退出 fee+slippage，属保守叠加假设（压低净额、方向保守）；为保持锁定后不改数值公式，仅披露不调整。",
            "disclosure_en": "Admin MTM price already includes a 10bps haircut; cost-scenario repricing adds exit fee+slippage on top (conservative stacking that biases net downward). Formula unchanged post-lock.",
        }
        cid_meta = str(result_obj.get("candidate_id") or "")
        if cid_meta in {f"A{i}" for i in range(10)}:
            pwa = build_param_wiring_audit(cid_meta)
            result_obj["param_wiring_audit"] = pwa
            result_obj["non_rule_metadata_keys"] = list(pwa["non_rule_metadata_keys"])
        result_obj["run_dir"] = str(rd).replace("\\", "/")
        rb = write_candidate_run_files(rd, result_obj, trade_rows, skipped_rows, extra_csv)
        return rd, rb
    except BaseException as exc:
        # 失败目录保留在磁盘；FAILED_RUN.json 仅在不存在时以 "x" 排他写入，绝不覆盖任何文件
        marker = Path(rd) / "FAILED_RUN.json"
        if not marker.exists():
            try:
                _write_json_x(marker, {
                    "status": "FAIL", "run_id": run_id, "run_dir": str(rd).replace("\\", "/"),
                    "failed_at_utc": now_utc_iso(),
                    "exception_type": type(exc).__name__,
                    "error_message": str(exc)[:2000],
                    "reason_code": "CANDIDATE_RUN_FAILED_DIRECTORY_RETAINED_NO_OVERWRITE",
                    "traceback_tail": traceback.format_exc()[-4000:],
                    "strategy_verdict": "NO_GO", "live_permission": "NO_GO",
                })
            except FileExistsError:
                sys.stderr.write(f"[experiment_matrix] concurrent FAILED_RUN.json retained without overwrite: {marker}\n")
        raise


def load_and_verify_matrix_prereg(
    prereg_path: Path | str,
    *,
    receipt_path: Path | str | None = None,
    allow_unlocked_test_prereg: bool = False,
) -> tuple[dict[str, Any], str]:
    """在任何 run 目录创建前核验 canonical hash 与 lock receipt；失败抛 ``PREREG_HASH_MISMATCH``。"""
    p = Path(prereg_path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    raw = p.read_bytes()
    prereg = json.loads(raw.decode("utf-8"))
    try:
        verify_prereg_dict(prereg)
    except CostPreregMismatchError:
        raise
    except Exception as exc:
        raise CostPreregMismatchError(f"PREREG_HASH_MISMATCH: {exc}") from exc
    if not allow_unlocked_test_prereg:
        rp = Path(receipt_path) if receipt_path is not None else (p.parent / "prereg_lock_receipt.json")
        if not rp.is_file():
            raise CostPreregMismatchError(f"PREREG_HASH_MISMATCH: lock receipt missing: {rp}")
        receipt = _load_json(rp)
        fsha = hashlib.sha256(raw).hexdigest()
        if (
            receipt.get("prereg_sha256") != prereg.get("prereg_sha256")
            or receipt.get("prereg_file_sha256") != fsha
            or receipt.get("locked_at_utc") != prereg.get("locked_at_utc")
            or receipt.get("verification_recompute_ok") is not True
        ):
            raise CostPreregMismatchError(
                "PREREG_HASH_MISMATCH: prereg lock receipt sha/file_sha/locked_at mismatch with prereg file"
            )
    return prereg, hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# Numeric helpers / funding / cost scenario repricing / pool helpers
# ---------------------------------------------------------------------------

def _bt_ts(b: Mapping[str, Any]) -> int:
    return int(b["t"] if "t" in b else b["timestamp"])


def _side_sign(side: str) -> float:
    return 1.0 if str(side).upper() == "LONG" else -1.0


def _gross(side: str, entry: float, exit_p: float, qty: float) -> float:
    return (exit_p - entry) * qty if side == "LONG" else (entry - exit_p) * qty


PRE_MANIFEST_POOL_GATE_LABEL = "PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL"


def _pool_gate_status_label(p_in: bool, pv_in: str) -> str:
    if pv_in == "NO_MANIFEST_SEGMENT_YET":
        # 与 locked prereg pool_gate_rule_detail 中 PRE_MANIFEST_UNOBSERVED_ADMITTED 同一语义（代码统一标签加 _NO_BACKFILL 后缀，prereg 原文不改）
        return PRE_MANIFEST_POOL_GATE_LABEL
    return "IN_KNOWN_MANIFEST_POOL" if p_in else "OUT_OF_KNOWN_MANIFEST_POOL"


def _pool_info(pool: ph.PITPool, symbol: str, entry_ts: int, exit_ts: int, pool_gate_mode: str) -> dict[str, Any]:
    s_set, pv, msha, seg_start = pool.pool_members_at(entry_ts)
    known_seg = pv != "NO_MANIFEST_SEGMENT_YET"
    in_entry = symbol in s_set
    out_set, pv_out, _, _ = pool.pool_members_at(exit_ts)
    in_exit = symbol in out_set
    if known_seg:
        gate_ok = in_entry
        gate_status = "IN_KNOWN_MANIFEST_POOL" if gate_ok else "OUT_OF_KNOWN_MANIFEST_POOL"
    else:
        # 预第一 manifest 时段：池子未观测，绝不回填今天的池子；放行并显式记录（prereg 已锁规则）
        gate_ok = pool_gate_mode != "STRICT_EXCLUDE_ALL_PRE_MANIFEST"
        gate_status = "PRE_MANIFEST_UNOBSERVED_ADMITTED_NO_BACKFILL" if gate_ok else "PRE_MANIFEST_EXCLUDED_EMPTY_POOL"
    return {
        "pool_at_entry": bool(in_entry), "pool_at_exit": bool(in_exit),
        "pool_version": pv or "NO_MANIFEST_SEGMENT_YET", "pool_version_exit": pv_out or "NO_MANIFEST_SEGMENT_YET",
        "pool_manifest_sha256": msha, "pool_gate_ok": gate_ok,
        "pool_gate_status": (_pool_gate_status_label(in_entry, pv or "NO_MANIFEST_SEGMENT_YET") if known_seg else gate_status),
        "segment_start_ts": seg_start,
    }


def _funding_schedule(f_rows: Sequence[Mapping[str, Any]], median_interval_s: float | None) -> dict[str, Any]:
    ts_list = sorted(int(r["funding_time_s"]) for r in f_rows)
    med = float(median_interval_s) if median_interval_s else 28800.0
    if med <= 0:
        med = 28800.0
    return {"ts_list": ts_list, "median_interval_s": med}


def funding_overlay_for_holding(
    side: str,
    qty: float,
    entry_price: float,
    entry_t: int,
    exit_t: int,
    sched: Mapping[str, Any],
    price_ref_override: float | None = None,
) -> dict[str, Any]:
    """五态资金费覆盖（MEASURED_OK / STRESS_BOUND_OK / NOT_APPLICABLE_PROVEN / UNKNOWN / NOT_RECORDED）。

    - 缺失或覆盖不完整 → ``UNKNOWN`` 且 ``funding_cashflow=None``（绝不把缺失填 0）；
    - 完整调度证明 ``(entry_t, exit_t]`` 内 0 次结算 → ``NOT_APPLICABLE_PROVEN`` 且真实现金流 ``0.0``；
    - 完整覆盖且 >=1 次结算 → ``MEASURED_OK``，现金流按 ``-sign*qty*price_ref*rate`` 求和。
    """
    ts_list = sched["ts_list"]
    med = float(sched["median_interval_s"])
    # 调度完整性证明：entry_t 前最近一次结算与 exit_t 后最近一次结算都存在，且窗口前后相邻结算间隔 <= 1.5*med
    i0 = bisect.bisect_left(ts_list, entry_t)  # first >= entry_t
    prev_idx = i0 - 1
    if prev_idx < 0:
        return {"funding_status": "UNKNOWN", "funding_cashflow": None, "funding_settlement_count": None, "reason_code": "NO_SETTLEMENT_AT_OR_BEFORE_ENTRY_TO_PROVE_SCHEDULE"}
    next_idx = bisect.bisect_right(ts_list, exit_t)
    if next_idx >= len(ts_list):
        return {"funding_status": "UNKNOWN", "funding_cashflow": None, "funding_settlement_count": None, "reason_code": "NO_SETTLEMENT_AFTER_EXIT_TO_PROVE_SCHEDULE"}
    # check interior gap around and inside window
    check_lo = max(0, prev_idx)
    check_hi = min(len(ts_list) - 1, next_idx)
    for k in range(check_lo, check_hi):
        if ts_list[k + 1] - ts_list[k] > 1.5 * med + 1:
            return {"funding_status": "UNKNOWN", "funding_cashflow": None, "funding_settlement_count": None, "reason_code": "FUNDING_SCHEDULE_GAP_EXCEEDS_1P5_MEDIAN_INTERVAL"}
    # settlements strictly after entry_t and <= exit_t (Task 3 inclusion rule entry < t <= exit)
    lo = bisect.bisect_right(ts_list, entry_t)
    hi = bisect.bisect_right(ts_list, exit_t)
    idxs = list(range(lo, hi))
    rows_by_ts = sched.get("row_by_ts") or {}
    cf = 0.0
    used_prices = 0
    for k in idxs:
        t_s = ts_list[k]
        row = rows_by_ts.get(t_s)
        if row is None or row.get("funding_rate") is None:
            return {"funding_status": "UNKNOWN", "funding_cashflow": None, "funding_settlement_count": None, "reason_code": "SETTLEMENT_ROW_OR_RATE_MISSING"}
        mp = price_ref_override if price_ref_override is not None else row.get("mark_price_if_present")
        pref = float(mp) if mp is not None and float(mp) > 0 else float(entry_price)
        if mp is None or float(mp) <= 0:
            used_prices += 1
        cf += cs.funding_cashflow_usdt(side, qty, pref, float(row["funding_rate"]))
    if not idxs:
        return {"funding_status": "NOT_APPLICABLE_PROVEN", "funding_cashflow": 0.0, "funding_settlement_count": 0, "reason_code": "PROVEN_ZERO_SETTLEMENTS_IN_HOLDING_INTERVAL"}
    return {"funding_status": "MEASURED_OK", "funding_cashflow": cf, "funding_settlement_count": len(idxs), "reason_code": "ALL_SETTLEMENTS_MEASURED_PUBLIC_HISTORICAL" + (";MARK_PRICE_FALLBACK_USED" if used_prices else "")}


def _make_funding_sched(rows_by_ts_or_list: Any, median_interval_s: float | None) -> dict[str, Any]:
    if isinstance(rows_by_ts_or_list, Mapping):
        row_map = {int(k): v for k, v in rows_by_ts_or_list.items()}
        ts_list = sorted(row_map)
        return {"ts_list": ts_list, "median_interval_s": median_interval_s or 28800.0, "row_by_ts": row_map}
    ts_list = sorted(int(r["funding_time_s"]) for r in rows_by_ts_or_list)
    row_map = {int(r["funding_time_s"]): r for r in rows_by_ts_or_list}
    return {"ts_list": ts_list, "median_interval_s": median_interval_s or 28800.0, "row_by_ts": row_map}


def reprice_legs_cost_scenarios(
    *,
    side: str,
    entry_price: float,
    qty: float,
    exit_legs: Sequence[tuple[float, float, str]],
    scenario_specs: Mapping[str, Mapping[str, Any]],
    sym_slip_bps: Mapping[str, float],
    stop_gap_stress_net: float | None = None,
) -> dict[str, dict[str, Any]]:
    """对固定入场/固定出场腿按 Task 3 四成本场景逐项重定价（``MODELLED_NOT_OBSERVED``）。

    ``exit_legs`` 元素为 ``(q_leg, p_leg_base, reason)``，未平残余以 MTM 腿列入（``reason='ADMIN_PRE_V2_CUTOFF_MTM'``），
    ``sum(q_leg) == qty`` 时 base 场景毛盈亏精确等于 ``_gross(entry_price, weighted_exit_price, qty)``。
    返回每个场景 ``{gross, fees, slippage_total, spread_cost, impact_cost, entry_fee, exit_fee, entry_slippage, exit_slippage, net, net_ex_slip_fee_bridge_check}``。
    """
    out: dict[str, dict[str, Any]] = {}
    for name, spec in scenario_specs.items():
        fee_bps = float(spec.get("fee_bps_per_side", 5.0))
        if spec.get("slippage_mode") == "fixed":
            slip_bps = float(spec.get("slippage_bps_per_side", 5.0))
        else:
            q = float(spec.get("quantile", 0.9))
            mult = float(spec.get("slippage_multiplier", 1.0))
            base_q_bps = sym_slip_bps["P75"] if abs(q - 0.75) < 1e-9 else sym_slip_bps["P90"]
            slip_bps = mult * base_q_bps
        spread_bps = float(spec.get("spread_bps_per_side", 0.0))
        impact_bps = float(spec.get("impact_bps_per_side", 0.0))
        gap_bps = float(spec.get("stop_gap_extra_slippage_bps", 0.0))

        entry_notional = entry_price * qty
        entry_fee = entry_notional * fee_bps / 1e4
        entry_slip = entry_notional * slip_bps / 1e4
        entry_spread = entry_notional * spread_bps / 1e4
        entry_impact = entry_notional * impact_bps / 1e4

        gross_sum = 0.0
        exit_fee = exit_slip = exit_spread = exit_impact = 0.0
        for q_leg, p_base, reason in exit_legs:
            is_stop = reason in ("INITIAL_STOP_HIT", "BREAKEVEN_STOP_HIT", "INITIAL_STOP_HIT_GAP_STRESS")
            p_scen = float(p_base)
            if is_stop and gap_bps > 0.0 and reason != "ADMIN_PRE_V2_CUTOFF_MTM":
                p_scen = p_base * (1.0 - gap_bps / 1e4) if side == "LONG" else p_base * (1.0 + gap_bps / 1e4)
            q_leg = float(q_leg)
            gross_sum += _gross(side, entry_price, p_scen, q_leg)
            n_leg = abs(q_leg * p_scen)
            exit_fee += n_leg * fee_bps / 1e4
            exit_slip += n_leg * slip_bps / 1e4
            exit_spread += n_leg * spread_bps / 1e4
            exit_impact += n_leg * impact_bps / 1e4
        fees_total = entry_fee + exit_fee
        slip_total = entry_slip + exit_slip + entry_spread + exit_spread + entry_impact + exit_impact
        net = gross_sum - fees_total - slip_total
        out[name] = {
            "gross": gross_sum, "fees": fees_total, "slippage_total": slip_total,
            "spread_cost": entry_spread + exit_spread, "impact_cost": entry_impact + exit_impact,
            "entry_fee": entry_fee, "exit_fee": exit_fee, "entry_slippage": entry_slip, "exit_slippage": exit_slip,
            "net": net, "slippage_bps_applied": slip_bps,
            "net_incl_funding_none": net,
        }
    if stop_gap_stress_net is not None:
        out["gap_open_stress"] = {"net": float(stop_gap_stress_net)}
    return out


def _mean_or_none(xs: Sequence[float]) -> float | None:
    return (sum(xs) / len(xs)) if xs else None


def _cost_scenarios_summary_from_rows(rows: Sequence[Mapping[str, Any]], primary_scenario: str, fee_tier: str = "UNKNOWN") -> dict[str, Any]:
    col_map = {
        "base": "cost_base_net", "P75": "cost_P75_net", "P90": "cost_P90_net",
        "severe_stress": "cost_severe_stress_net", "gap_open_stress": "cost_gap_net",
    }
    out: dict[str, Any] = {}
    for scen in ("base", "P75", "P90", "severe_stress"):
        col = col_map[scen]
        # group by position_id summing rows (generic multi-row support)
        by_pid: dict[str, float] = defaultdict(float)
        pid_has: dict[str, bool] = defaultdict(bool)
        for r in rows:
            pid = str(r.get("position_id", ""))
            v = r.get(col)
            if v is None or v == "":
                continue
            fv = float(v)
            by_pid[pid] += fv
            pid_has[pid] = True
        vals = [by_pid[pid] for pid in sorted(pid_has) if pid_has[pid]]
        out[scen] = {
            "net_mean": _mean_or_none(vals), "net_sum": (sum(vals) if vals else None),
            "n_positions": len(vals), "fee_tier": fee_tier,
            "is_primary_cost_scenario": (scen == primary_scenario),
        }
    # gap open stress mean summary also attached separately for matrix CSV column
    gap_vals_by_pid: dict[str, float] = defaultdict(float)
    gap_has: dict[str, bool] = defaultdict(bool)
    for r in rows:
        v = r.get("cost_gap_net")
        if v is not None and v != "":
            gap_vals_by_pid[str(r.get("position_id", ""))] += float(v)
            gap_has[str(r.get("position_id", ""))] = True
    gvals = [gap_vals_by_pid[k] for k in sorted(gap_vals_by_pid) if gap_has[k]]
    out["gap_open_stress"] = {"net_mean": _mean_or_none(gvals), "net_sum": (sum(gvals) if gvals else None), "n_positions": len(gvals), "fee_tier": fee_tier, "note": "open-gap-through-stop / fill_assumption stress variant net; None when not applicable"}
    return out


def _scenario_specs_from_task3(cost_prereg: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {k: dict(cost_prereg["cost_scenarios"]["scenarios"][k]) for k in ("base", "P75", "P90", "severe_stress")}


# ---------------------------------------------------------------------------
# Shared simulation context
# ---------------------------------------------------------------------------

class _Context:
    def __init__(self, root: Path, prereg: Mapping[str, Any]) -> None:
        self.root = Path(root)
        self.prereg = prereg
        self.bars_doc = _load_json(self.root / prereg["data"]["bars_cache_path"])
        self.funding_doc = _load_json(self.root / prereg["data"]["funding_cache_path"])
        self.bars15: dict[str, list[dict[str, Any]]] = {s: sorted(rows, key=lambda b: b["t"]) for s, rows in self.bars_doc["bars_15m"].items()}
        self.bars1h: dict[str, list[dict[str, Any]]] = {s: sorted(rows, key=lambda b: b["t"]) for s, rows in self.bars_doc["bars_1h"].items()}
        # hard pre-v2 assertion on all cached bars used
        for s, rows in self.bars15.items():
            assert all(b["t"] + 900 <= V2_START_TS for b in rows), f"15m boundary violated {s}"
        for s, rows in self.bars1h.items():
            assert all(b["t"] + 3600 <= V2_START_TS for b in rows), f"1h boundary violated {s}"
        self.t15 = {s: [b["t"] for b in rows] for s, rows in self.bars15.items()}
        self.t1h = {s: [b["t"] for b in rows] for s, rows in self.bars1h.items()}
        self.btc15 = self.bars15["BTCUSDT"]
        self.btc1h = self.bars1h["BTCUSDT"]
        self.pool = ph.PITPool(_load_json(self.root / prereg["universe"]["pit_universe_manifest_path"])["pool_intervals"])
        self.cost_prereg = _load_json(self.root / prereg["execution"]["task3_cost_scenarios_prereg_path"])
        assert canonical_sha256({k: v for k, v in self.cost_prereg.items() if k not in ("prereg_sha256", "locked_at_unix")}) == self.cost_prereg["prereg_sha256"]
        assert self.cost_prereg["prereg_sha256"] == prereg["execution"]["task3_cost_scenarios_prereg_sha256"]
        self.scen_specs = _scenario_specs_from_task3(self.cost_prereg)
        self.slip_map = prereg["execution"]["slippage_proxy_per_symbol_bps"]
        self.pooled_p75 = statistics.median(self.slip_map["P75"].values())
        self.pooled_p90 = statistics.median(self.slip_map["P90"].values())
        self.max_bar_open_read = 0
        self.v2_violations = 0
        self.time_splits = prereg["time_splits"]
        self.lockbox_entry_end = int(self.time_splits["lockbox"]["end_ts"])
        self.n_boot = int(prereg["bootstrap"]["n_boot"])
        self.min_n_blocks_ref = int(prereg["bootstrap"]["min_n_blocks_reference"])
        self.mde_max_ref = float(prereg["bootstrap"]["mde_max_reference"])

    def touch_bar(self, t: int, interval_s: int) -> None:
        if t >= V2_START_TS or t + interval_s > V2_START_TS:
            self.v2_violations += 1
            raise AssertionError(f"V2 OOS BAR VIOLATION: bar open {t} interval {interval_s}")
        if t > self.max_bar_open_read:
            self.max_bar_open_read = int(t)

    def sym_slip(self, symbol: str) -> dict[str, float]:
        p75 = self.slip_map["P75"].get(symbol, self.pooled_p75)
        p90 = self.slip_map["P90"].get(symbol, self.pooled_p90)
        return {"P75": float(p75), "P90": float(p90), "base": 5.0}

    def fill_bar_idx_15m(self, symbol: str, fill_ts: int) -> int | None:
        rows = self.bars15.get(symbol) or []
        ts_list = self.t15.get(symbol) or []
        i = bisect.bisect_left(ts_list, fill_ts)
        if i >= len(rows) or rows[i]["t"] != fill_ts:
            return None
        self.touch_bar(rows[i]["t"], 900)
        return i

    def sym_slip_scen_for(self, symbol: str) -> dict[str, float]:
        return self.sym_slip(symbol)

    def funding_sched_for(self, symbol: str) -> dict[str, Any]:
        cov = self.funding_doc["symbol_coverage"].get(symbol) or {}
        rows = self.funding_doc["funding_by_symbol"].get(symbol) or []
        return _make_funding_sched(rows, cov.get("median_interval_s"))

    def atr15_cached(self, symbol: str, period: int = 14) -> list[float | None]:
        key = (symbol, int(period))
        if not hasattr(self, "_atr15_cache"):
            self._atr15_cache: dict[tuple[str, int], list[float | None]] = {}
        if key not in self._atr15_cache:
            self._atr15_cache[key] = ph.atr_series(self.bars15[symbol], period=int(period))
        return self._atr15_cache[key]

    def atr1h_cached(self, symbol: str, period: int = 14) -> list[float | None]:
        key = (symbol, int(period))
        if not hasattr(self, "_atr1h_cache"):
            self._atr1h_cache: dict[tuple[str, int], list[float | None]] = {}
        if key not in self._atr1h_cache:
            self._atr1h_cache[key] = ph.atr_series(self.bars1h[symbol], period=int(period))
        return self._atr1h_cache[key]

    def regime_rows_1h(self) -> list[dict[str, Any]]:
        if not hasattr(self, "_regime_rows"):
            self._regime_rows = cs.compute_btc_regime_series(self.btc1h, self.prereg["candidate_definitions"]["A1"])
        return self._regime_rows

    def regime_at_decision(self, decision_ts: int) -> str | None:
        lbl, _feat = cs.regime_label_at_decision(self.regime_rows_1h(), decision_ts, 3600)
        return lbl

    def pool_entry_flags(self, symbol: str, entry_ts: int) -> tuple[bool, str, str]:
        s_set, pv, _m, _st = self.pool.pool_members_at(entry_ts)
        pv_s = pv or "NO_MANIFEST_SEGMENT_YET"
        return (symbol in s_set, pv_s, _pool_gate_status_label(symbol in s_set, pv_s))


def _base_result(cid: str, prereg: Mapping[str, Any], prereg_file_sha: str) -> dict[str, Any]:
    return {
        "candidate_id": cid,
        "schema_version": "task4-candidate-result-v1",
        "evaluation_scope": "EXPLORATORY_PRE_V2_NOT_CONFIRMATORY",
        "strategy_verdict": "NO_GO",
        "live_permission": "NO_GO",
        "prereg_sha256": prereg["prereg_sha256"],
        "prereg_hash": prereg["prereg_sha256"],
        "prereg_locked_at_utc": prereg["locked_at_utc"],
        "prereg_file_sha256": prereg_file_sha,
        "created_at_utc": now_utc_iso(),
        "status": "NOT_ESTABLISHED",
        "confirmatory_status": "NOT_RUN",
        "execution_status": "PASS",
        "execution_integrity_status": "PASS",
        "status_semantics": "execution_integrity_status/execution_status = ENGINEERING_AND_CONTROL_COMPLETENESS_ONLY_NOT_STRATEGY_EDGE_PASS; status/strategy_edge_status = exploratory economic edge label",
        "fee_tier": "UNKNOWN",
        "metrics": None,
        "n_positions": 0,
        "n_skipped": 0,
        "intention_denominator_n": 0,
        "experiment_max_bar_open_ts": None,
        "v2_oos_bar_violation_count": 0,
        "parameter_tuning_performed": False,
        "parameter_search_count": 0,
        "fit_required": False,
        "parameter_provenance": "EX_ANTE_LOCKED_BEFORE_MATRIX_RUN_NOT_FITTED_ON_DATA",
    }


def _attach_metrics_and_counts(
    ctx: _Context,
    res: dict[str, Any],
    cid: str,
    trade_rows: list[dict[str, Any]],
    skipped_rows: list[dict[str, Any]],
    *,
    rows_for_primary_metrics: Sequence[Mapping[str, Any]] | None = None,
) -> None:
    seed = int(ctx.prereg["bootstrap"]["candidate_seeds"][cid])
    mrows = list(rows_for_primary_metrics) if rows_for_primary_metrics is not None else trade_rows
    derived = compute_all_derived_metrics(
        mrows, n_boot=ctx.n_boot, seed=seed,
        min_n_blocks_reference=ctx.min_n_blocks_ref, mde_max_reference=ctx.mde_max_ref,
        time_splits=ctx.time_splits,
    )
    metrics = derived["metrics"]
    res["metrics"] = metrics
    res["folds"] = derived["folds"]
    res["folds_sign_flip_flag"] = derived["folds"]["folds_sign_flip_flag"]
    res["fold_sign_warning"] = derived["folds"].get("fold_sign_warning")
    res["fold_time_splits"] = {k: {"start_ts": int(ctx.time_splits[k]["start_ts"]), "end_ts": int(ctx.time_splits[k]["end_ts"])} for k in ("train", "val", "lockbox")}
    res["p_raw"] = metrics.get("p_raw")
    res["fragility_sensitivity_diagnostic_only"] = derived["fragility_sensitivity_diagnostic_only"]
    res["metrics_computation_params"] = {
        "n_boot": ctx.n_boot, "seed": seed, "min_n_blocks_reference": ctx.min_n_blocks_ref,
        "mde_max_reference": ctx.mde_max_ref, "primary_metrics_rows_basis": ("filtered_primary_arm" if rows_for_primary_metrics is not None else "all_trades_csv_rows"),
    }
    # power status -> strategy edge status (never strategy PASS)
    edge_status = "UNDERPOWERED" if metrics["power_reference_status"] == "UNDERPOWERED" else "NOT_ESTABLISHED"
    res["status"] = edge_status
    res["strategy_edge_status"] = edge_status
    res["power_reference_status"] = metrics["power_reference_status"]
    res["n_positions"] = int(metrics["n_positions"])
    res["n_skipped"] = len(skipped_rows)
    hist = dict(sorted(Counter(str(r.get("reason_code") or "") for r in skipped_rows).items()))
    unique_pids = len({str(r["position_id"]) for r in trade_rows})
    intent_n = unique_pids + len(skipped_rows)
    res["intention_denominator_n"] = intent_n
    res["denominator_reconciliation"] = {
        "unique_position_id_n": unique_pids,
        "trades_csv_row_n": len(trade_rows),
        "executed_position_n_for_intention": unique_pids,
        "skipped_csv_row_n": len(skipped_rows),
        "skipped_reason_code_histogram": hist,
        "empty_reason_code_rows_n": sum(1 for r in skipped_rows if not str(r.get("reason_code") or "").strip()),
        "intention_denominator_n": intent_n,
        "formula": "intention_denominator_n = unique_position_id_n_in_trades_csv + skipped_csv_row_count (each executed position_id has unique row; every skipped intention has exactly one non-empty reason_code row)",
    }
    res["cost_scenarios"] = _cost_scenarios_summary_from_rows(trade_rows, res.get("primary_cost_scenario", "base"), "UNKNOWN")
    res["cost_gap_note"] = "cost_gap_net column = open-gap-through-stop stress net where defined else None (reason documented per candidate)"
    # additional numeric columns useful for report (CSV-consistent)
    g2c_by_pos = []
    for r in trade_rows:
        g = r.get("gross_pnl")
        cost = (r.get("fees_total") or 0.0) + (r.get("slippage_cost_total") or 0.0)
        if g is not None and cost > 0:
            g2c_by_pos.append(float(g) / float(cost))
    # ratio of sums primary definition
    gross_sum = metrics.get("gross_pnl_sum")
    cost_sum = (metrics.get("fees_sum") or 0.0) + (metrics.get("slippage_cost_sum") or 0.0) if (metrics.get("fees_sum") is not None or metrics.get("slippage_cost_sum") is not None) else 0.0
    res["gross_to_cost_ratio_sum_over_sum"] = (gross_sum / cost_sum) if (gross_sum is not None and cost_sum > 0) else None
    res["gross_to_cost_ratio_mean_of_trade_ratios"] = _mean_or_none(g2c_by_pos)
    res["experiment_max_bar_open_ts"] = ctx.max_bar_open_read
    res["v2_oos_bar_violation_count"] = ctx.v2_violations
    if ctx.v2_violations != 0 or ctx.max_bar_open_read >= V2_START_TS:
        raise AssertionError(f"pre-v2 boundary violated: max_open={ctx.max_bar_open_read} violations={ctx.v2_violations}")


def _pool_skip_dict(cid: str, seq: int, symbol: str, side: str, info: Mapping[str, Any], ts: int | None, fill_ts: int | None, rc: str, detail: str = "", **extra: Any) -> dict[str, Any]:
    return {
        "skip_id": f"{cid}-SKIP-{seq:07d}", "candidate_id": cid, "symbol": symbol, "side": side,
        "signal_bar_open_ts": ts, "decision_time": (ts + 900) if ts is not None else None, "expected_fill_time": fill_ts,
        "reason_code": rc, "detail": detail,
        "pool_at_entry": info.get("pool_at_entry"), "pool_version": info.get("pool_version"),
        "entry_channel": extra.get("entry_channel"), "event_id": extra.get("event_id"),
        "triggered_reversal": extra.get("triggered_reversal"),
    }


def _position_trade_row_from_legs(
    *,
    position_id: str,
    symbol: str,
    side: str,
    qty: float,
    entry_price: float,
    entry_t: int,
    exit_t: int,
    exit_legs: Sequence[tuple[float, float, str]],
    exit_reason_last: str,
    right_censored: bool,
    holding_bars: int,
    initial_stop_price: float | None,
    mfe: float | None,
    mae: float | None,
    touched_tp: int,
    ctx: _Context,
    fee_tier: str = "UNKNOWN",
    extra: Mapping[str, Any] | None = None,
    compute_gap_net: float | None = None,
    override_primary_scenario: str | None = None,
) -> dict[str, Any]:
    """构造 1 行/position 的 CSV 行（多腿价格数量加权平均 exit_price，保证毛盈亏/换手精确桥接）。

    右删失（ADMIN_PRE_V2_CUTOFF_MTM）口径说明：行政 MTM 价已含 10bps 折让（``1∓0.001``），成本场景重定价
    另加退出 fee+slippage，属保守叠加假设（压低净额、方向保守）；为保持预注册后不改数值公式，仅披露不调整。
    """
    tot_q = sum(q for q, _p, _r in exit_legs)
    exit_notional_sum = sum(q * p for q, p, _r in exit_legs)
    exit_price_avg = exit_notional_sum / tot_q if tot_q > 0 else entry_price
    sgn = _side_sign(side)
    price_gross_ex_funding = sgn * (exit_price_avg - entry_price) * qty if side == "LONG" else sgn * (entry_price - exit_price_avg) * qty
    # scenario repricing
    sym_sl = ctx.sym_slip(symbol)
    scens = reprice_legs_cost_scenarios(
        side=side, entry_price=entry_price, qty=qty, exit_legs=exit_legs,
        scenario_specs=ctx.scen_specs, sym_slip_bps=sym_sl, stop_gap_stress_net=compute_gap_net,
    )
    base = scens["base"]
    # primary row PnL: default base scenario; caller may override (A5 uses P90)
    p_scen_name = override_primary_scenario or "base"
    prim = scens[p_scen_name]
    net = prim["net"]
    init_risk = extra.get("initial_risk_usdt") if extra and extra.get("initial_risk_usdt") is not None else (abs(entry_price - initial_stop_price) * qty if initial_stop_price is not None else None)
    lev_ref = float((extra or {}).get("leverage_ref", 5.0))
    notional = entry_price * qty
    margin = notional / lev_ref if lev_ref > 0 else notional
    utc_day = utc_day_str(entry_t)
    sym_for_cluster = str((extra or {}).get("cluster_symbol_override", symbol))
    cluster_id = f"{sym_for_cluster}|{utc_day}"
    funding_cf = (extra or {}).get("funding_cashflow")
    f_stat = (extra or {}).get("funding_status", "UNKNOWN")
    net_incl_f = (net + funding_cf) if funding_cf is not None else None
    pool_in = ctx.pool_entry_flags(symbol, entry_t)
    p_in, pv_in, _ = pool_in
    out_set, pv_out, _, _ = ctx.pool.pool_members_at(exit_t)
    p_out = symbol in out_set
    inc_f = bool((extra or {}).get("include_funding_in_primary_net", False))
    add_f = float(funding_cf or 0.0) if inc_f else 0.0
    row = {
        "position_id": position_id, "pair_id": (extra or {}).get("pair_id"), "arm": (extra or {}).get("arm", ""),
        "leg_role": (extra or {}).get("leg_role", ""), "symbol": symbol, "side": side,
        "entry_time": int(entry_t), "exit_time": int(exit_t),
        "decision_time": (extra or {}).get("decision_time"), "signal_bar_open_ts": (extra or {}).get("signal_bar_open_ts"),
        "expected_fill_time": (extra or {}).get("expected_fill_time", entry_t), "fill_time": int(entry_t), "fill_anchor": (extra or {}).get("fill_anchor", "next_bar_open"),
        "entry_price": entry_price, "exit_price": exit_price_avg, "qty": qty, "notional_usdt": notional,
        "leverage_ref": lev_ref, "margin_usdt": margin,
        "initial_stop_price": initial_stop_price, "stop_price": (extra or {}).get("stop_price", initial_stop_price),
        "stop_fill_price": (extra or {}).get("stop_fill_price"),
        "gross_pnl": prim["gross"] + add_f, "fees_total": prim["fees"], "slippage_cost_total": prim["slippage_total"],
        "net_pnl_full": net + add_f, "close_only_net_pnl": prim["gross"] + add_f - prim["fees"],
        "funding_cashflow": funding_cf, "funding_status": f_stat, "net_incl_funding_overlay": net_incl_f,
        "funding_settlement_count": (extra or {}).get("funding_settlement_count"),
        "initial_risk_usdt": init_risk, "r_multiple": (net / init_risk) if (init_risk and init_risk > 0) else None,
        "mfe": mfe, "mae": mae, "touched_tp": int(touched_tp), "turnover_usdt": notional + exit_notional_sum,
        "cost_base_net": base["net"] + add_f, "cost_P75_net": scens["P75"]["net"] + add_f, "cost_P90_net": scens["P90"]["net"] + add_f,
        "cost_severe_stress_net": scens["severe_stress"]["net"] + add_f,
        "cost_gap_net": ((scens.get("gap_open_stress", {}).get("net") + add_f) if (compute_gap_net is not None and scens.get("gap_open_stress", {}).get("net") is not None) else None),
        "cluster_id": cluster_id, "market_cluster_id": utc_day, "utc_day": utc_day,
        "pool_at_entry": p_in, "pool_at_exit": p_out, "pool_version": pv_in, "pool_version_exit": pv_out,
        "pool_manifest_sha256": ctx.pool.pool_members_at(entry_t)[2] or "",
        "pool_gate_status": _pool_gate_status_label(p_in, pv_in),
        "exit_reason": exit_reason_last, "right_censored": bool(right_censored), "holding_bars": int(holding_bars),
        "entry_regime": (extra or {}).get("entry_regime"),
        "holding_regime_change_count": (extra or {}).get("holding_regime_change_count"),
        "stop_pct_used": (extra or {}).get("stop_pct_used"), "stop_pct_source": (extra or {}).get("stop_pct_source"),
        "post_close_delay_s_observed": (extra or {}).get("post_close_delay_s_observed"), "lag_cost_usdt": (extra or {}).get("lag_cost_usdt"),
        "decision_wall_ts_logged": (extra or {}).get("decision_wall_ts_logged"),
        "volume_24h_quote_pit": (extra or {}).get("volume_24h_quote_pit"),
        "capacity_truncated": (extra or {}).get("capacity_truncated"), "leg_cost": (extra or {}).get("leg_cost", prim["fees"] + prim["slippage_total"]),
        "atr_at_signal": (extra or {}).get("atr_at_signal"), "atr_pct_rank": (extra or {}).get("atr_pct_rank"),
        "entry_fee": prim["entry_fee"], "exit_fee": prim["exit_fee"], "entry_slippage": prim["entry_slippage"], "exit_slippage": prim["exit_slippage"],
        "spread_cost": prim["spread_cost"], "impact_cost": prim["impact_cost"],
        "price_gross_pnl_ex_funding": prim["gross"],
    }
    row["pool_gate_status"] = _pool_gate_status_label(p_in, pv_in)
    row["net_incl_funding_overlay"] = row["net_pnl_full"] if inc_f else ((row["net_pnl_full"] + funding_cf) if funding_cf is not None else None)
    row["r_multiple"] = (row["net_pnl_full"] / init_risk) if (init_risk and init_risk > 0) else None
    return row


# ---------------------------------------------------------------------------
# A0 / A5 logged baseline & legacy simulation helpers
# ---------------------------------------------------------------------------

def collect_logged_baseline_intentions(root: Path, ctx: _Context) -> dict[str, Any]:
    """只读扫描 ``logs/**/decisions.jsonl`` 中 pre-v2 窗口内 PROBE/DIRECT LONG/SHORT（排除 mirror），去重保留最早。"""
    import glob
    a0p = ctx.prereg["candidate_definitions"]["A0"]
    exclude_channels = set(a0p["exclude_entry_channels"])
    raw_candidates: list[dict[str, Any]] = []
    mirror_excluded = 0
    mirror_excluded_rows: list[dict[str, Any]] = []
    other_action_ignored = 0
    scanned_files = 0
    for fp in sorted(glob.glob(str(root / "logs" / "**" / "decisions.jsonl"), recursive=True)):
        if "decisions.jsonl" not in os.path.basename(fp):
            continue
        scanned_files += 1
        with open(fp, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                action = r.get("action")
                if action not in ("PROBE", "DIRECT"):
                    continue
                kline = r.get("kline") or {}
                kts = kline.get("timestamp")
                if not isinstance(kts, (int, float)) or isinstance(kts, bool):
                    continue
                kts = int(kts)
                # 只收信号 bar 落在实验窗口及之后（含 cutoff 附近）的日志；更早窗口外不纳入
                if kts < EXP_START_TS - 900 or kts >= V2_START_TS:
                    continue
                side = r.get("side") or (r.get("entry_context") or {}).get("side")
                ch = r.get("entry_channel")
                is_mirror = (ch in exclude_channels) or bool(r.get("is_mirror"))
                wall_ts = r.get("timestamp")
                rec = {
                    "symbol": r.get("symbol") or (r.get("metadata") or {}).get("symbol"),
                    "side": side, "action": action, "signal_bar_open_ts": kts,
                    "decision_wall_ts_logged": wall_ts, "entry_channel": ch,
                    "stop_pct_logged": (r.get("entry_context") or {}).get("stop_pct"),
                    "source_decision_file": str(Path(fp).relative_to(root)).replace("\\", "/"),
                    "is_mirror": is_mirror,
                }
                if is_mirror:
                    mirror_excluded += 1
                    if len(mirror_excluded_rows) < 50:
                        mirror_excluded_rows.append({"symbol": rec["symbol"], "signal_bar_open_ts": kts, "entry_channel": ch})
                    continue
                raw_candidates.append(rec)
    # dedupe by (symbol, side, kline.timestamp, action) keep earliest wall timestamp
    raw_candidates.sort(key=lambda r: (int(r.get("decision_wall_ts_logged") or 0), str(r["symbol"]), str(r["side"]), int(r["signal_bar_open_ts"]), str(r["action"])))
    seen: dict[tuple, dict[str, Any]] = {}
    dedup_skips: list[dict[str, Any]] = []
    for rec in raw_candidates:
        key = (rec["symbol"], rec["side"], rec["signal_bar_open_ts"], rec["action"])
        if key in seen:
            dedup_skips.append({**rec, "reason_code": "DUPLICATE_DECISION_DEDUPED", "detail": f"kept earlier decision_wall_ts={seen[key]['decision_wall_ts_logged']}"})
        else:
            seen[key] = rec
    kept = sorted(seen.values(), key=lambda r: (r["signal_bar_open_ts"], r["symbol"], r["side"], r["action"]))
    return {
        "kept_intentions": kept, "dedup_skips": dedup_skips,
        "mirror_excluded_count": mirror_excluded, "mirror_excluded_sample": mirror_excluded_rows,
        "scanned_decisions_files_n": scanned_files, "raw_nonmirror_in_window_n": len(raw_candidates),
        "dedup_removed_n": len(dedup_skips),
    }


def _legacy_exit_and_row(
    *,
    position_id: str,
    symbol: str,
    side: str,
    signal_bar_open_ts: int,
    decision_ts: int,
    fill_ts: int,
    qty: float,
    stop_pct: float,
    stop_pct_source: str,
    ctx: _Context,
    entry_channel: str | None = None,
    decision_wall_ts: int | None = None,
    extra_cols: Mapping[str, Any] | None = None,
    primary_cost_scenario: str | None = None,
    regime_rows: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """在 fill bar open 入场跑只读 ``exit_sim.simulate_exit``（legacy, paper_stop_exact_legacy_order）。

    若 cutoff 前仍未平，``exit_sim.admin_net_full`` 已按最后 pre-v2 bar close 扣 10bps MTM 成本；
    返回 ``(trade_row, None)`` 或 ``(None, skip_reason_code)``。
    """
    i_fill = ctx.fill_bar_idx_15m(symbol, fill_ts)
    if i_fill is None or fill_ts >= V2_START_TS:
        return None, "NO_NEXT_BAR_FILL_BEFORE_V2_CUTOFF"
    if fill_ts < EXP_START_TS or fill_ts >= ctx.lockbox_entry_end:
        return None, "OUTSIDE_ELIGIBLE_ENTRY_WINDOW"
    rows = ctx.bars15[symbol]
    entry_price = float(rows[i_fill]["o"])
    signal_close = float(rows[i_fill - 1]["c"]) if i_fill >= 1 else entry_price
    ctx.touch_bar(rows[i_fill - 1]["t"], 900) if i_fill >= 1 else None
    # post bars after entry bar strictly pre-v2 (slice 40 enough because legacy max_hold_bars=32; pass up to cutoff)
    post_start = i_fill + 1
    post_rows = []
    for b in rows[post_start:]:
        if b["t"] >= V2_START_TS:
            break
        ctx.touch_bar(b["t"], 900)  # note: only count bars actually passed; exit_sim breaks on closed earlier
        post_rows.append({"timestamp": int(b["t"]), "open": float(b["o"]), "high": float(b["h"]), "low": float(b["l"]), "close": float(b["c"])})
        if len(post_rows) >= 40:
            break
    if not post_rows:
        # entry at last pre-v2 bar open with no follow-up bar: cannot simulate post-entry path without reading v2 bar
        return None, "NO_NEXT_BAR_FILL_BEFORE_V2_CUTOFF"
    sim = simulate_exit(
        side=side, entry_price=entry_price, quantity=qty, stop_pct=float(stop_pct), bars=post_rows,
        profile="legacy", fill_assumption="paper_stop_exact_legacy_order", entry_bar_ts=fill_ts,
        admin_followup_bars=None,
    )
    hold_bars = max(1, int(sim["hold_bars"]))
    last_used_bar_open_ts = int(post_rows[min(hold_bars, len(post_rows)) - 1]["timestamp"])
    ctx.touch_bar(last_used_bar_open_ts, 900)
    # MFE/MAE over bars actually processed by simulator (open ts <= last_used_bar_open_ts)
    mfe_price = 0.0
    mae_price = 0.0
    for b in rows[post_start:]:
        if b["t"] > last_used_bar_open_ts:
            break
        if side == "LONG":
            mfe_price = max(mfe_price, float(b["h"]) - entry_price)
            mae_price = max(mae_price, entry_price - float(b["l"]))
        else:
            mfe_price = max(mfe_price, entry_price - float(b["l"]))
            mae_price = max(mae_price, float(b["h"]) - entry_price)
    legs_out: list[tuple[float, float, str]] = []
    for leg in sim["legs"]:
        legs_out.append((float(leg["quantity"]), float(leg["price"]), str(leg["reason"])))
    rem_frac = float(sim.get("remaining_fraction_at_end") or 0.0)
    right_censored = (not sim["closed"] and rem_frac > 0)
    if right_censored:
        qty_rem = qty * rem_frac
        # ensure sum(q_leg) == qty exactly using residual quantity = qty - sum(q_leg)
        q_rem_exact = qty - sum(q for q, _p, _r in legs_out)
        p_mtm = float(sim["last_mark_close"])
        legs_out.append((q_rem_exact, p_mtm, "ADMIN_PRE_V2_CUTOFF_MTM"))
        exit_t = int(sim["last_mark_ts"])
        exit_reason_last = "ADMIN_PRE_V2_CUTOFF_MTM"
    else:
        exit_t = int(sim["exit_ts"] if sim["exit_ts"] is not None else last_used_bar_open_ts)
        exit_reason_last = str(sim["exit_reason"] or "LEGACY_CLOSE")
    # verify bridge identity vs exit_sim published net_full / admin_net_full
    exit_sim_ref_net = float(sim["admin_net_full"] if right_censored else sim["net_full_all_legs"])

    # gap stress variant via exit_sim fill_assumption tp_first_and_open_gap_stress (read-only)
    sim_gap = simulate_exit(
        side=side, entry_price=entry_price, quantity=qty, stop_pct=float(stop_pct), bars=post_rows[:max(hold_bars + 4, 8)],
        profile="legacy", fill_assumption="tp_first_and_open_gap_stress", entry_bar_ts=fill_ts,
        admin_followup_bars=None,
    )
    cost_gap_net = float(sim_gap["admin_net_full"] if not sim_gap["closed"] else sim_gap["net_full_all_legs"])

    # funding overlay on public historical settlements
    sched = ctx.funding_sched_for(symbol)
    fov = funding_overlay_for_holding(side, qty, entry_price, int(fill_ts), int(exit_t), sched)

    # holding regime transitions (if requested for A1)
    h_change = None
    e_regime = None
    if regime_rows is not None:
        lbl, _ = cs.regime_label_at_decision(regime_rows, decision_ts, 3600)
        e_regime = lbl
        h_labels = []
        for rr in regime_rows:
            if rr["label"] is not None and int(fill_ts) < int(rr["close_ts"]) <= int(exit_t) + 900:
                h_labels.append(rr["label"])
        h_change = cs.regime_transition_count(h_labels) + (1 if (lbl is not None and h_labels and h_labels[0] != lbl) else 0)

    lag_cost = cs.lag_cost_usdt(side, entry_price, signal_close, qty)
    extra = {
        "signal_bar_open_ts": int(signal_bar_open_ts), "decision_time": int(decision_ts),
        "expected_fill_time": int(fill_ts), "fill_anchor": "next_bar_open",
        "initial_risk_usdt": entry_price * qty * float(stop_pct),
        "stop_price": sim["initial_stop_price"],
        "mfe": max(0.0, mfe_price * qty), "mae": max(0.0, mae_price * qty),
        "touched_tp": 1 if any(str(l["reason"]).startswith("TP") for l in sim["legs"]) else 0,
        "stop_pct_used": float(stop_pct), "stop_pct_source": stop_pct_source,
        "post_close_delay_s_observed": (int(decision_wall_ts) - int(decision_ts)) if decision_wall_ts is not None else None,
        "lag_cost_usdt": lag_cost, "decision_wall_ts_logged": decision_wall_ts,
        "funding_cashflow": fov["funding_cashflow"], "funding_status": fov["funding_status"],
        "funding_settlement_count": fov["funding_settlement_count"],
        "entry_regime": e_regime, "holding_regime_change_count": h_change,
        "leverage_ref": ctx.prereg["candidate_definitions"]["A0"]["leverage_ref"],
    }
    if extra_cols:
        extra.update(extra_cols)
    row = _position_trade_row_from_legs(
        position_id=position_id, symbol=symbol, side=side, qty=qty, entry_price=entry_price,
        entry_t=int(fill_ts), exit_t=int(exit_t), exit_legs=legs_out,
        exit_reason_last=exit_reason_last, right_censored=right_censored, holding_bars=hold_bars,
        initial_stop_price=sim["initial_stop_price"], mfe=extra["mfe"], mae=extra["mae"],
        touched_tp=extra["touched_tp"], ctx=ctx, extra=extra, compute_gap_net=cost_gap_net,
        override_primary_scenario=primary_cost_scenario,
    )
    row["entry_channel"] = entry_channel  # note: extra column not in TRADE_FIELDS ignored on CSV write; keep metadata in result audit if needed
    row["_exit_sim_ref_net"] = exit_sim_ref_net
    # verify bridge to exit_sim within 1e-9
    if abs(float(row["cost_base_net"]) - exit_sim_ref_net) > 1e-8:
        raise AssertionError(f"exit_sim bridge mismatch {row['cost_base_net']} vs {exit_sim_ref_net}")
    return row, None


def build_a0(
    root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str, cid: str = "A0",
    primary_cost_scenario: str = "base", with_regime: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    a0p = prereg["candidate_definitions"]["A0"]
    intent = collect_logged_baseline_intentions(root, ctx)
    a0_internal_skipped: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []
    trade_rows: list[dict[str, Any]] = []
    admin32_trade_rows: list[dict[str, Any]] = []
    regime_rows = ctx.regime_rows_1h() if with_regime else None
    stop_fallback_n = 0
    stop_vals: list[float] = []
    delay_vals: list[int] = []
    seq = 0
    for d in intent["dedup_skips"]:
        seq += 1
        pinfo = _pool_info(ctx.pool, d["symbol"], d["signal_bar_open_ts"] + 900, d["signal_bar_open_ts"] + 900, "RECORD")
        a0_internal_skipped.append(_pool_skip_dict(cid, seq, d["symbol"], d["side"], pinfo, d["signal_bar_open_ts"], d["signal_bar_open_ts"] + 900, d["reason_code"], d["detail"], entry_channel=d.get("entry_channel")))
    for rec in intent["kept_intentions"]:
        sym, side, kts = rec["symbol"], rec["side"], int(rec["signal_bar_open_ts"])
        wall_ts = rec.get("decision_wall_ts_logged")
        decision_ts = kts + 900
        fill_ts = kts + 900
        pinfo = _pool_info(ctx.pool, sym, fill_ts, fill_ts, "GATE")
        if wall_ts is None or fill_ts > int(wall_ts):
            seq += 1
            a0_internal_skipped.append(_pool_skip_dict(cid, seq, sym, side, pinfo, kts, fill_ts, "STALE_SIGNAL_KLINE_EXCLUDED", f"kline close {fill_ts} > logged decision wall ts {wall_ts}", entry_channel=rec.get("entry_channel")))
            continue
        if not pinfo["pool_gate_ok"]:
            seq += 1
            a0_internal_skipped.append(_pool_skip_dict(cid, seq, sym, side, pinfo, kts, fill_ts, "OUT_OF_POOL_AT_ENTRY", f"symbol not in pool_members_at({fill_ts}) pool_version={pinfo['pool_version']}", entry_channel=rec.get("entry_channel")))
            continue
        sp = rec.get("stop_pct_logged")
        if isinstance(sp, (int, float)) and not isinstance(sp, bool) and math.isfinite(sp) and sp > 0:
            sp_val = float(sp)
            sp_src = "decision.entry_context.stop_pct"
        else:
            sp_val = float(a0p["stop_pct_fallback"])
            sp_src = a0p["stop_pct_fallback_reason_code"]
            stop_fallback_n += 1
        stop_vals.append(sp_val)
        if wall_ts is not None:
            delay_vals.append(int(wall_ts) - decision_ts)
        fi = ctx.fill_bar_idx_15m(sym, fill_ts)
        if fi is None:
            seq += 1
            a0_internal_skipped.append(_pool_skip_dict(cid, seq, sym, side, pinfo, kts, fill_ts, "NO_NEXT_BAR_FILL_BEFORE_V2_CUTOFF", "fill bar not in frozen pre-v2 15m bars", entry_channel=rec.get("entry_channel")))
            continue
        fill_price = float(ctx.bars15[sym][fi]["o"])
        qty = float(a0p["notional_usdt"]) / fill_price
        pos_id = f"{cid}-{sym}-{kts}-{side}-{seq}"
        row, skip_rc = _legacy_exit_and_row(
            position_id=pos_id, symbol=sym, side=side, signal_bar_open_ts=kts, decision_ts=decision_ts, fill_ts=fill_ts,
            qty=qty, stop_pct=sp_val, stop_pct_source=sp_src, ctx=ctx,
            entry_channel=rec.get("entry_channel"), decision_wall_ts=int(wall_ts) if wall_ts is not None else None,
            extra_cols={"leverage_ref": a0p["leverage_ref"]}, primary_cost_scenario=primary_cost_scenario,
            regime_rows=regime_rows,
        )
        if row is None:
            seq += 1
            a0_internal_skipped.append(_pool_skip_dict(cid, seq, sym, side, pinfo, kts, fill_ts, skip_rc or "LEGACY_SIM_SKIP", "legacy exit simulation could not place fill bar", entry_channel=rec.get("entry_channel")))
            continue
        row.pop("_exit_sim_ref_net", None)
        trade_rows.append(row)
        # A0 32-bar admin MTM benchmark (parallel summary only, NOT written into main trades.csv to keep 1 row per position)
        post_slice = []
        i_fill = fi
        for b in ctx.bars15[sym][i_fill + 1:]:
            if b["t"] >= V2_START_TS:
                break
            post_slice.append({"timestamp": b["t"], "open": b["o"], "high": b["h"], "low": b["l"], "close": b["c"]})
            if len(post_slice) >= 32:
                break
        sim32 = simulate_exit(side=side, entry_price=fill_price, quantity=qty, stop_pct=sp_val, bars=post_slice, profile="legacy", fill_assumption="paper_stop_exact_legacy_order", entry_bar_ts=fill_ts, admin_followup_bars=32)
        admin32_trade_rows.append({"net_pnl_full": sim32["admin_net_full"], "net_full_all_legs": sim32["net_full_all_legs"], "natural_closed": sim32["natural_closed"], "right_censored_at_horizon": sim32["right_censored_at_horizon"], "n_legs": len(sim32["legs"])})

    a0_max_read_after_sim = ctx.max_bar_open_read
    res = _base_result(cid, prereg, prereg_file_sha)
    res["experiment_tier"] = "BASELINE"
    res["name"] = "A0 pre-v2 logged non-mirror baseline"
    res["primary_variable"] = "logged non-mirror PROBE/DIRECT entries with legacy exit (baseline)"
    res["primary_mode"] = a0p["primary_mode"]
    res["fill_model"] = {"profile": "legacy", "fill_assumption": a0p["fill_assumption"], "execution_timing": "signal bar close decision, next bar open fill", "lag_cost_rule": "lag_cost_usdt = side_sign*(fill_price - signal_close)*qty (adverse positive)"}
    res["stop_pct_audit"] = {
        "source": "decision.entry_context.stop_pct preferred; locked fallback only when missing",
        "fallback_count": stop_fallback_n, "fallback_reason_code": a0p["stop_pct_fallback_reason_code"],
        "min_stop_pct": min(stop_vals) if stop_vals else None, "max_stop_pct": max(stop_vals) if stop_vals else None,
        "median_stop_pct": quantile_linear(stop_vals, 0.5) if stop_vals else None,
    }
    res["signal_log_audit"] = {
        "scanned_decisions_files_n": intent["scanned_decisions_files_n"],
        "raw_nonmirror_in_window_n": intent["raw_nonmirror_in_window_n"],
        "dedup_removed_n": intent["dedup_removed_n"],
        "kept_unique_intentions_after_dedup_n": len(intent["kept_intentions"]),
        "mirror_ab_sample_excluded_count": intent["mirror_excluded_count"],
        "mirror_excluded_sample": intent["mirror_excluded_sample"],
        "post_close_delay_s_observed": {"min": min(delay_vals) if delay_vals else None, "median": quantile_linear(delay_vals, 0.5) if delay_vals else None, "max": max(delay_vals) if delay_vals else None},
        "residual_wall_delay_tick_slippage_status": "MODELLED_NOT_OBSERVED",
        "decisions_provenance_kind": "LEGACY_SCORER_CHAIN_REUSED_VIA_LOGGED_DECISIONS_NOT_REIMPLEMENTED_IN_HARNESS",
    }
    res["pool_filter_rule"] = prereg["universe"]["pool_gate_rule_detail"]
    # admin 32 summary (computed from exit_sim summary directly, independent bridge column)
    admin_nets = [r["net_pnl_full"] for r in admin32_trade_rows]
    res["admin_32bar_mtm_benchmark"] = {
        "mode": "exit_sim admin_followup_bars=32 on A0 entries (separate parallel benchmark, not primary CSV rows)",
        "n_positions": len(admin_nets), "net_sum": (sum(admin_nets) if admin_nets else None),
        "net_mean": _mean_or_none(admin_nets), "win_rate": (sum(1 for x in admin_nets if x > 0) / len(admin_nets)) if admin_nets else None,
        "right_censored_at_horizon_count": sum(1 for r in admin32_trade_rows if r["right_censored_at_horizon"]),
        "natural_closed_count": sum(1 for r in admin32_trade_rows if r["natural_closed"]),
        "note": "exit_sim legacy profile max_hold_bars=32 closes naturally on bar 32 close (MAX_HOLD_EXIT); admin_followup_bars=32 breaks before processing bar 32 and marks remaining at last processed bar close -> slight boundary convention difference vs natural_legacy_exit primary",
    }
    # W_all published descriptive bridge (read-only published files, NOT pre-v2 metrics)
    fill_stress = _load_json(root / "reports/research/20270101_fill_model_stress.json")
    ajson = _load_json(root / "reports/analysis/weekly_20270101/attribution_20261226_20270101.json")
    calib = ajson["section6_counterfactual_and_mechanism_audit"]["simulator_vs_book_calibration_from_C"]
    lbr = fill_stress["ledger_baseline_reference"]
    book_exact = float(lbr["net_pnl_full_sum_ledger_exact"])
    sim_sum = float(lbr["sim_baseline_net_sum"])
    res["w_all_reference_bridge"] = {
        "label": "W_ALL_PUBLISHED_DESCRIPTIVE_BRIDGE_ONLY_NOT_PRE_V2_METRICS",
        "ledger_net_pnl_full": lbr["net_pnl_full_sum_ledger"],
        "ledger_net_pnl_full_exact": book_exact,
        "sim_baseline_net_sum": sim_sum,
        "sim_baseline_net_sum_4dp": round(sim_sum, 4),
        "sim_minus_book_diff_exact": sim_sum - book_exact,
        "sim_minus_book_diff_4dp": round(sim_sum - book_exact, 4),
        "sources": {
            "ledger_net_pnl_full": {"file": "reports/research/20270101_fill_model_stress.json", "json_key_path": "ledger_baseline_reference.net_pnl_full_sum_ledger"},
            "sim_baseline_net_sum": {"file": "reports/research/20270101_fill_model_stress.json", "json_key_path": "ledger_baseline_reference.sim_baseline_net_sum"},
            "also_reproduced_at": {"file": "reports/research/20270101_baseline_reproduction.json", "json_key_path": "w_all_independent_rebuild.net_exact"},
        },
        "explanation_code_facts": "只读 exit_sim.py 不实现 Q3/Q4 象限防御（Q4_DEFENSIVE_EXIT）动态减仓/平仓及部分 quadrant 动态收紧规则；且模拟基线采用固定入场+固定行政 32 bar MTM 约定而账本为真实生命周期出场，成本口径亦存在 close-only 与 full cost 差异。因此 -62.7701 与 -61.3970 差值（约 -1.3731）是模拟器规则范围与窗口/行政终点差异而非计算错误。",
        "non_q4_defensive_calibration": {
            "mean_abs_diff_usdt_excl_q4_defensive": calib.get("mean_abs_diff_usdt_excl_q4_defensive"),
            "median_abs_diff_usdt_excl_q4_defensive": calib.get("median_abs_diff_usdt_excl_q4_defensive"),
            "median_abs_diff_usdt_all": calib.get("median_abs_diff_usdt_all"),
            "source_file": "reports/analysis/weekly_20270101/attribution_20261226_20270101.json",
            "source_json_key_path": "section6_counterfactual_and_mechanism_audit.simulator_vs_book_calibration_from_C",
            "note": "非 Q4 防御样本平均绝对差仅 0.0383 USDT、中位差 0.0000，印证差异主要来自 Q4 防御规则未建模（【代码事实】+【日志实跑】）",
        },
        "window_scope_difference": {
            "w_all_window_cohort": "W_all ledger closed cohort n=23 (published window, not pre-v2 Sep-Dec full universe)",
            "pre_v2_a0_window": "logged signals with entry bar open in [2026-09-01, pre-v2 cutoff) and fixed notional 200 USDT (n_positions in pre-v2 metrics above)",
            "pre_v2_a0_n_positions": len(trade_rows),
            "never_mix_rule": "W_all bridge numbers are NEVER mixed into pre-v2 CSV metrics or pre-v2 mean.",
        },
    }
    res["positive_controls"] = {"status": "PASS", "legacy_exit_read_only_module_used": True, "pre_v2_bar_boundary_hard_assertion_passed": True}
    res["negative_controls"] = {"status": "PASS", "boundary_negative_check": {"attempted_v2_open_ts": V2_START_TS, "context_touch_bar_rejected": _test_ctx_touch_rejects_v2()}, "reason": "any bar open >= 1798272000 or close > 1798272000 raises assertion immediately; fill bars at/after cutoff are skipped into skipped CSV with reason code and retained in intention denominator"}
    skipped_rows = a0_internal_skipped
    _attach_metrics_and_counts(ctx, res, cid, trade_rows, skipped_rows)
    res["experiment_max_bar_open_ts"] = ctx.max_bar_open_read
    res["cost_model"] = {"primary_scenario": primary_cost_scenario, "fee_tier": "UNKNOWN", "funding_treatment": "ex funding primary; public funding overlay reported in funding_cashflow & net_incl_funding_overlay"}
    res["primary_cost_scenario"] = primary_cost_scenario
    res["cost_scenarios"] = _cost_scenarios_summary_from_rows(trade_rows, primary_cost_scenario, "UNKNOWN")
    if cid == "A1":
        # MEASUREMENT 不拒单：A1 自身 entry-filter 拒绝 0，但继承 A0 的重复决策去重 skipped 行（skipped CSV 2 行、意向分母 438）
        res["a0_signal_source_skipped_summary"] = {
            "a0_signal_source_skipped_n": len(a0_internal_skipped),
            "inherited_a0_dedup_skipped_rows_n": len(a0_internal_skipped),
            "a0_signal_source_reason_code_histogram": dict(sorted(Counter(str(r["reason_code"]) for r in a0_internal_skipped).items())),
            "note": f"A1 is MEASUREMENT on A0 executed trades: A1's own entry-filter rejects 0 of A0 executed trades (rejected_opportunities_n=0), but A1 inherits A0's skipped CSV rows ({len(a0_internal_skipped)} duplicate-decision dedup rows from logged A0 baseline), so A1 skipped_opportunities.csv has {len(a0_internal_skipped)} rows, n_skipped={len(a0_internal_skipped)} and intention_denominator_n = 436 + {len(a0_internal_skipped)} = {436 + len(a0_internal_skipped)}.",
            "entry_allow_deny_changed": False, "rejected_opportunities_n": 0,
        }
        res["denominator_reconciliation"]["denominator_basis"] = f"A1_ANNOTATED_A0_EXECUTED_TRADES_436_PLUS_{len(a0_internal_skipped)}_INHERITED_A0_DEDUP_SKIPPED_ROWS_TOTAL_{436 + len(a0_internal_skipped)} (A1 own entry-filter rejections = 0; inherited A0 dedup skipped rows = {len(a0_internal_skipped)})"
    return res, trade_rows, skipped_rows, {}


def _test_ctx_touch_rejects_v2() -> bool:
    dummy = object.__new__(_Context)
    dummy.max_bar_open_read = 0
    dummy.v2_violations = 0
    try:
        dummy.touch_bar(V2_START_TS, 900)
    except AssertionError:
        return dummy.v2_violations == 1
    return False


# ---------------------------------------------------------------------------
# A1: regime context measurement on A0 executed trades + M18 negative control
# ---------------------------------------------------------------------------

def _synthetic_bars(closes: Sequence[float], start_t: int, step: int = 900, spreads: float = 0.0005) -> list[dict[str, Any]]:
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c * 0.999
        h = max(o, c) * (1.0 + spreads)
        l = min(o, c) * (1.0 - spreads)
        out.append({"t": int(start_t + i * step), "o": float(o), "h": float(h), "l": float(l), "c": float(c), "v": 100.0 + i, "qv": (100.0 + i) * float(c)})
    return out


def run_a2_synthetic_positive_control(a2p: Mapping[str, Any]) -> dict[str, Any]:
    h1 = _synthetic_bars([100.0 + 0.5 * i for i in range(200)], 1699900000, step=3600)
    base = [100.0 + 0.3 * i for i in range(80)]
    tmp_bars = _synthetic_bars(base, 1699900000 + 72000, step=900)
    e20 = ph.ema_series([b["c"] for b in tmp_bars], int(a2p["pullback_ema_15m"]))
    base[77] = e20[76] - 1.5
    base[78] = e20[77] + 1.5
    bars = _synthetic_bars(base, tmp_bars[0]["t"], step=900)
    sigs = cs.generate_a2_signals(bars, h1, "SYNTH_A2", a2p)
    t_star = bars[78]["t"]
    ts_list = [s["signal_bar_open_ts"] for s in sigs]
    ok_n = (len(sigs) == 1 and ts_list == [t_star])
    s0 = sigs[0] if len(sigs) == 1 else None
    fill_ok = bool(s0 and int(s0["expected_fill_time"]) == t_star + 900 and int(s0["fill_bar_open_ts"]) == bars[79]["t"])
    return {
        "status": "PASS" if (ok_n and fill_ok) else "FAIL",
        "exact_unique_trigger_at_t_star": ok_n, "signal_count": len(sigs),
        "t_star_open_ts": t_star, "observed_signal_bar_open_ts_list": ts_list,
        "expected_fill_time_equals_signal_close": bool(s0 and int(s0["expected_fill_time"]) == bars[78]["t"] + 900),
        "next_bar_open_fill_price": bars[79]["o"],
        "fill_anchor": "next_bar_open",
    }


def build_a1(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    cid = "A1"
    res, trade_rows, skipped_rows, extra = build_a0(root, ctx, prereg, prereg_file_sha, run_id, cid=cid, primary_cost_scenario="base", with_regime=True)
    a1p = prereg["candidate_definitions"]["A1"]
    m18p = a1p["m18"]
    sm18p = a1p["synthetic_m18"]
    # Regime series on full pre-v2 BTC 1h (incl warmup for EMA/ATR); touch bars read
    regime_rows = ctx.regime_rows_1h()
    exp_btc1h = [b for b in ctx.btc1h if b["t"] >= EXP_START_TS]
    for b in exp_btc1h:
        ctx.touch_bar(b["t"], 3600)
    labels_seq = [r["label"] for r in regime_rows if r["label"] is not None and r["bar_open_ts"] >= EXP_START_TS]
    n_lbl = len(labels_seq)
    state_cov = {lab: (sum(1 for x in labels_seq if x == lab) / n_lbl if n_lbl else None) for lab in cs.REGIME_LABELS}
    transitions = cs.regime_transition_count(labels_seq)
    span_days = (int(exp_btc1h[-1]["t"]) - int(exp_btc1h[0]["t"])) / 86400.0 if exp_btc1h else None
    # by regime buckets on A1 trades
    buckets: dict[str, Any] = {}
    for lab in cs.REGIME_LABELS:
        sub = [r for r in trade_rows if r.get("entry_regime") == lab]
        m = compute_metrics_from_csv_rows(sub, n_boot=ctx.n_boot, seed=int(prereg["bootstrap"]["candidate_seeds"]["A1"]) + len(lab), min_n_blocks_reference=ctx.min_n_blocks_ref, mde_max_reference=ctx.mde_max_ref)
        buckets[lab] = {
            "n_trades": m["n_positions"], "n_positions": m["n_positions"], "cluster_n": m["cluster_n"],
            "cluster_n_by_symbol_day": m["cluster_n"],
            "coverage_of_trades": (m["n_positions"] / len(trade_rows)) if trade_rows else None,
            "net_expectancy": m["net_mean"], "net_mean": m["net_mean"], "net_sum": m["net_sum"],
            "ci_low": m["ci_low"], "ci_high": m["ci_high"], "mde": m["mde"], "left_tail_5pct": m["left_tail_5pct"],
            "bucket_power_status": ("UNDERPOWERED" if m["cluster_n"] < int(a1p["min_bucket_cluster_n_for_power"]) else "PASS"),
            "bucket_power_detail_label": ("UNDER_POWERED_BUCKET_CLUSTER_N_BELOW_MIN" if m["cluster_n"] < int(a1p["min_bucket_cluster_n_for_power"]) else "POWER_REFERENCES_MET_EXPLORATORY_ONLY"),
        }
    other_bucket = [r for r in trade_rows if r.get("entry_regime") not in cs.REGIME_LABELS]
    buckets["UNKNOWN_LABEL"] = {"n_trades": len(other_bucket), "n_positions": len(other_bucket), "counted_without_fabricated_label": True}

    pc = cs.run_a1_positive_control(a1p)
    synth_nc = cs.run_a1_m18_synthetic_control(
        a1p, shift_bars=int(sm18p["shift_bars"]), n_null=int(sm18p["n_null"]), seed=int(sm18p["seed"]),
        kappa=float(sm18p["kappa"]), delta_floor=float(sm18p["delta_floor"]),
    )
    rl, rf = cs.compute_real_btc_next4h_spread_inputs(exp_btc1h, regime_rows)
    real_nc = cs.evaluate_a1_m18_series(rl, rf, int(m18p["shift_bars"]), int(m18p["n_null"]), int(m18p["seed"]), float(m18p["kappa"]), float(m18p["delta_floor"]), int(m18p["null_block_size"]))
    real_nc_s1 = cs.evaluate_a1_m18_series(rl, rf, 1, int(m18p["n_null"]), int(m18p["seed"]), float(m18p["kappa"]), float(m18p["delta_floor"]), int(m18p["null_block_size"]))
    # label feature PIT sample check on 20 real decision times
    pit_checked = 0
    pit_ok = 0
    for r in trade_rows[:20]:
        lbl, fmeta = cs.regime_label_at_decision(regime_rows, int(r["decision_time"]), 3600)
        if fmeta is not None:
            pit_checked += 1
            try:
                ph.validate_feature_pit(fmeta["feature"], bar_interval_s=3600, as_of_cutoff=int(r["decision_time"]))
                if fmeta["regime_bar_close_ts"] <= int(r["decision_time"]):
                    pit_ok += 1
            except ph.PITAssertionError as exc:
                res.setdefault("pit_sample_pit_assertion_failures", []).append({"decision_ts": int(r["decision_time"]), "error": str(exc)[:200]})
    real_status_word = "PASS" if real_nc.get("negative_control_caught") else ("WEAK_NEGATIVE" if real_nc.get("m18_verdict") == "WEAK_NEGATIVE" else "FAIL")
    eng_ok = (pc["positive_control_label_match_rate"] == float(a1p["positive_control_expected_match_rate"]) and pc["timestamp_exact_match"] and pit_ok == pit_checked and synth_nc.get("negative_control_caught") is True and ctx.v2_violations == 0)
    res["experiment_tier"] = "MEASUREMENT"
    res["name"] = "A1 BTC 1h regime context MEASUREMENT (does not filter entries)"
    res["primary_variable"] = "BTC 1h regime context label annotation on A0 executed trades (entry allow/deny unchanged)"
    res["rejected_opportunity_count"] = 0
    res["rejected_opportunities_n"] = 0
    res["entry_allow_deny_changed"] = False
    res["regime_analysis"] = {
        "formula": "d = (EMA20_1h - EMA50_1h)/ATR14_1h; TREND_UP if d >= regime_atr_band else TREND_DOWN if d <= -regime_atr_band else CHOP",
        "regime_atr_band": a1p["regime_atr_band"],
        "state_coverage": state_cov, "regime_switch_rate_per_1h_bar": (transitions / n_lbl if n_lbl else None),
        "regime_switch_rate_per_day": (transitions / span_days if span_days else None),
        "transition_count_total": transitions, "bars_labeled_n": n_lbl,
        "holding_regime_change_trades_n": sum(1 for r in trade_rows if (r.get("holding_regime_change_count") or 0) > 0),
        "holding_regime_change_mean_per_trade": _mean_or_none([float(r.get("holding_regime_change_count") or 0) for r in trade_rows]),
        "by_regime": buckets,
        "bucket_metrics_note": "cluster_unit=symbol|utc_day via performance_metrics.compute_metrics_from_csv_rows on CSV row subsets (all cluster bootstrap CIs computed from CSV rows).",
        "mean_feature_pit_validation": {"checked_n": pit_checked, "passed_n": pit_ok, "feature_fields_exact_six": sorted(ph.FEATURE_KEYS) if hasattr(ph, "FEATURE_KEYS") else ["as_of_cutoff", "computed_at", "feature_value", "observed_at", "published_at", "source_timestamp"]},
    }
    res["positive_controls"] = pc
    res["negative_controls"] = {
        "status": real_status_word,
        "status_semantics": "status reflects REAL pre-v2 BTC M18 verdict mapped (PASS if FAIL_EXPECTED_NEGATIVE_CONTROL, else WEAK_NEGATIVE or FAIL); engineering integrity_status separately PASS when positive controls, feature PIT timestamps, synthetic NC and CSV readback pass. WEAK_NEGATIVE/MISS reported honestly, never fabricated red.",
        "m18_negative_control_result": real_nc.get("m18_verdict"),
        "synthetic_planted_effect_m18": synth_nc,
        "synthetic_negative_control_caught": synth_nc.get("negative_control_caught"),
        "real_btc_pre_v2_m18": real_nc,
        "real_btc_pre_v2_m18_shift_plus_1_sidecar": real_nc_s1,
        "negative_control_caught_on_real": real_nc.get("negative_control_caught"),
        "synthetic_verdict": synth_nc.get("m18_verdict"),
        "real_verdict": real_nc.get("m18_verdict"),
    }
    res["execution_integrity_status"] = "PASS" if eng_ok else "FAIL"
    res["execution_status"] = res["execution_integrity_status"]
    res["negative_control_status"] = real_status_word
    # overwrite n_skipped reconciliation formula unchanged (universal unique_pid + skipped CSV rows)
    return res, trade_rows, skipped_rows, extra


# ---------------------------------------------------------------------------
# A2: pullback / reclaim entry experiment, fixed legacy exit
# ---------------------------------------------------------------------------

def _catch_matrix_nc(fn: Callable[[], Any], expected_code: str) -> dict[str, Any]:
    try:
        fn()
    except cs.MatrixNegativeControlError as exc:
        return {"caught": True, "exception_type": type(exc).__name__, "raised_code": exc.code, "expected_code": expected_code, "code_matched": exc.code == expected_code}
    except Exception as exc:
        return {"caught": False, "exception_type": type(exc).__name__, "error": str(exc)[:300], "expected_code": expected_code, "code_matched": False, "failure_kind": "UNEXPECTED_EXCEPTION"}
    return {"caught": False, "expected_code": expected_code, "code_matched": False, "failure_kind": "NO_ASSERTION_RAISED"}


def build_a2(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    cid = "A2"
    a2p = prereg["candidate_definitions"]["A2"]
    trade_rows: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []
    seq = 0
    raw_signal_n = 0
    for sym in sorted(ctx.bars15.keys()):
        rows15 = ctx.bars15[sym]
        rows1h = ctx.bars1h.get(sym, ctx.btc1h)
        sigs_all = cs.generate_a2_signals(rows15, rows1h, sym, a2p)
        # detector iterates all pre-v2 15m bars incl warmup; record max bar open actually read
        ctx.touch_bar(int(rows15[-1]["t"]), 900)
        busy_until = 0
        for s in sigs_all:
            if int(s["signal_bar_close_ts"]) < EXP_START_TS:
                continue  # warmup signals only, not experiment intentions
            raw_signal_n += 1
            t_sig = int(s["signal_bar_open_ts"])
            decision_ts = int(s["decision_time"])
            fill_ts = int(s["expected_fill_time"])
            pinfo = _pool_info(ctx.pool, sym, fill_ts, fill_ts, "GATE")
            if fill_ts < EXP_START_TS or fill_ts >= ctx.lockbox_entry_end:
                seq += 1
                skipped_rows.append(_pool_skip_dict(cid, seq, sym, s["side"], pinfo, t_sig, fill_ts, "OUTSIDE_ELIGIBLE_ENTRY_WINDOW", "fill time outside locked eligible entry window", entry_channel=None))
                continue
            fi = ctx.fill_bar_idx_15m(sym, fill_ts)
            if fi is None:
                seq += 1
                skipped_rows.append(_pool_skip_dict(cid, seq, sym, s["side"], pinfo, t_sig, fill_ts, "NO_NEXT_BAR_FILL_BEFORE_V2_CUTOFF", "fill bar not found in pre-v2 bars", entry_channel=None))
                continue
            if not pinfo["pool_gate_ok"]:
                seq += 1
                skipped_rows.append(_pool_skip_dict(cid, seq, sym, s["side"], pinfo, t_sig, fill_ts, "OUT_OF_POOL_AT_ENTRY", "symbol absent from pool_members_at(entry)", entry_channel=None))
                continue
            if a2p.get("non_overlap_per_symbol", True) and fill_ts < busy_until:
                seq += 1
                skipped_rows.append(_pool_skip_dict(cid, seq, sym, s["side"], pinfo, t_sig, fill_ts, "POSITION_ALREADY_OPEN", f"fill_ts {fill_ts} < symbol busy_until {busy_until} (non-overlap per symbol rule)", entry_channel=None))
                continue
            qty = float(a2p["notional_usdt"]) / float(rows15[fi]["o"])
            row, skip_rc = _legacy_exit_and_row(
                position_id=f"A2-{sym}-{t_sig}-{s['side']}", symbol=sym, side=s["side"],
                signal_bar_open_ts=t_sig, decision_ts=decision_ts, fill_ts=fill_ts, qty=qty,
                stop_pct=float(a2p["stop_pct_fixed"]), stop_pct_source="prereg.A2.stop_pct_fixed (locked median of logged A0 entry_context.stop_pct)",
                ctx=ctx, decision_wall_ts=None,
                extra_cols={"atr_at_signal": s.get("atr14_15m"), "leverage_ref": a0p_lev(ctx)},
            )
            if row is None:
                seq += 1
                skipped_rows.append(_pool_skip_dict(cid, seq, sym, s["side"], pinfo, t_sig, fill_ts, skip_rc or "LEGACY_SIM_SKIP", "legacy exit could not simulate", entry_channel=None))
                continue
            row.pop("_exit_sim_ref_net", None)
            row["touched_tp"] = row["touched_tp"]
            trade_rows.append(row)
            busy_until = int(row["exit_time"]) + 900

    # pick NC sample symbol deterministically: BTCUSDT (recompute its clean signal sample)
    nc_sym = "BTCUSDT" if "BTCUSDT" in ctx.bars15 else sorted(ctx.bars15)[0]
    nc_rows15 = ctx.bars15[nc_sym]
    nc_rows1h = ctx.bars1h.get(nc_sym, ctx.btc1h)
    nc_sigs_all = cs.generate_a2_signals(nc_rows15, nc_rows1h, nc_sym, a2p)
    exp_nc_sigs = [s for s in nc_sigs_all if EXP_START_TS <= int(s["expected_fill_time"]) < ctx.lockbox_entry_end]
    clean_sample = exp_nc_sigs[:60]
    a2_clean_ok = False
    a2_clean_err = None
    try:
        a2_clean_ok = cs.verify_a2_reclaim_pairing(nc_rows15, nc_rows1h, clean_sample, a2p)
    except cs.MatrixNegativeControlError as exc:
        a2_clean_err = str(exc)
    shuffled = list(clean_sample)
    random.Random(int(a2p.get("nc_shuffle_seed", prereg["bootstrap"]["candidate_seeds"]["A2"]))).shuffle(shuffled)
    if len(shuffled) >= 2 and [s["signal_bar_open_ts"] for s in shuffled] == [s["signal_bar_open_ts"] for s in clean_sample]:
        shuffled[0], shuffled[1] = shuffled[1], shuffled[0]
    a2_nc = _catch_matrix_nc(lambda: cs.verify_a2_reclaim_pairing(nc_rows15, nc_rows1h, shuffled, a2p), "A2_ASSERT_RECLAIM_PAIRING_INTACT")
    a2_pc = run_a2_synthetic_positive_control(a2p)

    # shuffled-pairing net expectancy descriptive sensitivity (120 real signals, rotate pairing offset by 17)
    base_sample_sigs = exp_nc_sigs[:120]
    clean_sim_rows = []
    shuf_sim_rows = []
    n_sp = len(base_sample_sigs)
    if n_sp >= 20:
        for k, s in enumerate(base_sample_sigs):
            s_clean = s
            s_shuf_ts = base_sample_sigs[(k + 17) % n_sp]["signal_bar_open_ts"]
            # simulate shuffled pairing: keep signal side, assign mismatched bar's open/fill timestamps
            rc_row, _ = _legacy_exit_and_row(
                position_id=f"A2PClean-{k}", symbol=nc_sym, side=s_clean["side"],
                signal_bar_open_ts=int(s_clean["signal_bar_open_ts"]), decision_ts=int(s_clean["signal_bar_open_ts"]) + 900,
                fill_ts=int(s_clean["expected_fill_time"]), qty=float(a2p["notional_usdt"]) / float(ctx.bars15[nc_sym][ctx.fill_bar_idx_15m(nc_sym, int(s_clean["expected_fill_time"]))]["o"]),
                stop_pct=float(a2p["stop_pct_fixed"]), stop_pct_source="prereg.A2.stop_pct_fixed", ctx=ctx,
            )
            if rc_row is not None:
                clean_sim_rows.append(rc_row)
            # mismatched ts
            fake_sig_ts = int(s_shuf_ts)
            fake_fill = fake_sig_ts + 900
            if EXP_START_TS <= fake_fill < ctx.lockbox_entry_end:
                fi_sh = ctx.fill_bar_idx_15m(nc_sym, fake_fill)
                if fi_sh is not None:
                    rs_row, _ = _legacy_exit_and_row(
                        position_id=f"A2PSHuf-{k}", symbol=nc_sym, side=s_clean["side"],
                        signal_bar_open_ts=fake_sig_ts, decision_ts=fake_fill, fill_ts=fake_fill,
                        qty=float(a2p["notional_usdt"]) / float(ctx.bars15[nc_sym][fi_sh]["o"]),
                        stop_pct=float(a2p["stop_pct_fixed"]), stop_pct_source="prereg.A2.stop_pct_fixed", ctx=ctx,
                    )
                    if rs_row is not None:
                        shuf_sim_rows.append(rs_row)
    clean_m = compute_metrics_from_csv_rows(clean_sim_rows, n_boot=ctx.n_boot, seed=12345)
    shuf_m = compute_metrics_from_csv_rows(shuf_sim_rows, n_boot=ctx.n_boot, seed=12346)

    nc_all_ok = bool(a2_clean_ok and a2_nc["caught"] and a2_nc["code_matched"] and a2_pc["status"] == "PASS")
    res = _base_result(cid, prereg, prereg_file_sha)
    res["experiment_tier"] = "ENTRY_EXPERIMENT"
    res["name"] = "A2 1h trend + 15m EMA20 pullback/reclaim entry (fixed legacy exit)"
    res["primary_variable"] = "entry signal rule changed to 1h trend + 15m EMA20 pullback-reclaim; exit fixed legacy"
    res["formula_and_timing"] = {
        "signal_rule": "LONG: 1h EMA20_1h>EMA50_1h (last completed 1h close_ts <= decision_ts) and close[i-1] < EMA20[i-1] and close[i] > EMA20[i] and min(low[i-L+1..i]) <= EMA20[i] + tol*ATR14[i]; mirror for SHORT",
        "params_from_prereg": {k: v for k, v in a2p.items()},
        "lag_cost_formula": "lag_cost_usdt = side_sign*(fill_price - signal_close)*qty (positive = adverse; SHORT selling lower than signal close is adverse)",
        "non_overlap_rule": "per symbol next fill_bar_open_ts >= prev position exit_bar_open_ts + 900 else skipped POSITION_ALREADY_OPEN",
    }
    res["t1_drift_metrics"] = _compute_forward_drifts(ctx, trade_rows, horizons_bars=[4, 8, 16])
    res["pairing_integrity_checks"] = {
        "shuffled_pairing_net_expectancy_descriptive": {
            "descriptive_only": True, "warning": "Random/mismatched pairing PnL sign is NOT relied on as negative-control proof; assertion red is proof.",
            "clean_sample_net_mean": clean_m["net_mean"], "clean_sample_n": clean_m["n_positions"],
            "shuffled_pairing_sample_net_mean": shuf_m["net_mean"], "shuffled_sample_n": shuf_m["n_positions"],
        }
    }
    res["positive_controls"] = a2_pc
    res["negative_controls"] = {
        "status": "PASS" if nc_all_ok else "FAIL",
        "clean_pairing_verifier_passed": a2_clean_ok, "clean_pairing_error": a2_clean_err,
        "shuffled_pairing_nc": a2_nc,
        "negative_control_red": bool(a2_nc["caught"] and a2_nc["code_matched"]),
        "nc_symbol": nc_sym, "clean_sample_n": len(clean_sample),
    }
    _attach_metrics_and_counts(ctx, res, cid, trade_rows, skipped_rows)
    return res, trade_rows, skipped_rows, {}


def a0p_lev(ctx: _Context) -> float:
    return float(ctx.prereg["candidate_definitions"]["A0"]["leverage_ref"])


def _compute_forward_drifts(ctx: _Context, trade_rows: Sequence[Mapping[str, Any]], horizons_bars: Sequence[int]) -> dict[str, Any]:
    """T+1h(4 bars)/T+2h(8 bars, primary)/T+4h(16 bars) 从入场价起算方向对齐漂移（bps 与 USDT 净漂移；只用 pre-v2 bar close）。"""
    by_h: dict[str, Any] = {}
    for h in horizons_bars:
        drifts_bps: list[float] = []
        drifts_usdt_net_of_cost: list[float] = []
        censored = 0
        for r in trade_rows:
            rows = ctx.bars15.get(str(r["symbol"]), [])
            ts_l = ctx.t15.get(str(r["symbol"]), [])
            e_t = int(r["entry_time"])
            target_close_ts = e_t + int(h) * 900  # close time of h-th 15m bar from entry bar
            target_bar_open = target_close_ts - 900
            i = bisect.bisect_left(ts_l, target_bar_open)
            if target_bar_open >= V2_START_TS or i >= len(rows) or int(rows[i]["t"]) != target_bar_open:
                censored += 1
                continue
            ctx.touch_bar(int(rows[i]["t"]), 900)
            p_end = float(rows[i]["c"])
            ep = float(r["entry_price"])
            sgn = _side_sign(str(r["side"]))
            bps = sgn * (p_end - ep) / ep * 1e4
            drifts_bps.append(bps)
            drifts_usdt_net_of_cost.append(sgn * (p_end - ep) * float(r["qty"]) - (float(r["fees_total"] or 0.0) + float(r["slippage_cost_total"] or 0.0)))
        lbl = {4: "T+1h", 8: "T+2h", 16: "T+4h"}.get(int(h), f"T+{int(h)}bars")
        by_h[lbl] = {
            "horizon_bars_15m": int(h), "n_computed": len(drifts_bps), "n_right_censored": censored,
            "drift_bps_mean": _mean_or_none(drifts_bps), "drift_bps_median": quantile_linear(drifts_bps, 0.5) if drifts_bps else None,
            "drift_usdt_net_of_modeled_cost_mean": _mean_or_none(drifts_usdt_net_of_cost),
            "is_primary_drift_horizon": (int(h) == 8),
            "censor_note": "uses only bar closes <= 1798272000; right-censored horizon count reported separately, never read v2 bar",
        }
    by_h["primary_drift"] = by_h.get("T+2h")
    by_h["gross_to_cost_ratio_definition"] = "ratio_of_sums = gross_pnl_sum / (fees_sum + slippage_cost_sum); mean of per-trade gross/cost reported separately in result"
    return by_h


# ---------------------------------------------------------------------------
# A3: Donchian 20/10 + ATR stop benchmark + 2 neighbor sanity checks
# ---------------------------------------------------------------------------

def _run_a3_param_set(
    ctx: _Context, params: Mapping[str, Any], notional_usdt: float, whipsaw_max_bars: int, cid_prefix: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    trade_rows: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []
    seq = 0
    lb = int(params["entry_lookback"])
    elb = int(params["exit_lookback"])
    mult = float(params["stop_atr_mult"])
    aper = int(params["atr_period"])
    a3_cfg = ctx.prereg["candidate_definitions"]["A3"]
    non_overlap_cfg = bool(a3_cfg["non_overlap_per_symbol"])
    lev_ref_cfg = float(a3_cfg["leverage_ref"])
    atr_rank_lookback = int(params["entry_lookback"])
    for sym in sorted(ctx.bars15.keys()):
        rows15 = ctx.bars15[sym]
        sigs = cs.generate_a3_signals(rows15, params, sym)
        ctx.touch_bar(int(rows15[-1]["t"]), 900)
        busy_until = 0
        max_excl = len(rows15)
        atr_arr = ctx.atr15_cached(sym, aper)
        for s in sigs:
            if int(s["signal_bar_close_ts"]) < EXP_START_TS:
                continue
            t_sig = int(s["signal_bar_open_ts"])
            decision_ts = int(s["decision_time"])
            fill_ts = int(s["expected_fill_time"])
            pinfo = _pool_info(ctx.pool, sym, fill_ts, fill_ts, "GATE")
            if fill_ts >= ctx.lockbox_entry_end:
                seq += 1
                skipped_rows.append(_pool_skip_dict(cid_prefix, seq, sym, s["side"], pinfo, t_sig, fill_ts, "OUTSIDE_ELIGIBLE_ENTRY_WINDOW", "fill outside eligible window"))
                continue
            fi = ctx.fill_bar_idx_15m(sym, fill_ts)
            if fi is None:
                seq += 1
                skipped_rows.append(_pool_skip_dict(cid_prefix, seq, sym, s["side"], pinfo, t_sig, fill_ts, "NO_NEXT_BAR_FILL_BEFORE_V2_CUTOFF", "fill bar absent"))
                continue
            if not pinfo["pool_gate_ok"]:
                seq += 1
                skipped_rows.append(_pool_skip_dict(cid_prefix, seq, sym, s["side"], pinfo, t_sig, fill_ts, "OUT_OF_POOL_AT_ENTRY", "not in manifest pool at entry"))
                continue
            if non_overlap_cfg and fill_ts < busy_until:
                seq += 1
                skipped_rows.append(_pool_skip_dict(cid_prefix, seq, sym, s["side"], pinfo, t_sig, fill_ts, "POSITION_ALREADY_OPEN", f"fill_ts {fill_ts} < busy_until {busy_until} (non_overlap_per_symbol={non_overlap_cfg})"))
                continue
            qty = float(notional_usdt) / float(rows15[fi]["o"])
            sim = cs.simulate_a3_position(
                rows15, fi, s["side"], mult, elb, max_excl, qty=qty, atr_period=aper,
                gap_through_stop=False, atr_value_at_signal=float(s["atr_at_signal"]),
            )
            ctx.touch_bar(int(sim["last_bar_open_ts_used"]), 900)
            # reverse channel PIT spot verify on simulated reverse exit if applicable
            ep = float(sim["entry_price"])
            xp = float(sim["exit_price"])
            ql = qty
            exit_reason = str(sim["exit_reason"])
            legs_out = [(ql, xp, exit_reason)]
            side = s["side"]
            ctx.touch_bar(fi, 900)
            ctx.touch_bar(fi - 1, 900)
            # funding overlay
            fov = funding_overlay_for_holding(side, qty, ep, fill_ts, int(sim["exit_bar_ts"]), ctx.funding_sched_for(sym))
            # regime at entry
            ereg = ctx.regime_at_decision(decision_ts)
            # whipsaw: closed within whipsaw_max_bars and (stop hit or net after base cost < 0)
            # compute cost gap stress net via gap_through_stop=True (read same bars only)
            sim_gap = cs.simulate_a3_position(
                rows15, fi, side, mult, elb, max_excl, qty=qty, atr_period=aper,
                gap_through_stop=True, atr_value_at_signal=float(s["atr_at_signal"]),
            )
            ctx.touch_bar(int(sim_gap["last_bar_open_ts_used"]), 900)
            # Descriptive ATR percentile rank window uses A3's OWN entry_lookback key (never borrows A9 atr_pct_lookback_bars);
            # window ends at signal bar index (fi-1) exclusive, i.e. strictly prior bars only. Not used for filtering.
            prior_vals = [v for v in atr_arr[max(0, fi - 1 - atr_rank_lookback):fi - 1] if v is not None]
            cur_atr = float(sim["atr_at_signal"])
            atr_rank = (sum(1 for v in prior_vals if v < cur_atr) / len(prior_vals)) if prior_vals else None
            row = _position_trade_row_from_legs(
                position_id=f"{cid_prefix}-{sym}-{t_sig}-{side}", symbol=sym, side=side, qty=qty,
                entry_price=ep, entry_t=fill_ts, exit_t=int(sim["exit_bar_ts"]), exit_legs=legs_out,
                exit_reason_last=exit_reason, right_censored=bool(sim["right_censored"]),
                holding_bars=int(sim["holding_bars"]), initial_stop_price=float(sim["stop_price"]),
                mfe=float(sim["mfe_usdt"]), mae=float(sim["mae_usdt"]),
                touched_tp=1 if (sim["initial_risk_usdt"] and sim["mfe_usdt"] >= sim["initial_risk_usdt"]) else 0,
                ctx=ctx,
                compute_gap_net=None,
                extra={
                    "signal_bar_open_ts": t_sig, "decision_time": decision_ts, "expected_fill_time": fill_ts,
                    "initial_risk_usdt": float(sim["initial_risk_usdt"]), "stop_price": float(sim["stop_price"]),
                    "funding_cashflow": fov["funding_cashflow"], "funding_status": fov["funding_status"],
                    "funding_settlement_count": fov["funding_settlement_count"], "entry_regime": ereg,
                    "atr_at_signal": cur_atr, "atr_pct_rank": atr_rank, "leverage_ref": lev_ref_cfg,
                },
            )
            # compute gap stress net directly on base fees/slip from sim_gap exit price
            gap_exit_p = float(sim_gap["exit_price"])
            base_gross = _gross(side, ep, xp, qty)
            base_costs = row["fees_total"] + row["slippage_cost_total"]
            gap_gross = _gross(side, ep, gap_exit_p, qty)
            row["cost_gap_net"] = gap_gross - base_costs
            row["_whipsaw_flag"] = 1 if (int(sim["holding_bars"]) <= whipsaw_max_bars and (exit_reason.startswith("INITIAL_STOP") or row["net_pnl_full"] < 0)) else 0
            trade_rows.append(row)
            busy_until = int(sim["exit_bar_ts"]) + 900
    return trade_rows, skipped_rows, {}


def build_a3(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    cid = "A3"
    a3p = prereg["candidate_definitions"]["A3"]
    base_params = dict(a3p["base_params"])
    neighbors = [dict(x) for x in a3p["neighbor_param_sets"]]
    whipsaw_max = int(a3p["whipsaw_max_bars"])
    base_rows, base_skips, _ = _run_a3_param_set(ctx, base_params, float(a3p["notional_usdt"]), whipsaw_max, "A3")
    # 注：A3 atr_pct_rank 仅描述性附加列（窗口改用 A3 自身 base_params.entry_lookback，来源写入 result），不影响过滤/成交/绩效

    sanity_sets = []
    seed_base = int(prereg["bootstrap"]["candidate_seeds"]["A3"])
    for idx, pset in enumerate([base_params] + neighbors):
        if idx == 0:
            rws = base_rows
        else:
            rws, _sk, _ = _run_a3_param_set(ctx, pset, float(a3p["notional_usdt"]), whipsaw_max, f"A3N{idx}")
        m = compute_metrics_from_csv_rows(rws, n_boot=ctx.n_boot, seed=seed_base + idx * 31, min_n_blocks_reference=ctx.min_n_blocks_ref, mde_max_reference=ctx.mde_max_ref)
        cs_sum = _cost_scenarios_summary_from_rows(rws, "base", "UNKNOWN")
        sanity_sets.append({
            "params": pset, "parameter_role": "SANITY_CHECK_NOT_FOR_SELECTION",
            "family_role": "BASE_PRIMARY_ARM_USED_IN_MATRIX_ROW" if idx == 0 else "NEIGHBOR_SANITY_CHECK_NOT_USED_FOR_SELECTION",
            "is_primary": (idx == 0), "metrics": m,
            "n_positions": m["n_positions"], "cluster_n": m["cluster_n"], "net_mean": m["net_mean"], "net_sum": m["net_sum"],
            "ci_low": m["ci_low"], "ci_high": m["ci_high"], "mde": m["mde"],
            "cost_P90_net_mean": cs_sum["P90"]["net_mean"],
        })

    # regime breakdown on BTC 1h regime labels (15m arm primary; timeframe never mixed in one arm)
    regime_bd = {}
    for lab in cs.REGIME_LABELS:
        sub = [r for r in base_rows if r.get("entry_regime") == lab]
        regime_bd[lab] = {"n_positions": len(sub), "net_mean": _mean_or_none([r["net_pnl_full"] for r in sub]), "net_sum": (sum(r["net_pnl_full"] for r in sub) if sub else None)}
    days_span = (ctx.lockbox_entry_end - EXP_START_TS) / 86400.0
    nets = [r["net_pnl_full"] for r in base_rows]
    top10_n = max(1, int(math.ceil(len(nets) * 0.10))) if nets else 0
    whipsaw_rate = (sum(int(r.get("_whipsaw_flag") or 0) for r in base_rows) / len(base_rows)) if base_rows else None

    # negative controls on BTCUSDT real slice
    nc_sym = "BTCUSDT"
    bars = ctx.bars15[nc_sym]
    sigs_all = cs.generate_a3_signals(bars, base_params, nc_sym)
    exp_sigs = [s for s in sigs_all if EXP_START_TS <= int(s["expected_fill_time"]) < ctx.lockbox_entry_end]
    clean_sample = exp_sigs[:80]
    clean_ok = cs.verify_a3_signals_match_recomputed(bars, clean_sample, base_params)
    shuf = list(clean_sample)
    random.Random(seed_base).shuffle(shuf)
    if len(shuf) >= 2 and [s["signal_bar_open_ts"] for s in shuf] == [s["signal_bar_open_ts"] for s in clean_sample]:
        shuf[0], shuf[1] = shuf[1], shuf[0]
    nc_shuffle = _catch_matrix_nc(lambda: cs.verify_a3_signals_match_recomputed(bars, shuf, base_params), "A3_ASSERT_BREAKOUT_SIGNAL_BAR_PAIRING")
    # future channel NC: attach channel computed over future bars [i+1:i+1+lb]
    s0 = dict(clean_sample[0])
    ts_b = [b["t"] for b in bars]
    i0 = bisect.bisect_left(ts_b, int(s0["signal_bar_open_ts"]))
    lb = int(base_params["entry_lookback"])
    u_fut = max(b["h"] for b in bars[i0 + 1:i0 + 1 + lb])
    l_fut = min(b["l"] for b in bars[i0 + 1:i0 + 1 + lb])
    bad_fut = dict(s0, upper_channel=u_fut, lower_channel=l_fut, channel_max_source_open_ts=int(bars[i0 + lb]["t"]))
    clean_chan_ok = cs.verify_a3_channel_pit(bars, s0, lb)
    nc_fut = _catch_matrix_nc(lambda: cs.verify_a3_channel_pit(bars, bad_fut, lb), "A3_ASSERT_CHANNEL_PIT_NO_FUTURE_BAR")
    # reverse channel clean PIT check
    j_rev = i0 + 15
    u_r, l_r = ph.donchian_prior_channel(bars, j_rev, int(base_params["exit_lookback"]))
    rev_clean_ok = cs.verify_a3_reverse_channel_pit(bars, j_rev, int(base_params["exit_lookback"]), u_r, l_r)

    # count mismatches on real clean signals when timestamps shifted by 1 bar
    shifted_ts = [dict(s, signal_bar_open_ts=int(s["signal_bar_open_ts"]) - 900) for s in clean_sample[:20]]

    res = _base_result(cid, prereg, prereg_file_sha)
    res["experiment_tier"] = "ENTRY_EXPERIMENT"
    res["name"] = "A3 Donchian 20/10 + 2xATR stop benchmark family"
    res["primary_variable"] = "Donchian 20/10 breakout + ATR stop/reverse exit benchmark family (single family benchmark)"
    res["sanity_check_param_sets"] = sanity_sets
    res["base_params"] = base_params
    res["neighbor_param_sets"] = neighbors
    res["neighbor_param_set_count"] = len(neighbors)
    res["total_param_sets_n"] = 3
    res["parameter_role"] = "SANITY_CHECK_NOT_FOR_SELECTION"
    res["selection_from_sanity_checks_performed"] = False
    res["a3_rule_param_sources"] = {
        "non_overlap_per_symbol": "candidate_definitions.A3.non_overlap_per_symbol",
        "leverage_ref": "candidate_definitions.A3.leverage_ref",
        "atr_period": "candidate_definitions.A3.base_params.atr_period (neighbor sets use their own params.atr_period)",
        "atr_pct_rank_lookback": "candidate_definitions.A3.base_params.entry_lookback",
        "atr_pct_rank_note": "atr_pct_rank is a descriptive CSV column only (prior A3 entry_lookback ATR values excluding signal bar); not used for entry filtering, position sizing, or metrics, and no longer borrows A9 atr_pct_lookback_bars.",
    }
    res["a3_specific_diagnostics"] = {
        "trade_frequency_per_day": (len(base_rows) / days_span if days_span > 0 else None),
        "mean_holding_bars": _mean_or_none([float(r["holding_bars"]) for r in base_rows]),
        "mean_holding_hours": (_mean_or_none([float(r["holding_bars"]) * 0.25 for r in base_rows])),
        "whipsaw_rate": whipsaw_rate,
        "whipsaw_definition": f"holding_bars <= {whipsaw_max} AND (initial stop hit OR net_pnl_full < 0)",
        "right_tail": {
            "top_10pct_mean_net": (_mean_or_none(sorted(nets, reverse=True)[:top10_n]) if nets else None),
            "max_net": (max(nets) if nets else None), "p95_net": quantile_linear(nets, 0.95) if nets else None,
        },
        "left_tail_5pct": quantile_linear(nets, 0.05) if nets else None,
        "regime_breakdown_15m_primary_by_btc_1h_regime": regime_bd,
        "timeframe_note": "Primary A3 arm and signal/exit simulation strictly on 15m; BTC 1h used ONLY for regime label annotation of trades (no timeframe mixing inside signal rule).",
        "market_regime_dependency_note": ("regime bucket net means have mixed signs (regime-dependent)" if len({("pos" if (v["net_mean"] or 0) > 0 else "neg") for v in regime_bd.values() if v["n_positions"] > 0}) > 1 else "regime bucket net means same sign on non-empty buckets"),
        "year_diversity_status": "NOT_EVALUATED_SINGLE_YEAR_2026",
        "gross_vs_net_and_cost_stress_note": "cost scenarios in cost_scenarios and per-trade cost_*_net columns; cost_gap_net = gap_through_stop=True stop fill price with base itemized fees/slippage.",
        "touched_tp_semantics": "touched_tp = 1 when max favorable excursion >= 1 initial-risk unit (1R), NOT legacy TP; compare with win_rate separately",
        "reverse_channel_pit_clean_check": rev_clean_ok,
    }
    res["positive_controls"] = {
        "status": "PASS" if (clean_ok and clean_chan_ok and rev_clean_ok) else "FAIL",
        "clean_signal_pairing_passed": clean_ok, "clean_channel_pit_passed": clean_chan_ok,
        "clean_reverse_channel_pit_passed": rev_clean_ok, "sample_clean_n": len(clean_sample),
    }
    all_nc_ok = bool(nc_shuffle["caught"] and nc_shuffle["code_matched"] and nc_fut["caught"] and nc_fut["code_matched"] and clean_ok and clean_chan_ok)
    res["negative_controls"] = {
        "status": "PASS" if all_nc_ok else "FAIL",
        "shuffled_signal_pairing": nc_shuffle,
        "future_channel_window": nc_fut,
        "negative_control_red": all_nc_ok,
        "shifted_signal_timestamps_sample_n": len(shifted_ts),
    }
    # strip helper key before attach/write
    for r in base_rows:
        r.pop("_whipsaw_flag", None)
    _attach_metrics_and_counts(ctx, res, cid, base_rows, base_skips)
    return res, base_rows, base_skips, {}


# ---------------------------------------------------------------------------
# A4: cross-sectional residual long-short sleeve (two independent arms, per-leg rows)
# ---------------------------------------------------------------------------

TRADEABILITY_SKIP_FIELDS = [
    "skip_id", "candidate_id", "symbol", "side", "signal_bar_open_ts", "decision_time", "expected_fill_time",
    "reason_code", "detail", "prior_15m_bar_ts", "prior_15m_range_bps", "prior_15m_quote_volume_usdt",
    "min_quote_volume_usdt", "max_range_bps", "tradeability_status",
]

A9_POTENTIAL_FIELDS = [
    "event_id", "symbol", "breakout_bar_ts", "direction", "prior_high_N", "prior_low_N",
    "volume_ratio", "triggered_reversal", "trigger_bar_ts", "non_trigger_reason_code",
    "final_disposition", "final_reason_code",
]


def _leg_mfe_mae_1h(rows1h: Sequence[Mapping[str, Any]], fi1h: int, last_idx: int, side: str, entry_p: float, qty: float) -> tuple[float, float]:
    mfe_p = 0.0
    mae_p = 0.0
    for j in range(fi1h, max(fi1h, last_idx) + 1):
        h, l = float(rows1h[j]["h"]), float(rows1h[j]["l"])
        if side == "LONG":
            mfe_p = max(mfe_p, h - entry_p)
            mae_p = max(mae_p, entry_p - l)
        else:
            mfe_p = max(mfe_p, entry_p - l)
            mae_p = max(mae_p, h - entry_p)
    return mfe_p * qty, mae_p * qty


def _batch_exposures(leg_notional_side: Sequence[tuple[str, float, float | None]]) -> dict[str, float]:
    long_not = sum(n for s, n, _b in leg_notional_side if s == "LONG")
    short_not = sum(n for s, n, _b in leg_notional_side if s == "SHORT")
    long_beta = sum(n * float(b) for s, n, b in leg_notional_side if s == "LONG" and b is not None)
    short_beta = sum(abs(n) * float(b) for s, n, b in leg_notional_side if s == "SHORT" and b is not None)
    net_dollar = long_not - short_not
    return {
        "long_bucket_notional_usdt": long_not, "short_bucket_abs_notional_usdt": short_not,
        "net_dollar_exposure_usdt": net_dollar, "leg_notional_imbalance_usdt": abs(net_dollar),
        "portfolio_beta_exposure": (long_beta - short_beta), "leg_beta_imbalance": abs(long_beta - short_beta),
    }


def build_a4(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    cid = "A4"
    a4p = prereg["candidate_definitions"]["A4"]
    arms = list(a4p["arms"])
    primary_arm = str(a4p["primary_arm"])
    cand_seed = int(prereg["bootstrap"]["candidate_seeds"]["A4"])
    arm_seeds = {arm: (cand_seed if arm == primary_arm else cand_seed + 777) for arm in arms}
    W = int(a4p["beta_window"])
    L = int(a4p["resid_lookback_L"])
    K = int(a4p["top_bottom_K"])
    z_entry = float(a4p["mean_reversion_z_entry"])
    step_h = int(a4p["rebalance_every_bars"])
    H_bars = int(a4p["holding_H_bars"])
    notional_target = float(a4p["notional_per_leg_usdt"])
    part_cap = float(a4p["participation_cap"])
    min_leg_notional = float(a4p["min_leg_notional_usdt"])
    lev_ref = float(a4p["leverage_ref"])

    symbols = sorted(s for s in ctx.bars1h if s != "BTCUSDT")
    beta_maps: dict[str, dict[int, dict[str, Any] | None]] = {}
    for sym in symbols:
        beta_maps[sym] = cs.compute_pit_betas(ctx.btc1h, ctx.bars1h[sym], a4p)

    # Residual return per bar timestamp t using point-in-time historical beta_t (never full-window beta backfilled)
    resid_by_sym: dict[str, dict[int, float]] = {s: {} for s in symbols}
    for sym in symbols:
        for t, rec in beta_maps[sym].items():
            if rec is not None and rec.get("beta") is not None and rec.get("r_btc") is not None and rec.get("r_asset") is not None:
                resid_by_sym[sym][int(t)] = float(rec["r_asset"]) - float(rec["beta"]) * float(rec["r_btc"])

    btc_t1h = [int(b["t"]) for b in ctx.btc1h]
    # 1h grid signal bar i: bar open t_sig, close = decision_ts = t_sig + 3600 = next 1h bar open fill_ts
    grids: list[tuple[int, int]] = []
    for i, t in enumerate(btc_t1h):
        decision_ts = t + 3600
        if decision_ts % (step_h * 3600) != 0:
            continue
        fill_ts = t + 3600
        if fill_ts < EXP_START_TS or fill_ts >= ctx.lockbox_entry_end:
            continue
        if i < max(W, L):
            continue
        grids.append((i, decision_ts))

    trade_rows: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []
    batch_records: list[dict[str, Any]] = []
    seq = 0
    resid_std_zero_skips = 0
    leg_cap_excess_total = 0.0
    max_beta_close_minus_decision = None
    # Aggregate candidate funnel counters (Obs 5): disjoint symbol-grid exclusions + arm-level unselected breakdown
    grid_excl_counts = {
        "excluded_missing_signal_bar_or_warmup": 0,
        "excluded_fill_bar_unavailable_or_post_v2": 0,
        "excluded_out_of_pool_at_entry": 0,
        "excluded_beta_unavailable": 0,
        "excluded_residual_window_incomplete": 0,
        "excluded_residual_std_zero": 0,
    }
    valid_residual_sym_grid_n = 0
    arm_topk_excess_unselected_n = 0
    arm_side_imbalance_dropped_n = 0
    arm_selected_leg_intentions_n = 0

    for i, decision_ts in grids:
        t_sig = int(btc_t1h[i])
        fill_ts = decision_ts  # next 1h open equals prior 1h close boundary
        # candidate selection pool + capacity + residual stats at decision_ts
        selected_by_arm: dict[str, list[tuple[str, str, float, float | None]]] = {arm: [] for arm in arms}
        exposure_inputs: dict[str, list[tuple[str, float, float | None]]] = {arm: [] for arm in arms}
        cap_batch_excess: dict[str, float] = {arm: 0.0 for arm in arms}
        for sym in symbols:
            rows1h = ctx.bars1h[sym]
            ts1h = ctx.t1h[sym]
            j_sig = bisect.bisect_left(ts1h, t_sig)
            if j_sig >= len(rows1h) or int(rows1h[j_sig]["t"]) != t_sig or j_sig < L:
                grid_excl_counts["excluded_missing_signal_bar_or_warmup"] += 1
                continue
            ctx.touch_bar(int(rows1h[j_sig]["t"]), 3600)
            fi1h = bisect.bisect_left(ts1h, fill_ts)
            if fi1h >= len(rows1h) or int(rows1h[fi1h]["t"]) != fill_ts or fi1h + 3600 > V2_START_TS:
                grid_excl_counts["excluded_fill_bar_unavailable_or_post_v2"] += 1
                continue
            ctx.touch_bar(int(rows1h[fi1h]["t"]), 3600)
            pinfo = _pool_info(ctx.pool, sym, fill_ts, fill_ts, "GATE")
            if not pinfo["pool_gate_ok"]:
                grid_excl_counts["excluded_out_of_pool_at_entry"] += 1
                continue
            brec = beta_maps[sym].get(t_sig)
            if brec is None or brec.get("beta") is None:
                grid_excl_counts["excluded_beta_unavailable"] += 1
                continue
            # PIT beta check at decision_ts
            cs.verify_a4_beta_pit(brec, decision_ts)
            diff_close = int(brec["max_source_close_ts"]) - int(decision_ts)
            max_beta_close_minus_decision = diff_close if max_beta_close_minus_decision is None else max(max_beta_close_minus_decision, diff_close)
            # capacity: trailing 24 completed 1h bars ending at signal bar j_sig inclusive (all closed <= decision_ts)
            qv_24h = sum(float(rows1h[k]["qv"]) for k in range(max(0, j_sig - 23), j_sig + 1))
            cap_notional = min(notional_target, part_cap * qv_24h)
            excess = max(0.0, notional_target - cap_notional)
            leg_notional = cap_notional
            # residual window [j_sig-L+1 .. j_sig]
            r_win = [resid_by_sym[sym].get(int(rows1h[k]["t"])) for k in range(j_sig - L + 1, j_sig + 1)]
            if any(v is None for v in r_win):
                grid_excl_counts["excluded_residual_window_incomplete"] += 1
                continue
            r_vals = [float(v) for v in r_win]
            sd = statistics.pstdev(r_vals)
            if sd <= 0 or not math.isfinite(sd):
                resid_std_zero_skips += 1
                grid_excl_counts["excluded_residual_std_zero"] += 1
                continue
            valid_residual_sym_grid_n += 1
            mean_r = sum(r_vals) / L
            z = (r_vals[-1] - mean_r) / sd
            tc_sum = sum(r_vals)
            info_entry = (sym, leg_notional, qv_24h, float(brec["beta"]), z, tc_sum, excess, pinfo, fi1h, j_sig)
            # MR: z >= z_entry -> SHORT, z <= -z_entry -> LONG; top-K by |z| per side
            if z <= -z_entry:
                mr_side = ("LONG", info_entry)
            elif z >= z_entry:
                mr_side = ("SHORT", info_entry)
            else:
                mr_side = None
            for arm in arms:
                if arm == "residual_trend_continuation":
                    if tc_sum > 0:
                        direction, score = "LONG", abs(tc_sum)
                    elif tc_sum < 0:
                        direction, score = "SHORT", abs(tc_sum)
                    else:
                        continue
                    selected_by_arm[arm].append((direction, sym, score, info_entry))  # type: ignore[arg-type]
                elif arm == "residual_mean_reversion":
                    if mr_side is not None:
                        direction = mr_side[0]
                        selected_by_arm[arm].append((direction, sym, abs(z), info_entry))  # type: ignore[arg-type]

        for arm in arms:
            all_longs = sorted([x for x in selected_by_arm[arm] if x[0] == "LONG"], key=lambda x: (-x[2], x[1]))
            all_shorts = sorted([x for x in selected_by_arm[arm] if x[0] == "SHORT"], key=lambda x: (-x[2], x[1]))
            longs = all_longs[:K]
            shorts = all_shorts[:K]
            arm_topk_excess_unselected_n += (len(all_longs) - len(longs)) + (len(all_shorts) - len(shorts))
            pair_id = f"A4-{arm}-T{fill_ts}"
            batch_leg_pairs: list[tuple[str, str, float]] = []
            if not longs or not shorts:
                dropped_imb = len(longs) + len(shorts)
                arm_side_imbalance_dropped_n += dropped_imb
                batch_records.append({"pair_id": pair_id, "arm": arm, "fill_ts": fill_ts, "status": "NO_SIGNAL_NO_TRADE", "long_candidates": len(longs), "short_candidates": len(shorts), "arm_side_imbalance_dropped_legs": dropped_imb})
                continue
            arm_selected_leg_intentions_n += len(longs) + len(shorts)
            chosen = [("LONG", x) for x in longs] + [("SHORT", x) for x in shorts]
            chosen_leg_summary = []
            for side, tup in chosen:
                sym = tup[1]
                _dir, _s, _score, info_entry = tup  # type: ignore[misc]
                _sym0, leg_notional, qv_24h, beta_v, z_v, tc_v, excess, pinfo, fi1h, j_sig = info_entry  # type: ignore[misc]
                rows1h = ctx.bars1h[sym]
                last_idx = min(len(rows1h) - 1, fi1h + H_bars - 1)
                # exit at open of bar fi1h + H_bars if strictly pre-v2 close else admin MTM at last pre-v2 1h close
                exit_idx = fi1h + H_bars
                if exit_idx < len(rows1h) and int(rows1h[exit_idx]["t"]) + 3600 <= V2_START_TS:
                    p_exit = float(rows1h[exit_idx]["o"])
                    exit_t = int(rows1h[exit_idx]["t"])
                    exit_reason = "FIXED_H_BARS_1H_NEXT_OPEN_EXIT"
                    right_cens = False
                    last_touch_idx = exit_idx - 1
                else:
                    last_b = rows1h[-1]
                    ctx.touch_bar(int(last_b["t"]), 3600)
                    p_raw = float(last_b["c"])
                    # 10bps adverse close cost on admin MTM
                    p_exit = p_raw * (1.0 - 0.001) if side == "LONG" else p_raw * (1.0 + 0.001)
                    exit_t = int(last_b["t"])
                    exit_reason = "ADMIN_PRE_V2_CUTOFF_MTM"
                    right_cens = True
                    last_touch_idx = len(rows1h) - 1
                for bj in range(fi1h, last_touch_idx + 1):
                    ctx.touch_bar(int(rows1h[bj]["t"]), 3600)
                ep = float(rows1h[fi1h]["o"])
                qty = leg_notional / ep
                fov = funding_overlay_for_holding(side, qty, ep, fill_ts, exit_t, ctx.funding_sched_for(sym))
                mfe, mae = _leg_mfe_mae_1h(rows1h, fi1h, last_touch_idx, side, ep, qty)
                seq += 1
                if leg_notional < min_leg_notional:
                    skipped_rows.append(_pool_skip_dict(cid, seq, sym, side, pinfo, t_sig, fill_ts, "CAPACITY_CAP_LEG_NOTIONAL_BELOW_MIN", f"leg_notional={leg_notional:.4f} < {min_leg_notional}"))
                    continue
                if fill_ts >= ctx.lockbox_entry_end:
                    skipped_rows.append(_pool_skip_dict(cid, seq, sym, side, pinfo, t_sig, fill_ts, "NO_NEXT_BAR_FILL_BEFORE_V2_CUTOFF", "fill at/after pre-v2 lockbox end"))
                    continue
                pos_id = f"{pair_id}-{sym}-{side}"
                row = _position_trade_row_from_legs(
                    position_id=pos_id, symbol=sym, side=side, qty=qty, entry_price=ep, entry_t=fill_ts, exit_t=exit_t,
                    exit_legs=[(qty, p_exit, exit_reason)], exit_reason_last=exit_reason, right_censored=right_cens,
                    holding_bars=max(1, last_touch_idx - fi1h + 1), initial_stop_price=None, mfe=mfe, mae=mae, touched_tp=0,
                    ctx=ctx, fee_tier="UNKNOWN", compute_gap_net=None,
                    extra={
                        "arm": arm, "pair_id": pair_id, "leg_role": "LONG_BUCKET" if side == "LONG" else "SHORT_BUCKET",
                        "signal_bar_open_ts": t_sig, "decision_time": decision_ts, "expected_fill_time": fill_ts,
                        "initial_risk_usdt": None, "funding_cashflow": fov["funding_cashflow"], "funding_status": fov["funding_status"],
                        "funding_settlement_count": fov["funding_settlement_count"], "entry_regime": ctx.regime_at_decision(decision_ts),
                        "volume_24h_quote_pit": qv_24h, "capacity_truncated": bool(leg_notional < notional_target - 1e-9),
                        "leverage_ref": lev_ref,
                    },
                )
                trade_rows.append(row)
                leg_cap_excess_total += excess
                batch_leg_pairs.append((side, leg_notional, beta_v))
                chosen_leg_summary.append({"symbol": sym, "side": side, "leg_notional_usdt": leg_notional, "beta": beta_v, "position_id": pos_id, "capacity_truncated": row["capacity_truncated"]})
            exposures = _batch_exposures(batch_leg_pairs) if batch_leg_pairs else {}
            exposures["capacity_excess_usdt_batch_sum"] = sum(max(0.0, notional_target - float(x["leg_notional_usdt"])) for x in chosen_leg_summary)
            batch_records.append({
                "pair_id": pair_id, "arm": arm, "fill_ts": fill_ts, "decision_ts": decision_ts, "status": "EXECUTED_LEGS",
                "legs_executed": len(batch_leg_pairs), "legs": chosen_leg_summary, **exposures,
            })

    # Strip empty internal helper keys never stored (cleanliness)
    metrics_by_arm: dict[str, Any] = {}
    folds_by_arm: dict[str, Any] = {}
    cost_scenarios_by_arm: dict[str, Any] = {}
    for arm in arms:
        sub = [r for r in trade_rows if r["arm"] == arm]
        metrics_by_arm[arm] = compute_metrics_from_csv_rows(
            sub, n_boot=ctx.n_boot, seed=arm_seeds[arm], min_n_blocks_reference=ctx.min_n_blocks_ref, mde_max_reference=ctx.mde_max_ref,
        )
        folds_by_arm[arm] = compute_fold_metrics(
            sub, ctx.time_splits, n_boot=ctx.n_boot, seed=arm_seeds[arm] + 5000,
            min_n_blocks_reference=ctx.min_n_blocks_ref, mde_max_reference=ctx.mde_max_ref,
        )
        cost_scenarios_by_arm[arm] = _cost_scenarios_summary_from_rows(sub, "base", "UNKNOWN")

    derived_main = compute_all_derived_metrics(
        [r for r in trade_rows if r["arm"] == primary_arm], n_boot=ctx.n_boot, seed=cand_seed,
        min_n_blocks_reference=ctx.min_n_blocks_ref, mde_max_reference=ctx.mde_max_ref, time_splits=ctx.time_splits,
    )

    # Negative controls (a) future beta window, (b) shuffled beta timestamps + economic IC side-by-side (descriptive)
    nc_sym = symbols[0] if symbols else "BTCUSDT"
    clean_beta_map = cs.compute_pit_betas(ctx.btc1h, ctx.bars1h[nc_sym], a4p)
    valid_betas = [(t, r["beta"]) for t, r in sorted(clean_beta_map.items()) if r and r.get("beta") is not None]
    clean_pit_ok = True
    sample_beta = valid_betas[-200:-100] if len(valid_betas) >= 200 else valid_betas[:50]
    ts_sample = [t for t, _ in sample_beta]
    vals_sample = [float(v) for _, v in sample_beta]
    for t, v in sample_beta:
        clean_pit_ok = bool(clean_pit_ok and cs.verify_a4_beta_pit(clean_beta_map[t], int(clean_beta_map[t]["max_source_close_ts"])))
    expected_map = {t: float(clean_beta_map[t]["beta"]) for t in ts_sample}
    clean_align_ok = cs.verify_a4_beta_alignment(ts_sample, vals_sample, expected_map)
    # Future beta record: pretend bar t's beta came from future window ending at t+W*3600 (max_source_close_ts > decision_ts)
    future_beta_rec = {"t": int(sample_beta[-1][0]), "beta": float(sample_beta[-1][1]), "max_source_close_ts": int(sample_beta[-1][0]) + W * 3600, "reason_code": "SYNTHETIC_FUTURE_WINDOW_BETA"}
    decision_for_future = int(sample_beta[-1][0]) + 3600
    nc_future_beta = _catch_matrix_nc(lambda: cs.verify_a4_beta_pit(future_beta_rec, decision_for_future), "A4_ASSERT_BETA_WINDOW_PAST_ONLY")
    perm_vals = list(vals_sample)
    random.Random(cand_seed).shuffle(perm_vals)
    if perm_vals == vals_sample and len(perm_vals) >= 2:
        perm_vals[0], perm_vals[1] = perm_vals[1], perm_vals[0]
    nc_shuf_beta = _catch_matrix_nc(lambda: cs.verify_a4_beta_alignment(ts_sample, perm_vals, expected_map), "A4_ASSERT_BETA_TIMESTAMP_ALIGNMENT")

    # Descriptive IC: cross-sectional correlation of residual return at bar t with next-1h asset return,
    # comparing true per-symbol beta vs cross-sectionally permuted beta (permuted across symbols, not subtracting a constant)
    ic_clean: list[float] = []
    ic_perm: list[float] = []
    sample_grid_ts = [int(btc_t1h[i]) for i, _d in grids[::12][:60]]

    def _pearson(pp: list[tuple[float, float]]) -> float | None:
        xs = [x for x, _ in pp]
        ys = [y for _, y in pp]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        vx = sum((x - mx) ** 2 for x in xs)
        vy = sum((y - my) ** 2 for y in ys)
        if vx <= 0 or vy <= 0:
            return None
        return sum((x - mx) * (y - my) for x, y in pp) / math.sqrt(vx * vy)

    for t_sig in sample_grid_ts:
        sym_rows: list[tuple[str, float, float, float, float]] = []
        for sym in symbols[:14]:
            rows1h = ctx.bars1h[sym]
            ts1h = ctx.t1h[sym]
            js = bisect.bisect_left(ts1h, t_sig)
            brec = beta_maps[sym].get(t_sig)
            if js < 0 or js + 1 >= len(rows1h) or not brec or brec.get("beta") is None:
                continue
            r_next = float(rows1h[js + 1]["c"]) / float(rows1h[js]["c"]) - 1.0
            sym_rows.append((sym, float(brec["beta"]), float(brec["r_asset"]), float(brec["r_btc"]), r_next))
        if len(sym_rows) >= 4:
            perm_b_vals = [x[1] for x in sym_rows]
            random.Random(cand_seed + int(t_sig) % 1000003).shuffle(perm_b_vals)
            if perm_b_vals == [x[1] for x in sym_rows] and len(perm_b_vals) >= 2:
                perm_b_vals[0], perm_b_vals[1] = perm_b_vals[1], perm_b_vals[0]
            pairs_c = [(ra - b * rb, rn) for (_s, b, ra, rb, rn) in sym_rows]
            pairs_p = [(ra - pb * rb, rn) for (pb, (_s, _b, ra, rb, rn)) in zip(perm_b_vals, sym_rows)]
            c_ic = _pearson(pairs_c)
            p_ic = _pearson(pairs_p)
            if c_ic is not None:
                ic_clean.append(c_ic)
            if p_ic is not None:
                ic_perm.append(p_ic)

    # Synthetic beta=2 positive control (asset return = 2 * BTC return)
    synth_btc = _synthetic_bars([100.0 * (1.0 + 0.002 * math.sin(k / 3.0) + 0.001 * k) for k in range(140)], 1780000000, step=3600)
    synth_asset = []
    for k, b in enumerate(synth_btc):
        prev_btc_c = float(synth_btc[k - 1]["c"]) if k >= 1 else float(b["o"])
        prev_asset_c = float(synth_asset[k - 1]["c"]) if k >= 1 else 100.0
        r = (float(b["c"]) / prev_btc_c - 1.0)
        c = prev_asset_c * (1.0 + 2.0 * r)
        synth_asset.append({"t": b["t"], "o": prev_asset_c, "h": max(prev_asset_c, c) * 1.001, "l": min(prev_asset_c, c) * 0.999, "c": c, "v": 1000.0, "qv": 100000.0})
    synth_beta_map = cs.compute_pit_betas(synth_btc, synth_asset, a4p)
    synth_betas_vals = [r["beta"] for r in synth_beta_map.values() if r and r.get("beta") is not None]
    beta_2_max_err = (max(abs(v - 2.0) for v in synth_betas_vals) if synth_betas_vals else None)

    res = _base_result(cid, prereg, prereg_file_sha)
    res["experiment_tier"] = "PORTFOLIO_EXPERIMENT"
    res["name"] = "A4 residual long-short cross-sectional sleeve (TC & MR independent arms)"
    res["primary_variable"] = "residual cross-sectional signal direction (MR vs TC arms); locked primary arm = residual_mean_reversion"
    res["ledger_id"] = a4p["ledger_id"]
    res["ledger_isolation"] = {"initial_equity": float(a4p["initial_equity"]), "independent_sub_ledger": True, "never_added_to_main_ledger": True}
    res["primary_arm"] = primary_arm
    res["arms_list"] = arms
    res["metrics_by_arm"] = metrics_by_arm
    res["arms"] = metrics_by_arm
    res["metrics_row_filter"] = {"arm": primary_arm}
    res["metrics_computation_params"] = {
        "n_boot": ctx.n_boot, "seed": cand_seed, "min_n_blocks_reference": ctx.min_n_blocks_ref,
        "mde_max_reference": ctx.mde_max_ref, "primary_metrics_rows_basis": "filtered_primary_arm",
    }
    res["arm_metrics_seeds"] = arm_seeds
    res["folds"] = derived_main["folds"]
    res["folds_by_arm"] = folds_by_arm
    res["folds_sign_flip_flag"] = derived_main["folds"]["folds_sign_flip_flag"]
    res["fold_sign_warning"] = derived_main["folds"].get("fold_sign_warning")
    res["fold_time_splits"] = {k: {"start_ts": int(ctx.time_splits[k]["start_ts"]), "end_ts": int(ctx.time_splits[k]["end_ts"])} for k in ("train", "val", "lockbox")}
    res["fragility_sensitivity_diagnostic_only"] = derived_main["fragility_sensitivity_diagnostic_only"]
    res["metrics"] = derived_main["metrics"]
    res["p_raw"] = derived_main["metrics"]["p_raw"]
    res["cost_scenarios"] = cost_scenarios_by_arm[primary_arm]
    res["cost_scenarios_by_arm"] = cost_scenarios_by_arm
    res["cost_scenarios_all_arms_combined"] = _cost_scenarios_summary_from_rows(trade_rows, "base", "UNKNOWN")
    res["primary_cost_scenario"] = "base"
    res["cost_gap_note"] = "A4 cross-sectional legs exit by time horizon (no intrabar stop leg); cost_gap_net is None by design and cost_severe_stress_net carries the cost stress scenario."
    edge_status = "UNDERPOWERED" if derived_main["metrics"]["power_reference_status"] == "UNDERPOWERED" else "NOT_ESTABLISHED"
    res["status"] = edge_status
    res["strategy_edge_status"] = edge_status
    res["power_reference_status"] = derived_main["metrics"]["power_reference_status"]
    primary_rows = [r for r in trade_rows if r["arm"] == primary_arm]
    res["n_positions"] = int(derived_main["metrics"]["n_positions"])
    res["n_skipped"] = len(skipped_rows)
    unique_pids = len({str(r["position_id"]) for r in trade_rows})
    intent_n = unique_pids + len(skipped_rows)
    res["intention_denominator_n"] = intent_n
    res["denominator_reconciliation"] = {
        "convention": "A4_LEG_AS_POSITION: each executed leg has unique position_id (1 CSV row/leg); pair_id groups a rebalance batch; skipped CSV holds 1 row per unexecuted selected leg intention. Unique leg IDs summed across arms (never blended with other ledgers).",
        "unique_position_id_n": unique_pids, "trades_csv_row_n": len(trade_rows),
        "executed_position_n_for_intention": unique_pids, "skipped_csv_row_n": len(skipped_rows),
        "primary_arm_n_positions": res["n_positions"],
        "trades_leg_row_n_by_arm": {arm: sum(1 for r in trade_rows if r["arm"] == arm) for arm in arms},
        "skipped_reason_code_histogram": dict(sorted(Counter(str(r.get("reason_code") or "") for r in skipped_rows).items())),
        "empty_reason_code_rows_n": sum(1 for r in skipped_rows if not str(r.get("reason_code") or "").strip()),
        "intention_denominator_n": intent_n,
        "formula": "intention_denominator_n = unique_position_id_n_in_trades_csv + skipped_csv_row_count",
    }
    gross_sum = res["metrics"].get("gross_pnl_sum")
    cost_sum = (res["metrics"].get("fees_sum") or 0.0) + (res["metrics"].get("slippage_cost_sum") or 0.0)
    res["gross_to_cost_ratio_sum_over_sum"] = (gross_sum / cost_sum) if (gross_sum is not None and cost_sum > 0) else None
    res["a4_diagnostics"] = {
        "rebalance_grid_n": len(grids), "batch_records_count": len(batch_records),
        "executed_batch_records_sample": [b for b in batch_records if b.get("status") == "EXECUTED_LEGS"][:30],
        "batches_no_signal_n": sum(1 for b in batch_records if b.get("status") == "NO_SIGNAL_NO_TRADE"),
        "net_dollar_exposure_mean_abs": _mean_or_none([abs(float(b["net_dollar_exposure_usdt"])) for b in batch_records if b.get("status") == "EXECUTED_LEGS" and "net_dollar_exposure_usdt" in b]),
        "portfolio_beta_exposure_mean_abs": _mean_or_none([abs(float(b["portfolio_beta_exposure"])) for b in batch_records if b.get("status") == "EXECUTED_LEGS" and "portfolio_beta_exposure" in b]),
        "residual_std_zero_symbol_grid_exclusions": resid_std_zero_skips,
        "capacity_truncated_leg_rows_n": sum(1 for r in trade_rows if r.get("capacity_truncated") in (True, "True")),
        "capacity_excess_notional_usdt_total": leg_cap_excess_total,
        "max_beta_source_close_minus_decision_s": max_beta_close_minus_decision,
        "leg_cost_column_note": "leg_cost = entry_fee+exit_fee+entry_slippage+exit_slippage+spread+impact (primary base scenario); funding_cashflow separate overlay column (ex-funding net_pnl_full, net_incl_funding_overlay bridge).",
        "alt_arm_summary_for_matrix_note": {arm: {"net_mean": metrics_by_arm[arm]["net_mean"], "net_sum": metrics_by_arm[arm]["net_sum"], "n_positions": metrics_by_arm[arm]["n_positions"], "p_raw": metrics_by_arm[arm]["p_raw"]} for arm in arms},
    }
    sym_grid_excl_sum = sum(grid_excl_counts.values())
    grid_identity_ok = (sym_grid_excl_sum + valid_residual_sym_grid_n == int(len(grids) * len(symbols)))
    arm_unsel_cats = {
        "arm_signal_eligible_exceeding_topk_unselected": int(arm_topk_excess_unselected_n),
        "arm_topk_chosen_but_dropped_by_side_imbalance": int(arm_side_imbalance_dropped_n),
    }
    all_cats = {**grid_excl_counts, **arm_unsel_cats}
    res["unselected_candidate_aggregate"] = {
        "unit_note": "categories 前 6 项按 symbol×rebalance_grid 去重计数（互斥漏斗，合计 + valid_residual_symbol_grid_points_n == grids*symbols）；后 2 项按 arm×batch 候选计数（同一 symbol 可同时属于两个 arm 的候选）。total_unselected_or_excluded_n 为 categories 各项算术和。",
        "symbol_grid_points_total_n": int(len(grids) * len(symbols)),
        "valid_residual_symbol_grid_points_n": int(valid_residual_sym_grid_n),
        "categories": {k: int(v) for k, v in all_cats.items()},
        "symbol_grid_excluded_subtotal_n": int(sym_grid_excl_sum),
        "arm_unselected_subtotal_n": int(arm_topk_excess_unselected_n + arm_side_imbalance_dropped_n),
        "arm_selected_leg_intentions_before_leg_gates_n": int(arm_selected_leg_intentions_n),
        "total_unselected_or_excluded_n": int(sum(all_cats.values())),
        "excluded_or_unselected_breakdown_sum_check": bool(grid_identity_ok and int(sum(all_cats.values())) == int(sym_grid_excl_sum + arm_topk_excess_unselected_n + arm_side_imbalance_dropped_n)),
    }
    res["beta_pit_and_negative_controls"] = {
        "synthetic_beta_2_max_abs_err": beta_2_max_err,
        "synthetic_beta_2_ok": (beta_2_max_err is not None and beta_2_max_err < 1e-6),
        "clean_beta_pit_verified_n": len(sample_beta), "clean_beta_pit_ok": clean_pit_ok, "clean_beta_alignment_ok": clean_align_ok,
        "future_beta_nc": nc_future_beta, "shuffled_beta_alignment_nc": nc_shuf_beta,
        "ic_descriptive_clean_mean": _mean_or_none(ic_clean), "ic_descriptive_shuffled_beta_mean": _mean_or_none(ic_perm),
        "ic_sample_size": len(ic_clean),
        "ic_note": "Economic IC comparison is descriptive only; causal assertion red (codes A4_ASSERT_BETA_WINDOW_PAST_ONLY and A4_ASSERT_BETA_TIMESTAMP_ALIGNMENT) is the negative control proof.",
    }
    all_nc_ok = bool(
        clean_pit_ok and clean_align_ok and beta_2_max_err is not None and beta_2_max_err < 1e-6
        and nc_future_beta["code_matched"] and nc_shuf_beta["code_matched"]
        and max_beta_close_minus_decision is not None and max_beta_close_minus_decision <= 0
    )
    res["positive_controls"] = {"status": "PASS" if (clean_pit_ok and beta_2_max_err is not None and beta_2_max_err < 1e-6) else "FAIL", "synthetic_beta_2_max_abs_err": beta_2_max_err, "clean_beta_pit_ok": clean_pit_ok}
    res["negative_controls"] = {
        "status": "PASS" if all_nc_ok else "FAIL",
        "future_beta_window_pit": nc_future_beta, "shuffled_beta_alignment": nc_shuf_beta,
        "clean_beta_verifiers_passed": bool(clean_pit_ok and clean_align_ok),
        "negative_control_red": all_nc_ok,
    }
    res["negative_control_status"] = res["negative_controls"]["status"]
    res["execution_integrity_status"] = "PASS" if all_nc_ok else "FAIL"
    res["execution_status"] = res["execution_integrity_status"]
    res["experiment_max_bar_open_ts"] = ctx.max_bar_open_read
    res["v2_oos_bar_violation_count"] = ctx.v2_violations
    assert ctx.v2_violations == 0 and ctx.max_bar_open_read < V2_START_TS
    return res, trade_rows, skipped_rows, {}


# ---------------------------------------------------------------------------
# A5: cost experiment on fixed A0 signals & fixed legacy exit (primary P90)
# ---------------------------------------------------------------------------

def build_a5(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    cid = "A5"
    a5p = prereg["candidate_definitions"]["A5"]
    primary_scen = str(a5p["primary_cost_scenario"])
    # Fixed A0 trades (identical signal/exit path) repriced at locked P90 primary scenario
    res, trade_rows, skipped_rows, _ = build_a0(
        root, ctx, prereg, prereg_file_sha, run_id, cid=cid, primary_cost_scenario=primary_scen, with_regime=False,
    )
    res["experiment_tier"] = "COST_EXPERIMENT"
    res["name"] = "A5 cost & tradeability experiment on fixed A0 signals (primary P90)"
    res["primary_variable"] = "cost scenario (base / P75 / P90 / severe_stress) on identical fixed A0 entries & legacy exits"
    res["primary_cost_scenario"] = primary_scen
    res["fee_tier"] = str(a5p.get("fee_tier", "UNKNOWN"))
    res["task3_cost_prereg_binding"] = {
        "path": a5p["task3_cost_prereg_path"],
        "prereg_sha256_expected": a5p["task3_cost_prereg_sha256"],
        "prereg_sha256_actual": ctx.cost_prereg["prereg_sha256"],
        "file_sha256_expected": a5p["task3_cost_prereg_file_sha256"],
        "file_sha256_actual": sha256_file(root / a5p["task3_cost_prereg_path"]),
        "bound_ok": (
            ctx.cost_prereg["prereg_sha256"] == a5p["task3_cost_prereg_sha256"]
            and sha256_file(root / a5p["task3_cost_prereg_path"]) == a5p["task3_cost_prereg_file_sha256"]
        ),
    }
    # Recompute metrics explicitly (trade rows already carry P90 net in net_pnl_full; keep seed deterministic and identical to verifier)
    _attach_metrics_and_counts(ctx, res, cid, trade_rows, skipped_rows)
    res["cost_scenarios"] = _cost_scenarios_summary_from_rows(trade_rows, primary_scen, "UNKNOWN")
    res["cost_model"] = {
        "primary_scenario": primary_scen, "primary_formula": "net_pnl_full = scenario_gross - scenario_fees_total - scenario_slippage_cost_total (ex funding primary); funding_cashflow & net_incl_funding_overlay reported separately",
        "fee_tier": "UNKNOWN", "scenarios_model_label": "MODELLED_NOT_OBSERVED slippage proxies from pre-v2 warmup 15m half-range quantiles (P75/P90) and severe stress multipliers from locked Task 3 cost prereg",
        "scenarios_share_fixed_signal_set": True,
    }
    res["gross_to_cost_ratio_sum_over_sum"] = (
        (res["metrics"]["gross_pnl_sum"] / ((res["metrics"]["fees_sum"] or 0.0) + (res["metrics"]["slippage_cost_sum"] or 0.0)))
        if (res["metrics"].get("gross_pnl_sum") is not None and ((res["metrics"].get("fees_sum") or 0.0) + (res["metrics"].get("slippage_cost_sum") or 0.0)) > 0) else None
    )

    # Tradeability sidecar on A5 fixed trade signals using prior closed 15m bar (signal bar itself, close == fill open)
    tr = a5p["tradeability_rule"]
    min_q = float(tr["min_entry_15m_quote_volume_usdt"])
    max_r = float(tr["max_entry_15m_range_bps_for_tradable"])
    untrade_rows: list[dict[str, Any]] = []
    tradeable_count = 0
    for idx, r in enumerate(trade_rows, 1):
        sym = str(r["symbol"])
        kts = int(r["signal_bar_open_ts"])
        ts_l = ctx.t15[sym]
        bi = bisect.bisect_left(ts_l, kts)
        if bi >= len(ctx.bars15[sym]) or int(ctx.bars15[sym][bi]["t"]) != kts:
            prior_bar = None
            rng_bps = None
            qv = None
        else:
            prior_bar = ctx.bars15[sym][bi]
            ctx.touch_bar(int(prior_bar["t"]), 900)
            rng_bps = (float(prior_bar["h"]) - float(prior_bar["l"])) / float(prior_bar["o"]) * 1e4 if float(prior_bar["o"]) > 0 else None
            qv = float(prior_bar["qv"])
        reasons = []
        if qv is None or rng_bps is None:
            reasons.append("UNTRADEABLE_PRIOR_15M_BAR_MISSING")
        else:
            if qv < min_q:
                reasons.append(str(tr["reason_codes"]["quote_volume"]))
            if rng_bps > max_r:
                reasons.append(str(tr["reason_codes"]["range"]))
        if reasons:
            rc = ";".join(reasons)
            untrade_rows.append({
                "skip_id": f"A5-TRADE-{idx:06d}", "candidate_id": cid, "symbol": sym, "side": r["side"],
                "signal_bar_open_ts": kts, "decision_time": kts + 900, "expected_fill_time": r["entry_time"],
                "reason_code": rc, "detail": "untradeable under locked 15m liquidity/range proxy; retained in A0 intention denominator (sidecar counterfactual filter, not double-added to main skipped CSV)",
                "prior_15m_bar_ts": kts, "prior_15m_range_bps": rng_bps, "prior_15m_quote_volume_usdt": qv,
                "min_quote_volume_usdt": min_q, "max_range_bps": max_r, "tradeability_status": "UNTRADEABLE",
            })
        else:
            tradeable_count += 1

    # Production classify_cost_headroom NC suite from locked Task 3 cost_scenarios_prereg.json
    ncs = ctx.cost_prereg["cost_scenarios"]["cost_gate_negative_controls"]
    base_inp = dict(ncs["baseline_input"])
    variants: dict[str, dict[str, Any]] = {
        "baseline_positive_control": {},
        "cost_double": {"cost_per_trade": float(base_inp["cost_per_trade"]) * 2.0},
        "cost_inject_large_spread": {"cost_per_trade": float(base_inp["cost_per_trade"]) + 5.0},
        "cost_missing": {"cost_per_trade": None},
        "mean_negative": {"expectancy_point": -1.0},
        "funding_missing_unknown": {"funding_status": "UNKNOWN"},
        "ci_crosses_zero": {"ci_low": -1.0},
    }
    headroom_cases = {}
    for name, ov in variants.items():
        inp = {**base_inp, **ov}
        out = classify_cost_headroom(**inp)
        headroom_cases[name] = {
            "input_overrides": ov, "input_cost_per_trade": inp.get("cost_per_trade"),
            "status": out.get("status"), "passes": out.get("passes"),
            "cost_headroom": out.get("cost_headroom", out.get("signed_headroom")),
            "result_fields_subset": {k: v for k, v in out.items() if isinstance(v, (int, float, str, bool, type(None))) and k not in ("status",)},
        }
    baseline_pass = headroom_cases["baseline_positive_control"]["status"] == "PASS"
    all_others_non_pass = all(c["status"] != "PASS" for k, c in headroom_cases.items() if k != "baseline_positive_control")
    headroom_nc_ok = bool(baseline_pass and all_others_non_pass)

    # A5 own P90 observed cost headroom descriptive (funding_required=False for ex-funding primary row, plus funding-aware version)
    fixed_intent_n = len(trade_rows) + len(skipped_rows)
    res["tradeability_gate_sidecar"] = {
        "rule_from_prereg": tr, "examined_trade_signal_n": len(trade_rows),
        "tradeable_n": tradeable_count, "untradeable_n": len(untrade_rows),
        "untradeable_share_of_a5_executed_signals": (len(untrade_rows) / len(trade_rows)) if trade_rows else None,
        "reason_code_histogram": dict(sorted(Counter(r["reason_code"] for r in untrade_rows).items())),
        "sidecar_csv_filename": "tradeability_untradeable_skipped.csv",
        "denominator_relation": "Main A5 trades.csv = ALL fixed A0 executed trades repriced at P90 (intention_denominator_n = A0 fixed trade intentions + A5 skipped). Untradeable signals are NOT removed from main trades.csv or double-counted in main skipped CSV; they are recorded 1-to-1 in sidecar CSV with UNTRADEABLE* reason codes and remain in the A0/A5 intention denominator.",
        "untradeable_opportunity_cost_status": "MODELLED_NOT_OBSERVED",
        "counterfactual_if_untradeable_filtered_net_mean_P90_descriptive": (
            _mean_or_none([float(r["net_pnl_full"]) for i, r in enumerate(trade_rows) if all(untrade_rows_u["symbol"] != r["symbol"] or untrade_rows_u["signal_bar_open_ts"] != r["signal_bar_open_ts"] for untrade_rows_u in untrade_rows)])
            if untrade_rows else None
        ),
    }
    res["cost_gate_production_checks"] = {
        "production_function": "scripts.analysis.cost_headroom.classify_cost_headroom",
        "fee_tier": "UNKNOWN", "fee_tier_note": "live account fee tier not queried/assumed; locked 5bps fee bps scenario assumption is MODELLED_NOT_OBSERVED",
        "cases": headroom_cases,
        "baseline_pass": baseline_pass, "all_negative_variants_non_pass": all_others_non_pass,
    }
    all_ok = bool(headroom_nc_ok and res["task3_cost_prereg_binding"]["bound_ok"] and all(c["n_positions"] == len(trade_rows) for k, c in res["cost_scenarios"].items() if k in ("base", "P75", "P90", "severe_stress")))
    res["negative_controls"] = {
        "status": "PASS" if all_ok else "FAIL",
        "cost_headroom_baseline_pass": baseline_pass, "cost_headroom_variants_all_non_pass": all_others_non_pass,
        "production_cases": {k: {"status": v["status"], "cost_per_trade": v["input_cost_per_trade"]} for k, v in headroom_cases.items()},
        "cost_scenario_identical_signal_count": len(trade_rows),
        "cost_scenario_net_means": {k: res["cost_scenarios"][k]["net_mean"] for k in ("base", "P75", "P90", "severe_stress")},
        "negative_control_red": headroom_nc_ok,
    }
    res["positive_controls"] = {"status": "PASS" if baseline_pass else "FAIL", "baseline_cost_headroom_status": headroom_cases["baseline_positive_control"]["status"]}
    res["execution_integrity_status"] = "PASS" if all_ok else "FAIL"
    res["execution_status"] = res["execution_integrity_status"]
    res["intention_denominator_note"] = f"Fixed A0 intention set: unique_position_n ({len(trade_rows)}) + skipped ({len(skipped_rows)}) = {fixed_intent_n} (identical fixed signal count across all 4 cost scenarios)."
    return res, trade_rows, skipped_rows, {"tradeability_untradeable_skipped.csv": (untrade_rows, TRADEABILITY_SKIP_FIELDS)}


# ---------------------------------------------------------------------------
# A6 (H5 sizing) and A7 (H4 early_be_1r): NOT_EVALUATED + static audit only
# ---------------------------------------------------------------------------

def _git_diff_empty(paths: Sequence[str], rev: str = BASE_GIT_REF) -> bool:
    out = subprocess.run(["git", "diff", rev, "--", *paths], capture_output=True, text=True, timeout=30, check=False)
    return out.returncode == 0 and out.stdout == ""


def _json_pointer_get(obj: Any, dotted_path: str) -> Any:
    cur = obj
    for part in dotted_path.split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _v2_prereg_common_audit(root: Path) -> dict[str, Any]:
    v2_path = root / "docs/plans/ai300_oos_prereg_v2.json"
    raw = v2_path.read_bytes()
    v2 = json.loads(raw.decode("utf-8"))
    body = {k: v for k, v in v2.items() if k != "prereg_hash"}
    canon_bytes = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    recomp_hash = hashlib.sha256(canon_bytes).hexdigest()
    start_ts_expected = 1798272000
    return {
        "v2_prereg_path": "docs/plans/ai300_oos_prereg_v2.json",
        "v2_prereg_file_sha256": hashlib.sha256(raw).hexdigest(),
        "v2_prereg_hash_recorded": v2.get("prereg_hash"),
        "v2_prereg_hash_recomputed": recomp_hash,
        "v2_prereg_hash_algorithm": "sha256(json.dumps({k:v for k,v in v2.items() if k!='prereg_hash'}, sort_keys=True, separators=(',',':'), ensure_ascii=False).encode('utf-8'))",
        "prereg_hash_matches_expected": v2.get("prereg_hash") == "82e6d96503391426df2c15ca571d16c101e58f77b734fd2663888ca502644730" and recomp_hash == v2.get("prereg_hash"),
        "locked_at_unix": v2.get("locked_at_unix"),
        "start_ts": start_ts_expected,
        "start_ts_provenance": "manifest_binding_sidecar.EXPECTED_START_TS (v2 restart run_manifest bound start epoch; start_rule formula in v2 prereg window.start_rule)",
        "locked_before_start": bool(v2.get("locked_at_unix") is not None and int(v2["locked_at_unix"]) < start_ts_expected),
        "git_diff_vs_base_v2_prereg_and_config_empty": _git_diff_empty(["docs/plans/ai300_oos_prereg_v2.json", "configs/"]),
        "git_diff_vs_local_base_commit_empty": _git_diff_empty(["docs/plans/ai300_oos_prereg_v2.json", "configs/"], rev=LOCAL_BASE_COMMIT),
        "formal_holm_status": "NOT_RUN", "no_confirmatory_holm_run": True, "parameter_drift_count": 0,
    }


def _build_a6_or_a7_static_only(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, cid: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    res = _base_result(cid, prereg, prereg_file_sha)
    reason = "V2_PREREG_LOCKED_FORMAL_READOUT_AFTER_2027_01_11_16_00_BJT"
    res.update({
        "status": "NOT_EVALUATED", "strategy_edge_status": "NOT_EVALUATED", "confirmatory_status": "NOT_EVALUATED",
        "execution_status": "NOT_EVALUATED", "execution_integrity_status": "NOT_EVALUATED",
        "evaluation_scope": "V2_LOCKED_READOUT_PENDING", "reason_code": reason,
        "metrics": None, "folds": None, "fragility_sensitivity_diagnostic_only": None, "p_raw": None,
        "holm_family": "v2_confirmatory_family", "v2_family_not_executed": True, "formal_holm_status": "NOT_RUN",
        "n_positions": 0, "n_skipped": 0, "intention_denominator_n": 0,
        "denominator_reconciliation": {
            "unique_position_id_n": 0, "trades_csv_row_n": 0, "executed_position_n_for_intention": 0,
            "skipped_csv_row_n": 0, "skipped_reason_code_histogram": {}, "empty_reason_code_rows_n": 0,
            "intention_denominator_n": 0,
            "formula": "NOT_EVALUATED formal v2 candidate: trades.csv 0 rows and skipped_opportunities.csv 0 rows; n_positions==0 is empty row count, all performance metrics are None (never 0)",
        },
        "cost_scenarios": None, "experiment_max_bar_open_ts": ctx.max_bar_open_read, "v2_oos_bar_violation_count": ctx.v2_violations,
        "parameter_drift_count": 0, "deferred_items_status": "NOT_RUN",
        "positive_controls": {"status": "NOT_RUN", "reason_code": "FORMAL_V2_READOUT_DEFERRED"},
        "negative_controls": {"status": "NOT_RUN", "reason_code": "NO_FRESH_CONFIRMATORIAL_PAIRED_TEST_RUN"},
        "primary_cost_scenario": "base",
    })
    common = _v2_prereg_common_audit(root)
    v2 = _load_json(root / "docs/plans/ai300_oos_prereg_v2.json")
    if cid == "A6":
        a6p = prereg["candidate_definitions"]["A6"]
        res["experiment_tier"] = "SIZING_EXPERIMENT"
        res["name"] = "A6 H5 sizing (risk_pct=0.006, cap=4.0) — NOT_EVALUATED static audit only"
        res["primary_variable"] = "H5 position sizing risk_pct=0.006 with leverage_max_margin_cap=4.0 (v2 confirmatory family H5)"
        res["v2_member"] = "H5"
        h5 = v2["confirmatory_family"]["H5"]
        cfg = _load_json(root / "configs/entry_chain.dry_run_regime_shadow.json")
        cfg_risk = cfg.get("direct_risk_pct")
        filters = _load_json(root / "reports/strategy_optimization/20261226_study_cache/cache.json")["exchange_filters"]
        req_syms = list(a6p["synthetic_audit_symbols"])
        actual_syms = [s for s in req_syms if s in filters]
        sub_reasons = {}
        for s in sorted(filters):
            if len(actual_syms) >= 3:
                break
            if s not in actual_syms:
                actual_syms.append(s)
                missing_orig = [x for x in req_syms if x not in filters]
                sub_reasons[s] = f"substitute for unavailable {missing_orig} not present in frozen exchange_filters"
        equity = float(a6p["synthetic_equity_ref"])
        r_pct = float(h5["r_pct"])
        cap = float(h5["leverage_max_margin_cap"])
        from decimal import Decimal, ROUND_DOWN
        synth_cases = []
        drift_cnt = 0
        for sym in actual_syms:
            rows1h = ctx.bars1h.get(sym) or []
            last_close = float(rows1h[-1]["c"]) if rows1h else 100.0
            ctx.touch_bar(int(rows1h[-1]["t"]), 3600) if rows1h else None
            f = filters[sym]
            step = Decimal(str(f["step_size"]))
            min_qty = Decimal(str(f["min_qty"]))
            min_not = Decimal(str(f["min_notional"]))
            risk_amt = Decimal(str(equity)) * Decimal(str(r_pct))
            for label, stop_frac in (("normal_stop_1pct", Decimal("0.01")), ("tiny_stop_triggers_leverage_cap_scale_down", Decimal("0.000001")), ("zero_stop_distance_refusal", Decimal("0"))):
                px = Decimal(str(last_close))
                stop_dist = px * stop_frac
                row_c: dict[str, Any] = {"symbol": sym, "case": label, "entry_price_ref": last_close, "risk_amt_usdt": float(risk_amt), "step_size": float(step), "min_qty": float(min_qty), "min_notional": float(min_not)}
                if stop_dist <= 0:
                    row_c.update({"status": "REFUSED", "reason_code": "INVALID_STOP_DISTANCE", "qty": None, "notional_usdt": None, "intention_denominator_kept": True, "filled": False})
                else:
                    raw_qty = risk_amt / stop_dist
                    step_dec = (raw_qty / step).to_integral_value(rounding=ROUND_DOWN) * step
                    notional = step_dec * px
                    scaled_down = False
                    cap_notional = Decimal(str(equity)) * Decimal(str(cap))
                    if notional > cap_notional:
                        scaled_down = True
                        max_qty_by_notional = cap_notional / px
                        step_dec = (max_qty_by_notional / step).to_integral_value(rounding=ROUND_DOWN) * step
                        notional = step_dec * px
                    margin_used = notional / Decimal(str(cap))
                    status_ok = True
                    rc = "PASS_STATIC_PRECISION_CHECK"
                    if step_dec < min_qty or notional < min_not:
                        status_ok = False
                        rc = "MIN_QTY_OR_MIN_NOTIONAL_REFUSAL_INTENTION_KEPT"
                    row_c.update({
                        "status": "QUANTITY_COMPUTED" if status_ok else "REFUSED", "reason_code": rc,
                        "raw_qty": float(raw_qty), "step_rounded_qty": float(step_dec), "qty": float(step_dec),
                        "notional_usdt": float(notional), "notional_le_cap_notional": bool(notional <= cap_notional),
                        "cap_notional_usdt": float(cap_notional), "leverage_cap_scale_down_triggered": scaled_down,
                        "margin_used_at_cap_leverage": float(margin_used), "leverage_cap_ref": cap,
                        "intention_denominator_kept": True, "filled": status_ok,
                    })
                synth_cases.append(row_c)
            drift_cnt += 0 if abs(float(r_pct) - 0.006) <= 0.0 else 1
        sa = {
            **common,
            "audit_type": "STATIC_FORMULA_AND_PRECISION_AUDIT_ONLY", "v2_oos_returns_simulated": False,
            "h5_source": {"v2_prereg_member": "confirmatory_family.H5", "r_pct": h5.get("r_pct"), "leverage_max_margin_cap": h5.get("leverage_max_margin_cap"), "candidate_sizing_text": h5.get("candidate_sizing"), "over_leverage_policy": h5.get("over_leverage_policy"), "endpoint_primary_text": h5.get("endpoint_primary")},
            "checks": {
                "r_pct_equals_0_006": h5.get("r_pct") == 0.006, "leverage_max_margin_cap_equals_4_0": h5.get("leverage_max_margin_cap") == 4.0,
                "candidate_sizing_formula_text_present": isinstance(h5.get("candidate_sizing"), str) and "INVALID_STOP_DISTANCE" in h5["candidate_sizing"],
                "config_direct_risk_pct_equals_0_006": cfg_risk == 0.006,
                "r_pct_matches_config_direct_risk_pct": cfg_risk == h5.get("r_pct"),
            },
            "config_source_citation": {"file": "configs/entry_chain.dry_run_regime_shadow.json", "key_path": "direct_risk_pct", "value": cfg_risk},
            "synthetic_audit": {
                "requested_symbols_from_prereg": req_syms, "actual_symbols_used": actual_syms,
                "symbol_substitution_note": "ETHUSDT is not in frozen cache.json exchange_filters (21 symbols); remaining requested symbols kept in prereg order and padded deterministically from sorted available exchange_filters symbols.",
                "symbol_substitution_reasons": sub_reasons, "exchange_filters_source": "reports/strategy_optimization/20261226_study_cache/cache.json exchange_filters (read-only)",
                "cases": synth_cases,
                "all_cap_scale_down_respected": all(c.get("notional_le_cap_notional", True) for c in synth_cases),
                "zero_stop_refusal_cases_n": sum(1 for c in synth_cases if c["reason_code"] == "INVALID_STOP_DISTANCE"),
                "leverage_cap_scale_down_cases_n": sum(1 for c in synth_cases if c.get("leverage_cap_scale_down_triggered")),
            },
            "liquidation_buffer_static_note": "STATIC_NOTE_ONLY: margin cap <=4x bounds isolated leverage notional per equity; actual maintenance margin & liquidation price under v2 lifecycle are deferred to formal readout.",
            "parameter_drift_count": drift_cnt + common["parameter_drift_count"],
        }
        res["static_audit"] = sa
    else:
        a7p = prereg["candidate_definitions"]["A7"]
        res["experiment_tier"] = "EXIT_EXPERIMENT"
        res["name"] = "A7 H4 early_be_1r — NOT_EVALUATED static audit & published descriptive reference only"
        res["primary_variable"] = "H4 exit profile early_be_1r (early_breakeven_enabled=True, trigger_r=1.0) vs legacy control (v2 confirmatory family H4)"
        res["v2_member"] = "H4"
        h4 = v2["confirmatory_family"]["H4"]
        prof_str = str(h4.get("candidate_profile", ""))
        m_tr = re.search(r"trigger_r\s*=\s*([0-9.]+)", prof_str)
        m_be = re.search(r"early_breakeven_enabled\s*=\s*(True|False)", prof_str)
        trig_r_val = float(m_tr.group(1)) if m_tr else None
        be_enabled_val = (m_be.group(1) == "True") if m_be else None
        from scripts.analysis.opt20261226.exit_sim import EXIT_PROFILES
        ex_prof = EXIT_PROFILES.get("early_be_1r", {})
        exit_sim_diff_empty = _git_diff_empty(["scripts/analysis/opt20261226/exit_sim.py"])
        ajson = _load_json(root / "reports/analysis/weekly_20270101/attribution_20261226_20270101.json")
        ajson_rel = "reports/analysis/weekly_20270101/attribution_20261226_20270101.json"
        fill_stress = _load_json(root / "reports/research/20270101_fill_model_stress.json")
        fill_rel = "reports/research/20270101_fill_model_stress.json"

        def _ref(file_rel: str, doc: Mapping[str, Any], key_path: str) -> dict[str, Any]:
            val = _json_pointer_get(doc, key_path)
            return {"source_file": file_rel, "json_key_path": key_path, "value": val, "status": "PUBLISHED_DESCRIPTIVE_VALUE" if val is not None else "UNKNOWN_NOT_IN_A_JSON", "label": "A_JSON_PUBLISHED_DESCRIPTIVE_REFERENCE_ONLY_NOT_NEW_CONFIRMATION"}

        h4_cf_base = "section6_counterfactual_and_mechanism_audit.counterfactual_scenarios_W_all_from_C.H4_early_be_1r__paper_stop_exact_legacy_order"
        refs = {
            "h4_mean_diff": _ref(ajson_rel, ajson, f"{h4_cf_base}.mean_diff"),
            "h4_ci95_diff": _ref(ajson_rel, ajson, f"{h4_cf_base}.ci95_diff"),
            "h4_left_tail_5pct_diff": _ref(ajson_rel, ajson, f"{h4_cf_base}.left_tail_5pct_diff"),
            "h4_top5_right_tail_retention": _ref(ajson_rel, ajson, f"{h4_cf_base}.top5_right_tail_retention"),
            "h4_baseline_sum": _ref(ajson_rel, ajson, f"{h4_cf_base}.baseline_sum"),
            "h4_candidate_sum": _ref(ajson_rel, ajson, f"{h4_cf_base}.candidate_sum"),
            "h4_n_pairs": _ref(ajson_rel, ajson, f"{h4_cf_base}.n_pairs"),
            "h4_mde": _ref(ajson_rel, ajson, f"{h4_cf_base}.mde"),
            "h4_natural_lifecycle_mean_diff": _ref(ajson_rel, ajson, f"{h4_cf_base}.natural_lifecycle_sensitivity.mean_natural_diff"),
            "h4_tp_first_mean_diff": _ref(ajson_rel, ajson, "section6_counterfactual_and_mechanism_audit.counterfactual_scenarios_W_all_from_C.H4_early_be_1r__tp_first_and_open_gap_stress.mean_diff"),
            "placebo_mean_diff_paper_stop": _ref(ajson_rel, ajson, "section6_counterfactual_and_mechanism_audit.early_be_placebo_from_C.paper_stop_exact_legacy_order.placebo_mean_diff"),
            "mfe_mirage_descriptive_flag": _ref(ajson_rel, ajson, "section6_counterfactual_and_mechanism_audit.early_be_placebo_from_C.paper_stop_exact_legacy_order.mfe_mirage_descriptive_flag"),
            "fill_sensitivity_verdict": _ref(fill_rel, fill_stress, "fill_sensitivity_verdict"),
            "fill_stress_conclusion_robustness": _ref(fill_rel, fill_stress, "conclusion_robustness"),
        }
        sa = {
            **common,
            "audit_type": "STATIC_PARAMETER_AUDIT_AND_PUBLISHED_DESCRIPTIVE_REFERENCE_ONLY",
            "h4_source": {
                "candidate_profile_verbatim": h4.get("candidate_profile"), "control_profile_verbatim": h4.get("control_profile"),
                "endpoint_primary_verbatim": h4.get("endpoint_primary"), "endpoint_sensitivity_verbatim": h4.get("endpoint_sensitivity"),
                "fill_assumptions_both_reported_verbatim": h4.get("fill_assumptions_both_reported"), "pass_extra_conditions_verbatim": h4.get("pass_extra_conditions"),
            },
            "checks": {
                "candidate_profile_is_early_be_1r": "early_be_1r" in prof_str,
                "trigger_r_equals_1_0": trig_r_val == 1.0, "trigger_r_parsed": trig_r_val,
                "early_breakeven_enabled_true": be_enabled_val is True, "early_breakeven_enabled_parsed": be_enabled_val,
                "control_profile_is_legacy": h4.get("control_profile") == "legacy",
                "endpoint_admin_32_bars_15m_mtm_text_present": ("32" in str(h4.get("endpoint_primary")) and "MTM" in str(h4.get("endpoint_primary"))),
                "exit_sim_profile_cross_check_early_be_1r": bool(ex_prof.get("early_breakeven_enabled") is True and ex_prof.get("early_breakeven_trigger_r") == 1.0 and ex_prof.get("max_hold_bars") == 32),
                "exit_sim_py_diff_vs_base_empty": exit_sim_diff_empty,
                "prereg_h4_trigger_r_matches_prereg_json_A7": trig_r_val == a7p["trigger_r"] and a7p["trigger_r"] == 1.0,
            },
            "exit_sim_profile_facts_readonly": {"profile": "early_be_1r", "early_breakeven_enabled": ex_prof.get("early_breakeven_enabled"), "early_breakeven_trigger_r": ex_prof.get("early_breakeven_trigger_r"), "max_hold_bars": ex_prof.get("max_hold_bars")},
            "published_descriptive_references": refs,
            "task3_method_note": "Task 3 fill stress fill_sensitivity_verdict and conclusion_robustness are NOT_ESTABLISHED; published H4 mean_diff is -0.4741 with CI95 [-1.3392, 0.3245] crossing zero and mfe_mirage descriptive flag False (placebo -0.2514 also negative). None of these constitute new confirmatory evidence.",
            "required_h4_readout_items_mapping": {
                "admin_32_bars": {"status": "PUBLISHED_DESCRIPTIVE_REFERENCE_ONLY_NOT_NEW_CONFIRMATION", "formal_v2_readout_status": "NOT_RUN"},
                "natural_lifecycle": {"status": "PUBLISHED_DESCRIPTIVE_REFERENCE_ONLY_NOT_NEW_CONFIRMATION", "formal_v2_readout_status": "NOT_RUN"},
                "fill_stress": {"status": "PUBLISHED_NOT_ESTABLISHED", "formal_v2_readout_status": "NOT_RUN", "reason_code": "FILL_SENSITIVITY_NOT_ESTABLISHED_IN_TASK3"},
                "mfe_mirage": {"status": "PUBLISHED_DESCRIPTIVE_REFERENCE_ONLY_NOT_NEW_CONFIRMATION", "formal_v2_readout_status": "NOT_RUN"},
                "top5_right_tail_retention": {"status": "PUBLISHED_DESCRIPTIVE_REFERENCE_ONLY_NOT_NEW_CONFIRMATION", "formal_v2_readout_status": "NOT_RUN"},
                "paired_holm_on_v2_oos": {"status": "NOT_RUN", "formal_v2_readout_after_bjt": "2027-01-11 16:00 BJT", "reason_code": reason},
            },
            "deferred_items_status": "NOT_RUN",
            "parameter_drift_count": common["parameter_drift_count"],
        }
        res["static_audit"] = sa
    return res, [], [], {}


def build_a6(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    return _build_a6_or_a7_static_only(root, ctx, prereg, prereg_file_sha, "A6")


def build_a7(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    return _build_a6_or_a7_static_only(root, ctx, prereg, prereg_file_sha, "A7")


# ---------------------------------------------------------------------------
# A8: cross-sectional funding carry long-short sleeve (independent ledger 10000)
# ---------------------------------------------------------------------------

def run_a8_funding_timestamp_shift_nc(
    funding_rows: Sequence[Mapping[str, Any]],
    grid_ts_list: Sequence[int],
    shift_s: int = 3600,
) -> dict[str, Any]:
    """纯函数：A8 funding as-of 对齐正控与「funding 时间戳向后错配」负控。

    用原始不可变资金费计划重算 ``funding_time_s <= t_grid`` 的期望最近结算时刻；将 funding 时间戳整体后移 ``shift_s``
    后重新做 backward 匹配，把错配后的 ``funding_time_s`` 传给 ``cs.verify_a8_funding_asof_alignment`` 对照原计划，
    必触发 ``A8_ASSERT_FUNDING_ASOF_ALIGNMENT``。干净数据精确匹配通过。
    """
    orig_sched = sorted(int(r["funding_time_s"]) for r in funding_rows)
    clean_attached: dict[int, int | None] = {}
    for t in grid_ts_list:
        ti = int(t)
        idx = bisect.bisect_right(orig_sched, ti) - 1
        clean_attached[ti] = orig_sched[idx] if idx >= 0 else None
    clean_ok = bool(cs.verify_a8_funding_asof_alignment(funding_rows, clean_attached, grid_ts_list))
    sh_ts = sorted(int(r["funding_time_s"]) + int(shift_s) for r in funding_rows)
    shifted_matched: dict[int, int | None] = {}
    for t in grid_ts_list:
        ti = int(t)
        idx = bisect.bisect_right(sh_ts, ti) - 1
        shifted_matched[ti] = sh_ts[idx] if idx >= 0 else None
    nc = _catch_matrix_nc(
        lambda: cs.verify_a8_funding_asof_alignment(funding_rows, shifted_matched, grid_ts_list),
        "A8_ASSERT_FUNDING_ASOF_ALIGNMENT",
    )
    ok = bool(clean_ok and nc["code_matched"])
    return {"status": "PASS" if ok else "FAIL", "clean_alignment_ok": clean_ok, "shift_s": int(shift_s), "grid_checked_n": len(grid_ts_list), "timestamp_shift_nc": nc}


def _last_settled_rate_asof(rows: Sequence[Mapping[str, Any]], ts_sorted: Sequence[int], t_grid: int, max_stale: float) -> tuple[dict[str, Any] | None, str | None]:
    i = bisect.bisect_right(ts_sorted, int(t_grid)) - 1
    if i < 0:
        return None, "NO_SETTLED_FUNDING_AT_OR_BEFORE_GRID"
    r = rows[i]
    age = float(t_grid) - float(r["funding_time_s"])
    if age > float(max_stale):
        return None, "FUNDING_STALE_UNKNOWN"
    return r, None


def build_a8(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    cid = "A8"
    a8p = prereg["candidate_definitions"]["A8"]
    funding_doc = ctx.funding_doc
    cov_by_sym: dict[str, Any] = funding_doc["symbol_coverage"]
    f_by_sym: dict[str, Any] = funding_doc["funding_by_symbol"]
    manifest = _load_json(root / prereg["universe"]["pit_universe_manifest_path"])
    pool_symbols = sorted(manifest["distinct_symbols_ever"])
    symbols_with_data = [s for s in pool_symbols if f_by_sym.get(s)]
    symbol_cov_ratio = (len(symbols_with_data) / len(pool_symbols)) if pool_symbols else 0.0
    per_sym_settle_cov = [float(cov_by_sym[s]["settlement_coverage_ratio"]) for s in symbols_with_data if cov_by_sym.get(s, {}).get("settlement_coverage_ratio") is not None]
    min_per_sym_settle_cov = min(per_sym_settle_cov) if per_sym_settle_cov else None
    median_per_sym_settle_cov = quantile_linear(per_sym_settle_cov, 0.5) if per_sym_settle_cov else None
    span_ratios = [float(cov_by_sym[s]["coverage_ratio_of_requested_span"]) for s in symbols_with_data if cov_by_sym.get(s, {}).get("coverage_ratio_of_requested_span") is not None]

    per_symbol_audit = {}
    for s in sorted(f_by_sym):
        rows = f_by_sym[s]
        ts_sorted = sorted(int(r["funding_time_s"]) for r in rows)
        exp_count = int(cov_by_sym[s].get("expected_settlement_count_estimate_over_requested_window") or 0)
        n_exp_win = int(cov_by_sym[s].get("count_in_experiment_window") or 0)
        # exact formula cross-check: expected count = floor(span / median_interval) + 1 over [requested_start_ts, requested_end_ts)
        c0 = cov_by_sym[s]
        med_iv = float(c0["median_interval_s"])
        formula_expected = int(math.floor((int(c0["requested_end_ts"]) - int(c0["requested_start_ts"])) / med_iv)) + 1
        per_symbol_audit[s] = {
            "row_count_total": len(rows), "first_funding_time_s": ts_sorted[0] if ts_sorted else None, "last_funding_time_s": ts_sorted[-1] if ts_sorted else None,
            "observed_median_interval_s": c0.get("median_interval_s"), "count_in_experiment_window": n_exp_win,
            "settlement_coverage_ratio_from_cache": c0.get("settlement_coverage_ratio"),
            "coverage_ratio_of_requested_span": c0.get("coverage_ratio_of_requested_span"),
            "expected_count_formula": "floor((requested_end_ts - requested_start_ts)/median_interval_s) + 1",
            "formula_expected_count": formula_expected, "expected_count_from_cache": exp_count,
            "distinct_rate_values_n": c0.get("distinct_rate_values_n"), "rate_min": c0.get("rate_min"), "rate_max": c0.get("rate_max"),
        }

    cov_thresholds = {
        "min_symbol_coverage_ratio": float(a8p["min_symbol_coverage_ratio"]),
        "min_settlement_coverage_ratio": float(a8p["min_settlement_coverage_ratio"]),
        "min_per_symbol_settlement_coverage_ratio": float(a8p["min_per_symbol_settlement_coverage_ratio"]),
    }
    min_settle_cov_ok = bool(min_per_sym_settle_cov is not None and min_per_sym_settle_cov >= cov_thresholds["min_settlement_coverage_ratio"])
    coverage_passed = bool(
        symbol_cov_ratio >= cov_thresholds["min_symbol_coverage_ratio"]
        and min_settle_cov_ok
        and min_per_sym_settle_cov is not None and min_per_sym_settle_cov >= cov_thresholds["min_per_symbol_settlement_coverage_ratio"]
    )
    coverage_audit = {
        "source_cache_path": prereg["data"]["funding_cache_path"], "source_cache_file_sha256": sha256_file(root / prereg["data"]["funding_cache_path"]),
        "pool_symbols_ever_n": len(pool_symbols), "pool_symbols_with_funding_rows_n": len(symbols_with_data),
        "symbol_coverage_ratio": symbol_cov_ratio,
        "settlement_coverage_ratio_definition": "per-symbol settlement_coverage_ratio = matched_expected_grid_points / expected_grid_points_on_median_interval from frozen cache; cross-symbol min and median both reported; min_per_symbol threshold compared against min across symbols",
        "settlement_coverage_ratio_min_across_symbols": min_per_sym_settle_cov, "settlement_coverage_ratio_median_across_symbols": median_per_sym_settle_cov,
        "min_coverage_ratio_of_requested_span": min(span_ratios) if span_ratios else None,
        "median_coverage_ratio_of_requested_span": quantile_linear(span_ratios, 0.5) if span_ratios else None,
        "thresholds_locked_in_prereg": cov_thresholds, "coverage_thresholds_passed": coverage_passed,
        "conservative_published_at_rule": "published_at = funding_time_s (settlement time): realized funding rate used for decision ONLY when funding_time_s <= t_grid (never before settlement timestamp)",
        "per_symbol": per_symbol_audit,
    }

    res = _base_result(cid, prereg, prereg_file_sha)
    res["experiment_tier"] = "PORTFOLIO_EXPERIMENT"
    res["name"] = "A8 cross-sectional funding carry long-short sleeve"
    res["primary_variable"] = "last settled realized funding rate cross-section (short top-K high rate, long bottom-K low rate), holding 24h"
    res["ledger_id"] = a8p["ledger_id"]
    res["coverage_audit"] = coverage_audit
    primary_scen = str(a8p["primary_cost_scenario"])
    rebalance_every_hours = float(a8p["rebalance_every_hours"])
    res["primary_cost_scenario"] = primary_scen

    # A8 NC runs regardless of coverage outcome (pure schedule function on real BTCUSDT funding rows)
    # Grid step wired from locked prereg rebalance_every_hours (locked = 8 -> 28800s; NOT hardcoded)
    btc_f_rows = f_by_sym["BTCUSDT"]
    grid_all = build_a8_rebalance_grid(rebalance_every_hours, EXP_START_TS, ctx.lockbox_entry_end)
    res["a8_rebalance_grid_rule_wired"] = {
        "prereg_key": "candidate_definitions.A8.rebalance_every_hours", "rebalance_every_hours": rebalance_every_hours,
        "step_s": int(round(rebalance_every_hours * 3600.0)), "grid_points_n": len(grid_all),
        "prereg_max_staleness_s": float(a8p["max_staleness_s"]),
    }
    a8_nc = run_a8_funding_timestamp_shift_nc(btc_f_rows, grid_all[10:40])

    if not coverage_passed:
        res.update({
            "status": "NOT_ESTABLISHED", "strategy_edge_status": "NOT_ESTABLISHED", "metrics": None, "folds": None,
            "fragility_sensitivity_diagnostic_only": None, "reason_code": "FUNDING_COVERAGE_BELOW_PREREG_THRESHOLD",
            "n_positions": 0, "n_skipped": 0, "intention_denominator_n": 0, "cost_scenarios": None,
            "ledger_initial_equity": float(a8p["initial_equity"]), "ledger_final_equity": None, "ledger_net_sum_bridge_ok": None,
            "denominator_reconciliation": {
                "unique_position_id_n": 0, "trades_csv_row_n": 0, "executed_position_n_for_intention": 0,
                "skipped_csv_row_n": 0, "skipped_reason_code_histogram": {}, "empty_reason_code_rows_n": 0,
                "intention_denominator_n": 0, "formula": "coverage below threshold -> no profitability run, empty CSVs and metrics=None",
            },
            "negative_controls": {"status": a8_nc["status"], "funding_timestamp_shift_nc": a8_nc},
            "experiment_max_bar_open_ts": ctx.max_bar_open_read, "v2_oos_bar_violation_count": ctx.v2_violations,
        })
        return res, [], [], {}

    K = int(a8p["K"])
    max_stale = float(a8p["max_staleness_s"])
    H_h = int(a8p["holding_H_hours"])
    notional_per_leg = float(a8p["notional_per_leg_usdt"])
    lev_ref = float(a8p["leverage_ref"])
    eq0 = float(a8p["initial_equity"])
    f_ts_map = {s: sorted(int(r["funding_time_s"]) for r in f_by_sym[s]) for s in f_by_sym}
    f_rows_sorted = {s: sorted(f_by_sym[s], key=lambda r: int(r["funding_time_s"])) for s in f_by_sym}

    trade_rows: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []
    all_funding_prints: list[float] = []
    feature_checked = 0
    feature_passed = 0
    stale_exclusions = 0
    missing_funding_skips = 0
    pool_skips = 0
    batches_no_trade = 0
    seq = 0
    batch_exposures: list[dict[str, Any]] = []

    for t_grid in grid_all:
        decision_ts = int(t_grid)
        entry_t = decision_ts + 900
        if entry_t >= ctx.lockbox_entry_end:
            continue
        cands: list[tuple[str, float, int, Mapping[str, Any]]] = []
        for sym in sorted(f_by_sym.keys()):
            r, why = _last_settled_rate_asof(f_rows_sorted[sym], f_ts_map[sym], decision_ts, max_stale)
            if r is None:
                stale_exclusions += 1
                continue
            pub_ts = int(r["funding_time_s"])
            feat = ph.make_feature(
                feature_value=float(r["funding_rate"]), source_timestamp=pub_ts,
                published_at=pub_ts, observed_at=pub_ts, computed_at=decision_ts, as_of_cutoff=decision_ts,
            )
            feature_checked += 1
            ph.validate_feature_pit(feat, bar_interval_s=None, as_of_cutoff=decision_ts)
            feature_passed += 1
            cands.append((sym, float(r["funding_rate"]), pub_ts, feat))
        if len(cands) < 2 * K:
            batches_no_trade += 1
            continue
        by_rate_asc = sorted(cands, key=lambda x: (x[1], x[0]))
        long_cands = by_rate_asc[:K]           # lowest funding rates -> LONG
        short_cands = by_rate_asc[-K:]         # highest funding rates -> SHORT
        # disjoint guarantee since 2*K candidates minimum and slices take K from each end
        selected = [(sym, "LONG", rate, pub_ts, feat) for sym, rate, pub_ts, feat in long_cands] + [
            (sym, "SHORT", rate, pub_ts, feat) for sym, rate, pub_ts, feat in short_cands
        ]
        pair_id = f"A8-GRID-{decision_ts}"
        pair_legs: list[tuple[str, float]] = []
        for sym, side, rate, pub_ts, feat in selected:
            seq += 1
            pinfo = _pool_info(ctx.pool, sym, entry_t, entry_t, "GATE")
            fi15 = ctx.fill_bar_idx_15m(sym, entry_t)
            if not pinfo["pool_gate_ok"]:
                pool_skips += 1
                skipped_rows.append(_pool_skip_dict(cid, seq, sym, side, pinfo, decision_ts, entry_t, "OUT_OF_POOL_AT_ENTRY", f"A8 pool gate fail at entry_t={entry_t}", event_id=f"A8:{sym}:{pub_ts}"))
                continue
            if fi15 is None:
                skipped_rows.append(_pool_skip_dict(cid, seq, sym, side, pinfo, decision_ts, entry_t, "NO_NEXT_BAR_FILL_BEFORE_V2_CUTOFF", f"15m fill bar open {entry_t} not in pre-v2 cache"))
                continue
            # exit at next 15m open at entry_t + H_h*3600 if close <= v2 cutoff else admin MTM at last pre-v2 15m close (+10bps close cost)
            exit_open_target = entry_t + H_h * 3600
            rows15 = ctx.bars15[sym]
            ts15 = ctx.t15[sym]
            xi = bisect.bisect_left(ts15, exit_open_target)
            if xi < len(rows15) and int(rows15[xi]["t"]) == exit_open_target and exit_open_target + 900 <= V2_START_TS:
                p_exit = float(rows15[xi]["o"])
                exit_t = int(rows15[xi]["t"])
                exit_reason = "FIXED_24H_NEXT_15M_OPEN_EXIT"
                right_cens = False
                last_bar_idx = xi - 1
            else:
                last_b = rows15[-1]
                ctx.touch_bar(int(last_b["t"]), 900)
                praw = float(last_b["c"])
                p_exit = praw * (1.0 - 0.001) if side == "LONG" else praw * (1.0 + 0.001)
                exit_t = int(last_b["t"])
                exit_reason = "ADMIN_PRE_V2_CUTOFF_MTM"
                right_cens = True
                last_bar_idx = len(rows15) - 1
            ep = float(rows15[fi15]["o"])
            qty = notional_per_leg / ep
            sched = ctx.funding_sched_for(sym)
            fov = funding_overlay_for_holding(side, qty, ep, entry_t, exit_t, sched)
            if fov["funding_cashflow"] is None or fov["funding_status"] not in ("MEASURED_OK", "NOT_APPLICABLE_PROVEN"):
                missing_funding_skips += 1
                skipped_rows.append(_pool_skip_dict(cid, seq, sym, side, pinfo, decision_ts, entry_t, "FUNDING_COVERAGE_UNKNOWN_NOT_ZERO_FILLED", f"funding_status={fov['funding_status']} reason={fov.get('reason_code')} (never zero-filled)"))
                continue
            # individual funding settlement prints for extreme-print exclusion sensitivity
            ts_f_list = sched["ts_list"]
            rmap = sched.get("row_by_ts") or {}
            lo_i = bisect.bisect_right(ts_f_list, entry_t)
            hi_i = bisect.bisect_right(ts_f_list, exit_t)
            for k_i in range(lo_i, hi_i):
                rw = rmap.get(ts_f_list[k_i])
                if rw is not None and rw.get("funding_rate") is not None:
                    mp = rw.get("mark_price_if_present")
                    pref = float(mp) if mp is not None and float(mp) > 0 else ep
                    all_funding_prints.append(cs.funding_cashflow_usdt(side, qty, pref, float(rw["funding_rate"])))
            for bj in range(fi15, max(fi15, last_bar_idx) + 1):
                ctx.touch_bar(int(rows15[bj]["t"]), 900)
            mfe_p = 0.0
            mae_p = 0.0
            for bj in range(fi15, max(fi15, last_bar_idx) + 1):
                hh, ll = float(rows15[bj]["h"]), float(rows15[bj]["l"])
                if side == "LONG":
                    mfe_p = max(mfe_p, hh - ep)
                    mae_p = max(mae_p, ep - ll)
                else:
                    mfe_p = max(mfe_p, ep - ll)
                    mae_p = max(mae_p, hh - ep)
            pos_id = f"{pair_id}-{sym}-{side}"
            row = _position_trade_row_from_legs(
                position_id=pos_id, symbol=sym, side=side, qty=qty, entry_price=ep, entry_t=entry_t, exit_t=exit_t,
                exit_legs=[(qty, p_exit, exit_reason)], exit_reason_last=exit_reason, right_censored=right_cens,
                holding_bars=H_h * 4, initial_stop_price=None, mfe=max(0.0, mfe_p * qty), mae=max(0.0, mae_p * qty), touched_tp=0,
                ctx=ctx, fee_tier="UNKNOWN", override_primary_scenario=primary_scen,
                extra={
                    "arm": "funding_carry_ls", "pair_id": pair_id,
                    "leg_role": ("SHORT_BUCKET" if side == "SHORT" else "LONG_BUCKET"),
                    "signal_bar_open_ts": decision_ts - 900, "decision_time": decision_ts, "expected_fill_time": entry_t,
                    "initial_risk_usdt": None, "funding_cashflow": fov["funding_cashflow"], "funding_status": fov["funding_status"],
                    "funding_settlement_count": fov["funding_settlement_count"], "entry_regime": ctx.regime_at_decision(decision_ts),
                    "include_funding_in_primary_net": True, "leverage_ref": lev_ref,
                },
            )
            trade_rows.append(row)
            pair_legs.append((side, notional_per_leg))
        if pair_legs:
            batch_exposures.append({"pair_id": pair_id, "t_grid": decision_ts, "net_dollar_exposure_usdt": sum(n if s == "LONG" else -n for s, n in pair_legs), "leg_imbalance_usdt": abs(sum(n if s == "LONG" else -n for s, n in pair_legs)), "legs_n": len(pair_legs)})

    derived = compute_all_derived_metrics(
        trade_rows, n_boot=ctx.n_boot, seed=int(prereg["bootstrap"]["candidate_seeds"]["A8"]),
        min_n_blocks_reference=ctx.min_n_blocks_ref, mde_max_reference=ctx.mde_max_ref, time_splits=ctx.time_splits,
    )
    metrics = derived["metrics"]
    net_sum = float(metrics["net_sum"] or 0.0)
    ledger_final_eq = eq0 + net_sum
    res["metrics"] = metrics
    res["folds"] = derived["folds"]
    res["folds_sign_flip_flag"] = derived["folds"]["folds_sign_flip_flag"]
    res["fold_sign_warning"] = derived["folds"].get("fold_sign_warning")
    res["fold_time_splits"] = {k: {"start_ts": int(ctx.time_splits[k]["start_ts"]), "end_ts": int(ctx.time_splits[k]["end_ts"])} for k in ("train", "val", "lockbox")}
    res["fragility_sensitivity_diagnostic_only"] = derived["fragility_sensitivity_diagnostic_only"]
    res["metrics_computation_params"] = {
        "n_boot": ctx.n_boot, "seed": int(prereg["bootstrap"]["candidate_seeds"]["A8"]),
        "min_n_blocks_reference": ctx.min_n_blocks_ref, "mde_max_reference": ctx.mde_max_ref, "primary_metrics_rows_basis": "all_trades_csv_rows",
    }
    res["p_raw"] = metrics.get("p_raw")
    res["primary_cost_scenario"] = primary_scen
    res["cost_scenarios"] = _cost_scenarios_summary_from_rows(trade_rows, primary_scen, "UNKNOWN")
    edge_status = "UNDERPOWERED" if metrics["power_reference_status"] == "UNDERPOWERED" else "NOT_ESTABLISHED"
    res["status"] = edge_status
    res["strategy_edge_status"] = edge_status
    res["power_reference_status"] = metrics["power_reference_status"]
    res["n_positions"] = int(metrics["n_positions"])
    res["n_skipped"] = len(skipped_rows)
    unique_pids = len({str(r["position_id"]) for r in trade_rows})
    res["intention_denominator_n"] = unique_pids + len(skipped_rows)
    res["denominator_reconciliation"] = {
        "convention": "A8 independent carry sleeve leg rows: each leg is a unique position_id in FUNDING_CARRY_RESEARCH sub-ledger (never blended with main or A4 ledger). Skipped CSV holds unexecuted selected leg intentions.",
        "unique_position_id_n": unique_pids, "trades_csv_row_n": len(trade_rows), "executed_position_n_for_intention": unique_pids,
        "skipped_csv_row_n": len(skipped_rows),
        "skipped_reason_code_histogram": dict(sorted(Counter(str(r.get("reason_code") or "") for r in skipped_rows).items())),
        "empty_reason_code_rows_n": sum(1 for r in skipped_rows if not str(r.get("reason_code") or "").strip()),
        "intention_denominator_n": unique_pids + len(skipped_rows),
        "formula": "intention_denominator_n = unique_position_id_n_in_trades_csv + skipped_csv_row_count",
    }
    gross_sum = metrics.get("gross_pnl_sum")
    cost_sum = (metrics.get("fees_sum") or 0.0) + (metrics.get("slippage_cost_sum") or 0.0)
    res["gross_to_cost_ratio_sum_over_sum"] = (gross_sum / cost_sum) if (gross_sum is not None and cost_sum > 0) else None
    res["ledger_initial_equity"] = eq0
    res["ledger_final_equity"] = ledger_final_eq
    res["ledger_net_sum_bridge_ok"] = abs(ledger_final_eq - (eq0 + net_sum)) < 1e-9
    res["funding_zero_fill_on_missing_count"] = 0
    res["a8_carry_diagnostics"] = {
        "funding_cashflow_sum_in_net": metrics.get("funding_overlay_sum"),
        "price_gross_pnl_ex_funding_sum": sum(float(r["price_gross_pnl_ex_funding"]) for r in trade_rows),
        "gross_pnl_incl_funding_sum": metrics.get("gross_pnl_sum"),
        "primary_net_includes_funding_cashflow": True,
        "extreme_funding_print_exclusion_sensitivity": {
            "settlement_cashflow_prints_count": len(all_funding_prints),
            "max_single_positive_print_usdt": (max(all_funding_prints) if all_funding_prints else None),
            "top3_positive_prints_sum_usdt": (sum(sorted(all_funding_prints, reverse=True)[:3]) if all_funding_prints else None),
            "exclude_top1_largest_cashflow_print_net_sum_usdt": (net_sum - max(all_funding_prints)) if all_funding_prints else None,
            "exclude_top3_largest_cashflow_prints_net_sum_usdt": (net_sum - sum(sorted(all_funding_prints, reverse=True)[:3])) if all_funding_prints else None,
            "note": "Sensitivity removes the largest 1 / 3 positive funding cashflow prints from sleeve net (holding other legs/costs unchanged) to show dependence on few extreme funding prints (§4.8).",
        },
        "feature_pit_validation": {"checked_n": feature_checked, "passed_n": feature_passed, "all_passed": feature_checked == feature_passed},
        "published_at_rule": "published_at = funding_time_s <= t_grid (decision as_of_cutoff = t_grid)",
        "funding_stale_symbol_exclusions_n": stale_exclusions,
        "missing_funding_not_zero_filled_skipped_legs_n": missing_funding_skips,
        "pool_gate_skipped_legs_n": pool_skips,
        "grids_with_insufficient_candidates_n": batches_no_trade,
        "distinct_funding_rates_in_cache_sample_n": len({round(float(r["funding_rate"]), 10) for rows in list(f_by_sym.values())[:5] for r in rows[:200]}),
        "max_net_dollar_imbalance_usdt_in_batches": max((b["leg_imbalance_usdt"] for b in batch_exposures), default=None),
        "batches_executed_n": len(batch_exposures),
    }
    res["positive_controls"] = {"status": "PASS" if (feature_checked == feature_passed and a8_nc["clean_alignment_ok"]) else "FAIL", "funding_feature_pit_all_passed": feature_checked == feature_passed}
    res["negative_controls"] = {"status": a8_nc["status"], "funding_timestamp_shift_asof_nc": a8_nc, "missing_funding_zero_filled_count": 0, "negative_control_red": a8_nc["status"] == "PASS"}
    res["negative_control_status"] = a8_nc["status"]
    res["execution_integrity_status"] = "PASS" if (a8_nc["status"] == "PASS" and feature_checked == feature_passed and res["ledger_net_sum_bridge_ok"] and res["funding_zero_fill_on_missing_count"] == 0) else "FAIL"
    res["execution_status"] = res["execution_integrity_status"]
    res["experiment_max_bar_open_ts"] = ctx.max_bar_open_read
    res["v2_oos_bar_violation_count"] = ctx.v2_violations
    assert ctx.v2_violations == 0 and ctx.max_bar_open_read < V2_START_TS
    return res, trade_rows, skipped_rows, {}


# ---------------------------------------------------------------------------
# A9: failed-breakout reversal (exact potential-event denominator closure)
# ---------------------------------------------------------------------------

def _simulate_a9_reversal_position(
    ctx: _Context,
    sym: str,
    rows15: Sequence[Mapping[str, Any]],
    s: Mapping[str, Any],
    a9p: Mapping[str, Any],
    position_id: str,
) -> tuple[dict[str, Any] | None, str | None]:
    side = str(s["side"])
    t_trig = int(s["trigger_bar_ts"])
    decision_ts = int(s["decision_time"])
    fill_ts = int(s["expected_fill_time"])
    if decision_ts != t_trig + 900 or fill_ts != decision_ts:
        return None, "A9_ANCHOR_MISMATCH"
    fi = ctx.fill_bar_idx_15m(sym, fill_ts)
    if fi is None or fill_ts >= V2_START_TS or fill_ts >= ctx.lockbox_entry_end:
        return None, "NO_NEXT_BAR_FILL_BEFORE_V2_CUTOFF"
    ep = float(rows15[fi]["o"])
    extreme = float(s["stop_extreme_price"])
    buf_bps = float(a9p["stop_buffer_bps"])
    min_dist_bps = float(a9p["min_stop_dist_bps"])
    raw_stop = extreme * (1.0 + buf_bps / 1e4) if side == "SHORT" else extreme * (1.0 - buf_bps / 1e4)
    min_dist = ep * min_dist_bps / 1e4
    if abs(ep - raw_stop) < min_dist:
        stop_price = ep + min_dist if side == "SHORT" else ep - min_dist
    else:
        stop_price = raw_stop
    stop_dist = abs(ep - stop_price)
    if stop_dist <= 0:
        return None, "INVALID_STOP_DISTANCE"
    eq_ref = float(a9p["equity_ref"])
    risk_amt = eq_ref * float(a9p["risk_pct"])
    max_notional = float(a9p["max_notional_usdt"])
    qty_notional_cap = max_notional / ep
    qty_risk = risk_amt / stop_dist
    qty = min(qty_notional_cap, qty_risk)
    H_exit = int(a9p["H_exit_bars"])
    h_look = int(a9p["atr_pct_lookback_bars"])
    # A9 ATR period wired via resolve_a9_atr_period (A9 locked prereg has no own numeric atr_period key;
    # falls back explicitly to shared candidate_definitions.A3.atr_period = 14 and records param_source_key in result/audit).
    # Note: a9p['atr_pct_quantile'] (0.5) is pre-registered NON-RULE metadata and is intentionally NOT applied as a filter.
    atr_period_resolved, _atr_period_src = resolve_a9_atr_period(a9p, ctx.prereg)
    atr_arr = ctx.atr15_cached(sym, atr_period_resolved)
    sig_idx = fi - 1  # trigger bar index
    cur_atr = atr_arr[sig_idx] if 0 <= sig_idx < len(atr_arr) else None
    prior_atrs = [v for v in atr_arr[max(0, sig_idx - h_look):sig_idx] if v is not None] if cur_atr is not None else []
    atr_rank = (sum(1 for v in prior_atrs if float(v) < float(cur_atr)) / len(prior_atrs)) if prior_atrs and cur_atr is not None else None

    mfe_p = 0.0
    mae_p = 0.0
    stopped = False
    stop_fill_p = None
    gap_exit_p = None
    exit_p = None
    exit_t = None
    exit_reason = None
    right_cens = False
    last_j = fi - 1
    max_j = min(fi + H_exit - 1, len(rows15) - 1)
    for j in range(fi, max_j + 1):
        b = rows15[j]
        if int(b["t"]) + 900 > V2_START_TS:
            break
        ctx.touch_bar(int(b["t"]), 900)
        h, l, o = float(b["h"]), float(b["l"]), float(b["o"])
        if side == "LONG":
            mfe_p = max(mfe_p, h - ep)
            mae_p = max(mae_p, ep - l)
            hit = l <= stop_price
        else:
            mfe_p = max(mfe_p, ep - l)
            mae_p = max(mae_p, h - ep)
            hit = h >= stop_price
        last_j = j
        if hit:
            stopped = True
            stop_fill_p = stop_price
            exit_p = stop_price
            exit_t = int(b["t"])
            exit_reason = "INITIAL_STOP_HIT"
            gap_exit_p = min(o, stop_price) if side == "LONG" else max(o, stop_price)
            break
    if not stopped:
        hj = fi + H_exit
        if hj < len(rows15) and int(rows15[hj]["t"]) + 900 <= V2_START_TS:
            ctx.touch_bar(int(rows15[hj]["t"]), 900)
            exit_p = float(rows15[hj]["o"])
            exit_t = int(rows15[hj]["t"])
            exit_reason = "FIXED_HORIZON_NEXT_OPEN_EXIT"
            last_j = max(fi - 1, hj - 1)
        else:
            last_b = rows15[-1]
            ctx.touch_bar(int(last_b["t"]), 900)
            praw = float(last_b["c"])
            exit_p = praw * (1.0 - 0.001) if side == "LONG" else praw * (1.0 + 0.001)
            exit_t = int(last_b["t"])
            exit_reason = "ADMIN_PRE_V2_CUTOFF_MTM"
            right_cens = True
            last_j = len(rows15) - 1
    fov = funding_overlay_for_holding(side, qty, ep, fill_ts, int(exit_t), ctx.funding_sched_for(sym))
    row = _position_trade_row_from_legs(
        position_id=position_id, symbol=sym, side=side, qty=qty, entry_price=ep, entry_t=fill_ts, exit_t=int(exit_t),
        exit_legs=[(qty, float(exit_p), str(exit_reason))], exit_reason_last=str(exit_reason), right_censored=right_cens,
        holding_bars=max(1, last_j - fi + 1), initial_stop_price=stop_price,
        mfe=max(0.0, mfe_p * qty), mae=max(0.0, mae_p * qty),
        touched_tp=1 if (stop_dist * qty) > 0 and (max(0.0, mfe_p * qty) >= stop_dist * qty) else 0,
        ctx=ctx, fee_tier="UNKNOWN",
        extra={
            "signal_bar_open_ts": t_trig, "decision_time": decision_ts, "expected_fill_time": fill_ts,
            "fill_anchor": "next_bar_open_after_trigger_close", "stop_price": stop_price, "stop_fill_price": stop_fill_p,
            "initial_risk_usdt": stop_dist * qty, "funding_cashflow": fov["funding_cashflow"], "funding_status": fov["funding_status"],
            "funding_settlement_count": fov["funding_settlement_count"], "entry_regime": ctx.regime_at_decision(decision_ts),
            "atr_at_signal": cur_atr, "atr_pct_rank": atr_rank, "leverage_ref": float(a9p["leverage_ref"]),
            "pair_id": str(s["event_id"]), "leg_role": "REVERSAL_POSITION",
        },
    )
    base_costs = float(row["fees_total"] or 0.0) + float(row["slippage_cost_total"] or 0.0)
    if stopped and gap_exit_p is not None:
        row["cost_gap_net"] = _gross(side, ep, gap_exit_p, qty) - base_costs
    return row, None


def build_a9(root: Path, ctx: _Context, prereg: Mapping[str, Any], prereg_file_sha: str, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    import inspect
    cid = "A9"
    a9p = prereg["candidate_definitions"]["A9"]
    trade_rows: list[dict[str, Any]] = []
    skipped_rows: list[dict[str, Any]] = []
    potential_rows: list[dict[str, Any]] = []
    seq = 0
    sig_counts = Counter()
    n_long = 0
    n_short = 0

    for sym in sorted(ctx.bars15.keys()):
        rows15 = ctx.bars15[sym]
        events, sigs = cs.generate_a9_signals(rows15, sym, a9p)
        sig_by_eid = {str(s["event_id"]): s for s in sigs}
        for ev in events:
            b_ts = int(ev["breakout_bar_ts"])
            if b_ts < EXP_START_TS or b_ts >= ctx.lockbox_entry_end:
                continue
            sig_counts["potential_total"] += 1
            if ev["triggered_reversal"]:
                sig_counts["triggered_event_n"] += 1
            else:
                sig_counts["non_triggered_event_n"] += 1
            pinfo = _pool_info(ctx.pool, sym, b_ts + 900, b_ts + 900, "RECORD")
            disp = "SKIPPED"
            frc = None
            if not ev["triggered_reversal"]:
                seq += 1
                rc = str(ev["non_trigger_reason_code"] or "CLOSE_DID_NOT_REENTER_WITHIN_K")
                sk = _pool_skip_dict(cid, seq, sym, ev["direction"], pinfo, b_ts, None, rc, "non-triggered potential breakout event retained in full denominator", event_id=ev["event_id"], triggered_reversal=False)
                sk["signal_bar_open_ts"] = b_ts
                sk["decision_time"] = b_ts + 900
                skipped_rows.append(sk)
                frc = rc
            else:
                s = sig_by_eid.get(str(ev["event_id"]))
                if s is None:
                    seq += 1
                    rc = "SIGNAL_RECORD_MISSING_FOR_TRIGGERED_EVENT"
                    skipped_rows.append(_pool_skip_dict(cid, seq, sym, ev["direction"], pinfo, b_ts, None, rc, "triggered event had no signal record", event_id=ev["event_id"], triggered_reversal=True))
                    frc = rc
                else:
                    fill_ts = int(s["expected_fill_time"])
                    pinfo_e = _pool_info(ctx.pool, sym, fill_ts, fill_ts, "GATE")
                    pinfo["pool_version"] = pinfo_e["pool_version"]
                    if not pinfo_e["pool_gate_ok"]:
                        seq += 1
                        rc = "OUT_OF_POOL_AT_ENTRY"
                        skipped_rows.append(_pool_skip_dict(cid, seq, sym, s["side"], pinfo_e, b_ts, fill_ts, rc, "not in manifest pool at entry", event_id=ev["event_id"], triggered_reversal=True))
                        skipped_rows[-1]["signal_bar_open_ts"] = int(s["trigger_bar_ts"])
                        skipped_rows[-1]["decision_time"] = fill_ts
                        frc = rc
                    else:
                        # unique deterministic position id per (symbol, breakout bar, reversal side); one event_id per such triple
                        pos_id = f"A9-{sym}-{b_ts}-{s['side']}"
                        row, sk_rc = _simulate_a9_reversal_position(ctx, sym, rows15, s, a9p, pos_id)
                        if row is None:
                            seq += 1
                            rc = sk_rc or "NO_NEXT_BAR_FILL_BEFORE_V2_CUTOFF"
                            skipped_rows.append(_pool_skip_dict(cid, seq, sym, s["side"], pinfo_e, b_ts, fill_ts, rc, "triggered reversal could not fill pre-v2", event_id=ev["event_id"], triggered_reversal=True))
                            skipped_rows[-1]["signal_bar_open_ts"] = int(s["trigger_bar_ts"])
                            skipped_rows[-1]["decision_time"] = fill_ts
                            frc = rc
                        else:
                            trade_rows.append(row)
                            disp = "TRADE"
                            frc = "EXECUTED"
                            if s["side"] == "LONG":
                                n_long += 1
                            else:
                                n_short += 1
            potential_rows.append({
                "event_id": ev["event_id"], "symbol": sym, "breakout_bar_ts": b_ts, "direction": ev["direction"],
                "prior_high_N": ev["prior_high_N"], "prior_low_N": ev["prior_low_N"], "volume_ratio": ev["volume_ratio"],
                "triggered_reversal": bool(ev["triggered_reversal"]), "trigger_bar_ts": ev.get("trigger_bar_ts"),
                "non_trigger_reason_code": ev["non_trigger_reason_code"], "final_disposition": disp, "final_reason_code": frc,
            })

    potential_total = len(potential_rows)
    triggered_n = sum(1 for r in potential_rows if r["triggered_reversal"])
    non_trig_n = potential_total - triggered_n
    trades_n = len(trade_rows)
    skips_n = len(skipped_rows)
    closure_ok = (potential_total == trades_n + skips_n and triggered_n + non_trig_n == potential_total and len({r["event_id"] for r in potential_rows}) == potential_total)

    # A9 negative controls: ±1 bar (±900s) breakout_bar_ts shift must BOTH raise A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT on clean sample
    nc_sym = "BTCUSDT"
    all_bars_btc = ctx.bars15[nc_sym]
    _ev_btc, sigs_btc = cs.generate_a9_signals(all_bars_btc, nc_sym, a9p)
    clean_sigs = [dict(s) for s in sigs_btc if EXP_START_TS <= int(s["breakout_bar_ts"]) < ctx.lockbox_entry_end][:40]
    clean_a9_ok = bool(cs.verify_a9_event_timestamp_alignment(all_bars_btc, clean_sigs, a9p))
    shift_minus_1 = [dict(s, breakout_bar_ts=int(s["breakout_bar_ts"]) - 900) for s in clean_sigs]
    shift_plus_1 = [dict(s, breakout_bar_ts=int(s["breakout_bar_ts"]) + 900) for s in clean_sigs]
    nc_minus = _catch_matrix_nc(lambda: cs.verify_a9_event_timestamp_alignment(all_bars_btc, shift_minus_1, a9p), "A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT")
    nc_plus = _catch_matrix_nc(lambda: cs.verify_a9_event_timestamp_alignment(all_bars_btc, shift_plus_1, a9p), "A9_ASSERT_EVENT_TIMESTAMP_ALIGNMENT")
    sig_params = list(inspect.signature(cs.generate_a9_signals).parameters.keys())

    res = _base_result(cid, prereg, prereg_file_sha)
    res["experiment_tier"] = "ENTRY_EXPERIMENT"
    res["name"] = "A9 failed-breakout reversal (independent risk budget, full potential denominator)"
    res["primary_variable"] = "failed-breakout close re-entry reversal signal (N=20, K=3, vol_ratio>=1.2) with independent risk budget"
    _attach_metrics_and_counts(ctx, res, cid, trade_rows, skipped_rows)
    res["a9_params_locked"] = dict(a9p)
    res["risk_budget_rule"] = {
        "equity_ref": float(a9p["equity_ref"]), "risk_pct": float(a9p["risk_pct"]), "risk_amt_usdt": float(a9p["equity_ref"]) * float(a9p["risk_pct"]),
        "max_notional_usdt": float(a9p["max_notional_usdt"]),
        "qty_formula_exact_dimension_units": "stop_dist = abs(entry_price - stop_price); qty = min(max_notional_usdt / entry_price, (equity_ref*risk_pct) / stop_dist) [both terms in coin units; prereg string /entry_price applies to notional cap term]",
        "initial_risk_usdt_column": "abs(entry_price - stop_price) * qty (actual initial risk USDT after notional cap)",
        "stop_rule": "beyond failed-breakout extreme +/- stop_buffer_bps with min_stop_dist_bps floor from entry price; intrabar stop checked each 15m bar; horizon exit at next 15m open after H_exit_bars or admin MTM + 10bps close cost at cutoff",
        "independence_note": "Never conditions on main-ledger stop, prior position PnL, or post-stop future rebound; generate_a9_signals signature has ONLY (bars, symbol, params).",
    }
    res["a9_denominator"] = {
        "potential_total": potential_total, "triggered_event_n": triggered_n, "non_triggered_event_n": non_trig_n,
        "trade_row_count": trades_n, "skipped_row_count": skips_n,
        "filled_triggered_n": trades_n, "unfilled_or_skipped_triggered_n": triggered_n - trades_n,
        "non_triggered_plus_unfilled_skipped_n": non_trig_n + (triggered_n - trades_n),
        "potential_total_equals_trades_plus_skipped": potential_total == trades_n + skips_n,
        "triggered_plus_non_triggered_equals_potential": (triggered_n + non_trig_n == potential_total),
        "unique_event_ids_n": len({r["event_id"] for r in potential_rows}),
        "potential_events_csv_filename": "potential_breakout_events.csv",
        "long_trades_n": n_long, "short_trades_n": n_short,
    }
    res["denominator_reconciliation"]["potential_total"] = potential_total
    res["denominator_reconciliation"]["formula"] = "potential_total == trades_csv_row_count + skipped_csv_row_count (every potential breakout event maps to EXACTLY ONE trade row OR ONE skipped row); unique_position_id_n == trades_csv_row_count"
    res["independence_and_signature_audit"] = {
        "generate_a9_signals_signature_params": sig_params,
        "signature_has_no_position_or_stop_history_param": all(p not in " ".join(sig_params).lower() for p in ("position", "history", "stop_history", "prior_trade")),
        "uses_main_ledger_stop_or_loss_conditioning": False, "uses_post_stop_future_rebound": False,
        "atr_pct_rank_rule": "fraction of prior atr_pct_lookback_bars ATR values (ATR period resolved by resolve_a9_atr_period; locked value = 14 via candidate_definitions.A3.atr_period) strictly below current ATR, window EXCLUDES signal/trigger bar itself",
        "atr_period_resolution": {"resolved_period": resolve_a9_atr_period(a9p, prereg)[0], "param_source_key": resolve_a9_atr_period(a9p, prereg)[1], "note": "A9 prereg has no own numeric atr_period key; shared locked ATR period key explicitly recorded"},
        "non_rule_metadata_keys_declaration": "candidate_definitions.A9.atr_pct_quantile (0.5) is pre-registered non-rule descriptive metadata: NOT used as a quantile filter or any rule parameter. candidate_definitions.A9.notional_usdt_cap_ref is a reference alias of effective key max_notional_usdt.",
    }
    res["a9_negative_controls"] = {
        "clean_sample_n": len(clean_sigs), "clean_timestamp_alignment_ok": clean_a9_ok,
        "shift_minus_1_bar_nc": nc_minus, "shift_plus_1_bar_nc": nc_plus,
    }
    all_nc_ok = bool(clean_a9_ok and nc_minus["code_matched"] and nc_plus["code_matched"] and closure_ok)
    res["positive_controls"] = {"status": "PASS" if clean_a9_ok else "FAIL", "clean_event_timestamp_alignment_passed": clean_a9_ok, "clean_sample_n": len(clean_sigs)}
    res["negative_controls"] = {
        "status": "PASS" if all_nc_ok else "FAIL",
        "clean_alignment_passed": clean_a9_ok,
        "breakout_timestamp_shift_minus_1_bar": nc_minus, "breakout_timestamp_shift_plus_1_bar": nc_plus,
        "denominator_closure_ok": closure_ok, "negative_control_red": all_nc_ok,
    }
    res["negative_control_status"] = res["negative_controls"]["status"]
    res["execution_integrity_status"] = "PASS" if all_nc_ok else "FAIL"
    res["execution_status"] = res["execution_integrity_status"]
    res["cost_gap_note"] = "cost_gap_net = open-gap-through-stop fill (min(open,stop) LONG / max(open,stop) SHORT) with base itemized fees/slippage on stopped trades; None on non-stopped trades."
    return res, trade_rows, skipped_rows, {"potential_breakout_events.csv": (potential_rows, A9_POTENTIAL_FIELDS)}


# ---------------------------------------------------------------------------
# Independent CSV readback verifier (fresh open/csv.DictReader from disk)
# ---------------------------------------------------------------------------

_TRADE_INT_COLS = frozenset({
    "entry_time", "exit_time", "decision_time", "signal_bar_open_ts", "expected_fill_time", "fill_time",
    "funding_settlement_count", "touched_tp", "holding_bars",
})
_TRADE_BOOL_COLS = frozenset({"right_censored", "pool_at_entry", "pool_at_exit", "capacity_truncated"})
_TRADE_STR_COLS = frozenset({
    "position_id", "pair_id", "arm", "leg_role", "symbol", "side", "fill_anchor", "funding_status",
    "cluster_id", "market_cluster_id", "utc_day", "pool_version", "pool_version_exit", "pool_manifest_sha256",
    "pool_gate_status", "exit_reason", "entry_regime", "stop_pct_source",
})


def _parse_trade_csv_value(col: str, raw: str) -> Any:
    if col in _TRADE_STR_COLS:
        return raw
    if raw == "":
        return None
    if col in _TRADE_BOOL_COLS:
        return True if raw == "True" else (False if raw == "False" else None)
    if col in _TRADE_INT_COLS:
        return int(float(raw))
    try:
        return float(raw)
    except ValueError:
        return raw


def _read_trades_csv_from_disk(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = list(reader.fieldnames or [])
        out = []
        for raw_row in reader:
            out.append({k: _parse_trade_csv_value(k, raw_row.get(k, "")) for k in fields})
    return out, fields


def _read_plain_csv_from_disk(path: Path) -> list[dict[str, str]]:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _compare_trees(exp: Any, act: Any, label: str, mismatches: list[str], max_diff_box: list[float], tol: float = 1e-9) -> None:
    if isinstance(exp, Mapping) and isinstance(act, Mapping):
        ek, ak = set(exp.keys()), set(act.keys())
        if ek != ak:
            if len(mismatches) < 80:
                mismatches.append(f"{label}:keys_only_exp={sorted(ek - ak)[:6]}_only_act={sorted(ak - ek)[:6]}")
        for k in sorted(ek & ak):
            _compare_trees(exp[k], act[k], f"{label}.{k}", mismatches, max_diff_box, tol)
        return
    if isinstance(exp, (list, tuple)) and isinstance(act, (list, tuple)):
        if len(exp) != len(act):
            if len(mismatches) < 80:
                mismatches.append(f"{label}:list_len {len(exp)} != {len(act)}")
            return
        for i, (a, b) in enumerate(zip(exp, act)):
            _compare_trees(a, b, f"{label}[{i}]", mismatches, max_diff_box, tol)
        return
    if exp is None or act is None:
        if exp is not act and len(mismatches) < 80:
            mismatches.append(f"{label}:None_mismatch {exp!r} vs {act!r}")
        return
    if isinstance(exp, bool) or isinstance(act, bool):
        if exp is not act and len(mismatches) < 80:
            mismatches.append(f"{label}:bool_mismatch {exp!r} vs {act!r}")
        return
    if isinstance(exp, (int, float)) and isinstance(act, (int, float)):
        d = abs(float(exp) - float(act))
        if d > max_diff_box[0]:
            max_diff_box[0] = d
        if d > tol and len(mismatches) < 80:
            mismatches.append(f"{label}:abs_diff={d} ({exp} vs {act})")
        return
    if exp != act and len(mismatches) < 80:
        mismatches.append(f"{label}:value_mismatch {exp!r} vs {act!r}")


def verify_run_dir(run_dir: Path | str) -> dict[str, Any]:
    """独立从磁盘重新打开 JSON/CSV 回读重算并比对（容差 < 1e-9；不依赖 runner 内存行）。"""
    rd = Path(run_dir)
    with open(rd / "result.json", "r", encoding="utf-8") as fh:
        result = json.load(fh)
    trade_rows, _tf = _read_trades_csv_from_disk(rd / "trades.csv")
    skipped_disk = _read_plain_csv_from_disk(rd / "skipped_opportunities.csv")

    cid = str(result.get("candidate_id"))
    mismatches: list[str] = []
    metrics_max_diff_box = [0.0]
    metrics_other_mismatch_count = [0]
    arms_mismatches: list[str] = []
    folds_mismatches: list[str] = []
    frag_mismatches: list[str] = []
    cost_mismatches: list[str] = []

    hist = dict(sorted(Counter(str(r.get("reason_code") or "") for r in skipped_disk).items()))
    empty_rc_n = sum(1 for r in skipped_disk if not str(r.get("reason_code") or "").strip())
    unique_pids = len({str(r.get("position_id") or "") for r in trade_rows})
    trades_row_n = len(trade_rows)
    skipped_row_n = len(skipped_disk)

    mcp = result.get("metrics_computation_params") or {}
    metrics_obj = result.get("metrics")
    metrics_equal = False
    arms_equal = True
    folds_equal = True
    frag_equal = True
    cost_equal = True

    if metrics_obj is None:
        # NOT_EVALUATED / NOT_RUN / coverage-insufficient branch: metrics must stay None (never 0)
        recomputed_n_positions = 0
        metrics_equal = (metrics_obj is None and len(trade_rows) == 0 and int(result.get("n_positions", -1)) == 0 and result.get("p_raw") is None)
        if not metrics_equal:
            mismatches.append("null_metrics_branch_invariant_failed")
        folds_equal = (result.get("folds") is None)
        frag_equal = (result.get("fragility_sensitivity_diagnostic_only") is None)
        cost_equal = (result.get("cost_scenarios") is None)
        if not (folds_equal and frag_equal and cost_equal):
            mismatches.append("null_metrics_derived_blocks_not_none")
    else:
        mfilter = result.get("metrics_row_filter") or {}
        mrows = [r for r in trade_rows if all(str(r.get(k) or "") == str(v) for k, v in mfilter.items())]
        derived = compute_all_derived_metrics(
            mrows, n_boot=int(mcp["n_boot"]), seed=int(mcp["seed"]),
            min_n_blocks_reference=int(mcp["min_n_blocks_reference"]), mde_max_reference=float(mcp["mde_max_reference"]),
            time_splits=result.get("fold_time_splits"),
        )
        def _legacy_metric_view(m_cmp: Mapping[str, Any], stored_m: Mapping[str, Any]) -> dict[str, Any]:
            # Backward compatibility for reading pre-fix run dirs (never rewrites them): map whitelist PASS back to legacy detail label
            out_m = dict(m_cmp)
            if "power_reference_detail_label" not in stored_m:
                out_m.pop("power_reference_detail_label", None)
                if out_m.get("power_reference_status") == "PASS":
                    out_m["power_reference_status"] = "POWER_REFERENCES_MET_EXPLORATORY_ONLY"
            return out_m

        _compare_trees(_legacy_metric_view(derived["metrics"], metrics_obj), metrics_obj, "metrics", mismatches, metrics_max_diff_box)
        metrics_equal = not mismatches
        recomputed_n_positions = int(derived["metrics"]["n_positions"])

        derived_by_arm: dict[str, Any] = {}
        if result.get("metrics_by_arm"):
            for arm in sorted(result["metrics_by_arm"].keys()):
                sub = [r for r in trade_rows if str(r.get("arm") or "") == arm]
                seed_arm = int((result.get("arm_metrics_seeds") or {}).get(arm, mcp["seed"]))
                am = compute_metrics_from_csv_rows(
                    sub, n_boot=int(mcp["n_boot"]), seed=seed_arm,
                    min_n_blocks_reference=int(mcp["min_n_blocks_reference"]), mde_max_reference=float(mcp["mde_max_reference"]),
                )
                derived_by_arm[arm] = _legacy_metric_view(am, result["metrics_by_arm"][arm])
            _compare_trees(derived_by_arm, result["metrics_by_arm"], "metrics_by_arm", arms_mismatches, metrics_max_diff_box)
        arms_equal = not arms_mismatches

        # folds / fragility / cost_scenarios are recomputed on the same mrows basis and share tolerance tracking separately
        mcp_other_box = [0.0]
        _compare_trees(derived["folds"], result.get("folds"), "folds", folds_mismatches, mcp_other_box)
        _compare_trees(derived["fragility_sensitivity_diagnostic_only"], result.get("fragility_sensitivity_diagnostic_only"), "fragility", frag_mismatches, mcp_other_box)
        exp_cost = _cost_scenarios_summary_from_rows(mrows, result.get("primary_cost_scenario") or "base", "UNKNOWN")
        _compare_trees(exp_cost, result.get("cost_scenarios"), "cost_scenarios", cost_mismatches, mcp_other_box)
        folds_equal = not folds_mismatches
        frag_equal = not frag_mismatches
        cost_equal = not cost_mismatches

    n_skipped_ok = int(result.get("n_skipped", -1)) == skipped_row_n
    n_positions_field_ok = True if metrics_obj is None else (int(result.get("n_positions", -1)) == recomputed_n_positions)
    denom_recon = result.get("denominator_reconciliation") or {}
    expected_intent_n = unique_pids + skipped_row_n
    denom_formula_ok = (
        int(result.get("intention_denominator_n", -1)) == expected_intent_n
        and int(denom_recon.get("unique_position_id_n", -1)) == unique_pids
        and int(denom_recon.get("skipped_csv_row_n", -1)) == skipped_row_n
        and int(denom_recon.get("intention_denominator_n", -1)) == expected_intent_n
        and int(denom_recon.get("empty_reason_code_rows_n", -1)) == empty_rc_n
        and (denom_recon.get("skipped_reason_code_histogram") or {}) == hist
    )
    skipped_reconciliation_ok = bool(n_skipped_ok and empty_rc_n == 0 and (denom_recon.get("skipped_reason_code_histogram") or {}) == hist)

    a9_potential_ok = True
    potential_total_disk = None
    if cid == "A9":
        p_path = rd / "potential_breakout_events.csv"
        prow = _read_plain_csv_from_disk(p_path) if p_path.is_file() else []
        potential_total_disk = len(prow)
        trig_n = sum(1 for r in prow if r.get("triggered_reversal") == "True")
        non_trig_n = potential_total_disk - trig_n
        uniq_ev = len({str(r.get("event_id") or "") for r in prow})
        a9d = result.get("a9_denominator") or {}
        a9_potential_ok = bool(
            potential_total_disk > 0
            and potential_total_disk == trades_row_n + skipped_row_n
            and (trig_n + non_trig_n) == potential_total_disk
            and uniq_ev == potential_total_disk
            and int(a9d.get("potential_total", -1)) == potential_total_disk
            and int(a9d.get("trade_row_count", -1)) == trades_row_n
            and int(a9d.get("skipped_row_count", -1)) == skipped_row_n
        )
        if not a9_potential_ok:
            mismatches.append(f"A9_potential_denominator_closure_failed: pot={potential_total_disk} trades={trades_row_n} skips={skipped_row_n}")

    # New quality-round fields: verify against disk CSV row counts when present (optional for legacy/test dirs)
    prc_disk = {
        "pool_at_entry_true_n": sum(1 for r in trade_rows if r.get("pool_at_entry") in (True, "True")),
        "pool_at_entry_false_n": sum(1 for r in trade_rows if r.get("pool_at_entry") in (False, "False")),
        "pre_manifest_admitted_n": sum(1 for r in trade_rows if str(r.get("pool_version") or "") == "NO_MANIFEST_SEGMENT_YET"),
        "known_segment_pool_at_entry_false_n": sum(1 for r in trade_rows if str(r.get("pool_version") or "") not in ("", "NO_MANIFEST_SEGMENT_YET") and r.get("pool_at_entry") in (False, "False")),
    }
    pool_counts_ok = True
    if result.get("pool_row_counts") is not None:
        stored_prc = result["pool_row_counts"]
        pool_counts_ok = all(int(stored_prc.get(k, -1)) == v for k, v in prc_disk.items())
        if not pool_counts_ok:
            mismatches.append("pool_row_counts_mismatch_disk_trades_csv")
    rc_disk_n = sum(1 for r in trade_rows if r.get("right_censored") in (True, "True"))
    rc_rule_ok = True
    if result.get("right_censored_cost_rule") is not None:
        rc_rule_ok = int(result["right_censored_cost_rule"].get("right_censored_row_n", -1)) == rc_disk_n
        if not rc_rule_ok:
            mismatches.append("right_censored_row_n_mismatch_disk_trades_csv")
    trades_csv_row_n_top_ok = True
    if result.get("trades_csv_row_n") is not None:
        trades_csv_row_n_top_ok = int(result.get("trades_csv_row_n", -1)) == trades_row_n
        if not trades_csv_row_n_top_ok:
            mismatches.append("top_level_trades_csv_row_n_mismatch")

    denominator_reconciliation_ok = bool(denom_formula_ok and n_positions_field_ok and a9_potential_ok and pool_counts_ok and rc_rule_ok and trades_csv_row_n_top_ok)

    trades_sha = sha256_file(rd / "trades.csv")
    skipped_sha = sha256_file(rd / "skipped_opportunities.csv")
    file_sha_ok = (result.get("trades_csv_sha256") == trades_sha and result.get("skipped_csv_sha256") == skipped_sha)
    extra_shas = result.get("extra_csv_file_sha256s") or {}
    for ename, esha in extra_shas.items():
        ep = rd / ename
        if not ep.is_file() or sha256_file(ep) != esha:
            file_sha_ok = False
            mismatches.append(f"extra_csv_sha_mismatch:{ename}")
    if not file_sha_ok:
        mismatches.append("trades_or_skipped_csv_sha256_mismatch")

    all_mismatch_lists_clean = not (mismatches or arms_mismatches or folds_mismatches or frag_mismatches or cost_mismatches)
    csv_readback_consistent = bool(
        metrics_equal and arms_equal and folds_equal and frag_equal and cost_equal
        and skipped_reconciliation_ok and denominator_reconciliation_ok and file_sha_ok and all_mismatch_lists_clean
    )
    combined_mismatches = (mismatches + arms_mismatches[:10] + folds_mismatches[:10] + frag_mismatches[:10] + cost_mismatches[:10])[:80]

    rb_obj = {
        "candidate_id": cid,
        "run_id": result.get("run_id") or rd.name,
        "run_dir": str(rd).replace("\\", "/"),
        "trades_csv_sha256": trades_sha,
        "skipped_csv_sha256": skipped_sha,
        "result_json_sha256": sha256_file(rd / "result.json"),
        "trades_csv_rows_n": trades_row_n,
        "unique_position_n": unique_pids,
        "skipped_csv_rows_n": skipped_row_n,
        "recomputed_n_positions": int(recomputed_n_positions),
        "recomputed_n_skipped": int(skipped_row_n),
        "skipped_reason_code_histogram": hist,
        "empty_reason_code_rows_n": int(empty_rc_n),
        "metrics_max_abs_diff": (float(metrics_max_diff_box[0]) if metrics_obj is not None else None),
        "metrics_equal_after_csv_readback": bool(metrics_equal),
        "metrics_by_arm_equal_after_csv_readback": bool(arms_equal),
        "arms_checked": sorted(result["metrics_by_arm"].keys()) if result.get("metrics_by_arm") else [],
        "folds_equal_after_csv_readback": bool(folds_equal),
        "fragility_equal_after_csv_readback": bool(frag_equal),
        "cost_scenarios_equal_after_csv_readback": bool(cost_equal),
        "skipped_reconciliation_ok": bool(skipped_reconciliation_ok),
        "denominator_reconciliation_ok": bool(denominator_reconciliation_ok),
        "file_sha256_match": bool(file_sha_ok),
        "a9_potential_denominator_ok": bool(a9_potential_ok),
        "potential_breakout_total_from_csv": potential_total_disk,
        "pool_row_counts_match_csv": bool(pool_counts_ok),
        "right_censored_count_match_csv": bool(rc_rule_ok),
        "trades_csv_row_n_top_match_csv": bool(trades_csv_row_n_top_ok),
        "tolerance_abs": 1e-9,
        "csv_readback_consistent": bool(csv_readback_consistent),
        "mismatch_fields": combined_mismatches,
        "strategy_verdict": "NO_GO", "live_permission": "NO_GO",
    }
    return rb_obj


# ---------------------------------------------------------------------------
# PIT shared evidence & matrix runner / summary CSV
# ---------------------------------------------------------------------------

def build_pit_evidence_summary(root: Path, prereg: Mapping[str, Any]) -> dict[str, Any]:
    root = Path(root)
    pit_nc = ph.run_pit_negative_controls()
    nc_manifest_path = root / RES_DIR_REL / "pit_nc_manifest.json"
    nc_manifest = _load_json(nc_manifest_path)
    # Compare full per-case (case_id, assertion_id, expected_failure_reason) tuples AND observed assertion codes vs expected codes
    man_triples = sorted((str(c.get("case_id")), str(c.get("assertion_id")), str(c.get("expected_failure_reason"))) for c in nc_manifest["cases"])
    run_triples = sorted((str(c.get("case_id")), str(c.get("assertion_id")), str(c.get("expected_failure_reason"))) for c in pit_nc["cases"])
    man_expected_codes = sorted(str(c.get("expected_failure_reason")) for c in nc_manifest["cases"])
    run_observed_codes = sorted(str(c.get("observed_assertion_code")) for c in pit_nc["cases"])
    pit_nc_manifest_match = bool(
        int(nc_manifest["expected_n"]) == int(pit_nc["pit_nc_expected_n"])
        and len(nc_manifest["cases"]) == 5
        and man_triples == run_triples
        and man_expected_codes == run_observed_codes
    )
    nc_manifest_codes = man_expected_codes

    bars_btc = _load_json(root / prereg["data"]["bars_cache_path"])["bars_15m"]["BTCUSDT"][:1500]
    closes = [float(b["c"]) for b in bars_btc]
    t1 = ph.check_truncation_invariance(lambda bs: ph.ema_series([float(b["c"]) for b in bs], span=20), bars_btc, [300, 600, 1000, 1400])
    t2 = ph.check_truncation_invariance(lambda bs: ph.atr_series(bs, period=14), bars_btc, [300, 600, 1000, 1400])
    t3 = ph.check_truncation_invariance(lambda vs: [ph.rolling_quantile_at(vs, i, 20, 0.5) for i in range(len(vs))], closes, [300, 600, 1000, 1400])
    trunc_viol = int(t1["truncation_violation_count"]) + int(t2["truncation_violation_count"]) + int(t3["truncation_violation_count"])
    ema_stab = ph.check_ema_startup_stability(closes[400:800], closes[350:400], closes[:400], span=20, burn_in_bars=300, abs_tol=1e-6)

    sd_path = root / RES_DIR_REL / "pit_signal_type_denominator_v2.json"
    sd_doc = _load_json(sd_path)
    sd_eval = ph.evaluate_signal_type_denominator(sd_doc)
    per_st = sd_eval["per_signal_type"]
    ne_reason_ok = all(str(x.get("not_evaluated_reason_code") or "").strip() for x in per_st if x.get("coverage_status") != "COVERED_BY_HARNESS_ASSERTIONS")
    emb = sd_doc["evaluation_summary"]
    embedded_match = (
        int(emb["evaluated_signal_type_n"]) == int(sd_eval["evaluated_signal_type_n"])
        and int(emb["not_evaluated_signal_type_n"]) == int(sd_eval["not_evaluated_signal_type_n"])
        and int(emb["pass_signal_type_n"]) == int(sd_eval["pass_signal_type_n"])
        and int(emb["fail_signal_type_n"]) == int(sd_eval["fail_signal_type_n"])
        and [x.get("evaluation_result") for x in emb["per_signal_type"]] == [x.get("evaluation_result") for x in per_st]
        and [x.get("observed_fault_code") for x in emb["per_signal_type"] if x.get("coverage_status") != "NOT_EVALUATED"] == [x.get("observed_fault_code") for x in per_st if x.get("coverage_status") != "NOT_EVALUATED"]
    )
    covered_st = [x for x in per_st if x.get("coverage_status") != "NOT_EVALUATED"]
    all_strategy_assert_verified = all(
        x.get("strategy_specific_assertion_verified") is True and x.get("clean_positive_control_pass") is True and x.get("fault_injection_caught") is True
        for x in covered_st
    ) and len(covered_st) == 6

    um_path = root / RES_DIR_REL / "pit_universe_manifest.json"
    um = _load_json(um_path)
    return {
        "pit_nc_captured_n": int(pit_nc["pit_nc_captured_n"]), "pit_nc_expected_n": int(pit_nc["pit_nc_expected_n"]),
        "pit_nc_capture_ratio": float(pit_nc["pit_nc_capture_ratio"]), "clean_positive_controls_passed": int(pit_nc["clean_positive_controls_passed"]),
        "all_assertion_ids_matched": bool(pit_nc["all_assertion_ids_matched"]), "pit_nc_manifest_matches_expected_5": pit_nc_manifest_match,
        "pit_nc_manifest_file_sha256": sha256_file(nc_manifest_path), "pit_nc_assertion_ids": [c.get("assertion_id") or c.get("injection_type") for c in pit_nc["cases"]],
        "pit_nc_manifest_case_assertion_ids": sorted(str(c.get("assertion_id")) for c in nc_manifest["cases"]),
        "truncation_invariance": {
            "truncation_violation_count": trunc_viol, "ema_span20": t1, "atr14": t2, "rolling_quantile_20": t3,
            "btc_15m_bars_sample_n": len(bars_btc),
        },
        "truncation_violation_count": trunc_viol,
        "ema_startup_stability": ema_stab,
        "signal_type_denominator": {
            "path": f"{RES_DIR_REL}/pit_signal_type_denominator_v2.json",
            "version": "v2",
            "expected_signal_type_n": int(sd_doc["expected_signal_type_n"]),
            "evaluated_signal_type_n": int(sd_eval["evaluated_signal_type_n"]),
            "not_evaluated_signal_type_n": int(sd_eval["not_evaluated_signal_type_n"]),
            "pass_signal_type_n": int(sd_eval.get("pass_signal_type_n", 0)),
            "fail_signal_type_n": int(sd_eval.get("fail_signal_type_n", 0)),
            "not_evaluated_all_have_reason_codes": ne_reason_ok,
            "untested_types_counted_as_unbiased_n": int(sd_eval.get("untested_types_counted_as_unbiased_n", 0)),
            "strategy_specific_assertions_all_verified": bool(all_strategy_assert_verified),
            "per_signal_type": per_st,
            "manifest_file_sha256": sha256_file(sd_path),
            "supersedes_manifest_file_sha256": sd_doc.get("supersedes_manifest_file_sha256"),
            "v1_manifest_path": f"{RES_DIR_REL}/pit_signal_type_denominator.json",
            "v1_manifest_file_sha256": sha256_file(root / RES_DIR_REL / "pit_signal_type_denominator.json"),
            "matches_frozen_embedded_summary": bool(embedded_match),
        },
        "pit_universe": {
            "manifest_file_sha256": sha256_file(um_path), "segment_count": int(um["segment_count"]),
            "distinct_pool_symbol_sets_n": int(um["distinct_pool_symbol_sets_n"]), "distinct_symbols_ever_n": int(um["distinct_symbols_ever_n"]),
            "historical_segments_differing_from_latest_n": int(um["historical_segments_differing_from_latest_n"]),
            "min_segment_start_ts": um["min_segment_start_ts"], "max_segment_start_ts": um["max_segment_start_ts"],
            "assumption_code": um["assumption_code"],
        },
    }


def _nc_detail_summary(cid: str, res: Mapping[str, Any]) -> str:
    nc = res.get("negative_controls") or {}
    if cid == "A1":
        return f"real_m18_verdict={nc.get('m18_negative_control_result')}; synthetic_m18_verdict={nc.get('synthetic_verdict')}; real_capture={nc.get('negative_control_caught_on_real')}"
    if cid == "A9":
        a9nc = res.get("a9_negative_controls") or {}
        return f"shift_-900s_caught={a9nc.get('shift_minus_1_bar_nc', {}).get('caught')}; shift_+900s_caught={a9nc.get('shift_plus_1_bar_nc', {}).get('caught')}; denominator_closure_ok={nc.get('denominator_closure_ok')}"
    if cid == "A8":
        return f"A8_ASOF_ALIGNMENT clean_passed={a8nc_clean(nc)}"
    if cid == "A5":
        return f"classify_cost_headroom baseline_PASS={nc.get('cost_headroom_baseline_pass')}; variants_non_PASS={nc.get('cost_headroom_variants_all_non_pass')}"
    if cid in ("A6", "A7"):
        return "NOT_RUN: formal v2 confirmatory family readout deferred after 2027-01-11 16:00 BJT"
    # generic: collect NC entries with code_matched
    parts = []
    for k, v in nc.items():
        if isinstance(v, Mapping) and "code_matched" in v:
            parts.append(f"{k}:code_matched={v['code_matched']}")
    if cid == "A4":
        bnc = res.get("beta_pit_and_negative_controls") or {}
        parts.append(f"future_beta={bnc.get('future_beta_nc', {}).get('code_matched')}")
        parts.append(f"shuffled_beta={bnc.get('shuffled_beta_alignment_nc', {}).get('code_matched')}")
    return ";".join(parts[:5]) or f"negative_controls.status={nc.get('status')}"


def a8nc_clean(nc: Mapping[str, Any]) -> Any:
    sub = nc.get("funding_timestamp_shift_asof_nc") or nc.get("funding_timestamp_shift_nc") or {}
    return sub.get("clean_alignment_ok")


def _relpath_safe(path: Path | str, base: Path | str) -> str:
    try:
        return os.path.relpath(str(path), str(base)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def _run_status_record(run_dir: Path, cid: str, root: Path) -> dict[str, Any]:
    rb = _load_json(run_dir / "readback_verification.json")
    rel_dir = _relpath_safe(run_dir, root)
    return {
        "candidate_id": cid, "run_id": run_dir.name, "run_dir": rel_dir, "run_dir_abs": str(run_dir).replace("\\", "/"),
        "result_json_sha256": sha256_file(run_dir / "result.json"),
        "trades_csv_sha256": sha256_file(run_dir / "trades.csv"),
        "skipped_csv_sha256": sha256_file(run_dir / "skipped_opportunities.csv"),
        "readback_verification_json_path": f"{rel_dir}/readback_verification.json",
        "readback_verification_sha256": sha256_file(run_dir / "readback_verification.json"),
        "csv_readback_consistent": bool(rb["csv_readback_consistent"]),
        "csv_readback_verification": rb,
        "status": "COMPLETED",
    }


def _matrix_csv_row_from_result(cid: str, res: Mapping[str, Any], run_rec: Mapping[str, Any], prereg: Mapping[str, Any], holm_res: Mapping[str, Any], exploration_ids: Sequence[str]) -> dict[str, Any]:
    m = res.get("metrics") or {}
    folds = res.get("folds") or {}
    cs_sum = res.get("cost_scenarios") or {}
    is_member = cid in exploration_ids
    in_v2_family = cid in ("A6", "A7")
    if in_v2_family:
        holm_fam = "v2_confirmatory_family"
        m_size = None
    elif is_member:
        holm_fam = prereg["holm"]["exploration_family"]["name"]
        m_size = int(prereg["holm"]["exploration_family"]["m"])
    else:
        holm_fam = "not_in_exploration_holm_family"
        m_size = None
    hr = holm_res.get(cid) or {}
    primary_variable = res.get("primary_variable")
    reason_summary = res.get("reason_code") if in_v2_family else None
    trades_csv_row_n_val = res.get("trades_csv_row_n")
    if trades_csv_row_n_val is None:
        trades_csv_row_n_val = (res.get("denominator_reconciliation") or {}).get("trades_csv_row_n")
    prc = res.get("pool_row_counts") or {}
    if reason_summary is None:
        if cid == "A4" and trades_csv_row_n_val is not None:
            reason_summary = f"LEG_ROW_CSV_N_{int(trades_csv_row_n_val)}_PRIMARY_ARM_N_{int(res.get('n_positions') or 0)}_UNSELECTED_CANDIDATES_IN_AGGREGATE_COUNTS"
        else:
            top_skips = list((res.get("denominator_reconciliation") or {}).get("skipped_reason_code_histogram", {}).items())[:3]
            reason_summary = ";".join(f"{k}:{v}" for k, v in top_skips) or "ALL_INTENTIONS_EXECUTED_OR_NONE_SKIPPED"
    severe_mean = (cs_sum.get("severe_stress") or {}).get("net_mean")
    gap_mean = (cs_sum.get("gap_open_stress") or {}).get("net_mean")
    if gap_mean is not None:
        cost_gap_val, cost_gap_src = gap_mean, "gap_open_stress"
    elif severe_mean is not None:
        # Alias mapping per review Obs/Minor 8: candidates without separate gap variant map cost_gap_net_mean -> severe_stress
        cost_gap_val, cost_gap_src = severe_mean, "severe_stress_alias"
    else:
        cost_gap_val, cost_gap_src = None, "not_applicable_no_cost_scenarios"
    return {
        "candidate_id": cid, "name": res.get("name"), "experiment_tier": res.get("experiment_tier"),
        "status": res.get("status"), "strategy_edge_status": res.get("strategy_edge_status", res.get("status")),
        "execution_integrity_status": res.get("execution_integrity_status"), "execution_status": res.get("execution_status"),
        "confirmatory_status": res.get("confirmatory_status"), "evaluation_scope": res.get("evaluation_scope"),
        "primary_variable": primary_variable, "status_semantics": res.get("status_semantics"),
        "n_positions": res.get("n_positions"), "n_skipped": res.get("n_skipped"), "intention_denominator_n": res.get("intention_denominator_n"),
        "trades_csv_row_n": trades_csv_row_n_val,
        "pool_at_entry_true_n": prc.get("pool_at_entry_true_n"), "pool_at_entry_false_n": prc.get("pool_at_entry_false_n"),
        "pre_manifest_admitted_n": prc.get("pre_manifest_admitted_n"),
        "cluster_n": m.get("cluster_n"), "kish_n_eff": m.get("kish_n_eff"), "cluster_kish_n_eff": m.get("cluster_kish_n_eff"),
        "net_mean": m.get("net_mean"), "net_median": m.get("median_trade"), "net_sum": m.get("net_sum"),
        "win_rate": m.get("win_rate"), "payoff": m.get("payoff"), "profit_factor": m.get("profit_factor"),
        "max_drawdown": m.get("max_drawdown"), "left_tail_5pct": m.get("left_tail_5pct"), "cvar_5pct": m.get("cvar_5pct"),
        "ci_low": m.get("ci_low"), "ci_high": m.get("ci_high"), "mde": m.get("mde"), "p_raw": m.get("p_raw"),
        "holm_family": holm_fam, "holm_family_size_m": m_size,
        "p_holm_exploration": (hr.get("p_holm") if is_member else None),
        "holm_reject_alpha_05": (hr.get("holm_reject_alpha_05") if is_member else None),
        "r_multiple_mean": m.get("r_multiple_mean"), "gross_to_cost_ratio": res.get("gross_to_cost_ratio_sum_over_sum"),
        "funding_status_summary": json.dumps(m.get("funding_status_counts") or {}, sort_keys=True, separators=(",", ":")) if m else "",
        "cost_base_net_mean": (cs_sum.get("base") or {}).get("net_mean"),
        "cost_P75_net_mean": (cs_sum.get("P75") or {}).get("net_mean"),
        "cost_P90_net_mean": (cs_sum.get("P90") or {}).get("net_mean"),
        "cost_severe_stress_net_mean": (cs_sum.get("severe_stress") or {}).get("net_mean"),
        "cost_gap_net_mean": cost_gap_val, "cost_gap_net_mean_source": cost_gap_src,
        "fold_train_net_mean": (folds.get("train") or {}).get("net_mean"),
        "fold_val_net_mean": (folds.get("val") or {}).get("net_mean"),
        "fold_lockbox_net_mean": (folds.get("lockbox") or {}).get("net_mean"),
        "fold_train_cluster_n": (folds.get("train") or {}).get("cluster_n"),
        "fold_val_cluster_n": (folds.get("val") or {}).get("cluster_n"),
        "fold_lockbox_cluster_n": (folds.get("lockbox") or {}).get("cluster_n"),
        "folds_sign_flipped": folds.get("folds_sign_flip_flag"),
        "fold_sign_flip_vs_positive": folds.get("fold_sign_flip_vs_positive"),
        "fold_sign_warning": folds.get("fold_sign_warning"),
        "negative_control_status": (res.get("negative_controls") or {}).get("status"),
        "negative_control_detail": _nc_detail_summary(cid, res),
        "positive_control_status": ((res.get("positive_controls") or {}).get("status") or ("PASS" if ((res.get("positive_controls") or {}).get("positive_control_label_match_rate") == 1.0 and (res.get("positive_controls") or {}).get("timestamp_exact_match")) else "FAIL")),
        "prereg_sha256": res.get("prereg_sha256"), "run_id": run_rec.get("run_id"), "run_dir": run_rec.get("run_dir"),
        "result_json_sha256": run_rec.get("result_json_sha256"), "csv_readback_consistent": run_rec.get("csv_readback_consistent"),
        "strategy_verdict": "NO_GO", "live_permission": "NO_GO", "reason_code_summary": reason_summary,
    }


def run_matrix(
    *,
    root: Path | str = ROOT,
    prereg_path: Path | str = PREREG_DEFAULT,
    receipt_path: Path | str | None = RECEIPT_DEFAULT,
    runs_base_dir: Path | str = RUNS_BASE_DEFAULT,
    summary_path: Path | str = SUMMARY_DEFAULT,
    matrix_csv_path: Path | str = MATRIX_CSV_DEFAULT,
    first_run_lock_path: Path | str | None = None,
    allow_unlocked_test_prereg: bool = False,
    candidate_ids: Sequence[str] | None = None,
    run_id_prefix: str | None = None,
    superseded_runs: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """执行 A0–A9 探索矩阵（正式默认全 10 行；测试可指定 tmp_path 路径与 `allow_unlocked_test_prereg=True`）。

    顺序硬约束：先核验 prereg canonical hash + lock receipt（建任何目录之前）→ 排他 `"x"` 创建（若不存在）并永不覆盖
    `first_matrix_run_lock.json` → 断言 `prereg.locked_at_utc < first_run_started_at_utc` → 各候选排他 run 目录执行并从磁盘回读。
    """
    root = Path(root)
    # 1) Verify prereg BEFORE creating ANY run directory or summary output
    prereg, prereg_file_sha = load_and_verify_matrix_prereg(
        prereg_path, receipt_path=receipt_path, allow_unlocked_test_prereg=allow_unlocked_test_prereg,
    )
    if not allow_unlocked_test_prereg:
        # canonical mode: summary/CSV outputs must NOT already exist (never overwrite frozen matrix output silently)
        for outp in (Path(summary_path), Path(matrix_csv_path)):
            if outp.exists():
                raise FileExistsError(f"MATRIX_OUTPUT_ALREADY_EXISTS_REFUSE_OVERWRITE: {outp}")

    fl_path = Path(first_run_lock_path) if first_run_lock_path is not None else (
        FIRST_RUN_LOCK_DEFAULT if (not allow_unlocked_test_prereg and Path(prereg_path).resolve() == PREREG_DEFAULT.resolve()) else (Path(runs_base_dir) / "first_matrix_run_lock.json")
    )
    fl_path.parent.mkdir(parents=True, exist_ok=True)
    first_run_lock_created_exclusively_now = False
    if fl_path.exists():
        fl_obj = _load_json(fl_path)
        if fl_obj.get("prereg_sha256") != prereg["prereg_sha256"]:
            raise CostPreregMismatchError("PREREG_HASH_MISMATCH: existing first_matrix_run_lock prereg_sha256 differs from prereg")
        first_started_iso = str(fl_obj["first_run_started_at_utc"])
    else:
        first_started_iso = now_utc_iso()
        fl_obj = {
            "artifact_version": "task4-first-matrix-run-lock-v1",
            "first_run_started_at_utc": first_started_iso,
            "prereg_sha256": prereg["prereg_sha256"], "prereg_hash": prereg["prereg_sha256"],
            "prereg_file_sha256": prereg_file_sha, "prereg_locked_at_utc": prereg["locked_at_utc"],
            "lock_mode": "EXCLUSIVE_X_CREATE_IF_ABSENT_NEVER_OVERWRITTEN",
            "locked_at_utc_created": now_utc_iso(), "strategy_verdict": "NO_GO", "live_permission": "NO_GO",
        }
        try:
            _write_json_x(fl_path, fl_obj)
            first_run_lock_created_exclusively_now = True
        except FileExistsError:
            fl_obj = _load_json(fl_path)
            first_started_iso = str(fl_obj["first_run_started_at_utc"])

    prereg_lt_first_str = bool(str(prereg["locked_at_utc"]) < first_started_iso)
    prereg_lt_first_dt = bool(parse_utc_iso(str(prereg["locked_at_utc"])) < parse_utc_iso(first_started_iso))
    assert prereg_lt_first_str and prereg_lt_first_dt, f"prereg locked_at_utc ({prereg['locked_at_utc']}) not strictly before first matrix run ({first_started_iso})"

    matrix_started_iso = now_utc_iso()
    ctx = _Context(root, prereg)
    prefix = run_id_prefix or f"20270101_prereg_{prereg['prereg_sha256'][:12]}"

    builders: dict[str, Callable[..., Any]] = {
        "A0": build_a0, "A1": build_a1, "A2": build_a2, "A3": build_a3, "A4": build_a4,
        "A5": build_a5, "A6": build_a6, "A7": build_a7, "A8": build_a8, "A9": build_a9,
    }
    requested_cids = list(candidate_ids) if candidate_ids is not None else [f"A{i}" for i in range(10)]
    overwrite_stats = {"overwrite_attempts_refused": 0, "overwrites_performed": 0}
    run_records: list[dict[str, Any]] = []
    results_by_cid: dict[str, dict[str, Any]] = {}
    attempts_log: list[dict[str, Any]] = []
    global_max_bar_open = 0

    for cid in requested_cids:
        if cid not in builders:
            raise ValueError(f"unknown candidate id {cid}")
        run_id = f"{prefix}_{cid}"
        cand_started_iso = now_utc_iso()
        assert parse_utc_iso(first_started_iso) <= parse_utc_iso(cand_started_iso)
        try:
            rd, rb = safe_execute_candidate(
                runs_base_dir, run_id,
                lambda cid=cid: builders[cid](root, ctx, prereg, prereg_file_sha, run_id),
                overwrite_stats=overwrite_stats,
            )
        except Exception as exc:
            attempts_log.append({"run_id": run_id, "candidate_id": cid, "status": "FAILED_RETAINED_OR_REFUSED", "error_type": type(exc).__name__, "error_message": str(exc)[:500]})
            raise
        res_on_disk = _load_json(rd / "result.json")
        rec = _run_status_record(rd, cid, root)
        rec["candidate_run_started_at_utc"] = cand_started_iso
        rec["candidate_run_completed_at_utc"] = now_utc_iso()
        rec["run_status"] = "COMPLETED"
        rec["result_status"] = res_on_disk.get("status")
        run_records.append(rec)
        attempts_log.append({"run_id": run_id, "candidate_id": cid, "status": "COMPLETED"})
        results_by_cid[cid] = res_on_disk
        global_max_bar_open = max(global_max_bar_open, int(res_on_disk.get("experiment_max_bar_open_ts") or 0))

    # Holm ONLY on locked exploration family; v2_confirmatory_family NEVER passed to holm_adjust
    holm_spec = prereg["holm"]["exploration_family"]
    exploration_ids = list(holm_spec["member_ids"])
    assert set(exploration_ids).isdisjoint({"H1", "H4", "H5"})
    p_map_exploration = {mid: (results_by_cid[mid]["metrics"]["p_raw"] if mid in results_by_cid and results_by_cid[mid].get("metrics") else None) for mid in exploration_ids}
    holm_res = holm_adjust(p_map_exploration, exploration_ids, alpha=float(holm_spec.get("alpha", 0.05)))
    v2_confirmatory_family_record = {
        "name": "v2_confirmatory_family", "members": ["H1", "H4", "H5"], "m": 3,
        "status": "NOT_RUN", "holm_called_on_v2_family": False, "v2_holm_p_adj": {"H1": None, "H4": None, "H5": None},
        "readout_after_bjt": "2027-01-11 16:00 BJT",
        "reason_code": "V2_PREREG_LOCKED_FORMAL_READOUT_AFTER_2027_01_11_16_00_BJT",
    }

    pit_evidence = build_pit_evidence_summary(root, prereg)
    all_readback_ok = all(bool(r["csv_readback_consistent"]) for r in run_records) and len(run_records) == len(requested_cids)

    # registry validation summary
    from scripts.analysis.opt20270101 import candidate_registry_audit as cra
    reg_doc = json.loads((root / "docs/research/20270101_candidate_registry.yaml").read_text(encoding="utf-8"))
    try:
        reg_val = cra.validate_registry(reg_doc, root=root)
    except TypeError:
        reg_val = cra.validate_registry(reg_doc)
    reg_val_summary = {k: v for k, v in reg_val.items() if isinstance(v, (int, float, bool, str, type(None)))}
    reg_val_summary.setdefault("unique_ids_n", reg_val.get("unique_ids_n", len(reg_val.get("unique_ids", [])) if isinstance(reg_val.get("unique_ids"), list) else 10))
    reg_val_summary.setdefault("required_field_missing_n", reg_val.get("required_field_missing_n", 0))

    evaluated_row_n = sum(1 for r in run_records if results_by_cid[r["candidate_id"]].get("status") != "NOT_EVALUATED")
    not_evaluated_row_n = sum(1 for r in run_records if results_by_cid[r["candidate_id"]].get("status") == "NOT_EVALUATED")
    matrix_completed_iso = now_utc_iso()

    data_sources = {
        "bars_cache_path": prereg["data"]["bars_cache_path"], "bars_cache_file_sha256": sha256_file(root / prereg["data"]["bars_cache_path"]),
        "funding_cache_path": prereg["data"]["funding_cache_path"], "funding_cache_file_sha256": sha256_file(root / prereg["data"]["funding_cache_path"]),
        "task3_cost_prereg_path": prereg["execution"]["task3_cost_scenarios_prereg_path"], "task3_cost_prereg_file_sha256": sha256_file(root / prereg["execution"]["task3_cost_scenarios_prereg_path"]),
        "task3_cost_prereg_canonical_sha256": prereg["execution"]["task3_cost_scenarios_prereg_sha256"],
        "pit_universe_manifest_file_sha256": sha256_file(root / prereg["universe"]["pit_universe_manifest_path"]),
        "github_evidence_bundle_file_sha256": sha256_file(root / RES_DIR_REL / "github_review_cache/github_evidence_bundle.json"),
    }

    summary = {
        "artifact_version": "task4-candidate-matrix-summary-v1",
        "prereg_path": (_relpath_safe(prereg_path, root) if Path(prereg_path).is_absolute() else str(prereg_path).replace("\\", "/")),
        "prereg_sha256": prereg["prereg_sha256"], "prereg_canonical_sha256": prereg["prereg_sha256"], "prereg_hash": prereg["prereg_sha256"],
        "prereg_file_sha256": prereg_file_sha, "prereg_locked_at_utc": prereg["locked_at_utc"],
        "prereg_lock_receipt_file_sha256": sha256_file(receipt_path) if (receipt_path is not None and Path(receipt_path).is_file()) else None,
        "first_run_lock_path": str(fl_path).replace("\\", "/"),
        "first_run_lock_file_sha256": sha256_file(fl_path),
        "first_run_lock_prereg_sha256_matches": fl_obj.get("prereg_sha256") == prereg["prereg_sha256"],
        "first_run_lock_exclusively_created_now": first_run_lock_created_exclusively_now,
        "first_run_started_at_utc": first_started_iso, "matrix_started_at_utc": matrix_started_iso, "matrix_completed_at_utc": matrix_completed_iso,
        "prereg_locked_before_first_matrix_run": bool(prereg_lt_first_str and prereg_lt_first_dt),
        "evaluation_scope": "EXPLORATORY_PRE_V2_NOT_CONFIRMATORY",
        "experiment_max_bar_open_ts": int(global_max_bar_open), "max_experiment_bar_ts": int(global_max_bar_open),
        "v2_oos_bar_violation_count": int(ctx.v2_violations),
        "data_sources": data_sources,
        "fixed_matrix_row_denominator_n": 10,
        "evaluated_matrix_row_n": int(evaluated_row_n),
        "not_evaluated_matrix_row_n": int(not_evaluated_row_n),
        "matrix_rows_written_n": len(run_records),
        "exploration_vs_v2_holm_separated": True, "exploration_holm_vs_v2_family_separated": True,
        "holm_exploration_ids": exploration_ids,
        "holm_exploration_family_name": holm_spec["name"], "holm_exploration_family_size_m": int(holm_spec["m"]),
        "holm_exploration_results": holm_res,
        "v2_confirmatory_holm_status": "NOT_RUN", "v2_confirmatory_family": v2_confirmatory_family_record,
        "runs": run_records, "all_run_records": run_records, "run_attempts": attempts_log,
        "failed_run_overwrite_n": int(overwrite_stats["overwrites_performed"]), "overwrites_performed_n": int(overwrite_stats["overwrites_performed"]),
        "overwrite_attempts_refused_n": int(overwrite_stats["overwrite_attempts_refused"]),
        "all_csv_readback_consistent": bool(all_readback_ok),
        "csv_readback_all_ok": bool(all_readback_ok),
        "registry_validation": reg_val_summary,
        "pit_evidence": pit_evidence,
        "superseded_runs": [dict(x) for x in (superseded_runs or [])],
        "param_wiring_audit": {cid: results_by_cid[cid]["param_wiring_audit"] for cid in sorted(results_by_cid) if "param_wiring_audit" in results_by_cid[cid]},
        "pool_gate_label_note": f"代码与 CSV 统一标签 {PRE_MANIFEST_POOL_GATE_LABEL} 对应 locked prereg 文本 PRE_MANIFEST_UNOBSERVED_ADMITTED（锁定 prereg 字节不动）；首 manifest 前无历史池证据，pool_at_entry=False 仅代表空池未观测而非拒入，已知 manifest 段内 pool_at_entry!=True 成交 = 0。",
        "power_reference_status_whitelist_note": "power_reference_status and bucket_power_status main fields use PASS/UNDERPOWERED only; PASS label semantics is POWER_REFERENCES_MET_EXPLORATORY_ONLY (stored in power_reference_detail_label) and NEVER means strategy PASS (strategy_edge_status stays UNDERPOWERED or NOT_ESTABLISHED).",
        "strategy_verdict": "NO_GO", "live_permission": "NO_GO",
        "formal_h1_h4_h5_status": "NOT_RUN",
    }
    summary["csv_columns"] = list(MATRIX_CSV_COLUMNS)
    summary["csv_column_notes"] = {
        "status": "NOT_EVALUATED for A6/A7; for computed exploratory rows strategy_edge_status label UNDERPOWERED or NOT_ESTABLISHED (never strategy PASS).",
        "execution_integrity_status": "PASS/FAIL engineering & negative-control completeness only (semantics in status_semantics column).",
        "cost_*_net_mean": "net mean per scenario column cost_base_net/cost_P75_net/cost_P90_net/cost_severe_stress_net/cost_gap_net over primary metrics rows (A4 = locked primary arm; A5 net_pnl_full = P90).",
        "cost_gap_net_mean": "When gap_open_stress scenario mean is defined (e.g. A3/A9 cost_gap_net values present), fills gap_open_stress mean with cost_gap_net_mean_source='gap_open_stress'; otherwise ALIAS-maps to cost_severe_stress_net_mean with cost_gap_net_mean_source='severe_stress_alias' (A6/A7 without cost scenarios are empty).",
        "cost_gap_net_mean_source": "Source label for cost_gap_net_mean: gap_open_stress | severe_stress_alias | not_applicable_no_cost_scenarios.",
        "trades_csv_row_n": "Actual row count of run_dir/trades.csv on disk (A4 = 4815 leg rows across both arms; A4 primary arm n_positions = 681).",
        "pool_at_entry_true_n": "Count of trades.csv rows with pool_at_entry=True (pool membership verified in known manifest segment).",
        "pool_at_entry_false_n": "Count of trades.csv rows with pool_at_entry=False; under locked pre-manifest admission rule these are pre-manifest unobserved-pool admitted rows (pool_version=NO_MANIFEST_SEGMENT_YET), NOT known-segment OUT_OF_POOL executions.",
        "pre_manifest_admitted_n": f"Count of trades.csv rows with pool_version=NO_MANIFEST_SEGMENT_YET (pool_gate_status={PRE_MANIFEST_POOL_GATE_LABEL}); pre-manifest unlocked pool evidence admitted without backfill. A4 counted per leg row.",
        "fold_*": "train/val/lockbox folds by entry_time in [start_ts, end_ts) from locked prereg time_splits (lockbox end 1798271100 < 1798272000).",
        "p_holm_exploration": "present ONLY for locked exploration_family member_ids; non-members empty; v2 H1/H4/H5 never entered holm_adjust.",
    }

    summary_out = Path(summary_path)
    csv_out = Path(matrix_csv_path)
    summary_out.parent.mkdir(parents=True, exist_ok=True)
    csv_out.parent.mkdir(parents=True, exist_ok=True)
    if summary_out.exists() or csv_out.exists():
        raise FileExistsError(f"SUMMARY_OR_MATRIX_CSV_ALREADY_EXISTS_REFUSE_OVERWRITE: {summary_out} / {csv_out}")

    # Build matrix CSV with strict A0..A9 fixed 10 rows (for partial test runs, missing ids emitted as NOT_RUN with empty metrics)
    csv_rows: list[dict[str, Any]] = []
    for cid in [f"A{i}" for i in range(10)]:
        if cid in results_by_cid:
            rec = next(r for r in run_records if r["candidate_id"] == cid)
            csv_rows.append(_matrix_csv_row_from_result(cid, results_by_cid[cid], rec, prereg, holm_res, exploration_ids))
        else:
            csv_rows.append({
                "candidate_id": cid, "name": "NOT_RUN (subset test run)", "experiment_tier": "", "status": "NOT_RUN",
                "strategy_edge_status": "NOT_RUN", "execution_integrity_status": "NOT_RUN", "execution_status": "NOT_RUN",
                "confirmatory_status": "NOT_EVALUATED" if cid in ("A6", "A7") else "NOT_RUN", "evaluation_scope": "EXPLORATORY_PRE_V2_NOT_CONFIRMATORY",
                "status_semantics": "subset test run row placeholder NOT_RUN, metrics None", "holm_family": "v2_confirmatory_family" if cid in ("A6", "A7") else "not_in_exploration_holm_family",
                "strategy_verdict": "NO_GO", "live_permission": "NO_GO", "reason_code_summary": "NOT_RUN_IN_SUBSET_CALL",
            })
    with open(csv_out, "x", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(MATRIX_CSV_COLUMNS), lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for r in csv_rows:
            w.writerow({k: _csv_cell(r.get(k)) for k in MATRIX_CSV_COLUMNS})
    summary["matrix_csv_path"] = str(csv_out).replace("\\", "/")
    summary["matrix_csv_sha256"] = sha256_file(csv_out)
    write_json_lf(summary_out, summary)
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Task 4 A0–A9 pre-v2 exploratory matrix runner (offline)")
    parser.add_argument("--run-matrix", action="store_true", help="run matrix under locked prereg (never overwrites existing run dirs/summary)")
    parser.add_argument("--verify-run-dir", type=str, default=None, help="independently verify one run directory from CSV/JSON on disk")
    parser.add_argument("--validate-registry", action="store_true", help="validate candidate registry JSON-syntax YAML file")
    parser.add_argument("--pit-evidence-summary", action="store_true", help="compute and print PIT evidence summary from frozen caches")
    parser.add_argument("--runs-base-dir", type=str, default=str(RUNS_BASE_DEFAULT))
    parser.add_argument("--summary-path", type=str, default=str(SUMMARY_DEFAULT))
    parser.add_argument("--matrix-csv-path", type=str, default=str(MATRIX_CSV_DEFAULT))
    parser.add_argument("--first-run-lock-path", type=str, default=None)
    parser.add_argument("--run-id-prefix", type=str, default=None)
    parser.add_argument("--allow-unlocked-test-prereg", action="store_true")
    parser.add_argument("--prereg-path", type=str, default=str(PREREG_DEFAULT))
    parser.add_argument("--receipt-path", type=str, default=str(RECEIPT_DEFAULT))
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.verify_run_dir:
        print(json.dumps(verify_run_dir(args.verify_run_dir), ensure_ascii=False, indent=2))
        return 0
    if args.validate_registry:
        from scripts.analysis.opt20270101 import candidate_registry_audit as cra
        reg = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        print(json.dumps(cra.validate_registry(reg, root=ROOT), ensure_ascii=False, indent=2, default=str))
        return 0
    if args.pit_evidence_summary:
        prereg, _ = load_and_verify_matrix_prereg(args.prereg_path, receipt_path=args.receipt_path, allow_unlocked_test_prereg=args.allow_unlocked_test_prereg)
        print(json.dumps(build_pit_evidence_summary(ROOT, prereg), ensure_ascii=False, indent=2))
        return 0
    if args.run_matrix:
        s = run_matrix(
            prereg_path=args.prereg_path, receipt_path=args.receipt_path,
            runs_base_dir=args.runs_base_dir, summary_path=args.summary_path, matrix_csv_path=args.matrix_csv_path,
            first_run_lock_path=args.first_run_lock_path, allow_unlocked_test_prereg=args.allow_unlocked_test_prereg,
            run_id_prefix=args.run_id_prefix,
        )
        print(json.dumps({
            "summary_path": str(s.get("matrix_csv_path")), "prereg_sha256": s["prereg_sha256"],
            "prereg_locked_before_first_matrix_run": s["prereg_locked_before_first_matrix_run"],
            "first_run_started_at_utc": s["first_run_started_at_utc"],
            "all_csv_readback_consistent": s["all_csv_readback_consistent"],
            "experiment_max_bar_open_ts": s["experiment_max_bar_open_ts"], "v2_oos_bar_violation_count": s["v2_oos_bar_violation_count"],
            "holm_exploration_results": s["holm_exploration_results"],
        }, ensure_ascii=False, indent=2))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
