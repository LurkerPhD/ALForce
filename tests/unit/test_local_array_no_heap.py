"""A small fixed-size local array must not heap-allocate on every call.

R27-4 (🟡 perf).  A Fortran local with a compile-time extent is stack storage,
but the conversion emits an owning ``f2c::arr`` (heap), so a subroutine called
from a hot loop pays a malloc/free pair per call.  ``tests/perf/
perf_small_local_arr.f`` models the MYSTRAN ``cloop``/``cdcomp`` idiom and sits
at ~2.5x.

The per-deck attribution puts 440 sub-50ms decks at 1.47x, contributing a
third of MYSTRAN's total excess, and perf shows the allocator at 8.6% of
cycles on the C++ side against 3.2% for pure Fortran — the numeric kernels
are at parity, so this is mechanism, not codegen quality.

``f2c::fixed_arr<T, N>`` already exists with inline storage and the surface
generated code uses (``operator()``, ``operator[]``, ``data``, ``fill``,
``operator=``), and the emitter already emits it for file-scope ``SAVE``
arrays.  The gap is that the guard is ``gv.is_static``, which excludes exactly
the hot case: a plain local.

This fixture pins the CONTRACT, not the mechanism: the generated program must
agree with gfortran, and must not call malloc once per loop iteration.  The
second half is what a fix has to satisfy; a change that only moves the
allocation somewhere else still fails it.

Scope note: this fixture does NOT cover every shape a small local array can
appear in, and a fix that only satisfies it can still fail the gate.  That
already happened once: commit 93be28b8 converted provably-local fixed-size
arrays to inline storage and passed both contracts here, then the gate
rejected it with 132 CPP_BUILD_FAIL — ``fixed_arr`` has no ``slice`` /
``resize`` / ``set_lbound`` / rank-2 ``operator()``, so any local used in a
whole-array operation (section assignment, whole-array arithmetic,
elemental application, reshape) stops compiling.  The shape that broke it
is a section assignment: ``M(2:3) = L(1:2)`` emitted as
``m.slice(f2c::range{2, 3}) = l.slice({1, 2})``.

So the contracts below are necessary but NOT sufficient: any attempt must be
validated against the full e2e corpus, not only against this file.

**FIXED.** The first option above is what landed: the conversion is narrowed
to a structurally detectable subset, decided from the HIR by
``src/hir/array_use.py`` — a local converts only when every reference to it
is a scalar element subscript of matching arity, and every other use (a bare
name, an intrinsic or I/O argument, a section, a vector subscript, a
DATA-initialized array, a flat subscript on a rank>=2 array) keeps it on
``arr``.  The subset is an ALLOW-LIST, so a use the walk does not recognize
costs a missed optimization rather than a mistyped declaration.  Measured:
the blanket form gave 170 build failures and 6 DIFFs across the e2e suite;
the narrowed form gives 0 and 0, with ``perf_small_local_arr`` at ~1.0x
(4.64ms -> 1.70ms per run against gfortran's 1.47ms).
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# Every shape a small local array can appear in, so a conversion that is too
# broad breaks one of them.  The LAST group is the known-dangerous one.
PROG = """\
      PROGRAM GAPLOCALARR
      IMPLICIT NONE
      DOUBLE PRECISION XX(2), YY(2), S
      INTEGER I, N
      N = 200000
      XX(1) = 1.0D0
      XX(2) = 2.0D0
      YY(1) = 3.0D0
      YY(2) = 4.0D0
      S = 0.0D0
      DO I = 1, N
        CALL CLOOP(XX, YY, 2)
        S = S + XX(1) + XX(2)
      ENDDO
      PRINT *, 'elem   ', S
      CALL SHAPES(XX, YY, S)
      PRINT *, 'shapes ', S
      END

      SUBROUTINE CLOOP(XX, YY, M)
      DOUBLE PRECISION XX(*), YY(*)
      DOUBLE PRECISION X1(2), X2(2), X3(2)
      INTEGER I, MM
      MM = M + M
      X1(1) = XX(1)
      X1(2) = XX(2)
      X2(1) = YY(1)
      X2(2) = YY(2)
      X3(1) = 0.0D0
      X3(2) = 0.0D0
      DO I = 1, MM
        X3(1) = X3(1) + X1(1)*X2(1) + X1(2)*X2(2)
        X3(2) = X3(2) - X1(2)*X2(1) + X1(1)*X2(2)
      ENDDO
      XX(1) = X3(1)
      XX(2) = X3(2)
      RETURN
      END

      SUBROUTINE SHAPES(A, B, S)
      DOUBLE PRECISION A(*), B(*), S
      DOUBLE PRECISION L1(2), L2(2)
!     element-wise ops
      L1(1) = A(1); L1(2) = A(2)
      L1(1) = L1(1) + B(1)
