"""M10.2 tests for ConfigDomainStatus and sparse valid domain preservation (Spec §10)."""

from __future__ import annotations

import dataclasses
from pathlib import Path
import shutil
import subprocess
import typing

import pytest

from alforce.cpp_ir.emitter import emit_header, emit_translation_unit
from alforce.hir.semantic_values import ConfigDomainStatus, InvalidSubdomainRecord
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_config_domain_status_and_invalid_subdomain_record_contracts() -> None:
    assert {status.value for status in ConfigDomainStatus} == {
        "resolved",
        "source_invalid",
        "analysis_incomplete",
        "input_missing",
        "unsupported",
        "proof_unknown",
    }
    assert dataclasses.is_dataclass(InvalidSubdomainRecord)
    params = InvalidSubdomainRecord.__dataclass_params__  # type: ignore[attr-defined]
    assert params.frozen
    assert hasattr(InvalidSubdomainRecord, "__slots__")
    hints = typing.get_type_hints(InvalidSubdomainRecord)
    for field_name, hint in hints.items():
        args = typing.get_args(hint)
        assert type(None) not in args, f"InvalidSubdomainRecord.{field_name} must not allow None"


@pytest.mark.compiler_integration
def test_sparse_valid_domain_multiconfig_runtime_parity(tmp_path: Path) -> None:
    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("gfortran or g++ not available")

    src = """      PROGRAM SPARSE_DOMAIN_TEST
      IMPLICIT NONE
#ifdef HAVE_X
      INTEGER :: X
#endif
      INTEGER :: Y
      Y = 10
#ifdef USE_X
      X = 32
      Y = Y + X
#endif
      PRINT *, Y
      END PROGRAM
"""
    f90_path = tmp_path / "sparse.F90"
    f90_path.write_text(src, encoding="utf-8")

    ctx, res, _ = _run_bound_pipeline(f90_path)
    assert res.ok, f"expected sparse valid domain to succeed, got {list(res.diagnostics.errors())}"
    assert ctx.bound_program is not None
    assert ctx.bound_program.invalid_subdomains
    assert all(
        rec.status is ConfigDomainStatus.SOURCE_INVALID
        for rec in ctx.bound_program.invalid_subdomains
    )
    assert ctx.cpp_program is not None and len(ctx.cpp_program) == 1

    tu = ctx.cpp_program[0]
    cpp_code = emit_translation_unit(tu)
    h_code = emit_header(tu)
    assert "#error" in cpp_code

    cpp_path = tmp_path / "sparse.cpp"
    h_path = tmp_path / f"{Path(tu.source_path).stem}.h"
    h_path.write_text(h_code, encoding="utf-8")
    cpp_path.write_text(cpp_code, encoding="utf-8")

    for flags in (("-DHAVE_X", "-DUSE_X"), ("-DHAVE_X",), ()):
        f_exe = tmp_path / f"f_{len(flags)}"
        c_exe = tmp_path / f"c_{len(flags)}"
        f_comp = subprocess.run(
            [gfortran, "-J", str(tmp_path), "-cpp", *flags, str(f90_path), "-o", str(f_exe)],
            cwd=tmp_path, capture_output=True, text=True, check=False,
        )
        assert f_comp.returncode == 0, f_comp.stderr
        c_comp = subprocess.run(
            [gxx, "-std=gnu++17", f"-I{REPO_ROOT / 'src' / 'alforce'}", f"-I{tmp_path}", *flags, str(cpp_path), "-o", str(c_exe)],
            capture_output=True, text=True, check=False,
        )
        assert c_comp.returncode == 0, c_comp.stderr
        f_run = subprocess.run([str(f_exe)], capture_output=True, text=True, check=True)
        c_run = subprocess.run([str(c_exe)], capture_output=True, text=True, check=True)
        assert c_run.stdout.strip() == f_run.stdout.strip()

    bad_f = subprocess.run(
        [gfortran, "-J", str(tmp_path), "-cpp", "-DUSE_X", str(f90_path), "-o", str(tmp_path / "bad_f")],
        cwd=tmp_path, capture_output=True, text=True, check=False,
    )
    bad_c = subprocess.run(
        [gxx, "-std=gnu++17", f"-I{REPO_ROOT / 'src' / 'alforce'}", f"-I{tmp_path}", "-DUSE_X", str(cpp_path), "-o", str(tmp_path / "bad_c")],
        capture_output=True, text=True, check=False,
    )
    assert bad_f.returncode != 0
    assert bad_c.returncode != 0
    assert "error" in bad_c.stderr.lower()


def test_whole_domain_invalid_under_implicit_none_rejected(tmp_path: Path) -> None:
    src = """      PROGRAM WHOLE_INVALID
      IMPLICIT NONE
#ifdef USE_Z
      Z = 1
#endif
      END PROGRAM
"""
    f90_path = tmp_path / "whole_invalid.F90"
    f90_path.write_text(src, encoding="utf-8")

    _ctx, res, _ = _run_bound_pipeline(f90_path)
    assert not res.ok
    msgs = [d.message for d in res.diagnostics.errors()]
    assert any("[source_invalid]" in m for m in msgs), msgs


