#!/usr/bin/env bash
# Fetch and verify the pinned CPython source trees (configs/cpython/build.json).
#
#   scripts/cpython/fetch_source.sh [VERSION ...]      (default: every version)
#
# For each version: downloads the GitHub archive of the pinned commit to
# $CS263_DATA/src/tarballs/, checks that the archive's embedded commit id
# (git get-tar-commit-id) is the pinned commit, records its SHA-256 in
# $CS263_DATA/src/tarballs/SHA256SUMS (first download) or checks it against
# that record (later runs), and extracts it to $CS263_DATA/src/cpython-<tag>/.
# Then it copies the files listed in "added_files" (the _cs263_m5 module) into
# the tree. Nothing else in the tree is changed. Safe to rerun: an existing
# tree is re-verified against .cs263-source.json and the added files.
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=../lib/data_root.sh
. "${repo_root}/scripts/lib/data_root.sh"
data_root="$(cs263_data_root "$repo_root")"
cfg="${repo_root}/configs/cpython/build.json"
jqc() { jq -r "$@" "$cfg"; }

versions=("$@")
[ ${#versions[@]} -gt 0 ] || mapfile -t versions < <(jqc '.versions | keys[]')

tar_dir="${data_root}/src/tarballs"
sums="${tar_dir}/SHA256SUMS"
mkdir -p "$tar_dir"
touch "$sums"

for ver in "${versions[@]}"; do
  tag="$(jqc --arg v "$ver" '.versions[$v].tag')"
  commit="$(jqc --arg v "$ver" '.versions[$v].commit')"
  [ "$tag" != null ] || { echo "unknown version $ver" >&2; exit 2; }
  tarball="${tar_dir}/cpython-${commit}.tar.gz"
  src="${data_root}/src/cpython-${tag}"
  if [ ! -f "$tarball" ]; then
    url="$(jqc .source_archive | sed "s/{commit}/${commit}/")"
    echo "== downloading ${tag} (${commit}) from ${url}"
    curl -fsSL --retry 3 -o "${tarball}.part" "$url"
    mv "${tarball}.part" "$tarball"
  fi
  # git stops reading after the archive header, so gzip may die of SIGPIPE.
  got="$(set +o pipefail; gzip -dc "$tarball" 2>/dev/null | git get-tar-commit-id)"
  [ "$got" = "$commit" ] || { echo "${tarball}: archive commit ${got}, want ${commit}" >&2; exit 1; }
  sha="$(sha256sum "$tarball" | cut -d' ' -f1)"
  recorded="$(awk -v f="$(basename "$tarball")" '$2 == f {print $1}' "$sums")"
  if [ -z "$recorded" ]; then
    echo "${sha}  $(basename "$tarball")" >> "$sums"
  elif [ "$recorded" != "$sha" ]; then
    echo "${tarball}: SHA-256 ${sha} differs from recorded ${recorded}" >&2; exit 1
  fi

  marker="${src}/.cs263-source.json"
  if [ -f "$marker" ]; then
    [ "$(jq -r .commit "$marker")" = "$commit" ] && [ "$(jq -r .archive_sha256 "$marker")" = "$sha" ] \
      || { echo "${src} was extracted from a different archive; remove it to re-extract" >&2; exit 1; }
  else
    echo "== extracting ${tag} to ${src}"
    rm -rf "${src}.part"; mkdir -p "${src}.part"
    tar -xzf "$tarball" -C "${src}.part" --strip-components=1
    jq -n --arg tag "$tag" --arg commit "$commit" --arg sha "$sha" \
      --arg archive "$(basename "$tarball")" \
      '{tag: $tag, commit: $commit, archive: $archive, archive_sha256: $sha}' > "${src}.part/.cs263-source.json"
    mv "${src}.part" "$src"
  fi
  # Added files: copied from the repository so every build uses the committed version.
  while IFS=$'\t' read -r dest from; do
    install -m 0644 "${repo_root}/${from}" "${src}/${dest}"
  done < <(jqc '.added_files | to_entries[] | "\(.key)\t\(.value)"')
  echo "CPython ${tag} at ${commit}: archive sha256 ${sha}, tree ${src}"
done
