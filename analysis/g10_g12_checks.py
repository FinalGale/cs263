#!/usr/bin/env python3
"""Static checks for the G10-G12 builds (docs/decisions.md D24; research report 0.0 'New builds').

    analysis/g10_g12_checks.py switch    G10: C0 on 3.15 default-switch (jmp * sites in _PyEval_EvalFrameDefault)
    analysis/g10_g12_checks.py nofp      G11: no frame-pointer flags in the manifests; _TAIL_CALL_* handlers that still push %rbp
    analysis/g10_g12_checks.py v311      G12: the 3.11 build manifest, pin and engine evidence

Writes $CS263_DATA/analysis/g10-g12/<mode>.json and prints a summary. Findings, not gates, except that a failed
manifest check for G11 means the build is not a frame-pointer control.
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

REPO = Path(__file__).resolve().parent.parent
FP_FLAGS = ("-fno-omit-frame-pointer", "-mno-omit-leaf-frame-pointer")


def data_root():
    r = os.environ.get("CS263_DATA")
    return Path(r) if r else REPO


def manifest(ver, variant):
    return json.loads((data_root() / "build/cpython" / ver / variant / "build-manifest.json").read_text())


def flags_text(m):
    return " ".join(m["flags"][k] for k in ("OPT", "BASECFLAGS", "CONFIGURE_CFLAGS", "CONFIGURE_CFLAGS_NODIST"))


def push_rbp_handlers(exe):
    """Count _TAIL_CALL_* functions whose first instruction(s) push %rbp."""
    dis = subprocess.run(["objdump", "-d", "--no-show-raw-insn", str(exe)], capture_output=True, text=True, check=True).stdout
    total = pushing = 0
    cur, first = None, []
    for line in dis.splitlines():
        m = re.match(r"^[0-9a-f]+ <(_TAIL_CALL_[A-Za-z0-9_]+)>:$", line)
        if m:
            if cur is not None:
                total += 1
                pushing += any("push" in x and "%rbp" in x for x in first)
            cur, first = m.group(1), []
            continue
        if cur is not None:
            if not line.strip():
                total += 1
                pushing += any("push" in x and "%rbp" in x for x in first)
                cur, first = None, []
            elif len(first) < 4:
                first.append(line)
    return total, pushing


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["switch", "nofp", "v311", "pgo"])
    mode = ap.parse_args().mode
    d = data_root()
    res = {}
    if mode == "switch":
        for v in ("default", "default-switch"):
            m = manifest("3.15", v)
            res[v] = c0_dispatch.analyse(m["executable"]["path"])
            res[v]["configure_args"] = m["configure"]["args"]
            res[v]["exe_sha256"] = m["executable"]["sha256"]
            print(f"{v:15s} eval jmp*={res[v]['eval_jmp_indirect']:4d} eval bytes={res[v]['eval_bytes']}")
        res["switch_flag_present"] = "--without-computed-gotos" in res["default-switch"]["configure_args"]
    elif mode == "nofp":
        for v in ("default", "default-nofp", "tailcall", "tailcall-nofp"):
            m = manifest("3.15", v)
            ft = flags_text(m)
            r = {"has_fno_omit": FP_FLAGS[0] in ft, "has_mno_omit_leaf": FP_FLAGS[1] in ft, "configure_args": m["configure"]["args"]}
            if "tail" in v:
                r["tail_handlers"], r["tail_handlers_push_rbp"] = push_rbp_handlers(m["executable"]["path"])
            res[v] = r
            print(v, {k: r[k] for k in r if k != "configure_args"})
        res["nofp_ok"] = all(not res[v]["has_fno_omit"] and not res[v]["has_mno_omit_leaf"] for v in ("default-nofp", "tailcall-nofp")) \
            and "--without-frame-pointers" in res["default-nofp"]["configure_args"]
    elif mode == "pgo":
        builds = [("3.15", "default-pgo", "default"), ("3.15", "tailcall-pgo", "tailcall"), ("3.15", "jit-pgo", "jit"),
                  ("3.14", "default-pgo", "default"), ("3.14", "tailcall-pgo", "tailcall")]
        for ver, v, bv in builds:
            m = manifest(ver, v)
            bm = manifest(ver, bv)
            pg = m["flags"].get("pgo_info", {})
            r = {"configure_args": m["configure"]["args"],
                 "enable_optimizations": "--enable-optimizations" in m["configure"]["args"],
                 "no_lto": all("lto" not in a for a in m["configure"]["args"]) and not m["flags"].get("lto"),
                 "pgo_enabled": bool(pg.get("enabled")), "profile_task": pg.get("profile_task"), "prof_use_flag": pg.get("prof_use_flag"),
                 "training_summary": pg.get("training_summary"), "profile_files": pg.get("profile_files"),
                 "exe_sha256": m["executable"]["sha256"], "base_exe_sha256": bm["executable"]["sha256"],
                 "same_commit": m["cpython"]["commit"] == bm["cpython"]["commit"], "same_cc": m["toolchain"]["cc_version"] == bm["toolchain"]["cc_version"],
                 "c0": c0_dispatch.analyse(m["executable"]["path"]), "c0_base": c0_dispatch.analyse(bm["executable"]["path"])}
            if bv == "jit":
                a_, b_ = d / "build/cpython" / ver / bv / "obj", d / "build/cpython" / ver / v / "obj"
                names = sorted(p.name for p in a_.glob("jit_stencils*.h"))
                r["stencils_identical"] = bool(names) and all((b_ / n).exists() and (a_ / n).read_bytes() == (b_ / n).read_bytes() for n in names)
            res[f"{ver}/{v}"] = r
            print(f"{ver}/{v:13s} pgo={r['pgo_enabled']} lto_free={r['no_lto']} profile={[(f['name'], f['sha256'][:12]) for f in (r['profile_files'] or [])]} "
                  f"eval jmp*={r['c0']['eval_jmp_indirect']} (base {r['c0_base']['eval_jmp_indirect']}) handlers={r['c0']['tailcall_functions']} (base {r['c0_base']['tailcall_functions']}) "
                  f"eval bytes={r['c0']['eval_bytes']} (base {r['c0_base']['eval_bytes']}) stencils={r.get('stencils_identical')}")
            print("    training:", (r["training_summary"] or "")[:200])
    else:
        m = manifest("3.11", "default")
        res = {"tag": m["cpython"]["tag"], "commit": m["cpython"]["commit"], "version_string": m["runtime_probe"]["version"],
               "cc_version": m["toolchain"]["cc_version"], "executable_sha256": m["executable"]["sha256"], "file": m["executable"]["file"],
               "configure_args": m["configure"]["args"], "cs263_m5_builtin": m["runtime_probe"]["cs263_m5_builtin"],
               "c0": c0_dispatch.analyse(m["executable"]["path"])}
        print(json.dumps({k: res[k] for k in res if k not in ("configure_args",)}, indent=1))
    out = d / "analysis/g10-g12"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{mode}.json").write_text(json.dumps(res, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
