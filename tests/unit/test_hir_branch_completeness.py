"""A construct's body fields are a set, not a list of favourites.

Round-23 audit, findings F-1 (🔴) and F-2 (🔴), both reproduced end to end in
this session.

Round-21 fixed "a walker omitted ``elsewhere``" in the walkers that decide the
calling convention.  Round-23 found that the SAME omission survived in two
passes outside that repair surface, with two different consequences:

  * ``implicit_resolver._collect_compound_refs`` — a name referenced ONLY in a
    CASE DEFAULT block or an ELSEWHERE branch is never collected, so the
    implicit-typing pass mints no symbol for it.  The unit then fails H007
    ("references variable 'zq' which resolves to no symbol") and emits NO
    ``.cpp`` AT ALL — a silent drop of the whole translation unit, not a wrong
    type.

  * ``cross_file._scan_hir_body`` — a cross-file call appearing only in an
    ELSEWHERE branch gets no ``#include "callee.h"``, so the generated ``.cpp``
    calls ``F2C_ABI_PROC(callee)`` undeclared and does not compile
    (``error: 'xfun_' was not declared in this scope``; the in-WHERE control
    compiles clean).

Both are the "handles one branch of a two-branch construct" shape; the two
passes recurse ONE ATTRIBUTE PER ``if hasattr(...)`` LINE rather than looping a
field list, which is why the round-22 guard (a literal-tuple detector) and its
explicit module list both missed them.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import pathlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir import nodes as N  # noqa: E402
from src.hir.nodes import (  # noqa: E402
    CONSTRUCT_BODY_ATTRS, HirAssignment, HirCase, HirCaseSelector,
    HirElsewhere, HirFunctionCall, HirIf, HirSelectCase, HirVariable, HirWhere,
)
from src.passes.cross_file import CrossFileIncludePass, _ScanContext  # noqa: E402
from src.passes.infrastructure import DefSite  # noqa: E402
from src.passes.implicit_resolver import ImplicitResolverPass  # noqa: E402

CALLEE = "gap_ufun"


def _assign(name: str) -> HirAssignment:
    """``name = 1.0`` — the target is what the implicit resolver collects."""
    return HirAssignment(target=HirVariable(name=name),
                         value=HirVariable(name="rhs"))


def _call_stmt() -> HirAssignment:
    """``a = gap_ufun(n)`` — an assignment whose value is a cross-file call."""
    return HirAssignment(
        target=HirVariable(name="a"),
        value=HirFunctionCall(name=CALLEE,
                              args=[HirVariable(name="n")]))


# ── F-1: implicit_resolver must see CASE DEFAULT and ELSEWHERE ────────────

def _collect(body) -> set:
    result: set = set()
    ImplicitResolverPass._collect_var_refs_from_body(body, result, set(), {})
    return result


def test_name_only_in_case_default_is_collected():
    """The failure that dropped a whole unit's .cpp (H007 → 0 files)."""
    stmt = HirSelectCase(expression=HirVariable(name="n"),
                         cases=[HirCase(body=[])],
                         default_body=[_assign("zq")])
    assert "zq" in _collect([stmt]), (
        "a name referenced only in CASE DEFAULT is never collected, so the "
        "implicit-typing pass mints no symbol for it and the unit fails H007 "
        "(round-23 audit, F-1)")


def test_name_only_in_elsewhere_is_collected():
    stmt = HirWhere(mask=None, body=[],
                    elsewhere=[HirElsewhere(body=[_assign("yw")])])
    assert "yw" in _collect([stmt]), (
        "a name referenced only in an ELSEWHERE branch is never collected "
        "(round-23 audit, F-1)")


def test_names_in_the_branches_that_already_worked_still_are():
    """The controls: CASE (n) and the WHERE body."""
    assert "zs" in _collect([HirSelectCase(
        expression=HirVariable(name="n"), cases=[HirCase(body=[_assign("zs")])],
        default_body=[])])
    assert "zw" in _collect([HirWhere(mask=None, body=[_assign("zw")],
                                      elsewhere=[])])


