"""P1 纸面账本生命周期修复测试：R-04 止损 provenance / R-05 池外管理与陈旧标记价 / R-17 账本侧 exit_mode 强制。"""

from __future__ import annotations

import importlib.util
import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from src.observability import paper_trading as pt
from src.observability.paper_trading import PaperExitConfig, PaperTradingLedger

REPO_ROOT = Path(__file__).resolve().parents[1]

PROVENANCE_EVENT_KEYS = {
    "initial_stop_price",
    "stop_provenance",
    "triggered_stop_provenance",
    "stop_class_v2",
    "exit_reason_schema_version",
    "stop_history",
}


def _cfg(**kwargs) -> PaperExitConfig:
    fields = PaperExitConfig.__dataclass_fields__
    missing = [key for key in kwargs if key not in fields]
    assert not missing, f"PaperExitConfig 缺少字段: {missing}"
    return PaperExitConfig(**kwargs)


def _require_module_attr(name: str):
    assert hasattr(pt, name), f"paper_trading 缺少导出符号: {name}"
    return getattr(pt, name)


def _open_payload(
    side: str = "LONG",
    *,
    price: float = 100.0,
    quantity: float = 10.0,
    stop_pct: float | None = 0.02,
    experiment_id: str | None = None,
    extra: dict | None = None,
) -> tuple[dict, dict]:
    decision: dict = {
        "action": "DIRECT",
        "side": side,
        "score": 88,
        "leverage": 3,
        "reasons": ["P1_TEST"],
    }
    if stop_pct is not None:
        decision["stop_pct"] = stop_pct
    if experiment_id is not None:
        decision["experiment_id"] = experiment_id
    if extra:
        decision.update(extra)
    draft = {
        "approved": True,
        "request": {"position_side": side, "quantity": quantity, "price": price},
    }
    return decision, draft


def _open(ledger: PaperTradingLedger, symbol: str, side: str = "LONG", **kwargs) -> None:
    decision, draft = _open_payload(side, **kwargs)
    events = ledger.on_decision(
        symbol=symbol,
        decision_payload=decision,
        draft_payload=draft,
        kline={"close": 100.0, "high": 100.0, "low": 100.0},
        timestamp=1000,
    )
    assert events and events[0].startswith(f"PAPER_OPEN:{symbol}:{side}@")


def _step(ledger: PaperTradingLedger, symbol: str, kline: dict, ts: int, payload: dict | None = None) -> list[str]:
    return ledger.on_decision(
        symbol=symbol,
        decision_payload=payload if payload is not None else {"action": "NO_TRADE"},
        draft_payload={"approved": False},
        kline=kline,
        timestamp=ts,
    )


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in (path / "paper_trades.jsonl").read_text(encoding="utf-8").splitlines()]


# ---------------------------------------------------------------------------
# 导出契约
# ---------------------------------------------------------------------------


def test_p1_exported_contract():
    prov_values = _require_module_attr("STOP_PROVENANCE_VALUES")
    assert prov_values == frozenset(
        {"INITIAL", "Q2_BREAKEVEN", "EARLY_BREAKEVEN", "POST_TP_BE", "POST_TP_TRAIL"}
    )
    assert _require_module_attr("EXIT_REASON_SCHEMA_VERSION") == "exit-reason-v2"
    assert _require_module_attr("STOP_CLASS_TRUE_INITIAL") == "TRUE_INITIAL_STOP"
    assert _require_module_attr("STOP_CLASS_PROTECTIVE_BE") == "PROTECTIVE_BREAKEVEN_STOP"
    assert callable(_require_module_attr("is_true_initial_stop_close"))

    default_cfg = PaperExitConfig()
    assert getattr(default_cfg, "enforce_ledger_exit_mode", None) is False
    assert getattr(default_cfg, "provenance_v2_enabled", None) is True

    ledger = PaperTradingLedger.__new__(PaperTradingLedger)
    assert callable(getattr(PaperTradingLedger, "update_position_only", None))
    assert callable(getattr(PaperTradingLedger, "stale_mark_report", None))
    del ledger


# ---------------------------------------------------------------------------
# R-04 止损 provenance 与 reason 纠偏
# ---------------------------------------------------------------------------


