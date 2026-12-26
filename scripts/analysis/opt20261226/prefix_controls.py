"""2026-12-26 修改前负控证明（在 HEAD 代码上证明负控确实能红，满足任务书 item 551 / 594）。

所有 HEAD 模块均通过 `git show HEAD:<path>` 读入内存独立 exec（或 AST 抽取单函数），
绝不修改工作树文件，也不触碰生产账本或配置。
"""
from __future__ import annotations

import ast
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from scripts.analysis.opt20261226.offline_studies import ROOT, W0, CUTOFF, enrich_positions, load_main_ledger_positions
from scripts.analysis.stat_tools import block_bootstrap


def _git_show(path: str) -> str:
    return subprocess.run(
        ["git", "show", f"HEAD:{path}"], cwd=str(ROOT), capture_output=True, check=True
    ).stdout.decode("utf-8")


def _exec_module(name: str, src: str) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.__file__ = f"HEAD:{name}"
    sys.modules[name] = mod
    try:
        exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    finally:
        sys.modules.pop(name, None)
    return mod


def _extract_functions_from_source(src: str, fn_names: set[str], globals_dict: dict[str, Any]) -> dict[str, Any]:
    tree = ast.parse(src)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in fn_names]
    mod_ast = ast.Module(body=nodes, type_ignores=[])
    ns = dict(globals_dict)
    exec(compile(ast.fix_missing_locations(mod_ast), "<ast_extract>", "exec"), ns)
    return {k: ns[k] for k in fn_names if k in ns}


