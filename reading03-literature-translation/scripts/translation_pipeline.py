#!/usr/bin/env python3
"""Deterministic literature-translation pipeline for the literature-translation Skill.

V4 engine (reading-03 / product-arena-01). Stdlib-only; optional third-party
backends degrade gracefully. This script never invents a translation: it
produces machine-checkable scaffolding and verification, while the host agent
does the actual translation.

Subcommands
-----------
segment <input|--input-dir> --out SEG.json --out-glossary GLOSS.json [--out-md F]
    One-command preprocessing for MD / TXT / JSON / JATS XML / PDF:
      * auto-discovers the real material under a directory (never hardcodes a name)
      * splits into paragraphs with stable para_id + page + section
      * masks 6 conflict-free placeholder classes (CODE/MATH/URL/CITE/REF/NUM)
        so fragile content survives translation verbatim
      * extracts an initial locked glossary (chemical formulas kept verbatim)
chunks <segment.json> [--out F] [--max-chars N] [--overlap K]
    Optional long-text continuation chunks with carried context.
verify --target RESULT.json [--segments SEG.json] [--glossary GLOSS.json] [--strict] [--out F]
    Read-only final review of /app/output/result.json:
      * exact Fraction SI-unit conversion (degC <-> K etc); equivalent units ->
        REVIEW_WARN, magnitude errors -> HARD_ERROR
      * same-paragraph cross-group number swap interception
      * para_id bijection, placeholder conservation, locked-glossary consistency,
        negation/hedge drift
    Exit codes: default 0 (no HARD_ERROR) / 1 (HARD_ERROR present);
    --strict: 0 clean / 1 REVIEW_WARN only / 2 HARD_ERROR.
render --target RESULT.json [--out F]
    Deterministically re-render /app/output/bilingual_translation.md from the
    masked result.json, resolving placeholders back to original content.
"""
import argparse
import json
import os
import re
import sys
from collections import Counter, OrderedDict
from fractions import Fraction

UTF8 = "utf-8"
_F = Fraction

# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
PAGE_RE = re.compile(r"<<<PAGE\s+(\d+)>>>", re.IGNORECASE)
TOKEN_KINDS = ("CODE", "MATH", "URL", "CITE", "REF", "NUM")
TOKEN_RE = re.compile(r"\[\[(?:CODE|MATH|URL|CITE|REF|NUM)_\d+\]\]")


def read_text(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return fh.read()


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_text(path, text):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        fh.write(text)


def jdump(obj, path):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def collapse_ws(text):
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(])", text)
    return [collapse_ws(p) for p in parts if collapse_ws(p)]


# --------------------------------------------------------------------------- #
# input discovery + parsing (MD / TXT / JSON / JATS XML / PDF)
# --------------------------------------------------------------------------- #
SKIP_NAMES = {"case.json", "task.md", "resources.yaml", "readme.md", "github_url.txt"}
EXT_PRIORITY = {
    ".pdf": 0, ".xml": 1, ".md": 2, ".txt": 3, ".json": 4,
    ".tex": 5, ".bib": 6, ".ris": 7,
}


def discover_material(path, input_dir):
    """Return the best candidate material file path, or None."""
    if path and os.path.isfile(path):
        return path
    root = path if (path and os.path.isdir(path)) else (input_dir or "/input")
    if not root or not os.path.isdir(root):
        return None
    candidates = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            if fn.lower() in SKIP_NAMES:
                continue
            ext = os.path.splitext(fn)[1].lower()
            prio = EXT_PRIORITY.get(ext, 10)
            rel = os.path.relpath(dirpath, root)
            depth = 0 if rel == "." else rel.count(os.sep) + 1
            candidates.append((depth, prio, len(fn), os.path.join(dirpath, fn)))
    candidates.sort(key=lambda t: (t[0], t[1], t[2]))
    return candidates[0][3] if candidates else None


def parse_pdf(path):
    """Return list of blocks; each block is (section, page, text)."""
    try:
        from harbor_case import extract_pdf_text  # local shared helper
        text, backend = extract_pdf_text(path)
    except Exception as exc:  # noqa: BLE001
        return [], f"pdf-extract-failed:{type(exc).__name__}:{exc}", "none"
    blocks, page, cur = [], None, []
    for ln in text.splitlines():
        m = PAGE_RE.search(ln)
        if m:
            if cur:
                blocks.append(("body", page, "\n".join(cur)))
                cur = []
            page = int(m.group(1))
            continue
        cur.append(ln)
    if cur:
        blocks.append(("body", page, "\n".join(cur)))
    return blocks, None, backend


SECTION_CANON = {
    "abstract": "abstract", "summary": "abstract",
    "introduction": "body", "background": "body",
    "methods": "body", "method": "body", "materials": "body",
    "experimental": "body", "results": "body", "discussion": "body",
    "conclusion": "conclusion", "conclusions": "conclusion",
    "references": "references", "reference": "references",
}


def canonical_section(name):
    if not name:
        return "body"
    n = name.strip().lower()
    for k, v in SECTION_CANON.items():
        if k in n:
            return v
    return "body"


HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
CAPTION_HEAD_RE = re.compile(
    r"^(Figure|Fig\.?|Table|Scheme|Chart)\s*\.?\s*\d+[.:]?\s*", re.IGNORECASE)
TITLE_LINE_RE = re.compile(r"^Title\s*:\s*(.+)$", re.IGNORECASE)
PLAIN_SEC_RE = re.compile(
    r"^(Abstract|Summary|Introduction|Background|Methods?|Materials?(?:\s+and\s+Methods)?|"
    r"Experimental(?: section)?|Results?(?:\s+and\s+Discussion)?|Discussion|"
    r"Conclusions?|References?|Keywords?)\s*:?\s*$", re.IGNORECASE)
