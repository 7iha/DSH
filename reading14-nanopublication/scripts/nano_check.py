#!/usr/bin/env python3
"""Machine-executable quality checks for the Nanopublication assertion export.

Two-level severity (V4):
  HARD_ERROR       -> objective contract/fabrication problems, exit code 1
  CRITICAL_REVIEW  -> heuristic suspicious items, exit code 0 (prompt only)
  ADVISORY_WARN    -> advisory polish items, exit code 0

The script never deletes content; it only reports. It validates the field
schema, the controlled relation vocabulary, evidence grounding (lenient:
cross-line hyphenation / Greek letters / sub-superscripts), atomicity of
assertions, evidence_type and conditions preservation, and placeholder leaks.

Usage:
  python nano_check.py assertions.json --source source.txt --vocab relation_vocab.json --out qa_report.json
"""
import argparse
import json
import os
import re
import sys
import unicodedata

UTF8 = "utf-8"

REQUIRED_FIELDS = ["id", "subject", "predicate", "object", "relation", "evidence", "status"]
STATUS_VALUES = {"reported", "inferred", "unverified"}
EVIDENCE_KIND_VALUES = {"direct", "indirect"}
EVIDENCE_TYPE_VALUES = {"direct_evidence", "inference", "citation_background"}
POLARITY_VALUES = {"positive", "negative", "neutral"}
ANAPHORA = {
    "it", "this", "that", "these", "those", "they", "them", "he", "she", "we",
    "the study", "the paper", "the authors", "this study", "上述", "其",
    "该", "这", "本", "该研究", "作者",
}
LOCATOR_KEYWORDS = ("p", "page", "para", "paragraph", "sent", "sentence",
                    "§", "图", "表", "fig", "table", "节", "段", "页")
PLACEHOLDER_PAT = re.compile(r"TODO|TBD|FIXME|待补充|待填|占位|placeholder|\[CITATION_NEEDED\]", re.IGNORECASE)
COMPOUND_PAT = re.compile(
    r"\b(and|or|but|however|therefore|thus|hence|because|since|although|whereas|"
    r"moreover|furthermore|additionally|in addition|compared to|versus|resulting in|"
    r"leading to|due to|while)\b|并且|以及|而且|同时|但是|然而|因为|所以|因此|从而|导致|由于|相比|此外|另外",
    re.IGNORECASE,
)

_GREEK = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon",
    "ζ": "zeta", "η": "eta", "θ": "theta", "ι": "iota", "κ": "kappa",
    "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi", "ο": "omicron",
    "π": "pi", "ρ": "rho", "σ": "sigma", "τ": "tau", "υ": "upsilon",
    "φ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
}
_SUPERSCRIPT = str.maketrans({
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5",
    "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9", "⁺": "+", "⁻": "-",
})
_SUBSCRIPT = str.maketrans({
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5",
    "₆": "6", "₇": "7", "₈": "8", "₉": "9",
})
_LIGATURES = {"ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬀ": "ff"}


