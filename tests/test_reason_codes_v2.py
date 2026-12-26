from src.observability.reason_codes import (
    REASON_ALIAS_COMPAT,
    REASON_SCHEMA_VERSION,
    SIDE_THRESHOLD_OFFSET_LONG,
    has_side_threshold_offset,
    has_side_threshold_offset_long,
    parse_side_threshold_offset_value,
    side_threshold_offset_reasons,
)
from src.signals.entry_chain import EntryChainContext, _score_to_action, evaluate_entry_chain
from src.signals.entry_chain_config import EntryChainConfig


def make_context(**overrides) -> EntryChainContext:
    base = EntryChainContext(
        symbol="SOLUSDT",
        timestamp=1_766_000_000,
        side="LONG",
        component_scores={
            "background_4h": 0.8,
            "direction_1h": 0.8,
            "quality_30m": 0.8,
            "trigger_15m": 0.9,
            "cvd_flow": 0.8,
            "volatility_stop": 0.8,
            "liquidity_execution": 0.8,
            "market_regime": 0.8,
        },
        quote_volume_24h=200_000_000.0,
        atr_pct=0.018,
        expected_order_size=2_000.0,
        account_equity=10_000.0,
        available_margin=8_000.0,
    )
    return base.with_updates(**overrides)


def test_reason_constants_and_alias_contract():
    assert REASON_SCHEMA_VERSION == "reason-schema-v2"
    assert SIDE_THRESHOLD_OFFSET_LONG == "SIDE_THRESHOLD_OFFSET_LONG"
    assert REASON_ALIAS_COMPAT["compatible_since"] == "2026-12-26"
    assert REASON_ALIAS_COMPAT["expires_at"] == "2027-03-26"
    assert "legacy_pattern" in REASON_ALIAS_COMPAT


def test_side_threshold_offset_reasons_dual_emit_and_dedup():
    assert side_threshold_offset_reasons("long", 12.5) == [
        "SIDE_THRESHOLD_OFFSET_LONG",
        "SIDE_THRESHOLD_OFFSET_LONG_12.50",
    ]
    assert side_threshold_offset_reasons("SHORT", -3.0, include_legacy_alias=False) == [
        "SIDE_THRESHOLD_OFFSET_SHORT"
    ]


def test_has_side_threshold_offset_matches_stable_and_any_numeric_suffix():
    assert has_side_threshold_offset(["SIDE_THRESHOLD_OFFSET_LONG"], "LONG") is True
    assert has_side_threshold_offset_long(["SIDE_THRESHOLD_OFFSET_LONG_12.50"]) is True
    assert has_side_threshold_offset(["SIDE_THRESHOLD_OFFSET_LONG_0.25"]) is True
    assert has_side_threshold_offset(["SIDE_THRESHOLD_OFFSET_LONG_-4.50"]) is True
    assert has_side_threshold_offset("FIB| SIDE_THRESHOLD_OFFSET_LONG_8.00 |X") is True
    assert has_side_threshold_offset(["SIDE_THRESHOLD_OFFSET_SHORT_10.00"], "LONG") is False
    assert has_side_threshold_offset(["SIDE_THRESHOLD_OFFSET_LONG_EXTRA"]) is False
    assert has_side_threshold_offset_long(None) is False


def test_parse_side_threshold_offset_value():
    assert parse_side_threshold_offset_value(
        ["SIDE_THRESHOLD_OFFSET_LONG", "SIDE_THRESHOLD_OFFSET_LONG_12.50"], default=0.0
    ) == 12.5
    assert parse_side_threshold_offset_value(["SIDE_THRESHOLD_OFFSET_LONG"], default=7.0) == 7.0
    assert parse_side_threshold_offset_value([], default=None) is None


def test_score_to_action_emits_stable_and_legacy_tokens_and_metadata():
    cfg = EntryChainConfig(direct_threshold=82, probe_threshold=70, long_threshold_offset=10)
    reasons: list[str] = []
    action = _score_to_action(85.0, cfg, "LONG", reasons)
    assert action in {"DIRECT", "PROBE", "WATCH", "NO_TRADE"}
    assert "SIDE_THRESHOLD_OFFSET_LONG" in reasons
    assert "SIDE_THRESHOLD_OFFSET_LONG_10.00" in reasons

    decision = evaluate_entry_chain(make_context(), cfg)
    assert "SIDE_THRESHOLD_OFFSET_LONG" in decision.reasons
    assert "SIDE_THRESHOLD_OFFSET_LONG_10.00" in decision.reasons
    assert has_side_threshold_offset_long(decision.reasons) is True
    assert decision.metadata["side_threshold_offset"] == 10.0
    assert decision.metadata["reason_schema_version"] == REASON_SCHEMA_VERSION
