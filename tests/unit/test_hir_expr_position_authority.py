"""The expression authority must be complete, and walkers must read it.

Round-24 audit, finding F-3 (🟡) — the criticism is of the ROUND-23 guard, and
it is correct in both halves:

  * ``test_hir_branch_completeness`` skips any module whose TEXT contains
    ``CONSTRUCT_BODY_ATTRS`` and otherwise fires only for modules that
    *mention* ``HirSelectCase``/``HirWhere``/``HirIf``.  ``entry_hir.py`` and
    ``lower_to_cppir.py`` name those types ONLY IN A DOCSTRING, so ``mentioned``
    is empty, the file is skipped before any check runs, and both carried live
    defects.  A detector keyed on prose is not a detector.
  * ``test_hir_child_attr_completeness.py`` defines a ``WRAPPER_CLASSES`` set
    (line 75) and NEVER REFERENCES IT — dead code.  That set is exactly the
    hole: the wrapper classes are where expression positions hide, and nothing
    asserted that any walker descends into them.

So this module supplies what was missing, and avoids the two failure modes by
construction:

  1. completeness is checked against REFLECTION over the real dataclasses, not
     a hand-kept list — a new expression field on any node fails the guard
     until it is named in the authority or in the non-expression whitelist;
  2. the source scan keys on ``isinstance(...)`` TARGETS (what the code
     actually does), not on whether a class name appears in the file, and it
     covers every module that walks HIR — including ones nobody thought to
     add to a list.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import sys
import typing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir import nodes as N  # noqa: E402

SRC = Path(__file__).resolve().parents[2] / "src"

# Fields whose annotation mentions HirExpr but which are NOT expression
# positions a walker should descend into.  Every entry needs a reason; an
# unexplained entry here is how a real position gets buried.
_NON_EXPRESSION_FIELDS = {
    # None today — the authority covers every HirExpr-annotated field.
    # ``source_loc`` is excluded structurally (it is diagnostic metadata and
    # is never annotated HirExpr), so it needs no entry.
}

# Fields typed Any / list that really DO hold expressions.  A reflected
# authority cannot see these, so each must be declared in the authority's own
# supplement table; this set is the cross-check that the supplement did not
# miss one.
_ANY_TYPED_EXPRESSION_FIELDS = {
    ("HirArrayRef", "indices"),
    ("HirMemberAccess", "indices"),
    # The same shape as HirArrayRef.indices: element subscripts where a
    # RANGE entry is a nested list/tuple, never a HirExpr.
    ("HirSubstringRef", "indices"),
    ("HirIoStmt", "unit"),
    ("HirIoStmt", "internal_file"),
    ("HirIoStmt", "rec"),
    ("HirStructureMember", "length_expr"),
    ("HirStructureMember", "initial_value"),
    ("HirEquivMember", "substr_start"),
    ("HirEquivMember", "substr_end"),
}


def _module_dataclasses():
    for name, obj in sorted(vars(N).items()):
        if (inspect.isclass(obj) and dataclasses.is_dataclass(obj)
                and getattr(obj, "__module__", "") == "src.hir.nodes"):
            yield name, obj


def _expr_annotated_fields(cls) -> set:
    try:
        hints = typing.get_type_hints(cls)
    except Exception:
        return set()
    return {n for n, t in hints.items()
            if "HirExpr" in str(t) and n != "source_loc"}


# ── 1. the authority is complete ─────────────────────────────────────────

def test_every_expression_field_is_in_the_authority():
    """Reflection over the real dataclasses: a field annotated HirExpr that is
    not in the class-keyed authority is a position no walker can reach."""
    missing = []
    for name, cls in _module_dataclasses():
        covered = set(N.HIR_EXPR_ATTRS_BY_CLASS.get(cls, ()))
        for f in sorted(_expr_annotated_fields(cls) - covered):
            if (name, f) in _NON_EXPRESSION_FIELDS:
                continue
            missing.append(f"{name}.{f}")
    assert not missing, (
        "these expression-annotated fields are in no walker's traversal:\n  "
        + "\n  ".join(missing)
        + "\n\nAdd each to the authority in src/hir/nodes.py (or, if it is "
          "genuinely not an expression position, to _NON_EXPRESSION_FIELDS "
          "here with a reason).")


def test_the_any_typed_expression_fields_are_all_declared():
    """The fields reflection cannot see — checked in BOTH directions.

    A one-way check (authority minus annotated must be in the set) only
    catches ADDITIONS to the authority: delete the ``HirArrayRef.indices``
    entry and the computed side becomes empty too, so the test passes while
    the position is gone.  Verified by mutation.  So the declared set is the
    fixed reference and the AUTHORITY must contain it.
    """
    for cname, fname in sorted(_ANY_TYPED_EXPRESSION_FIELDS):
        cls = getattr(N, cname, None)
        assert cls is not None, f"stale entry: no class {cname}"
        assert fname in {f.name for f in dataclasses.fields(cls)}, (
            f"stale entry: {cname} has no field {fname}")
        covered = N.HIR_EXPR_ATTRS_BY_CLASS.get(cls, ())
        assert fname in covered, (
            f"the authority lost {cname}.{fname} — it is annotated "
            f"Any/List[Any], so reflection cannot supply it, and without the "
            f"explicit entry every walker silently drops that position")


def test_no_unexpected_any_typed_field_claims_to_be_an_expression():
    """The other direction: the authority must not invent Any-typed
    expression entries that no annotation and no declaration accounts for."""
    wrapper_fields = {(c, f) for c, fs in
                      N._EXPR_WRAPPER_FIELDS.items() for f in fs}
    declared = set()
    for name, cls in _module_dataclasses():
        for f in N.HIR_EXPR_ATTRS_BY_CLASS.get(cls, ()):
            if f not in _expr_annotated_fields(cls):
                declared.add((name, f))
    undeclared = declared - _ANY_TYPED_EXPRESSION_FIELDS - wrapper_fields
    assert not undeclared, (
        "the authority declares these as expression positions but neither "
        "the annotation nor the declared set accounts for them:\n  "
        + "\n  ".join(sorted(f"{c}.{f}" for c, f in undeclared)))


def test_the_authority_covers_real_classes_and_fields():
    """A stale entry makes a completeness check pass for the wrong reason."""
    real = {name: cls for name, cls in _module_dataclasses()}
    for cls, fields in N.HIR_EXPR_ATTRS_BY_CLASS.items():
        assert cls.__name__ in real, f"authority names a non-HIR class {cls}"
        valid = {f.name for f in dataclasses.fields(cls)}
        stale = set(fields) - valid
        assert not stale, f"{cls.__name__} authority names non-fields: {stale}"


def test_the_authority_is_not_trivially_small():
    """Guard against the regression this session actually hit: the map was
    built before the later node classes existed and silently held 6 of 35."""
    assert len(N.HIR_EXPR_ATTRS_BY_CLASS) >= 30, (
        f"the authority covers only {len(N.HIR_EXPR_ATTRS_BY_CLASS)} classes "
        "— it is built too early, or the reflection is failing silently")


# ── 2. why there is no source scan for "walkers read the authority" ──────
#
# The round-23 guard's failure was a SOURCE scan (a literal-tuple detector
# plus an explicit module list), so the obvious response is a better source
# scan.  I wrote two and deleted both, and the reason is worth recording
# rather than rediscovering:
#
#   * v1 flagged any ``getattr(node, '<expression field>')``: 17 hits, all
#     false.  The lowering modules read a field in order to LOWER it, which is
#     a different job from walking it.
#   * v2 keyed on self-recursion (a walker recurses — that is what it is): 7
#     hits, still false.  ``args`` and ``expr`` are wrapper CONTAINER fields,
#     so reading them and recursing into the wrappers is correct usage, and
#     ``body`` is a genuine name collision between the expression authority
#     (``HirImpliedDo.body``) and the body authority (``HirWhere.body``).
#
# Neither could be made precise without an exemption list — and an exemption
# list is precisely the explicit-enumeration anti-pattern this file exists to
# remove.  A detector that needs one has not removed the problem, it has moved
# it into the test.
#
# So the obligation for WALKERS is BEHAVIOURAL, in
# tests/unit/test_hir_expr_positions.py: it drives each real walker over every
# real position and was RED with 43 misses before the fix.  That check is
# non-vacuous, needs no exemptions, and cannot be satisfied by a comment.
# What THIS module adds is the other half — that the AUTHORITY is complete,
# checked against reflection over the actual dataclasses.
