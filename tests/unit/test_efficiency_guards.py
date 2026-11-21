"""
Efficiency guards for merged-symbol scans.

The structural check covers the legacy lowering sites where project-wide
merged-view scans caused quadratic work. The dynamic check measures the
current M2 production pipeline on supported scalar main programs. It avoids
wall-clock thresholds so results are stable across machines and CI load:

  1. The lowering layer must not re-scan the project-wide merged symbol
     view.  ``ScopedSymbolTable.items()/values()/copy()/keys()`` all
     rebuild the flat merged view (``_merged()``) — calling them once per
     unit is O(total symbols) per file, quadratic over a large project
     (the decl_hir / _add_unit_safe_name_decls regression class).

  2. ``_merged()`` invocations in the exercised M2 production path must stay
     bounded as source files are added, not grow once per file.
"""

import ast
import pathlib

from src.symbol_table import ScopedSymbolTable
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


_LOWERING_FILES = [
    pathlib.Path(__file__).resolve().parents[2] / "src" / "lowering" / name
    for name in ("decl_hir.py", "expr_hir.py", "stmt_hir.py", "call_hir.py",
                 "io_hir.py", "entry_hir.py", "common_hir.py", "unit_hir.py")
] + [pathlib.Path(__file__).resolve().parents[2]
     / "src" / "passes" / "lower_to_cppir.py"]

# These ScopedSymbolTable methods rebuild the merged view (_merged()).
_MERGED_VIEW_METHODS = {"items", "values", "copy", "keys"}
# Common local names for the symbol table in the lowering layer.
_SYMTAB_NAMES = {"gs", "global_symbols", "_gs", "symtab"}


def _iter_symtab_merged_calls(tree):
    """Yield Attribute nodes that call a merged-view method on the table."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        if node.attr not in _MERGED_VIEW_METHODS:
            continue
        if isinstance(node.value, ast.Name) \
                and node.value.id in _SYMTAB_NAMES:
            yield node
        if isinstance(node.value, ast.Attribute) \
                and isinstance(node.value.value, ast.Name) \
                and node.value.value.id in ("ctx", "ctx_pass") \
                and node.value.attr == "global_symbols":
            yield node


class TestLoweringDoesNotScanMergedView:
    def test_lowering_never_scans_merged_symbol_view(self):
        """Lowering must not rebuild the merged symbol view per unit.

        Cross-unit structural reads go through the explicit
        lookup_flat()/lookup_global()/items_each_scope() instead; the
        merged-view methods here were the NASTRAN-95 regression class.
        """
        violations = []
        for path in _LOWERING_FILES:
            if not path.exists():
                continue
            tree = ast.parse(path.read_text())
            for node in _iter_symtab_merged_calls(tree):
                violations.append(
                    f"{path.name}:{getattr(node, 'lineno', '?')}: "
                    f"{ast.unparse(node)}")
        assert not violations, (
            "Lowering must not rebuild the merged symbol view per unit "
            "(gs.items()/values()/copy()/keys() trigger _merged()).  Use "
            "lookup_flat()/lookup_global()/items_each_scope().  "
            "Violations:\n" + "\n".join(violations)
        )


# ── Dynamic guard: _merged() call count must not scale with files ──

def _parse_files(n, tmp_path):
    """Build ``n`` SourceProgram-backed files accepted by the M2 pipeline."""
    files = []
    for i in range(n):
        path = tmp_path / f"f{i}.f90"
        path.write_text(
            f"program p{i}\n"
            "  implicit none\n"
            "  integer :: x\n"
            f"  x = {i}\n"
            "  print *, x\n"
            f"end program p{i}\n"
        )
        preproc = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(tmp_path)], "gfortran")
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        assert "source_program" in parsed
        files.append(parsed)
    return {"step": "parse", "files": files}


def _merged_call_count(parse_result, monkeypatch) -> int:
    """Run the default pipeline, counting _merged() invocations."""
    calls = 0
    orig = ScopedSymbolTable._merged

    def _counting(self):
        nonlocal calls
        calls += 1
        return orig(self)

    monkeypatch.setattr(ScopedSymbolTable, "_merged", _counting)
    ctx = PassContext.from_config({
        "int_width": 4, "real_width": 4, "name_suffix": "_",
        "fortran_compiler": "gfortran", "saveall": True,
    })
    res = create_full_pipeline().run(ctx, parse_result, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return calls


class TestMergedViewDoesNotScaleWithFiles:
    def test_merged_view_rebuilds_do_not_scale_with_files(self, monkeypatch, tmp_path):
        """``_merged()`` calls must stay bounded, not grow per file.

        Each fixture follows the production SourceProgram contract and exercises
        the currently supported scalar main-program path. The canonical M2
        pipeline uses BoundLoweringPass rather than the legacy LowerToCppIRPass;
        this measurement covers only the path exercised by these fixtures.
        The count must stay bounded as files are added.
        """
        small = _merged_call_count(_parse_files(2, tmp_path), monkeypatch)
        large = _merged_call_count(_parse_files(8, tmp_path), monkeypatch)
        assert large < 20, (
            f"_merged() called {large}x at 8 files — merged-view rebuild "
            f"count exceeds the supported-path budget")
        assert large - small < 5, (
            f"_merged() grows with file count: 2 files={small}, "
            f"8 files={large} — a per-file merged-view scan was "
            f"reintroduced (O(files x symbols))")
