#!/usr/bin/env python3
"""Create a synthetic multi-element PDF. All content is fictional development data."""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.lines import Line2D

PAGES = [
    [(20, 50, 8, "Journal of Synthetic Examples"), (90, 50, 16, "A Synthetic Two-Column Parsing Example"),
     (120, 50, 10, "Alice Example and Bob Test"), (138, 50, 9, "Synthetic University, Example Laboratory"),
     (170, 50, 11, "Abstract"), (195, 50, 9, "This synthetic abstract tests metadata and structure."),
     (230, 50, 11, "1 Introduction"), (260, 50, 9, "Left column alpha one"), (278, 50, 9, "Left column alpha two"),
     (260, 320, 9, "Right column beta one"), (278, 320, 9, "Right column beta two"),
     (450, 320, 9, "Figure 1: Synthetic image caption"), (760, 50, 8, "* Synthetic author footnote."),
     (825, 50, 8, "Journal of Synthetic Examples"), (825, 300, 8, "1")],
    [(20, 50, 8, "Journal of Synthetic Examples"), (55, 50, 11, "2 Methods"),
     (90, 50, 9, "Left column gamma one"), (108, 50, 9, "Left column gamma two"),
     (90, 320, 9, "Right column delta one"), (108, 320, 9, "Right column delta two"),
     (150, 50, 11, "2.1 Formula Preservation"), (190, 50, 10, "E = mc²    (1)"),
     (220, 50, 10, "α + β ≥ γ    (2)"), (260, 320, 9, "Table 1: Synthetic values"),
     (285, 320, 9, "Column A"), (285, 430, 9, "Column B"),
     (305, 320, 9, "10 %"), (305, 430, 9, "20 %"),
     (330, 320, 9, "30 %"), (330, 430, 9, "40 %"),
     (825, 50, 8, "Journal of Synthetic Examples"), (825, 300, 8, "2")],
    [(20, 50, 8, "Journal of Synthetic Examples"), (55, 50, 11, "3 Results"),
     (90, 50, 9, "Left column epsilon one"), (108, 50, 9, "Left column epsilon two"),
     (90, 320, 9, "Right column zeta one"), (108, 320, 9, "Right column zeta two"),
     (150, 50, 11, "4 Conclusions"), (185, 50, 9, "Synthetic conclusion without a scientific claim."),
     (220, 50, 11, "References"), (250, 50, 9, "[1] Synthetic reference entry"),
     (825, 50, 8, "Journal of Synthetic Examples"), (825, 300, 8, "3")]
]


def build_pdf(path):
    with PdfPages(path) as pdf:
        for index, lines in enumerate(PAGES):
            fig = plt.figure(figsize=(8.5, 11))
            for top, left, size, text in lines:
                fig.text(left / 612, 1 - top / 842, text, fontsize=size, va="top", ha="left")
            if index == 0:
                ax = fig.add_axes([320 / 612, 1 - 420 / 842, 190 / 612, 130 / 842])
                ax.imshow(np.arange(100).reshape(10, 10), cmap="viridis")
                ax.axis("off")
            if index == 1:
                for x0, y0, x1, y1 in [(320, 275, 520, 275), (320, 295, 520, 295), (320, 318, 520, 318),
                                        (320, 345, 520, 345), (320, 275, 320, 345), (420, 275, 420, 345),
                                        (520, 275, 520, 345)]:
                    fig.add_artist(Line2D([x0 / 612, x1 / 612], [1 - y0 / 842, 1 - y1 / 842], color="black", linewidth=0.7))
            pdf.savefig(fig)
            plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/pdf-skill-v2-example/synthetic.pdf")
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    build_pdf(out)
    print(out)


if __name__ == "__main__":
    main()
