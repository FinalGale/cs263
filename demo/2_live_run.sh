#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"

scripts/run_gem5.py --label demo-l1i128k-jiton --roi-switch \
  --hw configs/hardware/baseline.json --set caches.l1i.size=128KiB \
  --binary $CS263_DATA/build/cpython/3.15/jit/install/bin/python3.15 \
  --guest-mount $CS263_DATA/build/cpython/3.15/jit/install=/opt/cs263-python \
  --env PYTHONHASHSEED=0 --env PYTHON_JIT=1 --env CS263_M5OPS=1 --env CS263_PAD= \
  --progress-ticks 10000000000 \
  --expected-stdout benchmarks/pyperf/expected/3.15/raytrace.txt \
  -- -S -s -B -P /work/benchmarks/pyperf/harness.py raytrace 6 16 1 4
