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
from src.cpp_ir.cpp_types import (
    CppArrayType, CppNamedType, CppType, is_scalar_descriptor_type)
from src.cpp_ir.expressions import (
    CppBinaryOp, CppLiteral, CppMemberAccess, CppMethodCall, CppVariableRef)
from src.cpp_ir.nodes import CppExprStmt, CppStatement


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
    SCALAR, non-allocatable, non-polymorphic derived type is handled: an
    ALLOCATABLE dummy is deallocated by the ABI prologue, and an array or
    polymorphic dummy would need a per-element walk (or a dynamic type) this
    landing does not state.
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
                or getattr(sym, 'is_array', False) \
                or getattr(sym, 'is_polymorphic', False):
            continue
        ctype = getattr(sym, 'cpp_type', None)
        if not isinstance(ctype, CppNamedType):
            continue
        out.extend(_component_actions(pname, ctype.name,
                                      struct_types, struct_members))
    return out


def _component_actions(name: str,
                       type_name: str,
                       struct_types: Dict[str, Any],
                       struct_members: Dict[str, Dict[str, Any]]
                       ) -> List[CppStatement]:
    """The per-component entry actions of one derived-type object."""
    components = list(struct_types.get(type_name) or [])
    member_types = struct_members.get(type_name) or {}
    base = CppVariableRef(name=_safe_ident(name))
    out: List[CppStatement] = []
    for member, declared_default in components:
        mtype = (member_types.get(member) or (None, []))[0]
        access = CppMemberAccess(target=base, member=_safe_ident(member))
        if _owns_storage(mtype):
            # F2018 8.5.10: an allocatable component of an INTENT(OUT) dummy
            # is deallocated.  ``deallocate()`` on an unallocated descriptor
            # is a no-op, which is the state the standard leaves.
            out.append(CppExprStmt(expr_obj=CppMethodCall(
                target=access, method="deallocate", args=[])))
            continue
        if not declared_default or declared_default == "{}":
            continue    # no default initialization: the component is undefined
        out.append(CppExprStmt(expr_obj=CppBinaryOp(
            left=access, op=" = ",
            right=CppLiteral(value=declared_default))))
    return out
