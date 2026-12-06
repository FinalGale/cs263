# Methodology and infrastructure guide

This guide is for someone who has never seen the project: a student who wants to run or extend an experiment, or an instructor deciding what to reuse. It explains how the pieces fit together, how to run each of them, how to add a new experiment, and which mistakes cost the project time. It links to the existing documents instead of repeating them; the commands and numbers here were checked against the scripts and configuration files in this repository (the files named in each section are the source of truth if something drifts).

What the project measures: how CPython's specializing interpreter, tail-call interpreter and experimental JIT respond to simulated hardware changes, with the compiler, source revision and workload held fixed. The question is in [project-plan.md](project-plan.md), the findings are in [`report/report.tex`](../report/report.tex), and [README.md](../README.md) has the step-by-step reproduction commands and expected values. This guide is about *how to do this kind of experiment* and *why the project is built the way it is*.

Contents:

1. [The pipeline at a glance](#1-the-pipeline-at-a-glance)
2. [Setting up: host, data root, images](#2-setting-up-host-data-root-images)
3. [Pinned CPython builds and their manifests](#3-pinned-cpython-builds-and-their-manifests)
4. [The simulated machine](#4-the-simulated-machine)
5. [The workload and the measured region](#5-the-workload-and-the-measured-region)
6. [Running one simulation](#6-running-one-simulation)
7. [Campaigns and the run queue](#7-campaigns-and-the-run-queue)
8. [Run manifests, acceptance and rejection](#8-run-manifests-acceptance-and-rejection)
9. [Analysis and the report's macros](#9-analysis-and-the-reports-macros)
10. [Adding a new one-parameter experiment, end to end](#10-adding-a-new-one-parameter-experiment-end-to-end)
11. [What it costs](#11-what-it-costs)
12. [Methodological controls and pitfalls](#12-methodological-controls-and-pitfalls)
13. [Teaching use: suggested exercises](#13-teaching-use-suggested-exercises)
14. [Where things are, and known gaps in the docs](#14-where-things-are-and-known-gaps-in-the-docs)

## 1. The pipeline at a glance

```
configs/cpython/build.json ──scripts/build_cpython.sh──▶ $CS263_DATA/build/cpython/<ver>/<variant>/  (static python + build-manifest.json)
configs/hardware/*.json ─┐
configs/experiments/<campaign>.json ─▶ scripts/run_queue.py ─▶ scripts/run_gem5.py ─▶ docker: gem5 + scripts/gem5/se_run.py
benchmarks/pyperf/ (harness, kernels, expected output)                                      │
                                                                                            ▼
                                       $CS263_DATA/results/raw/<campaign>/<run key>/  (manifest.json, m5out/stats.txt, ...)
                                                                                            │
analysis/report_config.json ─▶ analysis/report_assets.py ─▶ build/report/generated/*.tex ─▶ report/report.tex ─▶ report.pdf
```

Design rules that shape everything below (they come from [AGENTS.md](../AGENTS.md) and [experiment-design.md](experiment-design.md)):

- Build scripts, simulator configuration, benchmark definitions and analysis are separate. Each has its own directory.
- Everything that can affect a result is a recorded input: a JSON file in Git, or a field in a manifest.
- Raw simulator output and a machine-readable manifest are saved *before* any summary. The report is regenerated from saved runs, and no measured value is typed into the report.
- Bulky output (source trees, builds, raw runs) is not committed. It lives in the data root.
- A failed or rejected run is a finding. It is kept and counted, never treated as zero or dropped.

## 2. Setting up: host, data root, images

You need an x86-64 Linux host (the CPython builder image refuses other architectures), Docker with buildx, `git`, `make`, `jq`, `curl`, Python 3, and for a few static checks `objdump`, `nm` and `readelf` on the host. The lab host was a 16-core, 23 GB WSL2 machine ([README](../README.md#quick-start) has the timings).

**Data root.** Export an absolute path once per shell:

```sh
export CS263_DATA=/path/to/cs263-data
```

Source trees, builds, raw runs and analysis outputs go under it (`src/`, `build/`, `results/raw/`, `analysis/`, `logs/`, `downloads/`). If it is unset, the scripts fall back to the repository root, which works but mixes bulky output into the checkout. `scripts/lib/data_root.sh` and `scripts/run_queue.py` both resolve it; a relative path is refused. The containers mount the data root at the *same absolute path* as on the host, so paths recorded in manifests are valid inside and outside containers. The path also ends up compiled into binaries, which matters for reproducibility ([section 12](#12-methodological-controls-and-pitfalls)).

**Images.** Two pinned Docker images, each with its own README listing the pinned inputs (base image digest, apt snapshot, compiler and gem5 versions) and known limits:

| Image | Built by | Contains | Details |
| --- | --- | --- | --- |
| `cs263-gem5:v26.0.0.0-x86-opt` | `JOBS=5 scripts/build_gem5_image.sh` | gem5 v26.0.0.0 (commit `fed0e07e`), X86 `gem5.opt`, an x86-64 C cross-compiler for the smoke test | [docker/gem5/README.md](../docker/gem5/README.md) |
| `cs263-cpython-build:llvm21.1.8-amd64` | `scripts/build_cpython_image.sh` | clang/LLVM 21.1.8 (plus 19.1.7 for one control), Ubuntu clang 18/19 for older JIT stencils | [docker/cpython-build/README.md](../docker/cpython-build/README.md) |

A third image, `cs263-report:texlive2023-py312` (`make report-image`, from `docker/report/Dockerfile`), builds the PDF.

Each image records its own inputs in `/opt/manifest/image.json`, and every run and build manifest copies it together with the image ID. Keep all comparative runs on **one gem5 image ID**: rebuilding the image gives a new ID, and the gem5 README explains why images built on different host architectures are different images.

Smoke tests (do these first; they take under a minute for C and 11–16 minutes for Python): see the README quick start.

## 3. Pinned CPython builds and their manifests

[`configs/cpython/build.json`](../configs/cpython/build.json) is the build matrix. It names, for each release, the tag and the **commit** (3.11.18, 3.12.16, 3.13.18, 3.14.10, 3.15.2), the builder image, the compiler (clang 21.1.8 for all C code), the configure flags common to every build, and the *variants*:

| Variant | What differs |
| --- | --- |
| `default` | specializing interpreter, computed-goto dispatch |
| `tailcall` | `--with-tail-call-interp` |
| `jit` | `--enable-experimental-jit=yes-off`; run twice, with `PYTHON_JIT=0` ("JIT off", the JIT's own control) and `PYTHON_JIT=1` ("JIT on") |

A second section, `controls`, lists *labelled control builds*. Each changes one thing from a standard build (another compiler, `-falign-functions=N`, `--without-computed-gotos`, PGO, frame pointers off, `ld.lld` with a seeded link order) and is used only in the campaigns that list it under `"controls"`. They never replace a standard build.

Build:

```sh
scripts/build_cpython.sh 3.15:default 3.15:tailcall 3.15:jit      # specific builds
scripts/build_cpython.sh all                                       # every matrix variant (not the controls)
JOBS=6 PARALLEL=2 scripts/build_cpython.sh 3.15:default-switch    # controls are named explicitly
```

`build_cpython.sh` first calls `scripts/cpython/fetch_source.sh`, which downloads the GitHub archive of the pinned commit, checks that the archive's embedded commit is the pinned one, records the archive SHA-256, and extracts it to `$CS263_DATA/src/cpython-<tag>/`. The only change to the source tree is copying in `Modules/cs263_m5module.c` (the measured-region markers, [section 5](#5-the-workload-and-the-measured-region)). The build runs `scripts/cpython/build_variant.sh` inside the builder image and writes, under `$CS263_DATA/build/cpython/<version>/<variant>/`: `obj/` (with `configure.log`, `make.log`), `install/` (`bin/python<version>` is the static guest binary), and **`build-manifest.json`**. Each build *deletes and rebuilds* what it is given, so name only the builds that are missing.

The build manifest records the source commit, the added files with hashes, the resolved configure arguments and flags, the toolchain and image, the module list, the SHA-256 of the executable, and a runtime probe of the engine evidence (for example whether the tail-call macro or the JIT is compiled in). The engine flag is checked here and not only believed from the flags: 3.14 spells the tail-call macro `Py_TAIL_CALL_INTERP`, 3.15 `_Py_TAIL_CALL_INTERP` ([D8](decisions.md)), and a manifest that said "off" for a tail-call build caught exactly that.

Two static checks need no simulation and cost nothing, so run them whenever a build changes:

- `analysis/c0_dispatch.py` disassembles each build and counts indirect-jump dispatch sites in `_PyEval_EvalFrameDefault` and the tail-call handlers (check C0). Its point: a "computed goto" build compiled by a compiler that merges the dispatch jumps is a different experiment from one where each handler has its own jump (decision D9).
- `analysis/layout_gate.py static`, `analysis/g10_g12_checks.py` and `analysis/g20_checks.py` check that a control build differs from its base in the intended way only (manifest differences, dispatch structure and eval-loop size identical).

The matrix is deliberately *not* PGO/LTO: [D3](decisions.md) records the policy, and [D25](decisions.md) records PGO as a labelled exception.

## 4. The simulated machine

The hardware is one JSON file, not code: [`configs/hardware/baseline.json`](../configs/hardware/baseline.json). `scripts/gem5/se_run.py` (run inside the gem5 image) turns it into a gem5 system. The baseline is gem5's default out-of-order core (width 8, ROB 192, 32-entry load and store queues) at 3 GHz, `TournamentBP`, a 4096-entry direct-mapped `SimpleBTB`, a 16-entry RAS, `SimpleIndirectPredictor` 256 sets × 2 ways, 32 KiB 8-way L1I and L1D, a 1 MiB 16-way L2, **all prefetchers off**, and `SingleChannelDDR4_2400`, in **syscall-emulation (SE) mode** on one core. It is a defaults-based starting point and not a model of a real processor ([the report discusses what that means for extrapolation](../report/report.tex)). The file lists its deviations from gem5's defaults (prefetchers off; associativity and latencies written out so that a size sweep cannot silently change them).

Two derived specs exist: `baseline-ittage.json` (the baseline with gem5's ITTAGE as the indirect predictor; the only second baseline, decision D18) and `baseline-storeset.json` (the baseline plus two `cpu.o3_params` fields written out at their defaults so that they can be overridden; neutral by the check in D13).

**One-parameter changes are overrides, not new files.** `scripts/run_gem5.py --set KEY=VALUE` edits the baseline's dotted path, for example `--set caches.l1i.size=64KiB` or `--set branch_predictor.indirect.class=ITTAGE`. The value is parsed as JSON if possible, otherwise taken as a string. **A path that is not already in the file is refused** ("refusing to add new fields"): this is deliberate, since a typo then fails instead of silently running the baseline. It is also why `baseline-storeset.json` exists: `SSITSize` had to be written into the spec before it could be overridden. The resolved spec of every run is saved as `hardware.resolved.json` and the effective gem5 configuration as `m5out/config.ini`; check that the parameter you meant to change really changed there.

## 5. The workload and the measured region

[`benchmarks/pyperf/`](../benchmarks/pyperf/) holds eight kernels vendored from pyperformance 1.14.0 (`nbody`, `spectral_norm`, `fannkuch`, `nqueens`, `richards`, `deltablue`, `raytrace`, `go`). `vendor.py` copies them from the upstream archive (its SHA-256 is checked) and makes exactly two mechanical edits, so the measured code is the upstream code. `harness.py` drives each kernel for a fixed number of iterations. [`suite.json`](../benchmarks/pyperf/suite.json) fixes the sizes: 16 warm-up iterations, 1 detailed warm-up iteration, 4 measured iterations, each about 10M guest instructions in 3.15 default (D5). Other suites exist for labelled variants: `suite-warm48.json` (48 warm-up iterations), `suite-validation.json` and `suite-inactive.json` (extra kernels, run by `harness_validation.py`, decision D28).

**Measured region.** Simulating all of CPython at O3 detail costs about twice the host time and is dominated by startup (D5), so the harness works in phases:

1. startup and warm-up run on gem5's `AtomicSimpleCPU` (functional, no timing; the caches still warm up and the JIT sees its warm-up);
2. `m5 workbegin` switches to the detailed O3 core; one detailed warm-up iteration warms the predictors and pipeline;
3. `m5 resetstats`, the measured iterations, `m5 dumpstats`, `m5 workend`.

The first statistics dump in `m5out/stats.txt` is therefore exactly the measured region; gem5's final dump at exit follows it. The m5 operations come from a small built-in module, `_cs263_m5` (`scripts/cpython/m5ops/cs263_m5module.c`), that executes gem5's magic instructions. It is linked into every build and does nothing unless the guest environment has `CS263_M5OPS=1` (outside gem5 the opcode would kill the process with SIGILL).

**Expected output.** `benchmarks/pyperf/expected/<version>/<kernel>.txt` is produced by `benchmarks/pyperf/make_expected.py`, which runs *every engine of the version natively* and requires byte-identical stdout, so the expected output does not depend on gem5 or on any one engine; `--check` compares against the committed files.

**Engine evidence.** At the end of each run the harness writes one `ENGINE_REPORT {...}` line to stderr (`program.stderr`): the benchmark parameters, whether the JIT is available and enabled, the `PYTHON_JIT` value, the number of tier-2 executors installed in the benchmark's code, and whether m5 ops were on. The report text explains why a JIT-enabled executable and even a non-zero executor count are not proof that JIT code ran in the measured region, and why the share of dispatches removed is the better activity measure.

**Fixed guest path.** Every interpreter is mounted read-only at `/opt/cs263-python` (the `--guest-mount` of `run_queue.py`), because the path string alone changes the retired-instruction count (37 instructions in the C smoke test, D8).

## 6. Running one simulation

[`scripts/run_gem5.py`](../scripts/run_gem5.py) runs a single simulation in the gem5 container and writes a run directory. Its docstring has an example; the essentials:

```sh
scripts/run_gem5.py --label try-l1i16 --roi-switch --set caches.l1i.size=16KiB \
    --binary $CS263_DATA/build/cpython/3.15/default/install/bin/python3.15 \
    --guest-mount $CS263_DATA/build/cpython/3.15/default/install=/opt/cs263-python \
    --env PYTHONHASHSEED=0 --env PYTHON_JIT=0 --env CS263_M5OPS=1 --env CS263_PAD= \
    --expected-stdout benchmarks/pyperf/expected/3.15/nbody.txt \
    -- -S -s -B -P /work/benchmarks/pyperf/harness.py nbody 160 16 1 4
```

You rarely type this by hand: `run_queue.py` builds exactly this command for every run (read `execute()` in `scripts/run_queue.py` for the authoritative form). It is useful for a first try of a new `--set`. The repository is mounted read-only at `/work` in the container; the data root at its own path.

What `run_gem5.py` does besides running gem5: it kills a run after `--timeout` host seconds, or after `--stall-seconds` without change in the retired-instruction heartbeat that `se_run.py` prints every `--progress-ticks` simulated ticks (the heartbeat exists because the first Python run once ran 25 minutes with no output, and was shown not to perturb the simulation); it parses `stats.txt`; it evaluates the acceptance checks of [section 8](#8-run-manifests-acceptance-and-rejection); and it writes the manifest.

## 7. Campaigns and the run queue

A **campaign** is one JSON file in [`configs/experiments/`](../configs/experiments/). It crosses

- *hardware points*: the base spec (`"hardware"`) plus a list of points, each a list of `--set` overrides (`"set"`), with an `id`, a `parameter` and a `value` label; a point may restrict itself to some `"engines"`;
- *engines*: every engine configuration of every version in `build.json`, optionally filtered by `"versions"` and `"engines"`, plus the control builds named under `"controls"` (or only those, with `"controls_only"`);
- *benchmarks*: all of the suite named by `"suite"`, or a `"benchmarks"` subset;
- *repeats*: `"repeats"`, each a name and a `pad`.

A minimal real example is `configs/experiments/p1-indirect.json` (campaign name `p1-indirect-v1`): four indirect-predictor points over every engine and kernel. `baseline.json` has one point with no overrides and three repeats.

**Repeats are layout perturbations, not statistical repeats.** gem5 is deterministic, so identical repeats are identical. A repeat sets `CS263_PAD` to a string of the given length in the guest environment, which shifts the initial stack (the baseline uses pads 0, 40 and 1000, repeats `r0`, `r1`, `r2`). This measures sensitivity to memory layout. It does *not* move code, which is why the project later needed function-alignment and link-order controls ([section 12](#12-methodological-controls-and-pitfalls)).

**A run's key** is `<point>__<version>-<engine>__<kernel>__<repeat>`, for example `baseline__3.15-jit-on__nbody__r0`. Engine names (`default`, `tailcall`, `jit-off`, `jit-on`, and the control names) map to a build variant and a `PYTHON_JIT` value in `ENGINE_RUNTIME` at the top of `scripts/run_queue.py`. **A new control build must be added to that table**, to `build.json` `controls`, and to the campaign's `"controls"` list.

The queue (`scripts/run_queue.py`):

```sh
scripts/run_queue.py plan   configs/experiments/baseline.json     # write queue.json, count runs
scripts/run_queue.py run    configs/experiments/baseline.json --jobs 14 --only __3.15-
scripts/run_queue.py status configs/experiments/baseline.json     # counts, plus every run that is neither accepted nor pending
```

Behaviours that matter:

- **Everything writes `queue.json`.** `plan`, `run` and `status` all rewrite `$CS263_DATA/results/raw/<campaign>/queue.json`, the list of runs the campaign *currently* expands to. The report reads that file. Because the matrix is generated from `build.json`, adding a version to `build.json` makes old campaign files list runs that were never part of them (this happened with 3.11; see the README warning), and the report then counts those as missing. Do not re-plan an old campaign in a data root that holds its results without a `versions` filter.
- **Resumable and parallel.** `--jobs N` (default 12) gem5 processes run at once. A run with a `manifest.json` is finished (accepted or rejected) and is not run again. A directory without one was interrupted and is moved to `<campaign>/.interrupted/` before the run restarts. A rejected run is moved to `.attempts/` and retried only with `--retry-rejected`, or skipped permanently if its directory holds a `NO_RETRY` file (a confirmed deterministic failure). Several queue processes may share a campaign: each run is claimed atomically in `.claims/<key>` with the owner's PID, and a dead owner's claim is taken over.
- **`--only SUBSTR`** (repeatable) restricts `run` to keys containing every substring; `plan` and `status` ignore it. A value that starts with a dash must be written `--only=-shuf1__`.
- **A missing binary is a rejection**, recorded as a finding with a reason; after building it, use `--retry-rejected`.
- **The workload hash gate.** Before `run` starts anything it hashes `benchmarks/pyperf/harness.py` and the eight standard kernel files and compares them with [`configs/canonical-workload.json`](../configs/canonical-workload.json); any difference stops the queue (decision D30; why it exists is in [section 12](#12-methodological-controls-and-pitfalls)). If you change the harness on purpose, you are creating a new workload and must say so: new suite files and a new campaign family, not an edit in place.
- **Timeouts.** `--timeout` (default 3 h) and `--stall-seconds` (default 30 min) bound a run; a killed run is rejected with the reason recorded.

The campaigns' families are described in the report's appendix; as a map: `baseline` (all engines, all kernels, three layouts), `p*` (one-parameter sweeps and their fills), `b*` (the same from the ITTAGE baseline), `l*` (layout controls: function alignment, random link orders), `p9-fetchwidth*`, the `*-py311` mirrors, and the PGO, validation and frame-pointer campaigns. The decision log entry for each campaign says why it was queued ([decisions.md](decisions.md)).

## 8. Run manifests, acceptance and rejection

Each run directory `$CS263_DATA/results/raw/<campaign>/<key>/` contains `manifest.json` (schema `cs263-run-manifest/v1`), `hardware.resolved.json`, `gem5.stdout`/`gem5.stderr`, `program.stdout`/`program.stderr` (the latter holds `ENGINE_REPORT`) and `m5out/` (`stats.txt`, `config.ini`, `config.json`, `sim_exit.json`). The manifest records:

- `status` (`accepted` or `rejected`), `rejection_reasons`, `started_utc`, `host_wall_seconds`;
- `repository`: the git commit **and whether the tree was dirty, with the dirty paths**;
- `container`: image tag, image ID and the image's own manifest; the exact `docker` command;
- `workload`: binary path and SHA-256, the build manifest and its SHA-256, the arguments, the environment, the expected-output file; `run_spec` (campaign, point, parameter, version, engine, kernel, repeat, pad);
- `hardware`: base spec and its SHA-256, the `--set` overrides, the resolved spec;
- `measured_region`, `stats_dumps`, `sim_exit`, `random_seeds` (always "none used": nothing in the system is random), the `checks`, and `key_stats`.

**Acceptance.** A run is `accepted` only if every check passes: `finished_within_timeout`, `not_stalled`, `gem5_process_exit_zero`, `simulator_exit_normal`, `guest_exit_code_zero`, `stats_present`, `required_counters_present`, `roi_markers_seen` (exactly two stats dumps, and exactly one `workbegin` and one `workend` switch) and `stdout_matches_expected` (byte for byte). Otherwise it is `rejected` and the manifest names the failing checks and any missing counters. If `run_gem5.py` itself failed before writing anything, `run_queue.py` writes a rejected manifest pointing at `queue-error.txt`.

Acceptance is necessary, not sufficient. The analysis adds checks of its own: `report_assets.py` also requires the right *engine mode* (from `ENGINE_REPORT` and the build manifest) and refuses to build when a listed run is missing or fails (`--draft` allows pending runs and marks the PDF DRAFT). Per-campaign analysis scripts check the instruction-count invariant described below.

**Dirty trees.** A manifest records `repository.dirty` because a run made from an edited tree is not tied to a commit. When the project queued a campaign while report files were being edited, seven of eight manifests said so, and the campaign was rerun from a committed tree as a labelled second version (README, "Switch dispatch at fetch 4"). Commit before you queue.

## 9. Analysis and the report's macros

Analysis reads only saved data: `manifest.json`, `m5out/stats.txt` (the first dump) and `program.stderr`. `analysis/cs263stats.py` loads runs into rows of raw counters and defines what each counter means for the pinned gem5 (a missing counter is `None`, never 0; "mispredicted" counts committed branches of a type that were mispredicted, "condIncorrect" is a different counter). `analysis/summarize_runs.py RUN_DIR...` prints a quick table (IPC, branch MPKI, L1I/L1D MPKI, relative cycles) for a few runs. Read the first lines of each analysis script for its inputs and checks; every script documents itself in its docstring.

The report pipeline:

- [`analysis/report_config.json`](../analysis/report_config.json) lists the campaigns that feed the report (baseline, `sweeps`, layout controls, JIT-vs-off, PGO, validation, 3.11, fetch width, random function orders, ...) and the required checks.
- `analysis/report_assets.py` reads each campaign's `queue.json` and run directories and writes figures, LaTeX tables and **number macros** into `build/report/generated/`. Side modules (`report_py311.py`, `report_fetchwidth.py`, `shuffle_layouts.py`) are called from it and write macros with their own prefixes. Some also encode, in the config, the *expected orders and directions* the report's text was written for, and refuse to build if the data disagree; that keeps prose and data from drifting apart.
- `report/report.tex` types no measured values. Every number is a macro. The convention matters: generated tables use **speedup** (reference cycles over engine cycles; above 1 is faster) and the text's cycle ratios use the reciprocal (below 1 is faster); the report's "Comparisons and conventions" section defines both. `report/numbers-research.tex` holds the figures quoted from the earlier research report, and `analysis/check_report_numbers.py` checks each against the line it was copied from (`make report-check RESEARCH_REPORT=...`).
- `make report` (host Python and TeX) or `make report-docker CS263_DATA=...` (pinned TeX image, data root mounted read-only) builds `build/report/report.pdf`. Rebuilding from the same runs gives a byte-identical PDF.

Aggregation rules used throughout: per-kernel ratios, then a geometric mean over kernels; contrasts are quoted at the *same* hardware point with the convention stated; within-executable comparisons (JIT on vs off) are preferred to cross-build ones ([experiment-design.md](experiment-design.md)).

## 10. Adding a new one-parameter experiment, end to end

Worked example: "does a larger return-address stack change the engines' ranking?" (A hypothetical campaign; the file and campaign names below are examples, not existing files.)

1. **State the question and a prediction before running.** Write the question, the expected direction and the number that would falsify it (the project did this for every campaign from the first complete baseline on; of those tested against a stated expectation, some were refuted or narrowed, which is why this is worth doing). Choose which engines and kernels are needed. A screening set that omits the JIT's own control (`jit-off`) or two kernels will have to be filled in later; the project's fill campaigns F8–F13 exist because three screening sets were too small.
2. **Check the knob exists.** Find the field in `configs/hardware/baseline.json` and confirm `se_run.py` applies it. If the field is not in the spec, add it to a *derived* spec at its gem5 default, as `baseline-storeset.json` does, and prove neutrality (a run from the derived spec with no override must reproduce the baseline run's cycle and instruction counts exactly, as D13 and D18 did).
3. **Smoke the override** on one cheap kernel with `run_gem5.py ... --set branch_predictor.ras.params.numEntries=64` and inspect `m5out/config.ini` to confirm that the value changed and nothing else did.
4. **Write the campaign file**, for example `configs/experiments/p14-ras-v1.json`:

   ```json
   {
     "name": "p14-ras-v1",
     "description": "Return-address stack, one change from the baseline per point.",
     "hardware": "configs/hardware/baseline.json",
     "suite": "benchmarks/pyperf/suite.json",
     "baseline_campaign": "baseline-v1",
     "versions": ["3.15"],
     "points": [
       {"id": "ras-64", "parameter": "RAS entries", "value": "64",
        "set": ["branch_predictor.ras.params.numEntries=64"]}
     ],
     "repeats": [{"id": "r0", "pad": 0}]
   }
   ```

   Leave the baseline point out and reuse `baseline-v1` repeat `r0` as the reference, as `p1-indirect.json` does (a deterministic simulator reproduces it exactly; if you are unsure, do a neutrality run first, like `diag-ittage-neutral.json`). Pin `"versions"` so that a later `build.json` change cannot add runs.
5. **Plan and check the count**: `scripts/run_queue.py plan configs/experiments/p14-ras-v1.json` (one point, four 3.15 engines, eight kernels: 32 runs). Commit the file and the decision-log entry **before** running, so manifests record a clean tree.
6. **Run** `scripts/run_queue.py run ... --jobs N`, watch `status`, and read the rejected runs. Do not read results before the gates below pass.
7. **Gate the runs.** Retired instructions of one binary and kernel must be identical at every hardware point and equal to the baseline value (instruction counts do not depend on the simulated hardware; a difference means the workload changed, [section 12](#12-methodological-controls-and-pitfalls)). The engine mode must be the requested one.
8. **Analyse** with `analysis/summarize_runs.py` and a script of your own that follows `analysis/shuffle_layouts.py` or `analysis/report_fetchwidth.py`: read only manifests and stats, state the aggregation, and keep the placement band in mind (a one-build cross-engine difference smaller than the band is not a result; the report states the band).
9. **Add it to the report only if it belongs there**: a sweep entry in `analysis/report_config.json` (campaign, points, `baseline_ref`), then `make report-docker`. Update `docs/decisions.md` if the choice changes the experiment or its interpretation, and the plan status if a milestone finished ([AGENTS.md](../AGENTS.md)).
10. **Write down how to reproduce it** the way the README does for the side experiments: build steps, the exact commands, the expected values as measured, the gates, the host time, and "how close to expect" for rebuilt binaries.

## 11. What it costs

All measured on the lab's 16-core, 23 GB WSL2 host; they are the README's figures ([README](../README.md#quick-start), and the per-experiment sections), so re-measure on yours:

| Step | Time |
| --- | --- |
| gem5 image from scratch (`JOBS=5`) | 25 min (about 3 min with the scons cache) |
| CPython builder image, tarballs present | 10 min (the two LLVM tarballs are 2.0 GB and 1.7 GB) |
| One 3.15 variant, `JOBS=8` | under 35 s after the source download |
| One campaign run | median 7 min (3–14 min) with 15 in parallel |
| `baseline` campaign | 312 runs |
| Report image | `make report-image` about 4 min from scratch (once) |

Disk and memory: gem5 needs roughly 1–1.5 GB of RAM per compile job; the builder image is 16 GB. Plan for runs to take longer when other simulations share the host. Choose `--jobs` below the core count with other work running.

Cost of mistakes, from the journal: about two hours and a number of wasted runs for the workload drift; 96 runs for a null result (the load-queue sweep) that cycle shares had already bounded. Cheap checks (static C0 counts, one neutrality run, one kernel before a 300-run campaign) are almost always worth it.

## 12. Methodological controls and pitfalls

These are the project's main lessons, each with where it is enforced or recorded. They are why a student should not trust a single simulated ratio, including one from this repository.

**One change at a time, and a reference at the same hardware point.** Every sweep derives from a baseline spec by `--set`. A comparison is made between engines on identical workloads and identical simulated hardware. One-factor sweeps cannot show *interactions*: the two largest hardware effects on the JIT (instruction cache and indirect predictor) opposed each other, which only appeared after a second named baseline (`baseline-ittage`, D18) and showed that their effects multiply. When a change is justified only by an interaction, add exactly one new baseline and state why.

**Use a control that differs in one thing.** The JIT's control is the *same executable* with `PYTHON_JIT=0`, not the default build; two non-JIT builds of one interpreter design differ by several percent per kernel from placement alone. Control builds (clang 19, `default-switch`, `-fa32/64/128`, PGO, no frame pointers, link orders) each change one input and are accepted only if the build manifests show nothing else changed.

**Code placement moves results.** Moving function starts (`-falign-functions=N`) or the link order moves a kernel's cycles by several percent without changing what is executed, so a cross-build comparison from one pair of builds cannot support a per-kernel claim smaller than that band (the report gives it: findings 3 and 4). Rules adopted: use within-executable comparisons where possible; compare matched pairs built with the same alignment; treat counts (instructions, dispatches) as placement-independent; sample placements (random function orders, G21) when a conclusion depends on a small cross-build difference. The stack-padding repeat does **not** sample code placement: the first error-bar design used it and was dropped. Compiled binaries even depend on the install path length, so rebuilt binaries in a data root with a different path do not reproduce cycles run for run (README, "How close to expect").

**Simulation artifacts.** gem5 tables can create effects that are not properties of CPython. The 1024-entry store-set table made two instructions a fixed distance apart in the default build collide and squash the pipeline, which produced the most stable-looking tail-call advantage (about 11% on `nbody`); with a 4096-entry table it disappears. No placement control could have found it, because the collision is within one function. Check the mechanism behind any stable cross-build difference (counters, a table-size sweep) before believing it, and know that the baseline is gem5's default core, not a real machine.

**Unintended workload variation and the instruction-count gate.** For one binary and kernel the retired-instruction count of the measured region is independent of the simulated hardware. Editing `benchmarks/pyperf/harness.py` (to hold new kernels) shifted the guest heap layout and changed `deltablue`'s count by 5.4% in some campaigns; kernels with address-dependent paths do a different amount of work. It was caught only after about two hours of runs because the invariant was used as an acceptance test for layout builds and not as a standing check on the workload. Now: the hash gate in `run_queue.py`, `configs/canonical-workload.json`, and per-campaign checks that instruction counts are identical across hardware points (`report_py311.py` and `report_fetchwidth.py` refuse to build otherwise). Note the limit: the invariant holds for the same binary. Different binaries (a rebuild, a different path) can differ slightly, and 3.11's counts also varied with the padding.

**Provenance.** Every run records the commit, whether the tree was dirty, the image ID, the binary and build-manifest SHA-256 and the resolved hardware. A result without these cannot be tied to its inputs. Never publish a number from a run whose manifest is dirty without saying so; never replace a rejected or drifted run silently (rerun it as a labelled second version, keep the first).

**Verify the mode, not the flag.** A tail-call or JIT executable does not prove the measured region used it: check the build manifest, `ENGINE_REPORT`, and activity counters (dispatch counts). A JIT with no executors left at the end of a run still removed a large share of dispatches on one kernel, so the executor count alone misclassified it; an eligibility rule that excluded such kernels from the validation set was found to bias the validation, and fixed.

**Know what each counter counts.** The analysis misread counters three times (names that do not exist; event counts taken for cycle cost; a "BTB-miss" table that was mostly indirect mispredictions because that counter includes every indirect branch). Read `analysis/cs263stats.py` for definitions and confirm names against the pinned gem5 `stats.txt`.

**Screening sets are too small.** Four kernels and no JIT-off control produced a "confirmed" result that narrowed later. Include the control engine and all kernels, or label the result as screening.

**Hypotheses from reading are often wrong.** Write the prediction, the falsifying threshold and the aggregation rule before the run ("registered predictions"; [decisions.md](decisions.md) entries record them); they are the only predictions whose outcome could not be argued into agreement afterwards.

**A difference between two measurements bounds their disagreement, not their error.** An early bound on the PGO drift came from comparing campaigns that had all drifted the same way.

**Reproducibility, as measured.** The same CPython binaries and gem5 image reproduce every counter exactly (gem5 is deterministic); rebuilt gem5 images with the same guest binaries also did; rebuilt CPython binaries reproduce instruction counts exactly for 3.15 but cycles only to about 0.016% (median) and up to 0.63% (README). Expect new samples of placement, not identical runs.

**Failure is data.** A rejected or unsupported run is kept, counted in the report's run accounting, and listed. The report's appendix and the journal ([journal.md](journal.md)) keep the dead ends, because what was believed at each step is part of the result.

## 13. Teaching use: suggested exercises

These are not required parts of the project; they are ways to use the infrastructure, with approximate costs from [section 11](#11-what-it-costs). Pick questions where the answer is not already in the report.

1. **Reproduce a headline ratio** from the README's expected-value table with rebuilt binaries (one 3.15 build set plus 112 runs), and compare with the stated tolerance.
2. **Measure the placement band yourself**: build `default` with two function alignments and compare the per-kernel cycle differences with the instruction counts (which should not move).
3. **Find an artifact on purpose**: sweep a gem5 table size (for example the load queue or store sets) on one kernel, and decide from the counters whether the effect is the interpreter's or the simulator's.
4. **Break the gate**: edit one byte of a kernel in a scratch copy, run the queue, and observe the hash gate; then bypass it in the scratch copy and watch the instruction-count check fail.
5. **A one-parameter sweep** from [section 10](#10-adding-a-new-one-parameter-experiment-end-to-end), with a written prediction first.

## 14. Where things are, and known gaps in the docs

| Looking for | File |
| --- | --- |
| Reproduction commands and expected values | [README.md](../README.md) |
| Goal, milestones, status | [project-plan.md](project-plan.md) |
| What to control and measure | [experiment-design.md](experiment-design.md) |
| Why each choice was made | [decisions.md](decisions.md) (entries D1–D35) |
| Chronological record, dead ends | [journal.md](journal.md) |
| Image inputs and limits | [docker/gem5/README.md](../docker/gem5/README.md), [docker/cpython-build/README.md](../docker/cpython-build/README.md) |
| Working agreement and measurement rules | [AGENTS.md](../AGENTS.md), [.agents/skills/](../.agents/skills/) |
| Results and discussion | [report/report.tex](../report/report.tex) |

Known gaps (stated so that nobody is surprised): the summary table at the top of `docs/decisions.md` lists only D1–D10, and several of its statuses are older than the entries below it (for example D6 and D10 are marked open or proposal, but `baseline.json` and the layout repeats are what every campaign used); read the entries, not the index. `configs/hardware/baseline.json` still says `"status": "proposal"` in its metadata although it is the baseline of every campaign. `docs/project-plan.md`'s "Immediate open decisions" and `docs/experiment-design.md` are drafts written before the study and were not rewritten; where they disagree with the scripts, the scripts and `decisions.md` entries are right. No full-system simulation, LTO, compiler other than clang, or comparison with a real machine was attempted (see the report's "Not done").
