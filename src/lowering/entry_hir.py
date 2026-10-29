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
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple, TYPE_CHECKING

from src.cpp_ir.nodes import (
    CppStatement, CppFunction, CppParam, CppVarDecl,
    CppCommonBlock, CppGlobalVar, CppReturn, CppGoto,
)
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppReferenceType,
    is_void_cpp_type,
)
from src.hir.implicit import default_implicit_cpp_type
from src.hir.nodes import HirEntry, HirDeclaration, HirUnit, HirUnitKind
from src.hir.entries import entry_names_of
from src.hir.struct_ctor import struct_type_map as _struct_type_map
from src.lowering.stmt_hir import _lower_hir_decl
from src.lowering.unit_hir import finalize_params, intent_out_reset

if TYPE_CHECKING:
    from src.passes.infrastructure import PassContext
from src.abi.mangle import safe_ident as _safe_ident
from src.abi.calling import (
    needs_hidden_char_len, is_hidden_len_param,
    hidden_len_param_name, ownership_attrs, value_copy_flag,
)
from src.abi.names import F2C_INTEGER_CTOR
from src.type_mapping import f2c_len_type_name, bind_c_interop_element_type


def _collect_var_refs(node: Any, out: Set[str]) -> None:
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
        CppLiteral,
    )
    from src.cpp_ir.nodes import CppFor
    import dataclasses
    if node is None:
        return
    if isinstance(node, (CppVariableRef, CppArrayRef, CppFortranArrayRef)):
        if node.name:
            out.add(node.name.lower())
        # CppArrayRef indices may be CppLiteral raw strings (the flat
        # ``name[(j-1)*rows+(i-1)]`` form emitted for constant-extent
        # numeric arrays) — the dataclass walk skips str fields, so scan the
        # rendered index text for the identifiers it references (e.g. ``ny``
        # inside ``(ny - 1)``).  Without this, the ENTRY unused-declaration
        # sweep prunes a variable that only appears inside such a flattened
        # index, breaking the build (xpolck xfilps ``ny``).
        if isinstance(node, CppArrayRef):
            for _ix in node.indices:
                if isinstance(_ix, CppLiteral) and _ix.value:
                    for _m in re.finditer(r"[A-Za-z_]\w*", str(_ix.value)):
                        out.add(_m.group(0).lower())
                elif _ix is not None:
                    _collect_var_refs(_ix, out)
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
    _collect_io_string_refs(node, out)
    if dataclasses.is_dataclass(node) and not isinstance(node, (str, int, float)):
        for f in dataclasses.fields(node):
            v = getattr(node, f.name, None)
            if isinstance(v, list):
                for item in v:
                    _collect_var_refs(item, out)
            elif v is not None and not isinstance(v, (str, int, float, bool)):
                _collect_var_refs(v, out)


def _collect_io_string_refs(node: Any, out: Set[str]) -> None:
    """Collect variable names stored as plain strings in I/O statements."""
    from src.cpp_ir.nodes import CppWriteStmt, CppReadStmt
    if not isinstance(node, (CppWriteStmt, CppReadStmt)):
        return
    # String-typed fields are skipped by the dataclass walk, which only
    # descends into non-scalar fields.  internal_file may be "d" or "d(1)"
    # for an array-element target — strip indices.
    for f in ("internal_file", "iostat_var", "unit", "rec", "pos"):
        v = getattr(node, f, None)
        if isinstance(v, str) and v:
            _name = str(v).split("(")[0].strip()
            if _name:
                out.add(_name.lower())
    # NAMELIST group members: each is ``(designator, value)``.  The
    # DESIGNATOR is the name the group's data lines use ('a%a'), not a C++
    # identifier — only the value expression references variables, and it
    # reaches here as one, so it is collected like any other expression
    # rather than by name (an expression the dataclass walk cannot see
    # through a tuple).
    for _nm in (getattr(node, "namelist_items", None) or []):
        if isinstance(_nm, tuple) and len(_nm) == 2:
            _collect_var_refs(_nm[1], out)


def _hir_scan_goto_targets(hir_stmts: List[Any], targets: Set[int],
                           assigned_targets: Optional[Dict[str, Set[int]]] = None) -> None:
    """Recursively collect GOTO/alt-return label targets from HIR statements.

    Descends into EVERY container the HIR authority names — ``HirIf``
    (then_body, else_if_blocks, else_body), ``HirDoLoop`` (body),
    ``HirSelectCase`` (cases AND default_body), ``HirWhere`` (body AND
    elsewhere) — plus ``HirArithmeticIf`` and ``HirCall`` alt-return labels.

    The container list used to be hand-written here and omitted
    ``default_body`` and ``elsewhere``, so a GOTO inside a CASE DEFAULT
    block or an ELSEWHERE branch was not collected and the label it targets
    was dropped from the continuation set (round-24 audit, F-6).

    An assigned GOTO without a label list (``GOTO var``) carries no explicit
    targets — the possible labels are exactly those ever ASSIGNed to the
    variable, collected by FlowAnalysisPass into ``assigned_targets``
    (var → {label, ...}).  That flow-analysis result is the semantic
    authority for the target set, so it is threaded through here.
    """
    # Imported from src.hir.nodes, NOT src.passes.hir_utils: `lowering` must
    # not import `passes` (layer contract), and the authority is defined on
    # the HIR layer that owns the node shape anyway.
    from src.hir.nodes import (HirGoto, HirArithmeticIf, HirCall,
                               CONSTRUCT_BODY_ATTRS)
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
        for _attr in CONSTRUCT_BODY_ATTRS:
            _block = getattr(s, _attr, None)
            if isinstance(_block, list):
                _hir_scan_goto_targets(_block, targets, assigned_targets)


def _fix_entry_array_extents(atype: CppArrayType,
                             entry_param_names: Set[str],
                             existing_var_names: Set[str],
                             static_names: Set[str]) -> CppArrayType:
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
        lower_bounds=atype.lower_bounds,
        is_assumed_size=atype.is_assumed_size,
        is_assumed_shape=atype.is_assumed_shape,
        is_assumed_rank=atype.is_assumed_rank)


def _copy_entry_label_segments(pass_inst: Any, hu: HirUnit, ctx: PassContext,
                                 entry_declared: Dict[str, CppType],
                                 body_index: int, end_idx: int,
                                 entry_hir_targets: Set[int],
                                 _assigned_targets: Dict[str, Set[int]],
                                 ename: str, has_alt_return: bool,
                                 saved_unit_name: str,
                                 entry_result_name: str = "") -> List[CppStatement]:
    """Copy GOTO-reachable pre-body/tail label segments into the entry body.

    The entry function only contains [body_index, end_idx).  Every GOTO
    target outside that range must have its defining segment copied in:
      - pre-body labels (pos < body_index): shared code before the ENTRY
      - tail labels (pos >= end_idx): shared tail code after the entry's
        RETURN.  A pre-body segment may itself GOTO a tail error handler,
        so the tail labels are reached INDIRECTLY and must be copied too.
    Copying is iterative: a copied segment may introduce NEW goto targets,
    so keep expanding until no new target appears.

    Returns the lowered ``label_stmts`` list (context restored on return).
    """
    _label_positions: Dict[int, int] = {}
    for _i, _s in enumerate(hu.body):
        _lbl = getattr(_s, 'label', 0)
        if _lbl:
            _label_positions[_lbl] = _i
    _saved = _entry_label_context(pass_inst, ename, saved_unit_name,
                                  has_alt_return, entry_result_name)
    reachable = _reachable_label_closure(
        hu, body_index, end_idx, entry_hir_targets,
        _label_positions, _assigned_targets)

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
        _copy_label_section(pass_inst, hu, ctx, entry_declared,
                            _reach_pre[0], body_index, label_stmts)
    if _reach_tail:
        _copy_label_section(pass_inst, hu, ctx, entry_declared,
                            min(_reach_tail), len(hu.body), label_stmts)
    _restore_entry_context(pass_inst, _saved)
    return label_stmts


