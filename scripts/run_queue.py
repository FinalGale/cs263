#!/usr/bin/env python3
"""Resumable, parallel gem5 run queue for a campaign (baseline or sweep).

    scripts/run_queue.py plan   configs/experiments/<campaign>.json
    scripts/run_queue.py run    configs/experiments/<campaign>.json [--jobs N] [--only SUBSTR ...]
    scripts/run_queue.py status configs/experiments/<campaign>.json

A campaign crosses hardware points x engines x benchmarks x layout repeats:

  hardware   base spec plus a list of points, each a list of --set overrides
             (one parameter at a time; the baseline point has none); a point
             may restrict itself to some engines with "engines"
  engines    every engine configuration of every CPython version built from
             configs/cpython/build.json, optionally filtered by "versions" and
             "engines"
  benchmarks benchmarks/pyperf/suite.json (size and iteration counts), with
             expected stdout from benchmarks/pyperf/expected/<version>/
  repeats    layout perturbations: the guest environment gets CS263_PAD set to
             a string of the given length, which shifts the initial stack.
             gem5 is deterministic, so identical repeats would be identical;
             this measures sensitivity to memory layout instead.

Each run is scripts/run_gem5.py writing $CS263_DATA/results/raw/<campaign>/<key>/.
A run directory with a manifest.json is finished (accepted or rejected) and is
never rerun unless --retry-rejected; a directory without one was interrupted
and is moved to <campaign>/.interrupted/ before the run starts again. Several
queue processes may run one campaign at once: each run is claimed atomically
(<campaign>/.claims/<key> holds the owner's PID; a dead owner's claim is
stale and is taken over). Rejected
runs stay in place as findings. "plan" writes the run list to
$CS263_DATA/results/raw/<campaign>/queue.json; "run" plans first.
"""

import argparse
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GUEST_PYTHON = "/opt/cs263-python"  # every interpreter runs from this path
GUEST_HARNESS = "/work/benchmarks/pyperf/harness.py"
ENGINE_RUNTIME = {  # engine config -> (build variant, PYTHON_JIT)
    "default": ("default", "0"),
    "tailcall": ("tailcall", "0"),
    "jit-off": ("jit", "0"),
    "jit-on": ("jit", "1"),
    # Labelled control (configs/cpython/build.json "controls"): only in
    # campaigns that list it under "controls".
    "default-clang19": ("default-clang19", "0"),
    "default-fa32": ("default-fa32", "0"),
    "default-fa64": ("default-fa64", "0"),
    "tailcall-fa32": ("tailcall-fa32", "0"),
    "tailcall-fa64": ("tailcall-fa64", "0"),
    "jit-fa32-off": ("jit-fa32", "0"),
    "jit-fa32-on": ("jit-fa32", "1"),
    "jit-fa64-off": ("jit-fa64", "0"),
    "jit-fa64-on": ("jit-fa64", "1"),
    "jit-fa128-off": ("jit-fa128", "0"),
    "jit-fa128-on": ("jit-fa128", "1"),
    "default-switch": ("default-switch", "0"),
    "default-pgo": ("default-pgo", "0"),
    "tailcall-pgo": ("tailcall-pgo", "0"),
    "jit-pgo-off": ("jit-pgo", "0"),
    "jit-pgo-on": ("jit-pgo", "1"),
    "default-lld": ("default-lld", "0"),
    "default-shuf1": ("default-shuf1", "0"),
    "default-shuf2": ("default-shuf2", "0"),
    "default-shuf3": ("default-shuf3", "0"),
    "tailcall-lld": ("tailcall-lld", "0"),
    "tailcall-shuf1": ("tailcall-shuf1", "0"),
    "tailcall-shuf2": ("tailcall-shuf2", "0"),
    "tailcall-shuf3": ("tailcall-shuf3", "0"),
    "default-nofp": ("default-nofp", "0"),
    "tailcall-nofp": ("tailcall-nofp", "0"),
}
# Random function orders, seeds 4-10 (D33; seeds 1-3 are listed above): l10-layout-shuffle-seeds-v1 only.
ENGINE_RUNTIME.update({f"{_e}-shuf{_n}": (f"{_e}-shuf{_n}", "0") for _e in ("default", "tailcall") for _n in range(4, 11)})
VARIANT_ENGINES = {"default": ["default"], "tailcall": ["tailcall"], "jit": ["jit-off", "jit-on"]}


def data_root():
    root = os.environ.get("CS263_DATA")
    if not root:
        return REPO
    if not os.path.isabs(root):
        raise SystemExit(f"CS263_DATA must be absolute, got {root!r}")
    return Path(root).resolve()


def load(path):
    return json.loads(Path(path).read_text())


