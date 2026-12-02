#!/usr/bin/env python3
"""Compare ordered lines with a naive (y,x) algorithmic baseline on known fixtures."""
import argparse
import json
from pathlib import Path


def positions(lines, expected):
    texts = [x["text"] for x in lines]
    result = []
    for text in expected:
        try:
            result.append(texts.index(text))
        except ValueError:
            result.append(None)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--structure", required=True)
    ap.add_argument("--expected", required=True)
    ap.add_argument("--report", required=True)
    args = ap.parse_args()
    structure = json.loads(Path(args.structure).read_text(encoding="utf-8"))
    fixture = json.loads(Path(args.expected).read_text(encoding="utf-8"))
    pages = {p["page"]: p for p in structure["pages"]}
    results = []
    for item in fixture["pages"]:
        pno, expected = item["pdf_page"], item["ordered_text"]
        page = pages[pno]
        actual = positions(page["ordered_lines"], expected)
        naive_lines = sorted(page["lines"], key=lambda x: (x["bbox"][1], x["bbox"][0]))
        naive = positions(naive_lines, expected)
        pairs = list(zip(expected, expected[1:]))
        actual_pass = sum(a is not None and b is not None and a < b for a, b in zip(actual, actual[1:]))
        naive_pass = sum(a is not None and b is not None and a < b for a, b in zip(naive, naive[1:]))
        results.append({"pdf_page": pno, "adjacent_pairs": len(pairs), "skill_order_pass": actual_pass,
                        "naive_y_x_pass": naive_pass, "missing_expected_text": [t for t, pos in zip(expected, actual) if pos is None]})
    total = sum(x["adjacent_pairs"] for x in results)
    skill = sum(x["skill_order_pass"] for x in results)
    naive = sum(x["naive_y_x_pass"] for x in results)
    report = {"fixture_type": "synthetic_development_only", "pages": results,
              "skill_adjacent_order_accuracy": skill / total if total else None,
              "naive_y_x_adjacent_order_accuracy": naive / total if total else None,
              "limitation": "Naive (y,x) is an algorithmic baseline, not the platform baseline Agent or an official comparison."}
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