def _entry_label_context(pass_inst: Any, ename: str, saved_unit_name: str,
                         has_alt_return: bool,
                         entry_result_name: str = ""
                         ) -> Tuple[bool, str, str, str]:
    """Switch to the ENTRY lowering context for copied label segments.

    The copied label/tail segments live INSIDE the ENTRY function, so they
    must lower with the same context as the entry body: RETURN resolves to
    the shared ``_ret_<function>_`` result slot (a function and its entries
    have one result variable), while parent references resolve via
    parent_unit_name.  ``entry_result_name`` is the entry's own RESULT
    variable, which the entry body assigns like a function result.
    Returns the saved context for restore.
    """
    saved = (getattr(pass_inst, '_current_has_alt_return', False),
             getattr(pass_inst, '_current_unit_name', ''),
             getattr(pass_inst, '_current_parent_unit_name', ''),
             getattr(pass_inst, '_current_result_name', ''))
    pass_inst._current_has_alt_return = has_alt_return
    pass_inst._current_unit_name = ename
    pass_inst._current_parent_unit_name = saved_unit_name
    pass_inst._current_result_name = (entry_result_name or '').lower()
    pass_inst._invalidate_lctx()
    return saved


def _restore_entry_context(pass_inst: Any,
                           saved: Tuple[bool, str, str, str]) -> None:
    """Restore the parent-unit lowering context after label copying."""
    pass_inst._current_has_alt_return = saved[0]
    pass_inst._current_unit_name = saved[1]
    pass_inst._current_parent_unit_name = saved[2]
    pass_inst._current_result_name = saved[3]
    pass_inst._invalidate_lctx()


def _reachable_label_closure(hu: HirUnit, body_index: int, end_idx: int,
                             entry_hir_targets: Set[int],
                             label_positions: Dict[int, int],
                             assigned_targets: Dict[str, Set[int]]) -> Set[int]:
    """Phase A: iterative closure of GOTO-reachable label segments.

    A copied segment may itself GOTO further labels (a pre-body segment may
    reach a tail error handler and vice versa).  Fall-through between
    adjacent label segments means a reached segment also executes every
    later segment in its section, so each reached label's scan covers the
    WHOLE remaining section (pre-body up to the ENTRY, tail to the end of
    the unit).
    """
    def _segment_goto_targets(pos: int, seg_end: int) -> Set[int]:
        t: Set[int] = set()
        for j in range(pos, seg_end):
            _hir_scan_goto_targets([hu.body[j]], t, assigned_targets)
        return t

    reachable: Set[int] = set(entry_hir_targets)
    while True:
        grown = False
        for lbl in list(reachable):
            pos = label_positions.get(lbl)
            if pos is None or body_index <= pos < end_idx:
                continue  # segment already inside the entry body
            seg_end = body_index if pos < body_index else len(hu.body)
            for tgt in _segment_goto_targets(pos, seg_end):
                if tgt not in reachable:
                    reachable.add(tgt)
                    grown = True
        if not grown:
            break
    return reachable


def _copy_label_section(pass_inst: Any, hu: HirUnit, ctx: PassContext,
                        entry_declared: Dict[str, CppType], start: int,
                        end: int, label_stmts: List[CppStatement]) -> None:
    """Lower and append one label/tail segment range ``[start, end)``."""
    for j in range(start, end):
        s = hu.body[j]
        if isinstance(s, HirEntry) or isinstance(s, HirDeclaration):
            continue
        lowered = pass_inst._lower_hir_stmt(s, hu, ctx, entry_declared)
        if lowered:
            if isinstance(lowered, list):
                label_stmts.extend(lowered)
            else:
                label_stmts.append(lowered)

def _build_entry_params(entry: HirEntry, hu: HirUnit, ctx: PassContext,
                        assumed_char_entry_params: Set[str]) -> List[CppParam]:
    entry_params = []
    for hp in entry.params:
        if not hp.name or hp.is_alternate_return:
            continue  # alt returns use return value, not void* params
        pname = hp.name.lower()
        is_ac = pname in assumed_char_entry_params
        gs = ctx.global_symbols
        gs_sym = gs.get(pname)
        ptype: CppType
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
            _impl_ptype = unit_impl.get(pname)
            ptype = _impl_ptype if _impl_ptype is not None \
                else default_implicit_cpp_type(
                    pname, ctx.int_width, ctx.real_width)
        # Fixed-length CHARACTER scalar dummy (CHARACTER(n)) reserves the
        # same hidden string-length slot as CHARACTER*(*) — the Fortran ABI
        # passes a length after every CHARACTER argument (same rule as
        # unit_hir.build_unit_params), and a BIND(C) dummy has no such slot
        # (the boundary is the C declaration) — see
        # ``type_mapping.bind_c_interop_element_type``.
        _is_value = bool(hu.is_bind_c) and bool(hp.is_value)
        _is_byaddr = bool(hu.is_bind_c) and not bool(hp.is_value)
        _c_abi = (bind_c_interop_element_type(ptype)
                  if (_is_byaddr and not is_ac) else None)
        _needs_len = (needs_hidden_char_len(is_ac, ptype)
                      and _c_abi is None)
        safe_pname = _safe_ident(pname)
        _cpp_name = gs_sym.cpp_name if (gs_sym and gs_sym.cpp_name) else safe_pname
        # INTENT(IN): declare the typed alias const so C++ enforces the
        # Fortran read-only contract (audit finding #7 consumer) — EXCEPT for
        # a POINTER dummy, whose INTENT(IN) freezes the ASSOCIATION, not the
        # target (F2018 8.5.10); a const descriptor alias would freeze the
        # target too via ``scalar_ptr::operator->() const``.  Same rule and
        # same authority as ``unit_hir.build_unit_params``.
        _is_const = (bool(gs_sym)
                     and str(getattr(gs_sym, 'intent', '')).upper() == "IN"
                     and not getattr(gs_sym, 'is_f90_pointer', False))
        entry_params.append(CppParam(name=safe_pname, cpp_name=_cpp_name, type=ptype,
                                     is_void_ptr=not _is_value, is_assumed_char=is_ac,
                                     is_const=_is_const, is_value=_is_value,
                                     is_value_copy=value_copy_flag(hp, hu.is_bind_c),
                                     is_bind_c_byaddr=_is_byaddr,
                                     **ownership_attrs(gs_sym),
                                     **intent_out_reset(
                                         gs_sym, ptype, _struct_type_map(
                                             getattr(ctx, 'struct_defs',
                                                     None))),
                                     bind_c_abi_type=_c_abi))
        if _needs_len:
            # The hidden CHARACTER-length slot name derives from the SAME
            # C++-safe dummy identifier as the void*-deref block and the
            # expression-form call site (single authority:
            # abi.calling.hidden_len_param_name, keyed on the visible
            # param's cpp_name).  A raw ``pname`` here would disagree with
            # the deref side whenever the dummy name needs C++ escaping
            # (``access`` → ``access_``).
            entry_params.append(CppParam(
                name=hidden_len_param_name(_cpp_name),
                type=CppFundamentalType(f2c_len_type_name(), 4),
                is_void_ptr=False, is_assumed_char=False))

    return entry_params


