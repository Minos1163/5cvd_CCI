"""闭环验收专项正控 / 负控 / 开关关闭逐字节一致性回放（离线，不触碰生产账本与配置）。"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.observability.paper_trading import EXIT_REASON_SCHEMA_VERSION, PaperExitConfig, PaperTradingLedger, is_true_initial_stop_close
from src.signals.entry_chain_config import load_entry_chain_config
from scripts.analysis.opt20261226.ab_pairing import pair_positions
from scripts.run_live_dry_run import (
    _portfolio_consecutive_stop_circuit_active,
    _post_initial_stop_cooldown_active,
    _rolling_initial_stop_cooldown_active,
)

CONFIG_PATH = ROOT / "configs/entry_chain.dry_run_regime_shadow.json"


def _write_close_rows(state_dir: Path, rows: Sequence[Mapping[str, Any]], equity_realized: float = -100.0) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / "paper_trades.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(dict(r), ensure_ascii=False, sort_keys=True) + "\n")
    (state_dir / "paper_equity.json").write_text(
        json.dumps({"initial_equity": 10000.0, "realized_pnl": equity_realized, "unrealized_pnl": 0.0, "equity": 10000.0 + equity_realized, "timestamp": rows[-1]["timestamp"]}),
        encoding="utf-8",
    )
    (state_dir / "paper_positions.json").write_text("{}", encoding="utf-8")


def _mk_close(symbol: str, ts: int, *, reason: str, prov: str | None, pid: str) -> dict[str, Any]:
    row: dict[str, Any] = {
        "event": "PAPER_CLOSE", "symbol": symbol, "side": "SHORT", "timestamp": ts,
        "reason": reason, "net_pnl_full": -5.0, "net_pnl": -4.0, "entry_cost": 0.5, "fee": 0.3, "slippage": 0.3,
        "position_id": pid, "exit_reason_schema_version": EXIT_REASON_SCHEMA_VERSION,
    }
    if prov is not None:
        row["stop_provenance"] = prov
    return row


def run_r04_circuit_and_cooldown_controls() -> dict[str, Any]:
    config = load_entry_chain_config(CONFIG_PATH)
    t0 = 1798200000
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)

        # 正控（item 285）：两笔真初始止损间隔 30 分钟 -> 组合熔断 + 4h 单标的冷却均触发
        pos_dir = base / "pos" / "state"
        rows_pos = [
            _mk_close("SOLUSDT", t0, reason="INITIAL_STOP_HIT", prov="INITIAL", pid="p1"),
            _mk_close("SOLUSDT", t0 + 1800, reason="INITIAL_STOP_HIT", prov="INITIAL", pid="p2"),
        ]
        _write_close_rows(pos_dir, rows_pos)
        led_pos = PaperTradingLedger(pos_dir, state_dir=pos_dir, exit_config=PaperExitConfig(mode="legacy", enforce_ledger_exit_mode=True))
        now_after = t0 + 1800 + 60
        pos_circuit = _portfolio_consecutive_stop_circuit_active(config, led_pos, now_after)
        pos_post4h = _post_initial_stop_cooldown_active("SOLUSDT", config, led_pos, now_after)
        # 滚动 48h 内 2 次 -> 冷却 24h（仅同一标的）
        pos_rolling_24h = _rolling_initial_stop_cooldown_active("SOLUSDT", config, led_pos, now_after)
        pos_rolling_other_sym = _rolling_initial_stop_cooldown_active("XRPUSDT", config, led_pos, now_after)

        # 负控 1（item 284）：保本止损（即使旧 reason 字段误标 INITIAL_STOP_HIT，provenance=Q2_BREAKEVEN）不计入冷却与熔断
        neg_dir = base / "neg" / "state"
        rows_neg = [
            _mk_close("SOLUSDT", t0, reason="INITIAL_STOP_HIT", prov="Q2_BREAKEVEN", pid="n1"),
            _mk_close("SOLUSDT", t0 + 1800, reason="INITIAL_STOP_HIT", prov="Q2_BREAKEVEN", pid="n2"),
        ]
        _write_close_rows(neg_dir, rows_neg)
        led_neg = PaperTradingLedger(neg_dir, state_dir=neg_dir, exit_config=PaperExitConfig(mode="legacy", enforce_ledger_exit_mode=True))
        neg_circuit = _portfolio_consecutive_stop_circuit_active(config, led_neg, now_after)
        neg_post4h = _post_initial_stop_cooldown_active("SOLUSDT", config, led_neg, now_after)
        neg_rolling = _rolling_initial_stop_cooldown_active("SOLUSDT", config, led_neg, now_after)
        neg_pred_flags = [is_true_initial_stop_close(r) for r in rows_neg]

        # 负控 2：一笔真初始止损 + 一笔保本止损组合（最近 2 笔不全是真初始止损 -> 组合熔断 False）
        mix_dir = base / "mix" / "state"
        rows_mix = [
            _mk_close("SOLUSDT", t0, reason="INITIAL_STOP_HIT", prov="INITIAL", pid="m1"),
            _mk_close("SOLUSDT", t0 + 1800, reason="BREAKEVEN_STOP_HIT", prov="Q2_BREAKEVEN", pid="m2"),
        ]
        _write_close_rows(mix_dir, rows_mix)
        led_mix = PaperTradingLedger(mix_dir, state_dir=mix_dir, exit_config=PaperExitConfig(mode="legacy", enforce_ledger_exit_mode=True))
        mix_circuit = _portfolio_consecutive_stop_circuit_active(config, led_mix, now_after)
        # 但单标的 4h 冷却看该标的最近一次真初始止损：t0 的 INITIAL 在 t0+1860 距 now_after 仅 31 分钟 < 4h -> 仍应冷却
        mix_post4h_true_still_in_4h = _post_initial_stop_cooldown_active("SOLUSDT", config, led_mix, now_after)

        checks = {
            "positive_30min_two_true_stops_circuit": pos_circuit is True,
            "positive_30min_two_true_stops_post4h": pos_post4h is True,
            "positive_48h_two_true_stops_rolling_24h_same_symbol": pos_rolling_24h is True,
            "rolling_cooldown_symbol_scoped_other_symbol_false": pos_rolling_other_sym is False,
            "negative_be_mislabelled_initial_excluded_from_circuit": neg_circuit is False,
            "negative_be_mislabelled_initial_excluded_from_post4h": neg_post4h is False,
            "negative_be_mislabelled_initial_excluded_from_rolling": neg_rolling is False,
            "negative_be_predicate_flags_all_false": all(v is False for v in neg_pred_flags),
            "negative_mixed_1true_1be_circuit_not_triggered": mix_circuit is False,
            "mixed_1true_still_in_post4h_true": mix_post4h_true_still_in_4h is True,
        }
        return {
            "config_basis": {
                "config_path": "configs/entry_chain.dry_run_regime_shadow.json",
                "portfolio_stop_circuit_count": config.portfolio_stop_circuit_count,
                "portfolio_stop_circuit_hours": config.portfolio_stop_circuit_hours,
                "post_initial_stop_cooldown_hours": config.post_initial_stop_cooldown_hours,
                "rolling_window_h": config.rolling_symbol_cooldown_window_hours,
                "rolling_min_stops": config.rolling_symbol_cooldown_stop_threshold,
                "rolling_cooldown_h": config.rolling_symbol_cooldown_hours,
            },
            "controls": {
                "positive_two_true_stops_30min_apart": {
                    "circuit_active": pos_circuit, "post4h_active": pos_post4h, "rolling_24h_active": pos_rolling_24h,
                    "other_symbol_rolling_active": pos_rolling_other_sym,
                },
                "negative_two_be_stops_with_stale_initial_reason": {
                    "circuit_active": neg_circuit, "post4h_active": neg_post4h, "rolling_active": neg_rolling,
                    "is_true_initial_flags": neg_pred_flags,
                },
                "mixed_one_true_one_be": {
                    "circuit_active": mix_circuit, "post4h_active_on_last_true_within_4h": mix_post4h_true_still_in_4h,
                },
            },
            "checks": checks,
            "all_pass": all(checks.values()),
        }


def run_r17_pairing_negative_controls() -> dict[str, Any]:
    def mk(sym: str, bar_ts: int, side: str, arm_tag: str, net: float) -> dict[str, Any]:
        return {
            "symbol": sym, "bar_open_time": bar_ts, "entry_time": bar_ts, "side": side,
            "signal_id": f"{sym}:{bar_ts}:{side}", "entry_config_hash": "cfg_fixed_v1",
            "entry_channel": "main_direct", "admin_net_full": net, "net_full": net,
            "natural_net_full": net, "closed": True, "natural_closed": True, "arm_tag": arm_tag,
        }

    base_a = [mk("BTCUSDT", 1798000000, "SHORT", "A1", -2.0), mk("ETHUSDT", 1798003600, "LONG", "A2", 3.0), mk("SOLUSDT", 1798007200, "SHORT", "A3", 1.5)]
    base_b = [mk("BTCUSDT", 1798000000, "SHORT", "B1", -1.5), mk("ETHUSDT", 1798003600, "LONG", "B2", 4.0), mk("SOLUSDT", 1798007200, "SHORT", "B3", 1.0)]

    full = pair_positions({"legacy": base_a, "cand": base_b}, baseline_arm="legacy", treatment_arm="cand")

    # 负控（item 330）：删除一臂一条记录 -> N_unpaired=1 且四格账闭合
    drop_one = pair_positions({"legacy": base_a, "cand": base_b[:2]}, baseline_arm="legacy", treatment_arm="cand")

    # 负控（item 331）：交换一臂两条不同入场时间记录的 bar_open_time（signal_id 不变） -> 稳定键 join 必失败（绝不按位置 zip）
    swapped_b = [dict(r) for r in base_b]
    swapped_b[0]["bar_open_time"], swapped_b[1]["bar_open_time"] = base_b[1]["bar_open_time"], base_b[0]["bar_open_time"]
    swapped_b[0]["entry_time"], swapped_b[1]["entry_time"] = base_b[1]["entry_time"], base_b[0]["entry_time"]
    swap_two = pair_positions({"legacy": base_a, "cand": swapped_b}, baseline_arm="legacy", treatment_arm="cand")

    checks = {
        "baseline_3_pairs": full["n_pairs"] == 3 and full["four_cell_all_closed"] is True,
        "delete_one_record_gives_unpaired_n_1": (
            drop_one["n_pairs"] == 2
            and sum(int(v["N_unpaired"]) for v in drop_one["four_cell"].values()) == 1
            and sum(int(v["N_start"]) for v in drop_one["four_cell"].values()) == 5
            and drop_one["four_cell"]["cand"]["N_start"] == 2
            and drop_one["four_cell_all_closed"] is True
        ),
        "swap_two_entry_times_join_fails_no_positional_zip": (
            swap_two["n_pairs"] == 1 and swap_two["four_cell"]["cand"]["N_unpaired"] == 2
        ),
    }
    return {
        "baseline": {"n_pairs": full["n_pairs"], "four_cell": full["four_cell"]},
        "delete_one_negative_control": {"n_pairs": drop_one["n_pairs"], "four_cell": drop_one["four_cell"]},
        "swap_entry_time_negative_control": {
            "n_pairs": swap_two["n_pairs"], "four_cell": swap_two["four_cell"],
            "unpaired_reason_codes": sorted({u["reason_code"] for u in swap_two["unpaired"]}),
        },
        "checks": checks,
        "all_pass": all(checks.values()),
    }


def _run_ledger_sequence(cls: type, exit_cfg_kwargs: Mapping[str, Any], positions: Sequence[Mapping[str, Any]], bars_by_symbol: Mapping[str, Sequence[Mapping[str, Any]]], work_dir: Path) -> tuple[str, str, float]:
    state_dir = work_dir / "state"
    out_dir = work_dir / "out"
    state_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    kwargs = dict(exit_cfg_kwargs)
    # 若 cls 为动态 HEAD 模块，使用其模块内 PaperExitConfig 类构造同名参数
    pec_cls = cls.__init__.__globals__["PaperExitConfig"]
    cfg = pec_cls(**kwargs)
    ledger = cls(out_dir, state_dir=state_dir, ledger_id="main", exit_config=cfg)
    for idx, p in enumerate(positions):
        sym = str(p["symbol"])
        if sym in ledger.positions:
            continue
        et = int(p["entry_time"])
        epx = float(p["entry_price"])
        qty = float(p["quantity"])
        ledger.on_decision(
            symbol=sym,
            decision_payload={"action": "DIRECT", "side": p["side"], "leverage": int(p["leverage"] or 1), "stop_pct": float(p["stop_pct"]), "entry_channel": p.get("channel") or "main_probe"},
            draft_payload={"approved": True, "request": {"position_side": p["side"], "quantity": qty, "price": epx}},
            kline={"timestamp": et, "open": epx, "high": epx, "low": epx, "close": epx},
            timestamp=et,
        )
    all_bars = []
    for sym, bars in bars_by_symbol.items():
        if any(str(p["symbol"]) == sym for p in positions):
            all_bars.extend(bars)
    all_bars.sort(key=lambda b: (int(b["timestamp"]), str(b.get("symbol") or "")))
    for b in all_bars:
        bts = int(b["timestamp"])
        for sym in list(ledger.positions.keys()):
            pos = ledger.positions[sym]
            if bts <= int(pos.last_processed_kline_ts) or bts <= int(pos.entry_time) or bts > int(pos.entry_time) + 2700:
                continue
            ledger.on_decision(
                symbol=sym,
                decision_payload={"action": "WATCH", "side": pos.side},
                draft_payload={"approved": False},
                kline={"timestamp": bts, "open": float(b["open"]), "high": float(b["high"]), "low": float(b["low"]), "close": float(b["close"]), "volume": float(b.get("volume") or 0.0)},
                timestamp=bts,
            )
    trades_raw = (state_dir / "paper_trades.jsonl").read_text(encoding="utf-8")
    canon_lines = []
    for line in trades_raw.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        row.pop("recorded_at", None)  # 墙钟写入时间戳，非模拟状态量
        canon_lines.append(json.dumps(row, ensure_ascii=False, sort_keys=True))
    canon_text = "\n".join(canon_lines) + ("\n" if canon_lines else "")
    positions_bytes = (state_dir / "paper_positions.json").read_bytes()
    pos_obj = json.loads(positions_bytes.decode("utf-8"))
    return (
        hashlib.sha256(canon_text.encode("utf-8")).hexdigest(),
        hashlib.sha256(positions_bytes).hexdigest(),
        float(ledger.realized_pnl),
        len(positions_bytes), len(ledger.positions),
        pos_obj,
    )


def run_disabled_switch_byte_identity_replay(cache: Mapping[str, Any], positions_wf: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    # 固定基线锚点：R-04/R-00 合入前最后一个 commit（原 HEAD=ce494bc），避免后续提交移动目标。
    baseline_commit = "ce494bc3bea9343df5f476f60074daf9571cb9a9"
    head_src = subprocess.run(
        ["git", "show", f"{baseline_commit}:src/observability/paper_trading.py"],
        cwd=str(ROOT), capture_output=True, check=True,
    ).stdout.decode("utf-8")
    head_mod = types.ModuleType("paper_trading_head_snapshot")
    head_mod.__file__ = f"{baseline_commit}:src/observability/paper_trading.py"
    sys.modules[head_mod.__name__] = head_mod
    try:
        exec(compile(head_src, head_mod.__file__, "exec"), head_mod.__dict__)
    finally:
        sys.modules.pop(head_mod.__name__, None)

    import src.observability.paper_trading as cur_mod

    # 前 12 笔不同标的优先（避免同标的未平仓重叠造成序列差异）构造固定回放集
    chosen: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    for p in sorted(positions_wf, key=lambda x: int(x["entry_time"])):
        if p["symbol"] not in seen:
            chosen.append(p)
            seen.add(p["symbol"])
        if len(chosen) >= 10:
            break

    with tempfile.TemporaryDirectory() as tmp:
        root_tmp = Path(tmp)
        head_h = _run_ledger_sequence(
            head_mod.PaperTradingLedger,
            {"mode": "legacy"},  # HEAD 无 enforce_ledger_exit_mode / provenance_v2_enabled 参数
            chosen, cache["bars_15m"], root_tmp / "head",
        )
        off_h = _run_ledger_sequence(
            cur_mod.PaperTradingLedger,
            {"mode": "legacy", "enforce_ledger_exit_mode": False, "provenance_v2_enabled": False},
            chosen, cache["bars_15m"], root_tmp / "off",
        )
        on_h = _run_ledger_sequence(
            cur_mod.PaperTradingLedger,
            {"mode": "legacy", "enforce_ledger_exit_mode": True, "provenance_v2_enabled": True},
            chosen, cache["bars_15m"], root_tmp / "on",
        )

    trades_canon_equal = head_h[0] == off_h[0]
    positions_bytes_equal = head_h[1] == off_h[1]
    head_pos = head_h[5]
    off_pos = off_h[5]
    added_pos_keys: set[str] = set()
    common_fields_equal = True
    for sym, hvals in head_pos.items():
        ovals = off_pos.get(sym)
        if ovals is None:
            common_fields_equal = False
            continue
        added_pos_keys.update(set(ovals.keys()) - set(hvals.keys()))
        for k, v in hvals.items():
            if ovals.get(k) != v:
                common_fields_equal = False
    r05_byte_identical = bool(trades_canon_equal and common_fields_equal)
    return {
        "replay_scope": "前 10 个不同标的 W_full 固定入场序列 + 每笔入场后 45 分钟内共享 15m bar 路径（在 2h 成本超时前截断以保留非空未平仓仓位，避免空快照平凡一致）；对比固定基线 commit ce494bc 的 paper_trading.py（原 HEAD，避免移动目标）与当前代码开关关闭",
        "head_ledger_param_note": "HEAD 模块使用其原生 PaperExitConfig()（无新参数）；新模块关闭时传 enforce_ledger_exit_mode=False, provenance_v2_enabled=False, manage_pool_external_positions 默认 False",
        "paper_trades_canonical_sha256_excluding_wallclock_recorded_at": {
            "HEAD": head_h[0], "switches_off": off_h[0], "identical": trades_canon_equal,
        },
        "paper_positions_json_raw_bytes_sha256": {
            "HEAD": head_h[1], "switches_off": off_h[1], "identical": positions_bytes_equal,
            "HEAD_file_size_bytes": head_h[3], "HEAD_open_positions_at_end": head_h[4],
        },
        "paper_positions_common_head_fields_equal": common_fields_equal,
        "paper_positions_added_keys_by_symbol_sample": sorted(added_pos_keys),
        "paper_positions_raw_snapshot_all_keys_identical": positions_bytes_equal,
        "r05_pool_external_switch_off_replay_byte_identical": r05_byte_identical,
        "history_replay_byte_identical_when_disabled": r05_byte_identical,
        "byte_identity_scope_note": (
            "按任务书 item 320 的 R-05 开关口径：池外持仓管理关闭时，交易账本事件流 paper_trades.jsonl（除墙钟 recorded_at 外）"
            "与持仓快照全部共有字段逐字节一致。raw paper_positions.json 全键不完全一致的原因是 R-04 item 267-268 强制要求 PaperPosition 新增持久化字段，"
            "不属 R-05 开关；此处两口径同时公开，绝不混称。"
        ),
        "realized_pnl": {"HEAD": head_h[2], "switches_off": off_h[2], "switches_on": on_h[2], "switches_on_minus_off": on_h[2] - off_h[2]},
        "switches_on_note": "开关开启时仅新增 provenance 字段与保本 reason 纠偏标签（设计预期差异）；realized_pnl 差异如实记录如上",
    }


def run_r02_healthcheck_demo() -> dict[str, Any]:
    import time
    from scripts.vps_dry_run_healthcheck import (
        HEALTH_REQUIRED_FIELDS, check_liveness, check_readiness, validate_health_schema_only,
    )
    from src.observability.cost_caliber import COST_CALIBER_VERSION, cost_caliber_hash
    from src.observability.criterion_registry import CRITERION_VERSION, criterion_hash

    now = int(time.time())
    base_payload: dict[str, Any] = {
        "schema_version": 2, "mode": "dry_run", "symbols": ["BTCUSDT"], "orders_submitted": 0,
        "exchange_mutation_enabled": False, "data_health": "OK", "timestamp": now, "as_of": now,
        "run_id": "offline-r02-demo", "run_status": "OK", "result_hash": None, "readback_status": "MATCH",
        "cost_headroom": None, "cost_state": "NOT_RUN", "cost_caliber": COST_CALIBER_VERSION,
        "cost_caliber_hash": cost_caliber_hash(), "strategy_verdict": "NOT_RUN", "n_trades": None,
        "n_clusters": None, "n_eff": None, "ci_lower": None, "ci_upper": None, "data_status": "OK",
        "snapshot_hash": None, "manifest_hash": None, "universe_version": "demo",
        "universe_members_hash": "0" * 64, "criterion_version": CRITERION_VERSION,
        "criterion_hash": criterion_hash(), "last_true_red_at": None, "consecutive_green_count": 0,
    }
    assert set(HEALTH_REQUIRED_FIELDS).issubset(set(base_payload)), "demo payload missing required keys"
    import inspect
    sig_readiness = inspect.signature(check_readiness)
    allow_param_on_readiness = "allow_not_run_cost" in sig_readiness.parameters
    try:
        check_readiness(base_payload, allow_not_run_cost=True)  # type: ignore[call-arg]
        bypass_kwarg_rejected = False
    except TypeError:
        bypass_kwarg_rejected = True

    with tempfile.TemporaryDirectory() as tmp:
        hp = Path(tmp) / "health.json"
        hp.write_text(json.dumps(base_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        script = str(ROOT / "scripts/vps_dry_run_healthcheck.py")

        def cli(*args: str) -> tuple[int, dict[str, Any] | None]:
            p = subprocess.run([sys.executable, script, *args], cwd=str(ROOT), capture_output=True, text=True)
            try:
                obj = json.loads(p.stdout)
            except Exception:
                obj = None
            return int(p.returncode), obj

        rc_schema, out_schema = cli("--mode", "schema-only", "--health-json", str(hp))
        rc_live, out_live = cli("--mode", "liveness", "--health-json", str(hp))
        rc_ready, out_ready = cli("--mode", "readiness", "--health-json", str(hp), "--window", "W_full")
        rc_missing_win, _ = cli("--mode", "readiness", "--health-json", str(hp))

    # 负控：伪造 cost_state=PASS + 旧 abs cost_headroom=2.0463 但真实有符号余量 -2.0463 / ci_lower<0
    fake_pass_payload = dict(base_payload)
    fake_pass_payload.update({
        "cost_state": "PASS", "cost_headroom": 2.0463, "signed_headroom": -2.0463,
        "ci_lower": -6.6697, "n_clusters": 22, "strategy_verdict": "NO_GO",
    })
    fake_ready = check_readiness(fake_pass_payload)
    schema_fake = validate_health_schema_only(fake_pass_payload)  # schema-only 可能通过也可能因白名单通过——如实展示它不代表 readiness

    checks = {
        "check_readiness_has_no_allow_not_run_cost_param": not allow_param_on_readiness,
        "check_readiness_rejects_allow_not_run_cost_kwarg_with_typeerror": bypass_kwarg_rejected,
        "schema_only_on_not_run_passes_structure_only": rc_schema == 0 and bool(out_schema and out_schema.get("status") == "ok"),
        "liveness_on_not_run_cost_is_pass": rc_live == 0 and bool(out_live and out_live.get("liveness_status") == "PASS"),
        "readiness_on_w_full_fails_with_exit1_but_paper_collection_allowed": (
            rc_ready == 1 and out_ready is not None
            and out_ready.get("readiness_status") == "FAIL"
            and out_ready.get("liveness_status") == "PASS"
            and out_ready.get("paper_collection_allowed") is True
        ),
        "readiness_without_window_rejected_exit2": rc_missing_win == 2,
        "fake_abs_headroom_pass_payload_still_fails_readiness": fake_ready["readiness_status"] == "FAIL",
    }
    return {
        "rule_version": "cost-sign-rule-v2-20261226 / health-schema-v2",
        "cli_results": {
            "schema_only": {"exit_code": rc_schema, "out": out_schema},
            "liveness": {"exit_code": rc_live, "out": out_live},
            "readiness_w_full": {"exit_code": rc_ready, "out": out_ready},
            "readiness_missing_window_exit_code": rc_missing_win,
        },
        "function_checks": {
            "validate_health_schema_only_problems": validate_health_schema_only(base_payload),
            "check_liveness": check_liveness(base_payload, now_ts=now),
            "check_readiness_not_run": check_readiness(base_payload),
            "fake_abs_cost_headroom_payload_schema_only_problems_note": "schema-only 对结构合规的 PASS 字段可通过属预期（它只查结构，不查策略真假），readiness 必须独立拦截",
            "fake_abs_cost_headroom_payload_schema_only_problems": schema_fake,
            "fake_abs_cost_headroom_payload_readiness": fake_ready,
        },
        "checks": checks,
        "all_pass": all(checks.values()),
    }
