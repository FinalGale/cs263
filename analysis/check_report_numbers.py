#!/usr/bin/env python3
"""Check report/numbers-research.tex against the research report it quotes.

Every macro in that file carries a ``% L<n>`` comment naming the line of the
research report (report.md, v1.40) its value was copied from. This script
checks that the value is printed on that line, so a mistyped or re-rounded
figure fails here instead of reaching the PDF. It also checks that no macro
name collides with a generated one when the generated numbers are present.

Usage: check_report_numbers.py RESEARCH_REPORT.md [GENERATED_NUMBERS.tex]
Exit status 0 when every value is found, 1 otherwise.
"""
import pathlib
import re
import sys

MACRO = re.compile(r"^\\newcommand\{\\(RR[A-Za-z]+)\}\{([^}]*)\}% L(\d+)")


def variants(value: str) -> list[str]:
    """Spellings of a value that the Markdown source may use."""
    dash = value.replace("--", "\u2013")
    return [dash, dash.replace("\u2013", " to "), dash.replace("\u2013", "-")]


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    here = pathlib.Path(__file__).resolve().parent.parent
    numbers = (here / "report" / "numbers-research.tex").read_text().splitlines()
    source = pathlib.Path(sys.argv[1]).read_text().splitlines()
    generated = set()
    if len(sys.argv) > 2:
        generated = set(re.findall(r"\\newcommand\{\\([A-Za-z]+)\}", pathlib.Path(sys.argv[2]).read_text()))

    seen, bad = set(), 0
    for lineno, line in enumerate(numbers, 1):
        if not line.startswith("\\newcommand"):
            continue
        m = MACRO.match(line)
        if not m:
            print(f"numbers-research.tex:{lineno}: macro without a '% L<n>' source line")
            bad += 1
            continue
        name, value, src = m.group(1), m.group(2), int(m.group(3))
        if name in seen or name in generated:
            print(f"numbers-research.tex:{lineno}: \\{name} is defined twice")
            bad += 1
        seen.add(name)
        text = source[src - 1] if 0 < src <= len(source) else ""
        if not any(v in text for v in variants(value)):
            print(f"numbers-research.tex:{lineno}: \\{name} = {value!r} is not on line {src} of the research report")
            bad += 1
    print(f"{len(seen)} macros checked, {bad} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
