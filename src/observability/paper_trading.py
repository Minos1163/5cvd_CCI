from __future__ import annotations

import json
import math
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping

from src.backtest.fee_model import fee
from src.observability.exit_spec import CANONICAL_EXIT_SPEC


INITIAL_EQUITY = 10_000.0
FEE_BPS = 5.0
SLIPPAGE_BPS = 5.0
ATR_STOP_MULT = 1.5
MIN_STOP_PCT = 0.005
MAX_STOP_PCT = 0.03
# 出场三段参数收敛到唯一 spec（src/observability/exit_spec.py）。
# 保留模块级别名，既有引用点（TP_LEVELS[0] / COST_BREAKEVEN_CHECK_BARS 等）全部不变。
MAX_HOLD_BARS = CANONICAL_EXIT_SPEC.max_hold_bars
COST_BREAKEVEN_CHECK_BARS = MAX_HOLD_BARS // 4
COST_BREAKEVEN_BUFFER_MULT = 0.5
TP_LEVELS = CANONICAL_EXIT_SPEC.tp_levels
TP_FRACTIONS = CANONICAL_EXIT_SPEC.tp_fractions

# PnL 口径版本(2026-10-31 评审 P0):
#   v1 -> 事件里的 net_pnl 只扣出场成本(建仓成本在开仓时一次性记入 realized_pnl,
#         不出现在任何 PAPER_CLOSE/REDUCE 行里),分维度表因此与权益口径差一个建仓成本;
#   v2 -> 额外落 entry_cost / exit_cost / net_pnl_full,使"分维度表合计 == 权益变动"
#         可以直接用单行事件复算。旧字段一律保留,不改任何权益计算。
PNL_SCHEMA_VERSION = 2

# 口径声明的**唯一**字面量。四处事件/汇总原本各抄一遍同一字符串，
# 任一处改错都会让"同一批交易对不上账"变成静默错误。引用此常量后，
# tests/test_run_manifest.py::test_pnl_accounting_mode_is_single_sourced 会守住它。
PNL_ACCOUNTING_MODE = "notional_primary_margin_reporting"

# R-04 止损来源（provenance）：区分"真·初始止损"与被保本/移动止损收紧后的保护性出场。
STOP_PROVENANCE_VALUES = frozenset(
    {"INITIAL", "Q2_BREAKEVEN", "EARLY_BREAKEVEN", "POST_TP_BE", "POST_TP_TRAIL"}
)
EXIT_REASON_SCHEMA_VERSION = "exit-reason-v2"
STOP_CLASS_TRUE_INITIAL = "TRUE_INITIAL_STOP"
STOP_CLASS_PROTECTIVE_BE = "PROTECTIVE_BREAKEVEN_STOP"
STOP_CLASS_NOT_STOP_EXIT = "NOT_STOP_EXIT"


def is_true_initial_stop_close(row: Mapping[str, Any]) -> bool:
    """判断一条账本事件/平仓记录是否为真初始止损平仓。

    优先级：
      1. 带 `event` 且不是 `PAPER_CLOSE`（例如 PAPER_REDUCE / PAPER_OPEN）→ False；
      2. 显式 `stop_class_v2` 存在时按 `== "TRUE_INITIAL_STOP"` 判定；
      3. `stop_provenance` 非空时要求 `provenance == "INITIAL"` 且 reason 为 `INITIAL_STOP_HIT`
         —— 即便旧 reason 字段误写 INITIAL_STOP_HIT，只要 provenance 是 Q2_BREAKEVEN 等就返回 False；
      4. 历史 v1 行（无上述新字段）回退按 `reason == "INITIAL_STOP_HIT"` 判定，
         历史侧车重分类由离线 sidecar 处理，不在原始行篡改。
    """
    if "event" in row and row.get("event") != "PAPER_CLOSE":
        return False
    if "stop_class_v2" in row:
        return row.get("stop_class_v2") == STOP_CLASS_TRUE_INITIAL
    prov = row.get("stop_provenance")
    if prov is not None and prov != "":
        return prov == "INITIAL" and row.get("reason") == "INITIAL_STOP_HIT"
    return row.get("reason") == "INITIAL_STOP_HIT"


def _resolve_stop_pct(
    decision_payload: Mapping[str, Any],
    min_stop_pct: float = MIN_STOP_PCT,
    max_stop_pct: float = MAX_STOP_PCT,
) -> tuple[float, str]:
    """决定本笔止损宽度。

    优先级(2026-10-19 stop_pct 下限影子实验):
      1. decision_payload["stop_pct"] 或 metadata.risk_budget.stop_pct —— 策略侧算出的止损,
         这样建仓仓位与出场止损用的是同一个数字;
      2. 退回 atr_pct × ATR_STOP_MULT,再 clamp 到 [min_stop_pct, max_stop_pct]。
    历史实现只走第 2 条,导致 context.stop_pct(配置上限 0.04)与账本止损(硬编码 0.03)不一致:
    atr×1.5 ∈ (0.03, 0.04) 时建仓按 3–4% 算仓位、出场按 3% 止损。
    """
    override = _positive_float(decision_payload.get("stop_pct"))
    source = "payload"
    if override is None:
        metadata = decision_payload.get("metadata")
        if isinstance(metadata, Mapping):
            budget = metadata.get("risk_budget")
            if isinstance(budget, Mapping):
                override = _positive_float(budget.get("stop_pct"))
                if override is not None:
                    source = "payload.risk_budget"
    if override is not None:
        return max(min_stop_pct, min(max_stop_pct, override)), source
    entry_context = decision_payload.get("entry_context")
    atr_pct = 0.0
    if isinstance(entry_context, Mapping):
        atr_pct = max(0.0, float(entry_context.get("atr_pct") or 0.0))
    stop_pct = max(min_stop_pct, min(max_stop_pct, atr_pct * ATR_STOP_MULT if atr_pct > 0 else 0.01))
    return stop_pct, "atr"


def _resolve_entry_channel(decision_payload: Mapping[str, Any]) -> str | None:
    """主账本交易的可观测性(08-31 评审 6.2):显式 entry_channel 优先;
    缺失时按 action 标注主路径(main_direct / main_probe),消除 null 盲区。
    """
    explicit = decision_payload.get("entry_channel")
    if explicit:
        return str(explicit)
    action = str(decision_payload.get("action") or "").upper()
    if action == "DIRECT":
        return "main_direct"
    if action == "PROBE":
        return "main_probe"
    return None


@dataclass(frozen=True)
class PaperExitConfig:
    mode: str = "legacy"
    trend_trigger_r: float = 1.5
    trailing_r_mult: float = 1.0
    early_breakeven_enabled: bool = False
    early_breakeven_trigger_r: float = 1.0
    # 防御性覆盖层(Q3 减半 / Q4 全平)。pure_ladder 臂把它关掉,
    # 以隔离"防御层"对 R 分布的影响(2026-10-31 实施)。
    defensive_overlay: bool = True
    # 止损宽度上下限的单一来源:由 EntryChainConfig.min_stop_pct/max_stop_pct 传入,
    # 避免「建仓按 4% 算仓位、出场按 3% 止损」的口径分裂
    min_stop_pct: float = MIN_STOP_PCT
    max_stop_pct: float = MAX_STOP_PCT
    # P0 Task 7:出场三段参数改为可按仓位注入，默认取 canonical spec
    # （== 原模块常量，故默认行为逐字段不变）。
    tp_levels: tuple[float, float, float] = CANONICAL_EXIT_SPEC.tp_levels
    tp_fractions: tuple[float, float, float] = CANONICAL_EXIT_SPEC.tp_fractions
    max_hold_bars: int = CANONICAL_EXIT_SPEC.max_hold_bars
    # R-17/R-00：True 时账本强制使用自身 exit_config.mode，忽略 decision_payload["exit_mode"]
    # 及仓位打开后的 position.exit_mode 篡改（AB 实验臂传 True 防装置污染）。
    enforce_ledger_exit_mode: bool = False
    # R-04：True 时启用止损 provenance 追踪与 INITIAL/BREAKEVEN reason 纠偏并在事件附加 v2 字段；
    # False 时完全恢复旧行为，paper_trades.jsonl 不新增任何 provenance 键（逐字节兼容 HEAD）。
    provenance_v2_enabled: bool = True


