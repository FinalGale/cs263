#!/usr/bin/env python3
"""Generate the figures, tables and number macros used by report/report.tex.

    python analysis/report_assets.py [--config analysis/report_config.json]
                                     [--out build/report/generated] [--draft]

Reads only saved data under $CS263_DATA (or the repository root): each
campaign's results/raw/<campaign>/queue.json and run directories (manifest,
stats.txt, program.stderr), the build manifests, and the C0 disassembly
counts ($CS263_DATA/analysis/c0/c0.json, from analysis/c0_dispatch.py).

Refuses to write anything unless every listed run exists, every accepted run
passed the required checks and reports the requested engine mode. With
--draft, missing (pending) runs are allowed and the report is marked DRAFT.
Rejected runs never enter ratios; they are counted and listed. Every number
in the report's tables and figures comes from a macro written here, and
report.tex types none. The main text also quotes cycle ratios from
report/numbers-research.tex, which this script does not write (decision D31).

Definitions (all on the measured region, the first stats dump):
  cycles             O3 core numCycles
  speedup(e)         cycles(default of the same version) / cycles(e), same
                     benchmark, hardware point and layout repeat; the
                     merged-dispatch control is compared with 3.15 default
  geomean            geometric mean over the eight benchmarks
  sensitivity(e, p)  geomean over benchmarks of cycles(e, p) / cycles(e, baseline)
  layout range       min..max of a quantity over the layout repeats r0..r2
The random function-order addendum (G21, D33) is written by analysis/shuffle_layouts.py,
called from here; its macros (prefix Shuf) are tail-call / default CYCLE RATIOS, defined
in that file.
The fetch-width addition (G19, D34) is written by analysis/report_fetchwidth.py, called from here (macros prefix Fetch).
"""

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cs263stats  # noqa: E402
import report_fetchwidth  # noqa: E402
import report_py311  # noqa: E402
import shuffle_layouts  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
VERSIONS = ["3.12", "3.13", "3.14", "3.15"]
VKEY = {"3.12": "Twelve", "3.13": "Thirteen", "3.14": "Fourteen", "3.15": "Fifteen"}
ENGINES = ["default", "tailcall", "jit-off", "jit-on", "default-clang19"]
EKEY = {"default": "Default", "tailcall": "TailCall", "jit-off": "JitOff", "jit-on": "JitOn",
        "default-clang19": "ClangNineteen"}
ELABEL = {"default": "default", "tailcall": "tail-call", "jit-off": "JIT off", "jit-on": "JIT on",
          "default-clang19": "default, clang 19 (control)"}
BENCHES = ["nbody", "spectral_norm", "fannkuch", "nqueens", "richards", "deltablue", "raytrace", "go"]
BKEY = {b: "".join(p.capitalize() for p in b.split("_")) for b in BENCHES}
MKEY = {"ipc": "Ipc", "direct_mpki": "DirMpki", "indirect_mpki": "IndMpki", "l1i_mpki": "IcacheMpki",
        "l1d_mpki": "DcacheMpki", "l2_mpki": "LtwoMpki"}

# Plot styling: muted palette, one colour per engine.
ECOLOR = {"default": "#5b5b5b", "tailcall": "#2b6fd6", "jit-off": "#9c9c9c", "jit-on": "#d6612b",
          "default-clang19": "#7b3fb5"}
GRID = "#e4e4e4"
MUTED = "#666666"


class ReportError(SystemExit):
    pass


def data_root():
    root = os.environ.get("CS263_DATA")
    return Path(root) if root else REPO


