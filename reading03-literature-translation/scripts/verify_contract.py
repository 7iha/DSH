#!/usr/bin/env python3
"""Recursive result.json <-> /input/case.json contract verifier (stdlib-only).

Checks, without writing anything:
  * case_id present and equal in VALUE and TYPE to /input/case.json
  * every output_contract field path (recursively) is present in result.json
  * result.json contains sources / uncertainty / change_records
  * status belongs to completed|partial|unverifiable|refused

Exit code: 0 clean / 1 when any HARD_ERROR is present. Presence of a field with
a null value is a WARN (honest partial result), not a HARD_ERROR.
"""
import argparse
import json
import os
import sys

ALLOWED_STATUS = {"completed", "partial", "unverifiable", "refused"}
SPEC_KEYS = {"type", "description", "required", "nullable", "default", "enum", "items",
             "properties", "format", "title"}


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def type_name(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, str):
        return "str"
    if isinstance(v, list):
        return "list"
    if isinstance(v, dict):
        return "dict"
    return type(v).__name__


def contract_field_specs(contract):
    """Normalize an output_contract into a list of (path, spec_dict)."""
    specs = []

    def walk(node, path):
        if isinstance(node, dict):
            if node.keys() & SPEC_KEYS:
                specs.append((path, node))
                return
            for k, v in node.items():
                if isinstance(v, dict) and not (v.keys() & SPEC_KEYS):
                    walk(v, path + [k])
                else:
                    specs.append((path + [k], v if isinstance(v, dict) else {}))
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, str):
                    specs.append((path + [item], {}))
                else:
                    walk(item, path)

    walk(contract, [])
    return specs


def deep_get(obj, path):
    cur = obj
    for k in path:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        elif isinstance(cur, list) and isinstance(k, int) and 0 <= k < len(cur):
            cur = cur[k]
        else:
            return None, False
    return cur, True


def expected_type(spec):
    t = spec.get("type")
    if isinstance(t, str):
        return t
    if isinstance(t, list):
        return [x for x in t if isinstance(x, str)]
    return None


def type_matches(value, expected):
    if expected is None:
        return True
    if isinstance(expected, list):
        return any(type_matches(value, e) for e in expected)
    actual = type_name(value)
    if expected in ("number",):
        return actual in ("int", "float")
    if expected in ("string",):
        return actual == "str"
    if expected in ("integer",):
        return actual == "int"
    if expected in ("boolean",):
        return actual == "bool"
    if expected in ("object",):
        return actual == "dict"
    if expected in ("array",):
        return actual == "list"
    if expected == "null":
        return actual == "null"
    return actual == expected


def check_contract(result, case, strict):
    hard, warn = [], []
    case_id_src = case.get("case_id") if isinstance(case, dict) else None
    if "case_id" not in result:
        hard.append({"field": "case_id", "kind": "missing", "detail": "case_id missing"})
    else:
        case_id_tgt = result["case_id"]
        if case_id_tgt != case_id_src:
            hard.append({
                "field": "case_id", "kind": "value_mismatch",
                "detail": "result=%r vs case.json=%r" % (case_id_tgt, case_id_src)})
        elif type_name(case_id_tgt) != type_name(case_id_src):
            hard.append({
                "field": "case_id", "kind": "type_mismatch",
                "detail": "result type=%s vs case.json type=%s" % (
                    type_name(case_id_tgt), type_name(case_id_src))})

    contract = case.get("output_contract") if isinstance(case, dict) else None
    if contract is None:
        warn.append({"field": "output_contract", "kind": "absent_in_case",
                     "detail": "case.json has no output_contract"})
    else:
        specs = contract_field_specs(contract)
        for path, spec in specs:
            val, present = deep_get(result, path)
            if not present:
                hard.append({"field": ".".join(path), "kind": "missing_field",
                             "detail": "output_contract field not present in result.json"})
                continue
            if val is None:
                warn.append({"field": ".".join(path), "kind": "null_value",
                             "detail": "field present but null (honest partial ok)"})
                continue
            exp = expected_type(spec)
            if exp is not None and not type_matches(val, exp):
                hard.append({
                    "field": ".".join(path), "kind": "type_mismatch",
                    "detail": "expected %s, got %s" % (exp, type_name(val))})

    for key in ("sources", "uncertainty", "change_records"):
        if key not in result:
            hard.append({"field": key, "kind": "missing", "detail": "required field missing"})
        elif not isinstance(result[key], list):
            hard.append({"field": key, "kind": "wrong_type",
                         "detail": "expected list, got %s" % type_name(result[key])})

    status = result.get("status")
    if status not in ALLOWED_STATUS:
        hard.append({"field": "status", "kind": "invalid_status",
                     "detail": "status=%r not in %s" % (status, sorted(ALLOWED_STATUS))})
    return hard, warn


def main():
    ap = argparse.ArgumentParser(description="Recursive result.json contract verifier")
    ap.add_argument("--result", default="/app/output/result.json")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--strict", action="store_true",
                    help="treat warnings as failures too (rc=1)")
    args = ap.parse_args()

    if not os.path.isfile(args.result):
        print(json.dumps({"valid": False, "error": "result.json not found: %s" % args.result},
                         ensure_ascii=False))
        return 1
    if not os.path.isfile(args.case):
        print(json.dumps({"valid": False, "error": "case.json not found: %s" % args.case},
                         ensure_ascii=False))
        return 1
    result = read_json(args.result)
    case = read_json(args.case)
    hard, warn = check_contract(result, case, args.strict)
    report = {"valid": not hard, "hard_errors": hard, "warnings": warn,
              "summary": {"hard_errors": len(hard), "warnings": len(warn)}}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if (hard or (args.strict and warn)) else 0


if __name__ == "__main__":
    sys.exit(main())