def test_r04_q2_breakeven_tightening_close_reason_and_negative_controls(tmp_path):
    is_true_initial = _require_module_attr("is_true_initial_stop_close")
    cfg = _cfg(provenance_v2_enabled=True)
    ledger = PaperTradingLedger(tmp_path, exit_config=cfg)
    _open(ledger, "SOLUSDT", "LONG", experiment_id="four_quadrant_navigation_v1")

    pos = ledger.positions["SOLUSDT"]
    assert pos.initial_stop_price == pytest.approx(98.0)
    assert pos.stop_provenance == "INITIAL"

    # Q2 bar：本身不碰止损、不触 TP1（TP1 = 100 + 2*1.2 = 102.4），只把止损收紧到 100.1
    events = _step(
        ledger,
        "SOLUSDT",
        {"close": 100.5, "high": 101.0, "low": 100.2},
        1900,
        {"action": "NO_TRADE", "quadrant": "Q2"},
    )
    assert events == []
    pos = ledger.positions["SOLUSDT"]
    assert pos.stop_price == pytest.approx(100.1)
    assert pos.stop_provenance == "Q2_BREAKEVEN"
    assert len(pos.stop_history) == 1
    hist0 = pos.stop_history[0]
    assert hist0["ts"] == 1900
    assert hist0["old_stop"] == pytest.approx(98.0)
    assert hist0["new_stop"] == pytest.approx(100.1)
    assert hist0["provenance"] == "Q2_BREAKEVEN"
    assert hist0["from_provenance"] == "INITIAL"
    assert hist0["rule"] == "q2_breakeven_tightening"

    # 下一根跌破保本止损（100.1）
    events = _step(ledger, "SOLUSDT", {"close": 100.0, "high": 100.2, "low": 99.95}, 2800)
    assert events and events[0].startswith("PAPER_CLOSE:SOLUSDT:BREAKEVEN_STOP_HIT:")

    close_row = _rows(tmp_path)[-1]
    assert close_row["event"] == "PAPER_CLOSE"
    assert close_row["reason"] == "BREAKEVEN_STOP_HIT"
    assert close_row["stop_provenance"] == "Q2_BREAKEVEN"
    assert close_row["triggered_stop_provenance"] == "Q2_BREAKEVEN"
    assert close_row["stop_class_v2"] == pt.STOP_CLASS_PROTECTIVE_BE
    assert close_row["initial_stop_price"] == pytest.approx(98.0)
    assert close_row["exit_reason_schema_version"] == "exit-reason-v2"
    assert len(close_row["stop_history"]) == 1
    assert is_true_initial(close_row) is False

    # 必败负控：即使旧 reason 字段被误写为 INITIAL_STOP_HIT，provenance 也能纠正判定
    assert is_true_initial(
        {"event": "PAPER_CLOSE", "reason": "INITIAL_STOP_HIT", "stop_provenance": "Q2_BREAKEVEN"}
    ) is False
    assert is_true_initial(
        {
            "event": "PAPER_CLOSE",
            "reason": "INITIAL_STOP_HIT",
            "stop_provenance": "EARLY_BREAKEVEN",
            "stop_class_v2": pt.STOP_CLASS_PROTECTIVE_BE,
        }
    ) is False
    assert is_true_initial({"event": "PAPER_REDUCE", "reason": "INITIAL_STOP_HIT"}) is False
    assert is_true_initial({"reason": "INITIAL_STOP_HIT"}) is True
    assert is_true_initial({"event": "PAPER_CLOSE", "reason": "INITIAL_STOP_HIT"}) is True
    assert (
        is_true_initial(
            {"event": "PAPER_CLOSE", "reason": "INITIAL_STOP_HIT", "stop_provenance": "INITIAL"}
        )
        is True
    )


def test_r04_untouched_initial_stop_long_and_short(tmp_path):
    is_true_initial = _require_module_attr("is_true_initial_stop_close")
    ledger = PaperTradingLedger(tmp_path)

    _open(ledger, "LONGUSDT", "LONG")
    events = _step(ledger, "LONGUSDT", {"close": 97.9, "high": 100.2, "low": 97.5}, 1900)
    assert events and events[0].startswith("PAPER_CLOSE:LONGUSDT:INITIAL_STOP_HIT:")
    row_long = ledger.recent_closed_trades("LONGUSDT")[-1]
    assert row_long["stop_provenance"] == "INITIAL"
    assert row_long["stop_class_v2"] == pt.STOP_CLASS_TRUE_INITIAL
    assert row_long["stop_history"] == []
    assert row_long["initial_stop_price"] == pytest.approx(98.0)
    assert is_true_initial(row_long) is True

    _open(ledger, "SHORTUSDT", "SHORT")
    pos_short = ledger.positions["SHORTUSDT"]
    assert pos_short.initial_stop_price == pytest.approx(102.0)
    events = _step(ledger, "SHORTUSDT", {"close": 102.1, "high": 102.4, "low": 101.0}, 1900)
    assert events and events[0].startswith("PAPER_CLOSE:SHORTUSDT:INITIAL_STOP_HIT:")
    row_short = ledger.recent_closed_trades("SHORTUSDT")[-1]
    assert row_short["stop_provenance"] == "INITIAL"
    assert is_true_initial(row_short) is True


