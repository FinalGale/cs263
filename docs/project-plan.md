# Project plan

## Research question

How do branch prediction and cache configuration affect the relative performance of CPython's specializing interpreter, tail-call interpreter, and experimental JIT when compiler, source revision, workload, and other simulated hardware settings are controlled?

The initial comparison is within one CPython release. It cannot by itself establish whether gains across *releases* came from interpreter design, because other software changes also occur between releases. A cross-release study would require a separate controlled experiment.

## Milestones

| Phase | Work | Done when |
| --- | --- | --- |
| 0. Feasibility | Pin CPython, gem5, compiler/LLVM, host environment, and target ISA. Build a small CPython executable and run a deterministic script in gem5. Check JIT execution, tail-call support, required syscalls, and useful stats. | One documented end-to-end run; each engine has a pass/fail feasibility note. |
| 1. Build matrix | Automate the selected engine builds with shared flags and a recorded manifest. Verify build identity and runtime mode. | Rebuilds are repeatable and all chosen variants pass the same smoke workload. |
| 2. Benchmark selection | Choose a small, diverse subset of Python workloads with fixed inputs and expected outputs. Establish native reference runs. | Each benchmark runs correctly in every feasible engine and finishes within the simulation budget. |
| 3. Baseline simulation | Run each engine and benchmark with one fixed gem5 CPU, cache, memory, and predictor configuration. Repeat runs where measurement variability requires it. | Raw stats and complete manifests exist for every accepted run. |
| 4. Hardware sweeps | Change one predictor or cache parameter at a time, rerunning the same engine and workload matrix. | The planned matrix is complete, or exclusions have documented reasons. |
| 5. Analysis | Compute relative performance and hardware counters, check uncertainty and correctness, and explain likely mechanisms. | Reproducible tables/figures and a written discussion of findings and limits. |

## Status

- 2026-12-05 (UTC): Switch dispatch (`default-switch`) was added to the fetch-width addendum, after its first results (`p9-fetchwidth-switch-v2`, 8 runs, all accepted, D35; a rerun of v1 from a clean tree with identical statistics). It is last of the five configurations at both fetch widths; no earlier number changed.
- 2026-12-05 (UTC): Following instructor feedback, the report draft gained a section separating conclusions about CPython's engines from those specific to the simulated core, and a section on extrapolating to real hardware; [methodology.md](methodology.md) documents the infrastructure and methodology for reuse. No measured result changed.
- 2026-12-05 (UTC): The last side entry left unrun on 2026-11-29, the fetch-width point (G19, `p9-fetchwidth-v1`, 32 runs, all accepted, D34), was run and added to the report as a second addendum. No change of engine order is resolved with a 4-wide fetch; the leads over `default` shrink on the three kernels the campaign is read on, much of `tailcall`'s share of that being the store-set artifact (1.077; 1.032 with a larger table at fetch 8; 1.013 at fetch 4). No earlier result changed.
- 2026-12-04: CPython 3.11, one of the three side entries not run during the study, was measured afterwards at every hardware point 3.12 ran (182 runs, all accepted; D32) and added to the report as a labelled addition.
- 2026-12-04: One of the three side entries left unrun on 2026-11-29, random function-order layouts for the tail-call comparison, was run with ten seeds per engine (G21, `l10-layout-shuffle-seeds-v1`, 352 runs, D33). The 3.15 tail-call gain survives: 0.980 of default's cycles (two standard errors 0.968–0.991) with the store-set artifact removed. It is reported as an addendum to the report draft; no earlier result changed.
- 2026-11-29: Phases 3 to 5 are complete for the scope that was run. The baseline, the hardware sweeps and the control campaigns finished at 20:05Z; the run accounting is in the report's appendix. Three side entries were never run (a fetch-width point, CPython 3.11, random function-order layouts) and are listed with reasons in the report's "Not done" section. A draft of the final report (`report/report.tex`) is organised around the research question and four findings; the campaign-by-campaign record is its appendix (D31). The project owner writes the final version.
- 2026-11-13: CPython 3.15.2 cross-built (static x86-64) as `default`, `tailcall`, and `jit` variants with clang 21.1.8 (D1, D3, D4). All four engine configurations pass the Python smoke workload in gem5 SE on the O3 baseline, and the JIT is shown executing in the hot loop. Phase 0 remaining: define the measured region (ROI markers or startup subtraction), decide whether SE is sufficient, and record per-engine feasibility notes. Next: Phase 2 benchmark selection, limited by the missing modules (D5).
- 2026-11-06: Phase 0 started. gem5 pinned and containerized; SE smoke run of a static C workload accepted (see D2). Next: cross-compile CPython for x86-64, run a deterministic Python script in SE, then test tail-call and JIT builds.

## First implementation slice

1. Pick a Linux x86-64 CPython revision and a compatible gem5 revision; record exact commit hashes. *(gem5: D2. CPython: D1.)*
2. *(Done for feasibility: D3.)* Select the compiler version that supports both tail-call and JIT builds. Keep normal CPython C compilation flags identical across variants where their build requirements allow it.
3. Use a tiny deterministic, mostly CPU-bound Python program to test gem5 syscall emulation first. *(Done: `benchmarks/python-smoke/` passes for every engine.)* Confirm its printed result, exit status, and stats file.
4. *(Done for the smoke workload: D4.)* Build tail-call and JIT variants, then verify that the requested mode is active. For JIT, find evidence that the timed code reached compiled execution.
5. Decide whether syscall emulation is sufficient; if not, document the gap and evaluate full-system simulation before scaling up.

## Outputs to keep in Git

Versioned build/run scripts, configuration files, selected benchmark definitions, verification checks, result parsers, plotting code, a small example manifest, and final figures/report. Store bulky raw data outside Git with a documented location and checksums.

## Immediate open decisions

See [decision log](decisions.md). Set these before accepting comparative results: exact versions, simulator mode, engine matrix, benchmark subset, baseline hardware, sweep values, run count, and data storage location.
