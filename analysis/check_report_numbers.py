#!/usr/bin/env python3
"""Check report/numbers-research.tex against the research report it quotes.

Every macro in that file carries a ``% L<n>`` comment naming the line of the
research report (report.md, v1.40) its value was copied from. This script
checks that the value is printed on that line, so a mistyped or re-rounded
figure fails here instead of reaching the PDF. It also checks that the research
report is the version the file was written from (its recorded SHA-256), and
that no macro name collides with a generated one when the generated numbers
are present.

The match is a substring test on the named line. It catches a wrong or
re-rounded value; it cannot tell which of several figures on a line was meant,
so the meaning of each macro still has to be read against its line once.

Usage: check_report_numbers.py RESEARCH_REPORT.md [GENERATED_NUMBERS.tex]
Exit status 0 when every value is found, 1 otherwise.
"""
import hashlib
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
    raw = pathlib.Path(sys.argv[1]).read_bytes()
    source = raw.decode().splitlines()
    generated = set()
    if len(sys.argv) > 2:
        generated = set(re.findall(r"\\newcommand\{\\([A-Za-z]+)\}", pathlib.Path(sys.argv[2]).read_text()))

    seen, bad = set(), 0
    recorded = [line.split()[-1] for line in numbers if line.startswith("% SHA-256:")]
    actual = hashlib.sha256(raw).hexdigest()
    if recorded != [actual]:
        print(f"research report SHA-256 is {actual}, numbers-research.tex records {recorded}")
        bad += 1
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
