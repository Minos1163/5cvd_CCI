"""R-17 AB 实验装置配对与比较（只离线/影子，不触主账本）。

强制规则（任务书 §5.3 条目 325–347）：
- 配对键必须至少含 (symbol, bar_open_time, side, signal_id, entry_config_hash)；
  缺失键字段的记录进 `unreadable` 单列，不静默丢弃也不硬凑键。
- 必须全外连接（FULL OUTER JOIN），禁止按数组顺序 zip 或 inner join 吞掉未配对样本；
  报告 N_start / N_paired / N_unpaired / N_unreadable 四格账。
- 整仓净额必须聚合所有 REDUCE + CLOSE 的 net_pnl_full，不得只用最终 CLOSE 腿。
- 主终点：预注册固定行政随访时点 `entry_ts + admin_horizon_seconds` 的 mark-to-market
  净价值（含假设平仓双边成本与明确价格源），处理 trend_capture 更晚退出导致的右删失；
  自然生命周期完全闭合结果只作并列敏感性。
- 主统计量：配对净差**均值**（不用零膨胀中位数）+ 簇级 bootstrap CI；CI 下界 > 0 才算正向优势；
  同时报 5% 左尾分位、最大不利差、top-5 右尾保留率；按镜像/非镜像、通道、信号层级分层。
"""
from __future__ import annotations

import collections
import math
import statistics as st
from typing import Any, Mapping, Sequence

from scripts.analysis.stat_tools import block_bootstrap, effective_sample_size, mde_two_sided

PAIR_KEY_FIELDS = ("symbol", "bar_open_time", "side", "signal_id", "entry_config_hash")
#: 预注册固定行政随访时点（秒）：入场后 8h = 32 根 15m bar（取既有 cost timeout/max hold 体系外固定时点，非事后挑选）。
ADMIN_FOLLOWUP_SECONDS_DEFAULT = 8 * 3600
#: top-5 右尾保留率预注册下限（50% 以上正差不能全来自 5 对极值）。
TOP5_RIGHT_TAIL_RETENTION_MIN = 0.5


def make_pair_key(rec: Mapping[str, Any]) -> tuple | None:
    """构造稳定配对键；缺任一必要字段返回 None（由上层计入 N_unreadable）。"""
    vals = []
    for f in PAIR_KEY_FIELDS:
        v = rec.get(f)
        if v is None or (isinstance(v, str) and not v.strip()):
            # bar_open_time 兼容从 entry_time 读取（两者同源：kline open timestamp）
            if f == "bar_open_time" and rec.get("entry_time") is not None:
                v = int(rec["entry_time"])
            else:
                return None
        vals.append(v)
    return (str(vals[0]), int(vals[1]), str(vals[2]).upper(), str(vals[3]), str(vals[4]))


def aggregate_full_legs_net(leg_rows: Sequence[Mapping[str, Any]]) -> float:
    """按 position 聚合 PAPER_REDUCE + PAPER_CLOSE 全腿 net_pnl_full（item 332）。"""
    return sum(
        float(r["net_pnl_full"])
        for r in leg_rows
        if r.get("event") in ("PAPER_CLOSE", "PAPER_REDUCE") and r.get("net_pnl_full") is not None
    )


def _quantile(sorted_vals: Sequence[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo))


