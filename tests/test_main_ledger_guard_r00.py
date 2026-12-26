"""R-00 主账本 exit_mode 锁定、R-04 真初始止损冷却口径、R-05 池外持仓管理与全腿 AB 统计测试。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from scripts.run_live_dry_run import (
    MAIN_LEDGER_EXIT_MODE_GUARD,
    _post_initial_stop_cooldown_active,
    effective_paper_exit_mode,
    paper_ab_closed_stats,
    paper_exit_config,
    update_pool_external_positions,
    write_health,
)
from src.observability.paper_trading import PaperExitConfig, PaperTradingLedger
from src.signals.entry_chain_config import EntryChainConfig


def _open(ledger: PaperTradingLedger, symbol: str, ts: int = 1000) -> None:
    ledger.on_decision(
        symbol=symbol,
        decision_payload={"action": "DIRECT", "side": "LONG", "leverage": 2, "entry_context": {"atr_pct": 0.01}},
        draft_payload={"approved": True, "request": {"position_side": "LONG", "quantity": 1.0, "price": 100.0}},
        kline={"timestamp": ts, "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0},
        timestamp=ts,
    )


def _close_row(pid: str, event: str, pnl: float, ts: int, channel: str = "main_direct") -> dict:
    return {
        "position_id": pid,
        "event": event,
        "symbol": "AAAUSDT",
        "net_pnl_full": pnl,
        "timestamp": ts,
        "entry_channel": channel,
        "reason": "MAX_HOLD_EXIT",
    }


def test_effective_exit_mode_ignores_forged_override_over_10_rounds_and_config_positive_control(tmp_path):
    config = EntryChainConfig(paper_exit_mode="legacy", paper_ab_auto_switch_enabled=True)
    state_dir = tmp_path / "paper_ab"
    state_dir.mkdir(parents=True)
    (state_dir / "ab_switch_state.json").write_text(
        json.dumps({"paper_exit_mode_override": "trend_capture", "triggered_at": 1}),
        encoding="utf-8",
    )
    assert effective_paper_exit_mode(config, state_dir) == "legacy"
    ledger = PaperTradingLedger(tmp_path / "out", state_dir=tmp_path / "st", exit_config=paper_exit_config(config, scout=False))
    for _ in range(10):
        mode = effective_paper_exit_mode(config, state_dir)
        assert mode == "legacy"
        assert ledger.exit_config.mode == "legacy"
    assert MAIN_LEDGER_EXIT_MODE_GUARD == "LOCKED_TO_CONFIG"

    # 正控：正式配置显式改 trend_capture 时，effective_paper_exit_mode 与 paper_exit_config 随之生效
    explicit_cfg = EntryChainConfig(paper_exit_mode="trend_capture", paper_ab_auto_switch_enabled=False)
    assert effective_paper_exit_mode(explicit_cfg, state_dir) == "trend_capture"
    assert paper_exit_config(explicit_cfg, scout=False).mode == "trend_capture"


def test_ab_ledger_enforce_ledger_exit_mode_ignores_payload_override(tmp_path):
    ledger = PaperTradingLedger(
        tmp_path / "ab",
        exit_config=PaperExitConfig(mode="legacy", enforce_ledger_exit_mode=True),
        ledger_id="ab_legacy",
    )
    ledger.on_decision(
        symbol="BTCUSDT",
        decision_payload={"action": "DIRECT", "side": "LONG", "leverage": 1, "exit_mode": "trend_capture"},
        draft_payload={"approved": True, "request": {"position_side": "LONG", "quantity": 1.0, "price": 100.0}},
        kline={"timestamp": 1000, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
        timestamp=1000,
    )
    assert ledger.positions["BTCUSDT"].exit_mode == "legacy"


def test_paper_ab_closed_stats_aggregates_reduce_and_close_legs(tmp_path):
    ledger = PaperTradingLedger(tmp_path / "led")
    rows = [
        _close_row("P1", "PAPER_OPEN", 0.0, 10),
        _close_row("P1", "PAPER_REDUCE", 1.5, 20),
        _close_row("P1", "PAPER_CLOSE", -2.0, 30),
        _close_row("P2", "PAPER_CLOSE", 4.0, 40, channel="mirror_ab_sample"),
        _close_row("P3_OPEN_ONLY", "PAPER_REDUCE", 99.0, 50),  # 未平仓 REDUCE 不计入已平仓笔数
    ]
    path = tmp_path / "led" / "paper_trades.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    stats = paper_ab_closed_stats(ledger)
    assert stats["closed_trades"] == 2
    assert stats["realized_pnl"] == pytest.approx(3.5)  # P1 = -0.5, P2 = +4.0
    assert stats["excluding_mirror"]["closed_trades"] == 1
    assert stats["excluding_mirror"]["realized_pnl"] == pytest.approx(-0.5)
    assert stats["pnl_aggregation"] == "position_id_all_legs_reduce_plus_close"


def test_post_initial_stop_cooldown_ignores_protective_breakeven_mislabel(tmp_path):
    ledger = PaperTradingLedger(tmp_path / "led")
    cfg = EntryChainConfig(post_initial_stop_cooldown_enabled=True, post_initial_stop_cooldown_hours=4)
    path = tmp_path / "led" / "paper_trades.jsonl"
    # provenance=Q2_BREAKEVEN 但 reason 误写 INITIAL_STOP_HIT -> 不得触发 4h 初始止损冷却
    rows = [
        {
            "position_id": "B1",
            "event": "PAPER_CLOSE",
            "symbol": "AAAUSDT",
            "reason": "INITIAL_STOP_HIT",
            "stop_provenance": "Q2_BREAKEVEN",
            "timestamp": 2000,
        }
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert _post_initial_stop_cooldown_active("AAAUSDT", cfg, ledger, 2100) is False
    # 对照：provenance=INITIAL 的真初始止损触发冷却
    rows[0]["stop_provenance"] = "INITIAL"
    path.write_text(json.dumps(rows[0]) + "\n", encoding="utf-8")
    assert _post_initial_stop_cooldown_active("AAAUSDT", cfg, ledger, 2100) is True


def test_pool_external_position_management_updates_and_never_opens(monkeypatch, tmp_path):
    import scripts.run_live_dry_run as m

    paper = PaperTradingLedger(tmp_path / "out", state_dir=tmp_path / "st", manage_pool_external_positions=True)
    _open(paper, "QNTUSDT", ts=1000)  # QNT 持仓
    pool = ["BTCUSDT"]  # QNT 已不在当前池
    bars = [
        type("B", (), {"timestamp": 1900, "open": 100.0, "high": 100.5, "low": 99.0, "close": 99.5, "volume": 10.0})(),
    ]
    monkeypatch.setattr(m, "fetch_public_klines", lambda *a, **kw: bars)
    cfg = EntryChainConfig()
    args = argparse.Namespace(market_data_source="public-binance")
    audit = update_pool_external_positions(
        now=2100, symbols=pool, paper=paper, paper_exit_ab_ledgers={}, args=args, config=cfg
    )
    assert audit["external_symbols"] == ["QNTUSDT"]
    assert audit["allow_open"] is False
    assert audit["per_symbol"]["QNTUSDT"]["bars_applied"] == 1
    assert set(paper.positions) == {"QNTUSDT"}  # 绝不为池外标的开新仓

    # 开关关闭时零事件、零外部标的
    before = (Path(paper.output_dir) / "paper_trades.jsonl").read_bytes()
    off_cfg = EntryChainConfig()
    object.__setattr__(off_cfg, "pool_external_position_management_enabled", False)
    audit_off = update_pool_external_positions(
        now=2200, symbols=pool, paper=paper, paper_exit_ab_ledgers={}, args=args, config=off_cfg
    )
    assert audit_off["external_symbols"] == [] and audit_off["enabled"] is False
    assert (Path(paper.output_dir) / "paper_trades.jsonl").read_bytes() == before


def test_write_health_without_cost_file_is_not_run_and_preserves_last_true_red(tmp_path):
    write_health(
        tmp_path, ["BTCUSDT"], 0, "OK", {}, {}, 240, run_id="r1"
    )
    h1 = json.loads((tmp_path / "health.json").read_text(encoding="utf-8"))
    assert h1["cost_state"] == "NOT_RUN" and h1["strategy_verdict"] == "NOT_RUN"
    assert h1["readback_status"] == "MATCH"
    assert h1["main_ledger_exit_mode_guard"] == "LOCKED_TO_CONFIG"
    # 写入上一轮真红时间戳后，再跑一轮绿周期，last_true_red_at 不被抹掉也不被伪造刷新
    h1["last_true_red_at"] = 12345
    h1["last_true_red_reason"] = "BUSINESS_ASSERTION_RED"
    (tmp_path / "health.json").write_text(json.dumps(h1), encoding="utf-8")
    write_health(tmp_path, ["BTCUSDT"], 0, "OK", {}, {}, 240, run_id="r1")
    h2 = json.loads((tmp_path / "health.json").read_text(encoding="utf-8"))
    assert h2["last_true_red_at"] == 12345
    assert h2["last_true_red_reason"] == "BUSINESS_ASSERTION_RED"
