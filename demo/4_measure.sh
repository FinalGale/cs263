#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"

R=$CS263_DATA/results/raw
for run in baseline-v1/baseline__3.15-jit-off__raytrace__r0 \
           baseline-v1/baseline__3.15-jit-on__raytrace__r0 \
           p4-l1i-jitoff-fill-v1/l1i-128k__3.15-jit-off__raytrace__r0 \
           p4-l1i-large-v1/l1i-128k__3.15-jit-on__raytrace__r0; do
  jq -r --arg run "${run#*/}" '.key_stats | [$run, .simInsts, .["board.processor.switch.core.numCycles"],
     (1000 * (.["board.cache_hierarchy.l1i-cache-0.overallMisses::total"]|tonumber) / (.simInsts|tonumber) | .*10|round/10)] | @tsv' \
     "$R/$run/manifest.json"
done | column -t