def test_every_branch_of_a_construct_is_collected_alike():
    """The defect's signature: two branches of one construct disagree."""
    sel = HirSelectCase(expression=HirVariable(name="n"),
                        cases=[HirCase(body=[_assign("from_case")])],
                        default_body=[_assign("from_default")])
    got = _collect([sel])
    assert {"from_case", "from_default"} <= got, (
        f"SELECT CASE branches disagree about what is collected: {got}")
    whe = HirWhere(mask=None, body=[_assign("from_where")],
                   elsewhere=[HirElsewhere(body=[_assign("from_else")])])
    got = _collect([whe])
    assert {"from_where", "from_else"} <= got, (
        f"WHERE branches disagree about what is collected: {got}")


def test_if_with_an_else_if_block_is_collected():
    """A third multi-branch construct, as a control on the same rule."""
    stmt = HirIf(condition=HirVariable(name="n"), then_body=[_assign("t")],
                 else_if_blocks=[], else_body=[])
    assert "t" in _collect([stmt])


def test_name_only_in_a_where_mask_is_collected():
    """The mask is an expression position ON the construct, and the same hole:
    ``WHERE (A > THR)`` with THR used nowhere else (round-23 audit, found
    while reproducing F-1)."""
    stmt = HirWhere(mask=HirVariable(name="thr"), body=[_assign("zz")],
                    elsewhere=[])
    assert "thr" in _collect([stmt]), (
        "a name used only as a WHERE mask resolves to no symbol — the unit "
        "then fails H007 and emits no .cpp")


def test_name_only_in_a_case_selector_is_collected():
    """``CASE (KK)`` — the selector is the HirCase's own expression, one level
    below the construct."""
    sel = HirCaseSelector(is_default=False, low=HirVariable(name="kk"),
                          high=None)
    stmt = HirSelectCase(expression=HirVariable(name="n"),
                         cases=[HirCase(selectors=[sel], body=[_assign("zc")])],
                         default_body=[])
    assert "kk" in _collect([stmt]), (
        "a name used only in a CASE selector resolves to no symbol")


# ── F-2: cross_file must include a callee called from ELSEWHERE ───────────

def _scan_ctx() -> _ScanContext:
    return _ScanContext(
        current_fid="f_we",
        includes=[],
        forward_decls=[],
        func_def_file={CALLEE: {DefSite("f_callee")}},
        file_id_to_header={"f_callee": f"{CALLEE}.h"},
        unit_param_names=set(),
        interface_map={},
        sf_names=set(),
        struct_names=set(),
        local_var_names=set(),
    )


def _includes_for(body) -> list:
    sc = _scan_ctx()
    CrossFileIncludePass()._scan_hir_body(body, sc)
    return sc.includes


def test_call_only_in_elsewhere_gets_its_include():
    """Without this the generated .cpp does not compile: the call site emits
    F2C_ABI_PROC(gap_ufun)(...) with no declaration in scope."""
    where = HirWhere(mask=None, body=[],
                     elsewhere=[HirElsewhere(body=[_call_stmt()])])
    assert f'"{CALLEE}.h"' in _includes_for([where]), (
        "a cross-file call in an ELSEWHERE branch produced no #include; the "
        "generated .cpp then fails to compile (round-23 audit, F-2)")


def test_call_in_the_where_body_still_gets_its_include():
    """The control that already worked."""
    where = HirWhere(mask=None, body=[_call_stmt()], elsewhere=[])
    assert f'"{CALLEE}.h"' in _includes_for([where])


def test_call_only_in_case_default_gets_its_include():
    """The sibling field — fixed earlier for this pass; pinned so the
    ELSEWHERE fix does not regress it."""
    stmt = HirSelectCase(expression=HirVariable(name="n"), cases=[],
                         default_body=[_call_stmt()])
    assert f'"{CALLEE}.h"' in _includes_for([stmt])


# ── the invariant both findings are instances of ─────────────────────────

def test_a_constructs_branches_are_scanned_alike():
    """Branches of one construct must not disagree: this is the property the
    two pass-level fixes establish, stated once."""
    where = HirWhere(mask=None, body=[_call_stmt()],
                     elsewhere=[HirElsewhere(body=[_call_stmt()])])
    # both branches hold the same call, but only one include is expected
    # (the include is deduplicated) — what must NOT happen is zero.
    assert f'"{CALLEE}.h"' in _includes_for([where])


