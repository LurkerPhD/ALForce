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
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from src.cpp_ir.cpp_types import (
    CppArrayType, CppFundamentalType, CppNamedType, CppType,
    is_scalar_descriptor_type, is_void_cpp_type)
from src.cpp_ir.expressions import (CppExpression, CppFunctionCall,
                                    CppMethodCall, CppVariableRef)
from src.cpp_ir.nodes import (CppExprStmt, CppIf, CppStatement, CppVarDecl)
from src.hir.finalize import (
    ANY_RANK, finalization_actions, is_finalizable, proc_is_elemental,
    proc_rank, struct_module)
from src.hir.owning import descriptor_element_type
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


def finalization_sequence(ctx: Any, type_name: str, rank: int = 0
                          ) -> List[Tuple[str, Tuple[str, ...]]]:
    """The ``(procedure, component path)`` sequence for an object of a type.

    Each final procedure is read in the scope that DECLARES it — the module
    holding the entity's type — rather than in the flat name-keyed table, so
    two modules' same-named final subroutines keep their own rank/elemental
    answers (``proc_symbol``).  One module is used for the WHOLE chain: a
    final subroutine declared by a type reachable from this entity must be
    accessible in the module that defines the entity's type, and the nested
    component's own struct name may be a name several modules declare
    (gap_dg_finalize_44's three ``foo`` types, whose name-keyed module table
    keeps only one of them — picking by the component's name alone read
    mod3's non-elemental ``foo_destroy`` for a ``bar1`` declared in mod1,
    whose ``foo_destroy`` IS elemental).  ``proc_symbol`` falls back to the
    flat lookup when this module declares no such procedure.
    """
    finals = getattr(ctx, 'struct_finals', None) or {}
    module = struct_module(ctx, type_name)
    return finalization_actions(
        type_name, rank,
        finals_of=lambda name: list(finals.get(name) or []),
        members_of=_members_of(ctx),
        proc_rank=lambda proc, _owner: proc_rank(ctx, proc, module),
        proc_is_elemental=lambda proc, _owner: proc_is_elemental(
            ctx, proc, module))


def is_finalizable_type(ctx: Any, type_name: str) -> bool:
    """Whether a declared type is finalizable (F2018 9.7.3.2)."""
    finals = getattr(ctx, 'struct_finals', None) or {}
    return is_finalizable(type_name,
                          lambda name: list(finals.get(name) or []),
                          _members_of(ctx))


# ═══════════════════════════════════════════════════════════════════
# Local objects at procedure exit
# ═══════════════════════════════════════════════════════════════════

def finalizable_entities(decls: Any, ctx: Any = None
                         ) -> List[Tuple[str, CppType, bool, int]]:
    """The entries of *decls* whose scope end finalizes them.

    *decls* is a sequence of declaration ``HirSymbol`` snapshots — the
    ``variables`` of a ``HirDeclaration``, or the list a ``HirBlockEnd``
    carries.  The RULE is scope-independent and stated once here, so the
    unit exit and a BLOCK construct's termination cannot answer it
    differently:

    * SAVE / COMMON / EQUIVALENCE storage outlives the scope;
    * PARAMETER names a constant, which has no storage to finalize;
    * POINTER is not finalizable (its target is);
    * anything that is not a derived type is not finalizable.

    The ATTRIBUTE tests read the merged symbol table when *ctx* offers one,
    falling back to the declaration snapshot.  That order matters: the
    snapshot is what the bridge built from the declaration statement, while
    flags like SAVE are conferred by later statements (a ``SAVE`` statement,
    a DATA statement, ``-fno-automatic``) and recorded on the table's
    symbol — reading the snapshot alone would finalize storage that
    outlives the scope.

    Returns ``(name, ctype, is_allocatable, rank)`` per entry, in the order
    given; the caller states the rank-selected final subroutine and, for an
    ALLOCATABLE entry, the ``allocated`` guard.

    The TYPE and the RANK come from the merged symbol when there is one: a
    declaration snapshot is what the bridge built from the declaration
    statement, and the later resolution passes write their answers to the
    table (``CharLenResolutionPass`` says so at its own site).  A snapshot is
    the fallback for a name the table does not hold.
    """
    symtab = getattr(ctx, 'global_symbols', None) if ctx is not None else None
    out: List[Tuple[str, CppType, bool, int]] = []
    for sym in decls or []:
        name = (sym.name or '').lower()
        if not name:
            continue
        merged = symtab.lookup_current(name) if symtab is not None else None

        def field(attr: str, _m: Any = merged, _s: Any = sym) -> Any:
            v = getattr(_m, attr, None) if _m is not None else None
            return v if v is not None else getattr(_s, attr, None)

        def attr(flag: str, _m: Any = merged, _s: Any = sym) -> bool:
            return bool(getattr(_m, flag, False) or getattr(_s, flag, False))

        ctype = field('cpp_type')
        if ctype is None or is_void_cpp_type(ctype):
            continue
        if (attr('is_save') or attr('is_common') or attr('is_equivalence')
                or attr('is_parameter') or attr('is_f90_pointer')):
            continue
        if not isinstance(_entity_element_type(ctype), CppNamedType):
            continue
        out.append((name, ctype, attr('is_allocatable'),
                    len(field('dimensions') or [])))
    return out


def block_scoped_names(hu: HirUnit) -> Set[str]:
    """The names whose storage a BLOCK construct, not the unit, closes.

    A ``HirBlockEnd`` lists the entities its construct declared; the union
    over the unit's body is therefore the set of names the UNIT's own exit
    must NOT finalize — their scope ended earlier, at the construct's
    termination, and finalizing them again would run a second time on an
    object that no longer exists (F2018 9.7.3.2 puts each finalization at
    ONE scope end, the innermost one the entity belongs to).

    Walked through the shared body-attribute authority so a BLOCK inside an
    IF/DO/SELECT body is found exactly like a top-level one.
    """
    from src.hir.nodes import CONSTRUCT_BODY_ATTRS, HirBlockEnd

    out: Set[str] = set()

    def walk(stmts: Any) -> None:
        for s in stmts or []:
            if isinstance(s, HirBlockEnd):
                out.update((v.name or '').lower() for v in s.variables or [])
            for attr in CONSTRUCT_BODY_ATTRS:
                body = getattr(s, attr, None)
                if isinstance(body, list):
                    walk(body)

    walk(getattr(hu, 'body', None))
    return out


