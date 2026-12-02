#!/usr/bin/env python3
"""Recursive contract verifier for the final /app/output/result.json.

Checks, without inventing or deleting anything:

  * case_id value AND type are 100% identical to /input/case.json (str != int is a
    HARD_ERROR, not a silent pass);
  * every output_contract field (recursively) is present in result.json;
  * the common honest fields sources / uncertainty / change_records exist;
  * status is one of completed | partial | unverifiable | refused.

Exit code: 0 when every HARD check passes, 1 otherwise. Heuristic notes are
reported separately and never gate.
"""
import argparse
import json
import os
import sys

UTF8 = "utf-8"
STATUS_VALUES = {"completed", "partial", "unverifiable", "refused"}
COMMON_FIELDS = ("sources", "uncertainty", "change_records")


def load_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def jdump(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def _contract_keys(spec):
    """Return the recursively required keys for a contract spec value.

    A dict spec means "this field must be a dict containing these keys".
    A list spec means "this field must be a list"; if its elements are strings
    they are treated as required sub-fields, if dicts as nested specs.
    A scalar spec means "this field must be present" (value not enforced).
    """
    if isinstance(spec, dict):
        return list(spec.keys())
    if isinstance(spec, list):
        out = []
        for item in spec:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                out.extend(_contract_keys(item))
        return out
    return []


def check_contract_presence(spec, value, path, problems):
    if isinstance(spec, dict):
        if not isinstance(value, dict):
            problems.append({"severity": "HARD_ERROR",
                             "detail": f"{path}: contract expects an object, got "
                                       f"{type(value).__name__}"})
            return
        for key, sub in spec.items():
            if key not in value:
                problems.append({"severity": "HARD_ERROR",
                                 "detail": f"{path}.{key}: missing contract field"})
            else:
                check_contract_presence(sub, value[key], f"{path}.{key}", problems)
    elif isinstance(spec, list):
        if not isinstance(value, list):
            problems.append({"severity": "HARD_ERROR",
                             "detail": f"{path}: contract expects a list, got "
                                       f"{type(value).__name__}"})
            return
        for i, item in enumerate(value):
            for key in _contract_keys(spec):
                if isinstance(item, dict) and key not in item:
                    problems.append({"severity": "ADVISORY_WARN",
                                     "detail": f"{path}[{i}]: item missing '{key}'"})
    # scalar spec: presence already checked by the caller


def verify(case, result):
    problems = []
    # 1) case_id value + type
    if "case_id" in case:
        if "case_id" not in result:
            problems.append({"severity": "HARD_ERROR", "detail": "result.json missing case_id"})
        else:
            cid_case, cid_result = case["case_id"], result["case_id"]
            if type(cid_result) is not type(cid_case):
                problems.append({"severity": "HARD_ERROR",
                                 "detail": f"case_id type mismatch: case={type(cid_case).__name__} "
                                           f"result={type(cid_result).__name__} (must be identical)"})
            elif cid_result != cid_case:
                problems.append({"severity": "HARD_ERROR",
                                 "detail": f"case_id value mismatch: case={cid_case!r} "
                                           f"result={cid_result!r}"})
    else:
        problems.append({"severity": "ADVISORY_WARN",
                         "detail": "case.json has no case_id to compare"})

    # 2) output_contract fields (recursive presence)
    contract = case.get("output_contract") if isinstance(case, dict) else None
    if isinstance(contract, dict):
        for key, spec in contract.items():
            if key not in result:
                problems.append({"severity": "HARD_ERROR",
                                 "detail": f"result.json missing output_contract field '{key}'"})
            else:
                check_contract_presence(spec, result[key], key, problems)
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                if item not in result:
                    problems.append({"severity": "HARD_ERROR",
                                     "detail": f"result.json missing output_contract field '{item}'"})
            elif isinstance(item, dict):
                key = item.get("name") or item.get("field") or item.get("key")
                if key and key not in result:
                    problems.append({"severity": "HARD_ERROR",
                                     "detail": f"result.json missing output_contract field '{key}'"})
                elif key:
                    check_contract_presence(item.get("spec") or item.get("fields") or {},
                                            result[key], key, problems)
    else:
        problems.append({"severity": "ADVISORY_WARN",
                         "detail": "case.json output_contract is not a dict/list; "
                                   "cannot enumerate required fields"})

    # 3) common honest fields
    for field in COMMON_FIELDS:
        if field not in result:
            problems.append({"severity": "HARD_ERROR",
                             "detail": f"result.json missing '{field}'"})
        elif field in ("sources", "uncertainty", "change_records") and not isinstance(result[field], list):
            problems.append({"severity": "HARD_ERROR",
                             "detail": f"result.json '{field}' must be a list"})

    # 4) honest status
    if "status" not in result:
        problems.append({"severity": "HARD_ERROR", "detail": "result.json missing 'status'"})
    elif result["status"] not in STATUS_VALUES:
        problems.append({"severity": "REVIEW_WARN",
                         "detail": f"status '{result['status']}' not in "
                                   f"{sorted(STATUS_VALUES)}; use an honest status"})
    return problems


def main():
    ap = argparse.ArgumentParser(
        description="Recursive contract verifier for result.json vs case.json.")
    ap.add_argument("--case", default="/input/case.json", help="case.json with case_id + output_contract")
    ap.add_argument("--result", default="/app/output/result.json", help="final result.json")
    ap.add_argument("--out", default=None, help="write contract report JSON here")
    args = ap.parse_args()

    for p, label in ((args.case, "case"), (args.result, "result")):
        if not os.path.isfile(p):
            print(json.dumps({"error": f"{label} not found: {p}"}, ensure_ascii=False),
                  file=sys.stderr)
            sys.exit(1)

    case = load_json(args.case)
    result = load_json(args.result)
    problems = verify(case, result)
    hard = [p for p in problems if p["severity"] == "HARD_ERROR"]
    warn = [p for p in problems if p["severity"] == "REVIEW_WARN"]
    adv = [p for p in problems if p["severity"] == "ADVISORY_WARN"]
    report = {
        "valid": not hard,
        "case": os.path.abspath(args.case),
        "result": os.path.abspath(args.result),
        "HARD_ERROR": len(hard),
        "REVIEW_WARN": len(warn),
        "ADVISORY_WARN": len(adv),
        "problems": problems,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        jdump(report, args.out)
        print(json.dumps({"status": "verified", "valid": report["valid"],
                          "HARD_ERROR": report["HARD_ERROR"],
                          "REVIEW_WARN": report["REVIEW_WARN"],
                          "ADVISORY_WARN": report["ADVISORY_WARN"], "path": args.out},
                         ensure_ascii=False))
    else:
        sys.stdout.write(text)
    sys.exit(0 if report["valid"] else 1)


if __name__ == "__main__":
    main()
