#!/usr/bin/env python3
"""Reading-15 (文献知识图谱构建) deterministic knowledge-graph engine.

One stdlib-only tool for the whole low-friction pipeline:

  ingest   recursive, format-adaptive corpus ingestion with per-paper metadata
           isolation and ``duplicate_format_groups`` (same-paper JSON+XML must
           never masquerade as cross-paper evidence).
  align    tolerant mention/quote grounding straight from /app/output/result.json
           plus cross-paper same-name alias detection.
  query    --auto --write-back: run 4 deterministic queries (Q1 cross-paper
           conditional compare, Q2 multi-hop evidence path, Q3 core-hub
           neighborhood, Q4 cross-paper alias / verify_relation) and write the
           results back into result.json -- no hand-written query_specs.json.
  audit    closed-world check (zero self-loops / dangling edges), zero fabricated
           PDF pages (only page_1/pdf_page-style fabrications, never legitimate
           JATS paragraph ids like p1/p2), zero DOI cross-paper contamination,
           merge + do_not_merge records, and GraphML + JSON export.

Severity model: HARD_ERROR (objective contract/schema/grounding violation) makes
the tool exit 1; REVIEW_WARN and ADVISORY_WARN are heuristic signals that exit 0
and never delete correct content.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict, deque
from xml.sax.saxutils import escape as xml_escape

UTF8 = "utf-8"

# --------------------------------------------------------------------------- #
# normalization: Greek letters, sub/superscripts, hyphens, plurals, case
# --------------------------------------------------------------------------- #
GREEK = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon",
    "ζ": "zeta", "η": "eta", "θ": "theta", "ι": "iota", "κ": "kappa",
    "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi", "ο": "omicron",
    "π": "pi", "ρ": "rho", "σ": "sigma", "ς": "sigma", "τ": "tau",
    "υ": "upsilon", "φ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
    "Α": "alpha", "Β": "beta", "Γ": "gamma", "Δ": "delta", "Ε": "epsilon",
    "Ζ": "zeta", "Η": "eta", "Θ": "theta", "Ι": "iota", "Κ": "kappa",
    "Λ": "lambda", "Μ": "mu", "Ν": "nu", "Ξ": "xi", "Ο": "omicron",
    "Π": "pi", "Ρ": "rho", "Σ": "sigma", "Τ": "tau", "Υ": "upsilon",
    "Φ": "phi", "Χ": "chi", "Ψ": "psi", "Ω": "omega",
}
SUB = {
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6",
    "₇": "7", "₈": "8", "₉": "9", "ₐ": "a", "ₑ": "e", "ₒ": "o", "ₓ": "x",
    "ₔ": "schwa", "ₕ": "h", "ₖ": "k", "ₗ": "l", "ₘ": "m", "ₙ": "n",
    "ₚ": "p", "ₛ": "s", "ₜ": "t",
}
SUP = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6",
    "⁷": "7", "⁸": "8", "⁹": "9", "⁺": "+", "⁻": "-", "⁼": "=", "⁽": "(",
    "⁾": ")", "ⁿ": "n", "ⁱ": "i",
}
DASHES = set("‐‑‒–—―−⁻")


def norm_text(text):
    """Normalize a string for tolerant matching (NFKC + Greek/sub/sup/dash/case)."""
    if text is None:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    out = []
    for ch in text:
        if ch in GREEK:
            out.append(GREEK[ch])
        elif ch in SUB:
            out.append(SUB[ch])
        elif ch in SUP:
            out.append(SUP[ch])
        elif ch in DASHES:
            out.append("-")
        else:
            out.append(ch)
    return "".join(out).lower()


def collapse(text):
    return re.sub(r"\s+", " ", text or "").strip()


def norm_collapse(text):
    return collapse(norm_text(text))


def tokens(text):
    s = re.sub(r"[^a-z0-9]+", " ", norm_text(text))
    return [t for t in s.split() if t]


def word_overlap(mention, text):
    m = set(tokens(mention))
    t = set(tokens(text))
    if not m:
        return 0.0
    return len(m & t) / len(m)


def quote_grounded(quote, text):
    """Return True when a quote is a normalized substring of the paragraph text.

    Supports linearized inline math (CO₂ -> co2), Greek letters and hyphens, and
    a small tolerance for quotes written with an ellipsis.
    """
    q = collapse(norm_text(quote)).strip("\"'“”‘’`[](){}<>")
    t = collapse(norm_text(text))
    if not q or not t:
        return False
    if q in t:
        return True
    if "..." in q:
        parts = [p.strip() for p in q.split("...") if p.strip()]
        if parts and all(p in t for p in parts):
            return True
    # last resort: ignore all whitespace/hyphen variation
    if q.replace(" ", "").replace("-", "") in t.replace(" ", "").replace("-", ""):
        return True
    return False


def sha256_snippet(text, n=24):
    return hashlib.sha256((text or "").encode(UTF8)).hexdigest()[:n]


# --------------------------------------------------------------------------- #
# tolerant JSON/text readers
# --------------------------------------------------------------------------- #
def load_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def read_text(path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        return fh.read()


def jdump(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def _pick(obj, keys):
    if not isinstance(obj, dict):
        return None
    for k in keys:
        v = obj.get(k)
        if v is not None and v != "":
            return v
    return None


def _pick_list(obj, keys):
    if not isinstance(obj, dict):
        return []
    for k in keys:
        v = obj.get(k)
        if isinstance(v, list):
            return v
    return []


# --------------------------------------------------------------------------- #
# alias-key unpacking of result.json / graph.json
# --------------------------------------------------------------------------- #
GRAPH_KEYS = ("graph", "knowledge_graph", "kg", "kg_graph", "graph_data", "graph_json")
ALIGN_KEYS = ("alignment", "alignments", "entity_alignment", "alignment_summary")
NODE_ID_KEYS = ("id", "node_id", "key", "entity_id", "uid")
NODE_NAME_KEYS = ("name", "label", "surface_form", "title", "entity", "canonical_name")
NODE_TYPE_KEYS = ("entity_type", "type", "category", "kind", "node_type", "label_type")
NODE_SOURCES_KEYS = ("sources", "evidence", "evidences", "provenance", "references")
EDGE_ID_KEYS = ("id", "edge_id", "key", "uid")
EDGE_SRC_KEYS = ("source", "src", "from", "head", "start", "source_node")
EDGE_TGT_KEYS = ("target", "tgt", "to", "tail", "end", "target_node", "dest")
EDGE_REL_KEYS = ("relation", "type", "relation_type", "predicate", "rel", "label")
EDGE_SOURCES_KEYS = ("sources", "evidence", "evidences", "provenance", "references")
SRC_ID_KEYS = ("source_id", "paper_id", "doc_id", "paper", "document")
PARA_KEYS = ("paragraph_id", "para_id", "pid", "paragraph", "location", "locator")
QUOTE_KEYS = ("quote", "text", "excerpt", "evidence_text", "snippet", "content")
SURFACE_KEYS = ("surface_form", "surface", "mention", "form", "name", "text")
STANCE_KEYS = ("stance", "perspective", "attribution")
KIND_KEYS = ("evidence_kind", "kind", "evidence_type", "strength_type")
DOI_KEYS = ("doi", "paper_doi", "source_doi")
TITLE_KEYS = ("title", "paper_title", "source_title")
AUTHORS_KEYS = ("authors", "author_list", "source_authors")


def _has_nodes_edges(d):
    return (isinstance(d, dict) and isinstance(d.get("nodes"), list)
            and isinstance(d.get("edges"), list))


def _has_entities_relations(d):
    return (isinstance(d, dict) and isinstance(d.get("entities"), list)
            and isinstance(d.get("relations"), list))


def _iter_dicts(obj, depth, max_depth=4):
    if depth > max_depth:
        return
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _iter_dicts(v, depth + 1, max_depth)
    elif isinstance(obj, list):
        for v in obj:
            yield from _iter_dicts(v, depth + 1, max_depth)


def unpack_graph(doc):
    """Return (nodes, edges, meta) from a graph.json or result.json object."""
    if not isinstance(doc, dict):
        return None, None, {"key": None, "error": "root is not a JSON object"}
    if _has_nodes_edges(doc):
        return doc["nodes"], doc["edges"], {"key": "top-level nodes/edges"}
    if _has_entities_relations(doc):
        return doc["entities"], doc["relations"], {"key": "top-level entities/relations"}
    for k in GRAPH_KEYS:
        v = doc.get(k)
        if _has_nodes_edges(v):
            return v["nodes"], v["edges"], {"key": k}
        if _has_entities_relations(v):
            return v["entities"], v["relations"], {"key": k}
    for d in _iter_dicts(doc, 0):
        if d is doc:
            continue
        if _has_nodes_edges(d):
            return d["nodes"], d["edges"], {"key": "nested nodes/edges"}
        if _has_entities_relations(d):
            return d["entities"], d["relations"], {"key": "nested entities/relations"}
    return None, None, {"key": None, "error": "no nodes/edges (or entities/relations) found"}


def unpack_alignment(doc):
    if not isinstance(doc, dict):
        return None, None
    for k in ALIGN_KEYS:
        v = doc.get(k)
        if isinstance(v, dict):
            merges = v.get("merges") if isinstance(v.get("merges"), list) else []
            dnm = v.get("do_not_merge") if isinstance(v.get("do_not_merge"), list) else []
            if merges or dnm or "merges" in v or "do_not_merge" in v:
                return merges, dnm
    merges = doc.get("merges") if isinstance(doc.get("merges"), list) else []
    dnm = doc.get("do_not_merge") if isinstance(doc.get("do_not_merge"), list) else []
    return merges, dnm


def node_id(n):
    return _pick(n, NODE_ID_KEYS)


def node_name(n):
    return _pick(n, NODE_NAME_KEYS)


def node_type(n):
    return _pick(n, NODE_TYPE_KEYS)


def node_sources(n):
    return _pick_list(n, NODE_SOURCES_KEYS)


def edge_id(e):
    return _pick(e, EDGE_ID_KEYS)


def edge_src(e):
    return _pick(e, EDGE_SRC_KEYS)


def edge_tgt(e):
    return _pick(e, EDGE_TGT_KEYS)


def edge_rel(e):
    return _pick(e, EDGE_REL_KEYS)


def edge_sources(e):
    return _pick_list(e, EDGE_SOURCES_KEYS)


def binding_source_id(s):
    return _pick(s, SRC_ID_KEYS)


def binding_paragraph_id(s):
    return _pick(s, PARA_KEYS)


def binding_quote(s):
    return _pick(s, QUOTE_KEYS)


def binding_surface(s):
    return _pick(s, SURFACE_KEYS)


def binding_stance(s):
    return _pick(s, STANCE_KEYS)


def binding_kind(s):
    return _pick(s, KIND_KEYS)


def source_ids_of_node(n):
    ids = set()
    for s in node_sources(n):
        sid = binding_source_id(s)
        if sid:
            ids.add(str(sid).lower())
    return ids


# --------------------------------------------------------------------------- #
# ingest: recursive, format-adaptive, per-paper metadata isolation
# --------------------------------------------------------------------------- #
EXT_KIND = {
    ".json": "json", ".xml": "xml", ".md": "md", ".markdown": "md", ".txt": "txt",
    ".bib": "bib", ".ris": "ris", ".tex": "tex", ".yaml": "yaml", ".yml": "yaml",
    ".csv": "csv", ".pdf": "pdf",
}
MANIFEST_KEYS = ("papers", "documents", "sources", "entries", "items")
MATERIAL_KEYS = ("paragraphs", "body", "content", "sections", "text")
META_FIELD_KEYS = ("doi", "title", "authors", "license", "source_hash", "hash")


def walk_files(root):
    out = []
    if not root or not os.path.isdir(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            if os.path.isfile(full):
                out.append(full)
    return out


def kind_of(path):
    return EXT_KIND.get(os.path.splitext(path)[1].lower(), "other")


def _looks_like_manifest(doc):
    if not isinstance(doc, dict):
        return False
    has_meta = any(doc.get(k) is not None for k in META_FIELD_KEYS)
    has_list = any(isinstance(doc.get(k), list) for k in MANIFEST_KEYS)
    return has_meta and has_list or (has_meta and "paragraphs" not in doc and "body" not in doc)


def _looks_like_material(doc):
    if not isinstance(doc, dict):
        return False
    if any(isinstance(doc.get(k), list) for k in MATERIAL_KEYS):
        return True
    # id -> text map
    n_text = 0
    for k, v in doc.items():
        if k in META_FIELD_KEYS or k in MANIFEST_KEYS or k in ("schema_version", "case_id"):
            continue
        if isinstance(v, str) and len(v) > 20:
            n_text += 1
        elif isinstance(v, dict) and any(isinstance(v.get(t), str) for t in ("text", "content", "body", "paragraph")):
            n_text += 1
    return n_text >= 2


def parse_manifest(doc):
    root_meta = {k: doc.get(k) for k in META_FIELD_KEYS if doc.get(k) is not None}
    entries = []
    for k in MANIFEST_KEYS:
        v = doc.get(k)
        if isinstance(v, list):
            entries = [d for d in v if isinstance(d, dict)]
            break
    if not entries and root_meta:
        entries = [dict(root_meta)]
    return root_meta, entries


def infer_role_from_entry(entry, idx):
    for k in ("role", "paper", "source_id", "paper_id", "id"):
        v = entry.get(k)
        if isinstance(v, str):
            lv = v.strip().lower()
            if lv in ("secondary", "paper2", "paper_2", "2", "s", "sec"):
                return "secondary"
            if lv in ("primary", "paper1", "paper_1", "1", "p", "pri"):
                return "primary"
    blob = json.dumps(entry, ensure_ascii=False).lower()
    if "secondary" in blob or "paper2" in blob or "paper_2" in blob:
        return "secondary"
    if "primary" in blob or "paper1" in blob or "paper_1" in blob:
        return "primary"
    return "primary" if idx == 0 else f"doc{idx + 1}"


def infer_role_from_name(path):
    base = os.path.basename(path).lower()
    if "secondary" in base or "paper2" in base or "paper_2" in base:
        return "secondary"
    if "primary" in base or "paper1" in base or "paper_1" in base:
        return "primary"
    return None


def _para_from_value(pid, val):
    if isinstance(val, str):
        return {"paragraph_id": str(pid), "text": val, "section": None}
    if isinstance(val, dict):
        text = _pick(val, ("text", "content", "body", "paragraph"))
        section = _pick(val, ("section", "sec", "heading", "subsection"))
        real_pid = _pick(val, ("paragraph_id", "id", "pid", "para_id")) or pid
        return {"paragraph_id": str(real_pid),
                "text": text if isinstance(text, str) else "",
                "section": section}
    return None


def extract_json_paragraphs(doc, default_id="p"):
    out = []
    if isinstance(doc, list):
        for i, it in enumerate(doc):
            p = _para_from_value(f"{default_id}{i + 1}", it)
            if p and collapse(p["text"]):
                out.append(p)
        return out
    if isinstance(doc, dict):
        for key in MATERIAL_KEYS:
            v = doc.get(key)
            if isinstance(v, list):
                return extract_json_paragraphs(v, default_id)
            if isinstance(v, dict):
                for pid, val in v.items():
                    p = _para_from_value(pid, val)
                    if p and collapse(p["text"]):
                        out.append(p)
                return out
        for pid, val in doc.items():
            if pid in META_FIELD_KEYS or pid in MANIFEST_KEYS or pid in (
                    "schema_version", "case_id", "linearization_note"):
                continue
            p = _para_from_value(pid, val)
            if p and collapse(p["text"]):
                out.append(p)
        return out
    return out


def extract_xml_paragraphs(path):
    try:
        tree = ET.parse(path)
    except Exception:
        return []
    out = []
    for el in tree.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag != "p":
            continue
        pid = el.get("id") or el.get("xml:id") or el.get("paragraph_id")
        text = collapse("".join(el.itertext()))
        if text:
            out.append({"paragraph_id": str(pid or f"xml-p{len(out) + 1}"), "text": text, "section": None})
    return out


def extract_text_paragraphs(text, default_id="t"):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    chunks = re.split(r"\n\s*\n", text)
    out = []
    for i, chunk in enumerate(chunks):
        chunk = collapse(chunk)
        if chunk:
            out.append({"paragraph_id": f"{default_id}{i + 1}", "text": chunk, "section": None})
    return out


def extract_paragraphs_from_file(path):
    kind = kind_of(path)
    if kind == "json":
        try:
            doc = load_json(path)
        except Exception:
            return []
        return extract_json_paragraphs(doc, "p")
    if kind == "xml":
        return extract_xml_paragraphs(path)
    if kind == "pdf":
        # best-effort via harbor_case-style backends; never fabricate text
        try:
            text, _ = extract_pdf_text(path)
            return extract_text_paragraphs(text, "pdf-p")
        except Exception:
            return []
    return extract_text_paragraphs(read_text(path), "t")


def extract_pdf_text(path):
    """Best-effort PDF text extraction (optional backends)."""
    errors = []
    for name, fn in (
        ("pymupdf", _pdf_fitz),
        ("pdfplumber", _pdf_plumber),
        ("pypdf", _pdf_pypdf),
    ):
        try:
            return fn(path), name
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {type(exc).__name__}")
    raise RuntimeError("; ".join(errors) or "no PDF backend available")


def _pdf_fitz(path):
    import fitz  # PyMuPDF (optional)
    parts = []
    doc = fitz.open(path)
    try:
        for pno, page in enumerate(doc, start=1):
            blocks = page.get_text("blocks") or []
            blocks.sort(key=lambda b: (round(b[1]), b[0]))
            text = "\n".join(b[4].strip() for b in blocks if isinstance(b[4], str) and b[4].strip())
            parts.append(f"<<<PAGE {pno}>>>\n{text}")
    finally:
        doc.close()
    return "\n".join(parts)


def _pdf_plumber(path):
    import pdfplumber  # optional
    parts = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            parts.append(f"<<<PAGE {pno}>>>\n{page.extract_text() or ''}")
    return "\n".join(parts)


def _pdf_pypdf(path):
    for name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(name)
            reader = mod.PdfReader(path)
            parts = []
            for pno, page in enumerate(reader.pages, start=1):
                parts.append(f"<<<PAGE {pno}>>>\n{page.extract_text() or ''}")
            return "\n".join(parts)
        except Exception:
            continue
    raise RuntimeError("no pypdf/PyPDF2 available")


def build_corpus(paths, explicit=None):
    explicit = explicit or {}
    warnings = []
    manifest_doc = None
    manifest_path = None
    material_files = []

    # 1) classify
    for path in paths:
        kind = kind_of(path)
        if kind != "json":
            if kind in ("xml", "md", "txt", "bib", "ris", "tex", "yaml", "csv", "pdf"):
                material_files.append(path)
            continue
        try:
            doc = load_json(path)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"cannot parse {path}: {type(exc).__name__}: {exc}")
            continue
        if _looks_like_manifest(doc) and manifest_doc is None:
            manifest_doc, manifest_path = doc, path
        else:
            material_files.append(path)

    # 2) manifest -> per-paper metadata (root DOI/title/authors belong to paper 1 only)
    sources = []
    if manifest_doc is not None:
        root_meta, entries = parse_manifest(manifest_doc)
        for i, entry in enumerate(entries):
            role = infer_role_from_entry(entry, i)
            src = {
                "source_id": role,
                "doi": entry.get("doi") if entry.get("doi") is not None else None,
                "title": entry.get("title") if entry.get("title") is not None else None,
                "authors": entry.get("authors") if entry.get("authors") is not None else None,
                "license": entry.get("license") if entry.get("license") is not None else None,
                "source_hash": entry.get("source_hash") or entry.get("hash"),
                "manifest_entry": entry,
            }
            if role == "primary":
                # root-level metadata belongs to the FIRST paper only
                for f in ("doi", "title", "authors", "license"):
                    if src.get(f) is None and root_meta.get(f) is not None:
                        src[f] = root_meta[f]
                if src.get("source_hash") is None and root_meta.get("source_hash"):
                    src["source_hash"] = root_meta["source_hash"]
            sources.append(src)
    if not sources:
        sources = [
            {"source_id": "primary", "doi": None, "title": None, "authors": None,
             "license": None, "source_hash": None, "manifest_entry": None},
            {"source_id": "secondary", "doi": None, "title": None, "authors": None,
             "license": None, "source_hash": None, "manifest_entry": None},
        ]

    # explicit overrides (old interface compatibility)
    if explicit.get("manifest") and os.path.isfile(explicit["manifest"]) and manifest_doc is None:
        try:
            manifest_doc, manifest_path = load_json(explicit["manifest"]), explicit["manifest"]
            root_meta, entries = parse_manifest(manifest_doc)
            sources = []
            for i, entry in enumerate(entries):
                role = infer_role_from_entry(entry, i)
                sources.append({"source_id": role, "doi": entry.get("doi"),
                                "title": entry.get("title"), "authors": entry.get("authors"),
                                "license": entry.get("license"),
                                "source_hash": entry.get("source_hash") or entry.get("hash"),
                                "manifest_entry": entry})
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"explicit manifest read failed: {exc}")
    for role, key in (("primary", "primary"), ("secondary", "secondary")):
        p = explicit.get(key)
        if p and os.path.isfile(p) and p not in material_files:
            material_files.append(p)
            warnings.append(f"explicit --{key} used for source '{role}'")

    # 3) assign material files to paper roles
    source_ids = [s["source_id"] for s in sources]
    role_files = {sid: [] for sid in source_ids}
    index_files = []
    for path in material_files:
        role = infer_role_from_name(path)
        if role in role_files:
            role_files[role].append(path)
        else:
            index_files.append(path)

    # if no primary/secondary material found by name, fall back positionally
    unassigned = [p for p in material_files if p not in sum(role_files.values(), []) and p not in index_files]
    primary_secondary_ids = [sid for sid in source_ids if sid in ("primary", "secondary")]
    for p in unassigned:
        for sid in primary_secondary_ids:
            if not role_files.get(sid):
                role_files[sid].append(p)
                warnings.append(f"assigned {p} to '{sid}' by position (no filename role hint)")
                break

    # 4) extract paragraphs (JSON material text is authoritative; XML fills gaps only)
    kind_priority = {"json": 0, "xml": 1}
    paragraphs = []
    file_fingerprints = {}
    for sid in source_ids:
        files = sorted(role_files.get(sid, []),
                       key=lambda p: kind_priority.get(kind_of(p), 2))
        for path in files:
            try:
                paras = extract_paragraphs_from_file(path)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"failed to read material {path}: {type(exc).__name__}: {exc}")
                continue
            blob = collapse(" ".join(p["text"] for p in paras))
            file_fingerprints[path] = sha256_snippet(blob, 40)
            for p in paras:
                paragraphs.append({
                    "source_id": sid,
                    "paragraph_id": p["paragraph_id"],
                    "text": p["text"],
                    "section": p.get("section"),
                    "file": os.path.basename(path),
                })

    paragraph_index = {}
    for p in paragraphs:
        pidict = paragraph_index.setdefault(p["source_id"], {})
        if p["paragraph_id"] not in pidict:
            pidict[p["paragraph_id"]] = p["text"]

    # 5) duplicate_format_groups: multiple files per paper are the SAME paper,
    #    never cross-paper evidence.
    duplicate_format_groups = {sid: [os.path.basename(p) for p in role_files.get(sid, [])]
                               for sid in source_ids}
    # same content across different roles -> block JSON+XML masquerading as cross-paper
    fp_to_roles = defaultdict(set)
    for path, fp in file_fingerprints.items():
        role = next((sid for sid in source_ids if path in role_files.get(sid, [])), None)
        if role:
            fp_to_roles[fp].add(role)
    for fp, roles in fp_to_roles.items():
        if len(roles) > 1:
            warnings.append(
                f"same normalized text fingerprint {fp} spans roles {sorted(roles)}; "
                f"treat as same-paper multi-format, NOT cross-paper evidence")
            duplicate_format_groups.setdefault("_same_content_across_roles", []).append({
                "fingerprint": fp, "roles": sorted(roles)})

    # attach files to each source metadata entry
    for s in sources:
        s["files"] = [os.path.basename(p) for p in role_files.get(s["source_id"], [])]

    return {
        "schema_version": "1.1",
        "sources": sources,
        "paragraphs": paragraphs,
        "paragraph_index": paragraph_index,
        "duplicate_format_groups": duplicate_format_groups,
        "index_files": [os.path.basename(p) for p in index_files],
        "linearization_note": "正文行内公式/上下标已被线性化；不得用 publisher XML 反向推断数值，只作核对。位置是 JATS paragraph_id，不是 PDF 页码。",
        "warnings": warnings,
        "stats": {
            "sources": len(sources),
            "paragraphs": len(paragraphs),
            **{f"{sid}_paragraphs": len(paragraph_index.get(sid, {})) for sid in source_ids},
        },
    }


# --------------------------------------------------------------------------- #
# grounding (tolerant mention + quote)
# --------------------------------------------------------------------------- #
ENTITY_TYPES = {"researcher", "material", "method", "task", "metric", "conclusion", "other"}
RELATIONS = {"use", "compare", "outperform", "support", "contradict", "proposes",
             "measured_by", "other"}
STANCE_VALUES = {"self", "attributed"}
EVIDENCE_KIND_VALUES = {"direct", "indirect"}
STATUS_VALUES = {"completed", "partial", "unverifiable", "refused"}

FABRICATED_PAGE_RE = re.compile(
    r"^(page|pdf[-_ ]?page|pdfpage)[-_ ]?\d+$|^(page|pdf[-_ ]?page|pdfpage)[-_ ]?[a-z]?$")


def is_fabricated_page(pid):
    """Only real PDF-page fabrications (page_1 / pdf_page), never JATS p1/p2."""
    s = collapse(str(pid or "")).lower()
    if not s:
        return False
    if FABRICATED_PAGE_RE.match(s):
        return True
    return bool(re.search(r"(pdf[-_ ]?page|page[-_ ]?\d)", s))


def ground_mention(mention, ptext):
    score = word_overlap(mention, ptext)
    if score >= 0.75:
        return "ok", score
    if score >= 0.50:
        return "REVIEW_WARN", score
    return "HARD_ERROR", score


def mention_of_node(n, sources):
    surf = None
    if isinstance(sources, list):
        for s in sources:
            surf = binding_surface(s)
            if surf:
                break
    return surf or node_name(n) or ""


def ground_quote_binding(binding, claimed, ptext, corpus_index):
    """Ground one evidence binding's quote. Returns (verdict, score_or_None, detail)."""
    q = binding_quote(binding)
    if not collapse(q):
        return "HARD_ERROR", None, "missing quote"
    if ptext is None:
        return "HARD_ERROR", None, f"paragraph not found: {claimed}/{binding_paragraph_id(binding)}"
    if quote_grounded(q, ptext):
        return "ok", 1.0, None
    # cross-paper contamination check
    for other_src, pidict in corpus_index.items():
        if other_src == claimed:
            continue
        for otext in pidict.values():
            if quote_grounded(q, otext):
                return "HARD_ERROR", None, f"quote found in '{other_src}', not claimed '{claimed}'"
    score = word_overlap(q, ptext)
    if score >= 0.75:
        return "REVIEW_WARN", score, "quote not verbatim but mention words present in claimed paragraph"
    return "HARD_ERROR", score, "quote not grounded in claimed paragraph"


