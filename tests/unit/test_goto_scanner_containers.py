"""A GOTO anywhere in a construct must be visible to the label scanners.

Round-24 audit, finding F-6 (🔴).  Three separate walkers each spelled out
their own container list, and all three omitted ``default_body`` and
``elsewhere``:

  * ``src/cpp_ir/analysis.body_has_goto_to`` — its ONLY caller is
    ``_lower_hir_do``, which uses it to decide whether a DO's terminal label
    may be stripped.  An invisible GOTO means the label is stripped and the
    emitted C++ still jumps to it:

        error: label 'label_30' used but not defined

    and the tool reports the unit as fine ("Generated 1 file(s), 0 error(s)").

  * ``src/lowering/entry_hir._hir_scan_goto_targets`` and
    ``src/passes/lower_to_cppir.LowerToCppIRPass._scan_goto_targets`` — they
    collect the labels an ENTRY / main body must keep, so the same omission
    drops the target from the set the continuation decision uses.

All three share the round-20/21/23 root cause: a walker that hand-spells which
fields hold containers instead of reading the authority.  The two IR layers
need their OWN authority (``cpp_ir`` may not import ``src.hir`` — the layer
contract in pyproject.toml), and ``lowering`` must import from
``src.hir.nodes`` directly rather than ``src.passes.hir_utils``, which would
be a ``lowering -> passes`` edge.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.cpp_ir.cpp_types import CppFundamentalType  # noqa: E402
from src.cpp_ir.nodes import (  # noqa: E402
    CppCompound, CppElsewhere, CppForallStmt, CppFor, CppGoto, CppIf,
    CppLambda, CppVarDecl, CppWhereStmt, CppWhile,
)
from src.cpp_ir.analysis import body_has_goto_to  # noqa: E402
from src.hir.nodes import (  # noqa: E402
    HirCase, HirElsewhere, HirGoto, HirSelectCase, HirWhere,
)
from src.lowering.entry_hir import _hir_scan_goto_targets  # noqa: E402


def _int_var(name: str) -> CppVarDecl:
    return CppVarDecl(name=name, type=CppFundamentalType("int", 4))


# ── the CppIR walker (body_has_goto_to) ──────────────────────────────────

def test_goto_in_a_where_body_is_seen():
    """The audit's F-6 reproduction, at the unit level."""
    assert body_has_goto_to([CppWhereStmt(body=[CppGoto(label=30)],
                                          elsewhere=[])], 30) is True, (
        "a GOTO in a WHERE body is invisible, so the DO terminal label is "
        "stripped and the emitted C++ fails to compile")


def test_goto_in_an_elsewhere_branch_is_seen():
    assert body_has_goto_to(
        [CppWhereStmt(body=[], elsewhere=[CppElsewhere(body=[CppGoto(label=31)])])],
        31) is True


def test_goto_in_a_forall_is_seen():
    assert body_has_goto_to([CppForallStmt(body=[CppGoto(label=32)])], 32) is True


def test_goto_in_a_lambda_is_seen():
    assert body_has_goto_to([CppLambda(body=[CppGoto(label=33)])], 33) is True


def test_the_scanner_still_sees_the_shapes_it_always_did():
    """Controls — these must keep working (they are what the hand-written
    list did cover)."""
    assert body_has_goto_to([CppGoto(label=1)], 1) is True
    assert body_has_goto_to([CppCompound(stmts=[CppGoto(label=2)])], 2) is True
    assert body_has_goto_to([CppFor(body=[CppGoto(label=3)])], 3) is True
    assert body_has_goto_to([CppWhile(body=[CppGoto(label=4)])], 4) is True
    assert body_has_goto_to(
        [CppIf(then_body=[], else_body=[CppGoto(label=5)])], 5) is True


def test_the_scanner_does_not_invent_a_goto():
    assert body_has_goto_to(
        [CppWhereStmt(body=[_int_var("x")], elsewhere=[])], 99) is False
    assert body_has_goto_to([_int_var("y")], 99) is False


# ── the HIR walker (_hir_scan_goto_targets) ──────────────────────────────

def test_select_case_default_goto_target_is_collected():
    """A GOTO inside CASE DEFAULT is a target the ENTRY/main continuation
    must keep; missing it drops the label definition from the emitted C++."""
    stmt = HirSelectCase(
        cases=[HirCase(body=[])],
        default_body=[HirGoto(target_label=30)])
    targets: set = set()
    _hir_scan_goto_targets([stmt], targets)
    assert 30 in targets, (
        "a GOTO in a SELECT CASE DEFAULT block is not collected, so the "
        "label it targets is not kept (round-24 audit, F-6)")


def test_where_elsewhere_goto_target_is_collected():
    stmt = HirWhere(mask=None, body=[],
                    elsewhere=[HirElsewhere(body=[HirGoto(target_label=31)])])
    targets: set = set()
    _hir_scan_goto_targets([stmt], targets)
    assert 31 in targets


def test_the_targets_that_always_worked_still_are():
    """Controls: a plain GOTO, an IF branch, a CASE branch."""
    for stmt, want in (
            (HirGoto(target_label=1), 1),
            (HirWhere(mask=None, body=[HirGoto(target_label=2)], elsewhere=[]), 2),
            (HirSelectCase(cases=[HirCase(body=[HirGoto(target_label=3)])],
                           default_body=[]), 3)):
        targets: set = set()
        _hir_scan_goto_targets([stmt], targets)
        assert want in targets, f"lost the label {want} from {type(stmt).__name__}"