def tex_escape(s):
    repl = {"\\": r"\textbackslash{}", "_": r"\_", "%": r"\%", "&": r"\&", "#": r"\#",
            "$": r"\$", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\^{}"}
    return "".join(repl.get(c, c) for c in str(s))


def tt(s):
    return r"\texttt{" + tex_escape(s) + "}"


def thousands(n):
    return f"{int(round(n)):,}".replace(",", "{,}")


def gmean(xs):
    xs = list(xs)
    if not xs or any(x is None or x <= 0 for x in xs):
        return None
    return math.exp(sum(math.log(x) for x in xs) / len(xs))


def table(colspec, header, body, note=None):
    lines = [r"\begin{tabular}{" + colspec + "}", r"\toprule", " & ".join(header) + r" \\", r"\midrule"]
    for r in body:
        lines.append(r"\midrule" if r == "MIDRULE" else " & ".join(r) + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    if note:
        lines.append(r"\par\smallskip{\footnotesize " + note + "}")
    return "\n".join(lines) + "\n"


def f2(x, spec=".2f"):
    return "---" if x is None else format(x, spec)


def fsign(x, spec="+.1f"):
    return "---" if x is None else format(x, spec).replace("-", "$-$")


def engine_label(ver, eng):
    return f"{ver} {ELABEL[eng]}"


# ---------------------------------------------------------------- loading


class Campaign:
    unfinished = []  # names of campaigns with pending runs that a full build refuses; they mark a draft DRAFT

    def __init__(self, raw, name, required_checks, draft, required=True):
        self.name = name
        qpath = raw / name / "queue.json"
        if not qpath.exists():
            raise ReportError(f"[{name}] no queue.json under {raw / name}: run scripts/run_queue.py plan")
        q = json.loads(qpath.read_text())
        self.spec = q["campaign"]
        self.planned = q["runs"]
        self.rows, self.missing, self.rejected = {}, [], []
        for r in self.planned:
            d = raw / name / r["key"]
            if not (d / "manifest.json").exists():
                self.missing.append(r["key"])
                continue
            row = cs263stats.load(d)
            if row["status"] != "accepted":
                self.rejected.append(row)
                continue
            m = json.loads((d / "manifest.json").read_text())
            failed = [c for c in required_checks if not m["checks"].get(c)]
            if failed:
                raise ReportError(f"[{name}] {r['key']} accepted but fails {failed}")
            check_engine(r, row)
            self.rows[(r["point"], r["version"], r["engine"], r["benchmark"], r["repeat"])] = row
        attempts = raw / name / ".attempts"
        self.retried = sorted(p.name for p in attempts.iterdir()) if attempts.exists() else []
        if self.missing and not draft:
            raise ReportError(f"[{name}] {len(self.missing)} planned runs have no manifest "
                              f"(e.g. {self.missing[0]}); finish the campaign or use --draft")
        if self.missing and required:
            Campaign.unfinished.append(name)

    def get(self, point, ver, eng, bench, rep="r0"):
        return self.rows.get((point, ver, eng, bench, rep))


def check_engine(plan, row):
    rep = row.get("engine_report")
    if rep is None:
        raise ReportError(f"{plan['key']}: no ENGINE_REPORT in program.stderr")
    want_jit = plan["engine"] == "jit-on" or plan["engine"].endswith("-on")  # jit-on and the layout-control jit-faN-on
    if rep.get("python_jit_env") != ("1" if want_jit else "0"):
        raise ReportError(f"{plan['key']}: PYTHON_JIT={rep.get('python_jit_env')}, wrong for {plan['engine']}")
    if rep.get("jit_enabled") is not None and rep["jit_enabled"] != want_jit:
        raise ReportError(f"{plan['key']}: jit_enabled={rep['jit_enabled']}, wrong for {plan['engine']}")
    if not want_jit and rep.get("executors") not in (0, None):
        raise ReportError(f"{plan['key']}: {rep['executors']} executors in a non-JIT run")


# ---------------------------------------------------------------- metrics


def speedup(lookup, point, ver, eng, bench, rep):
    base_ver = "3.15" if eng == "default-clang19" else ver
    a = lookup(point, base_ver, "default", bench, rep)
    b = lookup(point, ver, eng, bench, rep)
    if a is None or b is None:
        return None
    return a["cycles"] / b["cycles"]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, default=REPO / "analysis" / "report_config.json")
    p.add_argument("--out", type=Path, default=REPO / "build" / "report" / "generated")
    p.add_argument("--draft", action="store_true", help="allow pending runs; marks the report DRAFT")
    opts = p.parse_args()
    cfg = json.loads(opts.config.read_text())
    data = data_root()
    raw = data / "results" / "raw"
    checks = cfg["required_checks"]

    base = Campaign(raw, cfg["baseline"]["campaign"], checks, opts.draft)
    sweeps = [(s, Campaign(raw, s["campaign"], checks, opts.draft)) for s in cfg["sweeps"]]
    reps = [r["id"] for r in base.spec.get("repeats", [{"id": "r0"}])]
    primary = cfg["baseline"]["primary_repeat"]
    engines = [(v, e) for v in VERSIONS for e in ENGINES[:4]
               if any(k[1] == v and k[2] == e for k in base.rows) or any(
                   r["version"] == v and r["engine"] == e for r in base.planned)]

    out = opts.out
    out.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.size": 8.5, "pdf.fonttype": 42, "axes.edgecolor": GRID})
    macros = {"DraftNote": ""}  # set once every campaign is loaded

    def put(name, value):
        if not re.fullmatch(r"[A-Za-z]+", name):
            raise ReportError(f"bad macro name {name}")
        macros[name] = value

    blook = base.get

    # ---------------- baseline speedups (vs same-version default)
    sp_rows, geo = [], {}
    for ver, eng in engines:
        cells, per_rep = [], {}
        for rep in reps:
            vals = [speedup(blook, "baseline", ver, eng, b, rep) for b in BENCHES]
            per_rep[rep] = gmean(vals) if all(v is not None for v in vals) else None
        for b in BENCHES:
            cells.append(f2(speedup(blook, "baseline", ver, eng, b, primary), ".3f"))
        g = per_rep[primary]
        rng = [x for x in per_rep.values() if x is not None]
        geo[(ver, eng)] = (g, min(rng) if rng else None, max(rng) if rng else None)
        cells.append(r"\textbf{" + f2(g, ".3f") + "}")
        cells.append(f"{f2(min(rng) if rng else None, '.3f')}--{f2(max(rng) if rng else None, '.3f')}")
        sp_rows.append([tex_escape(engine_label(ver, eng))] + cells)
        k = EKEY[eng] + VKEY[ver]
        put(f"BaseGeo{k}", f2(g, ".3f"))
        put(f"BaseGeoPct{k}", fsign(None if g is None else (g - 1) * 100))
        put(f"BaseGeoMin{k}", f2(min(rng) if rng else None, ".3f"))
        put(f"BaseGeoMax{k}", f2(max(rng) if rng else None, ".3f"))
        for b in BENCHES:
            s = speedup(blook, "baseline", ver, eng, b, primary)
            put(f"BaseSp{k}{BKEY[b]}", f2(s, ".3f"))
    write(out, "tab-baseline-speedup.tex", table(
        "@{}l" + "r" * len(BENCHES) + "rr@{}",
        ["Engine"] + [tex_escape(b.replace("_", " ")) for b in BENCHES] + ["Geomean", "Layout range"],
        sp_rows,
        note="Speedup = cycles of the same version's default engine / cycles of the engine, measured region, O3 baseline, layout repeat r0. "
             "Layout range: geomean speedup's minimum and maximum over the three guest-environment sizes (r0--r2)."))

    # ---------------- baseline counters (mean over benchmarks, r0)
    def mean_of(ver, eng, key, rep=primary):
        vals = [blook("baseline", ver, eng, b, rep) for b in BENCHES]
        vals = [v[key] for v in vals if v is not None and v.get(key) is not None]
        return sum(vals) / len(vals) if len(vals) == len(BENCHES) else None

    def rel_insts(ver, eng):
        vals = []
        for b in BENCHES:
            a, e = blook("baseline", ver, "default", b, primary), blook("baseline", ver, eng, b, primary)
            vals.append(None if a is None or e is None else e["insts"] / a["insts"])
        return gmean(vals) if all(v is not None for v in vals) else None

    ct_rows = []
    for ver, eng in engines:
        k = EKEY[eng] + VKEY[ver]
        ri = rel_insts(ver, eng)
        vals = {key: mean_of(ver, eng, key) for key in
                ("ipc", "direct_mpki", "indirect_mpki", "l1i_mpki", "l1d_mpki", "l2_mpki")}
        ex = [blook("baseline", ver, eng, b, primary) for b in BENCHES]
        exs = [r["engine_report"].get("executors") for r in ex if r is not None]
        exs = [x for x in exs if x is not None]
        ct_rows.append([tex_escape(engine_label(ver, eng)), f2(ri, ".3f"), f2(vals["ipc"]),
                        f2(vals["direct_mpki"]), f2(vals["indirect_mpki"]), f2(vals["l1i_mpki"], ".1f"),
                        f2(vals["l1d_mpki"]), f2(vals["l2_mpki"], ".3f"),
                        (f"{min(exs)}--{max(exs)}" if eng == "jit-on" and exs else "---")])
        put(f"RelInsts{k}", f2(ri, ".3f"))
        put(f"InstPct{k}", fsign(None if ri is None else (ri - 1) * 100))
        for key, v in vals.items():
            put(f"Mean{MKEY[key]}{k}", f2(v, ".1f" if key == "l1i_mpki" else ".2f"))
        if eng == "jit-on" and exs:
            put(f"ExecMin{k}", str(min(exs)))
            put(f"ExecMax{k}", str(max(exs)))
    write(out, "tab-baseline-counters.tex", table(
        "@{}lrrrrrrrr@{}",
        ["Engine", "Insts", "IPC", "Dir.\\ MPKI", "Ind.\\ MPKI", "L1I MPKI", "L1D MPKI", "L2 MPKI", "Executors"],
        ct_rows,
        note="Insts: geomean over benchmarks of measured instructions relative to the same version's default. "
             "Other columns: mean over the eight benchmarks. Dir.\\ = mispredicted direct conditional/unconditional jumps and direct calls; "
             "Ind.\\ = mispredicted indirect jumps and calls (gem5 \\texttt{mispredicted\\_0} by branch type); "
             "MPKI per 1000 measured instructions. Executors: tier-2 traces in the kernel after the run (min--max over benchmarks)."))

    # ---------------- per-benchmark detail for 3.15 (absolute counts)
    det_rows = []
    for b in BENCHES:
        for eng in ENGINES[:4]:
            r = blook("baseline", "3.15", eng, b, primary)
            if r is None:
                continue
            det_rows.append([tex_escape(b.replace("_", " ")) if eng == "default" else "", tex_escape(ELABEL[eng]),
                             f2(r["insts"] / 1e6, ".1f"), f2(r["cycles"] / 1e6, ".1f"), f2(r["ipc"]),
                             f2(r["mispred_direct"] / 1e3, ".0f"), f2(r["mispred_indirect"] / 1e3, ".0f"),
                             f2(r["committed_IndirectUncond"] / 1e3, ".0f"),
                             f2(r["l1i_misses"] / 1e3, ".0f"), f2(r["l1d_misses"] / 1e3, ".0f")])
        det_rows.append("MIDRULE")
    if det_rows and det_rows[-1] == "MIDRULE":
        det_rows.pop()
    write(out, "tab-detail-315.tex", table(
        "@{}llrrrrrrrr@{}",
        ["Benchmark", "Engine", "Minsts", "Mcycles", "IPC", "Dir.\\ misp.\\ (k)", "Ind.\\ misp.\\ (k)",
         "Ind.\\ jumps (k)", "L1I miss (k)", "L1D miss (k)"],
        det_rows,
        note="Absolute counts per measured region (identical Python work for every engine of a benchmark), CPython 3.15.2, O3 baseline, r0. "
             "Ind.\\ jumps: committed indirect unconditional jumps (dispatch in the interpreters)."))

    # ---------------- cross-version context (defaults vs 3.12 default)
    cv_rows = []
    for ver in VERSIONS:
        vals = []
        for b in BENCHES:
            a, e = blook("baseline", "3.12", "default", b, primary), blook("baseline", ver, "default", b, primary)
            vals.append(None if a is None or e is None else a["cycles"] / e["cycles"])
        g = gmean(vals) if all(v is not None for v in vals) else None
        cv_rows.append([ver] + [f2(v, ".3f") for v in vals] + [r"\textbf{" + f2(g, ".3f") + "}"])
        put(f"CrossGeo{VKEY[ver]}", f2(g, ".3f"))
    write(out, "tab-crossversion.tex", table(
        "@{}l" + "r" * len(BENCHES) + "r@{}",
        ["Version"] + [tex_escape(b.replace("_", " ")) for b in BENCHES] + ["Geomean"], cv_rows,
        note="Cycles of CPython 3.12.16 default / cycles of each version's default engine (higher = faster than 3.12). Context only: releases differ in much more than the engine."))

    # ---------------- layout sensitivity (uncertainty)
    spreads = []
    for (pt, ver, eng, b, rep), row in base.rows.items():
        if rep != primary:
            continue
        cyc = [base.get(pt, ver, eng, b, r) for r in reps]
        if all(c is not None for c in cyc):
            cs = [c["cycles"] for c in cyc]
            spreads.append(((max(cs) - min(cs)) / cs[0] * 100, f"{ver} {eng} {b}"))
    spreads.sort()
    if spreads:
        put("LayoutSpreadMaxPct", f"{spreads[-1][0]:.2f}")
        put("LayoutSpreadMaxWhat", tex_escape(spreads[-1][1]))
        put("LayoutSpreadMedianPct", f"{(spreads[(len(spreads) - 1) // 2][0] + spreads[len(spreads) // 2][0]) / 2:.2f}")
        put("LayoutRuns", str(len(spreads)))
    put("LayoutPads", ", ".join(str(r["pad"]) for r in base.spec.get("repeats", [])))

    # ---------------- sweeps
    by_name = {c.name: c for _, c in sweeps}
    for sw, camp in sweeps:
        key = sw["key"]

        ref = sw.get("baseline_ref")  # a second named baseline: another campaign's point is this sweep's baseline

        def look(point, ver, eng, bench, rep="r0", camp=camp, ref=ref):
            r = camp.get(point, ver, eng, bench, rep)
            if r is None and point == "baseline":
                if ref:
                    r = by_name[ref["campaign"]].get(ref["point"], ver, eng, bench, rep)
                else:
                    r = base.get("baseline", ver, eng, bench, rep)
            return r

        # A sweep may cover a subset of benchmarks and engines (screening mode); tables use only those.
        benches = camp.spec.get("benchmarks") or BENCHES
        sweep_engines = engines + ([("3.15", c) for c in camp.spec.get("controls", [])])
        if camp.spec.get("versions"):
            sweep_engines = [(v, e) for v, e in sweep_engines if v in camp.spec["versions"]]
        if camp.spec.get("engines"):
            allowed = set(camp.spec["engines"]) | set(camp.spec.get("controls", []))
            sweep_engines = [(v, e) for v, e in sweep_engines if e in allowed]
        rows_sens, rows_sp = [], []
        fig_sens, fig_sp = {}, {}
        for ver, eng in sweep_engines:
            k = EKEY[eng] + VKEY[ver]
            sens_cells, sp_cells = [], []
            for pt in sw["points"]:
                vals = []
                for b in benches:
                    a, e = look("baseline", ver, eng, b), look(pt["id"], ver, eng, b)
                    vals.append(None if a is None or e is None else e["cycles"] / a["cycles"])
                s = gmean(vals) if all(v is not None for v in vals) else None
                sp_vals = [speedup(look, pt["id"], ver, eng, b, "r0") for b in benches]
                spg = gmean(sp_vals) if all(v is not None for v in sp_vals) else None
                sens_cells.append(f2(s, ".3f"))
                sp_cells.append(f2(spg, ".3f"))
                put(f"{key}Sens{k}{pt['key']}", f2(s, ".3f"))
                put(f"{key}SensPct{k}{pt['key']}", fsign(None if s is None else (s - 1) * 100))
                put(f"{key}Sp{k}{pt['key']}", f2(spg, ".3f"))
                fig_sens.setdefault((ver, eng), []).append(s)
                fig_sp.setdefault((ver, eng), []).append(spg)
                ind = [look(pt["id"], ver, eng, b) for b in benches]
                if all(r is not None for r in ind):
                    for mk, mname, fmt in (("ipc", "Ipc", ".3f"), ("direct_mpki", "DirMpki", ".2f"),
                                           ("l1i_mpki", "IcacheMpki", ".1f"), ("l1d_mpki", "DcacheMpki", ".2f"),
                                           ("btb_mpki", "BtbMpki", ".2f"), ("memorder_mpki", "MemOrdMpki", ".2f"),
                                           ("lq_full_mpki", "LqFullMpki", ".1f"), ("iq_full_mpki", "IqFullMpki", ".1f")):
                        vals = [r.get(mk) for r in ind]
                        if all(v is not None for v in vals):
                            put(f"{key}{mname}{k}{pt['key']}", format(sum(vals) / len(vals), fmt))
                    put(f"{key}IndMpki{k}{pt['key']}", f"{sum(r['indirect_mpki'] for r in ind) / len(ind):.2f}")
                    put(f"{key}CondMpki{k}{pt['key']}",
                        f"{sum(1000.0 * r['mispred_DirectCond'] / r['insts'] for r in ind) / len(ind):.2f}")
            rows_sens.append([tex_escape(engine_label(ver, eng))] + sens_cells)
            if eng != "default":
                rows_sp.append([tex_escape(engine_label(ver, eng))] + sp_cells)
        # Cross-version ratio of default engines (cycles of 3.12 default / cycles of the version's default),
        # for sweeps that cover default engines of several releases: separates memory-system effects from engines.
        if all(look("baseline", "3.12", "default", b) is not None for b in benches) and ("3.12", "default") in sweep_engines:
            for pt in sw["points"]:
                for ver in VERSIONS[1:]:
                    xs = []
                    for b in benches:
                        a12, av = look(pt["id"], "3.12", "default", b), look(pt["id"], ver, "default", b)
                        xs.append(None if a12 is None or av is None else a12["cycles"] / av["cycles"])
                    put(f"{key}Xver{VKEY[ver]}{pt['key']}", f2(gmean(xs) if all(x is not None for x in xs) else None, ".3f"))
        # JIT on against its own control, JIT off (same build, JIT disabled), where a sweep has both.
        for ver in VERSIONS[1:]:
            if (ver, "jit-on") in sweep_engines and (ver, "jit-off") in sweep_engines:
                for pt in sw["points"]:
                    xs = []
                    for b in benches:
                        off, on = look(pt["id"], ver, "jit-off", b), look(pt["id"], ver, "jit-on", b)
                        xs.append(None if off is None or on is None else off["cycles"] / on["cycles"])
                    put(f"{key}JitVsOff{VKEY[ver]}{pt['key']}", f2(gmean(xs) if all(x is not None for x in xs) else None, ".3f"))
        hdr = ["Engine"] + [tex_escape(pt["label"]) for pt in sw["points"]]
        write(out, f"tab-{sw['id']}-sens.tex", table("@{}l" + "r" * len(sw["points"]) + "@{}", hdr, rows_sens,
              note=f"Sensitivity: geomean over {len(benches)} benchmarks ({tex_escape(', '.join(b.replace(chr(95), ' ') for b in benches))}) of cycles at each {tex_escape(sw['short'])} setting / cycles at the baseline setting (1.000 = no change; below 1 = faster)."))
        if rows_sp:
          write(out, f"tab-{sw['id']}-speedup.tex", table("@{}l" + "r" * len(sw["points"]) + "@{}", hdr, rows_sp,
              note="Geomean speedup over the same version's default engine at each setting (the clang-19 control is compared with 3.15 default)."))
        fig_sweep(out / f"fig-{sw['id']}.pdf", sw, fig_sens, fig_sp)
        put(f"{key}Runs", str(len(camp.planned)))
        put(f"{key}Accepted", str(len(camp.rows)))
        put(f"{key}Rejected", str(len(camp.rejected)))
        put(f"{key}Pending", str(len(camp.missing)))
        put(f"{key}Retried", str(len(camp.retried)))

    # ---------------- JIT against its control, from jit-off-only campaigns (F8, F9): jit-on and default come from
    # the screening campaigns that hold the same point and kernels.
    for jc in cfg.get("jit_vs_off", []):
        joff = Campaign(raw, jc["campaign"], checks, opts.draft)
        benches = joff.spec["benchmarks"]
        key = jc["key"]
        srcs = {c.name: c for _, c in sweeps}
        srcs[base.name] = base

        def pick(pt, ver, eng, b):
            for sc in pt["sources"]:
                r = srcs[sc["campaign"]].get(sc["point"], ver, eng, b, "r0")
                if r is not None:
                    return r
            return None

        def own(ptid, ver, b):
            r = joff.get(ptid, ver, "jit-off", b, "r0")
            return r if r is not None else (base.get("baseline", ver, "jit-off", b, "r0") if ptid == "baseline" else None)

        rows_on, rows_def, rows_sens = [], [], []
        for ver in VERSIONS[1:]:
            if not any(r["version"] == ver for r in joff.planned):
                continue
            on_cells, def_cells, sens_cells = [], [], []
            for pt in jc["points"]:
                offs = [own(pt["id"], ver, b) for b in benches]
                ons = [pick(pt, ver, "jit-on", b) for b in benches]
                defs = [pick(pt, ver, "default", b) for b in benches]
                base_offs = [own("baseline", ver, b) for b in benches]
                ok = lambda xs: all(x is not None for x in xs)
                v_on = gmean([o["cycles"] / n["cycles"] for o, n in zip(offs, ons)]) if ok(offs) and ok(ons) else None
                v_def = gmean([d["cycles"] / o["cycles"] for o, d in zip(offs, defs)]) if ok(offs) and ok(defs) else None
                v_sens = gmean([o["cycles"] / b0["cycles"] for o, b0 in zip(offs, base_offs)]) if ok(offs) and ok(base_offs) else None
                put(f"{key}OnVsOff{VKEY[ver]}{pt['key']}", f2(v_on, ".3f"))
                put(f"{key}DefVsOff{VKEY[ver]}{pt['key']}", f2(v_def, ".3f"))
                put(f"{key}OffSens{VKEY[ver]}{pt['key']}", f2(v_sens, ".3f"))
                for lab, cells, v in (("on", on_cells, v_on), ("def", def_cells, v_def), ("sens", sens_cells, v_sens)):
                    cells.append(f2(v, ".3f"))
            rows_on.append([tex_escape(f"{ver} JIT on over JIT off")] + on_cells)
            rows_def.append([tex_escape(f"{ver} default over JIT off")] + def_cells)
            rows_sens.append([tex_escape(f"{ver} JIT off, cycles vs its baseline")] + sens_cells)
        hdr = ["Contrast"] + [tex_escape(pt["label"]) for pt in jc["points"]]
        write(out, f"tab-{jc['id']}.tex", table("@{}l" + "r" * len(jc["points"]) + "@{}", hdr, rows_sens + rows_on + rows_def,
              note=f"Geomean over {len(benches)} kernels ({tex_escape(', '.join(b.replace(chr(95), ' ') for b in benches))}). "
                   "JIT on over JIT off = cycles(JIT off) / cycles(JIT on) on the same build; default over JIT off = cycles(default) / cycles(JIT off); "
                   "JIT-on and default runs come from the screening campaigns with the same point and kernels."))
        put(f"{key}Runs", str(len(joff.planned)))
        put(f"{key}Accepted", str(len(joff.rows)))
        put(f"{key}Rejected", str(len(joff.rejected)))
        put(f"{key}Pending", str(len(joff.missing)))
        put(f"{key}Retried", str(len(joff.retried)))

    # ---------------- layout control (G3): rebuilds with -falign-functions=32 and 64
    lc = cfg.get("layout_control")
    if lc:
        lcamp = Campaign(raw, lc["campaign"], checks, opts.draft)
        ver = lc["version"]
        builds = {"Default": ("default", [("Base", "default"), ("FaThirtytwo", "default-fa32"), ("FaSixtyfour", "default-fa64")]),
                  "TailCall": ("tailcall", [("Base", "tailcall"), ("FaThirtytwo", "tailcall-fa32"), ("FaSixtyfour", "tailcall-fa64")])}

        def lrow(eng, b):  # the unperturbed build is baseline-v1 r0
            return base.get("baseline", ver, eng, b, "r0") if eng in ("default", "tailcall") \
                else lcamp.get("baseline", ver, eng, b, "r0")

        cyc = {(e, b): None for _, (_, bl) in builds.items() for _, e in bl for b in BENCHES}
        for _, (_, bl) in builds.items():
            for _, e in bl:
                for b in BENCHES:
                    r = lrow(e, b)
                    cyc[(e, b)] = None if r is None else r
        complete = all(v is not None for v in cyc.values())
        if complete:
            spread_rows = []
            inst_max, disp_max = 0.0, 0
            for ek, (eng, bl) in builds.items():
                for lk, e in bl[1:]:
                    ratios = [cyc[(e, b)]["cycles"] / cyc[(eng, b)]["cycles"] for b in BENCHES]
                    put(f"LayCtl{ek}{lk}Geo", f2(gmean(ratios), ".3f"))
                    put(f"LayCtl{ek}{lk}Pct", fsign((gmean(ratios) - 1) * 100))
                    for b in BENCHES:
                        x, y = cyc[(e, b)], cyc[(eng, b)]
                        inst_max = max(inst_max, abs(x["insts"] - y["insts"]) / y["insts"] * 100)
                        disp_max = max(disp_max, abs(int(x["committed_IndirectUncond"] - y["committed_IndirectUncond"])))
            put("LayCtlInstMaxPct", f"{inst_max:.3f}")
            put("LayCtlDispMax", str(disp_max))
            # Matched same-alignment pairs: (default, tail-call) built with the same -falign-functions value
            # (unperturbed = clang's default of 16, then 32, then 64). Mixing alignments would conflate two changes.
            pairs = [(lk, builds["Default"][1][i][1], builds["TailCall"][1][i][1]) for i, (lk, _) in enumerate(builds["Default"][1])]
            spread_rows = []
            stable = 0
            for b in BENCHES:
                row = [tex_escape(b.replace("_", " "))]
                for ek, (eng, bl) in builds.items():
                    cs = [cyc[(e, b)]["cycles"] for _, e in bl]
                    row.append(f"{(max(cs) - min(cs)) / cyc[(eng, b)]['cycles'] * 100:.1f}")
                sp = [cyc[(d, b)]["cycles"] / cyc[(t, b)]["cycles"] for _, d, t in pairs]
                stable += (min(sp) > 1.0) or (max(sp) < 1.0)
                row += [f"{sp[0]:.3f}", f"{sp[1]:.3f}", f"{sp[2]:.3f}", "yes" if (min(sp) > 1.0 or max(sp) < 1.0) else "no"]
                spread_rows.append(row)
            for ek, (eng, bl) in builds.items():
                allspans = sorted((max(cyc[(e, b)]["cycles"] for _, e in bl) - min(cyc[(e, b)]["cycles"] for _, e in bl))
                                  / cyc[(eng, b)]["cycles"] * 100 for b in BENCHES)
                put(f"LayCtl{ek}SpreadMax", f"{allspans[-1]:.1f}")
                put(f"LayCtl{ek}SpreadMin", f"{allspans[0]:.1f}")
                put(f"LayCtl{ek}SpreadMedian", f"{(allspans[(len(allspans) - 1) // 2] + allspans[len(allspans) // 2]) / 2:.1f}")
                put(f"LayCtl{ek}SpreadUpperMid", f"{allspans[len(allspans) // 2]:.1f}")
            for lk, d, t in pairs:
                put(f"LayCtlTail{lk}", f2(gmean([cyc[(d, b)]["cycles"] / cyc[(t, b)]["cycles"] for b in BENCHES]), ".3f"))
            put("LayCtlTailStable", str(stable))
            put("LayCtlTailFlip", str(len(BENCHES) - stable))
            put("LayCtlKernels", str(len(BENCHES)))
            write(out, "tab-layout-control.tex", table(
                "@{}lrrrrrr@{}", ["Kernel", "default spread (\\%)", "tail-call spread (\\%)", "unperturbed", "align 32", "align 64", "sign stable"],
                spread_rows,
                note="Spread = (max - min) / unperturbed cycles over the three layouts (unperturbed, -falign-functions=32, =64) of one engine. "
                     "The next three columns are the tail-call speedup over default (default cycles / tail-call cycles) for the matched pair built with the same alignment "
                     "(unperturbed pair, both aligned to 32, both aligned to 64); sign stable = all three on the same side of 1.0."))
        gate = data / "analysis/g3/gate-static.json"
        if gate.exists():
            gj = json.loads(gate.read_text())
            put("LayCtlEvalModBase", str(gj["default-fa32"]["item6"]["base"]["mod64"]))
            put("LayCtlEvalModThirtytwo", str(gj["default-fa32"]["item6"]["control"]["mod64"]))
            put("LayCtlEvalModSixtyfour", str(gj["default-fa64"]["item6"]["control"]["mod64"]))
            put("LayCtlStaticPass", "all four" if all(v["static_pass"] for v in gj.values()) else "NOT all four")
        put("LayCtlRuns", str(len(lcamp.planned)))
        put("LayCtlAccepted", str(len(lcamp.rows)))
        put("LayCtlRejected", str(len(lcamp.rejected)))
        put("LayCtlPending", str(len(lcamp.missing)))

    # ---------------- layout controls at other hardware points (G4, G5, G7a): the same four rebuilds
    pool = {c.name: c for _, c in sweeps}
    pool[base.name] = base

    def campaign_named(name):
        if name not in pool:
            pool[name] = Campaign(raw, name, checks, True, required=False)  # pending runs are tolerated here; run accounting prints the pending count
        return pool[name]

    for lx in cfg.get("layout_extra", []):
        pre, lcamp = lx["prefix"], campaign_named(lx["campaign"])
        ver = lx.get("version", "3.15")
        eng_builds = {"Default": ("default", ["default", "default-fa32", "default-fa64"]),
                      "TailCall": ("tailcall", ["tailcall", "tailcall-fa32", "tailcall-fa64"])}
        keys3 = ["Base", "FaThirtytwo", "FaSixtyfour"]

        def ref_row(eng, b, lx=lx, ver=ver):
            for rf in lx["refs"]:
                r = campaign_named(rf["campaign"]).get(rf["point"], ver, eng, b, "r0")
                if r is not None:
                    return r
            return None

        cyc = {}
        for ek, (eng, names) in eng_builds.items():
            for b in BENCHES:
                cyc[(names[0], b)] = ref_row(eng, b)
                for nm in names[1:]:
                    cyc[(nm, b)] = lcamp.get(lx["point"], ver, nm, b, "r0")
        if any(v is None for v in cyc.values()):
            put(f"{pre}Pending", "yes")
        else:
            put(f"{pre}Pending", "no")
            spread_rows, stable, inst_max, disp_max = [], 0, 0.0, 0
            for ek, (eng, names) in eng_builds.items():
                spans = []
                for i, nm in enumerate(names[1:], start=1):
                    ratios = [cyc[(nm, b)]["cycles"] / cyc[(names[0], b)]["cycles"] for b in BENCHES]
                    put(f"{pre}{ek}{keys3[i]}Geo", f2(gmean(ratios), ".3f"))
                    for b in BENCHES:
                        x, y = cyc[(nm, b)], cyc[(names[0], b)]
                        inst_max = max(inst_max, abs(x["insts"] - y["insts"]) / y["insts"] * 100)
                        disp_max = max(disp_max, abs(int(x["committed_IndirectUncond"] - y["committed_IndirectUncond"])))
                for b in BENCHES:
                    cs = [cyc[(nm, b)]["cycles"] for nm in names]
                    spans.append((max(cs) - min(cs)) / cyc[(names[0], b)]["cycles"] * 100)
                spans.sort()
                put(f"{pre}{ek}SpreadMax", f"{spans[-1]:.1f}")
                put(f"{pre}{ek}SpreadMin", f"{spans[0]:.1f}")
                put(f"{pre}{ek}SpreadMedian", f"{(spans[(len(spans) - 1) // 2] + spans[len(spans) // 2]) / 2:.1f}")
                put(f"{pre}{ek}SpreadUpperMid", f"{spans[len(spans) // 2]:.1f}")
            cmp_ = lx.get("compare")
            if cmp_:  # the same builds at another hardware point: ratio of cycles (this point / the compared point)
                ccamp = campaign_named(cmp_["layout_campaign"])

                def cmp_row(nm, b, cmp_=cmp_, ccamp=ccamp, ver=ver):
                    if nm in ("default", "tailcall"):
                        for rf in cmp_["ref"]:
                            r = campaign_named(rf["campaign"]).get(rf["point"], ver, nm, b, "r0")
                            if r is not None:
                                return r
                        return None
                    return ccamp.get(cmp_["layout_point"], ver, nm, b, "r0")

                for ek, (eng, names) in eng_builds.items():
                    for i, nm in enumerate(names):
                        rs = [cyc[(nm, b)]["cycles"] / cmp_row(nm, b)["cycles"] for b in BENCHES]
                        put(f"{pre}{ek}{keys3[i]}Vs", f2(gmean(rs), ".3f"))
            put(f"{pre}InstMaxPct", f"{inst_max:.3f}")
            put(f"{pre}DispMax", str(disp_max))
            dn, tn = eng_builds["Default"][1], eng_builds["TailCall"][1]
            for b in BENCHES:
                row = [tex_escape(b.replace("_", " "))]
                for ek, (eng, names) in eng_builds.items():
                    cs = [cyc[(nm, b)]["cycles"] for nm in names]
                    row.append(f"{(max(cs) - min(cs)) / cyc[(names[0], b)]['cycles'] * 100:.1f}")
                sp = [cyc[(dn[i], b)]["cycles"] / cyc[(tn[i], b)]["cycles"] for i in range(3)]
                ok = min(sp) > 1.0 or max(sp) < 1.0
                stable += ok
                row += [f"{x:.3f}" for x in sp] + ["yes" if ok else "no"]
                spread_rows.append(row)
            for i in range(3):
                put(f"{pre}Tail{keys3[i]}", f2(gmean([cyc[(dn[i], b)]["cycles"] / cyc[(tn[i], b)]["cycles"] for b in BENCHES]), ".3f"))
            put(f"{pre}TailStable", str(stable))
            put(f"{pre}TailFlip", str(len(BENCHES) - stable))
            write(out, f"tab-{lx['id']}.tex", table(
                "@{}lrrrrrr@{}", ["Kernel", "default spread (\\%)", "tail-call spread (\\%)", "unperturbed", "align 32", "align 64", "sign stable"],
                spread_rows,
                note="Same layout of rebuilds as in the layout-control section, at a different hardware point. Spread = (max - min) / unperturbed cycles over the three layouts of one engine; "
                     "the next three columns are the tail-call speedup over default for the matched same-alignment pairs."))
        put(f"{pre}Runs", str(len(lcamp.planned)))
        put(f"{pre}Accepted", str(len(lcamp.rows)))
        put(f"{pre}Rejected", str(len(lcamp.rejected)))
        put(f"{pre}Retried", str(len(lcamp.retried)))

    # ---------------- random function orders for the tail-call comparison (G21; D33): analysis/shuffle_layouts.py
    ls = cfg.get("layout_shuffle")
    if ls:
        shuffle_layouts.report(ls, Campaign(raw, ls["campaign"], checks, opts.draft), campaign_named, data, out, put,
                               sys.modules[__name__], opts.draft)

    # ---------------- layout control for the JIT (G6): jit-fa32 / jit-fa64, each with the JIT off and on
    lj = cfg.get("layout_jit")
    if lj:
        jcamp = Campaign(raw, lj["campaign"], checks, opts.draft)
        ver = lj["version"]
        lay = [("Base", None), ("FaThirtytwo", "jit-fa32"), ("FaSixtyfour", "jit-fa64")]

        def jrow(key_, mode, b):
            if key_ is None:  # the unperturbed jit build is baseline-v1 r0
                return base.get("baseline", ver, f"jit-{mode}", b, "r0")
            return jcamp.get("baseline", ver, f"{key_}-{mode}", b, "r0")

        def drow(key_, b):  # default build with the same alignment (G3 rebuilds; the unperturbed one is baseline-v1)
            if key_ is None:
                return base.get("baseline", ver, "default", b, "r0")
            return campaign_named("l1-layout-baseline-v1").get("baseline", ver, f"default-{key_.split('-')[1]}", b, "r0")

        data_ = {(m_, k_[0], b): jrow(k_[1], m_, b) for m_ in ("off", "on") for k_ in lay for b in BENCHES}
        ddata = {(k_[0], b): drow(k_[1], b) for k_ in lay for b in BENCHES}
        if all(v is not None for v in data_.values()) and all(v is not None for v in ddata.values()):
            put("LayJitPending", "no")
            rows_, stable_on = [], 0
            for i, (kk, _) in enumerate(lay):
                put(f"LayJit{kk}OnVsOff", f2(gmean([data_[("off", kk, b)]["cycles"] / data_[("on", kk, b)]["cycles"] for b in BENCHES]), ".3f"))
                put(f"LayJit{kk}DefVsOff", f2(gmean([ddata[(kk, b)]["cycles"] / data_[("off", kk, b)]["cycles"] for b in BENCHES]), ".3f"))
                if i:
                    for m_, mk in (("off", "Off"), ("on", "On")):
                        put(f"LayJit{kk}{mk}Geo", f2(gmean([data_[(m_, kk, b)]["cycles"] / data_[(m_, "Base", b)]["cycles"] for b in BENCHES]), ".3f"))
            for m_, mk in (("off", "Off"), ("on", "On")):
                spans = sorted((max(data_[(m_, kk, b)]["cycles"] for kk, _ in lay) - min(data_[(m_, kk, b)]["cycles"] for kk, _ in lay))
                               / data_[(m_, "Base", b)]["cycles"] * 100 for b in BENCHES)
                put(f"LayJit{mk}SpreadMax", f"{spans[-1]:.1f}")
                put(f"LayJit{mk}SpreadMin", f"{spans[0]:.1f}")
                put(f"LayJit{mk}SpreadMedian", f"{(spans[(len(spans) - 1) // 2] + spans[len(spans) // 2]) / 2:.1f}")
                put(f"LayJit{mk}SpreadUpperMid", f"{spans[len(spans) // 2]:.1f}")
            inst_max = disp_max = exec_diff = 0
            for kk, key_ in lay[1:]:
                for m_ in ("off", "on"):
                    for b in BENCHES:
                        x, y = data_[(m_, kk, b)], data_[(m_, "Base", b)]
                        inst_max = max(inst_max, abs(x["insts"] - y["insts"]) / y["insts"] * 100)
                        disp_max = max(disp_max, abs(int(x["committed_IndirectUncond"] - y["committed_IndirectUncond"])))
                        if m_ == "on":
                            exec_diff = max(exec_diff, abs((x["engine_report"] or {}).get("executors", 0) - (y["engine_report"] or {}).get("executors", 0)))
            put("LayJitInstMaxPct", f"{inst_max:.3f}")
            put("LayJitDispMax", str(disp_max))
            put("LayJitExecDiffMax", str(exec_diff))
            for b in BENCHES:
                ratios = [data_[("off", kk, b)]["cycles"] / data_[("on", kk, b)]["cycles"] for kk, _ in lay]
                ok = min(ratios) > 1.0 or max(ratios) < 1.0
                stable_on += ok
                sp = []
                for m_ in ("off", "on"):
                    cs = [data_[(m_, kk, b)]["cycles"] for kk, _ in lay]
                    sp.append(f"{(max(cs) - min(cs)) / data_[(m_, 'Base', b)]['cycles'] * 100:.1f}")
                rows_.append([tex_escape(b.replace("_", " "))] + sp + [f"{r:.3f}" for r in ratios] + ["yes" if ok else "no"])
            put("LayJitOnOffStable", str(stable_on))
            put("LayJitOnOffFlip", str(len(BENCHES) - stable_on))
            write(out, "tab-layout-jit.tex", table(
                "@{}lrrrrrr@{}", ["Kernel", "JIT-off spread (\\%)", "JIT-on spread (\\%)", "on over off, unperturbed", "align 32", "align 64", "sign stable"],
                rows_,
                note="Spread = (max - min) / unperturbed cycles over the three layouts (unperturbed jit build, jit-fa32, jit-fa64). "
                     "The next three columns are the JIT-on speedup over JIT off (cycles of JIT off / cycles of JIT on) on the build of that alignment; sign stable = all three on the same side of 1.0."))
        else:
            put("LayJitPending", "yes")
        gate = data / "analysis/g3/gate-jit-static.json"
        if gate.exists():
            gj = json.loads(gate.read_text())
            put("LayJitEvalModBase", str(gj["jit-fa32"]["item6"]["base"]["mod64"]))
            put("LayJitEvalMoFourBase", str(gj["jit-fa32"]["item6"]["base"]["mod4096"]))
            put("LayJitEvalModThirtytwo", str(gj["jit-fa32"]["item6"]["control"]["mod64"]))
            put("LayJitEvalMoFourThirtytwo", str(gj["jit-fa32"]["item6"]["control"]["mod4096"]))
            put("LayJitEvalModSixtyfour", str(gj["jit-fa64"]["item6"]["control"]["mod64"]))
            put("LayJitEvalMoFourSixtyfour", str(gj["jit-fa64"]["item6"]["control"]["mod4096"]))
            put("LayJitStencilsIdentical", "identical" if all(v["item7_stencils"]["identical"] for v in gj.values()) else "NOT identical")
        put("LayJitRuns", str(len(jcamp.planned)))
        put("LayJitAccepted", str(len(jcamp.rows)))
        put("LayJitRejected", str(len(jcamp.rejected)))

    g314 = data / "analysis/g3-3.14/gate-static.json"
    if g314.exists():
        gj = json.loads(g314.read_text())
        put("LayFourEvalAddr", tex_escape(gj["default-fa32"]["item6"]["base"]["addr"]))
        for kk, nm in (("Base", None), ("Thirtytwo", "default-fa32"), ("Sixtyfour", "default-fa64")):
            it = gj["default-fa32"]["item6"]["base"] if nm is None else gj[nm]["item6"]["control"]
            put(f"LayFourEvalMod{kk}", str(it["mod64"]))
            put(f"LayFourEvalMoFour{kk}", str(it["mod4096"]))

    # ---------------- a control build against its reference engine, per hardware point (G10 switch, G11 nofp, ...)
    for cv in cfg.get("control_vs_ref", []):
        ccamp = campaign_named(cv["campaign"])
        ver = cv.get("version", "3.15")
        rows_, tbl = [], []
        for pt in cv["points"]:
            refs_ = pt["ref"] if isinstance(pt["ref"], list) else [pt["ref"]]  # several reference campaigns: the first that holds the run
            for eng, ref_eng, ek in cv["pairs"]:
                pairs = []
                for b in BENCHES:
                    x = ccamp.get(pt["id"], ver, eng, b, "r0")
                    r = next((rr for rr in (campaign_named(rf["campaign"]).get(rf["point"], ver, ref_eng, b, "r0") for rf in refs_) if rr is not None), None)
                    if x is None or r is None:
                        pairs = None
                        break
                    pairs.append((x, r))
                if pairs is None:
                    continue
                k = f"{cv['key']}{ek}{pt['key']}"
                put(f"{k}Speedup", f2(gmean([r["cycles"] / x["cycles"] for x, r in pairs]), ".3f"))
                put(f"{k}Insts", f2(gmean([x["insts"] / r["insts"] for x, r in pairs]), ".3f"))
                put(f"{k}Disp", f2(gmean([x["committed_IndirectUncond"] / r["committed_IndirectUncond"] for x, r in pairs]), ".3f"))
                put(f"{k}IndMpki", f"{sum(x['indirect_mpki'] for x, _ in pairs) / len(pairs):.2f}")
                put(f"{k}RefIndMpki", f"{sum(r['indirect_mpki'] for _, r in pairs) / len(pairs):.2f}")
                put(f"{k}Ipc", f"{sum(x['ipc'] for x, _ in pairs) / len(pairs):.2f}")
                put(f"{k}RefIpc", f"{sum(r['ipc'] for _, r in pairs) / len(pairs):.2f}")
                tbl.append([tex_escape(pt["label"]), tex_escape(f"{cv.get('label', eng)} vs {ref_eng}"), f2(gmean([r["cycles"] / x["cycles"] for x, r in pairs]), ".3f"),
                            f2(gmean([x["insts"] / r["insts"] for x, r in pairs]), ".3f"), f2(gmean([x["committed_IndirectUncond"] / r["committed_IndirectUncond"] for x, r in pairs]), ".3f"),
                            f"{sum(x['indirect_mpki'] for x, _ in pairs) / len(pairs):.2f}", f"{sum(r['indirect_mpki'] for _, r in pairs) / len(pairs):.2f}"])
        if tbl:
            write(out, f"tab-{cv['id']}.tex", table("@{}llrrrrr@{}", ["Hardware point", "Build", "Speedup over reference", "Instruction ratio", "Dispatch ratio", "Indirect MPKI", "Reference MPKI"], tbl,
                  note=cv.get("note", "Eight-kernel geomean: speedup = reference cycles / build cycles; instruction and dispatch (committed indirect-jump) ratios build / reference; mean indirect MPKI of the build and of the reference.")))
        put(f"{cv['key']}Runs", str(len(ccamp.planned)))
        put(f"{cv['key']}Accepted", str(len(ccamp.rows)))
        put(f"{cv['key']}Rejected", str(len(ccamp.rejected)))

    swj = data / "analysis/g10-g12/switch.json"
    if swj.exists():
        sj = json.loads(swj.read_text())
        put("CzSwitchSites", str(sj["default-switch"]["eval_jmp_indirect"]))
        put("CzSwitchBytes", thousands(sj["default-switch"]["eval_bytes"]))

    # ---------------- PGO control builds (G13, G14; D25): labelled controls, one more placement of each engine's code
    pg = cfg.get("pgo")
    if pg:
        PK = {"15": ("3.15", [("Default", "default-pgo", "default"), ("TailCall", "tailcall-pgo", "tailcall"), ("JitOff", "jit-pgo-off", "jit-off"), ("JitOn", "jit-pgo-on", "jit-on")]),
              "14": ("3.14", [("Default", "default-pgo", "default"), ("TailCall", "tailcall-pgo", "tailcall")])}

        def src_row(sources, ver, eng, b):
            for sc in sources:
                r = campaign_named(sc["campaign"]).get(sc["point"], ver, eng, b, "r0")
                if r is not None:
                    return r
            return None

        canon_path = data / "analysis/g10-g12/r1-pgo-drift.json"
        canon = json.loads(canon_path.read_text()) if canon_path.exists() else None
        try:
            rerun = campaign_named("x3-pgo-rerun-v2") if canon is not None else None
        except Exception:
            rerun = None
        sub_counts = {"sub": 0, "kept": 0, "nodata": 0, "nodata_max": 0.0}

        def collect(points):
            """{(pt, ver_key, eng_key, kernel): (pgo_row, ref_row)} for the points whose campaign runs exist."""
            out_ = {}
            for pt in points:
                try:
                    pc = campaign_named(pt["campaign"])
                except Exception:
                    continue
                for vk, (ver, engs) in PK.items():
                    for ek, peng, seng in engs:
                        for b in BENCHES:
                            x = pc.get(pt["point"], ver, peng, b, "r0")
                            if x is not None and rerun is not None and canon is not None:
                                can = canon[f"{ver}|{peng}|{b}"]["atomic_restored"]
                                dev = abs(x["insts"] / can - 1)
                                if dev > 0.005:  # D30 / research v1.34: a cell more than 0.5% off its canonical instruction count comes from the R6 rerun
                                    rr = rerun.get(pt["rerun_point"], ver, peng, b, "r0")
                                    if rr is not None:
                                        x = rr
                                        sub_counts["sub"] += 1
                                    else:
                                        sub_counts["nodata"] += 1
                                        sub_counts["nodata_max"] = max(sub_counts["nodata_max"], dev * 100)
                                else:
                                    sub_counts["kept"] += 1
                            if x is not None:
                                out_[(pt["key"], vk, ek, b)] = (x, src_row(pt["ref"], ver, seng, b))
            return out_

        data_ = collect(pg["points"])
        if rerun is not None:
            put("PgoSubCells", str(sub_counts["sub"]))
            put("PgoKeptCells", str(sub_counts["kept"]))
            put("PgoNoDataCells", str(sub_counts["nodata"]))
            put("PgoNoDataMax", f"{sub_counts['nodata_max']:.2f}")
            put("PgoRerunRuns", str(len(rerun.planned)))
            put("PgoRerunAccepted", str(len(rerun.rows)))

        def full(ptk, vk, ek, ref=True):
            rows = [data_.get((ptk, vk, ek, b)) for b in BENCHES]
            return all(r is not None and (r[1] is not None or not ref) for r in rows), rows

        tabA = []
        for vk, (ver, engs) in PK.items():
            for ek, peng, seng in engs:
                for ptk in [p["key"] for p in pg["points"]]:
                    ok, rows = full(ptk, vk, ek)
                    if not ok:
                        continue
                    k = f"Pgo{VKEY[ver]}{ek}{ptk}"
                    put(f"{k}Speedup", f2(gmean([r["cycles"] / x["cycles"] for x, r in rows]), ".3f"))
                    put(f"{k}Insts", f2(gmean([x["insts"] / r["insts"] for x, r in rows]), ".3f"))
                    put(f"{k}Disp", f2(gmean([x["committed_IndirectUncond"] / r["committed_IndirectUncond"] for x, r in rows]), ".3f"))
                    if peng.endswith("-on"):
                        put(f"{k}Exec", f"{min((x['engine_report'] or {}).get('executors', 0) for x, _ in rows)}--{max((x['engine_report'] or {}).get('executors', 0) for x, _ in rows)}")
                    if ptk == pg["points"][0]["key"]:
                        tabA.append([f"{ver} {peng}", f2(gmean([r["cycles"] / x["cycles"] for x, r in rows]), ".3f"), f2(gmean([x["insts"] / r["insts"] for x, r in rows]), ".3f"),
                                     f2(gmean([x["committed_IndirectUncond"] / r["committed_IndirectUncond"] for x, r in rows]), ".3f")])
        if tabA:
            write(out, "tab-pgo-a.tex", table("@{}lrrr@{}", ["PGO build", "Speedup over the standard build", "Instruction ratio", "Indirect-jump ratio"], tabA,
                  note="Original baseline, eight-kernel geomean, PGO build against the standard build of the same engine (one more placement of the code: read cross-build differences below about 5 points as noise)."))
        # revised check 2 (research report v1.30): the change in (IndirectUncond + CallIndirect) against the standard build agrees across the PGO engines of a version
        first = pg["points"][0]["key"]
        for vk, (ver, engs) in PK.items():
            worst, okk = 0, True
            for b in BENCHES:
                ds = []
                for ek, peng, seng in engs:
                    if peng.endswith("-on"):
                        continue
                    t = data_.get((first, vk, ek, b))
                    if t is None or t[1] is None:
                        okk = False
                        break
                    ds.append(int((t[0]["committed_IndirectUncond"] + t[0]["committed_CallIndirect"]) - (t[1]["committed_IndirectUncond"] + t[1]["committed_CallIndirect"])))
                if not okk:
                    break
                worst = max(worst, max(ds) - min(ds))
            if okk:
                put(f"Pgo{VKEY[ver]}CheckSpread", str(worst))
        # within-executable contrasts: JIT on over JIT off, PGO against standard, at each point
        jit_rows = []
        for ptk in [p["key"] for p in pg["points"]]:
            offs = full(ptk, "15", "JitOff", ref=False)
            ons = full(ptk, "15", "JitOn", ref=False)
            if offs[0] and ons[0]:
                put(f"Pgo{ptk}OnVsOff", f2(gmean([o[0]["cycles"] / n[0]["cycles"] for o, n in zip(offs[1], ons[1])]), ".3f"))
                stdv = None
                if all(o[1] is not None for o in offs[1]) and all(n[1] is not None for n in ons[1]):
                    stdv = gmean([o[1]["cycles"] / n[1]["cycles"] for o, n in zip(offs[1], ons[1])])
                    put(f"Pgo{ptk}StdOnVsOff", f2(stdv, ".3f"))
                jit_rows.append([tex_escape(next(p["label"] for p in pg["points"] if p["key"] == ptk)), f2(gmean([o[0]["cycles"] / n[0]["cycles"] for o, n in zip(offs[1], ons[1])]), ".3f"),
                                 f2(stdv, ".3f"), "--".join(str(f(((n[0]["engine_report"] or {}).get("executors", 0)) for n in ons[1])) for f in (min, max))])
        if jit_rows:
            write(out, "tab-pgo-jit.tex", table("@{}lrrr@{}", ["Hardware point", "JIT on over JIT off, PGO", "same, standard build", "executors (PGO, per kernel)"], jit_rows,
                  note="3.15, eight-kernel geomean of cycles(JIT off) / cycles(JIT on) on the same executable; the standard-build value is shown where its runs cover all eight kernels."))
        # tail-call against default inside the PGO builds, one placement each
        for vk, (ver, engs) in PK.items():
            for ptk in [p["key"] for p in pg["points"]]:
                dd, tl = full(ptk, vk, "Default", ref=False), full(ptk, vk, "TailCall", ref=False)
                if dd[0] and tl[0]:
                    put(f"Pgo{VKEY[ver]}TailVsDef{ptk}", f2(gmean([d_[0]["cycles"] / t_[0]["cycles"] for d_, t_ in zip(dd[1], tl[1])]), ".3f"))
        # sensitivity of each PGO engine to a hardware change, against the same change on the standard build
        for sens in pg.get("sensitivity", []):
            for vk, (ver, engs) in PK.items():
                for ek, peng, seng in engs:
                    a_ok, a_rows = full(sens["from"], vk, ek)
                    b_ok, b_rows = full(sens["to"], vk, ek)
                    if a_ok and b_ok:
                        put(f"Pgo{VKEY[ver]}{ek}{sens['key']}Sens", f2(gmean([b[0]["cycles"] / a[0]["cycles"] for a, b in zip(a_rows, b_rows)]), ".3f"))
                        put(f"Pgo{VKEY[ver]}{ek}{sens['key']}StdSens", f2(gmean([b[1]["cycles"] / a[1]["cycles"] for a, b in zip(a_rows, b_rows)]), ".3f"))
        pgj = data / "analysis/g10-g12/pgo.json"
        if pgj.exists():
            pj = json.loads(pgj.read_text())
            for key_, vk_, ek_ in (("3.15/default-pgo", "Fifteen", "Default"), ("3.15/tailcall-pgo", "Fifteen", "TailCall"), ("3.15/jit-pgo", "Fifteen", "Jit"),
                                   ("3.14/default-pgo", "Fourteen", "Default"), ("3.14/tailcall-pgo", "Fourteen", "TailCall")):
                if key_ in pj:
                    r_ = pj[key_]
                    put(f"PgoC{vk_}{ek_}Sites", str(r_["c0"]["eval_jmp_indirect"] if ek_ != "TailCall" else r_["c0"]["tailcall_functions"]))
                    put(f"PgoC{vk_}{ek_}Bytes", thousands(r_["c0"]["eval_bytes"]))
                    put(f"PgoC{vk_}{ek_}BaseBytes", thousands(r_["c0_base"]["eval_bytes"]))
                    mm = re.search(r"Total tests: run=([\d,]+) skipped=([\d,]+)", r_.get("training_summary") or "")
                    if mm:
                        put(f"PgoC{vk_}Run", mm.group(1))
                        put(f"PgoC{vk_}Skipped", mm.group(2))
                    if "stencils_identical" in r_:
                        put("PgoCStencils", "byte-identical" if r_["stencils_identical"] else "NOT byte-identical")
        r1j = data / "analysis/g10-g12/r1-pgo-drift.json"
        if r1j.exists():  # R1: atomic-CPU audit of the PGO configs on the restored workload (D30)
            dj = json.loads(r1j.read_text())
            allv = [abs(v) for x in dj.values() for v in x["drift_pct"].values()]
            allv.sort()
            put("PgoDriftMax", f"{allv[-1]:.1f}")
            put("PgoDriftMedian", f"{(allv[(len(allv) - 1) // 2] + allv[len(allv) // 2]) / 2:.2f}")
            put("PgoDriftOverOne", str(sum(1 for v in allv if v > 1)))
            put("PgoDriftCells", str(len(allv)))
            for kern, kk in (("deltablue", "Delta"), ("richards", "Rich")):
                vs = [x["drift_pct"]["A"] for key, x in dj.items() if key.endswith("|" + kern) and "A" in x["drift_pct"]]
                put(f"PgoDrift{kk}Min", f"{min(vs):.1f}")
                put(f"PgoDrift{kk}Max", f"{max(vs):.1f}")

            def corr(cname, pt, ver, eng, b):
                x = campaign_named(cname).get(pt, ver, eng, b, "r0")
                return x["cycles"] * dj[f"{ver}|{eng}|{b}"]["atomic_restored"] / x["insts"]
            try:
                put("PgoDriftCorrDefault", f2(gmean([campaign_named("baseline-v1").get("baseline", "3.15", "default", b, "r0")["cycles"] / corr("x3-pgo-baseline-v1", "baseline", "3.15", "default-pgo", b) for b in BENCHES]), ".3f"))
                put("PgoDriftCorrJitA", f2(gmean([corr("x3-pgo-baseline-v1", "baseline", "3.15", "jit-pgo-off", b) / corr("x3-pgo-baseline-v1", "baseline", "3.15", "jit-pgo-on", b) for b in BENCHES]), ".3f"))
                put("PgoDriftCorrJitE", f2(gmean([corr("x4-pgo-l1i-v1", "b-l1i-128k", "3.15", "jit-pgo-off", b) / corr("x4-pgo-l1i-v1", "b-l1i-128k", "3.15", "jit-pgo-on", b) for b in BENCHES]), ".3f"))
            except (KeyError, TypeError):
                pass
        sens_rows = []
        for vk, (ver, engs) in PK.items():
            for ek, peng, seng in engs:
                cells = []
                for sens in pg.get("sensitivity", [])[:3]:
                    cells.append("/".join(macros.get(f"Pgo{VKEY[ver]}{ek}{sens['key']}{suf}", "---") for suf in ("Sens", "StdSens")))
                sens_rows.append([f"{ver} {peng}"] + cells)
        if sens_rows:
            write(out, "tab-pgo-sens.tex", table("@{}llll@{}", ["PGO build", "indirect predictor: ITTAGE / SimpleIndirect (PGO / standard)", "store-set table 4096 / 1024", "L1I 128 KiB / 32 KiB"], sens_rows,
                  note="Eight-kernel geomean of cycles at the changed hardware point over cycles at the baseline point, for the PGO build and the standard build of the same engine (``---'': the standard-build runs do not cover all eight kernels or the PGO runs are not finished)."))
        for pt in pg["points"]:
            pc = campaign_named(pt["campaign"])
            put(f"Pgo{pt['key']}Runs", str(sum(1 for r in pc.planned if r["point"] == pt["point"])))
            put(f"Pgo{pt['key']}Accepted", str(sum(1 for k in pc.rows if k[0] == pt["point"])))

    # ---------------- JIT layout band at the points the report leads with (G16): jit-fa32, jit-fa64, jit-fa128 at several points
    ljp = cfg.get("layout_jit_points")
    if ljp:
        jc16 = campaign_named(ljp["campaign"])
        builds_ = [("Base", None), ("FaThirtytwo", "jit-fa32"), ("FaSixtyfour", "jit-fa64"), ("FaHundred", "jit-fa128")]
        tab_rows = []
        gq = {}
        for pt in ljp["points"]:
            def jr(mode, key_, b, pt=pt):
                if key_ is None:
                    for sc in pt["ref"]:
                        r = campaign_named(sc["campaign"]).get(sc["point"], "3.15", f"jit-{mode}", b, "r0")
                        if r is not None:
                            return r
                    return None
                for cname, pid in pt.get("own", [(ljp["campaign"], pt["id"])]):
                    r = campaign_named(cname).get(pid, "3.15", f"{key_}-{mode}", b, "r0")
                    if r is not None:
                        return r
                return None
            ratios, avail = {}, []
            for bk, key_ in builds_[1:]:  # acceptance figures against the unperturbed jit build at the same point
                for mode in ("off", "on"):
                    for b in BENCHES:
                        x, y = jr(mode, key_, b), jr(mode, None, b)
                        if x is None or y is None:
                            continue
                        gq["inst"] = max(gq.get("inst", 0.0), abs(x["insts"] - y["insts"]) / y["insts"] * 100)
                        gq["disp"] = max(gq.get("disp", 0), abs(int(x["committed_IndirectUncond"] - y["committed_IndirectUncond"])))
                        if mode == "on":
                            gq["exec"] = max(gq.get("exec", 0), abs((x["engine_report"] or {}).get("executors", 0) - (y["engine_report"] or {}).get("executors", 0)))
            for bk, key_ in builds_:
                offs = [jr("off", key_, b) for b in BENCHES]
                ons = [jr("on", key_, b) for b in BENCHES]
                if all(x is not None for x in offs + ons):
                    ratios[bk] = [o["cycles"] / n["cycles"] for o, n in zip(offs, ons)]
                    avail.append(bk)
                    put(f"LayJp{pt['key']}{bk}OnVsOff", f2(gmean(ratios[bk]), ".3f"))
            if len(avail) >= 2:
                gm = [gmean(ratios[bk]) for bk in avail]
                put(f"LayJp{pt['key']}Min", f2(min(gm), ".3f"))
                put(f"LayJp{pt['key']}Max", f2(max(gm), ".3f"))
                put(f"LayJp{pt['key']}Band", f"{(max(gm) - min(gm)) * 100:.1f}")
                stable = sum(1 for i in range(len(BENCHES)) if all(ratios[bk][i] > 1 for bk in avail) or all(ratios[bk][i] < 1 for bk in avail))
                put(f"LayJp{pt['key']}Stable", str(stable))
                put(f"LayJp{pt['key']}NBuilds", str(len(avail)))
                tab_rows.append([tex_escape(pt["label"])] + [f2(gmean(ratios[bk]), ".3f") if bk in ratios else "---" for bk, _ in builds_] + [f"{min(gm):.3f}--{max(gm):.3f}", f"{stable}/8"])
        if tab_rows:
            write(out, "tab-layout-jit-points.tex", table("@{}lrrrrrr@{}", ["Hardware point", "unperturbed", "align 32", "align 64", "align 128", "range", "kernel signs stable"], tab_rows,
                  note="3.15, eight-kernel geomean of the JIT-on speedup over JIT off on each build (unperturbed jit build, then the three layout rebuilds); range = min--max over the builds; kernel signs stable = kernels whose JIT-on over JIT-off sign is the same on all builds."))
        gate = data / "analysis/g3/gate-jit-static.json"
        if gate.exists():
            gj = json.loads(gate.read_text())
            if "jit-fa128" in gj:
                put("LayJpHundredMod", str(gj["jit-fa128"]["item6"]["control"]["mod64"]))
                put("LayJpHundredMoFour", str(gj["jit-fa128"]["item6"]["control"]["mod4096"]))
                put("LayJpHundredDiffers", "differs" if gj["jit-fa128"]["item6"]["control"]["mod4096"] != gj["jit-fa128"]["item6"]["base"]["mod4096"] else "equals")
        put("LayJpInstMaxPct", f"{gq.get('inst', 0):.3f}")
        put("LayJpDispMax", str(gq.get("disp", 0)))
        put("LayJpExecDiffMax", str(gq.get("exec", 0)))
        put("LayJpRuns", str(len(jc16.planned)))
        put("LayJpAccepted", str(len(jc16.rows)))
        put("LayJpRejected", str(len(jc16.rejected)))

    # ---------------- validation kernels and the JIT-inactive check (G18; D28)
    for jv in cfg.get("jit_validation", []):
        vc = campaign_named(jv["campaign"])
        kerns = jv["kernels"]
        pts = jv["points"]
        key = jv["key"]
        kk = lambda k: "".join(w.capitalize() for w in k.split("_"))
        rows_g, rows_k, fail, cells = [], [], 0, 0
        for ver in ("3.13", "3.14", "3.15"):
            cells_ = []
            for pt in pts:
                rat = []
                for k in kerns:
                    off, on = vc.get(pt["id"], ver, "jit-off", k, "r0"), vc.get(pt["id"], ver, "jit-on", k, "r0")
                    if off is None or on is None:
                        rat = None
                        break
                    rat.append((off["cycles"] / on["cycles"], k, on))
                if rat is None:
                    cells_.append("---")
                    continue
                put(f"{key}{VKEY[ver]}{pt['key']}Geo", f2(gmean([r[0] for r in rat]), ".3f"))
                cells_.append(f2(gmean([r[0] for r in rat]), ".3f"))
                for r, k, on in rat:
                    put(f"{key}{kk(k)}{VKEY[ver]}{pt['key']}", f2(r, ".3f"))
            rows_g.append([ver] + cells_)
        # gate: simInsts identical for the same binary and kernel at every hardware point
        for ver in ("3.13", "3.14", "3.15"):
            for eng in ("jit-off", "jit-on"):
                for k in kerns:
                    vals = [vc.get(pt["id"], ver, eng, k, "r0") for pt in pts]
                    if any(v is None for v in vals):
                        continue
                    cells += 1
                    fail += len({int(v["insts"]) for v in vals}) != 1
        put(f"{key}GateCells", str(cells))
        put(f"{key}GateFail", str(fail))
        for k in kerns:
            ex = []
            for ver in ("3.13", "3.14", "3.15"):
                on = vc.get(pts[0]["id"], ver, "jit-on", k, "r0")
                e = None if on is None else (on["engine_report"] or {}).get("executors")
                put(f"{key}{kk(k)}{VKEY[ver]}Exec", "---" if e is None else str(e))
                ex.append("---" if e is None else str(e))
            r15 = [macros.get(f"{key}{kk(k)}Fifteen{pt['key']}", "---") for pt in pts]
            rows_k.append([tex_escape(k.replace("_", " "))] + ex + r15)
        write(out, f"tab-{jv['id']}.tex", table("@{}lrrrrrrr@{}", ["Kernel", "executors 3.13", "3.14", "3.15"] + [tex_escape(pt["label"]) for pt in pts], rows_k,
              note="Executor count of the JIT-on run (after the standard warm-up) and the 3.15 speedup of JIT on over JIT off at each hardware point."))
        write(out, f"tab-{jv['id']}-geo.tex", table("@{}lrrrr@{}", ["Release"] + [tex_escape(pt["label"]) for pt in pts], rows_g,
              note="Geomean over the kernels of cycles(JIT off) / cycles(JIT on) at each hardware point."))
        rows_d = []
        for k in kerns:
            dr = []
            for ver in ("3.13", "3.14", "3.15"):
                off, on = vc.get(pts[0]["id"], ver, "jit-off", k, "r0"), vc.get(pts[0]["id"], ver, "jit-on", k, "r0")
                v = None if off is None or on is None else on["committed_IndirectUncond"] / off["committed_IndirectUncond"]
                put(f"{key}{kk(k)}{VKEY[ver]}Disp", "---" if v is None else f2(v, ".3f"))
                dr.append("---" if v is None else f2(v, ".3f"))
            rows_d.append([tex_escape(k.replace("_", " "))] + dr)
        write(out, f"tab-{jv['id']}-disp.tex", table("@{}lrrr@{}", ["Kernel", "3.13", "3.14", "3.15"], rows_d,
              note="Dispatch-count ratio: committed indirect unconditional jumps of the JIT-on run over the JIT-off run (below 1: the JIT removes dispatches), first hardware point."))
        put(f"{key}Runs", str(len(vc.planned)))
        put(f"{key}Accepted", str(len(vc.rows)))
        put(f"{key}Rejected", str(len(vc.rejected)))

    # ---------------- warm-up variant (G17; D28): JIT on over JIT off inside each variant, never mixed
    for wv in cfg.get("warmup", []):
        w16, w48 = campaign_named(wv["standard"]), campaign_named(wv["variant"])
        kk = lambda k: "".join(w.capitalize() for w in k.split("_"))
        rows_r, rows_e = [], []
        for k in BENCHES:
            rr, ee = [kk(k) and tex_escape(k.replace("_", " "))], [tex_escape(k.replace("_", " "))]
            for ver in ("3.13", "3.14", "3.15"):
                cells = {}
                for tag, cp in (("S", w16), ("V", w48)):
                    off, on = cp.get("baseline", ver, "jit-off", k, "r0"), cp.get("baseline", ver, "jit-on", k, "r0")
                    cells[tag] = (off["cycles"] / on["cycles"], (on["engine_report"] or {}).get("executors"), on["committed_IndirectUncond"] / off["committed_IndirectUncond"], off)
                put(f"Warm{kk(k)}{VKEY[ver]}Std", f2(cells["S"][0], ".3f"))
                put(f"Warm{kk(k)}{VKEY[ver]}Var", f2(cells["V"][0], ".3f"))
                put(f"Warm{kk(k)}{VKEY[ver]}ExecStd", str(cells["S"][1]))
                put(f"Warm{kk(k)}{VKEY[ver]}ExecVar", str(cells["V"][1]))
                put(f"Warm{kk(k)}{VKEY[ver]}DispStd", f2(cells["S"][2], ".3f"))
                put(f"Warm{kk(k)}{VKEY[ver]}DispVar", f2(cells["V"][2], ".3f"))
                put(f"Warm{kk(k)}{VKEY[ver]}OffInsts", f2(cells["V"][3]["insts"] / cells["S"][3]["insts"], ".3f"))
                rr.append(f"{f2(cells['S'][0], '.3f')} / {f2(cells['V'][0], '.3f')}")
                ee.append(f"{cells['S'][1]} / {cells['V'][1]};  {f2(cells['S'][2], '.2f')} / {f2(cells['V'][2], '.2f')}")
            rows_r.append(rr); rows_e.append(ee)
        wgeo = []
        for ver in ("3.13", "3.14", "3.15"):
            g = {}
            for tag, cp in (("Std", w16), ("Var", w48)):
                g[tag] = gmean([cp.get("baseline", ver, "jit-off", k, "r0")["cycles"] / cp.get("baseline", ver, "jit-on", k, "r0")["cycles"] for k in BENCHES])
                put(f"Warm{VKEY[ver]}Geo{tag}", f2(g[tag], ".3f"))
            wgeo.append([ver, f2(g["Std"], ".3f"), f2(g["Var"], ".3f")])
        write(out, "tab-warm-ratio.tex", table("@{}lrrr@{}", ["Kernel", "3.13: 16 / 48", "3.14: 16 / 48", "3.15: 16 / 48"], rows_r + [["geomean"] + [f"{r[1]} / {r[2]}" for r in wgeo]],
              note="Cycles(JIT off) / cycles(JIT on) with 16 warm-up iterations (standard suite) and with 48 (variant); each ratio is inside its own variant."))
        write(out, "tab-warm-exec.tex", table("@{}lrrr@{}", ["Kernel", "3.13: executors; dispatch", "3.14", "3.15"], rows_e,
              note="Executor count of the JIT-on run and dispatch-count ratio (JIT on / JIT off), as 16 / 48 warm-up iterations."))

    # ---------------- run accounting and failures
    put("BaseRuns", str(len(base.planned)))
    put("BaseAccepted", str(len(base.rows)))
    put("BaseRejected", str(len(base.rejected)))
    put("BasePending", str(len(base.missing)))
    put("BaseRetried", str(len(base.retried)))
    fail_rows = []
    for name, camp in [(base.name, base)] + [(c.name, c) for _, c in sweeps]:
        for r in camp.rejected:
            fail_rows.append([tt(name), tt(r["run_id"]), tex_escape("; ".join(r["rejection_reasons"])[:90])])
        for a in camp.retried:
            fail_rows.append([tt(name), tt(a), "earlier attempt, rejected, rerun (kept in .attempts/)"])
    write(out, "tab-failures.tex", table("@{}lll@{}", ["Campaign", "Run", "Reason"],
                                         fail_rows or [["---", "none", "---"]]))

    # ---------------- setup, builds, C0
    builds = {}
    for m in sorted((data / "build/cpython").glob("*/*/build-manifest.json")):
        bm = json.loads(m.read_text())
        builds[(bm["version"], bm["variant"])] = bm
    c0p = data / "analysis/c0/c0.json"
    c0 = json.loads(c0p.read_text())["builds"] if c0p.exists() else {}
    b_rows = []
    for (ver, var), bm in sorted(builds.items()):
        if bm.get("control") and var != "default-clang19":
            continue  # the standard builds and the D9 control only; the other controls have their own sections
        c = c0.get(f"{ver}/{var}", {})
        sites = c.get("tailcall_jmp_indirect") if var == "tailcall" else c.get("eval_jmp_indirect")
        b_rows.append([ver, tex_escape(var), tex_escape(bm["cpython"]["commit"][:8]),
                       tex_escape(bm["toolchain"]["cc_version"].split(" (")[0]),
                       tex_escape((bm["toolchain"].get("jit_stencil_clang") or "---").split(" (")[0]),
                       "---" if sites is None else str(sites),
                       "---" if not c else thousands(c["eval_bytes"])])
        vk = VKEY.get(ver, ver.replace(".", ""))
        vark = "".join(p.capitalize() for p in re.split(r"[-_]", var)).replace("19", "Nineteen")
        if c:
            put(f"Cz{vark}{vk}", str(sites))
            put(f"CzBytes{vark}{vk}", thousands(c["eval_bytes"]))
    write(out, "tab-builds.tex", table("@{}llllllr@{}",
        ["Ver.", "Build", "Commit", "C compiler", "JIT stencils", "Dispatch \\texttt{jmp *}", "Eval bytes"], b_rows,
        note="Dispatch \\texttt{jmp *}: indirect jumps in \\texttt{\\_PyEval\\_EvalFrameDefault} (all \\texttt{\\_TAIL\\_CALL\\_*} handlers for tail-call builds), GNU objdump (check C0). "
             "Eval bytes: size of the eval function plus all tail-call handlers."))

    hwrow = next(iter(base.rows.values()), None)
    hw = json.loads((Path(hwrow["dir"]) / "hardware.resolved.json").read_text()) if hwrow else None
    man = json.loads((Path(hwrow["dir"]) / "manifest.json").read_text()) if hwrow else None
    suite = json.loads((REPO / "benchmarks/pyperf/suite.json").read_text())["benchmarks"]
    if hw:
        c = hw["caches"]
        bp = hw["branch_predictor"]
        img = man["container"]["image_manifest"]
        write(out, "tab-setup.tex", table("@{}ll@{}", ["Component", "Value"], [
            ["Simulator", f"gem5 {tt(img['gem5']['commit'][:8])} (v26.0.0.0), X86 \\texttt{{gem5.opt}}, syscall emulation"],
            ["CPU", f"1 {tex_escape(hw['cpu']['type'])} core, {tex_escape(hw['cpu']['clock'])}, width {hw['cpu']['o3_params']['fetchWidth']}, ROB {hw['cpu']['o3_params']['numROBEntries']}"],
            ["Branch prediction", f"{tex_escape(bp['conditional']['class'])}, {tex_escape(bp['btb']['class'])} {bp['btb']['params']['numEntries']} entries, RAS {bp['ras']['params']['numEntries']}, {tex_escape(bp['indirect']['class'])} {bp['indirect']['params']['indirectSets']}$\\times${bp['indirect']['params']['indirectWays']}"],
            ["Caches", f"L1I/L1D {tex_escape(c['l1i']['size'])} {c['l1i']['assoc']}-way, L2 {tex_escape(c['l2']['size'])} {c['l2']['assoc']}-way, prefetchers off"],
            ["Memory", tex_escape(f"{hw['memory']['class']}, {hw['memory']['size']}")],
            ["Measured region", "guest m5 ops; startup and warm-up fast-forwarded on the atomic CPU"],
        ]))
        put("CpuClock", tex_escape(hw["cpu"]["clock"]))
        put("GemCommit", img["gem5"]["commit"][:8])
    put("Warmup", str(suite["nbody"]["warmup"]))
    put("Detail", str(suite["nbody"]["detail"]))
    put("Measure", str(suite["nbody"]["measure"]))
    if base.rows:
        insts = [r["insts"] for (pt, v, e, b, rep), r in base.rows.items() if rep == primary and e == "default" and v == "3.15"]
        if insts:
            put("RoiMinstMin", f"{min(insts) / 1e6:.0f}")
            put("RoiMinstMax", f"{max(insts) / 1e6:.0f}")
        walls = [r["host_wall_seconds"] for r in base.rows.values() if r.get("host_wall_seconds")]
        put("HostMinMedian", f"{sorted(walls)[len(walls) // 2] / 60:.1f}")

    fig_baseline(out / "fig-baseline.pdf", engines, geo)

    # ---------------- CPython 3.11, added after the study (D32): extra rows, tables and macros only
    report_py311.add(sys.modules[__name__], cfg=cfg, raw=raw, data=data, out=out, checks=checks,
                     draft=opts.draft, base=base, sweeps=sweeps, put=put)

    # ---------------- the fetch-width point, run after the draft (G19, D34): extra tables and macros only
    report_fetchwidth.add(sys.modules[__name__], cfg=cfg, raw=raw, out=out, checks=checks,
                          draft=opts.draft, base=base, put=put)

    if opts.draft and Campaign.unfinished:
        macros["DraftNote"] = r"\textbf{DRAFT: some planned runs are still pending; numbers are incomplete.}"

    lines = ["% Generated by analysis/report_assets.py; do not edit."]
    lines += [r"\newcommand{\%s}{%s}" % (k, v) for k, v in macros.items()]
    write(out, "numbers.tex", "\n".join(lines) + "\n")
    print(f"wrote {len(macros)} macros to {out}; baseline {len(base.rows)} accepted, "
          f"{len(base.rejected)} rejected, {len(base.missing)} pending"
          + "".join(f"; {c.name} {len(c.rows)}/{len(c.planned)}" for _, c in sweeps))
    return 0


def write(out, name, text):
    (out / name).write_text(text)


def style(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.tick_params(colors=MUTED, length=0)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)


def fig_baseline(path, engines, geo):
    fig, ax = plt.subplots(figsize=(6.5, 2.6))
    style(ax)
    xs, labels = [], []
    x = 0
    for ver in VERSIONS:
        engs = [e for v, e in engines if v == ver]
        for eng in engs:
            g, lo, hi = geo.get((ver, eng), (None, None, None))
            if g is not None:
                ax.errorbar([x], [g], yerr=[[g - lo], [hi - g]], fmt="o", color=ECOLOR[eng], ms=5, capsize=2, lw=1)
                ax.annotate(f"{g:.3f}", (x, g), xytext=(0, 6), textcoords="offset points", ha="center", fontsize=7, color=MUTED)
            xs.append(x)
            labels.append(f"{ver}\n{ELABEL[eng]}")
            x += 1
        x += 0.6
    ax.axhline(1.0, color=MUTED, ls=(0, (4, 3)), lw=0.8)
    ax.set_xticks(xs, labels, fontsize=6.5)
    ax.set_ylabel("speedup vs same-version default", color=MUTED)
    fig.tight_layout()
    fig.savefig(path, metadata={"CreationDate": None, "ModDate": None})
    plt.close(fig)


def fig_sweep(path, sw, sens, sp):
    fig, axes = plt.subplots(1, 2, figsize=(6.5, 2.7))
    xs = list(range(len(sw["points"])))
    for ax, data, ylabel in ((axes[0], sens, "cycles / cycles at baseline"),
                             (axes[1], sp, "speedup vs default")):
        style(ax)
        for (ver, eng), ys in data.items():
            if ver != "3.15" or eng == "default" and ax is axes[1]:
                continue
            pts = [(x, y) for x, y in zip(xs, ys) if y is not None]
            if pts:
                ax.plot([p[0] for p in pts], [p[1] for p in pts], marker="o", ms=3.5, lw=1.2,
                        color=ECOLOR[eng], label=ELABEL[eng])
        ax.axhline(1.0, color=MUTED, ls=(0, (4, 3)), lw=0.8)
        ax.set_xticks(xs, [pt["label"].replace(" (baseline)", "\n(baseline)") for pt in sw["points"]], fontsize=6.5)
        ax.set_ylabel(ylabel, color=MUTED)
    axes[0].legend(frameon=False, fontsize=6.5)
    fig.suptitle(f"CPython 3.15.2: {sw['title']}", fontsize=8.5)
    fig.tight_layout()
    fig.savefig(path, metadata={"CreationDate": None, "ModDate": None})
    plt.close(fig)


if __name__ == "__main__":
    sys.exit(main())
