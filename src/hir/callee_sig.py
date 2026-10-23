"""The ONE reader of ``ctx.callee_signatures``.

A procedure's name is not unique across the MODULES of one file: two modules
may each declare ``one_j4``, one with CHARACTER dummies and one with INTEGER
ones, and each caller reaches its own (F2018 11.2.2 — USE association binds
the caller's module).  The table is therefore keyed by the OWNER as well as
the name, and this module is the single place that decides which owner a
given reference means.

Why the key exists.  ``callee_signatures`` used to be keyed by the bare name,
so the SECOND module's registration silently overwrote the first's record.
The caller's mangled SYMBOL was still right (``hir.proc_owner
.module_proc_owner`` answers that from the caller's own USE), but its
SIGNATURE was the other module's: a CHARACTER actual was classified against
INTEGER dummies and the call site built a numeric descriptor over character
storage (measured: gap_dg_optional_absent_10, "no matching function for call
to from_contiguous(f2c::elem_ptr_of(k), …)" where ``k`` is
``f2c::array<f2c::fstring<1>>``).

Why not change every reader's key.  The qualified entry is published BESIDE
the flat one, and this resolver prefers it when the owner is knowable and
falls back to the flat entry otherwise — the behaviour every reader had
before.  A reader that cannot name a caller (a pass with no current unit)
therefore keeps working, and a reader that can gets the right record.

The owner comes from ``hir.proc_owner.module_proc_owner`` — the SAME function
the call site uses to spell the mangled symbol — so a signature and the
symbol it describes can never answer for different modules.
"""
from __future__ import annotations

from typing import Any, Optional


def _owner(ctx: Any, name: str) -> str:
    """The module *name* resolves to from the CURRENT unit, or ``""``.

    ``module_proc_owner`` reads the calling unit's own module membership and
    its USE imports, then the flat map.  It is asked with the ``ctx`` this
    reader already holds; a context missing one of the fields it needs
    answers "" and the caller falls back to the flat entry, which is what
    every reader did before this module existed.
    """
    if ctx is None or not name:
        return ""
    try:
        from src.hir.proc_owner import module_proc_owner
        return module_proc_owner(name, ctx) or ""
    except AttributeError:
        # A context that does not model name resolution at all (a diagnostic
        # probe, a partial test fixture): "unknown owner", never a guess.
        return ""


def qualified_key(module: str, name: str) -> str:
    """The table key for *name* as a procedure of *module*."""
    return f"{(module or '').lower()}::{name.lower()}"


def callee_signature(ctx: Any, name: str,
                     module: str = "") -> Optional[dict]:
    """The signature record of the procedure *name* reaches from *ctx*.

    *module* states the owner when the caller ALREADY KNOWS it — a
    type-bound binding's declaring module, a generic's specific.  That form
    is exact and is used.

    Without it the owner would have to be RESOLVED from the calling unit, and
    that resolution is not trustworthy yet: ``module_proc_owner`` answers the
    caller's own module only when the lowering context carries
    ``parent_unit_name``/``module_proc_imports``, and otherwise falls through
    to the FLAT ``module_proc_map`` — which keeps one owner per bare name and
    is therefore exactly the ambiguity being fixed.  Preferring a qualified
    record on that answer MOVED the error instead of removing it: measured on
    gap_dg_optional_absent_10, the ``m_char`` caller became correct and the
    ``m_int`` caller (which had been correct by coincidence, because the flat
    SIGNATURE table happened to keep ``m_int``) started passing a hidden
    CHARACTER length to INTEGER dummies.  Net zero, so the fallback is the
    flat record until owner resolution is reliable in every consuming layer.

    The qualified entries are still PUBLISHED by ``CalleeSignaturePass``, so
    the fix is available to any site that can name its module today, and the
    remaining work is one function (``_owner``) rather than a table redesign.
    """
    sigs = (getattr(ctx, 'callee_signatures', None) or {})
    key = (name or '').lower()
    if not key:
        return None
    owner = (module or '').lower() or _owner(ctx, key)
    if owner:
        rec = sigs.get(qualified_key(owner, key))
        if rec is not None:
            return rec
    return sigs.get(key)
