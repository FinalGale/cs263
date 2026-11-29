# Decision log

Record a date, the selected option, evidence, alternatives considered, and effects on comparisons when resolving an item. Do not treat a proposal as a finalized decision.

| ID | Status | Decision needed | Current direction |
| --- | --- | --- | --- |
| D1 | Resolved for feasibility | CPython revision and target ISA | CPython `v3.15.2` (`5e58eaad`), static x86-64 Linux executables (see D1 entry). |
| D2 | Partly resolved | gem5 revision and simulation mode | gem5 v26.0.0.0 X86 `gem5.opt` in a pinned container (see D2 entry). SE mode works for a static C workload; CPython and JIT compatibility still unproven. |
| D3 | Resolved | C compiler, LLVM tools, optimization flags, PGO/LTO policy | LLVM/clang 21.1.8 for all C code of every version and variant; JIT stencils use the LLVM major each release requires (D8). CPython default `-O3`, no PGO/LTO, static link (see D3 entry). **One exception:** the D9 control uses clang 19.1.7. |
| D4 | Resolved for feasibility | Exact engine build/runtime matrix | `default`, `tailcall`, and one `jit` build run with `PYTHON_JIT=0` and `=1`; all four pass in gem5 SE (see D4 entry). |
| D5 | Resolved (sizes calibrating) | Benchmark subset and measured region | Eight pyperformance 1.14.0 kernels; measured region delimited by m5 ops from a built-in `_cs263_m5` module, startup and warm-up fast-forwarded on the atomic CPU (see D5 entry). |
| D6 | Open | Baseline CPU and predictor/cache sweep values | Proposal: `configs/hardware/baseline.json` (O3, 3 GHz, TournamentBP, 32 KiB 8-way L1I/L1D, 1 MiB 16-way L2, prefetchers off). Sweep values not chosen. |
| D7 | Partly resolved | Repeats, statistical summary, and raw-data storage | Raw data under `$CS263_DATA` (default: the repository root); on the lab host `/home/dlu/cs263-data`. Repeats are layout perturbations (D10). |
| D8 | Resolved | CPython versions and lab host | 3.12.16, 3.13.18, 3.14.10, 3.15.2, every engine each supports, built natively on an x86-64 Linux host (see D8 entry). |
| D9 | Resolved (captain) | Merged-dispatch control build | 3.15.2 `default` built with clang 19.1.7, P1 sweep only, gated on C0 (see D9 entry). |
| D10 | Proposal | Uncertainty for a deterministic simulator | Repeat runs with different guest-environment sizes (stack layout) instead of identical repeats (see D10 entry). |

## Entries

### D5 — Benchmarks and measured region (2026-11-28)

- **Decision:**
  - **Kernels:** eight pyperformance 1.14.0 kernels: nbody, spectral_norm, fannkuch, nqueens, richards, deltablue, raytrace, go. `benchmarks/pyperf/vendor.py` copies them from the archive (SHA-256 checked), removing only `import pyperf` and the `__main__` block.
  - **Harness:** `benchmarks/pyperf/harness.py` runs fixed iterations of each upstream loop body. Sizes and counts are in `benchmarks/pyperf/suite.json`: one iteration is about 10M guest instructions in 3.15 default; there are 16 warm-up iterations, 1 detailed warm-up, and 4 measured iterations.
  - **Measured region:** guest m5 ops from the built-in `_cs263_m5` module. Startup and warm-up run on the atomic CPU, `workbegin` switches to O3, and the measured region lies between `resetstats` and `dumpstats`. `workend` switches back to atomic for output and the engine report.
  - **Expected output:** native runs of every engine of a version must agree; that output becomes `benchmarks/pyperf/expected/<version>/`.
- **Evidence:**
  - The measured region retires the same instruction count on O3 and on the atomic CPU (nbody: 127,527,986), so the two CPUs execute one instruction stream.
  - A run that fails the measured-region check (`roi_markers_seen`) is rejected.
  - Executor counts after the run show JIT traces in `jit-on` only.
  - The warm-up length follows native executor counts. With 2 warm-up iterations, 3.14/3.15 `jit-on` had 0 executors for richards, deltablue, raytrace, and go. The counts stabilize by about 16 iterations for most kernels; go and deltablue still grow at 40.
- **Alternatives:** whole-process measurement with startup subtraction (rejected: startup is about 70M instructions and would dominate); O3 for the whole run (about 2x the host time); larger inputs (longer O3 time per run).
- **Consequences:**
  - `jit-on` is measured after a fixed warm-up, not at a proven steady state; the executor counts are reported with the results.
  - `richards` uses `IdleTaskRec.count` = 200 instead of 10000, and the harness checks the resulting counts against the native expected output.
  - Tail-call and JIT-build flags are build properties, checked in the build manifests; each run records the binary SHA-256 and links its build manifest.

### D8 — CPython versions, lab host, and data root (2026-11-28)

- **Decision:** build every engine each release supports, from the latest patch release of each series, pinned by commit:

  | Version | Tag | Commit | Engines |
  | --- | --- | --- | --- |
  | 3.12 | v3.12.16 | `2c2462af` | default |
  | 3.13 | v3.13.18 | `0d4bd512` | default, jit-off, jit-on |
  | 3.14 | v3.14.10 | `b703b2c5` | default, tailcall, jit-off, jit-on |
  | 3.15 | v3.15.2 | `5e58eaad` | default, tailcall, jit-off, jit-on |

  The lab host changed from Apple silicon to x86-64 Linux (WSL2, 16 cores, 23 GB). Both images are now built natively for amd64. The gem5 image is unchanged except for the host architecture, and the apt snapshot now applies. CPython is built natively, not cross-compiled. Sources come from GitHub archives of the pinned commits; `git get-tar-commit-id` checks each archive's embedded commit, and the SHA-256s are recorded. Bulky outputs go under `$CS263_DATA`. The repository is mounted read-only at `/work`, and the data root at its own absolute path.
