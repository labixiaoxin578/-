#!/usr/bin/env python3
"""Merge cross-page table parts only from an explicit, evidence-reviewed plan."""
import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from extract_tables import markdown, html_table


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tables", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()
    source = Path(args.tables).resolve()
    payload = json.loads((source / "tables.json").read_text(encoding="utf-8"))
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    by_id = {t["table_id"]: t for t in payload["tables"]}
    out = Path(args.outdir).resolve()
    (out / "tables").mkdir(parents=True, exist_ok=True)
    errors, merged = [], []
    for group in plan.get("merge_groups", []):
        gid = group.get("group_id")
        parts = [by_id.get(x) for x in group.get("part_ids", [])]
        if not gid or len(parts) < 2 or any(x is None for x in parts):
            errors.append(f"{gid}: at least two valid part_ids required")
            continue
        pages = [x["pdf_page"] for x in parts]
        previews = [Path(x) for x in group.get("previews", [])]
        if not group.get("confirmed_same_table") or len(previews) != len(parts) or not all(x.is_file() for x in previews):
            errors.append(f"{gid}: explicit same-table confirmation and one real preview per part required")
            continue
        columns = {x["columns"] for x in parts}
        if len(columns) != 1:
            errors.append(f"{gid}: column counts differ; manual restructuring required")
            continue
        rows = []
        for i, part in enumerate(parts):
            part_rows = part["cells"]
            if i and group.get("remove_repeated_header") and part_rows and part_rows[0] == rows[0]:
                part_rows = part_rows[1:]
            rows.extend(part_rows)
        record = {"table_id": gid, "pdf_pages": pages, "part_table_ids": [x["table_id"] for x in parts],
                  "bbox_by_page": {str(x["pdf_page"]): x["bbox"] for x in parts}, "rows": len(rows),
                  "columns": parts[0]["columns"], "cells": rows, "strategy": "reviewed-cross-page-merge",
                  "review_required": True, "review_plan": group,
                  "markdown_file": f"tables/{gid}.md", "csv_file": f"tables/{gid}.csv", "html_file": f"tables/{gid}.html"}
        (out / "tables" / f"{gid}.md").write_text(markdown(rows), encoding="utf-8")
        (out / "tables" / f"{gid}.html").write_text(html_table(rows), encoding="utf-8")
        with (out / "tables" / f"{gid}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(rows)
        merged.append(record)
    result = {"created_at": datetime.now(timezone.utc).isoformat(), "ok": not errors,
              "merged_tables": merged, "errors": errors,
              "limitation": "Merged output remains review_required; source parts and page-specific bboxes are preserved."}
    (out / "merged_tables.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": not errors, "merged_count": len(merged), "errors": errors}, ensure_ascii=False, indent=2))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