def finalizable_locals(hu: HirUnit) -> List[Tuple[str, CppType, bool, int]]:
    """The unit's local objects that are finalized when its scope ends.

    A LOCAL non-dummy, non-pointer variable of a finalizable type (F2018
    9.7.3.2 — the entity's scope ends).  Excluded, each for its own reason:

    * dummy arguments — a non-allocatable dummy is not finalized when the
      procedure returns (its storage belongs to the caller);
    * the function RESULT — the caller owns the result object; it is
      finalized by the statement that consumes it, not on return;
    * an entity a BLOCK construct declared — its scope ended at the
      construct's termination, where ``block_end_finalization`` states the
      calls (``block_scoped_names``);
    * SAVE / COMMON / EQUIVALENCE storage — it outlives the scope;
    * POINTER — a pointer is not finalizable (its target is).

    ALLOCATABLE and ARRAY locals are included; the caller states them with
    the rank-selected final subroutine and, for an ALLOCATABLE one, under an
    ``allocated`` guard (an unallocated ALLOCATABLE holds no object to
    finalize).  The third element of each entry says which of the two it is.
    """
    params = {p.name.lower() for p in (hu.params or []) if p.name}
    if hu.kind == HirUnitKind.FUNCTION:
        params.add((hu.result_name or hu.name or '').lower())
    block_names = block_scoped_names(hu)
    decls: List[Any] = []
    for stmt in hu.body or []:
        if not isinstance(stmt, HirDeclaration):
            continue
        for sym in stmt.variables or []:
            if (sym.name or '').lower() in params:
                continue
            decls.append(sym)
    return [e for e in finalizable_entities(decls)
            if e[0] not in block_names]


