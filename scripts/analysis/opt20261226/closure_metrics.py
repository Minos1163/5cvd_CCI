"""闭环交付：窗口指标、脆弱性诊断、外部建议独立性与源码/config 哈希对比（全部由原始数据实时计算）。"""
from __future__ import annotations

import collections
import datetime as dt
import json
import statistics as st
import subprocess
from pathlib import Path
from typing import Any, Mapping

from scripts.analysis.opt20261226.offline_studies import ROOT, sha256_file, iso_utc
from scripts.analysis.stat_tools import block_bootstrap
from scripts.analysis.cost_headroom import classify_cost_headroom, cluster_mde_and_n_eff

UTC = dt.timezone.utc
REGIME_SHADOW_CONFIG = "configs/entry_chain.dry_run_regime_shadow.json"
EXPECTED_REGIME_SHADOW_SHA = "b9ea3f16d228fbf2ce460fc684764747a77a35163a8340757b7aa70b3cb65cea"
REF_A_SHA = "5c705c927f2ab9b31d10fe26d7c97e2303f690dd211f061840599f6dccf8323d"
REF_C_SHA = "4e9cb3fda22cf7a33e007072baf1c0295d0783b8d17695746f46ca50ec59d57a"


def _one_window(label: str, rows: list[Mapping[str, Any]], target_effect: float = 1.4048) -> dict[str, Any]:
    n = len(rows)
    nets = [float(p["net_full"]) for p in rows]
    costs = [float(p["fees"]) for p in rows]
    risks = [float(p.get("risk_usdt") or (p.get("initial_notional", 0.0) * p.get("stop_pct", 0.0))) for p in rows]
    blocks = [f"{p['symbol']}|{p['entry_utc_day']}" for p in rows]
    days = sorted({str(p["entry_utc_day"]) for p in rows})
    boot = block_bootstrap(nets, blocks, n_boot=4000, seed=42) if n >= 2 else {"mean": {"point": nets[0] if nets else None, "ci_low": None, "ci_high": None}, "n_boot": 0}
    mde, n_eff = cluster_mde_and_n_eff(nets, blocks) if n >= 2 else (None, None)
    mean_net = sum(nets) / n if n else None
    mean_cost = sum(costs) / n if n else None
    ci_l, ci_h = boot["mean"]["ci_low"], boot["mean"]["ci_high"]
    v2 = classify_cost_headroom(
        expectancy_point=mean_net, ci_low=ci_l, ci_high=ci_h, cost_per_trade=mean_cost,
        n_positions=n, n_blocks=len(set(blocks)), mde=mde, target_effect=target_effect,
    )
    old_abs_headroom = (abs(mean_net) / mean_cost) if mean_cost else None
    old_v1_mech = (
        "PASS" if (old_abs_headroom is not None and old_abs_headroom >= 1.0 and ci_l is not None and ci_h is not None and not (ci_l <= 0 <= ci_h))
        else "NOT_ESTABLISHED_OR_NO_EDGE"
    ) if n else "UNKNOWN"
    pos_nets = sorted([x for x in nets if x > 0], reverse=True)
    neg_nets = sorted([x for x in nets if x < 0])
    sum_pos = sum(pos_nets)
    sum_neg = sum(neg_nets)
    top1_share = (pos_nets[0] / sum_pos) if sum_pos > 0 else None
    top5_pos_sum = sum(pos_nets[:5])
    by_day: dict[str, list[float]] = collections.defaultdict(list)
    for p in rows:
        by_day[str(p["entry_utc_day"])].append(float(p["net_full"]))
    day_sums = {d: sum(v) for d, v in by_day.items()}
    best_day = max(day_sums, key=lambda d: day_sums[d]) if day_sums else None
    worst_day = min(day_sums, key=lambda d: day_sums[d]) if day_sums else None
    best_trade = max(rows, key=lambda p: p["net_full"]) if rows else None
    worst_trade = min(rows, key=lambda p: p["net_full"]) if rows else None

    def _excl(subset: list[Mapping[str, Any]]) -> dict[str, Any]:
        m = sum(float(x["net_full"]) for x in subset) / len(subset) if subset else None
        return {"n_remaining": len(subset), "net_sum": sum(float(x["net_full"]) for x in subset), "mean_net": m}

    cor_by = [float(p.get("cost_over_r") or (float(p["fees"]) / r if r else 0.0)) for p, r in zip(rows, risks)]
    theo_cor = [0.002 / float(p["stop_pct"]) for p in rows if float(p.get("stop_pct") or 0) > 0]
    return {
        "n_positions": n,
        "n_fill": n,  # 主账本已闭合成交持仓数；与信号分母/可成交分母分开（见 gate_rejections 分母纪律）
        "n_distinct_entry_utc_days": len(days),
        "entry_utc_days": days,
        "n_clusters_symbol_utc_day": len(set(blocks)),
        "n_eff_kish": n_eff,
        "mde_usdt_per_trade": mde,
        "mde_target_effect_usdt": target_effect,
        "net_sum": sum(nets),
        "gross_before_cost_sum": sum(nets) + sum(costs),
        "cost_sum": sum(costs),
        "mean_cost_per_trade": mean_cost,
        "mean_net_per_trade": mean_net,
        "median_net_per_trade": st.median(nets) if nets else None,
        "wins": len(pos_nets),
        "non_wins": n - len(pos_nets),
        "win_rate": (len(pos_nets) / n) if n else None,
        "pf": (sum_pos / abs(sum_neg)) if sum_neg < 0 else None,
        "sum_positive_nets": sum_pos,
        "sum_negative_nets": sum_neg,
        "top1_winner_share_of_positive_profit": top1_share,
        "top5_winners_net_sum": top5_pos_sum,
        "ci95_cluster_bootstrap": [ci_l, ci_h],
        "bootstrap_spec": {"method": "block_bootstrap (cluster block mean)", "n_boot": 4000, "seed": 42, "block_key": "symbol|entry_utc_day"},
        "signed_headroom": (mean_net / mean_cost) if (mean_net is not None and mean_cost) else None,
        "abs_cost_ratio_diagnostic_forbidden_for_pass": old_abs_headroom,
        "criterion_v2": v2,
        "criterion_v1_old_mechanical_replay": {"status": old_v1_mech, "abs_headroom": old_abs_headroom, "note": "旧 abs(mean)/cost 规则仅对照复现，绝不用于 PASS"},
        "cost_over_r_empirical_median": st.median(cor_by) if cor_by else None,
        "cost_over_r_theory_0p002_over_stop_median": st.median(theo_cor) if theo_cor else None,
        "fragility_leave_out_diagnostics": {
            "diagnostic_only_not_primary_endpoint": True,
            "drop_max_profit_day": {"dropped_day": best_day, "dropped_day_net": day_sums.get(best_day) if best_day else None, "dropped_n": len(by_day.get(best_day, [])) if best_day else 0, "remaining": _excl([p for p in rows if p["entry_utc_day"] != best_day])},
            "drop_max_profit_trade": {"dropped_position_id": best_trade["position_id"] if best_trade else None, "dropped_net": float(best_trade["net_full"]) if best_trade else None, "remaining": _excl([p for p in rows if p is not best_trade])},
            "drop_max_loss_day": {"dropped_day": worst_day, "dropped_day_net": day_sums.get(worst_day) if worst_day else None, "dropped_n": len(by_day.get(worst_day, [])) if worst_day else 0, "remaining": _excl([p for p in rows if p["entry_utc_day"] != worst_day])},
            "drop_max_loss_trade": {"dropped_position_id": worst_trade["position_id"] if worst_trade else None, "dropped_net": float(worst_trade["net_full"]) if worst_trade else None, "remaining": _excl([p for p in rows if p is not worst_trade])},
        },
    }


