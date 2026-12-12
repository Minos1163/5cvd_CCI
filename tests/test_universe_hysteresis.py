"""F3 标的池滞回缓冲（``min_quote_volume_retain_24h``）：双阈值 + 池内优先。

背景（2026-12-12 评审，证据来自本仓库自己的日志）：
12-05 采样时池子 24 个（含 BCHUSDT），BCH 窗口内 4 笔 +27.19、净额全窗口第一；
12-10 22:00:27 那**一次**采样里 BCH 的 24h 成交额掉到 **44.7M**（12-05 是 127M），
于是被 `min_quote_volume_24h=50M` 一刀切掉，池子 24 → 17，最强标的永久出局。
"一次采样跌破门槛就出局"是抽样时点的运气，不是流动性判断——所以给池内成员一条
35M 的宽限带。

本文件锁住六件事：

1. **首次部署/门槛关闭 = 逐位不变**（读不到上一份 manifest 时全部按 50M）；
2. 12-10 真实采样值重放：BCH **保留**；池子 **20**（17 + XMR/BCH/LTC 三只宽限带成员）；
3. 12-05 真实采样值重放：池子仍是 **24**（没有成员落进宽限带）；
4. 边界：池内成员 35.0M 保留、34.99M 剔除；新候选 49.99M 不进、50.0M 进；
5. 上一轮池的读取来源是 `run_manifest.json` 的 `resolved_symbols`（取启动时刻之前最新一份）；
6. 保留与剔除都写进启动日志（``universe_hysteresis: {...}``）与 manifest。

关于"池子 18 vs 20"：评审计划里写的是 18。用 12-10 日志里那 8 个被剔标的的**真实**
成交额复算，落进 [35M, 50M) 的不止 BCH——XMR 43.76M、LTC 46.40M 也在带宽内，
所以正确的池子是 **20**，`retained_by_band = [XMRUSDT, BCHUSDT, LTCUSDT]`。
18 只会在"带宽内只有 BCH 一只"的假设下成立，而那份假设与日志不符（见用例断言）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.run_live_dry_run import (
    attach_universe_hysteresis,
    load_previous_universe,
    render_liquidity_filter_log,
    resolve_runtime_symbols,
    select_universe_assets,
)
from src.signals.entry_chain_config import EntryChainConfig, load_entry_chain_config

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs" / "entry_chain.dry_run_regime_shadow.json"
MIN = 50_000_000.0
RETAIN = 35_000_000.0

MARKETS = [
    {"market_cap_rank": 4, "id": "binancecoin", "symbol": "bnb"},
    {"market_cap_rank": 9, "id": "tron", "symbol": "trx"},
    {"market_cap_rank": 18, "id": "monero", "symbol": "xmr"},
    {"market_cap_rank": 24, "id": "bitcoin-cash", "symbol": "bch"},
    {"market_cap_rank": 28, "id": "litecoin", "symbol": "ltc"},
    {"market_cap_rank": 31, "id": "avalanche-2", "symbol": "avax"},
]
TRADABLE = {
    "BNB": "BNBUSDT",
    "TRX": "TRXUSDT",
    "XMR": "XMRUSDT",
    "BCH": "BCHUSDT",
    "LTC": "LTCUSDT",
    "AVAX": "AVAXUSDT",
}
VOLUMES = {
    "BNBUSDT": 1_123_695_710.0,
    "TRXUSDT": 105_983_024.0,
    "XMRUSDT": 111_421_203.0,
    "BCHUSDT": 127_081_701.0,
    "LTCUSDT": 176_422_154.0,
    "AVAXUSDT": 176_173_466.0,
}


def _pick(**kwargs):
    params = dict(
        markets=MARKETS,
        tradable=TRADABLE,
        rank_start=3,
        rank_end=60,
        target_size=25,
        min_quote_volume_24h=MIN,
        quote_volumes_24h=VOLUMES,
    )
    params.update(kwargs)
    return select_universe_assets(**params)


# ---------------------------------------------------------------------------
# 1. 关闭态 / 首次部署必须逐位不变
# ---------------------------------------------------------------------------

def test_first_deployment_without_previous_pool_is_bit_identical() -> None:
    """读不到上一份 manifest → 全部按 50M，结果（含 assets 结构）与改造前完全一致。"""
    baseline = _pick()
    with_band = _pick(min_quote_volume_retain_24h=RETAIN, previous_symbols=None)
    assert with_band == baseline
    assert len(baseline[0]) == 6


def test_retain_not_below_threshold_is_noop() -> None:
    """`retain >= min` 或 `retain <= 0` 时宽限带不存在（等价于关闭）。"""
    baseline = _pick()
    previous = ["BCHUSDT", "XMRUSDT"]
    assert _pick(min_quote_volume_retain_24h=MIN, previous_symbols=previous) == baseline
    assert _pick(min_quote_volume_retain_24h=0.0, previous_symbols=previous) == baseline
    assert _pick(min_quote_volume_retain_24h=60_000_000.0, previous_symbols=previous) == baseline


def test_threshold_off_ignores_previous_pool() -> None:
    """门槛关闭（min=0）时滞回带无从谈起：即使给了上一轮池也必须逐位不变。"""
    baseline = select_universe_assets(MARKETS, TRADABLE, 3, 60, 25, min_quote_volume_24h=0.0)
    with_band = select_universe_assets(
        MARKETS, TRADABLE, 3, 60, 25,
        min_quote_volume_24h=0.0, quote_volumes_24h=VOLUMES,
        min_quote_volume_retain_24h=RETAIN, previous_symbols=["BCHUSDT"],
    )
    assert with_band == baseline


# ---------------------------------------------------------------------------
# 2. 边界：池内 35M / 新候选 50M
# ---------------------------------------------------------------------------

def test_member_is_retained_at_exactly_retain_threshold() -> None:
    volumes = {**VOLUMES, "BCHUSDT": RETAIN}  # 恰好 35.0M
    hysteresis: dict = {}
    symbols, _ = _pick(
        quote_volumes_24h=volumes,
        min_quote_volume_retain_24h=RETAIN,
        previous_symbols=["BCHUSDT"],
        hysteresis=hysteresis,
    )
    assert "BCHUSDT" in symbols
    assert hysteresis["retained_by_band"] == ["BCHUSDT"]
    assert hysteresis["dropped"] == []


def test_member_is_dropped_below_retain_threshold() -> None:
    volumes = {**VOLUMES, "BCHUSDT": RETAIN - 1.0}  # 34.999999M
    hysteresis: dict = {}
    symbols, _ = _pick(
        quote_volumes_24h=volumes,
        min_quote_volume_retain_24h=RETAIN,
        previous_symbols=["BCHUSDT"],
        hysteresis=hysteresis,
    )
    assert "BCHUSDT" not in symbols
    assert hysteresis["retained_by_band"] == []
    assert hysteresis["dropped"] == ["BCHUSDT"]


def test_new_candidate_still_needs_full_threshold() -> None:
    """不在上一轮池内的候选：49.99M 不进、50.0M 进——宽限带不适用于新候选。"""
    hysteresis: dict = {}
    symbols, _ = _pick(
        quote_volumes_24h={**VOLUMES, "BCHUSDT": MIN - 1.0},
        min_quote_volume_retain_24h=RETAIN,
        previous_symbols=["XMRUSDT"],  # BCH 不是池内成员
        hysteresis=hysteresis,
    )
    assert "BCHUSDT" not in symbols
    assert hysteresis["retained_by_band"] == []

    symbols_at, _ = _pick(
        quote_volumes_24h={**VOLUMES, "BCHUSDT": MIN},
        min_quote_volume_retain_24h=RETAIN,
        previous_symbols=["XMRUSDT"],
    )
    assert "BCHUSDT" in symbols_at


def test_member_missing_from_volume_table_is_fail_open_and_not_marked_retained() -> None:
    """成交额表里没有这个池内成员 → 放行（fail-open），但不许记成"被宽限带救下"。"""
    volumes = {key: value for key, value in VOLUMES.items() if key != "BCHUSDT"}
    hysteresis: dict = {}
    symbols, _ = _pick(
        quote_volumes_24h=volumes,
        min_quote_volume_retain_24h=RETAIN,
        previous_symbols=["BCHUSDT"],
        hysteresis=hysteresis,
    )
    assert "BCHUSDT" in symbols
    assert hysteresis["retained_by_band"] == []
    assert hysteresis["dropped"] == []


def test_rejection_records_mark_previous_member() -> None:
    """被剔的明细要能区分"池内成员掉出宽限带"和"新候选不够门槛"。"""
    rejections: list[dict] = []
    _pick(
        quote_volumes_24h={**VOLUMES, "BCHUSDT": RETAIN - 1.0, "TRXUSDT": 28_842_113.0},
        min_quote_volume_retain_24h=RETAIN,
        previous_symbols=["BCHUSDT"],
        liquidity_rejections=rejections,
    )
    by_symbol = {item["symbol"]: item for item in rejections}
    assert by_symbol["BCHUSDT"]["previous_member"] is True
    assert by_symbol["BCHUSDT"]["min_quote_volume_24h"] == RETAIN
    assert by_symbol["TRXUSDT"]["previous_member"] is False
    assert by_symbol["TRXUSDT"]["min_quote_volume_24h"] == MIN


# ---------------------------------------------------------------------------
# 3. 真实采样值重放（12-10 / 12-05）
# ---------------------------------------------------------------------------

def _replay_inputs(day: str):
    """从 health.json 的 `symbol_universe` 重建 (markets, tradable, volumes)。

    只用**日志里真实落盘的** candidates（assets = 通过的、filtered = 被拦的），
    所以重放出来的"无滞回"池子必须等于当天的 17 / 24——这条自校验放在用例里。
    """
    path = ROOT / "logs" / "2026-12" / day / "health.json"
    if not path.exists():
        pytest.skip(f"缺少 {day} 的 health.json，无法做真实采样值重放")
    universe = json.loads(path.read_text(encoding="utf-8"))["symbol_universe"]
    rows = []
    for asset in universe["assets"]:
        rows.append(
            {
                "market_cap_rank": asset["market_cap_rank"],
                "id": asset.get("id", ""),
                "symbol": str(asset["base_asset"]).lower(),
                "quote_volume_24h": asset.get("quote_volume_24h"),
            }
        )
    for asset in universe["liquidity_filter"]["filtered"]:
        rows.append(
            {
                "market_cap_rank": asset["market_cap_rank"],
                "id": asset.get("id", ""),
                "symbol": str(asset["base_asset"]).lower(),
                "quote_volume_24h": asset["quote_volume_24h"],
            }
        )
    rows.sort(key=lambda item: item["market_cap_rank"])
    tradable = {row["symbol"].upper(): row["symbol"].upper() + "USDT" for row in rows}
    volumes = {
        row["symbol"].upper() + "USDT": float(row["quote_volume_24h"])
        for row in rows
        if row.get("quote_volume_24h") is not None
    }
    return rows, tradable, volumes


PREVIOUS_POOL = json.loads(
    (ROOT / "logs" / "2026-12" / "2026-12-05" / "run_manifest-20261205T124538Z-2b1ca1ad.json").read_text(
        encoding="utf-8"
    )
)["resolved_symbols"] if (ROOT / "logs" / "2026-12" / "2026-12-05").exists() else []


def test_replay_12_10_keeps_bch_and_yields_20() -> None:
    markets, tradable, volumes = _replay_inputs("2026-12-10")
    baseline, _ = select_universe_assets(markets, tradable, 3, 60, 25, min_quote_volume_24h=MIN, quote_volumes_24h=volumes)
    # 自校验：重建出的候选与当天日志一致（17 个通过）
    assert len(baseline) == 17
    assert "BCHUSDT" not in baseline

    hysteresis: dict = {}
    symbols, _ = select_universe_assets(
        markets, tradable, 3, 60, 25,
        min_quote_volume_24h=MIN, quote_volumes_24h=volumes,
        min_quote_volume_retain_24h=RETAIN,
        previous_symbols=PREVIOUS_POOL,
        hysteresis=hysteresis,
    )
    assert "BCHUSDT" in symbols, "BCH 12-10 采样 44.7M，落在宽限带内，必须保留"
    assert len(symbols) == 20, f"17 + 3 只宽限带成员（XMR/BCH/LTC），不是 17、也不是 18: {symbols}"
    assert hysteresis["retained_by_band"] == ["XMRUSDT", "BCHUSDT", "LTCUSDT"]
    assert hysteresis["dropped"] == ["TRXUSDT", "XLMUSDT", "HBARUSDT", "QNTUSDT"]
    # 计划文档写的 18 隐含"带宽内只有 BCH"，与日志不符：这 8 只里 3 只在 [35M, 50M)
    in_band = [
        symbol
        for symbol in ("TRXUSDT", "XMRUSDT", "XLMUSDT", "BCHUSDT", "LTCUSDT", "HBARUSDT", "QNTUSDT")
        if RETAIN <= volumes[symbol] < MIN
    ]
    assert in_band == ["XMRUSDT", "BCHUSDT", "LTCUSDT"]


def test_replay_12_05_pool_stays_24() -> None:
    markets, tradable, volumes = _replay_inputs("2026-12-05")
    baseline, _ = select_universe_assets(markets, tradable, 3, 60, 25, min_quote_volume_24h=MIN, quote_volumes_24h=volumes)
    assert len(baseline) == 24
    hysteresis: dict = {}
    symbols, _ = select_universe_assets(
        markets, tradable, 3, 60, 25,
        min_quote_volume_24h=MIN, quote_volumes_24h=volumes,
        min_quote_volume_retain_24h=RETAIN,
        previous_symbols=PREVIOUS_POOL,
        hysteresis=hysteresis,
    )
    assert symbols == baseline
    assert len(symbols) == 24
    assert hysteresis == {"retained_by_band": [], "dropped": []}


# ---------------------------------------------------------------------------
# 4. 上一轮池的读取来源：run_manifest
# ---------------------------------------------------------------------------

def _write_manifest(path: Path, run_id: str, symbols: list[str], source: str = "market_cap_rank") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "started_at_utc": f"{run_id[:4]}-{run_id[4:6]}-{run_id[6:8]}T{run_id[9:11]}:{run_id[11:13]}:{run_id[13:15]}Z",
                "universe_source": source,
                "resolved_symbols": symbols,
                "universe_version": f"test@{run_id}",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_load_previous_universe_merges_recent_manifests(tmp_path: Path) -> None:
    """取最近 N 份 manifest 的**并集**，不是只取最近一份。

    2026-12-12 改语义的原因（实测）：滞回带只保护"当前池成员"。12-10 重启把 BCH
    （24h 44.74M、中位 72M、窗口净额第一 +27.19）剔出池，此后 BCH 就不在最新那份
    manifest 里；若只读最近一份，BCH 永远按"新候选 50M"判，滞回带救不回它。
    读并集后它会因出现在 12-05 那份里而被视为"曾在池内"，落到 [35M,50M) 就保留。
    """
    _write_manifest(tmp_path / "2026-12" / "2026-12-05" / "run_manifest-20261205T124538Z-aaaaaaaa.json",
                    "20261205T124538Z-aaaaaaaa", ["BNBUSDT", "BCHUSDT"])
    _write_manifest(tmp_path / "2026-12" / "2026-12-10" / "run_manifest-20261210T220031Z-bbbbbbbb.json",
                    "20261210T220031Z-bbbbbbbb", ["BNBUSDT", "SOLUSDT"])
    # 启动时刻 = 12-10 22:00:31 UTC（由 run_id 解出，等于 1796940031）
    startup = 1796940031
    symbols, meta = load_previous_universe(tmp_path, before_ts=startup + 1)
    # 并集：BNB 出现在两份里，BCH 只在 12-05 里，SOL 只在 12-10 里
    assert symbols == ["BCHUSDT", "BNBUSDT", "SOLUSDT"]
    assert meta["status"] == "ok"
    assert "20261210T220031Z" in meta["path"]
    assert meta["merged_manifest_count"] == 2
    assert meta["merged_symbol_count"] == 3

    earlier, earlier_meta = load_previous_universe(tmp_path, before_ts=startup)
    assert earlier == ["BCHUSDT", "BNBUSDT"]
    assert earlier_meta["started_at_utc"].startswith("2026-12-05")


def test_load_previous_universe_skips_non_market_cap_sources(tmp_path: Path) -> None:
    _write_manifest(tmp_path / "logs" / "run_manifest-20261205T124538Z-aaaaaaaa.json",
                    "20261205T124538Z-aaaaaaaa", ["BNBUSDT"], source="configured")
    symbols, meta = load_previous_universe(tmp_path, before_ts=1796968831)
    assert symbols is None
    assert meta["status"] == "not_found"


def test_load_previous_universe_handles_missing_root_and_none() -> None:
    assert load_previous_universe(None, before_ts=1)[0] is None
    assert load_previous_universe(None, before_ts=1)[1]["status"] == "disabled_no_log_root"
    assert load_previous_universe("/no/such/dir", before_ts=1)[0] is None


# ---------------------------------------------------------------------------
# 5. 接线：resolve_runtime_symbols / 启动日志 / manifest
# ---------------------------------------------------------------------------

def _patch_market_fetches(monkeypatch, markets, tradable, volumes) -> None:
    def fake_fetch_json(url, params):
        if "coingecko" in url:
            return [
                {"market_cap_rank": item["market_cap_rank"], "id": item["id"], "symbol": item["symbol"]}
                for item in markets
            ]
        if "exchangeInfo" in url:
            return {
                "symbols": [
                    {
                        "baseAsset": base,
                        "symbol": symbol,
                        "quoteAsset": "USDT",
                        "contractType": "PERPETUAL",
                        "status": "TRADING",
                    }
                    for base, symbol in tradable.items()
                ]
            }
        return [{"symbol": symbol, "quoteVolume": str(volume), "volume": "1"} for symbol, volume in volumes.items()]

    monkeypatch.setattr("scripts.run_live_dry_run.fetch_json", fake_fetch_json)


def test_resolve_runtime_symbols_reads_previous_manifest(monkeypatch, tmp_path: Path) -> None:
    _write_manifest(
        tmp_path / "2026-12" / "2026-12-05" / "run_manifest-20261205T124538Z-aaaaaaaa.json",
        "20261205T124538Z-aaaaaaaa",
        ["BNBUSDT", "BCHUSDT", "XMRUSDT", "LTCUSDT", "TRXUSDT", "AVAXUSDT"],
    )
    volumes = {**VOLUMES, "BCHUSDT": RETAIN - 1.0, "XMRUSDT": RETAIN + 1.0, "LTCUSDT": MIN - 1.0,
               "TRXUSDT": RETAIN - 1.0, "AVAXUSDT": MIN + 1.0}
    _patch_market_fetches(monkeypatch, MARKETS, TRADABLE, volumes)
    from argparse import Namespace

    args = Namespace(symbols=None, market_data_source="public-binance", log_root=str(tmp_path))
    config = EntryChainConfig(
        dry_run_symbol_source="market_cap_rank",
        dry_run_rank_start=3,
        dry_run_rank_end=60,
        dry_run_universe_size=25,
        min_quote_volume_24h=MIN,
    )
    symbols, meta = resolve_runtime_symbols(args, config)

    # XMR(35M+)/LTC(49.99M) 在宽限带内被保留；BCH/TRX 34.99M 掉出宽限带被剔
    assert symbols == ["BNBUSDT", "XMRUSDT", "LTCUSDT", "AVAXUSDT"]
    hysteresis = meta["universe_hysteresis"]
    assert hysteresis["band_active"] is True
    assert hysteresis["retained_by_band"] == ["XMRUSDT", "LTCUSDT"]
    assert hysteresis["dropped"] == ["TRXUSDT", "BCHUSDT"]
    assert hysteresis["previous_pool_size"] == 6
    assert hysteresis["previous_manifest"]["status"] == "ok"


def test_resolve_runtime_symbols_without_log_root_keeps_old_behaviour(monkeypatch) -> None:
    """没有 log_root（既有测试/离线调用）→ 不读 manifest，行为等同改造前。"""
    _patch_market_fetches(monkeypatch, MARKETS, TRADABLE, {**VOLUMES, "TRXUSDT": 28_000_000.0})
    from argparse import Namespace

    args = Namespace(symbols=None, market_data_source="public-binance")
    config = EntryChainConfig(
        dry_run_symbol_source="market_cap_rank",
        dry_run_rank_start=3,
        dry_run_rank_end=60,
        min_quote_volume_24h=MIN,
    )
    symbols, meta = resolve_runtime_symbols(args, config)
    assert "TRXUSDT" not in symbols
    assert meta["universe_hysteresis"]["band_active"] is True
    assert meta["universe_hysteresis"]["previous_manifest"]["status"] == "disabled_no_log_root"
    assert meta["universe_hysteresis"]["retained_by_band"] == []


def test_startup_log_lines_carry_retained_and_dropped() -> None:
    lines = render_liquidity_filter_log(
        {
            "liquidity_filter": {"min_quote_volume_24h": MIN, "status": "ok", "filtered": []},
            "universe_hysteresis": {
                "band_active": True,
                "min_quote_volume_24h": MIN,
                "min_quote_volume_retain_24h": RETAIN,
                "previous_manifest": {"path": "logs/2026-12/2026-12-05/run_manifest-...json", "status": "ok"},
                "previous_pool_size": 24,
                "retained_by_band": ["XMRUSDT", "BCHUSDT", "LTCUSDT"],
                "dropped": ["TRXUSDT"],
            },
        }
    )
    context = next(line for line in lines if line.startswith("universe_hysteresis_context: "))
    assert "min_quote_volume_retain_24h=35000000" in context
    assert "previous_pool_size=24" in context
    assert "retained_by_band=3" in context and "dropped=1" in context
    payload_line = next(line for line in lines if line.startswith("universe_hysteresis: "))
    assert json.loads(payload_line.split(": ", 1)[1]) == {
        "retained_by_band": ["XMRUSDT", "BCHUSDT", "LTCUSDT"],
        "dropped": ["TRXUSDT"],
    }


def test_startup_log_has_no_hysteresis_lines_when_band_inactive() -> None:
    lines = render_liquidity_filter_log(
        {"liquidity_filter": {"min_quote_volume_24h": MIN, "status": "ok", "filtered": []}}
    )
    assert not any(line.startswith("universe_hysteresis") for line in lines)


def test_attach_universe_hysteresis_adds_key_and_preserves_manifest(tmp_path: Path) -> None:
    path = tmp_path / "run_manifest-20261210T220031Z-bbbbbbbb.json"
    path.write_text(json.dumps({"run_id": "x", "schema_version": 1, "resolved_symbols": ["BNBUSDT"]}), encoding="utf-8")
    assert attach_universe_hysteresis(path, {"retained_by_band": ["BCHUSDT"], "dropped": []}) is True
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["run_id"] == "x"
    assert payload["schema_version"] == 1
    assert payload["universe_hysteresis"] == {"retained_by_band": ["BCHUSDT"], "dropped": []}
    assert attach_universe_hysteresis(tmp_path / "missing.json", {"a": 1}) is False


# ---------------------------------------------------------------------------
# 6. 配置
# ---------------------------------------------------------------------------

def test_default_retain_band_is_35m() -> None:
    """dataclass 默认给 35M：这是"已生效门槛的宽限带"，不是新门槛（理由见字段注释）。"""
    assert EntryChainConfig().min_quote_volume_retain_24h == 35_000_000.0
    # 门槛本身仍然默认关闭，两者语义不同
    assert EntryChainConfig().min_quote_volume_24h == 0.0


def test_production_config_declares_retain_band() -> None:
    config = load_entry_chain_config(CONFIG)
    assert config.min_quote_volume_retain_24h == RETAIN
    assert config.min_quote_volume_24h == MIN
    assert 0.0 < config.min_quote_volume_retain_24h < config.min_quote_volume_24h
    payload = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert payload["min_quote_volume_retain_24h"] == RETAIN
