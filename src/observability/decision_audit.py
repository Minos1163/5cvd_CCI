from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Mapping


GATE_REJECTION_FIELDS = ["timestamp", "symbol", "action", "score", "primary_reason", "reasons"]

# ---- 拒单标签口径（2026-11-29 评审 F3）------------------------------------------
#
# 问题：`primary_reason` 直接取 `reasons[0]`，而 `reasons[0]` 恒定是评分架构的出处说明
# （`resolve_architecture` 总是先 append 权重来源标记）。实测 11-22~11-28 的 16771 条
# 拒单里 `primary_reason` **100% = FIB_PA_ARCHITECTURE_WEIGHTS**，`reasons` 100% 是多标签。
# 也就是说"为什么被拒"这个信息一直都在 `reasons` 里，只是被 `primary_reason` 掩盖了。
#
# 修法刻意**不改 `primary_reason`**（历史日志必须可比），只**追加**两个字段：
# - `reason_tags`：去掉架构标记后的去重标签（保持 `reasons` 原有顺序）；
# - `primary_reason_v2`：`reason_tags[0]`，空则为 None。
#
# 判为"架构标记"的是**权重来源类别说明**，用穷举的后缀/前缀规则而不是黑名单匹配：
#   1. 后缀 `_ARCHITECTURE_WEIGHTS` → FIB_PA_ARCHITECTURE_WEIGHTS / EMA_ARCHITECTURE_WEIGHTS
#   2. 后缀 `_DYNAMIC_WEIGHTS`      → HIGH_VOL_DYNAMIC_WEIGHTS / LOW_VOL_DYNAMIC_WEIGHTS
#   3. 后缀 `_WEIGHTS_V2`           → FIB_PA_WEIGHTS_V2（`scoring_repair_v2="on"` 时）
#   4. 前缀 `SCORING_ARCHITECTURE_EXPLICIT_` → 显式枚举架构的出处说明
#
# 为什么 1 之外还要有 2 和 3（超出"后缀 `_ARCHITECTURE_WEIGHTS`"的原始规格）：
# 这三类都由 `dynamic_weights` 直接 append 进 `decision.reasons`，语义完全相同——
# 都是在说"这张权重表从哪来"，没有一个字回答"为什么被拒"。只堵 `_ARCHITECTURE_WEIGHTS`
# 会让 **auto 架构的配置**（`configs/entry_chain.dry_run_conservative.json` 等三份
# balance/conservative/aggressive 都不设 `scoring_architecture`，走 atr 分支）继续被
# `HIGH_VOL_DYNAMIC_WEIGHTS` 100% 占满 `primary_reason_v2`——等于把同一个 bug 换个标签
# 留着。这三条后缀在全部历史日志里分别只命中那几个标记本身，不会误伤真实拒单原因。
#
# 刻意**不**把下面三个算作架构标记：
# - `ARCHITECTURE_FLAGS_BOTH_TRUE`：配置冲突告警，可行动（虽然 `_NON_WEIGHT_REASONS`
#   已把它挡在 `decision.reasons` 之外，这里再声明一次"即使出现也要保留"）；
# - `SIDE_THRESHOLD_OFFSET_*`：真实的方向偏移门槛事实（谁被哪个 offset 挡住），
#   抹掉它不是"降噪"，是丢信息。
ARCHITECTURE_MARKER_SUFFIXES: tuple[str, ...] = (
    "_ARCHITECTURE_WEIGHTS",
    "_DYNAMIC_WEIGHTS",
    "_WEIGHTS_V2",
)
ARCHITECTURE_MARKER_PREFIXES: tuple[str, ...] = ("SCORING_ARCHITECTURE_EXPLICIT_",)


def is_architecture_marker(reason: str) -> bool:
    tag = str(reason).strip()
    if any(tag.startswith(prefix) for prefix in ARCHITECTURE_MARKER_PREFIXES):
        return True
    return any(tag.endswith(suffix) for suffix in ARCHITECTURE_MARKER_SUFFIXES)


def split_reasons(reasons: object) -> list[str]:
    """把 `reasons` 归一化成标签列表。

    接受 `decision.reasons` 的原始形态（list/tuple/单字符串/`gate_rejections.jsonl`
    里那种 `A|B|C` 的字符串），使**历史日志无需迁移**就能被新口径重算。
    """
    if reasons is None:
        return []
    if isinstance(reasons, str):
        raw = reasons.split("|")
    elif isinstance(reasons, (list, tuple, set)):
        raw = [str(item) for item in reasons]
    else:
        raw = [str(reasons)]
    return [tag for item in raw if (tag := str(item).strip())]


def reason_tags(reasons: object) -> list[str]:
    """去掉架构标记后的去重标签列表（保持首次出现顺序）。"""
    tags = [tag for tag in split_reasons(reasons) if not is_architecture_marker(tag)]
    return list(dict.fromkeys(tags))


def primary_reason_v2(reasons: object) -> str | None:
    tags = reason_tags(reasons)
    return tags[0] if tags else None

