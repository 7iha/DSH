#!/usr/bin/env python3
"""Deterministic layout-aware PDF parser toolkit for the literature-document-parsing
Skill (Reading 01). This is the V5 core engine: it never invents content and always
keeps the original text as evidence.

Subcommands
-----------
probe      Detect container PDF tools + PDF health and recommend a routing plan.
parse      Guarded columns, chrome/coverage checks, three-layer tables, true-line
           OCR aggregation, formulas, and a traceable document IR with exports.
render     Render selected pages to PNG for visual review.
selftest   Run deterministic unit checks on pure geometry, OCR and IR logic.

All paths are passed as argv. Runtime paths use /input, /app/work and /app/output.
Missing optional third-party tools degrade gracefully and are reported.
"""
import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict

UTF8 = "utf-8"
PUA_RANGES = ((0xE000, 0xF8FF), (0xF0000, 0xFFFFD), (0x100000, 0x10FFFD))
MATH_CHARS = set(
    "∫∑∏√∂∆∇∞≤≥≠≈±×÷∈∉⊂⊆→⇒⇔∧∨¬∀∃=+\u2212*/^()<>|"
    "αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩ"
)
PROTECTED_FOOTNOTE_RE = re.compile(r"^[\*\u2020\u2021\u00a7\u00b6]")
PROTECTED_NOTE_RE = re.compile(r"\b(Note|Notes)\s*[:：]|\b注\s*[:：]", re.IGNORECASE)
PROTECTED_CAPTION_RE = re.compile(
    r"^(Fig(?:ure)?\.?\s*\d|Table\s*\d|图\s*\d|表\s*\d|Scheme\s*\d)", re.IGNORECASE
)
PROTECTED_EQ_NUM_RE = re.compile(r"[\(\[]\s*\d+(?:\.\d+)?\s*[\)\]]\s*$")
CONTINUATION_RE = re.compile(r"^[a-z\u00c0-\u00ff\u4e00-\u9fff]")
SECTION_RE = re.compile(r"^(\d+(?:\.\d+)*\.?\s+[A-Z\u4e00-\u9fff]|"
                        r"(?:Abstract|Introduction|Methods?|Results?|Discussion|"
                        r"Conclusion|References|Acknowledg(?:e)?ments?|摘要|引言|方法|结果|讨论|结论|参考文献)\b)",
                        re.IGNORECASE)
CAPTION_RE = re.compile(r"^(Fig(?:ure)?\.?\s*\d|Table\s*\d|图\s*\d|表\s*\d)", re.IGNORECASE)
EQ_NUM_SUFFIX_RE = re.compile(r"[\(\[]\s*(\d+(?:\.\d+)?)\s*[\)\]]\s*$")
NUMBERED_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(\S.*)$")
NAMED_HEADING_RE = re.compile(
    r"^(Abstract|Introduction|Methods?|Results?|Discussion|Conclusions?|References|"
    r"Acknowledg(?:e)?ments?|摘要|引言|方法|结果|讨论|结论|参考文献)\s*[:：]?\s*$",
    re.IGNORECASE,
)
REFERENCE_START_RE = re.compile(r"^\s*(?:\[(\d+)\]|(\d+)[\.)])\s+(\S.*)$")
TERMINAL_RE = re.compile(r"[.!?。！？:：;；]\s*$")