def engines(build_cfg, camp):
    out = []
    for ver, vspec in build_cfg["versions"].items():
        if camp.get("versions") and ver not in camp["versions"]:
            continue
        for variant in ([] if camp.get("controls_only") else vspec["variants"]):
            for eng in VARIANT_ENGINES[variant]:
                if camp.get("engines") and eng not in camp["engines"]:
                    continue
                out.append((ver, eng))
        for ctrl in camp.get("controls", []):
            if ver in build_cfg["controls"][ctrl]["versions"]:
                # a control may run under several engine configs (the JIT builds: off and on)
                for eng in build_cfg["controls"][ctrl].get("engine_names", [ctrl]):
                    out.append((ver, eng))
    return out


def plan(camp_path):
    camp = load(camp_path)
    build_cfg = load(REPO / "configs/cpython/build.json")
    suite = load(REPO / camp.get("suite", "benchmarks/pyperf/suite.json"))
    data = data_root()
    benches = camp.get("benchmarks") or list(suite["benchmarks"])
    runs = []
    for point in camp["points"]:
        for ver, eng in engines(build_cfg, camp):
            if point.get("engines") and eng not in point["engines"]:
                continue  # e.g. a control-only baseline point
            variant, jit = ENGINE_RUNTIME[eng]
            install = data / "build/cpython" / ver / variant / "install"
            for bench in benches:
                b = suite["benchmarks"][bench]
                for rep in camp.get("repeats", [{"id": "r0", "pad": 0}]):
                    key = f"{point['id']}__{ver}-{eng}__{bench}__{rep['id']}"
                    env = ["PYTHONHASHSEED=0", f"PYTHON_JIT={jit}", "CS263_M5OPS=1",
                           "CS263_PAD=" + "x" * rep["pad"]]
                    runs.append({
                        "key": key, "campaign": camp["name"], "point": point["id"],
                        "parameter": point.get("parameter"), "value": point.get("value"),
                        "overrides": point.get("set", []), "version": ver, "engine": eng,
                        "variant": variant, "benchmark": bench, "repeat": rep["id"], "pad": rep["pad"],
                        "hw": point.get("hardware", camp["hardware"]), "install": str(install),
                        "binary": str(install / "bin" / f"python{ver}"),
                        "expected": f"{suite.get('expected_dir', 'benchmarks/pyperf/expected')}/{ver}/{bench}.txt",
                        "env": env,
                        "args": ["-S", "-s", "-B", "-P", "/work/" + suite.get("harness", "benchmarks/pyperf/harness.py"), bench, str(b["size"]),
                                 str(b["warmup"]), str(b["detail"]), str(b["measure"])],
                    })
    out = data / "results/raw" / camp["name"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "queue.json").write_text(json.dumps({"campaign": camp, "campaign_file": str(camp_path),
                                                "runs": runs}, indent=1) + "\n")
    return camp, runs, out


def claim_owner(out, run):
    """PID of the live queue process that claimed this run, or None."""
    c = out / ".claims" / run["key"]
    try:
        pid = int(c.read_text().split()[0])
    except (FileNotFoundError, ValueError, IndexError):
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass
    return pid


