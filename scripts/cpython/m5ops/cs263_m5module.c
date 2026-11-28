/*
 * _cs263_m5: gem5 region-of-interest markers for the CS 263 CPython study.
 *
 * Linked statically into every CPython build (all versions and variants) via
 * Modules/Setup.local in the build tree; the CPython source tree is not
 * modified. See docs/decisions.md (D5) and scripts/cpython/build_variant.sh.
 *
 * Each function executes one gem5 "magic" pseudo-instruction (x86 opcode
 * 0F 04 followed by a 16-bit function number), the same encoding as gem5's
 * util/m5 x86 ABI (util/m5/src/abi/x86/m5op.S, gem5 v26.0.0.0). The function
 * numbers come from gem5 include/gem5/asm/generic/m5ops.h:
 *
 *   M5OP_RESET_STATS 0x40   M5OP_DUMP_STATS 0x41
 *   M5OP_WORK_BEGIN  0x5a   M5OP_WORK_END   0x5b
 *
 * Outside gem5 the opcode is undefined and the process dies with SIGILL, so
 * the functions do nothing unless enable() was called; the benchmark harness
 * calls enable() only when CS263_M5OPS=1 is in the guest environment.
 */
#define PY_SSIZE_T_CLEAN
#include "Python.h"
#include <stdint.h>

#if !defined(__x86_64__)
#error "_cs263_m5 supports only x86-64 guests"
#endif

static int m5_enabled = 0;

/* rdi and rsi carry the two operands, as in gem5's m5op.S. */
#define M5OP(func, a, b)                                                    \
    do {                                                                    \
        uint64_t _a = (uint64_t)(a), _b = (uint64_t)(b);                    \
        __asm__ __volatile__(".byte 0x0f, 0x04\n\t.word " #func             \
                             : "+D"(_a), "+S"(_b) : : "rax", "memory");     \
    } while (0)

static PyObject *
cs263_enable(PyObject *self, PyObject *noargs)
{
    m5_enabled = 1;
    Py_RETURN_NONE;
}

static PyObject *
cs263_enabled(PyObject *self, PyObject *noargs)
{
    return PyBool_FromLong(m5_enabled);
}

static PyObject *
cs263_work_begin(PyObject *self, PyObject *noargs)
{
    if (m5_enabled) {
        M5OP(0x5a, 0, 0);
    }
    Py_RETURN_NONE;
}

static PyObject *
cs263_work_end(PyObject *self, PyObject *noargs)
{
    if (m5_enabled) {
        M5OP(0x5b, 0, 0);
    }
    Py_RETURN_NONE;
}

static PyObject *
cs263_reset_stats(PyObject *self, PyObject *noargs)
{
    if (m5_enabled) {
        M5OP(0x40, 0, 0);
    }
    Py_RETURN_NONE;
}

static PyObject *
cs263_dump_stats(PyObject *self, PyObject *noargs)
{
    if (m5_enabled) {
        M5OP(0x41, 0, 0);
    }
    Py_RETURN_NONE;
}

static PyMethodDef cs263_methods[] = {
    {"enable", cs263_enable, METH_NOARGS, "Allow m5 ops (only inside gem5)."},
    {"enabled", cs263_enabled, METH_NOARGS, "True if enable() was called."},
    {"work_begin", cs263_work_begin, METH_NOARGS, "m5 workbegin (0x5a)."},
    {"work_end", cs263_work_end, METH_NOARGS, "m5 workend (0x5b)."},
    {"reset_stats", cs263_reset_stats, METH_NOARGS, "m5 resetstats (0x40)."},
    {"dump_stats", cs263_dump_stats, METH_NOARGS, "m5 dumpstats (0x41)."},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef cs263_module = {
    PyModuleDef_HEAD_INIT, "_cs263_m5",
    "gem5 m5-op region markers (CS 263); no-ops until enable().", -1,
    cs263_methods,
};

PyMODINIT_FUNC
PyInit__cs263_m5(void)
{
    return PyModule_Create(&cs263_module);
}