@dataclass
class PaperPosition:
    symbol: str
    side: str
    entry_time: int
    entry_price: float
    quantity: float
    notional: float
    leverage: int
    stop_price: float
    tp_prices: list[float]
    tp_fractions: list[float]
    tp_consumed: list[int]
    remaining_fraction: float
    realized_pnl: float
    realized_margin_pnl: float
    entry_fee: float
    entry_slippage: float
    last_price: float
    best_price: float
    max_favorable_r_observed: float
    hold_bars: int
    last_processed_kline_ts: int
    score: float
    reasons: list[str]
    exit_mode: str = "legacy"
    scout_mission: str | None = None
    experiment_id: str | None = None
    entry_channel: str | None = None
    source_quadrant: str | None = None
    q3_reduced: bool = False
    q4_streak: int = 0
    stop_pct: float = 0.0
    # 事件配对键: OPEN/REDUCE/CLOSE 三类事件共用的稳定仓位标识。
    # 旧 paper_positions.json 无此键时由默认值兜底,保持向后兼容。
    position_id: str = ""
    # 开仓时的动作（"PROBE" / "DIRECT"），供"仅对 probe 生效"的规则判定（P1-4）。
    # 旧状态文件无此键 → 空串 → 所有按 action 分流的规则一律不生效（向后兼容）。
    action: str = ""
    # 该仓位专用的成本保本超时 bar 数（P1-4）。0 = 用全局默认 `max_hold_bars // 4`。
    # 在开仓时一次性算好并落盘，避免后续配置漂移让同一仓位中途换规则。
    cost_timeout_bars: int = 0
    # R-04 止损 provenance：初始止损价、当前止损来源与移动历史。
    # 默认值保证旧快照 / 直接构造 PaperPosition 的向后兼容。
    initial_stop_price: float = 0.0
    stop_provenance: str = "INITIAL"
    stop_history: list = field(default_factory=list)


@dataclass(frozen=True)
class PortfolioStateSnapshot:
    active_symbols: set[str]
    open_position_count: int
    total_exposure_pct: float
    same_direction_long_pct: float
    same_direction_short_pct: float
    daily_trades_by_symbol: dict[str, int]
    portfolio_trades_today: int
    daily_profit_pct: float
    symbol_exposure_pct: dict[str, float]