# --------------------------------------------------------------------------- #
# generic helpers
# --------------------------------------------------------------------------- #
def jdump(obj, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def jprint(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def read_json(path):
    with open(path, "r", encoding=UTF8) as fh:
        return json.load(fh)


def norm(text):
    return re.sub(r"\s+", "", str(text or "")).lower()


def import_fitz():
    for name in ("pymupdf", "fitz"):
        try:
            return __import__(name)
        except Exception:
            continue
    return None


def detect_tools():
    tools = {
        "pymupdf": import_fitz() is not None,
        "pdfplumber": False,
        "pypdf": False,
        "pdftotext": shutil.which("pdftotext") is not None,
        "pdftoppm": shutil.which("pdftoppm") is not None,
        "tesseract": shutil.which("tesseract") is not None,
    }
    try:
        import pdfplumber  # noqa: F401
        tools["pdfplumber"] = True
    except Exception:
        pass
    try:
        import pypdf  # noqa: F401
        tools["pypdf"] = True
    except Exception:
        try:
            import PyPDF2  # noqa: F401
            tools["pypdf"] = True
        except Exception:
            pass
    return tools


def classify_char(ch):
    o = ord(ch)
    if o == 0xFFFD:
        return "replacement"
    for lo, hi in PUA_RANGES:
        if lo <= o <= hi:
            return "pua"
    return "normal"


def pua_cid_stats(text):
    total = pua = repl = 0
    for ch in text:
        if ch.isspace():
            continue
        total += 1
        kind = classify_char(ch)
        if kind == "pua":
            pua += 1
        elif kind == "replacement":
            repl += 1
    cid = len(re.findall(r"\(cid:\s*\d+\)", text, re.IGNORECASE))
    bad = pua + repl
    return {
        "total_non_ws": total,
        "pua_chars": pua,
        "replacement_chars": repl,
        "cid_tokens": cid,
        "pua_cid_ratio": round(bad / max(total, 1), 4),
    }


def find_pdfs(root):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            if fn.lower().endswith(".pdf"):
                out.append(os.path.join(dirpath, fn))
    return out


# --------------------------------------------------------------------------- #
# line model helpers (bbox may be None for degraded backends)
# --------------------------------------------------------------------------- #
def lx0(line):
    return line["bbox"][0] if line["bbox"] else None


def ly0(line):
    return line["bbox"][1] if line["bbox"] else None


def lx1(line):
    return line["bbox"][2] if line["bbox"] else None


def ly1(line):
    return line["bbox"][3] if line["bbox"] else None


def lcenter(line):
    b = line["bbox"]
    return (b[0] + b[2]) / 2.0 if b else None


def lwidth(line):
    b = line["bbox"]
    return (b[2] - b[0]) if b else None


def lheight(line):
    b = line["bbox"]
    return (b[3] - b[1]) if b else None


def bbox_iou(a, b):
    if not a or not b:
        return 0.0
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max((a[2] - a[0]) * (a[3] - a[1]), 1e-6)
    area_b = max((b[2] - b[0]) * (b[3] - b[1]), 1e-6)
    return inter / min(area_a, area_b)


def bbox_union(boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return [
        min(b[0] for b in boxes), min(b[1] for b in boxes),
        max(b[2] for b in boxes), max(b[3] for b in boxes),
    ]


def raw_line_view(line):
    """Evidence view: text is copied verbatim; no dehyphenation or normalization."""
    return {
        "line_id": line["id"], "page": line["page"], "bbox": line.get("bbox"),
        "text": line.get("text", ""), "source": line.get("source", "unknown"),
    }


def join_raw_lines(lines):
    return "\n".join(l.get("text", "") for l in lines)


# --------------------------------------------------------------------------- #
# backends: page + line extraction
# --------------------------------------------------------------------------- #
def _lines_fitz(path):
    fitz = import_fitz()
    if fitz is None:
        raise RuntimeError("pymupdf not available")
    doc = fitz.open(path)
    pages = []
    try:
        for pno in range(doc.page_count):
            page = doc[pno]
            w, h = float(page.rect.width), float(page.rect.height)
            raw_text = page.get_text() or ""
            lines = []
            d = page.get_text("dict")
            for bi, block in enumerate(d.get("blocks", [])):
                if block.get("type") != 0:
                    continue
                for li, pline in enumerate(block.get("lines", [])):
                    spans = pline.get("spans", [])
                    if not spans:
                        continue
                    text = "".join(sp.get("text", "") for sp in spans).strip()
                    if not text:
                        continue
                    bbox = [float(v) for v in pline.get("bbox", [0, 0, 0, 0])]
                    sizes = sorted({round(float(sp.get("size", 0)), 1)
                                    for sp in spans if sp.get("size")})
                    fonts = sorted({str(sp.get("font", "")) for sp in spans if sp.get("font")})
                    flags = [sp.get("flags", 0) for sp in spans]
                    lines.append({
                        "id": f"p{pno + 1}-l{bi}_{li}",
                        "page": pno + 1,
                        "bbox": bbox,
                        "text": text,
                        "font_sizes": sizes,
                        "fonts": fonts,
                        "max_flag": max(flags) if flags else 0,
                        "source": "native",
                        "column": None,
                        "full_width": False,
                        "chrome": None,
                        "protected": False,
                        "in_table": False,
                        "kind": "text",
                        "encoding_flag": None,
                        "conf": None,
                    })
            pages.append({
                "page": pno + 1, "width": w, "height": h,
                "raw_text": raw_text, "lines": lines,
            })
    finally:
        doc.close()
    return pages


def _lines_pdfplumber(path):
    import pdfplumber
    pages = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            w, h = float(page.width), float(page.height)
            raw_text = page.extract_text() or ""
            lines = []
            try:
                extracted = page.extract_text_lines() or []
            except Exception:
                extracted = []
            if not extracted:
                words = page.extract_words(
                    use_text_flow=False, keep_blank_chars=False,
                    extra_attrs=["size", "fontname"],
                ) or []
                groups = defaultdict(list)
                for wd in words:
                    groups[round(float(wd["top"]), 1)].append(wd)
                for top in sorted(groups):
                    ws = sorted(groups[top], key=lambda w: float(w["x0"]))
                    text = " ".join(w["text"] for w in ws).strip()
                    if not text:
                        continue
                    x0 = min(float(w["x0"]) for w in ws)
                    x1 = max(float(w["x1"]) for w in ws)
                    y0 = min(float(w["top"]) for w in ws)
                    y1 = max(float(w["bottom"]) for w in ws)
                    lines.append({
                        "id": f"p{pno}-l{len(lines)}", "page": pno,
                        "bbox": [x0, y0, x1, y1], "text": text,
                        "font_sizes": [], "fonts": [], "max_flag": 0,
                        "source": "native", "column": None, "full_width": False,
                        "chrome": None, "protected": False, "in_table": False,
                        "kind": "text", "encoding_flag": None, "conf": None,
                    })
            else:
                for li, tl in enumerate(extracted):
                    text = (tl.get("text") or "").strip()
                    if not text:
                        continue
                    lines.append({
                        "id": f"p{pno}-l{li}", "page": pno,
                        "bbox": [float(tl["x0"]), float(tl["top"]),
                                 float(tl["x1"]), float(tl["bottom"])],
                        "text": text,
                        "font_sizes": [], "fonts": [], "max_flag": 0,
                        "source": "native", "column": None, "full_width": False,
                        "chrome": None, "protected": False, "in_table": False,
                        "kind": "text", "encoding_flag": None, "conf": None,
                    })
            pages.append({
                "page": pno, "width": w, "height": h,
                "raw_text": raw_text, "lines": lines,
            })
    return pages


def _lines_pypdf(path):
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
    pages = []
    for pno, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        lines = []
        for li, ln in enumerate(raw_lines):
            lines.append({
                "id": f"p{pno}-l{li}", "page": pno, "bbox": None, "text": ln,
                "font_sizes": [], "fonts": [], "max_flag": 0, "source": "native",
                "column": None, "full_width": False, "chrome": None,
                "protected": False, "in_table": False, "kind": "text",
                "encoding_flag": None, "conf": None,
            })
        pages.append({
            "page": pno, "width": None, "height": None,
            "raw_text": text, "lines": lines,
        })
    return pages


def _lines_pdftotext(path):
    if shutil.which("pdftotext") is None:
        raise RuntimeError("pdftotext not available")
    proc = subprocess.run(
        ["pdftotext", "-layout", path, "-"],
        capture_output=True, text=True, timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or "").strip() or "pdftotext failed")
    text = proc.stdout
    chunks = re.split(r"\f", text)
    while chunks and not chunks[-1].strip():
        chunks.pop()
    pages = []
    for pno, chunk in enumerate(chunks, start=1):
        raw_lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
        lines = []
        for li, ln in enumerate(raw_lines):
            lines.append({
                "id": f"p{pno}-l{li}", "page": pno, "bbox": None, "text": ln,
                "font_sizes": [], "fonts": [], "max_flag": 0, "source": "native",
                "column": None, "full_width": False, "chrome": None,
                "protected": False, "in_table": False, "kind": "text",
                "encoding_flag": None, "conf": None,
            })
        pages.append({
            "page": pno, "width": None, "height": None,
            "raw_text": chunk, "lines": lines,
        })
    return pages


def extract_pages(path):
    """Return (pages, backend, errors). First backend that works wins."""
    errors = []
    for name, fn in (
        ("pymupdf", _lines_fitz),
        ("pdfplumber", _lines_pdfplumber),
        ("pypdf", _lines_pypdf),
        ("pdftotext-cli", _lines_pdftotext),
    ):
        try:
            return fn(path), name, errors
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    raise RuntimeError("; ".join(errors))


# --------------------------------------------------------------------------- #
# sparse two-column guard XY-Cut
# --------------------------------------------------------------------------- #
def _left_right_gaps(col_lines):
    """Candidate gutters = empty x-intervals between two vertically overlapping
    lines (a left of b). Page margins are excluded because they are not bounded by
    text on both sides."""
    gaps = []
    for i in range(len(col_lines)):
        for j in range(len(col_lines)):
            if i == j:
                continue
            a, b = col_lines[i], col_lines[j]
            if a["bbox"][2] >= b["bbox"][0]:
                continue
            y0 = max(ly0(a), ly0(b))
            y1 = min(ly1(a), ly1(b))
            if y1 - y0 > 0.3 * min(lheight(a), lheight(b)):
                gaps.append((a["bbox"][2], b["bbox"][0]))
    return gaps


def _best_gutter(gaps, page_w):
    """Pick the central x position covered by the most line-to-line gaps.
    Candidates are gap midpoints so an exactly (a, b) gap still counts."""
    if not gaps:
        return None, 0
    pts = sorted({(a + b) / 2.0 for a, b in gaps})
    best, best_score = None, 0
    for s in pts:
        if not (0.25 * page_w <= s <= 0.75 * page_w):
            continue
        score = sum(1 for a, b in gaps if a < s < b)
        if score > best_score:
            best_score, best = score, s
    return best, best_score


def detect_columns(lines, page_w, page_h):
    """Return dict(two_column, split_x, note). Sparse two-column guard:
    the split is the x position covered by the most empty line-to-line gutters;
    both columns must have enough lines and vertical span, and the gutter must be
    clear (few column-width lines straddling it, so centred titles are not miscut)."""
    geo = [l for l in lines if l["bbox"]]
    if not geo or not page_w or not page_h:
        return {"two_column": False, "split_x": None, "note": "no-geometry"}
    full = [l for l in geo if lwidth(l) > 0.70 * page_w]
    col_lines = [l for l in geo if lwidth(l) <= 0.70 * page_w]
    if len(col_lines) < 6:
        return {"two_column": False, "split_x": None, "note": "too-few-column-lines"}
    gaps = _left_right_gaps(col_lines)
    split, score = _best_gutter(gaps, page_w)
    if split is None:
        return {"two_column": False, "split_x": None, "note": "no-central-gutter"}
    # score = number of vertically overlapping left-right line pairs (roughly the
    # number of aligned rows); require a consistent gutter across >= 3 rows.
    if score < 3:
        return {"two_column": False, "split_x": None, "note": "gutter-inconsistent"}
    left = [l for l in col_lines if lcenter(l) < split]
    right = [l for l in col_lines if lcenter(l) >= split]
    if len(left) < 3 or len(right) < 3:
        return {"two_column": False, "split_x": None, "note": "one-column-too-sparse"}
    span_l = max(ly1(l) for l in left) - min(ly0(l) for l in left)
    span_r = max(ly1(l) for l in right) - min(ly0(l) for l in right)
    min_span = max(80.0, 0.30 * page_h)
    if span_l < min_span or span_r < min_span:
        return {"two_column": False, "split_x": None, "note": "column-span-too-short"}
    margin = max(4.0, 0.012 * page_w)
    straddlers = [l for l in col_lines
                  if lx0(l) < split - margin and lx1(l) > split + margin]
    if len(straddlers) > max(1, int(0.15 * len(col_lines))):
        return {"two_column": False, "split_x": None, "note": "gutter-not-clear"}
    return {"two_column": True, "split_x": round(split, 1),
            "note": f"guarded-split full_width={len(full)} straddlers={len(straddlers)}"}


def assign_columns(lines, page_w, page_h):
    content = [l for l in lines if not l.get("chrome")]
    col = detect_columns(content, page_w, page_h)
    for line in lines:
        line["column"] = None
        line["full_width"] = False
        if line.get("chrome"):
            line["column"] = "chrome"
            continue
        b = line["bbox"]
        if not b:
            continue
        if lwidth(line) > 0.70 * page_w:
            line["full_width"] = True
            line["column"] = "full"
            continue
        if col["two_column"]:
            margin = max(4.0, 0.012 * page_w)
            if b[0] < col["split_x"] - margin and b[2] > col["split_x"] + margin:
                line["full_width"] = True
                line["column"] = "full"  # centered heading — do not cut
            elif lcenter(line) < col["split_x"]:
                line["column"] = "left"
            else:
                line["column"] = "right"
        else:
            line["column"] = "full" if line["full_width"] else None
    return col


def order_page(lines, col):
    """Guarded two-column order with an explicit pre-column front-matter band.

    Chrome remains in reading_order for complete traceability but does not influence
    column geometry. Geometry-free recovered lines are retained, never omitted.
    """
    indexed = {l["id"]: i for i, l in enumerate(lines)}
    no_geo = [l for l in lines if not l.get("bbox")]
    if not col["two_column"]:
        ordered = sorted(lines, key=lambda l: (
            ly0(l) if l.get("bbox") else float("inf"), indexed[l["id"]]))
        note = "geometry_free_lines_appended" if no_geo else None
        return [l["id"] for l in ordered], note
    chrome = [l for l in lines if l.get("chrome") and l.get("bbox")]
    full = [l for l in lines if l["column"] == "full" and l.get("bbox")]
    left = [l for l in lines if l["column"] == "left" and l.get("bbox")]
    right = [l for l in lines if l["column"] == "right" and l.get("bbox")]
    full.sort(key=lambda l: (ly0(l), lx0(l)))
    left.sort(key=lambda l: (ly0(l), lx0(l)))
    right.sort(key=lambda l: (ly0(l), lx0(l)))
    left_top = min(ly0(l) for l in left) if left else None
    right_top = min(ly0(l) for l in right) if right else None
    # A narrow Abstract/heading above both real columns belongs to the same top band
    # as the wide title/abstract, not to the left body column.
    shared_top = max(v for v in (left_top, right_top) if v is not None) \
        if left_top is not None and right_top is not None else None
    pre_band = []
    if shared_top is not None:
        pre_band = [l for l in left + right if ly1(l) <= shared_top]
        pre_ids = {l["id"] for l in pre_band}
        left = [l for l in left if l["id"] not in pre_ids]
        right = [l for l in right if l["id"] not in pre_ids]
    bots = [max(ly1(l) for l in c) for c in (left, right) if c]
    cols_bot = max(bots) if bots else None
    top, mid, bottom = [], [], []
    for l in full:
        if shared_top is not None and ly0(l) <= shared_top:
            top.append(l)
        elif cols_bot is not None and ly0(l) >= cols_bot:
            bottom.append(l)
        else:
            mid.append(l)
    top = sorted(top + pre_band, key=lambda l: (ly0(l), lx0(l)))
    chrome_top = sorted([l for l in chrome if l.get("chrome") == "header"],
                        key=lambda l: (ly0(l), lx0(l)))
    chrome_bottom = sorted([l for l in chrome if l.get("chrome") != "header"],
                           key=lambda l: (ly0(l), lx0(l)))
    ordered = chrome_top + top + left + mid + right + bottom + no_geo + chrome_bottom
    notes = []
    if pre_band:
        notes.append(f"pre_column_band={len(pre_band)}")
    if mid:
        notes.append("wide_mid_elements_between_columns: visual review recommended "
                     f"({len(mid)} lines)")
    if no_geo:
        notes.append(f"geometry_free_lines_appended={len(no_geo)}")
    return [l["id"] for l in ordered], "; ".join(notes) if notes else None


# --------------------------------------------------------------------------- #
# protected header/footer filtering
# --------------------------------------------------------------------------- #
def is_protected(line):
    text = (line.get("text") or "").strip()
    if not text:
        return False
    if text.startswith("\ufffd"):
        # Encoding artifact — never silently drop; keep as evidence.
        return True
    if PROTECTED_FOOTNOTE_RE.match(text):
        return True
    if PROTECTED_NOTE_RE.search(text):
        return True
    if PROTECTED_CAPTION_RE.match(text):
        return True
    if PROTECTED_EQ_NUM_RE.search(text):
        return True
    if CONTINUATION_RE.match(text):
        return True
    return False


def chrome_key(text):
    t = str(text or "").strip()
    if re.fullmatch(r"\d+", t):
        return "__pagenum__"
    t = re.sub(r"^\d+\s*", "", t)
    t = re.sub(r"\s*\d+$", "", t)
    return norm(t)


def mark_chrome(pages, line_map):
    n = len(pages) or 1
    threshold = max(2, int(0.5 * n + 0.999))
    top_cands = defaultdict(list)
    bot_cands = defaultdict(list)
    for pg in pages:
        h = pg.get("height")
        if not h:
            continue
        for line in pg["lines"]:
            if not line["bbox"]:
                continue
            if ly0(line) < 0.12 * h:
                top_cands[pg["page"]].append(line)
            if ly1(line) > 0.88 * h:
                bot_cands[pg["page"]].append(line)
    for cands in (top_cands, bot_cands):
        counter = Counter()
        for pg_no, lines in cands.items():
            for line in lines:
                counter[chrome_key(line["text"])] += 1
        for pg_no, lines in cands.items():
            for line in lines:
                key = chrome_key(line["text"])
                if key and counter[key] >= threshold and not is_protected(line):
                    line["chrome"] = "header" if cands is top_cands else "footer"
    return pages


# --------------------------------------------------------------------------- #
# coverage reconciliation guard
# --------------------------------------------------------------------------- #
def normalize_keep(line):
    return norm(line)


def coverage_for_page(pg, line_map):
    """Reconcile native and OCR evidence without pretending OCR was in raw_text.

    coverage_ratio uses the larger of native raw characters and accounted extracted
    characters as denominator. native_coverage_ratio remains available so an OCR-only
    page cannot be mistaken for a healthy native text layer.
    """
    raw = pg.get("raw_text") or ""
    raw_chars = len(re.sub(r"\s", "", raw))
    body_lines = [l for l in pg["lines"] if not l.get("chrome")]
    native_body = sum(len(re.sub(r"\s", "", l["text"])) for l in body_lines
                      if l.get("source") != "ocr")
    ocr_chars = sum(len(re.sub(r"\s", "", l["text"])) for l in body_lines
                    if l.get("source") == "ocr")
    body_chars = native_body + ocr_chars
    chrome_chars = sum(len(re.sub(r"\s", "", l["text"]))
                       for l in pg["lines"] if l.get("chrome"))
    comparison = max(raw_chars, body_chars + chrome_chars, 1)
    return {
        "page": pg["page"], "raw_chars": raw_chars, "body_chars": body_chars,
        "native_body_chars": native_body, "ocr_chars": ocr_chars,
        "chrome_chars": chrome_chars, "comparison_chars": comparison,
        "coverage_ratio": round(body_chars / comparison, 4),
        "native_coverage_ratio": round(native_body / max(raw_chars, 1), 4),
        "accounted_ratio": round((body_chars + chrome_chars) / comparison, 4),
        "coverage_basis": "native_raw_or_extracted_max",
        "recovered_fallback": [],
    }


def build_fallback_lines(pg, page_obj):
    """Losslessly add back raw lines the structured walker missed. bbox is located
    via search_for when a page object is available, otherwise None."""
    extracted = {normalize_keep(l["text"]) for l in pg["lines"]}
    raw_lines = [ln.strip() for ln in (pg.get("raw_text") or "").splitlines()]
    fallback = []
    for ln in raw_lines:
        if not ln:
            continue
        if normalize_keep(ln) in extracted:
            continue
        bbox = None
        if page_obj is not None:
            try:
                rects = page_obj.search_for(ln[:60])
                if rects:
                    r = rects[0]
                    bbox = [round(float(r.x0), 1), round(float(r.y0), 1),
                            round(float(r.x1), 1), round(float(r.y1), 1)]
            except Exception:
                bbox = None
        fallback.append({
            "page": pg["page"], "bbox": bbox, "text": ln,
            "source": "recovered_fallback", "kind": "text",
        })
    return fallback


# --------------------------------------------------------------------------- #
# table recovery (three layers) + intra-table dedup
# --------------------------------------------------------------------------- #
def _tables_fitz(page):
    try:
        finder = page.find_tables()
    except Exception:
        return []
    out = []
    for ti, t in enumerate(getattr(finder, "tables", []) or []):
        try:
            bbox = [round(float(v), 1) for v in t.bbox]
            ext = t.extract() or []
            rows = [[("" if c is None else str(c)).strip() for c in row] for row in ext]
            out.append({"bbox": bbox, "rows": rows, "method": "pymupdf-find_tables"})
        except Exception:
            continue
    return out


def _segments_from_drawings(page):
    hsegs, vsegs = [], []
    try:
        drawings = page.get_drawings()
    except Exception:
        return hsegs, vsegs
    for d in drawings:
        for item in d.get("items", []):
            try:
                kind = item[0]
                if kind == "l":
                    p1, p2 = item[1], item[2]
                    x1, y1, x2, y2 = float(p1.x), float(p1.y), float(p2.x), float(p2.y)
                    if abs(y1 - y2) < 0.8 and abs(x1 - x2) > 20:
                        hsegs.append((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)))
                    if abs(x1 - x2) < 0.8 and abs(y1 - y2) > 20:
                        vsegs.append((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)))
                elif kind == "re":
                    r = item[1]
                    x0, y0, x1, y1 = float(r.x0), float(r.y0), float(r.x1), float(r.y1)
                    hsegs.append((x0, y0, x1, y0))
                    hsegs.append((x0, y1, x1, y1))
                    vsegs.append((x0, y0, x0, y1))
                    vsegs.append((x1, y0, x1, y1))
            except Exception:
                continue
    return hsegs, vsegs


