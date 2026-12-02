#!/usr/bin/env python3
"""Deterministic unit splitter for the Nanopublication reading Skill.

Turns a UTF-8 source text (plain text, or the output of
``harbor_case.py extract-pdf`` with ``<<<PAGE n>>>`` markers) into candidate
assertion units with page / paragraph / sentence / character-span locations,
and hints the agent about compound connectors that likely need further
decomposition (non-blocking WARNING). It also detects source-metadata hints
(DOI / arXiv / PMID / year / first-line title).

The script only *cuts* text into units. It never assigns subject/predicate/
object and never invents scientific content: those are the agent's job, guided
by SKILL.md and validated by nano_check.py / nanopub_toolkit.py.
"""
import argparse
import json
import os
import re
import sys

UTF8 = "utf-8"

PAGE_RE = re.compile(r"<<<PAGE\s+(\d+)>>>")

# Common abbreviation periods that must NOT be treated as sentence ends.
_PROTECT = [
    ("et al.", "ETAL_PLACEHOLDER"),
    ("e.g.", "EG_PLACEHOLDER"),
    ("i.e.", "IE_PLACEHOLDER"),
    ("Fig.", "FIG_PLACEHOLDER"),
    ("Figs.", "FIGS_PLACEHOLDER"),
    ("Eq.", "EQ_PLACEHOLDER"),
    ("Eqs.", "EQS_PLACEHOLDER"),
    ("ref.", "REF_PLACEHOLDER"),
    ("Refs.", "REFS_PLACEHOLDER"),
    ("cf.", "CF_PLACEHOLDER"),
    ("vs.", "VS_PLACEHOLDER"),
    ("al.", "AL_PLACEHOLDER"),
]

# Sentence enders: . ! ? (ASCII) and 。 ！ ？ (CJK)
SENT_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+(?=[A-Z0-9(（\"“'\[（【])")

# ASCII connectors matched with word boundaries; CJK connectors matched as substrings.
ASCII_CONNECTORS = [
    "and", "or", "but", "however", "therefore", "thus", "hence", "because",
    "since", "although", "whereas", "moreover", "furthermore", "additionally",
    "in addition", "compared to", "versus", "resulting in", "leading to",
    "due to", "while",
]
CJK_CONNECTORS = [
    "并且", "以及", "而且", "同时", "但是", "然而", "因为", "所以", "因此",
    "从而", "导致", "由于", "相比", "此外", "另外",
]
_ASCII_CONNECTOR_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(c) for c in ASCII_CONNECTORS) + r")\b",
    re.IGNORECASE,
)

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
ARXIV_RE = re.compile(r"arXiv:\d{4}\.\d{4,5}(?:v\d+)?", re.IGNORECASE)
PMID_RE = re.compile(r"PMID[:：]?\s*\d+", re.IGNORECASE)
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


def _protect(text):
    for phrase, token in _PROTECT:
        text = text.replace(phrase, token)
    return text


def _restore(text):
    for phrase, token in _PROTECT:
        text = text.replace(token, phrase)
    return text


def _collapse(text):
    return re.sub(r"\s+", " ", text).strip()


def _detect_connectors(text):
    found = []
    for m in _ASCII_CONNECTOR_RE.finditer(text):
        found.append(m.group(0).lower())
    for c in CJK_CONNECTORS:
        if c in text:
            found.append(c)
    # keep only the first occurrence of each connector (stable, deduped)
    return list(dict.fromkeys(found))


def split_pages(text):
    """Return [(page_no, content_start, end)] pages. The ``<<<PAGE n>>>``
    marker itself is excluded from page content; one page 1 if no markers."""
    ms = list(PAGE_RE.finditer(text))
    if not ms:
        return [(1, 0, len(text))]
    pages = []
    for i, m in enumerate(ms):
        start = m.end()
        end = ms[i + 1].start() if i + 1 < len(ms) else len(text)
        pages.append((int(m.group(1)), start, end))
    return pages