@dataclass
class _EntryBuild:
    """Shared state threaded through the ENTRY lowering phases.

    The original monolithic ``lower_entry`` threaded ~30 inter-dependent
    locals through its phases; this dataclass makes that state explicit so
    each phase helper keeps a single responsibility without a long
    positional-parameter list.
    """

    # ── Immutable inputs ──
    pass_inst: Any
    hu: Any
    entry: Any
    ctx: Any
    declared: Dict[str, CppType]
    common_blocks: List[CppCommonBlock]
    equiv_groups: List[list]
    file_static_vars: List[CppGlobalVar]
    file_id: str

    # ── Signature (filled by _build_entry_signature) ──
    ename: str = ""
    body_index: int = 0
    is_func: bool = False
    has_alt_return: bool = False
    ret_type: Optional[CppType] = None
    entry_params: List[CppParam] = field(default_factory=list)

    # ── Produced by the body/decl/label phases ──
    # Empty-collection defaults (not None): every phase below only ever
    # *reads* a phase product that an earlier phase wrote, so a factory
    # default can never silently reach a consumer, while the type stays
    # exact (the None variant forced a None-guard at every use).
    entry_declared: Dict[str, CppType] = field(default_factory=dict)
    end_idx: int = 0
    found_alt_return: bool = False
    saved_unit_name: str = ""
    entry_body: List[CppStatement] = field(default_factory=list)
    existing_var_names: Set[str] = field(default_factory=set)
    static_names: Set[str] = field(default_factory=set)
    entry_param_names: Set[str] = field(default_factory=set)
    skip_names: Set[str] = field(default_factory=set)
    inherited_decls: List[CppStatement] = field(default_factory=list)
    inherited_declared: Dict[str, CppType] = field(default_factory=dict)
    entry_implicit_decls: List[CppStatement] = field(default_factory=list)
    label_stmts: List[CppStatement] = field(default_factory=list)
    early_decls: List[CppStatement] = field(default_factory=list)


def _entry_body_start(hu: HirUnit, body_index: int) -> int:
    """Clamp a malformed ENTRY body_index to an empty statement range."""
    if body_index < 0 or body_index >= len(hu.body):
        return len(hu.body)
    return body_index


def _finalize_entry_params(entry_params: List[CppParam], ename: str,
                           ctx: PassContext) -> List[CppParam]:
    """Move hidden ``_f2c_len_`` params last, then pad to max call args.

    ``ctx`` is the PassContext that every caller holds.  The shared
    ``finalize_params`` (src/lowering/unit_hir.py) accepts it through the
    ``CallArgCounts`` Protocol, which both contexts satisfy structurally — it
    reads only the three call-arg count maps, so requiring a full
    ``LowerContext`` would have been a claim about the caller that never held.
    """
    entry_params = ([p for p in entry_params if not is_hidden_len_param(p)]
                    + [p for p in entry_params if is_hidden_len_param(p)])
    finalize_params(entry_params, ename, ctx)
    return entry_params


def _entry_common_member_names(hu: HirUnit) -> Set[str]:
    """COMMON member names declared by the parent unit's COMMON statements.

    Only these members are bound into COMMON storage for the entry; a LOCAL
    variable that merely shares a name with a member of another file's merged
    COMMON block stays function-local.
    """
    names: Set[str] = set()
    for s in hu.body:
        if isinstance(s, HirDeclaration) and s.var_type == "COMMON":
            for v in s.variables:
                if v.name:
                    names.add(v.name.lower())
    return names


def _entry_skip_names(unit_common_member_names: Set[str],
                      entry_param_names: Set[str],
                      static_names: Set[str]) -> Set[str]:
    """Names never re-declared locally inside the entry function.

    Includes safe-identified variants (e.g. C++ keyword 'int' → 'int_')
    since _lower_hir_decl produces CppVarDecl names via _safe_ident().
    """
    skip_names_raw = unit_common_member_names | entry_param_names | static_names
    return skip_names_raw | {_safe_ident(n) for n in skip_names_raw}


def _entry_assigned_targets(pass_inst: Any) -> Dict[str, Set[int]]:
    """Flow-analysis ASSIGN label → target sets (the semantic authority)."""
    _unit_flow = getattr(pass_inst, '_unit_flow', None)
    if _unit_flow:
        return getattr(_unit_flow, 'assigned_targets', {}) or {}
    return {}


def _entry_goto_targets(hu: HirUnit, body_index: int, end_idx: int,
                        assigned_targets: Dict[str, Set[int]]) -> Set[int]:
    """GOTO/alt-return label targets referenced by the entry body range."""
    targets: Set[int] = set()
    _hir_scan_goto_targets(hu.body[body_index:end_idx], targets,
                           assigned_targets)
    return targets


def _build_entry_signature(b: _EntryBuild) -> None:
    """Resolve the ENTRY's C++ signature: return type and parameters."""
    b.ret_type = _entry_return_type(b.hu, b.entry, b.ctx)
    b.entry_params = _finalize_entry_params(
        _build_entry_params(b.entry, b.hu, b.ctx,
                            _entry_assumed_char_params(b.hu, b.entry)),
        b.ename, b.ctx)


def _build_entry_body(b: _EntryBuild) -> None:
    """Lower the ENTRY's own statement range [body_index, end_idx)."""
    b.entry_declared = dict(b.declared)
    b.saved_unit_name = getattr(b.pass_inst, '_current_unit_name', '')
    b.end_idx, b.found_alt_return = _entry_body_range(b.hu, b.body_index)
    b.entry_body = _lower_entry_body(
        b.pass_inst, b.hu, b.ctx, b.entry_declared, b.body_index, b.end_idx,
        b.ename, b.has_alt_return, b.saved_unit_name, b.entry.result_name)


def _build_entry_locals(b: _EntryBuild) -> None:
    """Compute inherited + implicit local declarations for the entry body."""
    b.existing_var_names = {s.name.lower() for s in b.entry_body
                            if isinstance(s, CppVarDecl)}
    unit_implicit = (b.ctx.implicit_types or {}).get(
        (b.file_id, b.hu.name.lower()), {})
    b.static_names = {gv.name.lower() for gv in b.file_static_vars}
    b.entry_param_names = {hp.name.lower() for hp in b.entry.params}
    b.skip_names = _entry_skip_names(
        _entry_common_member_names(b.hu), b.entry_param_names, b.static_names)
    b.inherited_decls, b.inherited_declared = _entry_inherited_decls(
        b.pass_inst, b.hu, b.ctx, b.existing_var_names,
        b.entry_param_names, b.static_names, b.skip_names)
    # _build_entry_signature ran first and always resolves a concrete type
    # (_entry_return_type never returns None), so the None branch is
    # unreachable here; keep the fallback so a future signature change
    # degrades to the implicit default instead of crashing.
    b.entry_implicit_decls = _entry_implicit_locals(
        b.hu, b.ctx, b.is_func,
        b.ret_type if b.ret_type is not None
        else default_implicit_cpp_type(b.ename, b.ctx.int_width,
                                       b.ctx.real_width),
        b.existing_var_names,
        b.entry_param_names, b.static_names, unit_implicit, b.skip_names)


