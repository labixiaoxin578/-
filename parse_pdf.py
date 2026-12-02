#!/usr/bin/env python3
"""Coordinate-aware born-digital PDF extraction with page/bbox evidence.

Core dependency is Poppler (pdftotext/pdfinfo). The algorithm handles repeated
headers/footers and one- or two-column reading order. It does not claim semantic
OCR, perfect table extraction, or mathematical formula understanding.
"""
import argparse
import hashlib
import json
import math
import re
import statistics
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

NS = "{http://www.w3.org/1999/xhtml}"
HEADING_WORDS = {
    "abstract": 1, "summary": 1, "introduction": 1, "background": 1,
    "methods": 1, "method": 1, "methodology": 1, "experiments": 1,
    "results": 1, "discussion": 1, "conclusion": 1, "conclusions": 1,
    "limitations": 1, "references": 1, "acknowledgments": 1,
    "acknowledgements": 1, "appendix": 1, "摘要": 1, "引言": 1,
    "方法": 1, "实验": 1, "结果": 1, "讨论": 1, "结论": 1, "参考文献": 1,
}
CAPTION_RE = re.compile(r"^(fig(?:ure)?\.?|table|图|表)\s*([A-Za-z]?\d+[A-Za-z]?)\s*(?:[:.．]\s*|$)", re.I)
NUMBERED_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)*)[.、]?\s+(\S.*)$")
PAGE_NUMBER_RE = re.compile(r"^(?:page\s*)?\d+(?:\s*(?:of|/)\s*\d+)?$", re.I)
EQUATION_RE = re.compile(r"(?:\(\d+(?:\.\d+)*\)\s*$|[α-ωΑ-Ω∑∫√≈≤≥±×÷≠∈∞]|\w\s*=\s*\w)")


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, timeout=180):
    p = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)
    return p


def text_key(text):
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", text.strip().lower()))


def merge_collinear(lines):
    """Merge adjacent same-baseline fragments without crossing wide gutters."""
    remaining = sorted(lines, key=lambda l: (l["bbox"][1], l["bbox"][0]))
    merged = []
    while remaining:
        base = remaining.pop(0)
        changed = True
        while changed:
            changed = False
            for other in list(remaining):
                a, b = base["bbox"], other["bbox"]
                ah, bh = a[3] - a[1], b[3] - b[1]
                overlap_y = max(0, min(a[3], b[3]) - max(a[1], b[1]))
                if overlap_y < 0.7 * min(ah, bh):
                    continue
                gap = b[0] - a[2] if b[0] >= a[0] else a[0] - b[2]
                if -2 <= gap <= max(14, 1.2 * min(ah, bh)):
                    left, right = (base, other) if b[0] >= a[0] else (other, base)
                    words = sorted(left["words"] + right["words"], key=lambda w: w["bbox"][0])
                    base = {"id": left["id"], "text": " ".join(w["text"] for w in words).strip(),
                            "bbox": [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])],
                            "words": words, "page": base["page"],
                            "source_line_ids": left.get("source_line_ids", [left["id"]]) + right.get("source_line_ids", [right["id"]])}
                    remaining.remove(other)
                    changed = True
                    break
        merged.append(base)
    return merged


