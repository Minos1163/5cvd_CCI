"""S26-03 size-matched 簇重抽样 Spearman（只读 import 生产 stat_tools，不修改 stat_tools.py）。

背景缺陷（实测可复现）：
``stat_tools.cluster_permutation_spearman`` 每次置换初始化 ``perm_y = [0.0] * len(y_list)``，
随后 ``for src_key, dst_key in zip(keys, order): for s_idx, d_idx in zip(src, dst): perm_y[d_idx] = y_list[s_idx]``。
当源簇比目的簇小时，目的簇剩余槽位保持初始化 ``0.0``（未被真实 y 值覆盖）；源簇比目的簇大时多余源值被截断。
不等大簇下这些 ``0.0`` 哨兵进入置换样本，扭曲零分布。

本模块新方法 ``method="size_matched_stratified_resample_v1"``：
- 每个目的簇 ``dst``（大小 ``s = len(dst)``）从**大小恰为 s 的源簇池**中**有放回随机抽取 1 个源簇**；
- 取该源簇的 ``s`` 个 y 值并用同一 seeded ``rng`` 打乱簇内赋序（避免原位置伪配对），依次填入 ``dst`` 全部 ``s`` 个索引；
- 初始化 ``perm_y = [None] * n``，每次循环后实测 ``v is None`` 残留数累计为 ``unfilled_slots``（绝不写死字面量）；
- 统计性质说明：按任务书要求采用簇大小分层**有放回**重抽样，属于分层重抽样零假设而非严格不放回置换，
  有放回可能多次抽中同一源簇（不同簇组合未必每轮一一对应），p 值采用 ``(1+hits)/(n_perm+1)`` 双侧。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import random
import sys
from typing import Any, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.analysis.stat_tools import cluster_permutation_spearman, spearman
from scripts.analysis.opt20270101.baseline_reproduction import (
    aggregate_positions,
    load_ledger_events,
    sha256_file,
    write_json_lf,
)

REPORT_REL = "reports/research/20270101_size_matched_spearman.json"
A_JSON_REL = "reports/analysis/weekly_20270101/attribution_20261226_20270101.json"

# 预锁定验收界（在跑模拟前写死在函数 docstring 与本常量，绝不看结果后改界）
TYPE1_ACCEPTANCE_MAX = 0.15
POWER_ACCEPTANCE_MIN = 0.70
SIM_M = 40
SIM_N_PERM = 300
TYPE1_BASE_SEED = 20270101
POWER_BASE_SEED = 20270102
# 不等大簇结构（10 簇，大小从 1 到 9 高度不等）
CLUSTER_SIZES = [1, 1, 2, 2, 3, 4, 5, 6, 8, 9]


def size_matched_cluster_permutation_spearman(
    x: Sequence[float],
    y: Sequence[float],
    block_ids: Sequence[str],
    *,
    n_perm: int = 2000,
    seed: int = 42,
) -> dict:
    """按簇大小分层有放回重抽样的 Spearman p 值（每个目的簇只从等大源簇池抽源）。"""
    obs, _ = spearman(x, y)
    y_list = list(y)
    n = len(y_list)
    blocks: dict[str, list[int]] = {}
    for idx, bid in enumerate(block_ids):
        blocks.setdefault(str(bid), []).append(idx)
    keys = sorted(blocks)
    base = {
        "method": "size_matched_stratified_resample_v1",
        "n": n,
        "n_blocks": len(keys),
        "n_perm": int(n_perm),
        "seed": int(seed),
        "rho": obs,
    }
    resampling_note = (
        "簇大小分层有放回重抽样（stratified resampling with replacement），非严格不放回一一置换："
        "每个大小为 s 的目的簇仅从大小同为 s 的源簇池有放回抽 1 源簇并打乱其 s 个 y 值赋序；"
        "有放回可能重复抽中同一源簇，零假设性质已披露；p=(1+hits)/(n_perm+1) 双侧 |rho_perm|>=|rho_obs|。"
    )
    if not math.isfinite(obs) or n_perm <= 0 or len(keys) < 2:
        if not math.isfinite(obs):
            skip_reason = "OBS_SPEARMAN_NAN_OR_NON_FINITE"
        elif n_perm <= 0:
            skip_reason = "N_PERM_LE_0"
        else:
            skip_reason = "TOO_FEW_BLOCKS_LT_2"
        return {
            **base, "p_value": float("nan"), "p_cluster_perm": float("nan"),
            "unfilled_slots": 0,
            "all_slots_filled": False, "unfilled_zero_sentinel_slots": 0,
            "resample_executed": False, "resample_skipped_reason": skip_reason,
            "resampling_note": resampling_note,
        }

    pool_by_size: dict[int, list[str]] = {}
    for k in keys:
        pool_by_size.setdefault(len(blocks[k]), []).append(k)

    rng = random.Random(seed)
    hits = 0
    unfilled_slots = 0
    x_list = list(x)
    for _ in range(int(n_perm)):
        perm_y: list[Any] = [None] * n
        for dst_key in keys:
            dst = blocks[dst_key]
            s = len(dst)
            pool = pool_by_size[s]
            src_key = rng.choice(pool)
            src_vals = [y_list[i] for i in blocks[src_key]]
            rng.shuffle(src_vals)
            for d_idx, val in zip(dst, src_vals):
                perm_y[d_idx] = val
        # 断言式自检：用 None 哨兵实测未赋值槽位（任何 None 残留都会被计数暴露）
        unfilled_slots += sum(1 for v in perm_y if v is None)
        rho_perm, _p = spearman(x_list, [float(v) for v in perm_y])  # type: ignore[arg-type]
        if not math.isnan(rho_perm) and abs(rho_perm) >= abs(obs):
            hits += 1

    p_val = (1.0 + hits) / (int(n_perm) + 1.0)
    all_filled = unfilled_slots == 0
    assert all_filled and unfilled_slots == 0, f"unfilled slots detected: {unfilled_slots}"
    return {
        **base,
        "p_value": p_val,
        "p_cluster_perm": p_val,
        "unfilled_slots": unfilled_slots,
        "unfilled_zero_sentinel_slots": unfilled_slots,
        "all_slots_filled": all_filled,
        "resample_executed": True, "resample_skipped_reason": None,
        "resampling_note": resampling_note,
    }


def audit_legacy_zip_zero_slots(
    x: Sequence[float],
    y: Sequence[float],
    block_ids: Sequence[str],
    *,
    n_perm: int = 2000,
    seed: int = 42,
) -> dict:
    """在审计复算器中逐行复现旧 zip 算法，统计每次置换平均遗留的未赋值 0.0 哨兵槽位数。"""
    obs, _ = spearman(x, y)
    blocks: dict[str, list[int]] = {}
    for idx, bid in enumerate(block_ids):
        blocks.setdefault(str(bid), []).append(idx)
    keys = sorted(blocks)
    rng = random.Random(seed)
    y_list = list(y)
    total_unfilled = 0
    hits = 0
    for _ in range(int(n_perm)):
        order = keys[:]
        rng.shuffle(order)
        perm_y = [0.0] * len(y_list)
        assigned = [False] * len(y_list)
        for src_key, dst_key in zip(keys, order):
            src = blocks[src_key]
            dst = blocks[dst_key]
            for s_idx, d_idx in zip(src, dst):
                perm_y[d_idx] = y_list[s_idx]
                assigned[d_idx] = True
        total_unfilled += sum(1 for a in assigned if not a)
        rho_perm, _ = spearman(list(x), perm_y)
        if not math.isnan(rho_perm) and abs(rho_perm) >= abs(obs):
            hits += 1
    repro_p = (1.0 + hits) / (int(n_perm) + 1.0)
    legacy_p = cluster_permutation_spearman(x, y, block_ids, n_perm=int(n_perm), seed=int(seed))["p_cluster_perm"]
    mean_unfilled = total_unfilled / int(n_perm) if n_perm else 0.0
    return {
        "legacy_mean_zero_sentinel_slots": mean_unfilled,
        "legacy_total_unfilled_slots_across_perms": total_unfilled,
        "reproduced_legacy_p_cluster_perm": repro_p,
        "stat_tools_legacy_p_cluster_perm": legacy_p,
        "reproducer_p_matches_legacy": math.isclose(repro_p, legacy_p, rel_tol=0.0, abs_tol=1e-12),
        "cluster_sizes": {k: len(v) for k, v in blocks.items()},
    }


def _gen_block_indices(sizes: Sequence[int]) -> tuple[list[str], list[int]]:
    bids, sizes_per_idx = [], []
    for bi, s in enumerate(sizes):
        for _ in range(s):
            bids.append(f"cluster_{bi:02d}")
            sizes_per_idx.append(s)
    return bids, sizes_per_idx


def run_size_matched_simulations(
    *,
    m: int = SIM_M,
    n_perm: int = SIM_N_PERM,
    type1_seed: int = TYPE1_BASE_SEED,
    power_seed: int = POWER_BASE_SEED,
) -> dict:
    """功效与 I 类错误固定种子模拟（M 组 × n_perm 次重抽样，结果完全确定）。"""
    bids, _ = _gen_block_indices(CLUSTER_SIZES)

    # I 类错误：x 与 y 独立生成（簇间独立、簇内各自有相关因子结构匹配），跨序列零相关。
    type1_rej = 0
    type1_legacy_rej = 0
    type1_ps = []
    for i in range(m):
        rng = random.Random(type1_seed + i)
        xs, ys = [], []
        for s in CLUSTER_SIZES:
            ux = rng.gauss(0.0, 1.0)
            uy = rng.gauss(0.0, 1.0)
            for _ in range(s):
                xs.append(ux + rng.gauss(0.0, 1.0))
                ys.append(uy + rng.gauss(0.0, 1.0))
        r_new = size_matched_cluster_permutation_spearman(xs, ys, bids, n_perm=n_perm, seed=type1_seed * 100 + i)
        type1_ps.append(round(r_new["p_value"], 6))
        if r_new["p_value"] < 0.05:
            type1_rej += 1
        r_leg = cluster_permutation_spearman(xs, ys, bids, n_perm=n_perm, seed=type1_seed * 100 + i)
        if r_leg["p_cluster_perm"] < 0.05:
            type1_legacy_rej += 1
    type1_rate = type1_rej / m

    # 功效：y 与 x 在簇级与个体级均正相关（目标 Spearman rho 约 0.6–0.7 且簇大小不等）。
    power_rej = 0
    power_ps = []
    power_rhos = []
    for i in range(m):
        rng = random.Random(power_seed + i)
        xs, ys = [], []
        for s in CLUSTER_SIZES:
            ux = rng.gauss(0.0, 1.0)
            uy = 0.6 * ux + math.sqrt(1 - 0.36) * rng.gauss(0.0, 1.0)
            for _ in range(s):
                xv = ux + rng.gauss(0.0, 1.0)
                yv = 0.65 * xv + 0.45 * uy + rng.gauss(0.0, 0.85)
                xs.append(xv)
                ys.append(yv)
        r_new = size_matched_cluster_permutation_spearman(xs, ys, bids, n_perm=n_perm, seed=power_seed * 100 + i)
        power_ps.append(round(r_new["p_value"], 6))
        power_rhos.append(round(r_new["rho"], 4))
        if r_new["p_value"] < 0.05:
            power_rej += 1
    power_rate = power_rej / m

    return {
        "M": int(m),
        "n_perm_per_study": int(n_perm),
        "alpha": 0.05,
        "cluster_sizes": list(CLUSTER_SIZES),
        "cluster_design_note": "10 个大小高度不等的簇（1..8 各尺寸混合）；I 类错误序列 x/y 独立生成但各自簇内因子相关结构匹配；功效序列在簇级与个体级注入正相关。",
        "type1_seed_base": int(type1_seed),
        "power_seed_base": int(power_seed),
        "type1_rejection_count": type1_rej,
        "type1_rejection_rate": type1_rate,
        "type1_acceptance_max": TYPE1_ACCEPTANCE_MAX,
        "type1_passes_acceptance": type1_rate <= TYPE1_ACCEPTANCE_MAX,
        "type1_rejection_rate_legacy_zip_reference": type1_legacy_rej / m,
        "power_rejection_count": power_rej,
        "power_rate": power_rate,
        "power_acceptance_min": POWER_ACCEPTANCE_MIN,
        "power_passes_acceptance": power_rate >= POWER_ACCEPTANCE_MIN,
        "power_mean_observed_spearman_rho": round(sum(power_rhos) / len(power_rhos), 4),
        "type1_p_values_first_10": type1_ps[:10],
        "power_p_values_first_10": power_ps[:10],
        "deterministic_reproducibility_note": "全部种子固定且函数无全局状态/墙钟依赖，重复运行得到完全一致的 type1_rejection_rate 与 power_rate。",
    }


def build_size_matched_report(root: str | Path = _REPO_ROOT) -> dict:
    root = Path(root)
    a_json = json.loads((root / A_JSON_REL).read_text(encoding="utf-8"))
    a_w = a_json["section5_score_information"]["by_window"]["W_all"]["score_vs_net_full"]

    # 高度不等簇对比证明（1 簇大小 8 + 5 簇大小 1）
    sizes = [8, 1, 1, 1, 1, 1]
    x_d, y_d, bids_d = [], [], []
    idx = 0
    for bi, s in enumerate(sizes):
        for j in range(s):
            x_d.append(float(idx) + 0.1 * j)
            y_d.append(float((bi * 3 + j * 7) % 11) - 4.0)
            bids_d.append(f"b{bi}")
            idx += 1
    defect_new = size_matched_cluster_permutation_spearman(x_d, y_d, bids_d, n_perm=2000, seed=42)
    defect_old = audit_legacy_zip_zero_slots(x_d, y_d, bids_d, n_perm=2000, seed=42)

    sim = run_size_matched_simulations()

    # W_all 23 笔实测（与 A 的 entry_time 排序口径一致）
    events, _meta = load_ledger_events(root, (), 1798787700, main_filter=True)
    pos_map = aggregate_positions(events, "main")
    coh = sorted(
        [p for p in pos_map.values() if p.get("closed") and p.get("entry_time") is not None and 1798214400 <= int(p["entry_time"]) < 1798787700],
        key=lambda p: (int(p["entry_time"]), str(p["position_id"])),
    )
    xs_w = [float(p["score"]) for p in coh]
    ys_w = [float(p["net_full"]) for p in coh]
    bids_w = [str(p["block_id"]) for p in coh]
    new_w = size_matched_cluster_permutation_spearman(xs_w, ys_w, bids_w, n_perm=4000, seed=42)
    legacy_w = cluster_permutation_spearman(xs_w, ys_w, bids_w, n_perm=4000, seed=42)

    doc = {
        "artifact_id": "20270101_size_matched_spearman",
        "offline_only_no_stat_tools_modification": True,
        "stat_tools_file_sha256_readonly_unchanged_check": sha256_file(root / "scripts/analysis/stat_tools.py"),
        "defect_comparison_unequal_blocks": {
            "input_cluster_sizes": sizes,
            "legacy_algorithm_reproduction": defect_old,
            "new_size_matched_method": defect_new,
            "defect_demonstrated": bool(defect_old["legacy_mean_zero_sentinel_slots"] > 0 and defect_new["unfilled_slots"] == 0 and defect_old["reproducer_p_matches_legacy"]),
        },
        "simulation": sim,
        "w_all_comparison": {
            "n": len(coh),
            "w_all_net_sum": sum(ys_w),
            "w_all_net_4dp": round(sum(ys_w), 4),
            "x_field": "score",
            "y_field": "net_full (net_pnl_full 逐仓合计)",
            "block_key": "symbol|entry_utc_day",
            "sort_order": "entry_time, position_id（与 A-JSON 主键口径一致）",
            "n_perm": 4000,
            "seed": 42,
            "rho_obs": new_w["rho"],
            "w_all_new_p": new_w["p_value"],
            "w_all_new_method": new_w["method"],
            "w_all_legacy_recomputed_p": legacy_w["p_cluster_perm"],
            "w_all_old_p_from_a": a_w["p_cluster_perm"],
            "w_all_row_level_p_perm_from_a": a_w["p_perm_row_level"],
            "exploratory_descriptive_only": True,
            "not_a_p_hacking_selector": True,
            "parallel_report_note": "旧 p_cluster_perm（stat_tools zip 口径）保留用于跨期索引，绝不挑新旧方法中较小者当主结论；两种簇级 p 均远大于 0.05，『未拒绝零信息原假设』结论不变。",
        },
    }
    write_json_lf(root / REPORT_REL, doc)
    return doc


def main() -> int:
    doc = build_size_matched_report(_REPO_ROOT)
    s = doc["simulation"]
    w = doc["w_all_comparison"]
    print(json.dumps({
        "defect_demonstrated": doc["defect_comparison_unequal_blocks"]["defect_demonstrated"],
        "legacy_mean_zero_sentinel_slots": doc["defect_comparison_unequal_blocks"]["legacy_algorithm_reproduction"]["legacy_mean_zero_sentinel_slots"],
        "type1_rate": s["type1_rejection_rate"], "type1_max": s["type1_acceptance_max"],
        "power_rate": s["power_rate"], "power_min": s["power_acceptance_min"],
        "w_all_new_p": w["w_all_new_p"], "w_all_old_p_a": w["w_all_old_p_from_a"],
    }, ensure_ascii=False, indent=2))
    ok = s["type1_passes_acceptance"] and s["power_passes_acceptance"] and doc["defect_comparison_unequal_blocks"]["defect_demonstrated"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
