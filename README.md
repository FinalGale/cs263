# CPython execution engines on simulated hardware

CS 263 research project: measure how CPython's specializing interpreter, tail-call interpreter, and experimental JIT respond to changes in CPU design. Build the engines from one pinned CPython source revision with a controlled compiler toolchain, run the same Python workloads in gem5, and change one simulated hardware parameter at a time.

The primary outcome is an explanation of _why_ performance differs: branch behavior, cache behavior, instruction count, and simulated execution time.

## Start here

- [Project plan](docs/project-plan.md): milestones and deliverables.
- [Experiment design](docs/experiment-design.md): comparisons, controls, measurements, and feasibility gates.
- [Decision log](docs/decisions.md): choices that still need evidence or a team decision.
- [Methodology and infrastructure guide](docs/methodology.md): how the pipeline fits together, how to run and extend it, and the methodological pitfalls (for new students and instructors).
- [Final report draft](report/report.tex): build with `make report` (see [Report](#report)).
- [Agent instructions](AGENTS.md): rules for reproducible work in this repository.
- [Repository skills](.agents/skills/): focused workflows for CPython builds, gem5 runs, result analysis, debugging, and verification.

## Current status

Simulation is complete for the scope that was run, and a draft of the final report exists; see the [project plan's status](docs/project-plan.md#status). One side experiment was added on 2026-12-04, random function orders for the tail-call comparison; see [its reproduction steps](#random-function-orders-for-the-tail-call-comparison-added-2026-12-04). Another is a [point with a 4-wide fetch stage](#4-wide-fetch-added-2026-12-05-utc). The baseline hardware is in `configs/hardware/baseline.json`.

## Quick start

You need an x86-64 Linux host (the CPython builder image refuses other architectures), Docker with the buildx plugin, `git`, `make`, `jq`, `curl` and Python 3. Set the data root once per shell. Source trees, builds and raw runs go there; when it is unset they land inside the repository.

```sh
export CS263_DATA=/path/to/cs263-data   # absolute path
```

gem5 image and C smoke test:

```sh
JOBS=5 scripts/build_gem5_image.sh
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/work cs263-gem5:v26.0.0.0-x86-opt benchmarks/smoke/build.sh
scripts/run_gem5.py --label smoke-collatz --binary build/benchmarks/smoke/collatz \
    --expected-stdout benchmarks/smoke/expected_stdout.txt -- 20000
```

CPython builder image and engines:

```sh
scripts/build_cpython_image.sh          # tag: cs263-cpython-build:llvm21.1.8-amd64
scripts/build_cpython.sh 3.15:default 3.15:tailcall 3.15:jit 3.15:default-switch
```

Four-engine Python smoke test (the four simulations run in parallel):

```sh
scripts/run_python_smoke.sh o3
analysis/summarize_runs.py "$CS263_DATA"/results/raw/*-pysmoke-*-o3
```

Campaigns (one JSON file each in `configs/experiments/`):

```sh
scripts/run_queue.py plan   configs/experiments/baseline.json
scripts/run_queue.py run    configs/experiments/baseline.json --jobs 14 --only __3.15-
scripts/run_queue.py status configs/experiments/baseline.json
```

`--only __3.15-` runs only the CPython 3.15 part of the campaign, which is all the builds above cover. `plan` and `status` ignore `--only` and count all 312 runs. To run the whole file, first build every version with `scripts/build_cpython.sh all`. That command does not build control variants, so name those yourself (for example `3.15:default-clang19` for `p1-indirect`).

A run whose directory already has a `manifest.json` is not run again. Use a fresh data root to repeat accepted runs. A run whose binary was missing is recorded as `rejected`, and later runs skip it too unless you add `--retry-rejected`.

Every `run_queue.py` action, including `status`, writes `queue.json` into the data root.

Times measured on 2026-12-03 on a 16-core, 23 GB WSL2 host (some steps overlapped):

| Step | Time |
| --- | --- |
| gem5 image from scratch, `JOBS=5` | 25 min |
| gem5 image when the scons cache mount is still present | 3 min |
| LLVM tarball downloads (2.0 GB and 1.7 GB) | network-bound; 25–30 min each at about 1 MB/s |
| CPython builder image from scratch, tarballs already downloaded | 10 min |
| One 3.15 variant, `JOBS=8` (after the source download) | under 35 s |
| C smoke simulation | under 30 s |
| Python smoke, four in parallel | 11–16 min (longer with other runs going) |
| One campaign run (3.15, 15 in parallel) | median 7 min, range 3–14 min |

See [docker/gem5/README.md](docker/gem5/README.md) and [docker/cpython-build/README.md](docker/cpython-build/README.md) for pinned inputs and limits.

## Reproducing the results

These steps were checked on 2026-12-03 at commit `9f1aaa8`, with rebuilt images and a fresh data root:

1. Build both images. At that commit `build_cpython_image.sh` did not download the LLVM 19 tarball, so it was fetched by hand first.
2. C smoke test as documented. At that commit `run_python_smoke.sh` looked for builds in the wrong place, so the Python smoke test ran its four `run_gem5.py` commands directly.
3. Build 3.15 `default`, `tailcall`, `jit` and `default-switch`. Their `build-manifest.json` inputs match the original builds.
4. Rerun 112 campaign runs (3.15, repeat `r0`, all eight kernels, only the engines and points in the table), using restricted copies of the campaign files kept outside the repository. All were accepted, and the workload hash gate passed.
5. `make report-docker` on the original runs gave a byte-identical PDF, and `make report-check` reported 156 macros with 0 problems.

How close to expect:

- **Same CPython binaries, rebuilt gem5 image:** all 112 runs matched the originals in every counter recorded in `key_stats`, cycles included.
- **Rebuilt CPython binaries:** all 112 ROI instruction counts matched exactly (for example 43,708,127 for 3.15 `default` on deltablue in `baseline-v1`). Cycles did not: the median absolute difference was 0.016% and the largest 0.63%. Eight-kernel ratios moved by at most about 0.001, which can change the third decimal.
- **Python smoke runs** (whole process, not a region of interest): two sets run with the same binaries and image had identical instruction counts, but cycles differed by up to 0.033%. The cause was not investigated.

Cycle ratios are for CPython 3.15, geometric mean over the eight standard kernels.

Several of these campaign files also cover versions other than 3.15, so add `--only __3.15-` here too, or build every version first. `p1-indirect` also needs `3.15:default-clang19`, and `p1-switch-v1` needs `3.15:default-switch`. After building a missing binary, use `--retry-rejected` to try its rejected runs again.

| Result | Campaign files | Expected | Rebuilt binaries | Original binaries |
| --- | --- | --- | --- | --- |
| JIT on / off, baseline core | `baseline` | 0.928 | 0.928 | 0.928 |
| JIT on / off, L1I 128 KiB | `p4-l1i-large-v1` (JIT on), `p4-l1i-jitoff-fill-v1` (JIT off), `p4-l1i-rest-v1` (go, spectral_norm) | 0.780 | 0.780 | 0.780 |
| JIT on / off, ITTAGE | `p1-indirect` (`ind-ittage`) | 0.999 | 0.998 | 0.999 |
| JIT on / off, ITTAGE and L1I 128 KiB | `b1-ittage-l1i-v1`, `b4-ittage-l1i128-rest-v2` | 0.829 | 0.829 | 0.829 |
| `default-switch` / `default`, no indirect predictor | `p1-switch-v1` over `p1-indirect` (`ind-none`) | 1.262 | 1.262 | 1.262 |
| `default-switch` / `default`, baseline | `p1-switch-v1` over `baseline` | 1.092 | 1.092 | 1.092 |
| `default-switch` / `default`, ITTAGE | `p1-switch-v1` over `p1-indirect` (`ind-ittage`) | 1.026 | 1.027 | 1.026 |

Not rerun: the other layout repeats (`r1`, `r2`), CPython 3.13 and 3.14, the `tailcall` campaigns, the PGO, validation-kernel, code-layout and frame-pointer results, and every other sweep.

### CPython 3.11 (added 2026-12-04)

CPython 3.11.18 was measured after the study (decision D32) at every hardware point, kernel and layout repeat that 3.12 has: 182 runs in the 16 campaigns `configs/experiments/*-py311.json`, each mirroring one original campaign. Only the interpreter (`default`) exists for 3.11.

```sh
export CS263_DATA=/path/to/cs263-data
scripts/build_cpython.sh 3.11:default
analysis/g10_g12_checks.py v311            # static dispatch counts for the build table; needs host objdump and nm
benchmarks/pyperf/make_expected.py --check --versions 3.11
for c in configs/experiments/*-py311.json; do scripts/run_queue.py run "$c" --jobs 6; done
```

The 3.11 build differs from the others in one way (`configs/cpython/build.json`, `setup_local_extra`): `math`, `array`, `_random`, `_bisect` and `_sha512` are linked in statically through `Modules/Setup.local`, because 3.11 builds extension modules as shared objects.

Every ratio against 3.12 also needs the 3.12 runs of the mirrored campaigns, for the headline number:

```sh
scripts/build_cpython.sh 3.12:default
scripts/run_queue.py run configs/experiments/baseline.json --jobs 6 --only __3.12-
```

The report build reads the 3.11 campaigns (`py311` in `analysis/report_config.json`), so it now needs all of them and `$CS263_DATA/analysis/g10-g12/v311.json`.

**Do not plan the original campaigns again in a data root that already holds their results.** 3.11 is in `build.json`, so a campaign file without a `versions` filter (for example `baseline.json`) now lists 3.11 runs that were never part of it. Any `run_queue.py` action, including `status`, rewrites its `queue.json`, and the report then counts those runs as missing.

Measured on 2026-12-04: the 182 runs took 4 h 25 min at `--jobs 6` while six other gem5 processes shared the 16-core host; median 6.7 host minutes a run, range 3.0 to 11.8.

Expected values. "Over" means cycles of the first divided by cycles of the second; a value below 1 for "3.12 over 3.11" means 3.11 is slower. Geometric means over eight kernels unless noted.

| Result | 3.11 campaign (3.12 campaign) | Original binary | Rebuilt binary |
| --- | --- | --- | --- |
| 3.12 over 3.11, baseline | `baseline-v1-py311` (`baseline`) | 0.932 | 0.932 |
| 3.11 / 3.12 instructions, baseline | same | 0.970 | 0.970 |
| 3.12 over 3.11, `deltablue` and `go`, baseline | same | 1.112 | 1.117 |
| 3.12 over 3.11, ITTAGE | `p1-indirect-v1-py311` (`p1-indirect`, `ind-ittage`) | 0.963 | not rerun |
| 3.11 cycles, ITTAGE / baseline | `p1-indirect-v1-py311` | 0.849 | not rerun |
| 3.12 over 3.11, `deltablue` and `go`, L2 256 KiB | `p10-l2-xver-v1-py311` (`p10-l2-xver-v1`) | 1.215 | not rerun |
| 3.12 over 3.11, `deltablue` and `go`, L2 4 MiB | same | 0.974 | not rerun |

ROI instruction counts of the original 3.11 binary at padding 0 (`r0`), identical at every hardware point:

| nbody | spectral_norm | fannkuch | nqueens | richards | deltablue | raytrace | go |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 33,269,838 | 45,573,664 | 22,649,009 | 66,060,207 | 44,820,019 | 48,196,903 | 45,966,557 | 79,590,137 |

How close to expect, from a rebuild of `3.11:default` in a second data root and a rerun of the eight baseline `r0` runs (all accepted, same gem5 image):

- The build manifests agree in every input. The binary hash, the build time and the hash of `build.json` (which has gained control builds since) differ.
- **Unlike the 3.15 rebuilds above, instruction counts did not match exactly:** all eight differed, by at most 0.30% (`richards`). Cycles differed by a median of 0.50% and at most 1.54% (`fannkuch`). The eight-kernel ratios in the first two rows did not change at three decimals.
- 3.11's instruction counts also change with the environment padding (`richards`: 2.0% at `r1`). The rebuild used a data root with a longer path, which is compiled into the binary; whether that explains the differences was not tested.

### Random function orders for the tail-call comparison (added 2026-12-04)

A labelled side experiment (decision D33, campaign G21): CPython 3.15 `default` and `tailcall`, each linked by `ld.lld` without shuffling and with ten link-time shuffle seeds, at the original baseline and with a 4096-entry store-set table. It asks whether the tail-call gain stands out from code-placement noise. The report's addendum (`report/addendum-shuffle.tex`) gives the result.

It was run once, on 2026-12-04, in the lab's data root, with the campaign file, build recipes and scripts as they are in this repository. The two `-lld` references and seeds 1–3 were built on 2026-11-29 and reused; seeds 4–10 were built on 2026-12-04 with the same builder image. This was not a rerun from a fresh data root; "How close to expect" below says what a partial rebuild showed.

1. Build the 22 binaries (1–2 minutes each with `JOBS=6`). `build_cpython.sh` deletes and rebuilds every build it is given, so in a data root that already holds some of them name only the missing ones:

   ```sh
   builds=(3.15:default-lld 3.15:tailcall-lld)
   for n in 1 2 3 4 5 6 7 8 9 10; do builds+=("3.15:default-shuf$n" "3.15:tailcall-shuf$n"); done
   JOBS=6 scripts/build_cpython.sh "${builds[@]}"
   ```

2. Run the static acceptance check. It needs `nm`, `objdump` and `readelf` (binutils) on the host and writes `$CS263_DATA/analysis/g21/static.json`:

   ```sh
   analysis/g20_checks.py --seeds 1-10 --out analysis/g21/static.json
   ```

   Expected: `all pass: True`. Every `default` build has 282 `jmp*` sites, 65,817 eval bytes and 12,671 functions; every `tailcall` build has 242 handlers, 65,293 bytes and 12,913 functions; the linker is `LLD 21.1.8`; about 1,275 adjacent function pairs are kept in each shuffled build.

3. Run the campaign: 352 runs (22 builds × 8 kernels × 2 hardware points). It took 6 h 40 min with `--jobs 6` on the 16-core host while six other simulations ran.

   ```sh
   scripts/run_queue.py run    configs/experiments/l10-layout-shuffle-seeds-v1.json --jobs 6
   scripts/run_queue.py status configs/experiments/l10-layout-shuffle-seeds-v1.json   # expected: accepted=352
   ```

   To run one pair of builds at a time, add `--only=-lld__` or `--only=-shuf1__`, and so on. Write it with `=`: the value starts with a dash, and `--only -shuf1__` is rejected.

4. Print the result from this campaign alone (plain Python 3, no other campaign needed):

   ```sh
   analysis/shuffle_layouts.py
   ```

   `make report-docker` builds the addendum's tables and figure with the rest of the report. It needs every campaign of the report, and it refuses to build if the verdict differs from the one the addendum was written for.

Expected output of step 4, as measured. Ratios are cycles of `tailcall` over cycles of `default`, geometric mean over the eight kernels and the ten random orders of each engine; below 1 means `tailcall` is faster.

| Quantity | Original baseline | Store-set table 4096 |
| --- | --- | --- |
| `tailcall` / `default` | 0.973 | 0.980 |
| Interval of two standard errors | 0.962 to 0.983 | 0.968 to 0.991 |
| Exact permutation p (184,756 splits) | 4.3e-05 | 0.0017 |
| Cross pairs: smallest to largest, share below 1 | 0.934 to 1.006, 97/100 | 0.935 to 1.023, 91/100 |
| Standard deviation of one build's geomean, `default` / `tailcall` | 0.96% / 1.47% | 1.05% / 1.47% |
| Unshuffled `-lld` pair | 0.979 | 0.984 |
| Matched alignment pairs of the standard builds, for comparison | 0.961 to 0.983 | 0.974 to 0.990 |

Gates, as measured: 352 accepted, 0 rejected; dispatch count within 6 of the `-lld` reference of the same engine (limit 10); instruction count within 0.012% of it; identical instruction counts at the two hardware points on 176 of 176 binary and kernel combinations. For example `default-lld` on nbody retires 41,107,393 instructions at both points, the count of the standard `default` build.

How close to expect:

- **Same binaries:** gem5 is deterministic, so rerunning the campaign on the same binaries should reproduce every counter, as the check of 2026-12-03 above found for the standard builds. That was not repeated for these builds.
- **Rebuilt binaries:** four builds (`default-shuf1`, `tailcall-shuf1`, `default-shuf7`, `tailcall-shuf7`) were rebuilt in a second data root with a longer path and their 32 runs with the 4096-entry store-set table were repeated. A seed reproduces its function order exactly, for a build of 2026-11-29 and for one of 2026-12-04 alike. The executables are not byte-identical: every function moved by one constant, 1,344 bytes in the two `default` builds and 1,408 in the two `tailcall` builds, because `ld.lld` places read-only data, which holds the install path, before the code. That is a different placement, so the cycles do not reproduce run for run: the median absolute difference was 0.81% and the largest 4.1%; one build's eight-kernel geomean moved by 0.04% to 0.95%; the same-seed ratio went from 0.998 to 1.003 for seed 1 and from 0.996 to 1.008 for seed 7. Instruction counts were identical on 22 of the 32 runs and differed by at most 0.006% on the others; dispatch counts differed by at most 6.
- **What to compare, then:** with rebuilt binaries, compare the estimate and its interval, not single builds or single seeds. A full rebuild is a new sample of ten placements per engine, and its estimate is expected to fall near the interval above; that was not tested with a full rerun. To reproduce single runs closely, build in a data root whose path has the same length as the lab's (`/home/dlu/cs263-data`, 20 characters); this was not tested either.

### 4-wide fetch (added 2026-12-05 UTC)

A labelled side experiment (decision D34, campaign G19): does the order of CPython 3.15's `default`, `tailcall`, JIT-off and JIT-on change when the core fetches 4 instructions per cycle instead of 8? Only `cpu.o3_params.fetchWidth` changes; the other pipeline widths stay 8. The report's second addendum (`report/addendum-fetchwidth.tex`) gives the result: no change of order that one placement per build can resolve, but smaller leads over `default` on the three kernels the campaign is read on. Part of that shrinking is not fetch bandwidth: memory-order violations also fall, and much of `tailcall`'s fetch-8 lead there is the store-set artifact (1.077; 1.032 with the larger table at fetch 8; 1.013 at fetch 4).

It was run once, on 2026-12-05 UTC (the evening of 2026-12-04 on the host), in the lab's data root, with the existing 3.15 builds. It was not rerun from a fresh data root.

1. Build the three variants (`jit` gives both JIT engines). `build_cpython.sh` deletes and rebuilds what it is given, so skip this in a data root that already has them:

   ```sh
   export CS263_DATA=/path/to/cs263-data
   scripts/build_cpython.sh 3.15:default 3.15:tailcall 3.15:jit
   ```

2. The baseline point is repeat `r0` of the baseline campaign. In a data root without it:

   ```sh
   scripts/run_queue.py run configs/experiments/baseline.json --jobs 12 --only __3.15- --only __r0
   ```

3. Run the campaign (32 runs):

   ```sh
   scripts/run_queue.py run    configs/experiments/p9-fetchwidth-v1.json --jobs 12
   scripts/run_queue.py status configs/experiments/p9-fetchwidth-v1.json   # expected: accepted=32
   ```

4. The post-hoc store-set reference uses the 3.15 `default` and `tailcall` runs at `ss-ssit4096` (and all four engines on `nbody`) from two existing campaigns:

   ```sh
   scripts/run_queue.py run configs/experiments/p11-storeset-v1.json --jobs 12 --only __3.15-
   scripts/run_queue.py run configs/experiments/p11-storeset-rest-v1.json --jobs 12
   ```

`make report-docker` builds the addendum with the rest of the report, so it needs every campaign of the report. It refuses to build if a `fetch-4` run differs from its baseline run in any hardware field but `fetchWidth` or in instruction count, or if the orders or the directions its text states differ from those the text was written for.

Expected values, as measured. Speedups are cycles of `default` over cycles of the engine at the same fetch width (above 1 is faster), geometric means. "Three kernels" are `nbody`, `spectral_norm` and `fannkuch`, where fetch waits on the I-cache for under 15% of cycles at the baseline in both JIT modes.

| Quantity | Eight kernels, fetch 8 | Eight kernels, fetch 4 | Three kernels, fetch 8 | Three kernels, fetch 4 |
| --- | --- | --- | --- | --- |
| `tailcall` speedup | 1.018 | 0.998 | 1.077 | 1.013 |
| JIT off speedup | 1.017 | 1.014 | 1.088 | 1.035 |
| JIT on speedup | 1.095 | 1.083 | 1.491 | 1.354 |
| Cycles, JIT on / JIT off | 0.928 | 0.937 | 0.730 | 0.765 |

| Cycles at fetch 4 over fetch 8 | `default` | `tailcall` | JIT off | JIT on |
| --- | --- | --- | --- | --- |
| Eight kernels | 1.310 | 1.336 | 1.313 | 1.325 |
| Three kernels | 1.381 | 1.469 | 1.451 | 1.521 |

Memory-order violations are lower at fetch 4 in all 32 engine and kernel cells. With the 4096-entry store-set table at fetch 8, `tailcall`'s speedup is 1.032 on the three kernels and 1.011 on all eight.

Gates, as measured: 32 accepted, 0 rejected; every run retires exactly the instruction count of its `baseline-v1` `r0` run (for example 41,107,393 for `default` on `nbody`); at most 4 instructions fetched in any cycle.

Measured on 2026-12-05 UTC on the 16-core host with no other simulations: one pilot run in under 4 min, then 31 runs in 22 min at `--jobs 12`; median 6.8 host minutes a run, range 3.4 to 10.2.

How close to expect: the same binaries and image should reproduce every counter, as the check of 2026-12-03 found for other campaigns; that was not repeated for this one. With rebuilt 3.15 binaries that check found identical instruction counts and cycles within 0.63% on the campaigns it reran; fetch-4 was not among them.

#### Switch dispatch at fetch 4 (added after the results above)

Decision D35, campaign `p9-fetchwidth-switch-v2`: the `default-switch` build (3.15 `default` configured `--without-computed-gotos`) with a 4-wide fetch stage, 8 runs. It was added after the results above were seen, under the same definitions and margins. Its fetch-8 reference is the `baseline` point of `p1-switch-v1`. It was run on 2026-12-05 UTC in the lab's data root with the existing build, twice: the report reads the second version. The first, `p9-fetchwidth-switch-v1`, is kept; 7 of its 8 manifests record a dirty tree because report files were edited while it ran. It was not rerun from a fresh data root.

These steps come on top of steps 1 to 4 above, with the same `CS263_DATA`:

1. Build the variant. As above, this deletes and rebuilds it, so skip this in a data root that already has it:

   ```sh
   scripts/build_cpython.sh 3.15:default-switch
   ```

2. The fetch-8 reference, in a data root without it (8 runs):

   ```sh
   scripts/run_queue.py run configs/experiments/p1-switch-v1.json --jobs 8 --only baseline__
   ```

3. Run the campaign:

   ```sh
   scripts/run_queue.py run    configs/experiments/p9-fetchwidth-switch-v2.json --jobs 8
   scripts/run_queue.py status configs/experiments/p9-fetchwidth-switch-v2.json   # expected: accepted=8
   ```

`make report-docker` reads all of `p1-switch-v1` (32 runs, the report's switch-dispatch section), so run that campaign without `--only` before building the report.

Expected values, as measured. Speedups as above; the place is the position of `default-switch` among the five configurations (1 fastest).

| `default-switch` | Eight kernels, fetch 8 | Eight kernels, fetch 4 | Three kernels, fetch 8 | Three kernels, fetch 4 |
| --- | --- | --- | --- | --- |
| Speedup over `default` | 0.916 | 0.898 | 0.952 | 0.905 |
| Place of five | 5 | 5 | 5 | 5 |

| Per kernel | `nbody` | `spectral_norm` | `fannkuch` | `nqueens` | `richards` | `deltablue` | `raytrace` | `go` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Speedup, fetch 8 | 0.989 | 1.041 | 0.838 | 0.917 | 0.858 | 0.944 | 0.921 | 0.839 |
| Speedup, fetch 4 | 0.881 | 0.977 | 0.861 | 0.898 | 0.868 | 0.934 | 0.937 | 0.840 |
| Place, fetch 8 / 4 | 5 / 5 | 4 / 5 | 5 / 5 | 4 / 4 | 5 / 5 | 4 / 5 | 4 / 4 | 5 / 5 |

Cycles at fetch 4 over fetch 8 are 1.336 over eight kernels and 1.453 over the three. Switch's place does not change in either geometric mean; the two per-kernel changes are within the 5% margin.

Gates, as measured: 8 accepted, 0 rejected; every run retires exactly the instruction count of its `p1-switch-v1` `baseline` `r0` run (for example 43,010,926 on `nbody`); at most 4 instructions fetched in any cycle; the same binary as the reference (SHA-256 `056a18dd…cdb36`). All 8 manifests record commit `d06b287` with a clean tree.

Measured with no other simulations on the host: 8 runs at `--jobs 8`; median 5.5 host minutes a run, range 2.9 to 7.8.

How close to expect: the second version reproduced the first exactly, with the same binary and image: all 8 runs have identical cycles, instruction counts and every other gem5 statistic apart from the `host*` ones, and identical program output.

## Report

`make report` builds `build/report/report.pdf` from saved runs. It needs Python 3.10+ and a TeX distribution with `latexmk`. `make report-docker` does the same inside a pinned TeX image, which `make report-image` builds once:

```sh
make report-image                              # about 4 min from scratch
make report-docker CS263_DATA=/path/to/cs263-data   # data root is mounted read-only
```

`make report` does the following (`report-docker` runs steps 2 and 3 with the libraries already in its image):

1. Creates `.venv/` with the pinned libraries in `analysis/requirements.txt` (matplotlib 3.10.9 and its dependencies).
2. Runs `analysis/report_assets.py`. It reads the campaigns listed in `analysis/report_config.json`. Without `--draft` it refuses to build if a run of the baseline, sweep, JIT-off, layout-control, JIT-layout, CPython 3.11, random function-order or fetch-width campaigns (including `p1-switch-v1`, the fetch-8 reference of the switch rows) is missing; the other side campaigns tolerate pending runs and count them in the run accounting. In every campaign it refuses to build if an accepted run has the wrong engine or fails its required checks; runs the simulator rejected are counted and listed. It then writes figures, LaTeX tables, and number macros to `build/report/generated/`.
3. Compiles `report/report.tex` with `latexmk`. The report types no measured values. Its tables, figures and most numbers come from the generated macros. The cycle ratios quoted in the main text come from `report/numbers-research.tex`, which copies figures from the research report of the analysis phase (v1.40, kept outside this repository and pinned there by its SHA-256).

`report/report.tex` holds the main text, organised around the research question and four findings. `report/appendix-campaigns.tex` holds the campaign-by-campaign record, with its prose in `report/results-*.tex`. `report/addendum-shuffle.tex` holds the addendum on random function orders, added after the draft; its tables, figure and numbers are written by `analysis/shuffle_layouts.py`, which `analysis/report_assets.py` calls. `report/addendum-fetchwidth.tex` holds the second addendum, on a 4-wide fetch stage; its tables and numbers, including the switch-dispatch rows added afterwards, are written by `analysis/report_fetchwidth.py`.

`make report-check RESEARCH_REPORT=/path/to/report.md` checks every value in `report/numbers-research.tex` against the line of the research report it was copied from.

`$CS263_DATA/results/raw/` is not committed, so the report builds only where those runs exist. Rebuilding from the same runs gives a byte-identical PDF. Queued campaign runs land in `$CS263_DATA/results/raw/<campaign>/<key>/` (not committed) with a `manifest.json`.

## References

- [CPython interpreter types](https://github.com/python/cpython/blob/main/InternalDocs/interpreter.md)
- [CPython build options](https://docs.python.org/3.14/using/configure.html)
- [CPython JIT build notes](https://github.com/python/cpython/blob/main/Tools/jit/README.md)
- [gem5 standard library overview](https://www.gem5.org/documentation/gem5-stdlib/overview)
- [pyperformance benchmark suite](https://github.com/python/pyperformance)
