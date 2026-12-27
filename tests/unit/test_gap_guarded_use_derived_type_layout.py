"""Guarded USE re-export of derived types must narrow layout domains, not fail E_UNBOUND.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``):
    ``NWTC_Library.f90`` conditionally re-exports ``ModMesh_Mapping`` under
    ``#ifndef NO_MESHMAPPING``. Downstream modules such as ``WaveTank_Types.f90``
    and ``WaveTank.f90`` unconditionally ``USE NWTC_Library`` and declare
    ``TYPE(MeshMapType)`` scalar and allocatable components inside
    ``MeshesMapsType``, which are then embedded in higher-level derived types
    and module/procedure variables.
  - Under whole-program config-general analysis, ``TYPE(MeshMapType)`` resolves
    on ``~defined(NO_MESHMAPPING)`` and is unresolved only on the complementary
    ``defined(NO_MESHMAPPING)`` arm.
  - Two gaps block transpilation across the corpus:
      1. ``_resolve_derived_type_cases`` (``src/alforce/passes/_solve_decls.py``)
         emits ``E_UNBOUND: derived type '...' could not be resolved`` whenever
         ``rem = guard & ~covered`` is satisfiable, instead of treating the
         partially-covered complementary arm as a ``SOURCE_INVALID`` subdomain
         (as ``CollectionValidationPass`` does for identifier references).
      2. ``StorageLifecyclePlanPass``
         (``src/alforce/passes/storage_lifecycle_plan.py``) does not narrow
         derived-type layouts and downstream consumer entity layouts out of
         those ``SOURCE_INVALID`` arms, causing cascading ``E_STORAGE_LAYOUT``
         errors on ``MeshesMapsType`` and every type/variable containing it.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.hir.semantic_values import ConfigDomainStatus
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

MAPPING_SRC = """\
module m_mapping
  implicit none
  type, public :: map_t
    integer :: x = 0
    integer, allocatable :: idx(:)
  end type map_t
contains
  subroutine init_map(m, v)
    type(map_t), intent(inout) :: m
    integer, intent(in) :: v
    m%x = v
  end subroutine init_map
end module m_mapping
"""

LIB_SRC = """\
module m_lib
#ifndef NO_MAP
  use m_mapping
#endif
  implicit none
end module m_lib
"""

TYPES_SRC = """\
module m_types
  use m_lib
  implicit none
  type, public :: holder_t
    type(map_t) :: single_map
    type(map_t), allocatable :: arr_maps(:)
  end type holder_t
  type, public :: outer_t
    type(holder_t) :: inner
  end type outer_t
end module m_types
"""

USER_SRC = """\
module m_user
  use m_lib
  use m_types
  implicit none
  type(holder_t) :: h_mod
  type(outer_t) :: o_mod
contains
  subroutine run_step(v)
    integer, intent(in) :: v
    call init_map(h_mod%single_map, v)
    o_mod%inner%single_map%x = v
  end subroutine run_step
end module m_user
"""

INDIRECT_USER_SRC = """\
module m_indirect_user
  use m_types
  implicit none
  type, public :: top_t
    type(outer_t) :: nested
  end type top_t
  type(top_t) :: top_var
contains
  subroutine set_nested(h_arg, v)
    type(holder_t), intent(inout) :: h_arg
    integer, intent(in) :: v
    h_arg%single_map%x = v
    top_var%nested%inner%single_map%x = v
  end subroutine set_nested
end module m_indirect_user
"""

UNDEFINED_DT_SRC = """\
module m_bad_dt
  implicit none
  type(nonexistent_t) :: bad_var
end module m_bad_dt
"""


def _make_ctx() -> PassContext:
    return PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })


def _check_gfortran_syntax(tmp_path: Path, files: list[Path]) -> None:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required for syntax validation")
    mod_dir = tmp_path / "mods"
    mod_dir.mkdir(parents=True, exist_ok=True)
    for src in files:
        subprocess.run(
            [gfortran, "-fsyntax-only", f"-I{mod_dir}", f"-J{mod_dir}", str(src)],
            check=True,
        )


def _run_pipeline_on_files(
    tmp_path: Path, sources: list[tuple[str, str]], *, check_gfortran: bool = True,
) -> tuple[PassContext, object]:
    paths: list[Path] = []
    for name, content in sources:
        p = tmp_path / name
        p.write_text(content, encoding="utf-8")
        paths.append(p)
    if check_gfortran:
        _check_gfortran_syntax(tmp_path, paths)
    parsed_files = [
        parse_source_file(p, include_dirs=[str(tmp_path)])
        for p in paths
    ]
    for pf in parsed_files:
        assert pf["status"] == "ok", pf.get("errors")
    ctx = _make_ctx()
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": parsed_files},
        fail_fast=False,
    )
    return ctx, res


def test_guarded_use_reexported_derived_type_and_transitive_layout(
    tmp_path: Path,
) -> None:
    """Guarded USE re-export of a derived type must not fail E_UNBOUND/E_STORAGE_LAYOUT."""
    ctx, res = _run_pipeline_on_files(
        tmp_path,
        [
            ("m_mapping.F90", MAPPING_SRC),
            ("m_lib.F90", LIB_SRC),
            ("m_types.F90", TYPES_SRC),
            ("m_user.F90", USER_SRC),
        ],
    )
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None
    assert any(
        rec.status is ConfigDomainStatus.SOURCE_INVALID
        for rec in ctx.bound_program.invalid_subdomains
    ), "expected SOURCE_INVALID subdomain for the ~NO_MAP complementary arm"
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 4


def test_guarded_use_derived_type_consumer_without_direct_lib_use(
    tmp_path: Path,
) -> None:
    """Downstream module using only m_types must still plan nested layouts cleanly."""
    ctx, res = _run_pipeline_on_files(
        tmp_path,
        [
            ("m_mapping.F90", MAPPING_SRC),
            ("m_lib.F90", LIB_SRC),
            ("m_types.F90", TYPES_SRC),
            ("m_indirect_user.F90", INDIRECT_USER_SRC),
        ],
    )
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 4


def test_truly_undefined_derived_type_still_emits_e_unbound(
    tmp_path: Path,
) -> None:
    """A derived type unresolved on every configuration must still fail E_UNBOUND."""
    _ctx, res = _run_pipeline_on_files(
        tmp_path,
        [("m_bad_dt.F90", UNDEFINED_DT_SRC)],
        check_gfortran=False,
    )
    assert not res.ok
    errors = list(res.diagnostics.errors())
    assert any(
        d.code == "E_UNBOUND" and "NONEXISTENT_T" in d.message.upper()
        for d in errors
    ), errors
