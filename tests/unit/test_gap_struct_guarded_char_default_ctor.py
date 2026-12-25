"""Test that structs with guarded members and deferred CHARACTER keep a default constructor.

Provenance:
  - benchmark/016-json-fortran/json-fortran/src/json_value_module.F90 (json_core, json_value, alloc_str)
  - benchmark/016-json-fortran/json-fortran/src/json_file_module.F90 (json_file holding json_core)

Root cause:
  _emit_component_copy_assign() in src/alforce/cpp_ir/_emit_header.py emits a
  user-declared copy constructor whenever a struct has a deferred-length
  ALLOCATABLE CHARACTER component (char_component_storage), which suppresses the
  implicit C++ default constructor. _emit_structure_ctor() only restores
  ``T() = default;`` when _structure_ctor_members(sd) is not None, which
  returns None whenever any member has guarded_arms or array_extents.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_guarded_struct_with_deferred_char_keeps_default_ctor(tmp_path: Path) -> None:
    src = tmp_path / "gap_guarded_char_default_ctor.F90"
    src.write_text(
        "module m_guarded_char\n"
        "  implicit none\n"
        "#ifdef INT8\n"
        "  integer, parameter :: IK = 1\n"
        "#else\n"
        "  integer, parameter :: IK = 4\n"
        "#endif\n"
        "  type, public :: inner_t\n"
        "    integer(IK) :: n = 1\n"
        "    character(len=:), allocatable :: label\n"
        "  end type inner_t\n"
        "  type, public :: outer_t\n"
        "    type(inner_t) :: core\n"
        "  end type outer_t\n"
        "contains\n"
        "  subroutine use_types(res)\n"
        "    integer, intent(out) :: res\n"
        "    type(inner_t) :: a, b\n"
        "    type(outer_t) :: o1, o2\n"
        "    a%label = 'ok'\n"
        "    b = a\n"
        "    o1%core = b\n"
        "    o2 = o1\n"
        "    res = int(o2%core%n)\n"
        "  end subroutine use_types\n"
        "end module m_guarded_char\n",
        encoding="utf-8",
    )

    parsed = parse_source_file(src)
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
    (tmp_path / f"{src.stem}.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / f"{src.stem}.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")

    for defines in ([], ["-DINT8"]):
        tag = "_".join(d.lstrip("-") for d in defines) or "default"
        obj = tmp_path / f"{src.stem}_{tag}.o"
        check = subprocess.run(
            [
                "g++", "-std=c++17", "-c",
                f"-I{tmp_path}",
                f"-I{REPO_ROOT / 'src' / 'alforce'}",
                *defines,
                str(cpp),
                "-o", str(obj),
            ],
            capture_output=True, text=True,
        )
        assert check.returncode == 0, f"g++ failed ({defines}):\n{check.stderr}"
