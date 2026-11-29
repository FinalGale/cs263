#!/usr/bin/env python3
"""Regenerate the vendored pyperformance kernels in benchmarks/pyperf/kernels/.

    benchmarks/pyperf/vendor.py PYPERFORMANCE_TARBALL

PYPERFORMANCE_TARBALL is the GitHub archive of pyperformance 1.14.0
(https://codeload.github.com/python/pyperformance/tar.gz/refs/tags/1.14.0,
commit 2ab96f98f98274d07ebfdfd66e4f021723179706); its SHA-256 is checked.

Each kernel is the upstream bm_<name>/run_benchmark.py with exactly two
mechanical changes, so the measured code is the upstream code:
  1. the line "import pyperf" is removed (pyperf is not installed in the guest;
     functions that still mention pyperf are never called), and
  2. everything from 'if __name__ == "__main__":' to the end is removed.
A header names the source and the SHA-256 of the upstream file. The harness
(benchmarks/pyperf/harness.py) defines how each kernel is driven.
pyperformance is MIT licensed; see benchmarks/pyperf/LICENSE.pyperformance.
"""

import hashlib
import sys
import tarfile
from pathlib import Path

TARBALL_SHA256 = "2eb90812292522297bb046e589e0876c00ec5b5f49e8653eca39f8fd942840ed"
PREFIX = "pyperformance-1.14.0/pyperformance/data-files/benchmarks"
KERNELS = ["nbody", "spectral_norm", "fannkuch", "nqueens", "richards", "deltablue", "raytrace", "go"]
# G18 validation kernels (research report 0.0; D28): chosen by the rule there before any simulated result existed.
VALIDATION_KERNELS = ["chaos", "float", "hexiom", "generators", "deepcopy", "coroutines", "scimark", "comprehensions", "pidigits"]
# Selection record: crypto_pyaes fails rule (i) (third-party module pyaes) and meteor_contest fails rule (iii) (one upstream solve is far above
# 10M instructions and cannot be shortened without changing the workload), so the alternates meteor_contest (rejected) and coroutines were taken in order.
OUT = Path(__file__).resolve().parent / "kernels"


def main():
    tar_path = Path(sys.argv[1])
    digest = hashlib.sha256(tar_path.read_bytes()).hexdigest()
    if digest != TARBALL_SHA256:
        raise SystemExit(f"{tar_path}: SHA-256 {digest}, want {TARBALL_SHA256}")
    OUT.mkdir(exist_ok=True)
    with tarfile.open(tar_path) as tar:
        license_text = tar.extractfile("pyperformance-1.14.0/COPYING").read()
        (OUT.parent / "LICENSE.pyperformance").write_bytes(license_text)
        for name in KERNELS + VALIDATION_KERNELS:
            out_dir = OUT if name in KERNELS else OUT.parent / "kernels-validation"  # the standard kernel directory must stay untouched (D30)
            out_dir.mkdir(exist_ok=True)
            member = f"{PREFIX}/bm_{name}/run_benchmark.py"
            raw = tar.extractfile(member).read()
            src = raw.decode()
            lines = src.splitlines(keepends=True)
            removed = [i for i, l in enumerate(lines) if l.strip() == "import pyperf"]
            if len(removed) != 1:
                raise SystemExit(f"{member}: expected one 'import pyperf' line, found {len(removed)}")
            main_at = [i for i, l in enumerate(lines) if l.startswith('if __name__ == "__main__":')
                       or l.startswith("if __name__ == '__main__':")]
            if len(main_at) != 1:
                raise SystemExit(f"{member}: expected one __main__ block")
            kept = [l for i, l in enumerate(lines[:main_at[0]]) if i != removed[0]]
            header = (
                f"# Vendored by benchmarks/pyperf/vendor.py from pyperformance 1.14.0\n"
                f"# ({member}, sha256 {hashlib.sha256(raw).hexdigest()}).\n"
                f"# Changes: removed 'import pyperf' and the __main__ block. MIT license.\n"
            )
            (out_dir / f"{name}.py").write_text(header + "".join(kept).rstrip() + "\n")
            print(f"wrote kernels/{name}.py")


if __name__ == "__main__":
    main()
