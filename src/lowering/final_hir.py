"""FINAL call sites — HIR→CppIR for the invocations F2018 9.7.3.2 mandates.

The declaration lives on the type (``HirStructureDef.finals``) and the
sequence a type's finalization consists of is folded in
``src/hir/finalize.py``; this module turns that sequence into calls at the
sites the standard names.  It is the lowering half of the pair — it decides
nothing about WHICH subroutine applies, only how to invoke it.

Every call is built as a ``HirCall`` and handed to the ordinary call lowerer,
so a final subroutine crosses the ABI exactly like any other call (by
reference for a ``void*`` dummy, descriptor for an array, ...).  A second
path that emitted the call itself would be a second ABI authority.
"""

from __future__ import annotations
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.cpp_ir.cpp_types import (
    CppArrayType, CppNamedType, CppType, is_scalar_descriptor_type)
from src.cpp_ir.nodes import CppStatement
from src.hir.finalize import finalization_actions, is_finalizable
from src.hir.nodes import (
    HirAssignment, HirCall, HirCallArg, HirDeclaration, HirExpr,
    HirFunctionCall, HirMemberAccess, HirStmt, HirUnit, HirUnitKind,
    HirVariable,
)


def _members_of(ctx: Any) -> Callable[[str], Dict[str, CppType]]:
    """A ``struct_members`` view: ``{member: CppType}`` for one struct."""
    table = getattr(ctx, 'struct_members', None) or {}

    def members(struct_name: str) -> Dict[str, CppType]:
        return {m: t for m, (t, _extents)
                in (table.get(struct_name) or {}).items()}
    return members


def _proc_rank(ctx: Any, proc: str) -> int:
    """Rank of a final subroutine's sole dummy (0 when not declared)."""
    params = ((getattr(ctx, 'callee_signatures', None) or {})
              .get(proc, {}) or {}).get('params', [])
    if not params:
        return 0
    dummy = getattr(params[0], 'cpp_type', None)
    return 1 if isinstance(dummy, CppArrayType) else 0


def _proc_is_elemental(ctx: Any, proc: str) -> bool:
    """Whether the final subroutine is ELEMENTAL (F2018 7.5.3.2(3))."""
    symtab = getattr(ctx, 'global_symbols', None)
    sym = symtab.get(proc) if symtab is not None else None
    return bool(getattr(sym, 'is_elemental', False))


def finalization_sequence(ctx: Any, type_name: str, rank: int = 0
                          ) -> List[Tuple[str, Tuple[str, ...]]]:
    """The ``(procedure, component path)`` sequence for an object of a type."""
    finals = getattr(ctx, 'struct_finals', None) or {}
    return finalization_actions(
        type_name, rank,
        finals_of=lambda name: list(finals.get(name) or []),
        members_of=_members_of(ctx),
        proc_rank=lambda proc: _proc_rank(ctx, proc),
        proc_is_elemental=lambda proc: _proc_is_elemental(ctx, proc))


def is_finalizable_type(ctx: Any, type_name: str) -> bool:
    """Whether a declared type is finalizable (F2018 9.7.3.2)."""
    finals = getattr(ctx, 'struct_finals', None) or {}
    return is_finalizable(type_name,
                          lambda name: list(finals.get(name) or []),
                          _members_of(ctx))


# ═══════════════════════════════════════════════════════════════════
# Local objects at procedure exit
# ═══════════════════════════════════════════════════════════════════

def finalizable_locals(hu: HirUnit) -> List[Tuple[str, CppNamedType]]:
    """The unit's local objects that are finalized when its scope ends.

    A LOCAL non-dummy variable of a finalizable type (F2018 9.7.3.2 — the
    entity's scope ends).  Excluded, each for its own reason:

    * dummy arguments — a non-allocatable dummy is not finalized when the
      procedure returns (its storage belongs to the caller);
    * the function RESULT — the caller owns the result object; it is
      finalized by the statement that consumes it, not on return;
    * SAVE / COMMON / EQUIVALENCE storage — it outlives the scope;
    * POINTER — a pointer is not finalizable (its target is);
    * ALLOCATABLE and arrays — they need an allocated-check / rank
      selection the first landing does not implement, so no call is
      invented for them.
    """
    params = {p.name.lower() for p in (hu.params or []) if p.name}
    if hu.kind == HirUnitKind.FUNCTION:
        params.add((hu.result_name or hu.name or '').lower())
    entries = []
    for stmt in hu.body or []:
        if not isinstance(stmt, HirDeclaration):
            continue
        for sym in stmt.variables or []:
            name = (sym.name or '').lower()
            ctype = getattr(sym, 'cpp_type', None)
            if not name or name in params or not isinstance(ctype, CppNamedType):
                continue
            if (getattr(sym, 'is_save', False)
                    or getattr(sym, 'is_common', False)
                    or getattr(sym, 'is_equivalence', False)
                    or getattr(sym, 'is_parameter', False)
                    or getattr(sym, 'is_f90_pointer', False)
                    or getattr(sym, 'is_allocatable', False)
                    or getattr(sym, 'is_array', False)):
                continue
            entries.append((name, ctype))
    return entries


