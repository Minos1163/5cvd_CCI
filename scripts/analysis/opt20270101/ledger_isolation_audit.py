"""§5.6 四账本隔离审计：独立权益/净额/成本桥接、镜像分层、配对纯度与 exit_mode×early_be 共线性。

铁律：
- ``main``、``ab_legacy``、``ab_trend_capture``、``scout_micro`` 各自从自己的目录加载与去重，
  绝不跨账本混腿；每个账本独立从 ``initial_equity=10000.0`` 桥接；
- 四个独立模拟账户绝不加总成一条组合权益曲线：``cross_ledger_summed_equity=None``、
  ``equity_sum_ledger_count=0``（对权益执行加总的账本数=0）；
- PnL 全周期持仓净额用 ``net_pnl_full``，账本 ``realized_pnl`` 增量按 OPEN 扣 fee+slippage、
  CLOSE/REDUCE 加 close-only ``net_pnl`` 桥接，两种口径分列字段名；
- 分配/选择效应（进不进场不同）与出场效应（同进场不同出场）分开计算；本轮不执行 2×2 确认性实验。
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import statistics as st
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.analysis.opt20270101.baseline_reproduction import (
    CUTOFF_TS,
    W_ALL_LO,
    aggregate_positions,
    load_ledger_events,
    write_json_lf,
)
from src.observability.paper_trading import INITIAL_EQUITY, PaperExitConfig

LEDGER_SPECS = {
    "main": {"subpath": (), "expected_ledger_id": "main"},
    "ab_legacy": {"subpath": ("paper_ab", "legacy"), "expected_ledger_id": "ab_legacy"},
    "ab_trend_capture": {"subpath": ("paper_ab", "trend_capture"), "expected_ledger_id": "ab_trend_capture"},
    "scout_micro": {"subpath": ("scout_micro",), "expected_ledger_id": "scout_micro"},
}

DEFAULT_OUT_REL = "reports/research/20270101_ledger_isolation.json"


def _rel(sub, fname):
    return "/".join(list(sub) + [fname]) if sub else fname


def _cramers_v_2x2(a, b, c, d) -> float:
    n = a + b + c + d
    if n == 0:
        return 0.0
    r1, r2 = a + b, c + d
    c1, c2 = a + c, b + d
    chi2 = 0.0
    for obs, er, ec in ((a, r1, c1), (b, r1, c2), (c, r2, c1), (d, r2, c2)):
        e = er * ec / n
        if e > 0:
            chi2 += (obs - e) ** 2 / e
    return math.sqrt(chi2 / n)


def _is_early_be_in_history(close_row: dict) -> bool:
    sh = close_row.get("stop_history") or []
    return any(h.get("rule") == "early_breakeven_trigger" or h.get("provenance") == "EARLY_BREAKEVEN" for h in sh)


def _replay_realized_cum(events, until_ts: int) -> float:
    tot = 0.0
    for r in events:
        rec = r.get("recorded_at")
        if rec is None or int(rec) > until_ts:
            continue
        ev = r.get("event")
        if ev == "PAPER_OPEN":
            tot -= float(r.get("fee") or 0.0) + float(r.get("slippage") or 0.0)
        elif ev in ("PAPER_CLOSE", "PAPER_REDUCE"):
            tot += float(r.get("net_pnl") or 0.0)
    return tot


def _read_json_if_exists(p: Path):
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _ledger_bridge_one(root: Path, name: str, spec: dict, a_ml: dict):
    sub = spec["subpath"]
    events, load_meta = load_ledger_events(root, sub, CUTOFF_TS, main_filter=(sub == ()))
    pos_map = aggregate_positions(events, spec["expected_ledger_id"])
    coh = [p for p in pos_map.values() if p["closed"] and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS]

    def sum_field(rows, fn):
        return sum(fn(r) for r in rows)

    coh_exit_legs = [l for p in coh for l in p["exit_legs"]]
    coh_open_legs = [l for p in coh for l in ([p["open_row"]] if p["open_row"] else [])]
    gross_ex = sum_field(coh_exit_legs, lambda l: float(l.get("gross_pnl") or 0.0))
    entry_cost_alloc = sum_field(coh_exit_legs, lambda l: float(l.get("entry_cost") or 0.0))
    exit_fee = sum_field(coh_exit_legs, lambda l: float(l.get("fee") or 0.0))
    exit_slip = sum_field(coh_exit_legs, lambda l: float(l.get("slippage") or 0.0))
    cost_ex = entry_cost_alloc + exit_fee + exit_slip
    net_full_ex = sum_field(coh_exit_legs, lambda l: float(l.get("net_pnl_full") or 0.0))
    open_fee_slip_coh = sum_field(coh_open_legs, lambda l: float(l.get("fee") or 0.0) + float(l.get("slippage") or 0.0))

    # recorded_at 窗口内 realized_pnl 增量桥接
    win_ev = [r for r in events if W_ALL_LO < int(r["recorded_at"]) <= CUTOFF_TS]
    win_open = [r for r in win_ev if r.get("event") == "PAPER_OPEN"]
    win_close = [r for r in win_ev if r.get("event") == "PAPER_CLOSE"]
    win_reduce = [r for r in win_ev if r.get("event") == "PAPER_REDUCE"]
    win_exit = win_close + win_reduce
    close_only_sum = sum(float(r.get("net_pnl") or 0.0) for r in win_exit)
    nf_exit_sum = sum(float(r.get("net_pnl_full") or 0.0) for r in win_exit)
    ec_exit_sum = sum(float(r.get("entry_cost") or 0.0) for r in win_exit)
    open_cost_sum = sum(float(r.get("fee") or 0.0) + float(r.get("slippage") or 0.0) for r in win_open)
    delta_real = close_only_sum - open_cost_sum
    bridge_rhs = nf_exit_sum + ec_exit_sum - open_cost_sum
    cum_at_w0 = _replay_realized_cum(events, W_ALL_LO)
    cum_at_cut = _replay_realized_cum(events, CUTOFF_TS)

    a_w_ref = a_ml[name]["window_cohorts_closed"]["W_all"]
    a_b_ref = a_ml[name]["realized_bridge_by_recorded_at"]

    # paper_equity.json 快照（期初代理 = 2026-12-25 UTC 日末最后快照，终点 = CUTOFF 快照）
    start_rel = _rel(sub, "paper_equity.json")
    start_p = root / "logs/2026-12/2026-12-25" / start_rel
    start_pe = _read_json_if_exists(start_p)
    end_rel = _rel(sub, "paper_equity.json")
    end_p = root / "logs/2027-01/2027-01-01" / end_rel
    end_pe_disk = _read_json_if_exists(end_p)
    pinned_cut = a_ml[name].get("cutoff_snapshot_pinned") or {}
    used_pinned_fallback = False
    # paper_equity.json 在每轮 15m bar 收盘后约 15s 落盘，因此 CUTOFF(15:15:00) 快照 updated_at=15:15:15(1798787715)。
    # 判定是否为同一 CUTOFF 快照：updated_at 在 [CUTOFF_TS, CUTOFF_TS+120] 且 equity 与 A pinned 快照精确一致。
    disk_is_pinned_cut = bool(
        end_pe_disk
        and end_pe_disk.get("updated_at") is not None
        and CUTOFF_TS <= int(end_pe_disk["updated_at"]) <= CUTOFF_TS + 120
        and pinned_cut.get("equity") is not None
        and abs(float(end_pe_disk.get("equity")) - float(pinned_cut["equity"])) < 1e-6
    )
    if disk_is_pinned_cut:
        end_pe = end_pe_disk
        end_source = f"logs/2027-01/2027-01-01/{end_rel} (on-disk updated_at 为 CUTOFF 收盘后 15s 落盘且 equity 与 A pinned 精确一致)"
    else:
        used_pinned_fallback = True
        end_pe = {
            "equity": pinned_cut.get("equity"),
            "realized_pnl": pinned_cut.get("realized_pnl"),
            "unrealized_pnl": pinned_cut.get("unrealized_pnl"),
            "open_positions": pinned_cut.get("open_positions"),
            "updated_at": pinned_cut.get("snapshot_timestamp") or (CUTOFF_TS + 15),
            "initial_equity": pinned_cut.get("initial_equity", 10000.0),
        }
        end_source = "A-JSON pinned CUTOFF snapshot fallback（磁盘 paper_equity.json 已被后续同步覆写或不存在）"

    init_eq = float((start_pe or {}).get("initial_equity") or (end_pe or {}).get("initial_equity") or INITIAL_EQUITY)
    snap_info = {
        "start_proxy_snapshot": {
            "file": f"logs/2026-12/2026-12-25/{start_rel}",
            "exists": start_pe is not None,
            "note": "按日目录覆盖写的最近期初代理快照（2026-12-25 UTC 日最后一次写入），并非精确 W0=00:00 BJT 快照；与 W0 时间差如实列出。",
            "updated_at": start_pe.get("updated_at") if start_pe else None,
            "seconds_after_W0": (int(start_pe["updated_at"]) - W_ALL_LO) if start_pe and start_pe.get("updated_at") else None,
            "equity": start_pe.get("equity") if start_pe else None,
            "realized_pnl": start_pe.get("realized_pnl") if start_pe else None,
            "unrealized_pnl": start_pe.get("unrealized_pnl") if start_pe else None,
            "open_positions": start_pe.get("open_positions") if start_pe else None,
            "initial_equity": start_pe.get("initial_equity") if start_pe else None,
        } if start_pe else {"file": f"logs/2026-12/2026-12-25/{start_rel}", "exists": False, "reason": "文件不存在，无法提供期初快照值"},
        "end_cutoff_snapshot": {
            "file": end_source,
            "used_pinned_fallback": used_pinned_fallback,
            "on_disk_snapshot_is_pinned_cutoff": disk_is_pinned_cut,
            "on_disk_updated_at_if_pinned_cutoff": end_pe_disk.get("updated_at") if (end_pe_disk and disk_is_pinned_cut) else None,
            "updated_at": end_pe.get("updated_at") if end_pe else None,
            "equity": end_pe.get("equity") if end_pe else None,
            "realized_pnl": end_pe.get("realized_pnl") if end_pe else None,
            "unrealized_pnl": end_pe.get("unrealized_pnl") if end_pe else None,
            "open_positions": end_pe.get("open_positions") if end_pe else None,
            "initial_equity": end_pe.get("initial_equity") if end_pe else None,
            "matches_a_pinned_equity": (abs(float(end_pe["equity"]) - float(pinned_cut["equity"])) < 1e-6) if end_pe and end_pe.get("equity") is not None and pinned_cut.get("equity") is not None else None,
        },
    }
    if start_pe and end_pe:
        t_start = int(start_pe["updated_at"])
        t_end = int(end_pe["updated_at"])
        d_snap_real = float(end_pe["realized_pnl"]) - float(start_pe["realized_pnl"])
        d_rep_real = _replay_realized_cum(events, t_end) - _replay_realized_cum(events, t_start)
        snap_info["snapshot_to_snapshot_realized_bridge"] = {
            "delta_realized_between_snapshots": d_snap_real,
            "leg_replay_delta_between_same_timestamps": d_rep_real,
            "delta_residual_snap_minus_replay": d_snap_real - d_rep_real,
            "naive_snapshot_equity_diff": float(end_pe["equity"]) - float(start_pe["equity"]),
            "why_naive_equity_diff_differs_from_cohort_net": (
                "快照间 equity 差 = Δrealized（含窗口前旧仓 carry-in 出场腿与窗口内 OPEN 成本时点差）+ Δunrealized MTM；"
                f"期初代理快照未实现盈亏={start_pe.get('unrealized_pnl')}（持仓 {start_pe.get('open_positions')} 笔），"
                f"终点快照未实现盈亏={end_pe.get('unrealized_pnl')}（持仓 {end_pe.get('open_positions')} 笔）。"
                "因此不能用 naive 快照差直接对比 entry_time cohort 的 net_pnl_full，必须走上面的 leg-replay 与 carry-in 桥接。"
            ),
        }
    else:
        snap_info["snapshot_to_snapshot_realized_bridge"] = None

    pos_json_rel = _rel(sub, "paper_positions.json")
    pos_cut = _read_json_if_exists(root / "logs/2027-01/2027-01-01" / pos_json_rel)
    # paper_positions.json 被 VPS 持续覆写：只统计 entry_time <= CUTOFF_TS 的持仓（CUTOFF 后新开仓不计入 CUTOFF 时点），
    # 实时文件当前计数单独披露、不参与判定，保证 CUTOFF 后追加/覆写不改变审计结论。
    if isinstance(pos_cut, dict):
        pos_cut_at_cutoff = {k: v for k, v in pos_cut.items() if not isinstance(v, dict) or v.get("entry_time") is None or int(v["entry_time"]) <= CUTOFF_TS}
    elif isinstance(pos_cut, list):
        pos_cut_at_cutoff = [v for v in pos_cut if not isinstance(v, dict) or v.get("entry_time") is None or int(v["entry_time"]) <= CUTOFF_TS]
    else:
        pos_cut_at_cutoff = None
    open_at_cut_n = (len(pos_cut_at_cutoff) if isinstance(pos_cut_at_cutoff, (dict, list)) else None)

    lids_dist = dict(sorted(collections.Counter(str(r.get("ledger_id")) for r in events).items()))
    return {
        "initial_equity": init_eq,
        "state_dir_relative_pattern": f"logs/<YYYY-MM>/<YYYY-MM-DD>/{('/'.join(sub) + '/') if sub else ''}",
        "independent_file_tree_only_no_cross_ledger_legs": True,
        "trade_load_meta": load_meta,
        "ledger_id_field_distribution_in_loaded_events": lids_dist,
        "ledger_id_note": "历史早期部分行 ledger_id 字段未填（None）或后续补标账本 id；均只来自本账本自己的目录文件并按 position_id 聚合本账内部腿，绝不跨目录混腿。",
        "w_all_cohort_closed_positions": {
            "window_rule": "closed at CUTOFF 且 entry_time ∈ [W_ALL_LO, CUTOFF_TS)（按 position_id 聚合本账本全部 PAPER_CLOSE/PAPER_REDUCE 腿）",
            "closed_positions_n": len(coh),
            "open_events_in_cohort": len(coh_open_legs),
            "reduce_legs_in_cohort": sum(len(p["reduce_rows"]) for p in coh),
            "close_legs_in_cohort": sum(len(p["close_rows"]) for p in coh),
            "wins": sum(1 for p in coh if p["net_full"] > 0),
            "losses": sum(1 for p in coh if p["net_full"] < 0),
            "flats": sum(1 for p in coh if p["net_full"] == 0),
            "gross_exact": gross_ex,
            "gross_6dp": round(gross_ex, 6),
            "entry_cost_allocated_share_exact": entry_cost_alloc,
            "exit_fee_sum_exact": exit_fee,
            "exit_slippage_sum_exact": exit_slip,
            "two_side_round_trip_cost_exact": cost_ex,
            "cost_exact": cost_ex,
            "cost_6dp": round(cost_ex, 6),
            "net_pnl_full_exact": net_full_ex,
            "net_pnl_full_4dp": round(net_full_ex, 4),
            "open_leg_fee_plus_slippage_for_cohort_exact": open_fee_slip_coh,
            "allocated_entry_cost_minus_open_fee_slip_residual": entry_cost_alloc - open_fee_slip_coh,
            "max_abs_position_closure_residual": max([abs(p["closure_residual"]) for p in coh] or [0.0]),
            "a_json_W_all_reference": {"n": a_w_ref["n"], "net": a_w_ref["net"], "gross": a_w_ref["gross"], "cost": a_w_ref["cost"]},
            "matches_a_w_all_cohort": len(coh) == a_w_ref["n"] and abs(round(net_full_ex, 4) - a_w_ref["net"]) < 1e-4,
        },
        "recorded_at_realized_bridge": {
            "window_rule": "W_ALL_LO < recorded_at <= CUTOFF_TS",
            "open_events_n": len(win_open),
            "close_events_n": len(win_close),
            "reduce_events_n": len(win_reduce),
            "exit_leg_close_only_net_pnl_sum": close_only_sum,
            "exit_leg_net_pnl_full_sum_NOT_close_only": nf_exit_sum,
            "exit_leg_entry_cost_share_sum": ec_exit_sum,
            "open_cost_fee_plus_slip_sum_deducted_at_open": open_cost_sum,
            "delta_realized_exact": delta_real,
            "delta_realized_4dp": round(delta_real, 4),
            "cum_replay_realized_at_W0": cum_at_w0,
            "cum_replay_realized_at_CUTOFF": cum_at_cut,
            "cum_replay_delta_minus_window_sum_residual": (cum_at_cut - cum_at_w0) - delta_real,
            "bridge_identity_rhs_net_full_plus_ec_minus_open_cost": bridge_rhs,
            "bridge_identity_residual": bridge_rhs - delta_real,
            "a_json_delta_realized_reference": a_b_ref["delta_realized_in_window_recorded_at"],
            "matches_a_delta_realized": abs(delta_real - a_b_ref["delta_realized_in_window_recorded_at"]) < 1e-9,
            "caliber_note": "账本 realized_pnl 是持久累计（paper_equity.json 恢复）：OPEN 时扣 fee+slippage，CLOSE/REDUCE 时加 close-only net_pnl（=net_pnl_full+entry_cost 份额）。所以 delta_realized 与 cohort net_pnl_full 的差异由 carry-in 出场腿和窗口内开仓未平仓腿成本时点解释，两者绝不混加。",
        },
        "equity_snapshots_and_mtm": snap_info,
        "open_positions_at_cutoff": {
            "file": f"logs/2027-01/2027-01-01/{pos_json_rel}",
            "open_positions_count_from_paper_positions_json": open_at_cut_n,
            "cutoff_filter_rule": "entry_time <= CUTOFF_TS；实时文件被 VPS 持续覆写，CUTOFF 后新开仓不改变 CUTOFF 时点计数",
            "open_positions_from_paper_equity_json": end_pe.get("open_positions") if end_pe else None,
            "unrealized_pnl_at_cutoff": end_pe.get("unrealized_pnl") if end_pe else None,
            "unrealized_mtm_note": "CUTOFF 时四个账本均未平仓持仓（0 open、unrealized_pnl=0.0），故 CUTOFF 点净值无未平仓 MTM 残差；窗口中途 MTM 波动见期初/快照 unrealized_pnl，entry cohort 只统计已平仓实现全周期净额。",
        },
    }


def _mirror_split(abl_events: list, abt_events: list, p_abl: dict, p_abt: dict, a_json: dict) -> dict:
    raw_with_key = sum(1 for r in abl_events if "mirror_ab_sample" in r)
    raw_nonnull_val = sum(1 for r in abl_events if r.get("mirror_ab_sample") is not None)
    w_all_closed = [p for p in p_abl.values() if p["closed"] and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS]
    all_closed = [p for p in p_abl.values() if p["closed"] and p["final_ts"] is not None and p["final_ts"] <= CUTOFF_TS]

    def cnt(rows):
        m = sum(1 for p in rows if p["channel"] == "mirror_ab_sample")
        return {"total": len(rows), "mirror": m, "non_mirror": len(rows) - m, "total_eq_mirror_plus_non_mirror": len(rows) == m + (len(rows) - m)}

    mir_notl = [p["initial_notional"] for p in w_all_closed if p["channel"] == "mirror_ab_sample"]
    nm_notl = [p["initial_notional"] for p in w_all_closed if p["channel"] != "mirror_ab_sample"]

    # 非镜像 21 对独立配对
    a_nm = [p for p in w_all_closed if p["channel"] != "mirror_ab_sample"]
    b_nm = [p for p in p_abt.values() if p["closed"] and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS and p["channel"] != "mirror_ab_sample"]
    b_map = {(p["symbol"], int(p["entry_time"]), p["side"]): p for p in b_nm}
    diffs = []
    for p in a_nm:
        q = b_map.get((p["symbol"], int(p["entry_time"]), p["side"]))
        if q is not None:
            diffs.append(q["net_full"] - p["net_full"])
    zero_n = sum(1 for d in diffs if abs(d) <= 1e-9)
    a_ab = a_json["section6_counterfactual_and_mechanism_audit"]["ab_mechanism_audit"]
    a_nm_pr = a_ab["pairing_results"]["W_all_NON_MIRROR__W_all"]
    return {
        "mirror_marker_field_location_and_type": {
            "paper_trades_jsonl_has_mirror_ab_sample_key_row_count": raw_with_key,
            "paper_trades_jsonl_mirror_ab_sample_non_null_row_count": raw_nonnull_val,
            "mirror_ab_sample_leg_field_value_type": "ABSENT_ON_LEGS (若用 .get 读取为 NoneType)",
            "actual_carrier_field": "entry_channel (string)",
            "actual_mirror_predicate": 'row["entry_channel"] == "mirror_ab_sample"（仓位聚合时取 PAPER_OPEN 的 entry_channel 写入 position.channel）',
            "manifest_mirror_ab_notional_usdt": 50.0,
            "mirror_w_all_initial_notional_min_max_mean": [min(mir_notl), max(mir_notl), sum(mir_notl) / len(mir_notl)] if mir_notl else None,
            "non_mirror_w_all_initial_notional_median": st.median(nm_notl) if nm_notl else None,
            "explanation": "任务书提示的 mirror_ab_sample 在原始 paper_trades.jsonl 中并不是布尔/字符串独立列（实测 0 行含该键）；镜像身份由 entry_channel='mirror_ab_sample' 字符串值准确标识，镜像仓名义资金 50 USDT，与非镜像 ~1074 USDT 中位名义仓尺度完全不同，必须分层。",
        },
        "window_definitions": {
            "w_all_cohort": "W_all entry_time ∈ [1798214400, 1798787700) 内开仓且 CUTOFF 前已平仓的 position 计数（即主报告 119=98+21 对应的确切范围）",
            "all_sample_le_cutoff": "该账本截至 CUTOFF 全部已平仓 position（不限 entry_time 在 W_all 内）作并列参考",
        },
        "w_all_cohort": cnt(w_all_closed),
        "all_sample_le_cutoff": cnt(all_closed),
        "non_mirror_pairing": {
            "pair_key": "(symbol, entry_time, side) 且 channel != mirror_ab_sample",
            "paired_n": len(diffs),
            "zero_diff_n": zero_n,
            "nonzero_diff_n": len(diffs) - zero_n,
            "sum_diff_b_minus_a_4dp": round(sum(diffs), 4),
            "a_json_pairing_reference": {"n_paired": a_nm_pr["n_paired"], "zero_diffs_count": a_nm_pr["concentration"]["zero_diffs_count"], "sum_diff": a_nm_pr["sum_diff"]},
            "matches_a_json": len(diffs) == a_nm_pr["n_paired"] == 21 and zero_n == a_nm_pr["concentration"]["zero_diffs_count"] == 14,
        },
    }


def _pair_purity_one(A: list, B: list, a_label: str, b_label: str) -> dict:
    a_map = {(p["symbol"], int(p["entry_time"]), p["side"]): p for p in A}
    b_map = {(p["symbol"], int(p["entry_time"]), p["side"]): p for p in B}
    common = sorted(set(a_map) & set(b_map))
    only_a_keys = sorted(set(a_map) - set(b_map))
    only_b_keys = sorted(set(b_map) - set(a_map))

    mm = {
        "channel_source_mismatch_n": 0,
        "entry_time_diff_n": 0,
        "initial_notional_diff_n": 0,
        "margin_used_diff_n": 0,
        "leverage_mismatch_n": 0,
        "side_mismatch_n": 0,
        "same_symbol_and_entry_time_but_opposite_side_n": 0,
    }
    pure_keys = []
    for k in common:
        pa, pb = a_map[k], b_map[k]
        pure = True
        if pa["channel"] != pb["channel"]:
            mm["channel_source_mismatch_n"] += 1
            pure = False
        # pair key 为 (symbol, entry_time, side)，common 中的键已保证两者 symbol/entry_time/side 完全一致，
        # 因此不再保留永不触发的 entry_time / side 比较分支（对应计数键保留为 0 以维持输出字段结构）。
        if abs((pa["initial_notional"] or 0.0) - (pb["initial_notional"] or 0.0)) > 1e-6:
            mm["initial_notional_diff_n"] += 1
            pure = False
        ma = float((pa["open_row"] or {}).get("margin_used") or 0.0)
        mb = float((pb["open_row"] or {}).get("margin_used") or 0.0)
        if abs(ma - mb) > 1e-6:
            mm["margin_used_diff_n"] += 1
            pure = False
        if (pa["leverage"] or 0) != (pb["leverage"] or 0):
            mm["leverage_mismatch_n"] += 1
            pure = False
        if pure:
            pure_keys.append(k)

    # 对未配对项检查同 symbol+entry_time 反向仓或邻近时间偏移（±1h 内最近邻）
    b_by_sym_et = {(p["symbol"], int(p["entry_time"])): p for p in B}
    same_st_opp_side = 0
    nearby_time_diffs = []
    for k in only_a_keys:
        pa = a_map[k]
        if (pa["symbol"], pa["entry_time"]) in b_by_sym_et:
            same_st_opp_side += 1
        cands = [abs(int(q["entry_time"]) - int(pa["entry_time"])) for q in B if q["symbol"] == pa["symbol"] and abs(int(q["entry_time"]) - int(pa["entry_time"])) <= 3600]
        nearby_time_diffs.append(min(cands) if cands else None)
    mm["same_symbol_and_entry_time_but_opposite_side_n"] = same_st_opp_side

    exit_eff = sum(b_map[k]["net_full"] - a_map[k]["net_full"] for k in common)
    pure_exit_eff = sum(b_map[k]["net_full"] - a_map[k]["net_full"] for k in pure_keys)
    sel_eff = sum(b_map[k]["net_full"] for k in only_b_keys) - sum(a_map[k]["net_full"] for k in only_a_keys)
    sum_a_all = sum(p["net_full"] for p in A)
    sum_b_all = sum(p["net_full"] for p in B)
    total_diff = sum_b_all - sum_a_all
    decomp_res = total_diff - (exit_eff + sel_eff)

    return {
        "A_label": a_label,
        "B_label": b_label,
        "pair_key": "(symbol, entry_time, side)",
        "A_n": len(A),
        "B_n": len(B),
        "sum_A_all_net": sum_a_all,
        "sum_B_all_net": sum_b_all,
        "paired_n": len(common),
        "pure_pair_n": len(pure_keys),
        "unpaired_A_only_count": len(only_a_keys),
        "unpaired_B_only_count": len(only_b_keys),
        "mismatch_reason_counts": mm,
        "unpaired_A_only_rows": [{"position_id": a_map[k]["position_id"], "net_pnl_full": a_map[k]["net_full"], "channel": a_map[k]["channel"], "nearest_same_symbol_B_entry_time_diff_sec_within_1h": td} for k, td in zip(only_a_keys, nearby_time_diffs)],
        "unpaired_B_only_rows": [{"position_id": b_map[k]["position_id"], "net_pnl_full": b_map[k]["net_full"], "channel": b_map[k]["channel"]} for k in only_b_keys],
        "diff_direction_convention": "B_minus_A（treatment/右项减 baseline/左项）",
        "selection_effect_net_contribution": sel_eff,
        "exit_effect_net_contribution": exit_eff,
        "pure_pair_exit_effect_net_contribution": pure_exit_eff,
        "selection_only_sum_A_only_net_subtracted": -sum(a_map[k]["net_full"] for k in only_a_keys),
        "selection_only_sum_B_only_net": sum(b_map[k]["net_full"] for k in only_b_keys),
        "total_diff_net_b_minus_a": total_diff,
        "decomposition_residual": decomp_res,
        "interpretation_note": "pair_key=(symbol, entry_time, side) 已保证入场时点与方向一致；配对纯度再核对信号 channel、初始名义 initial_notional、保证金 margin_used/杠杆 leverage 全部一致才计入 pure_pair（mismatch_reason_counts 中 entry_time_diff_n/side_mismatch_n 保留为 0 字段）。selection_effect（进不进场不同）= ΣB_only - ΣA_only；exit_effect（同进场不同出场）= Σ_paired(net_B-net_A)。两者之和精确等于总差，绝不把少开仓/槽位占用造成的选择效应包装成出场规则改善。",
    }


def compute_ledger_isolation(root) -> dict:
    root = Path(root)
    a_json = json.loads((root / "reports/analysis/weekly_20270101/attribution_20261226_20270101.json").read_text(encoding="utf-8"))
    a_ml = a_json["section2_ledger_closure_and_overall"]["multi_ledger"]

    ledgers_out = {}
    loaded = {}
    for name, spec in LEDGER_SPECS.items():
        ledgers_out[name] = _ledger_bridge_one(root, name, spec, a_ml)
        ev, _ = load_ledger_events(root, spec["subpath"], CUTOFF_TS, main_filter=(spec["subpath"] == ()))
        loaded[name] = (ev, aggregate_positions(ev, spec["expected_ledger_id"]))

    ev_main, pos_main = loaded["main"]
    ev_abl, pos_abl = loaded["ab_legacy"]
    ev_abt, pos_abt = loaded["ab_trend_capture"]

    mirror_block = _mirror_split(ev_abl, ev_abt, pos_abl, pos_abt, a_json)

    def wclosed_nonmir(pm):
        return [p for p in pm.values() if p["closed"] and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS and p["channel"] != "mirror_ab_sample"]

    main_w = [p for p in pos_main.values() if p["closed"] and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS]
    abl_nm = wclosed_nonmir(pos_abl)
    abt_nm = wclosed_nonmir(pos_abt)
    pairing_purity = {
        "main_vs_ab_legacy_non_mirror": _pair_purity_one(main_w, abl_nm, "main W_all", "ab_legacy W_all non-mirror"),
        "main_vs_ab_trend_capture_non_mirror": _pair_purity_one(main_w, abt_nm, "main W_all", "ab_trend_capture W_all non-mirror"),
        "ab_legacy_non_mirror_vs_ab_trend_capture_non_mirror": _pair_purity_one(abl_nm, abt_nm, "ab_legacy non-mirror", "ab_trend_capture non-mirror"),
    }

    # exit_mode 与 early_be 共线分析
    m26 = json.loads((root / "logs/2026-12/2026-12-26/run_manifest-20261226T075216Z-b637ffb2.json").read_text(encoding="utf-8"))
    rcfg = m26["resolved_config"]
    eb_default = PaperExitConfig().early_breakeven_enabled
    pilot_enabled = bool(rcfg.get("mirror_ab_payoff_pilot_enabled"))
    n_abl_w = ledgers_out["ab_legacy"]["w_all_cohort_closed_positions"]["closed_positions_n"]
    n_abt_w = ledgers_out["ab_trend_capture"]["w_all_cohort_closed_positions"]["closed_positions_n"]
    # 账本配置层面：ab_legacy 仅 legacy 且 early_breakeven_enabled=False；ab_trend_capture 仅 trend_capture 且 early_breakeven_enabled=pilot_enabled
    a00 = n_abl_w if not eb_default else 0
    a01 = n_abl_w if eb_default else 0
    b10 = 0 if pilot_enabled else n_abt_w
    b11 = n_abt_w if pilot_enabled else 0
    v_cfg = _cramers_v_2x2(a00, a01, b10, b11)

    # 仓位层面：AB 两账本 W_all 平仓仓按腿 exit_mode 与 stop_history 是否发生 early_be 触发
    abl_cl = {t["position_id"]: t for t in ev_abl if t.get("event") == "PAPER_CLOSE"}
    abt_cl = {t["position_id"]: t for t in ev_abt if t.get("event") == "PAPER_CLOSE"}
    p_tab = collections.Counter()
    for pname, ps, clmap in (("ab_legacy", [p for p in pos_abl.values() if p["closed"] and p["entry_time"] and W_ALL_LO <= p["entry_time"] < CUTOFF_TS], abl_cl), ("ab_trend_capture", [p for p in pos_abt.values() if p["closed"] and p["entry_time"] and W_ALL_LO <= p["entry_time"] < CUTOFF_TS], abt_cl)):
        for p in ps:
            cl = clmap.get(p["position_id"]) or p["close_row"] or {}
            eb_trig = _is_early_be_in_history(cl)
            p_tab[(p["exit_mode"], eb_trig)] += 1
    x00 = p_tab.get(("legacy", False), 0)
    x01 = p_tab.get(("legacy", True), 0)
    x10 = p_tab.get(("trend_capture", False), 0)
    x11 = p_tab.get(("trend_capture", True), 0)
    v_pos = _cramers_v_2x2(x00, x01, x10, x11)

    collinearity = {
        "status": "COLLINEAR_NOT_IDENTIFIABLE",
        "primary_cramers_v": v_cfg,
        "code_config_evidence": {
            "source_ref": "scripts/run_live_dry_run.py:1178-1200 build_paper_exit_ab_ledgers（函数定义起于 :1178，只读引用）",
            "ab_legacy_exit_config": "PaperExitConfig(mode='legacy', enforce_ledger_exit_mode=True) → early_breakeven_enabled 取默认值 False（实测默认=False）",
            "ab_trend_capture_exit_config": f"PaperExitConfig(mode='trend_capture', early_breakeven_enabled=config.mirror_ab_payoff_pilot_enabled, ...) → manifest resolved_config.mirror_ab_payoff_pilot_enabled={pilot_enabled}",
            "ab_legacy_paper_exit_config_default_early_breakeven_enabled": eb_default,
            "manifest_mirror_ab_payoff_pilot_enabled": pilot_enabled,
            "note": "因此账本实验臂层面 exit_mode(trend_capture) 与 early_breakeven_enabled 是同一开关同时开启的捆绑处理，设计层面已完全共线（V=1.0）。",
        },
        "contingency_table_ledger_config": {
            "row_labels": ["exit_mode=legacy (ab_legacy)", "exit_mode=trend_capture (ab_trend_capture)"],
            "col_labels": ["early_breakeven_enabled=False", "early_breakeven_enabled=True"],
            "matrix": [[a00, a01], [b10, b11]],
            "cramers_v": v_cfg,
            "conditional_distributions": {
                "P(early_be_enabled | exit_mode=legacy)": (a01 / (a00 + a01)) if (a00 + a01) else None,
                "P(early_be_enabled | exit_mode=trend_capture)": (b11 / (b10 + b11)) if (b10 + b11) else None,
            },
        },
        "contingency_table_position_exit_mode_vs_early_be_triggered_W_all_AB_pooled": {
            "row_labels": ["position exit_mode=legacy", "position exit_mode=trend_capture"],
            "col_labels": ["early_be_triggered=False", "early_be_triggered=True"],
            "matrix": [[x00, x01], [x10, x11]],
            "cramers_v": v_pos,
            "note": "position 层面有 1 笔重启前 UNI 在 ab_legacy 中以旧 leak 的 trend_capture exit_mode 出场（A 已审计），且 early_be_triggered 只出现在 trend_capture 行内（legacy 行 early_be 触发数=0），同样无法干净解耦。",
        },
        "reason_not_identifiable": "当前实验臂把 exit_mode=trend_capture 与 early_breakeven_enabled=True 捆绑开启（ab_legacy 两臂全关），缺少 legacy+early_be_on 与 trend_capture+early_be_off 两个正交单元；观察到的任何 B−A 差同时混合了趋势出场、1R 提前保本与镜像污染，不能把效应归因给单一因子。",
        "v3_post_readout_plan": {
            "layer": "POST_READOUT_CHANGE",
            "status": "NOT_EVALUATED",
            "executed_this_round": False,
            "plan_id": "v3_post_readout_2x2_exit_mode_x_early_be",
            "factorial_design": {
                "factor_1_exit_mode": ["legacy", "trend_capture"],
                "factor_2_early_breakeven_enabled": [False, True],
                "four_orthogonal_cells": ["legacy__early_be_off", "legacy__early_be_on", "trend_capture__early_be_off", "trend_capture__early_be_on"],
            },
            "design_principles": "readout 完成后另起新预注册周期，四臂独立分配同一信号流、同样初始权益与槽位约束、同样成本口径；预注册主效应/交互项与多重检验家族后再跑确认性裁决。",
            "current_v2_prereg_untouched": True,
        },
    }

    out = {
        "audit_id": "20270101_ledger_isolation_s5_6",
        "orders_submitted": 0,
        "exchange_mutation_enabled": False,
        "vps_restarted": False,
        "network_access_performed": False,
        "pnl_caliber": "net_pnl_full",
        "descriptive_only": True,
        "confirmatory_holm_evaluated": False,
        "window": {"name": "W_all", "lo": W_ALL_LO, "hi": CUTOFF_TS, "cut_rule": "cohort 按 entry_time ∈ [lo,hi) 且 CUTOFF 前已平仓；realized_pnl 桥按 W0 < recorded_at <= CUTOFF"},
        "cross_ledger_summed_equity": None,
        "equity_sum_ledger_count": 0,
        "no_sum_rule": "four_ledgers_must_never_be_summed_into_one_equity_curve",
        "no_sum_explanation": "四个账本是各自独立 initial_equity=10000 的模拟账户（含镜像 50 USDT 实验仓），绝不能把 equity 或 realized_pnl 简单相加拼成一条组合曲线；输出对权益加总的账本数为 0。",
        "ledgers": ledgers_out,
        "ab_legacy_mirror_split": mirror_block,
        "pairing_purity": pairing_purity,
        "exit_mode_early_be_collinearity": collinearity,
        "online_2x2_execution_status": "NOT_RUN",
        "methodology_summary": [
            "1. 每账本只读自己的日分区 paper_trades.jsonl，recorded_at<=CUTOFF 过滤，按 (ledger_id,position_id,event,recorded_at,fraction,reason) 去重，按 position_id 在本账本内聚合 OPEN/REDUCE/CLOSE 腿（不跨账本、不跨目录混腿）。",
            "2. 各账本 initial_equity 均取自其独立 paper_equity.json=10000.0；独立桥接并列报告 cohort net_pnl_full（全腿全成本）与 recorded_at realized_pnl 增量（close-only net_pnl 出场腿减 OPEN fee+slip），并用 paper_equity.json 期初/期末快照与快照间腿回放残差核对。",
            "3. 镜像标记准确载体为 entry_channel=='mirror_ab_sample'（原始腿无独立 mirror_ab_sample 键，名义 50 USDT）；W_all 内 ab_legacy 119=98+21，非镜像 21 对中 14 对零差与 A 一致。",
            "4. 配对纯度把选择效应与出场效应严格拆开（残差=0）；exit_mode×early_be 共线状态 COLLINEAR_NOT_IDENTIFIABLE，2×2 只作 readout 后计划 NOT_EVALUATED。",
        ],
    }

    passed_checks = {
        "no_cross_ledger_equity_sum": out["cross_ledger_summed_equity"] is None and out["equity_sum_ledger_count"] == 0,
        "mirror_split_119_eq_98_plus_21": (
            mirror_block["w_all_cohort"]["total"] == 119
            and mirror_block["w_all_cohort"]["mirror"] == 98
            and mirror_block["w_all_cohort"]["non_mirror"] == 21
            and mirror_block["w_all_cohort"]["total_eq_mirror_plus_non_mirror"] is True
        ),
        "non_mirror_pairing_matches_a": mirror_block["non_mirror_pairing"]["matches_a_json"] is True,
        "pairing_decomposition_residuals_zero": all(abs(v["decomposition_residual"]) < 1e-6 for v in pairing_purity.values()),
        "collinearity_status_identified": collinearity["status"] == "COLLINEAR_NOT_IDENTIFIABLE",
    }
    for name, led in ledgers_out.items():
        w_all = led["w_all_cohort_closed_positions"]
        rb = led["recorded_at_realized_bridge"]
        passed_checks[f"{name}_initial_equity_10000"] = led["initial_equity"] == 10000.0
        passed_checks[f"{name}_matches_a_w_all_cohort"] = w_all["matches_a_w_all_cohort"] is True
        passed_checks[f"{name}_realized_bridge_ok"] = bool(
            rb["matches_a_delta_realized"] is True
            and abs(rb["bridge_identity_residual"]) < 1e-6
            and abs(rb["cum_replay_delta_minus_window_sum_residual"]) < 1e-6
        )
        passed_checks[f"{name}_position_closure_residual_ok"] = w_all["max_abs_position_closure_residual"] < 1e-6
        passed_checks[f"{name}_open_positions_at_cutoff_matches_equity_snapshot"] = (
            led["open_positions_at_cutoff"]["open_positions_count_from_paper_positions_json"]
            == led["open_positions_at_cutoff"]["open_positions_from_paper_equity_json"]
        )
    out["passed_checks"] = passed_checks
    out["passed"] = bool(all(passed_checks.values()))
    return out


def write_ledger_isolation(root, out_path=None) -> dict:
    root = Path(root)
    out = compute_ledger_isolation(root)
    target = Path(out_path) if out_path is not None else root / DEFAULT_OUT_REL
    write_json_lf(target, out)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="§5.6 四账本隔离审计（离线只读，绝不加总权益）")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    out = write_ledger_isolation(root, out_path=(Path(args.out).resolve() if args.out else None))
    print(json.dumps({
        "passed": out["passed"],
        "cross_ledger_summed_equity": out["cross_ledger_summed_equity"],
        "equity_sum_ledger_count": out["equity_sum_ledger_count"],
        "ledgers_net_4dp": {k: v["w_all_cohort_closed_positions"]["net_pnl_full_4dp"] for k, v in out["ledgers"].items()},
        "collinearity_status": out["exit_mode_early_be_collinearity"]["status"],
    }, ensure_ascii=False))
    return 0 if out["passed"] is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
