#!/usr/bin/env python3
"""Nanopublication toolkit: fault-tolerant assertion grounding + TriG/JSON-LD export.

One deterministic engine for the "阅读14｜Nanopublication" Skill. Subcommands:

  probe       --input-dir /input [--case /input/case.json]
      Detect real input files (PDF/MD/TXT/JSON/JATS XML/.bib/.ris/.tex/.yaml) and
      recommend the next commands. Never assumes one filename.

  export|build --result /app/output/result.json [--source /app/work/source.txt]
               [--out-dir /app/output] [--curator ...] [--namespace ...]
               [--trusty-id ...] [--predicate-map ...] [--skip-grounding]
      Read result.json directly (auto-detects "nanopublications"/"claims"/"assertions"),
      ground each claim's evidence quote against the source text (lenient: cross-line
      hyphenation, Greek letters, sub/superscripts), isolate ungrounded claims into
      rejected_claims[], and serialize the valid ones as a canonical four-named-graph
      TriG file + JSON-LD 1.1. Then runs the same checks as audit-trig and writes a
      summary. Exit code 1 only when the TriG itself is structurally broken.

  audit-trig  nanopub.trig
      Check brace balance, exactly four non-empty named graphs (Head/assertion/
      provenance/pubinfo), prefix completeness and curator/provenance role isolation.
      HARD_ERROR -> exit 1; CRITICAL_REVIEW / ADVISORY_WARN -> exit 0 (never delete).

  self-test
      Run on an inline synthetic example and verify every stage end-to-end.

Role isolation is enforced: the top-level curator is only written to :pubinfo
(pav:createdBy); paper authors and source DOI live only in :provenance
(prov:wasDerivedFrom / dct:source / schema:author).
"""
import argparse
import json
import os
import re
import sys
import unicodedata

UTF8 = "utf-8"

NP_NS = "http://www.nanopub.org/nschema#"
PREFIXES = {
    "": None,  # resolved at serialization time to the nanopub base IRI
    "np": NP_NS,
    "prov": "http://www.w3.org/ns/prov#",
    "pav": "http://purl.org/pav/",
    "dct": "http://purl.org/dc/terms/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "schema": "https://schema.org/",
    "ro": "http://purl.obolibrary.org/obo/",
    "biolink": "https://w3id.org/biolink/vocab/",
    "sio": "http://semanticscience.org/resource/",
    "cito": "http://purl.org/spar/cito/",
    "ex": "http://example.org/entity/",
}

GRAPH_NAMES = ["Head", "assertion", "provenance", "pubinfo"]
DEFAULT_NAMESPACE = "http://example.org/nanopub/"
DEFAULT_TRUSTY_ID = "EXAMPLE_NANOPUB"
DEFAULT_CURATOR = "Nanopub extraction agent"