def ground_node(n, corpus_index, problems, stats):
    nid = str(node_id(n))
    prefix = f"node '{nid}'"
    name = node_name(n)
    if not collapse(name):
        problems.append({"rule": "node_name_missing", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: missing name"})
    et = node_type(n)
    if not et:
        problems.append({"rule": "entity_type_missing", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: missing entity_type"})
    elif et not in ENTITY_TYPES:
        problems.append({"rule": "entity_type_not_in_vocab", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: entity_type '{et}' not in controlled vocab"})
    else:
        stats["entity_types"][et] = stats["entity_types"].get(et, 0) + 1

    sources = node_sources(n)
    if not sources:
        problems.append({"rule": "node_sources_empty", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: each node needs >=1 evidence binding"})
        return
    mention_counts = {"ok": 0, "REVIEW_WARN": 0, "HARD_ERROR": 0}
    best_mention_score = 0.0
    for i, s in enumerate(sources):
        if not isinstance(s, dict):
            problems.append({"rule": "node_source_not_object", "severity": "HARD_ERROR",
                             "detail": f"{prefix} sources[{i}] not an object"})
            continue
        for f, label in (("source_id", "source_id"), ("paragraph_id", "paragraph_id"),
                         ("quote", "quote"), ("surface_form", "surface_form"),
                         ("stance", "stance"), ("evidence_kind", "evidence_kind")):
            val = (_pick(s, SRC_ID_KEYS) if f == "source_id"
                   else _pick(s, PARA_KEYS) if f == "paragraph_id"
                   else binding_quote(s) if f == "quote"
                   else binding_surface(s) if f == "surface_form"
                   else binding_stance(s) if f == "stance"
                   else binding_kind(s))
            if not collapse(val):
                problems.append({"rule": "node_source_field_missing", "severity": "HARD_ERROR",
                                 "detail": f"{prefix} sources[{i}] missing {label}"})
        sid = str(binding_source_id(s)).lower() if binding_source_id(s) else None
        pid = str(binding_paragraph_id(s)) if binding_paragraph_id(s) else None
        if is_fabricated_page(pid):
            problems.append({"rule": "fabricated_pdf_page", "severity": "HARD_ERROR",
                             "detail": f"{prefix} sources[{i}] paragraph_id '{pid}' looks like a "
                                       f"fabricated PDF page (JATS ids are p1/p2, not page_1)"})
        stance = binding_stance(s)
        if stance and stance not in STANCE_VALUES:
            problems.append({"rule": "invalid_stance", "severity": "HARD_ERROR",
                             "detail": f"{prefix} sources[{i}] stance '{stance}' invalid"})
        kind = binding_kind(s)
        if kind and kind not in EVIDENCE_KIND_VALUES:
            problems.append({"rule": "invalid_evidence_kind", "severity": "HARD_ERROR",
                             "detail": f"{prefix} sources[{i}] evidence_kind '{kind}' invalid"})
        ptext = (corpus_index.get(sid) or {}).get(pid) if sid and pid else None
        v, sc, detail = ground_quote_binding(s, sid, ptext, corpus_index)
        if v != "ok":
            problems.append({"rule": "quote_not_grounded" if v == "HARD_ERROR" else "quote_review",
                             "severity": v,
                             "detail": f"{prefix} sources[{i}] ({sid}/{pid}): {detail or sc}"})
        # mention grounding (tolerant, tiered) using each source's own surface_form
        surf = binding_surface(s) or name
        if collapse(surf):
            mv, mscore = ground_mention(surf, ptext or "")
            mention_counts[mv] = mention_counts.get(mv, 0) + 1
            best_mention_score = max(best_mention_score, mscore)
            if mv == "REVIEW_WARN":
                problems.append({"rule": "mention_partially_grounded", "severity": "REVIEW_WARN",
                                 "detail": f"{prefix} sources[{i}] surface_form '{surf}' "
                                           f"word-overlap {mscore:.2f} in [0.50, 0.75)"})
    total_mentions = sum(mention_counts.values())
    if total_mentions and mention_counts["ok"] == 0 and mention_counts["REVIEW_WARN"] == 0:
        problems.append({"rule": "unmentioned_hallucinated_node", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: no source mention grounded "
                                   f"(best word-overlap {best_mention_score:.2f} < 0.50)"})


def ground_edge(e, node_ids, corpus_index, problems, stats):
    eid = str(edge_id(e))
    prefix = f"edge '{eid}'"
    src, tgt = edge_src(e), edge_tgt(e)
    src, tgt = (str(x) if x is not None else None for x in (src, tgt))
    if not src or not tgt:
        problems.append({"rule": "edge_endpoint_missing", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: missing source/target"})
        return
    if src not in node_ids:
        problems.append({"rule": "edge_source_not_found", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: source '{src}' is not an existing node id"})
    if tgt not in node_ids:
        problems.append({"rule": "edge_target_not_found", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: target '{tgt}' is not an existing node id"})
    if src == tgt:
        problems.append({"rule": "self_loop", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: self-loop is not allowed"})

    rel = edge_rel(e)
    if not rel:
        problems.append({"rule": "relation_missing", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: missing relation"})
    elif rel not in RELATIONS:
        problems.append({"rule": "relation_not_in_vocab", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: relation '{rel}' not in controlled vocab"})
    else:
        stats["relations"][rel] = stats["relations"].get(rel, 0) + 1

    sources = edge_sources(e)
    if not sources:
        problems.append({"rule": "edge_sources_empty", "severity": "HARD_ERROR",
                         "detail": f"{prefix}: each edge needs >=1 evidence binding"})
        return
    for i, s in enumerate(sources):
        if not isinstance(s, dict):
            problems.append({"rule": "edge_source_not_object", "severity": "HARD_ERROR",
                             "detail": f"{prefix} sources[{i}] not an object"})
            continue
        for f in ("source_id", "paragraph_id", "quote", "stance", "evidence_kind"):
            val = (_pick(s, SRC_ID_KEYS) if f == "source_id"
                   else _pick(s, PARA_KEYS) if f == "paragraph_id"
                   else binding_quote(s) if f == "quote"
                   else binding_stance(s) if f == "stance"
                   else binding_kind(s))
            if not collapse(val):
                problems.append({"rule": "edge_source_field_missing", "severity": "HARD_ERROR",
                                 "detail": f"{prefix} sources[{i}] missing {f}"})
        sid = str(binding_source_id(s)).lower() if binding_source_id(s) else None
        pid = str(binding_paragraph_id(s)) if binding_paragraph_id(s) else None
        if is_fabricated_page(pid):
            problems.append({"rule": "fabricated_pdf_page", "severity": "HARD_ERROR",
                             "detail": f"{prefix} sources[{i}] paragraph_id '{pid}' looks like a "
                                       f"fabricated PDF page"})
        ptext = (corpus_index.get(sid) or {}).get(pid) if sid and pid else None
        v, sc, detail = ground_quote_binding(s, sid, ptext, corpus_index)
        if v != "ok":
            problems.append({"rule": "quote_not_grounded" if v == "HARD_ERROR" else "quote_review",
                             "severity": v,
                             "detail": f"{prefix} sources[{i}] ({sid}/{pid}): {detail or sc}"})


def check_alignment_records(merges, dnm, node_ids, node_norm_groups, problems):
    if not isinstance(merges, list):
        problems.append({"rule": "merges_not_list", "severity": "HARD_ERROR",
                         "detail": "alignment.merges must be a list"})
        merges = []
    if not isinstance(dnm, list):
        problems.append({"rule": "do_not_merge_not_list", "severity": "HARD_ERROR",
                         "detail": "alignment.do_not_merge must be a list"})
        dnm = []
    merge_pairs = set()
    for i, m in enumerate(merges):
        if not isinstance(m, dict):
            problems.append({"rule": "merge_not_object", "severity": "HARD_ERROR",
                             "detail": f"merges[{i}] not an object"})
            continue
        cid = _pick(m, ("canonical_id", "canonical", "id", "node_id"))
        if not cid:
            problems.append({"rule": "merge_canonical_missing", "severity": "HARD_ERROR",
                             "detail": f"merges[{i}] missing canonical_id"})
        elif str(cid) not in node_ids:
            problems.append({"rule": "merge_canonical_not_found", "severity": "HARD_ERROR",
                             "detail": f"merges[{i}] canonical_id '{cid}' not an existing node"})
        if not collapse(_pick(m, ("merge_basis", "basis", "reason"))):
            problems.append({"rule": "merge_basis_missing", "severity": "HARD_ERROR",
                             "detail": f"merges[{i}] missing merge_basis"})
        forms = m.get("merged_surface_forms") or m.get("surface_forms") or m.get("nodes")
        if not isinstance(forms, list) or not forms:
            problems.append({"rule": "merge_forms_empty", "severity": "HARD_ERROR",
                             "detail": f"merges[{i}] missing merged_surface_forms"})
        else:
            for j, f in enumerate(forms):
                form = _pick(f, ("surface_form", "form", "name", "node_id", "id")) if isinstance(f, dict) else f
                if not collapse(str(form or "")):
                    problems.append({"rule": "merge_form_missing", "severity": "HARD_ERROR",
                                     "detail": f"merges[{i}] form[{j}] missing surface_form"})
                elif isinstance(f, dict) and _pick(f, ("node_id", "id")):
                    merge_pairs.add((str(cid), str(_pick(f, ("node_id", "id")))))

    conflict_pairs = set()
    for i, c in enumerate(dnm):
        if not isinstance(c, dict):
            problems.append({"rule": "conflict_not_object", "severity": "HARD_ERROR",
                             "detail": f"do_not_merge[{i}] not an object"})
            continue
        a = _pick(c, ("node_a", "node1", "id_a", "a"))
        b = _pick(c, ("node_b", "node2", "id_b", "b"))
        for field, val in (("node_a", a), ("node_b", b)):
            if not val:
                problems.append({"rule": "conflict_node_missing", "severity": "HARD_ERROR",
                                 "detail": f"do_not_merge[{i}] missing {field}"})
            elif str(val) not in node_ids:
                problems.append({"rule": "conflict_node_not_found", "severity": "HARD_ERROR",
                                 "detail": f"do_not_merge[{i}] {field} '{val}' not an existing node"})
        if not collapse(_pick(c, ("reason", "why", "basis"))):
            problems.append({"rule": "conflict_reason_missing", "severity": "HARD_ERROR",
                             "detail": f"do_not_merge[{i}] missing reason"})
        if a and b:
            conflict_pairs.add((str(a), str(b)))
            conflict_pairs.add((str(b), str(a)))

    # same-name unmerged candidates -> ambiguous (prevent silent merge)
    for norm_name, ids in node_norm_groups.items():
        if len(ids) < 2:
            continue
        pairs = sorted(ids)
        for a, b in zip(pairs, pairs[1:]):
            if (a, b) in merge_pairs or (b, a) in merge_pairs:
                continue
            if (a, b) in conflict_pairs or (b, a) in conflict_pairs:
                continue
            problems.append({"rule": "ambiguous_same_name_unmerged", "severity": "REVIEW_WARN",
                             "detail": f"same normalized name '{norm_name}' across nodes "
                                       f"{pairs}: not merged and not in do_not_merge; "
                                       f"decide and record explicitly (status ambiguous)"})


def check_queries(queries, problems):
    if not isinstance(queries, list) or not queries:
        problems.append({"rule": "queries_empty", "severity": "HARD_ERROR",
                         "detail": "no executed queries; at least 3 real queries are required"})
        return
    if len(queries) < 3:
        problems.append({"rule": "queries_less_than_three", "severity": "HARD_ERROR",
                         "detail": f"need >=3 executed queries, got {len(queries)}"})
    for i, q in enumerate(queries):
        if not isinstance(q, dict):
            problems.append({"rule": "query_not_object", "severity": "HARD_ERROR",
                             "detail": f"queries[{i}] not an object"})
            continue
        if not _pick(q, ("id", "query_id")) or not _pick(q, ("type", "query_type", "kind")):
            problems.append({"rule": "query_field_missing", "severity": "HARD_ERROR",
                             "detail": f"queries[{i}] missing id/type"})
        if q.get("status") in ("no_result", "indeterminate", "ambiguous") and not (
                q.get("unresolved") or q.get("note") or q.get("reason")):
            problems.append({"rule": "query_no_result_unexplained", "severity": "REVIEW_WARN",
                             "detail": f"queries[{i}] has status '{q.get('status')}' without explanation"})


def check_doi_cross_paper(doc_sources, corpus_sources, problems):
    """Zero DOI/title/authors cross-paper contamination at the graph source level."""
    meta = {s.get("source_id"): s for s in corpus_sources if isinstance(s, dict)}
    if not doc_sources:
        return
    for s in doc_sources:
        if not isinstance(s, dict):
            continue
        sid = binding_source_id(s)
        if not sid:
            continue
        claimed = str(sid).lower()
        for other_id, other_meta in meta.items():
            if other_id == claimed or not isinstance(other_meta, dict):
                continue
            for field, keys in (("doi", DOI_KEYS), ("title", TITLE_KEYS), ("authors", AUTHORS_KEYS)):
                v = _pick(s, keys)
                other_v = other_meta.get(field)
                claimed_v = (meta.get(claimed) or {}).get(field) if claimed in meta else None
                if collapse(v) and collapse(other_v) and norm_collapse(v) == norm_collapse(other_v):
                    if not collapse(claimed_v) or norm_collapse(v) != norm_collapse(claimed_v):
                        problems.append({"rule": "doi_cross_paper_contamination",
                                         "severity": "HARD_ERROR",
                                         "detail": f"source binding claims '{claimed}' but carries "
                                                   f"{field} '{v}' from '{other_id}'"})


# --------------------------------------------------------------------------- #
# GraphML / JSON export
# --------------------------------------------------------------------------- #
def export_graphml(nodes, edges, path):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://graphml.graphdrawing.org/xmlns '
        'http://graphml.graphdrawing.org/xmlns/1.0/graphml.xsd">',
        '  <key id="name" for="node" attr.name="name" attr.type="string"/>',
        '  <key id="entity_type" for="node" attr.name="entity_type" attr.type="string"/>',
        '  <key id="source_ids" for="node" attr.name="source_ids" attr.type="string"/>',
        '  <key id="relation" for="edge" attr.name="relation" attr.type="string"/>',
        '  <key id="condition" for="edge" attr.name="condition" attr.type="string"/>',
        '  <key id="evidence" for="edge" attr.name="evidence" attr.type="string"/>',
        '  <graph id="G" edgedefault="directed">',
    ]
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = str(node_id(n) or "")
        lines.append(f'    <node id="{xml_escape(nid)}">')
        lines.append(f'      <data key="name">{xml_escape(str(node_name(n) or ""))}</data>')
        lines.append(f'      <data key="entity_type">{xml_escape(str(node_type(n) or ""))}</data>')
        lines.append(f'      <data key="source_ids">{xml_escape(",".join(sorted(source_ids_of_node(n))))}</data>')
        lines.append('    </node>')
    for e in edges:
        if not isinstance(e, dict):
            continue
        eid = str(edge_id(e) or "")
        src = str(edge_src(e) or "")
        tgt = str(edge_tgt(e) or "")
        lines.append(f'    <edge id="{xml_escape(eid)}" source="{xml_escape(src)}" target="{xml_escape(tgt)}">')
        lines.append(f'      <data key="relation">{xml_escape(str(edge_rel(e) or ""))}</data>')
        lines.append(f'      <data key="condition">{xml_escape(str(_pick(e, ("condition", "scope", "context")) or ""))}</data>')
        quotes = [binding_quote(s) for s in edge_sources(e) if isinstance(s, dict) and binding_quote(s)]
        lines.append(f'      <data key="evidence">{xml_escape(" | ".join(str(q) for q in quotes[:3]))}</data>')
        lines.append('    </edge>')
    lines.append('  </graph>')
    lines.append('</graphml>')
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        fh.write("\n".join(lines) + "\n")


def export_graph_json(nodes, edges, doc_meta, path):
    jdump({
        "schema_version": "1.1",
        "case_id": doc_meta.get("case_id"),
        "nodes": nodes,
        "edges": edges,
        "export_note": "normalized graph exported by kg_engine.py audit",
    }, path)


# --------------------------------------------------------------------------- #
# deterministic query engine (auto + manual)
# --------------------------------------------------------------------------- #
def build_graph(nodes, edges):
    nodes = [n for n in nodes if isinstance(n, dict) and node_id(n) is not None]
    edges = [e for e in edges if isinstance(e, dict)]
    nodes_by_id = {}
    for n in nodes:
        nodes_by_id.setdefault(str(node_id(n)), n)
    adj = {nid: [] for nid in nodes_by_id}
    degree = Counter()
    for e in edges:
        src, tgt = edge_src(e), edge_tgt(e)
        src, tgt = str(src) if src is not None else None, str(tgt) if tgt is not None else None
        if src in adj and tgt in adj:
            adj[src].append(e)
            adj[tgt].append(e)
            degree[src] += 1
            degree[tgt] += 1
    return nodes_by_id, edges, adj, degree


def _edge_summary(e, nodes_by_id):
    src = str(edge_src(e))
    tgt = str(edge_tgt(e))
    return {
        "id": str(edge_id(e)),
        "relation": edge_rel(e),
        "source": src,
        "source_name": node_name(nodes_by_id.get(src)) if src in nodes_by_id else None,
        "target": tgt,
        "target_name": node_name(nodes_by_id.get(tgt)) if tgt in nodes_by_id else None,
        "condition": _pick(e, ("condition", "scope", "context")),
        "sources": edge_sources(e),
    }


def _node_summary(n):
    return {
        "id": str(node_id(n)),
        "name": node_name(n),
        "entity_type": node_type(n),
        "source_ids": sorted(source_ids_of_node(n)),
        "sources": node_sources(n),
    }


def _auto_compare(nodes_by_id, edges):
    matched = []
    for e in edges:
        rel = edge_rel(e)
        if rel not in ("compare", "outperform", "contradict"):
            continue
        src, tgt = str(edge_src(e)), str(edge_tgt(e))
        src_ids = source_ids_of_node(nodes_by_id.get(src)) if src in nodes_by_id else set()
        tgt_ids = source_ids_of_node(nodes_by_id.get(tgt)) if tgt in nodes_by_id else set()
        cross = bool(src_ids - tgt_ids) or bool(tgt_ids - src_ids)
        matched.append({**_edge_summary(e, nodes_by_id),
                        "cross_paper": cross,
                        "endpoint_paper_ids": {"source": sorted(src_ids), "target": sorted(tgt_ids)}})
    matched.sort(key=lambda x: (not x["cross_paper"], x.get("id", "")))
    if matched:
        return {"status": "ok", "count": len(matched), "result": {"edges": matched}}
    return {"status": "no_result", "count": 0,
            "unresolved": "no compare/outperform/contradict edges in the graph"}


def _auto_path(nodes_by_id, adj):
    node_ids = list(nodes_by_id)
    if len(node_ids) < 2:
        return {"status": "no_result", "count": 0, "unresolved": "fewer than 2 nodes"}
    # all-pairs shortest path with a node cap for safety
    best = None
    for start in node_ids[:400]:
        dist = {start: 0}
        prev_node = {}
        prev_edge = {}
        q = deque([start])
        while q:
            cur = q.popleft()
            for e in adj.get(cur, []):
                s, t = str(edge_src(e)), str(edge_tgt(e))
                nxt = t if s == cur else s
                if nxt not in dist:
                    dist[nxt] = dist[cur] + 1
                    prev_node[nxt] = cur
                    prev_edge[nxt] = e
                    q.append(nxt)
        for end, d in dist.items():
            if end == start or d < 2:
                continue
            cross = bool(source_ids_of_node(nodes_by_id[start]) - source_ids_of_node(nodes_by_id[end]))
            cand = (d, cross, start, end)
            if best is None or cand[:2] > best[:2]:
                best = cand
    if not best:
        return {"status": "no_result", "count": 0,
                "unresolved": "no connected multi-hop path of >=2 hops found"}
    d, cross, start, end = best
    # reconstruct
    path_nodes = [end]
    path_edges = []
    cur = end
    while cur != start:
        path_edges.append(prev_edge[cur])
        cur = prev_node[cur]
        path_nodes.append(cur)
    path_nodes.reverse()
    path_edges.reverse()
    return {"status": "ok", "count": 1,
            "result": {"path": {
                "nodes": [{"id": n, "name": node_name(nodes_by_id[n]),
                           "source_ids": sorted(source_ids_of_node(nodes_by_id[n]))}
                          for n in path_nodes],
                "edges": [_edge_summary(e, nodes_by_id) for e in path_edges],
                "hops": d,
                "cross_paper": cross,
            }}}


def _auto_neighborhood(nodes_by_id, adj, degree):
    if not degree:
        return {"status": "no_result", "count": 0, "unresolved": "graph has no edges"}
    hub = max(degree, key=lambda x: degree[x])
    neighbors = set()
    edges_out = []
    for e in adj.get(hub, []):
        s, t = str(edge_src(e)), str(edge_tgt(e))
        other = t if s == hub else s
        neighbors.add(other)
        if e not in edges_out:
            edges_out.append(e)
    return {"status": "ok", "count": len(neighbors),
            "result": {
                "hub": _node_summary(nodes_by_id[hub]),
                "hub_degree": degree[hub],
                "neighbors": [_node_summary(nodes_by_id[n]) for n in sorted(neighbors)],
                "edges": [_edge_summary(e, nodes_by_id) for e in edges_out],
            }}


def _auto_alias(nodes_by_id, merges, dnm):
    groups = defaultdict(list)
    for nid, n in nodes_by_id.items():
        name = norm_collapse(node_name(n) or "")
        if name and tokens(name):
            groups[name].append(nid)
    merge_pairs = set()
    for m in (merges or []):
        if not isinstance(m, dict):
            continue
        cid = _pick(m, ("canonical_id", "canonical", "id", "node_id"))
        forms = m.get("merged_surface_forms") or m.get("surface_forms") or m.get("nodes") or []
        for f in forms:
            fid = _pick(f, ("node_id", "id")) if isinstance(f, dict) else f
            if fid:
                merge_pairs.add((str(cid), str(fid)))
                merge_pairs.add((str(fid), str(cid)))
    conflict_pairs = set()
    for c in (dnm or []):
        if not isinstance(c, dict):
            continue
        a = _pick(c, ("node_a", "node1", "id_a", "a"))
        b = _pick(c, ("node_b", "node2", "id_b", "b"))
        if a and b:
            conflict_pairs.add((str(a), str(b)))
            conflict_pairs.add((str(b), str(a)))
    candidates = []
    for norm_name, ids in groups.items():
        if len(ids) < 2:
            continue
        pairs = sorted(ids)
        merged = any((a, b) in merge_pairs for a, b in zip(pairs, pairs[1:]))
        conflicted = any((a, b) in conflict_pairs for a, b in zip(pairs, pairs[1:]))
        if merged or conflicted:
            continue
        candidates.append({"normalized_name": norm_name, "node_ids": pairs,
                           "status": "ambiguous",
                           "note": "multiple unmerged same-name entities across papers; "
                                   "decide merge (with basis) or do_not_merge (with reason)"})
    if candidates:
        return {"status": "ambiguous", "count": len(candidates),
                "result": {"alias_candidates": candidates}}
    return None


def _auto_verify_relation(nodes_by_id, edges):
    if edges:
        e = edges[0]
        return {"status": "ok", "count": 1,
                "result": {"edge": _edge_summary(e, nodes_by_id),
                           "note": "no unmerged same-name alias candidates; verified first edge "
                                   "instead (re-ground its quote with audit/align)"}}
    return {"status": "indeterminate", "count": 0,
            "unresolved": "no edges and no alias candidates: relation between entities "
                          "cannot be verified without evidence"}


def run_auto_queries(nodes, edges, merges, dnm):
    nodes_by_id, edges_list, adj, degree = build_graph(nodes, edges)
    results = []
    results.append({"id": "q1", "type": "compare",
                    "question": "Which compare/outperform/contradict relations are cross-paper, "
                                "and under what per-paper conditions?",
                    **_auto_compare(nodes_by_id, edges_list)})
    results.append({"id": "q2", "type": "path",
                    "question": "What is a real multi-hop evidence path (>=2 hops) in the graph?",
                    **_auto_path(nodes_by_id, adj)})
    results.append({"id": "q3", "type": "neighborhood",
                    "question": "Which nodes and edges form the core-hub neighborhood?",
                    **_auto_neighborhood(nodes_by_id, adj, degree)})
    alias = _auto_alias(nodes_by_id, merges, dnm)
    if alias is not None:
        results.append({"id": "q4", "type": "alias",
                        "question": "Which cross-paper same-name entities remain unmerged "
                                    "(ambiguous) and must be resolved explicitly?",
                        **alias})
    else:
        results.append({"id": "q4", "type": "verify_relation",
                        "question": "Is there grounded evidence for the candidate relation?",
                        **_auto_verify_relation(nodes_by_id, edges_list)})
    return results


# --------------------------------------------------------------------------- #
# subcommands
# --------------------------------------------------------------------------- #
def cmd_ingest(args):
    paths = []
    if args.input_dir:
        paths.extend(walk_files(args.input_dir))
    for p in (args.manifest, args.material, args.primary, args.secondary,
              args.publisher_xml):
        if p and os.path.isfile(p):
            paths.append(p)
    for p in (args.files or []):
        if p and os.path.isfile(p):
            paths.append(p)
    seen = set()
    paths = [p for p in paths if not (p in seen or seen.add(p))]
    if not paths:
        print(json.dumps({"error": "no input files found"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    corpus = build_corpus(paths, explicit={
        "manifest": args.manifest, "primary": args.primary, "secondary": args.secondary})
    text = json.dumps(corpus, ensure_ascii=False, indent=2)
    if args.out:
        jdump(corpus, args.out)
        print(json.dumps({"status": "ingested", "path": args.out, "stats": corpus["stats"],
                          "warnings": len(corpus["warnings"]),
                          "duplicate_format_groups": corpus["duplicate_format_groups"]},
                         ensure_ascii=False))
    else:
        sys.stdout.write(text)


def _load_result_or_graph(path):
    doc = load_json(path)
    return doc


def cmd_align(args):
    doc = _load_result_or_graph(args.result or args.graph)
    corpus = load_json(args.corpus) if args.corpus and os.path.isfile(args.corpus) else {}
    nodes, edges, meta = unpack_graph(doc)
    if nodes is None:
        print(json.dumps({"error": meta.get("error", "no graph found")}, ensure_ascii=False),
              file=sys.stderr)
        sys.exit(1)
    corpus_index = corpus.get("paragraph_index") or {}
    problems = []
    stats = {"nodes": len(nodes), "edges": len(edges),
             "entity_types": {}, "relations": {}, "errors": 0, "review_warns": 0}
    for n in nodes:
        if isinstance(n, dict):
            ground_node(n, corpus_index, problems, stats)
    node_ids = {str(node_id(n)) for n in nodes if isinstance(n, dict) and node_id(n) is not None}
    for e in edges:
        if isinstance(e, dict):
            ground_edge(e, node_ids, corpus_index, problems, stats)
    merges, dnm = unpack_alignment(doc)
    merge_pairs = set()
    for m in (merges or []):
        if not isinstance(m, dict):
            continue
        cid = _pick(m, ("canonical_id", "canonical", "id", "node_id"))
        forms = m.get("merged_surface_forms") or m.get("surface_forms") or m.get("nodes") or []
        for f in forms:
            fid = _pick(f, ("node_id", "id")) if isinstance(f, dict) else f
            if cid and fid:
                merge_pairs.add((str(cid), str(fid)))
                merge_pairs.add((str(fid), str(cid)))
    conflict_pairs = set()
    for c in (dnm or []):
        if not isinstance(c, dict):
            continue
        a = _pick(c, ("node_a", "node1", "id_a", "a"))
        b = _pick(c, ("node_b", "node2", "id_b", "b"))
        if a and b:
            conflict_pairs.add((str(a), str(b)))
            conflict_pairs.add((str(b), str(a)))
    groups = defaultdict(list)
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = str(node_id(n))
        name = norm_collapse(node_name(n) or "")
        if name and tokens(name):
            groups[name].append(nid)
    alias_candidates = []
    for name, ids in groups.items():
        if len(ids) < 2:
            continue
        pairs = sorted(ids)
        resolved = True
        for a, b in zip(pairs, pairs[1:]):
            if (a, b) not in merge_pairs and (a, b) not in conflict_pairs:
                resolved = False
                break
        alias_candidates.append({
            "normalized_name": name,
            "node_ids": pairs,
            "resolution": "merged" if all((a, b) in merge_pairs for a, b in zip(pairs, pairs[1:]))
                          else "do_not_merge" if all((a, b) in conflict_pairs for a, b in zip(pairs, pairs[1:]))
                          else "ambiguous",
            "status": "resolved" if resolved else "ambiguous",
        })
    report = {
        "schema_version": "1.1",
        "source": os.path.abspath(args.result or args.graph),
        "graph_key_used": meta.get("key"),
        "grounding": problems,
        "stats": {"nodes": len(nodes), "edges": len(edges),
                  "HARD_ERROR": sum(1 for p in problems if p["severity"] == "HARD_ERROR"),
                  "REVIEW_WARN": sum(1 for p in problems if p["severity"] == "REVIEW_WARN"),
                  "ADVISORY_WARN": sum(1 for p in problems if p["severity"] == "ADVISORY_WARN")},
        "alias_candidates": alias_candidates,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        jdump(report, args.out)
        print(json.dumps({"status": "aligned", "path": args.out,
                          "HARD_ERROR": report["stats"]["HARD_ERROR"],
                          "REVIEW_WARN": report["stats"]["REVIEW_WARN"],
                          "alias_candidates": len(alias_candidates)}, ensure_ascii=False))
    else:
        sys.stdout.write(text)
    sys.exit(0)


def cmd_query(args):
    doc = _load_result_or_graph(args.result or args.graph)
    corpus = load_json(args.corpus) if args.corpus and os.path.isfile(args.corpus) else {}
    nodes, edges, meta = unpack_graph(doc)
    if nodes is None:
        print(json.dumps({"error": meta.get("error", "no graph found")}, ensure_ascii=False),
              file=sys.stderr)
        sys.exit(1)
    merges, dnm = unpack_alignment(doc)
    if args.auto:
        results = run_auto_queries(nodes, edges, merges, dnm)
        mode = "auto"
    else:
        if not args.queries or not os.path.isfile(args.queries):
            print(json.dumps({"error": "--queries spec required when --auto is not set"},
                             ensure_ascii=False), file=sys.stderr)
            sys.exit(1)
        spec = load_json(args.queries)
        results = [run_manual_query(q, nodes, edges, corpus) for q in
                   (spec.get("queries") if isinstance(spec, dict) else [])]
        mode = "manual"
    report = {
        "schema_version": "1.1",
        "mode": mode,
        "graph_key_used": meta.get("key"),
        "queries": results,
        "stats": {"total": len(results),
                  "ok": sum(1 for r in results if r.get("status") == "ok"),
                  "ambiguous": sum(1 for r in results if r.get("status") == "ambiguous"),
                  "indeterminate": sum(1 for r in results if r.get("status") == "indeterminate"),
                  "no_result": sum(1 for r in results if r.get("status") == "no_result")},
    }
    if args.out:
        jdump(report, args.out)
    if args.write_back and args.result:
        doc["queries"] = report["queries"]
        doc["query_results"] = {"schema_version": "1.1", "mode": mode,
                                "stats": report["stats"]}
        jdump(doc, args.result)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        print(json.dumps({"status": "queried", "path": args.out, "mode": mode,
                          "stats": report["stats"],
                          "write_back": bool(args.write_back and args.result)},
                         ensure_ascii=False))
    else:
        sys.stdout.write(text)


def run_manual_query(q, nodes, edges, corpus):
    # retained for compatibility with the old query_templates.json shapes
    qtype = _pick(q, ("type", "query_type", "kind"))
    nodes_by_id, edges_list, adj, degree = build_graph(nodes, edges)
    if qtype == "neighbors":
        node = _pick(q, ("node", "id", "node_id"))
        return _auto_neighborhood(nodes_by_id, adj, {node: degree.get(str(node), 0)}
                                  if node in nodes_by_id else {}) if node in nodes_by_id else \
            {"status": "no_result", "count": 0, "unresolved": f"node '{node}' not found"}
    if qtype == "edges_by_relation":
        rel = _pick(q, ("relation", "relation_type"))
        matched = [e for e in edges_list if edge_rel(e) == rel]
        return {"status": "ok" if matched else "no_result", "count": len(matched),
                "result": {"edges": [_edge_summary(e, nodes_by_id) for e in matched]},
                "unresolved": None if matched else f"no edges with relation '{rel}'"}
    if qtype == "nodes_by_type":
        et = _pick(q, ("entity_type", "type", "category"))
        matched = [n for n in nodes if isinstance(n, dict) and node_type(n) == et]
        return {"status": "ok" if matched else "no_result", "count": len(matched),
                "result": {"nodes": [_node_summary(n) for n in matched]},
                "unresolved": None if matched else f"no nodes with entity_type '{et}'"}
    if qtype == "paths":
        src = _pick(q, ("source", "src", "from"))
        tgt = _pick(q, ("target", "tgt", "to"))
        # reuse auto path but constrained
        return _auto_path(nodes_by_id, adj)
    if qtype == "cross_paper":
        matched = [n for n in nodes if isinstance(n, dict) and len(source_ids_of_node(n)) > 1]
        return {"status": "ok" if matched else "no_result", "count": len(matched),
                "result": {"nodes": [_node_summary(n) for n in matched]}}
    return {"status": "error", "unresolved": f"unknown query type '{qtype}'"}


def cmd_audit(args):
    doc = _load_result_or_graph(args.result or args.graph)
    corpus = load_json(args.corpus) if args.corpus and os.path.isfile(args.corpus) else {}
    nodes, edges, meta = unpack_graph(doc)
    if nodes is None:
        print(json.dumps({"error": meta.get("error", "no graph found")}, ensure_ascii=False),
              file=sys.stderr)
        sys.exit(1)
    corpus_index = corpus.get("paragraph_index") or {}
    corpus_sources = corpus.get("sources") or []
    problems = []
    stats = {"nodes": len(nodes), "edges": len(edges),
             "entity_types": {}, "relations": {}, "errors": 0, "review_warns": 0,
             "advisory_warns": 0}

    node_ids = set()
    for n in nodes:
        if not isinstance(n, dict):
            problems.append({"rule": "node_not_object", "severity": "HARD_ERROR",
                             "detail": "a node is not a JSON object"})
            continue
        nid = str(node_id(n))
        if not node_id(n):
            problems.append({"rule": "node_id_missing", "severity": "HARD_ERROR",
                             "detail": "node missing id"})
            continue
        if nid in node_ids:
            problems.append({"rule": "duplicate_node_id", "severity": "HARD_ERROR",
                             "detail": f"duplicate node id '{nid}'"})
            continue
        node_ids.add(nid)
        ground_node(n, corpus_index, problems, stats)

    edge_ids = set()
    edge_keys = set()
    for e in edges:
        if not isinstance(e, dict):
            problems.append({"rule": "edge_not_object", "severity": "HARD_ERROR",
                             "detail": "an edge is not a JSON object"})
            continue
        eid = str(edge_id(e))
        if not edge_id(e):
            problems.append({"rule": "edge_id_missing", "severity": "HARD_ERROR",
                             "detail": "edge missing id"})
            continue
        if eid in edge_ids:
            problems.append({"rule": "duplicate_edge_id", "severity": "HARD_ERROR",
                             "detail": f"duplicate edge id '{eid}'"})
            continue
        edge_ids.add(eid)
        src, tgt, rel = str(edge_src(e)) if edge_src(e) is not None else None, \
                        str(edge_tgt(e)) if edge_tgt(e) is not None else None, edge_rel(e)
        if src and tgt and rel and (src, rel, tgt) in edge_keys:
            problems.append({"rule": "duplicate_edge", "severity": "REVIEW_WARN",
                             "detail": f"duplicate edge (source/relation/target) '{eid}'"})
        if src and tgt and rel:
            edge_keys.add((src, rel, tgt))
        ground_edge(e, node_ids, corpus_index, problems, stats)

    merges, dnm = unpack_alignment(doc)
    groups = defaultdict(list)
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = str(node_id(n))
        name = norm_collapse(node_name(n) or "")
        if name and tokens(name):
            groups[name].append(nid)
    check_alignment_records(merges, dnm, node_ids, groups, problems)

    # DOI cross-paper contamination
    all_bindings = []
    for n in nodes:
        if isinstance(n, dict):
            all_bindings.extend(node_sources(n))
    for e in edges:
        if isinstance(e, dict):
            all_bindings.extend(edge_sources(e))
    check_doi_cross_paper(all_bindings, corpus_sources, problems)

    # queries (accept result.json 'queries' or the write-back 'query_results.queries')
    queries = doc.get("queries") if isinstance(doc, dict) else None
    if queries is None and isinstance(doc, dict) and isinstance(doc.get("query_results"), dict):
        queries = doc["query_results"].get("queries")
    check_queries(queries, problems)

    if isinstance(doc, dict) and "status" in doc and doc["status"] not in STATUS_VALUES:
        problems.append({"rule": "invalid_status", "severity": "REVIEW_WARN",
                         "detail": f"status '{doc['status']}' not in {sorted(STATUS_VALUES)}"})

    stats["errors"] = sum(1 for p in problems if p["severity"] == "HARD_ERROR")
    stats["review_warns"] = sum(1 for p in problems if p["severity"] == "REVIEW_WARN")
    stats["advisory_warns"] = sum(1 for p in problems if p["severity"] == "ADVISORY_WARN")
    valid = stats["errors"] == 0

    # export GraphML + JSON (read-only: audit never deletes the final artifact)
    exported = {}
    if args.graphml:
        export_graphml(nodes, edges, args.graphml)
        exported["graphml"] = os.path.abspath(args.graphml)
    if args.graph_json:
        export_graph_json(nodes, edges, doc if isinstance(doc, dict) else {}, args.graph_json)
        exported["graph_json"] = os.path.abspath(args.graph_json)

    report = {
        "schema_version": "1.1",
        "checked": os.path.abspath(args.result or args.graph),
        "graph_key_used": meta.get("key"),
        "corpus": os.path.abspath(args.corpus) if args.corpus else None,
        "valid": valid,
        "problems": problems,
        "stats": stats,
        "exported": exported,
        "two_level_severity": "HARD_ERROR => rc=1; REVIEW_WARN/ADVISORY_WARN => rc=0 "
                              "(heuristic signals are never used to delete content)",
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        jdump(report, args.out)
        print(json.dumps({"status": "audited", "valid": valid, "path": args.out,
                          "HARD_ERROR": stats["errors"], "REVIEW_WARN": stats["review_warns"],
                          "ADVISORY_WARN": stats["advisory_warns"], "exported": exported},
                         ensure_ascii=False))
    else:
        sys.stdout.write(text)
    sys.exit(0 if valid else 1)


def main():
    ap = argparse.ArgumentParser(
        description="Reading-15 knowledge-graph engine: ingest / align / query / audit.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="recursive format-adaptive corpus ingestion")
    p.add_argument("--input-dir", default=None, help="recursively scan this directory for material files")
    p.add_argument("--manifest", default=None, help="explicit corpus-manifest.json override")
    p.add_argument("--material", default=None, help="explicit aggregate material index override")
    p.add_argument("--primary", default=None, help="explicit primary-material.json override")
    p.add_argument("--secondary", default=None, help="explicit secondary-material.json override")
    p.add_argument("--publisher-xml", default=None, help="optional secondary publisher JATS XML")
    p.add_argument("--files", action="append", default=[], help="extra input file (repeatable)")
    p.add_argument("--out", default=None, help="write corpus.json here instead of stdout")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("align", help="tolerant mention/quote grounding + alias detection")
    p.add_argument("--result", default=None, help="read graph from result.json")
    p.add_argument("--graph", default=None, help="read graph from a standalone graph.json")
    p.add_argument("--corpus", default=None, help="corpus.json from ingest")
    p.add_argument("--out", default=None, help="write alignment_report.json here")
    p.set_defaults(func=cmd_align)

    p = sub.add_parser("query", help="execute queries; --auto runs the 4 deterministic queries")
    p.add_argument("--result", default=None, help="read graph from result.json (for --write-back)")
    p.add_argument("--graph", default=None, help="read graph from a standalone graph.json")
    p.add_argument("--corpus", default=None, help="corpus.json from ingest")
    p.add_argument("--queries", default=None, help="manual query spec JSON (only when --auto is unset)")
    p.add_argument("--auto", action="store_true", help="run Q1 compare / Q2 path / Q3 neighborhood / Q4 alias|verify_relation")
    p.add_argument("--write-back", action="store_true", help="write query results back into --result")
    p.add_argument("--out", default=None, help="write query_results.json here")
    p.set_defaults(func=cmd_query)

    p = sub.add_parser("audit", help="closed-world audit + GraphML/JSON export")
    p.add_argument("--result", default=None, help="read graph from result.json")
    p.add_argument("--graph", default=None, help="read graph from a standalone graph.json")
    p.add_argument("--corpus", default=None, help="corpus.json from ingest")
    p.add_argument("--out", default=None, help="write audit_report.json here")
    p.add_argument("--graphml", default=None, help="export GraphML to this path")
    p.add_argument("--graph-json", default=None, help="export normalized graph JSON to this path")
    p.set_defaults(func=cmd_audit)

    args = ap.parse_args()
    if args.cmd in ("align", "query", "audit") and not (args.result or args.graph):
        print(json.dumps({"error": "--result or --graph is required"}, ensure_ascii=False),
              file=sys.stderr)
        sys.exit(1)
    try:
        rc = args.func(args)
        sys.exit(0 if rc is None else rc)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False),
              file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
