"""
CrossFileMapPass — Build function → defining file mapping for cross-file includes.

Populates:
  - ``ctx.func_def_file``  — {func_name_lower: {DefSite(file_id, module_child)}}
    i.e. EVERY file that defines the name, not one.  See ``DefSite`` and
    ``CrossFileMapPass.run`` for why a single answer cannot work.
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

from src.passes.infrastructure import Pass, PassContext, PassResult, DefSite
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
        # A name may be defined in SEVERAL files, so the value is a SET of
        # file ids — the map answers "which files define this name", and the
        # consumer picks by its own criterion.
        #
        # It used to hold ONE file (``{name: file_id}``, last writer wins).
        # Collapsing was never required by a consumer, and it was the root of
        # four separate error families in one corpus (~537 of 780 errors):
        #
        #   * a module's CONTAINS subprogram shadowed a same-named PLAIN
        #     EXTERNAL, so the caller's #include named the module's header
        #     while its call lowered to the external symbol — two different
        #     names (SRC/disnan.f's SUBROUTINE DISNAN vs MODULE LA_XISNAN's
        #     DISNAN; dgebal.f's ``EXTERNAL DISNAN``).
        #   * nine files each defining SUBROUTINE ALAERH_64 (the i8 mirrors).
        #   * ILAENV2STAGE / IPARMQ defined TOP-LEVEL in both SRC/ and
        #     TESTING/, belonging to different CMake targets — where no
        #     ordering helps, because every candidate is equally a top-level
        #     definition.
        #   * a dummy argument (stgsyl.f's INTEGER LDE) resolved to another
        #     file's LOGICAL FUNCTION LDE.
        #
        # This is the same rule the rest of this module's family already
        # follows — ``_cpp_index`` ("Keyed by the whole relative path so two
        # same-named sources in different directories stay distinct"),
        # ``_overlay_cpp_stems`` ("Keys, not bare names").
        func_def_file: Dict[str, Set[DefSite]] = {}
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

            # Register unit name.  A MODULE's own name and its CONTAINS
            # children go into the same set: the consumer distinguishes them
            # by the unit it is resolving FOR, not by which pass wrote first.
            if hu.kind in (HirUnitKind.PROGRAM, HirUnitKind.SUBROUTINE,
                          HirUnitKind.FUNCTION, HirUnitKind.MODULE):
                if hu.name:
                    func_def_file.setdefault(hu.name.lower(), set()).add(
                        DefSite(fid, module_child=False))

            # Register ENTRY point names
            for entry in hu.entries:
                if entry.name:
                    func_def_file.setdefault(entry.name.lower(), set()).add(
                        DefSite(fid, module_child=False))

            # Register CONTAINS subprograms recursively
            self._scan_contains(hu, fid, func_def_file)

        ctx.func_def_file = func_def_file
        ctx.file_id_to_header = file_id_to_header
        return PassResult.success(input_data)

    def _scan_contains(self, hu: HirUnit, fid: str,
                       func_def_file: Dict[str, Set[DefSite]],
                       owner_module: str = "") -> None:
        """Register CONTAINS subprograms, carrying the OWNING MODULE name.

        *owner_module* is the module this subtree belongs to; it is what a
        caller ``USE``s, and it decides between same-named definers (see
        ``DefSite.owner_module``).  Nested CONTAINS children inherit it rather
        than the immediate parent, because the owning module is what provides
        the linkage name.
        """
        owner = owner_module or (hu.name or "").lower()
        for child in getattr(hu, 'contains', []):
            # The scope a procedure's symbol belongs to is the one that
            # DECLARED it: a separate module procedure a SUBMODULE implements
            # under an ancestor's interface is emitted (and mangled) under
            # that ancestor, so that is the owner a linker-name question must
            # answer with — the same owner ``module_proc_map`` records.
            child_owner = getattr(child, 'module_scope', '') or owner
            if child.name:
                func_def_file.setdefault(child.name.lower(), set()).add(
                    DefSite(fid, module_child=True, owner_module=child_owner))
            for entry in child.entries:
                if entry.name:
                    func_def_file.setdefault(entry.name.lower(), set()).add(
                        DefSite(fid, module_child=True,
                                owner_module=child_owner))
            self._scan_contains(child, fid, func_def_file, child_owner)
