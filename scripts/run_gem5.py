#!/usr/bin/env python3
"""Run one gem5 SE simulation in the pinned container and record it.

Example (C smoke test, whole process measured):

    scripts/run_gem5.py --label smoke-collatz \\
        --binary build/benchmarks/smoke/collatz \\
        --expected-stdout benchmarks/smoke/expected_stdout.txt -- 20000

Benchmarks use --roi-switch: the guest starts on gem5's atomic CPU, switches
to the detailed core at its m5 workbegin op, and its m5 resetstats/dumpstats
ops delimit the measured region (scripts/gem5/se_run.py). One-factor sweeps
derive from the baseline with --set, which is recorded:

    scripts/run_gem5.py ... --set caches.l1i.size=16KiB

Writes OUT_DIR (default $CS263_DATA/results/raw/<utc-stamp>-<label>/):
  manifest.json            inputs, versions, checks, and status
  hardware.resolved.json   the exact hardware spec passed to gem5
  gem5.stdout, gem5.stderr simulator console output
  program.stdout/.stderr   guest program output
  m5out/                   stats.txt, config.ini, config.json, sim_exit.json

Every run is kept, including failures; manifest.json says why a run is
rejected. The data root is $CS263_DATA (absolute), or the repository root
when unset; it is mounted in the container at the same absolute path, and the
repository at /work. Uses only the Python standard library on the host.
"""

import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_IMAGE = "cs263-gem5:v26.0.0.0-x86-opt"
CONTAINER_REPO = "/work"
# SE exit cause when the guest's last thread calls exit().
NORMAL_EXIT_CAUSE = "exiting with last active thread context"
# Detailed-core stat prefix: a plain SimpleProcessor names its core
# "cores", the switchable processor used by --roi-switch names it "switch".
CORE_PREFIX = {False: "board.processor.cores.core.", True: "board.processor.switch.core."}
# Counters a run must contain to enter analysis (suffixes after the core
# prefix for core counters). Names verified against gem5 v26.0.0.0 stats.txt
# for the stdlib SimpleBoard with one O3 core.
GLOBAL_COUNTERS = ["simSeconds", "simTicks", "simInsts"]
CORE_COUNTERS = [
    "numCycles",
    "branchPred.lookups_0::total",
    "branchPred.condIncorrect",
    "branchPred.committed_0::total",
    "branchPred.mispredicted_0::total",
]
CACHE_COUNTERS = [
    "board.cache_hierarchy.l1i-cache-0.overallMisses::total",
    "board.cache_hierarchy.l1d-cache-0.overallMisses::total",
    "board.cache_hierarchy.l2-cache-0.overallMisses::total",
]


def required_counters(roi):
    return GLOBAL_COUNTERS + [CORE_PREFIX[roi] + c for c in CORE_COUNTERS] + CACHE_COUNTERS


def data_root():
    root = os.environ.get("CS263_DATA")
    if not root:
        return REPO
    path = Path(root)
    if not path.is_absolute():
        raise SystemExit(f"CS263_DATA must be absolute, got {root!r}")
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def git_state():
    rev = run(["git", "rev-parse", "HEAD"], cwd=REPO).stdout.strip()
    dirty = run(["git", "status", "--porcelain"], cwd=REPO).stdout.strip()
    return {"commit": rev, "dirty": bool(dirty), "dirty_paths": dirty.splitlines()}


def apply_override(spec, assignment):
    key, sep, raw = assignment.partition("=")
    if not sep:
        raise SystemExit(f"--set needs key=value, got {assignment!r}")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        value = raw
    node = spec
    parts = key.split(".")
    for part in parts[:-1]:
        if part not in node:
            raise SystemExit(f"--set {key}: no field {part!r} in spec")
        node = node[part]
    if parts[-1] not in node:
        raise SystemExit(f"--set {key}: no field {parts[-1]!r}; refusing to add new fields")
    node[parts[-1]] = value