def _collapse(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _lenient(text):
    t = unicodedata.normalize("NFKC", text or "")
    for a, b in _LIGATURES.items():
        t = t.replace(a, b)
    t = t.translate(_SUPERSCRIPT).translate(_SUBSCRIPT)
    for g, name in _GREEK.items():
        t = t.replace(g, name)
    t = re.sub(r"-\s*\n\s*", "", t)
    t = re.sub(r"-\s+", "-", t)
    t = t.lower()
    return re.sub(r"\s+", " ", t).strip()


def load_json(path):
    with open(path, "r", encoding=UTF8) as fh:
        return json.load(fh)


def load_vocab(path):
    doc = load_json(path)
    values = set()
    for r in doc.get("relations", []):
        if isinstance(r, dict) and r.get("value"):
            values.add(r["value"])
    return values


def _quote_in_source(quote, source_text):
    q = _lenient(quote).strip("“”\"'‘’")
    s = _lenient(source_text)
    if not q:
        return False
    return q in s


def check_assertions(doc, source_text, relation_values):
    problems = []
    stats = {"assertions": 0, "hard_errors": 0, "critical_reviews": 0,
             "advisory_warnings": 0, "sources": 0}
    if not isinstance(doc, dict):
        problems.append({"rule": "root_not_object", "severity": "HARD_ERROR",
                         "detail": "assertions file root is not a JSON object"})
        return problems, stats
    if "schema_version" not in doc:
        problems.append({"rule": "missing_schema_version", "severity": "ADVISORY_WARN",
                         "detail": "缺少顶层 schema_version 字段"})

    sources = doc.get("sources", [])
    stats["sources"] = len(sources) if isinstance(sources, list) else 0
    if not isinstance(sources, list):
        problems.append({"rule": "sources_not_list", "severity": "ADVISORY_WARN",
                         "detail": "sources 不是数组"})
        sources = []
    for s in sources:
        if not isinstance(s, dict):
            continue
        missing = []
        if not s.get("id"):
            missing.append("id")
        if not s.get("title"):
            missing.append("title")
        if not (s.get("year") or s.get("identifiers")):
            missing.append("year 或 identifiers")
        if missing:
            problems.append({"rule": "source_metadata_incomplete", "severity": "ADVISORY_WARN",
                             "detail": f"来源 {s.get('id') or '?'} 缺少 {', '.join(missing)}"})

    assertions = doc.get("assertions") or doc.get("claims") or doc.get("nanopublications")
    if not isinstance(assertions, list) or not assertions:
        problems.append({"rule": "assertions_empty", "severity": "HARD_ERROR",
                         "detail": "assertions/claims 缺失或为空数组"})
        return problems, stats
    stats["assertions"] = len(assertions)

    seen = {}
    near_dup = {}
    for a in assertions:
        if not isinstance(a, dict):
            problems.append({"rule": "assertion_not_object", "severity": "HARD_ERROR",
                             "detail": "断言不是 JSON 对象"})
            continue
        aid = a.get("id", "?")
        prefix = f"断言 {aid}: "

        for f in REQUIRED_FIELDS:
            if f not in a or a[f] in (None, "", [], {}):
                problems.append({"rule": "missing_field", "severity": "HARD_ERROR",
                                 "detail": prefix + f"缺少必填字段 {f}"})

        # placeholder / fabrication leaks
        leak_fields = {k: a.get(k) for k in ("subject", "predicate", "object", "notes", "qualifier", "conditions")}
        for k, v in leak_fields.items():
            if isinstance(v, str) and PLACEHOLDER_PAT.search(v):
                problems.append({"rule": "placeholder_leak", "severity": "HARD_ERROR",
                                 "detail": prefix + f"{k} 含占位符/待补充标记：{v}"})

        relation = a.get("relation")
        if relation and relation not in relation_values:
            problems.append({"rule": "relation_not_in_vocab", "severity": "HARD_ERROR",
                             "detail": prefix + f"关系类型 '{relation}' 不在受控词表"})
        if relation == "other" and not (a.get("notes") or "").strip():
            problems.append({"rule": "other_relation_unexplained", "severity": "CRITICAL_REVIEW",
                             "detail": prefix + "relation=other 但 notes 未说明具体关系"})

        status = a.get("status")
        if status and status not in STATUS_VALUES:
            problems.append({"rule": "invalid_status", "severity": "HARD_ERROR",
                             "detail": prefix + f"status '{status}' 不在 {sorted(STATUS_VALUES)}"})

        # V4: evidence_type must be one of the three kinds when present
        etype = a.get("evidence_type")
        if etype and etype not in EVIDENCE_TYPE_VALUES:
            problems.append({"rule": "invalid_evidence_type", "severity": "HARD_ERROR",
                             "detail": prefix + f"evidence_type '{etype}' 不在 {sorted(EVIDENCE_TYPE_VALUES)}"})
        elif not etype:
            problems.append({"rule": "evidence_type_missing", "severity": "CRITICAL_REVIEW",
                             "detail": prefix + "缺少 evidence_type（应区分 direct_evidence/inference/citation_background）"})

        # conditions preserved for reported claims
        conditions = _collapse(a.get("conditions") or a.get("qualifier") or "")
        if not conditions and status == "reported":
            problems.append({"rule": "conditions_missing", "severity": "CRITICAL_REVIEW",
                             "detail": prefix + "reported 断言缺少 conditions/qualifier，断言可能过宽"})

        # atomicity: compound clauses should be split
        full_text = " ".join(str(a.get(k) or "") for k in ("subject", "predicate", "object"))
        if COMPOUND_PAT.search(full_text):
            problems.append({"rule": "compound_assertion", "severity": "ADVISORY_WARN",
                             "detail": prefix + "疑似多从句复合断言，建议拆分（非阻塞 WARNING）"})

        polarity = a.get("polarity")
        if polarity and polarity not in POLARITY_VALUES:
            problems.append({"rule": "invalid_polarity", "severity": "ADVISORY_WARN",
                             "detail": prefix + f"polarity '{polarity}' 不在 {sorted(POLARITY_VALUES)}"})

        evidence = a.get("evidence")
        if isinstance(evidence, dict):
            quote = evidence.get("quote", "")
            locator = evidence.get("locator", "")
            kind = evidence.get("kind")
            if not _collapse(quote):
                problems.append({"rule": "evidence_quote_empty", "severity": "HARD_ERROR",
                                 "detail": prefix + "evidence.quote 为空"})
            elif source_text is not None and not _quote_in_source(quote, source_text):
                problems.append({"rule": "evidence_not_in_source", "severity": "CRITICAL_REVIEW",
                                 "detail": prefix + "证据片段在来源文本中找不到（跨行连字符/希腊字母/上下标已宽容归一）；"
                                 "请缩短引文或修正为逐字原文——正式导出时未接地断言会自动隔离入 rejected_claims[]"})
            if not _collapse(locator):
                problems.append({"rule": "evidence_locator_empty", "severity": "HARD_ERROR",
                                 "detail": prefix + "evidence.locator 为空"})
            else:
                low = locator.lower()
                if not any(k in low for k in LOCATOR_KEYWORDS) and not re.search(r"\d", locator):
                    problems.append({"rule": "locator_weak", "severity": "ADVISORY_WARN",
                                     "detail": prefix + f"位置 '{locator}' 缺少页码/段落/句子定位"})
            if kind and kind not in EVIDENCE_KIND_VALUES:
                problems.append({"rule": "invalid_evidence_kind", "severity": "HARD_ERROR",
                                 "detail": prefix + f"evidence.kind '{kind}' 不在 {sorted(EVIDENCE_KIND_VALUES)}"})
        else:
            problems.append({"rule": "evidence_not_object", "severity": "HARD_ERROR",
                             "detail": prefix + "evidence 不是对象"})

        for field in ("subject", "object"):
            val = _collapse(a.get(field, "")).lower()
            if val and val in ANAPHORA:
                problems.append({"rule": "anaphoric_entity", "severity": "ADVISORY_WARN",
                                 "detail": prefix + f"{field} '{a.get(field)}' 是指代词，主体可能混淆，需改写为具体实体"})

        if not a.get("confidence_basis"):
            problems.append({"rule": "confidence_basis_missing", "severity": "ADVISORY_WARN",
                             "detail": prefix + "缺少 confidence_basis，置信依据不可复核"})

        if aid is not None:
            key = (_collapse(a.get("subject", "")).lower(), relation,
                   _collapse(a.get("object", "")).lower(), _collapse(conditions).lower())
            near_key = key[:3]
            if key in seen:
                problems.append({"rule": "duplicate_assertion", "severity": "HARD_ERROR",
                                 "detail": prefix + f"与断言 {seen[key]} 完全重复（subject/relation/object/conditions 相同）"})
            else:
                seen[key] = aid
                if near_key in near_dup and near_dup[near_key] != aid:
                    problems.append({"rule": "near_duplicate", "severity": "ADVISORY_WARN",
                                     "detail": prefix + f"与断言 {near_dup[near_key]} 疑似重复，仅限定条件不同，请确认是否应合并"})
                else:
                    near_dup[near_key] = aid

    stats["hard_errors"] = sum(1 for p in problems if p["severity"] == "HARD_ERROR")
    stats["critical_reviews"] = sum(1 for p in problems if p["severity"] == "CRITICAL_REVIEW")
    stats["advisory_warnings"] = sum(1 for p in problems if p["severity"] == "ADVISORY_WARN")
    return problems, stats


def main():
    ap = argparse.ArgumentParser(
        description="Two-level deterministic quality checks for the Nanopublication assertion export.")
    ap.add_argument("assertions", help="assertions JSON file to check (accepts assertions/claims/nanopublications key)")
    ap.add_argument("--source", default=None,
                    help="source text file for evidence grounding (lenient substring check)")
    ap.add_argument("--vocab", default=None,
                    help="relation vocabulary JSON; default: ../resources/relation_vocab.json")
    ap.add_argument("--out", default=None, help="write qa_report JSON here instead of stdout")
    args = ap.parse_args()

    if not os.path.isfile(args.assertions):
        print(json.dumps({"error": f"assertions not found: {args.assertions}"},
                         ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

    vocab_path = args.vocab or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "resources", "relation_vocab.json")
    if not os.path.isfile(vocab_path):
        print(json.dumps({"error": f"vocab not found: {vocab_path}"},
                         ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

    source_text = None
    if args.source:
        if not os.path.isfile(args.source):
            print(json.dumps({"error": f"source not found: {args.source}"},
                             ensure_ascii=False), file=sys.stderr)
            sys.exit(1)
        with open(args.source, "r", encoding=UTF8) as fh:
            source_text = fh.read()

    try:
        doc = load_json(args.assertions)
        relation_values = load_vocab(vocab_path)
        problems, stats = check_assertions(doc, source_text, relation_values)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

    report = {
        "checked": os.path.abspath(args.assertions),
        "vocab": os.path.abspath(vocab_path),
        "source": os.path.abspath(args.source) if args.source else None,
        "valid": stats["hard_errors"] == 0,
        "problems": problems,
        "stats": stats,
    }
    text_out = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding=UTF8) as fh:
            fh.write(text_out)
        print(json.dumps({"status": "checked", "valid": report["valid"],
                          "hard_errors": stats["hard_errors"],
                          "critical_reviews": stats["critical_reviews"],
                          "advisory_warnings": stats["advisory_warnings"],
                          "path": args.out}, ensure_ascii=False))
    else:
        sys.stdout.write(text_out)
    sys.exit(0 if report["valid"] else 1)


if __name__ == "__main__":
    main()
