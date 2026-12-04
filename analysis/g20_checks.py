#!/usr/bin/env python3
"""Static acceptance checks for the link-order builds (docs/decisions.md D29 and D33).

    CS263_DATA=... analysis/g20_checks.py                                   # G20: seeds 1-3
    CS263_DATA=... analysis/g20_checks.py --seeds 1-10 --out analysis/g21/static.json   # G21: seeds 1-10

For each engine (default, tailcall) and each shuffled build <engine>-shuf<seed>, against the unshuffled -lld reference
of the same engine:
  manifest   same CPython commit, compiler, builder image, configure arguments and OPT; CFLAGS is -ffunction-sections;
             LDFLAGS is the reference's plus -Wl,--shuffle-sections=.text*=<seed> and nothing else
  linker     the executable's .comment section names LLD (the build manifest's toolchain.ld field prints the image's
             GNU ld even for these builds, so the linker is read from the binary)
  C0         the dispatch structure and eval-loop size equal the reference's (analysis/c0_dispatch.py)
  order      the order of the functions in .text differs from the reference's
and, per engine, the orders of all seeds differ from one another. Reported, not gated: how many pairs of functions
adjacent in the reference are still adjacent, and where the eval function starts modulo 64 and 4096.
Writes the result under $CS263_DATA (default analysis/g20/static.json) and exits 1 if any check fails.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import c0_dispatch  # noqa: E402

VERSION = "3.15"
SAME_AS_REFERENCE = [("cpython", "commit"), ("toolchain", "cc_version"), ("image", "id"), ("flags", "OPT"),
                     ("flags", "CONFIGURE_CFLAGS")]


def parse_seeds(text):
    seeds = []
    for part in text.split(","):
        lo, _, hi = part.partition("-")
        seeds += list(range(int(lo), int(hi or lo) + 1))
    return seeds


def describe(data, build):
    m = json.loads((data / "build/cpython" / VERSION / build / "build-manifest.json").read_text())
    exe = m["executable"]["path"]
    nm = subprocess.run(["nm", "-n", "--defined-only", exe], capture_output=True, text=True, check=True).stdout.splitlines()
    syms = [line.split() for line in nm]
    funcs = [s[2] for s in syms if len(s) == 3 and s[1] in "tT"]
    eval_addr = next((int(s[0], 16) for s in syms if len(s) == 3 and s[2] == "_PyEval_EvalFrameDefault"), None)
    comment = subprocess.run(["readelf", "-p", ".comment", exe], capture_output=True, text=True, check=True).stdout
    linker = re.search(r"Linker: (LLD [0-9.]+)", comment)
    args = [a for a in m["configure"]["args"] if not a.startswith("--prefix=")]
    return {"manifest": m, "c0": c0_dispatch.analyse(exe), "order": funcs, "eval_addr": eval_addr,
            "linker": linker.group(1) if linker else None, "configure_args": args,
            "ldflags": m["configure"]["env"].get("LDFLAGS"), "cflags": m["configure"]["env"].get("CFLAGS")}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", default="1-3", help="seeds to check, for example 1-10 or 1,2,3 (default: 1-3, the G20 builds)")
    ap.add_argument("--out", default="analysis/g20/static.json", help="output path under $CS263_DATA")
    opts = ap.parse_args()
    data = Path(os.environ["CS263_DATA"])
    seeds = parse_seeds(opts.seeds)
    res, ok = {}, True
    for eng in ("default", "tailcall"):
        ref = f"{eng}-lld"
        builds = [ref] + [f"{eng}-shuf{n}" for n in seeds]
        info = {b: describe(data, b) for b in builds}
        r = info[ref]
        out = {}
        for b in builds:
            i = info[b]
            pos = {f: k for k, f in enumerate(i["order"])}
            common = [f for f in r["order"] if f in pos]
            # pairs of functions consecutive in the reference that are still adjacent and in order
            adj = sum(1 for a, c in zip(common, common[1:]) if pos[c] == pos[a] + 1)
            want_ld = r["ldflags"] if b == ref else f"{r['ldflags']} -Wl,--shuffle-sections=.text*={b.rsplit('shuf', 1)[1]}"
            same = all(i["manifest"][s][k] == r["manifest"][s][k] for s, k in SAME_AS_REFERENCE) \
                and i["configure_args"] == r["configure_args"]
            entry = {"c0_equal_to_lld_reference": i["c0"] == r["c0"], "c0": i["c0"], "ldflags": i["ldflags"], "cflags": i["cflags"],
                     "manifest_equal_to_lld_reference_except_ldflags": same,
                     "ldflags_as_expected": i["ldflags"] == want_ld and i["cflags"] == "-ffunction-sections",
                     "linker": i["linker"], "executable_sha256": i["manifest"]["executable"]["sha256"],
                     "built_at": i["manifest"]["built_at"],
                     "functions": len(i["order"]), "adjacent_pairs_kept_vs_reference": adj, "common_functions": len(common),
                     "eval_addr": None if i["eval_addr"] is None else hex(i["eval_addr"]),
                     "eval_mod64": None if i["eval_addr"] is None else i["eval_addr"] % 64,
                     "eval_mod4096": None if i["eval_addr"] is None else i["eval_addr"] % 4096,
                     "order_differs_from_reference": i["order"] != r["order"] if b != ref else None}
            entry["static_pass"] = bool(entry["c0_equal_to_lld_reference"] and same and entry["ldflags_as_expected"]
                                        and (i["linker"] or "").startswith("LLD ") and len(common) == len(r["order"]) == len(i["order"])
                                        and (b == ref or entry["order_differs_from_reference"]))
            ok = ok and entry["static_pass"]
            out[b] = entry
            print(f"{b:16s} pass={entry['static_pass']} c0_equal={entry['c0_equal_to_lld_reference']} jmp*={i['c0']['eval_jmp_indirect']} "
                  f"handlers={i['c0']['tailcall_functions']} bytes={i['c0']['eval_bytes']} funcs={len(i['order'])} "
                  f"adjacent kept {adj}/{len(common) - 1} linker={i['linker']} eval mod 4096={entry['eval_mod4096']}")
        orders = [tuple(info[f"{eng}-shuf{n}"]["order"]) for n in seeds]
        out["orders_differ_between_seeds"] = len(set(orders)) == len(seeds)
        ok = ok and out["orders_differ_between_seeds"]
        print(eng, "orders differ between seeds:", out["orders_differ_between_seeds"])
        res[eng] = out
    res["seeds"] = seeds
    res["all_pass"] = ok
    dest = data / opts.out
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(res, indent=2) + "\n")
    print("all pass:", ok, "->", dest)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
