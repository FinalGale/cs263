#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"

R=$CS263_DATA/results/raw
for f in "$R/baseline-v1/baseline__3.15-jit-on__raytrace__r0/hardware.resolved.json" \
         "$R/p4-l1i-large-v1/l1i-128k__3.15-jit-on__raytrace__r0/hardware.resolved.json"; do
  [ -f "$f" ] || { echo "error: missing $f" >&2; exit 2; }
done
# diff exits 1 when the files differ, which is the expected result here.
rc=0
diff <(jq -S . $R/baseline-v1/baseline__3.15-jit-on__raytrace__r0/hardware.resolved.json) \
     <(jq -S . $R/p4-l1i-large-v1/l1i-128k__3.15-jit-on__raytrace__r0/hardware.resolved.json) || rc=$?
[ "$rc" -le 1 ] || exit "$rc"
