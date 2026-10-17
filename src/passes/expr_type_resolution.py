"""
ExprTypeResolutionPass — fill the Fortran semantic type onto every HIR
expression (audit 3.5 H008).

``HirExpr.cpp_type`` is the single field that records *what Fortran type an
expression has* (kind / width / array-ness).  Today only the HOLLERITH
channel writes it; every other expression reaches lowering with ``cpp_type
is None``, so lowering re-derives types ad hoc (audit §3.5 / H008 plan §3).
This pass fills the field for ALL expression kinds at the pre-lowering gate,
from the existing pass-layer authorities:

  - variables / array refs  → the scoped symbol table (``HirSymbol.cpp_type``)
  - literals                → the literal's own kind + flag widths
  - binary / unary ops      → Fortran result-kind promotion
  - calls                   → ``callee_signatures[].return_type``
  - member access           → ``struct_defs`` member types
  - substrings              → the referenced variable's CHARACTER type
  - implied-DO / constructors → element type of the body

The field holds the *semantic* type only — emission-form decisions (COMMON
``common_ref`` wrapping, Cray-pointee dereference, hidden length parameters,
``f2c_r8`` vs ``f2c_r8`` ABI width) remain lowering/ABI concerns and are
NOT encoded here (H008 plan §3.3/§3.7).

An expression whose type cannot be resolved is left ``None`` (never guessed);
the pre-lowering gate's H008 check is the enforcement point.
"""

from __future__ import annotations
import dataclasses
from typing import Any, Dict, List, Optional, Set, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.symbol_table import unit_scope_key
from src.lexer.lexer import is_defined_operator
from src.hir.nodes import (
    HirExpr, HirLiteral, HirVariable, HirArrayRef, HirSubstringRef,
    HirBinaryOp, HirUnaryOp, HirFunctionCall, HirMemberAccess,
    HirImpliedDo, HirArrayConstructor, HirUnit, HirSymbol, HirCall,
    HirStmt, CONSTRUCT_BODY_ATTRS,
)
from src.hir.params import collect_unit_param_decls
from src.hir.bindings import build_struct_bindings, select_generic_target
from src.hir.call_args import call_actual_dummies, dummy_is_procedure
from src.hir.type_identity import literal_cpp_type, array_value_cpp_type
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
    CppNamedType, CppTemplateType, is_void_cpp_type,
)
from src.abi.names import (F2C_INTEGER_CTOR, F2C_REAL_CTOR,
                           F2C_DOUBLE_CTOR, F2C_REAL_NAME, F2C_LOGICAL_CTOR,
                           default_real_type_name)
from src.type_mapping import TypeMappingFlags
from src.hir.owning import (descriptor_element_type as _descriptor_element_type,
                            is_scalar_owning_descriptor)
from src.cpp_ir.cpp_types import is_integer_cpp_type, is_float_cpp_type, \
    is_complex_cpp_type, is_scalar_descriptor_type


def _is_numeric_literal(name: str) -> bool:
    """True when *name* is a numeric token modeled as a name (DATA repeat
    counts, complex-part literals, ...), e.g. ``2`` / ``-1`` / ``1.2``."""
    import re as _re
    return bool(_re.match(r'^[+-]?(\d+(\.\d*)?|\.\d+)([eEdD][+-]?\d+)?$',
                          name))


# Field names per class, for the ``_walk`` descent.  ``dataclasses.fields``
# allocates a fresh tuple of ``Field`` objects on every call and ``_walk``
# asked it once per VISITED OBJECT — ~2.8M times on the LAPACK corpus, for an
# answer that is fixed per class.  Caching it restores a per-class cost to a
# per-class computation, with no change to WHICH objects are descended: the
# cache is keyed on the exact type, and a non-dataclass caches the empty tuple
# that ``is_dataclass(v)`` would have answered False for.
_FIELDS_BY_TYPE: Dict[type, tuple] = {}


def _cached_fields(t: type) -> tuple:
    """Field names of *t*, or ``()`` when *t* is not a dataclass."""
    names = _FIELDS_BY_TYPE.get(t)
    if names is None:
        names = _FIELDS_BY_TYPE[t] = (
            tuple(f.name for f in dataclasses.fields(t))
            if dataclasses.is_dataclass(t) else ())
    return names


def _promote(lt: Optional[CppType], rt: Optional[CppType]) -> Optional[CppType]:
    """Fortran arithmetic result TYPE (F2018 10.1.5 + gfortran empirical).

    Rules (verified against gfortran for the complex/real boundary):
    - same type           → that type
    - integer + integer   → the wider kind
    - integer + real      → the real kind
    - real + real         → the wider kind
    - complex + real      → a COMPLEX whose component takes the wider of the
      two widths (gfortran: KIND(C4+R8)=8, KIND(C8+R4)=8 — the complex result
      inherits the real precision).  The result is a complex even when the
      real operand is the wider one: only the KIND is taken from the real, not
      the type.
    - complex + complex   → the wider kind

    Conservative: unknown kinds (None / non-arithmetic) yield None rather
    than a guessed type.
    """
    if lt is None or rt is None:
        return None
    if lt == rt:
        return lt

    def _kind_of(t: CppType) -> int:
        """Numeric kind: 1=integer, 2=real, 3=complex, 0=other."""
        if is_integer_cpp_type(t):
            return 1
        if is_float_cpp_type(t):
            return 2
        if is_complex_cpp_type(t):
            return 3
        return 0

    lk, rk = _kind_of(lt), _kind_of(rt)
    if lk == 0 or rk == 0:
        return None
    # complex + real → a COMPLEX of the real operand's component kind
    # (gfortran empirical).  Only the KIND comes from the real operand; the
    # result stays complex.  Returning the real operand's type here made every
    # mixed complex/real expression look real, so `(X/S)` was typed `f2c_r4`
    # and an enclosing generic SQRT saw a real operand and emitted std::sqrt —
    # in clahqr's `SQRT((X/S)**2 + (U/S)**2)` that produced NaN and the
    # complex QR iteration never converged (R52 follow-up).
    if lk == 3 and rk == 2:
        return _complex_of_width(max(_component_width(lt),
                                     getattr(rt, 'size', 0)))
    if lk == 2 and rk == 3:
        return _complex_of_width(max(getattr(lt, 'size', 0),
                                     _component_width(rt)))
    # integer + real → the real kind.
    if lk == 1 and rk == 2:
        return rt
    if lk == 2 and rk == 1:
        return lt
    # complex + complex / real + real / integer + integer → wider kind.
    return lt if getattr(lt, 'size', 0) >= getattr(rt, 'size', 0) else rt


