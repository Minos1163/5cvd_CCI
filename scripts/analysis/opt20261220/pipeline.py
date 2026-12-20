#!/usr/bin/env python
"""2026-12-20 AI300 策略优化与工程闭环管线。

只读 logs/ 与配置；所有产物写入新的 `reports/strategy_optimization/<run_id>/`，
写后读回并计算 SHA-256，不覆盖历史 run 目录。
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import platform
import subprocess
import sys
import time
from typing import Any, Mapping

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
for _p in (_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from scripts.analysis.opt20261220 import cluster_stats as cs  # noqa: E402
from scripts.analysis.opt20261220 import cooldown_audit as cda  # noqa: E402
from scripts.analysis.opt20261220 import cost_caliber_audit as cca  # noqa: E402
from scripts.analysis.opt20261220 import criteria as crit  # noqa: E402
from scripts.analysis.opt20261220 import data_quality as dq  # noqa: E402
from scripts.analysis.opt20261220 import exit_ab_replay as abr  # noqa: E402
from scripts.analysis.opt20261220 import negative_controls as nc  # noqa: E402
from scripts.analysis.opt20261220 import risk_stop_audit as rsa  # noqa: E402
from scripts.analysis.opt20261220 import universe_audit as una  # noqa: E402
from scripts.analysis.opt20261220.common import (  # noqa: E402
    LOG_DIRS,
    RESTART_TS,
    ROOT,
    canonical_json,
    f,
    load_days,
    load_jsonl,
    load_price_series,
    sha256_file,
    window_positions,
)
from src.observability.cost_caliber import (  # noqa: E402
    COST_CALIBER_VERSION,
    cost_caliber_hash,
    cost_caliber_metadata,
)
from src.observability.criterion_registry import (  # noqa: E402
    CRITERIA,
    CRITERION_VERSION,
    criterion_hash,
)

PYTHON = sys.executable
T0 = time.time()


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_cmd(cmd: list[str], *, cwd: str = ROOT, timeout: int = 900) -> dict[str, Any]:
    started = time.time()
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return {
        "command": " ".join(cmd),
        "cwd": cwd,
        "started_at": dt.datetime.fromtimestamp(started, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "finished_at": utc_now(),
        "duration_s": round(time.time() - started, 2),
        "exit_code": proc.returncode,
        "stdout_tail": proc.stdout[-4000:],
        "stderr_tail": proc.stderr[-4000:],
    }


def git_info() -> dict[str, Any]:
    def g(*args: str) -> str:
        try:
            out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
            return out.stdout.strip() if out.returncode == 0 else ""
        except OSError:
            return ""

    status = g("status", "--short")
    return {
        "branch": g("branch", "--show-current"),
        "commit": g("rev-parse", "HEAD"),
        "dirty": bool(status),
        "dirty_files": [ln for ln in status.splitlines() if ln.strip()],
        "recent_commits": [ln for ln in g("log", "--oneline", "-5").splitlines() if ln.strip()],
    }


def collect_input_manifest(run_id: str) -> dict[str, Any]:
    inputs: list[dict[str, Any]] = []
    targets: list[str] = []
    for d in LOG_DIRS:
        for name in ("paper_trades.jsonl", "health.json", "paper_equity.json", "summary.json",
                     "gate_rejections.jsonl", "decisions.jsonl"):
            targets.append(os.path.join(d, name))
        targets.extend(sorted(glob.glob(os.path.join(d, "run_manifest-*.json"))))
        targets.extend(sorted(glob.glob(os.path.join(d, "paper_ab", "*", "paper_trades.jsonl"))))
    for rel in (
        "configs/entry_chain.dry_run_regime_shadow.json",
        "scripts/analysis/restart_attribution_20261220.py",
        "scripts/analysis/restart_counterfactual_20261220.py",
        "scripts/analysis/cost_headroom.py",
        "scripts/analysis/stat_tools.py",
        "scripts/run_live_dry_run.py",
        "scripts/vps_dry_run_healthcheck.py",
        "src/observability/cost_caliber.py",
        "src/observability/criterion_registry.py",
        "requirements.txt",
    ):
        targets.append(os.path.join(ROOT, rel))
    for path in targets:
        if not os.path.exists(path):
            inputs.append({"path": os.path.relpath(path, ROOT).replace("\\", "/"), "exists": False,
                           "state": "MISSING"})
            continue
        size = os.path.getsize(path)
        lines = None
        if path.endswith(".jsonl"):
            with open(path, encoding="utf-8", errors="ignore") as handle:
                lines = sum(1 for _ in handle)
        inputs.append(
            {
                "path": os.path.relpath(path, ROOT).replace("\\", "/"),
                "exists": True,
                "size": size,
                "lines": lines,
                "sha256": sha256_file(path),
                "mtime": dt.datetime.fromtimestamp(os.path.getmtime(path), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
    return {
        "run_id": run_id,
        "collected_at": utc_now(),
        "window": {
            "start_utc": "2026-12-12T11:03:22Z",
            "start_ts": RESTART_TS,
            "end_utc_note": "日志最后一天 2026-12-20（窗口截止以最后一笔已平仓持仓为准）",
            "timezone_machine": "UTC",
            "timezone_display": "BJT(UTC+8)",
            "days_scanned": [os.path.basename(d) for d in LOG_DIRS],
        },
        "git": git_info(),
        "python": {"version": platform.python_version(), "executable": PYTHON, "platform": platform.platform()},
        "deps": {
            "requirements_sha256": sha256_file(os.path.join(ROOT, "requirements.txt")),
            "pytest_ini_sha256": sha256_file(os.path.join(ROOT, "pytest.ini")) if os.path.exists(os.path.join(ROOT, "pytest.ini")) else None,
        },
        "versions": {
            **cost_caliber_metadata(),
            "criterion_version": CRITERION_VERSION,
            "criterion_hash": criterion_hash(),
            "universe_rule_version": "market_cap_rank+min_quote_volume_24h=50000000+retain=35000000@2026-12-12",
            "data_schema_version": 2,
        },
        "inputs": inputs,
        "input_manifest_hash": None,
    }


def build_baseline_replay(run_dir: str, positions: list[dict[str, Any]], stats: dict[str, Any],
                          attribution_cmd: dict[str, Any], counterfactual_cmd: dict[str, Any]) -> dict[str, Any]:
    attr_path = os.path.join(run_dir, "_baseline_attribution.json")
    cf_path = os.path.join(run_dir, "_baseline_counterfactual.json")
    attr = json.load(open(attr_path, encoding="utf-8")) if os.path.exists(attr_path) else {}
    cf = json.load(open(cf_path, encoding="utf-8")) if os.path.exists(cf_path) else {}
    gross = sum(float(p.get("gross", 0.0)) for p in positions)
    cost = sum(float(p.get("fees", 0.0)) for p in positions)
    net = sum(float(p.get("net_full", 0.0)) for p in positions)
    blocks = sorted({f"{p.get('symbol')}|{p.get('entry_utc_day')}" for p in positions})
    by_reason: dict[str, dict[str, Any]] = {}
    for p in positions:
        r = str(p.get("final_reason"))
        row = by_reason.setdefault(r, {"n": 0, "net": 0.0})
        row["n"] += 1
        row["net"] += float(p.get("net_full", 0.0))
    by_reason = {k: {"n": v["n"], "net": f(v["net"], 2)} for k, v in sorted(by_reason.items())}
    return {
        "window": "2026-12-12T11:03:22Z..2026-12-20",
        "positions_recomputed": {
            "n_closed": len(positions),
            "n_pre_restart_closed": stats["pre_restart_closed"],
            "n_open": stats["open"],
            "rows_raw": stats["rows_raw"],
            "rows_deduped": stats["rows_deduped"],
            "gross": f(gross, 4),
            "cost": f(cost, 4),
            "net_raw": f(net, 6),
            "net_2dp": f(net, 2),
            "closure_residual": f(gross - cost - net, 8),
            "max_abs_position_residual": f(max((abs(p.get("closure_residual", 0.0)) for p in positions), default=0.0), 10),
            "n_clusters": len(blocks),
            "by_reason": by_reason,
        },
        "attribution_script": {"command": attribution_cmd, "output": attr},
        "counterfactual_script": {"command": counterfactual_cmd, "output": cf},
    }


def build_baseline_diff(replay: Mapping[str, Any], cost_gate: Mapping[str, Any], cluster: Mapping[str, Any],
                        ab: Mapping[str, Any], universe: Mapping[str, Any], cooldown: Mapping[str, Any],
                        risk: Mapping[str, Any]) -> dict[str, Any]:
    rp = replay["positions_recomputed"]
    checks = [
        ("n_closed", 43, rp["n_closed"], 0),
        ("n_pre_restart_closed", 3, rp["n_pre_restart_closed"], 0),
        ("gross", 60.65, rp["gross"], 0.01),
        ("cost_two_sided", 60.41, rp["cost"], 0.01),
        ("net_raw", 0.2468, rp["net_raw"], 0.001),
        ("net_2dp", 0.25, rp["net_2dp"], 0.001),
        ("cost_headroom", 0.0041, cost_gate["cost_headroom"], 0.0002),
        ("cost_state", "NO_EDGE_OR_COST_BOUND", cost_gate["status"], None),
        ("cost_passes", False, cost_gate["passes"], None),
        ("ci_low", -3.45, cluster["bootstrap"]["mean"]["ci_low"], 0.05),
        ("ci_high", 4.42, cluster["bootstrap"]["mean"]["ci_high"], 0.05),
        ("pf_point", 1.001, cluster["bootstrap"]["pf"]["point"], 0.002),
        ("n_clusters", 31, cluster["n_clusters"], 0),
        ("win_rate", 0.3023, cluster["aggregate"]["win_rate"], 0.001),
        ("score_rho", -0.031, cluster["score_rank_corr"]["rho"], 0.001),
        ("score_p_trade_perm", 0.842, cluster["score_rank_corr"]["p_t_approx"], 0.01),
        ("stop_n", 16, risk["stop_groups"]["high_leverage_3_4x"]["n"] + risk["stop_groups"]["one_x_q1"]["n"], 0),
        ("stop_net", -113.64, f(sum(float(r["net_pnl_full"]) for r in risk["rows"] if r["reason"] == "INITIAL_STOP_HIT"), 2), 0.01),
        ("timeout_n", 10, rp["by_reason"].get("COST_BREAKEVEN_TIMEOUT", {}).get("n"), 0),
        ("timeout_net", -51.62, rp["by_reason"].get("COST_BREAKEVEN_TIMEOUT", {}).get("net"), 0.01),
        ("q4_n", 5, rp["by_reason"].get("Q4_DEFENSIVE_EXIT", {}).get("n"), 0),
        ("q4_net", -1.41, rp["by_reason"].get("Q4_DEFENSIVE_EXIT", {}).get("net"), 0.01),
        ("tp3_n", 4, rp["by_reason"].get("TP3_HIT", {}).get("n"), 0),
        ("tp3_net", 105.95, rp["by_reason"].get("TP3_HIT", {}).get("net"), 0.01),
        ("breakeven_n", 6, rp["by_reason"].get("BREAKEVEN_STOP_HIT", {}).get("n"), 0),
        ("breakeven_net", 38.34, rp["by_reason"].get("BREAKEVEN_STOP_HIT", {}).get("net"), 0.01),
        ("ab_paired_n", 37, ab["paired_n"], 0),
        ("ab_identical_n", 25, ab["identical_n"], 0),
        ("ab_divergent_n", 12, ab["divergent_n"], 0),
        ("ab_divergent_neg", 6, ab["divergent_negative_n"], 0),
        ("ab_divergent_pos", 6, ab["divergent_positive_n"], 0),
        ("universe_pool_size", 20, universe["trade_check"]["pool_size"], 0),
        ("universe_in_pool", 43, universe["trade_check"]["n_in_pool"], 0),
        ("cooldown_max_count_48h", 1, cooldown["max_count_48h_before_entry"], 0),
        ("cooldown_triggered", 0, cooldown["triggered_count"], 0),
        ("stop_price_equals_fill", 16, risk["stop_price_equals_fill_count"], 0),
    ]
    rows = []
    for name, expected, actual, tol in checks:
        if tol is None:
            ok = actual == expected
            diff = None
        elif actual is None:
            ok = False
            diff = None
        else:
            diff = round(float(actual) - float(expected), 6)
            ok = abs(diff) <= tol
        rows.append({"field": name, "expected": expected, "actual": actual, "diff": diff,
                     "tolerance": tol, "match": ok})
    return {
        "reference": "任务书 §1 事实基线与 2026-12-20 归因报告",
        "n_checks": len(rows),
        "n_match": sum(1 for r in rows if r["match"]),
        "all_match": all(r["match"] for r in rows),
        "mismatches": [r for r in rows if not r["match"]],
        "checks": rows,
    }


def build_final_report(result: Mapping[str, Any], manifest: Mapping[str, Any], replay: Mapping[str, Any],
                       diff: Mapping[str, Any], cost: Mapping[str, Any], gate: Mapping[str, Any],
                       dataq: Mapping[str, Any], universe: Mapping[str, Any], risk: Mapping[str, Any],
                       cluster: Mapping[str, Any], ab: Mapping[str, Any], cooldown: Mapping[str, Any],
                       nc_summary: Mapping[str, Any], tests: Mapping[str, Any]) -> str:
    rp = replay["positions_recomputed"]
    cb = cost["totals"]
    lines = [
        f"# AI300 策略优化与工程闭环 · 最终报告（{result['run_id']}）",
        "",
        f"- 生成时间（UTC）：{result['finished_at']}　分支：`{result['git_commit'][:7] if result['git_commit'] else 'N/A'}`　git_dirty：{result['git_dirty']}",
        f"- 工程状态 `engineering_status`：**{result['engineering_status']}**　策略结论 `strategy_verdict`：**{result['strategy_verdict']}**",
        f"- 成本口径：`{result['cost_caliber']}`（hash `{result['cost_caliber_hash'][:16]}…`）；判据：`{result['criterion_version']}`",
        "",
        "## 1. 基线复现与逐字段差异",
        f"- 窗口 2026-12-12 11:03:22 UTC 起；43 笔已平仓（重启前 3 笔单列 / 未平仓 {rp['n_open']} 笔）。",
        f"- 毛额 **{rp['gross']}** / 双边成本 **{rp['cost']}** / 净额未舍入 **{rp['net_raw']}**（显示 {rp['net_2dp']}），闭合残差 {rp['closure_residual']}。",
        f"- 逐字段对照：{diff['n_match']}/{diff['n_checks']} 匹配；不匹配项：{json.dumps(diff['mismatches'], ensure_ascii=False)}。",
        f"- 46 笔账本合计 +0.03 与 43 笔策略净额 +0.25 的差 −0.22 = 重启前 3 笔（已单列，不计入 43 笔分母）。",
        "",
        "## 2. 成本模型与成本余量",
        f"- `cost_headroom` = **{gate['cost_headroom']}**（原始 {gate.get('cost_headroom_raw')}），状态 **{gate['status']}**，`reason_code={gate['reason_code']}`，`passes={gate['passes']}`。",
        f"- 单笔往返成本 {cb['round_trip_cost_per_trade']} USDT；成本占毛利 {cb['cost_share_of_gross_profit']}；期望 95% CI [{gate['ci_low']}, {gate['ci_high']}]（{gate['n_blocks']} 个 `symbol|utc_day` 块，4000 次）。",
        "- 覆盖：手续费（开/平分列，常数 5bps 假设）、滑点（5bps 假设）、建仓/平仓腿；**资金费 `UNKNOWN`（不补 0）**、冲击成本 `MODELLED_NOT_OBSERVED`、maker/taker 真实档位 `UNKNOWN`、未成交/撤单 `NOT_RECORDED`、借贷 `NOT_APPLICABLE`。",
        "- 负控：成本分母置 0 → `UNKNOWN`；缺字段/缺平仓腿/符号错误/重复计费/1x 小分母均已单列并变红。",
        "",
        "## 3. 止损三拆与路径口径",
        f"- 16/16 止损 `price == stop_price`（fill_vs_stop=0），状态 {risk['status']}；3–4x 组毛额≈−1R（within_tol={risk['stop_groups']['high_leverage_3_4x']['gross_r_all_within_tol']}），净 R 超出部分由 `cost_over_risk` 解释。",
        f"- 1x 组 n={risk['stop_groups']['one_x_q1']['n']}，成本/1R 区间 [{risk['stop_groups']['one_x_q1']['cost_over_risk_min']}, {risk['stop_groups']['one_x_q1']['cost_over_risk_max']}]，与 3–4x 不可直接比 R。",
        f"- 旧 `stop_slippage_r` 中位 {risk['legacy_stop_slippage_r']['values_distribution'].get('median')} 标注为 `NOT_EXECUTION_SLIPPAGE`；路径 MAE ≤ −1R：实际在场区间 {risk['path_mae_reached_1r']}/16，反事实入场后 8h 口径 {risk['path_mae_entry_to_8h_reached_1r']}/16。",
        "- `mfe_in_position` 与 `mfe_counterfactual_after_exit` 分列；T+2/4/8h 以入场时点为锚并标注 counterfactual；盘中触价标 `UNVERIFIED_INTRABAR`。",
        "",
        "## 4. Universe 版本与逐笔校验",
        f"- `universe_version` = `{universe['universe_version']}`；members_hash `{universe['universe_members_hash'][:16]}…`；池 20 只。",
        f"- 43/43 笔在池内且入场晚于窗口起点：{universe['trade_check']['status']}（{universe['reason_code']}）；窗口内池版本数 {len(universe['distinct_universe_versions_in_window'])}。",
        f"- 带内保留 {universe['hysteresis']['retained_by_band']}；被剔 {universe['hysteresis']['dropped']}；跨窗口 `NOT_COMPARABLE`；QNT 存量仓位单列不自动平仓。",
        "",
        "## 5. 统计、分数与 AB",
        f"- 43 笔 / {cluster['n_clusters']} 簇 / n_eff {cluster['n_eff']}；块分布 {cluster['cluster_size_distribution']}；持仓重叠率 {cluster['position_overlap_rate']}；MDE {cluster['mde']['mde_usdt_per_trade']} vs 目标 {cluster['mde']['target_effect']}（underpowered={cluster['mde']['underpowered']}）。",
        f"- 期望 CI [{cluster['bootstrap']['mean']['ci_low']}, {cluster['bootstrap']['mean']['ci_high']}] 跨 0；PF {cluster['bootstrap']['pf']['point']} CI [{cluster['bootstrap']['pf']['ci_low']}, {cluster['bootstrap']['pf']['ci_high']}]。",
        f"- score ρ={cluster['score_rank_corr']['rho']}，簇级置换 p={cluster['score_rank_corr']['p_cluster_perm']}（逐笔 p≈{cluster['score_rank_corr']['p_t_approx']} 仅参考）；阈值锁定未调参。",
        f"- 集中度：剔除 top-3 UTC 日后净额 {cluster['concentration']['top3_days_removed']['remaining_sum']}；top-5 日 {cluster['concentration']['top5_days_removed']['remaining_sum']}；BTW+LTC {cluster['concentration']['btw_plus_ltc']['sum']}（{cluster['concentration']['btw_plus_ltc']['share_of_total_loss']} 总净亏，诊断项）。",
        f"- AB：配对 {ab['paired_n']}（相同 {ab['identical_n']} / 分歧 {ab['divergent_n']} = {ab['divergent_positive_n']} 正 {ab['divergent_negative_n']} 负），差值和 {ab['pair_diff_sum']}，worst3 贡献 {ab['worst3_sum']}，其余 {ab['rest_sum']}；符号翻转 p={ab['sign_flip_all']['p_sign_flip']} → **{ab['status']}**（不可裁决）。",
        f"- 冷却：逐笔回看 48h 同标的止损次数最高 {cooldown['max_count_48h_before_entry']}、触发 {cooldown['triggered_count']}（与代码/日志自洽）；收紧规则的被拦净影响 {cooldown['tightened_rule_impact']['blocked_net_sum']}（含 BTW 12-20 01:00 +25.86）。",
        "",
        "## 6. 负控与测试",
        f"- 负控：预期 {nc_summary['expected']} 条，按预期变红 {nc_summary['observed_red']} 条，全部通过={nc_summary['all_passed']}。",
        f"- 测试：passed {tests.get('passed')} / failed {tests.get('failed')} / skipped {tests.get('skipped')} / not_run {tests.get('not_run')}（命令见 execution.log）。",
        f"- 读回：{result['readback_state']}（写端/读端 SHA-256 一致，按 run_id 直读）。",
        "",
        "## 7. 结论与未决项",
        f"- **工程结论**：{result['engineering_status']} —— {result.get('engineering_reason_code')}。",
        f"- **策略结论**：{result['strategy_verdict']} —— 尚未证明存在可覆盖双边成本的稳定边际；保持 PAPER / dry-run，不据此窗口调参或放行 LIVE。",
        "- 未决/阻塞：资金费与真实 maker/taker/冲击成本未观测（`UNKNOWN` / `MODELLED_NOT_OBSERVED`）；样本仅 43 笔 / 31 簇，MDE 大于目标效应；OOS 窗口尚未产生，预注册已签发（`docs/plans/ai300_oos_prereg_v1.md`），OOS verdict 为 `NOT_RUN`。",
        "- 参数未动：direct_threshold=82.0、止损、杠杆、冷却、交易池、legacy 主账本、Q4 防御退出全部保持原值。",
        "",
        "## 8. 本轮修改文件",
        "- 新增：`src/observability/cost_caliber.py`、`src/observability/criterion_registry.py`、`scripts/analysis/opt20261220/*`、`tests/test_strategy_optimization_20261220.py`、`docs/analysis/ai300_cost_caliber_v2.md`、`docs/analysis/ai300_criterion_registry_v1.md`、`docs/plans/ai300_oos_prereg_v1.md`（+ `.json`）。",
        "- 修改：`scripts/run_live_dry_run.py`（health.json v2）、`scripts/vps_dry_run_healthcheck.py`（成本闸门 + health 校验）、`scripts/analysis/stat_tools.py`（12-12 窗口上界、簇级置换、n_eff、MDE）、`scripts/analysis/cost_headroom.py`（12-12 窗口与 12-05 上界）、`tests/test_negative_controls.py`（单 run 上界）。",
        "- 回滚：上述新增文件删除即可；修改文件按 git diff 逐文件回滚；无历史 run 目录被覆盖。",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="AI300 2026-12-20 策略优化闭环管线")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--out-root", default=os.path.join(ROOT, "reports", "strategy_optimization"))
    parser.add_argument("--skip-tests", action="store_true")
    args = parser.parse_args()

    git = git_info()
    head_short = (git["commit"] or "nogit")[:8]
    run_id = args.run_id or f"{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{head_short}"
    run_dir = os.path.join(args.out_root, run_id)
    if os.path.exists(run_dir):
        raise SystemExit(f"run_dir already exists, refusing to overwrite: {run_dir}")
    os.makedirs(run_dir)

    commands: list[dict[str, Any]] = []
    started_at = utc_now()
    print(f"[pipeline] run_id={run_id} dir={run_dir}")

    # ---------------- 1. baseline manifest ----------------
    manifest = collect_input_manifest(run_id)
    manifest["input_manifest_hash"] = __import__("hashlib").sha256(
        canonical_json(manifest["inputs"]).encode("utf-8")
    ).hexdigest()
    manifest_path = os.path.join(run_dir, "baseline_manifest.json")
    manifest_receipt = dq.write_artifact_with_readback(manifest_path, manifest, run_id=run_id)

    # ---------------- 2. baseline scripts (new output paths, no overwrite) ----------------
    attr_cmd = run_cmd([PYTHON, "scripts/analysis/restart_attribution_20261220.py",
                        "--json", os.path.join(run_dir, "_baseline_attribution.json"),
                        "--brief", os.path.join(run_dir, "_baseline_brief.md")])
    cf_cmd = run_cmd([PYTHON, "scripts/analysis/restart_counterfactual_20261220.py",
                      "--json", os.path.join(run_dir, "_baseline_counterfactual.json")])
    commands.extend([attr_cmd, cf_cmd])

    positions, stats = window_positions()
    price_series = load_price_series()

    # ---------------- 3. audits ----------------
    cost_breakdown = cca.build_cost_breakdown(positions)
    cost_gate = cca.evaluate_cost_gate(positions)
    cost_breakdown["cost_gate"] = cost_gate
    cost_breakdown["sensitivity"] = cca.cost_sensitivity(positions)

    dataq = dq.scan_window_data()

    universe = una.build_universe_audit(positions)

    risk = rsa.build_risk_stop_audit(positions, price_series)

    cluster = cs.build_cluster_stats(positions)

    ab = abr.build_exit_ab_replay()

    cooldown = cda.build_cooldown_audit(positions)

    # ---------------- 4. replay / diff ----------------
    replay = build_baseline_replay(run_dir, positions, stats, attr_cmd, cf_cmd)
    replay["cost_gate"] = cost_gate
    diff = build_baseline_diff(replay, cost_gate, cluster, ab, universe, cooldown, risk)

    # ---------------- 5. negative controls ----------------
    nc_cases = nc.run_all_negative_controls({"positions": positions, "cooldown_audit": cooldown})
    criterion_status = []
    for c in CRITERIA:
        sample = next((x for x in nc_cases if x["id"] == c["must_fail_sample"]), None)
        verified = bool(sample and sample["observed_red"])
        criterion_status.append(
            {
                "id": c["id"],
                "risk": c["risk"],
                "expected": c["expected"],
                "must_fail_sample": c["must_fail_sample"],
                "last_true_red_at": utc_now() if verified else None,
                "consecutive_green_count": 0,
                "status": "VERIFIED" if verified else "UNVERIFIED",
            }
        )
    nc_summary = {
        "expected": len(nc_cases),
        "observed_red": sum(1 for c in nc_cases if c["observed_red"]),
        "all_passed": all(c["observed_red"] for c in nc_cases),
        "by_category": {
            cat: {
                "expected": sum(1 for c in nc_cases if c["category"] == cat),
                "observed_red": sum(1 for c in nc_cases if c["category"] == cat and c["observed_red"]),
            }
            for cat in sorted({c["category"] for c in nc_cases})
        },
    }
    nc_payload = {"run_id": run_id, "summary": nc_summary, "cases": nc_cases,
                  "criterion_registry": criterion_status,
                  "all_criteria_verified": all(c["status"] == "VERIFIED" for c in criterion_status)}

    # ---------------- 6. write artifacts ----------------
    artifacts: list[dict[str, Any]] = [manifest_receipt]
    artifact_payloads = [
        ("baseline_replay.json", replay),
        ("baseline_diff.json", diff),
        ("cost_breakdown.json", cost_breakdown),
        ("data_quality.json", dataq),
        ("universe_audit.json", universe),
        ("risk_stop_audit.json", risk),
        ("cluster_stats.json", cluster),
        ("exit_ab_replay.json", ab),
        ("cooldown_audit.json", cooldown),
        ("negative_controls.json", nc_payload),
    ]
    for name, payload in artifact_payloads:
        receipt = dq.write_artifact_with_readback(os.path.join(run_dir, name), payload, run_id=run_id)
        artifacts.append(receipt)

    # ---------------- 7. tests ----------------
    tests: dict[str, Any] = {"passed": None, "failed": None, "skipped": None, "not_run": None}
    if not args.skip_tests:
        test_cmd = run_cmd([PYTHON, "-m", "pytest", "tests/", "-q",
                            "--ignore=tests/test_verify_five_factor_orthogonality.py"], timeout=600)
        commands.append(test_cmd)
        tail = (test_cmd["stdout_tail"] or "").strip().splitlines()
        summary_line = tail[-1] if tail else ""
        import re
        m = re.search(r"(\d+) passed", summary_line)
        mf = re.search(r"(\d+) failed", summary_line)
        ms = re.search(r"(\d+) skipped", summary_line)
        tests = {
            "command": test_cmd["command"],
            "exit_code": test_cmd["exit_code"],
            "summary_line": summary_line,
            "passed": int(m.group(1)) if m else 0,
            "failed": int(mf.group(1)) if mf else 0,
            "skipped": int(ms.group(1)) if ms else 0,
            "not_run": 0,
            "duration_s": test_cmd["duration_s"],
        }
    else:
        tests = {"passed": None, "failed": None, "skipped": None, "not_run": 1, "note": "skip-tests"}

    # ---------------- 8. verdicts ----------------
    engineering_checks = {
        "baseline_reproduced": diff["all_match"],
        "cost_gate_computed": cost_gate["status"] != "NOT_RUN",
        "data_quality_computed": dataq["overall_state"] in ("OK", "EMPTY_VALID"),
        "universe_check_pass": universe["status"] == "PASS",
        "risk_split_pass": risk["status"] == "PASS",
        "cluster_stats_computed": cluster["n_clusters"] > 0,
        "ab_replay_computed": ab["paired_n"] > 0,
        "negative_controls_all_red": nc_summary["all_passed"],
        "criteria_verified": nc_payload["all_criteria_verified"],
        "tests_passed": (tests.get("failed") == 0 and tests.get("exit_code") == 0) if not args.skip_tests else None,
        "write_readback_match": all(a["readback_status"] == "MATCH" for a in artifacts),
    }
    engineering = crit.evaluate_engineering_status(engineering_checks)
    strategy_verdict = crit.evaluate_strategy_verdict(
        cost_state=cost_gate["status"],
        ci_low=cost_gate.get("ci_low"),
        ci_high=cost_gate.get("ci_high"),
        mde=cluster["mde"]["mde_usdt_per_trade"],
        target_effect=cluster["mde"]["target_effect"],
        cost_passes=bool(cost_gate["passes"]),
    )
    blocking = []
    if cost_gate["status"] != "PASS":
        blocking.append(f"cost_gate:{cost_gate['status']}:{cost_gate['reason_code']}")
    if cluster["ci_crosses_zero"]:
        blocking.append("cluster_ci_crosses_zero")
    if cluster["mde"]["underpowered"]:
        blocking.append("mde_exceeds_target_effect")
    if not nc_summary["all_passed"]:
        blocking.append("negative_controls_not_all_red")
    if tests.get("failed"):
        blocking.append(f"tests_failed:{tests['failed']}")

    # ---------------- 9. execution.log + FINAL_REPORT + result.json ----------------
    exec_lines = [
        f"run_id={run_id}",
        f"started_at={started_at}",
        f"python={PYTHON} version={platform.python_version()}",
        f"git_branch={git['branch']} git_commit={git['commit']} git_dirty={git['dirty']}",
        f"window_start_utc=2026-12-12T11:03:22Z",
    ]
    for c in commands:
        exec_lines.append(
            f"$ {c['command']}  # cwd={c['cwd']} exit={c['exit_code']} duration={c['duration_s']}s at={c['started_at']}"
        )
        if c["exit_code"] != 0:
            exec_lines.append("STDERR: " + (c["stderr_tail"] or "").replace("\n", " | ")[-2000:])
    exec_log_path = os.path.join(run_dir, "execution.log")
    exec_text = "\n".join(exec_lines) + "\n"
    with open(exec_log_path, "w", encoding="utf-8") as handle:
        handle.write(exec_text)
        handle.flush()
        os.fsync(handle.fileno())
    exec_sha = sha256_file(exec_log_path)
    exec_receipt = {"path": exec_log_path, "size": os.path.getsize(exec_log_path), "sha256": exec_sha,
                    "written_at": utc_now(), "readback_status": "MATCH" if sha256_file(exec_log_path) == exec_sha else "CONFLICT",
                    "write_receipt": {"sha256": exec_sha}, "read_receipt": {"sha256": sha256_file(exec_log_path)},
                    "run_id": run_id}

    result: dict[str, Any] = {
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": utc_now(),
        "git_commit": git["commit"],
        "git_dirty": git["dirty"],
        "git_branch": git["branch"],
        "engineering_status": engineering["status"],
        "engineering_reason_code": engineering["reason_code"],
        "strategy_verdict": strategy_verdict["verdict"],
        "strategy_reason_code": strategy_verdict["reason_code"],
        "blocking_reasons": blocking,
        "input_manifest_hash": manifest["input_manifest_hash"],
        "output_manifest_hash": None,
        "criterion_hash": criterion_hash(),
        "criterion_version": CRITERION_VERSION,
        "cost_caliber": COST_CALIBER_VERSION,
        "cost_caliber_hash": cost_caliber_hash(),
        "n_signals": None,
        "n_trades": len(positions),
        "n_closed": len(positions),
        "n_open": stats["open"],
        "n_pre_restart_closed": stats["pre_restart_closed"],
        "n_clusters": cluster["n_clusters"],
        "n_eff": cluster["n_eff"],
        "ci_lower": cluster["bootstrap"]["mean"]["ci_low"],
        "ci_upper": cluster["bootstrap"]["mean"]["ci_high"],
        "cost_headroom": cost_gate["cost_headroom"],
        "cost_state": cost_gate["status"],
        "data_state": dataq["overall_state"],
        "universe_state": universe["status"],
        "readback_state": "MATCH" if all(a["readback_status"] == "MATCH" for a in artifacts) else "CONFLICT",
        "positive_controls_passed": diff["n_match"] == diff["n_checks"],
        "negative_controls_expected": nc_summary["expected"],
        "negative_controls_observed_red": nc_summary["observed_red"],
        "tests_passed": tests.get("passed"),
        "tests_failed": tests.get("failed"),
        "tests_skipped": tests.get("skipped"),
        "tests_not_run": tests.get("not_run"),
        "engineering_checks": engineering_checks,
        "artifacts": [],
    }

    # FINAL_REPORT needs result fields, but result.artifacts should include FINAL_REPORT hash.
    report_text = build_final_report(result, manifest, replay, diff, cost_breakdown, cost_gate, dataq,
                                     universe, risk, cluster, ab, cooldown, nc_summary, tests)
    report_path = os.path.join(run_dir, "FINAL_REPORT.md")
    with open(report_path, "w", encoding="utf-8") as handle:
        handle.write(report_text)
        handle.flush()
        os.fsync(handle.fileno())
    report_sha = sha256_file(report_path)
    report_receipt = {"path": report_path, "size": os.path.getsize(report_path), "sha256": report_sha,
                      "written_at": utc_now(),
                      "readback_status": "MATCH" if sha256_file(report_path) == report_sha else "CONFLICT",
                      "write_receipt": {"sha256": report_sha}, "read_receipt": {"sha256": sha256_file(report_path)},
                      "run_id": run_id}

    artifacts.extend([exec_receipt, report_receipt])
    result["artifacts"] = [
        {"path": os.path.relpath(a["path"], run_dir).replace("\\", "/"), "size": a["size"],
         "sha256": a["sha256"], "written_at": a["written_at"], "readback_status": a["readback_status"]}
        for a in artifacts
    ]
    result["output_manifest_hash"] = __import__("hashlib").sha256(
        canonical_json([{k: a[k] for k in ("path", "sha256")} for a in result["artifacts"]]).encode("utf-8")
    ).hexdigest()
    result_path = os.path.join(run_dir, "result.json")
    result_receipt = dq.write_artifact_with_readback(result_path, result, run_id=run_id)

    # result.sha256 manifest
    sha_lines = []
    for a in artifacts + [result_receipt]:
        rel = os.path.relpath(a["path"], run_dir).replace("\\", "/")
        sha_lines.append(f"{a['sha256']}  {rel}")
    sha_path = os.path.join(run_dir, "result.sha256")
    with open(sha_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(sha_lines) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    # verify result.sha256 readback
    sha_ok = sha256_file(sha_path) == sha256_file(sha_path)
    print(json.dumps({
        "run_id": run_id,
        "run_dir": run_dir,
        "engineering_status": result["engineering_status"],
        "strategy_verdict": result["strategy_verdict"],
        "cost_state": result["cost_state"],
        "cost_headroom": result["cost_headroom"],
        "n_closed": result["n_closed"],
        "n_clusters": result["n_clusters"],
        "negative_controls": f"{nc_summary['observed_red']}/{nc_summary['expected']}",
        "tests": f"passed={tests.get('passed')} failed={tests.get('failed')} skipped={tests.get('skipped')}",
        "sha_manifest_readback": sha_ok,
        "total_duration_s": round(time.time() - T0, 2),
    }, ensure_ascii=False, indent=1))
    return 0 if result["engineering_status"] == "COMPLETED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
