"""Benchmark harness for the CS 263 CPython engine study (decision D5).

    python3.X -S -s -B -P harness.py NAME SIZE WARMUP DETAIL MEASURE

Runs one vendored pyperformance kernel (benchmarks/pyperf/kernels/NAME.py) as
a fixed sequence of identical "iterations" (one upstream benchmark loop body
with input SIZE):

    WARMUP iterations   fast-forwarded (gem5 atomic CPU): JIT warm-up, caches
    m5 workbegin        gem5 switches to the detailed CPU
    DETAIL iterations   detailed warm-up (branch predictor, pipeline)
    m5 resetstats
    MEASURE iterations  the measured region
    m5 dumpstats
    m5 workend          gem5 switches back to the atomic CPU

The m5 ops come from the built-in _cs263_m5 module and execute only when the
guest environment has CS263_M5OPS=1 (outside gem5 they would raise SIGILL).
Nothing else runs between resetstats and dumpstats: no timing, probes or I/O.

stdout: one line with the result of every iteration, compared byte-for-byte
with benchmarks/pyperf/expected/<version>/NAME.txt. It must not depend on the
engine.

stderr: one "ENGINE_REPORT {python literal}" line, written after the measured
region: the interpreter version, runtime JIT state, and JIT evidence. "executors" counts
the tier-2 executors (ENTER_EXECUTOR sites) attached to the kernel's code
objects after the run: in a JIT build these are JIT-compiled traces, so a
nonzero count shows that the kernel's hot loops entered JIT code; in a
default or tail-call build it must be zero.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "kernels"))

import _cs263_m5 as m5  # noqa: E402  (built into every cs263 CPython build)


def make_nbody(mod, size):
    mod.offset_momentum(mod.BODIES[mod.DEFAULT_REFERENCE])

    def it():  # bench_nbody loop body
        e0 = mod.report_energy()
        mod.advance(0.01, size)
        e1 = mod.report_energy()
        return f"{e0!r},{e1!r}"
    return it


def make_spectral_norm(mod, size):
    mod.DEFAULT_N = size

    def it():  # bench_spectral_norm loop body
        u = [1] * mod.DEFAULT_N
        for _ in range(10):
            v = mod.eval_AtA_times_u(u)
            u = mod.eval_AtA_times_u(v)
        vBv = vv = 0
        for ue, ve in zip(u, v):
            vBv += ue * ve
            vv += ve * ve
        return f"{vBv!r},{vv!r}"
    return it


def make_fannkuch(mod, size):
    return lambda: str(mod.fannkuch(size))


def make_nqueens(mod, size):
    return lambda: str(len(list(mod.n_queens(size))))


def make_richards(mod, size):
    # Richards.run loop body with the idle task's count (IdleTaskRec.count,
    # upstream 10000, about 550M instructions per iteration in 3.15) as the
    # input. The upstream holdCount/qpktCount check assumes 10000, so the
    # counts are returned and compared with the expected output instead.
    w = mod.taskWorkArea
    K_DEV, K_WORK, I_DEVA, I_DEVB = mod.K_DEV, mod.K_WORK, mod.I_DEVA, mod.I_DEVB

    def it():
        w.holdCount = 0
        w.qpktCount = 0
        idle = mod.IdleTaskRec()
        idle.count = size
        mod.IdleTask(mod.I_IDLE, 1, 10000, mod.TaskState().running(), idle)
        wkq = mod.Packet(None, 0, K_WORK)
        wkq = mod.Packet(wkq, 0, K_WORK)
        mod.WorkTask(mod.I_WORK, 1000, wkq, mod.TaskState().waitingWithPacket(), mod.WorkerTaskRec())
        wkq = mod.Packet(None, I_DEVA, K_DEV)
        wkq = mod.Packet(wkq, I_DEVA, K_DEV)
        wkq = mod.Packet(wkq, I_DEVA, K_DEV)
        mod.HandlerTask(mod.I_HANDLERA, 2000, wkq, mod.TaskState().waitingWithPacket(), mod.HandlerTaskRec())
        wkq = mod.Packet(None, I_DEVB, K_DEV)
        wkq = mod.Packet(wkq, I_DEVB, K_DEV)
        wkq = mod.Packet(wkq, I_DEVB, K_DEV)
        mod.HandlerTask(mod.I_HANDLERB, 3000, wkq, mod.TaskState().waitingWithPacket(), mod.HandlerTaskRec())
        wkq = None
        mod.DeviceTask(I_DEVA, 4000, wkq, mod.TaskState().waiting(), mod.DeviceTaskRec())
        mod.DeviceTask(I_DEVB, 5000, wkq, mod.TaskState().waiting(), mod.DeviceTaskRec())
        mod.schedule()
        return f"{w.holdCount},{w.qpktCount}"
    return it


def make_deltablue(mod, size):
    def it():  # chain_test and projection_test raise on a wrong answer
        mod.delta_blue(size)
        return "ok"
    return it


def make_raytrace(mod, size):
    def it():  # bench_raytrace loop body, width = height = size
        canvas = mod.Canvas(size, size)
        s = mod.Scene()
        s.addLight(mod.Point(30, 30, 10))
        s.addLight(mod.Point(-10, 100, 30))
        s.lookAt(mod.Point(0, 3, 0))
        s.addObject(mod.Sphere(mod.Point(1, 3, -10), 2),
                    mod.SimpleSurface(baseColour=(1, 1, 0)))
        for y in range(6):
            s.addObject(mod.Sphere(mod.Point(-3 - y * 0.4, 2.3, -5), 0.4),
                        mod.SimpleSurface(baseColour=(y / 6.0, 1 - y / 6.0, 0.5)))
        s.addObject(mod.Halfspace(mod.Point(0, 0, 0), mod.Vector.UP),
                    mod.CheckerboardSurface())
        s.render(canvas)
        return canvas
    return it


def make_go(mod, size):
    mod.GAMES = size

    def it():  # versus_cpu (seeds random itself)
        return str(mod.versus_cpu())
    return it


MAKERS = {name[len("make_"):]: fn for name, fn in globals().items() if name.startswith("make_")}


def render(result):
    """Iteration result -> text. Raytrace canvases are reduced outside the ROI."""
    if isinstance(result, str):
        return result
    data = result.bytes
    return f"canvas{result.width}x{result.height}:" + str(sum((i % 251 + 1) * b for i, b in enumerate(data)))


def code_objects(mod):
    """Every code object defined in the kernel module (functions, methods, nested)."""
    seen, stack = [], []
    for obj in vars(mod).values():
        if getattr(obj, "__module__", None) != mod.__name__:
            continue
        if isinstance(obj, type):
            for attr in vars(obj).values():
                fn = getattr(attr, "__func__", attr)
                if hasattr(fn, "__code__"):
                    stack.append(fn.__code__)
        elif hasattr(obj, "__code__"):
            stack.append(obj.__code__)
    while stack:
        co = stack.pop()
        if any(co is s for s in seen):
            continue
        seen.append(co)
        stack.extend(c for c in co.co_consts if hasattr(c, "co_code"))
    return seen


def executor_count(mod):
    """Instructions replaced by ENTER_EXECUTOR (a tier-2 executor) in the kernel.

    dis hides ENTER_EXECUTOR (it shows the replaced instruction), so read the
    adaptive bytecode at each real instruction offset instead.
    """
    import dis
    op = dis.opmap.get("ENTER_EXECUTOR")
    if op is None:
        return None  # 3.12: no tier-2 executors
    n = 0
    for co in code_objects(mod):
        code = co._co_code_adaptive
        n += sum(1 for ins in dis.get_instructions(co) if code[ins.offset] == op)
    return n


def engine_report(mod, args):
    # Kept cheap: it runs in every simulation (after the measured region).
    # json (which imports re) and sysconfig cost more guest instructions than
    # interpreter startup, so the report is a Python literal (parse it with
    # ast.literal_eval), and build-time engine flags (tail-call, JIT build)
    # come from the build manifest, which each run links by binary SHA-256.
    j = getattr(sys, "_jit", None)
    report = {
        "benchmark": args,
        "version": sys.version,
        "jit_available": bool(j.is_available()) if j else None,
        "jit_enabled": bool(j.is_enabled()) if j else None,
        "python_jit_env": os.environ.get("PYTHON_JIT"),
        "executors": executor_count(mod),
        "m5ops_enabled": m5.enabled(),
        "hash_seed_env": os.environ.get("PYTHONHASHSEED"),
    }
    print("ENGINE_REPORT " + repr(report), file=sys.stderr)


def main():
    name, size, warmup, detail, measure = sys.argv[1], *map(int, sys.argv[2:6])
    if os.environ.get("CS263_M5OPS") == "1":
        m5.enable()
    mod = __import__(name)
    it = MAKERS[name](mod, size)
    results = []
    for _ in range(warmup):
        results.append(it())
    m5.work_begin()
    for _ in range(detail):
        results.append(it())
    m5.reset_stats()
    for _ in range(measure):
        results.append(it())
    m5.dump_stats()
    m5.work_end()
    print(f"{name} size={size} iterations={warmup}+{detail}+{measure} results=" + ";".join(map(render, results)))
    engine_report(mod, [name, size, warmup, detail, measure])


main()
