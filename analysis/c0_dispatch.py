#!/usr/bin/env python3
"""C0: static dispatch structure of every CPython build (zero simulation cost).

    analysis/c0_dispatch.py [--out $CS263_DATA/analysis/c0/c0.json]

For each build under $CS263_DATA/build/cpython/<version>/<variant>/ this
disassembles bin/python<version> with GNU objdump and counts:
  eval_jmp_indirect   'jmp *' instructions inside _PyEval_EvalFrameDefault
                      (computed-goto dispatch sites; ~1 per handler when the
                      compiler replicates dispatch, a handful when it merges)
  tailcall_functions  _TAIL_CALL_* handler functions (tail-call builds)
  tailcall_jmp_indirect  'jmp *' instructions inside those functions
  eval_bytes          size in bytes of _PyEval_EvalFrameDefault plus all
                      _TAIL_CALL_* functions (nm -S)
The research report (section 3.1, check C0) motivates these counts: clang 19
merged dispatch to ~3 sites (Elhage 2025); the fix is in clang 21.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def data_root():
    root = os.environ.get("CS263_DATA")
    return Path(root) if root else REPO


def analyse(exe):
    dis = subprocess.run(["objdump", "-d", "--no-show-raw-insn", str(exe)], capture_output=True,
                         text=True, check=True).stdout
    eval_jmp = tc_funcs = tc_jmp = 0
    current = None
    for line in dis.splitlines():
        m = re.match(r"^[0-9a-f]+ <([^>]+)>:$", line)
        if m:
            name = m.group(1)
            current = "eval" if name == "_PyEval_EvalFrameDefault" else \
                "tail" if name.startswith("_TAIL_CALL_") else None
            if current == "tail":
                tc_funcs += 1
            continue
        if current and re.search(r"\sjmp\s+\*", line):
            if current == "eval":
                eval_jmp += 1
            else:
                tc_jmp += 1
    nm = subprocess.run(["nm", "-S", "--size-sort", str(exe)], capture_output=True, text=True, check=True).stdout
    size = 0
    for line in nm.splitlines():
        parts = line.split()
        if len(parts) == 4 and (parts[3] == "_PyEval_EvalFrameDefault" or parts[3].startswith("_TAIL_CALL_")):
            size += int(parts[1], 16)
    return {"eval_jmp_indirect": eval_jmp, "tailcall_functions": tc_funcs,
            "tailcall_jmp_indirect": tc_jmp, "eval_bytes": size}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path)
    opts = ap.parse_args()
    data = data_root()
    out = opts.out or data / "analysis/c0/c0.json"
    objdump = subprocess.run(["objdump", "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    builds = {}
    for m in sorted((data / "build/cpython").glob("*/*/build-manifest.json")):
        bm = json.loads(m.read_text())
        exe = Path(bm["executable"]["path"])
        res = analyse(exe)
        res.update({"version": bm["version"], "variant": bm["variant"], "cc_version": bm["toolchain"]["cc_version"],
                    "executable_sha256": bm["executable"]["sha256"]})
        builds[f"{bm['version']}/{bm['variant']}"] = res
        print(f"{bm['version']:5s} {bm['variant']:16s} eval jmp*={res['eval_jmp_indirect']:4d} "
              f"tailcall fns={res['tailcall_functions']:4d} jmp*={res['tailcall_jmp_indirect']:4d} "
              f"bytes={res['eval_bytes']}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"tool": objdump, "builds": builds}, indent=2) + "\n")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