def _tables_geometry(page, page_w, page_h):
    hsegs, vsegs = _segments_from_drawings(page)
    if not hsegs:
        return []
    min_len = max(40.0, 0.25 * (page_w or 400))
    long_h = [s for s in hsegs if (s[2] - s[0]) >= min_len]
    if not long_h:
        return []
    ys = sorted({round((s[1] + s[3]) / 2, 1) for s in long_h})
    groups = []
    cur = [ys[0]]
    for y in ys[1:]:
        if y - cur[-1] <= 4.0:
            cur.append(y)
        else:
            groups.append(sum(cur) / len(cur))
            cur = [y]
    groups.append(sum(cur) / len(cur))
    if len(groups) < 2:
        return []
    for i in range(len(groups) - 1):
        y0, y1 = groups[i], groups[i + 1]
        if y1 - y0 < 8:
            continue
        band_h = [s for s in long_h if y0 - 2 <= (s[1] + s[3]) / 2 <= y1 + 2]
        if not band_h:
            continue
        x0 = min(s[0] for s in band_h)
        x1 = max(s[2] for s in band_h)
        band_v = [s for s in vsegs if s[0] >= x0 - 2 and s[0] <= x1 + 2
                  and s[1] <= y1 and s[3] >= y0]
        vx = sorted({round(s[0], 1) for s in band_v})
        rows = []
        # split into horizontal strips by the inner rules found between y0 and y1
        inner = sorted({round((s[1] + s[3]) / 2, 1) for s in long_h
                        if y0 + 1 < (s[1] + s[3]) / 2 < y1 - 1})
        boundaries = [y0] + inner + [y1]
        for r in range(len(boundaries) - 1):
            a, b = boundaries[r], boundaries[r + 1]
            cell_lines = [l for l in page_lines_in(page) if l["bbox"]
                          and l["bbox"][1] >= a - 1 and l["bbox"][3] <= b + 1
                          and l["bbox"][0] >= x0 - 2 and l["bbox"][2] <= x1 + 2]
            if vx:
                cols = [c for c in cell_lines if lx0(c) < vx[0]] if vx else []
            # blank-column alignment for columns
            if not vx:
                xs = sorted(lx0(l) for l in cell_lines)
                cols = []
                if xs:
                    prev = xs[0]
                    start = xs[0]
                    for x in xs[1:]:
                        if x - prev > max(6.0, 0.02 * (x1 - x0)):
                            cols.append(sorted([l for l in cell_lines
                                                if start <= lx0(l) < prev + 1],
                                               key=lambda l: lx0(l)))
                            start = x
                        prev = x
                    cols.append(sorted([l for l in cell_lines if lx0(l) >= start],
                                       key=lambda l: lx0(l)))
                rows.append([(" ".join(l["text"] for l in col)).strip() for col in cols])
            else:
                bounds = [x0] + vx + [x1]
                row_cells = []
                for c in range(len(bounds) - 1):
                    c0, c1 = bounds[c], bounds[c + 1]
                    cells = sorted([l for l in cell_lines
                                    if lx0(l) >= c0 - 1 and lx1(l) <= c1 + 1],
                                   key=lambda l: ly0(l))
                    row_cells.append((" ".join(l["text"] for l in cells)).strip())
                rows.append(row_cells)
        if rows:
            return [{"bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                     "rows": rows, "method": "vector-hlines-geometry"}]
    return []


def page_lines_in(page):
    return page.get("lines", [])


def _tables_pdfplumber(path, pno):
    import pdfplumber
    out = []
    with pdfplumber.open(path) as pdf:
        if pno - 1 >= len(pdf.pages):
            return out
        page = pdf.pages[pno - 1]
        try:
            found = page.find_tables() or []
        except Exception:
            found = []
        for t in found:
            try:
                bbox = [float(v) for v in t.bbox]
                rows = [[("" if c is None else str(c)).strip() for c in row]
                        for row in (t.extract() or [])]
                out.append({"bbox": bbox, "rows": rows, "method": "pdfplumber-find_tables"})
            except Exception:
                continue
    return out


def dedup_tables(tables):
    kept = []
    for t in tables:
        if any(bbox_iou(t["bbox"], k["bbox"]) > 0.5 for k in kept):
            continue
        kept.append(t)
    return kept


def recover_tables(path, pages, backend):
    for pg in pages:
        tables = []
        if backend == "pymupdf":
            fitz = import_fitz()
            doc = fitz.open(path)
            try:
                page_obj = doc[pg["page"] - 1]
                tables = _tables_fitz(page_obj)
                if not tables:
                    tables = _tables_geometry(page_obj, pg.get("width"), pg.get("height"))
            finally:
                doc.close()
        elif backend == "pdfplumber":
            tables = _tables_pdfplumber(path, pg["page"])
        # fallback: blank-column alignment is implemented inside geometry layer;
        # for degraded backends we cannot recover geometry, so we stay honest.
        tables = dedup_tables(tables)
        for ti, t in enumerate(tables):
            t["id"] = f"t{pg['page']}_{ti + 1}"
            t["page"] = pg["page"]
            t["continues_prev"] = False
            t["paired_with"] = None
        pg["tables"] = tables
        # intra-table dedup: consume lines inside any table bbox
        for line in pg["lines"]:
            if not line["bbox"]:
                continue
            for t in tables:
                if bbox_iou(line["bbox"], t["bbox"]) > 0.35:
                    line["in_table"] = True
                    line["kind"] = "table_cell"
                    break
    return pages


def link_continued_tables(pages):
    pairs = []
    prev_last = None
    for pg in pages:
        tables = pg.get("tables", [])
        if tables:
            first = tables[0]
            if prev_last is not None and _same_table_header(prev_last, first):
                first["continues_prev"] = True
                first["paired_with"] = prev_last["id"]
                pairs.append([prev_last["id"], first["id"]])
        prev_last = tables[-1] if tables else None
    return pairs


def _same_table_header(t1, t2):
    r1 = t1.get("rows") or []
    r2 = t2.get("rows") or []
    if not r1 or not r2:
        return False
    for idx in (0, 1):
        if idx < len(r1) and idx < len(r2):
            a = norm(" ".join(r1[idx]))
            b = norm(" ".join(r2[idx]))
            if a and a == b:
                return True
    return False


# --------------------------------------------------------------------------- #
# formula candidates + page index
# --------------------------------------------------------------------------- #
def detect_formulas(pg):
    out = []
    body = [l for l in pg["lines"] if l["bbox"] and not l["chrome"] and not l["in_table"]]
    if not body:
        return out
    body = sorted(body, key=lambda l: (ly0(l), lx0(l)))
    heights = [lheight(l) for l in body if lheight(l)]
    line_h = sorted(heights)[len(heights) // 2] if heights else 10.0
    for li, line in enumerate(body):
        text = line["text"]
        if not text:
            continue
        has_math = any(ch in MATH_CHARS for ch in text)
        m = EQ_NUM_SUFFIX_RE.search(text)
        isolated = True
        if li > 0:
            isolated &= (ly0(line) - ly1(body[li - 1]) >= 0.8 * line_h)
        if li < len(body) - 1:
            isolated &= (ly0(body[li + 1]) - ly1(line) >= 0.8 * line_h)
        centered = False
        if pg.get("width"):
            cx = lcenter(line)
            centered = 0.3 * pg["width"] <= cx <= 0.7 * pg["width"]
        score = int(has_math) + int(bool(m)) + int(isolated) + int(centered)
        if score >= 3 or (has_math and m):
            out.append({
                "id": f"f{pg['page']}_{len(out) + 1}", "page": pg["page"],
                "bbox": line["bbox"], "text": text,
                "eq_number": m.group(1) if m else None,
                "confidence": "high" if score >= 4 else "medium",
                "line_id": line["id"],
            })
    return out


# --------------------------------------------------------------------------- #
# targeted non-overlapping OCR overlay
# --------------------------------------------------------------------------- #
def aggregate_tesseract_tsv(tsv, pno, native_lines=None, dpi=300, lang="eng"):
    """Aggregate TSV words into real page/block/paragraph/line OCR lines.

    Overlapping words are omitted conservatively, while non-overlapping words from
    the same visual line survive. Word provenance and omitted IDs remain explicit.
    """
    native_lines = native_lines or []
    groups = defaultdict(list)
    for row_index, row in enumerate(tsv.splitlines()[1:]):
        parts = row.split("\t")
        if len(parts) < 12:
            continue
        try:
            text = parts[11]
            if not text.strip():
                continue
            left, top, w, h = (float(parts[6]), float(parts[7]),
                               float(parts[8]), float(parts[9]))
            conf = float(parts[10]) if parts[10] not in ("-1", "") else None
            key = tuple(int(parts[i]) for i in (1, 2, 3, 4))
            word_num = int(parts[5])
        except (ValueError, IndexError):
            continue
        scale = 72.0 / dpi
        bbox = [left * scale, top * scale, (left + w) * scale, (top + h) * scale]
        wid = "p{}-ocrw{}_{}_{}_{}_{}".format(pno, *key, word_num)
        groups[key].append({
            "id": wid, "text": text, "bbox": bbox, "conf": conf,
            "word_num": word_num, "left": left, "source": "tesseract_tsv",
            "row_index": row_index,
        })
    out = []
    for key in sorted(groups):
        words = sorted(groups[key], key=lambda w: (w["word_num"], w["left"], w["row_index"]))
        kept = [w for w in words
                if not any(bbox_iou(w["bbox"], n.get("bbox")) > 0.15
                           for n in native_lines if n.get("bbox"))]
        if not kept:
            continue
        omitted = [w["id"] for w in words if w not in kept]
        confs = [w["conf"] for w in kept if w["conf"] is not None and w["conf"] >= 0]
        lid = "p{}-ocr{}_{}_{}_{}".format(pno, *key)
        for w in kept:
            w.pop("word_num", None)
            w.pop("left", None)
            w.pop("row_index", None)
        out.append({
            "id": lid, "page": pno, "bbox": bbox_union([w["bbox"] for w in kept]),
            "text": " ".join(w["text"] for w in kept).strip(),
            "font_sizes": [], "fonts": [], "max_flag": 0,
            "source": "ocr", "column": None, "full_width": False,
            "chrome": None, "protected": False, "in_table": False,
            "kind": "text", "encoding_flag": None,
            "conf": round(sum(confs) / len(confs), 2) if confs else None,
            "conf_min": min(confs) if confs else None,
            "conf_max": max(confs) if confs else None,
            "word_ids": [w["id"] for w in kept], "words": kept,
            "omitted_overlapping_word_ids": omitted,
            "ocr": {"engine": "tesseract", "lang": lang, "dpi": dpi,
                    "tsv_line_key": {"page": key[0], "block": key[1],
                                     "paragraph": key[2], "line": key[3]}},
        })
    return out


def run_ocr(pdf_path, pages, ocr_pages, ocr_dir, tools, ocr_lang="eng"):
    summary = {"status": "ok", "pages_done": [], "lines_added": 0, "error": None,
               "lang": ocr_lang, "page_results": [], "page_uncertainties": []}
    if not ocr_pages:
        return summary
    if not (tools.get("pdftoppm") and tools.get("tesseract")):
        summary["status"] = "unavailable"
        summary["error"] = "pdftoppm+tesseract required for --ocr-pages"
        for pno in ocr_pages:
            summary["page_uncertainties"].append({
                "page": pno, "type": "ocr_unavailable", "uncertain": True,
                "reason": summary["error"], "handling": "native lines retained; no OCR text invented",
            })
        return summary
    os.makedirs(ocr_dir, exist_ok=True)
    for pno in ocr_pages:
        try:
            png = os.path.join(ocr_dir, f"page-{pno:04d}.png")
            subprocess.run(
                ["pdftoppm", "-f", str(pno), "-l", str(pno), "-r", "300",
                 "-png", "-singlefile", pdf_path, os.path.join(ocr_dir, f"page-{pno:04d}")],
                check=True, capture_output=True, timeout=600,
            )
            proc = subprocess.run(
                ["tesseract", png, "stdout", "-l", ocr_lang, "--psm", "6", "tsv"],
                capture_output=True, text=True, timeout=600,
            )
            if proc.returncode != 0:
                reason = (proc.stderr or "").strip() or "tesseract returned non-zero"
                raise RuntimeError(reason)
            native = list(pages[pno - 1]["lines"])
            added_lines = aggregate_tesseract_tsv(
                proc.stdout, pno, native_lines=native, dpi=300, lang=ocr_lang)
            pages[pno - 1]["lines"].extend(added_lines)
            summary["pages_done"].append(pno)
            summary["lines_added"] += len(added_lines)
            summary["page_results"].append({"page": pno, "status": "ok",
                                            "lines_added": len(added_lines)})
            if not added_lines:
                summary["page_uncertainties"].append({
                    "page": pno, "type": "ocr_no_new_lines", "uncertain": True,
                    "reason": "OCR succeeded but every word was empty or overlapped native evidence",
                    "handling": "native lines retained",
                })
        except Exception as exc:  # noqa: BLE001
            summary["status"] = "partial"
            reason = f"{type(exc).__name__}: {exc}"
            summary["error"] = f"page {pno}: {reason}"
            summary["page_results"].append({"page": pno, "status": "failed", "reason": reason})
            summary["page_uncertainties"].append({
                "page": pno, "type": "ocr_failed", "uncertain": True, "reason": reason,
                "handling": "native lines retained; manual visual review required",
            })
    return summary


# --------------------------------------------------------------------------- #
# document IR: final reading order -> sections / paragraphs / evidence objects
# --------------------------------------------------------------------------- #
def heading_candidate(line, body_font_size):
    text = (line.get("text") or "").strip()
    if not text or len(text) > 180 or CAPTION_RE.match(text) or REFERENCE_START_RE.match(text):
        return None
    sizes = line.get("font_sizes") or []
    max_size = max(sizes) if sizes else 0
    larger = bool(body_font_size and max_size >= body_font_size + 0.5)
    bold = any("bold" in f.lower() for f in line.get("fonts", []))
    numbered = NUMBERED_HEADING_RE.match(text)
    if numbered:
        number, title = numbered.group(1), numbered.group(2).strip()
        # Units and ordinary numbered sentences are not headings without a layout cue.
        if not (larger or bold) and (len(title) > 100 or title[:1].islower()):
            return None
        level = number.count(".") + 1
        confidence = "high" if (larger or bold) else "medium"
        return {"level": level, "number": number, "title": title,
                "confidence": confidence,
                "confidence_reason": f"numbered heading; larger={larger}; bold={bold}"}
    named = NAMED_HEADING_RE.match(text)
    if named:
        return {"level": 1, "number": None, "title": named.group(1),
                "confidence": "high" if (larger or bold) else "medium",
                "confidence_reason": f"exact named heading; larger={larger}; bold={bold}"}
    return None


def _finalize_paragraph(para):
    if not para:
        return None
    lines = para.pop("_lines")
    para["page_start"] = lines[0]["page"]
    para["page_end"] = lines[-1]["page"]
    para["bbox"] = bbox_union([l.get("bbox") for l in lines])
    para["line_ids"] = [l["id"] for l in lines]
    para["raw_lines"] = [raw_line_view(l) for l in lines]
    para["text"] = join_raw_lines(lines)
    para["text_join"] = "newline; raw line text unchanged"
    para.setdefault("continued_from", None)
    para.setdefault("continues_on", None)
    return para


def _build_references(document, reference_section_id):
    refs = []
    if not reference_section_id:
        return refs
    paras = [p for p in document["paragraphs"] if p["section_id"] == reference_section_id]
    for para in paras:
        by_id = {l["id"]: l for pg in document["_pages"] for l in pg["lines"]}
        chunks = []
        current = None
        saw_marker = False
        for lid in para["line_ids"]:
            line = by_id[lid]
            match = REFERENCE_START_RE.match(line.get("text") or "")
            if match:
                saw_marker = True
                if current:
                    chunks.append(current)
                current = {"label": match.group(1) or match.group(2), "lines": [line],
                           "certain": True}
            else:
                if current is None:
                    current = {"label": None, "lines": [], "certain": False}
                current["lines"].append(line)
        if current:
            chunks.append(current)
        for chunk in chunks:
            lines = chunk["lines"]
            if not lines:
                continue
            rid = f"r{len(refs) + 1}"
            refs.append({
                "reference_id": rid, "section_id": reference_section_id,
                "label": chunk["label"], "page_start": lines[0]["page"],
                "page_end": lines[-1]["page"], "bbox": bbox_union([l.get("bbox") for l in lines]),
                "line_ids": [l["id"] for l in lines], "paragraph_ids": [para["para_id"]],
                "text": join_raw_lines(lines), "raw_lines": [raw_line_view(l) for l in lines],
                "text_join": "newline; raw line text unchanged",
                "split_confidence": "high" if chunk["certain"] else "low",
                "uncertain": not chunk["certain"],
                "uncertainty_reason": None if chunk["certain"] else
                    "no [n]/numbered entry marker observed; paragraph retained without inferred split",
            })
            for line in lines:
                document["line_roles"][line["id"]] = {"type": "reference", "id": rid}
        if not saw_marker:
            document["uncertainties"].append({
                "type": "reference_split_uncertain", "paragraph_id": para["para_id"],
                "uncertain": True, "reason": "reference paragraph has no observed entry marker",
                "handling": "raw paragraph and reference candidate both retained",
            })
    return refs


def build_document_ir(pages):
    """Build conservative IR from final reading_order; never alter source line text."""
    doc = {
        "sections": [], "paragraphs": [], "captions": [], "footnotes": [],
        "references": [], "front_matter_candidates": [], "uncertainties": [],
        "line_roles": {}, "text_join_rule": "paragraph/reference text = raw line texts joined by LF only",
        "inference_notice": "heading levels and continuation links are heuristic candidates, not certain semantics",
        "_pages": pages,
    }
    all_body = [l for pg in pages for l in pg["lines"]
                if not l.get("chrome") and not l.get("in_table") and l.get("font_sizes")]
    sizes = sorted(max(l["font_sizes"]) for l in all_body if l.get("font_sizes"))
    body_font = sizes[len(sizes) // 2] if sizes else 0
    formula_lines = {f.get("line") for pg in pages for f in pg.get("formula_candidates", [])}
    section = None
    reference_section_id = None
    observed_reference_section_id = None
    para = None
    para_no = 0
    front_no = 0
    first_para = {}
    last_para = {}
    first_body_kind = {}
    paragraph_confidence = "medium"

    def flush():
        nonlocal para, para_no
        if para is None:
            return
        para_no += 1
        para["para_id"] = f"p{para_no:04d}"
        done = _finalize_paragraph(para)
        doc["paragraphs"].append(done)
        sec = next((s for s in doc["sections"] if s["section_id"] == done["section_id"]), None)
        if sec:
            sec["paragraph_ids"].append(done["para_id"])
        for lid in done["line_ids"]:
            doc["line_roles"][lid] = {"type": "paragraph", "id": done["para_id"]}
        first_para.setdefault(done["page_start"], done)
        last_para[done["page_end"]] = done
        para = None

    for pg in pages:
        flush()  # page boundary: link later, never silently concatenate
        by_id = {l["id"]: l for l in pg["lines"]}
        ordered_ids = list(pg.get("reading_order", []))
        ordered_ids += [l["id"] for l in pg["lines"] if l["id"] not in set(ordered_ids)]
        for lid in ordered_ids:
            line = by_id.get(lid)
            if not line or line.get("chrome"):
                continue
            if line.get("in_table") or lid in formula_lines:
                flush()
                first_body_kind.setdefault(pg["page"], "table_or_formula")
                continue
            text = (line.get("text") or "").strip()
            if not text:
                continue
            h = heading_candidate(line, body_font)
            if h:
                flush()
                sid = f"s{len(doc['sections']) + 1}"
                section = {"section_id": sid, "level": h["level"], "number": h["number"],
                           "title": h["title"], "page": line["page"], "bbox": line.get("bbox"),
                           "line_ids": [lid], "paragraph_ids": [],
                           "confidence": h["confidence"],
                           "confidence_reason": h["confidence_reason"]}
                doc["sections"].append(section)
                doc["line_roles"][lid] = {"type": "section", "id": sid}
                if re.fullmatch(r"References|参考文献", h["title"], re.IGNORECASE):
                    reference_section_id = sid
                    observed_reference_section_id = sid
                elif reference_section_id:
                    # Any later observed heading ends the reference-entry region.
                    reference_section_id = None
                first_body_kind.setdefault(pg["page"], "section")
                continue
            if section:
                section["line_ids"].append(lid)
            if CAPTION_RE.match(text):
                flush()
                cid = f"c{len(doc['captions']) + 1}"
                kind = "table" if re.match(r"Table\s*\d|表\s*\d", text, re.I) else "figure"
                cap = {"caption_id": cid, "section_id": section["section_id"] if section else None,
                       "kind": kind, "page": line["page"], "bbox": line.get("bbox"),
                       "line_ids": [lid], "text": line.get("text", ""),
                       "raw_lines": [raw_line_view(line)], "confidence": "high",
                       "confidence_reason": "observed Figure/Fig/Table/图/表 numeric prefix"}
                doc["captions"].append(cap)
                doc["line_roles"][lid] = {"type": "caption", "id": cid}
                first_body_kind.setdefault(pg["page"], "caption")
                continue
            if PROTECTED_FOOTNOTE_RE.match(text) or PROTECTED_NOTE_RE.search(text):
                flush()
                fid = f"fn{len(doc['footnotes']) + 1}"
                foot = {"footnote_id": fid, "section_id": section["section_id"] if section else None,
                        "page": line["page"], "bbox": line.get("bbox"), "line_ids": [lid],
                        "text": line.get("text", ""), "raw_lines": [raw_line_view(line)],
                        "confidence": "medium",
                        "confidence_reason": "observed footnote/Note prefix; semantic role remains heuristic"}
                doc["footnotes"].append(foot)
                doc["line_roles"][lid] = {"type": "footnote", "id": fid}
                first_body_kind.setdefault(pg["page"], "footnote")
                continue
            if section is None:
                flush()
                front_no += 1
                fid = f"fm{front_no}"
                role = "title_candidate" if front_no == 1 else "author_affiliation_or_front_matter_candidate"
                fm = {"candidate_id": fid, "role": role, "page": line["page"],
                      "bbox": line.get("bbox"), "line_ids": [lid], "text": line.get("text", ""),
                      "raw_lines": [raw_line_view(line)],
                      "confidence": "medium" if front_no == 1 else "low",
                      "confidence_reason": "pre-section reading-order candidate; not verified metadata"}
                doc["front_matter_candidates"].append(fm)
                doc["line_roles"][lid] = {"type": "front_matter", "id": fid}
                first_body_kind.setdefault(pg["page"], "front_matter")
                continue
            first_body_kind.setdefault(pg["page"], "paragraph")
            new_para = para is None
            if para is not None:
                prev = para["_lines"][-1]
                same_col = (line.get("column") == prev.get("column"))
                if line.get("bbox") and prev.get("bbox"):
                    gap = ly0(line) - ly1(prev)
                    height = max(lheight(prev) or 10, 1)
                    indented = abs(lx0(line) - lx0(prev)) > max(4.0, 0.08 * (lwidth(prev) or 50))
                    new_para = (not same_col) or (gap > max(8.0, 1.25 * height))
                    if TERMINAL_RE.search(prev.get("text") or "") and indented and not CONTINUATION_RE.match(text):
                        new_para = True
                elif bool(line.get("bbox")) != bool(prev.get("bbox")):
                    new_para = True
            if new_para:
                flush()
                para = {"section_id": section["section_id"], "confidence": paragraph_confidence,
                        "confidence_reason": "adjacent lines grouped by column, vertical gap and indentation",
                        "continued_from": None, "continues_on": None, "_lines": [line]}
            else:
                para["_lines"].append(line)
        flush()

    # Link candidates across adjacent pages, retaining separate raw paragraphs.
    for pno in range(1, len(pages)):
        a, b = last_para.get(pno), first_para.get(pno + 1)
        if not a or not b or a["section_id"] != b["section_id"]:
            continue
        if first_body_kind.get(pno + 1) != "paragraph":
            continue
        b_first = (b["raw_lines"][0]["text"] or "").strip()
        a_last = (a["raw_lines"][-1]["text"] or "").strip()
        lowercase = bool(CONTINUATION_RE.match(b_first))
        open_sentence = not bool(TERMINAL_RE.search(a_last))
        if not (lowercase or open_sentence):
            continue
        confidence = "high" if lowercase and open_sentence else "medium"
        a["continues_on"] = b["para_id"]
        b["continued_from"] = a["para_id"]
        a["continuation_confidence"] = confidence
        b["continuation_confidence"] = confidence
        a["continuation_basis"] = b["continuation_basis"] = (
            f"adjacent pages; next_starts_continuation={lowercase}; previous_open_sentence={open_sentence}")
        doc["uncertainties"].append({
            "type": "cross_page_paragraph_candidate", "paragraph_ids": [a["para_id"], b["para_id"]],
            "confidence": confidence, "uncertain": confidence != "high",
            "reason": "heuristic link only; paragraphs remain separate and hyphens unchanged",
        })

    doc["references"] = _build_references(doc, observed_reference_section_id)
    doc.pop("_pages", None)
    return doc


# --------------------------------------------------------------------------- #
# probe command
# --------------------------------------------------------------------------- #
def cmd_probe(args):
    tools = detect_tools()
    input_dir = args.input_dir
    pdfs = find_pdfs(input_dir)
    pdf_path = args.pdf
    if not pdf_path:
        pdf_path = pdfs[0] if pdfs else None
    report = {
        "tools_detected": tools,
        "pdfs_found": pdfs,
        "pdf_path": pdf_path,
        "health": None,
        "routing": None,
        "recommended_commands": [],
    }
    if not pdf_path or not os.path.isfile(pdf_path):
        report["routing"] = {"route": "no_pdf_found",
                             "reason": "no readable PDF in input dir"}
        report["recommended_commands"] = [
            "python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input"
        ]
        _emit(args, report)
        return 0

    health = {"path": pdf_path}
    fitz = import_fitz()
    if fitz is not None:
        try:
            doc = fitz.open(pdf_path)
            try:
                health["encrypted"] = bool(doc.needs_pass or doc.is_encrypted)
                health["pages"] = doc.page_count
                chars_per_page = []
                pua_agg = {"total_non_ws": 0, "pua_chars": 0,
                           "replacement_chars": 0, "cid_tokens": 0}
                two_col_pages = 0
                for pno in range(doc.page_count):
                    page = doc[pno]
                    text = page.get_text() or ""
                    chars = len(re.sub(r"\s", "", text))
                    chars_per_page.append(chars)
                    st = pua_cid_stats(text)
                    for k in pua_agg:
                        pua_agg[k] += st[k]
                    lines = []
                    d = page.get_text("dict")
                    for block in d.get("blocks", []):
                        if block.get("type") != 0:
                            continue
                        for pline in block.get("lines", []):
                            b = pline.get("bbox")
                            if b and any(sp.get("text", "").strip() for sp in pline.get("spans", [])):
                                lines.append({"bbox": [float(v) for v in b],
                                              "text": "".join(sp.get("text", "") for sp in pline.get("spans", [])).strip()})
                    if detect_columns(lines, float(page.rect.width),
                                      float(page.rect.height))["two_column"]:
                        two_col_pages += 1
                health["mean_chars_per_page"] = round(
                    sum(chars_per_page) / max(len(chars_per_page), 1), 1)
                health["min_chars_per_page"] = min(chars_per_page) if chars_per_page else 0
                health["pages_two_column"] = two_col_pages
                health["pua_cid"] = {
                    "total_non_ws": pua_agg["total_non_ws"],
                    "pua_chars": pua_agg["pua_chars"],
                    "replacement_chars": pua_agg["replacement_chars"],
                    "cid_tokens": pua_agg["cid_tokens"],
                    "pua_cid_ratio": round(
                        (pua_agg["pua_chars"] + pua_agg["replacement_chars"])
                        / max(pua_agg["total_non_ws"], 1), 4),
                }
            finally:
                doc.close()
        except Exception as exc:  # noqa: BLE001
            health["open_error"] = f"{type(exc).__name__}: {exc}"
    else:
        health["note"] = "pymupdf unavailable; minimal probe"
        try:
            pages = _lines_pypdf(pdf_path)
            health["encrypted"] = False
            health["pages"] = len(pages)
            all_text = "".join(p["raw_text"] for p in pages)
            health["pua_cid"] = pua_cid_stats(all_text)
            health["mean_chars_per_page"] = round(
                sum(len(re.sub(r"\s", "", p["raw_text"])) for p in pages)
                / max(len(pages), 1), 1)
        except Exception as exc:  # noqa: BLE001
            health["open_error"] = f"{type(exc).__name__}: {exc}"

    route = _route_from_health(health)
    report["health"] = health
    report["routing"] = route
    report["recommended_commands"] = _recommend(route, pdf_path, tools)
    _emit(args, report)
    return 0


def _route_from_health(health):
    if health.get("open_error"):
        return {"route": "refused_unreadable", "reason": health["open_error"]}
    if health.get("encrypted"):
        return {"route": "refused_encrypted",
                "reason": "encrypted PDF; cannot extract without password"}
    pages = health.get("pages") or 0
    if pages == 0:
        return {"route": "refused_empty", "reason": "zero pages"}
    mean = health.get("mean_chars_per_page") or 0
    pua = (health.get("pua_cid") or {}).get("pua_cid_ratio", 0)
    if mean < 40:
        return {"route": "ocr_required",
                "reason": f"mean chars/page {mean} < 40 — likely scanned/no text layer"}
    if pua >= 0.05:
        return {"route": "glyph_mapping",
                "reason": f"PUA/CID ratio {pua} >= 0.05 — embedded font mapping issues"}
    if health.get("pages_two_column"):
        return {"route": "column_aware_parse",
                "reason": f"{health.get('pages_two_column')} two-column page(s) detected"}
    return {"route": "linear_parse", "reason": "single-column / simple layout"}


def _recommend(route, pdf_path, tools):
    cmds = []
    if route["route"] in ("refused_unreadable", "refused_encrypted", "refused_empty"):
        cmds.append("python /skills/weekly-skill/scripts/harbor_case.py scaffold /app/output")
        cmds.append("# then set result.json status=refused with status_detail and evidence")
        return cmds
    cmd = (f"python /skills/weekly-skill/scripts/pdf_parser_toolkit.py parse "
           f'"{pdf_path}" --out /app/output/parsed_document.json '
           f"--report /app/output/layout_quality_report.md --full-text /app/output/full_text.md")
    if route["route"] == "ocr_required":
        cmd += " --ocr-pages auto"
    cmds.append(cmd)
    cmds.append("# then write /app/output/result.json + parsed_document.json + full_text.md")
    cmds.append("python /skills/weekly-skill/scripts/validate_output.py "
                "/app/output/result.json --case /input/case.json")
    cmds.append("python /skills/weekly-skill/scripts/verify_contract.py "
                "--case /input/case.json --result /app/output/result.json")
    return cmds


def _emit(args, report):
    if args.out:
        jdump(report, args.out)
        jprint({"status": "probed", "path": args.out,
                "route": report.get("routing", {}).get("route")})
    else:
        jprint(report)


# --------------------------------------------------------------------------- #
# parse command
# --------------------------------------------------------------------------- #
def integrate_fallback_lines(pages):
    """Make recovered native evidence visible to OCR overlap checks and final IR."""
    for pg in pages:
        for fi, fb in enumerate(pg.get("recovered_fallback", [])):
            lid = f"p{pg['page']}-fallback{fi}"
            if any(l["id"] == lid for l in pg["lines"]):
                continue
            pg["lines"].append({
                "id": lid, "page": pg["page"], "bbox": fb.get("bbox"),
                "text": fb.get("text", ""), "font_sizes": [], "fonts": [], "max_flag": 0,
                "source": "recovered_fallback", "column": None, "full_width": False,
                "chrome": None, "protected": False, "in_table": False, "kind": "text",
                "encoding_flag": None, "conf": None,
            })
            fb["id"] = lid


def cmd_parse(args):
    pages, backend, errors = extract_pages(args.pdf)
    for pg in pages:
        for line in pg["lines"]:
            if pua_cid_stats(line["text"])["pua_cid_ratio"] > 0:
                line["encoding_flag"] = "pua_or_cid"
    tools = detect_tools()

    # Initial pass only identifies low-coverage OCR targets. All layout products are
    # rebuilt after OCR so no OCR line can be absent from order, coverage, IR or text.
    fitz = import_fitz()
    doc = fitz.open(args.pdf) if fitz is not None else None
    initial_low = []
    try:
        for pg in pages:
            page_obj = doc[pg["page"] - 1] if doc is not None else None
            col = assign_columns(pg["lines"], pg.get("width"), pg.get("height"))
            pg["layout"] = col
            pg["reading_order"], pg["reading_order_note"] = order_page(pg["lines"], col)
            pg["recovered_fallback"] = build_fallback_lines(pg, page_obj)
            pg["coverage"] = coverage_for_page(pg, None)
        mark_chrome(pages, {})
        for pg in pages:
            cov = coverage_for_page(pg, None)
            cov["recovered_fallback"] = pg.get("recovered_fallback", [])
            cov["recovered_fallback_count"] = len(cov["recovered_fallback"])
            pg["coverage"] = cov
            if cov["coverage_ratio"] < args.min_coverage:
                initial_low.append({"page": pg["page"], "coverage_ratio": cov["coverage_ratio"],
                                    "recovered_fallback_count": cov["recovered_fallback_count"]})
    finally:
        if doc is not None:
            doc.close()

    integrate_fallback_lines(pages)
    ocr_pages = _resolve_ocr_pages(args.ocr_pages, pages, initial_low)
    ocr_summary = run_ocr(args.pdf, pages, ocr_pages, args.ocr_dir, tools, args.ocr_lang)
    ocr_summary["pages_reordered"] = list(ocr_pages)

    # Compute final columns/order only after fallback and OCR evidence are present.
    mark_chrome(pages, {})
    for pg in pages:
        col = assign_columns(pg["lines"], pg.get("width"), pg.get("height"))
        pg["layout"] = col
        pg["reading_order"], pg["reading_order_note"] = order_page(pg["lines"], col)

    low = []
    for pg in pages:
        cov = coverage_for_page(pg, None)
        cov["recovered_fallback"] = pg.get("recovered_fallback", [])
        cov["recovered_fallback_count"] = len(cov["recovered_fallback"])
        pg["coverage"] = cov
        if cov["coverage_ratio"] < args.min_coverage:
            low.append({"page": pg["page"], "coverage_ratio": cov["coverage_ratio"],
                        "recovered_fallback_count": cov["recovered_fallback_count"]})

    recover_tables(args.pdf, pages, backend)
    for pg in pages:
        for line in pg["lines"]:
            if line.get("in_table") and not line.get("chrome"):
                line["kind"] = "table_cell"
        pg["formula_candidates"] = detect_formulas(pg)
        for f in pg["formula_candidates"]:
            line_id = f.pop("line_id")
            f["line"] = line_id
            line = _line_by_id(pg, line_id)
            if line:
                line["kind"] = "formula_candidate"
    continued_pairs = link_continued_tables(pages)

    document = build_document_ir(pages)
    document["uncertainties"].extend(ocr_summary.get("page_uncertainties", []))
    for item in low:
        document["uncertainties"].append({
            "type": "low_coverage", "page": item["page"], "uncertain": True,
            "reason": f"final coverage_ratio={item['coverage_ratio']}",
            "handling": "fallback/OCR evidence retained; render page for review",
        })
    structure_counts = {
        "sections": len(document["sections"]), "paragraphs": len(document["paragraphs"]),
        "captions": len(document["captions"]), "footnotes": len(document["footnotes"]),
        "references": len(document["references"]),
        "front_matter_candidates": len(document["front_matter_candidates"]),
        "tables": sum(len(pg.get("tables", [])) for pg in pages),
        "formulas": sum(len(pg.get("formula_candidates", [])) for pg in pages),
        "ocr_lines": sum(1 for pg in pages for l in pg["lines"] if l.get("source") == "ocr"),
    }
    quality = {
        "low_coverage_pages": low, "continued_table_pairs": continued_pairs,
        "formula_index": {}, "pua_cid_pages": [], "ocr": ocr_summary,
        "structure_counts": structure_counts,
        "uncertain_items": document["uncertainties"],
    }
    for pg in pages:
        formulas = pg.get("formula_candidates", [])
        if formulas:
            quality["formula_index"][str(pg["page"])] = [f["id"] for f in formulas]
        if any(l.get("encoding_flag") == "pua_or_cid" for l in pg["lines"]):
            quality["pua_cid_pages"].append(pg["page"])

    result = {
        "source": args.pdf, "backend": backend, "fallbacks_tried": errors,
        "tools_detected": tools, "pages_total": len(pages),
        "layout_quality": quality, "document": document, "pages": pages,
    }

    out_path = args.out or "/app/output/parsed_document.json"
    jdump(result, out_path)
    out_dir = os.path.dirname(os.path.abspath(out_path)) or "."
    report_path = args.report or os.path.join(out_dir, "layout_quality_report.md")
    write_layout_report(result, report_path)
    ft = args.full_text or os.path.join(out_dir, "full_text.md")
    write_full_text(result, ft)
    table_paths = {"tables_md": None, "tables_html": None}
    if not args.no_table_exports:
        table_paths["tables_md"] = os.path.join(out_dir, "tables.md")
        table_paths["tables_html"] = os.path.join(out_dir, "tables.html")
        write_table_exports(result, table_paths["tables_md"], table_paths["tables_html"])

    jprint({
        "status": "parsed", "path": out_path, "backend": backend,
        "pages": len(pages), "layout_report": report_path,
        "low_coverage_pages": low, "continued_table_pairs": continued_pairs,
        "ocr": ocr_summary, "full_text": ft, "document_ir": "document",
        "structure_counts": structure_counts, **table_paths,
    })
    return 0


def _resolve_ocr_pages(spec, pages, low):
    if not spec:
        return []
    if spec.strip().lower() == "auto":
        target = {pg["page"] for pg in pages
                  if len(re.sub(r"\s", "", pg.get("raw_text") or "")) < 40}
        target |= {lc["page"] for lc in low}
        return sorted(target)
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            try:
                out.extend(range(int(a), int(b) + 1))
            except ValueError:
                continue
        else:
            try:
                out.append(int(part))
            except ValueError:
                continue
    return sorted(set(p for p in out if 1 <= p <= len(pages)))


def _fmt_bbox(bbox):
    return "-" if not bbox else ",".join(f"{float(v):.1f}" for v in bbox)


def _md_cell(value):
    # Markdown syntax escaping only; JSON and HTML retain the exact cell string.
    return str(value).replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>")


def _table_markdown(table):
    lines = [f"### {table['id']}", "",
             f"- page: {table['page']}",
             f"- bbox: {_fmt_bbox(table.get('bbox'))}",
             f"- continues_prev: {str(table.get('continues_prev', False)).lower()}",
             f"- paired_with: {table.get('paired_with') or '-'}",
             f"- method: {table.get('method', 'unknown')}", ""]
    rows = table.get("rows") or []
    width = max([len(r) for r in rows] + [1])
    lines.append("| " + " | ".join(f"C{i + 1}" for i in range(width)) + " |")
    lines.append("|" + "|".join("---" for _ in range(width)) + "|")
    for row in rows:
        padded = list(row) + [""] * (width - len(row))
        lines.append("| " + " | ".join(_md_cell(c) for c in padded) + " |")
    return lines


def write_table_exports(result, md_path, html_path):
    tables = [t for pg in result["pages"] for t in pg.get("tables", [])]
    md = ["# Tables", "", "Cell strings are not merged or corrected; Markdown only escapes `|` and line breaks.", ""]
    if not tables:
        md.append("No table candidates detected.")
    for table in tables:
        md.extend(_table_markdown(table))
        md.append("")
    os.makedirs(os.path.dirname(os.path.abspath(md_path)) or ".", exist_ok=True)
    with open(md_path, "w", encoding=UTF8) as fh:
        fh.write("\n".join(md))

    hp = ["<!doctype html>", '<html lang="en"><head><meta charset="utf-8">',
          "<title>Table candidates</title></head><body>", "<h1>Tables</h1>"]
    for t in tables:
        hp.append(f'<section id="{html.escape(str(t["id"]), quote=True)}">')
        hp.append(f"<h2>{html.escape(str(t['id']))}</h2>")
        meta = (f"page={t['page']}; bbox={_fmt_bbox(t.get('bbox'))}; "
                f"continues_prev={str(t.get('continues_prev', False)).lower()}; "
                f"paired_with={t.get('paired_with') or '-'}")
        hp.append(f"<p>{html.escape(meta)}</p>")
        hp.append("<table><tbody>")
        for row in t.get("rows") or []:
            hp.append("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in row) + "</tr>")
        hp.append("</tbody></table></section>")
    if not tables:
        hp.append("<p>No table candidates detected.</p>")
    hp.append("</body></html>")
    os.makedirs(os.path.dirname(os.path.abspath(html_path)) or ".", exist_ok=True)
    with open(html_path, "w", encoding=UTF8) as fh:
        fh.write("\n".join(hp))


def write_full_text(result, path):
    """Render each evidence line once from final IR, retaining page boundaries."""
    doc_ir = result["document"]
    by_id = {l["id"]: l for pg in result["pages"] for l in pg["lines"]}
    element_maps = {
        "section": {e["section_id"]: e for e in doc_ir["sections"]},
        "paragraph": {e["para_id"]: e for e in doc_ir["paragraphs"]},
        "caption": {e["caption_id"]: e for e in doc_ir["captions"]},
        "footnote": {e["footnote_id"]: e for e in doc_ir["footnotes"]},
        "reference": {e["reference_id"]: e for e in doc_ir["references"]},
        "front_matter": {e["candidate_id"]: e for e in doc_ir["front_matter_candidates"]},
    }
    parts = []
    for pg in result["pages"]:
        parts.append(f"<<<PAGE {pg['page']}>>>")
        tables = {t["id"]: t for t in pg.get("tables", [])}
        table_anchor = {}
        for t in tables.values():
            anchors = [l["id"] for l in pg["lines"] if l.get("bbox") and
                       bbox_iou(l["bbox"], t.get("bbox")) > 0.35]
            if anchors:
                table_anchor[anchors[0]] = t["id"]
        formula_by_line = {f.get("line"): f for f in pg.get("formula_candidates", [])}
        emitted_tables, emitted_formulas, emitted_fragments = set(), set(), set()
        for lid in pg.get("reading_order", []):
            line = by_id.get(lid)
            if not line or line.get("chrome"):
                continue
            if lid in table_anchor:
                tid = table_anchor[lid]
                if tid not in emitted_tables:
                    t = tables[tid]
                    parts.append(f"[TABLE id={tid} page={t['page']} bbox={_fmt_bbox(t.get('bbox'))} "
                                 f"continues_prev={str(t.get('continues_prev', False)).lower()} "
                                 f"paired_with={t.get('paired_with') or '-'}]")
                    for row in t.get("rows") or []:
                        parts.append("| " + " | ".join(_md_cell(c) for c in row) + " |")
                    emitted_tables.add(tid)
            if lid in formula_by_line:
                f = formula_by_line[lid]
                if f["id"] not in emitted_formulas:
                    parts.append(f"[FORMULA id={f['id']} page={f['page']} bbox={_fmt_bbox(f.get('bbox'))} "
                                 f"line={lid} eq={f.get('eq_number') or '-'} confidence={f.get('confidence')}]")
                    parts.append(f["text"])
                    emitted_formulas.add(f["id"])
                continue
            if line.get("in_table"):
                continue
            role = doc_ir.get("line_roles", {}).get(lid)
            if role:
                key = (role["type"], role["id"], pg["page"])
                if key in emitted_fragments:
                    continue
                emitted_fragments.add(key)
                element = element_maps[role["type"]][role["id"]]
                fragment_ids = [x for x in pg["reading_order"]
                                if doc_ir.get("line_roles", {}).get(x) == role]
                fragment_lines = [by_id[x] for x in fragment_ids]
                common = (f"page={pg['page']} bbox={_fmt_bbox(bbox_union([x.get('bbox') for x in fragment_lines]))} "
                          f"lines={','.join(fragment_ids)} confidence={element.get('confidence', element.get('split_confidence', 'medium'))}")
                if role["type"] == "section":
                    parts.append(f"[SECTION id={element['section_id']} level={element['level']} "
                                 f"number={element.get('number') or '-'} {common}]")
                elif role["type"] == "paragraph":
                    parts.append(f"[PARAGRAPH id={element['para_id']} section={element['section_id']} "
                                 f"continued_from={element.get('continued_from') or '-'} "
                                 f"continues_on={element.get('continues_on') or '-'} {common}]")
                elif role["type"] == "caption":
                    parts.append(f"[CAPTION id={element['caption_id']} kind={element['kind']} {common}]")
                elif role["type"] == "footnote":
                    parts.append(f"[FOOTNOTE id={element['footnote_id']} {common}]")
                elif role["type"] == "reference":
                    parts.append(f"[REFERENCE id={element['reference_id']} label={element.get('label') or '-'} "
                                 f"uncertain={str(element.get('uncertain', False)).lower()} {common}]")
                else:
                    parts.append(f"[FRONT_MATTER id={element['candidate_id']} role={element['role']} {common}]")
                parts.append(join_raw_lines(fragment_lines))
            else:
                parts.append(f"[UNCLASSIFIED page={pg['page']} bbox={_fmt_bbox(line.get('bbox'))} lines={lid}]")
                parts.append(line.get("text", ""))
        for tid, t in tables.items():
            if tid not in emitted_tables:
                parts.append(f"[TABLE id={tid} page={t['page']} bbox={_fmt_bbox(t.get('bbox'))} "
                             f"continues_prev={str(t.get('continues_prev', False)).lower()} "
                             f"paired_with={t.get('paired_with') or '-'}; no_native_cell_anchor]")
                for row in t.get("rows") or []:
                    parts.append("| " + " | ".join(_md_cell(c) for c in row) + " |")
        for f in pg.get("formula_candidates", []):
            if f["id"] not in emitted_formulas:
                parts.append(f"[FORMULA id={f['id']} page={f['page']} bbox={_fmt_bbox(f.get('bbox'))} "
                             f"line={f.get('line') or '-'} eq={f.get('eq_number') or '-'}]")
                parts.append(f["text"])
        parts.append("")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        fh.write("\n".join(parts))


def _line_by_id(pg, lid):
    for l in pg["lines"]:
        if l["id"] == lid:
            return l
    return {}


def write_layout_report(result, path):
    q = result["layout_quality"]
    lines = ["# Layout quality report", "",
             f"- source: `{result['source']}`",
             f"- backend: `{result['backend']}`",
             f"- pages: {result['pages_total']}", "",
             "## Document structure counts", ""]
    for key, value in q.get("structure_counts", {}).items():
        lines.append(f"- {key}: {value}")
    lines.extend(["", "## Per-page coverage", "",
                  "Coverage denominator is max(native raw chars, extracted body+chrome chars); native and OCR counts remain separate.", "",
                  "| page | raw chars | body chars | OCR chars | coverage | native coverage | accounted | flag |",
                  "|---|---:|---:|---:|---:|---:|---:|---|"])
    for pg in result["pages"]:
        c = pg["coverage"]
        flag = "LOW" if c["coverage_ratio"] < 0.88 else ""
        lines.append(f"| {pg['page']} | {c['raw_chars']} | {c['body_chars']} | {c.get('ocr_chars', 0)} "
                     f"| {c['coverage_ratio']:.3f} | {c.get('native_coverage_ratio', 0):.3f} "
                     f"| {c['accounted_ratio']:.3f} | {flag} |")
    lines.extend(["", "## Continued tables"])
    if q["continued_table_pairs"]:
        for a, b in q["continued_table_pairs"]:
            lines.append(f"- {a} -> {b}")
    else:
        lines.append("- none detected")
    lines.extend(["", "## Formula candidates"])
    if not q.get("formula_index"):
        lines.append("- none detected")
    for pg in result["pages"]:
        for f in pg.get("formula_candidates", []):
            lines.append(f"- `{f['id']}` page {f['page']} line={f.get('line')} "
                         f"conf={f['confidence']} eq={f.get('eq_number') or '-'}: {f['text']}")
    lines.extend(["", "## PUA / CID pages", "",
                  ", ".join(str(p) for p in q["pua_cid_pages"]) or "- none",
                  "", "## OCR overlay", "", json.dumps(q["ocr"], ensure_ascii=False),
                  "", "## Uncertain items", ""])
    uncertain = q.get("uncertain_items", [])
    if not uncertain:
        lines.append("- none recorded")
    for item in uncertain:
        lines.append(f"- `{item.get('type', 'uncertain')}`: {json.dumps(item, ensure_ascii=False)}")
    lines.extend(["", "## Reading-order notes", ""])
    for pg in result["pages"]:
        if pg.get("reading_order_note"):
            lines.append(f"- page {pg['page']}: {pg['reading_order_note']}")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding=UTF8) as fh:
        fh.write("\n".join(lines))


# --------------------------------------------------------------------------- #
# render command
# --------------------------------------------------------------------------- #
def cmd_render(args):
    pages = _resolve_render_pages(args.pages, args.pdf)
    out_dir = args.out_dir or "/app/work/renders"
    os.makedirs(out_dir, exist_ok=True)
    made = []
    fitz = import_fitz()
    if fitz is not None:
        doc = fitz.open(args.pdf)
        try:
            for pno in pages:
                if 1 <= pno <= doc.page_count:
                    pix = doc[pno - 1].get_pixmap(dpi=args.dpi)
                    path = os.path.join(out_dir, f"page-{pno:04d}.png")
                    pix.save(path)
                    made.append(path)
        finally:
            doc.close()
    elif shutil.which("pdftoppm") is not None:
        for pno in pages:
            subprocess.run(
                ["pdftoppm", "-f", str(pno), "-l", str(pno), "-r", str(args.dpi),
                 "-png", "-singlefile", args.pdf, os.path.join(out_dir, f"page-{pno:04d}")],
                check=True, capture_output=True, timeout=600,
            )
            made.append(os.path.join(out_dir, f"page-{pno:04d}.png"))
    else:
        jprint({"status": "unavailable", "reason": "no pymupdf and no pdftoppm"})
        return 1
    jprint({"status": "rendered", "count": len(made), "out_dir": out_dir, "pages": pages})
    return 0


def _resolve_render_pages(spec, pdf_path):
    if spec and spec.strip().lower() != "auto":
        out = []
        for part in spec.split(","):
            part = part.strip()
            if "-" in part:
                a, b = part.split("-", 1)
                try:
                    out.extend(range(int(a), int(b) + 1))
                except ValueError:
                    continue
            else:
                try:
                    out.append(int(part))
                except ValueError:
                    continue
        return sorted(set(out))
    # auto: low coverage pages only (cheap default)
    fitz = import_fitz()
    pages = []
    if fitz is not None:
        doc = fitz.open(pdf_path)
        try:
            for pno in range(doc.page_count):
                text = doc[pno].get_text() or ""
                if len(re.sub(r"\s", "", text)) < 40:
                    pages.append(pno + 1)
        finally:
            doc.close()
    return pages


# --------------------------------------------------------------------------- #
# selftest command (deterministic, no PDF required)
# --------------------------------------------------------------------------- #
def _mk_line(page, x0, y0, x1, y1, text, lid=None):
    return {"id": lid or f"p{page}-l{x0}_{y0}", "page": page,
            "bbox": [x0, y0, x1, y1], "text": text, "source": "native",
            "column": None, "full_width": False, "chrome": None, "protected": False,
            "in_table": False, "kind": "text", "encoding_flag": None, "conf": None,
            "font_sizes": [], "fonts": [], "max_flag": 0}


def cmd_selftest(args):
    checks = []
    W, H = 612.0, 792.0

    lines = [_mk_line(1, 40, y, 300, y + 10, f"left {y}") for y in range(80, 700, 30)]
    lines += [_mk_line(1, 320, y, 580, y + 10, f"right {y}") for y in range(80, 700, 30)]
    col = detect_columns(lines, W, H)
    checks.append(("two-column-split", col["two_column"] is True))

    lines = [_mk_line(1, 150, y, 460, y + 12, "Centered Heading") for y in range(80, 700, 50)]
    checks.append(("centered-titles-no-miscut", detect_columns(lines, W, H)["two_column"] is False))

    footnote = _mk_line(2, 40, 750, 200, 762, "† These authors contributed equally.")
    caption = _mk_line(2, 40, 750, 300, 762, "Figure 1. Synthetic spectrum.")
    eqline = _mk_line(2, 300, 750, 400, 762, "E = mc2 (1)")
    checks.extend([("protect-footnote", is_protected(footnote)),
                   ("protect-caption", is_protected(caption)),
                   ("protect-eq-number", is_protected(eqline))])

    pages = [{"page": i, "height": H, "width": W,
              "lines": [_mk_line(i, 40, 10, 200, 22, "Journal of Testing 12")]}
             for i in range(1, 5)]
    mark_chrome(pages, {})
    checks.append(("repeated-header-filtered",
                   all(l["chrome"] == "header" for pg in pages for l in pg["lines"])))

    header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
    tsv = "\n".join([header,
        "5\t1\t2\t3\t4\t1\t100\t100\t40\t20\t90\tHello",
        "5\t1\t2\t3\t4\t2\t150\t100\t50\t20\t80\tworld",
        "5\t1\t2\t3\t5\t1\t100\t200\t40\t20\t95\toverlap"])
    native = [_mk_line(1, 24, 48, 60, 53, "native")]
    ocr_lines = aggregate_tesseract_tsv(tsv, 1, native_lines=native, dpi=300, lang="eng")
    checks.extend([
        ("ocr-tsv-real-line-aggregation", len(ocr_lines) == 1 and ocr_lines[0]["text"] == "Hello world"),
        ("ocr-word-provenance-confidence", len(ocr_lines[0]["word_ids"]) == 2 and ocr_lines[0]["conf"] == 85.0),
        ("ocr-overlap-not-duplicated", all(l["text"] != "overlap" for l in ocr_lines)),
    ])
    ocr_pg = {"page": 1, "raw_text": "", "lines": ocr_lines}
    cov = coverage_for_page(ocr_pg, {})
    checks.append(("ocr-coverage-reconciled", cov["ocr_chars"] > 0 and cov["coverage_ratio"] == 1.0
                   and cov["native_coverage_ratio"] == 0.0))
    unavailable = run_ocr("synthetic.pdf", [{"lines": []}], [1], "unused", {}, "chi_sim+eng")
    checks.append(("ocr-failure-page-uncertainty",
                   unavailable["status"] == "unavailable" and
                   unavailable["page_uncertainties"][0]["page"] == 1))

    p1 = [
        _mk_line(1, 40, 30, 400, 45, "Synthetic title", "title"),
        _mk_line(1, 40, 60, 200, 72, "1 Introduction", "h1"),
        _mk_line(1, 40, 80, 250, 92, "1.1 Scope", "h2"),
        _mk_line(1, 40, 100, 250, 112, "A cross-", "a1"),
    ]
    p2 = [
        _mk_line(2, 40, 30, 250, 42, "page continuation.", "b1"),
        _mk_line(2, 40, 70, 250, 82, "References", "refs"),
        _mk_line(2, 40, 90, 350, 102, "[1] Alpha, A. Synthetic source.", "r1"),
        _mk_line(2, 40, 110, 350, 122, "[2] Beta, B. Another source.", "r2"),
        _mk_line(2, 40, 150, 350, 162, "Unmarked reference candidate", "r3"),
    ]
    ir_pages = [{"page": 1, "width": W, "height": H, "lines": p1},
                {"page": 2, "width": W, "height": H, "lines": p2}]
    for pg in ir_pages:
        col = assign_columns(pg["lines"], W, H)
        pg["reading_order"], _ = order_page(pg["lines"], col)
        pg["tables"], pg["formula_candidates"] = [], []
    ir = build_document_ir(ir_pages)
    linked_a = next(p for p in ir["paragraphs"] if "a1" in p["line_ids"])
    linked_b = next(p for p in ir["paragraphs"] if "b1" in p["line_ids"])
    checks.extend([
        ("ir-heading-levels", any(s["number"] == "1.1" and s["level"] == 2 for s in ir["sections"])),
        ("ir-raw-line-preservation", linked_a["text"].endswith("cross-") and
         linked_a["raw_lines"][0]["text"] == "A cross-"),
        ("ir-cross-page-links-not-merge", linked_a["continues_on"] == linked_b["para_id"]
         and linked_b["continued_from"] == linked_a["para_id"]),
        ("ir-numbered-references", [r.get("label") for r in ir["references"][:2]] == ["1", "2"]),
        ("ir-unsplit-reference-uncertain", any(r["uncertain"] for r in ir["references"])),
        ("ir-front-matter-candidate", bool(ir["front_matter_candidates"])),
    ])

    import tempfile
    ocr_native = _mk_line(1, 40, 5, 200, 17, "1 Introduction", "ocr-h")
    ocr_pg_ir = {"page": 1, "width": W, "height": H,
                 "lines": [ocr_native] + ocr_lines, "tables": [], "formula_candidates": []}
    ocr_col = assign_columns(ocr_pg_ir["lines"], W, H)
    ocr_pg_ir["reading_order"], _ = order_page(ocr_pg_ir["lines"], ocr_col)
    ocr_ir = build_document_ir([ocr_pg_ir])
    checks.append(("ocr-line-enters-final-ir", any(
        raw["source"] == "ocr" and raw["text"] == "Hello world"
        for p in ocr_ir["paragraphs"] for raw in p["raw_lines"])))
    with tempfile.TemporaryDirectory() as td:
        md_path, html_path = os.path.join(td, "tables.md"), os.path.join(td, "tables.html")
        table_result = {"pages": [{"tables": [{"id": "t1", "page": 1, "bbox": [0, 0, 10, 10],
            "continues_prev": False, "paired_with": None, "method": "synthetic",
            "rows": [["A&B <x>", "raw|cell"]]}]}]}
        write_table_exports(table_result, md_path, html_path)
        with open(html_path, encoding=UTF8) as fh:
            exported = fh.read()
        with open(md_path, encoding=UTF8) as fh:
            md_export = fh.read()
        checks.extend([("table-html-escaped", "A&amp;B &lt;x&gt;" in exported),
                       ("table-markdown-raw-cell-retained", "raw\\|cell" in md_export and "t1" in md_export)])
        full_path = os.path.join(td, "full_text.md")
        write_full_text({"document": ocr_ir, "pages": [ocr_pg_ir]}, full_path)
        with open(full_path, encoding=UTF8) as fh:
            ocr_full = fh.read()
        checks.append(("ocr-line-enters-full-text", "Hello world" in ocr_full and "ocr" in ocr_full))

    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"selftest: {len(checks) - len(failed)}/{len(checks)} passed")
    return 1 if failed else 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(
        description="Deterministic layout-aware PDF parser toolkit (Reading 01 V5).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("probe", help="detect PDF tools + PDF health and route")
    p.add_argument("--input-dir", default="/input")
    p.add_argument("--pdf", default=None, help="optional explicit PDF path")
    p.add_argument("--out", default=None, help="write JSON report to this path")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("parse", help="parse PDF to document IR, structured text and table exports")
    p.add_argument("pdf")
    p.add_argument("--out", default="/app/output/parsed_document.json")
    p.add_argument("--report", default=None, help="layout_quality_report.md path (default: beside --out)")
    p.add_argument("--full-text", default=None, help="full_text.md path (default: beside --out)")
    p.add_argument("--ocr-pages", default="", help='comma list, range 1-3, or "auto"')
    p.add_argument("--ocr-lang", default="eng", help='tesseract language(s), e.g. "chi_sim+eng"')
    p.add_argument("--ocr-dir", default="/app/work/ocr")
    p.add_argument("--min-coverage", type=float, default=0.88)
    p.add_argument("--no-table-exports", action="store_true",
                   help="do not write tables.md and tables.html beside --out")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("render", help="render pages to PNG for visual review")
    p.add_argument("pdf")
    p.add_argument("--out-dir", default="/app/work/renders")
    p.add_argument("--pages", default="auto", help='comma list, range, or "auto"')
    p.add_argument("--dpi", type=int, default=150)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("selftest", help="run deterministic unit checks")
    p.set_defaults(func=cmd_selftest)

    args = ap.parse_args()
    try:
        rc = args.func(args)
        sys.exit(0 if rc is None else rc)
    except Exception as exc:  # noqa: BLE001
        jprint({"error": f"{type(exc).__name__}: {exc}"})
        sys.exit(1)


if __name__ == "__main__":
    main()
