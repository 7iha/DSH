#!/usr/bin/env python3
"""Recursive contract verifier (fallback safety net) for the literature-document
parsing Skill.

Checks, against /input/case.json, that result.json has:
  * case_id with the exact value AND exact type
  * every output_contract field (recursively, for dict/list schemas)
  * sources / uncertainty / change_records provenance triples

Exit code 0 = contract satisfied, 1 = hard contract violation. Read-only.
"""
import argparse
import json
import os
import sys

UTF8 = "utf-8"
ALLOWED_STATUS = {"completed", "partial", "unverifiable", "refused"}


def read_json(path):
    with open(path, "r", encoding=UTF8) as fh:
        return json.load(fh)


def iter_schema(schema, prefix=""):
    """Yield (path, expected_kind) recursively for a contract schema."""
    if isinstance(schema, dict):
        for key, value in schema.items():
            path = f"{prefix}.{key}" if prefix else key
            yield path, "dict" if isinstance(value, dict) else \
                "list" if isinstance(value, list) else "scalar"
            yield from iter_schema(value, path)
    elif isinstance(schema, list):
        if schema and isinstance(schema[0], dict):
            yield from iter_schema(schema[0], f"{prefix}[]")


def get_path(result, path):
    cur = result
    for part in path.split("."):
        part = part[:-2] if part.endswith("[]") else part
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


def verify(args):
    errors, warnings = [], []

    if not os.path.isfile(args.case):
        errors.append(f"case.json not found: {args.case}")
        _emit(args, errors, warnings)
        return 1

    try:
        case = read_json(args.case)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"case.json unreadable: {type(exc).__name__}: {exc}")
        _emit(args, errors, warnings)
        return 1

    if not os.path.isfile(args.result):
        errors.append(f"result.json not found: {args.result}")
        _emit(args, errors, warnings)
        return 1

    try:
        result = read_json(args.result)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"result.json unreadable: {type(exc).__name__}: {exc}")
        _emit(args, errors, warnings)
        return 1

    if not isinstance(result, dict):
        errors.append("result.json is not a JSON object")
        _emit(args, errors, warnings)
        return 1

    # case_id: value + type
    if "case_id" not in result:
        errors.append("result.json missing case_id")
    elif "case_id" not in case:
        warnings.append("case.json has no case_id to compare")
    else:
        if result["case_id"] != case["case_id"]:
            errors.append(
                f"case_id value mismatch: result={result['case_id']!r} "
                f"case={case['case_id']!r}")
        if type(result["case_id"]) is not type(case["case_id"]):
            errors.append(
                f"case_id type mismatch: result={type(result['case_id']).__name__} "
                f"case={type(case['case_id']).__name__}")

    # output_contract recursive
    contract = case.get("output_contract")
    if not isinstance(contract, dict):
        warnings.append("case.json has no object output_contract")
    else:
        for path, kind in iter_schema(contract):
            val = get_path(result, path)
            if val is _EMPTY_LIST:
                continue  # empty array still satisfies an array contract
            if val is _MISSING:
                errors.append(f"output_contract field missing: {path}")
                continue
            if kind == "dict" and not isinstance(val, dict):
                errors.append(f"output_contract field {path} must be object, "
                              f"got {type(val).__name__}")
            elif kind == "list" and not isinstance(val, list):
                errors.append(f"output_contract field {path} must be array, "
                              f"got {type(val).__name__}")

    # provenance triples
    for key in ("sources", "uncertainty", "change_records"):
        if key not in result:
            errors.append(f"result.json missing {key}")
        elif not isinstance(result[key], list):
            errors.append(f"result.json {key} must be an array")

    status = result.get("status")
    if status is not None and status not in ALLOWED_STATUS:
        warnings.append(f"status '{status}' not in {sorted(ALLOWED_STATUS)}")

    _emit(args, errors, warnings)
    return 1 if errors else 0


def _emit(args, errors, warnings):
    report = {
        "case": args.case,
        "result": args.result,
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description="Recursive contract verifier (read-only).")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--result", default="/app/output/result.json")
    args = ap.parse_args()
    try:
        sys.exit(verify(args))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        sys.exit(1)


if __name__ == "__main__":
    main()
