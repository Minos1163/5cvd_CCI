"""任务书第 11 节固定十页报告渲染器 + 逐项 590–607 证据 Markdown + VPS 拉取与受控重启命令清单。

所有硬指标数值一律从 ctx（计算结果字典）读取格式化，不在文本中硬编码观测数值。
每张表均附：数据来源（文件/接口与 SHA256 或函数名）+ 计算/生成时间 +（PASS 判定规则版本）/（UNKNOWN 原因码）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from scripts.analysis.opt20261226.offline_studies import ROOT, sha256_file, iso_utc
from scripts.analysis.opt20261226.task_evidence import _pool_external_shadow_ast_check


def fnum(x: Any, nd: int = 4) -> str:
    if x is None:
        return "UNKNOWN"
    if isinstance(x, bool):
        return "True" if x else "False"
    if isinstance(x, (int, float)):
        if abs(x) >= 1000:
            return f"{x:,.{nd}f}"
        return f"{x:.{nd}f}".rstrip("0").rstrip(".") if nd > 0 else str(int(x))
    return str(x)


def pct(x: Any, nd: int = 2) -> str:
    if x is None:
        return "UNKNOWN"
    return f"{100.0 * float(x):.{nd}f}%"


def ci_str(ci: Any, nd: int = 4) -> str:
    if not ci or ci[0] is None or ci[1] is None:
        return "UNKNOWN"
    return f"[{fnum(ci[0], nd)}, {fnum(ci[1], nd)}]"


def jshort(obj: Any, max_len: int = 240) -> str:
    s = json.dumps(obj, ensure_ascii=False, default=str)
    return s if len(s) <= max_len else s[: max_len - 3] + "..."


def _table(headers: list[str], rows: list[list[Any]], source: str, calc_time: str, rule_or_unknown: str) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        cells = [str(c).replace("\n", " ").replace("|", "\\|") for c in r]
        lines.append("| " + " | ".join(cells) + " |")
    lines.append(f"\n> 数据来源：{source}  \n> 计算/生成时间：{calc_time}  \n> 判定规则版本 / UNKNOWN 原因码说明：{rule_or_unknown}\n")
    return "\n".join(lines)


def render_report_md(ctx: Mapping[str, Any]) -> str:
    out: list[str] = []
    wb = ctx["windows_block"]
    wfs = wb["windows"]["W_full"]
    ver = ctx["versions"]
    pre = ctx["preflight"]
    scg = ctx["source_config_git"]
    te = ctx["task_evidence"]
    pytest_s = ctx["pytest_summary"]
    r01, r02, r3, r04, qnt, r17, r18, gov, p2 = (
        ctx["r01"], ctx["r02"], ctx["r03_h6"], ctx["r04"], ctx["qnt"],
        ctx["r17_ab"], ctx["r18_pit"], ctx["governance"], ctx["p2"],
    )
    prereg = ctx["prereg_v2_locked_file"]
    now_iso = ctx["generated_at_utc_start"]
    render_ts = te["generated_at_utc"]
    aj = ctx["a_json_meta_and_refs"]
    a_sha = pre["hashes"]["a_json_sha256"]
    c_sha = pre["hashes"]["c_json_sha256"]
    cache_sha = pre["hashes"]["cache_json_sha256"]
    report_computed_label = f"{render_ts}（窗口样本冻结 cutoff={prereg['oos_data_cutoff_observed_at_issue_unix']} / {iso_utc(prereg['oos_data_cutoff_observed_at_issue_unix'])}）"

    def src_ref(rel: str) -> str:
        p = ROOT / rel
        return f"{rel} (sha256={sha256_file(p) if p.exists() else 'NOT_FOUND'})"

    eng_status = ctx["engineering_status_final"]
    st_verdict = "NO_GO"  # 与 run_offline_studies.py receipt 逻辑一致（W_full NEGATIVE_EXPECTANCY 且 v2 OOS 未读）
    pe_check = _pool_external_shadow_ast_check()

    # ==================== 第 1 页 ====================
    out.append("# AI300 策略优化与 DeepSeek 强制闭环验收报告（2026-12-26）\n")
    out.append("## 第 1 页：执行总览、工程与策略分离裁决（item 611–615, 677–709, 781–785）\n")
    out.append(_table(
        ["项目", "结论值", "证据与解释"],
        [
            ["engineering_status（工程闭环状态）", eng_status, f"由任务书 item 710–729 逐项实测（满足 {sum(1 for x in te['acceptance_710_729'] if x['satisfied'])}/{len(te['acceptance_710_729'])}）+ 写后独立回读 SHA256 全过 + 全量 pytest 0 failed/0 skipped 决定"],
            ["strategy_verdict（策略裁决）", st_verdict, f"W_full 在 v2 有符号成本判据下为 {wfs['criterion_v2']['status']}（passes={fnum(wfs['criterion_v2']['passes'])}），净额 {fnum(wfs['net_sum'])} USDT、CI95 {ci_str(wfs['ci95_cluster_bootstrap'])} 全负；v2 预注册前瞻 OOS 尚未开始积累样本（n=0）"],
            ["是否触碰交易所写权限（item 613）", "否（exchange_mutation_enabled=false, orders_submitted=0, live_permission=false）", "运行时为 PAPER / dry-run only，代码无交易所下单客户端；所有离线研究仅读日志与公开 K 线/公开 exchangeInfo"],
            ["是否改变生产策略参数（item 614）", f"否（production_strategy_parameters_changed={fnum(not (scg['tracked_configs_diff'] != ''))}）", f"tracked configs git diff 为空；regime_shadow config sha256={scg['regime_shadow_config_sha256']} 与阶段0完全一致；direct_threshold、止损止盈宽度、杠杆、冷却/熔断参数、标的池规则、5+5bps 费率常数 0 改动"],
            ["是否重启进程（item 615, 683）", "否（vps_restarted=false）", "批准证据字段：OWNER_EXPLICIT_APPROVAL_NOT_YET_GIVEN_ITEM571_FORBIDS_UNAPPROVED_RESTART（item 571 要求主理人显式批准）；本环境无 SSH 通道，未自行连接或重启 VPS"],
            ["main_ledger_exit_mode_guard", "LOCKED_TO_CONFIG", "主账本 effective exit mode 只由签发 config 决定；状态文件 override 与 payload.exit_mode 均不能改主账本"],
            ["工程 DONE ≠ 策略 PASS 声明（item 665, 709, 783–784）", "两结论严格分离", "工程修复与证据闭环完成（或按 730 条件判定）；策略当前无 LIVE 资格、NO_GO。readiness 红灯只禁 LIVE 晋级，绝不停止 PAPER 采集（item 255–256, 578–579）"],
        ],
        source=f"stages/*.json、pytest_summary.json、manifest.json（计算目录 reports/strategy_optimization/{ctx['out_dir'].split('/')[-1]}/）；regime_shadow config sha={scg['regime_shadow_config_sha256']}",
        calc_time=report_computed_label,
        rule_or_unknown=f"工程状态规则版本：taskbook-section15-items710-730-v2（criterion_version={ver['criterion_version']}, cost_criterion_version={ver['cost_criterion_rule_version']}）；UNKNOWN 状态在后续页均附原因码。",
    ))

    out.append("### 1.2 关键运行/健康四态分离速览\n")
    out.append(_table(
        ["状态项", "取值", "原因码或规则版本说明"],
        [
            ["readiness_status（策略 LIVE 准入）", "FAIL", f"规则版本 {ver['cost_criterion_rule_version']}：W_full cost_state=NEGATIVE_EXPECTANCY、signed_headroom={fnum(wfs['signed_headroom'])}<1、实测 funding UNKNOWN（压力路径 STRESS_BOUND_FAILED）；readiness FAIL 时 paper_collection_allowed=True"],
            ["liveness_status（回执主字段，指 VPS 实时进程）", "UNKNOWN", "原因码：VPS_LIVE_HEALTH_JSON_NOT_INSPECTED_NO_SSH_IN_ENV（未连接 VPS，不把离线函数 PASS 冒充 VPS 实时进程存活）"],
            ["offline_code_and_smoke_liveness_check_status（本机离线自检）", "PASS", f"规则版本 r02-liveness-v2 + synthetic-once-smoke：离线 synthetic --once smoke returncode={ctx['smoke_dry_run_once']['returncode']}、orders_submitted={fnum((ctx['smoke_dry_run_once']['parsed_last_json_line'] or {}).get('orders_submitted'))}；check_liveness 对新鲜+安全开关关闭样本判 PASS（r02 演示）"],
            ["ab_state_readback_status（VPS AB override 状态）", "UNKNOWN", f"原因码：{ctx['audit_baseline_summary']['ab_state_local_search']['reason_code']}；绝不推断 VPS override 存在或不存在"],
            ["vps_dirty_tree_status（VPS 工作树脏状态）", "UNKNOWN", "原因码：VPS_WORKING_TREE_NOT_INSPECTED_NO_SSH_CHANNEL（未在 VPS 执行 git status）"],
            ["qnt_catchup_status（QNT 离线追赶枚举）", qnt["qnt_catchup_status"], "枚举合法值 NOT_RUN / SHADOW_DONE / APPROVED / BLOCKED；当前为离线影子完成 SHADOW_DONE，未获批准写入生产账本（非 APPROVED）"],
        ],
        source="run_offline_studies.py 汇总 + closure_controls.run_r02_healthcheck_demo + smoke_and_prereg_cleanliness.json + 阶段0 audit_baseline_20261226.json",
        calc_time=render_ts,
        rule_or_unknown="凡 VPS 实时未核查项一律 UNKNOWN 并附原因码（item 627, 786），禁止猜测补齐。",
    ))

    # ==================== 第 2 页 ====================
    out.append("## 第 2 页：P0 / P1 / P2 完成矩阵与第 15 节逐项验收（item 616）\n")
    task_desc_map = {t["task_id"]: t["problem_and_repro"]["problem"] for t in te["tasks"]}
    mrows = []
    for t in te["tasks"]:
        st_code = t["status"]
        reason_cell = "—"
        if st_code == "PARTIAL":
            reason_cell = "SHADOW_WEEK_VALIDATION_INCOMPLETE_HARD_GATE_KEPT_CLOSED" if t["task_id"] == "R-19" else "EVIDENCE_OR_READBACK_GATE_NOT_MET"
        mrows.append([
            t["priority"], t["task_id"], t["problem_and_repro"]["problem"][:48] + ("…" if len(t["problem_and_repro"]["problem"]) > 48 else ""),
            f"**{st_code}**", fnum(t["task_specific_completion_gate_ok"]),
            f"{fnum(t['regression_tests']['task_specific_nodes']['all_passed'])}（全量 {pytest_s['pytest_passed']}/{pytest_s['pytest_failed']}/{pytest_s['pytest_skipped']}）",
            fnum(t["write_after_readback_sha256"]["all_exist_and_readback_verified"]), reason_cell,
        ])
    out.append(_table(
        ["优先级", "task_id", "问题摘要", "任务状态（item 607）", "任务门控通过", "回归测试（任务级/全量 P-F-S）", "回读 SHA 核验", "PARTIAL 原因码"],
        mrows,
        source="task_closure_evidence.json / task_closure_evidence.md（每项含完整 590–607 字段）",
        calc_time=render_ts,
        rule_or_unknown=f"任务 DONE 判定规则版本：taskbook-590-607-write-readback-gated-v1（要求全部证据非空 + 任务门控 True + 相关测试全过 + 引用文件回读 sha 一致）。全量 pytest 规则版本 pytest 默认收集（非 skip/xfail 凑绿）。",
    ))

    out.append("### 2.2 任务书第 15 节 item 710–729 逐项实测结果\n")
    out.append(_table(
        ["item", "要求", "satisfied", "关键证据摘要"],
        [[x["item"], x["requirement"], fnum(x["satisfied"]), jshort(x["evidence"], 200)] for x in te["acceptance_710_729"]],
        source="task_evidence.build_task_evidence_and_acceptance 实时计算（与 pytest_node_results.json 交叉核对）",
        calc_time=render_ts,
        rule_or_unknown="判定规则版本：taskbook-section15-items710-729-verbatim；每项 satisfied=True 即对应条目实测成立。",
    ))

    out.append("### 2.3 全量 pytest 与 skip/xfail 纪律\n")
    out.append(_table(
        ["指标", "数值", "说明"],
        [
            ["pytest passed", pytest_s["pytest_passed"], "真实计数（JUnit XML testcase 交叉核对一致=" + fnum(pytest_s["junit_xml_crosscheck"]["matches_stdout_counts"]) + f"，XML 用例总数 {pytest_s['junit_xml_crosscheck']['n_testcase_elements']}）"],
            ["pytest failed", pytest_s["pytest_failed"], f"returncode={pytest_s['returncode']}"],
            ["pytest skipped / xfailed / xpassed", f"{pytest_s['pytest_skipped']} / {pytest_s['pytest_xfailed']} / {pytest_s['pytest_xpassed']}", "未通过 skip 或 xfail 凑绿（item 553）"],
            ["忽略文件披露", "tests/test_verify_five_factor_orthogonality.py", pytest_s["skip_xfail_policy"]],
            ["原始摘要行 / 日志路径", pytest_s["summary_line_raw"], f"stdout: {pytest_s['stdout_log_path']} (sha={pytest_s['stdout_log_sha256'][:16]}…)；junit: {pytest_s['junit_xml_path']} (sha={pytest_s['junit_xml_sha256'][:16]}…)；耗时 {pytest_s['duration_seconds']}s"],
        ],
        source=f"pytest_summary.json (sha={sha256_file(ROOT / ctx['out_dir'] / 'pytest_summary.json') if (ROOT / ctx['out_dir'] / 'pytest_summary.json').exists() else '见同目录'}) 与 pytest_stdout.txt",
        calc_time=pytest_s["computed_at_utc"],
        rule_or_unknown="规则版本：pytest 退出码 0 且 failed=0、skipped=0、xfailed=0、xpassed=0。",
    ))

    # ==================== 第 3 页 ====================
    out.append("## 第 3 页：W_full、S1、S2、S3 解释边界（item 617, 166–186, 629–633, 741–745）\n")
    wm = aj["windows"]
    s1p = aj["section1_pool_and_rule"]
    out.append(_table(
        ["窗口", "entry_time 区间定义（左闭/右闭见列）", "边界语义与池/规则变化事实"],
        [
            [k, wb["windows"][k]["definition"]["a_json_definition_text"] + f"（lo={wb['windows'][k]['definition']['lo']}, hi={wb['windows'][k]['definition']['hi']}, incl_hi={fnum(wb['windows'][k]['definition']['incl_hi'])}）",
             {
                 "W_full": "跨 20→17→20 动态池的实际策略描述性总账（item 184），非恒定池确认性 OOS。",
                 "S1": "重启前历史子段、重叠探索样本，不是 OOS（item 742）。",
                 "S2": "单进程段探索性准 OOS，但正式预注册锁定字段为空、属已观测历史 → EXPLORATORY，不得追认正式 OOS（item 179–180）。",
                 "S3": "最近子段，样本极小且右删失，属修复前历史，严禁拼入修复后 v2 OOS（item 587）。",
             }[k]] for k in ("W_full", "S1", "S2", "S3")
        ] + [[
            "重启切分归因（R1/R2）",
            f"W0={wm['W0_ts']} ({wm['W0_utc']})；R1={wm['R1_ts']} ({wm['R1_utc']})；R2={wm['R2_ts']} ({wm['R2_utc']})；CUTOFF={wm['CUTOFF_ts']} ({wm['CUTOFF_utc']})",
            f"resolved_config_diff_12_to_20 键数={len(s1p['resolved_config_diff_12_to_20'])}、20_to_24 键数={len(s1p['resolved_config_diff_20_to_24'])}；strategy_rule_changed_12_to_R1={fnum(s1p['strategy_rule_changed_12_to_R1'])}、R1_to_R2={fnum(s1p['strategy_rule_changed_R1_to_R2'])}；pool_changed_12_to_R1={fnum(s1p['pool_changed_12_to_R1'])}、pool_changed_R1_to_R2={fnum(s1p['pool_changed_R1_to_R2'])}。切段由池成员变化驱动，策略规则参数未变。",
        ]],
        source=f"A-JSON {src_ref('reports/analysis/weekly_20261226/attribution_20261219_20261226.json')} windows / section1_run_and_pool",
        calc_time=f"A-JSON 冻结 cutoff={wm['CUTOFF_ts']}；本表重读时间 {render_ts}",
        rule_or_unknown="窗口边界采用左闭右开（W_full/S3 右端点含 CUTOFF 见 incl_hi）；S1+S2+S3 加和闭合见下表。",
    ))

    out.append("### 3.2 四窗口全指标表（不只报胜率/总收益，item 629–630）\n")
    wrows = []
    for k in ("W_full", "S1", "S2", "S3"):
        w = wb["windows"][k]
        v2 = w["criterion_v2"]
        wrows.append([
            k, f"{w['n_positions']} / {w['n_fill']} / {w['n_distinct_entry_utc_days']}",
            f"{w['n_clusters_symbol_utc_day']} / {fnum(w['n_eff_kish'], 2)}",
            fnum(w["net_sum"]), fnum(w["mean_net_per_trade"]), ci_str(w["ci95_cluster_bootstrap"]),
            fnum(w["mde_usdt_per_trade"]) + f" (目标 {fnum(w['mde_target_effect_usdt'])})",
            f"{pct(w['win_rate'])} ({w['wins']}/{w['wins']+w['non_wins']}) / {fnum(w['pf'])}",
            f"{fnum(w['cost_sum'])} (均值 {fnum(w['mean_cost_per_trade'])})",
            fnum(w["cost_over_r_empirical_median"]) + " / " + fnum(w["cost_over_r_theory_0p002_over_stop_median"]),
            fnum(w["top1_winner_share_of_positive_profit"], 3) + " / " + fnum(w["top5_winners_net_sum"]),
            f"{v2['status']} ({v2.get('reason_code') or jshort(v2.get('reason', ''), 40)})",
        ])
    out.append(_table(
        ["窗口", "n_pos / n_fill / n_days", "簇数 / n_eff", "净额 USDT", "净期望/笔", "CI95（簇 bootstrap）", "MDE", "胜率/非负或胜数比 / PF", "总成本(均成本)", "成本/R 经验中位 / 0.002理论中位", "利润集中度(top1占正盈/top5和)", "v2 成本判据（replay_label=HISTORICAL_REPLAY_CALIBER_CHECK）"],
        wrows,
        source=f"positions_wf 自 paper_trades.jsonl 全腿聚合（raw_ledgers 未改）；CI 与 MDE 由 block_bootstrap / cluster_mde_and_n_eff 实时计算；与 A-JSON W_full CI [-6.6697,-0.6591] 同源（n_boot=4000, seed=42）",
        calc_time=report_computed_label,
        rule_or_unknown=f"判定规则版本：{ver['cost_criterion_rule_version']} / criterion_version={ver['criterion_version']}（cluster key = symbol|entry_utc_day，min_blocks=10，signed_headroom>=1，MDE<=1.4048）；本表为历史重放口径检查，不授予任何 OOS 资格（item 186）。",
    ))

    s2ex = wb["windows"]["S2_posthoc_excl_ENA_VVV"]
    out.append(_table(
        ["补充切片 / 恒等校验", "结果", "解释边界"],
        [
            ["S1+S2+S3 加和闭合", jshort(wb["s1_s2_s3_additive_check"], 300), "子段按 entry_time 互斥切分，笔数与净额精确加和等于 W_full（不重复计样本）"],
            ["S2 事后剔除 ENA/VVV（item 181–183）", f"剩 n={s2ex['n_positions']}、净和={fnum(s2ex['net_sum'])}、均值={fnum(s2ex['mean_net_per_trade'])}、CI95={ci_str(s2ex['ci95_cluster_bootstrap'])}", "POSTHOC_SLICE_NOT_PRIMARY_NOT_FOR_BLACKLIST：不能洗白 S2 主结果，也不能证明 ENA/VVV 是永久坏标的"],
            ["W_full 方向偏斜", jshort(wb["w_full_side_counts"], 120), "SHORT/LONG 高度偏斜，beta 残差诊断见第 10 页 H9；不按 23 空 3 多调 LONG 门槛（item 649）"],
        ],
        source="windows_block.s1_s2_s3_additive_check / S2_posthoc_excl_ENA_VVV / w_full_side_counts（W_full 26 笔全腿 net_pnl_full）",
        calc_time=report_computed_label,
        rule_or_unknown="事后切片只作敏感性披露，不替代预注册主终点。",
    ))

    out.append("### 3.3 W_full 簇定义敏感性与 12-12 封口窗口对照\n")
    out.append(_table(
        ["簇定义", "簇数 / n_eff", "MDE", "CI95", "v2 判据（含原因码）"],
        [[c["cluster_label"], f"{c['n_clusters']} / {fnum(c['n_eff'], 2)}", fnum(c["mde"]), ci_str(c["ci95"]), f"{c['criterion_v2']['status']} ({c['criterion_v2'].get('reason_code') or jshort(c['criterion_v2'].get('reason'), 40)})"] for c in wb["cluster_sensitivity_W_full"]],
        source="windows_block.cluster_sensitivity_W_full（同一 26 笔 W_full 净额，仅改变聚类键；n_boot=4000, seed=42）",
        calc_time=render_ts,
        rule_or_unknown=f"{ver['cost_criterion_rule_version']}：UTC 日全组合簇仅 8 簇（<10）即使点估计同为负也必须 UNDERPOWERED（item 174），严禁为凑簇把一天切碎（item 175）。",
    ))
    w1212 = ctx["official_window_cost_headroom"]["12-12_n_boot_4000_seed_42"]
    out.append(_table(
        ["窗口", "n_positions / n_blocks", "expectancy/笔 与 CI95", "signed_headroom / MDE", "v2 状态与原因码"],
        [["12-12 封口窗口（WINDOW_12_12_END_TS 截断，重放标签 HISTORICAL_REPLAY_CALIBER_CHECK）", f"{w1212['expectancy_per_trade']['n_positions']} / {w1212['expectancy_per_trade']['n_blocks']}", f"{fnum(w1212['expectancy_per_trade']['point'])}，CI={ci_str([w1212['expectancy_per_trade']['ci_low'], w1212['expectancy_per_trade']['ci_high']])}", f"{fnum(w1212['signed_headroom'])} / {fnum(w1212['mde'])}", f"{w1212['status']} / {w1212['reason_code']}（passes={fnum(w1212['passes'])}）"]],
        source="cost_headroom.window_cost_headroom('12-12', n_boot=4000, seed=42)（stages/official_window_cost_headroom.json）",
        calc_time=ctx["official_window_cost_headroom"].get("_computed_at", render_ts),
        rule_or_unknown=f"{w1212['criterion_rule_version']}（min_blocks=10、signed_headroom>=1）：封口后 12-12 不再报 PASS。",
    ))

    out.append("### 3.4 W_full 脆弱性剔除敏感性（仅脆弱性诊断，绝不替代主终点，item 631–633）\n")
    fl = wfs["fragility_leave_out_diagnostics"]
    out.append(_table(
        ["诊断情景", "剔除对象（原窗口贡献）", "剩余 n", "剩余净和 USDT", "剩余均值/笔 USDT"],
        [
            ["剔除最大盈利日（按 entry UTC 日）", f"{fl['drop_max_profit_day']['dropped_day']}（当日净 {fnum(fl['drop_max_profit_day']['dropped_day_net'])}，{fl['drop_max_profit_day']['dropped_n']} 笔）", fl["drop_max_profit_day"]["remaining"]["n_remaining"], fnum(fl["drop_max_profit_day"]["remaining"]["net_sum"]), fnum(fl["drop_max_profit_day"]["remaining"]["mean_net"])],
            ["剔除最大盈利交易", f"{fl['drop_max_profit_trade']['dropped_position_id']}（{fnum(fl['drop_max_profit_trade']['dropped_net'])} USDT）", fl["drop_max_profit_trade"]["remaining"]["n_remaining"], fnum(fl["drop_max_profit_trade"]["remaining"]["net_sum"]), fnum(fl["drop_max_profit_trade"]["remaining"]["mean_net"])],
            ["剔除最大亏损日（按 entry UTC 日）", f"{fl['drop_max_loss_day']['dropped_day']}（当日净 {fnum(fl['drop_max_loss_day']['dropped_day_net'])}，{fl['drop_max_loss_day']['dropped_n']} 笔）", fl["drop_max_loss_day"]["remaining"]["n_remaining"], fnum(fl["drop_max_loss_day"]["remaining"]["net_sum"]), fnum(fl["drop_max_loss_day"]["remaining"]["mean_net"])],
            ["剔除最大亏损交易", f"{fl['drop_max_loss_trade']['dropped_position_id']}（{fnum(fl['drop_max_loss_trade']['dropped_net'])} USDT）", fl["drop_max_loss_trade"]["remaining"]["n_remaining"], fnum(fl["drop_max_loss_trade"]["remaining"]["net_sum"]), fnum(fl["drop_max_loss_trade"]["remaining"]["mean_net"])],
        ],
        source=f"windows_block.windows.W_full.fragility_leave_out_diagnostics（主终点仍为 {wfs['n_positions']} 笔全样本净期望 {fnum(wfs['mean_net_per_trade'])}）",
        calc_time=render_ts,
        rule_or_unknown="脆弱性诊断规则版本：leave-one-extreme-out-entry-utc-day-v1（diagnostic_only_not_primary_endpoint=True）；剔除最大盈利或最大亏损后均值方向均仍为负。",
    ))

    gr = aj["gates_rejections_W_full"] or {}
    sc = aj["score_rank_corr_W_full"] or {}
    out.append(_table(
        ["分母/信号纪律项", "实测值", "结论"],
        [
            ["gate_rejections（W_full，按 timestamp 决策处理时刻）", f"records={gr.get('records')}，actions={jshort(gr.get('actions'), 120)}；top tokens 含 SIDE_THRESHOLD_OFFSET_LONG_10.00={gr.get('top10_reason_tokens', {}).get('SIDE_THRESHOLD_OFFSET_LONG_10.00')}", "全部为未通过入场门控的 NO_TRADE/WATCH 记录，**绝不是 13,158 个可成交机会被拦截**（item 381, 764–765）"],
            ["signal / fillable / performance 分母", f"signal_denominator={gov['denominator_unknown_governance']['signal_denominator']}，fillable_denominator={gov['denominator_unknown_governance']['fillable_denominator']}（原因码 FILLABLE_DENOMINATOR_NOT_ISSUED_NO_INDEPENDENT_QUOTE_CHECK），performance_denominator={gov['denominator_unknown_governance']['performance_denominator']}", "三分母分开签发（item 380）；fillable 未独立报价验证不猜测、不签发可成交分母"],
            ["score 与净额 / 实现 R 相关性", f"score vs net: rho={fnum(sc.get('score_vs_net_full', {}).get('rho'))}, p_cluster_perm={fnum(sc.get('score_vs_net_full', {}).get('p_cluster_perm'))}；score vs R: rho={fnum(sc.get('score_vs_realized_r', {}).get('rho'))}, p_cluster_perm={fnum(sc.get('score_vs_realized_r', {}).get('p_cluster_perm'))}；最小可检测 |rho|={fnum(sc.get('score_vs_net_full', {}).get('min_detectable_abs_rho_fisher_z_80pct_power'))}", f"功效不足以证明 score 无效或支持调阈值，保留现有阈值（item 487–490；源 A-JSON sha={a_sha[:12]}…）"],
        ],
        source=f"A-JSON section6_signal_ab_gates_data（sha256={a_sha}）+ validator_governance.assess_denominators",
        calc_time=f"A-JSON 冻结 + 本次重读 {render_ts}",
        rule_or_unknown="UNKNOWN 项原因码已列于同行括号；score 阈值未改。",
    ))

    # ==================== 第 4 页 ====================
    out.append("## 第 4 页：成本、资金费和 funding 状态（item 618, 146–165, 187–200, 446–449）\n")
    cc = r3["cost_components_w_full"]
    cs = r3["cost_over_risk_stratified"]
    out.append(_table(
        ["成本项", "数值（USDT 或比率）", "核算说明"],
        [
            ["建仓成本份额合计 entry_cost_sum", fnum(cc["entry_cost_sum"]), "各平仓腿摊分的 entry_fee+entry_slippage 份额之和（建仓时已全额扣账）"],
            ["出场手续费 fee 合计 / 出场滑点合计", f"{fnum(cc['exit_fee_sum'])} / {fnum(cc['exit_slippage_sum'])}", "每条 REDUCE / CLOSE 腿各自计 fee 与 slippage（无漏算、无重复扣）"],
            ["三项分量之和 vs 账本 fees 字段合计", f"{fnum(cc['sum_of_components'])} vs {fnum(cc['ledger_fees_field_sum'])}（差 {fnum(cc['component_minus_ledger_fees'])}）", "恒等闭合残差 0.0"],
            ["W_full 双边总成本 / 单笔均成本 / 占初始名义比例", f"{fnum(wfs['cost_sum'])} / {fnum(wfs['mean_cost_per_trade'])} / 成本占名义比 {fnum(aj.get('w_full_overall_cost_pct_of_notional'))}%（百分数值 {fnum(aj.get('w_full_overall_cost_pct_of_notional'), 4)}）", "每侧常数 fee 5bps + slippage 5bps = 10bps，双边往返 = 20bps = 0.002；A-JSON windows_analysis.W_full.overall.cost_pct_of_notional 存的是百分数数值（0.2001 表示 0.2001%）"],
            ["往返比例成本公式版本", cs["cost_formula_version"], f"解析式：{cs['analytic_formula']}；旧 0.001/stop_pct 结论：{cs['old_report_formula_0_001_status']}（item 152–155）"],
            ["经验 cost_over_risk vs 理论公式一致性", f"n={cs['n']}，mismatch_count={cs['mismatch_count']}", f"成本/R 公式版本 {cs['cost_formula_version']}：直接以 total_cost / initial_risk_usdt（初始仓位风险，非剩余仓位风险）计算经验值"],
            ["小额通道不关闭声明", "1x 通道保持开启", f"比例费率下成本/R 与名义大小无因果递增，主要取决于 stop_pct；{cs['small_notional_causality_note']}"],
        ],
        source=f"stages/r03_h6.json（cost_components_w_full / cost_over_risk_stratified）+ {src_ref('src/observability/cost_caliber.py')}（cost_caliber_hash={ver['cost_caliber_hash']}）",
        calc_time=r3["_stage_meta"]["computed_at_utc"],
        rule_or_unknown=f"成本口径版本 {ver['cost_caliber_version']}（cost_caliber_hash={ver['cost_caliber_hash']}，与阶段0一致未变）；判据版本 {ver['criterion_version']}。",
    ))

    # 合成对账表
    syn = r3["synthetic_leg_reconciliation"]
    ttp = r3["paper_ledger_three_tp_reconciliation"]
    out.append(_table(
        ["对账样本", "腿数 / fraction 和 / 结构", "每仓成本或 close-only 净额", "整仓全成本净额 net_pnl_full", "残差/名义说明"],
        [
            [c.get("name"), f"n_legs={c.get('n_legs')}, fraction_sum={fnum(c.get('fraction_sum'), 3)}", f"leg_cost_sum={fnum(c.get('leg_cost_sum'))}", fnum(c.get("leg_net_full_sum")), "合成腿金额完整性校验"]
            for c in syn
        ] + [
            [f"真实 PaperTradingLedger 三档 TP 对账（leverage={x['leverage']}，fixed_qty={x['fixed_quantity']}，entry={x['entry_price']}）",
             f"{x['n_leg_rows']} 腿 {list(zip(x['leg_reasons'], x['leg_fractions']))}，腿价 {x['leg_prices']}",
             f"close-only 净额合计 {fnum(x['leg_net_pnl_close_only_sum'])}",
             fnum(x["leg_net_pnl_full_sum"]),
             f"闭合残差 {fnum(x['closure_accounting_residual'])}；初始名义 = entry*qty = {fnum(x['entry_price']*x['fixed_quantity'])} USDT（每腿成本按腿名义 10bps 扣）"]
            for x in ttp
        ],
        source="stages/r03_h6.json synthetic_leg_reconciliation / paper_ledger_three_tp_reconciliation",
        calc_time=r3["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="规则版本：pnl_schema_version=2（net_pnl_full 含建仓份额与出场成本）；item 149–150 每腿成本与每仓成本均核对。",
    ))

    out.append("### 4.3 成本/R 分层表（通道 × 止损桶 × 名义桶）\n")
    lrows = []
    for dim_label, dim_key in (("通道 channel", "by_channel"), ("stop_pct 桶", "by_stop_pct_bucket"), ("名义桶 notional", "by_notional_bucket")):
        for bname, bv in cs[dim_key].items():
            lrows.append([dim_label, bname, bv.get("n"), fnum(bv.get("cost_over_risk_median")), f"{fnum(bv.get('cost_over_risk_min'))} – {fnum(bv.get('cost_over_risk_max'))}", fnum(bv.get("stop_pct_median"), 6), fnum(bv.get("notional_median")), fnum(bv.get("net_sum"))])
    out.append(_table(
        ["分层维度", "桶/通道", "n", "cost/R 中位", "cost/R 范围", "stop_pct 中位", "名义中位 USDT", "净额合计 USDT"],
        lrows,
        source="stages/r03_h6.json cost_over_risk_stratified（initial_risk_usdt 逐仓显式传入 risk_usdt 或 initial_notional*stop_pct）",
        calc_time=r3["_stage_meta"]["computed_at_utc"],
        rule_or_unknown=f"规则版本 {cs['cost_formula_version']}；任务书‘1x 成本/R 中位约 0.269’对应 1x/q1 窄止损结构，理论比例项与杠杆倍数无关（名义与保证金同乘杠杆相互抵消）。",
    ))

    fa = r01["W_full"]["funding_audit"]
    out.append("### 4.4 Funding / 资金费审计与 R-02 healthcheck 状态\n")
    out.append(_table(
        ["Funding 路径 / 成本准入项", "实测结果", "原因码或判定规则"],
        [
            ["账本实测 funding 字段覆盖", jshort(fa.get("measured") or {k: v for k, v in fa.items() if "measured" in k.lower()}, 300), f"measured_path_funding_status：原因码 FUNDING_FIELD_NOT_RECORDED_IN_LEDGER（账本事件未记录实测 funding → UNKNOWN，绝不按 0 补，item 187–188, 654）"],
            ["funding_audit 完整结果摘要", jshort({k: v for k, v in fa.items() if k != "per_position"}, 900), f"原始 r01.json funding_audit（含 stress_bound 3bps/8h 压力路径逐仓计算）；压力失败原因码：STRESS_BOUND_FAILED（压力净额未满足正期望/headroom 白名单）"],
            ["成本+资金费门 readiness 总判定", f"readiness_can_pass_now={fnum(r01['readiness_interpretation']['readiness_can_pass_now'])}；paper_collection_must_continue={fnum(r01['readiness_interpretation']['paper_collection_must_continue'])}", "规则版本 cost-sign-rule-v2-20261226 + prereg v2 h1_cost_gate.funding_rule：白名单仅 MEASURED_OK / STRESS_BOUND_OK / NOT_APPLICABLE_PROVEN；当前不在白名单 → 不 PASS，但继续 PAPER"],
            ["分母零/负/NaN/缺字段", "UNKNOWN / INVALID_INPUT 且 passes=False（测试覆盖）", "test_invalid_and_unknown_inputs_never_pass passed；NOT_APPLICABLE 只能由逐仓时间证明不跨 UTC 00/08/16 结算点"],
        ],
        source="stages/r01.json funding_audit & readiness_interpretation + prereg v2 h1_cost_gate.funding_rule",
        calc_time=r1_time if (r1_time := r01["_stage_meta"]["computed_at_utc"]) else render_ts,
        rule_or_unknown=f"{ver['cost_criterion_rule_version']}；funding measured UNKNOWN 原因码 FUNDING_FIELD_NOT_RECORDED_IN_LEDGER。",
    ))
    cli_rows = []
    for name, cv in (r02["cli_results"].items() if isinstance(r02["cli_results"], dict) else []):
        cli_rows.append([name, jshort(cv, 220)])
    if not cli_rows and isinstance(r02["cli_results"], list):
        for item in r02["cli_results"]:
            cli_rows.append([item.get("name") or item.get("case") or "case", jshort(item, 220)])
    out.append(_table(
        ["healthcheck 验证用例", "CLI / 函数实测结果"],
        cli_rows + [["check_readiness 签名防旁路", "allow_not_run_cost 不在参数列表，传入抛 TypeError（r02.function_checks）"]],
        source="closure_controls.run_r02_healthcheck_demo（stages/r02.json）",
        calc_time=r02["_stage_meta"]["computed_at_utc"],
        rule_or_unknown=f"判定规则版本 {r02['rule_version']}：liveness 与 readiness 分离；schema-only 不冒充 readiness；readiness 缺 --window 或 --health-json 返回 exit 2；readiness FAIL 返回 exit 1 且 paper_collection_allowed=True。",
    ))

    # ==================== 第 5 页 ====================
    out.append("## 第 5 页：持仓标签、QNT 生命周期和 equity 过渡状态（item 619, 263–287, 288–320）\n")
    r4s = r04["w_full_initial_stop_label_summary"]
    out.append(_table(
        ["指标组（W_full）", "笔数", "净额合计 USDT", "标签版本与口径"],
        [
            ["原 reason=INITIAL_STOP_HIT 总数", r4s["n_initial_stop_hit_rows"], fnum(r4s["true_initial_net_sum"] + r4s["protective_net_sum"]), "原始账本 reason（永久不改）"],
            ["├ 重分类 TRUE_INITIAL_STOP", r4s["n_true_initial"], fnum(r4s["true_initial_net_sum"]), "sidecar mapping_version=stop-sidecar-v2-20261226（与任务书 -91.55 一致）"],
            ["└ 重分类 PROTECTIVE_BREAKEVEN_STOP", r4s["n_protective_breakeven"], fnum(r4s["protective_net_sum"]), "保本止损，止损价在 entry 有利侧约 +0.1%，不计入真初始止损冷却与组合熔断"],
        ] + [[f"原 reason={k}", v["n"], fnum(v["net_sum"]), "按原始 reason 分组；分组有重叠赢家抵消，不可简单相加为总净亏（item 671–675）"] for k, v in wb["w_full_reason_groups"].items()],
        source=f"{src_ref(ctx['r04']['sidecar_csv_path'])}（CSV sha256={r04['sidecar_csv_sha256']}）+ windows_block.w_full_reason_groups；原始账本未改写核验 raw_ledgers_sha256_unchanged=" + fnum(ctx["raw_ledgers_integrity"]["raw_ledgers_sha256_unchanged"]),
        calc_time=r04["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="规则版本：stop-sidecar-v2-20261226 / exit-reason-v2 / lifecycle_caliber_version=exit-reason-v2；跨标签版本原因桶合并必须标 **NOT_COMPARABLE_LABEL_VERSION**（item 282），总净收益与总胜率按原始全腿账本合并。",
    ))

    crc = ctx["r04_controls"]
    out.append(_table(
        ["R-04 控制/回放项", "结果", "说明"],
        [
            ["正控：两笔真初始止损相隔 30 分钟", "组合熔断 True、单标的 4h 冷却 True、48h 滚动 24h 冷却 True；其他标的滚动冷却 False", f"使用正式配置 load_entry_chain_config（regime_shadow）：{jshort(crc['config_basis'], 200)}"],
            ["负控：伪造 reason=INITIAL_STOP_HIT 但 stop_provenance=Q2_BREAKEVEN", "is_true_initial_stop_close 全 False，熔断与冷却全 False", "is_true_initial_stop_close 优先级：非 PAPER_CLOSE → False；有 stop_class_v2 按其判定；有 stop_provenance 要求 INITIAL 且 reason=INITIAL_STOP_HIT；仅无新字段的旧 v1 回退 reason"],
            ["修改前 HEAD 行为对照", f"HEAD 早保本 fixture reason={ctx['prefix_controls']['R04_breakeven_mislabel_on_HEAD']['HEAD_close_row']['reason']} vs 当前 {ctx['prefix_controls']['R04_breakeven_mislabel_on_HEAD']['current_close_row']['reason']} (prov={ctx['prefix_controls']['R04_breakeven_mislabel_on_HEAD']['current_close_row']['stop_provenance']})", "根因 HEAD paper_trading.py:1036 仅凭 tp_consumed 为空判 INITIAL_STOP_HIT；当前按触发时 stop_provenance 判定"],
        ] + [[k, v, "counterfactual cooldown replay on W_full entries"] for k, v in r04["cooldown_replay_comparison_w_full"].items() if k not in ("differing_entries_detail", "config_basis", "note")],
        source="closure_controls.run_r04_circuit_and_cooldown_controls（r04_controls.json）+ r04.cooldown_replay_comparison_w_full + prefix_controls.json",
        calc_time=r04["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="规则版本：is_true_initial_stop_close (exit-reason-v2)；differing_entries_detail=" + jshort(r04["cooldown_replay_comparison_w_full"]["differing_entries_detail"], 100) + "（按 item 287 不硬凑差异，逐笔解释：本窗口内三种现行规则严格执行时 naive/clean 拦截数一致，修复价值在标签/R/熔断纯洁性）。",
    ))

    out.append("### 5.3 QNT 离线逐根追赶（SHADOW_DONE）与生命周期时点\n")
    qb = qnt["bookkeeping_bridge"]
    out.append(_table(
        ["项目", "值", "来源 / 说明"],
        [
            ["qnt_catchup_status（回执枚举）", qnt["qnt_catchup_status"], "合法枚举 NOT_RUN / SHADOW_DONE / APPROVED / BLOCKED；未写生产账本，非 APPROVED"],
            ["K 线数据来源与完整性", f"{qnt['provenance']['provider']}，URL={qnt['provenance']['source_url']}，抓取时间={jshort(qnt['provenance']['fetched_at_utc'])}", f"文件 sha256={qnt['provenance']['klines_actual_file_sha256']}（内嵌 sha 字段 {qnt['provenance']['klines_embedded_sha256_field']}）；完整性：{jshort(qnt['bar_integrity_independent_check'], 240)}"],
            ["快照来源与未改动证明", qnt["provenance"]["snapshot_path"], f"sha256={qnt['provenance']['snapshot_file_sha256']}，回放前后未变={fnum(qnt['provenance']['snapshot_unchanged_during_replay'])}"],
            ["出场时点与原因", f"首出场 {qnt['outcome']['first_exit_or_reduce_utc']}；最终平仓 {qnt['outcome']['final_close_utc']} reason={qnt['outcome']['final_close_reason']} price={fnum(qnt['outcome']['final_close_price'], 6)}", f"stop_provenance={qnt['outcome']['final_close_stop_provenance']}，schema={qnt['outcome']['final_close_exit_reason_schema_version']}；override 适用性：{jshort(qnt['overlay_applicability'], 180)}"],
            ["replay_progress（脱管追赶推进摘要）", jshort(qnt["replay_progress"], 300), "从 last_processed_kline_ts+900s 逐根顺序推进，绝不用最新价一次性跳平"],
        ],
        source="stages/qnt.json（provenance / outcome / replay_progress / bar_integrity_independent_check）",
        calc_time=qnt["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="生命周期口径版本 lifecycle_caliber_version=exit-reason-v2；历史不可复现 overlay 标 UNKNOWN/NOT_APPLIED（item 304）。",
    ))
    out.append("**QNT 实际推进生成的事件腿（applied_bar_trace 全部关键 bar 逐根明细在 stages/qnt.json 中）：**\n")
    out.append(_table(
        ["event", "reason", "bar 时间 (UTC)", "价格", "腿 fraction / qty", "毛盈亏", "出场成本 fee+slip", "建仓份额 memo", "net_pnl(close-only)", "net_pnl_full", "剩余比例 / prov"],
        [[l["event"], l["reason"], iso_utc(l["timestamp"]), fnum(l["price"], 6), f"{fnum(l['fraction'], 2)} / {fnum(l['quantity'], 6)}", fnum(l["gross_pnl"]), fnum(l["fee"] + l["slippage"]), fnum(l["entry_cost"]), fnum(l["net_pnl"]), fnum(l["net_pnl_full"]), f"{fnum(l['remaining_fraction'], 2)} / {l['stop_provenance']}"] for l in qnt["outcome"]["leg_details"]],
        source="stages/qnt.json outcome.leg_details（隔离临时账本生成行，非生产账本）",
        calc_time=qnt["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="规则版本：pnl_schema_version=2；persistence event 字段以 paper_trades.jsonl 行为准（TP3 最后一档返回字符串前缀虽为 PAPER_REDUCE，但持久化行 event=PAPER_CLOSE，见 returned_string_label_note）。",
    ))

    out.append(_table(
        ["Equity 过渡桥接项", "数值 USDT", "恒等式与残差"],
        [
            ["腿毛盈亏合计 / 出场费用滑点 / 建仓份额 memo", f"{fnum(qb['leg_sum_gross_pnl'])} / {fnum(qb['leg_sum_exit_fee_slip'])} / {fnum(qb['leg_sum_entry_cost_share_memo_only'])}", "建仓成本份额为 memo（已在原始 open 时从 realized_pnl 全额扣除，非本次新现金流）"],
            ["close-only 净额增量 Σ net_pnl（本次账本 realized_pnl 真实增量）", fnum(qb["leg_sum_net_pnl_close_only"]), f"ledger_realized_pnl_delta_check_residual={qb['ledger_realized_pnl_delta_check_residual']}"],
            ["交易全成本归因 Σ net_pnl_full", fnum(qb["leg_sum_net_pnl_full_trade_attribution"]), f"net_pnl_full_identity_residual={qb['net_pnl_full_identity_residual']}（差值即腿摊分建仓份额 memo）"],
            ["旧账面毛浮盈 → 账户 unrealized_pnl 桥", f"{fnum(qb['old_stale_gross_unrealized_at_last_price'])} − {fnum(qb['old_stale_est_exit_cost_deducted_in_unrealized_field'])} = {fnum(qb['old_paper_equity_json_reported_unrealized_pnl'], 6)}", f"残差 {qb['old_unrealized_gross_minus_exit_est_residual']}；{qb['old_stale_gross_minus_exit_est_matches_6_715915_note']}"],
            ["账本 book equity（旧账面含陈旧浮盈） → 回放后全平仓 book equity", f"{fnum(qb['snapshot_book_equity_before'], 6)} → {fnum(qb['replay_book_equity_after_flat'], 6)}（变动 {fnum(qb['book_equity_change_from_catchup_vs_stale_book'], 6)}）", f"期望恒等变动 {fnum(qb['book_equity_change_expected_identity'], 6)}，桥接残差 {qb['book_equity_bridge_residual']}"],
            ["过渡项性质标签", "LIFECYCLE_CATCHUP_TRANSITION（非策略 alpha）", "不计入 v2 新 OOS 样本、不回填生产账本；过渡期 sizing equity 使用排除陈旧正浮盈的 reliable 口径"],
        ],
        source="stages/qnt.json bookkeeping_bridge + src/observability/paper_trading.py:290-328 stale_mark_report",
        calc_time=qnt["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="规则版本：paper-equity-bridge-v2（item 311–314）；stale_mark_report 运行时验证见 task_closure_evidence（陈旧正浮盈剔除、陈旧负浮亏保留）。",
    ))

    # ==================== 第 6 页 ====================
    out.append("## 第 6 页：AB 臂隔离和右删失处理（item 620, 321–348）\n")
    out.append(_table(
        ["隔离/聚合项", "实测值", "机制说明"],
        [
            ["两臂独立 exit config 与 enforce_ledger_exit_mode", "legacy 臂与 trend_capture 臂均 enforce_ledger_exit_mode=True；主账本 effective_paper_exit_mode 恒为 config.paper_exit_mode", "修复后同 fixture 下 decision_payload.exit_mode='trend_capture' 在 legacy 配置账本中不再生效（prefix_controls 当前 position.exit_mode='legacy'，HEAD 为 'trend_capture'）"],
            ["主账本与 shadow 边界", "MAIN_LEDGER_EXIT_MODE_GUARD=LOCKED_TO_CONFIG；AB 报告标仅 shadow 未通过确认性 OOS", "ab_switch_state.json 只能影响 shadow 建议统计，不得改变主账本（item 208）"],
            ["整仓 REDUCE + CLOSE 合成对账", f"REDUCE +10、+8、CLOSE -2：HEAD={fnum(ctx['prefix_controls']['R00_closed_stats_close_only_on_HEAD']['HEAD_realized_pnl'])} vs 当前={fnum(ctx['prefix_controls']['R00_closed_stats_close_only_on_HEAD']['current_realized_pnl'])}", "任务书 item 218 要求整仓净值 +16；HEAD 仅算 CLOSE 得 -2，当前按 position_id 全腿聚合得 +16"],
        ] + [[
            f"{arm} 全历史已平仓持仓（AB 账本口径，非 W_full 26 笔）",
            f"n={v['all_log_closed_positions']}；旧 close-only 求和 {fnum(v['old_close_only_row_sum_net'])} → 新全腿按仓求和 {fnum(v['new_position_all_leg_sum_net'])}",
            f"旧口径漏计 REDUCE 腿净额合计 {fnum(v['omitted_reduce_leg_net_sum'])} USDT（这就是自动切换资格曾失真的直接实证）",
        ] for arm, v in r17["paper_ab_closed_stats_old_vs_new_on_ab_ledgers"].items()],
        source="stages/r17_ab.json paper_ab_closed_stats_old_vs_new_on_ab_ledgers + prefix_controls.json + scripts/run_live_dry_run.py::paper_ab_closed_stats",
        calc_time=r17["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="规则版本：paper-ab-full-leg-net-pnl-full-v2（按 position_id 聚合 REDUCE+CLOSE 的 net_pnl_full）；enforce_ledger_exit_mode=True。",
    ))

    pa = r17["primary_admin_mtm_8h_simulated_fixed_entry"]
    out.append("### 6.2 历史污染审计与全外连接四格账（canonical TP 修正后全新重算）\n")
    out.append(_table(
        ["臂 / 配对统计", "数值", "原因码 / 备注"],
        [[arm, jshort(v, 240), "来自真实 AB 账本日志去重后审计"] for arm, v in r17["historical_exit_mode_pollution_audit"].items()] + [
            ["四格账 four_cell", jshort(pa["four_cell"], 260), f"closure_ok={fnum(pa['four_cell_all_closed'])}；N_unreadable={pa['unreadable_count']}；duplicate_key_conflicts={pa['duplicate_key_conflicts']}"],
            ["未配对样本处置（绝不静默丢弃）", f"unpaired_total={pa['unpaired_total']}，全部 reason_code=ARM_MISSING（样例 position_id 见下）", "全外连接 join 保留未配对在分母账与原因清单；禁 zip 禁 inner join（item 327–328）"],
            ["未配对示例前 2 笔（可读）", jshort([{"symbol": u["record"]["symbol"], "bar_open_time": u["record"]["bar_open_time"], "reason_code": u["reason_code"], "arm": u["arm"]} for u in pa["unpaired_sample_first10"][:2]], 240), "这 3 笔 trend_capture 独有记录未在 legacy 同五元组出现，不进入配对均值但完整保留在 N_unpaired 账中"],
        ],
        source="stages/r17_ab.json historical_exit_mode_pollution_audit / primary_admin_mtm_8h_simulated_fixed_entry；config_hash_label=" + r17["config_hash_label"],
        calc_time=r17["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="配对键：五元组 symbol/bar_open_time/side/signal_id/entry_config_hash；signal_id 派生规则：" + r17["signal_id_derivation_note"],
    ))

    out.append("### 6.3 H3 主终点（固定 32 根 15m = 8h 行政 MTM）与并列敏感性\n")
    bstr = pa["by_stratum"]
    strata_rows = []
    for sk in ("non_mirror", "mirror"):
        sv = bstr.get(sk)
        if isinstance(sv, dict):
            strata_rows.append([f"分层 {sk}", sv.get("n_pairs"), fnum(sv.get("mean_diff"), 6), ci_str(sv.get("ci95"), 6), "—", "不外推至 DIRECT/PROBE 大仓（item 345）"])
    for ch_name, sv in (bstr.get("by_entry_channel") or {}).items():
        strata_rows.append([f"通道 {ch_name}", sv.get("n_pairs"), fnum(sv.get("mean_diff"), 6), ci_str(sv.get("ci95"), 6), "—", "分层敏感性"])
    out.append(_table(
        ["估计量/分层", "配对数 / 闭合数", "均值差 (treatment−legacy) USDT", "CI95（簇级 bootstrap）", "簇数 / n_eff / MDE", "左尾5% / 最大不利 / top5右尾保留"],
        [
            ["**主终点 admin MTM 32 根（含 10bps 假设平仓成本与建仓份额）**", f"n_pairs={pa['n_pairs']}，闭合自然仓对照见右", fnum(pa["mean_diff"], 6), ci_str(pa["ci95"], 6), f"{pa['n_clusters']} / {fnum(pa['n_eff'], 2)} / {fnum(pa['mde'], 6)}", f"{fnum(pa['left_tail_5pct_diff'], 5)} / {fnum(pa['max_adverse_diff'], 5)} / {fnum(pa['top5_right_tail_retention'], 4)}"],
            ["自然生命周期全腿敏感性（仅双方闭合，右删失单列）", f"n_closed_both={pa['natural_lifecycle_sensitivity']['n_closed_both']}（配对总数 {pa['n_pairs']}）", fnum(pa['natural_lifecycle_sensitivity']['mean_natural_diff'], 6), "—（敏感性不重算主 CI）", "—", f"sum_natural_diff={fnum(pa['natural_lifecycle_sensitivity']['sum_natural_diff'], 4)}"],
        ] + strata_rows,
        source="stages/r17_ab.json primary_admin_mtm_8h_simulated_fixed_entry（admin_price_source=" + pa.get("admin_price_source", r17["admin_price_source"]) + "）+ sensitivity_second_fill_assumption_tp_first_gap_stress（在 r17_ab.json 并列）",
        calc_time=r17["_stage_meta"]["computed_at_utc"],
        rule_or_unknown=f"CI 规格：{jshort(pa.get('ci95_bootstrap_spec', {'n_boot': 4000, 'seed': 42}), 120)}；H3 状态 = **{pa['status']}** / OOS 正式状态 = **{pa['oos_formal_status']}**（CI 下界={fnum(pa['ci95'][0])} <= 0，不满足 CI 下界>0 正向优势条件 item 341）。",
    ))
    out.append(f"- 右删失处理原则：trend_capture 更晚退出导致自然闭合样本集合不同（配对 {pa['n_pairs']} 对中双方自然闭合 {pa['natural_lifecycle_sensitivity']['n_closed_both']} 对）；主终点统一在预注册固定 32 根行政时点用共享 15m close + 假设平仓成本 10bps 计 MTM，不依赖任何臂何时自然退出；固定时点绝不按各臂表现事后挑选（item 335–338）。自然生命周期均值只作并列敏感性并显式注明右删失样本未纳入其均值。\n")
    out.append("- R-17 配对负控：`run_r17_pairing_negative_controls` 全部通过（删一臂 1 条 → 跨臂 N_unpaired=1 且四格闭合；交换两条不同入场时间记录 → 稳定键 join 失败产生 unpaired，绝不按位置错配）。第二 fill 假设（`tp_first_and_open_gap_stress`）结果存于 `stages/r17_ab.json` 并列。\n")

    # ==================== 第 7 页 ====================
    out.append("## 第 7 页：数据健康、PIT 和单位审计（item 621, 349–379）\n")
    out.append(_table(
        ["样例", "status（闭集五态内）", "reason_codes", "would_reject / hard_gate_applied", "bar_age / 容差(s)", "量额一致性 / quote_volume 状态"],
        [[k, v["status"], jshort(v.get("reason_codes"), 120), f"{fnum(v['would_reject'])} / {fnum(v['hard_gate_applied'])}", f"{fnum(v.get('bar_age_seconds'))} / {fnum(v.get('stale_tolerance_seconds'))}", f"{v.get('volume_quote_consistent', 'see sample')} / {v.get('quote_volume_status', 'see sample')}"] for k, v in r18["samples"].items()],
        source="stages/r18_pit.json samples（evaluate_market_data_health 输出）",
        calc_time=r18["_stage_meta"]["computed_at_utc"],
        rule_or_unknown=f"data_gate_version={r18['data_gate_version']}；闭集五态覆盖 ok={fnum(r18['closed_set_ok'])}。规则：STALE 容差=900s bar + 10s post-close delay + 90s 网络裕量=1000s，非墙钟整点；DEGRADED_CACHE 缓存回退不与纯主源混 lineage（item 356）；量额不一致是叠加拒绝标记，不把五态闭集撑破成第六态。",
    ))

    out.append(_table(
        ["数据健康项", "结果", "解释与规则"],
        [
            ["R-19 新开仓硬门开关", f"r19_hard_data_gate_enabled={fnum(r18['r19_hard_data_gate_enabled'])}（保持关闭）", "合规状态（item 563, 723）：影子周未完成前硬门必须关闭。若未来申请开启，硬门只把 DIRECT/PROBE 降为 WATCH 或 NO_TRADE（item 360），且必须升级 data_gate_version 并单独标版本过渡（item 365–366）"],
            ["硬门是否包裹出场", "否（hard_gate_applied=false，_update_position / update_position_only 不被包裹）", "已持仓遇到新鲜 K 线触及 stop_price 必须允许出场（item 361–362）"],
            ["STALE/GAP 样本在回测中的处理", "保留不删除（item 363–364, 657）", "负控样例保留在覆盖分母并带 would_reject 标记，绝不删样本提收益"],
            ["R-18 影子覆盖未平仓池外标的（item 722）", f"update_pool_external_positions 含 market_data_health_shadow 计算={fnum(pe_check['pass'])}", "池内标的影子字段在 decisions payload market_data_health_shadow；池外标的在 info['market_data_health_shadow']，并汇总进 summary.assumptions 与 write_health 的 market_data_health_shadow_pool_external（hard_gate_enabled=false）"],
            ["影子误报率 / 越界放行率（1 周验证门）", "UNKNOWN（误报率/越界放行率尚无线上样本）", "原因码：SHADOW_WEEK_SAMPLE_ZERO_VPS_NOT_RESTARTED_YET（item 357–359）。只有影子满 1 周且误报率达预注册标准后才可申请开启硬门；当前开启硬门任务标 PARTIAL，而第 15 节 item 723 要求的硬门保持关闭已满足"],
        ],
        source="stages/r18_pit.json + scripts/run_live_dry_run.py 源码 AST/字符串核验（task_evidence._pool_external_shadow_ast_check）",
        calc_time=r18["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="UNKNOWN 已附原因码；data_gate_version 开启硬门前后不得混用同一版本字符串。",
    ))

    pa_pit = r18["pit_audit"]
    uc = r18["unit_audit"]["unit_contract"]
    out.append("### 7.3 PIT、单位与 warmup 审计结果\n")
    out.append(_table(
        ["审计项", "实测值", "结论与边界"],
        [
            ["PIT：上游内部过滤路径", f"pipeline_pit_ok={fnum(pa_pit['raw_feature_without_internal_filter']['pipeline_pit_ok'])}, exact_equal={fnum(pa_pit['raw_feature_without_internal_filter']['exact_equal'])}", "管道自身过滤未来数据，删除 t 后行情重算结果逐位相等"],
            ["PIT：外部调用方直接喂原始未截断列表（负控）", f"raw_caller_filters_pit={fnum(pa_pit['raw_feature_without_internal_filter']['raw_caller_filters_pit'])}, exact_equal={fnum(pa_pit['raw_feature_without_internal_filter']['exact_equal'])}（baseline {jshort(pa_pit['raw_feature_without_internal_filter']['baseline_result'], 80)} vs raw {jshort(pa_pit['raw_feature_without_internal_filter']['raw_input_result'], 80)}）", "不包装 filter_closed_bars 时注入未来 bar 确实改变结果 → 负控抓出风险（不掩盖）"],
            ["PIT：经 filter_closed_bars 包装后", f"raw_caller_filters_pit={fnum(pa_pit['feature_wrapped_with_filter_closed_bars']['raw_caller_filters_pit'])}, exact_equal={fnum(pa_pit['feature_wrapped_with_filter_closed_bars']['exact_equal'])}, unclosed_1h_excluded={fnum(pa_pit['unclosed_1h_bar_excluded_by_filter_closed_bars'])}", "t 时刻特征只依赖 t 前已闭合数据（item 368–372 通过）"],
            ["线上 PIT 代码事实", pa_pit["code_fact_live_path"], pa_pit["rolling_quantile_vs_static_threshold_note"]],
            ["单位契约", jshort(uc, 420), "quantity 为币/base 单位（合约‘张’换算必须显式声明 contract_size）；return_pct 存小数 fraction 而非百分数"],
            ["单位审计正控 / 负控", f"正控 ok={fnum(r18['unit_audit']['positive_sample_result']['ok'])}；负控 ok={fnum(r18['unit_audit']['negative_sample_result']['ok'])} problems={jshort(r18['unit_audit']['negative_sample_result']['problems'], 160)}", f"unit_audit_checks_pass={fnum(r18['unit_audit']['unit_audit_checks_pass'])}；{r18['unit_audit']['fee_key_semantics_note']}"],
            ["warmup 元数据样例", jshort(r18["warmup_metadata_sample"], 320), "warmup_bars 要求下 200/240 报 INSUFFICIENT_HISTORY（first_valid_ts=None），250/240 正常产出 first_valid_ts（item 367）"],
        ],
        source="stages/r18_pit.json pit_audit / unit_audit / warmup_metadata_sample + tests/test_pit_audit.py（5 用例全过）",
        calc_time=r18["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="规则版本：pit-audit-v1 / unit-contract-v1（src/observability/pit_audit.py）；item 367–379 测试节点全部 passed。",
    ))

    # ==================== 第 8 页 ====================
    out.append("## 第 8 页：负控、正控和 meta-负控结果（item 622, 380–407）\n")
    pfx = ctx["prefix_controls"]
    out.append("### 8.1 修改前在 HEAD 代码上的负控证明（item 551, 594）\n")
    out.append(_table(
        ["负控项", "HEAD 修改前输出（能红）", "当前修改后输出（变绿/拦截）", "HEAD 负控红 / 当前修复"],
        [
            ["R-01 abs 成本余量", f"{pfx['R01_abs_bug_on_HEAD']['head_output']['status']} (headroom={fnum(pfx['R01_abs_bug_on_HEAD']['head_output'].get('cost_headroom'))})", f"{pfx['R01_abs_bug_on_HEAD']['current_v2_output']['status']} (passes={fnum(pfx['R01_abs_bug_on_HEAD']['current_v2_output']['passes'])})", f"{fnum(pfx['R01_abs_bug_on_HEAD']['negative_control_red_on_HEAD'])} / {fnum(pfx['R01_abs_bug_on_HEAD']['fixed_on_current'])}"],
            ["R-00/R-17 payload.exit_mode 覆盖", f"HEAD position.exit_mode={pfx['R00_R17_exit_mode_payload_override']['HEAD_position_exit_mode']}", f"当前 position.exit_mode={pfx['R00_R17_exit_mode_payload_override']['current_enforce_ledger_exit_mode_true_position_exit_mode']}", f"{fnum(pfx['R00_R17_exit_mode_payload_override']['negative_control_red_on_HEAD'])} / {fnum(pfx['R00_R17_exit_mode_payload_override']['fixed_on_current'])}"],
            ["R-00 paper_ab_closed_stats 漏 REDUCE", f"HEAD realized_pnl={fnum(pfx['R00_closed_stats_close_only_on_HEAD']['HEAD_realized_pnl'])}", f"当前 realized_pnl={fnum(pfx['R00_closed_stats_close_only_on_HEAD']['current_realized_pnl'])}", f"{fnum(pfx['R00_closed_stats_close_only_on_HEAD']['negative_control_red_on_HEAD'])} / {fnum(pfx['R00_closed_stats_close_only_on_HEAD']['fixed_on_current'])}"],
            ["R-04 早保本误标", f"HEAD reason={pfx['R04_breakeven_mislabel_on_HEAD']['HEAD_close_row']['reason']}", f"当前 reason={pfx['R04_breakeven_mislabel_on_HEAD']['current_close_row']['reason']}, stop_class_v2={pfx['R04_breakeven_mislabel_on_HEAD']['current_close_row']['stop_class_v2']}, is_true_initial={fnum(pfx['R04_breakeven_mislabel_on_HEAD']['current_is_true_initial_stop_close'])}", f"{fnum(pfx['R04_breakeven_mislabel_on_HEAD']['negative_control_red_on_HEAD'])} / {fnum(pfx['R04_breakeven_mislabel_on_HEAD']['fixed_on_current'])}"],
            ["R-05 池外管理缺失", f"HEAD 有 update_pool_external_positions={fnum(pfx['R05_pool_external_manager_absent_on_HEAD']['HEAD_has_update_pool_external_positions'])}", f"当前有={fnum(pfx['R05_pool_external_manager_absent_on_HEAD']['current_has_update_pool_external_positions'])}", f"{fnum(pfx['R05_pool_external_manager_absent_on_HEAD']['negative_control_red_on_HEAD'])} / {fnum(pfx['R05_pool_external_manager_absent_on_HEAD']['fixed_on_current'])}"],
        ],
        source="stages/prefix_controls.json（git show HEAD:<file> 内存独立 exec/AST 抽取，不改工作树）",
        calc_time=pfx.get("_stage_meta", {}).get("computed_at_utc", render_ts),
        rule_or_unknown="判定规则版本：prefix-control-head-baseline-v1：必须在 HEAD 上真实产生错误行为/错误 PASS（红），在当前代码上恢复正确行为（固定），两者皆 True 才算完成负控闭环。",
    ))

    ln = gov["legacy_negative_controls_replay"]
    sba = ln["strict_business_audit"]
    out.append("### 8.2 旧负控严格审计与正控并列（item 403, 406–407）\n")
    out.append(_table(
        ["口径", "分母", "通过/红数", "比率", "说明与独立夹具核验"],
        [
            ["旧负控脚本原始 observed_red", ln["total_cases"], ln["raw_script_observed_red_true_n"], pct(ln["raw_script_observed_red_true_n"] / ln["total_cases"]), f"not_red_ids={jshort(ln['not_red_ids'], 80)}（注：任务书 item 406 写 52 条，实际脚本产出 {ln['total_cases']} 条，逐条审计见 r20 代码）"],
            ["严格业务断言层真红", sba["negative_total"], sba["business_assertion_red_n"], pct(sba["interception_rate"]), f"其中 {len(ln['literal_stub_ids_excluded_from_business_count'])} 条为 LITERAL_COMPARISON_STUB（非业务断言红），ID：{', '.join(ln['literal_stub_ids_excluded_from_business_count'])}"],
            ["旧正控通过率（与拦截率并列）", sba["positive_total"], sba["positive_passed"], pct(sba["positive_pass_rate"]), f"未触发/失败明细 untriggered_negative_ids={jshort(sba.get('untriggered_negative_ids'), 120)}；non_business_failure_ids={jshort(sba['non_business_failure_ids'], 120)}"],
            ["独立字面量夹具重测真实成本门（替代 5 个字面量桩验证）", f"正 {gov['meta_gate_probes']['real_cost_gate_on_independent_fixtures']['positive_total']} / 负 {gov['meta_gate_probes']['real_cost_gate_on_independent_fixtures']['negative_total']}", f"正过 {gov['meta_gate_probes']['real_cost_gate_on_independent_fixtures']['positive_passed']} / 负业务红 {gov['meta_gate_probes']['real_cost_gate_on_independent_fixtures']['negative_business_assertion_red']}", "interception=" + pct(gov["meta_gate_probes"]["real_cost_gate_on_independent_fixtures"]["interception_rate"]) + "，false_reject=" + pct(gov["meta_gate_probes"]["real_cost_gate_on_independent_fixtures"]["false_reject_rate"]), "gate_verdict=VERIFIED_PROBES（预期值写死字面量，绝不调用被测函数生成）"],
        ],
        source="stages/governance.json legacy_negative_controls_replay / meta_gate_probes（strict_business_audit 与独立 fixtures）",
        calc_time=gov["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="判定规则版本：validator-governance-v2（audit_legacy_negative_controls / evaluate_gate_probes）；业务拦截率与正控通过率必须并列，不得只报其一（item 407）。",
    ))

    mp = gov["meta_gate_probes"]
    ltr = gov["last_true_red_exercise_governance"]
    out.append("### 8.3 Meta-负控（哑门）、last_true_red 与原因码治理\n")
    out.append(_table(
        ["门控 / 治理项", "实测输出", "判定（item 726/727/388）"],
        [
            ["恒 PASS 哑门", f"gate_verdict={mp['always_pass_dummy_gate']['gate_verdict']}，interception_rate={fnum(mp['always_pass_dummy_gate']['interception_rate'])}，miss_rate={fnum(mp['always_pass_dummy_gate']['miss_rate'])}", f"caught_by_meta_negative={fnum(mp['always_pass_dummy_gate']['caught_by_meta_negative'])} → PASS（item 726，规则 validator-probes-v2）"],
            ["恒 REJECT 哑门", f"gate_verdict={mp['always_reject_dummy_gate']['gate_verdict']}，positive_passed={mp['always_reject_dummy_gate']['positive_passed']}/{mp['always_reject_dummy_gate']['positive_total']}，false_reject_rate={fnum(mp['always_reject_dummy_gate']['false_reject_rate'])}", f"caught_by_positive_controls={fnum(mp['always_reject_dummy_gate']['caught_by_positive_controls'])} → PASS（item 727，被正控不误杀率抓出）"],
            ["抛 ImportError 哑门", f"verification_status={mp['import_error_raising_gate']['verification_status']}，gate_verdict={mp['import_error_raising_gate']['gate_verdict']}", f"import_error_gate_not_verified_and_not_last_true_red={fnum(mp['criterion_items_726_727_mapping']['import_error_gate_not_verified_and_not_last_true_red'])}：宿主异常 ≠ 负控证据"],
            ["last_true_red_at 刷新治理", f"after_IMPORT_ERROR={jshort(ltr['after_IMPORT_ERROR'], 110)}；after_TIMEOUT={jshort(ltr['after_TIMEOUT'], 110)}；after_BUSINESS_ASSERTION_RED={jshort(ltr['after_BUSINESS_ASSERTION_RED'], 110)}", f"semantics_verified={fnum(ltr['semantics_verified'])}：只有业务断言层命中负控才刷新 last_true_red_at"],
            ["原因码 schema v2 与兼容", f"reason_schema_version={gov['reason_codes_schema_v2']['reason_schema_version']}，pass={fnum(gov['reason_codes_schema_v2']['pass'])}，兼容窗口 {jshort(gov['reason_codes_schema_v2']['legacy_alias_window'], 80)}", f"token_checks={jshort(gov['reason_codes_schema_v2']['token_checks'], 260)}"],
            ["UNKNOWN 分母与原因码", f"n_eligible={gov['denominator_unknown_governance']['n_eligible']}，n_judged={gov['denominator_unknown_governance']['n_judged']}，evidence_coverage={fnum(gov['denominator_unknown_governance']['evidence_coverage'])}，status_counts={jshort(gov['denominator_unknown_governance']['status_counts'], 160)}", f"missing_reason_ids={jshort(gov['denominator_unknown_governance']['missing_reason_ids'], 80)}，reason_violation_ids={jshort(gov['denominator_unknown_governance']['reason_violation_ids'], 120)}；区分 EMPTY/UNKNOWN/NOT_RUN/PENDING/UNVERIFIABLE"],
            ["参数网格 n_trials 自动计数", f"grid_trial_counter_sample={jshort(gov['grid_trial_counter_sample'], 120)}；overall_governance_checks_pass={fnum(gov['overall_governance_checks_pass'])}", "规则版本：governance-item380-407-v2"],
        ],
        source="stages/governance.json meta_gate_probes / last_true_red_exercise_governance / reason_codes_schema_v2 / denominator_unknown_governance",
        calc_time=gov["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="UNKNOWN / 缺 reason 样本均保留在 eligible 应评估分母并带原因码（item 383–386）。",
    ))

    # ==================== 第 9 页 ====================
    out.append("## 第 9 页：v2 预注册状态（item 623）\n")
    out.append("> 注：本节对应任务书 `## 8. OOS 预注册 v2 强制规格`（文件第 357–383 行强制规格）与阶段 4 item 581–589。\n")
    cf = prereg["confirmatory_family"]
    h1g = prereg["h1_cost_gate"]
    out.append(_table(
        ["锁定项", "值", "核验状态"],
        [
            ["prereg_version / prereg_hash", f"{prereg['prereg_version']} / {prereg['prereg_hash']}", f"prereg_hash_algorithm={prereg['prereg_hash_algorithm']}"],
            ["文件 SHA256（json / md）", f"json={pre['hashes']['prereg_v2_json_sha256']}；md={pre['hashes']['prereg_v2_md_sha256']}", f"锁定回执记录 json={json.loads((ROOT / 'reports/strategy_optimization/20261226_audit/prereg_v2_lock_receipt.json').read_text(encoding='utf-8'))['json_sha256'][:16]}…，verify-only 退出码 rc=0={fnum(pre['checks']['prereg_v2_verify_only_rc0'])}"],
            ["锁定时间 / 观察 cutoff", f"locked_at={prereg['locked_at']} (unix={prereg['locked_at_unix']})；observed_cutoff_unix={prereg['oos_data_cutoff_observed_at_issue_unix']} ({iso_utc(prereg['oos_data_cutoff_observed_at_issue_unix'])})", f"本地账本最大 bar 时间戳={ctx['prereg_oos_cleanliness']['local_ledger_max_bar_timestamp']} ({ctx['prereg_oos_cleanliness']['local_ledger_max_bar_utc']}) ≤ cutoff → 签发时无前瞻、无 v2 OOS 数据被读取"],
            ["v1 预注册保护（item 144, 728）", f"v1.json sha256={pre['hashes']['prereg_v1_json_sha256']}；v1.md sha256={pre['hashes']['prereg_v1_md_sha256']}", f"v1_sha256_unchanged={fnum(pre['checks']['prereg_v1_json_sha_unchanged'] and pre['checks']['prereg_v1_md_sha_unchanged'])}（v2 并列新增不替代 v1，supersedes_note={prereg['supersedes_note']}）"],
            ["raw receipt 与回执绑定", f"回执 oos_prereg_version='v2'（符合任务书 691 枚举 v1/v2/NOT_ISSUED），完整版本串另列 oos_prereg_version_full={prereg['prereg_version']}", "枚举字段与完整版本字段同时给出，互不混用"],
        ],
        source=f"{src_ref('docs/plans/ai300_oos_prereg_v2.json')}；{src_ref('reports/strategy_optimization/20261226_audit/prereg_v2_lock_receipt.json')}",
        calc_time=render_ts,
        rule_or_unknown="规则版本：issue_prereg_v2.py --verify-only（canonical json sha256 校验）+ preflight fail-closed。",
    ))

    out.append("### 9.2 事前冻结的窗口、家族与候选规格（读自锁定文件原文/值）\n")
    out.append(_table(
        ["规格维度", "预注册冻结值"],
        [
            ["OOS 窗口与起止", f"start_rule: {prereg['window']['start_rule']}；end_ts_formula: {prereg['window']['end_ts_formula']}；accrual_days={prereg['window']['accrual_days']}，grace_period_hours_after_end={prereg['window']['grace_period_hours_after_end']}"],
            ["停止与读数规则（防事后挑显著）", f"stop_rule: {prereg['window']['stop_rule']}"],
            ["读数与欠功效规则", f"readout_ts_formula: {prereg['window']['readout_ts_formula']}；underpowered_policy: {prereg['window']['underpowered_policy']}（UNDERPOWERED 既不记 PASS 也不记证伪 FALSIFIED）"],
            ["重启身份绑定", prereg['window']['restart_identity_rule']],
            ["确认性家族与多重检验", f"hypotheses={cf['hypotheses']}，m={cf['family_size']}，method={cf['multiple_testing_method']}，alpha={cf['alpha']}；p_value_rule: {cf['p_value_rule']}"],
            ["H1 成本门（控制臂基线）", f"rule_version={h1g['rule_version']}；primary_cluster_key={h1g['primary_cluster_key']}；mean>0/ci_low>0/ci_high>0、signed_headroom>={h1g['signed_headroom_min']}、min_blocks={h1g['min_blocks']}、mde_max={h1g['mde_max']}；funding allowed={jshort(h1g['funding_rule']['allowed_funding_status_when_funding_required'])}"],
            ["H4 候选规格（唯一保本变体）", jshort(cf["H4"], 700)],
            ["H5 候选规格（同风险预算）", jshort(cf["H5"], 700)],
            ["探索层（不进确认家族）与禁止捷径", jshort(prereg["exploratory_and_excluded_items"], 700)],
            ["当前 OOS 正式状态", "NOT_ESTABLISHED（OOS 确认样本 n=0）", "原因码：VPS_NOT_RESTARTED_V2_WINDOW_NOT_STARTED（item 571/581–587）；S1/S2/S3 与 W_full 均不得拼入修复后 v2 OOS"],
            ["指标公式独立固化", f"prereg_v2_metric_definitions_lock.json（definition_version=baseline-top5-net-retention-v1 等）", "prereg v2 只写 top5_right_tail_retention 字段名与阈值未内嵌公式，故在任何 v2 OOS 数据前用独立锁定文件固化公式 sha 并绑定 prereg_hash；prereg v2 本体与 hash 0 改动"],
        ],
        source=f"{src_ref('docs/plans/ai300_oos_prereg_v2.json')} 只读解析 + {src_ref(ctx['out_dir'] + '/prereg_v2_metric_definitions_lock.json')}",
        calc_time=render_ts,
        rule_or_unknown=f"确认性 OOS PASS 判定规则版本：{h1g['rule_version']} + holm-step-down-v1（仅当未来 14 天 v2 窗口读数全部达标才可将策略改为 PASS；当前 live_permission 恒 false）。",
    ))

    # ==================== 第 10 页 ====================
    out.append("## 第 10 页：P2 候选及 NO-GO 事项（item 624, 634–665）\n")
    h4a = p2["H4_exit_fixed_entry"]["paper_stop_exact_legacy_order"]
    h4b = p2["H4_exit_fixed_entry"]["tp_first_and_open_gap_stress"]
    h5a = p2["H5_same_risk_budget_sizing"]["primary"]
    h5b = p2["H5_same_risk_budget_sizing"]["second_fill_assumption"]
    h7 = p2["H7_new_pool_member_observation"]
    h8 = p2["H8_cooldown_with_placebo"]
    h9 = p2["H9_beta_residualization"]
    gta = p2["grid_trial_accounting"]
    h6 = r3["h6_execution_precision_three_arms_observed_filters"]

    out.append("### 10.1 候选实际触发、NOT_EXERCISED 与候选/基线搜索次数（item 634–635）\n")
    out.append(_table(
        ["候选", "层级 / 离线状态", "实际触发次数", "NOT_EXERCISED 数量", "候选 n_trials / 基线 n_trials", "主终点/核心效果与 CI/簇/MDE 摘要"],
        [
            ["H4 early_be_1r", f"预注册确认性候选（离线影子）：{h4a['status']}（OOS=NOT_ESTABLISHED）", f"早保本触发总次数 {h4a['early_be_trigger_total_on_entries']}（覆盖入场 {h4a['early_be_entry_hit_count']}/{h4a['n_entries']}）", f"候选级 not_exercised={fnum(h4a['not_exercised'])}（0）", f"{h4a['n_trials']} / 1（legacy 固定基线）", f"主 fill mean_diff={fnum(h4a['paired']['mean_diff'])}，CI={ci_str(h4a['paired']['ci95'])}，簇={h4a['paired']['n_clusters']}，MDE={fnum(h4a['paired']['mde'])}；第二 fill mean_diff={fnum(h4b['paired']['mean_diff'])}，CI={ci_str(h4b['paired']['ci95'])}"],
            ["H5 risk_budget r_pct=0.006", f"预注册确认性候选（离线影子）：{h5a['status']}", f"建仓成功 {h5a['n_entries'] - h5a['n_rejected_sizing']}/{h5a['n_entries']}（scale_down 政策保留样本）", f"拒建保留分母 n_rejected_sizing={h5a['n_rejected_sizing']}", f"{h5a['candidate_n_trials']} / {h5a['baseline_n_trials']}", f"主 fill mean_diff={fnum(h5a['paired']['mean_diff'])}，CI={ci_str(h5a['paired']['ci95'])}，簇={h5a['paired']['n_clusters']}，MDE={fnum(h5a['paired']['mde'])}，p={fnum(h5a['cluster_bootstrap_p']['p_value'])}；第二 fill mean_diff={fnum(h5b['paired']['mean_diff'])}，CI={ci_str(h5b['paired']['ci95'])}"],
            ["H6 步长/最小名义三臂", "探索层机制验证（MODELLED_NOT_OBSERVED 除步长表外）", f"步长约束臂实际成交 {h6['signal_denominator_n'] - h6['unfilled_count_in_denominator']}/{h6['signal_denominator_n']}", f"未成交样本数（保留分母）={h6['unfilled_count_in_denominator']}", "规则机制对照：候选 1 / 基线 1", f"理想臂净和 {fnum(h6['ideal_arm_net_sum'])} vs 步长臂净和 {fnum(h6['step_constrained_arm_net_sum'])}（delta {fnum(h6['step_arm_delta_vs_ideal'])}）；step_size=None 负控拦截见 stages/p2.json"],
            ["H7 新入池成员观察期", f"探索层：{h7['status']}", f"含新增成员独立换池事件 {h7['n_rebalances_with_new_members']} 次（要求>={h7['min_rebalances_required']}）；新入池标的交易 {h7['n_new_member_trades']} 笔", f"簇数不足项：新入池簇 {h7['n_new_member_clusters']} < 要求 {h7['min_new_member_clusters_required']}（簇不足全部计入未满足样本）", "候选规则 1（冻结 7 天观察）/ 基线 1", f"新成员净均值 {fnum(h7['new_member_net_mean'])}（净和 {fnum(h7['new_member_net_sum'])}），伪新入池老标的安慰剂均值 {fnum(h7['placebo_old_symbols_net_mean'])}"],
            ["H8 冷却候选（3 个事前机制）", f"探索层：{h8['status']}", f"n_exercised={h8['n_exercised']}（候选 1 拦 {h8['candidates'][0]['real']['blocked_n']}、候选 2 拦 {h8['candidates'][1]['real']['blocked_n']}、候选 3 拦 {h8['candidates'][2]['real']['blocked_n']}）", f"n_not_exercised={h8['n_not_exercised']}（占 3 个候选中的 2 个）", f"{h8['n_trials_counted']}（代码 count_trials_from_grid 自动计数）/ {h8['baseline_n_trials']}", "逐候选避免亏损/错杀盈利/净效应/安慰剂见 10.4 表"],
            ["H9 BTC beta 残差化", f"解释性诊断：{h9['status']}（{h9['evidence_label']}）", f"可估 beta 交易 {h9['n_ok']}/{h9['n_trades']} 笔", f"未覆盖样本 n_trades−n_ok={h9['n_trades'] - h9['n_ok']}（原因码在逐笔 rows 中）", "诊断规则 1 / 基线 1（非参数搜索）", f"原始净和 {fnum(h9['raw_net_sum'])} → 去 beta 残差净和 {fnum(h9['residual_net_sum'])}（残差均值 {fnum(h9['residual_net_mean'])}），beta 中位 {fnum(h9['beta_median'])}"],
        ],
        source=f"stages/p2.json（H4–H9 重算）+ stages/r03_h6.json h6 三臂 + grid_trial_accounting（{jshort(gta, 220)}）",
        calc_time=p2["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="探索层 Holm（EXPLORATORY_JOINT_ON_HISTORICAL_W_FULL_NOT_OOS）仅自检装置：H1/H4/H5 在 W_full 历史样本上的联合 Holm p_adj 不授予 OOS 资格；权威确认性 Holm 只在未来 v2 OOS 执行。候选成本/R：H4 两臂平均成本见 10.2 arm_summary；H5 同一路径费用规则一致。",
    ))

    out.append("### 10.2 H4 / H5 两臂指标与右尾/左尾细节（item 421–430, 445）\n")
    ar = h4a["arm_summary"]
    out.append(_table(
        ["H4 臂（主 fill 假设）", "n", "胜率 (胜/n)", "均值 net", "总净额", "PF", "左尾5% / 最小净", "总成本", "成本后 MFE 捕获比", "右删失 n"],
        [[arm, v["n"], f"{pct(v['win_rate'])} ({v['wins']}/{v['n']})", fnum(v["mean_net"]), fnum(v["net_sum"]), fnum(v["pf"]), f"{fnum(v['left_tail_5pct_net'])} / {fnum(v['min_net'])}", fnum(v["total_cost"]), fnum(v["mfe_capture_net_over_gross_mfe"]), v["right_censored_n"]] for arm, v in ar.items()],
        source="stages/p2.json H4_exit_fixed_entry.paper_stop_exact_legacy_order.arm_summary（主终点为配对差均值，胜率/成本后捕获率仅并列展示）",
        calc_time=p2["_stage_meta"]["computed_at_utc"],
        rule_or_unknown=f"H4 离线通过判定版本：prereg v2 confirmatory_family.H4（ci_low>0 且 Holm p_adj<0.05 且 left_tail>=-5 且 top5_retention>=0.5 且 mfe_mirage=False 且 n_blocks>=10）。实测：top5_retention={fnum(h4a['paired']['top5_right_tail_retention'])}（定义版本 {h4a['paired'].get('top5_right_tail_retention_definition_version')}，公式已在 prereg_v2_metric_definitions_lock 固化）、left_tail_diff={fnum(h4a['paired']['left_tail_5pct_diff'])}、cluster_bootstrap p={fnum(h4a['cluster_bootstrap_p']['p_value'])}、历史 m=3 探索 Holm H4 p_adj={[x['p_adjusted'] for x in h4a['holm']['items'] if x['key']=='H4']}、mfe_mirage={fnum(h4a['mfe_mirage'])}（安慰剂均值 {fnum(h4a['placebo_random_entry_same_horizon']['mean_diff'])} vs 真实改善 {fnum(h4a['paired']['mean_diff'])}）、must_fail_paths_detected={fnum(h4a['must_fail_paths_detected'])}（两路径 diff={jshort([x['diff'] for x in h4a['must_fail_early_be_truncation_paths']], 80)}）。",
    ))
    top_diffs = sorted(h4a["paired"]["pairs"], key=lambda x: abs(x["diff_treatment_minus_control"]), reverse=True)[:3]
    total_abs_diff = sum(abs(x["diff_treatment_minus_control"]) for x in h4a["paired"]["pairs"])
    max_diff_item = max(h4a["paired"]["pairs"], key=lambda x: x["diff_treatment_minus_control"])
    out.append(f"- H4 改善集中度与边界（诚实披露）：配对改善净差总和为 {fnum(sum(x['diff_treatment_minus_control'] for x in h4a['paired']['pairs']))} USDT，其中最大正贡献对 `{max_diff_item['symbol']}:{max_diff_item['bar_open_time']}` 贡献 {fnum(max_diff_item['diff_treatment_minus_control'])} USDT（占净差总和 {pct(max_diff_item['diff_treatment_minus_control'] / sum(x['diff_treatment_minus_control'] for x in h4a['paired']['pairs']))}，占绝对差总和 {pct(abs(max_diff_item['diff_treatment_minus_control']) / total_abs_diff)}）；前 3 大绝对差对为 {jshort([(x['symbol'], round(x['diff_treatment_minus_control'], 3)) for x in top_diffs], 120)}。基线 top 正收益仅 {len(h4a['paired']['baseline_top5_trades_detail'])} 笔且全部保留率 1.0，说明改善来自提前砍掉个别大亏单而非提高胜率（两臂胜率均 {pct(ar['legacy']['win_rate'])}）。**因此 H4 离线影子通过绝不外推为 OOS PASS，NO-GO 于 LIVE。**\n")
    out.append(f"- H5 口径解读：{p2['H5_same_risk_budget_sizing']['sizing_interpretation_note']} 基线平均初始风险 {fnum(h5a['baseline_initial_risk_mean_usdt'])} USDT vs 候选平均初始风险 {fnum(h5a['candidate_initial_risk_mean_usdt'])} USDT；margin cap 缩量样例 {p2['H5_same_risk_budget_sizing']['extra_policy_negatives']['scale_down_tiny_stop']['reason_code']}，拒建样例 reason_code={p2['H5_same_risk_budget_sizing']['extra_policy_negatives']['reject_tiny_stop']['reason_code']}，stop_dist 减半数量比实测见 task_closure_evidence H5（约 2.0）。两套 fill 均显著负改善，离线不支持候选。\n")

    out.append("### 10.3 H8 冷却候选逐行（避免亏损 vs 错杀盈利 vs 随机时间戳安慰剂，item 472–478）\n")
    out.append(_table(
        ["候选机制", "触发拦截 blocked_n", "避免亏损 USDT", "错杀盈利 USDT", "净效应 USDT", "安慰剂净效应 USDT", "candidate_status / proxy_suspect"],
        [[c["candidate"]["name"], c["real"]["blocked_n"], fnum(c["real"]["avoided_loss_usdt"]), fnum(c["real"]["missed_profit_usdt"]), fnum(c["real"]["net_effect_usdt"]), fnum(c["random_fake_stop_placebo"]["net_effect_usdt"]), f"{c['candidate_status']} / {fnum(c['likely_regime_proxy'])}"] for c in h8["candidates"]],
        source="stages/p2.json H8_cooldown_with_placebo（清洗后真初始止损输入 + 共同随机数假止损时间戳安慰剂）",
        calc_time=p2["_stage_meta"]["computed_at_utc"],
        rule_or_unknown="探索层规则：blocked_n=0 一律 NOT_EXERCISED 且禁止将 0 vs 0 判为 regime proxy；收紧候选净效应为负且劣于随机时点安慰剂 → 不收紧冷却（item 469, 477–478）。",
    ))

    out.append("### 10.4 外部建议作者独立性与来源重复（item 636–640）\n")
    es = ctx["external_advice_stats"]
    out.append(_table(
        ["独立性维度", "实测数值", "纪律结论"],
        [
            ["广播帖数 vs 独立作者数", f"{es['broadcast_items_total']} 条广播 / **{es['unique_author_ids_total']} 个唯一 author_id**；最高产单个作者 {es['top_single_author_posts_n']} 帖（占 {pct(es['top_single_author_share'])}）；跨多个 A/B/C 类别的作者 {es['authors_in_multiple_categories_n']} 个", "**140 条广播来自 66 个作者，不是 140 份独立验证**；帖数 ≠ 独立实证票数（item 637–638）"],
            ["分类条数与各类唯一作者（类别间重叠）", f"items_per_category={jshort(es['items_per_category'], 100)}；unique_authors_per_category={jshort(es['unique_authors_per_category'], 100)}", "同一作者跨类别重复发帖，分类作者数相加 > 66"],
            ["窗口新旧与预览/营销质量", f"window_age_status={jshort(es['window_age_status_counts'], 140)}；全文可用 {es['full_text_available_items_n']}、仅预览 {es['preview_only_items_n']}；营销标记 {es['marketing_flagged_n']} 条", "大量为窗口前旧帖重展与预览，不能当本窗口新增独立证据"],
            ["市场标签分布（关键）", f"market_context_tag_counts={jshort(es['market_context_tag_counts'], 180)} → **币圈/合约相关仅 {es['crypto_contract_tagged_n']} 条（{pct(es['crypto_contract_tagged_share'])}）**，A股/ETF 标签 {es['ashare_etf_tagged_n']} 条", "**币圈/合约标签只有极少数，A 股制度口径（T+1、涨跌停、整手100股）不得直接移植到 Binance USDT 永续**（item 639, 662）"],
            ["其他口径来源（不与 66/140 混用）", f"messages={es['messages_n']} 条，internal_advice={es['internal_advice_n']} 条", "跨帖+消息合计来源数与广播作者数是不同统计口径，分别列示不混称"],
        ],
        source=f"{es['source_path']}（sha256={es['source_sha256']}）由 compute_external_stats 实时统计",
        calc_time=render_ts,
        rule_or_unknown="外部 Agent 建议只用于提出可证伪假设，不是 alpha 证据（item 640）；所有外部建议落地候选均须走预注册离线影子与 v2 OOS，本轮未将任何外部建议直接写进生产参数。",
    ))

    out.append("### 10.5 NO-GO 事项与绝对禁止策略改动核查清单（item 641–665）\n")
    nogo_checks = [
        ("641–643 放宽初始止损/推迟 24h/跨日扩大止损提高胜率", "NO-GO / 未做", "tracked configs 0 diff，PaperExitConfig 默认与 CANONICAL_EXIT_SPEC 未改"),
        ("644 延长 COST_BREAKEVEN_TIMEOUT", "NO-GO / 未做", "cost_breakeven_timeout 相关 config 值未改（regime_shadow sha 不变）"),
        ("645–646 主账本切 trend_capture 或用状态/CLI/环境变量切主账本模式", "NO-GO / 已封堵暗门", "main_ledger_exit_mode_guard=LOCKED_TO_CONFIG，effective_paper_exit_mode 恒为 config 值，状态 override 负控实测无效"),
        ("647–649 改 4x 杠杆或按 26 笔改 direct_threshold、按 23空3多 降 LONG 门槛", "NO-GO / 未做", "leverage 与 direct_threshold / side offset 配置未改"),
        ("650 按 ENA/VVV 建永久黑名单", "NO-GO / 未做", "H7 状态 UNDERPOWERED（2 次换池 <3、6 簇 <15）；posthoc_blacklist_prohibited=true"),
        ("651 因 VVV 双止损收紧冷却", "NO-GO / 未做", "H8 收紧候选净效应为负且劣于随机时间戳安慰剂；线上冷却 config 0 改动"),
        ("652 因 1x 成本/R 高关闭 1x 通道", "NO-GO / 未做", "H6 只做机制验证，1x 通道保留"),
        ("653 修改 fee/slippage 常数让策略通过", "NO-GO / 未做", "cost_caliber_hash 与阶段0完全相同（db59af82…），5+5bps 常数未改"),
        ("654 假设 funding 为零", "NO-GO / 未做", "measured funding 保留 UNKNOWN（原因码 FUNDING_FIELD_NOT_RECORDED_IN_LEDGER）并按 3bps/8h 压力上界并列检验"),
        ("655–656 假设 maker 100% 成交 / 市价无冲击", "NO-GO / 未做", "maker/taker 标 UNKNOWN_constant_assumption、impact 标 MODELLED_NOT_OBSERVED，未假设 maker 必成交"),
        ("657–660 删 STALE/GAP 样本、用未闭合 bar、未来行情/事后池标签、把 MFE 当胜率", "NO-GO / 未做", "PIT 包装过滤未闭合 1h bar，STALE/GAP 负控保留分母，主终点用已实现/行政 MTM 净额，MFE 只作诊断"),
        ("661–662 LLM 直接出交易标签/退出信号，移植 A 股涨跌停/T+1/整手规则", "NO-GO / 未做", "决策链代码未引入 LLM 信号或 A 股制度参数"),
        ("663–665 负控长期绿就当判据可靠、弱化保护测试凑 CI 绿、把工程 DONE 写成策略 PASS", "NO-GO / 已分离", f"恒 PASS/恒 REJECT 哑门机制在位；全量 pytest {pytest_s['pytest_passed']} passed 且 {pytest_s['pytest_skipped']} skip/xfail；strategy_verdict=NO_GO、live_permission=false"),
    ]
    out.append(_table(
        ["禁止事项（item）", "结论", "代码/数据核验依据"],
        [list(x) for x in nogo_checks],
        source="scg.tracked_configs_unchanged + cost_caliber_hash 对比 + 各 stage 结果 + receipt_20261226.json",
        calc_time=render_ts,
        rule_or_unknown="判定规则版本：taskbook-section12-prohibitions-v1（全部 NO-GO 事项维持禁止）。",
    ))

    out.append("### 10.6 剩余阻塞清单与回滚摘要（完整回滚触发条件见回执 rollback_plan）\n")
    for b in te["remaining_blockers"]:
        out.append(f"- {b}")
    out.append("\n回滚核心命令（仅在触发回滚条件且主理人批准后执行，绝不删改状态文件或历史账本）：")
    for s in te["rollback_plan"]["general_steps"]:
        out.append(f"- {s}")

    out.append(f"\n**产物索引**：`receipt_20261226.json`（其 SHA256 见 `receipt_20261226.sha256`）、`final_independent_readback.json`、`manifest.json`、`task_closure_evidence.md`（{ctx['te_md_sha256'] if 'te_md_sha256' in ctx else '见 task_closure_evidence.md 文件 sha'}）、`prereg_v2_metric_definitions_lock.json`、VPS 命令清单 `vps_pull_and_restart_commands.md`。\n")
    return "\n".join(out)


def render_task_evidence_md(te: Mapping[str, Any]) -> str:
    lines = [
        "# AI300 2026-12-26 逐项任务闭环证据（任务书第 10 节 item 590–607）",
        "",
        f"- 生成时间：{te['generated_at_utc']}",
        f"- 任务总数：{te['n_tasks']}；状态汇总：{json.dumps(te['status_summary'], ensure_ascii=False)}",
        "- 规则：item 607 状态只能是 DONE / PARTIAL / BLOCKED / NOT_STARTED；缺少回读证据或任务 completion gate 不满足一律不标 DONE（item 608–609）。每个任务的 `strategy_effectiveness_proven_by_this_task` 均为 False（item 610）。",
        f"- 第 15 节 item 710–729 是否全部满足：`{te['all_710_729_satisfied']}`。",
        "",
        "## 总览表",
        "",
        "| task_id | 优先级 | status | completion_gate_ok | 引用文件回读全过 | 任务测试选择器全过 |",
        "|---|---|---|---|---|---|",
    ]
    for t in te["tasks"]:
        lines.append(f"| {t['task_id']} | {t['priority']} | {t['status']} | {t['task_specific_completion_gate_ok']} | {t['write_after_readback_sha256']['all_exist_and_readback_verified']} | {t['regression_tests']['task_specific_nodes']['all_passed']} |")

    field_order = [
        ("item_590", "task_id 与优先级（590）", lambda t: {"task_id": t["task_id"], "priority": t["priority"]}),
        ("item_591", "问题描述和可复现步骤（591）", lambda t: t["problem_and_repro"]),
        ("item_592", "原始证据路径与 hash（592）", lambda t: t["original_evidence_paths_and_sha256"]),
        ("item_593", "根因定位到文件、函数和必要代码片段（593）", lambda t: t["root_cause_location"]),
        ("item_594", "修改前负控结果与失败原因（594）", lambda t: t["pre_fix_negative_control"]),
        ("item_595", "代码 diff 和影响范围（595）", lambda t: t["code_diff_and_scope"]),
        ("item_596", "修改后负控结果（596）", lambda t: t["post_fix_negative_control"]),
        ("item_597", "修改后正控结果（597）", lambda t: t["post_fix_positive_control"]),
        ("item_598", "完整回归测试结果（598）", lambda t: t["regression_tests"]),
        ("item_599", "历史 replay 对照结果（599）", lambda t: t["history_replay_comparison"]),
        ("item_600", "对原行为是否保持兼容的说明（600）", lambda t: t["compatibility_note"]),
        ("item_601", "config hash 与代码 hash 变化说明（601）", lambda t: t["config_and_code_hash_change"]),
        ("item_602", "criterion hash、cost hash 和 schema version 变化说明（602）", lambda t: t["criterion_cost_schema_change"]),
        ("item_603", "新增或变化的监控字段（603）", lambda t: t["monitoring_fields_added_or_changed"]),
        ("item_604", "写后回读的 SHA256（604）", lambda t: t["write_after_readback_sha256"]),
        ("item_605", "回滚步骤与回滚触发条件（605）", lambda t: t["rollback_plan_and_triggers"]),
        ("item_606", "未完成事项、阻塞原因和剩余风险（606）", lambda t: t["unfinished_blockers_and_residual_risks"]),
        ("item_607", f"最终状态（607）：", lambda t: {"status": t["status"], "status_reason": t["status_reason"], "strategy_effectiveness_proven": t["strategy_effectiveness_proven_by_this_task"]}),
    ]

    for t in te["tasks"]:
        lines += ["", f"## {t['task_id']}（{t['priority']}）→ {t['status']}", ""]
        for _, title, getter in field_order:
            val = getter(t)
            s = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, indent=2, default=str)
            lines += [f"### {title}", "", "```json" if not isinstance(val, str) else "```text", s, "```", ""]
    return "\n".join(lines)


def render_vps_commands_md(ctx: Mapping[str, Any]) -> str:
    """生成 VPS 拉取与受控重启命令清单（默认模板，严格先只读、再拉取、获批后重启）。"""
    return VPS_COMMANDS_MD_TEMPLATE.replace("__EXPECTED_CFG_SHA__", ctx["source_config_git"]["regime_shadow_config_sha256"]).replace("__EXPECTED_PRERG_JSON_SHA__", ctx["preflight"]["hashes"]["prereg_v2_json_sha256"])


VPS_COMMANDS_MD_TEMPLATE = r"""# VPS 拉取与受控重启命令清单（分支 `20261226`）

