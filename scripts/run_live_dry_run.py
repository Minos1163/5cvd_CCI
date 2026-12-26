from __future__ import annotations

import argparse
import json
from math import isfinite
import os
import sys
import time
import traceback
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from datetime import UTC, datetime
from typing import Any, Mapping, Sequence
from urllib.parse import urlencode
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.execution.live_entry_chain_adapter import build_live_entry_order_draft
from src.backtest.engine import BacktestBar
from src.observability.decision_audit import DecisionAuditWriter
from src.observability.dry_run_summary import DryRunSummary, write_summary
from src.observability.paper_trading import (
    EXIT_REASON_SCHEMA_VERSION,
    FEE_BPS,
    PNL_ACCOUNTING_MODE,
    PNL_SCHEMA_VERSION,
    SLIPPAGE_BPS,
    TP_FRACTIONS,
    TP_LEVELS,
    PaperExitConfig,
    PaperTradingLedger,
    PortfolioStateSnapshot,
    is_true_initial_stop_close,
)
from src.observability.reason_codes import REASON_SCHEMA_VERSION, has_side_threshold_offset_long
from src.observability.market_data_health import DATA_GATE_VERSION, evaluate_market_data_health
from src.observability.run_manifest import build_run_manifest
from src.risk.net_beta_exposure_model import (
    NET_BETA_EXPOSURE_CAP_PCT,
    NET_BETA_EXPOSURE_MODEL_NAME,
    compute_net_beta_exposure,
    net_beta_exposure_within_limit,
)
from src.risk.stress_simulator import stress_decision
from src.signals.entry_chain import EntryChainContext, EntryChainDecision, _notional_cap_diagnostics, evaluate_entry_chain
from src.signals.entry_chain_config import EntryChainConfig, load_entry_chain_config
from src.signals.decision_provenance import annotate_replacement, annotate_shadow_decision
from src.signals.entry_chain_scoring import (
    FIB_PA_WEIGHTS_V2,
    repair_v2_enabled,
    repair_v2_score,
    resolve_architecture,
)
from src.signals.sizing_contract import assert_sizing_trace, summarize_sizing_trace
from src.signals.entry_gate import EntryGate, build_gate_features
from src.signals.entry_chain_gates import symbol_exposure_cap
from src.signals.entry_chain_features import (
    atr_pct,
    component_scores,
    direction_from_history,
    extreme_position_ratio,
    long_chase_risk_active,
    long_low_liquidity_session_active,
    long_overextension_active,
    long_upper_wick_risk_active,
    quote_volume,
    risk_reward_geometry_detail,
    volume_flow_score_v2,
    wick_anomaly,
)
from src.signals.entry_chain_gates import HIGH_BETA_SYMBOLS
from src.signals.fib_location import detect_fractal_swings
from src.signals.orthogonal_factors import (
    SCHEMA_VERSION as FIVE_FACTOR_SCHEMA_VERSION,
    five_factor_scores,
)
from src.portfolio.regime_overlay import cap_decision, overlay_payload
from src.signals.score_core import s1_shadow


COINGECKO_MARKETS_URL = "https://api.coingecko.com/api/v3/coins/markets"
BINANCE_EXCHANGE_INFO_URL = "https://fapi.binance.com/fapi/v1/exchangeInfo"
#: Binance USDT 永续 24h 行情，用于标的池的流动性门槛（`min_quote_volume_24h`）。
#: 取 `quoteVolume`（**该交易所该合约的 24h 成交额，USDT 计价**），
#: 不取 `volume`（那是币数量），也不用 CoinGecko 的 `total_volume`（全球现货总量，
#: 量纲差一个数量级，会让门槛直接失效）。
BINANCE_TICKER_24HR_URL = "https://fapi.binance.com/fapi/v1/ticker/24hr"

#: 公网行情请求超时(秒)。由 ``--http-timeout`` 覆盖;默认值 10.0 保持历史行为
#: (klines 10s / 其他 15s)。代理链路或网络拥塞时调大,否则热身取数会 URLError
#: 并**静默退化到 synthetic 数据**(日志里表现为 warmup.source=synthetic)。
HTTP_TIMEOUT = 10.0


# ------------------------------------------------------- 同刻同向互斥（F2）
#
# 这两个结构只承载"这一根 K 线上谁想开仓"的信息，不含账本/网络上下文，
# 因此可以被离线重放（tests/test_same_bar_concurrency.py）与实盘主循环共用。


@dataclass(frozen=True)
class SameBarEntryCandidate:
    """一根 K 线内某个标的的**新开仓意图**。

    ``openable`` 是"这次决策真的会开出一笔新仓"：action∈{DIRECT,PROBE}、风控放行、
    名义>0、且当前没有该标的的持仓（有持仓时 `on_decision` 只更新，不开新仓）。
    """

    symbol: str
    side: str
    action: str
    score: float
    bar_timestamp: int
    openable: bool = True


@dataclass(frozen=True)
class SameBarClusterRejection:
    """一次同刻同向互斥的判定结果（被拒的那一笔 + 谁占了名额）。"""

    symbol: str
    side: str
    bar_timestamp: int
    score: float
    kept_symbols: tuple[str, ...]
    kept_score: float
    cluster_size: int
    limit: int


# ---------------------------------------------------------------- 日志档位
#
# 2026-11-21 日志瘦身（docs/plans/2026-11-21-log-slimming.md）：
# `log_profile="lean"` 时跳过"每标的每根"的明细行——这些内容在 decisions.jsonl
# 的 kline / entry_context / score_detail / reasons 里都有结构化记录。
# 过滤集中在 `filter_runtime_lines`，不要在 print 处散落判断。
_LOG_PROFILE = "full"
_LEAN_DETAIL_PREFIXES = (
    "K线预热:",
    "K线价格(15m):",
    "风险检查:",
    "评分明细:",
    "规则上下文:",
    "HOLD归因:",
    "决策原因:",
)
# /root/AIBOT/logs 是排障唯一入口：含这些标记的行**永不**因 lean 被丢弃。
_LEAN_KEEP_MARKERS = (
    "WARN",
    "ERROR",
    "SIZING_TRACE_ASSERT",
    "RUN_MANIFEST_WRITE_FAILED",
    "Exception",
    "Traceback",
)


def set_log_profile(profile: str) -> None:
    global _LOG_PROFILE
    _LOG_PROFILE = str(profile or "full").strip().lower()


def should_write_runtime_line(line: str) -> bool:
    if _LOG_PROFILE != "lean":
        return True
    if any(marker in line for marker in _LEAN_KEEP_MARKERS):
        return True
    return not line.strip().startswith(_LEAN_DETAIL_PREFIXES)


def filter_runtime_lines(lines: Sequence[str]) -> list[str]:
    if _LOG_PROFILE != "lean":
        return list(lines)
    return [line for line in lines if should_write_runtime_line(line)]


STABLE_SYMBOLS = {
    "USDT",
    "USDC",
    "USDS",
    "DAI",
    "USD1",
    "USDE",
    "TUSD",
    "FDUSD",
    "PYUSD",
    "BUSD",
    "USDP",
    "FRAX",
    # 2026-11-14 扩充：市值排名靠前的其他美元/欧元锚定资产。
    # 它们当前都没有 Binance USDT 永续（会被 tradable 过滤掉），补进来是为了
    # 防止将来上合约后混进标的池——稳定币进趋势策略只会占着标的位不产生信号。
    "RLUSD",
    "USDG",
    "USDY",
    "USYC",
    "USDF",
    "USDD",
    "BFUSD",
    "EURSAFO",
}
STABLE_IDS = {
    "tether",
    "usd-coin",
    "usds",
    "dai",
    "usd1-wlfi",
    "ethena-usde",
    "true-usd",
    "first-digital-usd",
    "paypal-usd",
    "binance-usd",
    "paxos-standard",
    "frax",
    "ripple-usd",
    "global-dollar",
    "ondo-us-dollar-yield",
    "hashnote-usyc",
    "falcon-finance",
    "usdd",
    "bfusd",
    "spiko-amundi-overnight-swap-fund-eur",
}
FOUR_QUADRANT_EXPERIMENT_ID = "four_quadrant_navigation_v1"
# R-00：主账本 exit_mode 锁定在正式配置 paper_exit_mode；AB 自动报告只产 shadow 建议。
MAIN_LEDGER_EXIT_MODE_GUARD = "LOCKED_TO_CONFIG"
# R-05：池外未平仓标的只更新出场、绝不开仓（可用 getattr(config, ...) 显式关闭以做逐字节回放对照）。
POOL_EXTERNAL_POSITION_MANAGEMENT_DEFAULT = True
COINGECKO_BASE_OVERRIDES = {
    "binancecoin": "BNB",
    "the-open-network": "TON",
}


def main() -> None:
    global HTTP_TIMEOUT
    args = parse_args()
    HTTP_TIMEOUT = float(args.http_timeout)
    output_dir = resolve_output_dir(args)
    try:
        run(args)
    except Exception:
        write_error(output_dir, traceback.format_exc())
        raise


def run(args: argparse.Namespace) -> None:
    config = load_entry_chain_config(args.config)
    set_log_profile(config.log_profile)
    # P0 Task 4:架构解析单值化。两开关同 true 时 reasons 带 ARCHITECTURE_FLAGS_BOTH_TRUE,
    # 但仍按 fib_pa 执行（与改动前的短路顺序完全一致）。
    # 注意:若两开关都为 false,架构按当根 bar 的 atr_pct 动态选择;此处的声明值按
    # atr_pct=0.0 算出,仅用于启动日志;逐笔的权威记录是 payload["active_architecture"]。
    architecture_name, architecture_reasons = resolve_architecture(config)
    symbols, symbol_meta = resolve_runtime_symbols(args, config)
    warmup_state = warmup_symbols(symbols, args, config) if args.market_data_source == "public-binance" else synthetic_warmup_state(symbols, config)
    orders_submitted = 0
    summary = DryRunSummary(target_tier=args.target_tier, assumptions=dry_run_assumptions(config))
    data_health = "OK"  # 启动默认;每 cycle 重置见 while 循环内(粘滞降级修复 08-13)
    cycle = 0
    output_dir: Path | None = None
    audit: DecisionAuditWriter | None = None
    paper: PaperTradingLedger | None = None
    scout_paper: PaperTradingLedger | None = None
    paper_exit_ab_ledgers: dict[str, PaperTradingLedger] = {}
    quadrant_pending_by_symbol: dict[str, dict[str, Any]] = {}
    quadrant_pending_path: Path | None = None
    startup_ts = int(time.time())
    startup_output_dir = resolve_output_dir(args, timestamp=startup_ts)
    write_runtime_log(
        startup_output_dir,
        render_startup_log(args, startup_ts, symbols, symbol_meta, warmup_state, config.dry_run_warmup_15m_bars),
        timestamp=startup_ts,
    )
    # P0 Task 1:运行事实落盘。必须在符号解析之后(需要 resolved_symbols),
    # 且只写文件——manifest 不参与任何后续判定。
    manifest_path = write_run_manifest(args, config, symbols, symbol_meta, startup_ts, startup_output_dir)
    runtime_run_id: str | None = None
    runtime_manifest_hash: str | None = None
    if manifest_path is not None:
        write_runtime_log(startup_output_dir, [f"run_manifest: {manifest_path}"], timestamp=startup_ts)
        runtime_run_id = Path(manifest_path).stem.replace("run_manifest-", "", 1)
        try:
            from src.observability.run_manifest import sha256_file

            runtime_manifest_hash = sha256_file(manifest_path)
        except OSError:
            runtime_manifest_hash = None
    write_runtime_log(
        startup_output_dir,
        [
            f"active_architecture={architecture_name} "
            f"reasons={','.join(architecture_reasons) or 'NONE'} "
            f"flags(fib_pa={config.use_fib_pa_architecture},ema={config.use_ema_architecture})"
        ],
        timestamp=startup_ts,
    )
    try:
        while True:
            # 周期级 data_health 重置(08-13 修复):一次 Binance 拉取抖动不再
            # 永久置 DEGRADED 锁死 q1_trend_launch(allow_degraded_data=false 时);
            # 降级仍只影响降级发生的当周期,下周期恢复评估。
            data_health = "OK"
            alignment_lines = wait_for_kline_alignment(args)
            cycle += 1
            cycle_started = time.perf_counter()
            now = int(time.time())
            current_output_dir = resolve_output_dir(args, timestamp=now)
            if current_output_dir != output_dir:
                if audit is not None:
                    audit.close()
                output_dir = current_output_dir
                audit = DecisionAuditWriter(output_dir, lean=config.log_profile == "lean")
                paper_state_dir = resolve_paper_state_dir(args)
                quadrant_pending_path = paper_state_dir / "quadrant_pending.json"
                if config.quadrant_pending_state_enabled:
                    quadrant_pending_by_symbol = load_quadrant_pending_state(quadrant_pending_path)
                paper_mode = effective_paper_exit_mode(config, paper_state_dir)
                paper = PaperTradingLedger(output_dir, state_dir=paper_state_dir, exit_config=paper_exit_config(config, scout=False, mode_override=paper_mode))
                scout_paper = PaperTradingLedger(
                    output_dir / "scout_micro",
                    state_dir=paper_state_dir / "scout_micro",
                    exit_config=paper_exit_config(config, scout=True),
                    ledger_id="scout_micro",  # P0 A6:账本标识
                )
                paper_exit_ab_ledgers = build_paper_exit_ab_ledgers(output_dir, paper_state_dir, config)
            assert output_dir is not None
            assert audit is not None
            assert paper is not None
            assert scout_paper is not None
            runtime_lines = render_cycle_header(
                cycle,
                now,
                args,
                symbols,
                symbol_meta,
                warmup_state,
                config.dry_run_warmup_15m_bars,
                paper,
            )
            runtime_lines.extend(alignment_lines)
            processed = 0
            # F1：主通道熔断状态块。循环里每标的都会重算并覆盖，这里先给初值，
            # 保证 `symbols` 为空时 summary 里仍有这个键（否则 summary.json 的键集合
            # 会随"本轮有没有标的"漂移，历史对比脚本会 KeyError）。
            main_channel_circuit: dict[str, Any] = main_channel_war_fund_circuit_state(
                config=config,
                ledger=paper,
                timestamp=now,
            )
            # --------------------------------------------------------- 每轮扫描
            # 结构：本循环原来把"算决策"和"写账本"揉在一个 for 里。同刻同向互斥
            # （`same_bar_same_side_limit > 0`）必须**先看到本轮所有标的的 score**
            # 才能决定谁留下，所以拆成两阶段：
            #   `evaluate_symbol_in_cycle` —— 只算不写（不碰 audit，不开平仓）
            #   `commit_symbol_in_cycle`   —— 写 decisions / 开平仓 / 出日志
            # 开关关闭（`same_bar_same_side_limit <= 0`）时两阶段**逐标的交替**调用，
            # 顺序与拆分前的单 for 完全一致；只有开启时才改成"全评估 → 互斥 → 全提交"。
            #
            # 开启时的已知副作用（写在这里，不藏着）：同一轮里后一个标的的"组合水位"
            # （active_symbols / 敞口 / 当日成交数 / net_beta）不再包含前一个标的刚开的仓，
            # 因为它看到的都是本轮开始时的账本。互斥本身要求这种"同刻同起跑线"，
            # 但方向上它会让同一簇里被放行的那笔**更可能**开出（少了同簇的挤占），
            # 所以离线重放（看不到这点）与实盘首日可能出现笔数差异，必须核对。
            same_bar_limit = int(getattr(config, "same_bar_same_side_limit", 0) or 0)
            cycle_results: list[SymbolCycleEvaluation] = []
            for symbol in symbols:
                result = evaluate_symbol_in_cycle(
                    symbol=symbol,
                    now=now,
                    args=args,
                    config=config,
                    warmup_state=warmup_state,
                    paper=paper,
                    scout_paper=scout_paper,
                    paper_exit_ab_ledgers=paper_exit_ab_ledgers,
                    quadrant_pending_by_symbol=quadrant_pending_by_symbol,
                    data_health=data_health,
                    architecture_name=architecture_name,
                    architecture_reasons=architecture_reasons,
                )
                # data_health 是**轮内粘滞**的（任一标的非 OK 就保持到本轮结束），
                # evaluate 里已经按"本标的自己的 context_health"更新过一次，
                # 这里把更新后的值带回来，语义与拆分前逐位一致。
                data_health = result.data_health
                main_channel_circuit = result.main_channel_circuit
                if same_bar_limit > 0:
                    cycle_results.append(result)
                    continue
                commit_symbol_in_cycle(
                    result,
                    now=now,
                    args=args,
                    config=config,
                    audit=audit,
                    summary=summary,
                    paper=paper,
                    scout_paper=scout_paper,
                    paper_exit_ab_ledgers=paper_exit_ab_ledgers,
                    runtime_lines=runtime_lines,
                )
                processed += 1
            if same_bar_limit > 0 and cycle_results:
                same_bar_rejections = same_bar_same_side_rejections(
                    [result.same_bar_candidate for result in cycle_results],
                    limit=same_bar_limit,
                )
                for result in cycle_results:
                    rejection = same_bar_rejections.get((result.kline_timestamp, result.symbol))
                    if rejection is None:
                        continue
                    result.decision, result.decision_payload = reject_same_bar_cluster_entry(
                        result.decision,
                        result.decision_payload,
                        rejection,
                    )
                    result.same_bar_candidate = replace(result.same_bar_candidate, openable=False)
                for result in cycle_results:
                    commit_symbol_in_cycle(
                        result,
                        now=now,
                        args=args,
                        config=config,
                        audit=audit,
                        summary=summary,
                        paper=paper,
                        scout_paper=scout_paper,
                        paper_exit_ab_ledgers=paper_exit_ab_ledgers,
                        runtime_lines=runtime_lines,
                    )
                    # 被拒的那行紧跟自己标的的日志块（放在这里而不是上面那个循环，
                    # 是为了让 runtime 日志里"这个标的为什么 WATCH"与它的明细相邻）
                    rejection = same_bar_rejections.get((result.kline_timestamp, result.symbol))
                    if rejection is not None:
                        runtime_lines.append(render_same_bar_cluster_log(rejection))
                    processed += 1
            # R-05：池外未平仓标的（不在本轮 symbols 内）只做 position-only 出场管理，
            # 不进入入场链、不触发新开仓；开关关闭时该块完全跳过（历史回放逐字节一致）。
            pool_external_audit = update_pool_external_positions(
                now=now,
                symbols=symbols,
                paper=paper,
                paper_exit_ab_ledgers=paper_exit_ab_ledgers,
                args=args,
                config=config,
            )
            n_stale_marks = sum(
                1
                for info in pool_external_audit["stale_mark_report"]["positions"].values()
                if info.get("status") == "POSITION_MARK_STALE"
            )
            if pool_external_audit["external_symbols"]:
                runtime_lines.append(
                    f"池外持仓管理(position-only): symbols={pool_external_audit['external_symbols']} "
                    f"events={sum(len(v.get('events') or []) for v in pool_external_audit['per_symbol'].values())} "
                    f"stale={n_stale_marks}"
                )
            elapsed = time.perf_counter() - cycle_started
            cycle_finished_ts = time.time()
            runtime_lines.append(f"本轮扫描完成: processed={processed}/{len(symbols)}, elapsed={elapsed:.2f}s, orders_submitted={orders_submitted}")
            runtime_lines.append(render_schedule_wait_log(args, now, cycle_finished_ts, elapsed))
            write_runtime_log(output_dir, runtime_lines)
            write_health(
                output_dir,
                symbols,
                orders_submitted,
                data_health,
                symbol_meta,
                warmup_state,
                config.dry_run_warmup_15m_bars,
                run_id=runtime_run_id,
                manifest_hash=runtime_manifest_hash,
                pool_external_audit=pool_external_audit,
            )
            summary.record_portfolio_snapshot(portfolio_exposure_snapshot(paper.get_portfolio_state_snapshot(now), config, paper.positions))
            if config.quadrant_pending_state_enabled and quadrant_pending_path is not None:
                write_quadrant_pending_state(quadrant_pending_path, quadrant_pending_by_symbol)
            ab_report = maybe_write_paper_ab_auto_report(
                output_dir=output_dir,
                state_dir=resolve_paper_state_dir(args),
                config=config,
                ab_ledgers=paper_exit_ab_ledgers,
                timestamp=now,
            )
            # R-00 主账本防热切：不再按 ab_switch_state.json 热替换 paper.exit_config；
            # 若外部代码意外改动，立刻恢复为正式配置对应的 PaperExitConfig 并留痕。
            if paper.exit_config.mode != config.paper_exit_mode:
                paper.exit_config = paper_exit_config(config, scout=False)
                runtime_lines.append(f"WARN main_ledger exit_mode reset to config: {config.paper_exit_mode}")
                write_runtime_log(output_dir, runtime_lines[-1:])
            summary.assumptions = {
                **dict(summary.assumptions),
                "effective_paper_exit_mode": paper.exit_config.mode,
                "main_ledger_exit_mode_guard": MAIN_LEDGER_EXIT_MODE_GUARD,
                "lifecycle_caliber_version": EXIT_REASON_SCHEMA_VERSION,
                "data_gate_version": DATA_GATE_VERSION,
                "reason_schema_version": REASON_SCHEMA_VERSION,
                "pool_external_position_management": {
                    k: v for k, v in pool_external_audit.items() if k != "stale_mark_report"
                },
                "market_data_health_shadow_pool_external": {
                    "data_gate_version": DATA_GATE_VERSION,
                    "hard_gate_enabled": False,
                    "status_by_symbol": {
                        s: (info.get("market_data_health_shadow") or {}).get("status")
                        for s, info in (pool_external_audit.get("per_symbol") or {}).items()
                        if info.get("market_data_health_shadow") is not None
                    },
                    "would_reject_symbols": [
                        s for s, info in (pool_external_audit.get("per_symbol") or {}).items()
                        if (info.get("market_data_health_shadow") or {}).get("would_reject") is True
                    ],
                    "pool_symbols_shadow_location": "decisions payload market_data_health_shadow",
                },
                "position_mark_freshness": {
                    "as_of": pool_external_audit["stale_mark_report"]["timestamp"],
                    "n_stale_positions": n_stale_marks,
                    "total_unrealized_pnl": pool_external_audit["stale_mark_report"]["total_unrealized_pnl"],
                    "reliable_unrealized_pnl_for_risk_budget": pool_external_audit["stale_mark_report"][
                        "reliable_unrealized_pnl_for_budget"
                    ],
                },
                "paper_ab_last_report": {
                    "batch": ab_report.get("batch"),
                    "closed_trade_count": ab_report.get("closed_trade_count"),
                }
                if isinstance(ab_report, Mapping)
                else None,
                "paper_ab_switch_state": load_paper_ab_state(paper_ab_switch_state_path(resolve_paper_state_dir(args))),
                # F1：summary 里的熔断状态块。`enabled=False` 时这三个数仍然写，
                # 目的是让人能从 summary.json 直接回答"这个阀门配了没有、离阈值多远"，
                # 而不是去 grep 代码。
                "main_channel_war_fund_circuit": dict(main_channel_circuit),
                # 注意键名带 `_state`：`dry_run_assumptions(config)` 里 `net_beta_enforcement`
                # 是配置回显（bool），这里要是同名就成了 dict，同一个键两种类型，
                # 读 summary 的人无法判断拿到的是开关还是快照。
                "net_beta_enforcement_state": {
                    "enabled": bool(config.net_beta_enforcement),
                    "cap_pct": NET_BETA_EXPOSURE_CAP_PCT,
                    "model": NET_BETA_EXPOSURE_MODEL_NAME,
                },
                # 流动性门槛的**运行时**采样快照（配置回显在 dry_run_assumptions 里）。
                # 带 sampled_at 与逐标的成交额，这样"这个标的为什么没跑"能从 summary
                # 直接回答，不必翻启动日志。
                "universe_liquidity_filter": dict(symbol_meta.get("liquidity_filter") or {}),
            }
            write_summary(output_dir / "summary.json", summary, orders_submitted=orders_submitted, data_health=data_health)
            write_paper_summary_with_ab(output_dir, paper, paper_exit_ab_ledgers, now)
            if args.once:
                break
            if not args.align_to_kline_close:
                time.sleep(args.interval_seconds)
    finally:
        if audit is not None:
            audit.close()
    print(json.dumps({"status": "dry_run_completed", "orders_submitted": orders_submitted}, ensure_ascii=False))


@dataclass
class SymbolCycleEvaluation:
    """一轮扫描里单个标的"算完但还没写账本"的全部中间结果。

    为什么需要它：同刻同向互斥必须先看到本轮所有标的的决策才能选谁留下，
    而"写 decisions.jsonl / 开平仓 / 写运行日志"必须留到选完再做（否则被拦的那笔
    已经在账本里了）。这个结构就是两个阶段之间的传递载体。
    """

    symbol: str
    context: EntryChainContext
    context_health: str
    debug: dict[str, Any]
    decision: EntryChainDecision
    decision_payload: dict[str, Any]
    near_miss: Any
    entry_near_miss: Any
    experiment_circuit_active: bool
    kline_timestamp: int
    data_health: str
    main_channel_circuit: dict[str, Any]
    same_bar_candidate: SameBarEntryCandidate