def run_prefix_negative_controls() -> dict[str, Any]:
    results: dict[str, Any] = {}

    # 1. R-01：HEAD cost_headroom abs(mean)/cost 把全负 CI 负期望判 PASS
    head_ch_src = _git_show("scripts/analysis/cost_headroom.py")
    head_ch = _exec_module("cost_headroom_head_snapshot", head_ch_src)
    all_pos, legs_by_pid, _ = load_main_ledger_positions()
    all_en = enrich_positions(all_pos, legs_by_pid)
    wf = [p for p in all_en if p["closed"] and W0 <= p["entry_time"] <= CUTOFF]
    nets = [float(p["net_full"]) for p in wf]
    costs = [float(p["fees"]) for p in wf]
    mean_net, mean_cost = sum(nets) / len(nets), sum(costs) / len(costs)
    blocks = [f"{p['symbol']}|{p['entry_utc_day']}" for p in wf]
    b4000 = block_bootstrap(nets, blocks, n_boot=4000, seed=42)["mean"]
    old_out = head_ch.classify_cost_headroom(
        expectancy_point=mean_net, ci_low=b4000["ci_low"], ci_high=b4000["ci_high"],
        cost_per_trade=mean_cost, n_positions=len(nets), n_blocks=len(set(blocks)),
    )
    from scripts.analysis.cost_headroom import classify_cost_headroom as new_classify
    from scripts.analysis.opt20261226.offline_studies import cluster_mde_and_n_eff
    mde, _ = cluster_mde_and_n_eff(nets, blocks)
    new_out = new_classify(
        expectancy_point=mean_net, ci_low=b4000["ci_low"], ci_high=b4000["ci_high"],
        cost_per_trade=mean_cost, n_positions=len(nets), n_blocks=len(set(blocks)),
        mde=mde, target_effect=1.4048,
    )
    results["R01_abs_bug_on_HEAD"] = {
        "input": {"expectancy_point": mean_net, "ci95_n_boot_4000_seed_42": [b4000["ci_low"], b4000["ci_high"]], "cost_per_trade": mean_cost, "n_blocks": len(set(blocks))},
        "head_output": old_out,
        "current_v2_output": new_out,
        "negative_control_red_on_HEAD": bool(old_out.get("passes") is True and old_out.get("status") == "PASS"),
        "fixed_on_current": bool(new_out.get("passes") is False and new_out.get("status") == "NEGATIVE_EXPECTANCY"),
        "head_code_evidence": "HEAD:scripts/analysis/cost_headroom.py:103 headroom = abs(float(expectancy_point)) / float(cost_per_trade)；:117 n_blocks < 2（非 10）",
    }

    # 2. R-00 / R-17：HEAD decision_payload["exit_mode"] 直接覆盖账本 exit_config.mode
    head_pt_src = _git_show("src/observability/paper_trading.py")
    head_pt = _exec_module("paper_trading_head_prefix_nc", head_pt_src)
    import src.observability.paper_trading as cur_pt

    def _open_with_payload_exit_mode(mod: types.ModuleType, enforce_kw: dict[str, Any]) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            out_d, state_d = Path(tmp) / "out", Path(tmp) / "state"
            out_d.mkdir(parents=True)
            state_d.mkdir(parents=True)
            pec = mod.PaperExitConfig(mode="legacy", **enforce_kw)
            ledger = mod.PaperTradingLedger(out_d, state_dir=state_d, ledger_id="probe", exit_config=pec)
            ledger.on_decision(
                symbol="TESTUSDT",
                decision_payload={"action": "DIRECT", "side": "LONG", "leverage": 4, "stop_pct": 0.01, "exit_mode": "trend_capture", "entry_channel": "main_probe"},
                draft_payload={"approved": True, "request": {"position_side": "LONG", "quantity": 10.0, "price": 50.0}},
                kline={"timestamp": 1797700000, "open": 50.0, "high": 50.0, "low": 50.0, "close": 50.0},
                timestamp=1797700000,
            )
            return str(ledger.positions["TESTUSDT"].exit_mode)

    head_mode = _open_with_payload_exit_mode(head_pt, {})
    cur_mode = _open_with_payload_exit_mode(cur_pt, {"enforce_ledger_exit_mode": True, "provenance_v2_enabled": True})
    results["R00_R17_exit_mode_payload_override"] = {
        "fixture": "exit_config.mode='legacy'，decision_payload.exit_mode='trend_capture'",
        "HEAD_position_exit_mode": head_mode,
        "current_enforce_ledger_exit_mode_true_position_exit_mode": cur_mode,
        "negative_control_red_on_HEAD": head_mode == "trend_capture",
        "fixed_on_current": cur_mode == "legacy",
        "head_code_evidence": "HEAD:src/observability/paper_trading.py:280 exit_mode=str(decision_payload.get(\"exit_mode\") or self.exit_config.mode)",
        "also_covered_by": "run_live_dry_run.effective_paper_exit_mode 恒返回 config.paper_exit_mode，main/scout/AB 三账本均 enforce_ledger_exit_mode=True",
    }

    # 3. R-00 item 217-218：HEAD paper_ab_closed_stats 只算 PAPER_CLOSE 丢弃 REDUCE 腿
    head_rld_src = _git_show("scripts/run_live_dry_run.py")
    head_stats_fn = _extract_functions_from_source(
        head_rld_src, {"paper_ab_closed_stats"}, {"Any": Any, "Mapping": Any}
    )["paper_ab_closed_stats"]
    from scripts.run_live_dry_run import paper_ab_closed_stats as cur_stats_fn
    rows = [
        {"event": "PAPER_REDUCE", "position_id": "P1", "net_pnl_full": 10.0, "entry_channel": "main_probe"},
        {"event": "PAPER_REDUCE", "position_id": "P1", "net_pnl_full": 8.0, "entry_channel": "main_probe"},
        {"event": "PAPER_CLOSE", "position_id": "P1", "net_pnl_full": -2.0, "entry_channel": "main_probe"},
    ]
    fake_ledger = SimpleNamespace(trade_events=lambda: rows)
    old_st = head_stats_fn(fake_ledger)
    new_st = cur_stats_fn(fake_ledger)
    results["R00_closed_stats_close_only_on_HEAD"] = {
        "fixture": "同一持仓 REDUCE +10、REDUCE +8、CLOSE -2，整仓应为 +16（item 218）",
        "HEAD_realized_pnl": old_st.get("realized_pnl"),
        "current_realized_pnl": new_st.get("realized_pnl"),
        "negative_control_red_on_HEAD": abs(float(old_st.get("realized_pnl")) - (-2.0)) < 1e-9,
        "fixed_on_current": abs(float(new_st.get("realized_pnl")) - 16.0) < 1e-9,
        "head_code_evidence": "HEAD:scripts/run_live_dry_run.py paper_ab_closed_stats 仅过滤 event == 'PAPER_CLOSE'",
    }

    # 4. R-04：未触发 TP 的早保本止损收紧后被打，HEAD 仅凭 tp_consumed 为空误标 INITIAL_STOP_HIT
    def _run_early_be_close(mod: types.ModuleType, prov_v2: bool) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            out_d, state_d = Path(tmp) / "out", Path(tmp) / "state"
            out_d.mkdir(parents=True)
            state_d.mkdir(parents=True)
            pec_kw: dict[str, Any] = {"mode": "legacy", "early_breakeven_enabled": True, "early_breakeven_trigger_r": 1.0}
            if prov_v2:
                pec_kw["provenance_v2_enabled"] = True
            pec = mod.PaperExitConfig(**pec_kw)
            ledger = mod.PaperTradingLedger(out_d, state_dir=state_d, ledger_id="probe", exit_config=pec)
            ledger.on_decision(
                symbol="BEUSDT",
                decision_payload={"action": "DIRECT", "side": "LONG", "leverage": 4, "stop_pct": 0.02, "entry_channel": "main_probe"},
                draft_payload={"approved": True, "request": {"position_side": "LONG", "quantity": 10.0, "price": 100.0}},
                kline={"timestamp": 1797700000, "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
                timestamp=1797700000,
            )
            for bts, hi, lo, cl in [(1797700900, 102.2, 100.0, 102.1), (1797701800, 102.0, 100.0, 100.5)]:
                ledger.on_decision(
                    symbol="BEUSDT",
                    decision_payload={"action": "WATCH", "side": "LONG"},
                    draft_payload={"approved": False},
                    kline={"timestamp": bts, "open": cl, "high": hi, "low": lo, "close": cl},
                    timestamp=bts,
                )
            lines = [json.loads(x) for x in (state_d / "paper_trades.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
            closes = [r for r in lines if r.get("event") == "PAPER_CLOSE"]
            return closes[0] if closes else {}

    import json
    head_close = _run_early_be_close(head_pt, False)
    cur_close = _run_early_be_close(cur_pt, True)
    results["R04_breakeven_mislabel_on_HEAD"] = {
        "fixture": "LONG entry=100 stop_pct=0.02 初始止损98；bar1 high=102.2（>1R 保本触发、<1.2R TP1）将止损移至 BE≈100.1；bar2 回落至 100.0 打止损，全程未触发 TP（tp_consumed=[]）",
        "HEAD_close_row": {k: head_close.get(k) for k in ("reason", "price", "stop_price", "stop_provenance", "stop_class_v2")},
        "current_close_row": {k: cur_close.get(k) for k in ("reason", "price", "stop_price", "stop_provenance", "stop_class_v2", "exit_reason_schema_version")},
        "HEAD_has_is_true_initial_stop_close": hasattr(head_pt, "is_true_initial_stop_close"),
        "current_is_true_initial_stop_close": bool(cur_pt.is_true_initial_stop_close(cur_close)),
        "negative_control_red_on_HEAD": head_close.get("reason") == "INITIAL_STOP_HIT" and not hasattr(head_pt, "is_true_initial_stop_close"),
        "fixed_on_current": cur_close.get("reason") != "INITIAL_STOP_HIT" and cur_pt.is_true_initial_stop_close(cur_close) is False,
        "head_code_evidence": "HEAD:src/observability/paper_trading.py:1035-1036 _stop_exit_reason = BREAKEVEN_STOP_HIT if position.tp_consumed else INITIAL_STOP_HIT；当前 paper_trading.py:480-484 provenance_v2_enabled 时按 stop_provenance=='INITIAL' 判定并写 stop_class_v2/stop_provenance/stop_history",
    }

    # 5. R-05：HEAD 无池外持仓管理函数（脱管根因）
    head_tree = ast.parse(head_rld_src)
    cur_tree = ast.parse(Path(cur_pt.__file__).read_text(encoding="utf-8"))  # placeholder replaced below
    cur_rld_tree = ast.parse(Path("scripts/run_live_dry_run.py").read_text(encoding="utf-8"))
    head_fns = {n.name for n in ast.walk(head_tree) if isinstance(n, ast.FunctionDef)}
    cur_fns = {n.name for n in ast.walk(cur_rld_tree) if isinstance(n, ast.FunctionDef)}
    results["R05_pool_external_manager_absent_on_HEAD"] = {
        "HEAD_has_update_pool_external_positions": "update_pool_external_positions" in head_fns,
        "current_has_update_pool_external_positions": "update_pool_external_positions" in cur_fns,
        "negative_control_red_on_HEAD": "update_pool_external_positions" not in head_fns,
        "fixed_on_current": "update_pool_external_positions" in cur_fns,
    }

    results["all_prefix_negative_controls_red_and_fixed"] = all(
        bool(v.get("negative_control_red_on_HEAD") and v.get("fixed_on_current"))
        for k, v in results.items() if isinstance(v, dict) and "negative_control_red_on_HEAD" in v
    )
    return results
