"""Tests for guarded specific/generic TBP binding resolution and poly_bindings pruning.

Provenance:
  - benchmark/016-json-fortran/json-fortran/src/json_value_module.F90
  - benchmark/016-json-fortran/json-fortran/src/json_macros.inc

Root causes:
  1. SemanticBuilder.resolve_type_binding() returns only the first matching
     non-generic CollectedTypeBindingRecord for a binding name. When a macro
     like MAYBEWRAP(P) emits P under both USE_UCS4 and !USE_UCS4, only the
     first arm's guard survives, causing _solve_tbp to reject the real binding
     under default (!USE_UCS4) builds and unconditionally dispatch to wrap_*.
  2. SemanticBuilder.resolve_type_binding() merges generic binding members
     without recording per-member guards, so a generic member declared under
     #ifdef USE_UCS4 can match in !USE_UCS4 builds even if its specific
     procedure declaration itself is unguarded.
  3. _emit_header._collect_poly_binding_lines() emits empty #if/#else/#endif
     blocks into poly_bindings<T>::table() when a guarded binding entry only
     wraps generic bindings (which are skipped in the vtable).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]


def _has_empty_preproc_block(text: str) -> bool:
    """Return True if text contains an #if/#ifdef/#ifndef/#else arm with no entries."""
    lines = [ln.strip() for ln in text.splitlines()]
    stack: list[tuple[str, bool]] = []
    for ln in lines:
        if ln.startswith(("#if ", "#if(", "#ifdef ", "#ifndef ")):
            stack.append((ln, False))
        elif ln.startswith("#else") or ln.startswith("#elif "):
            if stack and not stack[-1][1]:
                return True
            if stack:
                stack[-1] = (ln, False)
        elif ln.startswith("#endif"):
            if stack:
                _hdr, has_content = stack.pop()
                if not has_content:
                    return True
        elif ln:
            for i in range(len(stack)):
                stack[i] = (stack[i][0], True)
    return False


def test_maybewrap_guarded_tbp_dispatches_to_primary_under_default_build(
    tmp_path: Path,
) -> None:
    inc = tmp_path / "macros.inc"
    inc.write_text(
        "#ifdef USE_UCS4\n"
        "#  define MAYBEWRAP(PROCEDURE) PROCEDURE , wrap_/**/PROCEDURE\n"
        "#else\n"
        "#  define MAYBEWRAP(PROCEDURE) PROCEDURE\n"
        "#endif\n",
        encoding="utf-8",
    )
    src = tmp_path / "gap_tbp_guarded_binding_guard_union.F90"
    src.write_text(
        "module m_box\n"
        "  implicit none\n"
        '#include "macros.inc"\n'
        "  integer, parameter :: CDK = selected_char_kind('DEFAULT')\n"
        "#ifdef USE_UCS4\n"
        "  integer, parameter :: CK = selected_char_kind('ISO_10646')\n"
        "#else\n"
        "  integer, parameter :: CK = selected_char_kind('DEFAULT')\n"
        "#endif\n"
        "  type, public :: box\n"
        "    integer :: tag = 0\n"
        "  contains\n"
        "    generic, public :: report => MAYBEWRAP(report_ck)\n"
        "#ifdef USE_UCS4\n"
        "    generic, public :: report => report_ascii_only\n"
        "#endif\n"
        "    procedure, private :: MAYBEWRAP(report_ck)\n"
        "    procedure, private :: report_ascii_only\n"
        "  end type box\n"
        "contains\n"
        "  subroutine report_ck(me, msg)\n"
        "    class(box), intent(inout) :: me\n"
        "    character(kind=CK, len=*), intent(in) :: msg\n"
        "    me%tag = 1\n"
        "  end subroutine report_ck\n"
        "  subroutine wrap_report_ck(me, msg)\n"
        "    class(box), intent(inout) :: me\n"
        "    character(kind=CDK, len=*), intent(in) :: msg\n"
        "    me%tag = 99\n"
        "  end subroutine wrap_report_ck\n"
        "  subroutine report_ascii_only(me, msg)\n"
        "    class(box), intent(inout) :: me\n"
        "    character(kind=CDK, len=*), intent(in) :: msg\n"
        "    me%tag = 88\n"
        "  end subroutine report_ascii_only\n"
        "  subroutine call_poly(b)\n"
        "    class(box), intent(inout) :: b\n"
        "    call b%report('hello')\n"
        "  end subroutine call_poly\n"
        "end module m_box\n"
        "program main\n"
        "  use m_box\n"
        "  implicit none\n"
        "  type(box) :: b\n"
        "  call b%report('hello')\n"
        "  if (b%tag /= 1) error stop 1\n"
        "  b%tag = 0\n"
        "  call call_poly(b)\n"
        "  if (b%tag /= 1) error stop 2\n"
        "end program main\n",
        encoding="utf-8",
    )

    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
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

    emitted = ctx._emitted[str(src)]
    h_text = emitted["h"]
    cpp_text = emitted["cpp"]
    (tmp_path / f"{src.stem}.h").write_text(h_text, encoding="utf-8")
    cpp = tmp_path / f"{src.stem}.cpp"
    cpp.write_text(cpp_text, encoding="utf-8")

    # 1. Call sites in call_poly and main must dispatch to report_ck, not wrap_report_ck or report_ascii_only.
    call_region = cpp_text.split("call_poly)(", 1)[1]
    assert "report_ck" in call_region, call_region
    assert "wrap_report_ck" not in call_region, call_region
    assert "report_ascii_only" not in call_region, call_region

    # 2. poly_bindings<::box> must not contain empty #if/#else/#endif blocks.
    poly_match = re.search(
        r"struct poly_bindings<::box>\s*\{(.*?)\};",
        h_text,
        re.DOTALL,
    )
    assert poly_match is not None, h_text
    assert not _has_empty_preproc_block(poly_match.group(1)), poly_match.group(1)

    # 3. Compile and run with default macros (no -DUSE_UCS4).
    exe = tmp_path / "gap_tbp_guarded_binding_guard_union"
    compile_res = subprocess.run(
        [
            "g++", "-std=c++17",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp),
            "-o", str(exe),
        ],
        capture_output=True,
        text=True,
    )
    assert compile_res.returncode == 0, f"g++ failed:\n{compile_res.stderr}\n{cpp_text}"

    run_res = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run_res.returncode == 0, f"binary failed (rc={run_res.returncode}):\n{run_res.stderr}"