INLINE_SEC_RE = re.compile(
    r"^(Abstract|Summary|Introduction|Background|Methods?|Materials?(?:\s+and\s+Methods)?|"
    r"Experimental(?: section)?|Results?(?:\s+and\s+Discussion)?|Discussion|Conclusions?|"
    r"References?|Body)\s*:\s*(.+)$", re.IGNORECASE)


def parse_plain_text(text, fmt="txt"):
    """MD/TXT: return blocks (section, page, text)."""
    blocks = []
    lines = text.splitlines()
    section, page, cur = "body", None, []
    seen_content = False

    def flush():
        nonlocal cur
        body = "\n".join(cur).strip()
        cur = []
        if body:
            blocks.append((section, page, body))

    for ln in lines:
        m = PAGE_RE.search(ln)
        if m:
            page = int(m.group(1))
            continue
        tm = TITLE_LINE_RE.match(ln.strip())
        if tm and not blocks and not seen_content:
            flush()
            blocks.append(("title", page, collapse_ws(tm.group(1))))
            seen_content = True
            section = "title"
            continue
        im = INLINE_SEC_RE.match(ln.strip())
        if im:
            flush()
            section = canonical_section(im.group(1))
            cur.append(im.group(2))
            seen_content = True
            continue
        pm = PLAIN_SEC_RE.match(ln.strip())
        if pm:
            flush()
            section = canonical_section(pm.group(1))
            seen_content = True
            continue
        hm = HEADING_RE.match(ln.strip())
        if hm:
            title = collapse_ws(hm.group(2))
            if hm.group(1) == "#" and not blocks and not seen_content:
                blocks.append(("title", page, title))
                seen_content = True
                section = "title"
                continue
            flush()
            section = canonical_section(title)
            seen_content = True
            continue
        cm = CAPTION_HEAD_RE.match(ln.strip())
        if cm and len(ln.strip()) < 200:
            flush()
            section = "caption"
            cur.append(ln)
            seen_content = True
            continue
        cur.append(ln)
        if ln.strip():
            seen_content = True
    flush()
    return blocks


def parse_jats(path):
    """JATS XML: return blocks (section, page, text)."""
    import xml.etree.ElementTree as ET
    tree = ET.parse(path)
    root = tree.getroot()
    blocks = []

    def walk_sec(elem, section):
        for child in elem:
            tag = child.tag.split("}")[-1].lower()
            if tag == "title":
                section = canonical_section("".join(child.itertext()))
            elif tag == "sec":
                walk_sec(child, section)
            elif tag == "p":
                t = collapse_ws(" ".join(child.itertext()))
                if t:
                    blocks.append((section, None, t))
            elif tag in ("fig", "table-wrap"):
                for c in child.iter():
                    if c.tag.split("}")[-1].lower() == "caption":
                        cap = collapse_ws(" ".join(c.itertext()))
                        if cap:
                            blocks.append(("caption", None, cap))

    for child in root.iter():
        tag = child.tag.split("}")[-1].lower()
        if tag == "article-title":
            t = collapse_ws(" ".join(child.itertext()))
            if t:
                blocks.append(("title", None, t))
        elif tag == "abstract":
            walk_sec(child, "abstract")
        elif tag == "body":
            walk_sec(child, "body")
        elif tag in ("back", "ref-list"):
            for p in child.iter():
                if p.tag.split("}")[-1].lower() in ("title", "ref"):
                    t = collapse_ws(" ".join(p.itertext()))
                    if t and t.lower() != "references":
                        blocks.append(("references", None, t))
    return blocks


def parse_json_material(path):
    """JSON: flatten common literature keys into blocks."""
    data = read_json(path)
    blocks = []

    def add(text, section):
        if isinstance(text, str) and text.strip():
            blocks.append((section, None, collapse_ws(text)))
        elif isinstance(text, list):
            for item in text:
                add(item, section)

    def walk(obj, section):
        if isinstance(obj, dict):
            for key in ("title", "article_title", "headline"):
                if obj.get(key):
                    add(obj[key], "title")
            for key in ("abstract", "summary"):
                if obj.get(key):
                    add(obj[key], "abstract")
            for key in ("introduction", "background", "methods", "materials",
                        "results", "discussion", "conclusion", "conclusions"):
                if obj.get(key):
                    add(obj[key], canonical_section(key))
            for key in ("captions", "caption", "figure_captions", "table_captions"):
                if obj.get(key):
                    add(obj[key], "caption")
            for key in ("sections", "paragraphs", "content", "body", "text"):
                if obj.get(key):
                    if isinstance(obj[key], list) and all(
                            isinstance(x, dict) and ("text" in x or "content" in x or "section" in x)
                            for x in obj[key]):
                        for x in obj[key]:
                            sec = canonical_section(x.get("section") or x.get("title") or "body")
                            add(x.get("text") or x.get("content") or "", sec)
                    else:
                        walk(obj[key], "body")
        elif isinstance(obj, list):
            for item in obj:
                walk(item, section)

    walk(data, "body")
    if not blocks:
        blocks.append(("body", None, json.dumps(data, ensure_ascii=False)))
    return blocks


