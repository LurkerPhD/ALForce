"""INTENT(OUT) entry actions — HIR→CppIR for F2018 8.5.10.

An ``INTENT(OUT)`` dummy whose value becomes undefined on entry is not
simply "leave it alone": for a dummy of a DERIVED type the standard replaces
the undefined value with a partially defined one —

* each component with DEFAULT INITIALIZATION takes its default initial value,
* each ALLOCATABLE component is deallocated (it becomes unallocated).

That is why ``type(t), intent(out) :: x`` leaves ``x%n`` at the type's
declared default (``integer :: n = 42``) and ``x%a`` unallocated even though
the callee's body does nothing (measured: gap_dg_intent_out_5's ``init``).

The facts this module needs already live in the declaration tables the
lowering carries: ``struct_types`` (a type's components and each one's
declared default, in declaration order) and ``struct_members`` (each
component's CppType, whose shape says which components own storage).  No HIR
is re-scanned and no name is guessed here.

Finalization of the same dummy is a different action and lives in
``final_hir``; both are entry actions of the same statement list.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional

from src.abi.mangle import safe_ident as _safe_ident
from src.intrinsics import runtime_name as _rn
from src.cpp_ir.cpp_types import (
    KIND_CLASS_DESC, CppArrayType, CppNamedType, CppTemplateType, CppType,
    is_scalar_descriptor_type)
from src.cpp_ir.expressions import (
    CppBinaryOp, CppExpression, CppFunctionCall, CppLiteral, CppMemberAccess,
    CppMethodCall, CppVariableRef)
from src.cpp_ir.nodes import CppExprStmt, CppIf, CppStatement


def _owns_storage(t: Optional[CppType]) -> bool:
    """Whether a component's declaration gives it storage it may release.

    An ALLOCATABLE/POINTER component is the owning scalar descriptor or the
    deferred-shape array descriptor, and both are the type layer's own
    answer (``is_scalar_descriptor_type`` / ``CppArrayType.owning_descriptor``).
    """
    if isinstance(t, CppArrayType) and t.owning_descriptor:
        return True
    return is_scalar_descriptor_type(t)


def entry_initialization(hu: Any, ctx: Any) -> List[CppStatement]:
    """Statements defining an INTENT(OUT) derived-type dummy on entry.

    Each dummy is taken from the current unit's own scope, and only a
    SCALAR, non-allocatable derived type is handled: an ALLOCATABLE dummy is
    deallocated by the ABI prologue, and an array dummy would need a
    per-element walk this landing does not state.

    A FINITE polymorphic dummy (``class(t)``) IS handled: its declared type
    is ``t``, whose components 8.5.10 defines, and the descriptor it binds
    designates that object.  An UNLIMITED ``class(*)`` names no declared
    components at all and is still excluded — there is nothing to reset.
    """
    from src.hir.owning import is_scalar_owning_descriptor

    symtab = getattr(ctx, 'global_symbols', None)
    if symtab is None:
        return []
    struct_types: Dict[str, Any] = getattr(ctx, 'struct_types', None) or {}
    struct_members: Dict[str, Dict[str, Any]] = (
        getattr(ctx, 'struct_members', None) or {})
    out: List[CppStatement] = []
    for param in (getattr(hu, 'params', None) or []):
        pname = (getattr(param, 'name', '') or '').lower()
        if not pname:
            continue
        sym = symtab.lookup_in_unit(hu.name, pname,
                                    getattr(hu, 'file_id', '') or '')
        if str(getattr(sym, 'intent', '') or '').upper() != 'OUT':
            continue
        if is_scalar_owning_descriptor(sym) \
                or getattr(sym, 'is_array', False):
            continue
        ctype = getattr(sym, 'cpp_type', None)
        cname = getattr(sym, 'cpp_name', '') or ''
        # The DECLARED object a POLYMORPHIC dummy designates.  A
        # ``class(t)`` dummy's C++ object is the descriptor (``class_desc<t>``)
        # while the components 8.5.10 resets belong to ``t`` — the descriptor's
        # own ``element_type``, which is the same declared type the member
        # tables are keyed by.  Unwrapping it here keeps one code path for
        # both, instead of a second table of "types a descriptor stands for".
        # The SAME designator as HIR, which is what a finalization sequence
        # is stated over (``final_hir.finalize_expression`` lowers an HIR
        # designator through the ordinary expression path).
        from src.hir.nodes import HirVariable as _HirVar
        _hir_base: Any = _HirVar(name=cname or _safe_ident(pname),
                                 cpp_type=getattr(sym, 'cpp_type', None))
        base: Optional[CppExpression] = None
        if isinstance(ctype, CppTemplateType) and ctype.kind == KIND_CLASS_DESC:
            ctype = ctype.element_type
            # ``y1_->i`` — the descriptor designates the object; ``.`` would
            # look the member up in the descriptor itself.
            base = CppVariableRef(name=cname or _safe_ident(pname))
            _via = True
        else:
            _via = False
        if not isinstance(ctype, CppNamedType):
            continue
        if getattr(sym, 'is_optional', False):
            # An ABSENT OPTIONAL dummy still has a bound reference (the ABI
            # prologue binds the caller's object or a placeholder — see
            # ``abi.calling._emit_scalar_derefs``), so the actions are
            # guarded on the slot: an absent actual must be a no-op rather
            # than a write the caller never sees.
            from src.lowering.expr_hir import optional_dummy_void_slot
            slot = optional_dummy_void_slot(pname, ctx)
            # The DESIGNATOR is the one the body uses, not the bare name: the
            # prologue leaves an OPTIONAL non-descriptor dummy UNBOUND on
            # purpose (its slot may be null, so there is nothing to bind),
            # and every reference to it in the body lowers through the
            # slot — ``(*static_cast<t*>(_p_x))``.  Spelling the Fortran name
            # here named an identifier no declaration creates (measured:
            # gap_dg_alloc_comp_optional_1's ``arg.chars.deallocate()`` in
            # the lambda's entry actions, "'arg' was not declared").
            if base is None:
                from src.lowering.expr_hir import lower_expr as _lower
                base = (_lower(_hir_base, ctx) if ctx is not None else None)
            actions = _component_actions(
                pname, ctype.name, struct_types, struct_members, ctx,
                base=base, cname=cname, via_pointer=_via,
                hir_base=_hir_base)
            if not actions:
                continue
            if slot is None:
                out.extend(actions)
            else:
                out.append(CppIf(cond_obj=CppVariableRef(name=slot),
                                 then_body=actions))
            continue
        out.extend(_component_actions(pname, ctype.name,
                                      struct_types, struct_members, ctx,
                                      base=base, cname=cname,
                                      via_pointer=_via, hir_base=_hir_base))
    return out


def _component_finalization(access: CppMemberAccess, mtype: CppType,
                            ctx: Any, hir_base: Any = None,
                            member: str = "") -> List[CppStatement]:
    """The finalization an ALLOCATABLE component owes before deallocation.

    F2018 9.7.3.2 + 7.5.6.3(2): deallocating an entity finalizes it first,
    and the sequence is the component's ELEMENT type's.  It is read through
    the one fold (``final_hir``) from the component's DECLARED type — the
    same declaration these actions are emitted from.

    ``[]`` when the element is not a derived type, when its type declares no
    final subroutine and holds no finalizable component, or when the caller
    supplied no HIR designator to state the sequence over.
    """
    from src.hir.owning import descriptor_element_type
    from src.hir.nodes import HirMemberAccess
    from src.lowering.final_hir import (
        finalize_expression, is_finalizable_type)
    from src.lowering.call_hir import lower_call

    if ctx is None or mtype is None or hir_base is None or not member:
        return []
    elem = mtype.element_type if isinstance(mtype, CppArrayType) \
        else descriptor_element_type(mtype)
    if not isinstance(elem, CppNamedType) or not is_finalizable_type(
            ctx, elem.name):
        return []
    rank = (len(mtype.extents) or 1) if isinstance(mtype, CppArrayType) else 0
    return finalize_expression(
        HirMemberAccess(target=hir_base, member=member, cpp_type=mtype),
        elem.name, rank, ctx, lower_call)


def _component_actions(name: str,
                       type_name: str,
                       struct_types: Dict[str, Any],
                       struct_members: Dict[str, Dict[str, Any]],
                       ctx: Any = None,
                       base: Optional[CppExpression] = None,
                       cname: str = "",
                       via_pointer: bool = False,
                       hir_base: Any = None,
                       ) -> List[CppStatement]:
    """The per-component entry actions of one derived-type object."""
    components = list(struct_types.get(type_name) or [])
    member_types = struct_members.get(type_name) or {}
    if base is None:
        base = CppVariableRef(name=cname or _safe_ident(name))
    out: List[CppStatement] = []
    for member, declared_default in components:
        mtype = (member_types.get(member) or (None, []))[0]
        access = CppMemberAccess(target=base, member=_safe_ident(member),
                                 via_pointer=via_pointer)
        if _owns_storage(mtype):
            # F2018 8.5.10: an allocatable component of an INTENT(OUT) dummy
            # is deallocated.  ``deallocate()`` on an unallocated descriptor
            # is a no-op, which is the state the standard leaves.
            #
            # 9.7.3.2 makes that a FINALIZATION first: the component's target
            # is finalized before its storage is released (F2018 7.5.6.3(2)).
            # The sequence runs only when the component IS allocated — an
            # unallocated one holds no object (measured: gap_dg_finalize_50's
            # "finalizes an allocatable component object").
            assert mtype is not None
            fin = _component_finalization(access, mtype, ctx, hir_base,
                                          member)
            if fin:
                out.append(CppIf(
                    cond_obj=CppFunctionCall(name=_rn("allocated"),
                                             args=[access], is_intrinsic=True),
                    then_body=fin))
            out.append(CppExprStmt(expr_obj=CppMethodCall(
                target=access, method="deallocate", args=[])))
            continue
        if not declared_default or declared_default == "{}":
            continue    # no default initialization: the component is undefined
        out.append(CppExprStmt(expr_obj=CppBinaryOp(
            left=access, op=" = ",
            right=CppLiteral(value=declared_default))))
    return out