def scope_exit_finalization(
        hu: HirUnit, ctx: Any,
        call_lowerer: Callable[..., Optional[List[CppStatement]]]
        ) -> List[CppStatement]:
    """Statements finalizing the unit's local objects as its scope ends.

    Emitted in reverse declaration order (a stack unwinding: the standard
    leaves the order among distinct entities processor-dependent, while the
    components of one entity are ordinal and come from
    ``finalization_sequence``).

    A PROGRAM unit's locals are NOT finalized: F2018 7.5.3.2/9.7.3.2 list the
    procedure return and the block-construct exit, not the termination of the
    main program, and the reference compiler agrees — measured with a program
    whose only finalizable local is never assigned: it prints 0 at END (and
    gap_dg_finalize_42's ``mytype_final`` deliberately STOPs on an
    already-assigned object, which a program-end call would turn into a false
    failure).
    """
    if hu.kind == HirUnitKind.PROGRAM:
        return []
    out: List[CppStatement] = []
    for name, ctype in reversed(finalizable_locals(hu)):
        if not is_finalizable_type(ctx, ctype.name):
            continue
        out.extend(finalize_object(name, ctype, 0, ctx, call_lowerer))
    return out


def entry_finalization(
        hu: HirUnit, ctx: Any,
        call_lowerer: Callable[..., Optional[List[CppStatement]]]
        ) -> List[CppStatement]:
    """Statements finalizing the procedure's INTENT(OUT) dummies on entry.

    F2018 8.5.10: an ``INTENT(OUT)`` dummy becomes undefined on entry to the
    procedure, and 9.7.3.2 finalizes an entity whose value becomes undefined
    that way — which is why a defined assignment's left-hand object is
    finalized by the callee, not by the statement that calls it.

    Restrictions of this landing (a case not yet demanding them): the dummy
    must be a non-allocatable scalar of a finalizable type.  An ALLOCATABLE
    dummy is finalized only when it is allocated, and an array dummy needs
    the rank-selected final subroutine; neither call is invented here.
    """
    out: List[CppStatement] = []
    symtab = getattr(ctx, 'global_symbols', None)
    if symtab is None:
        return out
    for param in hu.params or []:
        name = (param.name or '').lower()
        if not name:
            continue
        sym = symtab.lookup_in_unit(hu.name, name,
                                    getattr(hu, 'file_id', '') or '')
        if getattr(sym, 'intent', '') != 'OUT':
            continue
        ctype = getattr(sym, 'cpp_type', None) or getattr(param, 'cpp_type',
                                                         None)
        if not isinstance(ctype, CppNamedType):
            continue
        if getattr(sym, 'is_allocatable', False) \
                or getattr(sym, 'is_array', False):
            continue
        if not is_finalizable_type(ctx, ctype.name):
            continue
        out.extend(finalize_object(name, ctype, 0, ctx, call_lowerer))
    return out


def _struct_def(ctx: Any, name: str) -> Optional[Any]:
    """The ``CppStructDef`` a C++ struct name denotes, or ``None``.

    Read from the two type-declaration tables ``hir.finalize.struct_finals``
    also reads: ``ctx.struct_defs`` (types of converted modules) and
    ``ctx.external_struct_defs`` (types of native ones).
    """
    for source in (getattr(ctx, 'struct_defs', None) or {},
                   getattr(ctx, 'external_struct_defs', None) or {}):
        for file_defs in source.values():
            for sd in file_defs:
                if sd.name.lower() == name.lower():
                    return sd
    return None


def has_default_initialization(ctx: Any, type_name: str) -> bool:
    """Whether a derived type declares default initialization (F2018 7.5.9).

    The answer is the TYPE's own declaration: a component with a declared
    initial value (``integer :: i = 3``, ``real, pointer :: p => null()``)
    makes the type one that has default initialization.  EXTENDS parents are
    followed — a child's object CONTAINS its parent (F2018 7.5.1), so the
    parent's defaults apply to it too.
    """
    seen: List[str] = []
    while type_name and type_name.lower() not in seen:
        seen.append(type_name.lower())
        sd = _struct_def(ctx, type_name)
        if sd is None:
            return False
        if any(m.init is not None or m.init_expr is not None
               for m in (getattr(sd, 'members', None) or [])):
            return True
        type_name = getattr(sd, 'extends', '') or ''
    return False


