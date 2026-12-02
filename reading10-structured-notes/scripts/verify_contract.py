#!/usr/bin/env python3
"""verify_contract.py -- recursive result.json vs /input/case.json contract check.

Checks (stdlib only):
  * case_id value AND Python type are identical to case.json (100% exact);
  * every output_contract field exists in result.json, recursively, respecting
    both "nested field" contract values and "schema descriptor" contract values
    (dicts carrying type/description/required/... are treated as descriptors);
  * result.json carries sources / uncertainty / change_records;
  * status is one of completed|partial|unverifiable|refused (honest boundary);
  * optional honest-marker lint (reports missing markers as warnings, not errors).

Exit code: 0 = contract satisfied, 1 = one or more hard errors, 2 = IO/usage error.
"""
import argparse
import json
import os
import sys

UTF8 = "utf-8"
ALLOWED_STATUS = {"completed", "partial", "unverifiable", "refused"}
HONEST_MARKERS = ("[MISSING: author_confirm]", "not_reported", "[CITATION_NEEDED]",
                  "[UNREADABLE]", "indeterminate", "ambiguous")
DESCRIPTOR_HINTS = {"type", "description", "desc", "required", "format", "enum",
                    "items", "properties", "title", "default", "min", "max",
                    "nullable"}


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def is_descriptor(value):
    return isinstance(value, dict) and bool(set(value) & DESCRIPTOR_HINTS)


def type_ok(value, typ):
    typ = (typ or "").lower().strip()
    if typ in ("string", "str"):
        return isinstance(value, str)
    if typ in ("number", "float", "double"):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if typ in ("integer", "int"):
        return isinstance(value, int) and not isinstance(value, bool)
    if typ in ("boolean", "bool"):
        return isinstance(value, bool)
    if typ in ("object", "dict", "map"):
        return isinstance(value, dict)
    if typ in ("array", "list"):
        return isinstance(value, list)
    if typ == "null":
        return value is None
    return True  # unknown/absent type: presence only


def check_contract_field(contract_value, result_value, path, problems):
    if is_descriptor(contract_value):
        if result_value is None and contract_value.get("required") is True:
            problems.append("required contract field is null: %s" % path)
        if "type" in contract_value and result_value is not None and \
                not type_ok(result_value, contract_value.get("type")):
            problems.append(
                "contract field type mismatch: %s (expected %s, got %s)"
                % (path, contract_value.get("type"), type(result_value).__name__))
        return
    if isinstance(contract_value, dict):
        if not isinstance(result_value, dict):
            problems.append("contract field should be an object: %s" % path)
            return
        for key in contract_value:
            if key not in result_value:
                problems.append("missing contract field: %s.%s" % (path, key))
            else:
                check_contract_field(contract_value[key], result_value[key],
                                     "%s.%s" % (path, key), problems)
    elif isinstance(contract_value, list):
        if not isinstance(result_value, list):
            problems.append("contract field should be an array: %s" % path)
    # scalar contract values (str/int/None): presence already handled by caller


def check_contract(contract, result, problems):
    if not isinstance(contract, dict):
        return
    for key in contract:
        if key not in result:
            problems.append("missing contract field: %s" % key)
            continue
        check_contract_field(contract[key], result[key], key, problems)


def marker_lint(result):
    warnings = []
    blob = json.dumps(result, ensure_ascii=False)
    if not any(m in blob for m in HONEST_MARKERS):
        warnings.append(
            "no honest-boundary markers found; verify that unreported/uncertain "
            "items are explicitly marked (not_reported / [MISSING: ...] / etc.)")
    return warnings


def main():
    ap = argparse.ArgumentParser(
        description="Recursive contract verifier for /app/output/result.json."
    )
    ap.add_argument("--case", default="/input/case.json", help="path to case.json")
    ap.add_argument("--result", default="/app/output/result.json",
                    help="path to result.json")
    ap.add_argument("--lenient", action="store_true",
                    help="always exit 0; print problems as a report")
    args = ap.parse_args()

    if not os.path.isfile(args.case):
        print(json.dumps({"error": "case.json not found: %s" % args.case},
                         ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    if not os.path.isfile(args.result):
        print(json.dumps({"error": "result.json not found: %s" % args.result},
                         ensure_ascii=False), file=sys.stderr)
        sys.exit(2)

    try:
        case = read_json(args.case)
        result = read_json(args.result)
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": "cannot read case.json/result.json: %s" % exc},
                         ensure_ascii=False), file=sys.stderr)
        sys.exit(2)

    problems = []
    warnings = []

    if not isinstance(result, dict):
        problems.append("result is not a JSON object")
    else:
        # case_id: value AND type 100% identical
        if "case_id" not in result:
            problems.append("result missing case_id")
        elif result["case_id"] != case.get("case_id") or \
                type(result["case_id"]) is not type(case.get("case_id")):
            problems.append(
                "case_id mismatch (value or type): result=%r (%s) case=%r (%s)"
                % (result.get("case_id"), type(result.get("case_id")).__name__,
                   case.get("case_id"), type(case.get("case_id")).__name__))

        check_contract(case.get("output_contract"), result, problems)

        for key in ("sources", "uncertainty", "change_records"):
            if key not in result:
                problems.append("result missing %s" % key)
            elif not isinstance(result[key], list):
                problems.append("result field %s should be a list" % key)

        status = result.get("status")
        if status is None:
            problems.append("result missing status")
        elif status not in ALLOWED_STATUS:
            problems.append(
                "status %r not in allowed set %s" % (status, sorted(ALLOWED_STATUS)))

        warnings.extend(marker_lint(result))

    report = {
        "valid": not problems,
        "problems": problems,
        "warnings": warnings,
        "summary": "contract_ok" if not problems else "contract_violated",
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.lenient:
        sys.exit(0)
    sys.exit(0 if not problems else 1)


if __name__ == "__main__":
    main()