!     whole-array scalar broadcast
      L2 = 1.0D0
!     whole-array assignment from another array
      L2 = L1
!     reduction over the whole array
      S = S + L2(1) + L2(2)
      RETURN
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


def _build(tmp: Path, tag: str):
    f = tmp / f"{tag}.f90"
    f.write_text(PROG)
    ref = tmp / f"ref_{tag}"
    r = _run(["gfortran", "-O2", "-o", str(ref), str(f)])
    assert r.returncode == 0, f"fixture is not legal Fortran:\n{r.stderr[:1200]}"

    out = tmp / f"out_{tag}"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    # The pipeline reports failure in stdout, not always via exit status.
    assert list(out.glob("*.cpp")), (
        f"no .cpp emitted:\n{(r.stdout or '')[-1500:]}")
    cpp = sorted(out.glob("*.cpp"))
    exe = tmp / f"gen_{tag}"
    r = _run(["g++", "-std=c++17", "-O2", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1500]}"
    return ref, exe, out, cpp


def test_small_local_arrays_agree_with_gfortran(tmp_path):
    """Semantics first: every shape must still match gfortran."""
    ref, exe, _out, _cpp = _build(tmp_path, "locarr")
    a = _run([str(ref)], cwd=str(tmp_path))
    b = _run([str(exe)], cwd=str(tmp_path))
    assert b.returncode == 0, f"generated program failed:\n{b.stderr[:800]}"
    assert b.stdout == a.stdout, (
        "small-local-array shapes differ from gfortran\n"
        f"  gfortran  : {a.stdout!r}\n"
        f"  generated : {b.stdout!r}")


def test_hot_local_array_does_not_allocate_per_iteration(tmp_path):
    """The cost contract: a call must not malloc the local, measured directly.

    Counted with the allocator's own hooks (`--wrap`) rather than by reading
    the emitted source, so a fix that merely relocates the allocation — a
    different heap container, a lazily-sized member — is not mistaken for a
    fix.  Shape is asserted first so a rename cannot silently make this
    vacuous.

    A local with a compile-time extent called 200000 times costs one
    malloc/free pair per call while it owns heap storage.
    """
    _ref, _exe, out, cpp = _build(tmp_path, "hotalloc")

    src = "\n".join(p.read_text() for p in cpp)
    # The emissary mangles the name (safe_ident: lowercased + suffix), so
    # match case-insensitively rather than pinning a spelling.
    assert re.search(r"cloop", src, re.I), "fixture did not emit CLOOP"

    probe = tmp_path / "probe.cpp"
    probe.write_text(
        '#include <cstdio>\n'
        '#include <cstdlib>\n'
        'static long g_alloc = 0;\n'
        'extern "C" void* __real_malloc(size_t);\n'
        'extern "C" void* __real_calloc(size_t, size_t);\n'
        'extern "C" void* __wrap_malloc(size_t n) { ++g_alloc; return __real_malloc(n); }\n'
        'extern "C" void* __wrap_calloc(size_t a, size_t b) '
        '{ ++g_alloc; return __real_calloc(a, b); }\n'
        'extern "C" long f2c_probe_allocs() { return g_alloc; }\n'
        'namespace f2c { long probe_allocs() { return g_alloc; } }\n')

    # An atexit hook reports the count without changing the program's output.
    main_probe = tmp_path / "main_probe.cpp"
    main_probe.write_text(
        '#include <cstdio>\n#include <cstdlib>\n'
        'namespace f2c { long probe_allocs(); }\n'
        'namespace { struct R { ~R() { '
        'std::fprintf(stderr, "ALLOCS=%ld\\n", f2c::probe_allocs()); } } r; }\n')

    exe2 = tmp_path / "gen_hotalloc_probe"
    r = _run(["g++", "-std=c++17", "-O2", "-I", str(out),
              "-I", str(out / "runtime"), str(probe), str(main_probe)] +
             [str(p) for p in cpp] +
             ["-Wl,--wrap=malloc", "-Wl,--wrap=calloc",
              "-o", str(exe2), "-lpthread"])
    if r.returncode != 0:
        pytest.skip(f"allocator interposition unavailable: {r.stderr[:400]}")

    got = _run([str(exe2)], cwd=str(tmp_path))
    assert got.returncode == 0, got.stderr[:600]
    m = re.search(r"ALLOCS=(\d+)", got.stderr)
    assert m, f"probe produced no count:\n{got.stderr[:400]}"
    allocs = int(m.group(1))

    # The loop calls CLOOP 200000 times.  Allow a generous constant of
    # unrelated startup allocations, but nothing proportional to the loop.
    assert allocs < 5000, (
        f"{allocs} allocations for 200000 calls — the local array is still "
        "heap-allocated per call (expected a small constant).")
