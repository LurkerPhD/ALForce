"""
CrossFileMapPass — Build function → defining file mapping for cross-file includes.

Populates:
  - ``ctx.func_def_file``  — {func_name_lower: file_id}
  - ``ctx.file_id_to_header`` — {file_id: "<dir>/stem.h"}, where ``<dir>``
    is the callee's path below the root of its own tree — the same rule the
    emitter writes with (see src.output_layout).  e.g. "mis/na12if.h", or
    "EMG/EMG1/callee.h" for a nested callee.  A file at its tree's root gets
    a bare ``stem.h``.

Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
import os
from pathlib import Path
from typing import Dict, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirUnit, HirUnitKind


class CrossFileMapPass(Pass):
    """Build function → file mapping for cross-file references."""

    name = "cross-file-map"
    description = "Build function → file mapping for cross-file references"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"func_def_file", "file_id_to_header"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        func_def_file: Dict[str, str] = {}
        file_id_to_header: Dict[str, str] = {}
        seen_files: Dict[str, str] = {}  # file_id → source_path, for header derivation

        # The include spelling must be the path the emitter writes the file
        # to, so it comes from the SAME rule: each source's path below the
        # root of its own tree (see src.output_layout).  Deriving it here
        # instead — from the sources' common parent, keeping only the last
        # component — produced the multi-level spelling for a nested tree
        # (``EMG/EMG1/x.h`` where the build has ``EMG1/x.h``) and collapsed
        # ``BLAS/SRC`` against ``SRC``.  The roots are supplied by the caller
        # that knows the corpus, exactly as they are for the writer.
        from src.output_layout import assign_dirs

        units = [hu for hu in ctx.hir_units if hu.source_file]
        subdirs = assign_dirs([Path(hu.source_file) for hu in units],
                              getattr(ctx, 'tree_roots', None) or None)

        for hu in ctx.hir_units:
            fid = hu.file_id
            if fid and fid not in seen_files:
                seen_files[fid] = hu.source_file
                parent = ''
                if hu.source_file:
                    parent = subdirs.get(
                        Path(hu.source_file).resolve(), '')
                base = os.path.splitext(os.path.basename(hu.source_file))[0]
                header = f"{parent}/{base}.h" if parent else f"{base}.h"
                file_id_to_header[fid] = header

            # Register unit name
            if hu.kind in (HirUnitKind.PROGRAM, HirUnitKind.SUBROUTINE,
                          HirUnitKind.FUNCTION, HirUnitKind.MODULE):
                if hu.name:
                    func_def_file[hu.name.lower()] = fid

            # Register ENTRY point names
            for entry in hu.entries:
                if entry.name:
                    func_def_file[entry.name.lower()] = fid

            # Register CONTAINS subprograms recursively
            self._scan_contains(hu, fid, func_def_file)

        ctx.func_def_file = func_def_file
        ctx.file_id_to_header = file_id_to_header
        return PassResult.success(input_data)

    def _scan_contains(self, hu: HirUnit, fid: str, func_def_file: Dict[str, str]) -> None:
        for child in getattr(hu, 'contains', []):
            if child.name:
                func_def_file[child.name.lower()] = fid
            for entry in child.entries:
                if entry.name:
                    func_def_file[entry.name.lower()] = fid
            self._scan_contains(child, fid, func_def_file)
