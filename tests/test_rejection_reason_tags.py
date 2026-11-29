"""F3：拒单标签口径（2026-11-29 评审）。

## 这条测试锁的是什么

`gate_rejections.jsonl` 的 `primary_reason` 取 `reasons[0]`，而 `reasons[0]` 恒定是评分
架构的出处说明。实测 11-22~11-28 的 16771 条拒单里 `primary_reason` **100%** 是
`FIB_PA_ARCHITECTURE_WEIGHTS`——字段在写，信息量是 0。

修法是**只加字段、不改老字段**（历史可比性优先）：

- `reason_tags`：去掉架构标记后的去重标签
- `primary_reason_v2`：`reason_tags[0]`，空则 `None`

本文件锁四件事：

1. 架构标记的判定是**穷举**的（后缀 `_ARCHITECTURE_WEIGHTS` / 前缀
   `SCORING_ARCHITECTURE_EXPLICIT_`），非架构标记（含 `SIDE_THRESHOLD_OFFSET_*`）
   必须保留——抹掉它们不是"降噪"，是丢事实；
2. `primary_reason` 与 `reasons` 的落盘值与改动前**逐字相同**（`test_..._legacy_unchanged`）；
3. `gate_rejections.csv` 仍是**原 6 列**：历史文件的 header 已落盘，列数一改整表错位；
4. 分析脚本能直接吃**旧日志**：行里没有新字段时从 `reasons` 现算，结果与新行一致。
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from src.observability.decision_audit import (
    GATE_REJECTION_FIELDS,
    DecisionAuditWriter,
    is_architecture_marker,
    primary_reason_v2,
    reason_tags,
    split_reasons,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "analysis"))

import rejection_breakdown  # noqa: E402


# ---------------------------------------------------------------- 1. 标记判定


def test_architecture_markers_are_weight_source_suffixes_and_explicit_prefixes():
    markers = [
        "FIB_PA_ARCHITECTURE_WEIGHTS",
        "EMA_ARCHITECTURE_WEIGHTS",
        # 超出原始规格的三条后缀：auto 架构配置下这三者会顶到 reasons[0]，
        # 语义与 ARCHITECTURE_WEIGHTS 完全相同（"权重从哪来"），见模块 docstring。
        "HIGH_VOL_DYNAMIC_WEIGHTS",
        "LOW_VOL_DYNAMIC_WEIGHTS",
        "FIB_PA_WEIGHTS_V2",
        "SCORING_ARCHITECTURE_EXPLICIT_FIB_PA",
        "SCORING_ARCHITECTURE_EXPLICIT_EMA",
        "SCORING_ARCHITECTURE_EXPLICIT_BASE",
    ]
    for marker in markers:
        assert is_architecture_marker(marker) is True, marker

    # 刻意**不**算架构标记：抹掉它们会丢事实
    kept = [
        "SIDE_THRESHOLD_OFFSET_LONG_10.00",
        "SYMBOL_BLACKLISTED",
        "PROBE_BELOW_SCORE_MINIMUM_GAP_1.9",
        "MAIN_CHANNEL_WAR_FUND_CIRCUIT",
        "NET_BETA_EXCEEDED",
        "EMA200_HARD_GATE_FAILED",
    ]
    for tag in kept:
        assert is_architecture_marker(tag) is False, tag


def test_auto_architecture_config_does_not_drown_primary_reason_v2():
    """auto 架构（三份 balance/conservative/aggressive 配置）下，权重来源标记也必须被滤掉。

    这是"只按 `_ARCHITECTURE_WEIGHTS` 过滤"会留下的漏洞的可执行证据：
    同一行 `reasons` 只要首标签是 `HIGH_VOL_DYNAMIC_WEIGHTS`，旧规格下
    `primary_reason_v2` 就会退化成它，F3 在默认配置上等于没做。
    """
    reasons = ["HIGH_VOL_DYNAMIC_WEIGHTS", "SYMBOL_POSITION_ALREADY_OPEN"]

    assert is_architecture_marker(reasons[0]) is True
    assert reason_tags(reasons) == ["SYMBOL_POSITION_ALREADY_OPEN"]
    assert primary_reason_v2(reasons) == "SYMBOL_POSITION_ALREADY_OPEN"


def test_reason_tags_dedupes_and_preserves_order():
    reasons = [
        "FIB_PA_ARCHITECTURE_WEIGHTS",
        "SYMBOL_BLACKLISTED",
        "SIDE_THRESHOLD_OFFSET_LONG_10.00",
        "SYMBOL_BLACKLISTED",
        "SCORING_ARCHITECTURE_EXPLICIT_FIB_PA",
    ]

    assert reason_tags(reasons) == ["SYMBOL_BLACKLISTED", "SIDE_THRESHOLD_OFFSET_LONG_10.00"]
    assert primary_reason_v2(reasons) == "SYMBOL_BLACKLISTED"


def test_split_reasons_accepts_the_pipe_joined_form_from_historical_logs():
    assert split_reasons("FIB_PA_ARCHITECTURE_WEIGHTS|SYMBOL_BLACKLISTED") == [
        "FIB_PA_ARCHITECTURE_WEIGHTS",
        "SYMBOL_BLACKLISTED",
    ]
    assert split_reasons("") == []
    assert split_reasons(None) == []
    assert reason_tags("FIB_PA_ARCHITECTURE_WEIGHTS") == []
    assert primary_reason_v2("FIB_PA_ARCHITECTURE_WEIGHTS") is None


# ---------------------------------------------------------------- 2. 落盘行为


def test_gate_row_gains_two_fields_and_keeps_legacy_fields(tmp_path):
    writer = DecisionAuditWriter(tmp_path)
    writer.write_decision(
        {
            "timestamp": 1795564810,
            "symbol": "XRPUSDT",
            "action": "NO_TRADE",
            "score": 61.8,
            "reasons": ["FIB_PA_ARCHITECTURE_WEIGHTS", "SYMBOL_BLACKLISTED"],
        }
    )
    writer.close()

    row = json.loads((tmp_path / "gate_rejections.jsonl").read_text(encoding="utf-8").splitlines()[0])

    # 老字段逐字不变（历史可比性）
    assert row["primary_reason"] == "FIB_PA_ARCHITECTURE_WEIGHTS"
    assert row["reasons"] == "FIB_PA_ARCHITECTURE_WEIGHTS|SYMBOL_BLACKLISTED"
    # 新字段
    assert row["reason_tags"] == ["SYMBOL_BLACKLISTED"]
    assert row["primary_reason_v2"] == "SYMBOL_BLACKLISTED"


def test_legacy_fields_unchanged_against_pre_change_expectation(tmp_path):
    """改动前这张表长什么样，现在就是什么样——只多了两个键。"""
    writer = DecisionAuditWriter(tmp_path)
    writer.write_decision(
        {
            "timestamp": 2,
            "symbol": "BNBUSDT",
            "action": "WATCH",
            "score": 61,
            "reasons": ["WAITING_DIRECT_THRESHOLD"],
        }
    )
    writer.close()

    row = json.loads((tmp_path / "gate_rejections.jsonl").read_text(encoding="utf-8").splitlines()[0])

    assert {
        "timestamp": 2,
        "symbol": "BNBUSDT",
        "action": "WATCH",
        "score": 61,
        "primary_reason": "WAITING_DIRECT_THRESHOLD",
        "reasons": "WAITING_DIRECT_THRESHOLD",
    } == {key: row[key] for key in GATE_REJECTION_FIELDS}
    assert row["primary_reason_v2"] == "WAITING_DIRECT_THRESHOLD"


def test_all_architecture_reasons_gives_none_v2(tmp_path):
    """只有架构标记时 `primary_reason_v2` 必须是 None，不能退化成拿架构标记充数。"""
    writer = DecisionAuditWriter(tmp_path)
    writer.write_decision(
        {
            "timestamp": 3,
            "symbol": "SOLUSDT",
            "action": "NO_TRADE",
            "score": 35.3,
            "reasons": ["FIB_PA_ARCHITECTURE_WEIGHTS"],
        }
    )
    writer.close()

    row = json.loads((tmp_path / "gate_rejections.jsonl").read_text(encoding="utf-8").splitlines()[0])

    assert row["primary_reason"] == "FIB_PA_ARCHITECTURE_WEIGHTS"
    assert row["reason_tags"] == []
    assert row["primary_reason_v2"] is None


def test_gate_csv_keeps_the_original_six_columns(tmp_path):
    """历史 CSV header 已落盘；列数一改，append 模式下整表错位。"""
    writer = DecisionAuditWriter(tmp_path)
    writer.write_decision(
        {
            "timestamp": 4,
            "symbol": "SOLUSDT",
            "action": "NO_TRADE",
            "score": 40.0,
            "reasons": ["FIB_PA_ARCHITECTURE_WEIGHTS", "SYMBOL_WATCH_ONLY"],
        }
    )
    writer.close()

    with (tmp_path / "gate_rejections.csv").open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == GATE_REJECTION_FIELDS
        rows = list(reader)

    assert len(rows) == 1
    assert rows[0]["primary_reason"] == "FIB_PA_ARCHITECTURE_WEIGHTS"
    assert None not in rows[0]  # 没有多出来的列


def test_probe_and_direct_decisions_are_not_written_to_gate_rejections(tmp_path):
    writer = DecisionAuditWriter(tmp_path)
    for action in ("PROBE", "DIRECT"):
        writer.write_decision(
            {
                "timestamp": 5,
                "symbol": "SOLUSDT",
                "action": action,
                "score": 88.0,
                "reasons": ["FIB_PA_ARCHITECTURE_WEIGHTS"],
            }
        )
    writer.close()

    assert (tmp_path / "gate_rejections.jsonl").read_text(encoding="utf-8") == ""


# ---------------------------------------------------------------- 3. 分析脚本能吃旧日志


def write_day(root: Path, day: str, rows: list[dict]) -> Path:
    target = root / day[:7] / day
    target.mkdir(parents=True, exist_ok=True)
    path = target / "gate_rejections.jsonl"
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    return path


def test_breakdown_recomputes_tags_for_legacy_rows_without_new_fields(tmp_path, monkeypatch, capsys):
    """旧行（只有 primary_reason/reasons）与新行（带 reason_tags）必须得到同一份统计。"""
    legacy_rows = [
        {
            "timestamp": 100,
            "symbol": "SOLUSDT",
            "action": "NO_TRADE",
            "score": 40.0,
            "primary_reason": "FIB_PA_ARCHITECTURE_WEIGHTS",
            "reasons": "FIB_PA_ARCHITECTURE_WEIGHTS|SYMBOL_BLACKLISTED",
        },
        {
            "timestamp": 200,
            "symbol": "BNBUSDT",
            "action": "WATCH",
            "score": 60.0,
            "primary_reason": "FIB_PA_ARCHITECTURE_WEIGHTS",
            "reasons": "FIB_PA_ARCHITECTURE_WEIGHTS|SYMBOL_WATCH_ONLY",
        },
    ]
    new_rows = [
        {
            **legacy_rows[0],
            "reason_tags": ["SYMBOL_BLACKLISTED"],
            "primary_reason_v2": "SYMBOL_BLACKLISTED",
        },
        {
            **legacy_rows[1],
            "reason_tags": ["SYMBOL_WATCH_ONLY"],
            "primary_reason_v2": "SYMBOL_WATCH_ONLY",
        },
    ]
    write_day(tmp_path, "2026-11-25", legacy_rows + new_rows)

    assert rejection_breakdown.main(["--log-root", str(tmp_path), "--months", "2026-11"]) == 0
    out = capsys.readouterr().out

    assert "拒单条数      : 4" in out
    # 旧口径 100% 是架构标记
    assert "FIB_PA_ARCHITECTURE_WEIGHTS" in out
    # 新口径把两笔真实原因各抓到 2 条（旧行 1 + 新行 1）
    assert "SYMBOL_BLACKLISTED" in out
    assert "SYMBOL_WATCH_ONLY" in out
    assert "旧 primary_reason 与 v2 不一致的行: 4" in out


def test_breakdown_filters_by_symbol_and_date_window(tmp_path, capsys):
    rows = [
        {
            "timestamp": 1795564810,  # 2026-11-25
            "symbol": "SOLUSDT",
            "action": "NO_TRADE",
            "primary_reason": "FIB_PA_ARCHITECTURE_WEIGHTS",
            "reasons": "FIB_PA_ARCHITECTURE_WEIGHTS|SYMBOL_BLACKLISTED",
        },
        {
            "timestamp": 1795651210,  # 2026-11-26
            "symbol": "BNBUSDT",
            "action": "NO_TRADE",
            "primary_reason": "FIB_PA_ARCHITECTURE_WEIGHTS",
            "reasons": "FIB_PA_ARCHITECTURE_WEIGHTS|DAILY_TRADE_BUDGET_USED",
        },
    ]
    write_day(tmp_path, "2026-11-25", rows)

    assert (
        rejection_breakdown.main(
            ["--log-root", str(tmp_path), "--months", "2026-11", "--symbol", "bnbusdt"]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "拒单条数      : 1" in out
    assert "DAILY_TRADE_BUDGET_USED" in out
    assert "SYMBOL_BLACKLISTED" not in out

    assert (
        rejection_breakdown.main(
            [
                "--log-root",
                str(tmp_path),
                "--months",
                "2026-11",
                "--start",
                "2026-11-26",
                "--end",
                "2026-11-26",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "拒单条数      : 1" in out
    assert "DAILY_TRADE_BUDGET_USED" in out


def test_breakdown_emits_json_when_asked(tmp_path, capsys):
    write_day(
        tmp_path,
        "2026-11-25",
        [
            {
                "timestamp": 1795564810,
                "symbol": "SOLUSDT",
                "action": "NO_TRADE",
                "primary_reason": "FIB_PA_ARCHITECTURE_WEIGHTS",
                "reasons": "FIB_PA_ARCHITECTURE_WEIGHTS|SYMBOL_BLACKLISTED",
            }
        ],
    )
    target = tmp_path / "out" / "breakdown.json"

    assert (
        rejection_breakdown.main(
            ["--log-root", str(tmp_path), "--months", "2026-11", "--json", str(target)]
        )
        == 0
    )
    payload = json.loads(target.read_text(encoding="utf-8"))

    assert payload["rows"] == 1
    assert payload["primary_reason_legacy"][0]["key"] == "FIB_PA_ARCHITECTURE_WEIGHTS"
    assert payload["primary_reason_v2"][0]["key"] == "SYMBOL_BLACKLISTED"
    assert payload["reason_tags"][0]["key"] == "SYMBOL_BLACKLISTED"