- **Compiler policy (extends D3):** clang 21.1.8 compiles all C code of every version and variant. JIT stencils need the LLVM major each release's `Tools/jit` requires: Ubuntu clang 18.1.3 for 3.13, Ubuntu clang 19.1.1 for 3.14, and LLVM 21.1.8 for 3.15. Those Ubuntu packages come from the same pinned snapshot.
- **Build deviations, the same for every build:** `py_cv_module_xxlimited{,_35}=n/a`. 3.12 builds these shared-only example modules even with `--disable-test-modules`; they cannot link under `-static` and break `make install`. Every build also links the added `_cs263_m5` module (D5).
- **Evidence:** all 9 builds pass, and their manifests record the engine defines. 3.14 spells the tail-call macro `Py_TAIL_CALL_INTERP`; 3.15 renamed it `_Py_TAIL_CALL_INTERP`. Natively, all engines of a version print identical benchmark output, and only `jit-on` creates executors. The C smoke run on the new host reproduced the Phase 0 `simTicks` exactly (2438711514). Static dispatch counts (C0) are recorded in [journal](journal.md) (2026-11-27 ~23:15).
- **Consequences:**
  - Phase 0 runs (arm64 image) are not mixed with new runs.
  - Cross-version differences mix engine design with every other change between releases. This includes 3.15's default frame pointers (PEP 831) and different JIT thresholds and stencil compilers, so cross-version results are reported as context, not as design attributions.
  - The guest binary path changes the instruction count (37 instructions for a longer path in the C smoke). Every interpreter therefore runs from the same guest path, `/opt/cs263-python/bin/python3.X`, via a read-only mount.

### D9 — Merged-dispatch control build (2026-11-28, captain decision)

- **Decision:** add `default-clang19`. This is 3.15.2 `default` built with official clang 19.1.7, identical to `default` except `CC`/`CXX`. It is used **only** in the P1 indirect-predictor sweep, and only if C0 on its binary shows merged dispatch (a handful of `jmp *` sites instead of ~280). **It is the one exception to the single-C-compiler rule of D3.** Engine id: `cpython-3.15-default-clang19`.
- **Evidence:** LLVM 19's tail-duplication limit (llvm PR 78582) merged computed-goto dispatch: Elhage counted 332 `jmp *` sites with clang 18 against 3 with clang 19. That inflated the reported 3.14 tail-call gain. The fix (PR 114990) is in clang 21.1.8 and was not backported to 19.x (research report R4, R26). C0 shows that the clang 21.1.8 builds keep dispatch replicated.
- **Consequences:** this control tests whether a weak dispatch layout makes the interpreter sensitive to the indirect predictor. It does not enter any engine comparison outside P1.

### D11 — P3, P4, P5 screening sweeps (2026-11-28, captain decision)

- **Decision:** after `p2-conditional-v1`, run P3 (BTB `numEntries` {512, 1024, 16384} at 1-way, plus 4096 entries at 4-way), P4 (L1I {8, 16, 64} KiB, assoc fixed at 8) and P5 (SimpleIndirect 64x2 and 4096x4) from research report section 3.3. The baseline values (BTB 4096x1, L1I 32 KiB, SimpleIndirect 256x2) are `baseline-v1` r0, and P5's 1024x4 point is already in `p1-indirect-v1`. Each campaign uses screening mode (report 3.2): 9 engine configs (3.12 default; 3.13 default and jit-on; 3.14 and 3.15 default, tailcall and jit-on; no `jit-off`), 4 benchmarks, and layout pad r0 only. P6-P10 are not queued; the research agent will re-rank them after seeing results.
- **Benchmark choice (mine; the report names only a count of 4):** `richards` (call- and attribute-heavy), `nbody` (float, JIT-friendly), `fannkuch` (data-dependent branches), `raytrace` (largest code footprint, relevant to the BTB and L1I). `go`, `deltablue`, `nqueens` and `spectral_norm` are left out of the screening runs and remain in baseline and P1/P2.
- **Size:** 144 + 108 + 72 = 324 runs; `configs/experiments/p3-btb-v1.json`, `p4-l1i-v1.json`, `p5-indirect-capacity-v1.json`. Checked with `run_queue.py plan` and by applying every `set` override to the baseline hardware spec (no unknown fields).
- **Consequences:** `/home/dlu/cs263-data/logs/chain2.sh` waits for `chain.sh` (PID 788960) to exit, then runs P3, P4 and P5 in order with 15 workers each, followed by one `--retry-rejected` pass per campaign.

### D12 — Research queue v1.4 firm entries F1–F4 (2026-11-28, standing captain instruction)

- **Decision:** queue four campaigns after P3–P5, taken from research report section 0.0 (v1.4): `p7-l1i-prefetch-v1` (L1I `TaggedPrefetcher`, 9 engine configs × all 8 benchmarks, 72 runs), `p4-l1i-large-v1` (L1I 128 KiB and 512 KiB, 9 × 6 benchmarks, 108 runs), `p4-l1i-fill-v1` (L1I 8/16/64 KiB on nqueens and deltablue, 54 runs), `p10-l2-xver-v1` (L2 256 KiB and 4 MiB, default builds of 4 versions × deltablue and go, 16 runs). 250 runs. The provisional V1–V4 entries are not queued.
- **Interpretation notes:** 512 KiB L1I is a capacity-unlimited reference, not a realistic design point. `p4-l1i-fill-v1` reuses the point ids of `p4-l1i-v1` but is a separate campaign with different benchmarks; analysis must key on campaign and point. The baseline for every campaign is `baseline-v1` r0.
- **Effect checks (config only, C smoke `collatz` 20000 under O3; not measurements):** with `caches.l1i.prefetcher=TaggedPrefetcher`, `config.ini` shows a `TaggedPrefetcher` under `l1i-cache-0` (degree 2, on_inst true, on_miss false, prefetch_on_pf_hit true) and `pfIssued` = 1758 > 0. The L1I 512 KiB and L2 256 KiB / 4 MiB runs show the resolved sizes (524288, 262144, 4194304) with associativity unchanged (8 and 16). Outputs are in `$CS263_DATA/results/raw/.diagnostics/f1chk-pf`, `f2chk-512k`, `f4chk-l2-256k`, `f4chk-l2-4m`.
- **Consequences:** `chain3.sh` waits for `chain2.sh`, then runs F1, F2, F3 and F4 in order with 15 workers each, then one retry pass per campaign.

