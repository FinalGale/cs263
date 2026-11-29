#!/usr/bin/env bash
# Build one CPython version/variant as a static x86-64 Linux executable. Runs
# INSIDE the cs263-cpython-build image with the repository mounted at /work and
# the data root mounted at its host path ($CS263_DATA); use
# scripts/build_cpython.sh from the host.
#
#   scripts/cpython/build_variant.sh <version> <variant>
#
# Produces (not committed), under $CS263_DATA/build/cpython/<version>/<variant>/:
#   obj/                  out-of-tree build directory, configure.log, make.log, install.log
#   install/              prefix; bin/python<version> is the static guest binary
#   build-manifest.json   inputs, resolved flags, engine evidence, executable hash
set -euo pipefail
ver="${1:?usage: build_variant.sh <version> <variant>}"
variant="${2:?usage: build_variant.sh <version> <variant>}"
cd /work
cfg=/work/configs/cpython/build.json
data_root="${CS263_DATA:?CS263_DATA must be set (scripts/build_cpython.sh sets it)}"
# A variant is either a matrix variant of this version, or a labelled control
# ("controls": a base variant built with a different compiler, nothing else).
control="$(jq -c --arg v "$ver" --arg b "$variant" '.controls[$b] // empty | select(.versions | index($v))' "$cfg")"
if [ -n "$control" ]; then
  base_variant="$(jq -r .base_variant <<<"$control")"
else
  jq -e --arg v "$ver" --arg b "$variant" '.versions[$v].variants | index($b)' "$cfg" > /dev/null \
    || { echo "variant ${variant} is not built for ${ver} (configs/cpython/build.json)" >&2; exit 2; }
  base_variant="$variant"
fi
tag="$(jq -r --arg v "$ver" '.versions[$v].tag' "$cfg")"
want_commit="$(jq -r --arg v "$ver" '.versions[$v].commit' "$cfg")"
jit_llvm="$(jq -r --arg v "$ver" '.versions[$v].jit_llvm' "$cfg")"
src="${data_root}/src/cpython-${tag}"
jobs="${JOBS:-8}"
target="$(jq -r .target "$cfg")"

# Source identity: extracted by fetch_source.sh from the archive of the pinned commit.
[ "$(jq -r .commit "${src}/.cs263-source.json")" = "$want_commit" ] \
  || { echo "${src} is not commit ${want_commit}; run scripts/cpython/fetch_source.sh" >&2; exit 1; }
added_json="{}"
while IFS=$'\t' read -r dest from; do
  cmp -s "/work/${from}" "${src}/${dest}" \
    || { echo "${src}/${dest} differs from /work/${from}; rerun fetch_source.sh" >&2; exit 1; }
  added_json="$(jq --arg d "$dest" --arg f "$from" --arg s "$(sha256sum "${src}/${dest}" | cut -d' ' -f1)" \
    '. + {($d): {from: $f, sha256: $s}}' <<<"$added_json")"
done < <(jq -r '.added_files | to_entries[] | "\(.key)\t\(.value)"' "$cfg")

out="${data_root}/build/cpython/${ver}/${variant}"
prefix="${out}/install"
rm -rf "$out"; mkdir -p "${out}/obj"
mapfile -t common_args < <(jq -r '.common_configure[]' "$cfg")
mapfile -t variant_args < <(jq -r --arg v "$base_variant" '.variants[$v].configure[]' "$cfg")
# A control may add configure arguments (for example --without-computed-gotos).
if [ -n "$control" ]; then
  mapfile -t control_args < <(jq -r '.configure_extra // [] | .[]' <<<"$control")
  variant_args+=("${control_args[@]}")
fi
while IFS='=' read -r k v; do export "$k=$v"; done \
  < <(jq -r '.common_env | to_entries[] | "\(.key)=\(.value)"' "$cfg")
export CC="$(jq -r .toolchain.cc "$cfg")"
export CXX="$(jq -r .toolchain.cxx "$cfg")"
if [ -n "$control" ] && [ "$(jq -r '.toolchain.cc // empty' <<<"$control")" != "" ]; then
  CC="$(jq -r .toolchain.cc <<<"$control")"; CXX="$(jq -r .toolchain.cxx <<<"$control")"
fi
# A control may set environment variables for configure (for example CFLAGS for a layout-only change).
if [ -n "$control" ]; then
  while IFS='=' read -r k v; do [ -n "$k" ] && export "$k=$v"; done < <(jq -r '.configure_env // {} | to_entries[] | "\(.key)=\(.value)"' <<<"$control")
fi
# A control may also add make variables (for example EXTRA_CFLAGS for a layout-only change).
extra_make=()
if [ -n "$control" ]; then
  mapfile -t extra_make < <(jq -r '.extra_make_vars // [] | .[]' <<<"$control")
fi
export AR="$(jq -r .toolchain.ar "$cfg")"
export RANLIB="$(jq -r .toolchain.ranlib "$cfg")"
export READELF="$(jq -r .toolchain.readelf "$cfg")"
configure_args=("${common_args[@]}" "${variant_args[@]}" "--prefix=${prefix}")

