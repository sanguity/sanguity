"""Draws tests/fixtures/ocr/quest-scan.png: page 1 of generate.quest()'s fictional Quest-like report (every patient,
provider and value in it is made up) as a scanner might keep it: 200 dpi, grey, a few specks, turned 0.4 degrees. It is
drawn, not rasterised (no PDF rasteriser is available), cell by cell, with ImageMagick's `convert` and FreeSans. Run
once by hand, the PNG committed:

    python3 -I tests/fixtures/ocr/make_quest_scan.py

Needs ImageMagick and FreeSans on the developer's machine only; nothing in the tests or the image runs it. Fonts differ
between machines, so the committed PNG is the truth, not a rebuild's bytes. ImageMagick may filter rows despite
png:compression-filter=0; the tests' `unpng(..., any_filter=True)` undoes every filter.

The page is noisy on purpose: the test asserts the addendum's bar, not an exact read.
"""
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "importers", "pdf-labs"))
import generate   # noqa: E402

S = 200 / 72   # pixels to a point at 200 dpi
FONT, BOLD = "FreeSans", "FreeSans-Bold"


def main(out=HERE):
    cmd = ["convert", "-size", "1700x2200", "xc:white", "-fill", "black"]
    for x, y, text, size, bold in generate.quest()[0]:
        cmd += ["-font", BOLD if bold else FONT, "-pointsize", f"{size * S:.2f}",
                "-annotate", f"+{x * S:.1f}+{(792 - y) * S:.1f}", text.replace("\\", "\\\\").replace("%", "%%")]
    cmd += ["-background", "white", "-rotate", "0.4", "-gravity", "center", "-extent", "1700x2200",
            "-seed", "1672", "-attenuate", "0.1", "+noise", "Impulse", "-colorspace", "Gray", "-depth", "8", "-strip",
            "-define", "png:compression-filter=0", "-define", "png:compression-level=9",
            os.path.join(out, "quest-scan.png")]
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
