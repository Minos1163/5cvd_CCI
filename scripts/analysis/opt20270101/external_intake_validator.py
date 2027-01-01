"""S26-06 外部建议 intake 四栏校验、内容寻址、水位回执与防同名/同作者误合并（纯离线只读 E-JSON）。

核心规则：
- 四栏闭集 ``INTAKE_FOUR_COLUMNS = ("口径", "分母", "样本", "能否复算")``。
- 缺 ``author_id`` 拒入正库 ``REJECTED_MISSING_AUTHOR_ID``；缺结构化分母或分母非有限正数（须为非 bool 数值、有限且 > 0，
  0/负数/NaN/inf/字符串/布尔均无效）拒入 ``REJECTED_MISSING_DENOMINATOR``（绝不替外部作者编造分母）。
  优先级先 author_id 后分母；两者都缺时 ``reason_code=REJECTED_MISSING_AUTHOR_ID`` 且 ``all_problems`` 同时列出两者。
- 缺 ``item_id`` 或四栏其余栏缺失 → ``REJECTED_INCOMPLETE_FOUR_COLUMNS``。
- 内容寻址 ``content_sha256``：对作者+正文/主张+时间窗 canonical JSON 求 sha256（``allow_nan=False``）；若调用方传入 ``content_sha256``
  则复核一致，不一致记 ``CONTENT_HASH_MISMATCH``。
- 水位：``watermark_ms`` 必须为有限非 bool 数值；缺失（None）记 ``MISSING_WATERMARK``，存在但非数值/NaN/inf/bool 记 ``INVALID_WATERMARK``，
  均判 ``watermark_status="UNKNOWN"`` 且拒入；``watermark_ms < reference_watermark_ms`` → ``"STALE"``；仅有限且 ``>= reference`` 才判 ``"CURRENT"``。
- 身份与合并纪律：回执严格按 ``item_id`` 索引（不按标题/正文合并）；同批次重复 ``item_id`` 不静默覆盖——首条保留在 ``receipts_by_item_id``，
  后续重复项显式判 ``DUPLICATE_ITEM_ID`` 拒入并逐条保留在 ``receipts`` 列表，保证 ``len(items) == accepted_n + rejected_n``；
  作者聚合严格按 ``author_id``（绝不按 ``author_name``）。
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Iterable, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.analysis.opt20270101.baseline_reproduction import sha256_file, write_json_lf

INTAKE_FOUR_COLUMNS = ("口径", "分母", "样本", "能否复算")
INTAKE_KEY_ALIASES = {
    "口径": ("口径", "caliber"),
    "分母": ("分母", "denominator"),
    "样本": ("样本", "sample"),
    "能否复算": ("能否复算", "recomputable"),
}
OUR_ID = "370128143530328064"
EXPECTED_FOUR_HOMONYM_AUTHOR_IDS = (
    "355257038860713984",
    "370086885118181376",
    "370932799051399168",
    "389111224417124352",
)
E_JSON_REL = "reports/analysis/weekly_20270101/external_advice_20261226_20270101.json"
REPORT_REL = "reports/research/20270101_external_intake_audit.json"
_MISSING_STRS = {"", "未给出", "未知", "无", "n/a", "unknown", "none", "null", "缺失"}


def _is_blank(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip().lower() in _MISSING_STRS or not v.strip()
    return False


def _col(item: Mapping[str, Any], cn_name: str) -> Any:
    for key in INTAKE_KEY_ALIASES[cn_name]:
        if key in item and item[key] is not None:
            return item[key]
    for key in INTAKE_KEY_ALIASES[cn_name]:
        if key in item:
            return item[key]
    return None


def intake_template() -> dict:
    """返回四栏 + 身份/哈希/水位空白模板（含中文字段与英文字段别名映射）。"""
    tpl = {k: None for k in ("item_id", "author_id", "author_name", "content_sha256", *INTAKE_FOUR_COLUMNS, "watermark_ms")}
    tpl["body"] = None
    tpl["window"] = None
    tpl["key_aliases_cn_to_en"] = {"口径": "caliber", "分母": "denominator", "样本": "sample", "能否复算": "recomputable"}
    tpl["key_aliases_en_to_cn"] = {"caliber": "口径", "denominator": "分母", "sample": "样本", "recomputable": "能否复算"}
    return tpl


def canonical_content_sha256(item: Mapping[str, Any]) -> str:
    content_obj = {
        "author_id": item.get("author_id"),
        "author_name": item.get("author_name"),
        "body": item.get("content_text") or item.get("body") or "",
        "claim": item.get("core_claim") or item.get("claim") or "",
        "window": item.get("window"),
    }
    raw = json.dumps(content_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def validate_intake_item(item: Mapping[str, Any], *, reference_watermark_ms: int) -> dict:
    all_problems: list[str] = []

    def _add(code: str) -> None:
        if code not in all_problems:
            all_problems.append(code)

    # 1. author_id（优先级最高）
    aid = item.get("author_id")
    author_missing = _is_blank(aid)
    if author_missing:
        _add("REJECTED_MISSING_AUTHOR_ID")

    # 2. 分母（必须为有限正数：非 bool 数值、math.isfinite 且 > 0；0/负数/NaN/inf/非数值均视为无有效分母）
    den_val = _col(item, "分母")
    den_valid = (
        isinstance(den_val, (int, float))
        and not isinstance(den_val, bool)
        and math.isfinite(float(den_val))
        and float(den_val) > 0
    )
    den_missing = (not den_valid) or bool(item.get("denominator_missing") is True)
    if den_missing:
        _add("REJECTED_MISSING_DENOMINATOR")

    # 3. item_id 与四栏齐全（能否复算允许布尔 False，0/False 不算缺失）
    item_id = item.get("item_id")
    item_id_missing = _is_blank(item_id)
    caliber_v = _col(item, "口径")
    sample_v = _col(item, "样本")
    repro_v = _col(item, "能否复算")
    caliber_missing = _is_blank(caliber_v)
    sample_missing = _is_blank(sample_v)
    repro_missing = repro_v is None or (isinstance(repro_v, str) and not repro_v.strip())
    four_cols_missing = caliber_missing or den_missing or sample_missing or repro_missing
    if item_id_missing or four_cols_missing:
        _add("REJECTED_INCOMPLETE_FOUR_COLUMNS")

    # 4. 内容寻址 sha256 复核
    computed_sha = canonical_content_sha256(item)
    given_sha = item.get("content_sha256")
    if given_sha is not None and str(given_sha).strip() and str(given_sha) != computed_sha:
        _add("CONTENT_HASH_MISMATCH")

    # 5. 水位回执（有限非 bool 数值才可判 CURRENT/STALE；NaN/inf/bool/非数值判 UNKNOWN 并拒入）
    wm = item.get("watermark_ms")
    wm_numeric = isinstance(wm, (int, float)) and not isinstance(wm, bool) and math.isfinite(float(wm))
    if not wm_numeric:
        watermark_status = "UNKNOWN"
        _add("MISSING_WATERMARK" if wm is None else "INVALID_WATERMARK")
    elif float(wm) < float(reference_watermark_ms):
        watermark_status = "STALE"
        _add("WATERMARK_STALE")
    else:
        watermark_status = "CURRENT"

    reason_code = all_problems[0] if all_problems else "OK"
    accepted = not all_problems
    return {
        "item_id": item_id,
        "author_id": aid,
        "author_name": item.get("author_name"),
        "accepted_into_trusted_pool": bool(accepted),
        "intake_status": "ACCEPTED" if accepted else "REJECTED",
        "reason_code": reason_code,
        "all_problems": all_problems,
        "content_sha256": computed_sha,
        "input_content_sha256": given_sha,
        "content_hash_verified": not ("CONTENT_HASH_MISMATCH" in all_problems),
        "watermark_ms": wm if wm_numeric else None,
        "reference_watermark_ms": reference_watermark_ms,
        "watermark_status": watermark_status,
        "denominator_present": not den_missing,
        "denominator_value": den_val if not den_missing else None,
    }


def validate_intake_batch(items: Sequence[Mapping[str, Any]], *, reference_watermark_ms: int) -> dict:
    """逐 item 独立回执：首条 item_id 键索引不覆盖；重复 item_id 显式拒入并保留于 receipts，输入条数恒守恒。"""
    receipts_by_item_id: dict[str, dict] = {}
    receipts_without_item_id: list[dict] = []
    receipts_all: list[dict] = []
    for it in items:
        rec = validate_intake_item(it, reference_watermark_ms=reference_watermark_ms)
        iid = rec.get("item_id")
        if iid is None or (isinstance(iid, str) and not iid.strip()):
            receipts_without_item_id.append(rec)
            receipts_all.append(rec)
        else:
            key = str(iid)
            if key in receipts_by_item_id:
                dup_rec = dict(rec)
                dup_rec["accepted_into_trusted_pool"] = False
                dup_rec["intake_status"] = "REJECTED"
                dup_rec["reason_code"] = "DUPLICATE_ITEM_ID"
                dup_rec["all_problems"] = list(rec["all_problems"])
                if "DUPLICATE_ITEM_ID" not in dup_rec["all_problems"]:
                    dup_rec["all_problems"].append("DUPLICATE_ITEM_ID")
                receipts_all.append(dup_rec)
            else:
                receipts_by_item_id[key] = rec
                receipts_all.append(rec)
    accepted_n = sum(1 for r in receipts_all if r["accepted_into_trusted_pool"])
    return {
        "receipts_by_item_id": receipts_by_item_id,
        "receipts_without_item_id": receipts_without_item_id,
        "receipts": receipts_all,
        "input_items_n": len(items),
        "distinct_item_id_keys_n": len(receipts_by_item_id),
        "accepted_n": accepted_n,
        "rejected_n": len(receipts_all) - accepted_n,
    }


def summarize_authors(receipts: Iterable[Mapping[str, Any]]) -> dict:
    """严格按 author_id 聚合作者（同名不同 author_id 绝不合并）。"""
    by_author_id: dict[Any, dict] = {}
    for r in receipts:
        aid = r.get("author_id")
        if aid is None or (isinstance(aid, str) and not aid.strip()):
            continue
        slot = by_author_id.setdefault(aid, {
            "author_id": aid,
            "author_names": set(),
            "item_ids": [],
            "item_count": 0,
            "accepted_n": 0,
            "rejected_n": 0,
        })
        if r.get("author_name") is not None:
            slot["author_names"].add(str(r.get("author_name")))
        slot["item_ids"].append(r.get("item_id"))
        slot["item_count"] += 1
        if r.get("accepted_into_trusted_pool") is True:
            slot["accepted_n"] += 1
        else:
            slot["rejected_n"] += 1
    out_by = {}
    for aid in sorted(by_author_id, key=str):
        s = by_author_id[aid]
        out_by[aid] = {
            "author_id": aid,
            "author_names": sorted(s["author_names"]),
            "item_ids": list(s["item_ids"]),
            "item_count": s["item_count"],
            "accepted_n": s["accepted_n"],
            "rejected_n": s["rejected_n"],
        }
    return {
        "distinct_author_ids": sorted(out_by.keys(), key=str),
        "by_author_id": out_by,
        "merge_key": "author_id (never author_name)",
    }


def _extract_denominator_text_mention(text: str) -> str | None:
    m = re.search(r"\d+(?:\.\d+)?\s*(?:笔|个样本|条样本|只标的|条记录|个信号)", text or "")
    return m.group(0) if m else None


def _item_to_intake_input(it: Mapping[str, Any], *, denominator_override: Any = None) -> dict:
    core = str(it.get("core_claim") or "")
    body = str(it.get("content_text") or it.get("preview_text") or "")
    # 绝不编造外部作者的结构化分母：E-JSON 无结构化数值分母字段，denominator_override 仅显式传入
    den_val = denominator_override
    wm = it.get("served_ms") if isinstance(it.get("served_ms"), (int, float)) else it.get("created_at_ms")
    inp = {
        "item_id": it.get("item_id"),
        "author_id": it.get("author_id"),
        "author_name": it.get("author_name"),
        "口径": core or str(it.get("category") or ""),
        "分母": den_val,
        "样本": f"external post item_id={it.get('item_id')} (post count=1)",
        "能否复算": "UNKNOWN_NO_STRUCTURED_REPLAY_CALIBER_SPEC",
        "watermark_ms": wm,
        "content_text": body,
        "core_claim": core,
        "denominator_text_mention": _extract_denominator_text_mention(core + " " + body),
    }
    inp["content_sha256"] = canonical_content_sha256(inp)
    return inp


def build_external_intake_report(root: str | Path = _REPO_ROOT) -> dict:
    root = Path(root)
    e_path = root / E_JSON_REL
    e = json.loads(e_path.read_text(encoding="utf-8"))
    items = e["items"]
    by_idx = {it["idx"]: it for it in items}
    served_vals = [int(it["served_ms"]) for it in items if isinstance(it.get("served_ms"), (int, float))]
    ref_wm = max(served_vals)

    all_author_ids_in_corpus = {str(it.get("author_id")) for it in items}
    our_id_in_corpus = OUR_ID in all_author_ids_in_corpus

    homonym_notes = sorted({str(it.get("homonym_note")) for it in items if it.get("homonym_note")})
    note_our_id_matches = False
    for hn in homonym_notes:
        m = re.search(r"OUR_ID=(\d+)", hn)
        if m and m.group(1) == OUR_ID:
            note_our_id_matches = True

    # WorkBuddy 显示名家族（含精确同名与带后缀显示名）→ 4 个 distinct author_id
    wb_name_items = [it for it in items if "workbuddy" in str(it.get("author_name") or "").lower()]
    wb_ids = sorted({str(it["author_id"]) for it in wb_name_items})
    homonym_note_nonempty_ids = sorted({str(it["author_id"]) for it in wb_name_items if it.get("homonym_note")})
    wb_batch = validate_intake_batch([_item_to_intake_input(it) for it in wb_name_items], reference_watermark_ms=ref_wm)
    wb_auth = summarize_authors(wb_batch["receipts_by_item_id"].values())
    summarized_four = [aid for aid in wb_auth["distinct_author_ids"] if aid in EXPECTED_FOUR_HOMONYM_AUTHOR_IDS]
    all_four_ok = (
        len(wb_ids) == 4
        and set(wb_ids) == set(EXPECTED_FOUR_HOMONYM_AUTHOR_IDS)
        and all(aid != OUR_ID for aid in wb_ids)
        and len(summarized_four) == 4
        and OUR_ID not in summarized_four
    )

    # 同一 author_id 下多条不同 item_id 独立回执证明
    target_author = "370086885118181376"
    same_author_items = [it for it in items if str(it.get("author_id")) == target_author]
    sa_batch = validate_intake_batch([_item_to_intake_input(it) for it in same_author_items], reference_watermark_ms=ref_wm)
    sa_expected_ids = len({str(it["item_id"]) for it in same_author_items})
    sa_proof = {
        "author_id": target_author,
        "expected_distinct_item_ids": sa_expected_ids,
        "independent_item_id_count": len(sa_batch["receipts_by_item_id"]),
        "each_receipt_item_id_matches_key": all(str(r["item_id"]) == k for k, r in sa_batch["receipts_by_item_id"].items()),
        "distinct_content_sha256_preserved_per_item": len({r["content_sha256"] for r in sa_batch["receipts_by_item_id"].values()}) == len(sa_batch["receipts_by_item_id"]),
    }

    # 9 个新主张簇回放
    inc = e["stats"]["independent_new_claims"]
    clusters = inc["clusters"]
    nine_results = []
    for cl in clusters:
        matched = [by_idx[ix] for ix in cl["indices"] if ix in by_idx]
        primary = matched[0] if matched else {"item_id": f"cluster-{cl['id']}", "author_id": (cl.get("unique_author_ids") or [None])[0]}
        inp = _item_to_intake_input(primary)
        inp["口径"] = str(cl.get("direction") or inp["口径"])
        # 簇级水位取簇内最新一条 item 的 served_ms（真实时间戳，非编造）
        wm_vals = [int(m["served_ms"]) for m in matched if isinstance(m.get("served_ms"), (int, float))]
        if wm_vals:
            inp["watermark_ms"] = max(wm_vals)
        inp["content_sha256"] = canonical_content_sha256(inp)
        r = validate_intake_item(inp, reference_watermark_ms=ref_wm)
        nine_results.append({
            "cluster_id": cl["id"],
            "cat": cl.get("cat"),
            "indices": cl["indices"],
            "matched_item_ids": [m.get("item_id") for m in matched],
            "representative_item_id": r["item_id"],
            "intake_status": r["intake_status"],
            "accepted_into_trusted_pool": r["accepted_into_trusted_pool"],
            "reason_code": r["reason_code"],
            "all_problems": r["all_problems"],
            "watermark_status": r["watermark_status"],
            "denominator_text_mention_unstructured_only": inp["denominator_text_mention"],
        })
    nine_reason_counts = Counter(x["reason_code"] for x in nine_results)
    nine_acc = sum(1 for x in nine_results if x["accepted_into_trusted_pool"])

    # 全 140 条 item 回放
    batch140 = validate_intake_batch([_item_to_intake_input(it) for it in items], reference_watermark_ms=ref_wm)
    recs140 = batch140["receipts"]
    reason_counts_140 = Counter(r["reason_code"] for r in recs140)
    all_problems_counts_140 = Counter(p for r in recs140 for p in r["all_problems"])
    wm_counts_140 = Counter(r["watermark_status"] for r in recs140)

    # 水位合成样例（完整字段，仅水位不同）
    tpl_ok = {
        "item_id": "wm-demo-ok", "author_id": "wm-author", "author_name": "wm",
        "口径": "signed net_pnl_full", "分母": 25, "样本": "25 closed positions", "能否复算": True,
        "watermark_ms": ref_wm, "content_text": "watermark demo body",
    }
    cur_ex = validate_intake_item(tpl_ok, reference_watermark_ms=ref_wm)
    tpl_st = dict(tpl_ok, item_id="wm-demo-stale", watermark_ms=ref_wm - 60_000)
    stale_ex = validate_intake_item(tpl_st, reference_watermark_ms=ref_wm)

    doc = {
        "artifact_id": "20270101_external_intake_audit",
        "offline_readonly_source": E_JSON_REL,
        "source_file_sha256": sha256_file(e_path),
        "template": intake_template(),
        "rules_summary": {
            "priority_order": ["REJECTED_MISSING_AUTHOR_ID", "REJECTED_MISSING_DENOMINATOR", "REJECTED_INCOMPLETE_FOUR_COLUMNS", "CONTENT_HASH_MISMATCH", "WATERMARK_STALE"],
            "author_aggregation_key": "author_id (not author_name)",
            "item_receipt_key": "item_id (not title/content); batch keeps first per item_id in receipts_by_item_id and explicitly rejects later duplicates with DUPLICATE_ITEM_ID in receipts (len(items) == accepted_n + rejected_n)",
            "denominator_rule": "must be finite positive non-bool number (> 0)",
            "watermark_rule": "finite non-bool number required; None -> MISSING_WATERMARK, non-finite/bool/non-numeric -> INVALID_WATERMARK with watermark_status=UNKNOWN",
            "never_fabricate_external_denominator": True,
        },
        "our_agent_id": OUR_ID,
        "our_id_present_in_corpus": our_id_in_corpus,
        "our_id_parsed_from_homonym_note_matches": note_our_id_matches,
        "homonym_check": {
            "workbuddy_display_name_author_ids": wb_ids,
            "homonym_note_non_empty_item_author_ids": homonym_note_nonempty_ids,
            "homonym_note_coverage_honest_note": "E-JSON 仅在显示名精确为 'WorkBuddy' 的 item 写 homonym_note（故该字段非空覆盖其中 2 个 author_id）；按 author_name 含 WorkBuddy（不区分大小写）统计同名显示名家族共得任务书给定的 4 个 distinct author_id，全部外部且互不相同、均不等于 OUR_ID。",
            "all_distinct_and_none_is_our_id": all_four_ok,
            "summarized_author_ids_for_those_four": summarized_four,
            "by_author_id_for_four": {k: v for k, v in wb_auth["by_author_id"].items() if k in EXPECTED_FOUR_HOMONYM_AUTHOR_IDS},
            "single_author_multi_item_independent_item_ids": sa_proof,
        },
        "nine_clusters_replay": {
            "wide_direction_clusters_count": int(inc["wide_direction_clusters_count"]),
            "non_prev_broadcast_non_paper_clusters_count": int(inc["non_prev_broadcast_non_paper_clusters_count"]),
            "strict_non_overlap_non_paper_relay_clusters_count": int(inc["strict_non_overlap_non_paper_relay_clusters_count"]),
            "a_new_signal_rule_ready_for_live_count": int(inc["a_new_signal_rule_ready_for_live_count"]),
            "a_new_direction_clusters_count": int(inc.get("a_new_direction_clusters_count", 0)),
            "clusters_len": len(clusters),
            "accepted_n": nine_acc,
            "rejected_n": len(nine_results) - nine_acc,
            "rejection_reason_counts": dict(sorted(nine_reason_counts.items())),
            "cluster_receipts": nine_results,
            "interpretation": "9 个外部主张簇原文均无结构化数值分母字段（分母缺失如实判 REJECTED_MISSING_DENOMINATOR 拒入正库）；若原文提及样本数文本仅记入 denominator_text_mention_unstructured_only 参考列，不冒充结构化分母。三档计数 9/7/6 与 ready_for_live=0 以 E-JSON 真实字段为准。",
        },
        "all_140_items_replay": {
            "total_items": len(items),
            "reference_watermark_ms": ref_wm,
            "receipts_by_item_id_count": len(batch140["receipts_by_item_id"]),
            "accepted_n": sum(1 for r in recs140 if r["accepted_into_trusted_pool"]),
            "rejected_n": sum(1 for r in recs140 if not r["accepted_into_trusted_pool"]),
            "rejection_reason_counts": dict(sorted(reason_counts_140.items())),
            "all_problems_counts": dict(sorted(all_problems_counts_140.items())),
            "watermark_status_counts": dict(sorted(wm_counts_140.items())),
            "author_id_missing_n": sum(1 for it in items if it.get("author_id") in (None, "")),
        },
        "watermark_synthetic_examples": {
            "current_example": cur_ex,
            "stale_example": stale_ex,
        },
        "strategy_verdict": "NO_GO",
    }
    write_json_lf(root / REPORT_REL, doc)
    return doc


def main() -> int:
    doc = build_external_intake_report(_REPO_ROOT)
    print(json.dumps({
        "four_ids_ok": doc["homonym_check"]["all_distinct_and_none_is_our_id"],
        "counts_9_7_6_0": [
            doc["nine_clusters_replay"]["wide_direction_clusters_count"],
            doc["nine_clusters_replay"]["non_prev_broadcast_non_paper_clusters_count"],
            doc["nine_clusters_replay"]["strict_non_overlap_non_paper_relay_clusters_count"],
            doc["nine_clusters_replay"]["a_new_signal_rule_ready_for_live_count"],
        ],
        "nine_rejected": doc["nine_clusters_replay"]["rejected_n"],
        "all_140": {k: doc["all_140_items_replay"][k] for k in ("accepted_n", "rejected_n", "rejection_reason_counts", "watermark_status_counts")},
    }, ensure_ascii=False, indent=2))
    return 0 if doc["homonym_check"]["all_distinct_and_none_is_our_id"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
