#!/usr/bin/env python3
"""Record actual rendered-page reviews without treating them as automated truth."""
import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from extract_tables import markdown, html_table


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parsed", required=True)
    ap.add_argument("--reviews", required=True, help="JSON with actual agent/human visual review records")
    ap.add_argument("--tables")
    ap.add_argument("--report", required=True)
    args = ap.parse_args()
    parsed = Path(args.parsed).resolve()
    payload = load(args.reviews)
    queue = load(parsed / "review_queue.json")
    queue_by_id = {x["item_id"]: x for x in queue}
    formulas = load(parsed / "formulas.json")
    figures = load(parsed / "figures.json")
    tables_payload = load(Path(args.tables) / "tables.json") if args.tables else None
    log, errors = [], []
    for review in payload.get("reviews", []):
        item_type, item_id = review.get("item_type"), review.get("item_id")
        preview = Path(review.get("preview", ""))
        if not preview.is_file() or preview.suffix.casefold() != ".png":
            errors.append(f"{item_id}: actual PNG preview is missing")
            continue
        if review.get("decision") not in {"confirmed", "corrected"} or not review.get("notes"):
            errors.append(f"{item_id}: decision and specific notes are required")
            continue
        if review.get("reviewer") not in {"agent_visual_review", "human_review"}:
            errors.append(f"{item_id}: reviewer must identify actual agent visual review or human review")
            continue
        if item_id not in queue_by_id:
            errors.append(f"{item_id}: absent from review queue")
            continue
        target = None
        if item_type == "formula":
            target = next((x for x in formulas if x["formula_id"] == item_id), None)
            if target and review["decision"] == "corrected":
                if not review.get("corrected_text"):
                    errors.append(f"{item_id}: corrected formula text missing")
                    continue
                target["reviewed_unicode_text"] = review["corrected_text"]
        elif item_type == "figure":
            target = next((x for x in figures if x["figure_id"] == item_id), None)
            if target and review.get("corrected_image_bbox"):
                target["image_bbox"] = review["corrected_image_bbox"]
                target["location_status"] = "visually_corrected_bbox"
        elif item_type == "table" and tables_payload is not None:
            target = next((x for x in tables_payload["tables"] if x["table_id"] == item_id), None)
            if target and review.get("corrected_cells"):
                cells = review["corrected_cells"]
                target["cells"] = cells
                target["rows"], target["columns"] = len(cells), max(map(len, cells))
                target["cell_records"] = [{"row_index": r + 1, "column_index": c + 1, "text": text, "bbox": None,
                                           "source_row_band": None, "rowspan": 1, "colspan": 1,
                                           "span_status": "visually_corrected_bbox_requires_recheck"}
                                          for r, row in enumerate(cells) for c, text in enumerate(row)]
                table_dir = Path(args.tables) / "tables"
                (table_dir / f"{item_id}.md").write_text(markdown(cells), encoding="utf-8")
                (table_dir / f"{item_id}.html").write_text(html_table(cells), encoding="utf-8")
                with (table_dir / f"{item_id}.csv").open("w", encoding="utf-8-sig", newline="") as f:
                    csv.writer(f).writerows(cells)
        elif item_type in {"footnote", "metadata", "table_caption"}:
            target = queue_by_id[item_id]
        if target is None:
            errors.append(f"{item_id}: target not found for type {item_type}")
            continue
        if isinstance(target, dict) and "review_required" in target:
            target["review_required"] = False
            target["review"] = review
        queue_by_id[item_id]["status"] = "reviewed"
        queue_by_id[item_id]["review"] = review
        log.append({"item_id": item_id, "item_type": item_type, "status": "reviewed", "decision": review["decision"]})
    save(parsed / "formulas.json", formulas)
    save(parsed / "figures.json", figures)
    save(parsed / "review_queue.json", queue)
    if tables_payload is not None:
        save(Path(args.tables) / "tables.json", tables_payload)
    report = {"created_at": datetime.now(timezone.utc).isoformat(), "ok": not errors,
              "reviewed": log, "pending_items": [x["item_id"] for x in queue if x.get("status") != "reviewed"],
              "errors": errors, "note": "This script records reviews; it cannot prove that a reviewer actually opened the PNG."}
    save(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
