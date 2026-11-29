"""单日熔断触发时点审计（2026-11-29 评审 F1b）。

## 要回答的唯一问题

"11-27 全天已实现亏损 −106.00，而 `PORTFOLIO_DAILY_LOSS_CIRCUIT_BREAKER`
只在 23:30 记录了 1 次——这是 bug 吗？"

这个脚本不去猜，而是把四组数据按**同一个时钟**对齐后摆出来。

## 时钟：必须用 `recorded_at`，不能用 `timestamp`

这是本脚本的核心，也是最容易搞错的地方：

- `paper_trades.jsonl` 的 `timestamp` 是 **K 线时间**（那根 bar 的**开盘**时刻）；
- `recorded_at` 是这条事件**被写入**的 wall clock，实测 = `timestamp + 900s + ~10s`
  （跑完那根 bar 之后在下一个 15 分钟边界上处理）；
- `decisions.jsonl` / `gate_rejections.jsonl` 的 `timestamp` 是**扫描 wall clock**，
  与 `recorded_at` 同一个时钟。

所以"熔断什么时候应该触发"必须按 `recorded_at` 算。用 K 线时间去比，会系统性早一根
bar，凭空造出"该拦未拦"的假象（本脚本第一版就是这么误判 11-27 的 NEAR 的）。
没有 `recorded_at` 的老行，用 `timestamp` 兜底并在输出里标注 `(kline时钟)`。

## 三套口径

1. **口径 A（代码现用）**：只看 `PAPER_CLOSE` 行，取 `position_realized_pnl or net_pnl`。
   注意 `position_realized_pnl` 是**该仓位累计已实现**（含建仓成本），所以一笔多次减仓的
   仓位会在 CLOSE 那一刻被一次性计入。
2. **口径 B（全成本逐笔）**：`PAPER_CLOSE` + `PAPER_REDUCE` 都算，取
   `net_pnl_full or net_pnl`，每次减仓记在它自己发生的时刻。
   两者**总额**相同（`net_pnl_full` 已按比例摊入建仓成本），差异只在**时点**。
3. **实记录**：`gate_rejections.jsonl` 里 `reasons` 含熔断标记的行。

## 为什么"记录次数"不等于"拦截次数"

`apply_dry_run_decision_controls` 对 `action not in {PROBE, DIRECT}` **立即 return**，
所以"熔断 active 但没有候选入场"的周期**不留任何记录**：

    记录到的熔断次数 <= 熔断真实处于 active 的周期数

把它当成"熔断没工作"会误判。本脚本因此把四个量分开报：熔断武装了多久、
期间有多少候选、多少被拦、多少漏过。

用法：
    python scripts/analysis/daily_circuit_audit.py --months 2026-11
    python scripts/analysis/daily_circuit_audit.py --start 2026-11-22 --end 2026-11-28 --json out.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BREAKER_REASON = "PORTFOLIO_DAILY_LOSS_CIRCUIT_BREAKER"
DEFAULT_LOG_ROOT = "logs"
# 决策周期与事件 wall clock 的匹配容差：同一周期内的事件相隔毫秒级，
# 不同周期相隔 15 分钟。给 60s 足够区分，又不会跨周期串味。
CYCLE_MATCH_TOLERANCE_S = 60


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="单日熔断：应触发 vs 实触发的时点审计")
    parser.add_argument("--log-root", default=DEFAULT_LOG_ROOT)
    parser.add_argument("--months", default="", help="月份过滤，如 2026-11（逗号分隔，可留空）")
    parser.add_argument("--start", default="", help="起始日期 YYYY-MM-DD（含当日，UTC）")
    parser.add_argument("--end", default="", help="结束日期 YYYY-MM-DD（含当日，UTC）")
    parser.add_argument(
        "--limit",
        type=float,
        default=-30.0,
        help="单日亏损熔断阈值（默认 -30，与 portfolio_daily_loss_limit 默认值一致）",
    )
    parser.add_argument("--json", default="", help="额外写一份 JSON 结果")
    return parser.parse_args(argv)


def _day_bounds(raw: str, *, end_of_day: bool) -> int | None:
    text = str(raw or "").strip()
    if not text:
        return None
    stamp = int(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
    return stamp + 86399 if end_of_day else stamp


def _clock(value: object) -> str:
    if value is None:
        return "—"
    return datetime.fromtimestamp(int(value), timezone.utc).strftime("%H:%M:%S")


def iter_day_dirs(log_root: Path, months: Iterable[str], since: int | None, until: int | None) -> list[Path]:
    dirs: list[Path] = []
    if not log_root.exists():
        return dirs
    for path in sorted(log_root.glob("*/*")):
        if not path.is_dir() or not (path / "paper_trades.jsonl").exists():
            continue
        try:
            day = datetime.strptime(path.name, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        stamp = int(day.timestamp())
        if months and not any(marker in path.as_posix() for marker in months):
            continue
        if since is not None and stamp + 86399 < since:
            continue
        if until is not None and stamp > until:
            continue
        dirs.append(path)
    return dirs


def _load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _dedupe(rows: Iterable[Mapping[str, object]]) -> list[Mapping[str, object]]:
    """同一批事件可能被按日切片复制，用内容指纹去重。"""
    seen: dict[tuple, Mapping[str, object]] = {}
    for row in rows:
        key = (
            row.get("symbol"),
            row.get("event"),
            row.get("timestamp"),
            row.get("net_pnl"),
            row.get("position_realized_pnl"),
            row.get("remaining_fraction"),
            row.get("notional"),
        )
        seen[key] = row
    return sorted(seen.values(), key=lambda r: event_clock(r))


def event_clock(row: Mapping[str, object]) -> int:
    """事件的 wall clock：优先 `recorded_at`，缺失则退回 K 线 `timestamp`。

    两者差一根 bar（900s），混用会让"应触发时刻"整体早一根 bar——这是本脚本
    第一版把 11-27 的 NEAR 误判为"该拦未拦"的原因。
    """
    recorded = row.get("recorded_at")
    if recorded is not None:
        try:
            return int(recorded)
        except (TypeError, ValueError):
            pass
    try:
        return int(row.get("timestamp") or 0)
    except (TypeError, ValueError):
        return 0


def has_recorded_at(rows: Sequence[Mapping[str, object]]) -> bool:
    return any(row.get("recorded_at") is not None for row in rows)


def day_realized_path(
    trades: Sequence[Mapping[str, object]],
    *,
    metric: str,
) -> list[tuple[int, float, str, str, float]]:
    """该日逐笔累计路径 `[(clock, cumulative, symbol, event, row_pnl), ...]`。

    - `metric="close_only_prp"`（口径 A，代码现用）：只取 PAPER_CLOSE，
      值取 `position_realized_pnl or net_pnl`；
    - `metric="full_cost_all"`（口径 B）：CLOSE + REDUCE 都取，
      值取 `net_pnl_full or net_pnl`。
    """
    path: list[tuple[int, float, str, str, float]] = []
    cumulative = 0.0
    for row in trades:
        event = str(row.get("event") or "")
        if event not in {"PAPER_CLOSE", "PAPER_REDUCE"}:
            continue
        if metric == "close_only_prp":
            if event != "PAPER_CLOSE":
                continue
            value = float(row.get("position_realized_pnl") or row.get("net_pnl") or 0.0)
        else:
            value = float(row.get("net_pnl_full") or row.get("net_pnl") or 0.0)
        cumulative += value
        path.append((event_clock(row), cumulative, str(row.get("symbol") or ""), event, value))
    return path


def first_crossing(path: Sequence[tuple[int, float, str, str, float]], limit: float) -> tuple[int | None, float]:
    for clock, cumulative, _symbol, _event, _value in path:
        if cumulative <= limit:
            return clock, cumulative
    return None, path[-1][1] if path else 0.0


def latest_cumulative(path: Sequence[tuple[int, float, str, str, float]]) -> float:
    return path[-1][1] if path else 0.0


def cycle_symbol_order(decisions: Sequence[Mapping[str, object]]) -> dict[int, list[str]]:
    """按 timestamp 分组，保持文件内顺序（= 标的循环顺序）。"""
    order: dict[int, list[str]] = {}
    for row in decisions:
        order.setdefault(int(row.get("timestamp") or 0), []).append(str(row.get("symbol") or ""))
    return order


def cycle_for(clock: int, cycles: Sequence[int]) -> int | None:
    """把事件 wall clock 映射到它所属的决策周期（同一周期内相差毫秒级）。"""
    best = None
    for candidate in cycles:
        if abs(candidate - clock) <= CYCLE_MATCH_TOLERANCE_S:
            if best is None or abs(candidate - clock) < abs(best - clock):
                best = candidate
    return best


def audit_day(day_dir: Path, *, limit: float) -> dict:
    raw_trades = _load_jsonl(day_dir / "paper_trades.jsonl")
    trades = _dedupe(raw_trades)
    decisions = _load_jsonl(day_dir / "decisions.jsonl")
    rejections = _load_jsonl(day_dir / "gate_rejections.jsonl")

    path_a = day_realized_path(trades, metric="close_only_prp")
    path_b = day_realized_path(trades, metric="full_cost_all")
    first_a, _ = first_crossing(path_a, limit)
    first_b, _ = first_crossing(path_b, limit)

    blocked_rows = [row for row in rejections if BREAKER_REASON in str(row.get("reasons") or "")]
    breaker_cycles = sorted({int(row.get("timestamp") or 0) for row in blocked_rows})

    order = cycle_symbol_order(decisions)
    cycles = sorted(order)

    reference = first_a if first_a is not None else first_b
    # 熔断 "武装" 的周期数：首次触发之后（wall clock）还有多少个决策周期。
    armed_cycles = [c for c in cycles if reference is not None and c > reference]
    # 首次触发之后出现的候选入场（decisions 里 PROBE/DIRECT）
    candidates_after = [
        (int(row.get("timestamp") or 0), str(row.get("symbol") or ""), str(row.get("action") or ""))
        for row in decisions
        if reference is not None
        and int(row.get("timestamp") or 0) > reference
        and str(row.get("action") or "") in {"PROBE", "DIRECT"}
    ]
    # 首次触发之后**被熔断拦下**的候选数（来自 gate_rejections）。
    # 注意：绿色通道（q1_trend_launch）的候选在 `apply_dry_run_decision_controls`
    # 里被降级成 WATCH 之后才写 decisions.jsonl，因此它们**不会**出现在
    # decisions 的 PROBE/DIRECT 里，只能从 gate_rejections 数出来。
    # 这就是"候选(decisions)=0 但有 17 行被拦"不是矛盾的原因。
    blocked_after = [
        int(row.get("timestamp") or 0)
        for row in blocked_rows
        if reference is not None and int(row.get("timestamp") or 0) > reference
    ]
    # 首次触发之后仍实际开出的仓 —— 这些才是"该拦未拦"
    slipped: list[dict] = []
    if reference is not None:
        for row in trades:
            if str(row.get("event") or "") != "PAPER_OPEN":
                continue
            if event_clock(row) <= reference:
                continue
            symbol = str(row.get("symbol") or "")
            cycle_ts = cycle_for(event_clock(row), cycles)
            seq = order.get(cycle_ts or -1, [])
            slipped.append(
                {
                    "symbol": symbol,
                    "open_clock": event_clock(row),
                    "decision_cycle": cycle_ts,
                    "index_in_cycle": seq.index(symbol) if symbol in seq else None,
                    "cycle_size": len(seq) or None,
                    "experiment_id": row.get("experiment_id"),
                }
            )

    # 首次触发所在周期的序号信息：用于判断"同周期先判后平"是否可能造成漏拦
    crossing_symbol_index = None
    crossing_cycle_size = None
    crossing_symbol = None
    if first_a is not None:
        for clock, _cum, symbol, _event, _value in path_a:
            if clock == first_a:
                crossing_symbol = symbol
                cycle_ts = cycle_for(clock, cycles)
                seq = order.get(cycle_ts or -1, [])
                crossing_symbol_index = seq.index(symbol) if symbol in seq else None
                crossing_cycle_size = len(seq) or None
                break

    return {
        "date": day_dir.name,
        "limit": limit,
        "uses_recorded_at": has_recorded_at(trades),
        "first_crossing_close_only_prp": first_a,
        "first_crossing_full_cost_all": first_b,
        "first_recorded_breaker": breaker_cycles[0] if breaker_cycles else None,
        "recorded_breaker_rows": len(blocked_rows),
        "recorded_breaker_cycles": len(breaker_cycles),
        "day_final_close_only_prp": latest_cumulative(path_a),
        "day_final_full_cost_all": latest_cumulative(path_b),
        "cycles": len(cycles),
        "armed_cycles": len(armed_cycles),
        "candidates_probe_direct": sum(
            1 for row in decisions if str(row.get("action") or "") in {"PROBE", "DIRECT"}
        ),
        "candidates_after_crossing": len(candidates_after),
        "blocked_after_crossing": len(blocked_after),
        "slipped_entries": slipped,
        "crossing_symbol": crossing_symbol,
        "crossing_symbol_index_in_cycle": crossing_symbol_index,
        "crossing_cycle_size": crossing_cycle_size,
        "breaker_cycles_clock": breaker_cycles,
    }


def _gap(later: int | None, earlier: int | None) -> int | None:
    if later is None or earlier is None:
        return None
    return int((int(later) - int(earlier)) // 60)


def render(results: Sequence[Mapping[str, object]], *, limit: float) -> str:
    lines = [
        f"单日熔断触发时点审计（阈值 {limit}，时钟 = recorded_at wall clock）",
        "口径 A = PAPER_CLOSE only + position_realized_pnl（代码现用）",
        "口径 B = PAPER_CLOSE + PAPER_REDUCE + net_pnl_full（全成本逐笔）",
        "",
    ]
    head = (
        f"{'date':>12} {'A应触发':>9} {'B应触发':>9} {'实记录':>9} {'差(分)':>7} "
        f"{'A终值':>9} {'B终值':>9} {'武装周期':>8} {'候选':>5} {'被拦':>5} {'漏过':>5}"
    )
    lines.append(head)
    lines.append("-" * len(head))
    for row in results:
        gap = _gap(row["first_recorded_breaker"], row["first_crossing_close_only_prp"])
        lines.append(
            f"{row['date']:>12} {_clock(row['first_crossing_close_only_prp']):>9} "
            f"{_clock(row['first_crossing_full_cost_all']):>9} {_clock(row['first_recorded_breaker']):>9} "
            f"{(gap if gap is not None else '—'):>7} "
            f"{row['day_final_close_only_prp']:>9.2f} {row['day_final_full_cost_all']:>9.2f} "
            f"{row['armed_cycles']:>8} {row['candidates_after_crossing']:>5} "
            f"{row['blocked_after_crossing']:>5} {len(row['slipped_entries']):>5}"
        )
    lines.append("")
    lines.append("'武装周期' = 首次触发之后仍存在的决策周期数（熔断 active 但无候选时不写日志）")
    lines.append("'候选' = 触发后 decisions 里的 PROBE/DIRECT；'被拦' = 触发后 gate_rejections 里的熔断行")
    lines.append("'候选' 可能小于 '被拦'：绿色通道候选被降级后才写入 decisions，只能从 gate_rejections 数出来")

    detail = [r for r in results if r["first_crossing_close_only_prp"] is not None or r["first_recorded_breaker"] is not None]
    if not detail:
        lines.append("")
        lines.append("窗口内没有任何一天触及阈值，也无任何熔断记录。")
        return "\n".join(lines)

    for row in detail:
        gap = _gap(row["first_recorded_breaker"], row["first_crossing_close_only_prp"])
        lines.append("")
        lines.append("=" * 72)
        lines.append(f"[{row['date']}] 阈值 {row['limit']}  时钟={'recorded_at' if row['uses_recorded_at'] else 'kline timestamp(兜底)'}")
        lines.append(
            f"  应触发（口径A） : {_clock(row['first_crossing_close_only_prp'])}"
            f"   当日终值 {row['day_final_close_only_prp']:.2f}"
        )
        lines.append(
            f"  应触发（口径B） : {_clock(row['first_crossing_full_cost_all'])}"
            f"   当日终值 {row['day_final_full_cost_all']:.2f}"
        )
        lines.append(
            f"  实记录首触发    : {_clock(row['first_recorded_breaker'])}"
            f"（{row['recorded_breaker_rows']} 行 / {row['recorded_breaker_cycles']} 个周期）"
        )
        lines.append(f"  时点差          : {gap if gap is not None else '—'} 分钟")
        lines.append(
            f"  决策周期 {row['cycles']}；触发后仍武装 {row['armed_cycles']} 个周期；"
            f"触发后候选入场 {row['candidates_after_crossing']}（被拦 {row['blocked_after_crossing']}）"
        )
        if row["crossing_symbol"]:
            lines.append(
                f"  首次触发那笔平仓: {row['crossing_symbol']}"
                f"（所在周期内序号 {row['crossing_symbol_index_in_cycle']}"
                f"/{row['crossing_cycle_size']}）"
            )
        if row["slipped_entries"]:
            lines.append("  ** 触发后仍开出（该拦未拦）：")
            for item in row["slipped_entries"]:
                lines.append(
                    f"    {_clock(item['open_clock'])} {item['symbol']:>10} "
                    f"决策周期={_clock(item['decision_cycle'])} "
                    f"周期内序号={item['index_in_cycle']}/{item['cycle_size']} "
                    f"{item['experiment_id'] or 'MAIN'}"
                )
        else:
            lines.append("  触发后仍开出（该拦未拦）：**0 笔**")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    log_root = Path(args.log_root)
    if not log_root.is_absolute():
        log_root = ROOT / log_root
    months = tuple(item.strip() for item in str(args.months or "").split(",") if item.strip())
    since = _day_bounds(args.start, end_of_day=False)
    until = _day_bounds(args.end, end_of_day=True)
    day_dirs = iter_day_dirs(log_root, months, since, until)
    if not day_dirs:
        print(f"没有找到含 paper_trades.jsonl 的日期目录（log_root={log_root}）")
        return 0
    results = [audit_day(day_dir, limit=args.limit) for day_dir in day_dirs]
    print(render(results, limit=args.limit))

    if args.json:
        target = Path(args.json)
        if not target.is_absolute():
            target = ROOT / target
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "limit": args.limit,
            "filters": {"log_root": str(log_root), "months": args.months, "start": args.start, "end": args.end},
            "days": list(results),
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nJSON 已写入 {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
