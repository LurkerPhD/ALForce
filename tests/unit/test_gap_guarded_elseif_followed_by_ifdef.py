"""NetCDF-Fortran nf_test/nf_test.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/nf_test.F (lines 224-274)

Root cause:
  When UnitKernel / ProductionMachine parses a single-arm ``#ifdef`` wrapping
  an ``elseif`` (or ``else``) boundary inside ``IF ... ENDIF``, it narrows
  ``active_guard`` to that macro atom without preserving the implicit
  fall-through (``!macro``) branch, leaking the guarded choice past ``endif``.
  A subsequent single-arm ``#ifdef`` / ``#if defined(...)`` statement then
  gets nested under that leaked guard and fails in
  ``src/alforce/hir/source_program_builder.py`` with
  ``guarded syntax choice has no unique exact token-DAG arm match``.
"""

from __future__ import annotations

import subprocess

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _compile_single(path, *, flags=None):
    parsed = parse_source_file(path, flags=flags)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "fortran_compiler": "gfortran",
        "int_width": 4,
        "real_width": 4,
    })
    result = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False
    )
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    return ctx._emitted[str(path)]["cpp"]


def _preprocess_cpp(cpp, defines):
    stripped = "\n".join(
        line for line in cpp.splitlines() if not line.lstrip().startswith("#include")
    )
    proc = subprocess.run(
        ["g++", "-E", "-P", "-x", "c++", *defines, "-"],
        input=stripped,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


_DO_IF_SOURCE = """\
      program p
      implicit none
      integer i, cmode(2)
      cmode(1) = 101
      cmode(2) = 202
      do i = 1, 2
         if (cmode(i) .eq. 101) then
            print *, 'CLASSIC'
#ifdef ENABLE_CDF5
         elseif (cmode(i) .eq. 202) then
            print *, 'CDF5'
#endif
#ifdef USE_NETCDF4
         elseif (cmode(i) .eq. 303) then
            print *, 'NETCDF4'
#endif
         endif
#if defined(NF_INT1_T)
         print *, 'INT1'
#endif
      enddo
      end
"""


def test_guarded_elseif_followed_by_ifdef_in_do_loop(tmp_path):
    src = tmp_path / "nf_test_min.F"
    src.write_text(_DO_IF_SOURCE)
    cpp = _compile_single(src, flags={"defines": ["-DUSE_NETCDF4"]})
    for enable_cdf5, nf_int1 in ((False, False), (True, False), (False, True), (True, True)):
        defs = ["-DUSE_NETCDF4"]
        if enable_cdf5:
            defs.append("-DENABLE_CDF5")
        if nf_int1:
            defs.append("-DNF_INT1_T")
        out = _preprocess_cpp(cpp, defs)
        assert '"CLASSIC"' in out and "101" in out
        assert ('"CDF5"' in out) is enable_cdf5
        assert ("cmode(i) == 202" in out) is enable_cdf5
        assert '"NETCDF4"' in out and "303" in out
        assert ('"INT1"' in out) is nf_int1


def test_two_symbolic_guarded_elseifs_followed_by_ifdef(tmp_path):
    src = tmp_path / "nf_test_symbolic.F"
    src.write_text(_DO_IF_SOURCE)
    cpp = _compile_single(src)
    combos = (
        (False, False, False),
        (True, False, False),
        (False, True, True),
        (True, True, True),
    )
    for enable_cdf5, use_netcdf4, nf_int1 in combos:
        defs = []
        if enable_cdf5:
            defs.append("-DENABLE_CDF5")
        if use_netcdf4:
            defs.append("-DUSE_NETCDF4")
        if nf_int1:
            defs.append("-DNF_INT1_T")
        out = _preprocess_cpp(cpp, defs)
        assert '"CLASSIC"' in out and "101" in out
        assert ('"CDF5"' in out) is enable_cdf5
        assert ("cmode(i) == 202" in out) is enable_cdf5
        assert ('"NETCDF4"' in out) is use_netcdf4
        assert ("303" in out) is use_netcdf4
        assert ('"INT1"' in out) is nf_int1


def test_guarded_else_followed_by_ifdef(tmp_path):
    src = tmp_path / "guarded_else.F"
    src.write_text("""\
      program p
      implicit none
      integer i
      i = 101
      if (i .eq. 101) then
         print *, 'THEN'
#ifdef ENABLE_ALT
      else
         print *, 'ELSE'
#endif
      endif
#ifdef EXTRA
      print *, 'EXTRA'
#endif
      end
""")
    cpp = _compile_single(src)
    for enable_alt, extra in ((False, False), (True, False), (False, True), (True, True)):
        defs = []
        if enable_alt:
            defs.append("-DENABLE_ALT")
        if extra:
            defs.append("-DEXTRA")
        out = _preprocess_cpp(cpp, defs)
        assert '"THEN"' in out
        assert ('"ELSE"' in out) is enable_alt
        assert ('"EXTRA"' in out) is extra