def test_missing_use_provider_not_misclassified_as_source_invalid(tmp_path: Path) -> None:
    src = """      PROGRAM MISSING_PROVIDER
      USE NONEXISTENT_MOD
      IMPLICIT NONE
#ifdef HAVE_X
      INTEGER :: X
#endif
#ifdef USE_X
      X = 1
#endif
      END PROGRAM
"""
    f90_path = tmp_path / "missing_use.F90"
    f90_path.write_text(src, encoding="utf-8")

    ctx, res, _ = _run_bound_pipeline(f90_path)
    assert not res.ok
    msgs = [d.message for d in res.diagnostics.errors()]
    assert any("unresolved module 'nonexistent_mod'" in m.lower() or "[input_missing]" in m for m in msgs), msgs
    assert not any("[source_invalid]" in m for m in msgs), msgs
    assert ctx.semantic_builder is not None
    if not ctx.semantic_builder.is_sealed:
        assert not ctx.semantic_builder.invalid_subdomains()


@pytest.mark.compiler_integration
def test_sparse_invalid_function_call_under_implicit_none(tmp_path: Path) -> None:
    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("gfortran or g++ not available")

    src = """      PROGRAM SPARSE_CALL_TEST
      IMPLICIT NONE
      INTEGER :: X, Y
      X = 21
      Y = X * 2
#ifdef BAD_ARM
      Y = NO_SUCH_FN(X)
#endif
      PRINT *, Y
      END PROGRAM
"""
    f90_path = tmp_path / "sparse_call.F90"
    f90_path.write_text(src, encoding="utf-8")

    ctx, res, _ = _run_bound_pipeline(f90_path)
    assert res.ok, f"expected sparse invalid call to preserve valid domain, got {list(res.diagnostics.errors())}"
    assert ctx.bound_program is not None
    assert any(
        rec.status is ConfigDomainStatus.SOURCE_INVALID and "no_such_fn" in rec.reason
        for rec in ctx.bound_program.invalid_subdomains
    )
    assert ctx.cpp_program is not None and len(ctx.cpp_program) == 1

    tu = ctx.cpp_program[0]
    cpp_code = emit_translation_unit(tu)
    h_code = emit_header(tu)
    assert "#error" in cpp_code

    cpp_path = tmp_path / "sparse_call.cpp"
    (tmp_path / f"{Path(tu.source_path).stem}.h").write_text(h_code, encoding="utf-8")
    cpp_path.write_text(cpp_code, encoding="utf-8")

    f_exe = tmp_path / "f_ok"
    c_exe = tmp_path / "c_ok"
    subprocess.run([gfortran, "-J", str(tmp_path), "-cpp", str(f90_path), "-o", str(f_exe)], cwd=tmp_path, check=True)
    subprocess.run(
        [gxx, "-std=gnu++17", f"-I{REPO_ROOT / 'src' / 'alforce'}", f"-I{tmp_path}", str(cpp_path), "-o", str(c_exe)],
        check=True,
    )
    f_run = subprocess.run([str(f_exe)], capture_output=True, text=True, check=True)
    c_run = subprocess.run([str(c_exe)], capture_output=True, text=True, check=True)
    assert c_run.stdout.strip() == f_run.stdout.strip()

    bad_c = subprocess.run(
        [gxx, "-std=gnu++17", f"-I{REPO_ROOT / 'src' / 'alforce'}", f"-I{tmp_path}", "-DBAD_ARM", str(cpp_path), "-o", str(tmp_path / "bad_c")],
        capture_output=True, text=True, check=False,
    )
    assert bad_c.returncode != 0
    assert "no_such_fn" in bad_c.stderr.lower()


@pytest.mark.compiler_integration
def test_m10_header_guard_sanitized_and_multiheader_idempotent(tmp_path: Path) -> None:
    gxx = shutil.which("g++")
    if gxx is None:
        pytest.skip("g++ not available")

    mod_a = tmp_path / "mod-alpha.F90"
    mod_a.write_text(
        """module mod_alpha
  implicit none
  integer, parameter :: k_val = 4
end module mod_alpha
""",
        encoding="utf-8",
    )
    mod_b = tmp_path / "mod-beta.F90"
    mod_b.write_text(
        """module mod_beta
  use mod_alpha
  implicit none
contains
  integer function add_k(x)
    integer, intent(in) :: x
    add_k = x + k_val
  end function add_k
end module mod_beta
""",
        encoding="utf-8",
    )

    from alforce.passes.infrastructure import PassContext
    from alforce.passes.pipeline_def import create_full_pipeline
    from tests.unit._helpers import parse_file_entry
    parsed_files = []
    for fpath in (mod_a, mod_b):
        parsed = parse_file_entry(
            {"id": fpath.stem, "path": str(fpath), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)

    ctx = PassContext.from_config(
        {"int_width": 4, "real_width": 4, "name_suffix": "_", "fortran_compiler": "gfortran", "saveall": False}
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert ctx.cpp_program is not None

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    for tu in ctx.cpp_program:
        if tu.header_name:
            h_text = emit_header(tu)
            assert "#ifndef MOD_ALPHA_H" in h_text or "#ifndef MOD_BETA_H" in h_text
            (out_dir / tu.header_name).write_text(h_text, encoding="utf-8")

    for idx, order in enumerate(
        (
            '#include "mod-alpha.h"\n#include "mod-beta.h"\n#include "mod-alpha.h"\n',
            '#include "mod-beta.h"\n#include "mod-alpha.h"\n#include "mod-beta.h"\n',
        )
    ):
        probe = out_dir / f"probe_{idx}.cpp"
        probe.write_text(order, encoding="utf-8")
        chk = subprocess.run(
            [gxx, "-std=c++17", "-fsyntax-only", f"-I{REPO_ROOT / 'src' / 'alforce'}", f"-I{out_dir}", str(probe)],
            capture_output=True, text=True, check=False,
        )
        assert chk.returncode == 0, chk.stderr