def _component_width(complex_type: CppType) -> int:
    """Component width in bytes of a COMPLEX type.

    The runtime complex type's NAME carries the complex total (f2c_c8 = two
    4-byte reals), so the component is half the size; ``size`` is authoritative
    when it is set, and halving is the fallback for a type built without one.
    """
    from src.intrinsics import _COMPLEX_COMPONENT_WIDTH
    by_name = _COMPLEX_COMPONENT_WIDTH.get(getattr(complex_type, 'name', ''))
    if by_name is not None:
        return by_name
    return max(1, getattr(complex_type, 'size', 0) // 2)


def _complex_of_width(component_width: int) -> CppType:
    """A COMPLEX whose component is *component_width* bytes."""
    from src.intrinsics import complex_type_name
    return CppFundamentalType(complex_type_name(component_width),
                              component_width * 2)


class ExprTypeResolutionPass(Pass):
    """Resolve the Fortran semantic type of every HIR expression."""

    name = "expr-type-resolution"
    description = "Resolve the Fortran semantic CppType of every HIR expression"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "callee_signatures",
                          "struct_defs", "external_module_use",
                          "external_struct_defs", "interface_map",
                          "module_rename_map",
                          # ``_call_type`` answers an array-valued function's
                          # reference with the DEFINING side's result layout,
                          # which is ArrayResultPass's record (pass 21, before
                          # this one at 28).  A READ — this pass does not write
                          # the field — so it belongs in ``requires``; listing it
                          # in ``produces`` would claim a write that never
                          # happens (AGENTS.md pass metadata: produces means
                          # written).
                          "array_result_shapes"}
    # ``implicit_types`` is also WRITTEN: a name this pass proves to be a
    # procedure designator is retracted from the bucket ImplicitResolverPass
    # minted it in (in-place mutation IS writing — AGENTS.md pass metadata).
    produces: Set[str] = {"hir_units", "implicit_types"}

    # The whole current-unit context (unit key AND host key) to restore once
    # ``_drop_procedure_actuals`` has visited other units' scopes.  Set per
    # unit in ``_resolve_unit``.  The context, not just the key: a same-named
    # child's host is only exact in the context it was entered with
    # (gap_same_named_contains_host_member_type).
    _ctx_before_drop: Any = None

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self.prepare(ctx)
        for hu in ctx.hir_units or []:
            self._resolve_unit(hu)
        return PassResult.success(input_data)

    # ── The rule, as an API other passes ask ─────────────────────
    #
    # "What is the Fortran semantic type of this HIR expression?" is not only
    # this pass's private step.  A generic / defined-operator reference names
    # the specific procedure ITS ACTUALS' TYPES pick out (F2018 15.5.2.4), and
    # the pass that resolves those references runs BEFORE this one — so it must
    # be able to ask this question rather than answer it itself.  It answers a
    # subset of the rules, and the subset is exactly what chooses the specific:
    # measured, a matcher with its own type view could not type an operand that
    # is itself an expression (``a .join. b + c``), so the operator stayed
    # unresolved and the H008 gate rejected the unit
    # (gap_defined_operator_dotted_name_variant).
    #
    # So the three steps ``run`` is made of are named.  ``prepare`` binds the
    # rule to a context, ``enter_unit``/``leave_unit`` scope it to one unit (a
    # name's type is its OWN unit's declaration), and ``resolve`` answers for
    # one expression.  ``run`` is exactly these, in order — so both callers
    # answer with ONE rule, and no consumer re-derives a second.

    def prepare(self, ctx: PassContext) -> None:
        """Bind this typer to *ctx*, without walking any unit yet."""
        self._ctx = ctx
        self._flags = TypeMappingFlags(int_width=ctx.int_width,
                                       real_width=ctx.real_width,
                                       compiler=ctx.fortran_compiler)
        self._struct_member_types = self._build_struct_member_types(ctx)
        self._struct_bindings = self._build_struct_bindings(ctx)
        self._unit_params = collect_unit_param_decls(ctx.hir_units)
        self._unresolved = 0

    def enter_unit(self, hu: HirUnit,
                   host_key: Optional[Tuple[str, str]] = None) -> None:
        """Scope this typer to *hu* — a name is resolved in the unit's scope.

        *host_key* is this unit's direct host when it is a CONTAINS child —
        the same host-association authority ``_symbol`` looks names up
        through, so a same-named child under a different host resolves
        exactly (gap_same_name_contains).  It is the host's scope KEY, not
        its name: two hosts of one file may each contain an ``inner``, and
        only the key says which one encloses this child
        (gap_same_named_contains_host_member_type).
        """
        self._current_unit = hu.name.lower()
        self._current_key = (hu.file_id, hu.name.lower())
        self._ctx.global_symbols.set_current_unit(
            hu.name.lower(), host_key=host_key, file_id=hu.file_id or "")

    def leave_unit(self) -> None:
        """Undo ``enter_unit`` — no unit is current again."""
        self._ctx.global_symbols.set_current_unit(None)

    def resolve(self, expr: Optional[HirExpr]) -> Optional[CppType]:
        """The semantic type of *expr* — THE rule, memoized on the node.

        A node already asked about is answered from its ``cpp_type``, so a
        caller may ask about overlapping expressions (an operand, then its
        parent) without resolving the shared subtree twice.
        """
        return self._resolve(expr)

    # ── Struct member type index ─────────────────────────────────

    @staticmethod
    def _build_struct_member_types(ctx: PassContext) -> Dict[str, Dict[str, CppType]]:
        """``{struct_name: {member_name: CppType}}`` from ctx.struct_defs
        (converted modules) and ctx.external_struct_defs (native modules)."""
        result: Dict[str, Dict[str, CppType]] = {}
        for file_defs in (ctx.struct_defs or {}).values():
            for sd in file_defs:
                result.setdefault(sd.name.lower(), {}) \
                    .update({m.name.lower(): m.type for m in sd.members})
        for file_defs in (ctx.external_struct_defs or {}).values():
            for sd in file_defs:
                result.setdefault(sd.name.lower(), {}) \
                    .update({m.name.lower(): m.type for m in sd.members})
        return result

    @staticmethod
    def _build_struct_bindings(ctx: PassContext) -> Dict[str, Dict[str, Any]]:
        """``{struct_name: {binding_name: binding}}`` — one fold, shared.

        A derived type's type-bound procedures are declared in the same
        place its members are (the type definition), so they are read from
        the same authority ``_build_struct_member_types`` reads — and folded
        by ``hir.bindings.build_struct_bindings``, which the lowering calls
        too: a second fold here would be a second answer waiting to drift.
        """
        return build_struct_bindings(ctx)

    # ── Unit / statement walk ────────────────────────────────────

    def _resolve_unit(self, hu: HirUnit,
                      host_key: Optional[Tuple[str, str]] = None) -> None:
        self.enter_unit(hu, host_key=host_key)
        try:
            # The retraction visits other units' scopes and restores this
            # one on the way out, so the walk below still runs inside *hu*.
            self._ctx_before_drop = \
                self._ctx.global_symbols.current_unit_context()
            self._drop_procedure_actuals(hu)
            for stmt in hu.body:
                self._walk(stmt)
        finally:
            self.leave_unit()
        for child in getattr(hu, 'contains', []):
            self._resolve_unit(child, host_key=unit_scope_key(hu))

    def _drop_procedure_actuals(self, hu: HirUnit) -> None:
        """Discard implicit locals that are really PROCEDURE designators.

        An actual written as a bare NAME at a dummy declared
        ``procedure(iface)`` denotes the procedure itself (F2018 15.5.2.4;
        ``src/hir/call_args.py``), so the name is not a variable of this unit
        — Fortran requires a unit that wants a variable of that name to
        declare one, and gfortran rejects the call outright when it does
        (``Invalid procedure argument``).  ``ImplicitResolverPass`` (pass 6)
        cannot know this: it runs before the callee signatures exist, so it
        minted an implicit local for the name, and a unit-local symbol WINS
        the per-unit lookup — every reader of the reference then saw the
        local and could no longer recognize a procedure.

        Measured: the module procedure ``my_cb`` forwarded as
        ``call h%put('abc', my_cb)`` was minted ``f2c_i4``; the generic
        dispatch this actual discriminates matched no specific and the whole
        reference stayed untyped -> H008
        (``gap_generic_dispatch_nonvalue_actual``).

        The implicit-local decision is CORRECTED at both of its products:
        the unit-scope SYMBOL is retracted (so a reference resolves to the
        procedure the name actually denotes) and the name is dropped from
        ``ctx.implicit_types`` (so no consumer declares it as a variable in
        the generated body).

        Only names ``ImplicitResolverPass`` actually MINTED are touched, and
        membership of its ``implicit_types`` bucket is exactly that test: a
        name the unit declares — a ``procedure(iface)`` DUMMY is a declared
        parameter — was never minted, so it is left alone (retracting it
        would erase a real declaration and the H007 gate would then report
        the reference as resolving to nothing).
        """
        found = self._procedure_actual_names(hu)
        declared = self._declared_names(hu)
        gs = self._ctx.global_symbols
        for file_id, unit_name in self._units_in(hu):
            bucket = (self._ctx.implicit_types or {}).get(
                (file_id, unit_name)) or {}
            gs.set_current_unit(unit_name, file_id=file_id or "")
            for vname in found:
                # ``bucket`` membership is the authority for "the implicit
                # rule MINTED this one", and ``declared`` for "the unit
                # declares it after all" — a ``procedure(iface)`` DUMMY is a
                # declared parameter, and so is an EXTERNAL one the minting
                # walk's own ``declared`` set misses.  Retracting a real
                # declaration would leave the reference resolving to nothing
                # and the H007 gate would report it.
                if vname in bucket and vname not in declared:
                    gs.retract_current(vname)
                    bucket.pop(vname, None)
        gs.set_current_unit_context(self._ctx_before_drop)

    @staticmethod
    def _declared_names(hu: HirUnit) -> Set[str]:
        """Names *hu* declares itself — its dummies and its EXTERNAL names."""
        names = {p.name.lower() for p in getattr(hu, 'params', []) or []
                 if getattr(p, 'name', '')}
        for stmt in hu.body:
            if getattr(stmt, 'var_type', '') == "EXTERNAL":
                for sym in getattr(stmt, 'variables', []) or []:
                    if getattr(sym, 'name', ''):
                        names.add(sym.name.lower())
        return names

    def _procedure_actual_names(self, hu: HirUnit) -> Set[str]:
        """Bare names *hu* writes where its callee declares a PROCEDURE dummy.

        A name is reported whether or not this unit also uses it elsewhere:
        the unit declares a variable of the name if it does, so no flag was
        ever due, and a name only declared for the designator's sake is
        exactly what the implicit rule should not have typed.
        """
        found: Set[str] = set()
        for call in self._calls_in(hu.body):
            for a, dummies in zip(
                    getattr(call, 'args', None) or [],
                    call_actual_dummies(call, self._ctx.callee_signatures,
                                        self._struct_bindings)):
                expr = getattr(a, 'expr', a)
                name = getattr(expr, 'name', '') or ''
                if name and any(dummy_is_procedure(d) for d in dummies):
                    found.add(name.lower())
        return found

    @staticmethod
    def _calls_in(body: List[HirStmt]) -> List[Any]:
        """Every ``HirCall`` / ``HirFunctionCall`` reachable from *body*.

        Walked through the shared ``CONSTRUCT_BODY_ATTRS`` and
        ``hir_expr_positions`` authorities, so a call nested at any depth (a
        condition, a CASE selector, an array subscript, an I/O list) is
        reached — never a hand-spelled attribute list.
        """
        from src.hir.nodes import HirCall, HirFunctionCall, hir_expr_positions
        out: List[Any] = []

        def _walk(node: Any) -> None:
            if isinstance(node, (HirCall, HirFunctionCall)):
                out.append(node)
            if isinstance(node, HirStmt):
                for _child in hir_expr_positions(node):
                    _walk(_child)
                for _attr in CONSTRUCT_BODY_ATTRS:
                    _block = getattr(node, _attr, None)
                    if isinstance(_block, list):
                        for _s in _block:
                            _walk(_s)
            elif dataclasses.is_dataclass(node):
                for _f in dataclasses.fields(node):
                    _v = getattr(node, _f.name)
                    if isinstance(_v, list):
                        for _x in _v:
                            if dataclasses.is_dataclass(_x):
                                _walk(_x)
                    elif dataclasses.is_dataclass(_v):
                        _walk(_v)

        for _stmt in body:
            _walk(_stmt)
        return out

    @staticmethod
    def _units_in(hu: HirUnit) -> List["tuple[str, str]"]:
        """``(file_id, unit_name)`` keys of *hu* and its CONTAINS children."""
        keys = [(hu.file_id or "", (hu.name or "").lower())]
        for child in getattr(hu, 'contains', []):
            keys.extend(ExprTypeResolutionPass._units_in(child))
        return keys

    def _walk(self, node: object) -> None:
        """Recursively resolve every HirExpr in a statement tree."""
        if isinstance(node, HirCall):
            self._resolve_designator(node)
        if isinstance(node, HirExpr):
            if node.cpp_type is None:
                node.cpp_type = self._resolve_expr(node)
                if node.cpp_type is None:
                    self._unresolved += 1
            self._note_descriptor_reach(node)
            self._note_part_ref_of_array(node)
            # Nested expression children are walked below regardless.
        for fname in _cached_fields(type(node)):
            val = getattr(node, fname)
            if isinstance(val, list):
                for v in val:
                    if _cached_fields(type(v)):
                        self._walk(v)
            elif _cached_fields(type(val)):
                self._walk(val)

    def _resolve_designator(self, call: HirCall) -> None:
        """Type the procedure designator of a type-bound CALL.

        ``CALL o%gen(a)`` parses as a HirCall whose ``called_via`` is the
        member access ``o%gen`` — the ACTUAL arguments ride on the CALL,
        while the designator node carries no ``indices`` at all.  A GENERIC
        binding dispatches on those actuals (F2018 15.5.2.4), so the
        designator can only be resolved from here, where both are in hand.
        The actuals' KEYWORD bindings ride on the call too, and are part of
        that rule — an actual written ``dummy=value`` associates by NAME, not
        by the position it sits at, so both are handed over.  Resolved before
        the descent below, so the designator is not left to be resolved a
        second time without its actuals.

        The ACTUALS are marked here too, before the designator asks for their
        types: an actual written as a bare NAME at a ``procedure(iface)``
        dummy denotes the PROCEDURE (F2018 15.5.2.4, ``src/hir/call_args.py``),
        so its type is the designator's code address rather than whatever the
        name's own rule would give it.
        """
        args = getattr(call, 'args', None) or []
        for a, dummies in zip(args, call_actual_dummies(
                call, self._ctx.callee_signatures, self._struct_bindings)):
            self._mark_procedure_actual(getattr(a, 'expr', a), dummies)
        via = getattr(call, 'called_via', None)
        if isinstance(via, HirMemberAccess) and via.cpp_type is None:
            via.cpp_type = self._member_type(
                via, [a.expr for a in args],
                getattr(call, 'keyword_args', None) or [])

    def _mark_procedure_actual(self, expr: Optional[HirExpr],
                               dummies: List[Any]) -> None:
        """Type a bare procedure NAME written at a PROCEDURE dummy.

        An actual's type is the DUMMY's (F2018 15.5.2.4), and for a
        ``procedure(iface)`` dummy that type is a code address — a designator
        has no Fortran value type, so this pass's own symbol lookup (which
        falls back to the implicit rule for a procedure name) cannot describe
        it.  The reference would otherwise be typed ``f2c_i4``: the generic
        dispatch it discriminates would match no specific and the whole
        reference would stay untyped -> H008
        (``gap_generic_dispatch_nonvalue_actual``).

        Only a bare ``HirVariable`` that denotes NO data entity is a
        designator here — a name that resolves to a variable has that
        variable's type (a ``type(c_ptr)`` actual of a generic is a C_PTR,
        never the procedure another specific of the same generic declares),
        and a call, an array element or a member access is an expression
        whose own rule already gives its type.  The question is asked of the
        symbol table's per-unit resolution (``is_data_entity``: the unit's
        own scope, then the host-association chain, then the global scope),
        NOT of the unit's own scope alone: a CONTAINS child whose host
        declares the name denotes the HOST's entity and its value, so asking
        ``lookup_current`` called that host INTEGER a code address and the
        emitted call handed its address to a ``void*`` slot
        (gap_contained_ancestor_var_actual_unwrapped: ``call g%get(eee)``
        inside a contained ``go`` emitted ``&eee_``, which no scope declares).
        """
        if not isinstance(expr, HirVariable) or not expr.name:
            return
        if self._ctx.global_symbols.is_data_entity(expr.name.lower()):
            return
        if not any(dummy_is_procedure(d) for d in dummies):
            return
        from src.type_mapping import procedure_designator_cpp_type
        expr.cpp_type = procedure_designator_cpp_type()

    def _note_descriptor_reach(self, node: object) -> None:
        """Record that *node* reaches a member THROUGH a descriptor.

        ``error%stat`` where ``error`` is a scalar ALLOCATABLE/POINTER lowers
        to ``error->stat``: C++ looks a member up in the object's own type
        before applying any conversion, so the ``.`` form does not compile
        against ``f2c::scalar_ptr<error_type>``.  A member SECTION
        (``e%arr(1:3)``) is lowered by a different function and needs the
        same fact, so both node classes carry the flag.  The lowering side
        cannot ask the question itself — it holds only the lowered
        CppExpression, whose render text it must not judge — so the answer is
        recorded HERE, where the HIR target and the symbol table are both
        available, on the HIR node (source round-trip, invariant 7: the flag
        rides with the node that carries the originating span).
        """
        if not isinstance(node, (HirMemberAccess, HirSubstringRef)):
            return
        target = node.target
        if isinstance(target, (HirVariable, HirArrayRef, HirFunctionCall)):
            t = getattr(self._symbol_for(target), 'cpp_type', None)
        elif isinstance(target, HirMemberAccess):
            # A NESTED chain: ``a%b%stat`` where ``a%b`` is itself the
            # descriptor.  Its type is resolved THROUGH ``_resolve`` rather
            # than read off the field: the parent is walked before its
            # children, so the inner node's ``cpp_type`` is not written yet
            # at this point, and ``_resolve`` is the accessor that fills it
            # on demand (same answer, order-independent).
            t = self._resolve(target)
        else:
            return
        if is_scalar_descriptor_type(t):
            node.via_pointer = True

    def _symbol_for(self, target: HirExpr) -> Optional[HirSymbol]:
        """Symbol the member-access TARGET names (scope-aware)."""
        name = getattr(target, 'name', '') or ''
        if not name:
            return None
        return self._symbol(name.lower())

    def _note_part_ref_of_array(self, node: object) -> None:
        """Record that *node* is a WHOLE-ARRAY part reference.

        ``a%c`` where ``a`` is ``type(t), dimension(2)``: the base object is
        an ARRAY and the component is scalar, so F2018 9.7.2 makes the
        reference an ARRAY — of the component type, with the base's rank and
        shape — and NOT a member of the container.  The lowering needs that
        answer: emitting ``a.c`` is a member lookup on ``f2c::arr<t, 1>``,
        which has no such member.

        Asked of the TARGET's resolved type (``CppArrayType`` — the same
        shape ``_map_array_type`` produces and ``_resolve_struct_name``
        already unwraps to reach the element struct), and of the struct's own
        declaration for the member (``_struct_member_types``, built from
        ``ctx.struct_defs``): both are the semantic authorities for this
        question, so no separate name-keyed test is introduced.  A subscripted
        reference (``a%c(i)``) is NOT one — the subscript selects an element
        first, and ``a(i)%c`` is an ordinary member access.

        The flag rides on the node beside ``via_pointer`` (invariant 7: source
        round-trip — the flag travels with the span that produced it), so a
        consumer reading only the HIR has the answer without re-deriving it.
        """
        if not isinstance(node, HirMemberAccess):
            return
        if node.indices or node.via_pointer:
            return                     # element selection, or through a descriptor
        target = node.target
        if isinstance(target, HirSubstringRef):
            # ``a(:)%c`` — a whole-array SECTION denotes the array itself
            # (F2018 9.7.2 applies to the base object, whatever its spelling),
            # so the member of its element is a whole-array part reference
            # exactly like ``a%c``.  A section off a member chain
            # (``o%items(1:3)%c``) or a base carrying subscripts selects
            # elements first and is not one.
            if target.target is not None or target.indices:
                return
        elif isinstance(target, (HirVariable, HirMemberAccess)):
            # The base must denote the whole ARRAY.  A target carrying its own
            # subscripts denotes an ELEMENT (``o.items(1)``), and while its
            # member type still reads as the array, ``o.items(1)%value`` is an
            # ordinary member access on one element — treating it as a part
            # reference wrapped a scalar in a view that expects an array base
            # (measured: ``part_ref(o.items(1), ...)`` on an ``inner&``, which
            # broke a previously-green derived-type test).
            if isinstance(target, HirMemberAccess) and target.indices:
                return
        else:
            return
        struct_name = self._resolve_struct_name(target)
        if struct_name is None:
            return
        t = (self._member_type(target)
             if isinstance(target, HirMemberAccess)
             else self._symbol_type(target.name))
        t = _descriptor_element_type(t)
        if not isinstance(t, CppArrayType) or t.is_c_array:
            return
        # The member must BE a component of the element type.  A type-bound
        # procedure name is not one (it is a CALL, lowered elsewhere), and a
        # container API name is not one either — neither is a part reference.
        member = (node.member or "").lower()
        if member not in self._struct_member_types.get(struct_name, {}):
            return
        node.part_ref_of_array = True

    # ── Per-kind semantic resolution ─────────────────────────────

    def _resolve_expr(self, expr: HirExpr) -> Optional[CppType]:
        if isinstance(expr, HirLiteral):
            return self._literal_type(expr)
        if isinstance(expr, HirVariable):
            # A BARE-NAME reference to one of this unit's procedure dummies
            # (``procedure(iface) :: cb``) denotes the procedure ITSELF, i.e.
            # a code address — the shape that reaches this branch as a whole
            # ACTUAL argument (``call consume(cb)``).  The symbol table's own
            # predicate answers it; ``_symbol_type`` cannot, because the
            # declaration is a meta statement carrying no Fortran VALUE type
            # (the dummy is usually the ONLY declaration of the name, so
            # there is no implicit rule left either).  Stated HERE rather
            # than inside ``_symbol_type`` so a CALL of the same name
            # (``y = f(3)`` — also a HirVariable in the HIR's call model)
            # never inherits the designator's value: its result type comes
            # from the interface, which ``_call_type`` resolves.
            if self._ctx.global_symbols.is_dummy_procedure_symbol(expr.name.lower()):
                from src.type_mapping import procedure_designator_cpp_type
                return procedure_designator_cpp_type()
            return self._symbol_type(expr.name)
        if isinstance(expr, HirArrayRef):
            return self._array_element_type(expr.name)
        if isinstance(expr, HirSubstringRef):
            if expr.target is not None:
                # Member-chain slice ``o%items(1:3)`` — the sliced name is a
                # member of the target's struct, not a variable.
                return self._member_slice_type(expr)
            if expr.indices:
                # ``v(i)(1:n)`` — the base name carries SUBSCRIPTS, so the
                # reference selects ONE element and the range is a substring
                # OF THAT ELEMENT.  Its type is therefore the array's ELEMENT
                # type — the same "semantically scalar" answer ``a(i)`` gets —
                # never the whole array's type.  The name's own type is the
                # ARRAY, and answering with it typed a CHARACTER substring as
                # an assumed-shape CHARACTER array: the generic dispatch it
                # discriminates (``select_generic_target``) then matched the
                # ARRAY specific instead of the SCALAR one gfortran picks
                # (gap_char_elem_substr_tbg), and the call was refused for a
                # descriptor this lowering only builds from a whole array.
                # The lowering reads the same subscripts off the same field
                # to decide scalar-vs-slice (``_lower_substring_ref``: a
                # CHARACTER array WITH indices is a scalar ``substr``), so
                # the dispatch this reference gets and the form it is
                # lowered to are answered from one fact.
                #
                # A reference with NO subscripts keeps the name's own type,
                # which is what the standard gives it: ``s(1:3)`` on a scalar
                # CHARACTER is a substring (a scalar), while ``a(lo:hi)`` on
                # an array is a SECTION — an array, not its element (F2018
                # 15.5.2.4 p2: rank is part of the type).  Re-typing every
                # substring reference as the element would answer the section
                # wrongly.
                return self._array_element_type(expr.name)
            return self._symbol_type(expr.name)
        if isinstance(expr, HirBinaryOp):
            return self._binary_type(expr)
        if isinstance(expr, HirUnaryOp):
            return self._unary_type(expr)
        if isinstance(expr, HirFunctionCall):
            return self._call_type(expr)
        if isinstance(expr, HirMemberAccess):
            return self._member_type(expr)
        if isinstance(expr, HirImpliedDo):
            return array_value_cpp_type(expr, self._resolve)
        if isinstance(expr, HirArrayConstructor):
            return array_value_cpp_type(expr, self._resolve)
        return None

    def _symbol(self, name: str) -> Optional[HirSymbol]:
        """Resolve *name* to its HirSymbol via the scoped symbol table.

        The probe order is Fortran's own name-resolution order (F2018 19.3):
        the unit's own scope, then the host-association chain innermost
        first, then the module/global scope.  Host association OUTRANKS the
        module scope, so a CONTAINS child's reference to a name its host
        declares must never be captured by a same-named module-scope
        entity: ``step``'s ``p`` is its host ``clone_walk``'s INTEGER, not
        the module's ``type(json_value) :: p`` that a module-level ABSTRACT
        INTERFACE left in the module scope — probing the module scope first
        left the expression untyped -> H008
        (gap_host_scope_shadowed_by_module_scope).

        This is the order the symbol table itself uses
        (``ScopedSymbolTable.lookup``), which is the authority for name
        resolution; the one thing this accessor adds is that a COMMON
        member's STORAGE type is accepted from the global scope, which
        per-unit lookup excludes by design.

        USE-renamed aliases (``use m, only: n => long_name``) are unwrapped
        first — the alias itself is never a symbol.  Returns None for names
        that only exist in non-symbol authorities (external_module_use,
        unit PARAMETER tables); callers consult those separately.
        """
        gs = self._ctx.global_symbols
        low = (name or "").lower()
        rkey = (getattr(self, '_current_key', ("", ""))[0],
                self._current_unit)
        alias = (self._ctx.module_rename_map or {}).get(rkey, {}).get(low)
        if alias:
            low = alias.lower()
        sym = gs.lookup_current(low)
        if sym is None:
            # Host association: a CONTAINS subprogram sees its host's local
            # variables through the host's unit scope — and its host's own
            # host's, innermost host first.
            sym = self._lookup_in_hosts(low)
        if sym is None:
            # The module scope.  COMMON members live in the global scope
            # (they are excluded from per-unit lookup by design — H007's
            # scope-pollution guard) but their STORAGE type is a legitimate
            # expression type.
            sym = gs.lookup_global(low)
        return sym

    def _symbol_type(self, name: str) -> Optional[CppType]:
        gs = self._ctx.global_symbols
        low = (name or "").lower()
        # USE-rename alias (``use m, only: n => long_name``): resolve to the
        # original module name before lookup — the alias itself is never a
        # symbol (module_use_rename.f90).
        rkey = (getattr(self, '_current_key', ("", ""))[0],
                self._current_unit)
        alias = (self._ctx.module_rename_map or {}).get(rkey, {}).get(low)
        if alias:
            low = alias.lower()
        sym = self._symbol(low)
        if sym is None:
            # USE-imported name of an external (unconverted) module: the
            # type lives in external_module_use (ModuleUsePass), not the
            # scoped symbol table.  Hosts see the same USE imports via host
            # association, so the whole host chain is probed (chain from the
            # symbol table's authoritative record).
            #
            # This map is keyed by the LOCAL spelling, i.e. the name that
            # appears in the using unit's source — NOT the original module
            # name (``external_module_var_info`` documents the same
            # convention and ``hir_validation`` probes it the same way).  For
            # an aliased import (``use m, only: n => long_name``) the alias
            # above has already rewritten ``low`` to ``long_name`` for the
            # SYMBOL lookup, so probe THIS map with the pre-alias spelling:
            # keying by the original name misses the entry and leaves the
            # expression untyped (H008), which is how
            # gap_write_unit_module_alias failed.  ``local`` is the parameter
            # that record captured — ``unit_out``, spelling of the USE site.
            # ``ext`` accumulates the local-name → info records of every unit
            # in the host chain (the per-unit maps are merged, so the key is
            # the local spelling, not the unit key).
            ext: Dict[str, Any] = {}
            # The current unit first, then each enclosing host — both as
            # scope keys, the identity this map and the symbol table are
            # keyed by (a host NAME may denote several units).
            probe_keys: List[Tuple[str, str]] = []
            if self._current_key:
                probe_keys.append(self._current_key)
            probe_keys.extend(gs.host_chain(self._current_unit))
            for key in probe_keys:
                ext = {**ext, **(self._ctx.external_module_use or {}).get(
                    key, {})}
            info = ext.get((name or "").lower())
            if info is not None:
                t = info.get("cpp_type")
                if t is not None:
                    return t
                # module_use_pass filters cpp_type None/void before recording
                # (lines 495/871), so this is unreachable today.  If the
                # invariant ever relaxes, leave None → H008 fails loudly at
                # the gate instead of silently typing an INTEGER PARAMETER
                # as f2c_real (review finding 4).
                return None
        if sym is None:
            # A PARAMETER constant of this unit (symbols registered after the
            # gate): its type derives from the declaration.
            if low in (self._unit_params or {}).get(self._current_unit, {}):
                return self._param_type(low)
            # USE, INTRINSIC-module named constant (IEEE_QUIET_NAN, ...).
            from src.intrinsics import (
                intrinsic_module_constant_ref, intrinsic_module_constant_value,
                intrinsic_module_kind,
            )
            _cv = intrinsic_module_constant_value(name)
            if _cv is not None:
                # A constant whose VALUE the standard fixes (IOSTAT_END,
                # C_NULL_CHAR).  Its Fortran type is stated BY the entity
                # table, beside the value — so this reads the authority
                # instead of inferring a type from the name.
                if _cv[0] == "CHARACTER":
                    return CppStringType(length=1)
                return CppFundamentalType(F2C_INTEGER_CTOR,
                                          self._ctx.int_width)
            from src.intrinsics import intrinsic_module_kind_array
            _ka = intrinsic_module_kind_array(name)
            if _ka is not None:
                # A kind ARRAY is an array of INTEGER kind values (F2018
                # 16.10.2), so its type is that array — required because the
                # name is a whole-array REFERENCE (``size(logical_kinds)``).
                return CppArrayType(
                    element_type=CppFundamentalType(F2C_INTEGER_CTOR,
                                                    self._ctx.int_width),
                    extents=[str(len(_ka))])
            if intrinsic_module_constant_ref(name):
                return CppFundamentalType(F2C_REAL_CTOR,
                                          self._ctx.real_width)
            kind = intrinsic_module_kind(name)
            if kind is not None:
                # An intrinsic-module kind selector (ISO_C_BINDING C_INT=4,
                # C_LONG=8; ISO_FORTRAN_ENV INT32=4 ...) used as an
                # expression (e.g. ``INT(x, c_long)``) is an integer
                # constant whose value is its KIND number.
                return CppFundamentalType(F2C_INTEGER_CTOR,
                                          self._ctx.int_width)
            if _is_numeric_literal(low):
                # A numeric token modeled as a name (DATA repeat counts,
                # complex-part literals) is an integer constant.
                return CppFundamentalType(F2C_INTEGER_CTOR,
                                          self._ctx.int_width)
            return None
        t = getattr(sym, 'cpp_type', None)
        if t is not None:
            # A scalar descriptor used as an EXPRESSION contributes its
            # POINTEE's type: Fortran spells ``e`` for the object the
            # descriptor holds, and the generated C++ relies on the
            # descriptor's implicit conversion in exactly the same places
            # (``e = e + 1``, ``WRITE(*,*) e``).  Returning the descriptor
            # itself left the arithmetic untyped — ``_promote`` has no rule
            # for ``f2c::scalar_ptr<T>`` — and the H008 gate rejected the
            # unit.  The DESCRIPTOR type stays on the symbol, which is what
            # the declaration path and ``_note_descriptor_reach`` read.
            if is_scalar_owning_descriptor(sym):
                return _descriptor_element_type(t) or t
            return t
        # A FUNCTION name with no explicit return type (or an ENTRY) carries
        # its return type via the callee signature / the default implicit
        # rule — never leave the function-name reference untyped
        # (array_declaration_3.f ``func1 = 0``, atan2.f ``ZON3 = ...``).
        if getattr(sym, 'is_procedure', False) \
                or getattr(sym, 'is_external', False) \
                or getattr(sym, 'is_stmt_func', False):
            sig = (self._ctx.callee_signatures or {}).get(low)
            if sig is not None:
                ret = sig.get("return_type")
                if ret is not None and not is_void_cpp_type(ret):
                    return ret
            from src.hir.implicit import default_implicit_cpp_type
            return default_implicit_cpp_type(
                low, self._ctx.int_width, self._ctx.real_width)
        if _is_numeric_literal(low):
            # A numeric token modeled as a name (DATA repeat counts etc.) is
            # an integer constant, never a variable.
            return CppFundamentalType(F2C_INTEGER_CTOR, self._ctx.int_width)
        return None

    def _lookup_in_hosts(self, low: str) -> Optional[HirSymbol]:
        """Look *low* up in the host-association chain's unit scopes.

        The host chain is the symbol table's authoritative fact
        (symbol_collector recorded child → host during collection) — this
        pass reads it, it does not re-derive it from the HIR (single source
        of truth; AGENTS.md §5).  The chain is walked by host KEY and the
        lookup is keyed by it (``lookup_in_key``), so a child of one host
        never reads a same-named host's locals
        (gap_same_named_contains_host_member_type).
        """
        gs = self._ctx.global_symbols
        for host_key in gs.host_chain(self._current_unit):
            sym = gs.lookup_in_key(host_key, low)
            if sym is not None:
                return sym
        return None

    def _param_type(self, low: str) -> Optional[CppType]:
        """CppType of a unit PARAMETER, inferred from its initializer."""
        decl = (self._unit_params or {}).get(self._current_unit, {}).get(low)
        if decl is None:
            return None
        for sym in decl.variables:
            if sym.name.lower() != low:
                continue
            t = self._literal_kind(sym.init_value)
            if t is not None:
                return t
        return CppFundamentalType(F2C_INTEGER_CTOR, self._ctx.int_width)

    def _literal_kind(self, expr: Optional[HirExpr]) -> Optional[CppType]:
        """Integer/real kind of a PARAMETER initializer expression."""
        from src.hir.nodes import HirLiteral, HirBinaryOp, HirUnaryOp
        if isinstance(expr, HirLiteral):
            lt = (expr.lit_type or "").upper()
            iw, rw = self._ctx.int_width, self._ctx.real_width
            if lt == "INTEGER":
                return CppFundamentalType(F2C_INTEGER_CTOR, iw)
            if lt in ("REAL", "DOUBLE"):
                # The NAME must match the SIZE: a REAL literal takes the
                # file's real width, so naming it f2c_r4 while sizing it 8
                # (under -r8) produced an inconsistent type — the generator
                # emits the name, so the value was typed 4 bytes where the
                # file declared 8.
                name = F2C_DOUBLE_CTOR if lt == "DOUBLE" \
                    else default_real_type_name(rw)
                return CppFundamentalType(name, rw)
        if isinstance(expr, (HirBinaryOp, HirUnaryOp)):
            for child in (getattr(expr, 'left', None), getattr(expr, 'right', None),
                          getattr(expr, 'operand', None)):
                t = self._literal_kind(child)
                if t is not None:
                    return t
        return None

    def _literal_type(self, expr: HirLiteral) -> Optional[CppType]:
        """The C++ type of a literal — ``src/hir/type_identity`` owns the rule.

        Delegated, not re-implemented: the generic / defined-operator
        matchers (passes 24 and 25, which run BEFORE this pass) need the same
        answer to pick a specific procedure, and a second copy of the rule
        here drifted from theirs — a CHARACTER literal typed ``f2c_i4`` on one
        side and a string on the other.
        """
        return literal_cpp_type(expr, self._ctx.int_width, self._ctx.real_width)

    def _string_type(self, name: str) -> Optional[CppType]:
        return self._symbol_type(name)

    def _array_element_type(self, name: str) -> Optional[CppType]:
        """Element type of an array reference ``a(i)`` (semantically scalar)."""
        t = self._symbol_type(name)
        if isinstance(t, CppArrayType):
            return t.element_type
        return t

    def _binary_type(self, expr: HirBinaryOp) -> Optional[CppType]:
        if expr.op == "=":
            rt = self._resolve(expr.right)
            # Keyword argument / assignment target: a bare left name is a
            # keyword (struct constructor ``config(mode=2)``, intrinsic
            # keyword ``reshape(..., pad=...)``), not a variable — it takes
            # the RHS value's type so H008 stays satisfied.
            lt = self._resolve(expr.left)
            if lt is None and isinstance(expr.left, HirVariable):
                expr.left.cpp_type = rt
                lt = rt
            return rt or lt
        if expr.op == "//":
            return CppStringType(length=0)
        if expr.op in ("+", "-", "*", "/", "**"):
            lt = self._resolve(expr.left)
            rt = self._resolve(expr.right)
            arr_t = lt if isinstance(lt, CppArrayType) else \
                (rt if isinstance(rt, CppArrayType) else None)
            if arr_t is not None:
                # Fortran whole-array arithmetic: element-wise, result keeps
                # the array shape; element kind follows scalar promotion.
                elem_l = lt.element_type if isinstance(lt, CppArrayType) else lt
                elem_r = rt.element_type if isinstance(rt, CppArrayType) else rt
                elem = _promote(elem_l, elem_r)
                if elem is None:
                    return None
                return CppArrayType(
                    element_type=elem,
                    extents=list(arr_t.extents),
                    lower_bounds=list(arr_t.lower_bounds),
                    is_c_array=arr_t.is_c_array,
                    is_assumed_size=arr_t.is_assumed_size,
                    is_assumed_shape=arr_t.is_assumed_shape,
                    view_base=arr_t.view_base,
                )
            return _promote(lt, rt)
        # A DEFINED operator (F2018 R1023, ``.myop.``) has no intrinsic
        # meaning, so this pass cannot type it: its result type is whatever
        # the specific procedure the program bound to it returns.  That
        # binding is ``OperatorOverloadResolvePass``'s job — it rewrites the
        # node to a call, for a module-level ``INTERFACE OPERATOR(.myop.)``
        # and for a type's ``generic :: operator(.myop.) => s`` (R450) alike,
        # so a spelling still standing here is one that pass could not place
        # (no binding is visible, or the operands do not pick out a specific).
        # The right answer is ``None`` — the H008 gate — never the LOGICAL the
        # comparison/logical fallthrough below would hand it.
        #
        # That fallthrough used to answer LOGICAL for ANY operator it did not
        # recognize, which made an unresolved defined operator look typed: the
        # unit passed the gate, and the lowering — whose operator table has no
        # entry for a defined spelling — silently emitted the expression
        # WITHOUT the operation (``b = to_u('abc') .hastag. x`` produced a bare
        # call and an unassigned ``b``; measured on
        # gap_defined_operator_dotted_type_bound).  A wrong answer the gate
        # cannot see is worse than a missing one it can.
        if is_defined_operator(expr.op):
            return None
        # Comparison (.EQ./.LT./.../==/!=) and logical (.AND./.OR./...) and
        # equivalence operators yield LOGICAL.
        return CppFundamentalType(F2C_LOGICAL_CTOR, self._ctx.int_width)

    def _unary_type(self, expr: HirUnaryOp) -> Optional[CppType]:
        if expr.op in ("-", "+"):
            return self._resolve(expr.operand)
        if expr.op == ".NOT.":
            return CppFundamentalType(F2C_LOGICAL_CTOR, self._ctx.int_width)
        return None

    def _call_type(self, expr: HirFunctionCall) -> Optional[CppType]:
        # Intrinsic calls have no callee signature.  Their result type is
        # fixed by the STANDARD (F2018 16.9) and is therefore a semantic
        # fact this pass can answer — but only for the families whose answer
        # depends on the call alone.  It must answer those, because a
        # reference whose result is DISCARDED is still an ACTUAL argument,
        # and a GENERIC type-bound reference is resolved by its actuals'
        # types (select_generic_target, F2018 15.5.2.4): an untyped actual
        # can never be proven to match a dummy, so no candidate is found and
        # the whole reference stays untyped -> H008
        # (gap_intrinsic_char_actual — ``o%emit(trim(buf))`` against
        # emit_int/emit_text, which are distinguished by exactly that
        # argument).  Every family is read from its authority in
        # ``src/intrinsics.py``; what is NOT modelled there stays untyped,
        # which is what H008's exemption for intrinsic calls is for.
        if expr.is_intrinsic:
            # The generic REDUCTIONS whose result type is a pure
            # function of the arguments' types: MAX/MIN.  Their runtime
            # helper is chosen by the operand type class
            # (intrinsics.TYPE_DIRECTED_INTRINSICS), and lowering reads that
            # class off the ARGUMENTS' cpp_type — so if the arguments are
            # themselves calls (``MAX(a, N + MAX(...))``) there was no type
            # to read and the whole thing fell back to the flat table's
            # r8 helper: an INTEGER MAX emitted as f2c::max_double, which
            # then made the enclosing f2c::max_int(i4, r8) ambiguous
            # (SRC/cgedmd.cpp:182).  Typing the node here is what makes the
            # argument-type question answerable at any nesting depth, and
            # it is the same place Fortran's own rule lives (F2018 16.9.116:
            # the result type is the type of the arguments).
            #
            # ``_promote`` is the existing authority for "the type of an
            # arithmetic combination of these operands", so reuse it rather
            # than re-derive a kind order here.
            _t = self._reduction_intrinsic_type(expr)
            if _t is not None:
                return _t
            # The type CONVERSIONS, whose result type the standard fixes from
            # the call's own KIND selector (INT/REAL/DBLE —
            # intrinsics.TYPE_CONVERSION_INTRINSICS) and not from the
            # runtime domain at all.  A GENERIC type-bound reference is
            # resolved by its ACTUALS' types (select_generic_target), and a
            # conversion is the only place that type is written for
            # ``json%update(p, to_unicode(path), real(val,RK), found)``.
            _t = self._conversion_intrinsic_type(expr)
            if _t is not None:
                return _t
            # The string-valued generics (TRIM/ADJUSTL/ADJUSTR), whose result
            # the pipeline emits as a string object — the family
            # ``intrinsics.CHARACTER_RESULT_INTRINSICS`` names.
            _t = self._character_intrinsic_type(expr)
            if _t is not None:
                return _t
            # The ARRAY families: the inquiries whose result is a default
            # INTEGER scalar and the transforms whose result is an array of
            # their SOURCE argument's type.  Same reason once more — 016's
            # failing reference is ``json%add(meta_array, 'data',
            # reshape(raw_array, [size(raw_array)]))``, and that third actual
            # is what tells the array specific from the scalar ones
            # (gap_intrinsic_array_actual).
            return self._array_intrinsic_type(expr)
        # An ARRAY-VALUED user function: its reference denotes an ARRAY, and
        # that is the whole point of ArrayResultPass recording it.  The
        # declared ``return_type`` is the result's ELEMENT type (the ABI
        # returns the result through the hidden slot), so answering it alone
        # types ``f(v)`` as a scalar — and every consumer of the type then
        # treats an array value as one element: the argument classifier stops
        # recognising it as an array VALUE (``_is_array_value_expr``), which
        # sends an array actual down the scalar wrapping path.  Measured:
        # ``call emit(tagged(vec))`` with a CHARACTER assumed-shape dummy was
        # refused as "a CHARACTER section / element" instead of binding
        # through the array-value descriptor.
        _arr_shape = (self._ctx.array_result_shapes or {}).get(
            expr.name.lower())
        if isinstance(_arr_shape, CppArrayType):
            return _arr_shape
        sig = (self._ctx.callee_signatures or {}).get(expr.name.lower())
        if sig is not None:
            ret = sig.get("return_type")
            if ret is not None:
                return None if is_void_cpp_type(ret) else ret
        # An INTERFACE-declared procedure (abstract interface, e.g.
        # ``INTERFACE FUNCTION C_TIME ... END INTERFACE`` in UNIX_TIME.f03)
        # is a known callable; its semantic return type lives in the
        # interface declaration (BIND(C) resolves to the C symbol).
        iface = (self._ctx.interface_map or {}).get(expr.name.lower())
        if iface is not None:
            # Interface-declared procedure (abstract INTERFACE FUNCTION ...,
            # e.g. C_TIME in UNIX_TIME.f03).  Its semantic return type lives
            # in the interface declaration; default to the file's INTEGER
            # kind so H008 passes — lowering resolves the actual BIND(C)
            # symbol and return ABI from the interface.
            #
            # ``ctx.interface_map`` holds TWO kinds of entry, and only one of
            # them can be answered here.  A procedure of a nameless interface
            # block IS this name (the block declares ``FUNCTION c_time``), so
            # the reference is a call to a known callable and only its return
            # type is unwritten.  A NAMED generic interface (``INTERFACE
            # getval / MODULE PROCEDURE getval_i, getval_r``) instead lists
            # the SPECIFICS it dispatches to, and ``GenericInterfaceResolve``
            # (pass 24, the pass immediately before the operator matcher that
            # asks this question) rewrites the reference to the one the
            # actuals pick — so a generic name still standing here is one that
            # pass could NOT place.  Answering INTEGER for it invents a result
            # type the gate cannot see, and a consumer that acts on it (the
            # operator matcher picks a specific from its operands' types,
            # F2018 15.5.2.4) then
            # chooses by a type the program does not have — measured: a
            # ``real`` function actual resolved to the INTEGER specific and
            # the emitted call was wrong by 2^31 (probe: ``getval(x) .join.
            # 3.0`` with specifics differing in REAL vs INTEGER).  ``None``
            # is the honest answer and the H008 gate reports it LOUDLY.
            declares_other_procedures = any(
                p.lower() != expr.name.lower() for p in iface)
            if declares_other_procedures:
                # ... UNLESS the same name is also a DERIVED TYPE.  Fortran
                # lets a generic interface carry the name of a derived type
                # (F2018 19.3.4; ``interface t / module procedure make_t``),
                # and the reference then has TWO readings.  The generic one is
                # tried FIRST, by the pass that owns it:
                # GenericInterfaceResolve rewrites the reference to the
                # specific whenever the actuals select one, so a spelling
                # still standing here means no specific was applicable — and
                # for that reference the structure constructor IS the
                # meaning (F2018 7.5.2: every derived type has a constructor
                # named after it).  ``t(flag = 7)`` against ``type t; integer
                # :: flag`` and ``interface t / module procedure make_t(x)``
                # selects no specific by ``flag``, and gfortran builds the
                # constructor (measured; the generic-first half is pinned by
                # gap_derived_type_ctor_vs_generic_interface_variant).
                #
                # The derived-type definition is the authority for that
                # reading — the SAME ``_is_struct_name`` the constructor
                # branch below asks, and the same ``struct_types`` key the
                # lowering's own constructor branch reads.  Refusing here
                # instead left the constructor untyped and the H008 gate
                # rejected the whole unit
                # (gap_derived_type_ctor_vs_generic_interface, and 016
                # json-fortran jf_test_34's ``json = json_core(...)``, where
                # ``json_core`` is both the type and a generic interface).
                #
                # The premise is "the resolver REJECTED the generic reading",
                # and only the resolver can say that.  Its
                # ``generic_undetermined`` flag marks the contrary verdict: the
                # name IS a visible generic, but an actual's type was not
                # determinable, so the pass could not prove no specific
                # applies — and for such a reference (``t(a = 1 + 0)``, whose
                # expression actual gfortran binds to the generic) the
                # constructor is NOT the meaning.  A flag-less reference in
                # this branch is the opposite: the generic was never a
                # candidate (the corpus shape, where it is not visible through
                # the USE chain though the name-keyed map still lists it).
                if not (self._is_struct_name(expr.name.lower())
                        and not expr.generic_undetermined):
                    return None
            else:
                return CppFundamentalType(F2C_INTEGER_CTOR,
                                          self._ctx.int_width)
        # A derived-type constructor call (``type(point) :: p = point(1,2)``)
        # has no callee signature; struct_defs is the authority.
        t = self._symbol_type(expr.name)
        if isinstance(t, CppNamedType):
            return t
        if isinstance(t, CppArrayType):
            # Fortran ``name(args)`` ambiguity: when *name* is an ARRAY
            # VARIABLE, the HIR models the array-element reference as a call
            # (ast_to_hir's _known_arrays only sees THIS unit's declared
            # arrays; a USE-imported module array is not visible there, so
            # ``names(i)`` becomes HirFunctionCall instead of HirArrayRef).
            # The semantic type of an array element is the ELEMENT type —
            # typing it as the whole array would mislead static-length
            # consumers (e.g. _char_ret_result_len_arg for a CHARACTER*(*)
            # return) into "unknown length".  The symbol table's
            # is_array/is_procedure facts are the authority here, the same
            # ones lowering's _lower_array_as_call branch keys on.
            sym = self._symbol(expr.name)
            if sym is not None and sym.is_array and not sym.is_procedure:
                return t.element_type
            return t
        if self._is_struct_name(expr.name.lower()):
            from src.abi.mangle import derived_type_name
            return CppNamedType(name=derived_type_name(expr.name.lower()))
        if t is not None:
            # A SCALAR type the symbol table already gave us (CppFundamentalType,
            # CppStringType, ...) is the answer, exactly like the two branches
            # above.  This case used to fall through to the implicit rule below
            # and get overwritten unconditionally, which silently discarded a
            # declared type.
            #
            # Measured on LAPACK SRC/zlargv.f, whose statement function
            #
            #     DOUBLE PRECISION CABSMAX, ABSSQ
            #     CABSMAX( FF ) = MAX( ABS( DBLE( FF ) ), ABS( DIMAG( FF ) ) )
            #
            # is not in ``callee_signatures`` (that table holds units, entries
            # and CONTAINS children only).  ``_symbol_type('cabsmax')`` returns
            # the declared f2c_r8, but the implicit rule then made it f2c_r4
            # because the name starts with 'c'.  ``SCALE = MAX(CABSMAX(F), ...)``
            # consequently lowered to f2c::max_real, which TRUNCATES two doubles
            # to 4 bytes: scale underflowed to 0, and the ``IF (SCALE.LE.SAFMN2)``
            # rescale loop in ZLARGV never terminated — the zsb driver hung.
            return t
        # GenericInterfaceResolvePass rewrote a generic call to its specific
        # procedure.  That happens AFTER SymbolCollectorPass, so no symbol
        # exists for the rewritten name and the lookup above returns None —
        # yet the resolved name denotes exactly the procedure the caller
        # would have named directly, so it must type identically to one.
        # Leaving it None fails the H008 gate before lowering
        # (gap_generic_interface_module_proc).
        from src.hir.implicit import default_implicit_cpp_type
        return default_implicit_cpp_type(
            expr.name.lower(), self._ctx.int_width, self._ctx.real_width)

    def _conversion_intrinsic_type(self, expr: HirFunctionCall
                                   ) -> Optional[CppType]:
        """Result type of a type-CONVERSION intrinsic, or ``None``.

        ``INT(x[,kind])`` is an integer of that kind and ``REAL(x[,kind])`` a
        real of that kind (F2018 16.9.100 / 16.9.161); ``DBLE`` is REAL with
        kind 8 (16.9.47).  The family is the intrinsic's identity and the
        width comes from the KIND selector — positional or the keyword form
        ``INT(x, KIND=8)`` — defaulting to the file's width for that family
        when no selector is written.  Those are the only two inputs, which is
        why the answer is available in the semantic layer even though the
        rest of an intrinsic's result type is the runtime's business.

        The selector is read with ``eval_kind_constant`` — the shared
        authority ``KindResolutionPass`` and the intrinsic-kind lowering rule
        already use — so a named PARAMETER, an intrinsic-module kind
        (``INT32``), a literal and an arithmetic expression all resolve the
        same way here as everywhere else.  The unit's USE-rename aliases go
        with it (``ctx.module_rename_map``, the same map ``_symbol``
        dereferences): an alias is never a symbol, and json-fortran writes
        this selector exactly that way (``json_IK => IK`` re-exported, then
        ``int(output_unit, IK)``), so without the map the selector — and with
        it the generic type-bound reference the conversion is an actual of —
        stayed untyped.  An unresolvable selector leaves the node untyped
        (``None``), never a defaulted width.
        """
        from src.hir.const_expr import eval_kind_constant
        from src.intrinsics import TYPE_CONVERSION_INTRINSICS
        family = TYPE_CONVERSION_INTRINSICS.get((expr.name or "").upper())
        if family is None:
            return None
        renames = (self._ctx.module_rename_map or {}).get(
            (getattr(self, '_current_key', ("", ""))[0],
             self._current_unit), {})
        positional: List[Any] = []
        selector: Optional[HirExpr] = None
        # ``KIND=`` is carried as the call's keyword binding (the parser
        # records the dummy NAME on ``HirFunctionCall.keyword_args``), so the
        # selector is the operand bound to "kind" — never an
        # assignment-shaped operand.
        _kw = {str(n).lower(): i
               for (n, i) in (getattr(expr, 'keyword_args', None) or [])}
        for _i, a in enumerate(expr.args):
            e = getattr(a, "expr", None)
            if _kw.get("kind") == _i:
                selector = e
                break
            positional.append(e)
        if selector is None and len(positional) > 1:
            selector = positional[1]
        width: Optional[int]
        if (selector is None and (expr.name or "").upper() == "DBLE"):
            # DBLE takes no KIND: its result kind is fixed by the standard's
            # double precision (16.9.47), the same width the -r8 pairing
            # keeps for DOUBLE PRECISION (src/runtime/common.h).
            from src.type_mapping import double_precision_size
            width = double_precision_size()
        elif selector is not None:
            width = eval_kind_constant(selector, self._ctx.global_symbols,
                                       renames=renames)
            if width is None:
                return None
        else:
            width = (self._ctx.int_width if family == "INTEGER"
                     else self._ctx.real_width)
        ctor = (F2C_INTEGER_CTOR if family == "INTEGER" else F2C_REAL_CTOR)
        return CppFundamentalType(ctor, width)

    def _character_intrinsic_type(self, expr: HirFunctionCall
                                  ) -> Optional[CppType]:
        """Result type of a CHARACTER-valued generic intrinsic, or ``None``.

        ``intrinsics.CHARACTER_RESULT_INTRINSICS`` is the authority:
        membership answers the CLASS (everything in it is CHARACTER), and the
        entry's value is the LEN the standard fixes for that member.  The
        class is what a matcher needs — a CHARACTER dummy accepts an actual of
        ANY length (the rule in ``src/hir/type_identity``, also why the
        standard forbids two specifics of one generic from differing merely in
        LEN) — and the LEN is what the CALL path needs, because the ABI passes
        a CHARACTER argument's length as a hidden slot the callee builds its
        view from (``call_abi_classifier._get_char_len`` reads this type): a
        length of 0 there is what handed every ACHAR actual to its callee
        empty (gap_char_actual_intrinsic).

        An entry recorded as ``None`` is a LEN the standard states as an
        EXPRESSION over the arguments (REPEAT: ``NCOPIES*LEN(STRING)``, TRIM:
        ``LEN_TRIM(STRING)``).  This pass does not evaluate it — the emitted
        call computes the length, and the one consumer that needs a
        compile-time width reads the runtime length instead when the width is
        0 (``_wrap_char_star_temp``'s unknown-length branch).  Length 0 is
        that "not statically known" answer, the same one every other
        non-constant-length CHARACTER expression gets (``//``, a substring, a
        function result) — and the pass' ``//`` result carries it too.

        Every entry's result above is a SCALAR, so this declines a call with
        an ARRAY argument instead of answering it: the elemental members
        (CHAR/ACHAR, F2018 16.9.8/16.9.42) have an array result there, whose
        type is the ARRAY family's question (``_array_intrinsic_type``) — a
        flat scalar LEN would type it as one character, a wrong answer rather
        than an absent one (measured: the generic dispatcher then picked the
        scalar specific and emitted ``f2c::fstring<1>(static_cast<char>({65,
        66}))``).  ``None`` leaves it to the H008 gate, which names the gap.

        Naming no intrinsic here is the point: which names are CHARACTER
        values, and how long their results are, are facts about the intrinsic,
        so they live in the table (铁律 6c) — not in a branch here.
        """
        from src.intrinsics import CHARACTER_RESULT_INTRINSICS
        name = (expr.name or "").upper()
        if name not in CHARACTER_RESULT_INTRINSICS:
            return None
        for _a in (expr.args or []):
            _arg = getattr(_a, 'expr', None)
            if _arg is None:
                continue
            if isinstance(self._resolve(_arg), CppArrayType):
                return None
        length = CHARACTER_RESULT_INTRINSICS[name]
        return CppStringType(length=length if length is not None else 0)

    def _reduction_intrinsic_type(self, expr: HirFunctionCall) -> Optional[CppType]:
        """Result type of a generic REDUCTION intrinsic (MAX/MIN), or None.

        Fortran fixes these by the arguments alone (F2018 16.9.116: the
        result type and kind are those of the argument with the greatest
        type and kind) — which is exactly ``_promote`` folded over the
        argument list.  The explicit-kind forms (MAX0/MAX1/AMAX0/AMAX1/
        DMAX1 and the MIN family) are NOT reductions of this kind: their
        declaration already fixes the result type, so they are excluded
        here and keep the flat table's entry (``intrinsics`` documents that
        split on ``TYPE_DIRECTED_INTRINSICS``, and this uses the same set).

        An argument that cannot be typed makes the whole reduction
        untypable rather than guessed, so a case the model does not cover
        keeps the pre-existing flat-table behaviour instead of silently
        changing helper.
        """
        from src.intrinsics import REDUCTION_TYPE_INTRINSICS
        if expr.name.upper() not in REDUCTION_TYPE_INTRINSICS:
            return None
        result: Optional[CppType] = None
        for a in expr.args:
            e = getattr(a, 'expr', None)
            if e is None:
                continue
            t = getattr(e, 'cpp_type', None)
            if t is None:
                t = self._resolve_expr(e)
            if t is None:
                return None
            result = t if result is None else _promote(result, t)
            if result is None:
                return None
        return result

    def _array_intrinsic_type(self, expr: HirFunctionCall) -> Optional[CppType]:
        """Result type of an ARRAY intrinsic family, or ``None``.

        Two families, both fixed by the standard from the call alone, and both
        read from their authority in ``src/intrinsics.py``:

        * the array INQUIRIES whose result is a DEFAULT INTEGER scalar
          (``ARRAY_SCALAR_INQUIRY_INTRINSICS``) — ``SIZE``/``COUNT``;
        * the array TRANSFORMS whose result is an ARRAY of their FIRST
          argument's type and type parameters, at the rank the standard fixes
          per intrinsic (``ARRAY_TRANSFORM_INTRINSICS``) — ``RESHAPE``/
          ``PACK``/``CSHIFT``/``EOSHIFT``/``UNPACK``/``TRANSPOSE``.

        The pass must answer this for the reason given on ``_call_type``: a
        reference whose result is DISCARDED is still an ACTUAL, and a GENERIC
        type-bound reference is resolved by its actuals' types (F2018
        15.5.2.4), so an untyped array actual left the whole reference
        untyped -> H008 (gap_intrinsic_array_actual).

        Two things are deliberately NOT answered, because a guess would be
        worse than the loud H008 the gate reports (the same judgement
        ``CHARACTER_RESULT_INTRINSICS``' docstring records for an unmodelled
        name): a KIND selector, whose width is part of the identity the
        matcher compares and which would need each family's dummy order to
        read; and a call whose actuals are written by KEYWORD, because the
        rule below reads the SOURCE POSITIONS (a keyword does not reorder a
        call, but a transform's SOURCE/SHAPE arguments are identified by the
        position they are written at, and only the written order says which is
        which).  ``MATMUL`` and ``SHAPE`` are unmodelled for the reasons on
        the table.
        """
        from src.intrinsics import (ARRAY_SCALAR_INQUIRY_INTRINSICS,
                                    ARRAY_TRANSFORM_INTRINSICS)
        name = (expr.name or "").upper()
        keyword_pairs = getattr(expr, 'keyword_args', None) or ()
        if name in ARRAY_SCALAR_INQUIRY_INTRINSICS:
            # ``SIZE(A[,DIM][,KIND])`` / ``COUNT(M[,DIM][,KIND])``: DIM is a
            # scalar argument that does not change the result type, while a
            # KIND selector (positional third, or the ``KIND=`` keyword)
            # fixes a width this rule does not read — such a call stays
            # untyped rather than defaulting.
            if len(expr.args) > 2:
                return None
            if any(str(n).lower() == "kind" for (n, _i) in keyword_pairs):
                return None
            return CppFundamentalType(F2C_INTEGER_CTOR, self._ctx.int_width)
        rule = ARRAY_TRANSFORM_INTRINSICS.get(name)
        if rule is None or keyword_pairs:
            return None
        element = self._array_source_element_type(expr)
        if element is None:
            return None
        rank = self._array_result_rank(expr, rule)
        if rank is None:
            return None
        return CppArrayType(element_type=element, extents=["0"] * rank,
                            is_assumed_shape=True)

    def _array_source_element_type(self, expr: HirFunctionCall
                                   ) -> Optional[CppType]:
        """Element type an array transform takes from its FIRST argument.

        Every modelled transform's result has the type and type parameters of
        its first argument (SOURCE for RESHAPE, ARRAY for PACK/CSHIFT/EOSHIFT,
        MATRIX for TRANSPOSE, VECTOR — which the standard constrains to
        FIELD's type for exactly this reason — for UNPACK), so this unwraps
        that argument's ARRAY type to its element.  A scalar or unresolvable
        argument answers ``None``: an array transform whose operand is not an
        array is a call this rule does not model, not one it should type with
        a guessed element.
        """
        if not expr.args:
            return None
        arg = getattr(expr.args[0], 'expr', None)
        if arg is None:
            return None
        t = self._resolve(arg)
        return t.element_type if isinstance(t, CppArrayType) else None

    def _array_result_rank(self, expr: HirFunctionCall, rule: Any
                           ) -> Optional[int]:
        """RANK an array transform's result has, per its table *rule*.

        ``rule`` is the ``ARRAY_TRANSFORM_INTRINSICS`` value: a fixed rank, or
        ``("arg", i)`` / ``("len", i)`` naming the argument the rank is read
        from — an argument's own RANK for CSHIFT/EOSHIFT/UNPACK, and the
        LENGTH of the SHAPE selector for RESHAPE (its result rank is
        ``SIZE(SHAPE)``, which is why ``reshape(a, [2,3])`` is rank two while
        its SHAPE argument is rank one).  ``None`` when that argument is not
        there, or is not a compile-time vector this pass can measure — the
        result then stays untyped.
        """
        if isinstance(rule, int):
            return rule
        _kind, index = rule
        if index >= len(expr.args):
            return None
        arg = getattr(expr.args[index], 'expr', None)
        if arg is None:
            return None
        if _kind == "arg":
            t = self._resolve(arg)
            return len(t.extents) if isinstance(t, CppArrayType) else None
        if isinstance(arg, HirArrayConstructor):
            # The LENGTH of a compile-time SHAPE selector: its AC-VALUE list
            # of scalar values, one element each, so the count IS the length.
            # An implied-DO ac-value stands for the SEQUENCE its body
            # produces, so the length is whatever that loop yields — a
            # runtime count this rule cannot read, and counting the ac-value
            # as ONE would answer a rank the program does not have
            # (measured: ``reshape(raw, [(i, i=1,2)])`` is a rank-TWO result
            # that gfortran dispatches to the matrix specific, while counting
            # the implied-DO as one element typed it rank one and dispatched
            # to the vector one).  Unmeasurable is answered ``None``, never a
            # wrong rank: a wrong rank is a wrong DISPATCH, which the gate
            # cannot see, whereas ``None`` is the loud H008.
            #
            # A runtime SHAPE (a variable or an expression) is unmeasurable
            # for the same reason, and stays untyped here even though
            # LOWERING keeps its historical 2-D runtime overload for it —
            # that is the emission's choice, not the Fortran type.
            elements = list(arg.elements or [])
            if not elements or any(e is None or isinstance(e, HirImpliedDo)
                                   for e in elements):
                return None
            return len(elements)
        return None

    def _is_struct_name(self, name: str) -> bool:
        """Whether *name* is a derived type defined in this conversion.

        *name* is the source spelling; the struct was registered under its
        C++ name (``abi.mangle.derived_type_name``), so the comparison goes
        through the same authority — a libc-tag-named type is registered
        escaped and would otherwise be missed.
        """
        from src.abi.mangle import derived_type_name
        cpp_name = derived_type_name(name)
        for file_defs in (self._ctx.struct_defs or {}).values():
            for sd in file_defs:
                if sd.name == cpp_name:
                    return True
        return False

    def _type_param_inquiry(self, expr: HirMemberAccess) -> Optional[CppType]:
        """Type of an INTRINSIC object's ``%KIND`` / ``%LEN`` inquiry.

        F2018 7.5.2.2: for an intrinsic-type object the two type parameter
        inquiries are the KIND and LEN inquiries of the object's own type, so
        the answer is an INTEGER of the unit's default integer kind — a
        constant, not a run-time computation (F2018 7.5.2.2 note: a
        type-param-inquiry is a constant expression when its part-ref is).
        An ARRAY object answers for its ELEMENT (``a%kind`` on ``integer :: a(0)``
        is the integer kind, not the array's), which is the one rank question
        the array unwrap below settles.

        ``%KIND`` on CHARACTER is the character kind and ``%LEN`` its length;
        ``%LEN`` on a non-CHARACTER is not an inquiry at all, so it stays
        unresolved — the gate must keep reporting it rather than answer with a
        default (Compiler Invariant 8).
        """
        member = (expr.member or "").lower()
        if member not in ("kind", "len"):
            return None
        t = self._resolve(expr.target)
        if t is None:
            return None
        elem = _descriptor_element_type(t) or t
        while isinstance(elem, CppArrayType) and elem.element_type is not None:
            elem = elem.element_type
        if isinstance(elem, CppStringType):
            if member == "len" and elem.deferred:
                return None
            return CppFundamentalType(F2C_INTEGER_CTOR, self._ctx.int_width)
        if member != "kind":
            return None
        if is_complex_cpp_type(elem):
            return CppFundamentalType(F2C_INTEGER_CTOR, self._ctx.int_width)
        if is_integer_cpp_type(elem) or is_float_cpp_type(elem):
            return CppFundamentalType(F2C_INTEGER_CTOR, self._ctx.int_width)
        return None

    def _member_type(self, expr: HirMemberAccess,
                     actuals: Optional[List[Any]] = None,
                     keyword_pairs: Any = ()
                     ) -> Optional[CppType]:
        sname = self._resolve_struct_name(expr.target)
        if sname is None:
            # Not a derived-type object: ``%KIND`` / ``%LEN`` on an
            # INTRINSIC-type object are the two type-parameter inquiries
            # (F2018 7.5.2.2, added in F2008), whose value is the ordinary
            # KIND/LEN inquiry — computed here rather than left to a
            # name-keyed special case, because the inquiry is decided by the
            # TARGET's type, which is exactly what the derived-type path
            # above could not answer.  A derived type reaches the struct
            # branch instead (and a component literally named ``kind`` wins
            # there), so an intrinsic inquiry can never shadow a component.
            return self._type_param_inquiry(expr)
        member = (expr.member or "").lower()
        declared = self._struct_member_types.get(sname, {})
        if member in declared:
            return declared[member]
        # The name is not a data member: it may be a TYPE-BOUND PROCEDURE of
        # the declared type (``o%failed()``), whose declared type is the
        # bound procedure's result type.  Fortran resolves a member access
        # against the type's own declaration, so members and bindings are
        # looked up in the same place — never in a name-keyed side table.
        binding = self._struct_bindings.get(sname, {}).get(member)
        if binding is None:
            return None
        target = (getattr(binding, 'target', '') or '')
        if not target:
            # A GENERIC binding names no single procedure: the reference
            # calls the specific whose dummies are ASSOCIATED with the
            # actuals (F2018 15.5.2.4) — by position for the positional ones
            # and by NAME for the ones written ``dummy=value``, which is why
            # the reference's keyword bindings are part of the question.  They
            # ride on the node itself for the expression spelling
            # (``o%gen(dummy=value)``) and are passed in for the CALL
            # statement's designator, whose actuals live on the call.  The
            # answer is recorded on the node, because the lowering emits the
            # call to it and must not re-decide.
            if not keyword_pairs:
                keyword_pairs = getattr(expr, 'keyword_args', None) or ()
            target = select_generic_target(
                binding, self._struct_bindings.get(sname, {}),
                [self._resolve(a) for a in actuals] if actuals is not None
                else [self._resolve(i) for i in (expr.indices or [])
                      if isinstance(i, HirExpr)],
                self._ctx.callee_signatures, keyword_pairs) or ''
        # The procedure the reference calls is recorded on the node in BOTH
        # cases, not only for a generic: ``bound_target`` is the answer to
        # "which procedure does ``o%b`` reach", and the binding's own target
        # answers it directly.  A consumer that must know the reference IS a
        # call and WHICH procedure it calls — the call-target scan that emits
        # fallback declarations — has no other authority: the member name is
        # all the node carries otherwise, and for a renamed or NOPASS binding
        # it is not the procedure's name at all.
        expr.bound_target = target
        # Whether the reference injects a passed-object argument is the same
        # binding's other half (F2018 R447), and the count of this
        # reference's ABI slots needs it: the lowering reads ``nopass`` from
        # the binding, so a consumer that only has the node must be given the
        # answer rather than assuming the object is always there.
        expr.bound_nopass = bool(getattr(binding, 'nopass', False))
        return self._binding_result_type(target)

    def _binding_result_type(self, target: str) -> Optional[CppType]:
        """Type of a reference to the type-bound procedure named *target*.

        A binding designates the procedure it is bound to, so the type of a
        reference to it is that procedure's result type — read from
        ``callee_signatures``, the same authority ``_call_type`` uses for an
        ordinary call.  A SUBROUTINE result is void, and reports the void
        CppType rather than None: the reference IS resolved, and None would
        tell the H008 gate the opposite.  A reference whose procedure is not
        known (an unresolvable generic binding — see
        ``select_generic_target`` — or a target this conversion has no
        signature for) stays None, so H008 keeps reporting it.
        """
        if not target:
            return None
        sig = (self._ctx.callee_signatures or {}).get(target)
        if sig is None:
            return None
        ret = sig.get('return_type')
        if ret is None or is_void_cpp_type(ret):
            return CppFundamentalType("void", 0)
        return ret

    def _member_slice_type(self, expr: HirSubstringRef) -> Optional[CppType]:
        """Type of a member-chain slice ``o%items(...)``."""
        sname = self._resolve_struct_name(expr.target)
        if sname is None:
            return None
        return (self._struct_member_types.get(sname, {})
                .get((expr.name or "").lower()))

    def _resolve_struct_name(self, target: Optional[HirExpr]) -> Optional[str]:
        """Lowercase struct name a target expression yields (mirrors
        lowering._resolve_struct_name, using the semantic field only).

        ``target`` is Optional: ``HirMemberAccess.target`` / ``HirSubstringRef
        .target`` are optional slots, and a missing one yields no struct name.

        Every branch unwraps a descriptor first (``_descriptor_element_type``):
        the member chain continues inside the object a wrapper holds —
        ``error%stat`` reaches the pointee of a scalar ALLOCATABLE/POINTER
        descriptor, ``ep(1)%elem_val`` the element struct of an array member.
        Without the unwrap the struct name was unanswerable and the whole
        member reference stayed untyped, which the H008 gate then rejected.
        """
        def _struct_of(t: Optional[CppType]) -> Optional[str]:
            t = _descriptor_element_type(t)
            if isinstance(t, CppNamedType):
                return t.name
            if isinstance(t, CppArrayType) and isinstance(t.element_type, CppNamedType):
                return t.element_type.name
            return None

        if isinstance(target, (HirVariable, HirArrayRef)):
            return _struct_of(self._symbol_type(target.name))
        if isinstance(target, HirMemberAccess):
            return _struct_of(self._member_type(target))
        if isinstance(target, HirSubstringRef):
            # ``o%items(1:3)%value`` — the slice resolves to a member of the
            # target's struct; the NEXT member's struct is the element type.
            #
            # A slice with NO member target is not a member chain at all: it
            # is the array SECTION ``a(lo:hi)`` of a plain variable (ast_to_hir
            # gives a 1-D slice one HirSubstringRef shape whether the base is a
            # CHARACTER or an array), and its elements belong to that
            # variable's own type.  Reading it as a member slice asked the
            # struct table for a member NAMED after the variable and found
            # nothing, so ``a(:)%c`` — a whole-section part reference — left
            # the member untyped and the H008 gate rejected the unit
            # (gap_dg_internal_pack_14's ``OutPart(1,:)%ID``).
            if target.target is None and not target.indices:
                return _struct_of(self._symbol_type(target.name))
            return _struct_of(self._member_slice_type(target))
        if isinstance(target, HirFunctionCall):
            # ``eig_params(1)%crit`` — the array element is modeled as a call
            # (Fortran ``name(expr)`` ambiguity).  Its element type carries
            # the struct name.
            return _struct_of(self._symbol_type(target.name))
        return None

    def _resolve(self, expr: Optional[HirExpr]) -> Optional[CppType]:
        """Resolve an already-walked expression's type (may already be set).

        ``expr`` is Optional because most callers pass an optional child slot
        (``HirBinaryOp.left``/``right``, ``HirUnaryOp.operand``, a constructor
        element); the None guard is the long-standing first statement.
        """
        if expr is None:
            return None
        if expr.cpp_type is None:
            expr.cpp_type = self._resolve_expr(expr)
        return expr.cpp_type
