"""Regression: ``USE <module>, ONLY: <var>`` where the defining module is an
external native Fortran module (not among the primary converted files) must
still resolve ``<var>`` and emit an ``extern`` declaration in C++ rather than
leaving ``<var>`` undeclared.
"""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _run_files(files: list[Path]):
    parsed_files = []
    for path in files:
        pre = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(path.parent)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    return ctx, res


class TestExternalModuleUseOnly:
    def test_external_module_only_var_emits_extern_decl(self, tmp_path: Path) -> None:
        """USE <ext>, ONLY: fatal_err (external native module) emits extern in consumer header/TU."""
        ext_mod = tmp_path / "counter_mod.f90"
        ext_mod.write_text(
            "module counter_mod\n  integer :: fatal_err = 0\nend module counter_mod\n",
            encoding="utf-8",
        )
        sub_file = tmp_path / "bump.f90"
        sub_file.write_text(
            """\
subroutine bump()
  use counter_mod, only: fatal_err
  fatal_err = fatal_err + 1
end subroutine bump
""",
            encoding="utf-8",
        )
        # Only bump.f90 is in the conversion batch; counter_mod.f90 stays external native Fortran.
        ctx, res = _run_files([sub_file])
        assert res.ok, res.diagnostics.errors()
        assert ctx.external_module_file_ids
        h = ctx._emitted[str(sub_file)]["h"]
        cpp = ctx._emitted[str(sub_file)]["cpp"]
        assert "extern f2c_i4 F2C_ABI_MODULE(counter_mod, fatal_err);" in h
        assert "namespace f2c_mod::counter_mod" in h
        assert '#include "bump.h"' in cpp
        assert "using f2c_mod::counter_mod::fatal_err;" in cpp
        assert "fatal_err = fatal_err + 1;" in cpp

    def test_same_file_module_only_var_recorded(self, tmp_path: Path) -> None:
        """Positive control: module present in same file resolves and exports ONLY var."""
        src = tmp_path / "same_file.f90"
        src.write_text(
            """\
module counter_mod
  integer :: fatal_err = 0
end module counter_mod

subroutine bump()
  use counter_mod, only: fatal_err
  fatal_err = fatal_err + 1
end subroutine bump
""",
            encoding="utf-8",
        )
        ctx, res = _run_files([src])
        assert res.ok, res.diagnostics.errors()
        assert not ctx.external_module_file_ids
        h = ctx._emitted[str(src)]["h"]
        cpp = ctx._emitted[str(src)]["cpp"]
        assert "extern f2c_i4 F2C_ABI_MODULE(counter_mod, fatal_err);" in h
        assert "F2C_ABI_MODULE(counter_mod, fatal_err)" in cpp

    def test_missing_module_reports_unresolved_error(self, tmp_path: Path) -> None:
        """If the module truly exists nowhere, Path A rejects it with E_UNSUP rather than emitting broken C++."""
        src = tmp_path / "missing_mod.f90"
        src.write_text(
            """\
subroutine bump()
  use nonexistent_mod, only: fatal_err
  fatal_err = fatal_err + 1
end subroutine bump
""",
            encoding="utf-8",
        )
        _ctx, res = _run_files([src])
        assert not res.ok
        assert any(d.code == "E_UNSUP" and "nonexistent_mod" in d.message for d in res.diagnostics.errors())
