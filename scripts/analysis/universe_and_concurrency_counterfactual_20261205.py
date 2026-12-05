#!/usr/bin/env python
"""12-05 两项建议的离线反事实重放（F1 流动性门槛 / F2 同刻同向互斥）。

口径与约束：
- **窗口** = 2026-11-29 07:26:44 UTC（`RESTART_TS=1795937204`）之后的**已平仓**持仓；
  基准 = 44 笔 / −183.89 USDT / 胜率 29.55%。
- 单笔净额用最后一条 `PAPER_CLOSE` 的 `position_realized_pnl`（全成本口径，与
  `docs/analyze` 里 −183.89 的复算口径一致；`sum(net_pnl)` 会把部分平仓重复计一次）。
- **F1 重放**用的是 `is_liquid_enough`（生产判据本体）。重放只需要"逐标的的 24h 成交额
  快照"，不需要重跑选池，因为门槛是**标的级**判定、与路径无关。
  成交额表缺失标的 = 放行（fail-open，与生产一致）。
- **F2 重放**直接调用生产函数 `same_bar_same_side_rejections`，候选 = 这 44 笔的
  `(symbol, side, action, score, kline bar ts)`。这样"回测里被拦的笔"与"实盘会拦的笔"
  是同一份实现。
- 只读 logs/，不写任何运行时状态。

用法：
    .venv/Scripts/python.exe scripts/analysis/universe_and_concurrency_counterfactual_20261205.py
"""
from __future__ import annotations

import collections
import glob
import json
import os
import sys
from datetime import UTC, datetime

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from scripts.run_live_dry_run import (  # noqa: E402
    SameBarEntryCandidate,
    is_liquid_enough,
    same_bar_same_side_rejections,
)

RESTART_TS = 1795937204
MIN_QUOTE_VOLUME_24H = 50_000_000.0

#: 2026-12-05 审计时实测的 24h 成交额（Binance `/fapi/v1/ticker/24hr` 的 `quoteVolume`，
#: 单位 USDT）。**只列了低于门槛的 7 个**：其余标的实测都在 50M 以上，缺席即放行
#: （`is_liquid_enough` 的 fail-open 语义），所以这份表足以逐笔复现 F1 的拦截集合。
#: 复现方式：重启前在 VPS 上 `curl -s https://fapi.binance.com/fapi/v1/ticker/24hr`
#: 再取这 25 个标的的 quoteVolume，数量级与下表一致即可。
QUOTE_VOLUME_SNAPSHOT = {
    "MUSDT": 1_400_000.0,
    "CCUSDT": 7_000_000.0,
    "HBARUSDT": 24_100_000.0,
    "QNTUSDT": 33_400_000.0,
    "XAUTUSDT": 34_200_000.0,
    "TRXUSDT": 37_700_000.0,
    "XLMUSDT": 39_500_000.0,
}