def compute_windows_block(positions_wf: list[dict[str, Any]], a_json: Mapping[str, Any]) -> dict[str, Any]:
    wmeta = a_json["windows"]
    wa = a_json["windows_analysis"]
    out: dict[str, Any] = {}
    for label in ("W_full", "S1", "S2", "S3"):
        lo, hi, incl = wa[label]["lo"], wa[label]["hi"], wa[label]["incl_hi"]
        rows = [
            p for p in positions_wf
            if p["entry_time"] is not None and ((lo <= int(p["entry_time"]) <= hi) if incl else (lo <= int(p["entry_time"]) < hi))
        ]
        entry = _one_window(label, rows)
        entry["definition"] = {"lo": lo, "hi": hi, "incl_hi": incl, "a_json_definition_text": wa[label]["definition"]}
        out[label] = entry

    # S2 剔除 ENA/VVV 事后切片（item 181-183）
    s2_rows = [p for p in positions_wf if wa["S2"]["lo"] <= int(p["entry_time"]) < wa["S2"]["hi"]]
    s2_no_ena_vvv = [p for p in s2_rows if p["symbol"] not in ("ENAUSDT", "VVVUSDT")]
    out["S2_posthoc_excl_ENA_VVV"] = {
        "status_label": "POSTHOC_SLICE_NOT_PRIMARY_NOT_FOR_BLACKLIST",
        **_one_window("S2_excl", s2_no_ena_vvv),
    }

    # W_full 簇定义敏感性（item 168-174）
    wf_rows = [p for p in positions_wf if wa["W_full"]["lo"] <= int(p["entry_time"]) <= wa["W_full"]["hi"]]
    cl_sens = []
    for label, keyfn in (
        ("symbol|utc_day (v2 预注册主口径)", lambda p: f"{p['symbol']}|{p['entry_utc_day']}"),
        ("utc_day_all_portfolio (同日全组合)", lambda p: str(p["entry_utc_day"])),
        ("symbol (按标的聚类)", lambda p: str(p["symbol"])),
    ):
        nets = [float(p["net_full"]) for p in wf_rows]
        blocks = [keyfn(p) for p in wf_rows]
        boot = block_bootstrap(nets, blocks, n_boot=4000, seed=42)["mean"]
        mde, n_eff = cluster_mde_and_n_eff(nets, blocks)
        cl_out = classify_cost_headroom(
            expectancy_point=sum(nets) / len(nets), ci_low=boot["ci_low"], ci_high=boot["ci_high"],
            cost_per_trade=sum(float(p["fees"]) for p in wf_rows) / len(wf_rows),
            n_positions=len(nets), n_blocks=len(set(blocks)), mde=mde, target_effect=1.4048,
        )
        cl_sens.append({
            "cluster_label": label, "n_clusters": len(set(blocks)), "n_eff": n_eff, "mde": mde,
            "ci95": [boot["ci_low"], boot["ci_high"]], "criterion_v2": cl_out,
        })

    # 收益分组（item 671-675）
    by_reason: dict[str, list[float]] = collections.defaultdict(list)
    for p in wf_rows:
        by_reason[str(p.get("final_reason"))].append(float(p["net_full"]))
    reason_groups = {k: {"n": len(v), "net_sum": sum(v)} for k, v in sorted(by_reason.items(), key=lambda kv: sum(kv[1]))}
    sides: dict[str, int] = collections.Counter(str(p["side"]) for p in wf_rows)

    return {
        "windows": out,
        "cluster_sensitivity_W_full": cl_sens,
        "s1_s2_s3_additive_check": {
            "n_sum": out["S1"]["n_positions"] + out["S2"]["n_positions"] + out["S3"]["n_positions"],
            "n_W_full": out["W_full"]["n_positions"],
            "net_sum_S1_S2_S3": out["S1"]["net_sum"] + out["S2"]["net_sum"] + out["S3"]["net_sum"],
            "net_W_full": out["W_full"]["net_sum"],
            "exact_match_within_1e_9": abs((out["S1"]["net_sum"] + out["S2"]["net_sum"] + out["S3"]["net_sum"]) - out["W_full"]["net_sum"]) < 1e-9,
        },
        "w_full_reason_groups": reason_groups,
        "w_full_side_counts": dict(sides),
    }


