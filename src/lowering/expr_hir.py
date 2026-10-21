"""
HIR expression lowering: HIR expression nodes → CppExpression nodes.

Replaces ``_hir_expr_str`` / ``_hir_literal_str`` in ``LowerToCppIRPass``.
All functions are pure — context is passed explicitly via ``LowerContext``,
never via mutable instance state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import (TYPE_CHECKING, Callable, Dict, List, Optional, Any, Set,
                    Tuple, TypeGuard, TypedDict, Union)
import re

if TYPE_CHECKING:
    from src.hir.nodes import (  # annotations only (audit round 9 F4)
        HirExpr, HirSymbol, HirArrayRef, HirSubstringRef,
        HirBinaryOp, HirUnaryOp, HirFunctionCall, HirLiteral,
        HirImpliedDo, HirMemberAccess, HirVariable, HirCallArg,
        HirArrayConstructor,
    )

from src.cpp_ir.expressions import (
    CppExpression, CppLiteral, CppVariableRef,
    CppF2CArg, CppBinaryOp, CppUnaryOp, CppFunctionCall,
    CppF2CAbiCall, CppArrayRef, CppStringLiteral,
    CppMemberAccess, CppSubstringRef, CppSliceRef, CppSliceRange,
    CppInitializerList, CppParenExpr, CppDataRef, CppAddrOf, CppDeref, CppPtrAdd,
    CppReinterpretCast, CppFortranArrayRef, CppFunctionPtrCall,
    CppCommaExpr, CppLambdaExpr, CppPtrDeref, CppMethodCall,
    CppTemplateInstantiation, is_one_literal,
    OP_CALL, FLAT,
)
from src.cpp_ir.nodes import CppStatement  # type-checking only (annotation)
from src.cpp_ir.cpp_types import (
    CppStringType, CppFundamentalType, CppType, CppArrayType as _CAT,
    CppTemplateType, CppNamedType, KIND_PTR_ARRAY, is_void_cpp_type,
    is_integer_cpp_type, is_numeric_fundamental_cpp_type,
    is_scalar_descriptor_type, is_complex_cpp_type, is_float_cpp_type,
)
from src.abi.mangle import safe_ident as _safe_ident
from src.abi.call_lowering import pack_descriptor_slice as _pack_descriptor_slice
from src.intrinsics import runtime_name as _rn, \
    intrinsic_module_constant_ref, ELEMENTAL_ARRAY_IMPLIED_DO, \
    ELEMENTAL_INTRINSICS, FORTRAN_INTRINSIC_TO_C, \
    SHAPE_INQUIRY_INTRINSICS
from src.type_mapping import (hollerith_type_name, hollerith_chars,
                              f2c_len_type_name, int_type_name,
                              split_literal_kind_suffix,
                              module_array_is_farrs)
from src.abi.names import (int_cast_type_name, real_cast_type_name,
                           complex_ctor_name, default_int_type_name,
                           default_real_type_name, F2C_REAL_CTOR,
                           F2C_INTEGER_CTOR, retbuf_name as f2c_retbuf_name)
from src.hir.dim_expr import dim_bound_to_str, cpp_name_of
from src.hir.bindings import bound_target
from src.hir.owning import descriptor_element_type as _descriptor_element_type
from src.symbol_table import ScopedSymbolTable
from src.hir.const_expr import eval_kind_constant
# ``module_proc_owner`` / ``resolve_rename`` live in ``src/hir/proc_owner.py``
# (they are needed by a PASS — ``TypeDeclPass`` must spell the same code
# address for a procedure-pointer component's default initializer — and a
# pass may not import from this layer).  Imported here so every lowering
# call site keeps its existing import.
from src.hir.proc_owner import module_proc_owner, resolve_rename  # noqa: F401


# ═══════════════════════════════════════════════════════════════════
# LowerContext — pure data, no mutable state
# ═══════════════════════════════════════════════════════════════════

class ExternalModuleVarInfo(TypedDict, total=False):
    """One ``external_module_use`` record: a USE-imported module variable.

    Declared because every consumer (``external_module_var_ref``,
    ``_external_module_var_info_shadowed``, ``_lower_external_module_array``)
    reads the same three keys, and reading them off a bare ``Dict`` gave mypy
    nothing to check against: ``info.get("module")`` was ``Any``, so the
    perfectly well-typed ``symbols.lookup_in_unit(info.get("module"), ...)``
    failed on the *argument* type instead of on the real question.

    ``total=False``: the producer (ModuleUsePass) always writes ``module``,
    ``name`` and ``cpp_type``, but the hand-built own-module dicts at
    ``_lower_array_ref`` / ``_lower_substring_ref`` and the test fixtures
    legitimately omit the optional metadata.  The annotation describes what
    the record may carry, not what one particular producer happens to write.
    """

    module: str        # owning module (the USE-rename original's owner)
    name: str          # the variable's ORIGINAL (unrenamed) module-local name
    cpp_type: CppType  # declared shape: bare C array / descriptor / scalar
    is_parameter: bool
    # A USE-imported named constant reaches a use site in one of two shapes —
    # as a rendered C++ literal (the constant fold stated its value) or as the
    # name-free HIR EXPRESSION that states it (the fold could not, its residual
    # being a runtime call).  Both are read through this one field by the two
    # halves of the same decision (``_external_module_param_literal`` /
    # ``external_module_param_init_expr``); the union is what makes the two
    # shapes distinguishable to the type checker and not only at runtime.
    init_value: Optional[Union[str, HirExpr]]
    lit_type: str


@dataclass
class LowerContext:
    """Immutable context for HIR→CppIR expression lowering.

    All fields come from upstream analysis passes.  No mutation during lowering.
    """

    # ── Current unit identity ──
    unit_name: str = ""                     # lowercased Fortran unit name
    parent_unit_name: str = ""              # parent function name (for ENTRY context)
    # The HirUnit whose body is being lowered, for the declarations THIS unit
    # owns (see _unit_declared_cpp_type).  The symbol table cannot answer that
    # question: it keys a unit by NAME alone, so two same-named units in
    # different files share one dict and one declares for the other (R12).
    current_hu: Any = None
    result_name: str = ""                   # RESULT clause variable (empty if none)
    # The current unit's ARRAY-valued result variable — the body-local
    # ``f2c::arr`` VIEW the body writes through (``_array_result_view_init``),
    # named after the RESULT clause or, without one, after the function itself
    # (Fortran: the function name IS the result variable).  Empty when this
    # unit's result is not an array.  ``result_name`` cannot carry it: a
    # scalar ``_ret_<name>_`` slot and an array view are different objects, so
    # the name maps to two different C++ identifiers and the reference side
    # must be told which (see ``is_array_result_var``).
    array_result_var: str = ""
    entry_names: Set[str] = field(default_factory=set)  # ENTRY point names
    unit_param_names: Set[str] = field(default_factory=set)  # current unit's OWN signature params

    # ── Global knowledge ──
    # The scoped symbol table (``ScopedSymbolTable``), not a plain dict: every
    # lowering path reads it through the table's name-resolution API
    # (``get``/``lookup``/``lookup_current``/``is_dummy_param``/...).  The
    # annotation used to say ``Dict[str, Any]``, which hid both the table API
    # and the host-scope switching the lowering layer relies on.
    global_symbols: ScopedSymbolTable = field(default_factory=ScopedSymbolTable)
    contained_names: Set[str] = field(default_factory=set)  # CONTAINS subprogram names
    cray_pointer_names: Set[str] = field(default_factory=set)  # pointer vars carrying a pointee
    cray_pointee_names: Set[str] = field(default_factory=set)  # pointee var names (project-wide)
    cray_ptr_to_pointees: Dict[str, Set[str]] = field(default_factory=dict)  # pointer → {pointee names}
    own_module_vars: Dict[str, str] = field(default_factory=dict)  # own-module PUBLIC var → module name

    # ── ABI / type system ──
    int_width: int = 4
    real_width: int = 4
    # gfortran -finit-local-zero (opt-in): locals zero-init at declaration.
    # Default False = gfortran default = uninitialized locals.  ``None`` is
    # the per-file entry's "the command line did not say" — the state
    # ``flags_for_file`` resolves away against the global before it gets
    # here, so a value reaching this field is always True or False.
    finit_local_zero: bool | None = False
    fortran_compiler: str = "gfortran"

    # ── Pre-computed analysis data (populated by upstream passes) ──
    call_arg_counts: Dict[str, int] = field(default_factory=dict)
    call_arg_visible_counts: Dict[str, int] = field(default_factory=dict)
    call_arg_hidden_counts: Dict[str, int] = field(default_factory=dict)
    equiv_groups: list = field(default_factory=list)  # current unit's EQUIVALENCE groups
    assumed_char_returns: Set[str] = field(default_factory=set)
    # fn → the RESULT declaration's CHARACTER length specifier, as an HIR
    # expression in the DEFINING unit's scope (CharLenPass).  The hidden
    # result buffer of a CHARACTER-valued call lives at the CALL SITE, so
    # the caller renders this specifier against the actuals the same call
    # binds to the callee's dummies — the scalar analogue of
    # ``array_result_dims`` (see ``_char_ret_result_len_arg``).
    char_return_len_specs: Dict[str, Any] = field(default_factory=dict)
    array_result_functions: Set[str] = field(default_factory=set)
    array_result_shapes: Dict[str, _CAT] = field(default_factory=dict)  # fn → defining-side result CppArrayType
    # fn → the result's DECLARED HIR dims (ArrayResultPass).  A result extent
    # written in terms of the callee's own dummies cannot be rendered in the
    # caller's scope from ``array_result_shapes`` (that rendering names the
    # dummies); rendering these against the call's own actual bindings is
    # what lets the CALLER build the hidden result temp — see
    # ``_array_ret_dims` / ``array_layout(name_resolver=...)``.
    array_result_dims: Dict[str, list] = field(default_factory=dict)
    param_globals: List[tuple] = field(default_factory=list)  # (name, cpp_type, init_str, source_file, cpp_name)
    # The CURRENT unit's own PARAMETER name → rendered C++ constant, i.e. the
    # program-unit-scope companion of ``param_globals``
    # (``ctx.param_values_by_unit`` sliced for this unit, host scope included
    # the way ``global_symbols`` resolves).  A named constant is a compile-time
    # VALUE (F2018 19.3.1), so a consumer that must produce a constant
    # expression — a C++ ``case`` label, whose bounds Fortran also requires to
    # be constant expressions (11.1.3) — folds the name to its value through
    # ``resolve_hir_param_expr`` instead of emitting a reference to the
    # mutable ``static`` the constant is declared as (see
    # ``_build_unit_param_decls``).  Empty when the unit declares none.
    param_values: Dict[str, str] = field(default_factory=dict)

    # ── Assumed-char/array-return call materialization (expression context) ──
    # Per-body list of (temp_name, temp_type, call_expr[, init_expr])
    # registered while lowering a CHARACTER*(*) or array-valued function
    # return call without an assignment target.  The body lowerers
    # (_lower_body / _lower_hir_body) flush these as
    # [temp_decl, call_stmt] immediately before the enclosing statement.
    # (temp_name, temp_type, call_to_emit_or_None, init_expr) — see
    # _char_ret_prelude, the single consumer: the 3rd slot is emitted as a
    # statement and is None for an assumed-shape descriptor temporary (whose
    # construction is the 4th slot's initializer); the 4th is optional, so a
    # 3-element entry is the short form.
    pending_char_ret: List[Tuple[str, CppType, Optional[CppExpression],
                                 Optional[CppExpression]]] = field(default_factory=list)
    char_ret_temp_counter: int = 0  # snapshot of the pass-level counter (see
                                    # LowerToCppIRPass._temp_char_ret_counter)
    # HIR call NODE identity → the result-buffer temporary THIS statement
    # already materialized for it (``_lower_char_ret_call``, expression
    # context).  A CHARACTER*(*) call's value is a buffer the CALL SITE owns,
    # and Fortran evaluates that call ONCE — so a statement that must name the
    # value twice (the argument list and the callee's result-length specifier
    # both read it) reuses the one buffer instead of materializing a second.
    # Keyed by ``id()`` of the HirFunctionCall node: two occurrences of the
    # same call in the source are two calls, one node is one.  Scoped to the
    # statement — cleared wherever its prelude is flushed.
    char_ret_call_memo: Dict[int, str] = field(default_factory=dict)

    # ── Counted-DO trip-count temporaries ──
    # Snapshot of the pass-level _do_step_/_do_trip_/_do_it_<n> counter
    # (LowerToCppIRPass._temp_do_trip_counter).  A content-derived name is
    # wrong: two DISTINCT DO statements with identical control would share one
    # <n>, and dedup_cpp_var_decls (one Fortran function scope) drops the
    # second statement's declarations while its for-header still references
    # them in a sibling C++ scope (NASTRAN fbs2 DO 15 vs DO 55 — audit round-4
    # corrective).  The counter lives on the PASS (not here) because
    # LowerContext is rebuilt at unit/ENTRY/label-copy boundaries — a per-ctx
    # counter would restart at 1 for each section of one generated entry
    # function and collide (audit round 5).
    do_trip_counter: int = 0

    # ── SELECT CASE if-chain temporaries ──
    # Snapshot of the pass-level _f2c_sw_val_<n> counter
    # (LowerToCppIRPass._temp_select_counter).  A FIXED name is wrong for the
    # same reason as _do_it_<n> above, and the failure is a hard compile
    # error: two SELECTs in one function scope both declare `_f2c_sw_val`,
    # _dedup_unit_body (one Fortran function scope) drops the second
    # declaration, and the second chain's comparisons then run against the
    # FIRST chain's variable — `f2c_i4 == "-o"` (NASTRAN nastran_cmd_line:
    # `select case (status)` followed by `select case (trim(theArg))`, both
    # lowered to an if-chain, the first by its open ranges and the second
    # because a CHARACTER selector has no C++ switch).  Lives on the PASS for
    # the audit-round-5 reason recorded on do_trip_counter.
    select_counter: int = 0

    # ── Alternate return tracking ──
    has_alt_return: bool = False  # subroutine uses RETURN N (alt return mechanism)

    # ── ASSIGN statement tracking ──
    # (The _f2c_assign_<var> declaration set is pre-scanned per unit in
    # lower_to_cppir._lower_unit_main_body and threaded as a param — the old
    # write-only ctx.f2c_assign_vars field was removed, audit round 7 B2.)
    assigned_targets: Dict[str, Set[int]] = field(default_factory=dict)  # var_name → {label_N, ...}
    assign_label_codes: Dict[int, int] = field(default_factory=dict)  # label → 1-based code (ifort -i8 style)

    @property
    def use_label_codes(self) -> bool:
        """ifort -i8 stores a 1-based label code in the assigned variable
        instead of keeping a separate tracking variable (gfortran / ifort -i4)."""
        return self.fortran_compiler == "ifort" and self.int_width == 8

    # ── Derived type info for struct constructors ──
    struct_types: Dict[str, list] = field(default_factory=dict)  # struct_name → [(member_name, declared_default), ...]

    # ── Derived type member types (from PassContext struct_defs) ──
    # struct_name → member_name → (CppType, C-array extents).  Distinguishes
    # plain C array members (``T member[N]``, 0-based ``[]`` subscripts) from
    # f2c::arr members (ALLOCATABLE, 1-based ``()`` subscripts), and lets
    # member-chain resolution (``o%items(2)%flags``) follow each member's
    # CppType — see _lower_member_access / _member_c_array_extents.
    struct_members: Dict[str, Dict[str, tuple]] = field(default_factory=dict)

    # ── Derived type type-bound procedures (from PassContext struct_defs) ──
    # struct_name → binding_name → CppStructBinding.  A call ``o%name(...)``
    # is lowered as a call to the BOUND procedure with the object as its
    # passed-object argument; without this table the name has no member to
    # resolve to and would lower as a (nonexistent) struct field.
    struct_bindings: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    # ── Procedure-pointer components (from PassContext struct_defs) ──
    # struct_name → member_name → (nopass, declared-init procedure name).
    # A call ``o%p(...)`` through such a component is NOT a type-bound call
    # (there is no binding: the value is a code address chosen at run time),
    # so it stays an indirect call — but unless the component is declared
    # NOPASS the object is still passed as the call's first actual argument
    # (F2018 7.5.1.1), which is what this table exists to answer.
    struct_proc_components: Dict[str, Dict[str, tuple]] = field(default_factory=dict)

    # ── FORMAT labels for current unit (subset from FormatCollectorPass) ──
    format_labels: Dict[int, str] = field(default_factory=dict)  # label → format string

    # ── Module procedure mapping ──
    module_proc_map: Dict[str, str] = field(default_factory=dict)  # proc_name → module_name
    # module_name → set of its own procedure names.  The non-flattening
    # companion ``module_proc_map`` needs: it holds ONE owner per bare name, so
    # a caller inside the OTHER module of a same-named pair must be answered
    # from its own module's membership instead.
    module_proc_members: Dict[str, Any] = field(default_factory=dict)
    # (local_alias, original_name) → the module the alias was imported from.
    # ``module_proc_map`` keys on the ORIGINAL name, which two modules may both
    # export; an alias identifies one of them exactly.  See
    # ModuleUsePass.run's ``rename_owner``.
    module_rename_owner: Dict[Tuple[str, str], str] = field(default_factory=dict)

    # ── Pre-computed callee metadata (from CalleeSignaturePass) ──
    callee_signatures: Dict[str, Any] = field(default_factory=dict)
    subroutine_entry_names: Set[str] = field(default_factory=set)
    # interface procedure name → [is_descriptor] per dummy, in dummy-argument
    # order (SymbolCollectorPass, ``hir.iface_dummies``).  Read for a call
    # whose callee is a ``PROCEDURE(iface) :: name`` dummy: the interface's
    # dummy declarations are then the callee's, and the descriptor decision
    # is theirs.
    iface_descriptor_dummies: Dict[str, list] = field(default_factory=dict)

    # ── Module rename map (USE rename: local → original) ──
    file_id: str = ""  # current unit's file_id for rename map lookup
    module_rename_map: Dict[Tuple[str, str], Dict[str, str]] = field(default_factory=dict)

    # ── External-module variables (USE-imported from an unconverted module) ──
    # (file_id, unit_name) → {local_name → record}
    #
    # The record's shape is declared once, as ``ExternalModuleVarInfo``, and
    # enforced where it is READ — ``external_module_var_info``, the single
    # lookup authority every consumer goes through.  The container stays a
    # plain ``Dict[str, Any]`` because it is shared with the producing pass
    # (ModuleUsePass assigns its own dict into this field) and with
    # ``param_expr.seed_param_values_from_imports``: ``Dict`` is invariant in
    # its value type, so naming the TypedDict here would make this field
    # incompatible with both.
    external_module_use: Dict[Tuple[str, str], Dict[str, Any]] = \
        field(default_factory=dict)

    # ── BIND(C) interface procedures (TypeDeclPass output) ──
    # The authority for "this reference is a bare C symbol": the INTERFACE
    # block's BIND(C) declaration.  Deliberately NOT the pass's
    # ``interface_map`` (generic name → specifics), which answers a different
    # question and must not stand in for the lowering ABI choice.
    bind_c_interface_names: Dict[str, str] = field(default_factory=dict)
    # proc_name → [(param, c_value_type, is_value)]: the BIND(C) interface's
    # parameter declarations.  A non-VALUE dummy crosses the C boundary by
    # ADDRESS, so the call site needs is_value per actual; the c_value_type
    # ("char", "void*", "f2c_i4") is the VALUE type the '*' is added to.
    bind_c_interface_params: Dict[str, Any] = field(default_factory=dict)
    bind_c_interface_results: Dict[str, str] = field(default_factory=dict)

    # ── Per-unit implicit typing map (ImplicitResolverPass output) ──
    implicit_types: Dict[Tuple[str, str], Dict[str, Any]] = field(default_factory=dict)

    # ── I/O context: True when lowering items within a READ statement ──
    is_read_context: bool = False
    # ── I/O-list context: True when lowering a READ/WRITE item list ──
    # The implied-DO counter is shared with the enclosing scope only here
    # (``ido_ref``); everywhere else it is local to the construct.  See
    # ``_lower_implied_do`` and ``_lower_io_items``.
    in_io_list: bool = False
    # ── Enclosing implied-DO loop variables, innermost last ──
    # A nested implied-DO lowers to an inner ``f2c::ido`` value RETURNED from
    # the outer lambda.  That value is consumed after the outer lambda has
    # returned, so anything it captures by reference — in particular the outer
    # loop variable — is already dead (measured: ASan stack-use-after-return
    # on ``j`` in ``read(10) ((two_d(i,j), i=1,nvalues(j)), j=1,3)``, which
    # left the whole array unread).  The chain is what ``_implied_do_capture``
    # turns into by-value captures for exactly those variables.
    implied_do_vars: List[str] = field(default_factory=list)
    # ── INITIALIZER context: True when the C++ construct being produced
    # supplies the target type itself, so a braced-init-list is legal here ──
    # An array constructor lowers to the container its ac-value-list denotes
    # (``_lower_array_constructor``), because a braced-init-list is not a C++
    # expression and cannot stand where a VALUE is required.  But ``{1, 2, 3}``
    # IS the right spelling where the C++ context names the type: the
    # initializer of a declaration (``f2c::array<f2c_i4, 1> x = {1, 2, 3};``)
    # and an argument to a parameter the runtime declares as
    # ``std::initializer_list`` (a shape/control list — see
    # ``intrinsics.INTRINSIC_INIT_LIST_ARGS``).  Those two call sites set this
    # flag around the expression they render; every other context is a value
    # context.  See ``expr_to_init_str``.
    in_initializer: bool = False


# ═══════════════════════════════════════════════════════════════════
# Main dispatcher
# ═══════════════════════════════════════════════════════════════════

def _unit_declared_cpp_type(name: str, ctx: LowerContext) -> Optional[CppType]:
    """The type THIS unit declared *name* with, from its own declarations.

    The same source the declaration emitter reads (``_lower_hir_decl`` walks
    ``HirDeclaration.variables``), so an argument's shape can never disagree
    with the declaration it accompanies.  The symbol table CANNOT answer it:
    it keys a unit by NAME alone, so two same-named units in different files
    share one dict and one of them answers for the other — the merged table
    is deliberate (a second registration must not REPLACE the first unit's
    declarations) and is depended on elsewhere, so the fix is to read the
    declarations instead of changing the table.

    None means "this unit does not declare it here" — a CONTAINS child's host
    local, a USE-imported name, a dummy — and the caller then keeps the
    existing symbol-table classification.
    """
    from src.hir.nodes import HirDeclaration as _HirDecl
    hu = getattr(ctx, 'current_hu', None)
    if hu is None:
        return None
    low = name.lower()
    for stmt in (getattr(hu, 'body', []) or []):
        if isinstance(stmt, _HirDecl):
            for v in (getattr(stmt, 'variables', []) or []):
                if v.name.lower() == low:
                    return getattr(v, 'cpp_type', None)
    return None


def _is_unit_param(name: str, ctx: LowerContext) -> bool:
    """Whether *name* is a dummy parameter of the current program unit.

    Resolved from the scoped symbol table (LLVM-style: parameter role is a
    symbol attribute, not a sidecar set).
    """
    return ctx.global_symbols.is_dummy_param(name)


def is_deferred_char_return(name: str, ctx: LowerContext) -> bool:
    """Whether the function *name* returns a deferred-length ALLOCATABLE CHARACTER.

    ``CHARACTER(LEN=:), ALLOCATABLE`` — the result's length is set by the
    callee's own assignment, so the result object crossing the ABI is the
    caller's ``f2c::fortran_char`` DESCRIPTOR, not a buffer of a stated
    width.

    The answer is the callee's RESULT TYPE as the signature authority
    published it (``ctx.callee_signatures[...]["return_type"]``,
    CalleeSignaturePass — the very ``HirUnit`` field ``unit_hir`` builds the
    callee's own signature from), read through the ONE predicate that owns
    the rule (``type_mapping.is_char_result_descriptor_type``), so the call
    site and the callee cannot disagree about which object the hidden result
    slot carries.
    """
    from src.type_mapping import is_char_result_descriptor_type
    _rt = (ctx.callee_signatures.get(name) or {}).get("return_type")
    return is_char_result_descriptor_type(_rt)


def _is_optional_dummy(name: str, ctx: LowerContext) -> bool:
    """Whether *name* denotes an OPTIONAL dummy (F2018 8.5.18) resolved HERE.

    Ask the two authorities that actually hold the answer, in order:

    1. **This unit's own signature** — ``ctx.current_hu``'s ``HirParam`` list
       (its own dummies and its ENTRY points' dummies).  This is the same
       authority the ABI signature is built from (``unit_hir``), so the
       prologue's decision to SKIP the dereference of an OPTIONAL dummy and
       the body's decision to inline it can never disagree.  It has to be
       asked HERE rather than through the scoped table's own-scope lookup:
       the table keys a unit by NAME, so two same-named CONTAINS children of
       one file share one scope dict (``enter_scope``), and a child that does
       NOT declare the name reads its same-named sibling's declaration — the
       ``_declared_param_attr`` / ``_unit_declared_cpp_type`` limitation,
       measured here as ``work(y)`` under one host and ``work()`` with a
       LOCAL ``y`` under another: answering from the shared scope emitted
       ``(*static_cast<f2c_i4*>(_p_y))`` inside the child that has no
       ``_p_y`` at all.

    2. **Host association** (F2018 19.5.4), walked BY HOST KEY
       (``host_chain`` + ``lookup_in_key``) — the identity-keyed lookups, so
       each host's OWN scope answers and a sibling's merged-in declaration
       cannot.  This is the case the fix exists for: an internal subprogram
       naming its host's OPTIONAL dummy denotes the host's dummy, which is
       the one shape with NO named object in the host body (every use of it
       is inlined as ``present_(_p_x)`` / ``*static_cast<T*>(_p_x)``), so the
       child's bare reference named nothing at all
       ('max_str_len' was not declared in this scope; did you mean
       '_p_max_str_len'? — 35 errors, json_value_module.F90;
       gap_optional_host_dummy_in_contains).

       The first host that declares the name decides (an inner declaration
       shadows an outer one); an OPTIONAL dummy is only ever declared in a
       unit's own scope, so the global scope is never consulted.
    """
    hu = ctx.current_hu
    if hu is not None:
        low = name.lower()
        own = list(getattr(hu, 'params', []) or [])
        own += [p for e in (getattr(hu, 'entries', []) or [])
                for p in (getattr(e, 'params', []) or [])]
        for hp in own:
            if (hp.name or "").lower() == low:
                return bool(hp.is_optional)
    gs = ctx.global_symbols
    for host_key in gs.host_chain(ctx.unit_name):
        sym = gs.lookup_in_key(host_key, name)
        if sym is not None:
            return bool(sym.is_dummy and sym.is_optional)
    return False


# The kind-less conversions whose runtime overload is NOT enough on its own —
# ``f2c::real`` keeps its operand's WIDTH (``real(f2c_r8)`` returns
# ``f2c_r8``), while Fortran's default real kind comes from the file's flags.
# The lowering spells the target width for these (intrinsics.
# conversion_cast_width) and leaves the others alone.
KIND_LESS_CONVERSIONS = ("REAL", "FLOAT", "DBLE", "SNGL")


def _runtime_name_of_conversion(fortran_name: str) -> str:
    """Resolved runtime name declared for a conversion intrinsic.

    Derived from ``FORTRAN_INTRINSIC_TO_C`` so the spelling lives in ONE place
    (铁律 2 / 6c) — hand-writing the runtime name here would be a second
    authority that drifts from the table the emitter actually uses.
    """
    from src.intrinsics import FORTRAN_INTRINSIC_TO_C
    return FORTRAN_INTRINSIC_TO_C.get(fortran_name.upper(), "")


def _conversion_fortran_name(c_name: str) -> str:
    """The Fortran conversion *c_name* resolves to, or "".

    The inverse of ``_runtime_name_of_conversion`` for the conversions whose
    runtime overload cannot carry the kind; used by the elemental expansion,
    which is handed the resolved name rather than the Fortran spelling.
    """
    if not c_name:
        return ""
    for fname in KIND_LESS_CONVERSIONS:
        if _runtime_name_of_conversion(fname) == c_name:
            return fname
    return ""


def _operand_cpp_type_name(expr: Any, ctx: LowerContext) -> Optional[str]:
    """C++ fundamental type name of *expr*'s operand, or None.

    The symbol's ``cpp_type`` for a named variable, else the expression's own
    resolved ``cpp_type`` (a nested elemental call carries the arr<> type its
    leaves share).  An array type reports its ELEMENT type: the conversion is
    applied element-wise, so the element is what decides the result's kind.
    """
    from src.hir.nodes import HirVariable as _HirVar, HirCallArg as _HirCallArg
    from src.cpp_ir.cpp_types import CppArrayType as _CAT, CppFundamentalType as _CFT
    e = expr.expr if isinstance(expr, _HirCallArg) else expr
    if e is None:
        return None
    t = None
    if isinstance(e, _HirVar) and e.name:
        sym = ctx.global_symbols.get(e.name.lower())
        t = getattr(sym, 'cpp_type', None) if sym is not None else None
    if t is None:
        t = getattr(e, 'cpp_type', None)
    if isinstance(t, _CAT):
        t = t.element_type
    return t.name if isinstance(t, _CFT) else None


def _conversion_result_cast(name: str, operand: Any, ctx: LowerContext,
                            call: CppExpression) -> CppExpression:
    """Wrap a kind-less conversion in a width-explicit cast when it needs one.

    ``real_cast_type_name`` is the existing authority for the kind-suffixed
    form (``REAL(x, KIND)``) — reused here rather than re-spelled (铁律 6c).
    """
    from src.intrinsics import conversion_cast_width as _ccw
    from src.abi.names import real_cast_type_name as _rctn
    width = _ccw(name, _operand_cpp_type_name(operand, ctx), ctx.real_width)
    if width is None:
        return call
    return CppFunctionCall(name=_rctn(width), args=[call], is_intrinsic=True)


def lower_expr(expr: Optional[HirExpr],
               ctx: LowerContext) -> Optional[CppExpression]:
    """Convert a HIR expression to a CppExpression node.

    This is the single entry point replacing ``_hir_expr_str``.
    Returns a typed CppExpression node — never a raw string.
    """
    result = _lower_expr_impl(expr, ctx)
    if result is not None and getattr(result, 'source_loc', None) is None:
        result.source_loc = getattr(expr, 'source_loc', None)
    return result


def _lower_expr_impl(expr: Optional[HirExpr],
                     ctx: LowerContext) -> Optional[CppExpression]:
    """Lower a HIR expression without source-location propagation."""
    if expr is None:
        return None

    from src.hir.nodes import (
        HirLiteral, HirVariable, HirArrayRef,
        HirSubstringRef, HirBinaryOp, HirUnaryOp, HirFunctionCall,
        HirArrayConstructor, HirImpliedDo, HirMemberAccess,
    )

    if isinstance(expr, HirLiteral):
        return _lower_literal(expr, ctx)
    elif isinstance(expr, HirVariable):
        return _lower_variable(expr, ctx)
    elif isinstance(expr, HirArrayRef):
        return _lower_array_ref(expr, ctx)
    elif isinstance(expr, HirSubstringRef):
        return _lower_substring_ref(expr, ctx)
    elif isinstance(expr, HirBinaryOp):
        return _lower_binary_op(expr, ctx)
    elif isinstance(expr, HirUnaryOp):
        return _lower_unary_op(expr, ctx)
    elif isinstance(expr, HirFunctionCall):
        return _lower_function_call(expr, ctx)
    elif isinstance(expr, HirArrayConstructor):
        return _lower_array_constructor(expr, ctx)
    elif isinstance(expr, HirImpliedDo):
        return _lower_implied_do(expr, ctx)
    elif isinstance(expr, HirMemberAccess):
        return _lower_member_access(expr, ctx)

    # Every HirExpr subclass is handled above (audit: 10/10).  A node that
    # reaches here is a new/unknown expression kind — fail loudly instead of
    # silently emitting its string repr as a C++ literal (audit 10.5-11:
    # "never silent" — a silent fallback would generate wrong C++ that
    # compiles).
    from src.pipeline_utils import PipelineError
    raise PipelineError(
        f"cannot lower HIR expression of type "
        f"{type(expr).__name__}: {expr!r}")


# ═══════════════════════════════════════════════════════════════════
# Literal
# ═══════════════════════════════════════════════════════════════════

def _get_hollerith_template_type(expr: Any, int_width: int = 4) -> str:
    """Determine the C++ template type for a HOLLERITH literal.

    Uses the ``cpp_type`` field on the HirLiteral (set by upstream passes)
    to pick the correct template parameter for ``f2c::hollerith<T>``.

    The runtime template has specializations for both integral types
    (bit shifts) and floating-point types (memcpy), so using the exact
    type name is always correct.

    Falls back to the FILE's default INTEGER when no type info is available.
    """
    from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType
    cpp_type = getattr(expr, 'cpp_type', None)
    if cpp_type is not None:
        # Unwrap array types to get the element type
        if isinstance(cpp_type, CppArrayType):
            cpp_type = cpp_type.element_type
        if isinstance(cpp_type, CppFundamentalType):
            name = cpp_type.name or ""
            if name:
                return name
    return default_int_type_name(int_width)


def _strip_kind_suffix(v: str) -> str:
    """Strip a Fortran KIND suffix (``1.0_r8`` / ``1.0_8`` → ``1.0``).

    Thin wrapper over the single authority
    (``type_mapping.split_literal_kind_suffix``); callers that need the
    named width use that directly.
    """
    return split_literal_kind_suffix(v)[0]


def _is_bare_int_literal(expr: Optional[HirExpr]) -> bool:
    """True for an INTEGER literal that carries NO kind of its own.

    Such a literal is the one whose width Fortran takes from the IMPLICIT
    typing of the context it appears in — for an intrinsic argument, the
    file's default INTEGER.  A kinded literal (``1_8``) fixed its width in
    the source and must keep it, and ``kind`` is where that fact lives
    (resolved by the parser or KindResolutionPass, never re-derived from the
    rendered text).
    """
    from src.hir.nodes import HirLiteral
    return (isinstance(expr, HirLiteral)
            and (expr.lit_type or "").upper() == "INTEGER"
            and not expr.kind)


def _lower_char_literal(value: Any) -> CppStringLiteral:
    """Lower a CHARACTER literal (strip quotes, unescape)."""
    s = str(value)
    if (s.startswith("'") and s.endswith("'")) \
            or (s.startswith('"') and s.endswith('"')):
        quote = s[0]
        s = s[1:-1]
        s = s.replace(quote * 2, quote)
    s = s.replace("\\", "\\\\").replace('"', '\\"')
    return CppStringLiteral(value=f'"{s}"')


def _lower_complex_literal(value: Any, lit_type: str,
                           ctx: Optional[LowerContext]) -> CppExpression:
    """Lower a COMPLEX literal to ``f2c_c8(real, imag)``.

    ``ctx`` is optional for the same reason it is in ``_lower_literal`` /
    ``_lower_hollerith_literal``: this helper is reached from the literal path
    that callers may invoke without a lowering context (the kind-suffix unit
    tests build a minimal stand-in).  A COMPLEX literal with a real
    component list is the one shape that needs the context (both parts must
    lower through ``lower_expr``), so its branch asserts one is present; the
    scalar fallback below needs none.
    """
    if isinstance(value, list) and len(value) >= 2:
        func_name = complex_ctor_name(lit_type == "DOUBLE_COMPLEX")
        assert ctx is not None
        re_expr = lower_expr(value[0], ctx)
        im_expr = lower_expr(value[1], ctx)
        if re_expr and im_expr:
            return CppFunctionCall(name=func_name, args=[re_expr, im_expr])
    return CppLiteral(value=str(value))


def _lower_hollerith_literal(expr: Any,
                             ctx: Optional[LowerContext] = None) -> CppExpression:
    """Lower a HOLLERITH literal via the ``f2c::hollerith<T>`` template."""
    chars = hollerith_chars(str(expr.value))
    if chars is None:
        return CppLiteral(value=str(expr.value))
    template_type = _get_hollerith_template_type(
        expr, ctx.int_width if ctx is not None else 4)
    chars = chars.replace("\\", "\\\\").replace('"', '\\"')
    return CppFunctionCall(
        name=hollerith_type_name(template_type),
        args=[CppStringLiteral(value=f'"{chars}"')])


def _lower_literal(expr: HirLiteral,
                   ctx: Optional[LowerContext] = None) -> CppExpression:
    """Convert HirLiteral to CppLiteral / CppStringLiteral."""
    lit_type = expr.lit_type.upper() if expr.lit_type else "INTEGER"
    value = expr.value

    if lit_type in ("INTEGER",):
        if expr.kind:
            # KIND-suffixed integer literal (``2_8``): emit an explicit
            # widened C++ value ``f2c_i8(2)`` so the byte width survives
            # -i4 builds (2_8**40 must not overflow a 4-byte int).  The type
            # name comes from expr.cpp_type (ExprTypeResolutionPass, the
            # semantic authority), never a hand-written string.  A suffix
            # naming a constant reaches here as a resolved ``kind`` too —
            # KindResolutionPass sets it (gap_cmplx_kind_name).
            ct = getattr(expr, 'cpp_type', None)
            tname = _emit_type_str(ct) if ct is not None else int_type_name(expr.kind)
            return CppLiteral(value=f"{tname}({str(value)})", lit_type="INTEGER")
        return CppLiteral(value=_strip_kind_suffix(str(value)),
                          lit_type="INTEGER")

    if lit_type in ("REAL", "DOUBLE"):
        # The literal's KIND suffix names its width: a digit suffix
        # (``1.5_4`` / ``1.5E0_8``) is stripped and its byte width selects
        # the C++ literal shape — a single-precision literal must stay a
        # float literal, a wider one must not be narrowed.
        #
        # The width comes from ``expr.kind`` — the value the parser or
        # KindResolutionPass resolved the suffix to — with the text suffix as
        # a fallback.  Reading the TEXT alone dropped every suffix the parser
        # could not resolve itself: a suffix naming a USE-imported constant
        # (``3.3_sp``) keeps only its name, so the literal looked like a
        # default real and — under ``-r8`` — was emitted as a plain double,
        # from which the single-precision CMPLX was then narrowed
        # (gap_cmplx_kind_name, i8-gfortran).
        v, text_kind = split_literal_kind_suffix(str(value))
        kind = expr.kind or text_kind
        if "." not in v and "e" not in v.lower():
            v += ".0"
        if lit_type == "REAL" and "." in v:
            rw = kind if kind else (ctx.real_width if ctx else 4)
            if rw <= 4:
                v += "f"
        # Keep the DOUBLE/DEFAULT distinction on the CppLiteral so the ABI
        # argument wrapper (CppF2CArg) can size its temporary to f2c_r8
        # (16 bytes under gfortran -r8) instead of a plain C++ double.
        return CppLiteral(value=v, lit_type="DOUBLE" if lit_type == "DOUBLE"
                          else "REAL")

    if lit_type == "LOGICAL":
        if isinstance(value, (int, float)):
            val = "true" if value else "false"
        else:
            v = str(value).upper()
            val = "true" if v in (".TRUE.", "TRUE", "T", ".T.") else "false"
        return CppLiteral(value=val, lit_type="LOGICAL")

    if lit_type == "CHARACTER":
        return _lower_char_literal(value)

    if lit_type in ("COMPLEX", "DOUBLE_COMPLEX"):
        return _lower_complex_literal(value, lit_type, ctx)

    if lit_type == "HOLLERITH":
        return _lower_hollerith_literal(expr, ctx)

    return CppLiteral(value=str(value))




def bind_c_symbol(name: str, ctx: LowerContext) -> Optional[str]:
    """The bare C symbol a BIND(C) interface procedure is called through.

    A procedure declared in an INTERFACE block with BIND(C) is called with
    the C ABI: the linker symbol is the C name
    (``BIND(C, NAME='time')`` → ``time``) and the actuals are passed raw —
    no Fortran ``f2c_arg`` wrapping and no ``F2C_ABI_PROC`` /
    ``F2C_ABI_MODULE`` mangling (MYSTRAN UNIX_TIME.f03 C_TIME →
    ``time(nullptr)``).  Returns ``None`` when *name* is not a BIND(C)
    interface procedure, i.e. when the ordinary Fortran ABI applies.

    The authority is the block's own BIND(C) declaration
    (``ctx.bind_c_interface_names``, the field ForwardDeclsPass reads to emit
    the exact C prototype).  It is deliberately NOT ``ctx.interface_map``:
    that map answers "which specifics does this generic name dispatch to?",
    and reading it as an ABI question called every NAMED generic that shares
    its only specific's name (``interface foo / module procedure foo`` —
    legal Fortran) as a bare C function, referencing a symbol nothing
    declares.
    """
    return (ctx.bind_c_interface_names or {}).get(name)


# ═══════════════════════════════════════════════════════════════════
# Variable reference
# ═══════════════════════════════════════════════════════════════════

def external_module_var_info(
        name: str,
        external_module_use: Optional[Dict[Tuple[str, str], Dict[str, Any]]],
        file_id: str,
        unit_name: str, parent_unit_name: str = "",
        symbols: Optional[ScopedSymbolTable] = None
) -> Optional[ExternalModuleVarInfo]:
    """Look up a USE-imported external-module variable's ``{module, name}`` info.

    Returns ``None`` when *name* is not a USE-imported external-module variable
    in unit ``(file_id, unit_name)``.  This is the single source of truth for the
    *lookup* half of external-module variable references; the *render* half is
    ``CppVariableRef`` (``module_name`` set → ``F2C_ABI_MODULE(mod, name)``).
    Expression lowering, I/O lowering, and the array-extent mangling in
    ``src/lowering/unit_hir.py`` all consult this helper, so the paths can never
    diverge on whether/how an imported variable is referenced.

    An internal procedure (CONTAINS) sees its host unit's USE imports via host
    association (F2018 8.4.2).  Those imports are keyed by the host unit's name,
    not the child's, so when the current unit has no import of its own the
    lookup falls back to ``parent_unit_name``.  The child's own USE imports are
    consulted first so they shadow the host's, matching Fortran scoping rules.

    *symbols* (the scoped symbol table) applies the same shadow rule to the
    FOUND lookup: a local declaration in the current scoping unit — a dummy
    argument, a local variable — shadows a use-associated entity of the same
    name, and an internal subprogram's own declarations shadow the host's
    imports (host association is the weakest of the three; F2018 11.3.2).
    The symbol table is the name-resolution authority (AGENTS.md rule #8):
    the lookup is shadowed only when the table resolves *name* to a real
    local entity; a resolved symbol that is the imported module's own
    declaration object (case a) or a bare-USE placeholder with no declaration
    attribute (case b) still denotes the import
    (gap_char_dummy_shadow_module_array).
    """
    if not external_module_use or not name:
        return None
    lname = (name or "").lower()
    for uname in _unit_use_search_chain(unit_name, parent_unit_name, symbols):
        if not uname:
            continue
        ext_imports = external_module_use.get((file_id, uname), {})
        info = ext_imports.get(lname)
        if info is not None:
            # A USE-RENAME alias (``use m, only: czero => zzero``) is recorded
            # under its LOCAL spelling, and that spelling IS this import — a
            # local declaration cannot shadow a name that exists only in the
            # ONLY list.  The shadow rule must not run for it: the alias is
            # not a declaration, so resolving it through the symbol table
            # finds whatever same-named entity the scope happens to hold and
            # vetoes the import (LA_CONSTANTS declares BOTH ``czero``
            # (complex(sp)) and ``zzero`` (complex(dp)); the unit's scope
            # materialised the alias ``czero`` pointing at the module's own
            # ``czero``, so ``lookup('czero')`` returned a declared entity and
            # the import of ``zzero`` was dropped — SRC/zlartg.cpp emitted a
            # bare ``zzero`` with no declaration anywhere).
            #
            # The discriminator is the record itself: it stores the ORIGINAL
            # module name, so a mismatch against the local key is exactly
            # "this is a rename alias".
            if info.get("name", "").lower() == lname:
                return _external_module_var_info_shadowed(info, name, symbols)
            return info
    return None


def _unit_use_search_chain(unit_name: str, parent_unit_name: str,
                           symbols: Optional[ScopedSymbolTable]) -> List[str]:
    """Units whose USE imports *name* may resolve through, innermost first.

    The chain is: the unit itself, then each enclosing host via the scoped
    symbol table's authoritative host-association record
    (``host_chain`` — F2018 8.4.2 host association applies at EVERY
    nesting level, so a CONTAINS child sees its host's USE imports and the
    host's own host's imports too; gap_internal_subr_module_var_array_arg:
    the module's USE-imported variable referenced two host levels down).
    ``parent_unit_name`` (the legacy single-parent fallback) is included
    first among the hosts so callers that cannot supply the symbol table
    keep the historical one-level behaviour; the symbol-table chain then
    extends it with the outer hosts.

    The chain carries host NAMES because ``external_module_use`` is keyed by
    ``(file_id, unit name)`` (``module_use_pass`` writes ``(fid, uname)``),
    and each consumer here pairs the name with ITS OWN ``file_id`` — a
    CONTAINS child keeps its host's file, so the pair is the host's identity.
    Every consumer that resolves a SYMBOL (rather than this map) uses scope
    KEYS instead (``host_chain`` / ``lookup_in_key``): a name denotes every
    unit that carries it, and one file may host two same-named children
    (gap_same_named_contains_host_member_type).
    """
    chain: List[str] = []
    if unit_name:
        chain.append(unit_name)
    if parent_unit_name and parent_unit_name not in chain:
        chain.append(parent_unit_name)
    if symbols is not None:
        for h in symbols.host_chain_names(unit_name or ""):
            if h and h not in chain:
                chain.append(h)
    return chain


def _external_module_var_info_shadowed(
        info: Optional[ExternalModuleVarInfo], name: str,
        symbols: Optional[ScopedSymbolTable]) -> Optional[ExternalModuleVarInfo]:
    """Apply the scoping-shadow rule to a found USE-imported-variable lookup.

    Returns ``None`` when the symbol table resolves *name* to a real local
    entity (dummy argument, local variable, ...) that shadows the USE import;
    returns *info* unchanged otherwise.  ``symbols is None`` (no symbol-table
    context, e.g. the cross-TU array-extent mangling helpers called without
    one) keeps the historical name-only behaviour.

    Three cases, in order:
    (a) The module's own declaration object is installed into the using unit's
        scope by ModuleUsePass (a converted module's cross-file USE): either
        the module-scope symbol or the global-scope registration — both are
        the very object per-unit lookup resolves to, so object identity proves
        "the name IS the import".
    (b) A placeholder minted by SymbolCollector for a bare USE (the collector
        cannot know a bare USE's imported names from its ``rename_pairs``, so
        a call-shaped name gets a symbol with NO declaration attributes):
        still the import, never a local declaration.
    (c) Any resolved symbol carrying a real declaration attribute (dummy
        argument, local variable, PARAMETER, COMMON member, procedure)
        shadows the import (F2018 11.3.2; an internal subprogram's own
        declarations shadow the host's imports too —
        gap_char_dummy_shadow_module_array).
    """
    if symbols is None:
        return info
    resolved = symbols.lookup(name)
    if resolved is None:
        return info
    # ``info`` is non-None here: the only caller (``external_module_var_info``)
    # returns this helper's result unchanged and reaches it only through
    # ``if info is not None``.  Stated locally so the record's keys are read
    # as strings, not as ``Any | None``.
    assert info is not None
    if resolved is symbols.lookup_in_unit(
            info.get("module", ""), info.get("name", "")):
        return info
    if resolved is symbols.lookup_global(info.get("name", "")):
        return info
    if not _is_declared_entity(resolved):
        return info
    return None


def _is_declared_entity(sym: HirSymbol) -> bool:
    """True when *sym* carries a real declaration attribute.

    SymbolCollector registers every real local declaration (explicit or
    implicit) with at least one declaration attribute; the bare-USE import
    placeholder it mints for a call-shaped name has none.  This is the
    discriminator between "the name is the import" and "the name is shadowed
    by a local entity" (the counterpart of ModuleUsePass's placeholder
    condition ``cpp_type is None and not fortran_type and not is_procedure``,
    evaluated after type resolution filled the placeholder's cpp_type).
    """
    return (getattr(sym, "is_dummy", False)
            or getattr(sym, "is_parameter", False)
            or getattr(sym, "is_common", False)
            or getattr(sym, "is_array", False)
            or bool(getattr(sym, "fortran_type", ""))
            or bool(getattr(sym, "storage_class", ""))
            or getattr(sym, "is_procedure", False))


def _external_module_param_literal(
        info: Optional[ExternalModuleVarInfo]) -> Optional[str]:
    """Inline literal for a USE-imported external-module PARAMETER constant.

    Fortran emits no link symbol for a named constant, so a USE-imported
    PARAMETER must be inlined at every use site.  This helper is the single
    authority for that decision: expression lowering (``external_module_var_ref``)
    and array-extent mangling (``mangle_external_module_extents``) both consult
    it, so the two paths can never diverge on inline-vs-reference.

    Only a SCALAR PARAMETER inlines as a literal.  A PARAMETER ARRAY is also
    a named constant with no link symbol, but it materializes as a local
    const array in the using file (``_build_external_module_var_globals``),
    so its references go through the bare identifier — never a literal
    (``{...}`` is not an expression) and never a mangled link symbol.

    Returns the inlined C++ literal string, or ``None`` for a plain variable
    (which must reference the mangled ``F2C_ABI_MODULE`` linker symbol instead)
    or a PARAMETER array (local const-array reference).

    A constant whose value the fold could not state carries its initializer as
    an HIR EXPRESSION instead of a rendered literal; that is not a literal, so
    this helper answers ``None`` for it too and
    ``external_module_param_init_expr`` (the expression half of the same
    decision) answers the reference.
    """
    if info is None or not info.get("is_parameter"):
        return None
    if isinstance(info.get("cpp_type"), _CAT):
        return None
    init = info.get("init_value")
    if not isinstance(init, str) or not init:
        return None
    return init


def external_module_param_init_expr(
        info: Optional[ExternalModuleVarInfo]) -> Optional[HirExpr]:
    """The HIR initializer of a USE-imported PARAMETER the fold could not state.

    ``ModuleUsePass`` records a USE-imported named constant in one field,
    ``init_value``, whose TWO shapes are the two ways a constant can reach a
    use site: a rendered C++ literal (the fold stated its value —
    ``_external_module_param_literal``), or the constant's own initializer
    when the fold could not (its residual is a runtime call, e.g.
    ``floor(1.0 + log10(real(...)))``).  Fortran inlines a named constant at
    every use site either way — a named constant has no link symbol — so the
    second shape is inlined as the EXPRESSION, which this helper hands back
    for the reference to lower.

    The expression arrives NAME-FREE: the producer resolved its
    named-constant operands to those constants' own initializers
    (``param_expr.inline_named_constants``), because a constant's value is
    stated in its DEFINING scope.  Lowering it therefore yields the defining
    module's value in any consumer — a consumer-local declaration of the same
    spelling cannot capture an operand, and a ``USE ... ONLY`` that imports
    nothing but the outer name still states a complete value.

    Returns ``None`` for a rendered literal, a PARAMETER ARRAY (which
    materializes as a local array instead — ``_build_external_module_var_globals``)
    and every non-PARAMETER entity.
    """
    from src.hir.nodes import HirExpr as _HirExpr  # runtime isinstance
    if info is None or not info.get("is_parameter"):
        return None
    if isinstance(info.get("cpp_type"), _CAT):
        return None
    init = info.get("init_value")
    return init if isinstance(init, _HirExpr) else None


def external_module_var_ref(name: str, ctx: LowerContext) -> Optional[CppExpression]:
    """Resolve a USE-imported external-module variable to its mangled reference.

    Single source of truth for external-module variable references.  Both
    expression lowering (``_lower_variable``) and I/O lowering (WRITE/READ
    unit-number, ``io_hir._unit_str``) consult this helper, so the two paths
    can never diverge on how an imported variable is referenced.  The defining
    module stays native Fortran, so the C++ side must reference the Fortran-
    mangled linker symbol ``F2C_ABI_MODULE(mod, name)`` (via ``CppVariableRef``
    with ``module_name`` set) instead of a bare identifier.

    Returns a ``CppVariableRef`` carrying the mangled symbol, the inlined
    value of a USE-imported PARAMETER constant (a ``CppLiteral`` when the fold
    stated it, the lowered initializer EXPRESSION when it did not — Fortran
    emits no link symbol for named constants, so the constant's value is what
    the reference means), or ``None`` when *name* is not a USE-imported
    external-module variable in the current unit.

    The return annotation is the ``CppExpression`` base, not ``CppVariableRef``:
    the PARAMETER branches return a literal or an arbitrary lowered expression,
    and every consumer holds the result in a ``CppExpression`` slot
    (``_lower_variable`` returns it directly, ``_lower_array_ref`` passes it to
    ``CppAddrOf``).  The narrower annotation was the error, not the literal.
    """
    if ctx is None:
        return None
    info = external_module_var_info(
        name, ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    if info is None:
        return None
    # PARAMETER constants are inlined at every use site (no link symbol).
    lit = _external_module_param_literal(info)
    if lit is not None:
        return CppLiteral(value=lit, lit_type=info.get("lit_type", ""))
    # ...and one whose value the fold could not state inlines as its
    # INITIALIZER EXPRESSION, lowered here in the consuming unit's context
    # (the same unit whose USE imports the constants the expression's operands
    # name).  A named constant has no link symbol, so this is the reference
    # compiler's behaviour: the constant's value is materialized at the use
    # site (gap_module_param_unfoldable_initializer).
    init_expr = external_module_param_init_expr(info)
    if init_expr is not None:
        lowered = lower_expr(init_expr, ctx)
        if lowered is not None:
            return lowered
    # A converted-module PARAMETER ARRAY carries its rendered initializer and
    # materializes as a LOCAL const array in this file
    # (``_build_external_module_var_globals``) — the whole-array reference is
    # a bare identifier, never the mangled F2C_ABI_MODULE symbol (which would
    # not link: no symbol exists for a PARAMETER).  An EXTERNAL (unconverted)
    # module's PARAMETER array carries no initializer here and links against
    # the native-Fortran read-only storage via the mangled symbol instead.
    if isinstance(info.get("cpp_type"), _CAT) \
            and info.get("init_value") is not None:
        return CppVariableRef(name=info["name"])
    return CppVariableRef(name=info["name"], module_name=info["module"])


def is_descriptor_view(cat: Any) -> TypeGuard[_CAT]:
    """True when *cat* is the native-Fortran descriptor view of a module array.

    The single named predicate for "a USE-imported cross-file module
    ALLOCATABLE/POINTER (deferred-shape) array".  The descriptor-vs-bare-C
    array decision is made once in ModuleUsePass (``is_assumed_shape`` on the
    ``external_module_use`` cpp_type); every lowering consumer reads that
    decision through this name instead of re-inlining
    ``isinstance(CppArrayType) and cat.is_assumed_shape`` (audit 3.15/3.14a).

    Declared ``TypeGuard[CppArrayType]``: the positive result *is* the
    ``isinstance`` check, so a caller that branches on it has genuinely
    established the array shape and may read ``.element_type`` / ``.extents`` /
    ``.lower_bounds``.  Without the guard every consumer had to re-check the
    shape (or read the members off a ``CppType`` that does not declare them).
    """
    return isinstance(cat, _CAT) and cat.is_assumed_shape


def is_bare_array_view(cat: Any) -> TypeGuard[_CAT]:
    """True when *cat* is the bare C-array view of a module explicit-shape array.

    Counterpart of :func:`is_descriptor_view`: explicit-shape
    (non-ALLOCATABLE/non-POINTER) module arrays are flat column-major C
    storage, not descriptors.

    An explicit-shape array declared as ``f2c::farrs`` is NOT one of these
    any more (``type_mapping.module_array_is_farrs`` is the authority for
    that declaration): it carries the same readable interface every other
    array in the body has, so it takes the ordinary path rather than the
    raw-storage one.  Keeping this predicate and the emitter's declaration
    decision on ONE function is what stops a translation unit from
    disagreeing with its own header about a cross-unit symbol's type.

    Declared ``TypeGuard[CppArrayType]`` for the same reason as its
    counterpart: a true result means the value really is a ``CppArrayType``.

    ALWAYS FALSE, and deliberately so: there is no bare C array left to
    describe.  Every array declaration is a container with a 1-based
    ``operator()`` and the runtime defines no ``operator[]`` at all, so the
    column-major fold this predicate used to gate has nothing to subscript.
    It is kept as a named predicate (rather than deleted with its call
    sites) so the several readers answer one place while they are
    unwound; each of them now takes its readable form.
    """
    return False


def _wrap_bare_array_view(base: CppExpression,
                          info: ExternalModuleVarInfo) -> CppExpression:
    """Wrap a bare external-module C-array reference into an ``f2c::arr`` view.

    ``info`` is the ``external_module_var_info`` dict whose ``cpp_type`` is a
    bare (explicit-shape, non-descriptor) ``CppArrayType`` — the imported
    array is flat column-major storage in the native-Fortran object
    (``extern T F2C_ABI_MODULE(mod, name)[N]``) with no ``.to_arr()``, so the
    runtime array intrinsics / whole-array assignment need a non-owning
    ``f2c::arr<T, N>(base, std::array<int, N>{...})`` view over it.  The
    extents come from the CppIR type (compile-time), the only place the
    shape is known; the runtime view constructor + ``operator=`` (write-back
    into the view's memory / scalar broadcast) provide the Fortran
    whole-array semantics (src/runtime/array_v2.h).
    """
    from src.type_mapping import ARR_TEMPLATE as _ARR_TPL
    from src.type_mapping import module_array_is_farrs as _is_farrs
    # The record's cpp_type is a bare (non-descriptor) CppArrayType — that is
    # the precondition of this helper, checked by the caller's
    # ``is_bare_array_view``.
    cat = info["cpp_type"]
    assert isinstance(cat, _CAT)
    # A module array declared ``f2c::farrs`` needs NO wrapping: the whole
    # reason this helper exists is that a bare C array has no ``.to_arr()``,
    # no ``operator()`` and no write-back, so the intrinsics and whole-array
    # assignment must be handed a view instead.  ``farrs`` IS that view —
    # inline storage, with the section operators and the assignment
    # operators already on it — so wrapping it in ``f2c::arr<T,N>(base,
    # dims)`` fails to compile (that constructor takes a raw pointer) and
    # would be a second, redundant view if it did.  Handing back the name
    # unchanged keeps this function's contract ("make the operand usable")
    # while the DECLARATION decides which type that is — the same split
    # ``is_bare_array_view`` implements, sharing one authority
    # (``module_array_is_farrs``) so the two can never disagree.
    if _is_farrs(cat):
        return base
    _rank = len(cat.extents)
    _elem = _emit_type_str(cat.element_type)
    _dims = ", ".join(str(e) for e in cat.extents)
    return CppTemplateInstantiation(
        template_name=_ARR_TPL,
        template_args=[_elem, str(_rank)],
        ctor_args=[base,
                   CppLiteral(value=f"std::array<int, {_rank}>{{{_dims}}}")])


def external_module_var_is_descriptor(name: str, ctx: LowerContext) -> bool:
    """True when *name* is a USE-imported cross-file module ALLOCATABLE/POINTER
    (deferred-shape) array.

    Such a variable's linker symbol is a Fortran array descriptor
    (``f2c::fortran_array``) — its raw-pointer accessor is ``.base()``, not
    ``.data()``.  ``external_module_use`` is the authority for the deferred-
    shape flag (``is_assumed_shape``), matching the descriptor paths in
    stmt_hir (``.fill()``) and _lower_array_ref (``operator()``).  The
    descriptor view holds whether the defining module is converted or stays
    native: a module ALLOCATABLE array's linker symbol is a compiler
    descriptor either way (gap_module_arr_decl_conflict).
    """
    info = external_module_var_info(
        name, ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    if info is None:
        return False
    return is_descriptor_view(info.get("cpp_type"))


def abi_descriptor_actual_ref(name: str,
                              ctx: LowerContext) -> Optional[CppExpression]:
    """The reference to an actual that IS ALREADY the native-Fortran descriptor
    object (``f2c::array<T,R,f2c::abi>``), or ``None``.

    Three shapes of actual are bound as that descriptor, and they are one rule
    — "this name's C++ object is the descriptor itself":

    * a USE-imported cross-file module deferred-shape array, whose linker
      symbol is the compiler's descriptor (the C++ name is the mangled
      module symbol);
    * a DUMMY parameter of the current unit declared assumed-shape and
      non-CHARACTER, which the ABI binds as
      ``f2c::array<T,R,f2c::abi>& name = *cast(_p_name)``
      (``calling._emit_scalar_derefs``); and
    * a LOCAL ALLOCATABLE/POINTER (deferred-shape) array, which
      ``CppArrayType.owning_descriptor`` declares as that descriptor object so
      the callee's ALLOCATE lands on the caller's array (the reason the flag
      exists).

    All three denote the descriptor OBJECT, so an assumed-shape dummy they are
    passed to takes that object by ADDRESS — zero copy — rather than a
    descriptor rebuilt from ``.data()``.  A descriptor has a ``data`` FIELD
    and no ``data()`` method, so the rebuild does not even compile; and the
    object IS the descriptor the callee wants, so no rebuild is needed.

    A CHARACTER assumed-shape actual is bound as ``fstrs_view`` (the ABI slot
    carries the element length), NOT the descriptor, so it is excluded: its
    descriptor must still be built from the view's buffer.  The one exception
    is an ALLOCATABLE one, whose view OWNS the caller's descriptor (see
    ``abi.calling._emit_assumed_char_derefs``): that name's C++ object can
    hand the descriptor back, and the returned expression is the descriptor
    object itself, so the caller forwards the CALLER's array — a rebuilt
    descriptor would be a temporary, and the callee's ALLOCATE would land on
    the temporary instead (measured: ``n=0`` where gfortran gives 3).
    """
    if external_module_var_is_descriptor(name, ctx):
        return external_module_var_ref(name, ctx)
    sym = ctx.global_symbols.get(name)
    cat = getattr(sym, 'cpp_type', None) if sym is not None else None
    from src.abi.calling import is_assumed_shape_char_array
    if is_descriptor_view(cat):
        if getattr(cat, 'owning_descriptor', False):
            # A local owning descriptor is a plain body-local object: named
            # exactly as the body declares it.  Checked BEFORE the CHARACTER
            # exclusion below: that exclusion is about a CHARACTER assumed-shape
            # DUMMY (which the ABI binds as ``fstrs_view``, not the descriptor),
            # but a local ALLOCATABLE CHARACTER array IS the descriptor object
            # (an element type with a run-time length updates in place), so it
            # is passed by address exactly like the numeric case.
            return CppVariableRef(name=cpp_name_of(ctx.global_symbols, name))
        if is_assumed_shape_char_array(cat):
            if (getattr(sym, 'is_allocatable', False)
                    and name in (ctx.unit_param_names or set())):
                # An ALLOCATABLE assumed-length CHARACTER array dummy owns the
                # descriptor its ``fstrs_view`` binding is built over, so the
                # descriptor is reached through the view — the expression is
                # the object the caller's ``&`` (call_hir) turns into the ABI
                # slot.  The ALLOCATABLE attribute is read from the symbol
                # table, which is where the declaration records it (the same
                # fact ``abi.calling`` reads off the CppParam).
                from src.cpp_ir.expressions import CppDeref as _CD, \
                    CppStaticCast as _CSC
                from src.abi.names import char_array_desc_fn_name
                from src.type_mapping import (
                    fstring_type_name, fortran_descriptor_type_name)
                _rank = len(cat.extents)
                return _CD(inner=_CSC(
                    target_type=fortran_descriptor_type_name(
                        fstring_type_name(0), _rank) + "*",
                    inner=CppFunctionCall(
                        name=char_array_desc_fn_name(),
                        args=[CppVariableRef(
                            name=cpp_name_of(ctx.global_symbols, name))])))
            return None
        if name in (ctx.unit_param_names or set()):
            # Named as the BODY binds it: the prologue's ``cpp_name`` (a
            # dummy colliding with a C++ keyword or a Fortran intrinsic is
            # escaped there — ``default`` -> ``default_``, ``size`` ->
            # ``size_``), so this reference and the ABI deref block cannot
            # disagree on the identifier.
            return CppVariableRef(name=cpp_name_of(ctx.global_symbols, name))
    return None


def param_global_is_bare_array(name: str, ctx: LowerContext) -> bool:
    """True when *name* resolves — in the CURRENT unit — to a PARAMETER
    array constant, which is emitted as a file-scope static bare C array.

    A PARAMETER array is emitted as a file-scope static bare C array
    (``static T name[N]`` — ``is_c_array=True`` in ``_build_param_globals``,
    because the ``{...}`` initializer list requires raw C array syntax).  It
    has no ``.data()`` member, so a whole-array actual argument must pass the
    array name itself (which decays to the data pointer).

    The scoped symbol table is the semantic authority: a PARAMETER is
    program-unit scoped, so the bare-array classification holds only when
    *name*'s symbol in THIS unit (its own scope, or a host unit via
    association) is a PARAMETER array.  A same-named local array in another
    unit is an independent entity and must pass ``.data()`` — the
    project-wide ``ctx.param_globals`` name set cannot discriminate the two
    (gap_param_global_name_shadow; the same lesson as
    decl_hir._should_skip_implicit_decl / gap_parameter_global_conflict).

    The answer IS the emitter's ``is_c_array`` flag — the one fact that says
    the declaration was written as a bare C array.  It used to be re-derived
    here as "a ``CppArrayType`` with non-empty extents", which agreed only
    while every PARAMETER array was a bare C array: a compile-time-shaped
    PARAMETER array is now declared ``f2c::array`` (the same readable form
    every other statically-shaped array gets), and the re-derivation kept
    classifying it as bare — so the call site passed the ARRAY OBJECT where
    a ``void*`` was expected (BMQMEM: ``cannot convert 'f2c::array<int>' to
    'void*'``).  Reading the flag keeps classification and emission on one
    source, which is what the paragraph above always claimed.
    """
    if not name:
        return False
    from src.cpp_ir.cpp_types import CppArrayType as _CppArr
    sym = ctx.global_symbols.get(name.lower())  # unit scope → host chain → global
    if sym is None or not sym.is_parameter:
        return False
    pt = sym.cpp_type
    return (isinstance(pt, _CppArr) and bool(pt.extents)
            and bool(getattr(pt, 'is_c_array', False)))


def external_module_var_is_bare_array(name: str, ctx: LowerContext) -> bool:
    """True when *name* is a USE-imported cross-file module explicit-shape
    (non-ALLOCATABLE/non-POINTER) array.

    Such a variable's linker symbol is flat column-major storage in the
    native-Fortran object — the exact ABI counterpart of ``is_descriptor``
    (the deferred-shape case, whose symbol is a descriptor).  Its C++ view is
    a bare C array (``extern T F2C_ABI_MODULE(mod, name)[N]``, emitted by the
    header path in ``_emit_header_global_vars``), so a whole-array reference
    has no ``.data()`` member: the array name itself decays to the data
    pointer.  Same ``external_module_use`` authority and the same
    ``is_assumed_shape`` discriminator as ``_lower_external_module_array``
    (``[]`` subscript for explicit-shape, ``operator()`` for descriptor).
    """
    info = external_module_var_info(
        name, ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    if info is None:
        return False
    return is_bare_array_view(info.get("cpp_type"))


# Identifier token inside an extent expression (``n-1``, ``7*ndofl``, ...).
# Extents are captured as raw C++ expression strings, so the mangling pass
# scans each one token-by-token rather than requiring the whole extent to be
# a bare identifier — the pure-symbol case is just the single-token case.
_IDENT_RE = re.compile(r"[A-Za-z_]\w*")


def _own_module_var_ref_for(name: str, own_module_vars: Optional[Dict],
                            symbols: Optional[ScopedSymbolTable] = None
                            ) -> Optional[CppVariableRef]:
    """Context-free own-module variable lookup: mangled ref, or None.

    A CONTAINS child of a module references the host module's PUBLIC
    variables through host association; those are DEFINED under the
    Fortran-mangled symbol ``F2C_ABI_MODULE(mod, var)`` (see
    ``LowerToCppIRPass._lower_module_body``), so the reference must render
    the same symbol.  A name that RESOLVES elsewhere — the child's own
    declaration, or a declaration of one of its host units — shadows the
    module variable (Fortran name resolution, F2018 19.3: the host
    association chain is searched before the module scope the name came
    from) and returns None so the caller keeps the bare identifier.

    This is the single own-module authority shared by the expression path
    (``_own_module_var_ref``) and the array-extent path
    (``_mangle_extent_token``), so the two can never diverge on how a
    host-associated module variable is rendered in a dimension expression.
    """
    low = (name or "").lower()
    own_mod = (own_module_vars or {}).get(low)
    if own_mod and not _own_module_var_is_shadowed(low, own_mod, symbols):
        return CppVariableRef(name=low, module_name=own_mod)
    return None


def _own_module_var_is_shadowed(name: str, module: str,
                               symbols: Optional[ScopedSymbolTable]) -> bool:
    """Whether *name* resolves to a declaration other than *module*'s own.

    The question is the symbol table's to answer, and it is asked exactly as
    Fortran asks it (``ScopedSymbolTable.lookup``: the unit's own scope, then
    the host-association chain innermost first, then the module/global
    scope).  The module's OWN declaration of the variable is the fallback,
    never the first candidate, so both of its registrations — the module's
    unit scope and the global scope ModuleUsePass installs the same object
    into — mean "this reference IS the module variable".

    Everything else resolution reaches shadows it, with one exception: a
    symbol that carries no declaration attribute is not a declaration and
    cannot shadow (``_is_declared_entity`` — the same discriminator, in the
    same order, as this file's sibling authority
    ``_external_module_var_info_shadowed``).  A CONTAINS child's own scope
    holding only a usage placeholder (``_annotate_unit_usage``'s minted
    symbol) therefore still resolves to the host module's variable.

    One invariant holds these identity comparisons together with the rest of
    the file: every symbol here is reached through ``symbols.lookup``, the
    resolution ``external_module_var_info`` also keys on (its callers
    establish the symbol table's current unit first).  The scoped accessors
    (``lookup_in_unit`` / ``lookup_global``) answer name-only questions and
    are correct only because they are asked the same name ``lookup`` was; a
    module's own key would be an identity, not this question.

    Probing the child's own scope alone (the previous rule) missed the host
    hop, so ``step``'s ``p`` — its host ``clone_walk``'s INTEGER — was
    rendered as the module's ``F2C_ABI_MODULE(gap_shadow_mod, p)``, a
    ``type(json_value)``, and the generated C++ did not compile
    (gap_host_scope_shadowed_by_module_scope).  The same defect class as the
    type-resolution pass's probe order, which is fixed in the same way there.
    """
    if symbols is None:
        return False
    resolved = symbols.lookup(name)
    if resolved is None:
        return False
    if resolved is symbols.lookup_in_unit(module, name):
        return False
    if resolved is symbols.lookup_global(name):
        return False
    return _is_declared_entity(resolved)


def _mangle_extent_token(token: str, external_module_use: Optional[Dict],
                         file_id: str, unit_name: str, parent_unit_name: str,
                         symbols: Optional[ScopedSymbolTable] = None,
                         own_module_vars: Optional[Dict] = None,
                         lower_ctx: Optional[LowerContext] = None) -> str:
    """Render one identifier token inside an extent expression.

    Returns the Fortran-mangled ``F2C_ABI_MODULE(mod, name)`` reference for a
    USE-imported external-module variable (or its inlined literal for a
    PARAMETER constant — Fortran emits no link symbol for a named constant),
    and the token unchanged for every other identifier (local variable, dummy
    argument, literal-free word, ...).  The lookup + render authority is
    exactly the one expression lowering uses (``external_module_var_info`` +
    ``_external_module_param_literal`` + ``CppVariableRef``), so the extent
    path and the expression path can never diverge on a same-named variable.

    When the token is not a USE import, it may still be a host-associated
    variable of the token's own module (a CONTAINS child's automatic array
    extent referencing a module PUBLIC variable) — rendered under the same
    ``F2C_ABI_MODULE`` symbol via ``_own_module_var_ref_for``, the same
    authority the expression path uses (``_own_module_var_ref``).  The
    external-module lookup runs first (a child's own USE import shadows host
    association, mirroring ``_lower_variable``), then the own-module lookup.
    """
    info = external_module_var_info(
        token, external_module_use, file_id, unit_name, parent_unit_name,
        symbols)
    if info is not None:
        lit = _external_module_param_literal(info)
        if lit is not None:
            return lit
        # A constant the fold could not state inlines as its (name-free)
        # initializer EXPRESSION, exactly as the expression path does
        # (``external_module_var_ref``) — a named constant's value IS its
        # reference, in a dimension expression as much as in an operand.  The
        # mangled symbol would be a name no translation unit defines (the
        # constant's own definition is internal-linkage), so the extent could
        # not compile (gap_module_param_unfoldable_initializer / array-bound).
        init_expr = external_module_param_init_expr(info)
        if init_expr is not None and lower_ctx is not None:
            lowered = lower_expr(init_expr, lower_ctx)
            if lowered is not None:
                return lowered.render()
        return CppVariableRef(
            name=info["name"], module_name=info["module"]).render()
    own_ref = _own_module_var_ref_for(token, own_module_vars, symbols)
    if own_ref is not None:
        return own_ref.render()
    return token


def mangle_external_module_extents(cpp_type: CppType,
                                   external_module_use: Optional[Dict],
                                   file_id: str, unit_name: str,
                                   parent_unit_name: str = "",
                                   symbols: Optional[ScopedSymbolTable] = None,
                                   own_module_vars: Optional[Dict] = None,
                                   lower_ctx: Optional[LowerContext] = None
                                   ) -> CppType:
    """Rewrite CppArrayType extents referencing USE-imported external-module vars.

    Array extents are captured as raw expression strings during type resolution
    (``CppArrayType.extents``).  When a defining module stays native Fortran, a
    USE-imported variable used in an explicit-shape extent must reference the
    Fortran-mangled linker symbol ``F2C_ABI_MODULE(mod, name)`` — a bare
    identifier is never declared in the generated TU → BUILD_FAIL.  The extent
    may be a compound expression (``ndofl-1``, ``7*ndofl``), so every
    identifier token is scanned, not just a pure-symbol extent.

    Single authority for array-extent mangling: the dummy-argument path
    (``unit_hir.build_unit_params``) and the local automatic-array declaration
    path (``stmt_hir._decl_emit_var``) both call this helper, so the two paths
    can never diverge on how an imported variable is rendered.  Lookup and
    render reuse the same authorities as expression lowering
    (``external_module_var_info`` + ``CppVariableRef``), never a parallel rule.
    ``own_module_vars`` (a module's PUBLIC variable → module-name map, the same
    map the expression path reads through ``_own_module_var_ref``) extends the
    same single authority to a CONTAINS child's host-associated module
    variables used in a dimension expression.

    ``lower_ctx`` (optional) is the calling unit's lowering context, used for
    the one import that has no linker symbol to reference: a CONSTANT whose
    value the fold could not state, which inlines as its (already name-free)
    initializer expression — the same inlining the expression path performs
    (``external_module_var_ref``), because a named constant's value is what
    its reference means.  Callers with a context pass it; those without keep
    the mangled-symbol fallback rather than inventing a scope.
    """
    if not isinstance(cpp_type, _CAT) or not cpp_type.extents:
        return cpp_type
    new_extents: List[str] = []
    changed = False
    for e in cpp_type.extents:
        if not isinstance(e, str) or "F2C_ABI_MODULE(" in e \
                or not _IDENT_RE.search(e):
            # Non-string / already-mangled (linker-symbol spelling, not import
            # references — idempotence guard) / digit-or-sentinel extents
            # (``10``, ``0``, ``*``) never reference an imported variable.
            new_extents.append(e)
            continue
        new_e = _IDENT_RE.sub(
            lambda m: _mangle_extent_token(
                m.group(0), external_module_use, file_id, unit_name,
                parent_unit_name, symbols, own_module_vars, lower_ctx),
            e)
        if new_e != e:
            changed = True
        new_extents.append(new_e)
    if not changed:
        return cpp_type
    return _CAT(
        element_type=cpp_type.element_type, extents=new_extents,
        lower_bounds=cpp_type.lower_bounds,
        is_c_array=cpp_type.is_c_array,
        is_assumed_size=cpp_type.is_assumed_size,
        is_assumed_shape=cpp_type.is_assumed_shape,
        view_base=cpp_type.view_base)


def _current_param(name: str, ctx: LowerContext) -> Any:
    """THIS unit's ``HirParam`` for dummy *name*, or None.

    ``HirParam`` is the authority for a dummy's ABI shape, and it is asked
    HERE rather than through ``ctx.global_symbols``: the scoped table keys a
    unit by NAME alone, so a dummy as ordinary as ``message`` shared by
    several units collapses to one entry and whichever unit was registered
    last answers (the same scope-pollution vector
    ``_declared_param_attr`` documents).  ``ctx.current_hu`` is the unit being
    lowered (a CONTAINS child while its body lowers —
    ``_lower_contains_lambdas`` switches it).
    """
    hu = getattr(ctx, 'current_hu', None)
    if hu is None:
        return None
    low = name.lower()
    for hp in getattr(hu, 'params', []) or []:
        if (hp.name or "").lower() == low:
            return hp
    return None


def _declared_param_attr(name: str, ctx: LowerContext, attr: str) -> bool:
    """Whether THIS unit's own declaration of dummy *name* carries *attr*.

    ``HirParam`` — the unit's parameter list — is the authority for a dummy's
    ABI shape, and it is asked HERE rather than through
    ``ctx.global_symbols``: the scoped table keys a unit by NAME alone, so a
    dummy as ordinary as ``message`` shared by several units collapses to one
    entry and whichever unit was registered last answers (the same
    scope-pollution vector ``_unit_declared_cpp_type`` documents).  Asked for
    ``is_assumed_char``, that written-back flag reads back **False** whenever
    a later plain-CHARACTER dummy of the same name overwrote it, even though
    this unit's own ``HirParam`` carries it (measured on
    ``gap_generic_arity_optional``: ``MESSAGE`` is assumed-length in both
    CHECK_STAT and CHECK_LOGICAL, but the flat table answered for neither).

    ``ctx.current_hu`` is the unit being lowered (a CONTAINS child while its
    body lowers — ``_lower_contains_lambdas`` switches it).  A name it does
    not declare — an ENTRY point's own dummy list, which lowering does not
    track on ``current_hu`` — falls through to the symbol table rather than
    answering False, so the helper never asserts an attribute for a dummy it
    cannot see (that read is the one this helper exists to distrust, but it is
    no worse than the behaviour before it, and answering False would silently
    reintroduce the wrong binding).
    """
    hp = _current_param(name, ctx)
    if hp is not None:
        return bool(getattr(hp, attr, False))
    sym = ctx.global_symbols.get(name)
    return bool(sym and getattr(sym, attr, False))


def _lower_variable(expr: HirVariable, ctx: LowerContext) -> CppExpression:
    """Convert HirVariable to CppVariableRef with name mangling.

    Handles:
    - Function return variable mapping (fun → _ret_fun_)
    - ENTRY return variable mapping
    - Intrinsic name collision avoidance (via DeclResolutionPass cpp_name)
    - OPTIONAL parameters: emit *static_cast<T*>(_p_name) inline
    """
    name = expr.name.lower()

    # OPTIONAL param reference: emit inline dereference from void* pointer.
    # These params were NOT dereferenced in the function prologue (to avoid
    # crashing on nullptr), so we generate the cast at each use site.  The
    # predicate is the scoped symbol table's, so a CONTAINS child that names
    # its HOST's OPTIONAL dummy takes the same path (host association).
    if _is_optional_dummy(name, ctx):
        return _lower_optional_param_ref(name, ctx)

    # Map function name to mangled return variable
    ret = _ret_var_name(name, ctx)
    if ret is not None:
        return CppVariableRef(name=ret)

    # USE-imported variable from an external (unconverted) module: reference
    # its Fortran-mangled linker symbol (F2C_ABI_MODULE) instead of a bare name.
    ext_ref = external_module_var_ref(name, ctx)
    if ext_ref is not None:
        return ext_ref

    # USE, INTRINSIC-module named constant (IEEE_QUIET_NAN, ...): emit its
    # C++ runtime reference (e.g. f2c::ieee_quiet_nan).  These are standard
    # entities of the intrinsic modules — resolved from the intrinsic tables
    # (src/intrinsics.py), never from the symbol table (they are not declared
    # in Fortran source) and never from external-module linkage (no native
    # symbol exists).
    # ...and the ones whose C++ form is the VALUE itself (IOSTAT_END = -1,
    # C_NULL_CHAR = '\\0'): emitted as the literal the entity table states,
    # never through safe_ident — a literal is not an identifier.
    #
    # The KIND parameters of those modules (ISO_FORTRAN_ENV INT64, ...) are
    # the same shape again, with their value taken from the kind table — the
    # one authority the parser's bridge, ``eval_kind_constant`` and
    # ``ExprTypeResolutionPass`` read for those numbers (F2018 16.10.2).
    #
    # All of this is asked only when the name denotes NO declared entity in
    # this scope.  An intrinsic-module entity is never declared in Fortran
    # source, so its name is free to be declared by the program: a
    # unit-local ``integer :: c_int`` is a different entity that wins, the
    # same way the unit's own declarations win every other resolution in
    # this function.  Answering the identifier from the table regardless
    # emitted the kind NUMBER in its place (``c_int = 5`` came out as
    # ``4 = 5``).
    if ctx.global_symbols.get(name) is None:
        from src.intrinsics import (intrinsic_module_constant_value as _imcv,
                                    intrinsic_module_kind_value as _imkv)
        _c_val = _imcv(name)
        if _c_val is not None:
            return CppLiteral(value=_c_val[1])
        c_ref = intrinsic_module_constant_ref(name)
        if c_ref is not None:
            # Pure C++ literal values (e.g. ISO_C_BINDING C_NULL_PTR →
            # nullptr) must not go through safe_ident — a keyword would be
            # escaped to a different identifier.
            if c_ref == "nullptr":
                return CppLiteral(value="nullptr")
            return CppVariableRef(name=c_ref)
        _k_val = _imkv(name)
        if _k_val is not None:
            return CppLiteral(value=_k_val[1])

    # A CONTAINS child of the defining module references its own PUBLIC module
    # variables through host association; those are DEFINED under the
    # Fortran-mangled symbol (F2C_ABI_MODULE(mod, var) — see
    # LowerToCppIRPass._lower_module_body), so the reference must render the
    # same symbol.  A child-local declaration of the same name shadows the
    # module variable (lookup_current resolves it first) and must keep its
    # bare identifier.
    own_ref = _own_module_var_ref(name, ctx)
    if own_ref is not None:
        return own_ref

    # Use cpp_name for known parameters too (consistent with extent resolution
    # in DeclResolutionPass, which resolves array extents using cpp_name).
    # E.g. subroutine param 'size' collides with intrinsic SIZE → use 'size_'.
    if _is_unit_param(name, ctx):
        return _cpp_var_ref(name, ctx) or CppVariableRef(name=name)

    # Resolve USE-rename alias to original module name
    orig_name = resolve_rename(name, ctx)
    if orig_name != name:
        return _cpp_var_ref(orig_name, ctx) or CppVariableRef(name=orig_name)

    # Use cpp_name from global_symbols (computed by DeclResolutionPass)
    ref = _cpp_var_ref(name, ctx)
    if ref is not None:
        return ref

    # Fallback: avoid collision with Fortran intrinsic function names
    from src.intrinsics import FORTRAN_INTRINSIC_TO_C as _FITC, INTRINSIC_NAMES as _IN
    if name.upper() in _FITC or name.upper() in _IN:
        from src.cpp_ir.emitter import emit_abi_func_name
        return CppVariableRef(name=emit_abi_func_name(name))

    return CppVariableRef(name=name)


def _lower_optional_param_ref(name: str, ctx: LowerContext) -> CppExpression:
    """Lower an OPTIONAL param reference as an inline void* deref cast.

    An OPTIONAL CHARACTER dummy is excluded: its prologue binding is an
    ``f2c::fstring_view`` (the ABI shape ``is_assumed_char`` selects), not a
    dereferenced ``fstring<N>``.  Rebuilding it here as
    ``*static_cast<f2c::fstring<N>*>(_p_name)`` read the FULL object at the
    argument's address, and the ABI passes a string BUFFER there — so the
    length ``N`` came from the first bytes of the characters themselves
    (measured: ``MESSAGE = 'boom'`` printed ``message: `` and nothing else,
    because the object's length field landed on the string's own bytes).
    The reference must name the binding the prologue declared, exactly as a
    non-OPTIONAL character dummy's reference already does.

    An ARRAY dummy is excluded for the same reason and by the same rule: the
    prologue binds it to whatever object the unified ABI passes BY ADDRESS
    (``abi.calling`` — an assumed-shape dummy to its ``fortran_array``
    DESCRIPTOR, every other shape to a non-owning ``f2c::arr`` VIEW), while
    the scalar deref below dereferences a ``CppArrayType`` into the ``f2c::arr``
    OBJECT the caller's elements begin with.  Those two readings happen to
    share ``operator()``, so the body LOOKED right — but they carry different
    metadata (the descriptor's is in the argument, the view's would be the
    caller's element bytes), and anything that reads the SHAPE through the
    wrong one is wrong: the elemental expansion's loop bound
    ``f2c::size((*static_cast<f2c::array<T>*>(_p_src)))`` answered 1 for a
    3-element actual (gap_whole_array_conversion_assign_variant).
    """
    if _declared_param_attr(name, ctx, 'is_assumed_char'):
        # The prologue's view, named exactly as the prologue names it
        # (_safe_param_name: the symbol's cpp_name, else the safe identifier).
        return _cpp_var_ref(name, ctx) or CppVariableRef(name=_safe_ident(name))
    hp = _current_param(name, ctx)
    if hp is not None and isinstance(getattr(hp, 'cpp_type', None), _CAT):
        # The ABI authority, as ``_declared_param_attr`` asks it: the unit's
        # own ``HirParam`` is what the prologue's deref block was built from
        # (``unit_hir``), so this answer cannot disagree with the binding the
        # reference names.  The symbol table is NOT asked — it keys a unit by
        # NAME, so a similarly named dummy elsewhere answers for this one.
        return _cpp_var_ref(name, ctx) or CppVariableRef(name=_safe_ident(name))
    from src.abi.calling import param_void_ptr_name as _pvn
    from src.abi.mangle import safe_ident as _si
    from src.cpp_ir.nodes import CppParam as _CppParam
    from src.cpp_ir.cpp_types import CppFundamentalType as _CFT
    sym = ctx.global_symbols.get(name)
    if sym and sym.cpp_type:
        target_type = _emit_type_str(sym.cpp_type)
    else:
        target_type = default_int_type_name(ctx.int_width)  # unknown type → file default
    ptr_name = _pvn(_CppParam(name=_si(name), type=_CFT("void", 0),
                              is_void_ptr=True))
    return CppPtrDeref(ptr_name=ptr_name, target_type=target_type)


def contained_ident(name: str, ctx: LowerContext) -> Optional[str]:
    """The C++ identifier a CONTAINS child is emitted and called under.

    ``ctx.contained_names`` holds the child's FORTRAN name — the semantic
    authority for "this name is an internal procedure".  The child lowers to
    a C++ LAMBDA, and a lambda's name is a C++ identifier, which a Fortran
    identifier need not be: nothing is reserved outside a type-spec (F2018
    6.3.2), so ``function double(x)`` is legal Fortran and
    ``auto double = [&]...`` is not C++.  The child's name therefore takes
    the same escape every other emitted identifier takes
    (``AbiTarget.safe_ident`` — AGENTS.md invariant 4), not a second rule.

    ONE function answers both halves — "is this name an internal procedure"
    and "what identifier does it carry" — because the declaration site
    (``lower_to_cppir._lower_one_contained``) and every call site
    (``call_hir``, this module's ``_lower_user_call``) must agree: a call
    that escaped the name while the declaration did not is the same defect
    with the sign flipped.  ``None`` when *name* is not a CONTAINS child, so
    each site's membership test IS the lookup.
    """
    n = (name or "").lower()
    if n not in ctx.contained_names:
        return None
    return _safe_ident(n)


def is_array_result_var(name: str, ctx: LowerContext) -> bool:
    """True when *name* IS the current unit's ARRAY-valued result variable.

    An array result has no scalar ``_ret_<name>_`` slot: the body writes
    through a body-local ``f2c::arr`` VIEW of the hidden result buffer, named
    after the result variable (``_array_result_view_init``).  So the same
    Fortran name maps to two different C++ identifiers depending on the
    result's RANK, and every reference-side mapping has to ask which — a
    scalar rename here names a variable no declaration creates.  One
    predicate, read by both the reference mappings (``_ret_var_name``,
    ``_rename_ret_target``, the substring target) and the declaration skip
    (``_decl_should_skip``), so the sides cannot disagree.
    """
    return bool(ctx.array_result_var) and name == ctx.array_result_var


def _is_host_associated(name: str, ctx: LowerContext) -> bool:
    """True when *name* is reached by HOST ASSOCIATION, not declared here.

    The result-variable clauses name an entity of an ENCLOSING unit, so a
    CONTAINS child that declares its own dummy or local with the same name
    shadows it — Fortran gives the inner declaration precedence, and its
    reference must keep that declaration's spelling.  ``lookup_current``
    answers exactly one question from the scoped symbol table's single
    authority: is this name declared in the CURRENT unit's own scope?  A HIT
    means the child's declaration wins (measured: ``function f`` CONTAINS
    ``subroutine inner(f, out)`` reading ``f(1:2)`` — the child's dummy,
    which is NOT ``_ret_f_``); None means the name is reached only through
    the host chain, which is the case the clause exists for.
    """
    return ctx.global_symbols.lookup_current(name) is None


def _host_result_var_name(name: str, ctx: LowerContext) -> Optional[str]:
    """The host unit's result variable, mapped to the identifier the HOST
    emitted for it, or None when *name* is not it.

    A CONTAINS child is lowered as a C++ lambda ``[&]``, and a lambda captures
    what the ENCLOSING scope has — so a reference to the host's result
    variable must carry the SAME identifier the host's own body used.  That
    identifier is not the Fortran name: a scalar result is the prologue's
    ``_ret_<unit>_`` slot, and an ARRAY result is the body-local view named
    after the result variable (``_apply_array_result_view``).  Two result
    SHAPES, two C++ names — and this clause used to know only the first, so a
    reference to an array-valued host result kept the Fortran name and named
    a declaration no scope creates
    (gap_contains_host_array_result_var).

    The verdict reads the host's record in ``callee_signatures`` — the ONE
    place a unit's ``kind``, ``return_type`` and RESULT-clause name are
    registered for every consumer.  The host's key there is its NAME (the map
    is name-keyed), which is exactly what ``parent_unit_name`` carries; the
    result variable's own name is then read from the record rather than
    assumed, because ``function f(x) result(res)`` registers under ``f``.
    """
    if not ctx.parent_unit_name:
        return None
    info = ctx.callee_signatures.get(ctx.parent_unit_name)
    if info is None:
        return None
    from src.hir.nodes import HirUnitKind
    if info.get("kind") is not HirUnitKind.FUNCTION:
        # An ENTRY or a MODULE / PROGRAM / SUBROUTINE host has no ``_ret_``
        # slot to capture.  A name equal to such a host's own name is a
        # legitimate declaration (a module's dummy may carry the module's
        # name — ``subroutine g(reg_mod, out)`` inside ``module reg_mod``)
        # and must not be renamed to an identifier no declaration creates.
        return None
    # Without a RESULT clause the function's own name IS the result variable
    # (F2018 15.6.2.4); with one, only the RESULT name denotes it.  Either
    # way the comparison is against the HOST's names, which is what makes a
    # child's own same-named dummy a shadow rather than a capture.
    host_result = info.get("result_name") or ctx.parent_unit_name
    if name != host_result or not _is_host_associated(name, ctx):
        return None
    # Scalar result: the host's ``_ret_<unit>_`` slot.  Array result: the
    # host's body-local view, whose identifier is the result variable's own
    # name — and a name that is not declared in the child's scope IS that
    # view, captured by ``[&]``.
    if ctx.parent_unit_name in (ctx.array_result_functions or set()):
        return name
    return f"_ret_{ctx.parent_unit_name}_"


def _ret_var_name(name: str, ctx: LowerContext) -> Optional[str]:
    """Map a function/ENTRY/RESULT name to its mangled return variable.

    Covers three situations, in order: the CURRENT unit's own result (the
    unit's name, an ENTRY's name, or its RESULT clause), the HOST's result
    reached by host association (``_host_result_var_name``), and nothing
    else.
    """
    if is_array_result_var(name, ctx):
        # Array-valued result: the name IS the view declaration's identifier;
        # there is no ``_ret_`` slot to rename to.
        return None

    if name == ctx.unit_name or name in ctx.entry_names:
        return f"_ret_{name}_"
    host_ret = _host_result_var_name(name, ctx)
    if host_ret is not None:
        return host_ret
    if ctx.result_name and name == ctx.result_name:
        return f"_ret_{ctx.unit_name}_"
    return None


def _cpp_var_ref(name: str, ctx: LowerContext) -> Optional[CppVariableRef]:
    """Resolve a variable's cpp_name (DeclResolutionPass) as a reference."""
    sym = ctx.global_symbols.get(name)
    if sym and sym.cpp_name:
        return CppVariableRef(name=sym.cpp_name)
    return None


def _own_module_var_ref(name: str, ctx: LowerContext) -> Optional[CppVariableRef]:
    """Mangled reference to an own-module PUBLIC variable, or None.

    A CONTAINS child of the defining module references its own PUBLIC module
    variables through host association; those are DEFINED under the
    Fortran-mangled symbol (F2C_ABI_MODULE(mod, var) — see
    LowerToCppIRPass._lower_module_body), so the reference must render the
    same symbol.  A child-local declaration of the same name shadows the
    module variable (lookup_current resolves it first) and returns None so
    the caller keeps the bare identifier.

    This is the single own-module authority: every own-module reference
    path — scalar (``_lower_variable_ref``), array subscript
    (``_lower_array_ref``), 1-D section/substring read
    (``_lower_substring_ref``), 1-D section write (stmt_hir's
    ``_lower_nonstring_substring_assign`` / ``_lower_1d_slice_constructor``),
    pointer assignment (stmt_hir's ``_own_module_ref_or_ident``), and
    array-extent mangling (``_mangle_extent_token``) — reads the same
    ``own_module_vars`` map plus the scoped symbol table through the shared
    context-free helper ``_own_module_var_ref_for``, so definition and
    reference can never diverge on the mangled symbol.
    """
    return _own_module_var_ref_for(name, ctx.own_module_vars,
                                   ctx.global_symbols)


def _emit_type_str(cpp_type: CppType) -> str:
    """Helper: convert a CppType to its C++ type name string.

    ``type_to_string`` REQUIRES a real ``CppType``: given ``None`` it falls
    through every ``isinstance`` branch and raises ``PipelineError`` ("cannot
    render unknown CppType").  The annotation used to say ``Optional``, which
    let a ``None`` reach that raise from a call site the checker could not
    see.  Every call site already passes a real type (``sym.cpp_type``,
    ``cat.element_type``), so the annotation was the thing that was wrong.
    """
    from src.abi.types import type_to_string as _ts
    return _ts(cpp_type)


# ═══════════════════════════════════════════════════════════════════
# Array reference
# ═══════════════════════════════════════════════════════════════════

def _lower_array_slice(expr: HirArrayRef, sym: Optional[HirSymbol],
                       ctx: LowerContext,
                       safe_name: str) -> CppExpression:
    """Lower a multi-dimensional slice: ``.slice({lo1, hi1}, {lo2, hi2})``.

    A USE-imported external-module explicit-shape array is flat column-major
    storage (bare C array, no ``.slice()``): its section lowers to the runtime
    flattened slice ``f2c::raw_array_slice<T>(...)`` via the same
    ``external_module_var_info`` authority as the scalar-subscript path
    (``_lower_external_module_array``), so the two can never diverge on how an
    imported array is referenced.  ``:`` (all elements) resolves to the
    imported array's own extent — the defining module stays native, so the
    per-unit symbol table has no dimensions for it.

    A USE-imported external-module ALLOCATABLE/POINTER (deferred-shape) array
    is a native-Fortran descriptor (``f2c::fortran_array``) whose extents /
    lower bounds exist only at runtime: its section lowers to the descriptor's
    own ``.slice()`` (the same mangled base), and ``:`` becomes the runtime
    full-range marker ``{0, 0}`` (end==0 → ubound, start==0 → lbound) because
    no compile-time extent exists to expand it to a literal.
    """
    slice_args: List[CppSliceRange] = []
    # external_module_use keys USE-imported variables by their LOCAL spelling
    # (a USE-rename ``use m, only: tbl => table`` is recorded under "tbl"), so
    # the lookup uses expr.name — resolve_rename would rewrite it to the
    # original module name and miss (same authority as _lower_array_ref /
    # _lower_function_call's array branches).
    ext_info = external_module_var_info(
        expr.name.lower(), ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    # ``ext_cat`` is the record's own cpp_type, so a shape predicate on it can
    # only be true when the record itself is present — which is why the two
    # shape branches below read ``ext_info`` directly.
    ext_cat = ext_info.get("cpp_type") if ext_info is not None else None
    # Both storage families can have deferred bounds, and they spell an ELIDED
    # one differently — the difference is the CONTAINER's, not lowering's:
    #   * a deferred-shape array whose object IS the native descriptor — a
    #     USE-imported module ALLOCATABLE, and now a local ALLOCATABLE/POINTER
    #     too (``CppArrayType.owning_descriptor``) — is
    #     ``f2c::fortran_array``, the byte-exact native-descriptor mirror,
    #     which keeps its established ``0`` marker (its slices feed other
    #     converted units through the native ABI, so that marker is a
    #     contract, not a spelling);
    #   * a local array still on ``f2c::arr`` resolves an open-bound TAG, so
    #     its elided bound is left EMPTY.
    is_descriptor = is_descriptor_view(ext_cat)
    # The SAME container decision read off the per-unit SYMBOL, which is what a
    # local name has (``ext_cat`` is None for anything not USE-imported).  A
    # symbol whose type is the native descriptor — an ASSUMED-SHAPE dummy
    # (``val(:,:)``, whose shape is runtime-only, so its type carries
    # ``is_assumed_shape`` — the very flag ``is_descriptor_view`` tests) or an
    # ALLOCATABLE/POINTER local (``owning_descriptor``) — must be treated as a
    # descriptor here: its section both SPELLS its elided bound the descriptor
    # way and must be PACKED (``.to_arr()``) when passed, because a descriptor
    # section is a ``slice_view`` with no ``data()``.  Without this an
    # assumed-shape dummy's section rendered ``f2c::sec::all`` (which
    # ``f2c::arr`` accepts and ``f2c::fortran_array`` does not) and was not
    # packed (measured: gap_assumed_shape_2d_section_actual).
    if sym is not None:
        _sym_cat = getattr(sym, 'cpp_type', None)
        if getattr(_sym_cat, 'owning_descriptor', False) \
                or is_descriptor_view(_sym_cat):
            is_descriptor = True
    # An ``external_module_use`` record's cpp_type is a CppArrayType whenever
    # it is set at all (ModuleUsePass writes a descriptor or a bare
    # explicit-shape array), so the local shape check below is the honest
    # reading — it replaced an annotation that read these members off the
    # CppType base, which does not declare them.
    extents = ext_cat.extents if isinstance(ext_cat, _CAT) else []
    lbs = (ext_cat.lower_bounds if isinstance(ext_cat, _CAT)
           and ext_cat.lower_bounds else [])
    for dim_pos, i in enumerate(expr.indices):
        if isinstance(i, (list, tuple)):
            # Resolve the array's DECLARED lower bound for this dim up front:
            # a bare ':' (or ':hi') lower bound is None after the round-12 F5
            # parser fix, so ``_lb_s`` (not a fabricated 1) must drive lo_s.
            _lb_s = "1"
            if sym is not None and sym.is_array \
                    and hasattr(sym, 'dimensions') \
                    and dim_pos < len(sym.dimensions):
                _d0 = sym.dimensions[dim_pos]
                if getattr(_d0, 'lower', None) is not None:
                    _lb_s = str(_d0.lower)
                elif getattr(_d0, 'lower_expr', None) is not None:
                    _lb_e = lower_expr(_d0.lower_expr, ctx)
                    if _lb_e is not None:
                        _lb_s = (_lb_e.render()
                                 if hasattr(_lb_e, 'render') else str(_lb_e))
            lo = lower_expr(i[0], ctx) if i and i[0] is not None else None
            if len(i) > 1 and i[1] is not None:
                hi = lower_expr(i[1], ctx)
                hi_s = hi.render() if hi else "1"
            else:
                # : (all elements) → full range [lb, lb+extent-1] for an
                # external-module bare array (its raw slice offsets by lb);
                # a descriptor's extents are runtime-only, so ':' becomes the
                # runtime full-range marker {0, 0}.  Authority order: the
                # imported array's own cpp_type extents (native module — no
                # per-unit symbol) before the unit's symbol.  ``_lb_s``
                # defaults to "1" so a local array's ':' (no extents/lbs)
                # still emits lo=1.
                if is_descriptor:
                    # Module descriptor (``f2c::fortran_array``): its ':' keeps
                    # the ``0`` marker that type has always resolved.
                    hi_s = "0"
                else:
                    hi_s = "1"
                    _lb_s = lbs[dim_pos] if dim_pos < len(lbs) else "1"
                    if extents and dim_pos < len(extents) \
                            and str(extents[dim_pos]):
                        _ext_s = str(extents[dim_pos])
                        hi_s = f"({_ext_s})+({_lb_s})-1"
                    elif sym and sym.is_array and hasattr(sym, 'dimensions'):
                        dims = sym.dimensions
                        if dim_pos < len(dims):
                            d = dims[dim_pos]
                            # A non-1 lower bound on a LOCAL array's ':'
                            # must carry through (audit round 12 F5):
                            # ``A(0:9, 3)`` ':' reads rows 0..9, not 1..9.
                            # The read slice is [lb, ub], so both the lower
                            # bound (lo marker / _lb_s) and the upper bound
                            # below come from the declared dim.
                            if getattr(d, 'lower', None) is not None:
                                _lb_s = str(d.lower)
                            if d.upper is not None:
                                hi_s = str(d.upper)
                            elif d.upper_expr is not None:
                                hi_s = dim_bound_to_str(
                                    d.upper_expr,
                                    lambda n: cpp_name_of(ctx.global_symbols, n)) or "0"
                            elif d.dim_expr in (":", "*"):
                                # Deferred / assumed-size dimension: the extent
                                # is known only at runtime, so the bound is
                                # ELIDED and resolved by the ARRAY itself: the
                                # renderer spells it as the open-bound tag.  A
                                # local ALLOCATABLE/POINTER array's ':' must not
                                # collapse to {1, 1} — nor to a 0, which is a
                                # real subscript, not a marker.
                                hi_s = ""
                                _lb_s = ""
                            elif d.dim_expr:
                                # Symbolic upper bound (e.g. A(N)).  A
                                # USE-imported external-module variable bound
                                # (e.g. A(ELGP)) must reference the Fortran-
                                # mangled linker symbol: external_module_var_ref
                                # is the same authority the expression path
                                # (_lower_variable) and the declaration-extent
                                # path (mangle_external_module_extents) use,
                                # so a colon-range slice can never diverge
                                # from them on how an imported bound renders.
                                # Any other name resolves through the symbol
                                # table so an intrinsic-colliding name
                                # (dim → dim_) keeps the same escaped
                                # identifier the declaration uses (same
                                # authority as safe_name above).
                                _ext_ref = external_module_var_ref(
                                    d.dim_expr, ctx)
                                if _ext_ref is not None:
                                    hi_s = _ext_ref.render()
                                else:
                                    _bsym = ctx.global_symbols.get(d.dim_expr)
                                    hi_s = (_bsym.cpp_name if _bsym
                                            and _bsym.cpp_name else d.dim_expr)
            # An ELIDED lower bound is the open-bound tag on ``f2c::arr`` —
            # which is why the deferred LOCAL branch above sets ``_lb_s`` to
            # empty — and the ``0`` marker on a module descriptor (a local
            # ALLOCATABLE's lbound is whatever ALLOCATE last set, so only the
            # array itself can resolve it).
            lo_s = lo.render() if lo else ("0" if is_descriptor else _lb_s)
            # Stride
            if len(i) > 2 and i[2] is not None:
                step = lower_expr(i[2], ctx)
                # Decide step inclusion structurally (铁律 6): the default
                # stride 1 carries no explicit step.  Only render when the
                # step is a non-unity expression.
                if step is not None and not is_one_literal(step):
                    slice_args.append(CppSliceRange(
                        lo=lo_s, hi=hi_s, step=step.render()))
                else:
                    slice_args.append(CppSliceRange(lo=lo_s, hi=hi_s))
            else:
                slice_args.append(CppSliceRange(lo=lo_s, hi=hi_s))
        else:
            s = lower_expr(i, ctx)
            ss = s.render() if s else "1"
            # Scalar (non-range) subscript: a fixed-index dimension, not a
            # slice — emit the bare index (no braces).  On a 3-D array a
            # scalar last index selects a 2-D plane and the runtime returns
            # arr<T,2> (gap_3d_partial_slice / MITC8_B: A(:,:,K)); the
            # runtime slice() overload family covers a scalar at any
            # position — slice(int, range), slice(int, range, range),
            # slice(range, int, range) — each rank-reducing (A(K,:) /
            # A(K,:,:) / A(:,K,:), array_intrinsics / gap_3d_partial_slice).
            slice_args.append(CppSliceRange(kind="index", lo=ss))
    # USE-imported external-module explicit-shape array.  Two storage forms,
    # and BOTH must name the import the same way the scalar-subscript path
    # does — by the record's ``{module, name}``, which is the key
    # ``bind_module_aliases`` matches to emit ``auto &local = F2C_ABI_MODULE(orig)``
    # for the USE-rename alias.  Using ``safe_name`` here (the resolve_rename'd
    # ORIGINAL module name) instead drops the alias and emits an undeclared
    # ``table(...)`` for ``use m, only: tbl => table``
    # (gap_char_ret_module_array_elem_arg_variant_slice).
    #   * declared ``f2c::farrs`` (inline storage) — carries the readable
    #     interface, so it takes the ordinary ``.slice()`` form;
    #   * a bare C array — no members at all, so the section is a runtime
    #     helper over the raw storage.
    if ext_info is not None and not is_descriptor \
            and isinstance(ext_cat, _CAT) and not ext_cat.is_assumed_shape:
        if module_array_is_farrs(ext_cat):
            return CppSliceRef(
                name=ext_info["name"], module_name=ext_info["module"],
                slices=slice_args)
        # raw_array_slice reads the structured lo/hi/step directly — the
        # emitter spells the range; lowering never touches f2c:: strings.
        return CppSliceRef(
            name=ext_info["name"], module_name=ext_info["module"],
            slices=slice_args,
            raw_array=_emit_type_str(ext_cat.element_type),
            raw_extents=[str(e) for e in extents],
            raw_lower_bounds=[str(b) for b in (ext_cat.lower_bounds
                                               or (["1"] * len(extents)))])
    # USE-imported external-module deferred-shape array: native descriptor —
    # its own .slice() (mangled base + runtime full-range markers).  Marked
    # so a pass as an actual argument packs it (a descriptor section is a
    # ``slice_view`` with no ``data()``); the explicit-shape forms above are
    # already non-owning views and must NOT be copied.
    if ext_info is not None and is_descriptor:
        return CppSliceRef(
            name=ext_info["name"], module_name=ext_info["module"],
            slices=slice_args, descriptor_slice=True)
    if is_descriptor:
        # A native-descriptor section — a module array's (handled above for the
        # mangled base) OR the per-unit name's: an ALLOCATABLE/POINTER local or
        # an ASSUMED-SHAPE dummy.  It is the descriptor's own ``.slice()`` (a
        # ``slice_view`` with no ``data()``), so passing it as an actual must
        # pack it — the same marker as the module case.
        return CppSliceRef(name=safe_name, slices=slice_args,
                           descriptor_slice=True)
    return CppSliceRef(name=safe_name, slices=slice_args)


def _lower_cstyle_ref(name: str, indices: List[CppExpression],
                      sym: Optional[HirSymbol],
                      ctx: LowerContext, safe_name: str,
                      is_param: bool) -> Optional[CppExpression]:
    """Lower array access via C-style ``[]`` subscript.

    Applies to variables whose C++ type is NOT an ``f2c::arr`` wrapper
    (scalar fundamental types, non-array templates like common_ref /
    scalar_ptr passed through the void* ABI).  Returns None when the
    runtime-array ``operator()`` path should be used instead.
    """
    # Dotted name → struct member access with plain C array: s.flags[0]
    if "." in name:
        # Fortran is 1-based, C++ is 0-based: subtract 1
        adj_indices: List[CppExpression] = [
            CppLiteral(value=f"({idx.render()} - 1)") for idx in indices]
        return CppArrayRef(name=name, indices=adj_indices)

    if not _use_cstyle_subscript(sym, is_param, name, ctx):
        return None
    _cpp_t = getattr(sym, 'cpp_type', None) if sym else None
    lbs, _param_extents, _param_is_arr, is_assumed_ptr = \
        _param_subscript_info(_cpp_t, is_param)
    adj_indices = []
    for i, idx in enumerate(indices):
        lb = lbs[i] if i < len(lbs) else "1"
        adj_indices.append(CppLiteral(value=f"({idx.render()} - {lb})"))
    if is_param:
        # Multi-dim dummy bound as a LOCAL f2c::farrs_view (the MITC
        # shell-element shape B(6,6*8,4)): write it the way Fortran does.
        # Its template extents/lower bounds fold the offset to a constant,
        # so ``B(i, j)`` costs exactly what the flattened form did — measured
        # equal to a hand-written flat index.  The old ``.data()[...]`` fold
        # existed because f2c::arr keeps its extents in runtime members and
        # g++ cannot fold them under -fno-strict-aliasing (2.8x on
        # tests/perf/perf_gauss2_complex.f); for THESE dummies that reason is
        # gone, so the readable form is now also the fast one.
        #
        # WHO qualifies is asked of the ABI layer, not re-decided here:
        # ``farrs_view_spec`` is the same predicate ``_arr_view_deref`` used
        # to choose the declaration's type.  A re-derived predicate would
        # drift from it — and the drifting case is exactly the one where the
        # declaration is an ``f2c::arr&`` and ``()`` costs 2.7x, so the
        # question "which shapes are readable AND free?" has one answer in
        # two places or it is wrong.
        from src.abi.calling import farrs_view_spec as _farrs_spec
        if (_farrs_spec(_cpp_t) is not None
                and len(adj_indices) == len(indices)
                and _indices_are_integral(indices)):
            # ``indices`` (the FORTRAN subscripts), not ``adj_indices``:
            # farrs_view::operator() subtracts the declared lower bound the
            # same way f2c::arr does, so pre-shifting here would subtract it
            # twice — the mirror of _lower_cstyle_param's own convention.
            return CppFortranArrayRef(name=safe_name, indices=indices)
        return _lower_cstyle_param(
            safe_name, sym, indices, adj_indices, is_assumed_ptr,
            _param_is_arr)
    _ext = getattr(_cpp_t, 'extents', []) if isinstance(_cpp_t, _CAT) else []
    # A BARE C ARRAY (``static T name[N]``) has no subscript operator, so its
    # element is the C subscript ``name[idx - lb]`` — the ``adj_indices`` the
    # flat form has always consumed.  The declared type states which arrays
    # those are: ``is_c_array`` is the flag the emitter builds the
    # declaration from, and the very fact ``param_global_is_bare_array``
    # reads to ADMIT this site.  Falling through to ``operator()`` below
    # contradicted that classification and produced ``chars(code.style)``
    # against ``static f2c::fstring<1> chars[(9)-(0)+1]`` ("'chars' cannot be
    # used as a function").  A PARAMETER array whose shape is not a
    # compile-time fact is the surviving case (``_mark_param_array_globals``
    # says why); a compile-time-shaped one is an inline ``farrs`` and keeps
    # the Fortran spelling.
    if isinstance(_cpp_t, _CAT) and getattr(_cpp_t, 'is_c_array', False):
        return CppArrayRef(name=safe_name, indices=adj_indices)
    # There is no FLAT spelling left to choose between: every declaration is
    # a container with a 1-based ``operator()`` (the runtime no longer
    # defines an ``operator[]`` at all), so the element is written the way
    # Fortran writes it.  The folded ``name[(i) + (j)*n]`` branch that used
    # to live here was the FLAT half of ``elem_form_of``, and it is gone
    # with that answer.
    #
    # ``indices`` — the RAW Fortran subscripts — is what ``operator()``
    # writes it: ``a(i, j)``.
    #
    # ``indices`` — the RAW Fortran subscripts — is what ``operator()``
    # takes; the container subtracts its own declared lower bound.  The flat
    # ``[]`` spelling consumed the lb-shifted ``adj_indices`` instead, and
    # the two lists are NOT interchangeable: pairing a form with the other's
    # list silently addresses a different element — that mistake made
    # ``Y(1:3) = G(2:4)`` read G(1), dropping the section offset
    # (tests/unit/test_section_rhs_keeps_its_lower_bound.py).
    #
    # The per-element cost of the readable form is the runtime's to answer,
    # not this call site's: a statically-shaped dummy is bound as an inline
    # ``farrs_view`` whose template extents fold the offset to a constant
    # (abi.calling._arr_view_deref), and a body-local whose shape is
    # compile-time takes the inline ``farrs``.  What remains on ``f2c::arr``
    # is the runtime-extent population, where the extents live in members.
    # Making those fold is a library-layer job (plan §2 #2), and the
    # measured cost of NOT doing it here is what it is — a readable element
    # access is the contract, so the form does not get chosen by that number.
    return CppFortranArrayRef(name=safe_name, indices=indices)


def _is_assumed_char_elem_array(cat: Any) -> bool:
    """True when *cat*'s elements are CHARACTERs of a RUNTIME length.

    Delegates to the ABI layer's authority (``abi.calling``
    ``is_runtime_len_char_array``), which states the condition once for the
    three consumers that must answer it identically: this subscript path,
    the deref block that binds the name as ``f2c::fstrs_view`` (driven by
    ``CppParam.is_assumed_char``), and the caller's hidden element-length
    value (``abi.call_lowering``).  A CHARACTER array whose element length is
    dynamic — ``-1`` from ``CharLenResolutionPass`` (``CHARACTER(LEN=dummy)``)
    or ``0`` from ``type_mapping._map_character_type`` (``CHARACTER*(*)``) —
    reaches the ABI as a flat char buffer plus a per-element hidden length,
    so ``JCARD(I)`` returns the element view: 1-based, the subscript the
    Fortran source wrote.

    Deferred-length elements (ALLOCATABLE/POINTER CHARACTER, ``fstring_dyn``)
    are excluded: those arrays are native descriptors addressed via the
    1-based ``operator()``.
    """
    from src.abi.calling import is_runtime_len_char_array
    return is_runtime_len_char_array(cat)



def _param_subscript_info(_cpp_t: Any, is_param: bool) -> tuple:
    """Extract ``(lbs, extents, param_is_arr, is_assumed_ptr)`` for a param.

    Param dims come from the symbol's own CppArrayType (resolved for this
    unit's scope) — no sidecar assumed-size table needed.
    """
    _param_lbs: List[str] = []
    _param_extents: List[str] = []
    _param_is_arr = False
    is_assumed_ptr = False
    if is_param:
        _ct = _cpp_t if isinstance(_cpp_t, _CAT) else None
        if _ct is not None:
            is_assumed_ptr = getattr(_ct, 'is_assumed_size', False)
            _param_is_arr = True
            _param_extents = list(_ct.extents)
            _param_lbs = list(_ct.lower_bounds)
    lbs = _param_lbs or (getattr(_cpp_t, 'lower_bounds', [])
                         if isinstance(_cpp_t, _CAT) else [])
    return lbs, _param_extents, _param_is_arr, is_assumed_ptr


def _elem_is_numeric(cpp_type: Optional[CppType]) -> bool:
    """True when a CppArrayType's element is a fundamental numeric type.

    Mirrors the runtime's array-element set (arithmetic + complex + logical)
    that decides owning ``f2c::arr`` storage.  Character/string elements
    (``f2c::fstring<N>`` / ``fstring_dyn``) are excluded: their
    ``operator[]`` has different conversion semantics from ``operator()``
    (a ``common_ref<fstring<N>>`` RHS assigns through ``operator()`` but
    not ``operator[]``), so the branch-free path is only safe for numeric
    elements (gap class from the reverted df8234f5 blanket change).
    """
    if not isinstance(cpp_type, _CAT):
        return False
    elem = cpp_type.element_type
    if isinstance(elem, CppStringType):
        return False
    return is_numeric_fundamental_cpp_type(elem)


def _arr_extents_constant_nonzero(cat: Any) -> bool:
    """True if every extent of an f2c::arr CppArrayType is a compile-time
    positive integer literal.

    A local owning array declared with constant extents (``DIMENSION
    DA(20,30)`` → extents ``["20","30"]``) is guaranteed non-zero-extent, so
    its backing ``_p`` is never null and every element access is a plain
    in-bounds deref — the owning negative-index/null sink in
    ``f2c::arr::operator()`` is provably dead for it, and emitting the
    branch-free ``operator[]`` (flat ``name[(j-1)*rows+(i-1)]``) instead
    gives g++ a constant-stride pointer computation to strength-reduce.
    Runtime extents (``work(ncol)`` → ``"ncol"``) keep ``operator()`` with
    the sink: ``ncol`` may be 0 at entry, making ``work`` zero-extent
    (``_p == nullptr``), which the sink protects
    (gap_module_auto_array_modvar_dim).  A ``_CAT`` is structurally an
    f2c::arr only when it reaches here from a local (non-param) symbol; the
    caller gates ``is_param`` first.
    """
    if not isinstance(cat, _CAT) or not cat.extents:
        return False
    for e in cat.extents:
        if not (isinstance(e, str) and e and e.isdigit() and int(e) > 0):
            return False
    return True


def _use_cstyle_subscript(sym: Optional[HirSymbol], is_param: bool,
                          name: Optional[str] = None,
                          ctx: Optional[LowerContext] = None) -> bool:
    """True when C-style ``[]`` subscripting applies to this variable.

    Applies only to types that are NOT runtime array wrappers: scalar
    fundamental types and non-array templates (e.g. common_ref / scalar_ptr)
    passed through the void* ABI, plus assumed-size array params, plus
    PARAMETER array constants.  Decided structurally (isinstance / kind /
    the named param-bare-array authority), never by matching the rendered
    name.
    """
    # PARAMETER array constant → file-scope static bare C array
    # (``is_c_array`` in ``_build_param_globals``): C-style ``[]`` applies.
    # The classification reuses the SAME named authority as the whole-array
    # actual-argument path (param_global_is_bare_array), so the subscript
    # path can never diverge from emission — a proxy re-derivation here
    # would silently break on the next shape variant
    # (gap_param_array_subscript: ``id(k)`` on ``static f2c_i4 id[4]``).
    if name is not None and ctx is not None \
            and param_global_is_bare_array(name, ctx):
        return True
    _cpp_t = getattr(sym, 'cpp_type', None) if sym else None
    # LOCAL owning f2c::arr with compile-time-constant non-zero extents AND a
    # numeric element: the owning negative-index/null sink in operator() is
    # provably dead (constant positive extent → _p never null) and the 2-D
    # variadic operator() index-computation loop is pure overhead vs a flat
    # constant-stride [] deref (measured 3.2x on a dense Gauss-elim kernel,
    # NASTRAN gauss2_ inflates 7%→16% in SOL9).  Emit the branch-free
    # operator[] (name[idx-lb] flattened column-major) instead.  Numeric-only
    # (excludes fstring/common_ref element-assignment breakage) and requires
    # the array be a *declared local* (equiv views / params / module vars
    # keep operator()).
    if (not is_param and sym is not None
            and isinstance(_cpp_t, _CAT)
            and _arr_extents_constant_nonzero(_cpp_t)
            and _elem_is_numeric(_cpp_t)):
        return True
    _has_name = (isinstance(_cpp_t, (CppFundamentalType, CppTemplateType,
                                     CppNamedType))
                 and not is_void_cpp_type(_cpp_t))
    _is_ptr_array = (isinstance(_cpp_t, CppTemplateType)
                     and _cpp_t.kind == KIND_PTR_ARRAY)
    return (_cpp_t is None
            or (_has_name and not _is_ptr_array)
            or (isinstance(_cpp_t, _CAT) and is_param))


def _indices_are_integral(indices: list) -> bool:
    """False when any index expression is a double-valued MAX/MIN result.

    ``operator()`` takes ``int``, so a double index is truncated there; a
    raw ``[]``/``data()[i]`` would keep the fraction and address a
    different element (gap_arpack_lanczos_mij).  The generic MAX/MIN
    intrinsics resolve to the double-returning runtime functions when any
    argument is double — keyed on the intrinsic table (via ``runtime_name``)
    rather than on the rendered runtime-name text.
    """
    for idx in indices:
        if isinstance(idx, CppFunctionCall) and idx.name in (
                _rn("MAX"), _rn("MIN")):
            return False
    return True


def _param_view_data_ok(cat: Any, indices: list) -> bool:
    """True when a param f2c::arr view element access may emit ``data()[i-1]``.

    Narrow gate — every other shape keeps ``operator()``.  Gate: single 1-D
    access, lower bound 1, numeric element, not assumed-size /
    assumed-shape, and an integral (non-double) index expression.  A
    double-valued index (``f2c::max_double``/``min_double`` results,
    gap_arpack_lanczos_mij) must keep ``operator()``: its ``int`` parameter
    truncates the double, whereas a raw ``[]`` on ``data()`` would not.
    """
    if len(indices) != 1:
        return False
    if not isinstance(cat, _CAT):
        return False
    extents = list(getattr(cat, 'extents', []) or [])
    if len(extents) != 1:
        return False
    # Only the genuine ``DIMENSION A(1)`` shape: declared extent exactly 1
    # (1-based).  A 1-D view of ANY extent (e.g. ``arr(ptr,{14})`` — ARPACK
    # ipntr) is 1-D with lb 1 too, but those are real working arrays whose
    # operator()/data() tradeoff is not the micro-dummy-arg case this fast
    # path targets; keep them on operator() to bound the blast radius
    # (MYSTRAN all-C++ regressed when every 1-D lb-1 view was flattened).
    if not (isinstance(extents[0], str) and extents[0].isdigit()
            and int(extents[0]) == 1):
        return False
    if getattr(cat, 'is_assumed_size', False):
        return False
    if getattr(cat, 'is_assumed_shape', False):
        return False
    lbs = list(getattr(cat, 'lower_bounds', []) or []) or ["1"]
    if not (str(lbs[0]) == "1"):
        return False
    if not _elem_is_numeric(cat):
        return False
    # operator()'s int parameter truncates a double-valued index; a raw []
    # on data() would not.  Keep operator() for double-typed index
    # expressions — the flat fast path is only valid for integral indices
    # (gap_arpack_lanczos_mij).  The generic MAX/MIN intrinsics resolve to
    # the double-returning runtime functions when any argument is double, so
    # their results are non-integral; key the check on the intrinsic table
    # (via runtime_name) rather than the rendered runtime-name text.
    _idx = indices[0]
    if isinstance(_idx, CppFunctionCall) and _idx.name in (
            _rn("MAX"), _rn("MIN")):
        return False
    return True


def _lower_cstyle_param(safe_name: str, sym: Optional[HirSymbol],
                        indices: List[CppExpression], adj_indices: list,
                        is_assumed_ptr: bool, param_is_arr: bool) -> CppExpression:
    """Lower a C-style parameter subscript (raw ptr / arr view / ptr arith)."""
    _cpp_t = getattr(sym, 'cpp_type', None) if sym else None
    if is_assumed_ptr and not _is_assumed_char_elem_array(_cpp_t):
        # Assumed-size dummy (``A(LDA,*)``): keep the Fortran subscripts.
        # The void* deref block builds this dummy as an ``f2c::arr`` view
        # whose ``_lb`` IS this symbol's lower bound (one emission, see
        # ``abi.calling._arr_view_deref``; ``_param_subscript_info`` reads
        # the same ``CppArrayType.lower_bounds``), so ``operator()``'s own
        # ``(idx - _lb)`` reproduces the offset the flattened form spelled
        # out -- for a default bound of 1 AND for a non-default one alike.
        # Readability is the whole gain: ``A(J,J)`` otherwise renders as
        # ``a[((j-1))*((1)*(lda))+((j-1))]``.  Measured perf-neutral on the
        # corpus that exercises it (perf_gmmats_smallmatmul is 1.13x either
        # way; all 13 perf cases unchanged).  That is NOT in tension with
        # ``_use_cstyle_subscript``'s constant-extent NUMERIC LOCAL fold,
        # which stays: there the flat deref is worth 2.7-2.9x because
        # ``_dims``/``_lb``/``_owns`` live in .bss and are reloaded per
        # access (perf_gauss2_complex, measured this round).
        #
        # ``not _is_assumed_char_elem_array`` is load-bearing, not a
        # detail: an assumed-size CHARACTER array is ALSO ``is_assumed_ptr``,
        # but its name is an ``fstrs_view`` bound below, and this branch's
        # flat forms would take away the element view it returns.
        return CppFortranArrayRef(name=safe_name, indices=indices)
    # Assumed-length CHARACTER array param (``CHARACTER(LEN=MWLEN) ::
    # words(nmax)`` — automatic length from a dummy, or ``CHARACTER(LEN=*) ::
    # carray(nsize)`` — assumed length): the ABI passes a flat char buffer +
    # per-element hidden length, and the void* deref block binds the name as
    # ``f2c::fstrs_view`` — a 1-based ``operator()(i)`` returning the i-th
    # element as a CHARACTER.  The subscript is therefore the WRITTEN one:
    # ``words(i)``, exactly as the Fortran source spells it.
    #
    # This used to emit ``words[[i - 1]]`` against a flat ``fstring_view``:
    # the ``- 1`` was index arithmetic performed here in Python and ``[]`` is
    # not a subscript Fortran writes.  Both are gone with the flat binding.
    #
    # The assumed-length element is signalled by a dynamic length marker on
    # the element type — ``-1`` (CHARACTER(LEN=dummy) degraded by
    # CharLenResolutionPass) or ``0`` (CHARACTER*(*) mapped by
    # type_mapping._map_character_type).  Deferred-length elements
    # (ALLOCATABLE/POINTER CHARACTER, fstring_dyn) are excluded: those arrays
    # are native descriptors addressed via 1-based operator().
    if _is_assumed_char_elem_array(_cpp_t):
        return CppFortranArrayRef(name=safe_name, indices=indices)
    # Non-assumed-size array params are wrapped in f2c::arr by the void* deref
    # block → use operator() via CppFortranArrayRef (the unit's own dummy
    # parameter declaration).
    if param_is_arr or isinstance(_cpp_t, _CAT):
        return CppFortranArrayRef(name=safe_name, indices=indices)
    # Scalar parameter accessed with array subscripts (F77 passes a scalar
    # where an array is expected): (&name)[idx-lb] as pointer arithmetic,
    # expressed structurally (the C++ '&' syntax must not be baked into a
    # node name).
    return CppDeref(
        inner=CppPtrAdd(
            base=CppAddrOf(inner=CppVariableRef(name=safe_name)),
            offset="(" + ", ".join(a.render() for a in adj_indices) + ")"))


def _lower_external_module_array(
        ext_info: ExternalModuleVarInfo,
        indices: List[CppExpression]) -> CppExpression:
    """Lower a USE-imported external-module array subscript to a mangled ref.

    Shared by the ``HirArrayRef`` path (``_lower_array_ref``) and the
    array-as-call path (``_lower_function_call``): the defining module stays
    native Fortran, so the array is referenced through its Fortran-mangled
    symbol ``F2C_ABI_MODULE(mod, name)`` — never a bare identifier.
    Assumed-shape (ALLOCATABLE/POINTER) arrays are native descriptors
    addressed via ``operator()`` with the original 1-based indices;
    explicit-shape arrays are flat column-major storage addressed via C-style
    ``[]`` (0-based, lower-bound-adjusted).

    A USE-imported PARAMETER ARRAY is the exception: it is a named constant
    with no link symbol, materialized as a local const array in the using
    file (``_build_external_module_var_globals``), so its subscript is a bare
    identifier (same C-style ``[]`` addressing), never ``F2C_ABI_MODULE``.
    """
    cat = ext_info["cpp_type"]
    # Converted-module PARAMETER array: local const array in this file, so the
    # subscript is a bare identifier.  External-module PARAMETER array (no
    # initializer here) and plain module variables keep the mangled symbol.
    is_const = bool(ext_info.get("is_parameter")
                    and ext_info.get("init_value") is not None)
    module = "" if is_const else ext_info["module"]
    if is_descriptor_view(cat):
        return CppFortranArrayRef(
            name=ext_info["name"], module_name=module,
            indices=indices)
    # The record's cpp_type is a CppArrayType on every path that reaches here
    # (ModuleUsePass writes a descriptor or an explicit-shape array; the
    # own-module dicts at _lower_array_ref / _lower_substring_ref copy the
    # symbol's array type).  Read the members through the concrete type rather
    # than off the CppType base, which does not declare them.
    assert isinstance(cat, _CAT)
    # The subscript FORM is the DECLARED TYPE's to state, through the ONE
    # authority (``elem_form_of``) — never this site's to guess.  This site
    # used to model two shapes (descriptor → ``()``, everything else → flat C
    # storage), which was right while an explicit-shape module array was
    # always a bare ``extern T name[N]``.  It is not any more: when every
    # extent and lower bound is a compile-time literal the emitter declares
    # the symbol ``f2c::array<..., f2c::ext<...>, f2c::own>`` (``farrs``) —
    # inline storage, byte-identical, and carrying ``operator()`` precisely so
    # the body can write what Fortran writes.  Spelling that one ``[]`` was
    # the lowering and the header disagreeing about a cross-unit symbol's
    # type, and it is the same authority ``is_bare_array_view`` asks, so the
    # three readers cannot drift apart again.
    # A module PARAMETER ARRAY constant is the exception the shape test
    # cannot see: the emitter materializes it as a raw C array (the ``{...}``
    # initializer list attaches only to that form), so it has no
    # ``operator()`` no matter that its extents are compile-time literals.
    # ``module_array_is_farrs`` asks only about the SHAPE, so it answers
    # "farrs" here and the element would render ``ssv(ll - 1)`` against
    # ``static f2c_r8 ssv[29]`` ("'ssv' cannot be used as a function").
    # The fact belongs to this site, which holds the record: a PARAMETER is
    # named as one.
    # The form is the DECLARED TYPE's answer — the same authority the plain
    # subscript path asks, with no PARAMETER exemption: a module PARAMETER
    # array whose shape is a compile-time fact is now declared as the same
    # inline ``farrs`` any other statically-shaped array gets, so it has
    # ``operator()`` like the rest and its elements are written the Fortran
    # way.  The exemption survived the change that made it obsolete, and it
    # was doing the reader's work in Python: ``(idx - lb)`` folded by
    # ``_flatten_adj`` is exactly the index arithmetic the runtime owns.
    # One spelling for every module array: the Fortran subscript.  The
    # FLAT branch here folded a bare-C ``extern T name[]`` array's indices
    # into one column-major ``[]``; there is no such declaration any more
    # (the runtime has no ``operator[]``), so the element is ``name(i, j)``.
    return CppFortranArrayRef(
        name=ext_info["name"], module_name=module,
        indices=indices)


def _lower_array_ref(expr: HirArrayRef, ctx: LowerContext) -> CppExpression:
    """Convert HirArrayRef to CppFortranArrayRef or CppSliceRef."""
    indices: List[CppExpression] = []
    has_range = any(isinstance(i, (list, tuple)) for i in expr.indices)

    name = resolve_rename(expr.name.lower(), ctx)
    sym = ctx.global_symbols.get(name)
    # C-style subscript applies to a DUMMY parameter (not just this unit's
    # own dummy): a CONTAINS child referencing its host's dummy array via
    # host association sees the SAME void*-ABI shape the host's deref block
    # restored — an assumed-size host dummy is a raw pointer (T*), so the
    # element access must be C-style [] (flat, lower-bound-adjusted), never
    # f2c::arr operator().  ``sym.is_dummy`` is the symbol attribute for
    # "a dummy of this unit or of an enclosing host" (the scoped table
    # resolves host-chain dummies; gap_internal_subr_module_var_array_arg:
    # ``a(imid, i)`` on the host's assumed-size dummy emitted as a call).
    is_param = _is_unit_param(name, ctx) \
        or (sym is not None and getattr(sym, 'is_dummy', False))
    safe_name = sym.cpp_name if sym and sym.cpp_name else _safe_array_name(name)

    if has_range:
        # ``sym`` may legitimately be None here: a USE-imported array from a
        # module that stays native Fortran has no entry in this unit's symbol
        # table — it is resolved through the ``external_module_use`` authority
        # inside ``_lower_array_slice`` (which is why that function guards
        # every one of its ``sym`` reads).  An assert added here made that
        # whole path unreachable and killed conversion outright
        # (gap_module_row_slice_assign_1d, all four configs).
        return _lower_array_slice(expr, sym, ctx, safe_name)

    # Scalar indices
    from src.hir.nodes import (HirArrayConstructor as _HAC,
                               HirVariable as _HirVar)
    for i in expr.indices:
        # An INDEX written as an array constructor is a LIST of subscripts
        # (Fortran's vector subscript spelled with a constructor —
        # ``y([2,3,1])``), and the runtime's subscript overload takes that
        # list as its ``std::initializer_list<int>`` parameter, so it is
        # initialized by the surrounding construct rather than being a value:
        # it keeps the brace list (see ``_lower_array_constructor``).  A
        # scalar index is unaffected either way.
        s = (lower_as_initializer(i, ctx)
             if isinstance(i, _HAC) else lower_expr(i, ctx))
        if s is None:
            indices.append(CppLiteral(value="0", lit_type="INTEGER"))
        else:
            indices.append(s)

    # ── USE-imported external-module array ──
    # The defining module stays native Fortran, so its array is referenced
    # through the mangled F2C_ABI_MODULE symbol — the same authority
    # _lower_variable uses for scalar external-module vars.  The lookup key
    # is the LOCAL spelling (external_module_use keys a USE-rename
    # ``use m, only: tbl => table`` under "tbl"), so expr.name — not the
    # resolve_rename'd original name above — is the key; resolve_rename only
    # serves the symbol-table / bare-name branches below.
    ext_info = external_module_var_info(
        expr.name.lower(), ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    if ext_info is not None and isinstance(ext_info.get("cpp_type"), _CAT):
        return _lower_external_module_array(ext_info, indices)

    # ── Own-module array (host association) ──
    # A CONTAINS child of the defining module references its own PUBLIC
    # module arrays through host association; those are DEFINED under the
    # Fortran-mangled symbol (F2C_ABI_MODULE(mod, var) — see
    # LowerToCppIRPass._lower_module_body), so the subscript must render the
    # same symbol.  The C++ shape (descriptor vs flat C array) follows the
    # module variable's cpp_type exactly like the external-module path, so
    # both reuse _lower_external_module_array's mangled-reference logic —
    # the only difference is which authority names the module.  The symbol
    # table resolves an own-module array (host association), so ``sym`` and
    # its cpp_type are present on this branch; stated locally so the record's
    # ``cpp_type`` is checked rather than passed through ``Any``.
    own_ref = _own_module_var_ref(name, ctx)
    if own_ref is not None:
        assert sym is not None and sym.cpp_type is not None
        return _lower_external_module_array(
            {"name": own_ref.name, "module": own_ref.module_name,
             "cpp_type": sym.cpp_type, "is_parameter": False}, indices)

    # ── Vector subscript ──
    # a(idx) where idx is itself an array variable → f2c::vector_subscript(a, idx)
    for idx in expr.indices:
        if isinstance(idx, _HirVar):
            idx_name = idx.name.lower()
            idx_sym = ctx.global_symbols.get(idx_name)
            if idx_sym and getattr(idx_sym, 'is_array', False):
                return CppFunctionCall(
                    name=_rn("vector_subscript"),
                    args=[CppVariableRef(name=safe_name)] + indices,
                )

    # ``sym`` may legitimately be None: a USE-imported array from a module
    # that stays native Fortran has no entry in this unit's symbol table (it
    # is resolved through the ``external_module_use`` authority earlier in
    # this function).  ``_lower_cstyle_ref`` accepts Optional and guards every
    # read, so an assert here only removed a working path — it broke
    # conversion outright for gap_contains_host_local_common.
    cstyle = _lower_cstyle_ref(name, indices, sym, ctx, safe_name, is_param)
    if cstyle is not None:
        return cstyle

    return CppFortranArrayRef(
        name=safe_name,
        indices=indices,
    )


def _safe_array_name(name: str) -> str:
    """Avoid collision with Fortran intrinsic names."""
    from src.intrinsics import FORTRAN_INTRINSIC_TO_C as _FITC, INTRINSIC_NAMES as _IN
    if name.upper() in _FITC or name.upper() in _IN:
        from src.cpp_ir.emitter import emit_abi_func_name
        return emit_abi_func_name(name)
    return name


# ═══════════════════════════════════════════════════════════════════
# Substring reference
# ═══════════════════════════════════════════════════════════════════

def _sym_is_char_array(sym: HirSymbol) -> bool:
    """True if *sym* is a character-element array (array of CppStringType)."""
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrType
    if sym and sym.cpp_type and isinstance(sym.cpp_type, _CppArrType):
        return isinstance(sym.cpp_type.element_type, CppStringType)
    return False


def _host_associated_symbol(name: str,
                            ctx: LowerContext) -> Optional[HirSymbol]:
    """Resolve *name* through host association (CONTAINS child → host scope).

    ``ctx.global_symbols.get()`` resolves the current unit's scope then the
    global scope — it does NOT see the host unit's local scope, so a CONTAINS
    subprogram referencing a host dummy (e.g. ``CHARACTER*(*)`` param) through
    host association gets ``None`` here and is mis-typed (implicit REAL →
    ``f2c_real.slice(...)`` for a substring).  Fall back to the parent unit's
    scope, mirroring ExprTypeResolutionPass._lookup_in_hosts.
    """
    gs = ctx.global_symbols
    low = (name or "").lower()
    if not low:
        return None
    parent = getattr(ctx, 'parent_unit_name', '') or ''
    if not parent:
        return None
    saved = gs.current_unit_context()
    try:
        gs.set_current_unit(parent,
                            file_id=getattr(ctx, 'parent_file_id', '') or '')
        return gs.lookup_current(low)
    finally:
        gs.set_current_unit_context(saved)


def _char_array_is_assumed_size(sym: HirSymbol, ctx: LowerContext,
                                sname: str) -> bool:
    """True if a character-element array is an assumed-size raw pointer."""
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrType
    if isinstance(sym.cpp_type, _CppArrType) \
            and getattr(sym.cpp_type, 'is_assumed_size', False):
        return True
    _csym = ctx.global_symbols.lookup_current(sname)
    if _csym is not None and isinstance(_csym.cpp_type, _CppArrType):
        return getattr(_csym.cpp_type, 'is_assumed_size', False)
    return False


def _lower_substring_ref(expr: HirSubstringRef,
                         ctx: LowerContext) -> CppExpression:
    """Convert HirSubstringRef to CppSubstringRef.

    Handles:
      - str(1:5)          -> str.substr(1, 5)
      - arr(1:5)          -> arr.slice({1, 5})       (char array slice)
      - arr(1:5:2)        -> arr.slice({1, 5, 2})    (strided array slice)
      - arr(i)(1:5)       -> arr[i-1].substr(1, 5)      (1-D char array element substring)
      - arr(i,j)(1:5)     -> arr(i,j).substr(1, 5)      (multi-dim char array element substring)
    """
    lo = lower_expr(expr.start, ctx) if expr.start is not None else None
    hi = lower_expr(expr.end, ctx) if expr.end is not None else None
    step = lower_expr(expr.step, ctx) if expr.step is not None else None
    # Member-chain slice: ``arr(i)%items(1:2)`` / ``o%items(1:3)`` — the
    # target is a member array access, and the range slices that member.
    # Lower the target chain through the same expression path as reads and
    # emit ``arr(i).items.slice({1, 2})`` — the closest structural mirror
    # of the Fortran (gap_allocatable_type_member).  A FIXED-size member
    # (raw C array ``T member[N]``, no .slice()) is marked on the ref so
    # the emitter renders a runtime slice ``f2c::raw_array_slice<T>(...)``
    # over the raw storage (and ``_lower_member_access`` can still project
    # the slice through f2c::ido — ``o%items(1:3)%value``).
    if expr.target is not None and expr.name:
        tgt = lower_expr(expr.target, ctx)
        if tgt is not None:
            # The BASE is spelled with the same access operator the plain
            # member access uses.  A component of a scalar POINTER/ALLOCATABLE
            # is reached THROUGH its descriptor (``e%arr(1:3)`` is
            # ``e->arr({1, 3})``): ``.`` there is a compile error against
            # ``f2c::scalar_ptr<T>``, because C++ resolves a member in the
            # object's own type before any conversion.  Taken from the HIR
            # flag ExprTypeResolutionPass recorded, so this path cannot
            # diverge from ``_lower_member_access`` on the same target.
            _base_op = "->" if expr.via_pointer else "."
            # The component's C++ FIELD spelling, from the same ONE mangler
            # the struct definition and ``_lower_member_access`` use (see
            # there): ``expr.name`` stays the Fortran component name — it is
            # what ``_member_is_scalar_string`` looks up beside this — and
            # only the emitted identifier is escaped.  Leaving it raw here
            # while the struct escapes its field would break the build on the
            # other side instead of fixing it.
            tgt_s = f"{tgt.render()}{_base_op}{_safe_ident(expr.name)}"
            # CHARACTER SCALAR member: o%c(1:3) is a Fortran SUBSTRING →
            # o.c.substr(1, 3) (runtime fstring::substr → std::string), the
            # exact mirror of the write path (_lower_substring_assign).
            # Array members (fixed-size or ALLOCATABLE) keep the slice
            # shape below (gap_derived_char_substr_assign).
            if _member_is_scalar_string(ctx, expr.target, expr.name):
                return CppSubstringRef(name="", safe_name=tgt_s, lo=lo, hi=hi,
                                       step=step, is_char_array=False)
            # Member array slice: ``o%items(1:3)``.  The member is a
            # CONTAINER with a 1-based ``operator()`` — the raw-C-array
            # marker that used to ride here (``raw_array_elem``, which made
            # the slice render a flat ``[(_i - 1)]`` walk) described a
            # ``T member[N]`` declaration that no longer exists
            # (type_mapping.derived_type_member_to_cpp_member emits
            # ``farrs``/``arr`` for every member array, ALLOCATABLE or not).
            return CppSubstringRef(name="", safe_name=tgt_s, lo=lo, hi=hi,
                                   step=step, is_char_array=True)

    gs = ctx.global_symbols
    name = expr.name.lower()
    sym = gs.get(name)
    if sym is None:
        # Host association: a CONTAINS child referencing a host dummy
        # (``s(i:i)`` on the host's CHARACTER*(*) param) resolves in the
        # parent unit's scope, not this one — without it the symbol is
        # None and the substring is mis-typed as an array slice
        # (``f2c_real.slice(...)``).
        sym = _host_associated_symbol(name, ctx)
    # USE-imported external-module variable: its cpp_type (recorded by
    # ModuleUsePass from the defining module's declaration) is the authority
    # for substring shape when the symbol is absent from global_symbols.
    ext_info = external_module_var_info(
        name, ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    # Own-module variable (host association): a CONTAINS child references its
    # own PUBLIC module arrays/strings through the Fortran-mangled symbol —
    # the same authority the scalar (``_lower_variable_ref``) and
    # plain-subscript (``_lower_array_ref``) paths consult
    # (``_own_module_var_ref``).  Synthesizing the same info dict the external
    # path returns lets the descriptor-vs-bare-C-array shape decisions below
    # stay ONE code path; a child-local declaration shadows the module
    # variable (own_ref None) and keeps the bare identifier.
    if ext_info is None:
        own_ref = _own_module_var_ref(name, ctx)
        if own_ref is not None:
            # The record's cpp_type is the symbol's own array type; an
            # own-module reference resolves through the symbol table, so the
            # symbol (and its type) is present here.
            assert sym is not None and sym.cpp_type is not None
            ext_info = {"name": own_ref.name, "module": own_ref.module_name,
                        "cpp_type": sym.cpp_type,
                        "is_parameter": False}
    ext_cpp_type = ext_info.get("cpp_type") if ext_info else None

    is_char = bool(sym and sym.is_assumed_char)
    if not is_char and sym and sym.cpp_type:
        is_char = isinstance(sym.cpp_type, CppStringType) and not sym.is_array
    if not is_char and isinstance(ext_cpp_type, CppStringType):
        is_char = True
    # ``_sym_is_char_array`` reads the symbol's cpp_type, so it needs a
    # resolved symbol; an unresolved name (an external-module-only reference)
    # has no character-array shape to find and the branch below already
    # handles that case through ``ext_cpp_type``.
    is_char_arr = _sym_is_char_array(sym) if sym is not None else False
    if not is_char_arr and isinstance(ext_cpp_type, _CAT) \
            and isinstance(ext_cpp_type.element_type, CppStringType):
        is_char_arr = True

    # A USE-imported ALLOCATABLE/POINTER module array is a native-Fortran
    # descriptor (f2c::fortran_array) exposing only 1-based operator() — the
    # same ``is_assumed_shape`` discriminator _lower_external_module_array
    # uses for plain subscripts, so subscript+substring must not diverge into
    # C-style ``[]`` (gap_module_char_substr_index).
    # A USE-imported module array takes the readable ``name(i)`` subscript
    # whenever its DECLARATION carries one.  The declaration is the
    # authority, and it is the same predicate the emitter declares with:
    #
    #   * a DESCRIPTOR (``f2c::fortran_array``) has the 1-based operator();
    #   * an explicit-shape array with a compile-time extent is declared
    #     ``farrs`` (``type_mapping.module_array_is_farrs``) and has it too;
    #   * only a genuinely flat declaration — a symbolic extent, emitted as
    #     ``extern T name[]`` — does not, and keeps the flat subscript.
    #
    # Testing only for the descriptor made an ``farrs`` module array such as
    # MODEL_STUF's ``ELMTYP(23)`` render ``elmtyp[(i) - 1]({1, 5})`` against a
    # type that HAS operator() — the plain forbidden form, in 8 sites.  The
    # same omission in the plain-subscript path was already fixed there
    # (``elem_form_of`` answers OP_CALL for it); this is the substring path.
    fortran_style_indices = (
        ext_info is not None
        and (is_descriptor_view(ext_cpp_type)
             or module_array_is_farrs(ext_cpp_type))
    )

    # A USE-imported external-module EXPLICIT-shape array is a bare C array
    # (no .slice()): its 1-D section renders through the runtime raw-storage
    # helper ``f2c::raw_array_slice<T>(base, lo, hi)`` (the same
    # ``is_assumed_shape`` discriminator as the plain-subscript paths), and
    # ``:`` (all elements) resolves to the imported array's own extent — the
    # defining module stays native, so the per-unit symbol table has none.
    raw_elem = ""
    raw_lb = "1"
    if ext_info is not None and is_bare_array_view(ext_cpp_type):
        raw_elem = _emit_type_str(ext_cpp_type.element_type)
        if ext_cpp_type.lower_bounds:
            raw_lb = str(ext_cpp_type.lower_bounds[0])
        if lo is None:
            # : (all elements) → full range [lb, lb+extent-1] — the raw
            # slice helper offsets by lb.
            lo = CppLiteral(value=raw_lb)
        if hi is None and ext_cpp_type.extents:
            hi = CppLiteral(
                value=f"({ext_cpp_type.extents[0]})+({raw_lb})-1")

    # Lower array indices for arr(i)(start:end).  A subscript that lowers to
    # nothing (``lower_expr`` -> None) is dropped here — the reference keeps
    # only the indices it can actually render, and ``len(indices)`` below
    # therefore counts real subscripts.
    indices: List[CppExpression] = [
        _i for _i in (lower_expr(idx, ctx)
                      for idx in expr.indices if idx is not None)
        if _i is not None]

    # A USE-imported external-module EXPLICIT-shape (bare C array) multi-dim
    # Use cpp_name from DeclResolutionPass if available; external-module vars
    # keep their defining-module name + mangling via module_name.
    #
    # A LOCAL name answers the RESULT-variable question first, then falls
    # back to the symbol table's ``cpp_name`` — the same order
    # ``_lower_variable`` asks (``_ret_var_name`` before ``_cpp_var_ref``).
    # Asking ``cpp_name`` alone spelled a CHARACTER result variable's section
    # READ as the Fortran name (``s_lower({i, i})``, which nothing in the
    # emitted scope is called), while the same variable's section WRITE
    # (stmt_hir's ``_lower_substring_assign``), its whole-variable READ
    # (``_lower_variable``) and the prologue's own ``_ret_<name>_ = <result>``
    # all name the ``_ret_`` parameter.  The mapping answers None for an
    # ARRAY-valued result (``is_array_result_var`` — that one is written
    # through a body-local view of the hidden buffer, named after the result
    # variable), so the symbol table stays its authority there.
    if ext_info is not None:
        sname = ext_info["name"]
        module_name = ext_info["module"]
    else:
        sname = (_ret_var_name(name, ctx)
                 or (sym.cpp_name if sym and sym.cpp_name
                     else _safe_array_name(name)))
        module_name = ""

    if is_char or (is_char_arr and indices):
        # Character (or character-element array) substring with an array
        # index: arr(i)(lo:hi) → arr(i).substr(lo, hi) for an array that
        # carries its own lower bound; arr[i-1].substr for an ASSUMED-SIZE
        # character array dummy, which is an f2c::fstring_view — its ``[i]``
        # is the 0-based element access and its ``operator()(i)`` a 1-based
        # character index (returns ``char``), so ``()`` there cannot compile.
        # The array index selects the element, then the substring range
        # applies to it.
        return CppSubstringRef(name=sname, module_name=module_name, lo=lo,
                               hi=hi, step=step, is_char_array=False,
                               indices=indices,
                               fortran_style_indices=fortran_style_indices,
                               raw_array_lb=raw_lb)
    if is_char_arr and lo is not None:
        # Character-element array accessed via substring: y(1:1)
        # For assumed-size char arrays (raw pointer), deref as y[lo-1].
        # ``is_char_arr`` required a resolved symbol (or an external-module
        # cpp_type), so one is present on this branch.
        assert sym is not None
        # ``y(1:1)`` on an array whose ELEMENT is a CHARACTER is the substring
        # of ELEMENT 1 — ``y(1)({1, 1})`` — not a flat ``y[(1) - 1]``.  The
        # old branch folded it to a bare element subscript with the flat
        # spelling, which is the C-storage form; the array is a runtime
        # container (``f2c::array``) with a 1-based ``operator()``, so both
        # the element and the substring go through the container's own
        # accessors.  ``raw_array_elem``/``raw_array_lb`` carry that fact to
        # ``CppSubstringRef``, which renders ``y(i)({lo, hi})``.
        return CppSubstringRef(name=sname, module_name=module_name, lo=lo,
                               hi=hi, step=step, is_char_array=True,
                               raw_array_elem=raw_elem,
                               raw_array_lb=raw_lb)
    # ── Numeric (non-character) 1-D array SECTION (value/read context) ──
    # A rank-1 numeric section A(lo:hi) / A(lo:) / A(:hi) / A(:) is a VALUE
    # section: it must read exactly the selected rows, and as a READ it must
    # keep round-12's fast ZERO-COPY form (the bare array) whenever the
    # selected range is the array's WHOLE declared extent — converting those
    # reads to a .slice() proxy was the round-13 D4 +8s MYSTRAN regression
    # (audit A/B#2: reverting expr_hir+expressions read-side to round-12
    # restored 47.38s parity).  Correctness work is confined to sections
    # round-12 got WRONG: a fabricated lo=1 on A(0:9) read rows 1..hi
    # (dropping row 0) and an open-ended A(lo:) with hi None rendered the
    # WHOLE array, dropping the lo cutoff.
    #
    # Lower-bound / upper-bound authority = the array's DECLARED dims (the
    # single shared authority for this rank-1 read core — Root #1 uniformity):
    #   bare ':'  → declared lower bound
    #   open end  → declared upper bound (literal when constant; the runtime
    #               0 marker when the upper is deferred/symbolic)
    #
    # ``numeric_slice`` is restricted to LOCAL (current-unit / dummy) arrays:
    # an external-module member (ext_info set) is either a bare-C array
    # (handled by the ``raw_array_slice`` path above) or a native-Fortran
    # descriptor (f2c::fortran_array) whose whole-colon / open-end sections
    # round-12 emitted as the bare descriptor or an explicit-1 slice — those
    # shapes are NOT to be touched here (module-array section handling has its
    # own descriptor slice_view machinery).  numeric_slice only re-routes the
    # rank-1 READ core for genuine f2c::arr locals, where the D4 .slice()/
    # whole-array-shape distinction actually applies.
    numeric_slice = (not is_char_arr) and ext_info is None
    whole_array = False                       # read covers the array's full extent
    if numeric_slice and sym is not None and getattr(sym, 'is_array', False):
        dims = getattr(sym, 'dimensions', None) or []
        if dims:
            d0 = dims[0]
            # A whole-colon A(:) is the entire array regardless of declared
            # bounds, and a declared-lower open end A(lb:) likewise spans the
            # full extent — both keep the bare-array render (round-12 parity).
            _hi_was_none = hi is None
            _lo_was_none = lo is None
            _step_is_unity = step is None or is_one_literal(step)
            if _step_is_unity and _hi_was_none and _lo_was_none:
                # A(:) — whole-array-colon read: never build a slice.
                whole_array = True
            elif hi is None:
                # Open-ended A(lo:) / A(lo::st): only a whole-array read when
                # lo is a CONSTANT equal to the declared lower bound (A(lb:)).
                _decl_lb = d0.lower if getattr(d0, 'lower', None) is not None else 1
                _lo_matches_lb = (
                    _step_is_unity and lo is not None
                    and isinstance(lo, CppLiteral)
                    and str(lo.value).strip() == str(_decl_lb))
                if _lo_matches_lb:
                    whole_array = True
                else:
                    # Genuine partial read: resolve the missing upper bound so
                    # the renderer can emit the cutoff (never the bare array).
                    if lo is None:
                        # A(::st) — both bounds elided but STRIDED.  A stride
                        # cannot ride an open-form tag (slice_stride takes a
                        # concrete f2c::range), so both bounds must be values
                        # here: the declared lower bound, or the language
                        # default 1 when the dim is deferred (same convention
                        # as ``_decl_lb`` above).
                        lo = CppLiteral(value=str(
                            d0.lower if getattr(d0, 'lower', None) is not None
                            else 1))
                    if hi is None:
                        up = getattr(d0, 'upper', None)
                        if up is not None:
                            hi = CppLiteral(value=str(up))
                        # A deferred (``:``/``*``) upper stays None — an ELIDED
                        # bound, rendered as the open-form tag and resolved by
                        # the array to its OWN ubound.  A 0 here is a literal
                        # subscript once the runtime stopped reading 0 as
                        # "elided", and would silently truncate the section.
            elif lo is None:
                # Bare-':' lower bound with a present upper (A(:hi)): resolve to
                # the declared lower bound WHEN THERE IS ONE (NOT a fabricated
                # 1 — A(:5) on A(0:9) must read row 0..5).  A dim with no
                # declared lower leaves ``lo`` None on purpose: that is an
                # ELIDED bound, rendered as the open-form tag and resolved by
                # the array itself.  A fabricated 0 there is not a marker but a
                # real subscript — it made ``B(:3)`` (lbound 1) read element 0
                # and made ``Z(:-2)`` on Z(-5:5) read as a whole-dimension
                # section (4 elements, not 11).
                if getattr(d0, 'lower', None) is not None:
                    lo = CppLiteral(value=str(d0.lower))
    # Mirror of the renderer's refusal (CppSubstringRef.render, numeric_slice):
    # a STRIDED section cannot ride an open-form bound tag (slice_stride takes
    # a concrete f2c::range), so both bounds must be values by the time the
    # node is built.  A deferred-shape base reaches here with nothing to
    # resolve — ``INTEGER, POINTER :: a(:)`` knows its extent only at run
    # time, and for a POINTER the symbol's dims were moved into the
    # ``ptr_array`` type wrapper, so even the resolution block above is
    # skipped and BOTH bounds come out None.  The renderer's refusal is a
    # ValueError raised during EMISSION, which is outside both the per-unit
    # lowering guard and EmitPass's per-file loop: it aborted the whole batch
    # and surfaced as "Pipeline crashed" instead of a conversion error
    # (gap_dg_is_contiguous_1: ``is_contiguous(a(::s))``).  None is not a
    # value a bound can be fabricated from — 0 is a legal subscript whenever
    # lbound <= 0 — so this is an unsupported construct, diagnosed HERE where
    # the construct is known: the unit fails conversion with a message that
    # names it, instead of the emitter aborting the run.
    if numeric_slice and not whole_array and step is not None \
            and not is_one_literal(step) and (lo is None or hi is None):
        from src.pipeline_utils import PipelineError
        raise PipelineError(
            f"cannot lower the strided section of {sname!r}: a strided "
            f"section needs concrete bounds, and this base's bounds are not "
            f"known at compile time (its dimension is deferred, so the "
            f"extent is a run-time value)")
    # Array slice (no indices for slices)
    return CppSubstringRef(name=sname, module_name=module_name, lo=lo,
                           hi=hi, step=step, is_char_array=True,
                           numeric_slice=numeric_slice,
                           whole_array=whole_array,
                           raw_array_elem=raw_elem,
                           raw_array_lb=raw_lb)


# ═══════════════════════════════════════════════════════════════════
# Binary / Unary operators
# ═══════════════════════════════════════════════════════════════════

_FORTRAN_OP_MAP = {
    "+": " + ", "-": " - ", "*": " * ", "/": " / ",
    ".EQ.": " == ", ".NE.": " != ", ".LT.": " < ", ".LE.": " <= ",
    ".GT.": " > ", ".GE.": " >= ",
    # F90-style operators (parser normalizes .GT./> etc to raw C++ operators)
    ">": " > ", "<": " < ", ">=": " >= ", "<=": " <= ",
    "==": " == ", "!=": " != ",
    ".AND.": " && ", ".OR.": " || ",
    ".EQV.": " == ", ".NEQV.": " != ",
    "//": " + ", "/=": " != ",
}

# Comparison operators on CHARACTER substrings: the substring lowers to
# std::string whose native operators do not space-pad the shorter operand
# the way Fortran CHARACTER comparison requires.  Route these through the
# runtime padded-comparison helpers instead.
_SUBSTR_COMPARE_RUNTIME = {
    ".EQ.": "STR_EQ", ".NE.": "STR_NE", ".LT.": "STR_LT", ".LE.": "STR_LE",
    ".GT.": "STR_GT", ".GE.": "STR_GE",
    "==": "STR_EQ", "!=": "STR_NE", "<": "STR_LT", "<=": "STR_LE",
    ">": "STR_GT", ">=": "STR_GE", "/=": "STR_NE",
}


def _char_constant_body(interior: str) -> Optional[str]:
    """Body of a C++ CHARACTER constant for a one-character Fortran value.

    *interior* is that value's spelling inside a C++ string literal, i.e.
    already C-escaped by ``_lower_char_literal`` (``\\`` → ``\\\\``, ``"`` →
    ``\\"``).  A one-character Fortran value is therefore one character here,
    or one of those two escape sequences.  A C++ character constant needs the
    APOSTROPHE escaped as well — bracketing a bare ``'`` with two apostrophes
    spells the empty constant ``''``, which g++ rejects ("empty character
    constant").  Returns None when the value is not a single character.

    This is the ONE escaping rule for that spelling: the assignment path
    (``stmt_hir._char_literal_single_quote``) reads it too, so the two can no
    longer drift apart.
    """
    if interior == "'":
        return "\\'"
    if len(interior) == 1 or interior in ('\\"', "\\\\"):
        return interior
    return None


def _lower_binary_op(expr: HirBinaryOp,
                     ctx: LowerContext) -> Optional[CppExpression]:
    """Convert HirBinaryOp to CppBinaryOp or CppFunctionCall (for **)."""
    left = lower_expr(expr.left, ctx)
    right = lower_expr(expr.right, ctx)
    if left is None or right is None:
        return None

    op = expr.op

    # Power: f2c::pow()
    if op == "**":
        return CppFunctionCall(
            name=_rn("pow"),
            args=[left, right],
            is_intrinsic=True,
        )

    # For assignment '=', return just the RHS (keyword argument value)
    if op == "=" and right:
        return right

    # String concatenation: delegate to CppIR transform layer
    if op == "//":
        from src.cpp_ir.transform import constant_fold_string_concat
        folded = constant_fold_string_concat(left, right, op)
        if folded is not None:
            return folded
        return CppBinaryOp(left=left, op=" + ", right=right)

    # CHARACTER comparison with a substring operand: use the runtime
    # space-padded comparison (native std::string == would not pad).
    if (op in _SUBSTR_COMPARE_RUNTIME and
        (isinstance(left, CppSubstringRef) or isinstance(right, CppSubstringRef)) and
        not (getattr(left, 'is_char_array', False) or getattr(right, 'is_char_array', False))):
        # SINGLE-CHARACTER substring operands (s(J:J)): the generic path
        # lowers each side to ``s.substr(J, J)`` — a std::string (heap or
        # SSO) construction per character compared.  A 1-char Fortran
        # substring is exactly the string's J-th character, and the runtime
        # ``fstring::operator()`` returns it by value with NO allocation.
        # Comparing two chars never needs space-padding (both length 1), so
        # emit ``f2c::str_eq(s(J), t(K))`` on the char operands.  Hot in
        # MYSTRAN's ALLOCATED_MEMORY 588-entry linear scan (ARRAY_NAME(J:J)
        # == ALLOCATED_ARRAY_NAMES(I)(J:J) per char) — thousands of substr
        # constructions per deck eliminated.
        import dataclasses
        def _sc(sr: CppExpression) -> Optional[CppExpression]:
            """Return sr rewritten to the char access s(J) if it is a
            bounded single-char substring s(J:J), else None."""
            if not isinstance(sr, CppSubstringRef):
                return None
            if sr.is_char_array or sr.address_mode or sr.step is not None:
                return None
            if sr.lo is None or sr.hi is None or sr.single_char:
                return None
            lo_s = sr.lo.render() if hasattr(sr.lo, 'render') else None
            hi_s = sr.hi.render() if hasattr(sr.hi, 'render') else None
            if lo_s is None or lo_s != hi_s:
                return None  # multi-char span → keep substr + padded compare
            return dataclasses.replace(sr, single_char=True)
        def _is_one_char_lit(ce: CppExpression) -> bool:
            """True when ce is a string literal of exactly one character
            (e.g. ``" "``, ``"$"``, ``"+"``)."""
            return _as_char_lit(ce) is not None
        def _as_char_lit(ce: CppExpression) -> Optional[CppExpression]:
            """A 1-character string literal as a CHARACTER literal.

            The other side of such a comparison is a single character (the
            Fortran ``s(J:J)``), so the literal has to be a ``char`` too —
            ``s(1) == "G"`` compares a char against a ``const char*`` and does
            not compile.  Returns None when ce is not a 1-char literal.

            The interior is taken positionally (``interior()``) and its C++
            character-constant spelling comes from ``_char_constant_body`` —
            the same rule the assignment path applies, so a literal whose
            value is an apostrophe renders as ``'\\''`` rather than the
            invalid empty constant ``''``.
            """
            if not isinstance(ce, CppStringLiteral):
                return None
            body = _char_constant_body(ce.interior())
            if body is None:
                return None
            return CppLiteral(value=f"'{body}'", lit_type="CHARACTER")
        lsc = _sc(left)
        rsc = _sc(right)
        # A 1-char substring still lowers to the character access s(J) (no
        # std::string construction), but the COMPARISON is written as the C++
        # operator the reader expects rather than a runtime call: the runtime
        # defines operator==/</* on char and on substr_proxy with Fortran's
        # space-padded semantics, so `s(1:3) == "abc"` says what the Fortran
        # said.  Hot sites: MYSTRAN's ALLOCATED_MEMORY linear scan
        # (ARRAY_NAME(J:J) == ALLOCATED_ARRAY_NAMES(I)(J:J) per char) and the
        # L1U card readers (token.substr(i,i) against ' '/'$'/'+').
        cpp_op = _FORTRAN_OP_MAP.get(op)
        if cpp_op is None:
            return None
        if lsc is not None and rsc is not None:
            return CppBinaryOp(left=lsc, op=cpp_op, right=rsc)
        rcl = _as_char_lit(right)
        if lsc is not None and rcl is not None:
            return CppBinaryOp(left=lsc, op=cpp_op, right=rcl)
        lcl = _as_char_lit(left)
        if lcl is not None and rsc is not None:
            return CppBinaryOp(left=lcl, op=cpp_op, right=rsc)
        return CppBinaryOp(left=left, op=cpp_op, right=right)

    # Fortran INTEGER + - * wrap around (two's-complement).  That IS what the
    # emitted C++ does: the plain operator is both correct and what a reader
    # expects to see — the runtime wrappers this used to emit
    # (f2c::iadd/isub/imul) said the same thing in a form Fortran never spells.
    #
    # The one place the wraparound is load-bearing rather than incidental is
    # the arithmetic IF's three-way test on a DIFFERENCE (``IF (a - b) n,z,p``
    # lowers in stmt_hir._lower_hir_arithmetic_if), because a compiler that may
    # assume signed overflow never happens rewrites ``a - b < 0`` into
    # ``a < b`` — flipping the branch exactly when the subtraction wraps.  That
    # form therefore routes through f2c::arith_if_neg/arith_if_zero, which
    # compute the difference in the unsigned domain; it does not rely on any
    # build flag.  A plain relational ``IF (a - b .LT. 0)`` compares real
    # values and keeps the ordinary operator, as here.
    cpp_op = _FORTRAN_OP_MAP.get(op)
    if cpp_op is None:
        return None

    # An array CONSTRUCTOR written as an operand of a whole-array operator
    # lowers to its brace list, which is ``arr``'s ``initializer_list``
    # CONSTRUCTOR — a spelling only an initialization or an assignment
    # accepts.  As a binary operand it is not an expression at all, so
    # ``a == [1,2,3]`` emitted ``a == {1,2,3}`` and did not compile.  Fortran
    # makes the constructor an array VALUE of its own (F2018 7.5.2 R769), and
    # the container ``_array_value_materializer`` declares IS that value, so
    # it is materialized here — the same container every other array-valued
    # operand already goes through, not a second representation.
    left = _materialize_binary_array_operand(expr.left, left, ctx)
    right = _materialize_binary_array_operand(expr.right, right, ctx)

    return CppBinaryOp(left=left, op=cpp_op, right=right)


def _materialize_binary_array_operand(ea: Any, value_expr: CppExpression,
                                      ctx: LowerContext) -> CppExpression:
    """Give an array CONSTRUCTOR / IMPLIED-DO operand its ``arr`` container.

    Returns *value_expr* unchanged for anything that already has storage (a
    name, a call result, any other expression) — those are operands in their
    own right and copying them would change what the statement does.  The
    rank and element type come from the node's own resolved type, the same
    authority every consumer reads.
    """
    from src.hir.nodes import HirArrayConstructor as _HAC, HirImpliedDo as _HID
    if not isinstance(ea, (_HAC, _HID)):
        return value_expr
    from src.cpp_ir.cpp_types import CppArrayType as _ArrT
    from src.abi.types import type_to_string as _tts
    _at = getattr(ea, 'cpp_type', None)
    if not isinstance(_at, _ArrT) or _at.element_type is None:
        return value_expr
    _m = _array_value_materializer(ea, _tts(_at.element_type),
                                   len(_at.extents), value_expr, ctx, None)
    return _m if _m is not None else value_expr


def _lower_unary_op(expr: HirUnaryOp,
                    ctx: LowerContext) -> Optional[CppExpression]:
    """Convert HirUnaryOp to CppUnaryOp."""
    operand = lower_expr(expr.operand, ctx)
    if operand is None:
        return None

    # An array CONSTRUCTOR operand lowers to its brace list, which is a
    # spelling only an initialization accepts — ``-[10,20,30]`` is not an
    # expression.  Same materialization as the binary operands (see
    # ``_materialize_binary_array_operand``): the container IS the array value
    # (F2018 7.5.2 R769), so there is one representation for it, not two.
    operand = _materialize_binary_array_operand(expr.operand, operand, ctx)

    op = expr.op
    if op == "-":
        if isinstance(operand, CppLiteral) and operand.value.isdigit():
            return CppLiteral(value=f"-{operand.value}")
        return CppUnaryOp(op="-", operand=operand)
    if op == ".NOT.":
        return CppUnaryOp(op="!", operand=operand)
    # Fallback: treat unknown unary op
    return CppParenExpr(inner=CppLiteral(value=f"{op}{operand.render()}"))


# ═══════════════════════════════════════════════════════════════════
# Function call (the most complex case)
# ═══════════════════════════════════════════════════════════════════

def _lower_function_call(expr: HirFunctionCall,
                         ctx: LowerContext) -> CppExpression:
    """Convert HirFunctionCall to CppFunctionCall / CppF2CAbiCall / etc.

    Handles:
    - Intrinsic function → C++ runtime name mapping
    - Array access disguised as function call
    - ABI-mangled calls (F2C_ABI_PROC)
    - Statement function calls
    - Character argument hidden length parameters
    - Function pointer calls (via reinterpret_cast)

    ``expr`` is the concrete ``HirFunctionCall`` (the dispatcher reaches this
    only from its ``isinstance(expr, HirFunctionCall)`` arm): the body reads
    ``.is_intrinsic`` and forwards ``expr`` itself to
    ``_lower_intrinsic_call``, which declares the same concrete type.  The
    ``HirExpr`` annotation hid both.
    """
    name = resolve_rename(expr.name.lower(), ctx)
    gs = ctx.global_symbols
    sym = gs.get(name)

    # The call's actuals, in DUMMY order when the reference wrote keywords —
    # done here, before any branch consumes them, so every expression path
    # (user call, elemental, array/char return, structural) sees the same
    # association the source wrote.
    expr_args = _call_keyword_arg_exprs(expr, ctx)

    # Unwrap HirCallArg → HirExpr
    raw_args = _call_args_exprs(expr_args)

    # ── Intrinsic function ──
    if expr.is_intrinsic:
        return _lower_intrinsic_call(name, expr, raw_args, ctx)

    # ── USE-imported external-module array accessed as name(expr) ──
    # The defining module stays native Fortran, so its symbol is not in
    # global_symbols; ctx.external_module_use (the same authority
    # _lower_array_ref consults) records its type.  Unwrap to an array
    # reference (F2C_ABI_MODULE) instead of a user call (F2C_ABI_PROC).
    # This check must precede the ``sym.is_array`` array-as-call branch: a
    # converted module's array variable is registered in the global scope with
    # is_array=True, so a using unit's ``name(expr)`` would otherwise hit the
    # local-array branch and emit a bare identifier instead of the mangled
    # F2C_ABI_MODULE reference (gap_module_array_expr_bare).
    #
    # The lookup key is the LOCAL spelling: external_module_use records a
    # USE-rename (``use m, only: tbl => table``) under "tbl" (ModuleUsePass
    # keys by the import statement, exactly like _bind_module_aliases), so
    # expr.name — not the resolve_rename'd original name — is the key.
    # resolve_rename here serves the PROCEDURE branches below; a renamed
    # module-array element would miss the lookup and fall into the bare
    # ``sym.is_array`` branch (gap_char_ret_module_array_elem_arg_variant).
    ext_info = external_module_var_info(
        expr.name.lower(), ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    if ext_info is not None and isinstance(ext_info.get("cpp_type"), _CAT):
        args_exprs = [lower_expr(a, ctx) or CppLiteral(value="0") for a in raw_args]
        return _lower_external_module_array(ext_info, args_exprs)

    # ── Array access disguised as function call ──
    if sym and sym.is_array:
        return _lower_array_as_call(name, raw_args, ctx)

    # ── Elemental function with array arguments ──
    if sym and sym.is_elemental and _has_array_arg(raw_args, ctx):
        return _lower_elemental_expr_call(name, raw_args, ctx,
                                          local_name=expr.name.lower())

    # ── Derived type constructor (structure constructor) ──
    # ``ctx.struct_types`` is keyed by the C++ struct name, so a source name
    # resolves to it through the ABI authority — a type named like a C library
    # tag (``file_handle``) is keyed escaped.
    from src.abi.mangle import derived_type_name
    if derived_type_name(name) in ctx.struct_types:
        # The ORIGINAL actuals go with the binding: a derived type has no
        # callee signature, so the dispatcher's reorder is a no-op for it and
        # ``ordered_component_values`` applies the association itself, ONCE.
        # (Handing it the already-reordered ``expr_args`` as well would apply
        # it twice — and for a type whose name is also a procedure here, the
        # dispatcher's reorder is NOT a no-op, so the two would disagree.)
        return _lower_struct_constructor(
            name, _call_args_exprs(expr.args), ctx,
            list(expr.keyword_args or []))

    # ── General user-defined function call ──
    # Pass the HirCallArg list (not the unwrapped expressions) so
    # _collect_call_arg_exprs can read arg_abi / char_len written by
    # CallABIClassifierPass — the single ABI authority.
    #
    # ``local_name`` travels alongside: ``name`` above has already been
    # rewritten from its rename alias to the original module name, and the
    # ORIGINAL name does not identify a module when two modules export it.
    # The alias does, so the owner lookup must see the spelling the source
    # used (round-20 audit, group C finding 3).
    return _lower_user_call(name, expr_args, ctx,
                            local_name=expr.name.lower(), node=expr)


def _reorder_call_args(args: List[Any], keyword_args: Any,
                       callee_params: Any, ctx: LowerContext,
                       callee_name: str = "") -> List[Any]:
    """Actuals of a call, permuted into DUMMY order when written by keyword.

    A reference ``f(dummy=value)`` binds by NAME (F2018 15.5.2.4) while the
    C++ argument list is positional, so the actuals must be permuted before
    they are lowered.  The statement form (``call_hir.lower_call``) has always
    done this; the expression form did not, and the values were emitted in
    SOURCE order — a silent swap for a reference whose keyword order differs
    from the dummy order.

    An actual the call OMITS in the middle gets the same placeholder the
    statement form builds (``call_hir._empty_arg_abi``), so an omitted
    OPTIONAL dummy keeps a ``nullptr`` in its own slot instead of collapsing
    the argument list — the same rule, read from the same two authorities
    (``src/hir/keyword_args.associate_actuals`` for the association and
    ``call_hir._apply_keyword_args`` for the emission).

    Returns *args* unchanged when there is nothing to reorder: no keywords, no
    callee signature, an association the rule cannot determine, or a callee
    whose dummy list cannot be reached.  *callee_name* is the name the
    signature was looked up under — the caller's own resolution must win, so
    a USE-renamed reference is permuted against the ORIGINAL procedure's
    dummies (its own name finds no signature).
    """
    from src.hir.nodes import HirCall, HirCallArg
    from src.lowering.call_hir import _apply_keyword_args, _empty_arg_abi
    pairs = list(keyword_args or [])
    params = list(callee_params or [])
    if not pairs or not params or not args:
        return list(args)
    # ``_apply_keyword_args`` leaves a ``None`` placeholder for an omitted
    # OPTIONAL dummy; each becomes an ``omitted`` slot (``_empty_arg_abi``).
    ordered = _apply_keyword_args(
        HirCall(name=callee_name, args=list(args), keyword_args=pairs),
        pairs, params).args
    return [HirCallArg(expr=None, arg_abi=_empty_arg_abi())
            if a is None else a
            for a in ordered]


def _call_keyword_arg_exprs(expr: HirFunctionCall,
                            ctx: LowerContext) -> List[Any]:
    """The actuals of an EXPRESSION-form call, reordered into DUMMY order.

    Reads the reference's recorded association (``HirFunctionCall
    .keyword_args``) and the callee signature under BOTH the name as written
    and the USE-rename-resolved one — ``expr.name`` is the local spelling,
    which identifies no module when the name arrives through a rename alias,
    so a renamed callee is looked up under the original.

    Every expression path reaches the lowering through this helper (the
    dispatcher calls it before dispatching), so the elemental, array-return
    and char-return branches are covered without each remembering to; the
    statement-RHS path calls it too.
    """
    pairs = getattr(expr, 'keyword_args', None) or []
    if not pairs:
        return list(expr.args)
    sigs = ctx.callee_signatures or {}
    name = resolve_rename(expr.name.lower(), ctx)
    params = (sigs.get(name) or {}).get("params", [])
    return _reorder_call_args(expr.args, pairs, params, ctx, name)


def _call_args_exprs(args: List[HirCallArg]) -> List[Optional[HirExpr]]:
    """Extract the ``HirExpr`` of each ``HirCallArg``.

    The unwrap is deliberately defensive: the list holds ``HirCallArg``
    wrappers (``CallABIClassifierPass`` stamps ``arg_abi`` / ``char_len`` on
    them, and ``_lower_user_call`` needs those, which is why callers keep the
    wrapper list too), but a raw ``HirExpr`` is also accepted so a
    partially-classified call still lowers.  Hence ``hasattr`` rather than an
    unconditional ``.expr``, and hence ``Optional`` elements — an argument
    whose expression is missing stays in the list as ``None`` and each
    consumer decides (skip, or substitute a zero literal) rather than the
    list quietly changing length.
    """
    from src.hir.nodes import HirCallArg as _HirCallArg  # runtime: isinstance
    return [(a.expr if isinstance(a, _HirCallArg) else a) for a in args]


# ── Elemental function helpers ──────────────────────────────────

def _has_array_arg(raw_args: List[Optional[HirExpr]], ctx: LowerContext) -> bool:
    """Check if any argument is a whole-array reference."""
    gs = ctx.global_symbols
    from src.hir.nodes import HirVariable as _HirVar
    for a in raw_args:
        if isinstance(a, _HirVar) and a.name:
            sym = gs.get(a.name.lower())
            if sym and sym.is_array:
                return True
    return False


def _elemental_loop_size(raw_args: List[Optional[HirExpr]],
                         gs: ScopedSymbolTable) -> int:
    """Determine the ``f2c::ido`` loop size from the first array argument."""
    from src.hir.nodes import HirVariable as _HirVar
    for a in raw_args:
        if isinstance(a, _HirVar) and a.name:
            sym = gs.get(a.name.lower())
            if sym and sym.is_array and sym.dimensions:
                d = sym.dimensions[0]
                if d.upper is not None and d.lower is not None:
                    return d.upper - d.lower + 1
                if d.upper is not None:
                    return d.upper
    return 0


def _elemental_call_args(raw_args: List[Optional[HirExpr]], ctx: LowerContext,
                         loop_var: CppExpression) -> list:
    """Build ABI call args: array args indexed by *loop_var*, scalars as-is."""
    from src.hir.nodes import HirVariable as _HirVar
    gs = ctx.global_symbols
    call_args = []
    for a in raw_args:
        if isinstance(a, _HirVar) and a.name:
            sym = gs.get(a.name.lower())
            if sym and sym.is_array:
                call_args.append(CppF2CArg(
                    inner=CppFortranArrayRef(name=a.name, indices=[loop_var]),
                    int_width=ctx.int_width, real_width=ctx.real_width))
                continue
        lowered = lower_expr(a, ctx) or CppLiteral(value="")
        call_args.append(CppF2CArg(inner=lowered, int_width=ctx.int_width, real_width=ctx.real_width))
    return call_args


def _lower_intrinsic_elemental_call(c_name: str, raw_args: list,
                                    ctx: LowerContext) -> CppExpression:
    """Elemental intrinsic with array args → f2c::ido implied-DO expansion.

    Mirrors ``_lower_elemental_expr_call`` (user elemental procs) but emits
    the runtime intrinsic call (``c_name``) with array args subscripted by
    the loop variable.  The runtime has scalar overloads only for elemental
    math intrinsics (SQRT/SIN/...; mapped to std:: on purpose) and for
    string intrinsics like INDEX; the ido wrapper applies the scalar
    overload element-wise (铁律 0: elemental semantics are the authority,
    not a per-intrinsic array overload).  Nested elemental intrinsic calls
    (``SQRT(ABS(d))``) are scalarized recursively, so each level applies
    its scalar overload to the loop-subscripted leaf array.
    """
    loop_var = CppVariableRef(name="_i")
    array_size = _elemental_loop_size_expr(raw_args, ctx)
    call_args = [_elementalize_expr(a, ctx, loop_var) for a in raw_args]
    call_expr: CppExpression = CppFunctionCall(
        name=c_name, args=call_args, is_intrinsic=True)
    # A conversion's width goes on the LAMBDA BODY — this function renders
    # `c_name(args)` without knowing whether an argument is an array, so the
    # cast must be applied to the scalar element the body produces, never to
    # the f2c::ido expansion it returns (which is not convertible).
    call_expr = _conversion_result_cast(
        _conversion_fortran_name(c_name),
        raw_args[0] if raw_args else None, ctx, call_expr)
    lambda_body = CppLambdaExpr(
        capture="&",
        params=["int _i"],
        body=call_expr,
        return_type="auto",
    )
    return CppFunctionCall(
        name=_rn("ido"),
        args=[CppLiteral(value="1"),
              array_size,
              lambda_body],
        is_intrinsic=True,
    )


def _has_array_expr_arg(raw_args: List[Optional[HirExpr]], ctx: LowerContext) -> bool:
    """True when any argument is an array expression.

    A whole-array variable reference (``ABS(d)`` with ``d(:)``) or a nested
    elemental intrinsic call over array args (``SQRT(ABS(d))`` — the inner
    call is an array expression even though it is not a bare variable).
    Recursion is bounded to elemental intrinsic calls: a reduction
    (``SUM(d)``) is a SCALAR result and must never classify as an array
    expression.

    A rank-1 array SECTION (``x(1:n)``) is deliberately NOT classified here.
    It is a different node (``HirSubstringRef`` — the same node a CHARACTER
    substring uses, so only the base symbol could tell them apart), and the
    expansion that consumes this predicate elementizes a bare array VARIABLE
    only: classifying a section as an array sends the whole section to a
    scalar intrinsic with loop size 0 (measured on ``SQRT(ABS(x(1:n)))``), a
    silent wrong answer rather than a loud failure.  Sections are served by
    the runtime's own array overloads instead (``f2c::abs`` / ``f2c::conjg``
    over ``arr``), which take a section as a whole.

    The nested-call branch below is load-bearing and was once deleted by
    accident: without it ``SQRT(ABS(d))`` sees a non-array inner call, the
    outer ``SQRT`` never expands, and ``std::sqrt`` is handed a whole ``arr``
    (``tests/e2e_single/gap_module_alloc_array_abs`` is the guard, and its
    ``_variant`` sibling — ``SIN(COS(d))`` — exists so that a per-intrinsic
    patch cannot pass).
    """
    from src.hir.nodes import (HirVariable as _HirVar, HirFunctionCall as _HFC,
                               HirCallArg as _HirCallArg)
    gs = ctx.global_symbols

    def _is_array_expr(e: Any) -> bool:
        if isinstance(e, _HirVar) and e.name:
            sym = gs.get(e.name.lower())
            return bool(sym and sym.is_array and not sym.is_procedure)
        if isinstance(e, _HFC) and e.is_intrinsic \
                and (e.name or "").upper() in ELEMENTAL_INTRINSICS:
            return any(_is_array_expr(a.expr if isinstance(a, _HirCallArg) else a)
                       for a in e.args)
        return False

    return any(_is_array_expr(a) for a in raw_args)



def _elementalize_expr(expr: HirExpr, ctx: LowerContext,
                       loop_var: CppExpression) -> CppExpression:
    """Element-wise scalar form of an array expression.

    Array leaves are subscripted by *loop_var* (``d`` → ``d(_i)``, routed
    through ``_lower_array_ref`` so module arrays render the mangled
    ``F2C_ABI_MODULE`` symbol) and nested elemental intrinsic calls recurse
    (``SQRT(ABS(d))`` → ``std::sqrt(f2c::abs(d(_i)))``).  Non-array operands
    keep their normal lowering.  Elemental semantics are the authority
    (铁律 0): this is the single expansion path for every elemental
    intrinsic with array args.
    """
    from src.hir.nodes import (HirVariable as _HirVar, HirFunctionCall as _HFC,
                               HirArrayRef as _HirArrRef,
                               HirCallArg as _HirCallArg)
    gs = ctx.global_symbols
    if isinstance(expr, _HirVar) and expr.name:
        sym = gs.get(expr.name.lower())
        if sym and sym.is_array and not sym.is_procedure:
            ref = _HirArrRef(name=expr.name, indices=[_HirVar(name="_i")])
            return _lower_array_ref(ref, ctx)
        return lower_expr(expr, ctx) or CppLiteral(value="0")
    if isinstance(expr, _HFC) and expr.is_intrinsic:
        name_u = (expr.name or "").upper()
        if name_u in ELEMENTAL_INTRINSICS:
            c_name = FORTRAN_INTRINSIC_TO_C.get(name_u)
            args: List[CppExpression] = []
            for a in expr.args:
                inner = a.expr if isinstance(a, _HirCallArg) else a
                if inner is None:
                    # A missing argument expression lowers to the same zero
                    # placeholder the scalar leaves use below.
                    args.append(CppLiteral(value="0", lit_type="INTEGER"))
                    continue
                args.append(_elementalize_expr(inner, ctx, loop_var))
            call = CppFunctionCall(name=c_name or name_u, args=args,
                                   is_intrinsic=True)
            # A nested conversion (SQRT(REAL(dp_array))) narrows its own
            # element too — the outer loop variable reaches it unchanged, so
            # without this the inner values stayed 8 bytes wide and the outer
            # intrinsic read them as the narrower type.
            if name_u in KIND_LESS_CONVERSIONS and len(expr.args) == 1:
                _a0: Any = expr.args[0]
                inner = _a0.expr if isinstance(_a0, _HirCallArg) else _a0
                return _conversion_result_cast(name_u, inner, ctx, call)
            return call
    return lower_expr(expr, ctx) or CppLiteral(value="0")


def _elemental_loop_size_expr(raw_args: list, ctx: LowerContext) -> CppExpression:
    """Loop bound for the f2c::ido elemental expansion.

    The element count of the first array operand, resolved recursively
    through nested elemental intrinsic calls (``SQRT(ABS(d))`` → ``d``).
    A static extent folds to a literal; a deferred-shape array's size is a
    runtime ``f2c::size(arr)`` call (the arr / fortran_array overloads
    answer from the array's own storage / descriptor extents — the
    descriptor mirror reads the ALLOCATE-time extents).
    """
    from src.hir.nodes import HirVariable as _HirVar, HirFunctionCall as _HFC
    gs = ctx.global_symbols

    def _first_array_var(e: Any) -> Any:
        if isinstance(e, _HirVar) and e.name:
            sym = gs.get(e.name.lower())
            if sym and sym.is_array and not sym.is_procedure:
                return e
            return None
        if isinstance(e, _HFC):
            for a in e.args:
                r = _first_array_var(a.expr if hasattr(a, 'expr') else a)
                if r is not None:
                    return r
        return None

    for a in raw_args:
        var = _first_array_var(a)
        if var is None:
            continue
        name = var.name.lower()
        sym = gs.get(name)
        if sym and sym.dimensions:
            d = sym.dimensions[0]
            if isinstance(d.upper, int) and isinstance(d.lower, int):
                return CppLiteral(value=str(d.upper - d.lower + 1),
                                  lit_type="INTEGER")
            if isinstance(d.upper, int):
                return CppLiteral(value=str(d.upper), lit_type="INTEGER")
        # Runtime size: f2c::size(<whole-array ref>) — arr / fortran_array
        # overloads; the reference lowers through the mangled
        # F2C_ABI_MODULE symbol for module arrays.
        ref = lower_expr(_HirVar(name=name), ctx) or CppVariableRef(name=name)
        return CppFunctionCall(name=_rn("size"), args=[ref],
                               is_intrinsic=True)
    return CppLiteral(value="0", lit_type="INTEGER")


def _lower_elemental_expr_call(name: str, raw_args: List[Optional[HirExpr]],
                               ctx: LowerContext,
                               local_name: str = "") -> CppExpression:
    """Lower an elemental function call with array args → f2c::ido wrapper."""
    gs = ctx.global_symbols
    loop_var = CppVariableRef(name="_i")

    array_size = _elemental_loop_size(raw_args, gs)

    if array_size <= 0:
        # Fallback: emit normal call
        return _lower_user_call(name, raw_args, ctx, local_name=local_name)

    call_args = _elemental_call_args(raw_args, ctx, loop_var)

    # A CONTAINS (internal) procedure is lowered to a C++ LAMBDA, so the
    # element-wise reference must name the lambda — exactly as the scalar
    # call does (``_lower_user_call``'s contained arm).  The ABI spelling
    # below reaches a linker symbol no scope defines ('ltoi_' was not
    # declared in this scope).  ``contained_ident`` is the ONE authority for
    # both halves of the question, so this site cannot diverge from the
    # declaration site or from the scalar call site.
    _child_ident = contained_ident(name, ctx)
    if _child_ident is not None:
        call_expr: CppExpression = CppFunctionCall(name=_child_ident,
                                                   args=call_args)
    else:
        mod_name = module_proc_owner(local_name or name, ctx)
        call_expr = CppF2CAbiCall(name=name, args=call_args, mod_name=mod_name)

    lambda_body = CppLambdaExpr(
        capture="&",
        params=["int _i"],
        body=call_expr,
        return_type="auto",
    )

    return CppFunctionCall(
        name=_rn("ido"),
        args=[CppLiteral(value="1"),
              CppLiteral(value=str(array_size)),
              lambda_body],
        # f2c::ido is a runtime implied-DO construct (like f2c::pow): mark
        # intrinsic so post-lowering passes (e.g. WRITE func hoist) do not
        # treat it as a user function call and hoist it into a temp variable
        # whose declaration could be crossed by a preceding GOTO.
        is_intrinsic=True,
    )


def _intrinsic_kind_arg(arg: Any, ctx: LowerContext) -> Optional[int]:
    """Resolve an intrinsic kind-selector argument to its integer value.

    The selector may be an intrinsic-module kind name (``INT(x, C_INT)`` —
    resolved from the intrinsic tables), an integer literal (``INT(x, 8)``),
    the keyword form ``INT(x, KIND=8)``, or a named constant — including one
    the unit names through a USE-rename alias (``use m, only: ik => json_ik``
    then ``INT(x, ik)``; the alias is never a symbol, so the dereference is
    the shared evaluator's, not this call site's).  A named form is resolved
    by ``eval_kind_constant`` — the single authority ``KindResolutionPass``
    and ``ExprTypeResolutionPass`` read — so the *emitted* call cannot
    disagree with the type the semantic layer chose for it.  Returns ``None``
    when not statically resolvable (the caller then keeps the historical
    single-argument form).

    The keyword and positional spellings need no separate handling: the
    parser carries the association by NAME on the call and leaves the
    selector as a plain operand, so ``KIND=8`` and a positional ``8`` reach
    here as the same literal — which is what they mean (F2018 16.9.x fixes
    the result kind from the selector's VALUE, whichever way it is written).
    """
    from src.hir.nodes import HirLiteral, HirVariable
    if isinstance(arg, HirLiteral):
        if str(arg.lit_type).upper() == "INTEGER":
            try:
                return int(arg.value)
            except (ValueError, TypeError):
                return None
        return None
    if isinstance(arg, HirVariable):
        renames = (ctx.module_rename_map or {}).get(
            (ctx.file_id, ctx.unit_name), {})
        return eval_kind_constant(arg, ctx.global_symbols, renames=renames)
    return None


def _fold_const_size(expr_name: str, raw_args: List[Optional[HirExpr]],
                     ctx: LowerContext) -> Optional[CppExpression]:
    """Fold ``SIZE(ARR[, DIM])`` to a literal when ARR's shape is constant.

    SIZE is a Fortran inquiry function whose result is a compile-time
    constant whenever the array's shape is known at compile time
    (F2018 16.9.168; gfortran/flang fold explicit-shape SIZE).  The fold
    is required for the flat C-array view of a USE-imported module
    explicit-shape array: its header declares column-major flat storage
    ``extern T ...[N1*N2*...]`` (the Fortran ABI — the linker symbol is
    raw data, not an ``f2c::arr``), whose C++ type carries no shape, so no
    ``f2c::size`` overload can answer ``SIZE(ARR, DIM)``.  Folding keeps a
    compile-time-known inquiry at compile time instead of deferring it to
    a runtime call that cannot express it.

    Extents are read from the array's own ``CppArrayType`` — the symbol
    table for a unit-local array, ``external_module_use`` for an imported
    one (the single authorities) — never a re-derived sidecar.  Returns
    ``None`` (keep the runtime call) when the shape or DIM is not a
    compile-time constant.
    """
    if expr_name.upper() != "SIZE" or not raw_args:
        return None
    from src.hir.nodes import HirVariable as _HirVar
    arr = raw_args[0]
    if not isinstance(arr, _HirVar) or not arr.name:
        return None
    lname = arr.name.lower()
    # USE-imported external-module array: its own cpp_type is the
    # authority (the defining module may stay native Fortran — no
    # per-unit symbol exists in this unit's scope).
    ext_info = external_module_var_info(
        lname, ctx.external_module_use, ctx.file_id, ctx.unit_name,
        ctx.parent_unit_name, ctx.global_symbols)
    cat = ext_info.get("cpp_type") if ext_info is not None else None
    if not isinstance(cat, _CAT):
        sym = ctx.global_symbols.get(lname)
        cat = getattr(sym, 'cpp_type', None) if sym else None
    if not isinstance(cat, _CAT) or not cat.extents:
        return None
    ext_strs: List[str] = []
    for e in cat.extents:
        s = str(e).strip()
        # Only a pure decimal literal folds; sentinels / symbols
        # (``0``, ``*``, ``N``, ``7*ndofl``) keep the shape runtime.
        if not s.isdigit() or s == "0":
            return None
        ext_strs.append(s)
    if len(raw_args) == 1:
        total = 1
        for s in ext_strs:
            total *= int(s)
        return CppLiteral(value=str(total), lit_type="INTEGER")
    from src.hir.nodes import HirLiteral as _HirLit
    dim = raw_args[1]
    if not (isinstance(dim, _HirLit) and dim.lit_type == "INTEGER"):
        return None
    d = int(dim.value)
    if d < 1 or d > len(ext_strs):
        return None
    return CppLiteral(value=ext_strs[d - 1], lit_type="INTEGER")


def _type_directed_name(name: str, raw_args: List[Optional[HirExpr]]) -> Optional[str]:
    """Runtime helper for a GENERIC intrinsic, chosen by the operands' type.

    Fortran's ``MAX``/``MIN`` are generic: the result type follows the
    arguments.  ``intrinsics.TYPE_DIRECTED_INTRINSICS`` carries the mapping;
    this resolves the key it is looked up by.

    The key comes from the operands' own ``cpp_type`` — the authority
    ``ExprTypeResolutionPass`` sets — through the structural predicates.  A
    real operand keys on its exact type name so the AUTHORITY decides which
    widths share a helper (``f2c_r4`` -> ``max_real``, ``f2c_r8``/``f2c_r16``
    -> ``max_double``); this function deliberately does not compare type names
    itself, so that policy lives in one place (铁律 1 / arch guard 7).

    Returns ``None`` when the intrinsic is not type-directed or when no
    operand carries a usable type, so the caller keeps the flat table's entry
    rather than guessing.
    """
    from src.intrinsics import type_directed_runtime_name, dominant_type_key
    _key = dominant_type_key(getattr(_a, 'cpp_type', None) for _a in raw_args)
    if _key is None:
        return None
    # A non-integral operand makes the whole expression real, as in Fortran,
    # and among reals the widest decides — but a COMPLEX operand outranks a
    # REAL one, because for SQRT the two pick different helpers (`f2c::csqrt`
    # vs `std::sqrt`).  That ranking is the authority's own
    # (``intrinsics.dominant_type_key``), so this function does not compare
    # type names or order keys itself (铁律 1).
    return type_directed_runtime_name(name, _key)


def _builtin_arg_strategy(name: str) -> Optional[str]:
    """The registered ABI strategy for builtin runtime *name*, if any.

    The authority is ``intrinsics.BUILTIN_ARG_STRATEGY`` — the single place a
    builtin runtime subroutine's argument ABI is written down.  Shared so the
    statement path (``call_hir._lower_builtin_runtime``) and this expression
    path ask the same question of the same table; the table's own lookup keys
    the strategy by the LOWER-CASE name (``"etime"``), and every caller here
    passes a name that may be upper-case, so the normalisation lives in one
    spot.
    """
    from src.intrinsics import BUILTIN_ARG_STRATEGY
    return BUILTIN_ARG_STRATEGY.get((name or "").lower())


def _wrap_runtime_arg(args_exprs: List[CppExpression],
                      raw_args: List[Optional[HirExpr]],
                      ctx: LowerContext) -> List[CppExpression]:
    """Pass each actual the way its runtime helper expects it.

    A builtin whose registered strategy is ``addr_for_scalar`` takes a raw
    data pointer: the runtime declares ``f2c_r4*`` (its array convention), so
    an ARRAY actual must arrive as ``.data()`` and never as the ``f2c::arr``
    object.  The statement path already applies this
    (``call_hir._wrap_arg_addr_for_scalar``); this is the same rule for the
    expression path, which built its argument list straight from ``lower_expr``
    and so compiled a C++ type error instead —

        INSTALL/dsecnd_INT_ETIME.cpp:16:21: error: cannot convert
          'f2c::arr<float>' to 'f2c_r4*' {aka 'float*'}
            t1 = f2c::etime(tarray);

    A non-array scalar keeps its address-of (that same strategy's other leg),
    but only for a named variable: a literal or an expression has no address
    the callee may write through, so it stays as it is and the runtime's
    scalar overload is chosen instead.
    """
    from src.hir.nodes import HirVariable as _HirVar
    out = list(args_exprs)
    for i, a in enumerate(raw_args):
        if not isinstance(a, _HirVar) or i >= len(out):
            continue
        sym = ctx.global_symbols.get(a.name.lower())
        if sym is not None and sym.is_array:
            out[i] = CppDataRef(inner=out[i])
    return out


def _lower_intrinsic_call(name: str, expr: HirFunctionCall,
                          raw_args: List[Optional[HirExpr]],
                          ctx: LowerContext) -> CppExpression:
    """Lower an intrinsic function call to C++ runtime call."""
    from src.hir.nodes import HirVariable as _HirVar
    args_exprs = []
    # The HIR node each lowered argument came from, index-aligned with
    # ``args_exprs``.  Keying a decision on the lowered CppExpression alone
    # would mean reading its rendered text, which is exactly what must not
    # happen (a kinded literal renders as ``f2c_i8(1)`` — text indistinguishable
    # from a genuine call).  The HIR literal carries ``kind`` as a fact.
    arg_hir: List[Optional[HirExpr]] = []
    # A ``KIND=`` keyword argument is a TYPE SELECTOR, never a value: Fortran
    # fixes the result kind from it (F2018 16.9.x), and the runtime helper's
    # C++ return type already carries that width.  Passing it through as a
    # positional argument both changes the arity and emits the selector NAME
    # as an operand — and a selector is almost always a PARAMETER constant
    # (``INTEGER, PARAMETER :: WP = real32``), which has no storage, so the
    # emitted ``wp`` was an undeclared identifier
    # (SRC/cgedmd.cpp: ``CMPLX(RWORK(N+i),ZERO,KIND=WP)`` →
    # ``f2c::cmplx_float(rwork[...], zero, wp)``).
    #
    # Dropping it here is generic on purpose: the intrinsics that RESOLVE the
    # selector to retype their result (INT/FLOAT/REAL/IFIX/IDINT, see
    # ``_intrinsic_kind_arg`` below) read ``raw_args`` themselves and so are
    # unaffected, while every other intrinsic simply stops receiving a
    # non-operand.  A per-intrinsic special case would leave the next such
    # intrinsic broken.
    #
    # The parser carries each keyword actual's DUMMY NAME
    # (``expr.keyword_args``, F2018 R1520) with the value as a plain operand,
    # so which positions are selectors is read from that channel.
    _kw_index = {_i: _n for (_n, _i) in
                 (getattr(expr, 'keyword_args', None) or [])}
    _kind_selector_idx: set = set()
    for _i, _a in enumerate(raw_args):
        if str(_kw_index.get(_i, '')).lower() == "kind":
            _kind_selector_idx.add(_i)
    for _i, a in enumerate(raw_args):
        if _i in _kind_selector_idx:
            continue
        # A constructor in an argument position the RUNTIME declares as
        # ``std::initializer_list`` (a shape/control list) is initialized BY
        # that parameter, so it keeps the brace list it is; every other
        # position is an ordinary value and the constructor materialises into
        # its container (``_lower_array_constructor``).  Which positions those
        # are is a fact about the runtime's own signatures, declared once in
        # ``intrinsics.INTRINSIC_INIT_LIST_ARGS`` — never inferred here.
        from src.intrinsics import INTRINSIC_INIT_LIST_ARGS as _ILA
        if _i in _ILA.get(expr.name.upper(), ()):
            ae = lower_as_initializer(a, ctx) or CppLiteral(value="0")
        else:
            ae = lower_expr(a, ctx) or CppLiteral(value="0")
        # A USE-imported external-module EXPLICIT-shape array operand is a
        # bare C array (``extern T F2C_ABI_MODULE(mod, name)[]``, no
        # ``.to_arr()``), so no runtime array-intrinsic overload accepts it
        # (gap_matmul_module_array_rhs: ``matmul(transpose(t1), alpvec)``).
        # The array's shape lives in the CppIR type (compile-time extents),
        # so lowering must wrap the reference in a non-owning
        # ``f2c::arr<T,N>(base, std::array<int,N>{...})`` view — the same
        # view the whole-array-assignment paths use — for the runtime
        # overloads to see it.  Generic over every intrinsic: the wrap keys
        # on the OPERAND being a bare module array, never on the intrinsic
        # name (a matmul-only special case would leave DOT_PRODUCT /
        # TRANSPOSE operands broken).
        if isinstance(a, _HirVar):
            _info = external_module_var_info(
                a.name.lower(), ctx.external_module_use, ctx.file_id,
                ctx.unit_name, ctx.parent_unit_name, ctx.global_symbols)
            if _info is not None and is_bare_array_view(_info.get("cpp_type")):
                ae = _wrap_bare_array_view(ae, _info)
        args_exprs.append(ae)
        arg_hir.append(a)
    # A builtin runtime helper's argument ABI is registered once
    # (intrinsics.BUILTIN_ARG_STRATEGY) and applies to BOTH forms of the call.
    # The statement path applies it; without this the expression path passed
    # the f2c::arr object where the runtime declares a raw pointer, and the
    # generated C++ did not compile (ETIME, see _wrap_runtime_arg).
    if _builtin_arg_strategy(expr.name) == "addr_for_scalar":
        args_exprs = _wrap_runtime_arg(args_exprs, raw_args, ctx)
    from src.intrinsics import FORTRAN_INTRINSIC_TO_C

    # A kind-less conversion intrinsic (INT(x), FLOAT(x)) stores through the
    # file's DEFAULT kind, so its target width comes from the file's flags —
    # resolved by the table's own authority, never re-spelled here.
    c_name = _rn(expr.name, ctx.int_width, ctx.real_width)

    # A GENERIC intrinsic's runtime helper follows the operands' type, not the
    # name alone: ``MAX``/``MIN`` map to the r8 helper in the flat table, so an
    # INTEGER ``MAX(i, j)`` became ``f2c::max_double`` and list-directed output
    # printed ``7.0000000000000000`` where gfortran prints ``7`` (round-25
    # audit, F2).  The type comes from the operand's own ``cpp_type`` — the
    # authority ExprTypeResolutionPass already set — never from rendered
    # type-name text.  A type class the table does not cover keeps the flat
    # entry, so an unmodelled case does not silently change.
    _td = _type_directed_name(expr.name, raw_args)
    if _td is not None:
        c_name = _td

    # SIZE(ARR[, DIM]) — fold the compile-time-known-shape inquiry to a
    # literal (see _fold_const_size).  The fold is the root-cause fix for
    # the flat C-array module view; it is not a shape-specific special
    # case — the same standard fold applies to any array whose extents
    # and DIM are compile-time constants.
    folded = _fold_const_size(name, raw_args, ctx)
    if folded is not None:
        return folded

    # Elemental string intrinsic with array args — e.g. INDEX(char_array,
    # 'ET') applies the search to EVERY element.  The runtime has scalar
    # fstring/fstring_view overloads but no arr<fstring<N>,ND> overload, so
    # the call must go through the same f2c::ido implied-DO expansion as
    # user elemental procs (铁律 0: elemental semantics are the authority,
    # not a per-intrinsic array overload).
    if expr.name.upper() == "INDEX" and _has_array_arg(raw_args, ctx):
        return _lower_intrinsic_elemental_call(c_name, raw_args, ctx)

    # Elemental MATH intrinsic with array args — SQRT(ABS(d)), SIN(x(:)),
    # ... — same expansion as INDEX: the runtime has scalar overloads only
    # (mapped to std:: on purpose), so array args must apply the scalar
    # overload element-wise through f2c::ido.  ``_has_array_expr_arg``
    # recurses through nested elemental calls (the inner ABS(d) IS an array
    # expression), so the whole chain scalarizes (gap_module_alloc_array_abs
    # / MYSTRAN LSQ_MYSTRAN ``work = SQRT(ABS(d))``).  ABS itself is NOT in
    # ELEMENTAL_ARRAY_IMPLIED_DO: it has a direct f2c::abs array overload
    # (array_intrinsics_v2.h + the fortran_array mirror), so a bare
    # ``ABS(d)`` keeps the direct array call.
    if expr.name.upper() in ELEMENTAL_ARRAY_IMPLIED_DO \
            and _has_array_expr_arg(raw_args, ctx):
        return _lower_intrinsic_elemental_call(c_name, raw_args, ctx)

    # Inquiry intrinsics dispatch on the type of their argument, not its
    # value.  A bare C++ integer literal is always int (4 bytes); wrap it in
    # the FILE's default INTEGER so HUGE(0) / KIND(0) / SIZEOF(0) report
    # that kind — 8 bytes under -i8.
    #
    # RADIX / DIGITS / RANGE belong to the same set: each takes an
    # ``INTEGER(k)`` argument as well as a REAL one (F2018 16.9.163/72/166),
    # so under -i8 ``RANGE(1)`` — a default-kind integer literal — must ask
    # the INTEGER(8) model (18), not INT's 9.  Without the wrap the
    # statement-level call answered the C++ literal's own model while the
    # PARAMETER fold (src/param_expr) answered the Fortran one, so the two
    # sides of one file disagreed and the guard ``n == RANGE(1) + 2`` was
    # false at -i8 (gap_local_param_intrinsic_expr).
    #
    # The wrap is for a literal that carries NO kind of its own.  A kinded
    # literal (``1_8``) already has its width — it lowers to ``f2c_i8(1)`` —
    # and re-wrapping it would overwrite that width with the file default:
    # at -i4 ``RANGE(1_8)`` then answered 9 where the source, and gfortran,
    # say 18.
    #
    # ISHFTC / MASKL / MASKR are the same question asked about a VALUE rather
    # than a model: their result kind is the value operand's own kind (F2018
    # 16.9.94/126/127), and their runtime helper deduces that kind from the
    # emitted operand — so a bare literal operand is the one shape where the
    # deduction has nothing to read.  Measured at -i8: ``ISHFTC(1, 31)``
    # produced -2147483648 (a 32-bit rotate) where gfortran, whose default
    # kind is INTEGER(8), gives 2147483648, and ``MASKL(13)`` produced
    # -524288 where the INTEGER(8) answer is -2251799813685248.  Same cause,
    # same wrap, same reason as the six above — the literal's TYPE is part of
    # what the call asks.
    if expr.name.upper() in ("HUGE", "KIND", "SIZEOF",
                             "RADIX", "DIGITS", "RANGE",
                             "ISHFTC", "MASKL", "MASKR"):
        args_exprs = [
            CppFunctionCall(name=default_int_type_name(ctx.int_width), args=[a])
            if _is_bare_int_literal(arg_hir[_i]) else a
            for _i, a in enumerate(args_exprs)
        ]

    # INT(x, KIND) / FLOAT(x, KIND) / REAL(x, KIND) — the kind selector picks
    # the cast target type; it is NOT a second cast operand (rendering
    # ``static_cast<T>(x, kind)`` is a C++ comma expression that compiles to
    # the wrong value).  Resolve the kind from an intrinsic-module selector
    # (C_INT → 4), a literal, or a named constant, then retype the cast.
    # Keyed on the Fortran intrinsic name (铁律 6c), not the resolved table
    # value; the kind-suffixed cast target spelling comes from abi/names.
    # REAL(A, KIND) and FLOAT(A, KIND) are the same conversion (A → real of
    # KIND kind — FLOAT is defined as the generic REAL conversion), so they
    # share the selector path with INT/IFIX/IDINT instead of a runtime
    # 2-arg overload that ignores the kind value.
    _CAST_INTRINSICS = ("INT", "IFIX", "IDINT", "FLOAT", "REAL")
    if expr.name.upper() in _CAST_INTRINSICS and len(raw_args) >= 2:
        kind_val = _intrinsic_kind_arg(raw_args[1], ctx)
        if kind_val is not None:
            args_exprs = [args_exprs[0]]
            if expr.name.upper() in ("INT", "IFIX", "IDINT"):
                c_name = int_cast_type_name(kind_val)
            else:
                c_name = real_cast_type_name(kind_val)

    # CMPLX(x, y, KIND) — the result KIND is COMPLEX's own, not REAL's or
    # INT's: it names the COMPONENT width and picks a DIFFERENT constructor.
    # Mapping CMPLX unconditionally to ``f2c::cmplx_float`` made the result a
    # COMPLEX(4) whatever the selector said, so the two REAL(8) operands were
    # narrowed to single precision first and the caller's COMPLEX(8) was
    # assigned the rounded value — half the mantissa gone.
    #
    # Corpus: ``SRC/zgedmd.f90`` (and its single-precision twin
    # ``cgedmd.f90``) build the scaled right singular vectors with
    # ``W(i,j) = CMPLX(RWORK(N+i),ZERO,KIND=WP)*W(i,j)`` — WP is real64 there
    # and real32 in cgedmd, so this is the one file pair in the corpus that
    # depends on the selector at all (measured: 2 sites, both line 1012).
    # The evidence that the width was being lost is arithmetic and
    # self-contained: ``W(i,j) = (V_k/Σ_k)(i,j)``, so ``RAW_W(i,j)/Σ_i`` must
    # reproduce it.  The reference reproduced it bit for bit
    # (1.54551676320030640e-01); we returned 1.54551677874704613e-01 — the
    # same quotient rounded to single precision.  ZGEEV then amplified that
    # 1.6e-9 into a Rayleigh-quotient error, ``RES(i)`` no longer matched the
    # driver's independently computed ``RES1(i)``, and ``zchkdmd`` failed with
    # 7.3e-12 against a 1.1e-13 bound.  See
    # tests/unit/test_cmplx_kind_selector_picks_result_kind.py.
    #
    # The selector arrives in two DETECTABLE forms, covering three call
    # shapes.  A keyword argument is named on the call
    # (``expr.keyword_args``), which is ``CMPLX(x, KIND=wp)`` when it sits
    # last of two arguments and ``CMPLX(x, y, KIND=wp)`` when last of three.
    # The other form is a plain third operand, ``CMPLX(x, y, wp)``; CMPLX has
    # no other third operand (F2018 16.9.49), so that position is always the
    # selector.
    #
    # Neither could be left alone.  The pre-fix generated code shows both
    # failures: the keyword form emitted ``f2c::cmplx_float(rwork[...], zero,
    # wp)`` — a PARAMETER, which has no storage, so an undeclared name — and
    # the positional form emitted ``f2c::cmplx_float(r, s, wp)``, three
    # arguments against a two-argument constructor, so it did not compile at
    # all.  Either way the selector is an OPERAND to drop, not a value to
    # pass: the chosen constructor's return type already carries the width.
    # A selector that does not resolve leaves the call exactly as it was.
    if expr.name.upper() == "CMPLX":
        from src.intrinsics import complex_ctor_for_kind
        _kind_pos = None
        if raw_args and str(_kw_index.get(len(raw_args) - 1, '')).lower() \
                == "kind":
            # ``CMPLX(x, KIND=wp)`` and ``CMPLX(x, y, KIND=wp)``
            _kind_pos = len(raw_args) - 1
        elif len(raw_args) == 3:
            # ``CMPLX(x, y, wp)`` — positional.  CMPLX takes no other third
            # operand (F2018 16.9.49), so this is always the selector.
            _kind_pos = 2
        if _kind_pos is not None:
            kind_val = _intrinsic_kind_arg(raw_args[_kind_pos], ctx)
            if kind_val is not None:
                args_exprs = args_exprs[:_kind_pos]
                c_name = complex_ctor_for_kind(kind_val)

    # PRESENT intrinsic: pass the void* pointer directly, not the dereferenced
    # typed reference (which doesn't exist for optional params).  Keyed on the
    # Fortran intrinsic name (铁律 6c) — the resolved table value may change.
    if expr.name.upper() == "PRESENT":
        present_args: List[CppExpression] = []
        for i, a in enumerate(raw_args):
            # ``raw_args`` holds unwrapped expressions (see _call_args_exprs);
            # a missing one has no name to test for PRESENT.
            a_name = a.name.lower() if isinstance(a, _HirVar) else None
            if a_name and _is_optional_dummy(a_name, ctx):
                # Use void* pointer name (_p_<name>) directly
                from src.abi.calling import param_void_ptr_name as _pvn
                from src.abi.mangle import safe_ident as _si
                from src.cpp_ir.nodes import CppParam as _CppParam
                from src.cpp_ir.cpp_types import CppFundamentalType as _CFT
                ptr_name = _pvn(_CppParam(name=_si(a_name), type=_CFT("void", 0), is_void_ptr=True))
                present_args.append(CppVariableRef(name=ptr_name))
            else:
                present_args.append(args_exprs[i]
                                    or CppLiteral(value="0", lit_type="INTEGER"))
        return CppFunctionCall(name=c_name, args=present_args, is_intrinsic=True)

    # A numeric 1-D array SECTION argument in a genuine sub-range
    # (SUM(A(1:5)), MAXVAL(A(2:)), DOT_PRODUCT(A(1:5), B), ...) lowers to a
    # CppSubstringRef whose render is a slice_proxy — the aliasing section
    # handle that WRITE/READ/call actuals use.  The runtime array intrinsics
    # take ``const arr<T,1>&``, which slice_proxy cannot bind (template
    # deduction does not consider user conversions), so a bounded/partial
    # section argument FAILED TO COMPILE (audit round-13 R13-D4 #1).
    # Materialize an OWNING 1-based arr via the runtime ``.to_arr()`` — the
    # same materialization the whole-array assignment / matmul machinery
    # already performs — generically over every intrinsic (keyed on the
    # OPERAND being a numeric sub-range slice, never the intrinsic name, so
    # SUM/DOT_PRODUCT/MAXLOC/... stay uniform).  A WHOLE-array numeric
    # section (A(:) / A(lb:) — ``whole_array``) renders the BARE arr and
    # binds directly: no .to_arr() wrap, preserving round-12's emission
    # byte-for-byte (the D4 +8s regression came from reshaping those reads).
    # A strided section already renders ``.slice_stride`` (owning arr) and a
    # bare-C-array raw slice already returns an arr, so the wrap keys on the
    # contiguous slice_proxy form only (numeric_slice, not whole_array,
    # unity/None step).
    for _i, _ae in enumerate(args_exprs):
        if isinstance(_ae, CppSubstringRef) and _ae.numeric_slice \
                and not _ae.whole_array \
                and (_ae.step is None or is_one_literal(_ae.step)):
            args_exprs[_i] = CppMethodCall(target=_ae, method="to_arr", args=[])
        # The MULTI-subscript section form (``a(i, {0,0})`` — a CppSliceRef,
        # not a CppSubstringRef) needs the same materialization, and it is the
        # form that actually needs it MOST: its runtime result is the lazy
        # ``arrs_section``, which has no contiguous ``data()`` buffer whenever
        # a dimension's section is non-unity and non-degenerate — so the
        # buffer-reading intrinsics (dot_product, sum, ...) summed the same
        # first element over and over instead of the section.  Measured:
        # ``dot_product(r(i,{0,0}), r(i,{0,0}))`` returned 1.0 for a row
        # (1,2,2) whose dot product is 9, failing
        # tests/e2e_single/gap_dot_product_array_slice.f90 (which passed
        # before, when this section still went through ``.slice()`` and
        # materialized).  to_arr() is the existing materialization hook, and
        # it returns an owning 1-based arr in column-major order — exactly
        # what these intrinsics read.
        # The ONE exception is the inquiries whose result IS the operand's
        # own SHAPE (``intrinsics.SHAPE_INQUIRY_INTRINSICS``): they ask the
        # section what its rank and extents are, and this materialization is
        # exactly what throws both away — it is a flat rank-1 temporary.
        # Measured: ``SHAPE(a(1:1, i:j:1))`` answered ``(0)`` where gfortran
        # answers ``(1, 0)``.  The section states both facts itself
        # (``arrs_section::section_rank/section_extent``), so it is passed on
        # as written and the runtime's section overloads of SHAPE/LBOUND/
        # UBOUND read them.
        elif isinstance(_ae, CppSliceRef) and not _ae.raw_array \
                and expr.name.upper() not in SHAPE_INQUIRY_INTRINSICS:
            args_exprs[_i] = CppMethodCall(target=_ae, method="to_arr", args=[])

    if c_name:
        # Rank-generic RESHAPE: derive the result rank R from the
        # compile-time SHAPE literal length (CppInitializerList), so the
        # runtime can return any rank — Fortran RESHAPE supports arbitrary
        # result rank, not just 2-D.  A computed (runtime) SHAPE keeps the
        # historical 2-D overload.
        if expr.name.upper() == "RESHAPE" and len(args_exprs) >= 2 \
                and isinstance(args_exprs[1], CppInitializerList):
            c_name = f"{c_name}<{len(args_exprs[1].elements)}>"
        # A SCALAR conversion operand: the runtime's REAL overload keeps its
        # operand's width, so the default kind's width must be spelled (see
        # intrinsics.conversion_cast_width).  Keyed on the Fortran name and
        # the resolved c_name, which keeps an ARRAY-valued operand out: that
        # one returned above as an f2c::ido expansion whose lambda body
        # already carries its cast.
        _conv = expr.name.upper()
        if _conv in KIND_LESS_CONVERSIONS \
                and len(raw_args) == 1 \
                and str(c_name) == _runtime_name_of_conversion(_conv):
            return _conversion_result_cast(
                _conv, raw_args[0], ctx,
                CppFunctionCall(name=c_name, args=args_exprs,
                                is_intrinsic=True))
        return CppFunctionCall(name=c_name, args=args_exprs, is_intrinsic=True)
    return CppFunctionCall(name=name, args=args_exprs, is_intrinsic=True)


def _lower_array_as_call(name: str, raw_args: List[Optional[HirExpr]],
                         ctx: LowerContext) -> CppExpression:
    """Lower array access that was parsed as a function call.

    The Fortran ``name(expr)`` form is syntactically ambiguous between a
    function call and an array element reference; the parser models it as a
    call and the symbol table resolves the role.  Once resolved to an array,
    the reference must lower through the SAME array path as a genuine
    ``HirArrayRef`` — never a parallel one.  The duplicate path previously
    emitted a bare ``CppFortranArrayRef`` (``operator()``), which breaks for
    an assumed-size dummy array: its void* deref restores a raw pointer
    (``T*``), and ``T*`` has no ``operator()`` (gap_internal_subr_module_var_
    array_arg: ``a(imid, i)`` → "expression cannot be used as a function").
    Delegating to ``_lower_array_ref`` (the same approach
    ``_elementalize_expr`` already uses) reuses the C-style-subscript,
    external/own-module-mangled, and slice branches so call-form and
    ref-form array accesses can never diverge.
    """
    from src.hir.nodes import HirArrayRef as _HirArrRef
    # A subscript whose expression is missing cannot become an index; it is
    # dropped, exactly as ``_lower_substring_ref`` drops one (the reference
    # keeps only the subscripts it can render).
    indices: List[HirExpr] = [a for a in raw_args if a is not None]
    return _lower_array_ref(_HirArrRef(name=name, indices=indices), ctx)


def _collect_call_arg_exprs(name: str, raw_args: list,
                            callee_params: Any, is_stmt_func: bool,
                            callee_info: Any,
                            ctx: LowerContext) -> Tuple[list, list]:
    """Wrap call arguments with ABI data-pointer/f2c_arg handling.

    *raw_args* may be ``HirCallArg`` nodes — carrying the ABI class and
    hidden length written by CallABIClassifierPass — or bare HIR
    expressions (callers that do not retain the wrapper, e.g. the
    statement-function / elemental fallback paths).

    Returns ``(args_with_len, hidden_len_args)``.
    """
    gs = ctx.global_symbols
    args_with_len: List[CppExpression] = []
    hidden_len_args: List[CppExpression] = []

    def _get_callee_param(i: int) -> Optional[Any]:
        if callee_params and i < len(callee_params):
            return callee_params[i]
        return None

    for i, a in enumerate(raw_args):
        # Set when the actual is a substring whose hidden length this
        # iteration already appended from the substring's OWN bounds — the
        # generic collector below must then not append a second one, and the
        # node carries no ``name`` for it to read anyway.
        _substring_len_added = False
        ea = a.expr if hasattr(a, 'expr') else a
        abi = getattr(a, 'arg_abi', '') or "scalar"
        char_len = getattr(a, 'char_len', 0) or 0
        if abi == "omitted" or ea is None:
            # An OPTIONAL dummy the call omits (the statement form's reorder
            # left it a placeholder — see ``_reorder_call_args``): its slot
            # must still be PASSED, as a bare ``nullptr``, exactly where it
            # belongs.  Falling through would lower a missing expression to an
            # empty ``f2c_arg()``, which does not compile.
            args_with_len.append(CppLiteral(value="nullptr"))
            continue
        arg_expr = lower_expr(ea, ctx)
        if arg_expr is None:
            arg_expr = CppLiteral(value="")

        _cp_char = _get_callee_param(i)
        if _cp_char is not None and _cp_char.is_assumed_char:
            is_char_callee = True
        else:
            # Fixed-length CHARACTER dummy too: the Fortran ABI passes a
            # hidden string length after every CHARACTER argument
            # (CHARACTER(n) as well as CHARACTER*(*), CHARACTER ARRAYS
            # carrying the element length) — mirror
            # call_hir._callee_param_is_char.
            from src.cpp_ir.cpp_types import CppStringType as _CppStrT
            from src.cpp_ir.cpp_types import CppArrayType as _CppArrT
            is_char_callee = bool(
                _cp_char is not None
                and (isinstance(_cp_char.cpp_type, _CppStrT)
                     or (isinstance(_cp_char.cpp_type, _CppArrT)
                         and isinstance(_cp_char.cpp_type.element_type,
                                        _CppStrT))))

        if abi == "class_descriptor":
            # A polymorphic (``class(t)``) dummy of a NATIVE module procedure
            # takes the compiler's descriptor, not the object's address.  The
            # SHAPE-based ``hasattr(ea, 'name')`` branch below would otherwise
            # claim the actual (it is a plain named variable) and pass the
            # data pointer — the same wrapper the statement form uses answers
            # this, so the two call forms cannot disagree.
            from src.abi.call_lowering import class_descriptor_arg
            args_with_len.append(
                class_descriptor_arg(arg_expr, ctx.int_width, ctx.real_width))
        elif is_stmt_func:
            args_with_len.append(arg_expr)
        elif _is_array_value_expr(ea):
            # An ARRAY-VALUED actual (constructor / implied-DO): Fortran
            # associates it with the dummy through a TEMPORARY (F2018
            # 15.5.5.2), so the temporary is materialized and described to
            # the callee exactly as a named array is.  This branch must come
            # before the ``hasattr(ea, 'name')`` one: the constructor node
            # carries no ``name``, so that branch never saw it and the value
            # fell through to the ``f2c_arg`` default, which handed the callee
            # the ADDRESS OF THE INITIALIZER LIST's temporary.
            _cp = _get_callee_param(i)
            _mat = _array_value_descriptor(
                ea, arg_expr, _cp.cpp_type if _cp is not None else None,
                ctx, None)
            if _mat is not None:
                _vdesc, _vlen = _mat
                args_with_len.append(_vdesc)
                if _vlen is not None:
                    hidden_len_args.append(_vlen)
            else:
                args_with_len.append(CppF2CArg(
                    inner=arg_expr, int_width=ctx.int_width,
                    real_width=ctx.real_width))
        elif abi == "descriptor":
            # Scalar POINTER/ALLOCATABLE actual — whether it is a NAMED
            # variable or a derived-type COMPONENT (``t%ival`` /
            # ``p->ival``).  WHICH object crosses its ``void*`` slot is the
            # CALLEE dummy's answer (F2018 15.5.2.4), and
            # ``descriptor_arg_object`` owns both.  Read off the ABI class,
            # which the classifier stamps for either node kind: the
            # name-keyed branch below cannot see a component (a
            # ``HirMemberAccess`` carries ``member``, not ``name``), so it
            # used to reach the generic ``f2c_arg`` default and hand the
            # callee the wrong object.
            from src.abi.call_lowering import descriptor_arg_object
            from src.lowering.call_hir import _callee_param_is_descriptor
            args_with_len.append(descriptor_arg_object(
                arg_expr,
                _callee_param_is_descriptor(callee_params, i, ctx, name)))
        elif abi == "char_star" and _is_variable_substring_actual(ea, ctx):
            # A CHARACTER substring actual (``path(i:i)``).  A substring is a
            # contiguous region of its PARENT's storage and a definable actual
            # argument, so the callee must bind the PARENT — the one rule for
            # both halves (the data pointer and the hidden length) is
            # ``substring_arg_parts``, taken from the runtime section this node
            # already renders, and the statement form reaches the same helper
            # from its char_star arm (``call_hir._build_call_args``).  The
            # generic ``f2c_arg`` default below handed the callee the section
            # VALUE on a path that is taken only when the name does not resolve
            # to an assumed-length dummy, and the hidden-length slot was read
            # off a node that carries no usable ``name`` — the parent's
            # declared width, or a zero.
            from src.abi.call_lowering import substring_arg_parts
            _sub = substring_arg_parts(arg_expr, ctx.int_width, ctx.real_width)
            if _sub is not None:
                _sub_wrapped, _sub_len = _sub
                # The slot's C++ type is the callee's, unless the declaration
                # here is the all-``void*`` fallback — which can take neither
                # answer.  Same rule, same predicate, as the statement form's
                # handling of the length it receives from this same helper.
                from src.hir.call_args import callee_decl_is_fallback
                if callee_decl_is_fallback(callee_info):
                    _sub_len = CppReinterpretCast(
                        target_type="void*", inner=_sub_len)
                args_with_len.append(_sub_wrapped)
                hidden_len_args.append(_sub_len)
                _substring_len_added = True
            else:
                args_with_len.append(CppF2CArg(
                    inner=arg_expr, int_width=ctx.int_width,
                    real_width=ctx.real_width))
        elif hasattr(ea, 'name'):
            a_gs = gs.get(ea.name.lower())
            # Assumed-shape callee dummy → descriptor pointer (the unified
            # assumed-shape ABI).  This REPLACES the whole-array data-pointer
            # wrapping below: the descriptor carries the shape, so no
            # data()/extent() args are emitted for this actual.
            from src.hir.nodes import HirVariable as _HirVar
            _cp_dims = _get_callee_param(i)
            _is_assumed_shape_dummy = (
                _cp_dims is not None
                and isinstance(_cp_dims.cpp_type, _CAT)
                and _cp_dims.cpp_type.is_assumed_shape
                and isinstance(ea, _HirVar))
            if _is_assumed_shape_dummy:
                _collect_assumed_shape_dims(ea, i, _get_callee_param,
                                            args_with_len, ctx)
            elif _callee_wants_char_descriptor(i, _get_callee_param):
                # Mirror of the statement form's refusal (see ``call_hir``):
                # a CHARACTER assumed-shape dummy takes a DESCRIPTOR, and this
                # lowering builds one only from a whole array.  A section or
                # element reaches here because it is not a named variable, so
                # the branch above never fired; the callee would then
                # reinterpret its bytes as a descriptor (measured: glibc heap
                # assertion).
                _cp_bad = _get_callee_param(i)
                raise ValueError(
                    "cannot pass a CHARACTER section / element to the "
                    f"assumed-shape dummy '{getattr(_cp_bad, 'name', '?')}' "
                    "— this lowering builds that descriptor only from a "
                    "whole array")
            elif a_gs and a_gs.is_array:
                from src.hir.nodes import HirVariable as _HirVar
                if isinstance(ea, _HirVar):
                    # Whole array variable → pass its data pointer.
                    #
                    # An assumed-size dummy used to be passed THROUGH here,
                    # because the ABI restored it as a raw T*.  It now binds
                    # as a non-owning f2c::arr like every other array dummy,
                    # so it needs .data() and the pass-through is exactly what
                    # stopped compiling:
                    #
                    #   sbdsvdx.cpp:153: error: cannot convert
                    #     'f2c::arr<float, 1>' to 'void*'
                    #     i = F2C_ABI_PROC(isamax)(f2c_arg(n), d, ...);
                    #
                    # Same change as wrap_call_arg's array arm (the statement
                    # form's wrapper); this is the expression form's.
                    if external_module_var_is_descriptor(ea.name.lower(), ctx):
                        # Native-Fortran descriptor → .base(), not .data()
                        args_with_len.append(CppMethodCall(
                            target=arg_expr, method="base", args=[]))
                    elif external_module_var_is_bare_array(ea.name.lower(), ctx):
                        # Cross-file module explicit-shape array → bare C
                        # array name (no .data() member): the name itself
                        # decays to the flat-storage data pointer.
                        args_with_len.append(arg_expr)
                    else:
                        # ``f2c_arg``, not a bare ``.data()``: this is the
                        # expression form of the same wrapping, and the
                        # actual may be a CONST view — an implied-DO lambda
                        # captures BY VALUE, so the copy inside the closure
                        # is const and ``arr::data()`` then returns
                        # ``const T*``, which the callee's ``void*`` slot
                        # cannot bind:
                        #
                        #   BANDIT_MODULE.cpp:3455: error: invalid
                        #     conversion from 'const void*' to 'void*'
                        #
                        # Stripping cv-qualifiers is what ``f2c_arg`` is for;
                        # the CHARACTER and slice arms below already use it.
                        args_with_len.append(CppF2CArg(
                            inner=arg_expr,
                            int_width=ctx.int_width, real_width=ctx.real_width))
                else:
                    # Array element/slice → f2c_arg (pass by address).
                    # A USE-imported module ALLOCATABLE/POINTER slice
                    # (slice_view — no data()) is packed to a contiguous
                    # temporary first (Fortran copy-in; see
                    # pack_descriptor_slice).
                    args_with_len.append(CppF2CArg(
                        inner=_pack_descriptor_slice(arg_expr), int_width=ctx.int_width, real_width=ctx.real_width))
            elif a_gs and a_gs.is_assumed_char:
                args_with_len.append(CppDataRef(inner=arg_expr))
            elif a_gs and is_scalar_descriptor_type(a_gs.cpp_type):
                # A deferred-length CHARACTER object (``character(len=:),
                # allocatable``): the ABI class is ``char_star`` — the callee's
                # dummy is an ordinary CHARACTER, not itself a descriptor
                # (that class is ``descriptor``, taken above) — so the object
                # that crosses is the actual's CHARACTER BUFFER.
                #
                # Spelling it ``f2c_arg`` would NOT do: that helper's
                # descriptor overload exists precisely to hand a descriptor
                # over BY ADDRESS, so it would pass the ``f2c::fortran_char``
                # object where the callee binds ``char*`` + a length — the
                # callee reading the descriptor's own fields as characters
                # (measured on this very reduction: ``f2c_arg(path)`` yielded
                # ``pre/\x04\x00\x00\x00`` — the descriptor's length field —
                # where ``path.data()`` yields ``pre/base``).
                #
                # ``f2c_arg(.data())`` is the statement form's answer for the
                # same actual (``abi.call_lowering._wrap_char_star_lvalue``'s
                # ``CppDataRef``, whose cv-stripping ``f2c_arg`` wrapper keeps
                # an INTENT(IN) caller's ``const char*`` bindable to the
                # callee's ``void*``), and the composition is the same one
                # ``substring_arg_parts`` states for a substring actual — one
                # rule, so the two call forms cannot disagree about which
                # object a CHARACTER actual hands over.
                args_with_len.append(CppF2CArg(
                    inner=CppDataRef(inner=arg_expr),
                    int_width=ctx.int_width, real_width=ctx.real_width))
            else:
                args_with_len.append(CppF2CArg(
                    inner=_pack_descriptor_slice(arg_expr), int_width=ctx.int_width, real_width=ctx.real_width))
        else:
            # No symbol names this actual — a DATA-REF component such as
            # ``h%name`` (json-fortran's ``p%name``).  A DEFERRED-length
            # CHARACTER one is the same descriptor object the symbol arm
            # above handles, and owes the same object: its BUFFER, not the
            # ``f2c::fortran_char`` object.  ``f2c_arg`` cannot be asked for
            # it — that helper's descriptor overload hands a descriptor over
            # BY ADDRESS precisely so a descriptor DUMMY receives it, so a
            # bare ``f2c_arg(h.name)`` gave the callee the descriptor's own
            # fields as characters (the same hazard the symbol arm documents).
            if is_scalar_descriptor_type(getattr(ea, 'cpp_type', None)):
                args_with_len.append(CppF2CArg(
                    inner=CppDataRef(inner=arg_expr),
                    int_width=ctx.int_width, real_width=ctx.real_width))
            else:
                args_with_len.append(CppF2CArg(
                    inner=arg_expr, int_width=ctx.int_width,
                    real_width=ctx.real_width))

        # The hidden CHARACTER length slot is asked of the SAME authority the
        # object half above was chosen from: a descriptor actual that
        # CLASSIFIED as CHARACTER is one the callee's dummy declared as a
        # deferred-length CHARACTER descriptor (the classifier stamps
        # ``descriptor`` for a character actual only when the dummy is one
        # too — call_abi_classifier), so the object crossing is the
        # descriptor and its LEN() is the value owed.  Reading it off the
        # ACTUAL's own type instead (``_is_char_descriptor_expr``) answered
        # the same for the shapes the classifier reaches today but stated a
        # different rule, so any other producer of ``descriptor`` would have
        # dropped the slot for a character actual or added a bogus ``len()``
        # for a numeric one.  The value is a RUNTIME value (the descriptor's
        # LEN(), set by whatever last allocated it) — there is no
        # compile-time length, which is why the classifier's ``char_len`` is
        # 0 here and this slot was silently filled with 0.  A callee that
        # builds its view from it then read a zero-length string out of
        # correct bytes (measured: ``LEN= 0 []`` where gfortran reports 6).
        if abi == "descriptor" and is_char_callee:
            hidden_len_args.append(CppMethodCall(
                target=arg_expr, method="len", args=[]))
        elif not _substring_len_added:
            _collect_hidden_char_len(ea, abi, char_len, is_char_callee,
                                     callee_info, gs, ctx, hidden_len_args,
                                     arg_expr)
    return args_with_len, hidden_len_args


def _is_variable_substring_actual(ea: Any, ctx: LowerContext) -> bool:
    """True when *ea* is an addressable variable substring actual.

    The expression form's read of the same question the statement form asks
    (``call_hir._is_variable_substring``) — ONE predicate, so a substring
    actual cannot be spelled one way by ``CALL`` and another by a function
    call.  The import is function-local because ``call_hir`` imports this
    module at module scope (it owns the predicate, and the dependency runs
    that way); it is asked here only for a CHARACTER callee dummy.
    """
    from src.lowering.call_hir import _is_variable_substring
    return _is_variable_substring(ea, ctx)


def _callee_wants_char_descriptor(i: int, get_callee_param: Callable[[int], Optional[Any]]) -> bool:
    """True when the callee's dummy at *i* is an assumed-shape CHARACTER
    array — the shape whose ABI slot is a compiler DESCRIPTOR."""
    from src.abi.calling import is_assumed_shape_char_array
    _cp = get_callee_param(i)
    return _cp is not None and is_assumed_shape_char_array(_cp.cpp_type)


def _is_array_value_expr(ea: Any) -> bool:
    """True when *ea* is an ARRAY-VALUED expression, not an array OBJECT.

    An array VALUE — a constructor (``[1,2,3]`` / ``(/ ... /)``, F2018 R769),
    an implied-DO (R771), or any expression whose result is an array — has no
    storage a callee could be handed, which is why Fortran associates such an
    actual with an array dummy through a TEMPORARY (F2018 15.5.5.2).  A NAME
    is an array OBJECT: it has storage of its own and is passed in place
    instead.

    The two families are recognized by different authorities, and each is the
    one that defines the fact:

    * a CONSTRUCTOR or implied-DO is a value by its SYNTAX alone, whatever
      its elements turn out to be, so it is recognized by node kind.  That
      also keeps an EMPTY constructor (``[]``) in the family, whose element
      type — and so whose ``cpp_type`` — there is nothing to derive;
    * any OTHER expression is a value when its TYPE says it is an array, and
      that type is ``HirExpr.cpp_type`` (``ExprTypeResolutionPass``) — the
      same authority every other consumer reads.  An intrinsic's array result
      is a semantic fact of the CALL (``intrinsics.ARRAY_TRANSFORM_INTRINSICS``),
      so ``reshape(a, [6])`` carries its array type here like any other
      expression.

    Only the node kinds that can BE an array value are asked: a call's
    result, and the whole-array operators (``a + b`` / ``-a`` over arrays,
    promoted to an array by ``_binary_type``/``_unary_type``).  A NAME is an
    array OBJECT with storage of its own and belongs to the named-variable
    path, so it is deliberately not tested here, even though a section
    (``a(1:2, 1)``) would be a value if its rank were recorded — see below.

    The TYPE test is what tells an array apart from a SCALAR-returning call:
    Fortran models ``name(args)`` as a call whether *name* is a function or an
    array (the ambiguity ``_call_type`` documents), and ``names(i)`` on an
    array of scalars is a rank-0 value.

    Leaving these out was a real defect rather than a restriction: the
    descriptor an assumed-shape dummy's ``void*`` slot receives is built by
    ``_array_value_descriptor``, so an expression actual that failed this test
    reached the generic ``f2c_arg`` wrap and crossed as its DATA POINTER.  The
    callee then read a descriptor out of an element buffer — measured as
    SIGSEGV in ``f2c::sum`` on ``gap_intrinsic_array_actual``
    (``call h%put(size(raw))`` / ``call h%put(reshape(raw, [6]))``).

    A SECTION actual (``raw(1:2, 1)``) is still NOT covered, and that is a
    separate defect rather than an omission here: it fails this test because
    ``_array_element_type`` types an ``HirArrayRef`` as its ELEMENT whatever
    the subscripts are, so a section's rank — which the subscript RANGES
    decide, not the name — is nowhere in its ``cpp_type``.  It therefore
    crosses as a data pointer and SIGSEGVs the same way (reproduced on
    ``call h%put_array(raw(1:2, 1))``); fixing it is a rank question in that
    resolver, not a node-kind question in this predicate.
    """
    from src.hir.nodes import (HirArrayConstructor as _HAC,
                               HirImpliedDo as _HID,
                               HirFunctionCall as _HFC,
                               HirBinaryOp as _HBO, HirUnaryOp as _HUO)
    if isinstance(ea, (_HAC, _HID)):
        return True
    if not isinstance(ea, (_HFC, _HBO, _HUO)):
        return False
    from src.cpp_ir.cpp_types import CppArrayType as _CArrType
    return isinstance(getattr(ea, 'cpp_type', None), _CArrType)


def _array_value_declared_rank(ea: Any) -> Optional[int]:
    """The rank an array CONSTRUCTOR's written content has, or ``None``.

    A nested constructor denotes one rank above its ac-values
    (``hir.type_identity``: ``[[1,2],[3,4]]`` is one array value of rank 1,
    making the outer constructor rank 2 — C7110), and a flat one is rank 1.
    ``None`` for a value that is not a constructor, or is a MIXED ac-value
    list (``[1, (j, j=1,3)]``) whose written shape this rule does not state —
    a caller reads that as "not stated here", never as rank 1.
    """
    from src.hir.nodes import HirArrayConstructor as _HAC
    if not isinstance(ea, _HAC):
        return None
    elements = [e for e in (ea.elements or []) if e is not None]
    if not elements or len(elements) != len(ea.elements or []):
        return None
    nested = [e for e in elements if isinstance(e, _HAC)]
    if not nested:
        return 1
    if len(nested) != len(elements):
        return None
    inner = _array_value_declared_rank(elements[0])
    return None if inner is None else inner + 1


def _emit_lowering_decl(name: str, cpp_type: CppType,
                        init_expr: Optional[CppExpression],
                        ctx: Optional[LowerContext],
                        extra_stmts: Optional[list]) -> None:
    """Declare one lowering temporary ahead of the statement being lowered.

    The two call forms accumulate preludes differently — the STATEMENT form
    (``call_hir``) collects them in ``extra_stmts``, emitted just before the
    call; the EXPRESSION form has no statement of its own and registers them
    on the body lowerer's pending list (``pending_char_ret``), flushed before
    the enclosing statement.  Both call forms of the array-valued actual below
    go through here, so the two cannot declare the same temporary differently.
    """
    if extra_stmts is not None:
        from src.cpp_ir.nodes import CppVarDecl
        extra_stmts.append(CppVarDecl(name=name, type=cpp_type,
                                      init_expr=init_expr))
        return
    assert ctx is not None
    ctx.pending_char_ret.append((name, cpp_type, None, init_expr))


def _array_value_materializer(ea: Any, elem_name: str, rank: int,
                              value_expr: CppExpression,
                              ctx: LowerContext,
                              extra_stmts: Optional[list],
                              elem_type: Optional[Any] = None,
                              ) -> Optional[CppVariableRef]:
    """Declare the ARRAY a rank-*rank* array-valued actual is materialized into.

    ``f2c::arr`` IS the Fortran temporary such an actual is associated
    through (F2018 15.5.5.2), and each spelling of an array value already has
    its exact counterpart on that container:

    * a CONSTRUCTOR (``[1,2,3]`` / ``(/ 1,2,3 /)``) lowers to the element
      list, which is ``arr``'s own ``initializer_list`` constructor
      (``_lower_array_constructor``) — the container is built directly;
    * an IMPLIED-DO (``(/ (i*i, i=1,n) /)``, R771) lowers to the ``f2c::ido``
      generator, which holds no storage — ``f2c::to_array`` walks it into one
      through the same body ``arr::operator=(implied_do)`` uses, so the two
      spellings share one walk and one container;
    * every OTHER array expression already lowers to an ``arr`` of its own
      (the whole-array operators build one) or to an ``arr``-shaped view,
      which ``arr``'s converting constructor adopts.

    The container is DECLARED here and returned by reference, so every caller
    reaches it the same way and none has to know which spelling produced it.

    ``None`` when this is not a spelling the container can be built from at
    this rank, and the caller keeps its existing treatment — never a silently
    mis-shaped container (§6: evidence over plausibility):

    * a MIXED ac-value-list (``[1, 2, (j, j=1,3)]``): a generator is not an
      element, so the brace form does not compile;
    * a CONSTRUCTOR at a rank above one, or one whose written content
      disagrees with *rank*: ``arr`` has no NESTED braced-list constructor, so
      ``arr<T,2> a = {{1,2},{3,4}}`` binds the 1-D one and comes out with
      extents ``{1,2}`` rather than ``{2,2}`` (measured), which would hand the
      callee a shape other than the one written.  Reading a nested constructor
      into an ``arr`` needs a ``fill`` spelling first.
    """
    from src.hir.nodes import (HirArrayConstructor as _HAC,
                               HirImpliedDo as _HID)
    from src.type_mapping import arr_type_name
    _is_ido = isinstance(ea, _HID)
    if isinstance(ea, _HAC):
        _written = _array_value_declared_rank(ea)
        if rank > 1 or (_written is not None and _written != rank):
            return None
        elems = list(ea.elements or [])
        if len(elems) == 1 and isinstance(elems[0], _HID):
            _is_ido = True
        elif any(isinstance(e, _HID) for e in elems):
            return None
    if isinstance(value_expr, CppVariableRef):
        # The lowered expression ALREADY names a container — an array-valued
        # call's hidden result temporary is one (``_lower_array_ret_call``
        # returns the ``arr`` it declared).  Fortran's temporary is then that
        # object itself, not a second copy of it, so the container is used
        # where it stands.  Declaring another would copy the whole array on
        # every call.
        return value_expr
    ctx.char_ret_temp_counter += 1
    _name = f"_f2c_arr_{ctx.char_ret_temp_counter}"
    # ── A CHARACTER element whose width is a RUN-TIME value ──
    # The element type is ``f2c::fstring_dyn`` (``_value_element_type``,
    # type_identity.py: the constructor's length is its first ac-value's, and
    # an assumed-length ac-value's length is a run-time value).  Its C++
    # constructor takes no ``const char*``, so a braced list cannot build the
    # container at all — the elements must be ASSIGNED one by one into an
    # already-shaped container.  ``resize_each`` sets the one width every
    # element of a Fortran CHARACTER array shares (the same call the
    # ALLOCATE path emits for ``CHARACTER(LEN=expr) :: v(:)``), and the width
    # expression is the FIRST ac-value's own length — read from the value
    # rather than re-derived, so no ac-value's type has to be re-resolved
    # here.
    _list = _value_element_list(value_expr)
    if _runtime_width_char(elem_type) and _list is not None:
        from src.cpp_ir.nodes import CppExprStmt as _CppExprStmt
        _elems = _list
        _ref = CppVariableRef(name=_name)
        _emit_lowering_decl(
            _name, CppFundamentalType(arr_type_name(elem_name, rank), 0),
            CppFunctionCall(name=arr_type_name(elem_name, rank),
                            args=[CppLiteral(value=str(len(_elems)))]),
            ctx, extra_stmts)
        # This path emits a SEQUENCE of statements, so it needs somewhere to
        # put them.  The expression form has no statement of its own and hands
        # ``None`` here; the caller that leaves it unset cannot use the
        # element-by-element build, so fall through to the single-declaration
        # form below rather than dropping the statements on the floor.
        if extra_stmts is not None:
            extra_stmts.append(_CppExprStmt(expr_obj=CppMethodCall(
                target=_ref, method="resize_each",
                args=[_char_width_expr(_elems[0], ctx.int_width)])))
            for _i, _e in enumerate(_elems):
                extra_stmts.append(_CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppFortranArrayRef(name=_name,
                                            indices=[CppLiteral(value=str(_i + 1))]),
                    op=" = ", right=_e)))
            return _ref
    _emit_lowering_decl(
        _name,
        CppFundamentalType(arr_type_name(elem_name, rank), 0),
        CppFunctionCall(name=_rn("to_array"), args=[value_expr])
        if _is_ido else value_expr,
        ctx, extra_stmts)
    return CppVariableRef(name=_name)


def _value_element_list(value_expr: CppExpression) -> Optional[list]:
    """The element expressions of an array-value CONSTRUCTOR, or ``None``.

    The lowering spells a constructor as the container it constructs
    (``f2c::array<T,1>({...})`` — a ``CppTemplateInstantiation``), and the
    braced ac-value list is that node's single constructor argument.  A
    container built from anything else (a name, a call's result temporary) is
    not this shape and is left to its own path.
    """
    _node: Optional[CppExpression] = value_expr
    if isinstance(_node, CppTemplateInstantiation):
        _args = list(_node.ctor_args or [])
        # A constructor carries exactly one argument — the braced ac-value
        # list.  Any other arity is not this shape.
        _node = _args[0] if len(_args) == 1 else None
    if isinstance(_node, CppInitializerList):
        return list(_node.elements or [])
    return None


def _runtime_width_char(elem_type: Optional[Any]) -> bool:
    """Whether *elem_type* is a CHARACTER whose width is a run-time value.

    The owning dynamic-width string (``fstring_dyn``) — not the ALLOCATABLE
    descriptor spelling of it, which is a scalar ABI object and never an
    element (``abi.types.type_to_string``).
    """
    from src.cpp_ir.cpp_types import CppStringType as _CS
    return (isinstance(elem_type, _CS) and elem_type.deferred
            and not elem_type.allocatable)


def _char_width_expr(elem: CppExpression, int_width: int) -> CppExpression:
    """The LEN of one CHARACTER value, as a C++ expression.

    A literal states its own length; anything else reads it from the value
    through the LEN intrinsic's runtime entry (``intrinsics.runtime_name`` —
    the one authority for that mapping), which is the accessor every
    CHARACTER representation in the runtime answers: a view's hidden ABI
    length, an owning string's ``size()``.
    """
    if isinstance(elem, CppLiteral) and isinstance(elem.value, str) \
            and (elem.lit_type or "").upper() in ("CHARACTER", "STRING"):
        return CppLiteral(value=str(len(elem.value)))
    return CppFunctionCall(name=_rn("LEN", int_width=int_width),
                           args=[elem], is_intrinsic=True)


def _array_value_descriptor(ea: Any, value_expr: CppExpression,
                            dummy_type: Optional[CppType],
                            ctx: Optional[LowerContext],
                            extra_stmts: Optional[list]
                            ) -> Optional[Tuple[CppExpression,
                                                Optional[CppExpression]]]:
    """``(&descriptor, hidden_char_len)`` for an ASSUMED-SHAPE dummy bound to
    an array VALUE, or ``None`` when this build cannot spell it.

    An array-valued actual — a constructor / implied-DO / array expression —
    has no storage of its own, so Fortran associates it with an array dummy
    through a TEMPORARY (F2018 15.5.5.2).  That temporary is exactly what
    ``f2c::arr`` already is: the constructor's own element list is its
    ``initializer_list`` constructor (``_lower_array_constructor``),
    ``f2c::to_array`` walks an implied-DO into one, and every other array
    expression already lowers to one — so materializing the value needs no new
    representation, only the descriptor every other array actual is passed
    through.  The shape is read off the DUMMY's declared type, the same source
    the named-variable path reads its ranks and lower bounds from, so the two
    cannot disagree; each extent is then read back off the temporary itself
    (``.extent(d)``), so no shape is invented.

    ``None`` unless the dummy's element type and rank are both known and the
    value is a spelling ``_array_value_materializer`` can build (which is
    where that decision lives, so this function does not answer it twice).
    ``None`` leaves the caller's existing wrapping in place rather than
    inventing a layout.

    The hidden CHARACTER ELEMENT LENGTH is returned beside the descriptor,
    ``None`` for a non-CHARACTER dummy (whose ABI has no such slot).  It is
    computed from the MATERIALIZED temporary, never from the actual as
    written: the temporary's element type is the one this function chose, and
    the written actual may have no runtime object at all (a constructor's
    brace list, an array-valued call) for the length to be read off.
    """
    from src.type_mapping import fortran_descriptor_type_name
    from src.abi.call_lowering import (descriptor_arg_parts,
                                       descriptor_char_elem_len as _char_elem_len)
    from src.abi.types import type_to_string as _tts
    if not (isinstance(dummy_type, _CAT) and dummy_type.is_assumed_shape
            and dummy_type.extents and dummy_type.element_type is not None):
        return None
    rank = len(dummy_type.extents)
    if ctx is None:
        return None
    # The element type the TEMPORARY is built of.  A CHARACTER dummy is
    # characterized by an ELEMENT LENGTH the callee's own declaration does not
    # record — an assumed-length ``character(len=*) :: v(:)`` records the
    # zero-length marker ``fstring<0>`` — so materializing through the dummy's
    # element type would build a zero-span container (measured: ``LEN(v(1))``
    # printed 0 where gfortran prints 3).  The actual's own resolved type is
    # what says how wide its elements are (the same authority Fortran's
    # argument association uses, F2018 15.5.2.4), and it is present for every
    # spelling that reached here — including an array-valued call, whose
    # reference type is the array result's (expr_type_resolution).
    _actual_t = getattr(ea, 'cpp_type', None)
    _elem_type = (getattr(_actual_t, 'element_type', None)
                  if isinstance(_actual_t, _CAT) else None)
    if _elem_type is None:
        _elem_type = dummy_type.element_type
    elem_name = _tts(_elem_type)
    # Materialize FIRST: the container's declaration must precede this
    # statement's.  ``None`` means the value has no container spelling of this
    # rank (a mixed ac-value-list, or a constructor above rank one) — the
    # caller's existing treatment applies, and nothing is declared for it.
    _val = _array_value_materializer(ea, elem_name, rank, value_expr, ctx,
                                     extra_stmts, elem_type=_elem_type)
    if _val is None:
        return None
    # The descriptor's element type and the buffer it is built over come from
    # ONE rule (``descriptor_arg_parts``) — the same one the named-variable
    # paths use: a CHARACTER array's runtime element length lives in the
    # hidden ABI slot, so its descriptor's element type is the zero-length
    # marker and its flat buffer is the element array.
    #
    # An element that OWNS a dynamic string is the one shape whose array is
    # not already a flat character buffer: ``fstring_dyn`` is a std::string
    # apiece, so ``char_array_elems`` would reinterpret pointers as text.  The
    # ABI wants the copy-in temporary Fortran itself associates such an actual
    # with (F2018 15.5.5.2), so that temporary is declared here and the
    # descriptor is built over ITS characters — one element-length-marker
    # descriptor either way, the difference being only which buffer carries
    # the characters.
    from src.cpp_ir.cpp_types import CppStringType as _CStrT
    _data: CppExpression
    if (isinstance(_elem_type, _CStrT) and _elem_type.deferred
            and isinstance(dummy_type, _CAT)
            and getattr(dummy_type, 'element_type', None) is not None
            and isinstance(dummy_type.element_type, _CStrT)):
        from src.type_mapping import fstring_type_name, fstring_dyn_type_name
        from src.abi.names import char_array_elems_fn_name, \
            char_array_flat_fn_name
        ctx.char_ret_temp_counter += 1
        _flat = f"_f2c_charflat_{ctx.char_ret_temp_counter}"
        _flat_ref = CppVariableRef(name=_flat)
        _emit_lowering_decl(
            _flat, CppFundamentalType(fstring_dyn_type_name(), 0),
            CppFunctionCall(name=char_array_flat_fn_name(), args=[_val]),
            ctx, extra_stmts)
        _desc_elem = fstring_type_name(0)
        # The flat buffer's characters ARE its element array, the identity
        # ``char_array_elems`` names — the same helper every CHARACTER array
        # actual crosses through (an owning dynamic string answers its
        # ``data()``, which is the buffer).
        _data = CppFunctionCall(name=char_array_elems_fn_name(),
                                args=[_flat_ref])
    else:
        _desc_elem, _data = descriptor_arg_parts(dummy_type, _val)
    desc_name = fortran_descriptor_type_name(_desc_elem, rank)
    # Each extent is read back off the TEMPORARY (``.extent(d)``), and only
    # the element count is fixed by this call, so a rank-2 actual reaches a
    # rank-2 dummy with the temporary's own shape.
    #
    # The DUMMY's declared lower bounds, exactly as the named-variable paths
    # pass them (``_hp_dims.lower_bounds or ["1"] * _rank``): the callee
    # indexes its dummy as ``data[offset + Σ(idx − lb)·stride]``, so a
    # descriptor carrying the TEMPORARY's 1-based bounds would shift every
    # element of a ``v(0:)`` dummy.
    _lbs = dummy_type.lower_bounds or ["1"] * rank
    _lb_str = ", ".join(f"static_cast<ptrdiff_t>({lb})" for lb in _lbs)
    ctx.char_ret_temp_counter += 1
    _dname = f"_f2c_desc_{ctx.char_ret_temp_counter}"
    _rendered = _val.render(lambda t: _tts(t))
    _dims = ", ".join(
        f"static_cast<ptrdiff_t>({_rendered}.extent({di}))"
        for di in range(rank))
    # The hidden element length.  Its CLASSIFICATION is read off the actual
    # (``ea``) — the declared type says whether a length slot exists at all
    # and whether it is a literal — while the EXPRESSION it evaluates is the
    # MATERIALIZED temporary (``_val``), never the actual as written: a
    # constructor's brace list is not an array object a runtime helper could
    # take.
    _vlen = _char_elem_len(dummy_type, ea, _val)
    # A CHARACTER element's stride is that same length, and the descriptor
    # must carry it: the element-type marker says only "CHARACTER", so the
    # three-argument factory records ``sizeof(fstring<0>)`` — one byte —
    # while the callee addresses every element through the descriptor's
    # recorded span.  gfortran's own caller does the same thing
    # (-fdump-tree-original: ``parm.7.span = 7; show (&parm.7, &n, 7)``), and
    # the ONE value both the span and the hidden ABI slot want is the length
    # computed just above, so there is no second reading of it here.
    _desc_args = [_data,
                  CppLiteral(value="{" + _dims + "}"),
                  CppLiteral(value="{" + _lb_str + "}")]
    if _vlen is not None:
        _desc_args.append(_vlen)
    _emit_lowering_decl(
        _dname, CppFundamentalType(desc_name, 0),
        CppFunctionCall(
            name=desc_name + "::from_contiguous",
            args=_desc_args),
        ctx, extra_stmts)
    return CppAddrOf(inner=CppVariableRef(name=_dname)), _vlen


def _collect_assumed_shape_dims(a: Any, i: int,
                                _get_callee_param: Callable[[int], Optional[Any]],
                                args_with_len: list,
                                ctx: Optional[LowerContext] = None) -> None:
    """Append the descriptor argument for an assumed-shape callee dummy.

    The unified assumed-shape ABI: the slot is a pointer to
    ``f2c::fortran_array<T,N>*``.  Inline-construct the descriptor from the
    actual's contiguous data + extents (``from_contiguous``); the temporary
    lives until the end of the full call expression, exactly the call's
    lifetime.  A USE-imported deferred-shape module array actual is itself a
    descriptor → forward its address (zero-copy).
    """
    _cp_dims = _get_callee_param(i)
    if (_cp_dims is not None
            and isinstance(_cp_dims.cpp_type, _CAT)
            and _cp_dims.cpp_type.is_assumed_shape
            and hasattr(a, 'name')):
        from src.type_mapping import fortran_descriptor_type_name
        from src.abi.call_lowering import descriptor_arg_parts
        _an = a.name.lower()
        # The body-side identifier of the actual — the symbol table's
        # ``cpp_name`` column, which is what the ABI deref block binds it
        # under.  The Fortran name is not that identifier: a dummy whose name
        # collides with a C++ keyword (``default`` -> ``default_``) or with a
        # Fortran intrinsic (``size`` -> ``size_``) is renamed at the ABI
        # boundary, and the buffer AND the extents below must both spell the
        # renamed one — one source for the name, so they cannot disagree.
        _an_ref = cpp_name_of(ctx.global_symbols, _an) if ctx is not None else _an
        _rank = len(_cp_dims.cpp_type.extents)
        # An actual that is ALREADY the native descriptor (a module
        # deferred-shape array, or this unit's own assumed-shape non-CHARACTER
        # dummy) is forwarded by address — zero copy; see
        # ``abi_descriptor_actual_ref``.
        _desc_ref = (abi_descriptor_actual_ref(_an, ctx)
                     if ctx is not None else None)
        if _desc_ref is not None:
            args_with_len.append(CppAddrOf(inner=_desc_ref))
            return
        # Expression context: the descriptor temporary cannot be an inline
        # prvalue (&prvalue is illegal C++), so register a named temporary
        # with the pending-prelude mechanism — the enclosing body lowerer
        # flushes it as a declaration just before the calling statement.
        # The call argument is then &temp.
        _dims = ", ".join(
            f"static_cast<ptrdiff_t>({_an_ref}.extent({di}))"
            for di in range(_rank))
        # Dummy's declared lower bounds (arr(0:) → lbound 0): the callee's
        # index math is data[offset + Σ(idx−lb)·stride], so the descriptor
        # carries the DUMMY's bounds — same rule as the statement path.
        _lbs = _cp_dims.cpp_type.lower_bounds or ["1"] * _rank
        _lb_str = ", ".join(
            f"static_cast<ptrdiff_t>({lb})" for lb in _lbs)
        # The descriptor's element type and the buffer it is built over come
        # from ONE rule (descriptor_arg_parts) — a CHARACTER array's runtime
        # element length lives in the hidden ABI slot, so its descriptor's
        # element type is the zero-length marker and its flat buffer is the
        # element array.
        _elem_name, _data = descriptor_arg_parts(
            _cp_dims.cpp_type, CppVariableRef(name=_an_ref))
        _desc_type = CppFundamentalType(
            fortran_descriptor_type_name(_elem_name, _rank), 0)
        # The descriptor temporary is registered on the lowering context's
        # pending-prelude list, so a context must be present here — the branch
        # above took the (ctx-less) zero-copy path only when one was supplied
        # and the actual already is a descriptor.
        assert ctx is not None
        ctx.char_ret_temp_counter += 1
        _tname = f"_f2c_desc_{ctx.char_ret_temp_counter}"
        ctx.pending_char_ret.append((
            _tname, _desc_type, None,
            CppFunctionCall(
                name=fortran_descriptor_type_name(_elem_name, _rank)
                + "::from_contiguous",
                args=[_data,
                      CppLiteral(value="{" + _dims + "}"),
                      CppLiteral(value="{" + _lb_str + "}")])))
        args_with_len.append(CppAddrOf(
            inner=CppVariableRef(name=_tname)))


def _collect_hidden_char_len(ea: Any, abi: Any, char_len: int,
                             is_char_callee: bool, callee_info: Any,
                             gs: ScopedSymbolTable, ctx: LowerContext,
                             hidden_len_args: list,
                             arg_expr: Any = None) -> None:
    """Collect hidden CHARACTER length argument for one call arg.

    The ABI class comes from ``HirCallArg.arg_abi`` (CallABIClassifierPass
    — single authority), not from re-deriving character-ness here.  For an
    unknown callee (no in-conversion definition, e.g. an EXTERNAL library
    routine) a ``char_star`` actual still carries a hidden CHARACTER length
    slot: max_call_arg_counts (src/hir/call_counts) reserves one in the fallback
    declaration, so the call site must pass it too — the same rule
    call_hir._callee_param_is_char applies.  ``char_len > 0`` (a misaligned
    CHARACTER actual whose position's dummy is not CHARACTER) also forces
    the slot: the CALL SITE's obligation is fixed by the ACTUAL's own
    type, not by the callee dummy (gap_misaligned_char_actuals).
    """
    from src.abi.calling import hidden_len_safe_name
    # Hidden CHARACTER length parameter (collected, appended at end).
    from src.hir.call_args import callee_decl_is_fallback
    # The length expression a call-valued actual contributes to EVERY arm
    # below — the result buffer's own width (``_is_char_call_actual`` names
    # the authority; ``arg_expr`` is that buffer temp).  ``None`` leaves the
    # arm's historical answer (a declared width, a symbol's ``.size()``, a
    # zero literal) in place.
    call_actual_len = _char_call_actual_len(ea, ctx, arg_expr)
    if callee_decl_is_fallback(callee_info) and abi == "char_star":
        # The callee's declaration is the all-void* fallback (unknown callee,
        # or a NATIVE module procedure — see callee_decl_is_fallback), so the
        # length must be void*-cast, matching call_hir's unknown-callee
        # handling.
        if char_len > 0:
            hidden_len_args.append(CppReinterpretCast(
                target_type="void*", inner=CppLiteral(value=str(char_len))))
        elif call_actual_len is not None:
            hidden_len_args.append(CppReinterpretCast(
                target_type="void*", inner=call_actual_len))
        elif hasattr(ea, 'name'):
            a_sym = gs.get(ea.name.lower())
            if a_sym and isinstance(a_sym.cpp_type, CppStringType):
                hidden_len_args.append(CppReinterpretCast(
                    target_type="void*",
                    inner=CppFunctionCall(
                        name=f"{ea.name.lower()}.size", args=[])))
            else:
                hidden_len_args.append(CppReinterpretCast(
                    target_type="void*", inner=CppLiteral(value="0")))
        else:
            hidden_len_args.append(CppReinterpretCast(
                target_type="void*", inner=CppLiteral(value="0")))
    elif is_char_callee or char_len > 0:
        if char_len > 0:
            # ``char_len`` is the classifier's authority (HirCallArg.char_len
            # — the callee's declared length or the actual's length, incl.
            # CHARACTER array elements): same value call_hir passes for a
            # CALL statement, so expression-form calls cannot diverge from
            # statement-form calls on the same actual.  For a call-valued
            # actual this is the DUMMY's declared width only, which is exactly
            # what a fixed-length dummy binds (the classifier answers 0 for
            # the actual's own width — see ``_get_char_len``).
            hidden_len_args.append(CppLiteral(value=str(char_len)))
        elif call_actual_len is not None:
            hidden_len_args.append(call_actual_len)
        elif hasattr(ea, 'name'):
            a_sym = gs.get(ea.name.lower())
            _st = getattr(a_sym, 'cpp_type', None) if a_sym else None
            from src.cpp_ir.cpp_types import CppArrayType as _CppArrT4
            _is_char_arr_actual = (
                _st is not None and isinstance(_st, _CppArrT4)
                and isinstance(_st.element_type, CppStringType))
            if _is_char_arr_actual:
                # Whole CHARACTER array actual (hidden element length):
                # the element type carries the per-element length.
                assert isinstance(_st, _CppArrT4)  # narrowed by the predicate
                _st = _st.element_type
            if a_sym and isinstance(_st, CppStringType):
                cpp_len = getattr(_st, 'length', 0)
                if isinstance(cpp_len, int) and cpp_len > 0:
                    hidden_len_args.append(CppLiteral(value=str(cpp_len)))
                elif _is_unit_param(ea.name.lower(), ctx):
                    # The per-call resolved-length local the callee's deref
                    # block declares is keyed on the actual's C++-safe name
                    # (hidden_len_param_name + ``_safe`` — single
                    # authority).  A raw ``ea.name.lower()`` here would
                    # reference ``_f2c_len_<raw>_safe`` while the deref
                    # local is ``_f2c_len_<safe>_safe`` whenever the dummy
                    # name needs C++ escaping (``access`` → ``access_``).
                    # Fall back to safe_ident (mirroring the deref side's
                    # _safe_param_name) when the symbol carries no cpp_name.
                    _safe_actual = (a_sym.cpp_name if a_sym.cpp_name
                                    else _safe_ident(ea.name.lower()))
                    if _st.deferred:
                        # A DEFERRED-length dummy (``character(len=:),
                        # allocatable``) declares no width, and its own deref
                        # block binds the object as the ``f2c::fortran_char``
                        # DESCRIPTOR rather than an ``fstring_view`` — so the
                        # ``_f2c_len_<name>_safe`` local this branch would
                        # name is never declared in that block, and the
                        # expression-form call site referenced a name that
                        # does not exist (measured on json_value_module's
                        # ``add_to_path``: '_f2c_len_path_safe' was not
                        # declared in this scope).  A descriptor carries its
                        # own LEN(), which IS the resolved length the callee's
                        # hidden slot expects — the same value the direct
                        # caller passes (``p.len()``) and the same accessor
                        # the ``descriptor`` arm above reads.  The local
                        # exists only where the deref block declares it, i.e.
                        # for the ASSUMED-length (``fstring_view``) shapes.
                        hidden_len_args.append(CppMethodCall(
                            target=arg_expr, method="size", args=[]))
                    else:
                        hidden_len_args.append(CppVariableRef(
                            name=hidden_len_safe_name(_safe_actual)))
                elif _is_char_arr_actual:
                    # A WHOLE CHARACTER ARRAY whose element length is not a
                    # compile-time fact and is not this unit's own dummy: the
                    # ARRAY itself knows it.  ``char_array_elem_len`` reads it
                    # off the array's own binding — its descriptor's recorded
                    # element size for a deferred-length element, its hidden
                    # ABI length for an assumed-length one — which is where
                    # the fact lives and why no zero is acceptable here.  A
                    # zero would be read by the callee as a zero-width
                    # element: correct bytes, wrong answer, no diagnostic.
                    from src.abi.names import char_array_elem_len_fn_name
                    hidden_len_args.append(CppFunctionCall(
                        name=char_array_elem_len_fn_name(),
                        args=[arg_expr]))
                else:
                    # A CHARACTER actual whose width is a RUNTIME fact and
                    # whose object is not this unit's dummy (an assumed-length
                    # result variable's view, a local ``fstring_dyn``, ...):
                    # the object itself knows its length, and the callee binds
                    # its assumed-length dummy from this slot — a literal 0
                    # made it a zero-width string out of correct bytes
                    # (measured: the function's own result read back as empty).
                    # ``.size()`` is the answer the STATEMENT form of the same
                    # call already passes for the same actual
                    # (``abi/call_lowering._wrap_char_star``), so the two call
                    # forms cannot disagree on the slot's value.
                    hidden_len_args.append(CppMethodCall(
                        target=arg_expr, method="size", args=[]))
        elif isinstance(arg_expr, (CppVariableRef, CppMemberAccess)):
            # A DATA-REF CHARACTER actual — a derived-type component
            # (``h%name``, json-fortran's ``p%name``) — has no symbol to ask
            # either: the node carries ``target``/``member``, not ``name``,
            # so every branch above that reads a symbol is skipped and the
            # slot fell through to the literal 0 below.  The OBJECT knows its
            # own length, exactly as in the arm above, and it is the same
            # answer the STATEMENT form of the same call already passes for
            # the same actual (``abi/call_lowering._wrap_char_star`` — which
            # copies the component into a temporary first and passes its
            # ``.size()``): ``p.name`` and ``name`` being the same one
            # character made ``name_strings_equal`` compare a 1-character
            # view against a 0-character one and answer FALSE, so
            # ``json_get_child_by_name`` reported every child "was not found"
            # (measured: jf_test_20's ``json%get(p,'x',element)``).
            hidden_len_args.append(CppMethodCall(
                target=arg_expr, method="size", args=[]))
        else:
            hidden_len_args.append(CppLiteral(value="0"))


def _is_char_call_actual(ea: Any, ctx: LowerContext) -> bool:
    """True when *ea* is a call whose result is a CHARACTER*(*) value.

    Such an actual's value is the result BUFFER this call site materialized
    (``_lower_char_ret_call``), so neither its width nor its length slot may
    be read off a symbol: ``ea.name`` spells the CALLEE for a call node.

    The fact that decides it is the callee's ASSUMED-LENGTH return
    (``ctx.assumed_char_returns``, CharLenPass) — the same authority
    ``call_abi_classifier._get_char_len`` reads for the same question.  Three
    look-alikes are excluded by it:

    * an INTRINSIC call (``TRIM(c)`` and friends) — its lowering produces a
      self-contained runtime expression (an ``std::string`` for ``TRIM``), not
      a registered result buffer, so there is no buffer temp to name.  Its
      width is NOT left unanswered by that: the intrinsic family has its own
      authority over the same question (``_is_char_intrinsic_value``), and
      both consumers below ask it;
    * an ARRAY ELEMENT (Fortran ``name(expr)``, modeled as the same call node)
      — it names no procedure at all;
    * a callee whose result length is a CONSTANT, where the semantic type
      already states the width and there is no runtime buffer to ask.
    """
    from src.hir.nodes import HirFunctionCall as _HFC
    return (isinstance(ea, _HFC)
            and not getattr(ea, 'is_intrinsic', False)
            and resolve_rename((ea.name or '').lower(), ctx)
            in (ctx.assumed_char_returns or set()))


def _is_char_intrinsic_value(ea: Any,
                             ctx: Optional["LowerContext"] = None) -> bool:
    """True when *ea* is a call whose result is a CHARACTER VALUE the runtime
    computes as a self-contained expression of its arguments.

    ``intrinsics.CHARACTER_RESULT_INTRINSICS`` is the authority, and an
    entry's VALUE picks the family (its own docstring states the split):

    * an INTEGER entry is a LEN the standard fixes as a COMPILE-TIME constant
      (``CHAR``/``ACHAR`` → 1).  The call's ``cpp_type`` already states that
      width, its lowering is a scalar ``static_cast<char>`` with no
      ``.size()`` to ask — so it is not this family;
    * a ``None`` entry is a LEN the standard states as an EXPRESSION over the
      arguments (``TRIM`` → ``LEN_TRIM(STRING)``, ``ADJUSTL``/``ADJUSTR`` →
      ``LEN(STRING)``, ``REPEAT`` → ``NCOPIES*LEN(STRING)``), so the length
      exists only in the VALUE the call returns (``f2c::trim`` → a
      ``std::string``; ``f2c::adjustl``/``f2c::adjstr`` → ``fstring<N>`` for
      the owning fixed-length receiver the runtime was first written for, and
      a ``std::string`` for its ``fstring_view``/``fstring_dyn``/
      ``fortran_char`` overloads, which preserve the receiver's LEN and so
      cannot return a window).  Every one of those runtime results answers
      ``.size()``, which is exactly the inquiry the consumers below make.

    The ``0`` such a call's ``cpp_type`` carries is the "not statically
    known" answer the table records, and it is why a consumer must ask the
    VALUE here: reading the type instead hands a callee a zero-width view of
    correct bytes (measured: a trimmed 5-character actual arrived at length
    0), and hands the result buffer a width of 0.

    The arguments must themselves be repeatable (``_hir_is_repeatable``).
    Both consumers read the value AFTER the argument list already evaluated
    it once, and an intrinsic's purity is a property of the intrinsic alone —
    re-emitting ``f2c::trim(f(c))`` would run the USER call *f* twice, which
    is the double side effect the whole refusal exists to prevent.  ``ctx``
    carries the one thing that makes a USER call repeatable after all (see
    ``_hir_is_repeatable``); without it only the intrinsic/name/literal forms
    qualify.
    """
    from src.hir.nodes import HirFunctionCall as _HFC
    from src.intrinsics import CHARACTER_RESULT_INTRINSICS as _CRI
    if not (isinstance(ea, _HFC) and getattr(ea, 'is_intrinsic', False)):
        return False
    _name = (ea.name or "").upper()
    if _name not in _CRI or _CRI[_name] is not None:
        return False
    return all(_hir_is_repeatable(getattr(a, 'expr', a), ctx)
               for a in (ea.args or []))


def _is_char_concat_actual(ea: Any) -> bool:
    """True when *ea* is a CHARACTER concatenation (Fortran ``//``).

    A concatenation's length is the SUM of its operands' lengths (F2018
    7.4.4.2), so it is a RUNTIME fact whenever either operand is — yet the
    semantic type the classifier reads (``expr_type_resolution``: a ``//``
    yields ``CppStringType(length=0)``, deferred) states no width, and an
    actual that is neither a call nor a named object then fell through to a
    literal ``0`` in every hidden-length arm.  The lowered concat expression
    is a string object that knows its own length, which is the same answer
    the arms read off any other runtime-length actual.
    """
    from src.hir.nodes import HirBinaryOp as _HBO
    return isinstance(ea, _HBO) and ea.op == "//"


def _char_call_actual_len(ea: Any, ctx: LowerContext,
                          arg_expr: Any) -> Optional[CppMethodCall]:
    """The hidden-length expression a call-valued CHARACTER actual passes.

    It is the VALUE's own width, and each of the two authorities that can
    produce such a value answers it the same way:

    * a USER callee returning CHARACTER*(*) — ``arg_expr`` IS the result
      buffer (the ``_f2c_retbuf_*`` temp ``_lower_char_ret_call``
      materialized for this very actual);
    * a CHARACTER-valued INTRINSIC (``_is_char_intrinsic_value``) —
      ``arg_expr`` is the self-contained runtime expression (``f2c::trim(c)``
      → a ``std::string``), whose own ``.size()`` is the length the standard
      states as an expression over the arguments.

    The single definition of the rule, because ``_collect_hidden_char_len``'s
    every ABI arm needs the same answer for this same actual, and reading it
    off ``ea.name`` instead would spell the CALLEE (a function) where a value
    is meant.

    ``None`` — leaving the arm's own answer in place — unless *ea* really is
    such a call AND *arg_expr* is a real expression: a failed lowering leaves
    a bare literal placeholder, and ``("").size()`` is not valid C++ (the
    historical ``0`` path is correct there).
    """
    if isinstance(arg_expr, CppLiteral):
        return None
    if _is_char_concat_actual(ea):
        # Parenthesized: the concat lowers to `A + B`, and `.` binds tighter
        # than `+`, so `A + B.size()` would size the RIGHT OPERAND only.
        return CppMethodCall(target=CppParenExpr(inner=arg_expr),
                             method="size", args=[])
    if not (_is_char_call_actual(ea, ctx)
            or _is_char_intrinsic_value(ea, ctx)):
        return None
    return CppMethodCall(target=arg_expr, method="size", args=[])


def _is_stmt_func_call(name: str, ctx: LowerContext) -> bool:
    """True when *name* is a statement function (unit-local, lambda-called).

    lookup() (not get()): get()'s flat merged fallback would re-scan every
    scope and could resolve a same-named statement-function symbol from an
    UNRELATED unit — exactly the cross-unit pollution this per-unit role
    must prevent.
    """
    _sf_sym = ctx.global_symbols.lookup(name)
    return _sf_sym is not None and getattr(_sf_sym, 'is_stmt_func', False)

def _lower_entry_call(name: str, args_with_len: list,
                      ctx: LowerContext) -> CppExpression:
    """Subroutine ENTRY (returns void) → wrap in comma expression."""
    mod_name = module_proc_owner(name, ctx)
    call = CppF2CAbiCall(name=name, args=args_with_len, mod_name=mod_name)
    return CppCommaExpr(left=call, right=CppLiteral(value="0"))

def _lower_func_ptr_call(name: str, args_with_len: list,
                         ctx: LowerContext) -> CppExpression:
    """Function pointer parameter → call through its void* slot."""
    from src.abi.calling import param_void_ptr_name as _pvn
    from src.abi.mangle import safe_ident as _si
    from src.cpp_ir.nodes import CppParam as _CppParam
    from src.cpp_ir.expressions import CppFunctionPtrCall
    # The parameter's void* slot is named from the ESCAPED identifier: the
    # signature builder (unit_hir) spells the param `safe_ident(name)`, so a
    # dummy whose name collides with a C++ keyword or a C library global gets
    # a trailing '_' there.  Building `_p_{name}` from the raw Fortran name
    # made the call site say `_p_select` where the parameter is
    # `_p_select_` — `select` is a stdlib global name
    # (`logical function SELECT(wr, wi)` in sgees.f/sgeesx.f).
    ptr_name = _pvn(_CppParam(name=_si(name), type=CppFundamentalType("void", 0),
                              is_void_ptr=True))
    # Determine return type from the function's declared type
    sym = ctx.global_symbols.get(name)
    ret_type = default_real_type_name(ctx.real_width)  # F77 implicit REAL
    if sym and sym.cpp_type:
        ret_type = _emit_type_str(sym.cpp_type)
    return CppFunctionPtrCall(
        ptr_name=ptr_name, return_type=ret_type,
        n_args=max(len(args_with_len), 1), call_args=args_with_len)

def _char_ret_result_len_arg(name: str, raw_args: list,
                             ctx: LowerContext) -> Optional[CppExpression]:
    """The hidden result LENGTH argument for a CHARACTER*(*) return call.

    The width of a CHARACTER function's hidden result buffer is a
    specification expression (F2018 7.5.2 / 8.5.8.2) written in the CALLEE's
    scope — ``CHARACTER(LEN(s))``, ``LEN(a)+LEN(b)``, an INTEGER variable
    length.  ``CharLenPass`` publishes it as ``char_return_len_specs``, the
    scalar analogue of ArrayResultPass's ``array_result_dims``, precisely
    because the buffer lives at the CALL SITE: the specifier's names are the
    callee's dummies and each one is bound, by positional association
    (F2018 15.5.2.4), to an ACTUAL of THIS call (``raw_args`` arrives in
    dummy order — the caller resolved keyword association first).

    Each ``LEN(x)`` leaf therefore answers in the caller's scope, in the
    order the standard gives:

    * the COMPILE-TIME width of the bound actual when its semantic type
      (``HirExpr.cpp_type``, ExprTypeResolutionPass) states the operand's OWN
      length — a literal, a ``CHARACTER(3)`` variable, an array element, a
      derived-type member, a call result.  Reading the type rather than the
      symbol table is what answers the element/member cases (the symbol
      describes the whole array).  A SUBSTRING and an array SECTION are
      excluded by name: their type describes the parent they select from, so
      they fall to the runtime branch, which asks the selected object itself
      (``_type_states_its_own_length``);
    * otherwise the bound actual's RUNTIME length — the same ``f2c::len``
      inquiry a body ``LEN(x)`` lowers to.  The width IS well defined at run
      time even when ``x`` is an assumed-length dummy, which is the whole
      point: the runtime's ``f2c::len`` overload set is what knows the length
      of each CHARACTER container; and only a reference-shaped operand is
      lowered a second time, so no actual is evaluated twice.

    ``None`` when the specifier is absent, or mentions a name this call does
    not bind (a module PARAMETER of the callee's own scope, an unrenderable
    expression) — the caller then keeps its historical fallback rather than
    emitting an undeclared reference.
    """
    spec = (ctx.char_return_len_specs or {}).get(name)
    if spec is None:
        return None

    callee_params = (ctx.callee_signatures.get(name) or {}).get("params", [])

    def _bound_actual(dummy: str) -> Optional[Any]:
        """The actual THIS call binds to the callee's dummy *dummy*."""
        for i, hp in enumerate(callee_params):
            if (getattr(hp, 'name', '') or '').lower() != dummy:
                continue
            if i >= len(raw_args):
                return None
            return getattr(raw_args[i], 'expr', raw_args[i])
        return None

    rewritten = _rewrite_len_spec(spec, _bound_actual, ctx)
    if rewritten is None:
        return None
    # Lower the REWRITTEN specifier through the ordinary expression authority,
    # so the arithmetic keeps every semantic the rest of the tree has — the
    # ``**`` → ``f2c::pow`` mapping and the unary-operator table included.
    # Hand-building the C++ arithmetic here would be a second statement of
    # those rules (AGENTS invariant 1).
    return lower_expr(rewritten, ctx)


def _rewrite_len_spec(expr: Optional[HirExpr],
                      bound_actual: Callable[[str], Optional[Any]],
                      ctx: LowerContext,
                      in_progress: Tuple[int, ...] = (),
                      ) -> Optional[HirExpr]:
    """Rewrite a callee-scope length specifier over THIS call's actuals.

    A CHARACTER length specifier (F2018 7.5.2) is an integer expression whose
    only non-constant leaves are the callee's own dummies — ``LEN(<dummy>)``
    inquiries, and (for ``CHARACTER(LEN=n)``) a dummy used as the length
    directly.  The dummies exist only in the callee's scope, so every one is
    replaced by the ACTUAL this call binds to it (positional association,
    F2018 15.5.2.4), which the caller does declare.

    An actual may itself be a call to another CHARACTER-valued function
    (``take(ucase(p))``), whose own width is a specification expression in
    ITS callee's scope — so a ``LEN`` leaf over such an actual recurses into
    that call's specifier, with *in_progress* carrying the stack of functions
    being expanded.  Without the recursion a nested call binds no
    caller-scope length and the outer call kept its undeclared-reference
    fallback (the ``a//b//c`` shape, where the inner ``//`` is itself a call).

    The result is an HIR expression in CALLER terms; the caller lowers it with
    the one expression authority, so the arithmetic (``**``,
    unary minus, ``MAX``/``MIN``) means here exactly what it means anywhere
    else.  ``None`` when a leaf has no binding or is not a form that may be
    evaluated a second time (see ``_hir_is_repeatable``).
    """
    from src.hir.nodes import (HirFunctionCall as _HFC, HirCallArg as _HCA,
                               HirVariable as _HV, HirBinaryOp as _HBO,
                               HirUnaryOp as _HUO, HirLiteral as _HLit)

    if isinstance(expr, _HFC) and (expr.name or "").upper() == "LEN" \
            and len(expr.args) == 1:
        _arg0 = expr.args[0]
        len_operand: Optional[HirExpr] = _arg0.expr if isinstance(_arg0, _HCA) else _arg0
        if not isinstance(len_operand, _HV):
            return None  # LEN of a composite expression is outside the subset
        actual = bound_actual((len_operand.name or "").lower())
        if actual is None:
            return None
        if _is_char_call_actual(actual, ctx):
            # The actual IS a call to another CHARACTER-valued function, so its
            # own width is that call's result specifier, written in ITS
            # callee's scope — expand it against that call's own actuals
            # instead of refusing.  This comes FIRST, before the static-width
            # shortcut: the HIR typer records a call node's ``cpp_type`` as the
            # callee's DECLARED element width (``CHARACTER`` unscoped → length
            # 1) whenever the result's own specifier is not a constant, so
            # reading it here would fold the inquiry to a literal 1 — a
            # silently wrong buffer, where the historical refusal was at least
            # loud.  An actual that is some OTHER call (an array-valued one)
            # still falls through to the ``_hir_is_repeatable`` refusal below.
            nested = _nested_char_result_len(actual, ctx, in_progress)
            if nested is not None:
                return nested
            # No specifier to expand: a DEFERRED result (``character(len=:),
            # allocatable``) states its width nowhere but in the VALUE, and a
            # specifier whose leaves this call cannot render says nothing
            # either.  ``LEN(dummy)`` is the length of the ACTUAL's value in
            # both cases, and the call site materializes exactly that value —
            # so the ordinary runtime inquiry over the actual is the answer.
            # The call is lowered once and memoized (``char_ret_call_memo``),
            # so this repeats no evaluation.  Declining here left the outer
            # call with the undeclared bare ``_f2c_retbuf_<fn>``.
            return _HFC(name="LEN", args=[_HCA(expr=actual)], is_intrinsic=True)
        if _is_char_intrinsic_value(actual, ctx):
            # The actual IS a CHARACTER-valued INTRINSIC (``TRIM(c)`` and
            # friends): its length is the standard's expression over the
            # arguments, evaluated by that call's own runtime helper.  Asking
            # the VALUE keeps the call site statically sized — the same
            # ``f2c::len`` inquiry a body ``LEN(TRIM(c))`` lowers to — instead
            # of falling through to the ``cpp_type`` shortcut below, whose
            # length-0 answer (the table's "not statically known") would leave
            # the buffer at width 0.
            return _HFC(name="LEN", args=[_HCA(expr=actual)], is_intrinsic=True)
        if _type_states_its_own_length(actual):
            # The actual's semantic type states the operand's OWN width here
            # (a whole variable, an array element, a member, a literal), so a
            # literal keeps the call site compact and the buffer a plain
            # ``fstring<N>``.
            _t = getattr(actual, 'cpp_type', None)
            if isinstance(_t, CppStringType):
                _ln = getattr(_t, 'length', 0)
                if isinstance(_ln, int) and _ln > 0:
                    return _HLit(value=_ln, lit_type="INTEGER")
        if not _hir_is_repeatable(actual, ctx):
            # Lowering this actual a second time could run a call the argument
            # list already ran (and register its temporaries twice).  Same
            # refusal, same reason, as the array-result extents'
            # ``_render_bound_actual``.
            return None
        # Runtime width: the inquiry over the ACTUAL answers the selected
        # object's own length, whatever container it is (view, array element,
        # substring, dyn string) — ``f2c::len``'s overload set knows them all.
        return _HFC(name="LEN", args=[_HCA(expr=actual)], is_intrinsic=True)
    if isinstance(expr, _HBO):
        left = _rewrite_len_spec(expr.left, bound_actual, ctx, in_progress)
        right = _rewrite_len_spec(expr.right, bound_actual, ctx, in_progress)
        if left is None or right is None:
            return None
        return _HBO(op=expr.op, left=left, right=right)
    if isinstance(expr, _HUO):
        operand = _rewrite_len_spec(expr.operand, bound_actual, ctx,
                                    in_progress)
        if operand is None:
            return None
        return _HUO(op=expr.op, operand=operand)
    if isinstance(expr, _HLit):
        _lt = (expr.lit_type or "").upper()
        return expr if _lt in ("INTEGER", "REAL", "DOUBLE") else None
    if isinstance(expr, _HV):
        # An INTEGER dummy used AS the length (``CHARACTER(LEN=n)``): replace
        # it with the actual the call binds to it, so the caller's own
        # expression is what the buffer is sized from.
        actual = bound_actual((expr.name or "").lower())
        if actual is None or not _hir_is_repeatable(actual, ctx):
            return None
        return actual
    return None


def _nested_char_result_len(inner: HirFunctionCall, ctx: LowerContext,
                            in_progress: Tuple[int, ...]) -> Optional[HirExpr]:
    """The result width of a CHARACTER-valued call used as an actual.

    The inner call stands in for its own result, whose width its callee
    declares as a specification expression over ITS dummies (``character(len=
    len(a)+len(b))``).  That expression is the same authority
    ``_char_ret_result_len_arg`` renders for a top-level call, so the nesting
    is answered by recursing on it: the inner reference's own argument list is
    the binding, and the rendering stays in CALLER terms because every leaf
    comes from an actual the inner reference wrote.

    This is what lets ``'A' // c // '"'`` — where the inner ``//`` is the
    mixed-kind operator's module procedure — size the outer call's hidden
    result buffer.  Declining here (the historical refusal) left the outer
    call's buffer unsized.

    ``None`` when the inner callee is not a known CHARACTER-valued function,
    states no specifier, or the specifier's own leaves cannot be rendered
    here — the caller then keeps its loud fallback rather than a guessed
    width.  *in_progress* carries the CALL NODES being expanded, by identity:
    the same procedure may legitimately occur at two levels of one statement
    (``a // b // c`` through one mixed-kind operator IS the outer call), so a
    name-keyed guard would refuse the very nesting this exists to answer and
    only a node that expands to itself is a cycle.
    """
    from src.hir.nodes import HirFunctionCall as _HFC
    # The maps are keyed by the DEFINING name, while the reference spells the
    # local one — a callee reached through ``USE, ONLY: alias => name`` is
    # found under neither its own spelling nor the maps' key unless the alias
    # is resolved first.  Every other name lookup on this path (the call
    # dispatcher, ``_call_keyword_arg_exprs``, ``module_proc_owner``) goes
    # through the same resolver.
    inner_name = resolve_rename((inner.name or "").lower(), ctx)
    if id(inner) in in_progress:
        return None
    if inner_name not in (ctx.assumed_char_returns or set()):
        return None
    spec = (ctx.char_return_len_specs or {}).get(inner_name)
    if spec is None:
        return None
    callee_params = (ctx.callee_signatures.get(inner_name) or {}).get("params", [])
    # The INNER reference's own actuals, permuted into DUMMY order exactly as
    # the inner call's own lowering will permute them (``f(i) = x`` binds by
    # NAME, F2018 15.5.2.4).  Reading ``inner.args`` raw would bind the
    # specifier's first dummy to whatever was written first — a wrong width,
    # silently, whenever the reference used keywords.
    inner_args = [
        a.expr if hasattr(a, 'expr') else a
        for a in _call_keyword_arg_exprs(inner, ctx)]

    def _bound_actual(dummy: str) -> Optional[Any]:
        """The actual the INNER call binds to its own dummy *dummy*."""
        for i, hp in enumerate(callee_params):
            if (getattr(hp, 'name', '') or '').lower() != dummy:
                continue
            if i >= len(inner_args):
                return None
            return inner_args[i]
        return None

    return _rewrite_len_spec(spec, _bound_actual, ctx,
                             in_progress + (id(inner),))


def _hir_is_repeatable(expr: Optional[Any],
                       ctx: Optional["LowerContext"] = None) -> bool:
    """True when *expr* may be lowered a second time without harm.

    A length specifier's leaf is lowered a second time at the call site, after
    the argument list already lowered it once.  A USER call is lowered twice
    only when the second lowering emits NOTHING — which is exactly what a
    CHARACTER*(*) result does: its value is a result buffer the call site
    materializes once per call NODE (``LowerContext.char_ret_call_memo``, the
    authority), so re-lowering that node names the same buffer instead of
    running the callee again (see ``_lower_user_call``).  Every OTHER user
    call may be impure and may register temporaries of its own, so it must
    never be lowered twice — the same refusal ``_render_bound_actual`` states
    for the array-result extents.  Everything built out of names and literals
    (element subscripts, substring bounds, member chains, integer arithmetic)
    is pure by construction.

    An INTRINSIC call is repeatable only when it belongs to the CHARACTER
    family whose result width IS a length inquiry over the value it returns —
    ``intrinsics.CHARACTER_RESULT_INTRINSICS``, the same authority
    ``_is_char_intrinsic_value`` reads (铁律 6c: keyed on the Fortran name).
    That family's runtime helpers are pure and cheap (``f2c::trim``/
    ``f2c::len_trim``), so re-emitting one to ask its width is the stated
    price.  Every OTHER intrinsic — ``SIZE``/``MAX``/``SUM`` and friends, whose
    result is a VALUE computed from operands that may themselves be user calls
    — stays refused, because re-emitting it would re-run those operands
    (measured: ``strs(size([bump(1), bump(2)]))`` emitted ``bump`` six times,
    a side effect Fortran evaluates once per call).

    A CHARACTER-returning intrinsic whose own argument holds a user call is
    NOT refused: the argument is repeatable exactly when its own lowering is
    (``f2c::trim(f(c))`` with *f* returning CHARACTER*(*) is answered, since
    ``f``'s value is materialized once; with any other ``f`` it is not).
    """
    from src.hir.nodes import (HirFunctionCall as _HFC, HirVariable as _HV,
                               HirLiteral as _HLit, HirArrayRef as _HAR,
                               HirSubstringRef as _HSR,
                               HirMemberAccess as _HMA,
                               HirBinaryOp as _HBO, HirUnaryOp as _HUO)
    if isinstance(expr, (_HV, _HLit)):
        return True
    if isinstance(expr, (_HBO, _HUO)):
        inner = ((expr.left, expr.right) if isinstance(expr, _HBO)
                 else (expr.operand,))
        return all(_hir_is_repeatable(x, ctx) for x in inner)
    if isinstance(expr, _HMA):
        return _hir_is_repeatable(expr.target, ctx)
    if isinstance(expr, _HAR):
        return all(not isinstance(i, list) and _hir_is_repeatable(i, ctx)
                   for i in expr.indices)
    if isinstance(expr, _HSR):
        bounds = [x for x in (expr.start, expr.end, expr.step) if x is not None]
        base = expr.target
        return (all(_hir_is_repeatable(x, ctx) for x in bounds)
                and (base is None or _hir_is_repeatable(base, ctx))
                and all(not isinstance(i, list) and _hir_is_repeatable(i, ctx)
                        for i in expr.indices))
    if isinstance(expr, _HFC):
        # The one authority for "a CHARACTER-valued intrinsic whose width is
        # an expression over the call's value": `_is_char_intrinsic_value`
        # owns the predicate, and this arm delegates to it so the purity
        # question and the width question can never drift apart.
        if _is_char_intrinsic_value(expr, ctx):
            return True
        # A CHARACTER*(*) USER call: the fact that decides it is the same one
        # ``_is_char_call_actual`` reads (the callee's assumed-length return,
        # CharLenPass), and it is what makes re-lowering the node emit
        # nothing — the result buffer is memoized per node by the call site.
        return (ctx is not None
                and resolve_rename((expr.name or "").lower(), ctx)
                in (ctx.assumed_char_returns or set()))
    return True


def _type_states_its_own_length(actual: Any) -> bool:
    """True when *actual*'s semantic type states ITS OWN CHARACTER length.

    ``HirExpr.cpp_type`` is the type of the EXPRESSION, so it is the answer
    for every form whose type IS the operand's: a variable, an array element
    (typed as the ELEMENT), a derived-type member, a literal, a call result —
    a USE-imported module array's element reaches HIR as a call, and its type
    is the element's, so it answers here too.

    Two forms are documented exceptions, and their type describes the PARENT:
    a substring (``s(1:2)`` on ``CHARACTER(5)`` is typed 5) and an array
    SECTION (``_array_element_type`` types an ``HirArrayRef`` as its element
    whatever the subscripts).  Fortran states those lengths separately —
    ``LEN(s(lo:hi)) = hi - lo + 1`` — so they must take the runtime
    ``f2c::len`` path, which asks the selected object for its own length.
    """
    from src.hir.nodes import HirSubstringRef as _HSR, HirArrayRef as _HAR
    if isinstance(actual, _HSR):
        return False
    if isinstance(actual, _HAR):
        return not any(isinstance(i, list) for i in actual.indices)
    return True


def _char_ret_temp_name(name: str, ctx: LowerContext) -> str:
    """Unique per-unit temporary buffer name for a CHARACTER*(*) return call."""
    n = ctx.char_ret_temp_counter
    ctx.char_ret_temp_counter = n + 1
    return f"_f2c_retbuf_{name}_{n}"


def is_retbuf_name(name: str) -> bool:
    """True for a CHARACTER-return temporary buffer (``_f2c_retbuf_*``).

    The spelling is owned here (this module generates it).  Consumers
    (stmt_hir) call this helper instead of prefix-matching the name
    (铁律 6d) so the naming convention has a single authority.
    """
    return name.startswith("_f2c_retbuf_")


def _char_ret_prelude(
        pending: List[Tuple[str, CppType, Optional[CppExpression],
                           Optional[CppExpression]]]) -> List[CppStatement]:
    """Build ``[temp_decl, call_stmt, ...]`` for pending hidden-ret calls.

    Each entry is ``(temp_name, temp_type, call_expr)`` — an array-valued
    return may also carry an initializer as a 4th element
    ``(temp_name, temp_type, call_expr, init_expr)`` so the temporary buffer
    is constructed with its shape.  A ``call_expr`` of None emits only the
    declaration (used for assumed-shape descriptor temporaries: the
    descriptor is constructed by the initializer and consumed by the
    enclosing call expression via ``&temp``).
    """
    from src.cpp_ir.nodes import CppVarDecl, CppExprStmt, CppStatement
    stmts: List[CppStatement] = []
    for pending_item in pending:
        temp_name, temp_type, call_expr = pending_item[0], pending_item[1], pending_item[2]
        init_expr = pending_item[3] if len(pending_item) > 3 else None
        stmts.append(CppVarDecl(name=temp_name, type=temp_type,
                                init_expr=init_expr))
        if call_expr is not None:
            stmts.append(CppExprStmt(expr_obj=call_expr))
    return stmts


def _literal_int_value(e: Optional[CppExpression]) -> Optional[int]:
    """The integer value of a lowered integer literal, else None."""
    if isinstance(e, CppLiteral) and (e.lit_type or "INTEGER") == "INTEGER":
        try:
            return int(e.value)
        except (TypeError, ValueError):
            return None
    return None


def _char_return_kind(ctx: LowerContext, name: str) -> int:
    """The CHARACTER KIND of *name*'s result, from the callee's signature.

    The hidden result buffer this call site materializes must carry the same
    KIND type parameter as the function's result — the type is a property of
    the specification (F2018 7.4.4.2), and the buffer is that object.  The
    signature's own ``return_type`` is the authority; ``None``/absent leaves
    the default kind.
    """
    sig = ctx.callee_signatures.get(name) or {}
    ret = sig.get("return_type")
    if isinstance(ret, CppStringType):
        return getattr(ret, 'char_kind', 0) or 0
    return 0


def _lower_char_ret_call(name: str, args_with_len: list,
                         ret_target_name: Optional[str],
                         ctx: LowerContext,
                         result_len: Optional[CppExpression] = None,
                         char_kind: int = 0
                         ) -> Optional[CppExpression]:
    """Prepend the hidden result buffer + length for a CHARACTER*(*) return.

    gfortran ABI places the hidden result buffer + length FIRST, before the
    visible arguments (``f_(char* retbuf, size_t retlen, <args>...)``).  With
    an assignment target the caller passes its own buffer; in an expression
    context a function-scoped temporary buffer is registered (and returned as
    the expression value), with the call statement flushed by the enclosing
    body lowerer.

    ``result_len`` is the buffer's width as a C++ expression the CALLER can
    emit — a literal when the result length is a compile-time fact, or the
    bound actual's runtime length when the result declaration inherits it from
    an assumed-length dummy (``_char_ret_result_len_arg``).  A result length
    is never ABSENT: ``CharLenResolutionPass`` leaves the declaration
    assumed-length exactly when its specifier is not a constant, and that
    specifier is what the caller evaluates.  Only a specifier this call cannot
    bind (see there) leaves ``result_len`` None, which keeps the historical
    fallback — and that fallback emits a reference to an undeclared
    ``_f2c_retbuf_<fn>``, so it stays a build failure rather than a silently
    wrong width (the char-len invariant).
    """
    from src.cpp_ir.expressions import CppStaticCast as _CppStaticCast
    if is_deferred_char_return(name, ctx):
        # A DEFERRED-length result (``character(len=:), allocatable``) is the
        # caller's own ``f2c::fortran_char`` DESCRIPTOR: the callee's hidden
        # result slot is bound as that object by address (the same binder an
        # assumed-length CHARACTER dummy of the same shape goes through — see
        # ``unit_hir.hidden_ret_params``), and the slot beside it carries the
        # object's LEN(), which the callee's own hidden result length declares.
        #
        # The object handing over the descriptor is the ASSIGNMENT TARGET when
        # it already IS one — ``ret_target_name`` is the reference authority's
        # spelling of it (``stmt_hir._lower_func_ret_call``) — and a temporary
        # otherwise.  Whether the target is a descriptor is the TARGET's own
        # resolved type (the same authority the call site's object half reads
        # for an actual): a plain ``CHARACTER(n)`` or assumed-length target is
        # not one, and passing it to ``descriptor_object`` does not compile.
        # For such a target the callee writes a temporary and the assignment
        # copies the VALUE into it, which is what Fortran's intrinsic
        # assignment says.
        _tgt_sym = (ctx.global_symbols.get(ret_target_name)
                    if ret_target_name else None)
        _target_is_desc = (
            ret_target_name is not None
            and is_scalar_descriptor_type(getattr(_tgt_sym, 'cpp_type', None)))
        from src.abi.names import descriptor_object_fn_name as _dobj
        if _target_is_desc:
            assert ret_target_name is not None  # narrowed by the predicate
            _obj_name = ret_target_name
        else:
            _obj_name = _char_ret_temp_name(name, ctx)
        args_with_len[0:0] = [
            CppFunctionCall(
                name=_dobj(), args=[CppVariableRef(name=_obj_name)]),
            _CppStaticCast(
                inner=CppFunctionCall(
                    name=f"{_obj_name}.size", args=[]),
                target_type=f2c_len_type_name()),
        ]
        if _target_is_desc:
            return None
        # The call itself is registered with the temporary so the enclosing
        # body lowerer emits declaration-then-call before the statement this
        # expression belongs to (``_char_ret_prelude``) — the same handoff
        # the assumed-length arm below uses, and the reason a descriptor
        # temporary in a WRITE list or a nested expression is still filled.
        ctx.pending_char_ret.append((
            _obj_name,
            CppStringType(length=0, deferred=True, allocatable=True,
                          char_kind=char_kind),
            CppF2CAbiCall(name=name, args=args_with_len,
                          mod_name=module_proc_owner(name, ctx)),
            None))
        return CppVariableRef(name=_obj_name)
    if ret_target_name:
        ret_args = [
            CppDataRef(inner=CppVariableRef(name=ret_target_name)),
            _CppStaticCast(
                inner=CppFunctionCall(
                    name=f"{ret_target_name}.capacity", args=[]),
                target_type=f2c_len_type_name()),
        ]
        args_with_len[0:0] = ret_args
        return None
    if result_len is None:
        # The result width is not answerable from this call's own actuals —
        # keep the historical fallback.  A silently wrong width-1 type is
        # forbidden by the char-len invariant.
        args_with_len[0:0] = [
            CppVariableRef(name=f"_f2c_retbuf_{name}"),
            CppLiteral(value="0"),
        ]
        return None
    # Expression context without LHS: materialize a function-scoped temporary
    # buffer, sized to the SAME length the hidden slot carries, and return its
    # reference as the expression value.  The body lowerer emits the
    # declaration + call statement immediately before the enclosing statement.
    #
    # The buffer's TYPE follows the length it must carry: a compile-time
    # length is the ``fstring<N>`` every other statically-sized CHARACTER
    # object in the tree uses; a run-time length needs an object that can be
    # TOLD its width once per call, which is the declaration lowerer's own
    # runtime-length string (``f2c::retbuf`` → ``fstring_dyn``).
    temp_name = _char_ret_temp_name(name, ctx)
    _const_len = _literal_int_value(result_len)
    if _const_len is not None and _const_len > 0:
        temp_type: CppType = CppStringType(length=_const_len,
                                           char_kind=char_kind)
        temp_init: Optional[CppExpression] = None
    else:
        temp_type = CppStringType(length=0, deferred=True,
                                  char_kind=char_kind)
        temp_init = CppFunctionCall(
            name=f2c_retbuf_name(), args=[result_len])
    ret_args = [
        CppDataRef(inner=CppVariableRef(name=temp_name)),
        _CppStaticCast(
            inner=CppFunctionCall(name=f"{temp_name}.capacity", args=[]),
            target_type=f2c_len_type_name()),
    ]
    args_with_len[0:0] = ret_args
    mod_name = module_proc_owner(name, ctx)
    ctx.pending_char_ret.append(
        (temp_name, temp_type,
         CppF2CAbiCall(name=name, args=args_with_len, mod_name=mod_name),
         temp_init))
    return CppVariableRef(name=temp_name)


def _array_ret_temp_name(name: str, ctx: LowerContext) -> str:
    """Unique per-unit temporary buffer name for an array-valued return call."""
    n = ctx.char_ret_temp_counter
    ctx.char_ret_temp_counter = n + 1
    return f"_f2c_retbuf_{name}_{n}"


def _array_result_slot_expr(buf_expr: CppExpression,
                            extents_shape: _CAT,
                            lbound_shape: _CAT) -> CppExpression:
    """Build the hidden result slot expression for an array-valued return.

    gfortran passes the result through a hidden FIRST descriptor argument
    (ifort: address of the data pointer), so the call site carries the slot
    as its first actual:
        ``f_(f2c::result_slot<f2c_r8, 2>(t, {1, 1}), ...)``

    ``extents_shape`` supplies the buffer (caller-visible values — its
    extents are read from the array itself by the runtime helper);
    ``lbound_shape`` supplies the descriptor lower bounds — always the
    DEFINING side's, because the native callee addresses its result as
    ``(i - desc.lbound) * stride`` per its own declaration.
    """
    from src.abi.types import type_to_string as _emit_type
    _elem = _emit_type(extents_shape.element_type)
    _rank = len(extents_shape.extents)
    # Element type and rank stay explicit: inferring them would need a trait
    # that recognizes array types by name, and every such mechanism in this
    # runtime has failed silently rather than at compile time.
    #
    # The EXTENTS, though, come from the array object itself — it is the
    # thing being handed over, so its shape IS the descriptor's shape, and
    # spelling it again here was a second place that had to stay in step
    # with the array's own declaration.  Only the lower bounds are still
    # passed: they belong to the DEFINING side (the native callee addresses
    # its result as ``(i - desc.lbound) * stride`` per its own declaration),
    # so they may differ from the buffer's own bounds and cannot be read
    # off the array.
    _lbs = [str(e) for e in (lbound_shape.lower_bounds or ["1"] * _rank)]
    # When the DEFINING side's lower bounds are the standard 1-based ones,
    # the runtime overload's default ("the array's own bounds") is the same
    # thing, so the argument is dropped and the call site reads
    # ``result_slot<f2c_r8, 2>(t)``.  Only a genuinely different defining-side
    # bound is passed, because only then does the value differ from what the
    # array itself carries.
    _lb_arg: List[CppExpression] = []
    if any(b != "1" for b in _lbs):
        _lb_arg = [CppLiteral(value="{" + ", ".join(_lbs) + "}")]
    # The template arguments ride the NAME, exactly as the array_result
    # spelling did before — CppFunctionCall has no separate slot for them,
    # and the emitter prints the name verbatim.
    # ``.abi_arg()`` stays on the call site: the helper returns the slot BY
    # VALUE, so the temporary lives until the end of the call expression —
    # ``abi_arg()`` points into it and must not outlive it.
    from src.abi.names import result_slot_name as _rsn
    _arr_ref: CppExpression = buf_expr
    if isinstance(buf_expr, CppDataRef):
        # CppDataRef is ``<array>.data()`` — drop the accessor so the runtime
        # overload can read the shape from the array itself.  ``inner`` is
        # Optional on the node, but a CppDataRef the lowering built always
        # carries its base; ``buf_expr`` is the fallback that keeps the
        # argument list non-empty rather than emitting ``result_slot()``.
        _arr_ref = buf_expr.inner if buf_expr.inner is not None else buf_expr
    return CppMethodCall(
        target=CppFunctionCall(
            name=_rsn(_elem, _rank),
            args=[_arr_ref] + _lb_arg),
        method="abi_arg")


def _array_result_static_shape_check(items: list, what: str,
                                     name: str) -> None:
    """Fail loudly when a descriptor extent/lower bound is not a literal.

    The hidden result descriptor is built in the CALLER's scope, so any
    extent/lower bound from the callee's defining side that is not a plain
    integer (e.g. it names the callee's dummy parameters, ``REAL :: F(N:M)``)
    would render an undeclared identifier in the caller.  An explicit error
    beats an opaque C++ compile failure.
    """
    if not items:
        raise ValueError(
            f"array-valued function '{name}': result shape has no {what} — "
            f"the hidden result descriptor cannot be built")
    for e in items:
        try:
            int(str(e))
        except (ValueError, TypeError):
            raise ValueError(
                f"array-valued function '{name}': result {what} '{e}' is not "
                f"a compile-time constant in the caller's scope — the hidden "
                f"result descriptor cannot be built")


def _callee_dummy_binding(callee_params: Any, raw_args: list,
                          ctx: LowerContext) -> Callable[[str], Optional[str]]:
    """The caller-scope C++ expression each callee dummy is BOUND to, or None.

    Fortran binds a call's actuals to the callee's dummies positionally
    (F2018 15.5.2.4), and that binding is what makes a result extent written
    in terms of a dummy (``dimension(size(v))``, ``dimension(n)``) answerable
    in the CALLER's scope.  Returned as a resolver for
    ``array_layout(name_resolver=...)``, which consults it before the scope's
    own name resolution.

    The resolved expression is the C++ object the callee is bound to — the
    array object itself, or the scalar identifier.  It is NOT the address the
    call forwards: this string is spliced into ``f2c::size<...>(...)`` /
    ``f2c::len<...>(...)``, and those intrinsic overloads take an ARRAY
    OBJECT (``arr``, the ABI descriptor ``fortran_array``, ``fstrs_view``),
    never a bare ``T*``.  Emitting ``(&bind)`` supplied a pointer and matched
    no overload — the same failure in both the caller's and the callee's
    binding forms.

    Resolution is LAZY and PER NAME: ``array_layout`` asks only about the
    names its extents mention, so only those actuals are looked at.  Eagerly
    building the whole map lowered EVERY actual a second time — and an
    array-valued call among them already ran during argument lowering, so
    that call was emitted and EXECUTED twice (measured: a non-pure callee's
    own counter printed 2 where gfortran printed 1).  A name is read from the
    symbol table and a literal from its own value, so the common bindings are
    answered without lowering anything at all.

    ``callee_params`` pairs with ``raw_args`` positionally: the call has
    already been put in DUMMY order by the caller (``_call_keyword_arg_exprs``
    — see ``_lower_user_call``), which is the same association this reads.
    """
    index_of: Dict[str, int] = {}
    for i, hp in enumerate(callee_params):
        _hp_name = getattr(hp, 'name', '') or ''
        if i < len(raw_args) and _hp_name:
            index_of.setdefault(_hp_name.lower(), i)
    cache: Dict[str, Optional[str]] = {}
    declined: Set[str] = set()
    if not index_of:
        def _none(_n: str) -> Optional[str]:
            return None
        _none.declined = declined  # type: ignore[attr-defined]
        return _none

    def resolve(n: str) -> Optional[str]:
        key = n.lower()
        if key not in cache:
            cache[key] = None
            i = index_of.get(key)
            if i is None:
                # Not a callee dummy: a specification expression may also name
                # a PARAMETER or module variable of the CALLEE's own scope, and
                # only an actual binds such a name to the caller.  Rendering it
                # from the caller's scope would guess at a binding, so the
                # name is declined and the caller keeps its E030 refusal —
                # the same answer the defining-side rendering got before this
                # path existed.
                declined.add(key)
                return cache[key]
            a = raw_args[i]
            ea = a.expr if hasattr(a, 'expr') else a
            if ea is not None:
                rend = _render_bound_actual(ea, ctx)
                if rend is not None:
                    cache[key] = rend
                else:
                    # A DUMMY the call binds but this resolver cannot render:
                    # the extent naming it has no caller-scope answer.
                    declined.add(key)
        return cache[key]

    resolve.declined = declined  # type: ignore[attr-defined]
    return resolve


def _render_bound_actual(ea: Any, ctx: LowerContext) -> Optional[str]:
    """Render the actual bound to a callee dummy as a C++ expression string.

    A NAME is read from the symbol table and a LITERAL from its own value —
    neither is lowered at all.  Any OTHER form is answered ``None`` rather
    than lowered: this resolver runs while the call's own arguments are being
    lowered, so lowering an actual here would emit it a SECOND time — an
    array-valued call among them would run the callee twice (measured).  A
    ``None`` makes the shape unrenderable, which leaves the caller's explicit
    E030 refusal in place (``_array_result_static_shape_check``) instead of a
    silently duplicated side effect.
    """
    from src.hir.nodes import HirVariable as _HirVar, HirLiteral as _HirLit
    if isinstance(ea, _HirVar):
        sym = ctx.global_symbols.get(ea.name.lower())
        return sym.cpp_name if (sym is not None and sym.cpp_name) \
            else ea.name.lower()
    if isinstance(ea, _HirLit):
        return _render_for_lvalue(lower_expr(ea, ctx))
    return None


def _render_for_lvalue(e: Optional[CppExpression]) -> Optional[str]:
    """Render a lowered expression as a C++ rvalue suitable for ``&``-taking."""
    if e is None:
        return None
    txt = e.render().strip()
    return txt or None


def _array_ret_result_shape(name: str, raw_args: list, ctx: LowerContext
                            ) -> Tuple[Optional[_CAT], bool]:
    """The result ARRAY type of an array-valued call, as the CALLER can build it.

    Returns ``(shape, caller_rendered)``.

    An array-valued function's result extent is a specification expression
    (F2018 7.5.2 / 8.5.8.2) written in the callee's own scope, so it may name
    the callee's dummy parameters (``dimension(size(v))``).  The hidden result
    temp lives at the CALL SITE, so the shape has to be rendered in the
    caller's scope — against the actuals the same call binds to those dummies.

    ``array_result_shapes`` is the DEFINING side's rendering and stays the
    answer whenever it IS renderable here (a literal extent names nothing);
    the result's declared HIR dims are the authority that lets it be rendered
    again for the caller, through the one shared ``HirDim`` → shape mapping
    (``array_layout``).  ``caller_rendered`` is what tells the caller that
    the extents are CALLER-scope expressions — a valid thing to emit, unlike
    the defining side's, which name the callee's dummies and must still be
    refused when they could not be re-rendered.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _ArrT
    shape = (ctx.array_result_shapes or {}).get(name)
    dims = (ctx.array_result_dims or {}).get(name)
    if shape is None and not dims:
        return None, False
    _elem = shape.element_type if isinstance(shape, _ArrT) else None
    if dims and _elem is not None:
        from src.hir.dim_expr import array_layout as _array_layout
        _resolver = _callee_dummy_binding(
            (ctx.callee_signatures.get(name) or {}).get("params", []),
            raw_args, ctx)
        _ext, _lbs, _asum, _ashp = _array_layout(
            dims, ctx.global_symbols, name_resolver=_resolver)
        # ``declined`` holds only dummies the EXTENT actually asked about (a
        # name is recorded when ``resolve`` is called with it) and that the
        # resolver could not render — for those ``array_layout`` fell back to
        # the scope, which has no such name, leaving the CALLEE's identifier
        # in the extent.  The shape is then not caller-renderable, so the
        # caller keeps its E030 refusal rather than emitting it.
        if (_ext and not _asum and not _ashp
                and not _resolver.declined  # type: ignore[attr-defined]
                and all(str(e).strip() for e in _ext)):
            return _ArrT(element_type=_elem, extents=_ext,
                         lower_bounds=_lbs), True
    return (shape if isinstance(shape, _ArrT) else None), False


def _lower_array_ret_call(name: str, args_with_len: list, raw_args: list,
                          ret_target_name: Optional[str],
                          ctx: LowerContext) -> Optional[CppExpression]:
    """Prepend the hidden result slot for an array-valued function return.

    The hidden slot is the FIRST argument (compiler-specific layout in the
    runtime).  With an assignment target the caller's own buffer is used; in
    an expression context a function-scoped temporary buffer is registered
    (and returned as the expression value), with the call statement flushed
    by the enclosing body lowerer — mirror of ``_lower_char_ret_call``.

    ``raw_args`` is the call's own actual list, in HIR: an extent naming the
    callee's dummies is answerable only through it (see
    ``_array_ret_result_shape``).

    Returns an expression value (temporary buffer ref) in the no-target
    case, None otherwise (void call).
    """
    from src.cpp_ir.cpp_types import CppArrayType as _ArrT
    shape, _caller_rendered = _array_ret_result_shape(name, raw_args, ctx)
    if not isinstance(shape, _ArrT):
        # ArrayResultPass populates array_result_functions and
        # array_result_shapes from the SAME scan, so a name in the former
        # must have a CppArrayType in the latter.  A missing shape means the
        # pass regressed — fail loudly rather than emit a scalar-ABI call
        # that SIGSEGVs against the native array-function ABI.
        raise ValueError(
            f"array-valued function '{name}' has no CppArrayType in "
            f"ctx.array_result_shapes (ArrayResultPass must produce it)")
    if ret_target_name:
        # The caller's own buffer is the result target.  Its declared shape
        # (not the callee's — extents may name the callee's dummy parameters,
        # which do not exist in the caller's scope) is authoritative for the
        # descriptor the caller must hand to the native function.
        lhs_shape = shape
        _lhs_sym = ctx.global_symbols.get(ret_target_name)
        if _lhs_sym is not None and isinstance(_lhs_sym.cpp_type, _ArrT):
            lhs_shape = _lhs_sym.cpp_type
        else:
            # No caller-side array symbol (defensive): the descriptor would
            # fall back to the defining-side extents, which may name the
            # callee's dummies — validate them like the expression path.
            if not _caller_rendered:
                _array_result_static_shape_check(shape.extents, "extent", name)
        # Lower bounds always come from the defining side (the native callee
        # addresses its result as ``(i - desc.lbound) * stride``) — they must
        # be compile-time literals in the caller's scope.
        if not _caller_rendered:
            _array_result_static_shape_check(
                shape.lower_bounds or ["1"] * len(shape.extents),
                "lower bound", name)
        from src.abi.types import type_to_string as _emit_type
        if _emit_type(lhs_shape.element_type) == _emit_type(shape.element_type):
            data_expr = CppDataRef(inner=CppVariableRef(name=ret_target_name))
            args_with_len[0:0] = [_array_result_slot_expr(
                data_expr, lhs_shape, shape)]
            return None
        # Element type mismatch (e.g. REAL(4) LHS = REAL(8) array function):
        # the callee writes its own element width into the buffer, so the
        # LHS buffer would overflow.  Fall through to the temporary-buffer
        # path; the enclosing assignment lowerer copies the temporary into
        # the LHS with Fortran's value-conversion semantics.
    # Expression context: materialize a function-scoped temporary buffer
    # (sized to the result shape) and return its reference as the expression
    # value.  The body lowerer emits the declaration + call immediately
    # before the enclosing statement (pending_char_ret mechanism).
    #
    # A shape that could NOT be re-rendered here is the DEFINING side's, whose
    # extents may name the callee's dummy parameters (``REAL :: F(N)``) — they
    # must be compile-time literals in the caller's scope, and a shape that
    # fails that is rejected explicitly rather than rendered as an undeclared
    # identifier in the generated C++.
    if not _caller_rendered:
        _array_result_static_shape_check(shape.extents, "extent", name)
        _array_result_static_shape_check(
            shape.lower_bounds or ["1"] * len(shape.extents),
            "lower bound", name)
    temp_name = _array_ret_temp_name(name, ctx)
    # ``lower_bounds`` is a list, not Optional: an array type with no
    # explicit lower bounds is 1-based, and CppArrayType stores that as the
    # empty list (its consumers all fall back to "1" per dimension).
    temp_type = _ArrT(
        element_type=shape.element_type,
        extents=list(shape.extents),
        lower_bounds=list(shape.lower_bounds)
        if shape.lower_bounds else [])
    from src.type_mapping import arr_type_name as _atn
    from src.abi.types import type_to_string as _emit_type
    _elem = _emit_type(shape.element_type)
    _rank = len(shape.extents)
    _dims = ', '.join(str(e) for e in shape.extents)
    _lbs = shape.lower_bounds or ["1"] * _rank
    _lb_str = ', '.join(str(e) for e in _lbs)
    temp_init = CppLiteral(
        value=f"{_atn(_elem, _rank)}("
              f"std::array<int, {_rank}>{{{_dims}}}, "
              f"std::array<int, {_rank}>{{{_lb_str}}})")
    data_expr = CppDataRef(inner=CppVariableRef(name=temp_name))
    args_with_len[0:0] = [_array_result_slot_expr(data_expr, shape, shape)]
    mod_name = module_proc_owner(name, ctx)
    ctx.pending_char_ret.append(
        (temp_name, temp_type,
         CppF2CAbiCall(name=name, args=args_with_len, mod_name=mod_name),
         temp_init))
    return CppVariableRef(name=temp_name)

def _lower_bind_c_call(c_name: str, name: str, raw_args: list,
                       ctx: LowerContext) -> CppExpression:
    """Lower a call to a BIND(C) interface procedure.

    The C parameter types come from the interface's own declarations
    (``bind_c_interface_params``).  For each actual:

    * the C type is the declared type, with a trailing '*' for a non-VALUE
      dummy (which crosses the C boundary by ADDRESS, F2018 18.3.1) — so a
      ``type(c_ptr), intent(inout)`` actual is ``&endptr`` (``void**``);
    * the value is adapted: a value already of the C type passes through (a
      CHARACTER value's implicit conversion gives ``const char*``), and a
      non-VALUE scalar takes its address, except a descriptor-like actual
      (``fortran_char``) whose ``.data()`` IS the pointer the C parameter
      wants.

    The call is spelled ``(*reinterpret_cast<ret(*)(argtys)>(c_name))(...)``:
    the cast lets the derived type differ in a way C accepts but C++ does not
    (``void**`` vs the library's ``char**``) without redeclaring the C symbol
    (which the system header already declared).
    """
    params = (ctx.bind_c_interface_params or {}).get(name, [])
    ret_ty = (ctx.bind_c_interface_results or {}).get(name) or "void"
    call_args: List[CppExpression] = []
    arg_types: List[str] = []
    for idx, a in enumerate(raw_args):
        inner = getattr(a, 'expr', a)
        e = lower_expr(inner, ctx)
        if e is None:
            e = CppLiteral(value="0")
        p = params[idx] if idx < len(params) else None
        c_val_type = p[1] if p else "void*"
        is_value = bool(p[2]) if p else False
        if is_value:
            arg_types.append(c_val_type)
            call_args.append(e)
            continue
        arg_types.append(f"{c_val_type}*")
        # Non-VALUE: the C parameter is a POINTER to the declared type.  A
        # CHARACTER descriptor (fortran_char) is itself a buffer wrapper whose
        # .data() is the `char*` the parameter wants; everything else is the
        # object's own address.
        _val_cat = getattr(inner, 'cpp_type', None)
        _is_char_desc = (isinstance(_val_cat, CppStringType)
                         and getattr(_val_cat, 'deferred', False))
        if _is_char_desc:
            call_args.append(CppDataRef(inner=e))
        else:
            # The C parameter is a pointer to the declared type: a type(c_ptr)
            # parameter is void** — the ADDRESS of the pointer object, not the
            # pointer value — and every other non-VALUE dummy takes its
            # object's own address.
            call_args.append(CppAddrOf(inner=e))
    return CppFunctionPtrCall(
        ptr_name=c_name, return_type=ret_ty,
        n_args=len(call_args), call_args=call_args, arg_types=arg_types)


def _lower_user_call(name: str, raw_args: list, ctx: LowerContext,
                     ret_target_name: Optional[str] = None,
                     local_name: str = "",
                     node: Optional[Any] = None) -> CppExpression:
    """Lower a user-defined function/subroutine call with ABI wrapping.

    ``raw_args`` arrive in DUMMY order: the caller resolves the reference's
    keyword association first (``_call_keyword_arg_exprs``), because the C++
    argument list is positional.  A caller that reaches here by another route
    (the assignment-RHS path in ``stmt_hir``) applies the same helper.

    Args:
        name: Function name.
        raw_args: List of HIR argument expressions.
        ctx: Lowering context.
        ret_target_name: For CHARACTER*(*) return functions, the LHS variable
                         name whose buffer+length are passed as hidden args.
        node: The ``HirFunctionCall`` this reference lowers, when the caller
              has it.  It is the identity a CHARACTER*(*) result buffer is
              memoized under (``ctx.char_ret_call_memo``): the callee's result
              length specifier may name the value this very call produces
              (``len(ucs4_str)+len(def_str)`` over actuals that are calls), and
              Fortran evaluates one call once — so the second reference must
              find the buffer the first one materialized, not a second copy.
    """
    # ── BIND(C) interface procedure → bare C symbol ──
    # ``bind_c_symbol`` is the single authority for this ABI decision (an
    # interposed INTERFACE-declared procedure, not a generic — see there).
    c_name = bind_c_symbol(name, ctx)
    if c_name is not None:
        return _lower_bind_c_call(c_name, name, raw_args, ctx)

    # Look up callee signature from pre-computed data (CalleeSignaturePass)
    callee_info = ctx.callee_signatures.get(name, {})
    callee_params = callee_info.get("params", [])

    is_stmt_func = _is_stmt_func_call(name, ctx)
    args_with_len, hidden_len_args = _collect_call_arg_exprs(
        name, raw_args, callee_params, is_stmt_func, callee_info, ctx)
    # The hidden CHARACTER lengths go at the END of the slot list — but that
    # list is only "visible actuals, then lengths" if the visible part is
    # full LENGTH.  An OMITTED trailing OPTIONAL dummy leaves it short, and
    # the length then lands IN that dummy's slot: the callee reads an
    # integer as its void* (g++ "invalid conversion from 'int' to 'void*'")
    # or, when the slot happens to be void* too, silently receives the
    # length as the argument.  test-drive's every
    # ``new_unittest("tag", test)`` omits the trailing OPTIONAL
    # ``should_fail`` and passes a CHARACTER, so it hit this on each of its
    # 100+ registration lines.
    #
    # `call_hir.lower_call` — the STATEMENT form of the same call — already
    # fills the gap through `_pad_call_args`, which pads both parts to the
    # callee's declared/counted maxima (the trailing-length constants in
    # `_hidden_len_args` still need that padding: they are emitted per
    # ACTUAL, while the signature reserves slots per test-drive's own
    # convention).  Same fact, same function — not a second copy of the
    # layout.
    n_visible = len(args_with_len)
    args_with_len.extend(hidden_len_args)
    if callee_info:
        from src.lowering.call_hir import _pad_call_args
        args_with_len = _pad_call_args(
            args_with_len, n_visible, name, ctx,
            callee_info.get("params", []))

    # ── Statement function call ──
    if is_stmt_func:
        return CppFunctionCall(name=_safe_ident(name), args=args_with_len)

    # ── Subroutine ENTRY (returns void) → wrap in comma expression ──
    if _is_subroutine_entry(name, ctx):
        return _lower_entry_call(name, args_with_len, ctx)

    # ── Function pointer parameter ──
    if _is_unit_param(name, ctx):
        return _lower_func_ptr_call(name, args_with_len, ctx)

    # ── Contained function → direct lambda call (no ABI mangling) ──
    _child_ident = contained_ident(name, ctx)
    if _child_ident is not None:
        return CppFunctionCall(name=_child_ident, args=args_with_len)

    # ── CHARACTER*(*) return: add hidden result buffer + length ──
    if name in ctx.assumed_char_returns:
        if node is not None and ret_target_name is None:
            memo = ctx.char_ret_call_memo.get(id(node))
            if memo is not None:
                # This statement already materialized this very call node.
                # Fortran evaluates the reference once, and the callee's
                # result-length specifier may ask for the value a second time
                # (see ``_char_ret_result_len_arg``) — the one buffer serves
                # both, and re-lowering here would run the callee again.
                return CppVariableRef(name=memo)
        temp_ref = _lower_char_ret_call(
            name, args_with_len, ret_target_name, ctx,
            char_kind=_char_return_kind(ctx, name),
            result_len=(None if ret_target_name
                        else _char_ret_result_len_arg(name, raw_args, ctx)))
        if temp_ref is not None:
            if node is not None and ret_target_name is None \
                    and isinstance(temp_ref, CppVariableRef):
                ctx.char_ret_call_memo[id(node)] = temp_ref.name
            return temp_ref

    # ── Array-valued function return: add hidden result slot (FIRST arg) ──
    if name in ctx.array_result_functions:
        _arr_ref = _lower_array_ret_call(
            name, args_with_len, raw_args, ret_target_name, ctx)
        if _arr_ref is not None:
            return _arr_ref

    # ── Normal ABI call ──
    mod_name = module_proc_owner(local_name or name, ctx)
    return CppF2CAbiCall(name=name, args=args_with_len, mod_name=mod_name)


def _lower_struct_constructor(name: str, raw_args: list, ctx: LowerContext,
                              keyword_args: Optional[list] = None
                              ) -> CppExpression:
    """Lower a structure constructor like config(mode=2, ...) to CppInitializerList.

    The actual-to-component binding (keyword reordering, positional fill, the
    declared default for an omitted component) is ``src/hir/struct_ctor`` —
    one authority, shared with the constant-expression fold, so a constructor
    used as a named constant's value orders and fills its components exactly
    like one used as an expression.  Component ORDER and each component's
    declared default come from ``ctx.struct_types``, built from the type
    definitions (``ctx.struct_defs``).
    """
    from src.hir.struct_ctor import ordered_component_values
    from src.abi.mangle import derived_type_name
    member_names = ctx.struct_types.get(derived_type_name(name), [])
    # An element that is already C++ text is the rendered default of a
    # component no actual initialized (the type definition holds it in that
    # form); everything else is an HIR expression to lower.
    elements = [
        CppLiteral(value=e) if isinstance(e, str) else
        (lower_expr(e, ctx) or CppLiteral(value="0"))
        for e in ordered_component_values(raw_args, member_names,
                                          keyword_args or [])
    ]
    return CppInitializerList(elements=elements)


def _is_subroutine_entry(name: str, ctx: LowerContext) -> bool:
    """Check if name is an ENTRY point of a SUBROUTINE (returns void)."""
    return name.lower() in ctx.subroutine_entry_names


# ═══════════════════════════════════════════════════════════════════
# Array constructor, Implied DO, Member access
# ═══════════════════════════════════════════════════════════════════

def _lower_array_constructor(expr: HirArrayConstructor,
                             ctx: LowerContext) -> CppExpression:
    """Convert HirArrayConstructor to a VALUE of the container it denotes.

    ``[1, 2, 3]`` (F2018 R769) denotes an ARRAY — the same object
    ``f2c::arr`` is — so the constructor lowers to that container.  A
    braced-init-list is NOT a C++ expression (it may appear only where the
    surrounding construct supplies the type), and emitting one where a value
    is required produces C++ that cannot compile::

        x(1) = {{1, 2, 3, 4}};                    // operator= has no list form
        res = f2c::sum({3.0f, 17.f});             // no deduction from {...}

    The one spelling that stays a brace list is the one an initializer
    context asks for (``ctx.in_initializer``): there the container's own type
    is written out in the emitted C++ (``f2c::array<f2c_i4, 1> x = {1,2,3};``)
    and the list is exactly what that declaration initializes from.  Which is
    also why this is not a cosmetic choice — the same function serves both,
    and only the CALLER knows which one it is producing.

    A sole implied-DO keeps its existing treatment for the same reason it
    always had one: the generator IS a value (``f2c::ido``), and materialising
    it needs the container's element type, which the generator does not carry.
    """
    from src.hir.nodes import HirImpliedDo
    if len(expr.elements) == 1 and isinstance(expr.elements[0], HirImpliedDo):
        return lower_expr(expr.elements[0], ctx) or CppLiteral(value="0")
    elements = [lower_expr(v, ctx) or CppLiteral(value="0") for v in expr.elements]
    init = CppInitializerList(elements=elements)
    if ctx.in_initializer:
        return init
    return _constructor_container(expr, init, elements) or init


def _constructor_container(expr: HirArrayConstructor,
                           init: CppInitializerList,
                           elements: List[CppExpression],
                           ) -> Optional[CppExpression]:
    """``f2c::array<T, 1>({...})`` — the container an array constructor denotes.

    A functional cast is a real expression (a prvalue), so the result stands
    wherever a value is required — an assignment right-hand side, a call
    argument, a comparison or arithmetic operand — which the element list
    alone cannot.  Rank 1 only: ``f2c::arr`` has no nested braced-list
    constructor, so a rank-2 ac-value-list would bind the 1-D one and come out
    with the OUTER count as its extent — a silently mis-shaped array, which is
    worse than the compile error it would hide.  A constructor whose element
    type the typed-HIR gate could not name likewise keeps the element list
    (today's treatment) rather than inventing a type.

    The element type and rank are read from ``expr.cpp_type`` — the type
    ``ExprTypeResolutionPass`` resolved for this very node — so the container
    named here is the one the constructor's own values have.

    An ac-value that is an ac-IMPLIED-DO (R771) is a GENERATOR, not an
    element, so the list cannot initialize the container — ``{3.0,
    f2c::ido(...), 17.0}`` has no common element type to deduce.  Such a list
    is walked instead by ``f2c::ac_values``, which reads the same pieces
    through the runtime's one scalar-or-generator visitor; the container, its
    element type and the resulting value are identical either way.
    """
    from src.hir.nodes import HirImpliedDo
    from src.cpp_ir.cpp_types import CppArrayType as _CAT
    from src.abi.types import type_to_string as _tts
    ct = expr.cpp_type
    if not isinstance(ct, _CAT) or ct.element_type is None:
        return None
    if len(ct.extents or []) != 1:
        return None
    elem_name = _tts(ct.element_type)
    # An ac-value that is an ac-IMPLIED-DO is a GENERATOR, and one that is an
    # ARRAY expression contributes ALL of its elements (F2018 R769 makes an
    # ac-value an ``expr``; ``[real :: ([1])]`` is a one-element REAL array,
    # not a one-element array OF arrays).  Neither can be an entry in a braced
    # list — one has no common element type to deduce, the other is a
    # container rather than an element — so both lists are walked by
    # ``f2c::ac_values``, whose visitor flattens exactly these two shapes.
    if any(isinstance(getattr(e, 'cpp_type', None), _CAT)
           or isinstance(e, HirImpliedDo)
           for e in (expr.elements or [])):
        return CppTemplateInstantiation(
            template_name=_rn("ac_values"),
            template_args=[elem_name],
            ctor_args=[CppFunctionCall(name="std::make_tuple",
                                       args=elements)])
    from src.type_mapping import ARR_TEMPLATE
    return CppTemplateInstantiation(
        template_name=ARR_TEMPLATE,
        template_args=[elem_name, "1"],
        ctor_args=[init])


def _lower_implied_do(expr: HirImpliedDo,
                      ctx: LowerContext) -> CppExpression:
    """Convert HirImpliedDo to f2c::ido(...)/f2c::ido_ref(...) runtime call.

    Generates::

        f2c::ido(start, end, [&](int i){ return body_expr; })
        f2c::ido(start, end, step, [&](int i){ return body_expr; })
        f2c::ido_ref(start, end, var)            — bare variable, I/O list
        f2c::ido_ref(start, end, step, var)      — bare variable, I/O list

    The runtime helpers (``f2c_implied_do.h``) wrap a callable or variable
    reference with ``for_each()``, which integrates with the ``f2c::write()``
    chain to stream values one by one.

    Bare-variable implied-DO like ``(i, i=2,3)`` uses ``ido_ref`` in an I/O
    LIST, where both reference compilers leave the counter at its terminating
    value.  Outside an I/O list — an array constructor, where the implied-DO
    denotes an array value — the counter is local to the construct and the
    lambda form is used instead, which shadows it with its own parameter.
    """
    body_exprs = []
    _outer_do_vars = list(ctx.implied_do_vars)
    ctx.implied_do_vars.append(_implied_do_var_name(expr, ctx))
    try:
        body_exprs = [lower_expr(e, ctx) for e in expr.body]
    finally:
        ctx.implied_do_vars.pop()
    is_bare_var = _is_implied_do_bare_var(body_exprs, expr)

    start = lower_expr(expr.start, ctx)
    end = lower_expr(expr.end, ctx)
    step = lower_expr(expr.step, ctx) if expr.step else None

    if not (start and end and body_exprs):
        return CppLiteral(value="0")

    # Bare variable in an I/O list → ``ido_ref`` shares the outer variable,
    # which is what both reference compilers do there.  Anywhere else the
    # counter is local to the construct, so the lambda form is used: its
    # parameter carries the variable's own name and therefore shadows it, and
    # the body reads the parameter.  Measured on the same statement written
    # both ways (ifort 2021.4 and gfortran agree on all four):
    #
    #   i = 10; n = 5; n = SUM((/(i,i=1,n)/))   →  n = 15, i = 10
    #   i = 10; write(*,*) (i, i=1,3)           →  i = 4
    if is_bare_var and ctx.in_io_list:
        return _lower_implied_do_ref(expr, start, end, step)

    lam = _implied_do_lambda(body_exprs, expr, ctx, _outer_do_vars)
    ido_args = [start, end]
    if step is not None and not is_one_literal(step):
        ido_args.append(step)
    ido_args.append(lam)

    # f2c::ido is a runtime implied-DO construct (like f2c::pow): mark
    # intrinsic so post-lowering passes (e.g. WRITE func hoist) do not
    # treat it as a user function call and hoist it into a temp variable
    # whose declaration could be crossed by a preceding GOTO.
    return CppFunctionCall(name=_rn("ido"), args=ido_args, is_intrinsic=True)


def _is_implied_do_bare_var(body_exprs: list, expr: Any) -> bool:
    """True when the single body item is the implied-DO loop variable."""
    return (len(body_exprs) == 1 and expr.var
            and isinstance(body_exprs[0], CppVariableRef)
            and body_exprs[0].name == expr.var.lower())


def _lower_implied_do_ref(expr: HirImpliedDo, start: CppExpression,
                          end: CppExpression,
                          step: Optional[CppExpression]) -> CppExpression:
    """Lower a bare-variable implied-DO to ``f2c::ido_ref`` (WRITE only)."""
    ido_args = [start, end]
    if step is not None and not is_one_literal(step):
        ido_args.append(step)
    ido_args.append(CppVariableRef(name=expr.var.lower()))
    # f2c::ido_ref is a runtime implied-DO construct (like f2c::pow): mark
    # intrinsic so post-lowering passes do not treat it as a user call.
    return CppFunctionCall(name=_rn("ido_ref"), args=ido_args,
                           is_intrinsic=True)


def _implied_do_var_type(var_name: str, ctx: LowerContext) -> str:
    """C++ type of an implied-DO loop variable.

    The loop variable is a Fortran INTEGER scalar (explicit or implicit),
    whose C++ type is ``f2c_integer`` — 8 bytes under ``-i8``.  Emitting the
    lambda parameter as a bare ``int`` mismatches that kind, so a body that
    mixes the variable with an ``f2c_integer`` operand in integer arithmetic
    (``4*I``) computes in the wrong width.  Read the type from the symbol
    table — the semantic authority — rather than hard-coding ``int``.
    """
    sym = ctx.global_symbols.get(var_name)
    if sym is None:
        return "int"
    t = sym.cpp_type
    if isinstance(t, CppFundamentalType):
        return t.name
    return "int"


def _implied_do_var_name(expr: Any, ctx: LowerContext) -> str:
    """The C++ spelling of an implied-DO's loop variable.

    The lambda param must be spelled EXACTLY as the body references the loop
    variable.  The body is lowered through ``lower_expr``, which reads the
    symbol's cpp_name; under --fno-automatic ``_disambiguate_file_scope_names``
    renames a loop variable that collides with another at file scope, so the
    raw name no longer matches.  Measured on GP_FORCE_BALANCE_PROC: the loop
    variable `i` was renamed to `i__`, the body rendered `char_pct(i__)`, but
    the param stayed `i` -- so the param shadowed nothing and the body read the
    enclosing `i__`, printing one value six times.
    """
    raw_name = expr.var.lower()
    _lsym = ctx.global_symbols.get(raw_name) if ctx.global_symbols else None
    return (_lsym.cpp_name
            if _lsym is not None and getattr(_lsym, 'cpp_name', None)
            else raw_name)


def _implied_do_lambda(body_exprs: list, expr: Any,
                       ctx: LowerContext,
                       outer_do_vars: Optional[List[str]] = None) -> CppLambdaExpr:
    """Build the f2c::ido lambda for an implied-DO.

    READ must write results back into the original variables, so it captures
    by reference; WRITE/PRINT only reads values and captures by value.
    *outer_do_vars* are the loop variables of the ENCLOSING implied-DOs (see
    ``LowerContext.implied_do_vars``); they are captured by value in every
    context, because this generator outlives the enclosing lambda's frame.
    """
    if len(body_exprs) == 1:
        body_inner = body_exprs[0]
    else:
        args = ", ".join(b.render() for b in body_exprs)
        tuple_fn = "std::forward_as_tuple" if ctx.is_read_context \
            else "std::make_tuple"
        body_inner = CppLiteral(value=f"{tuple_fn}({args})")
    raw_name = expr.var.lower()
    var_type = _implied_do_var_type(raw_name, ctx)
    var_name = _implied_do_var_name(expr, ctx)
    capture = _implied_do_capture(expr.body, ctx, outer_do_vars or [])
    return CppLambdaExpr(
        capture=capture,
        params=[f"{var_type} {var_name}"],
        body=body_inner,
        return_type="decltype(auto)" if ctx.is_read_context else "",
    )


def _implied_do_capture(body_hir: List[HirExpr], ctx: LowerContext,
                        outer_do_vars: Optional[List[str]] = None) -> str:
    """Capture spec for an implied-DO lambda.

    READ must write results back into the original variables, so it captures
    by reference (``&``).  WRITE/PRINT only reads values and uses the
    by-value default ``=``.

    In BOTH contexts an enclosing implied-DO's loop variable must be captured
    by VALUE, because the ``f2c::ido`` value an inner lambda is stored in is
    consumed after the OUTER lambda has returned: a by-reference capture
    dangles (READ of a nested implied-DO used to crash with
    stack-use-after-return and read nothing).  The WRITE side's by-value
    DEFAULT (``=``) already does that, so only the READ side — which must
    capture by reference to write results back — names the outer loop
    variables explicitly.  A cross-file module explicit-shape array is an
    exception on the WRITE side: it lowers to a bare C array
    (``extern T F2C_ABI_MODULE(mod, name)[]``) bound to a local reference
    alias (``bind_module_aliases``), and C++ forbids capturing an array by
    value — so every such array referenced in the body is captured by
    reference explicitly (``[=, &name]``); the by-value default still
    protects the outer loop variables.
    """
    if ctx.is_read_context:
        outer = list(outer_do_vars or [])
        if not outer:
            return "&"
        return "&, " + ", ".join(outer)
    names = _collect_bare_c_array_names(body_hir, ctx)
    if not names:
        return "="
    return "=, " + ", ".join(f"&{_safe_ident(n)}" for n in sorted(names))


def _collect_bare_c_array_names(hir_exprs: List[HirExpr], ctx: LowerContext
                                ) -> Set[str]:
    """Names of cross-file module explicit-shape arrays referenced in *exprs*.

    Such arrays are the only lambda-captured values whose C++ form is a bare
    C array (flat column-major ``extern T F2C_ABI_MODULE(...)[]`` aliased by
    a local reference), which cannot be captured by value.  Returns the alias
    name each reference resolves to after ``bind_module_aliases`` so the
    collected names are directly usable as explicit ``&name`` capture
    entries.  Uses the ``external_module_use`` lookup authority
    (``external_module_var_info``) plus the bare-vs-descriptor decision
    recorded by ModuleUsePass (``is_bare_array_view``); never re-derives them
    from C++ text.

    The alias name is the using unit's local spelling (USE-rename aware) —
    exactly the name ``bind_module_aliases`` binds the alias to — EXCEPT in
    a CONTAINS child whose own USE re-imports a ``(module, orig)`` the host
    already imports (host association): that import is bound only in the
    host scope (see ``_bind_module_aliases``), so the reference resolves to
    the HOST's local spelling and the capture must use it, not the child's
    (gap_host_child_shared_use_var).
    """
    from dataclasses import fields, is_dataclass
    from src.hir.nodes import (HirVariable, HirArrayRef,
                               HirSubstringRef, HirFunctionCall)
    names: Set[str] = set()
    ext_use = ctx.external_module_use or {}
    child_imports = ext_use.get((ctx.file_id, ctx.unit_name), {}) or {}
    parent_imports = (ext_use.get((ctx.file_id, ctx.parent_unit_name), {}) or {}) \
        if ctx.parent_unit_name else {}

    def _capture_name(name: str) -> Optional[str]:
        """Alias name a bare-C-array reference resolves to after binding."""
        if not name:
            return None
        info = external_module_var_info(
            name, ctx.external_module_use, ctx.file_id, ctx.unit_name,
            ctx.parent_unit_name, ctx.global_symbols)
        if info is None or not is_bare_array_view(info.get("cpp_type")):
            return None
        lname = (name or "").lower()
        child_info = child_imports.get(lname)
        if child_info is not None and ctx.parent_unit_name:
            _c_orig = child_info.get("name") or lname
            _c_mod = child_info.get("module")
            if _c_mod:
                for _h_local, _h_info in parent_imports.items():
                    if _h_info is None:
                        continue
                    if (_h_info.get("module") == _c_mod
                            and (_h_info.get("name") or _h_local) == _c_orig):
                        return _safe_ident(_h_local)
        return _safe_ident(lname)

    def _walk(val: Any) -> None:
        if val is None:
            return
        if isinstance(val, (HirVariable, HirArrayRef,
                            HirSubstringRef, HirFunctionCall)):
            cn = _capture_name(val.name)
            if cn is not None:
                names.add(cn)
        if is_dataclass(val):
            for f in fields(val):
                _walk(getattr(val, f.name))
        elif isinstance(val, list):
            for item in val:
                _walk(item)

    for b in hir_exprs:
        _walk(b)
    return names


def _symbol_struct_name(ctx: LowerContext, name: str) -> Optional[str]:
    """Struct name a symbol (possibly an array of the derived type) refers to."""
    sym = ctx.global_symbols.get(name)
    t = getattr(sym, 'cpp_type', None) if sym else None
    t = _descriptor_element_type(t)
    if isinstance(t, _CAT):
        t = t.element_type
    return t.name if isinstance(t, CppNamedType) else None


def _resolve_struct_name(ctx: LowerContext, expr: Any) -> Optional[str]:
    """Resolve the struct name a member-access TARGET expression refers to,
    following the member chain: ``o%items(2)%flags`` — the struct holding
    ``flags`` is the one ``o%items(2)`` yields, i.e. ``inner`` for
    ``type(inner) :: items(4)`` inside ``outer``."""
    from src.hir.nodes import (HirVariable, HirArrayRef,
                               HirMemberAccess)
    if isinstance(expr, HirVariable):
        return _symbol_struct_name(ctx, expr.name)
    if isinstance(expr, HirArrayRef):
        return _symbol_struct_name(ctx, expr.name)
    if isinstance(expr, HirMemberAccess):
        sname = _resolve_struct_name(ctx, expr.target)
        if sname is None:
            return None
        info = (ctx.struct_members or {}).get(sname, {}).get(expr.member)
        if info is None:
            return None
        t = _descriptor_element_type(info[0])  # member CppType
        if isinstance(t, _CAT):
            t = t.element_type
        return t.name if isinstance(t, CppNamedType) else None
    return None


def _member_array_info(ctx: LowerContext, target_expr: Any,
                       member: str) -> Optional[Tuple[str, Optional[list]]]:
    """Return ``(elem_cpp_type_str, extents)`` for a struct array member
    ``<target_expr>%member``, or None when the member is not a known array
    member of the resolved struct.

    Derived-type array members split into two C++ forms: fixed-size members
    are plain C arrays (``T member[N]`` — ``extents`` non-empty) and
    ALLOCATABLE members are the runtime owning array ``f2c::arr<T, N>``
    (``extents`` empty).  Subscript/slice lowering must know which form a
    member has (0-based ``[]`` vs 1-based ``()``) — see
    _lower_member_access / _lower_substring_ref / _lower_substring_assign.
    """
    sname = _resolve_struct_name(ctx, target_expr)
    if sname is None:
        return None
    info = (ctx.struct_members or {}).get(sname, {}).get(member)
    if info is None:
        return None
    mtype, extents = info
    elem = mtype
    if isinstance(mtype, _CAT):
        elem = mtype.element_type
    from src.abi.types import type_to_string as _tts
    return _tts(elem), list(extents) if extents else []


def _member_is_scalar_string(ctx: LowerContext, target_expr: Any,
                             member: str) -> bool:
    """True when ``<target_expr>%member`` is a CHARACTER SCALAR member.

    A ``(lo:hi)`` range on such a member is a Fortran SUBSTRING
    (``o%c(1:8) = 'x'`` → ``o.c.write_substr(1, 8, "x")``), not an array
    section.  Array members — fixed-size (``T m[N]``) or ALLOCATABLE
    (``f2c::arr<T>``) — are ``CppArrayType`` and stay on the slice paths,
    even when their element type is a string.  ``ctx.struct_members`` is
    the authority (built from ``struct_defs`` by LowerToCppIRPass); this
    mirrors _member_array_info's resolution of the target struct.
    """
    sname = _resolve_struct_name(ctx, target_expr)
    if sname is None:
        return False
    info = (ctx.struct_members or {}).get(sname, {}).get(member)
    if info is None:
        return False
    mtype = info[0]
    if isinstance(mtype, _CAT):
        return False
    return isinstance(mtype, CppStringType)


def _type_bound_binding(expr: Any, ctx: LowerContext) -> Optional[Any]:
    """The type-bound procedure a member reference designates, or None.

    ``o%name`` where ``name`` is not a member of the declared type's struct
    is a reference to that type's bound procedure of that name (F2018 R446).
    The binding table lives on the struct definition — the same authority
    ``ctx.struct_members`` is read from — so the name is resolved against the
    declared type, never against a name-keyed side table.
    """
    from src.hir.nodes import HirMemberAccess as _HirMA
    if not isinstance(expr, _HirMA) or not expr.member:
        return None
    sname = _resolve_struct_name(ctx, expr.target)
    if sname is None:
        return None
    return (ctx.struct_bindings or {}).get(sname, {}).get(expr.member.lower())


def _bound_call_args(binding: Any, target: str, obj: Any, actuals: List[Any],
                     ctx: LowerContext) -> List[Any]:
    """Actual arguments of a type-bound call, passed-object inserted.

    ``target`` is the bound procedure the call reaches (``bound_target``) and
    the object goes into the dummy the binding's ``PASS(arg-name)`` spec NAMES
    (F2018 R447) — the target's first when the spec is omitted, and no slot at
    all when the binding is NOPASS.  ``hir.call_args.passed_object_dummy`` is
    that authority, the same one the CALL-statement form and the ABI
    classifier read; prepending the object was right only for the omitted
    spec, and for ``PASS(obj_last)`` it put the object in the first written
    actual's dummy and shifted every other actual one slot left.
    """
    from src.hir.call_args import passed_object_dummy
    args = list(actuals)
    params = list(((ctx.callee_signatures or {}).get(target) or {})
                  .get("params") or [])
    pos = passed_object_dummy(binding, params)
    if pos is None:
        return args
    # The synthesized passed-object slot carries its own ABI class — it has no
    # written actual for the classifier to see, so the rule is applied where
    # it is created (shared with the statement form through call_hir).
    from src.lowering.call_hir import passed_object_arg_abi
    from src.hir.nodes import HirCallArg as _HirCallArg
    args.insert(min(pos, len(args)), _HirCallArg(
        expr=obj, arg_abi=passed_object_arg_abi(target, ctx)))
    return args


def _bound_call_expr(binding: Any, expr: Any,
                     ctx: LowerContext) -> Optional[CppExpression]:
    """Lower ``o%name(a, b)`` of a type-bound procedure to a call of the
    procedure the binding names, with ``o`` as its passed-object argument.

    The members of ``HirMemberAccess.indices`` are the actual arguments when
    the member is a binding (the parser records ``o%name(a)`` as a member
    reference with a subscript list, exactly as it records ``o%arr(i)``);
    a range pair can never be an actual argument, so it is dropped rather
    than guessed as one.  The procedure called is the binding's own target,
    or — for a GENERIC binding — the specific the resolution pass selected
    from these same actuals and recorded on the node (``bound_target``).
    """
    from src.hir.nodes import HirExpr as _HirExpr
    # ``Any`` because the list is written by the source as bare expressions
    # and then, once permuted, holds the ``HirCallArg`` wrappers the reorder
    # returns — the same mixed shape the call paths accept throughout.
    actuals: List[Any] = [i for i in (expr.indices or [])
                          if isinstance(i, _HirExpr)]
    target = bound_target(binding, expr)
    # Keyword arguments: ``y = o%gen(dummy=value)`` associates by NAME like
    # any other reference (F2018 R1031/R1033 make the expression and CALL
    # spellings the same reference).  The dummy list the association reads is
    # the callee's WITHOUT the passed-object dummy — that one is not written
    # as an actual, and leaving it in would look like an omitted
    # (non-OPTIONAL) middle dummy and refuse the reorder.  Which dummy that is
    # comes from the binding's own ``PASS(arg-name)`` spec
    # (``hir.call_args``), never from "it is the first one".
    if getattr(expr, 'keyword_args', None):
        from src.hir.call_args import (passed_object_dummy,
                                       without_passed_object)
        params = ((ctx.callee_signatures or {}).get(target) or {}) \
            .get("params", [])
        if params:
            params = without_passed_object(
                params, passed_object_dummy(binding, params))
        actuals = _reorder_call_args(actuals, expr.keyword_args, params, ctx,
                                     target)
    args = _bound_call_args(binding, target, expr.target, actuals, ctx)
    return _lower_user_call(target, args, ctx, node=expr)


def _type_param_inquiry_literal(expr: HirMemberAccess
                                ) -> Optional[CppExpression]:
    """``x%kind`` / ``x%len`` on an INTRINSIC x, as its integer constant.

    F2018 7.5.2.2: for an intrinsic-type object the type parameter inquiries
    ARE the KIND and LEN inquiries, so the value is fixed by the object's
    declared type at translation time — the emitted C++ is the number, never
    a member access (an intrinsic object has no members to reach).  The
    TYPE is what decides (``ExprTypeResolutionPass._type_param_inquiry``
    reads the same two facts), so this only reads the answer back off the
    resolved expression and renders it: a member access that is NOT one of
    these two inquiries on an intrinsic object still lowers as a member.

    ``None`` for anything that is not such an inquiry, so the caller falls
    through to the ordinary member-access path.
    """
    if expr.cpp_type is None:
        return None
    member = (expr.member or "").lower()
    if member not in ("kind", "len"):
        return None
    target_type = getattr(expr.target, 'cpp_type', None)
    if target_type is None:
        return None
    from src.hir.owning import descriptor_element_type
    elem = descriptor_element_type(target_type) or target_type
    while isinstance(elem, _CAT) and elem.element_type is not None:
        elem = elem.element_type
    if member == "len":
        if isinstance(elem, CppStringType) and not elem.deferred:
            return CppLiteral(value=str(elem.length))
        return None
    if isinstance(elem, CppStringType):
        return CppLiteral(value=str(elem.char_kind or 1))
    if is_complex_cpp_type(elem):
        from src.intrinsics import _COMPLEX_COMPONENT_WIDTH
        width = _COMPLEX_COMPONENT_WIDTH.get(getattr(elem, 'name', ''))
        if width is None:
            return None
        return CppLiteral(value=str(width))
    if is_integer_cpp_type(elem) or is_float_cpp_type(elem):
        size = getattr(elem, 'size', 0)
        return CppLiteral(value=str(size)) if size else None
    return None


def _lower_member_access(expr: HirMemberAccess,
                         ctx: LowerContext) -> Optional[CppExpression]:
    """Convert HirMemberAccess to CppMemberAccess, or None on failure."""
    _inquiry = _type_param_inquiry_literal(expr)
    if _inquiry is not None:
        return _inquiry
    # A type-bound procedure reference ``o%name(...)`` is a CALL of the bound
    # procedure with the object as its passed-object argument — not a member
    # access at all (the name is not a struct field).  Resolve it against the
    # declared type's binding table before anything else looks at the member.
    _bound = _type_bound_binding(expr, ctx)
    if _bound is not None and bound_target(_bound, expr):
        return _bound_call_expr(_bound, expr, ctx)
    # The component's C++ FIELD spelling.  A derived type's component is a
    # struct field, and a Fortran component name is not a C++ identifier
    # (F2018 6.3.2 reserves nothing): ``integer :: int`` — 017-toml-f's
    # ``enum_token``, with ``float``/``int``/``bool`` — emitted ``x.int``,
    # which no compiler accepts.  The escape is the SAME ONE mangler that
    # spells every other Fortran name in generated C++ (compiler invariant 4:
    # ``AbiTarget.safe_ident``, reached here as ``_safe_ident``), and the
    # struct DEFINITION escapes its field through the same call
    # (``cpp_ir.emitter._emit_struct_defs``), so the declaration and every use
    # below cannot disagree.  ``expr.member`` itself stays the Fortran name:
    # the type-bound / component-metadata lookups above and beside this
    # function are keyed by it (``ctx.struct_members``,
    # ``ctx.struct_proc_components``, ``HirMemberAccess.member`` is also the
    # NAMELIST designator the runtime is keyed by), so only the emitted
    # identifier is spelled here.
    _cpp_member = _safe_ident(expr.member)
    target = lower_expr(expr.target, ctx)
    if target is None:
        # Failed target lowering: propagate None (callers fall back to a
        # neutral literal) instead of emitting an invalid '/* ? */'
        # identifier (audit finding 10).  The return annotation is Optional
        # for exactly this path — the failure signal is part of the contract.
        return None
    # ── Whole-array PART REFERENCE: ``a%c`` of an array of derived type ──
    # F2018 9.7.2: when the base object of a part reference is an ARRAY and
    # the component is scalar, the reference denotes an ARRAY of the
    # component type, with the base's rank and shape — a walk over the
    # base's elements, not a member of the container.  Emitting ``a.c`` asks
    # C++ for a member of ``f2c::arr<t, 1>``, which has none:
    #
    #   error: 'f2c::array<my_type>' {aka 'struct f2c::arr<my_type, 1>'}
    #          has no member named 'c'
    #
    # ExprTypeResolutionPass records the answer (``part_ref_of_array``) from
    # the target's type and the element struct's own declaration, so this
    # side reads one flag instead of re-deriving the shape — and the emitted
    # view is spelled from type_mapping's runtime-name table, like every
    # other runtime call.  The accessor is a lambda, so the derived type is
    # never named in C++ either.
    if getattr(expr, 'part_ref_of_array', False):
        return CppFunctionCall(
            name=_rn("PART_REF"),
            args=[
                target,
                CppLambdaExpr(
                    capture="&",
                    params=["auto& _e"],
                    body=CppMemberAccess(
                        target=CppLiteral(value="_e"), member=_cpp_member),
                    # ``auto&``, NOT ``decltype(auto)``: for an
                    # UNPARENTHESIZED member access ``decltype`` yields the
                    # member's DECLARED type (C++ [dcl.type.decltype]/4), so
                    # a ``decltype(auto)`` lambda returns the component by
                    # VALUE and the reference's left-hand side would be a
                    # prvalue ("lvalue required as left operand of
                    # assignment").  The returned reference IS the point of
                    # the view: this half of the part reference is a section
                    # of the base object, so the accessor must name the
                    # element itself.
                    return_type="auto&",
                ),
            ],
            # A runtime construct, like f2c::ido: post-lowering passes must
            # not hoist it into a temp whose declaration could be crossed by
            # a preceding GOTO.
            is_intrinsic=True,
        )
    # Member access on array slice: o%items(1:3)%value
    # Emit f2c::ido() to iterate the slice and project the member
    if isinstance(target, CppSubstringRef) and target.is_char_array:
        # render() returns the rendered text only for a non-empty
        # expression; an empty render is the "unspecified bound" marker the
        # runtime ido helper reads as 1/end-of-slice.
        lo = target.lo.render() if target.lo else "1"
        hi = target.hi.render() if target.hi else None
        slice_base = target.safe_name or target.name
        if hi and "." in slice_base:
            body = CppMemberAccess(
                # ``f2c::ido`` yields 1-based ``_i`` (the Fortran index), and
                # the member is a container whose ``operator()`` subtracts its
                # OWN lower bound — so the projection is ``o.items(_i)``, not
                # the 0-based ``o.items[(_i - 1)]`` the raw-C-array member
                # used to need.
                target=CppFortranArrayRef(
                    name=slice_base,
                    indices=[CppLiteral(value="_i", lit_type="INTEGER")],
                ),
                member=_cpp_member,
            )
            lam = CppLambdaExpr(
                capture="&",
                params=["int _i"],
                body=body,
            )
            return CppFunctionCall(
                name=_rn("ido"),
                args=[
                    CppLiteral(value=lo, lit_type="INTEGER"),
                    CppLiteral(value=hi, lit_type="INTEGER"),
                    lam,
                ],
                # f2c::ido is a runtime implied-DO construct (like f2c::pow):
                # mark intrinsic so post-lowering passes (e.g. WRITE func
                # hoist) do not hoist it into a temp variable whose
                # declaration could be crossed by a preceding GOTO.
                is_intrinsic=True,
            )
    # Member array subscript: obj%member(i, j) → obj.member(i, j).
    # The member is itself an array (fixed-size or ALLOCATABLE); its
    # subscripts ride on the member-access chain (HirMemberAccess.indices).
    if expr.indices:
        has_range = any(isinstance(i, (list, tuple)) for i in expr.indices)
        if has_range:
            # Multi-dimensional member slice: obj%member(1:n, 1:m)
            # → obj.member.slice({1, n}, {1, m}) (runtime slice_proxy).
            # A scalar (non-range) subscript is a fixed index, not a slice:
            # the same rank-reducing kind="index" semantic the plain-array
            # section path (_lower_array_slice) uses, so a mixed member
            # section ``o%m(1:n, k)`` yields a rank-1 slice_view — exactly
            # like ``a(1:n, k)`` on a plain array (gap_member_arr_slice_*).
            slices: List[CppSliceRange] = []
            for i in expr.indices:
                if isinstance(i, (list, tuple)):
                    # Rendered bound TEXT (CppSliceRange carries strings): a
                    # bound expression that lowers to nothing — or one whose
                    # render is empty — becomes the "1" marker.
                    _lo = lower_expr(i[0], ctx) if i and i[0] is not None else None
                    _hi = (lower_expr(i[1], ctx)
                           if len(i) > 1 and i[1] is not None else _lo)
                    lo_s = _lo.render() if _lo else "1"
                    hi_s = _hi.render() if _hi else "1"
                    slices.append(CppSliceRange(lo=lo_s, hi=hi_s))
                else:
                    _s = lower_expr(i, ctx)
                    ss = _s.render() if _s else "1"
                    slices.append(CppSliceRange(kind="index", lo=ss))
            # The BASE is spelled with the same access operator the plain
            # member access uses: a section/substring of a component reached
            # through a scalar descriptor is ``e->arr(...)``, and ``.`` there
            # is a compile error against ``f2c::scalar_ptr<T>`` (C++ looks
            # the member up in the object's own type first).  Taking it from
            # the HIR flag keeps this path from diverging from the
            # CppMemberAccess returns below, which is how ``e%arr(1:3)`` came
            # out as ``e.arr({1, 3})`` before.
            _base_op = "->" if expr.via_pointer else "."
            return CppSliceRef(
                name=f"{target.render()}{_base_op}{_cpp_member}", slices=slices)
        # A subscript that lowers to nothing cannot be emitted; the
        # member-access chain then keeps only the subscripts it rendered.
        idxs: List[CppExpression] = [
            _i for _i in (lower_expr(i, ctx) for i in expr.indices)
            if _i is not None]
        if len(idxs) == len(expr.indices):
            # Every struct member is a container with a 1-based
            # ``operator()`` (``type_mapping.derived_type_member_to_cpp_member``
            # emits ``farrs`` / ``arr`` / the descriptor mirror), so the
            # member access takes the Fortran subscripts directly.  The
            # 0-based ``a[i-1][j-1]`` branch that used to be here described a
            # raw C-array member, which no longer exists.
            return CppMemberAccess(target=target, member=_cpp_member,
                                   indices=idxs,
                                   via_pointer=expr.via_pointer)
    return CppMemberAccess(target=target, member=_cpp_member,
                           via_pointer=expr.via_pointer)


# ═══════════════════════════════════════════════════════════════════
# Convenience: render expression to string (for callers that need it)
# ═══════════════════════════════════════════════════════════════════

def expr_to_str(expr: Optional[HirExpr],
                ctx: LowerContext) -> Optional[str]:
    """Lower an expression and render it to a C++ string.

    Convenience wrapper for callers that still need string output.
    Prefer using ``lower_expr()`` directly and calling ``.render()``
    at the point of emission.
    """
    e = lower_expr(expr, ctx)
    return e.render() if e is not None else None


def lower_as_initializer(expr: Optional[HirExpr],
                         ctx: LowerContext) -> Optional[CppExpression]:
    """Lower *expr* as an INITIALIZER — the C++ construct that consumes it
    writes the target type out itself, so a braced-init-list is the correct
    spelling and no container has to be materialised.

    ``ctx.in_initializer`` is set for the duration of the lowering so the
    decision is taken at the site that KNOWS whether the C++ context supplies
    the type — the only place it is knowable — rather than guessed inside the
    constructor's own lowering (``_lower_array_constructor``).
    """
    saved = ctx.in_initializer
    ctx.in_initializer = True
    try:
        return lower_expr(expr, ctx)
    finally:
        ctx.in_initializer = saved


def expr_to_init_str(expr: Optional[HirExpr],
                     ctx: LowerContext) -> Optional[str]:
    """``expr_to_str`` for an expression rendered into ``T name = <here>;``."""
    e = lower_as_initializer(expr, ctx)
    return e.render() if e is not None else None
