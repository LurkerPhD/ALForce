"""INQUIRE(POS=) and INQUIRE(SIZE=) must reach the generated C++ through Path A."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from src.ast_nodes import IoStatement
from src.cpp_ir.emitter import _emit_inquire as _emit_inquire_stmt
from src.cpp_ir.nodes import CppInquireStmt
from src.hir.source_model import SOURCE_AST_FIELD_REGISTRY, SourceSyntaxClass
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _emit_inquire(iq: CppInquireStmt) -> str:
    lines: list[str] = []
    _emit_inquire_stmt(iq, lines, 1)
    return "\n".join(lines)


def _convert(tmp_path: Path, code: str) -> str:
    src = tmp_path / "inq.f90"
    src.write_text(code, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": "inq", "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    return ctx._emitted[str(src)]["cpp"]


def test_source_and_ast_nodes_have_distinct_pos_and_size_output_fields() -> None:
    """INQUIRE outputs must NOT overload ``pos`` (the READ/WRITE stream-position input)."""
    ast_fields = {f.name for f in dataclasses.fields(IoStatement)}
    assert {"pos", "pos_var", "size_var"} <= ast_fields
    src_fields = set(SOURCE_AST_FIELD_REGISTRY[SourceSyntaxClass.IOSTATEMENT])
    assert {"pos", "pos_var", "size_var"} <= src_fields


def test_cpp_inquire_stmt_carries_pos_and_size() -> None:
    names = {f.name for f in dataclasses.fields(CppInquireStmt)}
    assert "pos_var" in names and "size_var" in names


def test_pipeline_lowers_pos_and_size_into_emitted_cpp(tmp_path: Path) -> None:
    cpp = _convert(
        tmp_path,
        "program gapsize\n"
        "  implicit none\n"
        "  integer :: ipos, isz\n"
        "  inquire(unit=6, pos=ipos, size=isz)\n"
        "end program gapsize\n",
    )
    assert ".pos(ipos)" in cpp, cpp
    assert ".size(isz)" in cpp, cpp


def test_pipeline_still_handles_exist_and_opened_without_inventing_pos_or_size(tmp_path: Path) -> None:
    cpp = _convert(
        tmp_path,
        "program gapsize2\n"
        "  implicit none\n"
        "  logical :: ex, op\n"
        "  inquire(unit=6, exist=ex, opened=op)\n"
        "end program gapsize2\n",
    )
    assert ".exist(ex)" in cpp and ".opened(op)" in cpp, cpp
    assert ".pos(" not in cpp and ".size(" not in cpp, cpp


def test_emitter_renders_pos_and_size() -> None:
    cpp = _emit_inquire(CppInquireStmt(unit="6", pos_var="ipos", size_var="isz"))
    assert ".pos(ipos)" in cpp, f"POS= not emitted: {cpp}"
    assert ".size(isz)" in cpp, f"SIZE= not emitted: {cpp}"


def test_emitter_does_not_invent_pos_or_size() -> None:
    cpp = _emit_inquire(CppInquireStmt(unit="6", exist_var="ex"))
    assert ".pos(" not in cpp and ".size(" not in cpp, cpp
