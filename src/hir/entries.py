"""Shared HIR-derived ENTRY-name authority.

"Which names are this unit's ENTRY points" is a per-unit fact consumed by
several passes and lowerers (``LowerToCppIRPass`` shadow-collision survey,
per-unit ENTRY context, ``CallABIClassifierPass``, ``entry_hir``).  All of
them walked ``{e.name.lower() for e in hu.entries}`` independently; this is
the single traversal (AGENTS.md rule 8: one authority, every consumer
imports it).

The same module owns the OTHER entry fact every lowerer needs: which result
STORAGE a name denotes (``result_slot_owner``).
"""

from __future__ import annotations
from typing import Set

from src.hir.nodes import HirUnit, HirUnitKind


def entry_names_of(hu: HirUnit) -> Set[str]:
    """Lowercased ENTRY point names of *hu* (empty set when none)."""
    return {e.name.lower() for e in getattr(hu, "entries", [])}


def result_slot_owner(hu: HirUnit, name: str) -> str:
    """The unit NAME whose result storage *name* denotes, or ``""``.

    A FUNCTION has ONE result variable, and it is the SAME variable for the
    function and for every one of its ENTRY points (F2018 15.6.2.4: invoking
    the subprogram by an entry name leaves the result in the one result
    variable; R1541 states the result variable of an entry is the function's).
    Writing the parent's name and returning the entry's name are therefore
    writes and reads of ONE object, and gfortran implements it as one slot —
    measured: ``entry c(j) / c = 7.0 / d = 2.0`` returns 2.0, because the
    later write to the PARENT name lands in the same storage the entry
    returns.

    The C++ slot is named after the UNIT (never the RESULT clause name), so
    the answer is the unit's own lowercased name.  *name* qualifies when it is
    the unit's name, the RESULT clause name, or one of its ENTRY names.  A
    SUBROUTINE has no result variable at all, so it answers ``""`` — an ENTRY
    name of a subroutine is not a storage name.

    Callers are the reference mapping (``expr_hir._ret_var_name``) and the
    RETURN lowering (``stmt_hir._lower_hir_return``), so a name written in
    either direction reaches the same slot.
    """
    if hu is None:
        return ""
    if getattr(hu, "kind", None) != HirUnitKind.FUNCTION:
        return ""
    low = (name or "").lower()
    unit = (getattr(hu, "name", "") or "").lower()
    if not low or not unit:
        return ""
    if low == unit or low in entry_names_of(hu) \
            or low == (getattr(hu, "result_name", "") or "").lower():
        return unit
    # ``ENTRY name(...) RESULT(x)``: x is an entry's OWN result variable
    # (F2018 R1541 — an entry has its own result clause, and it still denotes
    # the function's one result variable).  Read from the entries themselves,
    # the authority for what an ENTRY declares; without it an assignment to x
    # stayed on a local and the returned slot was uninitialized
    # (gap_dg_entry_14).
    for _e in getattr(hu, "entries", []):
        if low == (getattr(_e, "result_name", "") or "").lower():
            return unit
    return ""
