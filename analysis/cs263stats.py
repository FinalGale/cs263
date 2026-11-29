"""Load campaign runs (cs263-run-manifest/v1) into rows of raw counters and metrics.

Inputs are only what scripts/run_gem5.py saved per run: manifest.json,
m5out/stats.txt (first dump = the measured region for --roi-switch runs),
and program.stderr (the harness's ENGINE_REPORT line). Nothing is inferred:
a missing counter is None, never 0.

Counter meanings (gem5 v26.0.0.0, O3 core, BPredUnit stats):
  insts              simInsts in the measured region
  cycles             <core>.numCycles
  committed_<T>      branchPred.committed_0::<T>   committed branches of type T
  mispred_<T>        branchPred.mispredicted_0::<T> committed branches of type T
                     that were mispredicted (direction or target)
  T in DirectCond, DirectUncond, CallDirect, CallIndirect, IndirectCond,
       IndirectUncond, Return
  cond_incorrect     branchPred.condIncorrect (conditional mispredictions
                     detected at execute, includes squashed wrong-path ones)
  indirect_mispred   branchPred.indirectMispredicted
  btb_lookups/hits   branchPred.BTBLookups / BTBHits
  l1i/l1d/l2 misses, accesses   <cache>.overallMisses::total / overallAccesses::total

Derived:
  ipc                insts / cycles
  direct_mpki        (mispred DirectCond + DirectUncond + CallDirect) per 1000 insts
  indirect_mpki      (mispred IndirectCond + IndirectUncond + CallIndirect) per 1000 insts
  return_mpki        mispred Return per 1000 insts
  l1i/l1d/l2_mpki    misses per 1000 insts
MPKI compares one engine across hardware; across engines the instruction
counts differ for the same Python work, so absolute counts per region (also
in each row) are the fair comparison (research report 3.3).
"""

import ast
import json
import re
from pathlib import Path

BRANCH_TYPES = ["DirectCond", "DirectUncond", "CallDirect", "CallIndirect", "IndirectCond", "IndirectUncond", "Return"]
DIRECT = ["DirectCond", "DirectUncond", "CallDirect"]
INDIRECT = ["IndirectCond", "IndirectUncond", "CallIndirect"]
CACHES = {"l1i": "l1i-cache-0", "l1d": "l1d-cache-0", "l2": "l2-cache-0"}


def parse_first_dump(path):
    stats, dumps = {}, 0
    if not path.exists():
        return stats
    for line in path.read_text().splitlines():
        if line.startswith("---------- Begin Simulation Statistics"):
            dumps += 1
            if dumps > 1:
                break
            continue
        m = re.match(r"^(\S+)\s+(\S+)", line)
        if m and dumps == 1:
            stats.setdefault(m.group(1), m.group(2))
    return stats


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def engine_report(run_dir):
    p = run_dir / "program.stderr"
    if not p.exists():
        return None
    for line in p.read_text().splitlines():
        if line.startswith("ENGINE_REPORT "):
            return ast.literal_eval(line[len("ENGINE_REPORT "):])
    return None


