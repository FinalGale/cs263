"""The fetch-width point added to the report after the draft (campaign G19, decision D34).

Called by analysis/report_assets.py. It reads the campaign named under
"fetch_width" in analysis/report_config.json and its baseline points in the
baseline campaign (repeat r0), and only adds: three tables (tab-fetch-ranking,
tab-fetch-speedup, tab-fetch-sens) and macros whose names start with the
configured prefix. No run of the campaign enters any other number. The macros
{prefix}Ssit* are a post-hoc reference from the existing store-set runs
("store_set_ref"): the same ratios at fetch-8 with a 4096-entry table.

Switch dispatch (D35), added after the first fetch-width results: "switch" in
the config names a second campaign with the default-switch control at the same
point, and its fetch-8 reference runs. It adds tab-fetch-switch-ranking,
tab-fetch-switch-kernels and macros {prefix}Switch*, with the same gates,
definitions and margins, and its own "expect". Nothing above reads these runs.

Definitions (measured region; w is the baseline or the narrow-fetch point):
  speedup(e, w)   cycles(default, w) / cycles(e, w); above 1: e is faster
  jit ratio(w)    cycles(jit-on, w) / cycles(jit-off, w); below 1: JIT faster
  sensitivity(e)  cycles(e, narrow) / cycles(e, baseline)
  geomeans        over all eight kernels, and over the kernels where fetch
                  waits on the I-cache for less than the configured share of
                  cycles at the baseline in both jit-off and jit-on
  ranking         the configurations ordered by speedup, fastest first. A pair
                  that changes order is an engine effect only if the two differ
                  by more than the margin at both points (D34).

Refuses to build if a run's resolved hardware differs from the baseline run's
in anything but fetchWidth, if its instruction count differs, if any cycle
fetched more than the configured width, if the I-cache criterion selects other
kernels than the configured ones, or (with every run it needs present) if what
report/addendum-fetchwidth.tex asserts no longer holds ("expect" in the config).
"""

import json
import math
from pathlib import Path

import cs263stats

ENGINES = [("Default", "default"), ("TailCall", "tailcall"), ("JitOff", "jit-off"), ("JitOn", "jit-on")]
PARAM = "cpu.o3_params.fetchWidth"