def test_r04_early_breakeven_post_tp_be_and_trail_provenance(tmp_path):
    is_true_initial = _require_module_attr("is_true_initial_stop_close")

    # 1) EARLY_BREAKEVEN：未 TP 达 1R 后止损移保本，随后跌破 -> BREAKEVEN_STOP_HIT
    eb_cfg = _cfg(mode="legacy", early_breakeven_enabled=True, early_breakeven_trigger_r=1.0)
    eb_ledger = PaperTradingLedger(tmp_path / "eb", exit_config=eb_cfg)
    _open(eb_ledger, "SOLUSDT", "LONG", stop_pct=0.015)
    _step(eb_ledger, "SOLUSDT", {"close": 101.6, "high": 101.6, "low": 100.4}, 1900)
    eb_pos = eb_ledger.positions["SOLUSDT"]
    assert eb_pos.stop_price == pytest.approx(100.1)
    assert eb_pos.stop_provenance == "EARLY_BREAKEVEN"
    assert eb_pos.stop_history[-1]["rule"] == "early_breakeven_trigger"
    assert eb_pos.stop_history[-1]["provenance"] == "EARLY_BREAKEVEN"

    events = _step(eb_ledger, "SOLUSDT", {"close": 99.8, "high": 100.2, "low": 99.8}, 2800)
    assert events and events[0].startswith("PAPER_CLOSE:SOLUSDT:BREAKEVEN_STOP_HIT:")
    eb_row = _rows(tmp_path / "eb")[-1]
    assert eb_row["stop_provenance"] == "EARLY_BREAKEVEN"
    assert is_true_initial(eb_row) is False

    # 2) POST_TP_BE：legacy 模式 TP1 后移保本，随后触发 -> POST_TP_BE
    be_ledger = PaperTradingLedger(tmp_path / "be", exit_config=_cfg(mode="legacy"))
    _open(be_ledger, "SOLUSDT", "LONG", stop_pct=0.015)
    reduce_events = _step(be_ledger, "SOLUSDT", {"close": 101.8, "high": 101.8, "low": 100.5}, 1900)
    assert reduce_events and reduce_events[0].startswith("PAPER_REDUCE:SOLUSDT:TP1_HIT:")
    be_pos = be_ledger.positions["SOLUSDT"]
    assert be_pos.stop_price == pytest.approx(100.1)
    assert be_pos.stop_provenance == "POST_TP_BE"
    assert any(h["provenance"] == "POST_TP_BE" and h["ts"] == 1900 for h in be_pos.stop_history)

    events = _step(be_ledger, "SOLUSDT", {"close": 100.0, "high": 100.2, "low": 99.9}, 2800)
    assert events and events[0].startswith("PAPER_CLOSE:SOLUSDT:BREAKEVEN_STOP_HIT:")
    be_row = _rows(tmp_path / "be")[-1]
    assert be_row["reason"] == "BREAKEVEN_STOP_HIT"
    assert be_row["stop_provenance"] == "POST_TP_BE"
    assert be_row["triggered_stop_provenance"] == "POST_TP_BE"
    assert is_true_initial(be_row) is False

    # 3) POST_TP_TRAIL：trend_capture 达 trailing 触发后止损收到 BE 之上 -> POST_TP_TRAIL
    tr_ledger = PaperTradingLedger(
        tmp_path / "tr",
        exit_config=_cfg(mode="trend_capture", trend_trigger_r=1.5, trailing_r_mult=1.0),
    )
    _open(tr_ledger, "SOLUSDT", "LONG", stop_pct=0.015)
    _step(tr_ledger, "SOLUSDT", {"close": 102.8, "high": 102.8, "low": 101.6}, 1900)
    tr_pos = tr_ledger.positions["SOLUSDT"]
    assert tr_pos.stop_price == pytest.approx(101.3)
    assert tr_pos.stop_provenance == "POST_TP_TRAIL"
    events = _step(tr_ledger, "SOLUSDT", {"close": 101.0, "high": 101.4, "low": 100.9}, 2800)
    assert events and events[0].startswith("PAPER_CLOSE:SOLUSDT:BREAKEVEN_STOP_HIT:")
    tr_row = _rows(tmp_path / "tr")[-1]
    assert tr_row["stop_provenance"] == "POST_TP_TRAIL"
    assert is_true_initial(tr_row) is False


