#!/usr/bin/env python3
"""Recursive contract verifier for the Nanopublication Skill result.json.

Checks, deterministically and read-only:
  1. case_id in result.json equals /input/case.json exactly (value AND type).
  2. Every output_contract field (recursively) is present and non-null in
     result.json. Contract fields may be filled with an array under a sibling
     key (e.g. "assertions") when the contract key itself names that array.
  3. result.json contains sources, uncertainty, change_records.
  4. status is one of completed | partial | unverifiable | refused (and
     status_detail is present when status != completed).
  5. Honest markers are allowed but placeholder leaks (TODO/TBD/FIXME/待补充) are
     reported as HARD_ERROR.

Exit code 0 when no HARD_ERROR; 1 otherwise. Never edits or deletes files.

Usage:
  python verify_contract.py --case /input/case.json --result /app/output/result.json
"""
import argparse
import json
import os
import re
import sys

UTF8 = "utf-8"
VALID_STATUS = {"completed", "partial", "unverifiable", "refused"}
PLACEHOLDER_PAT = re.compile(r"TODO|TBD|FIXME|待补充|待填|占位|placeholder", re.IGNORECASE)
HONEST_MARKERS = ("[MISSING: author_confirm]", "not_reported", "[CITATION_NEEDED]",
                  "[UNREADABLE]", "indeterminate", "ambiguous")


def load_json(path):
    with open(path, "r", encoding=UTF8) as fh:
        return json.load(fh)


def deep_get(doc, path):
    """Resolve a dotted key path in a JSON document."""
    cur = doc
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None, False
    return cur, True


def deep_setdefault(paths):
    """All dotted paths of a nested dict (for contract field coverage)."""
    out = []
    for key, val in paths.items():
        if isinstance(val, dict):
            for sub in deep_setdefault(val):
                out.append(f"{key}.{sub}")
        else:
            out.append(key)
    return out


def check_contract(case, result):
    problems = []
    stats = {"hard_errors": 0, "critical_reviews": 0, "advisory_warnings": 0}

    # 1. case_id exact match (value + type)
    case_id = case.get("case_id") if isinstance(case, dict) else None
    result_id = result.get("case_id") if isinstance(result, dict) else None
    if case_id is None:
        problems.append({"rule": "case_id_missing_in_case", "severity": "HARD_ERROR",
                         "detail": "case.json 缺少 case_id"})
    elif result_id is None:
        problems.append({"rule": "case_id_missing_in_result", "severity": "HARD_ERROR",
                         "detail": "result.json 缺少 case_id"})
    elif result_id != case_id or type(result_id) is not type(case_id):
        problems.append({"rule": "case_id_mismatch", "severity": "HARD_ERROR",
                         "detail": f"case_id 不一致：case={case_id!r}({type(case_id).__name__}) "
                                   f"vs result={result_id!r}({type(result_id).__name__})"})

    # 2. output_contract fields (recursive coverage)
    contract = case.get("output_contract") if isinstance(case, dict) else None
    if isinstance(contract, dict) and contract:
        for path in deep_setdefault(contract):
            val, found = deep_get(result, path)
            if not found:
                problems.append({"rule": "contract_field_missing", "severity": "HARD_ERROR",
                                 "detail": f"output_contract 字段 '{path}' 在 result.json 中缺失"})
            elif val is None:
                problems.append({"rule": "contract_field_null", "severity": "HARD_ERROR",
                                 "detail": f"output_contract 字段 '{path}' 为 null，未填充"})
    elif not isinstance(contract, dict):
        problems.append({"rule": "output_contract_missing", "severity": "ADVISORY_WARN",
                         "detail": "case.json 未提供 output_contract；跳过字段覆盖校验"})

    # 3. mandatory traceability fields
    for key in ("sources", "uncertainty", "change_records"):
        if key not in result:
            problems.append({"rule": f"{key}_missing", "severity": "HARD_ERROR",
                             "detail": f"result.json 缺少 {key}"})

    # 4. honest status
    status = result.get("status")
    if status not in VALID_STATUS:
        problems.append({"rule": "invalid_status", "severity": "HARD_ERROR",
                         "detail": f"status '{status}' 不在 {sorted(VALID_STATUS)}"})
    elif status != "completed" and not (result.get("status_detail") or "").strip():
        problems.append({"rule": "status_detail_missing", "severity": "CRITICAL_REVIEW",
                         "detail": f"status={status} 但缺少 status_detail 说明原因"})

    # 5. placeholder leaks anywhere in the result text
    text = json.dumps(result, ensure_ascii=False)
    if PLACEHOLDER_PAT.search(text):
        problems.append({"rule": "placeholder_leak", "severity": "HARD_ERROR",
                         "detail": "result.json 含 TODO/TBD/FIXME/待补充 等占位符"})

    # 6. honest markers are acceptable; report them for visibility
    marker_hits = [m for m in HONEST_MARKERS if m in text]
    if marker_hits:
        problems.append({"rule": "honest_markers_used", "severity": "ADVISORY_WARN",
                         "detail": f"检测到诚实标记（合法）：{marker_hits}"})

    stats["hard_errors"] = sum(1 for p in problems if p["severity"] == "HARD_ERROR")
    stats["critical_reviews"] = sum(1 for p in problems if p["severity"] == "CRITICAL_REVIEW")
    stats["advisory_warnings"] = sum(1 for p in problems if p["severity"] == "ADVISORY_WARN")
    return problems, stats


def main():
    ap = argparse.ArgumentParser(description="Recursive contract verifier for result.json.")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--result", default="/app/output/result.json")
    args = ap.parse_args()

    if not os.path.isfile(args.case):
        print(json.dumps({"error": f"case.json not found: {args.case}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(args.result):
        print(json.dumps({"error": f"result.json not found: {args.result}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

    try:
        case = load_json(args.case)
        result = load_json(args.result)
        problems, stats = check_contract(case, result)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

    report = {
        "case": os.path.abspath(args.case),
        "result": os.path.abspath(args.result),
        "valid": stats["hard_errors"] == 0,
        "problems": problems,
        "stats": stats,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["valid"] else 1)


if __name__ == "__main__":
    main()
