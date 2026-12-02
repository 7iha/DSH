#!/usr/bin/env python3
"""Two-level output auditor for the literature-document-parsing Skill.

Severity model (anti false-positive gatekeeping):
  HARD_ERROR       objective contract/content violation  -> exit code 1
  CRITICAL_REVIEW  high-visibility suspected problem     -> exit code 0 (1 with --strict)
  ADVISORY_WARN    heuristic hint, never blocks          -> exit code 0

The auditor is read-only: it never edits or deletes result.json. It only prints /
writes a report. Correct content is never removed.
"""
import argparse
import json
import os
import re
import sys

UTF8 = "utf-8"
ALLOWED_STATUS = {"completed", "partial", "unverifiable", "refused"}
PLACEHOLDER_RE = re.compile(
    r"\b(TODO|TBD|FIXME|PLACEHOLDER|LOREM\s+IPSUM|EXAMPLE-CASE|FILL_ME)\b"
    r"|待补充|待填|占位|__PLACEHOLDER__",
    re.IGNORECASE,
)


def read_json(path):
    with open(path, "r", encoding=UTF8) as fh:
        return json.load(fh)


def norm(text):
    return re.sub(r"\s+", "", str(text or "")).lower()


def contract_keys(contract, prefix=""):
    """Yield (path, kind) for every contract leaf/dict/list node."""
    if isinstance(contract, dict):
        for key, value in contract.items():
            path = f"{prefix}.{key}" if prefix else key
            yield path, "dict" if isinstance(value, dict) else "list" if isinstance(value, list) else "scalar"
            yield from contract_keys(value, path)
    elif isinstance(contract, list):
        if contract and isinstance(contract[0], dict):
            yield from contract_keys(contract[0], f"{prefix}[]")


def result_get(result, path):
    cur = result
    for part in path.split("."):
        if part.endswith("[]"):
            part = part[:-2]
        if isinstance(cur, list):
            if not cur:
                return _EMPTY_LIST
            cur = cur[0]
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return _MISSING
    return cur


_MISSING = object()
_EMPTY_LIST = object()


def collect_contract_problems(contract, result):
    hard, crit = [], []
    for path, kind in contract_keys(contract):
        val = result_get(result, path)
        if val is _EMPTY_LIST:
            continue  # empty array still satisfies an array contract
        if val is _MISSING:
            hard.append(f"contract field missing: {path}")
            continue
        if val is None:
            crit.append(f"contract field not populated (null): {path}")
            continue
        if kind == "dict" and not isinstance(val, dict):
            hard.append(f"contract field {path} expected object, got {type(val).__name__}")
        elif kind == "list" and not isinstance(val, list):
            hard.append(f"contract field {path} expected array, got {type(val).__name__}")
        else:
            text = json.dumps(val, ensure_ascii=False)
            if PLACEHOLDER_RE.search(text):
                hard.append(f"placeholder leaked in contract field {path}")
            if "\ufffd" in text or re.search(r"\(cid:\s*\d+\)", text, re.IGNORECASE):
                crit.append(f"encoding artifact in contract field {path} (U+FFFD or (cid:))")
    return hard, crit


