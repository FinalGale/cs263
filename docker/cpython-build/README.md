# CPython build container

Builds static x86-64 Linux CPython executables for gem5 syscall emulation (SE). The image is `linux/amd64` only (its first step refuses other architectures), so host and guest are both x86-64 and CPython is built natively, not cross-compiled. The image holds the toolchain; CPython sources are downloaded into the data root, and every version, variant and build flag lives in [`configs/cpython/build.json`](../../configs/cpython/build.json).

| Input | Pinned value |
| --- | --- |
| Image tag | `cs263-cpython-build:llvm21.1.8-amd64` (the `image` field of `build.json`) |
| Base image | `ubuntu:24.04` at `sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852` (same as `docker/gem5`) |
| LLVM | 21.1.8 official `LLVM-21.1.8-Linux-X64.tar.xz`, SHA-256 `b3b7f280…75732b`, in `/opt/llvm` |
| LLVM 19 (merged-dispatch control only) | 19.1.7 official `LLVM-19.1.7-Linux-X64.tar.xz`, SHA-256 `4a5ec539…caf679`, in `/opt/llvm19` |
| JIT stencil compilers | Ubuntu `clang-18` (CPython 3.13), `clang-19` (3.14); 3.15 uses LLVM 21.1.8 |
| Linker and C library | Ubuntu GNU ld 2.42 and glibc 2.39 |
| apt packages | Snapshot `20261101T000000Z`, except `ca-certificates` and what it pulls in, which come from the live mirror |
| CPython | `v3.11.18`, `v3.12.16`, `v3.13.18`, `v3.14.10`, `v3.15.2`, each pinned by commit in `build.json` |

The same clang 21.1.8 compiles all C code of every standard version and variant.

## Build the image

You need Docker with the buildx plugin, `jq` and `curl`. `scripts/build_cpython_image.sh` downloads the LLVM 21 tarball into `$CS263_DATA/downloads/llvm/` and passes that directory to the build. The Dockerfile also needs the LLVM 19 tarball from the same directory, and **the script does not download it**: on a fresh data root the build fails with `/dl/LLVM-19.1.7-Linux-X64.tar.xz: No such file or directory`. Fetch it first:

```sh
export CS263_DATA=/path/to/cs263-data   # absolute; unset means the repository root
mkdir -p "$CS263_DATA/downloads/llvm"
curl -fL --retry 5 -o "$CS263_DATA/downloads/llvm/LLVM-19.1.7-Linux-X64.tar.xz" \
    https://github.com/llvm/llvm-project/releases/download/llvmorg-19.1.7/LLVM-19.1.7-Linux-X64.tar.xz
scripts/build_cpython_image.sh
```

The tarballs are 2.0 GB and 1.7 GB and the image is 16 GB. With both tarballs in place, a from-scratch image build took 10 minutes on a 16-core, 23 GB host (2026-12-03). The log goes to `$CS263_DATA/logs/docker-build-cpython.log`. Do not use a plain `docker build`: the Dockerfile needs the `llvm` build context that the script passes.

## Build CPython

Name each build as `<version>:<variant>`; a bare variant name is rejected with `unknown version`.

```sh
scripts/build_cpython.sh 3.15:default 3.15:tailcall 3.15:jit 3.15:default-switch
scripts/build_cpython.sh all    # every version x variant in build.json (not the controls)
```

`JOBS` (default 8) sets make jobs per build and `PARALLEL` (default 1) the number of builds run at once. After the source download, each of the four 3.15 builds above took under 35 seconds on the host above. Build logs go to `$CS263_DATA/build/cpython/logs/`.

`scripts/build_cpython.sh` first runs `scripts/cpython/fetch_source.sh`, which downloads the GitHub archive of the pinned commit to `$CS263_DATA/src/tarballs/`, checks the commit id embedded in it, extracts it to `$CS263_DATA/src/cpython-<tag>/` and adds the `_cs263_m5` module source. It then runs `scripts/cpython/build_variant.sh` in the container for each build. That script:

1. checks the source commit and the added file;
2. removes any earlier build of that version and variant, then configures out of tree with `--disable-shared`, `--without-ensurepip`, `--disable-test-modules`, `--without-pydebug`, `LDFLAGS=-static` and `MODULE_BUILDTYPE=static`, so stdlib extension modules are linked into the executable (a static binary cannot `dlopen` them);
3. installs to `$CS263_DATA/build/cpython/<version>/<variant>/install/` and writes `build-manifest.json` beside it (commit, configure arguments, toolchain versions, resolved flags, engine defines, missing modules, runtime probe, executable SHA-256, image ID).

The data root is mounted in the container at the same absolute path, so the install prefix compiled into the interpreter is the host path. Campaign runs mount each `install/` directory at the fixed guest path `/opt/cs263-python`.

## Engine variants

| Variant | Configure option | Engine evidence |
| --- | --- | --- |
| `default` | none | computed-goto dispatch (clang default) |
| `tailcall` | `--with-tail-call-interp` | `_Py_TAIL_CALL_INTERP` (`Py_TAIL_CALL_INTERP` on 3.14) in `pyconfig.h` and `sysconfig` |
| `jit` | `--enable-experimental-jit=yes-off` | `-D_Py_TIER2=3 -D_Py_JIT`; JIT off unless `PYTHON_JIT=1`; `sys._jit.is_available()`, `is_enabled()`, `is_active()` on 3.15 |

Controls such as `default-switch` (`--without-computed-gotos`) are listed under `controls` in `build.json` and are built the same way, as `<version>:<control>`.

## Comparing two builds

`sys.version` embeds the build time and the install prefix depends on the data root, so a rebuild changes the executable's SHA-256. Compare `build-manifest.json` inputs, not hashes.

A check on 2026-12-03 rebuilt 3.15 `default`, `tailcall`, `jit` and `default-switch` into a different data root. The manifests differed from the originals only in data-root paths, timestamps, executable hash, image ID, the `build.json` hash, the `make -j` value and newer fields that were empty or false. ROI instruction counts of the rerun `default`, `jit` and `default-switch` campaign cells matched exactly; cycles differed by up to 0.63%. `tailcall` was built but not simulated in a campaign. See [Reproducing the results](../../README.md#reproducing-the-results).

## Known limits

- **Missing optional modules.** The image has no development libraries for zlib, OpenSSL, libffi, mpdecimal, bzip2, xz, zstd, ncurses, readline, gdbm, uuid or Tk, so `zlib`, `_ssl`, `_hashlib`, `_ctypes`, `_decimal`, `_bz2`, `_lzma`, `_zstd`, `_curses`, `_curses_panel`, `readline`, `_dbm`, `_gdbm`, `_uuid` and `_tkinter` are not built (3.15.2). Benchmarks that import them will fail.
- **amd64 only.** Only x86-64 LLVM tarballs are pinned.
- **apt pinning is not complete.** An image rebuilt on 2026-12-03 had newer `ca-certificates`, `openssl` and `libssl3t64` than the one built on 2026-11-28; all other packages matched.
