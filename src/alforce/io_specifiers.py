"""I/O specifier vocabulary — the single source of truth.

Round-27 finding 4 (and its sibling finding 1) were the same shape: the set
of I/O specifiers was hand-listed in several places that had drifted apart.

* ``passes/implicit_resolver.py`` listed 12 INQUIRE result attributes,
* ``parser/parser.py`` listed 15 of them in ``_assign_inquire_spec``,
* and ``char``-valued OPEN/CLOSE specifiers were listed a third time in
  ``_CHAR_EXPR_IO_SPECS``.

A missing entry in one of those lists is silent: the specifier's variable is
never registered as an implicit local, or its bare identifier is quoted as a
string literal instead of referenced.  Whether that is currently *reachable*
is a separate question — ``symbol_collector`` keeps the full IMPLICIT rules
as a fallback, which is why the audit's finding 1 was falsified on
consequence.  The shape still stands: nothing made the lists agree, so the
next specifier added to the AST would silently miss whichever consumer its
author did not think of.  That is a (b) — a registered vocabulary with no
authority and no guard — and this module is the authority.

The authority is **derived from the AST**, not re-listed: ``IoStatement``'s
own fields *are* the I/O specifier vocabulary, so a specifier that adds a
field is picked up here with no edit.  That is the only property that makes
the guard able to catch what its author did not anticipate
(``guard-must-not-share-the-defects-shape``).
"""

from __future__ import annotations

import dataclasses
from typing import FrozenSet

from alforce.ast_nodes import IoStatement


def _io_statement_fields() -> FrozenSet[str]:
    """Every field of the I/O statement node — the derivable case set."""
    return frozenset(f.name for f in dataclasses.fields(IoStatement))


# ── INQUIRE result specifiers ────────────────────────────────────────
#
# Every specifier whose value the statement assigns into a *variable*
# (``EXIST=X``, ``NAME=X``, ...), as opposed to an expression operand.
#
# Derived by the ``_var`` suffix convention the node already uses, plus
# ``iolength_expr`` — the one result-valued specifier spelled differently
# (``IOLENGTH=`` takes an I/O list, not a variable).  Both halves are
# checked against the node's real fields by the guard, so a stale name here
# cannot let a completeness check pass for the wrong reason.
#
# This is only complete because ``IoStatement`` now DECLARES all of them:
# nine of these were previously set by ``setattr`` on the parser side and so
# were absent from ``dataclasses.fields()``, which is why a derived guard
# over the node used to be impossible.
INQUIRE_RESULT_VARS: FrozenSet[str] = frozenset(
    n for n in _io_statement_fields() if n.endswith("_var")
) | frozenset({"iolength_expr"})

# The floor is a literal with its motive: ``IoStatement`` declared 14
# ``_var`` fields plus ``iolength_expr`` = 15 result specifiers when this
# authority was created (round-27, after the missing nine were declared).
# A derived set that silently came back nearly empty — the failure mode
# ``HIR_EXPR_ATTRS_BY_CLASS`` once hit, installed 6 of 35 — must fail here
# rather than pass a vacuous completeness check.
MIN_INQUIRE_RESULT_VARS = 15


# ── OPEN/CLOSE char-expr specifiers ──────────────────────────────────
#
# Specifiers whose value is a scalar-default-char-expr (F2018 R1209): a bare
# identifier is a VARIABLE reference, not a string literal, so ``FORM=FORMAT``
# must emit ``form(format)`` and never ``form("format")``.  ``FILE=`` follows
# the same rule but is handled separately (ast_to_hir resolves it through its
# quote convention), so it is deliberately not listed.
#
# This one is a semantic classification the AST does not carry, so it is
# declared rather than derived.  The guard therefore checks it from both
# sides instead: every member must be a real ``IoStatement`` field (no stale
# names), and the consuming parser branch must match it exactly.
CHAR_EXPR_IO_SPECS: FrozenSet[str] = frozenset({
    "status", "access", "form", "blank", "position", "action", "delim",
    "sign", "decimal", "pad",
})

MIN_CHAR_EXPR_IO_SPECS = 10
