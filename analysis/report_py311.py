"""CPython 3.11 added to the report after the study (decision D32).

Called by analysis/report_assets.py after it has written its own tables. It
reads the campaigns listed under "py311" in analysis/report_config.json; each
mirrors one campaign that ran CPython 3.12 (same points, kernels and layout
repeats). It only adds: a 3.11 row at the top of the existing per-release
tables, the 3.11 dispatch counts in the build table, three new tables
(tab-py311-releases, tab-py311-detail, tab-py311-points) and macros whose names contain
"Eleven". No 3.11 run enters any other number.

Refuses to build if a 3.11 run's resolved hardware differs from the matching
3.12 run's, or if a kernel's measured instruction count differs between
hardware points at the same environment padding.
"""

import json
from pathlib import Path

VER = "3.11"
LABEL = "3.11 (added)"
COUNTERS = [("ipc", "Ipc", ".2f"), ("direct_mpki", "DirMpki", ".2f"), ("indirect_mpki", "IndMpki", ".2f"),
            ("l1i_mpki", "IcacheMpki", ".1f"), ("l1d_mpki", "DcacheMpki", ".2f"), ("l2_mpki", "LtwoMpki", ".3f")]


def add_row(path, cells):
    """Insert one row at the top of the body of a table written by report_assets.table()."""
    lines = path.read_text().split("\n")
    i = lines.index(r"\midrule")
    lines.insert(i + 1, " & ".join(cells) + r" \\")
    path.write_text("\n".join(lines))