def _add_entry_contains_lambdas(b: _EntryBuild) -> None:
    """Give the ENTRY its own copies of the host unit's internal procedures.

    A CONTAINS child belongs to the HOST procedure, so every ENTRY of that
    host may call it (F2018 19.5.4 host association).  The child is lowered
    to a lambda declared inside the host's C++ body, which an ENTRY — a
    separate C function — cannot see; the sibling call then named nothing
    (measured: gap_dg_parent_result_ref_3's ``sub2``).  The entry re-lowers
    the same children into its own body, so each entry's copy captures THAT
    entry's locals, which is what the Fortran scoping says it sees.
    """
    if not (b.hu.contains and b.entry_body):
        return
    pass_inst = b.pass_inst
    _lower = getattr(pass_inst, '_lower_contains_lambdas', None)
    if _lower is None:
        return
    _lambdas, _ = _lower(b.hu, b.ctx, [], b.ret_type)
    if not _lambdas:
        return
    # After the leading declarations — a child captures host locals by
    # reference, so its captures must already be declared.
    _at = 0
    while _at < len(b.entry_body) and isinstance(b.entry_body[_at], CppVarDecl):
        _at += 1
    b.entry_body[_at:_at] = list(_lambdas)


def _build_entry_labels(b: _EntryBuild) -> None:
    """Copy GOTO-reachable pre-body/tail label segments into the body."""
    assigned_targets = _entry_assigned_targets(b.pass_inst)
    b.label_stmts = _copy_entry_label_segments(
        b.pass_inst, b.hu, b.ctx, b.entry_declared, b.body_index, b.end_idx,
        _entry_goto_targets(b.hu, b.body_index, b.end_idx, assigned_targets),
        assigned_targets, b.ename, b.has_alt_return, b.saved_unit_name,
        b.entry.result_name)


def _assemble_entry_body(b: _EntryBuild) -> None:
    """Order leading decls, terminate the entry section, append label code."""
    _non_arr, _arr = _order_entry_decls(b.entry_implicit_decls,
                                        b.inherited_decls)
    # The entry body's own section ends at the Fortran RETURN at end_idx.
    # When copied label/tail segments follow it, a non-terminating last
    # statement of the entry section would fall through into the copied code
    # instead of returning — terminate the section explicitly.
    if b.label_stmts and b.entry_body \
            and not isinstance(b.entry_body[-1], (CppReturn, CppGoto)):
        if b.is_func:
            b.entry_body.append(CppReturn(value=_entry_result_slot(b)))
        elif b.has_alt_return and not b.found_alt_return:
            b.entry_body.append(CppReturn(value="0"))
        else:
            b.entry_body.append(CppReturn())
    b.entry_body = _non_arr + _arr + b.entry_body + b.label_stmts


def _dedup_init_entry_body(b: _EntryBuild) -> None:
    """Deduplicate CppVarDecls and apply DATA initializers.

    Seed the dedup set with the file-scope static names (``static_names``):
    an ENTRY shares the parent unit's SAVE/static storage, so any
    function-local declaration that collides with a hoisted static carrier
    (e.g. a DO loop variable that is also an EQUIVALENCE member, or any
    ``--fno-automatic`` local) must be dropped — otherwise it shadows the
    shared storage and all references inside the entry body bind to the
    local instead (gap_entry_equiv_shadow).  This mirrors the main-unit
    path ``_finish_unit_body`` seeding ``dedup_cpp_var_decls`` with
    ``shared_var_names``: Fortran has no block scoping, every reference
    must bind to the single function/file-scoped variable.
    """
    from src.cpp_ir.transform import (dedup_cpp_var_decls,
                                      apply_data_inits as _apply_data_inits)
    b.entry_body = dedup_cpp_var_decls(
        b.entry_body, {n.lower() for n in (b.static_names or ())})
    _local_data_inits = b.ctx._local_data_inits or {}
    if _local_data_inits:
        b.entry_body = _apply_data_inits(b.entry_body, _local_data_inits)


def _prune_unused_entry_decls(b: _EntryBuild) -> None:
    """Remove CppVarDecls unreferenced by the entry body's statements.

    EQUIVALENCE members are referenced via &name inside aliases, so their
    declarations are kept unconditionally.  Structured reference collection
    (audit finding 12), not rendered-text substring match.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrTypeCheck
    _equiv_member_names = set()
    for _grp in b.equiv_groups:
        for _mem in _grp:
            _emn = _mem.get("name", "") if isinstance(_mem, dict) else ""
            if _emn:
                _equiv_member_names.add(_emn.lower())
    _ref_names: Set[str] = set()
    for _s in b.entry_body:
        if isinstance(_s, CppVarDecl):
            continue
        _collect_var_refs(_s, _ref_names)
    b.entry_body = [s for s in b.entry_body
                    if not (isinstance(s, CppVarDecl)
                            and s.name.lower() not in _ref_names
                            and s.name.lower() not in _equiv_member_names
                            and not isinstance(s.type, _CppArrTypeCheck))]


def _fix_entry_body_extents(b: _EntryBuild) -> None:
    """Fix array extents that reference removed/unavailable scalars.

    A no-arg ENTRY inherits parent dummy arrays whose dimension vars are
    neither params nor referenced elsewhere in this entry body — the scalar
    decls were dropped as unused, leaving dangling extent references.  Fall
    back to fixed "1" extents so the declaration stays constructible.
    COMMON-member names stay valid (their bindings are in early_decls).
    """
    from dataclasses import replace as _dc_replace
    _known_names = {s.name.lower() for s in b.entry_body
                    if isinstance(s, CppVarDecl)}
    for _cb in b.common_blocks:
        for _m in getattr(_cb, 'members', []):
            _mn = getattr(_m, 'name', '')
            if _mn:
                _known_names.add(_mn.lower())
    _fixed = []
    for _s in b.entry_body:
        if (isinstance(_s, CppVarDecl)
                and isinstance(_s.type, CppArrayType) and _s.type.extents):
            _ft = _fix_entry_array_extents(
                _s.type, b.entry_param_names, _known_names, b.static_names)
            if _ft is not _s.type:
                _s = _dc_replace(_s, type=_ft)
        _fixed.append(_s)
    b.entry_body = _fixed


def _entry_result_slot(b: _EntryBuild) -> str:
    """The C++ name of the result storage the entry writes and returns.

    A function and every one of its ENTRY points share ONE result variable
    (F2018 15.6.2.4), so the slot is the PARENT's — the same identifier a
    write to the parent's name lowers to.  ``hir.entries.result_slot_owner``
    is that rule; naming the slot after the ENTRY made ``entry c / d = 2.0``
    write ``_ret_d_`` while ``return`` read ``_ret_c_`` (gap_dg_entry_10).
    """
    from src.hir.entries import result_slot_owner
    return f"_ret_{result_slot_owner(b.hu, b.ename) or b.ename}_"


def _add_entry_return_var(b: _EntryBuild) -> None:
    """Declare the entry function's return variable when it is a function."""
    if not b.is_func:
        return
    ret_var_name = _entry_result_slot(b)
    has_ret_decl = any(isinstance(s, CppVarDecl) and s.name == ret_var_name
                       for s in b.entry_body)
    if not has_ret_decl:
        # b.ret_type is always resolved by _build_entry_signature (first
        # phase); the fallback only keeps the declaration well-typed.
        # ``{0}`` matches the declaration ``_entry_implicit_locals`` writes
        # for the same slot when it survives pruning.
        b.entry_body.insert(0, CppVarDecl(
            name=ret_var_name,
            type=b.ret_type if b.ret_type is not None
            else CppFundamentalType("void", 0),
            init="{0}"))