def test_r04_stop_history_monotonic_and_no_initial_downgrade(tmp_path):
    ledger = PaperTradingLedger(
        tmp_path,
        exit_config=_cfg(early_breakeven_enabled=True, early_breakeven_trigger_r=1.0),
    )
    _open(ledger, "SOLUSDT", "LONG", stop_pct=0.015, experiment_id="four_quadrant_navigation_v1")

    _step(ledger, "SOLUSDT", {"close": 100.5, "high": 100.8, "low": 100.2}, 1900, {"quadrant": "Q2"})
    _step(ledger, "SOLUSDT", {"close": 101.6, "high": 101.6, "low": 100.5}, 2800, {"quadrant": "Q2"})
    _step(ledger, "SOLUSDT", {"close": 102.5, "high": 102.5, "low": 101.8}, 3700, {"quadrant": "Q2"})

    pos = ledger.positions["SOLUSDT"]
    prev_new = pos.initial_stop_price
    prev_prov = "INITIAL"
    for entry in pos.stop_history:
        assert entry["new_stop"] >= entry["old_stop"] - 1e-12  # LONG 只收紧不放宽
        assert entry["old_stop"] == pytest.approx(prev_new)
        assert entry["from_provenance"] == prev_prov
        assert entry["provenance"] in pt.STOP_PROVENANCE_VALUES
        prev_new = entry["new_stop"]
        prev_prov = entry["provenance"]
    assert pos.stop_provenance != "INITIAL"

    # 直接验证内部 _move_stop：一旦离开 INITIAL，传入 INITIAL 也不允许降回
    move_stop = _require_module_attr("_move_stop")
    moved = move_stop(pos, pos.stop_price, "INITIAL", 4600, "test_no_downgrade")
    assert pos.stop_provenance != "INITIAL"
    assert moved in (False, None)


def test_p1_provenance_fields_on_open_and_non_stop_events(tmp_path):
    cfg = _cfg(provenance_v2_enabled=True)
    ledger = PaperTradingLedger(tmp_path, exit_config=cfg)
    _open(ledger, "SOLUSDT", "LONG", stop_pct=0.015, experiment_id="four_quadrant_navigation_v1")

    open_row = _rows(tmp_path)[0]
    assert open_row["event"] == "PAPER_OPEN"
    assert open_row["initial_stop_price"] == pytest.approx(98.5)
    assert open_row["stop_provenance"] == "INITIAL"
    assert open_row["exit_reason_schema_version"] == "exit-reason-v2"

    # Q3 减仓（非止损事件）
    _step(ledger, "SOLUSDT", {"close": 100.5, "high": 100.8, "low": 100.3}, 1900, {"quadrant": "Q3"})
    reduce_row = _rows(tmp_path)[-1]
    assert reduce_row["event"] == "PAPER_REDUCE"
    assert reduce_row["reason"] == "Q3_DEFENSIVE_REDUCE"
    assert reduce_row["stop_provenance"] == "INITIAL"
    assert reduce_row["initial_stop_price"] == pytest.approx(98.5)
    assert reduce_row["exit_reason_schema_version"] == "exit-reason-v2"
    assert reduce_row["stop_class_v2"] == "NOT_STOP_EXIT"
    assert pt.is_true_initial_stop_close(reduce_row) is False

    # COST_BREAKEVEN_TIMEOUT（非止损全平）或 MAX_HOLD 检查字段
    timeout_ledger = PaperTradingLedger(tmp_path / "timeout", exit_config=_cfg(max_hold_bars=8))
    _open(timeout_ledger, "TONUSDT", "LONG", stop_pct=0.015)
    for i in range(1, 5):
        _step(timeout_ledger, "TONUSDT", {"close": 100.0, "high": 100.05, "low": 99.95}, 1000 + i * 900)
    t_rows = _rows(tmp_path / "timeout")
    if len(t_rows) > 1:
        last = t_rows[-1]
        assert last["reason"] in {"COST_BREAKEVEN_TIMEOUT", "MAX_HOLD_EXIT"}
        assert last["stop_class_v2"] == "NOT_STOP_EXIT"
        assert "stop_provenance" in last and "initial_stop_price" in last
        assert pt.is_true_initial_stop_close(last) is False


