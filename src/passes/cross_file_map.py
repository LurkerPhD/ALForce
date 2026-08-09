"""
CrossFileMapPass — Build function → defining file mapping for cross-file includes.

Populates:
  - ``ctx.func_def_file``  — {func_name_lower: file_id}
  - ``ctx.file_id_to_header`` — {file_id: "<relpath>/stem.h"} (relative to the
    common source root; e.g. "mis/na12if.h")

Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
import os
from typing import Dict, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirUnitKind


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

        # Common directory prefix of all sources — headers are referenced
        # relative to this root so a callee in a subdirectory gets a
        # subdir-qualified include (e.g. "mis/na12if.h"), which resolves via
        # the -I<cpp_candidates> search path in incremental builds.
        source_dirs = [os.path.dirname(os.path.abspath(hu.source_file))
                       for hu in ctx.hir_units if hu.source_file]
        common_root = os.path.commonpath(source_dirs) if source_dirs else ""

        for hu in ctx.hir_units:
            fid = hu.file_id
            if fid and fid not in seen_files:
                seen_files[fid] = hu.source_file
                if common_root:
                    rel = os.path.relpath(os.path.abspath(hu.source_file), common_root)
                else:
                    rel = os.path.basename(hu.source_file)
                base = os.path.splitext(rel)[0].replace(os.sep, "/")
                file_id_to_header[fid] = f"{base}.h"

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

    def _scan_contains(self, hu, fid: str, func_def_file: Dict[str, str]) -> None:
        for child in getattr(hu, 'contains', []):
            if child.name:
                func_def_file[child.name.lower()] = fid
            for entry in child.entries:
                if entry.name:
                    func_def_file[entry.name.lower()] = fid
            self._scan_contains(child, fid, func_def_file)
