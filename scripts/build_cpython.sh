#!/usr/bin/env bash
# Build CPython versions/variants in the pinned builder image.
#
#   scripts/build_cpython.sh 3.15:default 3.15:jit ...   specific builds
#   scripts/build_cpython.sh all                         every build in the matrix
#
# Versions, variants and flags: configs/cpython/build.json. Output:
# $CS263_DATA/build/cpython/<version>/<variant>/ (see scripts/lib/data_root.sh).
# PARALLEL builds run at once (default 1), each with JOBS make jobs (default 8).
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "${repo_root}/scripts/lib/data_root.sh"
data_root="$(cs263_data_root "$repo_root")"
cfg="${repo_root}/configs/cpython/build.json"
image="$(jq -r .image "$cfg")"
image_id="$(docker image inspect --format '{{.Id}}' "$image")"

builds=()
for arg in "$@"; do
  if [ "$arg" = all ]; then
    mapfile -t -O "${#builds[@]}" builds < <(jq -r '.versions | to_entries[] | .key as $v | .value.variants[] | "\($v):\(.)"' "$cfg")
  else
    builds+=("$arg")
  fi
done
[ ${#builds[@]} -gt 0 ] || { echo "usage: $0 VERSION:VARIANT ... | all" >&2; exit 2; }

mapfile -t versions < <(printf '%s\n' "${builds[@]}" | cut -d: -f1 | sort -u)
"${repo_root}/scripts/cpython/fetch_source.sh" "${versions[@]}"

log_dir="${data_root}/build/cpython/logs"
mkdir -p "$log_dir"
build_one() {
  local ver="${1%%:*}" variant="${1##*:}"
  docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e JOBS="${JOBS:-8}" \
    -e CS263_IMAGE="$image" -e CS263_IMAGE_ID="$image_id" -e CS263_DATA="$data_root" \
    -v "${repo_root}":/work:ro -v "${data_root}":"${data_root}" -w /work "$image" \
    scripts/cpython/build_variant.sh "$ver" "$variant" > "${log_dir}/${ver}-${variant}.log" 2>&1
}
status=0
running=0
pids=(); names=()
for b in "${builds[@]}"; do
  build_one "$b" & pids+=($!); names+=("$b")
  running=$((running + 1))
  if [ "$running" -ge "${PARALLEL:-1}" ]; then
    wait "${pids[0]}" && echo "ok   ${names[0]}" || { echo "FAIL ${names[0]} (see ${log_dir})"; status=1; }
    pids=("${pids[@]:1}"); names=("${names[@]:1}"); running=$((running - 1))
  fi
done
for i in "${!pids[@]}"; do
  wait "${pids[$i]}" && echo "ok   ${names[$i]}" || { echo "FAIL ${names[$i]} (see ${log_dir})"; status=1; }
done
exit $status
