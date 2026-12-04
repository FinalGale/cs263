"""Random function orders (G21, docs/decisions.md D33): the tail-call comparison as a distribution.

Called by analysis/report_assets.py for the "layout_shuffle" entry of analysis/report_config.json. It reads the runs
of l10-layout-shuffle-seeds-v1 (3.15 default and tail-call, each linked by ld.lld without shuffling and with
--shuffle-sections for ten seeds, at two hardware points) and writes the tables, the figure and the number macros of
the report's addendum. The aggregation and the verdict rule were fixed in D33 before any run; this file implements
them and adds nothing:

  L[e,s]       mean over the eight kernels of ln(cycles) for engine e, seed s (log of one build's geomean)
  estimate R   exp(mean_s L[tailcall,s] - mean_s L[default,s]): tail-call / default CYCLE RATIO (below 1: tail-call faster)
  noise        sample standard deviation of L[e,s] over the seeds of one engine
  interval     R * exp(+-2 SE), SE = sqrt(sd_default^2 / n_default + sd_tailcall^2 / n_tailcall)
  p            exact two-sided permutation test on |mean L[A] - mean L[B]| over every split of the builds
  cross pairs  all n x n ratios exp(L[tailcall,i] - L[default,j])

The macros here are cycle ratios, the convention of the report's main text, computed from the raw cycle counts and
never as the reciprocal of a printed speedup. A build enters only if it passes the acceptance test of D33; a build
that fails is excluded from both hardware points and named in the tables' notes.
"""

import itertools
import json
import math

ENGINES = (("Default", "default"), ("TailCall", "tailcall"))
DISPATCH_TOLERANCE = 10  # committed indirect jumps, against the -lld reference (D18 item 4, D29)
VERDICT_P = 0.05


def mean(xs):
    return sum(xs) / len(xs)


