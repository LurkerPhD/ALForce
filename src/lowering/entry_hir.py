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
import re
from typing import Dict, List, Optional, Set, TYPE_CHECKING

from src.cpp_ir.nodes import (
    CppStatement, CppFunction, CppParam, CppVarDecl,
    CppCommonBlock, CppGlobalVar, CppLabel, CppReturn, CppGoto,
)
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppReferenceType,
    is_void_cpp_type,
)
from src.cpp_ir.emitter import emit_abi_func_name

if TYPE_CHECKING:
    from src.passes.infrastructure import PassContext
from src.abi.mangle import safe_ident as _safe_ident


def _collect_var_refs(node, out: Set[str]) -> None:
    """Collect every variable name referenced by a CppIR statement/expression.

    Structured replacement for the old rendered-text substring check
    (audit finding 12): a declaration is 'used' when its exact name appears
    as a variable reference in the body — not when a substring of its name
    happens to occur in the rendered C++ text (e.g. `&temp` containing
    'temp' is a coincidence that could also misfire the other way).

    I/O statements carry some variable names as plain strings instead of
    expression nodes (internal-file targets, IOSTAT vars, NAMELIST members,
    variable unit/record numbers) — those are collected here too so the
    declarations backing them survive the unused-declaration sweep.
    """
    from src.cpp_ir.expressions import (
        CppVariableRef, CppArrayRef, CppFortranArrayRef, CppMemberAccess,
    )
    from src.cpp_ir.nodes import CppWriteStmt, CppReadStmt, CppFor
    import dataclasses
    if node is None:
        return
    if isinstance(node, (CppVariableRef, CppArrayRef, CppFortranArrayRef)):
        if node.name:
            out.add(node.name.lower())
    if isinstance(node, CppFor):
        # DO-loop bounds/step referencing variables (DO i = lo, hi, s) live
        # in the raw init/incr fragment strings ("i = lo", "i += s") — the
        # dataclass walk below skips str fields.  Extract bare identifiers
        # so the declarations backing them survive the unused-declaration
        # sweep (same class as the I/O string fields handled below).
        for _f in ("init", "incr"):
            _v = getattr(node, _f, None)
            if _v:
                for _m in re.finditer(r"[A-Za-z_]\w*", str(_v)):
                    out.add(_m.group(0).lower())
    if isinstance(node, CppMemberAccess) and node.target is not None:
        _collect_var_refs(node.target, out)
    if isinstance(node, (CppWriteStmt, CppReadStmt)):
        # String-typed variable-name fields (skipped by the dataclass walk
        # below, which only descends into non-scalar fields).  internal_file
        # may be "d" or "d(1)" for an array-element target — strip indices.
        for f in ("internal_file", "iostat_var", "unit", "rec", "pos"):
            v = getattr(node, f, None)
            if v:
                _name = str(v).split("(")[0].strip()
                if _name:
                    out.add(_name.lower())
        for vn in (getattr(node, "namelist_vars", None) or []):
            if vn:
                out.add(str(vn).lower())
    if dataclasses.is_dataclass(node) and not isinstance(node, (str, int, float)):
        for f in dataclasses.fields(node):
            v = getattr(node, f.name, None)
            if isinstance(v, list):
                for item in v:
                    _collect_var_refs(item, out)
            elif v is not None and not isinstance(v, (str, int, float, bool)):
                _collect_var_refs(v, out)


def _hir_scan_goto_targets(hir_stmts: list, targets: set,
                           assigned_targets: Optional[Dict[str, Set[int]]] = None):
    """Recursively collect GOTO/alt-return label targets from HIR statements.

    Descends into HirIf (then_body, else_if_blocks, else_body),
    HirDoLoop (body), HirSelectCase (cases), HirArithmeticIf,
    and HirCall alt-return labels.

    An assigned GOTO without a label list (``GOTO var``) carries no explicit
    targets — the possible labels are exactly those ever ASSIGNed to the
    variable, collected by FlowAnalysisPass into ``assigned_targets``
    (var → {label, ...}).  That flow-analysis result is the semantic
    authority for the target set, so it is threaded through here.
    """
    from src.hir.nodes import HirGoto, HirArithmeticIf, HirCall, HirEntry
    for s in hir_stmts:
        if isinstance(s, HirGoto):
            if s.target_label:
                targets.add(s.target_label)
            if s.computed_labels:
                targets.update(s.computed_labels)
            if s.is_assigned and s.label_variable and assigned_targets:
                var_targets = assigned_targets.get(s.label_variable.lower(), set())
                if var_targets:
                    targets.update(var_targets)
        elif isinstance(s, HirArithmeticIf):
            if s.neg_label:
                targets.add(s.neg_label)
            if s.zero_label:
                targets.add(s.zero_label)
            if s.pos_label:
                targets.add(s.pos_label)
        elif isinstance(s, HirCall) and s.alt_return_labels:
            targets.update(s.alt_return_labels)
        if hasattr(s, 'then_body') and isinstance(s.then_body, list):
            _hir_scan_goto_targets(s.then_body, targets, assigned_targets)
        if hasattr(s, 'else_body') and isinstance(s.else_body, list):
            _hir_scan_goto_targets(s.else_body, targets, assigned_targets)
        if hasattr(s, 'else_if_blocks') and isinstance(s.else_if_blocks, list):
            for eif in s.else_if_blocks:
                if hasattr(eif, 'body') and isinstance(eif.body, list):
                    _hir_scan_goto_targets(eif.body, targets, assigned_targets)
        if hasattr(s, 'body') and isinstance(s.body, list):
            _hir_scan_goto_targets(s.body, targets, assigned_targets)
        if hasattr(s, 'cases') and isinstance(s.cases, list):
            for c in s.cases:
                if hasattr(c, 'body') and isinstance(c.body, list):
                    _hir_scan_goto_targets(c.body, targets, assigned_targets)