def scope_exit_finalization(
        hu: HirUnit, ctx: Any,
        call_lowerer: Callable[..., Optional[List[CppStatement]]]
        ) -> List[CppStatement]:
    """Statements finalizing the unit's local objects as its scope ends.

    Emitted in reverse declaration order (a stack unwinding: the standard
    leaves the order among distinct entities processor-dependent, while the
    components of one entity are ordinal and come from
    ``finalization_sequence``).  An ALLOCATABLE local's calls sit inside an
    ``allocated`` guard — an unallocated one holds no object.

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
    return _finalize_entries(finalizable_locals(hu), ctx, call_lowerer)


def block_end_finalization(
        stmt: Any, ctx: Any,
        call_lowerer: Callable[..., Optional[List[CppStatement]]]
        ) -> List[CppStatement]:
    """Statements a BLOCK construct's termination owes (F2018 9.7.3.2(3)).

    "A nonpointer nonallocatable local variable of a BLOCK construct is
    finalized immediately before it would become undefined due to
    termination of the BLOCK construct."  *stmt* is the ``HirBlockEnd``
    marker the bridge placed at that point, carrying the construct's own
    declaration entities; which of them the rule finalizes, and how, is
    ``finalizable_entities`` — the same predicate the unit exit reads.

    The same reversal applies, and for the same reason (each entity's own
    scope ends at this one point, and the standard leaves their relative
    order processor-dependent while the components of one entity are not).

    Restrictions of this landing, each a case not yet demanding it: the
    construct is exited by FALL-THROUGH.  A RETURN or a GOTO that leaves
    the construct jumps past the marker, so an entity it skips is not
    finalized on that path — the full rule would place the same calls on
    every exit edge (including a DO loop's CYCLE/EXIT), which is a
    control-flow question this marker does not answer.
    """
    if not getattr(stmt, 'variables', None):
        return []
    return _finalize_entries(finalizable_entities(stmt.variables, ctx),
                             ctx, call_lowerer)


def _finalize_entries(entries: List[Tuple[str, CppType, bool, int]],
                      ctx: Any,
                      call_lowerer: Callable[..., Optional[List[CppStatement]]]
                      ) -> List[CppStatement]:
    """The calls for *entries*, in reverse order, under their guards.

    The ONE place a set of scope-ending entities becomes statements, so the
    unit exit and a BLOCK construct's termination cannot state the rank
    selection or the ALLOCATABLE guard differently.
    """
    out: List[CppStatement] = []
    for name, ctype, is_alloc, rank in reversed(entries):
        rank, elem = (rank, _rank_and_element(ctype)[1]) if rank else \
            _rank_and_element(ctype)
        # A POLYMORPHIC entity first: what runs is decided by each element's
        # DYNAMIC type (F2018 7.5.6.2(1)), which no declared-type sequence can
        # state — including the case where the DECLARED type has no final at
        # all while the allocated one does.  Asked before the declared-type
        # test, because that test rejects exactly that case.
        dyn = _dynamic_finalization(name, ctype, ctx)
        if dyn:
            out.extend(dyn if not is_alloc
                       else _guarded_allocated(name, ctype, dyn, ctx))
            continue
        if not isinstance(elem, CppNamedType) \
                or not is_finalizable_type(ctx, elem.name):
            continue
        calls = finalize_object(name, ctype, rank, ctx, call_lowerer,
                                sequence_type=elem)
        if calls and is_alloc:
            calls = _guarded_allocated(name, ctype, calls, ctx)
        out.extend(calls)
    return out


def _dynamic_finalization(name: str, ctype: Any, ctx: Any
                          ) -> List[CppStatement]:
    """The statement finalizing a POLYMORPHIC entity by its dynamic type.

    F2018 7.5.6.2(1): "the final subroutine ... is the one whose dummy ... is
    of the DYNAMIC type".  A ``class(t)`` entity may hold elements of ``t`` or
    of any extension, so the sequence is a RUN-TIME question and the
    declared-type calls the rest of this module emits cannot state it.

    ``poly_array::finalize_by_tag`` is the runtime's answer: it walks the
    descriptor's elements at the descriptor's own stride and hands each to the
    object's DYNAMIC type token, whose ``finalize_scalar`` hook the emitter
    generated beside that type's struct declaration.  The hook states the
    WHOLE chain — the type's own final and then its parent's (F2018
    7.5.6.2(2)) — so the runtime needs no type from the call site at all: the
    token it already holds is the only type authority in the walk.  Emitting a
    callback instead would force this site to name a CONCRETE type, and the
    declared element type is precisely what the dynamic type may refine
    (measured: gap_dg_finalize_52, where the callback was instantiated with
    the declared ``solver_base_t`` and ran nothing at all).

    Only a descriptor (``f2c::poly_array``) has that walk.  Anything else —
    including a polymorphic SCALAR, whose ``class_desc`` carries ONE value
    rather than a shape — returns nothing, and the caller keeps the
    declared-type sequence as before.
    """
    from src.cpp_ir.cpp_types import CppTemplateType
    inner = ctype.element_type if hasattr(ctype, 'element_type') else None
    if not (isinstance(inner, CppTemplateType) and inner.kind == 'class_desc'):
        return []
    if inner.element_type is None:
        return []
    return [CppExprStmt(expr_obj=CppMethodCall(
        target=CppVariableRef(name=name),
        method="finalize_by_tag",
        args=[]))]


def _entity_element_type(ctype: Any) -> Any:
    """The type an entity of *ctype* has, seen through its own wrappers.

    A finalizable entity is named by the type its ELEMENTS are, and that type
    sits behind up to two wrappers: an ARRAY container's element slot, and —
    for a polymorphic entity — the ``f2c::class_desc<T>`` descriptor the
    container holds.  ``class(t), allocatable :: a(:)`` is therefore
    ``CppArrayType`` → ``class_desc<t>`` → ``t``, and reading only the first
    link answered the DESCRIPTOR, which is not a named type at all: the entity
    was dropped before any finalization could be emitted (measured:
    gap_dg_finalize_52's ``solver``, 0 of the 22 required calls).

    LOCAL to the finalization sequence, deliberately.  The shared
    ``hir.owning.descriptor_element_type`` answers "where does a member chain
    continue" for EVERY consumer, most of which address the container
    itself and would be wrong to see through an extra link — unwrapping
    twice there turned ``br({1,12,2})`` into the element type and emitted a
    ``->`` on an array value across 19 stems (measured: gap_dg_reshape,
    "'f2c::arr<foo, 2>' has no operand of type 'pointer'").  Finalization is
    the one question that needs the FULL chain, because what it selects is
    the final subroutine of the type the element denotes.
    """
    from src.cpp_ir.cpp_types import CppArrayType
    if isinstance(ctype, CppArrayType) and ctype.element_type is not None:
        ctype = ctype.element_type
    return descriptor_element_type(ctype)


def _rank_and_element(ctype: Any) -> Tuple[int, Any]:
    """``(rank, element type)`` an entity of *ctype* finalizes with.

    An ARRAY entity selects the final subroutine applicable to its RANK
    (F2018 7.5.3.2(3)); a scalar one is the rank-0 case, and a scalar
    descriptor's element is its pointee (the object whose type declares the
    final subroutines).
    """
    if isinstance(ctype, CppArrayType):
        return (len(ctype.extents) or 1), _entity_element_type(ctype.element_type)
    return 0, _entity_element_type(ctype)


def _guarded_allocated(name: str, ctype: Any,
                       calls: List[CppStatement], ctx: Any) -> List[CppStatement]:
    """*calls* under ``IF (ALLOCATED(name))`` — see ``scope_exit_finalization``."""
    cond = _expr_lowerer()(
        HirFunctionCall(
            name='allocated',
            args=[HirCallArg(expr=HirVariable(name=name, cpp_type=ctype))],
            is_intrinsic=True),
        ctx)
    if cond is None:
        return calls
    return [CppIf(cond_obj=cond, then_body=calls)]


def entry_finalization(
        hu: HirUnit, ctx: Any,
        call_lowerer: Callable[..., Optional[List[CppStatement]]]
        ) -> List[CppStatement]:
    """Statements finalizing the procedure's INTENT(OUT) dummies on entry.

    F2018 8.5.10: an ``INTENT(OUT)`` dummy becomes undefined on entry to the
    procedure, and 9.7.3.2 finalizes an entity whose value becomes undefined
    that way — which is why a defined assignment's left-hand object is
    finalized by the callee, not by the statement that calls it.

    A POLYMORPHIC (``CLASS(t)``) dummy is included: the final subroutines
    that apply are the declared type's (F2018 7.5.3.2 — a nonpolymorphic
    final subroutine applies to an entity whose declared type is t or an
    extension of t), and a final subroutine's own dummy is never polymorphic
    (C786: it is ``TYPE(t)``), so the call passes the descriptor's TARGET
    object rather than the descriptor — which is the ordinary lowering's
    answer for a class actual bound to a non-polymorphic dummy.
    Measured: gap_dg_finalize_46's defined assignment ``set(self, x)`` with
    ``class(t), intent(out) :: self`` never finalized ``self`` at all.

    Restrictions of this landing (a case not yet demanding them): the dummy
    must be a non-allocatable SCALAR of a finalizable type.  An ALLOCATABLE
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
        # The DECLARED type, not the ABI slot: the symbol records a dummy's
        # slot (``void``), so the unit's own signature is what states the
        # type its body sees.
        ctype = declared_object_type(ctx, name, None) \
            or getattr(param, 'cpp_type', None)
        # The type whose finalization SEQUENCE applies.  A scalar descriptor
        # (``class_desc<T>`` / ``scalar_ptr<T>``) states the declared type in
        # its element slot — that is the type whose final subroutines run,
        # while the object handed over is the descriptor's pointee.
        elem: Any = descriptor_element_type(ctype)
        if not isinstance(elem, CppNamedType):
            continue
        if getattr(sym, 'is_allocatable', False) \
                or getattr(sym, 'is_array', False):
            continue
        if not is_finalizable_type(ctx, elem.name):
            continue
        assert ctype is not None
        out.extend(finalize_object(name, ctype, 0, ctx, call_lowerer,
                                   sequence_type=elem))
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
            _ma = HirMemberAccess(target=actual, member=member,
                                  cpp_type=members[member])
            # F2018 7.5.1: a component of an ARRAY entity is itself an array
            # of that rank, so the reference is a WHOLE-ARRAY part reference
            # (9.7.2) — not a member lookup on the container, which has no
            # such member.  The typer records this flag for parsed nodes; a
            # synthesized one states it here for the same case (measured:
            # gap_dg_finalize_38's ``deallocate`` of a rank-1 array whose
            # element EXTENDS a finalizable parent).
            #
            # Set ONLY when the base really is the array: on a SCALAR entity
            # the reference is an ordinary member access, and flagging it
            # wrapped the scalar in a ``part_ref`` view whose ``flat_elem``
            # the element type does not have (measured: gap_dg_finalize_56,
            # "'struct t2' has no member named 'flat_elem'").
            _ma.part_ref_of_array = rank > 0
            actual = _ma
        # These calls are synthesized HERE, so no ABI-classification pass
        # ever sees their actuals.  An ALLOCATABLE scalar is a ``scalar_ptr``
        # descriptor and a polymorphic one a ``class_desc``, and both cross
        # the boundary as the descriptor OBJECT (the classifier's
        # ``descriptor`` class, whose predicate this is) — the class the call
        # lowerer would otherwise default to "scalar" and spell ``&x``,
        # handing the callee the descriptor's bytes.  Which of the
        # descriptor's two objects the callee receives is then the DUMMY's
        # decision (``abi.call_lowering.descriptor_arg_object``): the final
        # subroutine's dummy is never polymorphic (F2018 C786), so the
        # TARGET crosses.
        abi = ('descriptor'
               if is_scalar_descriptor_type(getattr(actual, 'cpp_type', None))
               else '')
        call = HirCall(name=proc, args=[HirCallArg(expr=actual, arg_abi=abi)],
                       binding_module=struct_module(ctx, type_name))
        lowered = call_lowerer(call, ctx)
        if lowered:
            out.extend(lowered)
    return out



