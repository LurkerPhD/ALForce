"""Predefined CPP/FPP macros ``__DATE__`` and ``__TIME__`` must expand in preprocessed Fortran.

Provenance:
  - ``build_openfast`` (``benchmark/032-openfast/openfast``, stem ``WaveTank``):
    ``WaveTank.f90`` depends transitively on ``NWTC_Library`` -> ``NWTC_IO.f90``.
    ``modules/nwtc-library/src/NWTC_IO.f90:1619`` (compiled as ``.f90`` with
    ``-cpp`` / ``cpp=True``) extracts the build year from ``__DATE__``::

      CHARACTER(4) :: Year
      Year = __DATE__(8:11)

    Similarly, ``modules/version/src/VersionInfo.f90:60,144,145`` (also
    ``.f90`` with ``-cpp`` / ``cpp=True``) concatenates ``__DATE__`` and
    ``__TIME__``::

      GetVersion = TRIM(GetNVD(ThisProgVer))//', compiled on '//__DATE__//' at '//__TIME__

  - Root cause:
    ``build_source_models`` (``src/alforce/parser/source_parse.py``) and
    ``_SourceEventScanner.scan`` (``src/alforce/hir/source_event_builder.py``)
    never populate the standard predefined C/Fortran preprocessor macros
    ``__DATE__`` (11-character ``"Mmm dd yyyy"``) and ``__TIME__``
    (8-character ``"hh:mm:ss"``). Consequently, ``_expand_macro_tokens`` leaves
    them unexpanded as bare identifiers, and semantic resolution rejects them
    under ``IMPLICIT NONE`` with::

      error[E_UNBOUND]: [source_invalid] unbound reference '__date__': guard not covered by visible declaration
      error[E_UNBOUND]: [source_invalid] unbound reference '__time__': guard not covered by visible declaration

    ``SemanticSealPass`` then refuses ``NWTC_IO.f90`` and transitively drops
    ``NWTC_Num.f90``, ``NWTC_Library.f90``, ``WaveTank.f90``, and downstream
    OpenFAST files.
"""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import subprocess

import pytest

from alforce.compile_commands import FileCompileFlags
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INCLUDE = REPO_ROOT / "src" / "alforce"

_DATE_RE = re.compile(
    r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ 0-3][0-9] [0-9]{4}$"
)
_TIME_RE = re.compile(r"^[0-2][0-9]:[0-5][0-9]:[0-5][0-9]$")

_DATE_TIME_SRC = """\
program p_date_time
  implicit none
  character(4) :: year
  character(11) :: d
  character(8) :: t
  character(64) :: banner

  year = __DATE__(8:11)
  d = __DATE__
  t = __TIME__
  banner = 'compiled on '//__DATE__//' at '//__TIME__

  print '(a,a)', 'YEAR=', year
  print '(a,a)', 'DATE=', d
  print '(a,a)', 'TIME=', t
  print '(a,a)', 'BANNER=', trim(banner)
  print '(a,i0)', 'LEND=', len(__DATE__)
  print '(a,i0)', 'LENT=', len(__TIME__)
end program p_date_time
"""

_QUOTED_AND_COMMENT_SRC = """\
program p_date_time_literal
  implicit none
  ! Comment referencing __DATE__ and __TIME__ must stay a comment
  character(8) :: lit_d, lit_t
  character(4) :: year
  character(8) :: t

  lit_d = '__DATE__'
  lit_t = '__TIME__'
  year = __DATE__(8:11)
  t = __TIME__

  print '(a,a)', 'LIT_D=', lit_d
  print '(a,a)', 'LIT_T=', lit_t
  print '(a,a)', 'YEAR=', year
  print '(a,a)', 'TIME=', t
end program p_date_time_literal
"""


def _make_ctx() -> PassContext:
    return PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })


def _check_gfortran_syntax(
    tmp_path: Path, src: Path, extra_flags: list[str] | None = None,
) -> None:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required for syntax validation")
    mod_dir = tmp_path / "mods"
    mod_dir.mkdir(parents=True, exist_ok=True)
    cmd = [gfortran, "-fsyntax-only", f"-I{mod_dir}", f"-J{mod_dir}"]
    if extra_flags:
        cmd.extend(extra_flags)
    cmd.append(str(src))
    subprocess.run(cmd, check=True)


