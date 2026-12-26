#!/usr/bin/env python
"""F2 成本余量闸门（``cost_headroom``）：单笔期望 ÷ 单笔往返成本。

为什么需要它（2026-12-12 外部评审 EigenFlux Agent `378736581512527872`）：
``cost_headroom = 单笔期望 ÷ 单笔往返成本 ≤ 1`` 时，实盘准入结论直接作废——
换句话说，"赚的那点钱还没覆盖一次往返手续费与滑点"。这个比值必须写进报告，
而且**不许把"算不出来"（UNKNOWN）当成"通过"（PASS）**。

口径（R-01 cost-sign-rule-v2-20261226，有符号口径）
----------------------------------------------------
- 分子：``mean`` = 窗口内已平仓持仓的 ``net_pnl_full`` 均值（USDT/笔，**保留正负号**）。
- 分母：``round_trip_cost_per_trade`` = 双边成本合计 ÷ 笔数
  （``entry_cost + fee + slippage``）。
- 主字段 ``cost_headroom == signed_headroom == mean/cost``（全精度有符号值）；
  ``abs(mean)/cost`` 只写入 ``abs_cost_ratio_diagnostic``，绝不参与判定。
- 区间：``stat_tools.block_bootstrap`` 按 ``symbol|utc_day`` 分块整块重抽；MDE 用簇均值
  标准差与 Kish ``n_eff`` 计算。PASS 充要条件与优先级以
  ``src.observability.cost_rules.COST_PASS_RULE_TEXT`` / ``COST_STATUS_PRIORITY`` 为唯一真相源。

只读 ``logs/``，不写运行时状态；本模块**不参与任何生产判定**。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import math
import os
import statistics as st
import sys
from typing import Any, Iterable, Mapping, Sequence

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)  # 保证直接作为脚本运行时也能 import src.* 与 scripts.*

try:  # 作为包导入（pytest / 从仓库根 import）
    from scripts.analysis.stat_tools import (
        WINDOW_11_29_START_TS,
        WINDOW_12_05_START_TS,
        WINDOW_12_12_START_TS,
        block_bootstrap,
        effective_sample_size,
        ledger_legs_from_logs,
        select_window_legs,
    )
except ImportError:  # 直接 `python scripts/analysis/cost_headroom.py`
    from scripts.analysis.stat_tools import (  # type: ignore[no-redef]
        WINDOW_11_29_START_TS,
        WINDOW_12_05_START_TS,
        WINDOW_12_12_START_TS,
        block_bootstrap,
        effective_sample_size,
        ledger_legs_from_logs,
        select_window_legs,
    )

from src.observability.cost_rules import (  # noqa: E402
    COST_CRITERION_RULE_VERSION,
    DEFAULT_TARGET_EFFECT_USDT,
    FUNDING_MISSING_STATUSES,
    FUNDING_PASS_STATUSES,
    MIN_BLOCKS,
)

#: 判定阈值。1.0 = "期望刚好覆盖一次往返成本"。
COST_HEADROOM_MIN = 1.0

#: W_full（12-19 00:00 BJT 至 12-26 12:00:22 BJT cutoff）封口时间戳。
WINDOW_12_19_START_TS = 1797609600  # 2026-12-18 16:00:00 UTC = 2026-12-19 00:00:00 BJT
WINDOW_12_19_END_TS = 1798257622    # 2026-12-26 04:00:22 UTC = 2026-12-26 12:00:22 BJT
WINDOW_12_12_END_TS = 1797750000    # 2026-12-20 07:00:00 UTC（12-12 历史回放封口，43 笔）

INVALID_INPUT = "INVALID_INPUT"
UNKNOWN = "UNKNOWN"
UNDERPOWERED = "UNDERPOWERED"
NEGATIVE_EXPECTANCY = "NEGATIVE_EXPECTANCY"
NO_EDGE_OR_COST_BOUND = "NO_EDGE_OR_COST_BOUND"
NOT_ESTABLISHED = "NOT_ESTABLISHED"
PASS = "PASS"
STATUSES = frozenset({
    INVALID_INPUT, UNKNOWN, UNDERPOWERED, NEGATIVE_EXPECTANCY,
    NO_EDGE_OR_COST_BOUND, NOT_ESTABLISHED, PASS,
})

#: 只允许 PASS 这一种状态被下游当作"通过"。任何其余状态（含 UNKNOWN）都不算通过。
PASSING_STATUS = PASS

UTC = dt.timezone.utc

_Z_ALPHA = 1.959963984540054
_Z_POWER = 0.8416212335729143


def cluster_mde_and_n_eff(
    values: Sequence[float],
    block_ids: Sequence[str],
) -> tuple[float | None, float]:
    """由簇（``symbol|utc_day``）均值标准差与 Kish 有效样本量计算双侧 MDE 与 n_eff。"""
    clusters: dict[str, list[float]] = collections.defaultdict(list)
    for value, bid in zip(values, block_ids):
        clusters[str(bid)].append(float(value))
    sizes = [len(v) for v in clusters.values()]
    means = [sum(v) / len(v) for v in clusters.values() if v]
    n_eff = float(effective_sample_size(sizes)) if sizes else 0.0
    if n_eff <= 0.0:
        return None, n_eff
    sd = st.stdev(means) if len(means) >= 2 else 0.0
    mde = (_Z_ALPHA + _Z_POWER) * sd / math.sqrt(n_eff)
    return mde, n_eff


def classify_cost_headroom(
    *,
    expectancy_point: float | None,
    ci_low: float | None,
    ci_high: float | None,
    cost_per_trade: float | None,
    n_positions: int,
    n_blocks: int,
    min_headroom: float = COST_HEADROOM_MIN,
    min_blocks: int = MIN_BLOCKS,
    mde: float | None = None,
    target_effect: float | None = DEFAULT_TARGET_EFFECT_USDT,
    funding_required: bool = False,
    funding_status: str | None = None,
) -> dict[str, Any]:
    """有符号成本余量判定的**纯函数**（优先级与正文见 ``cost_rules.COST_PASS_RULE_TEXT``）。

    所有返回 dict 都带 ``status/reason_code/status_reason/cost_headroom/signed_headroom``
    ``/abs_cost_ratio_diagnostic/passes``；``passes`` 严格等于 ``status == "PASS"``。
    """
    def _out(status: str, reason_code: str, status_reason: str,
             headroom: float | None = None, abs_ratio: float | None = None) -> dict[str, Any]:
        return {
            "status": status,
            "reason_code": reason_code,
            "status_reason": status_reason,
            "cost_headroom": headroom,
            "signed_headroom": headroom,
            "abs_cost_ratio_diagnostic": abs_ratio,
            "passes": status == PASS,
            "criterion_rule_version": COST_CRITERION_RULE_VERSION,
        }

    def _is_num(v: Any) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool)

    # 1. INVALID_INPUT：结构性/数值域非法（NaN/inf/负成本/负块数/负持仓数）
    if not _is_num(n_positions) or not _is_num(n_blocks):
        return _out(INVALID_INPUT, "INVALID_INPUT", f"n_positions/n_blocks 非数值: {n_positions!r}, {n_blocks!r}")
    if int(n_positions) < 0 or int(n_blocks) < 0:
        return _out(INVALID_INPUT, "INVALID_INPUT", f"n_positions/n_blocks 不能为负: {n_positions}, {n_blocks}")
    if cost_per_trade is not None and (
        not _is_num(cost_per_trade) or math.isnan(float(cost_per_trade))
        or math.isinf(float(cost_per_trade)) or float(cost_per_trade) < 0.0
    ):
        return _out(INVALID_INPUT, "INVALID_INPUT", f"cost_per_trade 非法（负值/NaN/inf/非数值）: {cost_per_trade!r}")
    if expectancy_point is not None and _is_num(expectancy_point) and math.isinf(float(expectancy_point)):
        return _out(INVALID_INPUT, "INVALID_INPUT", f"expectancy_point 为 inf: {expectancy_point!r}")
    if expectancy_point is not None and not _is_num(expectancy_point):
        return _out(INVALID_INPUT, "INVALID_INPUT", f"expectancy_point 非数值: {expectancy_point!r}")
    for name, ci in (("ci_low", ci_low), ("ci_high", ci_high)):
        if ci is not None and (not _is_num(ci) or math.isnan(float(ci)) or math.isinf(float(ci))):
            return _out(INVALID_INPUT, "INVALID_INPUT", f"{name} 非法（NaN/inf/非数值）: {ci!r}")
    if mde is not None and (not _is_num(mde) or math.isnan(float(mde)) or math.isinf(float(mde))):
        return _out(INVALID_INPUT, "INVALID_INPUT", f"mde 非法（NaN/inf/非数值）: {mde!r}")

    # 2. UNKNOWN：算不出来不等于通过
    if int(n_positions) == 0:
        return _out(UNKNOWN, "NO_POSITIONS", "无已平仓持仓：没有期望可算")
    if cost_per_trade is None:
        return _out(UNKNOWN, "COST_INPUT_MISSING", "往返成本分母缺失（cost_per_trade=None）")
    if float(cost_per_trade) == 0.0:
        return _out(UNKNOWN, "COST_DENOMINATOR_ZERO", "往返成本分母为 0（cost_per_trade=0）")
    if expectancy_point is None or math.isnan(float(expectancy_point)):
        return _out(UNKNOWN, "EXPECTANCY_MISSING", f"单笔期望无定义或缺失（{expectancy_point!r}）")

    mean = float(expectancy_point)
    cost = float(cost_per_trade)
    signed = mean / cost
    abs_ratio = abs(mean) / cost

    # 3. UNDERPOWERED（块数硬门槛）与 CI 缺失检查
    if int(n_blocks) < int(min_blocks):
        return _out(UNDERPOWERED, "BLOCKS_BELOW_MINIMUM",
                    f"块数 n_blocks={n_blocks} < min_blocks={min_blocks}：独立簇不足", signed, abs_ratio)
    if ci_low is None or ci_high is None:
        return _out(UNKNOWN, "CI_MISSING", "期望 95% 区间缺失（ci_low/ci_high 为 None）", signed, abs_ratio)

    # 4. NEGATIVE_EXPECTANCY / NO_EDGE_OR_COST_BOUND：负期望或余量不足是点估计层面的证伪，
    #    必须先于 MDE 功效判定报告（否则大 MDE 会把 12-12 / 12-05 已证伪的余量掩盖成"功效不足"）。
    if float(ci_high) <= 0.0:
        return _out(NEGATIVE_EXPECTANCY, "NEGATIVE_EXPECTANCY",
                    f"期望 95% 区间上界 ci_high={ci_high} <= 0：期望显著为负（signed_headroom={signed:.6f}）",
                    signed, abs_ratio)
    if mean <= 0.0:
        return _out(NO_EDGE_OR_COST_BOUND, "NEGATIVE_EXPECTANCY",
                    f"单笔期望点估计 mean={mean} <= 0（点估计非正），signed_headroom={signed:.6f}",
                    signed, abs_ratio)
    if signed < float(min_headroom):
        return _out(NO_EDGE_OR_COST_BOUND, "COST_HEADROOM_BELOW_ONE",
                    f"signed_headroom={signed:.6f} < {min_headroom}：正期望不足以覆盖一次往返成本",
                    signed, abs_ratio)

    # 5. UNDERPOWERED（MDE 门槛）：点估计未证伪但统计功效不足以确认目标效应
    if mde is not None and target_effect is not None and float(mde) > float(target_effect):
        return _out(UNDERPOWERED, "MDE_ABOVE_TARGET",
                    f"MDE={mde:.6f} > target_effect={target_effect}：统计功效不足", signed, abs_ratio)

    # 6. 区间下界必须严格 > 0
    if float(ci_low) <= 0.0:
        code = "CI_LOWER_NOT_POSITIVE" if float(ci_low) == 0.0 else "CI_CROSSES_ZERO"
        return _out(NOT_ESTABLISHED, code,
                    f"期望 95% 区间 [{ci_low}, {ci_high}] 下界未严格大于 0（H1 要求 ci_low>0）", signed, abs_ratio)

    # 7. funding 预注册规则（仅 funding_required=True 时作为门槛；负期望已在上方拦截）
    if funding_required and funding_status not in FUNDING_PASS_STATUSES:
        if funding_status is None or funding_status in FUNDING_MISSING_STATUSES:
            return _out(UNKNOWN, "FUNDING_MISSING",
                        f"funding_required=True 但 funding_status={funding_status!r} 未实测/未记录",
                        signed, abs_ratio)
        return _out(NOT_ESTABLISHED, "FUNDING_RULE_NOT_SATISFIED",
                    f"funding_status={funding_status!r} 不在预注册允许集合 {sorted(FUNDING_PASS_STATUSES)}",
                    signed, abs_ratio)

    return _out(PASS, "COST_OK",
                f"signed_headroom={signed:.6f} ≥ {min_headroom}，CI=[{ci_low}, {ci_high}] 下界>0，"
                f"n_blocks={n_blocks}≥{min_blocks}，满足 v2 成本余量判据", signed, abs_ratio)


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
    min_blocks: int = MIN_BLOCKS,
    target_effect: float | None = DEFAULT_TARGET_EFFECT_USDT,
    funding_required: bool = False,
    funding_status: str | None = None,
) -> dict[str, Any]:
    """核心计算：期望 + 分块自助区间 + 往返成本分母 + 簇级 MDE → 有符号 v2 判定。

    分母缺失时**不抛错**、不按 0 处理，而是给出 ``UNKNOWN``；负期望不会通过 ``abs`` 洗白。
    """
    from src.observability.criterion_registry import criterion_hash, criterion_metadata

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
    mde, n_eff = cluster_mde_and_n_eff(nets, block_ids) if n_positions else (None, 0.0)
    expectancy_point = boot["mean"]["point"]
    verdict = classify_cost_headroom(
        expectancy_point=expectancy_point,
        ci_low=boot["mean"]["ci_low"],
        ci_high=boot["mean"]["ci_high"],
        cost_per_trade=cost_per_trade,
        n_positions=n_positions,
        n_blocks=int(boot.get("n_blocks") or 0),
        min_headroom=min_headroom,
        min_blocks=min_blocks,
        mde=mde,
        target_effect=target_effect,
        funding_required=funding_required,
        funding_status=funding_status,
    )
    assert verdict["status"] in STATUSES
    return {
        **verdict,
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
        "min_blocks": min_blocks,
        "mde": mde,
        "n_eff": n_eff,
        "target_effect": target_effect,
        "criterion_hash": criterion_hash(),
        "criterion_version": criterion_metadata()["criterion_version"],
    }


def window_cost_headroom(
    window: str,
    *,
    root: str = ROOT,
    n_boot: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """按窗口名（``11-29`` / ``12-05`` / ``12-12`` / ``12-19`` / ``W_full``）读日志算有符号 headroom。"""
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
        picked = select_window_legs(
            legs, entry_start_ts=WINDOW_12_12_START_TS, entry_end_ts=WINDOW_12_12_END_TS
        )
        start_ts, end_ts = WINDOW_12_12_START_TS, WINDOW_12_12_END_TS
    elif window == "11-29":
        picked = select_window_legs(
            legs, entry_start_ts=WINDOW_11_29_START_TS, entry_end_ts=WINDOW_12_05_START_TS
        )
        start_ts, end_ts = WINDOW_11_29_START_TS, WINDOW_12_05_START_TS
    elif window in ("12-19", "W_full"):
        picked = select_window_legs(
            legs, entry_start_ts=WINDOW_12_19_START_TS, entry_end_ts=WINDOW_12_19_END_TS
        )
        start_ts, end_ts = WINDOW_12_19_START_TS, WINDOW_12_19_END_TS
    else:
        raise ValueError(f"未知窗口 {window!r}（支持 11-29 / 12-05 / 12-12 / 12-19 / W_full）")

    report = cost_headroom(position_metrics(picked), n_boot=n_boot, seed=seed)
    report["replay_label"] = "HISTORICAL_REPLAY_CALIBER_CHECK"
    report["window"] = {
        "name": window,
        "entry_start_ts": start_ts,
        "entry_end_ts": end_ts,
        "entry_start_utc": dt.datetime.fromtimestamp(start_ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "entry_end_utc": (
            dt.datetime.fromtimestamp(end_ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if end_ts else None
        ),
        "source": "logs/*/paper_trades.jsonl (PAPER_CLOSE+PAPER_REDUCE)",
        "ledger": ledger_stats,
    }
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="F2 cost_headroom（有符号单笔期望 ÷ 单笔往返成本）")
    parser.add_argument(
        "--window",
        default="12-05",
        choices=("12-05", "12-12", "11-29", "12-19", "W_full"),
        help="窗口名",
    )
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
