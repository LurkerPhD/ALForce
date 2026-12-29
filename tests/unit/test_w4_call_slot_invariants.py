"""Architectural invariant tests for W4 orthogonal call-slot lowering (R4).

Locks in the structural guarantees of the `_call_slot*.py` refactor:
- Immutable orthogonal ``SlotState`` and structured ``SlotHandles``;
- Reuse of sealed ``PassingKind``, ``PresenceRule``, ``ConversionKind``,
  ``AdaptationKind``, and ``LinkageKind`` (no duplicate ``FormalRep`` enum);
- Complete elimination of the 5 legacy manual sync flags and variable-name
  suffix sniffing (``endswith("_value")``, ``+ "_descriptor"``, ``+ "_copy"``);
- Deletion of dead ``lower_bound_stmt_func_decl`` and unification of
  ``_inspect_actual_alloc_ptr`` and ``inline_value and not target_is_bind_c``.
"""

from __future__ import annotations

import ast
import os
import subprocess
from dataclasses import fields, is_dataclass
from pathlib import Path

import pytest

from alforce.lowering import _call_slot, _call_slot_state
from alforce.lowering._call_slot_state import (
    CharLenKind,
    ContiguityKind,
    OwnershipKind,
    PresenceState,
    ShapeKind,
    SlotHandles,
    SlotState,
    StorageForm,
)
from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]
CALL_SLOT_MODULES = sorted((REPO_ROOT / "src" / "alforce" / "lowering").glob("_call_slot*.py"))


def test_w4_slot_state_and_handles_are_immutable_orthogonal_dataclasses() -> None:
    assert is_dataclass(SlotState)
    assert is_dataclass(SlotHandles)
    assert SlotState.__dataclass_params__.frozen  # type: ignore[attr-defined]
    assert SlotHandles.__dataclass_params__.frozen  # type: ignore[attr-defined]

    state_fields = {f.name for f in fields(SlotState)}
    for required in ("storage", "shape", "contiguity", "presence", "ownership", "char_len", "handles"):
        assert required in state_fields

    handle_fields = {f.name for f in fields(SlotHandles)}
    for required in ("copy_var", "descriptor_var", "presence_var", "cleanup_plan"):
        assert required in handle_fields

    assert len(StorageForm) == 9
    assert len(ShapeKind) == 3
    assert len(ContiguityKind) == 3
    assert len(PresenceState) == 4
    assert len(OwnershipKind) == 3
    assert len(CharLenKind) == 4


def test_w4_reuses_semantic_plans_and_has_no_duplicate_formal_rep() -> None:
    combined = "\n".join(p.read_text(encoding="utf-8") for p in CALL_SLOT_MODULES)
    assert "class FormalRep" not in combined
    for enum_name in ("PassingKind", "PresenceRule", "ConversionKind", "AdaptationKind", "LinkageKind"):
        assert enum_name in combined, f"{enum_name} must be reused from semantic_plans.py"


