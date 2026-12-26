"""OOS 预注册 v2 完整性与 v1 不可变测试。"""
import hashlib
import json
from pathlib import Path

from src.observability.cost_rules import COST_PASS_RULE_TEXT

ROOT = Path(__file__).resolve().parents[1]


def test_prereg_v2_locked_consistent_and_v1_untouched():
    p_json = ROOT / "docs/plans/ai300_oos_prereg_v2.json"
    p_md = ROOT / "docs/plans/ai300_oos_prereg_v2.md"
    payload = json.loads(p_json.read_text(encoding="utf-8"))
    body = {k: v for k, v in payload.items() if k != "prereg_hash"}
    calc = hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert payload["prereg_hash"] == calc
    assert payload["cost_pass_rule_text"] == COST_PASS_RULE_TEXT
    assert payload["locked_at"]
    assert payload["h1_cost_gate"]["min_blocks"] == 10
    assert payload["confirmatory_family"]["hypotheses"] == ["H1", "H4", "H5"]
    assert payload["confirmatory_family"]["family_size"] == 3
    assert payload["safety_and_runtime_guardrails"]["main_ledger_exit_mode_guard"] == "LOCKED_TO_CONFIG"
    assert COST_PASS_RULE_TEXT in p_md.read_text(encoding="utf-8")
    for rel, sha in payload["v1_reference_sha256"].items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == sha
