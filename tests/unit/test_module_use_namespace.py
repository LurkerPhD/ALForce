"""Unit tests for Scheme A: ``namespace f2c_mod::<mod>`` and block-scoped ``using``."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry
def _transpile_files(
    files: list[Path],
    *,
    int_width: int = 4,
    real_width: int = 4,
):
    parsed_files = []
    for path in files:
        parsed = parse_file_entry(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(path.parent)],
            "gfortran",
        )
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": int_width,
        "real_width": real_width,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    return ctx, res


def test_bare_use_emits_namespace_and_using_directive(tmp_path: Path) -> None:
    """Bare ``USE mod`` emits ``namespace f2c_mod::mod`` in .h and ``using namespace`` in .cpp."""
    src = tmp_path / "bare_use.f90"
    src.write_text(
        """\
module m_bare
  integer :: a = 10
  integer :: b = 20
end module m_bare

subroutine bump_bare()
  use m_bare
  a = a + b
end subroutine bump_bare
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([src])
    assert res.ok, res.diagnostics.errors()
    h = ctx._emitted[str(src)]["h"]
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "namespace f2c_mod::m_bare {" in h
    assert "inline auto& a = F2C_ABI_MODULE(m_bare, a);" in h
    assert "inline auto& b = F2C_ABI_MODULE(m_bare, b);" in h
    assert "using namespace f2c_mod::m_bare;" in cpp
    assert "auto &a = F2C_ABI_MODULE" not in cpp
    assert "a = a + b;" in cpp


