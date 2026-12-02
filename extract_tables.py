#!/usr/bin/env python3
"""Extract tables with page/bbox provenance and caption-guided crop detection.

Channels: (1) caption-guided horizontal-rule regions with text columns, then
(2) conventional fully ruled tables. Ordinary body text is never accepted as a
full-page text/table guess. Cross-page merging is deliberately left to review.
"""
import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

try:
    import pdfplumber
except ImportError:
    pdfplumber = None


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def clean(x):
    return None if x is None else str(x).replace("\r", "\n").strip()


def valid_cells(cells):
    rows, cols = len(cells), max((len(r) for r in cells), default=0)
    if rows < 2 or rows > 300 or cols < 2 or cols > 30:
        return False
    return sum(bool(clean(c)) for row in cells for c in row) >= max(4, cols * 2)


def expand_logical_rows(cells):
    """Expand aligned multiline cells into logical rows; preserve ambiguity."""
    output, expanded = [], False
    for row in cells:
        parts = [(c or "").split("\n") for c in row]
        counts = [len(p) for p in parts[1:] if any(x.strip() for x in p)]
        common = Counter(counts).most_common()
        target, support = common[0] if common else (1, 0)
        numeric_support = sum(sum(bool(re.search(r"\d", x)) for x in p) >= target for p in parts[1:])
        if target < 2 or support < 2 or numeric_support < 1:
            output.append(row)
            continue
        candidate, valid = [], True
        for i in range(target):
            logical = []
            for p in parts:
                if len(p) == target:
                    logical.append(p[i])
                elif len(p) == 1:
                    logical.append(p[0] if i == 0 else "")
                elif len(p) % target == 0:
                    size = len(p) // target
                    logical.append(" ".join(p[i * size:(i + 1) * size]))
                else:
                    valid = False
                    break
            if not valid:
                break
            candidate.append(logical)
        if valid:
            output.extend(candidate)
            expanded = True
        else:
            output.append(row)
    return output, expanded


def markdown(cells):
    width = max(len(r) for r in cells)
    rows = [list(r) + [None] * (width - len(r)) for r in cells]
    def fmt(row):
        return "| " + " | ".join((clean(c) or "").replace("|", "\\|").replace("\n", "<br>") for c in row) + " |"
    return "\n".join([fmt(rows[0]), "| " + " | ".join(["---"] * width) + " |", *[fmt(r) for r in rows[1:]]]) + "\n"


def table_caption(block):
    return bool(re.match(r"^(table|表)\s*\d+", block.get("text", "").strip(), re.I))


def caption_distance(cap, bbox):
    cb = cap["bbox"]
    if cb[3] < bbox[1]:
        return bbox[1] - cb[3], "caption_above"
    if cb[1] > bbox[3]:
        return cb[1] - bbox[3], "caption_below"
    return 0, "overlap"


def link_caption(captions, page_no, bbox):
    choices = []
    for cap in captions:
        if cap["page"] != page_no:
            continue
        distance, relation = caption_distance(cap, bbox)
        if distance <= 250:
            choices.append((distance, cap, relation))
    if not choices:
        return None, None
    distance, cap, relation = min(choices, key=lambda x: x[0])
    return {"evidence_id": cap["evidence_id"], "text": cap["text"], "bbox": cap["bbox"], "relation": relation}, None


def horizontal_lines(page):
    lines = []
    for obj in list(page.lines) + list(page.rects):
        x0, x1, top, bottom = float(obj["x0"]), float(obj["x1"]), float(obj["top"]), float(obj["bottom"])
        if abs(bottom - top) <= 1.5 and x1 - x0 >= 40:
            lines.append((x0, top, x1, bottom))
    return lines


def overlap(a0, a1, b0, b1):
    return max(0, min(a1, b1) - max(a0, b0)) / max(1, min(a1 - a0, b1 - b0))