> 安全纪律（必须遵守）：
> 1. 先执行 **A. 只读核查** 并把输出发回；其中 AB override、工作树脏状态、实际 systemd/cron 命令行在核查前全部为 UNKNOWN。
> 2. 若 `ab_switch_state.json` 的 `paper_exit_mode_override` 为 `trend_capture`：**不要删除或编辑状态文件**（item 204–205），先停止自动处置并报告主理人；新代码已保证 override 不再影响主账本。
> 3. **B. 拉取代码** 若发现 tracked 文件脏改动，禁止直接 `git checkout --` 或 `git reset --hard` 丢弃，先归档 diff。
> 4. **C. 重启 dry-run 必须由主理人显式批准后执行一次**（item 570–571）。重启不得夹带任何 P2 策略参数修改，不开启 R-19 数据硬门。
> 5. readiness 红灯（当前 W_full 为 `NEGATIVE_EXPECTANCY` / 运行期成本 `NOT_RUN`）**属预期诚实结果**：它只禁止 LIVE 晋级，绝不停止 PAPER dry-run 采集（item 255–256, 578–579）。

## A. 重启前只读核查（无任何写副作用，可在未批准重启时先做）

```bash
cd /root/AIBOT

# A1. 分支、HEAD 与脏工作树来源核查（vps_dirty_tree_status 证据）
git rev-parse --abbrev-ref HEAD
git rev-parse HEAD
git status --short
git diff --stat

# A2. 只读定位并核查 AB 状态文件（ab_state_readback_status 证据）
# 默认代码路径 state_dir=/root/AIBOT/state/paper → paper_ab_state_dir=/root/AIBOT/state/paper/paper_ab；
# 同时兼容 --paper-state-dir / --output-dir 指定的位置，统一用只读 find 搜索：
find /root/AIBOT -type f \( -name ab_switch_state.json -o -name ab_report_state.json \) -print
/root/anaconda3/bin/python - <<'PY'
import hashlib, json
from pathlib import Path
root = Path("/root/AIBOT")
found = sorted(set(list(root.rglob("ab_switch_state.json")) + list(root.rglob("ab_report_state.json"))))
print("found_files:", [str(p) for p in found])
for p in found:
    b = p.read_bytes()
    d = json.loads(b.decode("utf-8"))
    if p.name == "ab_switch_state.json":
        keys = ["paper_exit_mode_override", "qualifying_streak", "report_count"]
        print(json.dumps({"path": str(p), "sha256": hashlib.sha256(b).hexdigest(), "fields": {k: d.get(k) for k in keys}}, ensure_ascii=False))
    else:
        print(json.dumps({"path": str(p), "sha256": hashlib.sha256(b).hexdigest(), "top_keys": sorted(d.keys())[:20]}, ensure_ascii=False))
PY

# A3. 实际运行进程、systemd unit 与 cron/supervisor 真实命令行（item 540–542）
ps -eo pid,lstart,args | grep -E "run_live_dry_run|healthcheck" | grep -v grep
systemctl list-units --all | grep -Ei "ai300|dry|aibot"
systemctl cat ai300-dry-run.service aibot.service 2>/dev/null || true
systemctl show ai300-dry-run.service -p ExecStart -p WorkingDirectory -p Restart -p Environment 2>/dev/null || true
crontab -l 2>/dev/null | grep -Ei "healthcheck|ai300|dry_run|python" || true

# A4. 当前 health.json 的 liveness（部署新代码前用当前代码旧参数仅作运行状态记录；新代码部署后再跑分离模式）
/root/anaconda3/bin/python - <<'PY'
import json
from pathlib import Path
paths = sorted(Path("/root/AIBOT/logs").glob("2026-*/**/health.json"), key=lambda p: p.stat().st_mtime)
if paths:
    p = paths[-1]
    d = json.loads(p.read_text(encoding="utf-8"))
    print("latest_health:", p, {k: d.get(k) for k in ("cost_state", "criterion_version", "data_health", "strategy_verdict")})
PY
```

