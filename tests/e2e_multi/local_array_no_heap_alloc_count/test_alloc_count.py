#!/usr/bin/env python3
"""Custom test: a small fixed-size local array must not heap-allocate per call.

R27-4.  A Fortran local with a compile-time extent is stack storage, but the
conversion used to emit an owning ``f2c::arr`` (heap), so a subroutine called
from a hot loop paid a malloc/free pair per call (``tests/perf/
perf_small_local_arr.f`` models the MYSTRAN ``cloop``/``cdcomp`` idiom, ~2.5x).

Two contracts, and the file's reason for being a CUSTOM test rather than an
e2e or a codegen-check:

  1. the generated program agrees with gfortran (the semantic half, also
     covered by ``tests/e2e_single/local_array_no_heap.f``);
  2. a call must NOT malloc the local, measured directly by COUNTING
     allocations with the allocator's own hooks (``--wrap=malloc`` /
     ``--wrap=calloc``).  Counting, not reading the emitted source, is what
     stops a fix that merely relocates the allocation -- a different heap
     container, a lazily-sized member -- from being mistaken for a fix.

The standard e2e classes cannot express (2): the harness passes no per-test
link flags, and the run-and-diff script feeds stdin=DEVNULL and compares only
stdout.  ``--wrap`` is a link-line fact, so the test owns its own build.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROBE = """\
#include <cstdio>
#include <cstdlib>
static long g_alloc = 0;
extern "C" void* __real_malloc(size_t);
extern "C" void* __real_calloc(size_t, size_t);
extern "C" void* __wrap_malloc(size_t n) { ++g_alloc; return __real_malloc(n); }
extern "C" void* __wrap_calloc(size_t a, size_t b) \
{ ++g_alloc; return __real_calloc(a, b); }
extern "C" long f2c_probe_allocs() { return g_alloc; }
namespace f2c { long probe_allocs() { return g_alloc; } }
"""

# An atexit hook reports the count without changing the program's output.
MAIN_PROBE = """\
#include <cstdio>
#include <cstdlib>
namespace f2c { long probe_allocs(); }
namespace { struct R { ~R() { \
std::fprintf(stderr, "ALLOCS=%ld\\n", f2c::probe_allocs()); } } r; }
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fc", default="gfortran")
    ap.add_argument("--test-dir", default=".")
    ap.add_argument("--build-dir", default=".")
    ap.add_argument("--root", default=None)
    args = ap.parse_args()

    test_dir = Path(args.test_dir).resolve()
    root = Path(args.root).resolve() if args.root else \
        test_dir.parents[2]
    fixture = test_dir / "alloc_probe.f90"

    # The reference is built with gfortran regardless of the configured
    # compiler: the semantic half only needs a golden to compare stdout
    # against, and gfortran is the reference the unit test used.
    if shutil.which("gfortran") is None or shutil.which("g++") is None:
        print("SKIP: gfortran and g++ are required")
        return 0

    tmp = Path(tempfile.mkdtemp(prefix="local_arr_alloc_"))
    try:
        ref = tmp / "ref"
        r = _run(["gfortran", "-O2", "-o", str(ref), str(fixture)])
        if r.returncode != 0:
            print(f"FAIL: gfortran rejected the fixture:\n{r.stderr[:1200]}")
            return 1

        out = tmp / "out"
        r = _run([sys.executable, str(root / "scripts_v2" / "run_pipeline.py"),
                  str(fixture), "-o", str(out)])
        cpps = sorted(out.glob("*.cpp"))
        if not cpps:
            print("FAIL: no .cpp emitted:\n" + (r.stdout or "")[-1500:])
            return 1

        src = "\n".join(p.read_text() for p in cpps)
        # The emissary mangles the name (safe_ident), so match case-
        # insensitively rather than pinning a spelling.
        if not re.search(r"cloop", src, re.I):
            print("FAIL: fixture did not emit CLOOP -- the count would be "
                  "vacuous")
            return 1

        # ── the semantic half: generated stdout == gfortran ──
        gen = tmp / "gen"
        r = _run(["g++", "-std=c++17", "-O2", "-I", str(out),
                  "-I", str(out / "runtime")] + [str(p) for p in cpps]
                 + ["-o", str(gen), "-lpthread"])
        if r.returncode != 0:
            print(f"FAIL: generated C++ did not compile:\n{r.stderr[:1500]}")
            return 1
        want = _run([str(ref)], cwd=str(tmp))
        got = _run([str(gen)], cwd=str(tmp))
        if got.returncode != 0:
            print(f"FAIL: generated program crashed:\n{got.stderr[:600]}")
            return 1
        if got.stdout != want.stdout:
            print("FAIL: output differs from gfortran:\n"
                  f"  gfortran  {want.stdout!r}\n  generated {got.stdout!r}")
            return 1

        # ── the cost half: count allocations under --wrap ──
        probe = tmp / "probe.cpp"
        probe.write_text(PROBE)
        main_probe = tmp / "main_probe.cpp"
        main_probe.write_text(MAIN_PROBE)
        gen2 = tmp / "gen_probe"
        r = _run(["g++", "-std=c++17", "-O2", "-I", str(out),
                  "-I", str(out / "runtime"), str(probe), str(main_probe)]
                 + [str(p) for p in cpps]
                 + ["-Wl,--wrap=malloc", "-Wl,--wrap=calloc",
                    "-o", str(gen2), "-lpthread"])
        if r.returncode != 0:
            print(f"SKIP: allocator interposition unavailable:\n{r.stderr[:600]}")
            return 0
        got = _run([str(gen2)], cwd=str(tmp))
        if got.returncode != 0:
            print(f"FAIL: probe program crashed:\n{got.stderr[:600]}")
            return 1
        m = re.search(r"ALLOCS=(\d+)", got.stderr)
        if not m:
            print(f"FAIL: probe produced no count:\n{got.stderr[:600]}")
            return 1
        allocs = int(m.group(1))
        # The loop calls CLOOP 200000 times.  Allow a generous constant of
        # unrelated startup allocations, but nothing proportional to the loop.
        if allocs >= 5000:
            print(f"FAIL: {allocs} allocations for 200000 calls -- the local "
                  "array is still heap-allocated per call (expected a small "
                  "constant)")
            return 1
        print(f"PASS: stdout matches gfortran; {allocs} allocations for "
              "200000 calls")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