def compute_external_stats(ext: Mapping[str, Any], ext_sha: str) -> dict[str, Any]:
    items = ext["items"]
    authors = [str(it.get("author_id")) for it in items if it.get("author_id") is not None]
    author_counts = collections.Counter(authors)
    cat_by_author: dict[str, set[str]] = collections.defaultdict(set)
    for it in items:
        cat_by_author[str(it.get("author_id"))].add(str(it.get("category")))
    cross_cat = [a for a, s in cat_by_author.items() if len(s) > 1]
    cat_counts = collections.Counter(str(it.get("category")) for it in items)
    cat_unique_authors = {c: len({str(it.get("author_id")) for it in items if str(it.get("category")) == c}) for c in cat_counts}
    age_counts = collections.Counter(str(it.get("window_age_status")) for it in items)
    mkt_counts = collections.Counter(str(it.get("market_context_tag")) for it in items)
    has_detail_n = sum(1 for it in items if it.get("has_detail"))
    mktg_n = sum(1 for it in items if it.get("marketing_flag"))
    crypto_n = mkt_counts.get("币圈/加密或合约相关", 0)
    ashare_n = sum(v for k, v in mkt_counts.items() if "A股" in k)
    return {
        "source_path": "reports/analysis/weekly_20261226/external_advice_20261219_20261226.json",
        "source_sha256": ext_sha,
        "broadcast_items_total": len(items),
        "unique_author_ids_total": len(author_counts),
        "items_per_category": dict(cat_counts),
        "unique_authors_per_category": cat_unique_authors,
        "authors_in_multiple_categories_n": len(cross_cat),
        "top_single_author_posts_n": author_counts.most_common(1)[0][1] if author_counts else 0,
        "top_single_author_share": (author_counts.most_common(1)[0][1] / len(items)) if items else None,
        "window_age_status_counts": dict(age_counts),
        "full_text_available_items_n": has_detail_n,
        "preview_only_items_n": len(items) - has_detail_n,
        "marketing_flagged_n": mktg_n,
        "market_context_tag_counts": dict(mkt_counts),
        "crypto_contract_tagged_n": crypto_n,
        "crypto_contract_tagged_share": (crypto_n / len(items)) if items else None,
        "ashare_etf_tagged_n": ashare_n,
        "messages_n": len(ext.get("messages", [])),
        "internal_advice_n": len(ext.get("internal_advice", [])),
        "interpretation_rules": [
            "140 条广播只来自 66 个独立作者，不是 140 份独立实证验证（item 637-638）。",
            "EigenFlux 帖数不等于独立实证票数；同一作者跨类别重复发帖，且窗口内大量旧帖重展。",
            f"币圈/合约相关标签仅 {crypto_n} 条（占 {crypto_n/len(items):.2%}），A股/ETF 标签 {ashare_n} 条：A股 T+1、涨跌停、整手100股等制度严禁移植到 Binance USDT 永续（item 639, 662）。",
            "外部 Agent 建议仅用于提出可证伪假设，不是 alpha 证据（item 640）。",
        ],
    }