def test_use_only_emits_using_declaration(tmp_path: Path) -> None:
    """``USE mod, ONLY: a`` emits ``using f2c_mod::mod::a;`` instead of ``using namespace``."""
    src = tmp_path / "only_use.f90"
    src.write_text(
        """\
module m_only
  integer :: a = 1
  integer :: hidden = 2
end module m_only

subroutine use_only_sub()
  use m_only, only: a
  a = a + 1
end subroutine use_only_sub
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([src])
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "using f2c_mod::m_only::a;" in cpp
    assert "using namespace f2c_mod::m_only;" not in cpp


def test_use_rename_emits_reference_alias(tmp_path: Path) -> None:
    """``USE mod, my_a => a`` emits ``auto &my_a = f2c_mod::mod::a;`` (reference, not copy)."""
    src = tmp_path / "rename_use.f90"
    src.write_text(
        """\
module m_ren
  integer :: a = 5
end module m_ren

subroutine ren_sub()
  use m_ren, only: my_a => a
  my_a = my_a + 3
end subroutine ren_sub
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([src])
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "auto &my_a = f2c_mod::m_ren::a;" in cpp
    assert "my_a = my_a + 3;" in cpp


def test_posix_conflict_name_avoids_using_namespace(tmp_path: Path) -> None:
    """Module exporting ``signal`` falls back to explicit ``using f2c_mod::mod::...;``."""
    src = tmp_path / "conflict_use.f90"
    src.write_text(
        """\
module m_conf
  integer :: signal = 1
  integer :: ok_var = 2
end module m_conf

subroutine conf_sub()
  use m_conf
  ok_var = ok_var + 1
end subroutine conf_sub
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([src])
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "using namespace f2c_mod::m_conf;" not in cpp
    assert "using f2c_mod::m_conf::ok_var;" in cpp


def test_module_common_scalar_namespace_zero_siof(tmp_path: Path) -> None:
    """Contiguous module COMMON scalars emit struct + structured binding without F2C_ABI_MODULE symbols."""
    src = tmp_path / "mod_common.f90"
    src.write_text(
        """\
module m_comm
  integer :: c_a, c_b
  common /blk_m/ c_a, c_b
end module m_comm

subroutine comm_sub()
  use m_comm
  c_b = c_a + 7
end subroutine comm_sub
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([src])
    assert res.ok, res.diagnostics.errors()
    h = ctx._emitted[str(src)]["h"]
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "namespace f2c_mod::m_comm {" in h
    assert "struct _f2c_common_blk_m_ {" in h
    assert "auto& [c_a, c_b] = *reinterpret_cast<_f2c_common_blk_m_*>(::blk_m_);" in h
    assert "F2C_ABI_MODULE(m_comm, c_a)" not in h
    assert "F2C_ABI_MODULE(m_comm, c_a)" not in cpp
    assert "using namespace f2c_mod::m_comm;" in cpp


@pytest.mark.compiler_integration
def test_bidirectional_fortran_cpp_abi_roundtrip(tmp_path: Path) -> None:
    """Fortran producer/consumer + C++ producer/consumer link and share exact module storage."""
    if not (shutil.which("gfortran") and shutil.which("g++")):
        pytest.skip("gfortran or g++ not available")

    # 1) C++ producer (m_cpp) + Fortran consumer, and Fortran producer (m_ftn) + C++ consumer.
    cpp_mod_f90 = tmp_path / "m_cpp.f90"
    cpp_mod_f90.write_text(
        """\
module m_cpp
  integer :: x = 10
  integer :: y = 20
end module m_cpp
""",
        encoding="utf-8",
    )
    ftn_mod_f90 = tmp_path / "m_ftn.f90"
    ftn_mod_f90.write_text(
        """\
module m_ftn
  integer :: z = 100
end module m_ftn

subroutine ftn_step()
  use m_cpp
  use m_ftn
  x = x + 5
  z = z + y
end subroutine ftn_step
""",
        encoding="utf-8",
    )
    cpp_user_f90 = tmp_path / "cpp_user.f90"
    cpp_user_f90.write_text(
        """\
subroutine cpp_step(out_x, out_z)
  use m_cpp, only: my_x => x, y
  use m_ftn
  integer, intent(out) :: out_x, out_z
  my_x = my_x + y
  out_x = my_x
  out_z = z
end subroutine cpp_step
""",
        encoding="utf-8",
    )

    # Transpile m_cpp.f90 and cpp_user.f90 (keeping m_ftn.f90 as native Fortran!).
    ctx, res = _transpile_files([cpp_mod_f90, cpp_user_f90])
    assert res.ok, res.diagnostics.errors()

    for fpath in (cpp_mod_f90, cpp_user_f90):
        em = ctx._emitted[str(fpath)]
        (tmp_path / f"{fpath.stem}.h").write_text(em["h"], encoding="utf-8")
        (tmp_path / f"{fpath.stem}.cpp").write_text(em["cpp"], encoding="utf-8")

    driver_f90 = tmp_path / "driver.f90"
    driver_f90.write_text(
        """\
program main
  use m_cpp
  use m_ftn
  implicit none
  integer :: ox, oz
  call ftn_step()
  call cpp_step(ox, oz)
  if (x /= 35 .or. ox /= 35 .or. z /= 120 .or. oz /= 120) stop 1
  print *, "PASS", ox, oz
end program main
""",
        encoding="utf-8",
    )

    inc_dir = Path(__file__).resolve().parents[2] / "src" / "alforce"
    subprocess.run(
        ["gfortran", "-fsyntax-only", "-J", str(tmp_path), str(cpp_mod_f90)],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["gfortran", "-c", str(ftn_mod_f90), "-I", str(tmp_path), "-o", str(tmp_path / "m_ftn.o")],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            str(tmp_path / "m_cpp.cpp"),
            "-I", str(tmp_path), "-I", str(inc_dir),
            "-o", str(tmp_path / "m_cpp.o"),
        ],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            str(tmp_path / "cpp_user.cpp"),
            "-I", str(tmp_path), "-I", str(inc_dir),
            "-o", str(tmp_path / "cpp_user.o"),
        ],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        [
            "gfortran",
            str(driver_f90),
            str(tmp_path / "m_ftn.o"),
            str(tmp_path / "m_cpp.o"),
            str(tmp_path / "cpp_user.o"),
            "-I", str(tmp_path),
            "-lstdc++",
            "-o", str(tmp_path / "prog"),
        ],
        cwd=tmp_path,
        check=True,
    )
    run = subprocess.run(
        [str(tmp_path / "prog")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "PASS" in run.stdout


@pytest.mark.compiler_integration
def test_external_module_included_via_two_consumer_headers_compiles(tmp_path: Path) -> None:
    """Two consumers of an external module can both be included in one TU without redefinition."""
    if not shutil.which("g++"):
        pytest.skip("g++ not available")

    ext_mod = tmp_path / "ext_shared.f90"
    ext_mod.write_text(
        "module ext_shared\n  integer :: elgp = 4\nend module ext_shared\n",
        encoding="utf-8",
    )
    callee = tmp_path / "callee.f90"
    callee.write_text(
        "subroutine my_callee()\n  use ext_shared, only: elgp\n  elgp = elgp + 1\nend subroutine my_callee\n",
        encoding="utf-8",
    )
    caller = tmp_path / "caller.f90"
    caller.write_text(
        "subroutine my_caller()\n  use ext_shared, only: elgp\n  call my_callee()\n  elgp = elgp + 2\nend subroutine my_caller\n",
        encoding="utf-8",
    )

    ctx, res = _transpile_files([callee, caller])
    assert res.ok, res.diagnostics.errors()
    for fpath in (callee, caller):
        em = ctx._emitted[str(fpath)]
        (tmp_path / f"{fpath.stem}.h").write_text(em["h"], encoding="utf-8")
        (tmp_path / f"{fpath.stem}.cpp").write_text(em["cpp"], encoding="utf-8")

    inc_dir = Path(__file__).resolve().parents[2] / "src" / "alforce"
    subprocess.run(
        [
            "g++", "-std=c++17", "-fsyntax-only",
            str(tmp_path / "caller.cpp"),
            "-I", str(tmp_path), "-I", str(inc_dir),
        ],
        cwd=tmp_path,
        check=True,
    )


def test_module_common_interleaved_array_falls_back_to_inline_auto(tmp_path: Path) -> None:
    """Non-contiguous scalar offsets (interleaved array) fall back to ``inline auto&`` without F2C_ABI_MODULE."""
    src = tmp_path / "mod_common_gap.f90"
    src.write_text(
        """\
module m_gap
  integer :: s1, arr(4), s2
  common /blk_gap/ s1, arr, s2
end module m_gap

subroutine use_gap()
  use m_gap
  s2 = s1 + 1
end subroutine use_gap
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([src])
    assert res.ok, res.diagnostics.errors()
    h = ctx._emitted[str(src)]["h"]
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "struct _f2c_common_blk_gap_" not in h
    assert "inline auto& s1 = *reinterpret_cast<f2c_i4*>(::blk_gap_);" in h
    assert "inline auto& s2 = *reinterpret_cast<f2c_i4*>(::blk_gap_ + 20);" in h
    assert "F2C_ABI_MODULE(m_gap, s1)" not in h
    assert "F2C_ABI_MODULE(m_gap, s1)" not in cpp


@pytest.mark.compiler_integration
def test_module_common_scalar_data_init_compiles_and_runs(tmp_path: Path) -> None:
    """Module COMMON scalar initialized by DATA uses ``f2c_mod::`` and runs cleanly."""
    if not shutil.which("g++"):
        pytest.skip("g++ not available")

    src = tmp_path / "mod_common_data.f90"
    src.write_text(
        """\
module m_cdata
  integer :: c1, c2
  common /blk_d/ c1, c2
  data c1 /42/, c2 /99/
end module m_cdata

program main
  use m_cdata
  if (c1 /= 42 .or. c2 /= 99) stop 1
  print *, "PASS", c1, c2
end program main
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([src])
    assert res.ok, res.diagnostics.errors()
    em = ctx._emitted[str(src)]
    (tmp_path / "mod_common_data.h").write_text(em["h"], encoding="utf-8")
    (tmp_path / "mod_common_data.cpp").write_text(em["cpp"], encoding="utf-8")

    inc_dir = Path(__file__).resolve().parents[2] / "src" / "alforce"
    shim = tmp_path / "main_shim.cpp"
    shim.write_text('extern "C" void MAIN__();\nint main() { MAIN__(); return 0; }\n', encoding="utf-8")
    subprocess.run(
        [
            "g++", "-std=c++17",
            str(tmp_path / "mod_common_data.cpp"),
            str(shim),
            "-I", str(tmp_path), "-I", str(inc_dir),
            "-o", str(tmp_path / "prog_cdata"),
        ],
        cwd=tmp_path,
        check=True,
    )
    run = subprocess.run([str(tmp_path / "prog_cdata")], cwd=tmp_path, capture_output=True, text=True, check=True)
    assert "PASS" in run.stdout


@pytest.mark.compiler_integration
def test_module_common_bidirectional_fortran_cpp_and_clean_elf(tmp_path: Path) -> None:
    """Converted module with COMMON /blk/ links with native Fortran and emits zero extra ELF symbols."""
    if not (shutil.which("gfortran") and shutil.which("g++")):
        pytest.skip("gfortran or g++ not available")

    mod_f90 = tmp_path / "m_cb_bi.f90"
    mod_f90.write_text(
        """\
module m_cb_bi
  integer :: a, b
  common /blk_bi/ a, b
end module m_cb_bi
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([mod_f90])
    assert res.ok, res.diagnostics.errors()
    em = ctx._emitted[str(mod_f90)]
    (tmp_path / "m_cb_bi.h").write_text(em["h"], encoding="utf-8")
    (tmp_path / "m_cb_bi.cpp").write_text(em["cpp"], encoding="utf-8")

    inc_dir = Path(__file__).resolve().parents[2] / "src" / "alforce"
    subprocess.run(
        [
            "g++", "-std=c++17", "-O3", "-c",
            str(tmp_path / "m_cb_bi.cpp"),
            "-I", str(tmp_path), "-I", str(inc_dir),
            "-o", str(tmp_path / "m_cb_bi.o"),
        ],
        cwd=tmp_path,
        check=True,
    )
    nm_out = subprocess.check_output(["nm", "-C", str(tmp_path / "m_cb_bi.o")], text=True)
    assert "blk_bi_" in nm_out
    assert "__m_cb_bi_MOD_" not in nm_out
    if shutil.which("readelf"):
        sec_out = subprocess.check_output(["readelf", "-S", str(tmp_path / "m_cb_bi.o")], text=True)
        assert ".init_array" not in sec_out

    driver_f90 = tmp_path / "driver_bi.f90"
    driver_f90.write_text(
        """\
program main
  use m_cb_bi
  a = 11
  b = 22
  if (a + b /= 33) stop 1
  print *, "PASS"
end program main
""",
        encoding="utf-8",
    )
    subprocess.run(["gfortran", "-fsyntax-only", "-J", str(tmp_path), str(mod_f90)], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "gfortran",
            str(driver_f90),
            str(tmp_path / "m_cb_bi.o"),
            "-I", str(tmp_path),
            "-lstdc++",
            "-o", str(tmp_path / "prog_bi"),
        ],
        cwd=tmp_path,
        check=True,
    )
    run = subprocess.run([str(tmp_path / "prog_bi")], cwd=tmp_path, capture_output=True, text=True, check=True)
    assert "PASS" in run.stdout


def test_auto_reference_preserves_lvalue_vs_rvalue() -> None:
    """``CppReferenceType(auto)`` emits ``auto &&`` for rvalue refs and ``auto &`` for lvalue refs."""
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppReferenceType
    from alforce.cpp_ir.emitter import _emit_statement
    from alforce.cpp_ir.expressions import CppVariableRef
    from alforce.cpp_ir.nodes import CppVarDecl

    lines: list[str] = []
    _emit_statement(
        CppVarDecl(
            name="rref",
            type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
            init_expr=CppVariableRef(name="x"),
        ),
        lines,
        1,
    )
    _emit_statement(
        CppVarDecl(
            name="lref",
            type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=False),
            init_expr=CppVariableRef(name="y"),
        ),
        lines,
        1,
    )
    assert lines == ["    auto &&rref = x;", "    auto &lref = y;"]


def test_use_module_with_namelist_and_accessibility_does_not_crash(tmp_path: Path) -> None:
    """USE of a module with PRIVATE/PUBLIC and NAMELIST reads ``acc.access`` without AttributeError."""
    src = tmp_path / "mod_nml_acc.f90"
    src.write_text(
        """\
module m_nml
  private
  integer :: x = 1
  namelist /my_nml/ x
  public :: x, my_nml
end module m_nml

subroutine read_nml()
  use m_nml
  x = x + 1
end subroutine read_nml
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([src])
    assert res.ok, res.diagnostics.errors()
    assert "using namespace f2c_mod::m_nml;" in ctx._emitted[str(src)]["cpp"]


@pytest.mark.compiler_integration
def test_module_common_decl_initializer_preserved_and_runs(tmp_path: Path) -> None:
    """Module COMMON scalar declaration initializers (e.g. ``integer :: logfil = 2``) run at startup."""
    if not shutil.which("g++"):
        pytest.skip("g++ not available")

    src = tmp_path / "mod_common_decl_init.f90"
    src.write_text(
        """\
module m_cinit
  integer :: logfil = 2, ndigit = 6
  common /dbg_init/ logfil, ndigit
end module m_cinit

program main
  use m_cinit
  if (logfil /= 2 .or. ndigit /= 6) stop 1
  print *, "PASS", logfil, ndigit
end program main
""",
        encoding="utf-8",
    )
    ctx, res = _transpile_files([src])
    assert res.ok, res.diagnostics.errors()
    em = ctx._emitted[str(src)]
    assert "f2c_mod::m_cinit::logfil = 2;" in em["cpp"]
    assert "f2c_mod::m_cinit::ndigit = 6;" in em["cpp"]
    (tmp_path / "mod_common_decl_init.h").write_text(em["h"], encoding="utf-8")
    (tmp_path / "mod_common_decl_init.cpp").write_text(em["cpp"], encoding="utf-8")

    inc_dir = Path(__file__).resolve().parents[2] / "src" / "alforce"
    shim = tmp_path / "main_shim.cpp"
    shim.write_text('extern "C" void MAIN__();\nint main() { MAIN__(); return 0; }\n', encoding="utf-8")
    subprocess.run(
        [
            "g++", "-std=c++17",
            str(tmp_path / "mod_common_decl_init.cpp"),
            str(shim),
            "-I", str(tmp_path), "-I", str(inc_dir),
            "-o", str(tmp_path / "prog_cinit"),
        ],
        cwd=tmp_path,
        check=True,
    )
    run = subprocess.run([str(tmp_path / "prog_cinit")], cwd=tmp_path, capture_output=True, text=True, check=True)
    assert "PASS" in run.stdout