cd "${out}/obj"
echo "== configure ${ver}/${variant}: ${configure_args[*]}"
"$src/configure" "${configure_args[@]}" > configure.log 2>&1 \
  || { echo "configure failed; see ${out}/obj/configure.log" >&2; tail -20 configure.log >&2; exit 1; }
# The added module is linked in as a builtin through the build tree's
# Modules/Setup.local (makesetup resolves its source to $(srcdir)/Modules/).
jq -r '.setup_local[]' "$cfg" > Modules/Setup.local
jq -r --arg v "$ver" '.versions[$v].setup_local_extra // [] | .[]' "$cfg" >> Modules/Setup.local
echo "== make ${ver}/${variant}"
make -j"$jobs" "${extra_make[@]}" > make.log 2>&1 \
  || { echo "make failed; see ${out}/obj/make.log" >&2; tail -30 make.log >&2; exit 1; }
echo "== make install ${ver}/${variant}"
make install "${extra_make[@]}" > install.log 2>&1 \
  || { echo "install failed; see ${out}/obj/install.log" >&2; tail -30 install.log >&2; exit 1; }

exe="${prefix}/bin/python${ver}"
[ -x "$exe" ] || { echo "missing $exe" >&2; exit 1; }
file_out="$(file -b "$exe")"
case "$file_out" in
  *x86-64*statically\ linked*|*x86-64*static-pie*) ;;
  *) echo "not a static x86-64 executable: $file_out" >&2; exit 1 ;;
esac

mk() { sed -n "s/^$1=[[:space:]]*//p" Makefile | head -n 1; }
# PGO controls: keep the merged profile data next to the build and record its hash (a PGO build cannot be
# reproduced without it).
pgo_json='{"enabled": false}'
if [ -n "$control" ] && [ "$(jq -r '.pgo // false' <<<"$control")" = true ]; then
  mkdir -p "${out}/profile"
  files_json='[]'
  while IFS= read -r f; do
    cp "$f" "${out}/profile/$(basename "$f")"
    files_json="$(jq --arg n "$(basename "$f")" --arg h "$(sha256sum "$f" | cut -d' ' -f1)" --argjson b "$(stat -c %s "$f")" '. + [{name: $n, sha256: $h, bytes: $b}]' <<<"$files_json")"
  done < <(find . -maxdepth 1 \( -name '*.profclangd' -o -name '*.profdata' \) | sort)
  [ "$files_json" != '[]' ] || { echo "PGO build produced no merged profile data" >&2; exit 1; }
  # regrtest summary of the training run, from make.log (run, failed, skipped, result)
  train_summary="$(grep -E '^(Total tests|Total test files|Result|Tests result|== Tests result|Failed tests|[0-9]+ tests? (skipped|failed))' make.log | tr '\n' ';' || true)"
  pgo_json="$(jq -n --argjson f "$files_json" --arg t "$(mk PROFILE_TASK)" --arg m "$(mk LLVM_PROF_MERGER)" \
    --arg use "$(mk PGO_PROF_USE_FLAG)" --arg gen "$(mk PGO_PROF_GEN_FLAG)" --arg ts "$train_summary" \
    '{enabled: true, profile_task: $t, merger: $m, prof_use_flag: $use, prof_gen_flag: $gen, training_summary: $ts, profile_files: $f}')"
fi
# Engine selection appears either in pyconfig.h (tail-call) or as -D flags in
# CONFIGURE_CFLAGS_NODIST (JIT: -D_Py_TIER2=3 -D_Py_JIT); record both.
defines="$(grep -E '^#define (_Py_JIT|_Py_TIER2|_?Py_TAIL_CALL_INTERP|Py_GIL_DISABLED|Py_DEBUG)\b' pyconfig.h || true)"
flag_defines="$(mk CONFIGURE_CFLAGS_NODIST | tr ' ' '\n' | grep -E '^-D' || true)"
defines="$(printf '%s\n%s\n' "$defines" "$flag_defines" | sed '/^$/d')"
missing="$(sed -n '/necessary bits to build these optional modules were not found/,/^$/p' make.log | tail -n +2 | tr -s ' \n' ' ')"
failed="$(sed -n '/Following modules built successfully but were removed\|Failed to build these modules/,/^$/p' make.log | tr -s ' \n' ' ')"

# The JIT stencil compiler: the clang that Tools/jit actually ran, from make.log.
jit_clang=""
if [ "$base_variant" = jit ]; then
  case "$jit_llvm" in
    21) jit_clang="$(clang --version | head -n 1)" ;;
    *) jit_clang="$(clang-"$jit_llvm" --version | head -n 1)" ;;
  esac
fi

# Runtime evidence, natively (host and guest are both x86-64): the engine the
# executable reports and that the _cs263_m5 module is built in.
probe='import json, sys, sysconfig
j = getattr(sys, "_jit", None)
print(json.dumps({"version": sys.version,
  "tail_call_interp": bool(sysconfig.get_config_var("_Py_TAIL_CALL_INTERP") or sysconfig.get_config_var("Py_TAIL_CALL_INTERP")),
  "jit_available": bool(j and j.is_available()),
  "jit_enabled_default": bool(j and j.is_enabled()),
  "cs263_m5_builtin": "_cs263_m5" in sys.builtin_module_names,
  "config_args": sysconfig.get_config_var("CONFIG_ARGS")}))'