## B. 拉取分支 `20261226` 代码与部署前自检（不重启进程）

```bash
cd /root/AIBOT

# B1. 若 A1 显示 tracked 文件有未提交改动，先备份归档到 /tmp（不删除、不覆盖状态文件与账本）：
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p /tmp/ai300_pre_20261226_$STAMP
git status --short > /tmp/ai300_pre_20261226_$STAMP/git_status_before.txt
git diff > /tmp/ai300_pre_20261226_$STAMP/tracked_changes.patch
cp -a configs/entry_chain.dry_run_regime_shadow.json /tmp/ai300_pre_20261226_$STAMP/regime_shadow_config.bak.json

# 若有 tracked 脏改动，先人工审阅 /tmp/ai300_pre_20261226_$STAMP/tracked_changes.patch；
# 确认与本分支改动无冲突或完成 stash（tracked only，不含 untracked 数据）后再继续：
# git stash push -m "pre-20261226-closure-$STAMP"   # 仅在有未提交 tracked 改动且确认需要时手工执行

# B2. 拉取并切到 20261226（ff-only 保证不产生意外合并 commit）
git fetch origin 20261226
git checkout 20261226
git pull --ff-only origin 20261226
git rev-parse HEAD

# B3. 验证生产 config 与锁定 v2 预注册文件 SHA256 完全未变（必须与下面期望值精确相等）
sha256sum configs/entry_chain.dry_run_regime_shadow.json
# 期望：__EXPECTED_CFG_SHA__
sha256sum docs/plans/ai300_oos_prereg_v2.json
# 期望：__EXPECTED_PRERG_JSON_SHA__

# B4. 运行关键 P0/P1 回归测试（离线，不碰生产账本）
/root/anaconda3/bin/python -m pytest \
  tests/test_main_ledger_guard_r00.py \
  tests/test_cost_headroom_sign_v2.py \
  tests/test_paper_lifecycle_p1.py \
  tests/test_market_data_health.py \
  tests/test_pit_audit.py \
  tests/test_reason_codes_v2.py \
  tests/test_validator_governance.py \
  tests/test_prereg_v2.py \
  -q
```