def _transpile_compile_and_run(
    tmp_path: Path,
    filename: str,
    source: str,
    *,
    flags: dict[str, object] | None = None,
    gfortran_flags: list[str] | None = None,
) -> dict[str, str]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    _check_gfortran_syntax(tmp_path, src, extra_flags=gfortran_flags)

    parsed = parse_source_file(src, include_dirs=[str(tmp_path)], flags=flags)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = _make_ctx()
    if flags is not None:
        ctx.file_flags = {str(parsed["id"]): FileCompileFlags.from_dict(flags)}
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": [parsed]},
        fail_fast=False,
    )
    assert res.ok, list(res.diagnostics.errors())

    emitted = ctx._emitted.get(str(src))
    assert emitted is not None, f"no emitted C++ for {src}"

    gxx = shutil.which("g++")
    if gxx is None:
        pytest.skip("g++ is required for C++ compile/run verification")

    out_dir = tmp_path / f"cpp_{src.stem}"
    out_dir.mkdir(parents=True, exist_ok=True)
    cpp_path = out_dir / f"{src.stem}.cpp"
    hdr_path = out_dir / f"{src.stem}.h"
    cpp_path.write_text(emitted["cpp"], encoding="utf-8")
    hdr_path.write_text(emitted["h"], encoding="utf-8")

    exe_path = out_dir / f"{src.stem}_bin"
    comp = subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-fno-strict-aliasing",
            "-DF2C_ABI_GFORTRAN",
            "-DF2C_COMPILER_GFORTRAN",
            "-DF2C_FC_GFORTRAN",
            "-DF2C_NO_BLAS",
            f"-I{RUNTIME_INCLUDE}",
            f"-I{out_dir}",
            str(cpp_path),
            "-lm",
            "-o",
            str(exe_path),
        ],
        cwd=out_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert comp.returncode == 0, f"g++ compile failed:\n{comp.stderr}\n{emitted['cpp']}"

    run = subprocess.run(
        [str(exe_path)],
        cwd=out_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, f"binary failed (rc={run.returncode}):\n{run.stderr}"
    assert run.stderr == "", f"unexpected stderr:\n{run.stderr}"

    parsed_out: dict[str, str] = {}
    for line in run.stdout.splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            parsed_out[key] = val
    return parsed_out


def test_lowercase_f90_with_cpp_flag_expands_date_and_time(tmp_path: Path) -> None:
    """NWTC_IO.f90 / VersionInfo.f90 pattern: lowercase .f90 with cpp=True."""
    out = _transpile_compile_and_run(
        tmp_path,
        "date_time_cpp.f90",
        _DATE_TIME_SRC,
        flags={"compiler": "gfortran", "cpp": True},
        gfortran_flags=["-cpp"],
    )
    assert _DATE_RE.fullmatch(out["DATE"]), f"bad __DATE__: {out['DATE']!r}"
    assert _TIME_RE.fullmatch(out["TIME"]), f"bad __TIME__: {out['TIME']!r}"
    assert out["YEAR"] == out["DATE"][7:11]
    assert out["BANNER"] == f"compiled on {out['DATE']} at {out['TIME']}"
    assert out["LEND"] == "11"
    assert out["LENT"] == "8"


def test_uppercase_F90_implicit_cpp_expands_date_and_time(tmp_path: Path) -> None:
    """Uppercase .F90 implicitly enables preprocessing for __DATE__ and __TIME__."""
    out = _transpile_compile_and_run(
        tmp_path,
        "date_time_upper.F90",
        _DATE_TIME_SRC,
    )
    assert _DATE_RE.fullmatch(out["DATE"]), f"bad __DATE__: {out['DATE']!r}"
    assert _TIME_RE.fullmatch(out["TIME"]), f"bad __TIME__: {out['TIME']!r}"
    assert out["YEAR"] == out["DATE"][7:11]
    assert out["BANNER"] == f"compiled on {out['DATE']} at {out['TIME']}"
    assert out["LEND"] == "11"
    assert out["LENT"] == "8"


def test_date_time_macros_preserved_in_string_literals_and_comments(
    tmp_path: Path,
) -> None:
    """String literals and comments containing __DATE__/__TIME__ are not expanded."""
    out = _transpile_compile_and_run(
        tmp_path,
        "date_time_literal.F90",
        _QUOTED_AND_COMMENT_SRC,
    )
    assert out["LIT_D"] == "__DATE__"
    assert out["LIT_T"] == "__TIME__"
    assert re.fullmatch(r"[0-9]{4}", out["YEAR"]), f"bad year: {out['YEAR']!r}"
    assert _TIME_RE.fullmatch(out["TIME"]), f"bad __TIME__: {out['TIME']!r}"
