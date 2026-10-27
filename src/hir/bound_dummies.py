"""The reached procedure's DUMMY LIST, for the passed-object rule.

A type-bound reference names a binding, not a procedure: the call the lowering
emits is the BOUND procedure's, and the object is spliced in at the dummy the
binding's ``PASS(arg-name)`` spec names (F2018 R447).  Answering "which dummy
is that" therefore needs the reached procedure's dummy list, and TWO layers
ask it:

* ``operator_overload_resolve`` — spelling a type-bound DEFINED ASSIGNMENT as
  the reference it denotes picks WHICH of the two operands the reference goes
  through, because ``assignment(=)``'s dummies are the target and the value
  and the binding may pass either one;
* ``call_hir`` — inserting the object at that slot.

The two answers must be the same one, so the question lives here, in the
layer both may import, rather than in either caller.  ``callee_sig`` is the
signature authority; this module adds only the fallback for a callee the
conversion has no signature for.
"""

from __future__ import annotations

from typing import Any, List

from src.hir.callee_sig import callee_signature


class IfaceDummy:
    """One dummy of an INTERFACE procedure, as the call rules read it.

    ``passed_object_dummy`` matches a ``PASS(arg-name)`` spec against the
    dummy NAMES of the reached procedure, and the keyword reorder asks which
    dummies are OPTIONAL — a named actual may skip one, and its slot must
    still be passed as null (F2018 15.5.2.12).  A callee this conversion has
    no signature for — every DEFERRED binding, and every procedure POINTER
    variable, which no unit defines — states its dummies only in the
    interface (F2018 15.4.3.2), which is what ``ctx.iface_param_types``
    records.
    """

    __slots__ = ("name", "is_optional", "is_assumed_char")

    def __init__(self, name: str, is_optional: bool = False,
                 is_assumed_char: bool = False) -> None:
        self.name = name
        self.is_optional = is_optional
        #: The ABI question a CHARACTER actual asks every dummy: an
        #: assumed-length (``LEN=*``) dummy owes a hidden length slot.  An
        #: interface states it like any declaration, so a delegated dummy
        #: answers from the interface rather than defaulting to "no length",
        #: which would pass none and let the callee read the next slot as a
        #: length.
        self.is_assumed_char = is_assumed_char


def bound_call_params(ctx: Any, target: str, binding: Any) -> List[Any]:
    """The reached procedure's dummy list, for the passed-object rule.

    The callee's own signature is the answer when this conversion has one.
    A DEFERRED binding (``procedure (iface) :: name``) has no target
    procedure at all — the implementor is chosen at run time — so its
    interface's dummy list is the only declaration of the dummies, and
    without it no passed-object slot was injected at all (measured:
    ``this%square(x)`` emitted ``square_(x)``, one argument short).
    """
    params = list((callee_signature(ctx, target) or {}).get("params") or [])
    if params:
        return params
    iface = (getattr(binding, 'iface', '') or '') if binding is not None else ''
    if not iface:
        return params
    decl = (getattr(ctx, 'iface_param_types', None) or {}).get(iface) or []
    return [IfaceDummy(name, opt)
            for (name, _type, _rank, opt, _d) in decl]