def _seed_entry_equiv_bases(b: _EntryBuild) -> None:
    """Declare EQUIVALENCE base variables inside the entry function.

    The ENTRY shares the parent unit's EQUIVALENCE storage: every member's
    base variable (e.g. J1 in EQUIVALENCE (J1,ZJ1)) must be declared inside
    the entry function too — the parent's local decl is not visible here.
    Members that will be buffer-redirected (pure-local-array components with
    no owning anchor) are re-declared by emit_equiv_aliases as buffer views,
    so they are NOT pre-declared here (avoid duplicate declarations).
    """
    _gs = b.ctx.global_symbols
    for _grp in b.equiv_groups:
        for _mem in _grp:
            _mn = _mem.get("name", "") if isinstance(_mem, dict) else ""
            if not _mn:
                continue
            _ml = _mn.lower()
            if _ml in b.static_names:
                continue
            _msym = _gs.lookup(_ml) if _gs else None
            if _msym and _msym.cpp_type and not is_void_cpp_type(_msym.cpp_type):
                b.entry_declared[_ml] = _msym.cpp_type
                # Also declare the base variable in THIS entry function —
                # the parent's local decl is not visible here and the alias
                # emits `&base` against a function-scoped name.
                _cname = _msym.cpp_name or _safe_ident(_ml)
                if _cname.lower() in b.skip_names:
                    continue
                # If a declaration already exists later in the body (e.g. a
                # DO-loop variable), move it to the head so the alias
                # (emitted at the top) sees it — never duplicate.
                _moved = False
                for _bi, _bs in enumerate(b.entry_body):
                    if isinstance(_bs, CppVarDecl) \
                            and _bs.name.lower() == _cname.lower() \
                            and not isinstance(_bs.type, CppReferenceType):
                        b.entry_body.insert(0, b.entry_body.pop(_bi))
                        _moved = True
                        break
                if not _moved:
                    b.entry_body.insert(0, CppVarDecl(
                        name=_cname, type=_msym.cpp_type, init="{0}"))
                    b.existing_var_names.add(_cname.lower())


def _emit_entry_equiv_aliases(b: _EntryBuild) -> None:
    """Pre-declare EQUIVALENCE bases and emit aliases for the entry body."""
    if not b.equiv_groups:
        return
    _seed_entry_equiv_bases(b)
    from src.lowering.equiv_hir import emit_equiv_aliases, is_equiv_buffer_name
    _redirected, _static_inited = emit_equiv_aliases(
        b.entry_body, b.equiv_groups,
        b.entry_declared,
        symtab=b.ctx.global_symbols,
        int_width=b.ctx.int_width,
        equiv_data_inits=b.ctx._equiv_data_inits,
        # The buffer is owned by the PARENT unit, which hoists it to file
        # scope — so the entry must name the same buffer the parent declared.
        # Without the scope the entry built a second, unscoped name that no
        # file-scope definition provides (`_f2c_equiv_freal` vs the emitted
        # `_f2c_equiv_gapsub_freal`), and the entry body failed to compile.
        buffer_scope=b.hu.name or "")
    # Remove the raw pre-declared CppVarDecls for buffer-redirected names —
    # emit_equiv_aliases already re-declared them as buffer views, and both
    # would collide.
    if _redirected:
        _red_low = {_r.lower() for _r in _redirected}
        b.entry_body = [s for s in b.entry_body
                        if not (isinstance(s, CppVarDecl)
                                and s.name.lower() in _red_low
                                and isinstance(s.type, CppArrayType))]
    # The parent unit hoists EQUIVALENCE buffers to file scope when the unit
    # has ENTRY points, so every entry shares one storage sequence.
    # emit_equiv_aliases also emits a local buffer declaration here; drop it
    # and keep the views bound to the file-scope buffer.
    b.entry_body = [s for s in b.entry_body
                    if not (isinstance(s, CppVarDecl)
                            and is_equiv_buffer_name(s.name)
                            and isinstance(s.type, CppArrayType)
                            and s.type.is_c_array)]


def _build_entry_common_bindings(b: _EntryBuild) -> None:
    """Build COMMON bindings (early_decls) and strip duplicate local decls."""
    from src.lowering.common_hir import (build_common_bindings,
                                         collect_unit_common_order)
    from src.cpp_ir.analysis import collect_cpp_var_names
    entry_skip_names = set()
    for s in b.entry_body:
        if isinstance(s, CppVarDecl) and s.name:
            entry_skip_names.add(s.name.lower())
    # Include inherited declaration names and the entry's own declared names
    # so COMMON bindings for variables actually referenced by the entry/tail
    # code are built.  (Do NOT add every COMMON block member — that would
    # bind hundreds of unused members in every ENTRY function.)
    entry_skip_names |= {k.lower() for k in b.inherited_declared}
    entry_skip_names |= {k.lower() for k in b.entry_declared}
    entry_skip_names |= {hp.name.lower() for hp in b.hu.params}
    entry_skip_names |= {hp.name.lower() for hp in b.entry.params}
    # Also bind COMMON members that are referenced (not merely declared) by
    # the entry body or its shared tail code — e.g. ``ncpw`` used only inside
    # an ``IF (ncpw < 8)`` expression never appears as a local CppVarDecl.
    common_member_names = {m.name.lower() for cb in b.common_blocks
                           if hasattr(cb, 'members')
                           for m in cb.members if hasattr(m, 'name') and m.name}
    entry_skip_names |= collect_cpp_var_names(b.entry_body) & common_member_names
    entry_param_names_all = ({hp.name.lower() for hp in b.entry.params}
                             | {hp.name.lower() for hp in b.hu.params})
    common_entry_decls, _, safe_comm_names = build_common_bindings(
        b.common_blocks, entry_skip_names, entry_param_names_all,
        gs=b.ctx.global_symbols,
        default_int_width=b.ctx.int_width,
        unit_common_order=collect_unit_common_order(b.hu.body))
    b.early_decls = common_entry_decls
    # Remove entry-body CppVarDecls that overlap with COMMON member names
    # (the COMMON bindings in early_decls already declare them).  Mirrors the
    # main-path exclusion in lower_to_cppir.py — without it an ENTRY function
    # gets both the common_ref binding and a duplicate local declaration of
    # the same cpp name (e.g. COUNT → count_ when the name collides with a
    # Fortran intrinsic), a C++ conflicting-declaration error.
    b.entry_body = [s for s in b.entry_body
                    if not (isinstance(s, CppVarDecl)
                            and s.name.lower()
                            in (safe_comm_names - entry_param_names_all))]


def _add_entry_assign_tracking(b: _EntryBuild) -> None:
    """Declare ``_f2c_assign_*`` tracking vars for assigned GOTOs.

    FlowAnalysisPass collects these variables recursively (walking into
    DO/IF bodies), so union its set with the top-level body scan below.
    """
    f2c_assign_vars_entry: Set[str] = set()
    unit_flow = getattr(b.pass_inst, '_unit_flow', None)
    if unit_flow:
        f2c_assign_vars_entry.update(
            getattr(unit_flow, 'assigned_targets', {}).keys())
    for s in b.hu.body:
        if hasattr(s, 'is_assign_stmt') and s.is_assign_stmt:
            if hasattr(s, 'target') and hasattr(s.target, 'name'):
                f2c_assign_vars_entry.add(s.target.name.lower())
        if hasattr(s, 'is_assigned') and s.is_assigned:
            if hasattr(s, 'label_variable') and s.label_variable:
                f2c_assign_vars_entry.add(s.label_variable.lower())
    if not f2c_assign_vars_entry:
        return
    # ifort -i8 stores the label code directly in the variable (no tracking var).
    if b.ctx.fortran_compiler == "ifort" and b.ctx.int_width == 8:
        return
    for var_name in sorted(f2c_assign_vars_entry):
        safe = f"_f2c_assign_{var_name}"
        # A tracking var hoisted to file scope by the main unit path (SAVE /
        # -fno-automatic) is shared storage — the entry must reference it,
        # not shadow it with a fresh local that resets the label.
        if any(gv.name == safe for gv in b.file_static_vars):
            continue
        if not any(isinstance(s, CppVarDecl) and s.name == safe
                   for s in b.entry_body):
            b.entry_body.insert(0, CppVarDecl(
                name=safe,
                type=CppFundamentalType(F2C_INTEGER_CTOR, b.ctx.int_width),
                init="{0}",
            ))


