# syntax=docker/dockerfile:1
# CPython build image for the CS 263 engine study (x86-64 Linux host).
#
# Produces static x86-64 Linux CPython executables for gem5 syscall emulation.
# The host and guest are both x86-64, so CPython is built natively (no cross
# compile). One pinned LLVM (21.1.8) compiles all C code of every CPython
# version and variant. Each release's JIT stencils must be compiled by the LLVM
# major version that release's Tools/jit/README.md requires, so the image also
# carries Ubuntu's clang-18 (CPython 3.13) and clang-19 (CPython 3.14), used
# only by Tools/jit; 3.15 uses LLVM 21 for both.
#
# The CPython sources are not baked in: scripts/cpython/fetch_source.sh puts
# pinned source trees under $CS263_DATA/src, and scripts/build_cpython.sh
# mounts the repository at /work and the data root at its own host path.
# See docs/decisions.md (D1, D3, D4, D8).
#
# Build (needs BuildKit/buildx; both LLVM tarballs are fetched on the host first
# by scripts/build_cpython_image.sh and passed as a named build context):
#   docker build --build-context llvm=$CS263_DATA/downloads/llvm \
#       -t cs263-cpython-build:llvm21.1.8-amd64 docker/cpython-build

# Same base as docker/gem5 (ubuntu:24.04 resolved on 2026-11-06).
ARG UBUNTU_IMAGE=ubuntu@sha256:fe81560990fae86dc4743202b2cb4d3df98d0bcf949173cecef15ce1127ef852
FROM ${UBUNTU_IMAGE}
ARG UBUNTU_IMAGE

# Ubuntu snapshot timestamp: freezes apt package versions (same as docker/gem5).
ARG APT_SNAPSHOT=20261101T000000Z
# Official LLVM release tarball, pinned by the GitHub release asset digest
# (checked 2026-11-28).
ARG LLVM_VERSION=21.1.8
ARG LLVM_TARBALL=LLVM-21.1.8-Linux-X64.tar.xz
ARG LLVM_X64_SHA256=b3b7f2801d15d50736acea3c73982994d025b01c2f035b91ae3b49d1b575732b

ENV DEBIAN_FRONTEND=noninteractive

RUN set -eux; \
    test "$(dpkg --print-architecture)" = "amd64" || \
        { echo "this image is pinned for amd64 hosts only"; exit 1; }; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates; \
    sed -i -E "s#http://(archive|security).ubuntu.com/ubuntu/?#https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/#" /etc/apt/sources.list.d/ubuntu.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        curl xz-utils git file jq make pkg-config build-essential python3 \
        clang-18 llvm-18 clang-19 llvm-19; \
    rm -rf /var/lib/apt/lists/*

RUN --mount=type=bind,from=llvm,target=/dl set -eux; \
    echo "${LLVM_X64_SHA256}  /dl/${LLVM_TARBALL}" | sha256sum -c -; \
    mkdir -p /opt/llvm; \
    tar -xJf "/dl/${LLVM_TARBALL}" -C /opt/llvm --strip-components=1; \
    /opt/llvm/bin/clang --version

# Merged-dispatch control only (docs/decisions.md D3, D9): official clang
# 19.1.7, which still has LLVM's tail-duplication limit (llvm PR 78582) that
# merges computed-goto dispatch sites; the fix (PR 114990) is only in 20+.
# Only the compiler drivers and clang's resource headers are extracted, to
# /opt/llvm19; it is never on PATH and is used only through an absolute CC.
# The GitHub release has no asset digest or .sig for this file. The SHA-256
# below is the subject of the release's SLSA provenance attestation
# (LLVM-19.1.7-Linux-X64.tar.xz.jsonl), verified on 2026-11-28 with
# "gh attestation verify --repo llvm/llvm-project": signed by
# .github/workflows/release-binaries.yml@refs/tags/llvmorg-19.1.7.
ARG LLVM19_TARBALL=LLVM-19.1.7-Linux-X64.tar.xz
ARG LLVM19_X64_SHA256=4a5ec53951a584ed36f80240f6fbf8fdd46b4cf6c7ee87cc2d5018dc37caf679
RUN --mount=type=bind,from=llvm,target=/dl set -eux; \
    echo "${LLVM19_X64_SHA256}  /dl/${LLVM19_TARBALL}" | sha256sum -c -; \
    mkdir -p /opt/llvm19; \
    tar -xJf "/dl/${LLVM19_TARBALL}" -C /opt/llvm19 --strip-components=1 --wildcards \
        '*/bin/clang' '*/bin/clang-19' '*/bin/clang++' '*/lib/clang/19/include/*'; \
    /opt/llvm19/bin/clang --version

# /opt/llvm/bin first: clang, llvm-ar, ... resolve to LLVM 21.1.8. The JIT
# stencil builders of 3.13 and 3.14 look up clang-18 / clang-19 by name.
ENV PATH=/opt/llvm/bin:${PATH}

COPY write-image-manifest.sh /opt/manifest/write-image-manifest.sh
RUN UBUNTU_IMAGE="${UBUNTU_IMAGE}" APT_SNAPSHOT="${APT_SNAPSHOT}" \
    LLVM_VERSION="${LLVM_VERSION}" LLVM_TARBALL="${LLVM_TARBALL}" \
    LLVM_X64_SHA256="${LLVM_X64_SHA256}" \
    LLVM19_TARBALL="${LLVM19_TARBALL}" LLVM19_X64_SHA256="${LLVM19_X64_SHA256}" \
    sh /opt/manifest/write-image-manifest.sh

WORKDIR /work
