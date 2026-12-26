"""确定性判据注册表（criterion registry）的单一真相源。

运行期 `health.json`、离线管线与文档都引用同一份 `CRITERION_VERSION` 与哈希。
判据只有**在必败样本上真实变红过**才算 `VERIFIED`；从未变红的一律 `UNVERIFIED`，
不得以"看起来是绿的"充当有效防线（任务书 §12.3）。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

try:
    from src.observability.cost_rules import COST_PASS_RULE_TEXT
except ImportError:  # 直接以文件路径加载时
    from cost_rules import COST_PASS_RULE_TEXT  # type: ignore[no-redef]

CRITERION_VERSION = "ai300-criterion-v2-20261226"

#: 判据负控锻炼结果闭集枚举（只有 BUSINESS_ASSERTION_RED 才算真实负控命中）。
EXERCISE_OUTCOME_ENUM = frozenset({
    "BUSINESS_ASSERTION_RED",
    "GREEN",
    "GREEN_NO_TRIGGER_SAMPLE",
    "IMPORT_ERROR",
    "TIMEOUT",
    "DEPENDENCY_ERROR",
    "HOST_ERROR",
})
EXERCISE_ERROR_OUTCOMES = frozenset({"IMPORT_ERROR", "TIMEOUT", "DEPENDENCY_ERROR", "HOST_ERROR"})
NOT_EXERCISED_THRESHOLD = 5

#: 每条判据：风险、输入、预期、必败样本 ID、首次/最近一次真实变红时间（由管线回填）。
CRITERIA: tuple[dict[str, Any], ...] = (
    {
        "id": "C-SAFE-01",
        "risk": "P0 安全边界",
        "inputs": ["exchange_mutation_enabled", "orders_submitted"],
        "source": "scripts/run_live_dry_run.py:write_health / scripts/vps_dry_run_healthcheck.py",
        "expected": "exchange_mutation_enabled == False 且 orders_submitted == 0；否则 fail-closed",
        "must_fail_sample": "NC-SAFE-01",
        "scope": "runtime+healthcheck",
    },
    {
        "id": "C-COST-01",
        "risk": "P1 成本余量与期望",
        "inputs": [
            "expectancy_point", "ci_low", "ci_high", "cost_per_trade", "n_positions", "n_blocks",
            "signed_headroom", "mde", "target_effect", "funding_status",
        ],
        "source": "scripts/analysis/cost_headroom.py:classify_cost_headroom",
        "expected": COST_PASS_RULE_TEXT,
        "must_fail_sample": "NC-COST-01",
        "scope": "cost_gate",
    },
    {
        "id": "C-DATA-01",
        "risk": "P1 数据完整性",
        "inputs": ["file_state", "filepart", "size", "last_line_parse", "upstream_empty_receipt"],
        "source": "scripts/analysis/opt20261220/data_quality.py:inspect_jsonl_file",
        "expected": "0 字节且无空集回执 / 存在 .filepart / 末行截断 -> 非 EMPTY_VALID",
        "must_fail_sample": "NC-DATA-01",
        "scope": "data_quality",
    },
    {
        "id": "C-DEN-01",
        "risk": "P1 分母冻结",
        "inputs": ["frozen_members", "started_n", "reached_m", "exited_k", "undecided_j"],
        "source": "scripts/analysis/opt20261220/criteria.py:reconcile_denominator",
        "expected": "启动 N = 到终点 M + 中途退出 K + 未判 J；冻结分母不可重算",
        "must_fail_sample": "NC-DEN-01",
        "scope": "denominator",
    },
    {
        "id": "C-STAT-01",
        "risk": "P2 统计口径",
        "inputs": ["n_trades", "n_clusters", "n_eff", "mde", "method_version"],
        "source": "scripts/analysis/opt20261220/cluster_stats.py",
        "expected": "区间与置换按 symbol|utc_day 簇级重采样；CI 跨 0 -> NOT_ESTABLISHED；MDE 超目标 -> UNDERPOWERED",
        "must_fail_sample": "NC-STAT-05",
        "scope": "cluster_stats",
    },
    {
        "id": "C-RISK-01",
        "risk": "P1 止损口径",
        "inputs": ["exit_price", "stop_price", "gross_pnl", "fees", "risk_usdt"],
        "source": "scripts/analysis/opt20261220/risk_stop_audit.py",
        "expected": "fill_vs_stop 单列；禁止把 cost_over_risk 或 1x 小分母混称 0.43R 滑点",
        "must_fail_sample": "NC-RISK-01",
        "scope": "risk_stop",
    },
    {
        "id": "C-POOL-01",
        "risk": "P1 交易池版本",
        "inputs": ["universe_members_hash", "universe_version", "per_trade_symbol", "entry_time"],
        "source": "scripts/analysis/opt20261220/universe_audit.py",
        "expected": "43/43 笔标的属于当时生效池且入场不早于窗口起点；池外 -> UNIVERSE_MISMATCH",
        "must_fail_sample": "NC-POOL-01",
        "scope": "universe",
    },
    {
        "id": "C-COOL-01",
        "risk": "P2 冷却规则",
        "inputs": ["same_symbol_initial_stops_48h", "latest_stop_ts", "entry_ts"],
        "source": "scripts/analysis/opt20261220/cooldown_audit.py",
        "expected": "48h 内同标的 INITIAL_STOP_HIT >=2 且入场 < 最新止损+24h 才拒绝，原因码 SYMBOL_ROLLING_INITIAL_STOP_COOLDOWN",
        "must_fail_sample": "NC-COOL-03",
        "scope": "cooldown",
    },
    {
        "id": "C-READBACK-01",
        "risk": "P1 产物完整性",
        "inputs": ["write_receipt", "read_receipt", "sha256", "run_id"],
        "source": "scripts/analysis/opt20261220/data_quality.py:write_artifact_with_readback",
        "expected": "写端与读端 sha256 一致且 run_id 匹配；否则 CONFLICT",
        "must_fail_sample": "NC-DATA-05",
        "scope": "artifact_readback",
    },
    {
        "id": "C-HOTSWITCH-01",
        "risk": "P0 主账本 exit_mode 热切暗门",
        "inputs": ["config_exit_mode", "paper_exit_mode_override", "exit_mode", "effective_paper_exit_mode"],
        "source": "scripts/run_live_dry_run.py:effective_paper_exit_mode / src/execution/paper_trading.py",
        "expected": "主账本 exit_mode 锁定配置值；状态文件 override 不生效（主账本保持 legacy），伪造 override 必被拒",
        "must_fail_sample": "NC-HOTSWITCH-01",
        "scope": "runtime_main_ledger",
    },
    {
        "id": "C-READY-01",
        "risk": "P0 liveness 与 readiness 混淆 / 非白名单放行",
        "inputs": ["liveness_status", "readiness_status", "cost_state", "signed_headroom", "ci_lower", "n_clusters"],
        "source": "scripts/vps_dry_run_healthcheck.py:check_liveness / check_readiness",
        "expected": "liveness 只查存活/数据推进/写后读回/安全开关；readiness 只放行白名单 PASS 且 ci_lower>0、signed_headroom>=1、n_clusters>=10，无 allow_not_run_cost 旁路",
        "must_fail_sample": "NC-READY-01",
        "scope": "healthcheck",
    },
    {
        "id": "C-STOPPROV-01",
        "risk": "P1 止损来源混淆导致冷却/熔断误计",
        "inputs": ["stop_provenance", "exit_reason", "breakeven_tightened", "initial_stop_flag"],
        "source": "src/execution/paper_trading.py / scripts/analysis/opt20261220/cooldown_audit.py",
        "expected": "冷却与熔断只计真初始止损 INITIAL_STOP_HIT；保本收紧/保本止损不计入初始止损计数",
        "must_fail_sample": "NC-STOPPROV-01",
        "scope": "stop_provenance",
    },
    {
        "id": "C-ABPAIR-01",
        "risk": "P1 AB 对照部分腿汇总或静默丢未配对样本",
        "inputs": ["position_id", "leg_key", "arm", "paired_key", "unpaired_n"],
        "source": "scripts/run_live_dry_run.py / scripts/analysis/opt20261220/exit_ab_replay.py",
        "expected": "AB 对比按整仓全腿聚合闭合，使用稳定键配对；unpaired 样本单列报告、绝不静默丢弃",
        "must_fail_sample": "NC-ABPAIR-01",
        "scope": "ab_pairing",
    },
)


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def criterion_hash() -> str:
    payload = {"version": CRITERION_VERSION, "criteria": [dict(c) for c in CRITERIA]}
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def criterion_metadata() -> dict[str, Any]:
    return {
        "criterion_version": CRITERION_VERSION,
        "criterion_hash": criterion_hash(),
        "last_true_red_at": None,
        "consecutive_green_count": 0,
    }


def update_exercise_record(
    record: dict,
    outcome_kind: str,
    *,
    now_ts: int,
    has_trigger_sample: bool = True,
) -> dict:
    """回填判据负控锻炼记录（纯函数，返回新 dict，不修改入参）。

    - ``BUSINESS_ASSERTION_RED``：业务断言层真实命中负控，刷新 ``last_true_red_at``、
      清零 ``consecutive_green_count`` / ``consecutive_not_exercised``，状态 ``VERIFIED``；
    - ``GREEN``：正向通过（累加 ``consecutive_green_count``，不刷新 ``last_true_red_at``）；
    - ``GREEN_NO_TRIGGER_SAMPLE`` 或 ``has_trigger_sample=False``：长期未出现可触发样本，
      累加 ``consecutive_not_exercised``，达到阈值 5 时 ``status="NOT_EXERCISED"``（不得冒充 VERIFIED）；
    - ``IMPORT_ERROR`` / ``TIMEOUT`` / ``DEPENDENCY_ERROR`` / ``HOST_ERROR``：环境/宿主错误不是负控证据，
      绝不刷新 ``last_true_red_at``，状态标 ``ERROR_NOT_EVIDENCE``。
    """
    if outcome_kind not in EXERCISE_OUTCOME_ENUM:
        raise ValueError(f"outcome_kind 不在闭集枚举 {sorted(EXERCISE_OUTCOME_ENUM)} 内: {outcome_kind!r}")
    out = dict(record or {})
    out["consecutive_green_count"] = int(out.get("consecutive_green_count") or 0)
    out["consecutive_not_exercised"] = int(out.get("consecutive_not_exercised") or 0)
    out["last_exercise_outcome"] = outcome_kind
    out["last_exercise_at"] = int(now_ts)

    if outcome_kind in EXERCISE_ERROR_OUTCOMES:
        out["status"] = "ERROR_NOT_EVIDENCE"
        out["last_exercise_error"] = outcome_kind
        return out

    if outcome_kind == "BUSINESS_ASSERTION_RED":
        out["last_true_red_at"] = int(now_ts)
        out["last_true_red_reason"] = outcome_kind
        out["consecutive_green_count"] = 0
        out["consecutive_not_exercised"] = 0
        out["status"] = "VERIFIED"
        return out

    if outcome_kind == "GREEN_NO_TRIGGER_SAMPLE" or not has_trigger_sample:
        out["consecutive_not_exercised"] += 1
        if out["consecutive_not_exercised"] >= NOT_EXERCISED_THRESHOLD:
            out["status"] = "NOT_EXERCISED"
        return out

    # outcome_kind == "GREEN" 且 has_trigger_sample=True
    out["consecutive_green_count"] += 1
    out["consecutive_not_exercised"] = 0
    return out