def _add_entry_trailing_return(b: _EntryBuild) -> None:
    """Append the entry function's trailing RETURN statement."""
    if b.is_func:
        b.entry_body.append(CppReturn(value=_entry_result_slot(b)))
    elif b.has_alt_return and not b.found_alt_return:
        # Subroutine with alt returns: return 0 (normal, no alternate
        # selected).  Skip if an alternate return with a value was already
        # included in the body.
        b.entry_body.append(CppReturn(value="0"))


def _make_entry_cpp_function(b: _EntryBuild) -> CppFunction:
    """Wrap the lowered entry into a CppFunction node."""
    # BIND(C): use the bare C symbol name (no underscore suffix, no module
    # prefix) so a plain C caller can link it directly.
    if b.hu.is_bind_c:
        func_name = b.ename
    else:
        # Raw (lowercased) name; the emitter renders the ABI-mangled symbol
        # via AbiTarget.proc_symbol/module_symbol (single mangling authority).
        func_name = b.ename
    if b.has_alt_return:
        b.ret_type = CppFundamentalType(F2C_INTEGER_CTOR, b.ctx.int_width)
    return CppFunction(
        name=func_name,
        # _build_entry_signature always resolves a concrete type; the void
        # fallback only keeps the node well-typed for a caller that skips it.
        return_type=b.ret_type if b.ret_type is not None
        else CppFundamentalType("void", 0),
        params=b.entry_params,
        early_decls=b.early_decls,
        body=b.entry_body,
        is_bind_c=bool(b.hu.is_bind_c),
        source_file=b.file_id,
        source_unit=(b.hu.name or "").lower(),
    )


def lower_entry(pass_inst: Any, hu: HirUnit, entry: HirEntry,
                ctx: PassContext,
                declared: Dict[str, CppType],
                common_blocks: List[CppCommonBlock],
                equiv_groups: List[list],
                file_static_vars: List[CppGlobalVar],
                file_id: str = ""
                ) -> Optional[CppFunction]:
    """Lower a single ENTRY point to CppFunction.

    Each phase (signature, body, local decls, label copying, body
    refinement, EQUIVALENCE/COMMON/ASSIGN handling) lives in a
    single-responsibility helper mutating a shared ``_EntryBuild`` state;
    this orchestrator runs them in order and wraps the result.
    """
    b = _EntryBuild(
        pass_inst=pass_inst, hu=hu, entry=entry, ctx=ctx,
        declared=declared, common_blocks=common_blocks,
        equiv_groups=equiv_groups, file_static_vars=file_static_vars,
        file_id=file_id,
        ename=entry.name.lower(),
        body_index=_entry_body_start(hu, entry.body_index),
        is_func=hu.kind == HirUnitKind.FUNCTION,
        has_alt_return=any(hp.is_alternate_return for hp in entry.params),
    )
    _build_entry_signature(b)
    _build_entry_body(b)
    _build_entry_locals(b)
    _add_entry_contains_lambdas(b)
    _build_entry_labels(b)
    _assemble_entry_body(b)
    _dedup_init_entry_body(b)
    _prune_unused_entry_decls(b)
    _fix_entry_body_extents(b)
    _add_entry_return_var(b)
    _emit_entry_equiv_aliases(b)
    _build_entry_common_bindings(b)
    _add_entry_assign_tracking(b)
    _add_entry_trailing_return(b)
    return _make_entry_cpp_function(b)

def _entry_return_type(hu: HirUnit, entry: HirEntry,
                       ctx: PassContext) -> CppType:
    """Resolve the C++ return type for an ENTRY point.

    Prefers the entry's own symbol-table type (DeclResolutionPass), then the
    parent function's declared return type, then the parent unit's symbol
    entry, falling back to ``void``.
    """
    from src.hir.nodes import HirUnitKind
    if hu.kind != HirUnitKind.FUNCTION:
        return CppFundamentalType("void", 0)
    ename = entry.name.lower()
    gs = ctx.global_symbols
    # Every branch below assigns a CppType; `hu.return_type` is only used
    # when it is truthy (an absent type is the empty/None HIR default).
    ret_type = hu.return_type if hu.return_type else None
    if ret_type is None:
        parent_gs = gs.get(hu.name.lower())
        if parent_gs and not is_void_cpp_type(parent_gs.cpp_type):
            ret_type = parent_gs.cpp_type
        else:
            ret_type = CppFundamentalType("void", 0)
    gs_sym = gs.get(ename)
    if gs_sym and gs_sym.cpp_type:
        ret_type = gs_sym.cpp_type
    result: CppType = ret_type if ret_type is not None \
        else CppFundamentalType("void", 0)
    return result


def _entry_assumed_char_params(hu: HirUnit, entry: HirEntry) -> Set[str]:
    """Collect CHARACTER*(*) entry params needing hidden ``_f2c_len_`` params.

    The parent body's ``CHARACTER*(*)`` declarations are the authority for
    which entry params are assumed-length: those are emitted with an extra
    hidden ``_f2c_len_<name>`` parameter.
    """
    from src.hir.nodes import HirDeclaration as _HirDeclaration
    assumed_char_entry_params: set = set()
    for s in hu.body:
        if isinstance(s, _HirDeclaration) and s.var_type == "CHARACTER" \
                and s.length == -1:
            for v in s.variables:
                if v.name.lower() in {hp.name.lower() for hp in entry.params}:
                    assumed_char_entry_params.add(v.name.lower())
    return assumed_char_entry_params


def _entry_body_range(hu: HirUnit, body_index: int) -> Tuple[int, bool]:
    """Return (end_idx, found_alt_return) for the entry's own body section.

    Each ENTRY section terminates at the next HirReturn; the range excludes
    subsequent entry sections entirely.  Plain returns (no alternate_index,
    no alternate_var) are excluded and replaced with a generic terminator.
    Alternate returns with values (e.g. RETURN a, RETURN 1) must be preserved
    in the body.
    """
    from src.hir.nodes import HirReturn as _HirReturn
    end_idx = len(hu.body)
    _found_alt_return = False
    for i in range(body_index, len(hu.body)):
        _stmt = hu.body[i]
        if isinstance(_stmt, _HirReturn):
            _hr = _stmt
            if _hr.alternate_index > 0 or _hr.alternate_var:
                end_idx = i + 1  # include this alt return in the body
                _found_alt_return = True
            else:
                end_idx = i  # stop BEFORE plain return (we'll append our own)
            break
    return end_idx, _found_alt_return


