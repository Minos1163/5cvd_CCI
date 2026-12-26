"""R-22 stable reason tokens with structured parameters and legacy alias window."""

from __future__ import annotations

import re
from typing import Mapping

REASON_SCHEMA_VERSION = "reason-schema-v2"
SIDE_THRESHOLD_OFFSET_LONG = "SIDE_THRESHOLD_OFFSET_LONG"
REASON_ALIAS_COMPAT = {
    "legacy_pattern": "SIDE_THRESHOLD_OFFSET_<SIDE>_<value:.2f>",
    "compatible_since": "2026-12-26",
    "expires_at": "2027-03-26",
    "policy": (
        "双发窗口：稳定 token 与旧数值后缀 token 并存以兼容历史消费方；"
        "消费者一律用 has_side_threshold_offset_long() 匹配，不得硬编码 _10.00；"
        "阈值数值同时写结构化字段 side_threshold_offset"
    ),
}

_NUM_SUFFIX = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)"
_LEGACY_OFFSET_RE = re.compile(rf"^SIDE_THRESHOLD_OFFSET_[A-Z0-9]+_({_NUM_SUFFIX})$")


def _iter_reasons(reasons) -> list[str]:
    if reasons is None:
        return []
    if isinstance(reasons, str):
        parts = reasons.split("|") if "|" in reasons else [reasons]
        return [p.strip() for p in parts if p and p.strip()]
    if isinstance(reasons, Mapping):
        reasons = reasons.get("reasons", [])
        return _iter_reasons(reasons)
    return [str(r).strip() for r in reasons if r is not None and str(r).strip()]


def side_threshold_offset_reasons(
    side: str, offset: float, *, include_legacy_alias: bool = True
) -> list[str]:
    side_upper = side.strip().upper()
    stable = f"SIDE_THRESHOLD_OFFSET_{side_upper}"
    out = [stable]
    if include_legacy_alias:
        legacy = f"SIDE_THRESHOLD_OFFSET_{side_upper}_{float(offset):.2f}"
        if legacy not in out:
            out.append(legacy)
    return out


def has_side_threshold_offset(reasons, side: str = "LONG") -> bool:
    side_upper = side.strip().upper()
    stable = f"SIDE_THRESHOLD_OFFSET_{side_upper}"
    pattern = re.compile(rf"^SIDE_THRESHOLD_OFFSET_{re.escape(side_upper)}_{_NUM_SUFFIX}$")
    for token in _iter_reasons(reasons):
        if token == stable or pattern.match(token):
            return True
    return False


def has_side_threshold_offset_long(reasons) -> bool:
    return has_side_threshold_offset(reasons, side="LONG")


def parse_side_threshold_offset_value(reasons, default: float | None = None) -> float | None:
    """Extract numeric suffix from the first legacy token; stable token has no value."""
    for token in _iter_reasons(reasons):
        match = _LEGACY_OFFSET_RE.match(token)
        if match:
            return float(match.group(1))
    return default


def attach_offset_metadata(metadata: Mapping | None, offset: float) -> dict:
    out = dict(metadata or {})
    out["side_threshold_offset"] = float(offset)
    out["reason_schema_version"] = REASON_SCHEMA_VERSION
    return out