# ═══════════════════════════════════════════════════════════════════
# Statement-level sites (F2018 7.5.6.3)
# ═══════════════════════════════════════════════════════════════════

#: ``(pre, post, restore)`` — see ``finalization_around_statement``.
Around = Tuple[List[CppStatement], List[CppStatement], Callable[[], None]]


def finalization_around_statement(
        stmt: HirStmt, ctx: Any, declared: Optional[Dict[str, Any]] = None,
        call_lowerer: Optional[Callable[..., Optional[List[CppStatement]]]] = None
        ) -> Around:
    """The finalization a STATEMENT owes, as ``(pre, post, restore)``.

    F2018 7.5.6.3 lists the events after which an entity is finalized; the
    ones a statement owns are:

    * (1) an INTRINSIC assignment finalizes the variable it defines, before
      the store — unless that variable is an unallocated ALLOCATABLE (a
      run-time fact, so the calls sit inside an ``allocated`` guard);
    * (3)/(5) a NONPOINTER FUNCTION RESULT is a temporary the caller owns, so
      it is finalized once the statement that used it has completed.  That is
      every reference whose result the statement consumes: the RHS of an
      assignment, an actual argument of a call, an I/O list item.

    *pre* runs before the statement, *post* after it (temporaries in reverse
    creation order), and *restore* puts the HIR statement back: the HIR is an
    analysis product and lowering must not consume it.

    A DEFINED assignment (a ``HirCall`` carrying ``is_defined_assignment``)
    finalizes its left-hand object in the CALLEE — that dummy is
    ``INTENT(OUT)``, and F2018 8.5.10 makes it undefined on entry — so the
    call site must not finalize it a second time.  The statement still owns
    its function-result temporaries.

    EVERY statement reaches this hook because ``stmt_hir.lower_stmt`` calls
    it, nested ones included.  A hook at the pass's statement loop saw only
    top-level statements: gap_dg_finalize_41's ``bits(i) = stuff_type(i)``
    inside a DO loop never materialized — and so never finalized — the
    ``stuff_type`` result, and ``final_calls`` came out 4 short.
    """
    from src.hir.nodes import HirAssignment, HirCall

    call_lowerer = call_lowerer or _default_call_lowerer()
    pre: List[CppStatement] = []
    post: List[CppStatement] = []
    restores: List[Callable[[], None]] = []

    def _merge(res: Around) -> None:
        p, q, r = res
        pre.extend(p)
        post[:0] = list(q)      # later temporaries are finalized FIRST
        restores.append(r)

    # A COMPONENT-WISE EXPANSION of an intrinsic derived-type assignment
    # (F2018 10.2.1.3) replaced the source statement, so the rules about that
    # assignment travel with the expansion's first statement: (1) finalizes
    # the variable before it is defined, and (3)/(5) finalizes the result
    # temporary the expansion materialized for the source's RHS once the
    # statement completes.
    expansion_target = getattr(stmt, 'expansion_of', None)
    if expansion_target is not None:
        _merge(_finalize_designator(expansion_target, ctx, declared,
                                    call_lowerer))
        _exp_temp = getattr(stmt, 'expansion_temp', None)
        if _exp_temp is not None:
            post[:0] = finalize_object(_exp_temp[0], _exp_temp[1], 0, ctx,
                                       call_lowerer)

    if isinstance(stmt, HirCall) and \
            getattr(stmt, 'is_defined_assignment', False) \
            and len(stmt.args or []) >= 2:
        # The right-hand expression's result is the value ASSIGNED: it is a
        # temporary of its own even when the left-hand object is finalized by
        # the callee (7.5.6.3(2) vs (3)).
        _merge(finalize_expression_temporaries(
            stmt.args[1], 'expr', ctx, call_lowerer))
        # The other actuals are ordinary statement expressions too.
        for arg in stmt.args[2:]:
            _merge(finalize_expression_temporaries(
                arg, 'expr', ctx, call_lowerer))
        return pre, post, _restore_chain(restores)

    if isinstance(stmt, HirAssignment):
        if getattr(stmt, 'is_stmt_func', False) or \
                getattr(stmt, 'is_assign_stmt', False):
            return [], [], _restore_chain(restores)
        _merge(_intrinsic_assignment_finalization(stmt, ctx, declared,
                                                  call_lowerer))
        return pre, post, _restore_chain(restores)

    # Every other statement: a CALL's arguments, an I/O list, an ALLOCATE
    # shape, ... — the expressions the statement itself holds.
    _merge(finalize_expression_temporaries(stmt, '', ctx, call_lowerer))
    return pre, post, _restore_chain(restores)


def _list_undo(lst: List[Any], idx: int, old: Any) -> Callable[[], None]:
    """A restore action that puts *old* back at ``lst[idx]``."""
    def _undo() -> None:
        lst[idx] = old
    return _undo


def _attr_undo(obj: Any, attr: str, old: Any) -> Callable[[], None]:
    """A restore action that puts *old* back at ``obj.attr``."""
    def _undo() -> None:
        setattr(obj, attr, old)
    return _undo


def _restore_chain(restores: List[Callable[[], None]]
                   ) -> Callable[[], None]:
    def restore() -> None:
        for r in reversed(restores):
            r()
    return restore


def _default_call_lowerer() -> Callable[..., Optional[List[CppStatement]]]:
    from src.lowering.call_hir import lower_call
    return lower_call


