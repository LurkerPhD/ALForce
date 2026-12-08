"""Discriminating AST totality and behavior guards for BUILTIN_ARG_STRATEGY dispatch."""

from __future__ import annotations

import ast
from pathlib import Path

from alforce.intrinsics import BUILTIN_ARG_STRATEGIES
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

REPO_ROOT = Path(__file__).resolve().parents[2]
BOUND_STMT_PATH = REPO_ROOT / "src" / "alforce" / "lowering" / "bound_stmt.py"


def _is_strat_name(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == "strat"


def _extract_strat_arm_values(test: ast.AST) -> set[str | None]:
    """Extract literal strategy values from a pure ``ast.Compare`` on ``strat``."""
    assert isinstance(test, ast.Compare), (
        f"BUILTIN_ARG_STRATEGY dispatch header must be a pure ast.Compare on `strat`, "
        f"got {type(test).__name__}: {ast.dump(test)}"
    )
    assert _is_strat_name(test.left) and len(test.ops) == 1 and len(test.comparators) == 1, (
        f"Unexpected strat comparison shape: {ast.dump(test)}"
    )
    op = test.ops[0]
    comp = test.comparators[0]
    if isinstance(op, ast.Eq):
        assert isinstance(comp, ast.Constant) and (isinstance(comp.value, str) or comp.value is None)
        return {comp.value}
    if isinstance(op, ast.In):
        assert isinstance(comp, (ast.Tuple, ast.List, ast.Set))
        vals: set[str | None] = set()
        for elt in comp.elts:
            assert isinstance(elt, ast.Constant) and (isinstance(elt.value, str) or elt.value is None)
            vals.add(elt.value)
        return vals
    raise AssertionError(f"Unsupported operator {type(op).__name__} in strat dispatch: {ast.dump(test)}")


def _find_strat_dispatch_chain(tree: ast.AST) -> list[ast.If]:
    """Locate the top-level ``if/elif/else`` chain dispatching on ``strat``."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        # Only match the outer `if` of the chain by checking direct `strat` mention
        # in the first arm and excluding sub-chains.
        first_has_strat = any(_is_strat_name(n) for n in ast.walk(node.test))
        if not first_has_strat:
            continue
        # Ensure we didn't land on an inner `elif` by checking if there is at least
        # 5 arms (None/passthrough, passthrough_zero, addr_for_scalar, poly_move_alloc, deref_array).
        arms: list[ast.If] = []
        cur: ast.If | None = node
        while cur is not None:
            arms.append(cur)
            if len(cur.orelse) == 1 and isinstance(cur.orelse[0], ast.If):
                cur = cur.orelse[0]
            else:
                cur = None
        if len(arms) >= 5 and all(any(_is_strat_name(n) for n in ast.walk(a.test)) for a in arms):
            return arms
    raise AssertionError("Could not locate strat dispatch if/elif/else chain in bound_stmt.py")


def test_builtin_arg_strategy_dispatch_is_pure_disjoint_and_exhaustive() -> None:
    """Every arm of the ``strat`` dispatch must be a pure, disjoint enum check with a raising ``else``."""
    tree = ast.parse(BOUND_STMT_PATH.read_text(encoding="utf-8"))
    arms = _find_strat_dispatch_chain(tree)

    seen_per_arm: list[set[str | None]] = []
    for arm in arms:
        vals = _extract_strat_arm_values(arm.test)
        seen_per_arm.append(vals)

    # Pairwise disjointness across all arms (rejects duplicated strategies across arms).
    union_vals: set[str | None] = set()
    for vals in seen_per_arm:
        overlap = union_vals & vals
        assert not overlap, f"Duplicate strategy values across dispatch arms: {overlap}"
        union_vals |= vals

    # Exhaustiveness: covers None + all BUILTIN_ARG_STRATEGIES, with non-trivial lower bound.
    assert len(BUILTIN_ARG_STRATEGIES) >= 5
    expected = set(BUILTIN_ARG_STRATEGIES) | {None}
    assert union_vals == expected, f"Dispatch mismatch: got {union_vals}, expected {expected}"

    # Final else arm must raise PipelineError (no silent fallback).
    tail_else = arms[-1].orelse
    assert tail_else, "Final else arm missing on strat dispatch"
    raises = [n for stmt in tail_else for n in ast.walk(stmt) if isinstance(n, ast.Raise)]
    assert raises, "Final else arm on strat dispatch must raise PipelineError"
    assert any(
        isinstance(r.exc, ast.Call)
        and isinstance(r.exc.func, ast.Name)
        and r.exc.func.id == "PipelineError"
        for r in raises
    ), "Final else arm must raise PipelineError"


def _transpile_f90(tmp_path: Path, stem: str, code: str) -> str:
    fsrc = tmp_path / f"{stem}.f90"
    fsrc.write_text(code, encoding="utf-8")
    parsed = parse_file_entry({"id": stem, "path": str(fsrc), "flags": {}}, [str(tmp_path)], "gfortran")
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [f"{d.code}:{d.message}" for d in res.diagnostics.errors()]
    return ctx._emitted[str(fsrc)]["cpp"]


def test_passthrough_zero_zero_arg_one_arg_and_keyword_arg(tmp_path: Path) -> None:
    """``CALL EXIT()``, ``CALL EXIT(1)``, and ``CALL EXIT(status=0)`` all lower cleanly."""
    code = """\
program p_exit_forms
  implicit none
  integer :: cond
  cond = 0
  if (cond /= 0) call exit(1)
  if (cond /= 0) call exit()
  call exit(status=0)
end program p_exit_forms
"""
    cpp = _transpile_f90(tmp_path, "p_exit_forms", code)
    assert "std::exit(1)" in cpp
    assert "std::exit(0)" in cpp


def test_poly_move_alloc_non_pair_does_not_raise_unknown_strategy(tmp_path: Path) -> None:
    """A non-2-arg ``move_alloc`` call must not trip ``unknown BUILTIN_ARG_STRATEGY``."""
    code = """\
program p_move_alloc_single
  implicit none
  integer, allocatable :: a(:)
  allocate(a(2))
  call move_alloc(a)
end program p_move_alloc_single
"""
    cpp = _transpile_f90(tmp_path, "p_move_alloc_single", code)
    assert "f2c::move_alloc(a)" in cpp


def test_gap_char_func_result_name_in_body_both_cases_transpile() -> None:
    """Both ``gap_char_func_result_name_in_body`` and its ``_variant`` transpile cleanly."""
    for stem in (
        "gap_char_func_result_name_in_body",
        "gap_char_func_result_name_in_body_variant",
    ):
        fsrc = REPO_ROOT / "tests" / "e2e_single" / f"{stem}.f90"
        parsed = parse_file_entry({"id": stem, "path": str(fsrc), "flags": {}}, [str(fsrc.parent)], "gfortran")
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config({
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, f"{stem} failed: {[f'{d.code}:{d.message}' for d in res.diagnostics.errors()]}"