def caption_region(page, cap, lines, all_captions):
    cb = cap["bbox"]
    candidates = []
    for line in lines:
        x0, top, x1, bottom = line
        if overlap(cb[0], cb[2], x0, x1) < 0.2:
            continue
        if bottom <= cb[1] + 2:
            distance, side = cb[1] - bottom, "caption_below"
        elif top >= cb[3] - 2:
            distance, side = top - cb[3], "caption_above"
        else:
            continue
        if distance <= 250:
            candidates.append((distance, line, side))
    if not candidates:
        return None, "no nearby horizontal rules"
    above = [x for x in candidates if x[2] == "caption_below"]
    below = [x for x in candidates if x[2] == "caption_above"]
    nearest_above = min(above, key=lambda x: x[0]) if above else None
    nearest_below = min(below, key=lambda x: x[0]) if below else None
    if nearest_above and nearest_below:
        # Prefer a table above its caption when the two sides are nearly tied.
        chosen = nearest_above if nearest_above[0] <= nearest_below[0] + 25 else nearest_below
    else:
        chosen = nearest_above or nearest_below
    distance, nearest, side = chosen
    if distance > 60:
        return None, "nearest horizontal rule is too far from caption"
    nx0, _, nx1, _ = nearest
    same_column_captions = [c for c in all_captions if c["evidence_id"] != cap["evidence_id"]
                            and overlap(cb[0], cb[2], c["bbox"][0], c["bbox"][2]) >= 0.2]
    lower = max((c["bbox"][3] for c in same_column_captions if c["bbox"][3] <= cb[1]), default=-1e9)
    upper = min((c["bbox"][1] for c in same_column_captions if c["bbox"][1] >= cb[3]), default=1e9)
    selected = [nearest]
    for _, line, candidate_side in candidates:
        if candidate_side != side:
            continue
        x0, top, x1, bottom = line
        if side == "caption_below" and top < lower - 2:
            continue
        if side == "caption_above" and bottom > upper + 2:
            continue
        if overlap(nx0, nx1, x0, x1) >= 0.4:
            selected.append(line)
    if len(selected) < 2:
        return None, "fewer than two compatible horizontal rules"
    bbox = [min(x[0] for x in selected), min(x[1] for x in selected),
            max(x[2] for x in selected), max(x[3] for x in selected)]
    if bbox[3] - bbox[1] < 8:
        return None, "caption-guided region is too thin"
    return bbox, side


def refine_explicit(page, bbox, table):
    """Use detected text columns and every horizontal rule, including header bands."""
    verticals = sorted({round(float(v), 3) for row in table.rows for cell in row.cells if cell for v in (cell[0], cell[2])})
    if len(verticals) < 3:
        return None
    crop = page.crop(tuple(bbox))
    horizontals = sorted({round(float(v), 3) for line in horizontal_lines(crop) for v in (line[1], line[3])})
    if len(horizontals) < 2:
        return None
    settings = {"vertical_strategy": "explicit", "horizontal_strategy": "explicit",
                "explicit_vertical_lines": verticals, "explicit_horizontal_lines": horizontals,
                "snap_tolerance": 3, "join_tolerance": 3, "intersection_tolerance": 4}
    try:
        found = crop.find_tables(table_settings=settings)
    except Exception:
        return None
    valid = [t for t in found if valid_cells(t.extract())]
    return max(valid, key=lambda t: len(t.extract()) * max(map(len, t.extract()))) if valid else None


def find_in_region(page, bbox):
    x0, y0, x1, y1 = bbox
    crop = page.crop((max(0, x0 - 0.5), max(0, y0 - 0.5), min(page.width, x1 + 0.5), min(page.height, y1 + 0.5)))
    settings = [
        ("caption-guided-text-lines", {"vertical_strategy": "text", "horizontal_strategy": "lines",
                                      "snap_tolerance": 3, "join_tolerance": 3, "intersection_tolerance": 4,
                                      "min_words_vertical": 2}),
        ("caption-guided-text-text", {"vertical_strategy": "text", "horizontal_strategy": "text",
                                      "snap_tolerance": 3, "join_tolerance": 3, "intersection_tolerance": 4,
                                      "min_words_vertical": 2, "min_words_horizontal": 1}),
    ]
    for name, setting in settings:
        try:
            found = crop.find_tables(table_settings=setting)
        except Exception:
            continue
        valid = [t for t in found if valid_cells(t.extract())]
        if valid:
            best = valid[0]
            refined = refine_explicit(page, bbox, best)
            if (refined is not None and len(refined.extract()) >= len(best.extract())
                    and max(map(len, refined.extract())) >= max(map(len, best.extract()))):
                return refined, name + "+explicit-bands"
            return best, name
    return None, None