def evaluate_symbol_in_cycle(
    *,
    symbol: str,
    now: int,
    args: argparse.Namespace,
    config: EntryChainConfig,
    warmup_state: Mapping[str, Mapping[str, Sequence[BacktestBar]]],
    paper: PaperTradingLedger,
    scout_paper: PaperTradingLedger,
    paper_exit_ab_ledgers: Mapping[str, PaperTradingLedger],
    quadrant_pending_by_symbol: dict[str, dict[str, Any]],
    data_health: str,
    architecture_name: str,
    architecture_reasons: Sequence[str],
) -> SymbolCycleEvaluation:
    """**只算不写**：算出本标的这一根 K 线的最终 decision / payload。

    约束：本函数不许写 audit、不许碰 `paper.on_decision`，但**会**改
    `quadrant_pending_by_symbol`（按 symbol 分键，与标的顺序无关）并且读账本状态
    （敞口、熔断、冷却）。读账本这一步是刻意的：它必须与拆分前的单 for 语义一致。
    """
    started = time.perf_counter()
    context, context_health, debug = build_context(symbol, now, args, config, warmup_state.get(symbol))
    context = apply_paper_state_to_context(context, paper, now)
    debug["entry_context"] = context_snapshot(context)
    if context_health != "OK":
        data_health = context_health
    decision = apply_dry_run_decision_controls(
        evaluate_entry_chain(context, config),
        config=config,
        paper=paper,
        timestamp=now,
    )
    latency_ms = int((time.perf_counter() - started) * 1000)
    market_snapshot = synthetic_market_snapshot()
    decision_payload = decision.to_dict()
    decision_payload["timestamp"] = now
    decision_payload["symbol"] = symbol
    decision_payload["model_version"] = f"entry-chain-vps-dry-run:{args.target_tier}"
    decision_payload["market_snapshot"] = market_snapshot
    decision_payload["latency_ms"] = latency_ms
    decision_payload["warmup"] = debug.get("warmup", {})
    decision_payload["kline"] = debug.get("kline", {})
    decision_payload["score_detail"] = {
        "scores": debug.get("scores", {}),
        "points": decision_payload.get("component_points", {}),
        "weights": decision_payload.get("weights", {}),
        "diagnostics": debug.get("score_diagnostics", {}),
        "total_score": decision_payload.get("score"),
    }
    decision_payload["entry_context"] = debug.get("entry_context", {})
    # P0 影子(只记录,不参与决策):五正交因子分量与元信息
    if "component_points_v2" in debug:
        decision_payload["component_points_v2"] = debug["component_points_v2"]
    if "component_points_v2_meta" in debug:
        decision_payload["component_points_v2_meta"] = debug["component_points_v2_meta"]
    # S1 影子核(只写日志,不参与决策;legacy 模式下该字段不存在)
    if "s1_core" in debug:
        decision_payload["s1_core"] = debug["s1_core"]
    if "regime_overlay" in debug:
        decision_payload["regime_overlay"] = debug["regime_overlay"]
    decision_payload = annotate_quadrant(decision_payload, config)
    near_miss = build_near_miss_payload(
        decision_payload,
        min_score=args.near_miss_min_score,
        # Task A:Q2 pending 候选不被全局 82 截断(08-11 报告管道未对齐修复)
        min_score_by_quadrant={"Q2": float(config.scout_micro_q2_pending_min_score)},
    )
    kline_timestamp = int(debug.get("kline", {}).get("timestamp") or now)
    if near_miss is not None:
        confirmed = confirm_q3_to_q1_pending(symbol, near_miss, config, quadrant_pending_by_symbol.get(symbol), kline_timestamp)
        if confirmed is None:
            confirmed = confirm_q2_to_q1_pending(symbol, near_miss, config, quadrant_pending_by_symbol.get(symbol), kline_timestamp)
        if confirmed is not None:
            near_miss = confirmed
            quadrant_pending_by_symbol.pop(symbol, None)
        else:
            pending = build_q3_pending_candidate(near_miss, config, kline_timestamp)
            if pending is None:
                pending = build_q2_pending_candidate(near_miss, config, kline_timestamp)
            if pending is not None:
                quadrant_pending_by_symbol[symbol] = pending
            elif symbol in quadrant_pending_by_symbol and kline_timestamp > int(quadrant_pending_by_symbol[symbol].get("expires_at") or 0):
                quadrant_pending_by_symbol.pop(symbol, None)
    if near_miss is not None:
        near_miss = annotate_quadrant(near_miss, config)
    # mirror_ab_mode=shadow_only(08-18 评审):mirror 账本继续记录假设成交(诊断),
    # 但不计入实验熔断统计/敞口——停止实质亏损,保留 reactivation 观察。
    _mirror_ledgers = [] if str(config.mirror_ab_mode).lower() == "shadow_only" else list(paper_exit_ab_ledgers.values())
    experiment_circuit_active = experiment_entry_circuit_active(
        config=config,
        timestamp=now,
        experiment_ledgers=[paper, scout_paper, *_mirror_ledgers],
        daily_ledgers=[paper, scout_paper],
    )
    entry_near_miss = None if experiment_circuit_active else near_miss
    # P0 Task 5:留主决策原件。通道一旦替换,账本里就再也查不到"原本是什么"。
    primary_decision = decision
    primary_payload = dict(decision_payload)
    green_channel_decision = build_q1_green_channel_decision(
        base_decision=decision,
        near_miss=entry_near_miss,
        config=config,
        data_health=data_health,
        paper=paper,
        entry_context=context,
    )
    if green_channel_decision is not None:
        decision = apply_dry_run_decision_controls(
            green_channel_decision,
            config=config,
            paper=paper,
            timestamp=now,
        )
        decision_payload = annotate_quadrant(
            enrich_decision_payload(
                decision.to_dict(),
                symbol=symbol,
                timestamp=now,
                target_tier=args.target_tier,
                market_snapshot=market_snapshot,
                latency_ms=latency_ms,
                debug=debug,
            ),
            config,
        )
        if config.q1_trend_launch_shadow_only:
            # P0 A5:实验通道只记录不覆盖。返回值第一项就是 primary_decision,
            # 主决策的 action/score/leverage/notional 因此机械不变;
            # payload 写 shadow_decision 而**不写** replaced_decision_id。
            decision, decision_payload = annotate_shadow_decision(
                primary_decision,
                primary_payload,
                decision,
                decision_payload,
                origin="q1_green_channel",
            )
        else:
            # P0 Task 5:通道替换留痕。此时 payload 已由控件后的 decision 重建，
            # 标注不会与 decision 错位。else 分支不替换，保持 decision_origin=primary。
            decision, decision_payload = annotate_replacement(
                primary_decision,
                primary_payload,
                decision,
                decision_payload,
                origin="q1_green_channel",
            )
    else:
        q1_policy_reason = q1_symbol_policy_rejection_reason(near_miss, config)
        if q1_policy_reason is not None and decision_quadrant(near_miss, config) == "Q1":
            decision = _add_decision_reasons(decision, [q1_policy_reason])
            decision_payload = annotate_quadrant(
                enrich_decision_payload(
                    decision.to_dict(),
                    symbol=symbol,
                    timestamp=now,
                    target_tier=args.target_tier,
                    market_snapshot=market_snapshot,
                    latency_ms=latency_ms,
                    debug=debug,
                ),
                config,
            )
        # P0 Task 5:未替换也要标记 decision_origin=primary，否则账本里
        # "没有这个键"和"是主决策"无法区分。传当前 decision/payload 而非原件，
        # 避免把本分支刚加的 q1_policy_reason 回滚掉。
        decision, decision_payload = annotate_replacement(
            decision,
            decision_payload,
            None,
            None,
        )
    # P0 Task 6:仓位轨迹。放在两分支汇合后、闸门之前——
    # 闸门只改 action，不改 cap 数值，这里取的正是"决定名义的那一刻"。
    decision_payload = _attach_sizing_trace(decision, decision_payload)
    decision, decision_payload = _record_gate_adjustment(
        decision,
        decision_payload,
        *apply_experimental_quadrant_entry_rules(
            decision=decision,
            decision_payload=decision_payload,
            paper=paper,
        ),
    )
    decision, decision_payload = _record_gate_adjustment(
        decision,
        decision_payload,
        *apply_entry_gates(
            decision=decision,
            decision_payload=decision_payload,
            config=config,
            context=context,
            scores=debug.get("scores", {}),
            kline=debug.get("kline", {}),
        ),
    )
    # 组合层仓位上限:目标仓位 0 时拦截新开仓(只降级,不平已持仓)
    _overlay = decision_payload.get("regime_overlay") or {}
    _action, _notional, _reasons, _blocked = cap_decision(
        mode=getattr(config, "regime_overlay", "off"),
        target=int(_overlay.get("target", 1)),
        action=str(decision.action),
        notional_hint=float(decision.notional_hint or 0.0),
        reasons=tuple(decision.reasons),
    )
    if _blocked:
        _overlay_from_action = str(decision.action)
        decision = replace(decision, action=_action, notional_hint=_notional,
                           reasons=_reasons)
        decision_payload["action"] = _action
        decision_payload["notional_hint"] = _notional
        decision_payload["reasons"] = list(_reasons)
        # P0 Task 5:组合层 cap 只降级、不平仓；降级留痕（action 未变则不写）
        if _overlay_from_action != str(_action):
            decision_payload["gate_adjusted_from"] = _overlay_from_action
            decision_payload["gate_adjusted_to"] = str(_action)
    # F1/F2（2026-11-29 评审）：两道**只拦主通道新开仓**的门。
    # 放在 overlay cap 之后、写账本之前，理由有二：
    # 1) 它们读的是"这一刻的组合状态"（累计已实现盈亏 / 当前 net_beta），
    #    必须与 `paper.on_decision` 真正开仓的位置相邻，中间不能再夹改写；
    # 2) 必须在写 decisions.jsonl 之前，否则被拦的决策不会出现在
    #    `gate_rejections.jsonl` 里（那里只看 action 字段）。
    # 两门都自带 `enable` 判据（F1 看 limit<0、F2 看 net_beta_enforcement），
    # 默认配置下 F2 逐位不变；F1 在阈值 −150 下本次历史重放零触发（见 commit）。
    main_channel_circuit = main_channel_war_fund_circuit_state(
        config=config,
        ledger=paper,
        timestamp=now,
    )
    decision, decision_payload = _record_gate_adjustment(
        decision,
        decision_payload,
        *apply_net_beta_entry_gate(
            decision=decision,
            decision_payload=decision_payload,
            config=config,
            ledger=paper,
        ),
    )
    decision, decision_payload = _record_gate_adjustment(
        decision,
        decision_payload,
        *apply_main_channel_war_fund_circuit(
            decision=decision,
            decision_payload=decision_payload,
            circuit=main_channel_circuit,
        ),
    )
    # 逐条记录里固定带一个熔断状态块：`active` 是"当前累计是否已触线"，
    # `blocked_this_decision` 是"这一条决策是否因此被拦"。两者分开是为了
    # 区分"阀门开着但本次不需要拦"和"阀门真的拦了"——只写 active 会让人
    # 误以为每条 active 的决策都被拒了。
    decision_payload["main_channel_war_fund_circuit"] = {
        **main_channel_circuit,
        "blocked_this_decision": "MAIN_CHANNEL_WAR_FUND_CIRCUIT"
        in set(decision_payload.get("reasons") or ()),
    }
    # P0 Task 4:把"这套配置在跑哪套评分架构"写进逐笔记录。
    # 只加键，不改判定；放在所有改写（通道替换/闸门/overlay）之后，
    # 确保每条账本行都带得到，而不是只有主路径有。
    decision_payload["active_architecture"] = architecture_name
    decision_payload["active_architecture_reasons"] = list(architecture_reasons)
    # 同刻互斥的输入：**这一刻的**开仓意图。`openable` 复刻
    # `build_live_entry_order_draft` 的放行条件（action/risk_allowed/名义>0）再加上
    # "该标的当前无持仓"——有持仓时 `on_decision` 只更新不开仓，不该占同簇名额。
    price = float(debug.get("kline", {}).get("close") or synthetic_price(symbol))
    openable = (
        str(decision.action) in {"DIRECT", "PROBE"}
        and bool(decision.risk_allowed)
        and float(decision.notional_hint or 0.0) > 0.0
        and price > 0.0
        and symbol not in paper.positions
    )
    same_bar_candidate = SameBarEntryCandidate(
        symbol=symbol,
        side=str(decision.side),
        action=str(decision.action),
        score=float(decision.score or 0.0),
        bar_timestamp=kline_timestamp,
        openable=openable,
    )
    return SymbolCycleEvaluation(
        symbol=symbol,
        context=context,
        context_health=context_health,
        debug=debug,
        decision=decision,
        decision_payload=decision_payload,
        near_miss=near_miss,
        entry_near_miss=entry_near_miss,
        experiment_circuit_active=experiment_circuit_active,
        kline_timestamp=kline_timestamp,
        data_health=data_health,
        main_channel_circuit=main_channel_circuit,
        same_bar_candidate=same_bar_candidate,
    )


