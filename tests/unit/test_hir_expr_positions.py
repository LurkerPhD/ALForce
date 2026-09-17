"""Every expression POSITION of a node must be reachable by every walker.

Round-24 audit.  Rounds 20-23 fixed walkers that spelled their own *statement
body* list; round 23 closed the last branch-level holes.  Round 24 found the
same disease one level down, in the **expression** authority.

The authority (``HIR_EXPR_CHILD_ATTRS`` / ``HIR_EXPR_ITEM_ATTRS``) is a **flat
tuple of field names**.  A name in it means "SOME node has this field", not
"ThisClass has this field".  So a walker does::

    getattr(stmt, 'shape', None)      # None — 'shape' lives on HirAllocation

and silently moves on.  Worse, the wrapper positions that DO work today work
by **name collision**: ``HirAllocation.shape`` is reached only because
``'shape'`` happens to be an authority name, and only by the walkers that
recurse blindly into any list.  The isinstance-dispatch walkers miss them.

The measured consequences (each reproduced end to end in this session):

  * ``implicit_resolver`` mints no symbol for a name used only in one of these
    positions → H007 → **the whole unit emits no .cpp at all**;
  * ``cross_file`` emits no ``#include`` → the generated .cpp does not compile;
  * ``call_abi_classifier`` leaves the argument unclassified → the call site
    and the declaration disagree on the ABI slot count.

This module pins the *positions*; ``test_hir_expr_position_authority.py`` pins
the authority itself and its completeness guard.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir.call_counts import _scan as count_scan  # noqa: E402
from src.hir.nodes import (  # noqa: E402
    HirAllocate, HirAllocation, HirArrayConstructor, HirArrayRef, HirAssignment,
    HirCase, HirCaseSelector, HirDoLoop, HirForall, HirForallIndex,
    HirFunctionCall, HirGoto, HirIf, HirImpliedDo, HirMemberAccess,
    HirPointerAssignment, HirSelectCase, HirSubstringRef, HirVariable,
)
from src.passes.cross_file import CrossFileIncludePass, _ScanContext  # noqa: E402
from src.passes.infrastructure import DefSite  # noqa: E402
from src.passes.hir_utils import collect_func_calls  # noqa: E402
from src.passes.generic_interface_resolve import _walk_expr_calls  # noqa: E402
from src.passes.implicit_resolver import ImplicitResolverPass  # noqa: E402

MARK = "gap_mark"


def _call(name: str = MARK) -> HirFunctionCall:
    """A call to an undefined procedure — the thing every walker must find."""
    return HirFunctionCall(name=name, args=[])


def _range_pair() -> list:
    """``a(i:j)`` lowers to ``indices=[[lo, hi]]`` — a PLAIN python list, not a
    HirExpr.  Five of the six walkers drop a call inside those bounds."""
    return [_call(), _call()]


# ── the positions, as (label, statement-or-expression factory) ────────────

POSITIONS = {
    # construct head expressions — the round-24 F-1/F-2 shape
    "DoLoop.while_condition": lambda: HirDoLoop(while_condition=_call()),
    "DoLoop.start": lambda: HirDoLoop(start=_call()),
    "Goto.computed_expr": lambda: HirGoto(computed_expr=_call()),
    # subscript / substring / member expressions
    "SubstringRef.start": lambda: HirSubstringRef(name="s", start=_call()),
    "SubstringRef.end": lambda: HirSubstringRef(name="s", end=_call()),
    "SubstringRef.target": lambda: HirSubstringRef(name="s", target=_call()),
    "MemberAccess.indices": lambda: HirMemberAccess(member="m", indices=[_call()]),
    "ArrayRef.indices": lambda: HirArrayRef(name="a", indices=[_call()]),
    "ArrayRef.range_pair": lambda: HirArrayRef(name="a", indices=[_range_pair()]),
    # constructors / implied-do
    "ArrayConstructor.elements": lambda: HirArrayConstructor(elements=[_call()]),
    "ImpliedDo.body": lambda: HirImpliedDo(body=[_call()]),
    "ImpliedDo.start": lambda: HirImpliedDo(start=_call()),
    "ImpliedDo.end": lambda: HirImpliedDo(end=_call()),
    # pointers
    "PointerAssignment.array_bounds": lambda: HirPointerAssignment(
        array_bounds=[_call()]),
    # wrappers reached through a list field
    "ForallIndex.start": lambda: HirForall(indices=[HirForallIndex(start=_call())]),
    "ForallIndex.end": lambda: HirForall(indices=[HirForallIndex(end=_call())]),
    "Allocation.shape": lambda: HirAllocate(allocations=[HirAllocation(shape=[_call()])]),
    "Allocation.target": lambda: HirAllocate(allocations=[HirAllocation(target=_call())]),
    "CaseSelector.low": lambda: HirSelectCase(
        cases=[HirCase(selectors=[HirCaseSelector(low=_call())])]),
    "CaseSelector.high": lambda: HirSelectCase(
        cases=[HirCase(selectors=[HirCaseSelector(high=_call())])]),
}

# ── the walkers, as (label, driver) ───────────────────────────────────────

def _drive_implicit(node) -> set:
    result: set = set()
    ImplicitResolverPass._collect_from_expr(node, result, set(), {})
    return result


def _drive_cross_file(node) -> set:
    found: set = set()
    sc = _ScanContext(
        current_fid="f", includes=[], forward_decls=[],
        func_def_file={}, file_id_to_header={}, unit_param_names=set(),
        interface_map={}, sf_names=set(), struct_names=set(),
        local_var_names=set())
    # record every call target the scan reaches
    sc.func_def_file = {MARK: {DefSite("f_other")}}
    sc.file_id_to_header = {"f_other": f"{MARK}.h"}
    CrossFileIncludePass()._scan_expr_for_calls(node, sc)
    if f'"{MARK}.h"' in sc.includes:
        found.add(MARK)
    return found


def _drive_hir_utils(node) -> set:
    result: set = set()
    collect_func_calls(node, result)
    return result


def _drive_call_counts(node) -> set:
    totals: dict = {}
    count_scan(node, totals, {}, {})
    return set(totals)


def _drive_gi_walk(node) -> set:
    found: set = set()
    _walk_expr_calls(node, lambda c: found.add(c.name))
    return found


WALKERS = {
    "hir_utils.collect_func_calls": _drive_hir_utils,
    "call_counts._scan": _drive_call_counts,
    "generic_interface_resolve._walk_expr_calls": _drive_gi_walk,
    "implicit_resolver._collect_from_expr": _drive_implicit,
    "cross_file._scan_expr_for_calls": _drive_cross_file,
}


def test_every_walker_reaches_every_expression_position():
    """The whole matrix.  One test so a failure names both the position and
    the walker, and so the matrix cannot be trimmed by deleting a case."""
    misses = []
    for pos_name, factory in sorted(POSITIONS.items()):
        node = factory()
        for walker_name, drive in sorted(WALKERS.items()):
            try:
                got = drive(node)
            except Exception as exc:  # a walker crashing is itself a finding
                misses.append(f"{walker_name} RAISED on {pos_name}: {exc!r}")
                continue
            if MARK not in got:
                misses.append(f"{walker_name} MISSES {pos_name}")
    assert not misses, (
        "these walkers do not reach these expression positions — a call (or a "
        "variable name) there is silently dropped, which costs the unit its "
        "whole .cpp or the generated file its #include:\n  "
        + "\n  ".join(misses))


# ── the positions that already work, pinned so a fix cannot regress them ──

def test_bare_call_node_is_reached_by_every_walker():
    """The floor: a call handed directly to a walker must be found.  If this
    fails the walker is broken outright, and the matrix above proves nothing."""
    for walker_name, drive in sorted(WALKERS.items()):
        assert MARK in drive(_call()), f"{walker_name} lost a bare call node"


# Walkers that take a STATEMENT (they dispatch on the node's class and then
# walk its expression fields).  The expression-only walkers take an
# expression; handing them a statement is not a position they should reach,
# so the controls below are split accordingly.
_STMT_WALKERS = ("hir_utils.collect_func_calls", "call_counts._scan",
                 "generic_interface_resolve._walk_expr_calls")


def test_the_assignment_value_still_works():
    """Control: the position every STATEMENT walker has always handled.  If
    this fails after the authority rewrite, the rewrite is broken rather than
    merely incomplete.

    The two expression-only walkers are excluded because an expression walker
    handed a statement is not a position it is supposed to reach:
    ``cross_file`` drives HirAssignment from ``_scan_assign_stmt`` and
    ``implicit_resolver`` from ``_collect_stmt_leaf_refs``.
    """
    node = HirAssignment(target=HirVariable(name="x"), value=_call())
    for walker_name in _STMT_WALKERS:
        assert MARK in WALKERS[walker_name](node), (
            f"{walker_name} lost HirAssignment.value — a regression, not a "
            "remaining gap")


def test_the_expression_letter_of_each_walker_still_works():
    """Control: a bare call handed to each walker in the form it accepts."""
    for walker_name, drive in sorted(WALKERS.items()):
        assert MARK in drive(_call()), (
            f"{walker_name} lost a bare HirFunctionCall")


# ── the STATEMENT entry point, which the matrix above does not cover ──────
#
# The matrix drives each walker's EXPRESSION entry point.  The pipeline
# reaches construct heads (a DO's bounds, its WHILE condition, an IF's
# condition) from the STATEMENT dispatcher instead, through a different
# function — so a walker can pass the whole matrix and still drop them.  That
# is not hypothetical: this session's first fix passed all 20 positions and
# still left ``DO WHILE (n < limit)`` failing end to end, because
# ``_collect_compound_refs`` hand-named ``start``/``end``/``step`` and never
# read ``while_condition``.  These tests drive the statement path.

def _collect_from_unit(body) -> set:
    from src.hir.nodes import HirUnit, HirUnitKind
    result: set = set()
    ImplicitResolverPass._collect_var_refs_from_body(
        HirUnit(kind=HirUnitKind.PROGRAM, name="p", body=list(body)).body,
        result, set(), {})
    return result


def _types_from_unit(body) -> set:
    """The names the pass would MINT AS VARIABLES for this unit.

    Collection and typing are two different questions — "does the unit
    reference this name" vs "does it become a typed variable" — and the
    round-24 regression lived in the gap between them (a name collected and
    then dropped from ``func_call_names`` was minted by typing).
    """
    from src.hir.nodes import HirUnit, HirUnitKind
    from src.type_mapping import TypeMappingFlags
    hu = HirUnit(kind=HirUnitKind.PROGRAM, name="p", body=list(body))
    refs: set = set()
    func_names: set = set()
    first_locs: dict = {}
    ImplicitResolverPass._collect_var_refs_from_body(
        hu.body, refs, func_names, first_locs)
    return set(ImplicitResolverPass()._type_undeclared_vars(
        refs, set(), func_names, set(), {}, TypeMappingFlags(), set(), hu,
        first_locs, unit_defined_procs=ImplicitResolverPass._collect_defined_procs(hu)))


def test_do_while_condition_is_reachable_from_the_statement_dispatcher():
    """``DO WHILE (n < limit)`` with ``limit`` nowhere else."""
    assert "limit" in _collect_from_unit(
        [HirDoLoop(while_condition=HirVariable(name="limit"), body=[])]), (
        "the DO WHILE condition is not collected from the statement "
        "dispatcher, so the name gets no symbol and the unit emits no .cpp")


def test_construct_heads_are_reachable_from_the_statement_dispatcher():
    """The other construct heads, same path: a DO's bounds, an IF condition."""
    assert "lo" in _collect_from_unit([HirDoLoop(start=HirVariable(name="lo"),
                                                body=[])])
    assert "cond" in _collect_from_unit(
        [HirIf(condition=HirVariable(name="cond"))])


