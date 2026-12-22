"""Layout check: every word inside the page, no two words on top of each other, fonts embedded.

  python -m scripts.check_pdf reports/ophanim_trades_macro_2026-12-22.pdf
"""
from __future__ import annotations

import sys
from pathlib import Path

import pdfplumber

SECTIONS = ("Macro regime and cross-asset bias", "Prior releases scorecard", "Upcoming catalysts and scenario trees", "Instrument playbooks",
            "Source audit and API health", "Risk disclosure")


def problems(path: Path, margin: float = 20) -> list[str]:
    found, text = [], ""
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            text += page.extract_text() + "\n"
            found += [f"p{number}: font {f} is not embedded" for f in {c["fontname"] for c in page.chars} if "+" not in f]
            words = page.extract_words(x_tolerance=1, y_tolerance=1, use_text_flow=True)
            for w in words:
                if w["x0"] < margin or w["x1"] > page.width - margin or w["top"] < 6 or w["bottom"] > page.height - 6:
                    found.append(f"p{number}: {w['text']!r} leaves the page area")
                if w["top"] < page.height - 27 < w["bottom"]:
                    found.append(f"p{number}: {w['text']!r} runs into the footer")
            words.sort(key=lambda w: w["top"])
            for i, a in enumerate(words):
                for b in words[i + 1:]:
                    if b["top"] >= a["bottom"]:
                        break
                    wide = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
                    tall = min(a["bottom"], b["bottom"]) - max(a["top"], b["top"])
                    # Line boxes include leading, so only a real collision of glyph bodies counts.
                    if wide > .8 and tall > .35 * min(a["bottom"] - a["top"], b["bottom"] - b["top"]):
                        found.append(f"p{number}: {a['text']!r} overlaps {b['text']!r}")
    flat = " ".join(text.split())
    return found + [f"section missing: {s}" for s in SECTIONS if s not in flat]


if __name__ == "__main__":
    issues = [f"{p}: {m}" for p in sys.argv[1:] for m in problems(Path(p))]
    print("\n".join(issues) or f"layout OK: {', '.join(sys.argv[1:])}")
    sys.exit(bool(issues) or len(sys.argv) < 2)
