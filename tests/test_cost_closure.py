"""F1 成本闭合闸门（``scripts/analysis/stat_tools.assert_cost_closed``）。

为什么这个文件必须存在：2026-12-05 那份 11-29 窗口归因报告把"双边成本"算成 35.65，
真实值是 71.29 —— 差的正是 `entry_cost`（建仓侧的 fee+slippage，35.64）。当时的脚本
只加了 `fee + slippage`，而没有任何一处会自己发现少加了一项，于是结论静默偏乐观
一倍。本文件锁住三件事：

1. 正常账本逐行闭合（残差 ~1e-14，容差 1e-4）；
2. **缺 `entry_cost` 必须抛 `MISSING_ENTRY_COST`**，不许按 0 处理——
   "按 0"会让残差恰好等于漏掉的那一项，从而假闭合；
3. 人为篡改 `gross_pnl` / `net_pnl_full` / 把 `entry_cost` 改成 0 都必须抛错。

第 2、3 条是**必红测试**：把闸门去掉后它们必须失败。数据侧再补一条集成断言：
两个真实窗口（12-05、11-29）跑出来残差为 0，且成本合计分别是 65.82 / 71.29。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.analysis.stat_tools import (
    COST_CLOSURE_TOL,
    WINDOW_11_29_START_TS,
    WINDOW_12_05_START_TS,
    CostClosureError,
    MissingEntryCost,
    assert_cost_closed,
    cost_closure_windows,
    ledger_legs_from_logs,
    select_window_legs,
)

ROOT = Path(__file__).resolve().parents[1]


def _leg(**overrides) -> dict:
    """一笔平仓行（数字取自 12-05 窗口的真实量级：单笔往返成本 ≈1.57 USDT）。"""
    row = {
        "position_id": "SOLUSDT:1796500000:LONG",
        "event": "PAPER_CLOSE",
        "entry_cost": 0.80,
        "fee": 0.40,
        "slippage": 0.40,
        "gross_pnl": 3.10,
        "net_pnl_full": 1.50,
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# 1. 正常路径：逐行闭合 + 汇总
# ---------------------------------------------------------------------------

def test_closed_ledger_row_passes_and_totals_add_up() -> None:
    rows = [_leg(), _leg(position_id="BCHUSDT:1796600000:LONG", gross_pnl=-2.0, net_pnl_full=-3.6)]
    report = assert_cost_closed(rows)
    assert report["n_rows"] == 2
    assert report["n_positions"] == 2
    assert report["gross"] == pytest.approx(1.10)
    assert report["cost_two_sided"] == pytest.approx(3.20)
    assert report["net"] == pytest.approx(-2.10)
    assert report["residual"] == pytest.approx(0.0, abs=1e-12)
    assert report["max_abs_row_residual"] < COST_CLOSURE_TOL


def test_tolerance_boundary() -> None:
    """残差 ≤ 1e-4 放行，> 1e-4 抛错——容差只吸收浮点末位，不掩盖少加一项成本。"""
    assert assert_cost_closed([_leg(gross_pnl=3.10 + 5e-5)])["n_rows"] == 1
    with pytest.raises(CostClosureError) as exc:
        assert_cost_closed([_leg(gross_pnl=3.10 + 2e-4)])
    assert exc.value.code == "COST_NOT_CLOSED"


# ---------------------------------------------------------------------------
# 2. 必红测试：缺 entry_cost / 篡改 gross / 篡改 net
# ---------------------------------------------------------------------------

def test_missing_entry_cost_key_raises_instead_of_zero() -> None:
    """**必红**：删掉 `entry_cost` 字段必须抛 MISSING_ENTRY_COST，不能按 0 静默闭合。"""
    row = _leg()
    del row["entry_cost"]
    with pytest.raises(MissingEntryCost) as exc:
        assert_cost_closed([row])
    assert exc.value.code == "MISSING_ENTRY_COST"
    assert "entry_cost" in str(exc.value)


def test_none_entry_cost_raises() -> None:
    """**必红**：`entry_cost=None` 与字段缺失等价，同样不许按 0 处理。"""
    with pytest.raises(MissingEntryCost) as exc:
        assert_cost_closed([_leg(entry_cost=None)])
    assert exc.value.code == "MISSING_ENTRY_COST"


def test_tampered_gross_pnl_raises() -> None:
    """**必红**：把 gross 改掉 1 USDT 必须被闸门拦住。"""
    with pytest.raises(CostClosureError) as exc:
        assert_cost_closed([_leg(gross_pnl=4.10)])
    assert exc.value.code == "COST_NOT_CLOSED"
    assert "残差" in str(exc.value)


def test_tampered_net_pnl_full_raises() -> None:
    with pytest.raises(CostClosureError) as exc:
        assert_cost_closed([_leg(net_pnl_full=2.50)])
    assert exc.value.code == "COST_NOT_CLOSED"


def test_entry_cost_forced_to_zero_raises() -> None:
    """**必红**：把 entry_cost 改写为 0（上期错误的形态）必须抛错。

    这一条模拟的正是 35.65 vs 71.29 那个 bug：fee+slippage 保留、entry_cost 归零，
    汇总出来的"成本"看起来闭合，其实少了建仓侧整整一半。
    """
    with pytest.raises(CostClosureError) as exc:
        assert_cost_closed([_leg(entry_cost=0.0)])
    assert exc.value.code == "COST_NOT_CLOSED"


def test_open_event_is_rejected() -> None:
    """PAPER_OPEN 不写 net_pnl_full/entry_cost，闸门只认平仓/减仓行。"""
    with pytest.raises(CostClosureError) as exc:
        assert_cost_closed([_leg(event="PAPER_OPEN")])
    assert exc.value.code == "COST_NOT_CLOSED"
    with pytest.raises(CostClosureError) as exc2:
        assert_cost_closed([_leg(event="TP1_HIT")])
    assert exc2.value.code == "COST_NOT_CLOSED"


# ---------------------------------------------------------------------------
# 3. 窗口切分：按入场时间、只取已平仓
# ---------------------------------------------------------------------------

def test_select_window_legs_splits_by_entry_time_and_drops_open_positions() -> None:
    legs = [
        _leg(position_id="A:100:LONG", entry_time=WINDOW_12_05_START_TS - 1),
        _leg(position_id="A:100:LONG", event="PAPER_REDUCE", entry_time=WINDOW_12_05_START_TS - 1),
        _leg(position_id="B:200:LONG", entry_time=WINDOW_12_05_START_TS + 1),
        # 窗口末尾仍开着的仓位：只有减仓行、没有 PAPER_CLOSE
        _leg(position_id="C:300:LONG", event="PAPER_REDUCE", entry_time=WINDOW_12_05_START_TS + 2),
    ]
    before = select_window_legs(legs, entry_start_ts=WINDOW_11_29_START_TS, entry_end_ts=WINDOW_12_05_START_TS)
    after = select_window_legs(legs, entry_start_ts=WINDOW_12_05_START_TS)
    assert {row["position_id"] for row in before} == {"A:100:LONG"}
    assert {row["position_id"] for row in after} == {"B:200:LONG"}


# ---------------------------------------------------------------------------
# 4. 真实账本集成：两个窗口残差 0，成本合计 65.82 / 71.29
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def window_report() -> dict:
    log_dirs = sorted((ROOT / "logs" / "2026-12").glob("2026-12-*"))
    if not log_dirs:
        pytest.skip("仓库内没有 2026-12 日志，无法做真实账本闭合校验")
    return cost_closure_windows(str(ROOT))


def test_real_window_residuals_are_zero(window_report: dict) -> None:
    for name in ("11-29", "12-05"):
        row = window_report[name]
        assert abs(row["residual"]) < COST_CLOSURE_TOL, f"{name} 窗口成本不闭合: {row}"
        assert row["max_abs_row_residual"] < COST_CLOSURE_TOL


def test_real_window_cost_is_two_sided_not_half(window_report: dict) -> None:
    """成本必须是**双边**口径：entry_cost ≈ fee + slippage（建仓侧 10bps、出场侧 10bps）。

    上期把 entry_cost 漏掉时，fee+slippage 只有 35.65，正好等于真实值的一半——
    这条断言直接把那个形态钉死：漏掉建仓侧会让"成本"落到 fee+slippage ≈ 真实值/2。
    """
    for name, expected_cost, expected_positions in (("11-29", 71.29, 44), ("12-05", 65.82, 42)):
        row = window_report[name]
        assert row["cost_two_sided"] == pytest.approx(expected_cost, abs=0.01), row
        assert row["n_positions"] == expected_positions
        # 出场侧名义用出场价、分 leg 计，与建仓名义略有差（实测 <0.1%），所以给 1% 容差。
        assert row["entry_cost"] == pytest.approx(row["fee"] + row["slippage"], rel=1e-2)
        assert row["fee"] == pytest.approx(row["slippage"], rel=1e-6)
        assert row["entry_cost"] == pytest.approx(row["fee"] * 2.0, rel=1e-2)
        assert row["entry_cost"] / row["cost_two_sided"] == pytest.approx(0.5, abs=1e-2)


def test_ledger_legs_loader_reports_duplicates_and_keeps_close_rows() -> None:
    legs, stats = ledger_legs_from_logs([str(ROOT / "logs" / "2026-12" / "2026-12-10")])
    assert stats["files"] == 1
    assert legs, "12-10 目录里应该有平仓行"
    assert all(row.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE") for row in legs)
    assert all(row.get("entry_cost") is not None for row in legs), "真实账本每行都该带 entry_cost"


def test_cli_entry_runs_and_prints_residuals(capsys) -> None:
    from scripts.analysis.stat_tools import main

    assert main(["--cost-closure", "--root", str(ROOT)]) == 0
    out = capsys.readouterr().out
    assert "[11-29]" in out and "[12-05]" in out
    assert "residual=" in out
    assert main([]) == 2


def test_report_is_json_serialisable(window_report: dict) -> None:
    payload = {key: value for key, value in window_report.items() if key != "_ledger"}
    json.dumps(payload)


# ===========================================================================
# F2 cost_headroom（单笔期望 ÷ 单笔往返成本）——同一份"成本闸门"用例集
# ===========================================================================
#
# 为什么 F2 的用例也放这个文件：F1 与 F2 回答同一个问题的两面——
# F1 保证"成本算对了"，F2 保证"算对之后仍然不够付成本时不会被写成 PASS"。
# 两者共享同一份窗口读取与口径，拆成两个文件会让"成本口径"再次分叉。

from scripts.analysis.cost_headroom import (  # noqa: E402
    NO_EDGE_OR_COST_BOUND,
    NOT_ESTABLISHED,
    PASS,
    UNKNOWN,
    classify_cost_headroom,
    cost_headroom,
    position_metrics,
    window_cost_headroom,
)


def _pos(position_id: str, net: float, cost: float, day: str, cost_missing: bool = False) -> dict:
    return {
        "position_id": position_id,
        "symbol": position_id.split(":")[0],
        "net": net,
        "cost": cost,
        "cost_missing": cost_missing,
        "closed": True,
        "block_id": f"{position_id.split(':')[0]}|{day}",
        "entry_time": 1796500000,
    }


# ---------------------------------------------------------------------------
# 四态判定：UNKNOWN 绝不能被当成 PASS
# ---------------------------------------------------------------------------

def test_unknown_when_denominator_missing_or_zero() -> None:
    for cost in (None, 0.0):
        verdict = classify_cost_headroom(
            expectancy_point=5.0, ci_low=1.0, ci_high=9.0,
            cost_per_trade=cost, n_positions=10, n_blocks=5,
        )
        assert verdict["status"] == UNKNOWN, cost
        assert verdict["passes"] is False
        assert verdict["cost_headroom"] is None
    # 负成本属于非法输入 -> INVALID_INPUT（同样 passes=False）
    neg_cost = classify_cost_headroom(
        expectancy_point=5.0, ci_low=1.0, ci_high=9.0,
        cost_per_trade=-1.0, n_positions=10, n_blocks=5,
    )
    assert neg_cost["status"] == "INVALID_INPUT"
    assert neg_cost["passes"] is False
    assert neg_cost["cost_headroom"] is None


def test_unknown_when_no_positions_or_nan_expectancy() -> None:
    assert classify_cost_headroom(
        expectancy_point=1.0, ci_low=1.0, ci_high=2.0, cost_per_trade=1.0, n_positions=0, n_blocks=0
    )["status"] == UNKNOWN
    assert classify_cost_headroom(
        expectancy_point=float("nan"), ci_low=1.0, ci_high=2.0, cost_per_trade=1.0, n_positions=3, n_blocks=3
    )["status"] == UNKNOWN


def test_negative_mean_signed_no_edge_despite_ci_crossing_zero() -> None:
    """有符号口径：12-05 形态 mean=-0.0085、区间跨 0 → NO_EDGE_OR_COST_BOUND，headroom≈-0.0054。

    v2 起 cost_headroom 不再取 abs：负均值的有符号余量为负值，mean<=0 的 NO_EDGE 分支
    reason_code 为 NEGATIVE_EXPECTANCY，绝不取绝对值伪装成 0.0054 的正余量。
    """
    verdict = classify_cost_headroom(
        expectancy_point=-0.0085, ci_low=-4.2, ci_high=4.3,
        cost_per_trade=1.567, n_positions=42, n_blocks=36,
    )
    assert verdict["status"] == NO_EDGE_OR_COST_BOUND
    assert verdict["passes"] is False
    assert verdict["cost_headroom"] == pytest.approx(-0.0054, abs=1e-3)
    assert verdict["signed_headroom"] == verdict["cost_headroom"]
    assert verdict["reason_code"] == "NEGATIVE_EXPECTANCY"


def test_not_established_when_ci_crosses_zero_or_blocks_too_few() -> None:
    crossing = classify_cost_headroom(
        expectancy_point=4.0, ci_low=-1.0, ci_high=9.0, cost_per_trade=1.0, n_positions=20, n_blocks=12
    )
    assert crossing["status"] == NOT_ESTABLISHED and crossing["passes"] is False
    # n_blocks < 10 时优先判 UNDERPOWERED
    few_blocks = classify_cost_headroom(
        expectancy_point=4.0, ci_low=-1.0, ci_high=9.0, cost_per_trade=1.0, n_positions=20, n_blocks=8
    )
    assert few_blocks["status"] == "UNDERPOWERED" and few_blocks["passes"] is False
    single_block = classify_cost_headroom(
        expectancy_point=4.0, ci_low=None, ci_high=None, cost_per_trade=1.0, n_positions=20, n_blocks=1
    )
    assert single_block["status"] == "UNDERPOWERED" and single_block["passes"] is False


def test_pass_only_when_headroom_and_interval_agree() -> None:
    verdict = classify_cost_headroom(
        expectancy_point=4.0, ci_low=1.0, ci_high=9.0, cost_per_trade=1.0, n_positions=20, n_blocks=12
    )
    assert verdict["status"] == PASS
    assert verdict["passes"] is True
    assert verdict["cost_headroom"] == pytest.approx(4.0)


def test_headroom_exactly_one_is_pass_boundary() -> None:
    at_one = classify_cost_headroom(
        expectancy_point=1.0, ci_low=0.5, ci_high=1.5, cost_per_trade=1.0, n_positions=20, n_blocks=12
    )
    assert at_one["status"] == PASS
    below = classify_cost_headroom(
        expectancy_point=0.999, ci_low=0.5, ci_high=1.5, cost_per_trade=1.0, n_positions=20, n_blocks=12
    )
    assert below["status"] == NO_EDGE_OR_COST_BOUND


# ---------------------------------------------------------------------------
# 已知答案：能手算的构造样本
# ---------------------------------------------------------------------------

def test_known_answer_headroom_and_interval() -> None:
    """12 簇各 1 笔、每赚 10、付 2 成本 → 期望 10、成本 2、signed_headroom 5，CI 退化一点。"""
    positions = [
        _pos(f"S{i}:1:LONG", net=10.0, cost=2.0, day=f"2026-12-{i + 1:02d}") for i in range(12)
    ]
    report = cost_headroom(positions, n_boot=200)
    assert report["expectancy_per_trade"]["point"] == pytest.approx(10.0)
    assert report["round_trip_cost_per_trade"] == pytest.approx(2.0)
    assert report["cost_headroom"] == pytest.approx(5.0)
    assert report["expectancy_per_trade"]["ci_low"] == pytest.approx(10.0)
    assert report["expectancy_per_trade"]["ci_high"] == pytest.approx(10.0)
    assert report["status"] == PASS
    assert report["passes"] is True


def test_missing_cost_fields_yield_unknown_not_pass() -> None:
    """成本字段缺失 → 分母算不出来 → UNKNOWN，**不得**按 0 处理成 PASS。"""
    positions = [_pos("A:1:LONG", net=10.0, cost=0.0, day="2026-12-06", cost_missing=True)]
    report = cost_headroom(positions, n_boot=100)
    assert report["status"] == UNKNOWN
    assert report["passes"] is False
    assert report["cost_basis"]["denominator_missing"] is True
    assert report["round_trip_cost_per_trade"] is None


def test_position_metrics_aggregates_legs_and_drops_open_positions() -> None:
    legs = [
        {"position_id": "A:1:LONG", "event": "PAPER_REDUCE", "symbol": "A", "entry_time": 1796500000,
         "net_pnl_full": 3.0, "gross_pnl": 4.0, "entry_cost": 0.4, "fee": 0.3, "slippage": 0.3},
        {"position_id": "A:1:LONG", "event": "PAPER_CLOSE", "symbol": "A", "entry_time": 1796500000,
         "net_pnl_full": 1.0, "gross_pnl": 1.8, "entry_cost": 0.4, "fee": 0.2, "slippage": 0.2},
        {"position_id": "B:2:LONG", "event": "PAPER_REDUCE", "symbol": "B", "entry_time": 1796500000,
         "net_pnl_full": 9.0, "gross_pnl": 9.5, "entry_cost": 0.3, "fee": 0.1, "slippage": 0.1},
    ]
    rows = position_metrics(legs)
    assert [row["position_id"] for row in rows] == ["A:1:LONG"], "未平仓持仓不进期望分母"
    assert rows[0]["net"] == pytest.approx(4.0)
    assert rows[0]["cost"] == pytest.approx(1.8)
    assert rows[0]["block_id"] == "A|2026-12-05"


# ---------------------------------------------------------------------------
# 真实窗口：12-05 必须落 NO_EDGE_OR_COST_BOUND（≈0.006），11-29 是 NOT_ESTABLISHED
# ---------------------------------------------------------------------------

def test_real_12_05_headroom_is_no_edge_or_cost_bound() -> None:
    log_dir = ROOT / "logs" / "2026-12" / "2026-12-05"
    if not log_dir.exists():
        pytest.skip("仓库内没有 12-05 日志")
    report = window_cost_headroom("12-05", root=str(ROOT), n_boot=500)
    assert report["status"] == NO_EDGE_OR_COST_BOUND
    assert report["passes"] is False
    # 有符号口径：12-05 mean≈-0.00845 < 0 → signed_headroom≈-0.00539（不再取 abs）
    assert report["cost_headroom"] == pytest.approx(-0.0054, abs=5e-4)
    assert report["cost_headroom"] < 1.0
    assert report["round_trip_cost_per_trade"] == pytest.approx(1.567, abs=1e-3)
    assert report["expectancy_per_trade"]["n_positions"] == 42
    ci_low = report["expectancy_per_trade"]["ci_low"]
    ci_high = report["expectancy_per_trade"]["ci_high"]
    assert ci_low is not None and ci_high is not None
    assert ci_low <= 0.0 <= ci_high, "12-05 的单笔期望区间跨 0（已知事实）"
    assert report["cost_basis"]["denominator_missing"] is False


def test_real_11_29_headroom_is_not_passable_without_interval() -> None:
    """11-29 窗口真实均值为负（mean≈-4.18），旧 abs headroom≈+2.58 只是绝对值残影。

    有符号口径下 signed_headroom<0，绝不可 PASS；MDE≈6.11 > target_effect=1.4048 时落
    UNDERPOWERED（否则落 NO_EDGE_OR_COST_BOUND），同时断言区间上界仍贴 0、abs 仅在诊断字段。
    """
    log_dir = ROOT / "logs" / "2026-11" / "2026-11-29"
    if not log_dir.exists():
        pytest.skip("仓库内没有 11-29 日志")
    report = window_cost_headroom("11-29", root=str(ROOT))  # 默认 n_boot=2000
    assert report["status"] in ("UNDERPOWERED", NO_EDGE_OR_COST_BOUND, NOT_ESTABLISHED)
    assert report["passes"] is False
    assert report["cost_headroom"] < 0.0
    assert report["abs_cost_ratio_diagnostic"] == pytest.approx(2.579, abs=0.05)
    assert abs(report["expectancy_per_trade"]["ci_high"]) < 0.2, "上界贴着 0：PASS 只是分辨率残影"