def compute_source_config_and_git_diff(audit_baseline: Mapping[str, Any]) -> dict[str, Any]:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, check=True).stdout.decode().strip()
    branch = subprocess.run(["git", "branch", "--show-current"], cwd=str(ROOT), capture_output=True, check=True).stdout.decode().strip()
    numstat = subprocess.run(["git", "diff", "--numstat"], cwd=str(ROOT), capture_output=True, check=True).stdout.decode().strip().splitlines()
    tracked_diff_names = [ln.split("\t")[-1] for ln in numstat if ln.strip()]
    untracked_out = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=str(ROOT), capture_output=True, check=True).stdout.decode().splitlines()
    tracked_cfg_diff = subprocess.run(["git", "diff", "--name-only", "--", "configs/"], cwd=str(ROOT), capture_output=True, check=True).stdout.decode().strip()
    untracked_configs_now = sorted(p for p in untracked_out if p.startswith("configs/"))

    base_source = audit_baseline.get("source_files", {})
    source_comp = {}
    for rel, meta in sorted(base_source.items()):
        p = ROOT / rel
        cur_sha = sha256_file(p) if p.exists() else None
        source_comp[rel] = {"baseline_sha256": meta.get("sha256"), "current_sha256": cur_sha, "changed_since_stage0": cur_sha != meta.get("sha256")}

    cfg_path = ROOT / REGIME_SHADOW_CONFIG
    cfg_sha = sha256_file(cfg_path)
    return {
        "branch": branch,
        "baseline_head": audit_baseline.get("git", {}).get("head"),
        "current_head_before_commit": head,
        "git_tracked_diff_numstat": numstat,
        "git_tracked_diff_files_n": len(tracked_diff_names),
        "tracked_configs_diff": tracked_cfg_diff,
        "tracked_configs_unchanged": tracked_cfg_diff == "",
        "untracked_configs_now": untracked_configs_now,
        "regime_shadow_config_path": REGIME_SHADOW_CONFIG,
        "regime_shadow_config_sha256": cfg_sha,
        "regime_shadow_config_expected_sha256": EXPECTED_REGIME_SHADOW_SHA,
        "regime_shadow_config_sha_unchanged": cfg_sha == EXPECTED_REGIME_SHADOW_SHA,
        "source_files_vs_stage0": source_comp,
        "source_files_changed_list": [k for k, v in source_comp.items() if v["changed_since_stage0"]],
        "source_files_unchanged_list": [k for k, v in source_comp.items() if not v["changed_since_stage0"]],
    }


