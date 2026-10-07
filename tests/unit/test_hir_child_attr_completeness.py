"""Every HIR child attribute must be reachable through the shared authority.

Round-20 audit, group C finding 2.  ``io_list``/``fmt_expr``/``file_expr``
were missing from ``call_counts._scan`` and
``call_abi_classifier._classify_stmt`` — the two walks that decide the calling
convention — so a call inside an I/O statement was counted and classified in
one context but not another:

    X = FF(C)        → f2c_r4 FF_(void*, void*);   (2 slots)
    PRINT *, FF(C)   → f2c_r4 FF_(void*);          (1 slot)

The repair was not "add three names to two lists": it was to define the child
attribute sets ONCE (``src/hir/nodes.py``, beside the dataclasses whose shape
they describe) and have every walker read them.  A list that lives in one
place can still be forgotten in that one place, though — so this test derives
the truth by reflection over the dataclasses and fails when a child field is
added without being listed.

That is the point: the defect was not a wrong list, it was a list that could
fall behind the node shape without anything noticing.  Add a field to
``HirIoStmt`` that holds an expression — this test fails until the authority
names it, and every walker follows the authority automatically.
"""

from __future__ import annotations

import dataclasses
import inspect
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir import nodes as N  # noqa: E402
from src.hir.nodes import HIR_EXPR_CHILD_ATTRS, HIR_EXPR_ITEM_ATTRS  # noqa: E402
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS  # noqa: E402


def _node_classes():
    """Every dataclass defined in src.hir.nodes (the node vocabulary)."""
    out = {}
    for name, obj in vars(N).items():
        if (inspect.isclass(obj) and dataclasses.is_dataclass(obj)
                and getattr(obj, "__module__", "") == "src.hir.nodes"):
            out[name] = obj
    return out


NODE_CLASSES = _node_classes()
_NODE_NAMES = set(NODE_CLASSES) - {"CppType", "HirUnitKind"}
_FIELD_TYPE_RE = re.compile(r"\b(" + "|".join(sorted(_NODE_NAMES)) + r")\b")

# Fields that hold a WRAPPER node rather than an expression or a body: the
# wrapper is not itself a statement or expression, and every walker reaches
# the expressions inside it through the wrapper's own fields — which are
# checked here in their own right (``HirCallArg.expr``, ``HirDataPair.value``,
# ``HirCaseSelector.low`` ...).  Listing a field here is a statement that
# "the expressions under it are covered elsewhere", so the tests below check
# each wrapper's own fields too.
WRAPPER_FIELDS = {
    "args",        # List[HirCallArg]  → covered by HirCallArg.expr checks
    "groups",      # List[List[HirEquivMember]] → equivalence aliasing, no expr
    "members",     # List[HirStructureMember]  → type components, no expr
    "bindings",    # List[HirStructureBinding] → type-bound procedures, no expr
    "variables",   # List[HirSymbol]          → declarations, walked separately
    "dimensions",  # List[HirDim]             → checked as its own fields
    # Unit-level structure, not statement-level children: a unit's parameter
    # and ENTRY tables are read by the pass drivers (and HirParam/HirEntry hold
    # no expressions), while the body and the CONTAINS tree are walked through
    # _unit_bodies.  No expression can hide behind these.
    "params", "entries", "contains",
}

# Wrapper node classes: not HirStmt/HirExpr, but reached as a child field.
WRAPPER_CLASSES = {"HirCallArg", "HirCaseSelector", "HirDataPair", "HirDim",
                   "HirEquivMember", "HirCrayPointerPair", "HirStructureMember",
                   "HirSymbol", "HirParam", "HirEntry", "HirAllocation"}


def _child_fields(cls):
    """(field_name, is_list) for every field of *cls* holding a node."""
    for f in dataclasses.fields(cls):
        if f.name in ("cpp_type", "return_type"):
            continue  # CppIR types, not HIR children
        if not _FIELD_TYPE_RE.search(str(f.type)):
            continue
        yield f.name, "List" in str(f.type)


def test_expression_children_are_all_listed():
    """A field holding a child must be named by the shared authority (or be a
    documented wrapper/body field)."""
    unlisted = []
    for cname, cls in sorted(NODE_CLASSES.items()):
        if cname in ("CppType", "HirUnitKind"):
            continue
        for fname, _is_list in _child_fields(cls):
            if fname in HIR_EXPR_CHILD_ATTRS or fname in HIR_EXPR_ITEM_ATTRS:
                continue
            if fname in CONSTRUCT_BODY_ATTRS or fname in WRAPPER_FIELDS:
                continue
            unlisted.append(f"{cname}.{fname}")
    assert not unlisted, (
        "these HIR child attributes are reached by no walker — a call behind "
        "one of them would be counted in one context and not another:\n  "
        + "\n  ".join(unlisted)
        + "\n\nAdd each to HIR_EXPR_CHILD_ATTRS / HIR_EXPR_ITEM_ATTRS (both in "
          "src/hir/nodes.py), or — if it holds a wrapper node or a statement "
          "body — to WRAPPER_FIELDS / CONSTRUCT_BODY_ATTRS here with the "
          "reason it is covered elsewhere.")


def test_the_authority_lists_no_field_that_does_not_exist():
    """A stale name in the authority is dead weight that hides a real gap
    (and makes the completeness check pass for the wrong reason)."""
    known = set()
    for cls in NODE_CLASSES.values():
        known.update(f.name for f in dataclasses.fields(cls))
    stale = [a for a in set(HIR_EXPR_CHILD_ATTRS) | set(HIR_EXPR_ITEM_ATTRS)
             if a not in known]
    assert not stale, (
        f"the child-attribute authority names fields no node has: {sorted(stale)}")


def test_the_io_attributes_that_started_this_are_listed():
    """The specific regression: an I/O statement's item list, its format
    expression and its internal-file expression."""
    for attr in ("io_list", "fmt_expr", "file_expr"):
        assert attr in HIR_EXPR_CHILD_ATTRS + HIR_EXPR_ITEM_ATTRS, (
            f"{attr} is not reachable through the shared authority — "
            "a call inside an I/O statement is silently dropped again")
