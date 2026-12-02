#!/usr/bin/env python3
"""Mechanical integrity checks for parsed PDF artifacts and optional tables/OCR."""
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def valid_bbox(b, width, height):
    return (isinstance(b, list) and len(b) == 4 and all(isinstance(x, (int, float)) for x in b)
            and -0.5 <= b[0] <= b[2] <= width + 0.5 and -0.5 <= b[1] <= b[3] <= height + 0.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parsed", required=True)
    ap.add_argument("--tables")
    ap.add_argument("--ocr")
    ap.add_argument("--report", required=True)
    args = ap.parse_args()
    parsed = Path(args.parsed).resolve()
    errors, warnings = [], []
    for name in ["document.md", "structure.json", "evidence.jsonl", "parse_report.json", "raw_lines.jsonl",
                 "marginalia.jsonl", "layout_elements.json", "front_matter.json", "sections.json", "formulas.json",
                 "figures.json", "content_inventory.json", "review_queue.json"]:
        if not (parsed / name).is_file():
            errors.append(f"missing parsed artifact: {name}")
    if errors:
        report = {"ok": False, "errors": errors, "warnings": warnings}
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2

    structure = load_json(parsed / "structure.json")
    evidence = [json.loads(line) for line in (parsed / "evidence.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    evidence_by_id = {e.get("evidence_id"): e for e in evidence}
    if len(evidence_by_id) != len(evidence):
        errors.append("duplicate evidence_id values in evidence.jsonl")
    block_ids, line_ids = set(), set()
    block_line_ids = []
    page_numbers = []
    low_pages = []
    for page in structure.get("pages", []):
        pno = page.get("page")
        page_numbers.append(pno)
        if sum(len(l.get("text", "")) for l in page.get("ordered_lines", [])) < 20:
            low_pages.append(pno)
        for line in page.get("ordered_lines", []):
            lid = line.get("id")
            if lid in line_ids:
                errors.append(f"duplicate line id {lid}")
            line_ids.add(lid)
            if not valid_bbox(line.get("bbox"), page.get("width", 0), page.get("height", 0)):
                errors.append(f"invalid line bbox: {lid}")
        zones = {}
        for line in page.get("ordered_lines", []):
            zones.setdefault(line.get("zone"), []).append(line.get("column"))
        for zone, cols in zones.items():
            if "left" in cols and "right" in cols:
                if cols.index("left") > len(cols) - 1 - cols[::-1].index("right"):
                    errors.append(f"page {pno} zone {zone}: right column appears before left column")
        for block in page.get("blocks", []):
            bid = block.get("evidence_id")
            if bid in block_ids:
                errors.append(f"duplicate block evidence_id {bid}")
            block_ids.add(bid)
            if not bid or bid not in evidence_by_id:
                errors.append(f"block missing evidence record: {bid}")
                continue
            ev = evidence_by_id[bid]
            if ev.get("pdf_page") != pno or ev.get("text") != block.get("text"):
                errors.append(f"evidence mismatch for {bid}")
            if not valid_bbox(block.get("bbox"), page.get("width", 0), page.get("height", 0)):
                errors.append(f"invalid block bbox: {bid}")
            block_line_ids.extend(block.get("line_ids", []))
            for lid in block.get("line_ids", []):
                if lid not in line_ids:
                    errors.append(f"{bid} references unknown line {lid}")
    dimensions = {p["page"]: (p.get("width", 0), p.get("height", 0)) for p in structure.get("pages", [])}
    for record in evidence:
        width, height = dimensions.get(record.get("pdf_page"), (0, 0))
        if not valid_bbox(record.get("bbox"), width, height):
            errors.append(f"invalid evidence bbox: {record.get('evidence_id')}")
    if page_numbers != list(range(1, len(page_numbers) + 1)):
        errors.append("PDF page numbers are not contiguous starting at 1")
    if len(block_line_ids) != len(set(block_line_ids)):
        errors.append("A source line is assigned to multiple content blocks")
    if set(block_line_ids) != line_ids:
        errors.append("Reading-order lines and block line coverage differ")
    raw = [json.loads(line) for line in (parsed / "raw_lines.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    raw_by_id = {r.get("line_id"): r for r in raw}
    if len(raw_by_id) != len(raw):
        errors.append("duplicate raw line_id values")
    removed = structure.get("removed_margins", [])
    conserved = set(line_ids) | {x.get("id") for x in removed}
    if conserved != set(raw_by_id):
        errors.append("Raw line conservation failed: every raw line must be kept or explicitly separated")
    marginalia = [json.loads(line) for line in (parsed / "marginalia.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if {x.get("id") for x in marginalia} != {x.get("id") for x in removed}:
        errors.append("marginalia.jsonl and removed_margins differ")
    for line in removed:
        original = raw_by_id.get(line.get("id"))
        if not original or original.get("text") != line.get("text"):
            errors.append(f"Separated margin text mismatch: {line.get('id')}")
    front = load_json(parsed / "front_matter.json")
    if not front.get("title") or not front["title"].get("evidence_id") in evidence_by_id:
        warnings.append("Front matter title candidate is absent or unlinked")
    sections = load_json(parsed / "sections.json")
    section_ids = set()
    for section in sections:
        sid = section.get("section_id")
        if sid in section_ids:
            errors.append(f"duplicate section_id {sid}")
        section_ids.add(sid)
        if section.get("heading_evidence_id") not in evidence_by_id:
            errors.append(f"{sid}: heading evidence missing")
        if section.get("parent_id") and section["parent_id"] not in section_ids:
            errors.append(f"{sid}: parent must precede child and exist")
        for eid in section.get("content_evidence_ids", []):
            if eid not in evidence_by_id:
                errors.append(f"{sid}: unknown content evidence {eid}")
    formulas = load_json(parsed / "formulas.json")
    for formula in formulas:
        if formula.get("evidence_id") not in evidence_by_id:
            errors.append(f"{formula.get('formula_id')}: evidence missing")
        if formula.get("latex") is not None:
            warnings.append(f"{formula.get('formula_id')}: LaTeX present; independent validation required")
        if formula.get("possible_glyph_loss") and formula.get("review_required", True):
            warnings.append(f"{formula.get('formula_id')}: possible glyph loss requires rendered-page review")
    figures = load_json(parsed / "figures.json")
    for figure in figures:
        if figure.get("caption_evidence_id") not in evidence_by_id:
            errors.append(f"{figure.get('figure_id')}: caption evidence missing")
        if figure.get("image_bbox") is None and figure.get("review_required", True):
            warnings.append(f"{figure.get('figure_id')}: caption-only/vector location unresolved")
    queue = load_json(parsed / "review_queue.json")
    queued = {x.get("item_id") for x in queue}
    for formula in formulas:
        if formula.get("formula_id") not in queued:
            errors.append(f"Formula absent from review queue: {formula.get('formula_id')}")
    for figure in figures:
        if figure.get("figure_id") not in queued:
            errors.append(f"Figure absent from review queue: {figure.get('figure_id')}")

    ocr_covered = set()
    if args.ocr:
        ocr_path = Path(args.ocr)
        if not (ocr_path / "ocr.jsonl").is_file():
            warnings.append("OCR directory has no ocr.jsonl; unavailable/failed OCR must remain an explicit limitation")
        else:
            for line in (ocr_path / "ocr.jsonl").read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    ocr_covered.add(rec.get("pdf_page"))
                    if not rec.get("evidence_id") or not valid_bbox(rec.get("bbox"), 10**9, 10**9):
                        errors.append("OCR record lacks evidence id or valid bbox")
    unresolved_low = [p for p in low_pages if p not in ocr_covered]
    if unresolved_low:
        warnings.append(f"low/no-text pages without OCR records: {unresolved_low}; final status cannot claim complete extraction")

    table_summary = None
    if args.tables:
        tp = Path(args.tables)
        data = load_json(tp / "tables.json")
        ids = set()
        for table in data.get("tables", []):
            tid = table.get("table_id")
            if tid in ids:
                errors.append(f"duplicate table id {tid}")
            ids.add(tid)
            if not valid_bbox(table.get("bbox"), 10**9, 10**9):
                errors.append(f"invalid table bbox {tid}")
            for key in ("markdown_file", "csv_file", "html_file"):
                if not (tp / table.get(key, "")).is_file():
                    errors.append(f"{tid} missing {key}")
            records = table.get("cell_records", [])
            expected = {(r, c) for r in range(1, table.get("rows", 0) + 1) for c in range(1, table.get("columns", 0) + 1)}
            if {(x.get("row_index"), x.get("column_index")) for x in records} != expected:
                errors.append(f"{tid}: cell_records do not cover the declared matrix")
            for cell in records:
                if cell.get("bbox") is not None and not valid_bbox(cell["bbox"], 10**9, 10**9):
                    errors.append(f"{tid}: invalid cell bbox")
            if table.get("review_required"):
                warnings.append(f"{tid} requires visual/merged-cell review")
        unresolved_tables = data.get("unresolved_table_captions", [])
        for caption in unresolved_tables:
            warnings.append(f"Unresolved table caption: {caption.get('evidence_id')} on PDF page {caption.get('pdf_page')}")
        table_summary = {"count": len(ids), "review_required": sum(bool(t.get("review_required")) for t in data.get("tables", [])),
                         "unresolved_captions": len(unresolved_tables)}

    report = {"ok": not errors, "created_at": datetime.now(timezone.utc).isoformat(),
              "pages": len(page_numbers), "lines": len(line_ids), "blocks": len(block_ids),
              "evidence_records": len(evidence), "raw_lines": len(raw), "conserved_raw_lines": len(conserved),
              "sections": len(sections), "formulas": len(formulas), "figures": len(figures),
              "review_queue_items": len(queue), "low_text_pages": low_pages,
              "ocr_covered_pages": sorted(x for x in ocr_covered if isinstance(x, int)),
              "unresolved_low_text_pages": unresolved_low, "tables": table_summary,
              "errors": errors, "warnings": warnings,
              "limitations": ["Passing these checks establishes structural integrity only, not semantic/scientific correctness.",
                              "All heuristic headings, columns, tables, equations and OCR text require rendered-page review for the task at hand."]}
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