def test_w4_no_legacy_sync_flags_suffix_sniffing_or_dead_stmt_func() -> None:
    assert len(CALL_SLOT_MODULES) >= 5, f"expected split submodules, got {CALL_SLOT_MODULES}"
    assert not hasattr(_call_slot, "lower_bound_stmt_func_decl")
    assert not hasattr(_call_slot_state, "_detect_actual_pointer_var")
    assert hasattr(_call_slot_state, "_inspect_actual_alloc_ptr")

    forbidden_tokens = (
        "eff_actual_is_descriptor",
        "actual_body_is_descriptor",
        "materialized_non_desc",
        "repacked_from_section",
        "repacked_from_mat",
        'endswith("_value")',
        "endswith('_value')",
        'bst.name == ctx.slot + "_descriptor"',
        "copy_name_opt",
        "def lower_bound_stmt_func_decl",
        "def _detect_actual_pointer_var",
    )
    for mod_path in CALL_SLOT_MODULES:
        src = mod_path.read_text(encoding="utf-8")
        for tok in forbidden_tokens:
            assert tok not in src, f"Forbidden legacy token {tok!r} found in {mod_path.name}"

    # Verify no AST comparison checks `== ... + "_descriptor"` or `== ... + "_copy"`
    for mod_path in CALL_SLOT_MODULES:
        tree = ast.parse(mod_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                text = ast.unparse(node)
                assert '"_descriptor"' not in text and "'_descriptor'" not in text, (
                    f"Suffix sniffing comparison in {mod_path.name}: {text}"
                )
                assert '"_copy"' not in text and "'_copy'" not in text, (
                    f"Suffix sniffing comparison in {mod_path.name}: {text}"
                )


def test_w4_inline_value_bind_c_unified_in_single_place() -> None:
    hits = []
    for mod_path in CALL_SLOT_MODULES:
        src = mod_path.read_text(encoding="utf-8")
        for lineno, line in enumerate(src.splitlines(), 1):
            if "inline_value" in line and ("target_is_bind_c" in line or "LinkageKind.BIND_C" in line):
                hits.append(f"{mod_path.name}:{lineno}: {line.strip()}")
    assert len(hits) == 1, f"Expected exactly 1 unified inline_value/BIND_C check, got: {hits}"


@pytest.mark.parametrize("mod_path", CALL_SLOT_MODULES, ids=[p.name for p in CALL_SLOT_MODULES])
def test_w4_submodules_are_focused_and_bounded(mod_path: Path) -> None:
    line_count = len(mod_path.read_text(encoding="utf-8").splitlines())
    assert line_count < 1400, f"{mod_path.name} is too large ({line_count} lines)"


def test_w4_pointer_function_and_proc_ptr_dummy_actuals(tmp_path: Path) -> None:
    """Pointer-returning function actuals preserve target identity and proc-ptr actuals pass &p to POINTER dummies."""
    src = """\
module m_w4_ptr_proc
  implicit none
  abstract interface
    integer function fn_iface(k)
      integer, intent(in) :: k
    end function fn_iface
  end interface
  type :: holder_t
    procedure(fn_iface), pointer, nopass :: fp => null()
  end type holder_t
contains
  integer function add_ten(k)
    integer, intent(in) :: k
    add_ten = k + 10
  end function add_ten

  subroutine call_pp(pp, x, res)
    procedure(fn_iface), pointer, intent(in) :: pp
    integer, intent(in) :: x
    integer, intent(out) :: res
    res = pp(x)
  end subroutine call_pp
end module m_w4_ptr_proc

program p_w4_ptr_proc
  use m_w4_ptr_proc
  implicit none
  integer, target :: z
  procedure(fn_iface), pointer :: p => null()
  type(holder_t) :: h
  integer :: r1, r2

  z = 0
  call set_one(get_ptr())
  p => add_ten
  h%fp => add_ten
  call call_pp(p, 5, r1)
  call call_pp(h%fp, 7, r2)
  print '(3(I0,1X))', z, r1, r2
contains
  function get_ptr() result(rp)
    integer, pointer :: rp
    rp => z
  end function get_ptr

  subroutine set_one(x)
    integer, target :: x
    integer, pointer :: tp
    tp => x
    if (.not. associated(tp, z)) stop 1
    x = 1
  end subroutine set_one
end program p_w4_ptr_proc
"""
    f90 = tmp_path / "w4_ptr_proc.f90"
    f90.write_text(src, encoding="utf-8")

    ctx, res, _ = _run_bound_pipeline(f90, fail_fast=True)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    em = ctx._emitted[str(f90)]
    (tmp_path / f"{f90.stem}.h").write_text(em["h"], encoding="utf-8")
    cpp = tmp_path / f"{f90.stem}.cpp"
    cpp.write_text(em["cpp"], encoding="utf-8")

    exe = tmp_path / "w4_ptr_proc_cxx"
    comp = subprocess.run(
        [
            "g++", "-std=c++17", "-O1", "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer", "-fno-strict-aliasing",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(exe),
        ],
        capture_output=True, text=True,
    )
    assert comp.returncode == 0, f"{comp.stderr}\n{em['cpp']}"
    run = subprocess.run(
        [str(exe)], capture_output=True, text=True,
        env=dict(os.environ, ASAN_OPTIONS="detect_leaks=0"),
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "1 15 17"

