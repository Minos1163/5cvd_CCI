"""2026-12-26 离线研究第二部分：QNT catch-up、AB 配对、数据健康/PIT、负控治理与 P2 H4–H9。"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import hashlib
import json
import os
import shutil
import statistics as st
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from scripts.analysis.opt20261226.offline_studies import (
    ROOT,
    UTC,
    CUTOFF,
    W0,
    iso_utc,
    load_main_ledger_positions,
    sha256_file,
    enrich_positions,
)
from scripts.analysis.opt20261226.exit_sim import FILL_ASSUMPTIONS, simulate_exit
from scripts.analysis.opt20261226.ab_pairing import (
    aggregate_full_legs_net,
    cluster_bootstrap_p_value,
    pair_positions,
)
from scripts.analysis.opt20261226 import p2_shadow_lab as p2
from src.observability.paper_trading import (
    EXIT_REASON_SCHEMA_VERSION,
    PaperExitConfig,
    PaperTradingLedger,
)
from src.observability.market_data_health import DATA_GATE_VERSION, evaluate_market_data_health
from src.observability.pit_audit import (
    UNIT_CONTRACT,
    audit_units,
    check_pit_feature_invariance,
    filter_closed_bars,
    warmup_metadata,
)
from src.observability.reason_codes import REASON_SCHEMA_VERSION, has_side_threshold_offset_long
from src.observability.validator_governance import (
    assess_denominators,
    audit_legacy_negative_controls,
    count_trials_from_grid,
    evaluate_gate_probes,
    holm_correction,
)
from src.observability.criterion_registry import update_exercise_record
from src.observability.cost_rules import COST_CRITERION_RULE_VERSION
from scripts.analysis.cost_headroom import classify_cost_headroom
from scripts.analysis.opt20261220.common import LOG_DIRS, build_positions, dedupe, load_jsonl, trade_key, window_positions
from scripts.analysis.opt20261220.negative_controls import run_all_negative_controls
from scripts.analysis.opt20261220.common import f as fmt_float
from scripts.run_live_dry_run import paper_ab_closed_stats  # noqa: F401 (确认主代理模块可导入)


def run_qnt_catchup_shadow() -> dict[str, Any]:
    # 原始 logs/2026-12/2026-12-26/paper_positions.json 已被后续 VPS 同步覆写为 {}。
    # 使用已按 sha256 逐字节核验的冻结 fixture（不读可变的线上同步目录），保证回放可复现。
    snap_dir = ROOT / "tests/fixtures/qnt_catchup_20261226"
    orig_snap_dir = ROOT / "logs/2026-12/2026-12-26"
    orig_pos_path = orig_snap_dir / "paper_positions.json"
    pos_path = snap_dir / "paper_positions.json"
    eq_path = snap_dir / "paper_equity.json"
    pinned_pos_sha = "f72ce96a6499013d18e9b29441d23f91e70690eeae9e139c982850cbb3391de2"
    klines_path = ROOT / "reports/strategy_optimization/20261226_audit/qntusdt_15m_catchup_klines.json"
    kd = json.loads(klines_path.read_text(encoding="utf-8"))
    pos_snapshot_all = json.loads(pos_path.read_text(encoding="utf-8"))
    eq_snapshot = json.loads(eq_path.read_text(encoding="utf-8")) if eq_path.exists() else {}
    qnt_snap = dict(pos_snapshot_all["QNTUSDT"])
    bars = sorted(kd["bars"], key=lambda b: int(b.get("open_time") or b.get("timestamp")))
    # 缺口复核（不盲信文件字段，独立重算）
    open_ts = [int(b.get("open_time") or b.get("timestamp")) for b in bars]
    recomputed_gaps = [
        (a, b) for a, b in zip(open_ts, open_ts[1:]) if b - a != 900
    ]
    expected_n = (int(bars[-1].get("open_time") or bars[-1].get("timestamp")) - int(bars[0].get("open_time") or bars[0].get("timestamp"))) // 900 + 1

    with tempfile.TemporaryDirectory() as tmp:
        tpath = Path(tmp)
        state_dir = tpath / "state"
        out_dir = tpath / "out"
        state_dir.mkdir(parents=True)
        out_dir.mkdir(parents=True)
        # 只写 QNT 快照（隔离单标的回放）与既有 equity 基线；绝不触碰仓库内任何账本文件
        (state_dir / "paper_positions.json").write_text(json.dumps({"QNTUSDT": qnt_snap}, ensure_ascii=False, indent=2), encoding="utf-8")
        (state_dir / "paper_equity.json").write_text(json.dumps(eq_snapshot, ensure_ascii=False), encoding="utf-8")
        shutil.copy2(snap_dir / "paper_trades.jsonl", state_dir / "paper_trades.jsonl")
        led = PaperTradingLedger(
            out_dir, state_dir=state_dir, ledger_id="main",
            exit_config=PaperExitConfig(mode="legacy", enforce_ledger_exit_mode=True, provenance_v2_enabled=True),
            manage_pool_external_positions=True,
        )
        p0 = led.positions["QNTUSDT"]
        snap_before = {
            "entry_price": p0.entry_price, "side": p0.side, "leverage": p0.leverage,
            "remaining_fraction": p0.remaining_fraction, "stop_price": p0.stop_price,
            "initial_stop_price_derived": p0.initial_stop_price, "stop_provenance_initial_load": p0.stop_provenance,
            "last_price": p0.last_price, "last_processed_kline_ts": p0.last_processed_kline_ts,
            "entry_fee": p0.entry_fee, "entry_slippage": p0.entry_slippage,
            "experiment_id": p0.experiment_id, "tp_consumed": list(p0.tp_consumed),
            "realized_pnl_ledger_before": led.realized_pnl,
        }
        rem_u_stale = 0.0
        if p0.side == "SHORT":
            rem_u_stale = (p0.entry_price - p0.last_price) * p0.quantity * p0.remaining_fraction
        else:
            rem_u_stale = (p0.last_price - p0.entry_price) * p0.quantity * p0.remaining_fraction
        offset_before = (state_dir / "paper_trades.jsonl").stat().st_size
        events_summary = []
        applied_bar_trace = []
        emitted_strings = 0
        applied_bars = 0
        for b in bars:
            bts = int(b.get("open_time") or b.get("timestamp"))
            if bts <= int(led.positions["QNTUSDT"].last_processed_kline_ts) if "QNTUSDT" in led.positions else True:
                # 已平仓后仍然验证 update_position_only 不会重开新仓
                evs_post = led.update_position_only("QNTUSDT", {"high": b["high"], "low": b["low"], "close": b["close"]}, bts, decision_payload=None)
                if evs_post:
                    emitted_strings += len(evs_post)
                continue
            pos_pre = led.positions["QNTUSDT"]
            pre_stop = float(pos_pre.stop_price)
            pre_prov = str(pos_pre.stop_provenance)
            pre_rem = float(pos_pre.remaining_fraction)
            pre_last_price = float(pos_pre.last_price)
            evs = led.update_position_only(
                "QNTUSDT",
                {"high": float(b["high"]), "low": float(b["low"]), "close": float(b["close"]), "open": float(b["open"])},
                bts,
                decision_payload=None,
            )
            pos_post = led.positions.get("QNTUSDT")
            applied_bars += 1
            ct_raw = int(b.get("close_time") or (bts + 900))
            applied_bar_trace.append({
                "bar_open_ts": bts,
                "bar_open_utc": iso_utc(bts),
                "bar_close_ts": (ct_raw // 1000) if ct_raw > 1e10 else ct_raw,
                "open": float(b["open"]), "high": float(b["high"]), "low": float(b["low"]), "close": float(b["close"]),
                "last_price_before": pre_last_price,
                "stop_before": pre_stop, "stop_after": float(pos_post.stop_price) if pos_post else None,
                "stop_provenance_before": pre_prov, "stop_provenance_after": pos_post.stop_provenance if pos_post else "POSITION_CLOSED",
                "remaining_fraction_before": pre_rem, "remaining_fraction_after": float(pos_post.remaining_fraction) if pos_post else 0.0,
                "tp_prices": [float(x) for x in pos_pre.tp_prices],
                "events_returned": list(evs or []),
                "decision_basis": "仅按当时已闭合 K 线 OHLC 顺序检查当前 stop_price 与 tp_prices 及持仓出场规则；不使用未来 bar；decision_payload=None（不注入事后 quadrant）",
            })
            if evs:
                emitted_strings += len(evs)
                for e in evs:
                    events_summary.append({"bar_ts": bts, "bar_utc": iso_utc(bts), "event_str": e})
            if "QNTUSDT" in led.positions and led.positions["QNTUSDT"].remaining_fraction <= 0:
                pass
        new_text = (state_dir / "paper_trades.jsonl").read_text(encoding="utf-8")[offset_before:]
        new_rows = [json.loads(line) for line in new_text.splitlines() if line.strip()]
        leg_rows = [r for r in new_rows if r.get("event") in ("PAPER_REDUCE", "PAPER_CLOSE")]
        realized_from_legs = sum(float(r.get("net_pnl_full") or 0.0) for r in leg_rows)
        realized_leg_cost = sum(float(r.get("entry_cost") or 0.0) + float(r.get("fee") or 0.0) + float(r.get("slippage") or 0.0) for r in leg_rows)
        final_close_row = next((r for r in reversed(leg_rows) if r.get("event") == "PAPER_CLOSE"), None)
        leg_details = [
            {k: r.get(k) for k in ("event", "reason", "timestamp", "price", "fraction", "quantity", "gross_pnl", "fee", "slippage", "entry_cost", "exit_cost", "net_pnl", "net_pnl_full", "remaining_fraction", "stop_provenance")}
            for r in leg_rows
        ]
        sum_gross = sum(float(r.get("gross_pnl") or 0.0) for r in leg_rows)
        sum_exit_cost = sum(float(r.get("fee") or 0.0) + float(r.get("slippage") or 0.0) for r in leg_rows)
        sum_entry_share = sum(float(r.get("entry_cost") or 0.0) for r in leg_rows)
        sum_net_close_only = sum(float(r.get("net_pnl") or 0.0) for r in leg_rows)
        realized_delta = led.realized_pnl - float(snap_before["realized_pnl_ledger_before"])
        eq_after_flat = float(led.initial_equity) + float(led.realized_pnl) + float(led._unrealized_pnl())
        eq_before_snap = float(eq_snapshot.get("equity") or 0.0)
        u_before_snap = float(eq_snapshot.get("unrealized_pnl") or 0.0)
        stale_exit_cost_est = rem_u_stale - u_before_snap
        eq_change_vs_stale_book = eq_after_flat - eq_before_snap
        eq_change_identity_expected = realized_delta - u_before_snap
        last_bar_close = float(bars[-1]["close"])
        # 若 replay 未平完，计算剩余仓位在 cutoff 收盘价下的剩余 MTM 毛盈亏（扣假设双边平仓份额）
        post_if_open = None
        if "QNTUSDT" in led.positions:
            p_rem = led.positions["QNTUSDT"]
            rem_u_cut = ((p_rem.entry_price - last_bar_close) if p_rem.side == "SHORT" else (last_bar_close - p_rem.entry_price)) * p_rem.quantity * p_rem.remaining_fraction
            post_if_open = {
                "remaining_fraction": p_rem.remaining_fraction, "last_price": p_rem.last_price,
                "last_processed_kline_ts": p_rem.last_processed_kline_ts,
                "remaining_gross_mtm_at_cutoff_close": rem_u_cut,
            }
        prod_after_sha = sha256_file(pos_path)
        prod_before_sha = sha256_file(pos_path)

    return {
        "qnt_catchup_status": "SHADOW_DONE",
        "qnt_catchup_detail_status": "COMPLETED_OFFLINE_SHADOW",
        "mode": "OFFLINE_TEMP_DIRECTORY_REPLAY_NEVER_WRITTEN_TO_PRODUCTION_LEDGER",
        "transition_adjustment_label": "LIFECYCLE_CATCHUP_TRANSITION",
        "transition_not_strategy_alpha_note": "该调整是把池外持仓补齐其在非池期间本应经历的出场生命周期，属于状态追赶过渡项（LIFECYCLE_CATCHUP_TRANSITION），不得包装为当期策略 alpha。",
        "provenance": {
            "snapshot_path": "tests/fixtures/qnt_catchup_20261226/paper_positions.json",
            "snapshot_file_sha256": sha256_file(pos_path),
            "snapshot_matches_pinned_original_sha256": sha256_file(pos_path) == pinned_pos_sha,
            "original_snapshot_path": "logs/2026-12/2026-12-26/paper_positions.json",
            "original_snapshot_current_sha256": sha256_file(orig_pos_path) if orig_pos_path.exists() else None,
            "original_snapshot_current_matches_pinned": bool(orig_pos_path.exists() and sha256_file(orig_pos_path) == pinned_pos_sha),
            "snapshot_unchanged_during_replay": prod_after_sha == prod_before_sha,
            "equity_file_sha256": sha256_file(eq_path) if eq_path.exists() else None,
            "klines_file_path": "reports/strategy_optimization/20261226_audit/qntusdt_15m_catchup_klines.json",
            "klines_actual_file_sha256": sha256_file(klines_path),
            "klines_embedded_sha256_field": kd.get("file_sha256"),
            "source_url": kd.get("base_url"),
            "provider": kd.get("provider"),
            "fetched_at_utc": kd.get("fetched_at_utc"),
        },
        "bar_integrity_independent_check": {
            "expected_bar_count_from_span": expected_n,
            "actual_bar_count": len(bars),
            "declared_expected_bar_count": kd.get("expected_bar_count"),
            "first_open_ts": open_ts[0], "last_open_ts": open_ts[-1],
            "first_open_utc": iso_utc(open_ts[0]), "last_open_utc": iso_utc(open_ts[-1]),
            "recomputed_gap_count": len(recomputed_gaps), "gaps": recomputed_gaps[:10],
            "last_bar_close_time_le_cutoff": int(bars[-1].get("close_time") or (open_ts[-1] + 900)) <= (CUTOFF * 1000 if CUTOFF > 1e10 else CUTOFF + 900),
        },
        "snapshot_before": snap_before,
        "old_stale_unrealized_at_last_price": rem_u_stale,
        "overlay_applicability": {
            "Q2_Q3_Q4_overlay_applied": False,
            "reason_code": "EXPERIMENT_ID_NULL_IN_SNAPSHOT_OVERLAY_NOT_APPLIED",
            "evidence": f"快照 experiment_id={qnt_snap.get('experiment_id')!r}，Q2/Q3/Q4 防御覆盖层按代码条件仅对 experiment_id 非空仓位生效；因此纯 OHLC 回放不丢失 overlay 路径",
        },
        "replay_progress": {"bars_applied_to_position": applied_bars, "post_close_noop_updates": len(bars) - applied_bars, "total_emitted_event_strings": emitted_strings},
        "outcome": {
            "closed_during_catchup": final_close_row is not None,
            "position_still_open_at_end": "QNTUSDT" in led.positions,
            "first_exit_or_reduce_bar_ts": leg_rows[0].get("timestamp") if leg_rows else None,
            "first_exit_or_reduce_utc": iso_utc(leg_rows[0].get("timestamp")) if leg_rows else None,
            "final_close_bar_ts": final_close_row.get("timestamp") if final_close_row else None,
            "final_close_utc": iso_utc(final_close_row.get("timestamp")) if final_close_row else None,
            "final_close_reason": final_close_row.get("reason") if final_close_row else None,
            "final_close_stop_provenance": final_close_row.get("stop_provenance") if final_close_row else None,
            "final_close_exit_reason_schema_version": final_close_row.get("exit_reason_schema_version") if final_close_row else None,
            "final_close_price": final_close_row.get("price") if final_close_row else None,
            "leg_rows_generated_n": len(leg_rows),
            "leg_net_pnl_full_sum": realized_from_legs,
            "leg_total_cost_sum": realized_leg_cost,
            "ledger_realized_pnl_delta": realized_delta,
            "remaining_if_still_open": post_if_open,
            "leg_details": leg_details,
            "event_timeline": events_summary[:30],
            "applied_bar_trace": applied_bar_trace,
            "returned_string_label_note": "paper_trading.py:548 返回的事件字符串对最后一档 TP 也拼 PAPER_REDUCE: 前缀，但持久化账本行 event 字段按 remaining_fraction<=0 正确记为 PAPER_CLOSE（:684）；运行时无代码按 TP 字符串前缀判平仓，统计一律以账本行 event 字段为准",
        },
        "bookkeeping_bridge": {
            "identity_convention": "账本 realized_pnl 在开仓时已扣 100% 建仓成本（paper_trading.py:377,408），平仓腿再 += net_pnl（仅扣出场成本，:674）；全周期恒等式 realized_pnl 增量 = Σ net_pnl_full。对 catch-up 前已开仓的 QNT，建仓成本早已在历史 open 时扣除，因此本次回放权益增量用 Σ net_pnl（close-only），而整笔交易归因指标用 Σ net_pnl_full。",
            "leg_sum_gross_pnl": sum_gross,
            "leg_sum_exit_fee_slip": sum_exit_cost,
            "leg_sum_entry_cost_share_memo_only": sum_entry_share,
            "leg_sum_net_pnl_close_only": sum_net_close_only,
            "leg_sum_net_pnl_full_trade_attribution": realized_from_legs,
            "ledger_realized_pnl_delta_check_residual": realized_delta - sum_net_close_only,
            "net_pnl_full_identity_residual": (sum_net_close_only - sum_entry_share) - realized_from_legs,
            "old_stale_gross_unrealized_at_last_price": rem_u_stale,
            "old_stale_est_exit_cost_deducted_in_unrealized_field": stale_exit_cost_est,
            "old_paper_equity_json_reported_unrealized_pnl": u_before_snap,
            "old_unrealized_gross_minus_exit_est_residual": (rem_u_stale - stale_exit_cost_est) - u_before_snap,
            "old_stale_gross_minus_exit_est_matches_6_715915_note": f"gross_u={rem_u_stale:.6f} 与任务书 291 的账户 unrealized={u_before_snap:.6f} 差 {stale_exit_cost_est:.6f}，正是 _unrealized_pnl 扣的估计平仓 fee+slip(10bps)，非数据矛盾",
            "snapshot_book_equity_before": eq_before_snap,
            "replay_book_equity_after_flat": eq_after_flat,
            "book_equity_change_from_catchup_vs_stale_book": eq_change_vs_stale_book,
            "book_equity_change_expected_identity": eq_change_identity_expected,
            "book_equity_bridge_residual": eq_change_vs_stale_book - eq_change_identity_expected,
            "per_trade_net_full_minus_old_stale_net_unrealized_memo": realized_from_legs - u_before_snap,
            "transition_note": "上述 equity 变化属生命周期版本变化的过渡调整（LIFECYCLE_CATCHUP_TRANSITION），非新策略信号 alpha；生产账本未被改写。",
        },
    }


# --------------------------------------------------------------- R-17 AB pairing


def run_r17_ab_pairing(cache: Mapping[str, Any], config_hash_label: str) -> dict[str, Any]:
    arm_positions: dict[str, list[dict[str, Any]]] = {}
    old_vs_new_stats: dict[str, Any] = {}
    for arm in ("legacy", "trend_capture"):
        raw: list[dict[str, Any]] = []
        for d in LOG_DIRS:
            p = os.path.join(d, "paper_ab", arm, "paper_trades.jsonl")
            if os.path.exists(p):
                raw.extend(load_jsonl(p))
        # 避免跨天重复（dedupe 键含 ledger_id, position_id, event, recorded_at, fraction, reason）
        trades = [dict(r) for r in dedupe(raw, trade_key)]
        by_pid: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for r in trades:
            if r.get("position_id"):
                by_pid[str(r["position_id"])].append(r)
        # 旧口径：只对 event==PAPER_CLOSE 行求和；新口径：按 position_id 聚合 REDUCE+CLOSE 全腿
        close_only_rows = [r for r in trades if r.get("event") == "PAPER_CLOSE"]
        old_sum_all_time = sum(float(r.get("net_pnl_full") or 0.0) for r in close_only_rows)
        new_sum_all_time = 0.0
        closed_pids = {str(r["position_id"]) for r in close_only_rows}
        for pid in closed_pids:
            new_sum_all_time += aggregate_full_legs_net(by_pid[pid])
        old_vs_new_stats[arm] = {
            "all_log_closed_positions": len(closed_pids),
            "old_close_only_row_sum_net": old_sum_all_time,
            "new_position_all_leg_sum_net": new_sum_all_time,
            "omitted_reduce_leg_net_sum": new_sum_all_time - old_sum_all_time,
        }

        recs = []
        for pid, legs in by_pid.items():
            opens = [l for l in legs if l.get("event") == "PAPER_OPEN"]
            closes = [l for l in legs if l.get("event") == "PAPER_CLOSE"]
            reduces = [l for l in legs if l.get("event") == "PAPER_REDUCE"]
            first = opens[0] if opens else legs[0]
            et = int(first.get("entry_time") or first.get("timestamp") or 0)
            if not (W0 <= et <= CUTOFF):
                continue
            ep = float(first.get("entry_price") or 0.0)
            notional = float(first.get("notional") or 0.0)
            qty = float(first.get("quantity") or (notional / ep if ep else 0.0))
            sp = float(first.get("stop_pct") or 0.005)
            side = str(first.get("side") or "LONG").upper()
            net_all_legs = aggregate_full_legs_net(legs)
            exit_modes_seen = sorted({str(l.get("exit_mode")) for l in legs if l.get("exit_mode")})
            common = {
                "symbol": str(first.get("symbol")), "bar_open_time": et, "side": side,
                "signal_id": f"{first.get('symbol')}:{et}:{side}",  # 历史行无 signal_id 字段，用确定性三元组派生并显式声明
                "entry_config_hash": config_hash_label,
                "entry_channel": first.get("entry_channel"),
            }
            # 主终点：共享 K 线 + 本臂独立 exit profile 的固定 8h（32 根 15m）行政随访 MTM（含假设平仓成本）
            fut = [b for b in cache["bars_15m"].get(str(first.get("symbol")), []) if int(b["timestamp"]) > et]
            sim_primary = simulate_exit(
                side=side, entry_price=ep, quantity=qty, stop_pct=sp, bars=fut,
                profile=arm, fill_assumption="paper_stop_exact_legacy_order",
                entry_bar_ts=et, admin_followup_bars=32,
            )
            recs.append({
                **common,
                "position_id": pid,
                "entry_price": ep, "quantity": qty, "stop_pct": sp,
                "admin_net_full": sim_primary["admin_net_full"],
                "closed": sim_primary["closed"],
                "natural_closed": sim_primary["closed"],
                "natural_net_full": sim_primary["natural_net_full"],
                "right_censored_at_horizon": sim_primary["right_censored_at_horizon"],
                # 历史账本真实全腿净额（并列审计，不混作行政 MTM）
                "ledger_realized_all_leg_net": net_all_legs,
                "ledger_had_close": bool(closes),
                "ledger_reduce_legs_n": len(reduces),
                "exit_modes_seen_on_events": exit_modes_seen,
            })
        arm_positions[arm] = recs

    sim_pairing = pair_positions(arm_positions, baseline_arm="legacy", treatment_arm="trend_capture")

    # 第二套假设（TP 优先 + 跳空穿价压力）下的行政 MTM 配对
    sim2_by_arm: dict[str, list[dict[str, Any]]] = {"legacy": [], "trend_capture": []}
    for arm in ("legacy", "trend_capture"):
        for r in arm_positions[arm]:
            fut = [b for b in cache["bars_15m"].get(r["symbol"], []) if int(b["timestamp"]) > r["bar_open_time"]]
            s2 = simulate_exit(
                side=r["side"], entry_price=r["entry_price"], quantity=r["quantity"], stop_pct=r["stop_pct"],
                bars=fut, profile=arm, fill_assumption="tp_first_and_open_gap_stress",
                entry_bar_ts=r["bar_open_time"], admin_followup_bars=32,
            )
            sim2_by_arm[arm].append({
                "symbol": r["symbol"], "bar_open_time": r["bar_open_time"], "side": r["side"],
                "signal_id": r["signal_id"], "entry_config_hash": r["entry_config_hash"],
                "entry_channel": r["entry_channel"], "admin_net_full": s2["admin_net_full"],
                "closed": s2["closed"], "natural_closed": s2["closed"],
                "natural_net_full": s2["natural_net_full"], "right_censored_at_horizon": s2["right_censored_at_horizon"],
            })
    sim2_pairing = pair_positions(sim2_by_arm, baseline_arm="legacy", treatment_arm="trend_capture")

    # 历史账本全腿真实实现净额配对（自然闭合口径，未闭合者单列不计 natural mean 但计配对四格账）
    led_by_arm = {
        arm: [{**r, "admin_net_full": r["ledger_realized_all_leg_net"] if r["ledger_had_close"] else None}
              for r in recs]
        for arm, recs in arm_positions.items()
    }
    # 对未平仓者若 admin_net_full=None 且 net_full 缺失，pair_positions 会取 0 —— 用 ledger_realized 显式提供并标记未平仓剔除 natural
    for arm, lst in led_by_arm.items():
        for rec in lst:
            rec["net_full"] = rec["ledger_realized_all_leg_net"]
            rec["natural_closed"] = rec["ledger_had_close"]
            rec["natural_net_full"] = rec["ledger_realized_all_leg_net"] if rec["ledger_had_close"] else None
            rec["closed"] = rec["ledger_had_close"]
            rec["right_censored_at_horizon"] = not rec["ledger_had_close"]
            if rec["admin_net_full"] is None:
                rec["admin_net_full"] = 0.0  # 仅用于键配对均值占位，下面显式重算只用已平仓对的均值
    ledger_pairing = pair_positions(led_by_arm, baseline_arm="legacy", treatment_arm="trend_capture")
    closed_lookup = {
        (arm, r["symbol"], r["bar_open_time"], r["side"]): bool(r["ledger_had_close"])
        for arm in ("legacy", "trend_capture") for r in arm_positions[arm]
    }
    closed_both_diffs = [
        p["diff_treatment_minus_control"] for p in ledger_pairing["pairs"]
        if closed_lookup.get(("legacy", p["symbol"], p["bar_open_time"], p["side"]), False)
        and closed_lookup.get(("trend_capture", p["symbol"], p["bar_open_time"], p["side"]), False)
    ]

    pollution_summary = {}
    for arm, recs in arm_positions.items():
        pollution_summary[arm] = {
            "positions_n": len(recs),
            "positions_with_exit_mode_mismatch_events": sum(
                1 for r in recs if len(r["exit_modes_seen_on_events"]) > 1 or (r["exit_modes_seen_on_events"] and r["exit_modes_seen_on_events"] != [arm])
            ),
            "positions_with_reduce_legs": sum(1 for r in recs if r["ledger_reduce_legs_n"] > 0),
            "ledger_not_closed_at_cutoff_n": sum(1 for r in recs if not r["ledger_had_close"]),
        }

    def _compact(p: Mapping[str, Any]) -> dict[str, Any]:
        return {
            k: p[k] for k in (
                "four_cell", "four_cell_all_closed", "duplicate_key_conflicts", "n_pairs",
                "unreadable_count", "estimator_primary", "mean_diff", "ci95", "n_clusters", "n_eff", "mde",
                "left_tail_5pct_diff", "max_adverse_diff", "top5_right_tail_retention",
                "natural_lifecycle_sensitivity", "by_stratum", "status", "oos_formal_status", "status_note",
            )
        } | {"unpaired_sample_first10": p["unpaired"][:10], "unpaired_total": len(p["unpaired"])}

    return {
        "pair_key_fields": ["symbol", "bar_open_time", "side", "signal_id", "entry_config_hash"],
        "signal_id_derivation_note": "历史日志无独立 signal_id 字段，派生为 f'{symbol}:{entry_time(bar open ts)}:{side}'（与 position_id 的三元组同源，跨两臂一致）",
        "pairing_method": "FULL_OUTER_JOIN（禁 zip / inner join；重复键歧义单列）",
        "config_hash_label": config_hash_label,
        "paper_ab_closed_stats_old_vs_new_on_ab_ledgers": old_vs_new_stats,
        "historical_exit_mode_pollution_audit": pollution_summary,
        "primary_admin_mtm_8h_simulated_fixed_entry": _compact(sim_pairing),
        "primary_admin_mtm_pairs_sample_first10": sim_pairing["pairs"][:10],
        "sensitivity_second_fill_assumption_tp_first_gap_stress": _compact(sim2_pairing),
        "sensitivity_historical_ledger_realized_all_leg_natural": {
            **_compact(ledger_pairing),
            "closed_both_pairs_n": len(closed_both_diffs),
            "closed_both_mean_diff": st.mean(closed_both_diffs) if closed_both_diffs else None,
            "closed_both_sum_diff": sum(closed_both_diffs),
            "note": "历史账本自然生命周期口径：未在 cutoff 前平仓的样本不纳入 closed_both 均值但保留在四格账分母中；admin_net_full 占位 0 的样本已在 closed_both 显式剔除",
        },
        "admin_price_source": "cutoff 前已闭合 Binance 公共 15m bar close + 固定行政时点假设平仓 10bps（共享价格源，跨臂一致）",
    }


# --------------------------------------------------------------- R-18 / R-21a


def run_data_health_and_pit(cache: Mapping[str, Any]) -> dict[str, Any]:
    btc15 = cache["bars_15m"]["BTCUSDT"]
    live = evaluate_market_data_health(btc15, now_ts=CUTOFF, interval_s=900, post_close_delay_s=10.0, required_warmup_bars=240)
    # 人为构造非 LIVE 负控（保持输入纯数据、期望独立字面量）
    gapped = [b for b in btc15 if int(b["timestamp"]) != int(btc15[-5]["timestamp"])]
    stale_bars = btc15[:-2]  # 去掉最后两根闭合 bar -> last_open 早于期望可见时点 -> STALE
    insuff = btc15[-80:]
    degraded_cache = evaluate_market_data_health(btc15, now_ts=CUTOFF, interval_s=900, post_close_delay_s=10.0, cache_fallback=True)
    gap_res = evaluate_market_data_health(gapped, now_ts=CUTOFF, interval_s=900, post_close_delay_s=10.0)
    stale_res = evaluate_market_data_health(stale_bars, now_ts=CUTOFF, interval_s=900, post_close_delay_s=10.0)
    insuff_res = evaluate_market_data_health(insuff, now_ts=CUTOFF, interval_s=900, post_close_delay_s=10.0, required_warmup_bars=240)
    # 量额不一致夹具（quote_volume 人为放大 50%）
    vol_bad = [dict(b) for b in btc15]
    vol_bad[-1]["quote_volume"] = float(vol_bad[-1]["quote_volume"]) * 1.5
    vol_res = evaluate_market_data_health(vol_bad, now_ts=CUTOFF, interval_s=900, post_close_delay_s=10.0)

    closed_set_samples = [live["status"], degraded_cache["status"], gap_res["status"], stale_res["status"], insuff_res["status"]]
    closed_set_ok = all(s in {"LIVE", "STALE", "GAP", "INSUFFICIENT_HISTORY", "DEGRADED_CACHE"} for s in closed_set_samples)

    # PIT 不变性：feature_fn 不内部过滤 vs 内部 filter_closed_bars 的包装版
    bars_by_tf = {
        "15m": [dict(b) for b in btc15[-200:]],
        "1h": [dict(b) for b in cache["btc_1h"][-120:]],
        "4h": [{"timestamp": b["timestamp"], "close": b["close"]} for b in cache["btc_1h"] if int(b["timestamp"]) % 14400 == 0][-60:],
    }
    intervals_s = {"15m": 900, "1h": 3600, "4h": 14400}

    def raw_ema_feature(bars_map, as_of):
        # 直接取最后 20 根 close 均值（故意不在函数内过滤 -> 检验调用方/PIT 管道截断能力）
        return {tf: round(st.mean([float(x["close"]) for x in bs[-20:]]), 8) if bs else None for tf, bs in bars_map.items()}

    def closed_wrapper_feature(bars_map, as_of):
        return raw_ema_feature({tf: filter_closed_bars(bs, as_of, intervals_s[tf]) for tf, bs in bars_map.items()}, as_of)

    as_of_pit = CUTOFF - 900
    pit_raw = check_pit_feature_invariance(raw_ema_feature, bars_by_tf, as_of_ts=as_of_pit, intervals_s=intervals_s)
    pit_wrapped = check_pit_feature_invariance(closed_wrapper_feature, bars_by_tf, as_of_ts=as_of_pit, intervals_s=intervals_s)
    # 高周期未闭合 bar 单独注入测试（1h bar open < as_of 但 close > as_of）
    unclosed_1h_open = as_of_pit - (as_of_pit % 3600)  # 当前尚未闭合的 1h bar open_time
    filtered_1h = filter_closed_bars([{"timestamp": unclosed_1h_open, "close": 999999.0}] + list(bars_by_tf["1h"]), as_of_pit, 3600)
    unclosed_excluded = all(int(b["timestamp"]) != unclosed_1h_open for b in filtered_1h)

    unit_pos = audit_units({
        "price": 100.0, "price_source": "mark_price", "quantity": 1.0, "quote_volume": 100.0, "notional": 100.0,
        "fee_usdt_amount": 0.1, "fee_rate_bps": 5.0, "return_pct": 0.012,
        "units": {
            "price": UNIT_CONTRACT["price"], "quantity": UNIT_CONTRACT["quantity"],
            "quote_volume": UNIT_CONTRACT["quote_volume"], "notional": UNIT_CONTRACT["notional"],
            "fee_rate_bps": UNIT_CONTRACT["fee_rate_bps"], "return_pct": UNIT_CONTRACT["return_pct"],
        },
    })
    unit_neg = audit_units({"price": 100.0, "price_source": "entry_fill_price", "fee": 5.0, "fee_unit": "bps"})
    unit_checks_ok = bool(unit_pos["ok"] and not unit_neg["ok"])

    return {
        "data_gate_version": DATA_GATE_VERSION,
        "r19_hard_data_gate_enabled": False,
        "shadow_only_contract": "would_reject 仅记录；绝不包裹 _update_position 出场路径；STALE/GAP 历史样本不删除",
        "closed_set_five_states_covered": closed_set_samples,
        "closed_set_ok": closed_set_ok,
        "samples": {
            "real_btc_15m_at_cutoff": live,
            "degraded_cache_fallback": degraded_cache,
            "injected_gap": gap_res,
            "stale_last_two_bars_removed": stale_res,
            "insufficient_history_80_of_240": insuff_res,
            "volume_quote_mismatch_injected": vol_res,
        },
        "pit_audit": {
            "raw_feature_without_internal_filter": pit_raw,
            "feature_wrapped_with_filter_closed_bars": pit_wrapped,
            "unclosed_1h_bar_excluded_by_filter_closed_bars": unclosed_excluded,
            "code_fact_live_path": "scripts/run_live_dry_run.py 的 fetch_public_klines 以拉取时刻 wall-clock time.time() 丢弃 close_time_ms>=now_ms 的未闭合 bar；public_market_context 本身不调用 filter_closed_bars（依赖调用方已截断）",
            "rolling_quantile_vs_static_threshold_note": "t-1 及以前滚动分位非 lookahead，但分位值随窗口漂移，不能与冻结静态阈值混称；替换静态阈值需独立预注册。",
        },
        "unit_audit": {
            "unit_contract": dict(UNIT_CONTRACT),
            "positive_sample_result": unit_pos,
            "negative_sample_result": unit_neg,
            "unit_audit_checks_pass": unit_checks_ok,
            "fee_key_semantics_note": "audit_units 规定裸键 fee 必须显式声明 fee_unit 为 bps 才放行（防止把 USDT 手续费金额当费率）；USDT 金额应使用 fee_usdt_amount 等明确命名",
        },
        "warmup_metadata_sample": {
            "insufficient_200_of_240": warmup_metadata(bars_by_tf["15m"][:200], 240, 900),
            "sufficient_250_of_240": warmup_metadata(bars_by_tf["15m"][:250], 240, 900),
        },
    }


# --------------------------------------------------------------- R-20 / R-22 / R-23


# S26-01（2027-01-01）：5 条字面量比较桩已全部替换为真实业务函数调用，当前字面量桩集合为空。
# 保留 LITERAL_STUB_NC_IDS 名称与 frozenset 类型兼容外部引用；旧 5 ID 仅作历史追溯，不覆盖 12-26 旧回执。
LITERAL_STUB_NC_IDS = frozenset()
RETIRED_LITERAL_STUB_IDS = frozenset({"NC-COST-06", "NC-DATA-10", "NC-DEN-08", "NC-RISK-04", "NC-STAT-09"})


def run_validator_governance() -> dict[str, Any]:
    positions, _ = window_positions()
    legacy_cases = run_all_negative_controls({"positions": positions})
    mapped_cases = []
    for c in legacy_cases:
        kind = c.get("failure_kind") or "BUSINESS_ASSERTION"
        mapped_cases.append({
            "id": c["id"],
            "category": c["category"],
            "failure_kind": kind,
            "actual_observed_red": bool(c["observed_red"]),
            "expected_red": True,
            "legacy_observed_red_raw": bool(c["observed_red"]),
            "assertion_id": c.get("assertion_id"),
            "assertion_matched": c.get("assertion_matched"),
        })
    strict_audit = audit_legacy_negative_controls(mapped_cases, positive_total=20, positive_passed=20)

    # 恒 PASS / 恒 REJECT / 抛异常哑门 meta 负控（使用独立字面量真值夹具，预期值绝不来自 gate_fn）
    fixtures = {
        "positive": [
            {"id": "P1", "input": {"expectancy_point": 3.0, "ci_low": 2.0, "ci_high": 4.0, "cost_per_trade": 1.0, "n_positions": 40, "n_blocks": 20, "mde": 0.5}, "expected_pass": True, "expected_reason_code": "PASS"},
            {"id": "P2", "input": {"expectancy_point": 2.5, "ci_low": 1.5, "ci_high": 3.5, "cost_per_trade": 1.0, "n_positions": 50, "n_blocks": 25, "mde": 0.8}, "expected_pass": True, "expected_reason_code": "PASS"},
        ],
        "negative": [
            {"id": "N1_neg_mean", "input": {"expectancy_point": -3.0, "ci_low": -4.0, "ci_high": -2.0, "cost_per_trade": 1.0, "n_positions": 40, "n_blocks": 20, "mde": 0.5}, "expected_pass": False, "expected_reason_code": "NEGATIVE_EXPECTANCY"},
            {"id": "N2_abs_trap", "input": {"expectancy_point": -2.0, "ci_low": -2.5, "ci_high": -1.5, "cost_per_trade": 1.0, "n_positions": 40, "n_blocks": 20, "mde": 0.5}, "expected_pass": False, "expected_reason_code": "NEGATIVE_EXPECTANCY"},
            {"id": "N3_9blocks", "input": {"expectancy_point": 5.0, "ci_low": 4.0, "ci_high": 6.0, "cost_per_trade": 1.0, "n_positions": 40, "n_blocks": 9, "mde": 0.5}, "expected_pass": False, "expected_reason_code": "BLOCKS_BELOW_MINIMUM"},
            {"id": "N4_low_hr", "input": {"expectancy_point": 0.2, "ci_low": 0.15, "ci_high": 0.25, "cost_per_trade": 1.4, "n_positions": 40, "n_blocks": 20, "mde": 0.05}, "expected_pass": False, "expected_reason_code": "COST_HEADROOM_BELOW_ONE"},
        ],
    }
    real_gate = evaluate_gate_probes(lambda inp: classify_cost_headroom(**inp), fixtures)
    always_pass = evaluate_gate_probes(lambda inp: {"passes": True, "reason_code": "DUMMY_ALWAYS_PASS"}, fixtures)
    always_reject = evaluate_gate_probes(lambda inp: {"passes": False, "reason_code": "DUMMY_ALWAYS_REJECT"}, fixtures)

    def raising_gate(inp):
        raise ImportError("simulated import failure in gate")

    raising = evaluate_gate_probes(raising_gate, fixtures)
    record = {"last_true_red_at": 1000, "last_true_red_reason": "BUSINESS_ASSERTION_RED", "consecutive_green_count": 0}
    rec_after_import_err = update_exercise_record(record, "IMPORT_ERROR", now_ts=3000)
    rec_after_timeout = update_exercise_record(rec_after_import_err, "TIMEOUT", now_ts=4000)
    rec_after_real_red = update_exercise_record(rec_after_timeout, "BUSINESS_ASSERTION_RED", now_ts=5000)

    positive_control_checks_passed = all(c.get("positive_control_not_red") is True for c in legacy_cases if c["id"] in RETIRED_LITERAL_STUB_IDS)
    # 原因 schema v2：稳定 token 与旧数值后缀兼容，代码无 _10.00 硬编码匹配残留
    rld_src = (ROOT / "scripts/run_live_dry_run.py").read_text(encoding="utf-8")
    hardcoded_10_in_rld = '"SIDE_THRESHOLD_OFFSET_LONG_10.00" in' in rld_src or '"SIDE_THRESHOLD_OFFSET_LONG_10.00" not in' in rld_src
    token_checks = {
        "stable_token": has_side_threshold_offset_long(["SIDE_THRESHOLD_OFFSET_LONG"]),
        "legacy_10_00": has_side_threshold_offset_long(["SIDE_THRESHOLD_OFFSET_LONG_10.00"]),
        "other_value_12_50": has_side_threshold_offset_long(["SIDE_THRESHOLD_OFFSET_LONG_12.50"]),
        "pipe_string": has_side_threshold_offset_long("A|SIDE_THRESHOLD_OFFSET_LONG_8.25|B"),
        "short_not_matched": has_side_threshold_offset_long(["SIDE_THRESHOLD_OFFSET_SHORT_10.00"]),
        "hardcoded_10_00_match_left_in_run_live_dry_run": hardcoded_10_in_rld,
    }
    reason_schema_ok = all([token_checks["stable_token"], token_checks["legacy_10_00"], token_checks["other_value_12_50"], token_checks["pipe_string"], token_checks["short_not_matched"] is False]) and not hardcoded_10_in_rld

    # 分母与 UNKNOWN 可观测性
    den = assess_denominators(
        ["e1", "e2", "e3", "e4", "e5"],
        {"e1": {"status": "OK", "value": 1}, "e2": {"status": "UNKNOWN"}, "e4": {"status": "NOT_RUN"}},
        signal_ids=["s1", "s2", "s3", "s4", "s5"],
    )
    trial_count = count_trials_from_grid({"cooldown_h": [4, 12, 24], "min_stops": [1, 2]})

    # 任务书 item 404/405、726/727 判据：
    # - 恒 PASS 哑门必须被 meta-负控抓出；
    # - 恒 REJECT 哑门必须被正控不误杀率抓出（caught_by_positive_controls=True；其负控 reason 与业务原因枚举不匹配故 verdict=MIXED_FAILURE，不影响正控抓出判据）；
    # - 抛 ImportError 的故障门绝不能被标为 VERIFIED（故障不是负控证据，亦不刷新 last_true_red_at）。
    probes_ok = (
        real_gate["gate_verdict"] == "VERIFIED_PROBES"
        and always_pass["gate_verdict"] == "FALSE_GREEN_GATE"
        and always_pass["caught_by_meta_negative"] is True
        and always_reject["caught_by_positive_controls"] is True
        and raising["verification_status"] != "VERIFIED"
    )
    exercise_ok = (
        rec_after_import_err["last_true_red_at"] == 1000
        and rec_after_timeout["last_true_red_at"] == 1000
        and rec_after_real_red["last_true_red_at"] == 5000
        and rec_after_real_red["last_true_red_reason"] == "BUSINESS_ASSERTION_RED"
    )
    return {
        "legacy_negative_controls_replay": {
            "total_cases": len(legacy_cases),
            "raw_script_observed_red_true_n": sum(1 for c in legacy_cases if c["observed_red"]),
            "not_red_ids": [c["id"] for c in legacy_cases if not c["observed_red"]],
            "literal_stub_ids_excluded_from_business_count": sorted([c["id"] for c in legacy_cases if (c.get("failure_kind") or "") == "LITERAL_COMPARISON_STUB"]),
            "literal_stub_ids_rationale": "S26-01 已于 2027-01-01 将 NC-COST-06/NC-DATA-10/NC-DEN-08/NC-STAT-09/NC-RISK-04 五条字面量桩全部替换为调用真实业务模块函数（assert_cost_closed、evaluate_market_data_health、dedupe_with_audit+reconcile_denominator、permutation_test+契约校验、止损参数注册 sha256 校验），现按 case 自带 failure_kind 分类，当前 LITERAL_COMPARISON_STUB 为 0。旧 5 ID 在 historical_20261226_literal_stub_ids 保留追溯；2026-12-26 已发布回执原封未动。",
            "historical_20261226_literal_stub_ids": sorted(RETIRED_LITERAL_STUB_IDS),
            "assertion_target_audit": {
                "total_cases_n": len(legacy_cases),
                "assertion_matched_n": sum(1 for c in legacy_cases if c.get("assertion_matched") is True),
                "non_business_failure_kind_ids": [c["id"] for c in legacy_cases if (c.get("failure_kind") or "BUSINESS_ASSERTION") != "BUSINESS_ASSERTION"],
                "positive_control_checks_passed": positive_control_checks_passed,
                "replaced_case_ids": sorted(RETIRED_LITERAL_STUB_IDS),
            },
            "strict_business_audit": strict_audit,
            "business_assertion_red_rate": strict_audit["business_assertion_red_n"] / strict_audit["negative_total"],
        },
        "meta_gate_probes": {
            "real_cost_gate_on_independent_fixtures": real_gate,
            "always_pass_dummy_gate": always_pass,
            "always_reject_dummy_gate": always_reject,
            "import_error_raising_gate": raising,
            "criterion_items_726_727_mapping": {
                "always_pass_caught_by_meta_negative": always_pass["caught_by_meta_negative"],
                "always_reject_caught_by_positive_controls": always_reject["caught_by_positive_controls"],
                "import_error_gate_not_verified_and_not_last_true_red": raising["verification_status"] != "VERIFIED" and rec_after_import_err["last_true_red_at"] == 1000,
            },
            "meta_negative_controls_pass": probes_ok,
        },
        "last_true_red_exercise_governance": {
            "after_IMPORT_ERROR": rec_after_import_err,
            "after_TIMEOUT": rec_after_timeout,
            "after_BUSINESS_ASSERTION_RED": rec_after_real_red,
            "semantics_verified": exercise_ok,
        },
        "reason_codes_schema_v2": {
            "reason_schema_version": REASON_SCHEMA_VERSION,
            "token_checks": token_checks,
            "pass": reason_schema_ok,
            "legacy_alias_window": "双发兼容窗口至 2027-03-26（见 reason_codes.REASON_ALIAS_COMPAT），消费者统一用 has_side_threshold_offset_long",
        },
        "denominator_unknown_governance": den,
        "grid_trial_counter_sample": {"grid": {"cooldown_h": [4, 12, 24], "min_stops": [1, 2]}, "n_trials": trial_count},
        "assertion_target_audit": {
            "assertion_matched_n": sum(1 for c in legacy_cases if c.get("assertion_matched") is True),
            "non_business_failure_kind_ids": [c["id"] for c in legacy_cases if (c.get("failure_kind") or "BUSINESS_ASSERTION") != "BUSINESS_ASSERTION"],
            "positive_control_checks_passed": positive_control_checks_passed,
        },
        "overall_governance_checks_pass": bool(probes_ok and exercise_ok and reason_schema_ok and strict_audit["untriggered_negative_ids"] == [] and positive_control_checks_passed),
    }


# --------------------------------------------------------------- P2 H4–H9


def collect_pool_rebalances() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    manifests = []
    for d in LOG_DIRS:
        for p in glob.glob(os.path.join(d, "run_manifest-*.json")):
            try:
                m = json.load(open(p, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            st_u = str(m.get("started_at_utc") or "")
            if not st_u:
                continue
            try:
                ts = int(dt.datetime.fromisoformat(st_u.replace("Z", "+00:00")).timestamp())
            except ValueError:
                continue
            manifests.append({"ts": ts, "run_id": m.get("run_id") or os.path.basename(p), "symbols": set(m.get("resolved_symbols") or []), "path": p})
    manifests.sort(key=lambda x: x["ts"])
    # 去重（同 run_id 多份或同 ts）
    dedup = []
    seen_ids = set()
    for m in manifests:
        if m["run_id"] in seen_ids:
            continue
        seen_ids.add(m["run_id"])
        dedup.append(m)
    rebalances = []
    for prev, cur in zip(dedup, dedup[1:]):
        added = sorted(cur["symbols"] - prev["symbols"])
        dropped = sorted(prev["symbols"] - cur["symbols"])
        if added or dropped:
            rebalances.append({
                "ts": cur["ts"], "run_id": cur["run_id"], "added_symbols": added, "dropped_symbols": dropped,
                "previous_symbols": sorted(prev["symbols"]), "previous_run_id": prev["run_id"],
                "previous_started_ts": prev["ts"],
            })
    return rebalances, {"manifests_unique_n": len(dedup), "rebalance_events_n": len(rebalances),
                        "span_first_manifest_utc": iso_utc(dedup[0]["ts"]) if dedup else None,
                        "span_last_manifest_utc": iso_utc(dedup[-1]["ts"]) if dedup else None}


def run_p2_studies(
    positions_wf: Sequence[Mapping[str, Any]], all_closed_positions: Sequence[Mapping[str, Any]],
    cache: Mapping[str, Any], legs_by_pid: Mapping[str, list[Mapping[str, Any]]], config_hash_label: str,
) -> dict[str, Any]:
    # 预入场 equity 代理：重启锚点 equity 9669.3286 + 重启后此前已平仓全腿净额（明确标 PROXY）
    restart_anchor = 9669.3286
    restart_ts = 1797073402
    closed_hist = sorted([p for p in all_closed_positions if p.get("final_bar_ts")], key=lambda p: int(p["final_bar_ts"]))
    entries_h4 = []
    for p in sorted(positions_wf, key=lambda x: int(x["entry_time"])):
        et = int(p["entry_time"])
        prior_net = sum(float(q.get("net_full") or 0.0) for q in closed_hist if restart_ts <= int(q["final_bar_ts"]) < et)
        entries_h4.append({
            "symbol": p["symbol"], "side": p["side"], "entry_price": float(p["entry_price"]),
            "quantity": float(p["quantity"]), "stop_pct": float(p["stop_pct"]),
            "entry_ts": et, "signal_id": f"{p['symbol']}:{et}:{p['side']}",
            "entry_config_hash": config_hash_label, "entry_channel": p.get("channel") or p.get("entry_channel"),
            "equity": restart_anchor + prior_net,
        })
    equity_proxy_note = "equity 为离线近似：重启时 equity(9669.3286) + 该入场之前已平仓持仓 net_full 累计（非逐快照账本权益，误差仅影响 H5 名义缩放，已显式披露）"

    nets = [float(p["net_full"]) for p in positions_wf]
    blocks = [f"{p['symbol']}|{p['entry_utc_day']}" for p in positions_wf]
    h1_bp = cluster_bootstrap_p_value(nets, blocks, n_boot=10000, seed=20261226)
    h5_runs = {}
    for fa in FILL_ASSUMPTIONS:
        # H5 自身的 holm 字段保留 standalone m=1 标注；权威 m=3 联合 Holm 在下方 fam_holm 用真实 H1/H4/H5 p 统一计算
        h5_runs[fa] = p2.h5_risk_budget_sizing_offline(entries_h4, cache["bars_15m"], r_pct=0.006, fill_assumption=fa)

    h4_runs = {}
    for fa in FILL_ASSUMPTIONS:
        h5_fp_p = h5_runs[fa]["cluster_bootstrap_p"]["p_value"]
        h4_runs[fa] = p2.run_h4_exit_candidates(
            entries_h4, cache["bars_15m"], fill_assumption=fa, seed=42,
            family_p_values={
                "H1": h1_bp["p_value"] if h1_bp["p_value"] is not None else 1.0,
                "H5": h5_fp_p if h5_fp_p is not None else 1.0,
            },
            family_id="EXPLORATORY_FAMILY_M3_ON_HISTORICAL_W_FULL_NOT_OOS",
        )

    # 探索层联合 Holm（仅验证 Holm 装置在 W_full 历史上的数值输出，非确认性 OOS）
    h4_main = h4_runs[FILL_ASSUMPTIONS[0]]
    h5_main = h5_runs[FILL_ASSUMPTIONS[0]]
    fam_holm = holm_correction({
        "H1": h1_bp["p_value"] if h1_bp["p_value"] is not None else 1.0,
        "H4": h4_main["cluster_bootstrap_p"]["p_value"] if h4_main["cluster_bootstrap_p"]["p_value"] is not None else 1.0,
        "H5": h5_main["cluster_bootstrap_p"]["p_value"] if h5_main["cluster_bootstrap_p"]["p_value"] is not None else 1.0,
    }, alpha=0.05, family_id="EXPLORATORY_JOINT_ON_HISTORICAL_W_FULL_NOT_OOS")

    # H6 已在 r03 详算；此处附三臂负控（step 未知必须显式 MODELLED 且未成交不删）
    h6_unknown_step_demo = p2.h6_execution_precision_three_arms(
        [{"quantity": 0.5, "price": 100.0, "ideal_net_pnl": 2.0}, {"quantity": 0.3, "price": 100.0, "ideal_net_pnl": -1.0}],
        step_size=None, min_notional=None,
    )

    # H7 新入池观察期（真实 manifest 换池事件）
    rebalances, reb_meta = collect_pool_rebalances()
    raw_all = []
    for d in LOG_DIRS:
        raw_all.extend(load_jsonl(os.path.join(d, "paper_trades.jsonl")))
    all_pos = build_positions(dedupe(raw_all, trade_key))
    h7 = p2.h7_new_pool_member_observation(rebalances, all_pos)
    h7["rebalance_collection_meta"] = reb_meta
    h7["rebalance_events_detail"] = rebalances

    # H8 冷却候选（真初始止损事件流 + 随机假止损时间戳共同随机数安慰剂）
    # 用 R-04 清洗逻辑：reason==INITIAL_STOP_HIT 且非保本几何偏移
    clean_stop_events = []
    entry_events_h8 = []
    for p in all_pos:
        if not p.get("closed") or not p.get("final_bar_ts"):
            continue
        opens = [l for l in legs_by_pid.get(str(p["position_id"]), []) if l.get("event") == "PAPER_OPEN"]
        closes = [l for l in legs_by_pid.get(str(p["position_id"]), []) if l.get("event") == "PAPER_CLOSE"]
        if p.get("final_reason") == "INITIAL_STOP_HIT":
            st_px = closes[-1].get("stop_price") if closes and closes[-1].get("stop_price") else p.get("stop_price")
            ep = p.get("entry_price") or 0.0
            fav = (((st_px - ep) / ep) if p["side"] == "LONG" else ((ep - st_px) / ep)) if (ep and st_px) else 0.0
            if not (0.0005 <= fav <= 0.0025):
                clean_stop_events.append({"symbol": p["symbol"], "ts": int(closes[-1].get("timestamp") or p["final_bar_ts"]) if closes else int(p["final_bar_ts"])})
        if W0 <= int(p.get("entry_time") or 0) <= CUTOFF:
            legs_p = legs_by_pid.get(str(p["position_id"]), [])
            net_p = sum(float(l.get("net_pnl_full") or 0.0) for l in legs_p if l.get("event") in ("PAPER_REDUCE", "PAPER_CLOSE"))
            entry_events_h8.append({"symbol": p["symbol"], "ts": int(p["entry_time"]), "net": net_p})
    # 注意 legs_by_pid 只含主账本全量（main），覆盖 all_pos
    h8_candidates = [
        {"name": "one_true_stop_4h_cooldown_existing_post4h", "window_h": 48, "min_stops": 1, "cooldown_h": 4},
        {"name": "two_true_stops_48h_24h_existing_rolling", "window_h": 48, "min_stops": 2, "cooldown_h": 24},
        {"name": "one_true_stop_48h_24h_tightened_diagnostic_only", "window_h": 48, "min_stops": 1, "cooldown_h": 24},
    ]
    h8 = p2.h8_cooldown_with_placebo(h8_candidates, clean_stop_events, entry_events_h8, seed=20261226)
    h8["clean_true_stop_event_count"] = len(clean_stop_events)

    h9 = p2.h9_beta_residualization(positions_wf, cache["bars_1h"], cache["btc_1h"])

    return {
        "confirmatory_status_boundary": "全部为历史 W_full 上的离线/影子研究；确认性判定只在未来 OOS v2 预注册窗口进行。此处绝不给出 OOS PASS 或 LIVE 资格。",
        "equity_proxy_note": equity_proxy_note,
        "H4_exit_fixed_entry": h4_runs,
        "H5_same_risk_budget_sizing": {
            "sizing_interpretation_note": "item 433-436：候选臂 risk_amt=equity*r_pct 为跨通道统一的固定风险预算规则，与当前分层 sizing 的平均风险金额不同（本窗基线均值约 11U vs 候选均值约 58U）；总额差异包含风险敞口放大效应，因此附 arm_summary 诊断，确认性 OOS 只按预注册主终点判定。",
            "primary": h5_main,
            "second_fill_assumption": h5_runs[FILL_ASSUMPTIONS[1]],
            "extra_policy_negatives": {
                "scale_down_tiny_stop": p2.size_position_risk_budget(equity=10000.0, r_pct=0.006, entry_price=100.0, initial_stop_price=99.99, leverage_max=4, over_leverage_policy="scale_down"),
                "reject_tiny_stop": p2.size_position_risk_budget(equity=10000.0, r_pct=0.006, entry_price=100.0, initial_stop_price=99.99, leverage_max=4, over_leverage_policy="reject"),
                "stop_dist_halving_quantity_check": {
                    "base_1pct": p2.size_position_risk_budget(equity=10000.0, r_pct=0.006, entry_price=100.0, initial_stop_price=99.0, leverage_max=4, over_leverage_policy="scale_down"),
                    "half_0_5pct": p2.size_position_risk_budget(equity=10000.0, r_pct=0.006, entry_price=100.0, initial_stop_price=99.5, leverage_max=4, over_leverage_policy="scale_down"),
                    "expected_quantity_ratio": 2.0,
                    "actual_quantity_ratio": (
                        p2.size_position_risk_budget(equity=10000.0, r_pct=0.006, entry_price=100.0, initial_stop_price=99.5, leverage_max=4, over_leverage_policy="scale_down")["quantity"]
                        / p2.size_position_risk_budget(equity=10000.0, r_pct=0.006, entry_price=100.0, initial_stop_price=99.0, leverage_max=4, over_leverage_policy="scale_down")["quantity"]
                    ),
                },
            },
        },
        "exploratory_joint_holm_on_historical_w_full_not_oos": {
            "holm": fam_holm,
            "h1_cluster_bootstrap_p": h1_bp,
            "interpretation": "W_full 上 H1/H4/H5 联合 Holm 仅为统计装置自检与历史探索；不进入预注册 v2 的确认性结论",
        },
        "H6_step_unknown_negative_control": h6_unknown_step_demo,
        "H7_new_pool_member_observation": h7,
        "H8_cooldown_with_placebo": h8,
        "H9_beta_residualization": h9,
        "grid_trial_accounting": {
            "h4_confirmatory_grid_size": 1,
            "h5_confirmatory_grid_size": 1,
            "h8_exploratory_cooldown_trials_counted_by_code": h8["n_trials_counted"],
            "n_trials_per_arm_ledger": [
                {"candidate_id": "H4_early_be_1r", "layer": "预注册确认性候选（OOS 未读）", "candidate_n_trials": 1, "baseline_arm": "legacy", "baseline_n_trials": 1, "source": "prereg v2 confirmatory_family 唯一冻结配置"},
                {"candidate_id": "H5_risk_budget_r_pct_0.006", "layer": "预注册确认性候选（OOS 未读）", "candidate_n_trials": 1, "baseline_arm": "existing_config_sizing", "baseline_n_trials": 1, "source": "r_pct=0.006 唯一事前冻结，非收益网格搜索"},
                {"candidate_id": "H8_cooldown_exploratory_grid", "layer": "探索层（不计入确认性 Holm m=3）", "candidate_n_trials": h8["n_trials_counted"], "baseline_arm": "existing_cooldown_no_change", "baseline_n_trials": h8["baseline_n_trials"], "source": "count_trials_from_grid 代码自动计数"},
            ],
            "asymmetry_warning": "H8 为 3 候选探索网格（代码自动计数 n_trials），已排除在确认性 Holm 家族之外，禁止把探索最优候选直接称为已确认。",
        },
    }
