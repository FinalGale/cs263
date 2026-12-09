# Demo video scripts

The commands run on camera, one script each, in the order they are run.

## Setup

- `export CS263_DATA=/absolute/path/to/cs263-data` (the data root holding `results/raw` and `build/`).
  Each script stops with a clear error if it is unset or not absolute.
- Run from the repository root, e.g. `demo/1_diff_hardware.sh`. Each script also moves to the
  repository root itself, so it works from any directory.
- `jq`, `diff` and `column` on `PATH`; script 2 also needs the gem5 setup used by `scripts/run_gem5.py`.

## Order and expected output

1. `demo/1_diff_hardware.sh` — diffs the resolved hardware config of the baseline and the
   128 KiB L1I runs (CPython 3.15 JIT on, raytrace). Expected: one change,
   `"size": "32KiB"` → `"size": "128KiB"`. Exits 0 when the files differ.
2. `demo/2_live_run.sh` — live gem5 run: CPython 3.15 JIT on, raytrace, L1I 128 KiB
   (about 8.5 minutes). Adds a new `results/raw/<timestamp>-demo-l1i128k-jiton` folder.
3. `demo/3_check_live.sh` — reads the newest `*-demo-l1i128k-jiton/manifest.json`, prints the
   run folder, then: `"accepted"`, `37649386` (instructions), `15825652` (cycles).
4. `demo/4_measure.sh` — the four-run raytrace table:

   | run | instructions | cycles | L1I misses / 1k instr |
   |---|---|---|---|
   | JIT off, 32 KiB | 42954444 | 22082414 | 9.5 |
   | JIT on, 32 KiB | 37649386 | 28339238 | 33.5 |
   | JIT off, 128 KiB | 42954444 | 18614779 | 0.1 |
   | JIT on, 128 KiB | 37649386 | 15825652 | 1.1 |
