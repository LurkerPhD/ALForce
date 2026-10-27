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

from src.passes.infrastructure import (
    Pass, PassContext, PassResult, flags_for_file)
from src.symbol_table import unit_scope_key
from src.lexer.lexer import is_defined_operator
from src.hir.nodes import (
    HirExpr, HirLiteral, HirVariable, HirArrayRef, HirSubstringRef,
    HirBinaryOp, HirUnaryOp, HirFunctionCall, HirMemberAccess,
    HirImpliedDo, HirArrayConstructor, HirUnit, HirSymbol, HirCall,
    HirStmt, HirDeclaration, HirSelectType, CONSTRUCT_BODY_ATTRS,
)
from src.hir.params import collect_unit_param_decls
from src.hir.bindings import (build_struct_bindings, select_generic_target,
                              build_struct_extends, build_struct_member_types)
from src.hir.call_args import call_actual_dummies, dummy_is_procedure
from src.hir.type_identity import literal_cpp_type, array_value_cpp_type
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
    CppNamedType, CppTemplateType, is_void_cpp_type,
    KIND_PTR_ARRAY, KIND_DESC_ARRAY,
)
from src.abi.names import (F2C_INTEGER_CTOR, F2C_REAL_CTOR,
                           F2C_DOUBLE_CTOR, F2C_REAL_NAME, F2C_LOGICAL_CTOR,
                           complex_ctor_name, default_real_type_name)
from src.type_mapping import (TypeMappingFlags, poly_tag_for_guard_spec,
                              poly_guard_cpp_type)
from src.cpp_ir.cpp_types import is_poly_cpp_type as _is_poly_cpp_type
from src.hir.owning import (descriptor_element_type as _descriptor_element_type,
                            is_scalar_owning_descriptor,
                            selector_entity_type as _selector_entity_type)
from src.cpp_ir.cpp_types import is_integer_cpp_type, is_float_cpp_type, \
    is_complex_cpp_type, is_scalar_descriptor_type, is_logical_cpp_type


def _is_unlimited_polymorphic(t: Optional[CppType]) -> bool:
    """Whether *t* is a ``CLASS(*)`` entity — scalar or array.

    The descriptor that carries the value's DYNAMIC type
    (``type_mapping.unlimited_polymorphic_cpp_type``); an array of one is
    the same descriptor with a shape.  Asked of the TYPE, never of a name or
    a declaration's spelling.
    """
    if isinstance(t, CppArrayType):
        return _is_unlimited_polymorphic(t.element_type)
    return _is_poly_cpp_type(t)


def _is_finite_polymorphic(t: Optional[CppType]) -> bool:
    """Whether *t* is a ``CLASS(t)`` entity — the tag-carrying descriptor.

    Asked of the TYPE for the same reason as ``_is_unlimited_polymorphic``:
    the declaration's polymorphic-ness is what selects this descriptor
    (``type_mapping.class_desc_type_name``), so the type answers the
    question wherever the entity is reached from — a dummy, a variable, a
    component, a SELECT TYPE associate name.
    """
    from src.cpp_ir.cpp_types import CppTemplateType, KIND_CLASS_DESC
    if isinstance(t, CppArrayType):
        return _is_finite_polymorphic(t.element_type)
    return isinstance(t, CppTemplateType) and t.kind == KIND_CLASS_DESC


def _literal_int_from_text(text: str) -> Optional[int]:
    """Integer value of a ``KIND=``/width selector text, else None.

    Accepts ``8``, ``kind=8`` and ``kind = 8`` — the spellings a guard's
    type-spec can carry.  A named kind constant (``wp``) has no value here;
    None makes the guard compare on the category alone.
    """
    import re as _re
    m = _re.search(r'(?:^|[^0-9])(\d+)$', text.strip().replace(' ', ''))
    return int(m.group(1)) if m else None


def _is_numeric_literal(name: str) -> bool:
    """True when *name* is a numeric token modeled as a name (DATA repeat
    counts, complex-part literals, ...), e.g. ``2`` / ``-1`` / ``1.2``."""
    import re as _re
    return bool(_re.match(r'^[+-]?(\d+(\.\d*)?|\.\d+)([eEdD][+-]?\d+)?$',
                          name))


def _literal_int(expr: Optional[HirExpr]) -> Optional[int]:
    """Fold an INTEGER literal (possibly negated) to its value, else None."""
    if isinstance(expr, HirUnaryOp) and expr.op in ("-", "+"):
        v = _literal_int(expr.operand)
        if v is None:
            return None
        return -v if expr.op == "-" else v
    if isinstance(expr, HirLiteral) and (expr.lit_type or "").upper() == "INTEGER":
        try:
            return int(expr.value)
        except (TypeError, ValueError):
            return None
    return None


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