def html_table(cells):
    rows = []
    for row in cells:
        rows.append("<tr>" + "".join("<td>" + (clean(c) or "").replace("&", "&amp;").replace("<", "&lt;") + "</td>" for c in row) + "</tr>")
    return "<table>\n" + "\n".join(rows) + "\n</table>\n"


def cell_records(cells, table=None, expanded=False):
    records = []
    for r, row in enumerate(cells, 1):
        for c, text in enumerate(row, 1):
            bbox = None
            source_row_band = None
            if table is not None and not expanded and r <= len(table.rows) and c <= len(table.rows[r - 1].cells):
                bbox = table.rows[r - 1].cells[c - 1]
                source_row_band = r
            records.append({"row_index": r, "column_index": c, "text": text, "bbox": list(bbox) if bbox else None,
                            "source_row_band": source_row_band, "rowspan": 1, "colspan": 1,
                            "span_status": "not_inferred_requires_visual_review"})
    return records


def fallback_coordinate_tables(structure, out):
    """Dependency-free caption/column fallback; conservative and review-required."""
    table_dir = out / "tables"
    records, warnings = [], []
    for page in structure.get("pages", []):
        pno = page["page"]
        excluded = {lid for b in page["blocks"] if b["kind"] in {"heading", "caption"} for lid in b["line_ids"]}
        captions = [b for b in page["blocks"] if table_caption(b)]
        for cap in captions:
            candidates = []
            for line in page["ordered_lines"]:
                if line["id"] in excluded:
                    continue
                distance = line["bbox"][1] - cap["bbox"][3]
                horizontal = overlap(cap["bbox"][0], cap["bbox"][2], line["bbox"][0], line["bbox"][2])
                same_region = horizontal >= 0.15 or cap["bbox"][0] - 20 <= line["bbox"][0] <= cap["bbox"][0] + 250
                if 0 <= distance <= 180 and same_region:
                    candidates.append(line)
            candidates = sorted(candidates, key=lambda x: x["bbox"][1])
            selected = []
            for line in candidates:
                if selected and line["bbox"][1] - selected[-1]["bbox"][3] > 35:
                    break
                selected.append(line)
            grouped = []
            for line in sorted(selected, key=lambda x: (x["bbox"][1], x["bbox"][0])):
                target = None
                for group in grouped:
                    a, b = group["bbox"], line["bbox"]
                    overlap_y = max(0, min(a[3], b[3]) - max(a[1], b[1]))
                    if overlap_y >= 0.5 * min(a[3] - a[1], b[3] - b[1]):
                        target = group
                        break
                if target is None:
                    grouped.append({**line, "words": list(line["words"])})
                else:
                    target["words"].extend(line["words"])
                    target["words"].sort(key=lambda w: w["bbox"][0])
                    target["text"] = " ".join(w["text"] for w in target["words"])
                    a, b = target["bbox"], line["bbox"]
                    target["bbox"] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
            selected = sorted(grouped, key=lambda x: x["bbox"][1])
            if len(selected) < 2 or not any(re.search(r"\d", x["text"]) for x in selected):
                warnings.append(f"{cap['evidence_id']}: coordinate fallback found insufficient table-like rows")
                continue
            gaps = []
            for line in selected:
                words = sorted(line["words"], key=lambda w: w["bbox"][0])
                for a, b in zip(words, words[1:]):
                    gap = b["bbox"][0] - a["bbox"][2]
                    if gap >= 12:
                        gaps.append((a["bbox"][2] + b["bbox"][0]) / 2)
            boundaries = []
            for value in sorted(gaps):
                if not boundaries or abs(value - boundaries[-1][-1]) > 15:
                    boundaries.append([value])
                else:
                    boundaries[-1].append(value)
            cuts = [sum(group) / len(group) for group in boundaries]
            if not cuts:
                warnings.append(f"{cap['evidence_id']}: no repeated column gaps; leave table unresolved")
                continue
            cells, provenance = [], []
            for line in selected:
                row, row_prov = [], []
                for col in range(len(cuts) + 1):
                    left = -1e9 if col == 0 else cuts[col - 1]
                    right = 1e9 if col == len(cuts) else cuts[col]
                    words = [w for w in line["words"] if left <= (w["bbox"][0] + w["bbox"][2]) / 2 < right]
                    text = " ".join(w["text"] for w in words).strip() or None
                    bbox = [min(w["bbox"][0] for w in words), min(w["bbox"][1] for w in words),
                            max(w["bbox"][2] for w in words), max(w["bbox"][3] for w in words)] if words else None
                    row.append(text)
                    row_prov.append({"bbox": bbox, "source_line_id": line["id"]})
                cells.append(row)
                provenance.append(row_prov)
            if not valid_cells(cells):
                warnings.append(f"{cap['evidence_id']}: fallback matrix failed validity")
                continue
            tid = f"p{pno:04d}-t{len(records) + 1:02d}"
            bbox = [min(x["bbox"][0] for x in selected), min(x["bbox"][1] for x in selected),
                    max(x["bbox"][2] for x in selected), max(x["bbox"][3] for x in selected)]
            rec = {"table_id": tid, "pdf_page": pno, "bbox": bbox, "coordinate_system": "PDF points; origin top-left",
                   "strategy": "poppler-coordinate-fallback", "rows": len(cells), "columns": max(map(len, cells)),
                   "cells": cells, "cell_records": [{"row_index": r + 1, "column_index": c + 1, "text": text,
                                                     **provenance[r][c], "rowspan": 1, "colspan": 1,
                                                     "span_status": "not_inferred_requires_visual_review"}
                                                    for r, row in enumerate(cells) for c, text in enumerate(row)],
                   "source_row_cell_bboxes": None, "caption": {"evidence_id": cap["evidence_id"], "text": cap["text"],
                                                                 "bbox": cap["bbox"], "relation": "caption_above"},
                   "logical_row_expansion": False, "continuation_group": None,
                   "markdown_file": f"tables/{tid}.md", "csv_file": f"tables/{tid}.csv", "html_file": f"tables/{tid}.html",
                   "review_required": True}
            records.append(rec)
            (table_dir / f"{tid}.md").write_text(markdown(cells), encoding="utf-8")
            (table_dir / f"{tid}.html").write_text(html_table(cells), encoding="utf-8")
            with (table_dir / f"{tid}.csv").open("w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerows(cells)
    return records, warnings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--structure", help="structure.json from parse_pdf.py, needed for caption-guided tables")
    args = ap.parse_args()
    pdf = Path(args.input).resolve()
    out = Path(args.outdir).resolve()
    table_dir = out / "tables"
    table_dir.mkdir(parents=True, exist_ok=True)
    captions = []
    if args.structure:
        structure = json.loads(Path(args.structure).read_text(encoding="utf-8"))
        captions = [b for p in structure.get("pages", []) for b in p.get("blocks", []) if table_caption(b)]

    records, warnings, accepted = [], [], []
    def accept(table, page_no, strategy, caption=None):
        source_cells = [[clean(c) for c in row] for row in table.extract()]
        cells, expanded = expand_logical_rows(source_cells)
        if not valid_cells(cells):
            return False
        bbox = [float(x) for x in table.bbox]
        for old in accepted:
            if old["page"] != page_no:
                continue
            ob = old["bbox"]
            inter = max(0, min(bbox[2], ob[2]) - max(bbox[0], ob[0])) * max(0, min(bbox[3], ob[3]) - max(bbox[1], ob[1]))
            if inter / max(1, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])) > 0.65:
                return False
        linked = caption or link_caption(captions, page_no, bbox)[0]
        ncols = max(len(r) for r in cells)
        ragged = [i + 1 for i, r in enumerate(cells) if len(r) != ncols]
        nulls = sum(c is None for row in cells for c in row)
        tid = f"p{page_no:04d}-t{sum(x['page'] == page_no for x in accepted) + 1:02d}"
        rec = {"table_id": tid, "pdf_page": page_no, "bbox": bbox,
               "coordinate_system": "PDF points; origin top-left", "strategy": strategy,
               "rows": len(cells), "columns": ncols, "cells": cells,
               "cell_records": cell_records(cells, table, expanded),
               "source_row_cell_bboxes": [list(r.cells) for r in table.rows], "caption": linked,
               "logical_row_expansion": expanded, "continuation_group": None,
               "markdown_file": f"tables/{tid}.md", "csv_file": f"tables/{tid}.csv", "html_file": f"tables/{tid}.html",
               "review_required": True}
        records.append(rec)
        accepted.append({"page": page_no, "bbox": bbox})
        (table_dir / f"{tid}.md").write_text(markdown(cells), encoding="utf-8")
        (table_dir / f"{tid}.html").write_text(html_table(cells), encoding="utf-8")
        with (table_dir / f"{tid}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(cells)
        if expanded:
            warnings.append(f"{tid}: expanded {len(source_cells)} ruled bands into {len(cells)} logical rows; review multiline cells visually")
        if ragged or nulls:
            warnings.append(f"{tid}: ragged_rows={ragged}, null_cells={nulls}; review merged cells visually")
        return True

    if pdfplumber is None:
        if not args.structure:
            raise SystemExit("pdfplumber is unavailable; coordinate fallback requires --structure from parse_pdf.py")
        structure = json.loads(Path(args.structure).read_text(encoding="utf-8"))
        records, warnings = fallback_coordinate_tables(structure, out)
        warnings.insert(0, "pdfplumber unavailable; used conservative Poppler coordinate fallback")
    else:
        with pdfplumber.open(str(pdf)) as doc:
            for pno, page in enumerate(doc.pages, 1):
                try:
                    grids = page.find_tables()
                except Exception as exc:
                    warnings.append(f"page {pno} ruled-table detection failed: {type(exc).__name__}: {exc}")
                    grids = []
                for table in grids:
                    accept(table, pno, "fully-ruled-grid")
                page_captions = [c for c in captions if c["page"] == pno]
                lines = horizontal_lines(page)
                for cap in page_captions:
                    bbox, info = caption_region(page, cap, lines, page_captions)
                    if bbox is None:
                        warnings.append(f"{cap['evidence_id']}: {info}; leave table unresolved or inspect manually")
                        continue
                    table, strategy = find_in_region(page, bbox)
                    if table is None:
                        warnings.append(f"{cap['evidence_id']}: no valid table in caption-guided region {bbox}")
                        continue
                    caplink = {"evidence_id": cap["evidence_id"], "text": cap["text"], "bbox": cap["bbox"], "relation": info}
                    accept(table, pno, strategy, caplink)

    resolved_captions = {r["caption"]["evidence_id"] for r in records if r.get("caption")}
    unresolved = [{"evidence_id": c["evidence_id"], "pdf_page": c["page"], "text": c["text"]}
                  for c in captions if c["evidence_id"] not in resolved_captions]
    payload = {"source": str(pdf), "source_sha256": sha256(pdf),
               "created_at": datetime.now(timezone.utc).isoformat(), "table_count": len(records),
               "engine": "pdfplumber" if pdfplumber is not None else "poppler-coordinate-fallback",
               "unresolved_table_captions": unresolved, "tables": records, "warnings": warnings,
               "limitations": ["Every extracted table requires rendered-page review; review_required is always true.",
                               "Caption-guided horizontal-rule extraction may not support borderless tables.",
                               "No automatic cross-page table merge is performed.",
                               "A missing table is reported as unresolved rather than inferred from body text."]}
    (out / "tables.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.structure:
        queue_path = Path(args.structure).resolve().parent / "review_queue.json"
        if queue_path.exists():
            queue = json.loads(queue_path.read_text(encoding="utf-8"))
            existing = {x.get("item_id") for x in queue}
            for table in records:
                if table["table_id"] not in existing:
                    queue.append({"item_id": table["table_id"], "type": "table_review", "pdf_page": table["pdf_page"],
                                  "status": "pending", "reason": "Verify matrix, spans, units and notes against rendered page."})
            for caption in unresolved:
                if caption["evidence_id"] not in existing:
                    queue.append({"item_id": caption["evidence_id"], "type": "table_caption_review", "pdf_page": caption["pdf_page"],
                                  "status": "pending", "reason": "Caption-like text has no accepted table; distinguish body reference from unresolved table."})
            queue_path.write_text(json.dumps(queue, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = {"source": str(pdf), "pdfplumber_version": pdfplumber.__version__ if pdfplumber is not None else None,
              "engine": payload["engine"], "unresolved_caption_count": len(unresolved),
              "table_count": len(records), "warnings": warnings,
              "tables": [{"table_id": r["table_id"], "page": r["pdf_page"], "rows": r["rows"],
                          "columns": r["columns"], "strategy": r["strategy"],
                          "caption": r["caption"]["text"] if r.get("caption") else None} for r in records]}
    (out / "table_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main())