def sd(xs):
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def median(xs):
    s = sorted(xs)
    return (s[(len(s) - 1) // 2] + s[len(s) // 2]) / 2


def permutation_p(a, b):
    """Exact two-sided permutation test for a difference of means: the share of all splits of a+b into groups of
    len(a) and len(b) whose |mean difference| is at least the observed one (the observed split included)."""
    pool, n, m = a + b, len(a), len(b)
    total = sum(pool)
    observed = abs(sum(a) / n - sum(b) / m)
    hits = count = 0
    for combo in itertools.combinations(pool, n):
        s = sum(combo)
        count += 1
        hits += abs(s / n - (total - s) / m) >= observed - 1e-12
    return hits / count, count


def compare(a, b):
    """Statistics of D33 for two samples of log cycles (a: default, b: tail-call)."""
    ratio = math.exp(mean(b) - mean(a))
    se = math.sqrt(sd(a) ** 2 / len(a) + sd(b) ** 2 / len(b))
    p, splits = permutation_p(a, b)
    cross = sorted(math.exp(y - x) for x in a for y in b)
    return {"ratio": ratio, "se": se, "lo": ratio * math.exp(-2 * se), "hi": ratio * math.exp(2 * se), "p": p, "splits": splits,
            "cross_min": cross[0], "cross_median": median(cross), "cross_max": cross[-1],
            "cross_below": sum(1 for c in cross if c < 1.0), "cross_n": len(cross)}


def verdict(stat, claim_lo, claim_hi):
    """The verdict rule of D33: (a) stands out, then (b) survives or (c) a different size; otherwise (d)."""
    if not (stat["hi"] < 1.0 and stat["p"] < VERDICT_P):
        return "not-distinguishable"
    if stat["lo"] <= claim_hi and stat["hi"] >= claim_lo:
        return "survives"
    return "larger" if stat["hi"] < claim_lo else "smaller"


def fmt_p(p):
    return f"{p:.3f}" if p >= 0.001 else f"{p:.1e}".replace("e-0", r"\times 10^{-").replace("e-", r"\times 10^{-") + "}"


def report(ls, camp, campaign_named, data, out, put, h, draft):
    """Write the addendum's assets. h is the report_assets module (table helpers, kernel list, plot style)."""
    ver, seeds, benches = ls["version"], ls["seeds"], h.BENCHES
    points = ls["points"]
    pre = ls["prefix"]

    def run(point, build, b):
        return camp.get(point["id"], ver, build, b, "r0")

    # ---- acceptance (D33): static check, then dispatch count against the -lld reference and equal instruction counts
    static_path = data / ls["static"]
    if not static_path.exists():
        if not draft:
            raise h.ReportError(f"[{camp.name}] {static_path} is missing: run analysis/g20_checks.py --seeds ... --out {ls['static']}")
        static = None
    else:
        static = json.loads(static_path.read_text())
        if static.get("seeds") != seeds:
            raise h.ReportError(f"[{camp.name}] {static_path} covers seeds {static.get('seeds')}, the report wants {seeds}")
    usable, excluded, pending = {}, [], []
    disp_max, inst_max, gate_cells, gate_fail = 0, 0.0, 0, 0
    for _, eng in ENGINES:
        ref = f"{eng}-lld"
        usable[eng] = []
        for build in [ref] + [f"{eng}-shuf{n}" for n in seeds]:
            rows = {(p["id"], b): run(p, build, b) for p in points for b in benches}
            if any(r is None for r in rows.values()):
                pending.append(build)
                continue
            reasons = []
            if static is not None and not static[eng][build]["static_pass"]:
                reasons.append("static check")
            for b in benches:
                gate_cells += 1
                if len({int(rows[(p["id"], b)]["insts"]) for p in points}) != 1:
                    gate_fail += 1
                    reasons.append(f"{b}: instruction count differs between the hardware points")
            if build != ref and ref not in pending:
                for p in points:
                    for b in benches:
                        x, y = rows[(p["id"], b)], run(p, ref, b)
                        d = abs(int(x["committed_IndirectUncond"] - y["committed_IndirectUncond"]))
                        disp_max = max(disp_max, d)
                        inst_max = max(inst_max, abs(x["insts"] - y["insts"]) / y["insts"] * 100)
                        if d > DISPATCH_TOLERANCE:
                            reasons.append(f"{b} at {p['id']}: dispatch count {d} from the reference")
            if reasons:
                excluded.append((build, reasons))
            elif build != ref:
                usable[eng].append(build)
    if (excluded or pending) and not draft and any(b.endswith("-lld") for b in pending + [e[0] for e in excluded]):
        raise h.ReportError(f"[{camp.name}] a -lld reference build is missing or failed: {pending} {excluded}")

    put(f"{pre}Runs", str(len(camp.planned)))
    put(f"{pre}Accepted", str(len(camp.rows)))
    put(f"{pre}Rejected", str(len(camp.rejected)))
    put(f"{pre}Pending", str(len(camp.missing)))
    put(f"{pre}Retried", str(len(camp.retried)))
    put(f"{pre}Seeds", str(len(seeds)))
    put(f"{pre}Builds", str(2 * (len(seeds) + 1)))
    put(f"{pre}Excluded", str(len(excluded)))
    put(f"{pre}DispMax", str(disp_max))
    put(f"{pre}InstMaxPct", f"{inst_max:.3f}")
    put(f"{pre}GateCells", str(gate_cells))
    put(f"{pre}GateFail", str(gate_fail))
    for ek, eng in ENGINES:
        put(f"{pre}N{ek}", str(len(usable[eng])))
    if static is not None:
        entries = [v for _, eng in ENGINES for k, v in static[eng].items() if isinstance(v, dict)]
        shuffled = [v for v in entries if v["order_differs_from_reference"] is not None]
        put(f"{pre}StaticPass", f"all {len(entries)}" if static["all_pass"] else f"NOT all {len(entries)}")
        put(f"{pre}Linker", h.tex_escape(sorted({v["linker"] or "unknown" for v in entries})[0]) if len({v["linker"] for v in entries}) == 1 else "MIXED")
        kept = [v["adjacent_pairs_kept_vs_reference"] / (v["common_functions"] - 1) * 100 for v in shuffled]
        put(f"{pre}AdjKeptMinPct", f"{min(kept):.0f}")
        put(f"{pre}AdjKeptMaxPct", f"{max(kept):.0f}")
        for ek, eng in ENGINES:
            put(f"{pre}Functions{ek}", h.thousands(static[eng][f"{eng}-lld"]["functions"]))
            mods = {static[eng][f"{eng}-shuf{n}"]["eval_mod4096"] for n in seeds}
            put(f"{pre}EvalOffsets{ek}", str(len(mods)))
    note_excluded = ""
    if excluded:
        note_excluded = " Excluded by the acceptance test: " + "; ".join(f"{h.tex_escape(b)} ({h.tex_escape(r[0])})" for b, r in excluded) + "."
    if pending:
        note_excluded += f" Pending (DRAFT): {len(pending)} builds without all their runs."
    if min(len(usable[eng]) for _, eng in ENGINES) < 2:
        put(f"{pre}Ready", "no")
        return
    put(f"{pre}Ready", "yes")

    def std_row(point, eng, b):  # the standard GNU ld build of the same engine at this hardware point
        for rf in point["std"]:
            r = campaign_named(rf["campaign"]).get(rf["point"], ver, eng, b, "r0")
            if r is not None:
                return r
        return None

    summary_rows, layout_cols, fig_data, verdicts = [], {}, [], {}
    for point in points:
        pk = pre + point["key"]
        logc = {eng: {s: [math.log(run(point, s, b)["cycles"]) for b in benches] for s in usable[eng]} for _, eng in ENGINES}
        L = {eng: [mean(v) for v in logc[eng].values()] for _, eng in ENGINES}
        ref = {eng: [run(point, f"{eng}-lld", b) for b in benches] for _, eng in ENGINES}
        refL = {eng: mean([math.log(r["cycles"]) for r in ref[eng]]) for _, eng in ENGINES}
        g = compare(L["default"], L["tailcall"])

        # the three matched alignment pairs at this point, as cycle ratios from the raw runs (the figure under test)
        al = point["align"]
        acamp = campaign_named(al["campaign"])
        aligned = []
        for suffix in ("", "-fa32", "-fa64"):
            pair = []
            for eng in ("default", "tailcall"):
                rows = [std_row(point, eng, b) if not suffix else acamp.get(al["point"], ver, eng + suffix, b, "r0") for b in benches]
                if any(r is None for r in rows):
                    raise h.ReportError(f"[{camp.name}] no {eng}{suffix} run for the matched pairs at {point['id']}")
                pair.append(mean([math.log(r["cycles"]) for r in rows]))
            aligned.append(math.exp(pair[1] - pair[0]))
        claim_lo, claim_hi = min(aligned), max(aligned)
        v = verdict(g, claim_lo, claim_hi)
        verdicts[point["id"]] = v
        want = point.get("expect_verdict")
        if want and want != v and not draft:
            raise h.ReportError(f"[{camp.name}] verdict at {point['id']} is '{v}', but report/addendum-shuffle.tex was written for "
                                f"'{want}': reread the addendum and update analysis/report_config.json")

        put(f"{pk}Ratio", f"{g['ratio']:.3f}")
        put(f"{pk}GainPct", f"{(1 - g['ratio']) * 100:.1f}")
        put(f"{pk}Lo", f"{g['lo']:.3f}")
        put(f"{pk}Hi", f"{g['hi']:.3f}")
        put(f"{pk}GainLoPct", f"{(1 - g['hi']) * 100:.1f}")
        put(f"{pk}GainHiPct", f"{(1 - g['lo']) * 100:.1f}")
        put(f"{pk}SePct", f"{g['se'] * 100:.2f}")
        put(f"{pk}TwoSePct", f"{(math.exp(2 * g['se']) - 1) * 100:.1f}")
        put(f"{pk}PermP", fmt_p(g["p"]))
        put(f"{pk}PermSplits", h.thousands(g["splits"]))
        put(f"{pk}CrossMin", f"{g['cross_min']:.3f}")
        put(f"{pk}CrossMedian", f"{g['cross_median']:.3f}")
        put(f"{pk}CrossMax", f"{g['cross_max']:.3f}")
        put(f"{pk}CrossFaster", str(g["cross_below"]))
        put(f"{pk}CrossN", str(g["cross_n"]))
        put(f"{pk}CrossSlower", str(g["cross_n"] - g["cross_below"]))
        put(f"{pk}RefRatio", f"{math.exp(refL['tailcall'] - refL['default']):.3f}")
        put(f"{pk}AlignMin", f"{claim_lo:.3f}")
        put(f"{pk}AlignMax", f"{claim_hi:.3f}")
        put(f"{pk}AlignGainMinPct", f"{(1 - claim_hi) * 100:.1f}")
        put(f"{pk}AlignGainMaxPct", f"{(1 - claim_lo) * 100:.1f}")
        put(f"{pk}Verdict", v)
        put(f"{pk}PairSdPct", f"{math.sqrt(sd(L['default']) ** 2 + sd(L['tailcall']) ** 2) * 100:.1f}")
        inst = {eng: mean([math.log(run(point, s, b)["insts"]) for s in usable[eng] for b in benches]) for _, eng in ENGINES}
        put(f"{pk}InstRatio", f"{math.exp(inst['tailcall'] - inst['default']):.3f}")
        put(f"{pk}InstGainPct", f"{(1 - math.exp(inst['tailcall'] - inst['default'])) * 100:.1f}")
        for ek, eng in ENGINES:
            put(f"{pk}Sd{ek}Pct", f"{sd(L[eng]) * 100:.1f}")
            put(f"{pk}GeoRange{ek}Pct", f"{(math.exp(max(L[eng]) - min(L[eng])) - 1) * 100:.1f}")
            stdL = mean([math.log(std_row(point, eng, b)["cycles"]) for b in benches])
            put(f"{pk}LldVsStd{ek}", f"{math.exp(refL[eng] - stdL):.3f}")
            put(f"{pk}ShufVsLld{ek}", f"{math.exp(mean(L[eng]) - refL[eng]):.3f}")

        # ---- per kernel
        rows, spreads, triples, sds = [], {e: [] for _, e in ENGINES}, {e: [] for _, e in ENGINES}, {e: [] for _, e in ENGINES}
        signs = 0
        for i, b in enumerate(benches):
            row = [h.tex_escape(b.replace("_", " "))]
            inst_spread = 0.0
            for _, eng in ENGINES:
                cyc = [math.exp(v_[i]) for v_ in logc[eng].values()]
                rc = ref[eng][i]["cycles"]
                spreads[eng].append((max(cyc) - min(cyc)) / rc * 100)
                sds[eng].append(sd([v_[i] for v_ in logc[eng].values()]) * 100)
                # the spread a study with three layouts would have seen: mean over every triple of orders
                triples[eng].append(mean([(max(t) - min(t)) / rc * 100 for t in itertools.combinations(cyc, 3)]))
                ins = [run(point, s, b)["insts"] for s in usable[eng]]
                inst_spread = max(inst_spread, (max(ins) - min(ins)) / ref[eng][i]["insts"] * 100)
            k = compare([v_[i] for v_ in logc["default"].values()], [v_[i] for v_ in logc["tailcall"].values()])
            signs += k["cross_below"] in (0, k["cross_n"])
            row += [f"{spreads['default'][-1]:.1f}", f"{spreads['tailcall'][-1]:.1f}", f"{sds['default'][-1]:.1f}", f"{sds['tailcall'][-1]:.1f}",
                    f"{inst_spread:.3f}", f"{k['ratio']:.3f}", f"{k['lo']:.3f}--{k['hi']:.3f}",
                    f"{k['cross_min']:.3f}--{k['cross_max']:.3f}", f"{k['cross_below']}/{k['cross_n']}"]
            rows.append(row)
            bk = h.BKEY[b]
            put(f"{pk}Ratio{bk}", f"{k['ratio']:.3f}")
            put(f"{pk}CrossFaster{bk}", str(k["cross_below"]))
        rows.append("MIDRULE")
        rows.append(["geomean of 8", f"{(math.exp(max(L['default']) - min(L['default'])) - 1) * 100:.1f}",
                     f"{(math.exp(max(L['tailcall']) - min(L['tailcall'])) - 1) * 100:.1f}",
                     f"{sd(L['default']) * 100:.1f}", f"{sd(L['tailcall']) * 100:.1f}", "",
                     r"\textbf{" + f"{g['ratio']:.3f}" + "}", f"{g['lo']:.3f}--{g['hi']:.3f}",
                     f"{g['cross_min']:.3f}--{g['cross_max']:.3f}", f"{g['cross_below']}/{g['cross_n']}"])
        put(f"{pk}KernelSignStable", str(signs))
        put(f"{pk}KernelSignMixed", str(len(benches) - signs))
        for ek, eng in ENGINES:
            put(f"{pk}Spread{ek}Median", f"{median(spreads[eng]):.1f}")
            put(f"{pk}Spread{ek}Max", f"{max(spreads[eng]):.1f}")
            put(f"{pk}Spread{ek}Min", f"{min(spreads[eng]):.1f}")
            put(f"{pk}Triple{ek}Median", f"{median(triples[eng]):.1f}")
            put(f"{pk}KernelSd{ek}Median", f"{median(sds[eng]):.1f}")
        h.write(out, f"tab-shuffle-{point['key'].lower()}.tex", h.table(
            "@{}lrrrrrrrrr@{}",
            ["Kernel", "default range", "tail-call range", "default s.d.", "tail-call s.d.", "instr.\\ range",
             "tail-call / default", "$\\pm 2$ s.e.", "cross pairs", "tail-call faster"],
            rows,
            note=f"{h.tex_escape(point['label'])}; {len(usable['default'])} random function orders of default and {len(usable['tailcall'])} of tail-call. "
                 "Range (\\%) = (max $-$ min) of the cycles over the orders of one engine / cycles of its unshuffled \\texttt{-lld} build; "
                 "s.d.\\ (\\%) = standard deviation of ln(cycles) over the orders; instr.\\ range (\\%) = the same range for retired instructions, the larger of the two engines. "
                 "Tail-call / default = cycle ratio in geometric mean over the orders (below 1: tail-call faster), with its interval of two standard errors; "
                 "cross pairs = smallest and largest ratio over every combination of one default order with one tail-call order; "
                 "tail-call faster = how many of those combinations are below 1. Geomean row: the same for one build's eight-kernel geomean." + note_excluded))

        summary_rows.append([h.tex_escape(point["label"]), f"{claim_lo:.3f}--{claim_hi:.3f}", f"{math.exp(refL['tailcall'] - refL['default']):.3f}",
                             r"\textbf{" + f"{g['ratio']:.3f}" + "}", f"{g['lo']:.3f}--{g['hi']:.3f}", f"${fmt_p(g['p'])}$",
                             f"{g['cross_min']:.3f}--{g['cross_max']:.3f}", f"{g['cross_below']}/{g['cross_n']}",
                             f"{sd(L['default']) * 100:.1f} / {sd(L['tailcall']) * 100:.1f}"])
        base_l = mean(L["default"])
        layout_cols[point["id"]] = {eng: {s: math.exp(mean(v_) - base_l) for s, v_ in logc[eng].items()} for _, eng in ENGINES}
        for _, eng in ENGINES:
            layout_cols[point["id"]][eng][f"{eng}-lld"] = math.exp(refL[eng] - base_l)
        fig_data.append((point, layout_cols[point["id"]], g))

    h.write(out, "tab-shuffle-summary.tex", h.table(
        "@{}lrrrrrrrr@{}",
        ["Hardware point", "alignment pairs", "\\texttt{-lld} pair", "random orders", "$\\pm 2$ s.e.", "$p$", "cross pairs", "tail-call faster", "s.d.\\ (\\%)"],
        summary_rows,
        note="Tail-call / default cycle ratios of CPython 3.15, eight-kernel geomean (below 1: tail-call faster). "
             "Alignment pairs: range of the three matched same-alignment pairs of the standard GNU ld builds, from the same raw runs as Tables~\\ref{tab:layout} and~\\ref{tab:g7a}. "
             "\\texttt{-lld} pair: the two unshuffled reference builds. Random orders: geometric mean over the random function orders of each engine, "
             "with its interval of two standard errors and the exact two-sided permutation $p$. Cross pairs: smallest and largest ratio over every combination "
             "of one default order with one tail-call order, and how many are below 1. s.d.: standard deviation over the orders of one build's eight-kernel geomean of cycles, default / tail-call." + note_excluded))

    # every build's eight-kernel geomean of cycles, relative to the mean of the default orders at the same point
    lrows = []
    for label, suffix in [("unshuffled (\\texttt{-lld})", "lld")] + [(f"seed {n}", f"shuf{n}") for n in seeds]:
        row = [label]
        for point in points:
            for _, eng in ENGINES:
                x = layout_cols[point["id"]][eng].get(f"{eng}-{suffix}")
                row.append("excluded" if x is None else f"{x:.3f}")
        lrows.append(row)
        if suffix == "lld":
            lrows.append("MIDRULE")
    h.write(out, "tab-shuffle-layouts.tex", h.table(
        "@{}l" + "rr" * len(points) + "@{}",
        ["Function order"] + [f"{h.tex_escape(p['short'])}: {lab}" for p in points for lab in ("default", "tail-call")], lrows,
        note="Eight-kernel geomean of the cycles of each build, divided by the geometric mean of the default builds with a random order at the same hardware point. "
             "A seed number names two unrelated orders, one per engine: the engines have different function lists." + note_excluded))
    fig_shuffle(out / "fig-shuffle.pdf", fig_data, h)
    return verdicts


def fig_shuffle(path, fig_data, h):
    plt = h.plt
    fig, axes = plt.subplots(1, len(fig_data), figsize=(6.5, 2.9), sharey=True)
    marker = {"default": "o", "tailcall": "s"}
    for ax, (point, cols, g) in zip(axes, fig_data):
        h.style(ax)
        for x, (_, eng) in enumerate(ENGINES):
            vals = sorted(v for k, v in cols[eng].items() if not k.endswith("-lld"))
            # deterministic horizontal offsets so that near-equal builds stay visible
            offs = [((i % 5) - 2) * 0.045 for i in range(len(vals))]
            ax.scatter([x + o for o in offs], vals, s=20, marker=marker[eng], color=h.ECOLOR[eng], edgecolors="white", linewidths=0.6, zorder=3)
            gm = math.exp(mean([math.log(v) for v in vals]))
            ax.plot([x - 0.3, x + 0.3], [gm, gm], color=h.ECOLOR[eng], lw=1.4, zorder=2)
            ax.annotate(f"{gm:.3f}", (x + 0.32, gm), xytext=(2, 0), textcoords="offset points", va="center", fontsize=7, color=h.MUTED)
            ax.scatter([x - 0.38], [cols[eng][f"{eng}-lld"]], s=26, marker="D", facecolors="none", edgecolors=h.ECOLOR[eng], linewidths=1.0, zorder=3)
        ax.set_xticks([0, 1], ["default", "tail-call"])
        ax.set_xlim(-0.7, 1.7)
        ax.set_title(f"{point['label']}\ntail-call / default = {g['ratio']:.3f} ({g['lo']:.3f} to {g['hi']:.3f})", fontsize=7.5, color=h.MUTED)
    axes[0].set_ylabel("cycles (8-kernel geomean)\n/ mean of the default orders", color=h.MUTED)
    fig.tight_layout()
    fig.savefig(path, metadata={"CreationDate": None, "ModDate": None})
    plt.close(fig)