def declared_object_type(ctx: Any, name: str,
                         declared: Optional[Dict[str, Any]] = None
                         ) -> Optional[CppType]:
    """The type the CURRENT UNIT's body sees for the object *name*.

    Three authorities, in the order that makes each one answer for the
    object it actually describes:

    1. ``declared`` — the lowering's per-unit declaration map, which is where
       a LOCAL's declared type lives (``declared`` beats the flat symbol view
       for a name two units declare).
    2. the unit's OWN signature (``ctx.callee_signatures[unit].params``) —
       where a DUMMY's declared type lives.  The symbol table records a
       dummy's ABI slot (``void``) and ``declared`` deliberately does not
       override that, so reading either alone says "void" for every dummy
       (measured: gap_dg_finalize_55's ``x = elem(y)`` on an assumed-shape
       derived-type dummy ran no final at all — the target looked like
       ``void``).
    3. the symbol table — a USE-imported or module variable.
    """
    low = (name or '').lower()
    if not low:
        return None
    t = (declared or {}).get(low)
    if t is not None and not is_void_cpp_type(t):
        return t
    sigs = getattr(ctx, 'callee_signatures', None) or {}
    for unit in (getattr(ctx, 'unit_name', '') or '',
                 getattr(ctx, 'parent_unit_name', '') or ''):
        if not unit:
            continue
        sig = sigs.get(unit) or sigs.get(unit.lower()) or {}
        for p in (sig.get('params') or []):
            if (getattr(p, 'name', '') or '').lower() == low:
                pt = getattr(p, 'cpp_type', None)
                if pt is not None and not is_void_cpp_type(pt):
                    return pt
    symtab = getattr(ctx, 'global_symbols', None)
    sym = symtab.lookup_current(low) if symtab is not None else None
    st = getattr(sym, 'cpp_type', None)
    return None if st is None or is_void_cpp_type(st) else st


def _expr_lowerer() -> Callable[..., Any]:
    """The ONE expression lowerer (``lowering.expr_hir.lower_expr``).

    Imported lazily because ``expr_hir`` is the largest module of the
    lowering layer: a synthesized call's actual and a materialized function
    result are ordinary expressions and must be lowered by the ordinary
    lowerer, never spelled here.
    """
    from src.lowering.expr_hir import lower_expr
    return lower_expr


def _intrinsic_assignment_finalization(
        stmt: Any, ctx: Any, declared: Optional[Dict[str, Any]],
        call_lowerer: Callable[..., Optional[List[CppStatement]]]) -> Around:
    """Statements an INTRINSIC assignment owes (F2018 7.5.6.3(1) and (3)).

    *pre* finalizes the variable the statement defines — the bare variable,
    or the array SECTION a designator names — and *post* finalizes a
    finalizable function result of the RHS once the store has happened.

    The restrictions are the ones a case demanded, each a case not yet
    handled rather than a semantic decision: a component/member target is
    left alone, and an ALLOCATABLE target is finalized only when allocated,
    so its calls sit inside an ``allocated`` guard.  A scalar POINTER is not
    finalized: pointer assignment is a different statement and never reaches
    this path.
    """
    from src.hir.nodes import HirCallArg, HirFunctionCall, HirVariable

    tgt = getattr(stmt, 'target', None)
    if not isinstance(tgt, HirVariable) or not tgt.name:
        return _section_target_finalization(tgt, ctx, declared, call_lowerer)

    pre: List[CppStatement] = []
    post: List[CppStatement] = []
    restores: List[Callable[[], None]] = []

    # (3): a finalizable function result on the RHS is materialized into a
    # named temporary finalized AFTER the store — and so is any finalizable
    # result nested in it (``x = elem2(elem(y), elem(y))``), which is why
    # the RHS goes through the same expression walk every other statement's
    # expressions do.
    pre_val, post_val, restore = finalize_expression_temporaries(
        stmt, 'value', ctx, call_lowerer)
    pre.extend(pre_val)
    post.extend(post_val)
    restores.append(restore)

    # (1): the variable itself, finalized before the store.
    pre.extend(_finalize_designator(tgt, ctx, declared, call_lowerer)[0])
    # (1), second clause: an ALLOCATED ALLOCATABLE SUBOBJECT that the
    # assignment would release is finalized too — see
    # ``_allocatable_subobject_finalization``.
    pre.extend(_allocatable_subobject_finalization(tgt, ctx, call_lowerer))
    return pre, post, _restore_chain(restores)


def _finalize_designator(
        tgt: Any, ctx: Any, declared: Optional[Dict[str, Any]],
        call_lowerer: Callable[..., Optional[List[CppStatement]]]) -> Around:
    """Rule (1): the variable an assignment DEFINES is finalized first.

    F2018 7.5.6.3(1): "the variable is finalized before the assignment ...
    unless it is an unallocated allocatable".  The variable is read from the
    designator's own declaration — the lowering's per-unit map, the unit's
    signature for a dummy, the symbol table otherwise
    (``declared_object_type``) — and the final subroutine from the RANK the
    declaration states (F2018 7.5.3.2(3)).

    An INTENT(OUT) dummy is excluded: it is already undefined on entry and
    ``entry_finalization`` states that call at the procedure's own entry
    (F2018 8.5.10), so finalizing it again here would double-count every
    assignment to such a dummy (measured: gap_dg_finalize_47's
    ``final_init`` finalized ``this`` twice).  A POINTER is excluded too —
    pointer assignment is a different statement and never defines an object
    — and an unallocated ALLOCATABLE holds nothing to finalize, so its calls
    sit inside an ``allocated`` guard.
    """
    from src.hir.nodes import HirCallArg, HirFunctionCall, HirVariable

    if not isinstance(tgt, HirVariable) or not tgt.name:
        return _section_target_finalization(tgt, ctx, declared, call_lowerer)
    tsym = (ctx.global_symbols.lookup_current(tgt.name)
            if getattr(ctx, 'global_symbols', None) else None)
    ttype: Optional[CppType] = declared_object_type(ctx, tgt.name, declared)
    if ttype is None:
        return [], [], lambda: None
    is_alloc = getattr(tsym, 'is_allocatable', False)
    if isinstance(ttype, CppArrayType):
        # An ARRAY entity selects the final subroutine applicable to its RANK
        # (F2018 7.5.3.2(3)).
        #
        # The ELEMENT is the one the declared element type HOLDS, which is not
        # always the type object itself: a ``class(t)`` array's elements are
        # ``class_desc<t>`` descriptors, and the final subroutine is declared
        # by ``t``.  Reading the wrapper as the element type made the entity
        # look like it had no finalizable type at all, so the assignment
        # finalized nothing (measured: gap_dg_finalize_38's
        # ``MyClassArray = [simple(7), simple(8)]``, whose rank-1 final owes
        # one call).  This is the same unwrap ``descriptor_element_type``
        # already performs for the scalar descriptor below — one rule for
        # "what element does this wrapper describe", used by both branches.
        rank = len(ttype.extents) or 1
        elem = descriptor_element_type(ttype.element_type)
    else:
        rank, elem = 0, (descriptor_element_type(ttype) if is_alloc
                         else ttype)
    if not isinstance(elem, CppNamedType) \
            or not is_finalizable_type(ctx, elem.name) \
            or str(getattr(tsym, 'intent', '') or '').upper() == 'OUT' \
            or getattr(tsym, 'is_f90_pointer', False):
        return [], [], lambda: None
    # A POLYMORPHIC entity is finalized by each element's DYNAMIC type
    # (F2018 7.5.6.2(1)), which the declared-type sequence cannot state: a
    # ``class(simple), allocatable :: v(:)`` holding ``complicated`` elements
    # owes ``destructor4`` (the dynamic type's) and then the parent's
    # ``destructor2``, where the declared path emits only the latter.  The
    # DEALLOCATE and scope-exit paths already ask this same predicate before
    # their declared-type test; the ASSIGNMENT site is the third event
    # (F2018 7.5.6.3(1)) and states it the same way — one predicate, three
    # events (measured: gap_dg_finalize_38's
    # ``MyClassArray = constructor2(...)``, whose final_count read 2 of the
    # 4 the case expects).
    _dyn = _dynamic_finalization(tgt.name, ttype, ctx)
    if _dyn:
        return (_guarded_allocated(tgt.name, ttype, _dyn, ctx) if is_alloc
                else _dyn), [], lambda: None
    calls = finalize_object(tgt.name, ttype, rank, ctx, call_lowerer,
                            sequence_type=elem)
    if not calls:
        return [], [], lambda: None
    if is_alloc:
        return _guarded_allocated(tgt.name, ttype, calls, ctx), [], lambda: None
    return calls, [], lambda: None


