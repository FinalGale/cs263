# gem5 container

A pinned image containing gem5 built for the **X86 guest ISA** (`build/X86/gem5.opt`, installed as `/opt/gem5/bin/gem5.X86.opt`), an x86-64 cross-compiler for guest programs, and the x86-64 `m5` utility and `libm5.a` for future region-of-interest markers.

| Input | Pinned value |
| --- | --- |
| Base image | `ubuntu:24.04` at `sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852` |
| gem5 | `v26.0.0.0`, commit `fed0e07e930fecf1e73dce94dd44e69a5bf70c46` |
| gem5 build | `scons --ignore-style --limit-ld-memory-usage build/X86/gem5.opt`, default bfd linker |
| Guest compiler | Ubuntu `gcc-x86-64-linux-gnu` (exact version in the image manifest) |
| apt packages | Snapshot `20261101T000000Z` on amd64 hosts, except `ca-certificates` and what it pulls in; live mirror on arm64 hosts (see limits) |

The container's own architecture matches the Docker host. On Apple silicon it is `linux/arm64`, so gem5 runs natively while simulating an x86-64 CPU; nothing runs under Rosetta or QEMU.

## Build

```sh
JOBS=5 scripts/build_gem5_image.sh   # tag: cs263-gem5:v26.0.0.0-x86-opt
```

`JOBS` sets compile parallelism only. gem5 needs roughly 1-1.5 GB of RAM per job; with an 8 GB Docker VM, use 4-5. The build needs BuildKit (the Docker buildx plugin). The build log goes to `$CS263_DATA/logs/docker-build-gem5.log`, or `logs/` in the repository when `CS263_DATA` is unset (not committed).

On a 16-core, 23 GB amd64 host (2026-12-03) a from-scratch build with `JOBS=5` took 25 minutes. The scons objects are kept in a BuildKit cache mount, so a later build can finish in about 3 minutes without being a clean compile. Either way the result had a new image ID. The script moves the `cs263-gem5:v26.0.0.0-x86-opt` tag to it, so tag an image you still need first:

```sh
docker tag cs263-gem5:v26.0.0.0-x86-opt cs263-gem5:v26.0.0.0-x86-opt-keep
```

The image records its inputs in `/opt/manifest/image.json` and every installed package version in `/opt/manifest/apt-packages.tsv`. `scripts/run_gem5.py` copies `image.json` and the image ID into each run manifest.

```sh
docker run --rm cs263-gem5:v26.0.0.0-x86-opt cat /opt/manifest/image.json
```

## Smoke test

```sh
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD":/work cs263-gem5:v26.0.0.0-x86-opt benchmarks/smoke/build.sh
scripts/run_gem5.py --label smoke-collatz \
    --binary build/benchmarks/smoke/collatz \
    --expected-stdout benchmarks/smoke/expected_stdout.txt -- 20000
```

The run goes to `$CS263_DATA/results/raw/<run_id>/` (`results/raw/` in the repository when unset) with a `manifest.json` whose `status` is `accepted` only if gem5 exited normally, the guest exited 0, stdout matched, and the required counters exist.

With the commands above (guest path `/work/build/benchmarks/smoke/collatz`) the run takes under 30 seconds and gives `simTicks = 2438711514` and `simInsts = 11359580`. The guest path is part of the input: the same binary run from a longer path under the data root gives 2438860032 and 11359617.

## Known limits

- **amd64 pinning is not complete.** `ca-certificates` is installed from the live mirror before apt switches to the snapshot. An image rebuilt on 2026-12-03 had newer `ca-certificates`, `openssl` and `libssl3t64` than the one built on 2026-11-28; every other package and the rest of `image.json` (apart from `built_at`) matched, and 112 campaign runs with the same guest binaries gave identical counters on both.
- **arm64 package pinning.** `snapshot.ubuntu.com` does not serve `ubuntu-ports` (it returned HTTP 401 on 2026-11-06), so arm64 builds take packages from the live mirror. Rebuilding later can pick up newer Ubuntu point releases of the host compiler or libraries. The exact versions used are in `apt-packages.tsv`; compare them before treating two image builds as identical. The guest binaries and gem5 source do not depend on this, but the gem5 host binary does.
- **Images built on different host architectures are different images.** An amd64-built and an arm64-built image compile gem5 with different host compilers. Keep all comparative runs on one image ID.
- `gem5.opt` keeps assertions and debug flags (useful for checking JIT execution with `--debug-flags`); it is slower than `gem5.fast`. Switching variants requires a decision-log entry.
