"""成本余量判据（cost sign rule v2）的纯常量单一真相源。

本模块**只放常量**，不 import 任何 scripts 或运行期模块，供以下三方逐字引用：
- ``scripts/analysis/cost_headroom.py``（``classify_cost_headroom`` 纯函数判定）；
- ``scripts/analysis/opt20261220/cost_caliber_audit.py``（离线回放成本闸门）；
- ``src/observability/criterion_registry.py``（``C-COST-01.expected`` 与哈希）。

有符号口径（R-01 / 任务书 item 126-134）：
``cost_headroom`` 与 ``signed_headroom`` 一律为 ``mean / cost``（保留正负号）；
``abs(mean)/cost`` 只能放在 ``abs_cost_ratio_diagnostic`` 诊断字段里，绝不参与判定。
"""
from __future__ import annotations

COST_CRITERION_RULE_VERSION = "cost-sign-rule-v2-20261226"

#: 预注册最小独立簇数（``symbol|utc_day`` 块数）。9 簇必 UNDERPOWERED，10 簇只是门槛而非自动 PASS。
MIN_BLOCKS = 10

#: 预注册目标效应（USDT/笔），沿用既有 prereg 目标效应（非本轮数据拟合）。
DEFAULT_TARGET_EFFECT_USDT = 1.4048

#: funding_required=True 时允许放行的 funding_status 白名单。
FUNDING_PASS_STATUSES = frozenset({"MEASURED_OK", "STRESS_BOUND_OK", "NOT_APPLICABLE_PROVEN"})

#: funding_required=True 时判 UNKNOWN / FUNDING_MISSING 的缺失态（含 None）。
FUNDING_MISSING_STATUSES = frozenset({"UNKNOWN", "NOT_RECORDED"})

#: 成本判据状态集合的展示顺序（精确分支触发顺序以 COST_PASS_RULE_TEXT 第 1~9 步为准；
#: 其中 UNDERPOWERED 的块数分支在第 3 步、MDE 分支在第 7 步，UNKNOWN 也在第 2/4/9 步出现）。
COST_STATUS_PRIORITY: tuple[str, ...] = (
    "INVALID_INPUT",
    "UNKNOWN",
    "UNDERPOWERED",
    "NEGATIVE_EXPECTANCY",
    "NO_EDGE_OR_COST_BOUND",
    "NOT_ESTABLISHED",
    "PASS",
)

#: PASS 充要条件与优先级唯一正文中英文文本（C-COST-01.expected、JSON、文档逐字一致）。
COST_PASS_RULE_TEXT = (
    "cost-sign-rule-v2-20261226 有符号成本余量规则（signed cost-headroom rule）: "
    "PASS 当且仅当以下全部同时成立 (PASS iff ALL hold simultaneously): "
    "(1) mean>0 且 ci_low>0 且 ci_high>0（95% CI 不跨 0 且下界严格大于 0; ci_low==0 不 PASS）; "
    "(2) signed_headroom = mean/cost >= min_headroom（默认 1.0）; "
    "(3) n_blocks >= min_blocks（默认 MIN_BLOCKS=10, symbol|utc_day 簇数; 9 簇必 UNDERPOWERED）; "
    "(4) 若提供 mde 则 mde <= target_effect（默认 DEFAULT_TARGET_EFFECT_USDT=1.4048）; "
    "(5) 若 funding_required=True 则 funding_status ∈ {MEASURED_OK, STRESS_BOUND_OK, NOT_APPLICABLE_PROVEN} "
    "（funding UNKNOWN / NOT_RECORDED / None 不放行）。"
    "状态优先级 COST_STATUS_PRIORITY（UNDERPOWERED 分块数与 MDE 两段触发，精确判定顺序如下）: "
    "1) INVALID_INPUT（NaN/inf/负 cost/负 n_blocks/负 n_positions 等非法输入） -> "
    "2) UNKNOWN（cost 缺失 COST_INPUT_MISSING / 为 0 COST_DENOMINATOR_ZERO / n_positions<=0 / expectancy 缺失或 NaN） -> "
    "3) UNDERPOWERED（n_blocks<min_blocks, reason=BLOCKS_BELOW_MINIMUM） -> "
    "4) UNKNOWN（块数达标但 CI 缺失, reason=CI_MISSING） -> "
    "5) NEGATIVE_EXPECTANCY（ci_high<=0, reason=NEGATIVE_EXPECTANCY） -> "
    "6) NO_EDGE_OR_COST_BOUND（mean<=0 且 ci_high>0 时 reason=NEGATIVE_EXPECTANCY；"
    "或 mean>0 且 signed_headroom<min_headroom 时 reason=COST_HEADROOM_BELOW_ONE；点估计证伪先于 MDE 判定） -> "
    "7) UNDERPOWERED（mde>target_effect, reason=MDE_ABOVE_TARGET） -> "
    "8) NOT_ESTABLISHED（ci_low<0<ci_high reason=CI_CROSSES_ZERO 或 ci_low==0 reason=CI_LOWER_NOT_POSITIVE；"
    "或 funding_required 且 funding_status 非预注册允许值 reason=FUNDING_RULE_NOT_SATISFIED） -> "
    "9) UNKNOWN（funding_required 且 funding_status 为 UNKNOWN/NOT_RECORDED/None, reason=FUNDING_MISSING） -> PASS。"
    "输出 cost_headroom 与 signed_headroom 均为有符号 mean/cost 全精度浮点；"
    "abs_cost_ratio_diagnostic = abs(mean)/cost 仅作诊断，绝不参与 passes 或 readiness/LIVE 判定；"
    "所有 UNKNOWN / INVALID_INPUT / 非 PASS 状态 passes=False，passes 严格等于 status==PASS。"
)
