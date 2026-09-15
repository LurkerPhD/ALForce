"""Regression: the callee's ``#include`` path must be where the header is
actually written — one rule, both sides (see :mod:`src.output_layout`).

History, because this file once asserted the opposite.  At that time
``CrossFileMapPass`` derived the header path from the sources' common parent
(keeping every component) while the build organized ``cpp_candidates`` by the
immediate parent only (``stem_to_subdir = src.parent.name``).  The two
disagreed, and the build failed:

    ELMDAT1.cpp:9:10: fatal error: EMG/EMG1/GET_ELEM_AGRID_BGRID.h: No such file or directory

The fix at the time made the *include* single-level, matching the writer.
That was the right answer to the wrong question: it made one side imitate the
other instead of giving both the same rule.  The multi-level spelling was
never wrong in itself — it was wrong only because nothing was written there.

Both sides now use the same rule (a file's path below its tree's root), so
``EMG/EMG1/GET_ELEM_AGRID_BGRID.h`` is correct *and* present: the emitter
writes it to ``cpp_candidates/EMG/EMG1/`` and the include names that path.
MYSTRAN survived the old flattening only because none of its 1964 sources
share a basename, so the wrong directory names never collided with anything;
LAPACK's ``BLAS/SRC`` against ``SRC`` did, and 3444 of its keys named files
that did not exist.
"""


import pytest

from src.passes.infrastructure import PassContext
from src.passes.cross_file_map import CrossFileMapPass
from src.hir.nodes import HirUnit, HirUnitKind


def _unit(name, file_id, source_file):
    return HirUnit(kind=HirUnitKind.SUBROUTINE, name=name,
                   file_id=file_id, source_file=source_file, body=[])


class TestCrossFileHeaderPathDepth:
    def test_nested_callee_header_path_is_the_callee_s_own_relative_path(self):
        """A callee's header path is where the emitter actually writes it.

        The include and the placement come from ONE rule
        (:mod:`src.output_layout`), so the two cannot disagree — the failure
        this guards is a file written to one directory and included from
        another.  ``EMG/EMG1/callee.f90`` is therefore reached as
        ``#include "EMG/EMG1/callee.h"``, the same path below the tree root
        the emitter uses.

        The previous spelling (``EMG1/callee.h``, the immediate parent only)
        was correct only while the writer was also flattening to the last
        component; MYSTRAN happened to survive that because none of its 1964
        sources share a basename, so nothing ever collided.  LAPACK's
        ``BLAS/SRC`` against ``SRC`` did collide.
        """
        root = "/proj/Source"
        caller = _unit("caller", "caller.f90",
                       f"{root}/EMG/EMG1/caller.f90")
        callee = _unit("get_elem_agrid_bgrid", "callee.f90",
                       f"{root}/EMG/EMG1/callee.f90")
        # A file in a sibling top-level dir: the tree the layout is relative
        # to, supplied as data exactly as the pipeline supplies it.
        other = _unit("other", "other.f90", f"{root}/UTIL/other.f90")

        ctx = PassContext()
        ctx.hir_units = [caller, callee, other]
        ctx.tree_roots = [root]
        CrossFileMapPass().run(ctx, {})

        assert ctx.file_id_to_header["callee.f90"] == "EMG/EMG1/callee.h", (
            "the include spelling must be the callee's path below its tree "
            "root — the same directory the emitter writes the header to; got "
            f"{ctx.file_id_to_header.get('callee.f90')!r}"
        )

    def test_a_single_level_callee_is_unaffected(self):
        """A flat tree keeps the bare spelling, which is why the old rule
        looked right everywhere it was exercised before LAPACK."""
        root = "/proj/source"
        caller = _unit("caller", "caller.f90", f"{root}/mis/caller.f")
        callee = _unit("na12if", "na12if.f", f"{root}/mis/na12if.f")

        ctx = PassContext()
        ctx.hir_units = [caller, callee]
        ctx.tree_roots = [root]
        CrossFileMapPass().run(ctx, {})

        assert ctx.file_id_to_header["na12if.f"] == "mis/na12if.h"