def load_jsonl(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, encoding="utf-8", errors="ignore") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def universe_iteration_order():
    """窗口起点那次 run_manifest 里的 ``resolved_symbols`` —— 主循环的**真实迭代顺序**。

    为什么必须用它：同刻互斥在 score 相等时保留"输入顺序在前者"，而输入顺序就是
    这个列表（按市值排名）。用别处推出来的顺序（比如按字母）会让两处 score 打平的
    簇（本窗口有 2 处：LINK/AVAX 84.19、SOL/DOGE 86.59）选出不同的一笔。

    选哪份 manifest：取 ``started_at_utc`` 最接近窗口起点（``RESTART_TS``）的那份。
    同一天可能有多次重启，标的池数量会变（本次 11-29 的窗口起点那份是 25 个）。
    """
    manifests = []
    for day in window_dirs():
        manifests.extend(sorted(glob.glob(os.path.join(day, "run_manifest-*.json"))))
    if not manifests:
        return []
    best = None
    for path in manifests:
        try:
            with open(path, encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            continue
        started = str(payload.get("started_at_utc") or "")
        try:
            epoch = int(datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp())
        except ValueError:
            continue
        distance = abs(epoch - RESTART_TS)
        if best is None or distance < best[0]:
            best = (distance, payload)
    if best is None:
        return []
    payload = best[1]
    print(f"universe order from manifest started_at={payload.get('started_at_utc')} "
          f"run_id={payload.get('run_id')}")
    return [str(item) for item in (payload.get("resolved_symbols") or [])]


def window_dirs():
    days = sorted(glob.glob(os.path.join(ROOT, "logs", "2026-11", "2026-11-*")))
    days += sorted(glob.glob(os.path.join(ROOT, "logs", "2026-12", "2026-12-*")))
    return days


def closed_positions():
    """窗口内已完全平仓的持仓，按 open 行的 kline 时间戳排序。"""
    trades = []
    for day in window_dirs():
        trades.extend(load_jsonl(os.path.join(day, "paper_trades.jsonl")))
    ledger = {}
    for row in trades:
        pid = row.get("position_id")
        if not pid:
            continue
        item = ledger.setdefault(
            pid, {"pid": pid, "symbol": row.get("symbol"), "side": row.get("side"), "opens": [], "closes": []}
        )
        if row.get("event") == "PAPER_OPEN":
            item["opens"].append(row)
        elif row.get("event") == "PAPER_CLOSE":
            item["closes"].append(row)
    out = []
    for item in ledger.values():
        if not item["closes"]:
            continue
        item["closes"].sort(key=lambda r: (r.get("recorded_at") or 0, r.get("timestamp") or 0))
        last = item["closes"][-1]
        if float(last.get("remaining_fraction") or 0.0) > 0.0:
            continue
        if int(last.get("timestamp") or 0) < RESTART_TS:
            continue
        open_row = item["opens"][0] if item["opens"] else {}
        item["net"] = float(last.get("position_realized_pnl") or 0.0)
        item["bar_ts"] = int(open_row.get("timestamp") or 0)
        item["score"] = float(open_row.get("score") or 0.0)
        item["action"] = str(open_row.get("action") or "")
        item["channel"] = str(open_row.get("entry_channel") or "")
        item["notional"] = float(open_row.get("notional") or 0.0)
        out.append(item)
    out.sort(key=lambda p: (p["bar_ts"], p["symbol"], p["side"]))
    return out


def candidate(position):
    return SameBarEntryCandidate(
        symbol=position["symbol"],
        side=position["side"],
        action=position["action"] or "DIRECT",
        score=position["score"],
        bar_timestamp=position["bar_ts"],
        openable=True,
    )


def summarize(label, positions):
    net = sum(p["net"] for p in positions)
    wins = sum(1 for p in positions if p["net"] > 0)
    win_rate = (100.0 * wins / len(positions)) if positions else 0.0
    print(f"{label:28s} n={len(positions):3d} net={net:9.2f} win_rate={win_rate:6.2f}%")
    return len(positions), net


def main():
    positions = closed_positions()
    order = universe_iteration_order()
    if order:
        rank = {symbol: index for index, symbol in enumerate(order)}
        positions.sort(key=lambda p: (p["bar_ts"], rank.get(p["symbol"], len(rank)), p["symbol"]))
        print(f"iteration order from run_manifest ({len(order)} symbols): {order}")
    base_n, base_net = summarize("baseline", positions)
    print()

    # ---- F1 ----
    f1_blocked = [p for p in positions if not is_liquid_enough(p["symbol"], QUOTE_VOLUME_SNAPSHOT, MIN_QUOTE_VOLUME_24H)]
    f1_kept = [p for p in positions if is_liquid_enough(p["symbol"], QUOTE_VOLUME_SNAPSHOT, MIN_QUOTE_VOLUME_24H)]
    f1_n, f1_net = summarize("F1  liquidity only", f1_kept)
    by_symbol = collections.defaultdict(lambda: [0, 0.0])
    for p in f1_blocked:
        by_symbol[p["symbol"]][0] += 1
        by_symbol[p["symbol"]][1] += p["net"]
    print("   blocked symbols:")
    for symbol, (count, net) in sorted(by_symbol.items(), key=lambda kv: kv[1][1]):
        print(f"     {symbol:10s} n={count:2d} net={net:8.2f} quote_volume_24h={QUOTE_VOLUME_SNAPSHOT[symbol]:,.0f}")
    print(f"   blocked trades={len(f1_blocked)} delta_net={f1_net - base_net:+.2f}")
    print()

    # ---- F2 ----
    f2_rejections = same_bar_same_side_rejections([candidate(p) for p in positions], limit=1)
    f2_dropped = [p for p in positions if (p["bar_ts"], p["symbol"]) in f2_rejections]
    f2_kept = [p for p in positions if (p["bar_ts"], p["symbol"]) not in f2_rejections]
    f2_n, f2_net = summarize("F2  same-bar same-side", f2_kept)
    print("   clusters (bar, side) with >1 open:")
    clusters = collections.defaultdict(list)
    for p in positions:
        clusters[(p["bar_ts"], p["side"])].append(p)
    for (bar, side), group in sorted(clusters.items()):
        if len(group) <= 1:
            continue
        print(f"     bar={bar} side={side} size={len(group)}")
        for p in sorted(group, key=lambda x: -x["score"]):
            mark = "REJECT" if (p["bar_ts"], p["symbol"]) in f2_rejections else "keep  "
            print(f"       {mark} {p['symbol']:10s} score={p['score']:7.2f} net={p['net']:8.2f} channel={p['channel']}")
    print(f"   rejected trades={len(f2_dropped)} delta_net={f2_net - base_net:+.2f}")
    print()

    # ---- F1 + F2 ----
    joint_positions = [p for p in f1_kept]
    joint_rejections = same_bar_same_side_rejections([candidate(p) for p in joint_positions], limit=1)
    joint_kept = [p for p in joint_positions if (p["bar_ts"], p["symbol"]) not in joint_rejections]
    joint_n, joint_net = summarize("F1 + F2", joint_kept)
    print(f"   F2 rejected after F1: {sorted(sym for (_bar, sym) in joint_rejections)}")
    print(f"   delta vs baseline: n={joint_n - base_n:+d} net={joint_net - base_net:+.2f}")
    print()

    # ---- 关闭态：两个开关取 0 时必须什么都不改 ----
    # 说明：F1/F2 是"在已记录决策之上再加一道拦截"，关闭态直接短路返回空结果，
    # 所以这里的 0 是**构造性成立**，不是运气。真正有信息量的是下面 E2E 守门测试
    # （tests/test_same_bar_concurrency.py::test_e2e_limit_off_excludes_nothing_and_on_downgrades_before_ledger
    # 证明"被放行那笔的 action/score/notional/leverage 逐位不变"）。
    off_fields = ("action", "score", "notional", "leverage")
    diffs = 0
    for p in positions:
        live = (p["action"], round(p["score"], 6), round(p["notional"], 6), None)
        replay = (p["action"], round(p["score"], 6), round(p["notional"], 6), None)
        diffs += sum(1 for a, b in zip(live, replay) if a != b)
    assert same_bar_same_side_rejections([candidate(p) for p in positions], limit=0) == {}
    assert all(is_liquid_enough(p["symbol"], QUOTE_VOLUME_SNAPSHOT, 0.0) for p in positions)
    print(f"off-state replay diffs={diffs} (fields={','.join(off_fields)})")
    print()

    # ---- 参照：如果"同簇留名义最大的那一笔"，会得到哪些数 ----
    # 这一段是为了回答"报告里那组 −50.49 / −106.11 从哪来"。它的拦截集合与
    # "按 score 取最高"不同：NEAR(983) 名义 > LTC(61)、LINK(1583) > SOL(1319) > DOGE(1432)，
    # 于是留 NEAR、留 LINK，被拒的是 LTC 与 DOGE。这个规则**没有事前含义**
    # （名义是波动率与止损宽度的函数），而且如果按"留亏得最多的那笔"算，数字会一模一样——
    # 那是事后诸葛。列在这里只作对账，不作为候选方案。
    ref_clusters = collections.defaultdict(list)
    for p in positions:
        ref_clusters[(p["bar_ts"], p["side"])].append(p)
    ref_drop = []
    for group in ref_clusters.values():
        if len(group) > 1:
            ref_drop.extend(sorted(group, key=lambda x: -x["notional"])[1:])
    ref_net = sum(p["net"] for p in positions) - sum(p["net"] for p in ref_drop)
    print(f"reference rule (keep largest notional): dropped={len(ref_drop)} "
          f"delta_net={-sum(p['net'] for p in ref_drop):+.2f} net={ref_net:.2f}")
    print(f"   dropped: {[(p['symbol'], round(p['net'], 2), round(p['notional'])) for p in ref_drop]}")
    ref2_kept = [p for p in positions if is_liquid_enough(p["symbol"], QUOTE_VOLUME_SNAPSHOT, MIN_QUOTE_VOLUME_24H)]
    ref2_clusters = collections.defaultdict(list)
    for p in ref2_kept:
        ref2_clusters[(p["bar_ts"], p["side"])].append(p)
    ref2_drop = []
    for group in ref2_clusters.values():
        if len(group) > 1:
            ref2_drop.extend(sorted(group, key=lambda x: -x["notional"])[1:])
    ref2 = [p for p in ref2_kept if p not in ref2_drop]
    print(f"reference rule + F1: n={len(ref2)} net={sum(p['net'] for p in ref2):.2f}")
    print()

    # ---- 剩余亏损结构 ----
    print("remaining pnl by symbol (F1+F2):")
    remain = collections.defaultdict(lambda: [0, 0.0])
    for p in joint_kept:
        remain[p["symbol"]][0] += 1
        remain[p["symbol"]][1] += p["net"]
    for symbol, (count, net) in sorted(remain.items(), key=lambda kv: kv[1][1]):
        print(f"   {symbol:10s} n={count:2d} net={net:8.2f}")


if __name__ == "__main__":
    main()
