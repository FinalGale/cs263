# Vendored by benchmarks/pyperf/vendor.py from pyperformance 1.14.0
# (pyperformance-1.14.0/pyperformance/data-files/benchmarks/bm_coroutines/run_benchmark.py, sha256 9358a7d967ed16859b5a163a4e416d897d6f104b3603c56ad77903791211fc7f).
# Changes: removed 'import pyperf' and the __main__ block. MIT license.
"""
Benchmark for recursive coroutines.

Author: Kumar Aditya
"""



async def fibonacci(n: int) -> int:
    if n <= 1:
        return n
    return await fibonacci(n - 1) + await fibonacci(n - 2)


def bench_coroutines(loops: int) -> float:
    range_it = range(loops)
    t0 = pyperf.perf_counter()
    for _ in range_it:
        coro = fibonacci(25)
        try:
            while True:
                coro.send(None)
        except StopIteration:
            pass
    return pyperf.perf_counter() - t0