def _allocatable_subobject_finalization(
        tgt: Any, ctx: Any,
        call_lowerer: Callable[..., Optional[List[CppStatement]]],
) -> List[CppStatement]:
    """Finalize a derived-type target's ALLOCATED ALLOCATABLE components.

    F2018 7.5.6.3(1): "If the variable is an allocated allocatable variable,
    or HAS AN ALLOCATED ALLOCATABLE SUBOBJECT, that would be deallocated by
    intrinsic assignment, the finalization occurs before the deallocation."
    The subobject clause is this function: ``type(t) :: x`` whose ``t`` holds
    ``type(u), allocatable :: c`` — when ``x`` is assigned, ``c``'s target is
    released, and ``u``'s final runs first.

    The C++ member is the descriptor (``f2c::scalar_ptr<u>`` /
    ``f2c::arr<u, N>``), so each call sits inside an ``allocated`` guard and
    names the POINTEE — ``finalize_object``'s ``sequence_type`` states that
    split (the descriptor crosses the ABI, the sequence is ``u``'s).

    Components of a SCALAR entity only.  An ARRAY entity's allocatable
    components are arrays per element, which the descriptor this builds
    cannot express; those stay unfinalized rather than being handed one
    element's member.
    """
    from src.hir.nodes import HirVariable as _HV
    from src.cpp_ir.cpp_types import (CppArrayType as _CAT,
                                      CppTemplateType as _CT,
                                      CppNamedType as _CNT)
    from src.hir.owning import descriptor_element_type as _dete
    if not isinstance(tgt, _HV) or not tgt.name:
        return []
    tsym = (ctx.global_symbols.lookup_current(tgt.name)
            if getattr(ctx, 'global_symbols', None) else None)
    ttype = getattr(tsym, 'cpp_type', None)
    if ttype is None or not isinstance(ttype, _CNT):
        return []
    #: Which of the type's components are ALLOCATABLE, from the DECLARATION
    #: (``struct_alloc_members``) rather than from the mapped C++ type.  The
    #: representation cannot answer it: a plain ``type(u) :: c(3)`` component
    #: and an ALLOCATABLE one are both ``f2c::arr<u,1,...>``, so testing the
    #: type made every derived-type component "allocatable" and emitted
    #: ``allocated(member)`` for a member that is not a descriptor — which
    #: does not compile (measured: gap_dg_finalize_41's
    #: ``type(stuff_type) :: things(3)``).  F2018 7.5.6.3(1) asks about an
    #: ALLOCATED ALLOCATABLE SUBOBJECT, so the attribute is the question.
    _alloc_members = (getattr(ctx, 'struct_alloc_members', None) or {}
                      ).get(ttype.name, {})
    out: List[CppStatement] = []
    for mname, mtype in (_members_of(ctx)(ttype.name) or {}).items():
        if not _alloc_members.get(mname.lower()):
            continue
        # The component must be a DESCRIPTOR of a by-value element: an
        # ALLOCATABLE/POINTER component is exactly the wrapper case.
        inner = mtype.element_type if isinstance(mtype, _CAT) \
            else (mtype.element_type if isinstance(mtype, _CT) else None)
        if not isinstance(inner, _CNT) or not inner.name:
            continue
        if not is_finalizable_type(ctx, inner.name):
            continue
        _rank = len(getattr(mtype, 'extents', None) or []) \
            if isinstance(mtype, _CAT) else 0
        _calls = _finalize_chain(
            HirMemberAccess(target=tgt, member=mname, cpp_type=mtype),
            inner.name, _rank, ctx, call_lowerer)
        if not _calls:
            continue
        _cond = _expr_lowerer()(
            HirFunctionCall(
                name='allocated',
                args=[HirCallArg(expr=HirMemberAccess(
                    target=tgt, member=mname, cpp_type=mtype))],
                is_intrinsic=True),
            ctx)
        out.append(CppIf(cond_obj=_cond, then_body=_calls))
    return out