class PaperTradingLedger:
    def __init__(
        self,
        output_dir: str | Path,
        *,
        state_dir: str | Path | None = None,
        initial_equity: float = INITIAL_EQUITY,
        exit_config: PaperExitConfig | None = None,
        ledger_id: str = "main",
        manage_pool_external_positions: bool = False,
    ) -> None:
        # 账本标识（2026-11-14 评审 §14 P0 A6）：主账本 "main"，AB 三臂各自命名，
        # scout_micro 单独一本。只写进 PAPER_* 事件的 `ledger_id` 字段，纯新增，
        # 读取侧不依赖；不参与任何盈亏/仓位计算。
        # 动机：五本账本共用同一套事件 schema，合并分析时只能靠目录名区分，
        # 一旦文件被拷出目录（或从 VPS 汇总到本地）就无法判断某行属于哪本账。
        self.ledger_id = str(ledger_id or "main")
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir = Path(state_dir) if state_dir is not None else self.output_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.exit_config = exit_config or PaperExitConfig()
        self.manage_pool_external_positions = bool(manage_pool_external_positions)
        (self.output_dir / "paper_trades.jsonl").touch(exist_ok=True)
        if self.state_dir != self.output_dir:
            (self.state_dir / "paper_trades.jsonl").touch(exist_ok=True)
        self.initial_equity = initial_equity
        self.derived_margin_backfill_count = 0
        self.positions: dict[str, PaperPosition] = self._load_positions()
        self.realized_pnl = 0.0
        self.realized_margin_pnl = 0.0
        self.closed_trade_pnls: list[float] = []
        self.closed_trade_margin_pnls: list[float] = []
        # 保证金口径的"收益率"(净额 / 已用保证金),用于替代被杠杆双计的 margin_pnl
        self.closed_trade_margin_returns: list[float] = []
        self.equity_peak = initial_equity
        self.max_drawdown = 0.0
        self._load_equity()

    def on_decision(
        self,
        *,
        symbol: str,
        decision_payload: Mapping[str, Any],
        draft_payload: Mapping[str, Any],
        kline: Mapping[str, Any],
        timestamp: int,
    ) -> list[str]:
        events: list[str] = []
        if symbol in self.positions:
            events.extend(self._update_position(symbol, kline, timestamp, decision_payload))
        if draft_payload.get("approved") and symbol not in self.positions:
            opened = self._open_position(symbol, decision_payload, draft_payload, kline, timestamp)
            if opened:
                events.append(f"PAPER_OPEN:{symbol}:{opened.side}@{opened.entry_price:.8f}")
        self._write_snapshots(timestamp)
        return events

    def update_position_only(
        self,
        symbol: str,
        kline: Mapping[str, Any],
        timestamp: int,
        decision_payload: Mapping[str, Any] | None = None,
    ) -> list[str]:
        """R-05：只更新已有持仓的出场状态，绝不开新仓。

        池外 symbol 直接返回 []；high/low/close 缺失、非正、NaN/Inf 时不触碰 last_price、
        直接返回 []。decision_payload 传空时 quadrant 为空，Q2/Q3/Q4 overlay 不触发，
        也绝不进入任何入场决策链。
        """
        if symbol not in self.positions:
            return []
        if not isinstance(kline, Mapping):
            return []
        high, low, close = kline.get("high"), kline.get("low"), kline.get("close")
        for value in (high, low, close):
            if _positive_float(value) is None or not math.isfinite(float(value)):
                return []
        events = self._update_position(symbol, kline, timestamp, decision_payload or {})
        self._write_snapshots(timestamp)
        return events

    def stale_mark_report(self, timestamp: int, *, max_age_seconds: int = 1800) -> dict[str, Any]:
        """R-05：仓位标记价新鲜度报告与可用于风险预算的保守未实现盈亏。

        陈旧判定：`timestamp - last_processed_kline_ts > max_age_seconds`。
        预算口径（保守）：
          reliable = Σ 新鲜仓位 u + Σ 陈旧仓位 min(0, u)
        即陈旧仓位的正浮盈一律不计入风险预算，而陈旧仓位的负浮亏保守保留（防止隐藏亏损）。
        `stale_unrealized_pnl_excluded` 标记该陈旧仓位的浮盈是否因此被排除（stale 且 u > 0）。
        """
        positions_info: dict[str, dict[str, Any]] = {}
        total_u = 0.0
        reliable_u = 0.0
        for symbol, position in self.positions.items():
            last_ts = int(position.last_processed_kline_ts)
            age = int(timestamp) - last_ts
            is_stale = age > int(max_age_seconds)
            u = _position_unrealized_pnl(position)
            total_u += u
            if is_stale:
                reliable_u += min(0.0, u)
            else:
                reliable_u += u
            positions_info[symbol] = {
                "status": "POSITION_MARK_STALE" if is_stale else "LIVE_MARK",
                "mark_age_seconds": age,
                "last_price": position.last_price,
                "last_processed_kline_ts": last_ts,
                "stale_unrealized_pnl_excluded": bool(is_stale and u > 0.0),
                "unrealized_pnl_at_stale_mark": u,
            }
        return {
            "schema": "position-mark-stale-v1",
            "timestamp": timestamp,
            "max_age_seconds": max_age_seconds,
            "positions": positions_info,
            "total_unrealized_pnl": total_u,
            "reliable_unrealized_pnl_for_budget": reliable_u,
        }

    def _open_position(
        self,
        symbol: str,
        decision_payload: Mapping[str, Any],
        draft_payload: Mapping[str, Any],
        kline: Mapping[str, Any],
        timestamp: int,
    ) -> PaperPosition | None:
        request = draft_payload.get("request")
        if not isinstance(request, Mapping):
            return None
        price = _positive_float(kline.get("close")) or _positive_float(request.get("price"))
        quantity = _positive_float(request.get("quantity"))
        if price is None or quantity is None:
            return None
        side = str(request.get("position_side") or decision_payload.get("side") or "").upper()
        if side not in {"LONG", "SHORT"}:
            return None
        stop_pct, stop_source = _resolve_stop_pct(
            decision_payload, self.exit_config.min_stop_pct, self.exit_config.max_stop_pct
        )
        risk_distance = price * stop_pct
        stop_price = price - risk_distance if side == "LONG" else price + risk_distance
        tp_prices = [price + risk_distance * level if side == "LONG" else price - risk_distance * level for level in self.exit_config.tp_levels]
        notional = price * quantity
        position_id = f"{symbol}:{int(timestamp)}:{side}"
        action = str(decision_payload.get("action") or "").upper()
        cost_timeout_bars = _resolve_cost_timeout_bars(
            action=action,
            stop_pct=stop_pct,
            adaptive_enabled=bool(decision_payload.get("probe_cost_timeout_adaptive")),
        )
        position = PaperPosition(
            symbol=symbol,
            side=side,
            entry_time=timestamp,
            entry_price=price,
            quantity=quantity,
            notional=notional,
            leverage=int(decision_payload.get("leverage") or 1),
            stop_price=stop_price,
            tp_prices=tp_prices,
            tp_fractions=list(self.exit_config.tp_fractions),
            tp_consumed=[],
            remaining_fraction=1.0,
            realized_pnl=-(fee(notional, FEE_BPS) + fee(notional, SLIPPAGE_BPS)),
            realized_margin_pnl=-(fee(notional, FEE_BPS) + fee(notional, SLIPPAGE_BPS)) * int(decision_payload.get("leverage") or 1),
            entry_fee=fee(notional, FEE_BPS),
            entry_slippage=fee(notional, SLIPPAGE_BPS),
            last_price=price,
            best_price=price,
            max_favorable_r_observed=0.0,
            hold_bars=0,
            last_processed_kline_ts=timestamp,
            score=float(decision_payload.get("score") or 0.0),
            reasons=[str(item) for item in decision_payload.get("reasons", [])],
            exit_mode=(
                self.exit_config.mode
                if self.exit_config.enforce_ledger_exit_mode
                else str(decision_payload.get("exit_mode") or self.exit_config.mode)
            ),
            scout_mission=str(decision_payload.get("scout_mission")) if decision_payload.get("scout_mission") else None,
            experiment_id=str(decision_payload.get("experiment_id")) if decision_payload.get("experiment_id") else None,
            entry_channel=_resolve_entry_channel(decision_payload),
            source_quadrant=str(decision_payload.get("source_quadrant") or decision_payload.get("quadrant")) if (decision_payload.get("source_quadrant") or decision_payload.get("quadrant")) else None,
            q3_reduced=False,
            q4_streak=0,
            stop_pct=stop_pct,
            position_id=position_id,
            action=action,
            cost_timeout_bars=cost_timeout_bars,
            initial_stop_price=stop_price,
            stop_provenance="INITIAL",
            stop_history=[],
        )
        self.positions[symbol] = position
        self.realized_pnl += position.realized_pnl
        self.realized_margin_pnl += position.realized_margin_pnl
        open_event = {
                "timestamp": timestamp,
                "event": "PAPER_OPEN",
                "symbol": symbol,
                "side": side,
                "price": price,
                "quantity": quantity,
                "notional": notional,
                "leverage": position.leverage,
                "margin_used": _margin_used(notional, position.leverage),
                "fee": position.entry_fee,
                "slippage": position.entry_slippage,
                "notional_pnl": position.realized_pnl,
                "margin_pnl": position.realized_margin_pnl,
                "pnl_accounting_mode": PNL_ACCOUNTING_MODE,
                "score": position.score,
                "reasons": position.reasons,
                "stop_pct": stop_pct,
                "stop_source": stop_source,
                "risk_distance": risk_distance,
                "stop_price": stop_price,
                "tp_prices": list(tp_prices),
                "exit_mode": position.exit_mode,
                "scout_mission": position.scout_mission,
                "experiment_id": position.experiment_id,
                "entry_channel": position.entry_channel,
                "source_quadrant": position.source_quadrant,
                "max_favorable_r_observed": position.max_favorable_r_observed,
                # --- 配对键与成本口径(纯增量,不改任何计算) ---
                "position_id": position.position_id,
                "entry_price": position.entry_price,
                "entry_time": position.entry_time,
                "fee_bps": FEE_BPS,
                "slippage_bps": SLIPPAGE_BPS,
                "cost_source": "constant_assumption",
        }
        if self.exit_config.provenance_v2_enabled:
            open_event.update(
                {
                    "initial_stop_price": position.initial_stop_price,
                    "stop_provenance": "INITIAL",
                    "exit_reason_schema_version": EXIT_REASON_SCHEMA_VERSION,
                }
            )
        self._append_trade_event(open_event)
        return position

    def _update_position(self, symbol: str, kline: Mapping[str, Any], timestamp: int, decision_payload: Mapping[str, Any] | None = None) -> list[str]:
        position = self.positions[symbol]
        high = _positive_float(kline.get("high"))
        low = _positive_float(kline.get("low"))
        close = _positive_float(kline.get("close"))
        if high is None or low is None or close is None:
            return []
        if timestamp <= position.entry_time or timestamp <= position.last_processed_kline_ts:
            return []

        position.last_price = close
        _update_best_price(position, high, low)
        _update_max_favorable_r_observed(position, self.exit_config.tp_levels[0])
        eb_move = _apply_early_breakeven(position, self._position_exit_config(position))
        self._record_stop_move(position, eb_move, timestamp, "early_breakeven_trigger")
        if position.tp_consumed:
            tp_move = _apply_post_tp_stop(position, self._position_exit_config(position))
            self._record_stop_move(position, tp_move, timestamp, _post_tp_rule(tp_move))
        position.hold_bars += 1
        position.last_processed_kline_ts = timestamp
        events: list[str] = []
        if _stop_hit(position.side, high, low, position.stop_price):
            prov = position.stop_provenance
            if self.exit_config.provenance_v2_enabled:
                reason = "INITIAL_STOP_HIT" if prov == "INITIAL" else "BREAKEVEN_STOP_HIT"
            else:
                reason = _stop_exit_reason(position)
            net = self._close_fraction(
                position,
                timestamp,
                position.stop_price,
                position.remaining_fraction,
                reason,
                extra_fields=self._provenance_extra_fields(
                    position, reason=reason, is_stop=True, triggered_prov=prov
                ),
            )
            events.append(f"PAPER_CLOSE:{symbol}:{reason}:{net:.4f}")
            self.positions.pop(symbol, None)
        else:
            _update_q4_streak(position, decision_payload)
            q2_move = _apply_q2_stop_tightening(position, decision_payload)
            self._record_stop_move(position, q2_move, timestamp, "q2_breakeven_tightening")
            overlay = self._position_exit_config(position).defensive_overlay
            if overlay and _q4_defensive_exit(position, close):
                reason = "Q4_DEFENSIVE_EXIT"
                net = self._close_fraction(
                    position,
                    timestamp,
                    close,
                    position.remaining_fraction,
                    reason,
                    extra_fields=self._provenance_extra_fields(position, reason=reason),
                )
                events.append(f"PAPER_CLOSE:{symbol}:Q4_DEFENSIVE_EXIT:{net:.4f}")
                self.positions.pop(symbol, None)
                return events
            if overlay and _q3_defensive_reduce(position, decision_payload):
                fraction = min(position.remaining_fraction, 0.5)
                reason = "Q3_DEFENSIVE_REDUCE"
                net = self._close_fraction(
                    position,
                    timestamp,
                    close,
                    fraction,
                    reason,
                    extra_fields=self._provenance_extra_fields(position, reason=reason),
                )
                position.q3_reduced = True
                events.append(f"PAPER_REDUCE:{symbol}:Q3_DEFENSIVE_REDUCE:{net:.4f}")
                if position.remaining_fraction <= 0:
                    self.positions.pop(symbol, None)
                return events
            consumed = set(position.tp_consumed)
            for index, tp_price in enumerate(list(position.tp_prices)):
                if position.remaining_fraction <= 0:
                    break
                if index in consumed:
                    continue
                if _tp_hit(position.side, high, low, tp_price):
                    fraction = min(position.remaining_fraction, position.tp_fractions[index])
                    position.tp_consumed.append(index)
                    reason = f"TP{index + 1}_HIT"
                    net = self._close_fraction(
                        position,
                        timestamp,
                        tp_price,
                        fraction,
                        reason,
                        extra_fields=self._provenance_extra_fields(position, reason=reason),
                    )
                    events.append(f"PAPER_REDUCE:{symbol}:TP{index + 1}_HIT:{net:.4f}")
                    if index == 0:
                        post_move = _apply_post_tp_stop(position, self._position_exit_config(position))
                        self._record_stop_move(position, post_move, timestamp, _post_tp_rule(post_move))
                    break
            if position.remaining_fraction <= 0:
                self.positions.pop(symbol, None)
            elif _cost_breakeven_timeout(
                position,
                close,
                check_bars=_position_cost_timeout_bars(position, self.exit_config.max_hold_bars),
            ):
                reason = "COST_BREAKEVEN_TIMEOUT"
                net = self._close_fraction(
                    position,
                    timestamp,
                    close,
                    position.remaining_fraction,
                    reason,
                    extra_fields=self._provenance_extra_fields(position, reason=reason),
                )
                events.append(f"PAPER_CLOSE:{symbol}:COST_BREAKEVEN_TIMEOUT:{net:.4f}")
                self.positions.pop(symbol, None)
            elif position.hold_bars >= self.exit_config.max_hold_bars:
                reason = "MAX_HOLD_EXIT"
                net = self._close_fraction(
                    position,
                    timestamp,
                    close,
                    position.remaining_fraction,
                    reason,
                    extra_fields=self._provenance_extra_fields(position, reason=reason),
                )
                events.append(f"PAPER_CLOSE:{symbol}:MAX_HOLD_EXIT:{net:.4f}")
                self.positions.pop(symbol, None)
        return events

    def _record_stop_move(
        self,
        position: PaperPosition,
        move: tuple[float, float, str] | None,
        timestamp: int,
        rule: str,
    ) -> None:
        """把 helper 已执行的止损收紧写入 provenance / stop_history（不改 stop_price 数值逻辑）。"""
        if not move:
            return
        old_stop, new_stop, provenance = move
        _append_stop_move_record(position, old_stop, new_stop, provenance, timestamp, rule)

    def _provenance_extra_fields(
        self,
        position: PaperPosition,
        *,
        reason: str,
        is_stop: bool = False,
        triggered_prov: str | None = None,
    ) -> dict[str, Any] | None:
        if not self.exit_config.provenance_v2_enabled:
            return None
        prov = position.stop_provenance
        if is_stop:
            effective_prov = triggered_prov if triggered_prov is not None else prov
            is_true_initial = effective_prov == "INITIAL"
            return {
                "initial_stop_price": position.initial_stop_price,
                "stop_provenance": effective_prov,
                "triggered_stop_provenance": effective_prov,
                "stop_class_v2": STOP_CLASS_TRUE_INITIAL if is_true_initial else STOP_CLASS_PROTECTIVE_BE,
                "exit_reason_schema_version": EXIT_REASON_SCHEMA_VERSION,
                "stop_history": [dict(item) for item in position.stop_history],
            }
        return {
            "initial_stop_price": position.initial_stop_price,
            "stop_provenance": prov,
            "exit_reason_schema_version": EXIT_REASON_SCHEMA_VERSION,
            "stop_class_v2": STOP_CLASS_NOT_STOP_EXIT,
        }

    def _position_exit_config(self, position: PaperPosition) -> PaperExitConfig:
        # 必须逐字段透传：漏一个字段就会让"按仓位覆盖"被静默还原成默认值。
        mode = (
            self.exit_config.mode
            if self.exit_config.enforce_ledger_exit_mode
            else (position.exit_mode or self.exit_config.mode)
        )
        return PaperExitConfig(
            mode=mode,
            trend_trigger_r=self.exit_config.trend_trigger_r,
            trailing_r_mult=self.exit_config.trailing_r_mult,
            early_breakeven_enabled=self.exit_config.early_breakeven_enabled,
            early_breakeven_trigger_r=self.exit_config.early_breakeven_trigger_r,
            defensive_overlay=self.exit_config.defensive_overlay,
            min_stop_pct=self.exit_config.min_stop_pct,
            max_stop_pct=self.exit_config.max_stop_pct,
            tp_levels=self.exit_config.tp_levels,
            tp_fractions=self.exit_config.tp_fractions,
            max_hold_bars=self.exit_config.max_hold_bars,
            enforce_ledger_exit_mode=self.exit_config.enforce_ledger_exit_mode,
            provenance_v2_enabled=self.exit_config.provenance_v2_enabled,
        )

    def _close_fraction(
        self,
        position: PaperPosition,
        timestamp: int,
        price: float,
        fraction: float,
        reason: str,
        *,
        extra_fields: Mapping[str, Any] | None = None,
    ) -> float:
        quantity = position.quantity * fraction
        gross = _gross_pnl(position.side, position.entry_price, price, quantity)
        exit_notional = abs(quantity * price)
        exit_fee = fee(exit_notional, FEE_BPS)
        exit_slippage = fee(exit_notional, SLIPPAGE_BPS)
        net = gross - exit_fee - exit_slippage
        # 建仓成本按本次平仓比例摊分,使 net_pnl_full 成为"这一笔交易在这个仓位上的
        # 完整盈亏",可以直接按任意维度加总后与权益变动对齐(2026-10-31 评审 P0-1)。
        entry_share = (position.entry_fee + position.entry_slippage) * fraction
        net_full = net - entry_share
        margin_net = net * max(1, int(position.leverage))
        position.realized_pnl += net
        position.realized_margin_pnl += margin_net
        position.remaining_fraction = round(max(0.0, position.remaining_fraction - fraction), 10)
        self.realized_pnl += net
        self.realized_margin_pnl += margin_net
        if position.remaining_fraction <= 0:
            self.closed_trade_pnls.append(position.realized_pnl)
            self.closed_trade_margin_pnls.append(position.realized_margin_pnl)
            margin_used_total = _margin_used(position.notional, position.leverage)
            if margin_used_total > 0:
                self.closed_trade_margin_returns.append(position.realized_pnl / margin_used_total)
        close_event = {
                "timestamp": timestamp,
                "event": "PAPER_CLOSE" if position.remaining_fraction <= 0 else "PAPER_REDUCE",
                "symbol": position.symbol,
                "side": position.side,
                "reason": reason,
                "price": price,
                "fraction": fraction,
                "quantity": quantity,
                "leverage": position.leverage,
                "margin_used": _margin_used(position.notional * fraction, position.leverage),
                "gross_pnl": gross,
                "fee": exit_fee,
                "slippage": exit_slippage,
                "net_pnl": net,
                "notional_pnl": net,
                "entry_cost": entry_share,
                "exit_cost": exit_fee + exit_slippage,
                "net_pnl_full": net_full,
                "pnl_schema_version": PNL_SCHEMA_VERSION,
                "margin_pnl": margin_net,
                "position_realized_pnl": position.realized_pnl,
                "position_margin_realized_pnl": position.realized_margin_pnl,
                "pnl_accounting_mode": PNL_ACCOUNTING_MODE,
                "remaining_fraction": position.remaining_fraction,
                "stop_pct": position.stop_pct,
                "stop_price": position.stop_price,
                "exit_mode": position.exit_mode,
                "scout_mission": position.scout_mission,
                "experiment_id": position.experiment_id,
                "entry_channel": position.entry_channel,
                "source_quadrant": position.source_quadrant,
                "max_favorable_r_observed": position.max_favorable_r_observed,
                # --- 配对键与成本口径(纯增量,不改任何计算) ---
                "position_id": position.position_id,
                "entry_price": position.entry_price,
                "entry_time": position.entry_time,
                "notional": position.notional,
                "notional_fraction": position.notional * fraction,
                "exit_notional": exit_notional,
                "fee_bps": FEE_BPS,
                "slippage_bps": SLIPPAGE_BPS,
                "cost_source": "constant_assumption",
        }
        if extra_fields:
            close_event.update(extra_fields)
        self._append_trade_event(close_event)
        return net

    def _write_snapshots(self, timestamp: int) -> None:
        updated_at = int(time.time())
        unrealized = self._unrealized_pnl()
        unrealized_margin = self._unrealized_margin_pnl()
        equity = self.initial_equity + self.realized_pnl + unrealized
        margin_equity = self.initial_equity + self.realized_margin_pnl + unrealized_margin
        self.equity_peak = max(self.equity_peak, equity)
        drawdown = 0.0 if self.equity_peak <= 0 else (self.equity_peak - equity) / self.equity_peak
        self.max_drawdown = max(self.max_drawdown, drawdown)
        self._write_json("paper_positions.json", {symbol: asdict(position) for symbol, position in self.positions.items()})
        self._write_json(
            "paper_equity.json",
            {
                "updated_at": updated_at,
                "timestamp": timestamp,
                "latest_kline_timestamp": timestamp,
                "initial_equity": self.initial_equity,
                "equity": equity,
                "margin_equity": margin_equity,
                "realized_pnl": self.realized_pnl,
                "realized_notional_pnl": self.realized_pnl,
                "realized_margin_pnl": self.realized_margin_pnl,
                "unrealized_pnl": unrealized,
                "unrealized_notional_pnl": unrealized,
                "unrealized_margin_pnl": unrealized_margin,
                "equity_peak": self.equity_peak,
                "max_drawdown": self.max_drawdown,
                "open_positions": len(self.positions),
                "pnl_accounting_mode": PNL_ACCOUNTING_MODE,
                "pnl_schema_version": PNL_SCHEMA_VERSION,
                "margin_pnl_status": "deprecated_leverage_double_count",
            },
        )
        self._write_json("paper_summary.json", self.summary(timestamp, equity, updated_at=updated_at))

    def summary(self, timestamp: int, equity: float | None = None, *, updated_at: int | None = None) -> dict[str, Any]:
        equity_value = equity if equity is not None else self.initial_equity + self.realized_pnl + self._unrealized_pnl()
        wins = [item for item in self.closed_trade_pnls if item > 0]
        losses = [item for item in self.closed_trade_pnls if item < 0]
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        win_rate = len(wins) / len(self.closed_trade_pnls) if self.closed_trade_pnls else 0.0
        avg_win = gross_profit / len(wins) if wins else 0.0
        avg_loss = gross_loss / len(losses) if losses else 0.0
        actual_payoff_ratio = avg_win / avg_loss if avg_loss > 0 else 0.0
        breakeven_payoff_ratio = (1.0 - win_rate) / win_rate if win_rate > 0 else 0.0
        payoff_ratio_health = actual_payoff_ratio / breakeven_payoff_ratio if breakeven_payoff_ratio > 0 else 0.0
        margin_wins = [item for item in self.closed_trade_margin_pnls if item > 0]
        margin_losses = [item for item in self.closed_trade_margin_pnls if item < 0]
        unrealized = self._unrealized_pnl()
        unrealized_margin = self._unrealized_margin_pnl()
        return {
            "updated_at": updated_at if updated_at is not None else int(time.time()),
            "timestamp": timestamp,
            "latest_kline_timestamp": timestamp,
            "initial_equity": self.initial_equity,
            "equity": equity_value,
            "margin_equity": self.initial_equity + self.realized_margin_pnl + unrealized_margin,
            "return_pct": (equity_value - self.initial_equity) / self.initial_equity if self.initial_equity else 0.0,
            "realized_pnl": self.realized_pnl,
            "realized_notional_pnl": self.realized_pnl,
            "realized_margin_pnl": self.realized_margin_pnl,
            "unrealized_pnl": unrealized,
            "unrealized_notional_pnl": unrealized,
            "unrealized_margin_pnl": unrealized_margin,
            "max_drawdown": self.max_drawdown,
            "trade_count": len(self.closed_trade_pnls),
            "open_positions": len(self.positions),
            "win_rate": win_rate,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "actual_payoff_ratio": actual_payoff_ratio,
            "breakeven_payoff_ratio": breakeven_payoff_ratio,
            "payoff_ratio_health": payoff_ratio_health,
            "profit_factor": gross_profit / gross_loss if gross_loss > 0 else (gross_profit if gross_profit > 0 else 0.0),
            "margin_profit_factor": (
                sum(margin_wins) / abs(sum(margin_losses))
                if sum(margin_losses) < 0
                else (sum(margin_wins) if margin_wins else 0.0)
            ),
            "exit_mode": self.exit_config.mode,
            "pnl_accounting_mode": PNL_ACCOUNTING_MODE,
            "pnl_schema_version": PNL_SCHEMA_VERSION,
            "margin_pnl_status": "deprecated_leverage_double_count",
            # 保证金口径的收益率:逐笔 (净额 / 已用保证金) 之和,非复利、非组合收益率。
            # 用它替代被杠杆双计的 realized_margin_pnl 做"保证金视角"的展示。
            "realized_margin_return": sum(self.closed_trade_margin_returns),
            "closed_trade_margin_returns_n": len(self.closed_trade_margin_returns),
            "derived_margin_backfill_count": int(getattr(self, "derived_margin_backfill_count", 0)),
        }

    def recent_closed_trades(
        self,
        symbol: str,
        *,
        reason: str | None = None,
        since_ts: int | None = None,
        until_ts: int | None = None,
    ) -> list[dict[str, Any]]:
        normalized = symbol.strip().upper()
        rows: list[dict[str, Any]] = []
        for row in self._read_trade_events():
            if row.get("event") != "PAPER_CLOSE":
                continue
            if str(row.get("symbol", "")).strip().upper() != normalized:
                continue
            if reason is not None and row.get("reason") != reason:
                continue
            ts = int(row.get("timestamp") or 0)
            if since_ts is not None and ts < since_ts:
                continue
            if until_ts is not None and ts > until_ts:
                continue
            rows.append(row)
        return rows

    def recent_closed_trades_all(
        self,
        *,
        reason: str | None = None,
        since_ts: int | None = None,
        until_ts: int | None = None,
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for row in self._read_trade_events():
            if row.get("event") != "PAPER_CLOSE":
                continue
            if reason is not None and row.get("reason") != reason:
                continue
            ts = int(row.get("timestamp") or 0)
            if since_ts is not None and ts < since_ts:
                continue
            if until_ts is not None and ts > until_ts:
                continue
            rows.append(row)
        return rows

    def trade_events(self) -> list[dict[str, Any]]:
        return self._read_trade_events()

    def has_positive_closed_trade(self, symbol: str, *, until_ts: int | None = None) -> bool:
        return any(float(row.get("position_realized_pnl") or row.get("net_pnl") or 0.0) > 0.0 for row in self.recent_closed_trades(symbol, until_ts=until_ts))

    def get_portfolio_state_snapshot(self, timestamp: int | None = None) -> PortfolioStateSnapshot:
        active_symbols = set(self.positions)
        symbol_exposure_pct: dict[str, float] = {}
        long_exposure = 0.0
        short_exposure = 0.0
        equity_base = self.initial_equity if self.initial_equity > 0 else 1.0
        for symbol, position in self.positions.items():
            exposure = position.notional * max(0.0, position.remaining_fraction) / equity_base
            symbol_exposure_pct[symbol] = exposure
            if position.side == "LONG":
                long_exposure += exposure
            elif position.side == "SHORT":
                short_exposure += exposure

        daily_trades_by_symbol: dict[str, int] = {}
        if timestamp is not None:
            day_start = int(timestamp) - (int(timestamp) % 86400)
            day_end = day_start + 86400
            for row in self._read_trade_events():
                if row.get("event") != "PAPER_OPEN":
                    continue
                ts = int(row.get("timestamp") or 0)
                if ts < day_start or ts >= day_end:
                    continue
                symbol = str(row.get("symbol", "")).strip().upper()
                if symbol:
                    daily_trades_by_symbol[symbol] = daily_trades_by_symbol.get(symbol, 0) + 1

        return PortfolioStateSnapshot(
            active_symbols=active_symbols,
            open_position_count=len(active_symbols),
            total_exposure_pct=sum(symbol_exposure_pct.values()),
            same_direction_long_pct=long_exposure,
            same_direction_short_pct=short_exposure,
            daily_trades_by_symbol=daily_trades_by_symbol,
            portfolio_trades_today=sum(daily_trades_by_symbol.values()),
            daily_profit_pct=self.realized_pnl / equity_base,
            symbol_exposure_pct=symbol_exposure_pct,
        )

    def _unrealized_pnl(self) -> float:
        total = 0.0
        for position in self.positions.values():
            fraction = max(0.0, position.remaining_fraction)
            quantity = position.quantity * fraction
            gross = _gross_pnl(position.side, position.entry_price, position.last_price, quantity)
            exit_notional = abs(quantity * position.last_price)
            total += gross - fee(exit_notional, FEE_BPS) - fee(exit_notional, SLIPPAGE_BPS)
        return total

    def _unrealized_margin_pnl(self) -> float:
        total = 0.0
        for position in self.positions.values():
            fraction = max(0.0, position.remaining_fraction)
            quantity = position.quantity * fraction
            gross = _gross_pnl(position.side, position.entry_price, position.last_price, quantity)
            exit_notional = abs(quantity * position.last_price)
            notional_net = gross - fee(exit_notional, FEE_BPS) - fee(exit_notional, SLIPPAGE_BPS)
            total += notional_net * max(1, int(position.leverage))
        return total

    def _load_positions(self) -> dict[str, PaperPosition]:
        path = self.state_dir / "paper_positions.json"
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        positions: dict[str, PaperPosition] = {}
        derived = 0
        for symbol, payload in data.items():
            values = dict(payload)
            values.setdefault("tp_consumed", [])
            values.setdefault("best_price", values.get("last_price", values.get("entry_price", 0.0)))
            values.setdefault("max_favorable_r_observed", 0.0)
            values.setdefault("last_processed_kline_ts", values.get("entry_time", 0))
            if "realized_margin_pnl" not in values:
                # 2026-10-31 评审 D2:旧实现用 realized_pnl * leverage 静默造数,
                # 与 _close_fraction 的 margin_net 叠加后把保证金口径放大两遍。
                # 这里只做同额回填(保证金口径本就该是 USDT 绝对额),并计数上报,
                # 不再乘杠杆。计数会写进 health/summary,便于发现状态文件缺字段。
                values["realized_margin_pnl"] = float(values.get("realized_pnl") or 0.0)
                derived += 1
            values.setdefault("exit_mode", values.get("exit_mode") or self.exit_config.mode)
            values.setdefault("scout_mission", None)
            values.setdefault("experiment_id", None)
            values.setdefault("entry_channel", None)
            values.setdefault("source_quadrant", None)
            values.setdefault("q3_reduced", False)
            values.setdefault("q4_streak", 0)
            # R-04 旧快照兼容回填：initial_stop_price 优先用 stop_pct 反解，其次 tp_prices[0] 反解，
            # 最后兜底当前 stop_price。若旧快照 stop_price 已偏离 initial_stop_price 且 tp_consumed
            # 为空，说明历史曾把止损移到过有利侧，但快照没记录 provenance —— 这里做 best-effort
            # 推断（止损已越过开仓价进入盈利保护侧则归为 Q2_BREAKEVEN，否则 INITIAL）。
            if not values.get("initial_stop_price"):
                values["initial_stop_price"] = _infer_initial_stop_price(values, self.exit_config.tp_levels[0])
            values.setdefault("stop_history", None)
            if values.get("stop_history") is None:
                values["stop_history"] = []
            if not values.get("stop_provenance"):
                init_stop = float(values["initial_stop_price"])
                stop_now = float(values.get("stop_price") or init_stop)
                entry = float(values.get("entry_price") or 0.0)
                is_long = str(values.get("side") or "LONG").upper() != "SHORT"
                favorable_of_entry = stop_now > entry if is_long else stop_now < entry
                if not values.get("tp_consumed") and stop_now != init_stop and favorable_of_entry:
                    values["stop_provenance"] = "Q2_BREAKEVEN"
                else:
                    values["stop_provenance"] = "INITIAL"
            positions[symbol] = PaperPosition(**values)
        self.derived_margin_backfill_count = derived
        if derived:
            print(
                f"[paper_trading] WARN restored {derived} position(s) without realized_margin_pnl; "
                "filled with realized_pnl (no leverage multiplication) and counted in summary",
                file=sys.stderr,
            )
        return positions

    def _load_equity(self) -> None:
        path = self.state_dir / "paper_equity.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            self.realized_pnl = float(data.get("realized_pnl") or 0.0)
            self.realized_margin_pnl = float(data.get("realized_margin_pnl") or data.get("realized_pnl") or 0.0)
            self.equity_peak = float(data.get("equity_peak") or self.initial_equity)
            self.max_drawdown = float(data.get("max_drawdown") or 0.0)
        trades_path = self.state_dir / "paper_trades.jsonl"
        if trades_path.exists():
            for line in trades_path.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                if row.get("event") == "PAPER_CLOSE":
                    self.closed_trade_pnls.append(float(row.get("position_realized_pnl") or row.get("net_pnl") or 0.0))
                    self.closed_trade_margin_pnls.append(
                        float(row.get("position_margin_realized_pnl") or row.get("position_realized_pnl") or row.get("net_pnl") or 0.0)
                    )

    def _read_trade_events(self) -> list[dict[str, Any]]:
        path = self.state_dir / "paper_trades.jsonl"
        if not path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                rows.append(payload)
        return rows

    def _append_trade_event(self, row: Mapping[str, Any]) -> None:
        payload = dict(row)
        # P0 A6:每条 PAPER_* 事件都带账本标识。放在唯一写入口而不是每个
        # PAPER_OPEN/REDUCE/CLOSE 字面量里——三个事件共用这里,漏写一处就会
        # 让合并分析悄悄少一类行。`setdefault` 保证调用方显式指定时不被覆盖。
        payload.setdefault("ledger_id", self.ledger_id)
        payload.setdefault("recorded_at", int(time.time()))
        line = json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"
        for directory in self._write_dirs():
            with (directory / "paper_trades.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(line)

    def _write_json(self, name: str, payload: Mapping[str, Any]) -> None:
        text = json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True)
        for directory in self._write_dirs():
            (directory / name).write_text(text, encoding="utf-8")

    def _write_dirs(self) -> list[Path]:
        if self.state_dir == self.output_dir:
            return [self.output_dir]
        return [self.state_dir, self.output_dir]


def _positive_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _gross_pnl(side: str, entry_price: float, exit_price: float, quantity: float) -> float:
    if side == "SHORT":
        return (entry_price - exit_price) * quantity
    return (exit_price - entry_price) * quantity


def adaptive_cost_timeout_bars(
    stop_pct: float,
    *,
    base_bars: int = COST_BREAKEVEN_CHECK_BARS,
    cost_bps: float = 20.0,
    typical_cost_r: float = 0.19,
    max_bars: int = 16,
) -> int:
    """按"往返成本占 R 的比例"放大成本保本超时窗口（P1-4）。

    为什么需要：20bps 往返成本在小仓位上占 0.19R（probe 典型 stop_pct≈1.05%），
    而超时规则固定 8 根 → 小仓位更容易在"成本还没赚回来"时被扫平。2026-11-14 的
    19 笔 probe 里 **12 笔**死于 `COST_BREAKEVEN_TIMEOUT`，均亏 8.24 USDT。

        cost_R      = (cost_bps/10000) / stop_pct
        extra_bars  = round((cost_R / typical_cost_r − 1) × base_bars)
        timeout     = clamp(base_bars + extra_bars, base_bars, max_bars)

    即：`cost_R=0.19`（probe 典型）→ 8 根不变；`cost_R=0.38` → 16 根；
    `cost_R=0.10`（宽止损）→ 触底仍 8 根（**只会放宽，绝不会收紧**）。

    `stop_pct <= 0` 时返回 `base_bars`：没有止损宽度就没有 R 的定义，保持默认。

    **2026-11-21 实测：本假设被数据否定，函数保留仅为记录排除路径。**

    47 笔样本里实际死于 `COST_BREAKEVEN_TIMEOUT` 的 14 笔，`stop_pct` 全在 1.10%–1.79%，
    对应 `cost_R` = **0.112–0.181**，**全部低于 0.19 这个标定点** → `extra = round(负数) = 0`
    → 本公式对它们**一根都不放宽**（19 笔 probe 全部仍是 8 根）。也就是说它恰好在"问题不
    发生"的区间放宽窗口，覆盖不到真实死亡群体。

    而且方向与直觉相反：`notional = risk / stop_pct`，止损越宽名义越小、绝对成本越小，
    本该**更不容易**触发成本超时；它们仍然死了，说明根因不是"成本占 R 的比例"，而是
    **8 根内价格几乎没动**（那 14 笔的 net 多在 −1.7 ~ −12.5 USDT）。

    **在拿到"那 14 笔在 hold_bars 窗口内的价格位移分布"之前，不要调整 `typical_cost_r`
    或取整方式**——那只会调出一个同样覆盖不到真实群体的参数。
    """
    if stop_pct is None or stop_pct <= 0 or base_bars <= 0:
        return max(1, int(base_bars))
    cost_r = (float(cost_bps) / 10000.0) / float(stop_pct)
    extra = round((cost_r / typical_cost_r - 1.0) * int(base_bars))
    return int(max(int(base_bars), min(int(max_bars), int(base_bars) + extra)))


def _resolve_cost_timeout_bars(*, action: str, stop_pct: float, adaptive_enabled: bool) -> int:
    """开仓时定下该仓位的超时 bar 数；返回 0 表示"用全局默认"。

    只有 `action == "PROBE"` 才走自适应：DIRECT 的仓位与成本占比不同（更宽的止损、
    更大的名义），没有"被固定 8 根扫平"的证据，不动它。开关关闭时恒返回 0，
    调用方回落到 `max_hold_bars // 4` —— 与引入本功能之前逐位一致。
    """
    if not adaptive_enabled or str(action).strip().upper() != "PROBE":
        return 0
    return adaptive_cost_timeout_bars(stop_pct)


def _position_cost_timeout_bars(position: PaperPosition, max_hold_bars: int) -> int:
    """仓位级超时 bar 数：仓位自带值优先，否则用全局默认 `max_hold_bars // 4`。"""
    if position.cost_timeout_bars and position.cost_timeout_bars > 0:
        return max(1, int(position.cost_timeout_bars))
    return max(1, int(max_hold_bars) // 4)


def _cost_breakeven_timeout(
    position: PaperPosition, close: float, *, check_bars: int | None = None
) -> bool:
    """成本保本超时判定。

    `check_bars` 允许调用方传入 `max_hold_bars // 4`（P0 Task 7）。默认 None 时
    回落到模块常量，与改动前逐字节一致。`max(1, ...)` 不能省：`max_hold_bars`
    若被配成 1-3，整除会得 0，timeout 会退化成"开仓即检查"。
    """
    limit = COST_BREAKEVEN_CHECK_BARS if check_bars is None else max(1, int(check_bars))
    if position.hold_bars < limit or position.tp_consumed:
        return False
    fraction = max(0.0, position.remaining_fraction)
    quantity = position.quantity * fraction
    gross = _gross_pnl(position.side, position.entry_price, close, quantity)
    return gross < _round_trip_cost_estimate(position, close) * COST_BREAKEVEN_BUFFER_MULT


def _round_trip_cost_estimate(position: PaperPosition, close: float) -> float:
    fraction = max(0.0, position.remaining_fraction)
    entry_cost = (position.entry_fee + position.entry_slippage) * fraction
    exit_notional = abs(position.quantity * fraction * close)
    exit_cost = fee(exit_notional, FEE_BPS) + fee(exit_notional, SLIPPAGE_BPS)
    return entry_cost + exit_cost


def _update_best_price(position: PaperPosition, high: float, low: float) -> None:
    if position.side == "SHORT":
        position.best_price = min(position.best_price, low)
    else:
        position.best_price = max(position.best_price, high)


def _update_max_favorable_r_observed(
    position: PaperPosition, tp0_level: float | None = None
) -> None:
    risk_distance = _initial_risk_distance(position, tp0_level)
    if risk_distance <= 0:
        return
    favorable_r = abs(position.best_price - position.entry_price) / risk_distance
    position.max_favorable_r_observed = max(position.max_favorable_r_observed, favorable_r)


def _update_q4_streak(position: PaperPosition, decision_payload: Mapping[str, Any] | None) -> None:
    quadrant = ""
    if isinstance(decision_payload, Mapping):
        quadrant = str(decision_payload.get("quadrant") or "").upper()
    if quadrant == "Q4":
        position.q4_streak += 1
    elif quadrant:
        position.q4_streak = 0


def _q4_defensive_exit(position: PaperPosition, close: float) -> bool:
    if not position.experiment_id:
        return False
    if position.q4_streak < 2:
        return False
    fraction = max(0.0, position.remaining_fraction)
    quantity = position.quantity * fraction
    gross = _gross_pnl(position.side, position.entry_price, close, quantity)
    exit_notional = abs(quantity * close)
    net = gross - fee(exit_notional, FEE_BPS) - fee(exit_notional, SLIPPAGE_BPS)
    return net < 0.0


def _apply_q2_stop_tightening(
    position: PaperPosition, decision_payload: Mapping[str, Any] | None
) -> tuple[float, float, str] | None:
    if not position.experiment_id or _payload_quadrant(decision_payload) != "Q2":
        return None
    old_stop = position.stop_price
    breakeven = _breakeven_stop(position)
    if position.side == "SHORT":
        position.stop_price = min(position.stop_price, breakeven)
    else:
        position.stop_price = max(position.stop_price, breakeven)
    if position.stop_price != old_stop:
        return (old_stop, position.stop_price, "Q2_BREAKEVEN")
    return None


def _q3_defensive_reduce(position: PaperPosition, decision_payload: Mapping[str, Any] | None) -> bool:
    if not position.experiment_id:
        return False
    if position.q3_reduced:
        return False
    if _payload_quadrant(decision_payload) != "Q3":
        return False
    return position.remaining_fraction > 0.0


def _payload_quadrant(decision_payload: Mapping[str, Any] | None) -> str:
    if not isinstance(decision_payload, Mapping):
        return ""
    return str(decision_payload.get("quadrant") or "").upper()


def _apply_early_breakeven(
    position: PaperPosition, config: PaperExitConfig
) -> tuple[float, float, str] | None:
    """Payoff 试点: 未触发 TP 时, 一旦达到 early_breakeven_trigger_r 即把止损移到成本(带 buffer)。

    仅当 config.early_breakeven_enabled=True 时生效(试点仅 trend_capture_mirror 分支)。
    已 TP 的仓位交给 _apply_post_tp_stop; 止损只收紧不放宽(LONG 取 max, SHORT 取 min)。
    返回 (old_stop, new_stop, provenance)；未移动返回 None。
    """
    if not config.early_breakeven_enabled:
        return None
    if position.tp_consumed:
        return None
    if position.max_favorable_r_observed < max(0.0, config.early_breakeven_trigger_r):
        return None
    old_stop = position.stop_price
    be = _breakeven_stop(position)
    if position.side == "LONG":
        if position.stop_price < be:
            position.stop_price = be
    else:
        if position.stop_price > be:
            position.stop_price = be
    if position.stop_price != old_stop:
        return (old_stop, position.stop_price, "EARLY_BREAKEVEN")
    return None


def _apply_post_tp_stop(
    position: PaperPosition, config: PaperExitConfig
) -> tuple[float, float, str] | None:
    old_stop = position.stop_price
    if config.mode != "trend_capture":
        position.stop_price = _breakeven_stop(position)
        prov = "POST_TP_BE"
    else:
        risk_distance = _initial_risk_distance(position, config.tp_levels[0])
        if risk_distance <= 0:
            position.stop_price = _breakeven_stop(position)
            prov = "POST_TP_BE"
        else:
            favorable_r = position.max_favorable_r_observed
            if favorable_r < max(0.0, config.trend_trigger_r):
                position.stop_price = _breakeven_stop(position)
                prov = "POST_TP_BE"
            else:
                trailing_distance = risk_distance * max(0.0, config.trailing_r_mult)
                if position.side == "SHORT":
                    trailed = position.best_price + trailing_distance
                    position.stop_price = min(position.stop_price, trailed)
                else:
                    trailed = position.best_price - trailing_distance
                    position.stop_price = max(position.stop_price, trailed)
                be = _breakeven_stop(position)
                if position.side == "SHORT":
                    prov = "POST_TP_TRAIL" if position.stop_price < be else "POST_TP_BE"
                else:
                    prov = "POST_TP_TRAIL" if position.stop_price > be else "POST_TP_BE"
    if position.stop_price != old_stop:
        return (old_stop, position.stop_price, prov)
    return None


def _post_tp_rule(move: tuple[float, float, str] | None) -> str:
    if move and move[2] == "POST_TP_TRAIL":
        return "post_tp_trailing"
    return "post_tp_breakeven"


def _append_stop_move_record(
    position: PaperPosition,
    old_stop: float,
    new_stop: float,
    provenance: str,
    timestamp: int,
    rule: str,
) -> bool:
    """记录一次止损移动：价位不变不记，provenance 一旦离开 INITIAL 不允许降回 INITIAL。"""
    if float(new_stop) == float(old_stop):
        return False
    from_prov = position.stop_provenance or "INITIAL"
    target_prov = provenance if provenance in STOP_PROVENANCE_VALUES else from_prov
    if from_prov != "INITIAL" and target_prov == "INITIAL":
        target_prov = from_prov
    position.stop_price = new_stop
    position.stop_provenance = target_prov
    if not isinstance(position.stop_history, list):
        position.stop_history = []
    position.stop_history.append(
        {
            "ts": int(timestamp),
            "old_stop": float(old_stop),
            "new_stop": float(new_stop),
            "provenance": target_prov,
            "rule": str(rule),
            "from_provenance": from_prov,
        }
    )
    return True


def _move_stop(
    position: PaperPosition,
    new_stop: float,
    provenance: str,
    timestamp: int,
    rule: str,
) -> bool:
    """内部止损移动原语：更新 stop_price、provenance 并追加 stop_history（同价不重复记）。"""
    return _append_stop_move_record(
        position, position.stop_price, new_stop, provenance, timestamp, rule
    )


def _infer_initial_stop_price(values: Mapping[str, Any], tp0_level: float) -> float:
    entry = float(values.get("entry_price") or 0.0)
    is_long = str(values.get("side") or "LONG").upper() != "SHORT"
    stop_pct = float(values.get("stop_pct") or 0.0)
    if entry > 0.0 and stop_pct > 0.0:
        return entry * (1.0 - stop_pct) if is_long else entry * (1.0 + stop_pct)
    tp_prices = values.get("tp_prices") or []
    level = float(tp0_level or 0.0)
    if entry > 0.0 and tp_prices and level > 0.0:
        risk_distance = abs(float(tp_prices[0]) - entry) / level
        return entry - risk_distance if is_long else entry + risk_distance
    return float(values.get("stop_price") or 0.0)


def _position_unrealized_pnl(position: PaperPosition) -> float:
    fraction = max(0.0, position.remaining_fraction)
    quantity = position.quantity * fraction
    price = position.last_price
    gross = _gross_pnl(position.side, position.entry_price, price, quantity)
    exit_notional = abs(quantity * price)
    return gross - fee(exit_notional, FEE_BPS) - fee(exit_notional, SLIPPAGE_BPS)


def _breakeven_stop(position: PaperPosition) -> float:
    return position.entry_price * (1.001 if position.side == "LONG" else 0.999)


def _initial_risk_distance(position: PaperPosition, tp0_level: float | None = None) -> float:
    """从 tp_prices[0] 反解初始风险距离（tp_prices[0] = entry ± risk × tp_levels[0]）。

    注意函数名是 `_initial_risk_distance`，仓库里**没有** `_r_multiple`。
    `tp0_level` 由调用方传入仓位的实际 tp_levels[0]；默认 None 时用模块常量，
    保证未注入配置时行为不变。
    """
    if not position.tp_prices:
        return 0.0
    level = TP_LEVELS[0] if tp0_level is None else float(tp0_level)
    if level <= 0:
        return 0.0
    return abs(position.tp_prices[0] - position.entry_price) / level


def _margin_used(notional: float, leverage: int) -> float:
    return notional / max(1, int(leverage))


def _stop_hit(side: str, high: float, low: float, stop_price: float) -> bool:
    if side == "SHORT":
        return high >= stop_price
    return low <= stop_price


def _tp_hit(side: str, high: float, low: float, tp_price: float) -> bool:
    if side == "SHORT":
        return low <= tp_price
    return high >= tp_price


def _stop_exit_reason(position: PaperPosition) -> str:
    return "BREAKEVEN_STOP_HIT" if position.tp_consumed else "INITIAL_STOP_HIT"
