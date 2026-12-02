#!/usr/bin/env python3
"""OCR selected PDF pages with Tesseract TSV coordinates and confidence.

No OCR text is invented when Tesseract or language data is unavailable. The
result is explicitly marked as OCR and requires rendered-image review.
"""
import argparse
import csv
import io
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def run(cmd, timeout=240):
    return subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)


def parse_pages(spec, total):
    if not spec or spec == "all":
        return list(range(1, total + 1))
    pages = set()
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            pages.update(range(int(a), int(b) + 1))
        else:
            pages.add(int(part))
    return sorted(p for p in pages if 1 <= p <= total)


def total_pages(pdf):
    p = run(["pdfinfo", str(pdf)], timeout=30)
    if p.returncode != 0:
        raise RuntimeError(p.stderr or p.stdout)
    for line in p.stdout.splitlines():
        if line.startswith("Pages:"):
            return int(line.split(":", 1)[1].strip())
    raise RuntimeError("No page count from pdfinfo")


def choose_language(requested):
    if requested != "auto":
        return requested, []
    p = run(["tesseract", "--list-langs"], timeout=30)
    langs = [x.strip() for x in p.stdout.splitlines()[1:] if x.strip()]
    if "chi_sim" in langs and "eng" in langs:
        return "chi_sim+eng", langs
    if "eng" in langs:
        return "eng", langs
    return (langs[0] if langs else "eng"), langs


def tsv_lines(text, page, dpi):
    rows = csv.DictReader(io.StringIO(text), delimiter="\t")
    groups = {}
    for row in rows:
        try:
            if row.get("level") != "5" or not row.get("text", "").strip():
                continue
            conf = float(row.get("conf", "-1"))
            if conf < 0:
                continue
            key = (row["block_num"], row["par_num"], row["line_num"])
            groups.setdefault(key, []).append(row)
        except (ValueError, KeyError, TypeError):
            continue
    scale = 72.0 / dpi
    output = []
    for i, (_, words) in enumerate(sorted(groups.items()), 1):
        left = min(int(w["left"]) for w in words)
        top = min(int(w["top"]) for w in words)
        right = max(int(w["left"]) + int(w["width"]) for w in words)
        bottom = max(int(w["top"]) + int(w["height"]) for w in words)
        confs = [float(w["conf"]) for w in words]
        output.append({"evidence_id": f"p{page:04d}-ocr{i:03d}", "pdf_page": page,
                       "bbox": [left * scale, top * scale, right * scale, bottom * scale],
                       "coordinate_system": "PDF points; origin top-left",
                       "text": " ".join(w["text"].strip() for w in words),
                       "mean_confidence": sum(confs) / len(confs), "extraction": "tesseract-tsv"})
    return output


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--pages", default="all")
    ap.add_argument("--lang", default="auto")
    ap.add_argument("--dpi", type=int, default=200)
    args = ap.parse_args()
    pdf = Path(args.input).resolve()
    out = Path(args.outdir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / "ocr_report.json"
    if not shutil.which("tesseract"):
        report = {"status": "unavailable", "error": "tesseract executable not found",
                  "action": "Keep low/no-text pages unresolved; do not invent OCR text."}
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False))
        return 3
    for tool in ("pdftoppm", "pdfinfo"):
        if not shutil.which(tool):
            raise SystemExit(f"Missing required tool: {tool}")

    total = total_pages(pdf)
    pages = parse_pages(args.pages, total)
    lang, available = choose_language(args.lang)
    all_lines, page_results, errors = [], [], []
    for page in pages:
        prefix = out / f"page-{page:04d}"
        rendered = run(["pdftoppm", "-f", str(page), "-l", str(page), "-singlefile",
                        "-png", "-r", str(args.dpi), str(pdf), str(prefix)])
        image = prefix.with_suffix(".png")
        if rendered.returncode != 0 or not image.is_file():
            errors.append(f"page {page} render failed: {(rendered.stderr or rendered.stdout).strip()}")
            continue
        ocr = run(["tesseract", str(image), "stdout", "-l", lang, "--psm", "1", "tsv"])
        if ocr.returncode != 0:
            errors.append(f"page {page} OCR failed: {(ocr.stderr or ocr.stdout).strip()}")
            continue
        lines = tsv_lines(ocr.stdout, page, args.dpi)
        for line in lines:
            line["engine_language"] = lang
            line["dpi"] = args.dpi
            line["rendered_image"] = str(image)
        all_lines.extend(lines)
        page_results.append({"page": page, "lines": len(lines),
                             "low_confidence_lines": sum(l["mean_confidence"] < 70 for l in lines),
                             "rendered_image": str(image)})
    with (out / "ocr.jsonl").open("w", encoding="utf-8") as f:
        for line in all_lines:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    markdown = ["# OCR extraction — requires visual review", ""]
    for page in pages:
        markdown += [f"## PDF page {page}", ""]
        markdown += [l["text"] for l in all_lines if l["pdf_page"] == page]
        markdown.append("")
    (out / "document.md").write_text("\n".join(markdown), encoding="utf-8")
    report = {"status": "completed_with_errors" if errors else "completed",
              "created_at": datetime.now(timezone.utc).isoformat(), "source": str(pdf),
              "language": lang, "available_languages": available, "dpi": args.dpi,
              "pages": page_results, "line_count": len(all_lines), "errors": errors,
              "limitations": ["OCR confidence is not scientific correctness.",
                              "Inspect rendered images for reading order, formulas, tables and special characters.",
                              "Low-confidence lines must be marked uncertain; never silently correct them by guessing."]}
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "pages": len(page_results),
                      "line_count": len(all_lines), "errors": errors,
                      "report": str(report_path)}, ensure_ascii=False, indent=2))
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
