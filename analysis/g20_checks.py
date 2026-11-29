#!/usr/bin/env python3
"""Static acceptance checks for the G20 link-order builds (docs/decisions.md D29).

For each engine (default, tailcall): C0 of every shuffled build equals the -lld reference's (same dispatch structure and
eval-loop size), the order of the functions in .text differs between seeds and from the reference, and the manifest
shows the linker options. Writes $CS263_DATA/analysis/g20/static.json.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import c0_dispatch  # noqa: E402

d = Path(os.environ["CS263_DATA"])
res = {}
for eng in ("default", "tailcall"):
    ref = f"{eng}-lld"
    builds = [ref] + [f"{eng}-shuf{n}" for n in (1, 2, 3)]
    info = {}
    for b in builds:
        m = json.loads((d / "build/cpython/3.15" / b / "build-manifest.json").read_text())
        exe = m["executable"]["path"]
        nm = subprocess.run(["nm", "-n", "--defined-only", exe], capture_output=True, text=True, check=True).stdout.splitlines()
        funcs = [l.split()[2] for l in nm if len(l.split()) == 3 and l.split()[1] in "tT"]
        info[b] = {"c0": c0_dispatch.analyse(exe), "order": funcs, "ldflags": m["configure"]["env"].get("LDFLAGS"), "cflags": m["configure"]["env"].get("CFLAGS"),
                   "eval_addr": None}
    refc0 = info[ref]["c0"]
    out = {}
    for b in builds:
        o = info[b]["order"]
        pos = {f: i for i, f in enumerate(o)}
        common = [f for f in info[ref]["order"] if f in pos]
        # fraction of common function pairs (consecutive in the reference) that are still adjacent and in order
        adj = sum(1 for a, c in zip(common, common[1:]) if pos[c] == pos[a] + 1)
        out[b] = {"c0_equal_to_lld_reference": info[b]["c0"] == refc0, "c0": info[b]["c0"], "ldflags": info[b]["ldflags"], "cflags": info[b]["cflags"],
                  "functions": len(o), "adjacent_pairs_kept_vs_reference": adj, "common_functions": len(common),
                  "order_differs_from_reference": o != info[ref]["order"] if b != ref else None}
        print(f"{b:16s} c0_equal={out[b]['c0_equal_to_lld_reference']} jmp*={info[b]['c0']['eval_jmp_indirect']} handlers={info[b]['c0']['tailcall_functions']} bytes={info[b]['c0']['eval_bytes']} funcs={len(o)} adjacent kept {adj}/{len(common)-1}")
    seeds = [info[f"{eng}-shuf{n}"]["order"] for n in (1, 2, 3)]
    out["orders_differ_between_seeds"] = len({tuple(s) for s in seeds}) == 3
    print(eng, "orders differ between seeds:", out["orders_differ_between_seeds"])
    res[eng] = out
(d / "analysis/g20").mkdir(parents=True, exist_ok=True)
(d / "analysis/g20/static.json").write_text(json.dumps(res, indent=2) + "\n")
