"""F2 同刻同向互斥（`same_bar_same_side_limit`）。

为什么做：12-04 16:15（BJT，08:15 UTC）那根 15m K 线上同时开出 DOGE/SOL/LINK 三笔
SHORT，合计 −63.45，占 2026-11-29 窗口亏损的 34.5%。三笔信号分几乎一样
（86.59 / 86.59 / 84.59）——本质是**同一波行情被重复押注三次**，不是三个独立机会。

本文件锁住七件事：
1. 同一根 K 线、同一方向只放行 `score` 最高的（`limit=1`）；
2. 多空各自独立计数；不同 K 线互不影响；
3. `limit <= 0` = 关闭（no-op）；`limit > 1` 时按分数放行 N 笔；
4. score 打平时保留**输入顺序在前者**（主循环的输入顺序 = 标的池排名）；
5. 只统计"真的会开新仓"的意图（WATCH / 已有持仓不占名额）；
6. 返回字典的键必须是 `(bar_timestamp, symbol)`——同一个标的可以在不同 K 线上各被拒一次；
7. 降级留痕：`CONCURRENT_CLUSTER_REJECTED` + `same_bar_cluster.kept_symbol`；
8. 本窗口 44 笔的实测定档：被拒 6 笔、合计 −71.21（净额 −183.89 → −112.68）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.run_live_dry_run import (
    SameBarEntryCandidate,
    render_same_bar_cluster_log,
    reject_same_bar_cluster_entry,
    same_bar_same_side_rejections,
)
from src.signals.entry_chain import EntryChainDecision
from src.signals.entry_chain_config import EntryChainConfig, load_entry_chain_config

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "entry_chain.dry_run_regime_shadow.json"


def cand(symbol: str, side: str, score: float, bar: int = 100, action: str = "DIRECT", openable: bool = True):
    return SameBarEntryCandidate(
        symbol=symbol,
        side=side,
        action=action,
        score=score,
        bar_timestamp=bar,
        openable=openable,
    )


def rejected_symbols(result) -> set[str]:
    return {key[1] for key in result}


# ---------------------------------------------------------------------------
# 1-3 基本语义
# ---------------------------------------------------------------------------

def test_keeps_highest_score_within_same_bar_and_side() -> None:
    result = same_bar_same_side_rejections(
        [cand("LINKUSDT", "SHORT", 84.59), cand("SOLUSDT", "SHORT", 86.59), cand("DOGEUSDT", "SHORT", 86.59)],
        limit=1,
    )
    # SOL 与 DOGE 打平 86.59，输入顺序 SOL 在前 → 留 SOL，DOGE 与 LINK 都被拒
    assert rejected_symbols(result) == {"DOGEUSDT", "LINKUSDT"}
    rejection = result[(100, "DOGEUSDT")]
    assert rejection.kept_symbols == ("SOLUSDT",)
    assert rejection.kept_score == pytest.approx(86.59)
    assert rejection.cluster_size == 3
    assert rejection.limit == 1


def test_different_bars_do_not_compete() -> None:
    result = same_bar_same_side_rejections(
        [cand("SOLUSDT", "SHORT", 86.59, bar=100), cand("DOGEUSDT", "SHORT", 87.15, bar=200)],
        limit=1,
    )
    assert result == {}


def test_long_and_short_counted_independently() -> None:
    result = same_bar_same_side_rejections(
        [cand("SOLUSDT", "SHORT", 86.59), cand("LINKUSDT", "LONG", 84.19), cand("AVAXUSDT", "LONG", 84.19)],
        limit=1,
    )
    assert rejected_symbols(result) == {"AVAXUSDT"}, "一个 SHORT + 一个 LONG 不冲突；两个 LONG 才冲突"


def test_disabled_when_limit_is_zero_or_negative() -> None:
    candidates = [cand("A", "LONG", 90.0), cand("B", "LONG", 80.0)]
    assert same_bar_same_side_rejections(candidates, limit=0) == {}
    assert same_bar_same_side_rejections(candidates, limit=-1) == {}


def test_limit_above_one_keeps_top_n() -> None:
    result = same_bar_same_side_rejections(
        [cand("A", "LONG", 90.0), cand("B", "LONG", 88.0), cand("C", "LONG", 86.0)],
        limit=2,
    )
    assert rejected_symbols(result) == {"C"}
    assert result[(100, "C")].kept_symbols == ("A", "B")


def test_tie_keeps_first_in_input_order_and_is_deterministic() -> None:
    candidates = [cand("LINKUSDT", "LONG", 84.19), cand("AVAXUSDT", "LONG", 84.19)]
    assert rejected_symbols(same_bar_same_side_rejections(candidates, limit=1)) == {"AVAXUSDT"}
    # 输入顺序反过来，留下的就是反过来那一个（稳定排序，不引入随机）
    assert rejected_symbols(same_bar_same_side_rejections(list(reversed(candidates)), limit=1)) == {"LINKUSDT"}


# ---------------------------------------------------------------------------
# 5 只统计"真的会开新仓"的意图
# ---------------------------------------------------------------------------

def test_watch_and_closed_intents_are_not_counted() -> None:
    result = same_bar_same_side_rejections(
        [
            cand("SOLUSDT", "SHORT", 86.59),
            cand("DOGEUSDT", "SHORT", 60.0, action="WATCH"),            # 压根不开仓
            cand("LINKUSDT", "SHORT", 99.0, openable=False),             # 已有持仓，这次只更新
        ],
        limit=1,
    )
    assert result == {}, "WATCH / 已有持仓的标的不能占名额，否则会把真正的开仓挤掉"


def test_side_none_is_ignored() -> None:
    result = same_bar_same_side_rejections(
        [cand("A", "NONE", 99.0, action="WATCH"), cand("B", "LONG", 80.0)],
        limit=1,
    )
    assert result == {}


# ---------------------------------------------------------------------------
# 6 键必须是 (bar, symbol)：同一标的跨 K 线不能互相误伤
# ---------------------------------------------------------------------------

def test_same_symbol_rejected_per_bar_not_globally() -> None:
    result = same_bar_same_side_rejections(
        [
            cand("LINKUSDT", "LONG", 84.19, bar=100),
            cand("AVAXUSDT", "LONG", 84.19, bar=100),
            cand("LINKUSDT", "SHORT", 84.59, bar=200),
            cand("SOLUSDT", "SHORT", 86.59, bar=200),
        ],
        limit=1,
    )
    assert set(result) == {(100, "AVAXUSDT"), (200, "LINKUSDT")}
    # 用 symbol 做键会让 100 那根被拒的 LINK 误伤 200 那根（曾经踩过的坑）


# ---------------------------------------------------------------------------
# 7 降级留痕
# ---------------------------------------------------------------------------

def _decision(action: str = "DIRECT", side: str = "SHORT", score: float = 84.59) -> tuple:
    decision = EntryChainDecision(
        action=action,
        side=side,
        score=score,
        weights={"trend": 1.0},
        component_points={"trend": 20.0},
        reasons=("Q1_TREND_LAUNCH",),
        risk_allowed=True,
        leverage=3,
        max_symbol_exposure_pct=0.3,
        notional_hint=1200.0,
        liquidity_ratio=30.0,
        metadata={"symbol": "LINKUSDT"},
    )
    payload = {
        "action": action,
        "side": side,
        "score": score,
        "leverage": 3,
        "notional_hint": 1200.0,
        "risk_allowed": True,
        "reasons": ["Q1_TREND_LAUNCH"],
        "symbol": "LINKUSDT",
    }
    return decision, payload


def test_rejection_downgrades_decision_and_payload() -> None:
    decision, payload = _decision()
    rejection = same_bar_same_side_rejections(
        [cand("SOLUSDT", "SHORT", 86.59), cand("LINKUSDT", "SHORT", 84.59)], limit=1
    )[(100, "LINKUSDT")]

    capped, capped_payload = reject_same_bar_cluster_entry(decision, payload, rejection)

    assert capped.action == "WATCH"
    assert capped.side == "NONE"
    assert capped.risk_allowed is False
    assert capped.leverage == 0
    assert capped.notional_hint == 0.0
    assert "CONCURRENT_CLUSTER_REJECTED" in capped.reasons
    assert "Q1_TREND_LAUNCH" in capped.reasons, "原有 reason 不能被吃掉"

    assert capped_payload["action"] == "WATCH"
    assert capped_payload["leverage"] == 0
    assert capped_payload["notional_hint"] == 0.0
    assert capped_payload["gate_adjusted_from"] == "DIRECT"
    assert capped_payload["gate_adjusted_to"] == "WATCH"
    cluster = capped_payload["same_bar_cluster"]
    assert cluster["rejected"] is True
    assert cluster["kept_symbol"] == "SOLUSDT"
    assert cluster["kept_score"] == pytest.approx(86.59)
    assert cluster["cluster_size"] == 2
    assert cluster["limit"] == 1
    assert cluster["bar_timestamp"] == 100
    # 入参不许被就地改写（payload 是 dict(...) 复制的）
    assert payload["action"] == "DIRECT"


def test_rejection_log_names_the_kept_symbol() -> None:
    rejection = same_bar_same_side_rejections(
        [cand("SOLUSDT", "SHORT", 86.59), cand("LINKUSDT", "SHORT", 84.59)], limit=1
    )[(100, "LINKUSDT")]
    line = render_same_bar_cluster_log(rejection)
    assert line.startswith("same_bar_cluster_rejected: ")
    assert "symbol=LINKUSDT" in line
    assert "kept=SOLUSDT" in line
    assert "cluster_size=2" in line


# ---------------------------------------------------------------------------
# 8 本窗口实测定档（44 笔重放）
# ---------------------------------------------------------------------------

#: 2026-11-29 07:26:44 UTC 起窗口里 (bar_ts, symbol, side, score, net) 的同簇记录，
#: 顺序 = 该窗口 run_manifest 的 resolved_symbols（主循环真实迭代顺序）。
#: net = 该笔最后一条 PAPER_CLOSE 的 position_realized_pnl。
WINDOW_CLUSTERS = [
    (1796223600, "QNTUSDT", "SHORT", 87.80, -4.11),
    (1796223600, "BNBUSDT", "SHORT", 87.69, -0.06),
    (1796312700, "LINKUSDT", "LONG", 84.19, -16.27),
    (1796312700, "AVAXUSDT", "LONG", 84.19, -13.69),
    (1796351400, "DOGEUSDT", "SHORT", 87.15, 6.47),
    (1796351400, "BCHUSDT", "SHORT", 81.6049, 5.35),
    (1796363100, "LTCUSDT", "SHORT", 85.09, -0.06),
    (1796363100, "NEARUSDT", "SHORT", 84.75, -20.27),
    (1796372100, "SOLUSDT", "SHORT", 86.59, -20.90),
    (1796372100, "DOGEUSDT", "SHORT", 86.59, -21.12),
    (1796372100, "LINKUSDT", "SHORT", 84.59, -21.42),
]


def test_window_replay_rejects_six_trades_worth_minus_71_21() -> None:
    """44 笔 → 38 笔，被拒 6 笔合计 −71.21（净额 −183.89 → −112.68）。

    **这个数字与被否决的报告里那条 −50.49 不同**，差别的来源是"同簇留谁"：
    −50.49 只有在"留名义最大的那一笔"时才能复现（NEAR 名义 983 > LTC 61、
    LINK 1583 > SOL 1319 > DOGE 1432 里挑 LINK），而"留 score 最高"会留 LTC
    （85.09 > 84.75）和 SOL（86.59 平 DOGE、按迭代顺序在前）。按 score 才是事前的
    排序，按名义是"谁止损更宽"，按净额是事后诸葛。本测试锁 score 口径。
    """
    candidates = [
        SameBarEntryCandidate(
            symbol=symbol, side=side, action="DIRECT", score=score, bar_timestamp=bar, openable=True
        )
        for bar, symbol, side, score, _net in WINDOW_CLUSTERS
    ]
    result = same_bar_same_side_rejections(candidates, limit=1)

    assert set(result) == {
        (1796223600, "BNBUSDT"),
        (1796312700, "AVAXUSDT"),
        (1796351400, "BCHUSDT"),
        (1796363100, "NEARUSDT"),
        (1796372100, "DOGEUSDT"),
        (1796372100, "LINKUSDT"),
    }
    net_by_key = {(bar, symbol): net for bar, symbol, _side, _score, net in WINDOW_CLUSTERS}
    dropped_net = sum(net_by_key[key] for key in result)
    assert dropped_net == pytest.approx(-71.21, abs=0.01)
    assert 44 - len(result) == 38


# ---------------------------------------------------------------------------
# 配置默认值
# ---------------------------------------------------------------------------

def test_default_limit_is_disabled() -> None:
    """dataclass 默认值必须是 0（关闭），理由同流动性门槛：

    研究配置靠默认值复现历史行为，默认开启会让它们悄悄开始互斥。
    生产配置 `regime_shadow.json` 显式写 1。
    """
    assert EntryChainConfig().same_bar_same_side_limit == 0


def test_production_config_enables_same_bar_limit() -> None:
    config = load_entry_chain_config(CONFIG)
    assert config.same_bar_same_side_limit == 1
    payload = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert payload["same_bar_same_side_limit"] == 1


# ---------------------------------------------------------------------------
# 端到端：主循环两阶段改造后，开关关闭 = 什么都不拦；开启 = 拦在写账本之前
# ---------------------------------------------------------------------------

#: 把门槛全放到最低的合成配置：三个标的会同时打出 DIRECT，天然构成一个同簇。
_E2E_BASE_CONFIG = {
    "direct_threshold": 50,
    "probe_threshold": 40,
    "watch_threshold": 30,
    "min_direction_direct_score": 0.0,
    "min_quality_direct_score": 0.0,
    "min_trigger_direct_score": 0.0,
    "min_cvd_direct_score": 0.0,
    "min_direction_probe_score": 0.0,
    "min_quality_probe_score": 0.0,
    "min_trigger_probe_score": 0.0,
    "min_cvd_probe_score": 0.0,
    "max_active_symbols": 8,
    "dry_run_symbols": ["DOGEUSDT", "SOLUSDT", "BNBUSDT"],
    "min_quote_volume_24h": 0,
}


def _run_once(tmp_path: Path, name: str, limit: int) -> list[dict]:
    config_path = tmp_path / f"{name}.json"
    config_path.write_text(json.dumps({**_E2E_BASE_CONFIG, "same_bar_same_side_limit": limit}), encoding="utf-8")
    out_dir = tmp_path / name
    subprocess.run(
        [
            sys.executable,
            "scripts/run_live_dry_run.py",
            "--config",
            str(config_path),
            "--once",
            "--output-dir",
            str(out_dir),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return [json.loads(line) for line in (out_dir / "decisions.jsonl").read_text(encoding="utf-8").splitlines()]


def test_e2e_limit_off_excludes_nothing_and_on_downgrades_before_ledger(tmp_path) -> None:
    rows_off = _run_once(tmp_path, "off", 0)
    rows_on = _run_once(tmp_path, "on", 1)

    assert [row["action"] for row in rows_off] == ["DIRECT"] * 3, "关闭态：同簇三笔全都放行"
    assert all("same_bar_cluster" not in row for row in rows_off)

    kept = [row["symbol"] for row in rows_on if row["action"] in {"DIRECT", "PROBE"}]
    rejected = [row for row in rows_on if row["action"] == "WATCH"]
    assert len(kept) == 1 and len(rejected) == 2
    for row in rejected:
        assert "CONCURRENT_CLUSTER_REJECTED" in row["reasons"]
        assert row["same_bar_cluster"]["kept_symbol"] == kept[0]
        assert row["leverage"] == 0 and row["notional_hint"] == 0.0
        assert row["gate_adjusted_from"] in {"DIRECT", "PROBE"}

    # 放行那笔的 action/score/notional/leverage 与关闭态**逐位相同**：互斥只动被拦的，
    # 不动放行的（这是"改造不能顺手改到别的字段"的守门测试）
    off_by_symbol = {row["symbol"]: row for row in rows_off}
    on_by_symbol = {row["symbol"]: row for row in rows_on}
    winner = kept[0]
    for field in ("action", "score", "notional_hint", "leverage", "side"):
        assert on_by_symbol[winner][field] == off_by_symbol[winner][field], field