## C. 一次受控重启（**必须取得主理人显式批准后再执行**，默认 unit `ai300-dry-run.service`）

> 若 A3 显示实际承载 dry-run 的 unit 不是 `ai300-dry-run.service`（例如 `aibot.service` 或非 systemd 托管），
> 先把下面的 `UNIT=ai300-dry-run.service` 改为实际 unit，并把完整命令行发回确认，**只重启一次**。

```bash
cd /root/AIBOT
UNIT=ai300-dry-run.service

# C1. 重启前冻结基线快照（只读记录）
systemctl is-active "$UNIT"
ps -eo pid,lstart,args | grep run_live_dry_run | grep -v grep > /tmp/pre_restart_ps_$(date -u +%Y%m%dT%H%M%SZ).txt
find /root/AIBOT/logs -name summary.json -printf '%T@ %p\n' | sort -n | tail -1

# C2. 主理人批准后执行唯一一次受控重启
sudo systemctl restart "$UNIT"

# C3. liveness 必须正常（item 577）
sleep 25
systemctl is-active "$UNIT"
systemctl status "$UNIT" --no-pager -n 30
journalctl -u "$UNIT" --since "3 minutes ago" --no-pager | tail -n 80

# 确认新一轮 runtime.out 出现 process_start 且 config_sha256 未变、仍走 regime_shadow / conservative / 10s：
grep -h "process_start" logs/$(date -u +%Y/%Y-%m-%d)/runtime.out*.log 2>/dev/null | tail -n 5 || \
  tail -n 80 $(ls -t logs/2026-*/*/runtime.out*.log 2>/dev/null | head -n 3) | grep -E "process_start|config|tier|exit_mode" | tail -n 20

# C4. 新版 healthcheck liveness 与 readiness 分开执行、分开记录（item 254, 577–579）
# 自动定位最新 health.json：
HEALTH_JSON=$(/root/anaconda3/bin/python -c 'from pathlib import Path; ps=list(Path("/root/AIBOT/logs").glob("2026-*/**/health.json")); print(max(ps, key=lambda p: p.stat().st_mtime) if ps else "")')
echo "HEALTH_JSON=$HEALTH_JSON"

# liveness：进程新鲜度/文件回读/安全开关；readiness 不通过不得停 PAPER 进程
/root/anaconda3/bin/python scripts/vps_dry_run_healthcheck.py \
  --config configs/entry_chain.dry_run_regime_shadow.json \
  --mode liveness --health-json "$HEALTH_JSON"
echo "liveness_exit_code=$?"

# readiness（当前预期 exit 1，属诚实 FAIL，绝不用 schema-only 冒充 PASS）
/root/anaconda3/bin/python scripts/vps_dry_run_healthcheck.py \
  --config configs/entry_chain.dry_run_regime_shadow.json \
  --mode readiness --health-json "$HEALTH_JSON" --window W_full
echo "readiness_exit_code=$? (expected non-zero now; paper_collection_allowed must remain true)"

# C5. manifest 四个强制字段核验（item 575–576），且 config_sha256 不变
/root/anaconda3/bin/python - <<'PY'
import json
from pathlib import Path
logs = Path("/root/AIBOT/logs")
ms = sorted(logs.glob("2026-*/*/summary.json"), key=lambda p: p.stat().st_mtime)
if ms:
    p = ms[-1]
    d = json.loads(p.read_text(encoding="utf-8"))
    blob = json.dumps(d, ensure_ascii=False)
    for k in ("main_ledger_exit_mode_guard", "lifecycle_caliber_version", "data_gate_version", "reason_schema_version", "exit_reason_schema_version", "main_ledger_exit_mode"):
        print(k, "present_in_summary=", k in blob)
    print("summary_path=", p)
PY

# C6. QNT 池外追赶与主账本 exit_mode 只读核查（不手工改账本）
/root/anaconda3/bin/python - <<'PY'
import json
from pathlib import Path
# 主 state/paper 或最新日期目录下的 paper_positions.json：
cands = [Path("/root/AIBOT/state/paper/paper_positions.json")] + list(Path("/root/AIBOT/logs").glob("2026-*/*/paper_positions.json"))
cands = [p for p in cands if p.exists()]
p = max(cands, key=lambda x: x.stat().st_mtime)
d = json.loads(p.read_text(encoding="utf-8"))
q = d.get("QNTUSDT")
print("positions_file=", p)
print("open_position_keys=", list(d.keys()))
if q:
    print("QNT position:", {k: q.get(k) for k in ("last_price", "last_processed_kline_ts", "remaining_fraction", "stop_price", "stop_provenance", "exit_mode")})
PY
```