def parse_bbox(path):
    tree = ET.parse(path)
    pages = []
    for pno, elem in enumerate(tree.getroot().iter(NS + "page"), 1):
        width, height = float(elem.attrib["width"]), float(elem.attrib["height"])
        lines = []
        for lno, line in enumerate(elem.iter(NS + "line"), 1):
            words = []
            for word in line.iter(NS + "word"):
                words.append({
                    "text": word.text or "",
                    "bbox": [float(word.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")],
                })
            if not words:
                continue
            text = " ".join(w["text"] for w in words).strip()
            if not text:
                continue
            bbox = [float(line.attrib[k]) for k in ("xMin", "yMin", "xMax", "yMax")]
            lines.append({"id": f"p{pno:04d}-l{lno:04d}", "text": text, "bbox": bbox,
                          "words": words, "page": pno})
        pages.append({"page": pno, "width": width, "height": height, "lines": merge_collinear(lines)})
    return pages


def mark_repeated_margins(pages):
    counts = {}
    locations = {}
    for page in pages:
        seen = set()
        for line in page["lines"]:
            y0, y1 = line["bbox"][1], line["bbox"][3]
            loc = "top" if y1 <= page["height"] * 0.12 else ("bottom" if y0 >= page["height"] * 0.88 else None)
            if not loc:
                continue
            key = text_key(line["text"])
            if key and key not in seen:
                counts[key] = counts.get(key, 0) + 1
                locations.setdefault(key, set()).add(loc)
                seen.add(key)
    threshold = max(2, math.ceil(len(pages) * 0.4)) if len(pages) > 1 else 999
    removed = []
    for page in pages:
        kept = []
        for line in page["lines"]:
            y0, y1 = line["bbox"][1], line["bbox"][3]
            marginal = y1 <= page["height"] * 0.12 or y0 >= page["height"] * 0.88
            key = text_key(line["text"])
            repeated = marginal and counts.get(key, 0) >= threshold
            page_number = marginal and bool(PAGE_NUMBER_RE.match(line["text"].strip()))
            x0, x1 = line["bbox"][0], line["bbox"][2]
            line_w, line_h = x1 - x0, y1 - y0
            side_note = line_h > 100 and line_w < page["width"] * 0.08 and (x1 < page["width"] * 0.2 or x0 > page["width"] * 0.8)
            if repeated or page_number or side_note:
                reason = "side_note" if side_note else ("repeated_margin" if repeated else "page_number")
                removed.append({**line, "removal_reason": reason})
                line["removed"] = True
            else:
                line["removed"] = False
                kept.append(line)
        page["kept_lines"] = kept
    return removed


def choose_split(lines, width):
    candidates = []
    for pct in range(35, 66, 5):
        split = width * pct / 100
        left = right = cross = 0
        for line in lines:
            x0, x1 = line["bbox"][0], line["bbox"][2]
            if x1 <= split + 6:
                left += 1
            elif x0 >= split - 6:
                right += 1
            else:
                cross += 1
        balance = min(left, right)
        candidates.append((cross, -balance, abs(split - width / 2), split, left, right))
    best = min(candidates)
    cross, neg_balance, _, split, left, right = best
    total = max(1, len(lines))
    is_two = left >= 2 and right >= 2 and cross / total <= 0.35 and -neg_balance >= 2
    return split, is_two, {"left_lines": left, "right_lines": right, "crossing_lines": cross}


def order_page(page):
    lines = [dict(x) for x in page["kept_lines"]]
    if not lines:
        return [], {"layout": "empty"}
    split, is_two, stats = choose_split(lines, page["width"])
    if not is_two:
        for line in sorted(lines, key=lambda x: (x["bbox"][1], x["bbox"][0])):
            line["column"] = "full"
            line["zone"] = 0
        return sorted(lines, key=lambda x: (x["bbox"][1], x["bbox"][0])), {"layout": "single", **stats}

    for line in lines:
        x0, x1 = line["bbox"][0], line["bbox"][2]
        line["_span"] = x0 < split - 6 and x1 > split + 6
        line["column"] = "span" if line["_span"] else ("left" if x1 <= split + 6 else ("right" if x0 >= split - 6 else "span"))
    spans = sorted((x for x in lines if x["_span"]), key=lambda x: x["bbox"][1])
    ordered = []
    remaining = sorted((x for x in lines if not x["_span"]), key=lambda x: (x["bbox"][1], x["bbox"][0]))
    zone = 0
    for span in spans:
        before = [x for x in remaining if x["bbox"][1] < span["bbox"][1] - 1]
        remaining = [x for x in remaining if x["bbox"][1] >= span["bbox"][1] - 1]
        for col in ("left", "right"):
            group = [x for x in before if x["column"] == col]
            for line in group:
                line["zone"] = zone
                ordered.append(line)
        span["zone"] = zone
        ordered.append(span)
        zone += 1
    for col in ("left", "right"):
        for line in [x for x in remaining if x["column"] == col]:
            line["zone"] = zone
            ordered.append(line)
    for i, line in enumerate(ordered, 1):
        line["reading_order"] = i
        line.pop("_span", None)
    return ordered, {"layout": "two-column", "split_x": split, **stats}


def heading_info(text, median_height):
    stripped = text.strip()
    m = NUMBERED_HEADING_RE.match(stripped)
    if m and len(stripped) <= 140 and re.search(r"[A-Za-z\u4e00-\u9fff]", m.group(2)):
        first_number = int(m.group(1).split(".")[0])
        heading_body = m.group(2).strip()
        if (1 <= first_number <= 50 and re.match(r"^[A-Z\u4e00-\u9fff]", heading_body)
                and not heading_body.rstrip().endswith((".", "!", "?", "。", "！", "？"))):
            return m.group(1).count(".") + 1
    appendix = re.match(r"^([A-Z](?:\.\d+)*)\s+(\S.*)$", stripped)
    if (appendix and len(stripped) <= 140
            and re.search(r"appendix|additional|ablation|effect|implementation|details|supplement", stripped, re.I)):
        return appendix.group(1).count(".") + 1
    normalized = stripped.lower().strip(":.． ")
    if normalized in HEADING_WORDS:
        return HEADING_WORDS[normalized]
    return None


def make_blocks(page, ordered, in_references=False):
    heights = [l["bbox"][3] - l["bbox"][1] for l in ordered]
    med = statistics.median(heights) if heights else 9
    blocks = []
    current = None
    for line in ordered:
        text = line["text"]
        level = heading_info(text, med)
        if in_references and level:
            if re.match(r"^\d{4}[a-z]?[.、]?\s+", text, re.I):
                level = None
            elif re.match(r"^[A-Z](?:\.\d+)*\s+", text) and not re.search(r"appendix|additional|ablation|effect|implementation|details|supplement", text, re.I):
                level = None
        caption = bool(CAPTION_RE.match(text))
        equation = bool(EQUATION_RE.search(text))
        if level and "reference" in text.lower() or text.strip() == "参考文献":
            in_references = True
        elif level:
            in_references = False
        footnote = (not in_references and bool(re.match(r"^(?:[*†‡§]\s*|\d+(?:[.)]\s*|(?=[A-Z])))\S+", text))
                    and line["bbox"][1] > page["height"] * 0.72)
        kind = "heading" if level else ("caption" if caption else ("footnote_candidate" if footnote else ("reference" if in_references else ("equation" if equation else "body"))))
        number_only = bool(re.fullmatch(r"\(\d+(?:\.\d+)*\)", text.strip()))
        merge_equation_number = False
        if number_only and current and current["kind"] in {"body", "equation"}:
            a, b = current["bbox"], line["bbox"]
            overlap_y = max(0, min(a[3], b[3]) - max(a[1], b[1]))
            if overlap_y >= 0.5 * min(a[3] - a[1], b[3] - b[1]):
                kind = "equation"
                current["kind"] = "equation"
                merge_equation_number = True
        new = False if merge_equation_number else (current is None or kind != "body" or current["kind"] != "body")
        if current:
            gap = line["bbox"][1] - current["bbox"][3]
            same_region = line["column"] == current["column"] and line["zone"] == current["zone"]
            if (current["kind"] == "caption" and kind == "body" and same_region and len(current["lines"]) < 6
                    and not re.match(r"^(?:table|表)", current["lines"][0]["text"], re.I) and gap <= max(8, med * 1.4)):
                new = False
            if not new and (not same_region or gap > max(8, med * 1.4)):
                new = True
        if new:
            current = {"page": page["page"], "kind": kind, "level": level, "lines": [],
                       "column": line["column"], "zone": line["zone"], "bbox": list(line["bbox"])}
            blocks.append(current)
        current["lines"].append(line)
        b = current["bbox"]
        lb = line["bbox"]
        current["bbox"] = [min(b[0], lb[0]), min(b[1], lb[1]), max(b[2], lb[2]), max(b[3], lb[3])]
        if equation and kind == "body":
            current.setdefault("contains_equation", True)
    for i, block in enumerate(blocks, 1):
        block["evidence_id"] = f"p{page['page']:04d}-b{i:03d}"
        block["text"] = "\n".join(l["text"] for l in block["lines"])
        block["line_ids"] = [l["id"] for l in block["lines"]]
    return blocks, in_references


def extract_layout_elements(pdf, work, pdf_pages):
    """Use Poppler XML as an independent font/image channel; never infer vector bbox."""
    output = work / "layout.xml"
    result = run(["pdftohtml", "-xml", "-hidden", "-noframes", "-nodrm", "-q", str(pdf), str(output)])
    if result.returncode != 0 or not output.is_file():
        return {"status": "unavailable", "error": (result.stderr or result.stdout).strip(), "pages": []}
    try:
        root = ET.parse(output).getroot()
        fonts = {f.attrib.get("id"): {"size": float(f.attrib.get("size", 0)), "family": f.attrib.get("family", ""),
                                      "color": f.attrib.get("color", "")} for f in root.iter("fontspec")}
        pages = []
        for page in root.iter("page"):
            pno = int(page.attrib["number"])
            xml_width, xml_height = float(page.attrib["width"]), float(page.attrib["height"])
            target = pdf_pages[pno - 1]
            sx, sy = target["width"] / xml_width, target["height"] / xml_height
            texts = []
            for elem in page.iter("text"):
                text = "".join(elem.itertext()).strip()
                if text:
                    item = {"text": text, "bbox": [float(elem.attrib["left"]) * sx, float(elem.attrib["top"]) * sy,
                                                        (float(elem.attrib["left"]) + float(elem.attrib["width"])) * sx,
                                                        (float(elem.attrib["top"]) + float(elem.attrib["height"])) * sy],
                            "font_id": elem.attrib.get("font")}
                    item["font"] = {**fonts.get(item["font_id"], {})}
                    if item["font"].get("size"):
                        item["font"]["size"] *= sy
                    texts.append(item)
            images = [{"bbox": [float(e.attrib["left"]) * sx, float(e.attrib["top"]) * sy,
                                     (float(e.attrib["left"]) + float(e.attrib["width"])) * sx,
                                     (float(e.attrib["top"]) + float(e.attrib["height"])) * sy],
                       "source_object": e.attrib.get("src", "")} for e in page.iter("image")]
            pages.append({"page": pno, "width": target["width"], "height": target["height"],
                          "texts": texts, "images": images})
        return {"status": "available", "pages": pages}
    except Exception as exc:
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}", "pages": []}


def build_front_matter(pages, layout):
    first_blocks = pages[0]["blocks"] if pages else []
    abstract_heading = next((b for b in first_blocks if b["kind"] == "heading" and b["text"].strip().lower().strip(":.． ") in {"abstract", "摘要"}), None)
    first_heading = next((b for b in first_blocks if b["kind"] == "heading" and b["text"].strip().lower().strip(":.． ") not in {"abstract", "摘要"}), None)
    boundary = abstract_heading or first_heading
    pre = [b for b in first_blocks if not boundary or b["bbox"][1] < boundary["bbox"][1]]
    title = max(pre, key=lambda b: (b["bbox"][2] - b["bbox"][0]) * max(1, b["bbox"][3] - b["bbox"][1]), default=None)
    title_bottom = title["bbox"][3] if title else 0
    remaining = [b for b in pre if not title or b["evidence_id"] != title["evidence_id"]]
    authors = [b for b in remaining if b["bbox"][1] < (boundary["bbox"][1] if boundary else 250)
               and not re.search(r"university|institute|college|laboratory|google|deepmind|microsoft|openai|research|corp|inc|ltd|@|大学|学院|研究院", b["text"], re.I)]
    affiliations = [b for b in remaining if re.search(r"university|institute|college|laboratory|google|deepmind|microsoft|openai|research|corp|inc|ltd|@|大学|学院|研究院", b["text"], re.I)]
    abstract_blocks = []
    if abstract_heading:
        next_level = next((b for b in first_blocks if b["kind"] == "heading" and b["bbox"][1] > abstract_heading["bbox"][1]
                           and b["text"].strip().lower().strip(":.． ") not in {"abstract", "摘要"}), None)
        abstract_blocks = [b for b in first_blocks if b["bbox"][1] > abstract_heading["bbox"][1]
                           and (not next_level or b["bbox"][1] < next_level["bbox"][1])]
    def ref(block):
        if not block:
            return None
        record = {"text": block["text"], "evidence_id": block["evidence_id"],
                  "pdf_page": block["page"], "bbox": block["bbox"]}
        if block.get("evidence_ids"):
            record["evidence_ids"] = block["evidence_ids"]
        return record
    font_candidates = []
    if layout.get("status") == "available" and layout.get("pages"):
        page_layout = layout["pages"][0]
        texts = [t for t in page_layout["texts"] if t["bbox"][2] - t["bbox"][0] > 30
                 and t["bbox"][3] - t["bbox"][1] < 80 and t["bbox"][1] < page_layout["height"] * 0.5
                 and not re.match(r"^arxiv:", t["text"], re.I)]
        max_size = max((t.get("font", {}).get("size", 0) for t in texts), default=0)
        font_candidates = [{"text": t["text"], "bbox": t["bbox"], "font_size": t.get("font", {}).get("size")}
                           for t in texts if max_size and t.get("font", {}).get("size", 0) >= max_size - 0.1]
    if font_candidates:
        matched = [b for b in pre if any(re.sub(r"\s+", " ", b["text"].strip()).casefold() ==
                                         re.sub(r"\s+", " ", c["text"].strip()).casefold() for c in font_candidates)]
        if matched:
            matched.sort(key=lambda b: b["bbox"][1])
            title = {"text": " ".join(b["text"] for b in matched), "evidence_id": matched[0]["evidence_id"],
                     "evidence_ids": [b["evidence_id"] for b in matched], "page": 1,
                     "bbox": [min(b["bbox"][0] for b in matched), min(b["bbox"][1] for b in matched),
                              max(b["bbox"][2] for b in matched), max(b["bbox"][3] for b in matched)]}
            title_ids = {b["evidence_id"] for b in matched}
            remaining = [b for b in pre if b["evidence_id"] not in title_ids]
            affiliation_pattern = r"university|institute|college|laboratory|google|deepmind|microsoft|openai|research|corp|inc|ltd|@|大学|学院|研究院"
            authors = [b for b in remaining if b["bbox"][1] < (boundary["bbox"][1] if boundary else 250)
                       and not re.search(affiliation_pattern, b["text"], re.I)]
            affiliations = [b for b in remaining if re.search(affiliation_pattern, b["text"], re.I)]
    return {"status": "candidates_require_visual_review", "title": ref(title),
            "authors": [ref(x) for x in authors], "affiliations": [ref(x) for x in affiliations],
            "abstract_heading": ref(abstract_heading), "abstract_blocks": [ref(x) for x in abstract_blocks],
            "largest_font_text_candidates": font_candidates,
            "limitation": "Title/author/affiliation separation is heuristic; inspect page 1 before treating fields as canonical metadata."}


def build_sections(pages):
    headings = [(p["page"], b) for p in pages for b in p["blocks"] if b["kind"] == "heading"]
    sections, stack = [], []
    for index, (pno, block) in enumerate(headings, 1):
        level = block.get("level") or 1
        while stack and stack[-1]["level"] >= level:
            stack.pop()
        section = {"section_id": f"S{index:03d}", "title": block["text"], "level": level,
                   "parent_id": stack[-1]["section_id"] if stack else None,
                   "heading_evidence_id": block["evidence_id"], "start_pdf_page": pno, "order": index,
                   "content_evidence_ids": []}
        sections.append(section)
        stack.append(section)
    for page in pages:
        for block in page["blocks"]:
            if block["kind"] == "heading":
                continue
            candidates = [s for s in sections if s["start_pdf_page"] < page["page"] or
                          (s["start_pdf_page"] == page["page"] and s["heading_evidence_id"] < block["evidence_id"])]
            if candidates:
                candidates[-1]["content_evidence_ids"].append(block["evidence_id"])
    return sections


def build_formulas(pages):
    records = []
    for page in pages:
        lines = {l["id"]: l for l in page["ordered_lines"]}
        for block in page["blocks"]:
            if block["kind"] != "equation" and not block.get("contains_equation"):
                continue
            if block["kind"] != "equation":
                continue
            number = re.search(r"\((\d+(?:\.\d+)*)\)\s*$", block["text"])
            words = [w for lid in block["line_ids"] for w in lines[lid]["words"]]
            heights = [w["bbox"][3] - w["bbox"][1] for w in words]
            med = statistics.median(heights) if heights else 0
            scripts = [{"text": w["text"], "bbox": w["bbox"]} for w in words if med and w["bbox"][3] - w["bbox"][1] < 0.85 * med]
            special = sorted({c for c in block["text"] if ord(c) > 127 or c in "∑∫√≈≤≥±×÷≠∈∞"})
            records.append({"formula_id": f"p{page['page']:04d}-eq{sum(r['pdf_page'] == page['page'] for r in records) + 1:02d}",
                            "pdf_page": page["page"], "evidence_id": block["evidence_id"], "bbox": block["bbox"],
                            "raw_unicode_text": block["text"], "equation_number": number.group(1) if number else None,
                            "special_characters": special, "subscript_superscript_candidates": scripts,
                            "possible_glyph_loss": not bool(re.search(r"[A-Za-z\u0370-\u03ff]", block["text"])),
                            "latex": None, "structure_status": "raw_unicode_only", "review_required": True})
    return records


def build_figures(pages, layout):
    layout_pages = {p["page"]: p for p in layout.get("pages", [])}
    records = []
    for page in pages:
        images = layout_pages.get(page["page"], {}).get("images", [])
        for block in page["blocks"]:
            match = re.match(r"^(?:fig(?:ure)?\.?|图)\s*([A-Za-z]?\d+[A-Za-z]?)", block["text"], re.I)
            if block["kind"] != "caption" or not match:
                continue
            candidates = []
            for image in images:
                distance = block["bbox"][1] - image["bbox"][3]
                if -5 <= distance <= 400:
                    candidates.append((abs(distance), image))
            image = min(candidates, key=lambda x: x[0])[1] if candidates else None
            records.append({"figure_id": f"p{page['page']:04d}-fig{sum(r['pdf_page'] == page['page'] for r in records) + 1:02d}",
                            "label": match.group(1), "pdf_page": page["page"], "caption_evidence_id": block["evidence_id"],
                            "caption_bbox": block["bbox"], "image_bbox": image["bbox"] if image else None,
                            "location_status": "image_bbox_observed" if image else "caption_only_vector_or_unresolved",
                            "review_required": True})
    return records


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--work", required=True)
    args = ap.parse_args()
    pdf = Path(args.input).resolve()
    out = Path(args.outdir).resolve()
    work = Path(args.work).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    if not pdf.is_file():
        raise SystemExit(f"PDF not found: {pdf}")
    for tool in ("pdftotext", "pdfinfo"):
        if not subprocess.run(["bash", "-lc", f"command -v {tool}"], capture_output=True).returncode == 0:
            raise SystemExit(f"Required Poppler tool missing: {tool}")

    info = run(["pdfinfo", str(pdf)])
    if info.returncode != 0:
        raise SystemExit("pdfinfo failed: " + (info.stderr or info.stdout).strip())
    bbox_path = work / "raw_bbox.xhtml"
    extracted = run(["pdftotext", "-bbox-layout", "-enc", "UTF-8", str(pdf), str(bbox_path)])
    if extracted.returncode != 0 or not bbox_path.is_file():
        raise SystemExit("pdftotext -bbox-layout failed: " + (extracted.stderr or extracted.stdout).strip())
    try:
        pages = parse_bbox(bbox_path)
    except Exception as exc:
        raise SystemExit(f"Cannot parse Poppler bbox XML: {type(exc).__name__}: {exc}")

    layout_elements = extract_layout_elements(pdf, work, pages)
    removed = mark_repeated_margins(pages)
    with (out / "raw_lines.jsonl").open("w", encoding="utf-8") as rawf:
        for page in pages:
            for line in page["lines"]:
                rawf.write(json.dumps({"line_id": line["id"], "pdf_page": page["page"], "text": line["text"],
                                       "bbox": line["bbox"], "separated_as_margin": line.get("removed", False)},
                                      ensure_ascii=False) + "\n")
    all_blocks, page_reports = [], []
    markdown = [f"# Extracted document", "", "Source SHA-256: `" + sha256(pdf) + "`", ""]
    evidence_path = out / "evidence.jsonl"
    in_references = False
    with evidence_path.open("w", encoding="utf-8") as evf:
        for page in pages:
            ordered, layout = order_page(page)
            blocks, in_references = make_blocks(page, ordered, in_references)
            page["ordered_lines"] = ordered
            page["blocks"] = blocks
            page["layout"] = layout
            all_blocks.extend(blocks)
            low_text = sum(len(l["text"]) for l in page["kept_lines"]) < 20
            page_reports.append({"page": page["page"], "layout": layout["layout"],
                                 "lines": len(ordered), "blocks": len(blocks), "low_text": low_text})
            markdown += [f"## PDF page {page['page']}", ""]
            if low_text:
                markdown += ["> Low/no text layer: use OCR fallback and mark uncertainty; do not invent text.", ""]
            for block in blocks:
                ev = {"evidence_id": block["evidence_id"], "pdf_page": page["page"],
                      "bbox": block["bbox"], "kind": block["kind"], "text": block["text"],
                      "line_ids": block["line_ids"], "extraction": "poppler-bbox-layout"}
                evf.write(json.dumps(ev, ensure_ascii=False) + "\n")
                markdown += [f"<!-- {block['evidence_id']} | bbox={block['bbox']} | {block['kind']} -->",
                             block["text"], ""]
            page["lines"] = page["kept_lines"]
            page.pop("kept_lines", None)
    (out / "document.md").write_text("\n".join(markdown), encoding="utf-8")

    structure = {"source": str(pdf), "source_sha256": sha256(pdf),
                 "coordinate_system": "PDF points; origin top-left; [xMin,yMin,xMax,yMax]",
                 "pages": pages, "removed_margins": removed}
    (out / "structure.json").write_text(json.dumps(structure, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "layout_elements.json").write_text(json.dumps(layout_elements, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "marginalia.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in removed), encoding="utf-8")
    front_matter = build_front_matter(pages, layout_elements)
    sections = build_sections(pages)
    formulas = build_formulas(pages)
    figures = build_figures(pages, layout_elements)
    for name, payload in [("front_matter.json", front_matter), ("sections.json", sections),
                          ("formulas.json", formulas), ("figures.json", figures)]:
        (out / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    low_pages = [p["page"] for p in page_reports if p["low_text"]]
    inventory = []
    for page in pages:
        counts = Counter(b["kind"] for b in page["blocks"])
        inventory.append({"pdf_page": page["page"], "layout": page["layout"]["layout"],
                          "raw_lines": len(page["lines"]) + sum(x["page"] == page["page"] for x in removed),
                          "reading_order_lines": len(page["ordered_lines"]),
                          "separated_margin_lines": sum(x["page"] == page["page"] for x in removed),
                          "blocks": len(page["blocks"]), "block_kinds": dict(counts),
                          "images": len(next((x["images"] for x in layout_elements.get("pages", []) if x["page"] == page["page"]), [])),
                          "low_text": page["page"] in low_pages})
    (out / "content_inventory.json").write_text(json.dumps(inventory, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    review_queue = [{"item_id": f"low-text-p{p}", "type": "ocr_required", "pdf_page": p,
                     "reason": "Low/no text layer; no content may be invented."} for p in low_pages]
    review_queue += [{"item_id": x["formula_id"], "type": "formula_review", "pdf_page": x["pdf_page"],
                      "evidence_id": x["evidence_id"], "reason": "Raw Unicode only; scripts and symbols require visual review."} for x in formulas]
    review_queue += [{"item_id": x["figure_id"], "type": "figure_review", "pdf_page": x["pdf_page"],
                      "evidence_id": x["caption_evidence_id"], "reason": x["location_status"]} for x in figures]
    review_queue += [{"item_id": b["evidence_id"], "type": "footnote_review", "pdf_page": p["page"],
                      "evidence_id": b["evidence_id"], "reason": "Bottom-region marker candidate; distinguish footnote from table note."}
                     for p in pages for b in p["blocks"] if b["kind"] == "footnote_candidate"]
    review_queue.append({"item_id": "front-matter", "type": "metadata_review", "pdf_page": 1,
                         "reason": "Title/authors/affiliations are heuristic candidates."})
    (out / "review_queue.json").write_text(json.dumps(review_queue, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    kinds = Counter(b["kind"] for b in all_blocks)
    report = {
        "created_at": datetime.now(timezone.utc).isoformat(), "source": str(pdf),
        "source_sha256": sha256(pdf), "page_count": len(pages),
        "line_count": sum(len(p["ordered_lines"]) for p in pages), "block_count": len(all_blocks),
        "layout_counts": dict(Counter(p["layout"] for p in page_reports)),
        "block_kinds": dict(kinds), "removed_margin_lines": len(removed),
        "section_count": len(sections), "formula_count": len(formulas), "figure_count": len(figures),
        "front_matter_status": front_matter["status"], "layout_channel": layout_elements["status"],
        "review_queue_count": len(review_queue), "low_text_pages": low_pages,
        "warnings": (["Low/no text layer on pages " + ", ".join(map(str, low_pages)) +
                      "; run ocr_pages.py and preserve OCR confidence."] if low_pages else []) +
                     ["Reading-order and heading/caption labels are heuristic; inspect rendered pages before scientific use.",
                      "Equation text is preserved as extracted Unicode, not validated LaTeX."],
        "outputs": {name: str(out / name) for name in ["document.md", "structure.json", "evidence.jsonl", "raw_lines.jsonl",
                    "marginalia.jsonl", "layout_elements.json", "front_matter.json", "sections.json", "formulas.json",
                    "figures.json", "content_inventory.json", "review_queue.json"]}
    }
    (out / "parse_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