### D13 — Research queue v1.5: F5–F7 and the store-set spec (2026-11-28, standing captain instruction)

- **Decision:** queue after F1–F4: F5 `p11-storeset-v1` (`SSITSize` 4096; `store_set_clear_period` 4,000,000; all 12 engine configs × nbody, nqueens, richards, deltablue; 96 runs), F6 `p12-lq-v1` (`LQEntries` 64 and 128; 12 configs × nbody, spectral_norm, fannkuch, deltablue; 96 runs), F7 `p6-l1d-v1` (L1D 16 and 64 KiB; 9 configs × richards, deltablue, raytrace, go; 72 runs). V4 (`fetchWidth`) is deferred and not queued. Layout-control rebuilds are awaiting a captain decision and are not built.
- **Spec change:** `run_gem5.py --set` refuses fields that are not in the spec, so F5 uses `configs/hardware/baseline-storeset.json`: `baseline.json` plus `cpu.o3_params.SSITSize = "1024"` and `store_set_clear_period = 250000`, which are the gem5 v26 values that `config.ini` shows for the baseline runs. `baseline.json` is unchanged. F6 and F7 use `baseline.json`.
- **Neutrality check (measured, `diag-storeset-neutral`, 3.15 default nbody r0):** with `baseline-storeset.json` and no override, `numCycles` is 14,494,289 and `memOrderViolationEvents` 173,585, identical to `baseline-v1`. So the spec change is neutral. With `SSITSize=4096`, `config.ini` shows `SSITSize=4096` (`LFSTSize=1024`, `SSITAssoc=1`) and the same run has 70 violations and 12,947,146 cycles. This diagnostic is not part of the report; F5 reruns the point.
- **Consequences:** `chain4.sh` waits for `chain3.sh` (PID 1107709) and then runs F5, F6, F7 with 15 workers each, then a retry pass.

### D14 — Research queue v1.6: F8 and F9, jit-off L1I fills (2026-11-28, standing captain instruction)

- **Decision:** queue after F7: F8 `p4-l1i-jitoff-fill-v1` (L1I 8/16/64/128/512 KiB, engine `jit-off` of 3.13, 3.14 and 3.15 × richards, nbody, fannkuch, raytrace, nqueens, deltablue; 90 runs) and F9 `p7-l1i-prefetch-jitoff-v1` (L1I `TaggedPrefetcher`, `jit-off` × all 8 kernels; 24 runs). The screening L1I campaigns have no `jit-off`, and the baseline shows that `jit-off`, not `default`, is the JIT's control. Existing builds only.
- **Checks:** `run_queue.py plan` (90 and 24 runs, all pending), every override applied to the baseline spec, and all runs carry `PYTHON_JIT=0`. The two knobs (L1I size, L1I `TaggedPrefetcher`) are the ones whose effect was already confirmed from `config.ini` in D12, so no new smoke run was made. Point ids and values match `p4-l1i-v1`/F2 and F1.
- **Revision (research queue v1.11, 2026-11-28):** the `l1i-512k` point was dropped from F8 before it started, leaving 4 points and 72 runs (the 512 KiB reference adds nothing beyond 128 KiB, F2). `configs/experiments/p4-l1i-jitoff-fill-v1.json` was edited accordingly; no running process was touched.
- **Consequences:** `chain5.sh` waits for `chain4.sh` (PID 2071045). Analysis must key on campaign and point; the jit-off L1I data are in separate campaigns.

### D15 — Research queue v1.7: F10 and F11, BTB fills (2026-11-28, standing captain instruction)

- **Decision:** queue after F9: F10 `p3-btb-fill-v1` (points `btb-512x1`, `btb-16384x1`, `btb-4096x4`; 9 engine configs × nqueens, deltablue; 54 runs) and F11 `p3-btb-jitoff-fill-v1` (same points; `jit-off` of 3.13–3.15 × richards, nbody, fannkuch, raytrace, nqueens, deltablue; 54 runs). Existing builds only. `chain6.sh` waits for `chain5.sh` (PID 2610621).
- **Analysis note:** `analysis/report_assets.py` now restricts each sweep's tables to the campaign's own benchmarks and engines, so screening campaigns (4 kernels, 3 engines per release) are labelled as such, and it adds per-point IPC, direct, L1I, L1D, and BTB-miss MPKI macros. A sweep's baseline point is `baseline-v1` r0 restricted to the same kernels, so its geomeans differ from the eight-kernel baseline table; the report says so.

### D16 — Research queue v1.8: F12 and F13; BTB-miss metric correction (2026-11-28, standing captain instruction)

- **Decision:** queue after F11: F12 `p4-l1i-rest-v1` (L1I 16/64/128 KiB, assoc 8; all 12 engine configs × spectral_norm, go; 72 runs) and F13 `p13-l1i-assoc-v1` (L1I associativity 16 and 64 at 32 KiB; all 12 engine configs × fannkuch, nqueens, richards, raytrace; 96 runs). Existing builds only. `chain7.sh` waits for `chain6.sh` (PID 3527619).
- **Check:** two C-smoke O3 runs with `caches.l1i.assoc` 64 and 16 were accepted and `config.ini` shows `assoc` 64/16 with `size` 32768, so the 64-way point does not need the 32-way fallback. (Config check only; not a measurement.)
- **Metric correction:** `mispredictDueToBTBMiss_0::total` counts every indirect misprediction here, because indirect jumps are not installed in the BTB when an indirect predictor exists (research report R51; checked in the stats: for `btb-512x1__3.15-default__richards` the `IndirectUncond` component is 236,218 of 621,494). The report's BTB-miss MPKI now uses only `DirectCond + DirectUncond + CallDirect`. The first P3 summary and prose used the total and their BTB-miss numbers (for example 17.9 and 12.3 MPKI for 3.15 JIT on and default at 512 entries) were wrong; they are replaced (corrected values 15.35 and 8.49). The cycle-based findings were not affected.