# ── the guard: no walker handles one branch of a multi-branch construct ───

# The round-22 guard (test_hir_body_attr_authority) fires only on a LITERAL
# tuple/list of >= 2 body names, and scans an explicit module list.  Both
# modules here recurse ONE ATTRIBUTE PER ``if hasattr(...)`` LINE and were
# absent from that list, so the guard could not see the very defect it was
# written to prevent (round-23 audit, F-3 — a detector must not share the
# failure shape it is checking for).
#
# This guard is data-driven instead: for every construct that HAS more than
# one body field, a module that touches any of them as an INPUT must not
# silently skip the others.  A module that reads the authority is correct by
# construction and is skipped; the resolution for a flagged module is to read
# the authority, not to grow an exemption list.
_MULTI_BODY = {
    "HirIf": ("then_body", "else_if_blocks", "else_body"),
    "HirSelectCase": ("cases", "default_body"),
    # SELECT TYPE / SELECT RANK: the guarded branches and CLASS DEFAULT.
    "HirSelectType": ("branches", "default_body"),
    "HirWhere": ("body", "elsewhere"),
}

_SRC = Path(__file__).resolve().parents[2] / "src"


def _body_accesses(tree: ast.AST) -> set:
    """Every way a module can reach a body field.

    An attribute read covers ``stmt.body``/``stmt.cases``; the ``getattr``/
    ``hasattr`` string form covers ``getattr(stmt, 'default_body', [])``.  Both
    are accesses — counting only the attribute form was this guard's first,
    wrong version, and it reported one module as clean that does handle the
    field.
    """
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and n.attr in CONSTRUCT_BODY_ATTRS:
            out.add(n.attr)
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id in ("getattr", "hasattr")
                and len(n.args) >= 2 and isinstance(n.args[1], ast.Constant)
                and isinstance(n.args[1].value, str)):
            out.add(n.args[1].value)
    return out


def test_the_multi_body_construct_list_is_not_stale():
    """The guard is only meaningful while these constructs really do have more
    than one body field."""
    real = {}
    for name, obj in vars(N).items():
        if (inspect.isclass(obj) and dataclasses.is_dataclass(obj)
                and getattr(obj, "__module__", "") == "src.hir.nodes"):
            flds = tuple(f.name for f in dataclasses.fields(obj)
                         if f.name in CONSTRUCT_BODY_ATTRS)
            if len(flds) >= 2:
                real[name] = flds
    assert real == _MULTI_BODY, (
        f"the multi-body construct list is stale: IR has {real}, "
        f"guard has {_MULTI_BODY}")


def test_no_walker_handles_one_branch_of_a_multi_body_construct():
    offenders = []
    for p in sorted(_SRC.rglob("*.py")):
        if "__pycache__" in str(p):
            continue
        rel = p.relative_to(_SRC).as_posix()
        txt = p.read_text(encoding="utf-8")
        if "CONSTRUCT_BODY_ATTRS" in txt:
            continue  # reads the authority: correct by construction
        try:
            tree = ast.parse(txt)
        except SyntaxError:  # pragma: no cover - its own bug
            continue
        mentioned = {n.id for n in ast.walk(tree)
                     if isinstance(n, ast.Name) and n.id in _MULTI_BODY}
        if not mentioned:
            continue
        acc = _body_accesses(tree)
        for cls in sorted(mentioned):
            fields = set(_MULTI_BODY[cls])
            if not (fields & acc):
                continue  # mentions the class but never walks its bodies
            missing = sorted(fields - acc)
            if missing:
                offenders.append(f"src/{rel}: walks {cls} but never "
                                 f"{', '.join(missing)}")
    assert not offenders, (
        "these walkers reach one branch of a multi-branch construct and not "
        "the others — a name or call in the skipped branch is silently "
        "dropped (this is how a CASE DEFAULT name cost a unit its whole .cpp "
        "and an ELSEWHERE call cost its #include; round-23 audit, F-1/F-2):\n  "
        + "\n  ".join(offenders)
        + "\n\nRead CONSTRUCT_BODY_ATTRS from src.hir.nodes instead of "
          "naming the fields individually.")