def _fix_entry_array_extents(atype: CppArrayType,
                             entry_param_names: set,
                             existing_var_names: set,
                             static_names: set) -> CppArrayType:
    """Replace array extents referencing unknown vars with ``"1"``.

    For ENTRY functions without certain parent dummy args, array extents
    may reference variables that are not available at runtime (e.g. ``n``
    in ``dimension a(n,m)`` when the entry doesn't pass ``n,m`` as params).
    Replace such extents with ``"1"`` so the declaration is always
    constructable.
    """
    if not atype.extents:
        return atype
    new_extents = []
    changed = False
    for e in atype.extents:
        if (isinstance(e, str) and e.isidentifier()
                and not e.isdigit()
                and e.lower() not in entry_param_names
                and e.lower() not in existing_var_names
                and e.lower() not in static_names):
            new_extents.append("1")
            changed = True
        else:
            new_extents.append(e)
    if not changed:
        return atype
    return CppArrayType(
        element_type=atype.element_type, extents=new_extents,
        lower_bounds=atype.lower_bounds, is_view=atype.is_view,
        is_assumed_size=atype.is_assumed_size,
        is_assumed_shape=atype.is_assumed_shape)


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
    from src.hir.nodes import (HirUnitKind, HirDeclaration, HirGoto,
                               HirArithmeticIf, HirEntry)

    ename = entry.name.lower()
    body_index = entry.body_index

    # ── Determine return type ──
    is_func = hu.kind == HirUnitKind.FUNCTION
    ret_type = hu.return_type if is_func and hu.return_type else None
    if ret_type is None and is_func:
        gs = ctx.global_symbols
        parent_gs = gs.get(hu.name.lower())
        if parent_gs and not is_void_cpp_type(parent_gs.cpp_type):
            ret_type = parent_gs.cpp_type
        else:
            ret_type = CppFundamentalType("void", 0)
    if ret_type is None:
        ret_type = CppFundamentalType("void", 0)
    if is_func:
        gs = ctx.global_symbols
        gs_sym = gs.get(ename)
        if gs_sym and gs_sym.cpp_type:
            ret_type = gs_sym.cpp_type

    # ── Entry params: skip alt-return markers ──
    has_alt_return = any(hp.is_alternate_return for hp in entry.params)

    # Scan parent body declarations for CHARACTER*(*) entry params
    # so we can set is_assumed_char and add _f2c_len_ hidden params.
    from src.hir.nodes import HirDeclaration as _HirDeclaration
    assumed_char_entry_params: set = set()
    for s in hu.body:
        if isinstance(s, _HirDeclaration) and s.var_type == "CHARACTER" and s.length == -1:
            for v in s.variables:
                if v.name.lower() in {hp.name.lower() for hp in entry.params}:
                    assumed_char_entry_params.add(v.name.lower())

    entry_params = []
    for hp in entry.params:
        if not hp.name or hp.is_alternate_return:
            continue  # alt returns use return value, not void* params
        pname = hp.name.lower()
        is_ac = pname in assumed_char_entry_params
        gs = ctx.global_symbols
        gs_sym = gs.get(pname)
        if gs_sym and gs_sym.cpp_type:
            ptype = gs_sym.cpp_type
            if gs_sym.is_array and gs_sym.dimensions:
                elem = gs_sym.cpp_type
                if not isinstance(elem, CppArrayType):
                    extents = [str(d.upper) if d.upper else "1" for d in gs_sym.dimensions]
                    ptype = CppArrayType(element_type=elem, extents=extents)
        else:
            # Undeclared entry param: implicit typing.  Consult the unit's
            # own IMPLICIT rules (implicit_resolver), else the standard I-N
            # default — never hardcode f2c_integer (audit finding 13; a
            # REAL/CHARACTER entry param would get the wrong type).
            unit_impl = ctx.implicit_types.get((hu.file_id, hu.name.lower()), {})
            ptype = unit_impl.get(pname)
            if ptype is None:
                first = pname[0] if pname else 'i'
                dflt = "f2c_integer" if first in 'ijklmn' else "f2c_real"
                ptype = CppFundamentalType(
                    dflt, ctx.int_width if first in 'ijklmn' else ctx.real_width)
        safe_pname = _safe_ident(pname)
        _cpp_name = gs_sym.cpp_name if (gs_sym and gs_sym.cpp_name) else safe_pname
        # INTENT(IN): declare the typed alias const so C++ enforces the
        # Fortran read-only contract (audit finding #7 consumer).
        _is_const = bool(gs_sym) and str(getattr(gs_sym, 'intent', '')).upper() == "IN"
        # BIND(C) VALUE: passed by value, not via void*.
        _is_value = bool(hu.is_bind_c) and bool(hp.is_value)
        _is_byaddr = bool(hu.is_bind_c) and not bool(hp.is_value)
        entry_params.append(CppParam(name=safe_pname, cpp_name=_cpp_name, type=ptype,
                                     is_void_ptr=not _is_value, is_assumed_char=is_ac,
                                     is_const=_is_const, is_value=_is_value,
                                     is_bind_c_byaddr=_is_byaddr))
        if is_ac:
            entry_params.append(CppParam(
                name=f"_f2c_len_{pname}",
                type=CppFundamentalType("f2c_len", 4),
                is_void_ptr=False, is_assumed_char=False))

    # Reorder params: move _f2c_len_ (hidden CHARACTER length) to end
    entry_params = ([p for p in entry_params if not p.name.startswith("_f2c_len_")]
                    + [p for p in entry_params if p.name.startswith("_f2c_len_")])

    # Pad ENTRY parameters to match max call args
    pass_inst._finalize_params(entry_params, ename, ctx)

    # ── Determine body range: entry point to its own RETURN ──
    # Each ENTRY section terminates at the next HirReturn.  This range
    # excludes subsequent entry sections entirely.
    # Plain returns (no alternate_index, no alternate_var) are excluded
    # and replaced with a generic terminator.  Alternate returns with
    # values (e.g. RETURN a, RETURN 1) must be preserved in the body.
    from src.hir.nodes import HirReturn as _HirReturn
    end_idx = len(hu.body)
    _found_alt_return = False
    for i in range(body_index, len(hu.body)):
        if isinstance(hu.body[i], _HirReturn):
            _hr = hu.body[i]
            if _hr.alternate_index > 0 or _hr.alternate_var:
                end_idx = i + 1  # include this alt return in the body
                _found_alt_return = True
            else:
                end_idx = i  # stop BEFORE plain return (we'll append our own)
            break

    # ── Lower body from entry point onward ──
    entry_body: List[CppStatement] = []
    entry_declared: Dict[str, CppType] = dict(declared)
    saved_entry_return = getattr(pass_inst, '_current_entry_return_name', '')
    pass_inst._current_entry_return_name = ename
    # Set unit context to entry name so HirReturn resolves to _ret_{ename}_
    saved_unit_name = getattr(pass_inst, '_current_unit_name', '')
    saved_parent_unit_name = getattr(pass_inst, '_current_parent_unit_name', '')
    pass_inst._current_parent_unit_name = saved_unit_name
    pass_inst._current_unit_name = ename
    # An ENTRY shares the parent unit's symbol scope: keep the scoped table on
    # the parent so the entry's own params (registered is_dummy there) and the
    # shared parent locals both resolve via lookup.
    ctx.global_symbols.set_current_unit(saved_unit_name)
    # Temporarily override has_alt_return for entry context (restore later)
    saved_has_alt_return = getattr(pass_inst, '_current_has_alt_return', False)
    pass_inst._current_has_alt_return = has_alt_return
    pass_inst._invalidate_lctx()  # entry context differs from parent unit
    if body_index < 0 or body_index >= len(hu.body):
        body_index = len(hu.body)
    for i in range(body_index, end_idx):
        stmt = hu.body[i]
        result = pass_inst._lower_hir_stmt(stmt, hu, ctx, entry_declared)
        if result:
            if isinstance(result, list):
                entry_body.extend(result)
            else:
                entry_body.append(result)
    # Shared tail/label segments referenced from the entry body are copied
    # below (unified pre-body + tail handling) — a pre-body segment may GOTO
    # a tail error handler, so both ranges are expanded together until no new
    # GOTO target appears.
    # Restore original context
    pass_inst._current_has_alt_return = saved_has_alt_return
    pass_inst._current_unit_name = saved_unit_name
    pass_inst._current_parent_unit_name = saved_parent_unit_name
    ctx.global_symbols.set_current_unit(saved_unit_name)
    pass_inst._invalidate_lctx()  # parent context restored

    # ── Implicit variable declarations for entry body ──
    implicit_types = ctx.implicit_types or {}
    unit_implicit = implicit_types.get((file_id, hu.name.lower()), {})
    existing_var_names = {s.name.lower() for s in entry_body if isinstance(s, CppVarDecl)}
    # Collect all entry names (including the current one) for filtering
    all_entry_names_lower = {e.name.lower() for e in hu.entries}
    parent_func_name_lower = hu.name.lower() if is_func else ""

    # Collect COMMON block names and per-block member names declared by the
    # parent unit.  Only these members are bound into COMMON storage for the
    # entry; a LOCAL variable that merely shares a name with a member of
    # another file's merged COMMON block stays function-local.
    unit_common_member_names: Set[str] = set()
    for s in hu.body:
        if isinstance(s, HirDeclaration) and s.var_type == "COMMON":
            for v in s.variables:
                if v.name:
                    unit_common_member_names.add(v.name.lower())

    # Inherit HirDeclaration statements from before entry point
    inherited_decls = []
    inherited_declared: Dict[str, CppType] = {}
    entry_param_names = {hp.name.lower() for hp in entry.params}
    # SAVE'd variables hoisted to file-level statics — skip local redecl
    static_names = {gv.name.lower() for gv in file_static_vars}
    skip_names_raw = unit_common_member_names | entry_param_names | static_names
    # Also include safe-identified variants (e.g. C++ keyword 'int' → 'int_')
    # since _lower_hir_decl produces CppVarDecl names via _safe_ident()
    skip_names = skip_names_raw | {_safe_ident(n) for n in skip_names_raw}
    for i in range(0, body_index):
        stmt = hu.body[i]
        if isinstance(stmt, HirDeclaration):
            pass_inst._invalidate_lctx()
            r = pass_inst._lower_hir_decl(stmt, ctx, inherited_declared)
            pass_inst._invalidate_lctx()
            if r:
                for d in r:
                    if (isinstance(d, CppVarDecl)
                            and d.name.lower() not in existing_var_names
                            and d.name.lower() not in skip_names):
                        # Entry may lack dimension variables — replace unknown refs with "1"
                        if isinstance(d.type, CppArrayType) and d.type.extents:
                            _fixed = _fix_entry_array_extents(
                                d.type, entry_param_names, existing_var_names, static_names)
                            d = CppVarDecl(name=d.name, type=_fixed, init=d.init)
                        inherited_decls.append(d)
                        existing_var_names.add(d.name.lower())

    # Implicit typing vars
    entry_implicit_decls: List[CppStatement] = []
    entry_param_names_lower = {hp.name.lower() for hp in entry.params}
    parent_func_name = hu.name.lower() if is_func else ""
    gs = ctx.global_symbols
    for vname in unit_implicit:
        vname_lower = vname.lower()
        # Skip function/entry names — they are return variables, not locals
        if vname_lower == parent_func_name_lower or vname_lower in all_entry_names_lower:
            continue
        # Use cpp_name from DeclResolutionPass (handles intrinsic name collisions
        # like ALL → all_), fall back to safe_ident for C++ keyword safety.
        gs_sym = gs.get(vname_lower)
        safe_name = gs_sym.cpp_name if gs_sym and gs_sym.cpp_name else _safe_ident(vname_lower)
        if (safe_name.lower() not in existing_var_names
                and vname_lower not in entry_param_names_lower
                and vname_lower not in static_names
                and safe_name.lower() not in static_names):
            cpp_type = gs_sym.cpp_type if gs_sym else None
            if is_void_cpp_type(cpp_type):
                continue
            if gs_sym and gs_sym.is_array and gs_sym.dimensions:
                if isinstance(cpp_type, CppArrayType):
                    # Already a fully-resolved array type (e.g. a parent dummy
                    # param inherited as a local) — reuse it instead of
                    # double-wrapping into arr<arr<T>>.
                    arr_type = cpp_type
                else:
                    extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in gs_sym.dimensions]
                    arr_type = CppArrayType(element_type=cpp_type, extents=extents)
                entry_implicit_decls.append(CppVarDecl(
                    name=safe_name, type=arr_type))
            else:
                entry_implicit_decls.append(CppVarDecl(
                    name=safe_name, type=cpp_type, init="{0}"))
            existing_var_names.add(safe_name.lower())
            existing_var_names.add(vname_lower)

    # Add parent function's return variable
    if is_func and parent_func_name:
        # Use same naming convention as main function (with _ret_ prefix)
        parent_ret_name = f"_ret_{parent_func_name}_"
        if parent_ret_name not in existing_var_names:
            entry_implicit_decls.append(CppVarDecl(
                name=parent_ret_name, type=ret_type, init="{0}"))
            existing_var_names.add(parent_ret_name)

    # Inherit parent params as local variables
    for hp in hu.params:
        pname = hp.name.lower()
        if not pname or pname in skip_names or pname in existing_var_names:
            continue
        ptype = hp.cpp_type
        if is_void_cpp_type(ptype):
            gs_sym = gs.get(pname)
            if gs_sym and gs_sym.cpp_type:
                ptype = gs_sym.cpp_type
            else:
                # Undeclared inherited param: implicit typing (audit 13).
                unit_impl = ctx.implicit_types.get((hu.file_id, hu.name.lower()), {})
                ptype = unit_impl.get(pname)
                if ptype is None:
                    first = pname[0] if pname else 'i'
                    dflt = "f2c_integer" if first in 'ijklmn' else "f2c_real"
                    ptype = CppFundamentalType(
                        dflt, ctx.int_width if first in 'ijklmn' else ctx.real_width)
        # Use cpp_name from DeclResolutionPass when available (handles intrinsic
        # name collisions like INDEX → index_), fall back to safe_ident for
        # C++ keyword safety.
        gs_sym = gs.get(pname)
        safe_name = gs_sym.cpp_name if gs_sym and gs_sym.cpp_name else _safe_ident(pname)
        if safe_name.lower() in existing_var_names:
            continue
        # For array types, use constructor-based init with extents (no brace init)
        if isinstance(ptype, CppArrayType) and ptype.extents:
            # Entry may lack dimension variables — replace unknown refs with "1"
            _fixed = _fix_entry_array_extents(ptype, entry_param_names, existing_var_names, static_names)
            entry_implicit_decls.append(CppVarDecl(
                name=safe_name, type=_fixed))
        else:
            entry_implicit_decls.append(CppVarDecl(
                name=safe_name, type=ptype, init="{0}"))
        existing_var_names.add(safe_name.lower())
        existing_var_names.add(pname)

    # ── Label definitions referenced from entry body ──
    # The semantic authority for assigned-GOTO targets is the unit's flow
    # analysis (ASSIGN label TO var statements collected by FlowAnalysisPass).
    # ENTRY shares the parent unit's label space, so the parent's flow info
    # is the authority here.
    _unit_flow = getattr(pass_inst, '_unit_flow', None)
    _assigned_targets = {}
    if _unit_flow:
        _assigned_targets = getattr(_unit_flow, 'assigned_targets', {}) or {}

    entry_hir_targets = set()
    # Scan primary entry body range (recursively into nested bodies)
    _hir_scan_goto_targets(hu.body[body_index:end_idx], entry_hir_targets,
                           _assigned_targets)

    # ── Label/tail segments referenced from the entry body ──
    # The entry function only contains [body_index, end_idx).  Every GOTO
    # target outside that range must have its defining segment copied in:
    #   - pre-body labels (pos < body_index): shared code before the ENTRY
    #   - tail labels (pos >= end_idx): shared tail code after the entry's
    #     RETURN.  A pre-body segment may itself GOTO a tail error handler
    #     (e.g. gap_entry_shared_tail_label), so the tail labels are reached
    #     INDIRECTLY and must be copied too — the old scan only followed
    #     direct entry-body targets, leaving such tail labels undefined.
    # Copying is iterative: a copied segment may introduce NEW goto targets
    # (e.g. gap_fndpnt: ENTRY goto 40, the label-40 segment does goto 10), so
    # keep expanding until no new target appears.
    _label_positions: Dict[int, int] = {}
    for _i, _s in enumerate(hu.body):
        _lbl = getattr(_s, 'label', 0)
        if _lbl:
            _label_positions[_lbl] = _i
    # The copied label/tail segments live INSIDE the ENTRY function, so they
    # must lower with the same context as the entry body: RETURN resolves to
    # _ret_<entry>_ (the result variable of the entry actually called), while
    # parent-function references resolve via parent_unit_name.  Lowering them
    # with the parent's context makes an entry-body GOTO branch emit
    # `return _ret_<parent>_;` — an undeclared name in the entry function.
    _saved_label_har = getattr(pass_inst, '_current_has_alt_return', False)
    _saved_label_unit = getattr(pass_inst, '_current_unit_name', '')
    _saved_label_parent = getattr(pass_inst, '_current_parent_unit_name', '')
    pass_inst._current_has_alt_return = has_alt_return
    pass_inst._current_unit_name = ename
    pass_inst._current_parent_unit_name = saved_unit_name
    pass_inst._invalidate_lctx()

    # Phase A — reachable-label closure (pure analysis, no copying).
    # The entry body may GOTO pre-body and tail labels; a copied segment may
    # itself GOTO further labels (a pre-body segment may reach a tail error
    # handler and vice versa).  Fall-through between adjacent label segments
    # means a reached segment also executes every later segment in its
    # section, so each reached label's scan covers the WHOLE remaining
    # section (pre-body up to the ENTRY, tail to the end of the unit) — the
    # old incremental copy appended a later-discovered earlier tail label at
    # the END of the copied block, breaking fall-through chains
    # (e.g. label_1810 → label_1820 in ofp-style code).
    def _segment_goto_targets(pos: int, seg_end: int) -> Set[int]:
        t: Set[int] = set()
        for j in range(pos, seg_end):
            _hir_scan_goto_targets([hu.body[j]], t, _assigned_targets)
        return t

    reachable: Set[int] = set(entry_hir_targets)
    while True:
        grown = False
        for lbl in list(reachable):
            pos = _label_positions.get(lbl)
            if pos is None or body_index <= pos < end_idx:
                continue  # segment already inside the entry body
            seg_end = body_index if pos < body_index else len(hu.body)
            for tgt in _segment_goto_targets(pos, seg_end):
                if tgt not in reachable:
                    reachable.add(tgt)
                    grown = True
        if not grown:
            break

    # Phase B — copy all reachable sections once, in source order: the whole
    # pre-body section from the earliest reachable pre-body label to the
    # ENTRY, then the whole tail from the earliest reachable tail label to
    # the end of the unit.  Continuous copying keeps fall-through between
    # adjacent label segments intact.
    label_stmts: List[CppStatement] = []
    _reach_pre = sorted(pos for lbl, pos in _label_positions.items()
                        if lbl in reachable and pos < body_index)
    _reach_tail = [pos for lbl, pos in _label_positions.items()
                   if lbl in reachable and pos >= end_idx]
    if _reach_pre:
        for j in range(_reach_pre[0], body_index):
            s = hu.body[j]
            if isinstance(s, HirEntry) or isinstance(s, HirDeclaration):
                continue
            lowered = pass_inst._lower_hir_stmt(s, hu, ctx, entry_declared)
            if lowered:
                if isinstance(lowered, list):
                    label_stmts.extend(lowered)
                else:
                    label_stmts.append(lowered)
    if _reach_tail:
        _tail_start = min(_reach_tail)
        for j in range(_tail_start, len(hu.body)):
            s = hu.body[j]
            if isinstance(s, HirEntry) or isinstance(s, HirDeclaration):
                continue
            lowered = pass_inst._lower_hir_stmt(s, hu, ctx, entry_declared)
            if lowered:
                if isinstance(lowered, list):
                    label_stmts.extend(lowered)
                else:
                    label_stmts.append(lowered)
    # Restore context for parent body processing
    pass_inst._current_has_alt_return = _saved_label_har
    pass_inst._current_unit_name = _saved_label_unit
    pass_inst._current_parent_unit_name = _saved_label_parent
    pass_inst._invalidate_lctx()

    # Order declarations: scalars before arrays (arrays may use scalar dim vars).
    # Apply to the WHOLE leading block (implicit locals + inherited parent decls):
    # a parent dummy array (e.g. A(N,M)) may use scalar dim vars (N,M) that are
    # inherited as implicit locals, so the scalars must precede the arrays that
    # reference them regardless of which group each declaration belongs to.
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrTypeCheck
    _lead_decls = entry_implicit_decls + inherited_decls
    _non_arr_decls = [d for d in _lead_decls
                      if not (isinstance(d, CppVarDecl) and isinstance(d.type, _CppArrTypeCheck))]
    _arr_decls = [d for d in _lead_decls
                  if isinstance(d, CppVarDecl) and isinstance(d.type, _CppArrTypeCheck)]
    # The entry body's own section ends at the Fortran RETURN at end_idx.
    # When copied label/tail segments follow it, a non-terminating last
    # statement of the entry section would fall through into the copied code
    # instead of returning — terminate the section explicitly.
    if label_stmts and entry_body \
            and not isinstance(entry_body[-1], (CppReturn, CppGoto)):
        if is_func:
            entry_body.append(CppReturn(value=f"_ret_{ename}_"))
        elif has_alt_return and not _found_alt_return:
            entry_body.append(CppReturn(value="0"))
        else:
            entry_body.append(CppReturn())
    entry_body = _non_arr_decls + _arr_decls + entry_body + label_stmts

    # ── Deduplicate CppVarDecls in entry body ──
    from src.cpp_ir.transform import dedup_cpp_var_decls, apply_data_inits as _apply_data_inits
    entry_body = dedup_cpp_var_decls(entry_body)

    # Apply DATA initializers to entry body variables (same as parent function)
    # so that DATA-initialized variables (e.g. CHARACTER*8 TEMP with DATA init)
    # are properly static-initialized in the entry function.
    _local_data_inits = ctx._local_data_inits or {}
    if _local_data_inits:
        entry_body = _apply_data_inits(entry_body, _local_data_inits)

    # ── Remove unused CppVarDecls (e.g. parent return var not referenced in entry body) ──
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrTypeCheck2
    # EQUIVALENCE members are referenced via &name inside aliases; keep
    # their declarations unconditionally.
    _equiv_member_names = set()
    for _grp in equiv_groups:
        for _mem in _grp:
            _emn = _mem.get("name", "") if isinstance(_mem, dict) else ""
            if _emn:
                _equiv_member_names.add(_emn.lower())
    # Structured reference collection (audit finding 12): a declaration
    # survives iff its exact name appears as a variable reference in the
    # body's non-declaration statements — no rendered-text substring match.
    _ref_names: Set[str] = set()
    for _s in entry_body:
        if isinstance(_s, CppVarDecl):
            continue
        _collect_var_refs(_s, _ref_names)
    entry_body = [s for s in entry_body
                  if not (isinstance(s, CppVarDecl)
                          and s.name.lower() not in _ref_names
                          and s.name.lower() not in _equiv_member_names
                          and not isinstance(s.type, _CppArrTypeCheck2))]

    # ── Fix array extents that reference removed/unavailable scalars ──
    # A no-arg ENTRY inherits parent dummy arrays whose dimension vars are
    # neither params nor referenced elsewhere in this entry body — the scalar
    # decls were dropped as unused above, leaving dangling extent references.
    # Fall back to fixed "1" extents so the declaration stays constructible
    # (mirrors _fix_entry_array_extents applied at the other array-decl sites).
    # COMMON-member names stay valid (their bindings are emitted in early_decls).
    _known_names = {s.name.lower() for s in entry_body if isinstance(s, CppVarDecl)}
    for _cb in common_blocks:
        for _m in getattr(_cb, 'members', []):
            _mn = getattr(_m, 'name', '')
            if _mn:
                _known_names.add(_mn.lower())
    _fixed_entry_body = []
    for _s in entry_body:
        if (isinstance(_s, CppVarDecl)
                and isinstance(_s.type, CppArrayType) and _s.type.extents):
            from dataclasses import replace as _dc_replace
            _ft = _fix_entry_array_extents(
                _s.type, entry_param_names, _known_names, static_names)
            if _ft is not _s.type:
                _s = _dc_replace(_s, type=_ft)
        _fixed_entry_body.append(_s)
    entry_body = _fixed_entry_body

    # ── Return variable declaration ──
    if is_func:
        ret_var_name = f"_ret_{ename}_"
        has_ret_decl = any(isinstance(s, CppVarDecl) and s.name == ret_var_name for s in entry_body)
        if not has_ret_decl:
            entry_body.insert(0, CppVarDecl(name=ret_var_name, type=ret_type))

    # ── EQUIVALENCE aliases ──
    if equiv_groups:
        # The ENTRY shares the parent unit's EQUIVALENCE storage: every
        # member's base variable (e.g. J1 in EQUIVALENCE (J1,ZJ1)) must be
        # declared inside the entry function too — the parent's local decl
        # is not visible here.  Seed entry_declared from the symbol table so
        # emit_equiv_aliases emits the aliases against declared bases.
        # Members that will be buffer-redirected (pure-local-array components
        # with no owning anchor) are re-declared by emit_equiv_aliases as
        # `auto x = f2c::arr<...>(buffer ...)` views — pre-declaring them
        # here would produce a conflicting duplicate declaration.
        _redirected: set = set()
        _gs = ctx.global_symbols
        for _grp in equiv_groups:
            for _mem in _grp:
                _mn = _mem.get("name", "") if isinstance(_mem, dict) else ""
                if not _mn:
                    continue
                _ml = _mn.lower()
                if _ml in static_names:
                    continue
                _msym = _gs.lookup(_ml) if _gs else None
                if _msym and _msym.cpp_type and not is_void_cpp_type(_msym.cpp_type):
                    entry_declared[_ml] = _msym.cpp_type
                    # Also declare the base variable in THIS entry function —
                    # the parent's local decl is not visible here and the
                    # alias emits `&base` against a function-scoped name.
                    _cname = _msym.cpp_name or _safe_ident(_ml)
                    if _cname.lower() in skip_names:
                        continue
                    # If a declaration already exists later in the body (e.g.
                    # a DO-loop variable), move it to the head so the alias
                    # (emitted at the top) sees it — never duplicate.
                    _moved = False
                    for _bi, _bs in enumerate(entry_body):
                        if isinstance(_bs, CppVarDecl) \
                                and _bs.name.lower() == _cname.lower() \
                                and not isinstance(_bs.type, CppReferenceType):
                            entry_body.insert(0, entry_body.pop(_bi))
                            _moved = True
                            break
                    if not _moved:
                        entry_body.insert(0, CppVarDecl(
                            name=_cname, type=_msym.cpp_type, init="{0}"))
                        existing_var_names.add(_cname.lower())
        from src.lowering.equiv_hir import emit_equiv_aliases
        _redirected = emit_equiv_aliases(entry_body, equiv_groups, entry_declared,
                                         symtab=ctx.global_symbols, int_width=ctx.int_width)
        # Remove the raw pre-declared CppVarDecls for buffer-redirected names
        # — emit_equiv_aliases already re-declared them as buffer views, and
        # both would collide.
        if _redirected:
            _red_low = {_r.lower() for _r in _redirected}
            entry_body = [s for s in entry_body
                          if not (isinstance(s, CppVarDecl)
                                  and s.name.lower() in _red_low
                                  and isinstance(s.type, CppArrayType))]
        # The parent unit hoists EQUIVALENCE buffers to file scope when the
        # unit has ENTRY points, so every entry shares one storage sequence.
        # emit_equiv_aliases also emits a local buffer declaration here; drop
        # it and keep the views bound to the file-scope buffer.
        entry_body = [s for s in entry_body
                      if not (isinstance(s, CppVarDecl)
                              and s.name.startswith('_f2c_equiv_')
                              and isinstance(s.type, CppArrayType)
                              and s.type.is_c_array)]

    # ── COMMON refs ──
    from src.lowering.common_hir import build_common_bindings
    from src.lowering.common_hir import collect_unit_common_order
    from src.hir.nodes import HirDeclaration as _HirD
    entry_skip_names = set()
    for s in entry_body:
        if isinstance(s, CppVarDecl) and s.name:
            entry_skip_names.add(s.name.lower())
    # Include inherited declaration names and the entry's own declared names
    # so COMMON bindings for variables actually referenced by the entry/tail
    # code are built.  (Do NOT add every COMMON block member — that would bind
    # hundreds of unused members in every ENTRY function.)
    entry_skip_names |= {k.lower() for k in inherited_declared}
    entry_skip_names |= {k.lower() for k in entry_declared}
    entry_skip_names |= {hp.name.lower() for hp in hu.params}
    entry_skip_names |= {hp.name.lower() for hp in entry.params}
    # Also bind COMMON members that are referenced (not merely declared) by the
    # entry body or its shared tail code — e.g. ``ncpw`` used only inside an
    # ``IF (ncpw < 8)`` expression never appears as a local CppVarDecl.
    from src.cpp_ir.analysis import collect_cpp_var_names
    common_member_names = {m.name.lower() for cb in common_blocks
                           if hasattr(cb, 'members')
                           for m in cb.members if hasattr(m, 'name') and m.name}
    entry_skip_names |= collect_cpp_var_names(entry_body) & common_member_names
    entry_param_names_all = {hp.name.lower() for hp in entry.params} | {hp.name.lower() for hp in hu.params}
    common_entry_decls, _, safe_comm_names = build_common_bindings(
        common_blocks, entry_skip_names, entry_param_names_all,
        gs=ctx.global_symbols,
        default_int_width=ctx.int_width,
        unit_common_order=collect_unit_common_order(hu.body))
    entry_early_decls = common_entry_decls
    # Remove entry-body CppVarDecls that overlap with COMMON member names
    # (the COMMON bindings in early_decls already declare them).  Mirrors the
    # main-path exclusion in lower_to_cppir.py — without it an ENTRY function
    # gets both the common_ref binding and a duplicate local declaration of
    # the same cpp name (e.g. COUNT → count_ when the name collides with a
    # Fortran intrinsic), a C++ conflicting-declaration error.
    entry_body = [s for s in entry_body
                  if not (isinstance(s, CppVarDecl)
                          and s.name.lower() in (safe_comm_names - entry_param_names_all))]

    # ── ASSIGN tracking variable declarations ──
    # FlowAnalysisPass collects these variables recursively (walking into
    # DO/IF bodies), so union its set with the top-level body scan below.
    f2c_assign_vars_entry: Set[str] = set()
    unit_flow = getattr(pass_inst, '_unit_flow', None)
    if unit_flow:
        f2c_assign_vars_entry.update(getattr(unit_flow, 'assigned_targets', {}).keys())
    for s in hu.body:
        if hasattr(s, 'is_assign_stmt') and s.is_assign_stmt:
            if hasattr(s, 'target') and hasattr(s.target, 'name'):
                f2c_assign_vars_entry.add(s.target.name.lower())
        if hasattr(s, 'is_assigned') and s.is_assigned:
            if hasattr(s, 'label_variable') and s.label_variable:
                f2c_assign_vars_entry.add(s.label_variable.lower())
    if f2c_assign_vars_entry:
        # ifort -i8 stores the label code directly in the variable (no tracking var).
        if not (ctx.fortran_compiler == "ifort" and ctx.int_width == 8):
            for var_name in sorted(f2c_assign_vars_entry):
                safe = f"_f2c_assign_{var_name}"
                if not any(isinstance(s, CppVarDecl) and s.name == safe for s in entry_body):
                    entry_body.insert(0, CppVarDecl(
                        name=safe,
                        type=CppFundamentalType("f2c_integer", ctx.int_width),
                        init="{0}",
                    ))

    # ── Trailing return ──
    if is_func:
        entry_body.append(CppReturn(value=f"_ret_{ename}_"))
    elif has_alt_return and not _found_alt_return:
        # Subroutine with alt returns: return 0 (normal, no alternate selected)
        # Skip if an alternate return with a value was already included in the body.
        entry_body.append(CppReturn(value="0"))

    # BIND(C): use the bare C symbol name (no underscore suffix, no module
    # prefix) so a plain C caller can link it directly.
    if hu.is_bind_c:
        func_name = ename
    else:
        func_name = emit_abi_func_name(ename)

    if has_alt_return:
        ret_type = CppFundamentalType("f2c_integer", ctx.int_width)

    return CppFunction(
        name=func_name,
        return_type=ret_type,
        params=entry_params,
        early_decls=entry_early_decls,
        body=entry_body,
        is_bind_c=bool(hu.is_bind_c),
    )

