#!/usr/bin/env python
"""一次性签发 OOS 预注册 v2（docs/plans/ai300_oos_prereg_v2.{json,md}）。

纪律：
- 只在任何 OOS v2 窗口数据产生/读取之前运行一次；文件已存在则拒绝覆盖（--verify-only 只读校验）。
- v1 预注册文件只读引用其 SHA256，绝不改写。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.observability.cost_caliber import COST_CALIBER_VERSION, cost_caliber_hash
from src.observability.cost_rules import (
    COST_CRITERION_RULE_VERSION,
    COST_PASS_RULE_TEXT,
    DEFAULT_TARGET_EFFECT_USDT,
    MIN_BLOCKS,
)
from src.observability.criterion_registry import criterion_hash, criterion_metadata
from src.observability.market_data_health import DATA_GATE_VERSION
from src.observability.paper_trading import EXIT_REASON_SCHEMA_VERSION
from src.observability.reason_codes import REASON_SCHEMA_VERSION

JSON_PATH = ROOT / "docs/plans/ai300_oos_prereg_v2.json"
MD_PATH = ROOT / "docs/plans/ai300_oos_prereg_v2.md"

V1_SHA256 = {
    "docs/plans/ai300_oos_prereg_v1.json": "bf166b10a871176bd8d1b98033515aba66e22d962039ad0c151eccc844c61603",
    "docs/plans/ai300_oos_prereg_v1.md": "4eb43688e175a7fd416f042ea807dcbb3d9cf99c2caedec5af33ac1b82a02761",
}


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def canonical(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def prereg_hash_of(payload: dict) -> str:
    body = {k: v for k, v in payload.items() if k != "prereg_hash"}
    return hashlib.sha256(canonical(body)).hexdigest()


def build_payload(locked_at_dt: dt.datetime) -> dict:
    locked_iso = locked_at_dt.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    crit_meta = criterion_metadata()
    payload = {
        "prereg_version": "ai300-oos-prereg-v2-20261226",
        "prereg_hash_algorithm": "sha256(canonical_json_without_prereg_hash)",
        "locked_at": locked_iso,
        "locked_at_unix": int(locked_at_dt.timestamp()),
        "issued_before_oos_window_data_read": True,
        "oos_data_cutoff_observed_at_issue_unix": 1798257622,
        "supersedes_note": "并列新增 v2；不修改、不替代 v1 历史文件与 v1 已发布结果，v1 历史结论边界原样保留。",
        "v1_reference_sha256": dict(V1_SHA256),
        "safety_and_runtime_guardrails": {
            "paper_only": True,
            "orders_submitted_must_equal": 0,
            "exchange_mutation_enabled": False,
            "live_permission": False,
            "main_ledger_exit_mode_guard": "LOCKED_TO_CONFIG",
            "main_ledger_exit_mode_source": "config.paper_exit_mode",
            "ab_auto_switch_override_effect": "shadow_recommendation_only",
            "criterion_version": crit_meta["criterion_version"],
            "criterion_hash": crit_meta["criterion_hash"],
            "cost_caliber_version": COST_CALIBER_VERSION,
            "cost_caliber_hash": cost_caliber_hash(),
            "criterion_rule_version": COST_CRITERION_RULE_VERSION,
            "lifecycle_caliber_version": EXIT_REASON_SCHEMA_VERSION,
            "data_gate_version": DATA_GATE_VERSION,
            "reason_schema_version": REASON_SCHEMA_VERSION,
            "r19_hard_data_gate_enabled": False,
        },
        "cost_pass_rule_text": COST_PASS_RULE_TEXT,
        "h1_cost_gate": {
            "rule_version": COST_CRITERION_RULE_VERSION,
            "mean_gt": 0.0,
            "ci_low_gt": 0.0,
            "ci_high_gt": 0.0,
            "signed_headroom_formula": "mean(net_pnl_full) / mean(total_two_sided_cost)",
            "signed_headroom_min": 1.0,
            "abs_cost_ratio_usage": "abs_cost_ratio_diagnostic 仅诊断，禁止用于 PASS / readiness / LIVE 判定",
            "min_blocks": MIN_BLOCKS,
            "primary_cluster_key": "symbol|utc_day（按 entry_time 的 UTC 日期分桶）",
            "mde_max": DEFAULT_TARGET_EFFECT_USDT,
            "mde_formula": "(z_0.975 + z_0.80) * sd(cluster_means) / sqrt(n_eff_kish) = 2.80158521811217 * sd / sqrt(n_eff)",
            "funding_rule": {
                "allowed_funding_status_when_funding_required": ["MEASURED_OK", "STRESS_BOUND_OK", "NOT_APPLICABLE_PROVEN"],
                "measured_path": "若账本含 funding 实测记录则按实测资金费净额纳入净额与成本复核（funding_status=MEASURED_OK）",
                "stress_bound_path": "对每个跨越 8h 资金费时点的持仓，按 |名义价值| * 0.0003（3bps/8h）在最不利方向（永远计为额外成本，正 funding 收益不计）重算压力净额，压力净额下仍满足 mean>0/ci_low>0/signed_headroom>=1 则 funding_status=STRESS_BOUND_OK",
                "not_applicable_proof": "所有持仓 open_time 与 close_time 落在同一 8h 资金费区间 [00:00,08:00),[08:00,16:00),[16:00,24:00) UTC 内则记 NOT_APPLICABLE_PROVEN 并附时间戳审计",
                "unknown_handling": "funding_required=True 时 funding_status 为 UNKNOWN/NOT_RECORDED/None 或不在白名单 -> 不 PASS",
            },
        },
        "window": {
            "start_rule": "start_ts = 首个满足 open_time >= max(locked_at_unix, v2_restart_process_start_unix) 的 15m bar open_time（左闭）",
            "restart_identity_rule": "v2_restart_process_start_unix 取分支 20261226 代码在 VPS 重启后第一条 runtime.out process_start 行的时间戳（UTC），写入 run_manifest 并与本预注册 hash 绑定",
            "accrual_days": 14,
            "end_ts_formula": "end_ts = start_ts + 14 * 86400（entry_time 左闭右开 [start_ts, end_ts)）",
            "grace_period_hours_after_end": 48,
            "readout_ts_formula": "readout_ts = end_ts + 48*3600（最长持仓 max_hold_bars=32 根 15m = 8h，48h 宽限充分闭合；届时仍未闭合者按 end_ts 收盘价 MTM + 10bps 假设平仓成本计入，并单列标记 ADMIN_MTM_FALLBACK）",
            "stop_rule": "固定行政窗口：禁止因显著而提前停读、禁止因不足功效而事后延长窗口；14 天到期 + 48h 宽限后一次性读确认性结果；窗口内只允许 liveness/readiness 非确认性监控（INTERIM_MONITOR_NON_CONFIRMATORY），不得宣布 GO",
            "hard_min_blocks": MIN_BLOCKS,
            "underpowered_policy": "读数时若 n_blocks < 10 或 mde > target_effect -> verdict=UNDERPOWERED（既不记 PASS 也不记证伪 FALSIFIED）",
        },
        "cluster_sensitivity_and_beta": {
            "primary_cluster": "symbol|utc_day",
            "sensitivity_clusters": [
                "utc_day_all_portfolio（同一 UTC 日全部标的归为同一簇，检验跨标的同日共振）",
                "symbol（同一标的整窗合并为一簇）",
            ],
            "beta_residualized_sensitivity": "用每个持仓 entry_ts 之前 30 天（且严格早于 entry_ts 的已闭合 1h bar）估计其对 BTCUSDT 的对数收益 beta_i（仅历史窗口，PIT 安全）；残差收益 r_net_resid_i = net_i - beta_i * btc_ret_over_holding_usdt_i；BTC beta 代理本身标 evidence_label=BETA_PROXY（未做因子归因证明）",
            "pass_rule_for_sensitivities": "主口径 symbol|utc_day 与 UTC 日全组合簇敏感性方向一致（点估计符号与 CI 方向同时披露）；若主口径 PASS 但 UTC 日全组合簇 ci_low<=0，必须显式标注 CORRELATED_DAY_CLUSTER_FRAGILITY 且不得包装成无条件 LIVE 资格",
        },
        "confirmatory_family": {
            "hypotheses": ["H1", "H4", "H5"],
            "family_size": 3,
            "alpha": 0.05,
            "multiple_testing_method": "holm-step-down-v1（标准 step-down 单调校正）",
            "p_value_rule": "簇级 bootstrap（n_boot=10000, seed 预注册固定 20261226）双侧 p = min(1, 2*min(P_boot(mean<=0), P_boot(mean>=0)))；H1/H4/H5 均要求方向为正且 Holm 校正后 p_adj < 0.05",
            "H1": "主账本入场信号在 regime_shadow 既有参数下的净期望与成本余量（见 h1_cost_gate）；production 策略参数 0 改动",
            "H4": {
                "fixed_entry_source": "W_v2 内主账本实际开仓信号（冻结 symbol/side/entry_price/quantity/stop_pct/entry_ts/signal_id）",
                "control_profile": "legacy",
                "candidate_profile": "early_be_1r（唯一确认性保本变体：early_breakeven_enabled=True, trigger_r=1.0，其余与 legacy 完全一致）",
                "endpoint_primary": "固定行政随访 32 根 15m（8h）的 MTM 净价值（含建仓份额成本与假设平仓成本 10bps）",
                "endpoint_sensitivity": "自然生命周期闭合全腿 net_pnl_full（并列报告右删失数）",
                "fill_assumptions_both_reported": ["paper_stop_exact_legacy_order", "tp_first_and_open_gap_stress"],
                "pass_extra_conditions": "paired mean_diff ci_low>0 且 Holm p_adj<0.05 且 left_tail_5pct_diff >= -5 USDT 且 top5_right_tail_retention >= 0.5 且 mfe_mirage=False（随机时点同持有期安慰剂均值 < 0.5*真实改善）且 n_blocks>=10",
            },
            "H5": {
                "r_pct": 0.006,
                "r_pct_source": "configs/entry_chain.dry_run_regime_shadow.json 的既有 direct_risk_pct=0.006（非本轮收益拟合）",
                "baseline_sizing": "既有配置 sizing（risk_first_sizing_enabled=False：名义先按 equity*channel_risk_pct/stop_pct，再按 equity*max_single_trade_risk_pct/(stop_pct*leverage) 封顶）",
                "candidate_sizing": "risk_amt = equity * 0.006，qty = risk_amt / |entry_price - initial_stop_price|，stop_dist<=0 记 INVALID_STOP_DISTANCE 拒建并保留分母披露",
                "leverage_max_margin_cap": 4.0,
                "over_leverage_policy": "scale_down（事前冻结：名义超 equity*4 时等比缩量；绝不中途切换策略）",
                "endpoint_primary": "固定行政随访 32 根 15m（8h）MTM 净价值（同一路径同一入场时点）",
            },
        },
        "historical_windows_interpretation_boundaries": {
            "W_full": {
                "definition": "2026-12-19 00:00:00 至 2026-12-26 12:00:22 BJT（entry_time，lo=1797609600, hi=1798257622）",
                "known_facts": "n=26, net=-92.8033 USDT, signed_headroom=-2.0463, n_blocks=22；跨 3 个运行/池版本段（含 12-20 与 12-24 两次 process_start）",
                "boundary": "描述性归因基线，跨三个池版本且含装置污染，不得作为确认性 OOS；旧机械判据 abs 给出 PASS(2.0463) 系已修复缺陷",
            },
            "S1": {
                "definition": "[12-19 00:00:00, 12-20 23:21:35) BJT（lo=1797609600, hi=1797780095）",
                "known_facts": "n=6, net=-3.8633 USDT（12-20 重启前第一段）",
                "boundary": "历史子段、样本极小（n=6 < 10 簇门槛），仅作分段描述，不作独立确认",
            },
            "S2": {
                "definition": "[12-20 23:21:35, 12-25 06:02:14) BJT（lo=1797780095, hi=1798149734）",
                "known_facts": "n=15, net=-79.7084 USDT（最长单一进程段）",
                "boundary": "历史单进程段，但属已观测历史且规则/池已知、非事前锁定，标探索性（EXPLORATORY），不作确认性 OOS",
            },
            "S3": {
                "definition": "[12-25 06:02:14, 12-26 12:00:22] BJT（lo=1798149734, hi=1798257622）",
                "known_facts": "n=5（仅 4 个 symbol|utc_day 簇）, net=-9.2316 USDT",
                "boundary": "n_blocks=4 < 10，统计功效不足 -> UNDERPOWERED，不得包装成证伪也不得记为通过",
            },
        },
        "exploratory_and_excluded_items": {
            "exploratory_only": ["H6 stepSize/minNotional 三臂与成本/R 分层", "H7 新入池成员观察期（<3 次换池或 <15 簇一律 UNDERPOWERED）", "H8 冷却候选（带随机假止损时间戳安慰剂）", "H9 BTC beta 残差化（BETA_PROXY）"],
            "prohibited_shortcuts": [
                "禁止 ENA/VVV 或任何单一标的永久黑名单（除非走独立的正式池规则修订与 OOS 预注册）",
                "禁止直接收紧线上冷却时间或直接把生产 paper_exit_mode 切到 trend_capture",
                "禁止修改 v1 预注册文件、weekly_20261226 原始归因/反事实 JSON 或历史账本以美化结果",
            ],
        },
    }
    payload["prereg_hash"] = prereg_hash_of(payload)
    return payload


def render_markdown(p: dict) -> str:
    lines = [
        "# AI300 OOS 预注册 v2（2026-12-26 锁定）",
        "",
        f"- `prereg_version`: `{p['prereg_version']}`",
        f"- `locked_at`: `{p['locked_at']}`（unix `{p['locked_at_unix']}`）",
        f"- `prereg_hash`: `{p['prereg_hash']}`",
        f"- 签发时已观测账本截止 `timestamp=1798257622`（2026-12-26 12:00:22 BJT）；**本预注册在任何 OOS v2 窗口数据产生或读取之前锁定**。",
        "- v1 预注册文件保持不变（SHA256 见 JSON `v1_reference_sha256`），本文件并列新增，不覆盖历史。",
        "",
        "## 1. 安全与运行时硬约束",
        "- PAPER/dry-run only：`orders_submitted=0`、`exchange_mutation_enabled=false`、`live_permission=false`。",
        "- 主账本 exit_mode 锁定：`main_ledger_exit_mode_guard=LOCKED_TO_CONFIG`，`paper_exit_mode_override` 仅作 shadow 建议。",
        f"- 判据版本 `{p['safety_and_runtime_guardrails']['criterion_version']}`，criterion_hash=`{p['safety_and_runtime_guardrails']['criterion_hash']}`，cost_caliber_hash=`{p['safety_and_runtime_guardrails']['cost_caliber_hash']}`。",
        "- 不改任何生产策略参数（direct_threshold、止损/止盈宽度、杠杆、冷却、标的池、费率/滑点常数一律不动）。",
        "",
        "## 2. H1 有符号成本余量判据（与 cost_rules.COST_PASS_RULE_TEXT 逐字一致）",
        "",
        p["cost_pass_rule_text"],
        "",
        "### funding 预注册规则",
        f"- 实测路径：{p['h1_cost_gate']['funding_rule']['measured_path']}。",
        f"- 压力上界路径：{p['h1_cost_gate']['funding_rule']['stress_bound_path']}。",
        f"- 不适用证明：{p['h1_cost_gate']['funding_rule']['not_applicable_proof']}。",
        f"- 缺失处理：{p['h1_cost_gate']['funding_rule']['unknown_handling']}。",
        "",
        "## 3. OOS 窗口、停止规则与簇口径",
        f"- 起点：{p['window']['start_rule']}。",
        f"- 重启身份：{p['window']['restart_identity_rule']}。",
        f"- 长度：{p['window']['end_ts_formula']}；读数时点：{p['window']['readout_ts_formula']}。",
        f"- 停止规则：{p['window']['stop_rule']}。",
        f"- 功效规则：{p['window']['underpowered_policy']}。",
        f"- 主簇口径：`{p['cluster_sensitivity_and_beta']['primary_cluster']}`；敏感性簇：{'、'.join(p['cluster_sensitivity_and_beta']['sensitivity_clusters'])}。",
        f"- Beta 残差化敏感性（`BETA_PROXY`）：{p['cluster_sensitivity_and_beta']['beta_residualized_sensitivity']}。",
        f"- 敏感性约束：{p['cluster_sensitivity_and_beta']['pass_rule_for_sensitivities']}。",
        "",
        "## 4. 确认性假设家族（H1 + H4 + H5，Holm family-wise）",
        f"- Holm 家族：{p['confirmatory_family']['hypotheses']}，m={p['confirmatory_family']['family_size']}，alpha={p['confirmatory_family']['alpha']}，方法 `{p['confirmatory_family']['multiple_testing_method']}`。",
        f"- p 值规则：{p['confirmatory_family']['p_value_rule']}。",
        f"- **H1**：{p['confirmatory_family']['H1']}。",
        f"- **H4**（唯一保本候选）：control=`{p['confirmatory_family']['H4']['control_profile']}` vs candidate=`{p['confirmatory_family']['H4']['candidate_profile']}`；主终点 {p['confirmatory_family']['H4']['endpoint_primary']}；敏感性 {p['confirmatory_family']['H4']['endpoint_sensitivity']}；额外通过条件：{p['confirmatory_family']['H4']['pass_extra_conditions']}。",
        f"- **H5**（同风险预算 sizing）：冻结 `r_pct={p['confirmatory_family']['H5']['r_pct']}`（来源：{p['confirmatory_family']['H5']['r_pct_source']}）；超杠杆处理 `{p['confirmatory_family']['H5']['over_leverage_policy']}`（杠杆上限 `{p['confirmatory_family']['H5']['leverage_max_margin_cap']}`）；主终点 {p['confirmatory_family']['H5']['endpoint_primary']}。",
        "",
        "## 5. 历史窗口解释边界（不作确认性 OOS）",
    ]
    for k in ("W_full", "S1", "S2", "S3"):
        w = p["historical_windows_interpretation_boundaries"][k]
        lines.append(f"- **{k}**（{w['definition']}）：{w['known_facts']} → {w['boundary']}。")
    lines += [
        "",
        "## 6. 探索层与禁止捷径",
        f"- 探索层：{'、'.join(p['exploratory_and_excluded_items']['exploratory_only'])}。",
    ]
    for x in p["exploratory_and_excluded_items"]["prohibited_shortcuts"]:
        lines.append(f"- {x}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify-only", action="store_true")
    args = ap.parse_args()
    for rel, sha in V1_SHA256.items():
        actual = sha256_file(ROOT / rel)
        assert actual == sha, f"v1 prereg changed: {rel} {actual} != {sha}"
    if args.verify_only:
        payload = json.loads(JSON_PATH.read_text(encoding="utf-8"))
        assert payload["prereg_hash"] == prereg_hash_of(payload), "prereg_hash mismatch"
        assert payload["cost_pass_rule_text"] == COST_PASS_RULE_TEXT
        return 0
    if JSON_PATH.exists() or MD_PATH.exists():
        raise SystemExit("prereg v2 already exists; refusing to overwrite (use --verify-only)")
    locked_dt = dt.datetime.now(dt.timezone.utc)
    payload = build_payload(locked_dt)
    JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    JSON_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    MD_PATH.write_text(render_markdown(payload), encoding="utf-8")
    # 写后独立读回核验
    rb = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    assert rb["prereg_hash"] == prereg_hash_of(rb) == payload["prereg_hash"]
    receipt = {
        "locked_at": payload["locked_at"],
        "prereg_hash": payload["prereg_hash"],
        "json_sha256": sha256_file(JSON_PATH),
        "md_sha256": sha256_file(MD_PATH),
        "v1_sha256_unchanged": True,
    }
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
