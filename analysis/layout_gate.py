#!/usr/bin/env python3
"""Acceptance gate for the layout-control builds (docs/decisions.md D18; research report 0.0 G3).

    analysis/layout_gate.py static            builds only: items 1, 2 and 6
    analysis/layout_gate.py dynamic           run results: items 3, 4 and 5 (needs l1-layout-baseline-v1)

Item 1  the manifest shows -falign-functions=N as the only difference from the base variant
Item 2  C0 counts equal those of the base build (indirect-jump sites, handler functions, eval-loop bytes)
        and nm shows different addresses for the eval function / handlers
Item 3  every benchmark output matches the expected output (run manifests)
Item 4  per kernel, the ROI dispatch count (committed IndirectUncond) differs from baseline-v1 r0 of the
        base build by at most 10
Item 5  (reported, not gating) the per-kernel ROI instruction count difference, as exact numbers
Item 6  (recorded) start address of _PyEval_EvalFrameDefault modulo 64 and 4096 for the default builds
Writes $CS263_DATA/analysis/g3/gate-<mode>.json and prints a summary.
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
import cs263stats  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
CONTROLS = {"default-fa32": ("default", 32), "default-fa64": ("default", 64),
            "tailcall-fa32": ("tailcall", 32), "tailcall-fa64": ("tailcall", 64)}
JIT_CONTROLS = {"jit-fa32": ("jit", 32), "jit-fa64": ("jit", 64), "jit-fa128": ("jit", 128)}  # G6: engines <control>-off / <control>-on
BENCHES = ["nbody", "spectral_norm", "fannkuch", "nqueens", "richards", "deltablue", "raytrace", "go"]
VER = "3.15"
DYN_CAMPAIGN = "l1-layout-baseline-v1"  # the layout campaign the dynamic gate reads (set by --campaign)
DYN_POINT = "baseline"


def data_root():
    r = os.environ.get("CS263_DATA")
    return Path(r) if r else REPO


def manifest(variant):
    return json.loads((data_root() / "build/cpython" / VER / variant / "build-manifest.json").read_text())


def symbols(exe):
    out = subprocess.run(["nm", "-S", "-n", str(exe)], capture_output=True, text=True, check=True).stdout
    syms = {}
    for line in out.splitlines():
        p = line.split()
        if len(p) == 4 and (p[3] == "_PyEval_EvalFrameDefault" or p[3].startswith("_TAIL_CALL_")):
            syms[p[3]] = (int(p[0], 16), int(p[1], 16))
    return syms


def norm(s):
    return " ".join(s.split())


def stencils_identical(base, ctrl):
    """Item 7 (JIT builds): the generated stencil headers are byte-identical to the base jit build's."""
    a = data_root() / "build/cpython" / VER / base / "obj"
    b = data_root() / "build/cpython" / VER / ctrl / "obj"
    names = sorted(p.name for p in a.glob("jit_stencils*.h"))
    res = {"files": names, "identical": bool(names)}
    for n in names:
        fa, fb = a / n, b / n
        same = fb.exists() and fa.read_bytes() == fb.read_bytes()
        res[n] = {"identical": same, "bytes": fa.stat().st_size}
        res["identical"] = res["identical"] and same
    return res


