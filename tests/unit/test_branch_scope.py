"""The conditional-compilation branch scope: the analysis sees the BUILD's branch.

A C-preprocessor group is a scope (author's ruling 2026-10-08: one branch ∪ the
text outside every group; branches never visible to each other), and the emitted
C++ keeps every branch — the branch cut belongs to the C++ compiler.  What these
tests pin is the ANALYSIS side of that: `src/hir/branch_scope.compiled_lines`
must answer "does this file's build compile this source line?" correctly, and
must answer `None` — never a guess — whenever it cannot be sure, because a
wrong line set silently drops code the build does compile.

The defect it exists for (016 json-fortran / `json_kinds.F90`): every branch of
the `IK` chain declares `integer, parameter :: IK = ...`, the build's own
`#else` says `int32`, and alforce folded the FIRST branch's `int8` (1 byte) —
so a generic specific's dummy was typed 1 byte against a 4-byte actual and the
unit produced no `.cpp` (H008).  `test_the_first_branch_does_not_win` is that
case in miniature.
"""

from __future__ import annotations

import shutil

import pytest

from src.hir import branch_scope
from src.steps.step2_preproc import preprocess_file

needs_gfortran = pytest.mark.skipif(
    shutil.which("gfortran") is None,
    reason="-E needs the gfortran driver")


def _compiled(tmp_path, body: str, name: str = "t.F90"):
    """`compiled_lines` for *body*, through the real preprocess step."""
    src = tmp_path / name
    src.write_text(body, encoding="utf-8")
    pre = preprocess_file(str(src))
    return pre["compiled_lines"]


# A four-way chain whose FIRST branch is not the one this build takes — the
# shape of json_kinds' IK, reduced to the two lines that decide it.
_CHAIN = """\
module m
  implicit none
#ifdef A
  integer, parameter, public :: IK = 1
#elif B
  integer, parameter, public :: IK = 2
#else
  integer, parameter, public :: IK = 4
#endif
end module m
"""


@needs_gfortran
def test_only_the_builds_branch_is_compiled(tmp_path):
    """The active branch's line is compiled; the others are not."""
    lines = _compiled(tmp_path, _CHAIN)
    assert lines is not None, "the question was answerable — it must be answered"
    text = (tmp_path / "t.F90").read_text().split("\n")
    active = [n for n in lines if "IK = 4" in text[n - 1]]
    dropped = [n for n in lines if "IK = 1" in text[n - 1]
               or "IK = 2" in text[n - 1]]
    assert active, "the #else branch is what gfortran compiles"
    assert not dropped, (
        "a branch this build does not compile must not be reported compiled: "
        f"{[text[n - 1] for n in dropped]}")


@needs_gfortran
def test_a_macro_that_is_defined_moves_the_compiled_line(tmp_path):
    """Redefining the macro moves the answer — it is the build's, not the text's.

    The analysis must follow the file's own macro state, which is why the
    answer is taken from the preprocessor rather than pattern-matched off the
    conditional directives.
    """
    src = tmp_path / "t.F90"
    src.write_text(_CHAIN, encoding="utf-8")
    pre = preprocess_file(str(src), defines=["-DB"])
    lines = pre["compiled_lines"]
    assert lines is not None
    text = pre["preprocessed_text"].split("\n")
    assert any("IK = 2" in text[n - 1] for n in lines)
    assert not any("IK = 4" in text[n - 1] for n in lines)


@needs_gfortran
def test_the_first_branch_does_not_win(tmp_path):
    """A chain whose first branch differs from the build's: the build's wins.

    This is the defect in miniature (the `IK = int8` vs `int32` fold), stated
    as the property rather than the mechanism: the compiled set must contain
    the LAST branch's line and none of the earlier ones.
    """
    lines = _compiled(tmp_path, _CHAIN)
    text = (tmp_path / "t.F90").read_text().split("\n")
    first = next(n for n, line in enumerate(text, 1) if "IK = 1" in line)
    last = next(n for n, line in enumerate(text, 1) if "IK = 4" in line)
    assert first not in lines and last in lines


@needs_gfortran
def test_a_file_without_a_conditional_has_no_answer(tmp_path):
    """No group → `None` (nothing to decide), so the guard is a no-op."""
    body = "module m\n  implicit none\n  integer :: k = 1\nend module m\n"
    assert _compiled(tmp_path, body) is None


def test_a_file_without_gfortran_is_never_guessed(tmp_path, monkeypatch):
    """No driver → `None`, never a fabricated line set.

    `None` is the only safe answer here: a wrong set drops code the build
    compiles.  Pinned by removing the driver from PATH rather than by trusting
    the branch.
    """
    src = tmp_path / "t.F90"
    src.write_text(_CHAIN, encoding="utf-8")
    monkeypatch.setattr(branch_scope.shutil, "which", lambda _name: None)
    assert branch_scope.compiled_lines(_CHAIN, str(src)) is None


@needs_gfortran
def test_numbering_that_does_not_line_up_is_refused(tmp_path):
    """An `#include` expansion makes the markers another file's → `None`.

    The line markers describe whichever file the preprocessor last entered, so
    once an include is expanded the numbers are no longer this text's.  Reading
    them anyway would delete lines by a foreign numbering — the failure this
    bail-out exists to prevent.  Called on the authority directly: the
    preprocess step resolves a resolvable `#include` before this runs, so the
    construct only reaches here as an unresolvable one.
    """
    inc = tmp_path / "inc.inc"
    inc.write_text("  integer :: from_inc\n", encoding="utf-8")
    body = ("module m\n  implicit none\n#include \"%s\"\n"
            "#ifdef A\n  integer :: k\n#endif\nend module m\n" % inc)
    assert branch_scope.compiled_lines(
        body, str(tmp_path / "t.F90"), is_fixed=False) is None


def test_is_compiled_is_true_unless_the_answer_says_no():
    """`None` (nothing to decide) counts as compiled; only `False` excludes."""
    class _S:
        compiled = None

    class _No:
        compiled = False

    class _Yes:
        compiled = True

    class _Bare:
        pass

    assert branch_scope.is_compiled(_S())
    assert not branch_scope.is_compiled(_No())
    assert branch_scope.is_compiled(_Yes())
    # A statement a later pass synthesized carries no answer at all.
    assert branch_scope.is_compiled(_Bare())