# --------------------------------------------------------------------------- #
# small JSON / file helpers
# --------------------------------------------------------------------------- #
def jdump(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def load_json(path):
    with open(path, "r", encoding=UTF8) as fh:
        return json.load(fh)


def read_text(path):
    with open(path, "r", encoding=UTF8) as fh:
        return fh.read()


# --------------------------------------------------------------------------- #
# input probing
# --------------------------------------------------------------------------- #
def cmd_probe(args):
    report = {"case": None, "files": [], "route": {}}
    if os.path.isfile(args.case):
        try:
            case = load_json(args.case)
            contract = case.get("output_contract") if isinstance(case, dict) else None
            report["case"] = {
                "case_id": case.get("case_id") if isinstance(case, dict) else None,
                "top_level_keys": sorted(case.keys()) if isinstance(case, dict) else [],
                "output_contract_keys": sorted(contract.keys()) if isinstance(contract, dict) else None,
            }
        except Exception as exc:  # noqa: BLE001
            report["case"] = {"error": f"{type(exc).__name__}: {exc}"}
    else:
        report["case"] = {"error": f"case.json not found: {args.case}"}

    if os.path.isdir(args.input_dir):
        for dirpath, dirnames, filenames in os.walk(args.input_dir):
            dirnames.sort()
            for fn in sorted(filenames):
                full = os.path.join(dirpath, fn)
                ext = os.path.splitext(fn)[1].lower()
                report["files"].append({
                    "path": full,
                    "rel": os.path.relpath(full, args.input_dir),
                    "bytes": os.path.getsize(full) if os.path.isfile(full) else -1,
                    "ext": ext,
                })
    report["route"] = recommend_route(report["files"])
    print(json.dumps(report, ensure_ascii=False, indent=2))


def recommend_route(files):
    exts = sorted({f.get("ext", "") for f in files})
    route = {
        "inspect": "python /skills/weekly-skill/scripts/nanopub_toolkit.py probe --input-dir /input --case /input/case.json",
        "prepare_text": None,
        "split_units": None,
        "write_result": "DeepSeek 直接写 /app/output/result.json（逐字段覆盖 output_contract，含 assertions/claims 数组与 sources/uncertainty/change_records）",
        "export": "python /skills/weekly-skill/scripts/nanopub_toolkit.py export --result /app/output/result.json --source /app/work/source.txt --out-dir /app/output",
        "verify_contract": "python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json",
    }
    if ".pdf" in exts:
        route["prepare_text"] = "python /skills/weekly-skill/scripts/harbor_case.py extract-pdf <pdf路径> --out /app/work/source.txt"
    elif exts:
        route["prepare_text"] = "把 /input 下真实文本材料(.txt/.md/.json/.xml/.bib/.ris/.tex/.yaml)复制/合并到 /app/work/source.txt（不重写内容）"
    else:
        route["prepare_text"] = "[NO_TEXT_INPUT] 未发现可读文本材料；按 case.json 材料提示定位文件"
    if any(e in exts for e in (".txt", ".md", ".json", ".xml", ".bib", ".ris", ".tex", ".yaml")) or ".pdf" in exts:
        route["split_units"] = "python /skills/weekly-skill/scripts/nano_split.py /app/work/source.txt --out /app/work/units.json   # 可选：只切位置坐标，不产出断言内容"
    return route


# --------------------------------------------------------------------------- #
# result.json adaptive unpacking
# --------------------------------------------------------------------------- #
CLAIM_KEYS = ("nanopublications", "claims", "assertions")


def find_claims(doc):
    """Return (claims_list, source_key) for the first recognized array shape."""
    if not isinstance(doc, dict):
        return None, None
    for key in CLAIM_KEYS:
        if isinstance(doc.get(key), list):
            return doc[key], key
    # nested: {"nanopublication": {...}} or {"result": {...}}
    for wrapper in ("nanopublication", "result", "data"):
        inner = doc.get(wrapper)
        if isinstance(inner, dict):
            found, key = find_claims(inner)
            if found is not None:
                return found, key
    # a single dict-shaped nanopublication whose assertions are nested
    for key in CLAIM_KEYS:
        v = doc.get(key)
        if isinstance(v, dict):
            for inner_key in CLAIM_KEYS:
                if isinstance(v.get(inner_key), list):
                    return v[inner_key], f"{key}.{inner_key}"
    return None, None


def get_sources(doc):
    sources = []
    if isinstance(doc, dict):
        for key in ("sources", "source", "metadata", "bibliography"):
            v = doc.get(key)
            if isinstance(v, list):
                sources = v
                break
            if isinstance(v, dict):
                sources = [v]
                break
    return [s for s in sources if isinstance(s, dict)]


# --------------------------------------------------------------------------- #
# lenient citation grounding
# --------------------------------------------------------------------------- #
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


def normalize_for_grounding(text):
    """Lenient text normalization for citation grounding (never edits the source)."""
    t = unicodedata.normalize("NFKC", text or "")
    for a, b in _LIGATURES.items():
        t = t.replace(a, b)
    t = t.translate(_SUPERSCRIPT).translate(_SUBSCRIPT)
    for g, name in _GREEK.items():
        t = t.replace(g, name)
    # de-hyphenate across soft/line breaks: "anti-\ntumor" -> "antitumor"
    t = re.sub(r"-\s*\n\s*", "", t)
    t = re.sub(r"-\s+", "-", t)
    t = t.lower()
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def _tokens(text):
    return [t for t in re.split(r"[^a-z0-9]+", text or "") if t]


def _grounding_verdict(quote, source):
    """Return (verdict, overlap) where verdict in grounded|needs_review|ungrounded."""
    q = normalize_for_grounding(quote).strip()
    s = normalize_for_grounding(source)
    if not q:
        return "ungrounded", 0.0
    if q in s:
        return "grounded", 1.0
    qt = _tokens(q)
    st = _tokens(s)
    if not qt:
        return "ungrounded", 0.0
    # short quotes require exact (lenient) match: fuzzy overlap is meaningless
    if len(qt) < 4:
        return ("ungrounded", 0.0) if q not in s else ("grounded", 1.0)
    best = 0.0
    for i in range(max(1, len(st) - len(qt) + 1)):
        window = st[i:i + len(qt)]
        if not window:
            continue
        hit = sum(1 for a, b in zip(qt, window) if a == b)
        best = max(best, hit / len(qt))
    if best >= 0.75:
        return "grounded", best
    if best >= 0.5:
        return "needs_review", best
    return "ungrounded", best


def load_source(args, doc):
    """Source text from --source, result.json hint, or /app/work/source.txt."""
    if args.source and os.path.isfile(args.source):
        return read_text(args.source), args.source
    if isinstance(doc, dict):
        for hint in ("source_text", "fulltext", "material_text"):
            if isinstance(doc.get(hint), str) and doc[hint].strip():
                return doc[hint], "<result.json>"
        for s in get_sources(doc):
            for k in ("text", "content", "material_text"):
                if isinstance(s.get(k), str) and s[k].strip():
                    return s[k], "<result.json source>"
    for p in ("/app/work/source.txt", "/app/output/source.txt"):
        if os.path.isfile(p):
            return read_text(p), p
    return None, None


# --------------------------------------------------------------------------- #
# TriG / JSON-LD serialization
# --------------------------------------------------------------------------- #
def slugify(text, maxlen=48):
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")
    if not s:
        s = "entity"
    return s[:maxlen] or "entity"


def resolve_prefix(pfx):
    if pfx == "":
        return None
    return PREFIXES.get(pfx)


def expand_curie(curie):
    if curie.startswith("<") and curie.endswith(">"):
        return curie[1:-1]
    if ":" in curie:
        pfx, local = curie.split(":", 1)
        base = resolve_prefix(pfx)
        if base:
            return base + local
        # unknown prefix; keep as literal but audit will flag it
        return curie
    return curie


class IriRegistry:
    def __init__(self, base):
        self.base = base
        self.slug2iri = {}
        self.used = set()

    def entity(self, label):
        label = (label or "").strip()
        key = label.lower()
        if key in self.slug2iri:
            return self.slug2iri[key]
        cand = f"{self.base}entity/{slugify(label)}"
        if cand in self.used:
            cand = f"{cand}_{abs(hash(key)) % 100000}"
        self.used.add(cand)
        self.slug2iri[key] = cand
        return cand


def claim_fields(claim):
    subject = str(claim.get("subject") or claim.get("subj") or "unknown")
    predicate = str(claim.get("predicate") or claim.get("verb") or claim.get("relation") or "associated_with")
    obj = str(claim.get("object") or claim.get("obj") or "unknown")
    relation = str(claim.get("relation") or claim.get("predicate_uri") or "other")
    qualifier = claim.get("qualifier") or claim.get("conditions") or ""
    return subject, predicate, obj, relation, qualifier


def resolve_relation_iri(relation, predicate_map):
    """Map a relation value to a controlled IRI, with permissive fallback."""
    if relation.startswith("<") and relation.endswith(">"):
        return relation[1:-1], "explicit-iri"
    if ":" in relation and resolve_prefix(relation.split(":", 1)[0]):
        return expand_curie(relation), "explicit-curie"
    if isinstance(predicate_map, dict):
        mapping = (predicate_map.get("map") or {}).get(relation)
        if mapping:
            return expand_curie(mapping["predicate"]), mapping.get("label", relation)
    # permissive fallback: schema:mentions; caller may still warn
    return expand_curie("schema:mentions"), "mentions (fallback)"


def serialize_trig(doc, args, source_text, predicate_map):
    base = args.namespace.rstrip("/#") + "/" + args.trusty_id.strip("/") + "/"
    reg = IriRegistry(base)
    claims, claims_key = find_claims(doc)
    sources = get_sources(doc)
    curator = str(args.curator or doc.get("curator") or doc.get("extracted_by") or DEFAULT_CURATOR)
    accepted = []
    rejected = []
    for idx, claim in enumerate(claims or [], start=1):
        subject, predicate, obj, relation, qualifier = claim_fields(claim)
        evidence = claim.get("evidence") if isinstance(claim.get("evidence"), dict) else {}
        quote = evidence.get("quote") or ""
        verdict, overlap = "skipped", 0.0
        if not args.skip_grounding and source_text is not None:
            verdict, overlap = _grounding_verdict(quote, source_text)
        if verdict == "ungrounded":
            rejected.append({"claim": claim, "reason": "evidence_not_grounded",
                             "detail": "证据片段在来源文本中找不到（跨行连字符/希腊字母/上下标已宽容归一后仍不匹配）",
                             "overlap": round(overlap, 3)})
            continue
        if verdict == "needs_review":
            claim = dict(claim)
            claim.setdefault("grounding_warning", "needs_review")
        accepted.append((idx, claim, subject, predicate, obj, relation, qualifier, quote, verdict, overlap))

    lines = []
    for pfx, uri in PREFIXES.items():
        if pfx == "":
            continue
        lines.append(f"@prefix {pfx}: <{uri}> .")
    lines.append(f"@prefix : <{base}> .")
    lines.append("")

    # :Head graph
    lines.append(":Head {")
    lines.append("    : np:Nanopublication .")
    lines.append("    : np:hasAssertion :assertion .")
    lines.append("    : np:hasProvenance :provenance .")
    lines.append("    : np:hasPublicationInfo :pubinfo .")
    lines.append("}")
    lines.append("")

    # :assertion graph
    lines.append(":assertion {")
    if not accepted:
        lines.append("    # no grounded assertions (all claims were rejected)")
    for idx, claim, subject, predicate, obj, relation, qualifier, quote, verdict, overlap in accepted:
        s_iri = reg.entity(subject)
        o_iri = reg.entity(obj)
        p_iri, p_label = resolve_relation_iri(relation, predicate_map)
        cid = claim.get("id") or f"claim{idx}"
        c_iri = f"{base}claim/{slugify(cid)}"
        lines.append(f"    <{s_iri}> <{p_iri}> <{o_iri}> .")
        lines.append(f"    <{c_iri}> a schema:Claim .")
        lines.append(f"    <{c_iri}> schema:name {json.dumps(f'{subject} {predicate} {obj}', ensure_ascii=False)} .")
        if qualifier:
            lines.append(f"    <{c_iri}> sio:SIO_000008 {json.dumps(str(qualifier), ensure_ascii=False)} .")
        if quote:
            lines.append(f"    <{c_iri}> prov:wasDerivedFrom <{base}evidence/{slugify(cid)}> .")
            lines.append(f"    <{base}evidence/{slugify(cid)}> rdf:value {json.dumps(quote, ensure_ascii=False)} .")
    lines.append("}")
    lines.append("")

    # :provenance graph (paper authors + source DOI only; curator excluded)
    lines.append(":provenance {")
    lines.append("    :assertion prov:wasDerivedFrom :paper .")
    for s in sources:
        doi = None
        ids = s.get("identifiers") or s.get("identifier") or {}
        if isinstance(ids, dict):
            doi = ids.get("doi") or ids.get("DOI")
        else:
            doi = s.get("doi") or s.get("DOI")
        if doi:
            lines.append(f"    :paper dct:source <https://doi.org/{str(doi)}> .")
        title = s.get("title")
        if title:
            lines.append(f"    :paper dct:title {json.dumps(str(title), ensure_ascii=False)} .")
        authors = s.get("authors") or s.get("author") or []
        if isinstance(authors, str):
            authors = [authors]
        for a in authors:
            lines.append(f"    :paper schema:author {json.dumps(str(a), ensure_ascii=False)} .")
        year = s.get("year")
        if year:
            lines.append(f"    :paper dct:issued {json.dumps(str(year), ensure_ascii=False)} .")
        path = s.get("material_path") or s.get("path")
        if path:
            lines.append(f"    :paper foaf:page {json.dumps(str(path), ensure_ascii=False)} .")
    lines.append("}")
    lines.append("")

    # :pubinfo graph (curator only)
    lines.append(":pubinfo {")
    lines.append(f"    : pav:createdBy {json.dumps(curator, ensure_ascii=False)} .")
    created = doc.get("created_at") or doc.get("timestamp") or "not_reported"
    lines.append(f"    : dct:created {json.dumps(str(created), ensure_ascii=False)} .")
    lines.append("}")
    lines.append("")

    trig = "\n".join(lines) + "\n"
    return trig, accepted, rejected, base


def serialize_jsonld(doc, args, accepted, base):
    reg = IriRegistry(base)
    pred_map = load_json(args.predicate_map)

    def node(iri, **props):
        d = {"@id": iri}
        d.update(props)
        return d

    head = node(base, **{
        "@type": NP_NS + "Nanopublication",
        NP_NS + "hasAssertion": {"@id": base + "assertion"},
        NP_NS + "hasProvenance": {"@id": base + "provenance"},
        NP_NS + "hasPublicationInfo": {"@id": base + "pubinfo"},
    })

    assertion_graph = []
    for idx, claim, subject, predicate, obj, relation, qualifier, quote, verdict, overlap in accepted:
        s_iri = reg.entity(subject)
        o_iri = reg.entity(obj)
        p_iri, p_label = resolve_relation_iri(relation, pred_map)
        claim_node = node(base + f"claim/{slugify(claim.get('id') or f'claim{idx}')}",
                          **{
                              "@type": "https://schema.org/Claim",
                              "https://schema.org/name": f"{subject} {predicate} {obj}",
                          })
        if qualifier:
            claim_node["http://semanticscience.org/resource/SIO_000008"] = str(qualifier)
        if quote:
            claim_node["http://www.w3.org/ns/prov#wasDerivedFrom"] = {"@id": base + f"evidence/{slugify(claim.get('id') or f'claim{idx}')}"}
        assertion_graph.append(node(s_iri, **{p_iri: {"@id": o_iri}}))
        assertion_graph.append(claim_node)
    assertion = node(base + "assertion", **{"@graph": assertion_graph})

    provenance_graph = []
    provenance_graph.append(node(base + "assertion", **{
        "http://www.w3.org/ns/prov#wasDerivedFrom": {"@id": base + "paper"},
    }))
    paper = node(base + "paper")
    sources = get_sources(doc)
    for s in sources:
        ids = s.get("identifiers") or s.get("identifier") or {}
        if isinstance(ids, dict):
            doi = ids.get("doi") or ids.get("DOI")
        else:
            doi = s.get("doi") or s.get("DOI")
        if doi:
            paper["http://purl.org/dc/terms/source"] = {"@id": f"https://doi.org/{doi}"}
        if s.get("title"):
            paper["http://purl.org/dc/terms/title"] = str(s["title"])
        authors = s.get("authors") or s.get("author") or []
        if isinstance(authors, str):
            authors = [authors]
        if authors:
            paper["https://schema.org/author"] = [{"@value": str(a)} for a in authors]
        if s.get("year"):
            paper["http://purl.org/dc/terms/issued"] = str(s["year"])
    provenance_graph.append(paper)
    provenance = node(base + "provenance", **{"@graph": provenance_graph})

    curator = str(args.curator or doc.get("curator") or doc.get("extracted_by") or DEFAULT_CURATOR)
    pubinfo = node(base + "pubinfo", **{
        "http://purl.org/pav/createdBy": curator,
        "http://purl.org/dc/terms/created": doc.get("created_at") or doc.get("timestamp") or "not_reported",
    })

    context = {p: PREFIXES[p] for p in ("np", "prov", "pav", "dct", "rdf", "rdfs", "xsd",
                                        "foaf", "schema", "ro", "biolink", "sio", "cito", "ex")}
    return {"@context": context, "@graph": [head, assertion, provenance, pubinfo]}


# --------------------------------------------------------------------------- #
# audit-trig (shared by export and standalone subcommand)
# --------------------------------------------------------------------------- #
def audit_trig(trig_text):
    problems = []
    stats = {"graphs": {}, "prefixes": []}
    # brace balance
    balance = 0
    for i, ch in enumerate(trig_text):
        if ch == "{":
            balance += 1
        elif ch == "}":
            balance -= 1
        if balance < 0:
            problems.append({"rule": "brace_mismatch", "severity": "HARD_ERROR",
                             "detail": f"第 {i} 字符处出现多余的右大括号"})
            break
    if balance != 0 and not any(p["rule"] == "brace_mismatch" for p in problems):
        problems.append({"rule": "brace_mismatch", "severity": "HARD_ERROR",
                         "detail": f"大括号不平衡：净 {balance:+d}"})

    # graph blocks
    for name in GRAPH_NAMES:
        m = re.search(rf":{name}\s*\{{(.*?)\}}", trig_text, re.S)
        if not m:
            problems.append({"rule": "missing_graph", "severity": "HARD_ERROR",
                             "detail": f"缺少命名图 :{name}"})
            stats["graphs"][name] = 0
            continue
        body = m.group(1)
        triples = [ln for ln in body.splitlines()
                   if ln.strip() and not ln.strip().startswith("#") and "." in ln]
        stats["graphs"][name] = len(triples)
        if not triples:
            problems.append({"rule": "empty_graph", "severity": "HARD_ERROR",
                             "detail": f"命名图 :{name} 为空"})

    # prefixes: collect @prefix lines before first graph
    header = trig_text.split("{")[0] if "{" in trig_text else trig_text
    declared = set(re.findall(r"@prefix\s+([A-Za-z0-9_]*)\s*:", header))
    stats["prefixes"] = sorted(declared)
    used = set(re.findall(r"\b([A-Za-z0-9_]+):", trig_text))
    missing = {u for u in used if u not in declared and u not in ("http", "https", "doi", "urn", "purl")}
    if missing:
        problems.append({"rule": "undeclared_prefix", "severity": "HARD_ERROR",
                         "detail": f"使用了未声明前缀: {sorted(missing)}"})

    # role isolation: curator must not leak into provenance
    cur = re.search(r"pav:createdBy\s+(?:\"([^\"]*)\"|'([^']*)')", trig_text)
    curator_name = (cur.group(1) or cur.group(2)) if cur else None
    prov_block = re.search(r":provenance\s*\{(.*?)\}", trig_text, re.S)
    if prov_block and curator_name and curator_name in prov_block.group(1):
        problems.append({"rule": "curator_in_provenance", "severity": "CRITICAL_REVIEW",
                         "detail": "curator 名称出现在 :provenance（应只在 :pubinfo）"})

    # provenance must contain the paper grounding predicates
    prov_body = (prov_block.group(1) if prov_block else "")
    if "wasDerivedFrom" not in prov_body and "wasDerivedFrom" not in trig_text.split(":provenance")[-1]:
        problems.append({"rule": "provenance_not_grounded", "severity": "CRITICAL_REVIEW",
                         "detail": ":provenance 缺少 prov:wasDerivedFrom 回源"})

    hard = sum(1 for p in problems if p["severity"] == "HARD_ERROR")
    critical = sum(1 for p in problems if p["severity"] == "CRITICAL_REVIEW")
    advisory = sum(1 for p in problems if p["severity"] == "ADVISORY_WARN")
    return {"valid": hard == 0, "problems": problems, "stats": stats,
            "hard_errors": hard, "critical_reviews": critical, "advisory_warnings": advisory}


def cmd_audit_trig(args):
    if not os.path.isfile(args.trig):
        print(json.dumps({"error": f"trig not found: {args.trig}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    report = audit_trig(read_text(args.trig))
    report["checked"] = os.path.abspath(args.trig)
    text_out = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        jdump(report, args.out)
        print(json.dumps({"status": "audited", "valid": report["valid"],
                          "hard_errors": report["hard_errors"],
                          "path": args.out}, ensure_ascii=False))
    else:
        sys.stdout.write(text_out)
    sys.exit(0 if report["valid"] else 1)


# --------------------------------------------------------------------------- #
# export / build
# --------------------------------------------------------------------------- #
def cmd_export(args):
    if not os.path.isfile(args.result):
        print(json.dumps({"error": f"result.json not found: {args.result}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    doc = load_json(args.result)
    predicate_map = load_json(args.predicate_map)

    claims, claims_key = find_claims(doc)
    if not claims:
        print(json.dumps({"error": "result.json 未找到可识别的 nanopublications/claims/assertions 数组"},
                         ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

    source_text, source_path = load_source(args, doc)
    trig, accepted, rejected, base = serialize_trig(doc, args, source_text, predicate_map)

    os.makedirs(args.out_dir, exist_ok=True)
    trig_path = os.path.join(args.out_dir, "nanopub.trig")
    jsonld_path = os.path.join(args.out_dir, "nanopub.jsonld")
    rejected_path = os.path.join(args.out_dir, "rejected_claims.json")
    audit_path = os.path.join(args.out_dir, "nanopub_audit.json")

    with open(trig_path, "w", encoding=UTF8) as fh:
        fh.write(trig)
    jsonld_doc = serialize_jsonld(doc, args, accepted, base)
    with open(jsonld_path, "w", encoding=UTF8) as fh:
        json.dump(jsonld_doc, fh, ensure_ascii=False, indent=2)
    jdump({"rejected_claims": rejected, "count": len(rejected)}, rejected_path)

    audit = audit_trig(trig)
    audit.update({
        "result": os.path.abspath(args.result),
        "claims_key": claims_key,
        "claims_total": len(claims),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "grounding_source": source_path,
        "base": base,
        "artifacts": {
            "trig": trig_path,
            "jsonld": jsonld_path,
            "rejected_claims": rejected_path,
        },
    })
    jdump(audit, audit_path)

    summary = {
        "status": "built" if audit["valid"] else "built_with_hard_errors",
        "claims_total": len(claims),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "grounding_source": source_path,
        "hard_errors": audit["hard_errors"],
        "critical_reviews": audit["critical_reviews"],
        "advisory_warnings": audit["advisory_warnings"],
        "artifacts": audit["artifacts"],
        "audit_report": audit_path,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sys.exit(0 if audit["valid"] else 1)


# --------------------------------------------------------------------------- #
# self-test
# --------------------------------------------------------------------------- #
def cmd_self_test(args):
    import tempfile
    tmp = tempfile.mkdtemp(prefix="nanopub_selftest_")
    source = ("Inhibitor X significantly inhibited tumor growth in A549 cells (p<0.05). "
              "The effect was observed in vitro. α-synuclein levels decreased after treatment.")
    result = {
        "case_id": "EXAMPLE-CASE-000",
        "status": "partial",
        "sources": [{
            "id": "s1", "title": "Example Study", "authors": ["Alice Author", "Bob Author"],
            "year": 2023, "identifiers": {"doi": "10.1234/example.2023"},
            "material_path": "/input/example.pdf",
        }],
        "assertions": [
            {"id": "a1", "source_id": "s1", "subject": "Inhibitor X",
             "predicate": "inhibits", "object": "tumor growth", "relation": "inhibits",
             "qualifier": "in A549 cells", "evidence": {"quote": "Inhibitor X significantly inhibited tumor growth in A549 cells",
                                                        "locator": "p1 / para1 / sent1", "kind": "direct"},
             "status": "reported", "evidence_type": "direct_evidence",
             "conditions": "in A549 cells (in vitro)"},
            {"id": "a2", "source_id": "s1", "subject": "α-synuclein",
             "predicate": "decreases", "object": "levels", "relation": "decreases",
             "qualifier": "after treatment", "evidence": {"quote": "alpha-synuclein levels decreased after treatment",
                                                          "locator": "p1 / para1 / sent2", "kind": "direct"},
             "status": "reported", "evidence_type": "direct_evidence", "conditions": "after treatment"},
            {"id": "a3", "source_id": "s1", "subject": "Not in paper",
             "predicate": "causes", "object": "hallucinated effect", "relation": "causes",
             "qualifier": "", "evidence": {"quote": "this sentence is not present in the source",
                                           "locator": "p1", "kind": "direct"},
             "status": "reported"},
        ],
        "uncertainty": [], "change_records": [{"action": "self-test", "reason": "synthetic"}],
    }
    out_dir = os.path.join(tmp, "out")
    args.result = os.path.join(tmp, "result.json")
    args.out_dir = out_dir
    args.source = os.path.join(tmp, "source.txt")
    args.curator = "SelfTest Curator"
    args.namespace = DEFAULT_NAMESPACE
    args.trusty_id = "SELFTEST_NP"
    args.predicate_map = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                      "..", "resources", "predicate_map.json")
    args.skip_grounding = False
    jdump(result, args.result)
    with open(args.source, "w", encoding=UTF8) as fh:
        fh.write(source)
    doc = load_json(args.result)
    source_text, _ = load_source(args, doc)
    predicate_map = load_json(args.predicate_map)
    trig, accepted, rejected, base = serialize_trig(doc, args, source_text, predicate_map)
    audit = audit_trig(trig)
    jsonld_doc = serialize_jsonld(doc, args, accepted, base)
    report = {
        "selftest": "ok",
        "claims_total": len(find_claims(doc)[0]),
        "accepted": len(accepted),
        "rejected": len(rejected),
        "audit_valid": audit["valid"],
        "hard_errors": audit["hard_errors"],
        "jsonld_graphs": len(jsonld_doc.get("@graph", [])),
        "triG_bytes": len(trig.encode("utf-8")),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["audit_valid"] and report["rejected"] >= 1 else 1)


def main():
    ap = argparse.ArgumentParser(
        description="Nanopublication toolkit: assertion grounding + TriG/JSON-LD export + audit.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("probe", help="probe /input files and recommend route")
    p.add_argument("--input-dir", default="/input")
    p.add_argument("--case", default="/input/case.json")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("export", help="ground claims and export TriG + JSON-LD 1.1")
    p.add_argument("--result", default="/app/output/result.json")
    p.add_argument("--source", default=None)
    p.add_argument("--out-dir", default="/app/output")
    p.add_argument("--curator", default=None)
    p.add_argument("--namespace", default=DEFAULT_NAMESPACE)
    p.add_argument("--trusty-id", default=DEFAULT_TRUSTY_ID)
    p.add_argument("--predicate-map",
                   default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                        "..", "resources", "predicate_map.json"))
    p.add_argument("--skip-grounding", action="store_true")
    p.set_defaults(func=cmd_export)

    b = sub.add_parser("build", help="alias of export: ground claims and export TriG + JSON-LD 1.1")
    b.add_argument("--result", default="/app/output/result.json")
    b.add_argument("--source", default=None)
    b.add_argument("--out-dir", default="/app/output")
    b.add_argument("--curator", default=None)
    b.add_argument("--namespace", default=DEFAULT_NAMESPACE)
    b.add_argument("--trusty-id", default=DEFAULT_TRUSTY_ID)
    b.add_argument("--predicate-map",
                   default=os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                        "..", "resources", "predicate_map.json"))
    b.add_argument("--skip-grounding", action="store_true")
    b.set_defaults(func=cmd_export)

    p = sub.add_parser("audit-trig", help="audit a TriG file (brace balance, graphs, prefixes, roles)")
    p.add_argument("trig")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_audit_trig)

    p = sub.add_parser("self-test", help="run an inline synthetic end-to-end test")
    p.set_defaults(func=cmd_self_test)

    args = ap.parse_args()
    try:
        rc = args.func(args)
        sys.exit(0 if rc is None else rc)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
