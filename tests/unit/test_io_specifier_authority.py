"""The I/O specifier vocabulary must have one authority, and every consumer
must match it.

Round-27 finding 4 (and its sibling finding 1) were one shape: the set of I/O
specifiers was hand-listed in several consumers and the lists had drifted.
Measured before this authority existed::

    passes/implicit_resolver.py   12 INQUIRE result attributes listed
    parser/parser.py              15 listed
    IoStatement (the AST node)    16 ``_var`` fields actually exist

Nothing made those agree, so a specifier added to the node would silently
miss whichever consumer its author did not think of — a variable never
registered as an implicit local, or a bare identifier quoted as a string
literal instead of referenced.

The four parts of the guard (a completeness guard that lacks any one of them
passes under mutation):

1. **Derived, not listed.**  ``INQUIRE_RESULT_VARS`` is computed from
   ``dataclasses.fields(IoStatement)``, so a new specifier field is picked up
   with no edit here.  The parts of this file that name strings name them in
   the CONSUMERS' source, which is what is being checked against.
2. **Bidirectional.**  Authority → consumer (every member is known to each
   consumer) AND consumer → authority (no consumer names a specifier the
   authority does not).
3. **Non-trivial floor.**  The derivation must return at least
   ``MIN_INQUIRE_RESULT_VARS``; a derivation that silently collapsed to a
   handful would otherwise pass a vacuous check.
4. **No stale names.**  Every member must be a real field of ``IoStatement``
   — a stale name is worse than a missing one, because it lets a
   completeness check pass for the wrong reason.

Mutation check (performed when this guard was written): delete an entry from
``implicit_resolver``'s list → ``test_consumers_cover_every_specifier``
fires; add a bogus ``"foo_var"`` to it → ``test_consumers_name_no_unknown``
fires; add a ``_var`` field to ``IoStatement`` without touching a consumer →
the first test fires.
"""

from __future__ import annotations

import ast
import dataclasses
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.ast_nodes import IoStatement  # noqa: E402  (needs the path above)
from alforce.io_specifiers import (  # noqa: E402
    CHAR_EXPR_IO_SPECS,
    INQUIRE_RESULT_VARS,
    MIN_CHAR_EXPR_IO_SPECS,
    MIN_INQUIRE_RESULT_VARS,
)

ROOT = Path(__file__).resolve().parents[2]

# Consumers that must agree with the authority.  A new consumer is added
# here; the guard then fails until that consumer uses the authority.
INQUIRE_RESULT_CONSUMERS = [
    "src/alforce/passes/implicit_entity.py",
    "src/alforce/passes/reference_inventory.py",
]


def _string_literals(path: str, suffix: str) -> set:
    """Every string literal ending in *suffix* inside the I/O-statement handler.

    Derived from the source under test by AST, scoped to the ``IO_STATEMENT``
    / ``IoStatement`` branch so unrelated statement handlers (such as
    ``alternate_var`` on RETURN or ``stat_var`` on ALLOCATE) are not conflated
    with INQUIRE I/O specifiers.
    """
    tree = ast.parse((ROOT / path).read_text())
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and (
            "IO_STATEMENT" in ast.unparse(node.test)
            or "IoStatement" in ast.unparse(node.test)
        ):
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Constant)
                    and isinstance(sub.value, str)
                    and sub.value.endswith(suffix)
                ):
                    found.add(sub.value)
    return found


def test_authority_is_derived_and_nontrivial():
    """Part 1 + 3: the set is computed from the node, and not nearly empty."""
    derived = {f.name for f in dataclasses.fields(IoStatement)
               if f.name.endswith("_var")}
    assert len(derived) >= MIN_INQUIRE_RESULT_VARS, (
        f"the derivation returned only {len(derived)} specifiers "
        f"(floor {MIN_INQUIRE_RESULT_VARS}) — it has silently stopped "
        "tracking IoStatement's fields")
    assert derived <= INQUIRE_RESULT_VARS, (
        f"authority is missing {sorted(derived - INQUIRE_RESULT_VARS)}")
    # ``iolength_expr`` is the one result-valued specifier not spelled
    # ``*_var``; it must be present AND must be a real field.
    assert "iolength_expr" in INQUIRE_RESULT_VARS
    assert "iolength_expr" in {f.name for f in dataclasses.fields(IoStatement)}
    assert INQUIRE_RESULT_VARS - derived == {"iolength_expr"}, (
        "the authority carries a name that is not an IoStatement field "
        f"(stale): {sorted(INQUIRE_RESULT_VARS - derived - {'iolength_expr'})}")


