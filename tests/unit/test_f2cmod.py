"""Unit tests for persistent .f2cmod stripping, serialization, and index resolution."""

from __future__ import annotations

import os
import pytest
from pathlib import Path
import shutil
import subprocess
import sys

from alforce.hir.f2cmod import (
    build_f2cmod_artifact,
    extract_f2cmod_symbols,
    read_f2cmod,
    read_f2cmod_index,
    strip_source_program_for_f2cmod,
    write_f2cmod,
    write_f2cmod_index,
)
from alforce.hir.source_program_builder import source_program_from_data
from alforce.passes.infrastructure import PassContext
from alforce.passes.source_validation import SourceValidationPass
from tests.unit._helpers import parse_file_entry
def _parse_f90(tmp_path: Path, stem: str, src: str):
    p = tmp_path / f"{stem}.F90"
    p.write_text(src, encoding="utf-8")
    parsed = parse_file_entry(
        {"id": stem, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    return str(p), source_program_from_data(parsed["source_program"])


def test_strip_module_with_guards_tbp_and_body_passes_source_validation(tmp_path: Path) -> None:
    src = """\
module m_kinds
  use iso_fortran_env, only: int8, int32
  implicit none
#ifdef INT8
  integer, parameter :: IK = int8
#else
  integer, parameter :: IK = int32
#endif
  type :: base_t
    integer(IK) :: id = 0
  contains
    procedure :: step => step_impl
    generic :: run => step
  end type base_t
contains
  subroutine step_impl(me, n)
    class(base_t), intent(inout) :: me
    integer(IK), intent(in) :: n
    integer(IK) :: i, acc
    acc = 0
    do i = 1, n
      acc = acc + i * 2
    end do
    me%id = acc
  end subroutine step_impl
end module m_kinds
"""
    src_path, prog = _parse_f90(tmp_path, "m_kinds", src)
    stripped = strip_source_program_for_f2cmod(prog)
    assert len(stripped.nodes) < len(prog.nodes)

    ctx = PassContext.from_config({"int_width": 4, "real_width": 4})
    ctx.source_programs = [stripped]
    ctx.source_program = stripped
    res = SourceValidationPass().run(ctx, {"step": "parse", "files": []})
    assert res.ok, [d.message for d in res.diagnostics.errors()]

    art = build_f2cmod_artifact(src_path, "abc123", {"int_width": 4}, prog)
    mod_file = tmp_path / "mods" / "m_kinds.f2cmod"
    write_f2cmod(mod_file, art)
    assert mod_file.stat().st_size > 0
    loaded = read_f2cmod(mod_file)
    assert loaded.source_path == src_path
    assert loaded.source_sha256 == "abc123"
    assert loaded.defines_modules == ("m_kinds",)
    assert loaded.uses_modules == ()
    assert loaded.program == stripped


def test_strip_preserves_entry_common_and_block_data(tmp_path: Path) -> None:
    src = """\
subroutine outer_sub(x, y)
  implicit none
  integer :: x, y, tmp
  common /blk1/ tmp
  x = x + 1
  entry alt_entry(y)
  y = y + tmp
end subroutine outer_sub

block data init_blk
  implicit none
  integer :: tmp
  common /blk1/ tmp
  data tmp /42/
end block data init_blk
"""
    _p, prog = _parse_f90(tmp_path, "blk_entry", src)
    stripped = strip_source_program_for_f2cmod(prog)
    assert len(stripped.nodes) < len(prog.nodes)

    syms = extract_f2cmod_symbols(stripped)
    assert syms["defines_procs"] == ("alt_entry", "outer_sub")
    assert syms["defines_commons"] == ("blk1",)
    assert syms["is_block_data"] is True
    assert syms["has_program"] is False

    node_tags = {
        str(n.node_id.structural_path[1])
        for n in stripped.nodes
        if len(n.node_id.structural_path) > 1
    }
    assert "DataStmt" in node_tags


def test_f2cmod_index_transitive_use_common_and_proc_resolution(tmp_path: Path) -> None:
    p_c, prog_c = _parse_f90(tmp_path, "mod_c", "module mod_c\n  integer, parameter :: c = 1\nend module\n")
    p_b, prog_b = _parse_f90(tmp_path, "mod_b", "module mod_b\n  use mod_c\n  integer, parameter :: b = c + 1\nend module\n")
    p_a, prog_a = _parse_f90(tmp_path, "mod_a", "module mod_a\n  use mod_b\nend module\n")
    p_ext, prog_ext = _parse_f90(tmp_path, "ext_sub", "subroutine ext_sub(x)\n  integer :: x\n  common /shared/ k\n  x = k\nend subroutine\n")

    art_c = build_f2cmod_artifact(p_c, "hc", {}, prog_c)
    art_b = build_f2cmod_artifact(p_b, "hb", {}, prog_b)
    art_a = build_f2cmod_artifact(p_a, "ha", {}, prog_a)
    art_ext = build_f2cmod_artifact(p_ext, "he", {}, prog_ext)

    mod_dir = tmp_path / "f2cmods"
    write_f2cmod_index(
        mod_dir,
        [
            ("mod_c.f2cmod", art_c),
            ("mod_b.f2cmod", art_b),
            ("mod_a.f2cmod", art_a),
            ("ext_sub.f2cmod", art_ext),
        ],
    )
    idx = read_f2cmod_index(mod_dir)
    deps = idx.resolve_dependencies(
        uses={"mod_a"},
        common_names={"shared"},
        referenced_names={"ext_sub"},
        exclude_paths=set(),
    )
    assert set(deps) == {"mod_a.f2cmod", "mod_b.f2cmod", "mod_c.f2cmod", "ext_sub.f2cmod"}

    # Sharing a COMMON block alone must NOT pull in unrelated translation units.
    deps_common_only = idx.resolve_dependencies(
        uses=set(),
        common_names={"shared"},
        referenced_names=set(),
        exclude_paths=set(),
    )
    assert deps_common_only == []

    deps_excluding_a = idx.resolve_dependencies(
        uses={"mod_a"},
        common_names=set(),
        referenced_names=set(),
        exclude_paths={p_a},
    )
    assert deps_excluding_a == []


@pytest.mark.compiler_integration
def test_separate_compilation_via_mod_dir_matches_gfortran(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]

    lib_dir = tmp_path / "lib"
    app_dir = tmp_path / "app"
    mod_dir = tmp_path / "mods"
    out_mod = tmp_path / "out_mod"
    out_app = tmp_path / "out_app"
    lib_dir.mkdir()
    app_dir.mkdir()

    mod_src = lib_dir / "mod_a.F90"
    mod_src.write_text(
        """\
module mod_a
  implicit none
#ifdef USE_DBL
  integer, parameter :: WP = 8
#else
  integer, parameter :: WP = 4
#endif
  type :: base_t
    integer :: val = 10
  contains
    procedure :: get_val => base_get_val
    generic :: read_val => get_val
  end type base_t
  type, extends(base_t) :: child_t
    integer :: extra = 5
  contains
    procedure :: get_val => child_get_val
  end type child_t
contains
  integer function base_get_val(this)
    class(base_t), intent(in) :: this
    base_get_val = this%val
  end function base_get_val
  integer function child_get_val(this)
    class(child_t), intent(in) :: this
    child_get_val = this%val + this%extra
  end function child_get_val
  subroutine add_scale(a, b, out)
    real(WP), intent(in) :: a, b
    real(WP), intent(out) :: out
    out = a + 2.0_WP * b
  end subroutine add_scale
end module mod_a
""",
        encoding="utf-8",
    )

    app_src = app_dir / "consumer.F90"
    app_src.write_text(
        """\
program consumer
  use mod_a
  implicit none
  type(child_t) :: c
  real(WP) :: res
  c%val = 20
  c%extra = 7
  call add_scale(1.5_WP, 2.25_WP, res)
  print *, c%read_val(), nint(res)
end program consumer
""",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "src")

    res_mod = subprocess.run(
        [
            sys.executable,
            "-m",
            "alforce.pipeline",
            str(mod_src),
            "--mod-dir",
            str(mod_dir),
            "--output-dir",
            str(out_mod),
            "--work-dir",
            str(tmp_path / "work_mod"),
            "--quiet",
        ],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_mod.returncode == 0, res_mod.stderr + res_mod.stdout
    assert (mod_dir / "mod_a.f2cmod").is_file()

    res_app = subprocess.run(
        [
            sys.executable,
            "-m",
            "alforce.pipeline",
            str(app_src),
            "--mod-dir",
            str(mod_dir),
            "--output-dir",
            str(out_app),
            "--work-dir",
            str(tmp_path / "work_app"),
            "--quiet",
        ],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_app.returncode == 0, res_app.stderr + res_app.stdout

    gxx = shutil.which("g++")
    gfortran = shutil.which("gfortran")
    if gxx and gfortran:
        cpp_bin = tmp_path / "app_cpp.exe"
        gf_bin = tmp_path / "app_gf.exe"
        res_gxx = subprocess.run(
            [
                gxx,
                "-std=c++17",
                "-I",
                str(out_app),
                "-I",
                str(out_mod),
                str(out_mod / "mod_a.cpp"),
                str(out_app / "consumer.cpp"),
                "-o",
                str(cpp_bin),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gxx.returncode == 0, res_gxx.stderr + res_gxx.stdout

        res_gf = subprocess.run(
            [gfortran, "-J", str(tmp_path), str(mod_src), str(app_src), "-o", str(gf_bin)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gf.returncode == 0, res_gf.stderr + res_gf.stdout

        run_cpp = subprocess.run([str(cpp_bin)], capture_output=True, text=True, check=True)
        run_gf = subprocess.run([str(gf_bin)], capture_output=True, text=True, check=True)
        assert run_cpp.stdout.split() == run_gf.stdout.split()


@pytest.mark.compiler_integration
def test_preloaded_f2cmod_and_session_has_program_override(tmp_path: Path) -> None:
    from alforce.passes.ast_to_hir import FortranASTToHIRPass
    from alforce.passes.scope_collect import ScopeCollectPass

    prov_path, prov_prog = _parse_f90(
        tmp_path,
        "prov",
        """\
subroutine bump(v)
  integer, intent(inout) :: v
  integer :: acc
  common /blk/ acc
  v = v + acc
end subroutine bump
""",
    )
    prov_art = build_f2cmod_artifact(
        source_path=prov_path,
        source_sha256="prov",
        flags={"compiler": "gfortran", "int_width": 4, "real_width": 8},
        program=prov_prog,
    )
    prov_f2cmod = tmp_path / "prov.f2cmod"
    write_f2cmod(prov_f2cmod, prov_art)

    user_path, user_prog = _parse_f90(
        tmp_path,
        "user",
        """\
subroutine driver()
  integer :: acc, x
  common /blk/ acc
  external bump
  x = 1
  call bump(x)
end subroutine driver
""",
    )

    ctx = PassContext()
    ctx.preloaded_f2cmod_paths = (str(prov_f2cmod),)
    ctx.session_has_program_override = True
    ctx._live_source_programs = {"user": user_prog}
    parse_result = {
        "files": [
            {"id": "user", "status": "ok", "source_path": user_path, "flags": {}},
        ]
    }
    r1 = FortranASTToHIRPass().run(ctx, parse_result)
    assert r1.ok, r1.diagnostics.report()
    assert len(ctx.source_programs) == 2
    assert len(ctx.external_module_file_ids) == 1

    r2 = ScopeCollectPass().run(ctx, parse_result)
    assert r2.ok, r2.diagnostics.report()
    assert ctx.mixed_build is False


@pytest.mark.compiler_integration
def test_batched_transpilation_modules_common_external_matches_gfortran(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    src_dir = tmp_path / "src"
    out_dir = tmp_path / "out"
    work_dir = tmp_path / "work"
    src_dir.mkdir()

    mod_base = src_dir / "mod_base.F90"
    mod_base.write_text(
        """\
module mod_base
  implicit none
  integer, parameter :: BASE_BIAS = 3
  type :: pair_t
    integer :: a = 1
    integer :: b = 2
  end type pair_t
end module mod_base
""",
        encoding="utf-8",
    )

    mod_mid = src_dir / "mod_mid.F90"
    mod_mid.write_text(
        """\
module mod_mid
  use mod_base
  implicit none
contains
  integer function pair_sum(p)
    type(pair_t), intent(in) :: p
    pair_sum = p%a + p%b + BASE_BIAS
  end function pair_sum
end module mod_mid
""",
        encoding="utf-8",
    )

    common_init = src_dir / "common_init.f90"
    common_init.write_text(
        """\
block data init_blk
  integer :: acc
  common /shared/ acc
  data acc /10/
end block data init_blk
""",
        encoding="utf-8",
    )

    ext_helper = src_dir / "ext_helper.f90"
    ext_helper.write_text(
        """\
subroutine ext_add(v)
  integer, intent(inout) :: v
  integer :: acc
  common /shared/ acc
  v = v + acc
end subroutine ext_add
""",
        encoding="utf-8",
    )

    main_prog = src_dir / "main_prog.F90"
    main_prog.write_text(
        """\
program main_prog
  use mod_mid
  implicit none
  integer :: acc, total
  common /shared/ acc
  external ext_add
  type(pair_t) :: p
  p%a = 4
  p%b = 5
  total = pair_sum(p)
  call ext_add(total)
  print *, total, acc
end program main_prog
""",
        encoding="utf-8",
    )

    srcs = [mod_base, mod_mid, common_init, ext_helper, main_prog]
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "src")

    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "alforce.pipeline",
            *[str(s) for s in srcs],
            "--batch-size",
            "2",
            "--output-dir",
            str(out_dir),
            "--work-dir",
            str(work_dir),
            "--quiet",
        ],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr + res.stdout
    assert (work_dir / ".f2cmod" / "mod_base.f2cmod").is_file()
    assert (work_dir / ".f2cmod" / "mod_mid.f2cmod").is_file()
    assert (work_dir / "parse.json").is_file()
    assert (work_dir / "generate.json").is_file()
    assert (out_dir / "common_blocks.h").is_file()

    gxx = shutil.which("g++")
    gfortran = shutil.which("gfortran")
    if gxx and gfortran:
        cpp_files = [
            out_dir / "mod_base.cpp",
            out_dir / "mod_mid.cpp",
            out_dir / "common_init.cpp",
            out_dir / "ext_helper.cpp",
            out_dir / "main_prog.cpp",
        ]
        if (out_dir / "common_blocks.cpp").is_file():
            cpp_files.append(out_dir / "common_blocks.cpp")
        cpp_bin = tmp_path / "batched_cpp.exe"
        gf_bin = tmp_path / "batched_gf.exe"
        res_gxx = subprocess.run(
            [gxx, "-std=c++17", "-I", str(out_dir), *[str(c) for c in cpp_files], "-o", str(cpp_bin)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gxx.returncode == 0, res_gxx.stderr + res_gxx.stdout

        res_gf = subprocess.run(
            [gfortran, "-J", str(tmp_path), *[str(s) for s in srcs], "-o", str(gf_bin)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gf.returncode == 0, res_gf.stderr + res_gf.stdout

        run_cpp = subprocess.run([str(cpp_bin)], capture_output=True, text=True, check=True)
        run_gf = subprocess.run([str(gf_bin)], capture_output=True, text=True, check=True)
        assert run_cpp.stdout.split() == run_gf.stdout.split()


@pytest.mark.compiler_integration
def test_batched_transpilation_external_entry_prototype_links(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    src_dir = tmp_path / "src"
    out_dir = tmp_path / "out"
    work_dir = tmp_path / "work"
    src_dir.mkdir()

    provider = src_dir / "prov_entry.f"
    provider.write_text(
        """\
      SUBROUTINE PRIMARY_SUB(A, B)
      INTEGER A, B
      B = A + 1
      RETURN
      ENTRY ALT_ENTRY(A, B)
      B = A + 10
      RETURN
      END
""",
        encoding="utf-8",
    )

    caller = src_dir / "caller_entry.f"
    caller.write_text(
        """\
      PROGRAM CALLER_ENTRY
      INTEGER X, Y
      X = 5
      CALL ALT_ENTRY(X, Y)
      PRINT *, Y
      END
""",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root / "src")
    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "alforce.pipeline",
            str(provider),
            str(caller),
            "--batch-size",
            "1",
            "--output-dir",
            str(out_dir),
            "--work-dir",
            str(work_dir),
            "--quiet",
        ],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr + res.stdout
    caller_cpp = (out_dir / "caller_entry.cpp").read_text(encoding="utf-8")
    assert "alt_entry" in caller_cpp

    gxx = shutil.which("g++")
    gfortran = shutil.which("gfortran")
    if gxx and gfortran:
        cpp_bin = tmp_path / "entry_cpp.exe"
        gf_bin = tmp_path / "entry_gf.exe"
        res_gxx = subprocess.run(
            [
                gxx,
                "-std=c++17",
                "-I",
                str(out_dir),
                str(out_dir / "prov_entry.cpp"),
                str(out_dir / "caller_entry.cpp"),
                "-o",
                str(cpp_bin),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gxx.returncode == 0, res_gxx.stderr + res_gxx.stdout
        res_gf = subprocess.run(
            [gfortran, "-J", str(tmp_path), str(provider), str(caller), "-o", str(gf_bin)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gf.returncode == 0, res_gf.stderr + res_gf.stdout
        assert (
            subprocess.run([str(cpp_bin)], capture_output=True, text=True, check=True).stdout.split()
            == subprocess.run([str(gf_bin)], capture_output=True, text=True, check=True).stdout.split()
        )


@pytest.mark.compiler_integration
def test_f2cmod_interface_char_return_lengths(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    iface_src = tmp_path / "iface_char_mod.f90"
    impl_src = tmp_path / "char_impl.f90"
    app_src = tmp_path / "app_char.f90"

    iface_src.write_text(
        """\
module iface_char_mod
  interface
    function echo_same(s) result(r)
      character(len=*), intent(in) :: s
      character(len=len(s)) :: r
    end function echo_same
    function fixed8(s) result(r)
      character(len=*), intent(in) :: s
      character(len=8) :: r
    end function fixed8
  end interface
end module iface_char_mod
""",
        encoding="utf-8",
    )
    impl_src.write_text(
        """\
function echo_same(s) result(r)
  character(len=*), intent(in) :: s
  character(len=len(s)) :: r
  r = s
end function echo_same

function fixed8(s) result(r)
  character(len=*), intent(in) :: s
  character(len=8) :: r
  r = s
end function fixed8
""",
        encoding="utf-8",
    )
    app_src.write_text(
        """\
program app_char
  use iface_char_mod
  character(len=16) :: line, out1, out2
  line = 'SOL MODES CEND  '
  out1 = echo_same(line)
  out2 = fixed8('ABCDEFGH')
  print '(A,1X,A,1X,A)', trim(out1), trim(echo_same('HELLO')), trim(out2)
end program app_char
""",
        encoding="utf-8",
    )

    mod_dir = tmp_path / "mods"
    out_iface = tmp_path / "out_iface"
    out_impl = tmp_path / "out_impl"
    out_app = tmp_path / "out_app"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root / "src")

    for idx, (src_p, out_p) in enumerate(((iface_src, out_iface), (impl_src, out_impl), (app_src, out_app))):
        res = subprocess.run(
            [
                sys.executable,
                "-m",
                "alforce.pipeline",
                str(src_p),
                "--mod-dir",
                str(mod_dir),
                "--output-dir",
                str(out_p),
                "--work-dir",
                str(tmp_path / f"work_{idx}"),
                "--quiet",
            ],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr + res.stdout

    app_cpp = (out_app / "app_char.cpp").read_text(encoding="utf-8")
    assert "f2c::call_char_ret<8>(" in app_cpp
    assert "f2c::call_char_ret(" in app_cpp

    gxx = shutil.which("g++")
    gfortran = shutil.which("gfortran")
    if gxx and gfortran:
        cpp_bin = tmp_path / "char_cpp.exe"
        gf_bin = tmp_path / "char_gf.exe"
        res_gxx = subprocess.run(
            [
                gxx,
                "-std=c++17",
                "-I",
                str(out_app),
                "-I",
                str(out_iface),
                str(out_iface / "iface_char_mod.cpp"),
                str(out_impl / "char_impl.cpp"),
                str(out_app / "app_char.cpp"),
                "-o",
                str(cpp_bin),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gxx.returncode == 0, res_gxx.stderr + res_gxx.stdout
        res_gf = subprocess.run(
            [gfortran, "-J", str(tmp_path), str(iface_src), str(impl_src), str(app_src), "-o", str(gf_bin)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res_gf.returncode == 0, res_gf.stderr + res_gf.stdout
        assert (
            subprocess.run([str(cpp_bin)], capture_output=True, text=True, check=True).stdout.split()
            == subprocess.run([str(gf_bin)], capture_output=True, text=True, check=True).stdout.split()
        )


def test_read_f2cmod_rejects_legacy_pickle_payload(tmp_path: Path) -> None:
    import pickle
    import zlib
    from alforce.hir.f2cmod import _F2CMOD_MAGIC

    legacy_path = tmp_path / "legacy.f2cmod"
    legacy_path.write_bytes(b"F2CM\x00\x02" + zlib.compress(pickle.dumps({"bad": True})))
    with pytest.raises(ValueError, match="Unsupported .f2cmod header"):
        read_f2cmod(legacy_path)

    forged_path = tmp_path / "forged.f2cmod"
    forged_path.write_bytes(_F2CMOD_MAGIC + zlib.compress(pickle.dumps({"bad": True})))
    with pytest.raises(ValueError):
        read_f2cmod(forged_path)


def test_read_f2cmod_rejects_decompression_bomb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import zlib
    import alforce.hir.f2cmod as f2cmod_mod

    monkeypatch.setattr(f2cmod_mod, "_MAX_F2CMOD_UNCOMPRESSED_BYTES", 1024)
    bomb_path = tmp_path / "bomb.f2cmod"
    bomb_path.write_bytes(f2cmod_mod._F2CMOD_MAGIC + zlib.compress(b"x" * 4096))
    with pytest.raises(ValueError, match="exceeds"):
        read_f2cmod(bomb_path)


def test_strip_fixed_form_multiline_string_continuation_roundtrip(tmp_path: Path) -> None:
    src = (
        "      MODULE m_cont\n"
        "      CONTAINS\n"
        "      SUBROUTINE sub_fmt()\n"
        "      WRITE(*, 100)\n"
        " 100  FORMAT('hello\n"
        "     & world')\n"
        "      END SUBROUTINE sub_fmt\n"
        "      SUBROUTINE sub_after(x)\n"
        "      INTEGER :: x\n"
        "      x = x + 1\n"
        "      END SUBROUTINE sub_after\n"
        "      END MODULE m_cont\n"
    )
    p = tmp_path / "m_cont.f"
    p.write_text(src, encoding="utf-8")
    parsed = parse_file_entry({"id": "m_cont", "path": str(p), "flags": {}}, [str(tmp_path)], "gfortran")
    assert parsed["status"] == "ok", parsed.get("errors")
    prog = source_program_from_data(parsed["source_program"])

    stripped = strip_source_program_for_f2cmod(prog)
    assert len(stripped.nodes) < len(prog.nodes)

    ctx = PassContext.from_config({"int_width": 4, "real_width": 4})
    ctx.source_programs = [stripped]
    ctx.source_program = stripped
    res = SourceValidationPass().run(ctx, {"step": "parse", "files": []})
    assert res.ok, [d.message for d in res.diagnostics.errors()]

    art = build_f2cmod_artifact(str(p), "sha_cont", {"int_width": 4}, prog)
    mod_file = tmp_path / "m_cont.f2cmod"
    write_f2cmod(mod_file, art)
    loaded = read_f2cmod(mod_file)
    assert loaded.program == stripped
