#!/usr/bin/env python3
"""Write benchmarks/pyperf/expected/<version>/<bench>.txt from native runs.

    benchmarks/pyperf/make_expected.py [--check]

Host and guest are both x86-64, so the static guest interpreters also run
natively. For every version and benchmark in benchmarks/pyperf/suite.json this
runs every engine configuration of that version natively (same arguments and
environment as the gem5 runs, without CS263_M5OPS) and requires all engines
to print byte-identical stdout; that common output becomes the expected file.
The expected output is therefore independent of gem5, and an engine that
disagrees stops the script. --check compares against the committed files
instead of writing them. Also prints native wall time per run, used only to
size inputs (not a result).
"""

import argparse
import ast
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
from run_queue import ENGINE_RUNTIME, VARIANT_ENGINES, data_root  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--versions", nargs="*")
    ap.add_argument("--benchmarks", nargs="*")
    ap.add_argument("--suite", default="benchmarks/pyperf/suite.json", help="suite file (a labelled variant has its own expected_dir)")
    opts = ap.parse_args()
    build = json.loads((REPO / "configs/cpython/build.json").read_text())
    suite_doc = json.loads((REPO / opts.suite).read_text())
    suite = suite_doc["benchmarks"]
    expected_dir = suite_doc.get("expected_dir", "benchmarks/pyperf/expected")
    data = data_root()
    bad = 0
    for ver, vspec in build["versions"].items():
        if opts.versions and ver not in opts.versions:
            continue
        for bench, b in suite.items():
            if opts.benchmarks and bench not in opts.benchmarks:
                continue
            outs = {}
            # Matrix engines plus any labelled control built for this version.
            engs = [e for v in vspec["variants"] for e in VARIANT_ENGINES[v]]
            engs += [e for c, cs in build.get("controls", {}).items()
                     if ver in cs["versions"] and (data / "build/cpython" / ver / c / "install/bin" / f"python{ver}").exists()
                     for e in cs.get("engine_names", [c])]
            for eng in engs:
                variant, jit = ENGINE_RUNTIME[eng]
                exe = data / "build/cpython" / ver / variant / "install/bin" / f"python{ver}"
                args = [str(exe), "-S", "-s", "-B", "-P", str(REPO / suite_doc.get("harness", "benchmarks/pyperf/harness.py")), bench,
                        str(b["size"]), str(b["warmup"]), str(b["detail"]), str(b["measure"])]
                t0 = time.monotonic()
                p = subprocess.run(args, capture_output=True, text=True,
                                   env={"PYTHONHASHSEED": "0", "PYTHON_JIT": jit, "CS263_PAD": ""})
                wall = time.monotonic() - t0
                rep = next((l for l in p.stderr.splitlines() if l.startswith("ENGINE_REPORT ")), None)
                ex = ast.literal_eval(rep[len("ENGINE_REPORT "):])["executors"] if rep else "?"
                print(f"{ver} {eng:8s} {bench:14s} rc={p.returncode} {wall:7.3f}s executors={ex}")
                if p.returncode != 0:
                    print(p.stderr[-2000:])
                    bad += 1
                outs[eng] = p.stdout
            if len(set(outs.values())) != 1:
                print(f"MISMATCH {ver} {bench}: engines disagree: {sorted(outs)}")
                bad += 1
                continue
            text = next(iter(outs.values()))
            path = REPO / expected_dir / ver / f"{bench}.txt"
            if opts.check:
                if not path.exists() or path.read_text() != text:
                    print(f"DIFFERS {path.relative_to(REPO)}")
                    bad += 1
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
