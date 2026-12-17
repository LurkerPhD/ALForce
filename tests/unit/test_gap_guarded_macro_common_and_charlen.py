"""NetCDF-Fortran fortran/module_netcdf4_nf_interfaces.F90 lost its C++ output in a batch.

Source:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/nf_error.F (lines 9-72)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc (lines 9-47, 142-193)

``tests.inc`` defines macro bounds ``NDIMS``, ``NVARS``, and ``MAX_RANK`` inside an
``#ifndef UD_TESTS_INC`` include guard and uses them outside the guard in
``COMMON`` array declarations (``DIM_NAME(NDIMS)``, ``DIM_LEN(NDIMS)``) and in a
``CHARACTER*(2+MAX_RANK)`` length expression (``VAR_NAME(NVARS)``).

Root causes in the ``defined(UD_TESTS_INC)`` arm where those macros stay unexpanded:
  1. ``src/alforce/passes/_solve_decls.py`` emits fatal ``E_UNBOUND``
     (``CHARACTER length for 'var_name' is unbound or non-constant``) instead of
     excusing the uncovered configuration arm when a valid sibling arm resolves
     the length to a compile-time constant.
  2. ``src/alforce/passes/storage_lifecycle_plan.py`` rejects ``COMMON`` array
     entities with ``E_STORAGE_LAYOUT`` (``has unresolved size/alignment or
     uncovered layout domain`` / ``COMMON member has no layout``) because dynamic
     shapes are disallowed for ``COMMON`` storage and the unexpanded macro arm
     is not narrowed out as an invalid subdomain.

Both errors prevent sealing ``BoundProgram`` and abort C++ emission for every
file in the batch, including unrelated ``module_netcdf4_nf_interfaces.F90``.
"""

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _run_batch(paths, include_dirs=None):
    files = [parse_source_file(p, include_dirs=include_dirs) for p in paths]
    for parsed in files:
        assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "fortran_compiler": "gfortran",
        "int_width": 4,
        "real_width": 4,
    })
    result = create_full_pipeline().run(
        ctx, {"step": "parse", "files": files}, fail_fast=False
    )
    return ctx, result


def test_guarded_macro_common_array_layout(tmp_path):
    mod = tmp_path / "mod_iface.F90"
    mod.write_text("""\
module mod_iface
  implicit none
  integer, parameter :: ok_flag = 1
end module mod_iface
""")
    err = tmp_path / "nf_error.F"
    err.write_text("""\
      subroutine error(msg)
      implicit none
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#endif
      character*2 dim_name(NDIMS)
      integer dim_len(NDIMS)
      common /txtcom/ dim_name
      common /intcom/ dim_len
      character*(*) msg
      dim_len(1) = 1
      end
""")
    ctx, result = _run_batch((mod, err))
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    for path in (mod, err):
        assert ctx._emitted[str(path)]["cpp"].strip()
    err_cpp = ctx._emitted[str(err)]["cpp"]
    assert "F2C_COMMON(txtcom)" in err_cpp
    assert "F2C_COMMON(intcom)" in err_cpp
    assert "txtcom_[10]" in err_cpp
    assert "intcom_[20]" in err_cpp


def test_guarded_macro_char_length(tmp_path):
    err = tmp_path / "char_len.F"
    err.write_text("""\
      subroutine error()
      implicit none
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define MAX_RANK 3
#endif
      character*(2+MAX_RANK) var_name
      var_name = 'abcde'
      end
""")
    ctx, result = _run_batch((err,))
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    cpp = ctx._emitted[str(err)]["cpp"]
    assert cpp.strip()
    assert "f2c::fstring<5>" in cpp


def test_guarded_include_repeated_across_procedures(tmp_path):
    (tmp_path / "tests.inc").write_text("""\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#define NVARS 4
#define MAX_RANK 3
#endif
      character*2 dim_name(NDIMS)
      character*(2+MAX_RANK) var_name(NVARS)
      common /txtcom/ dim_name, var_name
""")
    mod = tmp_path / "mod_iface.F90"
    mod.write_text("""\
module mod_iface
  implicit none
  integer, parameter :: ok_flag = 1
end module mod_iface
""")
    err = tmp_path / "nf_error.F"
    err.write_text("""\
      subroutine error(msg)
      implicit none
#include "tests.inc"
      character*(*) msg
      end
      subroutine errori(msg, i)
      implicit none
#include "tests.inc"
      character*(*) msg
      integer i
      end
""")
    ctx, result = _run_batch((mod, err), include_dirs=[str(tmp_path)])
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    for path in (mod, err):
        assert ctx._emitted[str(path)]["cpp"].strip()
    err_cpp = ctx._emitted[str(err)]["cpp"]
    assert "f2c::fstring<5>" in err_cpp
    assert "txtcom_[30]" in err_cpp
    assert "F2C_COMMON(txtcom)" in err_cpp
