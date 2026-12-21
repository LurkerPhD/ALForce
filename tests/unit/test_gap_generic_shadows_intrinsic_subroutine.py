"""Generic interface shadowing an intrinsic subroutine must dispatch to specifics.

Provenance:
  - benchmark/024-nceplibs-w3emc/nceplibs-w3emc/src/mersenne_twister.f
    (declares ``public random_number`` and
    ``interface random_number`` with ``module procedure random_number_i``,
    ``random_number_s``, and ``random_number_t``)
  - benchmark/024-nceplibs-w3emc/nceplibs-w3emc/tests/test_mersenne_twister.F90
    (``use mersenne_twister`` and calls ``random_number(h1, s1)``,
    ``random_number(from_i, 777)``, and ``random_number(h1)``)
  - build_nceplibs_w3emc/f2c_log/baseline.log (BUILD_FAIL):
    ``test_mersenne_twister.cpp:65:27: error: no matching function for call to``
    ``'random_number(f2c::array<double>&, random_stat&)'``
    ``test_mersenne_twister.cpp:187:27: error: no matching function for call to``
    ``'random_number(f2c::array<double>&, int)'``

Root cause:
  In ``src/alforce/passes/implicit_entity.py`` (around line 1000), the
  ``has_visible_user_proc`` check for ``tag == "Call"`` only checks
  ``builder.resolve_procedure_unit(call_scope, name)`` and
  ``builder.resolve_name_in_scope(call_scope, name.lower(), ...)``, omitting
  ``builder.visible_generics_in_scope(call_scope, name)`` (which the
  ``FunctionCall`` branch at line 1065 already checks). Because
  ``RANDOM_NUMBER`` is in ``INTRINSIC_SUBROUTINE_NAMES``, all ``CALL
  random_number(...)`` statements are classified as ``is_builtin_sub = True``,
  never added via ``builder.add_call(...)``, and lowered in
  ``src/alforce/lowering/bound_stmt.py`` directly to ``f2c::random_number(...)``
  instead of dispatching to the module generic interface's specific procedures.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

_MOD_SRC = """\
module m_rng
  implicit none
  private
  public :: rng_state, random_number
  type :: rng_state
    integer :: seed = 0
  end type rng_state
  interface random_number
    module procedure rn_single
    module procedure rn_seed
    module procedure rn_state
  end interface random_number
contains
  subroutine rn_single(h)
    real, intent(out) :: h(:)
    h = 1.25
  end subroutine rn_single
  subroutine rn_seed(h, s)
    real, intent(out) :: h(:)
    integer, intent(in) :: s
    h = real(s) + 0.5
  end subroutine rn_seed
  subroutine rn_state(h, st)
    real, intent(out) :: h(:)
    type(rng_state), intent(inout) :: st
    st%seed = st%seed + 1
    h = real(st%seed) + 0.25
  end subroutine rn_state
end module m_rng
"""

_CALLER_SRC = """\
program p_rng
  use m_rng
  implicit none
  type(rng_state) :: st
  real :: a(2), b(2), c(2)
  st%seed = 10
  call random_number(a)
  call random_number(b, 7)
  call random_number(c, st)
  if (any(abs(a - 1.25) > 1.0e-5)) stop 1
  if (any(abs(b - 7.5) > 1.0e-5)) stop 2
  if (any(abs(c - 11.25) > 1.0e-5) .or. st%seed /= 11) stop 3
  print *, 'PASS'
end program p_rng
"""


def test_use_associated_generic_shadows_intrinsic_random_number(tmp_path: Path) -> None:
    mod_path = tmp_path / "m_rng.f90"
    caller_path = tmp_path / "p_rng.f90"
    mod_path.write_text(_MOD_SRC, encoding="utf-8")
    caller_path.write_text(_CALLER_SRC, encoding="utf-8")

    parsed_mod = parse_source_file(mod_path, include_dirs=[str(tmp_path)])
    parsed_caller = parse_source_file(caller_path, include_dirs=[str(tmp_path)])
    assert parsed_mod["status"] == "ok", parsed_mod.get("errors")
    assert parsed_caller["status"] == "ok", parsed_caller.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed_mod, parsed_caller]},
        fail_fast=False,
    )
    assert res.ok, [diag.message for diag in res.diagnostics.errors()]

    caller_cpp = ctx._emitted[str(caller_path)]["cpp"]
    assert "f2c::random_number" not in caller_cpp, (
        "CALL random_number bypassed visible module generic interface:\n" + caller_cpp
    )
    assert "rn_single" in caller_cpp
    assert "rn_seed" in caller_cpp
    assert "rn_state" in caller_cpp