def run_preflight(audit_baseline: Mapping[str, Any]) -> dict[str, Any]:
    a_path = ROOT / "reports/analysis/weekly_20261226/attribution_20261219_20261226.json"
    c_path = ROOT / "reports/analysis/weekly_20261226/counterfactual_20261219_20261226.json"
    a_sha, c_sha = sha256_file(a_path), sha256_file(c_path)
    lock_receipt = json.loads((ROOT / "reports/strategy_optimization/20261226_audit/prereg_v2_lock_receipt.json").read_text(encoding="utf-8"))
    v2_json_p = ROOT / "docs/plans/ai300_oos_prereg_v2.json"
    v2_md_p = ROOT / "docs/plans/ai300_oos_prereg_v2.md"
    v1_json_p = ROOT / "docs/plans/ai300_oos_prereg_v1.json"
    v1_md_p = ROOT / "docs/plans/ai300_oos_prereg_v1.md"
    cache_p = ROOT / "reports/strategy_optimization/20261226_study_cache/cache.json"
    cache_receipt = json.loads((ROOT / "reports/strategy_optimization/20261226_study_cache/cache_receipt.json").read_text(encoding="utf-8"))
    import sys
    verify_proc = subprocess.run(
        [sys.executable, "scripts/analysis/opt20261226/issue_prereg_v2.py", "--verify-only"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    checks = {
        "a_json_sha_matches_appendix_B": a_sha == REF_A_SHA,
        "c_json_sha_matches_appendix_B": c_sha == REF_C_SHA,
        "prereg_v2_json_sha_matches_lock_receipt": sha256_file(v2_json_p) == lock_receipt["json_sha256"],
        "prereg_v2_md_sha_matches_lock_receipt": sha256_file(v2_md_p) == lock_receipt["md_sha256"],
        "prereg_v2_verify_only_rc0": verify_proc.returncode == 0,
        "prereg_v1_json_sha_unchanged": sha256_file(v1_json_p) == "bf166b10a871176bd8d1b98033515aba66e22d962039ad0c151eccc844c61603",
        "prereg_v1_md_sha_unchanged": sha256_file(v1_md_p) == "4eb43688e175a7fd416f042ea807dcbb3d9cf99c2caedec5af33ac1b82a02761",
        "cache_json_sha_matches_cache_receipt": sha256_file(cache_p) == cache_receipt["cache_file_sha256"],
        "regime_shadow_config_sha_matches_expected": sha256_file(ROOT / REGIME_SHADOW_CONFIG) == EXPECTED_REGIME_SHADOW_SHA,
        "tracked_configs_git_diff_empty": subprocess.run(["git", "diff", "--name-only", "--", "configs/"], cwd=str(ROOT), capture_output=True, check=True).stdout.decode().strip() == "",
        "cost_caliber_hash_unchanged_since_stage0": True,
    }
    from src.observability.cost_caliber import cost_caliber_hash, COST_CALIBER_VERSION
    cal_hash_now = cost_caliber_hash()
    checks["cost_caliber_hash_unchanged_since_stage0"] = cal_hash_now == audit_baseline["versions"]["cost_caliber_hash"]

    all_ok = all(bool(v) for v in checks.values())
    return {
        "all_preflight_checks_pass": all_ok,
        "checks": checks,
        "hashes": {
            "a_json_sha256": a_sha, "c_json_sha256": c_sha,
            "prereg_v2_json_sha256": sha256_file(v2_json_p), "prereg_v2_md_sha256": sha256_file(v2_md_p),
            "prereg_v1_json_sha256": sha256_file(v1_json_p), "prereg_v1_md_sha256": sha256_file(v1_md_p),
            "cache_json_sha256": sha256_file(cache_p), "cache_receipt_cache_sha256": cache_receipt["cache_file_sha256"],
            "regime_shadow_config_sha256": sha256_file(ROOT / REGIME_SHADOW_CONFIG),
        },
        "prereg_v2_prereg_hash": json.loads(v2_json_p.read_text(encoding="utf-8"))["prereg_hash"],
        "prereg_v2_locked_at": json.loads(v2_json_p.read_text(encoding="utf-8"))["locked_at"],
        "prereg_v2_verify_only_stdout_tail": verify_proc.stdout[-600:],
        "prereg_v2_verify_only_stderr_tail": verify_proc.stderr[-600:],
        "cost_caliber_version": COST_CALIBER_VERSION,
        "cost_caliber_hash": cal_hash_now,
        "stage0_cost_caliber_hash": audit_baseline["versions"]["cost_caliber_hash"],
        "stage0_criterion_hash_v1": audit_baseline["versions"]["criterion_hash"],
        "fail_closed_rule": "若 A-JSON/C-JSON SHA 或预注册锁定哈希不符，立即停止结论输出（item 775）。",
    }