### D17 — Research queue v1.9: F14 and F15, layout-pad error bars (2026-11-28, standing captain instruction)

- **Decision:** queue after F13, as lowest priority: F14 `p1-ittage-pads-v1` (the P1 ITTAGE point, 3.15 only, `default`, `tailcall`, `jit-off`, `jit-on` plus the clang-19 merged-dispatch control, 8 kernels, layout repeats r1 and r2; 80 runs) and F15 `p4-l1i-64k-pads-v1` (L1I 64 KiB, 3.15, 4 engines × richards, nbody, fannkuch, raytrace, nqueens, deltablue, repeats r1 and r2; 48 runs). The pads are the baseline's (r1 = 40, r2 = 1000 bytes of `CS263_PAD`); r0 is the point's original run. Existing builds only; the control stays confined to the indirect-predictor point (D9). `chain8.sh` waits for `chain7.sh` (PID 3583722), so they run after everything else and any newly approved campaign can be chained ahead of them.
- **Checks:** `run_queue.py plan` (80 and 48 runs), overrides applied to the baseline spec, all binaries exist, pad lengths 50 and 1010 in the environment strings.

### D18 — Captain-approved second baseline and layout controls (2026-11-28, captain decision "option A for both")

- **Second reference baseline `baseline-ittage`:** `configs/hardware/baseline-ittage.json` is `configs/hardware/baseline.json` with exactly one change, `branch_predictor.indirect = {"class": "ITTAGE", "params": {}}`, which is what `p1-indirect-v1`'s `ind-ittage` point resolved to (checked: the resolved specs are identical). Its baseline point is `p1-indirect-v1` `ind-ittage` r0 for every engine, so no baseline runs are needed. **Required check (passed):** one run from the new spec with no overrides (`diag-ittage-neutral`, 3.15 default nbody r0) gives `simInsts` 41,107,393 and `numCycles` 12,755,996, identical to `p1-indirect-v1/ind-ittage__3.15-default__nbody__r0`; the two `config.ini` files differ only in output paths. There is exactly one second baseline and never a third. Every campaign from it names it as `hardware` and `p1-indirect-v1` as `baseline_campaign`. Campaigns: G1 `b1-ittage-l1i-v1` (L1I 128 KiB, 512 KiB, TaggedPrefetcher; 3.15 × 4 engines × richards, nbody, fannkuch, raytrace, nqueens, deltablue; 72 runs) and G2 `b2-ittage-l1i64-btb-v1` (L1I 64 KiB, BTB 4-way; same scope; 48 runs).
- **Layout controls (G3), exact layout-only change:** four extra 3.15.2 builds, ids `default-fa32`, `default-fa64`, `tailcall-fa32`, `tailcall-fa64`, defined as `controls` in `configs/cpython/build.json` with `base_variant` `default` or `tailcall`. The only change from the base variant is that `configure` is run with `CFLAGS=-falign-functions=N` (N = 32 or 64), so every object file aligns function starts to N bytes (clang's x86-64 default is 16). The extra padding lies between functions and is never executed. `scripts/cpython/build_variant.sh` gained `configure_env` support for controls. (A first attempt built the same flag through `make EXTRA_CFLAGS=...`; I discarded those builds and rebuilt them as the research report specifies, with configure-time `CFLAGS`, so that the flag appears in `CONFIGURE_CFLAGS` of the manifest.)
- **Acceptance test (`analysis/layout_gate.py`):** (1) the build manifest shows the flag as the only difference from the base variant; (2) C0 counts and `_PyEval_EvalFrameDefault` size equal the base build's and `nm` shows moved addresses; (3) every benchmark output matches; (4) per kernel, ROI `IndirectUncond` count within 10 of `baseline-v1` r0 of the base build. Reported, not gating: (5) exact per-kernel instruction-count difference, (6) eval-function address mod 64 and 4096. A build that fails (1)–(4) is not a layout control and its runs are not used.
- **Limits (to state in the report):** for `default` the handlers live in one function, so the control moves that function as a whole and is weak; for `tailcall` it re-places each handler. The flag also moves data and heap addresses, so the band is "placement of code and data". Two rebuilds per engine give three layouts, not a distribution.
- **Queue order:** research report v1.10 says F2–F13, then G1–G3, then F14–F15. I replaced the idle waiter scripts `chain4`–`chain8` (none had started a run) with one script, `chainG.sh`, that waits for `chain3.sh` (F2–F4) and then runs G1, G2, G3, F5–F7, F8–F9, F10–F11, F12–F13, F14–F15, each group followed by a retry pass. That moves G1–G3 ahead of F5–F13 (allowed by the report when no running process is touched; F2 was not disturbed) because the captain prioritised them.

### D19 — Research queue v1.13: F14/F15 dropped; G4 and G5; G3 reading corrected (2026-11-29, standing captain instruction)

- **Queue changes:** F14 `p1-ittage-pads-v1` and F15 `p4-l1i-64k-pads-v1` are dropped (neither had started; their campaign files remain in `configs/experiments/` but are not queued). Added after F13: G4 `l2-layout-l1i128k-v1` (the four existing layout builds at `caches.l1i.size=128KiB`, 8 kernels, 32 runs; unperturbed references: `p4-l1i-large-v1` l1i-128k for six kernels and `p4-l1i-rest-v1` l1i-128k for spectral_norm and go) and G5 `l3-layout-ittage-v1` (the four builds at `baseline-ittage`, 8 kernels, 32 runs; references: `p1-indirect-v1` ind-ittage r0). **G6 (new 3.15 JIT builds with `-falign-functions`) is not approved: it is not built or queued** unless the researcher relays a yes.
- **Chain:** `chainG.sh` was replaced by `chainH.sh` (kill of a waiter only; its F5 queue process, PID 789527, was not touched). `chainH.sh` waits for that process, then runs F5–F7 (remaining), F8–F9, F10–F11, F12–F13, G4–G5, each group followed by a retry pass.
- **Correction to the G3 reading:** the first G3 report and summary combined every default layout with every tail-call layout (nine pairs, tail-call speedup 0.969–1.072), which mixes two alignments in one comparison and overstates the band. The report now uses the matched same-alignment pairs: tail-call speedup over default (8-kernel geomean) 1.018 (unperturbed), 1.041 (both aligned to 32) and 1.020 (both to 64), a small gain with a stable sign at suite level; per kernel the sign is the same in all three pairs on nbody, fannkuch, nqueens and go and flips on spectral_norm, richards, deltablue and raytrace. The per-engine layout spread (median 5.7% default, 5.1% tail-call, up to 12.1%) is unchanged. `analysis/report_assets.py`, `report/results-g3.tex`, the report table and the G3 summary were revised.

### D20 — G6: layout-control builds of the 3.15 JIT (2026-11-29, captain decision "yes, add option A for the JIT builds")

- **Decision:** build `jit-fa32` and `jit-fa64`, the 3.15.2 `jit` variant configured with `CFLAGS=-falign-functions=32` / `=64` (the change approved for G3 in D18, applied to the third 3.15 variant), defined as `controls` in `configs/cpython/build.json` with `base_variant` `jit` and engine names `jit-fa32-off`, `jit-fa32-on`, `jit-fa64-off`, `jit-fa64-on` (JIT off and on, `PYTHON_JIT=0/1`). Campaign G6 `l4-layout-jit-v1`: baseline hardware, 8 kernels, pad r0, 32 runs; references are the 3.15 `jit-off` and `jit-on` runs of `baseline-v1` r0. `run_queue.py` gained controls with several engine names; `build_variant.sh` records the stencil compiler for any build whose base variant is `jit`.
- **Gate (`analysis/layout_gate.py jit-static` / `jit-dynamic`):** the G3 items 1–6 for the JIT-off side, plus item 7: the generated stencil headers (`obj/jit_stencils*.h`) are byte-identical to the base `jit` build's; if they differ, the JIT-on runs of that build are not a layout control and are not used. With the JIT on, the executor count and dispatch count against the base `jit-on` run are reported (a large difference is a finding, not a failure).
- **Queue:** placed after G4–G5 by `chainI.sh`, which waits for `chainH.sh`; no running process was touched.

### D21 — Research queue v1.14: G7a and G7b (store-set effect across layouts), 2026-11-29

- **Decision:** add G7a `l5-layout-ssit4096-v1` (the four existing layout-control builds with `cpu.o3_params.SSITSize="4096"` exactly as in F5, 8 kernels, 32 runs) and G7b `p11-storeset-rest-v1` (the same point for 3.15 default and tailcall on spectral_norm, fannkuch, raytrace and go, 8 runs), which together with F5 give the unperturbed SSIT-4096 reference on all eight kernels. Both use `configs/hardware/baseline-storeset.json` (D13) with one override from the standard baseline; no new named baseline was created (only `baseline-ittage` is approved). Existing builds only.
- **Queue:** `chainJ.sh` (replacing the idle waiter `chainI.sh`) waits for `chainH.sh`, then runs G7b, G7a with a retry pass, and then G6 if the JIT static gate passes.
- **G6 static gate result (measured, `analysis/layout_gate.py jit-static`, 2026-11-29):** both `jit-fa32` and `jit-fa64` pass items 1, 2 and 6 and item 7 (the generated stencil headers `jit_stencils.h` and `jit_stencils-x86_64-unknown-linux-gnu.h` are byte-identical to the base `jit` build's). C0 counts and eval-loop size are identical (291 `jmp *`, 68,371 bytes). **Caveat:** for `jit-fa64` the start of `_PyEval_EvalFrameDefault` moves from 0x59c8c0 to 0x5b78c0, which is the same modulo 64 and 4096 (a shift of 108 KiB, 27 pages, caused by earlier code growing). So for the JIT build the 64-byte control repositions the rest of the code and data, but not the eval function's offset within a cache line or page; `jit-fa32` (0x5a5160, mod 64 = 32) does move it.

### D22 — G8: older releases from the ITTAGE baseline (2026-11-29, research queue v1.17)

- **Decision:** add one campaign, last and lowest priority (after G6): G8 `b3-ittage-l1i-xver-v1`, hardware `baseline-ittage` (D18; baseline point `p1-indirect-v1` `ind-ittage` r0), points `caches.l1i.size=64KiB` and `128KiB`, 3.13 and 3.14 with all their engines (3.13 default, jit-off, jit-on; 3.14 default, tailcall, jit-off, jit-on), richards, nbody, fannkuch, raytrace, nqueens, deltablue: 84 runs, existing builds only. It extends G1/G2 (3.15) to the older JIT releases.
- **Queue:** `chainK.sh` waits for `chainJ.sh` (which runs G7 and then G6 after `chainH.sh`). Checked with `run_queue.py plan` (84 runs, all pending, binaries exist, hardware `baseline-ittage.json`).

### D23 — Captain approval: 3.14 layout builds; standing approval for researcher-ranked builds and runs (2026-11-29, inbox 040)

- **Decision:** build four 3.14.10 layout controls, `default-fa32`, `default-fa64`, `tailcall-fa32`, `tailcall-fa64` (CFLAGS=-falign-functions=32/64, clang 21.1.8, same configure flags as the 3.14 base builds; the existing control definitions in `configs/cpython/build.json` now list versions 3.15 and 3.14). Run them, with the unperturbed 3.14 default and tailcall builds, at the baseline and at `SSITSize=4096` on the 8 kernels: G9a `l6-layout-314-v1` (32 runs, baseline hardware), G9b `l7-layout-314-ssit-v1` (32 runs, `baseline-storeset.json` with the override, D13), G9c `p11-storeset-314-v1` (8 runs: the unperturbed 3.14 default and tailcall at SSIT 4096 on spectral_norm, fannkuch, raytrace, go; F5 holds the other four kernels). Total 72 runs. References: the unperturbed 3.14 runs of `baseline-v1` r0 and `p11-storeset-v1`/`p11-storeset-314-v1`.
- **Gate:** the same as for the 3.15 builds (D18): manifests differ only by the flag; C0 counts and eval size identical with moved addresses; outputs match; ROI dispatch counts identical to the unperturbed build within 10; instruction counts reported. `analysis/layout_gate.py` now takes `--version`, `--campaign` and `--point`.
- **Queue:** the builds were started at 07:55Z at `nice 19` with one job set at a time (G8 is running); `chainL.sh` waits for `chainK.sh` (G8), runs the 3.14 static gate, and then G9c, G9a, G9b only if it passes.
- **Standing approval:** the captain also approved queueing any further builds or runs that the researcher ranks, without waiting for approval, with a summary when each sweep completes.

### D24 — New builds G10-G12 under the standing approval (2026-11-29, research report v1.22, inbox 041)

- **Decision:** after G8 and G9, build and run: **G10** `default-switch` (3.15.2 `default` configured with `--without-computed-gotos`; C0 first, recording the `jmp *` site count in `_PyEval_EvalFrameDefault`; then `p1-switch-v1`: P1's four points × 8 kernels = 32 runs, reporting instruction and dispatch ratios against `default`); **G11** `default-nofp` and `tailcall-nofp` (3.15.2 configured with `--without-frame-pointers`; check that the manifests carry neither `-fno-omit-frame-pointer` nor `-mno-omit-leaf-frame-pointer`, and count the `_TAIL_CALL_*` handlers that still start with `push %rbp`; then `x1-nofp-v1`: baseline and `SSITSize=4096` × 2 builds × 8 kernels = 32 runs); **G12** 3.11 `default` at tag `v3.11.18` (checked with `git ls-remote --tags`: the latest 3.11 patch tag; pinned by the tag's dereferenced commit `26badd80b6dc7786cd8fb63c3608a31f04754219`; expected outputs generated natively; then `x2-311-v1`: baseline, `ind-ittage` and `SSITSize=4096` × 8 kernels = 24 runs; a failed build or kernel is recorded as a finding and the rest runs). All builds: clang 21.1.8, static, no PGO, no LTO, manifests. **PGO is not built in this group: it was a separate captain decision (since approved, D25).**
- **Implementation:** controls may add configure arguments (`configure_extra`) in `configs/cpython/build.json`; new controls `default-switch`, `default-nofp`, `tailcall-nofp`; version 3.11 added to the build matrix; a campaign point may name its own hardware specification (`point.hardware`), which lets one campaign cover the baseline and the `baseline-storeset.json` point. Static checks are in `analysis/g10_g12_checks.py`.
- **Queue:** the builds were started at 08:00Z at `nice 19`, one at a time (G8 is running). `chainM.sh` waits for `chainL.sh` (G9) and then runs a native output check of the 3.14/3.15 builds, and G10, G11 and G12, each only if its builds exist.

### D25 — PGO control builds: a recorded exception to D3 (2026-11-29, captain approval of research report 7.1f, option A; inbox 042)

- **Decision (exception to D3, which requires no PGO/LTO for every build):** build five PGO controls with `--enable-optimizations` (PGO, no LTO), clang 21.1.8, static: 3.15 `default-pgo`, `tailcall-pgo` and `jit-pgo`, and 3.14 `default-pgo` and `tailcall-pgo`. Each is trained with CPython's standard profile task (`make profile-opt`: `-m test --pgo`), run natively in the builder image. The merged profile data (`code.profclangd`) is copied to `<build>/profile/` and its SHA-256, the profile task and the merger command are recorded in the build manifest (`flags.pgo_info`); a PGO build cannot be reproduced without that input. **They are labelled controls and never replace the standard builds**; they are used only in campaign G13 and next to the standard builds.
- **Campaigns (as specified in research report v1.23; my first single-campaign layout was replaced):** G13a `x3-pgo-baseline-v1` (original baseline), G13b `x3-pgo-ittage-v1` (`baseline-ittage` hardware, D18) and G13c `x3-pgo-ssit4096-v1` (`baseline-storeset.json` with `SSITSize="4096"`): each the 6 engine configs (3.15 `default-pgo`, `tailcall-pgo`, `jit-pgo-off`, `jit-pgo-on`; 3.14 `default-pgo`, `tailcall-pgo`) × 8 kernels, pad r0: 48 runs each, 144 in total (`run_queue.py plan` confirms). The standard no-PGO builds are the references (`baseline-v1`, `p1-indirect-v1`, `p11-storeset-v1` and its completions).
- **Build specification (v1.23):** the one change from the standard variant is `--enable-optimizations`; **no `--with-lto`, no BOLT**; same commits, clang 21.1.8, GNU ld, static, frame-pointer defaults untouched. The training workload is CPython's standard profile task (`-m test --pgo --timeout=...`) run natively in the builder container; **the benchmark kernels are not used for training**. Each manifest records the configure line, the profile task, `PGO_PROF_USE_FLAG` and `PGO_PROF_GEN_FLAG`, the regrtest summary of the training run (taken from `make.log`), the merged profile `code.profclangd` (copied to `<build>/profile/`) with its SHA-256, and the binary's SHA-256. If the standard task cannot complete in the static build, the fallback is the same command with the failing tests excluded (`-x`), recorded exactly and used for every PGO build of that version, and reported as a deviation.
- **Checks before a PGO build's runs are used (`analysis/g10_g12_checks.py pgo`, `layout_gate.py`-style dynamic comparisons):** outputs match; per kernel the ROI dispatch count with the JIT off is within 10 of the standard build's (JIT on: executor and dispatch counts reported); C0 counts, eval-loop size or handler count, and per-kernel instruction counts are reported against the standard build (not gates); the `jit-pgo` stencil headers are byte-identical to the standard `jit` build's (reported if not).
- **Reading rule:** a PGO build is one more placement of the code, and the layout controls (G3–G7) show that one placement per engine cannot settle differences of a few percent. The PGO runs can show whether the large effects (the JIT against its control, the L1I and predictor sensitivities, the instruction counts) carry over to PGO builds; they cannot refine the 1–3% tail-call figure.
- **Queue:** `build-pgo.sh` builds the five controls one at a time at `nice 19` after the G10–G12 builds; `chainN.sh` waits for `chainM.sh`, waits for the builds, runs the static checks and the native output check, and then runs G13a, G13b and G13c.

### D26 — Standing rule: exceptions to the measurement rules may be queued as side experiments; hard stop at 20:00Z (2026-11-29, captain, inbox 045)

- **Rule 1:** exceptions to the measurement rules (a different compiler, a different build recipe, and so on) may be queued without a captain decision when the researcher judges them justified. Each must be labelled a side/control experiment, must never replace a standard result, and is recorded here with its reason (D9 clang-19 control, D18 layout controls, D24 switch/nofp/3.11, D25 PGO are the cases so far). Anything that needs root or credentials, or that changes or deletes existing results, is still raised as `needs-decision`.
- **Rule 2 (hard stop):** simulations end about 2026-11-29 20:00Z (noon Pacific). Plan so the last campaign finishes by about 19:30Z with every summary written by 20:00Z. Do not start a campaign that cannot finish by then; prefer work that strengthens the final report. The captain's final report is due 2026-11-30 08:00Z.

### D27 — Run order by importance; campaigns G14–G20 (2026-11-29, captain correction 09:33Z, research report v1.26)

- **Captain's correction to D26 rule 2:** 20:00Z is a target, not a cap. Important campaigns run first, side or control experiments (rule exceptions, nice-to-haves) after them; important work may run past 20:00Z; side experiments that would not finish are dropped or flagged. Nothing already running is interrupted.
- **Implementation:** `chainM.sh` and `chainN.sh` (idle sequencers around the running G10 queue) were replaced by `chainP.sh`, a queue-driven runner. It waits for the running G10 queue, runs its retry pass, and then reads `$CS263_DATA/logs/queue.order` before every pick (a campaign is skipped while its file does not exist or while a `hold/<name>` marker exists), so the order can be changed without touching a running process. Order as set by the researcher's marks (report v1.28, section 0.0; applied 2026-11-29 09:40Z, replacing my first classification): **important:** G13a `x3-pgo-baseline`, G13b `x3-pgo-ittage`, G13c `x3-pgo-ssit4096`, G14 `x4-pgo-l1i`, G15 `b4-ittage-l1i128-rest`, G16 `l8-layout-jit-points`, G18 `v1-validation-kernels`, G17 `w1-warmup`; **side:** G11 `x1-nofp`, G19 `p9-fetchwidth`, G12 `x2-311`, G20 `l9-layout-shuffle`. A side entry never starts while an important one is ready; a side entry that cannot finish by 20:00Z is dropped (G20 first); important entries may run past 20:00Z. G10 `p1-switch` (running) comes first. G10 `p1-switch` (running) and its retry pass come first.
- **Labelled side/control experiments:** G10 (switch dispatch build, running), G11 (frame-pointer-free builds), G19 (fetch width), G12 (3.11), G20 (a different linker: `ld.lld` with section shuffling; only if it can finish). G13a-c (PGO) and G14–G18 are the important ones.
- **Defined so far:** G15 `b4-ittage-l1i128-rest-v1` (22 runs), G19 `p9-fetchwidth-v1` (32), G14 `x4-pgo-l1i-v1` (96); G16, G17, G18 and G20 need builds or preparation and are held until ready.

### D10 — Layout perturbation as the repeat unit (2026-11-28, proposal)

- **Proposal:** gem5 is deterministic, so identical repeats give identical results. Repeats instead set `CS263_PAD` in the guest environment to strings of different lengths, which shifts the initial stack layout. The spread across pads estimates sensitivity to memory layout (cf. "measurement bias" from environment size). Pad 0 is the primary run.

### D2 — gem5 revision, build, and container (2026-11-06)

- **Decision (for feasibility work; revisit before comparative runs):** gem5 `v26.0.0.0`, commit `fed0e07e930fecf1e73dce94dd44e69a5bf70c46`, built as `build/X86/gem5.opt` inside `docker/gem5/Dockerfile` on `ubuntu:24.04` pinned by digest. On Apple silicon the container is native `linux/arm64` and simulates an x86-64 guest. Guest binaries are cross-compiled with Ubuntu's `x86_64-linux-gnu-gcc` 13.3.0. Simulation mode starts as syscall emulation (SE) using the gem5 standard library (`scripts/gem5/se_run.py`).
- **Evidence:** v26.0.0.0 was the newest gem5 tag on 2026-11-06. Image `sha256:5bec718c5a56…` built successfully. Smoke run `results/raw/20261107T015213Z-smoke-collatz` (static C, `benchmarks/smoke/`) was accepted: gem5 exited normally, guest exit code 0, stdout matched the independently computed expected line, and all required counters were present. A repeat produced the same `simTicks` (2438711514). A run with `caches.l1i.size=16KiB` changed only that field in `config.ini`.
- **Alternatives:** an emulated `linux/amd64` container (simpler, native x86 CPython builds, but gem5 would run under Rosetta/QEMU); `gem5.fast` (faster, but loses debug flags needed to check JIT execution); gem5 v25.1.
- **Consequences and follow-up:**
  - The final link of `gem5.opt` was OOM-killed in an 8 GB Docker VM; the build now uses gem5's `--limit-ld-memory-usage` (bfd `--no-keep-memory`). This affects the host binary only, not simulated behaviour.
  - Ubuntu's snapshot service does not serve arm64 (`ubuntu-ports`), so arm64 images use the live mirror; exact package versions are in `/opt/manifest/apt-packages.tsv`. Comparative runs must share one image ID.
  - HDF5 stats output is disabled (library not installed); text `stats.txt` is used.
  - gem5 SE logged `ignoring syscall mprotect`, `rseq`, and `set_robust_list` for the static smoke binary. Ignored `mprotect` matters for the JIT (D4): test whether CPython's JIT runs correctly and whether its code really executes before relying on SE.
  - CPython must be built for x86-64 by cross-compilation. A static or carefully redirected dynamic build is needed because gem5 notes that dynamically linked SE binaries are only partially supported when host and guest ISAs differ.
  - CPython 3.15 (static, x86-64) runs under SE for every engine; see D4. The extra SE warnings for CPython are `newfstatat` flag bits, `madvise`, `rt_sigaction`, and one unsupported `ioctl` (ENOTTY), none of which changed output.
  - The stdlib `L1ICache`/`L1DCache`/`L2Cache` attach a `StridePrefetcher` by default and the stdlib private L1/L2 hierarchy fixes associativity; `se_run.py` sets every cache parameter from the spec instead.

### D1 — CPython revision and target (2026-11-13)

- **Decision (for feasibility work; revisit before comparative runs):** CPython `v3.15.2`, commit `5e58eaad7c58df58dfa8ea549c87996e01dd1077`, checked out by `scripts/cpython/fetch_source.sh` into `external/cpython` with no patches. Target `x86_64-linux-gnu`, cross-compiled in `docker/cpython-build` and linked statically for gem5 SE. Configuration: `configs/cpython/build.json`.
- **Evidence:** v3.15.2 was the newest stable tag on 2026-11-13 (3.16 is at alpha 2). Default, tail-call, and JIT variants all build from it, and all four engine configurations produced the expected output in gem5 SE on the O3 baseline (runs `results/raw/20261114T063642Z-pysmoke-*-o3`).
- **Alternatives:** 3.14.x (the JIT and tail-call interpreter are older and less mature there); a dynamically linked build with gem5 path redirects (gem5 documents only partial support when host and guest ISAs differ).
- **Consequences and follow-up:** stdlib modules that need third-party libraries are not built (see `docker/cpython-build/README.md`); `_decimal`, `zlib`, and `_ctypes` will matter for benchmark selection (D5).

### D3 — Toolchain, flags, and PGO/LTO (2026-11-13)

- **Decision (for feasibility work):** clang from the official LLVM 21.1.8 arm64 release (pinned by SHA-256) compiles all of CPython for every variant, with `--target=x86_64-linux-gnu`, Ubuntu's x86-64 glibc 2.39 sysroot, and GNU ld 2.42. CPython's default `OPT=-DNDEBUG -g -O3 -Wall` and its default frame-pointer flags apply to all variants. PGO and LTO are disabled for every variant. Linking uses `LDFLAGS=-static` and `MODULE_BUILDTYPE=static`.
- **Evidence:** the pinned `Tools/jit/README.md` requires LLVM 21 for the JIT; using that same clang for all variants avoids a compiler difference between engines. Each `build/cpython/<variant>/build-manifest.json` records the resolved flags, and they are identical apart from the engine options below.
- **Alternatives:** Ubuntu clang 20 for C plus LLVM 21 for JIT stencils only; GCC for the default build (cannot build the tail-call interpreter); PGO (training cannot run in a cross build without an x86-64 runner).
- **Consequences and follow-up:** a no-PGO/LTO build is slower than distributed CPython builds, so absolute numbers do not represent release binaries. Revisit if a PGO policy is needed for comparability with published results.

### D4 — Engine build and runtime matrix (2026-11-13)

- **Decision (for feasibility work):** three builds and four engine configurations.
  - `default`: no engine option; dispatch is computed gotos.
  - `tailcall`: `--with-tail-call-interp` (defines `_Py_TAIL_CALL_INTERP 1`).
  - `jit`: `--enable-experimental-jit=yes-off` (`-D_Py_TIER2=3 -D_Py_JIT`), run as `jit-off` (`PYTHON_JIT=0`) and `jit-on` (`PYTHON_JIT=1`).
  - Every run sets `PYTHON_JIT` and `PYTHONHASHSEED=0`, and the guest environment is exactly that list. Runs use `-S -s -B -P`, not `-I`/`-E`, which would make CPython ignore those variables.
- **Evidence:** the smoke workload `benchmarks/python-smoke/collatz.py` reports the engine from inside the guest. The tail-call build reports `_Py_TAIL_CALL_INTERP` true. Only `jit-on` reports `sys._jit.is_enabled()`. In `jit-on`, 124,215 of 134,100 hot-loop iterations observed `sys._jit.is_active()` true in gem5 (both atomic and O3), matching a run under Docker amd64 emulation. So JIT code does execute under SE even though gem5 ignores `mprotect`, which the JIT build called 5 times versus once for the other builds.
- **Alternatives:** a JIT-on tail-call build (not tested); `--enable-experimental-jit=yes` (JIT on by default) as a separate binary, rejected in favour of one binary toggled at runtime.
- **Consequences and follow-up:**
  - The smoke workload's `is_active()` probe runs in the hot loop. It adds about 60M instructions to every engine (197M → 257M for `default`), so its engine ratios partly measure builtin-call cost and are feasibility results, not findings.
  - Startup alone (`LIMIT=1`) is about 95M instructions for every engine. That is a large share of short workloads, so the measured region needs ROI markers or longer workloads (D5).
  - O3 simulation of the 210–266M-instruction smoke runs took 12.5–16 min of host time per run.

## Template for resolved entries

### Dn — Short title (YYYY-MM-DD)

- **Decision:**
- **Evidence:**
- **Alternatives:**
- **Consequences and follow-up:**
