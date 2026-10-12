"""The "is this local array ever used as a WHOLE array?" authority.

A body-local array whose shape is a compile-time fact *may* be declared as
the inline-storage ``f2c::farrs`` instead of the owning ``f2c::arr`` —
``farrs`` holds its elements inline, so a declaration allocates nothing,
where ``arr`` holds heap storage and mallocs/frees on every
construction.  That is the whole cost of the NASTRAN ``cdcomp``/``cloop``
idiom, where ``cloop``/``cxloop`` are called ~200K times per deck
(``tests/perf/perf_small_local_arr.f``: 4.64ms -> 1.70ms per run).

The conversion is only safe for arrays that are **never used as a whole
array**.  ``farrs`` supports element access, sections and assignment, but
the whole-array INTRINSICS and operators are a family of overloads written
against ``arr`` (``abs``, ``any``/``all``/``count``, ``cshift``/``eoshift``,
``pow``, the relational operators, ``reshape``, ``vector_subscript`` ...),
the I/O overload set is written against ``arr`` too, and ``farrs`` requires
one subscript per dimension.  Feeding a ``farrs`` to any of those does not
compile.  Converting a blanket set is *measurably* destructive: it produced
170 build failures and 6 DIFFs across the e2e suite; the narrowed rule took
both to zero while keeping the target case.

This module answers the question from the HIR, which is the only place it
can be answered: a declaration's symbol knows its shape but not its uses,
and ``decl_hir`` (where the declaration is lowered) sees an empty symbol
table.  ``DeclResolutionPass`` is the pass that has both, so it asks this
and marks the qualifying symbols.

**The rule is an ALLOW-LIST, not a list of forbidden uses.**  A reference
counts as safe only when it is a scalar element subscript (``X1(2)``) whose
arity matches the array's rank; every other reference — a bare name in an
expression, an intrinsic or I/O argument, a section, a vector subscript, an
arity that does not match the rank — makes the whole name ineligible.  So a
use this walk does not recognize keeps the array on ``arr`` rather than
converting it: the failure mode of an incomplete authority is a missed
optimization, never a silently mistyped declaration.  (The four shapes that
did slip through a first version are recorded at their checks below.)

The walk is generic over dataclass fields rather than driven by a list of
body attributes: a hand-written attribute list is how the parse of an
inferior version missed ``else_if_blocks`` / ``default_body`` /
``elsewhere`` (``tests/unit/test_hir_body_attr_authority.py``), and nothing
here needs to know which field is which.  The two references that are NOT
fields of a dataclass — an I/O format specifier and an array-valued
subscript — are named explicitly.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any, Callable, Dict, List, Set

from src.hir.nodes import (HirArrayRef, HirDataPair, HirIoStmt,
                           HirSubstringRef, HirUnit, HirVariable)

# ``fmt`` is a Fortran variable name when it is not the ``*`` list-directed
# marker and not a quoted/labelled format — the same test the HIR docstring
# for ``HirIoStmt.fmt`` describes.
_IDENT = re.compile(r"^[A-Za-z_]\w*$")


def names_used_whole(hir_units: List[HirUnit],
                     rank_of: Callable[[List[str], str], int]
                     ) -> Dict[str, Set[str]]:
    """``{unit_name_lower: {name_lower}}`` for names used as whole arrays.

    ``rank_of(scope_chain, name_lower)`` returns the Fortran rank of a name
    **resolved through** *scope_chain* — a list of lowercase unit names,
    innermost first — and 0 for a scalar or an undeclared name.  The walk
    needs it to tell a rank-matching element subscript from a flat one, and
    only the symbol table knows it.  A chain rather than a single unit
    because Fortran resolves a name innermost-first through the host chain,
    so a host's rank is the answer only when no inner scope declares the
    name.

    A name lands in a unit's set when a reference to it **within that unit's
    scope** is not a scalar element subscript.  "That unit's scope" is not
    the same thing as "that unit's body": a CONTAINS child shares its hosts'
    locals by host association, so a reference inside a child is a reference
    to the child's AND to every enclosing unit's declarations.  The walk
    therefore descends the whole CONTAINS subtree and carries the enclosing
    chain with it, attributing each reference to every scope it resolves
    through (``gap_whole_array_use_in_internal_proc``: the array is declared
    in a module procedure and used whole one CONTAINS level below the
    declaring procedure — two below the file's top-level unit — and a walk
    that visited only ``[hu] + hu.contains`` saw at most the depth-1 child,
    so it never reached the use, marked the array "never used whole", and
    declared it ``farrs``, which the whole-array intrinsic overloads
    reject).

    Units are keyed by lowercase name and the sets are UNIONED across
    same-named units, so a name that is used element-wise in one unit and
    wholesale in another is reported as whole-array used — the conservative
    direction, since a wrong "not used whole" converts a declaration that
    then fails to compile.
    """
    out: Dict[str, Set[str]] = {}
    for hu in hir_units or []:
        _collect_unit(hu, [], out, rank_of)
    return out


def _collect_unit(unit: HirUnit, ancestors: List[str], out: Dict[str, Set[str]],
                  rank_of: Callable[[List[str], str], int]) -> None:
    """Record the whole-array references of *unit* and its CONTAINS subtree.

    *ancestors* is the enclosing chain, innermost first, as lowercase unit
    names — what a reference in *unit* is attributed to and resolved
    through.  Descending into every child (not just the first level) is the
    fix's other half: a use two CONTAINS levels down is still a use of the
    declaring scope's local.
    """
    chain = [unit.name.lower()] + list(ancestors)
    for stmt in (getattr(unit, "body", None) or []):
        _walk(stmt, out, set(), chain, rank_of)
    for child in getattr(unit, "contains", None) or []:
        _collect_unit(child, chain, out, rank_of)


def _mark(out: Dict[str, Set[str]], chain: List[str], name: str) -> None:
    """Attribute a whole-array reference to every scope it resolves through.

    Over-attributing is the conservative direction: it can only keep an
    array on ``arr`` when ``farrs`` would have served (a missed
    optimization), never convert one that a whole-array use would reject.
    """
    for scope in chain:
        out.setdefault(scope, set()).add(name)


def _walk(obj: Any, out: Dict[str, Set[str]], seen: Set[int], chain: List[str],
          rank_of: Callable[[List[str], str], int]) -> None:
    """Record every non-element reference to a name in ``obj`` into ``out``.

    ``chain`` is the enclosing scope chain (innermost first) every reference
    found here resolves through; ``rank_of`` resolves a name the same way,
    so a rank-matching subscript is judged against the declaration the
    reference actually sees.
    """
    if obj is None or isinstance(obj, (str, bytes, int, float, bool, complex)):
        return
    if isinstance(obj, HirIoStmt):
        # The format specifier is a plain NAME in ``HirIoStmt.fmt``, not an
        # expression field, so the generic field walk below cannot see it as
        # a reference.  ``WRITE (6, IFRMAT)`` — a Hollerith format held in an
        # INTEGER array, which is how NASTRAN's gp4prt builds its line
        # format — reaches the runtime as ``write(6, ifrmat)``, the arr-only
        # ``write(int, const f2c::arr<E,N>&)`` overload set.  Missed here, it
        # is a build failure (gap_integer_array_fmt_trunc,
        # gap_read_int_array_format).
        if _IDENT.match(str(getattr(obj, "fmt", "") or "")):
            _mark(out, chain, str(obj.fmt).lower())
        # ``io_list`` / ``internal_file`` are ordinary fields and are reached
        # by the generic walk below.
    if isinstance(obj, HirVariable):
        # A bare name: whole-array copy, intrinsic/operator operand, an I/O
        # list item, an actual argument.  All of them are uses a `farrs`
        # cannot serve, so the name is ineligible.
        _mark(out, chain, obj.name.lower())
        return
    if isinstance(obj, HirDataPair):
        # DATA initializes STORAGE, not an element: the lowering emits the
        # whole run of values as flat subscripts (``head(1) .. head(8)`` for a
        # rank-2 array), which ``farrs`` rejects — its operator() needs one
        # subscript per dimension.  ``target`` is a plain string field, so the
        # generic walk below cannot see it as a reference
        # (gap_real_hollerith_array).
        target = str(getattr(obj, "target", "") or "")
        if _IDENT.match(target) and rank_of(chain, target.lower()) > 0:
            _mark(out, chain, target.lower())
    if isinstance(obj, HirSubstringRef):
        # A 1-D array SECTION (``B(:)``, ``B(:3)``, ``B(3:)``) lowers to this
        # node, not to HirArrayRef — the parser emits ``[[lo, hi]]`` for the
        # single range and ast_to_hir routes a 1-D single-range subscript
        # here.  ``name`` is a plain string field, so the generic walk cannot
        # see it; unmarked, the array is converted and then subscripted with
        # a section tag (``b(f2c::sec::upto(3))``), which ``farrs`` — having
        # only the brace overloads — rejects
        # (gap_open_bound_section_forms).
        #
        # Only an ARRAY name is a section: the same node carries a plain
        # CHARACTER substring (``S(1:3)``), whose name is a scalar whose rank
        # is 0.  That also keeps ``CHARACTER(LEN=4) :: names(3)`` out of the
        # converted set, since ``names(1)(1:2)`` reaches here too — the
        # conservative direction.
        name = str(getattr(obj, "name", "") or "").lower()
        if _IDENT.match(name) and rank_of(chain, name) > 0:
            _mark(out, chain, name)
    if isinstance(obj, HirArrayRef):
        indices = list(obj.indices or [])
        name = obj.name.lower()
        arity_ok = len(indices) == rank_of(chain, name)
        # A range subscript (``a(1:3)``) is a section.
        is_section = any(isinstance(i, (list, tuple)) for i in indices)
        # A VECTOR subscript (``a(idx)``, ``idx`` itself an array) selects by
        # an array of positions — the lowering wraps it in
        # ``f2c::vector_subscript``, another arr-only overload
        # (array_slice).  It has the right arity, so only the index's own
        # array-ness distinguishes it.
        is_vector = any(isinstance(i, HirVariable)
                        and rank_of(chain, i.name.lower()) > 0
                        for i in indices)
        if not indices or is_section or is_vector or not arity_ok:
            _mark(out, chain, name)
        for i in indices:
            _walk(i, out, seen, chain, rank_of)
        return
    if isinstance(obj, (list, tuple)):
        for item in obj:
            _walk(item, out, seen, chain, rank_of)
        return
    if isinstance(obj, dict):
        for item in obj.values():
            _walk(item, out, seen, chain, rank_of)
        return
    if id(obj) in seen:
        return
    seen.add(id(obj))
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        for f in dataclasses.fields(obj):
            _walk(getattr(obj, f.name, None), out, seen, chain, rank_of)