# lean 模式下从 decisions.jsonl 每行移除的字段：
# - `s1_core`：S1 影子核快照（234 B/行），无任何分析脚本读取；
# - `component_points_v2_meta.volatility_regime_gauss_v2`：3 个 sigma 的敏感性中间值
#   （~150 B/行），`volatility_regime_clip_v1` 主值保留；
# - `warmup`：每行完全相同（132 B/行），只保留本 writer 的首行。
#
# 不要动 `component_points_v2` / `score_detail` / `entry_context` / `metadata` /
# `sizing_trace` / `weights` / `kline` / `reasons`——这些有分析脚本依赖。
_LEAN_ALWAYS_DROP = ("s1_core",)
# 2026-11-21 决定**不**剔除 `component_points_v2_meta.volatility_regime_gauss_v2`：
# 它只值 103 B/行（21 天约 3.6 MB），但 `scripts/analysis/stage_c_20261019.py:329`
# 会把它当描述性列 `v2_vol_gauss` 读走（缺失时静默变 None、不报错）。为了 3.6 MB
# 让一个分析列无解释地变空，不值得——瘦身的前提是"不破坏分析能力"。
_LEAN_META_DROP: tuple[str, ...] = ()


class DecisionAuditWriter:
    def __init__(self, output_dir: str | Path, *, lean: bool = False) -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.lean = bool(lean)
        self._warmup_written = False
        self._decisions = (self.output_dir / "decisions.jsonl").open("a", encoding="utf-8")
        self._near_misses = (self.output_dir / "near_misses.jsonl").open("a", encoding="utf-8")
        self._gate_rejections = (self.output_dir / "gate_rejections.jsonl").open("a", encoding="utf-8")
        # lean：以下四个输出没有读取方（CSV 与 jsonl 重复），直接不打开、不写。
        self._drafts = None if self.lean else (self.output_dir / "order_drafts.jsonl").open("a", encoding="utf-8")
        self._attribution = None if self.lean else (self.output_dir / "attribution.jsonl").open("a", encoding="utf-8")
        self._scout_decisions = None if self.lean else (self.output_dir / "scout_decisions.jsonl").open("a", encoding="utf-8")
        self._gate_csv = None
        self._gate_csv_writer = None
        if not self.lean:
            gate_csv_path = self.output_dir / "gate_rejections.csv"
            needs_header = not gate_csv_path.exists() or gate_csv_path.stat().st_size == 0
            self._gate_csv = gate_csv_path.open("a", encoding="utf-8", newline="")
            self._gate_csv_writer = csv.DictWriter(self._gate_csv, fieldnames=GATE_REJECTION_FIELDS)
            if needs_header:
                self._gate_csv_writer.writeheader()
                self._gate_csv.flush()

    def write_decision(self, row: Mapping[str, object]) -> None:
        payload = self._prepare_decision(row)
        self._decisions.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        action = str(payload.get("action", ""))
        if action not in {"PROBE", "DIRECT"}:
            reasons = payload.get("reasons", [])
            reason_list = split_reasons(reasons)
            tags = reason_tags(reasons)
            gate_row = {
                "timestamp": payload.get("timestamp", ""),
                "symbol": payload.get("symbol", ""),
                "action": action,
                "score": payload.get("score", ""),
                "primary_reason": reason_list[0] if reason_list else "",
                "reasons": "|".join(reason_list),
                # 追加字段（F3）：不改 primary_reason，只把被架构标记盖住的信息露出来。
                "reason_tags": tags,
                "primary_reason_v2": tags[0] if tags else None,
            }
            self._gate_rejections.write(json.dumps(gate_row, ensure_ascii=False, sort_keys=True) + "\n")
            self._gate_rejections.flush()
            if self._gate_csv_writer is not None:
                # CSV 保持**原有 6 列**：历史 gate_rejections.csv 的 header 已落盘，
                # 换 fieldnames 会让新行比 header 多出几列、整表错位。新字段只进 jsonl。
                self._gate_csv_writer.writerow({key: gate_row[key] for key in GATE_REJECTION_FIELDS})
                self._gate_csv.flush()
        self._decisions.flush()

    def _prepare_decision(self, row: Mapping[str, object]) -> dict[str, object]:
        payload = dict(row)
        if not self.lean:
            return payload
        for key in _LEAN_ALWAYS_DROP:
            payload.pop(key, None)
        meta = payload.get("component_points_v2_meta")
        if isinstance(meta, Mapping):
            trimmed_meta = {k: v for k, v in meta.items() if k not in _LEAN_META_DROP}
            payload["component_points_v2_meta"] = trimmed_meta
        # 首行保留完整 warmup，其余写 null（值逐行相同，只需一份）。
        if self._warmup_written:
            payload["warmup"] = None
        else:
            self._warmup_written = True
        return payload

    def write_order_draft(self, row: Mapping[str, object]) -> None:
        if self._drafts is None:
            return
        self._drafts.write(json.dumps(dict(row), ensure_ascii=False, sort_keys=True) + "\n")
        self._drafts.flush()

    def write_attribution(self, row: Mapping[str, object]) -> None:
        if self._attribution is None:
            return
        self._attribution.write(json.dumps(dict(row), ensure_ascii=False, sort_keys=True) + "\n")
        self._attribution.flush()

    def write_near_miss(self, row: Mapping[str, object]) -> None:
        self._near_misses.write(json.dumps(dict(row), ensure_ascii=False, sort_keys=True) + "\n")
        self._near_misses.flush()

    def write_scout_decision(self, row: Mapping[str, object]) -> None:
        if self._scout_decisions is None:
            return
        self._scout_decisions.write(json.dumps(dict(row), ensure_ascii=False, sort_keys=True) + "\n")
        self._scout_decisions.flush()

    def close(self) -> None:
        self._decisions.close()
        self._near_misses.close()
        self._gate_rejections.close()
        for handle in (self._drafts, self._attribution, self._scout_decisions, self._gate_csv):
            if handle is not None:
                handle.close()

    def __enter__(self) -> "DecisionAuditWriter":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
