"""
Call ABI classifier pass.

Walks all HIR units and classifies each call argument's ABI class,
writing the result into ``HirCallArg.arg_abi``.

After this pass, lowering's ``_lower_hir_call`` can use the pre-classified
``arg_abi`` directly instead of re-deriving it from ctx.global_symbols,
ctx.assumed_char_params, etc.
"""

from __future__ import annotations
import re
from typing import AbstractSet, Any, Dict, List, Optional, Set

from src.symbol_table import ScopedSymbolTable

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.passes.hir_utils import collect_hir_var_names, reached_call_name
from src.cpp_ir.cpp_types import (CppStringType as _CppStringType, CppArrayType,
                                  CppPointerType, CppTemplateType,
                                  KIND_SCALAR_PTR,
                                  is_scalar_descriptor_type,
                                  is_void_cpp_type)
from src.hir.owning import descriptor_element_type
from src.abi.calling import needs_hidden_char_len
from src.hir.call_args import (bound_expr_actuals, call_actual_dummies,
                               proc_component_actuals, struct_name_of_cpp_type,
                               dummy_is_procedure,
                               dummy_uses_class_descriptor,
                               dummy_is_poly_array,
                               dummy_is_unlimited_polymorphic,
                               passed_object_index, without_passed_object)
from src.hir.bindings import (build_struct_bindings,
                              build_struct_proc_components)
from src.hir.iface_dummies import interface_dummy_list
from src.hir.iface_dummies import dummy_decl_is_unlimited_polymorphic
from src.hir.keyword_args import associate_actuals
from src.hir.entries import entry_names_of
from src.hir.nodes import (
    HirUnit, HirCall, HirCallArg,
    HirFunctionCall, HirExpr, HirVariable, HirLiteral,
    HirArrayRef, HirStmt, hir_expr_positions,
    HirMemberAccess, HirSubstringRef,
    # A declaration's symbols are a WRAPPER field, so ``hir_expr_positions``
    # reaches nothing inside them; the initializer / dimension expressions
    # they hold (and the call sites written there) are asked through this,
    # the same helper ``hir.call_counts`` reads.
    hir_declaration_exprs,
    # The shared authority for "which attributes hold a statement body" —
    # the expression side now goes through ``hir_expr_positions`` instead of
    # a flat attribute tuple (see ``_classify_stmt``).
    CONSTRUCT_BODY_ATTRS,
)

def _poly_dummy_is_assumed_rank(dummy: Any) -> bool:
    """Whether an unlimited-polymorphic dummy is ``dimension(..)``.

    Its OWN declaration states no rank (F2018 8.5.8.7), so the slot it binds
    is the rank-erased descriptor whatever the actual's shape is — including
    a scalar, whose rank-0 descriptor is still the ARRAY form.
    """
    from src.cpp_ir.cpp_types import CppArrayType
    t = getattr(dummy, 'cpp_type', None)
    # ``cpp_type`` is asked with a default because a dummy of an INTERFACE
    # has a shape and not necessarily a type; once the value IS a
    # ``CppArrayType``, the attribute is the class's own and is read
    # directly — a default there hides a field that moved.
    return isinstance(t, CppArrayType) and t.is_assumed_rank


def _poly_dummy_rank(dummy: Any) -> int:
    """The rank of an unlimited-polymorphic dummy (0 for a SCALAR one).

    An ASSUMED-RANK dummy (``class(*), dimension(..)``) states no rank of its
    own — the ACTUAL's is used, read at run time from the descriptor header
    (F2018 8.5.8.7).  Answering 1 for it (which ``len(extents) or 1`` does,
    since an assumed-rank type carries no extents) told every call site to
    build a RANK-1 descriptor, so a SCALAR actual was handed to the
    array-valued builder and its by-value result was read as an array
    (measured: gap_dg_assumed_rank_21's ``sel_rank3(get_tuple(x))``, whose
    ``tuple`` result produced "'const struct tuple' has no member named
    'data'").  Zero here states the truth: the rank is not known at the call
    site, so the ACTUAL's own shape decides how it crosses.
    """
    from src.cpp_ir.cpp_types import CppArrayType
    t = getattr(dummy, 'cpp_type', None)
    if isinstance(t, CppArrayType):
        if t.is_assumed_rank:
            return 0
        return len(t.extents) or 1
    return 0


def _is_finite_poly_element(expr: Any, gs: Any) -> bool:
    """Whether *expr* is an ELEMENT of a finite polymorphic array.

    ``v(i)`` on ``class(t) :: v(:)`` denotes one element whose dynamic type is
    the array's (F2018 7.3.2.2) and whose declared type is ``t``.  The
    lowering spells that as the scalar descriptor ``class_desc<t>``, so the
    call site must treat the actual as a descriptor — see the ABI decision in
    ``_classify_calls``.

    Asked of the DECLARATION (the base's resolved type), never of a name or
    of the expression's own value type: the value type is ``t`` — that is
    exactly what a monomorphic dummy wants and exactly what hides the
    descriptor.
    """
    from src.hir.nodes import HirArrayRef
    from src.cpp_ir.cpp_types import CppArrayType, CppTemplateType, \
        KIND_CLASS_DESC
    if not isinstance(expr, HirArrayRef):
        return False
    if any(isinstance(ix, (list, tuple)) for ix in (expr.indices or [])):
        return False          # a section, not one element
    if not expr.indices:
        return False
    name = (getattr(expr, 'name', '') or '').lower()
    sym = gs.get(name) if (name and gs is not None) else None
    t = getattr(sym, 'cpp_type', None) if sym is not None else None
    if not isinstance(t, CppArrayType):
        return False
    el = t.element_type
    return isinstance(el, CppTemplateType) and el.kind == KIND_CLASS_DESC


def _is_poly_actual(expr: Any) -> bool:
    """Whether an actual IS the dynamic-type descriptor already (CLASS(*))."""
    from src.cpp_ir.cpp_types import CppArrayType, is_poly_cpp_type
    t = getattr(expr, 'cpp_type', None)
    if isinstance(t, CppArrayType):
        t = t.element_type
    return is_poly_cpp_type(t)


def _is_code_address(t: Any) -> bool:
    """Whether *t* is the ABI's opaque code address (``void*``).

    The single producer of such a type is a procedure-pointer COMPONENT
    (``type_mapping.derived_type_member_to_cpp_member``), so this is the
    structural test for "the value already is a procedure address".
    """
    return (isinstance(t, CppPointerType) and not t.is_function
            and is_void_cpp_type(t.pointee_type))


