#!/usr/bin/env python3
"""notes_engine.py -- deterministic literature structured-notes engine (Reading 10).

Subcommands (all stdlib-first; PDF backends are optional and degrade gracefully):

  outline SOURCE_OR_DIR
      Read MD / TXT / JSON / JATS XML / PDF and emit a paragraph outline. Every
      paragraph gets: section_id, para_id, exact Unicode codepoint interval
      [char_start, char_end) into the canonical full text, and a 12-char sha256
      prefix of the normalized paragraph text. This is the deterministic anchor
      layer the agent later cites; it never writes paper content itself.

  audit-notes --result RESULT [--outline OUTLINE | --source SOURCE]
      Two-level audit of the final result.json or structured_notes.md:
        HARD_ERROR     (rc=1): truly nonexistent anchor, fabricated citation
                       (<35% word overlap for verbatim quote/citation fields),
                       missing output_contract field / case_id mismatch.
        CRITICAL_REVIEW(rc=0): suspected digit transposition (41 vs 14) and
                       cross-section numeric variance -- visible, non-blocking.
        ADVISORY_WARN  (rc=0): weak grounding / possible paraphrase, other hints.
      The checker adapts to arbitrary field naming by recursively scanning any
      dict that carries anchor-like and/or text-like keys, and it trims its scope
      by --requested-fields (or the output_contract keys when --contract is set).

  dedup-knowledge --result RESULT
      Optional condition-preserving dedup report for knowledge points; only run
      when a note set has more than ~10 cards. Never deletes content itself.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET

UTF8 = "utf-8"
SHA_LEN = 12
PAGE_RE = re.compile(r"<<<PAGE\s+(\d+)>>>")

ANCHOR_KEYS = {
    "locator", "anchor", "source", "sources", "ref", "cite", "citation",
    "page", "pages", "para_id", "section_id", "char_start", "char_end",
    "sha256", "sha256_prefix",
}
TEXT_KEYS = {
    "quote", "definition", "text", "content", "statement", "claim", "finding",
    "value", "takeaway", "note", "summary", "description", "term", "heading",
    "title", "provenance_role", "preconditions", "results", "result", "purpose",
    "methods", "method", "method_conditions", "data", "main_findings",
    "key_findings", "research_question", "hypothesis", "conclusion",
    "limitations", "comparability_note", "not_reported", "aliases",
    "future_work", "discussion", "background",
}
VERBATIM_KEYS = {"quote", "citation", "cite", "excerpt"}

STOP_WORDS = {
    "the", "and", "for", "with", "that", "was", "were", "are", "this", "these",
    "those", "from", "into", "our", "their", "its", "has", "had", "have", "not",
    "than", "then", "also", "using", "between", "among", "of", "to", "in", "on",
    "a", "an", "by", "as", "or", "at", "per", "vs", "via",
}

NUM_UNIT_RE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*"
    r"(%|(?:mg|kg|g|ml|l|μl|µl|mm|cm|nm|μm|µm|m|s|ms|min|h|hr|°c|°f|k|mol|mmol|"
    r"hz|khz|mhz|ghz|v|w|j|n|u|iu|odds|ci|mmhg|da|bp|kb|mb|gb|times|fold|"
    r"yr|years|days|weeks|months|patients|samples|participants|groups|"
    r"cells|seeds|runs|replicates|epochs|layers)\b)",
    re.I,
)
UNIT_NORMALIZE = {
    "μl": "ul", "µl": "ul", "μm": "um", "µm": "um", "μ": "u", "µ": "u",
    "°c": "c", "°f": "f", "times": "x", "fold": "x",
}

HEADING_SPECS = [
    ("abstract", "abstract"),
    ("introduction", "introduction"),
    ("background", "background"),
    ("related work", "related-work"),
    ("literature review", "literature-review"),
    ("research question", "research-question"),
    ("research questions", "research-question"),
    ("hypothesis", "hypothesis"),
    ("materials and methods", "materials-methods"),
    ("methods and materials", "methods-materials"),
    ("methodology", "methodology"),
    ("methods", "methods"),
    ("experimental setup", "experimental-setup"),
    ("experimental design", "experimental-design"),
    ("evaluation", "evaluation"),
    ("results and discussion", "results-discussion"),
    ("results", "results"),
    ("discussion and conclusion", "discussion-conclusion"),
    ("discussion", "discussion"),
    ("conclusion", "conclusion"),
    ("conclusions", "conclusion"),
    ("limitations and future work", "limitations-future-work"),
    ("limitations", "limitations"),
    ("future work", "future-work"),
    ("acknowledgments", "acknowledgments"),
    ("acknowledgements", "acknowledgments"),
    ("references", "references"),
    ("bibliography", "references"),
    ("appendix", "appendix"),
    ("supplementary material", "supplementary"),
    ("supplementary information", "supplementary"),
]

CONNECTORS = {
    "and", "of", "the", "in", "for", "with", "to", "on", "a", "an", "vs", "via",
    "using", "by", "from", "at", "as", "or", "into", "per",
}
NUM_HEAD_RE = re.compile(r"^(\d+(?:\.\d+)*)[.)]\s+(.+)$")


# --------------------------------------------------------------------------- #
# text normalization
# --------------------------------------------------------------------------- #
def norm_text(s):
    s = unicodedata.normalize("NFKC", s or "")
    return s.replace("\u00ad", "")


def norm_ws(s):
    s = norm_text(s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def sha12(s):
    return hashlib.sha256(norm_ws(s).encode(UTF8)).hexdigest()[:SHA_LEN]


def slug(s):
    s = norm_ws(s).lower()
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", s).strip("-")
    return s or "sec"


def is_title_case(s):
    words = [w for w in s.split() if any(c.isalpha() for c in w) or w == "&"]
    if len(words) < 2 or not s[:1].isupper():
        return False
    bad = 0
    for w in words:
        if w == "&" or w[0].isupper() or w.lower() in CONNECTORS:
            continue
        bad += 1
    return bad == 0


def heading_info(s):
    s = norm_ws(s)
    if not s or len(s) > 80:
        return None
    m = NUM_HEAD_RE.match(s)
    if m:
        title = m.group(2)
        if len(title.split()) <= 12:
            return {"key": "sec-" + m.group(1), "heading": s}
    low = s.lower().rstrip(".:")
    for phrase, key in HEADING_SPECS:
        if low == phrase:
            return {"key": key, "heading": s}
        if low.startswith(phrase + " ") or low.startswith(phrase + ":") or \
                low.startswith(phrase + ".") or low.startswith(phrase + "："):
            if len(s.split()) <= 12 and is_title_case(s):
                return {"key": key, "heading": s}
    if s.isupper() and 2 <= len(s.split()) <= 8:
        return {"key": slug(s), "heading": s}
    return None


# --------------------------------------------------------------------------- #
# document loaders -> paragraphs / sections / pages
# --------------------------------------------------------------------------- #
def finalize_paragraphs(paragraphs, source, fmt, page_total):
    """Assign char offsets/ids over the canonical full text."""
    full_text = "\n\n".join(p["text"] for p in paragraphs)
    pos = 0
    for p in paragraphs:
        p["sha256"] = sha12(p["text"])
        p["char_start"] = pos
        p["char_end"] = pos + len(p["text"])
        pos = p["char_end"] + 2
    # assign para_id per section in order of appearance
    counter = {}
    for p in paragraphs:
        sid = p["section_id"]
        counter[sid] = counter.get(sid, 0) + 1
        p["para_id"] = "%s-para%03d" % (sid, counter[sid])
    sections = []
    seen = {}
    for p in paragraphs:
        sid = p["section_id"]
        if sid in seen:
            sections[seen[sid]]["char_end"] = p["char_end"]
            sections[seen[sid]]["end_para_id"] = p["para_id"]
        else:
            seen[sid] = len(sections)
            sections.append({
                "section_id": sid,
                "heading": p.get("heading") or sid,
                "char_start": p["char_start"],
                "char_end": p["char_end"],
                "start_para_id": p["para_id"],
                "end_para_id": p["para_id"],
            })
    doc = {
        "source": source,
        "format": fmt,
        "full_text_chars": len(full_text),
        "full_text_sha256": hashlib.sha256(full_text.encode(UTF8)).hexdigest(),
        "paragraphs": paragraphs,
        "sections": sections,
        "page_total": page_total,
    }
    return doc


def load_plain_text(text, source):
    """Line-based parser: a standalone heading line starts a section; following
    non-empty lines accumulate into paragraphs until a blank line or the next
    heading. This keeps single-line headings adjacent to body text."""
    paragraphs = []
    cur_sid = "body"
    cur_heading = "(no section)"
    buf = []

    def flush():
        if buf:
            s = norm_ws(" ".join(buf))
            if s:
                paragraphs.append({"text": s, "section_id": cur_sid,
                                   "heading": cur_heading})
            del buf[:]

    for raw in text.splitlines():
        line = norm_ws(raw)
        if not line:
            flush()
            continue
        h = heading_info(line)
        if h:
            flush()
            cur_sid = h["key"]
            cur_heading = h["heading"]
            continue
        buf.append(line)
    flush()
    return finalize_paragraphs(paragraphs, source, "text", None)


def keep_json_string(s):
    if len(s) >= 20:
        return True
    if len(s) >= 8 and (" " in s or "。" in s or "；" in s):
        return True
    return False


GENERIC_CONTENT_KEYS = {"p", "text", "content", "body", "paragraph", "abstract", "value"}
LABEL_KEYS = {"heading", "title", "name", "label", "section_title", "section"}


def walk_json_strings(obj, path, key_name, context, out):
    if isinstance(obj, dict):
        hint = context
        for sk in ("heading", "section_title", "section", "title", "name", "label"):
            if sk in obj and isinstance(obj[sk], str) and obj[sk].strip():
                hint = obj[sk]
                break
        for k, v in obj.items():
            if k in LABEL_KEYS and isinstance(v, str):
                continue  # label strings are structural, not content paragraphs
            child_ctx = hint
            if child_ctx is None and k not in GENERIC_CONTENT_KEYS:
                child_ctx = k
            walk_json_strings(v, path + "/" + str(k), k, child_ctx, out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            walk_json_strings(v, "%s[%d]" % (path, i), key_name, context, out)
    elif isinstance(obj, str):
        s = norm_ws(obj)
        if keep_json_string(s):
            sid = slug(context or key_name or "json")
            out.append({"text": s, "section_id": sid,
                        "heading": context or key_name or "json", "json_path": path})


def load_json_text(text, source):
    data = json.loads(text)
    paragraphs = []
    walk_json_strings(data, "$", None, None, paragraphs)
    if not paragraphs:
        raise RuntimeError("no text strings found in JSON document")
    return finalize_paragraphs(paragraphs, source, "json", None)


def jats_localname(tag):
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def load_jats_xml(text, source):
    root = ET.fromstring(text)
    paragraphs = []

    def first_child_text(elem, wanted):
        for child in elem:
            if jats_localname(child.tag) == wanted:
                return norm_ws(" ".join(child.itertext()))
        return None

    def walk(elem, sid, heading):
        local = jats_localname(elem.tag)
        if local == "sec":
            title = first_child_text(elem, "title")
            sid = slug(elem.get("id") or title or "sec")
            if title:
                heading = title
        elif local in ("p", "title", "label", "caption"):
            # Note: "abstract" is intentionally not captured here; its child <p>
            # elements are captured below, avoiding double-counted text.
            s = norm_ws(" ".join(elem.itertext()))
            if s:
                paragraphs.append({"text": s, "section_id": sid, "heading": heading})
        for child in elem:
            walk(child, sid, heading)

    title = first_child_text(root, "article-title") or first_child_text(root, "title")
    walk(root, "front", title or "front")
    if not paragraphs:
        raise RuntimeError("no <p>/<title> paragraphs found in XML document")
    return finalize_paragraphs(paragraphs, source, "jats_xml", None)


def split_pdf_pages(text):
    parts = PAGE_RE.split(text)
    pages = {}
    if len(parts) > 1:
        i = 1
        while i + 1 < len(parts):
            pages[int(parts[i])] = parts[i + 1]
            i += 2
        return pages
    chunks = [c for c in text.split("\f") if c.strip()]
    return {i + 1: c for i, c in enumerate(chunks)}


def _pdf_fitz(path):
    import fitz  # PyMuPDF (optional)
    pages = []
    doc = fitz.open(path)
    try:
        for pno, page in enumerate(doc, start=1):
            blocks = page.get_text("blocks") or []
            blocks.sort(key=lambda b: (round(b[1]), b[0]))
            txt = "\n".join(b[4].strip() for b in blocks
                            if isinstance(b[4], str) and b[4].strip())
            pages.append("\n<<<PAGE %d>>>\n%s" % (pno, txt))
    finally:
        doc.close()
    return "\n".join(pages)


def _pdf_pdfplumber(path):
    import pdfplumber  # optional
    parts = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            parts.append("\n<<<PAGE %d>>>\n%s" % (pno, page.extract_text() or ""))
    return "\n".join(parts)


def _pdf_pypdf(path):
    mod = None
    for name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(name)
            break
        except Exception:
            continue
    if mod is None:
        raise RuntimeError("no pypdf/PyPDF2 available")
    reader = mod.PdfReader(path)
    parts = []
    for pno, page in enumerate(reader.pages, start=1):
        parts.append("\n<<<PAGE %d>>>\n%s" % (pno, page.extract_text() or ""))
    return "\n".join(parts)


def _pdf_pdftotext(path):
    import subprocess
    proc = subprocess.run(["pdftotext", "-layout", path, "-"],
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "").strip() or "pdftotext failed")
    chunks = [c for c in re.split(r"\f", proc.stdout) if c.strip()]
    return "\n".join("\n<<<PAGE %d>>>\n%s" % (i + 1, c.strip())
                     for i, c in enumerate(chunks))


def extract_pdf(path):
    errors = []
    for name, fn in (("pymupdf", _pdf_fitz), ("pdfplumber", _pdf_pdfplumber),
                     ("pypdf", _pdf_pypdf), ("pdftotext-cli", _pdf_pdftotext)):
        try:
            return fn(path), name
        except Exception as exc:  # noqa: BLE001
            errors.append("%s: %s: %s" % (name, type(exc).__name__, exc))
    raise RuntimeError("PDF extraction failed: " + "; ".join(errors))


def load_pdf(path):
    text, backend = extract_pdf(path)
    pages = split_pdf_pages(text)
    paragraphs = []
    for pno in sorted(pages):
        cur_sid = "body"
        cur_heading = "(no section)"
        buf = []

        def flush():
            if buf:
                s = norm_ws(" ".join(buf))
                if s:
                    paragraphs.append({"text": s, "section_id": cur_sid,
                                       "heading": cur_heading, "page": pno})
                del buf[:]

        for raw in pages[pno].splitlines():
            line = norm_ws(raw)
            if not line:
                flush()
                continue
            h = heading_info(line)
            if h:
                flush()
                cur_sid = h["key"]
                cur_heading = h["heading"]
                continue
            buf.append(line)
        flush()
    return finalize_paragraphs(paragraphs, path, "pdf", max(pages) if pages else 0)


def load_document(path):
    if not os.path.isfile(path):
        raise RuntimeError("material not found: %s" % path)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return load_pdf(path)
    with open(path, "rb") as fh:
        raw = fh.read()
    text = raw.decode("utf-8-sig", errors="replace")
    stripped = text.lstrip()
    if ext in (".xml", ".nxml") or stripped.startswith("<"):
        return load_jats_xml(text, path)
    if ext == ".json" or stripped.startswith("{") or stripped.startswith("["):
        return load_json_text(text, path)
    return load_plain_text(text, path)


def discover_material(input_dir):
    """Pick the most likely primary material file under /input. Never returns
    case.json / task.md, and prefers PDF > JATS XML > JSON > MD > TXT, then the
    largest file within a type."""
    priority = {".pdf": 0, ".xml": 1, ".nxml": 1, ".json": 2, ".md": 3, ".txt": 4}
    cands = []
    for dirpath, _dirnames, filenames in os.walk(input_dir):
        for fn in sorted(filenames):
            if fn in ("case.json", "task.md"):
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext in priority:
                full = os.path.join(dirpath, fn)
                cands.append((priority[ext], -os.path.getsize(full), full))
    if not cands:
        raise RuntimeError("no readable material (.pdf/.xml/.json/.md/.txt) found under %s" % input_dir)
    cands.sort()
    return cands[0][2]


# --------------------------------------------------------------------------- #
# outline subcommand
# --------------------------------------------------------------------------- #
def cmd_outline(args):
    if args.source:
        source = args.source
    elif args.input_dir:
        source = discover_material(args.input_dir)
    else:
        print(json.dumps({"error": "provide --source <file> or --input-dir <dir>"},
                         ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    doc = load_document(source)
    outline = {
        "source": doc["source"],
        "format": doc["format"],
        "char_encoding": "unicode_codepoints (half-open [char_start, char_end))",
        "full_text_chars": doc["full_text_chars"],
        "full_text_sha256": doc["full_text_sha256"],
        "page_total": doc["page_total"],
        "sections": doc["sections"],
        "paragraphs": [{
            "section_id": p["section_id"],
            "para_id": p["para_id"],
            "char_start": p["char_start"],
            "char_end": p["char_end"],
            "sha256": p["sha256"],
            "page": p.get("page"),
            "text": p["text"],
        } for p in doc["paragraphs"]],
        "note": ("Deterministic anchor layer. Every paragraph anchor (para_id / "
                 "char interval / sha256 prefix) is reproducible from the source "
                 "file alone. Cite these anchors in result.json / structured_notes.md "
                 "so audit-notes can verify them mechanically."),
    }
    out_json = json.dumps(outline, ensure_ascii=False, indent=2)
    if args.out:
        _write(args.out, out_json)
        summary = {
            "status": "outlined",
            "path": args.out,
            "format": doc["format"],
            "paragraphs": len(doc["paragraphs"]),
            "sections": len(doc["sections"]),
            "full_text_chars": doc["full_text_chars"],
            "page_total": doc["page_total"],
        }
        if args.out_md:
            _write(args.out_md, render_outline_md(outline))
            summary["outline_md"] = args.out_md
        print(json.dumps(summary, ensure_ascii=False))
    else:
        sys.stdout.write(out_json)


def render_outline_md(outline):
    lines = [
        "# 文献段落大纲（notes_engine.py outline 自动生成，EXAMPLE）",
        "",
        "> 来源：`%s`；格式：%s；总 Unicode 字符：%d；页数：%s。" % (
            outline["source"], outline["format"], outline["full_text_chars"],
            outline["page_total"] if outline["page_total"] is not None else "N/A"),
        "> 锚点区间均为左闭右开 [char_start, char_end)。本大纲只做结构性切分，"
        "内容必须逐项回原文核对。",
        "",
    ]
    for sec in outline["sections"]:
        lines.append("## %s  (%s)" % (sec["heading"], sec["section_id"]))
        lines.append("- 区间：[%d, %d)" % (sec["char_start"], sec["char_end"]))
        lines.append("")
    lines.append("## 段落索引（示例，前 200 段）")
    lines.append("")
    for p in outline["paragraphs"][:200]:
        lines.append("- `%s` [%d,%d) sha=%s  %s" % (
            p["para_id"], p["char_start"], p["char_end"], p["sha256"],
            p["text"][:70] + ("…" if len(p["text"]) > 70 else "")))
    return "\n".join(lines) + "\n"


def _write(path, content):
    out_dir = os.path.dirname(os.path.abspath(path))
    os.makedirs(out_dir, exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        fh.write(content)


# --------------------------------------------------------------------------- #
# dedup-knowledge subcommand (optional, condition-preserving)
# --------------------------------------------------------------------------- #
def find_knowledge_points(obj):
    out = []
    if isinstance(obj, dict):
        for k in ("knowledge_points", "knowledge", "concepts", "points", "notes"):
            if k in obj and isinstance(obj[k], list):
                out.extend(x for x in obj[k] if isinstance(x, dict))
        for v in obj.values():
            out.extend(find_knowledge_points(v))
    elif isinstance(obj, list):
        for v in obj:
            out.extend(find_knowledge_points(v))
    return out


def norm_term(term):
    return norm_ws(str(term or "")).lower()


def cmd_dedup(args):
    with open(args.result, "r", encoding="utf-8-sig") as fh:
        result = json.load(fh)
    points = find_knowledge_points(result)
    groups = {}
    for p in points:
        key = norm_term(p.get("term") or p.get("name") or p.get("id"))
        if not key:
            continue
        groups.setdefault(key, []).append(p)
    dup_groups = []
    for key, members in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(members) > 1:
            dup_groups.append({
                "term": key,
                "count": len(members),
                "members": members,
                "suggestion": ("merge aliases into one card and keep every distinct "
                               "preconditions/provenance_role; do NOT drop conditions"),
            })
    report = {
        "total_points": len(points),
        "duplicate_groups": len(dup_groups),
        "groups": dup_groups[:50],
        "note": "Condition-preserving report only; no result.json was modified.",
    }
    out_json = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        _write(args.out, out_json)
    else:
        sys.stdout.write(out_json)


# --------------------------------------------------------------------------- #
# audit-notes subcommand (two-level severity)
# --------------------------------------------------------------------------- #
def words(s):
    s = norm_ws(s).lower()
    return [w for w in re.findall(r"[0-9a-z\u4e00-\u9fff]+", s)
            if len(w) >= 2 and w not in STOP_WORDS]


def overlap_ratio(q, hay):
    qw = words(q)
    if not qw:
        return 0.0
    hs = set(words(hay))
    hit = sum(1 for w in qw if w in hs)
    return hit / float(len(qw))


def pick_fields(obj, fields):
    if not isinstance(obj, dict) or not fields:
        return obj
    out = {}
    for f in fields:
        if f in obj:
            out[f] = obj[f]
    return out


def collect_items(obj, path="$"):
    items = []
    if isinstance(obj, dict):
        anchor = {k: obj[k] for k in ANCHOR_KEYS
                  if k in obj and isinstance(obj[k], (str, int, float))}
        # Any string-valued key is treated as text when the object carries an
        # anchor, so the checker adapts to arbitrary field naming. Objects
        # without anchors only contribute if they use the standard text keys.
        text = {}
        for k, v in obj.items():
            if isinstance(v, str) and v.strip():
                if anchor or k in TEXT_KEYS:
                    text[k] = v
        if anchor or text:
            items.append({"path": path, "anchor": anchor, "text": text})
        for k, v in obj.items():
            items.extend(collect_items(v, path + "/" + str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            items.extend(collect_items(v, "%s[%d]" % (path, i)))
    return items


def parse_pages(locator):
    loc = str(locator or "")
    m = re.search(r"第\s*(\d+)\s*[页-]\s*(\d+)?", loc)
    if m:
        return int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
    m = re.search(r"\bpp?\.?\s*(\d+)\s*(?:[-–—~至到]\s*(\d+))?", loc, re.I)
    if m:
        return int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
    m = re.search(r"\bpages?\s*(\d+)\s*(?:[-–—~至到]\s*(\d+))?", loc, re.I)
    if m:
        return int(m.group(1)), (int(m.group(2)) if m.group(2) else None)
    m = re.search(r"\bpage\s*(\d+)", loc, re.I)
    if m:
        return int(m.group(1)), None
    return None, None


def check_anchor_existence(item, doc):
    issues = []
    a = item.get("anchor", {})
    para_ids = {p["para_id"] for p in doc["paragraphs"]}
    sec_ids = {s["section_id"] for s in doc["sections"]}
    sec_ids |= {p["section_id"] for p in doc["paragraphs"]}
    hashes = {p["sha256"] for p in doc["paragraphs"]}
    if "sha256" in a or "sha256_prefix" in a:
        h = str(a.get("sha256") or a.get("sha256_prefix")).strip().lower()[:SHA_LEN]
        if h and h not in hashes:
            issues.append({"severity": "HARD_ERROR", "code": "nonexistent_anchor_sha256",
                           "path": item["path"], "detail": h})
    if "section_id" in a:
        sid = str(a["section_id"])
        if sid and sid not in sec_ids:
            issues.append({"severity": "HARD_ERROR", "code": "nonexistent_section_id",
                           "path": item["path"], "detail": sid})
    if "para_id" in a:
        pid = str(a["para_id"])
        if pid and pid not in para_ids:
            issues.append({"severity": "HARD_ERROR", "code": "nonexistent_para_id",
                           "path": item["path"], "detail": pid})
    if "char_start" in a:
        try:
            cs = int(a["char_start"])
            ce = int(a.get("char_end", cs))
            if cs < 0 or ce > doc.get("full_text_chars", 0) or cs > ce:
                issues.append({"severity": "HARD_ERROR", "code": "out_of_range_char_interval",
                               "path": item["path"], "detail": "%d-%d" % (cs, ce)})
        except (TypeError, ValueError):
            issues.append({"severity": "HARD_ERROR", "code": "malformed_char_interval",
                           "path": item["path"], "detail": str(a.get("char_start"))})
    page_total = doc.get("page_total")
    if page_total:
        for key in ("page", "pages", "locator", "anchor"):
            if key in a:
                start, _end = parse_pages(a[key])
                if start is not None and (start < 1 or start > page_total):
                    issues.append({"severity": "HARD_ERROR", "code": "nonexistent_page",
                                   "path": item["path"],
                                   "detail": "%s -> page %d (max %d)" % (key, start, page_total)})
                    break
    return issues


def check_quote_overlap(item, doc):
    issues = []
    if not doc.get("paragraphs"):
        return issues
    para_texts = [p["text"] for p in doc["paragraphs"]]
    for key in VERBATIM_KEYS:
        q = item["text"].get(key)
        if not q:
            continue
        best = max((overlap_ratio(q, t) for t in para_texts), default=0.0)
        if best < 0.35:
            issues.append({
                "severity": "HARD_ERROR", "code": "fabricated_citation_low_overlap",
                "path": item["path"], "detail": "best word overlap %.2f for %s" % (best, key),
            })
    # non-verbatim claim text: weak grounding is advisory, not a hard error
    other = {k: v for k, v in item["text"].items() if k not in VERBATIM_KEYS}
    if other:
        sample = max(other.values(), key=len)
        best = max((overlap_ratio(sample, t) for t in para_texts), default=0.0)
        if best < 0.35 and item.get("anchor"):
            issues.append({
                "severity": "ADVISORY_WARN", "code": "weak_grounding_possible_paraphrase",
                "path": item["path"], "detail": "best word overlap %.2f" % best,
            })
    return issues


def reversed_pair(a, b):
    sa, sb = str(a), str(b)
    return len(sa) == len(sb) and len(sa) >= 2 and sa == sb[::-1] and sa != sb


def find_transpositions(text):
    nums = re.findall(r"\b(\d{2,4})\b", text)
    found = []
    for i in range(len(nums)):
        for j in range(i + 1, len(nums)):
            if reversed_pair(nums[i], nums[j]):
                found.append((nums[i], nums[j]))
    return found


def numeric_context(text):
    pairs = []
    for m in NUM_UNIT_RE.finditer(norm_ws(text)):
        unit = (m.group(2) or "unitless").lower()
        unit = UNIT_NORMALIZE.get(unit, unit)
        try:
            val = float(m.group(1))
        except ValueError:
            continue
        pairs.append((val, unit))
    return pairs


def audit_items(items, doc, result_obj):
    raw = []
    for item in items:
        raw.extend(check_anchor_existence(item, doc))
        raw.extend(check_quote_overlap(item, doc))
        # digit transposition (heuristic -> CRITICAL_REVIEW only)
        for k, v in item["text"].items():
            for pair in find_transpositions(v):
                raw.append({
                    "severity": "CRITICAL_REVIEW", "code": "possible_digit_transposition",
                    "path": item["path"], "field": k,
                    "detail": "%s vs %s (suspected order swap)" % pair,
                })
    # cross-section numeric variance (heuristic -> CRITICAL_REVIEW only)
    raw.extend(cross_section_numeric_variance(items))
    hard = [r for r in raw if r["severity"] == "HARD_ERROR"]
    critical = [r for r in raw if r["severity"] == "CRITICAL_REVIEW"]
    advisory = [r for r in raw if r["severity"] == "ADVISORY_WARN"]
    return hard, critical, advisory


def cross_section_numeric_variance(items):
    by_unit = {}
    for item in items:
        section = section_key(item)
        blob = " ".join(item["text"].values())
        for val, unit in numeric_context(blob):
            by_unit.setdefault(unit, {}).setdefault(section, set()).add(val)
    out = []
    for unit, per_sec in sorted(by_unit.items()):
        if len(per_sec) < 2:
            continue
        distinct = {round(v, 6) for vals in per_sec.values() for v in vals}
        if len(distinct) < 2:
            continue
        detail = "; ".join("%s=%s" % (s, sorted(vals)) for s, vals in sorted(per_sec.items()))
        out.append({
            "severity": "CRITICAL_REVIEW", "code": "cross_section_numeric_variance",
            "detail": "unit '%s' has differing values across sections -> %s" % (unit, detail),
        })
    return out[:50]


def section_key(item):
    # use the top-level field name as a coarse section context
    path = item.get("path", "$")
    parts = [p for p in path.split("/") if p and not p.startswith("[") and p != "$"]
    return parts[0] if parts else "$"


def md_blocks(text):
    blocks = []
    cur_heading = "$"
    cur_lines = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            if cur_lines:
                blocks.append((cur_heading, cur_lines))
            cur_heading = line.lstrip("#").strip() or "$"
            cur_lines = []
        else:
            cur_lines.append(line)
    if cur_lines:
        blocks.append((cur_heading, cur_lines))
    return blocks


def md_block_item(heading, lines):
    anchor = {}
    text = {}
    for line in lines:
        m = re.match(r"^[-*]\s*([A-Za-z_][A-Za-z0-9_ -]{0,40})\s*[:：]\s*(.+)$", line.strip())
        if m:
            key = m.group(1).strip().lower().replace(" ", "_")
            val = m.group(2).strip()
            if key in ANCHOR_KEYS:
                anchor[key] = val
            elif key in TEXT_KEYS:
                text[key] = val
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2:
            key = cells[0].lower().replace(" ", "_")
            val = cells[1]
            if key in ANCHOR_KEYS:
                anchor[key] = val
            elif key in TEXT_KEYS:
                text[key] = val
        # inline page anchors: (p3) / p3 / 第3页
        for m in re.finditer(r"(?:\(?\b[pP]{1,2}\.?\.?\s*\d{1,3}\b\)?|第\s*\d+\s*页)", line):
            anchor.setdefault("locator", m.group(0))
    if not anchor and not text:
        # keep block-level page mentions for page existence check
        for m in re.finditer(r"\b(?:page|p)\.?\s*(\d{1,3})\b", " ".join(lines), re.I):
            anchor.setdefault("page", m.group(1))
    return {"path": "$/" + heading, "anchor": anchor, "text": text}


def load_result(path):
    if not os.path.isfile(path):
        raise RuntimeError("result not found: %s" % path)
    with open(path, "r", encoding="utf-8-sig") as fh:
        raw = fh.read()
    if path.lower().endswith(".json") or raw.lstrip().startswith(("{", "[")):
        try:
            return json.loads(raw), "json"
        except ValueError as exc:
            raise RuntimeError("cannot parse result.json: %s" % exc)
    return raw, "md"


def cmd_audit(args):
    result_obj, fmt = load_result(args.result)

    # determine requested scope: --contract output_contract keys win, then flags
    requested = None
    contract = None
    case = None
    if args.contract:
        with open(args.contract, "r", encoding="utf-8-sig") as fh:
            case = json.load(fh)
        contract = case.get("output_contract")
        if isinstance(contract, dict):
            requested = sorted(contract.keys())
        elif args.requested_fields:
            requested = [f.strip() for f in args.requested_fields.split(",") if f.strip()]
    elif args.requested_fields:
        requested = [f.strip() for f in args.requested_fields.split(",") if f.strip()]

    # build anchor layer: prefer outline (exact), else re-derive from source
    if args.outline:
        with open(args.outline, "r", encoding="utf-8-sig") as fh:
            outline = json.load(fh)
        doc = {
            "paragraphs": outline.get("paragraphs", []),
            "sections": outline.get("sections", []),
            "full_text_chars": outline.get("full_text_chars", 0),
            "page_total": outline.get("page_total"),
        }
    elif args.source:
        doc = load_document(args.source)
    else:
        doc = {"paragraphs": [], "sections": [], "full_text_chars": 0, "page_total": None}

    if fmt == "json":
        scope = pick_fields(result_obj, requested)
        items = collect_items(scope)
    else:
        items = [md_block_item(h, ls) for h, ls in md_blocks(result_obj)]
        items = [it for it in items if it["anchor"] or it["text"]]

    hard, critical, advisory = audit_items(items, doc, result_obj)

    # light contract presence check (full recursive check is verify_contract.py)
    if fmt == "json" and isinstance(contract, dict):
        for key in contract:
            if key not in result_obj:
                hard.append({
                    "severity": "HARD_ERROR", "code": "contract_field_missing",
                    "path": "$", "detail": key,
                })
        if isinstance(case, dict) and "case_id" in case and \
                result_obj.get("case_id") != case.get("case_id"):
            hard.append({
                "severity": "HARD_ERROR", "code": "case_id_mismatch",
                "path": "$",
                "detail": "result=%r case=%r" % (result_obj.get("case_id"), case.get("case_id")),
            })

    counts = {"HARD_ERROR": len(hard), "CRITICAL_REVIEW": len(critical),
              "ADVISORY_WARN": len(advisory)}
    report = {
        "result": args.result,
        "format": fmt,
        "requested_fields": requested,
        "checked_items": len(items),
        "counts": counts,
        "hard_errors": hard,
        "critical_reviews": critical,
        "advisory_warns": advisory,
        "summary": "hard_errors_found" if hard else "ok",
        "note": ("Two-level audit: HARD_ERROR blocks (rc=1); CRITICAL_REVIEW and "
                 "ADVISORY_WARN are non-blocking hints (rc=0). The script never "
                 "modifies or deletes final deliverables."),
    }
    out_json = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        _write(args.out, out_json)
    else:
        sys.stdout.write(out_json)
    if args.lenient:
        sys.exit(0)
    sys.exit(1 if hard else 0)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(
        description="Deterministic literature structured-notes engine (Reading 10)."
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("outline", help="read MD/TXT/JSON/JATS XML/PDF and emit a "
                                        "deterministic paragraph outline with anchors")
    p.add_argument("--source", default=None, help="single material file path")
    p.add_argument("--input-dir", default=None, help="auto-discover material under this dir")
    p.add_argument("--out", default=None, help="write outline JSON to this path")
    p.add_argument("--out-md", default=None, help="additionally write a readable outline Markdown")
    p.set_defaults(func=cmd_outline)

    p = sub.add_parser("dedup-knowledge", help="condition-preserving dedup report for knowledge points")
    p.add_argument("--result", required=True, help="path to result.json")
    p.add_argument("--out", default=None, help="write report JSON to this path")
    p.set_defaults(func=cmd_dedup)

    p = sub.add_parser("audit-notes", help="two-level audit of result.json or structured_notes.md")
    p.add_argument("--result", required=True, help="path to result.json or structured_notes.md")
    p.add_argument("--outline", default=None, help="outline JSON from 'outline' (exact anchor layer)")
    p.add_argument("--source", default=None, help="source material to re-derive anchors from")
    p.add_argument("--contract", default=None, help="path to /input/case.json (output_contract keys)")
    p.add_argument("--requested-fields", default=None,
                   help="comma-separated top-level fields to restrict the audit scope")
    p.add_argument("--out", default=None, help="write audit report JSON to this path")
    p.add_argument("--lenient", action="store_true", help="always exit 0 (report only)")
    p.set_defaults(func=cmd_audit)

    args = ap.parse_args()
    try:
        rc = args.func(args)
        sys.exit(0 if rc is None else rc)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