def _lower_entry_body(pass_inst: Any, hu: HirUnit, ctx: PassContext,
                      entry_declared: Dict[str, CppType], body_index: int,
                      end_idx: int, ename: str, has_alt_return: bool,
                      saved_unit_name: str,
                      entry_result_name: str = "") -> List[CppStatement]:
    """Lower HIR statements [body_index, end_idx) as the ENTRY body.

    Sets the ENTRY lowering context (unit name, parent unit, alt-return
    mode) so HirReturn resolves to ``_ret_<entry>_`` and parent references
    resolve via the parent unit, then restores the parent's context on exit.
    """
    entry_body: List[CppStatement] = []
    saved_parent_unit_name = getattr(pass_inst, '_current_parent_unit_name', '')
    saved_result_name = getattr(pass_inst, '_current_result_name', '')
    # The body being lowered is the HOST unit's: the result-slot question
    # (``result_slot_owner``) and the declared-type authority both read this,
    # and a function and its entries share ONE result variable — leaving it
    # at whatever the last CONTAINS child set made the entry's own name
    # resolve to no slot at all (measured: gap_dg_parent_result_ref_3 wrote
    # a local ``g`` and returned the untouched parent slot).
    saved_current_hu = getattr(pass_inst, '_current_hu', None)
    pass_inst._current_hu = hu
    pass_inst._current_parent_unit_name = saved_unit_name
    pass_inst._current_unit_name = ename
    # ``ENTRY name(...) RESULT(x)``: x is THIS entry's result variable, so an
    # assignment to it in the entry body must reach the C++ return slot
    # ``_ret_<entry>_`` (``_ret_var_name`` reads ctx.result_name).  Without
    # it the assignment stayed on a local x and the return slot was
    # uninitialized (gap_dg_entry_14).
    pass_inst._current_result_name = (entry_result_name or '').lower()
    # An ENTRY shares the parent unit's symbol scope: keep the scoped table on
    # the parent so the entry's own params (registered is_dummy there) and the
    # shared parent locals both resolve via lookup.
    ctx.global_symbols.set_current_unit(
        saved_unit_name, file_id=getattr(pass_inst, '_current_file_id', '') or "")
    saved_has_alt_return = getattr(pass_inst, '_current_has_alt_return', False)
    pass_inst._current_has_alt_return = has_alt_return
    pass_inst._invalidate_lctx()  # entry context differs from parent unit
    for i in range(body_index, end_idx):
        stmt = hu.body[i]
        # The context this statement is lowered with, captured BEFORE it runs:
        # ``_lower_hir_stmt`` may switch unit context inside the statement
        # (``_invalidate_lctx``), after which ``_build_lower_ctx()`` answers a
        # different object and the materialization registered on this one is
        # unreachable.
        lctx = pass_inst._build_lower_ctx()
        result = pass_inst._lower_hir_stmt(stmt, hu, ctx, entry_declared)
        # Emit the call-argument temporaries THIS statement registered.
        #
        # Every other statement loop in the lowering flushes these
        # (``passes.lower_to_cppir._lower_hir_body``,
        # ``lowering.stmt_hir._lower_body``); this one did not, so an ENTRY
        # body that materialized a parenthesized actual emitted the call
        # naming the temporary and never declared it.  Measured on
        # NASTRAN-95's mis/xrecps.f, whose ``ENTRY INITCO`` produced
        # ``f2c_arg(_f2c_paren_1)`` with no ``_f2c_paren_1`` anywhere in the
        # file — the temporary was registered and then dropped.
        from src.lowering.expr_hir import _char_ret_prelude as _crp_e
        if lctx.pending_char_ret:
            entry_body.extend(_crp_e(lctx.pending_char_ret))
            lctx.pending_char_ret = []
            lctx.char_ret_call_memo.clear()
        if result:
            if isinstance(result, list):
                entry_body.extend(result)
            else:
                entry_body.append(result)
    # Restore original context
    pass_inst._current_has_alt_return = saved_has_alt_return
    pass_inst._current_unit_name = saved_unit_name
    pass_inst._current_parent_unit_name = saved_parent_unit_name
    pass_inst._current_hu = saved_current_hu
    pass_inst._current_result_name = saved_result_name
    ctx.global_symbols.set_current_unit(
        saved_unit_name, file_id=getattr(pass_inst, '_current_file_id', '') or "")
    pass_inst._invalidate_lctx()  # parent context restored
    return entry_body


def _entry_inherited_decls(pass_inst: Any, hu: HirUnit, ctx: PassContext,
                           existing_var_names: Set[str],
                           entry_param_names: Set[str], static_names: Set[str],
                           skip_names: Set[str]
                           ) -> Tuple[List[CppStatement], Dict[str, CppType]]:
    """Lower the unit's SPECIFICATION PART into inherited local declarations.

    The specification part of a subprogram is common to all of its entry
    points: an ENTRY divides the EXECUTABLE part (F2018 12.5.2.4 — invoking
    the subprogram by name begins at the first executable statement, invoking
    an entry point begins at the statement after that ENTRY, and the two then
    share every specification statement).  So every declaration of the unit
    belongs to every entry function, whichever side of the ENTRY it is
    written on, and ``hu.body`` — the unit's own statement list — is the
    authority for which those are.

    Reading the PREFIX ``range(0, body_index)`` instead was a proxy for that
    authority, and equals it only while the ENTRY is written after the
    declarations.  An ENTRY that PRECEDES them (gfortran PR100949: ``entry
    f`` is the first statement, so ``body_index`` is 0) inherited nothing,
    and the entry function then referenced ``z`` while only the parent
    function declared it — ``'z' was not declared in this scope``.  The two
    entries of that subprogram are the same executable part, so they must
    also share the same declarations.

    ``b.body_index`` — where the ENTRY divides the executable part — is what
    the entry's own statement range starts at (``_build_entry_body``), and is
    deliberately not read here: the two are different questions.  The change
    is a NO-OP on every unit whose declarations all precede its ENTRY: of the
    91 ENTRY-carrying units in ``tests/``, measured, 0 has a declarative
    statement at or after an ENTRY, so the two walks are the same walk there.
    Returns (inherited_decls, inherited_declared) — the latter seeds the
    symbol map used while lowering the entry body.  ``existing_var_names`` is
    updated in place so later declaration phases don't re-declare names.
    """
    inherited_decls: List[CppStatement] = []
    inherited_declared: Dict[str, CppType] = {}
    for stmt in hu.body:
        if isinstance(stmt, HirDeclaration):
            pass_inst._invalidate_lctx()
            r = _lower_hir_decl(stmt, pass_inst._build_lower_ctx(),
                                inherited_declared)
            pass_inst._invalidate_lctx()
            if r:
                for d in r:
                    if (isinstance(d, CppVarDecl)
                            and d.name.lower() not in existing_var_names
                            and d.name.lower() not in skip_names):
                        # Entry may lack dimension variables — replace unknown
                        # refs with "1" (mirrors _fix_entry_array_extents).
                        if isinstance(d.type, CppArrayType) and d.type.extents:
                            _fixed = _fix_entry_array_extents(
                                d.type, entry_param_names,
                                existing_var_names, static_names)
                            d = CppVarDecl(name=d.name, type=_fixed, init=d.init)
                        inherited_decls.append(d)
                        existing_var_names.add(d.name.lower())
    return inherited_decls, inherited_declared


def _entry_implicit_locals(hu: HirUnit, ctx: PassContext, is_func: bool,
                           ret_type: CppType,
                           existing_var_names: Set[str],
                           entry_param_names: Set[str], static_names: Set[str],
                           unit_implicit: Dict[str, Any],
                           skip_names: Set[str]) -> List[CppStatement]:
    """Build implicit-typing local declarations for the entry body.

    Also adds the parent function's return variable and inherited parent
    params as function-locals (an ENTRY shares the parent's symbol scope).
    ``existing_var_names`` is updated in place.
    """
    entry_implicit_decls: List[CppStatement] = []
    parent_func_name = hu.name.lower() if is_func else ""
    entry_implicit_decls += _entry_implicit_unit_vars(
        hu, ctx, existing_var_names, entry_param_names, static_names,
        unit_implicit, skip_names, parent_func_name)

    # Add parent function's return variable
    if is_func and parent_func_name:
        # Use same naming convention as main function (with _ret_ prefix)
        parent_ret_name = f"_ret_{parent_func_name}_"
        if parent_ret_name not in existing_var_names:
            entry_implicit_decls.append(CppVarDecl(
                name=parent_ret_name, type=ret_type, init="{0}"))
            existing_var_names.add(parent_ret_name)

    entry_implicit_decls += _entry_inherited_param_locals(
        hu, ctx, existing_var_names, entry_param_names, static_names,
        skip_names)
    return entry_implicit_decls