def last_retired(path):
    """Instructions retired so far, from the last PROGRESS heartbeat in gem5.stdout (None if unknown)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 4096))
            lines = f.read().decode(errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if line.startswith("PROGRESS "):
            try:
                insts = json.loads(line[len("PROGRESS "):])["insts"]
            except (ValueError, KeyError):
                return None
            vals = [v for v in insts.values() if v is not None]
            return max(vals) if vals else None
    return None


def parse_stats(path):
    """Return (first dump as {name: value string}, number of dumps)."""
    stats, dumps = {}, 0
    if not path.exists():
        return stats, dumps
    for line in path.read_text().splitlines():
        if line.startswith("---------- Begin Simulation Statistics"):
            dumps += 1
            continue
        if line.startswith("---------- End Simulation Statistics"):
            continue
        if dumps != 1:
            continue
        m = re.match(r"^(\S+)\s+(\S+)", line)
        if m:
            stats.setdefault(m.group(1), m.group(2))
    return stats, dumps


class Mounts:
    """Host <-> container path mapping: repo at /work, data root at itself,
    plus read-only guest mounts (HOST=GUEST) that take precedence."""

    def __init__(self, data, guest_mounts=()):
        self.data = data
        self.guest = []
        for spec in guest_mounts:
            host, sep, guest = spec.partition("=")
            if not sep or not guest.startswith("/"):
                raise SystemExit(f"--guest-mount needs HOST=/GUEST, got {spec!r}")
            self.guest.append((Path(host).resolve(), guest.rstrip("/")))

    def container(self, path):
        path = Path(path).resolve()
        for host, guest in self.guest:
            try:
                return f"{guest}/{path.relative_to(host)}"
            except ValueError:
                pass
        try:
            return f"{CONTAINER_REPO}/{path.relative_to(REPO)}"
        except ValueError:
            pass
        try:
            path.relative_to(self.data)
            return str(path)
        except ValueError:
            raise SystemExit(f"{path} must be inside the repository or the data root {self.data}")

    def docker_args(self):
        args = ["-v", f"{REPO}:{CONTAINER_REPO}:ro"]
        if self.data != REPO:
            args += ["-v", f"{self.data}:{self.data}"]
        else:  # legacy layout: outputs inside the checkout, which must be writable
            args = ["-v", f"{REPO}:{CONTAINER_REPO}"]
        for host, guest in self.guest:
            args += ["-v", f"{host}:{guest}:ro"]
        return args


def label_path(path, data):
    """Record a path relative to the repo or the data root."""
    path = Path(path).resolve()
    for base, tag in ((REPO, ""), (data, "$CS263_DATA/")):
        try:
            return tag + str(path.relative_to(base))
        except ValueError:
            pass
    return str(path)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--label", required=True, help="short name used in the run id")
    p.add_argument("--hw", default=REPO / "configs/hardware/baseline.json", type=Path)
    p.add_argument("--set", action="append", default=[], dest="overrides", metavar="KEY=VALUE")
    p.add_argument("--binary", required=True, type=Path, help="guest binary (repo or data root)")
    p.add_argument("--expected-stdout", type=Path, help="exact expected guest stdout")
    p.add_argument("--env", action="append", default=[], metavar="K=V", help="guest environment")
    p.add_argument("--engine", default="none", help="engine/build label for the manifest")
    p.add_argument("--image", default=DEFAULT_IMAGE)
    p.add_argument("--roi-switch", action="store_true",
                   help="fast-forward on the atomic CPU; measure between the guest's m5 resetstats/dumpstats")
    p.add_argument("--guest-mount", action="append", default=[], metavar="HOST=GUEST",
                   help="mount HOST read-only at GUEST; paths under HOST are passed to the guest as GUEST/... "
                   "(used to give every engine the same interpreter path)")
    p.add_argument("--timeout", type=int, default=0, metavar="SECONDS",
                   help="kill the simulation after SECONDS of host time and record the run as rejected (0 = none)")
    p.add_argument("--stall-seconds", type=int, default=0, metavar="SECONDS",
                   help="kill the run if the heartbeat's retired-instruction count does not change for this many host seconds (needs --progress-ticks); the run is then rejected as stalled")
    p.add_argument("--progress-ticks", type=int, default=0,
                   help="se_run.py heartbeat: print a PROGRESS line to gem5.stdout every N simulated ticks")
    p.add_argument("--out-dir", type=Path, help="run directory (must not exist)")
    p.add_argument("--meta", type=Path, help="JSON file merged into the manifest as 'run_spec'")
    p.add_argument("args", nargs="*", help="guest program arguments (after --)")
    opts = p.parse_args()

    data = data_root()
    mounts = Mounts(data, opts.guest_mount)
    hw_base = json.loads(opts.hw.read_text())
    hw = copy.deepcopy(hw_base)
    for assignment in opts.overrides:
        apply_override(hw, assignment)

    if not opts.binary.exists():
        raise SystemExit(f"binary not found: {opts.binary}")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if opts.out_dir:
        out = opts.out_dir.resolve()
        run_id = out.name
    else:
        run_id = f"{stamp}-{re.sub(r'[^A-Za-z0-9_.-]', '_', opts.label)}"
        out = data / "results" / "raw" / run_id
    out.mkdir(parents=True)
    (out / "hardware.resolved.json").write_text(json.dumps(hw, indent=2) + "\n")

    c = mounts.container
    gem5_cmd = [
        "gem5", "-d", c(out / "m5out"), f"{CONTAINER_REPO}/scripts/gem5/se_run.py",
        "--hw", c(out / "hardware.resolved.json"),
        "--binary", c(opts.binary),
        "--stdout-file", c(out / "program.stdout"),
        "--stderr-file", c(out / "program.stderr"),
    ]
    if opts.roi_switch:
        gem5_cmd.append("--roi-switch")
    if opts.progress_ticks:
        gem5_cmd += ["--progress-ticks", str(opts.progress_ticks)]
    for e in opts.env:
        gem5_cmd += ["--env", e]
    gem5_cmd += ["--", *opts.args]
    container = "cs263-" + hashlib.sha256(str(out).encode()).hexdigest()[:16]
    docker_cmd = [
        "docker", "run", "--rm", "--name", container, "--user", f"{os.getuid()}:{os.getgid()}",
        *mounts.docker_args(), "-w", CONTAINER_REPO, opts.image, *gem5_cmd,
    ]

    image_id = run(["docker", "image", "inspect", "--format", "{{.Id}}", opts.image]).stdout.strip()
    image_manifest = run(["docker", "run", "--rm", opts.image, "cat", "/opt/manifest/image.json"])
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    t0 = time.monotonic()
    # Stream console output to the run directory so heartbeats are visible live.
    timed_out = False
    stalled = False
    with open(out / "gem5.stdout", "w") as so, open(out / "gem5.stderr", "w") as se:
        proc = subprocess.Popen(docker_cmd, stdout=so, stderr=se)
        last_insts, last_change = None, time.monotonic()
        while True:
            try:
                proc.wait(timeout=20 if opts.stall_seconds else (opts.timeout or None))
                break
            except subprocess.TimeoutExpired:
                now = time.monotonic()
                if opts.timeout and now - t0 > opts.timeout:
                    timed_out = True
                    run(["docker", "kill", container])
                    proc.wait()
                    break
                if opts.stall_seconds:
                    insts = last_retired(out / "gem5.stdout")
                    if insts != last_insts:
                        last_insts, last_change = insts, now
                    elif insts is not None and now - last_change > opts.stall_seconds:
                        stalled = True
                        run(["docker", "kill", container])
                        proc.wait()
                        break
    wall = time.monotonic() - t0

    m5out = out / "m5out"
    sim_exit_path = m5out / "sim_exit.json"
    sim_exit = json.loads(sim_exit_path.read_text()) if sim_exit_path.exists() else None
    stats, dumps = parse_stats(m5out / "stats.txt")
    stdout_path = out / "program.stdout"
    program_stdout = stdout_path.read_text() if stdout_path.exists() else None
    required = required_counters(opts.roi_switch)

    checks = {
        "finished_within_timeout": not timed_out,
        "not_stalled": not stalled,
        "gem5_process_exit_zero": proc.returncode == 0,
        "simulator_exit_normal": bool(sim_exit) and sim_exit["exit_cause"] == NORMAL_EXIT_CAUSE,
        "guest_exit_code_zero": bool(sim_exit) and sim_exit["exit_code"] == 0,
        "stats_present": bool(stats),
        "required_counters_present": all(k in stats for k in required),
    }
    if opts.roi_switch:
        # One guest dump (the measured region) plus gem5's final dump, and
        # exactly one switch in and one switch out.
        events = [s["event"] for s in (sim_exit or {}).get("switches", [])]
        checks["roi_markers_seen"] = dumps == 2 and events == ["workbegin", "workend"]
    if opts.expected_stdout:
        checks["stdout_matches_expected"] = program_stdout == opts.expected_stdout.read_text()
    missing = [k for k in required if k not in stats]
    failed = [k for k, ok in checks.items() if not ok]

    binary_build_info = opts.binary.with_name(opts.binary.name + ".build.txt")
    build_manifest = opts.binary.parent.parent.parent / "build-manifest.json"
    manifest = {
        "schema": "cs263-run-manifest/v1",
        "run_id": run_id,
        "status": "accepted" if not failed else "rejected",
        "rejection_reasons": failed + ([f"missing counters: {missing}"] if missing else []),
        "started_utc": started,
        "host_wall_seconds": round(wall, 3),
        "repository": git_state(),
        "data_root": str(data),
        "container": {
            "image": opts.image,
            "image_id": image_id,
            "image_manifest": json.loads(image_manifest.stdout) if image_manifest.returncode == 0 else None,
        },
        "command": {"docker": shlex.join(docker_cmd), "gem5_exit_status": proc.returncode,
                    "timeout_seconds": opts.timeout or None},
        "engine": opts.engine,
        "run_spec": json.loads(opts.meta.read_text()) if opts.meta else None,
        "workload": {
            "binary": label_path(opts.binary, data),
            "guest_binary_path": c(opts.binary),
            "guest_mounts": opts.guest_mount,
            "binary_sha256": sha256(opts.binary),
            "binary_build_info": binary_build_info.read_text() if binary_build_info.exists() else None,
            "build_manifest": label_path(build_manifest, data) if build_manifest.exists() else None,
            "build_manifest_sha256": sha256(build_manifest) if build_manifest.exists() else None,
            "arguments": opts.args,
            "environment": opts.env,
            "expected_stdout": label_path(opts.expected_stdout, data) if opts.expected_stdout else None,
        },
        "hardware": {
            "base_spec": label_path(opts.hw, data),
            "base_spec_sha256": sha256(opts.hw),
            "overrides": opts.overrides,
            "resolved_spec": "hardware.resolved.json",
            "effective_config": "m5out/config.ini",
        },
        "measured_region": (
            "between the guest's m5 resetstats and dumpstats ops on the detailed core "
            "(startup and warmup fast-forwarded on AtomicSimpleCPU; first stats dump)"
            if opts.roi_switch else "whole guest process (startup included); no ROI markers"
        ),
        "core_stat_prefix": CORE_PREFIX[opts.roi_switch],
        "stats_dumps": dumps,
        "random_seeds": "none used",
        "sim_exit": sim_exit,
        "checks": checks,
        "key_stats": {k: stats.get(k) for k in required},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"run {run_id}: {manifest['status']}")
    if failed:
        print(f"  failed checks: {failed}")
        if missing:
            print(f"  missing counters: {missing}")
        print(f"  see {out}/gem5.stderr")
    for k in required:
        print(f"  {k} = {stats.get(k)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