def load(run_dir):
    run_dir = Path(run_dir)
    m = json.loads((run_dir / "manifest.json").read_text())
    spec = m.get("run_spec") or {}
    row = {
        "dir": str(run_dir),
        "run_id": m["run_id"],
        "status": m["status"],
        "rejection_reasons": m.get("rejection_reasons", []),
        "engine": m.get("engine"),
        "host_wall_seconds": m.get("host_wall_seconds"),
        **{k: spec.get(k) for k in ("campaign", "point", "parameter", "value", "version", "engine",
                                     "variant", "benchmark", "repeat", "pad")},
    }
    row["engine_id"] = m.get("engine")
    row["engine"] = spec.get("engine")
    if m["status"] != "accepted" or "core_stat_prefix" not in m:
        return row
    st = parse_first_dump(run_dir / "m5out" / "stats.txt")
    c = m["core_stat_prefix"]
    bp = c + "branchPred."
    row["insts"] = num(st.get("simInsts"))
    row["cycles"] = num(st.get(c + "numCycles"))
    row["sim_seconds"] = num(st.get("simSeconds"))
    for t in BRANCH_TYPES:
        row[f"committed_{t}"] = num(st.get(f"{bp}committed_0::{t}"))
        row[f"mispred_{t}"] = num(st.get(f"{bp}mispredicted_0::{t}"))
    row["cond_incorrect"] = num(st.get(bp + "condIncorrect"))
    row["cond_predicted"] = num(st.get(bp + "condPredicted"))
    row["cond_predicted_taken"] = num(st.get(bp + "condPredictedTaken"))
    row["indirect_mispred"] = num(st.get(bp + "indirectMispredicted"))
    # mispredictDueToBTBMiss_0::total also counts every indirect misprediction here (indirect
    # jumps are not installed in the BTB when an indirect predictor exists), so BTB-miss
    # mispredictions are the direct components only (research report R51).
    row["btb_miss_mispred_total"] = num(st.get(bp + "mispredictDueToBTBMiss_0::total"))
    _btb = [num(st.get(bp + f"mispredictDueToBTBMiss_0::{t}")) for t in ("DirectCond", "DirectUncond", "CallDirect")]
    row["btb_miss_mispred"] = None if any(v is None for v in _btb) else sum(_btb)
    row["memorder_violations"] = num(st.get(c + "iew.memOrderViolationEvents"))
    # rename stalls by cause (events); gem5 omits a counter that stayed zero, so a missing one is 0 when other rename counters exist
    _has_rename = (c + "rename.ROBFullEvents") in st
    for _k, _n in (("lq_full", "LQFullEvents"), ("iq_full", "IQFullEvents"), ("sq_full", "SQFullEvents"), ("rob_full", "ROBFullEvents")):
        _v = num(st.get(c + "rename." + _n))
        row[_k + "_events"] = _v if _v is not None else (0.0 if _has_rename else None)
    row["btb_lookups"] = num(st.get(bp + "BTBLookups"))
    row["btb_hits"] = num(st.get(bp + "BTBHits"))
    for k, name in CACHES.items():
        row[f"{k}_misses"] = num(st.get(f"board.cache_hierarchy.{name}.overallMisses::total"))
        row[f"{k}_accesses"] = num(st.get(f"board.cache_hierarchy.{name}.overallAccesses::total"))
    ins = row["insts"]

    def per_k(x):
        return None if x is None or not ins else 1000.0 * x / ins

    def total(keys):
        vals = [row[f"mispred_{t}"] for t in keys]
        return None if any(v is None for v in vals) else sum(vals)

    row["ipc"] = ins / row["cycles"] if ins and row["cycles"] else None
    row["mispred_direct"] = total(DIRECT)
    row["mispred_indirect"] = total(INDIRECT)
    row["direct_mpki"] = per_k(row["mispred_direct"])
    row["indirect_mpki"] = per_k(row["mispred_indirect"])
    row["return_mpki"] = per_k(row["mispred_Return"])
    row["btb_mpki"] = per_k(row["btb_miss_mispred"])
    row["memorder_mpki"] = per_k(row["memorder_violations"])
    for _k in ("lq_full", "iq_full", "sq_full", "rob_full"):
        row[_k + "_mpki"] = per_k(row[_k + "_events"])
    for k in CACHES:
        row[f"{k}_mpki"] = per_k(row[f"{k}_misses"])
    row["engine_report"] = engine_report(run_dir)
    return row


def load_campaign(raw_root, campaign):
    """Every run directory of a campaign (excluding .interrupted/.attempts)."""
    base = Path(raw_root) / campaign
    rows = []
    for d in sorted(base.iterdir()):
        if d.is_dir() and not d.name.startswith(".") and (d / "manifest.json").exists():
            rows.append(load(d))
    return rows