def _section_target_finalization(
        tgt: Any, ctx: Any, declared: Optional[Dict[str, Any]],
        call_lowerer: Callable[..., Optional[List[CppStatement]]]) -> Around:
    """Statements finalizing an ARRAY SECTION an assignment defines.

    F2018 7.5.6.3(1) finalizes the variable before the store, and for
    ``b(2:3) = c`` that variable is the SECTION: its elements are the ones
    being replaced, and the RANK-N final subroutine is the one taken (F2018
    9.7.3.2).  The section designator is read for what it IS — the number of
    range subscripts states its rank (a scalar subscript drops its
    dimension) — and handed to ``finalize_expression``.

    ``[]`` for anything else: a scalar-subscripted element is a different
    designator (``b(2) = c`` defines one element, whose rank-0 final the
    object path states).
    """
    from src.hir.nodes import HirArrayRef, HirSubstringRef

    if not isinstance(tgt, (HirArrayRef, HirSubstringRef)) or not tgt.name:
        return [], [], lambda: None
    if isinstance(tgt, HirSubstringRef):
        # A rank-ONE section is spelled as the substring node by the parser
        # (the same node the whole runtime treats as a 1-D section), so its
        # section-ness is that a range is written.
        if tgt.start is None and tgt.end is None:
            return [], [], lambda: None
        rank = 1
    else:
        idx = getattr(tgt, 'indices', None) or []
        rank = sum(1 for i in idx if isinstance(i, (list, tuple)))
    if rank <= 0:
        return [], [], lambda: None
    arr_t = declared_object_type(ctx, tgt.name, declared)
    if not isinstance(arr_t, CppArrayType):
        return [], [], lambda: None
    # The element the declared element type HOLDS (see
    # ``_finalize_designator``): a ``class(t)`` section's elements are
    # ``class_desc<t>`` descriptors and its final subroutine is ``t``'s.
    elem = descriptor_element_type(arr_t.element_type)
    if not isinstance(elem, CppNamedType) \
            or not is_finalizable_type(ctx, elem.name):
        return [], [], lambda: None
    # A POLYMORPHIC section is finalized by each element's DYNAMIC type
    # (F2018 7.5.6.2(1)), which the declared-type sequence cannot state: a
    # ``class(simple), allocatable :: v(:)`` holding ``complicated`` elements
    # needs ``destructor4`` (the dynamic type's) BEFORE the parent's
    # ``destructor2``, and the declared path emits only the latter.  The same
    # ``_dynamic_finalization`` the DEALLOCATE and scope-exit paths already
    # use answers it — one predicate, three events (measured:
    # gap_dg_finalize_38's ``MyClassArray = constructor2(...)``, whose
    # final_count read 2 of the 4 the case expects).
    return (finalize_expression(tgt, elem.name, rank, ctx, call_lowerer),
            [], lambda: None)


def _finalizable_result_type(ctx: Any, val: Any) -> Optional[Any]:
    """The C++ type of a function result the statement must finalize, or None.

    ``None`` unless *val* is a FUNCTION REFERENCE (a structure constructor
    parses as a call node but is not one, F2018 7.5.10) whose result — or,
    for a descriptor result, whose pointee — is a finalizable derived type.

    An ELEMENTAL function applied to an ARRAY actual is answered with the
    ARRAY type of the result (the shape comes from the actual, F2018 15.8.2),
    because that result is an array VALUE: the expression layer lowers it to
    a generator (``f2c::ido``), and materializing the generator is what gives
    the statement an object to finalize (``_materialize_result``).  The test
    is ``expr_hir._has_array_expr_arg`` — the SAME predicate the expression
    lowerer uses to decide the call IS an elemental expansion, so the two
    cannot disagree about which calls denote an array.
    """
    from src.hir.nodes import HirFunctionCall
    from src.abi.mangle import derived_type_name

    if not isinstance(val, HirFunctionCall):
        return None
    if derived_type_name(val.name or '') in (getattr(ctx, 'struct_types', None)
                                            or {}):
        return None                       # a structure constructor
    rt = getattr(val, 'cpp_type', None)
    if rt is None:
        return None
    # An ARRAY result is finalized through its ELEMENT type, at its own rank
    # (F2018 9.7.3.2): the array is the temporary (``f2c::to_array`` of the
    # generator, or the result buffer the array-valued call wrote into).
    elem = rt.element_type if isinstance(rt, CppArrayType) \
        else descriptor_element_type(rt)
    if not isinstance(elem, CppNamedType) or not is_finalizable_type(
            ctx, elem.name):
        return None
    symtab = getattr(ctx, 'global_symbols', None)
    sym = symtab.get((val.name or '').lower()) if symtab is not None else None
    if sym is not None and getattr(sym, 'is_elemental', False):
        rank = _elemental_result_rank(ctx, val)
        if rank:
            # The expansion's SHAPE is its array operands' (F2018 15.8.2:
            # an elemental reference over arrays is conformable with them).
            return CppArrayType(element_type=elem, extents=[''] * rank)
    return rt


def _elemental_result_rank(ctx: Any, val: Any) -> int:
    """Rank of an ELEMENTAL reference's array result, or 0.

    The result's shape is its array actual's (F2018 15.8.2), and an actual
    that is itself an elemental reference over arrays is one — so the walk
    recurses through nested elemental calls (``elem(elem(y))``), the same way
    ``expr_hir._has_array_expr_arg`` decides that such a nested call denotes
    an array at all.  The RANK is all that is needed: the loop bound is the
    runtime's (``f2c::size`` of the materialized result).
    """
    from src.hir.nodes import HirFunctionCall

    for a in (val.args or []):
        arg = getattr(a, 'expr', a)
        t = getattr(arg, 'cpp_type', None)
        if isinstance(t, CppArrayType):
            return len(t.extents) or 1
        if isinstance(arg, HirFunctionCall):
            symtab = getattr(ctx, 'global_symbols', None)
            s = symtab.get((arg.name or '').lower()) \
                if symtab is not None else None
            if s is not None and getattr(s, 'is_elemental', False):
                r = _elemental_result_rank(ctx, arg)
                if r:
                    return r
    return 0


def _declare_temp(ctx: Any, name: str, ctype: Any,
                  is_array: bool = False) -> None:
    """Register a synthesized result temporary in the CURRENT unit's scope.

    A lowering-synthesized name has no ``HirDeclaration``, and the questions
    a later argument classification asks about an actual — its RANK above
    all (``call_hir._assumed_rank_actual_descriptor`` reads the symbol) — are
    symbol-table questions (AGENTS §8).  Without the registration an array
    temporary looked like a SCALAR whose element type was the container, so
    the rank-N final subroutine received a rank-0 descriptor over the array
    object (measured: gap_dg_finalize_51's ``b = finalizable_type([42,43])``).

    The same mechanism the AST→HIR bridge's ASSOCIATE temporary and
    ``OperatorOverloadResolvePass._mint_value_temp`` use: one symbol,
    declared in the unit whose body is being lowered.
    """
    symtab = getattr(ctx, 'global_symbols', None)
    if symtab is None:
        return
    from src.hir.nodes import HirSymbol
    symtab.declare_current(name, HirSymbol(
        name=name, cpp_name=name, cpp_type=ctype, is_array=is_array))


