"""Regression: ``_io_char_spec`` emits ``F2C_ABI_MODULE(mod, param)`` for a
module ``CHARACTER`` ``PARAMETER`` used in ``INQUIRE(FILE=...)`` or
``OPEN(FILE=...)`` instead of folding it with ``lower_scalar_param_expr``.

Provenance:
  - benchmark/035-dftbplus/dftbplus/src/dftbp/dftbplus/initprogram.F90
    (``use dftbp_dftbplus_outputfiles, only : fStopDriver, fStopSCC, ...``;
    ``inquire(file=fStopSCC, exist=tExist)`` and
    ``inquire(file=fStopDriver, exist=tExist)`` at preprocessed lines
    2966 and 2970)
  - build_dftbplus/bisect_logs/097.log (mixed-mode link failure:
    ``outputfiles.f90.o`` is native Fortran and emits zero linker symbols for
    ``character(*), parameter`` constants, while ``initprogram.cpp.o`` has
    undefined references to ``__dftbp_dftbplus_outputfiles_MOD_fstopscc`` and
    ``__dftbp_dftbplus_outputfiles_MOD_fstopdriver``)
  - Sibling in ``src/dftbp/dftbplus/hsdhelpers.f90:66``
    (``inquire(file=hsdFileName, exist=tExist)`` emits
    ``f2c::inquire_file(F2C_ABI_MODULE(dftbp_dftbplus_hsdhelpers, hsdfilename)).exist(texist);``,
    which only links because definition and use share one TU).

Root cause:
  In ``src/alforce/lowering/_stmt_io.py``, ``_resolve_io_var_name`` and
  ``_io_unit_str`` call ``lower_scalar_param_expr(...)`` before falling back to
  ``module_var_ref_expr(...)``.  ``_io_char_spec`` does not call
  ``lower_scalar_param_expr(...)`` in its raw-string fallback (nor in
  ``extra_spec_map``), emitting ``CppVariableRef(name=np.emitted_name,
  module_name=np.module_name)`` directly whenever the parser stores a
  character specifier (such as ``file=``) as a plain string instead of a
  ``SourceChild``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


def _convert_file(src: Path, include_dir: Path) -> tuple[str, str]:
    parsed = parse_file_entry(
        {"id": src.stem, "path": str(src), "flags": {}},
        [str(include_dir)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 8,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed]},
        fail_fast=False,
    )
    assert res.ok, list(res.diagnostics.errors())
    emitted = ctx._emitted[str(src)]
    return emitted["h"], emitted["cpp"]


class TestIoCharSpecModuleParam:
    def test_external_module_char_param_in_inquire_folds(self, tmp_path: Path) -> None:
        """External Fortran module CHARACTER PARAMETER in INQUIRE(FILE=...) must fold."""
        (tmp_path / "m_files.f90").write_text(
            """\
module m_files
  implicit none
  public
  character(*), parameter :: fstopscc = "stop_scc"
end module m_files
""",
            encoding="utf-8",
        )
        consumer = tmp_path / "m_use.f90"
        consumer.write_text(
            """\
module m_use
  use m_files, only : fstopscc
  implicit none
contains
  subroutine check_it(ex)
    logical, intent(out) :: ex
    inquire(file=fstopscc, exist=ex)
  end subroutine check_it
end module m_use
""",
            encoding="utf-8",
        )
        _h, cpp = _convert_file(consumer, tmp_path)
        assert "F2C_ABI_MODULE(m_files, fstopscc)" not in cpp
        assert "f2c_mod::m_files::fstopscc" not in cpp
        assert 'f2c::inquire_file("stop_scc").exist(ex);' in cpp

    def test_external_module_char_param_in_open_file_folds(self, tmp_path: Path) -> None:
        """OPEN(FILE=<ext mod param>) hits the same raw-string _io_char_spec path."""
        (tmp_path / "m_files.f90").write_text(
            """\
module m_files
  implicit none
  public
  character(*), parameter :: fstopscc = "stop_scc"
  character(*), parameter :: fstat = "replace"
end module m_files
""",
            encoding="utf-8",
        )
        consumer = tmp_path / "m_open.f90"
        consumer.write_text(
            """\
module m_open
  use m_files, only : fstopscc, fstat
  implicit none
contains
  subroutine open_it()
    open(unit=19, file=fstopscc, status=fstat)
    close(19)
  end subroutine open_it
end module m_open
""",
            encoding="utf-8",
        )
        _h, cpp = _convert_file(consumer, tmp_path)
        assert "F2C_ABI_MODULE(m_files, fstopscc)" not in cpp
        assert "f2c_mod::m_files::fstopscc" not in cpp
        assert 'f2c::open(19).file("stop_scc").status("replace");' in cpp

    def test_same_module_char_param_in_inquire_folds(self, tmp_path: Path) -> None:
        """Same-module CHARACTER PARAMETER in INQUIRE(FILE=...) must fold (hsdhelpers sibling)."""
        src = tmp_path / "m_self.f90"
        src.write_text(
            """\
module m_self
  implicit none
  character(*), parameter :: local_mod_file = "local_mod.txt"
contains
  subroutine check_self(ex)
    logical, intent(out) :: ex
    inquire(file=local_mod_file, exist=ex)
  end subroutine check_self
end module m_self
""",
            encoding="utf-8",
        )
        _h, cpp = _convert_file(src, tmp_path)
        assert 'f2c::inquire_file("local_mod.txt").exist(ex);' in cpp
