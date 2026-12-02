#!/usr/bin/env python3
"""Run the PDF structure pipeline and always save an honest result.json."""
import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def contract_defaults(contract):
    if isinstance(contract, dict):
        if "type" in contract and len(contract) <= 4:
            kind = contract.get("type")
            return {} if kind == "object" else [] if kind == "array" else "" if kind == "string" else None
        return {k: contract_defaults(v) for k, v in contract.items()}
    if isinstance(contract, list):
        return []
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--max-preview-pages", type=int, default=12)
    args = ap.parse_args()
    pdf, out, work = Path(args.input).resolve(), Path(args.outdir).resolve(), Path(args.work).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    case = load_json(args.case, {})
    case_id = case.get("case_id") or case.get("id") or "unknown-case"
    started = datetime.now(timezone.utc).isoformat()
    steps, uncertainties = [], []
    scripts = Path(__file__).resolve().parent

    def run_step(name, command):
        proc = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        log = work / f"{name}.log"
        log.write_text("STDOUT\n" + proc.stdout + "\nSTDERR\n" + proc.stderr, encoding="utf-8")
        record = {"name": name, "return_code": proc.returncode, "log": str(log)}
        steps.append(record)
        return proc.returncode

    parsed = out / "parsed"
    parse_code = run_step("parse", [sys.executable, str(scripts / "parse_pdf.py"), "--input", str(pdf),
                                    "--outdir", str(parsed), "--work", str(work / "parser")])
    tables = out / "table_extraction"
    ocr = out / "ocr"
    if parse_code == 0:
        report = load_json(parsed / "parse_report.json", {})
        if any(b.get("text", "").startswith(("Table ", "表")) for p in load_json(parsed / "structure.json", {}).get("pages", [])
               for b in p.get("blocks", [])):
            run_step("tables", [sys.executable, str(scripts / "extract_tables.py"), "--input", str(pdf),
                                "--structure", str(parsed / "structure.json"), "--outdir", str(tables)])
        low_pages = report.get("low_text_pages", [])
        if low_pages:
            pages = ",".join(map(str, low_pages))
            code = run_step("ocr", [sys.executable, str(scripts / "ocr_pages.py"), "--input", str(pdf),
                                    "--pages", pages, "--lang", "auto", "--outdir", str(ocr)])
            if code:
                uncertainties.append({"type": "ocr_unavailable_or_failed", "pdf_pages": low_pages,
                                      "status": "unresolved", "action": "Inspect rendered pages or install Tesseract language data."})
        preview_dir = out / "previews"
        preview_dir.mkdir(parents=True, exist_ok=True)
        selected = {1, report.get("page_count", 1), *low_pages}
        for filename in ("formulas.json", "figures.json"):
            for item in load_json(parsed / filename, []):
                if item.get("pdf_page"):
                    selected.add(item["pdf_page"])
        if tables.exists():
            for item in load_json(tables / "tables.json", {}).get("tables", []):
                selected.add(item["pdf_page"])
        rendered = []
        if shutil.which("pdftoppm"):
            for pno in sorted(selected)[:args.max_preview_pages]:
                target = preview_dir / f"page-{pno:04d}"
                code = run_step(f"render-p{pno}", ["pdftoppm", "-f", str(pno), "-l", str(pno), "-singlefile",
                                                    "-png", "-r", "140", str(pdf), str(target)])
                if code == 0 and target.with_suffix(".png").exists():
                    rendered.append(pno)
        else:
            uncertainties.append({"type": "renderer_unavailable", "status": "unresolved"})
        validation = out / "validation_report.json"
        command = [sys.executable, str(scripts / "validate_parse.py"), "--parsed", str(parsed), "--report", str(validation)]
        if (tables / "tables.json").exists():
            command += ["--tables", str(tables)]
        if (ocr / "ocr.jsonl").exists():
            command += ["--ocr", str(ocr)]
        run_step("validate", command)
    else:
        uncertainties.append({"type": "parse_failed", "status": "failed", "action": "Read parser log; no full text is available."})
    validation_data = load_json(out / "validation_report.json", {})
    review_queue = load_json(parsed / "review_queue.json", [])
    pending_review = [x for x in review_queue if x.get("status") != "reviewed"]
    completed = parse_code == 0 and validation_data.get("ok") and not validation_data.get("unresolved_low_text_pages")
    # Mechanical completion is not scientific/visual completion.
    status = "partial" if completed and pending_review else "success" if completed else "partial" if parsed.exists() else "failed"
    artifacts = {}
    for key, path in [("document", parsed / "document.md"), ("structure", parsed / "structure.json"),
                      ("evidence", parsed / "evidence.jsonl"), ("validation", out / "validation_report.json"),
                      ("review_queue", parsed / "review_queue.json")]:
        if path.exists():
            artifacts[key] = str(path)
    result = contract_defaults(case.get("output_contract", {}))
    if not isinstance(result, dict):
        result = {}
    result.update({"case_id": case_id, "status": status, "artifacts": artifacts,
                   "sources": [{"path": str(pdf), "sha256": load_json(parsed / "parse_report.json", {}).get("source_sha256")}],
                   "uncertainties": uncertainties + [{"type": "review_required", "items": len(pending_review),
                                                       "note": "Generated files do not replace rendered-page review."}],
                   "changes": [], "validation": validation_data})
    result["pipeline"] = {"started_at": started, "completed_at": datetime.now(timezone.utc).isoformat(), "steps": steps}
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {"case_id": case_id, "status": status, "parse_return_code": parse_code,
               "validation_ok": validation_data.get("ok"), "review_queue_count": len(pending_review),
               "result": str(out / "result.json")}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if parse_code == 0 and validation_data.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
