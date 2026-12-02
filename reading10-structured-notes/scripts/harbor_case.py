#!/usr/bin/env python3
"""Harbor Skill common helper (stdlib-first, no hard external deps).

Provides deterministic, reusable actions the host agent can call from a Skill:
  python harbor_case.py inspect            -> summarize /input/case.json + list input/skill dirs
  python harbor_case.py scaffold <outdir>  -> write a starter result.json skeleton early
  python harbor_case.py extract-pdf <pdf>  -> text with per-page markers, best available backend
  python harbor_case.py validate <result>  -> minimal structural check of result.json

All paths are absolute and passed as argv. The script never invents data: when it
cannot read something it reports the exact limitation instead of guessing.
"""
import argparse
import json
import os
import re
import sys

UTF8 = "utf-8"


def jdump(obj, path):
    with open(path, "w", encoding=UTF8) as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


# --------------------------------------------------------------------------- #
# input inspection
# --------------------------------------------------------------------------- #
def list_dir_tree(root, max_files=200):
    out = []
    if not os.path.isdir(root):
        return [{"root": root, "error": "missing_or_not_a_dir"}]
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            if len(out) >= max_files:
                out.append({"root": root, "truncated": True})
                return out
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            out.append({
                "path": full,
                "rel": os.path.relpath(full, root),
                "bytes": size,
            })
    return out


def summarize_case(case):
    keys = sorted(case.keys()) if isinstance(case, dict) else []
    contract = case.get("output_contract") if isinstance(case, dict) else None
    contract_keys = sorted(contract.keys()) if isinstance(contract, dict) else None
    material_hints = []
    for k in ("material", "materials", "files", "resources", "source", "sources",
              "data", "dataset", "paper", "manuscript", "reference", "references"):
        if isinstance(case, dict) and case.get(k) is not None:
            material_hints.append((k, case.get(k)))
    return {
        "case_id": case.get("case_id") if isinstance(case, dict) else None,
        "top_level_keys": keys,
        "output_contract_keys": contract_keys,
        "output_contract": contract,
        "material_hints": material_hints,
        "task": (case.get("task") or case.get("instruction") or case.get("prompt")) if isinstance(case, dict) else None,
    }


def cmd_inspect(args):
    report = {}
    if os.path.isfile(args.case):
        case = read_json(args.case)
        report["case"] = summarize_case(case)
    else:
        report["case"] = {"error": f"case.json not found at {args.case}"}
    report["input_dir"] = list_dir_tree(args.input_dir)
    if args.skill_dir and os.path.isdir(args.skill_dir):
        report["skill_dir"] = list_dir_tree(args.skill_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))


# --------------------------------------------------------------------------- #
# result scaffold
# --------------------------------------------------------------------------- #
def cmd_scaffold(args):
    case = read_json(args.case) if os.path.isfile(args.case) else {}
    contract = case.get("output_contract") if isinstance(case, dict) else {}
    result = {
        "case_id": case.get("case_id"),
        "status": "partial",
        "status_detail": "scaffold written before full processing; populate contract fields next",
        "sources": [],
        "uncertainty": [],
        "change_records": [{
            "action": "scaffold",
            "reason": "honest intermediate deliverable created early per runtime contract",
        }],
    }
    if isinstance(contract, dict):
        for key in contract:
            result[key] = None
    os.makedirs(args.outdir, exist_ok=True)
    out_path = os.path.join(args.outdir, "result.json")
    jdump(result, out_path)
    print(json.dumps({"status": "scaffolded", "path": out_path}, ensure_ascii=False))


# --------------------------------------------------------------------------- #
# PDF text extraction (best-effort, layout-aware where available)
# --------------------------------------------------------------------------- #
def _extract_fitz(path):
    import fitz  # PyMuPDF
    pages = []
    doc = fitz.open(path)
    try:
        for pno, page in enumerate(doc, start=1):
            blocks = page.get_text("blocks") or []
            blocks.sort(key=lambda b: (round(b[1]), b[0]))  # top then left
            text = "\n".join(b[4].strip() for b in blocks if isinstance(b[4], str) and b[4].strip())
            pages.append(f"\n<<<PAGE {pno}>>>\n{text}")
    finally:
        doc.close()
    return "\n".join(pages)


def _extract_pdfplumber(path):
    import pdfplumber
    parts = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            parts.append(f"\n<<<PAGE {pno}>>>\n{page.extract_text() or ''}")
    return "\n".join(parts)


def _extract_pypdf(path):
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
        parts.append(f"\n<<<PAGE {pno}>>>\n{page.extract_text() or ''}")
    return "\n".join(parts)


def _extract_pdftotext_cli(path):
    import subprocess
    proc = subprocess.run(
        ["pdftotext", "-layout", path, "-"],
        capture_output=True, text=True, timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "pdftotext failed")
    text = proc.stdout
    # pdftotext separates pages with form feeds; normalize to the same
    # per-page marker contract used by the other backends.
    chunks = re.split(r"\f", text)
    while chunks and not chunks[-1].strip():
        chunks.pop()
    parts = []
    for pno, chunk in enumerate(chunks, start=1):
        parts.append(f"\n<<<PAGE {pno}>>>\n{chunk.strip()}")
    return "\n".join(parts)


def extract_pdf_text(path):
    """Return (text, backend). Tries best available backend, never invents content."""
    errors = []
    for name, fn in (
        ("pymupdf", _extract_fitz),
        ("pdfplumber", _extract_pdfplumber),
        ("pypdf", _extract_pypdf),
        ("pdftotext-cli", _extract_pdftotext_cli),
    ):
        try:
            return fn(path), name
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    raise RuntimeError("; ".join(errors))


def cmd_extract_pdf(args):
    text, backend = extract_pdf_text(args.pdf)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding=UTF8) as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    print(f"\n<<<EXTRACTION_META backend={backend} chars={len(text)}>>>", file=sys.stderr)


# --------------------------------------------------------------------------- #
# minimal result validation
# --------------------------------------------------------------------------- #
def cmd_validate(args):
    result = read_json(args.result)
    problems = []
    if not isinstance(result, dict):
        problems.append("result is not a JSON object")
    else:
        if "case_id" not in result:
            problems.append("missing case_id")
        if "status" not in result:
            problems.append("missing status")
        for k in ("sources", "uncertainty", "change_records"):
            if k not in result:
                problems.append(f"missing {k}")
    print(json.dumps({"valid": not problems, "problems": problems}, ensure_ascii=False, indent=2))
    return 0 if not problems else 1


def main():
    ap = argparse.ArgumentParser(description="Harbor skill common helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("inspect")
    p.add_argument("--case", default="/input/case.json")
    p.add_argument("--input-dir", default="/input")
    p.add_argument("--skill-dir", default="/skills/weekly-skill")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("scaffold")
    p.add_argument("--case", default="/input/case.json")
    p.add_argument("outdir")
    p.set_defaults(func=cmd_scaffold)

    p = sub.add_parser("extract-pdf")
    p.add_argument("pdf")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_extract_pdf)

    p = sub.add_parser("validate")
    p.add_argument("result")
    p.set_defaults(func=cmd_validate)

    args = ap.parse_args()
    try:
        rc = args.func(args)
        sys.exit(0 if rc is None else rc)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