def parse_material(path):
    """Return (blocks, backend_or_error)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return parse_pdf(path)
    try:
        if ext == ".xml":
            blocks = parse_jats(path)
            return blocks, None, "jats-xml"
        text = read_text(path)
    except Exception as exc:  # noqa: BLE001
        return [], f"read-failed:{type(exc).__name__}:{exc}", "none"
    if ext == ".json":
        return parse_json_material(path), None, "json"
    return parse_plain_text(text, ext), None, ("markdown" if ext == ".md" else "text")


# --------------------------------------------------------------------------- #
# placeholder masking (6 conflict-free classes)
# --------------------------------------------------------------------------- #
CODE_PAT = re.compile(r"```[\s\S]*?```|`[^`\n]+`")
MATH_PAT = re.compile(
    r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$[^$\n]+\$")
URL_PAT = re.compile(
    r"\b(?:https?://|ftp://|doi:\s*|arxiv:\s*)[^\s\]\)\}\"]+", re.IGNORECASE)
CITE_PAT = re.compile(
    r"\\cite\w*(?:\[[^\]]*\])?\{[^}]+\}"
    r"|\[[0-9]+(?:\s*[,;–—-]\s*[0-9]+)*\]"
    r"|\([A-Z][A-Za-z\-]+(?:\s+(?:and|&|et\s+al\.?)\s+[A-Z][A-Za-z\-]+)?,?\s+\d{4}[a-z]?"
    r"(?:;\s*[A-Z][A-Za-z\-]+(?:\s+(?:and|&|et\s+al\.?)\s+[A-Z][A-Za-z\-]+)?,?\s+\d{4}[a-z]?)*\)")
REF_PAT = re.compile(
    r"\b(?:Fig(?:ure)?s?\.?|Figure|Table|Eq(?:uation)?s?\.?|Equation|Scheme|Section|"
    r"Ref(?:erence)?s?\.?)\s*(?:\(?\s*\[?\s*\d+(?:[.,]\d+)*(?:\s*[–—-]\s*\d+(?:[.,]\d+)*)?"
    r"\s*\]?\s*\)?)", re.IGNORECASE)
UNIT_LOOK = (
    r"(?:kJ/mol|kJ|kDa|kHz|MHz|GHz|keV|MeV|mmol|kPa|MPa|mM|µM|μM|uM|nM|mL|µL|μL|uL|"
    r"mg|kg|eV|mV|mA|mW|nm|µm|μm|um|cm|mm|Da|mol|J|Pa|min|Hz|°C|℃|%|"
    r"deg(?:rees)?\s*C|"
    r"[VAMKLWgsh](?![A-Za-z]))")
NUM_PAT = re.compile(
    r"(?<![\w.])(?:\d+(?:[.,]\d+)+|\d+(?:\.\d+)?[eE][+-]?\d+|\d+)"
    r"(?![\d.,]|\s*" + UNIT_LOOK + r")")


def _mask_span(span, pattern, kind, counters, placeholders):
    def repl(m):
        counters[kind] = counters.get(kind, 0) + 1
        token = "[[%s_%d]]" % (kind, counters[kind])
        placeholders.append({"token": token, "kind": kind, "text": m.group(0)})
        return token
    return pattern.sub(repl, span)


def mask_text(text, counters=None, placeholders=None):
    """Mask protected spans. Returns (masked, placeholders)."""
    if counters is None:
        counters = {k: 0 for k in TOKEN_KINDS}
    if placeholders is None:
        placeholders = []
    out = []
    pos = 0
    for m in TOKEN_RE.finditer(text):
        out.append(_apply_all_passes(text[pos:m.start()], counters, placeholders))
        out.append(m.group(0))
        pos = m.end()
    out.append(_apply_all_passes(text[pos:], counters, placeholders))
    return "".join(out), placeholders


def _apply_all_passes(span, counters, placeholders):
    for kind, pat in (("CODE", CODE_PAT), ("MATH", MATH_PAT), ("URL", URL_PAT),
                      ("CITE", CITE_PAT), ("REF", REF_PAT), ("NUM", NUM_PAT)):
        parts = []
        pos = 0
        for m in TOKEN_RE.finditer(span):
            parts.append(_mask_span(span[pos:m.start()], pat, kind, counters, placeholders))
            parts.append(m.group(0))
            pos = m.end()
        parts.append(_mask_span(span[pos:], pat, kind, counters, placeholders))
        span = "".join(parts)
    return span


# --------------------------------------------------------------------------- #
# initial locked glossary extraction
# --------------------------------------------------------------------------- #
CHEM_FORMULA_RE = re.compile(
    r"\b(?:[A-Z][a-z]?[0-9]*){2,}(?:\s*[·•]\s*(?:[A-Z][a-z]?[0-9]*){1,})*\b")
ACRONYM_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,9}(?:-[A-Z0-9]{1,4})?\b")
TERM_RE = re.compile(
    r"\b[A-Za-z][A-Za-z\-]{3,}(?:ation|ition|ution|tion|sion|ion|ity|ities|ivity|"
    r"ency|ancy|ance|ence|ism|osis|olysis|lysis|genesis|metry|graphy|ology|scope|"
    r"scopy|thesis|zyme|mer|ase|ene|ide|ite|one|ol|yl|ane|ium)\b", re.IGNORECASE)


def extract_initial_glossary(paragraphs):
    """Heuristic initial locked glossary. Chemical formulas verbatim-protected."""
    terms = OrderedDict()
    priority_text = []
    for p in paragraphs:
        if p.get("section") in ("title", "abstract"):
            priority_text.append(p["source"])
    priority = " ".join(priority_text)
    full = " ".join(p["source"] for p in paragraphs)

    def add(src, target, verbatim, basis):
        if not src or src.lower() in terms:
            return
        terms[src.lower()] = {
            "source": src, "target": target, "verbatim": verbatim,
            "scope": "all", "basis": basis,
        }

    term_stop = {"reference", "references", "figure", "fig", "table", "section",
                 "equation", "scheme", "method", "methods", "material", "group",
                 "groups", "result", "results", "using", "based", "shown", "also"}

    for m in CHEM_FORMULA_RE.finditer(full):
        formula = m.group(0).strip()
        if len(formula) > 3 and re.search(r"[0-9]", formula) and re.search(r"[A-Z]", formula):
            add(formula, formula, True, "chemical formula; kept verbatim")
    for m in ACRONYM_RE.finditer(priority):
        acr = m.group(0).strip()
        if acr.isupper() or (len(acr) >= 3 and sum(c.isupper() for c in acr) >= 2):
            add(acr, "", False, "acronym; first use in title/abstract")
    for m in TERM_RE.finditer(priority):
        term = m.group(0).strip()
        if term.lower() not in terms and term.lower() not in term_stop:
            add(term, "", False, "domain term in title/abstract")
    for m in TERM_RE.finditer(full):
        term = m.group(0).strip()
        if term.lower() not in terms and term.lower() not in term_stop:
            add(term, "", False, "domain term in body")
    return {"terms": list(terms.values()),
            "note": "initial heuristic glossary; the host agent MUST fill empty `target` "
                    "values before translating and keep them locked across all sections"}


# --------------------------------------------------------------------------- #
# segment
# --------------------------------------------------------------------------- #
def split_block_paragraphs(block_text):
    raw = re.split(r"\n\s*\n", block_text.strip())
    paras = []
    for r in raw:
        kept = [ln.strip() for ln in r.splitlines() if ln.strip() and not PAGE_RE.search(ln)]
        clean = collapse_ws(" ".join(kept))
        if clean:
            paras.append(clean)
    return paras


def cmd_segment(args):
    path = discover_material(args.input, args.input_dir)
    if not path:
        print(json.dumps({"error": "no material found under /input"}, ensure_ascii=False),
              file=sys.stderr)
        return 1
    blocks, err, backend = parse_material(path)
    if not blocks:
        print(json.dumps({"error": err or "no extractable text", "path": path},
                         ensure_ascii=False), file=sys.stderr)
        return 1

    counters = {k: 0 for k in TOKEN_KINDS}
    paragraphs = []
    for section, page, text in blocks:
        for para in split_block_paragraphs(text):
            pid = "p%03d" % (len(paragraphs) + 1)
            masked, placeholders = mask_text(para, counters, [])
            sentences = split_sentences(para)
            paragraphs.append({
                "para_id": pid,
                "page": page,
                "section": section,
                "char_count": len(para),
                "source": para,
                "source_masked": masked,
                "placeholders": placeholders,
                "sentences": [{"sent_id": "%ss%02d" % (pid, i + 1), "text": s}
                              for i, s in enumerate(sentences)],
            })

    glossary = extract_initial_glossary(paragraphs)
    result = {
        "material": path,
        "format": backend,
        "paragraph_count": len(paragraphs),
        "total_chars": sum(p["char_count"] for p in paragraphs),
        "section_coverage": sorted({p["section"] for p in paragraphs}),
        "paragraphs": paragraphs,
        "glossary": glossary,
    }
    if args.out:
        jdump(result, args.out)
    if args.out_glossary:
        jdump(glossary, args.out_glossary)
    if args.out_md:
        render_masked_md(result, args.out_md)

    print(json.dumps({
        "status": "segmented",
        "material": path,
        "format": backend,
        "paragraphs": len(paragraphs),
        "total_chars": result["total_chars"],
        "sections": result["section_coverage"],
        "placeholders": {k: counters[k] for k in TOKEN_KINDS},
        "glossary_terms": len(glossary["terms"]),
        "segments": args.out,
        "glossary": args.out_glossary,
    }, ensure_ascii=False, indent=2))
    if not args.out and not args.out_glossary:
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def render_masked_md(seg, path):
    lines = ["# 待翻译原文（占位符保护版）", ""]
    lines.append("> 翻译时请把每个 `[[KIND_n]]` 占位符**逐字保留**到译文中；"
                 "数字带单位的量（如 2.35 eV）保持可见并逐字保留数值。")
    legend = {}
    for p in seg.get("paragraphs", []):
        for ph in p.get("placeholders", []):
            legend.setdefault(ph["token"], ph["text"])
    if legend:
        lines.append("## 占位符图例")
        lines.append("| 占位符 | 原文内容 |")
        lines.append("|---|---|")
        for tok in sorted(legend):
            lines.append("| %s | %s |" % (tok, legend[tok].replace("|", "\\|").replace("\n", " ")))
        lines.append("")
    cur_section = None
    for p in seg.get("paragraphs", []):
        if p.get("section") != cur_section:
            cur_section = p.get("section")
            lines.append("## 章节：%s" % (cur_section or "body"))
        page = "" if p.get("page") is None else "（p.%s）" % p["page"]
        lines.append("### %s %s" % (p["para_id"], page))
        lines.append(p["source_masked"])
        lines.append("")
    write_text(path, "\n".join(lines) + "\n")


# --------------------------------------------------------------------------- #
# chunks
# --------------------------------------------------------------------------- #
def tail_of(paragraph, n):
    if not n:
        return ""
    sents = paragraph.get("sentences", [])
    return " ".join(s["text"] for s in sents[-n:])


def cmd_chunks(args):
    seg = read_json(args.segment)
    paragraphs = seg.get("paragraphs", [])
    chunks, cur, cur_chars, carry = [], [], 0, ""

    def flush():
        nonlocal cur, cur_chars
        if not cur:
            return
        text = "\n\n".join("[%s] %s" % (p["para_id"], p["source_masked"]) for p in cur)
        chunks.append({
            "chunk_id": "c%03d" % (len(chunks) + 1),
            "para_ids": [p["para_id"] for p in cur],
            "char_count": cur_chars,
            "prev_context": carry,
            "text": text,
        })

    for p in paragraphs:
        pc = p["char_count"]
        if cur and cur_chars + pc > args.max_chars:
            flush()
            carry = tail_of(cur[-1], args.overlap)
            cur, cur_chars = [], 0
        cur.append(p)
        cur_chars += pc
    flush()
    result = {"source_segment": args.segment, "max_chars": args.max_chars,
              "overlap_sentences": args.overlap, "chunk_count": len(chunks), "chunks": chunks}
    if args.out:
        jdump(result, args.out)
        print(json.dumps({"status": "chunked", "path": args.out,
                          "chunks": len(chunks)}, ensure_ascii=False))
    else:
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


# --------------------------------------------------------------------------- #
# quantity extraction + exact Fraction SI conversion
# --------------------------------------------------------------------------- #
UNITS = {
    "kg": ("mass", _F(1)), "g": ("mass", _F(1, 1000)), "mg": ("mass", _F(1, 10 ** 6)),
    "μg": ("mass", _F(1, 10 ** 9)), "µg": ("mass", _F(1, 10 ** 9)), "ug": ("mass", _F(1, 10 ** 9)),
    "ng": ("mass", _F(1, 10 ** 12)),
    "m": ("length", _F(1)), "cm": ("length", _F(1, 100)), "mm": ("length", _F(1, 1000)),
    "µm": ("length", _F(1, 10 ** 6)), "μm": ("length", _F(1, 10 ** 6)), "um": ("length", _F(1, 10 ** 6)),
    "nm": ("length", _F(1, 10 ** 9)),
    "s": ("time", _F(1)), "ms": ("time", _F(1, 1000)), "min": ("time", _F(60)),
    "h": ("time", _F(3600)), "hr": ("time", _F(3600)),
    "mol": ("amount", _F(1)), "mmol": ("amount", _F(1, 1000)),
    "µmol": ("amount", _F(1, 10 ** 6)), "μmol": ("amount", _F(1, 10 ** 6)),
    "umol": ("amount", _F(1, 10 ** 6)), "nmol": ("amount", _F(1, 10 ** 9)),
    "K": ("temperature", _F(1)),
    "°C": ("temperature", _F(1), _F(5463, 20)),
    "℃": ("temperature", _F(1), _F(5463, 20)),
    "V": ("voltage", _F(1)), "mV": ("voltage", _F(1, 1000)), "kV": ("voltage", _F(1000)),
    "A": ("current", _F(1)), "mA": ("current", _F(1, 1000)),
    "µA": ("current", _F(1, 10 ** 6)), "μA": ("current", _F(1, 10 ** 6)), "uA": ("current", _F(1, 10 ** 6)),
    "W": ("power", _F(1)), "mW": ("power", _F(1, 1000)), "kW": ("power", _F(1000)),
    "J": ("energy", _F(1)), "kJ": ("energy", _F(1000)),
    "eV": ("energy", _F(1602176634, 10 ** 28)), "meV": ("energy", _F(1602176634, 10 ** 31)),
    "keV": ("energy", _F(1602176634, 10 ** 25)), "MeV": ("energy", _F(1602176634, 10 ** 22)),
    "Hz": ("frequency", _F(1)), "kHz": ("frequency", _F(1000)),
    "MHz": ("frequency", _F(10 ** 6)), "GHz": ("frequency", _F(10 ** 9)),
    "Pa": ("pressure", _F(1)), "kPa": ("pressure", _F(1000)), "MPa": ("pressure", _F(10 ** 6)),
    "L": ("volume", _F(1)), "mL": ("volume", _F(1, 1000)),
    "µL": ("volume", _F(1, 10 ** 6)), "μL": ("volume", _F(1, 10 ** 6)), "uL": ("volume", _F(1, 10 ** 6)),
    "M": ("concentration", _F(1)), "mM": ("concentration", _F(1, 1000)),
    "µM": ("concentration", _F(1, 10 ** 6)), "μM": ("concentration", _F(1, 10 ** 6)),
    "uM": ("concentration", _F(1, 10 ** 6)), "nM": ("concentration", _F(1, 10 ** 9)),
    "Da": ("molar_mass", _F(1)), "kDa": ("molar_mass", _F(1000)),
    "%": ("dimensionless", _F(1, 100)),
}
UNIT_ALIASES = {
    "秒": "s", "毫秒": "ms", "分钟": "min", "分": "min", "小时": "h", "时": "h",
    "毫克": "mg", "克": "g", "千克": "kg", "微克": "µg", "纳克": "ng",
    "毫升": "mL", "升": "L", "微升": "µL",
    "摩尔": "mol", "毫摩尔": "mmol", "微摩尔": "µmol",
    "焦耳": "J", "千焦": "kJ", "电子伏": "eV", "电子伏特": "eV",
    "瓦": "W", "瓦特": "W", "千瓦": "kW", "毫瓦": "mW",
    "伏": "V", "伏特": "V", "毫伏": "mV", "千伏": "kV",
    "安": "A", "安培": "A", "毫安": "mA", "微安": "µA",
    "帕": "Pa", "帕斯卡": "Pa", "千帕": "kPa", "兆帕": "MPa",
    "赫兹": "Hz", "千赫": "kHz", "兆赫": "MHz", "吉赫": "GHz",
    "米": "m", "厘米": "cm", "毫米": "mm", "微米": "µm", "纳米": "nm",
    "摩尔每升": "M", "毫摩尔每升": "mM", "微摩尔每升": "µM", "纳摩尔每升": "nM",
    "摄氏度": "°C", "度": "°C", "开尔文": "K", "开": "K",
    "degrees C": "°C", "degree C": "°C", "deg C": "°C", "degC": "°C",
    "百分比": "%", "道尔顿": "Da", "千道尔顿": "kDa",
}
UNIT_NAMES = sorted(set(UNITS.keys()) | set(UNIT_ALIASES.keys()), key=len, reverse=True)
NUMBER_RE = re.compile(r"(?<![\w.])([+\-−]?\d+(?:[.,]\d+)*(?:[eE][+-]?\d+)?)")


def parse_number(s):
    s = s.strip().replace(",", "").replace("−", "-")
    if not s:
        return None
    if "e" in s.lower():
        m = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)[eE]([+-]?\d+)", s)
        if not m:
            return None
        mant = _F(m.group(1))
        exp = int(m.group(2))
        return mant * (_F(10) ** exp) if exp >= 0 else mant / (_F(10) ** (-exp))
    try:
        return _F(s)
    except Exception:  # noqa: BLE001
        return None


def extract_quantities(text):
    qs = []
    for m in NUMBER_RE.finditer(text):
        val = parse_number(m.group(1))
        if val is None:
            continue
        rest = text[m.end():]
        i = 0
        while i < len(rest) and rest[i] in " \t":
            i += 1
        candidate = rest[i:]
        unit_raw = None
        for name in UNIT_NAMES:
            if candidate.startswith(name):
                after = candidate[len(name):]
                if name.isascii() and name[-1].isalpha() and after and after[0].isalpha():
                    continue
                unit_raw = name
                break
        unit = UNIT_ALIASES.get(unit_raw, unit_raw) if unit_raw else None
        qs.append({"raw": m.group(1) + ((" " + unit_raw) if unit_raw else ""),
                   "value": val, "unit": unit})
    return qs


def canonicalize(value, unit):
    if unit is None:
        return ("dimensionless", value)
    spec = UNITS.get(unit)
    if spec is None:
        return ("unknown:" + unit, value)
    dim, factor = spec[0], spec[1]
    offset = spec[2] if len(spec) > 2 else None
    if offset is not None:
        return (dim, value * factor + offset)
    return (dim, value * factor)


def q_equal(dim, a, b):
    if dim == "temperature":
        return abs(a - b) <= _F(6, 10)
    return a == b


# --------------------------------------------------------------------------- #
# negation / hedge vocabularies
# --------------------------------------------------------------------------- #
NEG_EN = re.compile(
    r"\b(?:not|no|none|never|neither|nor|cannot|can't|without|absent|lack|lacks|"
    r"lacking|failed|unable|unlikely|rarely|hardly)\b|\bnon-", re.IGNORECASE)
NEG_ZH = re.compile(r"不|无|未|非|没有|无法|不能|不可|缺乏|丧失|否则|难以|很少|罕见|否定")
HEDGE_EN = re.compile(
    r"\b(?:may|might|could|can|suggest|suggests|suggested|indicate|indicates|"
    r"likely|probably|perhaps|appear|appears|tend|tends|potentially|presumably|"
    r"possibly|proposed|hypothesized)\b", re.IGNORECASE)
HEDGE_ZH = re.compile(r"可能|或许|也许|大概|或可|表明|提示|倾向于|潜在|推测|假设|似乎|可能地")
STRONG_ZH = re.compile(r"证明|证实|必然|肯定|一定|确定|毫无疑问|确实|显然|必定|证实了|证明了")


# --------------------------------------------------------------------------- #
# verify
# --------------------------------------------------------------------------- #
ALLOWED_STATUS = {"completed", "partial", "unverifiable", "refused"}


def get_paragraphs_from_result(result):
    bt = result.get("bilingual_translation")
    if isinstance(bt, dict) and isinstance(bt.get("paragraphs"), list):
        return bt["paragraphs"], bt
    for key in ("paragraphs", "translations", "segments", "alignment"):
        v = result.get(key)
        if isinstance(v, list):
            return v, result
    return [], result


def get_glossary_terms(result, glossary_path):
    if glossary_path and os.path.isfile(glossary_path):
        g = read_json(glossary_path)
        return g.get("terms", [])
    g = result.get("glossary")
    if isinstance(g, dict):
        return g.get("terms", [])
    if isinstance(g, list):
        return g
    return []


def resolve_translation(translation, placeholders):
    mapping = {p["token"]: p.get("text", "") for p in placeholders}
    def repl(m):
        return mapping.get(m.group(0), m.group(0))
    return TOKEN_RE.sub(repl, translation or "")


def check_paragraph(seg_p, tgt_p):
    """Run per-paragraph checks. Returns dict of findings + counters."""
    findings = {"hard": [], "warn": []}
    source = seg_p.get("source", "")
    translation = tgt_p.get("translation") or ""
    placeholders = seg_p.get("placeholders", [])

    src_tokens = [p["token"] for p in placeholders]
    tgt_tokens = TOKEN_RE.findall(translation)
    src_counter = Counter(src_tokens)
    tgt_counter = Counter(tgt_tokens)

    # placeholder conservation
    if src_counter or tgt_counter:
        if tgt_counter == src_counter:
            pass
        elif not tgt_counter and src_counter:
            findings["warn"].append({
                "check": "placeholder_conservation", "kind": "resolved_translation",
                "detail": "translation has no placeholders while source has %d; "
                          "conservation skipped for protected spans" % len(src_tokens)})
        else:
            dropped = sorted((src_counter - tgt_counter).elements())
            extra = sorted((tgt_counter - src_counter).elements())
            if dropped:
                findings["hard"].append({
                    "check": "placeholder_conservation", "kind": "placeholder_dropped",
                    "detail": "missing in translation: %s" % ", ".join(dropped)})
            if extra:
                findings["hard"].append({
                    "check": "placeholder_conservation", "kind": "placeholder_leaked",
                    "detail": "unexpected tokens in translation: %s" % ", ".join(extra)})

    resolved = resolve_translation(translation, placeholders)

    # numeric / unit checks (use masked forms so citation/figure numbers do not
    # pollute the quantity comparison)
    src_masked = seg_p.get("source_masked") or source
    src_qs = extract_quantities(src_masked)
    tgt_qs = extract_quantities(translation)
    src_canon = [canonicalize(q["value"], q["unit"]) for q in src_qs]
    tgt_canon = [canonicalize(q["value"], q["unit"]) for q in tgt_qs]
    used = [False] * len(tgt_qs)
    unmatched_src = []
    for i, (dim, val) in enumerate(src_canon):
        best = None
        for j in range(len(tgt_qs)):
            if used[j]:
                continue
            tdim, tval = tgt_canon[j]
            if tdim == dim and q_equal(dim, val, tval):
                if best is None:
                    best = j
                elif tgt_qs[j]["unit"] == src_qs[i]["unit"]:
                    best = j
                    break
        if best is None:
            unmatched_src.append(src_qs[i])
            continue
        used[best] = True
        if (src_qs[i]["unit"] or None) != (tgt_qs[best]["unit"] or None):
            findings["warn"].append({
                "check": "si_unit_conversion", "kind": "equivalent_unit_reformatted",
                "detail": "%s -> %s (equivalent after SI conversion; confirm intent)" % (
                    src_qs[i]["raw"], tgt_qs[best]["raw"])})
    for i, q in enumerate(tgt_qs):
        if not used[i]:
            findings["warn"].append({
                "check": "si_unit_conversion", "kind": "extra_quantity_in_translation",
                "detail": "quantity present only in translation: %s" % q["raw"]})
    for q in unmatched_src:
        findings["hard"].append({
            "check": "si_unit_conversion", "kind": "quantity_missing_or_changed",
            "detail": "no matching quantity in translation for: %s" % q["raw"]})

    # same-paragraph cross-group number swap: only the clean two-value reversal
    # (e.g. Group A X%, Group B Y% -> A组 Y%, B组 X%) is worth flagging; longer
    # sequences legitimately reorder across languages.
    src_vals = [c[1] for c in src_canon]
    tgt_vals = [c[1] for c in tgt_canon]
    if (len(src_vals) == 2 and src_vals == list(reversed(tgt_vals))
            and src_vals != tgt_vals):
        findings["warn"].append({
            "check": "cross_group_number_swap", "kind": "possible_number_swap",
            "detail": "two values reversed in translation: src=%s tgt=%s; "
                      "confirm group/label assignment" % (
                          [str(v) for v in src_vals], [str(v) for v in tgt_vals])})

    # negation / hedge drift
    src_neg = len(NEG_EN.findall(source))
    tgt_neg = len(NEG_ZH.findall(resolved))
    if src_neg > tgt_neg:
        findings["warn"].append({
            "check": "negation_drift", "kind": "possible_dropped_negation",
            "detail": "source negation markers %d vs target %d" % (src_neg, tgt_neg)})
    src_hedge = len(HEDGE_EN.findall(source))
    tgt_hedge = len(HEDGE_ZH.findall(resolved))
    tgt_strong = len(STRONG_ZH.findall(resolved))
    if src_hedge > 0 and tgt_hedge == 0 and tgt_strong > 0:
        findings["warn"].append({
            "check": "hedge_drift", "kind": "possible_hedge_strengthening",
            "detail": "source hedge markers %d but target uses strong-claim words %d" % (
                src_hedge, tgt_strong)})

    return findings


def cmd_verify(args):
    target_path = args.target or "/app/output/result.json"
    if not os.path.isfile(target_path):
        print(json.dumps({"error": "target result.json not found: %s" % target_path},
                         ensure_ascii=False), file=sys.stderr)
        return 2 if args.strict else 1
    result = read_json(target_path)
    paras, _ = get_paragraphs_from_result(result)
    tgt_by_id = {}
    dup_ids = []
    for p in paras:
        pid = p.get("para_id")
        if pid in tgt_by_id:
            dup_ids.append(pid)
        tgt_by_id[pid] = p

    segments = None
    seg_path = args.segments or "/app/work/segments.json"
    if os.path.isfile(seg_path):
        segments = read_json(seg_path).get("paragraphs", [])
    else:
        segments = [{"para_id": p.get("para_id"), "source": p.get("source", ""),
                     "placeholders": [], "page": p.get("page"),
                     "section": p.get("section", "body")} for p in paras]

    glossary_terms = get_glossary_terms(result, args.glossary)

    report = {"target": target_path, "hard_errors": [], "review_warns": [],
              "summary": {}}
    src_ids = [p["para_id"] for p in segments]
    tgt_ids = list(tgt_by_id.keys())
    src_set, tgt_set = set(src_ids), set(tgt_ids)
    if dup_ids:
        report["hard_errors"].append({
            "check": "para_id_bijection", "kind": "duplicate_para_id",
            "detail": "duplicate para_id in result.json: %s" % ", ".join(dup_ids)})
    missing = sorted(src_set - tgt_set)
    unknown = sorted(tgt_set - src_set)
    if missing:
        report["hard_errors"].append({
            "check": "para_id_bijection", "kind": "missing_paragraph",
            "detail": "source paragraphs without translation: %s" % ", ".join(missing)})
    if unknown:
        report["hard_errors"].append({
            "check": "para_id_bijection", "kind": "unknown_para_id",
            "detail": "translation para_ids not in source: %s" % ", ".join(unknown)})

    empty_paras = []
    for p in paras:
        if p.get("para_id") in src_set and not (p.get("translation") or "").strip():
            empty_paras.append(p.get("para_id"))
    if empty_paras:
        report["review_warns"].append({
            "check": "para_id_bijection", "kind": "empty_translation",
            "detail": "translation empty for: %s (mark untranslated + uncertainty)" %
                      ", ".join(empty_paras)})

    # per-paragraph checks
    seg_by_id = {p["para_id"]: p for p in segments}
    for tgt_p in paras:
        pid = tgt_p.get("para_id")
        seg_p = seg_by_id.get(pid)
        if seg_p is None:
            continue
        f = check_paragraph(seg_p, tgt_p)
        for item in f["hard"]:
            item["para_id"] = pid
            report["hard_errors"].append(item)
        for item in f["warn"]:
            item["para_id"] = pid
            report["review_warns"].append(item)

    # glossary consistency (target term present, source term not leaked)
    translation_all = "\n".join(resolve_translation(p.get("translation") or "",
                                                    seg_by_id.get(p.get("para_id"), {}).get("placeholders", []))
                                for p in paras)
    for term in glossary_terms:
        src = (term.get("source") or "").strip()
        tgt = (term.get("target") or "").strip()
        verbatim = bool(term.get("verbatim"))
        if not src:
            continue
        if not tgt:
            if result.get("status") == "completed":
                report["review_warns"].append({
                    "check": "glossary_consistency", "kind": "glossary_target_unfilled",
                    "detail": "term '%s' has empty target while status=completed" % src})
            continue
        if contains_term(translation_all, tgt) is False:
            report["review_warns"].append({
                "check": "glossary_consistency", "kind": "locked_target_missing",
                "detail": "locked target '%s' not found in translation" % tgt})
        if not verbatim and src and contains_term(translation_all, src):
            report["review_warns"].append({
                "check": "glossary_consistency", "kind": "source_term_leak",
                "detail": "source term '%s' still appears in translation" % src})

    # status sanity
    status = result.get("status")
    if status not in ALLOWED_STATUS:
        report["hard_errors"].append({
            "check": "status", "kind": "invalid_status",
            "detail": "status=%r not in %s" % (status, sorted(ALLOWED_STATUS))})

    report["summary"] = {
        "paragraphs_source": len(segments),
        "paragraphs_target": len(paras),
        "hard_errors": len(report["hard_errors"]),
        "review_warns": len(report["review_warns"]),
        "glossary_terms": len(glossary_terms),
    }
    if args.out:
        jdump(report, args.out)
    print(json.dumps(report["summary"], ensure_ascii=False))
    if report["hard_errors"]:
        for e in report["hard_errors"]:
            print("HARD_ERROR: %s %s: %s" % (e.get("para_id", "-"),
                                             e.get("kind", ""), e.get("detail", "")),
                  file=sys.stderr)
    for w in report["review_warns"]:
        print("REVIEW_WARN: %s %s: %s" % (w.get("para_id", "-"),
                                          w.get("kind", ""), w.get("detail", "")),
              file=sys.stderr)

    if args.strict:
        if report["hard_errors"]:
            return 2
        if report["review_warns"]:
            return 1
        return 0
    return 1 if report["hard_errors"] else 0


def contains_term(text, term):
    t = term.strip()
    if not t:
        return None
    if re.fullmatch(r"[ -~]+", t):
        return re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(t),
                         text, re.IGNORECASE) is not None
    return t in text


# --------------------------------------------------------------------------- #
# render (deterministic clean bilingual markdown from result.json)
# --------------------------------------------------------------------------- #
def cmd_render(args):
    target_path = args.target or "/app/output/result.json"
    result = read_json(target_path)
    paras, _ = get_paragraphs_from_result(result)
    lines = ["# 双语对照译文（Bilingual Translation）", ""]
    legend = {}
    seg_by_id = {}
    seg_path = args.segments or "/app/work/segments.json"
    if os.path.isfile(seg_path):
        for p in read_json(seg_path).get("paragraphs", []):
            seg_by_id[p["para_id"]] = p
            for ph in p.get("placeholders", []):
                legend[ph["token"]] = ph["text"]
    if legend:
        lines.append("> 本文件已把翻译时的保护占位符还原为原文内容。")
    cur_section = None
    for p in paras:
        pid = p.get("para_id")
        seg_p = seg_by_id.get(pid, {})
        section = p.get("section") or seg_p.get("section")
        if section != cur_section:
            cur_section = section
            lines.append("## %s" % (cur_section or "body"))
        page = "" if p.get("page") is None else "（p.%s）" % p.get("page")
        lines.append("### %s %s" % (pid, page))
        src = p.get("source") or seg_p.get("source", "")
        tgt = p.get("translation") or ""
        tgt = resolve_translation(tgt, seg_p.get("placeholders", []))
        status = p.get("status", "translated" if tgt.strip() else "untranslated")
        lines.append("- **原文**: %s" % collapse_ws(src))
        lines.append("- **译文**: %s" % collapse_ws(tgt))
        if status not in ("translated", "completed"):
            lines.append("- **状态**: %s" % status)
        lines.append("")
    out = args.out or "/app/output/bilingual_translation.md"
    write_text(out, "\n".join(lines) + "\n")
    print(json.dumps({"status": "rendered", "path": out, "paragraphs": len(paras)},
                     ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(
        description="Literature-translation pipeline (segment/chunks/verify/render)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("segment", help="preprocess material: paragraphs + placeholders + glossary")
    p.add_argument("input", nargs="?", default=None,
                   help="material file or directory (auto-detected if omitted)")
    p.add_argument("--input-dir", default="/input",
                   help="directory to auto-discover material (default /input)")
    p.add_argument("--out", default=None, help="write segment JSON here")
    p.add_argument("--out-glossary", default=None, help="write initial locked glossary JSON here")
    p.add_argument("--out-md", default=None, help="write masked working text (Markdown) here")
    p.set_defaults(func=cmd_segment)

    p = sub.add_parser("chunks", help="group paragraphs into continuation chunks by char budget")
    p.add_argument("segment")
    p.add_argument("--out", default=None)
    p.add_argument("--max-chars", type=int, default=3000)
    p.add_argument("--overlap", type=int, default=1)
    p.set_defaults(func=cmd_chunks)

    p = sub.add_parser("verify", help="two-level final review of result.json")
    p.add_argument("--target", default="/app/output/result.json")
    p.add_argument("--segments", default=None, help="segment JSON (default /app/work/segments.json)")
    p.add_argument("--glossary", default=None, help="glossary JSON (default from result.json)")
    p.add_argument("--strict", action="store_true",
                   help="escalate REVIEW_WARN to rc=1 and HARD_ERROR to rc=2")
    p.add_argument("--out", default=None, help="write verification report JSON here")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("render", help="re-render clean bilingual_translation.md from result.json")
    p.add_argument("--target", default="/app/output/result.json")
    p.add_argument("--segments", default=None, help="segment JSON (for placeholder resolution)")
    p.add_argument("--out", default="/app/output/bilingual_translation.md")
    p.set_defaults(func=cmd_render)

    args = ap.parse_args()
    try:
        rc = args.func(args)
        sys.exit(0 if rc is None else rc)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
