# CPython execution engines on simulated hardware

CS 263 research project: measure how CPython's specializing interpreter, tail-call interpreter, and experimental JIT respond to changes in CPU design. Build the engines from one pinned CPython source revision with a controlled compiler toolchain, run the same Python workloads in gem5, and change one simulated hardware parameter at a time.

The primary outcome is an explanation of _why_ performance differs: branch behavior, cache behavior, instruction count, and simulated execution time.

## Start here

- [Project plan](docs/project-plan.md): milestones and deliverables.
- [Experiment design](docs/experiment-design.md): comparisons, controls, measurements, and feasibility gates.
- [Decision log](docs/decisions.md): choices that still need evidence or a team decision.
- [Final report draft](report/report.tex): build with `make report` (see [Report](#report)).
- [Agent instructions](AGENTS.md): rules for reproducible work in this repository.
- [Repository skills](.agents/skills/): focused workflows for CPython builds, gem5 runs, result analysis, debugging, and verification.

## Current status

Simulation is complete for the scope that was run, and a draft of the final report exists; see the [project plan's status](docs/project-plan.md#status). The baseline hardware is in `configs/hardware/baseline.json`.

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

CPython builder image and engines. `build_cpython_image.sh` downloads the LLVM 21 tarball but not the LLVM 19 one the image also needs, so fetch that first (the image build checks its SHA-256):

```sh
mkdir -p "$CS263_DATA/downloads/llvm"
curl -fL --retry 5 -o "$CS263_DATA/downloads/llvm/LLVM-19.1.7-Linux-X64.tar.xz" \
    https://github.com/llvm/llvm-project/releases/download/llvmorg-19.1.7/LLVM-19.1.7-Linux-X64.tar.xz
scripts/build_cpython_image.sh          # tag: cs263-cpython-build:llvm21.1.8-amd64
scripts/build_cpython.sh 3.15:default 3.15:tailcall 3.15:jit 3.15:default-switch
```

Four-engine Python smoke test. `scripts/run_python_smoke.sh` currently fails with `binary not found` (it looks for the old `build/cpython/<variant>/` layout), so run the four simulations directly:

```bash
for cfg in default:default:0 tailcall:tailcall:0 jit-off:jit:0 jit-on:jit:1; do
  IFS=: read -r engine variant jit <<<"$cfg"
  scripts/run_gem5.py --label "pysmoke-$engine-o3" --engine "cpython-$engine" \
      --binary "$CS263_DATA/build/cpython/3.15/$variant/install/bin/python3.15" \
      --expected-stdout benchmarks/python-smoke/expected_stdout.txt \
      --env PYTHONHASHSEED=0 --env "PYTHON_JIT=$jit" \
      -- -S -s -B -P /work/benchmarks/python-smoke/collatz.py 2000 &
done; wait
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

1. Build both images (the CPython one needs the extra LLVM 19 download above).
2. C smoke test as documented; Python smoke test with the loop above.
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

## Report

`make report` builds `build/report/report.pdf` from saved runs. It needs Python 3.10+ and a TeX distribution with `latexmk`. `make report-docker` does the same inside a pinned TeX image, which `make report-image` builds once:

```sh
make report-image                              # about 4 min from scratch
make report-docker CS263_DATA=/path/to/cs263-data   # data root is mounted read-only
```

`make report` does the following (`report-docker` runs steps 2 and 3 with the libraries already in its image):

1. Creates `.venv/` with the pinned libraries in `analysis/requirements.txt` (matplotlib 3.10.9 and its dependencies).
2. Runs `analysis/report_assets.py`. It reads the campaigns listed in `analysis/report_config.json`. Without `--draft` it refuses to build if a run of the baseline, sweep, JIT-off, layout-control or JIT-layout campaigns is missing; the other side campaigns tolerate pending runs and count them in the run accounting. In every campaign it refuses to build if an accepted run has the wrong engine or fails its required checks; runs the simulator rejected are counted and listed. It then writes figures, LaTeX tables, and number macros to `build/report/generated/`.
3. Compiles `report/report.tex` with `latexmk`. The report types no measured values. Its tables, figures and most numbers come from the generated macros. The cycle ratios quoted in the main text come from `report/numbers-research.tex`, which copies figures from the research report of the analysis phase (v1.40, kept outside this repository and pinned there by its SHA-256).

`report/report.tex` holds the main text, organised around the research question and four findings. `report/appendix-campaigns.tex` holds the campaign-by-campaign record, with its prose in `report/results-*.tex`.

`make report-check RESEARCH_REPORT=/path/to/report.md` checks every value in `report/numbers-research.tex` against the line of the research report it was copied from.

`$CS263_DATA/results/raw/` is not committed, so the report builds only where those runs exist. Rebuilding from the same runs gives a byte-identical PDF. Queued campaign runs land in `$CS263_DATA/results/raw/<campaign>/<key>/` (not committed) with a `manifest.json`.

## References

- [CPython interpreter types](https://github.com/python/cpython/blob/main/InternalDocs/interpreter.md)
- [CPython build options](https://docs.python.org/3.14/using/configure.html)
- [CPython JIT build notes](https://github.com/python/cpython/blob/main/Tools/jit/README.md)
- [gem5 standard library overview](https://www.gem5.org/documentation/gem5-stdlib/overview)
- [pyperformance benchmark suite](https://github.com/python/pyperformance)