def entry_default_init(hu: HirUnit, ctx: Any) -> List[HirStmt]:
    """Assignments re-establishing an INTENT(OUT) dummy's default initialization.

    F2018 8.5.10: on entry an ``INTENT(OUT)`` dummy becomes undefined, and a
    dummy whose type has default initialization is then defined with that
    default (which is why ``call set(d)`` resets ``d%i`` to its declared
    ``2``, not to whatever the caller left there).

    ALLOCATABLE and POINTER dummies are excluded: the standard deallocates
    the former and makes the latter's association status undefined, so
    neither is default-initialized.  Intrinsic types declare no default
    initialization, so only named types are considered — for an array dummy
    through its ELEMENT type, the assignment then being the scalar-to-array
    broadcast the standard defines (each element gets the default).

    The value is the type's own structure constructor written with no
    actuals — ``T{}`` — which is the SAME authority the emitted struct
    declares its components' defaults from (C++ default member
    initializers); nothing here re-lists the components.  Returned as HIR
    assignments so the ordinary statement lowerer produces them, keeping a
    second reference/ABI authority out of this module.
    """
    out: List[HirStmt] = []
    symtab = getattr(ctx, 'global_symbols', None)
    if symtab is None:
        return out
    for param in hu.params or []:
        name = (param.name or '').lower()
        if not name:
            continue
        sym = symtab.lookup_in_unit(hu.name, name,
                                    getattr(hu, 'file_id', '') or '')
        if getattr(sym, 'intent', '') != 'OUT':
            continue
        # An OPTIONAL dummy has NO named object in the body: its every use is
        # inlined over the ``_p_<name>`` slot (``if (_p_x) *static_cast<T*>
        # (_p_x) = ...``), and the declaration layer's own entry action
        # (``abi.calling._emit_intent_out_default_inits``) already re-applies
        # the default under the same guard.  A HIR assignment here names a
        # variable nothing declares (measured: gap_dg_class_array_14's
        # ``y1`` — the reset was emitted twice, once guarded on the slot and
        # once as a write to a non-existent ``y1``).
        if getattr(sym, 'is_optional', False):
            continue
        if getattr(sym, 'is_allocatable', False) \
                or getattr(sym, 'is_f90_pointer', False):
            continue
        ctype = getattr(sym, 'cpp_type', None) or getattr(param, 'cpp_type',
                                                         None)
        elem = (ctype.element_type if isinstance(ctype, CppArrayType)
                else ctype)
        if not isinstance(elem, CppNamedType):
            continue
        if not has_default_initialization(ctx, elem.name):
            continue
        out.append(HirAssignment(
            target=HirVariable(name=name, cpp_type=ctype),
            value=HirFunctionCall(name=elem.name, cpp_type=elem)))
    return out


def finalize_object(name: str, ctype: CppType, rank: int, ctx: Any,
                    call_lowerer: Callable[..., Optional[List[CppStatement]]],
                    sequence_type: Optional[CppType] = None,
                    ) -> List[CppStatement]:
    """Statements finalizing the named object (F2018 9.7.3.2 sequence).

    *sequence_type* is the type whose finalization SEQUENCE applies when the
    object's own C++ type is a descriptor: an ALLOCATABLE scalar's
    ``f2c::scalar_ptr<T>`` says nothing about ``T``'s final subroutines,
    while the actual argument must still be the descriptor (its ``operator
    T&`` is what hands the callee the pointee).
    """
    base: HirExpr = HirVariable(name=name, cpp_type=ctype)
    seq = sequence_type if sequence_type is not None else ctype
    return _finalize_chain(base, getattr(seq, 'name', ''), rank,
                           ctx, call_lowerer)


def finalize_expression(expr: HirExpr, type_name: str, rank: int, ctx: Any,
                        call_lowerer: Callable[..., Optional[List[CppStatement]]],
                        ) -> List[CppStatement]:
    """Statements finalizing an arbitrary OBJECT DESIGNATOR.

    ``finalize_object`` states the rule for a named object; this is the same
    sequence applied to a designator that is not a bare name — an array
    SECTION (``b(2:3) = c``), whose elements the rank-N final subroutine is
    given.  The actual is handed to the ordinary call lowerer unchanged, so
    a section crosses the ABI exactly as it does for any other call.
    """
    return _finalize_chain(expr, type_name, rank, ctx, call_lowerer)


def _finalize_chain(expr: HirExpr, type_name: str, rank: int, ctx: Any,
                    call_lowerer: Callable[..., Optional[List[CppStatement]]],
                    ) -> List[CppStatement]:
    out: List[CppStatement] = []
    members = _members_of(ctx)(type_name)
    for proc, path in finalization_sequence(ctx, type_name, rank):
        actual = expr
        for member in path:
            actual = HirMemberAccess(target=actual, member=member,
                                     cpp_type=members[member])
        # These calls are synthesized HERE, so no ABI-classification pass
        # ever sees their actuals.  An ALLOCATABLE scalar is a ``scalar_ptr``
        # descriptor, which crosses the boundary as the descriptor object
        # (the classifier's ``descriptor`` class, whose predicate this is) —
        # the class the call lowerer would otherwise default to "scalar"
        # and spell ``&x``, handing the callee the descriptor's bytes.
        abi = ('descriptor'
               if is_scalar_descriptor_type(getattr(actual, 'cpp_type', None))
               else '')
        call = HirCall(name=proc, args=[HirCallArg(expr=actual, arg_abi=abi)])
        lowered = call_lowerer(call, ctx)
        if lowered:
            out.extend(lowered)
    return out
