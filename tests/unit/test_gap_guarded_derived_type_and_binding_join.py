"""Tests for guarded multi-definition derived types and inline type-binding choices.

Provenance:
  - benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
  - benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
  - benchmark/016-json-fortran/json-fortran/src/json_macros.inc
  - benchmark/016-json-fortran/json-fortran/test/jf_test_01.F90

Root causes:
  1. SemanticBuilder.resolve_derived_type_in_scope() returns only the first
     CollectedDerivedTypeRecord even when a derived type has distinct guarded
     definitions across preprocessor arms, so _solve_decls attaches only that
     one TypeID under the full arm guard and StorageLifecyclePlanPass reports
     E_STORAGE_LAYOUT on the uncovered subdomain.
  2. ProductionMachine._join_return_port_choices() refuses to pop a redundant
     sole_live_choice with >1 declared alternatives, leaving nested choices
     like MAYBEWRAP(...) inside #ifndef REAL32 unjoined and duplicating the
     entire enclosing Module / TypeDeclaration exponentially.
  3. TypeDeclFrame parses PROCEDURE/GENERIC bindings inline instead of as
     child statements, so inline macro choices fork the entire TypeDeclaration,
     and poly_bindings<T>::table() must emit guarded bindings under #if so
     conditional procedures like wrap_* are neither referenced when undefined
     nor duplicated across macro arms.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from alforce.parser.source_parse import parse_file_to_source_program
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_multi_file_pipeline(files: list[Path], include_dirs: list[str] | None = None):
    parsed_files = []
    for path in files:
        parsed = parse_source_file(path, include_dirs=include_dirs or [])
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(
        ctx,
        {"step": "parse", "files": parsed_files},
        fail_fast=False,
    )
    return ctx, res


def _write_emitted_and_compile(
    tmp_path: Path,
    ctx: PassContext,
    sources: list[Path],
    defines_list: list[list[str]],
) -> None:
    emitted_cpp: list[Path] = []
    for src in sources:
        emitted = ctx._emitted[str(src)]
        stem = src.stem
        if emitted.get("h"):
            (tmp_path / f"{stem}.h").write_text(emitted["h"], encoding="utf-8")
        cpp = tmp_path / f"{stem}.cpp"
        cpp.write_text(emitted["cpp"], encoding="utf-8")
        emitted_cpp.append(cpp)

    for defines in defines_list:
        tag = "_".join(d.lstrip("-") for d in defines) or "default"
        for cpp in emitted_cpp:
            obj = tmp_path / f"{cpp.stem}_{tag}.o"
            cmd = [
                "g++", "-std=c++17", "-c",
                f"-I{tmp_path}",
                f"-I{REPO_ROOT / 'src' / 'alforce'}",
                *defines,
                str(cpp),
                "-o", str(obj),
            ]
            check = subprocess.run(cmd, capture_output=True, text=True)
            assert check.returncode == 0, f"g++ failed for {cpp.name} {defines}:\n{check.stderr}"


def test_guarded_derived_type_two_definitions_layout_and_lowering(tmp_path: Path) -> None:
    m_src = tmp_path / "m.F90"
    m_src.write_text(
        "module m\n"
        "#ifdef FOO\n"
        "  type :: t\n"
        "    integer :: x\n"
        "  end type t\n"
        "#else\n"
        "  type :: t\n"
        "    real(8) :: y\n"
        "  end type t\n"
        "#endif\n"
        "end module m\n",
        encoding="utf-8",
    )
    u_src = tmp_path / "u.F90"
    u_src.write_text(
        "subroutine use_t()\n"
        "  use m\n"
        "  type(t) :: v\n"
        "end subroutine use_t\n",
        encoding="utf-8",
    )

    ctx, res = _run_multi_file_pipeline([m_src, u_src])
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    assert not any(d.code == "E_STORAGE_LAYOUT" for d in res.diagnostics.errors())

    _write_emitted_and_compile(
        tmp_path,
        ctx,
        [m_src, u_src],
        [[], ["-DFOO"]],
    )


def test_type_binding_inline_maybewrap_and_ifndef_stays_single_module_and_type(
    tmp_path: Path,
) -> None:
    inc = tmp_path / "json_macros.inc"
    inc.write_text(
        "#ifdef USE_UCS4\n"
        "#  define MAYBEWRAP(PROCEDURE) PROCEDURE , wrap_/**/PROCEDURE\n"
        "#else\n"
        "#  define MAYBEWRAP(PROCEDURE) PROCEDURE\n"
        "#endif\n",
        encoding="utf-8",
    )
    m_src = tmp_path / "m.F90"
    m_src.write_text(
        "module m\n"
        '#include "json_macros.inc"\n'
        "  type, public :: t\n"
        "    integer :: x\n"
        "  contains\n"
        "    procedure :: MAYBEWRAP(f1)\n"
        "    generic, public :: get => MAYBEWRAP(f1), &\n"
        "#ifndef REAL32\n"
        "      MAYBEWRAP(f2), &\n"
        "#endif\n"
        "      f3\n"
        "  end type t\n"
        "  interface t\n"
        "    module procedure MAYBEWRAP(f1), &\n"
        "#ifndef REAL32\n"
        "      MAYBEWRAP(f2), &\n"
        "#endif\n"
        "      f3\n"
        "  end interface t\n"
        "contains\n"
        "  subroutine f1(this, a)\n"
        "    class(t) :: this\n"
        "    integer :: a\n"
        "  end subroutine f1\n"
        "#ifdef USE_UCS4\n"
        "  subroutine wrap_f1(this, a)\n"
        "    class(t) :: this\n"
        "    character(len=*) :: a\n"
        "  end subroutine wrap_f1\n"
        "#endif\n"
        "#ifndef REAL32\n"
        "  subroutine f2(this, a)\n"
        "    class(t) :: this\n"
        "    real(4) :: a\n"
        "  end subroutine f2\n"
        "#ifdef USE_UCS4\n"
        "  subroutine wrap_f2(this, a)\n"
        "    class(t) :: this\n"
        "    logical :: a\n"
        "  end subroutine wrap_f2\n"
        "#endif\n"
        "#endif\n"
        "  subroutine f3(this, a)\n"
        "    class(t) :: this\n"
        "    real(8) :: a\n"
        "  end subroutine f3\n"
        "end module m\n",
        encoding="utf-8",
    )
    u_src = tmp_path / "u.F90"
    u_src.write_text(
        "subroutine caller()\n"
        "  use m\n"
        "  type(t) :: v\n"
        "  integer :: i\n"
        "  i = 1\n"
        "  call v%get(i)\n"
        "end subroutine caller\n",
        encoding="utf-8",
    )

    sp = parse_file_to_source_program(str(m_src), [str(tmp_path)], "gfortran")
    assert sp is not None
    modules = [
        n for n in sp.nodes
        if len(n.node_id.structural_path) > 1 and n.node_id.structural_path[1] == "Module"
    ]
    type_decls = [
        n for n in sp.nodes
        if len(n.node_id.structural_path) > 1 and n.node_id.structural_path[1] == "TypeDeclaration"
    ]
    assert len(modules) == 1, [n.node_id.structural_path for n in modules]
    assert len(type_decls) == 1, [n.node_id.structural_path for n in type_decls]

    ctx, res = _run_multi_file_pipeline([m_src, u_src], include_dirs=[str(tmp_path)])
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]

    hdr = ctx._emitted[str(m_src)]["h"]
    table_start = hdr.find("poly_bindings<")
    assert table_start != -1, f"expected poly_bindings specialization in header:\n{hdr}"
    table_end = hdr.find("}; }", table_start)
    table_block = hdr[table_start:table_end]
    assert table_block.count('{"f1",') == 1, table_block
    depth = 0
    for line in table_block.splitlines():
        s = line.strip()
        if s.startswith("#if"):
            depth += 1
        elif s.startswith("#endif"):
            depth -= 1
        elif "wrap_f1" in s:
            assert depth > 0, f"wrap_f1 must be guarded by #if in poly_bindings:\n{table_block}"

    _write_emitted_and_compile(
        tmp_path,
        ctx,
        [m_src, u_src],
        [[], ["-DUSE_UCS4"], ["-DREAL32"], ["-DUSE_UCS4", "-DREAL32"]],
    )
