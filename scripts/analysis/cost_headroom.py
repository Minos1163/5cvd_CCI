#!/usr/bin/env python
"""F2 成本余量闸门（``cost_headroom``）：单笔期望 ÷ 单笔往返成本。

为什么需要它（2026-12-12 外部评审 EigenFlux Agent `378736581512527872`）：
``cost_headroom = 单笔期望 ÷ 单笔往返成本 ≤ 1`` 时，实盘准入结论直接作废——
换句话说，"赚的那点钱还没覆盖一次往返手续费与滑点"。这个比值必须写进报告，
而且**不许把"算不出来"（UNKNOWN）当成"通过"（PASS）**。

口径
----
- 分子：``|expectancy_per_trade|`` = |窗口内已平仓持仓的 net_pnl_full 均值|（USDT/笔）。
  用**绝对值**：负期望同样是"没有余量"，取绝对值后与成本比较才有同一个尺度。
- 分母：``round_trip_cost_per_trade`` = 窗口内双边成本合计 ÷ 笔数，
  双边 = ``entry_cost + fee + slippage``（建仓 + 出场两侧）。
- 区间：``stat_tools.block_bootstrap``，按 ``symbol|utc_day`` 分块。本项目同标的
  同一天的持仓共享行情与当日预算，逐笔独立重抽会把区间算窄。

四态判定（顺序即优先级，见 `classify_cost_headroom`）
-----------------------------------------------------
1. 分母缺失 / ≤ 0 / 无样本 → ``UNKNOWN``（算不出来 ≠ 通过）；
2. ``cost_headroom < 1.0`` → ``NO_EDGE_OR_COST_BOUND``（点估计本身已证伪）；
3. 期望 95% 区间跨 0（或块数 < 2 无法给区间）→ ``NOT_ESTABLISHED``（点估计看着够，
   但证据不足；同样不是 PASS）；
4. 否则 → ``PASS``。

第 2 条排在 3 前面的理由：12-05 窗口 headroom ≈ 0.006，它的期望区间同时跨 0。
若先判"跨 0"，结论会被写成 NOT_ESTABLISHED（"证据不足"），而真实含义是
**"就算按最有利的点估计也不够付成本"**——后者是更强的否定，必须优先报出来。

只读 ``logs/``，不写运行时状态；本模块**不参与任何生产判定**。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import statistics as st
from typing import Any, Iterable, Mapping, Sequence

try:  # 作为包导入（pytest / 从仓库根 import）
    from scripts.analysis.stat_tools import (
        WINDOW_11_29_START_TS,
        WINDOW_12_05_START_TS,
        WINDOW_12_12_START_TS,
        block_bootstrap,
        ledger_legs_from_logs,
        select_window_legs,
    )
except ImportError:  # 直接 `python scripts/analysis/cost_headroom.py`（sys.path[0] 是脚本目录）
    from stat_tools import (  # type: ignore[no-redef]
        WINDOW_11_29_START_TS,
        WINDOW_12_05_START_TS,
        WINDOW_12_12_START_TS,
        block_bootstrap,
        ledger_legs_from_logs,
        select_window_legs,
    )

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: 判定阈值。1.0 = "期望刚好覆盖一次往返成本"。
COST_HEADROOM_MIN = 1.0

UNKNOWN = "UNKNOWN"
NO_EDGE_OR_COST_BOUND = "NO_EDGE_OR_COST_BOUND"
NOT_ESTABLISHED = "NOT_ESTABLISHED"
PASS = "PASS"
STATUSES = frozenset({UNKNOWN, NO_EDGE_OR_COST_BOUND, NOT_ESTABLISHED, PASS})

#: 只允许 PASS 这一种状态被下游当作"通过"。任何其余状态（含 UNKNOWN）都不算通过。
PASSING_STATUS = PASS

UTC = dt.timezone.utc


def classify_cost_headroom(
    *,
    expectancy_point: float | None,
    ci_low: float | None,
    ci_high: float | None,
    cost_per_trade: float | None,
    n_positions: int,
    n_blocks: int,
    min_headroom: float = COST_HEADROOM_MIN,
) -> dict[str, Any]:
    """四态判定的**纯函数**（不读数据、不重抽样），便于用构造样本逐条验边界。

    返回 ``{"status", "status_reason", "cost_headroom", "passes"}``；
    ``passes`` 严格等于 ``status == "PASS"``，UNKNOWN 永远不会是 True。
    """
    def _unknown(reason: str) -> dict[str, Any]:
        return {"status": UNKNOWN, "status_reason": reason, "cost_headroom": None, "passes": False}

    if n_positions <= 0:
        return _unknown("无已平仓持仓：没有期望可算")
    if cost_per_trade is None or not isinstance(cost_per_trade, (int, float)) or cost_per_trade <= 0.0:
        return _unknown(f"往返成本分母缺失或为 0（cost_per_trade={cost_per_trade!r}）")
    if expectancy_point is None or expectancy_point != expectancy_point:  # nan
        return _unknown("单笔期望无定义（nan）")

    headroom = abs(float(expectancy_point)) / float(cost_per_trade)
    if headroom < min_headroom:
        return {
            "status": NO_EDGE_OR_COST_BOUND,
            "status_reason": (
                f"|expectancy|/cost={headroom:.4f} < {min_headroom}：期望不足以覆盖一次往返成本，"
                "实盘准入结论作废"
            ),
            "cost_headroom": headroom,
            "passes": False,
        }
    crosses_zero = (
        ci_low is None
        or ci_high is None
        or n_blocks < 2
        or (float(ci_low) <= 0.0 <= float(ci_high))
    )
    if crosses_zero:
        reason = (
            "块数 < 2，无法给 95% 区间"
            if n_blocks < 2
            else f"期望 95% 区间 [{ci_low}, {ci_high}] 跨 0"
        )
        return {
            "status": NOT_ESTABLISHED,
            "status_reason": f"{reason}：点估计 headroom={headroom:.4f} 但证据不足",
            "cost_headroom": headroom,
            "passes": False,
        }
    return {
        "status": PASS,
        "status_reason": (
            f"headroom={headroom:.4f} ≥ {min_headroom}，且期望 95% 区间 [{ci_low}, {ci_high}] 不跨 0"
        ),
        "cost_headroom": headroom,
        "passes": True,
    }


def position_metrics(legs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把账本行按持仓聚合成"每笔一行"：净额、双边成本、分块键。

    只对**已平仓**持仓计算（有 PAPER_CLOSE 行）——未平仓持仓的浮盈浮亏不属于
    "已实现期望"，混进来会让分子随窗口末端的行情漂移。
    """
    grouped: dict[str, dict[str, Any]] = collections.OrderedDict()
    for leg in legs:
        pid = str(leg.get("position_id") or "")
        if not pid:
            continue
        row = grouped.setdefault(
            pid,
            {
                "position_id": pid,
                "symbol": str(leg.get("symbol") or ""),
                "entry_time": leg.get("entry_time"),
                "net": 0.0,
                "cost": 0.0,
                "cost_missing": False,
                "closed": False,
            },
        )
        if leg.get("event") == "PAPER_CLOSE":
            row["closed"] = True
        if row["entry_time"] is None and leg.get("entry_time") is not None:
            row["entry_time"] = leg.get("entry_time")
        row["net"] += float(leg.get("net_pnl_full") or 0.0)
        missing = any(leg.get(key) is None for key in ("entry_cost", "fee", "slippage"))
        row["cost_missing"] = row["cost_missing"] or missing
        row["cost"] += sum(float(leg.get(key) or 0.0) for key in ("entry_cost", "fee", "slippage"))
    out = []
    for row in grouped.values():
        if not row["closed"]:
            continue
        entry_time = row["entry_time"]
        day = (
            dt.datetime.fromtimestamp(int(entry_time), UTC).strftime("%Y-%m-%d")
            if entry_time is not None
            else "unknown"
        )
        row["block_id"] = f"{row['symbol']}|{day}"
        out.append(row)
    return out


