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
    "hir/source_model.py",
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


# ── stale field names in hasattr guards ──────────────────────────────────

# HIR-walking modules: a `hasattr`/`getattr` guard there is about an HIR node,
# so a field name it uses must exist on one.  Deliberately an explicit list
# rather than "every module" — `type_mapping` and the parser have their OWN
# node vocabularies where `base` (e.g. on a FortranType) is legitimate, and a
# blanket scan would flag them (it did, on the first run of this test).
_HIR_WALKING_MODULES = (
    "passes/hir_utils.py",
    "passes/forward_decls.py",
    "passes/call_abi_classifier.py",
    "passes/char_to_hollerith.py",
    "passes/hollerith_resolve_pass.py",
    "passes/operator_overload_resolve.py",
    "passes/flow_analysis.py",
    "passes/generic_interface_resolve.py",
    "passes/symbol_collector.py",
    "hir/call_counts.py",
)


def test_hir_walkers_do_not_guard_on_a_field_no_hir_node_has():
    """A ``hasattr(x, 'field')`` guard in a HIR walker naming a field no HIR
    node defines is dead code — and if a real traversal was nested under it,
    that traversal is dead too.  Round-22 found exactly that:
    ``hasattr(expr, 'base')`` guarded a subscript walk, silently dropping
    ``a%b(k)``'s ``k`` from the collected variable names.

    SCOPE NOTE (round-23 audit, F-3): ``_HIR_WALKING_MODULES`` below is an
    explicit list, and this module's other detector fires only on a LITERAL
    tuple of >= 2 body names — so a pass that recurses one attribute per
    ``if hasattr(...)`` line and is not in this list is invisible to BOTH, and
    two such passes carried live defects (implicit_resolver and cross_file
    drop a whole branch of a two-branch construct).  Filling the list in does
    not fix that shape; the data-driven guard in
    tests/unit/test_hir_branch_completeness.py does, by checking every module
    without needing to be told which ones to look at.  Add a module here only
    for the dead-guard scan; do not treat this list as the completeness rule.
    """
    known = set()
    for obj in vars(N).values():
        if (inspect.isclass(obj) and dataclasses.is_dataclass(obj)
                and getattr(obj, "__module__", "") == "src.hir.nodes"):
            known.update(f.name for f in dataclasses.fields(obj))
    # Non-HIR attributes a HIR walker legitimately probes.
    ALLOW = {"is_array", "is_procedure", "is_parameter", "is_intrinsic",
             "is_elemental", "cpp_name", "cpp_type", "source_loc", "units",
             "file_id", "kind", "name"}
    suspects = []
    for path, rel in _iter_src():
        if rel not in _HIR_WALKING_MODULES:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in ("hasattr", "getattr")
                    and len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str)):
                continue
            # The guard's OBJECT decides which layer it belongs to: a probe on
            # the pass CONTEXT (``ctx`` / ``ctx_pass`` / ``self._ctx``) is a
            # context-field read with a defensive default — the pass-metadata
            # contract covers it — not a HIR-node field guard.
            _target = node.args[0]
            _tname = (_target.id if isinstance(_target, ast.Name)
                      else _target.attr if isinstance(_target, ast.Attribute)
                      else "")
            if _tname in ("ctx", "ctx_pass", "_ctx"):
                continue
            fld = node.args[1].value
            if fld in known or fld in ALLOW or fld.startswith("_"):
                continue
            suspects.append(f"src/{rel}:{node.lineno} probes {fld!r}")
    assert not suspects, (
        "these HIR walkers probe a field no HIR node defines — the branch "
        "(and any traversal nested in it) is dead code:\n  "
        + "\n  ".join(suspects)
        + "\n\nIf the field belongs to another layer's node, add the module to "
          "_HIR_WALKING_MODULES' exclusions instead of leaving the guard.")


_PATH_A_CONSTRUCT_PASSES = (
    "passes/scope_collect.py",
    "passes/declaration_collect.py",
    "passes/association_closure.py",
    "passes/implicit_entity.py",
    "passes/reference_inventory.py",
    "passes/semantic_solve.py",
    "passes/operation_plan.py",
    "passes/storage_lifecycle_plan.py",
    "passes/name_export_plan.py",
)

_SOURCE_BODY_FIELD_NAMES = frozenset({
    "then_body", "else_if_blocks", "else_body",
    "cases", "default_body", "branches", "elsewhere_body", "unit_body",
})


def test_source_construct_body_fields_covers_all_construct_classes():
    from src.hir.source_model import SOURCE_CONSTRUCT_BODY_FIELDS
    from src.hir.source_program_builder import _CONSTRUCT_CLASSES

    assert set(SOURCE_CONSTRUCT_BODY_FIELDS) == set(_CONSTRUCT_CLASSES)
    for tag, fields in SOURCE_CONSTRUCT_BODY_FIELDS.items():
        assert fields, f"SOURCE_CONSTRUCT_BODY_FIELDS[{tag!r}] must be non-empty"


def test_path_a_passes_do_not_hand_write_construct_body_walkers():
    offenders: list[str] = []
    for rel in _PATH_A_CONSTRUCT_PASSES:
        path = SRC / rel
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Tuple, ast.List)):
                names = {
                    el.value
                    for el in node.elts
                    if isinstance(el, ast.Constant) and isinstance(el.value, str)
                }
                hits = names & _SOURCE_BODY_FIELD_NAMES
                if len(hits) >= 2:
                    offenders.append(f"src/{rel}:{node.lineno} spells {sorted(hits)}")
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and fn.name.startswith("_iter_") and "nested" in fn.name:
                offenders.append(f"src/{rel}:{fn.lineno} defines custom nested walker {fn.name}")
    assert not offenders, (
        "Path A passes must use SOURCE_CONSTRUCT_BODY_FIELDS / iter_source_nested_stmt_ids "
        "from src.hir.source_model:\n  " + "\n  ".join(offenders)
    )
