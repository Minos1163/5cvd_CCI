"""F1 标的池流动性门槛（`min_quote_volume_24h`）。

外部建议原文："PYTH 上市 4 天的妖币 BTWUSDT 应该用新币过滤挡掉"——实测 `onboardDate`
= 183.9 天，**新币过滤拦 0 笔**。真正能减亏的是流动性：本窗口（2026-11-29 起 44 笔
−183.89）里成交额 < 50M 的 7 个标的合计 −27.35，其中 M 6 笔 −18.55、CC 3 笔 −12.09
（亏损集中在少数几笔大额止损；本轮没有逐笔核对滑点归因，不要当结论引用）。

本文件锁住六件事：
1. 门槛为 0 或不给成交额表 = **逐位不变的 no-op**；
2. 成交额低于门槛的标的被剔除，且明细（symbol + 成交额）能被启动日志带走；
3. 表里**缺席**的标的放行（fail-open，不因一行缺席静默摘标的）；
4. **不补位**：拦住之后不往更低的 rank 找替代品（本窗口 25 → 18）；
5. 拉取失败/空表时门槛不生效但必须留痕（`status`）；
6. 生产配置里门槛是 50M，且 `EntryChainConfig` 默认值也是 50M。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.run_live_dry_run import (
    fetch_quote_volumes_24h,
    is_liquid_enough,
    render_liquidity_filter_log,
    resolve_runtime_symbols,
    sample_quote_volumes_24h,
    select_universe_assets,
    universe_version_label,
)
from src.signals.entry_chain_config import EntryChainConfig, load_entry_chain_config

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "entry_chain.dry_run_regime_shadow.json"
THRESHOLD = 50_000_000.0


def _mk(rank: int, symbol: str, coin_id: str) -> dict:
    return {"market_cap_rank": rank, "symbol": symbol, "id": coin_id}


#: 2026-12-05 实测会拦掉的 7 个标的（24h 成交额中位，USDT）。
LOW_VOLUME = {
    "MUSDT": 1_400_000.0,
    "CCUSDT": 7_000_000.0,
    "HBARUSDT": 24_100_000.0,
    "QNTUSDT": 33_400_000.0,
    "XAUTUSDT": 34_200_000.0,
    "TRXUSDT": 37_700_000.0,
    "XLMUSDT": 39_500_000.0,
}
#: 其余标的都在 50M 以上（取一个明显大于门槛的值，不参与任何断言的方向）。
HIGH_VOLUME = {"SOLUSDT": 3_400_000_000.0, "DOGEUSDT": 900_000_000.0, "BNBUSDT": 1_200_000_000.0}

MARKETS = [
    _mk(4, "bnb", "binancecoin"),
    _mk(7, "sol", "solana"),
    _mk(8, "trx", "tron"),
    _mk(13, "doge", "dogecoin"),
    _mk(19, "xlm", "stellar"),
    _mk(26, "cc", "canton-network"),
    _mk(28, "xaut", "tether-gold"),
    _mk(36, "hbar", "hedera-hashgraph"),
    _mk(41, "qnt", "quant-network"),
    _mk(44, "m", "meme-core"),
]
TRADABLE = {
    "BNB": "BNBUSDT", "SOL": "SOLUSDT", "TRX": "TRXUSDT", "DOGE": "DOGEUSDT",
    "XLM": "XLMUSDT", "CC": "CCUSDT", "XAUT": "XAUTUSDT", "HBAR": "HBARUSDT",
    "QNT": "QNTUSDT", "M": "MUSDT",
}
VOLUMES = {**LOW_VOLUME, **HIGH_VOLUME}


# ---------------------------------------------------------------------------
# 1. 关闭态必须逐位不变
# ---------------------------------------------------------------------------

def test_threshold_zero_is_identical_to_old_behaviour() -> None:
    """`min_quote_volume_24h=0` 时，结果与不传新参数**完全一致**（含 assets 结构）。"""
    baseline_symbols, baseline_assets = select_universe_assets(MARKETS, TRADABLE, 3, 60, 25)
    off_symbols, off_assets = select_universe_assets(
        MARKETS, TRADABLE, 3, 60, 25, min_quote_volume_24h=0.0, quote_volumes_24h=VOLUMES
    )
    assert off_symbols == baseline_symbols
    assert off_assets == baseline_assets
    assert len(off_symbols) == 10
    # 关闭态不允许往 assets 里塞 quote_volume_24h，否则消费方看到的结构变了
    assert all("quote_volume_24h" not in item for item in off_assets)


def test_threshold_without_volume_table_is_noop() -> None:
    """开了门槛但没拿到成交额表：不过滤（但调用方会看到 status=no_rows）。"""
    baseline_symbols, _ = select_universe_assets(MARKETS, TRADABLE, 3, 60, 0)
    symbols, _ = select_universe_assets(MARKETS, TRADABLE, 3, 60, 0, min_quote_volume_24h=THRESHOLD)
    assert symbols == baseline_symbols


# ---------------------------------------------------------------------------
# 2. 过滤生效 + 明细可带走
# ---------------------------------------------------------------------------

def test_filters_below_threshold_and_records_details() -> None:
    rejections: list[dict] = []
    symbols, assets = select_universe_assets(
        MARKETS,
        TRADABLE,
        3,
        60,
        0,
        min_quote_volume_24h=THRESHOLD,
        quote_volumes_24h=VOLUMES,
        liquidity_rejections=rejections,
    )
    assert symbols == ["BNBUSDT", "SOLUSDT", "DOGEUSDT"]
    assert {item["symbol"] for item in rejections} == set(LOW_VOLUME)
    # 明细必须同时带 symbol 与成交额：日志要能回答"为什么没跑"以及"当时测到多少"
    for item in rejections:
        assert item["quote_volume_24h"] == LOW_VOLUME[item["symbol"]]
        assert item["symbol"] in TRADABLE.values()
    # 被保留的标的带上采样值，方便事后核对池子是否与成交额表一致
    assert {item["symbol"]: item["quote_volume_24h"] for item in assets} == {
        "BNBUSDT": HIGH_VOLUME["BNBUSDT"],
        "SOLUSDT": HIGH_VOLUME["SOLUSDT"],
        "DOGEUSDT": HIGH_VOLUME["DOGEUSDT"],
    }


def test_missing_symbol_in_volume_table_fails_open() -> None:
    """成交额表里没有这个标的 → 放行。宁可少拦，也不因一行缺席静默摘标。"""
    assert is_liquid_enough("SOLUSDT", {"BNBUSDT": 1.0}, THRESHOLD) is True
    assert is_liquid_enough("SOLUSDT", None, THRESHOLD) is True
    assert is_liquid_enough("SOLUSDT", {}, THRESHOLD) is True
    assert is_liquid_enough("MUSDT", {"MUSDT": 1_400_000.0}, THRESHOLD) is False


def test_no_refill_after_filtering() -> None:
    """拦住之后**不补位**：target_size 仍按门槛之前的候选数计，池子从 10 缩到 3。"""
    symbols, assets = select_universe_assets(
        MARKETS, TRADABLE, 3, 60, 6, min_quote_volume_24h=THRESHOLD, quote_volumes_24h=VOLUMES
    )
    # 门槛前 6 个候选 = BNB SOL TRX DOGE XLM CC，其中 TRX/XLM/CC 被拦
    assert symbols == ["BNBUSDT", "SOLUSDT", "DOGEUSDT"]
    assert len(assets) == 3, "不补位：不会往下取 HBAR/QNT/M 来凑满 6"
    assert max(item["market_cap_rank"] for item in assets) == 13


# ---------------------------------------------------------------------------
# 3. 数据源：一定要 quoteVolume，不是 volume、不是 CoinGecko total_volume
# ---------------------------------------------------------------------------

def test_fetch_quote_volumes_uses_quote_volume(monkeypatch) -> None:
    payload = [
        {"symbol": "SOLUSDT", "volume": "999999999", "quoteVolume": "3400000000.0"},
        {"symbol": "musdt", "volume": "1", "quoteVolume": "1400000.5"},
        {"symbol": "BADUSDT", "quoteVolume": "not-a-number"},
        {"symbol": "NOQUSDT", "volume": "12"},
        "not-a-row",
    ]

    def fake_fetch_json(url, params):
        assert "ticker/24hr" in url
        return payload

    monkeypatch.setattr("scripts.run_live_dry_run.fetch_json", fake_fetch_json)
    volumes = fetch_quote_volumes_24h()

    assert volumes == {"SOLUSDT": 3_400_000_000.0, "MUSDT": 1_400_000.5}
    assert volumes["SOLUSDT"] != 999_999_999, "必须用 quoteVolume（成交额），不是 volume（币数量）"


def test_fetch_quote_volumes_tolerates_unexpected_shape(monkeypatch) -> None:
    """交易所返回对象而不是数组时返回空表，不抛异常（交给上层记 no_rows）。"""

    def fake_fetch_json(*_args, **_kwargs):
        return {"code": -1, "msg": "boom"}

    monkeypatch.setattr("scripts.run_live_dry_run.fetch_json", fake_fetch_json)
    assert fetch_quote_volumes_24h() == {}


# ---------------------------------------------------------------------------
# 4. 采样报告：禁用 / 失败 / 空表 都必须可区分
# ---------------------------------------------------------------------------

def test_sample_disabled_when_threshold_is_zero() -> None:
    rejections: list[dict] = []
    volumes, report = sample_quote_volumes_24h(
        EntryChainConfig(min_quote_volume_24h=0.0), liquidity_rejections=rejections
    )
    assert volumes is None
    assert report["status"] == "disabled"
    assert report["filtered"] is rejections, "报告与列表必须是同一个对象，否则追加的明细带不走"


def test_sample_reports_fetch_failure_instead_of_raising(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise TimeoutError("offline")

    monkeypatch.setattr("scripts.run_live_dry_run.fetch_quote_volumes_24h", boom)
    volumes, report = sample_quote_volumes_24h(
        EntryChainConfig(min_quote_volume_24h=THRESHOLD), liquidity_rejections=[]
    )
    assert volumes is None, "fail-open：拉不到就不过滤，不能把标的池清零"
    assert report["status"] == "fetch_failed:TimeoutError"


def test_sample_reports_empty_table(monkeypatch) -> None:
    monkeypatch.setattr("scripts.run_live_dry_run.fetch_quote_volumes_24h", lambda: {})
    volumes, report = sample_quote_volumes_24h(
        EntryChainConfig(min_quote_volume_24h=THRESHOLD), liquidity_rejections=[]
    )
    assert volumes is None
    assert report["status"] == "no_rows"


def test_sample_ok_keeps_sampling_time(monkeypatch) -> None:
    monkeypatch.setattr("scripts.run_live_dry_run.fetch_quote_volumes_24h", lambda: VOLUMES)
    volumes, report = sample_quote_volumes_24h(
        EntryChainConfig(min_quote_volume_24h=THRESHOLD), liquidity_rejections=[]
    )
    assert volumes == VOLUMES
    assert report["status"] == "ok"
    assert report["sampled_at_utc"], "24h 成交额是动态量，必须记下采样时刻"
    assert report["quote_volume_symbols"] == len(VOLUMES)


# ---------------------------------------------------------------------------
# 5. 接线：resolve_runtime_symbols / 日志 / manifest 版本标签 / 配置
# ---------------------------------------------------------------------------

def test_resolve_runtime_symbols_applies_liquidity_filter(monkeypatch) -> None:
    def fake_fetch_json(url, params):
        if "coingecko" in url:
            return [
                {"market_cap_rank": item["market_cap_rank"], "id": item["id"], "symbol": item["symbol"]}
                for item in MARKETS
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
                    for base, symbol in TRADABLE.items()
                ]
            }
        return [
            {"symbol": symbol, "quoteVolume": str(volume), "volume": "1"}
            for symbol, volume in VOLUMES.items()
        ]

    monkeypatch.setattr("scripts.run_live_dry_run.fetch_json", fake_fetch_json)
    from argparse import Namespace

    args = Namespace(symbols=None, market_data_source="public-binance")
    config = EntryChainConfig(
        dry_run_symbol_source="market_cap_rank",
        dry_run_rank_start=3,
        dry_run_rank_end=60,
        dry_run_universe_size=0,
        min_quote_volume_24h=THRESHOLD,
    )
    symbols, meta = resolve_runtime_symbols(args, config)

    assert symbols == ["BNBUSDT", "SOLUSDT", "DOGEUSDT"]
    report = meta["liquidity_filter"]
    assert report["status"] == "ok"
    assert report["min_quote_volume_24h"] == THRESHOLD
    assert {item["symbol"] for item in report["filtered"]} == set(LOW_VOLUME)


def test_resolve_runtime_symbols_falls_back_when_market_cap_lookup_fails(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise TimeoutError("offline")

    monkeypatch.setattr("scripts.run_live_dry_run.fetch_json", boom)
    from argparse import Namespace

    args = Namespace(symbols=None, market_data_source="public-binance")
    config = EntryChainConfig(
        dry_run_symbol_source="market_cap_rank",
        dry_run_rank_start=3,
        dry_run_rank_end=60,
        dry_run_symbols=("BNBUSDT", "SOLUSDT"),
        min_quote_volume_24h=THRESHOLD,
    )
    symbols, meta = resolve_runtime_symbols(args, config)

    assert symbols == ["BNBUSDT", "SOLUSDT"]
    assert meta["fallback_used"] is True
    # 走 fallback 时门槛没跑过，日志不能假装跑过
    assert meta["liquidity_filter"]["status"] == "not_applicable"
    assert meta["liquidity_filter"]["min_quote_volume_24h"] == THRESHOLD


def test_liquidity_log_lines_carry_symbol_and_volume() -> None:
    lines = render_liquidity_filter_log(
        {
            "liquidity_filter": {
                "min_quote_volume_24h": THRESHOLD,
                "status": "ok",
                "sampled_at_utc": "2026-12-05T00:00:00Z",
                "source": "binance_fapi_v1_ticker_24hr.quoteVolume",
                "quote_volume_symbols": 400,
                "filtered": [
                    {"symbol": "MUSDT", "quote_volume_24h": 1_400_000.0},
                    {"symbol": "CCUSDT", "quote_volume_24h": 7_000_000.0},
                ],
            }
        }
    )
    assert any(line.startswith("universe_liquidity_filter: ") for line in lines)
    assert "status=ok" in lines[0]
    assert "sampled_at_utc=2026-12-05T00:00:00Z" in lines[0]
    payload_line = next(line for line in lines if line.startswith("universe_filtered_by_liquidity: "))
    payload = json.loads(payload_line.split(": ", 1)[1])
    assert payload == [
        {"symbol": "MUSDT", "quote_volume_24h": 1_400_000.0},
        {"symbol": "CCUSDT", "quote_volume_24h": 7_000_000.0},
    ]


def test_liquidity_log_lines_absent_without_report() -> None:
    assert render_liquidity_filter_log({}) == []


def test_universe_version_label_only_when_filter_applied() -> None:
    """门槛生效时把采样时刻带进 run_manifest 的 `universe_version`；没生效就保持 None。"""
    label = universe_version_label(
        {
            "liquidity_filter": {
                "min_quote_volume_24h": THRESHOLD,
                "status": "ok",
                "sampled_at_utc": "2026-12-05T00:00:00Z",
            }
        }
    )
    assert label is not None
    assert "50000000" in label and "2026-12-05T00:00:00Z" in label
    assert universe_version_label({"liquidity_filter": {"status": "fetch_failed:URLError"}}) is None
    assert universe_version_label({}) is None


def test_default_threshold_is_disabled() -> None:
    """dataclass 默认值必须是 0（关闭）。

    本仓库惯例是"默认值 = 历史行为"：`conservative` / `highest_win` / `fib_pa_v1`
    等研究配置都没写这个键，它们用于复现历史，默认开启会让历史对比失效。
    生产配置 `regime_shadow.json` 显式写 THRESHOLD，效果相同。
    """
    assert EntryChainConfig().min_quote_volume_24h == 0.0


def test_production_config_enables_liquidity_threshold() -> None:
    config = load_entry_chain_config(CONFIG)
    assert config.min_quote_volume_24h == THRESHOLD
    payload = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert payload["min_quote_volume_24h"] == THRESHOLD