class CallABIClassifierPass(Pass):
    """Classify call argument ABI onto HirCallArg.arg_abi.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: HirCallArg.arg_abi set on all units)
    """

    name = "call-abi-classifier"
    description = "Classify CALL/function argument ABI (scalar/array/char_star/etc.)"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "callee_signatures",
                          "struct_defs", "external_struct_defs",
                          "assumed_char_returns", "module_rename_map",
                          "iface_param_types"}
    produces: Set[str] = {"hir_units"}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Which callee positions declare a deferred-length CHARACTER
        # ALLOCATABLE dummy, i.e. take the DESCRIPTOR rather than the
        # characters.  Built by ``run`` from ``ctx.callee_signatures`` and
        # read at the deepest classification level, so it is per-instance
        # state rather than a parameter threaded through four signatures
        # (and through every direct caller of them).  Initialized here, not
        # only in ``run``, so a derivation entry point called on its own
        # (``_classify_stmt`` from a unit test) reads an empty index instead
        # of raising — the same reason ``TypeDeclPass`` builds ``_dc`` at
        # construction.
        self._char_desc_index: Dict[str, Set[int]] = {}
        # The PROCEDURE-POINTER components of every declared type, keyed by
        # struct then member name (``hir.bindings.build_struct_proc_components``).
        # Built by ``run``; initialized here for the same reason
        # ``_char_desc_index`` is — a derivation entry point called on its own
        # (``_classify_stmt`` from a unit test) must read an empty table, not
        # raise.
        self._struct_proc_components: Dict[str, Dict[str, Dict[str, Any]]] = {}
        # Names of procedures whose FUNCTION result is CHARACTER*(*) — the
        # authority for "this call's result width is a run-time fact" (see
        # ``_get_char_len``).  Empty off ``run``.
        self._assumed_char_returns: Set[str] = set()
        # Per-unit USE-rename aliases — a name's TYPE is a question about the
        # ENTITY it denotes, and an alias denotes the module's entity.  Held
        # whole (not per unit) because ``_get_char_len`` answers at the
        # deepest level, where the enclosing unit is not a parameter; the
        # current unit's slice is read in ``_classify_unit``.  Empty off
        # ``run``.
        self._module_rename_map: Dict[Any, Dict[str, str]] = {}
        self._unit_renames: Dict[str, str] = {}
        # The callee-slots authority for "what does this actual's DUMMY
        # declare?" — the same reason ``_char_desc_index`` is per-instance
        # state.  Empty off ``run``.
        self._callee_signatures: Dict[str, Any] = {}
        self._struct_bindings: Dict[str, Any] = {}
        # The interface-declared dummy types of a ``PROCEDURE(iface)``
        # callee.  Empty off ``run``, like the tables above.
        self._iface_param_types: Dict[str, Any] = {}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        h_units = ctx.hir_units or []
        gs = ctx.global_symbols
        # ── Callee parameter indexes from CalleeSignaturePass ──
        # ``ctx.callee_signatures`` (produced by CalleeSignaturePass) is the
        # authority for every callee's param list / ENTRY flag; deriving the
        # classification indexes from it avoids re-walking the HIR for the
        # same name→attribute facts (single source of truth, rule 8).
        # Contained (lambda) callees are excluded: only top-level units and
        # ENTRY points participate in ABI classification.  ``all_params``
        # additionally excludes ENTRY params: dummy-arg detection only looks
        # at the unit's own params — behaviour preserved from the original
        # HIR walk.
        callee_signatures = ctx.callee_signatures or {}
        self._callee_signatures = callee_signatures
        # The whole context, for the owner-aware signature lookup below.  A
        # unit test may construct this pass and drive one classify call
        # without ``run``; there the lookup falls back to the flat record,
        # which is the behaviour every reader had before.
        self._ctx = ctx
        # The qualified entries (``module::name``) live BESIDE the flat ones
        # in the one table; the name-keyed scans below must see each
        # procedure once, so they read the flat half only.  Lookups that
        # know which module the CALLER reaches go through
        # ``hir.callee_sig.callee_signature``, which prefers the qualified
        # record — that is what keeps two modules' same-named procedures
        # apart (gap_dg_optional_absent_10).
        callee_signatures = {
            n: sig for n, sig in callee_signatures.items() if '::' not in n}
        self._assumed_char_returns = ctx.assumed_char_returns or set()
        self._module_rename_map = ctx.module_rename_map or {}
        self._struct_bindings = build_struct_bindings(ctx)
        # The PROCEDURE-POINTER components, whose declared interface is the
        # callee's declaration for a call through them (F2018 R741 +
        # 15.4.3.2).  Built from the same type definitions ``bindings`` is,
        # through the one fold both this pass and the lowering read.
        self._struct_proc_components = build_struct_proc_components(
            ctx.struct_defs, getattr(ctx, 'external_struct_defs', None))
        self._iface_param_types = getattr(ctx, 'iface_param_types', None) or {}
        self._char_desc_index = {}
        unit_names = {name for name, sig in callee_signatures.items()
                      if not sig.get("is_contained")}

        # ac_index[callee_name] = set of param indices that are CHARACTER*(*)
        ac_index: Dict[str, set] = {}
        # Also build full character param index (includes fixed-length CHARACTER)
        # char_index[callee_name] = {param_index: declared_char_len}
        char_index: Dict[str, Dict[int, int]] = {}
        # ABI of a deferred-length CHARACTER actual is fixed by the CALLEE's
        # dummy form (gfortran: ``character(:), allocatable`` dummy is
        # ``char** e, size_t* len`` — the DESCRIPTOR; an assumed-length or
        # fixed dummy is ``char* p, size_t len`` — the CHARACTERS).  Recorded
        # per callee/position so the classifier can tell the two apart.
        all_params: Dict[str, set] = {}
        for name, sig in callee_signatures.items():
            params = sig.get("params", [])
            # Indexed for EVERY signature, contained ones included: this
            # answers what shape the dummy is, which is a property of the
            # declaration.  A module's CONTAINS child is called through the
            # ABI from any other unit (only its own host calls it directly),
            # so skipping contained signatures here left a deferred-length
            # CHARACTER dummy unindexed and its actual was passed as the
            # character buffer where the signature expects the descriptor.
            desc_set: Set[int] = {
                i for i, hp in enumerate(params)
                if isinstance(hp.cpp_type, _CppStringType)
                and (hp.cpp_type.deferred and hp.cpp_type.allocatable
                     # A CHARACTER POINTER (``character(:), pointer`` /
                     # ``character(n), pointer``) is the (address, length)
                     # association OBJECT, so its slot carries that object —
                     # the same thing a deferred-length ALLOCATABLE carries.
                     # Read off the one predicate that owns "is this a
                     # scalar descriptor", so the class and the callee's
                     # deref block cannot disagree.
                     or is_scalar_descriptor_type(hp.cpp_type))}
            if desc_set:
                self._char_desc_index[name] = desc_set
            if sig.get("is_contained"):
                continue
            ac_set = {i for i, hp in enumerate(params) if hp.is_assumed_char}
            # A SCALAR CHARACTER dummy owns a hidden string-length slot
            # whenever ``needs_hidden_char_len`` says so — the SAME predicate
            # the callee's signature reserves the slot with — and the actual
            # bound to it must therefore be classified as a CHARACTER rather
            # than as a plain scalar.
            #
            # It is asked here because the slot has to be advertised one way or
            # the other, and the OTHER carrier (``char_param_dict`` below)
            # cannot express this shape: it publishes the declared WIDTH, and a
            # deferred-length dummy (``character(len=:), allocatable``) has a
            # width of 0 — the value it uses for "not a CHARACTER dummy".  Left
            # out, the call site classified such an actual ``scalar`` and passed
            # no hidden length at all while the callee's signature declared one
            # (measured on json_value_module's ``add_to_path`` and the
            # gap_char_dummy_len_slot_in_expr_call reduction).
            #
            # Scalar only: a CHARACTER ARRAY dummy keeps its morphological
            # ``array`` ABI (data pointer) and carries its element length
            # through ``HirCallArg.char_len`` instead, so folding one into this
            # set would re-route it to the ``char_star`` wrapper.
            ac_set |= {
                i for i, hp in enumerate(params)
                if isinstance(hp.cpp_type, _CppStringType)
                and needs_hidden_char_len(hp.is_assumed_char, hp.cpp_type)}
            if ac_set:
                ac_index[name] = ac_set
                _own2 = sig.get('module', '')
                if _own2:
                    from src.hir.callee_sig import qualified_key as _qk3
                    ac_index.setdefault(_qk3(_own2, name), ac_set)
            char_param_dict: Dict[int, int] = {}
            for i, hp in enumerate(params):
                if isinstance(hp.cpp_type, _CppStringType):
                    char_param_dict[i] = hp.cpp_type.length
                elif isinstance(hp.cpp_type, CppArrayType) \
                        and isinstance(hp.cpp_type.element_type, _CppStringType):
                    # CHARACTER array dummy (CHARACTER(n) :: A(m)): the
                    # hidden length slot carries the ELEMENT length (the
                    # Fortran ABI passes a string length after every
                    # CHARACTER argument, array actuals included — see
                    # needs_hidden_char_len).
                    char_param_dict[i] = hp.cpp_type.element_type.length
            if char_param_dict:
                char_index[name] = char_param_dict
                _own = sig.get('module', '')
                if _own:
                    from src.hir.callee_sig import qualified_key as _qk2
                    char_index.setdefault(_qk2(_own, name), char_param_dict)
            # Dummy-arg detection looks at each unit's OWN params — ENTRY
            # params are not included (matches the original HIR walk).
            if not sig.get("is_entry"):
                all_params[name] = {hp.name.lower() for hp in params}

        # Per-instance rather than a parameter: the index is a property of
        # the whole signature set, read only at the deepest level, and
        # threading it through four signatures (and every direct caller of
        # them, including tests) buys nothing.  Same pattern as
        # ``TypeDeclPass._dc``.
        for hu in h_units:
            self._classify_unit(hu, gs, unit_names, all_params, ac_index,
                                char_index)

        return PassResult.success(input_data)

    def _sig_ctx(self) -> Any:
        """The view ``hir.proc_owner`` reads, with the caller's module set.

        ``module_proc_owner`` needs ``parent_unit_name`` to answer a CONTAINS
        procedure's own module, and ``PassContext`` does not model that field
        (the LOWERING context does — ``lower_to_cppir`` sets it per unit).
        Rather than add a field to the shared pass context for one consumer,
        this view delegates everything else to the real context and supplies
        the one datum the classifier tracks itself.
        """
        base = getattr(self, '_ctx', None)
        if base is None:
            return None
        parent = getattr(self, '_parent_unit_name', '')
        if not parent:
            return base

        class _WithParent:
            def __getattr__(self, item: str) -> Any:
                return getattr(base, item)

            parent_unit_name = parent

        return _WithParent()

    def _classify_unit(self, hu: HirUnit, gs: ScopedSymbolTable, unit_names: Set[str],
                       all_params: Dict[str, Set[str]], ac_index: Dict[str, Set[int]],
                       char_index: Dict[str, Dict[int, int]],
                       parent_unit: str = "") -> None:
        # The module a CONTAINS procedure belongs to.  ``hir.proc_owner``
        # answers "which module does this name reach?" from the caller's own
        # module membership FIRST (F2018 11.2.2: a CONTAINS procedure sees its
        # host's siblings), and it needs this to do so — without it the lookup
        # degraded to the flat ``module_proc_map``, whose one-owner-per-name
        # answer is the very ambiguity the qualified signature key exists to
        # remove (measured: gap_dg_optional_absent_10, where ``m_char`` and
        # ``m_int`` each declare ``one``/``one_j4``/… with different dummies).
        self._parent_unit_name = parent_unit
        # Resolve symbols against this unit's own scope (innermost-first) so a
        # same-named variable in an unrelated unit cannot skew the ABI class
        # (flat-table pollution, see scope_nested).
        gs.set_current_unit(hu.name.lower(),
            file_id=hu.file_id or "")
        # The unit's own USE-rename aliases are part of its name resolution
        # (an alias is never a symbol — ``resolve_rename`` / ``_symbol``), so
        # every name lookup that answers a question about a callee must
        # resolve through them or it answers about the local SPELLING.
        self._unit_renames = self._module_rename_map.get(
            (hu.file_id or "", hu.name.lower()), {})
        current_params = {hp.name.lower() for hp in hu.params}
        current_name = hu.name.lower()
        current_entry_names = entry_names_of(hu)
        # Names used as variables in a definitive variable context (DATA
        # targets, assignment targets, I/O list items, ...).  Call-argument
        # positions are excluded: a name appearing ONLY there may be a
        # procedure passed as a dummy argument, not a local variable.
        local_var_refs = collect_hir_var_names(hu.body, include_call_args=False)
        for stmt in hu.body:
            self._classify_stmt(stmt, gs, unit_names, current_params, current_name,
                                all_params, ac_index, char_index,
                                current_entry_names, local_var_refs)

        # Also process contained procedures (module CONTAINS)
        for contained in (hu.contains or []):
            self._classify_unit(contained, gs, unit_names, all_params,
                                ac_index, char_index, parent_unit=hu.name or "")

    def _classify_stmt(self, node: Any, gs: ScopedSymbolTable, unit_names: Set[str],
                          current_params: Set[str], current_name: str,
                          all_params: Dict[str, Set[str]], ac_index: Dict[str, Set[int]],
                          char_index: Dict[str, Dict[int, int]],
                          entry_names: Optional[Set[str]] = None,
                          local_var_refs: AbstractSet[str] = frozenset()) -> None:
        if isinstance(node, (HirCall, HirFunctionCall)):
            # Array-element reference modeled as HirFunctionCall (Fortran
            # ``name(expr)`` ambiguity): not a procedure call — do not
            # classify its "arguments" (same disambiguation as
            # hir_utils.collect_func_calls / _lower_function_call).  Its
            # sub-expressions still recurse below (nested real calls).
            _is_array_ref = False
            if isinstance(node, HirFunctionCall):
                _asym = gs.get(node.name.lower())
                _is_array_ref = _asym is not None and _asym.is_array
            if not _is_array_ref:
                self._classify_call_args(node, gs, unit_names, current_params,
                                         current_name, all_params, ac_index,
                                         char_index, entry_names, local_var_refs)
        elif bound_expr_actuals(node) or proc_component_actuals(
                node, self._struct_proc_components):
            # The EXPRESSION form of an INDIRECT call — a type-bound
            # reference ``x = o%name(a)`` (its ``bound_target`` names the
            # procedure) or a call through a PROCEDURE-POINTER COMPONENT
            # ``res = o%p(a)`` (F2018 R741: the callee is the INTERFACE the
            # component was declared with, so it has no ``bound_target``).
            # Both are HirMemberAccess, not call nodes: the actuals ride on
            # ``indices``, and they are as much a call's actuals as a CALL
            # statement's are — so they take the same classification.  Without
            # this branch an indirect call's actuals carry NO ABI class at
            # all, and the lowering's shape-keyed fallback decides instead of
            # the callee: measured on json-fortran's
            # ``if (json%name_equal(child,name))`` (json_value_module.F90:5845),
            # where ``child`` (``type(json_value), pointer``) was emitted
            # ``f2c_arg(child.data())`` — the address of the temporary holding
            # the POINTER — while the callee's ``p`` is a plain
            # ``type(json_value), intent(in)`` dummy that must receive the
            # TARGET (jf_test_01, jf_test_20); and on
            # gap_dg_proc_ptr_48, whose ``class(t)`` dummy received the
            # object's address where its body reads a ``class_desc``.
            self._classify_call_args(node, gs, unit_names, current_params,
                                     current_name, all_params, ac_index,
                                     char_index, entry_names, local_var_refs)

        # Recurse into children (including ELSE IF chains: each HirElseIf
        # carries its own `body`, so descending into `else_if_blocks` reaches
        # CALL statements nested inside an ELSE IF branch; SELECT CASE
        # branches are reached the same way through `cases` — each HirCase
        # carries its own `body` — and `default_body` holds the CASE DEFAULT
        # block, so CALL statements there are classified too).
        # Through the shared authority (src/hir/nodes.py): a private list here
        # omitted `elsewhere`, so a CHARACTER actual in an ELSEWHERE branch
        # was left unclassified — no hidden length slot — while the count
        # side (call_counts) had the same gap, so the two agreed on a WRONG
        # convention rather than failing to build (round-21 audit, H-2).
        # Bodies: only a STATEMENT owns a statement body.  ``HirImpliedDo``
        # also carries a ``body``, but it holds EXPRESSIONS and is reached
        # through the expression authority below — descending it here as well
        # walked every implied-DO body twice, compounding with nesting depth
        # (2^depth).  That is the same defect class as a53fd4cf: an explicit
        # body loop plus a shared attribute list that already names the
        # attribute.
        if isinstance(node, HirStmt):
            for attr in CONSTRUCT_BODY_ATTRS:
                for s in getattr(node, attr, []) or []:
                    self._classify_stmt(s, gs, unit_names,
                                        current_params, current_name, all_params,
                                        ac_index, char_index, entry_names,
                                        local_var_refs)
        # Expressions: through the class-keyed authority, which asks about
        # THIS node's class instead of probing every name in a flat 44-entry
        # tuple on every node.  The flat sweep cost ~101 builtin calls per
        # node visit (44 getattr + their isinstance) whatever the node's
        # class, and it reached a CALL's arguments twice — once there and
        # once in the ('args','body') loop that used to follow, which
        # ``hir_expr_positions`` already covers (it lists ``args`` for the
        # call classes and ``body`` for HirImpliedDo).
        #
        # Equivalent, not merely faster: the flat tuple's every name is
        # covered by some class's entry (verified against the dataclass
        # fields — the six attributes a class owns but its entry omits —
        # HirCallArg.char_len, HirDataPair.target, HirLiteral.value,
        # HirEquivMember.indices, HirStructureMember.char_len,
        # HirCrayPointerStmt.pairs — all hold int/str/list values, never a
        # HirExpr, so the ``isinstance(ea, HirExpr)`` filter below skipped
        # them before and still does).
        for child in hir_expr_positions(node):
            ea = child.expr if isinstance(child, HirCallArg) else child
            if isinstance(ea, HirExpr):
                self._classify_stmt(ea, gs, unit_names,
                                    current_params, current_name, all_params,
                                    ac_index, char_index, entry_names,
                                    local_var_refs)

        # (`HirAssignment.value` used to be visited by a trailing block here;
        # it is in the shared attribute authority now, and a second visit
        # would be a duplicated walk rather than a second opinion.)

        # A DECLARATION's symbols are a WRAPPER field (``variables``), so the
        # expression authority above returns nothing from them — but a
        # variable's initializer and dimension bounds ARE expression
        # positions, and a call written in one is a call site whose actuals
        # must be classified.  Read through the one helper that owns the
        # question (``hir.nodes.hir_declaration_exprs``), which is also what
        # ``hir.call_counts`` reads, so the declaration's slot count and this
        # classification cannot disagree.
        for child in hir_declaration_exprs(node):
            if isinstance(child, HirExpr):
                self._classify_stmt(child, gs, unit_names,
                                    current_params, current_name, all_params,
                                    ac_index, char_index, entry_names,
                                    local_var_refs)

    def _iface_dummy_at(self, callee_name: str, call: Any, index: int,
                        gs: ScopedSymbolTable) -> Optional[Any]:
        """The INTERFACE's declaration of the dummy this actual binds to.

        Returns ``(dummy_name, declared_type_text, rank)`` or ``None``.

        A call written at a ``PROCEDURE(iface) :: name`` dummy has no
        ``callee_signatures`` entry (no unit defines *name*), so its actuals
        would otherwise be classified against no dummy at all.  The interface
        body IS the callee's declaration (F2018 15.4.3.2), and the interface
        NAME is read from the dummy's own symbol (``proc_interface``, the
        HIR attribute ``PROCEDURE(iface)``) — the same name → fact resolution
        the descriptor-dummy reader uses, never a re-scan of the HIR.  An
        actual written ``dummy=value`` binds to the dummy it NAMES (F2018
        15.5.2.4), so the keyword channel is consulted before position.
        """
        sym = gs.lookup(callee_name) if callee_name else None
        iface = getattr(sym, 'proc_interface', '') if sym is not None else ''
        if not iface:
            return None
        params = self._iface_param_types.get(iface)
        if not params:
            return None
        for (_n, _i) in (getattr(call, 'keyword_args', None) or []):
            if _i == index:
                entry = next((e for e in params if e[0] == str(_n).lower()),
                             None)
                if entry is not None:
                    return entry
                break
        if 0 <= index < len(params):
            return params[index]
        return None

    def _classify_call_args(self, node: Any, gs: ScopedSymbolTable,
                            unit_names: Set[str], current_params: Set[str],
                            current_name: str, all_params: Dict[str, Set[str]],
                            ac_index: Dict[str, Set[int]],
                            char_index: Dict[str, Dict[int, int]],
                            entry_names: Optional[Set[str]],
                            local_var_refs: AbstractSet[str]) -> None:
        """Classify one call's argument ABIs (CALL, function, and the
        expression form of a type-bound call)."""
        # The two SPELLINGS of a reference differ in exactly three places —
        # where the actuals live, which node is the DESIGNATOR, and hence the
        # name the call reaches — and ``hir.call_args.bound_expr_actuals`` is
        # where that is asked.  A call node carries its actuals on ``args``
        # and its designator on ``called_via``; the expression form
        # (``x = o%name(a)``) is a member access whose actuals ride on
        # ``indices`` and which IS the designator.  Everything below is one
        # rule for both.
        _expr_written = bound_expr_actuals(node)
        if _expr_written is not None:
            _written_args: List[Any] = _expr_written
            _via = node
            callee_name = (getattr(node, 'bound_target', '') or '').lower()
            _proc_comp_iface = ''
        else:
            # A call through a PROCEDURE-POINTER COMPONENT (``o%p(a)``,
            # F2018 R741) carries its actuals the same way the type-bound
            # expression form does, but it has no ``bound_target`` — the
            # callee is the interface the COMPONENT was declared with.  Left
            # to the arms below the node fell through as an ordinary member
            # reference and its actuals were never classified at all, so a
            # ``class(t)`` dummy received the object's address where the
            # callee reads the two-word descriptor (measured:
            # gap_dg_proc_ptr_48's ``res = actual%boog()``).
            _pc = proc_component_actuals(node, self._struct_proc_components)
            if _pc is not None:
                _written_args = _pc
                _via = node
                callee_name = ''
                _struct = struct_name_of_cpp_type(
                    getattr(getattr(node, 'target', None), 'cpp_type', None))
                _entry = ((self._struct_proc_components or {})
                          .get(_struct or '', {})
                          .get((getattr(node, 'member', '') or '').lower()))
                _proc_comp_iface = (_entry or {}).get('iface', '')
            else:
                _written_args = list(getattr(node, 'args', None) or [])
                _via = getattr(node, 'called_via', None)
                callee_name = (reached_call_name(node)
                               or (node.name or '').lower())
                _proc_comp_iface = ''
        # The per-position indexes below (``char_index`` / ``ac_index`` /
        # ``_char_desc_index``) are keyed by the PROCEDURE reached, which for a
        # type-bound reference is NOT ``node.name``: that is the BINDING
        # spelling (``o%get_path``, ``o%alias``), and for a GENERIC or renamed
        # binding it is not the procedure's name at all.  A lookup under the
        # binding spelling finds no entry, so every deferred-length CHARACTER
        # actual of such a call was classified against an EMPTY index and
        # crossed as data+len where the callee's declaration says descriptor
        # (measured on json-fortran's ``json%get_path(p, path, found)``, whose
        # binding is ``get_path`` and whose procedure is ``json_get_path``).
        # ``reached_call_name`` is the same authority the signature lookup
        # below already uses, so the two can no longer disagree.
        # The per-name indices below answer "what are this callee's dummies?"
        # — the SAME question the signature does, and equally ambiguous when
        # two modules declare the name.  They are therefore read under the
        # caller's owner first (``hir.callee_sig``), falling back to the flat
        # entry, exactly as ``callee_sig`` does.
        from src.hir.callee_sig import qualified_key as _qk
        _owner_mod = ''
        try:
            from src.hir.callee_sig import _owner as _own_fn
            _owner_mod = _own_fn(self._sig_ctx(), callee_name)
        except Exception:
            _owner_mod = ''
        _qname = _qk(_owner_mod, callee_name) if _owner_mod else ''
        callee_char_dict = ((char_index.get(_qname) if _qname else None)
                            or char_index.get(callee_name, {}))
        ac_set = ((ac_index.get(_qname) if _qname else None)
                  or ac_index.get(callee_name, set()))
        callee_desc_set = (self._char_desc_index or {}).get(
            callee_name, set())
        # The CALLEE the call reaches, which for a type-bound call is not
        # ``node.name`` (that is the BINDING spelling, ``o%assign``): the
        # reachable procedure is the designator's ``bound_target``.  The
        # signature is what says whether that procedure is NATIVE, and hence
        # whether its polymorphic dummies take the descriptor — reading the
        # binding spelling here would find no signature and silently classify
        # every written actual as a plain scalar.
        # The qualified record when the CALLER's module is knowable, the
        # flat one otherwise — ``hir.callee_sig`` owns that decision, and it
        # reads the owner from the scope this pass has already made current
        # (``_classify_unit``) plus the module-membership tables.  Two
        # modules may each declare the callee with different dummies
        # (gap_dg_optional_absent_10), and the flat table keeps only one.
        from src.hir.callee_sig import callee_signature as _calsig
        callee_sig = (_calsig(self._sig_ctx(), callee_name)
                      or self._callee_signatures.get(callee_name))
        # The interface's own DECLARATION of the callee (its dummy list), when
        # the callee is reachable only as an INTERFACE body — a deferred
        # binding with no signature.  ``PassContext`` owns that table, so it is
        # read as a CONTEXT attribute: ``self._sig_ctx()`` is the context view
        # this classifier already reads every other pass field through, and
        # ``requires`` is what promises ``iface_param_types`` exists.  Probing
        # it defensively would state a doubt the pass-metadata contract
        # settles (and the HIR-walker guard treats such a probe as a dead
        # branch on a field no HIR node has).
        _sig_ctx = self._sig_ctx()
        _iface = None if _sig_ctx is None else _sig_ctx.iface_param_types
        dummies = call_actual_dummies(
            node, self._callee_signatures, self._struct_bindings, _iface)
        if _proc_comp_iface:
            # The callee of a call through a PROCEDURE-POINTER COMPONENT has
            # no signature in this conversion: the component's declaration
            # names an INTERFACE, and that body is the callee's declaration
            # (F2018 15.4.3.2) — the same authority ``_callee_param_is_
            # descriptor`` reads for a ``PROCEDURE(iface)`` dummy.
            _pcd = interface_dummy_list(_iface, _proc_comp_iface)
            dummies = [[_pcd[i]] if i < len(_pcd) else []
                       for i in range(len(_written_args))]
        # A type-bound reference with a PASS binding NEVER WRITES the
        # passed-object dummy, and WHICH dummy that is comes from the binding
        # declaration (``PASS(arg-name)``, F2018 R447) — not always its first
        # (``hir.call_args.passed_object_dummy``).  The association is
        # therefore asked of the dummy list AS THE CALL WRITES IT — the
        # declared list with ONLY THAT position removed — and its answer, an
        # index into THAT list (positional or by NAME, F2018 15.5.2.4), is
        # mapped back to the position the callee's DECLARATION holds there,
        # which is the key space the per-position indexes live in.  Assuming
        # the object is the FIRST dummy shifted every actual of a
        # ``PASS(arg)`` binding against its PREDECESSOR's dummy: json-fortran's
        # ``json%get_current_line_from_file_stream(iunit, line)`` (``line``
        # written at 1, declared at 2) passed the deferred-length CHARACTER as
        # data+len, and the callee read a descriptor struct out of the
        # character buffer — the SIGSEGV the whole 016 corpus died of.  The
        # position is the same authority ``call_counts`` sizes the ABI slots
        # from and the lowering inserts the object at.
        _params = [getattr(p, 'name', '')
                   for p in (callee_sig or {}).get("params") or []]
        _k = passed_object_index(_via, self._callee_signatures,
                                 self._struct_bindings, callee_name)
        # Which DUMMY each written actual binds: an actual written
        # ``dummy=value`` binds to the dummy it NAMES (F2018 15.5.2.4), so the
        # actual's POSITION is not the dummy's position.  ``char_index`` /
        # ``_char_desc_index`` are keyed by DUMMY position, so they are asked
        # about ``di``; ``dummies`` (``call_actual_dummies``) is keyed by
        # WRITTEN position — it drops the passed-object dummy a type-bound
        # reference never writes — so it is asked about ``i``.  Positional
        # calls are unaffected: both projections are the identity there.
        _slots = associate_actuals(
            len(_written_args), getattr(node, 'keyword_args', None) or [],
            without_passed_object(_params, _k))
        _slot_of = ({actual: di for di, actual in enumerate(_slots)
                     if actual is not None} if _slots is not None else {})
        for i, a in enumerate(_written_args):
            # The class is written onto the node the LOWERING will read it
            # from: a ``HirCallArg`` slot for a call node, and the actual's own
            # expression node for the expression form, whose ``indices`` hold
            # the expressions themselves — there is no wrapper to stamp there,
            # and every consumer reads the pair duck-typed
            # (``getattr(a, 'arg_abi', '')`` / ``'char_len'``).
            ea = a.expr if isinstance(a, HirCallArg) else a
            # Position among the dummies the reference WRITES -> position in
            # the callee's declared list: everything at or after the
            # passed-object slot is one to the right of it.
            _written = _slot_of.get(i, i)
            di = _written if (_k is None or _written < _k) else _written + 1
            # A written actual bound to a POLYMORPHIC (``class(t)``) dummy
            # crosses as the two-word descriptor, not as the object's address
            # (see ``abi/arg_classes.py`` ``class_descriptor`` and the
            # runtime's ``f2c::class_desc``).  Whether the callee is NATIVE
            # or converted decides only the TAG WORD: a converted callee's
            # dummy IS the descriptor and reads the actual's dynamic type from
            # it, while a native callee is handed a null tag (that word is
            # the compiler's own vtype slot there).
            # The passed-object argument of a TYPE-BOUND call has no written
            # actual to mark here — it is synthesized at lowering, which
            # applies the same rule through the same predicate.
            if any(dummy_uses_class_descriptor(d, callee_sig)
                   for d in (dummies[i] if i < len(dummies) else [])):
                if (callee_sig or {}).get("external_module"):
                    a.arg_abi = "class_descriptor"
                else:
                    a.arg_abi = "class_descriptor_tagged"
                continue
            # An actual bound to a ``CLASS(*)`` dummy (on a CONVERTED callee —
            # both sides f2c-generated) crosses as the tag-carrying
            # descriptor, because the callee's SELECT TYPE reads the value's
            # DYNAMIC type from it (``runtime/f2c_class_desc.h``).  An actual
            # that IS that descriptor already (a ``class(*)`` variable being
            # forwarded) crosses as itself and needs no repacking.
            _poly_dummy = next(
                (d for d in (dummies[i] if i < len(dummies) else [])
                 if dummy_is_unlimited_polymorphic(d)
                 or dummy_is_poly_array(d)), None)
            if _poly_dummy is not None:
                a.arg_abi = "poly_descriptor"
                # The DUMMY's rank decides which descriptor the call site
                # builds: a ``class(*)`` ARRAY dummy takes the array
                # descriptor whatever the actual's own shape reads as (a
                # SECTION's expression type is its element).  Stamped on the
                # same node as ``arg_abi`` (duck-typed by every consumer).
                a.poly_rank = _poly_dummy_rank(_poly_dummy)
                # An ASSUMED-RANK dummy states no rank at all, so the actual's
                # own shape decides — a scalar still crosses as a DESCRIPTOR
                # (of rank 0), never as the scalar ``poly``, because the
                # dummy's C++ slot is the rank-erased ARRAY descriptor.  That
                # is a different fact from the rank, so it rides beside it.
                a.poly_assumed_rank = _poly_dummy_is_assumed_rank(_poly_dummy)
                continue
            # The callee is a PROCEDURE dummy (``PROCEDURE(iface) :: f``):
            # it has no signature of its own, so ``dummies`` is empty and
            # the actuals are bound by the INTERFACE's declarations (F2018
            # 15.4.3.2) — the same rule a declared callee's dummy list
            # states.  Without this the actual was classified against no
            # dummy at all and crossed as a plain scalar into a ``class(*)``
            # dummy, which then read the integer as a descriptor (SIGABRT in
            # ``poly_tag_matches``).
            _iface_entry = self._iface_dummy_at(callee_name, node, i, gs)
            if _iface_entry is not None \
                    and dummy_decl_is_unlimited_polymorphic(_iface_entry[1]):
                a.arg_abi = "poly_descriptor"
                # The interface's declared RANK, for the same reason as above.
                a.poly_rank = _iface_entry[2]
                continue
            declared_char_len = callee_char_dict.get(di, 0)
            # An ELEMENT of a FINITE polymorphic array (``class(t) :: v(:)``,
            # ``v(i)``) lowers to that array's element descriptor
            # (``poly_array::element_as<t>`` — the declared type's tag and
            # the array's dynamic type, F2018 7.3.2.2).  A dummy that is not
            # itself polymorphic associates with the ELEMENT OBJECT, so the
            # slot carries the designated object — the same rule a scalar
            # POINTER/ALLOCATABLE actual follows (``descriptor_arg_object``,
            # which spells ``f2c::target_object``).  Without this the actual
            # crossed as a plain scalar: the callee received the address of
            # the descriptor OBJECT and wrote its first bytes over the tag
            # (measured: gap_dg_class_to_type_2's ``subpr_elem`` loop).
            _dum_i = dummies[i] if i < len(dummies) else []
            if _dum_i \
                    and not any(dummy_uses_class_descriptor(d, callee_sig)
                                or dummy_is_unlimited_polymorphic(d)
                                or dummy_is_poly_array(d)
                                for d in _dum_i) \
                    and _is_finite_poly_element(ea, gs):
                a.arg_abi = "descriptor"
                continue
            a.arg_abi = self._classify_arg(
                ea, di, ac_set, gs, unit_names, current_params, all_params,
                declared_char_len=declared_char_len,
                callee_dummy_is_char_descriptor=di in callee_desc_set,
                current_name=current_name,
                entry_names=entry_names,
                local_var_refs=local_var_refs,
                dummies=dummies[i] if i < len(dummies) else [],
                callee_name=callee_name)
            if a.arg_abi == "char_star" \
                    or (a.arg_abi == "array" and self._is_char_array_arg(ea, gs)) \
                    or (a.arg_abi == "descriptor"
                        and self._is_character_expr(ea, gs)):
                # The Fortran ABI passes a hidden length after every
                # CHARACTER argument — scalars AND whole CHARACTER arrays
                # (element length).  char_star carries it for scalar /
                # element / expression actuals; a whole CHARACTER array
                # actual keeps the morphological ``array`` ABI (data
                # pointer) and carries the element length here — the
                # array branch of wrap_call_arg appends it when char_len
                # > 0.
                #
                # The hidden-length slot is the CALL SITE's obligation and
                # is fixed by the ACTUAL's own type: an implicit-interface
                # call has no interface to check, so it passes each
                # CHARACTER actual by position with its length, regardless
                # of what the defined callee declares for that position.
                # A misaligned CHARACTER actual (shifted past an INTEGER
                # dummy, or surplus beyond the last dummy —
                # gap_misaligned_char_actuals) therefore KEEPS its slot;
                # the callee reads the slot only when it declares a
                # CHARACTER dummy there and harmlessly ignores it
                # otherwise (gfortran: caller pushes all slots, callee
                # reads by its own declared layout).  The callee's
                # declared length is used as the VALUE when the dummy is
                # CHARACTER (declared_char_len > 0), the actual's own
                # semantic length otherwise.
                a.char_len = self._get_char_len(ea, declared_char_len)

    @staticmethod
    def _dummy_declared_external(gs: ScopedSymbolTable, callee_name: str,
                                 dummy: Any) -> bool:
        """Whether the CALLEE's own declaration makes *dummy* a procedure.

        ``INTEGER, EXTERNAL :: f`` (F2018 R802) declares a procedure dummy
        whose INTEGER is its RESULT type, so the parameter carries no
        code-address marker and ``dummy_is_procedure`` (the
        ``procedure(iface)`` spelling) cannot see it.  The role lives in the
        DECLARING unit's own scope — the name is one of its dummies and it is
        marked EXTERNAL — so the question is asked there, by the scoped
        table's own accessor, rather than inferred from the parameter shape.

        Measured: gap_dg_interface_25's ``call recsum(a, b, test1, sumInts)``
        passed ``sumInts`` as a data pointer, so the callee called through the
        address of a variable.
        """
        name = (getattr(dummy, 'name', '') or '').lower()
        if gs is None or not callee_name or not name:
            return False
        sym = gs.lookup_in_unit(callee_name, name)
        return sym is not None and bool(getattr(sym, 'is_external', False))

    def _classify_arg(self, expr: Any, idx: int, ac_set: Set[int],
                       gs: ScopedSymbolTable, unit_names: Set[str],
                       current_params: Set[str], all_params: Dict[str, Set[str]],
                       declared_char_len: int = 0,
                       current_name: str = "",
                       entry_names: Optional[Set[str]] = None,
                       local_var_refs: AbstractSet[str] = frozenset(),
                       callee_dummy_is_char_descriptor: bool = False,
                       dummies: Optional[List[Any]] = None,
                       callee_name: str = "") -> str:
        """Classify a single call argument's ABI."""
        if expr is None:
            return "scalar"

        # A PROCEDURE-POINTER dummy is a POINTER OBJECT of the CALLER (F2018
        # R1512 + 5.3.16), so what crosses its slot is the ADDRESS of the
        # actual's pointer variable — the reference compiler passes
        # ``T (**p)()`` (gfortran dump-tree: ``void s_out (real(kind=4)
        # (*<T685>) () * p)`` / ``*p = ...``).  Inside the callee the
        # prologue binds it by reference, so an association there defines the
        # caller's pointer (15.5.2.4).  Passing the code-address VALUE (the
        # procedure-dummy convention) left the caller's pointer untouched
        # (gap_dg_proc_ptr_6: ``call s_out(ptr2)`` then called address 0).
        #
        # Read from the CALLEE's dummy, never from the actual: the same name
        # crosses by value for a plain procedure dummy and by reference for a
        # pointer one.  Only an actual that IS an object (a pointer variable
        # or a pointer component) can be addressed; anything else keeps the
        # value convention.
        _pos_is_pp = any(getattr(d, 'is_proc_pointer', False)
                         for d in (dummies or []))
        if _pos_is_pp and self._is_pointer_object(expr, gs):
            return "proc_pointer_ref"

        # A scalar descriptor (POINTER/ALLOCATABLE scalar) is checked BEFORE
        # the CHARACTER arm: a deferred-length CHARACTER one would otherwise
        # take ``char_star``, whose wrapper passes the ``data()`` FIELD — for
        # a descriptor that is the (possibly null) character buffer, not the
        # object the callee's ``void*`` receives.  (A non-CHARACTER one
        # reaches the same answer through the general arm below; this
        # placement is what keeps the two consistent, since the CHARACTER
        # arm would otherwise claim it first.)
        #
        # WHICH of the two objects the callee wants is the CALLEE's declared
        # dummy form, not the actual's type: gfortran passes
        # ``character(:), allocatable`` as the descriptor (``char** e,
        # size_t* len``) but an assumed-length/fixed dummy as the CHARACTERS
        # (``char* p, size_t len``).  So a deferred-length CHARACTER actual
        # is ``descriptor`` only when the dummy is one too; against a plain
        # CHARACTER dummy it stays ``char_star`` and forwards its data
        # pointer, which is what the declaration on the other side is built
        # for.  A NON-character descriptor (INTEGER/derived scalar) has no
        # CHARACTER dummy form at all and is always ``descriptor``.
        if isinstance(expr, HirVariable):
            _dsym = gs.get(expr.name.lower())
            _dt = getattr(_dsym, 'cpp_type', None) if _dsym is not None else None
        else:
            # A derived-type COMPONENT (``x%name``) has no name to look up.
            # Its DECLARED type — the object the struct holds — is what
            # ExprTypeResolutionPass records beside the expression's VALUE
            # type, and for a scalar POINTER/ALLOCATABLE component those two
            # differ: the value is the POINTEE, while the object crossing the
            # ABI slot is the descriptor.  Reading ``cpp_type`` here therefore
            # answered "not a descriptor" for exactly the components this arm
            # is about, and the actual crossed as the pointee's address — the
            # callee then bound its descriptor-typed dummy to that object
            # (measured: SIGSEGV in gap_dg_alloc_comp_assign_10's
            # ``u%model = u%design``, where the defined-assignment specific
            # binds ``type(t), intent(in) :: lat2`` and the caller handed it
            # the bytes of a ``tao_lattice_struct`` instead of its address).
            _dt = getattr(expr, 'declared_cpp_type', None) \
                or getattr(expr, 'cpp_type', None)
        if _dt is not None and is_scalar_descriptor_type(_dt):
            if not (isinstance(_dt, _CppStringType) and _dt.deferred):
                return "descriptor"
            if callee_dummy_is_char_descriptor:
                return "descriptor"

        char_abi = self._classify_char_arg(
            expr, idx, ac_set, gs, declared_char_len)
        if char_abi is not None:
            return char_abi

        # Procedure-pointer component (``suites(it)%collect``): the struct
        # member already IS the code address, exactly like a procedure
        # dummy's ``void*`` slot, so it crosses the boundary the same way
        # (``external_dummy``).  Left to fall through, it took the
        # ``literal`` class and was wrapped in ``f2c_arg`` — whose
        # address-of overload handed the callee a ``void**``, i.e. the
        # address of the field instead of the entry point.
        #
        # A member that carries SUBSCRIPTS is a CALL through the component
        # (``o%f(1.,2.)``), not the component itself: its value is the
        # callee's result and crosses like any other value.  Claiming it
        # handed the enclosing call the raw member expression — unwrapped,
        # so the dummy's ``void*`` slot received a REAL (measured:
        # gap_dg_proc_ptr_comp_18/_19).
        if isinstance(expr, HirMemberAccess) \
                and not getattr(expr, 'has_subscript', False) \
                and _is_code_address(expr.cpp_type):
            return "external_dummy"

        # An ARRAY VALUE that is not a plain name — a section
        # (``a(n:1:-1)``), a component section, an array-valued function
        # reference — crosses the ABI as an array, exactly like the named
        # form below.  The trailing "not a HirVariable → literal" rule used
        # to answer for these, which is the class of a scalar temporary with
        # no addressable storage: the callee's ``void*`` then received the
        # VIEW OBJECT's address (or, for a native descriptor section, its
        # data pointer).  For a strided section the data pointer is not the
        # contiguous buffer the dummy's explicit-shape declaration describes,
        # so the callee read parent storage instead of the section (measured:
        # gap_dg_internal_pack_19/20's ``CALL bar(a(n:1:-1), n)`` printed
        # 10 33 0 <garbage> instead of 10 9 8 ...).  Fortran's answer is
        # copy-IN of a non-contiguous section (F2018 15.5.5.2), which the
        # array arm's wrapping already performs.
        #
        # The type comes from the expression's own resolved ``cpp_type``
        # when the typer has already stated it, and otherwise from the
        # expression's SHAPE and the name's declaration — the same two
        # authorities the named arm below uses.  A section reaches this
        # classifier before ExprTypeResolutionPass has always stamped it
        # (measured: the generated call was unchanged by the type-only
        # test), so the shape half is required, not decorative.
        _et = getattr(expr, 'cpp_type', None)
        if isinstance(_et, CppArrayType):
            return "array"
        if isinstance(expr, HirArrayRef):
            _asym = gs.get(expr.name.lower()) if gs is not None else None
            if _asym is not None and _asym.is_array:
                return "array"
        if isinstance(expr, HirSubstringRef):
            # ``a(n:1:-1)`` over an ARRAY name is a SECTION (the stride is
            # on the array, not on a CHARACTER element) — the shape whose
            # copy-in the array arm performs.  A CHARACTER substring is a
            # scalar of the element type and keeps the CHARACTER rules
            # (``_classify_char_arg`` above has already claimed those).
            _ssym = gs.get(expr.name.lower()) if gs is not None else None
            if _ssym is not None and _ssym.is_array:
                return "array"

        # Literal or expression → literal
        if isinstance(expr, HirLiteral) or not isinstance(expr, HirVariable):
            return "literal"

        name = expr.name.lower()
        sym = gs.get(name)
        cur_sym = gs.lookup_current(name)

        # A PROCEDURE POINTER VARIABLE (``procedure(iface), pointer :: f``)
        # holds a code address; passing it on hands over that VALUE, never
        # the address of the variable.  Checked before the EXTERNAL arm: the
        # declaration records BOTH roles (``is_external`` is what makes the
        # name a procedure at all), and only this one says the name has
        # storage of its own whose contents are the address.
        if sym is not None and getattr(sym, 'is_proc_pointer', False):
            return "external_dummy"
        # EXTERNAL function → external_func.  A name THIS scope declares as
        # data is not that function: ``is_external`` is a project-wide answer
        # (some unit's EXTERNAL declaration, or the symbol table's note that
        # the spelling is a procedure somewhere), and Fortran's scoping rule
        # (F2018 19.5.4) makes the local declaration the entity the reference
        # denotes — a PROGRAM's own ``integer :: get_value`` sharing a module
        # procedure's name is an INTEGER, and passing its code address made
        # ``&<module>::get_value`` a function reference where an object was
        # meant (gap_contained_ancestor_var_actual_unwrapped_variant).
        if sym and sym.is_external:
            if name in current_params:
                # Dummy argument that is a function pointer — pass void* directly
                return "external_dummy"
            if cur_sym is not None and not getattr(cur_sym, 'is_external',
                                                   False) \
                    and not getattr(cur_sym, 'proc_interface', ''):
                return "scalar"
            return "external_func"
        # A PROCEDURE dummy (``procedure(iface) :: cb``) forwarded as an
        # ACTUAL argument — ``call consume(cb)``, ``call e%run(cb)`` — is the
        # code address its ``_p_cb`` parameter slot already holds, exactly
        # like the EXTERNAL dummy above.  Both roles are answered by ONE
        # symbol-table predicate (``is_dummy_procedure_symbol``), which is
        # also what ExprTypeResolutionPass types the designator with, so the
        # typing and the ABI can never disagree.  Left to the defaults below
        # the actual took ``scalar`` and was wrapped ``&cb`` — the address of
        # a variable that is never declared in the generated C++ (the param
        # is the opaque ``_p_cb`` slot), so the output did not compile.
        #
        # Checked BEFORE the ``unit_names`` arm: a dummy whose name also
        # names a project procedure is the DUMMY here (Fortran scoping), and
        # that arm would otherwise call it ``scalar`` on the strength of
        # ``cur_sym is not None``.
        # A ``procedure(iface)`` dummy forwarded as an ACTUAL is the code
        # address its own ``_p_`` slot already holds, and so is a plain
        # dummy written where the callee's dummy is a procedure (an
        # ``EXTERNAL`` dummy of this unit, whose symbol the EXTERNAL arm
        # above can miss when the unit's own declaration did not mark it).
        # The DUMMY decides, never the name: the same name is a variable
        # actual for an INTEGER dummy and a code address for a procedure
        # one (F2018 15.5.2.4).
        _code_address_dummy = any(
            dummy_is_procedure(d)
            or self._dummy_declared_external(gs, callee_name, d)
            for d in (dummies or []))
        if gs.is_dummy_procedure_symbol(name):
            return "external_dummy"
        # A CONTAINS child of a PROGRAM or SUBROUTINE is a CLOSURE, and that
        # decides its address BEFORE the EXTERNAL arm below.  The two roles
        # are not exclusive on one symbol: ``gs.is_external`` is a
        # project-wide "this spelling is a procedure somewhere", true for an
        # internal function too, so the arm below answered ``external_func``
        # and the address was taken at a linker symbol of the MANGLED name —
        # a symbol no declaration creates ("'g_' was not declared", measured:
        # gap_dg_pure_formal_proc_4's ``call new(x, g)`` with ``g`` CONTAINS
        # of the main program).  A MODULE procedure is the other CONTAINS
        # child and DOES have a linker symbol; ``is_internal_procedure`` is
        # the predicate that separates them, and it is the same one the arm
        # further down reads.
        if _code_address_dummy and gs.is_internal_procedure(name):
            return "contained_proc"
        # A PROCEDURE POINTER VARIABLE (``procedure(iface), pointer :: p``)
        # written as an actual hands over the code address its storage
        # already holds — like a procedure dummy's slot, and unlike a named
        # procedure, whose address must be TAKEN.  ``&p`` would hand the
        # callee the address of the variable.
        _pp_sym = gs.lookup(name)
        if _pp_sym is not None and getattr(_pp_sym, 'is_proc_pointer', False) \
                and not getattr(_pp_sym, 'is_dummy', False):
            return "external_dummy"
        # A CONTAINS (internal) procedure named where the callee's dummy is a
        # PROCEDURE is a code address whose VALUE lives in the closure, not
        # in a parameter slot and not in a linker symbol.  The caller's own
        # ``_p_`` slot belongs to the CALLER (this unit's own dummy, the arm
        # below), and an internal procedure has no symbol of its own: it is
        # lowered to a C++ lambda, so taking ``&name_`` reaches a linker
        # symbol no scope and no module defines (``'count_cb_' was not
        # declared in this scope``).  Its address is the closure object's
        # own — ``f2c::proc_address`` — which exists only because the lambda
        # captures nothing, so its capture-default must be dropped where the
        # name is handed out.
        #
        # ``is_internal_procedure`` is what separates the two things a
        # CONTAINS child can be: a module procedure IS a linker symbol (the
        # module-mangled one) and keeps the ``external_func`` address below,
        # which is how ``call do_trav(7, named_cb)`` inside a module already
        # worked.  Reading the child's presence instead of its host's kind
        # classified those as closures too, and the emitted ``proc_address``
        # then named a lambda that does not exist.
        if _code_address_dummy and gs.is_internal_procedure(name):
            return "contained_proc"
        if name in current_params and _code_address_dummy:
            return "external_dummy"
        # A NAMED procedure written there has no ``_p_`` slot of its own, so
        # its value is the ADDRESS OF THE PROCEDURE — ``external_func``,
        # whose wrapper takes it at the symbol that DEFINES it (the
        # module-mangled one for a module procedure).  Left to the arms
        # below it took ``scalar`` and was emitted ``&my_cb_``: a symbol no
        # module defines (``gap_generic_dispatch_nonvalue_actual``).
        if _code_address_dummy:
            return "external_func"
        # An INTRINSIC name written as an actual denotes the intrinsic
        # PROCEDURE (F2018 16.9 + 15.5.2.4), so its value is a code address.
        # The resolved TYPE states that role: ``ExprTypeResolutionPass``
        # types a bare intrinsic name with
        # ``type_mapping.procedure_designator_cpp_type``, whose marker
        # (``is_proc_designator``) is what this reads — one authority for
        # "this name's value is an entry point", so the typing and the ABI
        # cannot disagree.  Without this arm the name fell through to
        # ``scalar`` on the strength of the unit-scope symbol the INTRINSIC
        # statement registered, and the call took the address of a variable
        # (measured: gap_dg_specifics_1's
        # ``F2C_ABI_PROC(test_d)(&dacosh_, ...)``).
        _rt = getattr(expr, 'cpp_type', None)
        if isinstance(_rt, CppPointerType) and _rt.is_proc_designator:
            return "external_func"
        if name in unit_names:
            if name == current_name or (entry_names and name in entry_names):
                return "scalar"  # function name in own body → return variable
            # Distinguish variable shadowing from function-as-argument:
            # if the name is declared in this unit's scope, it's a variable ref.
            # Otherwise it's a function being passed as an argument.
            if name in current_params or cur_sym is not None or name in local_var_refs:
                return "scalar"
            return "external_func"

        # Array → array.  `sym` resolved against the current unit's scope
        # (innermost-first), so a same-named array in an unrelated unit cannot
        # misclassify a scalar dummy here.
        if sym and sym.is_array:
            return "array"

        # A scalar whose storage a DESCRIPTOR owns (POINTER/ALLOCATABLE
        # scalar, ``f2c::scalar_ptr<T>`` / the character descriptor) is
        # passed by ADDRESS OF THE DESCRIPTOR.  Its ``data()`` is a FIELD of
        # the object the callee's ``void*`` receives, so wrapping it in
        # ``f2c_arg`` — whose data()-unwrapping overload exists for the array
        # VIEWS — would hand the callee the pointee's address instead of the
        # descriptor's: the callee then reads a struct out of the wrong
        # object.  This is distinct from the F90 POINTER ARRAY, whose
        # descriptor ``f2c::ptr_array`` holds only a data pointer and a size,
        # so unwrapping it to the storage IS what the Fortran
        # sequence-association ABI passes (see
        # f2c_ptr_array.h's descriptor_slice binding).
        if sym is not None and is_scalar_descriptor_type(
                getattr(sym, 'cpp_type', None)):
            return "descriptor"

        # Default: scalar (pass by pointer)
        return "scalar"

    def _classify_char_arg(self, expr: Any, idx: int, ac_set: Set[int],
                           gs: ScopedSymbolTable,
                           declared_char_len: int) -> Optional[str]:
        """Classify a CHARACTER call argument; None when not a char case."""
        # CHARACTER*(*) param → char_star (assumed-length: need hidden len).
        if idx in ac_set:
            # A non-character scalar passed to a CHARACTER*(*) dummy (the
            # NASTRAN "pass 0 for empty string" trick) is ABI-passed as a
            # null data pointer plus a zero hidden length — not a string
            # temporary (see wrap_call_arg "char_star_null").
            if self._is_non_character_arg(expr, gs):
                return "char_star_null"
            return "char_star"
        # Non-assumed CHARACTER param with non-trivial expression
        # (e.g. substring) → char_star (need fstring<N> temporary).
        if declared_char_len > 0 and not isinstance(expr, HirVariable):
            return "char_star"
        # Fixed-length CHARACTER dummy (declared length known): a CHARACTER
        # variable actual also carries a hidden length slot per the Fortran
        # ABI (gfortran passes a string length after every CHARACTER
        # argument — fixed-length or CHARACTER*(*), and CHARACTER arrays
        # carry the ELEMENT length, verified against gfortran dump-tree
        # ``callee(&toktyp, &errtok, &thru, 8, 20, 3)``).  A non-CHARACTER
        # scalar actual keeps the scalar ABI.  The ``char_star`` path
        # lowers a whole CHARACTER array actual to its data pointer
        # (CppDataRef — the same view the array ABI produces) plus the
        # hidden element length, so the two ABIs agree with the callee's
        # reserved slot (needs_hidden_char_len).
        if declared_char_len > 0 \
                and self._is_character_expr(expr, gs):
            return "char_star"
        # A CHARACTER argument passed to a callee whose dummy for this
        # position is not CHARACTER — or beyond the declared dummies —
        # still needs its hidden length parameter: an implicit-interface
        # call passes by position and the ACTUAL's own type fixes the ABI
        # (the caller has no interface to consult).  A misaligned
        # CHARACTER scalar (gap_misaligned_char_actuals) therefore stays
        # char_star; the argument's own type is the authority (not its
        # node kind): a CHARACTER literal carries lit_type ==
        # "CHARACTER", a CHARACTER variable / array element resolves
        # through the symbol table, and any other expression falls back
        # to its resolved HIR type.  A whole CHARACTER ARRAY actual is the
        # one exception: it keeps its morphological ``array`` ABI (data
        # pointer) and carries the hidden element length through
        # ``HirCallArg.char_len`` instead (the array branch of
        # wrap_call_arg appends it — same encoding as char_star, verified
        # against gfortran ``foo(&ifmt, 1)``).
        if declared_char_len <= 0 \
                and not self._is_char_array_arg(expr, gs) \
                and self._is_character_expr(expr, gs):
            return "char_star"
        return None

    @staticmethod
    def _is_char_array_arg(expr: Any, gs: ScopedSymbolTable) -> bool:
        """True when *expr* is a CHARACTER ARRAY variable (not a scalar).

        A whole CHARACTER array actual (incl. assumed-size ``CHARACTER*1
        IFMT(*)``) keeps the ``array`` ABI: it is passed as its data
        pointer, and the Fortran ABI appends the ELEMENT length after it
        (gfortran passes a string length after every CHARACTER argument,
        array actuals included — see needs_hidden_char_len).  The element
        length travels via ``HirCallArg.char_len``; wrap_call_arg's array
        branch appends it, so the call site and the callee's reserved slot
        stay in sync.  The element type is checked too: a non-CHARACTER
        array (e.g. INTEGER) is not a char case.
        """
        if not isinstance(expr, HirVariable):
            return False
        _sym = gs.lookup(expr.name.lower()) if gs is not None else None
        if _sym is None or not bool(getattr(_sym, 'is_array', False)):
            return False
        _ct = getattr(_sym, 'cpp_type', None)
        if _ct is None or not isinstance(_ct, CppArrayType):
            return False
        return isinstance(_ct.element_type, _CppStringType)

    @staticmethod
    def _is_pointer_object(expr: Any, gs: ScopedSymbolTable) -> bool:
        """True when *expr* IS a procedure-pointer OBJECT (has storage).

        A ``procedure(iface), pointer`` variable, or a procedure-pointer
        COMPONENT, is a variable of the caller whose value is a code
        address.  Only such an actual can have its ADDRESS handed to a
        POINTER dummy (``proc_pointer_ref``); a bare procedure name or a
        function reference has no storage to associate (F2018 15.5.2.4
        requires a definable actual there, and the tests that pass one pass
        a pointer variable or a component).
        """
        if isinstance(expr, HirMemberAccess):
            return _is_code_address(getattr(expr, 'cpp_type', None))
        if not isinstance(expr, HirVariable):
            return False
        sym = gs.lookup(expr.name.lower()) if gs is not None else None
        return sym is not None and bool(getattr(sym, 'is_proc_pointer', False))

    @staticmethod
    def _is_character_expr(expr: Any, gs: ScopedSymbolTable) -> bool:
        """True when *expr* is a CHARACTER-typed expression.

        Type authority by node kind: a CHARACTER literal is identified by
        ``lit_type``; named references (variable / array element) resolve
        through the symbol table.  Falls back to the HIR expression's own
        resolved ``cpp_type`` when neither applies.
        """
        if isinstance(expr, HirLiteral):
            return (expr.lit_type or "").upper() == "CHARACTER"
        if isinstance(expr, (HirVariable, HirArrayRef)):
            _sym = gs.lookup(expr.name.lower()) if gs is not None else None
            _ct = getattr(_sym, 'cpp_type', None) if _sym is not None else None
            if _ct is None:
                return False
            from src.cpp_ir.cpp_types import CppArrayType
            if isinstance(_ct, CppArrayType):
                _ct = _ct.element_type
            return isinstance(_ct, _CppStringType)
        _ct = getattr(expr, 'cpp_type', None)
        return _ct is not None and isinstance(_ct, _CppStringType)

    @staticmethod
    def _is_non_character_arg(expr: Any, gs: ScopedSymbolTable) -> bool:
        """Whether the actual argument is definitively NOT a CHARACTER expression.

        Fortran compilers accept a non-character scalar where a
        CHARACTER*(*) dummy is declared (the NASTRAN convention of passing
        an integer 0 for an empty string).  Such an argument must be
        ABI-passed as a null data pointer plus a zero hidden length.
        When the type cannot be determined, returns False to keep the
        default ``char_star`` handling (character expression path).
        """
        if isinstance(expr, HirLiteral):
            return (expr.lit_type or "").upper() not in ("CHARACTER", "HOLLERITH")
        if isinstance(expr, HirVariable):
            sym = gs.get(expr.name.lower()) if gs else None
            if sym is None or getattr(sym, 'is_array', False):
                # Unknown type or array actual — keep the default char_star path.
                return False
            ct = getattr(sym, 'cpp_type', None)
            if ct is None:
                return False
            if isinstance(ct, _CppStringType):
                return False
            ft = (getattr(sym, 'fortran_type', '') or '').upper()
            if ft.startswith("CHARACTER"):
                return False
            return True
        return False

    def _callee_name(self, expr: HirFunctionCall) -> str:
        """The DEFINING name of the procedure *expr* invokes.

        An interface is not the spelling: ``use m, only: alias => f`` makes
        ``alias`` denote ``f``, and the ``assumed_char_returns`` /
        ``callee_signatures`` keys are the DEFINING names (the same resolver
        ``resolve_rename``/``_symbol`` apply everywhere else).  Returning an
        alias would answer "is f's result assumed-length?" about a name no
        key holds, and the actual would silently take the callee's declared
        element width (1) where its runtime buffer width was meant.
        """
        low = (expr.name or '').lower()
        return self._unit_renames.get(low, low)

    def _get_char_len(self, expr: Any, declared_char_len: int = 0) -> int:
        """Get CHARACTER length for a HirExpr.

        Prefers the callee's declared parameter length; falls back to the
        actual argument's **semantic type** length (``HirExpr.cpp_type``,
        filled by ExprTypeResolutionPass).  The semantic type is the
        authority: it resolves variables, array elements, member accesses,
        substrings and call results alike, whereas a symbol-table lookup by
        name only sees the declared type of the name (a derived-type member
        has no symbol to look up, so it would misreport length 0).
        """
        if declared_char_len > 0:
            return declared_char_len
        if isinstance(expr, HirLiteral) and expr.lit_type == "CHARACTER":
            s = str(expr.value)
            if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
                q = s[0]
                inner = s[1:-1]
                inner = inner.replace(q * 2, q)
                return len(inner)
            return len(s)
        if isinstance(expr, HirLiteral) and (expr.lit_type or "").upper() == "HOLLERITH":
            # Hollerith constant passed to a CHARACTER dummy: the byte count
            # (nH...) IS the character length of the resulting string.
            s = str(expr.value)
            m = re.match(r'(\d+)[Hh](.*)', s)
            if m:
                return int(m.group(1))
            return len(s)
        if isinstance(expr, HirFunctionCall) \
                and not getattr(expr, 'is_intrinsic', False) \
                and self._callee_name(expr) in self._assumed_char_returns:
            # A call whose callee returns CHARACTER*(*) — the one shape whose
            # width is a RUN-time fact: the result buffer this call site
            # materialized is what knows it.  The ``cpp_type`` such a node
            # carries is the callee's DECLARED element width instead (length 1
            # for an assumed-length result), so the branch below would report a
            # length the value does not have — measured: ``take(catjoin(x, y))``
            # passed 1 and truncated a 4-character result.  The fact that
            # decides this is the callee's ASSUMED-LENGTH return rather than
            # the node's shape, which is also why an intrinsic (whose result
            # type IS its answer) and an ARRAY ELEMENT (which names no
            # procedure) are both left to the branches that already handle them.
            return 0
        t = getattr(expr, 'cpp_type', None)
        # A CHARACTER scalar POINTER/ALLOCATABLE actual (``character(5),
        # pointer :: p``) is the DESCRIPTOR type (``scalar_ptr<fstring<5>>``);
        # its CHARACTER length is the ELEMENT's, exactly as for a plain
        # variable — the wrapper is the representation, not a different
        # type.  Without looking through it the classification answered 0 and
        # the call site filled the hidden length slot with a runtime
        # ``.len()`` the wrapper does not have (measured:
        # gap_dg_allocate_char_star_scalar_1, gap_dg_value_optional_1).
        # The element is read through the shared owning-descriptor authority,
        # never by probing the type's slots here.
        if isinstance(t, CppTemplateType) and t.kind == KIND_SCALAR_PTR:
            t = descriptor_element_type(t)
        if isinstance(t, _CppStringType):
            ln = getattr(t, 'length', 0)
            if isinstance(ln, int) and ln > 0:
                return ln
        if isinstance(t, CppArrayType) and isinstance(t.element_type, _CppStringType):
            ln = getattr(t.element_type, 'length', 0)
            if isinstance(ln, int) and ln > 0:
                return ln
        return 0
