# Sourced by the build and run scripts. Resolves the data root that holds
# bulky, uncommitted outputs (source trees, builds, raw runs).
#
#   CS263_DATA=/path/to/data   use that directory (absolute; created if missing)
#   unset                      use the repository root (legacy layout:
#                              build/, results/raw/ inside the checkout)
#
# The containers mount the data root at the same absolute path as on the host,
# so paths recorded in manifests and CPython install prefixes are valid both
# inside and outside the containers.
cs263_data_root() {
  local repo_root="$1"
  local root="${CS263_DATA:-$repo_root}"
  case "$root" in
    /*) ;;
    *) echo "CS263_DATA must be an absolute path, got: $root" >&2; return 1 ;;
  esac
  mkdir -p "$root"
  (cd "$root" && pwd -P)
}