def static(jit=False):
    res = {}
    for ctrl, (base, n) in (JIT_CONTROLS if jit else CONTROLS).items():
        a, b = manifest(base), manifest(ctrl)
        flag = f"-falign-functions={n}"
        item1 = {}
        item1["same_commit"] = a["cpython"]["commit"] == b["cpython"]["commit"]
        item1["same_compiler"] = (a["toolchain"]["cc_version"], a["toolchain"]["ld"]) == (b["toolchain"]["cc_version"], b["toolchain"]["ld"])
        item1["same_image"] = a["image"]["id"] == b["image"]["id"]
        item1["same_configure_args_except_prefix"] = [x for x in a["configure"]["args"] if not x.startswith("--prefix=")] == \
            [x for x in b["configure"]["args"] if not x.startswith("--prefix=")]
        env_a, env_b = a["configure"]["env"], b["configure"]["env"]
        item1["env_difference"] = {k: env_b[k] for k in env_b if env_a.get(k) != env_b[k]}
        item1["env_difference_is_only_flag"] = item1["env_difference"] == {"CFLAGS": flag}
        fl = {}
        for k in ("OPT", "BASECFLAGS", "CONFIGURE_CFLAGS", "CONFIGURE_CFLAGS_NODIST", "CONFIGURE_LDFLAGS"):
            fa, fb = norm(a["flags"][k]), norm(b["flags"][k])
            fl[k] = fa == fb or norm(fb.replace(flag, "")) == fa
            fl[k + "_has_flag"] = flag in fb
        item1["flags_equal_except_flag"] = fl
        item1["pass"] = all([item1["same_commit"], item1["same_compiler"], item1["same_image"],
                             item1["same_configure_args_except_prefix"], item1["env_difference_is_only_flag"],
                             all(v for k, v in fl.items() if not k.endswith("_has_flag")), fl["CONFIGURE_CFLAGS_has_flag"]])
        ea, eb = a["executable"]["path"], b["executable"]["path"]
        ca, cb = c0_dispatch.analyse(ea), c0_dispatch.analyse(eb)
        sa, sb = symbols(ea), symbols(eb)
        ev = "_PyEval_EvalFrameDefault"
        item2 = {"c0_base": ca, "c0_control": cb, "c0_equal": ca == cb,
                 "eval_size_equal": sa[ev][1] == sb[ev][1],
                 "functions_with_different_address": sum(1 for k in sb if k in sa and sa[k][0] != sb[k][0]),
                 "functions_compared": sum(1 for k in sb if k in sa)}
        item2["pass"] = item2["c0_equal"] and item2["eval_size_equal"] and item2["functions_with_different_address"] > 0
        item6 = {"base": {"addr": hex(sa[ev][0]), "mod64": sa[ev][0] % 64, "mod4096": sa[ev][0] % 4096},
                 "control": {"addr": hex(sb[ev][0]), "mod64": sb[ev][0] % 64, "mod4096": sb[ev][0] % 4096}}
        res[ctrl] = {"base": base, "flag": flag, "item1": item1, "item2": item2, "item6": item6,
                     "static_pass": item1["pass"] and item2["pass"]}
        if jit:
            res[ctrl]["item7_stencils"] = stencils_identical(base, ctrl)
            res[ctrl]["static_pass"] = res[ctrl]["static_pass"] and res[ctrl]["item7_stencils"]["identical"]
            print(f"   item 7 stencil headers byte-identical: {res[ctrl]['item7_stencils']['identical']} {res[ctrl]['item7_stencils']['files']}")
        print(f"{ctrl:14s} item1={item1['pass']} item2={item2['pass']} "
              f"(jmp* {ca['eval_jmp_indirect']}/{cb['eval_jmp_indirect']}, handlers {ca['tailcall_functions']}/{cb['tailcall_functions']}, "
              f"eval bytes {sa[ev][1]}/{sb[ev][1]}, {item2['functions_with_different_address']}/{item2['functions_compared']} moved) "
              f"eval start mod64 {item6['base']['mod64']}->{item6['control']['mod64']} mod4096 {item6['base']['mod4096']}->{item6['control']['mod4096']}")
    return res