# ---------------------------------------------------------------------------
# 字节级兼容负控（provenance_v2_enabled=False + enforce_ledger_exit_mode=False）
# ---------------------------------------------------------------------------


#: 字节级兼容基线锚定 commit：R-04/R-00 合入前的 HEAD（ce494bc），不随分支后续提交漂移。
BYTE_IDENTITY_BASELINE_COMMIT = "ce494bc3bea9343df5f476f60074daf9571cb9a9"


def _load_head_module(tmp_path: Path):
    source = subprocess.check_output(
        ["git", "show", f"{BYTE_IDENTITY_BASELINE_COMMIT}:src/observability/paper_trading.py"],
        cwd=REPO_ROOT,
    )
    old_file = tmp_path / "old_pt.py"
    old_file.write_bytes(source)
    module_name = "old_paper_trading_head_p1"
    spec = importlib.util.spec_from_file_location(module_name, old_file)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _run_compat_script(ledger, mode: str) -> None:
    # LONG 路径：Q2 收紧 -> TP1 -> 保本止损
    d_long = {
        "action": "DIRECT",
        "side": "LONG",
        "score": 88,
        "leverage": 3,
        "stop_pct": 0.015,
        "exit_mode": "trend_capture",  # 干扰字段：两侧均未强制 enforce 时均应生效
        "experiment_id": "four_quadrant_navigation_v1",
    }
    draft_long = {"approved": True, "request": {"position_side": "LONG", "quantity": 10, "price": 100}}
    ledger.on_decision(
        symbol="SOLUSDT",
        decision_payload=d_long,
        draft_payload=draft_long,
        kline={"close": 100, "high": 100, "low": 100},
        timestamp=1000,
    )
    steps_long = [
        ({"close": 100.5, "high": 100.8, "low": 100.2}, 1900, {"action": "NO_TRADE", "quadrant": "Q2"}),
        ({"close": 101.8, "high": 102.0, "low": 100.6}, 2800, {"action": "NO_TRADE", "quadrant": "Q3"}),
        ({"close": 100.05, "high": 100.3, "low": 99.9}, 3700, {"action": "NO_TRADE"}),
    ]
    for kline, ts, payload in steps_long:
        ledger.on_decision(
            symbol="SOLUSDT",
            decision_payload=payload,
            draft_payload={"approved": False},
            kline=kline,
            timestamp=ts,
        )

    # SHORT 路径：初始止损 / trailing / early BE
    d_short = {
        "action": "DIRECT",
        "side": "SHORT",
        "score": 80,
        "leverage": 2,
        "stop_pct": 0.02,
        "exit_mode": "legacy",
    }
    draft_short = {"approved": True, "request": {"position_side": "SHORT", "quantity": 5, "price": 200}}
    ledger.on_decision(
        symbol="ETHUSDT",
        decision_payload=d_short,
        draft_payload=draft_short,
        kline={"close": 200, "high": 200, "low": 200},
        timestamp=1100,
    )
    steps_short = [
        ({"close": 198.0, "high": 200.5, "low": 197.0}, 2000, {"action": "NO_TRADE", "exit_mode": "trend_capture"}),
        ({"close": 193.0, "high": 196.0, "low": 192.0}, 2900, {"action": "NO_TRADE", "quadrant": "Q2"}),
        ({"close": 204.5, "high": 205.0, "low": 200.0}, 3800, {"action": "NO_TRADE"}),
    ]
    for kline, ts, payload in steps_short:
        ledger.on_decision(
            symbol="ETHUSDT",
            decision_payload=payload,
            draft_payload={"approved": False},
            kline=kline,
            timestamp=ts,
        )

    # 第三仓：微浮盈不触成本超时，一路持有到 MAX_HOLD
    d_hold = {"action": "DIRECT", "side": "LONG", "score": 70, "stop_pct": 0.02, "exit_mode": "trend_capture"}
    draft_hold = {"approved": True, "request": {"position_side": "LONG", "quantity": 4, "price": 50}}
    ledger.on_decision(
        symbol="TONUSDT",
        decision_payload=d_hold,
        draft_payload=draft_hold,
        kline={"close": 50, "high": 50, "low": 50},
        timestamp=1200,
    )
    for i in range(1, 14):
        ledger.on_decision(
            symbol="TONUSDT",
            decision_payload={"action": "NO_TRADE", "quadrant": ""},
            draft_payload={"approved": False},
            kline={"close": 50.15, "high": 50.18, "low": 50.11},
            timestamp=1200 + i * 900,
        )

    # 第四仓：Q4 连续两期防御全平 + 成本超时各一条独立仓
    d_q4 = {
        "action": "DIRECT",
        "side": "LONG",
        "score": 75,
        "stop_pct": 0.02,
        "experiment_id": "four_quadrant_navigation_v1",
    }
    draft_q4 = {"approved": True, "request": {"position_side": "LONG", "quantity": 4, "price": 50}}
    ledger.on_decision(
        symbol="XRPUSDT",
        decision_payload=d_q4,
        draft_payload=draft_q4,
        kline={"close": 50, "high": 50, "low": 50},
        timestamp=1300,
    )
    ledger.on_decision(
        symbol="XRPUSDT",
        decision_payload={"action": "NO_TRADE", "quadrant": "Q4"},
        draft_payload={"approved": False},
        kline={"close": 49.9, "high": 50.0, "low": 49.8},
        timestamp=2200,
    )
    ledger.on_decision(
        symbol="XRPUSDT",
        decision_payload={"action": "NO_TRADE", "quadrant": "Q4"},
        draft_payload={"approved": False},
        kline={"close": 49.8, "high": 49.9, "low": 49.7},
        timestamp=3100,
    )


