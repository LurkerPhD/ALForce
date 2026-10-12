"""Fortran CALL ARGUMENT ASSOCIATION — what the callee's dummy declares.

F2018 15.5.2.4: an actual argument is associated with the dummy argument it
is written at (or NAMES, for ``dummy=value``), and the association is legal
only when the two agree in type and rank.  Tooling that reads a call
therefore reads the CALLEE, and this module is where each such question is
answered once:

* ``dummy_at`` — which dummy occupies an argument position;
* ``dummy_is_procedure`` — is that dummy declared ``procedure(iface)``, i.e.
  is the actual a code address rather than a value;
* ``procedure_dummy_actuals`` — the bare names a unit writes at such a
  position, which are therefore NOT variables of that unit.

The last one exists because the answer is a property of the CALL, never of
the name: the SAME name may be the actual of a ``procedure`` dummy in one
call and of an INTEGER dummy in another, in the same unit (gfortran:
``call take(xyz)`` is the procedure for ``procedure(iface) :: f`` and an
implicitly typed REAL value for ``integer :: v``, and it REJECTS the call
where the unit declares a variable of that name — ``Invalid procedure
argument``).  A unit-wide answer cannot exist, so nothing here is recorded
on a symbol; the module sits beside ``keyword_args.py``, applying the same
association rule to the same two layers.

Nothing here re-derives a declaration: the callees come from
``ctx.callee_signatures`` (CalleeSignaturePass) and the type-bound bindings
from ``build_struct_bindings`` — the authorities the ABI classifier, the
call lowering and the generic matcher already index by — and the
code-address test is ``cpp_type_identity``'s PROCEDURE identity, the same
predicate the matcher compares types with.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional


def callee_decl_is_fallback(callee_sig: Optional[Dict[str, Any]]) -> bool:
    """Whether this callee's declaration in THIS translation unit is the
    all-``void*`` fallback.

    ``ForwardDeclPass`` emits a fallback declaration for every callee that has
    no lowered definition in this conversion, and it types EVERY slot
    ``void*``.  A call site must therefore cast the slots whose natural C++
    type is not ``void*`` — the hidden CHARACTER length is an integer — or the
    declaration and the call disagree and the build fails ("invalid
    conversion from 'int' to 'void*'").

    Two callee shapes have no local definition, and both answer True: a name
    with no signature at all (an implicit-interface call), and a procedure of
    a NATIVE (unconverted) module — ``callee_signatures`` marks the latter
    ``external_module`` since CalleeSignaturePass began merging native-module
    signatures into that authority.  Keying only on the missing signature was
    correct while the native half was absent from the authority; the marker is
    what it became.
    """
    return not callee_sig or bool(callee_sig.get("external_module"))


def dummy_at(callee_signatures: Optional[Dict[str, Any]], callee_name: str,
             index: int) -> Optional[Any]:
    """The dummy occupying argument position *index* of *callee_name*.

    ``callee_signatures`` is keyed by procedure name and holds the VISIBLE
    parameter list (alternate-return placeholders already stripped) — the
    list ``CallABIClassifierPass`` and the call lowering index by.  ``None``
    when the callee is unknown (an implicit-interface call has no dummy list
    at all) or the position is past the last dummy (a legal surplus actual —
    gfortran "pushes all slots, callee reads by its own declared layout").
    """
    sig = (callee_signatures or {}).get(callee_name)
    if not sig:
        return None
    params = sig.get("params") or []
    if 0 <= index < len(params):
        return params[index]
    return None


def dummy_is_procedure(dummy: Any) -> bool:
    """Whether *dummy* is declared a PROCEDURE (so it takes a code address).

    ``procedure(iface) :: f`` is the declaration; its parameter is typed by
    the ABI's code-address placeholder rather than by any Fortran VALUE type.
    ``cpp_type_identity`` is the ONE place that placeholder is named as the
    procedure it stands for, so this asks it rather than testing the shape —
    the same predicate the generic matcher compares dummies and actuals with.
    """
    if dummy is None:
        return False
    from src.hir.type_identity import is_procedure_cpp_type
    return is_procedure_cpp_type(getattr(dummy, 'cpp_type', None))


def dummy_uses_class_descriptor(dummy: Any, callee_sig: Any) -> bool:
    """Whether an actual bound to *dummy* must cross as a CLASS descriptor.

    A dummy declared ``class(t)`` is POLYMORPHIC (F2018 R702), and a NATIVE
    (unconverted) module procedure receives such a dummy as the compiler's
    two-word ``{data, type_info}`` descriptor rather than as the object's
    address — the rule ``abi/arg_classes.py``'s ``class_descriptor`` names and
    ``runtime/f2c_class_desc.h`` implements.

    The NATIVE half is what makes this an *ABI* question rather than a
    language one and it is not an optimisation: a dummy of a unit IN this
    conversion is lowered to the same flat ``void*`` shape every other dummy
    is, so both sides of that call agree on the plain data pointer, and
    passing a descriptor to it would be as wrong as the reverse.  Both halves
    are read from the declarations — ``is_polymorphic`` from the dummy (the
    parser records CLASS before normalizing the type-spec), ``external_module``
    from the callee signature — never inferred from a name or a shape.
    """
    return bool(callee_sig and callee_sig.get("external_module")
                and getattr(dummy, 'is_polymorphic', False))


def binding_dummy_lists(via: Any, index: int,
                        callee_signatures: Dict[str, Any],
                        struct_bindings: Dict[str, Any]
                        ) -> List[Optional[Any]]:
    """The candidate dummies for actual *index* of a TYPE-BOUND call.

    ``call o%g(a)`` records ``g`` on the call and the object as the access's
    own target (``called_via``), so the written actuals line up with the
    dummies AFTER the passed-object one (F2018 R447 — the callee's first
    dummy unless ``NOPASS`` says otherwise).  A GENERIC binding names several
    specifics and which one runs is decided by the arguments (F2018 15.5.2.4);
    until that dispatch has happened this returns one entry per specific, and
    the actuals' TYPES are then what decides — the matcher's question.

    Once the reference IS dispatched, however, exactly one specific runs and
    the association question must be asked of THAT procedure's dummies alone.
    ``via.bound_target`` (``hir.bindings``) is that answer — the one
    ExprTypeResolutionPass records on the designator (``_resolve_designator``)
    and the one the lowering emits from — so a reference that has one
    contributes a SINGLE candidate list.  Evidence from the siblings would be
    wrong evidence: a specific's ``procedure(iface)`` dummy at this position
    says nothing about an actual that binds to another specific's INTEGER
    dummy, and reading the merged list as "the dummies of this call" made every
    ordinary scalar actual of such a call look like a code address
    (``gap_generic_sibling_proc_dummy_scalar_actual``).

    ``bound_target`` is recorded while the designator is resolved, which is
    after the unit's PRE-typing consumers have run — the retraction of implicit
    locals (``ExprTypeResolutionPass._drop_procedure_actuals``) happens on the
    whole unit first, so it still sees the undecided candidate set here.  That
    is the honest state of the question at that point, not a claim that the
    dispatch is known everywhere.

    ``member`` names a binding of the object's OWN type, so only the binding
    that name resolves to contributes its dummies — a same-named binding of an
    unrelated type must not adopt a procedure name this reference's dispatch
    produced, and the ``reachable`` list below is what says so.

    Two specifics of one generic are distinguishable by their actuals — that
    is what makes a generic a generic — so "two of them cannot disagree" is
    false in exactly the case that matters: one declaring a procedure dummy
    where another declares a value dummy.  The list is a candidate SET only
    while the dispatch is still open.
    """
    member = (getattr(via, 'member', '') or '').lower()
    if not member:
        return []
    dispatched = (getattr(via, 'bound_target', '') or '').lower()
    dummies: List[Optional[Any]] = []
    for _sname, table in (struct_bindings or {}).items():
        binding = table.get(member)
        if binding is None:
            continue
        # The procedures this binding reaches, in PROCEDURE spelling: a
        # generic lists its specifics by BINDING name (F2018 R751, they differ
        # whenever the binding is renamed with ``=>``), and the procedure is
        # the one each specific binding is bound to — which is the key
        # ``callee_signatures`` is held under.
        if getattr(binding, 'target', ''):
            reachable = [binding.target]
        else:
            reachable = [getattr(table.get(g), 'target', '') or ''
                         for g in (getattr(binding, 'generics', None) or [])]
        reachable = [n for n in reachable if n]
        if dispatched:
            # The dispatched procedure must be one THIS binding reaches — the
            # member name alone does not identify the type, and a same-named
            # binding of an unrelated type must not adopt this reference's
            # target.
            if dispatched not in [n.lower() for n in reachable]:
                continue
            reachable = [dispatched]
        for name in reachable:
            sig = (callee_signatures or {}).get(name)
            if not sig:
                continue
            params = list(sig.get("params") or [])
            if not getattr(binding, 'nopass', False) and params:
                params = params[1:]  # the passed-object dummy is not written
            if 0 <= index < len(params):
                dummies.append(params[index])
    return dummies


def call_actual_dummies(call: Any, callee_signatures: Optional[Dict[str, Any]],
                        struct_bindings: Optional[Dict[str, Any]] = None
                        ) -> List[List[Optional[Any]]]:
    """Per written actual of *call*, the dummy candidates it may bind to.

    One entry per actual argument, in source order; an entry lists every
    dummy the association rule could place that actual in (one for an
    ordinary call, one per specific for a type-bound generic).  Empty when
    the callee is unknown — an implicit-interface call has no dummies to
    consult, so its actuals keep whatever meaning the name has.
    """
    callee = (getattr(call, 'name', '') or '').lower()
    via = getattr(call, 'called_via', None)
    out: List[List[Optional[Any]]] = []
    for i, a in enumerate(getattr(call, 'args', None) or []):
        if via is not None:
            out.append(binding_dummy_lists(via, i, callee_signatures or {},
                                           struct_bindings or {}))
        else:
            out.append([dummy_at(callee_signatures, callee, i)])
    return out