def _materialize_result(
        val: Any, set_expr: Callable, ctx: Any,
        call_lowerer: Callable[..., Optional[List[CppStatement]]]) -> Around:
    """Name a finalizable FUNCTION RESULT the statement holds, or do nothing.

    F2018 7.5.6.3(3)/(5): the result of a nonpointer function is a temporary
    the caller owns and finalizes once the statement completes, so the
    statement must name it.  ``set_expr(old, new)`` replaces the value and
    returns the node it displaced, so the HIR can be restored.

    Only a SCALAR result is materialized.  An ELEMENTAL function over an
    array lowers to a generator (``f2c::ido``), not to a value, so the
    temporary this rule wants does not exist at that point — the array case
    is left to a later landing rather than emitted as invalid C++ (measured:
    gap_dg_finalize_55's ``x = elem(y)``).

    An ALLOCATABLE result is a ``scalar_ptr`` descriptor: the temporary IS
    the descriptor (what the callee returns) and the final subroutine belongs
    to its POINTEE, invoked only when the result is allocated — the same
    run-time fact the target's own finalization is guarded by.

    An ELEMENTAL result over ARRAY actuals is a generator (``f2c::ido``), so
    the temporary is the ARRAY VALUE the runtime materializes from it
    (``f2c::to_array``, the same walk ``arr::operator=(implied_do)`` uses)
    and the finalization is the rank-N sequence over that array — one
    element-wise call per element (measured: gap_dg_finalize_55's
    ``x = elem(y)``, whose two-element result owes two calls).
    """
    from src.hir.nodes import HirCallArg, HirFunctionCall, HirVariable

    rt = _finalizable_result_type(ctx, val)
    if rt is None:
        return [], [], lambda: None
    init = _expr_lowerer()(val, ctx)
    if init is None:
        return [], [], lambda: None
    ctx.temp_fin_counter += 1
    tmp = f"_f2c_fin_{ctx.temp_fin_counter}"
    if isinstance(rt, CppArrayType):
        from src.intrinsics import runtime_name as _rn
        if isinstance(init, CppFunctionCall) and init.name == _rn("ido"):
            init = CppFunctionCall(name=_rn("to_array"), args=[init],
                                   is_intrinsic=True)
        # The temporary is the OWING container: an array-valued call's result
        # already arrives as a result buffer (a descriptor mirror), and the
        # assignment the statement performs copies it the same way.
        arr_t = CppArrayType(element_type=rt.element_type,
                             extents=[''] * (len(rt.extents) or 1))
        _declare_temp(ctx, tmp, arr_t, is_array=True)
        saved = set_expr(None, HirVariable(name=tmp, cpp_type=arr_t))
        pre: List[CppStatement] = [CppVarDecl(name=tmp, type=arr_t,
                                              init_expr=init)]
        post = finalize_object(tmp, arr_t, len(rt.extents) or 1, ctx,
                               call_lowerer, sequence_type=rt.element_type)
        return pre, post, lambda: set_expr(None, saved)
    saved = set_expr(None, HirVariable(name=tmp, cpp_type=rt))
    pre = [CppVarDecl(name=tmp, type=rt, init_expr=init)]
    post = finalize_object(tmp, rt, 0, ctx, call_lowerer,
                           sequence_type=descriptor_element_type(rt))
    if post and is_scalar_descriptor_type(rt):
        cond = _expr_lowerer()(
            HirFunctionCall(
                name='allocated',
                args=[HirCallArg(expr=HirVariable(name=tmp, cpp_type=rt))],
                is_intrinsic=True),
            ctx)
        post = [CppIf(cond_obj=cond, then_body=post)]
    return pre, post, lambda: set_expr(None, saved)


def finalize_expression_temporaries(
        holder: Any, attr: str, ctx: Any,
        call_lowerer: Callable[..., Optional[List[CppStatement]]]) -> Around:
    """Materialize the finalizable FUNCTION RESULTS *holder*'s expressions hold.

    F2018 7.5.6.3(5): a nonpointer function result is finalized once the
    statement that used it completes, so the statement must name it — for an
    ACTUAL ARGUMENT exactly as for an assignment's RHS (measured:
    gap_dg_finalize_47's ``final_get(final_set(4))`` never finalized the
    ``final_set`` result).  Every expression is read through the class-keyed
    authority ``hir.nodes.HIR_EXPR_ATTRS_BY_CLASS``, the same traversal the
    call counter and the implicit resolver use.

    *attr* names the ONE field of *holder* to start from; ``""`` walks every
    expression field of the statement itself (a CALL's arguments, an I/O
    list, ...).
    """
    from src.hir.nodes import HIR_EXPR_ATTRS_BY_CLASS

    pre: List[CppStatement] = []
    post: List[CppStatement] = []
    restores: List[Callable[[], None]] = []

    def _is_expr_value(v: Any) -> bool:
        return v is not None and not isinstance(
            v, (str, int, float, bool, bytes, list, tuple))

    def _visit(node: Any) -> Any:
        """Replace *node* with a finalizable result's temporary, or descend.

        A CALL's actuals are visited BEFORE the call itself: an actual that
        is a finalizable function reference is a temporary of the SAME
        statement (F2018 7.5.6.3(5)), and materializing it first both gives
        the outer call a named array/scalar to read and puts the two
        finalization sequences in the right order.  Measured:
        gap_dg_finalize_55's ``x = elem2(elem(y), elem(y))`` — the two
        ``elem(y)`` results were inlined element-wise into the outer
        expansion, so neither existed as an object and neither was
        finalized.
        """
        def _set_expr(_old: Any, new: Any) -> Any:
            nonlocal node
            old, node = node, new
            return old

        for name in HIR_EXPR_ATTRS_BY_CLASS.get(type(node), ()):
            cur = getattr(node, name, None)
            if isinstance(cur, list):
                for i, item in enumerate(cur):
                    if not _is_expr_value(item):
                        continue
                    rep = _visit(item)
                    if rep is not item:
                        restores.append(_list_undo(cur, i, item))
                        cur[i] = rep
            elif _is_expr_value(cur):
                rep = _visit(cur)
                if rep is not cur:
                    restores.append(_attr_undo(node, name, cur))
                    setattr(node, name, rep)
        p, q, _r = _materialize_result(node, _set_expr, ctx, call_lowerer)
        if p:
            pre.extend(p)
            post[:0] = list(q)   # an OUTER result is finalized last
        return node

    fields = (attr,) if attr else HIR_EXPR_ATTRS_BY_CLASS.get(type(holder), ())
    for name in fields:
        cur = getattr(holder, name, None)
        if isinstance(cur, list):
            for i, item in enumerate(cur):
                if not _is_expr_value(item):
                    continue
                rep = _visit(item)
                if rep is not item:
                    restores.append(_list_undo(cur, i, item))
                    cur[i] = rep
        elif _is_expr_value(cur):
            rep = _visit(cur)
            if rep is not cur:
                restores.append(_attr_undo(holder, name, cur))
                setattr(holder, name, rep)
    return pre, post, _restore_chain(restores)
