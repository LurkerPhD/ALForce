"""What a CRAY POINTEE denotes, shared by every layer that must decide.

``pointer (p, x)`` introduces ``x`` as a view over the storage ``p``
designates (F2018 as extended by the Cray pointer extension every compiler
supports).  The pointee is NOT an object of its own, and what it denotes
depends on the declaration that gave it a type:

* ``integer, external :: fnpte`` — a PROCEDURE.  ``fnpte`` denotes whatever
  procedure the pointer currently designates, so a reference is an indirect
  CALL through the pointer's address, and ``fnpte`` has no C++ storage.
* ``real arr(3)`` — an ARRAY, a view over the designated storage.
* ``integer var`` — a SCALAR view over the designated storage.

Both consumers this module serves need the PROCEDURE answer, and they sat in
different layers that may not import each other:

* ``passes.decl_resolution`` decides whether to wrap the pointee's type as
  ``CppArrayType(is_cray_pointee=True)``,
* ``lowering.stmt_hir._decl_should_skip`` decides whether the body may emit a
  local declaration for the name at all.

Two readers of one fact, so the fact is computed once here (root
``AGENTS.md`` §3: one traversal in ``src/hir/``, consumers import it).

WHY ``is_array`` IS NOT THE ANSWER.  The parser marks a pointee ``is_array``
from the POINTER statement's parenthesised form, and for a procedure pointee
that form carries no subscript at all — yet the flag still comes back True
with a placeholder ``dimensions`` whose upper bound is not a positive number.
So "is it an array?" must be asked as "does it state a real extent?", which is
the same test ``decl_resolution`` already applies before it wraps a type.
"""

from __future__ import annotations

from typing import Any


def cray_pointee_states_real_extent(sym: Any) -> bool:
    """Whether a Cray pointee's DIMENSIONS state a real extent.

    True means the pointee is an ARRAY over the designated storage; False
    means it is a SCALAR view, or a PROCEDURE (which has no storage at all —
    see ``cray_pointee_is_procedure``).

    The dimension's upper bound is the test, because the placeholder the
    parser emits for an unsubscripted POINTER statement carries none: a
    ``dim_expr`` of ``"0"`` or an absent bound is not an extent.
    """
    dims = getattr(sym, 'dimensions', None) or []
    for d in dims:
        upper = getattr(d, 'upper', None)
        if upper is not None and upper > 0:
            return True
    return False


def cray_pointee_is_procedure(sym: Any) -> bool:
    """Whether *sym* is a Cray pointee that denotes a PROCEDURE.

    Two facts, both read from the symbol: it IS a pointee (the resolver's
    annotation), and its declaration gave it the EXTERNAL attribute — which
    is what ``integer, external :: fnpte`` and a bare ``external subpte``
    both state, and what a data declaration never does.

    The test is deliberately POSITIVE.  Defining it as "a pointee that is not
    an array" classified every pointee whose extent is a run-time expression
    as a procedure: ``type(drvd) dpte1(n)`` + ``pointer (iptr1, dpte1)``
    states no compile-time upper bound, so it looked extent-less and its
    declaration was skipped — "‘dpte1’ was not declared in this scope"
    (measured on gap_dg_cray_pointers_2, which had compiled before the
    negative test was introduced).  A data pointee is not a procedure just
    because its extent is not a literal.
    """
    if not getattr(sym, 'is_cray_pointee', False):
        return False
    if not getattr(sym, 'cray_pointer_name', ''):
        return False
    return bool(getattr(sym, 'is_external', False))