def pair_positions(
    arm_positions: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    baseline_arm: str = "legacy",
    treatment_arm: str = "trend_capture",
) -> dict[str, Any]:
    """对两臂持仓记录做全外连接配对（不依赖模拟器时也可用于历史账本审计）。

    每个 position dict 需含 PAIR_KEY_FIELDS（bar_open_time 可由 entry_time 代）及 `admin_net_full`
    （行政时点 MTM 净额）或 `net_full`（全腿合计，作为自然闭合值），可选 `right_censored_at_horizon`、
    `entry_channel`、`mfe` 等。结果包含四格账和逐对明细。
    """
    arms = sorted(set(arm_positions.keys()) | {baseline_arm, treatment_arm})
    index: dict[tuple, dict[str, list[Mapping[str, Any]]]] = collections.defaultdict(lambda: {a: [] for a in arms})
    unmapped: dict[str, list[Mapping[str, Any]]] = {a: [] for a in arms}
    start_counts: dict[str, int] = {}
    for a in arms:
        rows = list(arm_positions.get(a, []))
        start_counts[a] = len(rows)
        for r in rows:
            k = make_pair_key(r)
            if k is None:
                unmapped[a].append(r)
            else:
                index[k][a].append(r)

    pairs: list[dict[str, Any]] = []
    unpaired: list[dict[str, Any]] = []
    duplicate_key_conflicts = 0
    for k in sorted(index.keys(), key=repr):
        base_list = index[k].get(baseline_arm, [])
        treat_list = index[k].get(treatment_arm, [])
        if len(base_list) > 1 or len(treat_list) > 1:
            # 同一稳定键多条不同入场记录：无法一一配对，整组按歧义记录单列，禁止 zip 错配
            duplicate_key_conflicts += 1
            for a in (baseline_arm, treatment_arm):
                for r in index[k][a]:
                    unpaired.append({"arm": a, "key": list(k), "reason_code": "DUPLICATE_PAIR_KEY_AMBIGUOUS", "record": r})
            continue
        if base_list and treat_list:
            b, t = base_list[0], treat_list[0]
            b_net = float(b.get("admin_net_full") if b.get("admin_net_full") is not None else b.get("net_full", 0.0))
            t_net = float(t.get("admin_net_full") if t.get("admin_net_full") is not None else t.get("net_full", 0.0))
            b_nat = b.get("natural_net_full") if b.get("natural_net_full") is not None else (b.get("net_full") if b.get("natural_closed", True) else None)
            t_nat = t.get("natural_net_full") if t.get("natural_net_full") is not None else (t.get("net_full") if t.get("natural_closed", True) else None)
            pairs.append({
                "key": list(k),
                "symbol": k[0], "bar_open_time": k[1], "side": k[2], "signal_id": k[3],
                "entry_channel": b.get("entry_channel"),
                "mirror": b.get("entry_channel") == "mirror_ab_sample",
                "baseline_net": b_net,
                "treatment_net": t_net,
                "diff_treatment_minus_control": t_net - b_net,
                "baseline_natural_net_full": b_nat,
                "treatment_natural_net_full": t_nat,
                "natural_closed_both": (b.get("closed", True) and t.get("closed", True)),
                "right_censored_any": bool(b.get("right_censored_at_horizon") or t.get("right_censored_at_horizon")),
                "block_id": f"{k[0]}|{int(k[1]) // 86400 * 86400}",
            })
        else:
            for a, lst in ((baseline_arm, base_list), (treatment_arm, treat_list)):
                for r in lst:
                    unpaired.append({"arm": a, "key": list(k), "reason_code": "ARM_MISSING", "record": r})

    # 四格账：对每个 arm，N_start = N_paired + N_unpaired(arm) + N_unreadable(arm)
    unpaired_per_arm = {a: sum(1 for u in unpaired if u["arm"] == a) for a in arms}
    four_cell: dict[str, Any] = {}
    for a in arms:
        np_a = len(pairs)  # 本函数针对两臂配对；各臂进入配对数均为 len(pairs)
        n_start = start_counts[a]
        n_unp = unpaired_per_arm[a]
        n_unread = len(unmapped[a])
        four_cell[a] = {
            "N_start": n_start,
            "N_paired": np_a,
            "N_unpaired": n_unp,
            "N_unreadable": n_unread,
            "closure_ok": (n_start == np_a + n_unp + n_unread),
        }

    diffs = [p["diff_treatment_minus_control"] for p in pairs]
    blocks = [p["block_id"] for p in pairs]
    mean_diff = st.mean(diffs) if diffs else None
    boot = (
        block_bootstrap(diffs, blocks, n_boot=4000, seed=42, alpha=0.05)
        if diffs else {"mean": {"point": None, "ci_low": None, "ci_high": None}, "n_blocks": 0}
    )
    # 右尾保留率：基线前 5 笔盈利单（按 baseline_net 降序取前 min(5, 正收益笔数) 笔）上，候选净额之和 / 基线净额之和。
    # 旧实现误把"正配对差扣除前 5 大差值后的剩余占比 (sum_pos-top5)/sum_pos"命名为右尾保留率，
    # 当正差笔数<=5 时恒为 0（测的是正差集中度，不是右尾利润保留）；此处修正命名并保留旧值于明确命名的独立字段。
    pos_diffs = sorted((d for d in diffs if d > 0), reverse=True)
    sum_pos = sum(pos_diffs)
    top5_pos_sum = sum(pos_diffs[:5])
    positive_diff_excl_top5_share = ((sum_pos - top5_pos_sum) / sum_pos) if sum_pos > 0 else None
    baseline_winners_ranked = sorted(
        (p for p in pairs if float(p["baseline_net"]) > 0),
        key=lambda p: (-float(p["baseline_net"]), str(p["signal_id"])),
    )[:5]
    baseline_top5_net_sum = sum(float(p["baseline_net"]) for p in baseline_winners_ranked)
    treatment_on_baseline_top5_sum = sum(float(p["treatment_net"]) for p in baseline_winners_ranked)
    retention = (treatment_on_baseline_top5_sum / baseline_top5_net_sum) if baseline_top5_net_sum > 0 else None
    sd_diff = st.pstdev(diffs) if len(diffs) > 1 else 0.0
    sizes = collections.Counter(blocks).values() if blocks else []
    n_eff = effective_sample_size(sizes) if sizes else 0.0
    mde = mde_two_sided(sd_diff, n_eff)

    def _subagg(sub: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        ds = [x["diff_treatment_minus_control"] for x in sub]
        b = block_bootstrap(ds, [x["block_id"] for x in sub], n_boot=2000, seed=42) if ds else {"mean": {"ci_low": None, "ci_high": None}}
        return {
            "n_pairs": len(ds),
            "mean_diff": st.mean(ds) if ds else None,
            "sum_diff": sum(ds) if ds else None,
            "ci95": [b["mean"]["ci_low"], b["mean"]["ci_high"]],
        }

    by_stratum = {
        "non_mirror": _subagg([p for p in pairs if not p["mirror"]]),
        "mirror": _subagg([p for p in pairs if p["mirror"]]),
    }
    channels = sorted({str(p.get("entry_channel")) for p in pairs})
    by_stratum["by_entry_channel"] = {ch: _subagg([p for p in pairs if str(p.get("entry_channel")) == ch]) for ch in channels}

    nat_diffs = [
        float(p["treatment_natural_net_full"]) - float(p["baseline_natural_net_full"])
        for p in pairs if p["natural_closed_both"] and p["treatment_natural_net_full"] is not None and p["baseline_natural_net_full"] is not None
    ]
    mean_diff_ci = boot["mean"]
    advantage = bool(mean_diff_ci["ci_low"] is not None and mean_diff_ci["ci_low"] > 0)
    return {
        "pair_key_fields": list(PAIR_KEY_FIELDS),
        "admin_followup_seconds": ADMIN_FOLLOWUP_SECONDS_DEFAULT,
        "admin_price_source": "15m close (shared bars; intrabar UNVERIFIED_INTRABAR)",
        "hypothetical_close_cost_bps": 10.0,
        "baseline_arm": baseline_arm,
        "treatment_arm": treatment_arm,
        "four_cell": four_cell,
        "four_cell_all_closed": all(v["closure_ok"] for v in four_cell.values()),
        "duplicate_key_conflicts": duplicate_key_conflicts,
        "n_pairs": len(pairs),
        "pairs": pairs,
        "unpaired": unpaired,
        "unreadable_count": sum(len(v) for v in unmapped.values()),
        "estimator_primary": "paired_mean_of_admin_mtm_net_diff",
        "mean_diff": mean_diff,
        "median_diff_diagnostic": st.median(diffs) if diffs else None,
        "ci95": [mean_diff_ci["ci_low"], mean_diff_ci["ci_high"]],
        "n_clusters": int(boot.get("n_blocks") or 0),
        "n_eff": n_eff,
        "mde": mde,
        "left_tail_5pct_diff": _quantile(sorted(diffs), 0.05),
        "max_adverse_diff": min(diffs) if diffs else None,
        "top5_right_tail_retention": retention,
        "top5_right_tail_retention_min": TOP5_RIGHT_TAIL_RETENTION_MIN,
        "top5_right_tail_retention_definition_version": "baseline-top5-net-retention-v1",
        "top5_right_tail_retention_formula": "sum(treatment_net on top min(5,n_baseline_pos) baseline trades by baseline_net desc) / sum(baseline_net on those same trades)",
        "baseline_top5_net_sum": baseline_top5_net_sum if retention is not None else None,
        "treatment_on_baseline_top5_sum": treatment_on_baseline_top5_sum if retention is not None else None,
        "baseline_top5_trades_detail": [
            {"signal_id": p["signal_id"], "baseline_net": p["baseline_net"], "treatment_net": p["treatment_net"]}
            for p in baseline_winners_ranked
        ],
        "positive_diff_share_excluding_top5_diffs": positive_diff_excl_top5_share,
        "ci95_bootstrap_spec": {"method": "cluster_block_bootstrap", "n_boot": 4000, "seed": 42, "alpha": 0.05, "block_key": "symbol|utc_day(entry bar open ts)"},
        "natural_lifecycle_sensitivity": {
            "n_closed_both": len(nat_diffs),
            "mean_natural_diff": st.mean(nat_diffs) if nat_diffs else None,
            "sum_natural_diff": sum(nat_diffs) if nat_diffs else None,
            "note": "自然生命周期完全闭合为并列敏感性；右删失样本未纳入该敏感性均值",
        },
        "by_stratum": by_stratum,
        "status": ("EXPLORATORY_ADVANTAGE_ONLY" if advantage else "NOT_ESTABLISHED"),
        "oos_formal_status": "NOT_ESTABLISHED",
        "status_note": "历史窗口含镜像 50U 小仓与非重叠 S2 5 对集中贡献，且历史装置曾受 payload.exit_mode 污染，只能作探索性证据；H3 需在新 v2 窗口重新攒样本。",
    }


def cluster_bootstrap_p_value(
    values: Sequence[float],
    block_ids: Sequence[str],
    *,
    n_boot: int = 10000,
    seed: int = 20261226,
) -> dict[str, Any]:
    """簇级 bootstrap 双侧 p 值（与预注册规则一致：min(1, 2*min(P(mean<=0), P(mean>=0)))）。

    每次重抽有放回地抽簇键，纳入被抽中簇的全部观测并计算总均值；簇结构不被拆散。
    """
    import random as _random

    groups: dict[str, list[float]] = collections.defaultdict(list)
    for v, b in zip(values, block_ids):
        groups[str(b)].append(float(v))
    keys = sorted(groups.keys())
    if not keys:
        return {"p_value": None, "point_mean": None, "n_blocks": 0, "n_boot": 0, "seed": seed, "method": "cluster_bootstrap_two_sided"}
    point_mean = sum(sum(v) for v in groups.values()) / sum(len(v) for v in groups.values())
    prepped = [(sum(groups[k]), len(groups[k])) for k in keys]
    rng = _random.Random(seed)
    n_le, n_ge = 0, 0
    m = len(prepped)
    for _ in range(int(n_boot)):
        tot, cnt = 0.0, 0
        for _j in range(m):
            s, c = prepped[rng.randrange(m)]
            tot += s
            cnt += c
        bm = tot / cnt if cnt else 0.0
        if bm <= 0.0:
            n_le += 1
        if bm >= 0.0:
            n_ge += 1
    p_two = min(1.0, 2.0 * min(n_le / n_boot, n_ge / n_boot))
    return {
        "p_value": p_two,
        "point_mean": point_mean,
        "n_blocks": len(keys),
        "n_boot": int(n_boot),
        "seed": seed,
        "method": "cluster_bootstrap_two_sided",
        "frac_boot_mean_le_0": n_le / n_boot,
        "frac_boot_mean_ge_0": n_ge / n_boot,
    }
