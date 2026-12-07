"""The CppIR body walkers must descend into CppWhereStmt (and share one list).

Round-21 audit, findings H-7 (🟢) and H-8 (🟢).

``src/cpp_ir/validation._stmt_child_bodies`` declares itself the SINGLE
authority for "which fields hold a body" and lists CppWhile, CppForallStmt,
CppWhereStmt and CppLambda — the four constructs round-20 D-2 found missing
from two walkers.  Two walkers in ``src/cpp_ir/transform.py`` still spell
their own container list and never descend into ``CppWhereStmt`` (or
``CppForallStmt`` in the dedup case):

  * ``_has_goto_or_label`` — reports "no goto here" for a WHERE branch that
    contains one, which is the guard for whether a WRITE hoist needs to be
    protected from a GOTO crossing it;
  * ``dedup_cpp_var_decls`` — a duplicate declaration nested in a WHERE body
    survives.

Neither produces a wrong ANSWER today (a WRITE hoisted without a guard still
runs, and no temp CppVarDecl is currently emitted inside a WHERE body), which
is why they are 🟢 rather than 🔴.  They are the same defect class as H-1..H-6
though, and the fix is the same: read the authority.

The authority gains a companion that yields the ATTRIBUTE NAMES (not just the
lists) because a walker that rewrites must assign back; both live in
``src/cpp_ir/nodes.py``, beside the dataclasses whose shape they describe.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.cpp_ir.cpp_types import CppFundamentalType  # noqa: E402
from alforce.cpp_ir.nodes import (  # noqa: E402
    CppCompound, CppElsewhere, CppForallStmt, CppGoto, CppVarDecl,
    CppWhereStmt, cpp_stmt_body_attrs,
)
from alforce.cpp_ir.transform import (  # noqa: E402
    _has_goto_or_label, dedup_cpp_var_decls,
)


def _int_var(name: str) -> CppVarDecl:
    return CppVarDecl(name=name, type=CppFundamentalType("int", 4))


# ── the authority itself ─────────────────────────────────────────────────

def test_the_authority_names_every_container():
    assert cpp_stmt_body_attrs(CppCompound(stmts=[])) == ("stmts",)
    assert set(cpp_stmt_body_attrs(CppWhereStmt(body=[], elsewhere=[]))) == {
        "prelude", "body", "elsewhere"}
    assert cpp_stmt_body_attrs(CppForallStmt(body=[])) == ("body",)
    # a leaf statement owns no body
    assert cpp_stmt_body_attrs(CppGoto(label=1)) == ()


def test_the_authority_covers_every_statement_list_field():
    """Reflection: every CppStatement subclass field holding a statement list
    must appear in the authority, or a walker reading it never sees the
    statements inside (this is how CppWhereStmt was missed)."""
    import dataclasses
    import inspect
    import re
    from alforce.cpp_ir import nodes as CN

    stmt_pat = re.compile(r"\bCppStatement\b")
    missing = []
    for name, obj in sorted(vars(CN).items()):
        if not (inspect.isclass(obj) and dataclasses.is_dataclass(obj)
                and getattr(obj, "__module__", "") == "alforce.cpp_ir.nodes"):
            continue
        attrs = set(cpp_stmt_body_attrs(obj()))
        for f in dataclasses.fields(obj):
            t = str(f.type)
            if not t.startswith("List[") or not stmt_pat.search(t):
                continue
            # CppFunction/CppTranslationUnit are not statements: their bodies
            # are walked from the unit level, not through this authority.
            if name in ("CppFunction", "CppTranslationUnit"):
                continue
            if f.name not in attrs:
                missing.append(f"{name}.{f.name} ({t})")
    assert not missing, (
        "these CppIR statement-list fields are in no walker's traversal:\n  "
        + "\n  ".join(missing)
        + "\n\nAdd each to _BODY_ATTRS_BY_CLASS in src/cpp_ir/nodes.py.")


# ── H-7: the goto guard ──────────────────────────────────────────────────

def test_goto_guard_sees_a_goto_in_a_where_body():
    where = CppWhereStmt(body=[CppGoto(label=10)], elsewhere=[])
    assert _has_goto_or_label([where]) is True, (
        "a GOTO inside a WHERE body was not seen — a WRITE hoist would be "
        "placed unguarded across it")


def test_goto_guard_sees_a_goto_in_an_elsewhere_branch():
    where = CppWhereStmt(body=[], elsewhere=[CppElsewhere(body=[CppGoto(label=11)])])
    assert _has_goto_or_label([where]) is True, (
        "a GOTO inside an ELSEWHERE branch was not seen")


def test_goto_guard_does_not_invent_a_goto():
    where = CppWhereStmt(body=[_int_var("a")], elsewhere=[])
    assert _has_goto_or_label([where]) is False, (
        "the guard reported a goto that is not there")


def test_goto_guard_still_sees_the_shapes_it_always_did():
    from alforce.cpp_ir.nodes import CppFor, CppIf, CppWhile
    assert _has_goto_or_label([CppGoto(label=1)]) is True
    assert _has_goto_or_label([CppFor(body=[CppGoto(label=2)])]) is True
    assert _has_goto_or_label([CppWhile(body=[CppGoto(label=3)])]) is True
    assert _has_goto_or_label(
        [CppIf(then_body=[], else_body=[CppGoto(label=4)])]) is True
    assert _has_goto_or_label([_int_var("x")]) is False


# ── H-8: the duplicate-declaration dedup ─────────────────────────────────

def test_dedup_reaches_a_declaration_inside_a_where_body():
    where = CppWhereStmt(body=[_int_var("x")], elsewhere=[])
    out = dedup_cpp_var_decls([_int_var("x"), where])
    assert len(out) == 2, "the outer declaration must be kept in place"
    body = out[1].body
    assert body == [], (
        f"a duplicate declaration survived inside a WHERE body: {body!r}")


def test_dedup_reaches_a_declaration_inside_an_elsewhere_branch():
    where = CppWhereStmt(
        body=[], elsewhere=[CppElsewhere(body=[_int_var("y")])])
    out = dedup_cpp_var_decls([_int_var("y"), where])
    assert out[1].elsewhere[0].body == [], (
        "a duplicate declaration survived inside an ELSEWHERE branch")


def test_dedup_keeps_a_declaration_that_is_not_a_duplicate():
    where = CppWhereStmt(body=[_int_var("fresh")], elsewhere=[])
    out = dedup_cpp_var_decls([_int_var("other"), where])
    assert len(out[1].body) == 1, "a non-duplicate declaration was removed"