def test_provenance_disabled_is_byte_identical_to_head(tmp_path):
    old_pt = _load_head_module(tmp_path)

    for mode in ("legacy", "trend_capture"):
        for attempt in range(6):
            dir_a = tmp_path / f"head_{mode}_{attempt}"
            dir_b = tmp_path / f"new_{mode}_{attempt}"

            ledger_a = old_pt.PaperTradingLedger(
                dir_a, exit_config=old_pt.PaperExitConfig(mode=mode, max_hold_bars=12)
            )
            ledger_b = PaperTradingLedger(
                dir_b,
                exit_config=_cfg(
                    mode=mode,
                    max_hold_bars=12,
                    provenance_v2_enabled=False,
                    enforce_ledger_exit_mode=False,
                ),
                manage_pool_external_positions=False,
            )
            _run_compat_script(ledger_a, mode)
            _run_compat_script(ledger_b, mode)

            a_text = (dir_a / "paper_trades.jsonl").read_text(encoding="utf-8")
            b_text = (dir_b / "paper_trades.jsonl").read_text(encoding="utf-8")
            if a_text == b_text:
                break
            # 仅当跨秒导致 recorded_at 不同时重试；其他差异立即失败
            strip_ts = lambda txt: [
                {k: v for k, v in json.loads(line).items() if k != "recorded_at"}
                for line in txt.splitlines()
            ]
            assert strip_ts(a_text) == strip_ts(b_text), f"mode={mode} 交易流水非 recorded_at 字段不一致"
        assert a_text == b_text, f"mode={mode} 与 HEAD 版 paper_trades.jsonl 非逐字节一致"
        seen_reasons = {
            row.get("reason") for row in (json.loads(line) for line in a_text.splitlines()) if row.get("reason")
        }
        assert {
            "Q3_DEFENSIVE_REDUCE",
            "Q4_DEFENSIVE_EXIT",
            "TP1_HIT",
            "BREAKEVEN_STOP_HIT",
            "MAX_HOLD_EXIT",
        } <= seen_reasons

        for row in _rows(dir_b):
            assert not (PROVENANCE_EVENT_KEYS & set(row)), f"关闭开关时不应新增 provenance 键: {row}"

        snap_a = json.loads((dir_a / "paper_positions.json").read_text(encoding="utf-8"))
        snap_b = json.loads((dir_b / "paper_positions.json").read_text(encoding="utf-8"))
        assert set(snap_a) == set(snap_b)
        for symbol in snap_a:
            for field_name in ("stop_price", "remaining_fraction", "realized_pnl"):
                assert snap_a[symbol][field_name] == snap_b[symbol][field_name]


# ---------------------------------------------------------------------------
# R-17 / R-00 账本侧 enforce_ledger_exit_mode
# ---------------------------------------------------------------------------


def test_r17_enforce_ledger_exit_mode_trend_capture_ignores_payload(tmp_path):
    cfg = _cfg(mode="trend_capture", enforce_ledger_exit_mode=True)
    ledger = PaperTradingLedger(tmp_path, exit_config=cfg)
    _open(ledger, "SOLUSDT", "LONG", extra={"exit_mode": "legacy"}, stop_pct=0.015)
    pos = ledger.positions["SOLUSDT"]
    assert pos.exit_mode == "trend_capture"

    # 仓位打开后外部篡改 position.exit_mode 也不能改变实际执行配置
    pos.exit_mode = "legacy"
    assert ledger._position_exit_config(pos).mode == "trend_capture"