def cost_headroom(
    positions: Sequence[Mapping[str, Any]],
    *,
    n_boot: int = 2000,
    seed: int = 42,
    alpha: float = 0.05,
    min_headroom: float = COST_HEADROOM_MIN,
) -> dict[str, Any]:
    """核心计算：期望 + 分块自助区间 + 往返成本分母 → 四态判定。

    分母缺失时**不抛错**、不按 0 处理，而是给出 ``UNKNOWN``：这是"算不出来"，
    与"没有余量"（NO_EDGE_OR_COST_BOUND）是两回事，报告里必须能区分。
    """
    rows = list(positions)
    n_positions = len(rows)
    nets = [float(row["net"]) for row in rows]
    total_cost = sum(float(row["cost"]) for row in rows)
    cost_missing = any(bool(row.get("cost_missing")) for row in rows)
    cost_per_trade = None if (cost_missing or n_positions == 0) else total_cost / n_positions

    block_ids = [str(row.get("block_id") or "unknown") for row in rows]
    boot = (
        block_bootstrap(nets, block_ids, n_boot=n_boot, seed=seed, alpha=alpha)
        if n_positions
        else {"n": 0, "n_blocks": 0, "n_boot": 0, "mean": {"point": float("nan"), "ci_low": None, "ci_high": None}}
    )
    expectancy_point = boot["mean"]["point"]
    verdict = classify_cost_headroom(
        expectancy_point=expectancy_point,
        ci_low=boot["mean"]["ci_low"],
        ci_high=boot["mean"]["ci_high"],
        cost_per_trade=cost_per_trade,
        n_positions=n_positions,
        n_blocks=int(boot.get("n_blocks") or 0),
        min_headroom=min_headroom,
    )
    assert verdict["status"] in STATUSES
    return {
        "status": verdict["status"],
        "status_reason": verdict["status_reason"],
        "passes": verdict["passes"],
        "cost_headroom": verdict["cost_headroom"],
        "expectancy_per_trade": {
            "point": None if expectancy_point != expectancy_point else expectancy_point,
            "ci_low": boot["mean"]["ci_low"],
            "ci_high": boot["mean"]["ci_high"],
            "n_positions": n_positions,
            "n_blocks": int(boot.get("n_blocks") or 0),
            "n_boot": int(boot.get("n_boot") or 0),
            "alpha": alpha,
            "block_key": "symbol|utc_day",
        },
        "round_trip_cost_per_trade": cost_per_trade,
        "cost_basis": {
            "total_two_sided": total_cost,
            "n_positions": n_positions,
            "denominator_missing": bool(cost_missing),
            "components": ["entry_cost", "fee", "slippage"],
        },
        "threshold": min_headroom,
    }