runtime="$(env -i PYTHONHASHSEED=0 "$exe" -S -s -B -P -c "$probe")"
[ "$(jq -r .cs263_m5_builtin <<<"$runtime")" = true ] || { echo "_cs263_m5 is not built in" >&2; exit 1; }

jq -n \
  --arg version "$ver" --arg variant "$variant" \
  --argjson variant_spec "$(if [ -n "$control" ]; then echo "$control"; else jq --arg v "$variant" '.variants[$v]' "$cfg"; fi)" \
  --arg base_variant "$base_variant" --arg is_control "${control:+yes}" \
  --arg config_sha256 "$(sha256sum "$cfg" | cut -d' ' -f1)" \
  --arg tag "$tag" --arg commit "$want_commit" \
  --argjson source "$(cat "${src}/.cs263-source.json")" \
  --argjson added "$added_json" \
  --argjson setup_local "$(jq .setup_local "$cfg")" \
  --argjson setup_local_extra "$(jq --arg v "$ver" '.versions[$v].setup_local_extra // []' "$cfg")" \
  --arg target "$target" \
  --argjson configure_args "$(printf '%s\n' "${configure_args[@]}" | jq -R . | jq -s .)" \
  --argjson common_env "$(jq .common_env "$cfg")" \
  --argjson control_configure_env "$(if [ -n "$control" ]; then jq '.configure_env // {}' <<<"$control"; else echo '{}'; fi)" \
  --arg cc "$CC" --arg cxx "$CXX" --arg ar "$AR" \
  --arg cc_version "$($CC --version | head -n 1)" \
  --arg ld_version "$(ld --version | head -n 1)" \
  --arg jit_llvm "$jit_llvm" --arg jit_clang "$jit_clang" \
  --arg opt "$(mk OPT)" --arg basecflags "$(mk BASECFLAGS)" \
  --arg configure_cflags "$(mk CONFIGURE_CFLAGS)" \
  --arg cflags_nodist "$(mk CONFIGURE_CFLAGS_NODIST)" \
  --arg ldflags "$(mk CONFIGURE_LDFLAGS)" \
  --arg python_for_regen "$(mk PYTHON_FOR_REGEN)" \
  --arg pyconfig_defines "$defines" \
  --arg missing_modules "$missing" --arg failed_modules "$failed" \
  --arg exe "$exe" --arg exe_sha256 "$(sha256sum "$exe" | cut -d' ' -f1)" \
  --arg file_out "$file_out" \
  --argjson runtime "$runtime" \
  --arg image "${CS263_IMAGE:-unknown}" --arg image_id "${CS263_IMAGE_ID:-unknown}" \
  --argjson image_manifest "$(cat /opt/manifest/image.json)" \
  --arg built_at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --arg jobs "$jobs" \
  --argjson pgo_info "$pgo_json" \
  --argjson extra_make_vars "$(printf '%s\n' "${extra_make[@]}" | jq -R . | jq -s 'map(select(. != ""))')" \
  '{schema: "cs263-cpython-build-manifest/v1", version: $version, variant: $variant,
    variant_spec: $variant_spec, base_variant: $base_variant, control: ($is_control == "yes"),
    build_config: {path: "configs/cpython/build.json", sha256: $config_sha256},
    cpython: {tag: $tag, commit: $commit, source: $source,
              patches: [], added_files: $added, setup_local: $setup_local, setup_local_extra: $setup_local_extra},
    target: $target,
    configure: {args: $configure_args, env: ($common_env + $control_configure_env)},
    toolchain: {cc: $cc, cxx: $cxx, ar: $ar, cc_version: $cc_version, ld: $ld_version,
                jit_stencil_llvm_major: (if $jit_llvm == "null" then null else ($jit_llvm | tonumber) end),
                jit_stencil_clang: (if $jit_clang == "" then null else $jit_clang end),
                python_for_regen: $python_for_regen},
    flags: {OPT: $opt, BASECFLAGS: $basecflags, CONFIGURE_CFLAGS: $configure_cflags,
            CONFIGURE_CFLAGS_NODIST: $cflags_nodist, CONFIGURE_LDFLAGS: $ldflags,
            pgo: $pgo_info.enabled, lto: false, pgo_info: $pgo_info},
    pyconfig_defines: ($pyconfig_defines | split("\n") | map(select(. != ""))),
    modules: {missing_optional: $missing_modules, failed: $failed_modules},
    executable: {path: $exe, sha256: $exe_sha256, file: $file_out},
    runtime_probe: $runtime,
    extra_make_vars: $extra_make_vars,
    build_command: ("make -j" + $jobs + " && make install"),
    image: {name: $image, id: $image_id, manifest: $image_manifest},
    built_at: $built_at}' > "${out}/build-manifest.json"
echo "== ${ver}/${variant}: ${exe}"
echo "   ${file_out}"
echo "   defines: $(echo "$defines" | tr '\n' ';')"
echo "   runtime: ${runtime}"
