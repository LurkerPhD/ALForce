"""
Efficiency guards for Path A bound lowering and pipeline scaling.

Replaces the legacy ``ScopedSymbolTable._merged()`` scan checks with Path A
static and dynamic efficiency invariants:

  1. Bound lowering modules (``src/lowering/bound_*.py`` and
     ``src/passes/bound_lowering.py``) must not reference legacy flat/merged
     symbol tables and must not rebuild ``GuardArena.from_snapshot`` in hot
     per-expression loops.
  2. Running the full Path A pipeline over N files must keep
     ``GuardArena.from_snapshot`` invocations bounded per unit/program rather
     than scaling quadratically with file count, and ``resolve_name_in_scope``
     calls must scale linearly with file count.
"""

from __future__ import annotations

import ast
import pathlib

from src.hir.guards import GuardArena
from src.hir.semantic_builder import SemanticBuilder
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker

ROOT = pathlib.Path(__file__).resolve().parents[2]
_BOUND_LOWERING_FILES = sorted((ROOT / "src" / "lowering").glob("bound_*.py")) + [
    ROOT / "src" / "passes" / "bound_lowering.py",
]


class TestLoweringDoesNotScanLegacyOrQuadraticTables:
    def test_bound_lowering_has_no_legacy_symbol_table_access(self):
        """Bound lowering must query sealed BoundProgram records, never legacy tables."""
        forbidden_names = {"ScopedSymbolTable", "global_symbols", "hir_units"}
        violations = []
        for path in _BOUND_LOWERING_FILES:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=path.name)
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id in forbidden_names:
                    violations.append(f"{path.name}:{node.lineno}: {node.id}")
                elif isinstance(node, ast.Attribute) and node.attr in forbidden_names:
                    violations.append(f"{path.name}:{node.lineno}: .{node.attr}")
        assert not violations, "Legacy symbol-table access in bound lowering:\n" + "\n".join(violations)

    def test_guard_arena_from_snapshot_not_called_inside_loops_in_bound_lowering(self):
        """``GuardArena.from_snapshot`` must never sit inside a loop in bound lowering."""
        violations = []
        for path in _BOUND_LOWERING_FILES:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=path.name)
            for node in ast.walk(tree):
                if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
                    for inner in ast.walk(node):
                        if (
                            isinstance(inner, ast.Call)
                            and isinstance(inner.func, ast.Attribute)
                            and inner.func.attr == "from_snapshot"
                            and isinstance(inner.func.value, ast.Name)
                            and inner.func.value.id == "GuardArena"
                        ):
                            violations.append(f"{path.name}:{inner.lineno}: GuardArena.from_snapshot inside loop")
        assert not violations, "\n".join(violations)


def _parse_files(n: int, tmp_path: pathlib.Path) -> dict:
    """Build ``n`` SourceProgram-backed files accepted by the Path A pipeline."""
    files = []
    for i in range(n):
        path = tmp_path / f"f{i}.f90"
        path.write_text(
            f"program p{i}\n"
            "  implicit none\n"
            "  integer :: x\n"
            f"  x = {i}\n"
            "  print *, x\n"
            f"end program p{i}\n",
            encoding="utf-8",
        )
        preproc = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        assert "source_program" in parsed
        files.append(parsed)
    return {"step": "parse", "files": files}


def _measure_pipeline_counts(parse_result: dict, monkeypatch) -> tuple[int, int]:
    """Run the full Path A pipeline, counting snapshot rebuilds and name lookups."""
    snapshot_calls = 0
    resolve_calls = 0
    orig_snapshot = GuardArena.from_snapshot
    orig_resolve = SemanticBuilder.resolve_name_in_scope

    @classmethod  # type: ignore[misc]
    def _counting_snapshot(cls, snapshot):
        nonlocal snapshot_calls
        snapshot_calls += 1
        return orig_snapshot.__func__(cls, snapshot)

    def _counting_resolve(self, scope_id, name, ref_guard):
        nonlocal resolve_calls
        resolve_calls += 1
        return orig_resolve(self, scope_id, name, ref_guard)

    monkeypatch.setattr(GuardArena, "from_snapshot", _counting_snapshot)
    monkeypatch.setattr(SemanticBuilder, "resolve_name_in_scope", _counting_resolve)

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": True,
    })
    res = create_full_pipeline().run(ctx, parse_result, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return snapshot_calls, resolve_calls


class TestPipelineScalesLinearlyWithFiles:
    def test_snapshot_and_name_lookups_scale_linearly_with_files(self, monkeypatch, tmp_path):
        small_snap, small_res = _measure_pipeline_counts(_parse_files(2, tmp_path), monkeypatch)
        large_snap, large_res = _measure_pipeline_counts(_parse_files(8, tmp_path), monkeypatch)

        # Snapshot reconstructions should be bounded per file/program, never quadratic.
        assert large_snap <= max(small_snap * 5, 20), (
            f"GuardArena.from_snapshot scaled superlinearly: 2 files={small_snap}, 8 files={large_snap}"
        )
        # Name resolution calls for 4x as many identical units must scale linearly (<= 5x, not 16x).
        assert large_res <= max(small_res * 5, 20), (
            f"resolve_name_in_scope scaled superlinearly: 2 files={small_res}, 8 files={large_res}"
        )