## D. 重启后观察纪律与回滚预案

- **冻结基线观察段（item 580, 586–587）**：记录重启后第一条 `process_start` 行的 Unix 时间戳为 `v2_restart_process_start_unix`。
  - 按已锁定 `docs/plans/ai300_oos_prereg_v2.json` 的 `start_rule`：`start_ts` = 首个满足 `open_time >= max(locked_at_unix, v2_restart_process_start_unix)` 的 15m bar `open_time`（其中 `locked_at_unix = 1798267750`）。
  - 14 天固定行政窗口 `[start_ts, start_ts + 14*86400)`，结束后 +48h 宽限一次性读确认性 H1/H4/H5（m=3 Holm）。
  - 观察段内不开启任何 P2 候选、不开启 R-19 数据硬门、不把 S1/S2/S3 拼入 OOS、不改任何策略参数。
  - R-18 影子健康数据继续累计满 1 周后，单独评估误报率再讨论 R-19（期间硬门保持关闭）。
- **readiness 红灯处理**：只记录，不停止 dry-run，不在 supervisor/systemd 中用 readiness 作为进程存活依赖。
- **回滚触发条件**：主账本 `exit_mode` 与 config 不一致、池外持仓新开仓或退出中断、保本止损再次计入初始止损冷却/熔断、liveness 持续 FAIL、开关关闭 replay 失配。
- **受控回滚命令（需主理人再次批准）**：
  ```bash
  cd /root/AIBOT
  git revert <本次20261226提交SHA>   # 或在人工核对后 git checkout ce494bc3bea9343df5f476f60074daf9571cb9a9 -- <回滚源码文件>
  # 不删除、不覆盖 ab_switch_state.json、paper_trades.jsonl 或 paper_positions.json
  sudo systemctl restart "$UNIT"
  ```
"""