def window_cost_headroom(
    window: str,
    *,
    root: str = ROOT,
    n_boot: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """按窗口名（``12-05`` / ``11-29``）读日志、切窗口、算 headroom。"""
    import glob as _glob

    dirs = [
        d
        for d in sorted(_glob.glob(os.path.join(root, "logs", "2026-11", "2026-11-*")))
        if os.path.basename(d) >= "2026-11-28"
    ] + sorted(_glob.glob(os.path.join(root, "logs", "2026-12", "2026-12-*")))
    legs, ledger_stats = ledger_legs_from_logs(dirs)
    if window == "12-05":
        picked = select_window_legs(
            legs, entry_start_ts=WINDOW_12_05_START_TS, entry_end_ts=WINDOW_12_12_START_TS
        )
        start_ts, end_ts = WINDOW_12_05_START_TS, WINDOW_12_12_START_TS
    elif window == "12-12":
        picked = select_window_legs(legs, entry_start_ts=WINDOW_12_12_START_TS)
        start_ts, end_ts = WINDOW_12_12_START_TS, None
    elif window == "11-29":
        picked = select_window_legs(
            legs, entry_start_ts=WINDOW_11_29_START_TS, entry_end_ts=WINDOW_12_05_START_TS
        )
        start_ts, end_ts = WINDOW_11_29_START_TS, WINDOW_12_05_START_TS
    else:
        raise ValueError(f"未知窗口 {window!r}（支持 11-29 / 12-05）")

    report = cost_headroom(position_metrics(picked), n_boot=n_boot, seed=seed)
    report["window"] = {
        "name": window,
        "entry_start_utc": dt.datetime.fromtimestamp(start_ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "entry_end_utc": (
            dt.datetime.fromtimestamp(end_ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if end_ts else None
        ),
        "source": "logs/*/paper_trades.jsonl (PAPER_CLOSE+PAPER_REDUCE)",
        "ledger": ledger_stats,
    }
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="F2 cost_headroom（单笔期望 ÷ 单笔往返成本）")
    parser.add_argument("--window", default="12-05", choices=("12-05", "12-12", "11-29"), help="窗口名")
    parser.add_argument("--root", default=ROOT, help="仓库根目录")
    parser.add_argument("--n-boot", type=int, default=2000, help="分块自助重抽次数")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--json-out", default="", help="把完整报告写到该路径")
    args = parser.parse_args(argv)
    report = window_cost_headroom(args.window, root=args.root, n_boot=args.n_boot, seed=args.seed)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if args.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