def split_paragraphs(text, start, end):
    """Split page slice into paragraphs on blank lines. Returns list of
    (para_no, pstart, pend) where pstart/pend are absolute offsets."""
    paras = []
    seg = text[start:end]
    # blank-line separators
    pos = 0
    pno = 0
    for m in re.finditer(r"\n\s*\n", seg):
        chunk = seg[pos:m.start()]
        pno += 1
        paras.append((pno, start + pos, start + m.start(), chunk))
        pos = m.end()
    if pos < len(seg):
        pno += 1
        paras.append((pno, start + pos, start + len(seg), seg[pos:]))
    return paras


def split_sentences(text):
    """Split a paragraph into sentence spans [(sstart, send, raw)] using
    protected abbreviations. Returns absolute offsets."""
    protected = _protect(text)
    bounds = [0]
    for m in SENT_SPLIT_RE.finditer(protected):
        bounds.append(m.end())
    bounds.append(len(protected))
    sentences = []
    for i in range(len(bounds) - 1):
        a, b = bounds[i], bounds[i + 1]
        raw = _restore(protected[a:b])
        if _collapse(raw):
            sentences.append((a, b, raw))
    return sentences


def detect_metadata(text):
    head = text[:4000]
    first_line = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not PAGE_RE.search(stripped):
            first_line = stripped
            break
    doi = None
    m = DOI_RE.search(head)
    if m:
        doi = m.group(0).rstrip(".,;")
    arxiv = None
    m = ARXIV_RE.search(head)
    if m:
        arxiv = m.group(0)
    pmid = None
    m = PMID_RE.search(head)
    if m:
        pmid = m.group(0)
    year = None
    m = YEAR_RE.search(head)
    if m:
        year = int(m.group(0))
    return {
        "first_line_maybe_title": first_line[:200],
        "doi": doi,
        "arxiv": arxiv,
        "pmid": pmid,
        "year_hint": year,
    }


def split_source(path):
    with open(path, "r", encoding=UTF8) as fh:
        text = fh.read()
    pages = split_pages(text)
    units = []
    uid = 0
    for pno, pstart, pend in pages:
        for para_no, astart, aend, para_text in split_paragraphs(text, pstart, pend):
            if not _collapse(para_text):
                continue
            for sent_no, (sstart, send, raw) in enumerate(split_sentences(para_text), start=1):
                clean = _collapse(raw)
                if not clean:
                    continue
                uid += 1
                units.append({
                    "id": f"u{uid}",
                    "page": pno,
                    "para": para_no,
                    "sent": sent_no,
                    "char_span": [astart + sstart, astart + send],
                    "text": clean,
                    "compound_hint": _detect_connectors(clean),
                })
    compound_units = [u["id"] for u in units if u.get("compound_hint")]
    return {
        "source_path": os.path.abspath(path),
        "chars": len(text),
        "pages_total": len(pages),
        "units_total": len(units),
        "metadata_hints": detect_metadata(text),
        "compound_warnings": compound_units,
        "units": units,
    }


def main():
    ap = argparse.ArgumentParser(
        description="Split a source text into candidate assertion units with locations.")
    ap.add_argument("source", help="UTF-8 text file (plain text or extract-pdf output)")
    ap.add_argument("--out", default=None, help="write JSON here instead of stdout")
    args = ap.parse_args()
    if not os.path.isfile(args.source):
        print(json.dumps({"error": f"source not found: {args.source}"},
                         ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    try:
        result = split_source(args.source)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    text_out = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding=UTF8) as fh:
            fh.write(text_out)
        print(json.dumps({"status": "split", "path": args.out,
                          "units": result["units_total"],
                          "pages": result["pages_total"]}, ensure_ascii=False))
    else:
        sys.stdout.write(text_out)


if __name__ == "__main__":
    main()
