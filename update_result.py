#!/usr/bin/env python3
"""Refresh result.json only from saved validation and actual review reports."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output-dir", required=True)
    args = ap.parse_args()
    out = Path(args.output_dir).resolve()
    result = json.loads((out / "result.json").read_text(encoding="utf-8"))
    validation = json.loads((out / "validation_report.json").read_text(encoding="utf-8"))
    review = json.loads((out / "review_report.json").read_text(encoding="utf-8"))
    complete = validation.get("ok") and not validation.get("warnings") and review.get("ok") and not review.get("pending_items")
    result["status"] = "success" if complete else "partial"
    result["validation"] = validation
    result.setdefault("artifacts", {})["review_report"] = str(out / "review_report.json")
    result["uncertainties"] = [u for u in result.get("uncertainties", []) if u.get("type") != "review_required"]
    if not complete:
        result["uncertainties"].append({"type": "review_or_validation_incomplete", "pending_items": review.get("pending_items", []),
                                        "validation_warnings": validation.get("warnings", [])})
    result.setdefault("changes", []).append({"time": datetime.now(timezone.utc).isoformat(),
                                              "action": "refreshed result from validation and review reports"})
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"case_id": result.get("case_id"), "status": result["status"],
                      "validation_ok": validation.get("ok"), "pending_reviews": review.get("pending_items", [])}, ensure_ascii=False, indent=2))
    return 0 if complete else 2


if __name__ == "__main__":
    raise SystemExit(main())
