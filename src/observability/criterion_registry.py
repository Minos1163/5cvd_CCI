"""确定性判据注册表（criterion registry）的单一真相源。

运行期 `health.json`、离线管线与文档都引用同一份 `CRITERION_VERSION` 与哈希。
判据只有**在必败样本上真实变红过**才算 `VERIFIED`；从未变红的一律 `UNVERIFIED`，
不得以"看起来是绿的"充当有效防线（任务书 §12.3）。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

CRITERION_VERSION = "ai300-criterion-v1-20261220"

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
        "inputs": ["expectancy_point", "ci_low", "ci_high", "cost_per_trade", "n_positions", "n_blocks"],
        "source": "scripts/analysis/cost_headroom.py:classify_cost_headroom",
        "expected": "headroom>=1 且 95% CI 不跨 0 且 n_blocks>=2 才 PASS；分母缺失/为 0 -> UNKNOWN",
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