def _consumer_uses_authority(rel: str, authority: str) -> bool:
    """Whether the module reads *authority* instead of hand-listing."""
    tree = ast.parse((ROOT / rel).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if any(a.name == authority for a in node.names):
                return True
        # A bare Name reference counts too (e.g. ``sorted(INQUIRE_RESULT_VARS)``).
        if isinstance(node, ast.Name) and node.id == authority:
            return True
    return False


def test_consumers_cover_every_specifier():
    """Part 2a, authority → consumer: complete by use, or by matching list.

    A consumer that reads the authority is complete by construction; one that
    still hand-lists must at least match it.  Both arms are needed: the first
    is the fix, the second keeps an un-migrated consumer honest, and neither
    may be satisfiable by an incomplete hand-list.
    """
    missing = {}
    for rel in INQUIRE_RESULT_CONSUMERS:
        if _consumer_uses_authority(rel, "INQUIRE_RESULT_VARS"):
            continue
        named = _string_literals(rel, "_var")
        gap = (INQUIRE_RESULT_VARS - {"iolength_expr"}) - named
        if gap:
            missing[rel] = sorted(gap)
    assert not missing, (
        "consumer neither reads src.io_specifiers.INQUIRE_RESULT_VARS nor "
        "lists every specifier — extend the authority instead of a "
        f"hand-list: {missing}")


def test_consumers_name_no_unknown():
    """Part 2b, consumer → authority: no consumer may invent a specifier.

    Holds even for a consumer that reads the authority: any OTHER ``_var``
    name it spells is a stale or misspelled specifier.
    """
    unknown = {}
    for rel in INQUIRE_RESULT_CONSUMERS:
        named = _string_literals(rel, "_var")
        extra = named - INQUIRE_RESULT_VARS
        if extra:
            unknown[rel] = sorted(extra)
    assert not unknown, (
        "consumer names a specifier that is not an IoStatement field (stale "
        f"or misspelled): {unknown}")


def _defines(path: str, name: str) -> bool:
    """Whether the module ASSIGNS *name* (a local definition, not a use)."""
    tree = ast.parse((ROOT / path).read_text())
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        for t in targets:
            if isinstance(t, ast.Name) and t.id == name:
                return True
    return False


def test_char_expr_specs_are_real_fields_and_the_parser_uses_them():
    """The char-expr vocabulary is declared, so it needs its own both-ways check."""
    fields = {f.name for f in dataclasses.fields(IoStatement)}
    assert len(CHAR_EXPR_IO_SPECS) >= MIN_CHAR_EXPR_IO_SPECS
    assert CHAR_EXPR_IO_SPECS <= fields, (
        f"stale name(s) in CHAR_EXPR_IO_SPECS: "
        f"{sorted(CHAR_EXPR_IO_SPECS - fields)}")

    # The parser must READ the authority, not DEFINE a local copy.  Importing
    # the name is the fix; assigning to it is the defect that drifted.
    assert not _defines("src/alforce/parser/statement_kernel.py", "_CHAR_EXPR_IO_SPECS"), (
        "statement_kernel.py defines a local _CHAR_EXPR_IO_SPECS again — import it "
        "from alforce.io_specifiers instead")
    assert _consumer_uses_authority("src/alforce/parser/statement_kernel.py",
                                    "CHAR_EXPR_IO_SPECS"), (
        "statement_kernel.py no longer reads the CHAR_EXPR_IO_SPECS authority")
