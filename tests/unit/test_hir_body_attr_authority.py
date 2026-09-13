"""Every walker must read the body-attribute authority, not spell its own.

Round-21 audit.  The H-2 defect (🔴) was not a wrong list in one place — it was
that ``CONSTRUCT_BODY_ATTRS`` was read by two passes while EIGHT others
hand-wrote a four-name version of it.  When ``HirWhere.elsewhere`` turned out
to be a body field, the two passes that read the authority got it right by
construction and the eight copies did not — and the two that decide the
calling convention (``call_counts._scan`` and
``CallABIClassifierPass._classify_stmt``) failing together meant the slot count
and the call site agreed on a WRONG convention:

    WHERE (a > 1.0)
       a = 0.0
    ELSEWHERE
       a = FF(C, I)      ! emitted with no hidden length and no declaration
    END WHERE

The authority is only as good as the walkers' obligation to read it.  There
was no such obligation, and the round-20 guard (which checks EXPRESSION
attributes) could not see any of this — so both the three stale names the list
had accumulated (``elseif_bodies``, ``elsewhere_body``, ``where_body``) and
the missing ``elsewhere`` passed it.

This module supplies the missing obligation:

  * a SOURCE scan that fails any pass which hand-writes one of the body field
    names in a traversal, and
  * a reflection check that the authority itself names only real fields and
    covers every statement-list attribute the HIR has.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir import nodes as N  # noqa: E402
from src.hir.nodes import CONSTRUCT_BODY_ATTRS  # noqa: E402

SRC = Path(__file__).resolve().parents[2] / "src"

# The body attributes.  A walker that needs to descend must read
# CONSTRUCT_BODY_ATTRS rather than name these individually.
BODY_NAMES = {"body", "then_body", "else_body", "else_if_blocks",
              "cases", "default_body", "elsewhere"}

# Names in the authority that are NOT statement-list attributes on their own
# node — ``cases`` holds HirCase objects and ``else_if_blocks`` holds
# HirElseIf objects, both of which then carry ``body``.  A walker recursing
# through them still needs to know the case objects are there, so they stay in
# the authority; this set only documents why a hand-written list is tempting.
_WRAPPER_BODY_NAMES = {"cases", "else_if_blocks", "elsewhere"}

# Files that legitimately name body fields WITHOUT being a walker:
#   - each IR layer DEFINES the authority for its own nodes (that is where the
#     list is supposed to be spelled out — once);
#   - hir_utils re-exports the HIR one.
# Every other module must READ the authority.  ``cpp_ir/nodes.py`` defines the
# CppIR counterpart (cpp_stmt_body_attrs); its own list is checked by
# tests/unit/test_cpp_stmt_body_attrs.py instead.
_EXEMPT = {
    "hir/nodes.py",
    "cpp_ir/nodes.py",
    "passes/hir_utils.py",
}


def _iter_src():
    for p in sorted(SRC.rglob("*.py")):
        rel = p.relative_to(SRC).as_posix()
        if "__pycache__" in rel:
            continue
        yield p, rel


def _hand_written_body_lists(tree: ast.AST):
    """Yield (lineno, names) for each literal tuple/list of >=2 body names.

    A tuple that mixes body names with expression attributes (the legitimate
    ``HIR_EXPR_CHILD_ATTRS`` style) is not this pattern: the check is for a
    list where MOST names are body fields, which is the copied-walker shape.
    """
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Tuple, ast.List)):
            continue
        names = set()
        for el in node.elts:
            if isinstance(el, ast.Constant) and isinstance(el.value, str):
                names.add(el.value)
        body_hits = names & BODY_NAMES
        if len(body_hits) >= 2:
            yield node.lineno, sorted(body_hits)


def test_no_walker_hand_writes_a_body_attribute_list():
    offenders = []
    for path, rel in _iter_src():
        if rel in _EXEMPT:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover - a syntax error is its own bug
            continue
        for lineno, names in _hand_written_body_lists(tree):
            offenders.append(f"src/{rel}:{lineno} spells {names}")
    assert not offenders, (
        "these walkers spell their own body-attribute list instead of reading "
        "the shared authority — a body field added to the IR will be silently "
        "skipped by every one of them (this is exactly how a call in an "
        "ELSEWHERE branch lost its ABI slot):\n  " + "\n  ".join(offenders)
        + "\n\nHIR walkers:  from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS"
          "\nCppIR walkers: from src.cpp_ir.nodes import cpp_stmt_body_attrs"
    )


def test_the_authority_names_only_fields_that_exist():
    """A stale name is worse than a missing one: it makes a completeness
    check pass for the wrong reason (three had accumulated)."""
    known = set()
    for name, obj in vars(N).items():
        if (inspect.isclass(obj) and dataclasses.is_dataclass(obj)
                and getattr(obj, "__module__", "") == "src.hir.nodes"):
            known.update(f.name for f in dataclasses.fields(obj))
    stale = [a for a in CONSTRUCT_BODY_ATTRS if a not in known]
    assert not stale, (
        f"CONSTRUCT_BODY_ATTRS names fields no node has: {stale}")


def test_every_statement_list_attribute_is_covered():
    """Every List[<statement node>] field on a HIR node must be named by the
    authority, or a walker reading it will never see the statements inside."""
    stmt_names = {"HirStmt", "HirElseIf", "HirElsewhere", "HirCase"}
    pat = re.compile(r"\b(" + "|".join(sorted(stmt_names)) + r")\b")
    missing = []
    for name, obj in sorted(vars(N).items()):
        if not (inspect.isclass(obj) and dataclasses.is_dataclass(obj)
                and getattr(obj, "__module__", "") == "src.hir.nodes"):
            continue
        for f in dataclasses.fields(obj):
            t = str(f.type)
            if not t.startswith("List") or not pat.search(t):
                continue
            # case/entry/param lists are not statement BODIES
            if f.name in ("params", "entries", "variables", "indices"):
                continue
            if f.name not in CONSTRUCT_BODY_ATTRS:
                missing.append(f"{name}.{f.name} ({t})")
    assert not missing, (
        "these statement-list attributes are in no walker's traversal:\n  "
        + "\n  ".join(missing)
        + "\n\nAdd each to CONSTRUCT_BODY_ATTRS in src/hir/nodes.py.")


def test_the_specific_elsewhere_gap_is_closed():
    """The field that started this: HirWhere has TWO body fields."""
    assert "body" in CONSTRUCT_BODY_ATTRS
    assert "elsewhere" in CONSTRUCT_BODY_ATTRS, (
        "HirWhere.elsewhere is a body field; without it a call in an "
        "ELSEWHERE branch is invisible to every walker (round-21 audit, H-2)")
