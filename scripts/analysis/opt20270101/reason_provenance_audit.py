"""§5.4 出场原因与止损来源（stop provenance）分层审计（只读离线，不改账本原始 reason）。

口径与证据分级（classification_version = "stop-provenance-v2-20270101"）：
1. 原始 ``PAPER_CLOSE.reason`` 永远原样写入 ``reason_raw``，绝不改写；``logs/`` 只读。
2. ``PROVENANCE_V2`` 确切证据标准（二者满足其一，且优先用止损来源而非仅看标签或 tp_consumed）：
   - close 平仓腿直接携带非空 ``stop_provenance`` 或 ``stop_class_v2`` 字段（v2 schema 显式落盘证据）；
   - 非止损类出场原因（TP1/2/3_HIT、COST_BREAKEVEN_TIMEOUT、Q4_DEFENSIVE_EXIT、MAX_HOLD_EXIT）
     在 close 腿 ``stop_class_v2 == "NOT_STOP_EXIT"`` 或明确非止损 reason 下直接归类，仍要求上述 v2 字段非空才标 V2。
   非止损出场按业务原因归类（不被 close 腿携带的 position 当前 stop_provenance=POST_TP_BE 误导为保本止损）。
3. ``LEGACY_FALLBACK`` 确切适用条件：close 腿既无 ``stop_provenance`` 也无 ``stop_class_v2``（本窗恰好 4 笔重启前 v1 腿）。
   回退规则（可解释、同时结合腿序列与止损位移，不单独依赖 tp_consumed）：
   - 非止损原始原因直接归对应非止损类；
   - 止损标签（INITIAL_STOP_HIT / BREAKEVEN_STOP_HIT）：若完整腿序列存在 TP1/2/3 PAPER_REDUCE 腿
     （tp_consumed 腿级证据）→ POST_TP_BE_STOP；否则若最终止损已越过入场价顺向侧
     （``sign*(final_stop-entry)/entry > 0``，如 BNB +0.001）→ 判定为止损被提前推入保本区误标为初始止损
     → PRE_TP_PROTECTIVE_STOP（``is_true_initial_stop=False``）；否则 INITIAL_STOP_HIT 回退 TRUE_INITIAL_STOP。
4. 输出列区分：
   - ``stop_class_v2`` = 本审计受控闭集 ``ALLOWED_CORRECTED_CLASSES`` 枚举（用于交叉比较与下游冷却）；
   - ``ledger_stop_class_v2_raw`` = 账本腿原样 ``stop_class_v2``（未知留空字符串，绝不写 0 或伪造）；
   - ``corrected_reason`` / ``a_corrected_reason`` = 与 A-JSON ``corrected_reason`` 对齐的修正标签（含
     ``PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL`` 细标签），并额外逐行实测对账 ``a_corrected_reason_match``。
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.analysis.opt20270101.baseline_reproduction import (
    CUTOFF_TS,
    V2_RESTART_PROCESS_START_TS,
    V2_START_TS,
    W_ALL_LO,
    aggregate_positions,
    load_ledger_events,
    sha256_file,
    write_json_lf,
)
from src.observability.paper_trading import is_true_initial_stop_close

CLASSIFICATION_VERSION = "stop-provenance-v2-20270101"

# 受控修正闭集（含任务书 §5.4 六个规定枚举值）
ALLOWED_CORRECTED_CLASSES = frozenset({
    "TRUE_INITIAL_STOP",
    "PRE_TP_PROTECTIVE_STOP",
    "POST_TP_BE_STOP",
    "TP1_HIT",
    "TP2_HIT",
    "TP3_HIT",
    "COST_BREAKEVEN_TIMEOUT",
    "Q4_DEFENSIVE_EXIT",
    "MAX_HOLD_EXIT",
    "OTHER_EXIT_REASON",
    "UNKNOWN_STOP_CLASS",
})

NON_STOP_REASON_TO_CLASS = {
    "TP1_HIT": "TP1_HIT",
    "TP2_HIT": "TP2_HIT",
    "TP3_HIT": "TP3_HIT",
    "COST_BREAKEVEN_TIMEOUT": "COST_BREAKEVEN_TIMEOUT",
    "Q4_DEFENSIVE_EXIT": "Q4_DEFENSIVE_EXIT",
    "MAX_HOLD_EXIT": "MAX_HOLD_EXIT",
}

LOSS_ENGINE_BY_CLASS = {
    "TRUE_INITIAL_STOP": "TRUE_INITIAL_STOP",
    "PRE_TP_PROTECTIVE_STOP": "PRE_TP_BE_PROTECTOR",
    "POST_TP_BE_STOP": "POST_TP_STOP_AFTER_PARTIAL_TP",
    "TP1_HIT": "TP_EXIT",
    "TP2_HIT": "TP_EXIT",
    "TP3_HIT": "TP_EXIT",
    "COST_BREAKEVEN_TIMEOUT": "COST_TIMEOUT",
    "Q4_DEFENSIVE_EXIT": "DEFENSIVE_QUADRANT_EXIT",
    "MAX_HOLD_EXIT": "TIME_EXIT_MAX_HOLD",
    "OTHER_EXIT_REASON": "OTHER_EXIT",
    "UNKNOWN_STOP_CLASS": "OTHER_EXIT",
}

CSV_FIELDS = [
    "position_id", "ledger_id", "symbol", "side", "entry_time", "exit_recorded_at",
    "entry_price", "initial_stop_price", "final_stop_price", "exit_fill_price",
    "stop_move_pct", "stop_move_price_diff", "quantity", "initial_notional",
    "entry_cost", "cost", "gross", "net_pnl_full",
    "reason_raw", "corrected_reason", "loss_engine",
    "stop_provenance", "stop_class_v2", "classification_version",
    "classification_confidence", "is_true_initial_stop", "dual_track_note",
    # 扩展透明字段（不改上面稳定字段名）
    "stop_provenance_effective", "ledger_stop_class_v2_raw", "a_corrected_reason",
    "a_corrected_reason_match", "is_winner", "entry_utc_day",
]


def _fmt_pct6(v) -> str:
    """安全格式化 stop_move_pct：None 时返回显式缺失标记，绝不抛 TypeError。"""
    return "None(stop_move_pct_missing)" if v is None else f"{v:.6f}"


def classify_exit_provenance(p: dict) -> dict:
    """对单个聚合持仓执行 provenance 优先的出场分类（不修改 p 或原始腿）。"""
    close_row = p["close_row"] or {}
    raw_r = p["final_reason"] or ""
    prov_raw = close_row.get("stop_provenance")
    scv2_leg = close_row.get("stop_class_v2")
    has_v2_fields = bool(prov_raw) or (scv2_leg is not None and scv2_leg != "")

    prov_eff = prov_raw or ""
    if has_v2_fields:
        confidence = "PROVENANCE_V2"
        # 先看是否为明确非止损出场（close 腿 stop_class_v2=NOT_STOP_EXIT 或非止损业务原因）
        if raw_r in NON_STOP_REASON_TO_CLASS:
            cls = NON_STOP_REASON_TO_CLASS[raw_r]
            prov_eff = prov_raw or "NOT_APPLICABLE_NON_STOP_EXIT"
        elif raw_r == "Q3_DEFENSIVE_EXIT" or scv2_leg == "NOT_STOP_EXIT":
            cls = NON_STOP_REASON_TO_CLASS.get(raw_r, "OTHER_EXIT_REASON")
            prov_eff = prov_raw or "NOT_APPLICABLE_NON_STOP_EXIT"
        else:
            # 止损出场：止损来源优先级高于 v1 标签
            if scv2_leg == "TRUE_INITIAL_STOP" or prov_raw == "INITIAL":
                if scv2_leg == "PROTECTIVE_BREAKEVEN_STOP" or prov_raw in ("Q2_BREAKEVEN", "EARLY_BREAKEVEN"):
                    cls = "PRE_TP_PROTECTIVE_STOP"
                elif prov_raw == "INITIAL" and raw_r == "BREAKEVEN_STOP_HIT" and scv2_leg is None:
                    cls = "PRE_TP_PROTECTIVE_STOP"
                else:
                    cls = "TRUE_INITIAL_STOP"
                    prov_eff = prov_eff or "INITIAL"
            elif prov_raw in ("POST_TP_BE", "POST_TP_TRAIL"):
                cls = "POST_TP_BE_STOP"
            elif prov_raw in ("Q2_BREAKEVEN", "EARLY_BREAKEVEN"):
                cls = "PRE_TP_PROTECTIVE_STOP"
            elif scv2_leg == "PROTECTIVE_BREAKEVEN_STOP":
                cls = "POST_TP_BE_STOP" if p["has_tp_reduce"] else "PRE_TP_PROTECTIVE_STOP"
            else:
                # 有 v2 字段但非典型值时按显式保守规则处理
                cls = "POST_TP_BE_STOP" if raw_r == "BREAKEVEN_STOP_HIT" else ("TRUE_INITIAL_STOP" if raw_r == "INITIAL_STOP_HIT" else "OTHER_EXIT_REASON")
        evidence_desc = f"close 腿直接携带 v2 证据 stop_provenance={prov_raw!r}, stop_class_v2={scv2_leg!r}"
    else:
        confidence = "LEGACY_FALLBACK"
        if raw_r in NON_STOP_REASON_TO_CLASS:
            cls = NON_STOP_REASON_TO_CLASS[raw_r]
            prov_eff = "LEGACY_NON_STOP_REASON_DIRECT"
            evidence_desc = f"历史 v1 腿无 stop_provenance/stop_class_v2；原始非止损 reason={raw_r} 直接归类"
        elif raw_r in ("INITIAL_STOP_HIT", "BREAKEVEN_STOP_HIT"):
            if p["has_tp_reduce"]:
                cls = "POST_TP_BE_STOP"
                prov_eff = "INFERRED_POST_TP_BE_FROM_TP_LEGS"
                evidence_desc = "历史 v1 腿无 provenance；完整腿序列存在 TP 减仓腿且止损出场 → POST_TP_BE_STOP"
            elif p.get("stop_move_pct") is None:
                cls = "UNKNOWN_STOP_CLASS"
                prov_eff = "STOP_MOVE_PCT_MISSING_CONSERVATIVE_UNKNOWN"
                evidence_desc = (
                    "历史 v1 腿无 provenance、无 TP 减仓腿，且入场价/最终止损价缺失导致 stop_move_pct_missing，"
                    "无法核验止损是否顺向位移 → 保守归入 UNKNOWN_STOP_CLASS（非真初始止损，is_true_initial_stop=False）"
                )
            elif p["stop_move_pct"] > 0.0:
                cls = "PRE_TP_PROTECTIVE_STOP"
                prov_eff = "INFERRED_PRE_TP_BE_FROM_STOP_MOVE"
                evidence_desc = (
                    f"历史 v1 腿无 provenance、无 TP 减仓腿；最终止损顺向位移 stop_move_pct={_fmt_pct6(p['stop_move_pct'])} > 0 "
                    "（止损已推至入场价盈利侧保本区）→ PRE_TP_PROTECTIVE_STOP"
                )
            elif raw_r == "INITIAL_STOP_HIT":
                cls = "TRUE_INITIAL_STOP"
                prov_eff = "INITIAL_INFERRED_LEGACY_FALLBACK"
                evidence_desc = f"历史 v1 腿无 provenance、无 TP 减仓腿、stop_move_pct={_fmt_pct6(p['stop_move_pct'])} <= 0 → 回退 TRUE_INITIAL_STOP"
            else:
                cls = "POST_TP_BE_STOP"
                prov_eff = "POST_TP_BE_INFERRED_LEGACY_LABEL"
                evidence_desc = "历史 v1 BREAKEVEN_STOP_HIT 标签回退 POST_TP_BE_STOP"
        else:
            cls = "OTHER_EXIT_REASON"
            prov_eff = "UNKNOWN_NON_STANDARD_REASON"
            evidence_desc = f"历史 v1 腿未识别的原始原因 {raw_r} → OTHER_EXIT_REASON"

    if cls not in ALLOWED_CORRECTED_CLASSES:
        raise ValueError(f"classified stop class {cls!r} not in ALLOWED_CORRECTED_CLASSES")
    is_true = cls == "TRUE_INITIAL_STOP"
    loss_engine = LOSS_ENGINE_BY_CLASS[cls]
    if cls == "PRE_TP_PROTECTIVE_STOP":
        corrected_reason = "PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL" if raw_r == "INITIAL_STOP_HIT" else "PRE_TP_PROTECTIVE_BE_STOP"
    else:
        corrected_reason = cls if cls != "OTHER_EXIT_REASON" else (raw_r or "OTHER_EXIT_REASON")

    dual_track_note = (
        f"原始 reason 原样保留不改写（reason_raw={raw_r}）；修正归因独立成列（corrected_reason={corrected_reason}, "
        f"stop_class_v2={cls}, loss_engine={loss_engine}, is_true_initial_stop={is_true}）；证据：{evidence_desc}。"
    )
    if p["position_id"] == "BNBUSDT:1798239600:LONG":
        dual_track_note += (
            " 注：生产 is_true_initial_stop_close 对无 provenance 的 v1 原始腿按 reason=='INITIAL_STOP_HIT' 回退会误判 True，"
            "本离线校正 is_true_initial_stop=False 仅写入 sidecar，不回写账本。"
        )
    return {
        "cls": cls,
        "corrected_reason": corrected_reason,
        "loss_engine": loss_engine,
        "confidence": confidence,
        "is_true_initial_stop": is_true,
        "prov_raw": prov_raw if prov_raw is not None else "",
        "prov_eff": prov_eff,
        "scv2_leg": scv2_leg if scv2_leg is not None else "",
        "dual_track_note": dual_track_note,
    }


def compute_reason_provenance(root):
    """返回 ``(csv_rows_native, summary_dict, internal_by_pid)``；全部只读，不写文件。"""
    root = Path(root)
    events, load_meta = load_ledger_events(root, (), CUTOFF_TS, main_filter=True)
    pos_map = aggregate_positions(events, "main")
    coh = sorted(
        [p for p in pos_map.values() if p["closed"] and p["entry_time"] is not None and W_ALL_LO <= p["entry_time"] < CUTOFF_TS],
        key=lambda p: (p["entry_time"], p["position_id"]),
    )
    a_json = json.loads((root / "reports/analysis/weekly_20270101/attribution_20261226_20270101.json").read_text(encoding="utf-8"))
    a_detail = {}
    for r in a_json["section3_winners"]["winners_full_detail"] + a_json["section4_losses"]["losers_full_detail"]:
        a_detail[r["position_id"]] = r

    csv_rows = []
    internal_by_pid = {}
    a_match_n = 0
    engine_match_n = 0
    raw_reason_ok = True
    prov_v2_prod_pred_match = 0

    for p in coh:
        pid = p["position_id"]
        c = classify_exit_provenance(p)
        a_row = a_detail.get(pid, {})
        a_cr = a_row.get("corrected_reason")
        m_a = (c["corrected_reason"] == a_cr)
        if m_a:
            a_match_n += 1
        m_eng = (c["loss_engine"] == a_row.get("loss_engine"))
        if m_eng:
            engine_match_n += 1
        # 原始腿 reason 核验：close_row 必须就是原始 PAPER_CLOSE 行且 reason_raw 相同
        if p["close_row"] is None or p["close_row"].get("reason") != p["final_reason"]:
            raw_reason_ok = False
        # 在 PROVENANCE_V2 行上核对生产 is_true_initial_stop_close 一致性
        if c["confidence"] == "PROVENANCE_V2" and bool(is_true_initial_stop_close(p["close_row"])) == c["is_true_initial_stop"]:
            prov_v2_prod_pred_match += 1

        row = {
            "position_id": pid,
            "ledger_id": p["ledger_id"],
            "symbol": p["symbol"],
            "side": p["side"],
            "entry_time": p["entry_time"],
            "exit_recorded_at": p["final_ts"],
            "entry_price": p["entry_price"],
            "initial_stop_price": p["initial_stop_price"],
            "final_stop_price": p["final_stop_price"],
            "exit_fill_price": p["final_price"],
            "stop_move_pct": p["stop_move_pct"],
            "stop_move_price_diff": p["stop_displacement_price"],
            "quantity": p["quantity"],
            "initial_notional": p["initial_notional"],
            "entry_cost": p["entry_cost_sum"],
            "cost": p["cost"],
            "gross": p["gross"],
            "net_pnl_full": p["net_full"],
            "reason_raw": p["final_reason"],
            "corrected_reason": c["corrected_reason"],
            "loss_engine": c["loss_engine"],
            "stop_provenance": c["prov_raw"],
            "stop_class_v2": c["cls"],
            "classification_version": CLASSIFICATION_VERSION,
            "classification_confidence": c["confidence"],
            "is_true_initial_stop": c["is_true_initial_stop"],
            "dual_track_note": c["dual_track_note"],
            "stop_provenance_effective": c["prov_eff"],
            "ledger_stop_class_v2_raw": c["scv2_leg"],
            "a_corrected_reason": a_cr if a_cr is not None else "",
            "a_corrected_reason_match": m_a,
            "is_winner": p["net_full"] > 0.0,
            "entry_utc_day": p["entry_utc_day"],
        }
        csv_rows.append(row)
        internal_by_pid[pid] = {
            "computed_corrected_reason": c["corrected_reason"],
            "loss_engine": c["loss_engine"],
            "stop_class_v2": c["cls"],
            "classification_confidence": c["confidence"],
            "is_true_initial_stop": c["is_true_initial_stop"],
        }

    net_sum = sum(r["net_pnl_full"] for r in csv_rows)
    # 重启后新仓 19/19 独立核验（V2_OOS_INTERIM start_ts 与 restart epoch 两种下界实测同一集合）
    closed_all = [p for p in pos_map.values() if p["closed"] and p["entry_time"] is not None]
    post_start_pids = {p["position_id"] for p in closed_all if p["entry_time"] >= V2_START_TS and p["entry_time"] < CUTOFF_TS}
    post_restart_pids = {p["position_id"] for p in closed_all if p["entry_time"] >= V2_RESTART_PROCESS_START_TS and p["entry_time"] < CUTOFF_TS}
    new_classified = [classify_exit_provenance(pos_map[pid]) for pid in sorted(post_start_pids)]
    # 新仓“误标”定义：保本/保护性止损被原始 reason 误写为 INITIAL_STOP_HIT（即初始止损身份误标）。
    # 注意：v1 的 BREAKEVEN_STOP_HIT 细化标注为 POST_TP_BE_STOP 属正常 v2 语义细分，不算“误标为初始止损”。
    new_mislabels = [
        pid for pid in sorted(post_start_pids)
        if pos_map[pid]["final_reason"] == "INITIAL_STOP_HIT" and not classify_exit_provenance(pos_map[pid])["is_true_initial_stop"]
    ]
    new_be_label_refined_n = sum(
        1 for pid in sorted(post_start_pids)
        if pos_map[pid]["final_reason"] == "BREAKEVEN_STOP_HIT" and classify_exit_provenance(pos_map[pid])["cls"] == "POST_TP_BE_STOP"
    )
    new_prov_v2_n = sum(1 for c in new_classified if c["confidence"] == "PROVENANCE_V2")
    a_v2_interim_n = a_json["section2_ledger_closure_and_overall"]["windows_stats"]["V2_OOS_INTERIM"]["n"]

    bnb_r = next(r for r in csv_rows if r["position_id"] == "BNBUSDT:1798239600:LONG")
    cool_rows = [r for r in csv_rows if r["is_true_initial_stop"]]
    cool_v2 = [r for r in cool_rows if r["classification_confidence"] == "PROVENANCE_V2"]
    cool_fb = [r for r in cool_rows if r["classification_confidence"] == "LEGACY_FALLBACK"]
    fb_all = [r for r in csv_rows if r["classification_confidence"] == "LEGACY_FALLBACK"]

    by_sym_true = collections.Counter(r["symbol"] for r in cool_rows)
    by_sym_v2 = collections.Counter(r["symbol"] for r in cool_v2)
    by_sym_fb = collections.Counter(r["symbol"] for r in cool_fb)
    raw_reason_counts = collections.Counter(r["reason_raw"] for r in csv_rows)
    cc_a = a_json["section6_counterfactual_and_mechanism_audit"]["cooldown_and_circuit_causal_audit"]

    summary = {
        "audit_id": "20270101_reason_provenance_s5_4",
        "classification_version": CLASSIFICATION_VERSION,
        "orders_submitted": 0,
        "exchange_mutation_enabled": False,
        "vps_restarted": False,
        "pnl_caliber": "net_pnl_full",
        "allowed_corrected_classes": sorted(ALLOWED_CORRECTED_CLASSES),
        "required_six_classes_present": {
            "TRUE_INITIAL_STOP", "PRE_TP_PROTECTIVE_STOP", "POST_TP_BE_STOP", "TP2_HIT", "TP3_HIT", "COST_BREAKEVEN_TIMEOUT"
        }.issubset(ALLOWED_CORRECTED_CLASSES),
        "csv_fields": CSV_FIELDS,
        "window": {"name": "W_all", "lo": W_ALL_LO, "hi": CUTOFF_TS, "rule": "entry_time ∈ [lo, hi)，closed at CUTOFF，主账本 position_id 聚合"},
        "total_rows": len(csv_rows),
        "load_meta": load_meta,
        "reason_raw_unchanged_verified": raw_reason_ok and len(csv_rows) == 23,
        "production_is_true_initial_stop_close_agreement_on_provenance_v2_n": prov_v2_prod_pred_match,
        "classification_confidence_counts": dict(sorted(collections.Counter(r["classification_confidence"] for r in csv_rows).items())),
        "stop_class_v2_counts": dict(sorted(collections.Counter(r["stop_class_v2"] for r in csv_rows).items())),
        "corrected_reason_counts": dict(sorted(collections.Counter(r["corrected_reason"] for r in csv_rows).items())),
        "raw_reason_counts": dict(sorted(raw_reason_counts.items())),
        "a_corrected_reason_match_count": a_match_n,
        "a_corrected_reason_match_rate": a_match_n / len(csv_rows) if csv_rows else 0.0,
        "a_loss_engine_match_count": engine_match_n,
        "a_loss_engine_match_rate": engine_match_n / len(csv_rows) if csv_rows else 0.0,
        "net_pnl_full_sum_exact": net_sum,
        "net_pnl_full_sum_4dp": round(net_sum, 4),
        "baseline_net_4dp": -62.7701,
        "net_within_baseline_tolerance": abs(net_sum - (-62.7701)) < 1e-4,
        "column_caliber_notes": {
            "stop_move_pct": "顺向止损位置相对入场价百分比 sign*(final_stop_price-entry_price)/entry_price（正数=最终止损在入场价盈利侧，与 A final_stop_move_pct 同定义）",
            "stop_move_price_diff": "止损价相对初始止损价的顺向位移 sign*(final_stop_price-initial_stop_price)（正数=向锁利方向收紧）",
            "entry_cost_and_cost": "entry_cost=Σ平仓腿按平仓比例摊分的建仓成本份额；cost=entry_cost+Σ平仓腿 fee+Σ平仓腿 slippage（双边总成本）；net_pnl_full=gross-cost",
            "stop_provenance_and_stop_class_v2": "stop_provenance 列保留 close 腿原始 stop_provenance（无值留空字符串）；修正后受控枚举放 stop_class_v2 列，账本原 stop_class_v2 另存 ledger_stop_class_v2_raw；未知值绝不填 0。",
        },
        "provenance_v2_standard_doc": (
            "PROVENANCE_V2 仅用于 close 腿显式携带非空 stop_provenance 或 stop_class_v2 的行（本窗 19/19 重启后新仓全部满足）；"
            "非止损出场原因按业务原因归类，不被 close 腿携带的仓位当前 stop_provenance（如 POST_TP_BE）误归为保本止损。"
        ),
        "legacy_fallback_rule_doc": (
            "LEGACY_FALLBACK 用于 close 腿无 stop_provenance 且无 stop_class_v2 的 4 笔重启前历史行；回退结合完整腿 TP 减仓证据、"
            "最终止损相对入场价顺向位移与原始 reason，其中 BNB（INITIAL_STOP_HIT 但 stop_move_pct=+0.001>0 且无 TP 减仓）判为 PRE_TP_PROTECTIVE_STOP。"
        ),
        "new_positions_check": {
            "basis": "采用重启后新入场口径（entry_time >= start_ts=1798272000，即 A 的 V2_OOS_INTERIM 窗口），而非上期报告 cutoff 起的 W_new（W_new 含 2 笔重启前旧仓、n=21）；实测与 entry_time >= v2_restart_process_start_unix=1798271536 的集合完全一致",
            "entry_time_lo_start_ts": V2_START_TS,
            "entry_time_lo_restart_epoch": V2_RESTART_PROCESS_START_TS,
            "both_definitions_same_position_set": post_start_pids == post_restart_pids,
            "a_V2_OOS_INTERIM_n_reference": a_v2_interim_n,
            "n": len(post_start_pids),
            "provenance_v2_n": new_prov_v2_n,
            "legacy_fallback_n": len(new_classified) - new_prov_v2_n,
            "all_19_have_explicit_stop_provenance": all(bool((pos_map[pid]["close_row"] or {}).get("stop_provenance")) for pid in post_start_pids),
            "new_mislabel_n": len(new_mislabels),
            "new_mislabel_definition": "原始 reason=INITIAL_STOP_HIT 被校正为非真初始止损（如 PRE_TP_PROTECTIVE_STOP / PRE_TP_BE_STOP_MISLABELLED_AS_INITIAL）；不含 v1 BREAKEVEN_STOP_HIT 细化为 POST_TP_BE_STOP 的正常标签规范",
            "v1_be_label_refined_to_post_tp_count_not_mislabel": new_be_label_refined_n,
            "mislabel_position_ids": new_mislabels,
            "scope_caveat": "19/19 仅说明重启后新 schema 新仓未出现本类误标，不外推为全历史或未来永久修复。",
        },
        "bnb_mislabel_row": {
            "position_id": bnb_r["position_id"],
            "symbol": bnb_r["symbol"],
            "reason_raw": bnb_r["reason_raw"],
            "corrected_reason": bnb_r["corrected_reason"],
            "stop_class_v2": bnb_r["stop_class_v2"],
            "is_true_initial_stop": bnb_r["is_true_initial_stop"],
            "classification_confidence": bnb_r["classification_confidence"],
            "net_pnl_full_exact": bnb_r["net_pnl_full"],
            "net_pnl_full_4dp": round(bnb_r["net_pnl_full"], 4),
            "dual_track_note": bnb_r["dual_track_note"],
            "present_and_dual_track_complete": (
                bnb_r["reason_raw"] == "INITIAL_STOP_HIT"
                and bnb_r["is_true_initial_stop"] is False
                and bnb_r["corrected_reason"] != bnb_r["reason_raw"]
                and round(bnb_r["net_pnl_full"], 4) == -0.0599
            ),
        },
        "cooldown_and_circuit_input": {
            "rule": "离线校正后冷却/熔断真初始止损输入只认 is_true_initial_stop=True（即 stop_class_v2=TRUE_INITIAL_STOP），共 9 笔；其中纯 PROVENANCE_V2 7 笔与 LEGACY_FALLBACK 判出的 2 笔并列分列（若只取纯 provenance 则严格输入为 7，显式并列提供不混淆）",
            "cooldown_input_true_initial_stop_n": len(cool_rows),
            "cooldown_input_provenance_v2_true_initial_stop_n": len(cool_v2),
            "provenance_v2_only_true_initial_stop_n": len(cool_v2),
            "cooldown_input_legacy_fallback_n": len(cool_fb),
            "legacy_fallback_true_initial_stop_n": len(cool_fb),
            "legacy_fallback_rows_total_n": len(fb_all),
            "legacy_fallback_non_true_initial_rows_n": len(fb_all) - len(cool_fb),
            "legacy_fallback_all_rows_note": "4 笔 LEGACY_FALLBACK 中 NEAR、TAO 2 笔回退判为真初始止损进入 legacy fallback 冷却计数；BNB（PRE_TP_PROTECTIVE_STOP）与 UNI（Q4 非止损）不计入。",
            "by_symbol_true_initial_stop_counts": dict(sorted(by_sym_true.items())),
            "by_symbol_provenance_v2_only_true_initial_stop_counts": dict(sorted(by_sym_v2.items())),
            "by_symbol_legacy_fallback_true_initial_stop_counts": dict(sorted(by_sym_fb.items())),
            "true_initial_stop_position_ids": [r["position_id"] for r in cool_rows],
            "legacy_fallback_true_initial_stop_position_ids": [r["position_id"] for r in cool_fb],
            "a_cooldown_and_circuit_reference_descriptive": {
                "probe_direct_decisions_total": cc_a["probe_direct_decisions_total"],
                "main_paper_open_in_window_n": cc_a["main_paper_open_in_window_n"],
                "tag_total": cc_a["tag_total"],
                "summary_verdict_excerpt": cc_a["summary_verdict"][:220],
            },
            "caliber_difference_vs_a_note": (
                "① 原始 v1 标签 INITIAL_STOP_HIT 有 10 笔（含误标 BNB），生产 is_true_initial_stop_close 对无 stop_provenance 的 v1 腿按 v1 reason 回退，"
                "若直接作用于原始行会把 BNB 当止损；A 报告冷却审计按生产代码谓词重放。本离线校正经 provenance/位移修正后真初始止损为 9 笔（BNB 已剔除）。"
                "② 生产冷却时间锚点为平仓行 row.timestamp（平仓 K 线 bar 开盘时间），而账本桥接用 recorded_at（落账墙钟）；本表只输出校正后标的/计数分布，不改生产冷却参数。"
            ),
        },
    }
    summary["passed"] = bool(
        summary["reason_raw_unchanged_verified"]
        and summary["a_corrected_reason_match_count"] == 23
        and summary["net_within_baseline_tolerance"]
        and summary["new_positions_check"]["n"] == 19
        and summary["new_positions_check"]["new_mislabel_n"] == 0
        and summary["bnb_mislabel_row"]["present_and_dual_track_complete"]
    )
    return csv_rows, summary, internal_by_pid


def _fmt_csv_val(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, float):
        return repr(v)
    return str(v)


def write_reason_provenance_outputs(root, out_dir=None) -> dict:
    root = Path(root)
    out_dir = Path(out_dir) if out_dir is not None else root / "reports" / "research"
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_rows, summary, _ = compute_reason_provenance(root)
    csv_p = out_dir / "20270101_reason_provenance.csv"
    with open(csv_p, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        for r in csv_rows:
            writer.writerow({k: _fmt_csv_val(r.get(k)) for k in CSV_FIELDS})
    summary["csv_path_relative_to_root"] = str(csv_p.relative_to(root)).replace("\\", "/") if str(csv_p).startswith(str(root)) else str(csv_p)
    summary["csv_sha256"] = sha256_file(csv_p)
    json_p = out_dir / "20270101_reason_provenance.json"
    write_json_lf(json_p, summary)
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="§5.4 止损来源分层审计（离线只读，原 reason 不改写）")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[3]))
    ap.add_argument("--out-dir", default=None, help="默认 <root>/reports/research")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    out_dir = Path(args.out_dir).resolve() if args.out_dir else root / "reports" / "research"
    s = write_reason_provenance_outputs(root, out_dir=out_dir)
    print(json.dumps({
        "passed": s["passed"],
        "total_rows": s["total_rows"],
        "a_corrected_reason_match_count": s["a_corrected_reason_match_count"],
        "new_mislabel_n": s["new_positions_check"]["new_mislabel_n"],
        "out_dir": str(out_dir),
    }, ensure_ascii=False))
    return 0 if s["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
