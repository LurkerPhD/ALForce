"""Regression tests for multi-branch GuardedSyntaxChoice decision-tree reconstruction.

When ``UnitKernel.parse_program_file`` returns ``len(completed) > 1`` across two
or more orthogonal unjoined source choices (for example two header-guarded macro
expansions whose completed branches carry multi-entry ``source_paths``),
``_parse_with_unit_kernel`` must reconstruct a nested ``GuardedSyntaxChoice``
decision tree instead of flattening all branches into a single choice level.
"""

from __future__ import annotations

from alforce.parser import unit_kernel as _unit_kernel
from tests.unit._helpers import parse_source_file


_HEADER_ONE = """\
#ifndef H1_GUARD
#define H1_GUARD
#define N_ONE 6
#endif
      INTEGER ARR_ONE(N_ONE)
"""

_HEADER_TWO = """\
#ifndef H2_GUARD
#define H2_GUARD
#define N_TWO 5
#endif
      INTEGER ARR_TWO(N_TWO)
"""

_MULTI_CHOICE_SOURCE = """\
      PROGRAM P
      CALL S1()
      END
      SUBROUTINE S1()
#include "h1.inc"
      ARR_ONE = 1
      END
#ifdef FLAG_A
      SUBROUTINE S2()
#include "h1.inc"
      ARR_ONE = 2
      END
#else
      SUBROUTINE S2()
#include "h1.inc"
      ARR_ONE = 3
      END
#endif
      SUBROUTINE S3()
#include "h2.inc"
      ARR_TWO = 1
      END
#ifdef FLAG_B
      SUBROUTINE S4()
#include "h2.inc"
      ARR_TWO = 2
      END
#else
      SUBROUTINE S4()
#include "h2.inc"
      ARR_TWO = 3
      END
#endif
"""


def test_guarded_orthogonal_multi_choice_decision_tree(tmp_path, monkeypatch):
    (tmp_path / "h1.inc").write_text(_HEADER_ONE, encoding="utf-8")
    (tmp_path / "h2.inc").write_text(_HEADER_TWO, encoding="utf-8")
    src = tmp_path / "multi_choice_tree.F"
    src.write_text(_MULTI_CHOICE_SOURCE, encoding="utf-8")

    observed_branch_counts: list[int] = []
    orig_parse_program_file = _unit_kernel.UnitKernel.parse_program_file

    def _spy(self, *args, **kwargs):
        completed = orig_parse_program_file(self, *args, **kwargs)
        observed_branch_counts.append(len(completed))
        return completed

    monkeypatch.setattr(_unit_kernel.UnitKernel, "parse_program_file", _spy)

    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert observed_branch_counts == [4]
    assert parsed["status"] == "ok", parsed.get("errors")
