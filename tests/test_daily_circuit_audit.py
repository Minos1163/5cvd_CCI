"""F1b：单日熔断触发时点审计脚本（`scripts/analysis/daily_circuit_audit.py`）。

## 为什么这条脚本需要测试

它是本轮**唯一**用于判定"11-27 熔断只记录 1 次是不是 bug"的工具。判定结论会直接
写进评审报告，所以它自己的口径必须被钉住。三个最容易错的地方：

1. **时钟**：`paper_trades.timestamp` 是 K 线**开盘**时刻，`recorded_at` 才是事件
   写入的 wall clock（= 开盘 + 900s + 几秒），而 `decisions.timestamp` 用的是
   wall clock。混用会让"应触发时刻"系统性早一根 bar，凭空造出"该拦未拦"。
   本文件用 `recorded_at` 与 `timestamp` 故意错开 900s 的 fixture 来锁这一点。
2. **口径 A/B 的差别只在时点**：口径 A（代码现用）只看 `PAPER_CLOSE` 并把
   `position_realized_pnl`（仓位累计）一次性计入；口径 B 逐笔取 `net_pnl_full`。
   有分笔减仓的交易日两者时点会不同，没有减仓的交易日必须完全相同。
3. **"漏过"的定义**：必须是"首次触发（wall clock）之后**仍实际开出**的仓"，
   而不是"触发日当天开过的仓"——后者会把触发前的正常开仓也算成漏拦。
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "analysis"))

import daily_circuit_audit as audit  # noqa: E402

DAY = "2026-11-27"
BAR = 900  # 15m


def write_day(
    root: Path,
    *,
    day: str = DAY,
    trades: list[dict],
    decisions: list[dict] | None = None,
    rejections: list[dict] | None = None,
) -> Path:
    target = root / day[:7] / day
    target.mkdir(parents=True, exist_ok=True)
    (target / "paper_trades.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in trades), encoding="utf-8"
    )
    (target / "decisions.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in (decisions or [])), encoding="utf-8"
    )
    (target / "gate_rejections.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in (rejections or [])), encoding="utf-8"
    )
    return target


def cycle_ts(bar_ts: int) -> int:
    """决策周期 wall clock = K 线开盘 + 一根 bar + 10 秒（与线上日志一致）。"""
    return bar_ts + BAR + 10


def close_row(*, symbol: str, bar_ts: int, net: float, prp: float, net_full: float | None = None) -> dict:
    return {
        "event": "PAPER_CLOSE",
        "symbol": symbol,
        "side": "SHORT",
        "timestamp": bar_ts,
        "recorded_at": cycle_ts(bar_ts),
        "net_pnl": net,
        "position_realized_pnl": prp,
        "net_pnl_full": net_full if net_full is not None else prp,
        "remaining_fraction": 0.0,
    }


def open_row(*, symbol: str, bar_ts: int, notional: float = 500.0, experiment_id: str | None = None) -> dict:
    return {
        "event": "PAPER_OPEN",
        "symbol": symbol,
        "side": "SHORT",
        "timestamp": bar_ts,
        "recorded_at": cycle_ts(bar_ts),
        "notional": notional,
        "experiment_id": experiment_id,
    }


def decision_row(*, symbol: str, bar_ts: int, action: str) -> dict:
    return {"timestamp": cycle_ts(bar_ts), "symbol": symbol, "action": action, "reasons": []}


# ---------------------------------------------------------------- 1. 时钟


def test_crossing_time_uses_recorded_at_not_kline_timestamp(tmp_path):
    """`recorded_at` 与 `timestamp` 差一根 bar，首次触发必须取 `recorded_at`。"""
    bar = 1_795_900_000 - (1_795_900_000 % BAR)  # 对齐到 15 分钟边界
    day_dir = write_day(
        tmp_path,
        trades=[close_row(symbol="LINKUSDT", bar_ts=bar, net=-35.0, prp=-35.0)],
    )

    result = audit.audit_day(day_dir, limit=-30.0)

    assert result["uses_recorded_at"] is True
    assert result["first_crossing_close_only_prp"] == bar + BAR + 10
    assert result["first_crossing_close_only_prp"] != bar


def test_falls_back_to_kline_timestamp_when_recorded_at_missing(tmp_path):
    bar = 1_795_900_000 - (1_795_900_000 % BAR)
    row = close_row(symbol="LINKUSDT", bar_ts=bar, net=-35.0, prp=-35.0)
    row.pop("recorded_at")
    day_dir = write_day(tmp_path, trades=[row])

    result = audit.audit_day(day_dir, limit=-30.0)

    assert result["uses_recorded_at"] is False
    assert result["first_crossing_close_only_prp"] == bar


# ---------------------------------------------------------------- 2. 口径 A/B


def test_metrics_agree_when_no_partial_reduces(tmp_path):
    """没有分笔减仓的交易日：两种口径的首次触发时点与终值必须完全相同。"""
    bar = 1_795_900_000 - (1_795_900_000 % BAR)
    day_dir = write_day(
        tmp_path,
        trades=[
            close_row(symbol="LINKUSDT", bar_ts=bar, net=-11.28, prp=-12.65),
            close_row(symbol="SUIUSDT", bar_ts=bar + BAR, net=-20.03, prp=-21.41),
            close_row(symbol="SOLUSDT", bar_ts=bar + 2 * BAR, net=-20.14, prp=-21.62),
        ],
    )

    result = audit.audit_day(day_dir, limit=-30.0)

    assert result["first_crossing_close_only_prp"] == bar + BAR + BAR + 10
    assert result["first_crossing_close_only_prp"] == result["first_crossing_full_cost_all"]
    assert result["day_final_close_only_prp"] == result["day_final_full_cost_all"]


def test_metrics_diverge_on_timing_when_partial_reduce_precedes_close(tmp_path):
    """分笔减仓：口径 B 在减仓那一刻就计入，口径 A 推到 CLOSE 才一次性计入。"""
    bar = 1_795_900_000 - (1_795_900_000 % BAR)
    day_dir = write_day(
        tmp_path,
        trades=[
            # 减仓先亏 -40（口径 B 在此刻即触发），随后全平再亏 -5
            {
                "event": "PAPER_REDUCE",
                "symbol": "NEARUSDT",
                "side": "LONG",
                "timestamp": bar,
                "recorded_at": cycle_ts(bar),
                "net_pnl": -38.0,
                "net_pnl_full": -40.0,
                "position_realized_pnl": -40.0,
                "remaining_fraction": 0.6,
            },
            close_row(symbol="NEARUSDT", bar_ts=bar + BAR, net=-4.0, prp=-45.0, net_full=-5.0),
        ],
    )

    result = audit.audit_day(day_dir, limit=-30.0)

    # 口径 B：减仓时刻即触发
    assert result["first_crossing_full_cost_all"] == bar + BAR + 10
    # 口径 A 只认 PAPER_CLOSE，触发时刻晚一根 bar（该行 prp 是仓位累计 -45）
    assert result["first_crossing_close_only_prp"] == bar + BAR + BAR + 10
    # 终值：A 用 position_realized_pnl（仓位累计），B 用 net_pnl_full 逐笔加总
    assert result["day_final_close_only_prp"] == -45.0
    assert result["day_final_full_cost_all"] == -45.0


# ---------------------------------------------------------------- 3. "漏过"


def test_open_before_crossing_is_not_counted_as_slipped(tmp_path):
    """触发前开出的仓不是"该拦未拦"。这是本脚本第一版误判 NEAR 的原因。"""
    bar = 1_795_900_000 - (1_795_900_000 % BAR)
    day_dir = write_day(
        tmp_path,
        trades=[
            open_row(symbol="NEARUSDT", bar_ts=bar),  # 触发前开仓
            close_row(symbol="SUIUSDT", bar_ts=bar + BAR, net=-20.03, prp=-38.32),
        ],
        decisions=[
            decision_row(symbol="NEARUSDT", bar_ts=bar, action="PROBE"),
            decision_row(symbol="SUIUSDT", bar_ts=bar + BAR, action="NO_TRADE"),
        ],
    )

    result = audit.audit_day(day_dir, limit=-30.0)

    assert result["first_crossing_close_only_prp"] is not None
    assert result["slipped_entries"] == []


def test_open_after_crossing_is_counted_as_slipped(tmp_path):
    bar = 1_795_900_000 - (1_795_900_000 % BAR)
    day_dir = write_day(
        tmp_path,
        trades=[
            close_row(symbol="SUIUSDT", bar_ts=bar, net=-20.03, prp=-38.32),
            open_row(symbol="NEARUSDT", bar_ts=bar + BAR),  # 触发后才开
        ],
        decisions=[decision_row(symbol="NEARUSDT", bar_ts=bar + BAR, action="PROBE")],
    )

    result = audit.audit_day(day_dir, limit=-30.0)

    assert len(result["slipped_entries"]) == 1
    assert result["slipped_entries"][0]["symbol"] == "NEARUSDT"
    assert result["slipped_entries"][0]["decision_cycle"] == cycle_ts(bar + BAR)


def test_breaker_rows_and_armed_cycles_are_reported_separately(tmp_path):
    """记录行数 != 拦截次数：熔断 active 但无候选的周期不写日志。

    这条锁住报告里的核心口径——"只记录 1 次"不能直接当"只拦了 1 次"的证据。
    """
    bar = 1_795_900_000 - (1_795_900_000 % BAR)
    decisions = [
        decision_row(symbol="LINKUSDT", bar_ts=bar, action="NO_TRADE"),
        decision_row(symbol="SOLUSDT", bar_ts=bar + BAR, action="NO_TRADE"),
        decision_row(symbol="BNBUSDT", bar_ts=bar + 2 * BAR, action="NO_TRADE"),
    ]
    rejections = [
        {
            "timestamp": cycle_ts(bar + 2 * BAR),
            "symbol": "HYPEUSDT",
            "action": "WATCH",
            "reasons": f"FIB_PA_ARCHITECTURE_WEIGHTS|{audit.BREAKER_REASON}",
        }
    ]
    day_dir = write_day(
        tmp_path,
        trades=[close_row(symbol="SUIUSDT", bar_ts=bar, net=-20.03, prp=-38.32)],
        decisions=decisions,
        rejections=rejections,
    )

    result = audit.audit_day(day_dir, limit=-30.0)

    assert result["recorded_breaker_rows"] == 1
    assert result["recorded_breaker_cycles"] == 1
    # 触发后仍存在的决策周期 = 武装时长（其中大部分没有候选、不留记录）
    assert result["armed_cycles"] == 2
    assert result["candidates_after_crossing"] == 0
    assert result["blocked_after_crossing"] == 1


# ---------------------------------------------------------------- 4. CLI


def test_cli_runs_over_directory_layout_and_emits_json(tmp_path, capsys):
    bar = 1_795_900_000 - (1_795_900_000 % BAR)
    write_day(tmp_path, trades=[close_row(symbol="SUIUSDT", bar_ts=bar, net=-20.03, prp=-38.32)])
    target = tmp_path / "out" / "audit.json"

    assert audit.main(["--log-root", str(tmp_path), "--months", "2026-11", "--json", str(target)]) == 0
    out = capsys.readouterr().out

    assert "单日熔断触发时点审计" in out
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["limit"] == -30.0
    assert len(payload["days"]) == 1
    assert payload["days"][0]["first_crossing_close_only_prp"] == bar + BAR + 10


def test_cli_reports_empty_when_no_day_dirs(tmp_path, capsys):
    assert audit.main(["--log-root", str(tmp_path / "missing")]) == 0
    assert "没有找到" in capsys.readouterr().out