def audit(args):
    hard, crit, warn = [], [], []

    try:
        result = read_json(args.result)
    except Exception as exc:  # noqa: BLE001
        hard.append(f"result.json unreadable: {type(exc).__name__}: {exc}")
        _emit(args, hard, crit, warn)
        return 1

    if not isinstance(result, dict):
        hard.append("result.json is not a JSON object")
        _emit(args, hard, crit, warn)
        return 1

    # case_id: value + type must equal /input/case.json
    case = None
    if os.path.isfile(args.case):
        try:
            case = read_json(args.case)
        except Exception as exc:  # noqa: BLE001
            warn.append(f"case.json unreadable: {exc}")
    if case is not None and "case_id" in case:
        if "case_id" not in result:
            hard.append("missing case_id")
        else:
            if result["case_id"] != case["case_id"]:
                hard.append("case_id value mismatch with /input/case.json")
            if type(result["case_id"]) is not type(case["case_id"]):
                hard.append("case_id type mismatch with /input/case.json")
    else:
        if "case_id" not in result:
            hard.append("missing case_id (and no /input/case.json to compare)")

    # status
    status = result.get("status")
    if status is None:
        hard.append("missing status")
    elif status not in ALLOWED_STATUS:
        crit.append(f"status '{status}' not in {sorted(ALLOWED_STATUS)}")
    else:
        if status != "completed" and not str(result.get("status_detail", "")).strip():
            warn.append("status != completed but status_detail is empty")

    # provenance triples
    for key in ("sources", "uncertainty", "change_records"):
        if key not in result:
            hard.append(f"missing {key}")
        elif not isinstance(result[key], list):
            hard.append(f"{key} must be an array")

    sources = result.get("sources") if isinstance(result.get("sources"), list) else []
    if sources:
        for i, s in enumerate(sources):
            if not isinstance(s, dict):
                warn.append(f"sources[{i}] is not an object")
                continue
            if not s.get("locator"):
                warn.append(f"sources[{i}] missing locator")
            if not s.get("quote"):
                warn.append(f"sources[{i}] missing quote")
    elif "sources" in result:
        crit.append("sources is empty — evidence/grounding absent")

    # output_contract fields must all exist
    contract = None
    if case is not None and isinstance(case.get("output_contract"), dict):
        contract = case["output_contract"]
        chard, ccrit = collect_contract_problems(contract, result)
        hard.extend(chard)
        crit.extend(ccrit)

    # change_records / artifacts quick checks
    if isinstance(result.get("change_records"), list) and not result["change_records"]:
        warn.append("change_records is empty")
    artifacts = result.get("artifacts")
    if isinstance(artifacts, list):
        for art in artifacts:
            p = art if os.path.isabs(art) else os.path.join("/app/output", art)
            if not os.path.isfile(p):
                warn.append(f"artifact listed but not found: {art}")

    # Optional structure cross-check against the actual default parse artifact.
    if args.structure:
        parsed_path = args.parsed or "/app/output/parsed_document.json"
        parsed = None
        if os.path.isfile(parsed_path):
            try:
                parsed = read_json(parsed_path)
            except Exception:
                parsed = None
        if parsed is None:
            warn.append(f"--structure requested but parsed_document.json not readable: {parsed_path}")
        else:
            pages_total = parsed.get("pages_total") or len(parsed.get("pages", []))
            page_texts, all_line_ids, line_pages = {}, {}, {}
            for pg in parsed.get("pages", []):
                pno = pg.get("page")
                page_texts[pno] = norm(" ".join([pg.get("raw_text", "")] +
                    [l.get("text", "") for l in pg.get("lines", [])]))
                for line in pg.get("lines", []):
                    lid = line.get("id")
                    if lid:
                        all_line_ids[lid] = True
                        line_pages[lid] = pno
            evidence = list(sources)
            mapping = result.get("source_mapping")
            if isinstance(mapping, list):
                evidence.extend(x for x in mapping if isinstance(x, dict))
            elif isinstance(mapping, dict):
                evidence.extend(x for x in mapping.values() if isinstance(x, dict))
            for i, s in enumerate(evidence):
                loc = str(s.get("locator", ""))
                m = re.search(r"\bp(\d+)\b", loc, re.IGNORECASE) or \
                    re.search(r"page[=\s:]*(\d+)", loc, re.IGNORECASE)
                pno = int(m.group(1)) if m else None
                if pno is not None and (pno < 1 or (pages_total and pno > pages_total)):
                    hard.append(f"evidence[{i}] locator page {pno} does not exist (pages_total={pages_total})")
                requested_lines = []
                if s.get("line_id") is not None:
                    requested_lines.append(str(s["line_id"]))
                if isinstance(s.get("line_ids"), list):
                    requested_lines.extend(str(x) for x in s["line_ids"])
                requested_lines.extend(re.findall(r"\bp\d+-(?:l[A-Za-z0-9_]+|ocr[A-Za-z0-9_]+|fallback\d+)\b", loc))
                for lid in dict.fromkeys(requested_lines):
                    if lid not in all_line_ids:
                        hard.append(f"evidence[{i}] line id does not exist: {lid}")
                    elif pno is not None and line_pages.get(lid) != pno:
                        hard.append(f"evidence[{i}] line {lid} belongs to page {line_pages.get(lid)}, not {pno}")
                    elif pno is None:
                        pno = line_pages.get(lid)
                quote = norm(s.get("quote", ""))
                if quote and pno in page_texts and quote[:40] not in page_texts[pno]:
                    crit.append(f"evidence[{i}] quote not found verbatim on page {pno}; review abbreviation/line joins")

    _emit(args, hard, crit, warn)
    return 1 if hard else (1 if (crit and args.strict) else 0)


def _emit(args, hard, crit, warn):
    report = {
        "result": args.result,
        "severity": {
            "HARD_ERROR": len(hard),
            "CRITICAL_REVIEW": len(crit),
            "ADVISORY_WARN": len(warn),
        },
        "HARD_ERROR": hard,
        "CRITICAL_REVIEW": crit,
        "ADVISORY_WARN": warn,
        "blocking": bool(hard) or (bool(crit) and args.strict),
    }
    if args.report:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)) or ".", exist_ok=True)
        with open(args.report, "w", encoding=UTF8) as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description="Two-level output auditor (read-only).")
    ap.add_argument("result", help="path to result.json")
    ap.add_argument("--case", default="/input/case.json", help="path to case.json")
    ap.add_argument("--structure", action="store_true",
                    help="cross-check evidence pages/line IDs against parsed_document.json")
    ap.add_argument("--parsed", default=None,
                    help="parsed path (default /app/output/parsed_document.json)")
    ap.add_argument("--report", default=None, help="write JSON report to path")
    ap.add_argument("--strict", action="store_true",
                    help="also exit 1 on CRITICAL_REVIEW (ADVISORY_WARN never blocks)")
    args = ap.parse_args()
    try:
        sys.exit(audit(args))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
