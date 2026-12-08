"""Minimal reproduction for exponential PreprocessorChoice emit blowup.

Provenance:
- Corpus: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_kinds_module.F90
  and benchmark/026-bspline-fortran/bspline-fortran/src/bspline_oo_module.f90
  (``size_6d``, L647-651).
- Evidence log: build_bspline_fortran/f2c_log/emit_oom_evidence.log.
- Culprit commit: d6d0ba0d5 (``fix: gap_cond_kind_component_section_descriptor``).

Mechanism:
Commit d6d0ba0d5 updated ``_solve_expr.py`` so ``MemberAccess`` (``me%comp``)
records all satisfiable guarded ``TypeExpr`` cases in ``expr_guarded_type``.
When a component's kind parameter (``ip`` / ``wp``) has multiple ``#ifdef``
branches (including narrow ``int8``/``int16`` widths), ``_maybe_narrow_int_result``
wraps the same ``CppExpression`` object ``expr`` into every arm of a
``CppIifeExpr`` containing a ``CppPreprocessorChoice`` on each integer binary
op. Chaining ``k`` ops builds a shared DAG in Python that ``EmitPass``
(``emit_translation_unit`` -> ``_emit_preprocessor_choice`` -> ``_emit_return``
-> ``CppIifeExpr.render``) traverses as a tree in ``O(B^k)`` time and memory.
For ``size(me%w, ..., kind=ip)``, the 4 ``wp`` branches of ``me%w`` cross with
the 5 ``ip`` branches, raising the branching factor from 5 to 20.
"""

from __future__ import annotations

import signal
import time
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

TIMEOUT_SECONDS = 5
ARITH_MAX_CPP_BYTES = 64_000
ARITH_MAX_IF_DIRECTIVES = 200
SIZE_PROD_MAX_CPP_BYTES = 100_000
SIZE_PROD_MAX_IF_DIRECTIVES = 500


def _transpile_with_timeout(
    tmp_path: Path,
    stem: str,
    source: str,
    timeout_s: int = TIMEOUT_SECONDS,
) -> tuple[str, float]:
    src = tmp_path / f"{stem}.F90"
    src.write_text(source, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })

    def _watchdog(_signum: int, _frame: object) -> None:
        raise AssertionError(
            f"emit timed out after {timeout_s}s — exponential PreprocessorChoice blowup"
        )

    prev_handler = signal.signal(signal.SIGALRM, _watchdog)
    signal.alarm(timeout_s)
    t0 = time.monotonic()
    try:
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)
    elapsed = time.monotonic() - t0
    assert res.ok, res.diagnostics.errors()
    assert str(src) in ctx._emitted
    return ctx._emitted[str(src)]["cpp"], elapsed


def test_cond_kind_component_arith_chain_no_emit_blowup(tmp_path: Path) -> None:
    """Chaining binary ops on a conditional-kind component must not blow up emit."""
    src = """\
module m_kinds
  use, intrinsic :: iso_fortran_env
  implicit none
#ifdef INT8
  integer, parameter :: ip = int8
#elif INT16
  integer, parameter :: ip = int16
#elif INT32
  integer, parameter :: ip = int32
#elif INT64
  integer, parameter :: ip = int64
#else
  integer, parameter :: ip = int32
#endif
end module m_kinds

module m_arith
  use m_kinds
  implicit none
  type :: t
    integer(ip) :: a = 1_ip
  end type t
contains
  pure function sum_comp(me) result(s)
    type(t), intent(in) :: me
    integer(ip) :: s
    s = me%a + me%a + me%a + me%a + me%a + me%a + me%a
  end function sum_comp
end module m_arith
"""
    cpp, elapsed = _transpile_with_timeout(tmp_path, "cond_kind_arith", src)
    n_if = cpp.count("#if")
    assert elapsed < TIMEOUT_SECONDS, (
        f"emit took {elapsed:.3f}s (limit {TIMEOUT_SECONDS}s)"
    )
    assert len(cpp) <= ARITH_MAX_CPP_BYTES, (
        f"emitted C++ blew up to {len(cpp)} bytes (limit {ARITH_MAX_CPP_BYTES}, "
        f"#if={n_if}, dt={elapsed:.3f}s)"
    )
    assert n_if <= ARITH_MAX_IF_DIRECTIVES, (
        f"emitted C++ has {n_if} #if directives (limit {ARITH_MAX_IF_DIRECTIVES}, "
        f"bytes={len(cpp)}, dt={elapsed:.3f}s)"
    )


def test_cond_kind_size_product_no_emit_blowup(tmp_path: Path) -> None:
    """Multiplying size(me%w, ..., kind=ip) across wp x ip branches must not blow up emit."""
    src = """\
module m_kinds
  use, intrinsic :: iso_fortran_env
  implicit none
#ifdef REAL32
  integer, parameter :: wp = real32
#elif REAL64
  integer, parameter :: wp = real64
#elif REAL128
  integer, parameter :: wp = real128
#else
  integer, parameter :: wp = real64
#endif
#ifdef INT8
  integer, parameter :: ip = int8
#elif INT16
  integer, parameter :: ip = int16
#elif INT32
  integer, parameter :: ip = int32
#elif INT64
  integer, parameter :: ip = int64
#else
  integer, parameter :: ip = int32
#endif
end module m_kinds

module m_size
  use m_kinds
  implicit none
  type :: t
    real(wp), allocatable :: w(:,:,:,:)
  end type t
contains
  pure function prod_size(me) result(s)
    type(t), intent(in) :: me
    integer(ip) :: s
    s = 0_ip
    if (allocated(me%w)) s = size(me%w, 1_ip, kind=ip) * size(me%w, 2_ip, kind=ip) * size(me%w, 3_ip, kind=ip)
  end function prod_size
end module m_size
"""
    cpp, elapsed = _transpile_with_timeout(tmp_path, "cond_kind_size_prod", src)
    n_if = cpp.count("#if")
    assert elapsed < TIMEOUT_SECONDS, (
        f"emit took {elapsed:.3f}s (limit {TIMEOUT_SECONDS}s)"
    )
    assert len(cpp) <= SIZE_PROD_MAX_CPP_BYTES, (
        f"emitted C++ blew up to {len(cpp)} bytes (limit {SIZE_PROD_MAX_CPP_BYTES}, "
        f"#if={n_if}, dt={elapsed:.3f}s)"
    )
    assert n_if <= SIZE_PROD_MAX_IF_DIRECTIVES, (
        f"emitted C++ has {n_if} #if directives (limit {SIZE_PROD_MAX_IF_DIRECTIVES}, "
        f"bytes={len(cpp)}, dt={elapsed:.3f}s)"
    )