def add(g, *, cfg, raw, data, out, checks, draft, base, sweeps, put):
    """g is the report_assets module (its loaders and formatting helpers)."""
    spec = cfg.get("py311")
    if not spec:
        return
    camps = {}
    for name in spec["campaigns"]:
        c = g.Campaign(raw, name, checks, draft)
        camps[c.spec["mirrors"]] = c
    sources = {c.name: c for _, c in sweeps}
    sources[base.name] = base
    if set(camps) - set(sources):
        raise g.ReportError(f"py311 mirrors campaigns the report does not read: {sorted(set(camps) - set(sources))}")
    benches_all = g.BENCHES
    primary = cfg["baseline"]["primary_repeat"]
    gmean, f2, tt = g.gmean, g.f2, g.tex_escape

    def complete(xs):
        return all(x is not None for x in xs)

    def geo(xs):
        return gmean(xs) if complete(xs) else None

    # ---------------- gates
    insts = {}
    for src, c in camps.items():
        for (pt, ver, eng, b, rep), row in c.rows.items():
            prev = insts.setdefault((b, row["pad"]), (row["insts"], row["run_id"]))
            if prev[0] != row["insts"]:
                raise g.ReportError(f"py311: {b} pad {row['pad']} retires {row['insts']:.0f} instructions in "
                                    f"{c.name}/{row['run_id']} but {prev[0]:.0f} in {prev[1]}")
            ref = sources[src].get(pt, "3.12", "default", b, rep)
            if ref is None:
                raise g.ReportError(f"py311: {c.name}/{row['run_id']} has no 3.12 run in {src} to mirror")
            hw = [json.loads((Path(r["dir"]) / "hardware.resolved.json").read_text()) for r in (row, ref)]
            if hw[0] != hw[1]:
                raise g.ReportError(f"py311: {c.name}/{row['run_id']} ran on different hardware from {ref['run_id']}")

    bcamp = camps["baseline-v1"]

    def eleven(src, pt, b, rep=primary):
        if pt == "baseline":
            return bcamp.get("baseline", VER, "default", b, rep)
        c = camps.get(src)
        return None if c is None else c.get(pt, VER, "default", b, rep)

    def other(src, pt, ver, b):
        if pt == "baseline":
            return base.get("baseline", ver, "default", b, primary)
        return sources[src].get(pt, ver, "default", b, primary)

    # ---------------- baseline rows in the existing tables
    reps = [r["id"] for r in bcamp.spec["repeats"]]
    per_rep = [geo([1.0 if eleven("baseline-v1", "baseline", b, r) else None for b in benches_all]) for r in reps]
    if complete(per_rep):
        add_row(out / "tab-baseline-speedup.tex",
                [tt(LABEL)] + ["1.000"] * len(benches_all) + [r"\textbf{1.000}", "1.000--1.000"])

    rows11 = [eleven("baseline-v1", "baseline", b) for b in benches_all]
    rows12 = [base.get("baseline", "3.12", "default", b, primary) for b in benches_all]

    def mean(rows, key):
        vals = [r[key] for r in rows if r is not None and r.get(key) is not None]
        return sum(vals) / len(vals) if len(vals) == len(benches_all) else None

    if complete(rows11):
        add_row(out / "tab-baseline-counters.tex",
                [tt(LABEL), "1.000", f2(mean(rows11, "ipc")), f2(mean(rows11, "direct_mpki")),
                 f2(mean(rows11, "indirect_mpki")), f2(mean(rows11, "l1i_mpki"), ".1f"),
                 f2(mean(rows11, "l1d_mpki")), f2(mean(rows11, "l2_mpki"), ".3f"), "---"])

    speed = [None if a is None or e is None else a["cycles"] / e["cycles"] for a, e in zip(rows12, rows11)]
    inst = [None if a is None or e is None else e["insts"] / a["insts"] for a, e in zip(rows12, rows11)]
    add_row(out / "tab-crossversion.tex",
            ["3.11 (added)"] + [f2(v, ".3f") for v in speed] + [r"\textbf{" + f2(geo(speed), ".3f") + "}"])
    put("CrossGeoEleven", f2(geo(speed), ".3f"))
    put("InstsVsTwelveEleven", f2(geo(inst), ".3f"))
    for b, s, i in zip(benches_all, speed, inst):
        put(f"CrossSpEleven{g.BKEY[b]}", f2(s, ".3f"))
        put(f"InstsVsTwelveEleven{g.BKEY[b]}", f2(i, ".3f"))
    for key, name, fmt in COUNTERS:
        put(f"Mean{name}DefaultEleven", f2(mean(rows11, key), ".1f" if key == "l1i_mpki" else ".2f"))

    # ---------------- new table: the five releases' default engines at the baseline
    rel_rows = []
    for ver in [VER] + g.VERSIONS:
        rs = [eleven("baseline-v1", "baseline", b) if ver == VER else base.get("baseline", ver, "default", b, primary)
              for b in benches_all]
        sp = [None if a is None or e is None else a["cycles"] / e["cycles"] for a, e in zip(rows12, rs)]
        ri = [None if a is None or e is None else e["insts"] / a["insts"] for a, e in zip(rows12, rs)]
        rel_rows.append([ver, f2(geo(sp), ".3f"), f2(geo(ri), ".3f")]
                        + [f2(mean(rs, key), fmt) for key, _, fmt in COUNTERS])
    g.write(out, "tab-py311-releases.tex", g.table(
        "@{}lrrrrrrrr@{}",
        ["Default", "Speedup", "Insts", "IPC", "Dir.\\ MPKI", "Ind.\\ MPKI", "L1I MPKI", "L1D MPKI", "L2 MPKI"], rel_rows,
        note="Baseline core, eight kernels, r0. Speedup: geomean of cycles of 3.12 default / cycles of the release's default. "
             "Insts: geomean of measured instructions relative to 3.12. Other columns: mean over the kernels."))

    # ---------------- new table: absolute counts behind the 3.11 over 3.12 speedup
    det = []
    for b, a, e, s in zip(benches_all, rows12, rows11, speed):
        if a is None or e is None:
            continue
        det.append([tt(b.replace("_", " ")), f2(e["insts"] / 1e6, ".1f"), f2(e["cycles"] / 1e6, ".1f"), f2(e["ipc"]),
                    f2(a["insts"] / 1e6, ".1f"), f2(a["cycles"] / 1e6, ".1f"), f2(a["ipc"]), f2(s, ".3f")])
    g.write(out, "tab-py311-detail.tex", g.table(
        "@{}lrrrrrrr@{}",
        ["Benchmark", "3.11 Minsts", "3.11 Mcycles", "3.11 IPC", "3.12 Minsts", "3.12 Mcycles", "3.12 IPC",
         "Speedup"], det,
        note="Absolute counts per measured region, baseline core, r0. Speedup: cycles of 3.12 / cycles of 3.11."))

    # ---------------- 3.11 rows in the sweep tables
    for sw, camp in sweeps:
        if camp.name not in camps:
            continue
        benches = camp.spec.get("benchmarks") or benches_all
        cells = []
        for pt in sw["points"]:
            vals = []
            for b in benches:
                a, e = eleven(camp.name, "baseline", b), eleven(camp.name, pt["id"], b)
                vals.append(None if a is None or e is None else e["cycles"] / a["cycles"])
            s = geo(vals)
            cells.append(f2(s, ".3f"))
            put(f"{sw['key']}SensDefaultEleven{pt['key']}", f2(s, ".3f"))
            xs = []
            for b in benches:
                a12, e = other(camp.name, pt["id"], "3.12", b), eleven(camp.name, pt["id"], b)
                xs.append(None if a12 is None or e is None else a12["cycles"] / e["cycles"])
            put(f"{sw['key']}XverEleven{pt['key']}", f2(geo(xs), ".3f"))
        add_row(out / f"tab-{sw['id']}-sens.tex", [tt(LABEL)] + cells)

    # ---------------- new table: every hardware point 3.12 ran, default engines of all releases
    # One row per distinct hardware; campaigns that hold the same point on different kernels are merged.
    points = {}
    for src, c in camps.items():
        order = list(sources)
        for r in c.planned:
            if r["point"] == "baseline":
                continue
            key = (r["hw"].rsplit("/", 1)[-1], tuple(r["overrides"]))
            p = points.setdefault(key, {"label": f"{r['parameter']}: {r['value']}", "cells": {},
                                        "order": order.index(src)})
            p["order"] = min(p["order"], order.index(src))
            p["cells"].setdefault(r["benchmark"], (src, r["point"]))
    versions = [VER] + g.VERSIONS
    pt_rows, point_speed, gaps = [], [], []
    for key, p in sorted(points.items(), key=lambda kv: (kv[1]["order"], kv[1]["label"])):
        benches = [b for b in benches_all if b in p["cells"]]

        def row_of(ver, b):
            src, pt = p["cells"][b]
            return eleven(src, pt, b) if ver == VER else other(src, pt, ver, b)

        sens = {}
        for ver in versions:
            vals = []
            for b in benches:
                a = eleven("baseline-v1", "baseline", b) if ver == VER else base.get("baseline", ver, "default", b, primary)
                e = row_of(ver, b)
                vals.append(None if a is None or e is None else e["cycles"] / a["cycles"])
            sens[ver] = geo(vals)
        xs = []
        for b in benches:
            a12, e = row_of("3.12", b), row_of(VER, b)
            xs.append(None if a12 is None or e is None else a12["cycles"] / e["cycles"])
        sp = geo(xs)
        if sp is not None:
            point_speed.append((sp, p["label"], len(benches)))
        if sens[VER] is not None and sens["3.12"] is not None:
            gaps.append((abs(sens[VER] - sens["3.12"]), p["label"], sens[VER], sens["3.12"], len(benches)))
        pt_rows.append([tt(p["label"].replace(" (baseline 1024)", "").replace(" (baseline 250,000)", "")
                           .replace(" (capacity-unlimited reference)", "")), str(len(benches)), f2(sp, ".3f")]
                       + [f2(sens[v], ".3f") for v in versions])
    g.write(out, "tab-py311-points.tex", g.table(
        "@{}lrrrrrrr@{}",
        ["Hardware point (one change from the baseline)", "Kernels", "3.12 / 3.11"] + versions, pt_rows,
        note="Default engines. 3.12 / 3.11: geomean of cycles of 3.12 default / cycles of 3.11 default at that point "
             "(above 1: 3.11 is faster). Columns 3.11 to 3.15: sensitivity, geomean of cycles at the point / cycles at "
             "the baseline, same release and kernels."))
    put("PointsEleven", str(len(points)))
    eight = [x for x in point_speed if x[2] == len(benches_all)]
    put("PointsAllKernelsEleven", str(len(eight)) if eight else f2(None))
    put("PointSpeedAllMinEleven", f2(min(eight)[0] if eight else None, ".3f"))
    put("PointSpeedAllMaxEleven", f2(max(eight)[0] if eight else None, ".3f"))
    top = max(gaps) if gaps else None
    put("SensGapMaxWhatEleven", tt(top[1]) if top else f2(None))
    put("SensGapMaxEleven", f2(top[2] if top else None, ".3f"))
    put("SensGapMaxTwelveEleven", f2(top[3] if top else None, ".3f"))

    # ---------------- layout spread of the 3.11 build (kept apart from the study's figures)
    by_pad = [geo([None if a is None or e is None else a["cycles"] / e["cycles"] for a, e in
                   ((base.get("baseline", "3.12", "default", b, r), eleven("baseline-v1", "baseline", b, r))
                    for b in benches_all)]) for r in reps]
    put("CrossGeoMinEleven", f2(min(by_pad) if complete(by_pad) else None, ".3f"))
    put("CrossGeoMaxEleven", f2(max(by_pad) if complete(by_pad) else None, ".3f"))
    moves = []  # largest change of a kernel's instruction count with the environment padding
    for b in benches_all:
        n = [eleven("baseline-v1", "baseline", b, r) for r in reps]
        if complete(n):
            moves.append((max(abs(x["insts"] / n[0]["insts"] - 1) for x in n) * 100, b))
    top = max(moves) if moves else None
    put("PadInstsMaxPctEleven", f2(top[0] if top else None, ".1f"))
    put("PadInstsMaxWhatEleven", tt(top[1]) if top else f2(None))
    put("PadInstsOtherMaxPctEleven", f2(sorted(moves)[-2][0] if len(moves) > 1 else None))
    spreads = []
    for b in benches_all:
        cyc = [eleven("baseline-v1", "baseline", b, r) for r in reps]
        if complete(cyc):
            cs = [c["cycles"] for c in cyc]
            spreads.append(((max(cs) - min(cs)) / cs[0] * 100, b))
    spreads.sort()
    n = len(spreads)
    put("LayoutSpreadMedianPctEleven", f2((spreads[(n - 1) // 2][0] + spreads[n // 2][0]) / 2 if n else None))
    put("LayoutSpreadMaxPctEleven", f2(spreads[-1][0] if n else None))
    put("LayoutSpreadMaxWhatEleven", tt(spreads[-1][1]) if n else f2(None))

    # ---------------- run accounting
    cs = list(camps.values())
    put("CampaignsEleven", str(len(cs)))
    put("RunsEleven", str(sum(len(c.planned) for c in cs)))
    put("AcceptedEleven", str(sum(len(c.rows) for c in cs)))
    put("RejectedEleven", str(sum(len(c.rejected) for c in cs)))
    put("PendingEleven", str(sum(len(c.missing) for c in cs)))
    put("RetriedEleven", str(sum(len(c.retried) for c in cs)))

    # ---------------- dispatch structure (C0 for 3.11 was saved apart from c0.json)
    saved = data / spec["c0"]
    bm = json.loads((data / "build/cpython/3.11/default/build-manifest.json").read_text())
    if not saved.exists():
        raise g.ReportError(f"py311: {saved} is missing: run analysis/g10_g12_checks.py v311")
    v = json.loads(saved.read_text())
    if v["executable_sha256"] != bm["executable"]["sha256"]:
        raise g.ReportError(f"py311: {saved} describes a different executable from the 3.11 build")
    sites, size = str(v["c0"]["eval_jmp_indirect"]), g.thousands(v["c0"]["eval_bytes"])
    path = out / "tab-builds.tex"
    lines = path.read_text().split("\n")
    for i, line in enumerate(lines):
        if line.startswith("3.11 & default &"):
            lines[i] = " & ".join(line.split(" & ")[:-2] + [sites, size]) + r" \\"
    path.write_text("\n".join(lines))
    put("CzDefaultEleven", sites)
    put("CzBytesDefaultEleven", size)
