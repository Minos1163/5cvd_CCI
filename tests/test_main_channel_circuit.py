"""F1/F2：新增的两道「主通道开仓前置门」（2026-11-29 评审）。

## 这条测试锁的是什么

`experiment_entry_circuit_active` 只看 `experiment_id == FOUR_QUADRANT_EXPERIMENT_ID`
的账本行，于是**主通道**（`experiment_id` 为空）完全在保护之外。实测 11-22~11-28：

    主通道 17 笔  −159.09 USDT   ← 没有任何阀门
    实验通道 10 笔  −4.18 USDT   ← 有 war_fund / daily 两道阀门

同一个文件里也放了 F2（`net_beta_enforcement`）的用例：两者是同一处、同一批改动的
两道门，拆两个文件只会让"开仓前检查有哪些"更难一眼看全。

本文件锁六件事：

1. `_main_channel_pnl` 真的**只**累计主通道行（既不能漏、也不能把实验行算进来）；
2. `limit >= 0` 时熔断**禁用**（与 `experiment_war_fund_loss_limit` 的 `limit < 0` 同语义），
   即"关闭状态 = 逐位不变"，这是 F1 默认安全性的唯一凭据；
3. 触发时**只拦新开仓**：主通道 PROBE/DIRECT → WATCH + `MAIN_CHANNEL_WAR_FUND_CIRCUIT`；
   带 `experiment_id` 的决策与已是非开仓动作（WATCH/NO_TRADE）一律不动；
4. 阈值边界用 `<=`（等于阈值即触发），不是 `<`——否则"亏到正好 −150"会漏掉；
5. `net_beta_enforcement=False`（默认）时 `apply_net_beta_entry_gate` 逐位不变，
   连 `compute_net_beta_exposure` 都不调用（payload 里连键都不出现）；
6. `net_beta_enforcement=True` 时超 `NET_BETA_EXPOSURE_CAP_PCT` 则拒绝并写
   `NET_BETA_EXCEEDED`；没超则放行且只写诊断字段，不改判定。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from scripts.run_live_dry_run import (
    _main_channel_pnl,
    apply_main_channel_war_fund_circuit,
    apply_net_beta_entry_gate,
    main_channel_war_fund_circuit_state,
)
from src.observability.paper_trading import PaperPosition, PaperTradingLedger
from src.risk.net_beta_exposure_model import NET_BETA_EXPOSURE_CAP_PCT
from src.signals.entry_chain import EntryChainDecision
from src.signals.entry_chain_config import EntryChainConfig

FOUR_QUADRANT = "four_quadrant_navigation_v1"


def make_ledger(tmp_path: Path, rows: list[dict]) -> PaperTradingLedger:
    ledger = PaperTradingLedger(tmp_path, state_dir=tmp_path)
    with (tmp_path / "paper_trades.jsonl").open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return ledger


def close_row(*, net_pnl_full: float, experiment_id: str | None, timestamp: int = 1) -> dict:
    """最小可用的 PAPER_CLOSE 行（只带熔断真正读的字段）。"""
    return {
        "event": "PAPER_CLOSE",
        "symbol": "SOLUSDT",
        "side": "LONG",
        "timestamp": timestamp,
        "net_pnl_full": net_pnl_full,
        "experiment_id": experiment_id,
    }


def open_row(*, experiment_id: str | None, timestamp: int = 1) -> dict:
    """PAPER_OPEN 行**不带** net_pnl_full/net_pnl——建仓成本由 close 行摊入。"""
    return {
        "event": "PAPER_OPEN",
        "symbol": "SOLUSDT",
        "side": "LONG",
        "timestamp": timestamp,
        "notional": 100.0,
        "experiment_id": experiment_id,
    }


def entry_decision(*, action: str = "PROBE", experiment_id: str | None = None) -> EntryChainDecision:
    metadata = {"symbol": "SOLUSDT"}
    if experiment_id:
        metadata["experiment_id"] = experiment_id
    return EntryChainDecision(
        action=action,  # type: ignore[arg-type]
        side="LONG",
        score=88.0,
        weights={},
        component_points={},
        leverage=2,
        notional_hint=250.0,
        max_symbol_exposure_pct=0.1,
        risk_allowed=True,
        reasons=("FIB_PA_ARCHITECTURE_WEIGHTS",),
        liquidity_ratio=100.0,
        metadata=metadata,
    )


# ---------------------------------------------------------------- 1. 口径


def test_main_channel_pnl_only_counts_rows_without_experiment_id(tmp_path):
    ledger = make_ledger(
        tmp_path,
        [
            close_row(net_pnl_full=-100.0, experiment_id=None, timestamp=10),
            close_row(net_pnl_full=-40.0, experiment_id=None, timestamp=20),
            close_row(net_pnl_full=-7.0, experiment_id=FOUR_QUADRANT, timestamp=30),
            # 建仓行贡献 0（无 net_pnl_full / net_pnl），不能被当成一次亏损
            open_row(experiment_id=None, timestamp=40),
        ],
    )

    assert _main_channel_pnl([ledger]) == -140.0


def test_main_channel_pnl_honours_time_window(tmp_path):
    ledger = make_ledger(
        tmp_path,
        [
            close_row(net_pnl_full=-100.0, experiment_id=None, timestamp=10),
            close_row(net_pnl_full=-50.0, experiment_id=None, timestamp=20),
        ],
    )

    assert _main_channel_pnl([ledger], until_ts=10) == -100.0
    assert _main_channel_pnl([ledger], since_ts=20) == -50.0


def test_main_channel_pnl_and_experiment_pnl_are_disjoint(tmp_path):
    """两个口径必须互补：同一批行要么进主通道、要么进实验通道，不会双算。"""
    from scripts.run_live_dry_run import _experiment_pnl

    ledger = make_ledger(
        tmp_path,
        [
            close_row(net_pnl_full=-100.0, experiment_id=None),
            close_row(net_pnl_full=-7.0, experiment_id=FOUR_QUADRANT),
        ],
    )

    assert _main_channel_pnl([ledger]) == -100.0
    assert _experiment_pnl([ledger]) == -7.0
    assert _main_channel_pnl([ledger]) + _experiment_pnl([ledger]) == -107.0


# ---------------------------------------------------------------- 2. 禁用语义


def test_limit_zero_disables_circuit(tmp_path):
    """`limit >= 0` = 禁用，即使已经亏穿也不触发（默认安全性的凭据）。"""
    ledger = make_ledger(tmp_path, [close_row(net_pnl_full=-9_999.0, experiment_id=None)])

    for limit in (0.0, 1.0, 150.0):
        state = main_channel_war_fund_circuit_state(
            config=EntryChainConfig(main_channel_war_fund_loss_limit=limit),
            ledger=ledger,
        )
        assert state["enabled"] is False, f"limit={limit} 必须禁用"
        assert state["active"] is False
        # 数仍然要报出来，否则"关着"和"没接线"分不开
        assert state["cumulative_realized_pnl"] == -9_999.0


def test_disabled_circuit_never_changes_decision(tmp_path):
    ledger = make_ledger(tmp_path, [close_row(net_pnl_full=-9_999.0, experiment_id=None)])
    state = main_channel_war_fund_circuit_state(
        config=EntryChainConfig(main_channel_war_fund_loss_limit=0.0),
        ledger=ledger,
    )
    decision = entry_decision()
    got, payload = apply_main_channel_war_fund_circuit(
        decision=decision, decision_payload={"action": "PROBE", "symbol": "SOLUSDT"}, circuit=state
    )

    assert got is decision
    assert got.action == "PROBE"
    assert payload["action"] == "PROBE"


# ---------------------------------------------------------------- 3. 触发与边界


def test_circuit_triggers_at_exact_threshold(tmp_path):
    """`<=` 而不是 `<`：亏到正好等于阈值必须触发。"""
    ledger = make_ledger(tmp_path, [close_row(net_pnl_full=-150.0, experiment_id=None)])
    config = EntryChainConfig(main_channel_war_fund_loss_limit=-150.0)

    state = main_channel_war_fund_circuit_state(config=config, ledger=ledger)

    assert state["enabled"] is True
    assert state["active"] is True
    assert state["cumulative_realized_pnl"] == -150.0


def test_circuit_stays_off_just_above_threshold(tmp_path):
    ledger = make_ledger(tmp_path, [close_row(net_pnl_full=-149.99, experiment_id=None)])

    state = main_channel_war_fund_circuit_state(
        config=EntryChainConfig(main_channel_war_fund_loss_limit=-150.0),
        ledger=ledger,
    )

    assert state["active"] is False


def test_active_circuit_blocks_main_channel_entry(tmp_path):
    ledger = make_ledger(tmp_path, [close_row(net_pnl_full=-200.0, experiment_id=None)])
    state = main_channel_war_fund_circuit_state(
        config=EntryChainConfig(main_channel_war_fund_loss_limit=-150.0),
        ledger=ledger,
    )
    decision = entry_decision(action="DIRECT")

    blocked, payload = apply_main_channel_war_fund_circuit(
        decision=decision,
        decision_payload={"action": "DIRECT", "symbol": "SOLUSDT", "notional_hint": 250.0},
        circuit=state,
    )

    assert blocked.action == "WATCH"
    assert blocked.risk_allowed is False
    assert blocked.notional_hint == 0.0
    assert blocked.leverage == 0
    assert "MAIN_CHANNEL_WAR_FUND_CIRCUIT" in blocked.reasons
    assert payload["action"] == "WATCH"
    assert payload["notional_hint"] == 0.0
    assert payload["main_channel_war_fund_circuit"]["limit"] == -150.0
    assert payload["main_channel_war_fund_circuit"]["cumulative_realized_pnl"] == -200.0


def test_active_circuit_leaves_experiment_channel_alone(tmp_path):
    """实验通道有自己的 war_fund / daily 熔断，主通道阀门不许越权。"""
    ledger = make_ledger(tmp_path, [close_row(net_pnl_full=-200.0, experiment_id=None)])
    state = main_channel_war_fund_circuit_state(
        config=EntryChainConfig(main_channel_war_fund_loss_limit=-150.0),
        ledger=ledger,
    )
    decision = entry_decision(action="PROBE", experiment_id=FOUR_QUADRANT)

    got, payload = apply_main_channel_war_fund_circuit(
        decision=decision,
        decision_payload={"action": "PROBE", "symbol": "SOLUSDT", "experiment_id": FOUR_QUADRANT},
        circuit=state,
    )

    assert got.action == "PROBE"
    assert "MAIN_CHANNEL_WAR_FUND_CIRCUIT" not in got.reasons
    assert payload["action"] == "PROBE"


def test_active_circuit_does_not_touch_non_entry_actions(tmp_path):
    """熔断只阻断**新开仓**。WATCH / NO_TRADE 已经是"不开"，不需要也不该被改写理由。"""
    ledger = make_ledger(tmp_path, [close_row(net_pnl_full=-200.0, experiment_id=None)])
    state = main_channel_war_fund_circuit_state(
        config=EntryChainConfig(main_channel_war_fund_loss_limit=-150.0),
        ledger=ledger,
    )

    for action in ("WATCH", "NO_TRADE"):
        decision = entry_decision(action=action)
        got, _ = apply_main_channel_war_fund_circuit(
            decision=decision,
            decision_payload={"action": action, "symbol": "SOLUSDT"},
            circuit=state,
        )
        assert got.action == action
        assert "MAIN_CHANNEL_WAR_FUND_CIRCUIT" not in got.reasons


# ---------------------------------------------------------------- 4. 默认值


def test_config_default_is_minus_150_and_documented():
    """默认值与 team-lead 规格一致；同时锁住"负数才生效"的方向。"""
    config = EntryChainConfig()

    assert config.main_channel_war_fund_loss_limit == -150.0
    assert config.net_beta_enforcement is False


def test_shipped_shadow_config_carries_both_new_keys():
    """生产影子配置必须显式写出两个新键，否则"配了没有"永远靠猜。"""
    path = Path(__file__).resolve().parents[1] / "configs" / "entry_chain.dry_run_regime_shadow.json"
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["main_channel_war_fund_loss_limit"] == -150.0
    assert payload["net_beta_enforcement"] is False
    # 显式写出后仍必须能被 from_mapping 吃下（防"加了键却没加字段"）
    config = EntryChainConfig.from_mapping(payload)
    assert config.main_channel_war_fund_loss_limit == -150.0
    assert config.net_beta_enforcement is False


# ---------------------------------------------------------------- 5. F2: net_beta 门禁


def paper_position(*, symbol: str, side: str, notional: float, remaining_fraction: float = 1.0) -> PaperPosition:
    return PaperPosition(
        symbol=symbol,
        side=side,
        entry_time=1,
        entry_price=100.0,
        quantity=notional / 100.0,
        notional=notional,
        leverage=1,
        stop_price=95.0,
        tp_prices=[105.0, 110.0, 115.0],
        tp_fractions=[0.4, 0.35, 0.25],
        tp_consumed=[0, 0, 0],
        remaining_fraction=remaining_fraction,
        realized_pnl=0.0,
        realized_margin_pnl=0.0,
        entry_fee=0.0,
        entry_slippage=0.0,
        last_price=100.0,
        best_price=100.0,
        max_favorable_r_observed=0.0,
        hold_bars=0,
        last_processed_kline_ts=1,
        score=88.0,
        reasons=["FIB_PA_ARCHITECTURE_WEIGHTS"],
    )


def ledger_with_positions(tmp_path: Path, positions: dict[str, PaperPosition]) -> PaperTradingLedger:
    ledger = PaperTradingLedger(tmp_path, state_dir=tmp_path)
    ledger.positions.update(positions)
    return ledger


def test_net_beta_gate_is_a_noop_when_disabled(tmp_path):
    """默认关闭时**连算都不算**：payload 里不应出现诊断键。"""
    ledger = ledger_with_positions(
        tmp_path, {"SOLUSDT": paper_position(symbol="SOLUSDT", side="LONG", notional=9_000.0)}
    )
    decision = entry_decision(action="PROBE")

    got, payload = apply_net_beta_entry_gate(
        decision=decision,
        decision_payload={"action": "PROBE", "symbol": "SOLUSDT"},
        config=EntryChainConfig(net_beta_enforcement=False),
        ledger=ledger,
    )

    assert got is decision
    assert got.action == "PROBE"
    assert "net_beta_entry_gate" not in payload
    assert "NET_BETA_EXCEEDED" not in got.reasons


def test_net_beta_gate_blocks_when_pre_trade_exposure_exceeds_cap(tmp_path):
    # SOLUSDT beta=1.25，名义 6000 / equity 10000 → net_beta = +0.75 > 0.50
    ledger = ledger_with_positions(
        tmp_path, {"SOLUSDT": paper_position(symbol="SOLUSDT", side="LONG", notional=6_000.0)}
    )

    blocked, payload = apply_net_beta_entry_gate(
        decision=entry_decision(action="DIRECT"),
        decision_payload={"action": "DIRECT", "symbol": "BNBUSDT", "notional_hint": 200.0},
        config=EntryChainConfig(net_beta_enforcement=True),
        ledger=ledger,
    )

    assert blocked.action == "WATCH"
    assert blocked.risk_allowed is False
    assert blocked.notional_hint == 0.0
    assert "NET_BETA_EXCEEDED" in blocked.reasons
    assert payload["net_beta_entry_gate"]["cap"] == NET_BETA_EXPOSURE_CAP_PCT
    assert payload["net_beta_entry_gate"]["value"] == 0.75


def test_net_beta_gate_allows_when_within_cap_and_records_diagnostics(tmp_path):
    # SOLUSDT beta=1.25，名义 1000 / equity 10000 → net_beta = +0.125 <= 0.50
    ledger = ledger_with_positions(
        tmp_path, {"SOLUSDT": paper_position(symbol="SOLUSDT", side="LONG", notional=1_000.0)}
    )
    decision = entry_decision(action="PROBE")

    got, payload = apply_net_beta_entry_gate(
        decision=decision,
        decision_payload={"action": "PROBE", "symbol": "BNBUSDT"},
        config=EntryChainConfig(net_beta_enforcement=True),
        ledger=ledger,
    )

    assert got.action == "PROBE"
    assert "NET_BETA_EXCEEDED" not in got.reasons
    assert payload["net_beta_entry_gate"]["value"] == 0.125


def test_net_beta_gate_uses_absolute_value_for_short_books(tmp_path):
    """空头组合同样是单边风险：门限看 |net_beta|，不是看符号。"""
    # DOGEUSDT beta=1.30，SHORT 6000 → net_beta = -0.78，绝对值超限
    ledger = ledger_with_positions(
        tmp_path, {"DOGEUSDT": paper_position(symbol="DOGEUSDT", side="SHORT", notional=6_000.0)}
    )

    blocked, _ = apply_net_beta_entry_gate(
        decision=entry_decision(action="PROBE"),
        decision_payload={"action": "PROBE", "symbol": "BNBUSDT"},
        config=EntryChainConfig(net_beta_enforcement=True),
        ledger=ledger,
    )

    assert blocked.action == "WATCH"
    assert "NET_BETA_EXCEEDED" in blocked.reasons


def test_net_beta_gate_leaves_experiment_channel_alone(tmp_path):
    ledger = ledger_with_positions(
        tmp_path, {"SOLUSDT": paper_position(symbol="SOLUSDT", side="LONG", notional=9_000.0)}
    )
    decision = entry_decision(action="PROBE", experiment_id=FOUR_QUADRANT)

    got, payload = apply_net_beta_entry_gate(
        decision=decision,
        decision_payload={"action": "PROBE", "symbol": "SOLUSDT", "experiment_id": FOUR_QUADRANT},
        config=EntryChainConfig(net_beta_enforcement=True),
        ledger=ledger,
    )

    assert got.action == "PROBE"
    assert "net_beta_entry_gate" not in payload


# ---------------------------------------------------------------- 6. summary 落盘


def test_summary_carries_circuit_block_and_keeps_config_echo_types(tmp_path):
    """端到端跑一次 `--once`，锁住 summary 里两个状态块的**类型**。

    为什么要跑进程而不是只调函数：`dry_run_assumptions(config)` 与主循环里的
    `summary.assumptions = {...}` 会往同一个 dict 写键。一旦两处用同一个键名塞不同类型
    （bool 回显 vs dict 快照），summary 的读者就分不清拿到的是开关还是状态——
    这正是本次改动差点犯的错，用一条进程级断言把它钉住。
    """
    result = subprocess.run(
        [
            sys.executable,
            "scripts/run_live_dry_run.py",
            "--config",
            "configs/entry_chain.dry_run_conservative.json",
            "--once",
            "--output-dir",
            str(tmp_path),
            "--symbols",
            "BNBUSDT",
        ],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    assert "dry_run_completed" in result.stdout

    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assumptions = summary["dry_run_assumptions"]

    # 配置回显：两个新键必须以配置的原类型出现
    assert assumptions["main_channel_war_fund_loss_limit"] == -150.0
    assert assumptions["net_beta_enforcement"] is False

    # 状态块：熔断必须报出 enabled/active/limit/累计值四个字段
    circuit = assumptions["main_channel_war_fund_circuit"]
    assert set(circuit) == {"enabled", "active", "limit", "cumulative_realized_pnl"}
    assert circuit["enabled"] is True
    assert circuit["active"] is False
    assert circuit["limit"] == -150.0

    # net_beta 状态块用 `_state` 后缀，不与配置回显的 bool 撞名
    assert assumptions["net_beta_enforcement_state"]["enabled"] is False
    assert assumptions["net_beta_enforcement_state"]["cap_pct"] == NET_BETA_EXPOSURE_CAP_PCT

    # 每条决策都带熔断状态块
    decisions = [
        json.loads(line)
        for line in (tmp_path / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert decisions
    for row in decisions:
        assert row["main_channel_war_fund_circuit"]["blocked_this_decision"] is False