def test_r17_enforce_ledger_exit_mode_legacy_blocks_trend_payload(tmp_path):
    cfg = _cfg(mode="legacy", enforce_ledger_exit_mode=True)
    ledger = PaperTradingLedger(tmp_path, exit_config=cfg)
    _open(ledger, "SOLUSDT", "LONG", extra={"exit_mode": "trend_capture"}, stop_pct=0.015)
    pos = ledger.positions["SOLUSDT"]
    assert pos.exit_mode == "legacy"
    assert ledger._position_exit_config(pos).mode == "legacy"

    # TP1 后 legacy 走保本（100.1），若被污染成 trend_capture 在 favorable_r<1.5 也走保本，
    # 这里用 favorable_r>=1.5 的大阳线验证行为分支确实按 legacy 执行
    _step(ledger, "SOLUSDT", {"close": 102.8, "high": 102.8, "low": 101.8}, 1900)
    pos = ledger.positions["SOLUSDT"]
    assert pos.exit_mode == "legacy"
    assert pos.stop_price == pytest.approx(100.1)  # legacy post_tp 保本，而非 trail 101.3


def test_r17_enforce_false_preserves_legacy_payload_override(tmp_path):
    cfg = _cfg(mode="legacy", enforce_ledger_exit_mode=False)
    ledger = PaperTradingLedger(tmp_path, exit_config=cfg)
    _open(ledger, "SOLUSDT", "LONG", extra={"exit_mode": "trend_capture"})
    assert ledger.positions["SOLUSDT"].exit_mode == "trend_capture"
    assert ledger._position_exit_config(ledger.positions["SOLUSDT"]).mode == "trend_capture"


# ---------------------------------------------------------------------------
# 旧快照 provenance 回填
# ---------------------------------------------------------------------------


def test_legacy_snapshot_stop_provenance_backfill(tmp_path):
    first = PaperTradingLedger(tmp_path)
    _open(first, "SOLUSDT", "LONG", stop_pct=0.02, experiment_id="four_quadrant_navigation_v1")
    path = tmp_path / "paper_positions.json"
    snap = json.loads(path.read_text(encoding="utf-8"))

    # 情况 A：未移动过止损，删掉三个新字段
    for key in ("initial_stop_price", "stop_provenance", "stop_history"):
        snap["SOLUSDT"].pop(key, None)
    path.write_text(json.dumps(snap), encoding="utf-8")
    second = PaperTradingLedger(tmp_path)
    pos_a = second.positions["SOLUSDT"]
    assert pos_a.initial_stop_price == pytest.approx(98.0)
    assert pos_a.stop_provenance == "INITIAL"
    assert pos_a.stop_history == []

    # 情况 B：历史已收紧止损到保本，但快照没有 provenance 字段
    snap["SOLUSDT"]["stop_price"] = 100.1
    path.write_text(json.dumps(snap), encoding="utf-8")
    third = PaperTradingLedger(tmp_path)
    pos_b = third.positions["SOLUSDT"]
    assert pos_b.initial_stop_price == pytest.approx(98.0)
    assert pos_b.stop_provenance == "Q2_BREAKEVEN"

    # 情况 C：stop_pct 缺失时用 tp_prices[0] 与 tp_levels[0] 反解
    snap["SOLUSDT"]["stop_pct"] = 0.0
    snap["SOLUSDT"]["stop_price"] = 98.0
    for key in ("initial_stop_price", "stop_provenance"):
        snap["SOLUSDT"].pop(key, None)
    path.write_text(json.dumps(snap), encoding="utf-8")
    fourth = PaperTradingLedger(tmp_path)
    assert fourth.positions["SOLUSDT"].initial_stop_price == pytest.approx(98.0)


# ---------------------------------------------------------------------------
# R-05 池外仓位管理与陈旧标记价
# ---------------------------------------------------------------------------