# ── a CALL's name is a procedure, not a variable ─────────────────────────

def test_a_call_name_is_not_minted_as_a_variable():
    """Collecting an INTRINSIC call's name as a variable mints a symbol for it
    and the declaration then shadows the intrinsic itself:

        f2c_r4 present_ = {0};
        if (present_(_p_y)) {   // error: 'present_' cannot be used as a function

    That is what a blanket ``getattr(expr, 'name', '')`` did — a real
    regression of my round-24 rewrite, caught only by the full e2e
    (36 CPP_BUILD_FAIL across optional_arg / using_intrinsics / gap_mapfns_entry
    and friends), which is the whole reason the gate is not optional.

    NOTE on what this asserts.  The *collector* does record the name (a
    procedure reference is a name the unit uses); what must not happen is the
    name becoming a **typed variable**.  The first round-24 fix put a
    name-keyed ``INTRINSIC_NAMES`` filter right here, and that filter is what
    later broke ``gap_xfldef`` (``AND``/``OR`` are intrinsic names AND the
    statement functions it defines) — see
    ``test_stmt_func_vs_intrinsic_name.py``.  The discriminator now lives in
    typing (``_collect_defined_procs``), so this test checks the emitted TYPES,
    which is the behaviour that matters, not the set membership that was the
    old mechanism.
    """
    names = _collect_from_unit([HirIf(condition=HirFunctionCall(
        name="present", args=[HirVariable(name="y")]))])
    assert "y" in names, "the call's argument must still be collected"
    types = _types_from_unit([HirAssignment(
        target=HirVariable(name="f"),
        value=HirFunctionCall(name="present", args=[HirVariable(name="y")]))])
    assert "present" not in types, (
        "the intrinsic call's name was MINTED AS A VARIABLE — the generated "
        f"declaration will shadow the intrinsic function: {types}")


def test_a_user_function_is_still_collected_as_a_call():
    """Control: a non-intrinsic call name IS a name this unit uses."""
    names = _collect_from_unit([HirIf(condition=HirFunctionCall(
        name="my_func", args=[]))])
    assert "my_func" in names
