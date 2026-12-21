"""Typed ALLOCATE emits unmangled Fortran type name for disambiguated derived types.

Provenance:
  - benchmark/028-tblite/tblite/build/_deps/dftd4-src/app/cli.f90
    (``module dftd4_cli``: ``type, extends(cli_config) :: run_config``,
    ``type, extends(cli_config) :: param_config``,
    ``allocate(run_config :: config)``, ``allocate(param_config :: config)``)
  - Siblings hitting the same defect:
    - benchmark/028-tblite/tblite/build/_deps/s-dftd3-src/app/cli.f90
      (``module dftd3_cli``: ``run_config``, ``param_config``)
    - benchmark/028-tblite/tblite/app/cli.f90
      (``module tblite_cli``: ``run_config``, ``param_config``)
  - build_tblite/f2c_log/baseline.log (BUILD_FAIL):
    ``app/cli.cpp:178:56: error: 'run_config' was not declared in this scope``
    ``app/cli.cpp:181:56: error: 'param_config' was not declared in this scope``
    ``app/cli.cpp:185:56: error: 'run_config' was not declared in this scope``

Root cause:
  When multiple modules define derived types with the same Fortran name
  (``run_config`` / ``param_config``), ``name_export_plan.py`` disambiguates
  their emitted C++ struct names to ``<base>_<module>`` (e.g.,
  ``run_config_dftd4_cli``, ``param_config_dftd4_cli``).
  ``select type`` uses ``poly_tag_for_cpp_type(br_cpp)``, which carries the
  resolved disambiguated name. However, typed ``allocate(T :: x)`` in
  ``src/alforce/lowering/_stmt_alloc_ptr.py`` calls
  ``poly_tag_for_guard_spec(alloc_type_str, int_width, real_width)`` first,
  and ``poly_tag_for_guard_spec`` unconditionally returns
  ``f"f2c::poly_tag_derived<{base}>()"`` using the raw unmangled Fortran type
  name. That also makes the ``else:`` layout-lookup branch in
  ``_stmt_alloc_ptr.py`` unreachable for derived types (and that branch itself
  compares ``nps[0].emitted_name.lower() == alloc_type_str.lower()``, which
  would not match a disambiguated ``emitted_name`` either).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module mod_alpha
  implicit none
  type, abstract :: cli_config
  end type cli_config
  type, extends(cli_config) :: run_config
    integer :: r = 1
  end type run_config
  type, extends(cli_config) :: param_config
    logical :: list = .false.
  end type param_config
contains
  subroutine make_config(sel, config)
    integer, intent(in) :: sel
    class(cli_config), allocatable, intent(out) :: config
    if (sel == 1) then
      allocate(run_config :: config)
    else
      allocate(param_config :: config)
    end if
    select type (config)
    type is (run_config)
      config%r = 42
    type is (param_config)
      config%list = .true.
    end select
  end subroutine make_config
end module mod_alpha

module mod_beta
  implicit none
  type, abstract :: base_config
  end type base_config
  type, extends(base_config) :: run_config
    integer :: x = 2
  end type run_config
  type, extends(base_config) :: param_config
    logical :: flag = .true.
  end type param_config
end module mod_beta
"""


def test_typed_alloc_uses_disambiguated_derived_type_name(tmp_path: Path) -> None:
    source = tmp_path / "gap_typed_alloc_disambig.f90"
    source.write_text(_SOURCE, encoding="utf-8")

    fortran_check = subprocess.run(
        [
            "gfortran", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_typed_alloc_disambig_ref.o"),
        ],
        capture_output=True,
        text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    header_text = emitted["h"]
    cpp_text = emitted["cpp"]
    (tmp_path / "gap_typed_alloc_disambig.h").write_text(header_text, encoding="utf-8")
    cpp_path = tmp_path / "gap_typed_alloc_disambig.cpp"
    cpp_path.write_text(cpp_text, encoding="utf-8")

    # Precondition: duplicate derived-type names across modules are disambiguated.
    assert "struct run_config_mod_alpha" in header_text
    assert "struct param_config_mod_alpha" in header_text

    # Typed ALLOCATE must emit the same disambiguated C++ struct names as SELECT TYPE.
    assert "f2c::poly_tag_derived<run_config>()" not in cpp_text
    assert "f2c::poly_tag_derived<param_config>()" not in cpp_text
    assert "resize_as(f2c::poly_tag_derived<run_config_mod_alpha>())" in cpp_text
    assert "resize_as(f2c::poly_tag_derived<param_config_mod_alpha>())" in cpp_text

    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path),
            "-o", str(tmp_path / "gap_typed_alloc_disambig.o"),
        ],
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stderr
