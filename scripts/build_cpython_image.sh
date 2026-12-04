#!/usr/bin/env bash
# Build the pinned CPython builder image (docker/cpython-build).
#
# Downloads the two official LLVM release tarballs the Dockerfile reads
# (LLVM_TARBALL and LLVM19_TARBALL) to $CS263_DATA/downloads/llvm/ (resumable;
# skipped when already verified), checks each against the SHA-256 pinned in
# the Dockerfile, and passes that directory to the build as the named context
# "llvm", so the tarballs are not downloaded again inside the build.
# Needs Docker with buildx (BuildKit).
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "${repo_root}/scripts/lib/data_root.sh"
data_root="$(cs263_data_root "$repo_root")"
df="${repo_root}/docker/cpython-build/Dockerfile"
arg() { sed -n "s/^ARG $1=//p" "$df"; }
version="$(arg LLVM_VERSION)"; tarball="$(arg LLVM_TARBALL)"; sha="$(arg LLVM_X64_SHA256)"
tarball19="$(arg LLVM19_TARBALL)"; sha19="$(arg LLVM19_X64_SHA256)"
version19="${tarball19#LLVM-}"; version19="${version19%-Linux-X64.tar.xz}"
image="$(jq -r .image "${repo_root}/configs/cpython/build.json")"
dl="${data_root}/downloads/llvm"
mkdir -p "$dl" "${data_root}/logs"
fetch() {  # version tarball sha256
  if ! echo "$3  ${dl}/$2" | sha256sum -c --status - 2>/dev/null; then
    curl -fL --retry 5 -C - -o "${dl}/$2" \
      "https://github.com/llvm/llvm-project/releases/download/llvmorg-$1/$2"
    echo "$3  ${dl}/$2" | sha256sum -c -
  fi
}
fetch "$version" "$tarball" "$sha"
fetch "$version19" "$tarball19" "$sha19"
log="${data_root}/logs/docker-build-cpython.log"
echo "Building ${image}; log: ${log}"
docker build --progress=plain --build-context llvm="$dl" \
  -t "$image" "${repo_root}/docker/cpython-build" 2>&1 | tee "$log"
docker image inspect --format '{{.Id}}' "$image"
