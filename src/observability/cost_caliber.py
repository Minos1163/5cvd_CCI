"""成本口径（cost_caliber）的单一真相源。

为什么单独成模块：运行期 `health.json`、离线 `cost_headroom`、归因报告与负控
必须引用**同一份**口径版本与哈希；三处各写一个字符串迟早漂移。本模块只放
常量与纯函数，不读日志、不做判定。

口径边界（ai300-cost-caliber-v2，2026-12-20 冻结）
--------------------------------------------------
- 账本现有 `entry_cost + fee + slippage` 保留为历史兼容口径（v1）。
- v2 把成本拆成：`fee_open` / `fee_close` / `slippage_open` / `slippage_close`。
  账本只有 `entry_cost`（开仓侧合计）与平仓侧的 `fee`、`slippage` 两个字段；
  在 `fee_bps == slippage_bps` 的常数假设下，开仓侧按 50/50 均分还原
  （`allocation_method="equal_split_open_leg"`），不是新观测。
- 资金费：日志未记录，状态固定为 `UNKNOWN`，**不得补 0**。
- 冲击成本 / 盘口深度 / 参与率：无历史盘口快照，状态 `MODELLED_NOT_OBSERVED`。
- maker/taker 真实档位：账本只有 `cost_source="constant_assumption"`，状态
  `UNKNOWN`；费率来源标 `constant_5bps_assumed_v1`。
- 借贷/融资费用：不适用，显式 `NOT_APPLICABLE`。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

COST_CALIBER_VERSION = "ai300-cost-caliber-v2-20261220"
COST_MODEL_VERSION = "const_5bps_plus_5bps_no_funding_v1"
FEE_SCHEDULE_VERSION = "constant_5bps_assumed_v1"
FUNDING_RATE_VERSION = "NOT_RECORDED_V1"

#: 状态枚举（与任务书 §4.3 / §14.2 一致）。
COST_STATES = frozenset(
    {
        "PASS",
        "NO_EDGE_OR_COST_BOUND",
        "NOT_ESTABLISHED",
        "UNDERPOWERED",
        "UNKNOWN",
        "NOT_RUN",
        "STALE",
        "CONFLICT",
    }
)

#: v2 口径冻结规格：任何字段改动都必须升版本并重算哈希。
COST_CALIBER_SPEC: dict[str, Any] = {
    "caliber_version": COST_CALIBER_VERSION,
    "cost_model_version": COST_MODEL_VERSION,
    "legacy_fields": ["entry_cost", "fee", "slippage"],
    "v2_fields": [
        "fee_open",
        "fee_close",
        "slippage_open",
        "slippage_close",
        "fee_rate_open",
        "fee_rate_close",
        "funding_state",
        "impact_state",
        "maker_taker_state",
        "gross_pnl",
        "total_cost",
        "net_pnl_full",
    ],
    "components": ["entry_cost", "fee", "slippage"],
    "allocation_method": "per_position_two_sided_leg_sum",
    "open_leg_split": "equal_split_open_leg",
    "fee_bps_assumed": 5.0,
    "slippage_bps_assumed": 5.0,
    "fee_schedule_version": FEE_SCHEDULE_VERSION,
    "funding": "UNKNOWN_not_recorded_in_ledger",
    "funding_rate_version": FUNDING_RATE_VERSION,
    "impact": "MODELLED_NOT_OBSERVED",
    "maker_taker": "UNKNOWN_constant_assumption",
    "borrow_financing": "NOT_APPLICABLE",
    "borrow_financing_reason": "USDT 永续合约不涉及借币/融资利息，仅资金费；资金费本身未记录",
}


def canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def cost_caliber_hash() -> str:
    return hashlib.sha256(canonical_json(COST_CALIBER_SPEC).encode("utf-8")).hexdigest()


def cost_caliber_metadata() -> dict[str, Any]:
    """运行期/报告侧可直接塞进 JSON 的口径元数据。"""
    return {
        "cost_caliber": COST_CALIBER_VERSION,
        "cost_caliber_hash": cost_caliber_hash(),
        "cost_model_version": COST_MODEL_VERSION,
        "allocation_method": COST_CALIBER_SPEC["allocation_method"],
    }
