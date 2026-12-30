#!/usr/bin/env python3
"""Draw docs/demo.svg from a real run of `elsewhere --demo --quick`.

Every line shows up in the picture as fast as it did in the terminal.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from html import escape
from pathlib import Path
from typing import Iterator, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "docs" / "demo.svg"
COMMAND = "elsewhere --demo --quick"

#: Size of one character, the space around the text and the height of the title bar.
WIDTH, HEIGHT, MARGIN, BAR = 8.4, 21, 22, 38
COLUMNS = 101

STYLE = """
  text { font: 14px ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace;
         fill: #e6edf3; white-space: pre }
  .bold { font-weight: 700 }
  .dim { fill: #8b949e }
  .red { fill: #ff7b72 }
  .green { fill: #3fb950 }
  .yellow { fill: #e3b341 }
  .cyan { fill: #79c0ff }
  @media (prefers-reduced-motion: no-preference) {
    g { animation: show 0.01s both }
    @keyframes show { from { opacity: 0 } to { opacity: 1 } }
  }
"""
_CODES = {"1": "bold", "2": "dim", "31": "red", "32": "green", "33": "yellow", "36": "cyan"}


def record() -> List[Tuple[float, str]]:
    """Run the demo; return every line with the moment it was printed."""
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUNBUFFERED": "1"}
    env.pop("CI", None)
    process = subprocess.Popen(
        [sys.executable, "-m", "elsewhere", "--color", "always", *COMMAND.split()[1:]],
        env=env,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    )
    assert process.stdout is not None
    begun = time.monotonic()
    lines = []
    for line in process.stdout:
        text = re.sub(r"/tmp/elsewhere-\w+|/\S+/elsewhere-\w+", "/tmp/elsewhere-demo", line)
        lines.append((time.monotonic() - begun, text.rstrip("\n")))
    process.wait()
    return lines


def segments(line: str) -> Iterator[Tuple[int, str, str]]:
    """Split a line with colour codes into (column, text, CSS classes)."""
    column, style = 0, ""
    for part in re.split(r"(\x1b\[[\d;]*m)", line):
        code = re.fullmatch(r"\x1b\[([\d;]*)m", part)
        if code:
            style = " ".join(_CODES[number] for number in code[1].split(";") if number in _CODES)
        else:
            for word in re.finditer(r"\S+(?: \S+)*", part):
                yield column + word.start(), word[0], style
            column += len(part)


def draw(lines: List[Tuple[float, str]]) -> str:
    width = COLUMNS * WIDTH + 2 * MARGIN
    height = BAR + len(lines) * HEIGHT + MARGIN
    drawn = []
    for number, (moment, line) in enumerate(lines):
        y = BAR + (number + 1) * HEIGHT
        words = "".join(
            f'<text x="{MARGIN + column * WIDTH:.1f}" y="{y}" textLength="{len(text) * WIDTH:.1f}"'
            f' lengthAdjust="spacingAndGlyphs"{f" class={style!r}" if style else ""}>'
            f"{escape(text)}</text>"
            for column, text, style in segments(line)
        )
        if words:
            drawn.append(f'<g style="animation-delay:{moment:.2f}s">{words}</g>')
    dots = "".join(
        f'<circle cx="{MARGIN + 6 + 20 * number}" cy="19" r="6" fill="{color}"/>'
        for number, color in enumerate(("#ff5f57", "#febc2e", "#28c840"))
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.0f} {height}" role="img">'
        f"<title>{escape(COMMAND)}</title><style>{STYLE}</style>"
        f'<rect x="0.5" y="0.5" width="{width - 1:.0f}" height="{height - 1}" rx="10"'
        f' fill="#0d1117" stroke="#30363d"/>{dots}\n' + "\n".join(drawn) + "\n</svg>\n"
    )


if __name__ == "__main__":
    prompt = [(0.0, f"\x1b[2m$\x1b[0m \x1b[1m{COMMAND}\x1b[0m")]
    shown = prompt + [(moment + 0.6, line) for moment, line in record()]
    while not shown[-1][1].strip():
        shown.pop()
    TARGET.write_text(draw(shown), encoding="utf-8")
    print(TARGET.relative_to(ROOT))
