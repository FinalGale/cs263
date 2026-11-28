#!/bin/sh
# Record the inputs of the CPython build image to /opt/manifest/image.json.
# Called once during docker build; expects UBUNTU_IMAGE, APT_SNAPSHOT,
# LLVM_VERSION, LLVM_TARBALL, LLVM_X64_SHA256, LLVM19_TARBALL and
# LLVM19_X64_SHA256 in the environment.
set -eu
mkdir -p /opt/manifest
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n' | sort \
  > /opt/manifest/apt-packages.tsv
jq -n \
  --arg ubuntu_image "${UBUNTU_IMAGE}" \
  --arg apt_source "snapshot.ubuntu.com ${APT_SNAPSHOT}" \
  --arg host_arch "$(dpkg --print-architecture)" \
  --arg llvm_version "${LLVM_VERSION}" \
  --arg llvm_tarball "${LLVM_TARBALL}" \
  --arg llvm_sha256 "${LLVM_X64_SHA256}" \
  --arg clang "$(clang --version | head -n 1)" \
  --arg clang18 "$(clang-18 --version | head -n 1)" \
  --arg clang19 "$(clang-19 --version | head -n 1)" \
  --arg control_clang19 "$(/opt/llvm19/bin/clang --version | head -n 1)" \
  --arg llvm19_tarball "${LLVM19_TARBALL}" --arg llvm19_sha256 "${LLVM19_X64_SHA256}" \
  --arg ld "$(ld --version | head -n 1)" \
  --arg glibc "$(dpkg-query -W -f='${Version}' libc6-dev)" \
  --arg host_cc "$(gcc --version | head -n 1)" \
  --arg python3 "$(python3 --version)" \
  --arg built_at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  '{ubuntu_image: $ubuntu_image, apt_source: $apt_source,
    apt_packages: "/opt/manifest/apt-packages.tsv", built_at: $built_at,
    host_arch: $host_arch,
    llvm: {version: $llvm_version, prefix: "/opt/llvm", tarball: $llvm_tarball,
           tarball_sha256: $llvm_sha256, clang: $clang},
    jit_stencil_llvm: {"18": $clang18, "19": $clang19, "21": $clang},
    control_compiler: {prefix: "/opt/llvm19", clang: $control_clang19,
                       tarball: $llvm19_tarball, tarball_sha256: $llvm19_sha256},
    ld: $ld, libc6_dev: $glibc, host_cc: $host_cc, python_for_regen: $python3}' \
  > /opt/manifest/image.json
cat /opt/manifest/image.json