def dynamic_jit():
    """G6 items 3-5 for the JIT builds, each engine (off/on) against the base jit build's baseline-v1 r0 run;
    for the JIT-on runs the executor count and dispatch count are reported against the base jit-on run."""
    raw = data_root() / "results/raw"
    res = {}
    for ctrl, (base, n) in JIT_CONTROLS.items():
        for mode in ("off", "on"):
            eng, ref = f"{ctrl}-{mode}", f"jit-{mode}"
            rows = {}
            for b in BENCHES:
                d = raw / "l4-layout-jit-v1" / f"baseline__{VER}-{eng}__{b}__r0"
                c = cs263stats.load(d)
                r0 = cs263stats.load(raw / "baseline-v1" / f"baseline__{VER}-{ref}__{b}__r0")
                m = json.loads((d / "manifest.json").read_text())
                if c["status"] != "accepted" or r0["status"] != "accepted":
                    rows[b] = {"item3": False, "status": c["status"]}
                    continue
                d_dis = int(c["committed_IndirectUncond"] - r0["committed_IndirectUncond"])
                d_ins = int(c["insts"] - r0["insts"])
                er, er0 = c.get("engine_report") or {}, r0.get("engine_report") or {}
                rows[b] = {"item3": bool(m["checks"].get("stdout_matches_expected")), "item4_delta": d_dis,
                           "item4": abs(d_dis) <= 10, "item5_insts_delta": d_ins, "item5_pct": 100.0 * d_ins / r0["insts"],
                           "executors": er.get("executors"), "executors_base": er0.get("executors"),
                           "cycles_ratio": c["cycles"] / r0["cycles"]}
            ok = all(r.get("item3") for r in rows.values())
            gating = all(r.get("item4") for r in rows.values()) if mode == "off" else None
            res[eng] = {"base_ref": ref, "rows": rows, "items_pass": ok and (gating if gating is not None else True)}
            print(eng, "outputs match:", ok, "dispatch within 10 (gating for JIT off):", gating)
            for b, r in rows.items():
                if "item4_delta" in r:
                    print(f"   {b:14s} dispatch d={r['item4_delta']:+d}  insts d={r['item5_insts_delta']:+d} ({r['item5_pct']:+.3f}%)  executors {r['executors']} vs {r['executors_base']}  cycles x{r['cycles_ratio']:.4f}")
    return res


def dynamic():
    raw = data_root() / "results/raw"
    res = {}
    for ctrl, (base, n) in CONTROLS.items():
        rows = {}
        for b in BENCHES:
            c = cs263stats.load(raw / DYN_CAMPAIGN / f"{DYN_POINT}__{VER}-{ctrl}__{b}__r0")
            r0 = cs263stats.load(raw / "baseline-v1" / f"baseline__{VER}-{base}__{b}__r0")
            m = json.loads((raw / DYN_CAMPAIGN / f"{DYN_POINT}__{VER}-{ctrl}__{b}__r0" / "manifest.json").read_text())
            item3 = bool(m["checks"].get("stdout_matches_expected")) and c["status"] == "accepted"
            if c["status"] != "accepted" or r0["status"] != "accepted":
                rows[b] = {"item3": False, "status": c["status"]}
                continue
            d_dis = int(c["committed_IndirectUncond"] - r0["committed_IndirectUncond"])
            d_ins = int(c["insts"] - r0["insts"])
            rows[b] = {"item3": item3, "dispatch_base": r0["committed_IndirectUncond"], "dispatch_control": c["committed_IndirectUncond"],
                       "item4_delta": d_dis, "item4": abs(d_dis) <= 10, "insts_base": r0["insts"], "insts_control": c["insts"],
                       "item5_insts_delta": d_ins, "item5_pct": 100.0 * d_ins / r0["insts"],
                       "cycles_base": r0["cycles"], "cycles_control": c["cycles"], "cycles_ratio": c["cycles"] / r0["cycles"]}
        ok = all(r.get("item3") and r.get("item4") for r in rows.values())
        res[ctrl] = {"base": base, "rows": rows, "dynamic_pass": ok}
        print(ctrl, "items 3-4 pass:", ok)
        for b, r in rows.items():
            if "item4_delta" in r:
                print(f"   {b:14s} dispatch d={r['item4_delta']:+d}  insts d={r['item5_insts_delta']:+d} ({r['item5_pct']:+.3f}%)  cycles x{r['cycles_ratio']:.4f}")
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["static", "dynamic", "jit-static", "jit-dynamic"])
    ap.add_argument("--version", default="3.15", help="CPython version of the builds (default 3.15)")
    ap.add_argument("--campaign", default="l1-layout-baseline-v1", help="layout campaign read by the dynamic gate")
    ap.add_argument("--point", default="baseline", help="hardware point id of that campaign's runs")
    opts = ap.parse_args()
    global VER, DYN_CAMPAIGN, DYN_POINT
    VER, DYN_CAMPAIGN, DYN_POINT = opts.version, opts.campaign, opts.point
    res = {"static": static, "dynamic": dynamic, "jit-static": lambda: static(jit=True), "jit-dynamic": dynamic_jit}[opts.mode]()
    out = data_root() / ("analysis/g3" if VER == "3.15" else f"analysis/g3-{VER}")
    out.mkdir(parents=True, exist_ok=True)
    (out / f"gate-{opts.mode}.json").write_text(json.dumps(res, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
