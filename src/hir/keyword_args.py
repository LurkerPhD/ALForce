"""Fortran call argument ASSOCIATION — the one place the rule is applied.

F2018 15.5.2.4: a call's actual arguments fill the callee's dummy arguments by
POSITION for the ones written positionally, and by NAME for the ones written as
``dummy=actual``.  A keyword actual may not precede a positional one, so the
positional actuals occupy the LEADING dummies and each keyword names the dummy
it binds.

Two layers need that mapping and must not answer it differently:

* the generic-dispatch matcher (``src/hir/bindings.py``), which compares each
  actual's type against the type of the dummy it is associated WITH — comparing
  source order against dummy order is a different question, and a reference
  whose keyword order differs from the dummy order was left unresolved
  (``gap_type_bound_generic_keyword_order``);
* the call lowering (``src/lowering/call_hir.py``), which emits the values in
  dummy order because the ABI is positional.

The rule therefore lives here once and both import it (the ``params.py``
precedent: one traversal, every consumer).
"""

from __future__ import annotations
from typing import List, Optional, Sequence, Tuple


def associate_actuals(n_actuals: int,
                      keyword_pairs: Sequence[Tuple[str, int]],
                      dummy_names: Sequence[str]
                      ) -> Optional[List[Optional[int]]]:
    """Which actual index binds each dummy — ``None`` when undeterminable.

    The result has one entry per entry of *dummy_names*, in DUMMY order: entry
    ``i`` is the index (into the call's actual list) of the value bound to
    dummy ``i``, or ``None`` for a dummy the call leaves unbound.  The caller
    decides what an unbound dummy means (dispatching requires it to be
    OPTIONAL; lowering emits a placeholder).

    ``None`` — the whole result, never a partial answer — when the association
    cannot be determined: an unknown or duplicated keyword name, a keyword
    naming an already-bound dummy, an actual index outside the call, or more
    actuals than dummies.  Callers must read that as "cannot resolve" and
    leave the call as written, because a wrong reorder invents a misbinding
    rather than preserving one.

    The degenerate association is NOT one of those: no dummies and no actuals
    is trivially determined (an empty result), and a call whose every dummy is
    optional and unwritten is determined too (every entry ``None``).  They are
    answered, not refused — a GENERIC type-bound reference ``call o%go()``
    whose only specific takes nothing but the passed object is exactly the
    first shape, and refusing it would leave a resolvable reference untyped.
    """
    names = [str(n).lower() for n in dummy_names]
    if n_actuals > len(names):
        return None

    # A keyword may not precede a positional actual, so the ``n_actuals -
    # len(keyword_pairs)`` positional ones occupy the leading dummies.
    n_pos = n_actuals - len(keyword_pairs)
    if n_pos < 0:
        return None
    slots: List[Optional[int]] = [None] * len(names)
    for i in range(n_pos):
        slots[i] = i

    seen: set = set()
    for name, arg_index in keyword_pairs:
        key = str(name or "").lower()
        if key in seen or key not in names:
            return None
        seen.add(key)
        di = names.index(key)
        if slots[di] is not None:
            return None          # keyword names an already-bound dummy
        if arg_index < 0 or arg_index >= n_actuals:
            return None
        slots[di] = arg_index
    return slots