def claim(out, run):
    """Atomically claim a run for this process (several queue processes may
    work on one campaign). Returns False if a live process owns it."""
    c = out / ".claims" / run["key"]
    c.parent.mkdir(exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(c, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if claim_owner(out, run) is not None:
                return False
            c.unlink(missing_ok=True)  # stale claim of a dead process
            continue
        os.write(fd, f"{os.getpid()}\n".encode())
        os.close(fd)
        return True
    return False


def state(out, run):
    d = out / run["key"]
    m = d / "manifest.json"
    if m.exists():
        return json.loads(m.read_text())["status"]
    if claim_owner(out, run) is not None:
        return "running"
    return "interrupted" if d.exists() else "pending"


def execute(out, run, image, timeout, progress_ticks, retry_rejected=False, stall_seconds=1800):
    d = out / run["key"]
    if not claim(out, run):
        return run["key"], "skipped (claimed by another queue process)"
    try:
        st = state(out, run)
        if st == "accepted" or (st == "rejected" and not retry_rejected):
            return run["key"], f"skipped ({st} meanwhile)"
        return _execute(out, run, image, timeout, progress_ticks, st, stall_seconds)
    finally:
        (out / ".claims" / run["key"]).unlink(missing_ok=True)


def _execute(out, run, image, timeout, progress_ticks, st, stall_seconds=1800):
    d = out / run["key"]
    if st == "rejected":  # keep the rejected attempt as a record
        dest = out / ".attempts" / f"{run['key']}-{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}"
        dest.parent.mkdir(exist_ok=True)
        shutil.move(str(d), str(dest))
    if d.exists():  # interrupted earlier: keep the partial output as a record
        dest = out / ".interrupted" / f"{run['key']}-{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}"
        dest.parent.mkdir(exist_ok=True)
        shutil.move(str(d), str(dest))
    meta = {k: run[k] for k in ("campaign", "point", "parameter", "value", "version", "engine", "variant",
                                "benchmark", "repeat", "pad")}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(meta, f)
    cmd = [sys.executable, str(REPO / "scripts/run_gem5.py"), "--label", run["key"],
           "--out-dir", str(d), "--roi-switch", "--meta", f.name, "--image", image,
           "--timeout", str(timeout), "--progress-ticks", str(progress_ticks), "--stall-seconds", str(stall_seconds),
           "--hw", str(REPO / run["hw"]), "--engine", f"cpython-{run['version']}-{run['engine']}",
           "--binary", run["binary"], "--guest-mount", f"{run['install']}={GUEST_PYTHON}",
           "--expected-stdout", str(REPO / run["expected"])]
    for o in run["overrides"]:
        cmd += ["--set", o]
    for e in run["env"]:
        cmd += ["--env", e]
    cmd += ["--", *run["args"]]
    p = subprocess.run(cmd, capture_output=True, text=True)
    os.unlink(f.name)
    if not (d / "manifest.json").exists():
        # run_gem5.py itself failed before writing a manifest: record why.
        d.mkdir(parents=True, exist_ok=True)
        (d / "queue-error.txt").write_text(p.stdout + "\n" + p.stderr)
        (d / "manifest.json").write_text(json.dumps({
            "schema": "cs263-run-manifest/v1", "run_id": run["key"], "status": "rejected",
            "rejection_reasons": ["run_gem5.py failed before writing a manifest; see queue-error.txt"],
            "run_spec": meta, "checks": {}}, indent=2) + "\n")
    return run["key"], state(out, run)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["plan", "run", "status"])
    ap.add_argument("campaign", type=Path)
    ap.add_argument("--jobs", type=int, default=12)
    ap.add_argument("--only", action="append", default=[], help="run only keys containing every SUBSTR")
    ap.add_argument("--retry-rejected", action="store_true")
    ap.add_argument("--image", default="cs263-gem5:v26.0.0.0-x86-opt")
    ap.add_argument("--timeout", type=int, default=3 * 3600, help="host seconds per run before it is killed and rejected")
    ap.add_argument("--stall-seconds", type=int, default=1800,
                    help="kill a run whose retired-instruction heartbeat does not change for this many host seconds (0 = off); it is then rejected as stalled")
    ap.add_argument("--progress-ticks", type=int, default=10_000_000_000,
                    help="heartbeat interval in simulated ticks (10 ms); progress is in each run's gem5.stdout")
    opts = ap.parse_args()
    camp, runs, out = plan(opts.campaign)
    if opts.action == "run":
        canon = json.loads((REPO / "configs/canonical-workload.json").read_text())
        for rel, want in canon["files"].items():
            got = hashlib.sha256((REPO / rel).read_bytes()).hexdigest()
            if got != want:
                raise SystemExit(f"canonical workload gate: {rel} differs from configs/canonical-workload.json (D30); refusing to run {camp['name']}")
    states = {r["key"]: state(out, r) for r in runs}
    counts = {}
    for s in states.values():
        counts[s] = counts.get(s, 0) + 1
    print(f"{camp['name']}: {len(runs)} runs: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if opts.action != "run":
        if opts.action == "status":
            for r in runs:
                if states[r["key"]] not in ("accepted", "pending"):
                    print(f"  {states[r['key']]:11s} {r['key']}")
        return 0
    todo = [r for r in runs if states[r["key"]] in ("pending", "interrupted")
            or (opts.retry_rejected and states[r["key"]] == "rejected")]
    todo = [r for r in todo if all(s in r["key"] for s in opts.only)]
    # A rejected run whose directory holds NO_RETRY is a confirmed deterministic failure: do not rerun it.
    todo = [r for r in todo if not (states[r["key"]] == "rejected" and (out / r["key"] / "NO_RETRY").exists())]
    print(f"running {len(todo)} with {opts.jobs} parallel gem5 processes", flush=True)
    done = 0
    with cf.ThreadPoolExecutor(opts.jobs) as pool:
        for fut in cf.as_completed([pool.submit(execute, out, r, opts.image, opts.timeout, opts.progress_ticks, opts.retry_rejected, opts.stall_seconds) for r in todo]):
            key, st = fut.result()
            done += 1
            print(f"[{done}/{len(todo)}] {st:9s} {key}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