def _entry_implicit_unit_vars(hu: HirUnit, ctx: PassContext,
                              existing_var_names: Set[str],
                              entry_param_names: Set[str],
                              static_names: Set[str],
                              unit_implicit: Dict[str, Any],
                              skip_names: Set[str],
                              parent_func_name: str) -> List[CppStatement]:
    """Implicit-typed locals for the entry body from the unit's IMPLICIT map.

    Function/entry names are skipped — they are return variables, not
    locals.  ``existing_var_names`` is updated in place.
    """
    decls: List[CppStatement] = []
    all_entry_names_lower = entry_names_of(hu)
    gs = ctx.global_symbols
    for vname in unit_implicit:
        vname_lower = vname.lower()
        # Skip function/entry names — they are return variables, not locals
        if vname_lower == parent_func_name or vname_lower in all_entry_names_lower:
            continue
        # Use cpp_name from DeclResolutionPass (handles intrinsic name
        # collisions like ALL → all_), fall back to safe_ident.
        gs_sym = gs.get(vname_lower)
        safe_name = gs_sym.cpp_name if gs_sym and gs_sym.cpp_name \
            else _safe_ident(vname_lower)
        if (safe_name.lower() not in existing_var_names
                and vname_lower not in entry_param_names
                and vname_lower not in static_names
                and safe_name.lower() not in static_names):
            cpp_type = gs_sym.cpp_type if gs_sym else None
            # `is_void_cpp_type(None)` is True, so the explicit None check is
            # the same decision — and it narrows the type for the branches
            # below (is_void_cpp_type is a plain predicate, not a TypeGuard).
            if cpp_type is None or is_void_cpp_type(cpp_type):
                continue
            # The symbol's type describes the DUMMY the parent unit declared;
            # a name this entry does not take as one is a LOCAL here, and an
            # assumed shape is a dummy's property — ``hir.owning
            # .declaration_shape_type`` is the ONE statement of that rule (the
            # parent-body path asks the same function; measured:
            # gap_dg_entry_3's ``bar`` inheriting ``foo``'s ``a``).
            from src.hir.owning import declaration_shape_type as _decl_shape_e
            cpp_type = _decl_shape_e(cpp_type,
                                     vname_lower in entry_param_names)
            if gs_sym and gs_sym.is_array and gs_sym.dimensions:
                if isinstance(cpp_type, CppArrayType):
                    # Already a fully-resolved array type (e.g. a parent dummy
                    # param inherited as a local) — reuse it instead of
                    # double-wrapping into arr<arr<T>>.
                    arr_type = cpp_type
                else:
                    extents = [str(d.upper) if d.upper and d.upper > 0 else "0"
                               for d in gs_sym.dimensions]
                    arr_type = CppArrayType(element_type=cpp_type, extents=extents)
                decls.append(CppVarDecl(name=safe_name, type=arr_type))
            else:
                decls.append(CppVarDecl(name=safe_name, type=cpp_type, init="{0}"))
            existing_var_names.add(safe_name.lower())
            existing_var_names.add(vname_lower)
    return decls


def _entry_inherited_param_locals(hu: HirUnit, ctx: PassContext,
                                  existing_var_names: Set[str],
                                  entry_param_names: Set[str],
                                  static_names: Set[str],
                                  skip_names: Set[str]) -> List[CppStatement]:
    """Inherit parent dummies as entry function-local declarations.

    An ENTRY shares the parent's dummy scope, so inherited params that are
    not already declared locally are re-declared inside the entry function.
    ``existing_var_names`` is updated in place.
    """
    # Every element built below is a CppVarDecl; the declared return type is
    # the base CppStatement so the result concatenates with the other
    # declaration groups (a list is invariant, so CppVarDecl would not do).
    decls: List[CppStatement] = []
    gs = ctx.global_symbols

    # Inherit parent params as local variables
    for hp in hu.params:
        pname = hp.name.lower()
        if not pname or pname in skip_names or pname in existing_var_names:
            continue
        _hp_type = hp.cpp_type
        # hp.cpp_type is Optional: an undeclared param's implicit type is
        # resolved below (is_void_cpp_type(None) is True, so the guard
        # admits the untyped case — and narrows it here).
        ptype: CppType = _hp_type if _hp_type is not None \
            else CppFundamentalType("void", 0)
        if is_void_cpp_type(ptype):
            gs_sym = gs.get(pname)
            if gs_sym and gs_sym.cpp_type:
                ptype = gs_sym.cpp_type
            else:
                # Undeclared inherited param: implicit typing (audit 13).
                unit_impl = ctx.implicit_types.get(
                    (hu.file_id, hu.name.lower()), {})
                _impl = unit_impl.get(pname)
                ptype = _impl if _impl is not None else \
                    default_implicit_cpp_type(
                        pname, ctx.int_width, ctx.real_width)
        # Use cpp_name from DeclResolutionPass when available, fall back to
        # safe_ident for C++ keyword safety.
        gs_sym = gs.get(pname)
        safe_name = gs_sym.cpp_name if gs_sym and gs_sym.cpp_name \
            else _safe_ident(pname)
        if safe_name.lower() in existing_var_names:
            continue
        # A param inherited from the parent: it may be a dummy of THIS entry
        # (then the entry's own signature states its representation, and the
        # inherited block — which holds the PARENT's lowered type, a local
        # object's owning descriptor for an array — must not override it), or
        # a LOCAL here (then it must not carry a sibling entry's assumed
        # shape).  One function answers both directions:
        # ``hir.owning.declaration_shape_type``, which the parent-body
        # declaration path asks as well.
        from src.hir.owning import declaration_shape_type as _decl_shape
        ptype = _decl_shape(ptype, pname in entry_param_names, hp.cpp_type)
        # For array types, use constructor-based init with extents (no brace init)
        if isinstance(ptype, CppArrayType) and ptype.extents:
            # Entry may lack dimension variables — replace unknown refs with "1"
            _fixed = _fix_entry_array_extents(
                ptype, entry_param_names, existing_var_names, static_names)
            decls.append(CppVarDecl(name=safe_name, type=_fixed))
        else:
            decls.append(CppVarDecl(name=safe_name, type=ptype, init="{0}"))
        existing_var_names.add(safe_name.lower())
        existing_var_names.add(pname)

    return decls


def _order_entry_decls(entry_implicit_decls: List[CppStatement],
                       inherited_decls: List[CppStatement]
                       ) -> Tuple[List[CppStatement], List[CppStatement]]:
    """Order the entry's leading declarations: scalars before arrays.

    A parent dummy array (e.g. A(N,M)) may use scalar dim vars (N,M) that
    are inherited as implicit locals, so the scalars must precede the arrays
    that reference them regardless of which group each declaration belongs to.
    """
    from src.cpp_ir.cpp_types import CppArrayType as _CppArrTypeCheck
    _lead_decls: List[CppStatement] = list(entry_implicit_decls) \
        + list(inherited_decls)
    _non_arr_decls: List[CppStatement] = [
        d for d in _lead_decls
        if not (isinstance(d, CppVarDecl)
                and isinstance(d.type, _CppArrTypeCheck))]
    _arr_decls: List[CppStatement] = [
        d for d in _lead_decls
        if isinstance(d, CppVarDecl)
        and isinstance(d.type, _CppArrTypeCheck)]
    return _non_arr_decls, _arr_decls