def commit_symbol_in_cycle(
    result: SymbolCycleEvaluation,
    *,
    now: int,
    args: argparse.Namespace,
    config: EntryChainConfig,
    audit: DecisionAuditWriter,
    summary: DryRunSummary,
    paper: PaperTradingLedger,
    scout_paper: PaperTradingLedger,
    paper_exit_ab_ledgers: Mapping[str, PaperTradingLedger],
    runtime_lines: list[str],
) -> None:
    """把算好的决策落盘/落账本/落日志（第二阶段，唯一有副作用的地方）。

    与拆分前的单 for 逐行等价，除了 `data_health` 取自本标的自己的快照
    （轮内粘滞语义在 `evaluate_symbol_in_cycle` 里已经算好）。
    """
    symbol = result.symbol
    decision = result.decision
    decision_payload = result.decision_payload
    near_miss = result.near_miss
    entry_near_miss = result.entry_near_miss
    debug = result.debug
    kline_timestamp = result.kline_timestamp
    data_health = result.data_health
    audit.write_decision(decision_payload)
    summary.record_decision(decision_payload)
    if near_miss is not None:
        audit.write_near_miss(near_miss)
        summary.record_near_miss(near_miss)
    stress = stress_decision(
        exposure_pct=decision.max_symbol_exposure_pct if decision.action in {"PROBE", "DIRECT"} else 0.0,
        leverage=decision.leverage,
        adverse_move_pct=args.stress_move_pct,
        max_loss_pct=args.max_stress_loss_pct,
    )
    stress["symbol"] = symbol
    summary.record_stress(stress)
    price = float(debug.get("kline", {}).get("close") or synthetic_price(symbol))
    draft = build_live_entry_order_draft(
        decision,
        event_id=f"dry-run-{symbol}-{now}",
        trace_id=f"dry-run-{now}",
        correlation_id=f"dry-run-{symbol}",
        price=price,
        timestamp=now,
        strategy_version="entry-chain-vps-dry-run",
    )
    draft_payload = draft.to_dict()
    draft_payload["stress"] = stress
    audit.write_order_draft(draft_payload)
    for attribution_row in attribution_events(symbol, now, decision_payload, draft_payload, price):
        audit.write_attribution(attribution_row)
    paper_events = paper.on_decision(
        symbol=symbol,
        decision_payload=decision_payload,
        draft_payload=draft_payload,
        kline=debug.get("kline", {}),
        timestamp=int(debug.get("kline", {}).get("timestamp") or now),
    )
    for ab_ledger in paper_exit_ab_ledgers.values():
        ab_ledger.on_decision(
            symbol=symbol,
            decision_payload=decision_payload,
            draft_payload=draft_payload,
            kline=debug.get("kline", {}),
            timestamp=kline_timestamp,
        )
    mirror_ab_events = update_mirror_ab_ledgers(
        ab_ledgers=paper_exit_ab_ledgers,
        symbol=symbol,
        near_miss=entry_near_miss,
        config=config,
        kline=debug.get("kline", {}),
        timestamp=kline_timestamp,
    )
    scout_events = update_scout_micro_ledger(
        scout_paper=scout_paper,
        symbol=symbol,
        near_miss=entry_near_miss,
        config=config,
        data_health=data_health,
        kline=debug.get("kline", {}),
        timestamp=kline_timestamp,
    )
    if near_miss is not None:
        audit.write_scout_decision(
            build_scout_decision_audit(
                symbol=symbol,
                near_miss=near_miss,
                config=config,
                data_health=data_health,
                scout_paper=scout_paper,
                timestamp=kline_timestamp,
                experiment_circuit_active=result.experiment_circuit_active,
                accepted=bool(scout_events and any(event.startswith("PAPER_OPEN:") for event in scout_events)),
            )
        )
    runtime_lines.extend(render_symbol_log(symbol, result.context, decision_payload, draft_payload, stress, debug))
    runtime_lines.extend(render_paper_log(symbol, paper_events))
    runtime_lines.extend(render_mirror_ab_log(symbol, mirror_ab_events))
    runtime_lines.extend(render_scout_micro_log(symbol, scout_events))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run AI300 entry-chain in dry-run mode without exchange mutation.")
    # configs/entry_chain.dry_run.json was deleted from the working tree; it was value-identical
    # to the conservative tier, so this default keeps the exact same behaviour as before.
    parser.add_argument("--config", default="configs/entry_chain.dry_run_conservative.json")
    parser.add_argument("--output-dir")
    parser.add_argument("--log-root", default="reports/dry_run/local")
    parser.add_argument("--log-date")
    parser.add_argument("--paper-state-dir")
    parser.add_argument("--symbols")
    parser.add_argument("--interval-seconds", type=float, default=60.0)
    parser.add_argument("--align-to-kline-close", action="store_true")
    parser.add_argument("--kline-interval-seconds", type=int, default=900)
    parser.add_argument("--post-close-delay-seconds", type=float, default=5.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--target-tier", default="conservative", choices=["conservative", "balanced", "aggressive"])
    parser.add_argument("--stress-move-pct", type=float, default=0.20)
    parser.add_argument("--max-stress-loss-pct", type=float, default=0.25)
    parser.add_argument("--near-miss-min-score", type=float, default=82.0)
    parser.add_argument("--market-data-source", default="synthetic", choices=["synthetic", "public-binance"])
    parser.add_argument("--public-kline-limit", type=int, default=240)
    parser.add_argument(
        "--http-timeout",
        type=float,
        default=10.0,
        help="公网行情请求超时(秒)。默认值保持历史行为;高延迟/代理链路下可调大,"
        "否则热身取数会 URLError 并静默退化到 synthetic 数据。",
    )
    return parser.parse_args()


def dry_run_assumptions(config: EntryChainConfig) -> dict[str, Any]:
    return {
        "direct_risk_pct": config.direct_risk_pct,
        "probe_risk_pct": config.probe_risk_pct,
        "max_active_symbols": config.max_active_symbols,
        "max_total_exposure_pct": config.max_total_exposure_pct,
        "max_same_direction_exposure_pct": config.max_same_direction_exposure_pct,
        "max_symbol_trades_per_day": config.max_symbol_trades_per_day,
        "daily_max_trades_base": config.daily_max_trades_base,
        "min_daily_trades": config.min_daily_trades,
        "paper_fee_bps": FEE_BPS,
        "paper_slippage_bps": SLIPPAGE_BPS,
        "paper_tp_levels": list(TP_LEVELS),
        "paper_tp_fractions": list(TP_FRACTIONS),
        "pnl_accounting_mode": "notional_primary_margin_reporting",
        "net_beta_exposure_model": NET_BETA_EXPOSURE_MODEL_NAME,
        "paper_exit_mode": config.paper_exit_mode,
        "paper_exit_trend_trigger_r": config.paper_exit_trend_trigger_r,
        "paper_exit_trailing_r_mult": config.paper_exit_trailing_r_mult,
        "scout_micro_exit_mode": config.scout_micro_exit_mode,
        "scout_micro_exit_trend_trigger_r": config.scout_micro_exit_trend_trigger_r,
        "scout_micro_exit_trailing_r_mult": config.scout_micro_exit_trailing_r_mult,
        "quadrant_thresholds": {
            "trend_ema_min": config.quadrant_trend_ema_min,
            "price_action_min": config.quadrant_price_action_min,
            "flow_cvd_min": config.quadrant_flow_cvd_min,
            "cci_min": config.quadrant_cci_min,
        },
        "scout_micro_q1_rr_gap_enabled": config.scout_micro_q1_rr_gap_enabled,
        "scout_micro_q1_rr_gap_min_score": config.scout_micro_q1_rr_gap_min_score,
        "scout_micro_q1_rr_gap_min_cvd_score": config.scout_micro_q1_rr_gap_min_cvd_score,
        "scout_micro_q3_to_q1_enabled": config.scout_micro_q3_to_q1_enabled,
        "scout_micro_q3_to_q1_min_score": config.scout_micro_q3_to_q1_min_score,
        "scout_micro_q3_to_q1_confirm_bars": config.scout_micro_q3_to_q1_confirm_bars,
        "scout_micro_q2_pending_enabled": config.scout_micro_q2_pending_enabled,
        "scout_micro_q2_pending_min_score": config.scout_micro_q2_pending_min_score,
        "scout_micro_q2_pending_min_pa_score": config.scout_micro_q2_pending_min_pa_score,
        "scout_micro_q2_pending_confirm_bars": config.scout_micro_q2_pending_confirm_bars,
        "scout_micro_q2_pending_confirm_cci_score": config.scout_micro_q2_pending_confirm_cci_score,
        "quadrant_pending_state_enabled": config.quadrant_pending_state_enabled,
        "dry_run_q1_trend_launch_enabled": config.dry_run_q1_trend_launch_enabled,
        "dry_run_q1_trend_launch_min_score": config.dry_run_q1_trend_launch_min_score,
        "dry_run_q1_trend_launch_min_pa_score": config.dry_run_q1_trend_launch_min_pa_score,
        "dry_run_q1_trend_launch_min_fib_score": config.dry_run_q1_trend_launch_min_fib_score,
        "dry_run_q1_trend_launch_min_cvd_score": config.dry_run_q1_trend_launch_min_cvd_score,
        "dry_run_q1_trend_launch_min_rr_score": config.dry_run_q1_trend_launch_min_rr_score,
        "dry_run_q1_trend_launch_base_exposure_pct": config.dry_run_q1_trend_launch_base_exposure_pct,
        "dry_run_q1_trend_launch_exit_mode": config.dry_run_q1_trend_launch_exit_mode,
        "dry_run_q1_trend_launch_allow_degraded_data": config.dry_run_q1_trend_launch_allow_degraded_data,
        "mirror_ab_enabled": config.mirror_ab_enabled,
        "mirror_ab_min_score": config.mirror_ab_min_score,
        "mirror_ab_notional": config.mirror_ab_notional,
        "mirror_ab_allowed_reasons": list(config.mirror_ab_allowed_reasons),
        "mirror_ab_include_q1_watch": config.mirror_ab_include_q1_watch,
        "paper_ab_auto_report_enabled": config.paper_ab_auto_report_enabled,
        "paper_ab_report_closed_trade_interval": config.paper_ab_report_closed_trade_interval,
        "paper_ab_auto_switch_enabled": config.paper_ab_auto_switch_enabled,
        "paper_ab_auto_switch_min_reports": config.paper_ab_auto_switch_min_reports,
        "paper_ab_auto_switch_min_closed_trades": config.paper_ab_auto_switch_min_closed_trades,
        "paper_ab_auto_switch_payoff_mult": config.paper_ab_auto_switch_payoff_mult,
        "dry_run_q1_green_channel_enabled": config.dry_run_q1_green_channel_enabled,
        "dry_run_q1_green_channel_notional_mult": config.dry_run_q1_green_channel_notional_mult,
        "dry_run_q1_green_channel_min_score": config.dry_run_q1_green_channel_min_score,
        "dry_run_q1_green_channel_min_pa_score": config.dry_run_q1_green_channel_min_pa_score,
        "dry_run_q1_green_channel_min_cvd_score": config.dry_run_q1_green_channel_min_cvd_score,
        "dry_run_q1_green_channel_base_exposure_pct": config.dry_run_q1_green_channel_base_exposure_pct,
        "dry_run_q1_green_channel_exit_mode": config.dry_run_q1_green_channel_exit_mode,
        "experiment_war_fund_loss_limit": config.experiment_war_fund_loss_limit,
        "experiment_daily_loss_limit": config.experiment_daily_loss_limit,
        "main_channel_war_fund_loss_limit": config.main_channel_war_fund_loss_limit,
        "net_beta_enforcement": config.net_beta_enforcement,
        "scout_micro_mission_stop_circuit_enabled": config.scout_micro_mission_stop_circuit_enabled,
        "scout_micro_mission_stop_circuit_count": config.scout_micro_mission_stop_circuit_count,
        "scout_micro_mission_stop_circuit_hours": config.scout_micro_mission_stop_circuit_hours,
        "scout_micro_allow_degraded_data": config.scout_micro_allow_degraded_data,
        "scout_micro_reversal_pivot_enabled": config.scout_micro_reversal_pivot_enabled,
        "scout_micro_reversal_pivot_min_score": config.scout_micro_reversal_pivot_min_score,
        "scout_micro_reversal_pivot_max_cvd_score": config.scout_micro_reversal_pivot_max_cvd_score,
        "scout_micro_reversal_pivot_max_cci_score": config.scout_micro_reversal_pivot_max_cci_score,
        "scout_micro_reversal_pivot_notional": config.scout_micro_reversal_pivot_notional,
        # 2026-12-05 两项：配置回显。这里只是"配了什么"，运行时**生效情况**（采样时刻、
        # 被拦标的）在 summary 的 `universe_liquidity_filter` 块与启动日志里。
        "min_quote_volume_24h": float(getattr(config, "min_quote_volume_24h", 0.0) or 0.0),
        "same_bar_same_side_limit": int(getattr(config, "same_bar_same_side_limit", 0) or 0),
    }


def enrich_decision_payload(
    payload: Mapping[str, Any],
    *,
    symbol: str,
    timestamp: int,
    target_tier: str,
    market_snapshot: Mapping[str, Any],
    latency_ms: int,
    debug: Mapping[str, Any],
) -> dict[str, Any]:
    enriched = dict(payload)
    enriched["timestamp"] = timestamp
    enriched["symbol"] = symbol
    enriched["model_version"] = f"entry-chain-vps-dry-run:{target_tier}"
    enriched["market_snapshot"] = dict(market_snapshot)
    enriched["latency_ms"] = latency_ms
    enriched["warmup"] = debug.get("warmup", {})
    enriched["kline"] = debug.get("kline", {})
    enriched["score_detail"] = {
        "scores": debug.get("scores", {}),
        "points": enriched.get("component_points", {}),
        "weights": enriched.get("weights", {}),
        "diagnostics": debug.get("score_diagnostics", {}),
        "total_score": enriched.get("score"),
    }
    enriched["entry_context"] = debug.get("entry_context", {})
    # P1 批次：只在开关打开时才写这些键，默认（off）payload 一个字节都不多。
    for key in (
        "repair_v2_mode",
        "repair_v2_cvd_enabled",
        "repair_v2_score",
        "repair_v2_components",
        "repair_v2_skipped",
        "cvd_signed_ratio",
        "probe_cost_timeout_adaptive",
    ):
        if key in debug:
            enriched[key] = debug[key]
    # R-18 数据健康影子字段（纯观测，含 would_reject 与 hard_gate_applied=False，绝不改判 action）
    if "market_data_health_shadow" in debug:
        enriched["market_data_health_shadow"] = debug["market_data_health_shadow"]
    metadata = enriched.get("metadata", {})
    if isinstance(metadata, Mapping):
        for key in ("experiment_id", "entry_channel", "source_quadrant", "exit_mode"):
            if key in metadata:
                enriched[key] = metadata[key]
    return enriched


def paper_exit_config(config: EntryChainConfig, *, scout: bool, mode_override: str | None = None) -> PaperExitConfig:
    """主账本 PaperExitConfig 恒取 config.paper_exit_mode（R-00 锁定），mode_override 仅为兼容旧调用签名保留且被忽略。"""
    if scout:
        return PaperExitConfig(
            mode=config.scout_micro_exit_mode,
            trend_trigger_r=config.scout_micro_exit_trend_trigger_r,
            trailing_r_mult=config.scout_micro_exit_trailing_r_mult,
            min_stop_pct=config.min_stop_pct,
            max_stop_pct=config.max_stop_pct,
            enforce_ledger_exit_mode=True,
        )
    return PaperExitConfig(
        mode=str(config.paper_exit_mode),
        trend_trigger_r=config.paper_exit_trend_trigger_r,
        trailing_r_mult=config.paper_exit_trailing_r_mult,
        min_stop_pct=config.min_stop_pct,
        max_stop_pct=config.max_stop_pct,
        enforce_ledger_exit_mode=True,
    )


def build_paper_exit_ab_ledgers(output_dir: Path, state_dir: Path, config: EntryChainConfig) -> dict[str, PaperTradingLedger]:
    # R-17/R-00：各臂独立 exit_config 且 enforce_ledger_exit_mode=True，
    # 防止共享 decision_payload["exit_mode"] 把某一臂的出场模式覆盖掉。
    ledgers = {
        "legacy": PaperTradingLedger(
            output_dir / "paper_ab" / "legacy",
            state_dir=state_dir / "paper_ab" / "legacy",
            exit_config=PaperExitConfig(mode="legacy", enforce_ledger_exit_mode=True),
            ledger_id="ab_legacy",  # P0 A6
        ),
        "trend_capture": PaperTradingLedger(
            output_dir / "paper_ab" / "trend_capture",
            state_dir=state_dir / "paper_ab" / "trend_capture",
            exit_config=PaperExitConfig(
                mode="trend_capture",
                trend_trigger_r=config.mirror_ab_payoff_trend_trigger_r if config.mirror_ab_payoff_pilot_enabled else config.paper_exit_trend_trigger_r,
                trailing_r_mult=config.paper_exit_trailing_r_mult,
                early_breakeven_enabled=config.mirror_ab_payoff_pilot_enabled,
                early_breakeven_trigger_r=config.mirror_ab_payoff_early_breakeven_trigger_r,
                enforce_ledger_exit_mode=True,
            ),
            ledger_id="ab_trend_capture",  # P0 A6
        ),
    }
    if getattr(config, "paper_ab_pure_ladder_enabled", False):
        # 第三条臂:同 mode,仅关掉防御性覆盖层(Q3 减半 / Q4 全平),
        # 用于隔离"防御层"对 R 分布的贡献。不改动 legacy / trend_capture 的行为。
        ledgers["pure_ladder"] = PaperTradingLedger(
            output_dir / "paper_ab" / "pure_ladder",
            state_dir=state_dir / "paper_ab" / "pure_ladder",
            exit_config=PaperExitConfig(mode="legacy", defensive_overlay=False, enforce_ledger_exit_mode=True),
            ledger_id="ab_pure_ladder",  # P0 A6
        )
    return ledgers


def update_pool_external_positions(
    *,
    now: int,
    symbols: Sequence[str],
    paper: PaperTradingLedger,
    paper_exit_ab_ledgers: Mapping[str, PaperTradingLedger],
    args: argparse.Namespace,
    config: EntryChainConfig,
) -> dict[str, Any]:
    """R-05 池外未平仓标的 position-only 更新（绝不进入入场链、绝不开新仓）。

    - 开关：``getattr(config, "pool_external_position_management_enabled", True)``；关闭时不拉取、不写账本。
    - 管理范围：``(主账本 ∪ 各 AB 臂持仓标的) - 当前池 symbols``，主账本与 AB 臂各自只更新自己持有的标的。
    - 拉取 Binance 15m 已闭合 bar 逐根喂给 ``update_position_only``；失败或坏价不覆盖 ``last_price``，
      由 ``stale_mark_report`` 标记 ``POSITION_MARK_STALE`` 并从风险预算正贡献中剔除陈旧浮盈。
    """
    enabled = bool(getattr(config, "pool_external_position_management_enabled", POOL_EXTERNAL_POSITION_MANAGEMENT_DEFAULT))
    pool_set = {str(s).upper() for s in symbols}
    all_ledgers: list[PaperTradingLedger] = [paper, *paper_exit_ab_ledgers.values()]
    open_all: set[str] = set()
    for ledger in all_ledgers:
        open_all.update(str(s).upper() for s in ledger.positions)
    external = sorted(open_all - pool_set) if enabled else []
    max_age = int(getattr(config, "position_mark_max_age_seconds", 1800) or 1800)
    per_symbol: dict[str, dict[str, Any]] = {}
    if args.market_data_source != "public-binance":
        # synthetic 模式不访问公网；若存在池外持仓，仅通过 stale_mark_report 如实暴露陈旧标记。
        external_fetch = []
    else:
        external_fetch = external
    for symbol in external:
        info: dict[str, Any] = {"bars_applied": 0, "events": [], "error": None, "allow_open": False}
        try:
            last_ts_candidates = [
                int(ledger.positions[symbol].last_processed_kline_ts)
                for ledger in all_ledgers
                if symbol in ledger.positions
            ]
            oldest_last_ts = min(last_ts_candidates) if last_ts_candidates else now - 86400
            limit = max(5, min(1500, int((now - oldest_last_ts) // 900) + 10))
            bars = sorted(fetch_public_klines(symbol, "15m", limit=limit), key=lambda b: b.timestamp)
            seen_bar_ts: set[int] = set()
            for bar in bars:
                bar_ts = int(bar.timestamp)
                if bar_ts in seen_bar_ts:
                    continue
                seen_bar_ts.add(bar_ts)
                kline_dict = {
                    "timestamp": bar_ts,
                    "open": bar.open,
                    "high": bar.high,
                    "low": bar.low,
                    "close": bar.close,
                    "volume": bar.volume,
                }
                # 只处理每本账本尚未处理过的 bar，避免重复推进已结算 K 线
                updated_any = False
                for ledger in all_ledgers:
                    if symbol not in ledger.positions:
                        continue
                    if bar_ts <= int(ledger.positions[symbol].last_processed_kline_ts):
                        continue
                    evs = ledger.update_position_only(symbol, kline_dict, bar_ts, decision_payload=None)
                    info["events"].extend(evs or [])
                    updated_any = True
                if updated_any:
                    info["bars_applied"] += 1
            # R-18 影子数据健康覆盖池外未平仓标的（item 722）：只记录 would_reject，绝不触碰出场/入场行为
            if getattr(config, "market_data_health_shadow_enabled", True):
                info["market_data_health_shadow"] = evaluate_market_data_health(
                    bars,
                    now_ts=int(now),
                    interval_s=900,
                    post_close_delay_s=float(getattr(args, "post_close_delay_seconds", 10.0) or 10.0),
                )
        except Exception as exc:  # noqa: BLE001 - 拉取失败保持旧标记并由 stale 报告暴露
            info["error"] = f"{exc.__class__.__name__}: {exc}"
        per_symbol[symbol] = info
    stale_report = paper.stale_mark_report(int(now), max_age_seconds=max_age)
    return {
        "enabled": enabled,
        "allow_open": False,
        "interface": "update_position_only",
        "external_symbols": external,
        "per_symbol": per_symbol,
        "stale_mark_report": stale_report,
    }


def paper_ab_state_dir(state_dir: Path) -> Path:
    return state_dir / "paper_ab"


def paper_ab_report_state_path(state_dir: Path) -> Path:
    return paper_ab_state_dir(state_dir) / "ab_report_state.json"


def paper_ab_switch_state_path(state_dir: Path) -> Path:
    return paper_ab_state_dir(state_dir) / "ab_switch_state.json"


def load_paper_ab_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def write_paper_ab_state(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def effective_paper_exit_mode(config: EntryChainConfig, state_dir: Path) -> str:
    """R-00：主账本生效 exit_mode 恒等于正式配置 config.paper_exit_mode（LOCKED_TO_CONFIG）。

    ``ab_switch_state.json`` 里的 ``paper_exit_mode_override`` 只允许作为 shadow 建议存在，
    即使存在伪造/历史 override 且 ``paper_ab_auto_switch_enabled=True`` 也不得改变主账本模式。
    """
    return str(config.paper_exit_mode)


def paper_exit_ab_summary(ab_ledgers: Mapping[str, PaperTradingLedger], timestamp: int) -> dict[str, Any]:
    return {name: ledger.summary(timestamp) for name, ledger in sorted(ab_ledgers.items())}


def paper_ab_closed_stats(ledger: PaperTradingLedger) -> dict[str, Any]:
    """按 position_id 聚合 REDUCE + CLOSE 全腿 net_pnl_full（仅统计出现过 PAPER_CLOSE 的已平仓持仓）。"""
    groups: dict[Any, dict[str, Any]] = {}
    for idx, row in enumerate(ledger.trade_events()):
        if row.get("event") not in ("PAPER_CLOSE", "PAPER_REDUCE"):
            continue
        pid = row.get("position_id")
        key = ("pid", str(pid)) if pid else ("row", idx)
        bucket = groups.setdefault(key, {"pnl": 0.0, "closed": False, "entry_channel": None})
        pnl_val = row.get("net_pnl_full")
        if pnl_val is None:
            pnl_val = row.get("position_realized_pnl")
        if pnl_val is None:
            pnl_val = row.get("net_pnl")
        bucket["pnl"] += float(pnl_val or 0.0)
        if row.get("event") == "PAPER_CLOSE":
            bucket["closed"] = True
        if bucket["entry_channel"] is None and row.get("entry_channel") is not None:
            bucket["entry_channel"] = row.get("entry_channel")
    closed = [b for b in groups.values() if b["closed"]]
    # 2026-10-31 评审 P0:只读 net_pnl_full（全成本口径，建仓+出场），全腿合计。
    def _stats(pnls: list[float]) -> dict[str, Any]:
        wins = [item for item in pnls if item > 0.0]
        losses = [item for item in pnls if item < 0.0]
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        avg_win = gross_profit / len(wins) if wins else 0.0
        avg_loss = gross_loss / len(losses) if losses else 0.0
        return {
            "closed_trades": len(pnls),
            "realized_pnl": sum(pnls),
            "win_rate": len(wins) / len(pnls) if pnls else 0.0,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "actual_payoff_ratio": avg_win / avg_loss if avg_loss > 0.0 else (avg_win if avg_win > 0.0 else 0.0),
            "profit_factor": gross_profit / gross_loss if gross_loss > 0.0 else (gross_profit if gross_profit > 0.0 else 0.0),
        }

    pnls = [float(b["pnl"]) for b in closed]
    real_pnls = [float(b["pnl"]) for b in closed if b["entry_channel"] != "mirror_ab_sample"]
    result = _stats(pnls)
    # 兼容旧键名(有下游读 realized_margin_pnl),但值现在是全成本 notional 口径
    result["realized_margin_pnl"] = result["realized_pnl"]
    result["pnl_basis"] = "net_pnl_full"
    result["pnl_aggregation"] = "position_id_all_legs_reduce_plus_close"
    result["excluding_mirror"] = _stats(real_pnls)
    result["excluding_mirror"]["mirror_trades"] = len(pnls) - len(real_pnls)
    return result


def maybe_write_paper_ab_auto_report(
    *,
    output_dir: Path,
    state_dir: Path,
    config: EntryChainConfig,
    ab_ledgers: Mapping[str, PaperTradingLedger],
    timestamp: int,
) -> dict[str, Any] | None:
    if not config.paper_ab_auto_report_enabled:
        return None
    if "legacy" not in ab_ledgers or "trend_capture" not in ab_ledgers:
        return None
    interval = max(1, int(config.paper_ab_report_closed_trade_interval))
    stats = {name: paper_ab_closed_stats(ledger) for name, ledger in sorted(ab_ledgers.items())}
    closed_count = min(int(item["closed_trades"]) for item in stats.values())
    batch = closed_count // interval
    report_state_path = paper_ab_report_state_path(state_dir)
    report_state = load_paper_ab_state(report_state_path)
    last_batch = int(report_state.get("last_report_batch") or 0)
    if batch <= 0 or batch <= last_batch:
        return None

    report = {
        "timestamp": timestamp,
        "batch": batch,
        "closed_trade_interval": interval,
        "closed_trade_count": closed_count,
        "ledgers": stats,
        "main_ledger_exit_mode_guard": MAIN_LEDGER_EXIT_MODE_GUARD,
        "shadow_only": True,
        "eligible_for_main_ledger_switch": False,
        "recommendation_note": (
            "shadow 出场建议，未通过确认性 OOS；主账本 exit_mode 锁定在 config.paper_exit_mode，"
            "override 不影响主账本（R-00）"
        ),
        "assumptions": {
            "auto_report_enabled": config.paper_ab_auto_report_enabled,
            "auto_switch_enabled": config.paper_ab_auto_switch_enabled,
            "auto_switch_min_reports": config.paper_ab_auto_switch_min_reports,
            "auto_switch_min_closed_trades": config.paper_ab_auto_switch_min_closed_trades,
            "auto_switch_payoff_mult": config.paper_ab_auto_switch_payoff_mult,
        },
    }
    trend = stats["trend_capture"]
    legacy = stats["legacy"]
    qualifies = _paper_ab_trend_capture_qualifies(trend, legacy, config)
    report_state["last_report_batch"] = batch
    report_state["report_count"] = int(report_state.get("report_count") or 0) + 1
    report_state["qualifying_streak"] = int(report_state.get("qualifying_streak") or 0) + 1 if qualifies else 0
    report_state["last_report"] = {
        "timestamp": timestamp,
        "batch": batch,
        "closed_trade_count": closed_count,
        "trend_capture_qualified": qualifies,
    }
    switch_payload = maybe_update_paper_ab_auto_switch(
        state_dir=state_dir,
        config=config,
        report_state=report_state,
        report=report,
        timestamp=timestamp,
    )
    if switch_payload:
        report["auto_switch"] = switch_payload
    write_paper_ab_state(report_state_path, report_state)
    report_dir = output_dir / "paper_ab" / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    stem = f"ab_report_batch_{batch:04d}"
    (report_dir / f"{stem}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    (report_dir / f"{stem}.md").write_text(render_paper_ab_report_markdown(report), encoding="utf-8")
    return report


def maybe_update_paper_ab_auto_switch(
    *,
    state_dir: Path,
    config: EntryChainConfig,
    report_state: Mapping[str, Any],
    report: Mapping[str, Any],
    timestamp: int,
) -> dict[str, Any] | None:
    if not config.paper_ab_auto_switch_enabled:
        return None
    closed_trade_count = int(report.get("closed_trade_count") or 0)
    if closed_trade_count < int(config.paper_ab_auto_switch_min_closed_trades):
        return None
    if int(report_state.get("qualifying_streak") or 0) < int(config.paper_ab_auto_switch_min_reports):
        return None
    switch_path = paper_ab_switch_state_path(state_dir)
    switch_state = load_paper_ab_state(switch_path)
    if str(switch_state.get("paper_exit_mode_override") or "").lower() == "trend_capture":
        return switch_state
    switch_state = {
        "paper_exit_mode_override": "trend_capture",
        "scope": "shadow_only",
        "main_ledger_exit_mode_guard": MAIN_LEDGER_EXIT_MODE_GUARD,
        "main_ledger_applied": False,
        "triggered_at": timestamp,
        "trigger_report_batch": report.get("batch"),
        "trigger_closed_trade_count": closed_trade_count,
        "trigger_reason": "trend_capture_payoff_ratio_advantage",
        "auto_switch_min_reports": config.paper_ab_auto_switch_min_reports,
        "auto_switch_payoff_mult": config.paper_ab_auto_switch_payoff_mult,
    }
    write_paper_ab_state(switch_path, switch_state)
    return switch_state


def _paper_ab_trend_capture_qualifies(
    trend: Mapping[str, Any],
    legacy: Mapping[str, Any],
    config: EntryChainConfig,
) -> bool:
    trend_payoff = float(trend.get("actual_payoff_ratio") or 0.0)
    legacy_payoff = float(legacy.get("actual_payoff_ratio") or 0.0)
    if trend_payoff <= 0.0:
        return False
    if legacy_payoff <= 0.0:
        return True
    return trend_payoff >= legacy_payoff * float(config.paper_ab_auto_switch_payoff_mult)


def render_paper_ab_report_markdown(report: Mapping[str, Any]) -> str:
    ledgers = report.get("ledgers", {})
    lines = [
        "# Paper Exit A/B Auto Report",
        "",
        f"- batch: {report.get('batch')}",
        f"- closed_trade_count: {report.get('closed_trade_count')}",
        "",
        "| ledger | closed_trades | pnl | win_rate | payoff_ratio | profit_factor |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    if isinstance(ledgers, Mapping):
        for name, stats in sorted(ledgers.items()):
            if not isinstance(stats, Mapping):
                continue
            lines.append(
                "| "
                f"{name} | {stats.get('closed_trades')} | {float(stats.get('realized_margin_pnl') or 0.0):.4f} | "
                f"{float(stats.get('win_rate') or 0.0):.4f} | {float(stats.get('actual_payoff_ratio') or 0.0):.4f} | "
                f"{float(stats.get('profit_factor') or 0.0):.4f} |"
            )
    if report.get("auto_switch"):
        lines.extend(["", "## Auto Switch", "", "triggered: true"])
    return "\n".join(lines) + "\n"


def write_paper_summary_with_ab(
    output_dir: Path,
    paper: PaperTradingLedger,
    ab_ledgers: Mapping[str, PaperTradingLedger],
    timestamp: int,
) -> None:
    payload = paper.summary(timestamp)
    payload["ab_ledger"] = paper_exit_ab_summary(ab_ledgers, timestamp)
    (output_dir / "paper_summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def portfolio_exposure_snapshot(
    snapshot: PortfolioStateSnapshot,
    config: EntryChainConfig,
    positions: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    net_side_exposure_pct = snapshot.same_direction_long_pct - snapshot.same_direction_short_pct
    net_beta_exposure_pct = compute_net_beta_exposure(positions or {})
    return {
        "active_symbols": sorted(snapshot.active_symbols),
        "open_position_count": snapshot.open_position_count,
        "total_exposure_pct": snapshot.total_exposure_pct,
        "same_direction_long_pct": snapshot.same_direction_long_pct,
        "same_direction_short_pct": snapshot.same_direction_short_pct,
        "net_side_exposure_pct": net_side_exposure_pct,
        "max_total_exposure_pct": config.max_total_exposure_pct,
        "max_same_direction_exposure_pct": config.max_same_direction_exposure_pct,
        "portfolio_trades_today": snapshot.portfolio_trades_today,
        "daily_profit_pct": snapshot.daily_profit_pct,
        "symbol_exposure_pct": dict(sorted(snapshot.symbol_exposure_pct.items())),
        "net_beta_exposure_pct": net_beta_exposure_pct,
        "net_beta_exposure_cap_pct": NET_BETA_EXPOSURE_CAP_PCT,
        "net_beta_exposure_model": NET_BETA_EXPOSURE_MODEL_NAME,
    }


def build_near_miss_payload(
    decision_payload: Mapping[str, Any],
    *,
    min_score: float,
    min_score_by_quadrant: Mapping[str, float] | None = None,
) -> dict[str, Any] | None:
    action = str(decision_payload.get("action") or "").upper()
    if action in {"PROBE", "DIRECT"}:
        return None
    score = float(decision_payload.get("score") or 0.0)
    reasons = decision_payload.get("reasons", [])
    reason_list = [str(item) for item in reasons] if isinstance(reasons, list) else [str(reasons)]
    primary_reason = next((item for item in reason_list if item != "FIB_PA_ARCHITECTURE_WEIGHTS"), reason_list[0] if reason_list else "")
    kline = decision_payload.get("kline", {}) if isinstance(decision_payload.get("kline"), Mapping) else {}
    entry_context = decision_payload.get("entry_context", {}) if isinstance(decision_payload.get("entry_context"), Mapping) else {}
    score_detail = decision_payload.get("score_detail", {}) if isinstance(decision_payload.get("score_detail"), Mapping) else {}
    component_points = decision_payload.get("component_points", {})
    diagnostics = score_detail.get("diagnostics", {}) if isinstance(score_detail, Mapping) else {}
    payload = {
        "timestamp": decision_payload.get("timestamp"),
        "symbol": decision_payload.get("symbol"),
        "action": action,
        "score": score,
        "reasons": reason_list,
        "primary_reason": primary_reason,
        "scout_candidate": True,
        "intended_side": str(entry_context.get("side") or decision_payload.get("side") or "NONE").upper(),
        "entry_price": kline.get("close"),
        "kline_timestamp": kline.get("timestamp"),
        "component_points": dict(component_points) if isinstance(component_points, Mapping) else {},
        "diagnostics": dict(diagnostics) if isinstance(diagnostics, Mapping) else {},
        "entry_context": dict(entry_context),
    }
    if _is_targeted_long_offset_near_miss(payload):
        payload["targeted_long_offset"] = True
        payload["scout_tags"] = ["TARGETED_LONG_OFFSET"]
    else:
        # per-quadrant 采样覆盖(Task A 修复):Q2/Q3 等象限特定 mission 的候选
        # 不被全局 near_miss_min_score 截断;其余象限用全局门槛。
        quadrant = str(decision_payload.get("quadrant") or "").upper()
        effective_min = float((min_score_by_quadrant or {}).get(quadrant, min_score))
        if score < effective_min:
            return None
    return payload


def build_q1_green_channel_decision(
    *,
    base_decision: EntryChainDecision,
    near_miss: Mapping[str, Any] | None,
    config: EntryChainConfig,
    data_health: str,
    paper: PaperTradingLedger,
    entry_context: EntryChainContext | None = None,
) -> EntryChainDecision | None:
    if not _q1_trend_launch_eligible(near_miss, config, data_health):
        return None
    assert near_miss is not None
    side = str(near_miss.get("intended_side") or "").upper()
    rr_points = _component_point(near_miss, "risk_reward_geometry")
    rr_factor = max(0.25, min(1.0, rr_points / 8.0))
    exposure_pct = float(config.dry_run_q1_trend_launch_base_exposure_pct) * rr_factor
    cap_context = entry_context or _q1_risk_context_from_near_miss(near_miss, paper, side)
    notional = round(max(0.0, cap_context.account_equity * exposure_pct), 4)
    cap_diagnostics = _notional_cap_diagnostics(
        "PROBE",
        _q1_float(near_miss.get("score")),
        cap_context,
        config,
        _q1_float(base_decision.max_symbol_exposure_pct),
        selected_leverage=1,
    )
    notional_cap = float(cap_diagnostics["final_notional"])
    notional = round(min(notional, notional_cap), 4)
    reasons = tuple(
        dict.fromkeys(
            [
                *base_decision.reasons,
                "DRY_RUN_Q1_TREND_LAUNCH",
                f"EXPERIMENT_{FOUR_QUADRANT_EXPERIMENT_ID}",
                *[str(item) for item in near_miss.get("reasons", [])],
            ]
        )
    )
    metadata = dict(base_decision.metadata)
    metadata.update(
        {
            "symbol": str(near_miss.get("symbol") or metadata.get("symbol") or "").strip().upper(),
            "experiment_id": FOUR_QUADRANT_EXPERIMENT_ID,
            "entry_channel": "q1_trend_launch",
            "source_quadrant": "Q1",
            "exit_mode": config.dry_run_q1_trend_launch_exit_mode,
            "q1_trend_launch_rr_factor": rr_factor,
            "q1_trend_launch_source": near_miss.get("q2_pending_source") or near_miss.get("q3_pending_source"),
            "risk_budget": cap_diagnostics,
            "q1_custom_notional_before_cap": round(max(0.0, cap_context.account_equity * exposure_pct), 4),
        }
    )
    return replace(
        base_decision,
        action="PROBE",
        side=side,
        reasons=reasons,
        risk_allowed=True,
        leverage=1,
        notional_hint=notional,
        max_symbol_exposure_pct=exposure_pct,
        metadata=metadata,
    )


def _q1_risk_context_from_near_miss(
    near_miss: Mapping[str, Any],
    paper: PaperTradingLedger,
    side: str,
) -> EntryChainContext:
    entry_ctx = near_miss.get("entry_context", {})
    entry_ctx = entry_ctx if isinstance(entry_ctx, Mapping) else {}
    timestamp = int(_q1_float(near_miss.get("timestamp")))
    portfolio = paper.get_portfolio_state_snapshot(timestamp)
    summary = paper.summary(timestamp)
    current_equity = _q1_float(summary.get("equity"), paper.initial_equity)
    symbol = str(near_miss.get("symbol") or "").strip().upper()
    return EntryChainContext(
        symbol=symbol,
        timestamp=timestamp,
        side=side,
        component_scores={},
        quote_volume_24h=_q1_float(entry_ctx.get("quote_volume_24h"), 1e9),
        atr_pct=_q1_float(entry_ctx.get("atr_pct"), 0.01),
        expected_order_size=_q1_float(entry_ctx.get("expected_order_size"), 1_000.0),
        account_equity=current_equity,
        available_margin=current_equity,
        stop_pct=entry_ctx.get("stop_pct"),
        symbol_exposure_pct=_q1_float(
            portfolio.symbol_exposure_pct.get(symbol),
            _q1_float(entry_ctx.get("symbol_exposure_pct")),
        ),
    )
def _q1_float(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value) if value is not None else default
        return parsed if isfinite(parsed) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _add_decision_reasons(decision: EntryChainDecision, reasons: Sequence[str]) -> EntryChainDecision:
    metadata = dict(decision.metadata)
    metadata["q1_policy_reasons"] = list(dict.fromkeys([*metadata.get("q1_policy_reasons", []), *reasons]))
    return replace(
        decision,
        reasons=tuple(dict.fromkeys([*decision.reasons, *reasons])),
        metadata=metadata,
    )


def _q1_green_channel_eligible(
    near_miss: Mapping[str, Any] | None,
    config: EntryChainConfig,
    data_health: str,
) -> bool:
    # 说明:green channel 与 trend-launch 为同一通道的两套命名(08-02 报告将两者合并)。
    # 实现无条件委托 _q1_trend_launch_eligible,实际门槛/仓位全部取自
    # dry_run_q1_trend_launch_* 字段;dry_run_q1_green_channel_* 字段为兼容保留(死配置),
    # 调整它们不产生任何效果——若要独立配置 green channel 需先接线独立逻辑。
    return _q1_trend_launch_eligible(near_miss, config, data_health)


def q1_symbol_policy_rejection_reason(
    near_miss: Mapping[str, Any] | None,
    config: EntryChainConfig,
) -> str | None:
    if near_miss is None:
        return None
    symbol = str(near_miss.get("symbol") or "").strip().upper()
    if not symbol:
        return "Q1_SYMBOL_MISSING"
    if symbol in config.blacklist_symbols:
        return "Q1_SYMBOL_BLACKLISTED"
    if symbol in config.watch_only_symbols:
        return "Q1_SYMBOL_WATCH_ONLY"
    if symbol in config.observation_only_symbols:
        return "Q1_SYMBOL_OBSERVATION_ONLY"
    return None


def _q1_trend_launch_eligible(
    near_miss: Mapping[str, Any] | None,
    config: EntryChainConfig,
    data_health: str,
) -> bool:
    if not config.dry_run_q1_trend_launch_enabled:
        return False
    if near_miss is None:
        return False
    if str(data_health).upper() != "OK" and not config.dry_run_q1_trend_launch_allow_degraded_data:
        return False
    if q1_symbol_policy_rejection_reason(near_miss, config) is not None:
        return False
    if decision_quadrant(near_miss, config) != "Q1":
        return False
    if str(near_miss.get("intended_side") or "").upper() not in {"LONG", "SHORT"}:
        return False
    if _q1_float(near_miss.get("entry_price")) <= 0.0:
        return False
    side = str(near_miss.get("intended_side") or "").upper()
    # 非极值追单检查(08-02 报告 Task A 量化定义: close 不在近8根极值区间最外20%)
    # 极值位置比例由 build_context 基于近 8 根 15m K 线计算, 经 entry_context 传入
    entry_ctx = near_miss.get("entry_context")
    entry_ctx = dict(entry_ctx) if isinstance(entry_ctx, Mapping) else {}
    raw_extreme = entry_ctx.get("extreme_position_ratio")
    # 保留合法测量值 0.0(close 恰为窗口最低价时会被极值下限检查拒绝);
    # 仅当字段缺失/为 None/非数值(防御 'abc' 等脏数据)时才回退中性值 0.5。
    try:
        extreme_ratio = float(raw_extreme) if raw_extreme is not None else 0.5
    except (TypeError, ValueError):
        extreme_ratio = 0.5
    if not (
        float(config.dry_run_q1_trend_launch_extreme_ratio_min)
        <= extreme_ratio
        <= float(config.dry_run_q1_trend_launch_extreme_ratio_max)
    ):
        return False
    # LONG 方向防反转/追单(复用已有 entry_context 标志; SHORT 方向由通用极值检查覆盖)
    if side == "LONG" and (
        entry_ctx.get("long_overextension_active")
        or entry_ctx.get("long_upper_wick_risk_active")
        or entry_ctx.get("long_chase_risk_active")
    ):
        return False
    return (
        _q1_float(near_miss.get("score")) >= float(config.dry_run_q1_trend_launch_min_score)
        and _component_point(near_miss, "price_action_structure") >= float(config.dry_run_q1_trend_launch_min_pa_score)
        and _component_point(near_miss, "fibonacci_location") >= float(config.dry_run_q1_trend_launch_min_fib_score)
        and _component_point(near_miss, "flow_cvd_confirmation") >= float(config.dry_run_q1_trend_launch_min_cvd_score)
        and _component_point(near_miss, "risk_reward_geometry") >= float(config.dry_run_q1_trend_launch_min_rr_score)
    )


def apply_entry_gates(
    *,
    decision: EntryChainDecision,
    decision_payload: Mapping[str, Any],
    config: EntryChainConfig,
    context: Any = None,
    scores: Mapping[str, float] | None = None,
    kline: Mapping[str, Any] | None = None,
) -> tuple[EntryChainDecision, dict[str, Any]]:
    """声明式入场闸门(2026-10-19 条件扫描产物)。

    config.entry_gates 为空时不改变任何行为。拒单等价于把 action 降为 WATCH,
    并把 gate 判定写进 metadata.gate_trace,供下一轮扫描复用。
    """
    payload = dict(decision_payload)
    gate = EntryGate.from_config(getattr(config, "entry_gates", ()))
    if not gate or decision.action not in {"PROBE", "DIRECT"}:
        return decision, payload
    features = build_gate_features(
        context,
        scores=scores,
        kline=kline,
        score_total=payload.get("score"),
        shadow_total=(payload.get("component_points_v2_meta") or {}).get("shadow_total"),
        timestamp=payload.get("timestamp"),
    )
    verdict = gate.evaluate(features)
    payload["gate_trace"] = verdict.to_dict()
    if verdict.passed:
        return decision, payload
    reasons = list(dict.fromkeys([*decision.reasons, "ENTRY_GATE_REJECTED"]))
    metadata = dict(decision.metadata)
    metadata["entry_gate"] = verdict.to_dict()
    blocked = replace(
        decision,
        action="WATCH",
        reasons=tuple(reasons),
        risk_allowed=False,
        leverage=0,
        max_symbol_exposure_pct=0.0,
        notional_hint=0.0,
        metadata=metadata,
    )
    payload.update(
        {
            "action": blocked.action,
            "risk_allowed": blocked.risk_allowed,
            "leverage": blocked.leverage,
            "notional_hint": blocked.notional_hint,
            "reasons": list(blocked.reasons),
            "metadata": dict(blocked.metadata),
        }
    )
    return blocked, payload


def apply_experimental_quadrant_entry_rules(
    *,
    decision: EntryChainDecision,
    decision_payload: Mapping[str, Any],
    paper: PaperTradingLedger,
) -> tuple[EntryChainDecision, dict[str, Any]]:
    payload = dict(decision_payload)
    if decision.action not in {"PROBE", "DIRECT"}:
        return decision, payload
    symbol = str(payload.get("symbol") or decision.metadata.get("symbol") or "").strip().upper()
    position = paper.positions.get(symbol)
    quadrant = str(payload.get("quadrant") or "").upper()
    if position is None or not position.experiment_id or quadrant not in {"Q2", "Q3"}:
        return decision, payload
    reasons = list(dict.fromkeys([*decision.reasons, "Q2_Q3_EXPERIMENT_ADD_BLOCK"]))
    metadata = dict(decision.metadata)
    metadata["q2_q3_add_blocked"] = True
    blocked = replace(
        decision,
        action="WATCH",
        reasons=tuple(reasons),
        risk_allowed=False,
        leverage=0,
        max_symbol_exposure_pct=0.0,
        notional_hint=0.0,
        metadata=metadata,
    )
    payload.update(
        {
            "action": "WATCH",
            "risk_allowed": False,
            "leverage": 0,
            "max_symbol_exposure_pct": 0.0,
            "notional_hint": 0.0,
            "reasons": reasons,
            "q2_q3_experiment_add_blocked": True,
        }
    )
    return blocked, payload


def _is_targeted_long_offset_near_miss(payload: Mapping[str, Any]) -> bool:
    reasons = payload.get("reasons", [])
    reason_list = [str(item) for item in reasons] if isinstance(reasons, list) else [str(reasons)]
    component_points = payload.get("component_points", {})
    pa_score = 0.0
    if isinstance(component_points, Mapping):
        pa_score = float(component_points.get("price_action_structure") or 0.0)
    return (
        has_side_threshold_offset_long(reason_list)
        and str(payload.get("intended_side") or "").upper() == "LONG"
        and float(payload.get("score") or 0.0) >= 80.0
        and pa_score >= 18.0
    )


def should_open_scout_micro(
    *,
    symbol: str,
    near_miss: Mapping[str, Any] | None,
    config: EntryChainConfig,
    data_health: str,
    scout_paper: PaperTradingLedger,
    timestamp: int | None = None,
) -> bool:
    return (
        scout_micro_open_reject_reason(
            symbol=symbol,
            near_miss=near_miss,
            config=config,
            data_health=data_health,
            scout_paper=scout_paper,
            timestamp=timestamp,
        )
        is None
    )


def scout_micro_open_reject_reason(
    *,
    symbol: str,
    near_miss: Mapping[str, Any] | None,
    config: EntryChainConfig,
    data_health: str,
    scout_paper: PaperTradingLedger,
    timestamp: int | None = None,
) -> str | None:
    normalized_symbol = symbol.strip().upper()
    if normalized_symbol not in config.scout_micro_symbols:
        return "SCOUT_SYMBOL_NOT_ENABLED"
    if str(data_health).upper() != "OK" and not config.scout_micro_allow_degraded_data:
        return "SCOUT_DATA_HEALTH_DEGRADED"
    if normalized_symbol in scout_paper.positions:
        return "SCOUT_POSITION_ALREADY_OPEN"
    if near_miss is None:
        return "SCOUT_NO_NEAR_MISS"
    if str(near_miss.get("symbol") or "").strip().upper() != normalized_symbol:
        return "SCOUT_SYMBOL_MISMATCH"
    mission = scout_micro_mission(normalized_symbol, near_miss, config)
    if mission is None:
        return "SCOUT_NO_MISSION"
    if mission != "REVERSAL_PIVOT_SCOUT" and float(near_miss.get("score") or 0.0) < float(config.scout_micro_min_score):
        return "SCOUT_BELOW_MIN_SCORE"
    side = scout_micro_entry_side(near_miss, mission)
    if side not in {"LONG", "SHORT"}:
        return "SCOUT_INVALID_SIDE"
    if float(near_miss.get("entry_price") or 0.0) <= 0.0:
        return "SCOUT_INVALID_ENTRY_PRICE"
    mission_reason = _scout_micro_mission_stop_cooldown_reason(mission, config, scout_paper, timestamp)
    if mission_reason is not None:
        return mission_reason
    return _scout_micro_cooldown_reason(normalized_symbol, side, config, scout_paper, timestamp)


def build_scout_decision_audit(
    *,
    symbol: str,
    near_miss: Mapping[str, Any],
    config: EntryChainConfig,
    data_health: str,
    scout_paper: PaperTradingLedger,
    timestamp: int,
    experiment_circuit_active: bool,
    accepted: bool,
) -> dict[str, Any]:
    normalized_symbol = symbol.strip().upper()
    mission = scout_micro_mission(normalized_symbol, near_miss, config)
    if experiment_circuit_active:
        reject_reason = "EXPERIMENT_ENTRY_CIRCUIT_ACTIVE"
    else:
        reject_reason = scout_micro_open_reject_reason(
            symbol=normalized_symbol,
            near_miss=near_miss,
            config=config,
            data_health=data_health,
            scout_paper=scout_paper,
            timestamp=timestamp,
        )
    side = scout_micro_entry_side(near_miss, mission)
    return {
        "timestamp": timestamp,
        "symbol": normalized_symbol,
        "candidate": True,
        "accepted": bool(accepted),
        "mission": mission,
        "side": side,
        "source_side": str(near_miss.get("intended_side") or "").upper(),
        "reject_reason": None if accepted else reject_reason,
        "score": float(near_miss.get("score") or 0.0),
        "primary_reason": near_miss.get("primary_reason"),
        "quadrant": str(near_miss.get("quadrant") or decision_quadrant(near_miss, config)),
        "budget_state": {
            "experiment_circuit_active": bool(experiment_circuit_active),
        },
        "mission_stop_circuit_state": {
            "enabled": config.scout_micro_mission_stop_circuit_enabled,
            "reject_reason": _scout_micro_mission_stop_cooldown_reason(mission, config, scout_paper, timestamp) if mission else None,
        },
        "cooldown_state": {
            "reject_reason": _scout_micro_cooldown_reason(normalized_symbol, side, config, scout_paper, timestamp)
            if side in {"LONG", "SHORT"}
            else None,
        },
        "position_conflict_state": {
            "symbol_open": normalized_symbol in scout_paper.positions,
        },
        "war_fund_state": {
            "limit": config.experiment_war_fund_loss_limit,
        },
    }


def scout_micro_mission(symbol: str, near_miss: Mapping[str, Any], config: EntryChainConfig) -> str | None:
    normalized_symbol = symbol.strip().upper()
    if _reversal_pivot_scout_eligible(near_miss, config):
        return "REVERSAL_PIVOT_SCOUT"
    if _q2_pending_momentum_eligible(near_miss, config):
        return "Q2_PENDING_MOMENTUM"
    if _q3_to_q1_confirmation_eligible(near_miss, config):
        return "Q3_TO_Q1_CONFIRMATION"
    if _q1_rr_gap_scout_eligible(near_miss, config):
        return "Q1_RR_GAP_SCOUT"
    if _high_score_long_offset_probe_eligible(normalized_symbol, near_miss, config):
        return "HIGH_SCORE_LONG_OFFSET_PROBE"
    if _fib_continuation_scout_eligible(near_miss, config):
        return "FIB_CONTINUATION_SCOUT"
    if _watch_only_symbol_promotion_eligible(normalized_symbol, near_miss, config):
        return "WATCH_ONLY_SYMBOL_PROMOTION_TEST"
    if _scout_only_high_score_eligible(normalized_symbol, near_miss, config):
        return "SCOUT_ONLY_HIGH_SCORE"
    if normalized_symbol in config.scout_micro_rr_gap_block_symbols and _has_rr_gap_reason(near_miss):
        return None
    return None


def scout_micro_entry_side(near_miss: Mapping[str, Any], mission: str | None) -> str:
    side = str(near_miss.get("intended_side") or "").upper()
    if mission == "REVERSAL_PIVOT_SCOUT":
        if side == "LONG":
            return "SHORT"
        if side == "SHORT":
            return "LONG"
    return side


def _reversal_pivot_scout_eligible(near_miss: Mapping[str, Any], config: EntryChainConfig) -> bool:
    if not config.scout_micro_reversal_pivot_enabled:
        return False
    side = str(near_miss.get("intended_side") or "").upper()
    if side not in {"LONG", "SHORT"}:
        return False
    if float(near_miss.get("score") or 0.0) < float(config.scout_micro_reversal_pivot_min_score):
        return False
    if decision_quadrant(near_miss, config) not in {"Q1", "Q2", "Q3"}:
        return False
    if not _has_exhaustion_or_opposition_warning(near_miss):
        return False
    return (
        _component_point(near_miss, "flow_cvd_confirmation") <= float(config.scout_micro_reversal_pivot_max_cvd_score)
        or _component_point(near_miss, "cci_momentum_quality") <= float(config.scout_micro_reversal_pivot_max_cci_score)
    )


def _has_exhaustion_or_opposition_warning(near_miss: Mapping[str, Any]) -> bool:
    if "FIB_EXTENSION_EXHAUSTION_BLOCK" in _near_miss_reasons(near_miss):
        return True
    diagnostics = near_miss.get("diagnostics", {})
    if not isinstance(diagnostics, Mapping):
        return False
    rr = diagnostics.get("risk_reward_geometry", {})
    if not isinstance(rr, Mapping):
        return False
    return str(rr.get("rr_zero_reason") or "").upper() == "OPPOSITION_STRUCTURE_TOO_CLOSE"


def _high_score_long_offset_probe_eligible(symbol: str, near_miss: Mapping[str, Any], config: EntryChainConfig) -> bool:
    if symbol not in config.scout_micro_targeted_long_symbols:
        return False
    if decision_quadrant(near_miss, config) not in (config.scout_micro_high_score_long_offset_quadrants or ("Q1",)):
        return False
    if str(near_miss.get("intended_side") or "").upper() != "LONG":
        return False
    reasons = _near_miss_reasons(near_miss)
    tags = near_miss.get("scout_tags", [])
    tag_list = [str(item) for item in tags] if isinstance(tags, list) else [str(tags)]
    if not has_side_threshold_offset_long(reasons) and "TARGETED_LONG_OFFSET" not in tag_list:
        return False
    return (
        float(near_miss.get("score") or 0.0) >= float(config.scout_micro_high_score_long_offset_min_score)
        and _component_point(near_miss, "price_action_structure") >= float(config.scout_micro_high_score_long_offset_min_pa_score)
        and _component_point(near_miss, "fibonacci_location") >= float(config.scout_micro_high_score_long_offset_min_fib_score)
        and _component_point(near_miss, "flow_cvd_confirmation") >= float(config.scout_micro_high_score_long_offset_min_cvd_score)
        and _component_point(near_miss, "risk_reward_geometry") >= float(config.scout_micro_high_score_long_offset_min_rr_score)
    )


def _fib_continuation_scout_eligible(near_miss: Mapping[str, Any], config: EntryChainConfig) -> bool:
    if "FIB_EXTENSION_EXHAUSTION_BLOCK" not in _near_miss_reasons(near_miss):
        return False
    if str(near_miss.get("intended_side") or "").upper() not in {"LONG", "SHORT"}:
        return False
    return (
        float(near_miss.get("score") or 0.0) >= float(config.scout_micro_fib_continuation_min_score)
        and _component_point(near_miss, "trend_ema_context") >= float(config.scout_micro_fib_continuation_min_ema_score)
        and _component_point(near_miss, "flow_cvd_confirmation") >= float(config.scout_micro_fib_continuation_min_cvd_score)
        and _component_point(near_miss, "price_action_structure") >= float(config.scout_micro_fib_continuation_min_pa_score)
    )


def _watch_only_symbol_promotion_eligible(symbol: str, near_miss: Mapping[str, Any], config: EntryChainConfig) -> bool:
    if symbol not in config.watch_only_symbols:
        return False
    if "SYMBOL_WATCH_ONLY" not in _near_miss_reasons(near_miss):
        return False
    if float(near_miss.get("score") or 0.0) < float(config.scout_micro_watch_only_promotion_min_score):
        return False
    probe_conditions = config.probe_conditions if isinstance(config.probe_conditions, Mapping) else {}
    return (
        _component_point(near_miss, "fibonacci_location") >= float(probe_conditions.get("min_fib_score", config.scout_micro_scout_only_min_fib_score))
        and _component_point(near_miss, "price_action_structure") >= float(probe_conditions.get("min_pa_score", config.scout_micro_scout_only_min_pa_score))
        and _component_point(near_miss, "risk_reward_geometry") >= float(probe_conditions.get("min_rr_score", config.scout_micro_scout_only_min_rr_score))
    )


def _scout_only_high_score_eligible(symbol: str, near_miss: Mapping[str, Any], config: EntryChainConfig) -> bool:
    if symbol not in config.scout_micro_scout_only_symbols:
        return False
    return (
        float(near_miss.get("score") or 0.0) >= float(config.scout_micro_scout_only_min_score)
        and _component_point(near_miss, "fibonacci_location") >= float(config.scout_micro_scout_only_min_fib_score)
        and _component_point(near_miss, "price_action_structure") >= float(config.scout_micro_scout_only_min_pa_score)
        and _component_point(near_miss, "risk_reward_geometry") >= float(config.scout_micro_scout_only_min_rr_score)
    )


def _scout_micro_cooldown_reason(
    symbol: str,
    side: str,
    config: EntryChainConfig,
    scout_paper: PaperTradingLedger,
    timestamp: int | None,
) -> str | None:
    if timestamp is None:
        return None
    initial_stop_hours = int(config.scout_micro_initial_stop_cooldown_hours)
    if initial_stop_hours > 0:
        since_ts = int(timestamp) - initial_stop_hours * 3600
        rows = scout_paper.recent_closed_trades(symbol, since_ts=since_ts, until_ts=int(timestamp))
        if any(is_true_initial_stop_close(row) for row in rows):
            return "SCOUT_MICRO_INITIAL_STOP_COOLDOWN"
    same_side_hours = int(config.scout_micro_same_side_cooldown_hours)
    if same_side_hours > 0:
        since_ts = int(timestamp) - same_side_hours * 3600
        for row in scout_paper.recent_closed_trades(symbol, since_ts=since_ts, until_ts=int(timestamp)):
            if str(row.get("side") or "").upper() == side:
                return "SCOUT_MICRO_SAME_SIDE_COOLDOWN"
    return None


def _scout_micro_mission_stop_cooldown_reason(
    mission: str,
    config: EntryChainConfig,
    scout_paper: PaperTradingLedger,
    timestamp: int | None,
) -> str | None:
    if not config.scout_micro_mission_stop_circuit_enabled or timestamp is None:
        return None
    required = max(1, int(config.scout_micro_mission_stop_circuit_count))
    since_ts = int(timestamp) - max(1, int(config.scout_micro_mission_stop_circuit_hours)) * 3600
    rows = [
        row
        for row in scout_paper.recent_closed_trades_all(since_ts=since_ts, until_ts=int(timestamp))
        if str(row.get("scout_mission") or "") == mission
    ]
    rows.sort(key=lambda row: int(row.get("timestamp") or 0), reverse=True)
    recent = rows[:required]
    if len(recent) < required:
        return None
    if all(is_true_initial_stop_close(row) for row in recent):
        return f"SCOUT_MICRO_MISSION_INITIAL_STOP_CIRCUIT_{mission}"
    return None


def _has_rr_gap_reason(near_miss: Mapping[str, Any]) -> bool:
    return any("_BELOW_RISK_REWARD_GEOMETRY" in reason for reason in _near_miss_reasons(near_miss))


def _near_miss_reasons(near_miss: Mapping[str, Any]) -> list[str]:
    reasons = near_miss.get("reasons", [])
    return [str(item) for item in reasons] if isinstance(reasons, list) else [str(reasons)]


def _component_point(near_miss: Mapping[str, Any], component: str) -> float:
    points = near_miss.get("component_points", {})
    if not isinstance(points, Mapping):
        return 0.0
    return _q1_float(points.get(component))


def quadrant_axes(payload: Mapping[str, Any], config: EntryChainConfig) -> tuple[bool, bool]:
    trend_structure_ok = (
        _component_point(payload, "trend_ema_context") >= float(config.quadrant_trend_ema_min)
        and _component_point(payload, "price_action_structure") >= float(config.quadrant_price_action_min)
    )
    flow_momentum_ok = (
        _component_point(payload, "flow_cvd_confirmation") >= float(config.quadrant_flow_cvd_min)
        and _component_point(payload, "cci_momentum_quality") >= float(config.quadrant_cci_min)
    )
    return trend_structure_ok, flow_momentum_ok


def decision_quadrant(payload: Mapping[str, Any], config: EntryChainConfig) -> str:
    trend_structure_ok, flow_momentum_ok = quadrant_axes(payload, config)
    if trend_structure_ok and flow_momentum_ok:
        return "Q1"
    if trend_structure_ok:
        return "Q2"
    if flow_momentum_ok:
        return "Q3"
    return "Q4"


def annotate_quadrant(payload: Mapping[str, Any], config: EntryChainConfig) -> dict[str, Any]:
    enriched = dict(payload)
    trend_structure_ok, flow_momentum_ok = quadrant_axes(enriched, config)
    enriched["trend_structure_axis_ok"] = trend_structure_ok
    enriched["flow_momentum_axis_ok"] = flow_momentum_ok
    enriched["quadrant"] = decision_quadrant(enriched, config)
    return enriched


def _q1_rr_gap_scout_eligible(near_miss: Mapping[str, Any], config: EntryChainConfig) -> bool:
    if not config.scout_micro_q1_rr_gap_enabled:
        return False
    if decision_quadrant(near_miss, config) != "Q1":
        return False
    side = str(near_miss.get("intended_side") or "").upper()
    return (
        side in {"LONG", "SHORT"}
        and float(near_miss.get("score") or 0.0) >= float(config.scout_micro_q1_rr_gap_min_score)
        and _component_point(near_miss, "flow_cvd_confirmation") >= float(config.scout_micro_q1_rr_gap_min_cvd_score)
        and _has_rr_gap_reason(near_miss)
    )


def _q3_to_q1_confirmation_eligible(near_miss: Mapping[str, Any], config: EntryChainConfig) -> bool:
    if not config.scout_micro_q3_to_q1_enabled:
        return False
    tags = near_miss.get("scout_tags", [])
    tag_list = [str(item) for item in tags] if isinstance(tags, list) else [str(tags)]
    return "Q3_TO_Q1_CONFIRMED" in tag_list


def _q2_pending_momentum_eligible(near_miss: Mapping[str, Any], config: EntryChainConfig) -> bool:
    if not config.scout_micro_q2_pending_enabled:
        return False
    tags = near_miss.get("scout_tags", [])
    tag_list = [str(item) for item in tags] if isinstance(tags, list) else [str(tags)]
    return "Q2_PENDING_MOMENTUM_CONFIRMED" in tag_list


def build_q3_pending_candidate(near_miss: Mapping[str, Any], config: EntryChainConfig, timestamp: int) -> dict[str, Any] | None:
    if not config.scout_micro_q3_to_q1_enabled:
        return None
    if decision_quadrant(near_miss, config) != "Q3":
        return None
    side = str(near_miss.get("intended_side") or "").upper()
    if side not in {"LONG", "SHORT"}:
        return None
    if float(near_miss.get("score") or 0.0) < float(config.scout_micro_q3_to_q1_min_score):
        return None
    if _component_point(near_miss, "flow_cvd_confirmation") < float(config.scout_micro_q3_to_q1_min_cvd_score):
        return None
    expires_at = int(timestamp) + max(1, int(config.scout_micro_q3_to_q1_confirm_bars)) * 900
    return {
        "symbol": str(near_miss.get("symbol") or "").strip().upper(),
        "side": side,
        "created_at": int(timestamp),
        "expires_at": expires_at,
        "source_score": float(near_miss.get("score") or 0.0),
        "source_quadrant": "Q3",
    }


def build_q2_pending_candidate(near_miss: Mapping[str, Any], config: EntryChainConfig, timestamp: int) -> dict[str, Any] | None:
    if not config.scout_micro_q2_pending_enabled:
        return None
    if decision_quadrant(near_miss, config) != "Q2":
        return None
    side = str(near_miss.get("intended_side") or "").upper()
    if side not in {"LONG", "SHORT"}:
        return None
    if float(near_miss.get("score") or 0.0) < float(config.scout_micro_q2_pending_min_score):
        return None
    if _component_point(near_miss, "price_action_structure") < float(config.scout_micro_q2_pending_min_pa_score):
        return None
    expires_at = int(timestamp) + max(1, int(config.scout_micro_q2_pending_confirm_bars)) * 900
    return {
        "symbol": str(near_miss.get("symbol") or "").strip().upper(),
        "side": side,
        "created_at": int(timestamp),
        "expires_at": expires_at,
        "source_score": float(near_miss.get("score") or 0.0),
        "source_quadrant": "Q2",
    }


def confirm_q3_to_q1_pending(
    symbol: str,
    near_miss: Mapping[str, Any],
    config: EntryChainConfig,
    pending: Mapping[str, Any] | None,
    timestamp: int,
) -> dict[str, Any] | None:
    if not config.scout_micro_q3_to_q1_enabled or pending is None:
        return None
    if str(pending.get("source_quadrant") or "") != "Q3":
        return None
    if int(timestamp) > int(pending.get("expires_at") or 0):
        return None
    normalized_symbol = symbol.strip().upper()
    if normalized_symbol != str(pending.get("symbol") or "").strip().upper():
        return None
    side = str(near_miss.get("intended_side") or "").upper()
    if side != str(pending.get("side") or "").upper():
        return None
    if decision_quadrant(near_miss, config) != "Q1":
        return None
    if _component_point(near_miss, "price_action_structure") < float(config.scout_micro_q3_to_q1_confirm_pa_score):
        return None
    confirmed = dict(near_miss)
    tags = confirmed.get("scout_tags", [])
    tag_list = [str(item) for item in tags] if isinstance(tags, list) else [str(tags)]
    confirmed["scout_tags"] = list(dict.fromkeys([*tag_list, "Q3_TO_Q1_CONFIRMED"]))
    confirmed["q3_pending_source"] = dict(pending)
    return confirmed


def confirm_q2_to_q1_pending(
    symbol: str,
    near_miss: Mapping[str, Any],
    config: EntryChainConfig,
    pending: Mapping[str, Any] | None,
    timestamp: int,
) -> dict[str, Any] | None:
    if not config.scout_micro_q2_pending_enabled or pending is None:
        return None
    if str(pending.get("source_quadrant") or "") != "Q2":
        return None
    if int(timestamp) > int(pending.get("expires_at") or 0):
        return None
    normalized_symbol = symbol.strip().upper()
    if normalized_symbol != str(pending.get("symbol") or "").strip().upper():
        return None
    side = str(near_miss.get("intended_side") or "").upper()
    if side != str(pending.get("side") or "").upper():
        return None
    if decision_quadrant(near_miss, config) != "Q1":
        return None
    if _component_point(near_miss, "cci_momentum_quality") < float(config.scout_micro_q2_pending_confirm_cci_score):
        return None
    confirmed = dict(near_miss)
    tags = confirmed.get("scout_tags", [])
    tag_list = [str(item) for item in tags] if isinstance(tags, list) else [str(tags)]
    confirmed["scout_tags"] = list(dict.fromkeys([*tag_list, "Q2_PENDING_MOMENTUM_CONFIRMED"]))
    confirmed["q2_pending_source"] = dict(pending)
    return confirmed


def load_quadrant_pending_state(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        return {}
    pending: dict[str, dict[str, Any]] = {}
    for symbol, payload in data.items():
        if isinstance(payload, Mapping):
            pending[str(symbol).strip().upper()] = dict(payload)
    return pending


def write_quadrant_pending_state(path: Path, pending: Mapping[str, Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {str(symbol).strip().upper(): dict(value) for symbol, value in pending.items()}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def experiment_entry_circuit_active(
    *,
    config: EntryChainConfig,
    timestamp: int,
    experiment_ledgers: Sequence[PaperTradingLedger],
    daily_ledgers: Sequence[PaperTradingLedger],
) -> bool:
    war_fund_limit = float(config.experiment_war_fund_loss_limit)
    daily_limit = float(config.experiment_daily_loss_limit)
    if war_fund_limit < 0 and _experiment_pnl(experiment_ledgers) <= war_fund_limit:
        return True
    if daily_limit < 0 and _experiment_pnl(daily_ledgers, since_ts=_day_start(timestamp), until_ts=timestamp) <= daily_limit:
        return True
    return False


def _experiment_pnl(
    ledgers: Sequence[PaperTradingLedger],
    *,
    since_ts: int | None = None,
    until_ts: int | None = None,
) -> float:
    total = 0.0
    for ledger in ledgers:
        for row in ledger.trade_events():
            if row.get("experiment_id") != FOUR_QUADRANT_EXPERIMENT_ID:
                continue
            ts = int(row.get("timestamp") or 0)
            if since_ts is not None and ts < since_ts:
                continue
            if until_ts is not None and ts > until_ts:
                continue
            # 2026-10-31 评审 P0:实验亏损熔断读 margin_pnl 时,该字段被 net*leverage
            # 放大 3-4 倍,导致 experiment_*_loss_limit(-150/-200) 实际在真实亏
            # 40-50 USDT 时就触发。改用全成本绝对额。
            total += float(row.get("net_pnl_full") or row.get("net_pnl") or 0.0)
    return total


def _main_channel_pnl(
    ledgers: Sequence[PaperTradingLedger],
    *,
    since_ts: int | None = None,
    until_ts: int | None = None,
) -> float:
    """主通道（`experiment_id` 为空）的累计已实现盈亏，口径与 `_experiment_pnl` 完全一致。

    **为什么不能用 `_experiment_pnl` 反推**：`_experiment_pnl` 是**同一批 ledger 上按行
    过滤 `experiment_id == FOUR_QUADRANT_EXPERIMENT_ID`**，`experiment_ledgers` 并不是
    "实验账本子集"，而是"包含主通道与实验通道的完整 ledger"。主通道行**就在同一个
    `paper` ledger 里**（`PAPER_OPEN`/`PAPER_CLOSE` 带 `experiment_id: None`，
    见 `paper_trading._open_position`）。所以这里既不需要换 ledger、也不能换成
    `daily_ledgers`——只要把过滤条件取反。

    `net_pnl_full` 已经按比例摊入了建仓成本（`paper_trading` PNL_SCHEMA_VERSION=2），
    且 `PAPER_OPEN` 行不带 `net_pnl_full`/`net_pnl`（贡献 0），因此直接对 close/reduce
    行求和 = 全部已实现盈亏（含全成本），与 `_experiment_pnl` 同构。
    """
    total = 0.0
    for ledger in ledgers:
        for row in ledger.trade_events():
            if row.get("experiment_id"):
                continue
            ts = int(row.get("timestamp") or 0)
            if since_ts is not None and ts < since_ts:
                continue
            if until_ts is not None and ts > until_ts:
                continue
            total += float(row.get("net_pnl_full") or row.get("net_pnl") or 0.0)
    return total


def main_channel_war_fund_circuit_state(
    *,
    config: EntryChainConfig,
    ledger: PaperTradingLedger,
    timestamp: int | None = None,
) -> dict[str, Any]:
    """F1：主通道战争基金熔断状态（**纯计算**，不改变任何决定）。

    返回的 `active` 由调用方决定怎么用；这里只负责把"用什么数、跟什么比"写清楚，
    避免熔断判据散落在主循环里。

    语义与 `experiment_entry_circuit_active` 的 war_fund 一支逐位对齐：
    `limit < 0` 才生效；`limit >= 0`（含 0）= 禁用。
    """
    limit = float(config.main_channel_war_fund_loss_limit)
    cumulative = _main_channel_pnl([ledger], until_ts=timestamp)
    if limit >= 0:
        return {
            "enabled": False,
            "active": False,
            "limit": limit,
            "cumulative_realized_pnl": cumulative,
        }
    return {
        "enabled": True,
        "active": cumulative <= limit,
        "limit": limit,
        "cumulative_realized_pnl": cumulative,
    }


def apply_main_channel_war_fund_circuit(
    *,
    decision: EntryChainDecision,
    decision_payload: Mapping[str, Any],
    circuit: Mapping[str, Any],
) -> tuple[EntryChainDecision, dict[str, Any]]:
    """F1：主通道累计已实现亏损触线时，阻断**主通道新开仓**。

    **2026-11-21 实测结论（决定默认关闭）**：主通道 17 笔渐进亏损，−150 直到第 16 笔
    （11-27 19:30 AVAXUSDT，累计 −156.39）才首次触及，触发后窗口内仅剩 1 笔
    （11-27 21:00 NEARUSDT，−2.70 USDT）。即 `-150` 的全部收益 = 少亏 2.70 USDT，
    代价是此后停止开仓——**跨日累计熔断对渐进式亏损无效，不要在没有新证据前开启**。

    边界（刻意收紧，避免误伤）：
    - 只在 `action in {PROBE, DIRECT}` 时生效——这两个动作才是"新开仓请求"；
      平仓/减仓/防御性退出由 `PaperTradingLedger.on_decision` 的 `_update_position`
      先于开仓执行，且不看 `action`，因此本函数**不可能**阻止退出。
    - 带 `experiment_id` 的决策直接放行：实验通道有它自己的 war_fund / daily 熔断，
      主通道阀门不应该把实验通道也一起关掉。
    """
    payload = dict(decision_payload)
    if not circuit.get("active"):
        return decision, payload
    if decision.action not in {"PROBE", "DIRECT"}:
        return decision, payload
    experiment_id = payload.get("experiment_id") or decision.metadata.get("experiment_id")
    if experiment_id:
        return decision, payload
    reasons = list(dict.fromkeys([*decision.reasons, "MAIN_CHANNEL_WAR_FUND_CIRCUIT"]))
    metadata = dict(decision.metadata)
    metadata["main_channel_war_fund_circuit"] = {
        "limit": circuit.get("limit"),
        "cumulative_realized_pnl": circuit.get("cumulative_realized_pnl"),
    }
    blocked = replace(
        decision,
        action="WATCH",
        reasons=tuple(reasons),
        risk_allowed=False,
        leverage=0,
        max_symbol_exposure_pct=0.0,
        notional_hint=0.0,
        metadata=metadata,
    )
    payload.update(
        {
            "action": "WATCH",
            "risk_allowed": False,
            "leverage": 0,
            "max_symbol_exposure_pct": 0.0,
            "notional_hint": 0.0,
            "reasons": reasons,
            "main_channel_war_fund_circuit": dict(metadata["main_channel_war_fund_circuit"]),
        }
    )
    return blocked, payload


def apply_net_beta_entry_gate(
    *,
    decision: EntryChainDecision,
    decision_payload: Mapping[str, Any],
    config: EntryChainConfig,
    ledger: PaperTradingLedger,
) -> tuple[EntryChainDecision, dict[str, Any]]:
    """F2：`net_beta_exposure_within_limit` 的接线点（默认关闭）。

    `config.net_beta_enforcement=False`（默认）时**逐位不变**：连
    `compute_net_beta_exposure` 都不调用，直接 return。

    打开后：用**开仓前**的现有持仓算 net_beta，超 `NET_BETA_EXPOSURE_CAP_PCT` 则降级为
    WATCH 并写 `NET_BETA_EXCEEDED`。分母沿用 `portfolio_exposure_snapshot` 的调用方式
    （`compute_net_beta_exposure(positions)`，equity 取默认 10000），目的是让"门禁判据"
    与 summary 里记录的那个 `net_beta_exposure_pct` **是同一个数**，避免出现
    "日志 0.45 但被 0.50 拦住"这种无法复盘的错位。

    已知局限（写在代码里而不是留给人猜）：本门禁看的是**开仓前**的组合 net_beta，
    因此**单笔就足以超限**的大仓位不会被它拦住；它拦的是"再加一笔会把组合推向单边"。
    """
    payload = dict(decision_payload)
    if not config.net_beta_enforcement:
        return decision, payload
    if decision.action not in {"PROBE", "DIRECT"}:
        return decision, payload
    experiment_id = payload.get("experiment_id") or decision.metadata.get("experiment_id")
    if experiment_id:
        return decision, payload
    net_beta = compute_net_beta_exposure(ledger.positions)
    payload["net_beta_entry_gate"] = {
        "value": net_beta,
        "cap": NET_BETA_EXPOSURE_CAP_PCT,
        "model": NET_BETA_EXPOSURE_MODEL_NAME,
    }
    if net_beta_exposure_within_limit(net_beta, NET_BETA_EXPOSURE_CAP_PCT):
        return decision, payload
    reasons = list(dict.fromkeys([*decision.reasons, "NET_BETA_EXCEEDED"]))
    metadata = dict(decision.metadata)
    metadata["net_beta_entry_gate"] = dict(payload["net_beta_entry_gate"])
    blocked = replace(
        decision,
        action="WATCH",
        reasons=tuple(reasons),
        risk_allowed=False,
        leverage=0,
        max_symbol_exposure_pct=0.0,
        notional_hint=0.0,
        metadata=metadata,
    )
    payload.update(
        {
            "action": "WATCH",
            "risk_allowed": False,
            "leverage": 0,
            "max_symbol_exposure_pct": 0.0,
            "notional_hint": 0.0,
            "reasons": reasons,
        }
    )
    return blocked, payload


def _day_start(timestamp: int) -> int:
    return int(timestamp) - (int(timestamp) % 86400)


def _experimental_risk_context(
    *,
    symbol: str,
    side: str,
    near_miss: Mapping[str, Any],
    ledger: PaperTradingLedger,
    timestamp: int,
) -> EntryChainContext:
    entry_context = near_miss.get("entry_context", {})
    entry_context = entry_context if isinstance(entry_context, Mapping) else {}
    normalized_symbol = symbol.strip().upper()
    portfolio = ledger.get_portfolio_state_snapshot(timestamp)
    summary = ledger.summary(timestamp)
    current_equity = _q1_float(summary.get("equity"), ledger.initial_equity)
    snapshot_exposure_pct = portfolio.symbol_exposure_pct.get(normalized_symbol)
    if snapshot_exposure_pct is not None and current_equity > 0.0 and ledger.initial_equity > 0.0:
        current_symbol_exposure_pct = _q1_float(snapshot_exposure_pct) * ledger.initial_equity / current_equity
    else:
        current_symbol_exposure_pct = _q1_float(
            snapshot_exposure_pct,
            _q1_float(entry_context.get("symbol_exposure_pct")),
        )
    return EntryChainContext(
        symbol=normalized_symbol,
        timestamp=timestamp,
        side=side,
        component_scores={},
        quote_volume_24h=_q1_float(entry_context.get("quote_volume_24h"), 1e9),
        atr_pct=_q1_float(entry_context.get("atr_pct"), 0.01),
        expected_order_size=_q1_float(entry_context.get("expected_order_size"), 1_000.0),
        account_equity=current_equity,
        available_margin=current_equity,
        stop_pct=entry_context.get("stop_pct"),
        symbol_exposure_pct=current_symbol_exposure_pct,
    )


def build_scout_micro_payloads(
    *,
    symbol: str,
    near_miss: Mapping[str, Any],
    price: float,
    config: EntryChainConfig,
    timestamp: int,
    scout_paper: PaperTradingLedger,
    mission: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    side = scout_micro_entry_side(near_miss, mission)
    configured_notional = float(config.scout_micro_reversal_pivot_notional if mission == "REVERSAL_PIVOT_SCOUT" else config.scout_micro_notional)
    if mission == "HIGH_SCORE_LONG_OFFSET_PROBE" and symbol.strip().upper() in HIGH_BETA_SYMBOLS:
        configured_notional *= 0.5
    cap_context = _experimental_risk_context(
        symbol=symbol,
        side=side,
        near_miss=near_miss,
        ledger=scout_paper,
        timestamp=timestamp,
    )
    symbol_cap_pct = symbol_exposure_cap(symbol.strip().upper(), config)
    cap_diagnostics = _notional_cap_diagnostics(
        "PROBE",
        _q1_float(near_miss.get("score")),
        cap_context,
        config,
        symbol_cap_pct,
        selected_leverage=int(config.scout_micro_leverage),
    )
    risk_budget = {**cap_diagnostics, "symbol_exposure_cap_pct": symbol_cap_pct}
    notional = round(min(configured_notional, float(cap_diagnostics["final_notional"])), 4)
    quantity = notional / float(price)
    entry_context = near_miss.get("entry_context", {})
    entry_context_payload = dict(entry_context) if isinstance(entry_context, Mapping) else {}
    entry_context_payload["side"] = side
    reasons = near_miss.get("reasons", [])
    reason_list = [str(item) for item in reasons] if isinstance(reasons, list) else [str(reasons)]
    mission_reason = f"SCOUT_MISSION_{mission}" if mission else "SCOUT_MISSION_UNCLASSIFIED"
    audit_reasons = ["SCOUT_MICRO", mission_reason, *reason_list]
    if mission == "HIGH_SCORE_LONG_OFFSET_PROBE":
        audit_reasons.append("LONG_OFFSET_Q1_PROBE")
    if mission == "REVERSAL_PIVOT_SCOUT":
        audit_reasons.append("REVERSAL_PIVOT_SIDE_FLIP")
    decision_payload = {
        "timestamp": timestamp,
        "symbol": symbol,
        "action": "PROBE",
        "side": side,
        "score": float(near_miss.get("score") or 0.0),
        "leverage": int(config.scout_micro_leverage),
        "notional_hint": notional,
        "max_symbol_exposure_pct": 0.0,
        "risk_allowed": True,
        "reasons": list(dict.fromkeys(audit_reasons)),
        "entry_context": entry_context_payload,
        "scout_micro": True,
        "scout_mission": mission,
        "scout_tags": _scout_payload_tags(mission),
        "experiment_id": FOUR_QUADRANT_EXPERIMENT_ID,
        "entry_channel": f"scout_{str(mission or 'unknown').lower()}",
        "source_quadrant": str(near_miss.get("quadrant") or decision_quadrant(near_miss, config)),
        "risk_budget": risk_budget,
        "scout_micro_notional_before_cap": configured_notional,
    }
    draft_payload = {
        "approved": True,
        "reason": "SCOUT_MICRO",
        "request": {
            "position_side": side,
            "quantity": quantity,
            "price": float(price),
        },
    }
    return decision_payload, draft_payload


def _scout_payload_tags(mission: str | None) -> list[str]:
    if mission == "HIGH_SCORE_LONG_OFFSET_PROBE":
        return ["LONG_OFFSET_Q1_PROBE"]
    if mission == "REVERSAL_PIVOT_SCOUT":
        return ["REVERSAL_PIVOT_SIDE_FLIP"]
    return []


def should_open_mirror_ab_sample(
    near_miss: Mapping[str, Any] | None,
    config: EntryChainConfig,
    ab_ledgers: Mapping[str, PaperTradingLedger],
) -> bool:
    if not config.mirror_ab_enabled or near_miss is None:
        return False
    if float(near_miss.get("score") or 0.0) < float(config.mirror_ab_min_score):
        return False
    side = str(near_miss.get("intended_side") or "").upper()
    if side not in {"LONG", "SHORT"}:
        return False
    if float(near_miss.get("entry_price") or 0.0) <= 0.0:
        return False
    reasons = _near_miss_reasons(near_miss)
    allowed = tuple(str(item).upper() for item in config.mirror_ab_allowed_reasons)
    reason_allowed = bool(allowed) and any(any(pattern in reason.upper() for pattern in allowed) for reason in reasons)
    q1_watch_allowed = (
        config.mirror_ab_include_q1_watch
        and str(near_miss.get("action") or "").upper() == "WATCH"
        and decision_quadrant(near_miss, config) == "Q1"
    )
    if not reason_allowed and not q1_watch_allowed:
        return False
    symbol = str(near_miss.get("symbol") or "").strip().upper()
    return bool(symbol) and all(symbol not in ledger.positions for ledger in ab_ledgers.values())


def build_mirror_ab_payloads(
    *,
    symbol: str,
    near_miss: Mapping[str, Any],
    price: float,
    config: EntryChainConfig,
    timestamp: int,
    mirror_paper: PaperTradingLedger,
) -> tuple[dict[str, Any], dict[str, Any]]:
    side = str(near_miss.get("intended_side") or "").upper()
    configured_notional = float(config.mirror_ab_notional)
    cap_context = _experimental_risk_context(
        symbol=symbol,
        side=side,
        near_miss=near_miss,
        ledger=mirror_paper,
        timestamp=timestamp,
    )
    symbol_cap_pct = symbol_exposure_cap(symbol.strip().upper(), config)
    cap_diagnostics = _notional_cap_diagnostics(
        "PROBE",
        _q1_float(near_miss.get("score")),
        cap_context,
        config,
        symbol_cap_pct,
        selected_leverage=1,
    )
    risk_budget = {**cap_diagnostics, "symbol_exposure_cap_pct": symbol_cap_pct}
    notional = round(min(configured_notional, float(cap_diagnostics["final_notional"])), 4)
    quantity = notional / float(price)
    entry_context = near_miss.get("entry_context", {})
    entry_context_payload = dict(entry_context) if isinstance(entry_context, Mapping) else {}
    entry_context_payload["side"] = side
    reasons = _near_miss_reasons(near_miss)
    source_reason = str(near_miss.get("primary_reason") or next((reason for reason in reasons if reason != "FIB_PA_ARCHITECTURE_WEIGHTS"), "UNKNOWN"))
    source_quadrant = str(near_miss.get("quadrant") or decision_quadrant(near_miss, config))
    decision_payload = {
        "timestamp": timestamp,
        "symbol": symbol,
        "action": "PROBE",
        "side": side,
        "score": float(near_miss.get("score") or 0.0),
        "leverage": 1,
        "notional_hint": notional,
        "max_symbol_exposure_pct": 0.0,
        "risk_allowed": True,
        "reasons": ["MIRROR_AB_SAMPLE", f"MIRROR_AB_SOURCE_{source_reason}", *reasons],
        "entry_context": entry_context_payload,
        "mirror_ab_sample": True,
        "scout_mission": "MIRROR_AB_SAMPLE",
        "experiment_id": FOUR_QUADRANT_EXPERIMENT_ID,
        "entry_channel": "mirror_ab_sample",
        "source_quadrant": source_quadrant,
        "risk_budget": risk_budget,
        "mirror_ab_notional_before_cap": configured_notional,
    }
    draft_payload = {
        "approved": True,
        "reason": "MIRROR_AB_SAMPLE",
        "request": {
            "position_side": side,
            "quantity": quantity,
            "price": float(price),
        },
    }
    return decision_payload, draft_payload


def update_mirror_ab_ledgers(
    *,
    ab_ledgers: Mapping[str, PaperTradingLedger],
    symbol: str,
    near_miss: Mapping[str, Any] | None,
    config: EntryChainConfig,
    kline: Mapping[str, Any],
    timestamp: int,
) -> list[str]:
    normalized_symbol = symbol.strip().upper()
    if not should_open_mirror_ab_sample(near_miss, config, ab_ledgers):
        return []
    near_miss_price = near_miss.get("entry_price") if near_miss is not None else None
    price = float(kline.get("close") or near_miss_price or 0.0)
    if price <= 0.0:
        return []
    events: list[str] = []
    for name, ledger in sorted(ab_ledgers.items()):
        decision_payload, draft_payload = build_mirror_ab_payloads(
            symbol=normalized_symbol,
            near_miss=near_miss or {},
            price=price,
            config=config,
            timestamp=timestamp,
            mirror_paper=ledger,
        )
        ledger_events = ledger.on_decision(
            symbol=normalized_symbol,
            decision_payload=decision_payload,
            draft_payload=draft_payload,
            kline=kline,
            timestamp=timestamp,
        )
        events.extend(f"{name}:{event}" for event in ledger_events)
    return events


def update_scout_micro_ledger(
    *,
    scout_paper: PaperTradingLedger,
    symbol: str,
    near_miss: Mapping[str, Any] | None,
    config: EntryChainConfig,
    data_health: str,
    kline: Mapping[str, Any],
    timestamp: int,
) -> list[str]:
    normalized_symbol = symbol.strip().upper()
    if normalized_symbol not in config.scout_micro_symbols and normalized_symbol not in scout_paper.positions:
        return []
    near_miss_price = near_miss.get("entry_price") if near_miss is not None else None
    price = float(kline.get("close") or near_miss_price or 0.0)
    if should_open_scout_micro(
        symbol=normalized_symbol,
        near_miss=near_miss,
        config=config,
        data_health=data_health,
        scout_paper=scout_paper,
        timestamp=timestamp,
    ):
        mission = scout_micro_mission(normalized_symbol, near_miss or {}, config)
        decision_payload, draft_payload = build_scout_micro_payloads(
            symbol=normalized_symbol,
            near_miss=near_miss or {},
            price=price,
            config=config,
            timestamp=timestamp,
            scout_paper=scout_paper,
            mission=mission,
        )
    else:
        decision_payload = {
            "timestamp": timestamp,
            "symbol": normalized_symbol,
            "action": "NO_TRADE",
            "side": "NONE",
            "reasons": ["SCOUT_MICRO_NO_OPEN"],
            "entry_context": {},
        }
        draft_payload = {"approved": False, "reason": "SCOUT_MICRO_NO_OPEN"}
    return scout_paper.on_decision(
        symbol=normalized_symbol,
        decision_payload=decision_payload,
        draft_payload=draft_payload,
        kline=kline,
        timestamp=timestamp,
    )


def apply_dry_run_decision_controls(
    decision: EntryChainDecision,
    *,
    config: EntryChainConfig,
    paper: PaperTradingLedger,
    timestamp: int,
) -> EntryChainDecision:
    symbol = str(decision.metadata.get("symbol") or "").strip().upper()
    if decision.action not in {"PROBE", "DIRECT"}:
        return decision
    reasons: list[str] = []
    if symbol in config.observation_only_symbols:
        reasons.append("SYMBOL_OBSERVATION_ONLY")
    if _post_initial_stop_cooldown_active(symbol, config, paper, timestamp):
        reasons.append("SYMBOL_POST_INITIAL_STOP_COOLDOWN")
    if _rolling_initial_stop_cooldown_active(symbol, config, paper, timestamp):
        reasons.append("SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN")
    if _portfolio_consecutive_stop_circuit_active(config, paper, timestamp):
        reasons.append("PORTFOLIO_CONSECUTIVE_INITIAL_STOP_CIRCUIT_BREAKER")
    if _portfolio_daily_loss_circuit_active(config, paper, timestamp):
        reasons.append("PORTFOLIO_DAILY_LOSS_CIRCUIT_BREAKER")
    if _weak_edge_direct_without_positive_history(decision, config, paper, timestamp):
        reasons.append("DIRECT_WEAK_EDGE_DEMOTED")
    if _weak_edge_probe_without_positive_history(decision, config, paper, timestamp):
        reasons.append("PROBE_WEAK_EDGE_DEMOTED")
    if not reasons:
        return decision
    return _cap_decision_to_watch(decision, reasons)


def apply_paper_state_to_context(
    context: EntryChainContext,
    paper: PaperTradingLedger,
    timestamp: int,
) -> EntryChainContext:
    snapshot = paper.get_portfolio_state_snapshot(timestamp)
    enriched = apply_paper_snapshot_to_context(context, snapshot, paper.initial_equity)
    return enriched.with_updates(
        available_margin=max(0.0, paper.initial_equity * 0.8 - _paper_margin_used(paper)),
    )


def apply_paper_snapshot_to_context(
    context: EntryChainContext,
    snapshot: PortfolioStateSnapshot,
    initial_equity: float,
) -> EntryChainContext:
    symbol = context.symbol.strip().upper()
    side = context.side.strip().upper()
    same_direction_exposure = (
        snapshot.same_direction_long_pct
        if side == "LONG"
        else snapshot.same_direction_short_pct
        if side == "SHORT"
        else 0.0
    )
    equity = max(0.0, initial_equity * (1.0 + snapshot.daily_profit_pct))
    exposure_scale = initial_equity / equity if initial_equity > 0.0 and equity > 0.0 else 1.0
    return context.with_updates(
        active_symbols=snapshot.open_position_count,
        active_symbol_names=frozenset(snapshot.active_symbols),
        portfolio_trades_today=snapshot.portfolio_trades_today,
        symbol_trades_today=snapshot.daily_trades_by_symbol.get(symbol, 0),
        daily_profit_pct=snapshot.daily_profit_pct,
        symbol_exposure_pct=snapshot.symbol_exposure_pct.get(symbol, 0.0) * exposure_scale,
        total_exposure_pct=snapshot.total_exposure_pct * exposure_scale,
        same_direction_exposure_pct=same_direction_exposure * exposure_scale,
        account_equity=equity if equity > 0 else context.account_equity,
    )


def _cap_decision_to_watch(decision: EntryChainDecision, reasons: Sequence[str]) -> EntryChainDecision:
    merged_reasons = tuple(dict.fromkeys([*decision.reasons, *reasons]))
    return replace(
        decision,
        action="WATCH",
        side="NONE",
        reasons=merged_reasons,
        risk_allowed=False,
        leverage=0,
        notional_hint=0.0,
    )


def same_bar_same_side_rejections(
    candidates: Sequence[SameBarEntryCandidate],
    *,
    limit: int,
) -> dict[str, SameBarClusterRejection]:
    """同刻同向互斥：同一根 K 线、同一方向最多放行 ``limit`` 笔新开仓，按 ``score`` 取最高。

    纯函数（不读网络/账本），生产与离线重放共用同一份实现，所以"回测里被拦的笔"
    与"实盘会拦的笔"不会出现两套判定。

    规则细节（都是刻意的）：
    - **分组键是 ``(bar_timestamp, side)``，不是"第几轮扫描"**。同一轮里不同标的的
      最新 15m 收盘可能不是同一根（个别标的取数失败会滞后），按 K 线时间戳分组才能
      保证"同刻"是价格意义上的同刻，而不是时间循环意义上的同一轮；
    - 返回的字典键是 ``(bar_timestamp, symbol)``，**不是 symbol**：同一个标的可以在
      不同 K 线上各开一笔（例如 LINK 在 11-30 LONG、12-04 SHORT 各被拒一次），
      用 symbol 做键会让"这一根被拒"误伤"另一根"的那笔——离线重放踩过这个坑；
    - 多空各自独立计数：同一根 K 线上 1 个 LONG + 1 个 SHORT 不冲突（方向对冲，
      不是重复押注）；
    - 只有 ``action in {DIRECT, PROBE}`` 且 ``openable`` 的候选参与计数——已有持仓
      的标的这次决策不会开新仓（`PaperTradingLedger.on_decision` 里
      `symbol in self.positions` 会走更新分支），让它占名额会把真正的开仓挤掉；
    - 排序键 ``(-score, 输入顺序)``：分数相同时**保留输入顺序在前者**（标的池按市值
      排名构造，等于"市值大的优先"）。这是稳定排序，同一份输入永远得到同一结果，
      不引入随机性；
    - 只提供"该拒谁"，不负责改 action——调用方必须自己走 `_cap_decision_to_watch`，
      避免这个函数悄悄改到不该改的字段。
    """
    if limit is None or int(limit) <= 0:
        return {}
    allowed = int(limit)
    groups: dict[tuple[int, str], list[SameBarEntryCandidate]] = {}
    for index, candidate in enumerate(candidates):
        if not candidate.openable:
            continue
        side = str(candidate.side).upper()
        if side not in {"LONG", "SHORT"}:
            continue
        if str(candidate.action).upper() not in {"DIRECT", "PROBE"}:
            continue
        groups.setdefault((int(candidate.bar_timestamp), side), []).append(candidate)
    rejections: dict[tuple[int, str], SameBarClusterRejection] = {}
    for (bar_timestamp, side), group in groups.items():
        if len(group) <= allowed:
            continue
        ranked = sorted(group, key=lambda item: -float(item.score))
        kept = ranked[:allowed]
        kept_symbols = [item.symbol for item in kept]
        for candidate in ranked[allowed:]:
            rejections[(bar_timestamp, candidate.symbol)] = SameBarClusterRejection(
                symbol=candidate.symbol,
                side=side,
                bar_timestamp=bar_timestamp,
                score=float(candidate.score),
                kept_symbols=tuple(kept_symbols),
                kept_score=float(kept[0].score),
                cluster_size=len(group),
                limit=allowed,
            )
    return rejections


def reject_same_bar_cluster_entry(
    decision: EntryChainDecision,
    decision_payload: Mapping[str, Any],
    rejection: SameBarClusterRejection,
) -> tuple[EntryChainDecision, dict[str, Any]]:
    """把被同刻互斥降级的决策改成 WATCH，并把"被谁挤掉"写进逐笔记录。

    ``reason`` 用固定码 ``CONCURRENT_CLUSTER_REJECTED``（可 grep）；
    ``same_bar_cluster`` 块带 ``kept_symbol``/``kept_score``，回答"这笔为什么被拦下、
    本该是谁的仓位"。同时写 ``gate_adjusted_from/to``，与其它闸门的留痕口径一致。
    """
    from_action = str(decision.action)
    capped = _cap_decision_to_watch(
        decision,
        [
            "CONCURRENT_CLUSTER_REJECTED",
            f"CONCURRENT_CLUSTER_KEPT={','.join(rejection.kept_symbols)}",
        ],
    )
    payload = dict(decision_payload)
    payload["action"] = "WATCH"
    payload["side"] = "NONE"
    payload["reasons"] = list(capped.reasons)
    payload["risk_allowed"] = False
    payload["leverage"] = 0
    payload["notional_hint"] = 0.0
    if from_action != "WATCH":
        payload["gate_adjusted_from"] = from_action
        payload["gate_adjusted_to"] = "WATCH"
    payload["same_bar_cluster"] = {
        "rejected": True,
        "bar_timestamp": int(rejection.bar_timestamp),
        "side": rejection.side,
        "score": float(rejection.score),
        "kept_symbols": list(rejection.kept_symbols),
        "kept_symbol": rejection.kept_symbols[0] if rejection.kept_symbols else None,
        "kept_score": float(rejection.kept_score),
        "cluster_size": int(rejection.cluster_size),
        "limit": int(rejection.limit),
    }
    return capped, payload


def _post_initial_stop_cooldown_active(
    symbol: str,
    config: EntryChainConfig,
    paper: PaperTradingLedger,
    timestamp: int,
) -> bool:
    if not config.post_initial_stop_cooldown_enabled:
        return False
    cooldown_seconds = max(1, int(config.post_initial_stop_cooldown_hours)) * 3600
    stops = [
        row
        for row in paper.recent_closed_trades(
            symbol,
            since_ts=timestamp - cooldown_seconds,
            until_ts=timestamp,
        )
        if is_true_initial_stop_close(row)
    ]
    if not stops:
        return False
    latest_stop_ts = max(int(row.get("timestamp") or 0) for row in stops)
    return timestamp < latest_stop_ts + cooldown_seconds


def _rolling_initial_stop_cooldown_active(
    symbol: str,
    config: EntryChainConfig,
    paper: PaperTradingLedger,
    timestamp: int,
) -> bool:
    if not config.rolling_symbol_cooldown_enabled:
        return False
    window_seconds = max(1, int(config.rolling_symbol_cooldown_window_hours)) * 3600
    cooldown_seconds = max(1, int(config.rolling_symbol_cooldown_hours)) * 3600
    stops = [
        row
        for row in paper.recent_closed_trades(
            symbol,
            since_ts=timestamp - window_seconds,
            until_ts=timestamp,
        )
        if is_true_initial_stop_close(row)
    ]
    if len(stops) < max(1, int(config.rolling_symbol_cooldown_stop_threshold)):
        return False
    latest_stop_ts = max(int(row.get("timestamp") or 0) for row in stops)
    return timestamp < latest_stop_ts + cooldown_seconds


def _portfolio_consecutive_stop_circuit_active(
    config: EntryChainConfig,
    paper: PaperTradingLedger,
    timestamp: int,
) -> bool:
    if not config.portfolio_stop_circuit_enabled:
        return False
    required = max(1, int(config.portfolio_stop_circuit_count))
    cooldown_seconds = max(1, int(config.portfolio_stop_circuit_hours)) * 3600
    closed = paper.recent_closed_trades_all(until_ts=timestamp)
    if len(closed) < required:
        return False
    recent = sorted(closed, key=lambda row: int(row.get("timestamp") or 0))[-required:]
    if any(not is_true_initial_stop_close(row) for row in recent):
        return False
    latest_stop_ts = int(recent[-1].get("timestamp") or 0)
    return timestamp < latest_stop_ts + cooldown_seconds


def _portfolio_daily_loss_circuit_active(
    config: EntryChainConfig,
    paper: PaperTradingLedger,
    timestamp: int,
) -> bool:
    if not config.portfolio_daily_loss_circuit_enabled:
        return False
    day_start = int(timestamp) - (int(timestamp) % 86400)
    realized = 0.0
    for row in paper.recent_closed_trades_all(since_ts=day_start, until_ts=timestamp):
        realized += float(row.get("position_realized_pnl") or row.get("net_pnl") or 0.0)
    return realized <= float(config.portfolio_daily_loss_limit)


def _weak_edge_direct_without_positive_history(
    decision: EntryChainDecision,
    config: EntryChainConfig,
    paper: PaperTradingLedger,
    timestamp: int,
) -> bool:
    if decision.action != "DIRECT":
        return False
    if decision.score < config.weak_edge_direct_min_score or decision.score > config.weak_edge_direct_max_score:
        return False
    symbol = str(decision.metadata.get("symbol") or "").strip().upper()
    return not paper.has_positive_closed_trade(symbol, until_ts=timestamp)


def _weak_edge_probe_without_positive_history(
    decision: EntryChainDecision,
    config: EntryChainConfig,
    paper: PaperTradingLedger,
    timestamp: int,
) -> bool:
    if decision.action != "PROBE":
        return False
    if decision.score < config.weak_edge_probe_min_score or decision.score > config.weak_edge_probe_max_score:
        return False
    symbol = str(decision.metadata.get("symbol") or "").strip().upper()
    return not paper.has_positive_closed_trade(symbol, until_ts=timestamp)


def resolve_output_dir(args: argparse.Namespace, *, timestamp: int | None = None) -> Path:
    if args.output_dir:
        return Path(args.output_dir)
    if args.log_date:
        day = datetime.strptime(args.log_date, "%Y-%m-%d").date()
    elif timestamp is not None:
        day = datetime.fromtimestamp(timestamp, tz=UTC).date()
    else:
        day = datetime.now(UTC).date()
    month = day.strftime("%Y-%m")
    return Path(args.log_root) / month / day.isoformat()


# P0 A4（2026-11-14 评审 §13）：风险反算诊断键。
# 这四个键由 entry_chain._notional_cap_diagnostics 算出，**不参与** min()/binding_cap。
# 它们**会**随 `{**budget}` 被展开进本函数内部的临时 `trace` dict（供
# `assert_sizing_trace` 用），但 `summarize_sizing_trace` 只取固定的 6 个键，
# 所以永远不会出现在 payload 的 `sizing_trace` 里——那 7 键是对外契约
# （见 src/signals/sizing_contract.py），诊断量必须与决定量分开呈现。
RISK_DIAGNOSTIC_KEYS = (
    "expected_stop_loss",
    "risk_budget_pct_configured",
    "risk_budget_pct_effective",
    "risk_first_shadow_notional",
)


def _attach_sizing_trace(
    decision: EntryChainDecision,
    decision_payload: Mapping[str, Any],
) -> dict[str, Any]:
    """把仓位三 cap 与 binding 写进 payload。

    **不重算**：`entry_chain._build_decision` 已经在 metadata["risk_budget"] 里算过一次
    （`entry_chain.py:790-792` 调用、`:823` 落盘），q1 通道路径同构。这里只读。

    断言只告警不拦单：P0 是"加观测"，不是"加风控"。
    `leverage_reason` 取 `decision.reasons`——这是唯一现成的理由载体；为空写
    `NOT_RECORDED`，不编造理由字符串。
    """
    merged = dict(decision_payload)
    budget = dict((getattr(decision, "metadata", None) or {}).get("risk_budget") or {})
    if not budget:
        return merged
    # A4：诊断键与契约键分流。豁免路径（binding_cap="none"）里这四键可能缺省，
    # 缺省时不写 sizing_diagnostics，保持与现有豁免逻辑一致。
    diagnostics = {key: budget[key] for key in RISK_DIAGNOSTIC_KEYS if key in budget}
    if diagnostics:
        merged["sizing_diagnostics"] = diagnostics
    reasons = tuple(getattr(decision, "reasons", ()) or ())
    trace = {
        **budget,
        "leverage": int(budget.get("selected_leverage") or 0),
        "leverage_reason": "|".join(reasons) if reasons else "NOT_RECORDED",
    }
    try:
        assert_sizing_trace(trace)
    except AssertionError as exc:
        print(f"SIZING_TRACE_ASSERT: {exc}")
        merged["sizing_trace_assert"] = str(exc)
    merged["sizing_trace"] = summarize_sizing_trace(trace)
    return merged


def _record_gate_adjustment(
    before_decision: EntryChainDecision,
    before_payload: Mapping[str, Any],
    after_decision: EntryChainDecision,
    after_payload: Mapping[str, Any],
) -> tuple[EntryChainDecision, dict[str, Any]]:
    """如果某道闸门改写了 action，把"从什么改到什么"记进 payload。

    P0 只加键、不改判据：本函数**不参与任何决定**，返回的决策与传入的完全一致。
    当前四套配置都没有 `entry_gates` 键，`apply_entry_gates` 会直接返回，
    所以这条路径现在不会触发——它是为将来启用闸门预留的，验收记 N/A。
    """
    merged = dict(after_payload)
    before_action = str(getattr(before_decision, "action", ""))
    after_action = str(getattr(after_decision, "action", ""))
    if before_action != after_action:
        merged["gate_adjusted_from"] = before_action
        merged["gate_adjusted_to"] = after_action
    return after_decision, merged


def universe_version_label(symbol_meta: Mapping[str, Any]) -> str | None:
    """标的池构造版本标签：门槛生效时把**采样时刻**写进 run_manifest。

    为什么借用 ``universe_version`` 而不是给 manifest 加字段：manifest 的 schema 是
    别处维护的（`src/observability/run_manifest.py`），本轮不改它。这个字段本来就
    用于"这份标的池是哪一版"，带上成交额门槛与采样时刻正好回答同一个问题。

    门槛没生效（``status != ok``）时返回 ``None``，与改造前一致——不制造假的版本标签。
    """
    report = symbol_meta.get("liquidity_filter")
    if not isinstance(report, Mapping):
        return None
    if str(report.get("status") or "") != "ok":
        return None
    threshold = float(report.get("min_quote_volume_24h") or 0.0)
    sampled_at = str(report.get("sampled_at_utc") or "")
    return f"market_cap_rank+min_quote_volume_24h={threshold:.0f}@sampled_at={sampled_at}"


def write_run_manifest(
    args: argparse.Namespace,
    config: EntryChainConfig,
    symbols: Sequence[str],
    symbol_meta: Mapping[str, Any],
    startup_ts: int,
    output_dir: Path,
) -> Path | None:
    """落盘本次运行的 `run_manifest-<run_id>.json`。

    **纯观测**：P0 不改任何判定，本函数的返回值也不参与后续控制流。
    写盘失败按 fail-open 处理——一次磁盘/权限问题不该杀掉 dry-run 主循环，
    但必须在日志里留痕，使该轮结论可以被判为 INCONCLUSIVE，而不是"假装有 manifest"。
    """
    try:
        manifest = build_run_manifest(
            root=ROOT,
            config_path=args.config,
            resolved_config=asdict(config),
            cli_args=dict(vars(args)),
            target_tier=str(args.target_tier),
            post_close_delay_seconds=float(args.post_close_delay_seconds),
            kline_align=bool(args.align_to_kline_close),
            base_timeframe_seconds=int(args.kline_interval_seconds),
            universe_source=str(symbol_meta.get("source") or "unknown"),
            universe_version=universe_version_label(symbol_meta),
            resolved_symbols=tuple(symbols),
            pnl_schema_version=PNL_SCHEMA_VERSION,
            pnl_accounting_mode=PNL_ACCOUNTING_MODE,
            fee_bps=FEE_BPS,
            slippage_bps=SLIPPAGE_BPS,
            exit_mode=str(config.paper_exit_mode),
            paper_or_backtest_mode="paper",
            started_at_utc=datetime.fromtimestamp(startup_ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        manifest_path = manifest.write(output_dir / f"run_manifest-{manifest.run_id}.json")
        # R-00/R-04/R-18/R-22：把口径与防护版本写进 manifest（纯观测附加键，不改 resolved_config 213 键哈希）。
        attach_manifest_extra_fields(
            manifest_path,
            {
                "main_ledger_exit_mode_guard": MAIN_LEDGER_EXIT_MODE_GUARD,
                "lifecycle_caliber_version": EXIT_REASON_SCHEMA_VERSION,
                "data_gate_version": DATA_GATE_VERSION,
                "reason_schema_version": REASON_SCHEMA_VERSION,
            },
        )
        # F3 留痕：滞回带生效时把 retained_by_band / dropped 一并写进 manifest。
        hysteresis = symbol_meta.get("universe_hysteresis")
        if isinstance(hysteresis, Mapping) and hysteresis.get("band_active"):
            attach_universe_hysteresis(manifest_path, hysteresis)
        return manifest_path
    except OSError as exc:
        message = f"RUN_MANIFEST_WRITE_FAILED: {exc}"
        print(message)
        try:
            write_runtime_log(output_dir, [message], timestamp=startup_ts)
        except OSError:
            pass
        return None


def attach_manifest_extra_fields(path: str | Path, extra: Mapping[str, Any]) -> bool:
    """向已落盘的 manifest 追加顶层观测字段（不改 resolved_config 与 config_sha256）。"""
    target = Path(path)
    data = json.loads(target.read_text(encoding="utf-8"))
    data.update(extra)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return True


def attach_universe_hysteresis(path: str | Path, payload: Mapping[str, Any]) -> bool:
    """把 ``universe_hysteresis`` 追加进已落盘的 manifest（F3 留痕要求）。

    为什么用"写完再补一个键"而不是给 ``RunManifest`` 加字段：manifest 的 schema 由
    ``src/observability/run_manifest.py`` 维护，本轮不改它（改 dataclass 会让
    ``to_dict`` 的结构变化、影响所有读 manifest 的地方）。manifest 是 JSON 对象，
    追加一个键对旧读取方无害，且 ``schema_version`` 仍是 1。

    只在滞回带真正生效时调用；首次部署/门槛关闭时不追加，manifest 形状不变。
    失败按 fail-open：磁盘问题不该杀掉刚起来的 dry-run，但必须在 stdout 留痕。
    """
    target = Path(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
        data["universe_hysteresis"] = dict(payload)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return True
    except (OSError, ValueError) as exc:
        print(f"RUN_MANIFEST_HYSTERESIS_ATTACH_FAILED: {exc}")
        return False


def resolve_paper_state_dir(args: argparse.Namespace) -> Path:
    if args.paper_state_dir:
        return Path(args.paper_state_dir)
    if args.output_dir:
        return Path(args.output_dir)
    return Path(args.log_root).parent / "state" / "paper"


def load_previous_universe(
    search_root: str | Path | None,
    *,
    before_ts: int,
    universe_source: str = "market_cap_rank",
) -> tuple[list[str] | None, dict[str, Any]]:
    """读"上一轮池成员"：从 ``search_root`` 下最近一份 ``run_manifest-*.json``。

    为什么读 manifest 而不是读某个状态文件：manifest 是仓库里**唯一**一份"这一轮
    实际用了哪些标的 + 用的是哪个池版本"的落盘事实（`resolved_symbols` /
    `universe_version`）。另造一个状态文件会引入第二个真相源。

    匹配规则（三条都必须满足，避免读错那一份）：
    1. ``universe_source == "market_cap_rank"``——显式名单/synthetic 的池子不是
       "按成交额选出来的"，拿它做滞回等于拿苹果比橘子；
    2. ``resolved_symbols`` 非空；
    3. manifest 的 ``started_at_utc`` **早于** 本轮启动时刻——防止在同一秒重启时
       读到自己（本轮的 manifest 在符号解析之后才写，但重启场景仍要挡住）。

    返回 ``(symbols | None, meta)``。读不到时返回 ``(None, {"path": None, "status": ...})``，
    调用方据此按"首次部署"处理（全部按 50M，行为等同现状）——**不抛错**：一次
    缺 manifest 不该让 dry-run 起不来，但它必须在启动日志与 manifest 里留痕。
    """
    meta: dict[str, Any] = {"path": None, "status": "not_found", "started_at_utc": None, "universe_source": None}
    if not search_root:
        meta["status"] = "disabled_no_log_root"
        return None, meta
    root = Path(search_root)
    if not root.exists():
        meta["status"] = "log_root_missing"
        return None, meta
    candidates: list[tuple[int, Path, Mapping[str, Any]]] = []
    for path in root.rglob("run_manifest-*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, Mapping):
            continue
        if str(payload.get("universe_source") or "") != universe_source:
            continue
        if not tuple(payload.get("resolved_symbols") or ()):
            continue
        started = _manifest_started_ts(payload)
        if started <= 0 or started >= before_ts:
            continue
        candidates.append((started, path, payload))
    if not candidates:
        return None, meta
    # 2026-12-12：取**最近 N 份** manifest 的并集，而不是只取最近一份。
    #
    # 原因（实测）：滞回带只保护"当前池成员"。12-10 那次重启把 BCH（24h 成交额
    # 44.74M，中位 72M，是 12-05 窗口净额第一 +27.19）剔出了池，于是 12-10 的
    # manifest 里没有 BCH；下一次重启若只读这一份，BCH 就永远按"新候选 50M"判，
    # 滞回带救不回它——等于白做。
    #
    # 改成读最近 3 份的并集后，BCH 会因为在 12-05 那份里而被视为"曾在池内"，
    # 落到 [35M, 50M) 就保留。仍受 35M 下限约束，不会无限留住缩量标的。
    recent_n = 3
    recent = sorted(candidates, key=lambda item: item[0], reverse=True)[:recent_n]
    merged: set[str] = set()
    for _, _, payload in recent:
        merged |= {str(s).strip().upper() for s in (payload.get("resolved_symbols") or ())}
    started, path, payload = recent[0]
    meta.update(
        {
            "path": str(path),
            "status": "ok",
            "started_at_utc": str(payload.get("started_at_utc") or ""),
            "universe_source": str(payload.get("universe_source") or ""),
            "run_id": str(payload.get("run_id") or ""),
            "universe_version": payload.get("universe_version"),
            "merged_manifest_count": len(recent),
            "merged_symbol_count": len(merged),
        }
    )
    return sorted(merged), meta


def _manifest_started_ts(payload: Mapping[str, Any]) -> int:
    """从 manifest 解启动时刻（run_id 前缀 ``YYYYMMDDTHHMMSSZ``，退化到 ``started_at_utc``）。"""
    run_id = str(payload.get("run_id") or "")
    head = run_id.split("-")[0]
    for text, fmt in ((head, "%Y%m%dT%H%M%SZ"), (str(payload.get("started_at_utc") or ""), "%Y-%m-%dT%H:%M:%SZ")):
        if not text:
            continue
        try:
            return int(datetime.strptime(text, fmt).replace(tzinfo=UTC).timestamp())
        except ValueError:
            continue
    return 0


def resolve_runtime_symbols(args: argparse.Namespace, config) -> tuple[list[str], dict[str, Any]]:
    if args.symbols:
        symbols = resolve_symbols(args.symbols, ())
        return symbols, {"source": "cli", "rank_start": None, "rank_end": None, "fallback_used": False, "error": None}
    if args.market_data_source == "synthetic":
        symbols = resolve_symbols(None, config.dry_run_symbols)
        return symbols, {"source": "configured_synthetic", "rank_start": None, "rank_end": None, "fallback_used": False, "error": None}
    if config.dry_run_symbol_source == "market_cap_rank":
        liquidity_rejections: list[dict[str, Any]] = []
        hysteresis: dict[str, Any] = {}
        try:
            target_size = int(getattr(config, "dry_run_universe_size", 0) or 0)
            threshold = float(getattr(config, "min_quote_volume_24h", 0.0) or 0.0)
            retain = float(getattr(config, "min_quote_volume_retain_24h", 0.0) or 0.0)
            previous_symbols, previous_meta = (
                None,
                {"status": "disabled_threshold_off" if threshold <= 0.0 else "band_inactive", "path": None},
            )
            if threshold > 0.0 and 0.0 < retain < threshold:
                # 只有门槛生效时才需要"上一轮池"；门槛关闭时读 manifest 是白读。
                previous_symbols, previous_meta = load_previous_universe(
                    getattr(args, "log_root", None), before_ts=int(time.time())
                )
            volumes, liquidity_report = sample_quote_volumes_24h(
                config, liquidity_rejections=liquidity_rejections
            )
            symbols, assets = resolve_market_cap_rank_symbols(
                config.dry_run_rank_start,
                config.dry_run_rank_end,
                target_size,
                min_quote_volume_24h=threshold,
                quote_volumes_24h=volumes,
                liquidity_rejections=liquidity_rejections,
                min_quote_volume_retain_24h=retain,
                previous_symbols=previous_symbols,
                hysteresis=hysteresis,
            )
            hysteresis.update(
                {
                    "min_quote_volume_24h": threshold,
                    "min_quote_volume_retain_24h": retain,
                    "band_active": bool(threshold > 0.0 and 0.0 < retain < threshold),
                    "previous_manifest": previous_meta,
                    "previous_pool_size": len(previous_symbols or ()),
                    "applied": bool(hysteresis.get("retained_by_band") or hysteresis.get("dropped")),
                }
            )
            if symbols:
                return symbols, {
                    "source": "market_cap_rank",
                    "rank_start": config.dry_run_rank_start,
                    "rank_end": config.dry_run_rank_end,
                    "target_size": target_size,
                    "fallback_used": False,
                    "error": None,
                    "assets": assets,
                    "liquidity_filter": liquidity_report,
                    "universe_hysteresis": hysteresis,
                }
        except Exception as exc:
            fallback_symbols = resolve_symbols(None, config.dry_run_symbols)
            return fallback_symbols, {
                "source": "configured_fallback",
                "rank_start": config.dry_run_rank_start,
                "rank_end": config.dry_run_rank_end,
                "target_size": int(getattr(config, "dry_run_universe_size", 0) or 0),
                "fallback_used": True,
                "error": exc.__class__.__name__,
                # 走 fallback 时门槛状态必须跟着走：这里回显的是**配置值**，
                # `status=not_applicable` 明说"这一轮没跑过滤"，不假装过滤过。
                "liquidity_filter": {
                    "min_quote_volume_24h": float(getattr(config, "min_quote_volume_24h", 0.0) or 0.0),
                    "status": "not_applicable",
                    "filtered": liquidity_rejections,
                },
                "universe_hysteresis": dict(hysteresis, status="fallback_not_applied"),
            }
    symbols = resolve_symbols(None, config.dry_run_symbols)
    return symbols, {"source": "configured", "rank_start": None, "rank_end": None, "fallback_used": False, "error": None}


def resolve_symbols(value: str | None, config_symbols: Sequence[str]) -> list[str]:
    source = value if value is not None else ",".join(config_symbols)
    symbols = [item.strip().upper() for item in source.split(",") if item.strip()]
    return symbols or ["BNBUSDT"]


def is_liquid_enough(
    symbol: str,
    quote_volumes_24h: Mapping[str, float] | None,
    min_quote_volume_24h: float,
) -> bool:
    """标的是否过得了 24h 成交额门槛。

    纯函数，`select_universe_assets` 与离线重放共用同一份判据，避免"回测里的门槛"
    与"实盘的门槛"两套逻辑。

    **口径**：成交额表里**没有**这个标的时返回 True（放行）。这是 fail-open：
    门槛靠一次网络采样，缺数据时宁可少拦，也不因为一行缺席把标的静默摘掉；
    缺席本身会在启动日志的 `quote_volume_symbols` 计数里对比出来。
    """
    threshold = float(min_quote_volume_24h or 0.0)
    if threshold <= 0.0 or not quote_volumes_24h:
        return True
    value = quote_volumes_24h.get(symbol)
    if value is None:
        return True
    return float(value) >= threshold


def select_universe_assets(
    markets: Sequence[Mapping[str, Any]],
    tradable: Mapping[str, str],
    rank_start: int,
    rank_end: int,
    target_size: int = 0,
    min_quote_volume_24h: float = 0.0,
    quote_volumes_24h: Mapping[str, float] | None = None,
    liquidity_rejections: list[dict[str, Any]] | None = None,
    min_quote_volume_retain_24h: float = 0.0,
    previous_symbols: Sequence[str] | None = None,
    hysteresis: dict[str, Any] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """从 CoinGecko markets + Binance 可交易表里挑标的（纯函数，不联网，便于测试）。

    过滤顺序：rank 区间 → 稳定币 → 该 base 在 Binance 有 USDT 永续 → 24h 成交额门槛。

    ``target_size > 0`` 时凑满即停。``min_quote_volume_24h > 0`` 且给了
    ``quote_volumes_24h`` 时，成交额低于门槛的标的被剔除，明细追加到
    ``liquidity_rejections``（形如 ``{"symbol", "quote_volume_24h", "market_cap_rank"}``）。

    **滞回缓冲（F3）**：``previous_symbols`` 是上一轮池成员（来自最近一份 run_manifest
    的 ``resolved_symbols``）。``0 < min_quote_volume_retain_24h < min_quote_volume_24h``
    时，池内成员的门槛降到 retain，新候选仍按 min：
    ``retain <= volume < min`` 的池内成员被**保留**（记入
    ``hysteresis["retained_by_band"]``），``volume < retain`` 的池内成员被**剔除**
    （记入 ``hysteresis["dropped"]``）。不给 ``previous_symbols``（首次部署）时
    全部按 min，行为与改造前逐位一致。

    **不补位**（刻意）：门槛拦掉的标的不再从更低的 rank 里找替代品填满 ``target_size``。
    理由：本窗口的 44 笔统计只覆盖现有这 25 个标的，补位会把"从未回测过、也没有
    任何样本"的标的塞进实盘。宁可池子变小（实测 25 → 18），也不引入未验证标的。
    要补位就先把 rank 区间放深、并做一轮回测——那是另一件事。
    副作用：``target_size`` 的计数在门槛之前（``candidates``），所以默认门槛为 0 时
    本函数与改造前**逐位一致**。
    """
    threshold = float(min_quote_volume_24h or 0.0)
    retain = float(min_quote_volume_retain_24h or 0.0)
    # 宽限带只在 retain 落在 (0, threshold) 内才成立；否则池内成员与新候选同门槛。
    band_active = 0.0 < retain < threshold
    previous = {str(symbol).strip().upper() for symbol in (previous_symbols or ()) if str(symbol).strip()}
    retained_by_band: list[str] = []
    dropped: list[str] = []
    volumes = quote_volumes_24h or {}
    filtering = threshold > 0.0 and bool(volumes)
    symbols: list[str] = []
    assets: list[dict[str, Any]] = []
    candidates = 0  # 已通过 rank/稳定币/永续 的候选数（门槛之前计数，见 docstring）
    for asset in markets:
        rank = int(asset.get("market_cap_rank") or 0)
        if rank < rank_start or rank > rank_end:
            continue
        coin_id = str(asset.get("id", ""))
        base = COINGECKO_BASE_OVERRIDES.get(coin_id, str(asset.get("symbol", "")).upper())
        if coin_id in STABLE_IDS or base in STABLE_SYMBOLS:
            continue
        symbol = tradable.get(base)
        if symbol is None:
            continue
        candidates += 1
        is_member = band_active and symbol in previous
        symbol_threshold = retain if is_member else threshold
        if not is_liquid_enough(symbol, volumes if filtering else None, symbol_threshold):
            volume = float(volumes[symbol])
            if is_member:
                # 池内成员掉出宽限带：这是"上一轮在池里、这一轮被摘掉"，必须留痕。
                dropped.append(symbol)
            if liquidity_rejections is not None:
                liquidity_rejections.append(
                    {
                        "symbol": symbol,
                        "quote_volume_24h": volume,
                        "market_cap_rank": rank,
                        "base_asset": base,
                        "min_quote_volume_24h": symbol_threshold,
                        "previous_member": is_member,
                    }
                )
        else:
            symbols.append(symbol)
            # 只在成交额表里真有这个标的时候才判"宽限带保留"：表里缺席是 fail-open
            # 放行（见 is_liquid_enough），没有证据就不能记成"被宽限带救下"。
            if is_member and symbol in volumes and float(volumes[symbol]) < threshold:
                retained_by_band.append(symbol)
            record = {"market_cap_rank": rank, "id": coin_id, "base_asset": base, "symbol": symbol}
            if filtering and symbol in volumes:
                # 只有真正开了门槛才写这个键：默认路径的 assets 结构必须逐位不变。
                record["quote_volume_24h"] = float(volumes[symbol])
            assets.append(record)
        if target_size > 0 and candidates >= target_size:
            break
    if hysteresis is not None:
        hysteresis["retained_by_band"] = retained_by_band
        hysteresis["dropped"] = dropped
    return symbols, assets


def fetch_quote_volumes_24h() -> dict[str, float]:
    """拉一次 Binance USDT 永续 24h 成交额表：``{symbol: quoteVolume}``。

    只保留 ``quoteVolume`` 可解析为有限正数的行；单行脏数据跳过，不整表失败。
    网络/格式错误向上抛，由 ``resolve_runtime_symbols`` 决定 fail-open + 留痕。
    """
    payload = fetch_json(BINANCE_TICKER_24HR_URL, {})
    rows = payload if isinstance(payload, list) else []
    volumes: dict[str, float] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        symbol = str(row.get("symbol") or "").strip().upper()
        raw = row.get("quoteVolume")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if symbol and isfinite(value):
            volumes[symbol] = value
    return volumes


def resolve_market_cap_rank_symbols(
    rank_start: int,
    rank_end: int,
    target_size: int = 0,
    min_quote_volume_24h: float = 0.0,
    quote_volumes_24h: Mapping[str, float] | None = None,
    liquidity_rejections: list[dict[str, Any]] | None = None,
    min_quote_volume_retain_24h: float = 0.0,
    previous_symbols: Sequence[str] | None = None,
    hysteresis: dict[str, Any] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """按市值排名取可交易的 USDT 永续标的。

    ``target_size <= 0`` 时按 rank 区间全取（历史行为，标的数随排名波动）；
    ``target_size > 0`` 时按排名从高市值往下取，凑满即停，``rank_end`` 退化为上限。

    为什么要按数量收敛：rank 区间是范围不是数量。2026-11-14 实测 rank 3-25 共 23 个
    排名，扣掉稳定币与"Binance 无 USDT 永续"的，只命中 14 个；想稳定拿到 25 个必须
    放宽 rank_end（当日第 25 个可交易标的落在 rank 49）并按数量截断，否则标的池
    每天随排名漂移。

    流动性门槛由调用方传入 ``quote_volumes_24h``（``min_quote_volume_24h <= 0`` 或
    传空表 = 不过滤）。把"拉 24h 成交额"留在 ``resolve_runtime_symbols`` 里，
    是为了让本函数在测试里可以完全离线、且**拉取失败时的 fail-open 只有一处**。
    """
    markets = fetch_json(
        COINGECKO_MARKETS_URL,
        {
            "vs_currency": "usd",
            "order": "market_cap_desc",
            # 按数量取时要翻得比 rank_end 更深，否则凑不满；100 是 CoinGecko 单页上限。
            "per_page": 100 if target_size > 0 else max(rank_end, 30),
            "page": 1,
            "sparkline": "false",
        },
    )
    exchange_info = fetch_json(BINANCE_EXCHANGE_INFO_URL, {})
    tradable = {
        item["baseAsset"].upper(): item["symbol"]
        for item in exchange_info.get("symbols", [])
        if item.get("quoteAsset") == "USDT" and item.get("contractType") == "PERPETUAL" and item.get("status") == "TRADING"
    }
    return select_universe_assets(
        markets,
        tradable,
        rank_start,
        rank_end,
        target_size,
        min_quote_volume_24h=min_quote_volume_24h,
        quote_volumes_24h=quote_volumes_24h,
        liquidity_rejections=liquidity_rejections,
        min_quote_volume_retain_24h=min_quote_volume_retain_24h,
        previous_symbols=previous_symbols,
        hysteresis=hysteresis,
    )


def sample_quote_volumes_24h(
    config,
    *,
    liquidity_rejections: list[dict[str, Any]],
) -> tuple[dict[str, float] | None, dict[str, Any]]:
    """拉一次 24h 成交额，返回 ``(成交额表, 采样报告)``。

    **fail-open 且必须留痕**：拉不到成交额时返回 ``(None, 报告)``，调用方据此不过滤
    （否则一次网络抖动会把整个标的池清零，等于静默停机），但报告里的 ``status``
    会写成 ``fetch_failed:<Exc>`` / ``no_rows``，启动日志明写"本轮流动性门槛未生效"。
    这样"这个标的为什么没跑"永远能从日志回答，不会变成猜。

    ``报告["filtered"]`` 与传入的列表是**同一个对象**：`select_universe_assets`
    往里追加被拦标的时，报告自动同步（不复制，避免"填了但没带走"）。
    """
    threshold = float(getattr(config, "min_quote_volume_24h", 0.0) or 0.0)
    report: dict[str, Any] = {
        "min_quote_volume_24h": threshold,
        "sampled_at_utc": utc_text(int(time.time())),
        "source": "binance_fapi_v1_ticker_24hr.quoteVolume",
        "status": "disabled",
        "quote_volume_symbols": 0,
        "filtered": liquidity_rejections,
    }
    if threshold <= 0.0:
        return None, report
    try:
        volumes = fetch_quote_volumes_24h()
    except Exception as exc:  # noqa: BLE001 —— fail-open，但必须写清楚是哪一类失败
        report["status"] = f"fetch_failed:{exc.__class__.__name__}"
        return None, report
    if not volumes:
        report["status"] = "no_rows"
        return None, report
    report["status"] = "ok"
    report["quote_volume_symbols"] = len(volumes)
    return volumes, report


def fetch_json(url: str, params: Mapping[str, Any]) -> Any:
    query = f"?{urlencode(params)}" if params else ""
    with urlopen(f"{url}{query}", timeout=max(15.0, HTTP_TIMEOUT)) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_for_kline_alignment(args: argparse.Namespace) -> list[str]:
    if not args.align_to_kline_close:
        return []
    now = time.time()
    target_ts = next_kline_run_timestamp(now, args.kline_interval_seconds, args.post_close_delay_seconds)
    sleep_seconds = max(0.0, target_ts - now)
    if sleep_seconds > 0:
        time.sleep(sleep_seconds)
    return [
        "K线时间对齐: "
        f"interval={args.kline_interval_seconds}s, post_close_delay={args.post_close_delay_seconds:.2f}s, "
        f"target_utc={utc_text(target_ts)}, slept={sleep_seconds:.2f}s"
    ]


def next_kline_run_timestamp(now: float, interval_seconds: int, post_close_delay_seconds: float) -> int:
    interval = max(1, int(interval_seconds))
    delay = max(0.0, float(post_close_delay_seconds))
    current_boundary = int(now // interval) * interval
    candidate = current_boundary + delay
    if now < candidate:
        return int(candidate)
    return int(current_boundary + interval + delay)


def render_schedule_wait_log(args: argparse.Namespace, cycle_started_ts: int, cycle_finished_ts: float, elapsed: float) -> str:
    if args.once:
        return (
            "调度等待: once=true, exit_after_current_cycle, "
            f"cycle_started_utc={utc_text(cycle_started_ts)}, "
            f"cycle_finished_utc={utc_text(int(cycle_finished_ts))}, elapsed={elapsed:.2f}s"
        )
    if args.align_to_kline_close:
        next_ts = next_kline_run_timestamp(cycle_finished_ts, args.kline_interval_seconds, args.post_close_delay_seconds)
        sleep_seconds = max(0.0, next_ts - cycle_finished_ts)
        return (
            f"调度等待: kline_align=ON, next_review_utc={utc_text(next_ts)}, "
            f"post_close_delay={args.post_close_delay_seconds:.2f}s, "
            f"cycle_started_utc={utc_text(cycle_started_ts)}, cycle_finished_utc={utc_text(int(cycle_finished_ts))}, "
            f"elapsed={elapsed:.2f}s, sleep_until_next={sleep_seconds:.2f}s"
        )
    sleep_seconds = float(args.interval_seconds)
    next_ts = int(cycle_finished_ts + sleep_seconds)
    return (
        f"调度等待: utc_now={utc_text(int(cycle_finished_ts))}, sleep={sleep_seconds:.2f}s, "
        f"next_review_utc={utc_text(next_ts)}, cycle_started_utc={utc_text(cycle_started_ts)}, "
        f"cycle_finished_utc={utc_text(int(cycle_finished_ts))}, elapsed={elapsed:.2f}s"
    )


def synthetic_context(symbol: str, timestamp: int, config: EntryChainConfig | None = None) -> EntryChainContext:
    cfg = config or EntryChainConfig()
    scores = synthetic_component_scores(symbol, timestamp, cfg)
    return EntryChainContext(
        symbol=symbol,
        timestamp=timestamp,
        side="LONG",
        component_scores=scores,
        quote_volume_24h=200_000_000.0,
        atr_pct=0.018,
        expected_order_size=1_000.0,
        account_equity=10_000.0,
        available_margin=8_000.0,
    )


def synthetic_component_scores(symbol: str, timestamp: int, config: EntryChainConfig) -> dict[str, float]:
    if not config.use_fib_pa_architecture:
        return {
            "background_4h": 0.8,
            "direction_1h": 0.8,
            "quality_30m": 0.75,
            "trigger_15m": 0.7,
            "cvd_flow": 0.6,
            "volatility_stop": 0.9,
            "liquidity_execution": 1.0,
            "market_regime": 0.8,
        }
    price = synthetic_price(symbol)
    bars = [
        BacktestBar(
            symbol=symbol.upper(),
            timestamp=timestamp - (240 - index) * 900,
            open=price + index * 0.01,
            high=price + index * 0.01 + 0.2,
            low=price + index * 0.01 - 0.2,
            close=price + index * 0.01,
            volume=1000.0,
        )
        for index in range(240)
    ]
    histories = {"15m": bars, "30m": bars[-80:], "1h": bars[-80:], "4h": bars[-80:]}
    return component_scores(
        "LONG",
        histories,
        0.01,
        use_ema_architecture=config.use_ema_architecture,
        ema200_gate_mode=config.ema200_gate_mode,
        use_fib_pa_architecture=config.use_fib_pa_architecture,
        use_repair_v2=repair_v2_enabled(config) and config.scoring_repair_v2 == "on",
        use_cvd_v2=(
            repair_v2_enabled(config)
            and config.scoring_repair_v2 == "on"
            and config.repair_v2_cvd_enabled
        ),
    )


def synthetic_shadow_bars(symbol: str, timestamp: int, count: int = 260) -> list[BacktestBar]:
    """synthetic 市场的五因子影子输入(带 taker_buy_volume,便于本地验证字段落盘)。"""
    price = synthetic_price(symbol)
    return [
        BacktestBar(
            symbol=symbol.upper(),
            timestamp=timestamp - (count - index) * 900,
            open=price + index * 0.01,
            high=price + index * 0.01 + 0.2,
            low=price + index * 0.01 - 0.2,
            close=price + index * 0.01,
            volume=1000.0,
            taker_buy_volume=520.0,
        )
        for index in range(count)
    ]


def attach_regime_overlay(debug: dict[str, Any], histories: Mapping[str, Sequence[BacktestBar]] | None,
                          config) -> None:
    """组合层仓位规则(2026-10-20):4h SMA50/SMA200 → 目标仓位 0/1。

    `config.regime_overlay == "off"` 时直接返回,不产生字段 → 历史行为不变。
    `shadow` 只写 `debug["regime_overlay"]`;`cap` 额外由主循环拦截新开仓。
    """
    mode = getattr(config, "regime_overlay", "off")
    if mode == "off":
        return
    bars = list((histories or {}).get("4h", []))
    closes = [float(bar.close) for bar in bars if getattr(bar, "close", None) is not None]
    payload = overlay_payload(closes, mode=mode)
    if payload is not None:
        debug["regime_overlay"] = payload


def attach_s1_core_shadow(debug: dict[str, Any], histories: Mapping[str, Sequence[BacktestBar]] | None,
                          config) -> None:
    """S1 影子核(2026-10-20):4h SMA50/SMA200 趋势状态,**只写日志**。

    `config.score_core == "legacy"` 时直接返回,不产生任何字段 → 历史行为逐字段不变。
    写出的 `debug["s1_core"]` 由主循环转到 `decisions.jsonl`,不参与 score/action/名义。
    """
    mode = getattr(config, "score_core", "legacy")
    if mode == "legacy":
        return
    bars = list((histories or {}).get("4h", []))
    closes = [float(bar.close) for bar in bars if getattr(bar, "close", None) is not None]
    payload = s1_shadow(closes, mode=mode)
    if payload is not None:
        debug["s1_core"] = payload


def build_context(
    symbol: str,
    timestamp: int,
    args: argparse.Namespace,
    config,
    warmup_history: Mapping[str, Sequence[BacktestBar]] | None = None,
) -> tuple[EntryChainContext, str, dict[str, Any]]:
    if args.market_data_source == "synthetic":
        context = synthetic_context(symbol, timestamp, config)
        debug = synthetic_debug_snapshot(symbol, timestamp, context)
        if getattr(config, "probe_cost_timeout_adaptive", False):
            debug["probe_cost_timeout_adaptive"] = True
        attach_five_factor_shadow(
            debug,
            side=context.side,
            histories={"15m": synthetic_shadow_bars(symbol, timestamp)},
            atr_pct_value=context.atr_pct,
            config=config,
        )
        attach_s1_core_shadow(debug, None, config)
        attach_regime_overlay(debug, None, config)
        return context, "OK", debug
    shadow_enabled = bool(getattr(config, "market_data_health_shadow_enabled", True))
    try:
        histories = fetch_public_market_histories(symbol, limit=public_history_limit(args, config))
        context, debug = public_market_context(symbol, timestamp, histories, config)
        if shadow_enabled:
            debug["market_data_health_shadow"] = evaluate_market_data_health(
                histories.get("15m", []),
                now_ts=int(timestamp),
                interval_s=900,
                post_close_delay_s=float(getattr(args, "post_close_delay_seconds", 10.0) or 10.0),
            )
        attach_s1_core_shadow(debug, histories, config)
        attach_regime_overlay(debug, histories, config)
        return context, "OK", debug
    except Exception as exc:
        if warmup_history:
            context, debug = public_market_context(symbol, timestamp, warmup_history, config)
            debug["warmup"]["cache_fallback"] = True
            debug["warmup"]["error"] = exc.__class__.__name__
            if shadow_enabled:
                # 缓存回退显式标 DEGRADED_CACHE（闭集五态之一）；context_health/data_health 保持 DEGRADED 兼容
                debug["market_data_health_shadow"] = evaluate_market_data_health(
                    warmup_history.get("15m", []),
                    now_ts=int(timestamp),
                    interval_s=900,
                    post_close_delay_s=float(getattr(args, "post_close_delay_seconds", 10.0) or 10.0),
                    cache_fallback=True,
                )
            attach_s1_core_shadow(debug, warmup_history, config)
            attach_regime_overlay(debug, warmup_history, config)
            return context, "DEGRADED", debug
        context = degraded_context(symbol, timestamp)
        debug = synthetic_debug_snapshot(symbol, timestamp, context)
        if getattr(config, "probe_cost_timeout_adaptive", False):
            debug["probe_cost_timeout_adaptive"] = True
        debug["warmup"]["error"] = exc.__class__.__name__
        debug["warmup"]["ready"] = False
        debug["component_points_v2_meta"] = {
            "schema_version": FIVE_FACTOR_SCHEMA_VERSION,
            "status": "degraded_no_history",
        }
        # 降级分支也要写影子字段(目标会是 INSUFFICIENT),避免"有开关却没字段"的歧义
        attach_s1_core_shadow(debug, None, config)
        attach_regime_overlay(debug, None, config)
        return context, "DEGRADED", debug


def fetch_public_market_histories(symbol: str, *, limit: int) -> dict[str, list[BacktestBar]]:
    return {
        timeframe: fetch_public_klines(symbol, timeframe, limit=limit)
        for timeframe in ("15m", "30m", "1h", "4h")
    }


def warmup_symbols(symbols: Sequence[str], args: argparse.Namespace, config) -> dict[str, dict[str, list[BacktestBar]]]:
    limit = public_history_limit(args, config)
    warmed: dict[str, dict[str, list[BacktestBar]]] = {}
    for symbol in symbols:
        try:
            warmed[symbol] = fetch_public_market_histories(symbol, limit=limit)
        except Exception:
            warmed[symbol] = {}
    return warmed


def synthetic_warmup_state(symbols: Sequence[str], config) -> dict[str, dict[str, list[BacktestBar]]]:
    count = max(int(config.dry_run_warmup_15m_bars), 240)
    now = int(time.time())
    state: dict[str, dict[str, list[BacktestBar]]] = {}
    for symbol in symbols:
        price = synthetic_price(symbol)
        state[symbol] = {
            "15m": [
                BacktestBar(
                    symbol=symbol,
                    timestamp=now - (count - index) * 900,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=1.0,
                )
                for index in range(count)
            ]
        }
    return state


def public_history_limit(args: argparse.Namespace, config) -> int:
    # F5（P2，2026-11-14 风控复核）：`200 if use_ema else 240` 是**隐式耦合**。
    # 下限之所以能降到 200，是因为 ema 架构下 `ema_context_from_bars` 的硬要求是 200 根；
    # 其余架构要 240 根（含 fibonacci / 4h 对齐所需）。
    # 当前所有配置的 `dry_run_warmup_15m_bars` 都 ≥ 240，`max()` 永远取左边，
    # 所以这一行的分支**今天是死分支**；只有在 warmup < 240 时，关掉 use_ema 才会把下限
    # 从 200 抬到 240（多预热 40 根、启动慢一个多小时）。改这条线前请看
    # tests/test_dry_run_configs.py 里的 warmup 断言。
    required = max(int(config.dry_run_warmup_15m_bars), 200 if config.use_ema_architecture else 240)
    return max(int(args.public_kline_limit), required) + 1


def fetch_public_klines(symbol: str, interval: str, *, limit: int) -> list[BacktestBar]:
    params = urlencode({"symbol": symbol.upper(), "interval": interval, "limit": max(2, min(limit, 1500))})
    url = f"https://fapi.binance.com/fapi/v1/klines?{params}"
    with urlopen(url, timeout=max(10.0, HTTP_TIMEOUT)) as response:
        rows = json.loads(response.read().decode("utf-8"))
    now_ms = int(time.time() * 1000)
    bars: list[BacktestBar] = []
    for row in rows:
        close_time_ms = int(row[6])
        if close_time_ms >= now_ms:
            continue
        bars.append(
            BacktestBar(
                symbol=symbol.upper(),
                timestamp=int(row[0]) // 1000,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=float(row[5]),
                # Binance klines 第 10 列 = taker_buy_base_volume(F5 真实订单流数据源)
                taker_buy_volume=float(row[9]) if len(row) > 9 else 0.0,
            )
        )
    return bars


def attach_five_factor_shadow(
    debug: dict[str, Any],
    *,
    side: str,
    histories: Mapping[str, Sequence[BacktestBar]],
    atr_pct_value: float,
    config,
) -> None:
    """P0 影子:五正交因子**只写记录字段**,不参与任何决策。

    设计依据 `docs/2026-09-27-five-orthogonal-factor-strategy-decision.md` 第 4.8 节:
    `component_points_v2` 只读、只记录;任何下游代码不得依赖它做决策。
    影子计算抛异常时只记录错误标记,绝不冒泡影响主决策链路。
    """
    if not bool(getattr(config, "five_factor_shadow_enabled", True)):
        return
    try:
        points, meta = five_factor_scores(side, histories, atr_pct_value)
    except Exception as exc:  # noqa: BLE001 - 影子字段不得影响主链路
        debug["component_points_v2_meta"] = {
            "schema_version": FIVE_FACTOR_SCHEMA_VERSION,
            "error": exc.__class__.__name__,
        }
        return
    debug["component_points_v2"] = points
    debug["component_points_v2_meta"] = meta


def attach_repair_v2_diagnostics(
    debug: dict,
    *,
    config: EntryChainConfig,
    side: str,
    histories,
    scores,
    atr_pct_value: float,
) -> None:
    """把评分修复 v2 的诊断字段挂到 debug（P1-1/P1-2/P1-3）。**不参与任何判定**。

    - `scoring_repair_v2 == "off"`（默认）→ 直接返回，一个字节都不多写；
    - `"shadow"` → 额外算一份 v2 分量（RR 两段式 + CVD 连续化），用 `FIB_PA_WEIGHTS_V2`
      折算成 `repair_v2_score` 写进 payload。**`action` / `score` 仍用旧值**，这是
      "影子模式不得改交易"的机械保证：本函数不碰 context、不碰 decision。
    - `"on"` → 主链路已经用 v2 分量算过（`use_repair_v2=True`）、`dynamic_weights` 也已返回
      V2 表，这里直接复用 `scores` 不再重算，只补诊断字段。

    只有在 fib_pa 架构下才有意义：`FIB_PA_WEIGHTS_V2` 的键就是 fib_pa 六分量，
    别的架构（ema/base/动态）没有可比对象，写了也是误导，因此直接跳过。
    """
    # P1-4 的开关与 v2 评分无关，必须先行生效（两者可以独立打开）
    # 注意：只写 True，不在关闭时写 False——默认运行的 payload 保持一字节不多。
    if config.probe_cost_timeout_adaptive:
        debug["probe_cost_timeout_adaptive"] = True
    if not repair_v2_enabled(config):
        return
    if resolve_architecture(config)[0] != "fib_pa":
        debug["repair_v2_skipped"] = "architecture_not_fib_pa"
        return

    mode = config.scoring_repair_v2
    cvd_v2 = bool(config.repair_v2_cvd_enabled)
    if mode == "on":
        scores_v2 = dict(scores)
    else:
        scores_v2 = component_scores(
            side,
            histories,
            atr_pct_value,
            use_ema_architecture=config.use_ema_architecture,
            ema200_gate_mode=config.ema200_gate_mode,
            use_fib_pa_architecture=config.use_fib_pa_architecture,
            use_repair_v2=True,
            # 裁定 2：CVD 是否也换成 v2 由独立开关决定，默认关
            use_cvd_v2=cvd_v2,
        )
    v2_score, _points = repair_v2_score(scores_v2, config)
    debug["repair_v2_mode"] = mode
    debug["repair_v2_cvd_enabled"] = bool(config.repair_v2_cvd_enabled)
    debug["repair_v2_score"] = v2_score
    debug["repair_v2_components"] = {
        key: round(float(scores_v2.get(key, 0.0)), 6) for key in FIB_PA_WEIGHTS_V2
    }
    # CVD 原始方向强度（可为负）：单独算，不放进 component_scores，
    # 否则会被 `_apply_long_context_discounts` 的 [0,1] 钳制抹掉符号。
    debug["cvd_signed_ratio"] = volume_flow_score_v2(side, list(histories.get("15m", [])))["signed_ratio"]


def public_market_context(
    symbol: str,
    timestamp: int,
    histories: Mapping[str, Sequence[BacktestBar]],
    config,
) -> tuple[EntryChainContext, dict[str, Any]]:
    bars_15m = list(histories.get("15m", []))
    required_15m = max(1, int(getattr(config, "dry_run_warmup_15m_bars", 240) or 240))
    if len(bars_15m) < required_15m or len(histories.get("1h", [])) < 4:
        context = degraded_context(symbol, timestamp)
        debug = public_debug_snapshot(symbol, context, histories, {}, ready=False, required_15m=required_15m)
        debug["component_points_v2_meta"] = {
            "schema_version": FIVE_FACTOR_SCHEMA_VERSION,
            "status": "insufficient_history",
        }
        return context, debug
    side = direction_from_history(histories.get("1h", []))
    if side == "NONE":
        side = "LONG" if bars_15m[-1].close >= bars_15m[-4].close else "SHORT"
    atr_pct_value = atr_pct(bars_15m[-20:])
    scores = component_scores(
        side,
        histories,
        atr_pct_value,
        use_ema_architecture=config.use_ema_architecture,
        ema200_gate_mode=config.ema200_gate_mode,
        use_fib_pa_architecture=config.use_fib_pa_architecture,
        # P1-1:只有 "on" 时主链路才用 v2 分量；"shadow"/"off" 一律走旧实现。
        # 裁定 2（2026-11-21）：CVD 连续化有独立开关，默认不随 RR 一起上。
        use_repair_v2=repair_v2_enabled(config) and config.scoring_repair_v2 == "on",
        use_cvd_v2=(
            repair_v2_enabled(config)
            and config.scoring_repair_v2 == "on"
            and config.repair_v2_cvd_enabled
        ),
    )
    score_diagnostics = {}
    if config.use_fib_pa_architecture:
        atr_value = bars_15m[-1].close * max(0.0, atr_pct_value)
        score_diagnostics["risk_reward_geometry"] = risk_reward_geometry_detail(
            bars_15m[-1].close,
            side,
            atr_value,
            atr_pct_value,
            detect_fractal_swings(bars_15m, atr=atr_value),
        )
    previous_bar = bars_15m[-2]
    current_bar = bars_15m[-1]
    context = EntryChainContext(
        symbol=symbol.upper(),
        timestamp=current_bar.timestamp,
        side=side,
        component_scores=scores,
        quote_volume_24h=quote_volume(bars_15m[-96:]),
        atr_pct=atr_pct_value,
        expected_order_size=1_000.0,
        account_equity=10_000.0,
        available_margin=8_000.0,
        wick_anomaly_active=wick_anomaly(current_bar, previous_bar),
        stop_pct=max(config.min_stop_pct, min(config.max_stop_pct, atr_pct_value * 1.5)),
        long_overextension_active=long_overextension_active(bars_15m),
        long_upper_wick_risk_active=long_upper_wick_risk_active(bars_15m),
        long_chase_risk_active=long_chase_risk_active(bars_15m, atr_pct_value),
        long_low_liquidity_session_active=long_low_liquidity_session_active(current_bar.timestamp, bars_15m),
        long_cvd_weak_active=scores.get("cvd_flow", 0.0) < config.long_cvd_weak_threshold,
        extreme_position_ratio=extreme_position_ratio(bars_15m),
        current_volatility_scale=max(0.1, atr_pct_value / 0.01),
        normal_volatility_scale=1.0,
    )
    debug = public_debug_snapshot(symbol, context, histories, scores, ready=True, required_15m=required_15m)
    debug["score_diagnostics"] = score_diagnostics
    attach_repair_v2_diagnostics(
        debug,
        config=config,
        side=side,
        histories=histories,
        scores=scores,
        atr_pct_value=atr_pct_value,
    )
    attach_five_factor_shadow(
        debug,
        side=side,
        histories=histories,
        atr_pct_value=atr_pct_value,
        config=config,
    )
    return context, debug


def degraded_context(symbol: str, timestamp: int) -> EntryChainContext:
    return EntryChainContext(
        symbol=symbol.upper(),
        timestamp=timestamp,
        side="LONG",
        component_scores={},
        quote_volume_24h=0.0,
        atr_pct=0.0,
        expected_order_size=1_000.0,
        account_equity=10_000.0,
        available_margin=8_000.0,
        polluted_until_ts=timestamp + 900,
    )


def synthetic_debug_snapshot(symbol: str, timestamp: int, context: EntryChainContext) -> dict[str, Any]:
    diagnostics = {}
    if "risk_reward_geometry" in context.component_scores:
        diagnostics["risk_reward_geometry"] = {
            "score": round(float(context.component_scores.get("risk_reward_geometry", 0.0)) * 8.0, 4),
            "net_tp1_r": None,
            "stop_pct": context.stop_pct,
            "tp1_pct": context.stop_pct,
            "opposition_dist_r": None,
            "rr_zero_reason": "SYNTHETIC_CONTEXT",
        }
    return {
        "warmup": {
            "source": "synthetic",
            "ready": True,
            "15m": 240,
            "30m": 240,
            "1h": 240,
            "4h": 240,
            "required_15m": 240,
            "ema200_ready": True,
        },
        "kline": {
            "timeframe": "15m",
            "timestamp": timestamp,
            "open": synthetic_price(symbol),
            "close": synthetic_price(symbol),
            "change_pct": 0.0,
        },
        "scores": dict(context.component_scores),
        "score_diagnostics": diagnostics,
        "entry_context": context_snapshot(context),
    }


def public_debug_snapshot(
    symbol: str,
    context: EntryChainContext,
    histories: Mapping[str, Sequence[BacktestBar]],
    scores: Mapping[str, float],
    *,
    ready: bool,
    required_15m: int,
) -> dict[str, Any]:
    bars_15m = list(histories.get("15m", []))
    latest = bars_15m[-1] if bars_15m else None
    change_pct = ((latest.close - latest.open) / latest.open) if latest and latest.open else 0.0
    return {
        "warmup": {
            "source": "public-binance",
            "ready": ready,
            "15m": len(histories.get("15m", [])),
            "30m": len(histories.get("30m", [])),
            "1h": len(histories.get("1h", [])),
            "4h": len(histories.get("4h", [])),
            "required_15m": required_15m,
            "ema200_ready": len(histories.get("15m", [])) >= 200,
        },
        "kline": {
            "timeframe": "15m",
            "timestamp": latest.timestamp if latest else context.timestamp,
            "open": latest.open if latest else None,
            "high": latest.high if latest else None,
            "low": latest.low if latest else None,
            "close": latest.close if latest else None,
            "volume": latest.volume if latest else None,
            "change_pct": change_pct,
        },
        "scores": dict(scores),
        "entry_context": context_snapshot(context),
    }


def context_snapshot(context: EntryChainContext) -> dict[str, Any]:
    return {
        "side": context.side,
        "atr_pct": context.atr_pct,
        "quote_volume_24h": context.quote_volume_24h,
        "stop_pct": context.stop_pct,
        "active_symbols": context.active_symbols,
        "active_symbol_names": sorted(context.active_symbol_names),
        "portfolio_trades_today": context.portfolio_trades_today,
        "symbol_trades_today": context.symbol_trades_today,
        "symbol_exposure_pct": context.symbol_exposure_pct,
        "total_exposure_pct": context.total_exposure_pct,
        "same_direction_exposure_pct": context.same_direction_exposure_pct,
        "daily_profit_pct": context.daily_profit_pct,
        "available_margin": context.available_margin,
        "long_overextension_active": context.long_overextension_active,
        "long_upper_wick_risk_active": context.long_upper_wick_risk_active,
        "long_chase_risk_active": context.long_chase_risk_active,
        "long_low_liquidity_session_active": context.long_low_liquidity_session_active,
        "long_cvd_weak_active": context.long_cvd_weak_active,
        "extreme_position_ratio": context.extreme_position_ratio,
    }


def synthetic_price(symbol: str) -> float:
    prices = {"BNBUSDT": 600.0, "SOLUSDT": 150.0}
    return prices.get(symbol.upper(), 100.0)


def synthetic_market_snapshot() -> dict[str, float]:
    return {
        "btc_daily_return": 0.0,
        "btc_weekly_return": 0.0,
        "usdt_premium": 0.0,
    }


def attribution_events(
    symbol: str,
    timestamp: int,
    decision_payload: Mapping[str, Any],
    draft_payload: Mapping[str, Any],
    price: float,
) -> list[dict[str, Any]]:
    decision = attribution_decision(symbol, decision_payload)
    decision_ts = datetime.fromtimestamp(timestamp, tz=UTC).isoformat()
    return [
        {
            "ts": decision_ts,
            "event": "decision",
            "decision": decision,
            "context": {
                "symbol": symbol,
                "price": price,
                "kline": decision_payload.get("kline", {}),
                "warmup": decision_payload.get("warmup", {}),
            },
        },
        {
            "ts": decision_ts,
            "event": "execution",
            "decision": {
                **decision,
                "time_in_force": "Ioc",
                "tp_execution": "dry_run_none",
                "sl_execution": "dry_run_none",
            },
            "result": attribution_result(decision_payload, draft_payload),
        },
    ]


def attribution_decision(symbol: str, decision_payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(decision_payload.get("action", "NO_TRADE"))
    executable = action in {"PROBE", "DIRECT"}
    target_pct = float(decision_payload.get("max_symbol_exposure_pct") or 0.0) if executable else 0.0
    return {
        "operation": action_to_operation(action),
        "symbol": symbol,
        "target_portion_of_balance": target_pct,
        "leverage": int(decision_payload.get("leverage") or 1),
        "reason": primary_reason(decision_payload),
        "metadata": {
            "signal_score": decision_payload.get("score"),
            "action": action,
            "side": decision_payload.get("side"),
            "risk_allowed": decision_payload.get("risk_allowed"),
            "model_version": decision_payload.get("model_version"),
            "latency_ms": decision_payload.get("latency_ms"),
            "score_detail": decision_payload.get("score_detail", {}),
            "entry_context": decision_payload.get("entry_context", {}),
            "reasons": decision_payload.get("reasons", []),
        },
    }


def attribution_result(decision_payload: Mapping[str, Any], draft_payload: Mapping[str, Any]) -> dict[str, Any]:
    if draft_payload.get("approved"):
        return {
            "status": "draft_ready",
            "message": "dry-run order draft only; exchange mutation disabled",
            "approved": True,
            "orders_submitted": 0,
        }
    return {
        "status": "noop",
        "message": str(draft_payload.get("reason") or primary_reason(decision_payload)),
        "approved": False,
        "orders_submitted": 0,
    }


def action_to_operation(action: str) -> str:
    if action == "DIRECT":
        return "direct"
    if action == "PROBE":
        return "probe"
    if action == "WATCH":
        return "watch"
    return "hold"


def primary_reason(decision_payload: Mapping[str, Any]) -> str:
    reasons = decision_payload.get("reasons", [])
    if isinstance(reasons, list) and reasons:
        return str(reasons[0])
    if reasons:
        return str(reasons)
    return str(decision_payload.get("action", "NO_TRADE")).lower()


def _sha256_json(payload: Any) -> str:
    import hashlib

    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def write_health(
    output_dir: Path,
    symbols: list[str],
    orders_submitted: int,
    data_health: str,
    symbol_meta: Mapping[str, Any],
    warmup_state: Mapping[str, Mapping[str, Sequence[BacktestBar]]],
    required_15m: int,
    *,
    run_id: str | None = None,
    manifest_hash: str | None = None,
    pool_external_audit: Mapping[str, Any] | None = None,
    cost_gate_result_path: Path | None = None,
) -> None:
    """写 `health.json`（schema_version=2）。

    成本结果不在 15m 主循环里同步跑 bootstrap，只读外部异步产出的 `cost_gate_latest.json`
    （或显式传入的 `cost_gate_result_path`）；须满足 criterion_hash 一致、computed_at 未超龄、
    input_fingerprint 非空才接入，否则保持 `NOT_RUN`（fail-closed，绝不用 0/OK/PASS 占位）。
    `last_true_red_at` 只由真实业务断言变红刷新，运行期主循环原样承接上一轮的值与原因。
    """
    from src.observability.cost_caliber import cost_caliber_metadata
    from src.observability.criterion_registry import criterion_metadata

    as_of = int(time.time())
    members_hash = _sha256_json(sorted(str(s) for s in symbols))
    cost_meta = cost_caliber_metadata()
    criterion_meta = criterion_metadata()
    prev_last_true_red_at: Any = None
    prev_last_true_red_reason: str | None = None
    prev_consecutive_green = 0
    health_path = output_dir / "health.json"
    if health_path.exists():
        try:
            prev = json.loads(health_path.read_text(encoding="utf-8"))
            if isinstance(prev, Mapping):
                prev_last_true_red_at = prev.get("last_true_red_at")
                prev_last_true_red_reason = prev.get("last_true_red_reason")
                prev_consecutive_green = int(prev.get("consecutive_green_count") or 0)
        except (OSError, ValueError, TypeError):
            pass

    # 外部异步成本闸门结果接入（带判据哈希与新鲜度核验）
    cost_headroom_val: Any = None
    cost_state_val = "NOT_RUN"
    strategy_verdict_val = "NOT_RUN"
    n_trades_val: Any = None
    n_clusters_val: Any = None
    n_eff_val: Any = None
    ci_lower_val: Any = None
    ci_upper_val: Any = None
    cost_input_status = "NOT_PROVIDED"
    cg_path = cost_gate_result_path or (output_dir / "cost_gate_latest.json")
    if cg_path.exists():
        try:
            cg = json.loads(cg_path.read_text(encoding="utf-8"))
            if not isinstance(cg, Mapping):
                cost_input_status = "INVALID_JSON_SHAPE"
            elif cg.get("criterion_hash") != criterion_meta["criterion_hash"]:
                cost_input_status = "CRITERION_HASH_MISMATCH"
            elif not cg.get("input_fingerprint"):
                cost_input_status = "INPUT_FINGERPRINT_MISSING"
            elif not cg.get("computed_at"):
                cost_input_status = "COMPUTED_AT_MISSING"
            elif cg.get("cost_caliber_hash") and cg.get("cost_caliber_hash") != cost_meta["cost_caliber_hash"]:
                cost_input_status = "COST_CALIBER_HASH_MISMATCH"
            else:
                computed_ts = cg.get("computed_ts")
                if computed_ts is None:
                    try:
                        computed_ts = int(datetime.fromisoformat(str(cg["computed_at"]).replace("Z", "+00:00")).timestamp())
                    except (ValueError, TypeError):
                        computed_ts = None
                max_age = int(criterion_meta.get("max_cost_result_age_seconds", 21600) or 21600)
                if computed_ts is not None and (as_of - int(computed_ts)) > max_age:
                    cost_input_status = "STALE_COST_RESULT"
                else:
                    cand_cost_state = str(cg.get("cost_state") or cg.get("status") or "NOT_RUN")
                    # 白名单外状态一律拒绝写成 PASS
                    allowed_cost_states = {
                        "PASS", "UNKNOWN", "UNDERPOWERED", "NEGATIVE_EXPECTANCY",
                        "NO_EDGE_OR_COST_BOUND", "NOT_ESTABLISHED", "NOT_RUN", "INVALID_INPUT",
                    }
                    cost_state_val = cand_cost_state if cand_cost_state in allowed_cost_states else "UNKNOWN"
                    cost_headroom_val = cg.get("cost_headroom")
                    cand_sv = str(cg.get("strategy_verdict") or "NOT_RUN")
                    strategy_verdict_val = cand_sv if cand_sv != "GO_LIVE" else "NOT_RUN"
                    n_trades_val = cg.get("n_trades", cg.get("n_positions"))
                    n_clusters_val = cg.get("n_clusters", cg.get("n_blocks"))
                    n_eff_val = cg.get("n_eff")
                    ci_lower_val = cg.get("ci_lower", cg.get("ci_low"))
                    ci_upper_val = cg.get("ci_upper", cg.get("ci_high"))
                    cost_input_status = "ACCEPTED"
        except (OSError, ValueError) as exc:
            cost_input_status = f"READ_ERROR:{exc.__class__.__name__}"

    payload: dict[str, Any] = {
        # ---- v1 兼容字段（保持原语义） ----
        "mode": "dry_run",
        "symbols": symbols,
        "symbol_universe": dict(symbol_meta),
        "warmup": warmup_summary(warmup_state, symbols, required_15m),
        "orders_submitted": orders_submitted,
        "exchange_mutation_enabled": False,
        "data_health": data_health,
        "timestamp": as_of,
        # ---- v2 新增：schema / 执行状态 ----
        "schema_version": 2,
        "run_id": run_id,
        "run_status": "running",
        "result_hash": None,
        "readback_status": "NOT_RUN",
        # ---- 成本闸门摘要（运行期未计算 -> NOT_RUN，不是 0） ----
        "cost_headroom": cost_headroom_val,
        "cost_state": cost_state_val,
        "cost_caliber": cost_meta["cost_caliber"],
        "cost_caliber_hash": cost_meta["cost_caliber_hash"],
        "cost_result_input_status": cost_input_status,
        # ---- 绩效证据（运行期未计算 -> NOT_RUN） ----
        "strategy_verdict": strategy_verdict_val,
        "n_trades": n_trades_val,
        "n_clusters": n_clusters_val,
        "n_eff": n_eff_val,
        "ci_lower": ci_lower_val,
        "ci_upper": ci_upper_val,
        # ---- 数据状态 ----
        "data_status": "OK" if str(data_health).upper() == "OK" else str(data_health),
        "as_of": as_of,
        "snapshot_hash": None,
        "manifest_hash": manifest_hash,
        # ---- 池状态 ----
        "universe_version": universe_version_label(symbol_meta),
        "universe_members_hash": members_hash,
        # ---- 判据状态 ----
        "criterion_version": criterion_meta["criterion_version"],
        "criterion_hash": criterion_meta["criterion_hash"],
        # R-23：主循环自身不产生业务断言真红，也不把已有真红时间戳抹成 None
        "last_true_red_at": prev_last_true_red_at,
        "last_true_red_reason": prev_last_true_red_reason,
        "consecutive_green_count": prev_consecutive_green + 1,
        # ---- 2026-12-26 口径与防护版本 ----
        "main_ledger_exit_mode_guard": MAIN_LEDGER_EXIT_MODE_GUARD,
        "lifecycle_caliber_version": EXIT_REASON_SCHEMA_VERSION,
        "data_gate_version": DATA_GATE_VERSION,
        "reason_schema_version": REASON_SCHEMA_VERSION,
    }
    if pool_external_audit is not None:
        sm = pool_external_audit.get("stale_mark_report") or {}
        payload["position_mark_freshness"] = {
            "n_stale_positions": sum(
                1 for info in (sm.get("positions") or {}).values() if info.get("status") == "POSITION_MARK_STALE"
            ),
            "total_unrealized_pnl": sm.get("total_unrealized_pnl"),
            "reliable_unrealized_pnl_for_budget": sm.get("reliable_unrealized_pnl_for_budget"),
        }
        ext_shadow = {
            s: info["market_data_health_shadow"]
            for s, info in (pool_external_audit.get("per_symbol") or {}).items()
            if isinstance(info.get("market_data_health_shadow"), Mapping)
        }
        payload["market_data_health_shadow_pool_external"] = {
            "hard_gate_enabled": False,
            "n_external_open_symbols": len(ext_shadow),
            "status_counts": dict(
                __import__("collections").Counter(str(v.get("status")) for v in ext_shadow.values())
            ),
            "would_reject_symbols": [s for s, v in ext_shadow.items() if v.get("would_reject")],
        }
    payload["result_hash"] = _sha256_json({k: v for k, v in payload.items() if k not in ("result_hash", "readback_status")})
    output_dir.mkdir(parents=True, exist_ok=True)
    health_path = output_dir / "health.json"
    health_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    # 写后读回：写入成功不等于文件内容就是本轮 payload。
    try:
        readback = json.loads(health_path.read_text(encoding="utf-8"))
        ok = _sha256_json({k: v for k, v in readback.items() if k not in ("result_hash", "readback_status")}) == payload["result_hash"]
        payload["readback_status"] = "MATCH" if ok else "CONFLICT"
    except (OSError, ValueError):
        payload["readback_status"] = "CONFLICT"
    health_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_runtime_log(output_dir: Path, lines: Sequence[str], *, timestamp: int | None = None) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    lines = filter_runtime_lines(lines)
    if not lines:
        return
    with (output_dir / runtime_log_name(int(time.time()) if timestamp is None else timestamp)).open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(line)
            handle.write("\n")
        handle.write("\n")


def runtime_log_name(timestamp: int) -> str:
    hour = datetime.fromtimestamp(timestamp, tz=UTC).hour
    bucket = (hour // 6) * 6
    return f"runtime.out.{bucket:02d}.log"


def render_cycle_header(
    cycle: int,
    timestamp: int,
    args: argparse.Namespace,
    symbols: Sequence[str],
    symbol_meta: Mapping[str, Any],
    warmup_state: Mapping[str, Mapping[str, Sequence[BacktestBar]]],
    required_15m: int,
    paper: PaperTradingLedger,
) -> list[str]:
    return [
        f"=== AI300_DRY_RUN cycle {cycle} @ {utc_text(timestamp)} === [mode={args.market_data_source}, kline_align=ON, tf=900s]",
        render_paper_account_header(paper, timestamp),
        f"DRY-RUN安全: exchange_mutation_enabled=False, orders_submitted=0, symbols={len(symbols)}, config={args.config}",
        "交易对宇宙: "
        f"source={symbol_meta.get('source')} rank={symbol_meta.get('rank_start')}-{symbol_meta.get('rank_end')} "
        f"fallback={symbol_meta.get('fallback_used')} error={symbol_meta.get('error')}",
        f"启动预热: {format_warmup_summary(warmup_state, symbols, required_15m)}",
    ]


def render_same_bar_cluster_log(rejection: SameBarClusterRejection) -> str:
    """一行日志回答"这笔为什么被同刻互斥拦下、本该是谁的仓位"。"""
    return (
        f"same_bar_cluster_rejected: symbol={rejection.symbol} side={rejection.side} "
        f"bar_utc={utc_text(int(rejection.bar_timestamp))} score={rejection.score:.2f} "
        f"kept={','.join(rejection.kept_symbols)} kept_score={rejection.kept_score:.2f} "
        f"cluster_size={rejection.cluster_size} limit={rejection.limit}"
    )


def render_liquidity_filter_log(symbol_meta: Mapping[str, Any]) -> list[str]:
    """日志行：流动性门槛的采样结果与被拦标的。

    为什么一定要写进日志：门槛一旦生效，"这个标的为什么没跑"就是一个只有代码知道的
    问题。`universe_filtered_by_liquidity` 行把 symbol 与测到的 24h 成交额一起写出来，
    让"没跑"和"跑了但没信号"在日志层面可区分。
    """
    report = symbol_meta.get("liquidity_filter")
    if not isinstance(report, Mapping):
        return []
    filtered = [item for item in (report.get("filtered") or []) if isinstance(item, Mapping)]
    header = (
        "universe_liquidity_filter: "
        f"min_quote_volume_24h={float(report.get('min_quote_volume_24h') or 0.0):.0f} "
        f"status={report.get('status')} "
        f"sampled_at_utc={report.get('sampled_at_utc')} "
        f"source={report.get('source')} "
        f"quote_volume_symbols={int(report.get('quote_volume_symbols') or 0)} "
        f"filtered_count={len(filtered)}"
    )
    lines = [header]
    if filtered:
        payload = [
            {"symbol": str(item.get("symbol")), "quote_volume_24h": item.get("quote_volume_24h")}
            for item in filtered
        ]
        lines.append(f"universe_filtered_by_liquidity: {json.dumps(payload, ensure_ascii=False)}")
    lines.extend(render_universe_hysteresis_log(symbol_meta))
    return lines


def render_universe_hysteresis_log(symbol_meta: Mapping[str, Any]) -> list[str]:
    """F3 滞回缓冲的启动日志行：**保留与剔除都必须留痕**。

    - ``universe_hysteresis_context``：上一轮池来自哪份 manifest、两个门槛是多少；
    - ``universe_hysteresis``：结构化 ``{"retained_by_band": [...], "dropped": [...]}``。

    没有读上一份 manifest（首次部署）或池内成员全部在门槛以上/以下时，这两行仍会写
    （``retained_by_band=[]``），因为"这次没有宽限对象"本身也是需要能回答的问题。
    滞回带未启用（门槛关闭 / retain 不在 (0, min) 内）时返回空列表，与改造前逐位一致。
    """
    hysteresis = symbol_meta.get("universe_hysteresis")
    if not isinstance(hysteresis, Mapping) or not hysteresis.get("band_active"):
        return []
    previous = hysteresis.get("previous_manifest")
    previous_path = previous.get("path") if isinstance(previous, Mapping) else None
    previous_status = previous.get("status") if isinstance(previous, Mapping) else None
    retained = [str(symbol) for symbol in (hysteresis.get("retained_by_band") or [])]
    dropped = [str(symbol) for symbol in (hysteresis.get("dropped") or [])]
    return [
        "universe_hysteresis_context: "
        f"min_quote_volume_24h={float(hysteresis.get('min_quote_volume_24h') or 0.0):.0f} "
        f"min_quote_volume_retain_24h={float(hysteresis.get('min_quote_volume_retain_24h') or 0.0):.0f} "
        f"previous_manifest={previous_path or 'NONE'} previous_manifest_status={previous_status} "
        f"previous_pool_size={int(hysteresis.get('previous_pool_size') or 0)} "
        f"retained_by_band={len(retained)} dropped={len(dropped)}",
        f"universe_hysteresis: {json.dumps({'retained_by_band': retained, 'dropped': dropped}, ensure_ascii=False)}",
    ]


def render_startup_log(
    args: argparse.Namespace,
    startup_ts: int,
    symbols: Sequence[str],
    symbol_meta: Mapping[str, Any],
    warmup_state: Mapping[str, Mapping[str, Sequence[BacktestBar]]],
    required_15m: int,
) -> list[str]:
    lines = [
        f"=== AI300_DRY_RUN process_start @ {utc_text(startup_ts)} === [mode={args.market_data_source}, kline_align={'ON' if args.align_to_kline_close else 'OFF'}, tf={args.kline_interval_seconds}s]",
        f"进程启动: pid={os.getpid()}, config={args.config}, target_tier={args.target_tier}, log_root={args.log_root}",
        "交易对宇宙: "
        f"source={symbol_meta.get('source')} rank={symbol_meta.get('rank_start')}-{symbol_meta.get('rank_end')} "
        f"fallback={symbol_meta.get('fallback_used')} error={symbol_meta.get('error')} symbols={len(symbols)}",
        f"启动预热完成: {format_warmup_summary(warmup_state, symbols, required_15m)}",
    ]
    lines.extend(render_liquidity_filter_log(symbol_meta))
    if args.align_to_kline_close:
        next_ts = next_kline_run_timestamp(float(startup_ts), args.kline_interval_seconds, args.post_close_delay_seconds)
        lines.append(
            "first_scan_wait: "
            f"next_review_utc={utc_text(next_ts)}, post_close_delay={args.post_close_delay_seconds:.2f}s, "
            f"sleep_until_first_scan={max(0.0, next_ts - startup_ts):.2f}s"
        )
    else:
        lines.append(f"first_scan_wait: align_to_kline_close=OFF, first_cycle_starts_immediately=True, interval_seconds={args.interval_seconds:.2f}s")
    return lines


def render_paper_account_header(paper: PaperTradingLedger, timestamp: int) -> str:
    summary = paper.summary(timestamp)
    equity = float(summary.get("equity") or 0.0)
    initial_equity = float(summary.get("initial_equity") or 0.0)
    open_positions = int(summary.get("open_positions") or 0)
    margin_equity = float(summary.get("margin_equity") or equity)
    realized = float(summary.get("realized_pnl") or 0.0)
    unrealized = float(summary.get("unrealized_pnl") or 0.0)
    return_pct = float(summary.get("return_pct") or 0.0)
    max_drawdown = float(summary.get("max_drawdown") or 0.0)
    win_rate = float(summary.get("win_rate") or 0.0)
    profit_factor = float(summary.get("profit_factor") or 0.0)
    trade_count = int(summary.get("trade_count") or 0)
    available = max(0.0, initial_equity * 0.8 - _paper_margin_used(paper))
    return (
        "当前权益: "
        f"equity={equity:.2f} USDT, available={available:.2f} USDT, "
        f"unrealized={unrealized:+.2f} USDT, realized={realized:+.2f} USDT, "
        f"return={return_pct * 100:+.2f}%, max_dd={max_drawdown * 100:.2f}%, "
        f"win_rate={win_rate * 100:.2f}%, pf={profit_factor:.4f}, trades={trade_count}, "
        f"open_positions={open_positions}, margin_equity={margin_equity:.2f} USDT"
    )


def _paper_margin_used(paper: PaperTradingLedger) -> float:
    return sum(position.notional * position.remaining_fraction / max(1, int(position.leverage)) for position in paper.positions.values())


def render_symbol_log(
    symbol: str,
    context: EntryChainContext,
    decision_payload: Mapping[str, Any],
    draft_payload: Mapping[str, Any],
    stress: Mapping[str, Any],
    debug: Mapping[str, Any],
) -> list[str]:
    action = str(decision_payload.get("action", "UNKNOWN"))
    state = "draft_ready" if draft_payload.get("approved") else "noop"
    target_pct = float(decision_payload.get("max_symbol_exposure_pct") or 0.0) if action in {"PROBE", "DIRECT"} else 0.0
    leverage = int(decision_payload.get("leverage") or 0)
    kline = debug.get("kline", {})
    warmup = debug.get("warmup", {})
    score_detail = decision_payload.get("score_detail", {})
    points = score_detail.get("points", {})
    scores = score_detail.get("scores", {})
    weights = score_detail.get("weights", {})
    diagnostics = score_detail.get("diagnostics", {})
    reasons = decision_payload.get("reasons", [])
    reason_text = ",".join(str(item) for item in reasons) if reasons else "-"
    hold_reason = "approved_order_draft" if draft_payload.get("approved") else str(draft_payload.get("reason", "waiting_rule_confirmation"))
    return [
        f"[{symbol}] 决策={action} | 状态={state} | 目标占比={target_pct:.2f} | 当前占比=0.00 | 杠杆(请求/实际)={leverage}x/{leverage}x",
        "   K线预热: "
        f"source={warmup.get('source')} ready={warmup.get('ready')} "
        f"15m={warmup.get('15m')} 30m={warmup.get('30m')} 1h={warmup.get('1h')} 4h={warmup.get('4h')} required_15m={warmup.get('required_15m')}",
        "   K线价格(15m): "
        f"open={fmt(kline.get('open'))} | close={fmt(kline.get('close'))} | change={fmt_pct(kline.get('change_pct'))}",
        "   规则上下文: "
        f"side={context.side}, atr_pct={context.atr_pct:.4f}, stop_pct={fmt_pct(context.stop_pct)}, "
        f"long_flags=overext:{int(context.long_overextension_active)}/wick:{int(context.long_upper_wick_risk_active)}/"
        f"chase:{int(context.long_chase_risk_active)}/lowliq:{int(context.long_low_liquidity_session_active)}/cvdweak:{int(context.long_cvd_weak_active)}",
        render_score_detail_line(decision_payload.get("score"), scores, points, weights, diagnostics),
        "   风险检查: "
        f"liquidity_ratio={decision_payload.get('liquidity_ratio')} | stress={stress.get('action')} "
        f"est_loss={fmt_pct(stress.get('estimated_loss_pct'))} | approved={draft_payload.get('approved')}",
        f"   决策原因: {reason_text}",
        f"   HOLD归因: {hold_reason}, lock=-",
    ]


def render_score_detail_line(
    score: Any,
    scores: Mapping[str, Any],
    points: Mapping[str, Any],
    weights: Mapping[str, Any],
    diagnostics: Mapping[str, Any] | None = None,
) -> str:
    if "trend_ema_context" in weights:
        rr_detail = (diagnostics or {}).get("risk_reward_geometry", {})
        rr_suffix = ""
        if rr_detail:
            rr_suffix = (
                f", rr_net={fmt(rr_detail.get('net_tp1_r'))}"
                f", rr_zero={rr_detail.get('rr_zero_reason') or '-'}"
            )
        return (
            "   评分明细: "
            f"score={score} | "
            f"ema={fmt(scores.get('trend_ema_context'))}->{fmt(points.get('trend_ema_context'))}, "
            f"cvd={fmt(scores.get('flow_cvd_confirmation'))}->{fmt(points.get('flow_cvd_confirmation'))}, "
            f"cci={fmt(scores.get('cci_momentum_quality'))}->{fmt(points.get('cci_momentum_quality'))}, "
            f"pa={fmt(scores.get('price_action_structure'))}->{fmt(points.get('price_action_structure'))}, "
            f"fib={fmt(scores.get('fibonacci_location'))}->{fmt(points.get('fibonacci_location'))}, "
            f"rr={fmt(scores.get('risk_reward_geometry'))}->{fmt(points.get('risk_reward_geometry'))}, "
            f"fib_cap={fmt(scores.get('fib_action_cap'))}"
            f"{rr_suffix}"
        )
    return (
        "   评分明细: "
        f"score={score} | "
        f"direction={fmt(scores.get('direction_1h'))}->{fmt(points.get('direction_1h'))}, "
        f"quality={fmt(scores.get('quality_30m'))}->{fmt(points.get('quality_30m'))}, "
        f"trigger={fmt(scores.get('trigger_15m'))}->{fmt(points.get('trigger_15m'))}, "
        f"cvd={fmt(scores.get('cvd_flow'))}->{fmt(points.get('cvd_flow'))}, "
        f"ema50={fmt(scores.get('ema_50_quality'))}->{fmt(points.get('ema_50_quality'))}"
    )


def render_paper_log(symbol: str, events: Sequence[str]) -> list[str]:
    if not events:
        return [f"   PAPER账本: symbol={symbol}, event=NO_CHANGE"]
    return [f"   PAPER账本: symbol={symbol}, event={event}" for event in events]


def render_scout_micro_log(symbol: str, events: Sequence[str]) -> list[str]:
    if not events:
        return []
    return [f"   SCOUT_MICRO账本: symbol={symbol}, event={event}" for event in events]


def render_mirror_ab_log(symbol: str, events: Sequence[str]) -> list[str]:
    if not events:
        return []
    return [f"   MIRROR_AB账本: symbol={symbol}, event={event}" for event in events]


def warmup_summary(
    warmup_state: Mapping[str, Mapping[str, Sequence[BacktestBar]]],
    symbols: Sequence[str],
    required_15m: int,
) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for symbol in symbols:
        histories = warmup_state.get(symbol, {})
        bars_15m = list(histories.get("15m", []))
        summary[symbol] = {
            "15m": len(bars_15m),
            "30m": len(histories.get("30m", [])),
            "1h": len(histories.get("1h", [])),
            "4h": len(histories.get("4h", [])),
            "latest_15m_timestamp": bars_15m[-1].timestamp if bars_15m else None,
            "required_15m": required_15m,
            "ready_15m": len(bars_15m) >= required_15m,
        }
    return summary


def format_warmup_summary(
    warmup_state: Mapping[str, Mapping[str, Sequence[BacktestBar]]],
    symbols: Sequence[str],
    required_15m: int,
) -> str:
    parts = []
    for symbol, item in warmup_summary(warmup_state, symbols, required_15m).items():
        ready = "OK" if item["ready_15m"] else "MISS"
        parts.append(f"{symbol}:15m={item['15m']}/{required_15m},{ready}")
    return "; ".join(parts)


def fmt(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return str(value)


def fmt_pct(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value) * 100:+.2f}%"
    except (TypeError, ValueError):
        return str(value)


def utc_text(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def write_error(output_dir: Path, text: str) -> None:
    log_dir = output_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "errors.log").open("a", encoding="utf-8") as handle:
        handle.write(text)
        handle.write("\n")


if __name__ == "__main__":
    main()
