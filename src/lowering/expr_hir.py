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
    CppInitializerList, CppAggregateInit, CppParenExpr, CppDataRef,
    CppAddrOf, CppDeref, CppPtrAdd,
    CppReinterpretCast, CppFortranArrayRef, CppFunctionPtrCall,
    CppStaticCast,
    CppCommaExpr, CppLambdaExpr, CppPtrDeref, CppMethodCall,
    CppTemplateInstantiation, is_one_literal,
    OP_CALL, FLAT,
)
from src.cpp_ir.nodes import CppStatement  # type-checking only (annotation)
from src.cpp_ir.cpp_types import (
    CppStringType, CppFundamentalType, CppType, CppArrayType as _CAT,
    CppTemplateType, CppNamedType, KIND_PTR_ARRAY, KIND_CLASS_DESC,
    is_void_cpp_type,
    is_integer_cpp_type, is_numeric_fundamental_cpp_type,
    is_scalar_descriptor_type, is_ptr_array_descriptor_type,
    is_fortran_character_cpp_type,
    is_complex_cpp_type, is_float_cpp_type, is_logical_cpp_type,
)
from src.abi.mangle import safe_ident as _safe_ident
from src.abi.call_lowering import pack_descriptor_slice as _pack_descriptor_slice
from src.intrinsics import runtime_name as _rn, \
    intrinsic_module_constant_ref, ELEMENTAL_ARRAY_IMPLIED_DO, \
    ELEMENTAL_INTRINSICS, FORTRAN_INTRINSIC_TO_C, \
    OPERAND_AS_WRITTEN_INTRINSICS, OPERAND_IDENTITY_INTRINSICS, \
    KEYWORD_DUMMY_ORDER, \
    TAGGED_INTRINSIC_ARGS, \
    OPERAND_KIND_INTRINSICS, widest_integer_operand_width
from src.type_mapping import (hollerith_type_name, hollerith_chars,
                              f2c_len_type_name, int_type_name,
                              split_literal_kind_suffix,
                              module_array_is_farrs)
from src.abi.names import (int_cast_type_name, real_cast_type_name,
                           complex_ctor_name, default_int_type_name,
                           default_real_type_name, F2C_REAL_CTOR,
                           F2C_INTEGER_CTOR, retbuf_name as f2c_retbuf_name,
                           concat_arrays_fn_name, char_value_fn_name)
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


#: One entry of ``LowerContext.pending_char_ret``.  The 4th and 5th slots are
#: optional, so the short forms (3- or 4-tuple) are first-class, and
#: ``_char_ret_prelude`` — the only consumer — reads them with ``len()``.
_PendingCharRet = Union[
    Tuple[str, CppType, Optional[CppExpression]],
    Tuple[str, CppType, Optional[CppExpression], Optional[CppExpression]],
    Tuple[str, CppType, Optional[CppExpression], Optional[CppExpression],
          Optional[list]],
]


@dataclass
class LowerContext:
    """Immutable context for HIR→CppIR expression lowering.

    All fields come from upstream analysis passes.  No mutation during lowering.
    """

    # ── Current unit identity ──
    unit_name: str = ""                     # lowercased Fortran unit name
    parent_unit_name: str = ""              # parent function name (for ENTRY context)
    # True when THIS unit is being emitted as a C++ LAMBDA — a CONTAINS child of
    # a PROGRAM or of a non-module unit.  A MODULE's CONTAINS procedures are
    # emitted as top-level ABI functions instead, so "has a host" and "is a
    # lambda" are NOT the same question and neither can stand in for the other.
    # The distinction decides the RESULT convention: a lambda RETURNS its
    # result by value, while an ABI function writes an array-valued result
    # through the hidden void* slot and returns void (see
    # ``stmt_hir._lower_hir_return``, which read ``parent_unit_name`` as a
    # stand-in for this and emitted ``return mat;`` inside a void function —
    # measured: gap_dg_func_assign_3).
    as_contained_lambda: bool = False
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
    # The HOST unit's ENTRY point names, for a CONTAINS child: they denote the
    # host's ONE result variable (F2018 15.6.2.4), so a child's assignment to
    # one writes the host's result storage.  ``entry_names`` cannot carry
    # them — that field is the CURRENT unit's own entries, and the child's
    # scope is a different one.
    parent_entry_names: Set[str] = field(default_factory=set)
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
    # The same relation with the declaring unit kept — see the PassContext
    # field's note: a POINTER statement scopes its pointee to its own unit.
    cray_ptr_to_pointees_by_unit: Dict[tuple, Set[str]] = field(default_factory=dict)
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
    # {unit: {dummy: spec}} — each CHARACTER dummy's DECLARED length
    # (CharLenPass).  ``LEN(<dummy>)`` answers from here, not from the actual
    # bound to it: F2018 8.5.8 fixes a dummy's length by its declaration.
    char_dummy_len_specs: Dict[str, Any] = field(default_factory=dict)
    # {unit: {local array: HIR dims}} — the callee's own array declarations,
    # so a result-length specifier naming one of them resolves at the call
    # site instead of falling back to a guessed buffer width.
    callee_local_array_dims: Dict[str, Any] = field(default_factory=dict)
    # {unit: {local constant: published identifier}} — the companion of
    # ``callee_local_array_dims`` for a specifier leaf that names one of the
    # callee's own PARAMETERs.  The caller's scope may hold a DIFFERENT
    # entity of the same spelling, so rendering the leaf as written silently
    # sizes the result buffer with the wrong value; the identifier is the
    # file-scope object both sides read (CharLenPass publishes, emission
    # places it).
    callee_local_params: Dict[str, Any] = field(default_factory=dict)
    # {(unit, constant): published identifier} — what emission reads to place
    # such a constant at file scope instead of inside its unit's body.
    hoisted_params: Dict[Any, str] = field(default_factory=dict)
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
    # (temp_name, temp_type, call_to_emit_or_None, init_expr[, pre_stmts]) —
    # see _char_ret_prelude, the single consumer: the 3rd slot is emitted as
    # a statement and is None for an assumed-shape descriptor temporary (whose
    # construction is the 4th slot's initializer); the 4th and 5th are
    # optional, so a 3-element entry is the short form.  The 5th is a list of
    # statements between the declaration and the call (the width setup of a
    # runtime-width CHARACTER result buffer).
    pending_char_ret: List[_PendingCharRet] = field(default_factory=list)
    char_ret_temp_counter: int = 0  # snapshot of the pass-level counter (see
                                    # LowerToCppIRPass._temp_char_ret_counter)
    # Counter for the integer temporaries a subscripted part reference hoists
    # its subscript into.  A per-unit counter, like the one above: the name
    # only has to be unique within the body that declares it.
    part_ref_idx_counter: int = 0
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

    # Monotonic counter for the ``_f2c_fin_<n>`` temporaries a finalizable
    # FUNCTION RESULT is materialized into (``lowering.final_hir``).  A fixed
    # name would collide across two such statements in one Fortran scope for
    # the ``_do_it_<n>`` reason above; seeded from and harvested back to
    # ``LowerToCppIRPass._temp_fin_counter`` so an ENTRY body and its
    # label-copy tail continue one sequence.
    temp_fin_counter: int = 0

    # Fortran names whose C++ binding is currently SHADOWED by a
    # ``SELECT TYPE`` branch's typed view (F2018 11.1.3: inside a branch the
    # associate name has the guard's declared type).  The shadow is a C++
    # declaration, not a change to the HIR types, so the lowering strategies
    # that pick a spelling from the HIR type must ask this set — otherwise a
    # statement on the associate name is lowered as if the name still denoted
    # the descriptor (``x = 'bar'`` on a ``class(*)`` pointer inside
    # ``type is (character(*))`` became a ``poly_assign`` through the string
    # view).  Maintained by ``stmt_hir._lower_dynamic_select_type``.
    dyn_branch_shadow: Set[str] = field(default_factory=set)

    # The C++ type each construct BINDING currently in scope gives its
    # associate name, innermost construct last — the type twin of
    # ``dyn_branch_shadow`` above, and maintained by the same lowering sites.
    #
    # A SELECT RANK / SELECT TYPE associate name has no symbol entry: the
    # bridge mints it as a synthetic identifier (``_f2c_selsel_x_1``) whose
    # association lives in the construct, not in a declaration.  F2018 11.1.10
    # makes the name denote the SELECTOR, so the statements inside a branch
    # that act on the OBJECT — ALLOCATE, DEALLOCATE — act on the selector's
    # object, and the strategies that pick an entry point from the object's
    # type need that type.  Asking the symbol table answered nothing and the
    # statement fell back to a spelling derived from the statement alone
    # (``class(*), allocatable, dimension(..) :: w``; ``allocate(c, source=
    # [...])`` inside ``rank (3)`` emitted a bare ``=`` and the descriptor was
    # never sized or tagged).
    assoc_bind_types: List[Dict[str, Any]] = field(default_factory=list)

    # The RANK each construct binding currently in scope states, innermost
    # construct last — the companion of ``assoc_bind_types`` above.
    #
    # A ``RANK (n)`` case of SELECT RANK makes the associate name an object of
    # rank *n* (F2018 11.1.10), and *n* is a COMPILE-TIME constant of the
    # source even when the selector's declared rank is a run-time fact (an
    # assumed-rank ``x(..)``).  So a typed view built over the selector inside
    # that case needs the number: the rank-erased descriptor's own rank
    # parameter is 0, and a view built from it has one element (measured:
    # gap_dg_select_rank_1's ``rank (3)`` case, ``sum(c)`` answered 1 where
    # the standard's answer is 36).
    assoc_bind_ranks: List[Dict[str, int]] = field(default_factory=list)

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

    # ── Derived type components with a RUN-TIME default association ──
    # struct_name → [(member_name, declared initializer HIR expr), ...] for
    # the POINTER components whose declaration initializer names a target
    # (``integer, pointer :: p => t``).  That default is an ASSOCIATION
    # (F2018 7.5.4.2 + 10.2.2), and the target is an ordinary variable of
    # whatever scope the OBJECT is declared in, so it cannot be stated as a
    # C++ member initializer (the struct definition has no access to it).
    # It is therefore replayed where the object is constructed — see
    # ``stmt_hir._decl_emit_var`` — reading the type definition, which is
    # the authority for a component's declared default.
    struct_ptr_defaults: Dict[str, List[tuple]] = field(default_factory=dict)

    # ── The EXTENDS chain: ``{struct: parent_struct}`` ──
    # A binding a type does NOT declare itself may be INHERITED (F2018
    # 7.5.1: an extending type inherits its parent's type-bound procedures),
    # so every binding lookup has to be able to walk up.  Published from
    # ``hir.bindings.build_struct_extends`` — one fold, read here rather than
    # re-derived.
    struct_extends: Dict[str, str] = field(default_factory=dict)

    # ── Module-level DEFINED I/O: ``interface write(formatted) => s`` ──
    # The second declaration form (the first is a type-bound generic, which
    # ``struct_bindings`` answers).  Published by SymbolCollectorPass from
    # ``hir.iface_result_shape.defined_io_interface_specifics``.
    defined_io_interface: Dict[str, str] = field(default_factory=dict)

    # ── Derived type member types (from PassContext struct_defs) ──
    # struct_name → member_name → (CppType, C-array extents).  Distinguishes
    # plain C array members (``T member[N]``, 0-based ``[]`` subscripts) from
    # f2c::arr members (ALLOCATABLE, 1-based ``()`` subscripts), and lets
    # member-chain resolution (``o%items(2)%flags``) follow each member's
    # CppType — see _lower_member_access / _member_c_array_extents.
    struct_members: Dict[str, Dict[str, tuple]] = field(default_factory=dict)

    # ── The module each derived type is declared in (from struct_defs) ──
    # struct_name → owning module, lowercased; absent for a type declared
    # outside a module.  A type-bound binding's target is a module procedure
    # of the module containing the type (F2018 C774), so ``o%name(...)``
    # reaches ITS module — the flat ``module_proc_map`` holds one owner per
    # bare name and picks the wrong module when two declare the same name
    # (``use_24``).
    struct_modules: Dict[str, str] = field(default_factory=dict)

    # ── Derived type type-bound procedures (from PassContext struct_defs) ──
    # struct_name → binding_name → CppStructBinding.  A call ``o%name(...)``
    # is lowered as a call to the BOUND procedure with the object as its
    # passed-object argument; without this table the name has no member to
    # resolve to and would lower as a (nonexistent) struct field.
    struct_bindings: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    # ── FINAL procedure names (from PassContext struct_defs) ──
    # struct_name → [final subroutine names] in declaration order (F2018
    # R454).  ``src/hir/finalize.py`` folds the finalization sequence from
    # this table plus ``struct_members``; the call sites (scope exit,
    # DEALLOCATE, assignment) must resolve them through the declared type,
    # never through a name-keyed side table.
    struct_finals: Dict[str, List[str]] = field(default_factory=dict)

    # ── Procedure-pointer components (from PassContext struct_defs) ──
    # struct_name → member_name → (nopass, declared-init procedure name).
    # A call ``o%p(...)`` through such a component is NOT a type-bound call
    # (there is no binding: the value is a code address chosen at run time),
    # so it stays an indirect call — but unless the component is declared
    # NOPASS the object is still passed as the call's first actual argument
    # (F2018 7.5.1.1), which is what this table exists to answer.
    struct_proc_components: Dict[str, Dict[str, tuple]] = field(default_factory=dict)

    # ── Data-POINTER components, per derived type ──
    # ``{type name: {member name: is_pointer}}``.  A component's mapped C++
    # type states the REPRESENTATION (``scalar_ptr<T>``, ``poly``,
    # ``ptr_array``), not the ATTRIBUTE, so a semantic question about the
    # owner object — "does this selector have the POINTER attribute?" (F2018
    # 19.5.1.6 decides what a construct's associate name is associated with) —
    # cannot read it off ``struct_members``.  Produced from the HIR
    # declarations by ``lower_to_cppir`` (``hir.struct_members.
    # pointer_member_table``), like the rest of the struct tables beside it.
    struct_pointer_members: Dict[str, Dict[str, bool]] = field(
        default_factory=dict)

    # ── ALLOCATABLE components, per derived type ──
    # ``{type name: {member name: is_allocatable}}``.  Same reason as
    # ``struct_pointer_members`` beside it: an ALLOCATABLE component and a
    # plain array/scalar component are BOTH an ``f2c::arr<T,N>`` or a
    # ``f2c::scalar_ptr<T>`` in the emitted struct, so the representation
    # cannot answer "is this subobject allocatable?" — which is exactly what
    # F2018 7.5.6.3(1)'s second clause asks ("or has an allocated allocatable
    # subobject").  Reading allocatability off the member's C++ TYPE made every
    # derived-type component look allocatable, so an intrinsic assignment
    # finalized a plain ``type(stuff_type) :: things(3)`` component under an
    # ``allocated()`` guard that does not compile for a non-descriptor
    # (measured: gap_dg_finalize_41).
    struct_alloc_members: Dict[str, Dict[str, bool]] = field(
        default_factory=dict)

    # ── The type DEFINITIONS themselves (from PassContext struct_defs) ──
    # The same two file-keyed tables ``hir.finalize.struct_finals`` reads, for
    # the questions no derived table above answers — e.g. whether a type
    # declares default initialization at all (``lowering.final_hir``).
    struct_defs: Dict[str, list] = field(default_factory=dict)
    external_struct_defs: Dict[str, list] = field(default_factory=dict)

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
    # (file_id, unit) → {local procedure spelling → the module its USE
    # association imported it from}.  The CALLING unit's own binding, which is
    # what Fortran name resolution answers; ``module_proc_map`` is flat and
    # holds one owner per bare name.
    module_proc_imports: Dict[Tuple[str, str], Dict[str, str]] = field(
        default_factory=dict)

    # ── Pre-computed callee metadata (from CalleeSignaturePass) ──
    callee_signatures: Dict[str, Any] = field(default_factory=dict)
    subroutine_entry_names: Set[str] = field(default_factory=set)
    # interface procedure name → [is_descriptor] per dummy, in dummy-argument
    # order (SymbolCollectorPass, ``hir.iface_dummies``).  Read for a call
    # whose callee is a ``PROCEDURE(iface) :: name`` dummy: the interface's
    # dummy declarations are then the callee's, and the descriptor decision
    # is theirs.
    iface_descriptor_dummies: Dict[str, list] = field(default_factory=dict)
    #: interface procedure name → its RESULT type text (the published
    #: authority ``hir.iface_dummies.interface_return_types``).
    iface_return_types: Dict[str, str] = field(default_factory=dict)
    #: interface procedure name → [(dummy, type text, rank, optional)].
    iface_param_types: Dict[str, List[Tuple[str, str, int, bool, list]]] = field(
        default_factory=dict)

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
    # Set by ``lower_as_initializer`` and CONSUMED by the first ``lower_expr``
    # call it makes: only THAT node is the expression the C++ construct
    # initializes.  Every lower_expr below it is a value position (a call
    # argument, an operand, ...) and must not inherit the flag — a
    # braced-init-list there is not an expression, and a function template
    # cannot deduce its parameter from one.
    _init_root: bool = False
    # True while lowering the LEFT-HAND SIDE of an assignment.  A vector
    # subscript (``a(idx)``, F2018 9.5.3.3) denotes a SET of elements, so its
    # two occurrences are different constructs: on the right it is a GATHER
    # (a new array value, ``f2c::vector_subscript``), on the left it is a
    # SCATTER into the existing elements (``f2c::vector_subscript_ref``,
    # which stores through the selectors).  Emitting the gather in both places
    # wrote into a temporary and left the target untouched — a silently wrong
    # answer, with no compile error to catch it (measured:
    # gap_dg_vector_subscript_1's ``a(idx) = b``).
    in_assign_target: bool = False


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
                    return _declared_object_type(v, ctx, low)
    return None


def _declared_object_type(v: Any, ctx: LowerContext,
                          low: str) -> Optional[CppType]:
    """The type ``_lower_hir_decl`` emits for declaration variable *v*.

    A declaration's own ``HirSymbol`` snapshot carries the FORTRAN declared
    type — for a scalar ALLOCATABLE/POINTER that is the ELEMENT (``integer,
    allocatable :: x`` describes ``integer``) — while the emitter replaces it
    with the DESCRIPTOR the symbol table recorded (``_decl_resolve_cpp_type``
    → ``owning_descriptor_type``), because that is the object the name
    actually is.  Answering the snapshot here declared the actual as a plain
    value: the descriptor arm of ``wrap_call_arg`` then built a FRESH
    ``f2c::scalar_ptr<T>(&x)`` over the descriptor itself
    (``gap_dg_allocatable_scalar_4`` — no such constructor).  Same predicate,
    same authority (``src/hir/owning.py``), so the two answers cannot
    disagree.
    """
    from src.hir.owning import owning_descriptor_type
    from src.cpp_ir.cpp_types import is_void_cpp_type
    _t = getattr(v, 'cpp_type', None)
    _gs = ctx.global_symbols.get(low) if ctx.global_symbols else None
    _owning = owning_descriptor_type(_gs)
    if _owning is not None and not is_void_cpp_type(_owning):
        return _owning
    return _t


def _is_unit_param(name: str, ctx: LowerContext) -> bool:
    """Whether *name* is a dummy parameter of the current program unit.

    Resolved from the scoped symbol table (LLVM-style: parameter role is a
    symbol attribute, not a sidecar set).
    """
    return ctx.global_symbols.is_dummy_param(name)


def _sig_of(ctx: LowerContext, name: str,
            module: str = "") -> Optional[dict]:
    """The callee's signature record, resolved through the ONE reader.

    A procedure's name is not unique across the modules of a file, so the
    record must be looked up under the module the CALLER reaches — the same
    owner ``module_proc_owner`` gives the mangled symbol.  That resolution and
    the flat-key fallback both live in ``src/hir/callee_sig``; this is the
    local alias every reference in this file goes through, so no site can
    quietly go back to a bare-name lookup.
    """
    from src.hir.callee_sig import callee_signature
    return callee_signature(ctx, name, module)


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
    _rt = (_sig_of(ctx, name) or {}).get("return_type")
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


def _abi_slot_type_name(node: Any, ctx: LowerContext) -> Optional[str]:
    """C++ name of the type an ABI ``void*`` slot of *node* POINTS AT.

    For every dummy this is the dummy's own declared type, with one exception
    that is a fact of the calling convention rather than of the declaration: an
    ASSUMED-SHAPE array's slot holds the compiler descriptor, so the binding
    ``calling._emit_array_derefs`` reads through it is
    ``fortran_descriptor_type_name`` — never the ``f2c::arr`` container the
    same type name denotes for a local declaration.  Reading the type name
    alone spelled ``f2c::array<T,N>`` here and cast the caller's descriptor to
    a container, which SEGV'd as soon as the value was used (measured:
    gap_dg_maxloc_8's present-MASK path).
    """
    from src.abi.types import type_to_string as _t2s
    t = getattr(node, 'cpp_type', None)
    from src.cpp_ir.cpp_types import CppArrayType as _CArrT
    if isinstance(t, _CArrT) and t.is_assumed_shape:
        from src.type_mapping import fortran_descriptor_type_name
        return fortran_descriptor_type_name(
            _t2s(t.element_type), len(t.extents))
    return _t2s(t) if t is not None else None


def optional_dummy_void_slot(name: str, ctx: LowerContext) -> Optional[str]:
    """The ABI ``void*`` slot name of THIS unit's OPTIONAL dummy *name*.

    ``None`` when the name is not an OPTIONAL dummy of the current unit.  The
    spelling is the one the ABI prologue binds (``param_void_ptr_name``: the
    ``_p_`` prefix over the parameter's safe identifier), so a caller that
    forwards the slot — PRESENT, or an absent OPTIONAL actual crossing to
    another procedure — names the same object the prologue received.
    """
    if not name or not _is_optional_dummy(name, ctx):
        return None
    from src.abi.calling import param_void_ptr_name
    from src.abi.mangle import safe_ident as _si
    from src.cpp_ir.nodes import CppParam as _CppParam
    from src.cpp_ir.cpp_types import CppFundamentalType as _CFT
    return param_void_ptr_name(
        _CppParam(name=_si(name), type=_CFT("void", 0), is_void_ptr=True))


# The kind-less conversions whose runtime overload is NOT enough on its own —
# ``f2c::real`` keeps its operand's WIDTH (``real(f2c_r8)`` returns
# ``f2c_r8``), while Fortran's default real kind comes from the file's flags.
# The lowering spells the target width for these (intrinsics.
# conversion_cast_width) and leaves the others alone.
KIND_LESS_CONVERSIONS = ("REAL", "FLOAT", "DBLE", "SNGL")

#: The conversion intrinsics whose RESULT is INTEGER.  A COMPLEX operand of
#: one of these converts its REAL PART (F2018 16.9.109), so the cast the
#: name table spells needs that part selected first — a complex is not a
#: value ``static_cast<f2c_iN>`` has a candidate for.
_INT_RESULT_CONVERSIONS = frozenset((
    "INT", "IFIX", "IDINT", "INT1", "INT2", "INT4", "INT8",
))


def _boz_result_width(name: str, raw_args: List[Optional[HirExpr]],
                      sel_kind: Optional[int],
                      ctx: LowerContext) -> Optional[int]:
    """Byte width of the value a BOZ actual of *name* transfers its bits to.

    DBLE's result is DOUBLE PRECISION (8 bytes in every configuration);
    every other conversion takes its width from the KIND selector — written
    as ``KIND=`` (already resolved in *sel_kind*) or positionally after the
    VALUE operands — and otherwise from the file's default REAL width.
    ``None`` when a written selector states a width this build has no type
    for, so the caller leaves the call as it was instead of guessing.
    """
    from src.intrinsics import (BOZ_CONVERSION_VALUE_ARITY as _BVA,
                                BOZ_FIXED_RESULT_WIDTH as _BFW)
    fixed = _BFW.get(name)
    if fixed is not None:
        return fixed
    width = sel_kind
    if width is None:
        arity = _BVA[name]
        if len(raw_args) > arity:
            width = _intrinsic_kind_arg(raw_args[arity], ctx)
    if width is None:
        return ctx.real_width
    return width


def _runtime_name_of_conversion(fortran_name: str) -> str:
    """Resolved runtime name declared for a conversion intrinsic.

    Derived from ``FORTRAN_INTRINSIC_TO_C`` so the spelling lives in ONE place
    (铁律 2 / 6c) — hand-writing the runtime name here would be a second
    authority that drifts from the table the emitter actually uses.
    """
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
    if ctx.in_initializer and not ctx._init_root:
        # A NESTED subexpression sits in a value position: the C++ construct
        # that supplied the initializer type is an ancestor, not this node.
        # Inheriting the flag here is what emitted ``f2c::maxloc<T>({1, 0}, 1)``
        # — a braced-init-list as a function argument, which is not an
        # expression and from which the parameter cannot be deduced.
        saved = ctx.in_initializer
        ctx.in_initializer = False
        try:
            result = _lower_expr_impl(expr, ctx)
        finally:
            ctx.in_initializer = saved
    else:
        ctx._init_root = False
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

    A NEGATED literal is the same constant (F2018 7.1.5: a literal is a
    primary, and ``-1_KT`` is that primary with a unary sign in FRONT of it,
    not a different kind).  The unary-minus lowering renders the operand's
    text and prefixes ``-``, so leaving it out of this test emitted a bare
    ``-1`` — an ``int`` — into a kind-intrinsic's operand: ``ISHFT(-1_KT,
    LEN)`` shifted a 32-bit -1 and the result was already truncated before
    ``NOT()`` saw it (measured: gap_dg_ibits_2's ``ibits_1`` answering
    -1 where gfortran answers 4294967295).
    """
    from src.hir.nodes import HirLiteral, HirUnaryOp
    if isinstance(expr, HirUnaryOp):
        return (expr.op in ("-", "+")
                and _is_bare_int_literal(expr.operand))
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
        # The constructor's width is the COMPONENTS' own kind, and the build
        # default only when they state none — the same fact
        # ``literal_cpp_type`` types this node with
        # (``hir.type_identity.complex_component_width``), so the emitted
        # constructor and the type cannot disagree.  A COMPLEX literal is two
        # REALs of ONE kind (F2018 7.4.4.2), so the first part whose
        # resolved type states a width answers for the whole value.
        from src.hir.type_identity import complex_component_width as _ccw
        _comp_w = 8 if lit_type == "DOUBLE_COMPLEX" else _ccw(
            value, int(getattr(ctx, 'real_width', 4) or 4)
            if ctx is not None else 4)
        func_name = complex_ctor_name(_comp_w)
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
            return CppLiteral(value=f"{tname}({str(value)})", lit_type="INTEGER",
                              explicit_type=True)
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




def defined_bind_c_symbol(name: str, ctx: LowerContext) -> str:
    """The C linker symbol of a BIND(C) procedure DEFINED here, or "".

    A BIND(C) *interface* states the callee's C ABI (``bind_c_symbol``); a
    BIND(C) *definition* states its own.  ``unit_hir._resolve_return_and_name``
    emits the definition under the bare C name, so a reference must spell
    that name too — otherwise the call names a mangled symbol no translation
    unit defines (measured: gap_dg_PR97046's ``'__foo_MOD_dummyc' was not
    declared``).

    The attribute is on the SYMBOL, recorded by ``SymbolCollectorPass`` from
    the unit's own declaration; this reads it, never a table of interfaces.
    A module procedure is looked up by name (the defining module's scope is
    the one that carries the annotation, and the merged view may reach it
    through a scope that does not).
    """
    _sym = ctx.global_symbols.get(name)
    if _sym is not None and getattr(_sym, 'is_bind_c', False):
        return getattr(_sym, 'bind_c_name', '') or name.lower()
    # A MODULE procedure's annotation lives in the DEFINING module's scope:
    # the merged per-name view answers with whichever scope merged last, and
    # a caller's own scope (which imports the name, not the attribute) is
    # usually that one.  Asked per scope, the same way the Cray-pointee
    # annotation is asked (``gs.items_each_scope``).
    for _unit, _n, _s in ctx.global_symbols.items_each_scope():
        if _n == name and getattr(_s, 'is_bind_c', False):
            return getattr(_s, 'bind_c_name', '') or name.lower()
    return ""


def call_symbol_override(name: str, ctx: LowerContext) -> str:
    """Explicit symbol a call node should carry, or "" for the default.

    ONE spelling of the decision, so the statement path, the expression path
    and the array-valued / CHARACTER-result forms cannot disagree about what
    a BIND(C) definition is called.
    """
    return defined_bind_c_symbol(name, ctx)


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


def assoc_binding_type(ctx: Optional["LowerContext"], name: str) -> Any:
    """The C++ type a construct BINDING in scope gives *name*.

    A SELECT RANK / SELECT TYPE / ASSOCIATE associate name has no symbol
    entry: the bridge mints a synthetic identifier whose association lives in
    the construct (F2018 11.1.3, 11.1.10).  The construct lowering records
    what that name denotes (``ctx.assoc_bind_types``, innermost last), and
    this is the one reader of it — the same place the symbol table would have
    answered from if the name had been declared.

    ``None`` when no construct in scope binds *name*, which is every ordinary
    reference.
    """
    if ctx is None:
        return None
    low = (name or "").lower()
    for scope in reversed(getattr(ctx, 'assoc_bind_types', None) or []):
        if low in scope:
            return scope[low]
    return None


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


def is_cross_unit_array(cat: Any) -> bool:
    """True when a cross-unit module symbol denotes an ARRAY.

    A USE-imported module variable is referenced under its Fortran-mangled
    symbol, and WHICH C++ object that symbol is comes from the DECLARATION
    (``ModuleUsePass`` records it on ``external_module_use``).  Two of those
    declarations are arrays:

    * a ``CppArrayType`` — the native descriptor mirror of a deferred-shape
      array, or the inline ``farrs`` an explicit-shape one becomes;
    * ``f2c::ptr_array<T>`` — a POINTER/ALLOCATABLE array, whose whole point
      is Fortran 1-based ``operator()`` indexing.

    Both answer a Fortran subscript with ``operator()``, so one predicate
    states "this symbol is subscripted the Fortran way" for both — the
    question the subscript path actually asks.  Testing ``CppArrayType``
    alone made the second shape unrepresentable and the conversion either
    aborted on an assertion or fell through to a bare ``name_`` the header
    never declares (measured: ``cray_f90_pointer_mix``'s module pointer
    aborted, ``gap_dg_pointer_array_3``'s ``as_typ_`` was not declared).
    """
    from src.cpp_ir.cpp_types import is_ptr_array_descriptor_type
    return isinstance(cat, _CAT) or is_ptr_array_descriptor_type(cat)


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
    #: Set when *cat* came from the CONSTRUCT rather than from a declaration.
    _from_binding = cat is None
    if cat is None:
        # A name the SYMBOL TABLE does not model — a SELECT RANK / SELECT
        # TYPE associate name, whose declaration is the CONSTRUCT's and whose
        # object is the SELECTOR (F2018 11.1.10, 11.1.3).  ``assoc_binding_type``
        # is the one reader of that record (the same place the symbol table
        # would have answered from had the name been declared).
        #
        # Without it an assumed-rank descriptor actual crossed a ``SELECT
        # RANK`` branch untyped, so it reached a non-descriptor array dummy
        # through ``f2c_arg`` — the DESCRIPTOR OBJECT's address where the
        # callee binds a data pointer, and its first words were read as
        # elements (measured: gap_dg_assumed_rank_18's
        # ``rank (1) / call h(x)`` with ``real :: x(*)``, STOP 1).
        cat = assoc_binding_type(ctx, name)
    from src.abi.calling import is_assumed_shape_char_array
    from src.cpp_ir.cpp_types import is_native_array_descriptor_type
    # The gate is the ONE statement of "this C++ object IS the descriptor"
    # (``owning_descriptor`` OR ``is_assumed_shape`` — the two declarations
    # ``abi.types.type_to_string`` renders as ``f2c::array<T,N,f2c::abi>``),
    # never ``is_descriptor_view`` alone: that predicate answers a different
    # question (an assumed SHAPE), so a local ALLOCATABLE/POINTER fell through
    # to the rebuild-from-``.data()`` arm below on an object whose ``data`` is
    # a FIELD (measured: twenty-two ``from_contiguous(<descriptor>.data(),..)``
    # sites, "expression cannot be used as a function").
    if is_native_array_descriptor_type(cat):
        if getattr(cat, 'owning_descriptor', False):
            # A local owning descriptor is a plain body-local object: named
            # exactly as the body declares it.  Checked BEFORE the deferred
            # element exclusion below, because that exclusion is about a
            # CONTAINER whose elements OWN their strings: a local
            # ALLOCATABLE/POINTER array declared over a deferred-length
            # element is itself the compiler descriptor (``owning_descriptor``
            # → ``f2c::array<T, N, f2c::abi>``, decl_resolution), holding a
            # flat character buffer and a runtime element length — the very
            # object the callee's slot expects, so it is forwarded by address
            # with no copy.  Reaching the exclusion first made the caller
            # rebuild a descriptor from a descriptor's ``.data()`` FIELD, which
            # is not a call: measured, ``call allocate_array(s4)`` with
            # ``character(:), allocatable :: s4(:)`` (gap_dg_deferred_character_14).
            return CppVariableRef(name=cpp_name_of(ctx.global_symbols, name))
        # A CONTAINER of OWNING strings (``fstring_dyn`` elements) is not a
        # flat character buffer, so the callee's ``fstrs_view`` binding would
        # read pointers as text.  Since the owning DESCRIPTOR selects the
        # PACKED representation (``cpp_types.is_packed_char_array``), no
        # descriptor-shaped object is such a container any more: a deferred
        # element inside one IS the zero-width marker over one packed
        # buffer.  The exclusion is therefore stated on the packed fact and
        # not on ``deferred`` alone — a descriptor whose element is still an
        # owning string would be the only case it could catch, and forwarding
        # THAT would be the defect this test guards (measured before the
        # packed form: ``p => x`` over an array of std::string).
        _elem_t = getattr(cat, 'element_type', None)
        from src.cpp_ir.cpp_types import CppStringType as _CStrT, \
            is_packed_char_array as _is_packed_cat
        if (isinstance(_elem_t, _CStrT) and _elem_t.deferred
                and not _is_packed_cat(cat)):
            return None
        # The predicate is a plain ``bool`` (``abi.calling`` cannot import the
        # Cpp type classes at module scope without a cycle), so the ARRAY half
        # of its answer is stated here as a narrowing — the body below reads
        # ``cat.extents``, and ``cat`` is ``Any``.
        if is_assumed_shape_char_array(cat) and isinstance(cat, _CAT):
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
        if name in (ctx.unit_param_names or set()) or _from_binding:
            # Named as the BODY binds it: the prologue's ``cpp_name`` (a
            # dummy colliding with a C++ keyword or a Fortran intrinsic is
            # escaped there — ``default`` -> ``default_``, ``size`` ->
            # ``size_``), so this reference and the ABI deref block cannot
            # disagree on the identifier.  A construct BINDING names itself
            # (the synthesize/associate declaration the construct emitted),
            # which is also what every reference inside its branches lowers
            # to — so ``cpp_name_of`` fallback to the raw name is exact there.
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
        is_assumed_rank=cpp_type.is_assumed_rank,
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

    # An ARRAY-valued result variable names the body-local ``f2c::arr`` VIEW
    # (``_apply_array_result_view``), which ``_ret_var_name`` declines to
    # rename — the name already IS that declaration's identifier.  Declining
    # is not the same as "not the result variable", though: control then ran
    # on to the procedure-address arm below, so a function referring to its
    # OWN array result (``function g3(); type(t) :: g3(3); ... g3%unit ...``,
    # F2018 15.6.2.4: the function name denotes its result inside the body)
    # emitted ``f2c::proc_address(g3)`` — the enclosing lambda, still under
    # deduction, wrapped in a ``part_ref`` view (measured:
    # gap_dg_derived_result_3's "use of 'g3' before deduction of 'auto'").
    # The identifier is the one the view declaration carries, read here from
    # the same symbol field that declaration reads.
    if is_array_result_var(name, ctx):
        _arv = ctx.global_symbols.get(name)
        return CppVariableRef(
            name=(getattr(_arv, 'cpp_name', '') or name))

    # A PROCEDURE DUMMY's value is the code address its own ``_p_*`` slot
    # holds (F2018 8.5.2) — there is no variable of that name in the body,
    # so a reference in a VALUE position (``ASSOCIATED(ss)``,
    # ``ASSOCIATED(ss, t)``) must spell the slot.  The symbol table is the
    # authority for "this name is a procedure dummy", the same predicate the
    # argument classifier and ``wrap_proc_pointer_target`` ask.
    if ctx.global_symbols.is_dummy_procedure_symbol(name):
        from src.abi.call_lowering import wrap_proc_pointer_target as _wppt
        # A ``procedure(iface), POINTER`` dummy is a POINTER OBJECT: the ABI
        # hands over its address and the prologue binds the body name to the
        # object's VALUE (``_emit_proc_pointer_bindings``).  Passing that
        # attribute is what keeps this site and the prologue answering the
        # same question — see ``wrap_proc_pointer_target``.
        _psym = ctx.global_symbols.get(name)
        return _wppt(name, is_param=True,
                     is_proc_pointer=bool(
                         getattr(_psym, 'is_proc_pointer', False)))

    # A NAMED procedure in a VALUE position is its code address.  Fortran
    # gives a procedure name exactly one non-call meaning — the designator,
    # which the ABI models as an opaque ``void*`` — and a variable reference
    # is never lowered for a call (that is ``HirFunctionCall``), so reaching
    # here for a procedure name means the value IS the entry point:
    # ``ASSOCIATED(p, sub2)`` asked whether the pointer designates ``sub2``,
    # and the bare identifier named no declaration at all (measured:
    # gap_dg_proc_ptr_36).  The two spellings — a CONTAINS child's closure
    # address and a linker symbol's address — are the ones
    # ``wrap_proc_pointer_target`` already states, so this reads them from
    # there rather than spelling either again.
    # The entity this reference denotes is resolved along the ordinary scope
    # chain — this unit's own declaration first, then HOST association
    # (F2018 19.5.4).  ``lookup_current`` answers only the first half, so a
    # name reached from a CONTAINS child came back None and the shadow test
    # below could not fire (measured: gap_contained_ancestor_var_
    # actual_unwrapped_variant's ``inner`` naming its PROGRAM's ``get_value``
    # two hops out).
    _pcur = ctx.global_symbols.get(name)
    # The unit's OWN declaration wins over a procedure of the same spelling
    # elsewhere in the project (F2018 19.5.4).  ``is_procedure`` answers a
    # project-wide question — a file-level external function, or a module
    # procedure some OTHER unit declares, stays "a procedure" by it even
    # where this unit's declaration makes the name data.  Two declarations
    # therefore keep the ordinary reference below: a DUMMY (gap_dg_f2c_1's
    # REAL ``f`` against the external function ``f``), and a name used as a
    # VARIABLE that this unit did not itself declare as a procedure entity
    # (gap_contained_ancestor_var_actual_unwrapped_variant's ``get_value``, a
    # PROGRAM's INTEGER sharing a module procedure's spelling).
    #
    # A ``PROCEDURE(iface) :: name`` declaration is the opposite case: it
    # says the name IS a procedure entity (F2018 R1512), so a value position
    # is a designator, and ``used_as_variable`` cannot tell that from a data
    # read — ``ASSOCIATED(pp, sub2)`` looks exactly like one
    # (gap_dg_proc_ptr_36).
    _declared_proc = (_pcur is not None
                      and bool(getattr(_pcur, 'proc_interface', ''))
                      and not bool(getattr(_pcur, 'is_proc_pointer', False)))
    # A third declaration keeps the ordinary reference: this unit's own scope
    # resolving the name to DATA.  ``is_procedure`` below answers a
    # PROJECT-WIDE question, so a module procedure of that spelling anywhere
    # in the project answers YES even when the name in THIS unit is a
    # USE-imported module variable — which ModuleUsePass installs into the
    # unit's scope, and which Fortran's own resolution binds (F2018 11.2.2).
    # Measured: gap_proc_name_shadows_module_array's ``CALL mysort(n, grid)``
    # named mdata's ``INTEGER, ALLOCATABLE :: grid(:,:)`` but emitted
    # ``&F2C_ABI_MODULE(bandit_mod, grid)`` — bandit_mod's unrelated
    # ``SUBROUTINE GRID``.
    _shadowed = _pcur is not None and not _declared_proc and (
        bool(getattr(_pcur, 'is_dummy', False))
        or bool(getattr(_pcur, 'used_as_variable', False))
        or _pcur.declares_data)
    if not _shadowed and ctx.global_symbols.is_procedure(name):
        from src.abi.call_lowering import wrap_proc_pointer_target as _wppt2
        return _wppt2(name, is_param=False,
                      mod_name=module_proc_owner(name, ctx),
                      is_internal=ctx.global_symbols.is_internal_procedure(
                          name),
                      bind_c_name=defined_bind_c_symbol(name, ctx))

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

    # A BIND(C) INTERFACE procedure's DESIGNATOR is its bare C name, exactly
    # as its declaration spells it (``ctx.bind_c_interface_names`` is the
    # authority the call path already reads).  The symbol's ``cpp_name`` is
    # the Fortran-mangled one, so this reference named a symbol nothing
    # declares (``f2c::c_funloc(fun_)`` where the header declares ``fun`` —
    # gap_dg_c_ptr_tests_17).
    _bc_name = bind_c_symbol(name, ctx)
    if _bc_name is not None:
        return CppVariableRef(name=_bc_name)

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
    from src.cpp_ir.cpp_types import is_scalar_descriptor_type as _isd
    if hp is not None and (_isd(getattr(hp, 'cpp_type', None))
                           or is_ptr_array_descriptor_type(
                               getattr(hp, 'cpp_type', None))):
        # A POINTER/ALLOCATABLE dummy (scalar or array): the prologue binds
        # the descriptor
        # (``f2c::ptr_array<T>&``), with an empty one standing in for an
        # absent OPTIONAL — so the body names that binding, exactly as it does
        # for an array or an assumed-length CHARACTER dummy above.  The inline
        # deref below is for a VALUE whose slot may be null, and a descriptor
        # is the ABI object itself (measured: `call two(y)` forwarded from an
        # absent optional dereferenced the null slot).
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
    info = _sig_of(ctx, ctx.parent_unit_name)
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
    #
    # The host's ENTRY names denote that same variable: a function and every
    # one of its ENTRY points share ONE result variable (F2018 15.6.2.4), and
    # the host's slot is named after the UNIT.  A child that assigns an entry
    # name therefore writes the host's ``_ret_<unit>_`` slot, exactly as its
    # own body would (measured: gap_dg_parent_result_ref_3's ``sub2`` writing
    # ``g``, an ENTRY of function ``f``).
    host_result = info.get("result_name") or ctx.parent_unit_name
    is_host_entry = name in (ctx.parent_entry_names or set())
    if not (name == host_result or is_host_entry) \
            or not _is_host_associated(name, ctx):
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

    Covers two situations, in order: a result name of the CURRENT unit — its
    own name, an ENTRY's name, or its RESULT clause — and the HOST's result
    reached by host association (``_host_result_var_name``).

    The first question is asked of ``hir.entries.result_slot_owner``, the
    authority for WHICH storage a result name denotes: a function and all its
    ENTRY points share ONE result variable (F2018 15.6.2.4), so inside an
    entry body the entry's own name and the parent's name both map to the
    PARENT's slot.  Mapping each entry name to a slot of its own made
    ``entry c / d = 2.0`` write ``_ret_d_`` while ``return`` read ``_ret_c_``
    — the value the program computed was never the value returned
    (gap_dg_entry_10 / gap_dg_entry_16).
    """
    if is_array_result_var(name, ctx):
        # Array-valued result: the name IS the view declaration's identifier;
        # there is no ``_ret_`` slot to rename to.
        return None

    from src.hir.entries import result_slot_owner
    owner = result_slot_owner(ctx.current_hu, name)
    if owner:
        return f"_ret_{owner}_"
    host_ret = _host_result_var_name(name, ctx)
    if host_ret is not None:
        return host_ret
    return None


def _published_param_name(name: str, ctx: LowerContext) -> Optional[str]:
    """The file-scope identifier a PARAMETER is PUBLISHED under, or ``None``.

    A program-unit constant is normally emitted inside its unit's body (F2018
    19.3.1), so every reference to it spells the bare declaration name.  The
    exception is a constant that a CHARACTER result-length SPECIFIER names:
    that specifier is a specification expression in the callee's scope
    evaluated at the CALL SITE (F2018 7.5.2 / 8.5.8.2), so one object has to
    be nameable from both places.  ``CharLenPass`` publishes such a constant
    at file scope under a unit-qualified identifier and emission places it
    there once (``_build_param_globals``); this answers with that identifier.

    The UNIT matters: the same spelling may be a constant of two procedures of
    one file, so the table is keyed by unit and read with THIS unit's name.
    ``ctx.unit_name`` is set for the unit whose body is being lowered, so the
    callee's own body resolves its published constant exactly as the call
    sites do.

    THE single authority: a reference path that resolves a name to an
    identifier — scalar, array element, section, substring, member — asks
    here, so a published constant cannot be spelled one way in a body and
    another in a specifier (that disagreement is the whole defect).
    """
    hoisted = (ctx.callee_local_params or {}).get(ctx.unit_name or "")
    if not hoisted:
        return None
    _pub = hoisted.get((name or "").lower())
    if _pub is None:
        return None
    # The rename exists for a PARAMETER; a non-constant of the same spelling
    # is a different entity (the table is keyed by unit and built only from
    # constants, but the symbol table is the authority for what the name IS).
    _sym = ctx.global_symbols.get(name)
    if _sym is None or not bool(getattr(_sym, 'is_parameter', False)):
        return None
    return _pub


def _cpp_var_ref(name: str, ctx: LowerContext) -> Optional[CppVariableRef]:
    """Resolve a variable's cpp_name (DeclResolutionPass) as a reference."""
    _pub = _published_param_name(name, ctx)
    if _pub is not None:
        return CppVariableRef(name=_pub)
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
    else:
        # A name the SYMBOL TABLE does not model — a SELECT RANK / SELECT
        # TYPE associate name, whose declaration is the construct's and whose
        # object is the SELECTOR (F2018 11.1.10, 11.1.3).  The construct
        # lowering recorded that object's type; asking it is what keeps the
        # elided bound a RUNTIME question for a rank-erased descriptor.  Left
        # unanswered, ``x(:,2,:)`` inside a ``rank (3)`` branch of a
        # ``dimension(..)`` dummy collapsed to the literals ``{1,1}`` — one
        # element per dimension — because no compile-time extent existed to
        # expand it (measured: gap_dg_select_rank_1's ``call ifoo(x(:,2,:),
        # 'r')``, STOP 2).
        _bind_cat = assoc_binding_type(ctx, expr.name)
        if _bind_cat is not None and (
                getattr(_bind_cat, 'owning_descriptor', False)
                or is_descriptor_view(_bind_cat)):
            is_descriptor = True
    # A POINTER array's shape lives in its CONTAINER, not in the symbol's
    # declared dims (the declaration pass clears them), so a dimension
    # written ``:`` has no compile-time bound to expand.  It is a run-time
    # property of the OBJECT — asked of the object, exactly as the descriptor
    # branch asks it: the ELIDED marker, never a literal 1 (which silently
    # read one element: measured, gap_dg_matmul_10's ``a(:,1:4)`` →
    # ``a({1,1},{1,4})``).  The container is NOT the native descriptor,
    # though: its section is the brace section of ``ptr_array``, not a
    # descriptor ``slice_view``, so ``descriptor_slice`` stays false and the
    # section is not packed.
    _ptr_shape = False
    if sym is not None:
        from src.cpp_ir.cpp_types import (
            is_ptr_array_descriptor_type as _is_ptr_t)
        _ptr_shape = _is_ptr_t(getattr(sym, 'cpp_type', None))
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
                if is_descriptor or _ptr_shape:
                    # Module descriptor (``f2c::fortran_array``): an ELIDED
                    # bound is the runtime's own marker, resolved against the
                    # object's bounds — the name authority, never a literal
                    # (``0`` would be a real subscript).
                    from src.abi.names import sec_elided_name as _sen
                    hi_s = _sen()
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
            if lo:
                lo_s = lo.render()
            elif is_descriptor or _ptr_shape:
                from src.abi.names import sec_elided_name as _sen2
                lo_s = _sen2()
            else:
                lo_s = _lb_s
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
        #
        # An OWN-MODULE array (a CONTAINS child hosting in on its module's
        # deferred-shape ALLOCATABLE) is neither: its symbol is not
        # USE-imported, so ``ext_info`` is None, but its DEFINITION carries
        # the mangled symbol — the same ``_own_module_var_ref`` authority the
        # scalar subscript and the array reference read.  Spelling the bare
        # name left it undeclared (measured: gap_module_array_slice_bare_ref's
        # ``r(pos:pos2) = 0`` → ``r_({pos, pos2})``).
        _own = _own_module_var_ref(expr.name.lower(), ctx)
        return CppSliceRef(name=safe_name,
                           module_name=_own.module_name if _own is not None
                           else "",
                           slices=slice_args, descriptor_slice=True)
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
    # The ELEMENT is ``name(i, j)`` for EVERY declaration this symbol can
    # have: the subscript form is the DECLARED TYPE's answer, and both shapes
    # a module variable takes in this runtime define ``operator()`` — the
    # native descriptor ``f2c::array...`` (an explicit-shape array's ``farrs``
    # or a deferred-shape one's mirror) and the POINTER/ALLOCATABLE array
    # ``f2c::ptr_array<T>``, whose whole point is Fortran 1-based indexing.
    # The assertion here required a ``CppArrayType`` and so refused the
    # second: a native module's ``real, pointer :: p(:)`` reached this site as
    # ``CppTemplateType(kind=ptr_array)`` and the conversion ABORTED on a
    # valid program (measured: cray_f90_pointer_mix's module pointer,
    # ``index error: tuple index out of range`` in the harness report).  The
    # declaration side is what settles the form, and the branch below emits
    # it uniformly, so the guard is a statement of that fact rather than a
    # filter.  ``elem_form_of`` is not imported here because this function
    # IS that answer for a cross-unit symbol: it renders the Fortran subscript
    # unconditionally (see the comment on the return).
    _ = cat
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


def _is_poly_object_type(t: Any) -> bool:
    """Whether *t* is the tag-carrying ``CLASS(*)`` descriptor (scalar/array).

    An ARRAY answers for BOTH polymorphic forms: a finite ``class(t)`` array
    is the same ``poly_array`` object, and every array-level operation
    (element access, sections, whole-array assignment) is the descriptor's.
    A SCALAR answers only for ``class(*)`` — a finite polymorphic scalar is
    ``class_desc<t>``, a different object with its own allocatable/pointer
    operations, and treating it as the unlimited one took the ALLOCATE away
    from it (it looked like ``class(*)``, which allocates nothing until an
    assignment states a type).
    """
    from src.cpp_ir.cpp_types import (CppArrayType, is_poly_array_element,
                                      is_poly_cpp_type)
    if isinstance(t, CppArrayType):
        return is_poly_array_element(t.element_type)
    return is_poly_cpp_type(t)


def _vs_helper_name(ctx: LowerContext) -> str:
    """The runtime entry point a vector-subscript reference needs.

    A vector subscript denotes a SET of elements (F2018 9.5.3.3), and the
    two places it can appear want different objects: a VALUE (a gather into
    a new array) and an assignment TARGET (a scatter into the elements the
    index names).  ``LowerContext.in_assign_target`` is the caller's own
    statement of which one this is.
    """
    return _rn("VECTOR_SUBSCRIPT_REF" if ctx.in_assign_target
               else "VECTOR_SUBSCRIPT")


def _mixed_vector_selectors(expr: "HirArrayRef", base: CppExpression,
                            ctx: LowerContext) -> Optional[List[CppExpression]]:
    """One gather selector per dimension, when *expr* mixes a vector subscript
    with a subscript TRIPLET — else ``None``.

    ``a([2,3], :)``: dimension 1 is a LIST of positions and dimension 2 is a
    RUN of them.  The reference denotes the SET of elements the lists name
    (F2018 9.5.3.3), so its result is rank one regardless of the base's rank
    — which is why the section machinery cannot serve it (the constructor
    reached the section operators as a VALUE, and no operand of that family
    is an array).  The runtime's mixed gather already takes one selector per
    dimension and reads each through ``flat_elem``; what the LOWERING owes it
    is that a triplet arrives as the POSITION LIST it denotes, not as a
    section's values.

    The bounds of a triplet are resolved against the BASE's own, which every
    container in this runtime states (``lbound(d)`` / ``extent(d)``, dims
    zero-based) — the same question an elided bound asks of the array
    everywhere else, so no declared-bound folding happens here.  ``None`` when
    no dimension is array-valued (an ordinary section) or when the base is not
    spellable as the gather's first argument.
    """
    from src.hir.nodes import HirArrayConstructor as _HACm, \
        HirVariable as _HVm
    from src.cpp_ir.cpp_types import CppArrayType as _CATm

    def _array_valued(i: Any) -> bool:
        if isinstance(i, (list, tuple)):
            return False
        if isinstance(i, _HACm):
            return True
        if isinstance(getattr(i, 'cpp_type', None), _CATm):
            return True
        if isinstance(i, _HVm):
            _s = ctx.global_symbols.get(i.name.lower())
            return bool(_s is not None and getattr(_s, 'is_array', False))
        return False

    if not any(_array_valued(i) for i in expr.indices):
        return None

    sel: List[CppExpression] = []
    for _d, i in enumerate(expr.indices):
        if isinstance(i, (list, tuple)):
            lb = CppMethodCall(target=base, method="lbound",
                               args=[CppLiteral(value=str(_d))])
            ext = CppMethodCall(target=base, method="extent",
                                args=[CppLiteral(value=str(_d))])
            lo = lower_expr(i[0], ctx) if i and i[0] is not None else lb
            if len(i) > 1 and i[1] is not None:
                hi = lower_expr(i[1], ctx)
            else:
                # An ELIDED bound is the base's own (F2018 9.5.3.3) — its
                # first position for the lower, its last for the upper —
                # which is why they are read off the array rather than
                # folded from the declaration.
                hi = CppBinaryOp(
                    left=CppBinaryOp(left=lb, op=" + ", right=ext),
                    op=" - ", right=CppLiteral(value="1"))
            if lo is None or hi is None:
                return None
            _rargs: List[CppExpression] = [lo, hi]
            if len(i) > 2 and i[2] is not None:
                st = lower_expr(i[2], ctx)
                if st is None:
                    return None
                if not is_one_literal(st):
                    _rargs.append(st)
            sel.append(CppFunctionCall(name=_rn("INDEX_RANGE"),
                                       args=_rargs, is_intrinsic=True))
        elif _array_valued(i):
            _v = lower_expr(i, ctx)
            if _v is None:
                return None
            sel.append(_v)
        else:
            _v = lower_expr(i, ctx)
            if _v is None:
                return None
            sel.append(_v)
    return sel


def _lower_array_ref(expr: HirArrayRef, ctx: LowerContext) -> CppExpression:
    """Convert HirArrayRef to CppFortranArrayRef or CppSliceRef."""
    indices: List[CppExpression] = []
    has_range = any(isinstance(i, (list, tuple)) for i in expr.indices)

    name = resolve_rename(expr.name.lower(), ctx)
    sym = ctx.global_symbols.get(name)
    # A USE-rename alias denotes the DEFINING module's entity (F2018 11.2.2),
    # and a CONTAINS child of the using unit may itself declare a procedure of
    # the ORIGINAL name — so the alias's own module is the authority for what
    # the reference names.  Without this, ``chk_(i)`` (``chk_ => chk``, where
    # ``chk`` is also the host's subroutine) took that subroutine's C++
    # identifier and emitted an undeclared name (measured:
    # gap_dg_derived_comp_array_ref_4).
    _alias_owner = (ctx.module_rename_owner or {}).get(
        (expr.name.lower(), name))
    if _alias_owner:
        _owner_sym = ctx.global_symbols.lookup_in_unit(
            _alias_owner, name, ctx.file_id or "")
        if _owner_sym is not None and _owner_sym.is_array \
                and not _owner_sym.is_procedure:
            sym = _owner_sym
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
    # A FUNCTION RESULT is one storage slot named after the unit, whatever
    # the reference's shape (F2018 15.6.2.4) — the same mapping the scalar
    # reference path takes.  Reading the symbol's ``cpp_name`` here made an
    # array-valued result's elements write a different identifier from the
    # one its declaration created (measured: gap_dg_array_constructor_9's
    # pointer result ``gen`` → declared ``_ret_gen_``, written ``gen_``).
    safe_name = (_published_param_name(name, ctx)
                 or _ret_var_name(name, ctx)
                 or (sym.cpp_name if sym and sym.cpp_name
                     else _safe_array_name(name)))

    if has_range:
        _mixed = _mixed_vector_selectors(
            expr, CppVariableRef(name=safe_name), ctx)
        if _mixed is not None:
            # A VECTOR SUBSCRIPT beside a subscript TRIPLET — ``a([2,3], :)``,
            # ``a(2:2, 4, [1,4,3])``.  A vector subscript denotes a SET of
            # elements (F2018 9.5.3.3), so the reference is not a section at
            # all: its result is rank one whatever the base's rank, and the
            # rank-2 section operator family has no operand that is an array
            # (the constructor reached it as a VALUE — ``std::enable_if<false,
            # int>``).  The runtime's mixed gather takes one selector per
            # dimension, so it is handed exactly that.
            return CppFunctionCall(
                name=_vs_helper_name(ctx),
                args=[CppVariableRef(name=safe_name)] + _mixed)
        if sym is not None and _is_poly_object_type(getattr(sym, 'cpp_type', None)):
            # A SECTION of an unlimited-polymorphic array: the descriptor's
            # own section, which keeps the dynamic type (and, for a strided
            # section, materializes the copy-in F2018 15.5.5.2 requires).
            from src.cpp_ir.expressions import CppInitializerList as _IL
            _elems: List[CppExpression] = []
            for _rng in expr.indices:
                if isinstance(_rng, (list, tuple)):
                    for _b in _rng:
                        _e = lower_expr(_b, ctx) if _b is not None else None
                        if _e is not None:
                            _elems.append(_e)
                else:
                    _e = lower_expr(_rng, ctx)
                    if _e is not None:
                        _elems.append(_e)
            _poly_own = _own_module_var_ref(name, ctx)
            _poly_base = (_poly_own if _poly_own is not None
                          else CppVariableRef(name=safe_name))
            return CppMethodCall(target=_poly_base, method="slice",
                                 args=[_IL(elements=_elems)])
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

    # ── UNLIMITED POLYMORPHIC array element ──
    # ``a(i)`` on a ``class(*)`` array denotes an element whose DYNAMIC type
    # is the array's (F2018 7.3.2.2), so it is the descriptor's non-owning
    # element view — a ``poly`` — never the ``arr`` container's subscript
    # (the descriptor has no ``operator()``).
    if sym is not None and _is_poly_object_type(getattr(sym, 'cpp_type', None)):
        # The reference is built the same way every other subscript builds
        # it: an own-module array through its mangled symbol, anything else
        # by its C++ identifier.
        _poly_own = _own_module_var_ref(name, ctx)
        _poly_ref = _poly_own if _poly_own is not None \
            else CppVariableRef(name=safe_name)
        # A FINITE polymorphic array (``class(t) :: v(:)``) states its
        # DECLARED type, so its element is the scalar descriptor of that
        # type — the object ``v(i)%component``, ``v(i) = value`` and
        # ``select type (x => v(i))`` all need.  A ``class(*)`` array states
        # no declared type and keeps the untyped element view.
        from src.cpp_ir.cpp_types import (
            CppArrayType as _CPPArrayType, KIND_CLASS_DESC as _KCD)
        _at = getattr(sym, 'cpp_type', None)
        _el = _at.element_type if isinstance(_at, _CPPArrayType) else None
        if isinstance(_el, CppTemplateType) and _el.kind == _KCD \
                and _el.element_type is not None:
            from src.abi.types import type_to_string as _tts
            _decl = _tts(_el.element_type)
            return CppMethodCall(target=_poly_ref,
                                 method=f"element_as<{_decl}>",
                                 args=list(indices))
        return CppMethodCall(target=_poly_ref, method="element",
                             args=list(indices))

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
    if ext_info is not None and is_cross_unit_array(ext_info.get("cpp_type")):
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
    #
    # An index written as an ARRAY CONSTRUCTOR is the same FORTRAN construct
    # (a vector subscript spelled as a list, ``a([3,2])``) and must reach the
    # same helper.  The brace short form cannot express it: ``a({3,2})`` is
    # the runtime's SECTION notation (elements 3..2), which selects nothing.
    # The list is therefore materialized as an array VALUE and passed
    # alongside — the one index this handles is a rank-1 base's only index,
    # so the helper's rank-1 contract holds.
    if len(expr.indices) == 1 and isinstance(expr.indices[0], _HAC):
        idx_val = lower_expr(expr.indices[0], ctx)
        if idx_val is not None:
            return CppFunctionCall(
                name=_vs_helper_name(ctx),
                args=[CppVariableRef(name=safe_name), idx_val],
            )
    # …and the same in ONE dimension of a rank-N reference, with the other
    # dimensions fixed (`b(1, [2,1,3])`).  One selector per dimension: the
    # constructor materializes as the index ARRAY, a scalar subscript stays
    # `indices[i]`.  The runtime's mixed overload gathers them in the
    # vector's own order.
    if any(isinstance(i, _HAC) for i in expr.indices):
        mixed: List[CppExpression] = []
        for _pos, _ix in enumerate(expr.indices):
            if isinstance(_ix, _HAC):
                _v = lower_expr(_ix, ctx)
                if _v is None:
                    mixed = []
                    break
                mixed.append(_v)
            else:
                mixed.append(indices[_pos] if _pos < len(indices)
                             else CppLiteral(value="0"))
        if mixed:
            return CppFunctionCall(
                name=_vs_helper_name(ctx),
                args=[CppVariableRef(name=safe_name)] + mixed)
    for idx in expr.indices:
        if isinstance(idx, _HirVar):
            idx_name = idx.name.lower()
            idx_sym = ctx.global_symbols.get(idx_name)
            if idx_sym and getattr(idx_sym, 'is_array', False):
                return CppFunctionCall(
                    name=_vs_helper_name(ctx),
                    args=[CppVariableRef(name=safe_name)] + indices,
                )
        # ANY other array-valued selector is a vector subscript too (F2018
        # 9.5.3.3): ``a(idx(1:7:3))`` — an index written as a SECTION — and
        # the same spelled as a function result or a part reference.  The
        # test is the TYPED HIR's (``cpp_type`` is an array), the one
        # authority every array-valued expression already carries, so this
        # covers every spelling without enumerating them; a scalar selector
        # (an element, a literal) keeps the ordinary element path below.
        # Measured: ``a(idx(1:7:3)) = b(...)`` emitted ``a(idx({1,7,3}))``,
        # i.e. the container called with a SECTION PROXY, which its
        # operator() has no candidate for (gap_dg_vector_subscript_1).
        if _index_is_array_valued(idx):
            return CppFunctionCall(
                name=_vs_helper_name(ctx),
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


def _index_is_array_valued(idx: Any) -> bool:
    """True when a subscript expression DENOTES an array (F2018 9.5.3.3).

    Two authorities, both already recorded on the node: the
    ``part_ref_of_array`` flag (a whole-array part reference ``a%c`` denotes
    an array of the component — its VALUE type may still read as the scalar
    component, because that type was resolved before the flag was known), and
    the resolved ``cpp_type`` being an array (a section, a descriptor, a
    pointer array).  A scalar selector — an element, a literal — answers
    False and keeps the ordinary element path.
    """
    if getattr(idx, 'part_ref_of_array', False):
        return True
    return isinstance(getattr(idx, 'cpp_type', None), _CAT)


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


def _runtime_section_bound(base_name: str, module_name: str,
                           which: str, ctx: LowerContext,
                           dim: int = 1) -> CppExpression:
    """A section bound read from the ARRAY ITSELF at run time.

    A strided section cannot ride the open-form bound tags (``slice_stride``
    takes a concrete ``f2c::range``), so an ELIDED bound of a deferred-shape
    base has to be a VALUE.  It is not a lowering-time constant: an
    ALLOCATABLE's / POINTER's bounds are set by ALLOCATE and an assumed-shape
    dummy's by its caller, so the only authority is the object — the same
    ``LBOUND``/``UBOUND`` inquiry a body reference lowers to
    (``f2c::lbound`` / ``f2c::ubound``, one overload set shared by every
    container).  *which* is the intrinsic's Fortran name; the runtime name
    comes from the shared table.
    """
    ref = CppVariableRef(name=base_name, module_name=module_name)
    return CppFunctionCall(
        name=_rn(which, ctx.int_width),
        args=[ref, CppLiteral(value=str(dim), lit_type="INTEGER")])


def _member_states_array(t: Any) -> bool:
    """Whether a component's DECLARED type is an array.

    Two declarations state one: the explicit/deferred-shape container
    (``CppArrayType``) and the rank-erased POINTER container
    (``f2c::ptr_array``).  Both denote an array to Fortran, so a part
    reference over either is a whole-array part reference (F2018 9.7.2) —
    reading only the first left ``t%p(:)%c`` on the member-slice path, which
    asked the SECTION for the component (measured:
    gap_dg_subref_array_pointer_2's ``ptr2 => tar3.t(:)%chr(2:3)``,
    "'struct f2c::arr<t, 1>' has no member named 'chr'").
    """
    from src.cpp_ir.cpp_types import (CppArrayType as _CATm,
                                      CppTemplateType as _CTm,
                                      KIND_PTR_ARRAY as _KPAm)
    if isinstance(t, _CATm):
        return True
    return isinstance(t, _CTm) and t.kind == _KPAm


def _is_array_designator(e: Any, ctx: LowerContext) -> bool:
    """True when *e* denotes an ARRAY object (a whole section or a call).

    The distinction a part reference needs (F2018 9.7.2): ``T(:)%A`` has an
    ARRAY base, so the reference denotes an array of the component, while
    ``string1%s`` has a SCALAR base and denotes the component itself.  A
    section's own resolved type is its ELEMENT's, so the shape is read from
    the node kinds: an ``HirArrayRef`` with a RANGED subscript, or a bare
    ``HirSubstringRef`` (the rank-1 section spelling) that carries a range.
    """
    from src.hir.nodes import HirArrayRef as _HARd, \
        HirSubstringRef as _HSRd, HirFunctionCall as _HFCd, \
        HirVariable as _HVd, HirMemberAccess as _HMAd
    # A MEMBER whose declared type IS an array denotes that array
    # (``t2%j`` of ``type(ty1) :: j(3)``), so a part reference from it is a
    # whole-array part reference like any other (F2018 9.7.2).  The answer is
    # the member's own declaration — ``ctx.struct_members``, the table
    # ``_member_array_info`` reads — never a guess from the reference form.
    # Without this branch a member-typed array base was judged SCALAR and the
    # component reference lowered as a member of the CONTAINER
    # (``t2.j.i(...)``: "farrs has no member named 'i'").  The spelling that
    # exposed it went through an ASSOCIATE name, whose selector is rewritten
    # into exactly this node shape by ast_to_hir.
    if isinstance(e, _HMAd):
        _sname = _resolve_struct_name(ctx, e.target)
        if _sname:
            _info = (ctx.struct_members or {}).get(_sname, {}).get(
                (e.member or "").lower())
            if _info is not None and _member_states_array(_info[0]):
                # With NO subscript the reference IS the member array.  With
                # a RANGED one it is a SECTION of it — still an array, and
                # the base a part reference needs (``t%p(:)%c`` where ``p``
                # is a pointer array).  A SCALAR subscript selects one
                # ELEMENT instead, so that spelling is not an array base.
                if not e.indices:
                    return True
                return all(isinstance(_i, (list, tuple)) for _i in e.indices)
        return False
    if isinstance(e, _HFCd):
        return isinstance(getattr(e, 'cpp_type', None), _CAT)
    if isinstance(e, _HARd):
        if any(isinstance(_i, (list, tuple))
               for _i in (getattr(e, 'indices', None) or [])):
            return True
        # A VECTOR SUBSCRIPT (``a(idx)`` with ``idx`` an array) selects
        # several elements, so the base is an array too — the reference
        # ``a(idx)%c`` denotes the array [a(idx(1))%c, ...] (F2018 9.7.2),
        # exactly as the ranged form does.  Reading only RANGE subscripts
        # made this spelling fall through to a member access on the
        # container (``f2c::vector_subscript(l, nfv1).c`` — measured:
        # gap_dg_char_length_15).
        for _i in (getattr(e, 'indices', None) or []):
            if isinstance(_i, _HVd):
                _s = ctx.global_symbols.get(_i.name.lower())
                if _s is not None and getattr(_s, 'is_array', False):
                    return True
            elif isinstance(getattr(_i, 'cpp_type', None), _CAT):
                return True
        return False
    if isinstance(e, _HSRd):
        if not e.name:
            return False
        # A substring WINDOW is not by itself an array.  F2018 R918 makes the
        # parent-string of a substring a SCALAR: ``s(2:3)`` is a window of the
        # one record ``s``, and ``buf(i,j)(2:3)`` is a window of the ONE
        # element ``buf(i,j)``.  The window denotes an array only when it is
        # applied over an ARRAY base (the ``cdate(:)(1:4)`` extension, 9.7.2).
        # Returning True for any window made both of those look like sections,
        # which routed a single-record internal WRITE through the array
        # builder (measured: write_1's ``WRITE (buf(i,j)(2:3), ...)`` asked a
        # ``substr_proxy`` for ``flat_elem``).
        if any(isinstance(_i, (list, tuple)) for _i in (e.indices or [])):
            return True
        if e.target is not None:
            # A part reference: the component's OWN declaration decides, and
            # failing that the base's shape does (``d%date(1:4)`` over an
            # array ``d`` is the element-wise substring of an array).
            _sname = _resolve_struct_name(ctx, e.target)
            if _sname:
                _info = (ctx.struct_members or {}).get(_sname, {}).get(
                    e.name.lower())
                if _info is not None and _member_states_array(_info[0]):
                    return True
            return _is_array_designator(e.target, ctx)
        # A substring of a plain NAME is an array only when that name IS an
        # array and the designator selects more than one element.  A scalar
        # subscript selects one element, so this is a SCALAR even though the
        # parent name is declared an array.
        _s = ctx.global_symbols.get(e.name.lower())
        if _s is None or not getattr(_s, 'is_array', False):
            return False
        return not e.indices
    if isinstance(e, _HVd):
        # A bare ARRAY NAME is an array designator too, and the most common
        # one: ``d%date`` with ``type(date_t) :: d(3)`` denotes the ARRAY
        # [d(1)%date, d(2)%date, d(3)%date] (F2018 9.7.2), so ``d%date(1:4)``
        # is the element-wise substring of that array.  Reading only the
        # section NODE kinds left this spelling on the scalar member-slice
        # path, which emitted a member access on the container
        # (``d.date(...)`` — measured: gap_dg_arrayio_11).
        _s = ctx.global_symbols.get(e.name.lower())
        return bool(_s is not None and getattr(_s, 'is_array', False))
    return False


def _part_ref_view(expr: HirSubstringRef,
                   ctx: LowerContext) -> Optional[CppExpression]:
    """The ``f2c::part_ref`` view for ``T(:)%A``: an array of the component.

    The accessor is a lambda (the derived type is never named in C++), the
    same spelling ``_lower_member_access`` emits for a whole-array part
    reference over a named array.
    """
    _bt = lower_expr(expr.target, ctx)
    if _bt is None:
        return None
    return CppFunctionCall(
        name=_rn("PART_REF"),
        args=[_bt,
              CppLambdaExpr(
                  capture="&",
                  params=["auto& _e"],
                  body=CppMemberAccess(
                      target=CppLiteral(value="_e"),
                      member=_safe_ident(expr.name)),
                  return_type="auto&")],
        is_intrinsic=True)


def _elem_substr_section_expr(expr: HirSubstringRef,
                              ctx: LowerContext) -> Optional[CppExpression]:
    """The SECTION a substring-designated array reference applies to.

    ``exprs(:)(1:1)`` / ``w(:,:)(2:3)`` — F2018 R918 spells this
    ``data-ref ( substring-range )``, i.e. the subscripts select the
    elements and the range applies to each of them.  Lowering the subscripts
    through the ordinary section path (the same authority a plain ``a(:)``
    read uses for its bounds and shape) yields the section handle; the READ
    side materializes it through the runtime's element-substring helper and
    the WRITE side (a definable dummy's copy-out) writes through the same
    handle, so the two halves address the same elements.
    """
    from src.hir.nodes import HirArrayRef as _HARsec
    if expr.target is not None and expr.name:
        # ``o%s(:)(i:j)``: the member chain is the section's base, and the
        # ELEMENT range is what ``indices`` holds.  A SCALAR base is a
        # component ARRAY (the member-slice path slices it); an ARRAY base
        # is a whole-array PART REFERENCE (F2018 9.7.2 — ``T(:)%A`` denotes
        # an array of the component), which the runtime's ``part_ref`` view
        # already spells.
        # An array DESIGNATOR base — a section ``T(:)`` or an array-valued
        # call — is a part reference (F2018 9.7.2), never a member slice.
        if _is_array_designator(expr.target, ctx):
            return _part_ref_view(expr, ctx)
        _rng = (expr.indices[0] if expr.indices
                and isinstance(expr.indices[0], (list, tuple)) else None)
        # An ELEMENT selection that is not the whole array (``vc(2:)``) is
        # part of the designator: the substring applies to THOSE elements
        # only.  The member-array section path owns that spelling (the same
        # one ``a(2:)`` uses), so the base is built through it rather than
        # from the substring range alone — which dropped the selection and
        # applied the range to every element (gap_dg_deferred_type_component_3,
        # ``this%vc(2:)(2:3)`` answering the whole array).
        _sel = [i for i in (expr.indices or [])
                if not (isinstance(i, (list, tuple))
                        and len(i) >= 1 and i[0] is None
                        and (len(i) < 2 or i[1] is None))]
        if _sel:
            from src.hir.nodes import HirMemberAccess as _HMA
            return _lower_member_access(
                _HMA(target=expr.target, member=expr.name,
                     indices=list(expr.indices),
                     # The BASE's descriptor reach travels with the base: this
                     # node is a re-spelling of the one the typing scope
                     # already classified, and ``_lower_member_access`` reads
                     # ``via_pointer`` to pick ``->`` over ``.``.  Dropping it
                     # named the component on the DESCRIPTOR object instead of
                     # its designated value (measured:
                     # gap_dg_associate_47's ``x%d(:)(2:4)`` →
                     # ``x.d``, "'f2c::scalar_ptr<t>' has no member named
                     # 'd'").
                     via_pointer=bool(getattr(expr, 'via_pointer', False))),
                ctx)
        from src.hir.nodes import HirSubstringRef as _HSRm
        _m = _HSRm(
            name=expr.name, target=expr.target,
            start=_rng[0] if _rng else None,
            end=_rng[1] if _rng else None,
            via_pointer=bool(getattr(expr, 'via_pointer', False)))
        return _lower_substring_ref(_m, ctx)
    # A VECTOR SUBSCRIPT (``a([2,3,1])``) selects elements by a list of
    # subscripts, so the section is the runtime's gather helper over that
    # list — the same spelling a plain vector-subscripted reference uses.
    from src.hir.nodes import HirArrayConstructor as _HACv
    if expr.name and any(isinstance(_i, _HACv) for _i in expr.indices):
        _idx = [lower_expr(_i, ctx) for _i in expr.indices
                if isinstance(_i, _HACv)]
        if len(_idx) == 1 and _idx[0] is not None:
            _s = ctx.global_symbols.get(expr.name.lower())
            _base = CppVariableRef(
                name=(_s.cpp_name if _s is not None and _s.cpp_name
                      else _safe_array_name(expr.name)))
            return CppFunctionCall(name=_rn("VECTOR_SUBSCRIPT"),
                                   args=[_base, _idx[0]],
                                   is_intrinsic=True)
    return _lower_array_ref(
        _HARsec(name=expr.name, indices=list(expr.indices)), ctx)


def _is_elem_substr_section(node: Any) -> bool:
    """True for a substring reference whose range applies to an ARRAY SECTION.

    ``exprs(:)(1:1)`` / ``w(:,:)(2:3)`` — F2018 R918 spells this
    ``data-ref ( substring-range )``: the SUBSCRIPTS select the elements and
    the range slices each of them (F2018 9.4.2 with 9.5.3.2).  On such a node
    ``indices`` — never ``start``/``end`` — carries the element selection,
    so every consumer that needs the elements must ask this instead of
    reading the range.  This function is that fact's one statement.
    """
    from src.hir.nodes import HirSubstringRef as _HSRpred
    return isinstance(node, _HSRpred) and bool(
        getattr(node, 'elem_substr_section', False))


def _elem_substr_section_element(expr: HirSubstringRef, ctx: LowerContext,
                                 loop_var: CppExpression,
                                 ) -> Optional[CppExpression]:
    """The *k*-th ELEMENT of an element-wise substring section (F2018 R918).

    ``a(:)(i:i)`` designates the array whose *k*-th element is the substring
    ``(i:i)`` of the *k*-th element of the section ``a(:)`` — not the
    *k*-th character of the first element, which is what reading the
    substring range as the element range produced.  The element subscript is
    the section's own (``lo + (k-1)*step``, an elided lower bound taken from
    the base's declaration exactly as a bracket section's is), so the element
    is the ordinary element-substring designator ``a(<subscript>)(i:i)`` —
    the same HIR a plain ``a(1)(i:i)`` read carries, lowered through the same
    path and answering the same (view) value type.

    ``None`` when the element selection is not a subscript list on this node
    (a member chain, or a vector subscript): the caller then falls back to
    the section value's own *k*-th element.
    """
    from src.hir.nodes import (HirLiteral as _HLel, HirBinaryOp as _HBel,
                               HirSubstringRef as _HSRel,
                               HirVariable as _HVel, HirFunctionCall as _HFCel,
                               HirCallArg as _HCAel)
    if expr.target is not None or not expr.name:
        return None
    indices = list(expr.indices or [])
    _ranged = [k for k, ix in enumerate(indices)
               if isinstance(ix, (list, tuple))]
    if len(_ranged) != 1:
        return None
    k = _ranged[0]
    rng = indices[k]
    lo: Any = rng[0] if len(rng) > 0 else None
    st: Any = rng[2] if len(rng) > 2 else None
    if lo is None:
        # An ELIDED lower bound is the base's own first subscript, never a
        # fabricated one (F2018 9.5.3.2 for the section; the dimension's
        # declared lower bound is what ``_lower_array_ref``'s element path
        # reads for the same question).  An explicit-shape dimension with a
        # known extent and no written lower bound has the language's default
        # 1; a deferred/assumed one is a run-time fact the object answers.
        _sym_e = ctx.global_symbols.get((expr.name or "").lower())
        _dims_e = getattr(_sym_e, 'dimensions', None) or []
        _d_e = _dims_e[k] if k < len(_dims_e) else None
        if _d_e is not None and isinstance(getattr(_d_e, 'lower', None), int):
            lo = _HLel(value=_d_e.lower, lit_type="INTEGER")
        elif _d_e is not None and isinstance(getattr(_d_e, 'upper', None), int):
            lo = _HLel(value=1, lit_type="INTEGER")
        else:
            lo = _HFCel(name="lbound", is_intrinsic=True,
                        args=[_HCAel(expr=_HVel(name=expr.name)),
                              _HCAel(expr=_HLel(value=k + 1,
                                                lit_type="INTEGER"))])
    off: Any = _HBel(op="-", left=_HVel(name=_loop_var_name(loop_var)),
                     right=_HLel(value=1, lit_type="INTEGER"))
    if st is not None and not _is_literal_one(st):
        off = _HBel(op="*", left=off, right=st)
    indices[k] = _HBel(op="+", left=off, right=lo)
    return lower_expr(_HSRel(name=expr.name, indices=indices,
                             start=expr.start, end=expr.end,
                             step=expr.step), ctx)


def _lower_substring_ref(expr: HirSubstringRef,
                         ctx: LowerContext) -> Optional[CppExpression]:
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
    # Substring of a VALUE, not of a designator (F2018 9.4.2):
    # ``'abcdef'(i:i)``, ``(a//b)(1:3)``, ``f(x)(2:)``.  There is no variable
    # to slice, so the parent expression is lowered and the range is applied
    # to its VALUE through the runtime helper — the parent's own type spells
    # the storage (fstring<N> / fstring_view / std::string), which is why the
    # helper is a template rather than four call-site spellings.
    if expr.target is not None and not expr.name and not expr.indices:
        parent = lower_expr(expr.target, ctx)
        if parent is None:
            return None
        # A raw C string literal has no length member: give the helper the
        # compile-time width the literal itself states (the Fortran length of
        # a CHARACTER literal is its number of characters, spaces included).
        if isinstance(parent, CppStringLiteral):
            text = parent.value
            if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
                parent = CppFunctionCall(
                    name=_rn("CHAR_VALUE"),
                    args=[parent, CppLiteral(value=str(len(text) - 2),
                                             lit_type="INTEGER")],
                    is_intrinsic=True)
        _lo = lo if lo is not None else CppLiteral(value="1",
                                                   lit_type="INTEGER")
        if hi is None:
            # ``s(lo:)`` — to the value's own last character.
            return CppFunctionCall(
                name=_rn("SUBSTRING_FROM_VALUE"), args=[parent, _lo],
                is_intrinsic=True)
        return CppFunctionCall(
            name=_rn("SUBSTRING_VALUE"), args=[parent, _lo, hi],
            is_intrinsic=True,
        )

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
    # Substring designator over an ARRAY SECTION — ``exprs(:)(1:1)``,
    # ``w(:,:)(2:3)``, ``a(2:4)(i:i)``.  F2018 R918 makes this an
    # array-section: the range applies to EVERY selected element, and the
    # result is an ARRAY of CHARACTER, never the substring of one element.
    # A RANGE subscript is a list, which no scalar expression lowering
    # accepts, so this is decided before the element subscripts are lowered:
    # the section is lowered through the ordinary section path (same
    # authority for bounds/shape as a plain ``a(:)`` read) and the range is
    # applied element-wise by the runtime.
    if expr.elem_substr_section:
        _sec_expr = _elem_substr_section_expr(expr, ctx)
        if _sec_expr is None:
            return None
        # A section of a rank-N array is itself rank-N (F2018 9.5.3.2), so
        # the result keeps the operand's rank; the runtime picks the
        # rank-preserving walk from the operand's own ``_f2c_rank``.
        from src.cpp_ir.cpp_types import CppArrayType as _CATsub2
        _ct = getattr(expr, 'cpp_type', None)
        _ranked = (isinstance(_ct, _CATsub2) and len(_ct.extents) > 1)
        _base = "ELEM_SUBSTR_RANKED" if _ranked else "ELEM_SUBSTR"
        if hi is None:
            return CppFunctionCall(
                name=_rn(_base + "_FROM"),
                args=[_sec_expr,
                      lo if lo is not None else CppLiteral(value="1")],
                is_intrinsic=True)
        return CppFunctionCall(
            name=_rn(_base),
            args=[_sec_expr,
                  lo if lo is not None else CppLiteral(value="1"), hi],
            is_intrinsic=True)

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
        # A part reference over an ARRAY base (``T(:)%A``, F2018 9.7.2):
        # the base denotes an ARRAY, so the component reference denotes an
        # array of that component — the runtime's ``part_ref`` view — and a
        # range on it is the element-wise substring of that array (the same
        # shape ``_elem_substr_section_expr`` produces for a plain array).
        if _is_array_designator(expr.target, ctx):
            _view = _part_ref_view(expr, ctx)
            if _view is None:
                return None
            if lo is not None and not _member_is_char_member(
                    ctx, expr.target, expr.name):
                # The range selects ELEMENTS of the part reference — unless
                # the component is CHARACTER, where it can only be a
                # substring of each element (``d%date(1:4)``).  Only the
                # CHARACTER reading existed, so ``t2%j(1:3)%i`` on an INTEGER
                # component emitted ``f2c::elem_substr(..., 1, 3)`` — a
                # substring helper asked for the length of an ``int``
                # (measured: gap_dg_associate_38).
                #
                # ``CppSliceRef`` over the RENDERED view: the view is already
                # an expression, and the section of it is the runtime's own
                # ``slice`` (part_ref_view::slice), which materializes the
                # same value form ``to_arr()`` produces.  Spelling it as the
                # structured node keeps the C++ syntax in the emitter.
                return CppSliceRef(
                    name=_view.render(),
                    slices=[CppSliceRange(
                        lo=lo.render(),
                        hi=(hi.render() if hi is not None else ""),
                        step=(step.render()
                              if step is not None
                              and not is_one_literal(step) else None))])
            if lo is not None:
                _base = ("ELEM_SUBSTR" if hi is not None
                         else "ELEM_SUBSTR_FROM")
                _args = [_view, lo] + ([hi] if hi is not None else [])
                return CppFunctionCall(name=_rn(_base), args=_args,
                                       is_intrinsic=True)
            return _view
        tgt = lower_expr(expr.target, ctx)
        if tgt is not None:
            # The BASE is spelled with the same access operator the plain
            # member access uses.  A component of a scalar POINTER/ALLOCATABLE
            # is reached THROUGH its descriptor (``e%arr(1:3)`` is
            # ``e->arr({1, 3})``): ``.`` there is a compile error against
            # ``f2c::scalar_ptr<T>``, because C++ resolves a member in the
            # object's own type before any conversion.  Asked through the SAME
            # authority the plain member access asks, so this path cannot
            # diverge from ``_lower_member_access`` on the same target: the
            # recorded flag is the typing scope's statement, while a
            # POLYMORPHIC base is decided by the type/symbol predicate (a
            # ``class(t)`` component is ``x.data->c``, and without that this
            # path emitted ``this_.vc`` against a ``class_desc`` — measured:
            # gap_dg_deferred_type_component_3).
            from src.hir.owning import member_base_is_polymorphic as _pbq_sec
            _poly_sec = _pbq_sec(expr.target, ctx.global_symbols.get)
            _tgt_s = f"{tgt.render()}"
            if _poly_sec:
                _tgt_s = f"{_tgt_s}.data"
            _base_op = "->" if (_poly_sec or expr.via_pointer) else "."
            # The component's C++ FIELD spelling, from the same ONE mangler
            # the struct definition and ``_lower_member_access`` use (see
            # there): ``expr.name`` stays the Fortran component name — it is
            # what ``_member_is_scalar_string`` looks up beside this — and
            # only the emitted identifier is escaped.  Leaving it raw here
            # while the struct escapes its field would break the build on the
            # other side instead of fixing it.
            tgt_s = f"{_tgt_s}{_base_op}{_safe_ident(expr.name)}"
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
            #
            # ``numeric_slice`` marks a NON-CHARACTER element.  The two
            # spellings differ where it matters: a numeric member renders
            # ``m({lo, hi[, step]})`` — the container's own brace section —
            # and, crucially, an ELIDED bound renders as the open-form tag
            # resolved by the object.  Without the flag the renderer emits
            # the bare member whenever a bound is elided, so the section
            # ``d%data(i:)`` arrived at its call site as the WHOLE array
            # (measured: gap_dg_internal_pack_8, where the callee then read
            # the wrong elements).  ``.slice_stride`` — the character-array
            # spelling — is not a member of every container either.
            return CppSubstringRef(
                name="", safe_name=tgt_s, lo=lo, hi=hi,
                step=step, is_char_array=True,
                numeric_slice=not _member_is_char_member(
                    ctx, expr.target, expr.name))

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

    if ext_info is not None:
        sname = ext_info["name"]
        module_name = ext_info["module"]
    else:
        sname = (_published_param_name(name, ctx)
                 or _ret_var_name(name, ctx)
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
                        # here.  When the DECLARED lower bound is a compile-time
                        # fact it is that; a DEFERRED dimension has none, and
                        # its bound is then a RUN-TIME property of the object
                        # itself — asked of the array (``f2c::lbound``), never
                        # fabricated as 1 (an ALLOCATE may state any bound).
                        lo = (CppLiteral(value=str(d0.lower))
                              if getattr(d0, 'lower', None) is not None
                              else (CppLiteral(value="1")
                                    if d0.dim_expr != ":"
                                    else _runtime_section_bound(
                                        sname, module_name, "LBOUND", ctx)))
                    if hi is None:
                        up = getattr(d0, 'upper', None)
                        if up is not None:
                            hi = CppLiteral(value=str(up))
                        elif not _step_is_unity:
                            # A DEFERRED upper in a STRIDED section: the
                            # extent is known only at run time, so the bound
                            # is the object's OWN ubound.  (A non-strided
                            # section keeps it None — the open-form tag
                            # resolves it against the same bound, and that is
                            # the round-12 render the corpora are measured on.)
                            hi = _runtime_section_bound(
                                sname, module_name, "UBOUND", ctx)
                        # Non-strided: the ELIDED bound stays None and renders
                        # as the open-form tag.  A 0 here is a literal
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
                elif step is not None and not is_one_literal(step):
                    # A STRIDED section's bound cannot ride the open-form tag,
                    # so a deferred lower bound is asked of the object itself.
                    lo = (CppLiteral(value="1") if d0.dim_expr != ":"
                          else _runtime_section_bound(
                              sname, module_name, "LBOUND", ctx))
    # A STRIDED section cannot ride an open-form bound tag (``slice_stride``
    # takes a concrete ``f2c::range``), so both bounds must be VALUES by the
    # time the node is built.  A base whose dimension is DEFERRED has no
    # declared bound to substitute, and its bound is then a run-time property
    # of the OBJECT — which every container here can be asked for: ``f2c::arr``,
    # the native descriptor, and the ``ptr_array`` a POINTER symbol declares
    # all expose the ``extent``/``lbound`` pair LBOUND/UBOUND are written
    # against (``_runtime_section_bound``).  A POINTER's dims live in the
    # type wrapper rather than the symbol, so the resolution block above never
    # runs for it — that is exactly the case this branch is for.
    #
    # What remains unlowerable is a bound that is neither declared nor
    # askable: refuse where the construct is known (a pipeline error naming
    # the construct) instead of letting the renderer raise during emission,
    # which is outside both the per-unit lowering guard and EmitPass's
    # per-file loop and aborted the whole batch as "Pipeline crashed".
    if numeric_slice and not whole_array and step is not None \
            and not is_one_literal(step) and (lo is None or hi is None):
        if lo is None:
            lo = _runtime_section_bound(sname, module_name, "LBOUND", ctx)
        if hi is None:
            hi = _runtime_section_bound(sname, module_name, "UBOUND", ctx)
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


def _char_value_operand(ea: Any, lowered: CppExpression) -> CppExpression:
    """*lowered*, made a one-character STRING when *ea* is a CHAR/ACHAR call.

    The CHAR/ACHAR intrinsics denote a CHARACTER(LEN=1) VALUE and their
    C++ mapping is a bare ``char`` (``intrinsics.FORTRAN_INTRINSIC_TO_C``).
    A concatenation needs a class-typed operand (C++ cannot overload
    ``char + char``), so the value crosses into the string domain here — the
    one place the operand's CHARACTER nature has to be stated.  Which
    intrinsics those are is read from the mapping table itself, never from a
    hand-written name list.
    """
    from src.hir.nodes import HirFunctionCall as _HFC
    from src.intrinsics import FORTRAN_INTRINSIC_TO_C
    if not isinstance(ea, _HFC) or not getattr(ea, 'is_intrinsic', False):
        return lowered
    if FORTRAN_INTRINSIC_TO_C.get((ea.name or "").upper()) \
            != "static_cast<char>":
        return lowered
    return CppFunctionCall(name=_rn("CHAR_VALUE"), args=[lowered])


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
        # ``//`` is ELEMENTAL (F2018 10.1.5): an array operand makes the
        # result an array of that shape, each element the concatenation of
        # the corresponding elements (a scalar operand expanding).  The
        # scalar spelling below is the ``std::string`` ``+``; the array one
        # is one runtime walk over the container.
        if (_has_array_expr_arg([expr.left], ctx)
                or _has_array_expr_arg([expr.right], ctx)):
            # A SECTION operand (``zz(:)(1:2)`` — a per-element substring,
            # F2018 9.4.2) lowers to the runtime's lazy section handle; the
            # concat walk needs the array VALUE it denotes, which the one
            # materialization hook produces.
            return CppFunctionCall(
                name=concat_arrays_fn_name(),
                args=[_section_value_expr(
                          _materialize_binary_array_operand(expr.left, left, ctx)),
                      _section_value_expr(
                          _materialize_binary_array_operand(expr.right, right, ctx))],
                is_intrinsic=True)
        from src.cpp_ir.transform import constant_fold_string_concat
        # A CHARACTER operand the runtime computes as a BARE ``char`` (CHAR /
        # ACHAR — ``static_cast<char>(n)``) must become a string VALUE before
        # concatenating: C++'s ``char + char`` is INTEGER arithmetic, so
        # ``achar(255) // achar(255)`` summed two code units and produced an
        # int where the declaration expects CHARACTER(2) (measured:
        # gap_dg_minval_parameter_1's ``maxv``, whose value became 254
        # instead of the two bytes).  Lifting it to the one-character string
        # type is the runtime's own representation of CHARACTER(LEN=1); the
        # authority for WHICH calls those are is
        # ``intrinsics.CHARACTER_RESULT_INTRINSICS`` — the same table the
        # sibling predicate above reads, in its other half.
        if _is_fixed_len_char_call(expr.left) or \
                _is_fixed_len_char_call(expr.right):
            from src.type_mapping import fstring_type_name as _fstn
            if _is_fixed_len_char_call(expr.left):
                left = CppFunctionCall(name=_fstn(1), args=[left],
                                       is_intrinsic=True)
            if _is_fixed_len_char_call(expr.right):
                right = CppFunctionCall(name=_fstn(1), args=[right],
                                        is_intrinsic=True)
        folded = constant_fold_string_concat(left, right, op)
        if folded is not None:
            return folded
        # A CHARACTER(1) VALUE is a C++ ``char`` (the CHAR/ACHAR mapping), and
        # C++ cannot define ``char + char``: a user-defined operator needs a
        # class-type operand, so two such values concatenated produced INTEGER
        # arithmetic (``achar(64+i) // achar(68+i)`` was an int).  State the
        # operand's CHARACTER nature through the runtime entry point that
        # makes it a one-character string.  The set of intrinsics whose
        # mapping IS that char comes from the same table the emission reads,
        # so a new one cannot drift out of this rule.
        left = _char_value_operand(expr.left, left)
        right = _char_value_operand(expr.right, right)
        return CppBinaryOp(left=left, op=" + ", right=right)

    # CHARACTER comparison with a substring operand: use the runtime
    # space-padded comparison (native std::string == would not pad).  A
    # CHARACTER VALUE on the other side — a substring of a VALUE
    # (``substring_value(...)``), an intrinsic result — is covered too: those
    # lower to function calls, not to ``CppSubstringRef``, and were left on
    # std::string's unpadded operators (measured: gap_dg_associate_27).
    _SUBSTR_VALUE_FNS = ("substring_value", "substring_from_value", "trim")
    def _is_char_value(e: CppExpression) -> bool:
        return (isinstance(e, CppFunctionCall)
                and any(e.name.endswith(f) for f in _SUBSTR_VALUE_FNS))
    # An ARRAY operand keeps the array-comparison family (F2018 10.1.5.2.2
    # compares element-wise and yields a LOGICAL array).  That is exactly the
    # shape of a substring designator over an array section
    # (``exprs(:)(1:1) == al``), whose ELEMENT-WISE range lowers to the
    # runtime's materialized array; routing it through the scalar
    # space-padding helper compared an array against one CHARACTER.
    _arr_side = any(isinstance(getattr(_e, 'cpp_type', None), _CAT)
                    for _e in (expr.left, expr.right))
    if (op in _SUBSTR_COMPARE_RUNTIME and not _arr_side and
        (isinstance(left, CppSubstringRef) or isinstance(right, CppSubstringRef)
         or _is_char_value(left) or _is_char_value(right)) and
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
        # BOTH operands are CHARACTER VALUES that are not the char-access
        # form: the comparison needs Fortran's space padding (F2018
        # 10.1.5.2.1), which ``std::string``'s own operators do not do.  One
        # runtime call states the rule for every operand shape.
        _cmp_fn = {"==": "str_eq", "!=": "str_ne", "<": "str_lt",
                   "<=": "str_le", ">": "str_gt", ">=": "str_ge",
                   ".EQ.": "str_eq", ".NE.": "str_ne", ".LT.": "str_lt",
                   ".LE.": "str_le", ".GT.": "str_gt", ".GE.": "str_ge",
                   "/=": "str_ne"}.get(op)
        if _cmp_fn is not None:
            return CppFunctionCall(
                name=_rn(_cmp_fn.upper()), args=[left, right],
                is_intrinsic=True)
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
    # An ELEMENTAL call over array arguments lowers to the ``f2c::ido``
    # GENERATOR, which holds no storage (see ``_lower_intrinsic_elemental_call``
    # / ``_lower_elemental_expr_call``).  As an operand of a whole-array
    # operator it must first become an array value — ``f2c::to_array`` is
    # that materialization, the same one ``arr::operator=(implied_do)``
    # performs — or no overload accepts the statement (measured:
    # ``rda + s_real_sum_2(INT(rda))``, gap_dg_host_assoc_function_7).  The
    # HIR node is a CALL, so the constructor/implied-do test above cannot
    # see it; this asks the lowered form, which is where the generator
    # exists.
    left = _materialize_generator_operand(left, expr.left, expr.right, ctx)
    right = _materialize_generator_operand(right, expr.right, expr.left, ctx)

    # A ONE-CHARACTER comparison outside the substring form: when one operand
    # is a CHARACTER(1) VALUE that lowers to a C++ ``char`` (``CHAR(n)`` /
    # ``ACHAR(n)`` map to ``static_cast<char>``), the literal side must be a
    # C++ character constant too.  Emitted as a string literal it is a
    # ``const char*``, and ``char != const char*`` is not a comparison C++
    # has at all (measured: ``CHAR(254) /= 'þ'``,
    # gfortran.dg/string_0xfe_0xff_1.f90).  The CHARACTER length is the
    # operand's own resolved type — the authority — so this is a typed
    # decision, not a spelling heuristic.
    if op in _SUBSTR_COMPARE_RUNTIME:
        left = _one_char_literal_for(expr.right, left)
        right = _one_char_literal_for(expr.left, right)

    # Fortran .AND./.OR. are SHORT-CIRCUIT: the right operand need not be
    # evaluated when the left one decides the result (F2018 10.1.5.3) and the
    # reference compiler does skip it, so a side effect there is observable
    # (measured: gap_dg_short_circuiting — gfortran prints one "check", the
    # eager form printed two).
    #
    # A plain ``a && b`` between two f2c_l4/f2c_l8 values is NOT that operator:
    # the runtime LOGICAL class defines ``operator&&``/``operator||`` as FRIEND
    # FUNCTIONS, and for class-type operands C++ resolves the expression to
    # that CALL, which evaluates both arguments unconditionally.  Converting
    # each operand to ``bool`` makes the BUILT-IN, short-circuiting operator
    # apply; the outer cast restores the LOGICAL width the expression's own
    # resolved type carries, and sits OUTSIDE the ``&&`` so it evaluates
    # nothing extra.  Array operands are excluded by the type test — their
    # element-wise operators are a different overload set with no side effect
    # to skip.
    #
    # WHICH processor's rule applies is the build's, not a constant: the two
    # references DISAGREE, and either answer is conforming because F2018
    # 10.1.5.3 states what the result MEANS, not whether the right operand is
    # evaluated.  Measured on gap_dg_short_circuiting's second statement
    # (``flag = flag .and. check()`` with the side effect in the RIGHT
    # operand): gfortran 15.2 skips it (one "check"), ifort 2021.4 evaluates
    # it (two).  So the EAGER form — the plain ``&&``, which resolves to that
    # friend call — is emitted exactly when this build answers to ifort, and
    # the bool-cast form otherwise.  This is the gfortran/ifort difference the
    # no-hardcoding rule admits, expressed through ``ctx.fortran_compiler``
    # (the same authority ``is_ifort_i8`` reads) rather than a per-case
    # branch.
    _logical = expr.cpp_type
    if op in (".AND.", ".OR.") \
            and isinstance(_logical, CppFundamentalType) \
            and is_logical_cpp_type(_logical) \
            and getattr(ctx, 'fortran_compiler', 'gfortran') != 'ifort':
        return CppStaticCast(
            target_type=_logical.name,
            inner=CppBinaryOp(
                left=CppStaticCast(target_type="bool", inner=left),
                op=cpp_op,
                right=CppStaticCast(target_type="bool", inner=right),
            ))

    return CppBinaryOp(left=left, op=cpp_op, right=right)


def _one_char_literal_for(other_hir: Any,
                          literal_cpp: CppExpression) -> CppExpression:
    """Rewrite *literal_cpp* to a C++ character constant when its Fortran
    sibling operand is a CHARACTER(1) VALUE.

    Returns *literal_cpp* unchanged unless it is a one-character string
    literal AND *other_hir*'s resolved type is a scalar CHARACTER of length 1
    (``CppStringType(length=1)``).  That type is what ``CHAR``/``ACHAR`` and
    a ``CHARACTER(1)`` declaration both carry; the runtime classes for the
    latter compare against a ``char`` with Fortran's blank-padding semantics,
    so the comparison means the same thing for either representation.
    """
    from src.cpp_ir.cpp_types import CppStringType as _CST
    if not isinstance(literal_cpp, CppStringLiteral):
        return literal_cpp
    t = getattr(other_hir, 'cpp_type', None)
    if not isinstance(t, _CST) or getattr(t, 'deferred', False) \
            or getattr(t, 'length', 0) != 1:
        return literal_cpp
    body = _char_constant_body(literal_cpp.interior())
    if body is None:
        return literal_cpp
    return CppLiteral(value=f"'{body}'", lit_type="CHARACTER")


def _array_operand_ref_and_rank(
        raw_arg: Any, ctx: LowerContext) -> Tuple[Any, int]:
    """The whole-array VARIABLE an expression reads, and its RANK.

    An ELEMENTAL expansion produces one value per element of its array
    operand, laid out flat — which is the right shape only for a rank-one
    operand.  Raising that to an array VALUE of the operand's own rank needs
    the operand itself (its extents exist only at run time), so this walks
    the expression to the array VARIABLE the symbol table records, the same
    authority ``_elemental_loop_size_expr`` reads.  Returns ``(name, rank)``
    with ``rank`` 2 or more, or ``(None, 0)``.
    """
    from src.hir.nodes import (HirVariable as _HirVar,
                               HirCallArg as _HirCallArg,
                               HirBinaryOp as _HirBinOp,
                               HirFunctionCall as _HFC)
    gs = ctx.global_symbols
    if isinstance(raw_arg, _HirCallArg):
        raw_arg = raw_arg.expr
    if isinstance(raw_arg, _HirVar) and raw_arg.name:
        sym = gs.get(raw_arg.name.lower())
        if sym is not None and sym.is_array and not sym.is_procedure \
                and sym.dimensions and len(sym.dimensions) > 1:
            return raw_arg.name, len(sym.dimensions)
        return None, 0
    if isinstance(raw_arg, _HirBinOp):
        for _side in (raw_arg.left, raw_arg.right):
            _n, _r = _array_operand_ref_and_rank(_side, ctx)
            if _n is not None:
                return _n, _r
        return None, 0
    if isinstance(raw_arg, _HFC):
        # The CALL's own resolved type is the authority for what the
        # reference denotes: an ARRAY-VALUED call is itself an array operand
        # of ITS result's rank, and walking its ARGUMENTS answers the
        # dummy's rank instead — ``int(dosomething(a))`` with a rank-3
        # ``a`` and a rank-1 result built a rank-3 container and no
        # operator matched (measured: gap_dg_pr69739).  Only a call that is
        # not array-valued is looked into.
        from src.cpp_ir.cpp_types import CppArrayType as _CArrR
        _ct = getattr(raw_arg, 'cpp_type', None)
        if isinstance(_ct, _CArrR):
            return raw_arg, len(_ct.extents or [])
        for _a in raw_arg.args:
            _n, _r = _array_operand_ref_and_rank(_a, ctx)
            if _n is not None:
                return _n, _r
    return None, 0


def _materialize_generator_operand(value_expr: CppExpression,
                                   side: Any = None, other: Any = None,
                                   ctx: Optional[LowerContext] = None
                                   ) -> CppExpression:
    """Walk a ``f2c::ido`` generator into the array value it denotes.

    A generator is a lazy stream with no storage, so it is not an operand of
    an array operator.  ``f2c::to_array`` is the runtime's own
    materialization (``arr::operator=(implied_do)`` uses the same walk);
    every other expression is returned unchanged.

    The walk is FLAT — one value per element — so it yields the right array
    VALUE only at rank one.  For a higher-rank operand the elements are
    exactly the operand's elements in column-major order, so the container
    must take the OPERAND's shape: ``f2c::to_array_like`` copies the dims of
    the array it is given and fills them in that same order.  Without this a
    rank-2 expression compared against a rank-2 array materialized as a
    rank-1 container and no operator matched (measured:
    gap_dg_PR19754_2's ``real(j) /= d`` with 2x2 arrays).
    """
    if isinstance(value_expr, CppFunctionCall) \
            and value_expr.name == _rn("ido"):
        if ctx is not None:
            from src.hir.nodes import HirVariable as _HirVar
            for _cand in (side, other):
                _nm, _rank = _array_operand_ref_and_rank(_cand, ctx)
                if _nm is not None and _rank > 1:
                    # The operand may be a NAME or an ARRAY-VALUED CALL: the
                    # latter is lowered like any other expression, so the
                    # container takes ITS result's shape.
                    _ref = (lower_expr(_nm, ctx) if not isinstance(_nm, str)
                            else (lower_expr(_HirVar(name=_nm), ctx)
                                  or CppVariableRef(name=_nm)))
                    if _ref is None:
                        continue
                    # The reference itself may lower to a GENERATOR (an
                    # array-valued ELEMENTAL call: ``sin(a)``).  A generator
                    # has no extents to copy, so the SHAPE comes from the
                    # array operand the expansion was written over: an
                    # ELEMENTAL call's result has its array operands' shape,
                    # which is why walking in is right HERE and not in
                    # ``_array_operand_ref_and_rank`` (where the call's own
                    # type is the answer to a different question).
                    if isinstance(_ref, CppFunctionCall) \
                            and _ref.name == _rn("ido") \
                            and not isinstance(_nm, str):
                        for _sub in getattr(_nm, 'args', []) or []:
                            _sn, _sr = _array_operand_ref_and_rank(_sub, ctx)
                            if _sn is None or _sr <= 1:
                                continue
                            _sref = (lower_expr(_sn, ctx)
                                     if not isinstance(_sn, str)
                                     else (lower_expr(_HirVar(name=_sn), ctx)
                                           or CppVariableRef(name=_sn)))
                            if _sref is not None and not (
                                    isinstance(_sref, CppFunctionCall)
                                    and _sref.name == _rn("ido")):
                                _ref = _sref
                                break
                        else:
                            _ref = CppFunctionCall(
                                name=_rn("to_array"), args=[_ref],
                                is_intrinsic=True)
                    return CppFunctionCall(name=_rn("to_array_like"),
                                           args=[value_expr, _ref],
                                           is_intrinsic=True)
        return CppFunctionCall(name=_rn("to_array"), args=[value_expr],
                               is_intrinsic=True)
    return value_expr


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
    _elem, _elem_name = _value_container_element(_at.element_type, _tts)
    _m = _array_value_materializer(ea, _elem_name,
                                   len(_at.extents), value_expr, ctx, None,
                                   elem_type=_elem)
    return _m if _m is not None else value_expr


def _value_container_element(elem_type: Any, type_to_string: Any
                             ) -> Tuple[Any, str]:
    """The ELEMENT type a container holding *elem_type*'s values must have.

    An assumed-length CHARACTER (``CppStringType(length=-1)`` — the marker a
    function result carries, not an instantiable type) denotes, as a VALUE,
    the owning runtime-length string ``f2c::fstring_dyn``: that is the object
    every caller-owned result buffer is built as
    (``_lower_char_ret_call``'s ``f2c::retbuf``) and the only element type
    that can hold values of differing run-time widths.  Every other element
    type is used as declared.
    """
    if isinstance(elem_type, CppStringType) and elem_type.length < 0:
        dyn = CppStringType(length=0, deferred=True, char_kind=elem_type.char_kind)
        return dyn, type_to_string(dyn)
    return elem_type, type_to_string(elem_type)


def _narrower_than_int(cpp_type: Any) -> bool:
    """True for an integer kind C++ PROMOTES to ``int`` in an expression.

    F2018 10.1.4 gives a unary operator's result the operand's type and type
    parameters, while C++ applies the integral PROMOTIONS — so ``-x`` on a
    ``f2c_i1``/``f2c_i2`` operand is an ``int`` in the generated C++ even
    though Fortran says the result is still ``INTEGER(1)``/``(2)``.  A
    consumer that deduces its result width from the operand (the runtime's
    ``ishft``) then works at the wrong width: measured ``-1_1`` reached
    ``ishft`` as a 32-bit -1 and answered 2147483647 where a byte gives 127
    (gap_dg_ishft_1).

    Read from the type predicate, not from a rendered name: the same
    structural test every other integer decision in lowering uses.
    """
    from src.cpp_ir.cpp_types import is_integer_cpp_type as _is_int
    return _is_int(cpp_type) and cpp_type.name in ("f2c_i1", "f2c_i2")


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
    if op == "+":
        # Unary plus is the IDENTITY on a numeric value (F2018 10.1.4): it
        # states no operation, so the operand IS the result.  Emitting
        # ``+operand`` was a C++ unary plus, which no array container
        # implements — ``RDA = +S_REAL_SUM_I(RDA)`` (an elemental call's
        # generator) then had no candidate (gap_dg_host_assoc_function_7).
        # Dropping it is the standard's meaning, not a C++ workaround.
        return operand
    if op == "-":
        if isinstance(operand, CppLiteral) and operand.value.isdigit():
            return CppLiteral(value=f"-{operand.value}")
        # A GENERATOR operand (an elemental call over an array) has no
        # storage, so ``-generator`` is not an operand of the whole-array
        # negation — it must first become the array value it denotes, the
        # same materialization the binary operators perform (measured:
        # gap_dg_intrinsic_spread_1's ``-(REAL(bc_4))`` compared against a
        # rank-3 array).
        operand = _materialize_generator_operand(
            operand, expr.operand, None, ctx)
        # The result has the OPERAND's kind (F2018 10.1.4: the result's type
        # and type parameters are those of the operand), but C++ PROMOTES a
        # narrow integer operand to ``int`` — so the kind was lost in the
        # generated expression and a consumer that reads it (a runtime
        # template deducing its result width, ``f2c::ishft``) answered at the
        # WRONG width: ``-1_1`` reached ``ishft`` as a 32-bit -1 and shifted
        # to 2147483647 where a byte gives 127 (gap_dg_ishft_1).  The cast
        # restores a kind the HIR already states; it is needed only for a
        # kind narrower than ``int``, which is exactly where promotion
        # changes it.
        _kind_ct = expr.cpp_type
        if _kind_ct is not None and _narrower_than_int(_kind_ct):
            from src.abi.types import type_to_string as _tts_u
            from src.cpp_ir.expressions import CppStaticCast as _CSCu
            return _CSCu(target_type=_tts_u(_kind_ct),
                         inner=CppUnaryOp(op="-", operand=operand))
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
    # A CONTAINS child's name is a local entity of its host and shadows a
    # host-associated entity of that name (F2018 19.5.4) — the reference to
    # ``x(...)`` in a host that also USE-imports an array ``x`` denotes the
    # child (gap_dg_host_assoc_function_1, PR30746).  ``contained_ident`` is
    # the ONE authority for "this name is an internal procedure", so the two
    # array-shaped branches below must not claim a reference it answers for.
    _contained_child = contained_ident(name, ctx)
    if ext_info is not None and isinstance(ext_info.get("cpp_type"), _CAT) \
            and _contained_child is None:
        args_exprs = [lower_expr(a, ctx) or CppLiteral(value="0") for a in raw_args]
        return _lower_external_module_array(ext_info, args_exprs)

    # ── Array access disguised as function call ──
    if sym and sym.is_array and _contained_child is None:
        return _lower_array_as_call(name, raw_args, ctx)

    # ── USE-rename alias of a module ARRAY ──
    # ``use foo, only: chk_ => chk`` makes ``chk_`` another spelling of the
    # module's array (F2018 11.2.2).  ``sym`` above is the alias's OWN scope
    # entry, and the original name may name an unrelated procedure in the
    # using unit (``chk_`` → ``chk`` here is both the array and a sibling
    # subroutine), so the role is read from the symbol in the module the
    # alias came from — ``module_rename_owner`` records it.
    _alias = (ctx.module_rename_map or {}).get(
        (ctx.file_id or "", (ctx.unit_name or "").lower()),
        {}).get(expr.name.lower())
    if _alias is not None and _contained_child is None:
        _owner = (ctx.module_rename_owner or {}).get(
            (expr.name.lower(), _alias))
        if _owner:
            _osym = ctx.global_symbols.lookup_in_unit(
                _owner, _alias, ctx.file_id or "")
            if _osym is not None and _osym.is_array \
                    and not _osym.is_procedure:
                return _lower_array_as_call(name, raw_args, ctx,
                                            local_name=expr.name.lower())

    # ── Elemental function with array arguments ──
    # ``_has_array_expr_arg`` — not ``_has_array_arg`` — because an argument
    # that IS an array expression is one too: ``S(INT(RDA))`` passes the
    # elementwise conversion's array result, and the scalar predicate saw a
    # call node, called the elemental procedure once with the whole array
    # (measured: ``rda += s_real_sum_2(f2c_arg(f2c::ido(...)))`` — a float
    # added to an array, gap_dg_host_assoc_function_7).  The predicate is the
    # same one the intrinsic path uses, so a user elemental and an intrinsic
    # elemental classify their arguments identically.
    if sym and sym.is_elemental and _has_array_expr_arg(raw_args, ctx):
        return _lower_elemental_expr_call(name, raw_args, ctx,
                                          local_name=expr.name.lower(),
                                          abi_args=list(expr.args or []))

    # ── Derived type constructor (structure constructor) ──
    # ``ctx.struct_types`` is keyed by the C++ struct name, so a source name
    # resolves to it through the ABI authority — a type named like a C library
    # tag (``file_handle``) is keyed escaped.
    from src.abi.mangle import derived_type_name
    if derived_type_name(name) in ctx.struct_types:
        # WHICH struct this constructor builds is the typer's answer, not a
        # second spelling of the source name: a derived type's scope is its
        # scoping unit (F2018 19.1), so a file may declare one spelling in
        # several units and every definition but the survivor is emitted
        # under a unit-derived name.  The expression's resolved type carries
        # that name (``ExprTypeResolutionPass._emitted_type_name``); reading
        # the source spelling here built the SURVIVOR's component list, which
        # is a different type — the initializer then had neither the
        # variables's struct nor its components (measured:
        # gap_dg_transfer_simplify_2, ``mytype_dt_to_integer1 dt1 =
        # mytype{i1}``, which no conversion accepts).
        _ct = getattr(expr, 'cpp_type', None)
        _ctor_name = name
        if isinstance(_ct, CppNamedType) and _ct.name in ctx.struct_types:
            _ctor_name = _ct.name
        # The ORIGINAL actuals go with the binding: a derived type has no
        # callee signature, so the dispatcher's reorder is a no-op for it and
        # ``ordered_component_values`` applies the association itself, ONCE.
        # (Handing it the already-reordered ``expr_args`` as well would apply
        # it twice — and for a type whose name is also a procedure here, the
        # dispatcher's reorder is NOT a no-op, so the two would disagree.)
        return _lower_struct_constructor(
            _ctor_name, _call_args_exprs(expr.args), ctx,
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
                            local_name=expr.name.lower(), node=expr,
                            module_owner=getattr(expr, 'module_owner', ''))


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
    name = resolve_rename(expr.name.lower(), ctx)
    from src.hir.callee_sig import callee_signature as _calsig
    params = (_calsig(ctx, name) or {}).get("params", [])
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
                from src.hir.dim_expr import constant_extent
                return constant_extent(d) or 0
    return 0


def _elemental_array_names(raw_args: List[Optional[HirExpr]],
                           ctx: LowerContext,
                           copies: Optional[set] = None,
                           prelude: Optional[list] = None) -> Dict[int, str]:
    """Materialize every array EXPRESSION actual into a named container.

    An elemental procedure applied to an array expression (F2018 10.1.5)
    needs each operand's ELEMENT, and the expansion spells that element as
    ``<container>(_i)``.  A bare array VARIABLE is its own container; a
    constructor (``["a"]``), an implied-DO and an array-valued call
    (``same(["b"])``) are values Fortran associates through a temporary
    (15.5.5.2), so they are declared once here.  Doing it ONCE also keeps
    the loop-size inquiry and every element access referring to the same
    object instead of building or CALLING the expression twice.

    Returns ``{id(node): container name}``.  A concatenation is not
    materialized — it is elementized structurally (``_elementalize_expr``)
    and only its array operands are.

    ``copies`` is the set of ACTUAL POSITIONS whose dummy is INTENT(IN).
    Such an actual is a value to the callee, so a SECTION among them is
    associated through a temporary (15.5.5.2) and must be copied here — the
    statement-evaluation rule that makes ``x = x([2,3,1,...])`` a permutation
    rather than a smear (F2018 10.2.1.4).  ``prelude`` receives the
    declarations; ``None`` for both means the caller has no statement scope
    and no section is copied.
    """
    from src.hir.nodes import (HirArrayConstructor as _HAC,
                               HirImpliedDo as _HID,
                               HirFunctionCall as _HFC,
                               HirBinaryOp as _HBO,
                               HirCallArg as _HirCallArg,
                               HirVariable as _HirVar)
    names: Dict[int, str] = {}

    def _walk(e: Any) -> None:
        if e is None or id(e) in names:
            return
        if isinstance(e, _HBO) and _is_elemental_op(e.op):
            # An intrinsic operator is ELEMENTAL (F2018 10.1.5), so its
            # operands are evaluated at the same rank and an ARRAY-VALUED
            # subexpression among them must be materialized HERE, or the
            # element-wise walk below hands the whole container to the
            # scalar helper and the loop bound resolves to nothing.  ``//``
            # was the only spelling descended into, which left
            # ``ACHAR(IACHAR(TRANSFER(s, "x", LEN(s))) - c)`` — an arithmetic
            # operand over a rank-one TRANSFER result — with a zero-length
            # generator (measured: gap_dg_achar_4).
            _walk(e.left)
            _walk(e.right)
            return
        if isinstance(e, (_HAC, _HID)):
            value = lower_expr(e, ctx)
            if value is None:
                return
            ref = _materialize_binary_array_operand(e, value, ctx)
            if isinstance(ref, CppVariableRef):
                names[id(e)] = ref.name
            return
        if isinstance(e, _HFC) and not e.is_intrinsic:
            nm = resolve_rename((e.name or "").lower(), ctx)
            if nm in (ctx.array_result_functions or set()):
                value = lower_expr(e, ctx)
                if isinstance(value, CppVariableRef):
                    names[id(e)] = value.name
                elif value is not None:
                    # An array-valued function whose reference lowers to a
                    # CALL (an internal procedure is a lambda, so its result
                    # is a value, not a name).  The array expression is
                    # associated ONCE through a temporary (F2018 15.5.5.2):
                    # without it the element-wise walk handed the whole
                    # result to the element's slot, and the call ran once per
                    # iteration instead of once (measured:
                    # gap_dg_elemental_scalar_args_2's ``foo(i, bar2())``).
                    _ref = _materialize_call_array_value(e, ctx)
                    if isinstance(_ref, CppVariableRef):
                        names[id(e)] = _ref.name
            return
        if isinstance(e, _HFC) and (e.name or "").upper() not in ELEMENTAL_INTRINSICS:
            # An ARRAY-VALUED non-elemental INTRINSIC (``maxloc(a)`` is a
            # rank-one array; ``pack(...)``/``merge(...)`` likewise).  It has
            # no storage an element-wise walk can subscript, so the whole
            # value is materialized ONCE into a named container and the walk
            # reads ``container(_i)`` — the same rule the constructors above
            # follow.  The TYPE is the authority for "this call yields an
            # array" (resolved by ExprTypeResolutionPass), never the name.
            # Measured: ``call set(a(1,1,:), maxloc(a))`` inside an elemental
            # expansion passed the whole rank-one result into the scalar
            # dummy of SET (gap_dg_maxloc_7).
            from src.cpp_ir.cpp_types import CppArrayType as _CArrT
            from src.cpp_ir.expressions import CppVariableRef as _CVR
            if not isinstance(getattr(e, 'cpp_type', None), _CArrT):
                return
            value = _materialize_call_array_value(e, ctx)
            if isinstance(value, _CVR):
                names[id(e)] = value.name
            return
        if isinstance(e, _HFC) and e.is_intrinsic \
                and (e.name or "").upper() in ELEMENTAL_INTRINSICS:
            # A nested ELEMENTAL call is expanded STRUCTURALLY (its element is
            # the scalar helper over its operands' elements), but an ARRAY
            # VALUE among its arguments still has to be materialized here:
            # the expansion's element walk reads ``container(_i)`` and the
            # loop bound reads the same object, and an unmaterialized
            # array-valued call there left the whole container in the scalar
            # slot with a ZERO-length generator (measured: gap_dg_achar_4's
            # ``ACHAR(IACHAR(TRANSFER(s, "x", LEN(s))) - c)``).
            for _a in e.args:
                _walk(_a.expr if isinstance(_a, _HirCallArg) else _a)
            return

    for _pos, a in enumerate(raw_args):
        if isinstance(a, _HirVar) and a.name:
            sym = ctx.global_symbols.get(a.name.lower())
            if sym and sym.is_array and not sym.is_procedure:
                continue  # the variable IS its own container
        # A DEFINED ASSIGNMENT evaluates expr fully before defining any part
        # of the variable (F2018 10.2.1.4 and its NOTE — the rule behind
        # ``x = x([2,3,1,...])`` being a permutation and not a smear).  An
        # ELEMENTAL defined assignment performs the statement element by
        # element, so a SECTION actual that the loop does not write through
        # is read in place while the loop overwrites the array it aliases.
        # Such an actual is a VALUE to the callee, which Fortran associates
        # through a temporary (15.5.5.2), so it is materialized ONCE here.
        # ``copies`` is the caller's answer to "which actuals does this
        # callee's declaration bind as INTENT(IN)" — the only ones a copy
        # cannot rob of a write-back.
        if (prelude is not None and copies is not None and _pos in copies
                and _is_array_section_actual(a, ctx)):
            _val_s = lower_expr(a, ctx)
            if _val_s is not None:
                # A SECTION lowers to a non-owning view (``slice_proxy`` /
                # ``slice_view``); the temporary the statement associates it
                # through is a copy by construction, so it materializes
                # through the runtime's ONE hook — the same
                # ``_section_value_expr`` the descriptor path uses, which
                # also picks the rank-preserving form for a multi-subscript
                # triplet section.
                _val_s = _section_value_expr(_val_s)
                ctx.char_ret_temp_counter += 1
                _t_s = f"_f2c_arr_{ctx.char_ret_temp_counter}"
                _emit_lowering_decl(
                    _t_s, CppFundamentalType("auto", 0), _val_s, ctx, prelude)
                names[id(a)] = _t_s
                continue
        _walk(a)
    return names


def _materialize_call_array_value(e: Any, ctx: LowerContext
                                  ) -> Optional[CppExpression]:
    """Declare the container an ARRAY-VALUED intrinsic call's result is held in.

    The call lowers to a value expression (``f2c::maxloc<f2c_i4>(a)``), and an
    element-wise walk needs an object it can subscript.  The temporary is the
    same ``f2c::arr`` an array actual is associated through (F2018 15.5.5.2),
    declared through ``_array_value_materializer`` — the ONE place that
    spelling lives — using the call's own resolved type for rank and element.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CArrT
    from src.abi.types import type_to_string as _tts
    _at = getattr(e, 'cpp_type', None)
    if not isinstance(_at, _CArrT) or _at.element_type is None:
        return None
    value = lower_expr(e, ctx)
    if value is None:
        return None
    _elem, _elem_name = _value_container_element(_at.element_type, _tts)
    return _array_value_materializer(
        e, _elem_name, len(_at.extents or []), value, ctx, None,
        elem_type=_elem)


def _elementalize_char_ret_call(name: str, expr: Any, ctx: LowerContext,
                                loop_var: CppExpression,
                                names: Optional[Dict[int, str]]
                                ) -> Optional[CppExpression]:
    """One iteration's value of an elemental CHARACTER*(*) call.

    The callee's result is a caller-owned buffer plus a hidden length slot,
    so the value cannot be an ordinary call expression.  The buffer is
    declared at STATEMENT scope (``_emit_lowering_decl`` → ``pending_char_ret``,
    flushed before the enclosing statement) and refilled inside the lambda
    body through a comma expression:

        (f_(buf.data(), f2c_i4(buf.capacity()), <elementized args>), buf)

    The width is the callee's result length specifier rendered against this
    call's own actuals — the same expression ``_lower_char_ret_call`` puts in
    the scalar hidden slot.  ``None`` when that width cannot be rendered: the
    caller then keeps its loud failure instead of a guessed buffer.
    """
    from src.cpp_ir.expressions import CppStaticCast as _CppStaticCast
    _buf = _elemental_char_ret_buffer(name, [a.expr if hasattr(a, 'expr') else a
                                            for a in (expr.args or [])], ctx)
    if _buf is None:
        return None
    _raw = [a.expr if hasattr(a, 'expr') else a for a in (expr.args or [])]
    _call = CppF2CAbiCall(name=name, args=[
        CppDataRef(inner=CppVariableRef(name=_buf)),
        _CppStaticCast(
            inner=CppFunctionCall(name=f"{_buf}.capacity", args=[]),
            target_type=f2c_len_type_name()),
    ] + _elemental_call_args(
        _raw, ctx, loop_var, names,
        (_sig_of(ctx, name) or {}).get("params", []), name),
        mod_name=module_proc_owner(name, ctx))
    return CppCommaExpr(left=_call, right=CppVariableRef(name=_buf))


def _elemental_char_ret_buffer(name: str, raw_args: list,
                               ctx: LowerContext) -> Optional[str]:
    """Declare the buffer an elemental CHARACTER*(*) result is filled into.

    The width is the callee's result length specifier rendered against this
    call's own actuals — the expression the scalar hidden slot carries
    (``_char_ret_result_len_arg``); for an elemental call the actuals are
    arrays, and the runtime's ``f2c::len`` answers an array with its ELEMENT
    width, which is exactly the element the dummy is associated with
    (F2018 10.1.5).  The declaration goes through
    ``_emit_lowering_decl`` → ``pending_char_ret``, so it lands immediately
    before the enclosing statement, where the lambda (and the loop variable
    inside it) can capture it by reference.

    ``None`` when the width cannot be rendered — the caller then keeps the
    loud failure rather than a guessed buffer (the char-len invariant).
    """
    _raw = [a.expr if hasattr(a, 'expr') else a for a in (raw_args or [])]
    _width = _char_ret_result_len_arg(name, _raw, ctx)
    if _width is None:
        return None
    ctx.char_ret_temp_counter += 1
    _tname = f"_f2c_elret_{name}_{ctx.char_ret_temp_counter}"
    _emit_lowering_decl(
        _tname,
        CppStringType(length=0, deferred=True,
                      char_kind=_char_return_kind(ctx, name)),
        CppFunctionCall(name=f2c_retbuf_name(), args=[_width]), ctx, None)
    return _tname


def _elemental_call_args(raw_args: List[Optional[HirExpr]], ctx: LowerContext,
                         loop_var: CppExpression,
                         names: Optional[Dict[int, str]] = None,
                         callee_params: Optional[list] = None,
                         callee_name: str = "",
                         abi_classes: Optional[list] = None) -> list:
    """Build ABI call args: array args indexed by *loop_var*, scalars as-is.

    An argument that is an array EXPRESSION (a nested elemental intrinsic
    over arrays, ``INT(RDA)``) contributes its ELEMENT for this iteration —
    ``_elementalize_expr`` is the one expansion path that produces it, so a
    user elemental call and an intrinsic one scalarize their operands
    identically.  *names* maps an array-expression node (by identity) to the
    container it was materialized into (``_elemental_array_names``).

    A SCALAR actual that is itself a descriptor (a POINTER/ALLOCATABLE, or a
    deferred-length CHARACTER) takes the same two-object split the scalar
    call path applies (F2018 15.5.2.4): ``descriptor_arg_object`` decides by
    the CALLEE's dummy, so *callee_params* is required for such an actual.
    Without it the argument went through ``f2c_arg``, which hands a
    descriptor over by ADDRESS — correct only for a descriptor dummy.  For a
    plain dummy the callee then read the descriptor's first word as the
    value (measured: gap_dg_elemental_optional_args_3, whose
    ``INTEGER, OPTIONAL :: b`` dummy received ``&scalar_ptr`` and computed
    garbage elements).

    The question is asked of the actual's DECLARED object
    (``is_scalar_descriptor_type`` over the symbol's own type), and
    *abi_classes* (``HirCallArg.arg_abi``, index-aligned with *raw_args*) is
    the CALL CLASSIFIER's corroborating answer for a shape the declared type
    does not name — the same authority the statement form's
    ``wrap_call_arg`` consults, so the two call forms cannot disagree.
    """
    from src.hir.nodes import HirVariable as _HirVar
    gs = ctx.global_symbols
    call_args: list = []
    for _idx, a in enumerate(raw_args):
        # A POLYMORPHIC dummy (``class(t)``) takes the tag-carrying descriptor
        # for EVERY element, exactly as it does in the statement form — the
        # classifier's answer is the same one ``wrap_call_arg`` reads.  This
        # path consulted only the ``descriptor`` class, so an ELEMENTAL
        # reference with an ARRAY operand emitted ``f2c_arg(elem)`` — the
        # element's address where the callee binds a two-word descriptor and
        # reads ``data`` from it.  Measured: gap_dg_dependency_53's
        # ``c = plus(c(1), b)``, whose callee ``plus`` declares
        # ``class(t), intent(in) :: lhs, rhs``; both the scalar element and
        # the array operand crossed unwrapped and the callee dereferenced a
        # null ``data`` (SIGSEGV).  Asked BEFORE the two array branches below:
        # an array operand's per-iteration VALUE is still one element, so it
        # needs the same descriptor the scalar element does.
        _abi_cls = (abi_classes[_idx] if abi_classes is not None
                    and _idx < len(abi_classes) else "")
        if _abi_cls in ("class_descriptor", "class_descriptor_tagged"):
            from src.abi.call_lowering import class_descriptor_arg
            # Each arm names a DIFFERENT C++ object (a hand-built element
            # reference or a lowered expression), so the variable is
            # declared at the general type the arms share.
            _elem: Optional[CppExpression]
            if isinstance(a, _HirVar) and a.name:
                _sym = gs.get(a.name.lower())
                if _sym is not None and _sym.is_array:
                    _elem = CppFortranArrayRef(name=a.name, indices=[loop_var])
                else:
                    _elem = lower_expr(a, ctx)
            elif _has_array_expr_arg([a], ctx):
                _elem = _elementalize_expr(a, ctx, loop_var, names)
            else:
                _elem = lower_expr(a, ctx)
            if _elem is not None:
                # ``class_descriptor_arg`` answers in ``CppF2CArg`` already —
                # the wrapper IS the slot, so it is appended rather than
                # wrapped again (a second ``f2c_arg`` took the address of the
                # argument object and emitted ``f2c_arg(f2c_arg(...))``).
                call_args.append(class_descriptor_arg(
                    _elem, ctx.int_width, ctx.real_width,
                    tagged=(_abi_cls == "class_descriptor_tagged"),
                    actual_cpp_type=getattr(a, 'cpp_type', None)))
                continue
        if isinstance(a, _HirVar) and a.name:
            sym = gs.get(a.name.lower())
            if sym and sym.is_array:
                # The per-iteration element of a FINITE POLYMORPHIC array
                # (``class(t) :: v(:)``) is that array's element descriptor
                # (``poly_array::element_as<t>``).  A dummy that is not
                # polymorphic associates with the element OBJECT, so the slot
                # is the designated object — the same rule the statement form
                # states through ``descriptor_arg_object``.  ``f2c_arg`` on
                # the descriptor object handed the callee the descriptor's
                # own first word (measured: gap_dg_class_to_type_2's elemental
                # ``subpr_elem`` loop wrote the tag instead of ``x%i``).
                from src.cpp_ir.cpp_types import CppArrayType as _CAel, \
                    CppTemplateType as _CTel, KIND_CLASS_DESC as _KCDel
                _st = getattr(sym, 'cpp_type', None)
                if isinstance(_st, _CAel) and isinstance(_st.element_type,
                                                         _CTel) \
                        and _st.element_type.kind == _KCDel:
                    from src.hir.nodes import HirArrayRef as _HARel
                    from src.abi.call_lowering import descriptor_arg_object
                    from src.cpp_ir.expressions import CppVariableRef as _CVR
                    _pel = lower_expr(_HARel(name=a.name, indices=[loop_var]),
                                      ctx)
                    if _pel is not None:
                        call_args.append(descriptor_arg_object(
                            _pel, False))
                        continue
                call_args.append(CppF2CArg(
                    inner=CppFortranArrayRef(name=a.name, indices=[loop_var]),
                    int_width=ctx.int_width, real_width=ctx.real_width))
                continue
        if _has_array_expr_arg([a], ctx):
            call_args.append(CppF2CArg(
                inner=_elementalize_expr(a, ctx, loop_var, names),
                int_width=ctx.int_width, real_width=ctx.real_width))
            continue
        lowered = lower_expr(a, ctx)
        if lowered is None:
            # No expression at this position is an OMITTED OPTIONAL actual
            # (the keyword reorder leaves the slot in place so every later
            # actual keeps its own, F2018 15.5.2.12).  Its slot is a bare
            # null pointer — the same spelling ``wrap_call_arg``'s ``omitted``
            # arm emits.  ``f2c_arg()`` has no overload: the wrapper needs a
            # VALUE to take the address of (measured:
            # gap_dg_elemental_optional_args_7's ``five(a, nonopt2=i,
            # opt2=opt)``, whose absent ``opt1`` slot emitted ``f2c_arg()``).
            call_args.append(CppLiteral(value="nullptr"))
            continue
        _params = callee_params
        if _params is None and callee_name:
            _params = (_sig_of(ctx, callee_name) or {}).get(
                "params", [])
        _is_descriptor_actual = bool(
            abi_classes is not None and _idx < len(abi_classes)
            and abi_classes[_idx] == "descriptor")
        if not _is_descriptor_actual and _params and _idx < len(_params):
            # The DESCRIPTOR question is about the actual's DECLARED object
            # (``scalar_ptr<T>`` / ``fortran_char``), not the value type its
            # reference carries — the same distinction the call classifier
            # draws, so the same helper answers it.
            from src.lowering.call_hir import _call_arg_declared_type
            _is_descriptor_actual = is_scalar_descriptor_type(
                _call_arg_declared_type(a, ctx))
        if _is_descriptor_actual:
            from src.abi.call_lowering import descriptor_arg_object
            from src.lowering.call_hir import _callee_param_is_descriptor
            call_args.append(descriptor_arg_object(
                lowered,
                _callee_param_is_descriptor(_params or [], _idx, ctx,
                                            callee_name)))
            continue
        call_args.append(CppF2CArg(inner=lowered, int_width=ctx.int_width, real_width=ctx.real_width))
    return call_args


def _lower_intrinsic_elemental_call(c_name: str, raw_args: list,
                                    ctx: LowerContext,
                                    intrinsic_name: str = "") -> CppExpression:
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
    # Array-expression actuals (a constructor, an implied-DO, an array-valued
    # call) are declared ONCE as named containers — the same map the user
    # elemental expansion builds, so the loop bound and every element access
    # read one object.  Without it ``index(s, 'x', [.false., .true.])``
    # passed the whole constructor to the scalar overload and the loop bound
    # was 0 (measured: gap_dg_index_3).
    _operand_names = _elemental_array_names(raw_args, ctx)
    array_size = _elemental_loop_size_expr(raw_args, ctx, _operand_names)
    call_args = [_elementalize_expr(a, ctx, loop_var, _operand_names)
                 for a in raw_args]
    call_expr: CppExpression = CppFunctionCall(
        name=c_name, args=call_args, is_intrinsic=True)
    # A conversion's width goes on the LAMBDA BODY — this function renders
    # `c_name(args)` without knowing whether an argument is an array, so the
    # cast must be applied to the scalar element the body produces, never to
    # the f2c::ido expansion it returns (which is not convertible).
    call_expr = _conversion_result_cast(
        _conversion_fortran_name(c_name),
        raw_args[0] if raw_args else None, ctx, call_expr)
    # A FIXED-LENGTH CHARACTER result (``CHAR``/``ACHAR``, LEN one) is a
    # CHARACTER VALUE, and the array this expansion builds must hold THAT —
    # the runtime's one-character string — not the bare ``char`` its SCALAR
    # spelling uses.  An array of ``char`` is not an array of CHARACTER: it
    # matched no MERGE overload against the ``f2c::arr<fstring<1>, 1>``
    # another CHARACTER operand produces (measured: gap_dg_achar_4).  The
    # table is ``intrinsics.CHARACTER_RESULT_INTRINSICS``'s fixed-length
    # half — the same authority ``_is_fixed_len_char_call`` reads for the
    # concatenation path.
    if intrinsic_name:
        from src.intrinsics import CHARACTER_RESULT_INTRINSICS as _CRI
        _len = _CRI.get(intrinsic_name.upper())
        if _len:
            from src.type_mapping import fstring_type_name as _fstn
            call_expr = CppFunctionCall(name=_fstn(_len), args=[call_expr],
                                        is_intrinsic=True)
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


def _is_elemental_op(op: str) -> bool:
    """True for an intrinsic OPERATOR whose result is element-wise.

    F2018 10.1.5: the intrinsic operators apply element by element, so an
    expression written over an array operand is itself an array expression —
    ``FLOOR(a / b)`` has an array actual, and the element-wise expansion must
    be able to see it.  Comparisons and the logical operators are excluded
    because they produce a LOGICAL array rather than a value array, which no
    arithmetic expansion consumes.
    """
    return op in ("//", "+", "-", "*", "/", "**")


#: Operator spellings whose RESULT is LOGICAL (F2018 10.1.5 / 10.1.6).  The
#: complement of ``_is_elemental_op``'s value operators: these are elemental
#: too, but a LOGICAL array where the arithmetic expansion wants a value one,
#: so only a LOGICAL-array consumer (a WHERE mask) expands them element-wise.
_LOGICAL_RESULT_OPS = frozenset({
    ".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
    "==", "!=", "<", "<=", ">", ">=", "/=",
    ".AND.", ".OR.", ".EQV.", ".NEQV.",
})


def is_logical_result_op(op: str) -> bool:
    """True when *op* produces a LOGICAL, element-wise over array operands."""
    return str(op).strip().upper() in _LOGICAL_RESULT_OPS


def symbol_is_array(sym: Any) -> bool:
    """Whether a symbol denotes an ARRAY, as either layer states it.

    ``f2c::ptr_array<T>`` IS an array (the rank-1 array API every intrinsic
    in this runtime is written against): the DECLARATION pass clears
    ``is_array``/``dimensions`` once it wraps an F90 array pointer in that
    container (it is self-contained), so the structured container kind is the
    remaining authority for it.  ONE predicate, shared by every lowering site
    that asks the question, so a section base and an elemental actual cannot
    disagree about whether the same object is an array.
    """
    if sym is None or sym.is_procedure:
        return False
    if sym.is_array:
        return True
    ct = getattr(sym, 'cpp_type', None)
    return isinstance(ct, CppTemplateType) and ct.kind == KIND_PTR_ARRAY


def _has_array_expr_arg(raw_args: List[Any], ctx: LowerContext) -> bool:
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
                               HirCallArg as _HirCallArg,
                               HirArrayConstructor as _HAC,
                               HirImpliedDo as _HID,
                               HirBinaryOp as _HBO)
    gs = ctx.global_symbols
    _sym_is_array = symbol_is_array

    def _is_array_expr(e: Any) -> bool:
        from src.cpp_ir.cpp_types import CppArrayType as _CArrM
        if isinstance(e, _HirVar) and e.name:
            sym = gs.get(e.name.lower())
            if sym is not None:
                return _sym_is_array(sym)
            # A name with NO symbol of its own — a SELECT TYPE associate name
            # is the construction's minted designator — is answered by the
            # typed HIR, which is where its declared shape lives: inside the
            # branch the name denotes the guard's view of the selector, and
            # over an array selector that view IS an array.  Reading the
            # symbol table alone classified it as a scalar, so ``int(p)`` on a
            # ``class(*), dimension(:)`` associate name emitted a scalar cast
            # of the whole container instead of elementizing it (measured:
            # gap_dg_pointer_array_8).
            return isinstance(getattr(e, 'cpp_type', None), _CArrM)
        from src.hir.nodes import HirMemberAccess as _HM
        if isinstance(e, _HM):
            # A derived-type COMPONENT that is an array (``x%text``) is an
            # array expression like any other; its shape is recorded in the
            # typed HIR, which is the authority every other array question
            # reads (measured: gap_dg_associate_27's
            # ``len_trim(x%text)`` never expanded and handed the whole
            # container to the scalar helper).
            #
            # A PART REFERENCE (``a%c`` of an array ``a``, F2018 9.7.2) is an
            # array for the same reason and by the same authority: the flag
            # ExprTypeResolutionPass records is what the lowering already
            # reads to spell it, so asking the component's own type (a
            # scalar) here would classify the very reference that pass called
            # an array as a scalar (measured: gap_dg_char_array_arg_1's
            # ``" "//obstyp(:)%name``, whose ``//`` then picked the
            # std::string ``+``).
            return (bool(getattr(e, 'part_ref_of_array', False))
                    or isinstance(getattr(e, 'cpp_type', None), _CArrM))
        from src.hir.nodes import HirArrayRef as _HAR
        if isinstance(e, _HAR):
            # A SECTION (``words(5:6)``) is an array expression and an
            # element reference (``words(5)``) is a scalar (F2018 9.5.3.2);
            # the subscript FORMS are what tell them apart.  Without this
            # branch a section actual never reached an elemental expansion,
            # so ``len_trim(words(5:6))`` handed the whole slice_proxy to the
            # scalar helper (measured: gap_dg_char_length_5).  The VECTOR
            # subscript is the third form and the same answer (F2018 9.5.3.3
            # groups it with the triplet as an array section), so the shared
            # predicate — which also reads a subscript's ARRAY type — states
            # it here rather than a second spelling test.
            return _is_array_section_actual(e, ctx)
        from src.hir.nodes import HirSubstringRef as _HSR
        if isinstance(e, _HSR):
            # A SECTION is an ARRAY (F2018 9.5.3.2), but a SUBSTRING is a
            # scalar CHARACTER value (9.4.2) — and the two share one node
            # kind.  The BASE decides which: a range applied to a CHARACTER
            # value (``'ab'(i:i)``, ``(a//b)(1:3)`` — ``target`` set, no
            # name) or to a scalar CHARACTER variable is a substring; the
            # same range on an ARRAY base is a section.  The base's declared
            # shape is the authority (the symbol table), never the presence
            # of a range: treating every ranged reference as an array handed
            # two ``std::string`` values to the array-concatenation helper
            # (measured: gap_dg_char_cshift_2's ``'ab'(i1:i1) // ...``,
            # "no matching function for call to concat_arrays(std::string,
            # std::string)").
            if e.target is not None and not e.name:
                return False
            sym = gs.get((e.name or "").lower()) if e.name else None
            if sym is not None and not _sym_is_array(sym):
                return False
            return _is_array_section_actual(e, ctx)
        if isinstance(e, (_HAC, _HID)):
            # A constructor (``["a"]``) / implied-DO is an ARRAY VALUE
            # (F2018 R769) — an array expression with no storage of its own.
            return True
        if isinstance(e, _HBO) and _is_elemental_op(e.op):
            # An intrinsic OPERATOR is elemental (F2018 10.1.5): the result
            # is an array exactly when an operand is — ``//`` concatenates,
            # and the arithmetic four combine element by element with the usual
            # type promotion.
            return (_is_array_expr(e.left) or _is_array_expr(e.right))
        if isinstance(e, _HFC):
            if e.is_intrinsic and (e.name or "").upper() in ELEMENTAL_INTRINSICS:
                return any(_is_array_expr(a.expr if isinstance(a, _HirCallArg) else a)
                           for a in e.args)
            if not e.is_intrinsic:
                # An ELEMENTAL procedure is elemental whoever declares it —
                # F2018 15.8.2 makes no distinction between an intrinsic and
                # a user's ELEMENTAL function — so a reference whose actuals
                # are array expressions denotes an array too.  Without this a
                # NESTED user elemental call was a SCALAR to its caller:
                # ``elem2(elem(y), elem(y))`` became a scalar call with two
                # generators as actuals, so the outer expansion (and the
                # finalization of its result) never happened (measured:
                # gap_dg_finalize_55).
                _csym = gs.get(resolve_rename((e.name or "").lower(), ctx))
                if _csym is not None and getattr(_csym, 'is_elemental', False):
                    return any(_is_array_expr(
                        a.expr if isinstance(a, _HirCallArg) else a)
                        for a in e.args)
                # An ARRAY-VALUED user function's reference is an array
                # expression: ``same(["b"])`` (ArrayResultPass is the
                # authority for which functions those are).
                nm = resolve_rename((e.name or "").lower(), ctx)
                if nm in (ctx.array_result_functions or set()):
                    return True
            # Any OTHER call whose resolved type is an array — ``maxloc(a)``,
            # ``pack(...)``, a generic transform.  The TYPE is the authority
            # (ExprTypeResolutionPass), never a per-intrinsic name list: an
            # unlisted array-valued intrinsic would otherwise be handed to an
            # elemental expansion as a scalar (measured: gap_dg_maxloc_7's
            # ``call set(a(1,1,:), maxloc(a))``).
            from src.cpp_ir.cpp_types import CppArrayType as _CArrE
            return isinstance(getattr(e, 'cpp_type', None), _CArrE)
        return False

    return any(_is_array_expr(a) for a in raw_args)



def _loop_var_name(loop_var: CppExpression) -> str:
    """The C++ identifier an element-wise expansion's index is spelled with.

    ``_elementalize_expr`` builds HIR subscripts for the elements it cannot
    write directly (a section, a vector-subscripted actual), and those go
    through ``_lower_array_ref`` as ordinary names.  The name must be the
    CALLER's loop variable, not a fixed ``_i``: an elemental expansion inside
    a WHERE body runs on ``_f2c_wi``, and synthesizing ``_i`` there emitted a
    subscript of a variable that does not exist in that scope (measured:
    gap_dg_where_1's ``uda1r(_i - 1 + 2)``).  A non-variable loop expression
    (a literal, a call) keeps the historical ``_i``: only a name can be
    spelled into HIR.
    """
    from src.cpp_ir.expressions import CppVariableRef as _CVR
    if isinstance(loop_var, _CVR) and loop_var.name:
        return loop_var.name
    return "_i"


def _elementalize_expr(expr: Optional[HirExpr], ctx: LowerContext,
                       loop_var: CppExpression,
                       names: Optional[Dict[int, str]] = None) -> CppExpression:
    """Element-wise scalar form of an array expression.

    Array leaves are subscripted by *loop_var* (``d`` → ``d(_i)``, routed
    through ``_lower_array_ref`` so module arrays render the mangled
    ``F2C_ABI_MODULE`` symbol) and nested elemental intrinsic calls recurse
    (``SQRT(ABS(d))`` → ``std::sqrt(f2c::abs(d(_i)))``).  Non-array operands
    keep their normal lowering.  Elemental semantics are the authority
    (铁律 0): this is the single expansion path for every elemental
    intrinsic with array args.

    *names* is the materialization map from ``_elemental_array_names``: an
    array EXPRESSION that is not a bare variable — a constructor
    (``["a"]``), an array-valued call (``same(["b"])``) — was declared as a
    named container, and its element is that container's ``(_i)``.  A
    concatenation is elemental too (F2018 10.1.5): its element is the
    concatenation of its operands' elements, a scalar operand expanding.
    """
    from src.hir.nodes import (HirVariable as _HirVar, HirFunctionCall as _HFC,
                               HirArrayRef as _HirArrRef,
                               HirCallArg as _HirCallArg,
                               HirUnaryOp as _HirUnOp,
                               HirBinaryOp as _HirBinOp)
    gs = ctx.global_symbols
    if expr is None:
        # No operand (an elided optional positional slot): the element is the
        # same empty default the scalar path gives a missing argument.
        return CppLiteral(value="")
    if names and id(expr) in names:
        return CppFortranArrayRef(name=names[id(expr)], indices=[loop_var])
    if isinstance(expr, _HirBinOp) and expr.op == "//":
        # ``//`` is elemental: rank comes from the array operands and a
        # scalar operand is expanded (F2018 10.1.5).  The element is the
        # scalar concatenation of the operand elements, rendered through the
        # same folder the scalar path uses (it wraps a bare string literal
        # in ``std::string`` so ``const char* + fstring`` resolves).
        from src.cpp_ir.transform import (
            constant_fold_string_concat as _cfsc)
        _l = _elementalize_expr(expr.left, ctx, loop_var, names)
        _r = _elementalize_expr(expr.right, ctx, loop_var, names)
        _folded = _cfsc(_l, _r, "//")
        return _folded if _folded is not None \
            else CppBinaryOp(left=_l, op=" + ", right=_r)
    if isinstance(expr, _HirBinOp) and _is_elemental_op(expr.op) \
            and _has_array_expr_arg([expr.left, expr.right], ctx):
        # An arithmetic operator over an array operand is element-wise
        # (F2018 10.1.5), so its element is the operator applied to the
        # operands' elements.  C++'s own arithmetic on the scalar elements
        # performs the same promotion Fortran's type rules ask for (the
        # whole-array operators in array_v2.h use ``std::common_type_t`` for
        # exactly that reason), so no explicit conversion belongs here.
        _el = _elementalize_expr(expr.left, ctx, loop_var, names)
        _er = _elementalize_expr(expr.right, ctx, loop_var, names)
        if expr.op == "**":
            # POWER is not a C++ operator: the scalar path spells it as the
            # runtime's ``pow`` (``_lower_binary_op``), and the element of an
            # array power is that same call over the operand elements.
            # Falling through to the operator map had no entry for ``**`` and
            # defaulted to ``+`` — ``b = a ** 2`` inside a WHERE emitted
            # ``a + 2`` (measured: where_construct).
            return CppFunctionCall(name=_rn("pow"), args=[_el, _er],
                                   is_intrinsic=True)
        return CppBinaryOp(left=_el, op=_FORTRAN_OP_MAP.get(expr.op, " + "),
                           right=_er)
    if isinstance(expr, _HirUnOp) and expr.operand is not None \
            and _has_array_expr_arg([expr.operand], ctx):
        # A UNARY operator is elemental too (F2018 10.1.5), so
        # ``-a`` / ``.NOT. m`` over an array is an array whose element is the
        # operator applied to the operand's element.  Without this branch the
        # expression reached the whole-array lowering and one element was
        # assigned the WHOLE array (measured: ``where_construct``'s
        # ``elsewhere (a < 0) b = -a``).
        return CppUnaryOp(op=expr.op,
                          operand=_elementalize_expr(expr.operand, ctx,
                                                     loop_var, names))
    if isinstance(expr, _HFC) and not expr.is_intrinsic:
        _nm = resolve_rename((expr.name or "").lower(), ctx)
        _esym = gs.get(_nm)
        _raw_args: List[Optional[HirExpr]] = [
            getattr(a, 'expr', None) or a  # type: ignore[misc]
            for a in (expr.args or [])]
        if _esym is not None and getattr(_esym, 'is_elemental', False) \
                and _has_array_expr_arg(_raw_args, ctx):
            # A NESTED user ELEMENTAL reference over array operands is an
            # array expression itself (F2018 15.8.2 — elemental semantics
            # make no distinction between an intrinsic and a user's
            # ELEMENTAL function), so its ELEMENT is that same call applied
            # to the operands' elements.  Without this branch the reference
            # fell through to the whole-array lowering and each iteration's
            # value became a GENERATOR over the whole array
            # (``elem2(elem(y), elem(y))`` inside an expansion emitted two
            # nested ``f2c::ido`` calls as actuals — measured:
            # gap_dg_finalize_55).
            _eparams = (_sig_of(ctx, _nm) or {}).get("params", [])
            _eargs = _elemental_call_args(
                _raw_args, ctx, loop_var, names, _eparams, _nm,
                abi_classes=[getattr(a, 'arg_abi', '') or ''
                             for a in (expr.args or [])])
            _append_elemental_char_lengths(_eargs, _nm, ctx)
            from src.lowering.call_hir import _pad_call_args as _pca2
            _eargs = _pca2(_eargs, len(_raw_args), _nm, ctx, _eparams)
            _child = contained_ident(_nm, ctx)
            if _child is not None:
                return CppFunctionCall(name=_child, args=_eargs)
            return CppF2CAbiCall(
                name=_nm, args=_eargs,
                mod_name=module_proc_owner(expr.name or _nm, ctx),
                symbol=call_symbol_override(_nm, ctx))
        if _nm in (ctx.assumed_char_returns or set()):
            # A CHARACTER*(*) elemental result: its value is a buffer the
            # CALL SITE owns, so the buffer must be materialized once for
            # the whole expansion and REFILLED per iteration.  The
            # statement-scope mechanism (``pending_char_ret``) declares the
            # object but flushes the CALL before the enclosing statement —
            # where the loop variable ``_i`` is not bound — so the call has
            # to travel inside the lambda body.  A comma expression
            # (``(call, buffer)``) is that nesting in pure expression form:
            # the void call runs in the iteration, and the expression's
            # value is the buffer copied out.  Width is the same
            # specification expression the scalar ABI evaluates at entry
            # (``_char_ret_result_len_arg``), so one buffer serves the loop.
            _built = _elementalize_char_ret_call(_nm, expr, ctx, loop_var, names)
            if _built is not None:
                return _built
    if isinstance(expr, _HirVar) and expr.name:
        sym = gs.get(expr.name.lower())
        # ``symbol_is_array`` is the ONE statement of "is this an array"
        # (the declaration pass clears ``is_array`` once it wraps a pointer
        # in ``ptr_array``, so the flag alone called an array pointer a
        # scalar and its element stayed the whole container — measured:
        # gap_dg_pointer_array_6's ``int(v_pointer)``).
        if symbol_is_array(sym):
            # The k-th ELEMENT of the array, at the object's OWN bounds: the
            # loop variable runs 1..COUNT (the standard's element order), and
            # a declaration may place element 1 at a non-unity lower bound
            # (``character(5) :: words(5:8)``).  Subscripting with ``_i``
            # alone read slot ``1 - lb`` — outside the storage — and the
            # walk then reduced over garbage (measured: gap_dg_char_length_5,
            # ``sum(len_trim(words))`` over ``words(5:8)``).
            _lb_h: Any = None
            _dims = getattr(sym, 'dimensions', None) or []
            if _dims and getattr(_dims[0], 'lower', None) is not None:
                _lb_h = _dims[0].lower
            if _lb_h is not None and _lb_h != 1:
                from src.hir.nodes import HirLiteral as _HL3, HirBinaryOp as _HB3
                _lv_n = _loop_var_name(loop_var)
                _idx_h = _HB3(op="+",
                              left=_HB3(op="-", left=_HirVar(name=_lv_n),
                                        right=_HL3(value=1,
                                                   lit_type="INTEGER")),
                              right=_HL3(value=int(_lb_h),
                                         lit_type="INTEGER"))
                ref = _HirArrRef(name=expr.name, indices=[_idx_h])
            else:
                ref = _HirArrRef(name=expr.name,
                                 indices=[_HirVar(name=_loop_var_name(loop_var))])
            return _lower_array_ref(ref, ctx)
        if sym is None:
            # A name with NO symbol of its own — a SELECT TYPE associate name
            # is the construction's minted designator — denotes the array its
            # typed HIR says it is (the binding gives it the guard's view of
            # the selector).  Its element is that name's own 1-based accessor.
            from src.cpp_ir.cpp_types import CppArrayType as _CArrEL
            if isinstance(getattr(expr, 'cpp_type', None), _CArrEL):
                return CppFortranArrayRef(
                    name=_safe_array_name(expr.name), indices=[loop_var])
        return lower_expr(expr, ctx) or CppLiteral(value="0")
    from src.cpp_ir.cpp_types import CppArrayType as _CArrME
    from src.cpp_ir.expressions import CppMemberAccess as _CMem
    from src.hir.nodes import HirMemberAccess as _HMA
    if isinstance(expr, _HMA) \
            and isinstance(getattr(expr, 'cpp_type', None), _CArrME):
        # The ELEMENT of an array component: ``x%text`` → ``x.text(_i)``, the
        # same access the scalar member path emits, with the loop variable
        # supplying the subscript (the member container exposes operator()).
        #
        # A component SECTION (``t%d(:,1)``) is the same question with one
        # answered subscript already in place: its k-th element is the
        # section with its RANGED subscript replaced by the loop variable —
        # exactly the rewrite the ``HirArrayRef`` section arm below performs.
        # Without it the lowered SECTION came back unchanged, so every
        # iteration handed the callee the whole column and no element was
        # ever written (measured: gap_dg_dependency_25's
        # ``Table%RealData(:,1) = Table%RealData(:,1) * CENTIMETER``, whose
        # loop body was ``assign(whole_column, whole_column * cm)``).
        _rng_m = [k for k, ix in enumerate(expr.indices or [])
                  if isinstance(ix, (list, tuple))]
        if len(_rng_m) == 1:
            _k_m = _rng_m[0]
            _idx_m: List[Any] = list(expr.indices)
            _idx_m[_k_m] = _HirVar(name=_loop_var_name(loop_var))
            import copy as _cp_m
            _mm = _cp_m.copy(expr)
            _mm.indices = _idx_m
            _lowered = lower_expr(_mm, ctx)
            if _lowered is not None:
                return _lowered
        _mem = lower_expr(expr, ctx)
        if isinstance(_mem, _CMem):
            import copy as _copy
            _m2 = _copy.copy(_mem)
            _m2.indices = [loop_var]
            return _m2
        if _is_part_ref_value(_mem):
            # A WHOLE-ARRAY PART REFERENCE over an array base (``z%re`` of a
            # COMPLEX array, ``a%c`` of a derived-type array) does not lower
            # to a member of a container: it lowers to the runtime's
            # ``part_ref`` VIEW, whose ``flat_elem`` is the element walk
            # (F2018 9.7.2/10.1.6).  Emitting the view itself inside the
            # expansion's lambda made one iteration's value the WHOLE array,
            # so the scalar intrinsic could not consume it (measured:
            # gap_dg_allocate_with_source_28's ``nint(cmp% re)``, where
            # ``f2c::nint`` then compared an ``arr<f2c_c8,1>`` against 0).
            # ``flat_elem`` is 0-based, the loop variable is 1-based.
            return CppMethodCall(
                target=_mem, method="flat_elem",
                args=[CppBinaryOp(left=loop_var, op=" - ",
                                  right=CppLiteral(value="1",
                                                   lit_type="INTEGER"))])
        return _mem or CppLiteral(value="0")
    if _is_array_section_actual(expr, ctx):
        # A SECTION actual has no storage the callee can be handed as a
        # whole (F2018 9.5.3.2), but it is addressable ELEMENT BY ELEMENT —
        # and for an INTENT(OUT)/INOUT dummy that write-through is the whole
        # point: a copy-in temporary would drop the writes (measured:
        # ``call set(a(1,1,:), maxloc(a))`` for an elemental SET bound a
        # scalar reference to the section object and SEGV'd).  So the element
        # is the section with its ONE ranged subscript replaced by the loop
        # variable — the same rewrite ``_lower_array_slice_loops`` makes with
        # its own loop variable, expressed in HIR.
        from src.hir.nodes import HirArrayRef as _HAR2
        from src.hir.nodes import HirSubstringRef as _HSRs
        if isinstance(expr, _HAR2):
            _ranged = [k for k, ix in enumerate(expr.indices or [])
                       if isinstance(ix, (list, tuple))]
            if len(_ranged) == 1:
                _k = _ranged[0]
                _new_idx: List[Any] = list(expr.indices)
                _new_idx[_k] = _HirVar(name=_loop_var_name(loop_var))
                return _lower_array_ref(
                    _HAR2(name=expr.name, indices=_new_idx), ctx)
            if len(_ranged) >= 2:
                # A section of rank two or more: its k-th ELEMENT in the
                # standard's element order is the runtime section object's
                # own flat element (``arrs_section::flat_elem`` walks the
                # same _off/_step odometer ``operator()`` does, so a reversed
                # or strided section stays addressable).  Elementizing only
                # a ONE-dimension section left a rank-2 section crossing as
                # ONE value into a scalar dummy (measured:
                # gap_dg_elemental_subroutine_3's ``z(:, 3:2:-1)``).
                _whole2 = lower_expr(expr, ctx)
                if _whole2 is not None:
                    return CppMethodCall(
                        target=_whole2, method="flat_elem",
                        args=[CppBinaryOp(left=loop_var, op=" - ",
                                          right=CppLiteral(value="1",
                                                           lit_type="INTEGER"))])
            # A VECTOR-SUBSCRIPTED actual (``p(p(k_lev:))``, F2018 9.5.3.3)
            # is one of these sections too, and its element is the k-th
            # SELECTED element.  The runtime states that access once —
            # ``vector_subscript_at(a, k, <selectors>)`` — so the gather, the
            # scatter and this element walk read one odometer.  Without it the
            # whole gather was handed to the scalar dummy at every iteration
            # (measured: gap_dg_elemental_subroutine_7's
            # ``call tq_tvgh(q(k_lev:), (p(p(k_lev:))))``).
            from src.cpp_ir.cpp_types import CppArrayType as _CATvec
            if any(isinstance(getattr(ix, 'cpp_type', None), _CATvec)
                   for ix in (expr.indices or [])):
                _whole = lower_expr(expr, ctx)
                if isinstance(_whole, CppFunctionCall) and _whole.args:
                    return CppFunctionCall(
                        name=_rn("VECTOR_SUBSCRIPT_AT"),
                        args=[_whole.args[0], loop_var]
                             + list(_whole.args[1:]))
            return lower_expr(expr, ctx) or CppLiteral(value="0")

        if isinstance(expr, _HSRs):
            if _is_elem_substr_section(expr):
                # ``a(:)(i:i)`` — an ARRAY of substrings (F2018 R918): the
                # subscripts select the ELEMENTS and ``start``/``end`` are the
                # SUBSTRING range applied to each of them.  Its k-th element
                # is therefore the substring of the section's k-th element,
                # built as HIR so it lowers through the same element-substring
                # path a plain ``a(1)(i:i)`` read uses.  Reading ``start``/
                # ``end`` as the element range emitted ``a(_i - 1 + i)`` — the
                # first element's characters at the wrong index, and with the
                # section's element count replaced by the substring width
                # (measured: gap_dg_deferred_character_8's
                # ``b(:)(i:i) = char(ichar(a(:)(i:i)) + 4)``).
                _elsec = _elem_substr_section_element(expr, ctx, loop_var)
                if _elsec is not None:
                    return _elsec
                # Shapes whose element selection is not a subscript list on
                # this node (a member chain, a vector subscript): the element
                # is the section VALUE's k-th element — the same ``flat_elem``
                # spelling the rank-N section branch above emits.
                _whole_s = lower_expr(expr, ctx)
                if _whole_s is not None:
                    return CppMethodCall(
                        target=_whole_s, method="flat_elem",
                        args=[CppBinaryOp(left=loop_var, op=" - ",
                                          right=CppLiteral(value="1",
                                                           lit_type="INTEGER"))])
                return CppLiteral(value="0")
            # The rank-1 section spelling: its k-th element is the base
            # array's element ``start + (k-1)*step`` (F2018 9.5.3.2), with k
            # the loop variable.  Built as HIR so it goes through the SAME
            # array-element path every other subscript does.
            from src.hir.nodes import HirLiteral as _HL2, HirBinaryOp as _HB2
            # An ELIDED lower bound is the BASE's own first subscript, never
            # a fabricated 1 (F2018 9.5.3.2): ``a(:)`` on ``a(0:3)`` starts at
            # 0.  The authority is the same one ``_lower_substring_ref``
            # reads — the declared dim when it has a constant lower bound,
            # otherwise the array object itself (an ALLOCATABLE's or an
            # assumed-shape dummy's bound is a run-time fact).  Measured:
            # ``call elem(a(:), b)`` with ``a(0:3)`` walked ``a(1..4)``.
            _sym_h = ctx.global_symbols.get((expr.name or "").lower())
            _d0_h = (_sym_h.dimensions[0]
                     if _sym_h is not None and _sym_h.dimensions else None)
            if expr.start is not None:
                _lo_h: Any = expr.start
            elif _d0_h is not None \
                    and isinstance(getattr(_d0_h, 'lower', None), int):
                _lo_h = _HL2(value=_d0_h.lower, lit_type="INTEGER")
            else:
                from src.hir.nodes import (
                    HirFunctionCall as _HFC2, HirCallArg as _HCA2)
                _lo_h = _HFC2(
                    name="lbound", is_intrinsic=True,
                    args=[_HCA2(expr=_HirVar(name=expr.name)),
                          _HCA2(expr=_HL2(value=1, lit_type="INTEGER"))])
            _off_h: Any = _HB2(op="-",
                               left=_HirVar(name=_loop_var_name(loop_var)),
                               right=_HL2(value=1, lit_type="INTEGER"))
            if expr.step is not None and not _is_literal_one(expr.step):
                _off_h = _HB2(op="*", left=_off_h, right=expr.step)
            _idx_h2: Any = _HB2(op="+", left=_off_h, right=_lo_h)
            return _lower_array_ref(
                _HAR2(name=expr.name, indices=[_idx_h2]), ctx)
        return lower_expr(expr, ctx) or CppLiteral(value="0")
    if isinstance(expr, _HFC) and expr.is_intrinsic:
        name_u = (expr.name or "").upper()
        if name_u in ELEMENTAL_INTRINSICS \
                and _has_array_expr_arg(
                    [a.expr if isinstance(a, _HirCallArg) else a
                     for a in expr.args], ctx):
            # The runtime NAME comes from the one authority — a table entry
            # may carry a ``{w}`` placeholder for the file's default kind
            # (``INT`` → ``static_cast<f2c_i{w}>``), which must be resolved
            # here exactly as the scalar path resolves it; reading the table
            # directly left the placeholder in the emitted C++.
            c_name = _rn(name_u, ctx.int_width, ctx.real_width)
            args: List[CppExpression] = []
            for a in expr.args:
                inner = a.expr if isinstance(a, _HirCallArg) else a
                if inner is None:
                    # A missing argument expression lowers to the same zero
                    # placeholder the scalar leaves use below.
                    args.append(CppLiteral(value="0", lit_type="INTEGER"))
                    continue
                args.append(_elementalize_expr(inner, ctx, loop_var, names))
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


def _is_literal_one(expr: Any) -> bool:
    """True when *expr* is the INTEGER literal 1 (the default stride)."""
    from src.hir.nodes import HirLiteral as _HL
    return (isinstance(expr, _HL)
            and str(getattr(expr, 'lit_type', '')).upper() == "INTEGER"
            and str(getattr(expr, 'value', '')) == "1")


def _elemental_loop_size_expr(raw_args: list, ctx: LowerContext,
                              names: Optional[Dict[int, str]] = None,
                              combine: bool = True
                              ) -> CppExpression:
    """Loop bound for the f2c::ido elemental expansion.

    The element count of the first array operand, resolved recursively
    through nested elemental intrinsic calls (``SQRT(ABS(d))`` → ``d``) and
    concatenations (``z // zz`` → ``zz``).  A static extent folds to a
    literal; a deferred-shape array's size is a runtime ``f2c::size(arr)``
    call (the arr / fortran_array overloads answer from the array's own
    storage / descriptor extents — the descriptor mirror reads the
    ALLOCATE-time extents).  *names* is the materialization map from
    ``_elemental_array_names``; an array EXPRESSION operand's size is that
    container's.
    """
    from src.hir.nodes import (HirVariable as _HirVar, HirFunctionCall as _HFC,
                               HirBinaryOp as _HirBinOp)
    gs = ctx.global_symbols

    def _size_of_name(nm: str) -> CppExpression:
        return CppFunctionCall(name=_rn("size"),
                               args=[CppVariableRef(name=nm)],
                               is_intrinsic=True)

    def _first_array_var(e: Any) -> Any:
        if names and id(e) in names:
            return names[id(e)]
        if _is_array_section_actual(e, ctx):
            # A SECTION is an array: its element count is the count of its
            # ranged dimension (a rank-1 section is the whole span; a
            # rank-N section has N times that, but an ELEMENTAL expansion
            # only ever walks a rank-one actual — a higher-rank section can
            # only appear when the source computes with an array expression,
            # which `_materialize_binary_array_operand` handles as a value).
            # Folding it here keeps the loop bound on the same structural
            # fact the element rewrite in `_elementalize_expr` uses.
            return e
        if isinstance(e, _HirVar) and e.name:
            sym = gs.get(e.name.lower())
            if sym and sym.is_array and not sym.is_procedure:
                return e
            if sym is None:
                # A name with no symbol of its own (a SELECT TYPE associate
                # name): the typed HIR states its shape — see the same
                # fallback in ``_has_array_expr_arg``.
                from src.cpp_ir.cpp_types import CppArrayType as _CArrV
                if isinstance(getattr(e, 'cpp_type', None), _CArrV):
                    return e
            return None
        from src.hir.nodes import HirMemberAccess as _HMem
        from src.cpp_ir.cpp_types import CppArrayType as _CArrS
        if isinstance(e, _HMem):
            # An array COMPONENT is an array expression: its element count is
            # the component's own, which the member access's resolved type
            # states (F2018 9.5.3.2).
            if isinstance(getattr(e, 'cpp_type', None), _CArrS):
                return e
            return None
        if isinstance(e, _HirBinOp) and _is_elemental_op(e.op):
            # An intrinsic operator is elemental, so the result's shape is
            # its array operand's shape (F2018 10.1.5).
            for _side in (e.left, e.right):
                r = _first_array_var(_side)
                if r is not None:
                    return r
            return None
        if isinstance(e, _HFC):
            for a in e.args:
                r = _first_array_var(a.expr if hasattr(a, 'expr') else a)
                if r is not None:
                    return r
        from src.hir.nodes import HirBinaryOp as _HB, HirUnaryOp as _HU
        if isinstance(e, _HB):
            return _first_array_var(e.left) or _first_array_var(e.right)
        if isinstance(e, _HU):
            return _first_array_var(e.operand)
        return None

    # ── An ABSENT optional array actual does not contribute a shape ──
    # F2018 12.5.8.4: the elemental expansion walks the array actuals that ARE
    # present, and every present one conforms with the others — so when an
    # OPTIONAL array actual is among them the count is the LARGEST of their
    # counts (an absent one answers 0 from its empty descriptor).  Without
    # this the bound came from the FIRST array operand whatever its
    # presence, and an absent optional array gave a zero-trip loop
    # (measured: gap_dg_elemental_optional_args_6's ``fun1(arg1, arg2)``
    # with ``arg1`` absent answered SIZE 0).
    if combine:
        _sizes: List[CppExpression] = []
        _has_optional = False
        for a in raw_args:
            found = _first_array_var(a)
            if found is None:
                continue
            if isinstance(found, _HirVar) and _is_optional_dummy(
                    (found.name or "").lower(), ctx):
                _has_optional = True
            _s = _elemental_loop_size_expr([a], ctx, names, combine=False)
            if isinstance(_s, CppLiteral) and str(_s.value) in ("0", "-1"):
                continue
            _sizes.append(_s)
        if _has_optional and len(_sizes) > 1:
            out = _sizes[0]
            for _s in _sizes[1:]:
                out = CppFunctionCall(name="std::max", args=[out, _s])
            return out

    for a in raw_args:
        found = _first_array_var(a)
        if found is None:
            continue
        if isinstance(found, str):
            return _size_of_name(found)
        from src.hir.nodes import HirSubstringRef as _HSRc
        if isinstance(found, _HirVar) is False and not isinstance(found, _HSRc):
            # An array COMPONENT: its element count is the runtime
            # ``f2c::size`` of the member container, the same inquiry a bare
            # array name takes below.
            _ref = lower_expr(found, ctx)
            if _ref is not None:
                return CppFunctionCall(name=_rn("size"), args=[_ref],
                                       is_intrinsic=True)
            continue
        if _is_elem_substr_section(found):
            # An element-wise substring SECTION (``a(:)(i:i)``) has as many
            # elements as the section its subscripts select (F2018 9.5.3.2:
            # R918 applies the range to EVERY selected element) — never the
            # substring width, which is what reading start/end gave (one
            # element where the section had two, measured:
            # gap_dg_deferred_character_8's ``char(ichar(a(:)(i:i)) + 4)``).
            # Asked the same way a bracket section's count is: the size of
            # the section value, whose authority is the same helper the READ
            # side materializes and the WRITE side copies back through.
            _sec_sz = _elem_substr_section_expr(found, ctx)
            if _sec_sz is not None:
                return CppFunctionCall(name=_rn("size"), args=[_sec_sz],
                                       is_intrinsic=True)
            continue
        if isinstance(found, _HSRc):
            # The rank-1 section spelling (``words(5:6)``) carries its bounds
            # on start/end, not in an indices list.  Its count is the span
            # divided by the stride, exactly as the bracket form's is —
            # without this the count folded to 0 and the whole expansion
            # became an empty generator (measured: gap_dg_char_length_5).
            if found.start is None and found.end is None:
                continue
            _lo_e = lower_expr(found.start, ctx) if found.start is not None \
                else CppLiteral(value="1", lit_type="INTEGER")
            _hi_e = lower_expr(found.end, ctx) if found.end is not None else None
            if _hi_e is None and found.step is None:
                # An OPEN-ENDED section (``a(101:)``) runs to the base's last
                # element, read from the object's own bound and extent — the
                # same pair the bracket form asks, in the accessor spelling
                # this node's base is addressed with.  Without it the count
                # was unresolvable and the whole elemental expansion declined,
                # handing the SECTION to the scalar callee
                # (measured: gap_dg_char_result_4's ``sum(double(a(101:)))``).
                _base = (lower_expr(_HirVar(name=(found.name or "").lower()), ctx)
                         or CppVariableRef(name=found.name))
                _hi_e = CppBinaryOp(
                    left=CppBinaryOp(
                        left=CppMethodCall(
                            target=_base, method="lbound",
                            args=[CppLiteral(value="0", lit_type="INTEGER")]),
                        op=" + ",
                        right=CppMethodCall(
                            target=_base, method="extent",
                            args=[CppLiteral(value="0", lit_type="INTEGER")])),
                    op=" - ", right=CppLiteral(value="1", lit_type="INTEGER"))
            if _hi_e is None:
                continue
            _span = CppBinaryOp(left=CppParenExpr(inner=_hi_e),
                                op=" - ", right=CppParenExpr(inner=_lo_e))
            _st = found.step
            if _st is not None and not _is_literal_one(_st):
                _st_e = lower_expr(_st, ctx)
                if _st_e is not None:
                    return CppBinaryOp(
                        left=CppParenExpr(inner=CppBinaryOp(
                            left=CppParenExpr(inner=_span), op=" / ",
                            right=CppParenExpr(inner=_st_e))),
                        op=" + ", right=CppLiteral(value="1",
                                                   lit_type="INTEGER"))
            return CppBinaryOp(left=CppParenExpr(inner=_span), op=" + ",
                               right=CppLiteral(value="1", lit_type="INTEGER"))
        if _is_array_section_actual(found):
            # A section's element count is its own ranged subscript: a
            # rank-1 section is the whole span, and an OPEN bound takes the
            # base array's bound for THAT dimension — a compile-time extent
            # when the declaration has one, otherwise the array object's own
            # ``lbound(k)`` / ``extent(k)`` (the same runtime authority the
            # section read path uses, and the only one available for a
            # deferred shape).  A section with more than one ranged subscript
            # is not walked by an ELEMENTAL expansion — it falls through.
            _ix = [(k, i) for k, i in enumerate(found.indices or [])
                   if isinstance(i, (list, tuple))]
            if len(_ix) != 1:
                continue
            _ri, _r = _ix[0]
            _lo = _r[0] if len(_r) > 0 else None
            _hi = _r[1] if len(_r) > 1 else None
            _st = _r[2] if len(_r) > 2 else None
            _si = ctx.global_symbols.get((found.name or "").lower())
            _d = _si.dimensions[_ri] \
                if _si is not None and _si.dimensions \
                and _ri < len(_si.dimensions) else None
            if _lo is None:
                _lo = CppLiteral(value=str(_d.lower), lit_type="INTEGER") \
                    if _d is not None and isinstance(_d.lower, int) else \
                    CppMethodCall(target=CppVariableRef(name=found.name),
                                  method="lbound",
                                  args=[CppLiteral(value=str(_ri),
                                                    lit_type="INTEGER")])
            if _hi is None:
                _hi = CppLiteral(value=str(_d.upper), lit_type="INTEGER") \
                    if _d is not None and isinstance(_d.upper, int) else \
                    CppBinaryOp(
                        left=CppBinaryOp(
                            left=CppMethodCall(
                                target=CppVariableRef(name=found.name),
                                method="lbound",
                                args=[CppLiteral(value=str(_ri),
                                                 lit_type="INTEGER")]),
                            op=" + ",
                            right=CppMethodCall(
                                target=CppVariableRef(name=found.name),
                                method="extent",
                                args=[CppLiteral(value=str(_ri),
                                                 lit_type="INTEGER")])),
                        op=" - ", right=CppLiteral(value="1", lit_type="INTEGER"))
            _span = CppBinaryOp(left=CppParenExpr(inner=_hi),
                                op=" - ", right=CppParenExpr(inner=_lo))
            if _st is None or _is_literal_one(_st):
                return CppBinaryOp(left=CppParenExpr(inner=_span), op=" + ",
                                   right=CppLiteral(value="1", lit_type="INTEGER"))
            return CppBinaryOp(
                left=CppParenExpr(inner=CppBinaryOp(
                    left=CppParenExpr(inner=_span), op=" / ",
                    right=CppParenExpr(inner=lower_expr(_st, ctx)))),
                op=" + ", right=CppLiteral(value="1", lit_type="INTEGER"))
        var = found
        name = var.name.lower()
        sym = gs.get(name)
        if sym and sym.dimensions:
            # An ELEMENTAL expansion walks the WHOLE array value, and a
            # rank-N array's element count is the PRODUCT of its extents
            # (F2018 9.5.3.2 / 10.1.5) — reading only dimension 0 left the
            # expansion short for every rank above one, so an element-wise
            # expression over a rank-2 operand wrote its first COLUMN and
            # the rest of the result kept whatever it had (measured:
            # gap_dg_PR19754_2's ``real(j) /= d`` over two 2x2 arrays).
            # Every dimension must be statically known for a literal; any
            # deferred/assumed extent sends the answer to the runtime
            # ``f2c::size`` below, which counts ALL dimensions.
            _total: Optional[int] = 1
            for _d in sym.dimensions:
                if isinstance(_d.upper, int) and isinstance(_d.lower, int):
                    _total = (_total or 0) * (_d.upper - _d.lower + 1)
                else:
                    _total = None
                    break
            if _total is not None:
                return CppLiteral(value=str(_total), lit_type="INTEGER")
        # Runtime size: f2c::size(<whole-array ref>) — arr / fortran_array
        # overloads; the reference lowers through the mangled
        # F2C_ABI_MODULE symbol for module arrays.
        ref = lower_expr(_HirVar(name=name), ctx) or CppVariableRef(name=name)
        return CppFunctionCall(name=_rn("size"), args=[ref],
                               is_intrinsic=True)
    return CppLiteral(value="0", lit_type="INTEGER")


def _append_elemental_char_lengths(call_args: List[CppExpression],
                                   name: str, ctx: LowerContext) -> None:
    """Append the hidden CHARACTER length slots of an element-wise expansion.

    Every CHARACTER dummy carries one (gfortran's ABI: ``void f(..., int
    _len_xx, int _len_yy)``, the lengths AFTER all visible arguments), and
    the length is a PER-CALL fact — the caller must state it.  The
    element-wise expansion replaces a whole-array actual with one ELEMENT,
    so the slot carries that element's width — the runtime inquiry answers
    it for every CHARACTER shape (``fstring<N>`` / ``fstring_dyn`` / a
    view), exactly as the whole-argument path asks the array for its
    element width.

    Both element-wise producers read this ONE rule: the expression form
    (``_lower_elemental_expr_call``) and the statement form
    (``call_hir._lower_elemental_call``).  The statement form used to omit
    them and let ``_pad_call_args`` fill the slots with a literal 0, so every
    CHARACTER dummy became a ZERO-LENGTH view — ``ast%name`` was assigned
    nothing and the program silently printed blanks (measured:
    gap_dg_elemental_subroutine_10).
    """
    _callee_params = (_sig_of(ctx, name) or {}).get("params", [])
    if not _callee_params or len(_callee_params) != len(call_args):
        return
    from src.cpp_ir.cpp_types import CppStringType as _CStrT
    for _i, _p in enumerate(_callee_params):
        _pt = getattr(_p, 'cpp_type', None)
        _is_char = bool(getattr(_p, 'is_assumed_char', False)) or \
            isinstance(_pt, _CStrT) or (
                isinstance(_pt, _CAT) and isinstance(
                    getattr(_pt, 'element_type', None), _CStrT))
        if not _is_char:
            continue
        _inner = getattr(call_args[_i], 'inner', call_args[_i])
        call_args.append(CppFunctionCall(
            name=_rn("LEN", int_width=ctx.int_width),
            args=[_inner], is_intrinsic=True))


def _lower_elemental_expr_call(name: str, raw_args: List[Optional[HirExpr]],
                               ctx: LowerContext,
                               local_name: str = "",
                               abi_args: Optional[list] = None
                               ) -> CppExpression:
    """Lower an elemental function call with array args → f2c::ido wrapper.

    *abi_args* is the ``HirCallArg`` list the reference carried, when the
    caller still has it: each element's ``arg_abi`` class is what tells a
    scalar POINTER/ALLOCATABLE actual which object crosses the ABI (see
    ``_elemental_call_args``).
    """
    loop_var = CppVariableRef(name="_i")

    # ``_elemental_loop_size_expr`` (not the static-only ``_elemental_loop_size``
    # below): it resolves the count through nested elemental intrinsic calls
    # and, for a deferred-shape / assumed-shape array, emits the runtime
    # ``f2c::size(<array>)`` the expansion needs.  The static helper answered
    # 0 for such an operand and sent the whole statement to the scalar
    # fallback (measured: ``rda += ...`` on a ``REAL :: RDA(:)`` dummy).
    # Array-expression actuals (a constructor, an implied-DO, an
    # array-valued call) are declared ONCE as named containers; both the
    # loop bound and every element access read that one object.
    _operand_names = _elemental_array_names(raw_args, ctx)
    array_size_expr = _elemental_loop_size_expr(raw_args, ctx, _operand_names)

    if isinstance(array_size_expr, CppLiteral) \
            and str(array_size_expr.value) in ("0", "-1"):
        # Fallback: emit normal call
        return _lower_user_call(name, raw_args, ctx, local_name=local_name)

    _callee_params = (_sig_of(ctx, name) or {}).get("params", [])
    # A scalar descriptor actual (a POINTER/ALLOCATABLE or a deferred-length
    # CHARACTER) hands the callee one of two objects depending on the DUMMY
    # (F2018 15.5.2.4), so the callee's signature is what the argument
    # wrapper needs — see ``_elemental_call_args``.
    call_args = _elemental_call_args(
        raw_args, ctx, loop_var, _operand_names, _callee_params, name,
        abi_classes=[getattr(a, 'arg_abi', '') or '' for a in abi_args]
        if abi_args is not None else None)
    # Trailing OPTIONAL dummies the source did not write still own an ABI
    # slot (a null pointer says "absent", F2018 15.5.2.12), and a shorter
    # list is a different C++ signature — ``f1(aa(_i))`` against a
    # two-dummy lambda did not compile at all (measured:
    # gap_dg_elemental_optional_args_2's ``rr=f1(aa)``).  The statement form
    # has always padded through ``_pad_call_args``; this path reads the same
    # rule from the same function.
    # The hidden CHARACTER length slots, read from the ONE rule both
    # element-wise producers share: the expansion replaces a whole-array
    # actual with one ELEMENT, so the slot carries that element's width.
    # They are APPENDED before the padding, exactly as the statement form
    # does: ``_pad_call_args`` fills a missing hidden slot with a literal 0,
    # so padding first left every CHARACTER dummy a ZERO-LENGTH view (the
    # rule then saw a list longer than the declaration and declined).
    _append_elemental_char_lengths(call_args, name, ctx)
    from src.lowering.call_hir import _pad_call_args as _pca
    call_args = _pca(call_args, len(raw_args), name, ctx, _callee_params)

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
    elif name in (ctx.assumed_char_returns or set()):
        from src.cpp_ir.expressions import CppStaticCast
        # A CHARACTER*(*) elemental result is a caller-owned BUFFER plus a
        # hidden length slot, so the call is void and its value is the
        # buffer.  The buffer is declared at STATEMENT scope (flushed by
        # ``_char_ret_prelude`` — the existing mechanism, which cannot carry
        # the call itself: its flush point is OUTSIDE the lambda, where the
        # loop variable ``_i`` is unbound) and the call travels inside the
        # lambda body as the left operand of a comma expression.
        _buf = _elemental_char_ret_buffer(name, raw_args, ctx)
        if _buf is None:
            return _lower_user_call(name, raw_args, ctx, local_name=local_name)
        _call = CppF2CAbiCall(name=name, args=[
            CppDataRef(inner=CppVariableRef(name=_buf)),
            CppStaticCast(
                inner=CppFunctionCall(name=f"{_buf}.capacity", args=[]),
                target_type=f2c_len_type_name()),
        ] + call_args, mod_name=module_proc_owner(local_name or name, ctx))
        call_expr = CppCommaExpr(left=_call, right=CppVariableRef(name=_buf))
    else:
        mod_name = module_proc_owner(local_name or name, ctx)
        call_expr = CppF2CAbiCall(name=name, args=call_args,
                                  mod_name=mod_name,
                                  symbol=call_symbol_override(name, ctx))

    lambda_body = CppLambdaExpr(
        capture="&",
        params=["int _i"],
        body=call_expr,
        return_type="auto",
    )

    return CppFunctionCall(
        name=_rn("ido"),
        args=[CppLiteral(value="1"),
              array_size_expr,
              lambda_body],
        # f2c::ido is a runtime implied-DO construct (like f2c::pow): mark
        # intrinsic so post-lowering passes (e.g. WRITE func hoist) do not
        # treat it as a user function call and hoist it into a temp variable
        # whose declaration could be crossed by a preceding GOTO.
        is_intrinsic=True,
    )


def _declared_type_of(arg: Any, ctx: LowerContext) -> Optional[Any]:
    """The DECLARED C++ type of an operand, from the semantic authority.

    The operand's resolved ``cpp_type`` (``ExprTypeResolutionPass``) first,
    then — for a NAME the typer left untyped — the symbol table's own
    declaration.  ``None`` means "not stated here", never a guess; the
    caller keeps its runtime spelling rather than inventing a type.
    """
    t = getattr(arg, 'cpp_type', None)
    if t is not None:
        return t
    from src.hir.nodes import HirVariable as _HV
    if isinstance(arg, _HV) and arg.name:
        sym = ctx.global_symbols.get(arg.name.lower())
        return getattr(sym, 'cpp_type', None)
    return None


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
    from src.hir.nodes import HirLiteral, HirVariable, HirArrayRef
    # ``KIND(<declared object>)`` is a selector written as an INQUIRY rather
    # than as a literal or a named constant (``int(0, kind(z))``,
    # ``count(m, kind(z))``).  Its value is the kind of the operand's
    # declared type — the same authority ``KIND(x)`` itself folds through —
    # so resolving it here keeps the selector and the emitted call in
    # agreement (F2018 16.9.100).
    from src.hir.nodes import HirFunctionCall as _HFCk
    if isinstance(arg, _HFCk) and (arg.name or "").upper() == "KIND" \
            and len(arg.args or []) == 1:
        from src.cpp_ir.cpp_types import fundamental_kind as _fkind
        _inner = arg.args[0]
        _inner = getattr(_inner, 'expr', _inner)
        _k = _fkind(_declared_type_of(_inner, ctx))
        if _k is not None:
            return _k
    if isinstance(arg, HirLiteral):
        if str(arg.lit_type).upper() == "INTEGER":
            try:
                return int(arg.value)
            except (ValueError, TypeError):
                return None
        return None
    if isinstance(arg, (HirVariable, HirArrayRef)):
        # A named constant, or an ELEMENT of a PARAMETER array —
        # ``int(0, i2(1))`` where ``i2`` is a constant array (F2018 7.1.11
        # makes such a reference an allowed constant expression).  Both are
        # the constant evaluator's question, so both go to the same authority
        # rather than this call site deciding which shapes are constants.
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


def _intrinsic_identity(name: str, ctx: Optional[LowerContext]) -> str:
    """The intrinsic a reference DENOTES, after any USE-rename.

    ``use mod, min => max`` rebinds the local name ``min`` to the used
    module's entity ``max`` (F2018 11.2.2), and when that entity is an
    INTRINSIC the reference is the intrinsic of the ORIGINAL spelling — a
    module may declare ``INTRINSIC MIN, MAX`` and hand them out swapped
    (gap_dg_use_rename_2: ``max(1,5)`` there is the minimum).

    The alias authority is ``ctx.module_rename_map`` through
    ``hir.proc_owner.resolve_rename``, which every other renamed reference
    already goes through, so this introduces no second alias table.  A name
    that was not renamed, or whose target is not an intrinsic, is returned
    unchanged.
    """
    if not name or ctx is None:
        return name
    from src.hir.proc_owner import resolve_rename
    from src.intrinsics import INTRINSIC_NAMES
    _orig = resolve_rename(name.lower(), ctx)
    if _orig != name.lower() and _orig.upper() in INTRINSIC_NAMES:
        return _orig
    return name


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
        # No NUMERIC class dominates.  LOGICAL is not one (it is not ranked
        # among the numeric classes), but it is still a class the table may
        # key on — MATMUL is defined with ``.AND.``/``.OR.`` for LOGICAL and
        # with ``*``/``+`` otherwise, and its operands' storage type cannot
        # tell the two apart (LOGICAL*1 IS ``int8_t``).  Asked only when the
        # numeric answer is absent, so a numeric call is unchanged.
        from src.intrinsics import logical_operand_type_key
        _key = logical_operand_type_key(
            getattr(_a, 'cpp_type', None) for _a in raw_args)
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


def _rank_of_operand(raw_arg: Any, ctx: LowerContext) -> Optional[int]:
    """The Fortran RANK of an expression's value, or ``None``.

    Read from the declarations that state it: an array NAME's declared
    dimensionality (the symbol table), a section's count of range subscripts
    (F2018 9.5.3.2 — a rank-reducing scalar subscript does not count), and an
    array-valued expression's own CppArrayType.  A scalar is rank 0, which is
    a real answer (``RANK(a)`` of a scalar is 0 in this extension), so it is
    distinguished from "unknown" by the caller's own node kind.
    """
    from src.hir.nodes import (HirVariable as _HV, HirCallArg as _HCA,
                               HirArrayRef as _HAR, HirSubstringRef as _HSR)
    from src.cpp_ir.cpp_types import CppArrayType as _CATr
    if isinstance(raw_arg, _HCA):
        raw_arg = raw_arg.expr
    if raw_arg is None:
        return None
    # An ASSUMED-RANK name (``x(..)``) states NO rank (F2018 R825) — it is
    # the ACTUAL's, read from the descriptor header at run time — so nothing
    # here may answer it.  Asked of the DECLARATION (the symbol's dimension
    # list), which is where the attribute lives: the reference's resolved type
    # is the element shape a body would use, and answers 1 for the parser's
    # single ``..`` dimension.
    if isinstance(raw_arg, (_HV, _HSR)) and getattr(raw_arg, 'name', None):
        _sym_r = (ctx.global_symbols.get(raw_arg.name.lower())
                  if ctx.global_symbols else None)
        if _sym_r is not None and any(
                getattr(d, 'assumed_rank', False)
                for d in (getattr(_sym_r, 'dimensions', None) or [])):
            return None
    cpp_t = getattr(raw_arg, 'cpp_type', None)
    if isinstance(cpp_t, _CATr) and getattr(cpp_t, 'is_assumed_rank', False):
        # An ASSUMED-RANK operand (``x(..)``) states NO rank at all (F2018
        # R825): its rank is whatever the caller passed, read from the
        # descriptor header at run time.  Answering the dimension COUNT would
        # say 1 for every such dummy, and the caller of this helper folds
        # that into a literal (measured: gap_dg_assumed_rank_16's
        # ``rank(this)`` became ``1`` inside procr).
        return None
    if isinstance(cpp_t, _CATr) and cpp_t.extents:
        return len(cpp_t.extents)
    if isinstance(raw_arg, _HV) and raw_arg.name:
        sym = ctx.global_symbols.get(raw_arg.name.lower()) \
            if ctx.global_symbols else None
        if sym is None:
            return None
        if sym.is_array and sym.dimensions:
            if any(getattr(d, 'assumed_rank', False)
                   for d in sym.dimensions):
                return None   # ``x(..)``: the rank is the ACTUAL's
            return len(sym.dimensions)
        return 0
    if isinstance(raw_arg, _HAR):
        return sum(1 for i in (raw_arg.indices or [])
                   if isinstance(i, (list, tuple)))
    if isinstance(raw_arg, _HSR) and raw_arg.name:
        sym = ctx.global_symbols.get(raw_arg.name.lower()) \
            if ctx.global_symbols else None
        if sym is not None and sym.is_array and sym.dimensions:
            if any(getattr(d, 'assumed_rank', False)
                   for d in sym.dimensions):
                return None
            return len(sym.dimensions)
        return 0
    return None


def _lower_intrinsic_call(name: str, expr: HirFunctionCall,
                          raw_args: List[Optional[HirExpr]],
                          ctx: LowerContext) -> CppExpression:
    """Lower an intrinsic function call to C++ runtime call."""
    from src.hir.nodes import HirVariable as _HirVar
    # WHICH intrinsic a reference denotes is the name name resolution binds it
    # to, not the local spelling.  The HIR's ``is_intrinsic`` flag is set from
    # the local spelling (Phase 1 runs before USE association is known), so a
    # USE-rename alias that happens to spell an intrinsic name is marked
    # intrinsic here even though the alias denotes the USE-name:
    # ``use reduction5, min => max, max => min`` makes ``max(1,5)`` the
    # module's ``min`` (F2018 11.2.2 — the local name IS the use-associated
    # entity).  ``name`` is the already-resolved spelling; reading
    # ``expr.name`` below instead emitted max_int and the reference answered 5
    # where gfortran answers 1 (gap_dg_use_rename_2).
    # The replacement below must not lose the LOCAL spelling: WHICH intrinsic
    # this reference denotes is a question asked of that spelling through the
    # alias authority (``_intrinsic_identity``), and asking it of the already
    # resolved name resolves it a SECOND time — a swap (`min => max,
    # max => min`) is an involution, so the second pass undid the first and
    # the call came out as the name the source did not write.  Measured:
    # gap_dg_use_rename_2 emitted ``max_int`` for ``max(1,5)`` (which denotes
    # the module's ``min``) and answered 5 where gfortran answers 1.
    _local_spelling = expr.name or ""
    if name and name.lower() != _local_spelling.lower():
        from dataclasses import replace as _dc_replace
        expr = _dc_replace(expr, name=name)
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
    # MAXLOC / MINLOC: the standard's dummy order is
    # (ARRAY [, DIM [, MASK [, KIND]]] [, BACK]) — F2018 16.9.123 / 16.9.135.
    # The runtime declares those positions in that order, so a call written
    # with keywords must be PERMUTED into it, and an optional that the source
    # omitted BETWEEN two written ones must be filled with its STANDARD
    # default — an absent MASK is "as if all .TRUE." (16.9.123 p3), which is
    # a VALUE the runtime understands, not something a positional call can
    # skip.  Without this ``maxloc(a, dim=1, back=b)`` passed BACK into the
    # MASK slot, bound the scalar-mask overload and ignored ``b`` entirely
    # (measured: the fixture's back=.true. check answered the first
    # occurrence).
    _kw_index = {_i: _n for (_n, _i) in
                 (getattr(expr, 'keyword_args', None) or [])}
    _kind_selector_idx: set = set()
    for _i, _a in enumerate(raw_args):
        if str(_kw_index.get(_i, '')).lower() == "kind":
            _kind_selector_idx.add(_i)
    # The selector's VALUE is read HERE, before the MAXLOC/MINLOC argument
    # permutation below re-orders ``raw_args`` — afterwards these indices no
    # longer name the arguments they were found at.
    _sel_kind_value = None
    for _ki in sorted(_kind_selector_idx):
        _sel_kind_value = _intrinsic_kind_arg(raw_args[_ki], ctx)
        if _sel_kind_value is not None:
            break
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
            # A SCALAR descriptor actual — ``real, pointer :: r`` referenced
            # as ``FLOOR(r)`` — denotes the object it designates, and the
            # intrinsic is a VALUE operation over it (F2018 16.9.79: the
            # result's type comes from the operand's).  The binding here is
            # the descriptor, and the runtime helpers are TEMPLATES, so the
            # implicit ``operator T&`` never fires: ``X`` deduced as
            # ``scalar_ptr<float>`` and ``static_cast<X>(int)`` tried to build
            # one from an integer (measured: gap_dg_char_result_6's
            # ``f2c::floor<f2c_i4>(r)``, "invalid conversion from 'int' to
            # 'float*'").  Spelling the conversion the descriptor offers is
            # the same answer the COMPLEX part selects above.
            _st_a = ctx.global_symbols.get(a.name.lower()) \
                if isinstance(a, _HirVar) else None
            _st_t = getattr(_st_a, 'cpp_type', None) if _st_a is not None else None
            from src.intrinsics import (
                DESCRIPTOR_ARG_INTRINSICS as _DESC_ARG,
                ELEMENTAL_INTRINSICS as _ELEM_INTR)
            if is_scalar_descriptor_type(_st_t) \
                    and expr.name.upper() in _ELEM_INTR \
                    and expr.name.upper() not in _DESC_ARG:
                from src.hir.owning import descriptor_element_type as _detv
                from src.abi.types import type_to_string as _ttv
                _ev = _detv(_st_t)
                if _ev is not None:
                    # The cast keeps the OBJECT's constness: an INTENT(IN)
                    # dummy (and a named constant) is bound as a const
                    # reference in this unit, and spelling a non-const one
                    # is an invalid cast of a const object (measured:
                    # gap_deferred_length_char_intrinsic_dispatch's
                    # ``scan(str, marker)`` over INTENT(IN) CHARACTERs).
                    _cv = "const " if (
                        getattr(_st_a, 'is_parameter', False)
                        or str(getattr(_st_a, 'intent', '') or '').upper()
                        == "IN") else ""
                    ae = CppStaticCast(target_type=_cv + _ttv(_ev) + "&",  # type: ignore[arg-type]
                                       inner=ae)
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
            # An ABSENT OPTIONAL dummy used as an actual of a procedure with
            # an OPTIONAL dummy is "as if it were not present" (F2018
            # 15.5.2.12) — for an INTRINSIC that means its documented default
            # for an omitted argument, which the runtime's own default
            # argument carries.  The value here cannot be omitted statically
            # (presence is a run-time fact), so an absent dummy reads as the
            # default-initialised value of its type: zero, and ``.FALSE.`` for
            # a LOGICAL — CMPLX(X,Y) with Y absent is 0 (16.9.49), SCAN's
            # BACK absent is .FALSE. (16.9.180).  Referencing the bare dummy
            # instead dereferences a null slot (measured: SIGSEGV in
            # gap_dg_missing_optional_dummy_1).  MAX/MIN are the one family
            # with no default value; they are handled above as a reduction.
            _oslot = optional_dummy_void_slot(a.name.lower(), ctx)
            # A DESCRIPTOR-shaped dummy (POINTER/ALLOCATABLE, scalar or array)
            # is bound by the prologue to the caller's own descriptor — an
            # empty one standing in for an absent OPTIONAL — so the reference
            # names that binding and there is nothing to substitute.  The
            # default-value form below reads a VALUE through the slot, which
            # for a descriptor is the pointee: it answered
            # ``allocated(<T>)``/``allocated(fstring<N>)`` on a value where
            # the intrinsic needs the descriptor (measured:
            # gap_dg_allocatable_scalar_4, gap_dg_move_alloc_19).
            # An assumed-length CHARACTER dummy is excluded from the
            # substitution for the same reason a descriptor is: the prologue
            # binds it to an ``f2c::fstring_view`` whose (address, length)
            # pair IS the whole value, and an ABSENT actual arrives as
            # (nullptr, 0) — a well-formed empty view every CHARACTER
            # intrinsic overload already reads correctly.  The default-value
            # form below would instead re-read the slot as
            # ``fstring<N>*`` with N the ASSUMED length's placeholder (0),
            # so ``len(xstr)`` inside the callee answered 0 for a present
            # two-character actual (measured: gap_dg_optional_absent_13
            # printed its absent-argument diagnostic and stopped).  Same
            # rule, same authority as ``_lower_optional_param_ref``.
            _ohp = _current_param(a.name.lower(), ctx)
            from src.cpp_ir.cpp_types import (
                is_scalar_descriptor_type as _oisd,
                is_ptr_array_descriptor_type as _oipd,
                is_poly_cpp_type as _oipoly)
            _odesc = _ohp is not None and (
                _oisd(getattr(_ohp, 'cpp_type', None))
                or _oipd(getattr(_ohp, 'cpp_type', None))
                or _oipoly(getattr(_ohp, 'cpp_type', None)))
            # An ASSUMED-LENGTH CHARACTER dummy is excluded by the same rule
            # and for the same reason as a descriptor: its prologue binding is
            # an ``fstring_view`` over the caller's characters
            # (``_lower_optional_param_ref``), not an object the slot points
            # at — the slot holds the string BUFFER.  Substituting the
            # type's default through the slot cast that buffer to an
            # ``fstring<N>`` and read N from the first bytes of the text, so
            # ``LEN(optional_character_dummy)`` answered 0 for a PRESENT
            # actual (measured: gap_dg_optional_absent_13 printed
            # ``len(xstr) = 0`` for ``xstr="ab"``).  An absent one is
            # already the empty view the prologue binds, so the reference is
            # correct without a substitution.
            _oassumed_char = _declared_param_attr(
                a.name.lower(), ctx, 'is_assumed_char')
            if _oslot is not None and not _odesc and not _oassumed_char \
                    and expr.name.upper() not in ("MAX", "MIN"):
                from src.abi.types import type_to_string as _t2s
                _ot = _abi_slot_type_name(a, ctx)
                # An absent actual standing in a MASK slot is "all elements
                # selected", NOT the type's zero value.  F2018 16.9.123 p3
                # makes an omitted MASK mean "as if .TRUE.", and the same
                # table that states that for a KEYWORD omission
                # (``KEYWORD_DUMMY_ORDER``'s fillers) is the authority here —
                # so the two spellings of "this mask is not supplied" cannot
                # disagree.  Reading the LOGICAL default instead made
                # ``sum(input, mask)`` with mask absent return IDENTITY:
                # measured — gap_dg_optional_absent_4's sum_2 answered 0 for
                # an input summing to 31.
                from src.intrinsics import KEYWORD_DUMMY_ORDER as _KDO
                _default = "{}"
                # An absent MASK means "all elements selected" (F2018
                # 16.9.123 p3), so its filler is ``true`` — the value
                # MAXLOC's entry already states, so the keyword and
                # absent-dummy spellings of "no mask" cannot disagree.
                # Reading the LOGICAL zero instead made ``sum(input, mask)``
                # with mask absent return the IDENTITY: measured,
                # gap_dg_optional_absent_4's sum_2 answered 0 for an input
                # summing to 31.
                #
                # WHICH dummy this actual binds to is answered by the
                # actual's own TYPE, not by its position: the reductions
                # spell two optional value dummies (DIM, an INTEGER selector,
                # and MASK, a LOGICAL), so a written second actual is the
                # MASK exactly when it is LOGICAL — position alone cannot
                # tell them apart.
                _slot_names = (_KDO.get(expr.name.upper()) or ((), {}))[0]
                from src.cpp_ir.cpp_types import (
                    is_logical_cpp_type as _is_logical_cpp_type,
                    CppArrayType as _CppArrT)
                _atype = _declared_type_of(a, ctx)
                _is_logical = (_atype is not None
                               and _is_logical_cpp_type(_atype))
                _is_array_actual = isinstance(_atype, _CppArrT)
                # A KEYWORD actual names its dummy, and that name is the
                # authority for WHICH dummy it is.  Without it the TYPE
                # decided alone, and MAXLOC's BACK — the other LOGICAL dummy
                # in its list — got the MASK default: ``maxloc(a, dim=1,
                # back=b)`` with ``b`` absent answered the LAST maximum's
                # index where gfortran answers 2 for the same data
                # (measured: gap_dg_maxloc_6 STOP 9, gap_dg_minloc_7).
                _kw_dummy = {_j: str(_n).lower()
                             for (_n, _j) in (getattr(expr, 'keyword_args', None) or [])}
                _named_dummy = _kw_dummy.get(_i, "")
                # An ABSENT actual is a dummy of the INTRINSIC, so it can only
                # stand in a dummy that EXISTS in this intrinsic's list.  With
                # no keyword, the TYPE decides which: DIM is an INTEGER
                # selector and MASK is LOGICAL, so a LOGICAL here is the MASK.
                # (Position alone is not enough — SUM's second dummy is DIM,
                # but a call written ``sum(a, m)`` passes the MASK in that
                # same second slot.)
                if not _named_dummy and "mask" in _slot_names and _is_logical:
                    _named_dummy = "mask"
                # A SCALAR mask's absent value is ``.TRUE.`` — "all elements
                # selected" (F2018 16.9.123 p3), the value
                # ``KEYWORD_DUMMY_ORDER`` states for the same question.  The
                # zero value would deselect EVERYTHING, so ``sum(a, mask)``
                # with mask absent returned the identity (measured:
                # gap_dg_optional_absent_4's sum_2 answered 0 for an input
                # summing to 31).
                #
                # An ARRAY mask keeps its EMPTY initializer: the runtime reads
                # that as "no mask supplied" through ``array_operand_absent``,
                # and a ``{true}`` here would be a bool initializing a
                # descriptor (measured: the same test's maxloc_1 failing to
                # compile under i8).  Every other dummy's absent value is its
                # type's zero — BACK's ``.FALSE.`` IS the zero value — which
                # the empty initializer spells.
                if _named_dummy == "mask" and _is_logical and not _is_array_actual:
                    _default = "{true}"
                else:
                    # The substituted VALUE is inserted literally — no second
                    # format pass — so the empty initializer is spelled as it
                    # should appear in the emitted C++.
                    _default = "{}"
                ae = CppLiteral(value=(
                    "({0} ? *static_cast<{1}*>({0}) : {1}{2})"
                    .format(_oslot, _ot, _default)))
        # A GENERATOR actual (an implied-DO / an elemental expansion over an
        # array) is an array VALUE (F2018 R769/R771) but holds no storage:
        # every runtime intrinsic that takes an array spells its operand as a
        # container, so the generator must be walked into the array it denotes
        # before the call — the same materialization the whole-array operators
        # perform (``_materialize_generator_operand``).  Left as a generator,
        # ``abs((/ (i, i=1,n) /))`` had no candidate at all (measured:
        # gap_dg_array_constructor_10).
        ae = _materialize_generator_operand(ae, a, None, ctx)
        args_exprs.append(ae)
        arg_hir.append(a)
    # A PARENTHESIZED whole array is an EXPRESSION, not a whole array: it has
    # a value but no variable identity (F2018 9.4.2), so the inquiries whose
    # answer IS the operand's own bounds answer as for any non-whole-array —
    # LBOUND is 1 in every dimension, UBOUND the extent (16.9.109).  Measured
    # on gfortran 15: ``LBOUND((x2))`` on ``x2(7:11,8:9)`` answers (1,1) where
    # the bare name answers (7,8).  The marker is the parser's (it is the one
    # place that sees the parentheses); the rewrite is the WHOLE-ARRAY SECTION
    # the standard groups with it, so `(x2)` and `x2(:,:)` answer alike and
    # the runtime needs no new API.  The section arm below then keeps the
    # section spelling for exactly these inquiries.
    if expr.name.upper() in OPERAND_AS_WRITTEN_INTRINSICS:
        from src.hir.nodes import HirArrayRef as _HARpar
        for _i, _ah in enumerate(arg_hir):
            if _ah is None or not getattr(_ah, 'parenthesized', False):
                continue
            _pname = getattr(_ah, 'name', '') or ''
            _psym = ctx.global_symbols.get(_pname.lower())
            if not _pname or _psym is None or not symbol_is_array(_psym):
                continue
            _prank = len(getattr(_psym, 'dimensions', None) or [])
            if not _prank:
                continue
            _sec = _lower_array_ref(
                _HARpar(name=_pname, indices=[[None, None]] * _prank), ctx)
            if _sec is not None:
                args_exprs[_i] = _sec
    # ``args_exprs`` is index-aligned with ``raw_args`` EXCEPT that a KIND
    # selector was dropped from it (it is a type selector, not a value).  The
    # permutation below works in RAW positions — that is where the keyword
    # indices point — so the lowered list is reached through this map.
    # A dummy the runtime cannot tell from another by TYPE alone is TAGGED
    # (``intrinsics.TAGGED_INTRINSIC_ARGS``), for a WRITTEN actual only: the
    # fillers already spell their own defaults.  ``_tag_done`` records that
    # the keyword permutation below already applied it.
    _tagged = TAGGED_INTRINSIC_ARGS.get(expr.name.upper())
    _tag_order = (KEYWORD_DUMMY_ORDER.get(expr.name.upper()) or ((), {}))[0]
    _tag_slot = (_tag_order.index(_tagged[0])
                 if _tagged is not None and _tagged[0] in _tag_order else -1)
    #: The wrapping helper's C++ NAME, beside the slot it applies to.  Both
    #: consumers below are gated on ``_tag_slot >= 0``, which already implies
    #: ``_tagged is not None`` (that is how the slot is computed), so the name
    #: is resolved here once instead of unpacking a possibly-absent table
    #: entry at each site.
    _tag_fn = _tagged[1] if _tag_slot >= 0 and _tagged is not None else ""
    _tag_done = False
    _lowered_of_raw = {
        _i: _j for _j, _i in enumerate(
            _i for _i in range(len(raw_args))
            if _i not in _kind_selector_idx)}
    if expr.name.upper() in KEYWORD_DUMMY_ORDER \
            and (getattr(expr, 'keyword_args', None) or len(raw_args) >= 4) \
            and len(_lowered_of_raw) == len(args_exprs):
        # A call written with KEYWORD arguments names its dummies explicitly, so
        # it may state them in ANY order; the runtime's helper declares them in
        # ONE.  The standard's dummy list is therefore an authority in its own
        # right and lives in ``intrinsics.KEYWORD_DUMMY_ORDER`` — permuting by
        # hand here per intrinsic is what let EOSHIFT fall behind MAXLOC.
        #
        # Two kinds of optional ride on that list and they are NOT handled the
        # same way (the table's *fillers* states which is which):
        #
        # * a SELECTOR (DIM) decides the RESULT'S SHAPE, so an absent one has
        #   no value default and is DROPPED.  Filling it with 1 turned
        #   ``minloc(b, mask=l2)`` (rank 2, no DIM, expected ``[6,7]``) into the
        #   rank-1 result of a DIM=1 reduction (measured: STOP 97 of
        #   gap_dg_minlocval_3), and an omitted EOSHIFT DIM became a shift of a
        #   dimension the source never named.
        # * a VALUE optional (MASK, and CSHIFT/EOSHIFT's DIM default of 1) is
        #   FILLED with its documented default, because a positional call
        #   cannot skip a slot.
        #
        # Without the permutation ``maxloc(a, dim=1, back=b)`` passed BACK
        # into the MASK slot and ignored ``b`` (measured: the fixture's
        # back=.true. case answered the FIRST occurrence), and
        # ``eoshift(c, dim=1, shift=[-1,-2,0], boundary=[-3,-7,-9])`` came out
        # as ``(c, 1, shift, boundary)`` — an order the runtime does not
        # declare at all (gap_dg_simplify_eoshift_1).
        _order, _fillers = KEYWORD_DUMMY_ORDER[expr.name.upper()]
        # A dummy the runtime cannot tell from another by TYPE alone is
        # TAGGED here (``intrinsics.TAGGED_INTRINSIC_ARGS``), for a written
        # actual only: the fillers already spell their own defaults.
        _tagged = TAGGED_INTRINSIC_ARGS.get(expr.name.upper())
        _tag_slot = (_order.index(_tagged[0])
                     if _tagged is not None and _tagged[0] in _order else -1)
        _by_slot: dict = {}
        _n_pos = len(raw_args) - len(expr.keyword_args)
        for _j in range(_n_pos):
            _by_slot[_j] = _j
        for _n, _j in expr.keyword_args:
            if str(_n).lower() in _order:
                _by_slot[_order.index(str(_n).lower())] = _j
        if _by_slot and all(_s in _by_slot or _s in _fillers
                            for _s in range(max(_by_slot) + 1)):
            _e: List[Any] = []
            _r: List[Any] = []
            _h: List[Any] = []
            for _s in range(max(_by_slot) + 1):
                if _s in _by_slot:
                    if _order[_s] == "kind" \
                            or _by_slot[_s] in _kind_selector_idx:
                        continue                   # KIND: a type selector
                    _j = _lowered_of_raw[_by_slot[_s]]
                    _slot_a = args_exprs[_j]
                    if _s == _tag_slot:
                        _slot_a = CppFunctionCall(name=_tag_fn,
                                                  args=[_slot_a],
                                                  is_intrinsic=True)
                    _e.append(_slot_a)
                    _r.append(raw_args[_by_slot[_s]])
                    _h.append(arg_hir[_j])
                else:
                    _fill = _fillers.get(_s)
                    if _fill is None:
                        continue                   # absent: drop the slot
                    _e.append(CppLiteral(value=_fill))
                    _r.append(None)
                    _h.append(None)
            args_exprs, raw_args, arg_hir = _e, _r, _h
            _tag_done = _tag_slot >= 0
    if not _tag_done and _tag_slot >= 0 \
            and len(_lowered_of_raw) == len(args_exprs) \
            and _tag_slot in _lowered_of_raw:
        # A POSITIONAL call has no keyword to permute, but it still writes
        # its actuals in the STANDARD's order (F2018 16.9.71 lists BOUNDARY
        # before DIM), so the tagged dummy sits at the table's own slot
        # index.  This is the case the permutation above never reached — it
        # requires keywords or four arguments — and it is the one that made
        # ``eoshift(a, 4, boundary=42)`` shift along dimension 42: the
        # keyword rewrite saw three arguments, declined, and the runtime's
        # three-argument overload took the third as DIM.
        _tj = _lowered_of_raw[_tag_slot]
        args_exprs = list(args_exprs)
        args_exprs[_tj] = CppFunctionCall(name=_tag_fn,
                                          args=[args_exprs[_tj]],
                                          is_intrinsic=True)
    # A builtin runtime helper's argument ABI is registered once
    # (intrinsics.BUILTIN_ARG_STRATEGY) and applies to BOTH forms of the call.
    # The statement path applies it; without this the expression path passed
    # the f2c::arr object where the runtime declares a raw pointer, and the
    # generated C++ did not compile (ETIME, see _wrap_runtime_arg).
    if _builtin_arg_strategy(expr.name) == "addr_for_scalar":
        args_exprs = _wrap_runtime_arg(args_exprs, raw_args, ctx)
    # A TRAILING positional KIND selector is an OPERAND TO DROP, not a value:
    # the runtime helper's result already carries that width (``ANINT(A,
    # KIND=8)`` is ``f2c::anint(double)``).  Which intrinsics take one, and
    # after how many VALUE operands, is the standard's own argument list —
    # declared once in ``intrinsics.KIND_SELECTOR_VALUE_ARITY``.  Keyed on the
    # call's ARITY, not on the argument's spelling: a selector that does not
    # resolve statically leaves the call exactly as it was (the historical
    # single-argument form), never a guessed width.
    from src.intrinsics import KIND_SELECTOR_VALUE_ARITY as _KSV
    _kvalue_arity = _KSV.get(expr.name.upper())
    if _kvalue_arity is not None and len(raw_args) > _kvalue_arity:
        _sel = raw_args[-1]
        _sel = getattr(_sel, 'expr', _sel)
        # A POSITIONAL selector states the same fact a ``KIND=`` keyword
        # does, so its value is read here too — the MAXLOC/MINLOC block below
        # and the integer-width substitution that follows it both need it,
        # and reading only the keyword form left a positional call at the
        # file's default width (measured: gap_dg_shape_6's
        # ``ichar('A', C_INTPTR_T)``, printed at the 4-byte field width).
        if _sel_kind_value is None:
            _sel_kind_value = _intrinsic_kind_arg(_sel, ctx)
        if _sel_kind_value is not None:
            raw_args = raw_args[:_kvalue_arity]
            args_exprs = args_exprs[:_kvalue_arity]
            arg_hir = arg_hir[:_kvalue_arity]
    from src.intrinsics import BOZ_CONVERSION_VALUE_ARITY as _BVA

    # A BOZ literal constant has NO type (F2018 7.4.6): it is a bit string,
    # and the conversion around it says what those bits MEAN.  For the
    # conversions whose result is a floating-point value the standard defines
    # the result as "the value of the bit string interpreted as a value of the
    # result type" (F2018 16.9.72 DBLE, 16.9.163 REAL, 16.9.45 CMPLX) — i.e.
    # the exact bit pattern, never the integer's arithmetic value.  Emitting
    # the integer value made ``real(z'50CB9F09')`` the number 1355521801
    # converted to REAL instead of the REAL whose bits those are
    # (gap_dg_boz_dble, gap_dg_boz_11, gap_dg_boz_9).
    #
    # The bit copy itself is the runtime's TRANSFER (its general overload
    # copies min(sizeof) bytes from an integer), so no second spelling of the
    # bit-copy operation is introduced here.
    _boz_name = (expr.name or "").upper()
    if _boz_name in _BVA:
        _bw = _boz_result_width(_boz_name, raw_args, _sel_kind_value, ctx)
        if _bw in (4, 8):
            _boz_elem = default_real_type_name(_bw)
            for _bi, _ba in enumerate(raw_args):
                _bh = getattr(_ba, 'expr', _ba)
                from src.hir.nodes import HirLiteral as _HirLit
                if isinstance(_bh, _HirLit) \
                        and getattr(_bh, 'boz', False):
                    args_exprs[_bi] = CppFunctionCall(
                        name=_rn("TRANSFER", ctx.int_width, ctx.real_width),
                        args=[args_exprs[_bi],
                              CppFunctionCall(name=_boz_elem, args=[],
                                              is_intrinsic=True)],
                        is_intrinsic=True)
    # The intrinsic this reference DENOTES, which a USE-rename can redirect
    # (``module reduction5`` declares ``intrinsic min, max`` and the caller
    # writes ``use reduction5, min => max, max => min``, so its ``max(1,5)``
    # is the MINIMUM — F2018 11.2.2 rebinds the local name to the used
    # module's entity).  Read from the alias authority, exactly as every
    # other renamed reference is.
    _iname = _intrinsic_identity(_local_spelling, ctx)
    # A kind-less conversion intrinsic (INT(x), FLOAT(x)) stores through the
    # file's DEFAULT kind, so its target width comes from the file's flags —
    # resolved by the table's own authority, never re-spelled here.
    #
    # The bit family is the exception the table itself names: its ``{w}`` is
    # the OPERAND's kind (OPERAND_KIND_INTRINSICS), so an INTEGER(8) operand
    # instantiates the 8-byte helper whatever the file default is.  Reading
    # it off the operand's own ``cpp_type`` is the type-resolution authority;
    # a bare literal carries the file's default as its type, so the fallback
    # below is the same answer for it.
    _int_width = ctx.int_width
    if _iname.upper() in OPERAND_KIND_INTRINSICS:
        _ow = widest_integer_operand_width(
            getattr(_a, 'cpp_type', None) for _a in raw_args
            if _a is not None)
        if _ow is not None:
            _int_width = _ow
    c_name = _rn(_iname, _int_width, ctx.real_width)
    # MAXLOC / MINLOC's KIND selector chooses the RESULT's integer width
    # (F2018 16.9.123: "the result is of type integer ... of the kind
    # KIND"), overriding the file's default width the table's ``{w}``
    # carries.  A kind that does not resolve statically keeps the default —
    # the historical spelling — rather than guessing a width.
    # The same substitution serves the inquiries whose KIND selector fixes an
    # INTEGER result's width (``intrinsics.INTEGER_KIND_RESULT_INTRINSICS``):
    # ICHAR/LEN/INDEX/... are spelled with ``{w}`` for the file's default
    # width, and a resolved selector overrides it.  Only widths this
    # transpiler has a type for are accepted — an unknown kind keeps the
    # default spelling rather than naming a type that does not exist.
    from src.intrinsics import (INTEGER_KIND_RESULT_INTRINSICS as _IKR)
    _int_width_ok = _sel_kind_value in (1, 2, 4, 8)
    if _sel_kind_value is not None and _int_width_ok and (
            expr.name.upper() in ("MAXLOC", "MINLOC")
            or expr.name.upper() in _IKR):
        # The table entry already carries the ``<f2c_i{w}>`` template
        # argument, so the width is substituted into it — the same designator
        # ``runtime_name`` resolves, never a second spelling of the name.
        c_name = FORTRAN_INTRINSIC_TO_C.get(
            expr.name.upper(), expr.name).replace(
                "{w}", str(_sel_kind_value))

    # A GENERIC intrinsic's runtime helper follows the operands' type, not the
    # name alone: ``MAX``/``MIN`` map to the r8 helper in the flat table, so an
    # INTEGER ``MAX(i, j)`` became ``f2c::max_double`` and list-directed output
    # printed ``7.0000000000000000`` where gfortran prints ``7`` (round-25
    # audit, F2).  The type comes from the operand's own ``cpp_type`` — the
    # authority ExprTypeResolutionPass already set — never from rendered
    # type-name text.  A type class the table does not cover keeps the flat
    # entry, so an unmodelled case does not silently change.
    _td = _type_directed_name(_iname, raw_args)
    if _td is not None:
        c_name = _td
    # CMPLX / COMPLEX: the RESULT kind is a semantic fact the type pass
    # already decided (the arguments' kind, F2018 16.9.45), while the flat
    # table names only the single-precision helper.  Under --real8 a bare
    # ``complex`` IS COMPLEX*16, so ``cmplx(60.0, r)`` typed f2c_c16 but the
    # call still returned f2c_c8 — the value was then read through a
    # COMPLEX*16 dummy and the garbage imaginary part became a huge LEN
    # (measured: gap_dg_char_result_5's f4, std::bad_alloc).  The node's own
    # resolved type is the authority for the helper's width, exactly as it is
    # for every other typed expression; DCMPLX's entry names the wide helper.
    if (expr.name or "").upper() in ("CMPLX", "COMPLEX"):
        _op_sizes = set()
        for _ca in raw_args:
            _ce = getattr(_ca, 'expr', _ca)
            _op_sizes.add(getattr(getattr(_ce, 'cpp_type', None), 'size', 0))
        if len(_op_sizes) == 1 and _op_sizes == {8}:
            # CMPLX's result kind follows its OPERANDS (F2018 16.9.45) when
            # no KIND is written: under --real8 a bare ``complex`` IS
            # COMPLEX*16, so ``cmplx(60.0, r)`` of two default REALs must be
            # built at double precision.  The flat table names only the
            # single-precision helper, so the call returned f2c_c8 and the
            # value was read back through a COMPLEX*16 dummy — the garbage
            # imaginary part became a huge LEN (measured:
            # gap_dg_char_result_5's f4, std::bad_alloc).  Operands of
            # DIFFERENT widths keep the historical spelling: which operand
            # fixes the kind there is not something this build states, and
            # cmplx_selector_is_not_an_operand pins that answer.
            c_name = _rn("DCMPLX", ctx.int_width, ctx.real_width)
    # ``ATAN(Y, X)`` — the TWO-argument form of the generic arctangent is the
    # four-quadrant ATAN2 (F2018 16.9.16: ATAN's second dummy is optional and
    # present means "arctangent of Y/X in the proper quadrant").  The flat
    # table maps ATAN to ``std::atan``, which takes ONE argument, so the call
    # had no candidate at all (measured: gap_dg_atan2_1's
    # ``atan(1.0, i/10.0)``).  The arity is what selects the helper, and the
    # second name comes from the same table (ATAN2's entry) rather than being
    # spelled here.
    if expr.name.upper() == "ATAN" and len(raw_args) == 2:
        c_name = _rn("ATAN2", ctx.int_width, ctx.real_width)

    # F2018 16.9.135/.168: MAX/MIN drop an ABSENT OPTIONAL argument from the
    # reduction ("as if it were not present"), which no by-value helper can
    # express — a neutral element does not exist (MAX(-5, absent) is -5, not
    # max(-5, 0)).  An argument that IS the optional dummy is absent exactly
    # when its ABI slot is null; the dummy itself has no body binding
    # (``_is_optional_dummy``: every use is inlined from the slot), so the
    # bare reference dereferenced nullptr (measured: SIGSEGV in
    # gap_dg_min_max_optional_1/5).  The runtime's ``*_optional`` helpers take
    # the (present, value) pair the slot already carries.
    if expr.name.upper() in ("MAX", "MIN"):
        _opt_terms: List[str] = []
        _any_optional = False
        _is_char = False
        from src.cpp_ir.cpp_types import CppStringType as _CStrT
        from src.abi.types import type_to_string as _t2s
        for _i, _a in enumerate(raw_args):
            _slot = optional_dummy_void_slot(
                _a.name.lower() if isinstance(_a, _HirVar) else "", ctx)
            if _slot is None:
                _val = args_exprs[_i].render()
                if isinstance(getattr(_a, 'cpp_type', None), _CStrT):
                    # A CHARACTER term's VALUE is its declared-length text;
                    # the runtime's one adapter for that is ``str_value``.
                    _is_char = True
                    _val = "{}({})".format(char_value_fn_name(), _val)
                _opt_terms.append("{{true, ({})}}".format(_val))
                continue
            _any_optional = True
            if isinstance(_a, _HirVar) and _declared_param_attr(
                    _a.name.lower(), ctx, 'is_assumed_char'):
                # An assumed-length CHARACTER dummy's slot holds the
                # actual's BUFFER and its width is the hidden length slot the
                # prologue already resolved — so the term is a view over that
                # pair, never a dereference of an ``fstring`` object living at
                # the buffer's first bytes.
                from src.abi.calling import (
                    hidden_len_safe_name as _hln)
                from src.abi.mangle import safe_ident as _si
                _is_char = True
                _opt_terms.append(
                    "{{{} != nullptr, std::string({} ? "
                    "static_cast<const char*>({}) : \"\", {} ? "
                    "static_cast<std::size_t>({}) : 0)}}".format(
                        _slot, _slot, _slot, _slot,
                        _hln(_si(_a.name.lower()))))
                continue
            _at_t = getattr(_a, 'cpp_type', None) or expr.cpp_type
            _at = _t2s(_at_t) if _at_t is not None else ""
            _opt_terms.append(
                "{{{0} != nullptr, ({0} ? *static_cast<{1}*>({0}) : {1}{{}})}}"
                .format(_slot, _at))
        if _any_optional:
            # A CHARACTER reduction compares and answers CHARACTER VALUES, so
            # every term is handed over in the ``std::string`` value form and
            # the runtime pads them to their common length — the same rule
            # ``min_str``/``max_str`` apply (F2018 10.1.5.2.1).
            _et = getattr(expr.cpp_type, 'element_type', None) \
                or expr.cpp_type
            _rt = "std::string" if _is_char or isinstance(
                _et, _CStrT) else (_t2s(_et) if _et is not None else "")
            return CppLiteral(value="{}(std::initializer_list<std::pair<bool, "
                                    "{}>>{{{}}})".format(
                                        _rn(expr.name.upper() + "_OPTIONAL"),
                                        _rt, ", ".join(_opt_terms)))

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
        return _lower_intrinsic_elemental_call(c_name, raw_args, ctx,
                                               intrinsic_name=expr.name)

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
        return _lower_intrinsic_elemental_call(c_name, raw_args, ctx,
                                               intrinsic_name=expr.name)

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
    from src.intrinsics import VALUE_KIND_INTRINSICS as _VKI
    if expr.name.upper() in frozenset({"HUGE", "KIND", "SIZEOF",
                                       "RADIX", "DIGITS", "RANGE"}) \
            or expr.name.upper() in _VKI:
        args_exprs = [
            CppFunctionCall(name=default_int_type_name(ctx.int_width), args=[a])
            if _is_bare_int_literal(arg_hir[_i]) else a
            for _i, a in enumerate(args_exprs)
        ]
        # …and the VALUE operand's own KIND, when C++ would lose it.  Its
        # result kind is the operand's (the same rule the literals above
        # spell for the default width), and an INTEGER(1)/(2) expression in
        # C++ is an ``int``: the runtime helper then deduces a 32-bit
        # result.  The HIR states the kind (``cpp_type``); a static_cast
        # back to it is what the standard says the type IS, not a
        # conversion the program asked for.
        if expr.name.upper() in _VKI and args_exprs and arg_hir:
            _t0 = getattr(arg_hir[0], 'cpp_type', None)
            if _t0 is not None and _narrower_than_int(_t0):
                from src.abi.types import type_to_string as _tts_k
                from src.cpp_ir.expressions import CppStaticCast as _CSCk
                args_exprs[0] = _CSCk(target_type=_tts_k(_t0),
                                      inner=args_exprs[0])
    # HUGE / TINY / EPSILON / the numeric MODEL inquiries read the argument's
    # TYPE, never its value (F2018 16.9.98/132/166; ``BIT_SIZE`` 16.9.31 says
    # so outright), so an ARRAY argument is legal and its type is the
    # ELEMENT's — the same rank-is-part-of-the-type rule the KIND branch
    # below states.  The runtime helper is ``template<typename T> T f(T)``
    # reading ``std::numeric_limits<T>``, so handing it the container deduced
    # ``T = arr<...>`` and the inquiry answered nonsense (measured:
    # gap_dg_array_2's ``abs(CS(1) - sqrt(...)) > epsilon(cs)``, which
    # produced an ``arr<f2c_l4>`` where the comparison needed a bool).
    # A value-initialized element stands in: the helper never reads it.
    from src.intrinsics import TYPE_ONLY_INQUIRY_INTRINSICS as _TOI
    if expr.name.upper() in _TOI and len(args_exprs) == 1:
        from src.cpp_ir.cpp_types import CppArrayType as _CATi
        _inq_t = _declared_type_of(raw_args[0] if raw_args else None, ctx)
        if isinstance(_inq_t, _CATi) and _inq_t.element_type is not None:
            from src.abi.types import type_to_string as _tts_i
            args_exprs[0] = CppLiteral(
                value=f"{_tts_i(_inq_t.element_type)}{{}}")
    # ``KIND(array)`` — F2018 16.9.100 makes the result the kind of the
    # ARGUMENT's type, and an ARRAY's type is an array (15.5.2.4 p2: rank is
    # part of the type), whose kind is its ELEMENT's.  The runtime helper
    # takes a scalar and reads its type, so handing it the container matched
    # no overload (measured: gap_dg_zero_sized_8's ``kind(z)`` over
    # ``integer, parameter :: z(0)``).  A value of the element type keeps the
    # answer with the one authority that defines it (`f2c::kind`), rather
    # than a second table of widths here.
    if expr.name.upper() == "KIND" and len(args_exprs) == 1:
        from src.cpp_ir.cpp_types import fundamental_kind as _fk
        _arg_t = _declared_type_of(raw_args[0] if raw_args else None, ctx)
        _k = _fk(_arg_t)
        if _k is not None:
            # The KIND is a compile-time fact of the argument's declared
            # type, which is also what the semantic layer used to type this
            # call — folding it here keeps the two from disagreeing, and
            # gives an ARRAY argument (whose container has no ``kind``
            # overload) the element's answer (F2018 16.9.100).
            #
            # The whole CALL is replaced, not just its operand.  Substituting
            # the constant for the ARGUMENT left ``f2c::kind(<constant>)``,
            # which asks the C++ literal for ITS kind: ``KIND(JJ)`` with
            # ``IMPLICIT INTEGER*8 (J)`` emitted ``f2c::kind(8)`` and printed
            # 4 — C++'s own ``int`` width — where the source says 8
            # (measured: implicit_character_kind).  ``_k`` already IS the
            # answer, so it is what the expression becomes.
            return CppLiteral(value=str(_k), lit_type="INTEGER")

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
    from src.intrinsics import CAST_KIND_INTRINSICS as _CAST_INTRINSICS
    if expr.name.upper() in _CAST_INTRINSICS and len(raw_args) >= 2:
        kind_val = _intrinsic_kind_arg(raw_args[1], ctx)
        if kind_val is not None:
            # A selector whose value came from ``KIND(<default-kind literal>)``
            # evaluates to ``KIND_DEFAULT`` — 0, the marker ``kind_defaults``
            # documents as "the build decides" — because ``kind`` is a
            # field of the BUILD, not of the source (``-fdefault-real-8``
            # makes ``KIND(1.e0)`` 8).  Spelling that marker literally named
            # a type the runtime does not define: ``real(c, s)`` with
            # ``s = kind(1.e0)`` emitted ``static_cast<f2c_r0>`` (measured:
            # gap_dg_power1, gap_dg_parameter_array_element_2) — a C++
            # compile error, while the SAME selector rendered as ``4`` in the
            # declaration of ``s``.  The build's own width is the authority,
            # and it is the one this context carries.
            if kind_val == 0:
                kind_val = (ctx.int_width
                            if expr.name.upper() in ("INT", "IFIX", "IDINT")
                            else ctx.real_width)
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
            # The selector is an OPERAND TO DROP whether or not its VALUE is
            # resolvable (see above): passing it emitted
            # ``cmplx_float(e, f, f2c::kind(_ret_d_))`` — three arguments to a
            # two-argument constructor, and a kind expression that is not a
            # constant at all (gap_dg_f2c_1).  Only the RESULT TYPE needs the
            # value, and when it is not statically known the historical
            # constructor stands.
            args_exprs = args_exprs[:_kind_pos]
        else:
            # The KIND_SELECTOR_VALUE_ARITY block above already dropped this
            # intrinsic's trailing selector (CMPLX is listed there), so the
            # value it resolved is the only record of the result's width.
            kind_val = _sel_kind_value
        if kind_val is not None:
            c_name = complex_ctor_for_kind(kind_val)

    # LEN of an ASSUMED-LENGTH CHARACTER dummy is a property of the DUMMY, not
    # of its current association: ``CHARACTER(*)`` fixes the length when the
    # procedure is entered (F2018 15.5.2.4 / 7.4.4.2), and NULLIFY or
    # ALLOCATE move only the address.  The prologue binds that length as
    # ``_f2c_len_<name>_safe``, so LEN names it rather than reading the
    # binding's current ``len_`` — which a ``NULLIFY`` had reset to zero
    # (measured: gap_dg_allocate_char_star_scalar_1 printed LEN 0 for a
    # ``character(5), pointer`` actual whose assumed length was 5).
    if expr.name.upper() == "LEN" and len(raw_args) == 1:
        _len_a = raw_args[0]
        if isinstance(_len_a, _HirVar) \
                and _is_unit_param(_len_a.name.lower(), ctx) \
                and _declared_param_attr(_len_a.name.lower(), ctx,
                                         'is_assumed_char'):
            from src.abi.calling import hidden_len_safe_name as _hlsn
            _len_sym = ctx.global_symbols.get(_len_a.name.lower())
            _len_safe = (getattr(_len_sym, 'cpp_name', '') or '') \
                or _safe_ident(_len_a.name.lower())
            # ``LEN``'s result is a DEFAULT INTEGER (F2018 16.9.108), not the
            # hidden slot's width: the slot is whatever the ABI carries, while
            # the result's kind is the build's default.  Returning the slot
            # directly gave a 4-byte answer under ``-fdefault-integer-8``, and
            # list-directed output then padded it to an 11-character field
            # where the reference writes 21 (measured:
            # gap_string_array_declarations_variant, i8_ifort only, on
            # ``print *, size(n,1), len(n)`` — the SIZE answer, which already
            # goes through the typed path, was right and LEN was not).
            _len_val: CppExpression = CppVariableRef(name=_hlsn(_len_safe))
            if ctx.int_width != 4:
                _len_val = CppStaticCast(
                    inner=_len_val,
                    target_type=default_int_type_name(ctx.int_width))
            return _len_val

    # PRESENT intrinsic: pass the void* pointer directly, not the dereferenced
    # typed reference (which doesn't exist for optional params).  Keyed on the
    # Fortran intrinsic name (铁律 6c) — the resolved table value may change.
    if expr.name.upper() == "PRESENT":
        present_args: List[CppExpression] = []
        for i, a in enumerate(raw_args):
            # ``raw_args`` holds unwrapped expressions (see _call_args_exprs);
            # a missing one has no name to test for PRESENT.
            a_name = a.name.lower() if isinstance(a, _HirVar) else None
            _slot = optional_dummy_void_slot(a_name or "", ctx)
            if _slot is not None:
                # Use void* pointer name (_p_<name>) directly
                present_args.append(CppVariableRef(name=_slot))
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
    # A strided section renders the runtime's strided proxy (an
    # ``arr<T,N>::slice_proxy``), which is likewise not a ``const arr&`` — so
    # it takes the SAME materialization; the wrap therefore keys on the
    # section form alone (numeric_slice, not whole_array), never on the step.
    for _i, _ae in enumerate(args_exprs):
        if isinstance(_ae, CppFunctionCall) and _ae.name == _rn("PART_REF") \
                and expr.name.upper() not in OPERAND_AS_WRITTEN_INTRINSICS \
                and expr.name.upper() not in OPERAND_IDENTITY_INTRINSICS:
            # A whole-array PART REFERENCE (``sum(a%c)``) is a PROJECTION over
            # the base, not a container: it exposes ``size()`` but no
            # contiguous ``data()``, so the buffer-reading intrinsics'
            # ``array_like_rank1`` accept does not bind it ("no matching
            # function for call to sum(part_ref_view<...>)").  ``to_arr()`` is
            # the runtime's one materialization hook for exactly this shape —
            # a value-reading use of a non-owning array reference — and it
            # walks the projection in flat column-major order, which is the
            # order these reductions read.  Shape inquiries keep the view
            # (same exception as the sections below): materializing is a flat
            # rank-1 temporary and would lose the base's shape.
            args_exprs[_i] = CppMethodCall(target=_ae, method="to_arr", args=[])
        if isinstance(_ae, CppSubstringRef) and _ae.numeric_slice:
            if expr.name.upper() == "IS_CONTIGUOUS":
                # The SECTION's own strides ARE the answer (F2018 16.9.96),
                # and a materialized copy is dense by construction — so the
                # section is handed over as written and the runtime answers
                # from the handle (``intrinsics.OPERAND_AS_WRITTEN_INTRINSICS``
                # states why every such inquiry must be).
                _ic = _pointer_section_contiguity(raw_args[_i], _ae, ctx)
                if _ic is not None:
                    # The ANSWER, not an operand: a section of a pointer has
                    # no contiguousness to ask an object, so the inquiry IS
                    # the stride comparison and there is nothing left for
                    # ``f2c::is_contiguous`` to receive.
                    return _ic
                _refuse_contiguity_of_a_pointer_section(raw_args[_i], ctx)
            if _ae.whole_array \
                    and expr.name.upper() in OPERAND_AS_WRITTEN_INTRINSICS:
                # A WHOLE-array 1-D section (``A(:)`` / ``A(lb:)``) renders as
                # the BARE array — a value optimization that is exactly right
                # for a consumer reading elements, and exactly WRONG for an
                # inquiry whose answer IS the operand's own shape: the bare
                # array answers its PARENT's declared lower bound, while a
                # section is 1-based in every dimension (F2018 16.9.109 — a
                # section is not a whole array, so ``LBOUND`` answers 1).
                # Measured: ``LBOUND(T1(:),1)``/``UBOUND(T1(:),1)`` on
                # ``T1(0:3)`` answered 0/3 where gfortran answers 1/4
                # (gap_dg_associate_24's ``Q2 => T1(:)``).  The section states
                # the fact itself, so ask the section: ``sec::all`` resolves to
                # the array's own extent and the runtime's section overloads
                # answer rank/extents without materializing a flat temporary —
                # the same exception the CppSliceRef branch below already
                # makes, for the same reason.
                _ae.whole_array = False
                _ae.lo = None
                _ae.hi = None
            elif not _ae.whole_array:
                if expr.name.upper() == "IS_CONTIGUOUS":
                    # Keep the SECTION: its strides are the answer, and the
                    # materialized copy would answer for the temporary.
                    pass
                else:
                    args_exprs[_i] = CppMethodCall(target=_ae, method="to_arr",
                                                   args=[])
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
        # The ONE exception is the inquiries whose result IS a property of the
        # operand itself (``intrinsics.OPERAND_AS_WRITTEN_INTRINSICS``): they
        # ask the section for its rank, extents or strides, and this
        # materialization is exactly what throws those away — it is a flat
        # rank-1 temporary.  Measured: ``SHAPE(a(1:1, i:j:1))`` answered
        # ``(0)`` where gfortran answers ``(1, 0)``.  The section states
        # those facts itself (``arrs_section::section_rank/section_extent``,
        # its own steps), so it is passed on as written and the runtime's
        # section overloads of SHAPE/LBOUND/UBOUND/IS_CONTIGUOUS read them.
        elif isinstance(_ae, CppSliceRef) and not _ae.raw_array \
                and expr.name.upper() not in OPERAND_AS_WRITTEN_INTRINSICS \
                and expr.name.upper() not in OPERAND_IDENTITY_INTRINSICS:
            # A section whose EVERY subscript is a triplet keeps the parent's
            # rank (F2018 9.5.3.2), and an intrinsic with a DIM= argument has
            # to see that rank (``MINLOC(b(::2,::2), DIM=1)``).  A native
            # descriptor's slice_view::to_arr() is ALREADY rank-preserving;
            # an ``f2c::arr`` brace section's arrs_section::to_arr() is the
            # flat form, so it takes ``to_arr_ranked`` — and only this
            # lowering knows which form it wrote (a scalar subscript would
            # reduce the rank, and keeps the flat hook).
            _all_ranges = (len(_ae.slices) >= 2
                           and not _ae.descriptor_slice
                           and all(r.kind == "range" for r in _ae.slices))
            args_exprs[_i] = CppMethodCall(
                target=_ae,
                method=("to_arr_ranked" if _all_ranges else "to_arr"),
                args=[])

    from src.intrinsics import RANK_INQUIRY_INTRINSICS as _RANK_INQ
    if expr.name.upper() in _RANK_INQ:
        # ``RANK(ARRAY)`` is the OPERAND's rank — a compile-time fact of its
        # declaration (F2018 16.9.157), so it folds to the integer it is
        # rather than naming a runtime helper that has no operand to read it
        # from.  ``None`` (an operand whose rank the HIR does not state)
        # keeps the loud failure instead of a guessed number.
        _rank_v = _rank_of_operand(raw_args[0] if raw_args else None, ctx)
        if _rank_v is not None:
            return CppLiteral(value=str(_rank_v))
    if c_name:
        # ``NULL(MOLD)``: the mold states the RESULT TYPE only (F2018
        # 16.9.124) — the value is always the same disassociated pointer, and
        # the runtime helper (``f2c::null_ptr``) takes no operand.  Passing
        # the mold through emitted ``f2c::null_ptr(l)``, which does not
        # compile (gap_dg_pr21177).
        if expr.name.upper() == "NULL":
            args_exprs = []
        # Rank-generic RESHAPE: derive the result rank R from the
        # compile-time SHAPE literal length (CppInitializerList), so the
        # runtime can return any rank — Fortran RESHAPE supports arbitrary
        # result rank, not just 2-D.
        #
        # A COMPUTED shape (``RESHAPE(SOURCE, SHAPE(ARRAY))``) has its rank in
        # no C++ type either: ``SHAPE(...)`` is always ``arr<int, 1>``.  The
        # rank is still known — it is the RESULT's rank, which the typed HIR
        # already carries for this very call (``ExprTypeResolutionPass``
        # resolves RESHAPE's rank as the SHAPE selector's length,
        # ``intrinsics.ARRAY_TRANSFORM_INTRINSICS``).  Reading it from
        # ``expr.cpp_type`` is what keeps this on ONE authority; the runtime's
        # shape argument cannot say it, and the historical 2-D overload the
        # old code fell back to silently truncated a rank-3 result to its
        # first two extents (measured: gap_dg_maxloc_8's
        # ``RESHAPE(data60, SHAPE(a))`` for a 3x4x5 ``a`` produced 12
        # elements, then overran the buffer writing 20).
        if expr.name.upper() == "RESHAPE" and len(args_exprs) >= 2:
            # The RESULT RANK is the typed HIR's answer whenever the typer
            # gave one — it is the Fortran fact (``SIZE(SHAPE)``, F2018
            # 16.9.163), computed from the SHAPE selector's own ac-values,
            # whose LENGTH is the SUM of their sizes: ``(/dmmy, 2/)`` over a
            # ``dmmy(3)`` names FOUR dimensions, while the brace list this
            # lowering holds has two ENTRIES (gap_dg_reshape_6).  Counting
            # the list's elements is only the fallback for a call the typer
            # left untyped — a literally-spelled shape of scalar values,
            # where the two counts agree.
            from src.cpp_ir.cpp_types import CppArrayType as _CArrT
            _res_t = getattr(expr, 'cpp_type', None)
            if isinstance(_res_t, _CArrT) and _res_t.extents:
                c_name = f"{c_name}<{len(_res_t.extents)}>"
            elif isinstance(args_exprs[1], CppInitializerList):
                c_name = f"{c_name}<{len(args_exprs[1].elements)}>"
        # REDUCE(ARRAY, OPERATION [, DIM, ...]) — F2018 16.9.161.  OPERATION
        # crosses the ABI as the opaque ``void*`` every procedure actual does,
        # and the runtime's kernel calls it through a TYPED function pointer
        # (``T (*)(void*, void*)``): the opaque-to-typed cast is the ABI's own
        # fact, so it is spelled HERE, exactly as a call through a procedure
        # pointer is, and never re-derived inside the runtime.  The element
        # type is ARRAY's, which is also OPERATION's two dummy types and its
        # result (16.9.161 p3: OPERATION's arguments "have the same type and
        # type parameters as ARRAY").
        if expr.name.upper() == "REDUCE" and len(args_exprs) >= 2:
            from src.cpp_ir.cpp_types import CppArrayType as _CArrR
            from src.abi.types import type_to_string as _t2s_r
            _arr_t = getattr(raw_args[0], 'cpp_type', None)
            if isinstance(_arr_t, _CArrR):
                _arr_t = _arr_t.element_type
            if _arr_t is not None:
                _arr_s = _t2s_r(_arr_t)
                args_exprs[1] = CppReinterpretCast(
                    target_type=f"{_arr_s} (*)(void*, void*)",
                    inner=args_exprs[1])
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
        # A COMPLEX operand of an INTEGER-valued conversion (``INT``/``IFIX``/
        # ``IDINT``/``INT2``/``INT4``/``INT8``): the standard's conversion is
        # over the operand's REAL part (F2018 16.9.109 ``INT(A)`` with A
        # complex is the integer nearest toward zero to the real component),
        # and ``static_cast<f2c_i4>`` of a ``f2c_c8`` OBJECT has no candidate
        # at all — the cast the table spells is a scalar conversion, which a
        # complex is not (measured: gap_dg_char_result_6's
        # ``character(len=int(c))``, "invalid 'static_cast' from type
        # 'f2c::scalar_ptr<f2c_c8>' to type 'f2c_i4'").  The part is a member
        # of the runtime's own complex struct (``COMPLEX_PART_FIELDS``), so
        # no new runtime entry is invented here.
        if len(args_exprs) == 1 and _conv in _INT_RESULT_CONVERSIONS:
            from src.intrinsics import COMPLEX_PART_FIELDS as _CPF
            from src.hir.owning import descriptor_element_type as _det
            _raw_t = getattr(raw_args[0], 'cpp_type', None)
            _op_t = _det(_raw_t) or _raw_t
            if is_complex_cpp_type(_op_t):
                # The part is a member of the COMPLEX VALUE.  When the
                # operand is a POINTER/ALLOCATABLE descriptor the value is
                # the object it holds, and member lookup does not reach it
                # implicitly (C++ resolves a member in the operand's own
                # type first, and ``scalar_ptr`` has no such member), so the
                # descriptor is dereferenced through its own ``operator T&``
                # — ``(*c).r``.  WHICH of the two the emitted operand is is
                # a question about its DECLARATION, not about the HIR node's
                # ``cpp_type``: the resolver types a component reference by
                # the component's own type (``f2c_c8``) whatever descriptor
                # stands in front of it, so the symbol table — the same
                # authority every other "is this object a descriptor" answer
                # reads — is asked here.
                _nm = (getattr(raw_args[0], 'name', '') or '').lower()
                _sym = ctx.global_symbols.get(_nm) if _nm else None
                _decl_t = getattr(_sym, 'cpp_type', None) if _sym else None
                _tgt = args_exprs[0]
                if is_scalar_descriptor_type(_decl_t):
                    # ``scalar_ptr``'s auto-dereference is a CONVERSION
                    # OPERATOR, and C++ looks the member up in the operand's
                    # own type before applying any conversion — so the
                    # pointee is reached by spelling the conversion it
                    # offers (``operator T&``), which is what a
                    # ``static_cast`` to the element type does.
                    from src.abi.types import type_to_string as _tts
                    _tgt = CppStaticCast(
                        target_type=_tts(_op_t) + "&",  # type: ignore[arg-type]
                        inner=_tgt)
                args_exprs = [CppMemberAccess(target=_tgt, member=_CPF["re"])]
        # An intrinsic whose arguments must be EVALUATED in source order
        # (``intrinsics.ORDERED_ARGUMENT_INTRINSICS``).  MERGE evaluates all
        # three actuals (F2018 16.9.129), and C++ leaves argument order
        # unspecified, so the call is written through an operand aggregate
        # whose initialization is sequenced in declaration order.  The entry
        # point and the aggregate's spelling both come from the table.
        from src.intrinsics import (
            ORDERED_ARGUMENT_INTRINSICS as _ORDERED)
        _ordered = _ORDERED.get((_iname or expr.name).upper())
        if _ordered is not None:
            return CppFunctionCall(
                name=_ordered[0],
                args=[CppAggregateInit(type_name=_ordered[1],
                                       elements=args_exprs)],
                is_intrinsic=True)
        return CppFunctionCall(name=c_name, args=args_exprs, is_intrinsic=True)
    return CppFunctionCall(name=name, args=args_exprs, is_intrinsic=True)


def _lower_array_as_call(name: str, raw_args: List[Optional[HirExpr]],
                         ctx: LowerContext,
                         local_name: str = "") -> CppExpression:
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
    # ``local_name`` keeps the spelling the SOURCE used when this reference
    # arrived through a USE-rename alias: the alias is what identifies the
    # defining module (``module_rename_owner`` is keyed by it), and
    # ``_lower_array_ref`` resolves the alias itself.
    return _lower_array_ref(
        _HirArrRef(name=local_name or name, indices=indices), ctx)


class _IfaceDummyShape:
    """A callee dummy's declaration, read from the interface a call binds by.

    A callee this conversion has no signature for — a procedure POINTER
    variable, a procedure DUMMY, a deferred binding — declares its dummies
    only in the interface its declaration names (F2018 15.4.3.2).  Only the
    facts an ABI slot depends on are modelled here, with the defaults every
    other reader already assumes: whether the dummy is ASSUMED-shape (its
    slot is a descriptor pointer) or not (its slot is the elements), whether
    it is a CHARACTER dummy, and what its declared type is.  Stated as a
    ``CppArrayType`` so ``_callee_dummy_is_assumed_shape`` — the one
    predicate every call form asks — answers for it unchanged.
    """

    __slots__ = ("name", "cpp_type", "is_assumed_char", "intent")

    #: ``None`` for a NON-assumed-shape dummy: its slot is the elements, so
    #: there is no descriptor type to state.  Every consumer already asks
    #: ``isinstance(cpp_type, CppArrayType)``, which that ``None`` answers the
    #: same way as an absent attribute would.
    cpp_type: Optional[CppType]

    def __init__(self, name: str, assumed_shape: bool,
                 type_text: str = "") -> None:
        from src.cpp_ir.cpp_types import (CppArrayType as _CATd,
                                          CppFundamentalType as _CFT)
        self.name = name
        if assumed_shape:
            # The descriptor's ELEMENT type is the interface's declared type,
            # read through the same mapping every declaration goes through.
            # A ``void`` placeholder is not an element: it is emitted
            # verbatim into ``from_contiguous``'s descriptor type, which no
            # array in this runtime can be built as (measured:
            # gap_dg_proc_ptr_comp_23 emitted ``f2c::array<void, 1,
            # f2c::abi>``).  An unmappable text keeps the placeholder, which
            # then fails loudly at that site rather than silently describing
            # the elements as something else.
            _elem: Any = _CFT("void", 0)
            _txt = str(type_text or "").strip()
            if _txt and _txt.upper() != "CHARACTER":
                try:
                    from src.type_mapping import (
                        fortran_to_cpp_type as _f2t,
                        TypeMappingFlags as _TMF)
                    from src.ast_nodes import ScalarType as _ST
                    _mapped = _f2t(_ST(base=_txt, kind=0), _TMF())
                    if _mapped is not None:
                        _elem = _mapped
                except Exception:
                    _elem = _CFT("void", 0)
            self.cpp_type = _CATd(element_type=_elem, extents=[""],
                                  is_assumed_shape=True)
        else:
            self.cpp_type = None
        self.is_assumed_char = "CHARACTER" in str(type_text).upper()
        self.intent = ""


def _shape_is_assumed(dims: Any) -> bool:
    """Whether an interface dummy's recorded dimension list is ``(:)``-style.

    The encoding is the AST's and it is per dimension, so the answer is read
    through ``hir.iface_dummies`` — the ONE reader every call form and the
    descriptor builder share, rather than a copy per site (a copy is what
    drifted here: comparing each DIMENSION's text against ``':'`` answers
    "not assumed" for the ``[[':']]`` every producer actually writes).
    """
    from src.hir.iface_dummies import \
        iface_dummy_dims_is_assumed_shape as _ids
    return _ids(dims)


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
    # A callee this conversion has no SIGNATURE for — a procedure POINTER
    # variable, a procedure DUMMY, a deferred binding — declares its dummies
    # only in the interface its declaration names (F2018 15.4.3.2).  Without
    # them ``_get_callee_param`` answered None for every slot, so the ABI
    # questions that ask the DUMMY (assumed-shape vs explicit-shape, the
    # hidden CHARACTER length) fell to their defaults — and an assumed-shape
    # dummy's descriptor got its ELEMENTS forwarded instead (measured:
    # gap_dg_dummy_procedure_7's ``pcost(x)``).  Same authority as the
    # statement form's keyword fallback.
    _iface_sym = gs.lookup(name) if name else None
    _iface_name = (getattr(_iface_sym, 'proc_interface', '')
                   if _iface_sym is not None else '')
    if not callee_params and _iface_name:
        # The interface can be an EXPLICIT one this conversion does have a
        # definition for — ``procedure(cost1), pointer :: pcost`` names a
        # module function, so ``cost1``'s own signature IS the declaration
        # of the dummies a call through ``pcost`` binds (F2018 R1512: the
        # interface name denotes that procedure).  Asked first, and an
        # INTERFACE BLOCK (no unit of that name) answers through the
        # interface table below.
        from src.hir.callee_sig import callee_signature as _calsig2
        _isig = (_calsig2(ctx, _iface_name.lower()) or {}).get("params") or []
        if _isig:
            callee_params = _isig
        else:
            _idecl = (ctx.iface_param_types or {}).get(_iface_name) or []
            if _idecl:
                # Each dummy's declared ARRAY shape, mapped through the
                # BUILD's flags — the same mapping the emitted declarations
                # take, so an assumed-shape slot describes its elements at the
                # width the rest of the unit uses (``-r8``).  Synthesizing a
                # ``void``-element array here instead emitted
                # ``f2c::array<void, 1, f2c::abi>`` (gap_dg_proc_ptr_comp_23).
                from src.hir.iface_dummies import (
                    iface_dummy_array_type as _idat_e)
                from src.type_mapping import TypeMappingFlags as _TMF_e
                _tmf_e = _TMF_e(int_width=ctx.int_width,
                                real_width=ctx.real_width,
                                compiler=getattr(ctx, 'fortran_compiler',
                                                 'gfortran'))
                callee_params = []
                for _ent in _idecl:
                    _d = _IfaceDummyShape(
                        _ent[0], _shape_is_assumed(
                            _ent[4] if len(_ent) > 4 else ()),
                        _ent[1] if len(_ent) > 1 else '')
                    if _shape_is_assumed(_ent[4] if len(_ent) > 4 else ()):
                        _d.cpp_type = _idat_e(_ent, _tmf_e)
                    callee_params.append(_d)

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
        # Set when this iteration materialized a CHARACTER section / element
        # into a descriptor and already appended its hidden ELEMENT length
        # (same rule as ``_substring_len_added`` above).
        _elem_desc_added = False
        ea = a.expr if hasattr(a, 'expr') else a

        # A parenthesized actual denotes a VALUE (F2018 9.4.2): its slot is
        # the value's, so every designator-keyed classification below is
        # skipped and the generic ``f2c_arg(value_of(...))`` arm is taken.
        _paren_actual = bool(getattr(ea, 'parenthesized', False))
        abi = _parenthesized_actual_abi(
            getattr(a, 'arg_abi', '') or "scalar", ea)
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
        # A parenthesized actual denotes a VALUE (F2018 9.4.2), so the
        # callee must not be handed the enclosed variable's storage.
        if getattr(ea, 'parenthesized', False):
            arg_expr = _parenthesized_actual_value(ea, arg_expr, ctx)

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

        if getattr(a, 'parenthesized', False) and ctx is not None:
            # A PARENTHESIZED actual is an EXPRESSION, not a designator (F2018
            # R1520): it has no definable storage, so its VALUE is copied into
            # a temporary across the call and the callee's writes never reach
            # the source object.  The temporary is a named local registered
            # with the pending-prelude mechanism (the statement form declares
            # one directly — ``call_hir._build_call_args``), which means every
            # branch below must read the TEMPORARY, never ``ea``: the
            # name-keyed arms of this loop would otherwise forward the source
            # object's descriptor or data pointer.
            ctx.char_ret_temp_counter += 1
            _tname = f"_f2c_paren_{ctx.char_ret_temp_counter}"
            # The temporary holds the EXPRESSION's VALUE.  A
            # POINTER/ALLOCATABLE designator's value is the object it
            # designates, not the descriptor — the one rule for that is
            # ``descriptor_arg_object`` (same as the statement form).
            if abi == "descriptor":
                from src.abi.call_lowering import descriptor_value_expr
                arg_expr = descriptor_value_expr(arg_expr)
                abi = "scalar"
            ctx.pending_char_ret.append(
                (_tname, _paren_temp_type(ea, arg_expr, ctx), None, arg_expr))
            _texpr = CppVariableRef(name=_tname)
            _cp_paren = _get_callee_param(i)
            if (_cp_paren is not None
                    and isinstance(_cp_paren.cpp_type, _CAT)
                    and _cp_paren.cpp_type.is_assumed_shape):
                _emit_assumed_shape_descriptor(
                    _cp_paren.cpp_type, _tname, args_with_len, ctx)
            elif abi in ("poly_descriptor", "class_descriptor",
                         "class_descriptor_tagged"):
                # A POLYMORPHIC dummy the temporary is bound to.  The
                # temporary holds the VALUE, and a descriptor is still what
                # the callee binds — so the wrapper is built from the
                # TEMPORARY (its address/type are the value's) exactly as the
                # unnamed arm below builds it from ``arg_expr``.  Skipping
                # this handed the callee ``f2c_arg(_f2c_paren_N)``, the
                # address of a plain scalar, which the callee read as a
                # ``f2c::poly`` and crashed on (measured: gap_dg_pr100551's
                # ``test((result))`` with a ``class(*)`` dummy, SIGSEGV).
                # The descriptor builders are the same two the shared arms
                # use, so the two spellings cannot drift.
                from src.abi.call_lowering import (poly_descriptor_arg,
                                                  class_descriptor_arg)
                _paren_type = getattr(ea, 'cpp_type', None)
                if abi == "poly_descriptor":
                    args_with_len.append(poly_descriptor_arg(
                        _texpr, _paren_type,
                        ctx.int_width, ctx.real_width,
                        poly_rank=getattr(a, 'poly_rank', 0),
                        assumed_rank_dummy=getattr(
                            a, 'poly_assumed_rank', False)))
                else:
                    args_with_len.append(class_descriptor_arg(
                        _texpr, ctx.int_width, ctx.real_width,
                        tagged=(abi == "class_descriptor_tagged"),
                        actual_cpp_type=_paren_type,
                        dynamic_type_tag=getattr(ea, 'parent_view_tag', None)))
            else:
                args_with_len.append(CppF2CArg(
                    inner=_texpr, int_width=ctx.int_width,
                    real_width=ctx.real_width))
            _collect_hidden_char_len(ea, abi, char_len, is_char_callee,
                                     callee_info, gs, ctx, hidden_len_args,
                                     _texpr)
            continue

        if abi in ("class_descriptor", "class_descriptor_tagged"):
            # A polymorphic (``class(t)``) dummy of a NATIVE module procedure
            # takes the compiler's descriptor, not the object's address.  The
            # SHAPE-based ``hasattr(ea, 'name')`` branch below would otherwise
            # claim the actual (it is a plain named variable) and pass the
            # data pointer — the same wrapper the statement form uses answers
            # this, so the two call forms cannot disagree.  ``tagged`` marks
            # the CONVERTED callee, whose dummy reads the actual's dynamic
            # type from the tag word.
            from src.abi.call_lowering import class_descriptor_arg
            args_with_len.append(
                class_descriptor_arg(arg_expr, ctx.int_width, ctx.real_width,
                                     tagged=(abi == "class_descriptor_tagged"),
                                     actual_cpp_type=getattr(
                                         ea, 'cpp_type', None),
                                     # A passed object projected to its
                                     # PARENT part states the actual's own
                                     # dynamic type beside it (F2018
                                     # 15.5.2.4) — the one fact this wrapper
                                     # cannot read off the address.
                                     dynamic_type_tag=getattr(
                                         ea, 'parent_view_tag', None)))
        elif abi == "poly_descriptor":
            # An actual bound to an UNLIMITED POLYMORPHIC (``class(*)``)
            # dummy: the callee's SELECT TYPE reads the value's dynamic type
            # from the tag-carrying descriptor, so the call site builds one
            # from the actual's declared type.  Same wrapper as the statement
            # form (``call_hir``), so the two cannot disagree.
            from src.abi.call_lowering import poly_descriptor_arg
            from src.cpp_ir.cpp_types import is_poly_cpp_type as _is_poly_t
            if _is_poly_t(getattr(ea, 'cpp_type', None)) \
                    and getattr(a, 'poly_rank', 0) == 0:
                # A SCALAR ``class(*)`` actual: its own address IS the
                # descriptor the callee binds (a pointer, exactly as the
                # caller holds one).
                args_with_len.append(CppF2CArg(
                    inner=arg_expr, int_width=ctx.int_width,
                    real_width=ctx.real_width))
                continue
            # The descriptor stores a VALUE, so an actual whose C++ OBJECT is
            # a scalar descriptor hands over the POINTEE, not the descriptor:
            # the object is a descriptor while the expression's type is the
            # pointee's, and tagging the descriptor object as if it were that
            # value emitted ``make_poly(thing, <tag of base>)`` on a
            # ``scalar_ptr<base>`` — no such conversion exists
            # (gap_dg_class_76's ``newContainer(thing)``).  The DECLARED type
            # is the authority for which object the caller holds, the same
            # one the ``descriptor`` arm above reads.
            from src.lowering.call_hir import _call_arg_declared_type
            from src.cpp_ir.cpp_types import is_scalar_descriptor_type as _sd
            from src.hir.owning import descriptor_element_type as _dete
            _poly_expr = arg_expr
            _poly_type = getattr(ea, 'cpp_type', None)
            _declared = _call_arg_declared_type(ea, ctx)
            if _sd(_declared) and not getattr(a, 'poly_rank', 0):
                from src.abi.names import target_value_fn_name as _tvn
                _poly_expr = CppFunctionCall(name=_tvn(), args=[arg_expr])
                _poly_type = _dete(_declared) or _poly_type
            args_with_len.append(poly_descriptor_arg(
                _poly_expr, _poly_type,
                ctx.int_width, ctx.real_width,
                poly_rank=getattr(a, 'poly_rank', 0),
                assumed_rank_dummy=getattr(a, 'poly_assumed_rank', False)))
        elif is_stmt_func:
            args_with_len.append(arg_expr)
        elif _is_array_value_expr(ea, ctx):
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
                _vdesc, _vlen, _ = _mat
                args_with_len.append(_vdesc)
                if _vlen is not None:
                    hidden_len_args.append(_vlen)
                    # The descriptor helper already supplied this actual's
                    # hidden ELEMENT length — the generic collector below must
                    # not append a second slot (the same convention the
                    # CHARACTER-section branch states with the same flag).
                    _elem_desc_added = True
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
        elif abi in ("external_func", "external_dummy"):
            # A procedure ACTUAL — a module procedure named at a
            # ``procedure(iface)`` dummy.  Its value is the CODE ADDRESS, not
            # the name's storage: the statement form delegates this to
            # ``wrap_call_arg``, and the expression form must spell it the
            # same way or the emitted name is one no declaration introduces
            # (``fun_`` for a module procedure of ``cs``).
            from src.hir.proc_owner import module_proc_owner as _mpo
            if abi == "external_func":
                from src.abi.call_lowering import named_procedure_address
                args_with_len.append(named_procedure_address(
                    getattr(ea, 'name', '') or "",
                    _mpo(getattr(ea, 'name', ''), ctx)))
            else:
                # A procedure POINTER/DUMMY carries the address itself: a
                # DUMMY's lives in its ``_p_*`` ABI slot, a local's in its
                # own variable.  ``wrap_proc_pointer_target`` owns both
                # spellings — the same helper a procedure-pointer assignment
                # reads its target through.
                from src.abi.call_lowering import wrap_proc_pointer_target
                from src.hir.nodes import HirVariable as _HV
                if isinstance(ea, _HV) and ctx.global_symbols.is_dummy_param(
                        ea.name.lower()):
                    args_with_len.append(
                        wrap_proc_pointer_target(ea.name.lower(), is_param=True))
                else:
                    args_with_len.append(arg_expr)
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
        elif hasattr(ea, 'name') and not _paren_actual:
            a_gs = gs.get(ea.name.lower())
            # A POINTER array actual bound to a POINTER array dummy: both
            # denote a ``f2c::ptr_array`` DESCRIPTOR, and the callee's slot
            # IS that object (its bounds and extents live in it — F2018
            # 12.5.2.3 makes the association share it).  ``f2c_arg`` would
            # unwrap the pointer to its element buffer, which the callee
            # then reads as the descriptor's own fields (measured:
            # gap_dg_char_result_4's ``f1(ap)`` SIGSEGV'd in ``sum``).
            _cp_ptr = _get_callee_param(i)
            _cp_ptr_t = (getattr(_cp_ptr, 'cpp_type', None)
                         if _cp_ptr is not None else None)
            _a_gs_t = getattr(a_gs, 'cpp_type', None)
            if (isinstance(_cp_ptr_t, CppTemplateType)
                    and _cp_ptr_t.kind == KIND_PTR_ARRAY
                    and isinstance(_a_gs_t, CppTemplateType)
                    and _a_gs_t.kind == KIND_PTR_ARRAY):
                args_with_len.append(CppAddrOf(inner=arg_expr))
                continue
            # Assumed-shape callee dummy → descriptor pointer (the unified
            # assumed-shape ABI).  This REPLACES the whole-array data-pointer
            # wrapping below: the descriptor carries the shape, so no
            # data()/extent() args are emitted for this actual.
            from src.hir.nodes import HirVariable as _HirVar
            # An actual that IS this unit's OPTIONAL scalar dummy carries its
            # presence in its own ABI slot: the value the callee binds is the
            # address in that slot, and it is NULL when the dummy is absent —
            # which F2018 15.5.2.12 requires the callee's dummy to see.  The
            # generic wrapping below re-takes the address of the (absent)
            # value instead, which is a null dereference and loses the
            # presence (measured: SIGSEGV in gap_dg_missing_optional_dummy_1's
            # `isscan` forwarding `back` to `myscan`).
            _scalar_slot = None
            _cp_dims = _get_callee_param(i)
            _act_t = getattr(ea, 'cpp_type', None)
            if _act_t is None and a_gs is not None:
                _act_t = getattr(a_gs, 'cpp_type', None)
            # A POINTER ARRAY actual (``f2c::ptr_array<T>``) bound to an
            # ARRAY dummy.  DeclResolutionPass moves a pointer's rank into
            # that type wrapper and clears ``is_array``, so the whole-array
            # branch below does not recognize it and the actual crossed as a
            # POINTER TO THE WRAPPER object — the callee then read the
            # wrapper's own bytes as elements (measured: ``y(2) /= 2`` in
            # gap_dg_contiguous_8's ``call assumed_size(a(::1))``).  The
            # object the dummy binds is the array's storage, which every
            # container here spells ``data()``.
            if (_cp_dims is not None
                    and isinstance(_cp_dims.cpp_type, _CAT)
                    and isinstance(_act_t, CppTemplateType)
                    and _act_t.kind == KIND_PTR_ARRAY):
                args_with_len.append(CppF2CArg(
                    inner=CppMethodCall(target=arg_expr, method="data",
                                        args=[]),
                    int_width=ctx.int_width, real_width=ctx.real_width))
                continue
            if isinstance(ea, _HirVar) \
                    and isinstance(_act_t, CppFundamentalType) \
                    and not (_cp_dims is not None
                             and isinstance(_cp_dims.cpp_type, _CAT)):
                # Only when the CALLEE's dummy takes the same object the slot
                # holds: an array-shaped dummy takes a data/descriptor pointer
                # instead, so its presence is carried by the binding below.
                _scalar_slot = optional_dummy_void_slot(ea.name.lower(), ctx)
            _is_assumed_shape_dummy = (
                _cp_dims is not None
                and isinstance(_cp_dims.cpp_type, _CAT)
                and _cp_dims.cpp_type.is_assumed_shape
                and isinstance(ea, _HirVar))
            # An ASSUMED-RANK dummy bound to an actual that is not a
            # VARIABLE — a scalar function result, ``sel_rank1(get_tuple(x))``.
            # Such an actual has a ``name`` (the callee's!) and no storage,
            # so the two arms above and below both miss it: the name-keyed
            # one asks the symbol table for the FUNCTION's name, and the
            # value one is not reached because the node carries a name.  The
            # slot then fell to the generic ``f2c_arg`` wrapping, and the
            # callee read the RESULT OBJECT's bytes as a descriptor —
            # ``f2c::rank`` answered 1 for a tuple scalar and took the
            # ``rank (1)`` branch (measured: gap_dg_assumed_rank_21, STOP 1).
            #
            # The rank of a scalar is 0 (F2018 15.5.5.2), and the value is
            # bound to a named temporary first because ``&prvalue`` is not
            # C++.  The descriptor itself comes from the SAME shared builder
            # the whole-array arm uses (``_emit_assumed_shape_descriptor``),
            # so a rank-0 value and a rank-0 variable cannot disagree.
            _assumed_rank_value = (
                _cp_dims is not None
                and isinstance(_cp_dims.cpp_type, _CAT)
                and getattr(_cp_dims.cpp_type, 'is_assumed_rank', False)
                and not isinstance(ea, _HirVar)
                and not isinstance(_act_t, _CAT)
                # A SECTION is an array VALUE, not a scalar one: it crosses
                # as the layout view's own descriptor (the arm below), and
                # its element pointer is not the view object's address
                # (measured: gap_dg_is_contiguous_2's ``fail_ar (b(::2,::1),
                # .false.)``, "cannot convert slice_view<float,2>* to
                # float*").
                and not isinstance(arg_expr, (CppSliceRef,
                                              CppSubstringRef)))
            if _scalar_slot is not None:
                args_with_len.append(CppVariableRef(name=_scalar_slot))
            elif _assumed_rank_value and _cp_dims is not None:
                ctx.char_ret_temp_counter += 1
                _arval = f"_f2c_arval_{ctx.char_ret_temp_counter}"
                ctx.pending_char_ret.append(
                    (_arval, CppFundamentalType("auto", 0), None, arg_expr))
                _emit_assumed_shape_descriptor(
                    _cp_dims.cpp_type, _arval, args_with_len, ctx,
                    scalar_value=True,
                    actual_elem_type=(_act_t if isinstance(_act_t, CppType)
                                      else None))
            elif _is_assumed_shape_dummy:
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
                # A section (``words(5:6)``) or an element of a CHARACTER
                # array denotes an array- or scalar-valued expression with no
                # descriptor, so Fortran associates the dummy through a
                # copy-in temporary (F2018 15.5.5.2).  Materialize it — the
                # same container and descriptor every other array value
                # crosses through — and refuse only the shape this build
                # cannot name.
                _mat = _array_element_value_descriptor(
                    ea, arg_expr, _cp_bad.cpp_type if _cp_bad is not None
                    else None, ctx, None)
                if _mat is not None:
                    _vdesc, _vlen, _ = _mat
                    args_with_len.append(_vdesc)
                    if _vlen is not None:
                        hidden_len_args.append(_vlen)
                    _elem_desc_added = True
                else:
                    raise ValueError(
                        "cannot pass a CHARACTER section / element to the "
                        f"assumed-shape dummy "
                        f"'{getattr(_cp_bad, 'name', '?')}' "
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
                    if external_module_var_is_descriptor(ea.name.lower(), ctx) \
                            or abi_descriptor_actual_ref(
                                ea.name.lower(), ctx) is not None:
                        # Native-Fortran descriptor → .base(), not .data().
                        # ``abi_descriptor_actual_ref`` is the shared
                        # authority for "this name's C++ object IS the
                        # descriptor" (a cross-file module array, an
                        # assumed-shape dummy, or a LOCAL owning descriptor
                        # like ``integer, allocatable :: a(:)``).  An
                        # EXPLICIT-shape dummy takes the DATA pointer, so
                        # ``f2c_arg``'s descriptor overload — which hands
                        # over the descriptor's own address — gave the callee
                        # the descriptor's fields as elements
                        # (gap_dg_intent_out_16: ``zz(2)`` read the shape).
                        #
                        # An ASSUMED-shape dummy is the opposite case and it
                        # is the one whose slot IS a ``fortran_array*``: the
                        # whole descriptor crosses BY ADDRESS, never its
                        # element pointer.  Sending ``.base()`` made the
                        # callee read the FIRST ELEMENT's bytes as the
                        # descriptor — ``x.data`` took the value 3.0's bit
                        # pattern and ``x.size()`` answered 34, so the
                        # multiply walked garbage (measured:
                        # gap_dg_dummy_procedure_7's ``pcost(x)`` forwarding
                        # its own assumed-shape dummy).
                        if _callee_dummy_is_assumed_shape(_get_callee_param(i)):
                            args_with_len.append(CppAddrOf(inner=arg_expr))
                        else:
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
                    # A SECTION of an array bound to an ASSUMED-SHAPE dummy is
                    # an array VALUE, not a storage object: Fortran associates
                    # it through a copy-in temporary (F2018 15.5.5.2) and the
                    # callee binds a DESCRIPTOR, never a bare pointer.  Build
                    # that temporary and its descriptor — the same route the
                    # array-valued forms take; passing ``f2c_arg(section)``
                    # handed the callee a lazy section object's address, which
                    # it read as a descriptor (measured: SIGSEGV inside the
                    # callee, gap_dg_contiguous_8).
                    _cp_sec = _get_callee_param(i)
                    _sec_dummy_t = (getattr(_cp_sec, 'cpp_type', None)
                                    if _cp_sec is not None else None)
                    _sec_is_rank = (isinstance(_sec_dummy_t, _CAT)
                                    and _sec_dummy_t.is_assumed_shape)
                    # An ASSUMED-RANK dummy (``x(..)``) is associated with a
                    # SECTION's own elements (F2018 15.5.2.4), and its rank
                    # is a RUN-TIME property, so the descriptor must state the
                    # section's own shape AND its per-dimension steps.  The
                    # copy-in route below states neither: it densifies through
                    # ``to_arr()``, and the dense temporary's own contiguity
                    # then answered for the section the source wrote — every
                    # ``IS_CONTIGUOUS`` inside the callee read TRUE for a
                    # strided section (measured: gap_dg_is_contiguous_2's
                    # ``fail_ar (b(::2,::1), .false.)``, STOP 3).
                    #
                    # ``slice_view::to_descriptor()`` is the section's own
                    # statement of that descriptor (its bounds are (1:count),
                    # 9.5.3.2; its steps are the subscript step times the
                    # parent's element stride), so the call site needs no
                    # shape arithmetic of its own — and the temporary it
                    # declares is ``auto``, which is exactly the section's
                    # rank.
                    if isinstance(_sec_dummy_t, _CAT) \
                            and getattr(_sec_dummy_t, 'is_assumed_rank',
                                        False) \
                            and isinstance(arg_expr, CppSliceRef) \
                            and getattr(arg_expr, 'descriptor_slice', False):
                        ctx.char_ret_temp_counter += 1
                        _sdnm = f"_f2c_sdesc_{ctx.char_ret_temp_counter}"
                        ctx.pending_char_ret.append((
                            _sdnm, CppFundamentalType("auto", 0), None,
                            CppMethodCall(target=arg_expr,
                                          method="to_descriptor",
                                          args=[])))
                        args_with_len.append(CppAddrOf(
                            inner=CppVariableRef(name=_sdnm)))
                        continue
                    _mat = (_array_value_descriptor(
                        ea, _section_value_expr(arg_expr),
                        _sec_dummy_t, ctx, None)
                        if _sec_is_rank else None)
                    if _mat is not None:
                        _vdesc, _vlen, _ = _mat
                        args_with_len.append(_vdesc)
                        if _vlen is not None:
                            hidden_len_args.append(_vlen)
                            _elem_desc_added = True
                    else:
                        # Array element/slice → f2c_arg (pass by address).
                        # A USE-imported module ALLOCATABLE/POINTER slice
                        # (slice_view — no data()) is packed to a contiguous
                        # temporary first (Fortran copy-in; see
                        # pack_descriptor_slice).
                        #
                        # A NON-CONTIGUOUS section bound to the same
                        # bare-pointer dummy is the same association
                        # (F2018 15.5.5.2) and is packed here too: ``f2c_arg``
                        # would hand over the PARENT's storage at the
                        # section's first element, and the callee's unit-stride
                        # addressing then reads the parent's run (measured:
                        # gap_dg_array_return_value_1's
                        # ``Function_Test(Array(1,:))`` read [1,4,2] for the
                        # row [1,2,3]).
                        _sec_in = arg_expr
                        if _is_array_section_actual(ea, ctx) \
                                and not _section_contiguous(ea):
                            _sec_in = CppMethodCall(
                                target=arg_expr, method="to_arr", args=[])
                        args_with_len.append(CppF2CArg(
                            inner=_pack_descriptor_slice(_sec_in), int_width=ctx.int_width, real_width=ctx.real_width))
            elif a_gs and a_gs.is_assumed_char:
                args_with_len.append(CppDataRef(inner=arg_expr))
            elif a_gs and is_scalar_descriptor_type(a_gs.cpp_type) \
                    and is_fortran_character_cpp_type(a_gs.cpp_type):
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
                #
                # That spelling is the CHARACTER case's alone.  ``.data()``
                # of a NUMERIC/derived ``f2c::scalar_ptr`` is a bare ``T*``,
                # and ``f2c_arg`` has no overload for one: its plain-scalar
                # arm takes the ADDRESS of its argument, i.e. of a temporary
                # pointer, and the callee then reads that stack slot as the
                # object (measured: gap_dg_class_63's ``x%get_vector_value()``
                # handed ``vector_value`` a pointer-to-the-pointer).  The
                # object a plain dummy associates with is the TARGET
                # (F2018 15.5.2.4), and ``descriptor_arg_object`` is the one
                # place that split is stated — the same helper the statement
                # form and the ``descriptor`` arm above use.
                if is_fortran_character_cpp_type(a_gs.cpp_type):
                    args_with_len.append(CppF2CArg(
                        inner=CppDataRef(inner=arg_expr),
                        int_width=ctx.int_width, real_width=ctx.real_width))
                else:
                    from src.abi.call_lowering import descriptor_arg_object
                    from src.lowering.call_hir import (
                        _callee_param_is_descriptor)
                    args_with_len.append(descriptor_arg_object(
                        arg_expr,
                        _callee_param_is_descriptor(
                            callee_params, i, ctx, name)))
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
            elif _actual_is_array_descriptor(ea) \
                    and not _callee_dummy_is_assumed_shape(_get_callee_param(i)):
                # A whole-array COMPONENT whose C++ object IS the
                # native-Fortran descriptor (``t%a`` for an ALLOCATABLE
                # component) bound to an EXPLICIT-shape / assumed-size
                # dummy: the dummy designates the ELEMENTS, so the DATA
                # pointer crosses.  ``f2c_arg``'s descriptor overload hands
                # over the descriptor's own address, which the callee then
                # reads as elements (gap_dg_intent_out_16: ``zz(2)`` read
                # the descriptor's shape fields).  An ASSUMED-shape dummy
                # keeps the descriptor address — that IS its ABI object.
                args_with_len.append(CppMethodCall(
                    target=arg_expr, method="base", args=[]))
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
        elif not _substring_len_added and not _elem_desc_added:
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


def _actual_is_array_descriptor(ea: Any) -> bool:
    """True when *ea*'s C++ object IS the native-Fortran array descriptor.

    The expression-form read of the same question the named-variable path
    answers through ``abi_descriptor_actual_ref`` and the statement form
    through ``is_descriptor_view`` / ``owning_descriptor``: whether an array
    actual denotes its own DESCRIPTOR (``f2c::array<T,N,f2c::abi>``) rather
    than a container with a ``data()`` accessor.  A derived-type COMPONENT
    has no name to look up (``HirMemberAccess`` carries ``member``), so the
    answer comes from the expression's resolved C++ type — the same type the
    declaration layer chose.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CArrType
    t = getattr(ea, 'cpp_type', None)
    if not isinstance(t, _CArrType):
        return False
    return bool(getattr(t, 'owning_descriptor', False)
                or getattr(t, 'is_assumed_shape', False))


def _callee_dummy_is_assumed_shape(cp: Optional[Any]) -> bool:
    """True when the callee's dummy at this position is ASSUMED-shape.

    An assumed-shape dummy's ABI slot receives the array DESCRIPTOR; every
    other array shape (explicit-shape, assumed-size) receives the ELEMENTS.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CArrType
    t = getattr(cp, 'cpp_type', None) if cp is not None else None
    return isinstance(t, _CArrType) and bool(t.is_assumed_shape)


def _callee_wants_char_descriptor(i: int, get_callee_param: Callable[[int], Optional[Any]]) -> bool:
    """True when the callee's dummy at *i* is an assumed-shape CHARACTER
    array — the shape whose ABI slot is a compiler DESCRIPTOR."""
    from src.abi.calling import is_assumed_shape_char_array
    _cp = get_callee_param(i)
    return _cp is not None and is_assumed_shape_char_array(_cp.cpp_type)


def _is_array_value_expr(ea: Any, ctx: Optional["LowerContext"] = None) -> bool:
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
    if isinstance(getattr(ea, 'cpp_type', None), _CArrType):
        return True
    if isinstance(ea, _HBO) and ea.op == "//" and ctx is not None:
        # ``//`` is ELEMENTAL (F2018 10.1.5): with an array operand the
        # result is an array, although the resolver types the node by the
        # scalar element it produces.
        return _has_array_expr_arg([ea.left, ea.right], ctx)
    if isinstance(ea, _HFC) and not ea.is_intrinsic and ctx is not None:
        # An ELEMENTAL procedure applied to an array is an array-valued
        # reference (F2018 10.1.5) even though the resolver types the node
        # by its SCALAR result (the element) — the rank comes from the
        # arguments, which is a fact of the call, not of the return type.
        _nm = resolve_rename((ea.name or "").lower(), ctx)
        _sym = ctx.global_symbols.get(_nm)
        if _sym is not None and getattr(_sym, 'is_elemental', False):
            return _has_array_expr_arg(
                [getattr(a, 'expr', a) for a in (ea.args or [])], ctx)
    if isinstance(ea, _HFC) and ea.is_intrinsic and ctx is not None:
        # The same rule for an intrinsic ELEMENTAL (F2018 10.1.5): this
        # family is decided by the intrinsic table, not by a call's symbol.
        # ``abs((/.../))`` used as an assumed-shape actual is an array
        # VALUE like the constructor inside it (measured:
        # gap_dg_array_constructor_10's bare ``abs((/ ... /))`` argument,
        # which crossed as its data pointer while the constructor-wrapped
        # forms — recognized by node kind — crossed as descriptors).
        from src.intrinsics import ELEMENTAL_INTRINSICS as _ELEM
        if (ea.name or "").upper() in _ELEM:
            return _has_array_expr_arg(
                [getattr(a, 'expr', a) for a in (ea.args or [])], ctx)
    return False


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

    * a MIXED ac-value-list (``[1, 2, (j, j=1,3)]``) whose lowered value is
      still the brace list: a generator is not an element, so that form does
      not compile (the list already lowered to ``ac_values`` carries a
      container and is accepted);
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
    if elem_type is not None:
        # A FINITE POLYMORPHIC array's element type is the tag-carrying
        # SCALAR descriptor (``class_desc<t>``), but the VALUE stored here is
        # the DECLARED type's object — the container holds values, and the
        # call site hands it the declared view (``poly_array::view<t>()``)
        # for any non-polymorphic dummy.  Declaring the temporary at the
        # descriptor would ask the typed view to initialize a container of
        # descriptor OBJECTS (measured: gap_dg_class_to_type_2's
        # ``yy({1,2}).view<foo>()`` against an
        # ``arr<class_desc<foo>,1>``).
        from src.cpp_ir.cpp_types import (CppTemplateType as _CTm,
                                          KIND_CLASS_DESC as _KCDm)
        if isinstance(elem_type, _CTm) and elem_type.kind == _KCDm \
                and elem_type.element_type is not None:
            elem_type = elem_type.element_type
            from src.abi.types import type_to_string as _tts0
            elem_name = _tts0(elem_type)
        # The container holds VALUES, so an assumed-length CHARACTER element
        # (the function-result marker, not an instantiable type) is the
        # owning runtime-length string — see ``_value_container_element``.
        from src.abi.types import type_to_string as _tts
        elem_type, elem_name = _value_container_element(elem_type, _tts)
    _is_ido = isinstance(ea, _HID)
    if not _is_ido and isinstance(value_expr, CppFunctionCall) \
            and value_expr.name == _rn("ido"):
        # An ELEMENTAL expansion's value is the same generator an implied-DO
        # lowers to (``_lower_elemental_expr_call`` emits ``f2c::ido``), so
        # the container is built from it through the same hook.
        _is_ido = True
    if isinstance(ea, _HAC):
        _written = _array_value_declared_rank(ea)
        if rank > 1 or (_written is not None and _written != rank):
            return None
        elems = list(ea.elements or [])
        # A sole ac-implied-do is NOT a bare generator: the constructor
        # lowering already spells it as the container its own resolved element
        # type names (``f2c::ac_values``), so wrapping it in ``to_array``
        # again would ask that walk for an array (no such overload).  Only an
        # ac-value list that still holds a generator in a BRACE list is
        # refused below; every other shape is a value already.
        if any(isinstance(e, _HID) for e in elems) \
                and isinstance(value_expr, CppInitializerList):
            # The brace form is the only spelling that cannot hold a
            # generator; a mixed list that already lowered to a CONTAINER
            # (``f2c::ac_values``, ``_constructor_container``'s spelling for
            # exactly this list) is an array value like any other.
            return None
    if isinstance(value_expr, CppVariableRef):
        # The lowered expression ALREADY names a container — an array-valued
        # call's hidden result temporary is one (``_lower_array_ret_call``
        # returns the ``arr`` it declared).  Fortran's temporary is then that
        # object itself, not a second copy of it, so the container is used
        # where it stands.  Declaring another would copy the whole array on
        # every call.
        return value_expr
    if isinstance(value_expr, CppSubstringRef) \
            and (getattr(value_expr, 'numeric_slice', False)
                 or getattr(value_expr, 'is_char_array', False)) \
            and not getattr(value_expr, 'raw_array', ''):
        # A CHARACTER array SECTION lowers to a substring ref carrying the
        # range (``s0({2, 3})``) — a view, not a container, so the same
        # materialization as the numeric section below applies.
        value_expr = CppMethodCall(target=value_expr, method="to_arr",
                                   args=[])
    if isinstance(value_expr, CppSliceRef) and not value_expr.raw_array:
        # A SECTION is a non-owning view, and ``arr`` has no converting
        # constructor from one — so an array-valued actual that is a section
        # could not bind the temporary it is associated through.  ``to_arr()``
        # is the runtime's one materialization hook (the same one
        # ``_constructor_element`` uses for a strided section), and the
        # temporary being declared here is a copy by construction anyway.
        value_expr = CppMethodCall(target=value_expr, method="to_arr",
                                   args=[])
    if isinstance(value_expr, CppMethodCall) \
            and value_expr.method == "to_arr_ranked" \
            and rank == 1 and value_expr.target is not None:
        # The RANK-PRESERVING hook keeps the SECTION's rank for the
        # descriptor, which is right only when the temporary is declared at
        # that rank.  A rank-ONE container (a rank-one dummy — including an
        # assumed-rank one, which this ABI carries as a rank-one descriptor)
        # takes the flat hook: the two walks differ only in the rank they
        # produce, and a rank-two section cannot initialize a rank-one
        # ``arr`` (measured: gap_dg_PR95196, gap_dg_assumed_rank_25).
        value_expr = CppMethodCall(target=value_expr.target,
                                   method="to_arr", args=[])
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
                            extra_stmts: Optional[list],
                            actual_is_descriptor: bool = False
                            ) -> Optional[Tuple[CppExpression,
                                                Optional[CppExpression],
                                                Any]]:
    """``(&descriptor, hidden_char_len, materialized_temp)`` for an
    ASSUMED-SHAPE dummy bound to an array VALUE, or ``None`` when this build
    cannot spell it.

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
    from src.cpp_ir.cpp_types import is_poly_array_element as _ipae_t
    if _ipae_t(dummy_type.element_type):
        # A POLYMORPHIC array dummy (``class(*)`` or ``class(t)``) takes the
        # tag-carrying descriptor (``runtime/f2c_class_desc.h``), which the
        # caller builds from ITS OWN type — a ``from_contiguous`` mirror over
        # an ``arr<poly,1>``/``arr<class_desc<t>,1>`` would be a container of
        # descriptor OBJECTS.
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
    _elem_from_scalar_char = None
    if _elem_type is None and isinstance(_actual_t, CppStringType):
        # An ELEMENTAL array value: the resolver types the reference by its
        # SCALAR result, and that result IS the element type of the array
        # (F2018 10.1.5).  A result whose width is not a positive constant
        # (the assumed-length marker ``-1``, the "not statically known" 0 of
        # a concatenation) is carried by the owning runtime-length string —
        # the object every caller-owned CHARACTER result buffer already is;
        # a fixed width keeps its ``fstring<N>``.
        _elem_from_scalar_char = _actual_t
        _elem_type = (_actual_t if _actual_t.length > 0
                      else CppStringType(length=0, deferred=True,
                                         char_kind=_actual_t.char_kind))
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
    # The materializer DECLARES an ``f2c::arr`` container for every spelling
    # it converts, and passes an ALREADY-CONTAINER value through unchanged —
    # an array-valued call's hidden result temporary, which for an
    # ALLOCATABLE result IS the native descriptor (``_lower_array_ret_call``
    # builds it that way, and says so in its own node type).
    #
    # Whether the object the descriptor is built over IS a descriptor is
    # therefore a fact about THAT OBJECT, and the caller states it
    # (*actual_is_descriptor*) — it is the one that knows which object
    # ``value_expr`` names.  Reading it off the SOURCE designator
    # (``ea.cpp_type.owning_descriptor``) answered for the source instead:
    # a parenthesized actual has already been replaced by the value
    # temporary the call site declared, which is a container however
    # descriptor-shaped the designator inside the parentheses was — measured
    # on gap_dg_zero_sized_14's ``call j((tt(1:0)))``, whose temporary is
    # ``tt({1,0}).to_arr()`` and whose descriptor was then built over
    # ``.base()``, a member an ``f2c::arr`` does not have.
    _val_is_desc = bool(actual_is_descriptor)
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
    _flat_ref = None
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
        _desc_elem, _data = descriptor_arg_parts(
            dummy_type, _val, actual_is_descriptor=_val_is_desc)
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
    if _vlen is None and _elem_from_scalar_char \
            and isinstance(getattr(dummy_type, 'element_type', None), CppStringType) \
            and (_elem_from_scalar_char.deferred
                 or _elem_from_scalar_char.length <= 0):
        # The element width is a RUNTIME value: the actual's own type is the
        # SCALAR result (an elemental array value), so the materialized
        # container is the object that knows it — the same
        # ``char_array_elem_len`` inquiry the type-driven branch emits for
        # any runtime-length CHARACTER array.
        from src.abi.names import char_array_elem_len_fn_name as _caeln
        _vlen = CppFunctionCall(name=_caeln(), args=[_val])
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
    # The object the descriptor wraps is returned beside it — the Fortran
    # copy-in temporary a definable dummy's copy-out reads from (see
    # ``_array_element_value_descriptor``, the same shape for a section).
    _cb_src = ([_flat_ref, _vlen] if _flat_ref is not None else [_val])
    return CppAddrOf(inner=CppVariableRef(name=_dname)), _vlen, _cb_src


def _array_element_value_descriptor(ea: Any, value_expr: CppExpression,
                                    dummy_type: Optional[CppType],
                                    ctx: Optional[LowerContext],
                                    extra_stmts: Optional[list]
                                    ) -> Optional[Tuple[CppExpression,
                                                        Optional[CppExpression],
                                                        List[CppExpression]]]:
    """``(&descriptor, hidden_char_len, materialized_temp)`` for an
    assumed-shape CHARACTER dummy bound to a SECTION or ELEMENT of a
    CHARACTER array.

    ``call test(v%s)`` (a whole-component section, i.e. a rank-1 array) and
    ``call probe(words(i))`` (one element, i.e. a rank-0 value) both denote an
    ARRAY- or scalar-valued expression with no descriptor of its own, so
    Fortran associates the dummy through a copy-in temporary (F2018 15.5.5.2).
    That temporary is the same container every other array value is
    materialized into (``f2c::arr``) and the descriptor is the same
    ``from_contiguous`` one every named actual crosses through — the only
    new fact is the ELEMENT WIDTH, which a section's lowered value does not
    state.

    The width is read from the parent's DECLARE type — the type of the
    array the reference is a part of (``_base_array_type``: the name's
    declared array, or the struct member the chain selects) — because a
    section's own ``cpp_type`` is its ELEMENT's (``_array_element_type``
    documents that this resolver does not track a section's rank).  ``None``
    when the parent type is not a CHARACTER array this build can name, so the
    caller keeps its loud refusal instead of inventing a width.
    """
    from src.type_mapping import arr_type_name, fortran_descriptor_type_name
    from src.abi.call_lowering import descriptor_arg_parts, \
        descriptor_char_elem_len, char_array_hidden_len
    from src.abi.calling import char_array_elem_len
    from src.cpp_ir.cpp_types import CppStringType as _CStrT
    if not (isinstance(dummy_type, _CAT) and dummy_type.element_type is not None
            and isinstance(dummy_type.element_type, _CStrT)):
        return None
    if ctx is None:
        return None
    # An ELEMENT-WISE substring section (``a(:)(i:i)``) has no declared
    # element width to inherit: the range makes every element a run-time
    # length, and the value the lowering already produced is a container of
    # those.  Its own resolved type is therefore the authority, exactly as
    # for the "no declared parent" case below.
    _elem_wise = bool(getattr(ea, 'elem_substr_section', False))
    base_t = None if _elem_wise else _base_array_type(ea, ctx)
    if base_t is None and not _elem_wise:
        # Nothing declared answers (a part reference whose base is itself a
        # section, ``pp(1::2)%name``).  The reference's OWN resolved type is
        # then the element type: the resolver types a member/section
        # reference as the element it denotes.
        base_t = getattr(ea, 'cpp_type', None)
    if isinstance(base_t, _CAT) and base_t.element_type is not None:
        elem_t = base_t.element_type
    elif isinstance(base_t, _CStrT):
        # A whole-array PART REFERENCE (``pp%name``): the member itself is
        # scalar, so the DECLARED member type is the ELEMENT of the array the
        # reference denotes (F2018 9.7.2).
        elem_t = base_t
    else:
        elem_t = None
    _elem_len: Optional[CppExpression]
    if _elem_wise:
        # The value's own element (a run-time-length CHARACTER): its width
        # is read off the MATERIALIZED temporary below, never off a
        # declared parent.
        _at = getattr(ea, 'cpp_type', None)
        elem_t = (getattr(_at, 'element_type', None)
                  if isinstance(_at, _CAT) else None)
        if not isinstance(elem_t, _CStrT):
            return None
        _elem_len = None
    elif elem_t is not None:
        # The parent's type is the authority; a container element that is
        # not a CHARACTER means this is not the shape the helper builds.
        if not isinstance(elem_t, _CStrT):
            return None
        _elem_len = (CppLiteral(value=str(elem_t.length), lit_type="INTEGER")
                     if elem_t.length and elem_t.length > 0 else None)
    else:
        # No declared parent array to read a width from (a function result, a
        # USE-imported module array whose record this unit does not hold).
        # The section's OWN resolved type still names its element, and the
        # width is the actual's — the rule ``_array_value_descriptor`` already
        # states for an array value whose elements are CHARACTERs — so it is
        # asked through the same helper rather than guessed here.
        _elem_len = char_array_hidden_len(
            getattr(ea, 'char_len', 0) or 0, value_expr,
            getattr(ea, 'cpp_type', None),
            char_array_elem_len(getattr(ea, 'cpp_type', None)))
        _at = getattr(ea, 'cpp_type', None)
        elem_t = (getattr(_at, 'element_type', None)
                  if isinstance(_at, _CAT) else None)
        if _elem_len is None or not isinstance(elem_t, _CStrT):
            return None
    # An ELEMENT actual is one value; a SECTION is an array of them.  The
    # rank of the value being passed is the dummy's (its declaration is what
    # the ABI is built from, and the association requires the ranks to
    # agree) — F2018 15.5.2.4: the section and its dummy have the same rank.
    rank = len(dummy_type.extents or []) or 1
    etype = _emit_type_str(elem_t)
    ctx.char_ret_temp_counter += 1
    _aname = f"_f2c_arr_{ctx.char_ret_temp_counter}"
    # ``to_arr()`` is the runtime's ONE materialization hook: every
    # array-shaped view a section can lower to (a container's ``slice_proxy``,
    # a native descriptor's ``slice_view``) answers it with a 1-based
    # ``arr<T,1>`` in column-major order — the same order the temporary must
    # hand the callee.  Reading the value through it keeps this path free of
    # per-container spellings.
    _emit_lowering_decl(
        _aname, CppFundamentalType(arr_type_name(etype, rank), 0),
        CppMethodCall(target=value_expr, method="to_arr", args=[]),
        ctx, extra_stmts)
    _aref = CppVariableRef(name=_aname)
    # The dummy's DECLARED lower bounds, like every other assumed-shape call
    # site: the callee indexes as data[offset + Σ(idx − lb)·stride].  The
    # materialized container's lower bound is the same one (``arr`` is
    # 1-based), so the two cannot disagree.
    _lbs = dummy_type.lower_bounds or ["1"] * rank
    _lb_str = ", ".join(f"static_cast<ptrdiff_t>({lb})" for lb in _lbs)
    _dims = ", ".join(
        f"static_cast<ptrdiff_t>({_aref.render()}.extent({di}))"
        for di in range(rank))
    # The hidden ELEMENT length: the parent's declared width when there is
    # one, else the width the actual's own type states (both computed above).
    _len: CppExpression
    _data: CppExpression
    if _elem_wise:
        # A run-time width: the temporary is the object that knows it.
        from src.abi.names import char_array_elem_len_fn_name as _caeln
        _len = CppFunctionCall(name=_caeln(), args=[_aref])
    else:
        _len = _elem_len if _elem_len is not None else CppLiteral(
            value=str(getattr(elem_t, 'length', 0) or 0), lit_type="INTEGER")
    if isinstance(elem_t, _CStrT) and elem_t.deferred:
        # An element that OWNS a dynamic string is a std::string apiece, so
        # the container's bytes are the strings' pointers, not characters;
        # the descriptor must be built over a flat copy — the same temporary
        # ``_array_value_descriptor`` declares for this element shape.
        from src.abi.names import char_array_elems_fn_name, \
            char_array_flat_fn_name
        from src.type_mapping import fstring_type_name, fstring_dyn_type_name
        ctx.char_ret_temp_counter += 1
        _flat = f"_f2c_charflat_{ctx.char_ret_temp_counter}"
        _flat_ref = CppVariableRef(name=_flat)
        _emit_lowering_decl(
            _flat, CppFundamentalType(fstring_dyn_type_name(), 0),
            CppFunctionCall(name=char_array_flat_fn_name(), args=[_aref]),
            ctx, extra_stmts)
        _desc_elem = fstring_type_name(0)
        _data = CppFunctionCall(name=char_array_elems_fn_name(),
                                args=[_flat_ref])
        # The copy-in temporary IS that flat copy: it is what the callee
        # writes through, so the copy-out reads it (with the element width
        # the copy was made at).
        _cb_src: List[CppExpression] = [_flat_ref, _len]
    else:
        _desc_elem, _data = descriptor_arg_parts(dummy_type, _aref)
        _cb_src = [CppVariableRef(name=_aname)]
    desc_name = fortran_descriptor_type_name(_desc_elem, rank)
    _dname = f"_f2c_desc_{ctx.char_ret_temp_counter}"
    _emit_lowering_decl(
        _dname, CppFundamentalType(desc_name, 0),
        CppFunctionCall(
            name=desc_name + "::from_contiguous",
            args=[_data, CppLiteral(value="{" + _dims + "}"),
                  CppLiteral(value="{" + _lb_str + "}"), _len]),
        ctx, extra_stmts)
    # The object the descriptor wraps is returned beside it: that is the
    # Fortran copy-in temporary (F2018 15.5.5.2), so a definable dummy's
    # COPY-OUT reads the callee's values from IT.  The descriptor cannot
    # serve that — its element type is the zero-length CHARACTER marker.
    return (CppAddrOf(inner=CppVariableRef(name=_dname)), _len, _cb_src)


def _base_array_type(ea: Any, ctx: LowerContext) -> Optional[CppType]:
    """The DECLARED type an array reference selects its elements from.

    ``v%s`` is a section of the component ``v%s``; ``words(i)`` is an element
    of ``words``; ``pp%name`` is a whole-array PART REFERENCE whose elements
    are ``pp``'s component type.  The resolver types the reference as the
    ELEMENT (see ``_is_array_value_expr``'s note), so the declared width is
    asked of the PARENT — the member's struct declaration for a member chain,
    the symbol table (or the module record) for a name.  An array-valued
    INTRINSIC (``reshape``, ``transpose``, ``spread``, ``pack`` ...) has no
    resolved type of its own — intrinsic calls are exempt from H008 — but
    every one of them takes its element type from an array argument, so the
    answer is asked of those in the order written (F2018 16.9: SOURCE /
    ARRAY is the value whose elements the result carries).

    ``None`` when nothing answers; callers refuse rather than guess a width.
    """
    from src.hir.nodes import HirMemberAccess as _HMA, HirVariable as _HV, \
        HirArrayRef as _HAR, HirSubstringRef as _HSR, HirFunctionCall as _HFC
    if isinstance(ea, _HMA):
        sname = _resolve_struct_name(ctx, ea.target)
        if sname is None:
            return None
        info = (getattr(ctx, 'struct_members', None) or {}).get(
            sname.lower(), {}).get((ea.member or '').lower())
        return _descriptor_element_type(info[0]) if info else None
    if isinstance(ea, _HFC):
        for arg in (getattr(ea, 'args', None) or []):
            a = getattr(arg, 'expr', arg)
            t = _base_array_type(a, ctx)
            if t is not None:
                return t
        return None
    if isinstance(ea, (_HV, _HAR, _HSR)):
        sym = ctx.global_symbols.get(ea.name.lower())
        t = getattr(sym, 'cpp_type', None) if sym is not None else None
        if isinstance(t, _CAT):
            return t
        # A USE-imported module array: its declared shape lives in the module
        # record, not this unit's symbol table (same authority the substring
        # path reads through ``external_module_var_info``).
        ext_info = external_module_var_info(
            ea.name.lower(), ctx.external_module_use, ctx.file_id,
            ctx.unit_name, ctx.parent_unit_name, ctx.global_symbols)
        t = ext_info.get("cpp_type") if ext_info else None
        return t if isinstance(t, _CAT) else None
    return None


def _is_descriptor_actual(an: str, ea: Any,
                          ctx: Optional[LowerContext]) -> bool:
    """True when the actual's C++ object IS a native-Fortran DESCRIPTOR.

    Such an object's element pointer is ``base()``; ``data`` is its own
    FIELD, so ``.data()`` does not exist on it.  Two sources, because the
    actual reaches here in two shapes:

    * a NAME the SCOPE declares — its symbol's ``cpp_type`` says so
      (``owning_descriptor``, the same flag ``abi_descriptor_actual_ref``
      and the declaration emitter read);
    * a lowering TEMPORARY (``_f2c_retbuf_*``), which no symbol describes.
      The node's own resolved type carries the flag instead: it is set from
      the same ``owning_descriptor`` the temporary's declaration was built
      with (``_lower_array_ret_call``), so the two cannot disagree.
    """
    _sym = ctx.global_symbols.get(an) if ctx is not None else None
    _st = getattr(_sym, 'cpp_type', None) if _sym is not None else None
    if isinstance(_st, _CAT) and getattr(_st, 'owning_descriptor', False):
        return True
    _nt = getattr(ea, 'cpp_type', None)
    return bool(isinstance(_nt, _CAT)
                and getattr(_nt, 'owning_descriptor', False))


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
        _an = a.name.lower()
        # The body-side identifier of the actual — the symbol table's
        # ``cpp_name`` column, which is what the ABI deref block binds it
        # under.  The Fortran name is not that identifier: a dummy whose name
        # collides with a C++ keyword (``default`` -> ``default_``) or with a
        # Fortran intrinsic (``size`` -> ``size_``) is renamed at the ABI
        # boundary, and the buffer AND the extents below must both spell the
        # renamed one — one source for the name, so they cannot disagree.
        _an_ref = cpp_name_of(ctx.global_symbols, _an) if ctx is not None else _an
        # An actual that is ALREADY the native descriptor (a module
        # deferred-shape array, or this unit's own assumed-shape non-CHARACTER
        # dummy) is forwarded by address — zero copy; see
        # ``abi_descriptor_actual_ref``.
        _desc_ref = (abi_descriptor_actual_ref(_an, ctx)
                     if ctx is not None else None)
        if _desc_ref is not None:
            args_with_len.append(CppAddrOf(inner=_desc_ref))
            return
        _emit_assumed_shape_descriptor(
            _cp_dims.cpp_type, _an_ref, args_with_len, ctx,
            actual_sym=(ctx.global_symbols.get(_an) if ctx is not None else None),
            actual_is_descriptor=_is_descriptor_actual(_an, a, ctx))


def _emit_assumed_shape_descriptor(dims: Any, name_ref: str,
                                   args_with_len: list,
                                   ctx: Optional[LowerContext],
                                   actual_sym: Any = None,
                                   actual_is_descriptor: bool = False,
                                   scalar_value: bool = False,
                                   actual_elem_type: Any = None) -> None:
    """Append ``&temp`` for a descriptor built over *name_ref*'s data + shape.

    *name_ref* is the C++ identifier the buffer AND the extents are read from
    — the actual's body-side name, or the temporary a parenthesized actual
    was materialized into.  *actual_sym* is the symbol of the object the
    identifiers name (``None`` for such a temporary, which is a plain copy and
    never a deferred-length CHARACTER array), and *actual_is_descriptor* says
    whether that object already IS the native descriptor.

    The temporary cannot be an inline prvalue (&prvalue is illegal C++), so
    it is registered with the pending-prelude mechanism — the enclosing body
    lowerer flushes its declaration just before the calling statement.
    """
    from src.type_mapping import fortran_descriptor_type_name
    from src.abi.call_lowering import descriptor_arg_parts
    # WHOSE rank this descriptor states.  An ASSUMED-SHAPE dummy declares its
    # rank, so ``dims.extents`` is the answer.  An ASSUMED-RANK dummy
    # (``x(..)``, F2018 R825) declares NONE — ``extents`` is empty there, and
    # ``len([]) == 0`` then described every actual as a RANK-0 object with no
    # dimension entries.  The callee's LBOUND/UBOUND/SHAPE then walked a
    # two-dimensional actual as empty and read out of bounds (measured:
    # gap_dg_assumed_rank_bounds_2, SIGSEGV in ``_arr_ew_add`` on
    # ``lbound(arg) + (/10,100/)``).  The rank is the ACTUAL's, read from its
    # declaration by the same authority the statement form uses
    # (``call_hir._declared_rank_of``) — this is the second reader of that
    # one rule, not a second rule.
    _rank = len(dims.extents)
    _keeps_actual_bounds = bool(
        getattr(dims, 'keeps_actual_bounds', False))
    if getattr(dims, 'is_assumed_rank', False) and actual_sym is not None:
        from src.lowering.call_hir import _declared_rank_of
        _rank = _declared_rank_of(
            actual_sym, getattr(actual_sym, 'cpp_type', None))
    _dims = ", ".join(
        f"static_cast<ptrdiff_t>({name_ref}.extent({di}))"
        for di in range(_rank))
    # Dummy's declared lower bounds (arr(0:) → lbound 0): the callee's
    # index math is data[offset + Σ(idx−lb)·stride], so the descriptor
    # carries the DUMMY's bounds — same rule as the statement path.  An
    # ASSUMED-RANK dummy declares NO bounds; Fortran fixes its index space
    # at 1 unless the dummy is a POINTER/ALLOCATABLE, which is associated
    # with the caller's object itself and keeps ITS bounds (F2018 15.5.5.2)
    # — the rule ``call_hir`` states with ``keeps_actual_bounds``.
    if getattr(dims, 'is_assumed_rank', False) and _keeps_actual_bounds:
        _lbs = [f"{name_ref}.lbound({di})" for di in range(_rank)]
    else:
        _lbs = dims.lower_bounds or ["1"] * _rank
    _lb_str = ", ".join(
        f"static_cast<ptrdiff_t>({lb})" for lb in _lbs)
    # The descriptor's element type and the buffer it is built over come
    # from ONE rule (descriptor_arg_parts) — a CHARACTER array's runtime
    # element length lives in the hidden ABI slot, so its descriptor's
    # element type is the zero-length marker and its flat buffer is the
    # element array.
    #
    # A DEFERRED-length CHARACTER element is an owning std::string apiece,
    # so the array's bytes are the strings' pointers: the descriptor must be
    # built over a FLAT copy-in temporary (F2018 15.5.5.2), declared through
    # the pending-prelude mechanism exactly as the descriptor itself is.
    # The copy-out reads the same buffer when the dummy is definable — see
    # ``char_array_unflat``.
    from src.abi.calling import is_deferred_char_array as _is_dc2, \
        is_packed_char_array_type as _is_packed2
    from src.abi.names import char_array_flat_fn_name as _cafn2
    from src.type_mapping import fstring_dyn_type_name as _fdtn2
    _carg: CppExpression = CppVariableRef(name=name_ref)
    # ...and NOT when the actual is a PACKED deferred-length CHARACTER
    # array: its characters already ARE the flat buffer the dummy reads,
    # so copying them into a temporary would both waste the copy and, worse,
    # associate the callee with a buffer that dies with the call
    # (``p => x`` must outlive it).
    if (ctx is not None
            and _is_dc2(getattr(actual_sym, 'cpp_type', None))
            and not _is_packed2(getattr(actual_sym, 'cpp_type', None))):
        ctx.char_ret_temp_counter += 1
        _flat2 = CppVariableRef(
            name=f"_f2c_charflat_{ctx.char_ret_temp_counter}")
        ctx.pending_char_ret.append((
            _flat2.name, CppFundamentalType(_fdtn2(), 0), None,
            CppFunctionCall(name=_cafn2(), args=[_carg])))
        _carg = _flat2
    #: The descriptor's base operand.  Declared once, before the two arms,
    #: because each arm assigns a DIFFERENT node kind (``CppAddrOf`` vs
    #: whatever ``descriptor_arg_parts`` builds) and an inferred type from the
    #: first arm would reject the second.
    _data: CppExpression
    if scalar_value:
        # A rank-0 VALUE actual (a scalar function result) has no elements to
        # take a pointer to: the object the descriptor describes IS the
        # element (F2018 15.5.5.2 — a scalar's rank is 0), so its address is
        # the descriptor's base.  ``descriptor_arg_parts`` builds an
        # ``elem_ptr_of`` call, which every ARRAY answers and a scalar struct
        # does not (measured: gap_dg_assumed_rank_21's
        # ``elem_ptr_of(get_tuple(x))``, "'struct tuple' has no member named
        # 'data'").
        # The ELEMENT is the ACTUAL's, never the dummy's: an ASSUMED-TYPE
        # dummy (``type(*)``) declares a placeholder byte while the value is
        # whatever the caller holds (measured: gap_dg_is_contiguous_2's
        # ``fail_at (b(10,k), .true.)``, whose ``type(*), dimension(..)``
        # dummy would otherwise describe a REAL element as ``char``).  When
        # the caller supplies no element type either, the descriptor falls
        # back to the dummy's — the only statement left.
        from src.abi.types import type_to_string as _tts2
        _sv_elem = (actual_elem_type if actual_elem_type is not None
                    else getattr(dims, 'element_type', None))
        _elem_name = (_tts2(_sv_elem) if _sv_elem is not None
                      else _tts2(dims))
        _data = CppAddrOf(inner=_carg)
    else:
        _elem_name, _data = descriptor_arg_parts(
            dims, _carg,
            # The actual's DECLARATION says whether its C++ object already
            # IS the native descriptor (an allocatable array local, a
            # cross-file module array) — the same fact
            # ``abi_descriptor_actual_ref`` reads.  Its element pointer is
            # ``base()``; ``data`` is that descriptor's own field, so
            # ``.data()`` does not exist on it.
            actual_is_descriptor=actual_is_descriptor)
    _desc_type = CppFundamentalType(
        fortran_descriptor_type_name(_elem_name, _rank), 0)
    # A context must be present: the ctx-less zero-copy path (forward the
    # actual's own descriptor) was taken by the caller before reaching here.
    assert ctx is not None
    ctx.char_ret_temp_counter += 1
    _tname = f"_f2c_desc_{ctx.char_ret_temp_counter}"
    # WHICH FACTORY — the same rule, and for the same reason, as the
    # statement form's ``_assumed_rank_actual_descriptor``: the descriptor
    # must state the ACTUAL's own per-dimension element steps (F2018
    # 15.5.2.4), not the "dense" a contiguous factory asserts.  A POINTER
    # bound to a strided section (``c => b(::2,:)``) has elements two apart,
    # and stating adjacency made the callee's IS_CONTIGUOUS answer for an
    # array it was never given (measured: gap_dg_is_contiguous_2's
    # ``fail_ar (c, .false.)``, STOP 15).  ``f2c::elem_stride_of(obj, d)``
    # asks the OBJECT, and a dense object answers the running product —
    # which ``from_strides`` recognises and delegates to ``from_contiguous``.
    from src.abi.names import elem_stride_of_fn_name as _eson2
    _steps_str = ", ".join(
        CppFunctionCall(name=_eson2(),
                        args=[CppVariableRef(name=name_ref),
                              CppLiteral(value=str(di), lit_type="INTEGER")]
                        ).render()
        for di in range(_rank))
    ctx.pending_char_ret.append((
        _tname, _desc_type, None,
        CppFunctionCall(
            name=fortran_descriptor_type_name(_elem_name, _rank)
            + "::from_strides",
            args=[_data,
                  CppLiteral(value="{" + _dims + "}"),
                  CppLiteral(value="{" + _lb_str + "}"),
                  CppLiteral(value="{" + _steps_str + "}")])))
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
        # ``_is_char_intrinsic_value(ea, ctx)`` is the authority for "this
        # actual's CHARACTER value is a self-contained runtime expression"
        # (the MIN/MAX reduction emitted below is one).  Such a value answers
        # its own width, so the slot is read off it exactly as for the other
        # object-shaped arms — the same rule this function already applies to
        # a call-valued actual.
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
            else:
                # No symbol answers this actual (its name is a CALLEE, not an
                # object — a CHARACTER-valued intrinsic like the MAX/MIN
                # reduction), so the width is the VALUE's own, exactly as in
                # the arm above.  Nothing was appended at all here before, so
                # the callee's hidden slot went MISSING and the call's next
                # argument (or nothing) took its place — measured:
                # gap_dg_minmax_char_1's ``min(a,b,c,d)`` inside the contained
                # procedure, whose ``equal`` never saw the length.
                # ``char_value`` is the runtime's value-form adapter, so the
                # width is asked of the same object for every CHARACTER shape
                # (a literal included, which has no ``.size()`` of its own).
                from src.cpp_ir.cpp_types import CppStringType as _CStrT5
                if isinstance(getattr(ea, 'cpp_type', None), _CStrT5):
                    hidden_len_args.append(CppMethodCall(
                        target=CppFunctionCall(name=char_value_fn_name(),
                                               args=[arg_expr]),
                        method="size", args=[]))
                else:
                    hidden_len_args.append(CppLiteral(value="0"))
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
            # A CHARACTER actual that is neither a call nor a data-ref — a
            # pre-rendered VALUE expression (the MAX/MIN optional reduction is
            # emitted as one).  Its width is a run-time fact and the value
            # itself knows it, exactly as in the arms above, so the slot is
            # the value's own ``.size()``.  A zero here made the callee bind
            # a zero-width view of correct bytes (measured:
            # gap_dg_minmax_char_1's ``min(a,b,c,d)`` inside the contained
            # procedure).  Only a CHARACTER-typed expression is asked; any
            # other falls through to the historical zero.
            from src.cpp_ir.cpp_types import CppStringType as _CStrT2
            if isinstance(getattr(ea, 'cpp_type', None), _CStrT2):
                hidden_len_args.append(CppMethodCall(
                    target=CppFunctionCall(name=char_value_fn_name(),
                                           args=[arg_expr]),
                    method="size", args=[]))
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


def _has_published_result_len(ea: Any, ctx: LowerContext) -> bool:
    """True when *ea* is a call whose ELEMENT result width is specified.

    ``CharLenPass`` publishes the result declaration's CHARACTER length
    specifier for both an assumed-length SCALAR result and the CHARACTER
    ELEMENTS of an ARRAY-valued one (the element width is what ``LEN`` of the
    returned array means).  The specifier's leaves are the callee's dummies,
    so it is the same authority ``_nested_char_result_len`` expands; this is
    only the membership half of that answer, kept beside
    ``_is_char_call_actual`` so the "is this a character call" and "can its
    width be expanded" questions are each stated once.
    """
    from src.hir.nodes import HirFunctionCall as _HFC
    return (isinstance(ea, _HFC)
            and not getattr(ea, 'is_intrinsic', False)
            and resolve_rename((ea.name or '').lower(), ctx)
            in (ctx.char_return_len_specs or {}))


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


def _is_fixed_len_char_call(ea: Any) -> bool:
    """True when *ea* is a CHARACTER-valued intrinsic whose LEN is FIXED.

    ``CHAR``/``ACHAR`` (F2018 16.9.42 / 16.9.8) have LEN one, and the runtime
    spells the result as a bare ``static_cast<char>`` — the representation
    their consumers (ICHAR, a single-character comparison) need.  A
    concatenation needs a STRING value instead, so it asks this question.
    The set is ``intrinsics.CHARACTER_RESULT_INTRINSICS``'s INTEGER half — the
    same table ``_is_char_intrinsic_value`` reads for the other half, so the
    two families cannot drift.
    """
    from src.hir.nodes import HirFunctionCall as _HFC
    from src.intrinsics import CHARACTER_RESULT_INTRINSICS as _CRI
    if not (isinstance(ea, _HFC) and getattr(ea, 'is_intrinsic', False)):
        return False
    _name = (ea.name or "").upper()
    return _name in _CRI and _CRI[_name] is not None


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
    call = CppF2CAbiCall(name=name, args=args_with_len, mod_name=mod_name,
                         symbol=call_symbol_override(name, ctx))
    return CppCommaExpr(left=call, right=CppLiteral(value="0"))

def _proc_result_type_name(iface_name: str, ctx: LowerContext,
                           name: str = "") -> str:
    """C++ return type of a call through a procedure whose interface is
    *iface_name*.

    The interface name may be an ABSTRACT INTERFACE (whose result type is
    stated by its ``FUNCTION`` head, published as ``iface_return_types``) or
    a PROCEDURE of this conversion — ``PROCEDURE(add), POINTER :: f`` — whose
    result type is its own declaration's (``real :: add`` inside the
    function's body).  The interface table wins where it has an entry, the
    declared type answers otherwise, and ``"void"`` is the answer only when
    neither states one (a SUBROUTINE interface).  One helper, so a call
    through a procedure dummy, a procedure-pointer VARIABLE and a
    procedure-pointer COMPONENT cannot spell three different signatures for
    one interface.

    *name* is the entity the call goes through, when it is not itself the
    interface: a procedure POINTER's result type is published on its own
    symbol (``proc_result_type``, TypeDeclPass) because a
    ``PROCEDURE(character(len=5))`` declaration states it with no interface
    name at all — and its ``cpp_type`` is the STORAGE, so it cannot answer
    here.
    """
    if name:
        _own = (ctx.global_symbols.lookup(name)
                if ctx.global_symbols is not None else None)
        _prt = getattr(_own, 'proc_result_type', None) if _own else None
        if _prt is not None and not is_void_cpp_type(_prt):
            return _emit_type_str(_prt)
    # An INTERNAL (CONTAINS) array-valued function returns its array BY VALUE
    # from the closure, so the cast's result type is the whole array type —
    # not the element type ``callee_signatures`` records for the NATIVE
    # array-return ABI (whose result rides a hidden first argument).
    # ``f2c::proc_address`` publishes exactly the closure's signature, so the
    # two must agree (gap_dg_proc_ptr_comp_9: casting an ``f2c::arr`` return
    # as ``f2c_r4`` read the wrong value and then segfaulted).
    if iface_name and ctx.global_symbols is not None \
            and ctx.global_symbols.is_internal_procedure(iface_name):
        _arr = (ctx.array_result_shapes or {}).get(iface_name)
        if _arr is not None:
            from src.abi.types import type_to_string as _etsq
            from src.type_mapping import arr_type_name as _atnq
            return _atnq(_etsq(_arr.element_type), len(_arr.extents))
    _sig = (getattr(ctx, 'callee_signatures', None) or {}).get(iface_name) or {}
    _rt = _sig.get('return_type')
    from src.hir.type_identity import is_procedure_cpp_type as _ipcq0
    if _rt is not None and not is_void_cpp_type(_rt) and not _ipcq0(_rt):
        # The procedure's OWN declaration is the authority: its result type is
        # the resolved C++ type, ATTRIBUTES INCLUDED.  A result that is a
        # POINTER is the ``scalar_ptr<T>`` descriptor (F2018 8.5.2), and the
        # call's cast must say so — the interface table below carries only the
        # bare type keyword, so consulting it first spelled the result as the
        # plain element and the cast could not return an address (measured:
        # gap_dg_pointer_init_10's ``integer, pointer :: the_proc`` result).
        return _emit_type_str(_rt)
    # R1512 admits a declaration-type-spec in the interface slot, so
    # ``procedure(integer), pointer :: p`` — a function returning INTEGER,
    # with no interface name anywhere — must answer its own type rather than
    # look the WORD up as a procedure.  Without this the slot fell through
    # every table and answered ``void``, and the call through the pointer
    # could not produce a value (measured: gap_dg_proc_ptr_5's ``i = x()``).
    from src.type_mapping import is_intrinsic_type_name as _iitn
    if _iitn(iface_name):
        from src.type_mapping import (FortranType as _FTt,
                                      fortran_to_cpp_type as _f2tt,
                                      TypeMappingFlags as _TMFt)
        _mt = _f2tt(_FTt.from_decl(iface_name.upper(), 0, 0),
                    _TMFt(int_width=ctx.int_width, real_width=ctx.real_width,
                          compiler=getattr(ctx, 'fortran_compiler', '')))
        if _mt is not None:
            return _emit_type_str(_mt)
    _ft = (getattr(ctx, 'iface_return_types', None) or {}).get(iface_name)
    if _ft:
        # A POLYMORPHIC result (``class(t)``) is carried by the descriptor in
        # this build — the same object the callee's own declaration emits for
        # it (``unit_signature`` names an allocatable/pointer polymorphic
        # result ``f2c::class_desc<T>``).  Mapping the text syntactically
        # gives the DECLARED type ``t``, which would make the call's cast say
        # the plain struct while the callee returns the descriptor: C++
        # then rejects the cast outright (measured: gap_dg_class_77's
        # ``to_call%get()`` through a DEFERRED binding, whose interface
        # states ``class(base_returned), allocatable``).
        if _ft.strip().upper().startswith("CLASS("):
            from src.abi.mangle import derived_type_name as _dtnq
            from src.type_mapping import class_desc_type_name as _cdnq
            _inner = _ft.strip()[len("CLASS("):].rstrip(") ").strip()
            if _inner and _inner != "*":
                return _cdnq(_dtnq(_inner.lower()))
        # A DERIVED-TYPE result — ``type(Bug)`` — is the C++ STRUCT, whose
        # name is mangled (compiler invariant 4: every symbol goes through
        # ``AbiTarget.mangle``; ``type_mapping``'s ``TYPE(name)`` arm is
        # deliberately PURE SYNTACTIC and keeps the source spelling).  Letting
        # this fall through to ``fortran_to_cpp_type`` returned the raw
        # ``Bug`` while the declaration emitted ``struct bug``, so the
        # procedure-pointer cast named a type that exists nowhere:
        #   res = (*reinterpret_cast<Bug(*)(void*)>(actual.boog))(...)
        # (measured: gap_dg_proc_ptr_48, "expected type-specifier before
        # 'Bug'").  The sibling CLASS() arm above already mangles for exactly
        # this reason; this is the same rule, stated for the non-polymorphic
        # spelling.  Scalars (``integer``, ``real(8)``) have no derived name
        # and keep the syntactic mapping below.
        _ft_s = _ft.strip()
        if _ft_s.upper().startswith("TYPE(") and _ft_s.endswith(")"):
            _dname = _ft_s[len("TYPE("):-1].strip()
            if _dname and _dname != "*":
                from src.abi.mangle import derived_type_name as _dtnd
                return _dtnd(_dname.lower())
        from src.type_mapping import (FortranType as _FTq,
                                      fortran_to_cpp_type as _f2tq,
                                      TypeMappingFlags as _TMFq)
        _m = _f2tq(_FTq.from_decl(_ft, 0, 0),
                   _TMFq(int_width=ctx.int_width, real_width=ctx.real_width,
                         compiler=getattr(ctx, 'fortran_compiler', '')))
        if _m is not None:
            return _emit_type_str(_m)
    _psym = ctx.global_symbols.get(iface_name or "") if iface_name else None
    _pt = getattr(_psym, 'cpp_type', None) if _psym is not None else None
    from src.hir.type_identity import is_procedure_cpp_type as _ipcq
    if _pt is not None and not is_void_cpp_type(_pt) and not _ipcq(_pt):
        return _emit_type_str(_pt)
    return "void"


def _array_ret_result_temp(temp_name: str, shape: Any,
                           int_width: int) -> Tuple[Any, CppExpression,
                                                    CppExpression]:
    """```(declared type, initializer, ABI slot)`` for a caller-owned
    array-result temporary.

    An array-valued function's result crosses the ABI through a hidden FIRST
    argument, and WHICH object that argument is comes from the result's
    DECLARED form (``shape.owning_descriptor``, set by DeclResolutionPass
    from the ALLOCATABLE/POINTER attribute):

    * an ALLOCATABLE result is the compiler-layout DESCRIPTOR itself
      (F2018 15.5.2.4: the result variable is unallocated on entry and the
      callee ALLOCATEs it), so the temporary IS one, starts UNALLOCATED
      (``{}``), and the slot is its own ADDRESS.  Declaring the ``f2c::arr``
      container instead made the callee's result view reinterpret that
      container's bytes as a descriptor, so ``resize(2)`` restated a bogus
      internal extent and trampled the ring buffer's terminator (measured:
      gap_dg_dummy_procedure_7, "*** stack smashing detected ***").
    * every other shape is the honest ``f2c::arr`` container with the
      declared extents, described through ``result_slot``.

    ONE producer for the three call forms that prepend that slot — the direct
    ``name(args)``, the function-pointer dummy, and the procedure-pointer
    VARIABLE — so the rule cannot hold in one and drift in another (it did:
    the first form grew the descriptor fix and the other two kept the
    container).
    """
    from src.type_mapping import arr_type_name as _atn
    from src.abi.types import type_to_string as _ets
    _owning = bool(getattr(shape, 'owning_descriptor', False))
    _rank = len(shape.extents)
    _decl_type = _CAT(
        element_type=shape.element_type,
        extents=list(shape.extents),
        lower_bounds=list(shape.lower_bounds) if shape.lower_bounds else [],
        owning_descriptor=_owning)
    if _owning:
        return (_decl_type, CppLiteral(value="{}"),
                CppAddrOf(inner=CppVariableRef(name=temp_name)))
    _elem = _ets(shape.element_type)
    _lbs = shape.lower_bounds or ["1"] * _rank
    _init = CppLiteral(
        value=f"{_atn(_elem, _rank)}("
              f"std::array<int, {_rank}>{{"
              f"{', '.join(str(e) for e in shape.extents)}}}, "
              f"std::array<int, {_rank}>{{"
              f"{', '.join(str(e) for e in _lbs)}}})")
    return (_decl_type, _init,
            _array_result_slot_expr(
                CppDataRef(inner=CppVariableRef(name=temp_name)),
                shape, shape))


def _lower_func_ptr_call(name: str, args_with_len: list,
                         ctx: LowerContext, raw_args: Optional[list] = None
                         ) -> CppExpression:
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
    # A procedure-POINTER dummy is a pointer OBJECT of the caller: its
    # ``_p_`` slot carries the ADDRESS of that object, and the prologue
    # binds the address itself under the dummy's own identifier
    # (``abi.calling._emit_proc_pointer_bindings``).  Calling through the
    # slot would call a ``void**``.
    from src.abi.call_lowering import proc_pointer_address_name as _ppan
    _pp_ref = _ppan(name, ctx.global_symbols)
    if _pp_ref is not None:
        ptr_name = _pp_ref
    # Determine return type from the function's declared type
    sym = ctx.global_symbols.get(name)
    ret_type = default_real_type_name(ctx.real_width)  # F77 implicit REAL
    _sym_t = getattr(sym, 'cpp_type', None) if sym is not None else None
    # A PROCEDURE entity's cpp_type is its STORAGE — the opaque code address
    # (``procedure_designator_cpp_type``) — never what a call THROUGH it
    # returns.  Reading it as the result type cast the call to
    # ``void*(*)(...)`` and the caller compared that against a REAL
    # (measured: gap_dg_proc_ptr_10's ``procedure(real), pointer :: arg1``
    # with ``arg1(0) /= 7``).  The honest answer when nothing else states
    # one is the implicit first-letter type below, which is exactly the
    # Fortran rule for a procedure whose result type was never declared.
    from src.hir.type_identity import is_procedure_cpp_type as _ipcd
    if _sym_t is not None and not _ipcd(_sym_t):
        ret_type = _emit_type_str(_sym_t)
    # The dummy's INTERFACE states the result type (F2018 15.4.3.2), and
    # that declaration outranks the IMPLICIT first-letter rule: a
    # ``class(*), pointer`` result was answered REAL (Y → real), so the call
    # was emitted through the wrong function-pointer signature.
    _iface = getattr(sym, 'proc_interface', '') if sym is not None else ''
    # A dummy procedure declared through an INTERFACE BLOCK names no
    # ``PROCEDURE(iface)`` at all: the block itself is the declaration, and
    # its procedure's own name is the key its result type is published under
    # (``interface / integer pure function fn(x) ... / end function``).
    # Reading only the ``PROCEDURE(iface)`` attribute left every such dummy
    # with the implicit first-letter type — a REAL reinterpret_cast of an
    # INTEGER result (measured: gap_dg_char_result_7's ``len = fn(i)``).
    if not _iface:
        _iface = name
    _iface_ret = (getattr(ctx, 'iface_return_types', None) or {}).get(_iface)
    if _iface_ret:
        from src.type_mapping import (FortranType, fortran_to_cpp_type,
                                      TypeMappingFlags)
        _flags = TypeMappingFlags(int_width=ctx.int_width,
                                  real_width=ctx.real_width,
                                  compiler=ctx.fortran_compiler)
        _mapped = fortran_to_cpp_type(
            FortranType.from_decl(_iface_ret, 0, 0), _flags)
        if _mapped is not None:
            ret_type = _emit_type_str(_mapped)
    # The interface's function returns an ARRAY (``dimension(:),
    # allocatable :: y``): its result travels through the hidden FIRST
    # argument (ArrayResultPass registers the INTERFACE procedure too), so
    # this call owes the same slot the direct-call path prepends.  Without
    # it the cast said the dummy returned a scalar and the callee wrote its
    # array through the caller's first actual (measured:
    # gap_dg_dummy_procedure_7's SEGV and its ``cost1``/``cost`` mix-up).
    _iface_res2 = resolve_rename((_iface or "").lower(), ctx)
    if _iface_res2 in (ctx.array_result_functions or set()) \
            and not ctx.global_symbols.is_internal_procedure(_iface_res2):
        shape2, _cr2 = _array_ret_result_shape(
            _iface_res2, list(raw_args or ()), ctx, args_with_len)
        if isinstance(shape2, _CAT):
            temp_name2 = _array_ret_temp_name(name, ctx)
            from src.abi.types import type_to_string as _ets4
            _elem4 = _ets4(shape2.element_type)
            _tt2, _ti2, _slot2 = _array_ret_result_temp(
                temp_name2, shape2, ctx.int_width)
            ctx.pending_char_ret.append(
                (temp_name2, _tt2,
                 CppFunctionPtrCall(
                     ptr_name=ptr_name, return_type=_elem4,
                     n_args=len(args_with_len) + 1,
                     call_args=[_slot2] + list(args_with_len)),
                 _ti2, None))
            return CppVariableRef(name=temp_name2)
    if ctx.global_symbols.is_internal_procedure(_iface_res2):
        # An INTERNAL array-valued function's closure returns the ARRAY by
        # value (its signature is its own dummy list), which is what
        # ``f2c::proc_address`` publishes — the cast must say so.
        ret_type = _proc_result_type_name(_iface_res2, ctx)
    return CppFunctionPtrCall(
        ptr_name=ptr_name, return_type=ret_type,
        n_args=len(args_with_len), call_args=args_with_len)

def _expand_callee_dummy_lens(expr: Optional[HirExpr], callee: str,
                              ctx: LowerContext,
                              seen: Tuple[str, ...] = ()) -> Optional[HirExpr]:
    """Replace ``LEN(<dummy>)`` leaves with the dummy's DECLARED length.

    F2018 8.5.8: a dummy's length is fixed by its DECLARATION unless it is
    ``CHARACTER(LEN=*)``; the hidden ABI slot carries the ACTUAL's length,
    which the declaration may deliberately differ from
    (``CHARACTER(LEN=LEN(s)-20) :: t``).  ``CharLenPass`` publishes the
    declared specifier (``ctx.char_dummy_len_specs``), so a specifier that
    asks the length of such a dummy is answered from the declaration — in
    callee terms, which the caller's rewrite then binds to the actuals.

    Only a bare ``LEN(<variable>)`` leaf is replaced; any other shape is
    left for the caller's rewrite, which owns the actual-side answers.
    *seen* breaks a cycle between two dummies (illegal Fortran, but the
    walk must not recurse forever on malformed input).
    """
    from src.hir.nodes import (HirFunctionCall as _HFC, HirCallArg as _HCA,
                               HirVariable as _HV, HirBinaryOp as _HBO,
                               HirUnaryOp as _HUO, HirLiteral as _HLit)
    if expr is None:
        return None
    callee_low = (callee or "").lower()
    if isinstance(expr, _HFC) and (expr.name or "").upper() == "LEN" \
            and len(expr.args) == 1:
        _a0 = expr.args[0]
        _op = _a0.expr if isinstance(_a0, _HCA) else _a0
        if isinstance(_op, _HV):
            _nm = (_op.name or "").lower()
            _specs = (ctx.char_dummy_len_specs or {}).get(callee_low) or {}
            _spec = _specs.get(_nm)
            if _spec is not None and _nm not in seen:
                return _expand_callee_dummy_lens(
                    _spec, callee_low, ctx, seen + (_nm,))
        return expr
    if isinstance(expr, _HBO):
        return _HBO(
            op=expr.op,
            left=_expand_callee_dummy_lens(expr.left, callee, ctx, seen),
            right=_expand_callee_dummy_lens(expr.right, callee, ctx, seen))
    if isinstance(expr, _HUO):
        return _HUO(
            op=expr.op,
            operand=_expand_callee_dummy_lens(expr.operand, callee, ctx, seen))
    return expr


def _host_visible_callee_name(callee: str, ident: str,
                              ctx: LowerContext) -> Optional[Any]:
    """The reference a callee-scope name denotes in the CALLER's scope.

    A length specifier may name something that is neither a dummy nor a
    constant: a HOST variable of a CONTAINS child (``character(len=len(text)
    - 10) :: s`` inside a child of the program that declares ``text``).  Such
    a child is callable only from its host (F2018 19.6.1), so the caller IS
    the host and the name is already visible there — the HIR reference can
    be rendered directly, no binding needed.

    Any other unbound name (a private module variable of the callee's own
    module) is NOT visible at the call site and is left to the caller's loud
    fallback rather than emitted as an undeclared identifier.
    """
    from src.hir.nodes import HirVariable as _HV
    if (callee or "").lower() not in (ctx.contained_names or ()):
        return None
    if not ident:
        return None
    return _HV(name=ident)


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
    # A specification expression may call a PURE procedure of the host scope
    # (F2018 7.5.2 / 8.5.8.2), so a user call in the specifier is rendered
    # exactly as the array-result path renders it — ``character(f(n))
    # function usef(n)`` must size the buffer by CALLING ``f``, and refusing
    # every user call left the caller emitting an undeclared
    # ``_f2c_retbuf_<fn>`` reference (measured: gap_dg_spec_expr_7,
    # gap_dg_result_in_spec_2, gap_dg_whole_file_23).  One rendering serves
    # both, so this delegates rather than restating the rules.
    return _result_len_for_caller(name, raw_args, ctx)


def _names_visible_in_caller(expr: Any, ctx: LowerContext,
                             callee: str = "") -> bool:
    """True when every NAME in *expr* is a non-dummy entity of this scope.

    A specification expression is written in the CALLEE's scope, and its
    leaves are normally the callee's dummies — which this caller must bind.
    A leaf may also be a module variable or a constant the callee's own
    module declares; the caller resolves the SAME spelling to a non-dummy
    entity, so the reference needs no rewriting.

    A name that resolves to nothing here, or to a DUMMY of this unit, is not
    the callee's entity and must not be emitted — a dummy of the same
    spelling is a different object, and an unresolved name would not compile.

    *callee* names the procedure whose scope the expression was written in.
    It is what makes the LOCALLY-declared case answerable: the symbol table
    is name-keyed, so a name the callee declares for ITSELF still resolves
    here (from the unit that declared it) even though no such object exists
    at this call site.  Refusing it keeps the loud E030 rather than emitting
    ``f2c::size<f2c_i4>(la)`` into a caller with no ``la``.

    A callee-local that IS renderable here is the published PARAMETER: a
    constant ``CharLenPass`` places at file scope under one identifier, so
    both scopes denote the same object.  ``_callee_published_name`` answers
    that rename, and it is asked BEFORE this test — a name it can rename is
    visible, one it cannot is not (measured both ways: gap_dg_char_result_15's
    ``LEN_TRIM(names(i))`` over the function's own PARAMETER ``names`` must
    stay renderable, gap_dg_mapping_1's automatic ``la`` must not).

    An ARRAY CONSTRUCTOR and its implied-DO are traversed, not skipped: their
    elements and bounds are names like any other (``(/ (.TRUE., i=1,
    size(la)) /)`` carries ``la`` two levels down).
    """
    from src.hir.nodes import (HirVariable as _HVc, HirArrayRef as _HARc,
                               HirSubstringRef as _HSRc,
                               HirMemberAccess as _HMAc,
                               HirFunctionCall as _HFCc,
                               HirBinaryOp as _HBOc, HirUnaryOp as _HUOc,
                               HirCallArg as _HCAc,
                               HirArrayConstructor as _HACc,
                               HirImpliedDo as _HIDc)
    gs = ctx.global_symbols
    _callee_locals = set(
        ((getattr(ctx, 'callee_local_array_dims', None) or {})
         .get((callee or '').lower()) or {}).keys())

    def _ok(e: Any) -> bool:
        if e is None:
            return True
        if isinstance(e, _HVc):
            _nm = (e.name or "").lower()
            if callee and _nm in _callee_locals \
                    and _callee_published_name(callee, _nm, ctx) is None:
                return False
            _s = gs.get(_nm)
            if _s is None or gs.is_dummy_param(_nm):
                return False
            return True
        if isinstance(e, _HARc):
            return _ok(_HVc(name=e.name)) and all(_ok(i) for i in
                                                  (e.indices or [])
                                                  if not isinstance(i, (list, tuple)))
        if isinstance(e, _HSRc):
            if e.name:
                return _ok(_HVc(name=e.name))
            return _ok(e.target)
        if isinstance(e, _HMAc):
            return _ok(e.target)
        if isinstance(e, _HFCc):
            return all(_ok(a.expr if isinstance(a, _HCAc) else a)
                       for a in (e.args or []))
        if isinstance(e, _HBOc):
            return _ok(e.left) and _ok(e.right)
        if isinstance(e, _HUOc):
            return _ok(e.operand)
        if isinstance(e, _HACc):
            return all(_ok(x) for x in (e.elements or []))
        if isinstance(e, _HIDc):
            return (all(_ok(x) for x in (e.body or []))
                    and _ok(e.start) and _ok(e.end) and _ok(e.step))
        return True          # literals carry no names

    return _ok(expr)


#: A leaf names a DUMMY of the callee that THIS call does not pass an actual
#: for (the reference is short of a dummy the specifier mentions).  Distinct
#: from ``None``, which means "no dummy by this name" and lets the leaf fall
#: through to the caller-scope fallback below: the two are different facts and
#: only the binding callback can tell them apart (it owns the dummy list).
_UNBOUND_DUMMY = object()


def _callee_published_name(callee: str, name: str,
                           ctx: LowerContext) -> Optional[str]:
    """The identifier a name denoting one of the CALLEE's own constants has here.

    A result-length specifier is a specification expression in the CALLEE's
    scope (F2018 7.5.2 / 8.5.8.2) evaluated at the CALL SITE.  Its dummies are
    bound to actuals and its module entities render as written, but a constant
    the callee declares ITSELF is neither: this scope may resolve the same
    spelling to an entirely different object, and did.  Measured on
    ``gap_dg_char_result_15``: ``MODULE Fruits`` has a PUBLIC ``names`` and its
    function ``Get`` has a PRIVATE ``names`` PARAMETER with other elements, so
    ``LEN_TRIM(names(i))`` sized the caller's result buffer 6 instead of 5 and
    ``buffer`` read " 6Mango" where gfortran writes " 5Mango" (STOP 2).

    ``CharLenPass`` publishes exactly the constants such a specifier names,
    under one unit-qualified file-scope identifier (``callee_local_params``),
    and emission places that object at file scope once.  Returning it renames
    the reference and nothing else — the caller must still rewrite the
    subscripts and bind the callee's dummies, so this answers a NAME and never
    a whole expression.
    """
    table = (ctx.callee_local_params or {}).get((callee or "").lower())
    if not table or not name:
        return None
    return table.get(name.lower())


#: A leaf names a DUMMY of the callee that THIS call does not pass an actual
#: for (the reference is short of a dummy the specifier mentions).  Distinct
#: from ``None``, which means "no dummy by this name" and lets the leaf fall
#: through to the caller-scope fallback below: the two are different facts and
#: only the binding callback can tell them apart (it owns the dummy list).
_UNBOUND_DUMMY = object()


def _rewrite_constructor_value(expr: Optional[HirExpr],
                               bound_actual: Callable[[str], Optional[Any]],
                               ctx: LowerContext,
                               in_progress: Tuple[int, ...],
                               allow_user_calls: bool,
                               callee: str) -> Optional[HirExpr]:
    """Rewrite one ARRAY-CONSTRUCTOR element — a VALUE, not a length term.

    ``_rewrite_len_spec`` states the subset a LENGTH is built from, and that
    subset is integer-valued: its literal arm admits only an INTEGER/REAL/
    DOUBLE literal because a length is a number.  A constructor inside a
    specifier is not a length — it is the array OPERAND of an inquiry over
    the specifier's dummies (``character(f((/(.TRUE., i=1, size(la))/)))``)
    — so its elements are ordinary values of any type, and the
    length-oriented literal rule does not apply to them.

    What an element DOES need is the one thing a caller-scope rendering owes
    the callee: every reference to the callee's own names bound or refused.
    That is ``_rewrite_len_spec``'s rule, right for every element whose
    meaning does not depend on being a length (a name, arithmetic, a nested
    inquiry); a form the length subset does not admit at all is kept AS
    WRITTEN when every name in it resolves at this call site — the same
    fallback the length path applies to an argument it cannot rewrite.
    """
    rewritten = _rewrite_len_spec(expr, bound_actual, ctx, in_progress,
                                  allow_user_calls, callee=callee)
    if rewritten is not None:
        return rewritten
    if _names_visible_in_caller(expr, ctx, callee):
        return expr
    return None


def _rewrite_len_spec(expr: Optional[HirExpr],
                      bound_actual: Callable[[str], Optional[Any]],
                      ctx: LowerContext,
                      in_progress: Tuple[int, ...] = (),
                      allow_user_calls: bool = False,
                      callee: str = "",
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
                               HirUnaryOp as _HUO, HirLiteral as _HLit,
                               HirArrayConstructor as _HAC,
                               HirImpliedDo as _HID)

    def _concat_len(op_expr: Any) -> Optional[HirExpr]:
        """``LEN(a//b)`` → ``LEN(a) + LEN(b)`` (F2018 16.9.60)."""
        _parts: List[HirExpr] = []
        for _side in (op_expr.left, op_expr.right):
            _sub = _rewrite_len_spec(
                _HFC(name="LEN", args=[_HCA(expr=_side)], is_intrinsic=True),
                bound_actual, ctx, in_progress, allow_user_calls,
                callee=callee)
            if _sub is None:
                return None
            _parts.append(_sub)
        return _HBO(op="+", left=_parts[0], right=_parts[1])

    if isinstance(expr, _HFC) and (expr.name or "").upper() == "LEN" \
            and len(expr.args) == 1:
        _arg0 = expr.args[0]
        len_operand: Optional[HirExpr] = _arg0.expr if isinstance(_arg0, _HCA) else _arg0
        if isinstance(len_operand, _HBO) and len_operand.op == "//":
            # LEN(a//b) = LEN(a) + LEN(b) — F2018 16.9.60 makes the length of
            # a concatenation the sum of its operands' lengths, and that sum
            # IS the specification expression.
            return _concat_len(len_operand)
        if isinstance(len_operand, _HLit):
            # LEN of a CHARACTER literal is its own length — a compile-time
            # constant, so the concatenation sum above stays constant-folded.
            # The literal's typed length is the authority (its ``value``
            # carries the source quotes).
            if (len_operand.lit_type or "").upper() in ("CHARACTER", "STRING"):
                _t = getattr(len_operand, 'cpp_type', None)
                _ln = getattr(_t, 'length', 0)
                if isinstance(_ln, int) and _ln >= 0:
                    return _HLit(value=_ln, lit_type="INTEGER")
            return None
        if isinstance(len_operand, _HFC):
            # LEN of a CHARACTER-valued CALL is that call's result length
            # specifier, expanded against its own actuals — the same
            # recursion a LEN over an actual performs below.
            return _nested_char_result_len(len_operand, ctx, in_progress)
        if not isinstance(len_operand, _HV):
            return None  # LEN of a composite expression is outside the subset
        actual = bound_actual((len_operand.name or "").lower())
        if actual is _UNBOUND_DUMMY:
            # The specifier names a dummy this call passes no actual for, so
            # there is no caller-scope expression to stand in for it.
            return None
        if actual is None:
            # A leaf that is not one of the callee's dummies is a name of the
            # CALLEE's own scope — a module variable or named constant its
            # declaration was written against.  When that same name is
            # visible HERE (the caller is a sibling procedure of the same
            # module, or the callee is contained in this unit), the reference
            # means the same object and renders exactly as written; refusing
            # left the caller's hidden buffer sized by the undeclared
            # ``_f2c_retbuf_<fn>`` fallback (measured:
            # gap_dg_char_result_14's ``character(len_trim(names(i)))``).
            # A name the CALLER declares itself as a dummy is excluded: it is
            # a different object that merely shares the spelling.
            _nm = (len_operand.name or "").lower()
            _sym = ctx.global_symbols.get(_nm)
            if _sym is None or ctx.global_symbols.is_dummy_param(_nm):
                return None
            # The leaf is a LEN INQUIRY, so its rewrite is the same inquiry
            # over the same object — never the object itself.  Returning the
            # bare reference made ``LEN(dir)`` mean ``dir``, which silently
            # turned a length sum into a string concatenation (measured:
            # ``character(len=len(a)+len(b))`` whose ``b`` actual is
            # ``trim(echo(dir//fn))`` sized the buffer with ``dir + fn``).
            return _HFC(name="LEN", args=[_HCA(expr=_HV(name=_nm))],
                        is_intrinsic=True)
        if _is_char_call_actual(actual, ctx) \
                or _has_published_result_len(actual, ctx):
            # The actual IS a call whose result is a CHARACTER value, so its
            # own width is that call's result specifier, written in ITS
            # callee's scope — expand it against that call's own actuals
            # instead of refusing.  This comes FIRST, before the static-width
            # shortcut: the HIR typer records a call node's ``cpp_type`` as the
            # callee's DECLARED element width (``CHARACTER`` unscoped → length
            # 1) whenever the result's own specifier is not a constant, so
            # reading it here would fold the inquiry to a literal 1 — a
            # silently wrong buffer, where the historical refusal was at least
            # loud.  The ARRAY-valued spelling takes the same rule — its
            # published specifier states the ELEMENT width, which is what
            # ``LEN`` of the returned array means (``_has_published_result_len``).
            # An actual that is some OTHER call (one with no specifier) still
            # falls through to the ``_hir_is_repeatable`` refusal below.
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
        if isinstance(actual, _HBO) and actual.op == "//":
            # The ACTUAL is a concatenation (the dummy's LEN is asked of it,
            # as in ``nfunc("_"//bar(j)//"x")``).  Its length is the sum of
            # its operands' lengths, and each operand is answered by the same
            # rule — a literal, another concatenation, or a CHARACTER-valued
            # call's own specifier.  This must come BEFORE the repeatability
            # gate: the whole concatenation is not repeatable when one operand
            # is a call whose value the site does not memoize (``bar``'s
            # automatic-length array result), while the SUM is rendered from
            # the specifiers without re-running anything.
            #
            # When an operand cannot be expanded (a caller-scope NAME that is
            # not a dummy — ``trim(dir // fn)``), the SUM declines and the
            # ordinary runtime inquiry below answers instead: ``LEN`` of the
            # concatenation VALUE is a run-time fact the emitted expression
            # already computes.
            _sum = _concat_len(actual)
            if _sum is not None:
                return _sum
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
    # A DESIGNATOR whose BASE is a name of the CALLEE's own scope (a module
    # array, say) but whose SUBSCRIPTS are its dummies — ``LEN_TRIM(names(i))``
    # in a result's length specifier.  The base denotes the same object here
    # only when this scope resolves it to a non-dummy; each subscript is
    # rewritten by the ordinary rule, so the dummies are bound to this call's
    # actuals exactly as anywhere else.  Refusing the whole designator left
    # the caller's hidden buffer unsized (gap_dg_char_result_14).
    from src.hir.nodes import (HirArrayRef as _HARs,
                               HirSubstringRef as _HSRs,
                               HirMemberAccess as _HMAs,
                               HirVariable as _HVs)
    if isinstance(expr, (_HARs, _HSRs, _HMAs)):
        _base = None
        if isinstance(expr, _HMAs):
            _base = expr.target
        elif expr.name:
            _base = _HVs(name=expr.name)
        else:
            _base = getattr(expr, 'target', None)
        # A designator whose BASE is one of the callee's DUMMIES is a
        # reference to that dummy, so it is bound to this call's actual by
        # the same rule every other dummy reference follows — the base is
        # the actual and the subscripts/member hang off it unchanged.  This
        # is what makes an integer-VALUED specifier expressible at all: a
        # result width written ``size(s%string)`` (a component's extent, not
        # a LEN) names the callee's dummy at the base, and refusing it left
        # the caller's buffer at the fallback width 1 (measured:
        # gap_dg_module_read_2's ``character(len=size(s%string))``).
        _bound_base = None
        if isinstance(_base, _HVs):
            _act = bound_actual((_base.name or "").lower())
            if _act is not None and _act is not _UNBOUND_DUMMY:
                if not (_hir_is_repeatable(_act, ctx)
                        or _is_pure_inquiry(_act, ctx)):
                    return None
                _bound_base = _act
        if _bound_base is not None:
            if isinstance(expr, _HMAs):
                # ``via_pointer`` describes the OBJECT the chain starts from,
                # and that object CHANGED: the specifier's ``->`` answers how
                # the CALLEE reaches its dummy (``class(t) :: s`` is a tagged
                # descriptor there), while the caller's actual may be a plain
                # object.  Carrying the dummy's flag over emitted
                # ``f2c::size(str->string)`` on a ``t_string str;`` —
                # "base operand of '->' has non-pointer type 't_string'"
                # (measured: gap_dg_module_read_2).
                #
                # Re-asked of the ACTUAL, from the same two authorities the
                # typer uses for a parsed node: a NAMED base's declared type
                # in the symbol table (a scalar descriptor → ``->``), and
                # otherwise the actual's own recorded ``via_pointer``.
                from src.cpp_ir.cpp_types import \
                    is_scalar_descriptor_type as _is_sd_base
                _vp = False
                if isinstance(_bound_base, _HVs):
                    _bsym = ctx.global_symbols.get(
                        (_bound_base.name or "").lower())
                    _vp = _is_sd_base(getattr(_bsym, 'cpp_type', None))
                elif isinstance(_bound_base, _HMAs):
                    _vp = bool(getattr(_bound_base, 'via_pointer', False))
                return _HMAs(target=_bound_base, member=expr.member,
                             indices=[],
                             via_pointer=_vp,
                             cpp_type=getattr(expr, 'cpp_type', None))
            if not _names_visible_in_caller(_bound_base, ctx, callee):
                # A caller expression that is not a plain name (a call, a
                # section) cannot head an ARRAYREF/SUBSTRING spelling here.
                return None
            if isinstance(expr, _HARs):
                return _HARs(name=getattr(_bound_base, 'name', ''),
                             indices=list(expr.indices or []),
                             cpp_type=getattr(expr, 'cpp_type', None))
            return None
        if _base is None or not _names_visible_in_caller(_base, ctx,
                                                        callee):
            return None
        if isinstance(expr, _HARs):
            _new_idx: List[Any] = []
            for _ix in (expr.indices or []):
                if isinstance(_ix, (list, tuple)):
                    _sub = tuple(
                        _rewrite_len_spec(_e, bound_actual, ctx, in_progress,
                                          allow_user_calls, callee=callee)
                        for _e in _ix)
                    if any(_e is None for _e in _sub):
                        return None
                    _new_idx.append(_sub)
                    continue
                _e = _rewrite_len_spec(_ix, bound_actual, ctx, in_progress,
                                       allow_user_calls, callee=callee)
                if _e is None:
                    return None
                _new_idx.append(_e)
            # The BASE may be a constant the CALLEE declares for itself — a
            # published file-scope identifier names the same object here as in
            # the callee's body, while this scope's spelling may denote a
            # DIFFERENT entity.  Only the NAME changes: the subscripts are
            # rewritten above by the ordinary rule, so the callee's dummies
            # are still bound to this call's actuals.
            _new_name = (_callee_published_name(callee, expr.name, ctx)
                         or expr.name)
            return _HARs(name=_new_name,
                         indices=_new_idx,
                         cpp_type=getattr(expr, 'cpp_type', None))
        if isinstance(expr, _HSRs):
            _start = (_rewrite_len_spec(expr.start, bound_actual, ctx,
                                        in_progress, allow_user_calls,
                                        callee=callee)
                      if expr.start is not None else None)
            _end = (_rewrite_len_spec(expr.end, bound_actual, ctx,
                                      in_progress, allow_user_calls,
                                      callee=callee)
                    if expr.end is not None else None)
            return _HSRs(name=expr.name, start=_start, end=_end,
                         step=expr.step, indices=list(expr.indices or []),
                         target=expr.target, via_pointer=expr.via_pointer,
                         elem_substr_section=expr.elem_substr_section)
        _tgt = (_rewrite_len_spec(expr.target, bound_actual, ctx, in_progress,
                                  allow_user_calls, callee=callee)
                if expr.target is not None else None)
        if expr.target is not None and _tgt is None:
            return None
        return _HMAs(target=_tgt, member=expr.member, indices=[],
                     via_pointer=expr.via_pointer,
                     cpp_type=getattr(expr, 'cpp_type', None))
    if isinstance(expr, _HBO):
        left = _rewrite_len_spec(expr.left, bound_actual, ctx, in_progress,
                                 allow_user_calls, callee=callee)
        right = _rewrite_len_spec(expr.right, bound_actual, ctx, in_progress,
                                  allow_user_calls, callee=callee)
        if left is None or right is None:
            return None
        return _HBO(op=expr.op, left=left, right=right)
    if isinstance(expr, _HUO):
        operand = _rewrite_len_spec(expr.operand, bound_actual, ctx,
                                    in_progress, allow_user_calls,
                                    callee=callee)
        if operand is None:
            return None
        return _HUO(op=expr.op, operand=operand)
    if isinstance(expr, _HLit):
        _lt = (expr.lit_type or "").upper()
        return expr if _lt in ("INTEGER", "REAL", "DOUBLE") else None
    if isinstance(expr, _HFC):
        # An INTRINSIC call inside a length specifier — ``MERGE(1, 0, n > 0)``
        # is the ordinary way a zero-or-one result width is written.  The
        # leaves are the callee's dummies exactly as they are anywhere else in
        # the specifier, so each argument is rewritten by this same rule and
        # the call is reassembled; a USER call is refused by default (a
        # scalar CHARACTER result's width must be renderable without running
        # anything but the one call the site itself makes).
        #
        # ``allow_user_calls`` admits one family BY THE STANDARD: a
        # specification expression may call a PURE procedure of the host
        # scope (F2018 7.5.2 / 8.5.8.2 — ``character(f(x)) function
        # test2(x)``).  The width is evaluated ONCE at the call site, and
        # this rendering appears exactly once (as the buffer's extent), so
        # admitting it duplicates no evaluation — the purity requirement is
        # what the source already states, not a property re-derived here.
        if not expr.is_intrinsic and not allow_user_calls:
            return None
        # ``SIZE(<array-valued user call>)`` — the element count of the call's
        # own result.  ``_local_array_inquiry`` answers this only for a
        # VARIABLE (it reads that array's declared dims), so a call operand
        # fell through to the "is every name visible here" test, which fails
        # for a call whose arguments name the CALLEE's locals — the exact
        # shape ``la(size(yoagly(size(ia_ik1))))`` reaches through
        # ``character(tricky_helper(...))``.  A rank-1 result's extent IS its
        # element count, and that extent is rendered by the same declaration
        # branch below, so the two are one answer.
        if expr.is_intrinsic and (expr.name or '').upper() == "SIZE" \
                and len(getattr(expr, 'args', None) or []) == 1:
            _inner0 = getattr(expr.args[0], 'expr', expr.args[0])
            if isinstance(_inner0, _HFC):
                _sized = _rewrite_len_spec(
                    _inner0, bound_actual, ctx, in_progress,
                    allow_user_calls, callee=callee)
                if _sized is not None:
                    return _sized
        if not expr.is_intrinsic:
            # A user call is renderable at the CALL SITE only if this scope
            # can NAME the procedure — a specification expression may call a
            # PURE procedure of the host scope (F2018 7.5.2 / 8.5.8.2), and
            # that procedure is visible here.  Emitting a name this unit never
            # declared produced ``F2C_ABI_PROC(ugly)`` and "'ugly_' was not
            # declared in this scope" (measured: gap_dg_mapping_1).
            #
            # But a name is not the only way to answer the call: an
            # interface body DECLARES the procedure's result extent
            # (F2018 15.4.3), and when that extent is renderable over this
            # call's own actuals, the VALUE is what the bound needs — there is
            # nothing to name.  That is the case for a generic interface
            # declared inside the callee's own body
            # (``la(size(yoagly(size(ia_ik1))))``), whose ``yoagly`` has no
            # caller-scope spelling at all but whose result extent
            # ``3*n+2`` reads straight off the actual.
            #
            # The two answers are tried in this order because they are not
            # alternatives to each other: a callable name keeps its call
            # (re-rendering a user procedure would run it), and only a name
            # the caller does not have falls through to the declaration.
            _cname = (expr.name or '').lower()
            if ctx.global_symbols is None \
                    or ctx.global_symbols.get(_cname) is None:
                # The DECLARATION authority is the table the passes PUBLISH,
                # never a fresh walk of ``ctx.hir_units``: lowering runs after
                # the AST purge and ``hir_units`` is EMPTY here, so rebuilding
                # the traversal at this point silently answers nothing and the
                # call is refused exactly as before (measured: this fix was
                # inert until it read the published table).
                #
                # ``array_result_dims`` is keyed by the SPECIFIC and — for a
                # block with one specific — by the generic too, which is the
                # spelling the call site writes.
                _dims = (getattr(ctx, 'array_result_dims', None)
                         or {}).get(_cname)
                if not _dims or len(_dims) != 1:
                    return None
                # The extent is stated over the body's dummies
                # (``complex(dp) :: ugly(3*n+2)``).  Bind each dummy to the
                # actual THIS call writes for it, positionally (F2018
                # 15.5.2.4), and rewrite the extent by the same rule that
                # binds every other specifier leaf — the answer stays HIR, so
                # the enclosing expression is built around a value, never
                # around the callee's own identifier.
                _entries = ((getattr(ctx, 'iface_param_types', None) or {})
                            .get(_cname))
                if not _entries:
                    return None
                _raw = [getattr(a, 'expr', a)
                        for a in (getattr(expr, 'args', None) or [])]
                _by_dummy: Dict[str, Any] = {}
                for _i, _ent in enumerate(_entries):
                    _dn = str(_ent[0] or '').lower()
                    if not _dn or _i >= len(_raw) or _raw[_i] is None:
                        continue
                    # An actual binds a dummy only if the CALLER can render
                    # it.  `yoagly(size(ia_ik1))` written inside `tricky`
                    # passes `tricky`'s OWN local, so substituting it emitted
                    # ``size<...>(ia_ik1)`` into a scope that has no
                    # ``ia_ik1`` — "'ia_ik1' was not declared in this scope",
                    # a build failure where the previous refusal had left a
                    # clean DIFF (measured: gap_dg_mapping_1 on both ifort
                    # configurations).
                    #
                    # But a name of the CALLEE's own scope is not necessarily
                    # unanswerable: an inquiry over one of the callee's local
                    # arrays is answered by that array's DECLARED extent
                    # (``_local_array_inquiry``, the same path a specifier
                    # leaf takes).  So the actual is first REWRITTEN by that
                    # rule, and only an actual that survives neither route is
                    # a refusal.
                    _bound = _rewrite_len_spec(
                        _raw[_i], bound_actual, ctx, in_progress,
                        allow_user_calls, callee=callee)
                    if _bound is None:
                        if not _names_visible_in_caller(_raw[_i], ctx, callee):
                            return None
                        _bound = _raw[_i]
                    _by_dummy.setdefault(_dn, _bound)
                _up = getattr(_dims[0], 'upper_expr', None)
                if _up is None:
                    return None
                return _rewrite_len_spec(
                    _up, lambda _n: _by_dummy.get((_n or '').lower()),
                    ctx, in_progress, allow_user_calls, callee=callee)
        new_args = []
        for a in expr.args:
            inner = a.expr if isinstance(a, _HCA) else a
            # ── LBOUND/UBOUND/SIZE of a CALLEE-LOCAL array ──
            # A specifier may name an array of the CALLEE's own scope when
            # that declaration is an initialisation expression — legal in a
            # specification expression, and gfortran accepts exactly the
            # empty-array form this shape comes from (measured:
            # gap_dg_array_constructor_22, where gfortran rejects a plain
            # local in the same position but compiles
            # ``character(lbound(sv2,1)-3) f``).  The caller has no other
            # route to the value: the published signature carries only the
            # dummies and the caller's scope holds none of the callee's
            # locals.  The answer comes from the callee's OWN ``HirDim``s,
            # published by CharLenPass — the same declaration data
            # ``_decl_len_spec`` reads — so no second model of the bound is
            # introduced here.
            _lq = _local_array_inquiry(expr, inner, ctx, bound_actual,
                                       in_progress, allow_user_calls,
                                       callee=callee)
            if _lq is not None:
                # The callee's own declaration ANSWERS this inquiry, so the
                # answer REPLACES the call — ``lbound(sv1, 1)`` is the value
                # ``size(x, 1)``, not ``lbound(size(x, 1), 1)``.  It arrives
                # already rewritten against this call's actuals (the bound it
                # came from names the callee's dummies), so there is nothing
                # left to assemble around it.
                return _lq
            rewritten = _rewrite_len_spec(inner, bound_actual, ctx,
                                          in_progress, allow_user_calls,
                                          callee=callee)
            if rewritten is None:
                # An argument that needs no rewriting may still be a name of
                # the CALLEE's scope that this caller also sees (a module
                # variable, a sibling's declaration) — ``LEN_TRIM(names(i))``
                # in a module function's result specifier.  Kept as written
                # when every name in it resolves here and none of them is one
                # of the callee's dummies; a name the caller does not have
                # stays a loud refusal.
                if not _names_visible_in_caller(inner, ctx, callee):
                    return None
                new_args.append(_HCA(expr=inner))
                continue
            new_args.append(_HCA(expr=rewritten))
        return _HFC(name=expr.name, args=new_args,
                    is_intrinsic=expr.is_intrinsic,
                    cpp_intrinsic_name=expr.cpp_intrinsic_name,
                    keyword_args=list(expr.keyword_args or []))
    if isinstance(expr, _HV):
        # An INTEGER dummy used AS the length (``CHARACTER(LEN=n)``): replace
        # it with the actual the call binds to it, so the caller's own
        # expression is what the buffer is sized from.
        actual = bound_actual((expr.name or "").lower())
        if actual is None:
            # NOT one of the callee's dummies: a name of the callee's own
            # scope used directly as a length term — the module variable in
            # ``character(f(x) + c_size)``.  The rule is the one the LEN
            # operand path already applies: kept AS WRITTEN when this call
            # site resolves the spelling to an entity of its own.  That test
            # is what makes the difference safe — a name the CALLEE declares
            # locally resolves here too (the symbol table is name-keyed) and
            # is refused by ``_names_visible_in_caller``, so this fallback
            # cannot emit an object the caller does not have (measured:
            # ``'la' was not declared in this scope``).  Without it the arm
            # declined the whole specifier and the buffer kept the width-1
            # default (measured: gap_dg_mapping_1).
            if not _names_visible_in_caller(expr, ctx, callee):
                return None
            _nm = (expr.name or "").lower()
            # RENAMED, not merely accepted: a name the callee declares for
            # itself and that IS renderable here is the published PARAMETER,
            # and the published identifier is the one object both scopes
            # share.  Returning the node unchanged emitted the caller's
            # same-spelled PUBLIC entity instead (measured:
            # gap_dg_char_result_15's ``names``).
            return _HV(name=(_callee_published_name(callee, _nm, ctx)
                             or expr.name))
        if not (_hir_is_repeatable(actual, ctx)
                or _is_pure_inquiry(actual, ctx)):
            return None
        return actual
    if isinstance(expr, _HAC):
        # An ARRAY CONSTRUCTOR standing in a specifier — the ordinary way one
        # hands a scratch array to a pure inquiry, as in
        # ``character(f((/(.TRUE., i=1, size(la))/)) + c_size)``.  Its
        # elements are VALUES, not length terms, so each is rewritten by the
        # value rule below; its implied-DO bounds still name the callee's
        # locals and reach ``_local_array_inquiry`` through the ordinary
        # argument path.  Not traversed, the constructor answered "visible"
        # as a whole and ``size(la)`` was emitted into a caller with no
        # ``la`` (measured: gap_dg_mapping_1, "'la' was not declared in this
        # scope").
        _elems: List[Optional[HirExpr]] = [
            _rewrite_constructor_value(x, bound_actual, ctx, in_progress,
                                       allow_user_calls, callee)
            for x in (expr.elements or [])]
        if any(x is None and y is not None
               for x, y in zip(_elems, expr.elements or [])):
            return None
        return _HAC(elements=_elems, type_spec=expr.type_spec,
                    type_spec_len=expr.type_spec_len)
    if isinstance(expr, _HID):
        # The implied-DO inside such a constructor: its BODY is a value list
        # and its bounds are integer expressions.  Both are rewritten by the
        # rule that fits them — the bounds by this one (they are lengths, and
        # ``size(<callee local>)`` is exactly the inquiry
        # ``_local_array_inquiry`` answers), the body by the value rule.
        _body = [_rewrite_constructor_value(x, bound_actual, ctx, in_progress,
                                            allow_user_calls, callee)
                 for x in (expr.body or [])]
        if any(x is None and y is not None
               for x, y in zip(_body, expr.body or [])):
            return None
        _start = (_rewrite_len_spec(expr.start, bound_actual, ctx, in_progress,
                                    allow_user_calls, callee=callee)
                  if expr.start is not None else None)
        _end = (_rewrite_len_spec(expr.end, bound_actual, ctx, in_progress,
                                  allow_user_calls, callee=callee)
                if expr.end is not None else None)
        _step = (_rewrite_len_spec(expr.step, bound_actual, ctx, in_progress,
                                   allow_user_calls, callee=callee)
                 if expr.step is not None else None)
        if (expr.start is not None and _start is None) \
                or (expr.end is not None and _end is None) \
                or (expr.step is not None and _step is None):
            return None
        return _HID(body=_body, var=expr.var, start=_start, end=_end,
                    step=_step)
    return None


def _local_array_inquiry(call: Any, arg: Any, ctx: LowerContext,
                         bound_actual: Callable[[str], Optional[Any]],
                         in_progress: Tuple[int, ...] = (),
                         allow_user_calls: bool = False,
                         callee: str = "") -> Optional[Any]:
    """``LBOUND/UBOUND/SIZE(<callee-local array>[, d])`` in CALLER terms.

    A result-length specifier is written in the CALLEE's scope (F2018 7.5.2),
    and one of its leaves may name an array of the callee's OWN scope when
    that declaration is an initialisation expression — ``character(0) ::
    h4(1:minval([(1,i=1,0)],1))``, ``character(0) :: sv1(size(x,1):size(h4))``,
    ``character(lbound(sv2,1)-3) :: f``.  gfortran accepts exactly this
    (measured: it REJECTS a plain local in the same position but accepts the
    empty-array form, gap_dg_array_constructor_22), and the caller has no
    other route to the value: the published signature carries only the
    dummies and the caller's scope holds none of the callee's locals
    (measured: ``gs.get('sv2')`` is empty at the call site).

    The ANSWER is not a number: the bound is itself an expression over the
    callee's dummies (``sv2``'s lower bound is ``2*lbound(sv1,1)``, and
    ``sv1``'s is ``size(x,1)``), so what this returns is the callee-scope HIR
    of that bound, handed straight to ``_rewrite_len_spec`` so the dummies
    inside it are bound to THIS call's actuals by the rule that governs every
    other specifier leaf.  No second model of the bound is introduced: the
    nodes come from the callee's own ``HirDim``s, published by
    ``CharLenPass`` from the same declarations ``_decl_len_spec`` reads.

    ``None`` — the loud refusal — when the shape is not answerable: an
    unknown dimension, a bound the declaration does not state, a local whose
    own bound is not renderable.  ``in_progress`` carries the dim lists being
    expanded, so a cyclic declaration refuses instead of recursing forever.

    *call* is the inquiry (already known to be one of the three names) and
    *arg* its array argument.
    """
    from src.hir.nodes import (HirFunctionCall as _HFCq, HirVariable as _HVq,
                               HirLiteral as _HLitq, HirCallArg as _HCAq,
                               HirBinaryOp as _HBOq)
    from src.hir.dim_expr import constant_extent as _const_ext
    from src.intrinsics import BOUND_INQUIRY_SIDE as _SIDE
    name = (getattr(call, 'name', '') or "").upper()
    # SIZE is the extent inquiry and has no side; the bound inquiries say
    # WHICH bound through the intrinsics table, never by a name comparison
    # here (铁律 1).  Any other name is not this family.
    _size_inquiry = name == "SIZE"
    if not _size_inquiry and name not in _SIDE:
        return None
    if not isinstance(arg, _HVq) or not arg.name:
        return None
    # DIM argument, if the call states one; LBOUND/UBOUND require it, SIZE
    # may omit it (then the product over all dimensions is the answer).
    dim_val: Optional[int] = None
    rest = [getattr(a, 'expr', a) for a in (getattr(call, 'args', []) or [])][1:]
    if rest:
        _d = rest[0]
        if isinstance(_d, _HLitq):
            try:
                dim_val = int(_d.value)
            except (TypeError, ValueError):
                return None
        else:
            return None            # a run-time DIM: not a compile-time fact
    dims = _callee_local_dims_for(arg.name, ctx)
    if dims is None or id(dims) in in_progress:
        return None

    def _bound(d: Any, which: str) -> Optional[Any]:
        """One stated bound of *d* as HIR, or None when it states none."""
        expr = getattr(d, which + '_expr', None)
        if expr is not None:
            return expr
        val = getattr(d, which, None)
        if isinstance(val, int):
            return _HLitq(value=val, lit_type="INTEGER")
        return None

    def _extent(d: Any) -> Optional[Any]:
        """``MAX(ub - lb + 1, 0)`` — the ONE extent rule, F2018 5.3.8.3."""
        e = _const_ext(d)
        if e is not None:
            return _HLitq(value=e, lit_type="INTEGER")
        up = _bound(d, 'upper')
        if up is None:
            return None
        lo = _bound(d, 'lower')
        if lo is None:
            if getattr(d, 'lower', None) is not None:
                return None
            lo = _HLitq(value=1, lit_type="INTEGER")
        diff = _HBOq(op='-', left=up, right=lo)
        plus = _HBOq(op='+', left=diff,
                     right=_HLitq(value=1, lit_type="INTEGER"))
        return _HFCq(name="MAX",
                     args=[_HCAq(expr=plus),
                           _HCAq(expr=_HLitq(value=0, lit_type="INTEGER"))],
                     is_intrinsic=True)

    rank = len(dims)
    if dim_val is None:
        if not _size_inquiry:
            return None            # LBOUND/UBOUND need a dimension
        total: Optional[Any] = _HLitq(value=1, lit_type="INTEGER")
        for _d in dims:
            _e = _extent(_d)
            if _e is None:
                return None
            total = _HBOq(op='*', left=total, right=_e)
        answer = total
    else:
        if not (1 <= dim_val <= rank):
            return None
        _dim = dims[dim_val - 1]
        if _size_inquiry:
            answer = _extent(_dim)
        else:
            answer = _bound(_dim, _SIDE[name])
        if answer is None:
            return None
    # The bound names the callee's dummies (and possibly further callee
    # locals), so it is rewritten by the same rule that binds every other
    # specifier leaf — never re-implemented here.  ``callee`` MUST travel
    # with it: the bound is still text of the CALLEE's scope, so a leaf
    # inside it may name another of that scope's declarations
    # (``size(la)``'s extent is ``size(yoagly(size(ia_ik1)))``, whose own
    # extent comes from an interface body in the same unit).  Dropping it
    # made every such leaf resolve against no unit at all.
    return _rewrite_len_spec(answer, bound_actual, ctx,
                             in_progress + (id(dims),), allow_user_calls,
                             callee=callee)


def _callee_local_dims_for(arr_name: str,
                           ctx: LowerContext) -> Optional[list]:
    """The ``HirDim`` list of *arr_name* as SOME callee declares it.

    ``callee_local_array_dims`` is keyed by unit; a specifier does not say
    which unit it came from, so the entry is matched by array name.  Two
    units declaring the same local name with DIFFERENT dims would make the
    answer ambiguous, and an ambiguous width is exactly what the char-len
    invariant forbids — so a disagreement answers ``None`` (the caller then
    keeps its refusal) rather than picking one.
    """
    table = getattr(ctx, 'callee_local_array_dims', None) or {}
    found: Optional[list] = None
    for _unit, _dims in table.items():
        _d = (_dims or {}).get((arr_name or "").lower())
        if _d is None:
            continue
        if found is not None and found != _d:
            return None            # ambiguous across units
        found = _d
    return found

_INQUIRY_INTRINSICS = frozenset({"LEN", "SIZE", "LBOUND", "UBOUND",
                                 "SHAPE", "KIND", "RANK"})


def _is_pure_inquiry(expr: Any, ctx: LowerContext) -> bool:
    """True when *expr* is a standard INQUIRY over references and literals.

    Such a call computes a property of its operand — an array's/extent's
    shape, a CHARACTER's width — and has no effect: re-emitting it at the
    call site costs a register read and changes nothing.  ``_hir_is_repeatable``
    is deliberately narrower (it also guards RE-EVALUATION of operands that
    are themselves calls), so a bound written as ``dimension f(len(chr))``
    stopped there even though ``LEN`` of an array is not an evaluation at all.

    Every argument must itself be a reference/literal (or another such
    inquiry), so nothing with a side effect can hide behind the name.
    """
    from src.hir.nodes import (HirFunctionCall as _HFC, HirCallArg as _HCA)
    if not isinstance(expr, _HFC) or not getattr(expr, 'is_intrinsic', False):
        return False
    if (expr.name or "").upper() not in _INQUIRY_INTRINSICS:
        return False
    for a in expr.args:
        inner = a.expr if isinstance(a, _HCA) else a
        if not (_hir_is_repeatable(inner, ctx) or _is_pure_inquiry(inner, ctx)):
            return False
    return True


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
    # A published result-length specifier is the fact that answers this: it
    # says the callee's result is a CHARACTER whose width is a specification
    # expression over its dummies.  It is published for SCALAR assumed-length
    # results and for the CHARACTER ELEMENTS of ARRAY-valued ones
    # (CharLenPass), and for the array case the element width is exactly what
    # ``LEN(that_call)`` asks — so the membership test is the specifier, not
    # the scalar-ABI set.
    if inner_name not in (ctx.char_return_len_specs or {}):
        return None
    spec = (ctx.char_return_len_specs or {}).get(inner_name)
    if spec is None:
        return None
    callee_params = (_sig_of(ctx, inner_name) or {}).get("params", [])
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
                return _UNBOUND_DUMMY
            return inner_args[i]
        return None

    return _rewrite_len_spec(spec, _bound_actual, ctx,
                             in_progress + (id(inner),), callee=inner_name)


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
        if getattr(expr, 'is_intrinsic', False):
            # ANY OTHER intrinsic is answered by the question its own reason
            # for being refused poses: re-emitting the call re-runs its
            # OPERANDS, and nothing else.  An intrinsic's own body has no
            # side effect — the runtime helpers are pure arithmetic — so an
            # intrinsic whose arguments are all repeatable is repeatable, and
            # one holding a user call is not.  Grouping by NAME answered this
            # for the CHARACTER family above (whose width IS the inquiry) and
            # refused the rest wholesale; that blanket refusal also rejected
            # ``MAX(7-1+1, 0)``, an extent computed from literals alone, which
            # left ``la``'s own answer unrenderable and the caller's buffer at
            # the fallback width (measured: gap_dg_mapping_1's
            # ``character(tricky_helper(...))`` stayed one byte wide while its
            # specifier was a constant).
            #
            # The measurement that motivated the blanket rule still holds:
            # ``strs(size([bump(1), bump(2)]))`` is refused, because ``bump``
            # is a user call and this arm recurses into it.
            return all(_hir_is_repeatable(getattr(a, 'expr', a), ctx)
                       for a in (expr.args or []))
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


def _char_ret_prelude(pending: List[_PendingCharRet]) -> List[CppStatement]:
    """Build ``[temp_decl, call_stmt, ...]`` for pending hidden-ret calls.

    Each entry is ``(temp_name, temp_type, call_expr)`` — an array-valued
    return may also carry an initializer as a 4th element
    ``(temp_name, temp_type, call_expr, init_expr)`` so the temporary buffer
    is constructed with its shape.  A ``call_expr`` of None emits only the
    declaration (used for assumed-shape descriptor temporaries: the
    descriptor is constructed by the initializer and consumed by the
    enclosing call expression via ``&temp``).  An optional 5th element is a
    list of statements emitted AFTER the declaration and BEFORE the call —
    the width setup (``resize_each``) of a runtime-width CHARACTER result
    buffer, which must run before the callee writes into it.
    """
    from src.cpp_ir.nodes import CppVarDecl, CppExprStmt, CppStatement
    stmts: List[CppStatement] = []
    for pending_item in pending:
        temp_name, temp_type, call_expr = pending_item[0], pending_item[1], pending_item[2]
        init_expr = pending_item[3] if len(pending_item) > 3 else None
        pre_stmts = pending_item[4] if len(pending_item) > 4 else None
        # A DECLARATION WITH AN INITIALIZER is what a forward ``GO TO`` is
        # forbidden to jump over, so a temporary whose type is KNOWN is
        # emitted as a declaration and a separate assignment.  Fortran may
        # jump past the statement that carries it (the skipped statement just
        # does not run), and the generated C++ must keep that legal — the
        # initializer form made NASTRAN-95's mis/alg04.f and mis/alg08.f
        # uncompilable ("jump to label crosses initialization of
        # '_f2c_paren_N'").
        #
        # ``auto`` cannot be declared without one, so a type the caller left
        # deduced keeps the initializer; that residue is the pre-existing
        # behaviour and is the reason ``_paren_temp_type`` states a real type
        # wherever the actual has one.
        if init_expr is not None and not _is_auto_type(temp_type):
            stmts.append(CppVarDecl(name=temp_name, type=temp_type))
            stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                left=CppVariableRef(name=temp_name), op=" = ",
                right=init_expr)))
        else:
            stmts.append(CppVarDecl(name=temp_name, type=temp_type,
                                    init_expr=init_expr))
        if pre_stmts:
            stmts.extend(pre_stmts)
        if call_expr is not None:
            stmts.append(CppExprStmt(expr_obj=call_expr))
    return stmts


def _is_auto_type(t: Optional[CppType]) -> bool:
    """Whether *t* is the deduced ``auto`` spelling (or absent)."""
    if t is None:
        return True
    return (isinstance(t, CppFundamentalType)
            and getattr(t, 'name', '') == 'auto')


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
    from src.hir.callee_sig import callee_signature as _calsig3
    sig = _calsig3(ctx, name) or {}
    ret = sig.get("return_type")
    if isinstance(ret, CppStringType):
        return getattr(ret, 'char_kind', 0) or 0
    return 0


def _char_ret_target_is_buffer(ret_target_name: Optional[str],
                               ctx: LowerContext) -> bool:
    """True when the assignment target may serve as the hidden result buffer.

    Only a whole SCALAR CHARACTER object can be the result object.  An ARRAY
    target is conformable through scalar EXPANSION (``character(2) :: c(1);
    c = trim_append(...)``), so the callee must write a temporary that the
    enclosing assignment then broadcasts — handing it the array's storage
    addressed one element as if its whole capacity were the string.

    The symbol table answers "is this name an array", the same authority every
    other target-shape decision reads.  This predicate is shared by the two
    places that must agree on the answer: whether the target is passed as the
    buffer, and whether a caller-scope ``result_len`` has to be computed.
    """
    if not ret_target_name:
        return False
    sym = ctx.global_symbols.get(ret_target_name)
    return not (sym is not None and getattr(sym, 'is_array', False))


def _lower_char_ret_call(name: str, args_with_len: list,
                         ret_target_name: Optional[str],
                         ctx: LowerContext,
                         result_len: Optional[CppExpression] = None,
                         char_kind: int = 0,
                         ret_target_ref: Optional[CppExpression] = None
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
        _obj_ref = (ret_target_ref if (_target_is_desc and ret_target_ref is not None)
                    else CppVariableRef(name=_obj_name))
        args_with_len[0:0] = [
            CppFunctionCall(name=_dobj(), args=[_obj_ref]),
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
                          mod_name=module_proc_owner(name, ctx),
                          symbol=call_symbol_override(name, ctx)),
            None))
        return CppVariableRef(name=_obj_name)
    # The assignment target may serve as the hidden result buffer only when it
    # IS the result object — see ``_char_ret_target_is_buffer`` — and when the
    # callee cannot designate that same storage itself (``ret_target_may_alias_
    # callee``: module/COMMON/EQUIVALENCE/an actual here).
    if ret_target_name is not None and ret_target_may_alias_callee(
            ret_target_name, name, [], ctx):
        ret_target_name = None
        ret_target_ref = None
    if _char_ret_target_is_buffer(ret_target_name, ctx):
        assert ret_target_name is not None
        # The TARGET's own rendered reference — the assignment lowerer hands
        # one over, and it carries the module qualification a bare Fortran
        # name loses (a module array is ``F2C_ABI_MODULE(mod, name)``).
        _tref = (ret_target_ref if ret_target_ref is not None
                 else CppVariableRef(name=ret_target_name))
        _tref_txt = _tref.render()
        ret_args = [
            CppDataRef(inner=_tref),
            _CppStaticCast(
                inner=CppFunctionCall(
                    name=f"{_tref_txt}.capacity", args=[]),
                target_type=f2c_len_type_name()),
        ]
        args_with_len[0:0] = ret_args
        return None
    if result_len is None:
        # The result width is not answerable from the callee's specifier, but
        # the CALLER's own declaration can still state it: a
        # ``CHARACTER*(*)`` function declared here as ``character(4),
        # external :: g`` has that declaration as its only width, and it is
        # the caller's (F2018 15.5.2.4 — the caller creates the result
        # object).  Reading it from the symbol keeps the buffer exactly as
        # wide as the object the source names.
        _rsym = ctx.global_symbols.get(name.lower())
        _rt = getattr(_rsym, 'cpp_type', None)
        _declared_len = (getattr(_rt, 'length', 0)
                         if isinstance(_rt, CppStringType) else 0)
        if isinstance(_declared_len, int) and _declared_len > 0:
            result_len = CppLiteral(value=str(_declared_len))
    if result_len is None:
        # Still unknown: the buffer has to EXIST anyway.  A CHARACTER*(*)
        # result is a caller-owned hidden buffer, so naming one without
        # declaring it emitted a reference to a variable no scope defines
        # (measured: gap_dg_parent_result_ref_2's ``F2C_ABI_PROC(g)
        # (_f2c_retbuf_g, 0)``, "‘_f2c_retbuf_g’ was not declared in this
        # scope").  The SAME temporaries the answered case builds are used
        # here, with the runtime-length string carrying whatever width the
        # callee's own declaration states at run time.
        _temp_name_u = _char_ret_temp_name(name, ctx)
        _temp_type_u: CppType = CppStringType(length=0, deferred=True,
                                              char_kind=char_kind)
        _temp_init_u: Optional[CppExpression] = CppFunctionCall(
            name=f2c_retbuf_name(), args=[CppLiteral(value="0")])
        args_with_len[0:0] = [
            CppDataRef(inner=CppVariableRef(name=_temp_name_u)),
            _CppStaticCast(
                inner=CppFunctionCall(
                    name=f"{_temp_name_u}.capacity", args=[]),
                target_type=f2c_len_type_name()),
        ]
        ctx.pending_char_ret.append(
            (_temp_name_u, _temp_type_u,
             CppF2CAbiCall(name=name, args=args_with_len,
                           mod_name=module_proc_owner(name, ctx),
                           symbol=call_symbol_override(name, ctx)),
             _temp_init_u))
        return CppVariableRef(name=_temp_name_u)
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
         CppF2CAbiCall(name=name, args=args_with_len, mod_name=mod_name,
                       symbol=call_symbol_override(name, ctx)),
         temp_init))
    return CppVariableRef(name=temp_name)


def ret_target_may_alias_callee(target_name: str, callee: str,
                                raw_args: list,
                                ctx: LowerContext) -> bool:
    """True when handing *target_name* to *callee* as its result is unsafe.

    A function RESULT is a distinct object (F2018 15.5.2.4: it is created on
    entry and lives independently of the caller's variables), so the caller's
    own storage may stand in for it only when the callee cannot designate
    that same object.  If it can, the two are aliases and the callee's early
    writes into the result corrupt values it still has to read.

    Measured: gap_dg_aliasing_array_result_1's module array ``foo_a`` assigned
    from a module function whose body reads ``foo_a`` — passing ``foo_a`` as
    the hidden result buffer made ``foo_f = foo_a - foo_f`` read its own
    partially-written result and stopped the fixture.

    The observation paths are asked of the same authorities every other
    visibility question reads: module membership (``own_module_vars`` /
    ``external_module_ref``), COMMON and EQUIVALENCE storage (symbol
    attributes), an internal procedure seeing its host's locals, and the
    call's own actual list.
    """
    low = (target_name or "").lower()
    if not low:
        return False
    if (callee or "").lower() in (ctx.contained_names or ()):
        return True      # an internal procedure sees its host's locals
    if low in (ctx.own_module_vars or {}):
        return True
    if external_module_var_ref(low, ctx) is not None:
        return True
    sym = ctx.global_symbols.get(low)
    if sym is not None and (sym.is_common or sym.is_equivalence
                            or sym.storage_class == "COMMON"):
        return True
    from src.hir.nodes import HirVariable as _HV
    for a in (raw_args or []):
        if isinstance(a, _HV) and (a.name or "").lower() == low:
            return True
    return False


def _target_needs_reallocation(target_name: str, ctx: LowerContext) -> bool:
    """True when an array target must be ALLOCATED before it can hold a result.

    An ALLOCATABLE array's shape is DEFERRED (F2018 5.4.6): its declaration
    states none, and the object carries extents only once allocated.  Whether
    it is allocated — and to what shape — is a run-time fact this compiler
    does not track, so the caller's buffer cannot be proven conformable with
    the result.  It therefore always takes the temporary, which the
    assignment then copies with intrinsic-assignment semantics (allocating to
    the result's shape, F2018 10.2.1.3).  Measured: an unallocated ``x``
    reached the callee as a zero-sized descriptor and it wrote through a null
    base (gap_dg_realloc_on_assign_15).
    """
    sym = ctx.global_symbols.get((target_name or "").lower())
    return bool(sym is not None and getattr(sym, 'is_allocatable', False))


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
                          ctx: LowerContext,
                          lowered_args: Optional[list] = None,
                          callee_result_name: str = "",
                          ) -> Callable[[str], Optional[str]]:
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

    ``lowered_args`` is that same list ALREADY LOWERED (``args_with_len``,
    1:1 with ``raw_args``).  It is consulted only when the HIR form cannot be
    rendered without re-evaluating it: an actual Fortran associates through a
    TEMPORARY — an array constructor, an array expression, a CHARACTER result
    buffer — lowers to a named temporary (``_f2c_desc_N`` / ``_f2c_retbuf_*``)
    that the enclosing body will materialize once.  Binding the dummy to THAT
    NAME is what lets the extent stay a run-time expression
    (``size(yy)`` → ``f2c::size<...>(_f2c_desc_N)``) while the callee still
    receives the one temporary (``gap_dg_char_result_13``'s
    ``nfunc("_"//bar(i)//...``: bar runs once, not twice).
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
                # Not a callee dummy.  A specification expression may also
                # name a MODULE variable of the callee's own scope (``SIZE(
                # TRANSFER(v, BytesPrototype))``), and such a name is
                # answerable here when THIS unit imports that variable — the
                # USE-imported reference authority (``external_module_var_ref``)
                # then names the one entity the callee meant, with its module
                # mangling, rather than a plausible same-named local.
                ref = external_module_var_ref(key, ctx)
                if ref is not None:
                    cache[key] = _render_for_lvalue(ref)
                    if cache[key] is not None:
                        return cache[key]
                # Anything else (a callee LOCAL variable, a PARAMETER of the
                # callee's own scope) has no caller-scope binding here.
                # Rendering it from the caller's scope would guess at a
                # binding, so the name is declined and the caller keeps its
                # E030 refusal — the same answer the defining-side rendering
                # got before this path existed.
                declined.add(key)
                return cache[key]
            a = raw_args[i]
            ea = a.expr if hasattr(a, 'expr') else a
            if ea is not None:
                rend = _render_bound_actual(ea, ctx, callee_result_name)
                if rend is None and lowered_args is not None \
                        and i < len(lowered_args):
                    # The already-lowered actual, when it is a NAME (the
                    # temporary the call site materialized for this actual).
                    rend = _render_lowered_bound_actual(lowered_args[i])
                if rend is not None:
                    cache[key] = rend
                else:
                    # A DUMMY the call binds but this resolver cannot render:
                    # the extent naming it has no caller-scope answer.
                    declined.add(key)
        return cache[key]

    resolve.declined = declined  # type: ignore[attr-defined]
    return resolve


def _is_array_section_actual(ea: Any, ctx: Optional["LowerContext"] = None) -> bool:
    """True when *ea* is an ARRAY SECTION used as an actual argument.

    A section (``a(1:5:2, 1:5:2)``) denotes an ARRAY (F2018 9.5.3.2) and, like
    a constructor, has no storage the callee could be handed as a whole — so
    Fortran associates it through a copy-in temporary.  It is recognized
    structurally (a RANGED subscript), because ``HirArrayRef.cpp_type`` is the
    ELEMENT type whatever the subscripts are; ``_is_array_value_expr`` states
    why that rank question is not answered there.

    Only a RANGED subscript qualifies: an all-scalar subscript is a single
    element (a scalar value), which the element paths handle.
    """
    from src.hir.nodes import (
        HirArrayRef as _HAR, HirSubstringRef as _HSR,
        HirMemberAccess as _HMAsec)
    if isinstance(ea, _HAR):
        from src.cpp_ir.cpp_types import CppArrayType as _CATsec
        # A subscript that is itself an ARRAY is a VECTOR SUBSCRIPT — a
        # section of its own (F2018 9.5.3.3 groups it with the triplet form
        # as an "array section"), whose value the runtime gathers into a
        # fresh array.  It has no storage the callee could be handed as a
        # whole, exactly like the triplet form, so it belongs here: passed as
        # a bare data pointer the callee read a descriptor out of an element
        # buffer (measured: ``check_values(a(idx(2:1:-1)), ...)`` SIGSEGV,
        # gap_dg_vector_subscript_9).  The subscript's own resolved type is
        # the authority, so a variable, a section, a constructor and a
        # function result are all covered without enumerating spellings.
        return (any(isinstance(i, (list, tuple)) for i in (ea.indices or []))
                or any(isinstance(getattr(i, 'cpp_type', None), _CATsec)
                       for i in (ea.indices or [])))
    if isinstance(ea, _HMAsec):
        # A COMPONENT's subscripts select a section of the component by the
        # same rule and the same structural fact (F2018 9.5.3.2): in
        # ``s(1,1)%a(:, :)`` the ranges are on the MEMBER access, and the
        # node's own type says array — while ``s%a(1, 1)``, whose subscripts
        # are all scalars, is a PART REFERENCE (each element is a scalar) and
        # has its own arm (``_is_part_ref_value``).  Missing the member form
        # left the section to the generic array wrap, so an assumed-shape
        # dummy received ``f2c_arg(section)`` — a data pointer where its slot
        # is a descriptor (measured: gap_dg_aliasing_dummy_4's
        # ``call test_sub(s(1, 1)%a(:, :), 1000)``, SIGSEGV in the callee).
        from src.cpp_ir.cpp_types import CppArrayType as _CATm
        return (any(isinstance(i, (list, tuple)) for i in (ea.indices or []))
                or any(isinstance(getattr(i, 'cpp_type', None), _CATm)
                       for i in (ea.indices or [])))
    # The rank-1 section spelling (``t(1:8:2)``) is the same construct: the
    # node carries a RANGE (any of start/end/step).  An OPEN-ENDED section
    # (``a(101:)`` — only START written) is one too, but the same node kind
    # spells a CHARACTER SUBSTRING (``s(2:)``), which is a scalar.  The BASE's
    # declared shape tells them apart, and only a caller that supplies the
    # context can ask it; without one, the open form is left to the ranged
    # cases below rather than guessed.
    if not isinstance(ea, _HSR):
        return False
    # The node's RESOLVED TYPE is the authority for which construct this is,
    # and it already distinguishes them: a section of an ARRAY base resolves
    # to the array type, while a substring of a scalar CHARACTER resolves to
    # a (deferred/fixed) CHARACTER — one value (F2018 9.4.2).  Judging by the
    # presence of a range instead made every CLOSED substring (``char_a(5:5)``,
    # ``x%c(2:4)``) an "array section", so an elemental defined assignment
    # expanded element-wise over a scalar and emitted ``substr_proxy(i)``
    # (measured: gap_dg_alloc_comp_assign_6's ``res = char_a(5:5)``).
    from src.cpp_ir.cpp_types import CppStringType as _CSTsec
    if isinstance(getattr(ea, 'cpp_type', None), _CSTsec):
        return False
    if ea.end is not None or ea.step is not None:
        return True
    if ctx is None:
        return False
    if ea.target is not None and not ea.name:
        return False
    # ``a(:)`` — BOTH bounds elided — is the whole-array section, and it is
    # the same construct as ``a(lo:)``: the base's declared shape decides
    # whether it is an array section or a whole-string CHARACTER substring,
    # which the symbol table answers and no syntactic spelling does.  Missing
    # this arm passed the section as the BARE array (``show(f2c_arg(a))``)
    # where an assumed-shape dummy expects a descriptor, so the callee read
    # the element buffer as a descriptor — SIGSEGV (measured:
    # ``call show(a(:))`` on ``integer :: a(0:3)``).
    return symbol_is_array(ctx.global_symbols.get((ea.name or "").lower()))


def _section_contiguous(ea: Any) -> bool:
    """Is this array-section actual's storage PROVABLY contiguous?

    An array section is contiguous (F2018 9.5.4) when its subscripts are
    scalar or unit-stride triplets and, wherever a triplet is not a full
    range, everything in front of it covers whole dimensions.  Only forms
    this layer can decide WITHOUT the array's own extents are accepted — a
    triplet written ``a:b`` might or might not cover the dimension, so it is
    treated as partial.  Answering "not contiguous" costs a copy; answering
    "contiguous" wrongly makes the callee read the parent's memory instead of
    the section's elements.
    """
    idxs = list(getattr(ea, 'indices', None) or [])
    if not idxs:
        return False

    def _is_range(i: Any) -> bool:
        return isinstance(i, (list, tuple))

    def _is_full(i: Any) -> bool:
        if not _is_range(i) or len(i) < 2:
            return False
        if i[0] is not None or i[1] is not None:
            return False
        return len(i) < 3 or i[2] is None

    def _unit_step(i: Any) -> bool:
        if not _is_range(i) or len(i) < 3 or i[2] is None:
            return True
        from src.hir.nodes import HirLiteral as _HL
        return isinstance(i[2], _HL) and str(i[2].value) == "1"

    # The LAST subscript that is not a full range has to be the only partial
    # one, everything in front of it must cover its whole dimension, and
    # everything behind it must be a scalar (a triplet there would multiply
    # the element stride).
    d = None
    for k, i in enumerate(idxs):
        if not _is_full(i):
            d = k
    if d is None:
        return True                      # every dimension is a full range
    for k in range(d):
        if not _is_full(idxs[k]):
            return False
    if not _unit_step(idxs[d]):
        return False
    return all(not _is_range(i) for i in idxs[d + 1:])


def _is_part_ref_value(e: Optional[CppExpression]) -> bool:
    """True when the LOWERED form of *e* is the ``f2c::part_ref`` VIEW.

    The array-ness of a whole-array part reference lives in its lowered
    form, not in the typed HIR: ``x%c%re`` over a ``complex`` array is a part
    reference like ``x%c%a`` over a derived type, but only the latter's
    component is a member of a struct, so only it is flagged by
    ``ExprTypeResolutionPass`` (``part_ref_of_array``).  The emitted view is
    the ONE form both reach, and it is the same authority the ac-value
    handling of a constructor already reads (see
    ``_lowered_is_array_ac_value``).
    """
    return isinstance(e, CppFunctionCall) and e.name == _rn("part_ref")


def _pointer_section_contiguity(operand: Any, section: Any,
                                ctx: LowerContext) -> Optional[CppExpression]:
    """``IS_CONTIGUOUS`` of a rank-1 SECTION of a POINTER/ALLOCATABLE array.

    F2018 16.9.96 asks whether the array's elements are contiguous, and for a
    SECTION the answer is its STRIDE.  The section designator has no C++
    object to ask: ``ptr_array::operator()`` materializes a rank-1 section
    into an owning ``arr`` (F2018 15.5.5.2's copy-in), and a materialized copy
    is dense by construction — the fact being asked about is destroyed exactly
    where the inquiry would read it.  The rank-N form keeps a lazy handle
    (``arrs_section``) that states its own steps; the rank-1 form did not, so
    this lowering used to REFUSE the program.

    The two facts the answer consists of are both at hand: the section's step
    (``p(::s)``) and the association's own element stride (``p => a(1:9:2)``,
    which ``ptr_array`` already records and states through ``contiguous()``).
    ``ptr_array::section_contiguous`` owns that rule, so this is a call, not a
    second copy of it.

    ``None`` when the operand is not such a section, so the caller keeps the
    ordinary path.
    """
    from src.cpp_ir.expressions import CppSubstringRef as _CSRef
    if not isinstance(section, _CSRef) or not section.numeric_slice:
        return None
    ea = operand.expr if hasattr(operand, 'expr') else operand
    name = (getattr(ea, 'name', '') or '').lower()
    sym = ctx.global_symbols.get(name) if name else None
    if sym is None:
        return None
    from src.cpp_ir.cpp_types import is_ptr_array_descriptor_type
    if not is_ptr_array_descriptor_type(getattr(sym, 'cpp_type', None)):
        return None
    step = section.step or CppLiteral(value="1", lit_type="INTEGER")
    # The POINTER OBJECT, never the section expression: ``operator()`` would
    # materialize the section (the very copy whose density makes the inquiry
    # unanswerable), while the association's own stride lives on the pointer.
    # Only the STEP is the section's contribution, and it is this call's
    # argument; the bounds do not enter the answer.
    return CppMethodCall(
        target=CppVariableRef(name=section.name,
                              module_name=section.module_name),
        method="section_contiguous", args=[step])


def _refuse_contiguity_of_a_pointer_section(operand: Any,
                                            ctx: LowerContext) -> None:
    """Refuse ``IS_CONTIGUOUS(section)`` over a POINTER/ALLOCATABLE array.

    A section of an ``f2c::ptr_array`` is MATERIALIZED at the section
    boundary (``ptr_array::operator()`` returns an owning ``arr``: a
    unit-step section of a unit-stride association is a non-owning view, but
    a STEPPED one is a copy), so by the time the runtime sees the operand
    the strides — which ARE the answer (F2018 16.9.96) — are gone.  The
    rank-N section form keeps a lazy handle and is answered there; the rank-1
    form does not yet.

    Raising keeps the failure LOUD: answering ``true`` for ``a(::2)`` would
    be a wrong value that compiles and runs (measured against gfortran in
    tests/e2e_single/gap_dg_is_contiguous_1.f90, whose golden answer is
    false).  The fix is a rank-1 pointer-section handle that carries its own
    step, like the rank-N ``arrs_section`` already does — not a guess here.
    """
    ea = operand.expr if hasattr(operand, 'expr') else operand
    name = (getattr(ea, 'name', '') or '').lower()
    sym = ctx.global_symbols.get(name) if name else None
    if sym is None:
        return
    from src.cpp_ir.cpp_types import is_ptr_array_descriptor_type
    if not is_ptr_array_descriptor_type(getattr(sym, 'cpp_type', None)):
        return
    from src.pipeline_utils import PipelineError
    raise PipelineError(
        "IS_CONTIGUOUS of a section of a POINTER/ALLOCATABLE array: the "
        f"section of '{name}' is materialized at the section boundary, so "
        "its strides do not reach the runtime and the answer cannot be "
        "stated (a materialized copy is dense by construction)")


def _section_value_expr(arg_expr: CppExpression) -> CppExpression:
    """A SECTION actual as an array VALUE the materializer can adopt.

    ``f2c::arr`` is the temporary an array value is associated through, and a
    brace section lowers to the lazy section node, which no ``arr``
    constructor accepts.  The runtime's materialization hooks turn it into one
    — rank-preserving (``to_arr_ranked``) when every subscript is a triplet,
    so the temporary has the SECTION's rank the descriptor must state; a
    rank-reducing section keeps the flat hook.

    A WHOLE-ARRAY PART REFERENCE (``a%c`` over an array of derived type) is a
    section of its base too (F2018 9.7.2 / 10.1.6: it denotes an array with
    the BASE's rank and shape), and the runtime's ``f2c::part_ref`` view is
    what lowers it.  Its flat ``to_arr()`` loses that rank, so the ranked
    hook is the one a descriptor can be built over.
    """
    if _is_part_ref_value(arg_expr):
        return CppMethodCall(target=arg_expr, method="to_arr_ranked", args=[])
    if isinstance(arg_expr, CppSubstringRef) and arg_expr.numeric_slice \
            and not arg_expr.whole_array:
        # A rank-1 numeric section (the ``HirSubstringRef`` spelling) lowers
        # to the runtime's section handle; ``to_arr()`` is its one
        # materialization hook.  A whole-array read is already the array.
        return CppMethodCall(target=arg_expr, method="to_arr", args=[])
    if isinstance(arg_expr, CppSliceRef) and not arg_expr.raw_array:
        # The hook is decided by the SECTION'S OWN RANK, which is the number
        # of RANGE subscripts — a scalar subscript drops its dimension
        # (F2018 9.5.3.2).  "Every subscript is a triplet" is a different
        # test, and it is FALSE for exactly the sections that most need the
        # ranked hook: ``u(:,:,m)`` keeps rank two out of a rank-three parent,
        # and the flat hook returned a rank-one ``arr`` that could not
        # initialize the rank-two temporary the descriptor is built over
        # (measured: gap_dg_pr65450's ``foo(u(:,:,m))``).  The rank is passed
        # EXPLICITLY because ``to_arr_ranked``'s default ``SR`` is the
        # PARENT's rank, which is the section's only when no subscript is a
        # scalar.  A rank-one section keeps the flat hook: the two walks agree
        # there, and a rank-two section cannot initialize a rank-one ``arr``
        # (gap_dg_PR95196, gap_dg_assumed_rank_25).
        _kept = sum(1 for r in arg_expr.slices if r.kind == "range")
        if not arg_expr.descriptor_slice and _kept > 1:
            return CppMethodCall(target=arg_expr, method="to_arr_ranked",
                                 template_args=[str(_kept)], args=[])
        return CppMethodCall(target=arg_expr, method="to_arr", args=[])
    return arg_expr


def _parenthesized_actual_abi(abi: str, ea: Any) -> str:
    """The ABI class a parenthesized actual crosses by.

    The classifier's class describes the ACTUAL's own object (a POINTER
    variable is a ``descriptor``; a variable is a ``scalar``; a whole array
    is an ``array``), but ``f2c::value_of`` has already collapsed a
    parenthesized actual to its VALUE (F2018 9.4.2), and a value has no
    descriptor to hand over.  Only the ``descriptor`` class is therefore
    replaced — by the ``scalar`` slot its value uses.  Every other class
    already describes the value: an array stays an array, a CHARACTER keeps
    its hidden length.
    """
    if getattr(ea, 'parenthesized', False) and abi == "descriptor":
        return "scalar"
    return abi


def _paren_temp_type(ea: Any, arg_expr: CppExpression,
                     ctx: "LowerContext") -> CppType:
    """The declared type of the temporary that carries a parenthesized actual.

    ``auto`` was the historical spelling, and it forced the temporary to be a
    DECLARATION WITH AN INITIALIZER.  That is what a forward ``GO TO`` cannot
    jump over ("jump to label crosses initialization of ..."), so a Fortran
    subroutine that jumped past the statement carrying such a call could not
    be compiled at all (measured: NASTRAN-95's mis/alg04.f and mis/alg08.f,
    which stopped the corpus build at BUILD).

    State the temporary's real type instead: the actual's own resolved type
    when it has one, else the lowered expression's.  A declaration with a
    DEDUCED-but-written type is still initialized here, so this alone would
    not lift the restriction — the prelude pairs it with a plain assignment
    (see ``_char_ret_prelude``), and a type that can be written without an
    initializer is what makes that possible.
    """
    for cand in (getattr(ea, 'cpp_type', None),
                 getattr(arg_expr, 'cpp_type', None)):
        if cand is not None and not (
                isinstance(cand, CppFundamentalType)
                and getattr(cand, 'name', '') == 'auto'):
            return cand
    # No stated type: keep the deduced spelling.  The prelude then has to
    # keep the initializer with it (a bare ``auto x;`` is ill-formed), which
    # is the pre-existing behaviour for this residue.
    return CppFundamentalType("auto", 0)


def _parenthesized_actual_value(ea: Any, arg_expr: CppExpression,
                                ctx: "LowerContext") -> CppExpression:
    """The VALUE of a parenthesized actual argument.

    ``(x)`` in an argument list is an EXPRESSION, not the designator it
    encloses (F2018 9.4.2): it has a value but no variable identity, so the
    dummy must not alias the enclosed variable and a definition of the dummy
    cannot reach it (15.5.2.4 — the actual is not definable).  The parser
    records the parentheses (``HirExpr.parenthesized``, the only layer that
    sees them); this is the call-site consumer that turns them into the value
    they denote.  Without it ``call tryme((i), i)`` handed the callee the
    SAME storage twice, so its write through the second dummy was read back
    through the first (measured: gap_dg_parens_3, j == 999 where gfortran
    answers 3).

    A SECTION already lowers to an independent value (``to_arr*``), so it is
    used as it stands; every other designator is copied through the runtime's
    ``value_of``, which is also where a POINTER actual's value is stated (its
    target's value, not the descriptor).
    """
    if _is_array_section_actual(ea, ctx) or _is_part_ref_value(arg_expr):
        return _section_value_expr(arg_expr)
    return CppFunctionCall(name=_rn("VALUE_OF"), args=[arg_expr],
                           is_intrinsic=True)


def _render_lowered_bound_actual(e: Optional[CppExpression]) -> Optional[str]:
    """Name of the ALREADY-LOWERED actual, when it is one.

    Only a NAME is accepted.  The ABI wrappers a call actual is passed
    through (``f2c_arg(...)``, ``&desc``, ``arr.data()``) are peeled first:
    the extent splices the result into ``f2c::size<...>(...)`` /
    ``f2c::len<...>(...)``, and those take the ARRAY OBJECT, never the
    address/data pointer the call itself forwards.

    A non-name expression is DECLINED (``None``) rather than re-rendered: an
    inline expression may itself be a call, and the extent would evaluate it
    a second time.  The names this accepts are the temporaries the call site
    registers for container-valued actuals, which are materialized once by
    the enclosing body (``_char_ret_prelude``).
    """
    from src.cpp_ir.expressions import (
        CppAddrOf as _Addr, CppDataRef as _Data, CppF2CArg as _Arg,
        CppVariableRef as _Var)
    while isinstance(e, (_Arg, _Addr, _Data)):
        if e.inner is None:
            return None
        e = e.inner
    return e.name if isinstance(e, _Var) else None


def _is_effect_free(ea: Any, ctx: LowerContext,
                    callee: str = "") -> bool:
    """True when re-emitting *ea* at the call site evaluates no USER call.

    A result extent may be written over the callee's dummies
    (``dimension r(size(v))``), and answering that extent needs the ACTUAL
    this call binds to each dummy — an expression the argument list has
    already lowered once.  Re-emitting it is free exactly when it holds no
    user call: an intrinsic (``SIZE``, ``MAX``), arithmetic and references
    read values and combine them.  ``_hir_is_repeatable`` asks a NARROWER
    question — it also refuses every intrinsic outside the CHARACTER family,
    because re-emitting one could re-run the user calls its operands hold;
    ``_is_pure_inquiry`` covers the inquiry family alone.  A bound built from
    a local array's own extent (``1 * MAX(7-1+1, 0)``) is neither, yet
    evaluating it has no effect at all.

    Every NAME must still resolve at this call site: the symbol table is
    name-keyed, so a name the CALLEE declares for itself resolves here too
    and must not be emitted (the same rule, and the same refusal, as
    ``_names_visible_in_caller``).
    """
    from src.hir.nodes import (HirFunctionCall as _F, HirCallArg as _CA,
                               HirVariable as _V, HirLiteral as _L,
                               HirBinaryOp as _B, HirUnaryOp as _U,
                               HirArrayRef as _AR, HirMemberAccess as _MA,
                               HirArrayConstructor as _AC,
                               HirImpliedDo as _ID)
    if isinstance(ea, (_V, _L)):
        return _names_visible_in_caller(ea, ctx, callee)
    if isinstance(ea, (_B, _U)):
        parts = ((ea.left, ea.right) if isinstance(ea, _B) else (ea.operand,))
        return all(_is_effect_free(x, ctx, callee) for x in parts)
    if isinstance(ea, (_AR, _MA)):
        base = getattr(ea, 'target', None)
        if base is None:
            base = _V(name=getattr(ea, 'name', '') or '')
        subs = [i for i in (getattr(ea, 'indices', None) or [])
                if not isinstance(i, (list, tuple))]
        return (_is_effect_free(base, ctx, callee)
                and all(_is_effect_free(i, ctx, callee) for i in subs))
    if isinstance(ea, _AC):
        return all(_is_effect_free(x, ctx, callee)
                   for x in (ea.elements or []) if x is not None)
    if isinstance(ea, _ID):
        return (all(_is_effect_free(x, ctx, callee)
                    for x in (ea.body or []) if x is not None)
                and all(_is_effect_free(b, ctx, callee)
                        for b in (ea.start, ea.end, ea.step)
                        if b is not None))
    if isinstance(ea, _F):
        if not getattr(ea, 'is_intrinsic', False):
            return False              # a USER call may have any effect
        return all(_is_effect_free(a.expr if isinstance(a, _CA) else a,
                                   ctx, callee)
                   for a in (ea.args or [])
                   if (a.expr if isinstance(a, _CA) else a) is not None)
    return False


def _render_bound_actual(ea: Any, ctx: LowerContext,
                         callee_result_name: str = "") -> Optional[str]:
    """Render the actual bound to a callee dummy as a C++ expression string.

    A NAME is read from the symbol table and a LITERAL from its own value —
    neither is lowered at all.  Any other form is rendered only when the call
    argument list may already have emitted it without harm
    (``_hir_is_repeatable``): this resolver runs AFTER that list was lowered,
    so lowering an actual here emits it a SECOND time — an array-valued call
    among them would run the callee twice (measured).  ``_hir_is_repeatable``
    is the existing authority for "a second lowering costs nothing" (names,
    literals, arithmetic over them, array constructors of those, and the
    CHARACTER results the call-site memo already materializes once); every
    other form stays ``None``, which leaves the caller's explicit E030
    refusal in place (``_array_result_static_shape_check``) instead of a
    silently duplicated side effect.

    A rendered non-literal actual is what lets the extent of an array-valued
    result be a RUN-TIME expression: ``function same(xx) result(yy);
    character :: yy(size(xx))`` called as ``same(["b"])`` sizes the caller's
    buffer from ``f2c::size<...>(<the bound constructor>)``.
    """
    from src.hir.nodes import HirVariable as _HirVar, HirFunctionCall as _HFC
    if isinstance(ea, _HirVar):
        name = ea.name.lower()
        # A file-local name that happens to BE the callee's result variable is
        # not bound to the caller's same-named local: the two are different
        # objects in different scopes, and rendering the local would size the
        # buffer from the wrong array.  A RESULT name inside the callee's
        # specification expression is answered by the callee's own result
        # width instead (the CHARACTER length specifier — the authority for
        # ``dimension r(len(r)+1)``; ``_result_var_bound_actual``).
        if callee_result_name and name == callee_result_name.lower():
            return None
        sym = ctx.global_symbols.get(name)
        return sym.cpp_name if (sym is not None and sym.cpp_name) \
            else name
    # ``_is_pure_inquiry`` is the second half of the same question, and the
    # length path already consults both (see the actual-binding arm of
    # ``_rewrite_len_spec``): an INQUIRY over references computes a property
    # of its operand and has no effect, so re-emitting one costs a register
    # read.  Without it an extent written ``size(ugly(size(ia_ik1)))`` — the
    # shape of an interface-declared result, asked through the very dummy it
    # is bound to — was refused as "not repeatable" because SIZE is outside
    # the CHARACTER family ``_hir_is_repeatable`` admits, and the caller kept
    # its E030 refusal (measured: gap_dg_mapping_1).
    if _hir_is_repeatable(ea, ctx) or _is_pure_inquiry(ea, ctx) \
            or _is_effect_free(ea, ctx, callee_result_name):
        return _render_for_lvalue(lower_expr(ea, ctx))
    return None


def _render_for_lvalue(e: Optional[CppExpression]) -> Optional[str]:
    """Render a lowered expression as a C++ rvalue suitable for ``&``-taking."""
    if e is None:
        return None
    txt = e.render().strip()
    return txt or None


def _array_ret_result_shape(name: str, raw_args: list, ctx: LowerContext,
                            lowered_args: Optional[list] = None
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
    if _elem is None and dims:
        # The DEFINING side's rendering is absent (an interface body's
        # result has no ``CppStructDef``-backed shape entry: ``array_result_
        # shapes`` is filled from a unit's own symbol table, and an interface
        # body is not a unit).  The ELEMENT type is still stated by the
        # result declaration, and ``array_result_shapes`` is not the only
        # place that knows it — the same ``type_mapping`` authority that
        # renders a declaration's element answers here, so the shape built
        # below is the one a declared callee's array result would give
        # (measured: gap_dg_mapping_1's ``complex(dp) :: ugly(3*n+2)``, which
        # otherwise kept the scalar function-pointer signature and wrote its
        # array through the caller's first actual).
        _elem = _iface_result_element_type(name, ctx)
    if dims and _elem is not None:
        from src.hir.dim_expr import array_layout as _array_layout
        # WHO the extents are written against.  A declared callee states its
        # dummies in ``callee_signatures``; a procedure declared only by an
        # INTERFACE BODY has no signature at all — the body IS its
        # declaration (F2018 15.4.3), so the interface's own dummy list is
        # the authority.  Reading only the signature left ``n`` unrendered
        # and the extent came out as the CALLEE's identifier, which is
        # undeclared in the caller (measured: gap_dg_mapping_1's
        # ``complex(dp) :: ugly(3*n+2)``, "'n' was not declared in this
        # scope").
        _sig_params = (_sig_of(ctx, name) or {}).get("params", [])
        if not _sig_params:
            _isig = ((getattr(ctx, 'iface_param_types', None) or {})
                     .get(name))
            if _isig:
                _sig_params = _iface_shape_params(_isig)
        _resolver = _callee_dummy_binding(
            _sig_params,
            raw_args, ctx, lowered_args,
            callee_result_name=((_sig_of(ctx, name) or {})
                                .get('result_name') or ''))
        _ext, _lbs, _asum, _ashp = _array_layout(
            dims, ctx.global_symbols, name_resolver=_resolver,
            call_resolver=_result_var_inquiry_resolver(name, raw_args, ctx))
        # ``declined`` holds only dummies the EXTENT actually asked about (a
        # name is recorded when ``resolve`` is called with it) and that the
        # resolver could not render — for those ``array_layout`` fell back to
        # the scope, which has no such name, leaving the CALLEE's identifier
        # in the extent.  The shape is then not caller-renderable, so the
        # caller keeps its E030 refusal rather than emitting it.
        if (_ext and not _asum and not _ashp
                and not _resolver.declined  # type: ignore[attr-defined]
                and all(str(e).strip() for e in _ext)):
            # Re-rendering the EXTENTS for the caller says nothing about how
            # the object crosses the ABI: that is the defining side's
            # declaration, and ``owning_descriptor`` is its statement of it.
            _owning = (shape.owning_descriptor
                       if isinstance(shape, _ArrT) else False)
            return _ArrT(element_type=_elem, extents=_ext,
                         lower_bounds=_lbs,
                         owning_descriptor=_owning), True
    return (shape if isinstance(shape, _ArrT) else None), False


def _iface_shape_params(entries: Any) -> list:
    """Interface dummy entries as the ``HirParam``-shaped objects a resolver reads.

    ``hir.iface_dummies.interface_param_types`` publishes
    ``[(dummy, type text, rank, optional, dims)]`` — the interface body's own
    declaration of each dummy (F2018 15.4.3.2).  ``_callee_dummy_binding``
    reads ``.name`` / ``.cpp_type`` off what it is handed, which is what a
    declared callee's ``HirParam`` offers, so the interface entries are
    wrapped into the same shape here: the ONE adapter, used by the extents'
    resolver rather than a second binding rule.
    """
    from src.cpp_ir.cpp_types import CppArrayType, CppFundamentalType as _F
    from src.type_mapping import (FortranType, fortran_to_cpp_type,
                                  TypeMappingFlags)
    out = []
    for ent in entries or []:
        name = str(ent[0] or '').lower()
        text = str(ent[1] or '')
        rank = int(ent[2]) if len(ent) > 2 and ent[2] else 0
        t: Any = _F("void", 0)
        try:
            t = fortran_to_cpp_type(FortranType.from_decl(text, 0, 0),
                                    TypeMappingFlags()) or t
        except Exception:
            t = _F("void", 0)
        if rank:
            t = CppArrayType(element_type=t, extents=[""] * rank,
                             is_assumed_shape=True)
        _p = type("_IfaceShapeParam", (), {})()
        _p.name = name
        _p.cpp_type = t
        out.append(_p)
    return out


def _iface_result_element_type(name: str, ctx: LowerContext) -> Optional[Any]:
    """The element type an ARRAY result's declaration states, when no shape is recorded.

    ``array_result_shapes`` is the DEFINING side's ``CppArrayType``, built by
    ``ArrayResultPass`` from a unit's symbol table.  A procedure declared only
    by an INTERFACE BODY has no unit, so there is no symbol to read a shape
    from — but F2018 15.4.3.2 makes the body the procedure's declaration, and
    the result entity's declared TYPE is the same statement of the element.
    It is mapped through the one declaration→C++ mapping every other
    declared dummy takes, with THIS BUILD's flags, so the element width is the
    one the rest of the translation unit uses (``-r8``).
    """
    _text = ((getattr(ctx, 'iface_return_types', None) or {})
             .get((name or '').lower()))
    if not _text:
        return None
    try:
        from src.type_mapping import (FortranType, fortran_to_cpp_type,
                                      TypeMappingFlags)
        return fortran_to_cpp_type(
            FortranType.from_decl(_text, 0, 0),
            TypeMappingFlags(int_width=ctx.int_width,
                             real_width=ctx.real_width,
                             compiler=getattr(ctx, 'fortran_compiler',
                                              'gfortran')))
    except Exception:
        return None


def _result_var_inquiry_resolver(name: str, raw_args: list,
                                 ctx: LowerContext
                                 ) -> Callable[[Any], Optional[str]]:
    """Render an inquiry about the FUNCION'S OWN result variable, if any.

    A result extent may name the result itself — ``character(f(x)) function
    test2(x) result(r); dimension r(len(r)+1)``.  The extent is evaluated in
    the CALLER's scope, where ``r`` does not exist; what it denotes is the
    CALLEE's result CHARACTER LENGTH, i.e. the length specifier on the result
    declaration (``character(f(x))``).  That specifier is written in the
    callee's scope over its dummies, so it is rendered for the caller exactly
    like any other result-width question: ``_rewrite_len_spec`` substitutes
    the actual each dummy is bound to (``x`` → ``10``), and the caller's one
    expression authority lowers the result (``f_(10)``).

    Returns a resolver for ``dim_bound_to_str``; a call it does not answer
    (any other inquiry) returns ``None`` and keeps the ordinary intrinsic
    rendering.
    """
    from src.hir.nodes import (HirFunctionCall as _HFC, HirCallArg as _HCA,
                               HirVariable as _HV)
    result_name = ((_sig_of(ctx, name) or {}).get('result_name')
                   or '').lower()
    if not result_name:
        return lambda _c: None

    _params = (_sig_of(ctx, name) or {}).get("params", [])

    def _dummy_index(nm: str) -> Optional[int]:
        for i, hp in enumerate(_params):
            if (getattr(hp, 'name', '') or '').lower() == nm:
                return i if i < len(raw_args) else None
        return None

    def resolve(call: Any) -> Optional[str]:
        if not isinstance(call, _HFC) or len(call.args) != 1:
            return None
        _which = (call.name or '').upper()
        if _which not in ("LEN", "SIZE"):
            return None
        _a0 = call.args[0]
        inner = _a0.expr if isinstance(_a0, _HCA) else _a0
        if not isinstance(inner, _HV):
            return None
        nm = (inner.name or '').lower()
        if _which == "LEN":
            if nm != result_name:
                return None
            written = _result_len_for_caller(name, raw_args, ctx)
            return _render_for_lvalue(written)
        # SIZE(<dummy>): the dummy's extent is the ACTUAL's.  An actual that
        # is not an array is associated with the array dummy by SCALAR
        # EXPANSION (F2018 15.5.2.4) — the dummy is a one-element array —
        # which is how ``nfunc("_"//bar(j)//"x")`` sizes its result.  Read
        # off the actual's own resolved type, the same authority every other
        # argument-shape decision uses.
        i = _dummy_index(nm)
        if i is None:
            return None
        _actual = getattr(raw_args[i], 'expr', raw_args[i])
        if isinstance(getattr(_actual, 'cpp_type', None), _CAT):
            return None
        # An ARRAY-VALUED actual — an elemental expansion (F2018 10.1.5) or
        # a concatenation with an array operand — IS an array even though
        # the resolver types the node by its scalar element.  Its extent is
        # the array's, read from the same facts ``_elemental_loop_size_expr``
        # uses (the symbol's dims, or an array-valued call's declared result
        # shape); only a genuinely scalar actual expands to one element.
        _arr_extent = _array_value_size_text(_actual, ctx)
        if _arr_extent is not None:
            return _arr_extent
        return "1"

    return resolve




def _array_value_size_text(ea: Any, ctx: LowerContext) -> Optional[str]:
    """The element count of an ARRAY VALUE, as a C++ expression string.

    Structural: an array operand's own extent answers the whole expression's
    (F2018 10.1.5 conformability), read from the symbol's declared dims or an
    array-valued call's declared result shape — never by evaluating the
    expression, which may contain calls.
    """
    from src.hir.nodes import (HirVariable as _HV, HirFunctionCall as _HFC,
                               HirBinaryOp as _HBO, HirArrayConstructor as _HAC,
                               HirImpliedDo as _HID)
    if isinstance(ea, _HBO) and ea.op == "//":
        for _side in (ea.left, ea.right):
            _r = _array_value_size_text(_side, ctx)
            if _r is not None:
                return _r
        return None
    if isinstance(ea, _HAC):
        return str(len(ea.elements or [])) or None
    if isinstance(ea, _HV) and ea.name:
        _sym = ctx.global_symbols.get(ea.name.lower())
        _dims = getattr(_sym, 'dimensions', None)
        if _sym is not None and getattr(_sym, 'is_array', False) and _dims:
            _d = _dims[0]
            if isinstance(_d.upper, int) and isinstance(_d.lower, int):
                return str(_d.upper - _d.lower + 1)
            if isinstance(_d.upper, int):
                return str(_d.upper)
        return None
    if isinstance(ea, _HFC) and not ea.is_intrinsic:
        _nm = resolve_rename((ea.name or "").lower(), ctx)
        _shape = (ctx.array_result_shapes or {}).get(_nm)
        _ext = getattr(_shape, 'extents', None)
        if _ext:
            return str(_ext[0])
    return None


def _result_len_for_caller(name: str, raw_args: list,
                           ctx: LowerContext) -> Optional[CppExpression]:
    """The call's result CHARACTER width, as a CALLER-scope expression.

    The same rendering ``_char_ret_result_len_arg`` performs for a
    CHARACTER-valued call's own hidden length slot, but keyed on the result
    DECLARATION rather than on the scalar-ABI set: an array-valued result's
    element width is published the same way (``CharLenPass``), and this is
    the only place that has to ask for it.
    """
    spec = (ctx.char_return_len_specs or {}).get(name)
    if spec is None:
        return None
    # Same rule as ``_char_ret_result_len_arg``: a dummy's declared length
    # outranks the actual's (F2018 8.5.8).
    spec = _expand_callee_dummy_lens(spec, name, ctx) or spec
    callee_params = (_sig_of(ctx, name) or {}).get("params", [])

    def _bound_actual(dummy: str) -> Optional[Any]:
        for i, hp in enumerate(callee_params):
            if (getattr(hp, 'name', '') or '').lower() != dummy:
                continue
            if i >= len(raw_args):
                return _UNBOUND_DUMMY
            return getattr(raw_args[i], 'expr', raw_args[i])
        return _host_visible_callee_name(name, dummy, ctx)

    rewritten = _rewrite_len_spec(spec, _bound_actual, ctx,
                                  allow_user_calls=True, callee=name)
    if rewritten is None:
        return None
    return lower_expr(rewritten, ctx)


def _lower_array_ret_call(name: str, args_with_len: list, raw_args: list,
                          ret_target_name: Optional[str],
                          ctx: LowerContext,
                          ret_target_ref: Optional[CppExpression] = None
                          ) -> Optional[CppExpression]:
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
    shape, _caller_rendered = _array_ret_result_shape(
        name, raw_args, ctx, args_with_len)
    if not isinstance(shape, _ArrT):
        # ArrayResultPass populates array_result_functions and
        # array_result_shapes from the SAME scan, so a name in the former
        # must have a CppArrayType in the latter.  A missing shape means the
        # pass regressed — fail loudly rather than emit a scalar-ABI call
        # that SIGSEGVs against the native array-function ABI.
        raise ValueError(
            f"array-valued function '{name}' has no CppArrayType in "
            f"ctx.array_result_shapes (ArrayResultPass must produce it)")
    if ret_target_name and _target_needs_reallocation(ret_target_name, ctx):
        # An ALLOCATABLE target with no allocated shape cannot BE the result
        # object: the descriptor handed over would carry the shape it does
        # not have (zero extents in every dimension), and the callee would
        # write through a null base.  Fortran makes this intrinsic
        # assignment, whose first act is to allocate the target to the
        # expression's shape (F2018 10.2.1.3) — which the temporary arm gets
        # for free, because the assignment that copies the temporary into the
        # target is that very operation.
        ret_target_name = None
        ret_target_ref = None
    if ret_target_name and shape.owning_descriptor:
        # An ALLOCATABLE result is the callee's OWN allocation: it allocates
        # the result object it was handed (F2018 9.7.1.2 — the function's
        # result variable is unallocated on entry) and an ALLOCATE of an
        # object that is already allocated is an error condition.  A caller
        # buffer with storage therefore cannot be that object, whatever its
        # shape; the temporary arm builds an UNALLOCATED descriptor, which
        # is what the callee expects, and the enclosing assignment copies it
        # out afterwards.
        ret_target_name = None
        ret_target_ref = None
    if ret_target_name and ret_target_may_alias_callee(
            ret_target_name, name, raw_args, ctx):
        # The target can designate storage the CALLEE also reads, so the
        # result must be a distinct object (F2018 15.5.2.4).  Declining the
        # target falls through to the temporary arm, whose buffer the
        # enclosing assignment copies from — Fortran's own evaluation order.
        ret_target_name = None
        ret_target_ref = None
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
            # The TARGET's own rendered reference: a module array is
            # ``F2C_ABI_MODULE(mod, name)`` and a bare name would name an
            # object nothing declares (measured: gap_dg_aliasing_array_result_1).
            _tref = (ret_target_ref if ret_target_ref is not None
                     else CppVariableRef(name=ret_target_name))
            data_expr = CppDataRef(inner=_tref)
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
        if shape.lower_bounds else [],
        # An ALLOCATABLE result crosses the ABI as its own DESCRIPTOR — the
        # object the callee allocates INTO (see the branch above that
        # declines the target for it).  So the temporary IS that descriptor,
        # in the same unallocated state a body-local one starts in, and its
        # address is the hidden argument.
        owning_descriptor=shape.owning_descriptor)
    from src.type_mapping import arr_type_name as _atn
    from src.abi.types import type_to_string as _emit_type
    _elem = _emit_type(shape.element_type)
    _rank = len(shape.extents)
    _dims = ', '.join(str(e) for e in shape.extents)
    _lbs = shape.lower_bounds or ["1"] * _rank
    _lb_str = ', '.join(str(e) for e in _lbs)
    temp_init = CppLiteral(
        value="{}" if shape.owning_descriptor else
              f"{_atn(_elem, _rank)}("
              f"std::array<int, {_rank}>{{{_dims}}}, "
              f"std::array<int, {_rank}>{{{_lb_str}}})")
    # ── A runtime-width CHARACTER element needs its WIDTH set ──
    # ``fstring_dyn`` elements come out of the owning constructor with zero
    # width: that constructor sizes the ELEMENT COUNT only.  The width every
    # element of a Fortran CHARACTER array shares is the callee's result
    # length specifier, rendered against this call's own actuals — the same
    # expression the scalar hidden-buffer ABI passes as its length slot
    # (``_result_len_for_caller``).  Without it ``LEN(test2(10))`` answered 0
    # and every element comparison read an empty string.
    _pre_stmts: List[CppStatement] = []
    if _runtime_width_char(shape.element_type):
        _width = _result_len_for_caller(name, raw_args, ctx)
        if _width is None:
            raise ValueError(
                f"array-valued function '{name}' has a run-time CHARACTER "
                f"result width but CharLenPass published no length "
                f"specifier (ctx.char_return_len_specs)")
        from src.cpp_ir.nodes import CppExprStmt as _CppExprStmt
        _pre_stmts.append(_CppExprStmt(expr_obj=CppMethodCall(
            target=CppVariableRef(name=temp_name), method="resize_each",
            args=[_width])))
    if shape.owning_descriptor:
        # The DESCRIPTOR OBJECT itself is the hidden argument — the same
        # by-address form an allocatable dummy crosses the ABI by, and the
        # only one through which the callee's ALLOCATE can reach the
        # caller's object.  A ``result_slot`` wrapper would hand over a
        # COPY of the descriptor's fields, so the callee would allocate
        # storage the caller never sees (measured: gap_dg_proc_decl_15 —
        # ``f()``'s own ALLOCATE landed in a throw-away descriptor and the
        # caller read a null buffer).
        args_with_len[0:0] = [CppAddrOf(inner=CppVariableRef(name=temp_name))]
    else:
        data_expr = CppDataRef(inner=CppVariableRef(name=temp_name))
        args_with_len[0:0] = [_array_result_slot_expr(data_expr, shape, shape)]
    mod_name = module_proc_owner(name, ctx)
    ctx.pending_char_ret.append(
        (temp_name, temp_type,
         CppF2CAbiCall(name=name, args=args_with_len, mod_name=mod_name,
                       symbol=call_symbol_override(name, ctx)),
         temp_init, _pre_stmts))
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
        # A dummy whose declaration records no C VALUE type (a `TYPE(t)` of a
        # derived type, `type(*), dimension(..)`) is erased to `void`, so the
        # non-VALUE rule below spells the parameter `void*`.  It must NOT be
        # `void*` here: that is already a POINTER, and the rule's trailing
        # `*` then made `void**` — "address of a pointer object" — while the
        # argument emitted is the OBJECT's address (`&buf`, a
        # `fortran_array<T,N>*`), so the two disagreed and the cast did not
        # compile (measured: gap_dg_ISO_Fortran_binding_14's assumed-rank
        # `type(*), dimension(..) :: buf`, and gap_dg_bind_c_dts_5's
        # `TYPE(info_t) :: link_info`).  `type(c_ptr)` keeps its recorded
        # `void*` VALUE type and still crosses as `void**`, which is the
        # address of the pointer object (F2018 18.3.1).
        c_val_type = p[1] if p else "void"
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
                     node: Optional[Any] = None,
                     module_owner: str = "",
                     ret_target_ref: Optional[CppExpression] = None,
                     declaring_module: str = ""
                     ) -> CppExpression:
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
        declaring_module: The module owning the DECLARING structure of the
              binding this reference reaches, for a type-bound call.  Its
              target is a module procedure of that module (F2018 C774), which
              ``module_proc_owner`` consults before any name-keyed table.
    """
    # ── BIND(C) interface procedure → bare C symbol ──
    # ``bind_c_symbol`` is the single authority for this ABI decision (an
    # interposed INTERFACE-declared procedure, not a generic — see there).
    c_name = bind_c_symbol(name, ctx)
    if c_name is not None:
        # A BIND(C) procedure DEFINED and converted in this build emits the
        # C signature itself, so an ordinary call binds to the bare C name.
        # The cast form below exists for an INTERFACE-declared procedure,
        # whose C prototype is the only thing known about it.
        if name in (ctx.bind_c_interface_params or {}):
            return _lower_bind_c_call(c_name, name, raw_args, ctx)

    # Look up callee signature from pre-computed data (CalleeSignaturePass)
    callee_info = (_sig_of(ctx, name) or {})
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
    # ALWAYS pad — including an UNKNOWN callee, whose forward declaration is
    # the all-``void*`` fallback sized to the largest call the unit makes
    # (``forward_decls._count_call_args``).  A shorter call to the same name
    # then had too few arguments for that declaration and the unit did not
    # compile at all (gap_dg_reduce_4: ``reduce(mat, add)`` after
    # ``reduce(mat, add, 1)`` — "too few arguments to function
    # 'reduce_(void*, void*, void*)'").  ``_pad_call_args`` already owns the
    # unknown-callee rule (plain nullptr appends); the ``if callee_info``
    # guard here was the only thing keeping it from running.
    from src.lowering.call_hir import _pad_call_args
    args_with_len = _pad_call_args(
        args_with_len, n_visible, name, ctx,
        (callee_info or {}).get("params", []))

    # ── Statement function call ──
    if is_stmt_func:
        return CppFunctionCall(name=_safe_ident(name), args=args_with_len)

    # ── Subroutine ENTRY (returns void) → wrap in comma expression ──
    if _is_subroutine_entry(name, ctx):
        return _lower_entry_call(name, args_with_len, ctx)

    # ── Function pointer parameter ──
    if _is_unit_param(name, ctx):
        return _lower_func_ptr_call(name, args_with_len, ctx, raw_args)

    # ── CRAY POINTEE OF A PROCEDURE (``pointer (fnptr, fnpte)``) ──
    # ``fnpte`` names no procedure of its own: it denotes whatever the Cray
    # pointer ``fnptr`` currently designates, and the pointer holds a code
    # ADDRESS (``fnptr = loc(fn)``).  A call is therefore an indirect call
    # through that address — the same shape every procedure pointer uses.
    # Falling through named ``F2C_ABI_PROC(fnpte)``, a symbol nothing defines,
    # and lowering it as a value produced ``fnpte(7)`` on an integer variable
    # ("'fnpte' cannot be used as a function").
    #
    # The Cray pointer variable's own C++ type is the 8-byte address holder
    # the runtime gives every one of them (``decl_hir._implicit_decl_for``'s
    # ``cray_ptr`` bucket), so the cast's return type is the pointee's
    # declared type as usual.  The role is read from the SYMBOL TABLE, which
    # is where CrayPointerResolverPass writes it.
    _cray_sym = ctx.global_symbols.get(name)
    from src.hir.cray import cray_pointee_is_procedure as _cray_is_proc
    if _cray_sym is not None and _cray_is_proc(_cray_sym):
        _cptr = _cray_sym.cray_pointer_name.lower()
        from src.type_mapping import int_type_name as _itn_cp
        _cptr_ref = (_own_module_var_ref(_cptr, ctx)
                     or CppVariableRef(name=_safe_ident(_cptr)))
        return CppFunctionPtrCall(
            ptr_expr=_cptr_ref,
            return_type=_itn_cp(ctx.int_width),
            n_args=len(args_with_len), call_args=args_with_len)

    # ── PROCEDURE POINTER VARIABLE (``procedure(iface), pointer :: f``) ──
    # The name has STORAGE of its own whose contents are the code address
    # (F2018 8.5.2), so the reference is a call through that value, not a
    # call of an external procedure.  Emitted as ``F2C_ABI_PROC(f)`` it
    # named a symbol nothing defines ('f_' was not declared).
    _ppsym = ctx.global_symbols.get(name)
    if _ppsym is not None and getattr(_ppsym, 'is_proc_pointer', False) \
            and _ppsym.cpp_type is not None \
            and not is_void_cpp_type(_ppsym.cpp_type):
        _iface = getattr(_ppsym, 'proc_interface', '') or name
        _iface_res = resolve_rename((_iface or "").lower(), ctx)
        # The stored address is referenced like any other object: an
        # own-module PUBLIC variable is DEFINED under the Fortran-mangled
        # symbol, so naming the bare identifier inside the module's own
        # procedure reached a declaration nothing creates (measured:
        # gap_dg_dummy_procedure_7's ``pcost``).
        _ptr_ref = (_own_module_var_ref(name, ctx)
                    or CppVariableRef(name=_safe_ident(name)))
        if _iface_res in (ctx.array_result_functions or set()) \
                and not ctx.global_symbols.is_internal_procedure(_iface_res):
            # The interface's function returns an ARRAY: its result travels
            # through the hidden FIRST argument (ArrayResultPass), so the
            # call through the stored address owes that slot too.  Without
            # it the cast said the function returned a scalar element and
            # the callee wrote its array through the first actual
            # (measured: gap_dg_proc_ptr_22's ``sum(f2c_r8)``).
            #
            # An INTERNAL (CONTAINS) function is the exception: it is lowered
            # to a closure whose signature is its own dummy list and which
            # returns the array BY VALUE, and ``f2c::proc_address`` publishes
            # exactly that signature.  Adding the native result slot here
            # shifted every actual one position and the callee read the
            # buffer as its first dummy (gap_dg_proc_ptr_comp_9).
            shape, _cr = _array_ret_result_shape(
                _iface_res, raw_args, ctx, args_with_len)
            if isinstance(shape, _CAT):
                temp_name = _array_ret_temp_name(name, ctx)
                from src.abi.types import type_to_string as _ets2
                _elem2 = _ets2(shape.element_type)
                _rank2 = len(shape.extents)
                # An ALLOCATABLE result is the compiler-layout DESCRIPTOR at
                # the ABI (F2018 15.5.2.4), so the temporary is one, started
                # unallocated, and its slot is its ADDRESS — the same rule and
                # the same spelling as the DIRECT and function-pointer call
                # paths (``_array_ret_result_temp``).
                _tt2, _ti2, _slot = _array_ret_result_temp(
                    temp_name, shape, ctx.int_width)
                _call = CppFunctionPtrCall(
                    ptr_expr=_ptr_ref,
                    return_type=_elem2,
                    n_args=len(args_with_len) + 1,
                    call_args=[_slot] + list(args_with_len))
                ctx.pending_char_ret.append(
                    (temp_name, _tt2, _call, _ti2, None))
                return CppVariableRef(name=temp_name)
        _ret = _proc_result_type_name(_iface, ctx, name)
        return CppFunctionPtrCall(
            ptr_expr=_ptr_ref,
            return_type=_ret,
            n_args=len(args_with_len),
            call_args=args_with_len)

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
            ret_target_ref=ret_target_ref,
            # The target supplies the buffer only when it IS the result
            # object; an ARRAY target gets a caller-sized temporary, so the
            # length specifier must still be rendered here (one predicate,
            # ``_char_ret_target_is_buffer``, answers both questions).
            result_len=(None if _char_ret_target_is_buffer(ret_target_name, ctx)
                        else _char_ret_result_len_arg(name, raw_args, ctx)))
        if temp_ref is not None:
            if node is not None and ret_target_name is None \
                    and isinstance(temp_ref, CppVariableRef):
                ctx.char_ret_call_memo[id(node)] = temp_ref.name
            return temp_ref

    # ── Array-valued function return: add hidden result slot (FIRST arg) ──
    if name in ctx.array_result_functions:
        _arr_ref = _lower_array_ret_call(
            name, args_with_len, raw_args, ret_target_name, ctx,
            ret_target_ref=ret_target_ref)
        if _arr_ref is not None:
            return _arr_ref

    # ── Normal ABI call ──
    # The module the reference RESOLVED to through a generic interface
    # outranks the flat name→owner map: an INTERFACE block's specifics are
    # module procedures of the module declaring the block (F2018 R1507), and
    # the map holds one owner per bare name — wrong when two modules define
    # the same procedure name (``use_5``: ``x`` and ``y`` both define
    # ``sub``).
    mod_name = module_owner or module_proc_owner(
        local_name or name, ctx, declaring_module=declaring_module)
    return CppF2CAbiCall(name=name, args=args_with_len, mod_name=mod_name,
                         symbol=call_symbol_override(name, ctx))


def _lower_struct_constructor(name: str, raw_args: list, ctx: LowerContext,
                              keyword_args: Optional[list] = None
                              ) -> CppExpression:
    """Lower a structure constructor like config(mode=2, ...) to its VALUE.

    The actual-to-component binding (keyword reordering, positional fill, the
    declared default for an omitted component) is ``src/hir/struct_ctor`` —
    one authority, shared with the constant-expression fold, so a constructor
    used as a named constant's value orders and fills its components exactly
    like one used as an expression.  Component ORDER and each component's
    declared default come from ``ctx.struct_types``, built from the type
    definitions (``ctx.struct_defs``).

    The result is ``CppAggregateInit`` (``T{a, b}``), not a bare brace list:
    a constructor is an EXPRESSION (F2018 7.5.2), and a brace list is not —
    it may appear only where the surrounding construct supplies the type.
    Emitted as an actual it produced ``f2c_arg({4, 2})`` (gap_dg_entry_16);
    the typed form is a prvalue and stays valid in an initializer position
    too.
    """
    from src.hir.struct_ctor import ordered_component_values, \
        nest_component_values
    from src.abi.mangle import derived_type_name
    cpp_type_name = derived_type_name(name)
    member_names = ctx.struct_types.get(cpp_type_name, [])
    values = ordered_component_values(raw_args, member_names,
                                      keyword_args or [])
    # The struct's C++ member layout groups an EXTENDS parent into ONE member
    # (``child{{p1, p2}, own}``), while the constructor's actuals bind to the
    # flat parent-then-own component sequence — so the positional form of the
    # initializer comes from the same table's layout, never from a re-count.
    nested = nest_component_values(values, getattr(member_names, "layout", ()))

    # Each component's DECLARED C++ type, by component name — the authority
    # that says what the initializer must produce.
    member_types: Dict[str, Any] = {}
    for _mname, _mtype in ((ctx.struct_members or {}).get(cpp_type_name)
                           or {}).items():
        member_types[_mname] = _mtype[0] if isinstance(_mtype, tuple) else _mtype
    # The flat component sequence the values align with, consumed in step as
    # the nested layout is walked (a parent GROUP holds several of them).
    flat_names = iter([c[0] for c in (member_names or [])])

    def poly_component_value(member: str, v: Any, el: CppExpression
                             ) -> CppExpression:
        """``f2c::make_poly(v, tag)`` for a ``CLASS(*)`` component.

        A structure constructor's actual for an unlimited-polymorphic
        component (F2018 7.5.10) sets the component's VALUE, and the
        component's C++ object is the tag-carrying descriptor — so the value
        must cross as that descriptor, exactly as it does when the same value
        is assigned to a ``class(*)`` entity (``_poly_assign_stmt``'s one
        spelling).  Without the wrap the braced initializer handed a bare
        ``int`` to a ``f2c::poly`` member, which no conversion provides
        (measured: gap_dg_alloc_comp_assign_17's ``general(1)``).
        """
        from src.cpp_ir.cpp_types import is_poly_cpp_type as _is_poly
        if not _is_poly(member_types.get(member)):
            return el
        if _is_poly(getattr(v, 'cpp_type', None)):
            return el                     # already a descriptor
        from src.type_mapping import poly_tag_for_cpp_type
        parsed = poly_tag_for_cpp_type(getattr(v, 'cpp_type', None))
        if parsed is None:
            return el
        from src.abi.names import poly_pack_fn_name as _pack
        return CppFunctionCall(name=_pack(),
                               args=[el, CppLiteral(value=parsed[0])])

    def finite_class_component_value(member: str, v: Any, el: CppExpression
                                     ) -> CppExpression:
        """Build the descriptor for a FINITE polymorphic (``class(t)``)
        component.

        The same rule as ``poly_component_value`` above, for the other
        polymorphic spelling: ``class(t)`` is the tag-carrying descriptor
        ``f2c::class_desc<t>``, so a structure constructor's actual (F2018
        7.5.10) must cross as that descriptor — never as the bare object.
        Handing the object to the braced initializer emitted
        ``u{t{1}}`` where the member is ``f2c::class_desc<t> ta``:
        "could not convert 't{1}' from 't' to
        'f2c::class_desc<t>'" (measured: gap_dg_intent_out_20).

        This is an INITIALIZER, not a call argument, so the builder is used
        BARE: ``class_descriptor_arg`` answers in ``CppF2CArg``, whose whole
        job is the ABI crossing (``f2c_arg`` hands the callee the
        descriptor's ADDRESS).  A braced initializer needs the descriptor
        VALUE, and the void* that wrapper produces cannot initialize a
        ``class_desc<t>`` member — ``u{f2c_arg(f2c::make_class_desc_tagged(
        t{1}))}`` was "invalid conversion from 'void*' to 't*'".  The
        builder name still comes from the shared ``names`` authority, so the
        two positions cannot spell the helper differently.
        """
        from src.cpp_ir.cpp_types import CppTemplateType as _CTpl, \
            KIND_CLASS_DESC as _KCD
        _mt = member_types.get(member)
        if not (isinstance(_mt, _CTpl) and getattr(_mt, 'kind', None) == _KCD):
            return el
        if getattr(v, 'cpp_type', None) is not None \
                and isinstance(getattr(v, 'cpp_type'), _CTpl) \
                and getattr(v.cpp_type, 'kind', None) == _KCD:
            return el                     # already a descriptor
        from src.abi.names import class_descriptor_make_tagged_fn_name as _fn
        return CppFunctionCall(name=_fn(), args=[el])

    def element(v: Any) -> CppExpression:
        # A nested list is the parent member's own initializer; an element
        # that is already C++ text is the rendered default of a component no
        # actual initialized; everything else is an HIR expression to lower.
        # The flat component name is taken from the shared cursor, so a GROUP
        # consumes one name per component it contains, in binding order.
        if isinstance(v, list):
            return CppInitializerList(elements=[element(e) for e in v])
        member = next(flat_names, "")
        if isinstance(v, str):
            return CppLiteral(value=v)
        _el = lower_expr(v, ctx)
        # An ARRAY component given a bare element list (``vec3((/1.,2.,3./))``)
        # must be spelled as a VALUE OF THE COMPONENT'S TYPE.  The struct gets
        # a constructor whenever it has an array component (emitter's
        # ``_structure_ctor_members``: a whole-array value cannot initialize
        # the member in a braced list), so the struct is NOT an aggregate and
        # ``vec3{{1.,2.,3.}}`` becomes a call to the constructor with a
        # BRACED-INIT-LIST argument — a non-deduced context, so its template
        # parameter cannot be deduced and there is no candidate at all
        # (measured: gap_dg_derived_comp_array_ref_5's
        # ``type(vec3),parameter :: v1 = vec3((/ 1.0, 2.0, 3.0 /))``,
        # "no matching function for call to 'vec3::vec3(<brace-enclosed
        # initializer list>)'"; the sibling ``vec3{v1.coords(i)}`` compiles
        # because an element IS deducible).  Naming the component's declared
        # container makes the argument a prvalue of a real type, which the
        # constructor's ``_T0`` deduces and its body assigns.
        if isinstance(_el, CppInitializerList):
            _mtype = member_types.get(member)
            from src.cpp_ir.cpp_types import CppArrayType as _CArrEl
            if isinstance(_mtype, _CArrEl):
                from src.abi.types import type_to_string as _tts_el
                _el = CppAggregateInit(type_name=_tts_el(_mtype),
                                       elements=[_el])
        # A component is initialized from the ACTUAL's VALUE, bounds included
        # (F2018 7.5.2 + 10.2.1.3): an ALLOCATABLE component takes the
        # source's lower bounds, so ``x = st(ia(:))`` gives ``ib`` the
        # section's 1-based bounds while ``x = st(ia)`` keeps ``ia``'s — the
        # distinction the source wrote and the whole-array optimization below
        # erases.  A whole-array numeric section therefore has to be spelled
        # as the SECTION here: it is an array VALUE in this position, never an
        # element read.  Measured: gap_dg_alloc_comp_bounds_1's
        # ``x = struct(ia(:))`` answered ``lbound(x%ib,1) == -1``.
        if isinstance(_el, CppSubstringRef) and _el.numeric_slice \
                and _el.whole_array:
            _el.whole_array = False
            _el.lo = None
            _el.hi = None
        return finite_class_component_value(
            member, v,
            poly_component_value(member, v, _el or CppLiteral(value="0")))

    elements = [element(v) for v in nested]
    return CppAggregateInit(type_name=cpp_type_name, elements=elements)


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
        # A sole ac-implied-do denotes the array the GENERATOR walks, and the
        # constructor's own resolved type is the authority for that array's
        # element type.  Spell the walk with it (``f2c::ac_values<T>``, the
        # runtime's scalar-or-generator visitor, which ASSIGNS each yielded
        # value into T) rather than leaving the generator to deduce its own
        # type from the body: a body that yields a different type than the
        # constructor's — ``REAL :: a(10) = [(i, i=1,10)]`` yields INTEGER —
        # would otherwise materialise an ``arr<f2c_i4>`` and fail to convert
        # to ``arr<f2c_r4>``.
        from src.cpp_ir.cpp_types import CppArrayType as _CATc
        from src.abi.types import type_to_string as _ttsc
        ct = expr.cpp_type
        ido = lower_expr(expr.elements[0], ctx)
        if isinstance(ct, _CATc) and ct.element_type is not None \
                and len(ct.extents or []) == 1 and ido is not None:
            _elem, _ename = _value_container_element(ct.element_type, _ttsc)
            return CppTemplateInstantiation(
                template_name=_rn("ac_values"),
                template_args=[_ename],
                ctor_args=[CppFunctionCall(name="std::make_tuple",
                                           args=[ido])])
        return ido or CppLiteral(value="0")
    elements = [_constructor_element(v, ctx, lower_expr(v, ctx))
                for v in expr.elements]
    elements = _apply_constructor_type_spec(expr, elements, ctx)
    init = CppInitializerList(elements=elements)
    if ctx.in_initializer and not _has_array_ac_value(expr, elements, ctx):
        return init
    return _constructor_container(expr, init, elements, ctx) or init


def _apply_constructor_type_spec(expr: HirArrayConstructor,
                                 elements: List[CppExpression],
                                 ctx: LowerContext) -> List[CppExpression]:
    """Convert every ac-value to the constructor's stated ELEMENT type.

    F2018 R770 ``[type-spec ::] ac-value-list`` makes the values' type the
    SPEC's: each ac-value's value is converted to it (7.4.4.2), and the
    conversion is the ordinary Fortran one (INT/REAL/CMPLX), a truncation for
    an INTEGER spec — ``[integer :: 2, 2.5, (1.5,2.5)]`` is ``[2, 2, 1]``.

    Leaving the values at their written types made the container's own
    initializer do the conversion instead, and a C++ brace list REFUSES it:
    ``f2c::array<f2c_i4,1>({2, 2.5f, f2c_c8(3.5f, 4.0f)})`` does not compile
    ("narrowing conversion of '2.5e+0f' from 'float' to 'int'", gap_dg_pr69514_2).
    An explicit conversion is what the standard asks for anyway, so the
    authority here is the spec itself — not the C++ narrowing rule.

    Only SCALAR ac-values are converted: an ac-value that is itself an ARRAY
    (a nested constructor, a section, an implied-DO) contributes ELEMENTS,
    and C7110 already requires them to have the target type, so there is
    nothing to convert and a cast would not compile.  A non-arithmetic spec
    (CHARACTER, derived type) is left alone — its conversion is not an
    arithmetic one and has its own spelling.
    """
    spec = getattr(expr, 'type_spec', None)
    if spec is None or not is_numeric_fundamental_cpp_type(spec):
        return elements
    spec_name = _emit_type_str(spec)
    out: List[CppExpression] = []
    for v, el in zip(expr.elements or [], elements):
        if isinstance(el, CppInitializerList) \
                or isinstance(el, (CppSliceRef, CppSubstringRef)) \
                or _is_array_typed_ac_value(v, _CAT, ctx) \
                or (isinstance(el, CppFunctionCall)
                    and el.name in (_rn("part_ref"), _rn("ido"),
                                    _rn("ac_values"))):
            out.append(el)
            continue
        _own = getattr(v, 'cpp_type', None)
        if _own is not None and _emit_type_str(_own) == spec_name:
            out.append(el)
            continue
        out.append(CppStaticCast(target_type=spec_name, inner=el))
    return out


def _is_array_typed_ac_value(e: Any, cat_cls: Any,
                             ctx: Optional[LowerContext] = None) -> bool:
    """Is *e*, as an ac-value, typed as a RANK-N array?

    Two C++ spellings denote an array here and both must count: the plain
    ``CppArrayType`` (a section / descriptor / raw shape) and
    ``f2c::ptr_array<T>``, which is how a POINTER or ALLOCATABLE array is
    declared (``real, pointer :: p(:)``).  Reading only the first classified
    ``[p]`` as ONE element and emitted ``f2c::array<float,1>({p})`` — a
    ``ptr_array`` converted to an element (measured: gap_dg_zero_sized_14).
    """
    from src.cpp_ir.cpp_types import is_ptr_array_descriptor_type as _ipad
    t = getattr(e, 'cpp_type', None)
    if isinstance(t, cat_cls) or _ipad(t):
        return True
    # A bare NAME may not be typed yet when the constructor is lowered (the
    # typer records the element's type, not the reference's), so the SYMBOL
    # TABLE answers what its own declaration says — the same authority
    # ``_has_array_expr_arg`` reads for every other operand.
    if ctx is not None:
        from src.hir.nodes import HirVariable as _HV
        if isinstance(e, _HV) and e.name:
            from src.lowering.expr_hir import symbol_is_array as _sia
            return bool(_sia(ctx.global_symbols.get(e.name.lower())))
    return False


def _has_array_ac_value(expr: Any, elements: List[CppExpression],
                        ctx: LowerContext) -> bool:
    """Whether any of *expr*'s ac-values is an ARRAY (not a single value).

    Two such ac-values exist and neither can appear in a C++ brace list: an
    ac-IMPLIED-DO is a GENERATOR (``f2c::ido`` — no element type to deduce),
    and an array ac-value stands for ALL of its elements (F2018 R769), which
    an ``initializer_list<T>`` parameter cannot splice.  Both are walked by
    ``f2c::ac_values`` instead (``_constructor_container``), so a constructor
    containing one is materialized as a VALUE even in an initializer
    context — where the surrounding C++ construct may well be an
    ``initializer_list<T>`` rather than the container (measured:
    ``RESHAPE(x, (/dmmy, 2/))``'s SHAPE argument, gap_dg_reshape_6).

    The test is the TYPED HIR's (``cpp_type`` is a class type of rank >= 1),
    never the written spelling, plus the two shapes whose array-ness lives
    only in the lowered form — a vector subscript and a part-reference view.
    """
    from src.hir.nodes import HirImpliedDo, HirArrayRef
    from src.cpp_ir.cpp_types import CppArrayType as _CAT
    for e in (expr.elements or []):
        if isinstance(e, HirImpliedDo):
            return True
        if _is_array_typed_ac_value(e, _CAT, ctx):
            return True
        if isinstance(e, HirArrayRef) and any(
                isinstance(i, (list, tuple)) for i in (e.indices or [])):
            return True
    return any(isinstance(e, CppFunctionCall) and e.name == _rn("part_ref")
               for e in elements)


def _bare_c_array_ac_value(elem: Any, lowered: Optional[CppExpression],
                           ctx: LowerContext) -> Optional[CppExpression]:
    """A bare C array named as an ac-value, as an ``f2c::arr`` view, or None.

    A PARAMETER array whose shape is not a compile-time fact is declared as
    the raw C array ``static T name[N]`` (the initializer list attaches only
    there — see ``_build_param_globals``).  Named as an ac-value it has no
    ``data()``/``capacity()`` and no ``to_arr()``, so the runtime's
    constructor walk would read the NAME as one scalar value (measured:
    ``[c0]`` in gap_dg_zero_sized_15 assigned an ``fstring<1>*`` to an
    element).  The declaration's extents are the shape the value denotes, and
    the runtime array's own view constructor over that address is the same
    non-owning form every other bare-array operand is handed.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CATv
    from src.type_mapping import ARR_TEMPLATE as _ARR_TPL
    if not isinstance(lowered, CppVariableRef):
        return None
    sym = ctx.global_symbols.get(lowered.name) if ctx.global_symbols else None
    ct = getattr(sym, 'cpp_type', None)
    if not isinstance(ct, _CATv) or not getattr(ct, 'is_c_array', False) \
            or not ct.extents:
        return None
    _rank = len(ct.extents)
    _elem = _emit_type_str(ct.element_type)
    _dims = ", ".join(str(e) for e in ct.extents)
    return CppTemplateInstantiation(
        template_name=_ARR_TPL,
        template_args=[_elem, str(_rank)],
        ctor_args=[lowered,
                   CppLiteral(value=f"std::array<int, {_rank}>{{{_dims}}}")])


def _constructor_element(elem: Any, ctx: LowerContext,
                         lowered: Optional[CppExpression]
                         ) -> CppExpression:
    """One ac-value, as the array container must receive it.

    An ac-value that is a SECTION (``[a(::2)]``) contributes its elements in
    array element order (F2018 R769), and the list is walked through each
    contributing operand's ``data()`` buffer — which a STEPPED section does
    not have: its elements are ``step`` apart, so the buffer would yield the
    gaps.  Materializing the section first is the same F2018 15.5.5.2
    temporary every non-contiguous section value goes through, and
    ``to_arr()`` is the runtime's one materialization hook (an already-flat
    section returns its contiguous view).  A NON-strided section keeps the
    zero-copy view: its buffer IS the section.
    """
    if lowered is None:
        return CppLiteral(value="0")
    _bare = _bare_c_array_ac_value(elem, lowered, ctx)
    if _bare is not None:
        return _bare
    if isinstance(lowered, CppSubstringRef) and lowered.numeric_slice \
            and lowered.step is not None and not is_one_literal(lowered.step):
        return CppMethodCall(target=lowered, method="to_arr", args=[])
    # A SCALAR CHARACTER SUBSTRING as an ac-value (``[w(:)]`` where ``w`` is
    # ``character(:), allocatable`` — a SCALAR, so the range is a substring,
    # not an array section) is ONE element: the substring's VALUE.  The C++
    # handle is ``substr_proxy``, a window with no value conversion to the
    # element type, so the brace list could not hold it (measured:
    # gap_dg_char_length_23's ``associate (y => ([w(:)]))``, "could not
    # convert '{w.fortran_char::operator()(...)}' from '<brace-enclosed
    # initializer list>'").  ``substr_proxy`` converts to ``std::string``,
    # which is exactly the string value the element is built from, so state
    # that conversion rather than leaving C++ to find one it does not have:
    # ``f2c::char_value`` is the runtime's ONE adapter for "this CHARACTER
    # spelling, in its VALUE form", used by the same kind of shared-type
    # position elsewhere (see ``abi.names.char_value_fn_name``).
    if isinstance(lowered, CppSubstringRef) and not lowered.numeric_slice \
            and not lowered.is_char_array:
        from src.abi.names import char_value_fn_name as _cvfn
        return CppFunctionCall(
            name=_cvfn(), args=[lowered], is_intrinsic=True)
    return lowered


def _constructor_container(expr: HirArrayConstructor,
                           init: CppInitializerList,
                           elements: List[CppExpression],
                           ctx: LowerContext,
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
    from src.hir.nodes import HirImpliedDo, HirArrayRef, HirArrayConstructor
    from src.cpp_ir.cpp_types import CppArrayType as _CAT
    from src.abi.types import type_to_string as _tts
    ct = expr.cpp_type
    if not isinstance(ct, _CAT) or ct.element_type is None:
        return None
    def _is_array_ac_value(e: Any) -> bool:
        if isinstance(e, HirImpliedDo):
            return True
        if _is_array_typed_ac_value(e, _CAT, ctx):
            return True
        # A VECTOR SUBSCRIPT (``a([3,2])``) is a rank-1 SECTION — an array
        # value — although ``_array_element_type`` types an ``HirArrayRef`` by
        # its ELEMENT whatever the subscripts.  The shape is visible in the
        # subscript form itself, which is what decides it here.
        return (isinstance(e, HirArrayRef)
                and any(isinstance(i, (list, tuple, HirArrayConstructor))
                        for i in (e.indices or [])))
    def _lowered_is_array_ac_value(e: Any) -> bool:
        # An ac-value whose LOWERED form is a part-ref view (``x%c %re``,
        # ``a(2:n)%c``) CONTRIBUTES its elements: the view is array-valued
        # even though the typed HIR reports the part's own scalar component
        # type (the "a part reference denotes its component" rule).  The
        # lowered form is where the array-ness exists, so it is asked here.
        return (isinstance(e, CppFunctionCall)
                and e.name == _rn("part_ref"))
    _has_array_ac_value = any(_is_array_ac_value(e)
                              for e in (expr.elements or [])) \
        or any(_lowered_is_array_ac_value(e) for e in elements)
    # An array constructor is ALWAYS rank one (F2018 R769 — a nested
    # ac-value-list is still one array's element list), so a resolved shape
    # with more than one extent is not this node's rank.  When an ac-value is
    # itself an ARRAY, the constructor's rank/extent answer is not the element
    # list's count either: the shape comes from the concatenation at run time,
    # which ``f2c::ac_values`` produces.  Only the ELEMENT type is needed for
    # that spelling, so a rank-mismatched shape must not veto it.
    if len(ct.extents or []) != 1 and not _has_array_ac_value:
        return None
    elem_name = _tts(ct.element_type)
    # An ac-value that is an ac-IMPLIED-DO is a GENERATOR, and one that is an
    # ARRAY expression contributes ALL of its elements (F2018 R769 makes an
    # ac-value an ``expr``; ``[real :: ([1])]`` is a one-element REAL array,
    # not a one-element array OF arrays).  Neither can be an entry in a braced
    # list — one has no common element type to deduce, the other is a
    # container rather than an element — so both lists are walked by
    # ``f2c::ac_values``, whose visitor flattens exactly these two shapes.
    if _has_array_ac_value:
        # …and when the element is a RUN-TIME-width CHARACTER, the list is
        # assembled through the same spelling the scalar-ac-value case below
        # uses — which is also the only one that can carry the constructor's
        # STATED type parameters (F2018 R770).  Those govern EVERY ac-value,
        # array ones included, so ``[character(len=n) :: words, 'three']``
        # must apply ``n`` to the elements COPIED OUT of ``words`` as well;
        # the plain ``ac_values`` walk converts each to the container's
        # element type and would leave the width to the values themselves
        # (measured: gap_dg_dependency_51, where the copied ``one``/``two``
        # kept width 3 in a length-5 constructor).
        if _runtime_width_char(ct.element_type):
            return _ac_list_container(expr, elem_name, elements, ctx)
        return CppTemplateInstantiation(
            template_name=_rn("ac_values"),
            template_args=[elem_name],
            ctor_args=[CppFunctionCall(name="std::make_tuple",
                                       args=elements)])
    # A CHARACTER element whose width is a RUN-TIME value (``fstring_dyn``)
    # has no converting constructor at all — its CHARACTER conversion exists
    # only as ASSIGNMENT (see ``arr``'s and ``ac_values``' notes) — so a
    # braced list of ac-values cannot construct the container.  The elements
    # are ASSIGNED into an already-sized one instead: ``ac_values`` is the
    # runtime's single-walk spelling for exactly that, and it is the same
    # helper ``_array_value_materializer`` uses for this element type.
    if _runtime_width_char(ct.element_type):
        return _ac_list_container(expr, elem_name, elements, ctx)
    # A CHARACTER ac-value that is a VIEW — ``q(1:i)`` (a substring, which
    # lowers to ``fstring_view``) — has no conversion either, for the same
    # reason: the fixed-width ``fstring<N>`` states that conversion as
    # ASSIGNMENT only.  ``initializer_list<fstring<N>>`` needs a constructor,
    # so one view element makes the braced list unbuildable even though the
    # element type is a fixed-width CHARACTER (gap_dg_array_constructor_36).
    # The same assignment walk serves it.
    from src.cpp_ir.expressions import CppSubstringRef as _CSub
    from src.cpp_ir.cpp_types import CppStringType as _CStr
    if isinstance(ct.element_type, _CStr) \
            and any(isinstance(e, _CSub) for e in elements):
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

def _ac_list_container(expr: HirArrayConstructor, elem_name: str,
                       elements: List[CppExpression],
                       ctx: LowerContext) -> CppExpression:
    """The ac-value-list container, honouring a STATED run-time CHARACTER length.

    ``[character(len=n) :: ...]`` declares its type parameters, and every
    ac-value is converted to them (F2018 7.4.4.2) — so when the stated length
    is not a literal it is an OPERAND of the materialization, not a property
    the values' maximum can stand in for.  With no stated length the
    materializer's own rule (the widest ac-value, also 7.4.4.2) is the
    answer, and that is what ``ac_values`` implements.
    """
    tuple_arg = CppFunctionCall(name="std::make_tuple", args=elements)
    _len_hir = getattr(expr, 'type_spec_len', None)
    if _len_hir is not None:
        # The specifier belongs to the SAME expression the ac-values do, so
        # it is lowered in the same context — the one this constructor is
        # being lowered in.
        _len_cpp = lower_expr(_len_hir, ctx)
        if _len_cpp is not None:
            return CppTemplateInstantiation(
                template_name=_rn("AC_VALUES_LEN"),
                template_args=[elem_name],
                ctor_args=[_len_cpp, tuple_arg])
    return CppTemplateInstantiation(
        template_name=_rn("AC_VALUES"),
        template_args=[elem_name],
        ctor_args=[tuple_arg])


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


def _type_struct_name(t: Any) -> Optional[str]:
    """The derived type a C++ type denotes, as the struct table spells it.

    The ONE reading of "which struct does this type name" — the symbol table's
    answer and a designator's own typed HIR both go through it, so a member
    chain cannot resolve differently depending on which of the two answered.
    A container/descriptor is stripped first: ``type(t) :: a(:)`` and a bare
    ``type(t)`` name the same struct.  BOTH wrappers are stripped, in
    whichever order they nest: an ARRAY of a polymorphic element is
    ``CppArrayType`` around the tag-carrying descriptor
    (``f2c::poly_array<class_desc<t>>``), and its components are the DECLARED
    type's (F2018 7.5.1).  The pass side's ``_resolve_struct_name`` unwraps
    the same way, because the typer and the lowering must name one struct.
    """
    from src.cpp_ir.cpp_types import CppNamedType as _CNT
    while t is not None:
        if isinstance(t, _CAT):
            t = t.element_type
            continue
        _inner = _descriptor_element_type(t)
        if _inner is t:
            break
        t = _inner
    return t.name if isinstance(t, _CNT) else None


def _symbol_struct_name(ctx: LowerContext, name: str) -> Optional[str]:
    """Struct name a symbol (possibly an array of the derived type) refers to."""
    sym = ctx.global_symbols.get(name)
    return _type_struct_name(getattr(sym, 'cpp_type', None) if sym else None)


def _member_base_declared_type(target: Any, ctx: LowerContext) -> Any:
    """The DECLARED type of a member reference's base object.

    The symbol table answers for a name the scope declares (the declaration
    is the authority); any other designator answers with its own resolved
    type.  Same two sources, same order, as ``_designator_struct_name`` —
    a consumer that must know WHICH C++ object a polymorphic base is needs
    the declared type, not the struct name.
    """
    name = (getattr(target, 'name', '') or '').lower()
    sym = ctx.global_symbols.get(name) if name else None
    if sym is not None:
        return getattr(sym, 'cpp_type', None)
    return getattr(target, 'cpp_type', None)


def _designator_struct_name(ctx: LowerContext,
                            expr: Any) -> Optional[str]:
    """Struct name a designator denotes, symbol table FIRST, typed HIR second.

    A name the scope declares is answered by its declaration, as everywhere
    else.  A name it does NOT declare is a SYNTHETIC designator — the typed
    view a SELECT TYPE branch declares over the selector's value carries a
    name no scope knows, and the only record of its type is the typed HIR on
    the reference itself.  Without the fallback every member of such a view
    resolved to no struct at all, so a type-bound reference fell through to
    the procedure-component path and emitted a field that does not exist
    (measured: gap_dg_pr117763's ``call model%init_sm_test()`` inside
    ``TYPE IS (model_t)``, emitted as
    ``_f2c_selsel_model_1.model_data_t.init_sm_test``).
    """
    name = getattr(expr, 'name', '') or ''
    sym = ctx.global_symbols.get(name) if name else None
    if sym is not None:
        return _type_struct_name(getattr(sym, 'cpp_type', None))
    return _type_struct_name(getattr(expr, 'cpp_type', None))


def _resolve_struct_name(ctx: LowerContext, expr: Any) -> Optional[str]:
    """Resolve the struct name a member-access TARGET expression refers to,
    following the member chain: ``o%items(2)%flags`` — the struct holding
    ``flags`` is the one ``o%items(2)`` yields, i.e. ``inner`` for
    ``type(inner) :: items(4)`` inside ``outer``."""
    from src.hir.nodes import (HirVariable, HirArrayRef,
                               HirMemberAccess, HirSubstringRef)
    if isinstance(expr, (HirVariable, HirArrayRef)):
        return _designator_struct_name(ctx, expr)
    if isinstance(expr, HirSubstringRef):
        # A SECTION designator denotes ELEMENTS — of the object the
        # reference names.  Two spellings reach here and they name
        # different objects:
        #
        #  * ``T(:)`` / ``T(2:)`` — a section of a plain variable: the base
        #    is the variable itself, so the struct asked about is the name's
        #    own (``_symbol_struct_name``).  Without this the member chain of
        #    ``T(:)%A(2:2)`` stopped here, ``_member_is_char_member``
        #    answered False, and the substring range was taken as an ELEMENT
        #    selection (measured: gap_dg_char_length_8's PR31197 case
        #    returned the whole component instead of its second character).
        #
        #  * ``obj%t(:)`` — a section of a COMPONENT: the object is the
        #    MEMBER, so its elements are the member's, and the base's struct
        #    is the CONTAINER.  Answering the container made
        #    ``tar3%t(:)%chr(2:3)`` look up ``chr`` in ``type(s)`` (which
        #    declares only ``t``), answer "not a CHARACTER component", and
        #    emit an ELEMENT range over the part reference instead of a
        #    substring of each element (measured:
        #    gap_dg_subref_array_pointer_2).  The member's own declared type
        #    is the authority the struct definition was emitted from — the
        #    same table ``_member_is_char_member`` reads — and the answer
        #    matches the typing scope's ``_resolve_struct_name`` (its
        #    mirror), so the two layers cannot disagree about the base.
        if expr.target is None and not expr.indices:
            return _symbol_struct_name(ctx, expr.name)
        _base_s = _resolve_struct_name(ctx, expr.target)
        if _base_s is None:
            return None
        _minfo = (ctx.struct_members or {}).get(_base_s, {}).get(
            (expr.name or "").lower())
        if _minfo is None:
            return None
        _mtype = _minfo[0]
        from src.cpp_ir.cpp_types import CppArrayType as _CATst
        if isinstance(_mtype, _CATst):
            _mtype = _mtype.element_type
        return _type_struct_name(_mtype)
    if isinstance(expr, HirMemberAccess):
        sname = _resolve_struct_name(ctx, expr.target)
        if sname is None:
            return None
        # An INHERITED component (EXTENDS, F2018 7.5.1) is found in the
        # parent's declaration; the chain the typer recorded names the
        # parents, nearest first.
        info = (ctx.struct_members or {}).get(sname, {}).get(expr.member)
        if info is None:
            for parent in (getattr(expr, 'inherited_chain', None) or []):
                info = (ctx.struct_members or {}).get(parent, {}).get(
                    expr.member)
                if info is not None:
                    break
        if info is None:
            return None
        return _type_struct_name(info[0])
    return None


def _member_declared_type(ctx: LowerContext, expr: Any) -> Optional[Any]:
    """The DECLARED CppType of a struct member reference (not its value type).

    ``HirMemberAccess.cpp_type`` is the type the reference has AS A VALUE: a
    scalar POINTER/ALLOCATABLE component contributes its POINTEE there
    (``ExprTypeResolutionPass._member_value_type``), because Fortran spells
    the object for the pointee.  A consumer that must know what the member
    OBJECT is — ``_is_scalar_ptr_object_ref`` deciding whether ``p => x%i``
    shares a descriptor — needs the declaration instead, and
    ``ctx.struct_members`` is that authority (it is the same member table the
    struct definition was emitted from).
    """
    from src.hir.nodes import HirMemberAccess
    if not isinstance(expr, HirMemberAccess):
        return None
    sname = _resolve_struct_name(ctx, expr.target)
    if sname is None:
        return None
    info = (ctx.struct_members or {}).get(sname, {}).get(expr.member)
    if info is None:
        for parent in (getattr(expr, 'inherited_chain', None) or []):
            info = (ctx.struct_members or {}).get(parent, {}).get(expr.member)
            if info is not None:
                break
    return info[0] if info is not None else None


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


def _member_is_char_member(ctx: LowerContext, target_expr: Any,
                           member: str) -> bool:
    """True when ``<target_expr>%member`` is a CHARACTER component.

    Scalar or array — the question a ``(lo:hi)`` range on a part reference
    asks (F2018 9.7.2): for a CHARACTER component the range is a SUBSTRING
    of each element, for any other component it selects ELEMENTS of the
    part reference.  The declaration is the authority (``ctx.struct_members``,
    the table ``_member_array_info`` and ``_member_is_scalar_string`` read).
    """
    sname = _resolve_struct_name(ctx, target_expr)
    if sname is None:
        return False
    info = (ctx.struct_members or {}).get(sname, {}).get(
        (member or "").lower())
    if info is None:
        return False
    mtype = info[0]
    if isinstance(mtype, _CAT):
        mtype = mtype.element_type
    return isinstance(mtype, CppStringType)


def _member_is_array_member(ctx: LowerContext, target_expr: Any,
                            member: str) -> bool:
    """True when ``<target_expr>%member`` is declared as an ARRAY component.

    The sibling question to ``_member_is_char_member`` and read from the same
    authority (``ctx.struct_members``, the table the struct definition is
    emitted from).  A part reference needs it to place a subscript: F2018
    9.7.2 (C927/C928) forbids two part-refs of nonzero rank, so when the
    base and the component are BOTH arrays the subscript must be reducing
    the component's rank, per element — not selecting an element of the base.
    """
    sname = _resolve_struct_name(ctx, target_expr)
    if sname is None:
        return False
    info = (ctx.struct_members or {}).get(sname, {}).get((member or "").lower())
    if info is None:
        return False
    return isinstance(info[0], _CAT)


def _type_bound_binding(expr: Any, ctx: LowerContext) -> Optional[Any]:
    """The type-bound procedure a member reference designates, or None.

    ``o%name`` where ``name`` is not a member of the declared type's struct
    is a reference to that type's bound procedure of that name (F2018 R446).
    The binding table lives on the struct definition — the same authority
    ``ctx.struct_members`` is read from — so the name is resolved against the
    declared type, never against a name-keyed side table.
    """
    found = _type_bound_binding_on(expr, ctx)
    return found[0] if found is not None else None


def _type_bound_binding_on(expr: Any,
                           ctx: LowerContext) -> Optional[tuple]:
    """``(binding, declaring struct name)`` for a type-bound reference.

    The struct name is the one whose binding table HOLDS the binding — the
    declared type itself, or the parent it is inherited from (F2018 7.5.1).
    It is reported because the binding's TARGET is a module procedure of the
    module that struct is declared in (F2018 C774), and only the table the
    binding was found on says which declaration that is.
    """
    from src.hir.nodes import HirMemberAccess as _HirMA
    if not isinstance(expr, _HirMA) or not expr.member:
        return None
    sname = _resolve_struct_name(ctx, expr.target)
    if sname is None:
        return None
    found = (ctx.struct_bindings or {}).get(sname, {}).get(expr.member.lower())
    if found is not None:
        return (found, sname)
    # An INHERITED binding (F2018 7.5.1) is declared on a PARENT type, so the
    # child's own table has no entry for it.  The typer already walked the
    # EXTENDS chain to answer the reference and recorded which parent it
    # found it on (``inherited_chain``), so that is the structure to read —
    # one traversal, two consumers, no second extends walk here.
    for parent in getattr(expr, 'inherited_chain', None) or []:
        found = (ctx.struct_bindings or {}).get(parent, {}).get(
            expr.member.lower())
        if found is not None:
            return (found, parent)
    return None


def _declaring_module(expr: Any, ctx: LowerContext) -> str:
    """The module declaring the struct a type-bound member access *expr*
    resolves its binding on.

    Empty when the binding's struct is declared outside a module (a local
    type in a subroutine) — such a type has no module procedure to name, so
    the ordinary owner lookup applies.
    """
    found = _type_bound_binding_on(expr, ctx)
    if found is None:
        return ""
    return (ctx.struct_modules or {}).get((found[1] or '').lower(), "")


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
    from src.hir.bindings import binding_reaching
    from src.lowering.call_hir import bound_call_params
    # The spec is the BINDING DECLARATION's, and for a GENERIC binding that
    # means the SPECIFIC the dispatch selected — the generic's own
    # ``pass_arg``/``nopass`` say nothing about it (see ``binding_reaching``).
    sname = _resolve_struct_name(ctx, obj)
    binding = binding_reaching(
        binding, target,
        (ctx.struct_bindings or {}).get(sname or "", {}) if sname else {})
    args = list(actuals)
    params = bound_call_params(target, binding, ctx)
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


def _proc_component_call(expr: HirMemberAccess,
                         ctx: LowerContext) -> Optional[CppExpression]:
    """``o%p(a, ...)`` where ``p`` is the type's procedure-POINTER component.

    The expression form of ``call_hir._lower_component_call``: the member is a
    ``void*`` code address (F2018 R741), so the reference is a CALL through
    it, never a subscript of a container.  Everything the call needs is the
    component's declared interface — read from ``ctx.struct_proc_components``
    (the table ``lower_to_cppir._build_struct_proc_components`` builds from the
    SAME type declarations the struct definition is emitted from):

    * a non-NOPASS component's first dummy is its passed-object dummy
      (F2018 7.5.1.1), so the object is prepended as an actual exactly as the
      statement form does;
    * the RESULT type comes from ``ctx.iface_return_types``, so the cast's
      signature agrees with the address stored in the component.

    Each written actual crosses a ``void*`` boundary unchanged in meaning:
    ``CppF2CArg`` is the runtime's adapter, which takes a variable's address
    and materializes a temporary for a value — the same wrapper the scalar
    ABI class produces for a direct call.

    ``None`` when the reference is not such a component, so the caller keeps
    the ordinary member path.
    """
    if not expr.member or not getattr(expr, 'has_subscript', False):
        # A reference to the component is a CALL only when the source wrote
        # a subscript list (``o%p(a)``, or ``o%p()`` for a zero-argument
        # one).  Without it the reference DENOTES the component — the
        # designator a pointer assignment carries (``q => o%p``) — and must
        # lower as a member, not as a call (``has_subscript`` is the parser's
        # own ``MemberArrayRef`` shape; ``indices`` alone cannot tell the two
        # apart because a zero-argument call has an empty list).
        return None
    from src.lowering.call_hir import _component_declaration
    from src.hir.nodes import HirCall as _HirCall
    _fake = _HirCall(name="", args=[], called_via=expr)
    decl = _component_declaration(_fake, ctx)
    if decl is None:
        return None
    nopass, _init_target, iface_name, *_decl_rest = decl
    from src.lowering.call_hir import _component_pass_index as _cpi
    target = lower_expr(expr.target, ctx)
    if target is None:
        return None
    # An INHERITED component (EXTENDS, F2018 7.5.1) lives in the parent
    # COMPONENT the child object contains, so the address is reached through
    # that nesting — the same chain the ordinary member path spells.  The
    # typer recorded it (``inherited_chain``) when it resolved the component
    # against the parent's declaration.
    _via = expr.via_pointer
    _chain = getattr(expr, 'inherited_chain', None) or []
    for _i, _parent in enumerate(_chain):
        target = CppMemberAccess(target=target,
                                 member=_safe_ident(_parent),
                                 via_pointer=(_via if _i == 0 else False))
        _via = False
    from src.cpp_ir.expressions import CppFunctionPtrCall as _CFPC
    from src.type_mapping import (FortranType as _FT, fortran_to_cpp_type as _f2t,
                                  TypeMappingFlags as _TMF)
    ret_type = _proc_result_type_name(iface_name, ctx)
    from src.hir.nodes import HirExpr as _HirExpr2
    visible = [i for i in expr.indices if isinstance(i, _HirExpr2)]
    _ptr = CppMemberAccess(target=target,
                           member=_safe_ident(expr.member),
                           via_pointer=_via)
    _iface_res = resolve_rename((iface_name or "").lower(), ctx)
    if _iface_res in (ctx.array_result_functions or set()) \
            and not ctx.global_symbols.is_internal_procedure(_iface_res):
        # The interface's function returns an ARRAY, so its result travels
        # through the hidden FIRST argument (ArrayResultPass) — the same
        # slot the direct-call path prepends.  Without it this call said
        # the component's address returns a scalar and the callee wrote its
        # array through the first actual (measured:
        # gap_dg_proc_ptr_comp_12's ``sum(f2c_r8)``).
        #
        # An INTERNAL (CONTAINS) function is the exception, for the same
        # reason as the procedure-pointer variable arm: it lowers to a
        # closure that returns the array BY VALUE, and ``f2c::proc_address``
        # publishes that very signature (gap_dg_proc_ptr_comp_9).
        shape, _cr = _array_ret_result_shape(
            _iface_res, visible, ctx)
        if isinstance(shape, _CAT):
            temp_name = _array_ret_temp_name(iface_name, ctx)
            from src.type_mapping import arr_type_name as _atn3
            from src.abi.types import type_to_string as _ets3
            _elem3 = _ets3(shape.element_type)
            _rank3 = len(shape.extents)
            _lbs3 = shape.lower_bounds or ["1"] * _rank3
            temp_type = _CAT(
                element_type=shape.element_type,
                extents=list(shape.extents),
                lower_bounds=list(shape.lower_bounds)
                if shape.lower_bounds else [])
            temp_init = CppLiteral(
                value=f"{_atn3(_elem3, _rank3)}("
                      f"std::array<int, {_rank3}>{{"
                      f"{', '.join(str(e) for e in shape.extents)}}}, "
                      f"std::array<int, {_rank3}>{{"
                      f"{', '.join(str(e) for e in _lbs3)}}})")
            _slot = _array_result_slot_expr(
                CppDataRef(inner=CppVariableRef(name=temp_name)),
                shape, shape)
            _call_args: List[CppExpression] = []
            _pos3 = None if nopass else _cpi(decl, iface_name, ctx)
            for _i3, _a3 in enumerate(visible):
                if _pos3 is not None and _i3 == _pos3:
                    _o3 = lower_expr(expr.target, ctx)
                    if _o3 is not None:
                        _call_args.append(CppF2CArg(
                            inner=_o3, int_width=ctx.int_width,
                            real_width=ctx.real_width))
                _e3 = lower_expr(_a3, ctx)
                _call_args.append(CppF2CArg(
                    inner=_e3 or CppLiteral(value="0"),
                    int_width=ctx.int_width, real_width=ctx.real_width))
            if _pos3 is not None and _pos3 >= len(visible):
                _o3 = lower_expr(expr.target, ctx)
                if _o3 is not None:
                    _call_args.append(CppF2CArg(
                        inner=_o3, int_width=ctx.int_width,
                        real_width=ctx.real_width))
            ctx.pending_char_ret.append(
                (temp_name, temp_type,
                 _CFPC(ptr_expr=_ptr, return_type=_elem3,
                       n_args=len(_call_args) + 1,
                       call_args=[_slot] + _call_args),
                 temp_init))
            return CppVariableRef(name=temp_name)
    # A COMPONENT call's actuals cross through ``_build_call_args`` — the ONE
    # wrapper rule, keyed on the ABI class the classifier stamped for each
    # actual.  This form used to wrap them itself with a blanket
    # ``CppF2CArg``, which is right only for a plain scalar: a ``class(t)``
    # dummy must receive the two-word descriptor, an assumed-shape dummy a
    # descriptor object, a CHARACTER dummy its hidden length.  Re-deriving the
    # wrapper here is how the expression form disagreed with the statement
    # form of the SAME reference (measured: gap_dg_proc_ptr_48's
    # ``res = actual%boog()``, whose interface dummy is ``class(Bug) A`` and
    # which received the object's address where the callee reads a
    # ``class_descriptor``).
    from src.hir.nodes import HirCall as _HC, HirCallArg as _HCA
    from src.cpp_ir.nodes import CppVarDecl as _CVD
    from src.lowering.call_hir import _build_call_args as _bca
    _idecl = (ctx.iface_param_types or {}).get(iface_name) or []
    _pos4 = None if nopass else _cpi(decl, iface_name, ctx)
    _slots4: List[Any] = []
    # ``as_written_call_arg``, not a fresh ``HirCallArg``: the ABI class the
    # classifier stamped lives ON the expression node for this spelling (a
    # member access has no wrapper), so rebuilding the slot would drop it —
    # and ``_build_call_args`` would then wrap every actual by its shape
    # instead of by the callee's declaration (measured: gap_dg_proc_ptr_48's
    # ``class(Bug) A`` actual crossed as ``&actual``).
    #
    # The PASSED-OBJECT slot has no written actual, so no classifier ever saw
    # it: its class is decided HERE, from the interface dummy it binds — the
    # same authority (and the same tagged-descriptor spelling) the direct-call
    # path's ``class_descriptor_tagged`` uses, since a converted callee reads
    # the actual's dynamic type from the tag word.
    from src.hir.call_args import as_written_call_arg as _awca
    from src.hir.iface_dummies import (
        iface_dummy_class_descriptor as _idcd)

    def _slot_of_iface(_idx: int, _expr: Any) -> Any:
        _dtype = (_idecl[_idx][1] if _idx < len(_idecl) else '')
        _s = _awca(_expr)
        if _idcd(_dtype):
            _s.arg_abi = "class_descriptor_tagged"
        return _s

    for _i4, _a4 in enumerate(visible):
        if _pos4 is not None and _i4 == _pos4:
            _slots4.append(_slot_of_iface(_i4, expr.target))
        _slots4.append(_slot_of_iface(
            _i4 if _pos4 is None or _i4 < _pos4 else _i4 + 1, _a4))
    if _pos4 is not None and _pos4 >= len(visible):
        _slots4.append(_slot_of_iface(_pos4, expr.target))
    # A ZERO-argument reference has no slot to classify (a bare ``o%p()``):
    # ``_build_call_args`` would answer an empty list either way, so it takes
    # the same path and nothing is lost.
    _extra4, _args4, _ = _bca(
        _HC(name="", args=_slots4), ctx, [], 0,
        void_ptr_signature=True,
        iface_descriptor_flags=(ctx.iface_descriptor_dummies
                                or {}).get(iface_name),
        iface_decl=_idecl)
    _decls4 = [_s for _s in _extra4 if isinstance(_s, _CVD)]
    if len(_decls4) == len(_extra4):
        for _d4 in _decls4:
            ctx.pending_char_ret.append(
                (_d4.name, _d4.type, None, _d4.init_expr))
        return _CFPC(
            ptr_expr=_ptr, return_type=ret_type,
            n_args=len(_args4), call_args=_args4)
    call_args: List[CppExpression] = []
    # ``PASS(arg-name)`` (F2018 R742) decides WHICH slot receives the
    # object; the omitted spec means the first (F2018 7.5.1.1).  Injecting
    # it at slot 0 regardless shifted every written actual one position for
    # ``PASS(x)`` on ``subroutine obp(w, x)`` — the callee read the object's
    # address as ``w`` and the integer as a ``class(t)`` descriptor
    # (gap_dg_proc_ptr_comp_pass_3 SEGV'd).
    _pos = None if nopass else _cpi(decl, iface_name, ctx)
    for _i, _a in enumerate(visible):
        if _pos is not None and _i == _pos:
            _obj = lower_expr(expr.target, ctx)
            if _obj is not None:
                call_args.append(CppF2CArg(inner=_obj,
                                           int_width=ctx.int_width,
                                           real_width=ctx.real_width))
        _e = lower_expr(_a, ctx)
        call_args.append(CppF2CArg(inner=_e or CppLiteral(value="0"),
                                   int_width=ctx.int_width,
                                   real_width=ctx.real_width))
    if _pos is not None and _pos >= len(visible):
        _obj = lower_expr(expr.target, ctx)
        if _obj is not None:
            call_args.append(CppF2CArg(inner=_obj,
                                       int_width=ctx.int_width,
                                       real_width=ctx.real_width))
    return _CFPC(
        ptr_expr=CppMemberAccess(target=target,
                                 member=_safe_ident(expr.member),
                                 via_pointer=_via),
        return_type=ret_type,
        # The cast's parameter list is the call's OWN slots: a zero-argument
        # reference casts to ``void(*)()``, not ``void(*)(void*)`` (the
        # historical ``max(..., 1)`` was right only for the dummies-are-void*
        # statement path, which always has the object or a real actual).
        n_args=len(call_args),
        call_args=call_args)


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
        from src.hir.callee_sig import callee_signature as _calsig4
        params = (_calsig4(ctx, target) or {}).get("params", [])
        if params:
            params = without_passed_object(
                params, passed_object_dummy(binding, params))
        actuals = _reorder_call_args(actuals, expr.keyword_args, params, ctx,
                                     target)
    # An INHERITED binding (EXTENDS, F2018 7.5.1) is declared on the PARENT
    # type, so the passed object is the child's parent component — the same
    # chain the ordinary member path spells, recorded by the typer when it
    # resolved the binding through the EXTENDS walk.  Passing the child itself
    # asked for a member the child's struct does not declare
    # (``struct c2 has no member named 'test'``).
    obj = expr.target
    _chain = getattr(expr, 'inherited_chain', None) or []
    if _chain and obj is not None:
        # Build the chain in the HIR, not in CppIR: the passed-object slot is
        # an actual argument, and every actual is lowered by the same path —
        # so the parent component is expressed the way the source would have
        # written it (``t2%p2``) rather than pre-rendered here.
        from src.hir.nodes import HirMemberAccess as _HirMA, \
            HirVariable as _HirVar
        from src.cpp_ir.cpp_types import \
            is_scalar_descriptor_type as _is_sd
        _inner = obj
        for _parent in _chain:
            _ma = _HirMA(target=_inner, member=_parent)
            # The FIRST link leaves the object the reference was written on,
            # so it takes that object's access operator.  The typer records
            # it on the original node (``via_pointer``: the object IS a
            # scalar descriptor, reached as ``->``), but this node is minted
            # HERE — after the typer ran — so the flag must be carried over
            # explicitly.  Without it ``vec_elem%get_value`` (an INHERITED
            # binding of an ALLOCATABLE component) emitted
            # ``vec_elem.gfc_cont_elem_t``, a member lookup on
            # ``f2c::scalar_ptr<...>`` (measured: gap_dg_class_63).
            _ma.via_pointer = bool(getattr(expr, 'via_pointer', False)) \
                if _inner is obj else False
            # The synthesized access carries no semantic type of its own; it
            # is a plain COMPONENT of a structure this conversion declared,
            # so the declared member type is its type — the same table the
            # typer filled (``ctx.struct_members``).
            _inner_name = getattr(_inner, 'name', '') or getattr(
                _inner, 'member', '')
            _info = (ctx.struct_members or {}).get(
                (_inner_name or '').lower(), {}).get(_parent)
            if _info:
                _ma.cpp_type = _info[0]
            # The access OPERATOR is the DECLARED STORAGE of the object the
            # chain starts from: when that object is a scalar descriptor
            # (``class(t), pointer :: p`` → ``f2c::scalar_ptr<t>``) the
            # parent component is reached ``p->parent``, never ``p.parent``
            # (C++ looks the member up in the wrapper's own type first).
            # ``ExprTypeResolutionPass._note_descriptor_reach`` states the
            # same rule for the parsed nodes it visits; these nodes are
            # minted here, after it ran, so the answer rides along from the
            # same two authorities it reads — the recorded DECLARED type of a
            # member chain, and the symbol table for a name.
            if _inner is obj:
                if isinstance(_inner, _HirMA):
                    _decl = getattr(_inner, 'declared_cpp_type', None)
                elif isinstance(_inner, _HirVar):
                    _sym = ctx.global_symbols.get(
                        (_inner.name or '').lower())
                    _decl = getattr(_sym, 'cpp_type', None)
                else:
                    _decl = None
                if _is_sd(_decl):
                    _ma.via_pointer = True
            _inner = _ma
        # F2018 15.5.2.4: the dummy is associated with the WHOLE actual, so
        # the descriptor's DYNAMIC TYPE is the actual's — the parent part is
        # only what its ADDRESS designates.  The chain above projects that
        # address, and the ABI wrapper would then take the tag from the
        # projected part's own C++ type, which is the PARENT: the dispatch
        # found the parent's implementor where the reference finds the
        # child's (measured: gap_dg_typebound_proc_35's ``t2 % test(2.)``,
        # whose ``square`` must be ``C2_square``, not ``P2_square``).  The
        # actual's own type is recorded on the outermost link so the wrapper
        # can state the two parts separately.
        from src.type_mapping import poly_tag_for_cpp_type as _ptfc
        _own_t = getattr(getattr(expr, 'target', None), 'cpp_type', None)
        _own_tag = _ptfc(_own_t) if _own_t is not None else None
        if _own_tag is not None:
            _inner.parent_view_tag = _own_tag[0]
        obj = _inner
    args = _bound_call_args(binding, target, obj, actuals, ctx)
    return _lower_user_call(target, args, ctx, node=expr,
                            declaring_module=_declaring_module(expr, ctx))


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


def _complex_part_member(expr: HirMemberAccess,
                         ctx: LowerContext) -> Optional[CppExpression]:
    """``z%re`` / ``z%im`` on a COMPLEX object, as the runtime's field.

    F2018 R917: the designator selects the real or imaginary COMPONENT of a
    COMPLEX.  The runtime COMPLEX types store those parts as ``r`` / ``i``
    (``runtime/common.h``), so the emitted C++ is a member access on the
    runtime field — the Fortran spelling ``re``/``im`` names no such member.
    Which member and which types are COMPLEX is decided from
    ``src.intrinsics`` (the authority the type pass reads for the same
    answer), and the TARGET's resolved type is what says the object is a
    complex at all, so a derived type that happens to declare a component
    named ``re`` reaches the ordinary member path above.

    ``None`` for anything that is not a complex-part designator.
    """
    from src.intrinsics import COMPLEX_PART_FIELDS
    member = (expr.member or "").lower()
    field_name = COMPLEX_PART_FIELDS.get(member)
    if field_name is None:
        return None
    target_type = getattr(expr.target, 'cpp_type', None)
    if target_type is None:
        return None
    from src.hir.owning import descriptor_element_type
    base = descriptor_element_type(target_type) or target_type
    # A SECTION base (``c(2:n,:)%re``) denotes the section itself, not one
    # element: the reference's own resolved type already says so (an ARRAY of
    # the component type), so the view is built from the SECTION rather than
    # emitting a member of a slice.  The rangeness test is the one
    # ``HirArrayRef.indices`` documents.
    _tgt = expr.target
    _target_is_section = (
        _tgt is not None and hasattr(_tgt, 'indices')
        and any(isinstance(i, (list, tuple))
                for i in (getattr(_tgt, 'indices', None) or [])))
    # ``is_bare_c_array`` (not the raw flag) is what has no ``flat_elem`` for
    # the view to walk: an implied-shape PARAMETER array still carries
    # ``is_c_array`` from the ``(*)`` placeholder while this node's cached
    # type predates ParamCollectPass's extent, and the declaration it is
    # emitted from is the ordinary inline container.
    from src.type_mapping import is_bare_c_array
    if (isinstance(base, _CAT) and not is_bare_c_array(base)) \
            or _target_is_section:
        # A WHOLE-ARRAY part reference: an elementwise view over the base's
        # components, exactly the shape a derived-type whole-array part
        # reference lowers to (``part_ref`` with an accessor lambda) — here
        # the accessor returns the runtime COMPLEX's own field.
        elem = base.element_type if isinstance(base, _CAT) else base
        if not is_complex_cpp_type(elem):
            return None
        target = lower_expr(expr.target, ctx)
        if target is None:
            return None
        return CppFunctionCall(
            name=_rn("PART_REF"),
            args=[
                target,
                CppLambdaExpr(
                    capture="&",
                    params=["auto& _e"],
                    body=CppMemberAccess(
                        target=CppLiteral(value="_e"), member=field_name),
                    return_type="auto&",
                ),
            ],
            is_intrinsic=True,
        )
    if not is_complex_cpp_type(base):
        return None
    target = lower_expr(expr.target, ctx)
    if target is None:
        return None
    return CppMemberAccess(target=target, member=field_name)


def _lower_member_access(expr: HirMemberAccess,
                         ctx: LowerContext) -> Optional[CppExpression]:
    """Convert HirMemberAccess to CppMemberAccess, or None on failure."""
    _inquiry = _type_param_inquiry_literal(expr)
    if _inquiry is not None:
        return _inquiry
    _part = _complex_part_member(expr, ctx)
    if _part is not None:
        return _part
    # A type-bound procedure reference ``o%name(...)`` is a CALL of the bound
    # procedure with the object as its passed-object argument — not a member
    # access at all (the name is not a struct field).  Resolve it against the
    # declared type's binding table before anything else looks at the member.
    _bound = _type_bound_binding(expr, ctx)
    if _bound is not None:
        # A reference through a POLYMORPHIC object resolves on its DYNAMIC
        # type (F2018 15.5.2.4) unless the binding is NON_OVERRIDABLE; a
        # DEFERRED binding has no static target at all.  One builder answers
        # both — and the same one the CALL-statement form uses, so the two
        # spellings of one construct cannot differ.
        from src.lowering.call_hir import (
            _dispatches_dynamically as _ddyn,
            _lower_bound_dispatch as _ldbc,
            _reject_deferred_bound_call as _rdbc)
        from src.hir.nodes import HirExpr as _HirExprD
        if bound_target(_bound, expr) and not _ddyn(
                _bound, getattr(expr, 'target', None), ctx):
            # ── An ELEMENTAL binding called through an ARRAY object ──
            #
            # F2018 15.5.2.4 makes a reference to an elemental procedure with
            # an array actual an ELEMENT-WISE invocation, and the passed
            # object is such an actual: ``flv(:n,1)%get_mass()`` on
            # ``type(t), allocatable :: flv(:,:)`` calls ``get_mass`` once per
            # selected ELEMENT.  This path passed the whole SECTION as the
            # passed object instead, so the callee's scalar ``class(flv_t)``
            # dummy received a rank-2 section descriptor — and the element
            # type resolved to the section's own ``slice_view``, which the
            # polymorphic ALLOCATE then tried to value-initialise
            # (measured: gap_dg_allocate_with_source_6's ``allocate(...,
            # source = phs_config%flv(:n,1)%get_mass())``, "no matching
            # function for call to
            # f2c::fortran_array<flavor_t,2>::slice_view<1>::slice_view()").
            #
            # The expansion is the ONE the free-function elemental path
            # already uses.  Its operands are the passed-object slot
            # ``_bound_call_args`` inserts (a plain ``HirExpr``, which is
            # what ``_elemental_loop_size_expr`` walks) followed by the
            # written actuals, so the two spellings of an elemental call
            # cannot derive their arguments differently.
            _bt = bound_target(_bound, expr)
            from src.lowering.call_hir import _calsig as _calsig_b
            _bsig = _calsig_b(ctx, str(_bt).lower()) or {}
            _bobj = getattr(expr, 'target', None)
            if _bsig.get("is_elemental") and _bobj is not None \
                    and _has_array_expr_arg([_bobj], ctx):
                _bargs = _bound_call_args(
                    _bound, _bt, _bobj,
                    [i for i in (expr.indices or [])
                     if isinstance(i, _HirExprD)], ctx)
                # The expansion walks ``HirExpr`` operands; ``_bound_call_args``
                # hands back the ``HirCallArg`` wrappers the ABI classifier
                # attaches, so the OBJECTS are taken before the shape walk —
                # otherwise ``_elemental_loop_size_expr`` sees no array operand
                # at all and folds the bound to 0, which is how this
                # expansion silently fell back to the scalar call with the
                # whole SECTION as the passed object.
                from src.hir.nodes import HirCallArg as _HirCallArgB
                _bexprs = [a.expr if isinstance(a, _HirCallArgB) else a
                           for a in _bargs]
                return _lower_elemental_expr_call(
                    _bt, _bexprs, ctx, local_name=str(_bt).lower(),
                    abi_args=[getattr(a, 'arg_abi', '') or ''
                              if isinstance(a, _HirCallArgB) else ''
                              for a in _bargs])
            return _bound_call_expr(_bound, expr, ctx)
        _disp = _ldbc(_bound, getattr(expr, 'target', None),
                      [i for i in (expr.indices or [])
                       if isinstance(i, _HirExprD)], ctx,
                      getattr(expr, 'keyword_args', None) or ())
        if _disp is not None:
            return _disp
        _rdbc(_bound, expr)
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
    # An INHERITED component (EXTENDS, F2018 7.5.1): the child object
    # CONTAINS the parent component, and the emitter declares it under the
    # parent's own struct name (``_emit_struct_defs``).  The chain comes from
    # the typer, which recorded the one the struct table answered through, so
    # both sides spell the same nesting.  ``target`` stays a CppExpression:
    # the parent object is reached through the same member spellings a direct
    # component uses.
    #
    # The chain is spelled for the BASE OBJECT, so it applies whatever the
    # reference does to the member: an inherited COMPONENT may carry its own
    # subscripts (``L%next(1)%t1`` — ``next`` is declared on the parent), and
    # those select within the component, after the parent hop.  Skipping the
    # chain for a subscripted reference emitted ``x2.next(1)`` against a
    # struct whose only such member is ``x2.t1.next``.
    _via_ptr = expr.via_pointer
    # ── A COMPONENT of a polymorphic entity ──
    # ``class(t) :: x`` is ``f2c::class_desc<t>`` — the entity's ADDRESS and
    # the token naming its DYNAMIC type (``runtime/f2c_class_desc.h``).  The
    # components ``x%c`` denotes are those of the DECLARED type ``t``
    # (F2018 7.5.1: a polymorphic entity's components are the declared
    # type's), and the declared type's object is what the descriptor
    # designates, never the descriptor itself: ``class_desc`` has no ``c``
    # field and cannot have one, since the dynamic type may be any extension.
    #
    # The reach is therefore the descriptor's ``data``, spelled exactly as the
    # SELECT TYPE prelude spells it (``stmt_hir._dynamic_branch_bind``) — the
    # one place that already had to state "the object behind a polymorphic
    # descriptor".  A branch of that construct binds a TYPED reference over
    # ``data``, so its body never comes here with a descriptor as the target;
    # only a reference OUTSIDE a guarded branch does (``SELECT TYPE``'s
    # ``CLASS DEFAULT`` block, and any use of the declared type's own
    # components) — which is precisely the case that had no spelling of its
    # own (measured: gap_dg_dtio_7's ``class default`` writing ``dtv%name``,
    # emitted as ``_f2c_selsel_dtv_1.name`` against a ``class_desc<person>``).
    from src.hir.owning import member_base_is_polymorphic as _poly_base_q
    if _poly_base_q(expr.target, ctx.global_symbols.get):
        # WHICH object is behind the descriptor is decided by its SHAPE, and
        # the two shapes are different C++ objects:
        #
        #   * a SCALAR ``class_desc<t>`` holds ``t* data`` — the reach is that
        #     pointer (F2018 7.5.1: the components are the DECLARED type's);
        #   * a POLYMORPHIC ARRAY is ``f2c::poly_array<N>`` — a dense buffer
        #     and a tag, with no ``data`` FIELD at all (``data()`` is its
        #     element-count-free storage accessor).  The components of the
        #     elements are read through the DECLARED type's view over that
        #     buffer, which is the same typed view a SELECT TYPE branch binds
        #     and the type the whole-array part reference then walks.
        #
        # Emitting the scalar spelling for both asked ``poly_array`` for a
        # ``data`` FIELD and produced "invalid use of non-static member
        # function" (measured: gap_dg_PR100103's ``bar_p%i``).
        #
        # A SUBSCRIPTED base (``res(1)%x``) is not this case at any rank: the
        # reference denotes ONE element, whose lowered form is already the
        # scalar descriptor (``poly_array::element_as<t>``), so the reach
        # below is that descriptor's ``data`` — exactly the scalar spelling.
        _pt = _member_base_declared_type(expr.target, ctx)
        _el = _pt.element_type if isinstance(_pt, _CAT) else None
        if isinstance(_el, CppTemplateType) and _el.kind == KIND_CLASS_DESC \
                and _el.element_type is not None \
                and getattr(expr, 'part_ref_of_array', False):
            # A whole-array part reference walks the DESCRIPTOR itself: its
            # ``flat_elem`` states the step between elements as the TAG's
            # storage size, which is the only correct one — a polymorphic
            # array whose dynamic type is an extension stores objects larger
            # than the declared type, so a view over ``t`` would read the
            # middle of one object as the next.  ``target`` is left as the
            # descriptor; ``part_ref`` below walks it.
            _via_ptr = False
        else:
            target = CppMemberAccess(target=target, member="data")
            # The reach is a POINTER dereference from here on, whatever the
            # Fortran designator was: the descriptor's ``data`` is what is
            # left.
            _via_ptr = True
    _chain = list(getattr(expr, 'inherited_chain', None) or [])
    _part_ref_here = bool(getattr(expr, 'part_ref_of_array', False))
    if _chain and not _part_ref_here:
        for _i, _parent in enumerate(_chain):
            # The descriptor reach belongs to the FIRST link (the object the
            # chain starts from): ``root%left`` of an ALLOCATABLE ``root``
            # reaches the parent component THROUGH the descriptor and the
            # component itself by value — ``root->bst_base_node_type.left``,
            # not ``root.bst_base_node_type->left`` (measured:
            # gap_dg_recursive_alloc_comp_5).
            target = CppMemberAccess(target=target,
                                     member=_safe_ident(_parent),
                                     via_pointer=(_via_ptr if _i == 0 else False))
            _via_ptr = False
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
        # An INHERITED component of a whole-array part reference
        # (``prev(:)%i`` where ``i`` is ``basetype``'s and the element is
        # ``exttype``) reaches the parent component on the ELEMENT, not on
        # the container: the chain hop belongs INSIDE the accessor lambda,
        # beside the member it leads to.  Placed on ``target`` instead (as
        # the ordinary chain walk does above) it asked the ARRAY for a
        # member named after the parent type (``prev.basetype.i``,
        # "'fortran_array<exttype,1>' has no member named 'basetype'";
        # measured: gap_dg_allocate_with_source_16).  The same containment
        # spelling the emitter uses — ``child.parent.<member>``.
        _acc: CppExpression = CppLiteral(value="_e")
        for _parent in _chain:
            _acc = CppMemberAccess(target=_acc, member=_safe_ident(_parent))
        _view = CppFunctionCall(
            name=_rn("PART_REF"),
            args=[
                target,
                CppLambdaExpr(
                    capture="&",
                    params=["auto& _e"],
                    body=CppMemberAccess(target=_acc, member=_cpp_member),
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
        if not expr.indices:
            return _view
        # A SUBSCRIPTED part reference — ``a%c(k)`` (and the per-position
        # form a WHERE body rewrites to).  WHICH axis the subscript walks is
        # decided by the COMPONENT's own rank (F2018 9.7.2: the part-ref's
        # dimensions are the component's first, then the base's):
        #
        #  * SCALAR component — the only axis is the base's, so the
        #    subscript applies to the VIEW, whose own 1-based
        #    ``operator()`` is that element.  Without this the view was
        #    returned whole and the subscript vanished (measured:
        #    gap_dg_dependency_23's ``tla2l(1:3,1:2)%l`` inside WHERE);
        #  * ARRAY component — its own axis leads, so the subscript selects
        #    within the component and the result is still the whole view
        #    (``a%field(2)`` of a rank-1 base is the rank-1 array
        #    ``[a(1)%field(2), a(2)%field(2)]`` — gap_dg_pr19928-2, where
        #    gfortran's ``sum(a%field(2))`` is 304, not the 1015 an
        #    element-of-the-base reading would give).
        #
        # ``ExprTypeResolutionPass`` records which of the two this reference
        # is, from the component's DECLARED type; a reference it did not
        # classify keeps the view-subscript reading.
        _vi = [lower_expr(i, ctx) for i in expr.indices
               if not isinstance(i, (list, tuple))]
        _vi_ok = [e for e in _vi if e is not None]
        if getattr(expr, 'part_ref_subscript_in_component', False) \
                and _vi_ok and len(_vi_ok) == len(expr.indices):
            # The subscript rides INSIDE the accessor, which the view calls
            # once per element — so writing the source expression there
            # would evaluate it once per element, where Fortran evaluates a
            # subscript once per statement (measured: gfortran's PR19928
            # expects ``foo(calls)`` to run once, and the per-element form
            # ran it twice -> ``calls != 1``).  Each index is therefore
            # hoisted into a temporary declared ahead of the statement by
            # the same pending-prelude mechanism the CHARACTER-result
            # temporaries use.
            _idx: List[CppExpression] = []
            for _e in _vi_ok:
                _n = ctx.part_ref_idx_counter
                ctx.part_ref_idx_counter = _n + 1
                _tmp = f"_f2c_pr_idx_{_n}"
                ctx.pending_char_ret.append((
                    _tmp,
                    CppFundamentalType(int_type_name(ctx.int_width),
                                       ctx.int_width),
                    None, _e))
                _idx.append(CppVariableRef(name=_tmp))
            return CppFunctionCall(
                name=_rn("PART_REF"),
                args=[target,
                      CppLambdaExpr(
                          capture="&", params=["auto& _e"],
                          body=CppMemberAccess(
                              target=CppLiteral(value="_e"),
                              member=_cpp_member, indices=_idx),
                          return_type="auto&")],
                is_intrinsic=True)
        if len(_vi) == len(expr.indices) and all(
                _e is not None for _e in _vi):
            return CppFunctionCall(
                name=_view.render(),
                args=[_e for _e in _vi if _e is not None],
                is_intrinsic=True)
    # A CALL through a derived type's procedure-POINTER component, written as
    # an expression: ``n%my_f_ptr(x)`` / ``NewType(2)%my_f_ptr(3.0)``.  The
    # parser records the reference as a member access carrying subscripts —
    # the same node shape as ``n%arr(i)`` — but the member is a ``void*``
    # CODE ADDRESS (F2018 R741), not a container, so indexing it is a
    # compile error ("expression cannot be used as a function").  Read the
    # declaration from the type's own procedure-component table, the same
    # authority ``call_hir._lower_component_call`` reads for the statement
    # form, and spell the call the same way (``CppFunctionPtrCall`` over the
    # component).
    _pc = _proc_component_call(expr, ctx)
    if _pc is not None:
        return _pc
    # A SUBSCRIPTED whole-array part reference — ``b%array%n(k)``, and the
    # associate name bound to it.  The base is an ARRAY, so ``b%array%n``
    # denotes an ARRAY of the component (F2018 9.7.2) and the subscript
    # selects one of ITS ELEMENTS.  Reading it as a member subscript asked
    # the CONTAINER for the component (``b.array.n(k)``: "farrs has no member
    # named 'n'").  The part-reference view already answers element access
    # with its own Fortran 1-based ``operator()``, so the statement keeps the
    # shape the source has.
    #
    # The subscript list is the COMPONENT's, entire.  F2018 C928 allows at
    # most one part-ref of nonzero rank, and here it is the component that
    # keeps its rank while the base's is reduced to zero, so every subscript
    # written belongs to the component — a rank-2 component takes
    # ``s%a(1,1)`` and yields a rank-2 array over the base (measured:
    # gap_dg_aliasing_dummy_4's ``call test_sub(s%a(1,1), 1000)``, which read
    # the base container's ``a`` member).  Ranged subscripts still keep the
    # member path: the view walks the base's flat order, so it cannot carry a
    # section of a component.
    _pr_idx = [i for i in expr.indices
               if not isinstance(i, (list, tuple))]
    if _pr_idx and len(_pr_idx) == len(expr.indices) \
            and _is_array_designator(expr.target, ctx):
        _comp_is_array = _member_is_array_member(
            ctx, expr.target, expr.member)
        _idx_list = [lower_expr(i, ctx) for i in _pr_idx]
        if _comp_is_array and all(_e is not None for _e in _idx_list):
            _idx_ok = [e for e in _idx_list if e is not None]
            # The COMPONENT is itself an array, so which part-ref owns the
            # subscript is not free: F2018 9.7.2 (C927/C928) forbids two
            # part-refs with nonzero rank, so a legal data-ref has exactly
            # one — and here the base keeps its rank while the component's is
            # reduced.  ``c%b(1)`` over ``type(dt) :: c(:)`` with ``b(2)`` in
            # dt is therefore [c(1)%b(1), c(2)%b(1), ...]: the subscript
            # selects within EACH element's component, and the result is
            # still an array over the base.  Applying it to the VIEW instead
            # selected the base's element and left the component whole, so
            # ``c%b(1)`` read as the rank-1 array ``c(1)%b`` — the comparison
            # then elementized over two values and reported a difference that
            # does not exist (measured:
            # gap_dg_char_array_structure_constructor's
            # ``any(c%b(1) /= "abcd")``).  The subscript rides in the
            # accessor, which is where per-element projection belongs.
            return CppFunctionCall(
                name=_rn("PART_REF"),
                args=[target,
                      CppLambdaExpr(
                          capture="&", params=["auto& _e"],
                          body=CppMemberAccess(
                              target=CppLiteral(value="_e"),
                              member=_cpp_member,
                              indices=_idx_ok),
                          return_type="auto&")],
                is_intrinsic=True)
        if len(_idx_list) == 1 and _idx_list[0] is not None:
            _one_idx: CppExpression = _idx_list[0]
            _view = CppFunctionCall(
                name=_rn("PART_REF"),
                args=[target,
                      CppLambdaExpr(capture="&", params=["auto& _e"],
                                    body=CppMemberAccess(
                                        target=CppLiteral(value="_e"),
                                        member=_cpp_member),
                                    return_type="auto&")],
                is_intrinsic=True)
            return CppFunctionCall(name=_view.render(),
                                   args=[_one_idx], is_intrinsic=True)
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
            # A VECTOR SUBSCRIPT BESIDE A TRIPLET — ``t%d(:,[1,2,3,5])``.
            # The member chain is the same ARRAY the plain ``a(:,[...])``
            # spelling names, so the construct is the same one and takes the
            # same answer: ``_mixed_vector_selectors`` states it once (a
            # vector subscript denotes a SET of positions, F2018 9.5.3.3, so
            # the result is the gather, never a section), and the member
            # reference is simply its base.  Reading the range spelling
            # first built a section HANDLE over the member and handed the
            # constructor in as a subscript — a call the container has no
            # operator for (measured: gap_dg_dependency_25's
            # ``Table%RealData(:,[1,2,3,5])``, "no match for call to
            # (f2c::fortran_array<float, 2>) (f2c::all_bound&,
            # f2c::arr<int,1>&)").  The member is spelled the same way the
            # returns below spell it, so the gather's base cannot differ from
            # the section's.
            from src.hir.nodes import HirArrayRef as _HARmv
            _mv = _mixed_vector_selectors(
                _HARmv(name="", indices=list(expr.indices)),
                CppMemberAccess(target=target, member=_cpp_member,
                                via_pointer=_via_ptr),
                ctx)
            if _mv is not None:
                return CppFunctionCall(
                    name=_vs_helper_name(ctx),
                    args=[CppMemberAccess(target=target,
                                          member=_cpp_member,
                                          via_pointer=_via_ptr)] + _mv)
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
                    # An ELIDED upper bound (``vc(2:)``) stays EMPTY: the
                    # renderer turns it into the open-form tag the array
                    # resolves against its own extent.  Defaulting it to the
                    # lower bound (or to 1) turned ``2:`` into the empty
                    # section ``{2, 1}`` (gap_dg_deferred_type_component_3's
                    # ``this%vc(2:)(2:3)``).
                    _hi = (lower_expr(i[1], ctx)
                           if len(i) > 1 and i[1] is not None else None)
                    slices.append(CppSliceRange(
                        lo=(_lo.render() if _lo is not None else ""),
                        hi=(_hi.render() if _hi is not None else "")))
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
            # out as ``e.arr({1, 3})`` before.  ``_via_ptr`` (not the HIR flag)
            # is what the returns below use, so it is also what this one must
            # read: a polymorphic descriptor's ``data`` reach is a pointer
            # whatever the Fortran designator was (see the top of this
            # function).
            _base_op = "->" if _via_ptr else "."
            return CppSliceRef(
                name=f"{target.render()}{_base_op}{_cpp_member}", slices=slices)
        # A subscript that lowers to nothing cannot be emitted; the
        # member-access chain then keeps only the subscripts it rendered.
        idxs: List[CppExpression] = [
            _i for _i in (lower_expr(i, ctx) for i in expr.indices)
            if _i is not None]
        if len(idxs) == len(expr.indices):
            # A VECTOR SUBSCRIPT (F2018 9.5.3.3) selects elements by a LIST,
            # so the reference is a GATHER, not an element read — the same
            # rule the plain ``a(idx)`` path states through
            # ``_index_is_array_valued`` on the subscript's own typed HIR.
            # Applying every subscript as an ELEMENT selector handed the
            # member container an ``arr<f2c_i4,1>`` where its ``operator()``
            # takes an int (measured: gap_dg_derived_comp_array_ref_5's
            # ``v1%coords((/i+1, i, i-1/))``, "no match for call to
            # '(farrs<float,3,1>) (arr<int,1>)'").  The gather helper takes
            # the base first, so the member reference is built on its own.
            if any(_index_is_array_valued(i) for i in expr.indices):
                return CppFunctionCall(
                    name=_vs_helper_name(ctx),
                    args=[CppMemberAccess(target=target, member=_cpp_member,
                                          via_pointer=_via_ptr)] + idxs,
                    is_intrinsic=True)
            # Every struct member is a container with a 1-based
            # ``operator()`` (``type_mapping.derived_type_member_to_cpp_member``
            # emits ``farrs`` / ``arr`` / the descriptor mirror), so the
            # member access takes the Fortran subscripts directly.  The
            # 0-based ``a[i-1][j-1]`` branch that used to be here described a
            # raw C-array member, which no longer exists.
            return CppMemberAccess(target=target, member=_cpp_member,
                                   indices=idxs,
                                   via_pointer=_via_ptr)
    return CppMemberAccess(target=target, member=_cpp_member,
                           via_pointer=_via_ptr)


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
    saved_root = ctx._init_root
    ctx.in_initializer = True
    ctx._init_root = True
    try:
        return lower_expr(expr, ctx)
    finally:
        ctx.in_initializer = saved
        ctx._init_root = saved_root


def expr_to_init_str(expr: Optional[HirExpr],
                     ctx: LowerContext,
                     target_type: Optional[CppType] = None) -> Optional[str]:
    """``expr_to_str`` for an expression rendered into ``T name = <here>;``.

    *target_type* is the DECLARED type of the object being initialized.  An
    initializer is one context where the declared type governs conversion of
    the written value (F2018 7.5.1: the initializer's values take the
    declared type), so a sole ac-implied-do whose body yields a different
    element type — ``REAL :: a(10) = [(i, i=1,10)]`` yields INTEGER — is
    materialized as the DECLARED array's element type rather than the
    generator's own.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CATt
    from src.abi.types import type_to_string as _ttst
    from src.hir.nodes import HirArrayConstructor as _HACt, \
        HirImpliedDo as _HIDt
    if isinstance(target_type, _CATt) and target_type.element_type is not None \
            and len(target_type.extents or []) == 1 \
            and isinstance(expr, _HACt) and len(expr.elements or []) == 1 \
            and isinstance(expr.elements[0], _HIDt):
        _own = expr.cpp_type
        _own_name = None
        if isinstance(_own, _CATt) and _own.element_type is not None:
            _own_name = _ttst(_own.element_type)
        _elem, _ename = _value_container_element(target_type.element_type,
                                                 _ttst)
        if _ename != _own_name:
            _ido = lower_expr(expr.elements[0], ctx)
            if _ido is not None:
                return CppTemplateInstantiation(
                    template_name=_rn("ac_values"),
                    template_args=[_ename],
                    ctor_args=[CppFunctionCall(name="std::make_tuple",
                                               args=[_ido])]).render()
    e = lower_as_initializer(expr, ctx)
    if e is None:
        return None
    # An IMPLIED-DO initializer lowers to the ``f2c::ido`` GENERATOR, which
    # has no storage: ``f2c::arr`` takes it through ``operator=`` but has no
    # constructor for it, so ``T name = f2c::ido(...)`` does not compile
    # (measured: ``static f2c::array<f2c_r4> rda = f2c::ido(...)``,
    # gap_dg_host_assoc_function_7).  ``f2c::to_array`` walks the generator
    # into the array value the declaration needs — the same walk
    # ``arr::operator=(implied_do)`` performs.
    e = _materialize_generator_operand(e)
    return e.render()
