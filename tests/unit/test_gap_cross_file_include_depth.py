"""Regression: ``CrossFileMapPass`` must emit the callee header path with the
callee's IMMEDIATE parent directory (matching the incremental build's
``cpp_candidates`` layout), not the full path relative to the common source root.

Source: benchmarks/MYSTRAN/Source/EMG/EMG1/ELMDAT1.f90  (CALL GET_ELEM_AGRID_BGRID)
Prod cycle: EMG1/ELMDAT1   Failure: BUILD_FAIL
  ELMDAT1.cpp:9:10: fatal error: EMG/EMG1/GET_ELEM_AGRID_BGRID.h: No such file or directory

Root cause: ``CrossFileMapPass`` derives each header path as the source path
relative to ``os.path.commonpath`` of all converted source directories.  With
nested ``source_dirs`` (both ``EMG`` and ``EMG/EMG1`` are listed), the common
root collapses to ``benchmarks/MYSTRAN/Source``, so a callee in ``EMG/EMG1``
gets the multi-level path ``EMG/EMG1/GET_ELEM_AGRID_BGRID.h``.  The
incremental build, however, organizes ``cpp_candidates`` by the immediate
parent directory (``stem_to_subdir = src.parent.name``), placing the header at
``cpp_candidates/EMG1/GET_ELEM_AGRID_BGRID.h`` and resolving it through
``-I<cpp_candidates>``.  The include must therefore be single-level:
``<immediate-parent>/<stem>.h`` (e.g. ``EMG1/GET_ELEM_AGRID_BGRID.h``).
"""

import pytest

from src.passes.infrastructure import PassContext
from src.passes.cross_file_map import CrossFileMapPass
from src.hir.nodes import HirUnit, HirUnitKind


def _unit(name, file_id, source_file):
    return HirUnit(kind=HirUnitKind.SUBROUTINE, name=name,
                   file_id=file_id, source_file=source_file, body=[])


class TestCrossFileHeaderPathDepth:
    def test_nested_callee_header_path_is_single_level(self):
        """A callee two levels below the source root must get an immediate-
        parent (single-level) header path, matching the cpp_candidates layout.

        ``EMG/EMG1/callee.f90`` is reached by the caller as
        ``#include "EMG1/callee.h"`` (the header lives at
        ``cpp_candidates/EMG1/callee.h``), NOT ``#include "EMG/EMG1/callee.h"``.
        """
        root = "/proj/Source"
        caller = _unit("caller", "caller.f90",
                       f"{root}/EMG/EMG1/caller.f90")
        callee = _unit("get_elem_agrid_bgrid", "callee.f90",
                       f"{root}/EMG/EMG1/callee.f90")
        # A third file in a sibling top-level dir anchors the common source
        # root at /proj/Source, exactly as the nested source_dirs do.
        other = _unit("other", "other.f90", f"{root}/UTIL/other.f90")

        ctx = PassContext()
        ctx.hir_units = [caller, callee, other]
        CrossFileMapPass().run(ctx, {})

        assert ctx.file_id_to_header["callee.f90"] == "EMG1/callee.h", (
            "cross-file header path must be single-level (immediate parent), "
            "matching the cpp_candidates/<parent>/<stem>.h build layout; got "
            f"{ctx.file_id_to_header.get('callee.f90')!r}"
        )