def flat(x, prefix=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from flat(v, f"{prefix}{k}.")
    else:
        yield prefix[:-1], x


def gate(g, camp, ref, new, width):
    """D34, D35: one hardware field, the same work, and the narrower fetch took effect.
    Returns the (reference, narrow) fetch widths."""
    hw = [dict(flat(json.loads((Path(r["dir"]) / "hardware.resolved.json").read_text()))) for r in (ref, new)]
    diff = sorted(k for k in set(hw[0]) | set(hw[1]) if hw[0].get(k) != hw[1].get(k))
    if diff != [PARAM] or hw[1][PARAM] != width:
        raise g.ReportError(f"[{camp.name}] {new['run_id']}: hardware differs from {ref['run_id']} in {diff}")
    if ref["insts"] != new["insts"]:
        raise g.ReportError(f"[{camp.name}] {new['run_id']} retires {new['insts']:.0f} instructions, "
                            f"{ref['run_id']} {ref['insts']:.0f}")
    d = Path(new["dir"])
    prefix = json.loads((d / "manifest.json").read_text())["core_stat_prefix"]
    most = float(cs263stats.parse_first_dump(d / "m5out" / "stats.txt")[prefix + "fetch.nisnDist::max_value"])
    if most > width:
        raise g.ReportError(f"[{camp.name}] {new['run_id']}: {most:.0f} instructions fetched in one cycle")
    return int(hw[0][PARAM]), int(hw[1][PARAM])


def add(g, *, cfg, raw, out, checks, draft, base, put):
    """g is the report_assets module (its loaders and formatting helpers)."""
    spec = cfg.get("fetch_width")
    if not spec:
        return
    camp = g.Campaign(raw, spec["campaign"], checks, draft)
    pre, point, ver, width = spec["prefix"], spec["point"], spec["version"], spec["width"]
    benches = g.BENCHES
    primary = cfg["baseline"]["primary_repeat"]

    cyc, waits = {}, {}
    widths = set()
    for _, eng in ENGINES:
        for b in benches:
            ref = base.get("baseline", ver, eng, b, primary)
            new = camp.get(point, ver, eng, b, primary)
            for w, row in (("base", ref), ("narrow", new)):
                if row is None:
                    continue
                d = Path(row["dir"])
                prefix = json.loads((d / "manifest.json").read_text())["core_stat_prefix"]
                st = cs263stats.parse_first_dump(d / "m5out" / "stats.txt")
                cyc[(w, eng, b)] = row["cycles"]
                waits[(w, eng, b)] = float(st.get(prefix + "fetch.status::icacheWaitResponse", 0)) / row["cycles"]
            if ref is None or new is None:
                continue
            widths.add(gate(g, camp, ref, new, width))

    limit = spec["icache_wait_limit"]
    read = [b for b in benches
            if all(("base", e, b) in waits and waits[("base", e, b)] < limit for e in ("jit-off", "jit-on"))]
    if read != spec["read_kernels"] and not draft:
        raise g.ReportError(f"[{camp.name}] the I-cache criterion selects {read}, not {spec['read_kernels']}")
    read = spec["read_kernels"]
    others = [b for b in benches if b not in read]
    sets = [("All", benches), ("Read", read), ("Other", others)]
    points = [("Base", "base"), ("Narrow", "narrow")]

    def ratio(num, den):
        a, b = cyc.get(num), cyc.get(den)
        return None if a is None or b is None else a / b

    def geo(xs):
        return g.gmean(xs) if all(x is not None for x in xs) else None

    def speed(w, eng, ks):
        return geo([ratio((w, "default", b), (w, eng, b)) for b in ks])

    def jit(w, ks):
        return geo([ratio((w, "jit-on", b), (w, "jit-off", b)) for b in ks])

    def sens(eng, ks):
        return geo([ratio(("narrow", eng, b), ("base", eng, b)) for b in ks])

    f3 = lambda x: g.f2(x, ".3f")  # noqa: E731

    # ---------------- values and macros
    groups = [(name, ks) for name, ks in sets] + [(g.BKEY[b], [b]) for b in benches]
    for name, ks in groups:
        for ek, eng in ENGINES:
            for pk, w in points:
                put(f"{pre}Sp{pk}{ek}{name}", f3(speed(w, eng, ks)))
            put(f"{pre}Sens{ek}{name}", f3(sens(eng, ks)))
        for pk, w in points:
            put(f"{pre}Jit{pk}{name}", f3(jit(w, ks)))
        a, b = jit("base", ks), jit("narrow", ks)
        put(f"{pre}JitMove{name}", g.fsign(None if a is None or b is None else (b - a) * 100))

    # ---------------- ranking
    def order(w, ks):
        sp = {eng: speed(w, eng, ks) for _, eng in ENGINES}
        if any(v is None for v in sp.values()):
            return None
        return sorted(sp, key=lambda e: -sp[e])

    def order_tex(o):
        return "---" if o is None else " $>$ ".join(g.ELABEL[e] for e in o)

    def swaps(ks, margin):
        """Pairs whose order differs between the two points: (a, b, engine effect?)."""
        out_ = []
        for i, (_, a) in enumerate(ENGINES):
            for _, b in ENGINES[i + 1:]:
                r = [geo([ratio((w, a, k), (w, b, k)) for k in ks]) for _, w in points]
                if None in r or (math.log(r[0]) > 0) == (math.log(r[1]) > 0):
                    continue
                out_.append((a, b, all(abs(x - 1) > margin for x in r)))
        return out_

    def pairs_tex(ps):
        return "; ".join(f"{g.ELABEL[a]} and {g.ELABEL[b]}" for a, b, _ in ps) or "none"

    found = {}
    for name, ks in sets:
        sw = swaps(ks, spec["margin_geomean"])
        for pk, w in points:
            put(f"{pre}Order{pk}{name}", order_tex(order(w, ks)))
        put(f"{pre}Swaps{name}", str(len(sw)))
        put(f"{pre}SwapsEngine{name}", str(sum(e for _, _, e in sw)))
        put(f"{pre}SwapPairs{name}", pairs_tex(sw))
        found[name] = {"base": order("base", ks), "narrow": order("narrow", ks),
                       "engine_swaps": [[a, b] for a, b, e in sw if e]}
    changed, engine_changed, near = [], [], 0
    for bn in benches:
        sw = swaps([bn], spec["margin_kernel"])
        if sw:
            changed.append(bn)
        if any(e for _, _, e in sw):
            engine_changed.append(bn)
        near += sum(not e for _, _, e in sw)

    def names(ks):
        return ", ".join(r"\texttt{" + g.tex_escape(b) + "}" for b in ks) or "none"

    put(f"{pre}KernelsSwapped", str(len(changed)))
    put(f"{pre}KernelsSwappedNames", names(changed))
    put(f"{pre}KernelsEngineSwapped", str(len(engine_changed)))
    put(f"{pre}KernelsEngineSwappedNames", names(engine_changed))
    put(f"{pre}KernelsSameOrder", str(len(benches) - len(changed)))
    put(f"{pre}NearTieSwaps", str(near))
    found["kernels_engine_swapped"] = engine_changed

    a, b = jit("base", read), jit("narrow", read)
    outcome = None
    if a is not None and b is not None:
        move = (b - a) * 100
        outcome = "confirmed" if move >= 1 else "falsified" if move <= -1 else "neither confirmed nor falsified"
    put(f"{pre}HypOutcome", outcome or "---")
    found["h32"] = outcome

    # memory-order violations, narrow fetch against baseline, every configuration and kernel
    viol = []
    for _, eng in ENGINES:
        for b in benches:
            x, y = base.get("baseline", ver, eng, b, primary), camp.get(point, ver, eng, b, primary)
            viol.append(None if x is None or y is None else (y["memorder_violations"], x["memorder_violations"]))
    complete = all(v is not None for v in viol)
    put(f"{pre}ViolCells", str(len(viol)))
    put(f"{pre}ViolFellCells", str(sum(n < o for n, o in viol)) if complete else "---")
    shares = [n / o * 100 for n, o in viol if o] if complete else []
    put(f"{pre}ViolLeftMaxPct", g.f2(max(shares) if shares else None, ".0f"))
    put(f"{pre}ViolLeftMedianPct", g.f2(sorted(shares)[len(shares) // 2] if shares else None, ".0f"))

    # ---------------- ranges over kernels and engines, the I-cache criterion, accounting
    def span(name, vals, spec_=".3f"):
        ok = vals and all(v is not None for v in vals)
        put(f"{pre}{name}Min", g.f2(min(vals) if ok else None, spec_))
        put(f"{pre}{name}Max", g.f2(max(vals) if ok else None, spec_))

    span("SensCell", [ratio(("narrow", e, k), ("base", e, k)) for _, e in ENGINES for k in benches])
    for label, ks in (("Read", read), ("Other", others)):
        span(f"Wait{label}", [waits[("base", e, k)] * 100 if ("base", e, k) in waits else None
                              for e in ("jit-off", "jit-on") for k in ks], ".1f")
    put(f"{pre}WaitLimitPct", f"{limit * 100:.0f}")
    put(f"{pre}ReadNames", names(read))
    put(f"{pre}ReadCount", str(len(read)))
    put(f"{pre}Width", str(width))
    put(f"{pre}BaseWidth", str(widths.pop()[0]) if len(widths) == 1 else "---")
    put(f"{pre}MarginGeoPct", f"{spec['margin_geomean'] * 100:.0f}")
    put(f"{pre}MarginKernelPct", f"{spec['margin_kernel'] * 100:.0f}")
    put(f"{pre}Runs", str(len(camp.planned)))
    put(f"{pre}Accepted", str(len(camp.rows)))
    put(f"{pre}Rejected", str(len(camp.rejected)))
    put(f"{pre}Pending", str(len(camp.missing)))
    put(f"{pre}Retried", str(len(camp.retried)))

    # ---------------- post hoc (D34): the store-set artifact at fetch-8, from existing runs with a larger table
    ref = spec["store_set_ref"]
    ssit = [g.Campaign(raw, name, checks, draft) for name in ref["campaigns"]]

    def larger(eng, b):
        row = next((r for c in ssit if (r := c.get(ref["point"], ver, eng, b, primary)) is not None), None)
        std = base.get("baseline", ver, eng, b, primary)
        if row is not None and std is not None and row["insts"] != std["insts"]:
            raise g.ReportError(f"[{camp.name}] store-set reference {row['run_id']} did different work from {std['run_id']}")
        return None if row is None else row["cycles"]

    def larger_ratio(num, den, ks):
        out_ = []
        for b in ks:
            a, d = larger(num, b), larger(den, b)
            out_.append(None if a is None or d is None else a / d)
        return geo(out_)

    for name, ks in sets[:2] + [(g.BKEY[b], [b]) for b in benches]:
        put(f"{pre}SsitSpTailCall{name}", f3(larger_ratio("default", "tailcall", ks)))
    put(f"{pre}SsitSpJitOffNbody", f3(larger_ratio("default", "jit-off", ["nbody"])))
    put(f"{pre}SsitSpJitOnNbody", f3(larger_ratio("default", "jit-on", ["nbody"])))
    put(f"{pre}SsitJitNbody", f3(larger_ratio("jit-on", "jit-off", ["nbody"])))
    for pk, row in (("Base", base.get("baseline", ver, "default", "nbody", primary)),
                    ("Narrow", camp.get(point, ver, "default", "nbody", primary))):
        put(f"{pre}Viol{pk}DefaultNbody", "---" if row is None else g.thousands(row["memorder_violations"]))

    # guard what the text asserts; the order of near-equal configurations is printed from macros and not pinned
    expect = spec.get("expect")
    sens_by = {k: {e: sens(e, ks) for _, e in ENGINES} for k, ks in sets[1:]}
    moved = {f"{b}/{e}": (speed("base", e, [b]), speed("narrow", e, [b]))
             for b, e in (("richards", "jit-on"), ("deltablue", "jit-off"))}
    tail_read = [speed("base", "tailcall", read), larger_ratio("default", "tailcall", read),
                 speed("narrow", "tailcall", read)]
    jit_on_nbody = [speed("base", "jit-on", ["nbody"]), larger_ratio("default", "jit-on", ["nbody"]),
                    speed("narrow", "jit-on", ["nbody"])]
    needed = ([found[n][w] for n in ("All", "Read") for _, w in points] + [found["h32"]]
              + [v for d in sens_by.values() for v in d.values()] + [v for p in moved.values() for v in p]
              + tail_read + jit_on_nbody)
    if expect is not None and all(v is not None for v in needed):
        got = {
            "first": sorted({found[n][w][0] for n in ("All", "Read") for _, w in points}),
            "read_order_unchanged": found["Read"]["base"] == found["Read"]["narrow"],
            "engine_swaps": sum(len(found[n]["engine_swaps"]) for n, _ in sets) + len(found["kernels_engine_swapped"]),
            "read_tailcall_lead_within_margin": tail_read[2] - 1 < spec["margin_geomean"],
            "default_least_sensitive": {k: min(d, key=d.get) == "default" for k, d in sens_by.items()},
            "behind_then_within_kernel_margin": {k: a < 1 and abs(b - 1) < spec["margin_kernel"]
                                                 for k, (a, b) in moved.items()},
            "read_tailcall_lead_mostly_store_set": tail_read[0] - tail_read[1] > (tail_read[0] - tail_read[2]) / 2,
            "nbody_jit_on_lead_partly_store_set": jit_on_nbody[2] < jit_on_nbody[1] < jit_on_nbody[0],
            "h32": found["h32"],
        }
        if got != expect:
            raise g.ReportError(f"[{camp.name}] the data give {json.dumps(got)}, "
                                f"report/addendum-fetchwidth.tex was written for {json.dumps(expect)}")

    if spec.get("switch"):
        add_switch(g, spec=spec, raw=raw, out=out, checks=checks, draft=draft, base=base, narrow=camp,
                   cyc=cyc, read=read, put=put)

    # ---------------- tables
    tt = g.tex_escape
    rows = []
    for _, eng in ENGINES:
        rows.append([tt(g.ELABEL[eng])]
                    + [f3(speed(w, eng, ks)) for _, ks in sets[:2] for _, w in points]
                    + [f3(sens(eng, ks)) for _, ks in sets[:2]])
    rows += ["MIDRULE", ["JIT on / JIT off (cycles)"] + [f3(jit(w, ks)) for _, ks in sets[:2] for _, w in points]
             + ["---", "---"]]
    g.write(out, "tab-fetch-ranking.tex", g.table(
        "@{}lrrrrrr@{}",
        ["3.15", "8 kernels: fetch 8", "fetch 4", f"{len(read)} kernels: fetch 8", "fetch 4",
         "Sens.: 8", f"Sens.: {len(read)}"], rows,
        note="Geomeans. First four columns: speedup over default at the same fetch width (above 1: faster); the last row "
             "is a cycle ratio (below 1: the JIT is faster). Sens.: cycles at fetch-4 / cycles at fetch-8."))

    short = {"default": "def", "tailcall": "tail", "jit-off": "off", "jit-on": "on"}

    def short_order(o):
        return "---" if o is None else " $>$ ".join(short[e] for e in o)

    sp_rows = []
    for bn in benches:
        sp_rows.append([tt(bn) + (r"$^{*}$" if bn in read else "")]
                       + [f3(speed(w, e, [bn])) for e in ("tailcall", "jit-off", "jit-on") for _, w in points]
                       + [short_order(order(w, [bn])) for _, w in points])
    g.write(out, "tab-fetch-speedup.tex", g.table(
        "@{}lrrrrrrll@{}",
        ["Kernel", "tail 8", "tail 4", "off 8", "off 4", "on 8", "on 4", "Order, fetch 8", "Order, fetch 4"], sp_rows,
        note="Speedup over default at the same fetch width (above 1: faster). tail: tail-call; off, on: the JIT build with "
             "the JIT off and on; def: default (speedup 1). Order: fastest first. * read kernel (I-cache criterion)."))

    se_rows = []
    for bn in benches:
        se_rows.append([tt(bn) + (r"$^{*}$" if bn in read else "")]
                       + [g.f2(waits[("base", e, bn)] * 100 if ("base", e, bn) in waits else None, ".1f")
                          for e in ("jit-off", "jit-on")]
                       + [f3(sens(e, [bn])) for _, e in ENGINES]
                       + [f3(jit(w, [bn])) for _, w in points])
    g.write(out, "tab-fetch-sens.tex", g.table(
        "@{}lrrrrrrrr@{}",
        ["Kernel", "wait off (\\%)", "wait on (\\%)", "default", "tail-call", "JIT off", "JIT on",
         "on/off 8", "on/off 4"], se_rows,
        note="wait: share of cycles in which fetch waits on the I-cache at fetch-8. Middle four: cycles at fetch-4 / "
             "cycles at fetch-8. on/off: cycles of JIT on / JIT off. * read kernel."))


def add_switch(g, *, spec, raw, out, checks, draft, base, narrow, cyc, read, put):
    """Switch dispatch beside the four configurations (D35). cyc holds their cycles."""
    sw = spec["switch"]
    eng = sw["engine"]
    camp = g.Campaign(raw, sw["campaign"], checks, draft)
    refs = g.Campaign(raw, sw["reference"]["campaign"], checks, draft)
    pre, point, ver, width = spec["prefix"] + "Switch", spec["point"], spec["version"], spec["width"]
    benches = g.BENCHES
    primary = "r0"
    engines = [e for _, e in ENGINES] + [eng]
    label = {**g.ELABEL, eng: "switch"}
    cyc = dict(cyc)
    viol = []
    for b in benches:
        ref = refs.get(sw["reference"]["point"], ver, eng, b, primary)
        new = camp.get(point, ver, eng, b, primary)
        for w, row in (("base", ref), ("narrow", new)):
            if row is not None:
                cyc[(w, eng, b)] = row["cycles"]
        if ref is None or new is None:
            viol.append(None)
            continue
        gate(g, camp, ref, new, width)
        viol.append((new["memorder_violations"], ref["memorder_violations"]))

    sets = [("All", benches), ("Read", read), ("Other", [b for b in benches if b not in read])]
    points = [("Base", "base"), ("Narrow", "narrow")]

    def ratio(num, den):
        a, b = cyc.get(num), cyc.get(den)
        return None if a is None or b is None else a / b

    def geo(xs):
        return g.gmean(xs) if all(x is not None for x in xs) else None

    def speed(w, e, ks):
        return geo([ratio((w, "default", b), (w, e, b)) for b in ks])

    def sens(e, ks):
        return geo([ratio(("narrow", e, b), ("base", e, b)) for b in ks])

    def order(w, ks):
        sp = {e: speed(w, e, ks) for e in engines}
        if any(v is None for v in sp.values()):
            return None
        return sorted(sp, key=lambda e: -sp[e])

    def order_tex(o):
        return "---" if o is None else " $>$ ".join(label[e] for e in o)

    def place(o):
        return "---" if o is None else str(o.index(eng) + 1)

    def swaps(ks, margin):
        """Configurations that change order with switch between the two points: (other, engine effect?)."""
        res = []
        for _, other in ENGINES:
            r = [geo([ratio((w, other, k), (w, eng, k)) for k in ks]) for _, w in points]
            if None in r or (math.log(r[0]) > 0) == (math.log(r[1]) > 0):
                continue
            res.append((other, all(abs(x - 1) > margin for x in r)))
        return res

    f3 = lambda x: g.f2(x, ".3f")  # noqa: E731

    # ---------------- values and macros
    places, engine_swaps = {}, []
    for name, ks in sets + [(g.BKEY[b], [b]) for b in benches]:
        single = len(ks) == 1
        moved = swaps(ks, spec["margin_kernel"] if single else spec["margin_geomean"])
        engine_swaps += [[name, other] for other, effect in moved if effect]
        for pk, w in points:
            o = order(w, ks)
            put(f"{pre}Sp{pk}{name}", f3(speed(w, eng, ks)))
            put(f"{pre}Place{pk}{name}", place(o))
            put(f"{pre}Order{pk}{name}", order_tex(o))
            places[(w, name)] = None if o is None else o.index(eng) + 1
        put(f"{pre}Sens{name}", f3(sens(eng, ks)))
        put(f"{pre}Swaps{name}", str(len(moved)))
        put(f"{pre}SwapsWith{name}", ", ".join(label[o] for o, _ in moved) or "none")

    def names(ks):
        return ", ".join(r"\texttt{" + g.tex_escape(b) + "}" for b in ks) or "none"

    both = all(places[(w, g.BKEY[b])] is not None for b in benches for _, w in points)
    moved_kernels = [b for b in benches if both and places[("base", g.BKEY[b])] != places[("narrow", g.BKEY[b])]]
    put(f"{pre}KernelsMoved", str(len(moved_kernels)) if both else "---")
    put(f"{pre}KernelsMovedNames", names(moved_kernels) if both else "---")
    put(f"{pre}KernelsSamePlace", str(len(benches) - len(moved_kernels)) if both else "---")
    near = [effect for b in benches for _, effect in swaps([b], spec["margin_kernel"])]
    put(f"{pre}KernelSwaps", str(len(near)) if both else "---")
    put(f"{pre}EngineSwaps", str(len(engine_swaps)) if both else "---")
    for w, pk in (("base", "Base"), ("narrow", "Narrow")):
        last = [b for b in benches if places[(w, g.BKEY[b])] == len(engines)]
        put(f"{pre}KernelsLast{pk}", str(len(last)) if both else "---")

    complete = all(v is not None for v in viol)
    nbody = viol[benches.index("nbody")]
    put(f"{pre}ViolBaseNbody", "---" if nbody is None else g.thousands(nbody[1]))
    put(f"{pre}ViolNarrowNbody", "---" if nbody is None else g.thousands(nbody[0]))
    put(f"{pre}ViolCells", str(len(viol)))
    put(f"{pre}ViolFellCells", str(sum(n < o for n, o in viol)) if complete else "---")
    put(f"{pre}Runs", str(len(camp.planned)))
    put(f"{pre}Accepted", str(len(camp.rows)))
    put(f"{pre}Rejected", str(len(camp.rejected)))
    put(f"{pre}Pending", str(len(camp.missing)))

    # guard what the text asserts
    expect = sw.get("expect")
    needed = [order(w, ks) for _, ks in sets for _, w in points]
    if expect is not None and complete and both and None not in needed:
        default_viol = base.get("baseline", ver, "default", "nbody", primary)["memorder_violations"]
        below = {b: order("narrow", [b])[places[("narrow", g.BKEY[b])]:] for b in benches
                 if places[("narrow", g.BKEY[b])] < len(engines)}
        got = {
            "places": {n: [places[("base", n)], places[("narrow", n)]]
                       for n in [n for n, _ in sets] + [g.BKEY[b] for b in benches]},
            "behind_switch_at_narrow": below,
            "engine_swaps": engine_swaps,
            "beyond_geomean_margin_of_all": {
                n: all(abs(speed(w, eng, ks) / speed(w, e, ks) - 1) > spec["margin_geomean"]
                       for _, w in points for _, e in ENGINES) for n, ks in sets[:2]},
            "speedup_fell": {n: speed("narrow", eng, ks) < speed("base", eng, ks) for n, ks in sets[:2]},
            "nbody_default_has_more_violations_at_base": default_viol > nbody[1],
        }
        if got != expect:
            raise g.ReportError(f"[{camp.name}] the data give {json.dumps(got)}, "
                                f"report/addendum-fetchwidth.tex was written for {json.dumps(expect)}")

    # ---------------- tables
    tt = g.tex_escape
    rows = []
    for e in engines:
        rows.append([tt(label[e]) + (r"$^{\dagger}$" if e == eng else "")]
                    + [f3(speed(w, e, ks)) for _, ks in sets[:2] for _, w in points]
                    + [f3(sens(e, ks)) for _, ks in sets[:2]])
    g.write(out, "tab-fetch-switch-ranking.tex", g.table(
        "@{}lrrrrrr@{}",
        ["3.15", "8 kernels: fetch 8", "fetch 4", f"{len(read)} kernels: fetch 8", "fetch 4",
         "Sens.: 8", f"Sens.: {len(read)}"], rows,
        note="Geomeans, defined as in the first table of this section. "
             r"$^{\dagger}$ added after the first fetch-width results (D35); the other rows repeat that table."))

    k_rows = []
    for b in benches:
        k_rows.append([tt(b) + (r"$^{*}$" if b in read else "")]
                      + [f3(speed(w, eng, [b])) for _, w in points]
                      + [place(order(w, [b])) for _, w in points]
                      + [f3(sens("default", [b])), f3(sens(eng, [b]))])
    g.write(out, "tab-fetch-switch-kernels.tex", g.table(
        "@{}lrrrrrr@{}",
        ["Kernel", "switch 8", "switch 4", "Place, fetch 8", "Place, fetch 4", "Sens.: default", "Sens.: switch"],
        k_rows,
        note="Added after the first fetch-width results (D35). switch: speedup over default at the same fetch width. "
             "Place: position of switch among the five configurations, 1 fastest. Sens.: cycles at fetch-4 / cycles "
             "at fetch-8. * read kernel."))