def test_r05_update_position_only_never_opens_and_ignores_bad_marks(tmp_path):
    ledger = PaperTradingLedger(tmp_path, manage_pool_external_positions=True)
    assert ledger.manage_pool_external_positions is True

    # 池外强信号：绝不新开仓
    decision, draft = _open_payload("LONG", extra={"quadrant": "Q1"})
    events = ledger.update_position_only(
        "POOL_OUT",
        {"close": 100.0, "high": 105.0, "low": 99.0},
        2000,
        {**decision, "draft": draft},
    )
    assert events == []
    assert "POOL_OUT" not in ledger.positions
    assert _rows(tmp_path) == []

    # 池内仓位正常管理
    _open(ledger, "HELDUSDT", "LONG", stop_pct=0.02)
    assert ledger.positions["HELDUSDT"].last_price == 100.0

    bad_klines = [
        {"close": 105.0, "high": None, "low": 104.0},
        {"close": -1.0, "high": 105.0, "low": 104.0},
        {"close": float("nan"), "high": 105.0, "low": 104.0},
        {"close": 105.0, "high": 105.0, "low": float("nan")},
        {"close": 105.0, "high": 105.0},
    ]
    for i, bad in enumerate(bad_klines):
        out = ledger.update_position_only("HELDUSDT", bad, 2000 + i * 10, {"approved": True})
        assert out == []
        assert ledger.positions["HELDUSDT"].last_price == 100.0
        assert ledger.positions["HELDUSDT"].last_processed_kline_ts == 1000

    # decision_payload=None 走空 payload，不应误触 Q4 防御平仓；合法 bar 可触发止损
    out = ledger.update_position_only(
        "HELDUSDT",
        {"close": 99.0, "high": 99.5, "low": 97.5},
        3000,
        None,
    )
    assert out and out[0].startswith("PAPER_CLOSE:HELDUSDT:INITIAL_STOP_HIT:")
    assert "HELDUSDT" not in ledger.positions
    saved = json.loads((tmp_path / "paper_positions.json").read_text(encoding="utf-8"))
    assert "HELDUSDT" not in saved


def test_r05_stale_mark_report_excludes_stale_profit_keeps_stale_loss(tmp_path):
    ledger = PaperTradingLedger(tmp_path)
    _open(ledger, "FRESHUSDT", "LONG", stop_pct=0.03)
    _open(ledger, "STALEUSDT", "LONG", stop_pct=0.03)
    _open(ledger, "STALELossUSDT", "LONG", stop_pct=0.03)

    # FRESH：最后 kline 在 10_000，浮盈为正（不触 TP1/止损）
    ledger.update_position_only("FRESHUSDT", {"close": 102.0, "high": 102.2, "low": 101.8}, 10_000)
    # 给 STALE 仓写一个 5_000 的旧 bar：正浮盈与负浮亏各一
    ledger.update_position_only("STALEUSDT", {"close": 102.5, "high": 102.8, "low": 102.2}, 5_000)
    ledger.update_position_only("STALELossUSDT", {"close": 98.5, "high": 99.0, "low": 98.2}, 5_000)

    report = ledger.stale_mark_report(10_000, max_age_seconds=1800)
    assert report["schema"] == "position-mark-stale-v1"
    assert report["timestamp"] == 10_000
    assert report["max_age_seconds"] == 1800

    per_pos = report["positions"]
    assert per_pos["FRESHUSDT"]["status"] == "LIVE_MARK"
    assert per_pos["FRESHUSDT"]["mark_age_seconds"] == 0
    assert per_pos["STALEUSDT"]["status"] == "POSITION_MARK_STALE"
    assert per_pos["STALEUSDT"]["mark_age_seconds"] == 5_000
    assert per_pos["STALELossUSDT"]["status"] == "POSITION_MARK_STALE"
    for item in per_pos.values():
        for key in (
            "status",
            "mark_age_seconds",
            "last_price",
            "last_processed_kline_ts",
            "stale_unrealized_pnl_excluded",
            "unrealized_pnl_at_stale_mark",
        ):
            assert key in item
        assert math.isfinite(item["unrealized_pnl_at_stale_mark"])

    u_fresh = per_pos["FRESHUSDT"]["unrealized_pnl_at_stale_mark"]
    u_stale_win = per_pos["STALEUSDT"]["unrealized_pnl_at_stale_mark"]
    u_stale_loss = per_pos["STALELossUSDT"]["unrealized_pnl_at_stale_mark"]
    assert u_fresh > 0 and u_stale_win > 0 and u_stale_loss < 0

    assert report["total_unrealized_pnl"] == pytest.approx(u_fresh + u_stale_win + u_stale_loss)
    # 陈旧正浮盈不计入预算，陈旧负浮亏保守保留
    assert report["reliable_unrealized_pnl_for_budget"] == pytest.approx(u_fresh + u_stale_loss)
    assert report["reliable_unrealized_pnl_for_budget"] < report["total_unrealized_pnl"]
