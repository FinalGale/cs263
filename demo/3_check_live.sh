#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"

latest=$(ls -d "$CS263_DATA"/results/raw/*-demo-l1i128k-jiton 2>/dev/null | sort | tail -n 1 || true)
if [ -z "$latest" ] || [ ! -f "$latest/manifest.json" ]; then
  echo "error: no demo-l1i128k-jiton run with a manifest.json under $CS263_DATA/results/raw; run demo/2_live_run.sh first" >&2
  exit 1
fi
echo "run folder: $(basename "$latest")"
jq '.status, .key_stats.simInsts, .key_stats["board.processor.switch.core.numCycles"]' "$latest/manifest.json"