def _array_container_element(t: Optional[CppType]) -> Optional[CppType]:
    """Element of a RANK-ERASED array container, or None when *t* is not one.

    ``f2c::ptr_array<T>`` (a POINTER/ALLOCATABLE array) and the native-
    descriptor mirror (``KIND_DESC_ARRAY``) state their ELEMENT, because the
    shape exists only at run time.  For the purpose of "is this operand an
    array?" they are exactly as much arrays as a ``CppArrayType`` — F2018
    10.1.5 makes an operation elemental when ANY operand is an array — so the
    typing of a whole-array expression asks this before promoting, which
    otherwise compared the CONTAINER against a numeric kind and answered
    nothing (H008; measured on gap_dg_pointer_array_component_1).
    """
    from src.cpp_ir.cpp_types import CppTemplateType
    if not isinstance(t, CppTemplateType):
        return None
    if t.kind not in (KIND_PTR_ARRAY, KIND_DESC_ARRAY):
        return None
    return t.element_type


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
                          "iface_return_types",
                          # ``_member_proc_type`` asks it to tell a KNOWN
                          # interface that records no result type (a
                          # subroutine) from an unknown one — the record
                          # SymbolCollectorPass publishes.
                          "iface_param_types",
                          "module_rename_map",
                          # ``_call_type`` resolves a USE-renamed alias's
                          # result to the DEFINING module's record, and
                          # ``module_rename_owner`` is the alias→module key
                          # that lookup needs.  Read only.
                          "module_rename_owner",
                          # ``_call_type`` answers an array-valued function's
                          # reference with the DEFINING side's result layout,
                          # which ArrayResultPass's record (pass 21, before
                          # this one at 28).  A READ — this pass does not write
                          # the field — so it belongs in ``requires``; listing it
                          # in ``produces`` would claim a write that never
                          # happens (AGENTS.md pass metadata: produces means
                          # written).
                          "array_result_shapes",
                          # The SET half of the same record: which functions
                          # return an array.  ``_note_part_ref_of_array`` asks
                          # it whether a call's result is an ARRAY base, so
                          # ``f(...)%c`` is typed as a part reference over an
                          # array (F2018 9.7.2) rather than a member lookup on
                          # a value.
                          "array_result_functions",
                          # A ``TYPE(name)`` reference resolves to the struct
                          # its spelling is EMITTED under, and in a file that
                          # declares the same type name in several scoping
                          # units that is the unit's own renamed definition
                          # (F2018 19.1), not the surviving one.  TypeDeclPass
                          # publishes the map; this pass only reads it, so it
                          # belongs in ``requires``.
                          "local_type_renames", "module_rename_owner",
                          "module_scope_keys"}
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
        # The SESSION-wide width pair, as this pass's fallback.  A unit's own
        # width is resolved in ``enter_unit`` from its compile line
        # (``flags_for_file``); this is what applies before any unit is
        # entered — and what ``enter_unit`` restores on the way out.
        self._base_flags = TypeMappingFlags(
            int_width=ctx.int_width,
            real_width=ctx.real_width,
            # A consumer that asks this pass for ONE type answer (the generic
            # dispatch matcher, the operator-overload matcher) may carry only
            # the fields the rule reads; an absent compiler is the mapping
            # layer's own default, never a second opinion.
            compiler=getattr(ctx, 'fortran_compiler', 'gfortran'))
        self._flags = self._base_flags
        self._struct_member_types = self._build_struct_member_types(ctx)
        self._struct_bindings = self._build_struct_bindings(ctx)
        # The EXTENDS(x) record, read from the same declarations the member
        # table is read from: a child object contains the parent component
        # (F2018 7.5.1), so an inherited member is found by following this.
        self._struct_extends = self._build_struct_extends(ctx)
        self._unit_params = collect_unit_param_decls(ctx.hir_units)
        self._unresolved = 0
        # Active ac-implied-do bindings (name, type), innermost last — the
        # construct scope ``_walk`` maintains while it descends.
        self._ido_bindings: List[Tuple[str, CppType]] = []
        #: ``SELECT TYPE`` branch bindings: the associate name denotes
        #: the GUARD's type inside its branch (F2018 11.1.3).  Pushed
        #: only for a DYNAMIC branch (one whose guard only the run-time
        #: tag answers) — a statically-decided branch already types its
        #: references from the selector's declared type.
        self._select_bindings: List[Tuple[str, CppType]] = []
        #: Associate names whose STATIC branch lowering binds to the
        #: SELECTOR'S OWN OBJECT rather than to a guard-typed view: the C++
        #: alias is ``auto& name = <selector expression>``, so when that
        #: object is a scalar descriptor every member reference is a
        #: ``->`` reach (``_note_descriptor_reach`` reads this).  A DYNAMIC
        #: select type does not use this list: its branch lowering declares
        #: the guard-typed view instead (``stmt_hir._dynamic_branch_bind``),
        #: which is why the entry is only pushed when no branch is dynamic.
        self._select_static_objects: List[Tuple[str, bool]] = []
        #: The associate names whose C++ object is a POLYMORPHIC DESCRIPTOR.
        #: A SELECT TYPE over a polymorphic selector declares its designator
        #: as an alias of the descriptor itself, so a member reference through
        #: it reaches the OBJECT through the descriptor's first word — the
        #: fact ``_note_descriptor_reach`` records for a variable that has a
        #: symbol (this designator has none).
        self._select_descriptor_binds: List[str] = []
        #: How many enclosing branches have RE-BOUND an associate name to the
        #: GUARD's type (a dynamic branch declares a typed view over the
        #: value, so the name is then a value, not the descriptor).
        self._dynamic_bind_depth: Dict[str, int] = {}
        #: The same names' DECLARED objects (the storage the construction
        #: declared): a ``scalar_ptr``/``ptr_array`` selector's associate
        #: name holds the container, while ``_select_bindings`` states what
        #: it denotes.  Both are needed by the member-reference questions
        #: (``_note_descriptor_reach``, ``_note_part_ref_of_array``).
        self._select_declared: List[Tuple[str, CppType]] = []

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
        # ── The DEFAULT KIND is the FILE's, not the session's ──
        # A bare ``INTEGER`` / ``REAL`` / ``LOGICAL`` (and therefore a literal
        # constant's type, an implicit type, and every default-kind result
        # this pass answers) takes the width of the compilation that builds
        # THIS unit.  When a corpus states its flags per file — the protocol
        # IS a compile-database superset, and ``--compile-commands`` is how
        # that reaches the pipeline — two sources of one conversion can
        # disagree: ``-fdefault-integer-8`` makes ``KIND(0)`` 8 in
        # ``int_i8.f90`` while ``int_i4.f90`` beside it stays 4.
        #
        # Reading ``ctx.int_width`` here answered the SESSION default for
        # both, so the per-file flag reached declarations (``ast_to_hir``
        # already asks ``flags_for_file``) but not one expression:
        # ``integer :: i`` became ``f2c_i8`` while ``kind(0)`` beside it
        # folded to 4 (measured: gap_compile_commands_per_file printed
        # int_i8=4 against the reference's 8).
        #
        # ``flags_for_file`` is the ONE resolver of a file's effective flags
        # (it fills anything the compile line did not state from the same
        # session defaults used above), so with no per-file entry — every
        # harness configuration, which passes no ``--compile-commands`` —
        # this assignment is a no-op and the baseline stands.
        #
        # ``file_flags`` is asked through ``getattr`` for the same reason
        # ``global_symbols`` is below: a consumer that asks this pass for ONE
        # type answer may carry a partial context (the generic / defined-
        # operator matchers' unit fixtures are a bare namespace), and an
        # absent per-file table means the same thing an empty one does —
        # nothing stated, the session default applies.
        if getattr(self._ctx, 'file_flags', None):
            _file_flags = flags_for_file(self._ctx, hu.file_id or "")
            self._flags = dataclasses.replace(
                self._base_flags,
                int_width=_file_flags.int_width,
                real_width=_file_flags.real_width)
        else:
            self._flags = self._base_flags
        # A consumer that asks this pass for ONE type answer may carry a
        # partial context whose ``global_symbols`` is a plain name→symbol
        # mapping rather than the pipeline's scoped table (the generic /
        # defined-operator matchers' unit fixtures are exactly that).  The
        # per-unit scoping call is meaningful only for the real table; a
        # flat mapping already answers a name without it — so the absence
        # of the scoping protocol is not an error here.
        syms = self._ctx.global_symbols
        if hasattr(syms, 'set_current_unit'):
            syms.set_current_unit(
                hu.name.lower(), host_key=host_key, file_id=hu.file_id or "")

    def leave_unit(self) -> None:
        """Undo ``enter_unit`` — no unit is current again."""
        # The unit's own widths go with its scope: a caller that asks for one
        # type answer after this (the matchers do) must get the session
        # fallback, not whichever file was entered last.
        self._flags = self._base_flags
        syms = self._ctx.global_symbols
        if hasattr(syms, 'set_current_unit'):
            syms.set_current_unit(None)

    def resolve(self, expr: Optional[HirExpr]) -> Optional[CppType]:
        """The semantic type of *expr* — THE rule, memoized on the node.

        A node already asked about is answered from its ``cpp_type``, so a
        caller may ask about overlapping expressions (an operand, then its
        parent) without resolving the shared subtree twice.
        """
        return self._resolve(expr)

    def array_expr_type(self, expr: Optional[HirExpr]) -> Optional[CppType]:
        """*expr*'s type AS AN ARRAY, when it denotes one — else None.

        ``resolve`` answers a reference's ELEMENT type when the reference may
        select one element, which is the right answer for ``a(i)`` but not for
        a SECTION: F2018 9.5.3.2 makes ``a(lo:hi)`` an ARRAY of its own, and a
        generic / defined-operator match compares the RANK as well as the
        element (``cpp_type_identity``).  Answered from the same two facts
        ``_array_expr_rank`` and the base symbol supply — never re-derived —
        so a section's identity here cannot disagree with the rank the
        ARRAY_TRANSFORM rules compute from the same helper.
        """
        rank = self._array_expr_rank(expr)
        if not rank:
            return None
        if isinstance(expr, HirArrayRef):
            # A SECTION (rank > 0 with a ranged subscript): its element is the
            # BASE array's element, the symbol table's answer.
            base = self._symbol_type(expr.name) if expr.name else None
            elem = base.element_type if isinstance(base, CppArrayType) else None
            if elem is None:
                return None
            return CppArrayType(element_type=elem,
                                extents=["1"] * rank, lower_bounds=["1"] * rank)
        t = self._resolve(expr)
        if isinstance(t, CppArrayType):
            return t
        # A POINTER/ALLOCATABLE array's symbol carries the OWNING CONTAINER
        # (``f2c::ptr_array<T>``), which is not a ``CppArrayType`` — so the
        # rank the caller just proved array-ness with would be thrown away
        # here, and a consumer that needs the array's type got None.  The
        # CONTAINER states both facts this answer is made of: its element
        # (``element_type``) and its declared rank (``rank``), read exactly
        # as ``_array_expr_rank`` reads them so the two cannot disagree.
        #
        # Read from the SYMBOL, not from ``_resolve``: a reference to a
        # pointer denotes its TARGET, so ``_resolve`` answers the element
        # (measured: ``type(t), pointer :: p(:)`` resolved to a bare ``t``).
        # ``_array_expr_rank`` reads the symbol for the same reason, and the
        # two must agree about which authority describes the container.
        _sym = (self._symbol(expr.name.lower())
                if isinstance(expr, HirVariable) and expr.name else None)
        _ct = getattr(_sym, 'cpp_type', None) if _sym is not None else None
        if isinstance(_ct, CppTemplateType) \
                and getattr(_ct, 'kind', '') == KIND_PTR_ARRAY:
            _r = int(getattr(_ct, 'rank', 0) or 0) or rank
            if _ct.element_type is not None and _r > 0:
                return CppArrayType(element_type=_ct.element_type,
                                    extents=["0"] * _r,
                                    lower_bounds=["1"] * _r)
        return None

    # ── Struct member type index ─────────────────────────────────

    @staticmethod
    def _build_struct_member_types(ctx: PassContext) -> Dict[str, Dict[str, CppType]]:
        """``{struct_name: {member_name: CppType}}`` from ctx.struct_defs
        (converted modules) and ctx.external_struct_defs (native modules).

        Delegated to ``hir.bindings.build_struct_member_types``, which is
        where both consumers of this table read it from: this pass types
        member references with it, and ``lowering.decl_hir`` renders a
        declaration's component-chain extent with it.  A fold here would be a
        second answer waiting to drift (and a lowering import of a pass).
        """
        return build_struct_member_types(ctx)

    @staticmethod
    def _build_struct_extends(ctx: PassContext) -> Dict[str, str]:
        """``{struct_name: parent_struct_name}`` for every EXTENDS type.

        Delegated to ``hir.bindings.build_struct_extends``: the generic
        matchers that decide whether an actual's type extends a polymorphic
        dummy read the same chain, and a second fold here would be a second
        answer waiting to drift.
        """
        return build_struct_extends(ctx)

    def _extends_chain(self, sname: str) -> List[str]:
        """Parent struct names of *sname*, nearest first (empty when none)."""
        chain: List[str] = []
        seen = {sname.lower()}
        cur = (self._struct_extends or {}).get(sname.lower(), '')
        while cur and cur not in seen:
            chain.append(cur)
            seen.add(cur)
            cur = (self._struct_extends or {}).get(cur, '')
        return chain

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
        # ONE unit, its own facts.  The names *hu* passes at a procedure
        # dummy are *hu*'s, and the set of names *hu* declares is *hu*'s —
        # so both products of the correction are retracted from *hu*'s
        # scope alone.  Applying them to the CONTAINS children too dropped
        # a child's own ``PROCEDURE(iface), POINTER :: f`` dummy out of the
        # child's scope whenever the parent also passed a procedure named
        # ``f`` (measured: gap_dg_proc_ptr_comp_24, where the child's body
        # then took the address of a procedure that does not exist).
        # ``_resolve_unit`` recurses into each child, and the child's own
        # call gets its own answer there.
        bucket = (self._ctx.implicit_types or {}).get(
            (hu.file_id or "", (hu.name or "").lower())) or {}
        gs.set_current_unit(hu.name.lower(), file_id=hu.file_id or "")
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

    def _walk(self, node: object) -> None:
        """Recursively resolve every HirExpr in a statement tree."""
        if isinstance(node, HirSelectType):
            self._walk_select_type(node)
            return
        # An ac-implied-do BINDS its do-variable (F2018 19.4(6): the variable
        # has the scope of the construct), and that binding is pushed BEFORE
        # the node itself is typed — the constructor's element type is the
        # body's type, which is asked while this binding is in effect.
        #
        # The binding's type is the do-variable's DECLARED type (F2018
        # 19.4(6) makes the name denote the construct's variable; R770's
        # constructor takes its element type from the ac-value, i.e. from
        # this variable's own type).  It is NOT the start bound's type: the
        # bounds of an implied-do are ordinary integer expressions of any
        # kind, so ``(/ (i, i = l4, u8, step4) /)`` with ``integer(8) :: i``
        # is an integer(8) constructor even though ``l4`` is default kind
        # (measured: gap_dg_array_constructor_12, whose container was typed
        # f2c_i4 while the lambda parameter -- lowered from the symbol
        # table -- was f2c_i8).  An undeclared do-variable falls back to the
        # implicit-integer default kind, which is what its implicit type is.
        _ido_var = None
        if isinstance(node, HirImpliedDo):
            _ido_var = (node.var or "").lower() or None
            if _ido_var:
                _t: CppType = self._symbol_type(_ido_var) \
                    or CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
                if not is_integer_cpp_type(_t):
                    _t = CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
                self._ido_bindings.append((_ido_var, _t))
        try:
            if isinstance(node, HirCall):
                self._resolve_designator(node)
            if isinstance(node, HirDeclaration):
                self._resolve_associate_temp(node)
            if isinstance(node, HirExpr):
                # The part-reference flag is decided BEFORE the node is
                # typed: it changes what the node DENOTES (an array of the
                # component, not one component), so typing first gave the
                # expression the scalar component type and every consumer the
                # wrong answer — a vector subscript is recognised by its
                # INDEX being array-valued (gap_dg_derived_comp_array_ref_1's
                # ``used(outputs%signal_number)``).
                self._note_part_ref_of_array(node)
                if node.cpp_type is None:
                    node.cpp_type = self._resolve_expr(node)
                    if node.cpp_type is None:
                        self._unresolved += 1
                self._note_descriptor_reach(node)
                # The member's DECLARED type (the object the struct holds)
                # beside its VALUE type (`cpp_type`, which unwraps a scalar
                # POINTER/ALLOCATABLE to its pointee).  A consumer that must
                # classify the OBJECT crossing an ABI slot reads this one:
                # `u%model` denotes the pointee as a value, but what the
                # callee is associated with is the descriptor.
                if isinstance(node, HirMemberAccess):
                    _decl_t = self._member_type(node)
                    if _decl_t is not None:
                        node.declared_cpp_type = _decl_t
                # Nested expression children are walked below regardless.
            for fname in _cached_fields(type(node)):
                val = getattr(node, fname)
                if isinstance(val, list):
                    for v in val:
                        if _cached_fields(type(v)):
                            self._walk(v)
                elif _cached_fields(type(val)):
                    self._walk(val)
        finally:
            if _ido_var:
                self._ido_bindings.pop()

    def _walk_select_type(self, node: HirSelectType) -> None:
        """Resolve a SELECT TYPE construct, branch by branch.

        The guards are decided FIRST (they need only the selector's type),
        and a DYNAMIC branch's body is walked under a binding that gives the
        associate name the GUARD's type — F2018 11.1.3: "within the selected
        block the associate name has the declared type of the guard".  That
        is what lets ``x + 1`` inside ``type is (integer)`` be typed at all;
        the lowering states the same fact as a C++ shadowing declaration
        (``stmt_hir._dynamic_branch_bind``), and the two read one authority
        (the branch's ``guard_cpp_type``).

        A nested SELECT TYPE re-binds the name for its own branches; pushing
        and popping around each body is what keeps the scopes apart.
        """
        sel = node.selector
        if sel is not None:
            self._walk(sel)
        self._resolve_select_type_guards(node)
        # The name the branch bodies' references lower to: the synthetic
        # designator the associate name is bound to when the bridge minted
        # one, else the selector's own name.
        sel_name = (node.bind_name or
                    (sel.name.lower()
                     if isinstance(sel, HirVariable) and sel.name else ""))
        sel_type = getattr(sel, 'cpp_type', None) if sel is not None else None
        sel_type = self._selector_value_type(sel, sel_type)
        _desc_bind = bool(node.bind_name) and _is_finite_polymorphic(
            self._selector_declared_type(node))
        # The selector's DECLARED object, beside its VALUE type.  The
        # designator the bridge mints holds the selector's object — a
        # ``f2c::scalar_ptr<T>`` for a POINTER/ALLOCATABLE, an
        # ``f2c::ptr_array<T>`` for a pointer array — while ``sel_type`` is
        # what the name DENOTES.  A member reference through the associate
        # name needs the first answer as well: reaching a component of the
        # pointee is ``name->comp``, and a component of a pointer array's
        # elements is a whole-array part reference.  Both questions are
        # already stated for a parsed node on the node itself; this stack is
        # what lets them be answered for the minted name, which has no
        # symbol of its own.
        sel_decl = (getattr(self._symbol_for(sel), 'cpp_type', None)
                    if isinstance(sel, HirVariable) else None)
        if node.bind_name:
            # The designator holds the SELECTOR's value, so outside a guarded
            # block a reference to the associate name has the selector's
            # type.  Inside a branch the guard's binding below is pushed
            # later and therefore wins (the stack is searched innermost
            # first).
            if sel_type is not None:
                self._select_bindings.append((node.bind_name, sel_type))
        # The OBJECT the static-path alias stands for.  ``sel_type`` above is
        # the selector's VALUE type (a scalar descriptor contributes its
        # pointee), but the C++ alias binds the selector EXPRESSION itself,
        # so a member reference must be told which object it is looking at.
        _static_object = bool(
            node.bind_name
            and not any(br.dynamic for br in node.branches)
            and is_scalar_descriptor_type(self._declared_object_type(sel)))
        if node.bind_name:
            self._select_static_objects.append((node.bind_name, _static_object))
            if _desc_bind:
                self._select_descriptor_binds.append(node.bind_name)
            if sel_decl is not None:
                self._select_declared.append((node.bind_name, sel_decl))
        try:
            self._walk_select_branches(node, sel_name, sel_type)
        finally:
            if node.bind_name:
                if _desc_bind:
                    self._select_descriptor_binds.pop()
                self._select_bindings.pop()
                self._select_static_objects.pop()
                if sel_decl is not None:
                    self._select_declared.pop()

    def _selector_value_type(self, sel: Any,
                             value_type: Optional[CppType]
                             ) -> Optional[CppType]:
        """The type a SELECT TYPE associate name takes from its selector.

        An ARRAY selector keeps its rank: ``_note_part_ref_of_array`` decides
        whether ``x%c`` denotes an array of the component (F2018 9.7.2) from
        the base's type, so answering the ELEMENT made a pointer array's
        associate name look scalar and ``arg%i`` was lowered as a member of
        the container (measured: gap_dg_pointer_array_8, "'f2c::ptr_array
        <mytype>' has no member named 'i'").

        A POINTER/ALLOCATABLE array's rank lives in its rank-erasing
        container (``f2c::ptr_array<T>`` / ``f2c::fortran_array<T, N>``) and
        its VALUE type is the element, so the array-ness is read from the
        DECLARED object and restated as the open array every rank-erased
        value is stated as.
        """
        declared = self._declared_object_type(sel)
        if isinstance(declared, CppTemplateType) \
                and declared.kind in (KIND_PTR_ARRAY, KIND_DESC_ARRAY) \
                and declared.element_type is not None:
            return CppArrayType(element_type=declared.element_type,
                                extents=[':'])
        return value_type

    def _declared_object_type(self, expr: Any) -> Optional[CppType]:
        """The DECLARED type of the object *expr* denotes (not its value).

        A scalar POINTER/ALLOCATABLE name denotes its pointee as a VALUE
        (``_symbol_type`` says so) while the object the program holds is the
        descriptor.  A SELECT TYPE alias binds the OBJECT, so this is the
        answer its member references need.  Sources: the symbol table for a
        name, the struct member table for a component — the same authorities
        ``_symbol`` and ``_member_type`` read.
        """
        if isinstance(expr, HirVariable) and expr.name:
            sym = self._symbol(expr.name.lower())
            return getattr(sym, 'cpp_type', None) if sym is not None else None
        if isinstance(expr, HirMemberAccess):
            return self._member_type(expr)
        if isinstance(expr, HirArrayRef) and expr.name:
            sym = self._symbol(expr.name.lower())
            return getattr(sym, 'cpp_type', None) if sym is not None else None
        return None

    def _walk_select_branches(self, node: HirSelectType, sel_name: str,
                              sel_type: Optional[CppType]) -> None:
        """Walk every branch body under its own guard binding."""

        def _walk_body(body: Any) -> None:
            for stmt in body or []:
                if _cached_fields(type(stmt)):
                    self._walk(stmt)

        for br in node.branches:
            gt = br.guard_cpp_type if br.dynamic else None
            if br.kind == "rank":
                # F2018 11.1.10: in a SELECT RANK case the associate name
                # takes the RANK OF ITS CASE, not the selector's.  ``RANK(0)``
                # makes it a SCALAR; ``RANK(n)`` makes it an array of n
                # dimensions.  The type is otherwise the selector's, so the
                # binding restates its ELEMENT type at the case's rank.
                #
                # Both halves matter and neither is derivable downstream:
                # the body's member references read the associate name's
                # type to decide whether ``x%c`` is a whole-array part
                # reference (F2018 9.7.2) or an ordinary member access.
                # Left unbound, the name kept the selector's rank-erased
                # ARRAY type, so ``self%component_`` in a ``RANK(0)`` case
                # was emitted as ``f2c::part_ref(<a SCALAR struct>, ...)``
                # and the view's own ``flat_elem`` machinery was instantiated
                # over the struct (measured: gap_dg_finalize_51's
                # ``rank 0 value =`` — "'struct finalizable_t' has no member
                # named 'flat_elem'", and the same shape stops
                # gap_dg_select_rank_1).
                _elem = sel_type
                if isinstance(sel_type, CppArrayType):
                    _elem = sel_type.element_type
                if _elem is None:
                    _walk_body(br.body)
                    continue
                if br.rank is None or int(br.rank) == 0:
                    # ``RANK(0)`` (and ``RANK(*)``, whose guard the
                    # declaration already decided) — one element.
                    _gt = _elem
                else:
                    _gt = CppArrayType(
                        element_type=_elem,
                        extents=[':'] * int(br.rank),
                        is_assumed_shape=True)
                if not sel_name:
                    _walk_body(br.body)
                    continue
                self._select_bindings.append((sel_name, _gt))
                self._dynamic_bind_depth[sel_name] = \
                    self._dynamic_bind_depth.get(sel_name, 0) + 1
                try:
                    _walk_body(br.body)
                finally:
                    self._dynamic_bind_depth[sel_name] -= 1
                    self._select_bindings.pop()
                continue
            if (gt is None and br.decided is None
                    and br.kind in ("type_is", "class_is") and br.spec):
                # F2018 11.1.3: within a selected block the associate name
                # has the DECLARED type of the guard.  That is a fact about
                # the BODY and does not depend on whether this build can
                # decide which branch runs: the guard wrote the type, so the
                # body is typed from it even when the choice needs the
                # dynamic type (a guard naming a DESCENDANT of a selector
                # that is not unlimited polymorphic).  Leaving the body
                # unbound made every member reference through the associate
                # name resolve against the SELECTOR's declared type, which
                # has no such component -> H008 (measured:
                # gap_dg_select_type_4, gap_dg_dtio_7,
                # gap_dg_allocate_alloc_opt_10, gap_dg_move_alloc_6).
                # Only an UNDECIDED guard is affected: a decided one already
                # agrees with the declared type, and a decided-FALSE branch
                # is unreachable, so its body keeps the older typing.
                gt = poly_guard_cpp_type(br.spec, self._flags.int_width,
                                         self._flags.real_width)
            if gt is None or not sel_name:
                _walk_body(br.body)
                continue
            if isinstance(sel_type, CppArrayType):
                # An array selector: the associate name keeps the SELECTOR's
                # shape and takes the guard's ELEMENT type.
                gt = CppArrayType(
                    element_type=gt,
                    extents=list(sel_type.extents),
                    lower_bounds=list(sel_type.lower_bounds),
                    is_assumed_shape=sel_type.is_assumed_shape,
                    is_assumed_size=sel_type.is_assumed_size,
                    owning_descriptor=sel_type.owning_descriptor)
            self._select_bindings.append((sel_name, gt))
            self._dynamic_bind_depth[sel_name] = \
                self._dynamic_bind_depth.get(sel_name, 0) + 1
            try:
                _walk_body(br.body)
            finally:
                self._dynamic_bind_depth[sel_name] -= 1
                self._select_bindings.pop()
        _walk_body(node.default_body)

    def _implied_do_binding(self, name: str) -> Optional[CppType]:
        """The construct-bound type of *name*, innermost implied-do first.

        F2018 19.4(6): an ac-implied-do's do-variable has the scope of the
        construct, so a reference to it inside the body denotes that binding
        — never a program-unit symbol of the same spelling.  The stack is the
        construct nesting, so an inner implied-do reusing the name shadows
        the outer one.
        """
        for bound, cpp_type in reversed(self._ido_bindings):
            if bound == name:
                return cpp_type
        return None

    # ── SELECT TYPE / SELECT RANK guards ─────────────────────────────
    #
    # A guard on the DYNAMIC type (``type is (real_node_type)`` where the
    # declared type is ``class(node_type)``) needs the run-time type tag,
    # which this build does not carry; a guard the DECLARED type already
    # answers (F2018 11.1.3: the associate name's declared type is the
    # guard's inside the branch) is decided here, once, so the lowering
    # emits a constant branch and never re-derives the type question.

    _INTRINSIC_SPECS = {
        "integer": "integer", "real": "real", "doubleprecision": "real",
        "double": "real", "complex": "complex", "logical": "logical",
        "character": "character", "byte": "integer",
    }

    def _selector_declared_type(self, st: HirSelectType) -> Optional[CppType]:
        """The SELECTOR's DECLARED type, descriptor included.

        A guard is a question about the selector's declared type and its
        run-time dynamic type (F2018 11.1.3.3), so it must read the ENTITY'S
        type, not the VALUE the reference denotes.  For a scalar
        POINTER/ALLOCATABLE those differ on purpose: ``_symbol_type``
        answers the pointee (a reference to it denotes the object), while
        the descriptor is what carries the entity's own declared and
        dynamic type.  A polymorphic selector is therefore typed from the
        DECLARATION here — the one place a descriptor's element is the wrong
        answer.
        """
        return _selector_entity_type(
            st.selector, lambda n: self._symbol(n))

    def _resolve_select_type_guards(self, st: HirSelectType) -> None:
        sel_type = self._selector_declared_type(st)
        declared = self._guard_declared_class(sel_type)

        rank = self._selector_declared_rank(st)
        # A selector whose entity is POLYMORPHIC carries its dynamic type in
        # its descriptor (``runtime/f2c_class_desc.h``): ``class(*)`` has no
        # declared type at all, so every guard is a run-time question, and a
        # ``class(t)`` entity's declared type ``t`` is only the ANCESTOR
        # bound — a ``type is (child)`` guard on it is answered from the same
        # tag (F2018 11.1.3.3).  Both are asked of the TYPE, so a
        # ``class(t)`` dummy, variable, component and associate name answer
        # alike.
        dynamic_ok = (_is_unlimited_polymorphic(sel_type)
                      or _is_finite_polymorphic(sel_type))
        for br in st.branches:
            br.decided = None
            br.undecidable = ""
            br.dynamic = False
            br.tag_expr = ""
            br.tag_kind = 0
            br.guard_cpp_type = None
            if br.kind == "rank":
                if br.rank is None:
                    br.decided = True
                elif rank is None:
                    br.undecidable = (
                        "the selector's declared rank is not known, so "
                        f"RANK({br.rank}) needs the dynamic rank")
                else:
                    br.decided = (rank == br.rank)
                continue
            spec = self._guard_spec_class(br.spec)
            if spec is None:
                br.undecidable = (
                    f"unrecognised type-spec '{br.spec}' in a "
                    f"{br.kind.replace('_', ' ').upper()} guard")
                continue
            if declared is None:
                if dynamic_ok:
                    br.dynamic = True
                    _rspec = self._resolved_guard_spec(br.spec)
                    parsed = poly_tag_for_guard_spec(
                        _rspec, self._flags.int_width, self._flags.real_width)
                    br.guard_cpp_type = poly_guard_cpp_type(
                        _rspec, self._flags.int_width, self._flags.real_width)
                    if parsed is not None and br.guard_cpp_type is not None:
                        br.tag_expr, br.tag_kind = parsed
                        continue
                    br.dynamic = False
                br.undecidable = (
                    "the selector's declared type does not determine its "
                    "dynamic type (CLASS(*) or an untyped selector)")
                continue
            if spec[0] == "intrinsic":
                br.decided = self._intrinsic_guard_matches(declared, spec)
                continue
            if declared[0] != "derived":
                # A derived-type guard on an intrinsic selector can never
                # match (the dynamic type is an extension of the declared
                # one, and an intrinsic type extends nothing).
                br.decided = False
                continue
            same = (declared[1] == spec[1])
            spec_is_ancestor = spec[1] in self._extends_chain(declared[1])
            declared_is_ancestor = declared[1] in self._extends_chain(spec[1])
            if same:
                # The declared type IS the guard's.  ``CLASS IS`` matches it
                # and every extension (F2018 11.1.3.3), so it is statically
                # true — but ``TYPE IS`` requires the EXACT type, and a
                # polymorphic entity's dynamic type may be an extension, so
                # only the tag can answer that one.
                if dynamic_ok and br.kind == "type_is":
                    br.dynamic = True
                    _rspec = self._resolved_guard_spec(br.spec)
                    parsed = poly_tag_for_guard_spec(
                        _rspec, self._flags.int_width, self._flags.real_width)
                    br.guard_cpp_type = poly_guard_cpp_type(
                        _rspec, self._flags.int_width, self._flags.real_width)
                    if parsed is not None and br.guard_cpp_type is not None:
                        br.tag_expr, br.tag_kind = parsed
                        continue
                    br.dynamic = False
                br.decided = True
            elif declared_is_ancestor:
                # The declared type is an ANCESTOR of the guard: the dynamic
                # type could be the guard's type or any type below it.  Only
                # the run-time tag can answer this — and a polymorphic
                # selector's descriptor carries it.
                if dynamic_ok:
                    br.dynamic = True
                    _rspec = self._resolved_guard_spec(br.spec)
                    parsed = poly_tag_for_guard_spec(
                        _rspec, self._flags.int_width, self._flags.real_width)
                    br.guard_cpp_type = poly_guard_cpp_type(
                        _rspec, self._flags.int_width, self._flags.real_width)
                    if parsed is not None and br.guard_cpp_type is not None:
                        br.tag_expr, br.tag_kind = parsed
                        continue
                    br.dynamic = False
                br.undecidable = (
                    f"the selector's declared type '{declared[1]}' does not "
                    f"determine whether its dynamic type is "
                    f"'{spec[1]}' (a descendant); this build carries no "
                    f"run-time type tag")
            elif spec_is_ancestor:
                # ``type is`` requires the EXACT type, and the dynamic type
                # is the declared one or a descendant — never the ancestor.
                # ``class is`` DOES match an ancestor (F2018 11.1.3.3).
                br.decided = (br.kind == "class_is")
            else:
                # Unrelated types: the dynamic type extends the declared
                # type, so it can never become an unrelated one.
                br.decided = False

    def _resolved_guard_spec(self, spec: str) -> str:
        """A guard's type-spec with its USE-rename alias resolved.

        ``type is (Alias)`` names the same entity as ``type is (Original)``
        (F2018 11.2.2), so the TOKEN and the C++ type the branch binds must
        spell the DECLARED name — the one the type table and the emitted
        struct use.  ``_guard_spec_class`` already resolves it for the static
        comparison; the dynamic path reads the same table through this, so a
        renamed guard cannot dispatch against a token nobody spells.
        """
        text = (spec or "").strip()
        base = text.split("(", 1)[0].strip()
        if not base or base in self._INTRINSIC_SPECS or base in ("class",
                                                                 "type"):
            return text
        rkey = (getattr(self, '_current_key', ("", ""))[0], self._current_unit)
        resolved = (self._ctx.module_rename_map or {}).get(rkey, {}).get(base)
        if not resolved or resolved == base:
            return text
        return text.replace(base, resolved, 1)

    def _guard_spec_class(self, spec: str) -> Optional[tuple]:
        """Classify a guard's type-spec text.

        ``("intrinsic", category, width_or_None)`` for an intrinsic type
        (width is the KIND when the spec states one, else None so any kind
        matches — ``character(*)`` ignores length) and ``("derived", name)``
        otherwise.  None for text that is not a type-spec.
        """
        spec = (spec or "").strip().lower()
        if not spec:
            return None
        base = spec.split("(", 1)[0]
        if base in self._INTRINSIC_SPECS:
            category = self._INTRINSIC_SPECS[base]
            if category == "character":
                return ("intrinsic", "character", None)
            width = None
            if "(" in spec:
                width = _literal_int_from_text(
                    spec[spec.index("(") + 1:spec.rindex(")")]) \
                    if ")" in spec else None
            if width is None:
                width = self._default_kind_width(base, category)
            return ("intrinsic", category, width)
        if base in ("class", "type"):
            return None
        # A guard may name its type through a USE-rename alias
        # (``use m, Alias => Original``; ``type is (Alias)``) — the alias is
        # the same entity (F2018 11.2.2), and the type table this guard is
        # compared against is keyed by the DECLARED name.  Resolved through
        # the same per-unit alias table ``_symbol`` reads.
        rkey = (getattr(self, '_current_key', ("", ""))[0], self._current_unit)
        base = (self._ctx.module_rename_map or {}).get(rkey, {}).get(
            base, base).lower()
        return ("derived", base)

    def _default_kind_width(self, base: str, category: str) -> int:
        if category == "complex":
            return self._flags.real_width
        if base in ("doubleprecision", "double"):
            return 8
        if category == "real":
            return self._flags.real_width
        return self._flags.int_width

    def _intrinsic_guard_matches(self, declared: tuple,
                                 spec: tuple) -> bool:
        if declared[0] != "intrinsic" or declared[1] != spec[1]:
            return False
        if spec[2] is None:
            return True
        return declared[2] == spec[2]

    def _guard_declared_class(self, t: Optional[CppType]) -> Optional[tuple]:
        """The declared type as ``(kind, name[, width])``, or None."""
        t = _descriptor_element_type(t)
        if isinstance(t, CppArrayType):
            return self._guard_declared_class(t.element_type)
        if isinstance(t, CppNamedType):
            return ("derived", t.name.lower())
        if isinstance(t, CppStringType):
            return ("intrinsic", "character", None)
        if isinstance(t, CppFundamentalType):
            if is_integer_cpp_type(t):
                return ("intrinsic", "integer", t.size)
            if is_logical_cpp_type(t):
                return ("intrinsic", "logical", t.size)
            if is_complex_cpp_type(t):
                return ("intrinsic", "complex", t.size)
            if is_float_cpp_type(t):
                return ("intrinsic", "real", t.size)
        return None

    @staticmethod
    def _declared_array_rank(t: Optional[CppType]) -> Optional[int]:
        t = _descriptor_element_type(t)
        if isinstance(t, CppArrayType):
            if getattr(t, 'is_assumed_rank', False):
                # ``x(..)`` states no rank (F2018 R825): answering "1" for
                # the empty extent list would decide every RANK(n) guard of
                # an assumed-rank selector at translation time.
                return None
            return len(t.extents) if t.extents else 1
        return None

    def _selector_declared_rank(self, st: HirSelectType) -> Optional[int]:
        """The DECLARED rank of a SELECT RANK selector, or ``None``.

        The resolved type answers it for a plain array, but NOT for a
        POINTER/ALLOCATABLE array: its rank lives in the CONTAINER the
        declaration wraps it in (``f2c::ptr_array<T>``, which states no
        rank), and the declaration pass CLEARS ``is_array`` precisely so the
        lowering does not re-wrap it.  The rank it was declared with is
        still on the symbol — ``dimensions`` is the declaration's own answer
        to "how many", the same authority ``_note_part_ref_of_array`` falls
        back to for the identical reason.

        Without this fallback an assumed-rank dummy (``integer :: a(..)``,
        which the parser states as one assumed-shape dimension) answered
        ``None`` here, so every ``RANK(n)`` guard was refused as
        undecidable and the unit produced no C++ at all (measured:
        gap_dg_PR100094's ``select rank(that)`` over
        ``integer, pointer, intent(out) :: that(..)``).
        """
        rank = self._declared_array_rank(
            getattr(st.selector, 'cpp_type', None)
            if st.selector is not None else None)
        if rank is not None:
            return rank
        # A rank-erased CONTAINER records the rank it was DECLARED with
        # (``CppTemplateType.rank``, set by DeclResolutionPass before the
        # declaration's ``dimensions`` are cleared) — the structured answer
        # for exactly this question, since the container itself spells no
        # rank.
        sel_t = getattr(st.selector, 'cpp_type', None) \
            if st.selector is not None else None
        _rank = getattr(sel_t, 'rank', 0)
        if isinstance(_rank, int) and _rank > 0:
            return _rank
        sel = st.selector
        if not isinstance(sel, HirVariable) or not sel.name:
            return None
        sym = self._symbol(sel.name.lower())
        if sym is None:
            return None
        # The SYMBOL's type is the declaration's own answer.  The reference's
        # resolved type states the ELEMENT for a rank-erased container (the
        # container IS the object, and a Fortran reference to it denotes the
        # array as a value), so the rank lives only here.
        _rank = getattr(getattr(sym, 'cpp_type', None), 'rank', 0)
        if isinstance(_rank, int) and _rank > 0:
            return _rank
        dims = getattr(sym, 'dimensions', None) or []
        if any(getattr(d, 'assumed_rank', False) for d in dims):
            # ``a(..)`` states no rank at all (F2018 R825) — see
            # _selector_declared_rank.  Answering the dimension COUNT would
            # say "rank 1" for a dummy whose rank is whatever the caller
            # passed.
            return None
        return len(dims) if dims else None

    def _resolve_associate_temp(self, decl: HirDeclaration) -> None:
        """Type the synthetic local an ASSOCIATE expression selector minted.

        F2018 11.1.3 makes the associate name a VARIABLE whose type and
        type parameters are those of the selector expression.  The AST→HIR
        bridge declares it with ``var_type="ASSOCIATE_TEMP"`` and the
        selector as its initializer; here — the layer that owns expression
        typing — the initializer is resolved and its type is recorded on
        both the declaration's symbol and the unit-scope entry, so a
        reference to the associate name resolves to it.
        """
        if getattr(decl, 'var_type', '') != "ASSOCIATE_TEMP":
            return
        gs = self._ctx.global_symbols
        for sym in getattr(decl, 'variables', []) or []:
            init = sym.init_value
            if init is None:
                continue
            # An ARRAY-VALUE temp is answered EVERY time this runs, not only
            # while its initializer is still untyped.  The declaration is a
            # synthetic one this pass's caller minted for a single statement,
            # and a run in which the operand's rank was not yet known would
            # otherwise fix it to the operand's own type (a ``ptr_array``
            # VIEW, which aliases) for the rest of the compilation.
            _is_value_arr = (getattr(decl, 'value_temp', False)
                             and (self._array_expr_rank(init) or 0) > 0)
            if _is_value_arr or getattr(init, 'cpp_type', None) is None:
                # A SECTION selector (``associate (d => b(:,2:))``) denotes an
                # ARRAY of its own rank (F2018 9.5.3.2), but ``_resolve_expr``
                # answers an array reference with its ELEMENT type — the right
                # answer for ``a(i)`` and the wrong one for the associate
                # name, which was declared as a scalar and then assigned the
                # whole section (measured: gap_dg_is_contiguous_2's
                # ``associate (d => b(:,2:), e => b(::k,:))``).  The section's
                # rank is the authority ``_array_expr_rank`` already applies;
                # its extents are the run-time ones every ALLOCATABLE-backed
                # container is declared with.
                _rank = self._array_expr_rank(init) or 0
                _as_arr = (self._value_temp_array_type(init, _rank)
                           if getattr(decl, 'value_temp', False)
                           else (self.array_expr_type(init) if _rank else None))
                if isinstance(_as_arr, CppArrayType) and _rank > 0:
                    # The associate name is a LOCAL OBJECT (the lowering
                    # copies the selector into it), so it is declared as the
                    # OWNING container ``f2c::arr<T, N>`` — the same object
                    # every array-value temporary is — not as the ABI
                    # descriptor an assumed-shape dummy binds.  Only the RANK
                    # is read from this type; the extents are the run-time
                    # ones the container records for itself.
                    #
                    # This is also the rule for an assignment's VALUE temp
                    # (``value_temp``): F2018 10.2.1.3 assigns ``expr``'s
                    # VALUE, so the temp is an object, never an association.
                    # Typing it as the SOURCE's descriptor made it a
                    # ``ptr_array`` view of the variable being defined, and
                    # the component-wise expansion then read back the element
                    # it had just overwritten (measured:
                    # gap_dg_defined_assignment_12's ``j = j_ptr()``).
                    init.cpp_type = CppArrayType(
                        element_type=_as_arr.element_type,
                        extents=["0"] * _rank,
                        lower_bounds=["1"] * _rank)
                else:
                    init.cpp_type = self._resolve_expr(init)
            if init.cpp_type is None:
                continue
            sym.cpp_type = init.cpp_type
            cur = gs.lookup_current(sym.name.lower()) if gs else None
            if cur is not None:
                cur.cpp_type = init.cpp_type
    def _value_temp_array_type(self, init: Any, rank: int) -> Optional[CppType]:
        """The OWNING array type an assignment's VALUE temp is declared with.

        F2018 10.2.1.3 assigns ``expr``'s VALUE, so the temp that holds it is
        an OBJECT — it must not alias the variable being defined.  The
        operand's own type can be an association: a pointer-valued function
        reference answers ``f2c::ptr_array<T>``, a VIEW of whatever it points
        at, and ``j = j_ptr()`` (where ``j_ptr`` returns ``res => j``) then
        read back each element of ``j`` after the expansion had overwritten
        it (measured: gap_dg_defined_assignment_12, ``STOP 4``).

        Answered from ``array_expr_type`` when that already speaks for an
        array, else from the operand's own descriptor type — the one
        ``_resolve`` returns — read for its ELEMENT and its RANK.  Both are
        facts the container states; the answer adds nothing.
        """
        _t = self.array_expr_type(init)
        if isinstance(_t, CppArrayType):
            return _t
        _res = self._resolve(init)
        if isinstance(_res, CppTemplateType) and getattr(_res, 'rank', 0) > 0:
            _elem = _res.element_type
            if _elem is not None:
                return CppArrayType(element_type=_elem,
                                    extents=["0"] * int(_res.rank),
                                    lower_bounds=["1"] * int(_res.rank))
        return _t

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

        TWО node classes carry a member chain: ``HirMemberAccess`` (``a%b``)
        and ``HirSubstringRef`` (``x%d(2:4)``, whose ``name`` is the MEMBER
        and whose ``target`` is the descriptor object).  Missing the second
        meant the flag was never recorded, so the section rendered
        ``x.d(2,4)`` against a ``f2c::scalar_ptr<t>`` — C++ resolves the
        member in the object's own type before any conversion, and there is
        no ``d`` on the descriptor (measured: gap_dg_associate_47's
        ``x%d(:)(2:4)``).

        ``HirArrayRef`` is deliberately NOT one of them: it declares no
        ``target`` and no ``via_pointer`` at all (``hir.nodes``), because the
        bridge builds it from ``name`` + ``indices`` only.
        """
        if not isinstance(node, (HirMemberAccess, HirSubstringRef)):
            return
        target = node.target
        if isinstance(target, HirVariable) and target.name:
            # A STATIC SELECT TYPE alias has no symbol of its own — it names
            # the selector's OBJECT, and the entry pushed by
            # ``_walk_select_type`` is the authority for what that object is.
            _low = target.name.lower()
            for _name, _is_object_desc in reversed(self._select_static_objects):
                if _name == _low:
                    if _is_object_desc:
                        node.via_pointer = True
                    return
        if isinstance(target, (HirVariable, HirArrayRef, HirFunctionCall)):
            t = self._declared_type_of(target)
        elif isinstance(target, HirMemberAccess):
            # A NESTED chain: ``a%b%stat`` where ``a%b`` is itself the
            # descriptor.  This asks for the member's DECLARED type — the
            # descriptor — not the VALUE type a reference denotes (which
            # unwraps it, see ``_member_value_type``).  Read through
            # ``_member_type`` rather than ``_resolve``: the parent is walked
            # before its children, so the inner node's ``cpp_type`` is not
            # written yet at this point.
            t = self._member_type(target)
        else:
            return
        _tname = (node.target.name.lower()
                  if isinstance(node.target, HirVariable)
                  and node.target.name else "")
        if is_scalar_descriptor_type(t) \
                or (_tname in self._select_descriptor_binds
                    and not self._dynamic_bind_depth.get(_tname, 0)):
            # The second half: a SELECT TYPE designator over a POLYMORPHIC
            # selector aliases the descriptor itself (it has no symbol of its
            # own), and the member is reached through its first word — UNLESS
            # an enclosing branch re-bound the name to the guard's type
            # (F2018 11.1.3), where the name is a value again.
            node.via_pointer = True

    def _symbol_for(self, target: HirExpr) -> Optional[HirSymbol]:
        """Symbol the member-access TARGET names (scope-aware)."""
        name = getattr(target, 'name', '') or ''
        if not name:
            return None
        return self._symbol(name.lower())

    def _declared_type_of(self, target: HirExpr) -> Optional[CppType]:
        """The DECLARED object a name denotes (not the value the reference is).

        The symbol table answers it for an ordinary name.  A SELECT TYPE
        associate name is the construction's own minted designator and has no
        symbol, so its declaration is read from the binding stack the
        construction pushed (``_select_declared``) — the same authority that
        says which storage the name holds.
        """
        sym = self._symbol_for(target)
        t = getattr(sym, 'cpp_type', None) if sym is not None else None
        if t is None and isinstance(target, HirVariable):
            name = (target.name or '').lower()
            for bound, btype in reversed(self._select_declared):
                if bound == name:
                    return btype
        return t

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
        if node.via_pointer:
            return                     # reached through a descriptor
        target = node.target
        if isinstance(target, HirSubstringRef):
            # ``a(:)%c`` — a whole-array SECTION denotes the array itself
            # (F2018 9.7.2 applies to the base object, whatever its spelling),
            # so the member of its element is a whole-array part reference
            # exactly like ``a%c``.  A section never selects a single
            # element, so nothing is excluded here: the node's ``indices``
            # are the subscripts of the object the section is taken FROM
            # (``x(1)%p(:)`` — the ``1`` indexes ``x``), not a selection
            # inside the section (measured: gap_dg_derived_init_1's
            # ``x(1)%p(:)%a`` did not become a part reference and lowered to
            # ``x(1).p.a``, "'ptr_array<t>' has no member named 'a'").
            pass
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
        elif isinstance(target, HirArrayRef):
            # A VECTOR SUBSCRIPT selects several elements, so the base is an
            # ARRAY and the component reference denotes an array of it
            # (F2018 9.7.2) — ``L(nfv1)%c`` is [L(nfv1(1))%c, ...].  A SCALAR
            # subscript selects one element and stays an ordinary member
            # access, which is the case the paragraph above rules out.
            #
            # A RANGE subscript (``OutPart(1,:)%ID``) is the same case: the
            # section denotes a run of elements, i.e. an ARRAY, and the
            # component of each is what the statement writes
            # (measured: gap_dg_internal_pack_14 emitted
            # ``outpart(1, {1,2}).id`` — a member lookup on the section).
            _is_sec = any(isinstance(_i, (list, tuple))
                          or self._is_array_designator_expr(_i)
                          or (isinstance(_i, HirVariable)
                              and self._symbol_is_array(_i.name))
                          for _i in (target.indices or []))
            if not _is_sec:
                return
        elif isinstance(target, HirFunctionCall):
            # ``f(...)%c`` where f's RESULT is an ARRAY (or where ``f(i,j)``
            # is the Fortran call-vs-array ambiguity over an array).  The base
            # object is an array in both spellings, so the component denotes
            # an array of it (F2018 9.7.2) — emitting ``f(...).c`` is a member
            # lookup on the result value, which for a SECTION the call
            # returned has no such member (measured: gap_dg_dependency_23's
            # ``tla2l({1,3},{1,2})%l``).  The array-result set is the type
            # layer's own record of which functions return arrays, so nothing
            # is re-derived here.
            _rtype = getattr(target, 'cpp_type', None)
            if not (isinstance(_rtype, CppArrayType)
                    or (target.name or "").lower()
                    in (self._ctx.array_result_functions or set())):
                return
        else:
            return
        struct_name = self._resolve_struct_name(target)
        if struct_name is None:
            return
        # A target that is ITSELF a whole-array part reference denotes an
        # array (``temp%p`` of ``type(t_temp) :: temp(2)`` is an array of
        # ``t_datum``), so the component selected from it is a whole-array
        # part reference by the same rule — no second derivation of "is the
        # base an array" from the component's declared type, which is a
        # scalar and would stop the chain one link early (measured:
        # gap_dg_intent_out_2's ``temp % p % mn``).
        # The answer may not be recorded yet: a node is typed OUTERMOST first,
        # so ``temp%p%mn`` reaches this test before ``temp%p`` has been
        # visited.  Asking the SAME rule about the target (it is a part
        # reference in its own right, over the same base chain) settles it —
        # one predicate, applied recursively, rather than a second notion of
        # "is this base an array" that could disagree with it.
        if isinstance(target, HirMemberAccess):
            self._note_part_ref_of_array(target)
        _target_is_array_ref = getattr(target, 'part_ref_of_array', False)
        #: The base is a POINTER/descriptor ARRAY COMPONENT: its rank lives
        #: in the container, so the resolved type alone reads scalar (the
        #: same fact the variable branch below reads off the symbol).
        _base_is_container_member = False
        if isinstance(target, HirMemberAccess):
            t = self._member_type(target)
        elif isinstance(target, HirSubstringRef):
            if target.target is None and not target.indices:
                # A plain SECTION ``a(:)`` of a variable — its elements are
                # the variable's own type.
                t = self._symbol_type(target.name)
            else:
                # ``r%a(:)%c``: the section's base is a MEMBER, so its
                # declared type comes from the same struct table the member
                # chain reads — not from a variable named ``a``.
                t = self._member_slice_type(target)
                # A POINTER/descriptor ARRAY component (``type(t), pointer
                # :: p(:)``) states its rank in its CONTAINER, not in the
                # CppArrayType an ordinary member array has — the same fact
                # the variable branch below already reads off the symbol.
                # Without this the section's base looked scalar, the
                # part-reference verdict was never recorded, and lowering
                # emitted a member lookup on the container (measured:
                # gap_dg_derived_init_1's ``x(1)%p(:)%a`` →
                # ``x(1).p.a``, "'ptr_array<t>' has no member named 'a'").
                from src.cpp_ir.cpp_types import CppTemplateType as _CTplM, \
                    KIND_PTR_ARRAY as _KPtrM, KIND_DESC_ARRAY as _KDescM
                _base_is_container_member = bool(
                    isinstance(t, _CTplM) and t.kind in (_KPtrM, _KDescM))
        else:
            t = self._symbol_type(target.name)
        # A POINTER array's rank lives in its CONTAINER type (the rank is
        # cleared from the symbol so lowering does not re-wrap it), so the
        # unwrapped answer alone would report a scalar element and stop the
        # part-reference verdict one link early.
        from src.cpp_ir.cpp_types import CppTemplateType as _CTplBase, \
            KIND_PTR_ARRAY as _KPtrBase, KIND_DESC_ARRAY as _KDescBase
        _base_is_ptr_array = (isinstance(t, _CTplBase)
                              and t.kind == _KPtrBase) or _base_is_container_member
        # The same holds for the OTHER array container: a native-descriptor
        # ALLOCATABLE array (``f2c::array<T, N, f2c::abi>``,
        # ``KIND_DESC_ARRAY``) states the ELEMENT once unwrapped, exactly as
        # ``ptr_array`` does.  Read off the type BEFORE the unwrap, because
        # that is where the container is still visible (measured:
        # gap_dg_alloc_comp_assign_10's
        # ``u%design%bunch_params%n_live_particle``).
        _base_is_array_container = bool(
            isinstance(t, _CTplBase)
            and t.kind in (_KPtrBase, _KDescBase))
        t = _descriptor_element_type(t)
        # A target emitted as a bare C array has no ``flat_elem`` for a view
        # to walk.  ``is_bare_c_array`` is that fact, not the raw flag: an
        # implied-shape PARAMETER array carries ``is_c_array`` while its
        # extent is still the ``(*)`` placeholder and is emitted as the
        # ordinary inline container once the initializer supplies it, so a
        # ``type(t), parameter :: a(*) = [...]`` base IS a part-reference
        # base.
        from src.type_mapping import is_bare_c_array
        # A POINTER array's rank lives in its CONTAINER type: the declaration
        # pass wraps it in ``f2c::ptr_array<T>`` and clears ``is_array``, so
        # the base is an array even though its resolved type is not a
        # ``CppArrayType`` (measured: gap_dg_intent_out_2's
        # ``type(t_temp), pointer :: temp(:)``).
        from src.cpp_ir.cpp_types import CppTemplateType, KIND_PTR_ARRAY
        _base_is_ptr_array = (
            _base_is_container_member
            or (isinstance(t, CppTemplateType)
                and t.kind == KIND_PTR_ARRAY))
        # A base whose resolved type does not state the rank yet (the
        # declaration layer wraps a POINTER array in its container later in
        # the same pass order) is still an ARRAY by its own declaration —
        # asked of the symbol table, the same authority every other
        # array-shape question reads.
        # A plain ``a(:)`` SECTION of a variable is the variable's own array,
        # so the same symbol answers for it: the section does not change what
        # the base object IS, only which elements the reference denotes
        # (measured: ``outputs_({ndim,1,-1})%used`` on a local POINTER array).
        _variable_base = target if isinstance(target, HirVariable) else (
            target if isinstance(target, HirSubstringRef)
            and target.target is None and not target.indices else None)
        if not _base_is_ptr_array and _variable_base is not None:
            _bsym = self._ctx.global_symbols.get(
                (_variable_base.name or "").lower())
            # The SYMBOL's own C++ type — not the expression-level answer,
            # which for a pointer array states the ELEMENT (``CppNamedType``)
            # because the container's rank lives in its wrapper.  Non-empty
            # ``dimensions`` covers the same declaration before the wrapper is
            # chosen (a POINTER array's ``is_array`` is cleared at that point).
            #
            # A SELECT TYPE associate name over a pointer-array selector is
            # the construction's minted designator and has no symbol; its
            # DECLARED object is the container the construction declared, so
            # the same question is asked of that binding.  Without it
            # ``select type (p); type is (t); any (p%i ...)`` emitted a
            # member lookup on ``f2c::ptr_array<t>`` (gap_dg_pointer_array_8:
            # "'ptr_array<mytype>' has no member named 'i'").
            if _bsym is None:
                _bct = self._declared_type_of(_variable_base)
                _base_is_ptr_array = bool(
                    isinstance(_bct, CppTemplateType)
                    and _bct.kind == KIND_PTR_ARRAY)
            else:
                _bct = getattr(_bsym, 'cpp_type', None)
                _base_is_ptr_array = bool(
                    (isinstance(_bct, CppTemplateType)
                     and _bct.kind == KIND_PTR_ARRAY)
                    or getattr(_bsym, 'dimensions', None))
        if not _target_is_array_ref and not _base_is_ptr_array \
                and not _base_is_array_container and (
                not isinstance(t, CppArrayType) or is_bare_c_array(t)):
            return
        # The member must BE a component of the element type.  A type-bound
        # procedure name is not one (it is a CALL, lowered elsewhere), and a
        # container API name is not one either — neither is a part reference.
        #
        # An INHERITED component is one: F2018 7.5.1 makes the parent's
        # components components of the child, so ``prev(:)%i`` on a
        # ``class(exttype), allocatable :: prev(:)`` where ``i`` is
        # ``basetype``'s is a whole-array part reference exactly like
        # ``prev(:)%i2``.  Asking only the element type's OWN table answered
        # "not a component" and the reference fell through to a member lookup
        # on the ARRAY (``prev.basetype.i``, "'fortran_array<exttype,1>' has
        # no member named 'basetype'"; measured:
        # gap_dg_allocate_with_source_16).  The walk is the same one
        # ``_part_ref_type`` performs and records in ``inherited_chain``, so
        # the gate and the type it guards cannot disagree about which
        # declaration the component came from.
        member = (node.member or "").lower()
        _own = self._struct_member_types.get(struct_name, {})
        if member not in _own:
            for _parent in self._extends_chain(struct_name):
                if member in self._struct_member_types.get(_parent, {}):
                    break
            else:
                return
        if node.indices:
            # A SUBSCRIPTED part reference: ``a%c(2)`` of a rank-1 ``a`` is
            # still a part reference — the whole-array reference ``a%c``
            # (F2018 9.7.2) subscripted once, i.e. the runs over the base.
            # It is NOT ``a``'s element ``a(2)``: the reference keeps the
            # base's rank, and the view's 1-based ``operator()`` states
            # exactly that (``part_ref(a, ...)(2)``).  The historical path
            # emitted ``a.c(2)`` — a member lookup on ``f2c::arr<t, 1>``,
            # which has no such member (gap_dg_pr19928-2's ``a%field(...)``).
            #
            # Only the rank-1, single-subscript form is recorded: the view
            # is a FLAT rank-1 handle, so it can carry one subscript, and a
            # rank-N base needs the flat index the view does not compute.
            # A RANGE subscript is a section, not this shape.
            if len(t.extents) != 1:
                return
            # Which axis the subscript walks (F2018 9.7.2: the component's
            # dimensions come first) — from the component's DECLARED type,
            # the same table the membership test above just consulted.
            _comp_t = self._struct_member_types.get(struct_name, {}).get(member)
            _comp_rank = (len(_comp_t.extents)
                          if isinstance(_comp_t, CppArrayType)
                          and _comp_t.extents else 0)
            if _comp_rank > 1 and len(node.indices) == _comp_rank:
                # ONE subscript per DIMENSION of the component: a rank-2
                # component takes two, and the reference is still the whole
                # view — ``tar%r(1,2)`` is the array ``[tar(1)%r(1,2),
                # tar(2)%r(1,2)]``, which is what a POINTER binds to.  Left
                # unclassified, the pointer assignment fell back to taking
                # the ADDRESS of the view (measured:
                # gap_dg_subref_array_pointer_2's ``ptr3 => tar5%r(1,2)``,
                # "taking address of rvalue").
                if any(isinstance(_ix, (list, tuple))
                       for _ix in node.indices):
                    return
                node.part_ref_subscript_in_component = True
            elif len(node.indices) == 1:
                if isinstance(node.indices[0], (list, tuple)):
                    return
                node.part_ref_subscript_in_component = _comp_rank > 0
            else:
                return
        node.part_ref_of_array = True

    # ── Per-kind semantic resolution ─────────────────────────────

    def _resolve_expr(self, expr: HirExpr) -> Optional[CppType]:
        if isinstance(expr, HirLiteral):
            return self._literal_type(expr)
        if isinstance(expr, HirVariable):
            _construct_type = self._implied_do_binding(
                (expr.name or "").lower())
            if _construct_type is not None:
                # The construct's own do-variable (see ``_implied_do_binding``)
                # shadows any unit symbol of the same spelling.
                return _construct_type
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
            # The same statement about ANY procedure pointer: F2018 8.5.2 —
            # the value of a procedure pointer is a procedure, i.e. a code
            # address, and a bare reference is how it is written where a
            # procedure is expected (``associated(p)``, ``p => tgt``,
            # ``call consume(p)``).  The declaration recorded the role
            # (``is_proc_pointer``), so the symbol table answers it.
            _psym = self._symbol(expr.name.lower())
            if _psym is not None and getattr(_psym, 'is_proc_pointer', False):
                from src.type_mapping import procedure_designator_cpp_type
                return procedure_designator_cpp_type()
            if _psym is None or getattr(_psym, 'is_intrinsic_name', False):
                # An INTRINSIC name used as a bare VALUE is a procedure
                # designator (``call sub(sin)``, F2018 15.5.2.4): it denotes
                # the intrinsic procedure itself.  That is the answer both
                # for a name with no symbol (an implicit intrinsic) and for
                # one an INTRINSIC statement declared (F2018 10.1.6.3) — the
                # declaration registers the name, so it must be read here or
                # the designator stays untyped (H008 on
                # gap_dg_intrinsic_actual_4).  A unit that declares a
                # VARIABLE of that name shadows the intrinsic and is
                # answered by ``_symbol_type`` below.
                from src.intrinsics import INTRINSIC_NAMES
                if (expr.name or "").upper() in INTRINSIC_NAMES:
                    from src.type_mapping import procedure_designator_cpp_type
                    return procedure_designator_cpp_type()
            return self._symbol_type(expr.name)
        if isinstance(expr, HirArrayRef):
            # A VECTOR SUBSCRIPT makes the reference a SECTION, not an
            # element (F2018 9.5.3.3): ``b(idx)`` with ``idx`` an array is a
            # rank-1 array of the base's elements, and ``a(i, idx)`` is
            # rank 1 as well.  The rank is the number of ARRAY-VALUED
            # subscripts — a subscript triplet is a section too, which
            # ``array_expr_type`` answers for the ranged spelling.  Typing it
            # as the element (the ``_array_element_type`` answer) is what made
            # a strided section write of such a value emit
            # ``a(_lv_st) = <whole array>`` (gap_dg_vector_subscript_1).
            _vec_rank = self._vector_subscript_rank(expr)
            if _vec_rank:
                _elem = self._array_element_type(expr.name)
                if _elem is None:
                    return None
                return CppArrayType(element_type=_elem,
                                    extents=["0"] * _vec_rank,
                                    is_assumed_shape=True)
            return self._array_element_type(expr.name)
        if isinstance(expr, HirSubstringRef):
            if expr.target is not None and not expr.name:
                # A substring of a VALUE, not of a designator: the parent is
                # a literal (``'abcdef'(i:i)``), a concatenation, or another
                # expression (F2018 9.4.2).  The result is a scalar
                # CHARACTER whose length is the constant range when both
                # bounds are literals, and a run-time length otherwise
                # (length 0 = "not a compile-time width" — the same
                # convention ``_binary_type``'s ``//`` result uses).
                lo_lit = _literal_int(expr.start)
                hi_lit = _literal_int(expr.end)
                length = 0
                if lo_lit is not None and hi_lit is not None:
                    length = max(0, hi_lit - lo_lit + 1)
                return CppStringType(length=length)
            # A substring of a COMPONENT whose BASE designates an ARRAY —
            # ``tar3%t(:)%chr(2:3)``, ``a%c(:)%m(1:2)``.  F2018 9.7.2 makes
            # ``%name`` over an array base a WHOLE-ARRAY part reference, so a
            # range applied to it is applied to EACH element: the result is an
            # ARRAY of CHARACTER, never one element's substring.  The lowering
            # already reads it that way (``_lower_substring_ref``: a designator
            # base goes through ``_part_ref_view`` and then ``elem_substr``),
            # so answering the scalar member type here put the two layers in
            # disagreement: ``ptr2 => tar3%t(:)%chr(2:3)`` typed the reference
            # as one ``fstring<3>``, and the pointer association then had no
            # array to bind (measured: gap_dg_subref_array_pointer_2).
            #
            # ``expr.name`` is required: the same shape with no name is a
            # substring of an array VALUE, which the branch above answers.
            if expr.target is not None and expr.name \
                    and self._is_array_designator_expr(expr.target):
                _pref_t = self._part_ref_member_type(expr)
                if _pref_t is None:
                    return None
                # A component ARRAY's part reference selects its ELEMENTS, so
                # an array-typed member answers with its element — the same
                # answer the range-in-``indices`` spelling below gives.
                if isinstance(_pref_t, CppArrayType):
                    _pref_t = _pref_t.element_type
                # Every element's width may differ once a run-time bound is
                # involved (and the runtime's ``elem_substr`` produces the
                # owning string either way), so the element is the same
                # runtime-length marker that spelling uses.
                if isinstance(_pref_t, CppStringType):
                    _pref_t = CppStringType(
                        length=0, deferred=True,
                        char_kind=_pref_t.char_kind)
                return CppArrayType(element_type=_pref_t,
                                    extents=["1"], lower_bounds=["1"])
            # Member-chain slice ``o%items(1:3)`` — the sliced name is a
            # member of the target's struct, not a variable.  A target that
            # is itself a DESIGNATOR (``a(:)(1:1)`` — an ArrayRef, and the
            # same for a call's result) is not a member chain: the subscripts
            # sit in ``indices`` and the name names the base object, so the
            # answer below is the one the reference asks for.  Treating it as
            # a member chain made the answer unstateable (``_struct_of`` on a
            # plain array), which left the node untyped.
            if expr.target is not None \
                    and not isinstance(expr.target, (HirArrayRef,
                                                     HirFunctionCall)) \
                    and not any(isinstance(_i, (list, tuple))
                                for _i in (expr.indices or [])):
                # A member chain whose ELEMENT subscripts carry a RANGE is
                # the same array-section shape as a plain one
                # (``string1%s(:)(2:3)``): the range selects the elements
                # and this node's own range applies to each.  Only a
                # bounded/integer member slice is a member slice.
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
                #
                # A RANGE subscript makes the reference an ARRAY SECTION
                # whose elements are then substring-designated (F2018 R918:
                # ``exprs(:)(1:1)``, ``w(:,:)(2:3)``) — the result is an
                # ARRAY of CHARACTER, one per selected element, not one
                # element's substring.  Answering with the ELEMENT type
                # (a scalar) is what made the consumers elementize it and
                # the lowering hand a range list to a scalar path.
                if any(isinstance(_i, (list, tuple))
                       for _i in (expr.indices or [])) \
                        or (any(isinstance(_i, HirArrayConstructor)
                                for _i in (expr.indices or []))
                            and self._symbol_is_array(expr.name)) \
                        or (expr.target is not None and expr.name
                            and self._is_array_designator_expr(expr.target)):
                    # The ELEMENT type: a plain array's symbol answers it,
                    # while a member chain's answers through the struct
                    # (``string1%s(:)(2:3)``, ``T(:)%A(2:2)`` — F2018 9.7.2
                    # makes the latter a part reference over the base).
                    _elem_t = (self._part_ref_member_type(expr)
                               if expr.target is not None and expr.name
                               else self._array_element_type(expr.name))
                    # A component ARRAY's section selects its ELEMENTS
                    # (``string1%s(:)`` is the array ``s``; its elements are
                    # the scalar strings), so an array-typed member answers
                    # with its element here — the same answer
                    # ``_array_element_type`` gives a plain name.
                    if isinstance(_elem_t, CppArrayType):
                        _elem_t = _elem_t.element_type
                    if _elem_t is None:
                        return None
                    # Every element of the result may have a DIFFERENT width
                    # once a run-time bound is involved, so the materialized
                    # elements are the owning runtime-length string — the
                    # same marker an assumed-length CHARACTER value carries,
                    # and the shape ``_value_container_element`` maps to
                    # ``f2c::fstring_dyn``.  A fixed-width marker here would
                    # describe an element the runtime helper never produces.
                    if isinstance(_elem_t, CppStringType):
                        _elem_t = CppStringType(
                            length=0, deferred=True,
                            char_kind=_elem_t.char_kind)
                    expr.elem_substr_section = True
                    # The SECTION's rank is the number of element
                    # subscripts (F2018 9.5.3.2), and the substring range
                    # does not change it: ``w(:,:)(1:2)`` stays rank 2, which
                    # is what a TRANSPOSE / a rank-2 MASK requires.
                    _rk = max(1, len([_i for _i in expr.indices
                                      if isinstance(_i, (list, tuple))]))
                    return CppArrayType(element_type=_elem_t,
                                        extents=["1"] * _rk,
                                        lower_bounds=["1"] * _rk)
                # The base of THIS substring is what the subscripts select.
                # A DESIGNATOR target makes it the component, not a variable
                # of that spelling: ``x(1)%c(1:8)`` slices the member of one
                # element, and asking the symbol table for a variable named
                # ``c`` answered None — the reference stayed untyped and the
                # H008 gate rejected the unit (measured:
                # gap_derived_char_substr_assign's
                # ``BAR_SHAPE(1)%COL_1(1:8)``).  A plain array element
                # (``v(i)(1:n)``) has no member to find, so the name's
                # element type stays the answer for it.
                _mem_t = (self._part_ref_member_type(expr)
                          if expr.target is not None and expr.name else None)
                if _mem_t is not None:
                    if isinstance(_mem_t, CppStringType) \
                            and (_literal_int(expr.start) is None
                                 or _literal_int(expr.end) is None):
                        return CppStringType(length=0)
                    return _mem_t
                return self._array_element_type(expr.name)
            # ``s(lo:hi)`` on a scalar CHARACTER is a substring whose LENGTH
            # is ``hi-lo+1`` (F2018 9.4.2) — a run-time value whenever a
            # bound is not a literal.  Answering with the base's declared
            # width claimed a compile-time width the reference does not have,
            # and an array constructor built from that ac-value then stored
            # every element at the BASE's width (measured:
            # gap_dg_array_constructor_36's ``(/ q(1:i), 'ae' /)`` came out
            # width 4 where gfortran's is width i).  Only a non-literal bound
            # needs the marker: a constant range keeps the declared type,
            # which every existing consumer already reads.  A NUMERIC base is
            # not this construct at all — the rank-1 section spelling shares
            # this node (``a(:)`` / ``a(1:2)``), and it keeps its own
            # section/value type (gap_dg_array_constructor_54).
            _base_t = self._symbol_type(expr.name)
            if isinstance(_base_t, CppStringType) \
                    and (_literal_int(expr.start) is None
                         or _literal_int(expr.end) is None):
                return CppStringType(length=0)
            return _base_t
        if isinstance(expr, HirBinaryOp):
            return self._binary_type(expr)
        if isinstance(expr, HirUnaryOp):
            return self._unary_type(expr)
        if isinstance(expr, HirFunctionCall):
            return self._call_type(expr)
        if isinstance(expr, HirMemberAccess):
            return self._member_value_type(expr)
        if isinstance(expr, (HirImpliedDo, HirArrayConstructor)):
            # The construct's do-variable is bound for the body's type
            # question here too: ``array_value_cpp_type`` resolves an
            # ac-value's body DIRECTLY (``_ac_value_type_and_rank`` walks
            # ``HirImpliedDo.body``), so the binding cannot come from
            # ``_walk`` — the constructor is typed before its children are.
            # Every construct in the value's own tree is bound, innermost
            # last (nesting order = shadowing order).
            _pushed: List[str] = []
            self._push_implied_do_bindings(expr, _pushed)
            try:
                return array_value_cpp_type(expr, self._resolve)
            finally:
                if _pushed:
                    del self._ido_bindings[-len(_pushed):]
        return None

    def _push_implied_do_bindings(self, node: object,
                                  pushed: List[str]) -> None:
        """Bind every ac-implied-do do-variable in *node*'s value tree.

        F2018 19.4(6): the do-variable has the scope of the construct.  Its
        type is the do-variable's DECLARED type (the construct's name denotes
        a scalar integer VARIABLE, whose type its declaration or the implicit
        rule fixes) — never the type of the initial parameter ``m1``, whose
        kind is independent of the variable's (measured:
        gap_dg_array_constructor_12, ``integer(8) :: i`` with an
        ``integer(4)`` start bound).  ``pushed`` records the names for the
        caller's matching pop, so the stack is restored even when the fold
        below fails.
        """
        if isinstance(node, HirImpliedDo):
            _var = (node.var or "").lower()
            if _var:
                _t: CppType = self._symbol_type(_var) or \
                    CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
                if not is_integer_cpp_type(_t):
                    _t = CppFundamentalType(F2C_INTEGER_CTOR,
                                            self._flags.int_width)
                self._ido_bindings.append((_var, _t))
                pushed.append(_var)
            for item in node.body or []:
                self._push_implied_do_bindings(item, pushed)
        elif isinstance(node, HirArrayConstructor):
            for item in node.elements or []:
                self._push_implied_do_bindings(item, pushed)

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
        # A SELECT TYPE branch binding outranks the symbol table: inside the
        # branch the associate name has the GUARD's type (F2018 11.1.3), the
        # same binding the implied-do stack states for its own construct.
        for _bound, _btype in reversed(self._select_bindings):
            if _bound == (name or "").lower():
                return _btype
        low = (name or "").lower()
        # USE-rename alias (``use m, only: n => long_name``): resolve to the
        # original module name before lookup — the alias itself is never a
        # symbol (module_use_rename.f90).
        rkey = (getattr(self, '_current_key', ("", ""))[0],
                self._current_unit)
        alias = (self._ctx.module_rename_map or {}).get(rkey, {}).get(low)
        if alias:
            # ``use m, only: local => orig`` makes ``local`` another spelling
            # of ``m``'s entity (F2018 11.2.2), so the entity is found in the
            # DEFINING module's scope — not in the using unit's, and not in
            # the host chain unless the host itself is that module.
            # ``module_rename_owner`` records exactly which module the alias
            # came from; without this lookup a contained procedure's
            # ``chk_(i)`` resolved to nothing and an implicitly-typed symbol
            # (REAL, from the first letter) answered instead, leaving
            # ``chk_(i)%str`` untyped (measured:
            # gap_dg_derived_comp_array_ref_4).
            _owner = (self._ctx.module_rename_owner or {}).get((low, alias))
            if _owner:
                _owned = gs.lookup_in_unit(_owner, alias, rkey[0])
                if _owned is not None and _owned.cpp_type is not None:
                    return _owned.cpp_type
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
                                          self._flags.int_width)
            from src.intrinsics import intrinsic_module_kind_array
            _ka = intrinsic_module_kind_array(name)
            if _ka is not None:
                # A kind ARRAY is an array of INTEGER kind values (F2018
                # 16.10.2), so its type is that array — required because the
                # name is a whole-array REFERENCE (``size(logical_kinds)``).
                return CppArrayType(
                    element_type=CppFundamentalType(F2C_INTEGER_CTOR,
                                                    self._flags.int_width),
                    extents=[str(len(_ka))])
            if intrinsic_module_constant_ref(name):
                return CppFundamentalType(F2C_REAL_CTOR,
                                          self._flags.real_width)
            kind = intrinsic_module_kind(name)
            if kind is not None:
                # An intrinsic-module kind selector (ISO_C_BINDING C_INT=4,
                # C_LONG=8; ISO_FORTRAN_ENV INT32=4 ...) used as an
                # expression (e.g. ``INT(x, c_long)``) is an integer
                # constant whose value is its KIND number.
                return CppFundamentalType(F2C_INTEGER_CTOR,
                                          self._flags.int_width)
            if _is_numeric_literal(low):
                # A numeric token modeled as a name (DATA repeat counts,
                # complex-part literals) is an integer constant.
                return CppFundamentalType(F2C_INTEGER_CTOR,
                                          self._flags.int_width)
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
                low, self._flags.int_width, self._flags.real_width)
        if _is_numeric_literal(low):
            # A numeric token modeled as a name (DATA repeat counts etc.) is
            # an integer constant, never a variable.
            return CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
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
        return CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)

    def _literal_kind(self, expr: Optional[HirExpr]) -> Optional[CppType]:
        """Integer/real kind of a PARAMETER initializer expression."""
        from src.hir.nodes import HirLiteral, HirBinaryOp, HirUnaryOp
        if isinstance(expr, HirLiteral):
            lt = (expr.lit_type or "").upper()
            iw, rw = self._flags.int_width, self._flags.real_width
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
        return literal_cpp_type(expr, self._flags.int_width, self._flags.real_width)

    def _string_type(self, name: str) -> Optional[CppType]:
        return self._symbol_type(name)

    def _is_array_designator_expr(self, e: Any) -> bool:
        """True when *e* denotes an ARRAY object (a section or an array call).

        The distinction a substring designator needs (F2018 R918): a range
        applied to an ARRAY base selects elements and is applied to each,
        while the same range on a SCALAR base is one substring.  Mirror of
        ``lowering.expr_hir._is_array_designator``, which the lowering reads.
        """
        if isinstance(e, HirFunctionCall):
            return isinstance(getattr(e, 'cpp_type', None), CppArrayType)
        if isinstance(e, HirArrayRef):
            return any(isinstance(_i, (list, tuple))
                       for _i in (e.indices or []))
        if isinstance(e, HirSubstringRef):
            if not e.name:
                return False
            if (e.start is not None or e.end is not None
                    or any(isinstance(_i, (list, tuple))
                           for _i in (e.indices or []))
                    or self._symbol_is_array(e.name)):
                return True
            # A whole-array SECTION of a COMPONENT (``t(:)`` of a pointer
            # component ``t(:)``) is this same node with no bound, and its
            # name is a component of the base object — not a unit symbol.
            # The component's own declaration is the authority; asking only
            # the symbol table left the reference untyped as an array and the
            # component access was spelled on the CONTAINER (mirror of
            # ``lowering.expr_hir._is_array_designator``).
            if e.target is not None:
                _sname = self._resolve_struct_name(e.target)
                if _sname is not None:
                    _info = (self._struct_member_types or {}).get(
                        _sname, {}).get(e.name.lower())
                    if _info is not None:
                        from src.cpp_ir.cpp_types import (
                            CppTemplateType as _CTs, KIND_PTR_ARRAY as _KPAs)
                        return (isinstance(_info, CppArrayType)
                                or (isinstance(_info, _CTs)
                                    and _info.kind == _KPAs))
            return False
        if isinstance(e, HirMemberAccess):
            # A MEMBER whose declared type IS an array denotes that array, and
            # a RANGED subscript selects a SECTION of it — still an array base
            # for the component reference (``t%p(:)%c`` where ``p`` is a
            # pointer array).  Same rule, same two container shapes, as the
            # lowering's mirror of this predicate.
            _sname = self._resolve_struct_name(e.target)
            if _sname is None:
                return False
            _info = (self._struct_member_types or {}).get(_sname, {}).get(
                (e.member or "").lower())
            if _info is None:
                return False
            from src.cpp_ir.cpp_types import (CppTemplateType as _CTp,
                                              KIND_PTR_ARRAY as _KPAp)
            _is_arr = isinstance(_info, CppArrayType) or (
                isinstance(_info, _CTp) and _info.kind == _KPAp)
            if not _is_arr:
                return False
            if not e.indices:
                return True
            return all(isinstance(_i, (list, tuple)) for _i in e.indices)
        from src.hir.nodes import HirVariable
        if isinstance(e, HirVariable):
            # A bare ARRAY NAME is an array designator (F2018 9.7.2): with
            # ``type(t) :: d(3)``, ``d%date`` denotes [d(1)%date, ...], so the
            # range on ``d%date(1:4)`` applies to EVERY element's component.
            # Answering False here typed the reference as one scalar
            # component, and the lowering then spelled a member of the
            # container instead of the array of components.
            return self._symbol_is_array(e.name)
        return False

    def _symbol_is_array(self, name: str) -> bool:
        """True when *name* declares an ARRAY in this unit's scope.

        The symbol table's own ``is_array`` attribute — the one statement of
        "this name denotes an array", read beside its type so a name that
        resolves to nothing answers False rather than raising.
        """
        if not name:
            return False
        sym = self._symbol(name)
        return bool(sym is not None and getattr(sym, 'is_array', False))

    def _part_ref_member_type(self, expr: Any) -> Optional[CppType]:
        """Component type of a whole-array PART REFERENCE (``T(:)%A``).

        F2018 9.7.2: when the base of a part reference is an array, the
        reference denotes an ARRAY of the component.  The struct the base's
        ELEMENT is comes from the same table ``_resolve_struct_name`` reads;
        the component's own type is that struct's member.
        """
        sname = self._resolve_struct_name(expr.target)
        if sname is None:
            return None
        return (self._struct_member_types.get(sname, {})
                .get((expr.name or "").lower()))

    def _vector_subscript_rank(self, expr: HirArrayRef) -> int:
        """How many VECTOR subscripts *expr* has (F2018 9.5.3.3).

        A subscript that is an ARRAY selects a SET of elements in that
        dimension, so the reference denotes a section whose rank is the number
        of such subscripts — exactly the rule ``array_expr_type`` already
        applies to subscript triplets, for the other spelling Fortran gives a
        section.  An index is "an array" when its own resolved type is one,
        which covers a variable, a section (``idx(1:7:3)``), a constructor
        (``a([3,2])``) and a function result alike — the same typed-HIR
        authority the lowering reads.

        0 for an element reference, and never a guess: an index whose type
        cannot be resolved contributes nothing here, leaving the caller's
        scalar answer in place.
        """
        n = 0
        for idx in (expr.indices or []):
            if isinstance(idx, (list, tuple)):
                continue          # a triplet — the ranged spelling, not this one
            if isinstance(self._resolve(idx), CppArrayType):
                n += 1
        return n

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
            # ``//`` is ELEMENTAL (F2018 10.1.5), exactly like the
            # arithmetic operators below: an array operand makes the RESULT
            # an array of that operand's shape, each element the
            # concatenation of the corresponding elements.  Answering a
            # scalar for that case left the actual untyped as an array, so
            # every consumer asked "is this a CHARACTER array?" and got no:
            # the call site then passed the array of OWNING strings'
            # ``data()`` — string objects read as text — plus the element
            # COUNT where the ABI's hidden element-length slot belongs
            # (measured: gap_dg_nested_array_constructor_3's
            # ``sub((/TRIM(x),'a'/) // 'c')``, blank output and STOP 1
            # against the reference's ``acac``).
            #
            # The result ELEMENT is a CHARACTER whose length is the sum of
            # the operands' — a RUNTIME fact (``TRIM``'s result length is not
            # a type parameter), and the runtime's array concatenation spells
            # it as the owning dynamic string ``f2c::fstring_dyn``.  That is
            # ``deferred=True``, the type's own way of saying "the length is
            # not a compile-time fact".
            #
            # The result is a MATERIALIZED array VALUE, not a descriptor over
            # someone else's storage: it states its element type (owning
            # dynamic strings) and carries no assumed-shape / owning-descriptor
            # marker.  Those markers are what ``is_packed_char_array`` reads to
            # decide an array is one contiguous character buffer, and this
            # result is not — its characters live in one ``std::string`` per
            # element.
            _lt = self._resolve(expr.left)
            _rt = self._resolve(expr.right)
            _arr = _lt if isinstance(_lt, CppArrayType) else \
                (_rt if isinstance(_rt, CppArrayType) else None)
            if _arr is not None:
                return CppArrayType(
                    element_type=CppStringType(length=0, deferred=True),
                    extents=list(_arr.extents),
                )
            return CppStringType(length=0)
        if expr.op in ("+", "-", "*", "/", "**"):
            lt = self._resolve(expr.left)
            rt = self._resolve(expr.right)
            # An operand may be an ARRAY without being spelled CppArrayType:
            # a rank-erased container (``f2c::ptr_array<T>`` for a POINTER/
            # ALLOCATABLE array, the native-descriptor mirror for an
            # ALLOCATABLE one) records its shape only at run time, so its
            # C++ type states the ELEMENT.  ``a%rvar - [1.0, 2.0]`` is
            # still whole-array arithmetic (F2018 10.1.5 — an array operand
            # makes the operation elemental), and promoting the CONTAINER
            # against a numeric kind promoted to nothing, leaving the whole
            # expression untyped (H008; measured on
            # gap_dg_pointer_array_component_1's ``vtab_r%rvar - [...]``).
            _erased_l = _array_container_element(lt)
            _erased_r = _array_container_element(rt)
            arr_t = lt if isinstance(lt, CppArrayType) else \
                (rt if isinstance(rt, CppArrayType) else None)
            if arr_t is None and (_erased_l is not None or _erased_r is not None):
                elem = _promote(_erased_l if _erased_l is not None else lt,
                                _erased_r if _erased_r is not None else rt)
                if elem is None:
                    return None
                # The shape is the association's, i.e. a run-time fact.
                return CppArrayType(element_type=elem, extents=[],
                                    is_assumed_shape=True)
            if arr_t is not None:
                # Fortran whole-array arithmetic: element-wise, result keeps
                # the array shape; element kind follows scalar promotion.
                elem_l = lt.element_type if isinstance(lt, CppArrayType) \
                    else (_erased_l if _erased_l is not None else lt)
                elem_r = rt.element_type if isinstance(rt, CppArrayType) \
                    else (_erased_r if _erased_r is not None else rt)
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
                    is_assumed_rank=arr_t.is_assumed_rank,
                    view_base=arr_t.view_base,
                )
            # A scalar POINTER/ALLOCATABLE operand is a DESCRIPTOR; arithmetic
            # on it reads the pointee (the runtime's implicit conversion), so
            # the result kind is the pointee's.  Without this the descriptor
            # type promoted to nothing and the whole expression stayed untyped
            # (H008 on ``func(.true.) + 1`` where the function result is an
            # ALLOCATABLE integer — gap_dg_allocatable_scalar_5).
            if lt is not None and is_scalar_descriptor_type(lt):
                lt = _descriptor_element_type(lt)
            if rt is not None and is_scalar_descriptor_type(rt):
                rt = _descriptor_element_type(rt)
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
        # equivalence operators yield LOGICAL — and, like every intrinsic
        # operator, ELEMENT by element (F2018 10.1.5): an operand that is an
        # ARRAY makes the result an array of that shape.  Answering a scalar
        # here typed ``c < "iii"`` (``c`` a rank-1 array) as one LOGICAL, so
        # every consumer that asks "is this expression an array?" said no and
        # the whole mask went into a one-element container (measured:
        # gap_dg_maxloc_4's mask ``[c < "iii"]``).
        _logical = CppFundamentalType(F2C_LOGICAL_CTOR, self._flags.int_width)
        lt = self._resolve(expr.left)
        rt = self._resolve(expr.right)
        _arr = lt if isinstance(lt, CppArrayType) else \
            (rt if isinstance(rt, CppArrayType) else None)
        if _arr is not None:
            return CppArrayType(
                element_type=_logical,
                extents=list(_arr.extents),
                lower_bounds=list(_arr.lower_bounds),
                is_c_array=_arr.is_c_array,
                is_assumed_size=_arr.is_assumed_size,
                is_assumed_shape=_arr.is_assumed_shape,
                view_base=_arr.view_base,
            )
        return _logical

    def _unary_type(self, expr: HirUnaryOp) -> Optional[CppType]:
        if expr.op in ("-", "+"):
            return self._resolve(expr.operand)
        if expr.op == ".NOT.":
            return CppFundamentalType(F2C_LOGICAL_CTOR, self._flags.int_width)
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
            # ``NULL([mold])`` is the disassociated POINTER of the MOLD's
            # type and type parameters (F2018 16.9.124), so it is typed from
            # the mold's DECLARED type — the descriptor a POINTER object is
            # recorded with, not the value a bare reference to it unfolds to.
            # A reference whose result is DISCARDED is still an ACTUAL, and a
            # generic resolved by its actuals' types cannot place an untyped
            # one: ``tt(null(l))`` against the pointer specifics left the
            # whole reference unresolved -> H008 (gap_dg_pr21177).
            _t = self._null_intrinsic_type(expr)
            if _t is not None:
                return _t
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
            # The element-wise generics whose result is their VALUE
            # operand's type/kind (HYPOT, the Bessels, SCALE, ...) — same
            # reason once more: such a call is routinely written as another
            # call's ACTUAL, and a generic interface selects its specific by
            # the actuals' types.
            _t = self._operand_type_intrinsic_type(expr)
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
        # A call THROUGH a procedure dummy/pointer: the callee is the DUMMY's
        # interface, and that declaration states the result type (F2018
        # 15.4.3.2).  Answered from the published interface authority — the
        # same one the lowering reads — so a ``class(*), pointer`` result is
        # not typed REAL off the dummy's letter.
        _psym = self._symbol(expr.name.lower())
        _iface = getattr(_psym, 'proc_interface', '') if _psym is not None else ''
        # ``PROCEDURE(iface), POINTER :: f`` and a procedure DUMMY both call
        # THROUGH an interface, and ``iface`` may name a procedure of this
        # program (F2018 R1512: the interface is the named procedure's own).
        # Its result is then the interface's result, read from the SAME two
        # authorities a direct call to ``iface`` reads — the array-result
        # shape first (the ABI returns it through the hidden slot, so the
        # signature's return_type is only the ELEMENT type), then the
        # signature.  Reading only the symbol's own name left ``sum(f(2.,4.)
        # - triple(2.,4.))`` untyped (H008, gap_dg_proc_ptr_18): ``f`` is no
        # function of the program, so neither table had an entry under it.
        if _iface:
            _iface_shape = (self._ctx.array_result_shapes or {}).get(_iface)
            if isinstance(_iface_shape, CppArrayType):
                return _iface_shape
            _iface_sig = (self._ctx.callee_signatures or {}).get(_iface)
            if _iface_sig is not None:
                _iface_ret = _iface_sig.get("return_type")
                if _iface_ret is not None:
                    return None if is_void_cpp_type(_iface_ret) else _iface_ret
        _iface_ft = (self._ctx.iface_return_types or {}).get(_iface) \
            if _iface else None
        if _iface_ft:
            from src.type_mapping import FortranType, fortran_to_cpp_type
            _mapped = fortran_to_cpp_type(
                FortranType.from_decl(_iface_ft, 0, 0), self._flags)
            if _mapped is not None:
                return _mapped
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
                                          self._flags.int_width)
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
            return CppNamedType(name=self._emitted_type_name(expr.name.lower()))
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
            expr.name.lower(), self._flags.int_width, self._flags.real_width)

    def _null_intrinsic_type(self, expr: HirFunctionCall) -> Optional[CppType]:
        """Result type of the ``NULL([mold])`` intrinsic, or ``None``.

        F2018 16.9.124: the result is a disassociated POINTER whose type and
        type parameters are the MOLD's.  This pass therefore answers with the
        mold's DECLARED type — for a POINTER/ALLOCATABLE object that is the
        descriptor the symbol table records (``f2c::scalar_ptr<T>``), which is
        exactly the type a ``procedure(iface)``-style pointer dummy is
        compared against.

        Only a bare NAME is modelled: with no mold the standard leaves the
        type to be determined by the context, which this pass cannot see, and
        a mold that is itself an expression would need the pointer constructor
        built around its value type.  Those stay untyped — never guessed.
        """
        if (expr.name or "").upper() != "NULL" or not expr.args:
            return None
        mold = getattr(expr.args[0], 'expr', None)
        if not isinstance(mold, HirVariable) or not mold.name:
            return None
        sym = self._symbol(mold.name.lower())
        if sym is None:
            return None
        return getattr(sym, 'cpp_type', None)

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
        if selector is None and len(positional) > 1 \
                and (expr.name or "").upper() != "CMPLX":
            # CMPLX's second positional is the IMAGINARY PART, not a KIND
            # selector (F2018 16.9.45); every other conversion's second
            # positional is its KIND.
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
        elif family == "COMPLEX":
            # ``CMPLX(x[, y])`` with no KIND: the result is COMPLEX with the
            # kind of the arguments (F2018 16.9.45).  Read the first
            # argument's own type — the same channel every other
            # operand-typed question uses — and default only when it is not
            # answerable.
            _a0 = positional[0] if positional else None
            _t0 = getattr(_a0, 'cpp_type', None)
            _sz = getattr(_t0, 'size', None)
            width = _sz if isinstance(_sz, int) and _sz > 0 \
                else self._flags.real_width
        else:
            width = (self._flags.int_width if family == "INTEGER"
                     else self._flags.real_width)
        if family == "COMPLEX":
            from src.type_mapping import fortran_to_cpp_type
            from src.ast_nodes import FortranType
            return fortran_to_cpp_type(
                FortranType.from_decl("COMPLEX", width, 0), self._flags)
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
        t = self._promoted_arg_type(expr)
        if isinstance(t, CppStringType):
            return t
        # A CHARACTER reduction is typed by its own rule: every argument is
        # CHARACTER (F2018 16.9.135 requires it) and the result's LENGTH is
        # the longest argument's, since the operands compare after blank
        # padding to their common length (10.1.5.2.1).  ``_promote`` cannot
        # state that — it folds the numeric kind rules and answers None for
        # CHARACTER — so ``MIN("", " ")`` stayed untyped, its hidden length
        # slot carried 0, and the padded comparison reported the empty string
        # (measured: gap_dg_minmax_char_1 STOP 19).
        #
        # An argument whose length is not a compile-time fact leaves the
        # run-time marker (length 0), which is what the ABI's hidden length
        # slot then obtains at run time.  A CHARACTER LITERAL is the one
        # operand whose zero length IS a fact (``""``), so it is read from
        # its type instead of being taken as unknown.
        from src.hir.nodes import HirLiteral as _HirLit
        arg_types = []
        for a in expr.args:
            e = getattr(a, 'expr', None)
            at = getattr(e, 'cpp_type', None)
            if at is None and e is not None:
                at = self._resolve_expr(e)
            if not isinstance(at, CppStringType):
                return t
            arg_types.append((at, isinstance(e, _HirLit)
                              and (getattr(e, 'lit_type', '') or '').upper()
                              == "CHARACTER"))
        if not arg_types:
            return t
        length = 0
        for at, is_literal in arg_types:
            if not isinstance(at.length, int) \
                    or (at.length <= 0 and not is_literal):
                length = 0
                break
            length = max(length, at.length)
        return CppStringType(length=length,
                             char_kind=getattr(arg_types[0][0], 'char_kind', 1))

    def _operand_type_intrinsic_type(self, expr: HirFunctionCall
                                     ) -> Optional[CppType]:
        """Result type of an intrinsic whose result is its VALUE operand's.

        The element-wise numeric generics (``intrinsics.
        OPERAND_TYPE_INTRINSICS`` — HYPOT, the inverse hyperbolics, the
        Bessels, SCALE/FRACTION/SET_EXPONENT, ...) take the type and kind of
        the value operand (F2018 16.9), which is ``_promote`` folded over
        the arguments for the same reason as the reductions: an ORDER or a
        count is of default integer kind and never dominates.  Answering it
        is what lets a reference written INSIDE another call be matched
        against a generic interface's specific dummies
        (``check(hypot(x8,y8))``, gap_dg_hypot_1).
        """
        from src.intrinsics import OPERAND_TYPE_INTRINSICS
        if expr.name.upper() not in OPERAND_TYPE_INTRINSICS:
            return None
        return self._promoted_arg_type(expr)

    def _promoted_arg_type(self, expr: HirFunctionCall) -> Optional[CppType]:
        """``_promote`` folded over the call's typed arguments, or None.

        An argument that cannot be typed makes the whole answer untypable
        rather than guessed, so a case the model does not cover keeps the
        pre-existing flat-table behaviour instead of silently changing
        helper.
        """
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
          (``ARRAY_SCALAR_INQUIRY_INTRINSICS``) — ``SIZE``;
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
                                    ARRAY_REDUCTION_INTRINSICS,
                                    ARRAY_TRANSFORM_INTRINSICS,
                                    ARRAY_TRANSFORM_SCALAR_SOURCE,
                                    ARRAY_INQUIRY_ARRAY_INTRINSICS,
                                    MOLD_TYPED_TRANSFORM_INTRINSICS,
                                    RANK_INQUIRY_INTRINSICS)
        name = (expr.name or "").upper()
        keyword_pairs = getattr(expr, 'keyword_args', None) or ()
        if name in RANK_INQUIRY_INTRINSICS:
            # ``RANK(ARRAY)`` — the operand's own rank as a default-kind
            # INTEGER (F2018 16.9.157).  It has one dummy and no KIND
            # selector, and its result type is a property of the OPERAND, so
            # the scalar answer here is exact.
            return (CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
                    if len(expr.args) == 1 else None)
        if name in MOLD_TYPED_TRANSFORM_INTRINSICS:
            return self._mold_typed_transform_type(
                expr, MOLD_TYPED_TRANSFORM_INTRINSICS[name])
        if name in ARRAY_REDUCTION_INTRINSICS:
            return self._array_reduction_type(
                expr, ARRAY_REDUCTION_INTRINSICS[name])
        if name in ARRAY_INQUIRY_ARRAY_INTRINSICS:
            return self._array_inquiry_array_type(
                expr, ARRAY_INQUIRY_ARRAY_INTRINSICS[name])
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
            return CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
        rule = ARRAY_TRANSFORM_INTRINSICS.get(name)
        if rule is None:
            return None
        # A call whose actuals are written by KEYWORD binds them by NAME
        # (F2018 15.5.2.4), while the rule tables identify an argument by
        # POSITION.  The association comes from the intrinsic's own dummy
        # names (``intrinsics.ARRAY_TRANSFORM_DUMMY_NAMES``), so the rules
        # below read the same slots they read for a positional call —
        # without it a keyword call stayed untyped, and an untyped array
        # actual made a section assignment fall back to a per-ELEMENT loop
        # that then applied the transform to one element (measured:
        # gap_dg_eoshift_3).
        _ordered = self._intrinsic_dummy_order(expr, name)
        if _ordered is None:
            return None
        # A KIND selector fixes a result width that is part of the identity a
        # generic matcher compares, and this rule does not read it — the same
        # choice SIZE/COUNT and the array inquiries make.  The reductions are
        # the family that HAS one (F2018 16.9.130's KIND), so the check is
        # stated for the call rather than per entry.
        if any(str(n).lower() == "kind"
               for (n, _i) in (getattr(expr, 'keyword_args', None) or ())):
            return None
        element = self._array_source_element_type(
            _ordered, allow_scalar=name in ARRAY_TRANSFORM_SCALAR_SOURCE)
        if element is None:
            return None
        rank = self._array_result_rank(_ordered, rule)
        if rank is None:
            return None
        if rank == 0:
            # A SCALAR result (`matmul(vector, vector)`): the element type
            # IS the result type.
            return element
        return CppArrayType(element_type=element, extents=["0"] * rank,
                            is_assumed_shape=True)

    def _intrinsic_dummy_order(self, expr: HirFunctionCall,
                               name: str) -> Optional[HirFunctionCall]:
        """*expr* with its actuals permuted into the intrinsic's DUMMY order.

        A keyword actual binds by NAME, a positional one by slot (F2018
        15.5.2.4), and the rule tables read positions — so the two spellings
        are unified HERE, once, by the association the call itself carries
        (``keyword_args``: ``(dummy_name, arg_index)`` pairs).  An intrinsic
        with no dummy-name entry, a keyword that is not one of its dummies, or
        an actual the association cannot place answers ``None``: the caller
        then leaves its result untyped rather than reading the wrong slot.

        The node is returned unchanged when the call has no keywords at all,
        which is the common case.
        """
        from src.intrinsics import (ARRAY_REDUCTION_INTRINSICS,
                                    ARRAY_TRANSFORM_DUMMY_NAMES)
        # The reduction family states its dummies beside its rank rule, so
        # the two tables are read through ONE lookup here instead of the
        # names being written a second time.
        dummies = (ARRAY_TRANSFORM_DUMMY_NAMES.get(name)
                   or (ARRAY_REDUCTION_INTRINSICS.get(name) or (None, None))[1])
        pairs = list(getattr(expr, 'keyword_args', None) or ())
        if not pairs:
            return expr
        if not dummies:
            return None
        slots: List[Any] = [None] * len(dummies)
        taken = set()
        for kw, idx in pairs:
            k = str(kw).upper()
            if k not in dummies or idx >= len(expr.args) or idx < 0:
                return None
            pos = dummies.index(k)
            slots[pos] = expr.args[idx]
            taken.add(idx)
        # Positional actuals fill the remaining slots in written order.
        rest = [a for i, a in enumerate(expr.args) if i not in taken]
        for i, a in enumerate(rest):
            while i < len(slots) and slots[i] is not None:
                i += 1
            if i >= len(slots):
                return None
            slots[i] = a
        ordered = [s for s in slots if s is not None]
        return HirFunctionCall(name=expr.name, args=ordered,
                               is_intrinsic=expr.is_intrinsic,
                               cpp_intrinsic_name=expr.cpp_intrinsic_name,
                               cpp_type=expr.cpp_type)

    def _array_inquiry_array_type(self, expr: HirFunctionCall,
                                  rule: Any) -> Optional[CppType]:
        """Result type of an inquiry that returns an INTEGER array.

        *rule* is the ``ARRAY_INQUIRY_ARRAY_INTRINSICS`` value — the RANK rule
        the standard states for that inquiry, described on the table.  The
        OPERAND's rank is the one fact the rule needs and it is the typed
        HIR's (``self._resolve``), never a re-derivation from the source
        spelling.

        A KIND selector fixes a result width that is part of the identity a
        generic matcher compares, so a call carrying one stays untyped rather
        than being answered with the default width — the same choice
        ``_array_intrinsic_type`` makes for SIZE/COUNT.  Its POSITION differs
        per inquiry (SHAPE's is the second argument, the others' the third or
        fourth), so it is read as "an argument beyond the ones this table
        states", not by a single fixed index.
        """
        kind, fixed = rule
        keyword_pairs = getattr(expr, 'keyword_args', None) or ()
        if any(str(n).lower() == "kind" for (n, _i) in keyword_pairs):
            return None
        # (positional KIND slot, one past the last argument this rule reads)
        _first_beyond = {"always": 1, "dim": 2, "dim_reduce": 3}[kind]
        if len(expr.args) > _first_beyond:
            return None
        src = expr.args[0] if expr.args else None
        src = getattr(src, 'expr', None)
        t = self._resolve(src) if src is not None else None
        if not isinstance(t, CppArrayType):
            return None
        rank = len(t.extents or [])
        dim_present = any(str(n).lower() == "dim"
                          for (n, _i) in keyword_pairs) \
            or (kind != "always" and len(expr.args) >= 2
                and kind == "dim_reduce"
                and self._actual_is_dim(expr.args[1])) \
            or (kind == "dim" and len(expr.args) >= 2)
        if kind == "dim" and dim_present:
            return CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
        if kind == "dim_reduce" and dim_present and rank <= 1:
            return CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
        out_rank = fixed
        if kind == "dim_reduce" and dim_present:
            # The DIM reduction of a rank-N ARRAY keeps N-1 dimensions
            # (16.9.123's result is "of rank RANK(ARRAY)-1"), so the fixed
            # rank one is the DIM-ABSENT answer only.  Spelling it for both
            # declared a rank-1 container for a rank-2 result (measured:
            # gap_dg_maxloc_7's ``set(a(1,:,:), maxloc(a, dim=1))`` could not
            # convert arr<int,2> to arr<int,1>).
            out_rank = rank - 1
        return CppArrayType(element_type=CppFundamentalType(
                                F2C_INTEGER_CTOR, self._flags.int_width),
                            extents=["0"] * out_rank,
                            is_assumed_shape=True)

    def _array_reduction_type(self, expr: HirFunctionCall,
                              rule: Any) -> Optional[CppType]:
        """Result type of a reduction whose DIM changes its RANK.

        *rule* is the ``ARRAY_REDUCTION_INTRINSICS`` value: the result's
        ELEMENT rule and the dummy names, in the standard's order.  The RANK
        is the same rule ``MINVAL`` states — DIM absent gives a SCALAR, DIM
        present gives rank ``RANK(ARRAY)-1`` (F2018 16.9.45 and its siblings)
        — and both facts are read from the call's own association, never from
        a second table of positions.

        A KIND selector decides the result's WIDTH, which is part of the
        identity a generic matcher compares; it is not resolved here, so a
        call carrying one stays untyped rather than defaulting — the same
        choice ``_array_inquiry_array_type`` records.
        """
        element_rule, dummies = rule
        ordered = self._intrinsic_dummy_order(expr, (expr.name or "").upper())
        if ordered is None:
            return None
        written = [str(n).lower()
                   for (n, _i) in (getattr(expr, 'keyword_args', None) or ())]
        #: The KIND= actual, when the call states one.  It FIXES the result's
        #: width (F2018 16.9.109/16.9.189: COUNT/SIZE "of the kind type
        #: parameter KIND if it appears").  This used to return None here —
        #: "a call carrying one stays untyped rather than defaulting" — and an
        #: untyped call makes ``KIND(count(m, kind=1))`` fold to the FILE
        #: DEFAULT (4), so the assertion ``kind(...) /= 1`` failed
        #: (measured: gap_dg_zero_sized_8's ``kind(count(z>0, kind=1))``).
        #: Naming the kind is exactly what the standard says the result
        #: carries, so no default is being guessed.
        _stated_kind: Optional[int] = None
        # ``dummies`` holds the standard's dummy names in their FORTRAN
        # SPELLING (``("MASK", "DIM", "KIND")``), while ``written`` is
        # lowercased — so the membership test must compare the same way or it
        # is never true and a stated KIND silently keeps the default width.
        if any(str(d).lower() == "kind" for d in dummies) \
                and "kind" in written:
            _kw = {str(n).lower(): getattr(ordered, 'args', [])[i]
                   for (n, i) in (getattr(expr, 'keyword_args', None) or ())
                   if i < len(getattr(ordered, 'args', []) or [])}
            _kexpr = getattr(_kw.get("kind"), 'expr', None)
            _kval = None
            if _kexpr is not None:
                from src.hir.const_expr import eval_kind_constant as _ekc
                _kval = _ekc(_kexpr, self._ctx.global_symbols)
            if _kval not in (1, 2, 4, 8):
                # A kind this build has no INTEGER width for: stay untyped
                # rather than name a type that does not exist.
                return None
            _stated_kind = int(_kval)
        _args = list(getattr(ordered, 'args', None) or [])
        src = getattr(_args[0], 'expr', None) if _args else None
        t = self._resolve(src) if src is not None else None
        if not isinstance(t, CppArrayType):
            return None
        rank = len(t.extents or [])
        has_dim = "dim" in written or (
            len(_args) > 1 and "dim" not in written)
        # An ARRAY argument's rank is a compile-time fact; a reduction over a
        # rank-one array with DIM is a SCALAR, and so is a DIM-less one over
        # any rank.
        out_rank = 0 if (not has_dim or rank <= 1) else rank - 1
        element = self._reduction_element_type(element_rule, t,
                                              _stated_kind)
        if element is None:
            return None
        if out_rank == 0:
            return element
        return CppArrayType(element_type=element, extents=["0"] * out_rank,
                            is_assumed_shape=True)

    def _reduction_element_type(self, rule: str,
                                source: CppArrayType,
                                stated_kind: Optional[int] = None
                                ) -> Optional[CppType]:
        """The ELEMENT type a reduction's result carries, per its table rule.

        ``"source"`` keeps the ARRAY argument's own element (IALL/IANY/
        IPARITY: 16.9.86/16.9.90/16.9.143 fix the result as "of the same type
        and type parameters as ARRAY").  The others are the result types the
        standard states outright, each at the ARRAY's OWN kind — the width
        the operand's element carries, not the file default.
        """
        if rule == "source":
            return source.element_type
        _elem = source.element_type
        _w = getattr(_elem, 'size', 0) or self._flags.int_width
        if rule == "logical":
            # ALL/ANY's result is of type LOGICAL of the ARRAY's kind
            # (16.9.21/16.9.23).
            return CppFundamentalType(F2C_LOGICAL_CTOR,
                                      _w or self._flags.int_width)
        if rule == "integer":
            # COUNT's result is an INTEGER whose KIND the call may STATE
            # (F2018 16.9.45's KIND is the result's kind type parameter).
            # Without one it is the processor default INTEGER (16.9.45).
            return CppFundamentalType(F2C_INTEGER_CTOR,
                                      stated_kind or self._flags.int_width)
        if rule == "real":
            # NORM2's result is REAL of the ARRAY's kind (16.9.129), so a
            # COMPLEX array answers the REAL of the same component width
            # rather than the COMPLEX it holds.
            # Both complex widths name their storage size, and the REAL of
            # that kind is HALF it (a complex is two reals).  Asked through
            # the pair of spellings the ABI authority states, never by
            # slicing the name.
            if isinstance(_elem, CppFundamentalType) \
                    and _elem.name in (complex_ctor_name(4),
                                       complex_ctor_name(8)):
                _w = _w // 2
            return CppFundamentalType(F2C_REAL_CTOR, _w or self._flags.real_width)
        return None

    def _actual_is_dim(self, arg: Any) -> bool:
        """True when a POSITIONAL actual in MAXLOC/MINLOC's second slot is DIM.

        That slot is polymorphic — ``(ARRAY [, DIM [, MASK]])`` — so the
        position alone does not say which optional it is: ``maxloc(a, a > 1)``
        passes a MASK there.  The actual's TYPE is what the standard keys the
        question on (DIM is a scalar INTEGER; MASK is LOGICAL, scalar or
        conformable array), and it is already resolved by this pass, so it is
        the authority here too.  An argument with no usable type is answered
        ``False``: the MASK reading keeps the result's rank one (the shape
        the source's own assignment target expects in every modelled case)
        rather than a guessed DIM reduction.
        """
        from src.cpp_ir.cpp_types import CppFundamentalType as _CFT
        inner = getattr(arg, 'expr', None)
        t = self._resolve(inner) if inner is not None else None
        if isinstance(t, CppArrayType):
            t = t.element_type
        return isinstance(t, _CFT) and "INTEGER" in (t.name or "").upper()

    def _mold_typed_transform_type(self, expr: HirFunctionCall,
                                   mold_index: int) -> Optional[CppType]:
        """Result type of a transform whose type comes from its MOLD.

        ``TRANSFER(SOURCE, MOLD[, SIZE])`` has MOLD's type and type
        parameters (F2018 16.9.209) — that is the whole point of the MOLD
        argument.  With SIZE written the result is a rank-one array of SIZE
        elements, i.e. an ARRAY VALUE of that element type; without it the
        result is an ordinary value of MOLD's type.

        Typing this is what lets an element-wise intrinsic applied to the
        three-argument form be recognised as an ARRAY expression at all: an
        untyped call reads as a scalar, and the elemental expansion then
        hands its whole result to a scalar helper (measured:
        gap_dg_achar_4's ``iachar(transfer(s, "x", len(s)))``).
        """
        if mold_index >= len(expr.args):
            return None
        mold = getattr(expr.args[mold_index], 'expr', None)
        if mold is None:
            return None
        t = self._resolve(mold)
        if t is None:
            return None
        element = t.element_type if isinstance(t, CppArrayType) else t
        if element is None:
            return None
        _kw = {str(n).lower() for (n, _i) in (getattr(expr, 'keyword_args', None) or ())}
        has_size = len(expr.args) > mold_index + 1 or "size" in _kw
        if not has_size:
            # Without SIZE the result has MOLD's own shape (a SCALAR for a
            # scalar MOLD, which is how the two-argument form is written).
            return t
        return CppArrayType(element_type=element, extents=["0"],
                            is_assumed_shape=True)

    def _array_source_element_type(self, expr: HirFunctionCall,
                                   allow_scalar: bool = False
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

        *allow_scalar* is for the transforms whose SOURCE may have RANK 0
        (``intrinsics.ARRAY_TRANSFORM_SCALAR_SOURCE``): there the result's
        element type IS the SOURCE's own type, so an array argument still
        unwraps and a scalar argument is answered as itself.
        """
        if not expr.args:
            return None
        arg = getattr(expr.args[0], 'expr', None)
        if arg is None:
            return None
        if isinstance(arg, HirArrayRef) and any(
                isinstance(i, (list, tuple)) for i in (arg.indices or [])):
            # A SECTION is an array expression, and ``_resolve`` answers an
            # ELEMENT reference's type for an array reference (the node may
            # select one element).  The element of the section is the element
            # of the BASE array, and the base's declared type is the symbol
            # table's answer — the same authority (F2018 9.5.3.2).
            base = self._symbol_type(arg.name) if arg.name else None
            return base.element_type if isinstance(base, CppArrayType) else None
        t = self._resolve(arg)
        if isinstance(t, CppArrayType):
            return t.element_type
        return t if allow_scalar else None

    def _array_expr_rank(self, expr: Any) -> Optional[int]:
        """RANK of an array EXPRESSION, as F2018 9.5.3.2 defines it.

        A whole array variable's rank is its declared rank, which the typed
        HIR states.  A SECTION (``b(:,1:7:2)``) is an array of its own whose
        rank is the number of its RANGED subscripts — a scalar subscript
        REMOVES that dimension (9.5.3.2.2) — so reading the declared rank of
        the name would answer the base's rank, not the section's, and reading
        its element type (which is what ``_resolve`` answers for an array
        reference, since the reference as a whole may select one element)
        answers none at all.

        ``None`` when the operand is not an array: the caller then leaves its
        result untyped rather than guessing.
        """
        if isinstance(expr, HirArrayRef):
            # A VECTOR subscript keeps its dimension (F2018 9.5.3.3): an
            # array-valued index selects a SEQUENCE, exactly as a triplet
            # does, so it is a section of the base's rank.  Counting only
            # triplets as "ranged" made ``a(:,v)`` rank ONE — the LHS of
            # ``c = matmul(a(:,v), b(v,:))`` read as a vector, the MATMUL
            # rank rule (F2018 16.9.127) answered rank one, and the emitted
            # call mixed a rank-1 answer with rank-2 operands
            # (gap_dg_inline_matmul_10).  One fold, shared with the lowering
            # that decides between ``.col()`` and the gather helper.
            from src.hir.subscripts import subscript_keeps_dimension
            ranged = [i for i in (expr.indices or [])
                      if subscript_keeps_dimension(i)]
            if ranged:
                return len(ranged)
            # No kept dimension: an ELEMENT reference, a scalar.
            return 0 if expr.indices else None
        if isinstance(expr, HirVariable) and expr.name:
            # A POINTER/ALLOCATABLE array's symbol carries the OWNING
            # DESCRIPTOR type (``f2c::ptr_array<T>``), whose C++ spelling has
            # no rank in it, so ``_resolve`` answers a template type and the
            # declared rank was lost.  The rank IS recorded — the symbol's own
            # ``dimensions`` (the declaration's spec) — and that is the same
            # authority every array-shape question in this pass reads, so
            # answering it here keeps ``RANK(ARRAY)`` and the rank of a
            # SECTION over it on one rule.  Measured: ``RESHAPE(S, SHAPE(p))``
            # on an ``integer, pointer :: p(:)`` stayed untyped, so lowering
            # emitted the historical 2-D overload and truncated the result to
            # 1x1 (gap_dg_pointer_assign_15).
            _sym = self._symbol(expr.name.lower())
            if _sym is not None and getattr(_sym, 'is_array', False) \
                    and _sym.dimensions:
                return len(_sym.dimensions)
            _ct = getattr(_sym, 'cpp_type', None) if _sym is not None else None
            if isinstance(_ct, CppTemplateType) and getattr(_ct, 'rank', 0) > 0:
                # The DECLARATION's rank, recorded on the rank-erased
                # descriptor type (``CppTemplateType.rank``) — the value
                # here is the ELEMENT type, so the container is not what
                # ``_resolve`` answers.
                return _ct.rank
        t = self._resolve(expr)
        if isinstance(t, CppTemplateType) and getattr(t, 'rank', 0) > 0:
            # A rank-erased container (``f2c::ptr_array<T>``) whose
            # declaration STATED its rank — the only structured answer, see
            # ``CppTemplateType.rank``.
            return t.rank
        if not isinstance(t, CppArrayType):
            return None
        return len(t.extents or [])

    def _array_value_element_count(self, expr: Any) -> Optional[int]:
        """How many ELEMENTS an array-constructor ac-value contributes.

        F2018 7.4.4.2: an ac-value that is an ARRAY contributes all of its
        elements, in array element order — a SCALAR contributes one.  This is
        the size half of what ``_array_expr_rank`` answers as a rank, and it
        is what a constructor's LENGTH sums (``(/dmmy, 2/)`` with ``dmmy(3)``
        is four long).

        ``None`` when the value is an array whose total size is not a
        compile-time fact (an assumed-shape or allocatable operand): the
        caller then refuses to name a length rather than guess one.
        """
        rank = self._array_expr_rank(expr)
        if rank == 0:
            return 1
        t = self._resolve(expr)
        if rank is None:
            # ``_array_expr_rank`` answers None both for "a scalar whose
            # declared type this pass cannot see" and for "not an array".
            # The typed HIR separates them: a non-array type IS a scalar.
            return 1 if t is not None and not isinstance(t, CppArrayType) \
                else None
        if isinstance(t, CppArrayType) and t.extents:
            total = 1
            for e in t.extents:
                try:
                    total *= int(str(e))
                except (TypeError, ValueError):
                    return None
            return total
        return None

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
        if _kind == "matmul":
            # F2018 16.9.127: MATRIX x MATRIX → rank two, one VECTOR operand
            # → rank one, VECTOR x VECTOR → scalar (rank zero).  Both ranks
            # are the typed HIR's, the authority every other rule here reads.
            if len(expr.args) < 2:
                return None
            ranks = []
            for a in expr.args[:2]:
                r = self._array_expr_rank(getattr(a, 'expr', None))
                if r is None or r == 0:
                    # An ELEMENT reference is not a MATMUL operand at all;
                    # leave the call untyped rather than name a rank for it.
                    return None
                ranks.append(r)
            if ranks == [2, 2]:
                return 2
            if ranks == [1, 1]:
                return 0
            return 1
        if index >= len(expr.args):
            return None
        arg = getattr(expr.args[index], 'expr', None)
        if arg is None:
            return None
        if _kind == "dim_reduce":
            # F2018 16.9.130 MINVAL / 16.9.146 MAXVAL: DIM selects the one
            # dimension reduced, so the result has rank RANK(ARRAY)-1 — and
            # a rank-one ARRAY (or an absent DIM) makes it a SCALAR.  The
            # DIM's PRESENCE is what changes the rank, never its value, so
            # it is read from the written argument list (positionally, or by
            # the ``DIM=`` keyword the dummy-order permutation already
            # resolved).  The operand's rank is the typed HIR's, like every
            # other rule here.
            r = self._array_expr_rank(arg)
            if r is None:
                return None
            has_dim = len(expr.args) > 1
            if not has_dim:
                return 0
            return r - 1 if r > 1 else 0
        if _kind == "arg":
            return self._array_expr_rank(arg)
        if _kind == "rank+1":
            # SPREAD inserts one result dimension (F2018 16.9.180), so
            # RANK(RESULT) = RANK(SOURCE)+1 — a compile-time fact, and a
            # SCALAR SOURCE (rank 0) still spreads to rank one.  Measured:
            # gfortran.dg/spread_scalar_source.f90's ``jj(2:10:2) =
            # spread(1, 1, 5)`` needs the result's ARRAYNESS — a strided
            # section assignment chooses between the scalar loop and the
            # positional array walk from this type, and an untyped SPREAD
            # made it emit ``jj(_lv_st) = <arr>``.
            r = self._array_expr_rank(arg)
            if r is not None:
                return r + 1
            t = self._resolve(arg)
            return 1 if t is not None else None
        if isinstance(arg, HirArrayConstructor):
            # The LENGTH of a compile-time SHAPE selector — F2018 7.4.4.2:
            # a constructor's length is the SUM of its ac-values' sizes, so
            # an ac-value that is itself an ARRAY contributes ITS ELEMENTS,
            # not one value.  ``(/dmmy, 2/)`` with ``dmmy(3)`` is therefore
            # length FOUR, and answering two emitted ``reshape<2>`` over a
            # four-element shape (measured: gap_dg_reshape_6's
            # ``f = reshape(fluxes, (/dmmy, 2/))``, a rank-4 result).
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
            total = 0
            for e in elements:
                n = self._array_value_element_count(e)
                if n is None:
                    return None
                total += n
            return total
        if isinstance(arg, HirFunctionCall):
            # A COMPUTED shape: the LENGTH of an inquiry whose result is an
            # array is still a standard rule when the inquiry states it
            # (``SHAPE(ARRAY)`` has extent RANK(ARRAY)).  The rule lives in
            # ``intrinsics.ARRAY_INQUIRY_RESULT_LENGTH`` — this pass reads it
            # rather than naming the inquiry, so the next inquiry with a
            # stated length is answered without touching this code.
            from src.intrinsics import ARRAY_INQUIRY_RESULT_LENGTH
            _rule = ARRAY_INQUIRY_RESULT_LENGTH.get((arg.name or "").upper())
            if _rule is None or _rule[0] != "arg_rank" \
                    or _rule[1] >= len(arg.args):
                return None
            src = getattr(arg.args[_rule[1]], 'expr', None)
            # The RANK of the inquiry's operand — ``_array_expr_rank`` is the
            # authority that answers it for every spelling (a bare name, a
            # section, an element), including the ones whose C++ type is a
            # DESCRIPTOR template rather than ``CppArrayType``.

            _r = self._array_expr_rank(src) if src is not None else None
            return _r
        # A SHAPE written as a NAMED ARRAY (``integer, dimension(3) :: shape``
        # … ``RESHAPE(a, shape, pad, order)``): its LENGTH is the result rank
        # (F2018 16.9.163: the result's shape is SHAPE, so RANK(RESULT) is
        # SIZE(SHAPE)), and for a declared array that length is a
        # compile-time fact of the DECLARATION — an explicit-shape extent.
        # The rule above answers only a compile-time CONSTRUCTOR; a plain
        # selector fell to ``None`` and left the whole RESHAPE untyped, which
        # surfaced as a compile failure rather than as H008 because lowering
        # cannot spell the result's rank either:
        #
        #   char_reshape_1.cpp:81: no matching function for call to
        #     'reshape(arr<fstring<9>>&, arr<int>&, arr<fstring<9>>&, arr<int>&)'
        #   (gap_dg_char_reshape_1; the call has no ``<R>`` because the
        #   lowering reads R from this very type)
        #
        # An ALLOCATABLE/POINTER shape has no declared extent and stays
        # unmeasured — the honest ``None`` rather than a guessed rank.
        if arg is not None and getattr(arg, 'name', None):
            _sym = (self._ctx.global_symbols.get((arg.name or '').lower())
                    if self._ctx.global_symbols is not None else None)
            _t = getattr(_sym, 'cpp_type', None) if _sym is not None else None
            from src.cpp_ir.cpp_types import CppArrayType as _CArrS
            if isinstance(_t, _CArrS) and _t.extents:
                _ext = _t.extents
                # Only a shape whose length is NOT deferred states its rank;
                # a deferred extent is spelled "0" by the declaration layer.
                if all(str(_d).strip().isdigit() and str(_d).strip() != "0"
                       for _d in _ext):
                    _prod = 1
                    for _d in _ext:
                        _prod *= int(str(_d).strip())
                    return _prod
        return None

    def _emitted_type_name(self, name: str) -> str:
        """The C++ struct name a Fortran type spelling denotes IN THIS UNIT.

        Two renames may sit between the spelling the source wrote and the
        name the struct is emitted under, and both are per scoping unit:
        a USE-rename alias (F2018 11.2.2 — the alias IS the declared
        entity), and a LOCAL-COLLISION rename (F2018 19.1 — a derived type's
        scope is its scoping unit, so a file may declare one spelling in
        several units and mean several types, and every definition but the
        survivor is emitted under a unit-derived name).

        ``ctx.local_type_renames`` is the same map ``TypeDeclPass`` builds the
        structs from and ``DeclResolutionPass`` spells a symbol's type with,
        so a constructor's value and the variable it initializes name ONE
        struct (gap_dg_transfer_simplify_2's ``mytype(i1, r1)`` in the unit
        whose ``mytype`` was renamed).
        """
        from src.abi.mangle import derived_type_name
        from src.hir.type_renames import rename_table
        cpp = derived_type_name((name or "").lower())
        key = (self._current_key[0], self._current_unit)
        # The table's key space is the emitted identifier (see
        # ``rename_table``), so the SOURCE spelling this caller holds is
        # translated once, here, and the answer is that identifier — the
        # values are already emitted names.
        return rename_table(self._ctx, key).get(cpp, cpp)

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

    def _complex_part_type(self, expr: HirMemberAccess) -> Optional[CppType]:
        """Type of a COMPLEX-PART designator (``z%re`` / ``z%im``), or None.

        F2018 R917: on a COMPLEX object ``%RE`` / ``%IM`` select the real or
        imaginary COMPONENT, whose type is a REAL of the COMPLEX's kind.  The
        runtime COMPLEX types have no member spelled ``re``/``im``
        (``runtime/common.h`` stores ``r``/``i``), which is why the derived-
        type member table cannot answer this and the reference used to stay
        untyped (H008).

        The member NAMES and the component width are read from
        ``src.intrinsics`` — the authority the lowering reads for the same
        mapping — so the type and the emitted field cannot disagree.
        """
        from src.intrinsics import COMPLEX_PART_FIELDS, complex_part_type
        if (expr.member or "").lower() not in COMPLEX_PART_FIELDS:
            return None
        target = expr.target
        if isinstance(target, HirArrayRef) and any(
                isinstance(i, (list, tuple)) for i in target.indices):
            # A SECTION base ``c(2:n,:)%re``: the reference carries the
            # base's rank and shape (F2018 9.7.2 / R917), so the base type is
            # the ARRAY the symbol declares, not the element this pass
            # answers for a subscripted reference.  The rangeness test is the
            # one ``HirArrayRef.indices`` documents and every lowering site
            # uses.
            base = self._symbol_type(target.name)
        else:
            base = self._resolve(target)
        if base is None:
            return None
        if base is None:
            return None
        _inner = _descriptor_element_type(base)
        _bt: Any = _inner if _inner is not None else base
        base = _bt
        # A WHOLE-ARRAY part reference (``c%re`` on ``complex :: c(n)``) is an
        # ARRAY of the component type with the base's rank and shape (F2018
        # 9.7.2), not a scalar: the reference denotes a section of the base
        # object.  A section base (``c(2:n,:)%re``) is the same statement
        # about the section's own type.
        #
        # ``is_c_array`` does NOT make the base a scalar: it is the
        # declaration's STORAGE spelling (a raw C array), and the element
        # type is the same either way.  Excluding it left a PARAMETER array
        # whose shape is still the compile-time placeholder at this pass
        # (``complex, parameter :: z0(*)`` — ParamCollectPass fixes the
        # extent later) typed as the ARRAY, so ``z0%re`` found no complex
        # element and the H008 gate rejected the unit.
        is_array = isinstance(base, CppArrayType)
        elem = base.element_type if is_array else base
        if not is_complex_cpp_type(elem):
            return None
        _part = complex_part_type(getattr(elem, 'name', '') or '')
        if _part is None:
            return None
        real = CppFundamentalType(_part[0], _part[1])
        if not is_array:
            return real
        return CppArrayType(
            element_type=real, extents=list(base.extents),
            lower_bounds=list(base.lower_bounds),
            is_assumed_size=base.is_assumed_size,
            is_assumed_shape=base.is_assumed_shape)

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
            return CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
        if member != "kind":
            return None
        if is_complex_cpp_type(elem):
            return CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
        if is_integer_cpp_type(elem) or is_float_cpp_type(elem):
            return CppFundamentalType(F2C_INTEGER_CTOR, self._flags.int_width)
        return None

    def _member_value_type(self, expr: HirMemberAccess,
                           actuals: Optional[List[Any]] = None,
                           keyword_pairs: Any = ()
                           ) -> Optional[CppType]:
        """The type a member reference has AS A VALUE.

        A scalar POINTER/ALLOCATABLE component is a DESCRIPTOR in the object
        (``f2c::scalar_ptr<T>``) but the Fortran reference denotes its
        pointee: ``self%i = self%i + 1`` on an INTEGER pointer component is
        integer arithmetic on the target.  This is the same distinction
        ``_symbol_type`` already draws for a scalar POINTER/ALLOCATABLE
        NAME, applied to the member path — without it ``_promote`` has no
        rule for the descriptor and the expression stayed untyped -> H008
        (gap_dg_finalize_46).

        The DECLARED (descriptor) type stays available through
        ``_member_type``, which is what a consumer asking "is this member
        itself a descriptor" reads (``_note_descriptor_reach``).
        """
        t = self._member_type(expr, actuals, keyword_pairs)
        if is_scalar_descriptor_type(t):
            return _descriptor_element_type(t) or t
        # A SUBSCRIPTED member (``o%arr(i)``) denotes the part the subscripts
        # select, not the whole member: one scalar subscript reduces one
        # dimension (F2018 9.5.3.1), exactly as it does for a plain array
        # reference.  Answering the DECLARED member type kept the rank, so an
        # element read compared as an ARRAY — no operator specific could match
        # it (``prt_src.name(1) != "foo"``: ``varying_string[1]`` against a
        # ``type(varying_string)`` dummy, measured on
        # gap_dg_allocate_with_source_24).
        if isinstance(t, CppArrayType) and expr.indices:
            dims = len(t.extents or [])
            for _i in expr.indices:
                if isinstance(_i, (list, tuple)):
                    continue                       # a triplet keeps its rank
                if isinstance(self._resolve(_i), CppArrayType):
                    continue                       # a vector subscript keeps it
                dims -= 1
            elem: Any = t
            while isinstance(elem, CppArrayType):
                elem = elem.element_type
            if dims <= 0:
                return elem
            return CppArrayType(element_type=elem,
                                extents=["1"] * dims,
                                lower_bounds=["1"] * dims)
        return t

    def _part_ref_type(self, expr: HirMemberAccess,
                       member_type: CppType) -> CppType:
        """The type a member access DENOTES, given what it denotes.

        A WHOLE-ARRAY part reference (``a%c`` on an array ``a``, F2018 9.7.2)
        denotes an ARRAY of the component type with the base's rank and
        shape; an ordinary member access denotes the component itself.  The
        answer has to be the array here, not the component: the expression's
        type is what every consumer reads, and one of them recognises a
        vector subscript by its INDEX being array-valued
        (``used(outputs%signal_number)``) — answering the scalar component
        type made that index read as a scalar and the gather lower as
        element access (gap_dg_derived_comp_array_ref_1).

        The shape is stated as one open dimension: the runtime view that
        implements the reference (``part_ref_view``) walks the base FLAT, in
        column-major order, whatever its rank.
        """
        if not getattr(expr, 'part_ref_of_array', False):
            return member_type
        return CppArrayType(element_type=member_type, extents=[':'])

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
            # A COMPLEX-part designator (``z%re``) is the same kind of
            # question about the TARGET's type, and equally outside the
            # derived-type table: a Fortran complex has no ``re`` member.
            _part = self._complex_part_type(expr)
            if _part is not None:
                return _part
            return self._type_param_inquiry(expr)
        member = (expr.member or "").lower()
        declared = self._struct_member_types.get(sname, {})
        if member in declared:
            return self._part_ref_type(expr, declared[member])
        # EXTENDS (F2018 7.5.1): a child object CONTAINS the parent
        # component, so every component of the parent is a component of the
        # child, reachable through the chain the emitter spells
        # (``child.parent.<member>``).  The declared type's own table is the
        # authority for WHICH type that is; the walk follows it as far as the
        # extensions go.
        chain = self._extends_chain(sname)
        for depth, parent in enumerate(chain):
            declared = self._struct_member_types.get(parent, {})
            if member in declared:
                # The emitter nests the containment as
                # ``child.parent.<member>``, so the chain recorded is the one
                # the lowering spells: parents from the nearest to *parent*.
                expr.inherited_chain = list(chain[:depth + 1])
                return self._part_ref_type(expr, declared[member])
            # A type-bound procedure is INHERITED the same way a component is
            # (F2018 7.5.1: the parent's bindings are bindings of the child,
            # and a child may override one — which its own table above already
            # answered).  ``o%add(...)`` on a CHILD object therefore calls the
            # parent's binding, reached through the parent component.
            # inherited binding recorded above, so the call spells the same
            # parent chain the type says.
            if member in self._struct_bindings.get(parent, {}):
                expr.inherited_chain = list(chain[:depth + 1])
        # The name is not a data member: it may be a TYPE-BOUND PROCEDURE of
        # the declared type (``o%failed()``), whose declared type is the
        # bound procedure's result type.  Fortran resolves a member access
        # against the type's own declaration, so members and bindings are
        # looked up in the same place — never in a name-keyed side table.
        _binding_type = sname
        binding = self._struct_bindings.get(sname, {}).get(member)
        if binding is None and getattr(expr, 'inherited_chain', None):
            _binding_type = expr.inherited_chain[-1]
            binding = self._struct_bindings.get(_binding_type, {}).get(member)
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
            _ats = ([self._resolve(a) for a in actuals] if actuals is not None
                    else [self._resolve(i) for i in (expr.indices or [])
                          if isinstance(i, HirExpr)])
            target = select_generic_target(
                binding, self._struct_bindings.get(_binding_type, {}),
                _ats,
                self._ctx.callee_signatures, keyword_pairs,
                extends=self._struct_extends) or ''
        # The procedure the reference calls is recorded on the node in BOTH
        # cases, not only for a generic: ``bound_target`` is the answer to
        # "which procedure does ``o%b`` reach", and the binding's own target
        # answers it directly.  A consumer that must know the reference IS a
        # call and WHICH procedure it calls — the call-target scan that emits
        # fallback declarations — has no other authority: the member name is
        # all the node carries otherwise, and for a renamed or NOPASS binding
        # it is not the procedure's name at all.
        #
        # A CALL-statement designator is typed TWICE: ``_resolve_designator``
        # resolves it from the call's own actuals (the authority for a
        # GENERIC binding — F2018 15.5.2.4), and the ordinary descent below
        # visits the same node again with NO actuals, where the selection can
        # only answer ``None``.  Answering "cannot resolve" is not a
        # correction of the earlier answer, so an empty result never erases
        # one: the visit that HAD the actuals is the one that decided
        # (measured: ``call h%put(a)`` with the array specific selected, then
        # cleared, so the lowering emitted ``h.put`` as a member).
        if target or not getattr(expr, 'bound_target', ''):
            expr.bound_target = target
        # Whether the reference injects a passed-object argument is the same
        # binding's other half (F2018 R447), and the count of this
        # reference's ABI slots needs it: the lowering reads ``nopass`` from
        # the binding, so a consumer that only has the node must be given the
        # answer rather than assuming the object is always there.
        #
        # It is the SPECIFIC's answer, never a GENERIC's: a generic binding
        # names its specifics and states no ``PASS``/``NOPASS`` of its own, so
        # reading it said "the object is passed" for a ``nopass`` specific and
        # every consumer counted one slot too many (measured:
        # gap_dg_constructor_6's ``o % rational_t(x)``).  ``binding_reaching``
        # is the shared resolution — the lowering reads the same one, so the
        # two cannot disagree about this reference.
        from src.hir.bindings import binding_reaching as _br
        _spec = _br(binding, target,
                    (self._struct_bindings or {}).get(_binding_type, {}))
        expr.bound_nopass = bool(getattr(_spec, 'nopass', False))
        return self._binding_result_type(target, _spec)

    def _binding_result_type(self, target: str,
                             binding: Any = None) -> Optional[CppType]:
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
        # An ARRAY-VALUED bound procedure: its result is an ARRAY, and the
        # signature's ``return_type`` is only the result's ELEMENT type (the
        # ABI returns arrays through the hidden slot).  Answering the element
        # alone typed ``a%arr_function()`` as a SCALAR, so an index written
        # with it — ``identity(a%arr_function())``, a vector subscript — was
        # read as an element access (measured: gfortran.dg/associate_74.f90).
        # Same authority and same order as ``_call_type``'s array-result
        # check.
        _arr_shape = (self._ctx.array_result_shapes or {}).get(target)
        if isinstance(_arr_shape, CppArrayType):
            return _arr_shape
        sig = (self._ctx.callee_signatures or {}).get(target)
        if sig is None:
            # A DEFERRED binding (``procedure (iface) :: name``) binds to NO
            # procedure of this code: the implementor is chosen at run time.
            # Its interface statement is then the only declaration of the
            # result type (F2018 15.4.3.2, the same authority a call through a
            # ``procedure(iface)`` dummy reads), so the reference is typed
            # from it.  Consulting the call table first keeps a bound target
            # authoritative when one exists.
            iface = (getattr(binding, 'iface', '') or '') if binding else ''
            ft = (self._ctx.iface_return_types or {}).get(iface) if iface else None
            if ft:
                from src.type_mapping import FortranType, fortran_to_cpp_type
                mapped = fortran_to_cpp_type(
                    FortranType.from_decl(ft, 0, 0), self._flags)
                if mapped is not None:
                    return mapped
            # An interface that is KNOWN but records no result type is a
            # SUBROUTINE — the result type is only written for a function
            # (``proc_return_types``).  Answering void keeps the reference
            # resolved: a deferred binding of a subroutine is a real call
            # whose value is nothing, and None would tell the gate the
            # opposite (gap_dg_typebound_proc_25).
            if iface and iface in (self._ctx.iface_param_types or {}):
                return CppFundamentalType("void", 0)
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
            # Unwrap BOTH wrappers, in whichever order they nest: an ARRAY of
            # a polymorphic element is ``CppArrayType`` around the
            # tag-carrying descriptor (``f2c::poly_array<class_desc<t>>``),
            # and its components are the DECLARED type's (F2018 7.5.1), so
            # ``p%i`` on a ``class(t) :: p(:)`` reaches ``t`` through both.
            # Stopping after one unwrap left the struct name unanswerable and
            # the whole member reference untyped, which the H008 gate then
            # rejected (measured: gap_dg_PR100103's ``bar_p%i``).
            while t is not None:
                if isinstance(t, CppArrayType):
                    t = t.element_type
                    continue
                _inner = _descriptor_element_type(t)
                if _inner is t:
                    break
                t = _inner
            if isinstance(t, CppNamedType):
                return t.name
            return None

        if isinstance(target, (HirVariable, HirArrayRef)):
            # A whole ARRAY of a derived type is still a derived-type object
            # for member resolution: this asks WHICH struct, and ``_struct_of``
            # already unwraps an array to its element.  The symbol's resolved
            # type may be a CONTAINER (``f2c::arr<t,N>``) or a plain
            # ``CppArrayType``; both answer the element struct.
            t = self._symbol_type(target.name)
            if isinstance(t, CppArrayType):
                return _struct_of(t)
            _el = _descriptor_element_type(t)
            if isinstance(_el, CppArrayType):
                return _struct_of(_el)
            return _struct_of(t)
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
