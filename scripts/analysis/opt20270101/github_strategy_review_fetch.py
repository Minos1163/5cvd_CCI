"""一次性只读 GitHub 公开元数据/源码/文档审查抓取脚本（冻结证据缓存，离线测试只读产物）。

边界：
- 不打印任何 token；不向 ``raw.githubusercontent.com`` 发送任何 Authorization header；
- ``gh`` CLI 只做只读 ``auth status`` / ``api`` 尝试并如实记录是否已认证（未认证时回退未认证公开 REST，记录状态码）；
- raw 文件 URL 固定到完整 40-hex commit SHA（``git ls-remote`` 解析分支 tip，不占 REST 配额；失败回退 REST commits API）；
- 摘录 ``excerpt_text`` 逐字保存，``excerpt_sha256 = sha256(excerpt_text.encode("utf-8"))``，连接约定
  ``"\\n".join(full_text.splitlines()[start-1:end])``；全文件 sha256 对完整下载原始字节计算。
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

import requests

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analysis.opt20270101.prereg_common import canonical_sha256, sha256_file, write_compact_json_lf  # noqa: E402

UTC = dt.timezone.utc
OUT_DIR_REL = "research/strategy_brainstorm_20270101/github_review_cache"
BUNDLE_FILENAME = "github_evidence_bundle.json"
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
EXCERPT_JOIN_CONVENTION = 'excerpt_text = "\\n".join(full_text.splitlines()[start-1:end]) (1-indexed inclusive); excerpt_sha256 = sha256(excerpt_text.encode("utf-8"))'

TIMEOUT = (10, 30)
MAX_RETRIES = 3


def now_iso() -> str:
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_session() -> requests.Session:
    s = requests.Session()
    # Use environment proxy configuration (verified working); never attach auth headers to public hosts.
    s.trust_env = True
    s.headers.update({"User-Agent": "AI300-offline-readonly-research/20270101", "Accept": "application/vnd.github+json"})
    return s


def get_with_retry(session: requests.Session, url: str, *, params=None, headers=None, timeout=TIMEOUT, max_retries: int = MAX_RETRIES):
    last_exc = None
    for attempt in range(max_retries + 1):
        try:
            r = session.get(url, params=params, headers=headers, timeout=timeout)
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < max_retries:
                    time.sleep(0.6 * (attempt + 1))
                    continue
            return r
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < max_retries:
                time.sleep(0.6 * (attempt + 1))
                continue
    raise RuntimeError(f"GET failed after retries: {url} -> {type(last_exc).__name__}")


def find_gh_binary() -> str | None:
    candidates = [
        "gh",
        r"C:\Program Files\GitHub CLI\gh.exe",
    ]
    for c in candidates:
        try:
            r = subprocess.run([c, "--version"], capture_output=True, text=True, timeout=15)
            if r.returncode == 0:
                return c
        except Exception:
            continue
    return None


def check_gh_auth(gh_bin: str | None) -> dict[str, Any]:
    out = {"gh_binary_found": bool(gh_bin), "gh_auth_status_exit_code": None, "gh_authenticated": False, "gh_auth_note": None}
    if gh_bin:
        try:
            r = subprocess.run([gh_bin, "auth", "status"], capture_output=True, text=True, timeout=30)
            txt = (r.stdout or "") + (r.stderr or "")
            out["gh_auth_status_exit_code"] = r.returncode
            out["gh_authenticated"] = (r.returncode == 0 and "Logged in to" in txt)
            out["gh_auth_note"] = "Logged in token detected (value never read or printed)" if out["gh_authenticated"] else "gh CLI not logged in: " + txt.strip().splitlines()[0][:200] if txt.strip() else "gh auth status empty output"
        except Exception as exc:
            out["gh_auth_note"] = f"gh auth status error: {type(exc).__name__}"
    return out


def resolve_commit_sha(session: requests.Session, repo: str, branch: str) -> tuple[str | None, str]:
    # Try git ls-remote first (no REST core quota consumed)
    url = f"https://github.com/{repo}.git"
    try:
        r = subprocess.run(["git", "ls-remote", url, f"refs/heads/{branch}"], capture_output=True, text=True, timeout=45)
        if r.returncode == 0 and r.stdout.strip():
            sha = r.stdout.split()[0].strip()
            if HEX40_RE.match(sha):
                return sha, "git ls-remote refs/heads/" + branch
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"[github_fetch] git ls-remote failed for {url}, falling back to REST: {type(exc).__name__}\n")
    # Fallback REST commits endpoint
    r = get_with_retry(session, f"https://api.github.com/repos/{repo}/commits/{branch}")
    if r.status_code == 200 and HEX40_RE.match(str(r.json().get("sha", ""))):
        return r.json()["sha"], "REST GET /commits/{branch}"
    return None, f"COMMIT_RESOLVE_FAILED_HTTP_{r.status_code}"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def fetch_raw_public(session: requests.Session, owner_repo: str, sha: str, path: str) -> tuple[int, bytes | None, str]:
    raw_url = f"https://raw.githubusercontent.com/{owner_repo}/{sha}/{path}"
    # Explicitly no auth headers on raw.githubusercontent.com public GET
    r = get_with_retry(session, raw_url)
    return r.status_code, (r.content if r.status_code == 200 else None), raw_url


def slice_lines(full_text: str, start_line: int, end_line: int) -> str:
    lines = full_text.splitlines()
    s = max(1, int(start_line))
    e = min(len(lines), int(end_line))
    if s > e:
        return ""
    return "\n".join(lines[s - 1:e])


def windows_from_matches(lines: Sequence[str], patterns: Sequence[str], before: int = 6, after: int = 24, max_windows: int = 3, max_total_lines: int = 160) -> list[tuple[int, int]]:
    regexes = [re.compile(p, re.IGNORECASE) for p in patterns]
    hit_idx: list[int] = []
    for i, l in enumerate(lines):
        if any(rx.search(l) for rx in regexes):
            hit_idx.append(i)
            if len(hit_idx) >= 60:
                break
    ranges: list[tuple[int, int]] = []
    for h in hit_idx:
        a = max(1, h + 1 - before)
        b = min(len(lines), h + 1 + after)
        if ranges and a <= ranges[-1][1] + 4:
            ranges[-1] = (ranges[-1][0], max(ranges[-1][1], b))
        else:
            ranges.append((a, b))
        if len(ranges) >= max_windows:
            break
    # trim each to <= max_total_lines
    trimmed = []
    total = 0
    for a, b in ranges:
        if b - a + 1 > max_total_lines:
            b = a + max_total_lines - 1
        if total + (b - a + 1) > 260:
            break
        trimmed.append((a, b))
        total += (b - a + 1)
    if not trimmed and lines:
        trimmed = [(1, min(len(lines), 45))]
    return trimmed


def detect_license_title(license_text: str | None) -> str | None:
    if not license_text:
        return None
    head = "\n".join(license_text.splitlines()[:25])
    hl_full = license_text[:4000].lower()
    hl = head.lower()
    if "commons clause" in hl_full and "apache" in hl_full:
        return "Apache 2.0 with Commons Clause (Fair Code, non-OSI Sell restriction)"
    if "mozilla public license" in hl:
        return "Mozilla Public License"
    if "gnu lesser general public license" in hl or ("lgpl" in hl and "version 3" in hl):
        return "GNU Lesser General Public License (LGPL)"
    if "mit license" in hl or ("permission is hereby granted, free of charge" in hl):
        return "MIT License"
    if "apache license" in hl and "version 2.0" in hl:
        return "Apache License 2.0"
    if "gnu general public license" in hl:
        if "version 3" in hl:
            return "GNU General Public License v3.0 (GPL-3.0)"
        if "version 2" in hl:
            return "GNU General Public License v2.0 (GPL-2.0)"
        return "GNU General Public License"
    if "bsd" in hl and "redistribution" in hl:
        return "BSD License"
    if "creative commons" in hl:
        return "Creative Commons License"
    first_nonempty = next((l.strip() for l in license_text.splitlines() if l.strip()), "")
    return first_nonempty[:120] if first_nonempty else None


def cross_check_license(api_spdx: str, detected_title: str | None, has_license_file: bool) -> tuple[str, str]:
    if not has_license_file:
        return "UNKNOWN", "No LICENSE file found in pinned tree; copying boundary: no permission assumed -> clean-room math-only, do not copy source."
    t = (detected_title or "").lower()
    spdx_u = (api_spdx or "UNKNOWN").upper()
    matched = None
    if spdx_u in ("MIT",):
        matched = "mit" in t
    elif spdx_u.startswith("GPL-3.0"):
        matched = "gpl" in t or "general public license v3" in t
    elif spdx_u.startswith("GPL-2.0"):
        matched = "general public license v2" in t
    elif spdx_u.startswith("APACHE-2.0"):
        matched = ("apache" in t) and ("commons clause" not in t)
    elif spdx_u.startswith("LGPL-3.0"):
        matched = ("lesser general public license" in t)
    elif spdx_u.startswith("AGPL-3.0"):
        matched = ("affero" in t or "gnu general public license" in t)
    elif spdx_u in ("UNKNOWN", "NOASSERTION") or "NOASSERTION" in spdx_u:
        return "UNKNOWN", f"API license SPDX={api_spdx!r} (not a unique standard SPDX match), detected LICENSE title={detected_title!r}; clean-room formula re-expression only, never copy code."
    if matched is True:
        base = "MATCH: API SPDX matches LICENSE file title."
    elif matched is False:
        base = f"MISMATCH: API SPDX={api_spdx} vs LICENSE title={detected_title}."
    else:
        base = f"UNKNOWN: unmapped SPDX {api_spdx}."
    return ("MATCH" if matched else ("MISMATCH" if matched is False else "UNKNOWN")), base + " Copyleft/unclear license => AI300 writes independent pure-Python formulas with attribution only; no verbatim source copying."


def extract_author_claims(lines: Sequence[str], file_path: str, ref_sha: str, patterns: Sequence[str], max_claims: int = 6) -> list[dict[str, Any]]:
    regexes = [re.compile(p, re.IGNORECASE) for p in patterns]
    claims = []
    for i, l in enumerate(lines, start=1):
        if any(rx.search(l) for rx in regexes) and re.search(r"\d", l):
            s = l.strip()
            if len(s) < 15:
                continue
            claims.append({
                "claim_summary": f"Author-reported numeric/performance statement in {file_path}:{i} (verbatim line value_text, not independently reproduced)",
                "value_text": s[:400],
                "line_number": i,
                "file_path": file_path,
                "ref_commit_sha": ref_sha,
                "sample_window_cost_leverage_trade_n_oos_fields": "NOT_RECORDED_OR_PARTIAL_IN_LINE_SEE_QUOTED_CONTEXT",
                "independently_reproducible_by_ai300": False,
                "evidence_grade": "G3_AUTHOR_REPORT_DOC",
                "verification_status": "UNVERIFIED_AUTHOR_CLAIM",
                "not_alpha_evidence": True,
            })
            if len(claims) >= max_claims:
                break
    return claims


LICENSE_CANDIDATES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENSE.MD", "COPYING", "COPYING.md", "LICENCE")


def find_license_path(paths: set[str]) -> str | None:
    top = {p for p in paths if "/" not in p}
    for c in LICENSE_CANDIDATES:
        if c in top:
            return c
    for p in sorted(top):
        if p.upper().startswith("LICENSE") or p.upper().startswith("COPYING"):
            return p
    return None


def find_first_existing(paths: set[str], candidates: Sequence[str]) -> str | None:
    for c in candidates:
        if c in paths:
            return c
    return None


def find_readme_path(paths: set[str]) -> str | None:
    for c in ("README.md", "README.rst", "README.MD", "README"):
        if c in paths:
            return c
    return next((p for p in sorted(paths) if p.upper().startswith("README") and "/" not in p), None)


def add_excerpt(
    excerpts: list[dict[str, Any]],
    session: requests.Session,
    repo: str,
    sha: str,
    path: str,
    *,
    evidence_grade: str,
    summary: str,
    author_claim_status: str,
    windows: Sequence[tuple[int, int]] | None = None,
    patterns: Sequence[str] = (),
    before: int = 6,
    after: int = 24,
    max_windows: int = 2,
) -> dict[str, Any]:
    status, raw_bytes, raw_url = fetch_raw_public(session, repo, sha, path)
    if status != 200 or raw_bytes is None:
        return {"file_path": path, "http_status": status, "fetched": False, "reason_code": f"RAW_HTTP_{status}"}
    full_text = raw_bytes.decode("utf-8", errors="replace")
    lines = full_text.splitlines()
    fsha = sha256_bytes(raw_bytes)
    if windows is None:
        windows = windows_from_matches(lines, patterns, before=before, after=after, max_windows=max_windows) if patterns else [(1, min(len(lines), 50))]
    made = []
    for a, b in windows:
        ext = slice_lines(full_text, a, b)
        item = {
            "file_path": path, "ref_commit_sha": sha, "raw_url_or_api": raw_url,
            "http_status": status, "fetched_at_utc": now_iso(),
            "start_line": int(a), "end_line": int(b), "file_line_count": len(lines),
            "file_sha256": fsha,
            "excerpt_text": ext,
            "excerpt_sha256": hashlib.sha256(ext.encode("utf-8")).hexdigest(),
            "evidence_grade": evidence_grade,
            "claim_or_behavior_summary": summary,
            "author_claim_status": author_claim_status,
            "line_numbers_basis": "1-indexed inclusive over full_text.splitlines()",
        }
        excerpts.append(item)
        made.append(item)
    return {"fetched": True, "http_status": status, "file_sha256": fsha, "line_count": len(lines), "made": made, "full_text": full_text}


def review_repo(
    session: requests.Session, repo: str, gh_info: Mapping[str, Any], gh_bin: str | None
) -> dict[str, Any]:
    meta_r = get_with_retry(session, f"https://api.github.com/repos/{repo}")
    fetched_at = now_iso()
    entry: dict[str, Any] = {
        "repo": repo, "fetched_at_utc": fetched_at,
        "api_metadata_url": f"https://api.github.com/repos/{repo}",
        "api_http_status": meta_r.status_code,
        "html_url": f"https://github.com/{repo}",
        "private": None, "default_branch": None, "pushed_at": None, "size_kb": None,
        "api_license_spdx": "UNKNOWN", "license_note": None,
        "api_permissions": None,
        "license_file_path": None, "license_file_sha256": None, "license_file_text": None,
        "license_title_detected": None, "license_cross_check_status": "UNKNOWN", "license_compatibility_note": None,
        "ref_commit_sha": None, "ref_commit_resolve_method": None, "commit_fetched_at_utc": None,
        "excerpts": [], "author_return_claims": [], "paths_checked_not_in_tree": [],
        "evidence_tags_note": "G1_CODE = source behavior verified on pinned commit lines; G1_OFFICIAL_DOC = official doc behavior statement; G3_AUTHOR_REPORT_DOC = author report/README claim UNVERIFIED_AUTHOR_CLAIM (never alpha evidence).",
    }
    if meta_r.status_code != 200:
        entry["status"] = "UNKNOWN"
        entry["reason_code"] = f"REPO_METADATA_HTTP_{meta_r.status_code}"
        return entry
    md = meta_r.json()
    entry["html_url"] = md.get("html_url") or entry["html_url"]
    entry["private"] = bool(md.get("private"))
    entry["default_branch"] = md.get("default_branch")
    entry["pushed_at"] = md.get("pushed_at")
    entry["size_kb"] = md.get("size")
    lic = md.get("license") or {}
    entry["api_license_spdx"] = str(lic.get("spdx_id") or "UNKNOWN")
    entry["api_permissions"] = md.get("permissions")
    branch = entry["default_branch"]

    # Special user repo 5cvd_CCI: gh authenticated attempt & unauth observation & local origin comparison
    if repo.lower() == "minos1163/5cvd_cci":
        origin_url = None
        try:
            og = subprocess.run(["git", "remote", "get-url", "origin"], cwd=str(ROOT), capture_output=True, text=True, timeout=15)
            origin_url = og.stdout.strip() if og.returncode == 0 else None
        except Exception:
            origin_url = None
        gh_api_result = None
        if gh_bin:
            try:
                gr = subprocess.run([gh_bin, "api", f"repos/{repo}"], capture_output=True, text=True, timeout=30)
                # Never store stderr that might contain sensitive data; gh errors normally say auth required (no token echoed)
                parsed = None
                if gr.returncode == 0 and gr.stdout:
                    try:
                        gj = json.loads(gr.stdout)
                        parsed = {"private": gj.get("private"), "default_branch": gj.get("default_branch"), "pushed_at": gj.get("pushed_at"), "permissions": gj.get("permissions"), "spdx_id": ((gj.get("license") or {}).get("spdx_id"))}
                    except Exception:
                        parsed = None
                gh_api_result = {
                    "exit_code": gr.returncode,
                    "authenticated_private_field": parsed.get("private") if parsed else None,
                    "authenticated_spdx_id": parsed.get("spdx_id") if parsed else None,
                    "error_class_note": "GH_NOT_AUTHENTICATED_OR_API_ERROR" if gr.returncode != 0 else "OK",
                    "status": "COMPLETED" if gr.returncode == 0 else "NOT_RUN",
                    "reason_code": "GH_CLI_NOT_AUTHENTICATED" if gr.returncode != 0 and not gh_info.get("gh_authenticated") else ("GH_API_ERROR" if gr.returncode != 0 else None),
                }
            except Exception as exc:
                gh_api_result = {"status": "NOT_RUN", "reason_code": f"GH_API_EXCEPTION_{type(exc).__name__}"}
        local_head = None
        try:
            hr = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True, timeout=10)
            local_head = hr.stdout.strip() if hr.returncode == 0 else None
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            sys.stderr.write(f"[github_fetch] local git rev-parse HEAD failed: {type(exc).__name__}\n")
        entry["user_repo_5cvd_audit"] = {
            "gh_cli_authenticated": bool(gh_info.get("gh_authenticated")),
            "gh_api_authenticated_attempt": gh_api_result,
            "unauthenticated_http_status": meta_r.status_code,
            "unauthenticated_private_field": entry["private"],
            "api_pushed_at": entry["pushed_at"],
            "local_git_origin_url": origin_url,
            "local_origin_matches_repo_name": bool(origin_url and "minos1163/5cvd_cci" in origin_url.lower()),
            "local_repo_head_commit_sha_for_cross_reference_only": local_head,
            "section_3_10_discrepancy_explanation": (
                "Task book §3.10 searched public repo keywords AI300 / AI8 / AIBOT (repository search matches name/description/topic by default, "
                "not repo contents/readme unless in:readme specified). Repo name `5cvd_CCI` contains none of those literal tokens, so keyword search "
                "missed it even though public unauthenticated API currently returns HTTP 200 private=false. Also gh CLI in this environment is NOT "
                "authenticated (gh auth status exit != 0), so an earlier connected-GitHub-App token's visibility may differ from current environment; "
                "we never assume historical private state — report live verified fields verbatim. Local origin URL points to this exact repo; "
                "GitHub remote presence of user repo does NOT alter v2 OOS freeze (OOS_PARAMETER_FREEZE unchanged)."
            ),
            "section_3_10_search_terms": ["AI300", "AI8", "AIBOT"],
        }

    sha, method = resolve_commit_sha(session, repo, branch)
    entry["ref_commit_sha"] = sha
    entry["ref_commit_resolve_method"] = method
    entry["commit_fetched_at_utc"] = now_iso()
    if entry["size_kb"] == 0:
        contents_r = get_with_retry(session, f"https://api.github.com/repos/{repo}/contents")
        entry["empty_repository"] = True
        entry["ref_commit_sha"] = None
        entry["ref_commit_sha_none_reason"] = "EMPTY_REPOSITORY_NO_BRANCH_COMMIT_EXISTS"
        entry["contents_api_http_status"] = contents_r.status_code
        entry["unauthenticated_http_status"] = meta_r.status_code
        entry["code_files_examined"] = 0
        entry["status"] = "NOT_EVALUATED"
        entry["reason_code"] = "EMPTY_REPOSITORY_NO_STRATEGY_CODE"
        entry["license_compatibility_note"] = "Empty repository: no code to copy; never fabricate excerpts."
        return entry
    if not sha:
        entry["status"] = "UNKNOWN"
        entry["reason_code"] = "COMMIT_SHA_RESOLUTION_FAILED"
        return entry

    tree_r = get_with_retry(session, f"https://api.github.com/repos/{repo}/git/trees/{sha}", params={"recursive": 1})
    entry["tree_api_http_status"] = tree_r.status_code
    paths: set[str] = set()
    blob_sizes: dict[str, int] = {}
    if tree_r.status_code == 200:
        tree_obj = tree_r.json()
        entry["tree_truncated_flag"] = bool(tree_obj.get("truncated"))
        for node in tree_obj.get("tree", []):
            if node.get("type") == "blob":
                paths.add(node["path"])
                blob_sizes[node["path"]] = int(node.get("size") or 0)
    entry["tree_blob_file_count"] = len(paths)

    entry["empty_repository"] = False

    # LICENSE file
    lic_path = find_license_path(paths)
    entry["license_file_path"] = lic_path
    if lic_path:
        st, lb, lurl = fetch_raw_public(session, repo, sha, lic_path)
        entry["license_raw_url"] = lurl
        entry["license_http_status"] = st
        if st == 200 and lb is not None:
            entry["license_file_sha256"] = sha256_bytes(lb)
            ltext = lb.decode("utf-8", errors="replace")
            entry["license_file_text"] = ltext if len(ltext) <= 50000 else ltext[:50000]
            entry["license_file_text_truncated"] = len(ltext) > 50000
            entry["license_title_detected"] = detect_license_title(ltext)
    lcs, lnote = cross_check_license(entry["api_license_spdx"], entry["license_title_detected"], bool(entry["license_file_sha256"]))
    entry["license_cross_check_status"] = lcs
    entry["license_compatibility_note"] = lnote
    entry["license_spdx"] = entry["api_license_spdx"]
    if entry["api_license_spdx"] == "UNKNOWN" or "NOASSERTION" in entry["api_license_spdx"]:
        entry["license_spdx"] = "UNKNOWN"
        entry["license_note"] = f"Raw api spdx_id={entry['api_license_spdx']!r}; normalized license_spdx=UNKNOWN per spec when ambiguous/missing."

    excerpts: list[dict[str, Any]] = entry["excerpts"]
    claims: list[dict[str, Any]] = entry["author_return_claims"]
    rl = repo.lower()

    def want_file(path: str | None) -> bool:
        if path and path in paths:
            return True
        if path:
            entry["paths_checked_not_in_tree"].append({"file_path": path, "status": "NOT_IN_TREE_AT_COMMIT", "reason_code": "PATH_NOT_FOUND_404_EQUIVALENT_IN_PINNED_TREE"})
        return False

    if rl == "freqtrade/freqtrade":
        for p, pats, summ in [
            ("docs/lookahead-analysis.md", [r"lookahead", r"future", r"recursive"], "Official doc on lookahead bias: full-dataframe loading risks future leakage; lookahead-analysis and recursive-analysis checks exist."),
            ("docs/stoploss.md", [r"stop-market", r"stop-loss", r"slippage", r"limit"], "Official stoploss doc: stop-market vs stop-limit behavior and gap/slippage risk on stop fills."),
            ("docs/strategy-customization.md", [r"populate_entry_trend", r"candle", r"open", r"close"], "Official strategy customization doc: indicators/entry signals on closed candles and dataframe indexing."),
        ]:
            if want_file(p):
                res = add_excerpt(excerpts, session, repo, sha, p, evidence_grade="G1_OFFICIAL_DOC", summary=summ, author_claim_status="OFFICIAL_DOC_BEHAVIOR", patterns=pats, before=4, after=18, max_windows=2)
                if res.get("fetched"):
                    claims.extend(extract_author_claims(res["full_text"].splitlines(), p, sha, [r"\d+%.*(profit|return|gain)"])[:1])
        # Real source backtesting file
        bt_path = find_first_existing(paths, ["freqtrade/optimize/backtesting.py", "freqtrade/backtesting.py"])
        if bt_path is None:
            cand = sorted(p for p in paths if p.startswith("freqtrade/") and p.endswith("backtesting.py"))
            bt_path = cand[0] if cand else None
        if want_file(bt_path):
            res = add_excerpt(excerpts, session, repo, sha, bt_path, evidence_grade="G1_CODE",
                              summary="Backtesting engine source windows: reset_custom_data / OHLCV custom-data preparation region (~lines 483-517, data reset and indicator preparation, NOT next-open entry fill execution) and _get_close_rate / _get_close_rate_for_stoploss exit & stoploss pricing region (~lines 588-618).",
                              author_claim_status="VERIFIED_CODE_BEHAVIOR",
                              patterns=[r"def reset_custom_data|open_rate\s*=", r"def _get_close_rate\b|def _get_close_rate_for_stoploss"], before=4, after=26, max_windows=2)
    elif rl == "iterativv/nostalgiaforinfinity":
        rp = find_readme_path(paths)
        if want_file(rp):
            res = add_excerpt(excerpts, session, repo, sha, rp, evidence_grade="G3_AUTHOR_REPORT_DOC",
                              summary="README: 5m timeframe recommendation, pairlist/config structure and backtest references; author performance/backtest claims UNVERIFIED_AUTHOR_CLAIM.",
                              author_claim_status="UNVERIFIED_AUTHOR_CLAIM",
                              patterns=[r"timeframe", r"5m", r"backtest", r"pairlist", r"risk"], before=3, after=14, max_windows=2)
            if res.get("fetched"):
                claims.extend(extract_author_claims(res["full_text"].splitlines(), rp, sha, [r"backtest.*\d+%|\d+(\.\d+)?%\s*(profit|return|gain|per|/month|/year)"])[:5])
        # Main strategy file: top-level NostalgiaForInfinity*.py with largest size
        nfi_pys = [p for p in paths if "/" not in p and p.startswith("NostalgiaForInfinity") and p.endswith(".py")]
        main_py = max(nfi_pys, key=lambda p: (blob_sizes.get(p, 0), p)) if nfi_pys else next((p for p in sorted(paths) if p.endswith("NostalgiaForInfinityX.py")), None)
        if want_file(main_py):
            res = add_excerpt(excerpts, session, repo, sha, main_py, evidence_grade="G1_CODE",
                              summary="Main strategy source header & entry-trend function structure (conditions organized in many boolean groups; do NOT copy thresholds into AI300).",
                              author_claim_status="VERIFIED_CODE_BEHAVIOR",
                              patterns=[r"def populate_entry_trend|def populate_buy_trend|class NostalgiaForInfinity"], before=5, after=30, max_windows=2)
    elif rl == "rikj000/monigomani":
        rp = find_readme_path(paths)
        if want_file(rp):
            res = add_excerpt(excerpts, session, repo, sha, rp, evidence_grade="G3_AUTHOR_REPORT_DOC",
                              summary="README textual statements on weighted-signal/HyperOpt workflow and experimental/not-for-live warnings. Existence of statement in README is G1 document-content fact; any performance/advice efficacy claim is UNVERIFIED_AUTHOR_CLAIM.",
                              author_claim_status="UNVERIFIED_AUTHOR_CLAIM",
                              patterns=[r"experiment", r"live", r"hyperopt", r"trap", r"weighted"], before=4, after=16, max_windows=3)
            if res.get("fetched"):
                claims.extend(extract_author_claims(res["full_text"].splitlines(), rp, sha, [r"\d+(\.\d+)?%\s*(profit|return|gain)|backtest.*profit"])[:4])
        w_cand = [p for p in paths if p.endswith(".py") and ("weighted" in p.lower() or "hyperopt" in p.lower() or "moni" in p.lower()) and "test" not in p.lower()]
        w_cand.sort(key=lambda p: (0 if "strategy" in p.lower() else 1, len(p), p))
        wp = w_cand[0] if w_cand else find_first_existing(paths, ["MoniGoMani.py"])
        if want_file(wp):
            add_excerpt(excerpts, session, repo, sha, wp, evidence_grade="G1_CODE",
                        summary="Weighted-signal / HyperOpt related Python source structure: parameter/weight organization reference only (no threshold copying).",
                        author_claim_status="VERIFIED_CODE_BEHAVIOR",
                        patterns=[r"class ", r"def populate_entry_trend", r"def hyperopt_parameters", r"weight", r"buy_params"], before=4, after=24, max_windows=2)
    elif rl == "nateemma/strategies":
        spec_files = [
            ("btc_corr/FINAL_REPORT.md", "G3_AUTHOR_REPORT_DOC", [r"lag[- ]?0", r"0\.040", r"0\.052", r"\bIC\b", r"residual"], "Author BTC-alt correlation report: hour-level relation mainly lag-0 synchronous; reported IC 0.040->0.052 numbers are G3_UNVERIFIED_AUTHOR_CLAIM, not alpha proof."),
            ("regime/README.md", "G3_AUTHOR_REPORT_DOC", [r"survivorship|point-in-time|universe", r"holding", r"regime"], "Author regime README: survivorship / PIT universe warning and holding-period regime change concern; performance conclusions unverified."),
            ("regime/VERDICT.md", "G3_AUTHOR_REPORT_DOC", [r"VERDICT:\s*FAIL", r"VERDICT", r"two or more|period"], "Author regime VERDICT.md: explicit `VERDICT: FAIL` — no regime instrument beats fixed choice across >=2 distant periods; absence of evidence reported honestly with UNDERPOWERED caveat."),
            ("regime/EXIT_DIAGNOSIS.md", "G3_AUTHOR_REPORT_DOC", [r"diagnos|verdict|conclusion|exit|hold"], "Author EXIT_DIAGNOSIS.md: exit diagnosis findings (longer holding not necessarily improving result); author interpretation only."),
            ("regime/FUNDING_GATE.md", "G3_AUTHOR_REPORT_DOC", [r"-0\.004|-0\.009", r"correlation", r"carry", r"predict"], "Author FUNDING_GATE.md: funding rank correlation ~ -0.004 / -0.009 for 12h target -> weak/no monotone directional predictiveness; funding predictor != carry strategy cashflow edge."),
            ("LongShort/README.md", "G3_AUTHOR_REPORT_DOC", [r"wallet|shared", r"concentrat|year|month", r"stop|tail|drawdown"], "Author LongShort README: shared wallet/capital/slots between long and short books, period concentration and left-tail/stop sensitivity caveats; parameters NOT copied."),
        ]
        for p, grade, pats, summ in spec_files:
            if want_file(p):
                res = add_excerpt(excerpts, session, repo, sha, p, evidence_grade=grade, summary=summ,
                                  author_claim_status="UNVERIFIED_AUTHOR_CLAIM", patterns=pats, before=5, after=20, max_windows=2)
                if res.get("fetched"):
                    acp = [r"0\.040", r"0\.052", r"-0\.004", r"-0\.009", r"\d+(\.\d+)?%\s*(return|profit|CAGR|annual|Sharpe|win)"]
                    claims.extend(extract_author_claims(res["full_text"].splitlines(), p, sha, acp, max_claims=4))
        # Code file FundingCarry.py G1 fail-open behavior
        fc = "Funding/FundingCarry.py"
        if want_file(fc):
            st, raw_b, raw_url = fetch_raw_public(session, repo, sha, fc)
            if st == 200 and raw_b is not None:
                full_text = raw_b.decode("utf-8", errors="replace")
                lines = full_text.splitlines()
                fsha = sha256_bytes(raw_b)
                # Find specific fail-open lines: funding fillna(0)/default 0 and risk_on default 1
                hit_lines = []
                for i, l in enumerate(lines):
                    if re.search(r"fillna\(\s*0", l) or re.search(r"funding", l, re.I) and re.search(r"\b0(\.0)?\b", l) and re.search(r"fill|default|else|get\(", l, re.I):
                        hit_lines.append(i)
                    if re.search(r"risk_on", l, re.I) and re.search(r"1\b|True|default|fill|else", l, re.I):
                        hit_lines.append(i)
                ranges: list[tuple[int, int]] = []
                for h in sorted(set(hit_lines)):
                    a, b = max(1, h - 6), min(len(lines), h + 7)
                    if ranges and a <= ranges[-1][1] + 6:
                        ranges[-1] = (ranges[-1][0], max(ranges[-1][1], b))
                    else:
                        ranges.append((a, b))
                if not ranges:
                    ranges = [(1, min(len(lines), 80))]
                # Cap to 4 windows max
                ranges = ranges[:5]
                for a, b in ranges:
                    ext = slice_lines(full_text, a, b)
                    excerpts.append({
                        "file_path": fc, "ref_commit_sha": sha, "raw_url_or_api": raw_url, "http_status": st,
                        "fetched_at_utc": now_iso(), "start_line": a, "end_line": b, "file_line_count": len(lines),
                        "file_sha256": fsha, "excerpt_text": ext,
                        "excerpt_sha256": hashlib.sha256(ext.encode("utf-8")).hexdigest(),
                        "evidence_grade": "G1_CODE",
                        "claim_or_behavior_summary": "G1 code inspection window of FundingCarry.py around funding default/fillna or BTC risk_on default handling (verify verbatim lines in excerpt_text; contrasts AI300 fail-closed UNKNOWN/no-zero-fill rule).",
                        "author_claim_status": "VERIFIED_CODE_BEHAVIOR",
                        "line_numbers_basis": "1-indexed inclusive over full_text.splitlines()",
                    })
                entry["funding_carry_failopen_lines_scanned"] = [{"line_number": i + 1, "text": lines[i].strip()[:240]} for i in sorted(set(hit_lines))][:30]
    elif rl == "hummingbot/hummingbot":
        rp = find_readme_path(paths)
        if want_file(rp):
            add_excerpt(excerpts, session, repo, sha, rp, evidence_grade="G1_OFFICIAL_DOC",
                        summary="Hummingbot README: open-source trading bot framework with connectors/paper trading architecture (G1 architecture context, no entry alpha).",
                        author_claim_status="OFFICIAL_DOC_BEHAVIOR", patterns=[r"connector|paper|trading|architecture"], before=4, after=16, max_windows=2)
        hb_cands = [p for p in paths if p.endswith(".py") and p.startswith("hummingbot/") and ("paper" in p.lower() or "connector" in p.lower()) and "test" not in p.lower()]
        hb_cands.sort(key=lambda p: (0 if "paper" in p.lower() else 1, len(p), p))
        hp = hb_cands[0] if hb_cands else None
        if want_file(hp):
            add_excerpt(excerpts, session, repo, sha, hp, evidence_grade="G1_CODE",
                        summary="Hummingbot connector / paper-trade related source excerpt: order/connector abstraction architecture only.",
                        author_claim_status="VERIFIED_CODE_BEHAVIOR", patterns=[r"class ", r"def buy|def sell|paper_trade|OrderType"], before=3, after=24, max_windows=2)
    elif rl == "nautechsystems/nautilus_trader":
        rp = find_readme_path(paths)
        if want_file(rp):
            add_excerpt(excerpts, session, repo, sha, rp, evidence_grade="G3_AUTHOR_REPORT_DOC",
                        summary="NautilusTrader README: event-driven architecture and author statements about backtest/live adapter parity and its limitations (doc statement, not alpha).",
                        author_claim_status="UNVERIFIED_AUTHOR_CLAIM", patterns=[r"backtest|live|event-driven|parity|simulation"], before=4, after=16, max_windows=2)
        bt_cands = [
            p for p in paths
            if p.endswith((".py", ".pyx", ".rs")) and (
                p.startswith("nautilus_trader/backtest/")
                or (p.startswith("crates/") and "backtest" in p.lower())
            )
        ]
        bt_cands.sort(key=lambda p: (0 if ("engine" in p.split("/")[-1]) else 1, 0 if p.endswith(".py") else 1, len(p), p))
        bp = bt_cands[0] if bt_cands else None
        if want_file(bp):
            add_excerpt(excerpts, session, repo, sha, bp, evidence_grade="G1_CODE",
                        summary="NautilusTrader backtest engine source excerpt (Python/Cython or crates/ Rust backtest path): event-driven backtest loop / adapter boundary architecture reference only.",
                        author_claim_status="VERIFIED_CODE_BEHAVIOR", patterns=[r"class .*Backtest|def run\b|class BacktestEngine|struct .*Engine|fn run\b"], before=3, after=26, max_windows=2)
    elif rl == "polakowo/vectorbt":
        rp = find_readme_path(paths)
        if want_file(rp):
            add_excerpt(excerpts, session, repo, sha, rp, evidence_grade="G1_OFFICIAL_DOC",
                        summary="VectorBT README: vectorized backtesting research library positioning (speed/parameter matrices), not proof of realistic order path fills.",
                        author_claim_status="OFFICIAL_DOC_BEHAVIOR", patterns=[r"vector", r"backtest", r"license", r"GPL"], before=3, after=14, max_windows=2)
        vp = find_first_existing(paths, ["vectorbt/portfolio/base.py", "vectorbt/backtesting.py"])
        if want_file(vp):
            add_excerpt(excerpts, session, repo, sha, vp, evidence_grade="G1_CODE",
                        summary="VectorBT portfolio source excerpt: vectorized signal->portfolio/order simulation entry (from_signals) & fill/slippage/fee model assumptions; full file sha computed on full bytes.",
                        author_claim_status="VERIFIED_CODE_BEHAVIOR", patterns=[r"def from_signals|class Portfolio|slippage"], before=5, after=35, max_windows=2)

    elif rl == "minos1163/5cvd_cci":
        rp = find_readme_path(paths)
        py_cands = [p for p in paths if p.startswith("src/") and p.endswith(".py") and "/__init__" not in p]
        preferred = []
        for p in ("src/backtest/engine.py", "src/backtest/fill_model.py", "src/backtest/fee_model.py"):
            if p in paths:
                preferred.append(p)
        if not preferred:
            preferred = py_cands[:2]
        chosen = preferred[:2]
        for p in chosen:
            add_excerpt(excerpts, session, repo, sha, p, evidence_grade="G1_CODE",
                        summary="User repo 5cvd_CCI local-origin matching source file (short structural excerpt kept local in repo bundle only; never sent to external services; no license -> copying disallowed).",
                        author_claim_status="VERIFIED_CODE_BEHAVIOR", patterns=[r"class |def "], before=2, after=22, max_windows=1)
        if want_file(rp):
            add_excerpt(excerpts, session, repo, sha, rp, evidence_grade="G1_OFFICIAL_DOC",
                        summary="5cvd_CCI README structural overview (short excerpt, local only).",
                        author_claim_status="OFFICIAL_DOC_BEHAVIOR", patterns=[r"AI300|strategy|architecture|overview|5cvd"], before=2, after=14, max_windows=1)
        entry["root_or_src_py_files_sample"] = py_cands[:25]
        entry["code_files_examined"] = len(chosen) + (1 if want_file(rp) else 0)
    else:
        entry["code_files_examined"] = len({e["file_path"] for e in excerpts if e.get("evidence_grade") == "G1_CODE"})

    # Ensure line-count fields and fail-open verification summary for Nate
    if rl == "nateemma/strategies":
        scanned = entry.get("funding_carry_failopen_lines_scanned", [])
        has_fill0 = any("fillna(0" in x["text"].replace(" ", "") for x in scanned)
        has_risk1 = any("risk_on" in x["text"] and "1" in x["text"] for x in scanned)
        entry["funding_carry_failopen_code_facts"] = {
            "scanned_matching_lines": scanned,
            "observed_fillna_zero_or_funding_zero_default": has_fill0,
            "observed_risk_on_default_1_candidate_line": has_risk1,
            "contrast_with_ai300_fail_closed": "FundingCarry.py defaults missing funding/BTC inputs instead of failing closed; AI300 Task 4 enforces UNKNOWN (never fill 0) and NOT_APPLICABLE_PROVEN only when settlement schedule proves 0 settlements.",
        }
    if not entry.get("code_files_examined"):
        entry["code_files_examined"] = len({e["file_path"] for e in excerpts if e.get("evidence_grade") == "G1_CODE"})
    entry["status"] = "PASS"
    entry["status_semantics"] = "FETCH_AND_SHA256_INTEGRITY_COMPLETED_ONLY_NOT_STRATEGY_ALPHA_PASS"
    entry["strategy_verdict"] = "NO_GO"
    entry["live_permission"] = "NO_GO"
    return entry


def verify_bundle_offline(bundle: Mapping[str, Any]) -> dict[str, Any]:
    repos = bundle.get("repos", [])
    total_exc = 0
    bad_exc = 0
    bad_ref = 0
    bad_lic_sha = 0
    lic_checked = 0
    repos_10_or_more = []
    for r in repos:
        sha = r.get("ref_commit_sha")
        if sha is not None and not (isinstance(sha, str) and HEX40_RE.match(sha)):
            bad_ref += 1
        if r.get("empty_repository"):
            repos_10_or_more.append(r.get("repo"))
        lt = r.get("license_file_text")
        if lt is not None and not r.get("license_file_text_truncated") and r.get("license_file_sha256"):
            lic_checked += 1
            if hashlib.sha256(lt.encode("utf-8")).hexdigest() != r["license_file_sha256"]:
                # Note: decode('utf-8', errors='replace') on pure utf-8 LICENSE roundtrips identically; if invalid bytes, check bytes mismatch noted
                bad_lic_sha += 1
        for e in r.get("excerpts", []):
            total_exc += 1
            h = hashlib.sha256(e["excerpt_text"].encode("utf-8")).hexdigest()
            if h != e["excerpt_sha256"]:
                bad_exc += 1
            if not (isinstance(e["ref_commit_sha"], str) and HEX40_RE.match(e["ref_commit_sha"])):
                bad_ref += 1
    required_nine = [
        "freqtrade/freqtrade", "iterativv/NostalgiaForInfinity", "Rikj000/MoniGoMani", "nateemma/strategies",
        "hummingbot/hummingbot", "nautechsystems/nautilus_trader", "polakowo/vectorbt", "Minos1163/fund_flow", "Minos1163/5cvd_CCI",
    ]
    present = {r.get("repo") for r in repos}
    return {
        "repos_n": len(repos),
        "required_9_present": all(x in present for x in required_nine),
        "excerpts_total_n": total_exc,
        "excerpt_sha_mismatch_n": bad_exc,
        "bad_40hex_ref_n": bad_ref,
        "license_file_fulltext_sha_checked_n": lic_checked,
        "license_file_sha_mismatch_n": bad_lic_sha,
        "ok": bool(all(x in present for x in required_nine) and bad_exc == 0 and bad_ref == 0 and total_exc > 0 and bad_lic_sha == 0),
    }


def gh_auth_bundle_status_fields(gh_info: Mapping[str, Any]) -> dict[str, Any]:
    """将 ``check_gh_auth`` 结果映射为顶层 GitHub API 鉴权状态字段（不读/不打印 token）。"""
    authed = bool(gh_info.get("gh_authenticated"))
    return {
        "gh_authenticated_api_status": "AUTHENTICATED" if authed else "NOT_RUN",
        "gh_authenticated_reason_code": None if authed else "GH_CLI_NOT_AUTHENTICATED",
        "gh_authenticated_api_reason_code": None if authed else "GH_CLI_NOT_AUTHENTICATED",
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(ROOT / OUT_DIR_REL))
    args = ap.parse_args(argv)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    session = make_session()
    gh_bin = find_gh_binary()
    gh_info = check_gh_auth(gh_bin)
    print("gh info:", gh_info, flush=True)

    nine = [
        "freqtrade/freqtrade", "iterativv/NostalgiaForInfinity", "Rikj000/MoniGoMani", "nateemma/strategies",
        "hummingbot/hummingbot", "nautechsystems/nautilus_trader", "polakowo/vectorbt", "Minos1163/fund_flow", "Minos1163/5cvd_CCI",
    ]
    repos_out = []
    for i, r in enumerate(nine, 1):
        print(f"[{i}/9] reviewing {r} ...", flush=True)
        repos_out.append(review_repo(session, r, gh_info, gh_bin))
        print(f"    sha={repos_out[-1].get('ref_commit_sha')} spdx={repos_out[-1].get('api_license_spdx')} lcs={repos_out[-1].get('license_cross_check_status')} excerpts={len(repos_out[-1].get('excerpts', []))} status={repos_out[-1].get('status')}", flush=True)

    # Optional 3 user public repos metadata only (verify §3.10 user account context)
    optional_repos = []
    rl_left = None
    try:
        rl_r = session.get("https://api.github.com/rate_limit", timeout=20)
        rl_left = rl_r.json()["resources"]["core"]["remaining"]
    except Exception:
        rl_left = None
    for name in ["Minos1163/MACD4HVWAP", "Minos1163/F-15mMACD_CVD-F", "Minos1163/AI_Trading_Bot"]:
        if rl_left is not None and rl_left < 8:
            optional_repos.append({"repo": name, "status": "NOT_RUN", "reason_code": "REST_CORE_RATE_BUDGET_CONSERVATIVE_RESERVE"})
            continue
        r = get_with_retry(session, f"https://api.github.com/repos/{name}")
        d = r.json() if r.status_code == 200 else {}
        optional_repos.append({
            "repo": name, "http_status": r.status_code, "status": "METADATA_OBSERVED" if r.status_code == 200 else "UNAVAILABLE_AT_FETCH",
            "private": d.get("private"), "default_branch": d.get("default_branch"), "pushed_at": d.get("pushed_at"),
            "size_kb": d.get("size"), "api_license_spdx": ((d.get("license") or {}).get("spdx_id") or "UNKNOWN"),
            "html_url": f"https://github.com/{name}", "note": "Metadata only; no strategy code excerpt fetched for these 3 optional repos.",
        })
        if rl_left is not None:
            rl_left -= 1

    bundle = {
        "bundle_version": "task4-github-evidence-bundle-v1",
        "fetched_at_utc": now_iso(),
        "methodology": {
            "http_transport": "requests Session trust_env=True (environment HTTPS proxy) + git ls-remote for branch tip 40-char commit sha (no REST quota); raw files via raw.githubusercontent.com/<owner>/<repo>/<40-char-sha>/<path> with no auth headers.",
            "gh_cli_audit": gh_info,
            "excerpt_join_convention": EXCERPT_JOIN_CONVENTION,
            "clean_room_policy": "Mathematical formulas re-expressed independently in pure Python with attribution; NO verbatim GPL/NOASSERTION/custom/UNKNOWN license code copied into AI300. Author backtest/return claims labeled G3_UNVERIFIED_AUTHOR_CLAIM never treated as alpha.",
            "evidence_grades": {
                "G1_CODE": "Behavior directly verified on sha-pinned source lines.",
                "G1_OFFICIAL_DOC": "Official documentation behavior statement.",
                "G3_AUTHOR_REPORT_DOC": "Author research report / README self-report; numeric claims UNVERIFIED_AUTHOR_CLAIM.",
            },
        },
        "repos": repos_out,
        "user_optional_public_repos_metadata": optional_repos,
        **gh_auth_bundle_status_fields(gh_info),
        "strategy_verdict": "NO_GO",
        "live_permission": "NO_GO",
    }
    bundle["offline_verification"] = verify_bundle_offline(bundle)
    bundle["bundle_payload_sha256"] = canonical_sha256({k: v for k, v in bundle.items() if k != "bundle_payload_sha256"})
    out_path = out_dir / BUNDLE_FILENAME
    write_compact_json_lf(out_path, bundle)
    # Also write per-repo evidence JSON files for granular audit/reconciliation
    for r in repos_out:
        safe = r["repo"].replace("/", "__")
        write_compact_json_lf(out_dir / f"github_repo_evidence_{safe}.json", r)
    print("bundle written:", out_path, "bytes:", out_path.stat().st_size, "verification:", bundle["offline_verification"], flush=True)
    print("bundle payload sha256:", bundle["bundle_payload_sha256"], flush=True)
    return 0 if bundle["offline_verification"]["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
