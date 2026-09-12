"""
CrossFileMapPass — Build function → defining file mapping for cross-file includes.

Populates:
  - ``ctx.func_def_file``  — {func_name_lower: file_id}
  - ``ctx.file_id_to_header`` — {file_id: "<immediate-parent>/stem.h"} (the
    callee's immediate parent directory, matching the incremental build's
    ``cpp_candidates`` layout where ``stem_to_subdir = src.parent.name``;
    e.g. "mis/na12if.h", or "EMG1/callee.h" for a nested ``EMG/EMG1`` callee).
    A file at the common source root itself gets a bare ``stem.h``.

Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
import os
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

        # Common directory prefix of all sources.  Headers are referenced
        # relative to this root, but only ever by the callee's IMMEDIATE
        # parent directory — the incremental build places each header at
        # ``cpp_candidates/<src.parent.name>/<stem>.h`` (see
        # ``build_stem_map``/``organize_pipeline_output``) and resolves it via
        # ``-I<cpp_candidates>``.  The full path relative to the common root
        # is therefore wrong whenever ``source_dirs`` nest (e.g. both ``EMG``
        # and ``EMG/EMG1`` are listed, collapsing the common root to ``Source``
        # and yielding the multi-level ``EMG/EMG1/<stem>.h`` instead of
        # ``EMG1/<stem>.h``).  A file at the common root itself has no parent
        # component and keeps a bare ``<stem>.h`` (flat e2e layouts).
        source_dirs = [os.path.dirname(os.path.abspath(hu.source_file))
                       for hu in ctx.hir_units if hu.source_file]
        common_root = os.path.commonpath(source_dirs) if source_dirs else ""

        for hu in ctx.hir_units:
            fid = hu.file_id
            if fid and fid not in seen_files:
                seen_files[fid] = hu.source_file
                if common_root:
                    rel = os.path.relpath(os.path.abspath(hu.source_file), common_root)
                    rel_dir = os.path.dirname(rel)
                    parent = os.path.basename(rel_dir) if rel_dir else ""
                else:
                    parent = ""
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
