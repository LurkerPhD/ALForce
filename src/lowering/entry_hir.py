"""
HIR ENTRY point lowering: HirEntry → CppFunction.

Extracted from LowerToCppIRPass._lower_hir_entry
(architecture audit P1-3).

The entry lowering function receives the Pass instance explicitly
to access its lowering and context-building methods.  This is a
transitional pattern — future refactoring will further decouple
these dependencies.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Set

from src.cpp_ir.nodes import (
    CppStatement, CppFunction, CppParam, CppVarDecl,
    CppCommonBlock, CppGlobalVar, CppLabel, CppReturn,
)
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType,
)
from src.cpp_ir.emitter import emit_abi_func_name
from src.passes.infrastructure import PassContext, is_void_cpp_type
from src.abi.mangle import safe_ident as _safe_ident


def lower_entry(pass_inst, hu, entry, ctx: PassContext,
                declared: Dict[str, CppType],
                common_blocks: List[CppCommonBlock],
                equiv_groups: List[list],
                file_static_vars: List[CppGlobalVar],
                file_id: str = ""
                ) -> Optional[CppFunction]:
    """Lower a single ENTRY point to CppFunction.

    Args:
        pass_inst: The LowerToCppIRPass instance (for method access).
        hu: Parent HirUnit.
        entry: HirEntry to lower.
        ctx: Shared PassContext.
        declared: Already-declared variable name → CppType mapping.
        common_blocks: List of CppCommonBlock for this file.
        equiv_groups: EQUIVALENCE groups for this unit.
        file_static_vars: File-level static variables (SAVE hoisting).
        file_id: File identifier for implicit_types lookup.

    Returns:
        CppFunction for the entry point, or None on failure.
    """
    from src.hir.nodes import HirUnitKind, HirDeclaration, HirGoto, HirArithmeticIf

    ename = entry.name.lower()
    body_index = entry.body_index

    # ── Determine return type ──
    is_func = hu.kind == HirUnitKind.FUNCTION
    ret_type = hu.return_type if is_func and hu.return_type else None
    if ret_type is None and is_func:
        gs = getattr(ctx, 'global_symbols', {})
        parent_gs = gs.get(hu.name.lower())
        if parent_gs and not is_void_cpp_type(parent_gs.cpp_type):
            ret_type = parent_gs.cpp_type
        else:
            ret_type = CppFundamentalType("void", 0)
    if ret_type is None:
        ret_type = CppFundamentalType("void", 0)
    if is_func:
        gs = getattr(ctx, 'global_symbols', {})
        gs_sym = gs.get(ename)
        if gs_sym and gs_sym.cpp_type:
            ret_type = gs_sym.cpp_type

    # ── Entry params ──
    entry_params = []
    for hp in entry.params:
        pname = hp.name.lower()
        gs = getattr(ctx, 'global_symbols', {})
        gs_sym = gs.get(pname)
        if gs_sym and gs_sym.cpp_type:
            ptype = gs_sym.cpp_type
            if gs_sym.is_array and gs_sym.dimensions:
                elem = gs_sym.cpp_type
                if not isinstance(elem, CppArrayType):
                    extents = [str(d.upper) if d.upper else "1" for d in gs_sym.dimensions]
                    ptype = CppArrayType(element_type=elem, extents=extents)
        else:
            first = pname[0] if pname else 'i'
            type_name = "f2c_integer" if first in 'ijklmn' else "f2c_real"
            ptype = CppFundamentalType(type_name, ctx.int_width if first in 'ijklmn' else ctx.real_width)
        entry_params.append(CppParam(name=pname, type=ptype, is_void_ptr=True))

    # Pad ENTRY parameters to match max call args
    pass_inst._finalize_params(entry_params, ename, ctx)

    # ── Lower body from entry point onward ──
    entry_body: List[CppStatement] = []
    entry_declared: Dict[str, CppType] = dict(declared)
    saved_entry_return = getattr(pass_inst, '_current_entry_return_name', '')
    pass_inst._current_entry_return_name = ename
    if body_index < 0 or body_index >= len(hu.body):
        body_index = len(hu.body)
    for i in range(body_index, len(hu.body)):
        stmt = hu.body[i]
        result = pass_inst._lower_hir_stmt(stmt, hu, ctx, entry_declared)
        if result:
            if isinstance(result, list):
                entry_body.extend(result)
            else:
                entry_body.append(result)

    # ── Implicit variable declarations for entry body ──
    implicit_types = getattr(ctx, 'implicit_types', {}) or {}
    unit_implicit = implicit_types.get((file_id, hu.name), {})
    existing_var_names = {s.name.lower() for s in entry_body if isinstance(s, CppVarDecl)}

    # Inherit HirDeclaration statements from before entry point
    inherited_decls = []
    inherited_declared: Dict[str, CppType] = {}
    common_names = {m.name.lower() for cb in common_blocks
                    if hasattr(cb, 'members')
                    for m in cb.members if hasattr(m, 'name') and m.name}
    entry_param_names = {hp.name.lower() for hp in entry.params}
    skip_names = common_names | entry_param_names
    for i in range(0, body_index):
        stmt = hu.body[i]
        if isinstance(stmt, HirDeclaration):
            saved_params = getattr(pass_inst, '_current_unit_params', set())
            pass_inst._current_unit_params = set()
            r = pass_inst._lower_hir_decl(stmt, ctx, inherited_declared)
            pass_inst._current_unit_params = saved_params
            if r:
                for d in r:
                    if (isinstance(d, CppVarDecl)
                            and d.name.lower() not in existing_var_names
                            and d.name.lower() not in skip_names):
                        inherited_decls.append(d)
                        existing_var_names.add(d.name.lower())

    # Implicit typing vars
    entry_implicit_decls: List[CppStatement] = []
    entry_param_names_lower = {hp.name.lower() for hp in entry.params}
    parent_func_name = hu.name.lower() if is_func else ""
    gs = getattr(ctx, 'global_symbols', {})
    for vname in unit_implicit:
        if vname.lower() not in existing_var_names and vname.lower() not in entry_param_names_lower:
            gs_sym = gs.get(vname.lower())
            cpp_type = gs_sym.cpp_type if gs_sym else None
            if is_void_cpp_type(cpp_type):
                continue
            if gs_sym and gs_sym.is_array and gs_sym.dimensions:
                extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in gs_sym.dimensions]
                arr_type = CppArrayType(element_type=cpp_type, extents=extents)
                entry_implicit_decls.append(CppVarDecl(
                    name=_safe_ident(vname.lower()), type=arr_type))
            else:
                entry_implicit_decls.append(CppVarDecl(
                    name=_safe_ident(vname.lower()), type=cpp_type, init="{0}"))
            existing_var_names.add(vname.lower())

    # Add parent function's return variable
    if is_func and parent_func_name:
        parent_ret_name = f"{parent_func_name}_"
        if parent_ret_name not in existing_var_names:
            entry_implicit_decls.append(CppVarDecl(
                name=parent_ret_name, type=ret_type, init="{0}"))
            existing_var_names.add(parent_ret_name)

    # Inherit parent params as local variables
    for hp in hu.params:
        pname = hp.name.lower()
        if pname in skip_names or pname in existing_var_names:
            continue
        ptype = hp.cpp_type
        if ptype is None or (hasattr(ptype, 'name') and ptype.name == 'void'):
            gs = getattr(ctx, 'global_symbols', {})
            gs_sym = gs.get(pname)
            if gs_sym and gs_sym.cpp_type:
                ptype = gs_sym.cpp_type
            else:
                first = pname[0] if pname else 'i'
                type_name = "f2c_integer" if first in 'ijklmn' else "f2c_real"
                ptype = CppFundamentalType(type_name, ctx.int_width if first in 'ijklmn' else ctx.real_width)
        entry_implicit_decls.append(CppVarDecl(
            name=_safe_ident(pname), type=ptype, init="{0}"))
        existing_var_names.add(pname)

    # ── Label definitions referenced from entry body ──
    def _scan_goto_targets(stmts, targets):
        for s in stmts:
            if isinstance(s, HirGoto) and s.target_label:
                targets.add(s.target_label)
            if isinstance(s, HirArithmeticIf):
                targets.add(s.neg_label)
                targets.add(s.zero_label)
                targets.add(s.pos_label)
            if hasattr(s, 'body') and isinstance(s.body, list):
                _scan_goto_targets(s.body, targets)
            if hasattr(s, 'then_body') and isinstance(s.then_body, list):
                _scan_goto_targets(s.then_body, targets)
            if hasattr(s, 'else_body') and isinstance(s.else_body, list):
                _scan_goto_targets(s.else_body, targets)

    entry_label_targets = set()
    _scan_goto_targets(entry_body, entry_label_targets)
    entry_hir_targets = set()
    for i in range(body_index, len(hu.body)):
        s = hu.body[i]
        if isinstance(s, HirGoto) and s.target_label:
            entry_hir_targets.add(s.target_label)
        if isinstance(s, HirArithmeticIf):
            entry_hir_targets.add(s.neg_label)
            entry_hir_targets.add(s.zero_label)
            entry_hir_targets.add(s.pos_label)

    label_stmts: List[CppStatement] = []
    all_entry_targets = entry_label_targets | entry_hir_targets
    # For each label referenced by the entry but defined before it,
    # include the label AND all statements that follow it up to the
    # entry point — they are shared code reachable via goto.
    added_label_positions: Set[int] = set()
    for i in range(0, body_index):
        stmt = hu.body[i]
        label = getattr(stmt, 'label', 0)
        if label and label in all_entry_targets:
            if i not in added_label_positions:
                # Include label + all non-declaration statements from
                # this position up to body_index
                for j in range(i, body_index):
                    s = hu.body[j]
                    # Skip HirEntry nodes and already-inherited declarations
                    if type(s).__name__ == 'HirEntry':
                        continue
                    if isinstance(s, HirDeclaration):
                        continue
                    lowered = pass_inst._lower_hir_stmt(s, hu, ctx, entry_declared)
                    if lowered:
                        if isinstance(lowered, list):
                            label_stmts.extend(lowered)
                        else:
                            label_stmts.append(lowered)
                added_label_positions.add(i)

    entry_body = inherited_decls + entry_implicit_decls + entry_body + label_stmts

    # ── Return variable declaration ──
    if is_func:
        ret_var_name = f"{ename}_"
        has_ret_decl = any(isinstance(s, CppVarDecl) and s.name == ret_var_name for s in entry_body)
        if not has_ret_decl:
            entry_body.insert(0, CppVarDecl(name=ret_var_name, type=ret_type))

    # ── EQUIVALENCE aliases ──
    if equiv_groups:
        from src.lowering.equiv_hir import emit_equiv_aliases
        # Reuse _SymtabWrapper from lower_to_cppir — simple dict adapter
        symtab = _make_symtab_wrapper(ctx.global_symbols)
        emit_equiv_aliases(entry_body, equiv_groups, entry_declared,
                           symtab=symtab, int_width=ctx.int_width)

    # ── COMMON refs ──
    from src.lowering.common_hir import build_common_bindings
    entry_skip_names = set()
    for s in entry_body:
        if isinstance(s, CppVarDecl) and s.name:
            entry_skip_names.add(s.name.lower())
    entry_skip_names |= {hp.name.lower() for hp in hu.params}
    entry_skip_names |= {hp.name.lower() for hp in entry.params}
    entry_param_names_all = {hp.name.lower() for hp in entry.params} | {hp.name.lower() for hp in hu.params}
    common_entry_decls, _, _ = build_common_bindings(
        common_blocks, entry_skip_names, entry_param_names_all)
    entry_body = common_entry_decls + entry_body

    # ── Trailing return ──
    if is_func:
        entry_body.append(CppReturn(value=f"_ret_{ename}_"))

    func_name = emit_abi_func_name(ename)

    return CppFunction(
        name=func_name,
        return_type=ret_type,
        params=entry_params,
        body=entry_body,
    )


def _make_symtab_wrapper(d: dict):
    """Minimal symtab adapter for equiv_hir (same as _SymtabWrapper)."""
    class _W:
        __slots__ = ('_d',)
        def __init__(self, d): self._d = d
        def lookup(self, name): return self._d.get(name)
    return _W(d)
