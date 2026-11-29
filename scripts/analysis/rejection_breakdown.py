"""拒单原因分解（2026-11-29 评审 F3）。

## 这个脚本存在的唯一理由

`gate_rejections.jsonl` 的 `primary_reason` 恒等于 `reasons[0]`，而 `reasons[0]` 永远是
评分架构的出处说明（`resolve_architecture` 总是先 append 权重来源标记）。结果是：

    11-22~11-28 共 16771 条拒单
      primary_reason  100% == "FIB_PA_ARCHITECTURE_WEIGHTS"
      reasons         100% 是多标签

也就是说"为什么被拒"的信息一直存在，只是被一个恒定值盖住了。本脚本把这个盖子掀开：
同时给出**旧口径**（`primary_reason`）与**新口径**（`primary_reason_v2` / `reason_tags`）
的分布，让"旧口径有多少信息量"变成一个可以直接读的数，而不是一句断言。

## 必须能直接跑历史日志

旧行没有 `reason_tags` / `primary_reason_v2` 两个字段。本脚本**不要求迁移历史数据**：
缺字段时用 `src.observability.decision_audit.reason_tags` 从 `reasons` 现算，
保证新旧行在同一张表里可比。

## 用法

    # 全部月份
    python scripts/analysis/rejection_breakdown.py

    # 只看 2026-11（也接受 "11" 这种短写，或 "2026-10,2026-11"）
    python scripts/analysis/rejection_breakdown.py --months 2026-11 --top 10

    # 只看某个标的
    python scripts/analysis/rejection_breakdown.py --months 2026-11 --symbol BNBUSDT

    # 输出 JSON（便于被别的报告引用）
    python scripts/analysis/rejection_breakdown.py --months 2026-11 --json reports/analysis/rejection_breakdown_202611.json

注意：`reason_tags` 是**多标签**，所以"标签级占比"之和会大于 100%；两套口径的百分比
分母都是**拒单条数**（每条拒单算 1），不是标签总数。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.observability.decision_audit import (  # noqa: E402
    is_architecture_marker,
    primary_reason_v2,
    reason_tags,
    split_reasons,
)

DEFAULT_LOG_ROOT = "logs"
DEFAULT_TOP = 15


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="按 primary_reason_v2 / reason_tags 分解拒单原因")
    parser.add_argument("--log-root", default=DEFAULT_LOG_ROOT, help="日志根目录（默认 logs）")
    parser.add_argument(
        "--months",
        default="",
        help="月份过滤，逗号分隔。接受 '2026-11' / '11' / '2026-11-22' 三种粒度，空 = 全部",
    )
    parser.add_argument("--symbol", default="", help="标的过滤（大小写不敏感，支持逗号分隔多个）")
    parser.add_argument(
        "--start",
        default="",
        help="起始日期（YYYY-MM-DD，含当日；UTC）。窗口分析与 --months 可叠加",
    )
    parser.add_argument(
        "--end",
        default="",
        help="结束日期（YYYY-MM-DD，**含当日**；UTC）。传 2026-11-28 会包含 11-28 全天",
    )
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help=f"每张表取前 N（默认 {DEFAULT_TOP}）")
    parser.add_argument("--json", default="", help="把结果额外写成 JSON 文件")
    return parser.parse_args(argv)


def resolve_month_filter(raw: str) -> tuple[str, ...]:
    """把 --months 归一化成可直接做前缀匹配的字符串元组。

    - `2026-11` → `2026-11`
    - `11`      → `-11`   （匹配 `logs/2026-11` 这种目录名；不做跨年猜测）
    - `2026-11-22` → `2026-11-22`（支持到日粒度）
    """
    items = [item.strip() for item in str(raw or "").split(",") if item.strip()]
    normalized: list[str] = []
    for item in items:
        if len(item) == 2 and item.isdigit():
            normalized.append(f"-{item}")
        else:
            normalized.append(item)
    return tuple(normalized)


def resolve_symbol_filter(raw: str) -> frozenset[str]:
    return frozenset(item.strip().upper() for item in str(raw or "").split(",") if item.strip())


def _day_bounds(raw: str, *, end_of_day: bool) -> int | None:
    """把 `YYYY-MM-DD` 解析成 UTC epoch 秒；空串返回 None。

    `--end` 取当日 23:59:59，这样"到 11-28"不会把 11-28 一整天漏掉——这是窗口统计
    最常踩的边界坑。
    """

    text = str(raw or "").strip()
    if not text:
        return None
    parsed = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    stamp = int(parsed.timestamp())
    return stamp + 86399 if end_of_day else stamp


def iter_rejection_files(log_root: Path, months: Iterable[str]) -> list[Path]:
    """按 `logs/<YYYY-MM>/<YYYY-MM-DD>/gate_rejections.jsonl` 的布局收集文件。

    兼容更深的日期目录（`logs/2026-11/2026-11-22/...`）以及扁平布局
    （`logs/2026-11B/gate_rejections.jsonl`，10 月 B 批就是这种）。
    """
    if not log_root.exists():
        return []
    files: list[Path] = []
    for path in sorted(log_root.glob("**/gate_rejections.jsonl")):
        relative = path.relative_to(log_root).as_posix()
        if months and not any(marker in relative for marker in months):
            continue
        files.append(path)
    return files


def load_rows(
    files: Iterable[Path],
    symbols: frozenset[str],
    *,
    since_ts: int | None = None,
    until_ts: int | None = None,
) -> list[dict]:
    rows: list[dict] = []
    for path in files:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                # 坏行不该让整份统计静默少一截；计数进 `malformed`，在输出里显式报出。
                rows.append({"__malformed__": True, "raw": line[:200]})
                continue
            if symbols and str(row.get("symbol") or "").strip().upper() not in symbols:
                continue
            if since_ts is not None or until_ts is not None:
                try:
                    stamp = int(row.get("timestamp") or 0)
                except (TypeError, ValueError):
                    stamp = 0
                if since_ts is not None and stamp < since_ts:
                    continue
                if until_ts is not None and stamp > until_ts:
                    continue
            rows.append(row)
    return rows


def row_reason_tags(row: Mapping[str, object]) -> list[str]:
    """优先读已落盘的新字段；旧行（无该字段）从 `reasons` 现算。

    注意顺序：先看 `reason_tags` 是否**存在且是 list**，而不是"非空"——空列表是
    合法值（所有 reason 都是架构标记时），不能因此回退去重算。
    """
    stored = row.get("reason_tags")
    if isinstance(stored, list):
        return [str(item).strip() for item in stored if str(item).strip()]
    return reason_tags(row.get("reasons"))


def row_primary_v2(row: Mapping[str, object]) -> str | None:
    if "primary_reason_v2" in row:
        value = row.get("primary_reason_v2")
        return str(value) if value else None
    tags = row_reason_tags(row)
    return tags[0] if tags else None


def distribution(counter: Counter, total: int, top: int) -> list[dict]:
    return [
        {
            "key": key,
            "count": count,
            "pct": round(count / total * 100.0, 2) if total else 0.0,
        }
        for key, count in counter.most_common(top)
    ]


def analyze(rows: Sequence[Mapping[str, object]]) -> dict:
    valid = [row for row in rows if not row.get("__malformed__")]
    malformed = len(rows) - len(valid)
    total = len(valid)

    primary_legacy: Counter = Counter()
    primary_v2_counter: Counter = Counter()
    tag_counter: Counter = Counter()
    tag_count_per_row: Counter = Counter()
    multi_label_rows = 0
    hidden_rows = 0  # primary_reason != primary_reason_v2 → 旧字段没说到真正的首因
    arch_only_rows = 0
    timestamps: list[int] = []

    for row in valid:
        reasons = split_reasons(row.get("reasons"))
        tags = row_reason_tags(row)
        legacy = str(row.get("primary_reason") or "")
        v2 = row_primary_v2(row)

        primary_legacy[legacy] += 1
        primary_v2_counter[v2 or "<无标签>"] += 1
        for tag in tags:
            tag_counter[tag] += 1
        tag_count_per_row[len(tags)] += 1
        if len(reasons) > 1:
            multi_label_rows += 1
        if (legacy or None) != (v2 or None):
            hidden_rows += 1
        if not tags:
            arch_only_rows += 1
        try:
            timestamps.append(int(row.get("timestamp") or 0))
        except (TypeError, ValueError):
            pass

    architecture_marker_rows = sum(
        1
        for row in valid
        if any(is_architecture_marker(tag) for tag in split_reasons(row.get("reasons")))
    )

    return {
        "rows": total,
        "malformed_rows": malformed,
        "timestamp_range": (
            [min(timestamps), max(timestamps)] if timestamps else None
        ),
        "primary_reason_legacy": distribution(primary_legacy, total, max(1, len(primary_legacy))),
        "primary_reason_v2": distribution(primary_v2_counter, total, max(1, len(primary_v2_counter))),
        "reason_tags": distribution(tag_counter, total, max(1, len(tag_counter))),
        "stats": {
            "multi_label_rows": multi_label_rows,
            "multi_label_pct": round(multi_label_rows / total * 100.0, 2) if total else 0.0,
            "rows_with_architecture_marker": architecture_marker_rows,
            "rows_with_architecture_marker_pct": round(architecture_marker_rows / total * 100.0, 2) if total else 0.0,
            "primary_reason_covered_rows": hidden_rows,
            "primary_reason_covered_pct": round(hidden_rows / total * 100.0, 2) if total else 0.0,
            "architecture_only_rows": arch_only_rows,
            "distinct_tags": len(tag_counter),
            "tags_per_row": dict(sorted(tag_count_per_row.items())),
        },
    }


def _table(title: str, rows: Sequence[Mapping[str, object]], total: int) -> str:
    lines = [title, "-" * len(title)]
    if not rows:
        lines.append("  (无数据)")
        return "\n".join(lines)
    width = max(len(str(row["key"])) for row in rows)
    for row in rows:
        lines.append(f"  {str(row['key']).ljust(width)}  {row['count']:>7}  {row['pct']:>6.2f}%  {row['count']}/{total}")
    return "\n".join(lines)


def render(result: Mapping[str, object], *, top: int, file_count: int, months: str, symbol: str) -> str:
    total = int(result["rows"])
    stats = result["stats"]
    lines = [
        "拒单原因分解（F3）",
        f"  文件数        : {file_count}",
        f"  拒单条数      : {total}",
        f"  坏行          : {result['malformed_rows']}",
        f"  月份过滤      : {months or '<全部>'}",
        f"  标的过滤      : {symbol or '<全部>'}",
    ]
    rng = result.get("timestamp_range")
    if rng:
        lines.append(f"  timestamp 范围: {rng[0]} .. {rng[1]}")
    lines.extend(
        [
            f"  多标签行      : {stats['multi_label_rows']} ({stats['multi_label_pct']}%)",
            f"  含架构标记的行: {stats['rows_with_architecture_marker']} ({stats['rows_with_architecture_marker_pct']}%)",
            f"  旧 primary_reason 与 v2 不一致的行: {stats['primary_reason_covered_rows']} "
            f"({stats['primary_reason_covered_pct']}%) ← 这部分信息旧字段完全没说到",
            f"  去重后标签种类: {stats['distinct_tags']}",
        ]
    )
    body = [
        _table(
            f"[1] 旧口径 primary_reason（Top {top}）",
            result["primary_reason_legacy"][:top],
            total,
        ),
        _table(
            f"[2] 新口径 primary_reason_v2（Top {top}）",
            result["primary_reason_v2"][:top],
            total,
        ),
        _table(
            f"[3] 标签级 reason_tags（Top {top}，多标签，占比之和 > 100%）",
            result["reason_tags"][:top],
            total,
        ),
    ]
    return "\n".join(lines) + "\n\n" + "\n\n".join(body)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    log_root = Path(args.log_root)
    if not log_root.is_absolute():
        log_root = ROOT / log_root
    months = resolve_month_filter(args.months)
    symbols = resolve_symbol_filter(args.symbol)
    since_ts = _day_bounds(args.start, end_of_day=False)
    until_ts = _day_bounds(args.end, end_of_day=True)
    files = iter_rejection_files(log_root, months)
    rows = load_rows(files, symbols, since_ts=since_ts, until_ts=until_ts)
    result = analyze(rows)
    result["filters"] = {
        "log_root": str(log_root),
        "months": args.months,
        "symbol": args.symbol,
        "start": args.start,
        "end": args.end,
        "files": [str(path) for path in files],
    }
    print(
        render(
            result,
            top=max(1, args.top),
            file_count=len(files),
            months=args.months or f"{args.start}..{args.end}",
            symbol=args.symbol,
        )
    )

    payload = dict(result)
    payload["primary_reason_legacy"] = result["primary_reason_legacy"][: max(1, args.top)]
    payload["primary_reason_v2"] = result["primary_reason_v2"][: max(1, args.top)]
    payload["reason_tags"] = result["reason_tags"][: max(1, args.top)]
    payload["filters"]["files"] = len(files)
    if args.json:
        target = Path(args.json)
        if not target.is_absolute():
            target = ROOT / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nJSON 已写入 {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
